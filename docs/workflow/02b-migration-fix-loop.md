# 02b. 이관의 스크립트 수정 루프

이 문서는 [02-migration.md](02-migration.md)의 8절에 나오는 검증 빌드가 실패했을 때 도는 수정 루프를 설명합니다.
sbmig는 실패한 빌드의 오류를 같은 종류끼리 케이스로 묶고, 케이스마다 KB(고친 방법을 모아 둔 `kb-v2/` 폴더)에 저장된 스크립트나 LLM이 답한 수정을 프로젝트에 적용합니다.
다시 빌드해서 오류가 없어졌는지 보고, 없애지 못한 수정은 되돌립니다.

- 다음은 [02-migration.md](02-migration.md)의 9절(빌드가 통과한 뒤)입니다.
- 지원이 끝난 라이브러리를 고치는 단계(02 문서 9.1절)도 이 문서의 `_script_attempt`, `_llm_try`, `_run_script`를 그대로 씁니다.
- 사내 프레임워크 프로젝트에서 수정 루프를 끄는 설정과 추가로 하는 검사는 [03-migration-framework.md](03-migration-framework.md)에 있습니다.
- 취약점 조치의 수정 루프는 따로 있습니다([04-remediation.md](04-remediation.md)).

자주 나오는 말입니다.
- 케이스: 같은 종류의 오류를 묶은 것입니다. L2 서명(오류의 `종류|분류|키`, `signature_generic`)이 같으면 한 케이스이고, 여러 파일에 걸칠 수 있습니다. `case_id`는 그 서명의 해시입니다.
- 시도(`FixAttempt`): 케이스 하나에 수정을 한 번 적용한 것입니다. 출처는 저장된 스크립트를 다시 쓴 `kb-script`, LLM이 답한 `llm-new`, `llm-augment`, `llm-edit`,
  그리고 LLM 없이 sbmig가 먼저 해 보는 사전 시도인 `sbmig-parent` / `sbmig-framework-group` / `sbmig-version` / `sbmig-resources` / `sbmig-bundled` / `sbmig-jakarta` / `sbmig-framework-artifact`가 있습니다.
- 라운드: 같은 빌드 결과를 놓고 케이스마다 한 번씩 고쳐 보는 것입니다. 시도는 했지만 적용된 수정이 없으면 다시 빌드하지 않고 같은 빌드 결과로 한 라운드를 더 돕니다.
- 차단: 더 고치지 않기로 정한 오류를 차단 목록에 넣는 것입니다. 보고서의 인수인계(담당자가 할 일)에 나옵니다.
- triage: 케이스를 고쳐 볼지, 차단할지 정하는 코드입니다(`sbmig/triage/`). 저널은 실행 기록 파일 `journal.jsonl`입니다.

## 흐름 한눈에 보기

```text
Orchestrator._verify_fix_loop          (실패한 최종 빌드 = 루프의 빌드 1, 다시 빌드하지 않음)
 └ BuildFixLoop.run → _run
    while True:                          바깥 반복 = 빌드 한 번
      build_no 1: first_build 재사용 / 그 뒤: _build (mvn package)
      _score            직전 라운드의 시도 평가, 나빠진 시도는 되돌리고 → 다시 빌드
      errors.add_build  새 오류를 오류 목록에 넣고, 사라진 항목은 해결로 닫음
      _after_scoring    시도 기록(FixTry)과 KB에 성공, 실패를 적음
      build.ok → 끝
      stop.request / HTTP 차단 / 사내 부모 없음 → 끝
      앞선 빌드와 오류가 같은지 비교(정체 / 진동) → 진동 한도면 차단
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
        시도는 했지만 적용된 것이 없으면 → 같은 빌드로 다음 라운드
    끝: inconclusive 시도를 KB에 적음, 테스트를 빼고 다시 빌드, 오류를 못 없앤 시도 롤백
Orchestrator._step_verify 가 최종 빌드를 한 번 더 한다
```

## 1. 들어가는 곳: `_verify_fix_loop`

