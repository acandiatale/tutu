# 03. 사내 프레임워크 프로젝트의 이관 흐름

이 문서는 사내 프레임워크를 쓰는 프로젝트를 이관할 때 sbmig가 보통의 이관과 다르게 하는 일을 코드 순서대로 설명합니다.
처리 방법은 세 가지이고, 실행마다 하나를 씁니다.

- `reduced`: 프레임워크 버전은 그대로 두고, OpenRewrite 레시피로 JDK 21과 jakarta 이름만 맞춥니다.
- `convert`: 원본을 읽어 새 Spring Boot 프로젝트를 만들고, 작업 폴더의 내용을 그 프로젝트로 바꿉니다(3절, 11절).
- `upgrade`: 프로젝트의 모듈 구성을 그대로 둔 채, pom의 프레임워크 버전을 Spring Boot를 지원하는 버전으로 올리고, `web.xml`이 있는 웹 모듈을 Boot 애플리케이션으로 바꿉니다(4절, 8.3절, 9절).

읽는 때와 앞뒤 문서는 다음과 같습니다.

- 읽는 때: 프레임워크 프로젝트의 실행 결과를 따라가 볼 때, 또는 `sbmig/fwconvert/`, `sbmig/fwupgrade/`, `sbmig/port/`,
  `sbmig/beanjava/`의 코드를 고치기 전에 읽습니다.
- 앞 문서: [01-entry.md](01-entry.md)는 화면과 작업(Job)이 `Orchestrator`를 시작하기까지의 과정과, 처리 방법 값이 오케스트레이터까지
  전달되는 과정을 설명합니다. [02-migration.md](02-migration.md)는 보통 프로젝트의 이관 전체를 접수부터 보고서까지 설명합니다.
- 뒤 문서: [04-remediation.md](04-remediation.md)는 이관 뒤에 이어지는 취약점 조치를 설명합니다.

프레임워크의 실제 이름, 아티팩트, 패키지는 이 문서에도 코드에도 나오지 않습니다. 코드는 설정(`framework.artifacts`, `framework.name`)과
규칙 파일의 `{Fw}` / `{fw}` 자리표시로만 프레임워크를 가리킵니다. 이 문서도 「사내 프레임워크」와 "설정의 프레임워크 아티팩트"라고만 씁니다.
접수, 레시피, 검증 빌드, 수정 루프, 보고서처럼 보통 이관과 같은 단계는 다른 점만 적습니다. 나머지는 02 문서에 있습니다.

이 문서에 자주 나오는 말은 다음과 같습니다.

- 트리: sbmig가 고치는 작업 폴더의 프로젝트 파일 전체입니다. as-is는 요청자가 올린 원본 그대로를 말합니다.
- reactor: Maven이 한 번에 함께 빌드하는 모듈 묶음입니다. 집계 pom은 `<modules>`로 모듈을 나열하기만 하는 pom입니다.
- effective pom: 부모 pom에서 물려받은 내용까지 Maven이 합친 최종 pom입니다. 캡처는 그 내용을 파일로 저장하는 일입니다.
- 저널: 실행 폴더의 `journal.jsonl`입니다. 플래그는 보고서의 `report.flags`에 넣는 짧은 코드입니다.
- 인수인계 줄: `report.manual_followups`에 넣는 문장입니다. 한국어 보고서에서는 「확인해 주세요」에 나옵니다.
- 확인 항목: 전환이나 업그레이드가 담당자에게 알리거나 확인을 부탁하려고 남기는 항목입니다.
- 줄인 범위: 계획의 `scope`가 `jdk-jakarta`인 실행입니다. 회사 모듈 구조로 바꾸는 재구성을 하지 않습니다.
- KB: 오류마다 고친 방법을 저장해 다음 프로젝트에서 다시 쓰는 폴더(`kb.dir`, 기본 `kb-v2`)입니다.

## 한눈에 보는 흐름

```text
[실행 전] 처리 방법 정하기         Orchestrator._run_guard               framework_mode = reduced | convert | upgrade
                                                                       고르지 않았고 기본값을 못 쓰면 reduced
접수 Orchestrator.step_intake
  ├ Struts 1 검사 (02)
  ├ 버전 하한 (convert만)          framework_floor_step.check_intake     below → 거절 (exit 3)
  ├ 사내 규정 전환 (convert만)      Orchestrator._intake_convert          전환할 것 없음 → 트리 그대로, 계속
  │                                                                    전환함 → 작업 트리를 생성 프로젝트로 바꾸고 커밋
  ├ 빌드 도구, 레이아웃, 집계 pom (02)
  ├ 업그레이드 결정 (upgrade만)     Orchestrator._intake_upgrade          예정 → _upgrade_pending, 트리는 그대로
  └ effective pom 캡처 (02)
분석 Orchestrator.step_analyze
  └ 프레임워크 검사                Orchestrator._check_framework         플래그 framework-project
      ├ 간접 의존성 (못 찾았을 때)   transitive_evidence                   mvn dependency:tree 한 번
      ├ 버전 하한 (전환하지 않은 실행) framework_floor_step.check_analysis  below → 거절 (exit 3)
      └ 업그레이드 표시             Orchestrator._mark_upgraded           way=upgrade, scope=jdk-jakarta
계획 Orchestrator.step_plan
  ├ scope jdk-jakarta              _reduced_steps                        transform.rewrite → transform.jsp_jakarta
  │                                                                    → [transform.framework_upgrade] → verify.build
  ├ scope full                     02의 계획 (전환한 트리도 여기)
  └ 정규화 (scope full, convert 아님) normalize_step.normalize_layout     통과 → 분석과 계획을 다시, 못 옮김 → 중단
변환 묶음 (Phase.TRANSFORM)
  ├ transform.rewrite              Orchestrator._step_rewrite            줄인 범위의 차이만 (02)
  ├ transform.jsp_jakarta          Orchestrator._step_jsp_jakarta
  └ transform.framework_upgrade    Orchestrator._step_framework_upgrade  업그레이드 예정일 때만
검증 묶음 (Phase.VERIFY)
  └ verify.build                   Orchestrator._step_verify             no_fix_loop → 수정 루프 없음
마무리 Orchestrator.step_finish
  ├ 옮겨 쓰기 (convert)             Orchestrator._convert_port            빌드가 통과한 전환 실행만
  ├ XML 빈 → Java 설정              Orchestrator._bean_java               이번 실행이 만든 애플리케이션 클래스가 있을 때
  ├ 라이브러리 마무리, 버전 정리 (02) 줄인 범위는 둘 다 안 함, 업그레이드한 실행은 버전 정리만
  └ 임시 루트 pom 지우기            Orchestrator._end_generated_root      구조를 유지하는 실행
Orchestrator._finalize (02)        다른 점: 보완 파일 확인, 프레임워크 라이브러리 줄, conversion_complete
```

## 1. 처리 방법 정하기

**언제 도는지.** 실행마다 한 번, `Orchestrator._run_guard`가 보고서를 만들기 전에 처리 방법을 정합니다. 취약점 조치만 하는 실행
(흐름 `flow`가 `remediation`)이면 값은 빈 문자열이고, 이 문서에 나오는 단계는 하나도 돌지 않습니다.

요청자가 업로드 화면에서 처리 방법을 고릅니다. 웹 서버가 실행을 직접 돌리는 in-process 방식에서는 웹 서버가 값을 `stream_graph`에
넘깁니다. Job 모드(실행마다 쿠버네티스 파드를 하나 띄우고 끝나면 닫는 방식)에서는 Worker가 `request.json`에 적힌 값을 자식 프로세스의
`--framework-mode`로 넘깁니다. Job 환경 변수 `SBMIG_FRAMEWORK_MODE`는 비교에만 씁니다. 아무 값도 오지 않으면 서버 기본값
`framework.mode`(기본 `upgrade`)를 씁니다. 화면에서 값이 전달되는 과정은 [01-entry.md](01-entry.md)에 있습니다.

`reduced`와 `upgrade`는 프레임워크를 쓰는 프로젝트에만 적용됩니다. 프레임워크를 쓰는지는 분석 단계(5절)가 pom과 jar를 보고 정합니다.
`convert`를 직접 고르면 분석 전에, 프레임워크 파일이 없는 프로젝트도 전환합니다(조건은 3.1절).
`config/default.yml`에는 `upgrade.min_version`이 비어 있어서 업그레이드를 쓸 수 없습니다. 회사 설정이 그 값을 채우기 전에는, 처리 방법을
고르지 않은 실행은 `reduced`로 돕니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `parse_framework_mode` | `sbmig/loop/convert.py` | 받은 값이 `FRAMEWORK_MODES`에 있는 처리 방법인지 확인하고 그 값으로 바꿉니다. 모르는 값이면 실행을 시작하기 전에 ValueError를 던집니다. |
| 2 | `check_framework_mode` | `sbmig/web/runs.py` | 웹 업로드에 담긴 처리 방법 값을 검사합니다. 모르는 값이면 `FrameworkModeError`를 냅니다. |
| 3 | `mode_unavailable` | `sbmig/web/runs.py` | 고른 처리 방법을 이 서버의 설정으로 쓸 수 있는지 확인합니다. 쓸 수 없으면 업로드를 거절할 오류를 돌려줍니다. `reduced`와 빈 값은 언제나 쓸 수 있습니다. |
| 4 | `effective_default_mode` | `sbmig/web/runs.py` | 처리 방법을 고르지 않은 업로드가 쓰게 될 값을 화면에 돌려줍니다. 서버 기본값을 쓸 수 없으면 `reduced`라고 답합니다. |
| 5 | `Orchestrator._run_guard` | `sbmig/loop/orchestrator.py` | 실행을 시작하면서 처리 방법을 정합니다. 값이 없거나 비어 있으면 고르지 않은 것(`chosen=False`)으로 보고 `framework.mode`를 씁니다. |
| 5.1 | `Orchestrator.check_framework_mode` | `sbmig/loop/orchestrator.py` | 받은 처리 방법 값을 `parse_framework_mode`로 검사합니다. None이나 빈 값이면 `framework.mode`를 대신 씁니다. |
| 5.2 | `Orchestrator.convert_available` | `sbmig/loop/orchestrator.py` | 이 서버의 설정으로 전환할 수 있으면 True를 돌려줍니다. `convert.enabled`가 켜져 있고 프레임워크 이름이 있어야 합니다. 기본값이 `convert`인데 쓸 수 없으면 `reduced`로 바꿉니다. |
| 5.3 | `Orchestrator.upgrade_available` | `sbmig/loop/orchestrator.py` | 이 서버의 설정으로 업그레이드할 수 있으면 True를 돌려줍니다. `upgrade.enabled`, `upgrade.min_version`, 프레임워크 이름이 모두 있어야 합니다. 기본값이 `upgrade`인데 쓸 수 없으면 `reduced`로 바꿉니다. |
| 5.4 | `Orchestrator._upgrade_unavailable_cause` | `sbmig/loop/orchestrator.py` | 업그레이드를 쓸 수 없는 이유를 돌려줍니다. `upgrade.min_version is empty`처럼 빠진 설정을 적은 문장이고, 저널의 `fallback`에 들어갑니다. |
| 5.5 | `reset` | `sbmig/loop/framework_floor_step.py` | 앞 실행에서 버전 하한을 판단한 결과를 지웁니다. 오케스트레이터의 `_fw_floor_*` 필드 네 개가 처음 값으로 돌아갑니다. |

**읽는 것 / 쓰는 것.** 설정은 `framework.mode`, `convert.enabled`, `upgrade.enabled`, `upgrade.min_version`, `framework.name`,
`framework.artifacts`를 읽습니다. 저널에는 `framework_mode` {`framework_mode`, `chosen`, 바꿨으면 `fallback`}를 남기고, 보고서에는
`report.framework_mode`를 채웁니다. 뒤의 단계는 오케스트레이터의 `_framework_mode`와 `_framework_mode_chosen`에서 값을 읽습니다.

**멈추거나 실패하는 경우.** 모르는 값이 오면 실행이 열리기 전에 끝나고, 웹은 업로드를 거절합니다. 직접 고른 `convert`나 `upgrade`를
이 서버가 쓸 수 없을 때도 웹이 업로드를 거절합니다. 웹의 검사를 지난 값이라도 실행 프로세스의 설정으로 쓸 수 없으면, 접수에서
`aborted:convert-unavailable` 또는 `aborted:upgrade-unavailable`로 끝납니다(3절, 4절).

## 2. 접수: 버전 하한 검사 (convert만)

**언제 도는지.** `Orchestrator._step_intake`에서 Struts 1 검사가 끝난 바로 뒤, 전환을 시작하기 전에 `check_intake`를 부릅니다. 흐름이
`full`이고 처리 방법이 `convert`이며 `framework.min_supported_version`(지원하는 가장 낮은 버전, 곧 버전 하한)과 `framework.artifacts`가
모두 있을 때만 판단합니다. 전환은 원본 pom을 새 pom으로 바꾸므로, 전환한 뒤에는 처음 올라온 버전을 읽을 수 없습니다. 그래서 `convert`만 여기서 확인하고, 다른 방법은 분석
단계(5절)에서 확인합니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `check_intake` | `sbmig/loop/framework_floor_step.py` | 전환하기 전에, 프로젝트의 프레임워크 버전을 읽어 하한보다 낮은지 비교합니다. 낮아서 거절하면 True를 돌려줍니다. 트리는 바꾸지 않습니다. |
| 1.1 | `floor_value` | `sbmig/loop/framework_floor_step.py` | 이 실행에서 비교할 버전 하한을 `framework.min_supported_version`에서 읽어 돌려줍니다. 하한을 검사하지 않는 실행이면 빈 문자열을 돌려줍니다. |
| 1.2 | `intake_items` | `sbmig/analyze/framework_floor.py` | 빌드에 드는 pom의 `<dependencies>`에 직접 선언한 프레임워크만 읽어, 버전을 비교할 항목을 만듭니다. Maven은 부르지 않습니다. test 범위의 선언은 뺍니다. profile이 바꿀 수 있는 버전은 "읽지 못함"으로 둡니다. |
| 1.2.1 | `intake_poms` | `sbmig/analyze/framework_floor.py` | 프레임워크 버전을 읽을 pom을 고릅니다. 루트 pom이 있으면 그 pom과 거기서 닿는 모듈의 pom을 봅니다(`root`). 루트 pom이 없으면 접수가 만들 집계 pom이 묶을 pom을 봅니다(`aggregator`). 둘 다 정하지 못하면 읽은 pom을 모두 봅니다(`all`). |
| 1.2.2 | `detect_framework` | `sbmig/analyze/framework.py` | 고른 pom에서 `framework.artifacts`에 맞는 아티팩트를 선언한 곳을 찾습니다. 분석 단계(5절)도 이 함수를 씁니다. |
| 1.2.3 | `text_facts` | `sbmig/analyze/framework_floor.py` | pom에 적힌 글만으로는 믿을 수 없는 버전과 test 범위의 선언을 모읍니다. profile이나 `.mvn/maven.config`가 바꿀 수 있는 버전이 믿을 수 없는 버전입니다. |
| 1.3 | `judge` | `sbmig/analyze/framework_floor.py` | 항목의 버전을 하한과 비교해 결과를 `below`, `ok`, `unknown`, `not-found` 가운데 하나로 정합니다. 버전은 글자로 다룹니다. |
| 1.3.1 | `below` | `sbmig/analyze/framework_floor.py` | 버전 하나와 하한의 앞부분 숫자를 점으로 나눈 마디마다 비교해, 낮으면 True를 돌려줍니다. 비교할 수 없는 버전이면 None을 돌려줍니다. |
| 1.4 | `_intake_capture_judge` | `sbmig/loop/framework_floor_step.py` | pom 글만으로 거절되지 않았고 루트 pom이 있을 때, effective pom을 한 번 캡처해 버전을 다시 비교합니다. 비교할 항목은 분석 단계와 같습니다. 미리 보기 실행(dry run)에서는 하지 않습니다. |
| 1.4.1 | `Orchestrator._capture_effective_named` | `sbmig/loop/orchestrator.py` | effective pom을 캡처해 `logs/effective-depmgmt-floor.json`에 저장합니다. 접수가 보통 만드는 캡처와는 다른 파일입니다. |
| 1.4.2 | `capture_items` | `sbmig/analyze/framework_floor.py` | 캡처한 effective pom과 트리 안의 jar를 읽어 버전을 비교할 항목을 만듭니다. 프로젝트 밖의 부모 pom이 물려준 프레임워크 의존성도 들어갑니다. |
| 1.5 | `_record` | `sbmig/loop/framework_floor_step.py` | 판단 결과를 저널 `framework_floor` 한 줄과 로그 한 줄로 남깁니다. 실행마다 한 번만 남깁니다. |
| 1.6 | `_refuse` | `sbmig/loop/framework_floor_step.py` | 버전이 낮아 거절한다고 기록합니다. 플래그 `framework-version-unsupported`를 붙이고, 인수인계 첫 줄과 중단 사유를 씁니다. |
| 1.6.1 | `abort_reason` | `sbmig/analyze/framework_floor.py` | 거절할 때 쓸 영어 중단 사유를 만듭니다. 가장 낮은 버전과 그 버전이 있는 자리, 지원하는 버전이 들어갑니다. 동봉 jar 때문에 거절했으면 jar를 바꾸라고 씁니다. |
| 2 | `after_convert` | `sbmig/loop/framework_floor_step.py` | 접수에서 비교한 결과를 이 실행의 최종 결과로 저널에 씁니다. 전환이 트리를 바꿨거나 전환 단계에서 실행이 끝났을 때만 씁니다. 결과가 `unknown`이면 버전을 판단하지 못했다는 인수인계 줄을 더합니다. |

**읽는 것 / 쓰는 것.** 올라온 pom을 읽습니다. 캡처를 쓴 경우에는 `logs/effective-depmgmt-floor.json`(저널 `effective_depmgmt_floor`)이
생깁니다. 저널에는 `framework_floor` {`result`, `floor`, `lowest`, `checked`: `intake`, `items` 20개까지, `capture`}를 남깁니다. 거절하면
플래그 `framework-version-unsupported`가 붙고, 인수인계 첫 줄이 `framework version not supported:`로 시작합니다. 판단하지 못했으면
`framework version not judged:`로 시작하는 줄이 남습니다.

**멈추거나 실패하는 경우.** 결과가 `below`면 `Orchestrator._abort`로 실행을 중단합니다(플래그 `aborted`, 종료 코드 3). Maven도 LLM도
부르지 않습니다. 판단하는 도중에 예외가 나거나 버전을 읽지 못하면(`unknown`) 거절하지 않고 계속합니다.

## 3. 접수: 사내 규정 전환 (convert)

**언제 도는지.** `Orchestrator._step_intake`에서 버전 하한을 확인한 뒤, 빌드 도구를 확인하기 전에 `Orchestrator._intake_convert`를
부릅니다. 흐름이 `full`이고 처리 방법이 `convert`인 실행만 전환합니다. 다른 실행에서는 바로 True를 돌려줍니다. 순서는 네 가지입니다.
전환할지 정하고(3.1), 새 프로젝트를 만들고(3.2), 원본 코드를 옮기고(3.3), 작업 트리를 새 프로젝트로 바꿉니다(3.4).

### 3.1 전환할지 정하고 이름과 버전 준비