언제 도는지: `verify.build`가 실패했고, 그 원인이 HTTP 차단이라 이미 중단된 것이 아닐 때 돕니다.
`loop.phases.verify.enabled`가 꺼져 있거나 `max_iterations`가 0이면 돌지 않습니다. 미리 보기 실행(dry-run)이거나, 중단된 뒤의 빌드이거나, 시간 예산을 다 썼을 때도 돌지 않습니다.
수정 루프를 끈 프레임워크 프로젝트(`framework.fix_loop: false`, 업그레이드면 `upgrade.fix_loop`)도 마찬가지입니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._verify_fix_loop` | `sbmig/loop/orchestrator.py` | 위 조건을 보고 수정 루프를 돌릴지 정하고, 돌리기로 했으면 `BuildFixLoop.run`을 부릅니다. 루프를 돌렸으면 True를 돌려주고, 이 함수를 부른 `_step_verify`가 최종 빌드를 한 번 더 합니다. 저널은 `verify_loop_start` / `verify_loop_end`입니다. |
| 1.1 | `Orchestrator.no_fix_loop` | `sbmig/loop/orchestrator.py` | 범위를 줄인 프레임워크 실행에서 수정 루프가 꺼져 있는지 봅니다. 꺼져 있으면 `_verify_fix_loop`가 오류를 고치지 않고 오류 목록의 남은 오류에 메모만 붙입니다(저널 `verify_loop_skipped`). |
| 1.2 | `BuildFixLoop._cluster` | `sbmig/loop/fixloop.py` | 실패한 빌드의 오류를 같은 종류끼리 케이스로 묶습니다. |
| 1.3 | `BlockedRegistry.covering` | `sbmig/loop/blocked_registry.py` | 케이스의 오류가 모두 차단 목록에 이미 있는지 봅니다. 모든 케이스가 그러면 루프를 돌리지 않습니다. |
| 2 | `BuildFixLoop.run` | `sbmig/loop/fixloop.py` | 감시 스레드를 켜고 수정 루프의 본체인 `_run`을 부릅니다. 끝나면 시도가 바꾼 파일 가운데 `.gitignore`가 숨기고 보관본도 없어 되돌리지 못한 것을 인수인계에 적습니다. |
| 2.1 | `BuildFixLoop._start_watchdog` | `sbmig/loop/fixloop.py` | 루프가 멈췄는지 30초마다 확인하는 감시 스레드를 켭니다. 60초 동안 진행이 없으면 마지막으로 한 일을 로그에 경고로 적고, 300초가 지나면 실행 폴더에 스레드 덤프를 씁니다. Maven, 스크립트, LLM을 기다리는 동안에는 경고하지 않습니다. |
| 3 | `Orchestrator._merge_blocked` | `sbmig/loop/orchestrator.py` | 루프가 차단한 항목을 검증 빌드 단계의 결과(`PhaseResult.blocked`)에 넣습니다. 이미 들어 있는 항목은 다시 넣지 않습니다. |

설정은 `loop.phases.verify.goal`(package), `loop.phases.verify.max_iterations`(50, 라운드 상한), `loop.max_total_minutes`(240)와
`loop.max_llm_calls`입니다. `loop.max_llm_calls`가 0이면 LLM을 부르는 횟수에 제한이 없습니다. -1이면 플릿(여러 프로젝트를 차례로 돌리는 일괄 실행)의 LLM 호출 횟수를 다 쓴 것이라 저장된 스크립트만 씁니다.

## 2. 바깥 반복: 빌드 한 번 (`BuildFixLoop._run`)

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._run` | `sbmig/loop/fixloop.py` | 빌드하고, 직전 수정을 평가하고, 남은 오류를 고치는 일을 되풀이합니다. 첫 빌드는 이미 실패한 최종 빌드의 결과(`first_build`)를 그대로 쓰고 다시 빌드하지 않습니다. |
| 1.1 | `Workspace.shield_ignored` | `sbmig/core/workspace.py` | 첫 시도 전에 `.gitignore`가 숨기는 파일을 따로 보관해 둡니다. git으로는 되돌릴 수 없는 파일이라, 시도를 되돌릴 때 보관한 내용을 다시 씁니다. |
| 2 | `BuildFixLoop._build` | `sbmig/loop/fixloop.py` | 두 번째 빌드부터 `mvn package`를 돌립니다. 빌드가 `target/` 밖에 만든 파일(`lib/`에 복사된 jar 같은 것)은 커밋에 들어가지 않게 git에서 제외하고, 빌드가 바꾼 추적 파일은 되돌립니다. `refine_build`로 오류마다 어느 케이스에 속하는지 다시 계산합니다. 저널은 `build`입니다. |
| 3 | `BuildFixLoop._score` | `sbmig/loop/fixloop.py` | 직전 라운드의 시도가 오류를 없앴는지 이번 빌드의 오류와 비교합니다. 나빠진 시도(8절의 `regressed`)를 되돌렸으면 True를 돌려주고, 되돌린 상태로 다시 빌드합니다. 8절에 있습니다. |
| 4 | `RunErrors.add_build` | `sbmig/loop/entries.py` | 이번 빌드의 오류를 오류 목록에 넣습니다. 새 오류는 `seen=fix r<n>`으로 넣고, 이번 빌드가 보여 줄 수 있었는데 나오지 않은 항목은 해결로 닫습니다. 평가를 기다리는 시도의 항목은 `resolve`가 닫습니다. 되돌린 빌드, 시간이 초과된 빌드, 오류를 읽지 못한 실패로는 오류가 사라졌는지 알 수 없으므로(void) 아무 항목도 닫지 않습니다. |
| 5 | `BuildFixLoop._after_scoring` | `sbmig/loop/fixloop.py` | 평가 결과를 오류 목록의 시도 기록(FixTry)과 KB에 적습니다. 결과가 `build_ok`, `improved`, `partial`이면 사라진 항목을 그 시도가 해결한 것으로 닫습니다. |
| 5.1 | `RunErrors.resolve` | `sbmig/loop/entries.py` | 사라진 오류 항목을 어느 시도가 해결했는지(라운드, 번호)와 함께 닫습니다. |
| 5.2 | `BuildFixLoop._credit_script` | `sbmig/loop/fixloop.py` | 저장된 스크립트를 실행한 결과(`improved`, `no_change` 같은 값)를 KB의 `case.json`에 적습니다. 11절에 있습니다. |
| 6 | `BuildFixLoop._log_build` | `sbmig/loop/fixloop.py` | 빌드 결과를 로그에 한 줄로 적습니다. `build 2: 2 error(s); 새 에러 1건 추가; resolved 23 (case … 4/4), open 2` 모양입니다. |
| 7 | `Workspace.stop_requested` | `sbmig/core/workspace.py` | 멈춤 요청(`stop.request`)이 와 있는지 봅니다. 와 있으면 `_leave_on_stop`으로 루프를 빠져나갑니다. 이때 루프의 마지막 빌드가 최종 빌드가 될 수 있습니다. |
| 8 | `BuildFixLoop.http_blocked_abort` | `sbmig/loop/fixloop.py` | Maven이 `http://` 저장소를 막아서 빌드가 실패했는지 보고, 그렇다면 실행을 중단합니다(`aborted:http-blocked`). 빌드 로그의 `Blocked mirror for repositories`나 `http://0.0.0.0`을 찾습니다. |
| 9 | `BuildFixLoop._parent_abort` | `sbmig/loop/fixloop.py` | 사내 부모 pom을 받지 못해 아무것도 빌드할 수 없으면 LLM을 부르지 않고 중단합니다(`aborted:parent-not-found`). 설정한 부모 버전 자체를 받지 못했을 때가 그렇습니다. 버전을 모를 때와 `openrewrite.unresolvable_asis_parent: abort`일 때도 여기에 들어갑니다. 사내 부모 체인이 선언한 build extension을 받지 못했을 때도 중단합니다. as-is 부모 버전만 없으면 중단하지 않고, 라운드의 사전 시도 `sbmig-parent`가 버전을 맞춥니다. 줄인 범위의 실행에서는 `_framework_parent_abort`가 대신 확인합니다. 프로젝트 밖의 부모 pom이면 사내 부모가 아니어도 중단합니다. |
| 10 | `BuildFixLoop._apply_trade_back_blocks` | `sbmig/loop/fixloop.py` | 다른 케이스가 이미 해결한 오류를 다시 만드는 케이스를 차단합니다. 다시 만든 횟수가 `loop.oscillation_limit`에 이르면 `oscillation`으로 차단합니다(`loop.trade_back: revert`일 때). |
| 11 | `BuildFixLoop._block_oscillation` | `sbmig/loop/fixloop.py` | 고쳐도 같은 오류들로 되돌아가기를 반복하는 케이스를 차단합니다. 오류 집합이 앞선 빌드와 같아지는 것을 진동이라고 부르고, `loop.oscillation_limit`(2)번 일어나면 이 루프에서 시도한 케이스를 차단합니다. 시도한 케이스가 없으면 남은 케이스를 모두 차단합니다. |
| 12 | `BuildFixLoop._only_blocked` | `sbmig/loop/fixloop.py` | 남은 케이스가 모두 차단됐는지 보고, 그렇다면 루프를 끝냅니다. 저널은 `only_blocked`입니다. |
| 13 | `BuildFixLoop._leave_on_time` | `sbmig/loop/fixloop.py` | 시간 예산을 다 썼을 때 루프를 끝냅니다. 남은 케이스는 `budget_exhausted`로 차단하고 플래그 `time-budget-exhausted`를 붙입니다. |
| 14 | `BuildFixLoop._fix_round` | `sbmig/loop/fixloop.py` | 케이스마다 한 번씩 고쳐 봅니다(한 라운드). 3절에 있습니다. 시도는 했지만 적용된 것이 없으면, 같은 빌드 결과로 라운드를 한 번 더 돕니다(저널 `reround`). |
| 14.1 | `BuildFixLoop._halt_before_ask` | `sbmig/loop/fixloop.py` | 같은 빌드 결과로 LLM에 다시 묻기 전에, 멈춤 요청이 왔거나 시간 한도를 넘겼는지 확인합니다. |

정체와 진동: `_run`은 빌드마다 나온 오류를 (파일, 서명)별로 세어 앞선 빌드와 비교합니다. 직전 빌드와 같으면 정체이고, 그보다 이전 빌드(`loop.oscillation_window`, 4)와 같으면 진동입니다.
둘 다 `stall_level`을 1 올리고, 둘 다 아니면 0으로 되돌립니다. `stall_level`이 `loop.stall_limit`(2) 이상이 되면 다음 LLM 요청은 상위 모델(`llm.escalation_model`)을 씁니다.
저널은 `stall`과 `oscillation`입니다.

## 3. 한 라운드: `_fix_round`와 케이스 하나 (`_handle_case`)

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._fix_round` | `sbmig/loop/fixloop.py` | 이번 라운드에서 고칠 케이스를 골라 하나씩 `_handle_case`에 넘깁니다. 한 라운드에 `loop.max_clusters_per_iteration`(8)개까지 다루고, 미룬 케이스와 차단된 케이스는 세지 않습니다. 저널은 `triage`입니다. |
| 1.1 | `BuildFixLoop._plan` | `sbmig/loop/fixloop.py` | 어느 케이스부터 고칠지 순서를 정합니다. pom에 문제가 있는 모듈은 컴파일 오류도 함께 나기 쉬워서, 그 컴파일 오류는 이번 라운드에서 빼 두고(가림) 원인인 pom부터 고칩니다. |
| 1.2 | `plan_iteration` | `sbmig/triage/decide.py` | 케이스를 근본 원인에 가까운 순서(`cause_rank`)로 늘어놓습니다. 이번에 가려 둘 케이스와 그 이유도 함께 돌려줍니다. |
| 1.3 | `BuildFixLoop._unblocked_part` | `sbmig/loop/fixloop.py` | 케이스에서 이미 차단된 오류를 빼고 나머지만 남깁니다. 남는 것이 없으면 BLOCKED로 기록합니다. |
| 2 | `BuildFixLoop._handle_case` | `sbmig/loop/fixloop.py` | 케이스 하나를 고치거나, 차단하거나, 미룹니다. KB에서 같은 케이스를 찾고 `_decide`의 결정에 따라 고칩니다. 맞는 사전 시도가 있으면 먼저 하고, 없거나 적용되지 않으면 같은 라운드에서 저장된 스크립트나 LLM을 씁니다. 결과는 blocked / escalated / skipped / deferred / halted / attempted 가운데 하나입니다. |
| 2.1 | `BuildFixLoop._kb_match` | `sbmig/loop/fixloop.py` | 이 케이스를 전에 본 적이 있는지 KB에서 찾습니다. 지난번에 어떻게 해결했는지 힌트를 얻고, 사람이 `block`으로 고정해 둔 케이스인지도 알 수 있습니다. |
| 2.2 | `FileKnowledgeBase.match` | `sbmig/kb/store.py` | KB에서 실제로 케이스를 찾는 함수입니다. 케이스 id와 L2 서명이 모두 같아야 같은 케이스로 봅니다. 이관 범위가 다른 실행에서 나온 해결 내용에는 그렇다는 표시를 붙입니다. |
| 2.3 | `BuildFixLoop._decide` | `sbmig/loop/fixloop.py` | `DecisionEngine.decide`를 불러 케이스를 고칠지, 차단할지 결정을 받습니다. 그 함수가 예외를 던지면 사람에게 넘기는 ESCALATE로 정합니다. |
| 2.4 | `DecisionEngine.decide` | `sbmig/triage/decide.py` | 케이스를 시도할지, 차단할지, 사람에게 넘길지 정해 SCRIPT / BLOCKED / ESCALATE로 돌려줍니다. 이미 차단된 케이스인지, 사람이 고정한 차단인지, 저장소 전송 실패인지를 먼저 봅니다. 그다음 다시 쓸 저장된 스크립트가 있는지 보고, 프로젝트에서 고칠 수 없는 오류인지(`classify_blocked`와 `loop.blocked_policy`) 봅니다. 마지막으로 LLM을 쓸 수 있는지, 한도와 예산이 남았는지 확인합니다. |
| 2.4.1 | `classify_blocked` | `sbmig/triage/blocked.py` | 프로젝트 안에서는 고칠 수 없는 오류인지 오류 문구와 종류로 확인하고 그 사유를 정합니다. 파일 잠금, reactor(Maven이 한 번에 빌드하는 모듈 묶음) 중복, 저장소와 플러그인, Java가 아닌 소스, javax API, 외부 라이브러리의 API 변경 순서로 봅니다. `_block_needs_owner`도 이 함수를 부르고, `_register_blocked`는 이미 만들어진 후보를 받습니다. |
| 2.5 | `plan_script_step` | `sbmig/triage/scripts.py` | 이 케이스에 다음으로 무엇을 해 볼지 정합니다. 이번 실행이 다른 위치에서 같은 케이스를 해결했으면 그 버전을 먼저 다시 실행합니다. 그다음은 아직 돌리지 않은 저장된 스크립트(`script.reuse_versions`), 앞 스크립트를 고쳐 쓰는 보강(augment), 새로 묻는 신규(new) 순서입니다. 방금 실패한 저장본이 한 번도 해결한 적이 없으면 보강하지 않고 신규로 묻습니다. 한도에 닿으면 mode가 None입니다. |
| 2.6 | `BuildFixLoop._stored_not_for` | `sbmig/loop/fixloop.py` | 저장된 스크립트를 이 케이스에 쓰면 안 되는지 봅니다. `web.xml` 등록을 옮긴 클래스에서 javax 라이브러리 때문에 난 오류가 그렇습니다. 그런 스크립트에는 다른 실행의 저장소와 `web.xml`에서만 맞는 이유가 적혀 있기 때문입니다. |
| 2.7 | `BuildFixLoop._decide_without_stored` | `sbmig/loop/fixloop.py` | 저장된 스크립트가 없는 것으로 보고 결정과 시도 방식을 다시 정합니다. 차단 정책과 한도는 그대로 적용합니다. 스크립트는 지우지 않고, 쓰지 않은 이유를 저널 `script_reuse_skipped`에 남깁니다. |
| 2.8 | `BuildFixLoop._owner_cause` | `sbmig/loop/fixloop.py` | 소유팀이 결정해야 한다고 차단된 케이스와 원인이 같은지 봅니다. 오류가 난 파일이나 아티팩트(라이브러리 좌표)가 같으면 LLM에 묻지 않고 같은 사유로 차단합니다. |
| 2.9 | `BuildFixLoop._framework_javax_block` | `sbmig/loop/fixloop.py` | 프레임워크 프로젝트에서 javax를 쓰는 라이브러리가 프레임워크 자신이면 바로 차단합니다. 프로젝트 안에서는 고칠 수 없기 때문입니다. 03 문서에서 설명합니다. |
| 2.10 | `BuildFixLoop._pre_try_for` | `sbmig/loop/fixloop.py` | LLM에 묻기 전에 sbmig 코드가 직접 고칠 수 있는 케이스인지 보고, 맞는 사전 시도를 고릅니다. 4절에 있습니다. |
| 2.11 | `BuildFixLoop._deferral` | `sbmig/loop/fixloop.py` | 이 케이스를 다음 빌드까지 미룰지 정합니다. 이번 라운드에서 앞 케이스가 이미 오류 파일 전부나 그 모듈의 pom을 고쳤으면, 다시 빌드했을 때 오류가 사라질 수 있어서 미룹니다. 미룬 것은 시도로 세지 않습니다. |
| 2.12 | `BuildFixLoop._register_blocked` | `sbmig/loop/fixloop.py` | BLOCKED로 결정된 오류를 차단 목록에 넣습니다. 일부 오류만 차단되면 나머지 오류로 다시 결정합니다(최대 4번). 9절에 있습니다. |
| 2.13 | `BuildFixLoop._script_attempt` | `sbmig/loop/fixloop.py` | SCRIPT로 결정된 케이스에 저장된 스크립트나 LLM의 수정을 적용합니다. 한 라운드에서 케이스마다 한 번만 합니다. 5절에 있습니다. |

결정의 종류(`DecisionKind`)는 네 가지입니다. SCRIPT는 고쳐 보는 것이고, BLOCKED는 차단해서 인수인계로 넘기는 것입니다. SKIP은 가려졌거나 미룬 경우이고, ESCALATE는 케이스 id가 없어 사람에게 넘기는 경우입니다.
결정마다 저널 `decision`이 한 줄 남습니다.

## 4. LLM 없는 사전 시도

언제 도는지: triage가 SCRIPT로 정했을 때, 또는 차단된 이유가 LLM을 쓸 수 없거나 예산을 다 쓴 것뿐일 때 돕니다. `parent_not_found`로 차단된 케이스에는 `sbmig-parent`만 해 봅니다.
아래 목록을 차례로 보고 처음 맞는 하나만 씁니다. 적용되면 그것이 그 케이스의 이번 라운드 시도가 되고, LLM 한도에는 세지 않습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._pre_tries` | `sbmig/loop/fixloop.py` | LLM 없이 해 볼 수 있는 사전 시도의 목록을 돌려줍니다. `sbmig-parent`, `sbmig-framework-group`, `sbmig-version`, `sbmig-resources`, `sbmig-bundled`, `sbmig-jakarta`, `sbmig-framework-artifact` 순서이고, 프레임워크 실행에는 `sbmig-parent`가 없습니다. |
| 2 | `BuildFixLoop._parent_attempt` | `sbmig/loop/fixloop.py` | 프로젝트가 쓰던 사내 부모 버전이 저장소에 없으면 pom의 부모 버전을 설정된 버전으로 바꿉니다. `openrewrite.unresolvable_asis_parent: align`(기본값)일 때만 하고, 부모 좌표마다 실행당 한 번만 합니다. |
| 2.1 | `BuildFixLoop._framework_group_attempt` | `sbmig/loop/fixloop.py` | 프레임워크를 올린 실행에서만 돕니다. 프로젝트 pom이 프레임워크 아티팩트를 다른 groupId로 선언해 Maven이 찾지 못했고, 올린 버전이 `upgrade.group_id`에 있으면 그 선언의 groupId를 바꿉니다. 아티팩트마다 실행당 한 번만 합니다. |
| 3 | `BuildFixLoop._version_attempt` | `sbmig/loop/fixloop.py` | 버전이 빠진 의존성의 버전을 찾아 pom에 적습니다. 원래 빌드에서 쓰던 버전, 목표 Boot BOM의 버전, 저장소의 최신 릴리스 순서로 찾습니다. |
| 3.1 | `BuildFixLoop._version_plan` | `sbmig/loop/fixloop.py` | 어느 pom의 어느 좌표에 어떤 버전을 쓸지, 그 버전을 어디서 찾았는지 정합니다. 찾지 못한 것은 찾지 못했다는 사실을 프롬프트에 적어 LLM에 알려 줍니다. |
| 4 | `BuildFixLoop._resources_attempt` | `sbmig/loop/fixloop.py` | 리소스 필터링(Maven이 파일 안의 `${…}`를 바꾸는 기능)이 바이너리 파일을 건드려 난 오류를 고칩니다. 그 파일의 확장자를 `<nonFilteredFileExtensions>`에 더합니다. |
| 5 | `BuildFixLoop._bundled_attempt` | `sbmig/loop/fixloop.py` | 없다고 나온 패키지가 프로젝트 폴더에 든 jar(동봉 jar) 안에 있으면 그 jar를 pom에 의존성으로 넣습니다. 저장소에 있는 좌표면 일반 의존성으로 넣고, 아니면 jar를 `<모듈>/lib/<이름>`에 복사하고 system scope로 넣습니다. |
| 5.1 | `BuildFixLoop._bundled_unreachable` | `sbmig/loop/fixloop.py` | 동봉 jar의 좌표를 물어본 저장소가 응답했는지 봅니다. 응답이 없으면 `repository_unreachable`로 차단합니다(`loop.blocked_policy`의 그 값이 0일 때). |
| 6 | `BuildFixLoop._jakarta_attempt` | `sbmig/loop/fixloop.py` | javax API를 쓰는 의존성을 jakarta API를 쓰는 버전이나 좌표로 바꿉니다. `jakarta_api_floors.yml`에 적혀 있거나 jar를 열어 확인한 것으로만 바꿉니다. 프로젝트가 쓰는 클래스가 들어 있는 빌드만 고릅니다. 쓰는 클래스를 알 수 없으면 바꾼 뒤 다음 빌드로 확인합니다(8절의 `_jakarta_lost`). |
| 6.1 | `BuildFixLoop._registration_library` | `sbmig/loop/fixloop.py` | `web.xml` 등록을 옮긴 클래스에서 오류가 났을 때, 그 줄이 쓰는 javax.servlet 라이브러리를 찾습니다. 이런 오류는 문구에 javax가 나오지 않을 수 있어서, 문구 대신 jar 안의 클래스 파일이 javax.servlet을 쓰는지 봅니다. |
| 7 | `BuildFixLoop._pre_attempt` | `sbmig/loop/fixloop.py` | 고른 사전 시도를 적용합니다. 시도를 기록하고, `_apply_edits`로 적용해 커밋하고(커밋 `fix(<source>): <cluster id>`), 다음 빌드에서 평가받도록 대기 목록에 넣습니다. |