전환할지는 프로젝트의 파일을 보고 정합니다. 프레임워크의 서비스 XML이나 SQL 파일이 있으면 전환합니다. 서비스 XML은 요청 하나가 할 일을
activity라는 요소로 나열한 파일입니다. 둘 다 없으면 `convert.force` 설정을 따릅니다. `chosen`(기본)이면 이번 실행이 처리 방법을 직접 골랐을 때만 강제로 전환하고, `always`면 언제나
전환하며, `never`면 전환하지 않습니다. 강제 전환을 하려면 `convert.carry_own`이 켜져 있어야 합니다. 옮길 코드가 없으면 화면만 남기
때문입니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._intake_convert` | `sbmig/loop/orchestrator.py` | 3절의 전환을 처음부터 끝까지 순서대로 부릅니다. 설정이 모자라 전환을 쓸 수 없거나 전환에 실패하면 False를 돌려주고 실행이 끝납니다. |
| 1.1 | `Orchestrator._framework_name` | `sbmig/loop/orchestrator.py` | 화면과 보고서에 쓸 프레임워크 이름을 돌려줍니다. `framework.name`을 쓰고, 없으면 아티팩트 이름에서 만듭니다. 이름이 비어 있으면 전환할 수 없습니다. |
| 1.2 | `load_rules` | `sbmig/fwconvert/rules.py` | 전환 규칙을 읽습니다. `knowledge/fwconvert/rules.yml`에 `convert.rules`를 덧씌우고, `{Fw}` 자리에 프레임워크 이름을 채웁니다. |
| 1.3 | `Orchestrator._has_convertible` | `sbmig/loop/orchestrator.py` | 프로젝트에 전환할 서비스 XML이나 SQL 파일이 있는지 `convertible_summary`로 확인합니다. 이름이 그런 파일 같은 것이 몇 개인지도 함께 받습니다. 파일은 읽기만 합니다. |
| 1.3.1 | `convertible_summary` | `sbmig/fwconvert/pipeline.py` | SQL 파일이나 activity 형식의 서비스가 있는지 확인합니다. 파일 앞부분의 태그만 봅니다. |
| 1.4 | `Orchestrator._convert_skipped` | `sbmig/loop/orchestrator.py` | 전환하지 않고 트리를 그대로 둔 채 실행을 계속합니다. 전환할 것이 없고 강제로 전환하지도 않을 때 부릅니다. 처리 방법을 직접 고른 실행이면 왜 전환하지 않았는지 인수인계 맨 앞에 씁니다. |
| 1.5 | `read_names` | `sbmig/loop/convert.py` | 새 프로젝트의 패키지와 이름으로 쓸 값을 pom에서 읽습니다. 루트 pom의 groupId와 artifactId를 쓰고, 루트 pom이 없으면 최상위 pom을 봅니다. Maven은 부르지 않습니다. |
| 1.6 | `Orchestrator._entered_project_name` | `sbmig/loop/orchestrator.py` | pom에서 이름을 읽지 못했을 때 대신 쓸 프로젝트 이름을 정합니다. 웹에서 입력한 이름을 먼저 씁니다. 없으면 오케스트레이터가 받은 ZIP의 이름(웹에서는 `source` 또는 `<run id>-<업로드 이름>`)을 쓰고, 그것도 없으면 작업 폴더 이름을 씁니다. 웹 업로드는 프로젝트명을 적어야 받으므로 보통 첫 이름을 쓰게 됩니다. |
| 1.7 | `project_domain` | `sbmig/loop/convert.py` | 프로젝트 이름의 첫 `-`나 `_` 앞부분이 `convert.domains`에 있는 코드면 그 코드를 돌려줍니다. pom에서 이름을 읽지 못한 경우에만 씁니다. |
| 1.8 | `Orchestrator._dry_nothing_to_carry` | `sbmig/loop/orchestrator.py` | 미리 보기 실행(dry run)에서, 강제로 전환할 트리에 옮길 것이 하나도 없는지 묻습니다. 미리 보기 실행은 여기까지만 하고 트리를 바꾸지 않은 채 끝냅니다. |
| 1.9 | `Orchestrator._convert_version_lookup` | `sbmig/loop/orchestrator.py` | 저장소에서 버전을 찾아볼 조회기(`RepositoryLookup`)를 만듭니다. 수정 루프가 버전을 미리 맞춰 볼 때와 같은 저장소들을 봅니다. |
| 1.10 | `newest_release` | `sbmig/loop/convert.py` | `convert.versions`에서 값이 비어 있는 의존성(기본은 MyBatis 스타터)의 최신 정식 릴리스를 찾습니다. 찾지 못하면 전환할 수 없습니다. |
| 1.11 | `Orchestrator._carry_options` | `sbmig/loop/orchestrator.py` | 원본 코드를 옮기는 함수(3.3절)에 넘길 옵션을 만듭니다. 프레임워크 아티팩트인지 답하는 함수, 로컬 저장소 경로, jar를 받는 함수, 동봉 jar 목록이 들어갑니다. |
| 1.11.1 | `Orchestrator._convert_bundled_jars` | `sbmig/loop/orchestrator.py` | 어떤 pom도 선언하지 않은, 트리 안의 jar 경로를 돌려줍니다. 분석 단계와 같은 기준으로 찾습니다. |
| 1.11.2 | `JarFetcher.__init__` | `sbmig/loop/fwfetch.py` | 프레임워크 jar를 저장소에서 받아 `convert/fwjars/`에 두는 함수 객체를 만듭니다. `convert.port`도 켜져 있을 때만 만듭니다(3.3절). |
| 1.12 | `Orchestrator._convert_left_out` | `sbmig/loop/orchestrator.py` | 폴더에 pom만 있어서 전환하지 않은 최상위 pom의 목록을 돌려줍니다. 프로젝트 이름을 최상위 pom에서 가져온 경우에만 찾습니다. |

다음 가운데 하나라도 걸리면 `Orchestrator._convert_unavailable`이 실행을 중단합니다. `convert.enabled`가 꺼져 있거나, 프레임워크 이름이
없거나, 규칙을 읽지 못하거나, 버전을 찾지 못한 경우입니다. pom에서 이름을 읽지 못했는데 `convert.package_root`까지 비어 있어도 중단합니다.

### 3.2 생성: `convert_project`

`Orchestrator._intake_convert`는 `<run dir>/convert/out`을 비운 뒤 파이프라인을 부릅니다. 파이프라인은 원본 폴더에는 쓰지 않고 출력
폴더에만 씁니다. 서비스 XML에서는 컨트롤러, 서비스, 저장소 클래스를 만들고, SQL 파일에서는 MyBatis mapper를 만듭니다. 모듈 pom과
애플리케이션 클래스, `application.yml`도 만듭니다. JSP와 정적 파일은 복사하고, 화면 주소마다 페이지 컨트롤러를 만듭니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `convert_project` | `sbmig/fwconvert/pipeline.py` | 원본을 읽어 새 Spring Boot 프로젝트를 만들고 출력 폴더에 씁니다. 만든 파일과 오류의 목록은 `ConvertResult`로 돌려줍니다. 출력 폴더가 비어 있지 않거나 원본 폴더 안에 있으면 아무것도 쓰지 않습니다. |
| 1.1 | `run_rules` | `sbmig/fwconvert/pipeline.py` | 이번 전환에 쓸 규칙을 정합니다. 규칙에 적힌 웹 루트에 화면 파일이 없으면, 트리에서 실제 웹 루트(`WEB-INF`의 부모 폴더)를 찾아 규칙에 더합니다. |
| 1.2 | `_stages` | `sbmig/fwconvert/pipeline.py` | 아래 1.2.1부터 1.2.11까지를 불러, 출력 폴더에 쓸 내용을 메모리에서 만듭니다. 전환할 것이 없으면 (None, 결과)를 돌려줍니다. |
| 1.2.1 | `scan_tree` | `sbmig/fwconvert/inventory.py` | 트리를 한 번 돌면서 파일을 종류별로 나누고 클래스를 분류합니다. 종류는 서비스 XML, SQL, mapper(MyBatis의 SQL XML), JSP, 정적 파일, DB 설정, 자바입니다. |
| 1.2.2 | `derive_identity` | `sbmig/fwconvert/identity.py` | 생성할 프로젝트의 이름, 도메인, 기본 패키지, 모듈 이름을 정합니다. |
| 1.2.3 | `convert_mappers` | `sbmig/fwconvert/sqlmap.py` | 프레임워크 SQL 파일을 MyBatis mapper로 바꿉니다. 원래 있던 mapper는 그대로 복사합니다. |
| 1.2.4 | `decompose_services` | `sbmig/fwconvert/servicexml.py` | 서비스 XML을 서비스 정의 단위로 나눕니다. 서비스 정의마다 activity와 그것이 쓰는 SQL 문이 들어갑니다. |
| 1.2.5 | `extract_api_map` | `sbmig/fwconvert/apimap.py` | JSP와 JS를 읽어 화면 주소, `.mvc` 주소, REST 호출을 모읍니다. |
| 1.2.6 | `build_resources` | `sbmig/fwconvert/resources.py` | 서비스, mapper, 화면 주소를 묶어 리소스를 만듭니다. 리소스는 컨트롤러 한 벌을 만드는 단위입니다. |
| 1.2.7 | `generate_resource` | `sbmig/fwconvert/javagen.py` | 리소스 하나에서 서비스 인터페이스, 로직, 저장소, 컨트롤러의 소스를 만듭니다. |
| 1.2.8 | `risk_queue` | `sbmig/fwconvert/inventory.py` | 위험 점수가 높은 원본 클래스를 골라, 사람이 확인할 항목을 클래스마다 하나씩 만듭니다. |
| 1.2.9 | `scan_datasource` | `sbmig/fwconvert/datasource.py` | 원본 설정 파일에서 데이터소스를 찾습니다. 비밀번호 값은 결과에 담지 않습니다. |
| 1.2.10 | `check_options` | `sbmig/fwconvert/skeleton.py` | pom을 만들 때 쓸 버전이 모두 있는지 확인합니다. Boot, Java, MyBatis 스타터와 그 밖에 쓰는 의존성의 버전이 비어 있거나, DB 드라이버 좌표의 모양이 틀리면 오류 줄을 만듭니다. |
| 1.2.11 | `generate_skeleton` | `sbmig/fwconvert/skeleton.py` | 모듈 pom, 애플리케이션 클래스, `application.yml`을 만듭니다. 이 문서에서는 이 세 가지를 뼈대라고 부릅니다. 원본 코드 옮기기가 켜져 있으면 3.3절의 작업이 끝난 뒤 다시 만듭니다. |
| 1.3 | `write_generated` | `sbmig/fwconvert/javagen.py` | 생성한 파일을 출력 폴더에 UTF-8로 씁니다. |
| 1.4 | `copy_frontend` | `sbmig/fwconvert/frontcopy.py` | JSP와 정적 파일을 결과의 정적 파일 폴더 아래로 복사합니다. `WEB-INF` 안에 있는 정적 파일은 복사하지 않습니다. |
| 1.5 | `fix_jsp_paths` | `sbmig/fwconvert/frontcopy.py` | 복사한 JSP의 include, forward, import에 적힌 절대 경로를 새 위치에 맞게 고칩니다. |
| 1.6 | `transform_ajax` | `sbmig/fwconvert/ajax.py` | JS와 JSP에 있는 공통 ajax 호출의 주소를 REST 주소로 바꿉니다. |
| 1.7 | `generate_page_controllers` | `sbmig/fwconvert/javagen.py` | 화면 주소마다 JSP를 보여 주는 페이지 컨트롤러를 만듭니다. |
| 1.8 | `_carry` | `sbmig/fwconvert/pipeline.py` | 원본의 클래스, 라이브러리, 빈 설정을 결과에 쓰고, 옮긴 라이브러리와 빈 설정 위치를 넣어 뼈대를 다시 만듭니다. 자세한 내용은 3.3절에 있습니다. |
| 1.9 | `duplicate_mappings` | `sbmig/fwconvert/javagen.py` | 생성한 컨트롤러 둘이 같은 주소를 받는 경우를 찾아 한 줄씩 돌려줍니다. 이 줄은 전환 결과의 오류가 됩니다. |
| 1.10 | `unexposed_endpoints` | `sbmig/fwconvert/resources.py` | 화면에서 호출하는 곳이 없어 밖으로 열지 않은 REST 주소를 모읍니다. 주소마다 어느 메서드의 것인지 한 줄로 적습니다. |

### 3.3 원본 코드 옮기기 (carry)

`convert.carry_own`이 켜져 있으면 원본 프로젝트의 코드와 설정을 결과의 boot 모듈로 옮깁니다. 프로젝트가 직접 만든 클래스, pom의
라이브러리, 프로젝트 안의 jar, 스프링 빈 설정 XML과 그것이 가리키는 properties 파일, classpath 폴더의 그 밖의 파일을 옮깁니다.
클래스와 jar는 글자 하나 바꾸지 않고 옮깁니다. 빈 설정 XML에서는 옮길 수 없는 빈을 뺍니다.

옛 프레임워크의 타입을 쓰는 클래스와 빈은 옮기지 않습니다. 옮겨도 되는지 알 수 없는 것도 옮기지 않습니다. 옮기지 않은 것의
이름과 이유는 `convert/carry.json`에 행으로 적습니다(행이 없는 예외는 표의 1.1.3과 1.3.1.2). 결과에는 데이터소스 선언이 많아야 하나 남습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_carry_plan` | `sbmig/fwconvert/pipeline.py` | 클래스, 라이브러리, 빈 설정 가운데 무엇을 옮길지 정합니다. 파일은 쓰지 않습니다. 옮길 것을 정하다 예외가 나면 오류 한 줄로 남깁니다. |
| 1.1 | `carry_own` | `sbmig/fwconvert/owncarry.py` | 원본의 클래스, 라이브러리, jar마다 옮길지 정합니다. 아래 1.1.1부터 1.1.4까지를 부르며, 먼저 어떤 타입이 프레임워크의 것인지 알아냅니다. 결과는 `(OwnCarry, FrameworkTypes)`로 돌려줍니다. |
| 1.1.1 | `framework_types` | `sbmig/fwconvert/owncarry.py` | 어떤 패키지가 프레임워크의 것인지 jar를 읽어 알아냅니다. `framework.artifacts`에 맞는 as-is 의존성과, 그것과 groupId가 같은 아티팩트를 프레임워크로 봅니다. 그 jar를 트리, 로컬 저장소, 저장소 조회기 순서로 찾아 읽고 `convert.framework_packages`도 더합니다. 읽은 jar도 설정한 패키지도 없을 때만 이름으로 판단합니다. |
| 1.1.1.1 | `JarFetcher.__call__` | `sbmig/loop/fwfetch.py` | 로컬 저장소에 프레임워크 jar가 없을 때 저장소에서 받아 `convert/fwjars/<g>/`에 둡니다. pom이 분류자(classifier)를 선언했으면 그 jar를 받습니다. `convert.port`가 켜진 실행에서만 쓰입니다. 받을 때 값을 검사하고 링크를 거절하며, 횟수와 크기에 상한을 둡니다. 받은 jar는 옮겨 쓰기에서 `javap`로 읽고, 패키지를 판단하는 데는 쓰지 않습니다. |
| 1.1.2 | `carry_classes` | `sbmig/fwconvert/owncarry.py` | 원본의 `.java` 파일마다 옮길지 남길지 정합니다. pom이 정한 소스 폴더와, package 줄로 짐작한 소스 폴더를 봅니다. 옮길 파일은 boot 모듈의 같은 패키지 경로로 글자 그대로 옮깁니다. 옮기지 않는 파일에는 `unreadable`, `duplicate`, `collision`, `uses-framework`, `refers-to-left` 가운데 하나를 이유로 남깁니다. 여기서 파일을 쓰지는 않습니다. |
| 1.1.3 | `carry_libraries` | `sbmig/fwconvert/owncarry.py` | 모든 pom의 `<dependencies>`에서 결과로 옮길 의존성을 고릅니다. 트리의 모듈이거나 생성한 pom이 이미 선언한 g:a는 행을 남기지 않고 뺍니다. 프레임워크, 컨테이너, test 범위, system 범위의 의존성과 읽지 못한 pom은 행으로 남깁니다. 버전은 추정하지 않습니다. |
| 1.1.4 | `carry_jars` | `sbmig/fwconvert/owncarry.py` | pom이 선언하지 않은 트리 안의 jar를 boot 모듈의 `lib/`로 옮길 내용을 만듭니다. 프레임워크 jar, 컨테이너 API jar, 이름이 겹친 jar는 옮기지 않고 행으로 남깁니다. 옮긴 jar를 pom에 선언하지는 않습니다. |
| 1.2 | `accounted_files` | `sbmig/fwconvert/pipeline.py` | 변환기와 화면 복사가 이미 읽은 원본 파일의 목록을 돌려줍니다. 서비스 XML, SQL, mapper, JSP가 들어갑니다. 이 파일들을 '그 밖의 파일'로 한 번 더 옮기지 않으려고 씁니다. |
| 1.3 | `carry_context` | `sbmig/fwconvert/ctxcarry.py` | 스프링 빈 설정 파일을 따라가며 옮길 내용을 만듭니다. `web.xml`이 선언한 루트 컨텍스트에서 시작합니다. 없으면 데이터소스 파일, 그다음 `applicationContext.xml`에서 시작합니다. 옮기지 못하는 빈과 요소는 빼고 행으로 남깁니다. 예외를 던지지 않습니다. |
| 1.3.1 | `_Carry.run` | `sbmig/fwconvert/ctxcarry.py` | 빈 설정 파일을 찾아 읽고, 옮길 내용을 결과 객체에 담습니다. 루트 파일에서 시작해 import를 따라가며 읽습니다. 웹 계층 파일과 읽지 못한 파일은 행으로 남깁니다. 옮길 파일에서는 `<import>`를 새 위치에 맞추고, 옮길 수 없는 빈과 그 빈을 쓰는 빈을 빼고, 비게 된 파일을 뺍니다. 그다음 properties를 옮깁니다. 끝으로 애플리케이션 클래스가 부를 위치(`imports`)를 정합니다. |
| 1.3.1.1 | `_Carry._datasource_rule` | `sbmig/fwconvert/ctxcarry.py` | 결과에 데이터소스 선언이 많아야 하나 남도록 정합니다. `application.yml`에 DB 연결이 있으면 원본의 선언을 뺍니다. 없으면 선언 하나를 그대로 두고 `datasource_kept`에 남깁니다(JNDI 조회면 `spring.datasource`로 대신합니다). 빈 규칙(`_Carry._bean_rules`) 안에서 불립니다. |
| 1.3.1.2 | `carry_resources` | `sbmig/fwconvert/rescarry.py` | classpath 폴더에 있는 그 밖의 파일을 같은 classpath 경로로 옮깁니다. 옮기지 않은 파일은 이유를 행으로 남깁니다. 행은 이유마다 `max_resource_rows`(기본 1000)개까지이고, 전체 수는 따로 셉니다. 다른 단계가 이미 다룬 파일과 Maven이 기본으로 빼는 이름의 파일은 행이 없습니다. `_Carry.run`의 끝에서 불립니다. |
| 2 | `_write_exact` | `sbmig/fwconvert/pipeline.py` | 옮긴 파일을 글자 그대로 씁니다. 이미 있는 파일은 덮어쓰지 않습니다. |
| 3 | `generate_skeleton` | `sbmig/fwconvert/skeleton.py` | 모듈 pom과 애플리케이션 클래스를 다시 만듭니다. 이번에는 pom에 옮긴 라이브러리를 넣고, 애플리케이션 클래스의 `@ImportResource`에 옮긴 빈 설정 파일을 넣습니다. |

### 3.4 작업 트리 바꿔 넣기와 기록