사전 시도가 일부만 해결하고 끝났으면(partial) 다음 시도를 하기 전에 되돌리지 않습니다(`_kept_partial`).

## 5. 시도 하나: `_script_attempt`

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._script_attempt` | `sbmig/loop/fixloop.py` | 케이스 하나에 수정을 한 번 적용합니다. 보강에 쓸 자료를 만들고, 직전 시도를 되돌리고, 새 시도를 적용하고, 커밋하는 순서입니다. 이 순서는 바뀌면 안 됩니다. |
| 1.1 | `BuildFixLoop._script_base` | `sbmig/loop/fixloop.py` | 앞 스크립트를 보강(augment)할 때 LLM에 보여 줄 자료를 만듭니다. 앞 스크립트의 코드, 실행 로그, 결과, 남은 오류가 들어갑니다. 직전 시도를 되돌리면 프로젝트가 바뀌므로 그 전에 만듭니다. |
| 1.2 | `BuildFixLoop._rollback_previous` | `sbmig/loop/fixloop.py` | 이 케이스의 직전 시도가 improved나 build_ok가 아니면 되돌립니다. 그 시도가 마지막 커밋(HEAD)이면 reset하고, 아니면 `git revert`를 씁니다. 되돌리면 그 시도가 없앴던 오류가 돌아오므로, 그 오류를 평가 기준에 다시 더합니다. |
| 2 | `BuildFixLoop._begin_try` | `sbmig/loop/fixloop.py` | 오류 목록에 이번 시도의 기록(FixTry)을 하나 추가합니다(`ErrorList.begin_try`). 출처는 kb-script / llm-new / llm-augment / llm-edit 가운데 하나로 적습니다. |
| 3 | `BuildFixLoop._run_script` | `sbmig/loop/fixloop.py` | 저장된 스크립트를 LLM 없이 실행합니다. mode가 `reuse`일 때 부릅니다. 7절에 있습니다. |
| 4 | `BuildFixLoop._llm_try` | `sbmig/loop/fixloop.py` | LLM에 어떻게 고칠지 묻고 받은 답을 적용합니다. mode가 `new` / `augment`일 때 부릅니다. 6절에 있습니다. |
| 5 | `BuildFixLoop._undo_rollback` | `sbmig/loop/fixloop.py` | 새 시도가 아무것도 바꾸지 못했으면 앞에서 되돌린 것을 취소합니다. |
| 6 | `BuildFixLoop._record` | `sbmig/loop/fixloop.py` | 시도를 단계 결과와 실행 이력에 넣습니다. 다음에 무엇을 시도할지와 한도에 닿았는지는 이 이력을 세어 정합니다. 저널은 `attempt`입니다. |
| 7 | `BuildFixLoop._sync_try` | `sbmig/loop/fixloop.py` | 시도의 내용(FixAttempt)을 오류 목록의 기록(FixTry)에 옮겨 적습니다. LLM의 분석과 해결 방법, 바꾼 파일, diff, 결과를 옮기고, 적용하거나 평가하거나 되돌릴 때마다 다시 맞춥니다. |
| 8 | `BuildFixLoop._after_decline` | `sbmig/loop/fixloop.py` | LLM이 이 케이스를 고칠 수 없다고 답한(거절) 횟수를 확인합니다. `script.max_declines_per_case`(1)에 이르면 `_block_needs_owner`로 케이스를 차단합니다. |

이번 시도가 다룬 오류 파일(`st.covered`)과 바꾼 pom(`st.poms`)은 따로 기록해 둡니다. 같은 라운드의 뒤 케이스를 미룰지 정할 때(3절) 이 기록을 봅니다.

## 6. LLM에 묻기: `_llm_try`와 `propose_script`

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._llm_try` | `sbmig/loop/fixloop.py` | LLM에 물어 받은 답을 프로젝트에 적용합니다. 답에는 edits(파일을 어떻게 바꿀지 적은 JSON 목록)나 스크립트가 있습니다. 새로 물은 답에 edits가 있으면 edits를 먼저 적용하고, 스크립트는 `unverified`로 저장만 합니다. 보강이면 스크립트를 저장하고 먼저 실행합니다. 먼저 고른 쪽이 적용되지 않으면 같은 답의 다른 쪽을 씁니다. |
| 2 | `BuildFixLoop._ask_llm` | `sbmig/loop/fixloop.py` | LLM에 보낼 자료(`FixContext`)를 채우고 답을 요청합니다. KB 힌트, 이 실행의 다른 범위에서 해결한 내용, 라이브러리 권고, 병합하다 충돌한 참고 파일, 라이브러리 버전 정보가 들어갑니다. 재구성 뒤의 배치, 이전 시도, 앞 시도가 만든 오류도 함께 넣습니다. |
| 2.1 | `BuildFixLoop._advisory_hints` | `sbmig/loop/fixloop.py` | 오류 문구에 권고 대상 라이브러리의 패키지나 좌표가 있으면 그 권고를 프롬프트에 넣습니다(`hints_for`, `sbmig/advisory/hints.py`). 권고 때문에 차단하지는 않습니다. |
| 2.2 | `BuildFixLoop._library_hints` | `sbmig/loop/fixloop.py` | 오류와 관련된 라이브러리(오류에 좌표가 없으면 오류 줄의 클래스가 든 jar)의 버전 정보를 프롬프트에 넣을 문장으로 만듭니다. 부모가 관리하는 버전, 원래 버전, 저장소에 있는 버전, jakarta를 지원하는 빌드인지가 들어갑니다. |
| 2.2.1 | `BuildFixLoop._family_package_facts` | `sbmig/loop/fixloop.py` | 프레임워크 실행에서 없는 패키지가 어느 프레임워크 jar에 있는지 찾아 알려 줍니다. jar의 클래스 이름 목록은 `_family_index`가 처음 쓸 때 한 번 읽습니다(`sbmig/build/fwindex.py`). 어느 jar에도 없으면 의존성을 추가하지 말라고 하고, 클래스가 옮겨 간 위치를 알려 줍니다. |
| 2.3 | `BuildFixLoop._layout_facts` | `sbmig/loop/fixloop.py` | 재구성으로 프로젝트가 어떻게 바뀌었는지 LLM에 알려 줍니다. 프롬프트의 "Project after the restructure" 절을 재구성 결과로 만듭니다. |
| 2.4 | `BuildFixLoop._earlier_fix_context` | `sbmig/loop/fixloop.py` | 이 오류가 다른 케이스를 고치다가 생긴 것이면, 앞서 한 그 시도의 diff를 설명하는 절을 만듭니다. |
| 3 | `LLMFixer.propose_script` | `sbmig/fix/fixer.py` | LLM에서 원인, 해결 방법, edits, 스크립트가 담긴 답을 받습니다. 예외를 던지지 않고, 전송에 실패하면 `llm-error: …`로 돌려줍니다. |
| 3.1 | `ContextPacker.pack_script` | `sbmig/fix/context.py` | LLM에 보여 줄 자료를 user 메시지의 절로 나눠 담습니다. 오류 목록, 소스 발췌, pom, 의존성 버전, 권고, KB 힌트, 이전 시도, 다른 케이스, 계획 노트, 지식 노트가 들어갑니다. 전체 길이가 `llm.max_context_chars`를 넘으면 절을 줄이거나 뺍니다. 보강할 스크립트는 줄이지 않습니다. 오류 목록은 처음부터 80줄, 그 한도의 약 30%까지만 넣습니다. |
| 3.2 | `LLMFixer.build_script_messages` | `sbmig/fix/fixer.py` | LLM에 보낼 system / user 메시지를 만듭니다. 메시지의 템플릿은 `sbmig/fix/prompts/script_system_v1.md`와 `script_user_v1.md.j2`에 있습니다. |
| 3.3 | `LLMFixer._call` | `sbmig/fix/fixer.py` | LLM을 한 번 부릅니다. 보내기 전에 URL에 든 비밀번호를 가리고(`mask_text`), 클라이언트의 `complete`를 role `fix`로 부릅니다. 토큰 한도에서 잘린 답은 뒷부분이 없으므로 코드와 edits를 버립니다. |
| 3.4 | `parse_script_response` | `sbmig/fix/script_protocol.py` | LLM의 답을 블록별로 나눠 읽습니다. `<analysis>`, `<edits>`, `<script>`, `<blocked>`, `<no_script>`와 파일을 더 달라는 요청 블록이 있습니다. |
| 3.5 | `LLMFixer.serve_context` | `sbmig/fix/fixer.py` | LLM이 파일이나 grep 결과를 더 보여 달라고 하면 보내 줍니다. 허용된 파일만 보내고 다시 묻습니다. |
| 3.6 | `LLMFixer._script_problems` | `sbmig/fix/fixer.py` | LLM이 쓴 스크립트를 실행하지 않고 검사해 쓸 수 없는 이유를 찾습니다. 문제가 있으면 무엇이 문제인지 알려 주고 한 번 더 묻고, 그래도 안 되면 그 스크립트를 버립니다. |
| 4 | `LoopBudget.charge_llm` | `sbmig/loop/budget.py` | 이 실행에서 LLM을 부른 횟수를 더합니다. 실패한 호출도 셉니다. |
| 5 | `BuildFixLoop._llm_transport_failure` | `sbmig/loop/fixloop.py` | LLM 호출이 실패한 횟수를 세고 LLM을 계속 쓸지 정합니다. 연속으로 두 번 실패하면 한 번 쉬었다가(`llm.cooldown_seconds`) 다시 해 봅니다. 그래도 실패하면 실행이 끝날 때까지 LLM을 쓰지 않습니다. 플래그는 `llm-unavailable`입니다. |
| 6 | `BuildFixLoop._llm_config_check` | `sbmig/loop/fixloop.py` | LLM 설정이 잘못된 것인지 확인합니다. 서로 다른 프롬프트가 같은 HTTP 400을 받으면 설정 오류로 보고 LLM을 더 부르지 않습니다. 플래그는 `llm-config-error`입니다. |
| 7 | `BuildFixLoop._declined_reason` | `sbmig/loop/fixloop.py` | LLM의 답이 고칠 수 없다는 거절인지 봅니다. `<blocked>`이 있거나 분석만 있는 답이 거절입니다. LLM이 없다고 한 라이브러리가 동봉 jar에 있는 것처럼 sbmig가 확인한 사실과 다른 거절(`_decline_contradiction`)은 받아들이지 않고, 그 사실을 붙여 다시 묻습니다. |
| 8 | `BuildFixLoop._store_script` | `sbmig/loop/fixloop.py` | LLM이 쓴 스크립트를 실행하기 전에 KB 케이스에 새 버전으로 저장합니다. 보강한 것이면 바탕이 된 버전과 보강한 이유를 함께 남깁니다. 이 위치에서 이미 돌린 코드와 같으면 실행하지 않습니다. |
| 8.1 | `CaseStore.add_script` | `sbmig/errors/cases.py` | 스크립트를 `kb-v2/cases/<case_id>/fix_v<N>.py` 파일로 쓰고 `case.json`에 버전을 더합니다. 처음 상태는 아직 검증되지 않았다는 뜻의 `unverified`입니다. |

모델: 정체가 쌓였거나(`stall_level >= loop.stall_limit`) 그 케이스의 세 번째 LLM 요청부터는 상위 모델인 `llm.escalation_model`을 요청합니다.
`fix.plugin`이 있으면 3번 함수 대신 사내 코딩 에이전트 플러그인의 `propose_script`를 부릅니다(`resolve_fixer_plugin`, `sbmig/llm/registry.py`).

## 7. 적용: `_run_script`와 `_apply_edits`

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._run_script` | `sbmig/loop/fixloop.py` | 스크립트를 프로젝트에 실행하고, 검사를 통과하면 커밋합니다. 스크립트가 바꿨다고 알린 파일만 `fix(script:<case>:v<N> <mode>): <cluster>`로 커밋합니다. |
| 1.1 | `ScriptRunner.run` | `sbmig/script/runner.py` | 스크립트를 정적 검사한 뒤 별도 프로세스에서 실행합니다. 예외를 던지지 않고 결과를 `ScriptRunResult`(ok / rejected / error / timeout)로 돌려줍니다. |
| 1.2 | `check_script` | `sbmig/script/check.py` | 스크립트를 실행해도 되는지 코드만 보고 검사합니다. 허용된 import만 쓰는지, `fix(p)` 모양의 함수가 있는지, 코드가 너무 길지 않은지(`script.max_code_chars`) 봅니다. |
| 1.3 | `ScriptRunner._spawn` | `sbmig/script/runner.py` | 스크립트를 실행할 자식 프로세스를 `python -I`로 띄웁니다. 시간을 넘기면 그 아래 프로세스까지 모두 종료합니다. |
| 1.4 | `run` | `sbmig/script/harness.py` | 자식 프로세스 안에서 스크립트의 `fix(p)`를 실제로 부릅니다. 내장 함수는 제한되어 있고, 스크립트가 파일을 읽고 쓸 때 쓰는 객체 `p`는 프로젝트 폴더 안만 다룰 수 있습니다. |
| 2 | `BuildFixLoop._idempotency_check` | `sbmig/loop/fixloop.py` | 스크립트를 두 번 돌려도 결과가 같은지 확인합니다. 결과 위에서 한 번 더 돌렸을 때 파일이 또 바뀌면, 두 번째 변경만 되돌리고 그 버전을 `non_idempotent`로 표시합니다. 표시된 버전은 다시 쓰지 않습니다. |
| 3 | `BuildFixLoop._fill_versions` | `sbmig/loop/fixloop.py` | 시도가 버전 없는 의존성을 추가했으면 pom에 버전을 적어 같은 커밋에 넣습니다. 부모가 버전을 관리하는 의존성은 버전 없이 둡니다. |
| 4 | `BuildFixLoop._mask_token_rejected` | `sbmig/loop/fixloop.py` | 프롬프트에서 비밀 값을 가리려고 넣은 자리표시자가 파일에 새로 들어갔는지 봅니다. 들어갔으면 커밋하지 않고 되돌립니다. |
| 5 | `BuildFixLoop._framework_rejected` | `sbmig/loop/fixloop.py` | 프레임워크 실행에서 프레임워크 아티팩트의 선언, `<parent>`, 업그레이드나 전환이 지키는 파일을 건드린 시도를 커밋하지 않고 되돌립니다. 03 문서에서 설명합니다. |
| 6 | `BuildFixLoop._edit_guard_rejected` | `sbmig/loop/fixloop.py` | 수정 루프를 부른 코드가 넘긴 검사 함수(`edit_guard`)를 통과하지 못한 시도를 커밋하지 않고 되돌립니다. 빌드 밖에 남겨 둔 파일을 고쳤는지 보는 `outside_build_guard`가 그런 검사입니다. |
| 7 | `BuildFixLoop._apply_edits` | `sbmig/loop/fixloop.py` | LLM이 준 `<edits>`나 사전 시도의 pom 편집을 적용하고 `fix(edits:<case> <source>): <cluster>`로 커밋합니다. 거치는 검사는 1번 함수와 같습니다. |
| 7.1 | `apply_edits` | `sbmig/script/edits.py` | edits를 스크립트로 바꿔 실행합니다. 스크립트처럼 별도 프로세스에서 시간 제한을 두고 돌고, 프로젝트 폴더 안만 고칩니다. 길이 제한(`script.max_code_chars`)은 없습니다. |
| 8 | `BuildFixLoop._fail` | `sbmig/loop/fixloop.py` | 실패한 시도를 `apply_failed`로 기록하고 커밋하지 않은 변경을 버립니다. |
| 9 | `BuildFixLoop._applied` | `sbmig/loop/fixloop.py` | 커밋된 시도의 파일, diff, 수정 메모를 기록하고, 다음 빌드에서 평가받도록 대기 목록에 넣습니다. pom을 바꿨으면 `_read_back`이 메이저 업그레이드가 있었는지 찾습니다. |
| 9.1 | `operator_changes` | `sbmig/loop/notes.py` | 운영자가 확인해야 할 변경을 찾습니다. 커밋에서 바뀐 pom을 보고 메이저 업그레이드와 라이브러리 교체를 골라 운영자 확인 항목으로 만듭니다. 변경을 되돌리지는 않습니다. |
| 9.2 | `changes_in_commit` | `sbmig/build/depchanges.py` | 커밋 전과 후의 pom을 비교해 의존성의 좌표와 버전이 어떻게 바뀌었는지 알려 줍니다. |

## 8. 다음 빌드에서 평가: `_score`

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._score` | `sbmig/loop/fixloop.py` | 시도마다 없애려던 오류가 이번 빌드에도 있는지 보고 결과를 정합니다. 결과의 종류는 아래 표에 있습니다. 직전 시도를 되돌리면서 돌아온 오류는 기준에 더해 두기 때문에 "새 오류"로 보지 않습니다. |
| 1.1 | `_targeted_left` | `sbmig/loop/fixloop.py` | 시도가 없애려던 오류 가운데 이번 빌드에도 남은 것이 몇 개인지 (파일, 서명) 기준으로 셉니다. |
| 1.2 | `_visible_in` | `sbmig/loop/fixloop.py` | 이번 빌드가 그 오류를 보여 줄 단계까지 갔는지 봅니다. 가지 못했으면 오류가 보이지 않아도 해결로 보지 않습니다. |
| 1.3 | `_new_in_files` | `sbmig/loop/fixloop.py` | 시도가 바꾼 파일에 새로 생긴 오류가 있는지 찾습니다. |
| 1.4 | `BuildFixLoop._uncovered_stage` | `sbmig/loop/fixloop.py` | 앞 단계의 오류 때문에 안 보이다가 이번에 처음 나온 오류를 찾습니다. pom을 고쳐 빌드가 다음 단계로 넘어가면서 처음 보인 오류는 시도가 나쁘게 만든 것으로 보지 않습니다. |
| 1.5 | `BuildFixLoop._trade_back_of` | `sbmig/loop/fixloop.py` | 다른 케이스가 고쳐 둔 줄을 이 시도가 되돌려서 그 오류가 다시 생겼는지 봅니다. 두 시도의 diff를 줄 단위로 비교합니다. `loop.trade_back`이 `revert`면 그 시도를 되돌리고, `observe`(기본값)면 되돌리지 않습니다. |
| 1.6 | `BuildFixLoop._jakarta_lost` | `sbmig/loop/fixloop.py` | 쓰는 클래스를 모르고 jakarta 빌드로 바꾼 시도 때문에 클래스가 없어졌는지 봅니다. 이전 jar에 있던 패키지나 클래스를 찾지 못한다는 새 오류가 나면 그 시도를 되돌립니다. 그 빌드는 다시 쓰지 않습니다. |
| 2 | `Workspace.revert_to` | `sbmig/core/workspace.py` | 프로젝트를 지정한 커밋의 내용으로 되돌립니다. `loop.revert_on_regression`(true)이 켜져 있으면, 마지막 커밋(HEAD)부터 이어진 `regressed` 커밋들을 reset합니다. pom을 고친 뒤 구조적 오류가 새로 난 시도와 trade-back은 뒤에 다른 커밋이 있어도 `git revert`로 되돌립니다. 되돌린 시도의 결과는 `reverted`가 됩니다. |
| 3 | `BuildFixLoop._settle_trade_backs` | `sbmig/loop/fixloop.py` | 한 케이스의 시도가 다른 케이스의 해결을 되돌린 일(trade-back)을 케이스 쌍마다 셉니다. 저널 `trade_back`을 남깁니다. |
| 4 | `BuildFixLoop._rollback_unhelpful` | `sbmig/loop/fixloop.py` | 루프가 끝날 때 오류를 없애지 못한 시도를 되돌립니다. 케이스마다 마지막 시도가 no_change나 inconclusive면 되돌리고, partial이면 남깁니다. |