파이프라인이 끝나면 작업 트리를 생성한 프로젝트로 바꿉니다. 바꾼 뒤에는 원본이 없으므로, 원본 `web.xml`의 선언은 그 전에 모아 둡니다.
전환 커밋이 생기기 전에는 원본 파일을 하나도 지우지 않습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `result_problem` | `sbmig/loop/convert.py` | 전환 결과를 쓸 수 있는지 확인하고, 쓸 수 없으면 이유를 돌려줍니다. 출력 폴더를 거절했거나 pom을 쓰지 못한 경우입니다. |
| 2 | `Orchestrator._convert_web_xml` | `sbmig/loop/orchestrator.py` | 원본 `web.xml`의 선언 가운데 결과에 없을 것을, 트리를 바꾸기 전에 모읍니다. 이름, 클래스, 주소를 모으고 init-param과 context-param의 값은 담지 않습니다. IDE가 만든 복사본 폴더는 빼고, 어떤 낱말이 백업 폴더를 뜻하는지는 전환 규칙에서 읽습니다. 모으다 실패하면 "모른다"는 행 하나만 남깁니다. |
| 2.1 | `collect` | `sbmig/fwconvert/webxml_left.py` | `web.xml`마다 서블릿, 필터, 리스너, context-param 선언을 행으로 만듭니다. `WEB-INF` 밖에 있는 `web.xml`은 보통의 `web.xml`이 하나도 없을 때만 읽습니다. 읽지 못한 파일은 `unreadable` 행이 됩니다. |
| 3 | `Orchestrator._swap_and_commit` | `sbmig/loop/orchestrator.py` | 작업 트리를 생성한 프로젝트로 바꾸고 전환 커밋을 만듭니다. 중간에 실패하면 원래대로 되돌립니다. `KeyboardInterrupt` 같은 중단 예외가 와도 되돌린 뒤 다시 던집니다. |
| 3.1 | `generated_paths` | `sbmig/loop/convert.py` | 생성 폴더에 있는 일반 파일의 목록을 만듭니다. 루트 `pom.xml`이 없으면 실패로 봅니다. |
| 3.2 | `write_marker` | `sbmig/loop/convert.py` | 파일을 옮기기 시작하기 전에 `convert/swap.json`(`state: moving`)을 씁니다. 도중에 프로세스가 죽어도 이 파일을 보면 원본이 어디 있는지 알 수 있습니다. |
| 3.3 | `TreeSwap.move_aside` | `sbmig/loop/convert.py` | 원본을 실행 폴더의 `convert/asis/`로 옮깁니다. `.git`과 `.sbmig`를 뺀 최상위 항목을 모두 이름만 바꿔 옮깁니다. |
| 3.4 | `TreeSwap.move_in` | `sbmig/loop/convert.py` | 생성한 파일을 프로젝트 루트로 옮깁니다. |
| 3.5 | `Orchestrator._port_may_run` | `sbmig/loop/orchestrator.py` | 옮겨 둔 원본 `convert/asis/`를 남겨 둘지 정합니다. 뒤에 옮겨 쓰기 단계가 돌 수 있으면 남겨 두고, 아니면 `TreeSwap.finish`로 지웁니다. |
| 3.6 | `Orchestrator._swap_failed` | `sbmig/loop/orchestrator.py` | 트리를 바꾸다 실패했을 때 `TreeSwap.rollback`으로 되돌리고, git index도 원본 커밋에 맞춥니다. 어디까지 되돌렸는지는 `kept`, `restored`, `inexact`, `lost` 가운데 하나로 남깁니다. |
| 4 | `Orchestrator._convert_done` | `sbmig/loop/orchestrator.py` | 전환이 끝났다고 기록합니다. 플래그 `framework-converted`, 저널 `framework_converted`, `report.conversion`, `convert/` 아래의 json 파일을 씁니다. 코드 변경 화면이 비교할 기준 커밋도 전환 커밋으로 바꿉니다. |
| 4.1 | `conversion_info` | `sbmig/loop/convert.py` | 보고서에 들어갈 전환 기록 `report.conversion`(`ConversionInfo`)을 만듭니다. 확인 항목은 소스 발췌 없이 200개까지 넣습니다. |
| 4.2 | `apply_carry` | `sbmig/loop/convert.py` | 옮긴 것과 옮기지 않은 것을 `ConversionInfo`에 채웁니다. 행이 많으면 `cap_rows`가 정한 수까지만 넣습니다. 다만 `web.xml` 행이 가리키는 클래스의 행은 빼지 않습니다. 전체 행 수와 "종류:이유"별 개수는 빼기 전의 수를 넣습니다. |
| 4.3 | `Orchestrator._bean_java_note_apps` | `sbmig/loop/orchestrator.py` | 전환이 만든 애플리케이션 클래스의 경로(`generated_app_class`)를 오케스트레이터에 저장합니다. XML 빈을 Java로 옮기는 단계(12절)가 이 클래스에서 옮길 XML을 찾습니다. |
| 4.4 | `bean_java_pinned` | `sbmig/loop/convert.py` | 전환이 원본 그대로 옮긴 데이터소스 빈의 이름을 XML 경로마다 돌려줍니다. XML 빈을 Java로 옮기는 단계는 이 빈을 옮기지 않습니다. |
| 4.5 | `safe_queue` | `sbmig/loop/convert.py` | `convert/queue.json`에 쓸 확인 항목을 만듭니다. 소스 발췌를 포함한 모든 값에서 비밀 값을 가립니다. |
| 4.6 | `carry_record` | `sbmig/loop/convert.py` | 옮기기가 돈 경우 `convert/carry.json`에 쓸 전체 목록을 만듭니다. 개수, 클래스와 jar의 자리, 라이브러리, 옮기지 않은 이유의 행이 들어가고 설정 값은 들어가지 않습니다. 모든 글에서 비밀 값을 가립니다. |
| 4.7 | `Orchestrator._convert_carry_notes` | `sbmig/loop/orchestrator.py` | 무엇을 옮겼고 무엇을 옮기지 않았는지 인수인계 두 줄, 플래그, 저널 `convert_carry`로 알립니다. 옮긴 것도 옮기지 않은 것도 없으면 아무것도 하지 않습니다. |
| 4.8 | `duplicate_followup` | `sbmig/loop/convert.py` | 생성한 컨트롤러의 주소가 겹쳤을 때 인수인계 맨 앞에 넣을 줄을 만듭니다. 담당자가 하나를 고를 때까지 애플리케이션이 뜨지 않는다는 내용입니다. |
| 4.9 | `web_xml_followup` | `sbmig/loop/convert.py` | 원본 `web.xml`의 선언이 결과에 없다고 알리는 인수인계 줄을 만듭니다. 종류별 개수만 씁니다. 줄이 있으면 플래그 `webxml-not-carried`를 붙이고 저널 `convert_web_xml`을 남깁니다. |
| 4.10 | `Orchestrator._note_pom_only` | `sbmig/loop/orchestrator.py` | pom만 있어서 뺀 최상위 pom을 하나씩 알립니다. 인수인계 줄, 플래그 `pom-only-left-out`, 저널 `pom_only_left_out`을 남깁니다. 이름을 최상위 pom에서 가져왔을 때만 하고, 파일은 건드리지 않습니다. |
| 4.11 | `Orchestrator._forced_lines` | `sbmig/loop/orchestrator.py` | 강제로 전환한 실행이면, 서비스 XML과 SQL 없이 전환했다는 줄을 전환의 첫 줄 바로 뒤에 넣습니다. 이름은 서비스 XML이나 SQL 파일인데 내용이 그렇다고 확인되지 않은 파일이 있으면, 그런 파일이 몇 개인지 알리는 줄도 넣습니다. |

**읽는 것 / 쓰는 것.** 설정은 `convert.*`(`enabled`, `force`, `carry_own`, `package_root`, `domains`, `default_domain`,
`group_id`, `version`, `versions`, `jdbc_drivers`, `rules`, `framework_packages`, `port`)를 읽고, 규칙은 `knowledge/fwconvert/rules.yml`,
`knowledge/fwconvert/context_beans.yml`, `knowledge/fwconvert/carry.yml`에서 읽습니다.

실행 폴더에는 `convert/out/`(생성하는 동안), `convert/asis/`(트리를 바꾸는 동안, 옮겨 쓰기가 돌 실행은 그 단계까지),
`convert/swap.json`, `convert/queue.json`, `convert/summary.json`, `convert/carry.json`, `convert/fwjars/`가 생깁니다.
커밋은 `convert: generated Spring Boot project`이고 실행의 두 번째 커밋입니다. `ws.change_base_commit`도 이 전환 커밋으로 바뀝니다.

저널에는 `framework_convert_skipped` {`reason`(`nothing to convert`, `nothing readable`, `carry off`, `nothing to carry`,
`dry_run` 가운데 하나), `chosen`, `policy`}, `framework_converted`, `convert_carry`, `convert_web_xml`, `pom_only_left_out`,
`framework_convert_unavailable`, `framework_convert_failed`가 남습니다. 플래그는 `framework-converted`, `convert-forced`, 옮기기의 플래그,
`web.xml` 줄의 플래그 `webxml-not-carried`를 씁니다.

**멈추거나 실패하는 경우.**
- 설정이 모자라 전환을 쓸 수 없으면 `aborted:convert-unavailable`로 끝납니다. 사유는 `framework conversion is not available: `로 시작하고, 뒤에 빠진 설정과 고칠 설정의 이름이 붙습니다. 종료 코드는 3입니다.
- 파이프라인에서 예외가 나거나, 결과에 문제가 있거나, 트리를 바꾸다 실패하면 `aborted:convert-failed`로 끝납니다. 사유는
  `framework conversion failed: `로 시작하고, 끝에 트리를 어디까지 되돌렸는지 적습니다(`the project was left as uploaded`, `the project was put back as uploaded`, 다 되돌리지 못했으면 원본이 남은 폴더와 항목). 종료 코드는 3입니다.
- 전환할 것이 없으면 멈추지 않습니다. 트리를 그대로 두고 계속하며, 분석이 프레임워크를 찾으면 `reduced`와 같은 단계를 돕니다.

**그 뒤.** 전환한 트리는 새로 생성한 Spring Boot 프로젝트입니다. 프레임워크 아티팩트는 옮기지 않으므로 분석은 보통 프레임워크를 찾지
못하고, 계획의 범위는 `full`이 됩니다. 그래서 재구성, 구조 검토, 검증 빌드, 수정 루프는 [02-migration.md](02-migration.md)에 적힌
그대로입니다. 다른 점은 네 가지입니다.

- 수정 루프가 전환 기록을 받아, 옮긴 클래스나 빈 정의를 지운 수정과 프레임워크를 다시 선언한 수정을 버립니다(10절).
- 이관 전후의 jar / war 내용 비교는 `SKIP_CONVERT`로 건너뜁니다.
- 모듈 밖의 파일을 모듈 안으로 옮기는 정규화(7절)는 돌지 않습니다.
- 빌드가 통과하면, 프레임워크를 써서 남겨 둔 클래스를 LLM이 다시 씁니다(11절).

## 4. 접수: 업그레이드 결정 (upgrade)

**언제 도는지.** `Orchestrator._step_intake`에서 `Orchestrator._intake_layout`이 끝난 뒤, 첫 Maven 호출 전에
`Orchestrator._intake_upgrade`를 부릅니다. 루트 pom이 없는 트리라면 이때 집계 pom이 이미 만들어져 있습니다. 흐름이 `full`이고 처리 방법이
`upgrade`인 실행만 이 단계를 돕니다. 여기서는 올릴지, 어느 버전으로 올릴지만 정하고 트리는 바꾸지 않습니다. pom과 설정 파일은 레시피
다음의 변환 단계(8.3절)가 고칩니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._intake_upgrade` | `sbmig/loop/orchestrator.py` | 프레임워크를 업그레이드할지, 어느 버전으로 올릴지 정합니다. 설정이 모자라 업그레이드를 쓸 수 없으면 False를 돌려주고 실행이 끝납니다. |
| 1.1 | `rules_overlay` | `sbmig/loop/upgrade.py` | 업그레이드 규칙에 덧씌울 값을 만듭니다. `upgrade.rules`에 무시할 폴더, 로컬 저장소, 프레임워크 계열의 접두어를 더합니다. |
| 1.1.1 | `family_prefixes` | `sbmig/loop/upgrade.py` | `framework.artifacts` 패턴에서 프레임워크 계열 artifactId가 함께 쓰는 접두어를 뽑아냅니다. |
| 1.2 | `load_rules` | `sbmig/fwupgrade/rules.py` | 업그레이드 규칙을 읽습니다. `knowledge/fwupgrade/rules.yml`에 위의 값을 덧씌우고 프레임워크 이름을 채웁니다. |
| 1.3 | `upgradable_summary` | `sbmig/fwupgrade/pipeline.py` | 프로젝트가 프레임워크를 쓰는지, 올릴 것이 있는지 돌려줍니다. 아래 `modules.upgradable_summary`를 부르고 그 답을 그대로 돌려줍니다. |
| 1.3.1 | `upgradable_summary` | `sbmig/fwupgrade/modules.py` | pom의 의존성과 부모에서 프레임워크 계열을 찾고, 모듈마다 버전을 확인해 올릴 것이 있는지 정합니다. `web.xml`이 있는 모듈이 없고, Boot 방식 모듈이 있고, 선언한 버전이 모두 `upgrade.version`과 `upgrade.min_version`보다 낮지 않으면 올릴 것이 없다고 봅니다. |
| 1.4 | `Orchestrator._upgrade_skipped` | `sbmig/loop/orchestrator.py` | 업그레이드를 건너뛴다고 저널과 인수인계에 적습니다. 올릴 것이 없을 때(`nothing to upgrade`) 부릅니다. 트리는 그대로 두고, 실행은 `reduced`와 같은 단계로 계속합니다. |
| 1.5 | `build_facts` | `sbmig/loop/upgrade.py` | 어느 버전으로 올릴지 정합니다. `upgrade.version`을 쓰고, 비어 있으면 저장소에 있는 core 아티팩트의 최신 릴리스를 씁니다. 그 버전이 `upgrade.min_version`보다 낮거나 릴리스가 없으면 `problem`에 남깁니다. |
| 1.5.1 | `newest_release` | `sbmig/loop/convert.py` | 저장소 조회기로 core 아티팩트의 최신 정식 릴리스를 찾습니다. |
| 1.5.2 | `local_has` | `sbmig/loop/upgrade.py` | 로컬 Maven 저장소에 그 버전의 폴더가 있는지 봅니다. 있으면 릴리스가 있는 것으로 봅니다. |
| 1.5.3 | `web_starter` | `sbmig/loop/upgrade.py` | 웹 애플리케이션에 넣을 Spring MVC starter를 `layout.starter_by_case`에서 읽습니다. |
| 1.6 | `Orchestrator._upgrade_safe_notes` | `sbmig/loop/orchestrator.py` | `build_facts`가 남긴 메모를 저널에 쓸 수 있게 다듬습니다. 비밀로 보이는 값은 지우고, 메모마다 300자까지, 모두 20개까지만 남깁니다. |
| 1.7 | `Orchestrator._upgrade_unavailable` | `sbmig/loop/orchestrator.py` | 필요한 설정이 없거나 올릴 버전을 정하지 못했을 때 `aborted:upgrade-unavailable`로 실행을 중단합니다. |

pom이 프레임워크를 선언하지 않으면 업그레이드하기로 정하지 않습니다. 이때 `_upgrade_not_planned`에 `no root pom` 또는
`not declared in a pom`이 남습니다. 나중에 분석이 트리 안의 jar, 프로젝트 밖의 부모 pom, 다른 라이브러리가 끌고 온 의존성에서 프레임워크를
찾으면 `Orchestrator._upgrade_not_applied`가 업그레이드하지 않았다는 인수인계 줄을 쓰고, 실행은 `reduced`로 돕니다.

**읽는 것 / 쓰는 것.** 설정 `upgrade.*`(`enabled`, `version`, `min_version`, `xmlns_base`, `fix_loop`, `recipe_sets`,
`versions`, `rules`)와 `knowledge/fwupgrade/rules.yml`, 로컬 Maven 저장소를 읽습니다. 정한 내용은 오케스트레이터의 `_upgrade_pending`에
저장합니다(`PendingUpgrade`: 프레임워크 이름, 규칙, core 아티팩트인지 답하는 함수, 올릴 버전, 요약). 저널에는 `framework_upgrade_planned` {`from_version`, `to_version`,
`boot_version`, `source`, `notes`}, `framework_upgrade_skipped`, `framework_upgrade_unavailable`이 남습니다.

**멈추거나 실패하는 경우.** 설정이 모자라거나, 올릴 버전이 `upgrade.min_version`보다 낮거나 저장소에 없으면 `aborted:upgrade-unavailable`로 끝납니다. 사유는
`framework upgrade is not available: …`이고 종료 코드는 3입니다. 판단하는 도중에 예외가 나면 `Orchestrator._upgrade_failed`가 트리를
그대로 둔 채(`kept`) `aborted:upgrade-failed`로 끝냅니다. 이때도 종료 코드는 3입니다.

## 5. 분석: 프레임워크 검출과 범위

**언제 도는지.** 모든 `full` 실행의 분석 단계에서 돕니다. `framework.artifacts`가 비어 있으면 검사하지 않고 `profile.framework`는 None이
됩니다. 먼저 분석기 `analyze_project`가 파일만 읽어 프레임워크를 쓴다는 근거를 찾습니다. 그다음 `Orchestrator._step_analyze`가 Oracle ADF
프로젝트인지, 모듈에 소스가 하나도 없는 reactor인지 확인한 뒤 `Orchestrator._check_framework`를 불러 결과를 기록합니다.

근거는 프레임워크 아티팩트를 선언했거나 담고 있는 곳입니다. 네 군데를 아래 순서로 찾습니다.

- `direct`: 프로젝트 pom의 `<dependencies>`에 선언한 경우입니다. `<dependencyManagement>`에만 있는 것은 근거로 보지 않습니다.
- `parent`: 프로젝트 밖의 부모 pom이 물려준 의존성입니다. 접수가 캡처한 as-is effective pom에서 확인합니다.
- `bundled`: pom이 선언하지 않은, 트리 안의 jar입니다.
- `transitive`: 다른 라이브러리가 끌고 온 경우입니다.

이관의 범위(`scope`)는 실행마다 하나만 정합니다. 서비스가 여럿인 MSA도 서비스마다 다른 범위를 쓰지 않습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `analyze_project` | `sbmig/analyze/analyzer.py` | pom과 소스를 읽어 프로젝트 프로필(`profile.json`)을 만듭니다. pom이 선언하지 않은 트리 안의 jar(동봉 jar)를 찾은 뒤, 프레임워크를 찾습니다. Maven은 부르지 않습니다. |
| 1.1 | `detect_framework` | `sbmig/analyze/framework.py` | `direct`, `parent`, `bundled` 근거를 찾습니다. 읽지 못한 출처는 `unchecked`에 `<출처>: <이유>` 형식으로 남깁니다. |
| 1.1.1 | `_load_capture` | `sbmig/analyze/framework.py` | 접수가 저장해 둔 as-is effective pom(`logs/effective-depmgmt.json`)을 읽습니다. |
| 1.2 | `decide_scope` | `sbmig/analyze/framework.py` | 이관의 범위를 `jdk-jakarta`와 `full` 가운데 하나로 정합니다. `framework.scope: jdk-jakarta`이고 적용되는 근거가 있으면 `jdk-jakarta`, 아니면 `full`입니다. 프레임워크 이름과 `fix_loop` 값도 여기서 정합니다. |
| 2 | `Orchestrator._check_framework` | `sbmig/loop/orchestrator.py` | 프레임워크를 찾았는지 저널, 플래그, 인수인계에 적고, 버전이 낮아 이 프로젝트를 거절해야 하는지 돌려줍니다. 예외를 던지지 않습니다. |
| 2.1 | `transitive_evidence` | `sbmig/analyze/framework.py` | 다른 라이브러리가 프레임워크를 끌고 오는지 `mvn dependency:tree -Dincludes=…`를 한 번 실행해 확인합니다. 앞에서 근거를 찾지 못했고 `framework.transitive`가 `off`가 아닐 때만 합니다. 미리 보기 실행(dry run)이거나, 실제 Maven이 아니거나, 업그레이드 예정이면 하지 않습니다. |
| 2.1.1 | `_tree_targets` | `sbmig/analyze/framework.py` | 의존성 트리를 어느 pom에서 읽을지 정합니다. MSA에서 루트 집계 pom이 모든 서비스를 묶지 않으면 서비스마다 따로 실행합니다. |
| 2.2 | `decide_scope` | `sbmig/analyze/framework.py` | 간접 근거를 더한 뒤 범위를 다시 정하고 `profile.json`을 다시 씁니다. `transitive` 근거는 `framework.transitive: apply`일 때만 적용됩니다. |
| 2.3 | `check_analysis` | `sbmig/loop/framework_floor_step.py` | 프로젝트의 프레임워크 버전이 하한보다 낮은지 비교합니다. 전환이 트리를 바꾼 실행은 접수에서 이미 비교했으므로 하지 않습니다. 설정한 아티팩트로 답이 없으면 groupId만 다른 선언을 보고, 그래도 항목이 없으면 업그레이드가 올릴 선언을 봅니다. 그것도 없으면 `unknown`입니다. |
| 2.3.1 | `analysis_items` | `sbmig/analyze/framework_floor.py` | 분석이 찾은 프레임워크 선언과 jar에서 버전을 비교할 항목을 만듭니다. `direct` 근거는 빌드에 드는 pom의 것만 넣습니다. 버전은 캡처에 Maven이 정한 값이 있으면 그 값을 씁니다. |
| 2.3.2 | `_warn_upgrade_floor` | `sbmig/loop/framework_floor_step.py` | 하한 설정이 잘못되어 올릴 수 있는 프로젝트가 모두 거절될 때 경고합니다. 하한이 `upgrade.min_version`보다 낮지 않으면 그렇게 됩니다. 경고는 실행마다 한 번만 합니다. |
| 2.4 | `Orchestrator._mark_upgraded` | `sbmig/loop/orchestrator.py` | 업그레이드 예정인 실행이라고 프로필에 표시합니다. `way=upgrade`, `fix_loop=upgrade.fix_loop`, `scope=jdk-jakarta`로 적습니다. 분석이 근거를 찾지 못했으면 접수가 찾은 core 아티팩트를 근거로 넣습니다. |
| 2.4.1 | `upgrade_reason` | `sbmig/plan/planner.py` | 계획의 노트에 쓰일 `framework upgrade planned: <버전> on Spring Boot <버전> …` 문장을 만듭니다. |
| 2.5 | `Orchestrator._upgrade_not_applied` | `sbmig/loop/orchestrator.py` | 업그레이드를 골랐지만 올리지 않는다는 인수인계 줄과 저널 `framework_upgrade_skipped`를 남깁니다. 접수에서는 올리기로 정하지 않았지만 분석이 프레임워크를 찾은 경우입니다. |
| 2.6 | `_framework_undecided` | `sbmig/loop/orchestrator.py` | 프레임워크를 쓰는지 알 수 없는 실행이면 True를 돌려줍니다. 프레임워크를 찾지 못했고 부모 pom도 의존성 트리도 읽지 못한 경우입니다. 그때는 플래그 `framework-unchecked`와 확인을 부탁하는 줄을 남깁니다. |
| 2.7 | `framework_followup` | `sbmig/analyze/framework.py` | 프레임워크를 찾았을 때 보고서의 인수인계에 넣을 한국어 한 줄을 만듭니다. |
| 3 | `Orchestrator._evaluate_advisories` | `sbmig/loop/orchestrator.py` | 지원이 끝난 라이브러리 가운데 이 프로젝트가 쓰는 것을 찾아 권고 목록을 만듭니다. 권고는 계획, LLM 프롬프트의 힌트, 라이브러리 마무리, 보고서에 쓰고 빌드를 막지 않습니다. 프레임워크 실행이면 아래 함수들로 프레임워크가 쓰는 라이브러리의 권고를 뺍니다. |
| 3.1 | `Orchestrator._framework_kept_out` | `sbmig/loop/orchestrator.py` | 프레임워크가 쓰는 라이브러리(`framework.runs_on`)의 권고를 목록에서 뺍니다. 이 라이브러리는 마무리에서 한 줄로 따로 알립니다(13.2절). |
| 3.2 | `split_findings` | `sbmig/analyze/framework_libs.py` | 권고를 두 묶음으로 나눕니다. 하나는 그대로 보여 줄 권고이고, 다른 하나는 프레임워크가 쓰는 라이브러리라서 뺄 권고입니다. |

**읽는 것 / 쓰는 것.** 설정은 `framework.artifacts`, `framework.scope`, `framework.transitive`, `framework.name`,
`framework.fix_loop`, `framework.min_supported_version`, `framework.runs_on`을 읽습니다. 실행 폴더에서는 `profile.json`과
`logs/effective-depmgmt.json`을 씁니다. 저널에는 `framework_project` {`scope`, `artifacts`, `evidence`, `unchecked`, `reason`, `name`,
`fix_loop`, `way`}, `framework_check` {`found: false`}, `framework_floor` {`checked`: `analysis`}, `framework_libraries_kept`가 남습니다.
플래그는 `framework-project`(주의 코드가 아닙니다), `framework-unchecked`, `framework-version-unsupported`입니다. 인수인계의 프레임워크
줄은 ADF, Struts 1, 버전 거절, 소스 없는 reactor를 알리는 줄 바로 뒤(`Orchestrator._first_lines_end`)에 들어갑니다.

**멈추거나 실패하는 경우.** 버전 하한 판단이 `below`면 2절과 똑같이 거절합니다. 프레임워크 실행으로 표시하기 전에 끝나고 종료 코드는
3입니다. 검사 도중 예외가 나면 실행을 멈추지 않고 로그에 경고 한 줄만 남깁니다.

## 6. 계획: 줄인 범위의 계획

**언제 도는지.** `Orchestrator._step_plan`이 부르는 `build_plan`에서 `profile.reduced_scope`가 True일 때 이 계획을 씁니다. 범위가
`jdk-jakarta`인 실행을 말하며, `reduced` 방식과 업그레이드 예정 실행이 모두 여기로 옵니다. 범위가 `full`인 실행(전환한 트리,
`framework.scope: full`, 프레임워크가 없는 프로젝트)은 [02-migration.md](02-migration.md)의 계획을 따릅니다.

줄인 범위의 계획에는 재구성, 구조 검토, `transform.compile`이 없습니다. 부모 pom과 프레임워크 버전은 그대로 둡니다. 단계는
`transform.rewrite[@svc]`, `transform.jsp_jakarta`, (업그레이드 예정이면) `transform.framework_upgrade`, `verify.build[@svc]`
순서로 돕니다. MSA는 서비스마다 단계를 만듭니다. 다만 루트 집계 pom이 서비스를 모두 묶고 있으면 루트에서 한 번만 실행합니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `build_plan` | `sbmig/plan/planner.py` | 실행할 단계의 목록인 계획을 만듭니다. 줄인 범위면 범위를 알리는 노트를 맨 앞에 넣고, `_reduced_steps`로 단계를 만든 뒤 `plan.scope = "jdk-jakarta"`로 둡니다. |
| 1.1 | `_scope_note` | `sbmig/plan/planner.py` | 계획의 첫 노트를 만듭니다. 업그레이드 예정이면 올릴 버전과, 수정 루프가 `upgrade.fix_loop`를 따른다는 내용을 씁니다. 아니면 "Java 21과 jakarta 레시피, 그다음 수정 루프가 있는 검증 빌드"라는 고정 문장을 씁니다. 이 문장은 `framework.fix_loop`를 읽지 않으므로, 수정 루프를 끈 기본 `reduced` 실행에도 똑같이 나옵니다. 실제로 수정 루프를 할지는 10절의 `no_fix_loop`가 정합니다. |
| 1.2 | `_reduced_steps` | `sbmig/plan/planner.py` | 줄인 범위에서 실행할 단계를 순서대로 만듭니다. |
| 1.2.1 | `upgraded_profile` | `sbmig/plan/planner.py` | 업그레이드 예정인 실행인지 프로필의 `way`가 `upgrade`인지로 확인합니다. 그렇다면 레시피 묶음을 `_upgrade_buckets`로 정합니다. |
| 1.2.2 | `_reduced_buckets` | `sbmig/plan/planner.py` | 프레임워크를 그대로 두는 실행에서 돌릴 레시피를 `framework.recipe_sets`(기본 `jdk21`, `jakarta`)에서 고릅니다. EE javax import가 없는 순수 Java 프로젝트에는 jakarta를 넣지 않습니다. 쓰는 라이브러리를 보고 정하는 세트도 넣지 않습니다. |
| 1.2.3 | `_upgrade_buckets` | `sbmig/plan/planner.py` | 업그레이드 예정 실행에서 돌릴 레시피를 고릅니다. `upgrade.recipe_sets`가 있으면 그 세트를 쓰고, 없으면 그 케이스의 전체 이관 세트를 씁니다. 지원이 끝난 라이브러리용 세트는 빼고 안내만 합니다. |
| 1.2.4 | `_reduced_transform_step` | `sbmig/plan/planner.py` | `transform.rewrite` 단계를 만듭니다. 적용할 레시피가 없으면 단계를 빼고 노트를 남깁니다. |
| 1.2.5 | `_verify` | `sbmig/plan/planner.py` | 마지막 검증 빌드인 `verify.build` 단계를 만듭니다. |
| 2 | `Orchestrator._advise_plan` | `sbmig/loop/orchestrator.py` | `plan.advisor: llm`이면 계획을 LLM에 보여 주고 더할 레시피를 묻습니다. 기본 설정에서는 묻지 않습니다. 켜져 있어도 줄인 범위 실행과 미리 보기 실행에서는 LLM을 부르지 않습니다. |
| 3 | `Orchestrator._target_boot_lines` | `sbmig/loop/orchestrator.py` | 사내 부모 pom이 관리하는 Boot 버전이 `target.spring_boot_version`과 다르면 로그에 경고를, 저널에 `target_boot`를 남깁니다. 메이저 버전까지 다르면 인수인계 줄도 씁니다. 레시피는 설정 값의 메이저 버전으로 옮기기 때문입니다. `artifacts.parent_manages_spring_boot`가 false이면 로그 경고만 남깁니다. 범위가 `full`이 아니면 아무것도 하지 않고 끝납니다. |

`transform.jsp_jakarta`는 계획에 jakarta 레시피(업그레이드 예정이면 Boot 4 세트도)가 있고 JSP가 있을 때만 들어갑니다.
`layout.jsp_jakarta_rename: false`면 단계 대신 노트가 남습니다.

**읽는 것 / 쓰는 것.** 설정은 `framework.recipe_sets`, `upgrade.recipe_sets`, `layout.jsp_jakarta_rename`,
`plan.compile_after_rewrite`를 읽습니다. 마지막 설정은 줄인 범위에서 쓰지 않으며, 쓰지 않는다는 노트만 남습니다. 결과는 `plan.json`과
저널 `plan` {`scope`, `name`, `fix_loop`}에 남습니다.

**멈추거나 실패하는 경우.** 이 단계에서 프레임워크 때문에 멈추는 경우는 없습니다.

## 7. 정규화: 모듈 밖 폴더에서 빌드하는 모듈

**언제 도는지.** `Orchestrator._step_plan`의 끝에서 `Orchestrator._normalize_layout`을 부릅니다. 그 직전에 `Orchestrator._packaging_observe`가
프로젝트의 복사본을 변환 전 상태로 빌드해, 산출물 안의 항목마다 어느 원본 파일에서 왔는지 적은 목록(`logs/asis-artifacts.json`)을 만듭니다.
기본 설정(`packaging_check.mode: auto`)에서는 pom의 표준이 아닌 폴더 설정이나 플래그 `hollow-reactor` 같은 근거가 있을 때만 만듭니다. 이 문서에서 산출물은 빌드가 만든 jar, war, ear입니다. 정규화를 할지는 `wanted`가 정합니다. 흐름이 `full`이고 `normalize.mode: auto`이며 변환 전 산출물
목록이 있어야 합니다. 미리 보기 실행(dry run)이나 처리 방법이 `convert`인 실행에서는 하지 않고, 한 실행에서 한 번만 합니다. 줄인 범위
실행은 처리 방법이 `upgrade`나 `reduced`이고 `normalize.framework`가 켜져 있을 때만 돕니다.

그래서 이 단계는 보통 이관, 프레임워크 업그레이드, 줄인 범위 실행에서 돕니다.

어떤 모듈은 모듈 밖 폴더(`../DEV/src` 같은 곳)의 파일로 jar나 war를 만듭니다. 정규화는 그 파일을 모듈의 표준 폴더(`src/main/java` 같은 곳)로
옮기고, pom에서 바깥 경로 설정을 지웁니다. 그런 다음 옮긴 트리를 원래 방식대로 다시 빌드해 첫 목록과 비교합니다. 빠진 항목과 새로 생긴 항목을
모두 찾고, 항목의 내용까지 비교합니다. 결과는 세 가지입니다.

- 모두 같으면 옮긴 트리로 분석과 계획을 처음부터 다시 합니다.
- 클래스, 배포 서술자(`web.xml` 등), `web.xml`이 가리키는 설정 파일은 모두 같고 그 밖의 파일(페이지, 리소스, 함께 만드는 다른 산출물)만 조금
  다르면, 옮긴 채로 똑같이 진행하고 다른 파일을 보고서의 「확인해 주세요」에 알립니다. 한도는 `normalize.keep_differences`이고, 기본은 종류별로 그
  종류 항목의 10%입니다. 10%가 한 개보다 적어도 한 개까지는 받아들입니다.
- 클래스나 위의 설정 파일이 하나라도 다르거나, 그 밖의 파일이 한도보다 많이 다르거나, 산출물을 다시 만들지 못하면 모두 되돌립니다.

되돌린 뒤 프레임워크 프로젝트 실행, 모듈에 소스가 없는 프로젝트, 재구성이 소스를 옮기는 실행은 그 자리에서 멈춥니다. 폴더 구조를 그대로 두는
일반 실행은 바깥 폴더를 이관 뒤에도 쓰므로 계속합니다. 멈춘 이유는 보고서의 「확인해 주세요」 첫 항목에 한 번만 적습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._normalize_layout` | `sbmig/loop/orchestrator.py` | `normalize_layout`을 불러 정규화를 시도합니다. 통과하면 True를 돌려줍니다. |
| 1.1 | `normalize_layout` | `sbmig/loop/normalize_step.py` | 옮길 파일을 정하고, 옮기고, 다시 빌드해 산출물이 같은지 비교하고, 결과를 기록합니다. `few_differences`가 받아들이는 것보다 많이 다르거나 다시 빌드하지 못하면 되돌립니다. 되돌리지 못하면 RuntimeError를 던집니다. |
| 1.1.1 | `wanted` | `sbmig/loop/normalize_step.py` | 이 실행에서 정규화를 해도 되는지 위의 조건으로 확인합니다. |
| 1.1.2 | `joined_modules` | `sbmig/loop/normalize_step.py` | 접수가 `<parent>`만 보고 루트 pom에 더 넣은 모듈을 골라냅니다. 정규화는 이 모듈의 파일을 옮기지 않습니다. 이런 모듈까지 세면 옮길 모듈이 둘이 되어 원래 되던 정규화를 하지 못합니다. |
| 1.1.3 | `candidate_entries` | `sbmig/restructure/normalize.py` | 첫 산출물 목록에서 모듈 밖의 파일로 만든 항목을 모듈별로 찾습니다. 하나도 없으면 정규화를 하지 않고, 하지 않은 이유를 로그와 저널(`layout_normalize_none`)에 남깁니다(`_nothing`). |
| 1.1.3.1 | `proof_listing` | `sbmig/restructure/normalize.py` | 옮길 파일을 정할 때와 다시 빌드한 결과를 비교할 때 쓸 목록을 만듭니다. 원래 산출물 목록에 두 가지를 더합니다. 첫째, 클래스 폴더의 `.java` 항목을 나눕니다. 같은 산출물에 클래스가 없으면 리소스 항목으로 넣고, 클래스가 있으면 소스 사본으로 보고 뺍니다(`with_java`, `java_split`). 둘째, `WEB-INF/lib`의 jar 가운데 올린 파일과 바이트가 같은 것을 옮길 파일로 넣습니다. |
| 1.1.4 | `plan_normalization` | `sbmig/restructure/normalize.py` | 어떤 파일을 어디로 옮길지 계획합니다. 프로젝트의 `.gitignore`에 걸려 git이 추적하지 않는 파일은 옮기지 않고 복사하도록 표시합니다. 원래 파일은 제자리에 둡니다. |
| 1.1.5 | `edit_pom` | `sbmig/restructure/normalize.py` | 모듈 pom에서 바깥 소스, 리소스, war 설정을 지운 새 내용을 만듭니다. 산출물 목록으로 설명되지 않는 설정은 지우지 않습니다. |
| 1.1.5.1 | `other_module_inputs` | `sbmig/restructure/normalize.py` | 다른 모듈의 pom이 읽는 프로젝트 안의 폴더를 찾습니다. 이 모듈의 폴더 자체는 뺍니다. 곧 지울 antrun이 그 폴더에 넣던 파일이 있으면 `fed_entries`가 파일 이름으로 풀어 기록합니다. |
| 1.1.3.2 | `outdated_why` | `sbmig/restructure/normalize.py` | 첫 목록에 `outdated_deleted`가 있을 때, 파일을 옮기지 않는 이유를 한 줄로 만듭니다. 원래 빌드를 다시 돌렸더니 war 플러그인이 다른 빌드 단계가 넣은 파일을 지웠다는 뜻입니다. |
| 1.1.6 | `uncompiled_sources` | `sbmig/restructure/normalize.py` | 지우려는 컴파일 설정의 소스 폴더에서, 산출물 목록으로 설명되지 않는 java 파일을 찾습니다. 원래 빌드 로그에 컴파일 오류가 있고 `normalize.uncompiled`가 켜져 있으면 그 파일도 소스로 옮깁니다. 아니면 정규화를 거절합니다. |
| 1.1.6.1 | `uncompiled_record` | `sbmig/restructure/normalize.py` | 원래 빌드가 컴파일하지 못해 폴더만 보고 옮긴 소스를 기록 한 줄로 만듭니다. 소스의 수와 이름, 첫 오류가 들어갑니다. 그 소스의 java 사본이 산출물에 몇 개 들어 있었는지도 셉니다. |
| 1.1.7 | `_apply` | `sbmig/loop/normalize_step.py` | 계획대로 파일을 옮기고 pom을 쓴 뒤 커밋합니다. 덮어쓸 파일은 먼저 실행 폴더에 저장해 둡니다. |
| 1.1.8 | `_prove` | `sbmig/loop/normalize_step.py` | 옮긴 트리가 원래와 같은 산출물을 만드는지 확인합니다. 트리의 복사본을 원래 방식대로 다시 빌드해 목록을 만들고 첫 목록과 비교합니다. |
| 1.1.8.1 | `Orchestrator._packaging_observe_run` | `sbmig/loop/orchestrator.py` | 프로젝트의 복사본을 만들어 변환 전 상태로 빌드하고 산출물 목록을 남깁니다. 옮긴 트리를 다시 빌드해 비교할 때는 `proof=True`로 부릅니다. |
| 1.1.8.2 | `few_differences` | `sbmig/restructure/normalize.py` | 산출물의 다른 항목을 종류별로 세어, 옮긴 채로 둘 만큼 적은지 답합니다. 클래스, 배포 서술자, `web.xml`이 가리키는 설정 파일이 하나라도 다르면 아니라고 답합니다. 그 밖의 파일은 종류별로 다른 항목 수가 `normalize.keep_differences` 한도 안이어야 합니다. |
| 1.1.9 | `_undo` | `sbmig/loop/normalize_step.py` | 클래스가 다르거나, 다른 항목이 한도보다 많거나, 산출물을 다시 만들지 못했을 때 트리를 정규화 전 커밋으로 되돌립니다. git이 추적하지 않아 복사해 둔 파일은 직접 지웁니다. |
| 1.1.10 | `_undone` | `sbmig/loop/normalize_step.py` | 정규화를 되돌린 이유와 다른 파일 10개까지를 저널과 `report.layout_normalization`에 남깁니다. 플래그도 붙이고, 인수인계 줄에는 이유만 씁니다. 이 기록을 보고 `stop_run`이 실행을 멈춥니다. |
| 2 | `Orchestrator._after_normalize` | `sbmig/loop/orchestrator.py` | 정규화가 통과한 뒤, 옮긴 트리로 분석(`Orchestrator._step_analyze`)과 계획(`Orchestrator._step_plan`)을 다시 합니다. 그 전에 보고서를 첫 분석 직전으로 되돌리고 플래그를 붙입니다. |
| 3 | `Orchestrator._finalize_normalization` | `sbmig/loop/orchestrator.py` | 실행이 끝날 때 `finalize_lines`를 불러 정규화 결과를 인수인계에 씁니다. 정규화가 통과한 실행에서만 부릅니다. |
| 3.1 | `finalize_lines` | `sbmig/loop/normalize_step.py` | 정규화 기록으로 줄을 만들어 인수인계 맨 앞에 넣습니다. 첫 줄은 어느 폴더에서 파일 몇 개를 모듈로 옮겼는지 적은 요약입니다. |
| 3.1.1 | `_tell_differences` | `sbmig/loop/normalize_step.py` | 옮긴 채로 두었지만 다시 만든 산출물이 원래와 다른 실행에 플래그 `layout-differs`와 인수인계 한 줄을 남깁니다. 차이가 없던 실행에는 아무것도 하지 않습니다. |
| 4 | `Orchestrator._stop_not_normalized` | `sbmig/loop/orchestrator.py` | 모듈 밖 폴더의 파일을 모듈 안으로 옮기지 못했으면 계획 단계 끝에서 실행을 멈춥니다. 그 뒤로는 빌드도 LLM 호출도 하지 않습니다. `normalize.on_failure`가 `continue`이거나 폴더 구조를 그대로 두는 일반 실행이면 그대로 진행합니다. |
| 4.1 | `stop_run` | `sbmig/loop/normalize_step.py` | 되돌렸거나 옮기지 않은 기록이 있을 때 중단 사유를 만들고 기록합니다. 같은 이유를 말하는 인수인계 줄은 지워서 사유를 한 번만 말합니다. 어느 모듈인지 알기 전에 실패한 기록이면 멈추지 않습니다. |