시도 결과(`FixAttempt.outcome`)는 다음과 같습니다.

| 결과 | 뜻 | 그다음 |
|---|---|---|
| `build_ok` | 빌드가 통과했습니다 | 시도를 남깁니다. 저장된 버전을 실행한 것이면 KB의 성공 수를 늘립니다 |
| `improved` | 없애려던 오류가 모두 사라졌고, 빌드도 그 오류를 보여 줄 단계까지 갔습니다 | `build_ok`와 같습니다. 사라진 항목은 이 시도가 해결한 것으로 닫습니다 |
| `partial` | 일부만 사라졌고, 바꾼 파일에 새 오류는 없습니다 | 남은 오류는 다음 시도(보통 augment)로 넘깁니다. 이 시도는 다음 시도를 하기 전에 되돌리지만, 사전 시도였다면 남깁니다. 루프가 끝날 때도 남깁니다 |
| `no_change` | 아무 오류도 사라지지 않았습니다 | 다음 시도를 하기 전에 되돌리고, 루프가 끝날 때도 되돌립니다 |
| `regressed` | 새 오류가 생겼습니다. 바꾼 파일에 새 오류가 생겼거나, 오류 수가 `loop.regression_ratio`(1.5)배를 넘었거나, pom을 고친 뒤 구조적 오류가 나온 경우입니다. 나머지 조건은 `_score`의 docstring에 있습니다 | 되돌리면 `reverted`가 됩니다. 뒤에 남길 커밋이 있으면 되돌리지 않고 메모를 붙입니다. 구조적 오류와 trade-back은 그때도 되돌립니다 |
| `reverted` | `regressed`인 시도를 되돌렸습니다 | 되돌린 상태로 다시 빌드합니다 |
| `inconclusive` | 오류가 없어졌는지 알 수 없습니다. 시간이 초과됐거나, 오류를 읽지 못했거나, 빌드가 앞 단계에서 멈춘 경우입니다 | KB의 성공 수와 실패 수를 바꾸지 않습니다. 되돌린 뒤 다시 빌드하면 그때 다시 평가합니다. 루프가 끝날 때까지 `inconclusive`면 되돌립니다 |
| `apply_failed` | 적용되지 않았습니다. 스크립트 오류가 났거나, 거부됐거나, 바뀐 파일이 없는 경우입니다 | 프로젝트는 그대로입니다. 저장된 버전을 실행한 것이면 KB의 실패 수를 늘립니다 |
| `blocked` | LLM이 고칠 수 없다고 거절했습니다 | 거절이 한도에 이르면 `needs_owner`로 차단합니다 |