**읽는 것 / 쓰는 것.** 설정은 `normalize.mode`, `normalize.framework`, `normalize.keep_differences`, `normalize.on_failure`, `packaging_check.*`(시간 상한)를 읽습니다. 실행 폴더에서는
`logs/asis-artifacts.json`을 쓰고, 통과하면 `normalize/asis-artifacts-first.json`이, 증명에 실패하면 `normalize/proof-artifacts.json`이
남습니다. 여기서 증명은 옮긴 트리를 다시 빌드해 첫 목록과 비교하는 일입니다. 커밋은 `normalize: <module> builds from its own folders`입니다. 저널에는 `layout_normalize_applied`, `layout_normalized`,
`layout_normalize_undone`, `layout_normalize_refused`, `layout_normalize_none`, `replan`이 남습니다. 보고서에는 `report.layout_normalization`이 채워지고 플래그
`layout-normalized`가 붙습니다. 다른 항목이 있는 채로 둔 실행에는 `layout-differs`도 붙습니다.

**멈추거나 실패하는 경우.** 계획을 세우지 못하거나, 시간이 60초보다 적게 남았거나, 증명에 실패하면 되돌린 뒤 실행을 멈춥니다
(`normalize.on_failure: stop`, 기본값). 모듈 밖의 파일이 그대로 남은 채로는 이관한 결과가 될 수 없기 때문입니다. 다만 폴더 구조를 그대로 두고 pom만 고치는 일반 프로젝트는 바깥 폴더가 이관 뒤에도 그대로 쓰이므로 멈추지 않고 계속합니다. 값이 `continue`이면
되돌린 뒤 원래 구조로 계속합니다. 옮길 것이 없었던 실행은 그대로 진행합니다. `KeyboardInterrupt`와 SIGTERM은 되돌린 뒤 다시 던지므로, 실행은 다른 곳에서 중단했을 때와
똑같이 끝납니다. 되돌리기 자체가 실패하면 RuntimeError가 나고 `_run_guard`가 중단으로 기록합니다.

## 8. 변환 묶음: 줄인 범위에서 다른 점

### 8.1 `transform.rewrite`

**언제 도는지.** 계획에 이 단계가 있으면 돕니다. 하는 일은 [02-migration.md](02-migration.md)의 레시피 단계(`Orchestrator._step_rewrite`,
OpenRewrite 한 번)와 같습니다. 여기에는 줄인 범위(`Orchestrator.reduced_scope`가 True)에서 다른 점만 적습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_rewrite` | `sbmig/loop/orchestrator.py` | 레시피를 한 번 실행하고 `rewrite: <step>`으로 커밋합니다. |
| 1.1 | `Orchestrator._write_encodings_reduced` | `sbmig/loop/orchestrator.py` | 레시피를 돌리기 전에 소스의 인코딩을 pom에 적습니다. MS949나 EUC-KR 소스가 있는 모듈의 pom에 `project.build.sourceEncoding`을 씁니다. 줄인 범위에는 재구성이 없어서 여기서 합니다. |
| 1.2 | `Orchestrator._align_asis_parent_and_retry` | `sbmig/loop/orchestrator.py` | 보통 이관에서, 저장소에 없는 as-is 부모 버전을 맞춘 뒤 레시피를 다시 실행하는 함수입니다. 줄인 범위는 부모를 그대로 두므로 부르지 않습니다. |
| 1.3 | `Orchestrator._report_parse_problems` | `sbmig/loop/orchestrator.py` | OpenRewrite가 읽지 못한 파일을 알립니다. 줄인 범위에서는 그 파일이 결과에 그대로 남으므로 인수인계 줄도 남깁니다. |
| 1.4 | `Orchestrator._restore_scopes_reduced` | `sbmig/loop/orchestrator.py` | 원래 `provided`였던 의존성 범위를 레시피가 `compile`로 바꿨으면 되돌리고 커밋합니다. |
| 1.5 | `Orchestrator._check_parent_in_rewrite` | `sbmig/loop/orchestrator.py` | 레시피가 부모 pom을 찾지 못해 실패했는지 확인합니다. 줄인 범위에서는 어떤 부모든 찾지 못하면 실행을 중단합니다. |
| 1.5.1 | `Orchestrator._reduced_parent_abort` | `sbmig/loop/orchestrator.py` | 부모 pom을 찾지 못한 실행을 LLM 없이 중단합니다. 사유는 `reduced_parent_reason`이 만듭니다. |
| 1.5.2 | `reduced_parent_reason` | `sbmig/analyze/framework.py` | 부모 pom을 받지 못해 멈출 때 쓸 영어 사유를 만듭니다. |

성공한 레시피의 id는 `_recipes_applied`에 쌓입니다. 레시피가 돌지 못하면 `_recipes_missing`에 이유가 남고, 업그레이드 단계가 이 값을
확인합니다(8.3절).

### 8.2 `transform.jsp_jakarta`

**언제 도는지.** 계획에 이 단계가 있을 때 돕니다. OpenRewrite는 JSP를 읽지 않습니다. 그래서 이 단계가 JSP와 태그 파일에 있는 javax EE
이름만 그 자리에서 jakarta로 바꿉니다. 단계의 종류는 `StepKind.RESTRUCTURE`지만 재구성은 하지 않습니다.
`Orchestrator._step_restructure`가 모드 `jsp_jakarta`를 보고 바로 이 함수로 넘깁니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_restructure` | `sbmig/loop/orchestrator.py` | 단계의 모드를 보고 맞는 함수로 넘깁니다. `jsp_jakarta`면 `_step_jsp_jakarta`, `framework_upgrade`면 `_step_framework_upgrade`를 부릅니다. |
| 2 | `Orchestrator._step_jsp_jakarta` | `sbmig/loop/orchestrator.py` | JSP의 javax 이름을 jakarta로 바꾸는 단계입니다. 바꾼 것이 있으면 `transform: JSP javax → jakarta`로 커밋합니다. 미리 보기 실행(dry run)이거나 `layout.jsp_jakarta_rename: false`면 노트만 남깁니다. |
| 2.1 | `rename_jsp_files` | `sbmig/restructure/jsp_jakarta.py` | 트리의 JSP와 태그 파일을 읽어 javax EE 이름을 바꿉니다. 바꾸지 못한 파일은 `failed`로 돌려줍니다. |
| 2.2 | `Orchestrator._jsp_jakarta_note` | `sbmig/loop/orchestrator.py` | 몇 개의 파일에서 몇 군데를 바꿨는지 단계 노트에 남깁니다. 보고서가 이 노트를 읽습니다. |

**멈추거나 실패하는 경우.** 이 단계는 실패해도 노트만 남기고 True를 돌려줍니다. JSP에 javax 이름이 남은 채로 검증 빌드로 넘어갑니다.

### 8.3 `transform.framework_upgrade` (upgrade)

**언제 도는지.** 업그레이드 예정인 실행의 계획에만 있고, 레시피 다음에 돕니다. 레시피는 올라온 그대로의 트리에서 javax를 jakarta로
바꾸고, 이 단계는 그 결과에서 프레임워크 버전을 올립니다. 다음 경우에는 건너뜁니다.

- 접수에서 업그레이드하기로 정하지 않았으면 노트만 남깁니다.
- 미리 보기 실행(dry run)이면 저널 `framework_upgrade_skipped` {`reason: dry_run`}만 남깁니다.
- 레시피가 돌지 못했으면(`_recipes_missing`) 올리지 않습니다. 소스는 아직 javax를 쓰는데 프레임워크만 jakarta를 쓰는 버전이 되면
  `reduced`보다 나쁜 결과가 되기 때문입니다. 이유 코드는 `recipes did not run`입니다.
- 파이프라인이 바꿀 것이 없다고 답해도(`upgraded=False`) 건너뜁니다. 이유 코드는 `nothing to change`입니다.

건너뛰면 `Orchestrator._upgrade_skipped`가 `Orchestrator._upgrade_back_to_reduced`를 불러 프로필을 `reduced` 방식으로 되돌립니다.
`way`를 비우고, 수정 루프는 `framework.fix_loop`를 따르게 합니다. 계획의 범위 노트와 인수인계의 프레임워크 줄도 실제로 한 일에 맞게
바꿉니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_framework_upgrade` | `sbmig/loop/orchestrator.py` | 고칠 내용을 계산하고, 검사하고, 파일에 쓰고, 커밋합니다. 실패하면 레시피가 남긴 상태로 되돌리고 `_RunAborted`로 실행을 끝냅니다. |
| 1.1 | `Orchestrator._asis_poms` | `sbmig/loop/orchestrator.py` | 지금 트리에 있는 pom마다, 처음 올라온 내용을 as-is 스냅샷 커밋에서 읽습니다. 프로젝트가 직접 고정한 버전과 레시피가 쓴 버전을 구별하는 데 씁니다. |
| 1.2 | `generated_root_option` | `sbmig/loop/upgrade.py` | 결과를 넘기기 전에 지울 임시 루트 pom이 있으면 그 경로를 `upgrade_project`의 옵션으로 돌려줍니다. 업그레이드는 그 pom을 고치지도 보고하지도 않습니다. |
| 1.2.1 | `Orchestrator.generated_root_will_go` | `sbmig/loop/orchestrator.py` | 접수가 만든 루트 pom을 마지막에 지울 실행이면 True를 돌려줍니다. 그 pom이 최상위 pom 하나만 나열하고, 범위가 `jdk-jakarta`이며, 처리 방법이 `convert`가 아니어야 합니다. 프로필 안에서만 나열된 모듈과 `<parent>`로만 이어져 더 넣은 모듈은 세지 않습니다. |
| 1.3 | `upgrade_project` | `sbmig/fwupgrade/pipeline.py` | 트리 전체에서 무엇을 고칠지 편집 목록을 만듭니다. 파일에는 쓰지 않습니다. 안에서 하는 일은 9절에서 설명합니다. |
| 1.4 | `check_result` | `sbmig/fwupgrade/pipeline.py` | 파일에 쓰기 전에, 편집 목록에 서로 어긋나는 것이 없는지 검사합니다. 문제 문장의 목록을 돌려주며, 하나라도 있으면 업그레이드는 실패입니다. 검사하는 내용은 9절 끝에 있습니다. |
| 1.5 | `Orchestrator._upgrade_skipped` | `sbmig/loop/orchestrator.py` | 레시피가 돌지 못했거나 바꿀 것이 없으면 프레임워크를 올리지 않고 실행을 계속합니다. 저널 `framework_upgrade_skipped`와 인수인계 한 줄을 남깁니다. |
| 1.5.1 | `Orchestrator._upgrade_back_to_reduced` | `sbmig/loop/orchestrator.py` | 건너뛴 실행의 분석 결과와 계획 노트를 `reduced` 방식으로 되돌립니다. 그 뒤 수정 루프를 돌릴지는 `framework.fix_loop`를 따릅니다. 인수인계의 프레임워크 줄도 실제로 한 일에 맞게 바꿉니다. 접수에서 건너뛸 때는 아직 분석 결과가 없어서 아무 일도 하지 않습니다. |
| 1.6 | `Orchestrator._upgrade_apply_and_commit` | `sbmig/loop/orchestrator.py` | 편집을 파일에 쓰고 업그레이드 커밋을 만듭니다. 쓰기 전에 바뀔 파일을 모두 실행 폴더에 복사해 둡니다. |
| 1.6.1 | `EditApplier.check` | `sbmig/loop/upgrade.py` | 편집을 쓰기 전에 하나하나 안전한지 검사하고, 바뀔 파일과 새로 생길 파일의 목록을 정합니다. 문제가 있으면 아무것도 쓰지 않고 `ApplyRefused`를 던집니다. 모르는 편집 종류, 절대 경로, `..`나 `.git` / `.sbmig`로 시작하는 경로, 링크를 지나는 경로를 거절합니다. 한 경로에 편집이 둘이거나, 없는 파일을 옮기거나 지우거나, 이미 있는 파일 위로 옮기는 편집도 거절합니다. |
| 1.6.2 | `hidden_existing` | `sbmig/loop/upgrade.py` | 나중에 되돌릴 수 없는 파일을 찾습니다. 바꿀 기존 파일인데 단계 전 커밋에는 없고 무시 규칙에 가려진 파일입니다. 이런 파일이 있으면 쓰기 전에 멈춥니다. |
| 1.6.3 | `sigterm_as_interrupt.__enter__` | `sbmig/loop/upgrade.py` | 파일을 바꾸는 동안 SIGTERM이 와도 되돌릴 수 있게 합니다. 첫 복사부터 커밋이나 되돌리기가 끝날 때까지 메인 스레드의 SIGTERM을 `KeyboardInterrupt`로 바꿉니다. 두 번째 SIGTERM은 무시해서 되돌리기가 끊기지 않게 합니다. 메인 스레드가 아니면 아무것도 하지 않습니다. |
| 1.6.4 | `EditApplier.apply` | `sbmig/loop/upgrade.py` | 바뀔 파일을 `upgrade/asis/`에 복사하고 `upgrade/apply.json`(`state: applying`)을 쓴 뒤 편집을 씁니다. `upgrade/asis/`가 이미 있으면 아무것도 쓰지 않고 거절합니다. 안에서 예외가 나면 스스로 되돌리고 `ApplyFailed`를 던집니다. `KeyboardInterrupt` 같은 중단은 되돌린 뒤 그대로 다시 던집니다. |
| 1.6.5 | `Orchestrator._upgrade_add_created` | `sbmig/loop/orchestrator.py` | 업그레이드가 새로 만든 파일을 git index에 넣습니다. 무시 규칙에 걸리는 파일도 넣습니다. |
| 1.6.6 | `EditApplier.rollback` | `sbmig/loop/upgrade.py` | 커밋에 실패했을 때 파일을 업그레이드 전으로 되돌립니다. `apply`가 이미 되돌렸으면 부르지 않습니다. 복사본의 내용과 권한까지 되살리고, 편집이 만든 파일과 빈 폴더를 지웁니다. 다 되돌리지 못하면 표시 파일을 `state: incomplete`로 남깁니다. |
| 1.6.7 | `Orchestrator._upgrade_git_back` | `sbmig/loop/orchestrator.py` | 실패한 업그레이드의 커밋과 index를 단계 전 커밋으로 되돌립니다. 레시피의 커밋은 남습니다. |
| 1.6.8 | `EditApplier.finish` | `sbmig/loop/upgrade.py` | 커밋이 끝난 뒤 복사본과 표시 파일을 지웁니다. |
| 1.7 | `Orchestrator._upgrade_done` | `sbmig/loop/orchestrator.py` | 업그레이드 결과를 기록합니다. 코드 변경 화면의 기준 커밋은 바꾸지 않습니다. 제자리에서 고친 것이라 레시피가 바꾼 내용과 함께 보입니다. |
| 1.7.1 | `upgrade_info` | `sbmig/loop/upgrade.py` | 보고서에 들어갈 업그레이드 기록 `report.upgrade`(`UpgradeInfo`)를 만듭니다. 확인 항목은 업그레이드 규칙 파일의 `report.max_items`(기본 200)개까지 넣습니다. 전체는 `upgrade/items.json`에 있습니다. |
| 1.7.2 | `generated_app_classes` | `sbmig/loop/upgrade.py` | 업그레이드가 쓴 `.java` 파일 가운데 내용에 `@ImportResource`가 있는 것을 골라, XML 빈을 Java로 옮기는 단계의 후보로 넘깁니다. Boot 방식 모듈에 원래 있던 클래스는 업그레이드가 쓰지 않으므로 들어가지 않습니다. |
| 1.7.3 | `item_dicts` | `sbmig/loop/upgrade.py` | `upgrade/items.json`에 쓸 확인 항목 전체를 만듭니다. |
| 1.8 | `Orchestrator._upgrade_refresh` | `sbmig/loop/orchestrator.py` | 수정 루프가 쓰는 정보를 업그레이드한 트리의 것으로 바꿉니다. 수정 루프에 `report.upgrade`를 넘기고, 의존성에 적을 버전을 찾는 `VersionResolver`를 새 effective pom으로 다시 만듭니다. |
| 1.8.1 | `Orchestrator._effective_pom_after` | `sbmig/loop/orchestrator.py` | 업그레이드한 트리의 effective pom을 `logs/effective-depmgmt-after-restructure.json`에 캡처합니다(저널 `effective_depmgmt_after`). 캡처하지 못하면 None을 돌려주고, as-is 빌드의 값만 씁니다. |

**읽는 것 / 쓰는 것.** 실행 폴더에는 `upgrade/asis/`(쓰는 동안만), `upgrade/apply.json`, `upgrade/summary.json`, `upgrade/items.json`,
`logs/effective-depmgmt-after-restructure.json`이 생깁니다. 커밋은 `upgrade: framework on Spring Boot`입니다. 저널에는 `framework_upgraded`
{`from_version`, `to_version`, `boot_version`, `modules`, `counts`, `items_total`, `kept_xml`, `removed`, `xml_files`, `moved`,
`commit`}, `framework_upgrade_facts`, `framework_upgrade_skipped`, `framework_way` {`way: reduced`}, `framework_upgrade_failed`가 남습니다.
플래그는 `framework-upgraded`(주의 코드가 아닙니다)와 `aborted:upgrade-failed`입니다.

**멈추거나 실패하는 경우.** 파이프라인에서 예외가 나거나, `check_result`가 문제를 찾거나, 쓰기 전에 거절하거나, 쓰기나 커밋에 실패하면 모두
`Orchestrator._upgrade_failed`가 `aborted:upgrade-failed`로 끝냅니다. 사유는 `framework upgrade failed: `로 시작하고, 무엇이 문제였는지와
트리를 어디까지 되돌렸는지 적습니다. 되돌린 결과를 적는 끝부분은 `failed_tail`이 만듭니다. 레시피가 남긴 트리로 되돌렸으면 `kept`나 `restored`이고, 다 되돌리지
못했으면 `lost`이며 이때는 복사본 폴더와 남은 경로를 함께 적습니다. 그 뒤 `_RunAborted`로 실행이 끝나고(종료 코드 3) `_finalize`가 보고서를
남깁니다. `KeyboardInterrupt`도 되돌린 뒤 다시 던집니다.

## 9. 업그레이드 파이프라인 안: `upgrade_project`

**언제 도는지.** 8.3절의 1.3에서 한 번 돕니다. 아래 함수들은 고칠 내용을 `_State` 객체 하나에 모읍니다. 뒤 함수는 앞 함수가 모은 내용을
읽고 이어서 고치므로, 파일 하나에는 편집이 하나만 생깁니다.
프로젝트 파일은 모두 `modules.safe_file`(링크를 거절하고 일반 파일만 받습니다)과 `contextxml.read_xml_bytes`(크기 상한이 있습니다)로
읽습니다. 읽기를 거절한 파일은 건드리지 않고 확인 항목 `UNREADABLE`로 남깁니다. 확인 항목의 글에는 이름과 개수만 있고 값은 없습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `upgradable_summary` | `sbmig/fwupgrade/pipeline.py` | 올릴 모듈이 있는지 레시피가 돈 트리에서 다시 확인합니다. 프레임워크 프로젝트가 아니거나 올릴 것이 없으면 `upgraded=False`와 이유를 돌려줍니다. |
| 2 | `core_published` | `sbmig/fwupgrade/pomplan.py` | 프레임워크의 core 아티팩트가 올릴 버전으로 저장소에 있는지 확인합니다. 없으면 아무것도 바꾸지 않고 `REMOVED_MODULE` 항목만 남깁니다. |
| 3 | `read_tree` | `sbmig/fwupgrade/modules.py` | 루트 pom에서 `<modules>`를 따라가며 pom을 모두 읽습니다. 루트가 임시 루트 pom이면, 그 pom이 처음 나열한 최상위 pom을 루트로 봅니다. |
| 4 | `_survey_xml` | `sbmig/fwupgrade/pipeline.py` | 트리의 모든 `.xml`을 한 번씩 읽어, 모듈마다 어떤 Spring XML이 있고 어떤 프로젝트 클래스가 빈으로 쓰이는지 모읍니다. 읽지 못한 XML이 있으면 모은 정보가 완전하지 않다고 표시합니다. |
| 5 | `_web_module` | `sbmig/fwupgrade/pipeline.py` | `web.xml`이 있는 웹 모듈 하나를 Boot 애플리케이션으로 바꾸는 편집을 만듭니다. 이런 모듈마다 한 번씩 부릅니다. `web.xml`을 읽지 못하면 업그레이드를 실패로 끝냅니다. 반만 바뀐 웹 모듈은 원본보다 나쁘기 때문입니다. |
| 5.1 | `parse_web_xml` | `sbmig/analyze/webxml.py` | `web.xml`에서 서블릿, 필터, 리스너, context-param을 읽습니다. |
| 5.2 | `read_dispatcher` | `sbmig/fwupgrade/dispatcher.py` | DispatcherServlet의 컨텍스트 파일을 읽어 종류(mvc, json, other)를 정하고, Boot에서 대신 쓸 설정 키를 찾습니다. |
| 5.3 | `_context_files` | `sbmig/fwupgrade/pipeline.py` | 루트 컨텍스트 파일(`applicationContext.xml`, `contextConfigLocation`)과 거기서 import하는 파일을 모듈 안에서만 찾습니다. 찾지 못한 위치는 확인 항목으로 남깁니다. |
| 5.4 | `plan_context` | `sbmig/fwupgrade/contextxml.py` | 루트 컨텍스트 XML에서 무엇을 지우고 무엇을 고칠지 계획합니다. Boot가 대신 등록하는 빈, 표준 위치만 읽는 플레이스홀더 설정, 옮길 수 있는 데이터소스를 지웁니다. 남는 파일은 [FW-UPGRADE.md 7절](../FW-UPGRADE.md#7-fixes-in-kept-xml-and-in-logging-configuration)대로 고칩니다. 지워도 되는지 확인하지 못한 빈은 그대로 두고 확인 항목으로 남깁니다. |
| 5.4.1 | `decide` | `sbmig/fwupgrade/datasource.py` | 데이터소스 후보를 보고 `application.properties`로 옮길지 정합니다. 그 빈의 이름이 `dataSource` 참조가 아닌 곳에서도 쓰이면 옮기지 않습니다. |
| 5.5 | `_rewrite_imports` | `sbmig/fwupgrade/pipeline.py` | 웹 루트 아래의 컨텍스트 파일을 리소스 폴더로 옮깁니다. 옮긴 뒤에도 같은 파일을 가리키도록 `<import>`를 `classpath:`로 고칩니다. |
| 5.6 | `plan_web` | `sbmig/fwupgrade/webplan.py` | `web.xml` 하나와 dispatcher 파일을 보고 웹 모듈을 어떻게 편집할지 계획합니다. 등록 클래스, 속성, 옮길 dispatcher 파일, 첫 화면으로 쓰는 환영 파일이 계획에 들어갑니다. |
| 5.7 | `application_names` | `sbmig/fwupgrade/skeleton.py` | 업그레이드가 새로 만드는 클래스들의 패키지와 시작 클래스의 이름을 정합니다. 패키지는 groupId 뒤에 `boot`를 붙인 이름입니다. 프로젝트가 이미 쓰는 패키지면 `boot2`처럼 번호를 붙입니다. 클래스 이름은 artifactId를 `OrderWeb`처럼 단어마다 대문자로 시작하게 붙여 쓰고 뒤에 `Application`을 더한 것입니다. |
| 5.8 | `root_package` | `sbmig/fwupgrade/skeleton.py` | 시작 클래스를 둘 패키지를 정합니다. 프로젝트의 패키지가 모두 groupId 아래에 있으면 groupId의 패키지를 씁니다. 아니면 프로젝트의 패키지들이 함께 쓰는 앞부분을 쓰고, 그 앞부분이 두 조각보다 짧으면 다시 groupId의 패키지를 씁니다. |
| 5.9 | `application_source` | `sbmig/fwupgrade/skeleton.py` | `@SpringBootApplication` 클래스의 소스를 만듭니다. `@ImportResource`에는 다른 파일이 import하지 않는 루트 컨텍스트 파일만 넣습니다. 같은 파일을 두 번 부르면 빈이 두 번 등록되기 때문입니다. 이 클래스는 5.8의 패키지에 두지만, 컴포넌트 스캔은 5.7의 패키지만 읽습니다. |
| 5.10 | `registrations_source` | `sbmig/fwupgrade/skeleton.py` | `web.xml`의 선언을 Java로 옮긴 등록 클래스의 소스를 만듭니다. |
| 5.11 | `survey` | `sbmig/fwupgrade/transactions.py` | 남는 컨텍스트 파일에서 트랜잭션 관리자와 트랜잭션 선언을 찾습니다. |
| 5.12 | `decide` | `sbmig/fwupgrade/transactions.py` | 트랜잭션 관리자가 여럿일 때 어떻게 할지 정합니다. XML의 트랜잭션 선언은 그대로 두고 `spring.autoconfigure.exclude`만 정합니다. XML을 고치거나, `primary`를 붙이거나, 클래스를 만들지는 않습니다. |
| 5.13 | `_merge_props` | `sbmig/fwupgrade/pipeline.py` | 위의 `plan_context`, `plan_web`, `transactions.decide`가 정한 속성과 규칙 파일의 속성을 합쳐 `application.properties`에 덧붙입니다. 같은 키에 다른 값이 두 번 오면 처음 값을 쓰고 `WEB_FOLLOWUP` 항목을 남깁니다. |
| 6 | `_boot_style_module` | `sbmig/fwupgrade/pipeline.py` | 이미 Boot 방식인 모듈의 Spring XML을 아래 `_other_module`로 고칩니다. `application.properties` 같은 설정 파일은 고치지 않습니다. 모듈의 원래 버전이 `upgrade.min_version`보다 낮거나 알 수 없으면, 새 버전에서 열릴 수 있는 주소를 확인 항목으로 알립니다. |
| 7 | `_other_module` | `sbmig/fwupgrade/pipeline.py` | 웹 모듈이 아닌 모듈의 리소스 폴더에 있는 Spring XML을 [FW-UPGRADE.md 7절](../FW-UPGRADE.md#7-fixes-in-kept-xml-and-in-logging-configuration)대로 고칩니다. |
| 7.1 | `fix_spring_xml_report` | `sbmig/fwupgrade/xmlfix.py` | Spring XML 파일 하나를 고칩니다. 사람에게 알릴 것은 이유 코드별로 빈 이름을 모아 돌려줍니다. |
| 8 | `_tree_fixes` | `sbmig/fwupgrade/pipeline.py` | 트리 전체에서 logback 설정을 고치고, 프레임워크의 서비스 XML과 SQL 파일에 XML 네임스페이스(`upgrade.xmlns_base`)를 넣습니다. 서비스 XML이 MongoDB를 조회하면 `MONGO_OPTIONAL` 항목을 남깁니다. |
| 8.1 | `fix_logback` | `sbmig/fwupgrade/xmlfix.py` | logback의 `<logger>` 안에 있는 `<level value="x"/>`를 속성으로 바꿉니다. |
| 8.2 | `add_namespace` | `sbmig/fwupgrade/xmlns.py` | 기본 네임스페이스가 없는 프레임워크 파일의 루트 요소에 `xmlns="<base>/service"` 또는 `/query`를 넣습니다. `upgrade.xmlns_base`가 비어 있으면 넣지 않고 확인 항목으로 남깁니다. |
| 9 | `plan_poms` | `sbmig/fwupgrade/pomplan.py` | 바뀌는 pom의 새 내용을 만듭니다. 프레임워크 계열의 버전을 올리고, 낮추지는 않습니다. 프로젝트 안에서 부모를 따라 올라간 맨 위 pom에는 starter parent 또는 Boot BOM(버전 목록만 담은 pom)과 Java 버전을 넣습니다. Boot가 관리하는 아티팩트, 남는 XML이 쓰는 라이브러리, `failOnMissingWebXml`도 여기서 고칩니다. 프로젝트 밖의 부모는 그대로 두고 `PARENT_KEPT` 항목을 남깁니다. 올릴 버전에 릴리스가 없는 계열 아티팩트는 버전을 두고 `REMOVED_MODULE` 항목을 남깁니다. 웹 모듈도 Boot 방식 모듈도 아닌 모듈에는 `NOT_WEB` 항목을 남깁니다. `<classifier>`가 있는 계열 의존성은 올릴 버전에 classifier 없는 jar만 있으면 `<classifier>`를 지우고 `CLASSIFIER_REMOVED` 항목을 남깁니다. 저장소에서 확인하지 못했으면 그대로 두고 `CLASSIFIER_KEPT` 항목을 남깁니다. `upgrade.drop_classifiers`에 적은 구분자는 저장소에 묻지 않고 지웁니다. `upgrade.group_id`가 있으면, 다른 groupId로 선언한 계열 아티팩트의 `<groupId>`를 그 값으로 바꾸고 `GROUP_CHANGED` 항목을 남깁니다. |
| 9.1 | `_old_builds` | `sbmig/fwupgrade/pomplan.py` | 다른 groupId와 다른 이름으로 올라간 프레임워크의 옛 빌드를 찾습니다. 옛 jar와 새 프레임워크 jar의 클래스 이름을 읽어, 절반 이상이 새 jar에 있으면 가장 많이 든 공식 아티팩트를 고릅니다. jar를 읽지 못하면 그대로 둡니다. |
| 9.2 | `_replace_old_builds` | `sbmig/fwupgrade/pomplan.py` | 찾은 옛 빌드의 선언을 고른 공식 아티팩트로 바꿔 씁니다. pom 계획의 마지막 단계입니다. 같은 목록에 그 아티팩트가 이미 있으면 옛 선언을 지웁니다. |
| 10 | `_safeguards` | `sbmig/fwupgrade/pipeline.py` | 내장 Tomcat에 필요한 보완 클래스 두 가지를 만듭니다. forward 뒤에도 응답을 열어 두는 클래스(10.2)와 JSP 매핑 클래스(10.3)입니다. 보통 이관과 같은 코드를 씁니다. 등록 클래스가 `web.xml` 필터나 `*.jsp` 서블릿을 등록하는 웹 모듈에만 만듭니다. pom 계획이 끝난 뒤에 정합니다. |
| 10.1 | `server_block` | `sbmig/restructure/tomcat_safeguards.py` | 보완 클래스를 만들지 않아야 할 이유가 있으면 돌려줍니다. Boot 4가 아니거나, 내장 서버가 Tomcat이 아닌 경우(Jetty나 Undertow를 선언한 경우)입니다. |
| 10.2 | `keep_open_needed` | `sbmig/restructure/tomcat_safeguards.py` | forward 뒤에도 응답을 열어 두는 클래스가 필요한지 정합니다. 만들기로 하면 웹 루트에 `context.xml`도 씁니다. |
| 10.3 | `jsp_patterns` | `sbmig/restructure/tomcat_safeguards.py` | 프로젝트의 서블릿이 직접 받던 `*.jsp` 패턴을 모읍니다. 이 패턴으로 JSP 매핑 클래스를 만듭니다. |
| 10.4 | `_safeguard_row` | `sbmig/fwupgrade/pipeline.py` | 만든 보완 파일의 기록을 남깁니다. 종류, 경로, 빈, 모듈, 쓴 내용의 SHA-256이 들어갑니다. 마무리에서 파일을 확인할 때(13.2절의 2.2) 이 기록을 읽습니다. |
| 11 | `_loadable_xml` | `sbmig/fwupgrade/pipeline.py` | 업그레이드한 애플리케이션이 불러올 수 있는 Spring XML의 목록을 만듭니다. 보고서의 `xml_files`가 이 목록입니다. |
| 12 | `_raised_modules` | `sbmig/fwupgrade/pipeline.py` | 프레임워크 버전이 실제로 올라가는 모듈을 찾습니다. 계획한 pom으로 버전을 다시 계산해 정하고, 결과는 모듈 행의 `changed`에 씁니다. |

이렇게 만든 편집 목록을 파일에 쓰기 전에 8.3절의 `check_result`가 검사합니다. 다음을 모두 확인합니다.

- 한 경로에 편집이 하나만 있습니다.
- 모든 경로가 트리 안에 있는 일반 파일의 자리입니다.
- 다른 편집이 지우는 파일에 쓰는 편집이 없습니다.
- 애플리케이션 클래스가 가져오는 `classpath:` 위치가 편집 뒤에도 그 모듈의 리소스 폴더에 있습니다. 리소스 폴더는 결과 기록의 `app_resource_roots`에서 읽습니다.
- 확인 항목의 코드가 모두 아는 코드입니다.

글의 형식이 틀린 확인 항목은 실행을 멈추지 않고 고칩니다. 리소스 폴더는 폴더 이름으로 짐작하지 않습니다.

## 10. 검증 빌드와 수정 루프에서 다른 점

**언제 도는지.** `verify.build` 단계 자체는 [02-migration.md](02-migration.md)의 `Orchestrator._step_verify`와 같습니다. 다른 점은 빌드가
실패했을 때 `Orchestrator._verify_fix_loop`가 수정 루프를 시작할지 정하는 방식입니다.

- `Orchestrator.no_fix_loop`가 True면 수정 루프를 하지 않습니다. 범위가 `jdk-jakarta`이고 프로필의 `fix_loop`가 False일 때입니다.
  `fix_loop` 값은 `reduced` 방식이면 `framework.fix_loop`(기본 false), 업그레이드한 실행이면 `upgrade.fix_loop`(기본 true)를 따릅니다.
- 수정 루프는 커밋하기 전에 LLM의 수정을 검사합니다. 줄인 범위에서는 프레임워크 선언이나 `<parent>`를 바꾼 수정을 버립니다. 전환한 실행에서는 프레임워크 아티팩트를 새로 선언했거나, 옮긴 클래스나 빈 정의를 지운 수정을 버립니다. 옮긴 클래스의 내용을 바꾼 수정은 받습니다(표의 3, 3.1, 3.2).

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._verify_fix_loop` | `sbmig/loop/orchestrator.py` | 최종 빌드가 실패한 뒤 수정 루프를 시작할지 정합니다. `no_fix_loop`면 시작하지 않고, 남은 오류에 메모를 붙인 뒤 False를 돌려줍니다. |
| 1.1 | `Orchestrator._fix_loop_key` | `sbmig/loop/orchestrator.py` | 수정 루프를 할지 정한 설정의 이름을 돌려줍니다. `framework.fix_loop` 또는 `upgrade.fix_loop`입니다. |
| 1.2 | `fix_loop_key` | `sbmig/analyze/framework.py` | 프로필의 `way`가 `upgrade`면 `upgrade.fix_loop`, 아니면 `framework.fix_loop`를 돌려줍니다. 보고서와 화면도 이 함수로 이름을 얻습니다. |
| 1.3 | `no_fix_loop_note` | `sbmig/analyze/framework.py` | 수정 루프를 하지 않고 남긴 오류 항목에 붙일 메모를 만듭니다. |
| 1.4 | `RunErrors.note_open` | `sbmig/loop/entries.py` | 아직 해결되지 않은 오류 항목마다 그 메모를 붙입니다. |
| 2 | `BuildFixLoop._scope_facts` | `sbmig/loop/fixloop.py` | 이번 실행에서 LLM이 바꾸면 안 되는 것을 알려 주는, 수정 프롬프트의 "Scope of this run" 줄을 만듭니다. 찾은 프레임워크 아티팩트마다 "버전을 바꾸지 말고 지우거나 바꾸지 말라"는 줄이 들어갑니다. 전체 범위의 실행이면 `_conversion_facts`를 씁니다. |
| 2.1 | `BuildFixLoop._conversion_facts` | `sbmig/loop/fixloop.py` | 전환한 실행에서, 옮긴 클래스의 공개 시그니처와 옮긴 빈 설정 파일을 지키라고 LLM에 알리는 줄을 만듭니다. |
| 3 | `BuildFixLoop._framework_rejected` | `sbmig/loop/fixloop.py` | 프레임워크 선언을 건드린 수정 시도를 받지 않습니다. 시도를 커밋하기 전에 `_framework_guard`로 검사하고, 걸리면 버립니다. |
| 3.1 | `BuildFixLoop._framework_guard` | `sbmig/loop/fixloop.py` | 줄인 범위에서, 수정 시도가 프레임워크 아티팩트 선언이나 `<parent>`를 바꿨는지 확인합니다. 업그레이드한 실행에서는 업그레이드가 만든 것도 지킵니다. |
| 3.2 | `BuildFixLoop._conversion_guard_unsafe` | `sbmig/loop/fixloop.py` | 전환한 실행에서, 수정 시도가 하면 안 되는 일을 했는지 확인합니다. 프레임워크 아티팩트를 선언했거나, 옮긴 클래스나 빈 설정 파일을 지웠거나, 그 파일 안의 빈 정의를 없앤 경우입니다. |
| 4 | `BuildFixLoop._framework_javax_block` | `sbmig/loop/fixloop.py` | 줄인 범위에서, javax 오류를 낸 라이브러리가 프레임워크 아티팩트 자신인지 확인합니다. 그렇다면 프로젝트에서 고칠 수 없으므로 LLM을 부르지 않고 `external_javax_api`로 막습니다. |

**읽는 것 / 쓰는 것.** 수정 루프를 하지 않으면 저널에 `verify_loop_skipped` {`reason`: `<설정 이름>: false`, `errors`, `entries`}가 남고,
단계 노트에 `failed; no fix loop (framework project, …)`가 남습니다. 지식 베이스(KB)의 사례는 범위별로 나눠 둡니다(`sbmig/kb/store.py`의
`run_scope`: `jdk-jakarta`, `fw-upgrade`, `full`). 수정 루프 없이 빌드가 실패한 실행이면, 마무리에서
`Orchestrator._no_fix_loop_followup`이 인수인계 첫 줄을 넣습니다(`no_fix_loop_followup`).

**멈추거나 실패하는 경우.** 수정 루프를 하지 않아도 실행은 멈추지 않습니다. 빌드가 실패한 채로 변환한 트리를 결과로 넘깁니다. 결과를 읽는
방법은 13절에 있습니다.

## 11. 마무리 1: 프레임워크 클래스 옮겨 쓰기 (convert)

**언제 도는지.** `Orchestrator.step_finish`에서 두 번째로 돕니다. 첫 번째는 `webxml_javax.run`이며, 컴파일은 되지만 javax 라이브러리라서
실행하면 실패하는 `web.xml` 등록을 고칩니다. 옮겨 쓰기 뒤에 오는 라이브러리 마무리(지원이 끝난 라이브러리 바꾸기), 버전
정리(부모가 관리하는 버전을 pom에서 지우기), 산출물 비교가 최종 소스를 보게 하려는 순서입니다. 돌지 않을 이유가 있는지는 `Orchestrator._port_not_for`가 정합니다.

- 기록 없이 끝나는 이유: `off`(`convert.port` 또는 `convert.carry_own`이 꺼져 있습니다), `flow`, `dry-run`, `not-converted`,
  `nothing-left`(프레임워크를 써서 남은 클래스가 없습니다)입니다.
- `port_status = skipped`로 기록하는 이유: `stopped`, `build-not-passed`, `no-view`(as-is 사본이나 `convert/carry.json`이 없습니다),
  `no-llm`, `time-budget`입니다.