## 9. 차단: `_register_blocked`

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._register_blocked` | `sbmig/loop/fixloop.py` | BLOCKED로 결정된 오류를 차단 목록에 넣고, 오류 목록에서도 그 케이스를 차단으로 표시합니다. 차단하지 않은 나머지 오류는 돌려줘서 계속 고치게 합니다. 저널은 `blocked`입니다. |
| 1.1 | `attribute` | `sbmig/loop/blocked_registry.py` | javax / API 오류가 어느 라이브러리 때문인지 찾습니다. classpath에서 그 클래스를 담고 있는 라이브러리를 봅니다. |
| 1.2 | `BlockedRegistry.block` | `sbmig/loop/blocked_registry.py` | 실행 전체가 함께 쓰는 차단 목록에 항목을 새로 만들거나, 이미 있는 항목에 합칩니다. 이후에 같은 오류가 나오면 바로 BLOCKED가 됩니다. |
| 1.3 | `compose_suggestion` | `sbmig/loop/blocked_registry.py` | 차단된 오류를 담당자가 어떻게 풀어야 하는지 사유마다 다른 문장(조치 문장)으로 만듭니다. 보고서의 차단 표와 인수인계에 나옵니다. |
| 1.4 | `BuildFixLoop._with_eol_advisory` | `sbmig/loop/fixloop.py` | jakarta를 지원하는 빌드가 없는 라이브러리면, 지원이 끝났다는 권고와 대신 쓸 라이브러리를 조치 문장에 붙입니다. |
| 2 | `BuildFixLoop._block_needs_owner` | `sbmig/loop/fixloop.py` | LLM이 거절한 케이스를 차단합니다. triage가 구체적인 사유를 주면 그 사유를 쓰고, 아니면 `needs_owner`("소유팀 결정 필요")로 둡니다. 원인이 같은 다른 케이스도 LLM에 묻지 않고 같은 사유로 막습니다. |

`loop.blocked_policy[<사유>]`는 그 사유로 보이는 케이스를 차단하기 전에 LLM에 몇 번 물어볼지 정합니다. 0이면 바로 차단합니다.
`duplicated in the reactor`(`reactor_duplicate`)와 저장소 전송 실패는 LLM에 묻지 않습니다.

## 10. 루프의 끝

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._credit_scripts` | `sbmig/loop/fixloop.py` | 끝까지 `inconclusive`로 남은 시도의 결과를 KB에 다시 적습니다(같은 실행 기록은 덮어씀). 성공 수와 실패 수는 그대로입니다. |
| 2 | `BuildFixLoop._maybe_skip_test_compile` | `sbmig/loop/fixloop.py` | 남은 오류가 모두 테스트 코드의 컴파일 오류면 테스트를 빼고(`-Dmaven.test.skip=true`) 다시 빌드합니다. 기본 설정은 처음부터 테스트를 컴파일하지 않으므로 보통은 할 일이 없습니다. `build.allow_skip_test_compile_fallback`(기본값 true)으로 켜고 끕니다. 플래그는 `test-compile-skipped`입니다. |
| 3 | `BuildFixLoop._maybe_skip_tests` | `sbmig/loop/fixloop.py` | 테스트를 실행하다 실패한 것만 남았으면 `-DskipTests`로 다시 빌드합니다. 루프의 goal이 테스트를 돌리는 goal일 때만 합니다. `build.allow_skip_tests_fallback`(기본값 true)으로 켜고 끕니다. 플래그는 `tests-skipped`이고, 그 테스트 오류는 미해결로 남습니다. |
| 4 | `BuildFixLoop._rollback_unhelpful` | `sbmig/loop/fixloop.py` | 케이스마다 마지막 시도가 no_change나 inconclusive면 되돌립니다. 되돌린 수는 `end_rollbacks`에 남습니다. |
| 5 | `BuildFixLoop.note_unrestorable_ignored` | `sbmig/loop/fixloop.py` | 시도가 바꾼 파일 가운데 git이 무시하는 파일이라 되돌리지 못한 것을 인수인계 줄로 남깁니다. |