전환할 때 "프레임워크를 써서" 옮기지 못한 클래스를, LLM에 하나씩 보내 다시 써 달라고 하는 단계입니다. 한 클래스는 많아야 두 번 묻습니다.
받아들인 답은 as-is 사본(`convert/asis/`, 아래에서는 뷰라고 부릅니다)에 쓰고, 3.3절의 옮기기를 다시 계산해 달라진 파일을 결과 트리에 씁니다.
계획한 최종 빌드가 모두 통과할 때만 바꾼 내용을 남기고, 아니면 되돌립니다. 빌드는 많아야 세 번 합니다. 애플리케이션을 띄워 보지는 않습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._convert_port` | `sbmig/loop/orchestrator.py` | 옮겨 쓰기를 돌릴지 확인하고, `run_port`로 돌리고, `_port_record`로 결과를 기록합니다. 예외를 던지지 않으며, 끝날 때 as-is 사본을 지웁니다(`_remove_port_view`). |
| 1.1 | `run_port` | `sbmig/loop/port_step.py` | 옮겨 쓰기를 한 번 실행합니다. 도중에 실패하면 `_Step.rollback`으로 되돌리고 끝냅니다. |
| 1.1.1 | `_Step.run` | `sbmig/loop/port_step.py` | 아래 1.1.2부터의 일을 차례로 부릅니다. 먼저 커밋하지 않은 변경이 없는지 확인하고 LLM 클라이언트(`Orchestrator._port_llm`)를 만듭니다. LLM을 부를 때마다 실행의 LLM 호출 예산에서 1회를 뺍니다. |
| 1.1.2 | `recarry` | `sbmig/fwconvert/pipeline.py` | 뷰를 읽어 전환의 옮기기를 다시 계산합니다. 결과 폴더는 만들지 않습니다. |
| 1.1.3 | `_Step._first_matches` | `sbmig/loop/port_step.py` | 다시 계산한 옮기기가 실제로 했던 전환과 같은지 확인합니다. `convert/carry.json`과 같아야 하고, 옮긴 파일이 결과 트리에 있어야 합니다. 다르면 `view-differs` 또는 `layout-changed`로 멈춥니다. |
| 1.1.4 | `candidates` | `sbmig/fwconvert/port.py` | 프레임워크를 써서 빠진 클래스를 모아 순서를 정합니다. 다른 클래스가 참조하는 클래스가 앞에 옵니다. |
| 1.1.5 | `_Step._ask_all` | `sbmig/loop/port_step.py` | 후보 클래스를 차례로 LLM에 묻습니다. 후보 수가 `convert.port_max_classes`를 넘거나 소스가 `convert.port_max_source_kb`보다 크면 묻지 않습니다. 소스를 읽지 못했거나, 멈춤 요청이 있거나, 시간 예산이나 LLM 예산이 다했을 때도 묻지 않습니다. 이미 실패한 후보를 참조하는 클래스도 묻지 않습니다. 묻지 않은 이유는 `not-asked-*`나 `needs-left-class`로 남깁니다. 아직 차례가 오지 않은 후보는 빠진 클래스로 보지 않습니다. |
| 1.1.6 | `_Step._request` | `sbmig/loop/port_step.py` | LLM에 보낼 질문을 만듭니다. as-is 원문, 프레임워크 타입, 빈 정의, 규칙의 `annotation_mapping`, 목표 Java와 Boot 버전, 보고서 언어가 들어갑니다. 관련 소스도 8개, 48,000자까지 넣습니다. 이번에 받아들인 참조 클래스를 먼저 넣고, 그다음 옮긴 클래스 가운데 이 클래스가 쓰는 것을 넣습니다. 공개 시그니처와 멤버 바이트코드는 `port` 모드에서만 붙입니다. |
| 1.1.6.1 | `_Step._framework_jars` | `sbmig/loop/port_step.py` | LLM에 보여 줄 정보를 읽을 프레임워크 jar 파일을 찾습니다. 다시 계산한 첫 옮기기가 읽은 jar 가운데 파일로 있는 것을 `port.framework_jars`로 얻습니다. `convert/fwjars/`에 받아 둔 jar와 분류자 jar도 들어갑니다. 실행마다 한 번만 찾고, jar 수와 `javap`가 있는지를 로그에 남깁니다. |
| 1.1.6.2 | `resolve_types` | `sbmig/port/members.py` | import에 적힌 이름을 jar에 실제로 있는 클래스 이름으로 바꿉니다. |
| 1.1.6.3 | `public_signatures` | `sbmig/port/signatures.py` | 프레임워크 타입의 공개 멤버와 상수 값을 `javap -public -constants`로 읽습니다. |
| 1.1.6.4 | `used_members` | `sbmig/port/members.py` | 클래스가 쓰는 프레임워크 멤버가 안에서 무엇을 하는지 `javap -c` 바이트코드로 보여 줍니다. `convert.port_bodies`가 켜져 있을 때만 하고, 크기 상한은 `convert.port_bodies_max_kb`입니다. 보여 주지 못한 멤버는 이름을 기록합니다. |
| 1.1.7 | `_Step._take` | `sbmig/loop/port_step.py` | 클래스 하나를 많아야 두 번 묻고 답을 검사합니다. 두 번째 질문에는 앞의 답과 무엇이 문제였는지를 함께 보냅니다. |
| 1.1.7.1 | `ask` | `sbmig/port/ask.py` | LLM에 한 번 묻습니다. 클래스 소스에 가려야 할 비밀 값이 있으면 보내지 않습니다(`not-asked-masked`). 예외를 던지지 않습니다. |
| 1.1.7.2 | `build_messages` | `sbmig/port/ask.py` | 시스템 프롬프트(`prompts/port_system_v1.md`)와 사용자 메시지를 만듭니다. 비밀 값은 가리고 보냅니다. 소스는 `mask_file_text`로, 문제 문장과 시그니처는 `mask_text`로 가립니다. |
| 1.1.7.3 | `parse_answer` | `sbmig/port/ask.py` | LLM의 답에서 `<file path="…">` 형식의 파일만 꺼냅니다. 형식 규칙을 어긴 답은 `invalid`와 이유를 돌려줍니다. 읽는 시간은 답의 길이에 비례해서만 늘어납니다. |
| 1.1.7.4 | `View.put` | `sbmig/fwconvert/port.py` | 답으로 받은 클래스 파일을 뷰의 as-is 자리에 씁니다. 새 도우미 타입의 파일은 같은 소스 폴더에 만듭니다. 모두 쓰거나 하나도 쓰지 않습니다. |
| 1.1.7.5 | `still_uses` | `sbmig/fwconvert/port.py` | 다시 쓴 클래스가 아직 프레임워크 타입이나 빠진 클래스를 참조하는지 확인합니다. 그렇다면 그 답을 받지 않습니다. |
| 1.1.7.6 | `bean_mismatch` | `sbmig/fwconvert/port.py` | 빈 정의가 요구하는 setter와 생성자를 새 클래스가 선언하는지 확인합니다. 선언하지 않았으면 그 답을 받지 않습니다. |
| 1.1.8 | `_Step._rounds` | `sbmig/loop/port_step.py` | 받아들인 클래스를 결과 트리에 쓰고 빌드해 보는 일을 되풀이합니다. 한 번 돌 때마다 옮기기를 다시 계산하고, 파일을 쓰고, 커밋(`port: classes rewritten from the framework`)하고, 빌드합니다. 이미 있는 경로와 겹치면 되돌린 뒤 그 클래스를 빼고 다시 돕니다. 쓸 것이 없으면 `nothing`으로 끝납니다. |
| 1.1.8.1 | `_Step._recompute` | `sbmig/loop/port_step.py` | 받아들인 클래스를 넣은 뷰로 옮기기를 다시 계산합니다. 이번에도 빠진 클래스는 뷰에서 빼고 이유를 남깁니다. |
| 1.1.8.2 | `plan` | `sbmig/fwconvert/port.py` | 첫 옮기기와 다시 계산한 옮기기를 비교해, 결과 트리에 새로 쓰거나 고칠 파일의 목록을 만듭니다. 처음에 뺐다가 다시 넣을 빈 정의도 들어갑니다. |
| 1.1.8.3 | `apply` | `sbmig/fwconvert/port.py` | 계획을 결과 트리에 씁니다. 같은 경로에 파일이 이미 있는 클래스는 `collision`으로 건너뜁니다. |
| 1.1.8.4 | `Orchestrator._port_build` | `sbmig/loop/orchestrator.py` | 계획한 최종 빌드를 검증 단계와 같은 명령으로 다시 합니다. 이 빌드의 결과는 오류 목록, 수정 루프, KB에 넣지 않습니다. |
| 1.1.8.5 | `blame` | `sbmig/fwconvert/port.py` | 빌드 오류가 난 파일을 보고 어느 클래스 때문인지 찾습니다. 플러그인이나 의존성 오류처럼 클래스로 설명되지 않는 오류가 있으면 `build-unclear`로 되돌립니다. |
| 1.1.8.6 | `_Step._reask` | `sbmig/loop/port_step.py` | 빌드 오류를 낸 클래스를 컴파일 오류와 함께 LLM에 다시 묻습니다. 원래 후보가 아니던 클래스는 `adapt` 모드로 묻습니다. |
| 1.1.8.7 | `_Step._settle` | `sbmig/loop/port_step.py` | 트리를 이 단계의 시작 커밋(`head0`)으로 되돌리고 깨끗한지 확인합니다. 단계가 만든 파일 가운데 무시 규칙에 가려진 것도 지웁니다. |
| 1.1.8.8 | `_Step._applied` | `sbmig/loop/port_step.py` | 빌드가 통과하면 클래스마다 기록 행을 만듭니다. LLM이 세운 가정, 빈 등록 메모, 보여 주지 못한 멤버가 들어갑니다. |
| 1.1.8.8.1 | `final_result` | `sbmig/fwconvert/port.py` | 옮겨 쓴 뒤의 결과 트리에 맞는 `ConvertResult`를 만듭니다. 보고서의 옮긴 것과 옮기지 않은 것은 이 객체의 내용으로 바뀝니다. `_Step._applied` 안에서 불립니다. |
| 1.1.9 | `_Step.rollback` | `sbmig/loop/port_step.py` | 실패하면 옮겨 쓴 것을 모두 되돌립니다. 이미 빌드를 한 적이 있으면, `target/`의 jar와 war가 되돌린 소스와 맞도록 한 번 더 빌드합니다. 되돌리지 못하면 `port_status`는 `unconfirmed`입니다. |
| 1.2 | `Orchestrator._port_record` | `sbmig/loop/orchestrator.py` | 옮겨 쓰기의 결과를 보고서, 플래그, 인수인계, `convert/carry.json`에 적습니다. 아래 1.2.1부터 1.2.3까지를 차례로 부르므로, 기본 사실이 나머지 기록보다 먼저 남습니다. |
| 1.2.1 | `Orchestrator._port_verdict` | `sbmig/loop/orchestrator.py` | 트리를 되돌리지 못한 실행(`unconfirmed`)이면 다른 기록보다 먼저 플래그 `convert-port-unconfirmed`를 붙이고 인수인계 맨 앞에 줄을 넣습니다. 이런 실행은 성공으로 보지 않습니다. |
| 1.2.2 | `Orchestrator._port_applied_facts` | `sbmig/loop/orchestrator.py` | 옮겨 쓴 클래스를 남긴 실행이라고 기록합니다. 통과한 빌드 결과를 실행의 최종 빌드로 바꾸고, `port_status = applied`, 커밋, 플래그 `own-code-ported`, 인수인계 줄을 하나씩 따로 남깁니다. |
| 1.2.3 | `Orchestrator._port_record_rest` | `sbmig/loop/orchestrator.py` | 아래 1.2.3.1부터 1.2.3.4까지를 따로따로 실행합니다. 하나가 실패해도 다른 부분은 남습니다. 다 남기지 못하면 어느 커밋인지 알려 주는 줄을 더합니다. |
| 1.2.3.1 | `apply_carry` | `sbmig/loop/convert.py` | `report.conversion`의 옮긴 것과 옮기지 않은 것을 `final_result`의 내용으로 다시 채웁니다. 옮겨 쓴 클래스를 남긴 실행에서만 합니다. |
| 1.2.3.2 | `apply_port` | `sbmig/loop/convert.py` | `ConversionInfo`의 `port*`, `ported*` 값을 채웁니다. LLM이 쓴 문장은 `port_text`로 비밀 값을 가리고, 줄바꿈을 없애고, 300자로 자릅니다. |
| 1.2.3.3 | `Orchestrator._port_carry_lines` | `sbmig/loop/orchestrator.py` | 옮긴 것과 옮기지 않은 것을 알리는 인수인계 줄을 최종 트리에 맞는 문장으로 바꿉니다. 줄의 자리는 그대로입니다. |
| 1.2.3.4 | `port_record` | `sbmig/loop/convert.py` | `convert/carry.json`의 `port` 키에 쓸 전체 기록을 만듭니다. 그 뒤 `carry.json`과 `summary.json`을 다시 씁니다. |

**읽는 것 / 쓰는 것.** 설정은 `convert.port`, `convert.port_max_classes`, `convert.port_max_source_kb`, `convert.port_bodies`,
`convert.port_bodies_max_kb`, `llm.*`를 읽습니다. `javap`는 `build.java_home`에서 찾고, 이 설정이 없으면 Maven의 `JAVA_HOME`에서
찾습니다.

실행 폴더에서는 `convert/asis/`(뷰), `convert/port/`(다시 계산할 때만 쓰고 비면 지웁니다), `convert/carry.json`, `convert/summary.json`,
`convert/fwjars/`를 씁니다. 커밋은 `port: classes rewritten from the framework`입니다. 플래그는 `own-code-ported`와
`convert-port-unconfirmed`입니다. 저널에는 `convert_port_try` {`name`, `n`, `mode`, `status`, `why`}, `convert_port_build`,
`convert_port` {`status`, `reason`, `counts`, `commit`}가 남습니다. LLM이 쓴 글은 로그와 저널에 넣지 않습니다.

**멈추거나 실패하는 경우.** 이 단계는 실행의 성공 여부를 바꾸지 않습니다. 다만 트리를 되돌리지 못하면(`unconfirmed`)
`Orchestrator.build_succeeded`가 False가 되고, 넘긴 트리를 확인한 빌드가 없다는 줄이 인수인계 맨 앞에 놓입니다. 되돌리거나 시작하지 않은 이유
코드는 `port_step.REASONS`에 있습니다(`tree-dirty`, `recarry-failed`, `view-differs`, `build-failed`, `build-unclear`, `apply-failed` 등).

## 12. 마무리 2: XML 빈 정의를 Java 설정으로 옮기기

**언제 도는지.** `Orchestrator.step_finish`에서 옮겨 쓰기 바로 다음에 돕니다. 이번 실행이 만든 애플리케이션 클래스가 `@ImportResource`로
부르는 Spring XML만 옮깁니다. 어떤 애플리케이션 클래스에서 시작할지는 처리 방법마다 다릅니다.

- `reduced`: 애플리케이션 클래스를 만들지 않으므로 `no-application`이고, 저널 한 줄 말고는 기록 없이 끝납니다.
- `convert`: 전환이 만든 애플리케이션 클래스(3.4절의 4.3)가 후보입니다.
- `upgrade`: 업그레이드가 쓴 `@ImportResource` 클래스(8.3절의 1.7.2)가 후보입니다.
- 보통 이관: 재구성이 만든 Java 파일 가운데 `@ImportResource`가 있는 Application 클래스([02 문서 6절](02-migration.md)의 `_generate_application`)가 후보입니다. 재구성이 지우라고 알린 JNDI 데이터소스 빈은 옮기지 않습니다(1.2.2.2).

돌지 않을 이유는 `Orchestrator._bean_java_not_for`가 정합니다. `switch-off`(`beanjava.enabled: false`), `not-a-migration`(remediation, dry run,
`stop_after`, 중단, 멈춤 요청), `no-application`이면 저널 `bean_java` {`status: none`} 하나만 남깁니다. `build-not-passed`와 `no-llm`은
`skipped`로 기록합니다.

XML 파일마다 LLM에 많아야 두 번 묻습니다. 다시 한 빌드가 통과한 XML만 Java로 바꿉니다. 애플리케이션을 띄워 보지는 않습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._bean_java` | `sbmig/loop/orchestrator.py` | XML 빈 옮기기를 돌릴지 확인하고, `run_bean_java`로 돌리고, `_bean_java_record`로 결과를 기록합니다. 예외를 던지지 않습니다. |
| 1.1 | `Orchestrator._bean_java_app_classes` | `sbmig/loop/orchestrator.py` | 옮길 XML을 찾기 시작할 애플리케이션 클래스를 고릅니다. 앞 단계가 적어 둔 후보 가운데, 지금 `@ImportResource`에 문자열이 있는 일반 파일만 남깁니다. |
| 1.1.1 | `import_literals` | `sbmig/loop/beanjava_step.py` | 자바 소스에서 `@ImportResource(...)`에 적힌 문자열을 적힌 순서대로 돌려줍니다. |
| 1.2 | `run_bean_java` | `sbmig/loop/beanjava_step.py` | XML 빈 옮기기를 한 번 실행합니다. 필요한 패키지가 없으면 `skipped` / `no-module`로 끝냅니다. 도중에 실패하면 `_Step.rollback`으로 되돌리고 끝냅니다. |
| 1.2.1 | `_Step.run` | `sbmig/loop/beanjava_step.py` | XML을 조사하고, LLM에 묻고, 답을 파일에 써서 빌드하는 일을 차례로 부릅니다. 그 전에 커밋하지 않은 변경이 없는지 확인하고 LLM 클라이언트(`Orchestrator._bean_java_llm`)를 만듭니다. |
| 1.2.2 | `Orchestrator._bean_java_pinned` | `sbmig/loop/orchestrator.py` | 옮기지 않을 빈을 XML 경로마다 모읍니다. 앞 단계가 XML에 남겼다고 이미 알린 빈이며, 전환이 그대로 둔 데이터소스도 들어갑니다. `_Step.run`이 조사하기 전에 부릅니다. |
| 1.2.2.1 | `bean_java_pinned` | `sbmig/loop/upgrade.py` | 업그레이드가 XML에 남긴 빈을 `upgrade/items.json`의 항목에서 읽습니다. 그 파일이 없으면 `report.upgrade.items`에서 읽습니다. |
| 1.2.2.2 | `bean_java_pinned` | `sbmig/loop/layout_facts.py` | 보통 이관에서, 재구성이 담당 팀에 지우라고 알린 JNDI 데이터소스 빈을 읽습니다. |
| 1.2.3 | `survey` | `sbmig/beanjava/survey.py` | 애플리케이션 클래스가 가져오는 XML을 모으고, 최상위 요소마다 LLM에 맡길지 정합니다. 자기 모듈의 리소스 폴더에 있는 `classpath:` 위치만 따라갑니다. 네임스페이스 요소, 부모나 자식 관계인 정의, 이름이 두 번 정의된 요소, 앞에서 옮기지 않기로 한 빈은 맡기지 않습니다. |
| 1.2.3.1 | `rule_form` | `sbmig/beanjava/elements.py` | LLM에 맡기지 않는 요소 가운데 규칙으로 옮길 수 있는 것이면 그 Java 형태를 돌려줍니다. 가리키는 빈이 파일 밖에 있는 `<alias>`, `context:annotation-config`, `context:component-scan`, `aop:aspectj-autoproxy`, `task:scheduler`, `task:scheduled-tasks`입니다. 속성이나 자식 가운데 같은 뜻의 Java 형태가 없는 것이 하나라도 있으면 그 요소는 XML에 둡니다. LLM에 물을 것이 없는 실행도 이런 요소가 있으면 파일을 고치고 빌드합니다. |
| 1.2.4 | `_Step._ask_all` | `sbmig/loop/beanjava_step.py` | XML 파일마다 `_take`를 불러 LLM에 묻습니다. 조사에서 묻지 않기로 한 파일은 건너뜁니다. |
| 1.2.5 | `_Step._take` | `sbmig/loop/beanjava_step.py` | XML 파일 하나를 많아야 두 번 묻고 답을 검사합니다. 멈춤 요청이 있거나 시간 예산이나 LLM 예산이 다했으면 묻지 않습니다. 두 번째 질문에는 앞의 답과 무엇이 문제였는지를 함께 보냅니다. |
| 1.2.5.1 | `signatures_for` | `sbmig/beanjava/survey.py` | 맡길 요소에 이름이 나오는 프로젝트 클래스의 선언을 LLM에 보낼 글로 만듭니다. 패키지, import, public 생성자와 setter의 시그니처가 들어갑니다. 소스 폴더는 `Orchestrator._bean_java_source_dirs`가 알려 줍니다. `_Step._signatures`가 파일마다 한 번 부릅니다. |
| 1.2.5.2 | `ask` | `sbmig/beanjava/ask.py` | LLM에 한 번 묻습니다. 물을 수 없는 파일, 비밀 값을 가린 글이 없거나 가리지 못한 파일, 프롬프트를 만들지 못한 경우에는 보내지 않습니다. 이때는 `not-sent`로 남기고 물은 횟수에 넣지 않습니다. |
| 1.2.5.2.1 | `build_messages` | `sbmig/beanjava/prompt.py` | XML 파일 하나를 물을 system 메시지와 user 메시지를 만듭니다. XML은 조사에서 비밀 값을 가린 글을 씁니다. |
| 1.2.5.2.2 | `parse_answer` | `sbmig/beanjava/answer.py` | LLM의 답을 정해진 형식대로 읽어 `ok` 또는 `invalid`로 돌려줍니다. 모델이 XML에 남기기로 한 요소는 답의 `<keep-xml>`에 적혀 있습니다. |
| 1.2.5.3 | `check_answer` | `sbmig/beanjava/checks.py` | LLM의 답이 XML의 빈을 빠뜨리거나 바꾸지 않았는지, 답을 쓰기 전에 검사합니다. 빈 이름, 플레이스홀더, 수명 속성, 원래 없던 동작, `\uXXXX` 이스케이프를 봅니다. 다른 답과 파일 경로가 겹치는지도 봅니다. `_Step._check`가 부릅니다. |
| 1.2.5.4 | `problems_text` | `sbmig/beanjava/checks.py` | 검사에서 나온 문제를 다음 질문에 넣을 문장으로 바꿉니다. 이름만 쓰고 값은 쓰지 않습니다. |
| 1.2.6 | `_Step._rounds` | `sbmig/loop/beanjava_step.py` | 받아들인 답을 파일에 쓰고, 커밋(`beanjava: XML bean definitions as Java configuration`)하고, 빌드하는 일을 되풀이합니다. 빌드는 많아야 세 번 합니다. 받아들인 답이 없거나 모든 답이 빈을 XML에 남기기로 했으면 `not-applied`입니다. |
| 1.2.6.1 | `plan_edits` | `sbmig/beanjava/plan.py` | 받아들인 답에 따라 고칠 파일과 새 내용을 계산합니다. Java 파일 쓰기, XML에서 요소 잘라 내기, 비게 된 XML 지우기, 애플리케이션 클래스에서 그 위치 빼기가 들어갑니다. 계산만 하고 파일은 건드리지 않습니다. |
| 1.2.6.2 | `_Step._apply` | `sbmig/loop/beanjava_step.py` | 계획을 결과 트리에 쓰고, `@ImportResource`에서 지운 위치를 돌려줍니다. 임시 파일에 먼저 쓴 뒤 바꿔치기합니다. 절대 경로, `..`, `.git` / `.sbmig`, 링크를 지나는 경로는 거절합니다. |
| 1.2.6.3 | `Orchestrator._bean_java_build` | `sbmig/loop/orchestrator.py` | 계획한 최종 빌드를 다시 합니다. 이 빌드의 결과는 오류 목록, 수정 루프, KB에 넣지 않습니다. |
| 1.2.6.4 | `blame` | `sbmig/beanjava/plan.py` | 빌드 오류가 가리키는 파일을 보고 어느 XML에서 나온 문제인지 정합니다. 이 단계가 쓰지 않은 파일이 하나라도 있으면 `unclear`로 보고, `build-unclear`로 되돌립니다. |
| 1.2.6.5 | `_Step._blamed` | `sbmig/loop/beanjava_step.py` | 빌드 오류를 낸 XML을 LLM에 다시 묻거나 뺍니다. 첫 빌드 뒤이고 그 XML을 아직 한 번만 물었으면 다시 묻습니다. 규칙으로 넣은 줄의 오류면 묻지 않습니다. 묻지 않거나 새 답을 받아들이지 못하면 빼고 이유(`build-blamed` 등)를 남깁니다. |
| 1.2.6.5.1 | `compile_problems` | `sbmig/beanjava/plan.py` | 빌드 오류를 낸 XML에서 만든 Java 파일의 컴파일 오류만 골라 `경로:줄: 메시지` 문장으로 만듭니다. 메시지에 있는 비밀 값은 가립니다. |
| 1.2.7 | `_Step.rollback` | `sbmig/loop/beanjava_step.py` | 실패하면 이 단계가 한 일을 모두 되돌립니다. 되돌리지 못하면 상태는 `unconfirmed`입니다. |
| 1.3 | `Orchestrator._bean_java_record` | `sbmig/loop/orchestrator.py` | 옮긴 결과를 부분마다 따로 기록합니다. `report.bean_java`, `beanjava/record.json`과 `summary.json`, 플래그, 인수인계 줄, 저널 `bean_java`에 남깁니다. |
| 1.3.1 | `Orchestrator._bean_java_verdict` | `sbmig/loop/orchestrator.py` | 되돌리지 못한 실행이면 다른 기록보다 먼저 플래그 `bean-java-unconfirmed`를 붙이고 인수인계 맨 앞에 줄을 넣습니다. |
| 1.3.2 | `Orchestrator._bean_java_flows` | `sbmig/loop/orchestrator.py` | 빈을 옮긴 뒤 업그레이드, 전환, 재구성의 기록을 최종 트리에 맞게 고칩니다. 세 기록은 각각 따로 고칩니다. 그 전에 통과한 빌드 결과가 실행의 최종 빌드가 되고 플래그 `bean-java-applied`가 붙습니다. |
| 1.3.2.1 | `after_bean_java` | `sbmig/loop/upgrade.py` | 업그레이드 기록을 최종 트리에 맞게 고칩니다. 지운 XML과 `@ImportResource`에서 지운 위치를 목록에서 빼고, 옮긴 빈의 이름을 `XML_BEANS_KEPT` 항목에서 뺍니다. |
| 1.3.2.2 | `after_bean_java` | `sbmig/loop/convert.py` | 전환 기록에서 XML을 불러오는 위치의 목록(`context_imports`)을 고칩니다. 지운 위치만 빼고, 옮긴 개수와 `carry.json`은 그대로 둡니다. |
| 1.3.2.3 | `after_bean_java` | `sbmig/loop/layout_facts.py` | 재구성 기록의 `xml_imports`와 `generated_files`에서 지운 위치와 지운 XML을 뺍니다. 불러오는 XML을 적은 인수인계 줄에서도 그 위치를 뺍니다. |
| 1.3.3 | `Orchestrator._bean_java_accounted_files` | `sbmig/loop/orchestrator.py` | 지운 XML의 원래 파일과 새로 만든 Java 파일을 짝지어 저장합니다. 산출물 비교가 이 짝을 보고 지운 XML을 빠진 파일로 세지 않습니다. 원래 파일이 무엇인지 정하지 못한 XML은 로그에만 남깁니다. |
| 1.3.4 | `applied_line` | `sbmig/loop/beanjava_step.py` | 빈을 옮긴 실행의 인수인계 줄을 만듭니다. 옮긴 빈의 수와, 만든 설정 클래스의 수와 이름이 들어갑니다. 이 줄은 늘 마지막에 놓입니다. |