루프는 늘 빌드를 한 뒤에 끝납니다. 그 뒤 `Orchestrator._step_verify`가 같은 명령으로 최종 빌드를 한 번 더 합니다(02 문서 8절).
멈춤 요청으로 루프를 나왔고 끝에서 되돌린 시도도 없으면, 루프의 마지막 빌드를 최종 빌드로 씁니다.
저널은 `loop_start`와 `loop_end`(`attempts`, `remaining_errors`, `blocked`, `llm_calls_used`, `aborted`)입니다.

## 11. KB에 쓰는 것

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `CaseScripts.add_script` | `sbmig/loop/entries.py` | 수정 루프가 넘긴 스크립트를 `CaseStore.add_script`에 넘겨 저장합니다. 이전 버전의 KB 코드가 받지 않는 키워드는 빼고 넘깁니다. |
| 2 | `CaseStore.add_script` | `sbmig/errors/cases.py` | 새 스크립트 버전을 `fix_v<N>.py`로 쓰고, 어디서 나온 버전인지를 `case.json`에 적습니다. 바탕이 된 버전, 만든 이유, 출처, 범위가 들어갑니다. |
| 3 | `CaseScripts.credit` | `sbmig/loop/entries.py` | 저장된 스크립트를 실행한 결과를 `CaseStore.credit`에 넘깁니다. |
| 4 | `CaseStore.credit` | `sbmig/errors/cases.py` | 스크립트 버전을 실행한 결과를 `case.json`에 더합니다. 성공 수, 실패 수, 프로젝트, 실행 기록(라운드, 번호, 실패 이유, 오류 수, 파일)이 남습니다. 그 버전을 만든 프로젝트가 아닌 다른 프로젝트에서도 성공하면(`improved`, `build_ok`) 상태가 `unverified`에서 `proven`으로 올라갑니다. 이때 실행의 범위가 버전의 범위와 같아야 합니다. 다른 케이스와 서로 되돌리는 왕복이 일어나 그 성공이 취소되면 다시 `unverified`가 될 수 있습니다. |
| 5 | `CaseStore.mark_non_idempotent` | `sbmig/errors/cases.py` | 두 번 돌리면 결과가 달라지는(멱등이 아닌) 버전에 표시를 합니다. 표시된 버전은 다시 쓰지 않습니다. |
| 6 | `CaseStore.best` | `sbmig/errors/cases.py` | 저장된 버전 가운데 다음 실행이 다시 쓸 것을 고릅니다. 실행과 범위가 같은 버전을 먼저 보고, 그 안에서는 최신 proven, 그다음 최신 unverified 순서로 고릅니다. retired 버전, 멱등이 아닌 버전(`non_idempotent`), 왕복 표시(`round_trip`)가 있는 버전은 고르지 않습니다. 해결한 기록 없이 실패한 기록만 있는 버전도 고르지 않습니다. |
| 7 | `FileKnowledgeBase.record_run` | `sbmig/kb/store.py` | 실행이 끝날 때 오류 목록 전체를 `kb-v2/errors.jsonl`과 `cases.md`에 기록합니다. 02 문서 10절에 있습니다. |

KB는 데이터베이스가 아니라 파일로 되어 있습니다(`kb-v2/`). 시험과 시연에서는 `out/` 아래의 KB만 씁니다. 케이스의 내용은 KB 폴더의 `cases.md`와 `cases/<case_id>/`(`case.json`, `fix_v<N>.py`)에서 볼 수 있습니다.

## 12. 결정마다 케이스가 어떻게 끝나는가

| 결정 / 사건 | 어디서 | 케이스는 어떻게 되나 | 보고서에서 보이는 곳 |
|---|---|---|---|
| 빌드 통과 | `_run` | 루프가 끝납니다. 남아 있는 시도는 모두 결과에 들어갑니다 | 결과 `build_ok`, 오류 목록의 해결 항목 |
| improved | `_score` | 그 케이스의 오류가 해결로 닫힙니다. 저장된 버전을 실행한 것이면 성공 수가 늘어납니다 | 오류 목록의 해결 항목, `script:<case>:v<N>` |
| reuse로 해결 | `plan_script_step` | LLM을 부르지 않고 끝납니다 | 시도 출처 `kb-script` |
| 한도 도달 | `plan_script_step` | `repeated_failure`로 차단됩니다. 한도는 LLM 요청 `script.max_llm_tries_per_case`(20), 보강 `script.max_augments_per_case`(15), 직접 수정 `script.max_edit_tries_per_case`(4)입니다. 한 케이스의 LLM 요청을 모든 위치에서 합한 수는 20의 2배까지입니다 | 차단 표, 인수인계 |
| 고칠 수 없는 오류로 분류되고 `loop.blocked_policy`의 횟수를 다 씀 | `DecisionEngine.decide` | 그 사유로 차단됩니다(`external_javax_api`, `artifact_not_found` 등) | 차단 표의 사유와 조치 문장 |
| LLM 거절 | `_after_decline` | 거절이 `script.max_declines_per_case`(1)번이면 구체적인 사유나 `needs_owner`로 차단됩니다. 원인이 같은 케이스도 함께 차단됩니다 | 차단 표, "소유팀 결정 필요" |
| LLM 사용 불가 | `_llm_transport_failure` | 저장된 스크립트가 없는 케이스는 `llm_unavailable`로 차단됩니다. 저장된 스크립트를 다시 쓰는 것은 계속합니다 | 플래그 `llm-unavailable`, `infra:llm` |
| 예산 소진 | `_handle_case`, `_leave_on_time` | `budget_exhausted`로 차단됩니다 | 플래그 `time-budget-exhausted` / `llm-budget-exhausted` |
| 진동 | `_block_oscillation` | `oscillation`으로 차단됩니다 | 차단 표 |
| 미룸 | `_deferral` | 시도로 세지 않고 다음 빌드에서 다시 봅니다 | 저널 `decision`(SKIP, `deferred: …`) |
| 가려짐 | `plan_iteration` | 원인 케이스가 해결되면 다음 빌드에서 함께 사라지는 경우가 많습니다. 원인 케이스가 차단되면 같은 라운드에서 다룹니다 | 저널 `triage`의 `masked` |
| 케이스 id 없음 | `DecisionEngine.decide` | ESCALATE가 되어 사람이 봅니다 | 미해결 오류 |
| 라운드 한도 / 멈춤 요청 | `_run` | 루프가 끝나고 남은 오류는 미해결이 됩니다 | `report.unresolved`, exit 2 |
| 고칠 것 없음 | `_run` | 적용한 것도 시도한 것도 없으면 다시 빌드하지 않고 끝납니다 | 남은 오류는 미해결로 나옵니다 |
| HTTP 차단 / 부모 없음 | `http_blocked_abort`, `_parent_abort` | 실행이 중단됩니다 | `aborted:http-blocked` / `aborted:parent-not-found`, exit 3 |