**읽는 것 / 쓰는 것.** 설정은 `beanjava.enabled`, `beanjava.max_files`, `beanjava.max_xml_kb`, `llm.*`를 읽습니다. 실행 폴더에는
`beanjava/record.json`과 `beanjava/summary.json`을 쓰고, `upgrade/items.json`은 읽기만 합니다. 커밋은
`beanjava: XML bean definitions as Java configuration`입니다. 저널에는 `bean_java_try`, `bean_java_build`, `bean_java` {`status`, `reason`,
`counts`, `asks`, `builds`, `commit`}가 남습니다. 플래그는 `bean-java-applied`(주의 코드가 아닙니다)와 `bean-java-unconfirmed`입니다.

**멈추거나 실패하는 경우.** 이 단계는 실행의 성공 여부를 바꾸지 않습니다. 트리를 되돌리지 못한 경우에만 그 실행을 성공으로 보지
않습니다. XML을 그대로 둔 이유 코드는 `beanjava_step.REASONS`에 있습니다(`nothing-to-ask`, `nothing-accepted`, `build-unclear`,
`build-failed`, `apply-failed`, `rollback-failed` 등).

## 13. 마무리 3: 임시 루트 pom, 마지막 확인, 결과 읽기

### 13.1 접수가 만든 루트 pom 지우기

**언제 도는지.** 결과에 sbmig가 만든 루트 pom을 넣지 않으려고 하는 일입니다. 루트 pom이 없어서 접수가 집계 pom을 만들었고, 그 pom이
최상위 pom 하나를 나열하며, 프로젝트 구조를 유지하는 실행(범위 `jdk-jakarta`, `convert`가 아님)일 때 돕니다. 프로필 안에서만 나열된
모듈과 `<parent>`로만 이어져 더 넣은 모듈은 세지 않습니다.

`Orchestrator.step_finish`의 끝에서 한 번 부르며, 이어지는 취약점 조치보다 먼저입니다. 중단하거나 멈춘 실행은 `Orchestrator._finalize`의
처음에서 한 번 부릅니다. 이 뒤에는 어떤 단계도 루트에서 Maven을 실행하면 안 됩니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 0 | `Orchestrator._end_generated_root` | `sbmig/loop/orchestrator.py` | 접수가 만든 루트 pom을 지울지, 접수가 프로필에서 빼 둔 모듈 목록을 되돌릴지 정합니다. 실행마다 한 번, 아래의 1과 2를 순서대로 부릅니다. |
| 1 | `Orchestrator._remove_generated_root` | `sbmig/loop/orchestrator.py` | 접수가 만든 루트 `pom.xml`을 조건이 맞을 때 지웁니다. 지운 뒤 `finalize: generated root pom removed (<module>)`로 커밋합니다. 실행마다 한 번만 합니다. |
| 1.1 | `Orchestrator.generated_root_will_go` | `sbmig/loop/orchestrator.py` | 루트 pom을 지울 실행인지 위의 조건으로 확인합니다. 업그레이드 파이프라인도 같은 답을 씁니다(8.3절의 1.2). |
| 1.2 | `Orchestrator._root_keep_reason` | `sbmig/loop/orchestrator.py` | 루트 pom을 지우지 말아야 할 이유가 있는지 찾습니다. 루트나 모듈의 pom이 없거나, 루트 pom을 부모로 쓰는 pom이 있거나, `<modules>`가 바뀌었으면 남겨 둡니다. |
| 1.3 | `Orchestrator._prefetch_before_removal` | `sbmig/loop/orchestrator.py` | 루트 pom을 지우기 전에 루트에서 Maven을 실행해 결과가 쓰는 javax jar 목록을 받습니다. 루트 pom이 없으면 이 호출을 할 수 없기 때문입니다. |
| 2 | `Orchestrator._end_profile_modules` | `sbmig/loop/orchestrator.py` | 접수가 프로필에서 빼 둔 모듈 목록을 되돌릴지 정합니다. 루트 pom을 지웠으면 처음 올라온 글자 그대로 되돌립니다(`finalize: profile module lists put back (…)`). 계획 단계를 시작하기 전에 끝난 실행과 미리 보기 실행이면 루트 pom도 지우고 되돌립니다. 그 밖에 루트 pom이 남는 실행에서는 되돌리지 않습니다. 02 문서 9.4절에서도 설명합니다. |

**읽는 것 / 쓰는 것.** 저널에는 `aggregator_removed` {`path`, `modules`} 또는 `aggregator_kept` {`why`}가 남고, 지웠으면 플래그
`aggregator-removed`가 붙습니다. 인수인계에서 접수가 집계 pom을 만들었다고 한 줄은 지웠다는 줄로 바뀝니다. `report.project_name`은 최상위
pom의 artifactId가 됩니다. 커밋에 실패하면 파일을 되돌리고 경고 한 줄만 남깁니다.

### 13.2 `_finalize`에서 다른 점

`Orchestrator._finalize`의 나머지는 [02-migration.md](02-migration.md)와 같습니다. 여기에는 프레임워크 실행에서 다른 호출만 적습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._remove_port_view` | `sbmig/loop/orchestrator.py` | 실행이 남긴 as-is 사본 `convert/asis/`를 지웁니다. 옮겨 쓰기 단계를 거치지 않고 끝난 실행에 이 사본이 남아 있습니다. |
| 2 | `Orchestrator._finalize_webxml_disabled` | `sbmig/loop/orchestrator.py` | 서블릿이나 필터처럼 애플리케이션에 등록한 것이 결과 코드에 살아 있는지 확인합니다. 재구성이 만든 등록 클래스와, 업그레이드가 웹 모듈마다 만든 등록 클래스(`report.upgrade.web_xml`)를 같은 방법으로 봅니다. 등록이 없으면 하나마다 인수인계 줄과 플래그 `webxml-registration-disabled`를 남깁니다. 미리 보기 실행(dry run)에서는 하지 않습니다. |
| 2.1 | `check_registrations` | `sbmig/loop/webxml_disabled.py` | 기록해 둔 등록마다 그 `@Bean` 메서드가 있는지, null만 돌려주는 것은 아닌지 확인합니다. 메서드가 없으면, 기록에 없는 다른 `@Bean` 메서드가 그 클래스를 만드는지 봅니다. |
| 2.2 | `Orchestrator._upgrade_safeguards_gone` | `sbmig/loop/orchestrator.py` | 업그레이드가 만든 보완 파일 가운데 처음 쓴 그대로가 아닌 파일을 찾아 돌려줍니다. 그 파일을 "만들었다"고 한 확인 항목은 빼고 `<kind>-removed` 항목을 넣으며, `upgrade/items.json`도 똑같이 바꿉니다. 플래그 `tomcat-safeguard-changed`와 인수인계 줄은 이 함수를 부른 쪽이 남깁니다. |
| 2.2.1 | `Orchestrator._safeguards_not_as_written` | `sbmig/loop/orchestrator.py` | 보완 파일의 기록을 하나씩 보며, 지금 파일이 쓴 그대로인지 확인합니다. SHA-256이 없는 옛 기록이면 클래스에 그 `@Bean` 메서드가 있는지, `context.xml`의 `<Context>`에 필요한 속성이 있는지 봅니다. |
| 2.2.1.1 | `as_written` | `sbmig/loop/webxml_disabled.py` | 파일의 SHA-256이 쓸 때와 같은지만 확인합니다. 파일의 내용을 해석하지는 않습니다. |
| 3 | `Orchestrator._no_fix_loop_followup` | `sbmig/loop/orchestrator.py` | 수정 루프를 하지 않고 빌드가 실패한 프레임워크 실행이면, 수정 루프 없이 끝났다는 줄을 인수인계 앞쪽에 넣습니다. |
| 3.1 | `no_fix_loop_followup` | `sbmig/analyze/framework.py` | 그 줄을 영어로 만듭니다. 업그레이드를 적용했는지, 레시피가 돌았는지에 따라 문장이 달라집니다. |
| 4 | `Orchestrator._finalize_advisories` | `sbmig/loop/orchestrator.py` | 최종 트리에서 라이브러리 권고를 다시 확인하고 인수인계 줄을 만듭니다. 프레임워크가 쓰는 라이브러리를 알리는 줄도 넣습니다. |
| 4.1 | `Orchestrator._framework_library_lines` | `sbmig/loop/orchestrator.py` | 프레임워크가 쓰는 라이브러리(`framework.runs_on`)는 그대로 둔다고 알리는 줄을 만듭니다. 프레임워크 실행에서만 만들고, 최종 트리를 보고 씁니다. 버전이 낮아 거절한 실행에서는 만들지 않습니다. |
| 4.2 | `framework_lines` | `sbmig/analyze/framework_libs.py` | 라이브러리마다 줄을 하나씩 만듭니다. Spring에서 없어진 연결 클래스를 프로젝트가 직접 쓰고 있으면 그 파일도 적습니다. |

업그레이드 예정이라고 적었던 줄은 보고서를 쓸 때 결과에 맞는 지난 일의 문장으로 바뀝니다(`settle_upgrade_line`, `sbmig/report/writer.py`의
`_settle_kind`). 플래그 `tomcat-safeguard-changed`와 `webxml-registration-disabled`는 담당자가 확인해야 하는 주의 플래그입니다.

### 13.3 결과를 어떻게 읽는가

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.build_succeeded` | `sbmig/loop/orchestrator.py` | 이관이 성공했는지 돌려줍니다. `report.success`가 이 값입니다. 계획한 최종 빌드가 모두 통과해야 합니다. `Orchestrator.final_builds_passed`가 이것을 확인하며, 버전 정리, 라이브러리 마무리, 옮겨 쓰기, XML 빈 옮기기 가운데 되돌리지 못한 것이 없는지도 봅니다. 중단되지 않아야 하고, 플래그 `restructure-failed`, `hollow-reactor`, 버전 정리와 라이브러리 마무리의 unconfirmed 플래그, `convert-port-unconfirmed`, `bean-java-unconfirmed`가 하나도 없어야 합니다. 줄인 범위에서는 레시피가 실패했으면(`Orchestrator.conversion_failed`) 빌드가 통과해도 성공이 아닙니다. |
| 2 | `conversion_complete` | `sbmig/report/result_line.py` | 줄인 범위의 실행이 JDK 21과 Jakarta 변환을 끝냈는지 정합니다. 중단되지 않았고, 계획한 레시피 단계마다 성공한 결과가 있어야 합니다. 소스 없는 reactor가 아니고 최종 빌드의 결과가 있어야 합니다. 빌드가 실패해도 True일 수 있습니다. |
| 3 | `result_label` | `sbmig/report/markdown.py` | 보고서에 쓸 결과 낱말을 정합니다. 성공이 아니어도 `conversion_complete`가 True면 "변환 완료"라고 씁니다. |
| 4 | `console_summary` | `sbmig/report/writer.py` | 콘솔에 보여 줄 요약을 만듭니다. 보고서와 같은 규칙으로 "변환 완료"를 씁니다. |
| 5 | `Orchestrator.remediation_after_failed_build` | `sbmig/loop/orchestrator.py` | 빌드가 실패해도 취약점 조치로 넘어갈지 정합니다. `remediation.after_failed_build: framework`이고, 줄인 범위의 최종 빌드나 변환이 실패했으면 넘어갑니다. |

"완료"로 표시할지는 `conversion_complete`만으로 정합니다. 화면(`status()["conversion_complete"]`)과 관리자 화면도 같은 함수를 씁니다.
이 규칙은 `success`, 종료 코드, `SBMIG-RESULT`의 `build=`를 바꾸지 않습니다. 종료 코드는 성공이면 0, 끝났지만 오류가 남았으면 2,
중단했으면 3입니다. 취약점 조치로 넘어가는 흐름은 [04-remediation.md](04-remediation.md)에 있습니다.

## 부록: 처리 방법별로 무엇이 도는가

| 단계 | reduced | convert (전환함) | convert (전환할 것 없음) | upgrade (적용함) | upgrade (건너뜀) |
|---|---|---|---|---|---|
| 버전 하한 | 분석에서 확인 | 접수에서 확인 | 접수와 분석에서 확인 | 분석에서 확인 | 분석에서 확인 |
| 작업 트리 | 레시피와 JSP 이름만 바뀜 | 생성한 프로젝트로 바뀜 | 레시피와 JSP 이름만 바뀜 | 레시피 뒤에 제자리에서 고침 | 레시피와 JSP 이름만 바뀜 |
| 계획 범위 | `jdk-jakarta` | `full` | `jdk-jakarta` (분석이 프레임워크를 찾으면) | `jdk-jakarta` | `jdk-jakarta` |
| 재구성, 구조 검토 | 없음 | 있음 (02) | 없음 | 없음 | 없음 |
| 레시피 | `framework.recipe_sets` | 전체 이관 세트 | `framework.recipe_sets` | `upgrade.recipe_sets` 또는 전체 이관 세트 | 이미 돌린 세트 |
| 수정 루프 | `framework.fix_loop`를 따름 | 있음, 옮긴 파일을 지키는 검사도 있음 (10절) | `framework.fix_loop`를 따름 | `upgrade.fix_loop`를 따름 | `framework.fix_loop`를 따름 |
| 정규화 | 밖의 폴더에서 빌드하는 모듈이 있으면 (7절) | 없음 | 없음 | 밖의 폴더에서 빌드하는 모듈이 있으면 (7절) | 밖의 폴더에서 빌드하는 모듈이 있으면 (7절) |
| 옮겨 쓰기 | 없음 | 빌드가 통과하면 | 없음 | 없음 | 없음 |
| XML 빈 → Java | 없음 | 전환이 만든 애플리케이션 클래스 | 없음 | 업그레이드가 만든 애플리케이션 클래스 | 없음 |
| 라이브러리 마무리 | 없음 | 있음 (02) | 없음 | 없음 | 없음 |
| 버전 정리 | 없음 | 있음 (02) | 없음 | 있음 | 없음 |
| 임시 루트 pom 지우기 | 조건이 맞으면 | 없음 | 없음 | 조건이 맞으면 | 조건이 맞으면 |
