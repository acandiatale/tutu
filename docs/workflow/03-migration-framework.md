# 03. 사내 프레임워크 프로젝트의 이관 흐름

이 문서는 사내 프레임워크를 쓰는 프로젝트를 이관할 때 sbmig가 보통의 이관과 다르게 하는 일을 코드 순서대로 설명한다.
프레임워크를 찾는 일, 지원하는 버전 하한, 세 가지 처리 방법(`reduced`, `convert`, `upgrade`), 전환 파이프라인과 옮겨 쓰기 단계,
업그레이드 파이프라인, XML 빈 정의를 Java 설정으로 옮기는 단계, 모듈 밖 폴더에서 빌드하는 모듈의 정규화를 다룬다.

- 읽는 때: 프레임워크 프로젝트의 실행 결과를 따라가거나, `sbmig/fwconvert/`, `sbmig/fwupgrade/`, `sbmig/port/`,
  `sbmig/beanjava/`의 코드를 고치기 전에 읽는다.
- 앞 문서: [01-entry.md](01-entry.md)는 화면과 작업(Job)이 `Orchestrator`를 시작하기까지와 처리 방법 값이 오케스트레이터까지
  오는 길을 다룬다. [02-migration.md](02-migration.md)는 보통 프로젝트의 이관 전체(접수부터 보고서까지)를 다룬다.
- 뒤 문서: [04-remediation.md](04-remediation.md)는 이관 뒤에 이어지는 취약점 조치를 다룬다.

프레임워크의 실제 이름, 아티팩트, 패키지는 이 문서에도 코드에도 없다. 코드는 설정(`framework.artifacts`, `framework.name`)과
규칙 파일의 `{Fw}` / `{fw}` 자리표시로만 프레임워크를 가리킨다. 이 문서도 「사내 프레임워크」와 "설정의 프레임워크 아티팩트"로만 쓴다.
접수, 레시피, 검증 빌드, 수정 루프, 보고서처럼 보통 이관과 같은 단계는 다른 점만 적고 02 문서로 넘긴다.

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
  └ 정규화 (scope full, convert 아님) normalize_step.normalize_layout     통과 → 분석과 계획을 다시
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

**언제 도는지.** 실행마다 한 번, `Orchestrator._run_guard`가 보고서를 만들기 전에 정한다. 흐름(flow)이 `remediation`이면 값은 빈
문자열이고 이 문서의 어떤 단계도 돌지 않는다. 값은 세 가지다.

- `reduced`: 프레임워크를 그대로 두고 JDK 21과 Jakarta만 올린다.
- `convert`: 사내 규정의 Spring Boot 프로젝트를 새로 만들고, 그 뒤는 보통 이관처럼 간다.
- `upgrade`: 프레임워크를 Spring Boot를 지원하는 버전으로 올리고 그 자리에서 Boot 방식으로 바꾼다.

값은 화면의 답에서 온다. in-process는 웹 서버가 `stream_graph`에 넘기고, Job 모드는 `request.json`에 적은 값을 Worker가 자식의
`--framework-mode`로 넘긴다(Job 환경 변수 `SBMIG_FRAMEWORK_MODE`는 비교에만 쓴다). 아무 값도 오지 않으면 서버 기본값 `framework.mode`(기본 `upgrade`)를 쓴다. 화면에서 값이
어떻게 오는지는 [01-entry.md](01-entry.md)에 있다. 이 값은 "프레임워크 프로젝트라면 이렇게 하라"는 뜻이다. 실제로 프레임워크
프로젝트인지는 분석 단계가 정한다. 배포한 설정은 `upgrade.min_version`이 비어 있으므로 업그레이드를 쓸 수 없다. 그래서 회사 설정이 그 값을 채우기 전에는 처리 방법을 고르지 않은 실행이 사실상 `reduced`로 돈다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `parse_framework_mode` | `sbmig/loop/convert.py` | 받은 값을 `FRAMEWORK_MODES` 가운데 하나로 바꾼다. 모르는 값이면 실행 전에 ValueError를 던진다. |
| 2 | `check_framework_mode` | `sbmig/web/runs.py` | 웹 업로드의 값을 검사한다. 모르는 값이면 `FrameworkModeError`다. |
| 3 | `mode_unavailable` | `sbmig/web/runs.py` | 고른 방법을 이 서버 설정으로 쓸 수 없으면 거절할 오류를 돌려준다. `reduced`와 빈 값은 언제나 된다. |
| 4 | `effective_default_mode` | `sbmig/web/runs.py` | 고르지 않은 업로드에 쓰일 값을 화면에 알려 준다. 서버 기본값을 쓸 수 없으면 `reduced`다. |
| 5 | `Orchestrator._run_guard` | `sbmig/loop/orchestrator.py` | 실행을 연다. 값이 없거나 비었으면 고르지 않은 것(`chosen=False`)으로 보고 `framework.mode`를 쓴다. |
| 5.1 | `Orchestrator.check_framework_mode` | `sbmig/loop/orchestrator.py` | 값을 정리한다. None이면 `framework.mode`를 기본값으로 `parse_framework_mode`에 넘긴다. |
| 5.2 | `Orchestrator.convert_available` | `sbmig/loop/orchestrator.py` | `convert.enabled`와 프레임워크 이름이 있으면 True다. 기본값 `convert`를 쓸 수 없으면 `reduced`로 바꾼다. |
| 5.3 | `Orchestrator.upgrade_available` | `sbmig/loop/orchestrator.py` | `upgrade.enabled`, `upgrade.min_version`, 프레임워크 이름이 모두 있으면 True다. 기본값 `upgrade`를 쓸 수 없으면 `reduced`로 바꾼다. |
| 5.4 | `Orchestrator._upgrade_unavailable_cause` | `sbmig/loop/orchestrator.py` | 기본값을 바꾼 이유를 설정 이름으로 돌려준다. 저널의 `fallback` 문장에 들어간다. |
| 5.5 | `reset` | `sbmig/loop/framework_floor_step.py` | 버전 하한 판단의 실행별 상태를 비운다. |

**읽는 것 / 쓰는 것.** 설정 `framework.mode`, `convert.enabled`, `upgrade.enabled`, `upgrade.min_version`, `framework.name`,
`framework.artifacts`. 저널 `framework_mode` {`framework_mode`, `chosen`, 바꿨으면 `fallback`}. `report.framework_mode`.
오케스트레이터 상태 `_framework_mode`, `_framework_mode_chosen`.

**멈추거나 실패하는 경우.** 모르는 값은 실행이 열리기 전에 끝난다. 웹이 업로드를 거절한다. 직접 고른
`convert`나 `upgrade`를 이 서버가 쓸 수 없을 때도 웹이 업로드를 거절한다. 웹의 검사를 지난 값도 실행 프로세스의 설정으로 쓸 수 없으면 접수에서
`aborted:convert-unavailable` 또는 `aborted:upgrade-unavailable`로 끝난다(3절, 4절).

## 2. 접수: 버전 하한 검사 (convert만)

**언제 도는지.** `Orchestrator._step_intake`에서 Struts 1 검사 바로 뒤, 전환 앞에서 `check_intake`를 부른다. 흐름이 `full`이고
처리 방법이 `convert`이며 `framework.min_supported_version`과 `framework.artifacts`가 모두 있을 때만 판단한다. 전환은 작업 트리를
바꾸므로 그 뒤에는 올라온 버전을 읽을 수 없다. 그래서 `convert`만 여기서 보고, 다른 방법은 분석 단계(5절)에서 본다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `check_intake` | `sbmig/loop/framework_floor_step.py` | 접수의 판단을 한다. 거절하면 True를 돌려준다. 트리는 바꾸지 않는다. |
| 1.1 | `floor_value` | `sbmig/loop/framework_floor_step.py` | 이 실행에 쓸 하한을 돌려준다. 검사하지 않는 실행이면 빈 문자열이다. |
| 1.2 | `intake_items` | `sbmig/analyze/framework_floor.py` | Maven 없이 빌드에 드는 pom의 직접 선언만 읽어 판단할 항목을 만든다. test 범위는 빼고 profile이 바꿀 수 있는 버전은 "읽지 못함"으로 둔다. |
| 1.2.1 | `intake_poms` | `sbmig/analyze/framework_floor.py` | 판단할 pom을 고른다. 루트 pom이 있으면 그 reactor(`root`), 없으면 접수가 만들 집계 pom이 묶을 pom(`aggregator`), 그것도 아니면 모두(`all`)다. |
| 1.2.2 | `detect_framework` | `sbmig/analyze/framework.py` | 고른 pom에서 설정의 프레임워크 아티팩트 선언을 찾는다(5절과 같은 판단기). |
| 1.2.3 | `text_facts` | `sbmig/analyze/framework_floor.py` | pom 글만으로는 믿을 수 없는 버전(profile, `.mvn/maven.config`)과 test 범위 선언을 모은다. |
| 1.3 | `judge` | `sbmig/analyze/framework_floor.py` | 항목을 하한과 비교해 `below`, `ok`, `unknown`, `not-found` 가운데 하나를 정한다. 버전은 글자로 비교한다. |
| 1.3.1 | `below` | `sbmig/analyze/framework_floor.py` | 버전 하나가 하한보다 낮은지 숫자 마디로 본다. 판단할 수 없으면 None이다. |
| 1.4 | `_intake_capture_judge` | `sbmig/loop/framework_floor_step.py` | 글이 거절하지 않았고 루트 pom이 있으면 effective pom을 한 번 캡처해 분석과 같은 항목으로 다시 판단한다. |
| 1.4.1 | `Orchestrator._capture_effective_named` | `sbmig/loop/orchestrator.py` | `logs/effective-depmgmt-floor.json`으로 effective pom을 캡처한다. 접수의 보통 캡처와는 다른 파일이다. |
| 1.4.2 | `capture_items` | `sbmig/analyze/framework_floor.py` | 캡처와 트리의 jar로 판단 항목을 만든다. 부모에서 온 근거도 들어간다. |
| 1.5 | `_record` | `sbmig/loop/framework_floor_step.py` | 판단을 실행마다 한 번만 저널과 로그에 남긴다. |
| 1.6 | `_refuse` | `sbmig/loop/framework_floor_step.py` | 거절을 남긴다. 플래그, 인수인계 첫 줄, 중단 사유다. |
| 1.6.1 | `abort_reason` | `sbmig/analyze/framework_floor.py` | 가장 낮은 버전과 그 자리, 지원하는 버전을 담은 영어 중단 사유를 만든다. 동봉 jar가 정한 거절이면 jar를 바꾸라고 쓴다. |
| 2 | `after_convert` | `sbmig/loop/framework_floor_step.py` | 전환이 트리를 바꿨거나 전환에서 실행이 끝났으면 접수의 답을 최종 답으로 기록한다. `unknown`이면 판단하지 않았다는 줄을 더한다. |

**읽는 것 / 쓰는 것.** 올라온 pom, `logs/effective-depmgmt-floor.json`(캡처를 쓴 경우, 저널 `effective_depmgmt_floor`). 저널 `framework_floor` {`result`, `floor`,
`lowest`, `checked`: `intake`, `items` 20개까지, `capture`}. 플래그 `framework-version-unsupported`. 인수인계 첫 줄은
`framework version not supported:`로 시작한다. 판단하지 못한 경우는 `framework version not judged:` 줄이다.

**멈추거나 실패하는 경우.** `below`면 `Orchestrator._abort`로 중단한다(플래그 `aborted`, 종료 코드 3). Maven도 LLM도 부르지 않는다.
판단하다 예외가 나면 거절하지 않는다. "판단할 수 없음"은 절대 거절 사유가 아니다.

## 3. 접수: 사내 규정 전환 (convert)

**언제 도는지.** `Orchestrator._step_intake`에서 버전 하한 뒤, 빌드 도구 확인 앞에서 `Orchestrator._intake_convert`를 부른다.
흐름 `full`이고 처리 방법이 `convert`인 실행만 무엇인가를 한다. 다른 실행은 바로 True다. 아래 네 부분으로 나눠 설명한다.

### 3.1 전환할지 정하고 이름과 버전 준비

전환 여부는 내용으로 정한다. 프레임워크의 서비스 XML(activity 형식)이나 SQL 파일이 있으면 전환할 것이 있다. 없으면
`convert.force`가 정한다. `chosen`(기본)은 이번 실행이 처리 방법을 직접 골랐을 때만, `always`는 언제나, `never`는 하지 않는다.
강제 전환은 `convert.carry_own`이 켜져 있어야 한다(옮길 코드가 없으면 화면만 남기 때문이다).

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._intake_convert` | `sbmig/loop/orchestrator.py` | 전환 단계 전체다. 쓸 수 없는 설정이나 실패면 False를 돌려주고 실행이 끝난다. |
| 1.1 | `Orchestrator._framework_name` | `sbmig/loop/orchestrator.py` | 화면과 보고서의 프레임워크 이름(`framework.name`, 없으면 아티팩트 이름에서 만든 이름)을 돌려준다. 비면 전환할 수 없다. |
| 1.2 | `load_rules` | `sbmig/fwconvert/rules.py` | `knowledge/fwconvert/rules.yml`에 `convert.rules`를 덧씌우고 `{Fw}` 자리에 프레임워크 이름을 채운다. |
| 1.3 | `Orchestrator._has_convertible` | `sbmig/loop/orchestrator.py` | 전환할 것이 있는지와 이름으로 후보인 파일 수를 파이프라인에 묻는다. 읽기만 한다. |
| 1.3.1 | `convertible_summary` | `sbmig/fwconvert/pipeline.py` | 파일 앞부분의 태그만 보고 SQL 파일이나 activity 형식 서비스가 있는지 정한다. |
| 1.4 | `Orchestrator._convert_skipped` | `sbmig/loop/orchestrator.py` | 전환할 것이 없거나 강제하지 않으면 트리를 그대로 두고 계속한다. 직접 고른 실행이면 왜 안 했는지 인수인계 맨 앞에 쓴다. |
| 1.5 | `read_names` | `sbmig/loop/convert.py` | 생성할 패키지와 프로젝트 이름을 루트 pom, 없으면 최상위 pom의 groupId, artifactId에서 읽는다. Maven은 부르지 않는다. |
| 1.6 | `Orchestrator._entered_project_name` | `sbmig/loop/orchestrator.py` | pom에서 이름을 못 읽은 경우의 바탕 이름을 정한다. 웹에서 입력한 이름, 오케스트레이터가 받은 ZIP의 이름(웹에서는 `source` 또는 `<run id>-<업로드 이름>`), 작업 폴더 이름 순서다. 웹 업로드는 프로젝트명을 적어야 받으므로 보통 첫 이름을 쓴다. |
| 1.7 | `project_domain` | `sbmig/loop/convert.py` | pom에서 이름을 못 읽은 경우에만, 입력한 프로젝트 이름과 `convert.domains`로 도메인 코드를 정한다. |
| 1.8 | `Orchestrator._dry_nothing_to_carry` | `sbmig/loop/orchestrator.py` | dry run에서 강제 전환할 트리에 옮길 것이 없는지 묻는다. dry run은 여기서 트리를 바꾸지 않고 끝낸다. |
| 1.9 | `Orchestrator._convert_version_lookup` | `sbmig/loop/orchestrator.py` | 수정 루프의 버전 사전 시도와 같은 저장소 집합의 조회기(`RepositoryLookup`)를 만든다. |
| 1.10 | `newest_release` | `sbmig/loop/convert.py` | `convert.versions`에서 값이 빈 의존성(기본은 MyBatis 스타터)의 최신 정식 릴리스를 찾는다. 못 찾으면 전환할 수 없다. |
| 1.11 | `Orchestrator._carry_options` | `sbmig/loop/orchestrator.py` | 원본 코드를 옮기는 데 필요한 옵션을 만든다. 프레임워크 판단 함수, 로컬 저장소 경로, jar를 받는 함수, 동봉 jar 목록이다. |
| 1.11.1 | `Orchestrator._convert_bundled_jars` | `sbmig/loop/orchestrator.py` | 어떤 pom도 선언하지 않은 트리 안 jar의 경로를 분석 단계와 같은 기준으로 돌려준다. |
| 1.11.2 | `JarFetcher.__init__` | `sbmig/loop/fwfetch.py` | `convert.port`도 켜져 있으면 프레임워크 jar를 저장소에서 받아 `convert/fwjars/`에 둘 함수 객체를 만든다(3.3절). |
| 1.12 | `Orchestrator._convert_left_out` | `sbmig/loop/orchestrator.py` | 이름을 최상위 pom에서 가져왔으면 pom만 있어 뺀 최상위 pom 목록을 돌려준다. |

`convert.enabled`가 꺼졌거나, 이름이 없거나, 규칙을 못 읽거나, pom에서 이름을 못 읽었는데 `convert.package_root`도 비었거나,
버전을 못 찾으면 `Orchestrator._convert_unavailable`이 중단한다.

### 3.2 생성: `convert_project`

`Orchestrator._intake_convert`는 `<run dir>/convert/out`을 비운 뒤 파이프라인을 부른다. 파이프라인은 원본 폴더에 쓰지 않고 출력
폴더에만 쓴다. 생성하는 것은 서비스 XML에서 나온 컨트롤러, 서비스, 저장소 클래스, SQL 파일에서 나온 MyBatis mapper, 모듈 pom과
애플리케이션 클래스, `application.yml`, 복사한 JSP와 정적 파일, 화면 주소마다의 페이지 컨트롤러다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `convert_project` | `sbmig/fwconvert/pipeline.py` | 원본을 읽어 생성한 Spring Boot 프로젝트를 출력 폴더에 쓰고 `ConvertResult`를 돌려준다. 출력 폴더가 비어 있지 않거나 원본 안이면 아무것도 쓰지 않는다. |
| 1.1 | `run_rules` | `sbmig/fwconvert/pipeline.py` | 규칙에 적힌 웹 루트에 화면 파일이 없으면 트리의 웹 루트(`WEB-INF`의 부모)를 찾아 이번 전환의 규칙에 더한다. |
| 1.2 | `_stages` | `sbmig/fwconvert/pipeline.py` | 출력 폴더에 쓰기 전의 단계를 모두 실행한다. 전환할 것이 없으면 (None, 결과)다. |
| 1.2.1 | `scan_tree` | `sbmig/fwconvert/inventory.py` | 트리를 한 번 돌며 파일을 종류(서비스 XML, SQL, mapper, JSP, 정적 파일, DB 설정, 자바)로 나누고 클래스를 분류한다. |
| 1.2.2 | `derive_identity` | `sbmig/fwconvert/identity.py` | 생성할 프로젝트의 이름, 도메인, 기본 패키지, 모듈 이름을 정한다. |
| 1.2.3 | `convert_mappers` | `sbmig/fwconvert/sqlmap.py` | 프레임워크 SQL 파일을 MyBatis mapper로 바꾸고 원래 있던 mapper는 복사한다. |
| 1.2.4 | `decompose_services` | `sbmig/fwconvert/servicexml.py` | 서비스 XML을 서비스 정의(activity, 쓰는 SQL 문)로 나눈다. |
| 1.2.5 | `extract_api_map` | `sbmig/fwconvert/apimap.py` | JSP와 JS에서 화면 주소, `.mvc` 주소, REST 호출을 모은다. |
| 1.2.6 | `build_resources` | `sbmig/fwconvert/resources.py` | 서비스와 mapper, 화면 주소로 리소스(컨트롤러 한 벌의 단위)를 만든다. |
| 1.2.7 | `generate_resource` | `sbmig/fwconvert/javagen.py` | 리소스 하나로 서비스 인터페이스, 로직, 저장소, 컨트롤러 소스를 만든다. |
| 1.2.8 | `risk_queue` | `sbmig/fwconvert/inventory.py` | 위험 점수가 높은 원본 클래스마다 확인 항목을 만든다. |
| 1.2.9 | `scan_datasource` | `sbmig/fwconvert/datasource.py` | 원본 설정 파일에서 데이터소스를 찾는다. 비밀번호 값은 담지 않는다. |
| 1.2.10 | `check_options` | `sbmig/fwconvert/skeleton.py` | Boot 버전과 MyBatis 스타터 버전 같은 옵션이 모자라면 오류 줄을 만든다. |
| 1.2.11 | `generate_skeleton` | `sbmig/fwconvert/skeleton.py` | 모듈 pom, 애플리케이션 클래스, `application.yml`을 만든다. 옮기기가 켜져 있으면 3.3절 뒤에 다시 만든다. |
| 1.3 | `write_generated` | `sbmig/fwconvert/javagen.py` | 생성한 파일을 출력 폴더에 UTF-8로 쓴다. |
| 1.4 | `copy_frontend` | `sbmig/fwconvert/frontcopy.py` | JSP와 정적 파일을 정적 파일 폴더 아래로 복사한다. `WEB-INF` 안의 정적 파일은 복사하지 않는다. |
| 1.5 | `fix_jsp_paths` | `sbmig/fwconvert/frontcopy.py` | 복사한 JSP의 include, forward, import 절대 경로를 새 자리로 고친다. |
| 1.6 | `transform_ajax` | `sbmig/fwconvert/ajax.py` | JS와 JSP의 공통 ajax 호출 주소를 REST 주소로 바꾼다. |
| 1.7 | `generate_page_controllers` | `sbmig/fwconvert/javagen.py` | 화면 주소마다 JSP를 보여 주는 페이지 컨트롤러를 만든다. |
| 1.8 | `_carry` | `sbmig/fwconvert/pipeline.py` | 원본 코드를 옮긴다(3.3절). 옮긴 것을 반영해 뼈대를 다시 만든다. |
| 1.9 | `duplicate_mappings` | `sbmig/fwconvert/javagen.py` | 생성한 컨트롤러 둘이 같은 주소를 받는 경우를 한 줄씩 찾는다. 결과의 오류 줄이 된다. |
| 1.10 | `unexposed_endpoints` | `sbmig/fwconvert/resources.py` | 주소가 없어 밖에서 부를 수 없는 메서드를 모은다. |

### 3.3 원본 코드 옮기기 (carry)

`convert.carry_own`이 켜져 있으면 원본 프로젝트가 직접 만든 클래스, pom의 라이브러리, 프로젝트 안 jar, 스프링 빈 설정 XML과
그것이 가리키는 properties 파일, classpath 폴더의 그 밖의 파일을 결과의 boot 모듈로 옮긴다. "옮긴다"는 글자 그대로라는 뜻이다.
옛 프레임워크에 얽힌 클래스와 빈은 옮기지 않고 이유와 함께 행으로 남긴다. 확실하지 않으면 옮기지 않고 이름을 남긴다. 결과에는
데이터소스가 정확히 하나 남는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_carry_plan` | `sbmig/fwconvert/pipeline.py` | 클래스, 라이브러리, 빈 설정 가운데 옮길 것을 정한다. 파일은 쓰지 않는다. 옮기기가 예외를 던지면 오류 한 줄로 남긴다. |
| 1.1 | `carry_own` | `sbmig/fwconvert/owncarry.py` | 프레임워크 타입을 정하고 클래스, 라이브러리, jar를 차례로 판단해 `(OwnCarry, FrameworkTypes)`를 돌려준다. |
| 1.1.1 | `framework_types` | `sbmig/fwconvert/owncarry.py` | 프레임워크 아티팩트(설정의 판단 함수에 맞는 as-is 의존성과 같은 groupId의 아티팩트)의 jar를 트리, 로컬 저장소, 저장소 조회기 순서로 읽어 프레임워크 패키지를 알아낸다. `convert.framework_packages`도 더한다. 읽은 jar도 설정한 패키지도 없을 때만 이름으로 판단한다. |
| 1.1.1.1 | `JarFetcher.__call__` | `sbmig/loop/fwfetch.py` | `convert.port`가 켜진 실행에서만 넘어온다. 로컬 저장소에 그 파일이 없으면 jar(또는 pom이 선언한 분류자 jar)를 받아 `convert/fwjars/<g>/`에 둔다. 값 검사, 링크 거절, 횟수와 크기 상한이 있다. 옮겨 쓰기의 `javap` 입력이고 패키지 판단에는 쓰지 않는다. |
| 1.1.2 | `carry_classes` | `sbmig/fwconvert/owncarry.py` | pom이 정한 소스 폴더와 package 줄로 짐작한 폴더의 `.java`를 보고 `unreadable`, `duplicate`, `collision`, `uses-framework`, `refers-to-left`로 남기거나 boot 모듈의 같은 패키지 경로로 글자 그대로 옮긴다. 파일은 쓰지 않는다. |
| 1.1.3 | `carry_libraries` | `sbmig/fwconvert/owncarry.py` | 모든 pom의 `<dependencies>`에서 옮길 의존성을 고른다. 트리의 모듈과 생성 pom이 이미 선언한 g:a는 행 없이 빼고, 프레임워크, 컨테이너, test, system 범위와 읽지 못한 pom은 행으로 남긴다. 버전은 추정하지 않는다. |
| 1.1.4 | `carry_jars` | `sbmig/fwconvert/owncarry.py` | pom이 선언하지 않은 트리 안 jar를 boot 모듈의 `lib/`로 옮길 내용을 만든다. 프레임워크 jar와 컨테이너 API jar, 이름이 겹친 jar는 행으로 남긴다. pom에는 선언하지 않는다. |
| 1.2 | `accounted_files` | `sbmig/fwconvert/pipeline.py` | 변환기와 화면 복사가 이미 읽은 원본 파일(서비스 XML, SQL, mapper, JSP)을 돌려준다. 그 밖의 파일로 다시 옮기지 않는다. |
| 1.3 | `carry_context` | `sbmig/fwconvert/ctxcarry.py` | `web.xml`이 선언한 루트 컨텍스트(없으면 데이터소스 파일, 그다음 `applicationContext.xml`)부터 빈 설정 파일을 따라가 옮길 바이트를 만든다. 옮기지 못하는 빈과 요소는 빼고 행으로 남긴다. 예외를 던지지 않는다. |
| 1.3.1 | `_Carry.run` | `sbmig/fwconvert/ctxcarry.py` | 루트 위치를 찾고 import를 따라 파일을 읽은 뒤, 웹 계층 파일과 읽지 못한 파일은 행으로 남긴다. 옮길 파일에 import 정리, 빈 규칙, 연쇄 제거, 빈 파일 빼기, properties 옮기기를 차례로 하고 애플리케이션 클래스가 부를 위치(`imports`)를 정한다. |
| 1.3.1.1 | `_Carry._datasource_rule` | `sbmig/fwconvert/ctxcarry.py` | 빈 규칙(`_Carry._bean_rules`) 안에서 불린다. 결과에 데이터소스 선언이 정확히 하나 남도록 정한다. `application.yml`에 DB 연결이 있으면 그 선언을 빼고, 없으면 하나를 그대로 두고 `datasource_kept`에 남긴다. |
| 1.3.1.2 | `carry_resources` | `sbmig/fwconvert/rescarry.py` | `_Carry.run`의 끝에서 classpath 폴더의 그 밖의 파일을 같은 classpath 경로로 옮기거나, 옮기지 않은 이유를 행으로 남긴다. 어떤 파일도 말없이 빠지지 않는다. |
| 2 | `_write_exact` | `sbmig/fwconvert/pipeline.py` | 옮긴 파일을 글자 그대로 쓴다. 이미 있는 파일은 덮어쓰지 않는다. |
| 3 | `generate_skeleton` | `sbmig/fwconvert/skeleton.py` | 옮긴 라이브러리와 불러올 빈 설정 파일(`@ImportResource`)을 넣어 뼈대를 다시 만든다. |

### 3.4 작업 트리 바꿔 넣기와 기록

파이프라인이 끝나면 원본 `web.xml`의 선언을 먼저 모으고(바꿔 넣은 뒤에는 원본이 없다), 작업 트리를 생성한 프로젝트로 바꾼다.
전환 커밋이 생기기 전에는 원본 파일을 하나도 지우지 않는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `result_problem` | `sbmig/loop/convert.py` | 결과를 쓸 수 없으면(출력 폴더 거절, pom을 쓰지 못함) 이유를 돌려준다. |
| 2 | `Orchestrator._convert_web_xml` | `sbmig/loop/orchestrator.py` | 결과에 없을 원본 `web.xml` 선언을 바꿔 넣기 전에 모은다. 값은 담지 않는다. IDE 복사본 폴더는 빼고, 백업 폴더로 볼 낱말은 전환 규칙에서 읽는다. 모으다 실패하면 "모른다"는 행 하나다. |
| 2.1 | `collect` | `sbmig/fwconvert/webxml_left.py` | `web.xml`마다 서블릿, 필터, 리스너, context-param 선언을 행으로 만든다. `WEB-INF` 밖의 `web.xml`은 보통의 `web.xml`이 하나도 없을 때만 읽는다. 읽지 못한 파일은 `unreadable` 행이다. |
| 3 | `Orchestrator._swap_and_commit` | `sbmig/loop/orchestrator.py` | 작업 트리를 바꾸고 전환 커밋을 만든다. 중간에 실패하면 원래대로 되돌린다. `KeyboardInterrupt` 같은 중단 예외도 되돌린 뒤 다시 던진다. |
| 3.1 | `generated_paths` | `sbmig/loop/convert.py` | 생성 폴더의 일반 파일 목록을 만든다. 루트 `pom.xml`이 없으면 실패다. |
| 3.2 | `write_marker` | `sbmig/loop/convert.py` | 첫 이름 바꾸기 전에 `convert/swap.json`(`state: moving`)을 쓴다. 프로세스가 죽어도 원본이 어디 있는지 알 수 있다. |
| 3.3 | `TreeSwap.move_aside` | `sbmig/loop/convert.py` | `.git`, `.sbmig`를 뺀 최상위 항목을 모두 `convert/asis/`로 이름만 바꿔 옮긴다. |
| 3.4 | `TreeSwap.move_in` | `sbmig/loop/convert.py` | 생성한 파일을 프로젝트 루트로 옮긴다. |
| 3.5 | `Orchestrator._port_may_run` | `sbmig/loop/orchestrator.py` | 옮겨 쓰기가 돌 수 있으면 `convert/asis/`를 남겨 둔다. 아니면 `TreeSwap.finish`로 지운다. |
| 3.6 | `Orchestrator._swap_failed` | `sbmig/loop/orchestrator.py` | 실패하면 `TreeSwap.rollback`으로 되돌리고 git index를 원본 커밋으로 맞춘다. 결과를 `kept`, `restored`, `inexact`, `lost`로 말한다. |
| 4 | `Orchestrator._convert_done` | `sbmig/loop/orchestrator.py` | 결과를 기록한다. 플래그, 저널, `report.conversion`, `convert/` 아래 파일, 코드 변경 화면의 기준 커밋이다. |
| 4.1 | `conversion_info` | `sbmig/loop/convert.py` | `report.conversion`(`ConversionInfo`)을 만든다. 확인 항목은 발췌 없이 200개까지다. |
| 4.2 | `apply_carry` | `sbmig/loop/convert.py` | 옮긴 것과 옮기지 않은 것을 `ConversionInfo`에 채운다. 행은 `cap_rows`로 줄이되 `web.xml` 행이 가리키는 클래스의 행은 줄이지 않고, 전체 수와 "종류:이유"별 개수는 줄이지 않는다. |
| 4.3 | `Orchestrator._bean_java_note_apps` | `sbmig/loop/orchestrator.py` | 전환이 만든 애플리케이션 클래스 경로(`generated_app_class`)를 XML 빈 옮기기 단계의 후보로 적는다. |
| 4.4 | `bean_java_pinned` | `sbmig/loop/convert.py` | 전환이 원본 그대로 옮긴 데이터소스 빈을 XML 경로마다 돌려준다. XML 빈 옮기기 단계가 이 빈을 옮기지 않는다. |
| 4.5 | `safe_queue` | `sbmig/loop/convert.py` | `convert/queue.json`에 쓸 확인 항목을 만든다. 발췌를 포함한 모든 값의 비밀 값을 가린다. |
| 4.6 | `carry_record` | `sbmig/loop/convert.py` | 옮기기가 돈 경우 `convert/carry.json`에 쓸 전체 목록을 만든다. 개수, 클래스와 jar의 자리, 라이브러리, 행이고 값은 없다. 모든 글은 비밀 값을 가린다. |
| 4.7 | `Orchestrator._convert_carry_notes` | `sbmig/loop/orchestrator.py` | 옮긴 것과 옮기지 않은 것을 인수인계 두 줄, 플래그, 저널 `convert_carry`로 남긴다. 둘 다 없으면 아무것도 하지 않는다. |
| 4.8 | `duplicate_followup` | `sbmig/loop/convert.py` | 생성한 컨트롤러의 주소 중복 오류가 있으면 인수인계 맨 앞 줄을 만든다. 담당자가 하나를 고를 때까지 애플리케이션이 뜨지 않는다는 줄이다. |
| 4.9 | `web_xml_followup` | `sbmig/loop/convert.py` | 원본 `web.xml` 선언이 결과에 없다는 인수인계 줄을 만든다. 종류별 개수만 쓴다. 줄이 있으면 플래그 `webxml-not-carried`를 붙이고 저널 `convert_web_xml`을 남긴다. |
| 4.10 | `Orchestrator._note_pom_only` | `sbmig/loop/orchestrator.py` | 이름을 최상위 pom에서 가져왔을 때 pom만 있어 뺀 최상위 pom마다 인수인계 줄, 플래그 `pom-only-left-out`, 저널 `pom_only_left_out`을 남긴다. 파일은 건드리지 않는다. |
| 4.11 | `Orchestrator._forced_lines` | `sbmig/loop/orchestrator.py` | 강제 전환이면 서비스 XML과 SQL 없이 전환했다는 줄(이름만 프레임워크 파일 같던 파일이 있었으면 그 줄도)을 전환의 첫 줄 바로 뒤에 넣는다. |

**읽는 것 / 쓰는 것.** 설정 `convert.*`(`enabled`, `force`, `carry_own`, `package_root`, `domains`, `default_domain`,
`group_id`, `version`, `versions`, `jdbc_drivers`, `rules`, `framework_packages`, `port`), `knowledge/fwconvert/rules.yml`,
`knowledge/fwconvert/context_beans.yml`, `knowledge/fwconvert/carry.yml`. 실행 폴더 `convert/out/`(생성 중),
`convert/asis/`(바꿔 넣는 동안, 옮겨 쓰기가 돌 실행은 그 단계까지), `convert/swap.json`, `convert/queue.json`,
`convert/summary.json`, `convert/carry.json`, `convert/fwjars/`. 커밋 `convert: generated Spring Boot project`(실행의 두 번째
커밋). 저널 `framework_convert_skipped` {`reason`(`nothing to convert`, `nothing readable`, `carry off`, `nothing to carry`,
`dry_run` 가운데 하나), `chosen`, `policy`}, `framework_converted`, `convert_carry`, `convert_web_xml`, `pom_only_left_out`,
`framework_convert_unavailable`, `framework_convert_failed`. 플래그 `framework-converted`, `convert-forced`, 옮기기의 플래그,
`web.xml` 줄의 플래그 `webxml-not-carried`. `ws.change_base_commit`이 전환 커밋이 된다.

**멈추거나 실패하는 경우.**
- 쓸 수 없는 설정: `aborted:convert-unavailable`. 사유는 `framework conversion is not available: `로 시작하고 빠진 설정과 고칠 설정 이름을 말한다. 종료 코드 3.
- 파이프라인 예외, 결과 문제, 바꿔 넣기 실패: `aborted:convert-failed`. 사유는 `framework conversion failed: `로 시작하고 끝에
  트리 상태를 말한다(`the project was left as uploaded`, `the project was put back as uploaded`, 다 되돌리지 못했으면 원본이 남은 폴더와 항목). 종료 코드 3.
- 전환할 것이 없음: 멈추지 않는다. 트리를 그대로 두고 계속하며, 분석이 프레임워크를 찾으면 `reduced`처럼 간다.

**그 뒤.** 전환한 트리는 생성한 Spring Boot 프로젝트다. 프레임워크 아티팩트는 옮기지 않으므로 분석은 보통 프레임워크를 찾지 못하고
계획은 범위 `full`이 된다. 그래서 재구성, 구조 검토, 검증 빌드, 수정 루프는 [02-migration.md](02-migration.md) 그대로다. 다른 점은
수정 루프가 전환 기록을 받는 것(10절), 산출물 비교가 `SKIP_CONVERT`로 건너뛰는 것, 정규화가 돌지 않는 것(7절), 빌드가 통과하면
옮겨 쓰기(11절)가 도는 것이다.

## 4. 접수: 업그레이드 결정 (upgrade)

**언제 도는지.** `Orchestrator._step_intake`에서 `Orchestrator._intake_layout` 뒤(루트 pom이 없는 트리는 집계 pom이 먼저 생긴다),
첫 Maven 호출 앞에서 `Orchestrator._intake_upgrade`를 부른다. 흐름 `full`이고 처리 방법이 `upgrade`인 실행만 무엇인가를 한다.
여기서는 트리를 바꾸지 않는다. 올릴지 정하고 사실을 모으기만 한다. 실제로 올리는 일은 레시피 다음의 변환 단계(8.3절)가 한다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._intake_upgrade` | `sbmig/loop/orchestrator.py` | 업그레이드 결정 전체다. 쓸 수 없는 설정이면 False를 돌려주고 실행이 끝난다. |
| 1.1 | `rules_overlay` | `sbmig/loop/upgrade.py` | 규칙에 덧씌울 값을 만든다. `upgrade.rules`에 무시 폴더, 로컬 저장소, 프레임워크 계열 접두어를 더한다. |
| 1.1.1 | `family_prefixes` | `sbmig/loop/upgrade.py` | `framework.artifacts` 패턴에서 프레임워크 계열 artifactId의 공통 접두어를 만든다. |
| 1.2 | `load_rules` | `sbmig/fwupgrade/rules.py` | `knowledge/fwupgrade/rules.yml`에 덧씌우고 프레임워크 이름을 채운다. |
| 1.3 | `upgradable_summary` | `sbmig/fwupgrade/pipeline.py` | 프레임워크를 쓰는지, 올릴 것이 있는지 정한다. `modules.upgradable_summary`와 같다. |
| 1.3.1 | `upgradable_summary` | `sbmig/fwupgrade/modules.py` | pom의 의존성과 부모에서 프레임워크 계열을 찾고 모듈마다 버전을 본다. `web.xml`이 없고 이미 Boot 방식이며 버전이 대상 이상이면 올릴 것이 없다. |
| 1.4 | `Orchestrator._upgrade_skipped` | `sbmig/loop/orchestrator.py` | 올릴 것이 없으면(`nothing to upgrade`) 트리를 그대로 두고 `reduced`처럼 계속한다. |
| 1.5 | `build_facts` | `sbmig/loop/upgrade.py` | 대상 버전을 정한다. `upgrade.version`, 비었으면 저장소의 core 아티팩트 최신 릴리스다. `upgrade.min_version`보다 낮거나 릴리스가 없으면 `problem`이다. |
| 1.5.1 | `newest_release` | `sbmig/loop/convert.py` | 저장소 조회기에서 core 아티팩트의 최신 정식 릴리스를 찾는다. |
| 1.5.2 | `local_has` | `sbmig/loop/upgrade.py` | 로컬 Maven 저장소에 그 버전 폴더가 있으면 릴리스가 있는 것으로 본다. |
| 1.5.3 | `web_starter` | `sbmig/loop/upgrade.py` | 웹 애플리케이션에 넣을 Spring MVC starter를 `layout.starter_by_case`에서 읽는다. |
| 1.6 | `Orchestrator._upgrade_safe_notes` | `sbmig/loop/orchestrator.py` | 사실을 모으며 남긴 메모에서 비밀로 보이는 값을 지우고 길이를 줄여 저널에 쓴다. |
| 1.7 | `Orchestrator._upgrade_unavailable` | `sbmig/loop/orchestrator.py` | 설정이 없거나 대상 버전을 정하지 못하면 `aborted:upgrade-unavailable`로 중단한다. |

pom이 프레임워크를 선언하지 않으면 여기서는 아무것도 정하지 않는다(`_upgrade_not_planned`에 `no root pom` 또는
`not declared in a pom`). 분석이 다른 근거(동봉 jar, 밖의 부모 pom, 간접 의존성)로 프레임워크를 찾으면
`Orchestrator._upgrade_not_applied`가 그 사실을 알리고 실행은 `reduced`로 간다.

**읽는 것 / 쓰는 것.** 설정 `upgrade.*`(`enabled`, `version`, `min_version`, `xmlns_base`, `fix_loop`, `recipe_sets`,
`versions`, `rules`), `knowledge/fwupgrade/rules.yml`, 로컬 Maven 저장소. 오케스트레이터 상태 `_upgrade_pending`
(`PendingUpgrade`: 이름, 규칙, core 판단 함수, 사실, 요약). 저널 `framework_upgrade_planned` {`from_version`, `to_version`,
`boot_version`, `source`, `notes`}, `framework_upgrade_skipped`, `framework_upgrade_unavailable`.

**멈추거나 실패하는 경우.** 쓸 수 없는 설정이나 대상 버전 문제: `aborted:upgrade-unavailable`, 사유
`framework upgrade is not available: …`, 종료 코드 3. 판단 자체의 예외: `Orchestrator._upgrade_failed`(트리 `kept`),
`aborted:upgrade-failed`, 종료 코드 3.

## 5. 분석: 프레임워크 검출과 범위

**언제 도는지.** 모든 `full` 실행의 분석 단계에서 돈다. `framework.artifacts`가 비어 있으면 검사하지 않는다(`profile.framework`가
None). 분석기 `analyze_project`가 파일만 보고 근거를 찾고, `Orchestrator._step_analyze`가 ADF와 소스 없는 reactor 검사 뒤에
`Orchestrator._check_framework`를 불러 결과를 기록한다.

근거를 찾는 곳은 네 군데이고 이 순서다. `direct`는 프로젝트 pom의 `<dependencies>`(`<dependencyManagement>`만 있는 것은 근거가
아니다), `parent`는 프로젝트 밖 부모가 물려준 의존성(접수의 as-is effective pom 캡처로 본다), `bundled`는 pom이 선언하지 않은 트리
안 jar, `transitive`는 다른 라이브러리가 끌고 온 경우다. 한 실행은 범위가 하나다. MSA도 그렇다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `analyze_project` | `sbmig/analyze/analyzer.py` | 프로필을 만들다가 동봉 jar 검사 뒤에 프레임워크 검사를 한다. Maven은 부르지 않는다. |
| 1.1 | `detect_framework` | `sbmig/analyze/framework.py` | `direct`, `parent`, `bundled` 근거를 찾는다. 읽지 못한 출처는 `unchecked`에 `<출처>: <이유>`로 남긴다. |
| 1.1.1 | `_load_capture` | `sbmig/analyze/framework.py` | 접수가 저장한 as-is effective pom(`logs/effective-depmgmt.json`)을 읽는다. |
| 1.2 | `decide_scope` | `sbmig/analyze/framework.py` | 근거와 설정으로 범위를 정한다. `framework.scope: jdk-jakarta`이고 적용되는 근거가 있으면 `jdk-jakarta`, 아니면 `full`이다. 이름과 `fix_loop`도 여기서 정한다. |
| 2 | `Orchestrator._check_framework` | `sbmig/loop/orchestrator.py` | 분석 결과를 기록하고 거절 여부를 돌려준다. 예외를 던지지 않는다. |
| 2.1 | `transitive_evidence` | `sbmig/analyze/framework.py` | 아직 못 찾았고 `framework.transitive`가 `off`가 아니며 실제 Maven이고 dry run이 아니고 업그레이드 예정이 아닐 때 `mvn dependency:tree -Dincludes=…`를 한 번 실행한다. |
| 2.1.1 | `_tree_targets` | `sbmig/analyze/framework.py` | 트리를 읽을 대상을 정한다. 루트 집계 pom이 모든 서비스를 묶지 않는 MSA는 서비스마다 실행한다. |
| 2.2 | `decide_scope` | `sbmig/analyze/framework.py` | 간접 근거를 더한 뒤 범위를 다시 정하고 `profile.json`을 다시 쓴다. `transitive` 근거는 `framework.transitive: apply`일 때만 적용된다. |
| 2.3 | `check_analysis` | `sbmig/loop/framework_floor_step.py` | 버전 하한을 판단한다. 전환이 트리를 바꾼 실행은 판단하지 않는다. 업그레이드 예정인데 항목이 없으면 `unknown`이다. |
| 2.3.1 | `analysis_items` | `sbmig/analyze/framework_floor.py` | 분석 근거 가운데 판단할 항목을 만든다. `direct`는 빌드에 드는 pom 것만, 버전은 캡처에 Maven이 정한 값이 있으면 그 값이다. |
| 2.3.2 | `_warn_upgrade_floor` | `sbmig/loop/framework_floor_step.py` | 하한이 `upgrade.min_version`보다 낮지 않아 올릴 수 있는 프로젝트가 모두 거절되는 설정이면 실행마다 한 번 경고한다. |
| 2.4 | `Orchestrator._mark_upgraded` | `sbmig/loop/orchestrator.py` | 업그레이드 예정이면 `way=upgrade`, `fix_loop=upgrade.fix_loop`, `scope=jdk-jakarta`로 적는다. 분석이 근거를 못 찾았으면 접수가 찾은 core 아티팩트를 근거로 넣는다. |
| 2.4.1 | `upgrade_reason` | `sbmig/plan/planner.py` | 계획 노트가 읽을 `framework upgrade planned: <버전> on Spring Boot <버전> …` 문장을 만든다. |
| 2.5 | `Orchestrator._upgrade_not_applied` | `sbmig/loop/orchestrator.py` | 업그레이드를 골랐지만 접수가 정하지 않았는데 분석이 프레임워크를 찾았으면 건너뛴 줄을 남긴다. |
| 2.6 | `_framework_undecided` | `sbmig/loop/orchestrator.py` | 아무것도 못 찾았고 부모 pom도 의존성 트리도 읽지 못했으면 True다. 그때 플래그 `framework-unchecked`와 확인 줄을 남긴다. |
| 2.7 | `framework_followup` | `sbmig/analyze/framework.py` | 찾았으면 보고서 인수인계에 넣을 한국어 한 줄을 만든다. |
| 3 | `Orchestrator._evaluate_advisories` | `sbmig/loop/orchestrator.py` | 라이브러리 권고를 평가한다. 프레임워크 실행이면 아래에서 일부를 뺀다. |
| 3.1 | `Orchestrator._framework_kept_out` | `sbmig/loop/orchestrator.py` | 프레임워크가 쓰는 라이브러리(`framework.runs_on`)의 권고를 뺀다. 그 라이브러리는 마무리에서 한 줄로 알린다(13.2절). |
| 3.2 | `split_findings` | `sbmig/analyze/framework_libs.py` | 권고를 보여 줄 것과 프레임워크 때문에 둘 것으로 나눈다. |

**읽는 것 / 쓰는 것.** 설정 `framework.artifacts`, `framework.scope`, `framework.transitive`, `framework.name`,
`framework.fix_loop`, `framework.min_supported_version`, `framework.runs_on`. 실행 폴더 `profile.json`,
`logs/effective-depmgmt.json`. 저널 `framework_project` {`scope`, `artifacts`, `evidence`, `unchecked`, `reason`, `name`,
`fix_loop`, `way`}, `framework_check` {`found: false`}, `framework_floor` {`checked`: `analysis`}, `framework_libraries_kept`.
플래그 `framework-project`(주의 코드가 아니다), `framework-unchecked`, `framework-version-unsupported`. 인수인계의 프레임워크 줄은
ADF, Struts 1, 버전 거절, 소스 없는 reactor 줄 바로 뒤(`Orchestrator._first_lines_end`)에 들어간다.

**멈추거나 실패하는 경우.** 버전 하한 `below`면 2절과 같은 거절이다(프레임워크 실행으로 표시하기 전에 끝난다, 종료 코드 3).
검사의 다른 실패는 실행을 멈추지 않고 경고 한 줄만 남긴다.

## 6. 계획: 줄인 범위의 계획

**언제 도는지.** `Orchestrator._step_plan`이 부르는 `build_plan`에서 `profile.reduced_scope`가 True일 때다. 즉 범위가
`jdk-jakarta`인 실행이고, `reduced` 방식과 업그레이드 예정 실행이 모두 여기 온다. 범위가 `full`인 실행(전환한 트리,
`framework.scope: full`, 프레임워크가 없는 프로젝트)은 [02-migration.md](02-migration.md)의 계획이다.

줄인 범위의 계획에는 재구성, 구조 검토, `transform.compile`이 없다. 부모 pom과 프레임워크 버전은 그대로 둔다. 단계는
`transform.rewrite[@svc]`, `transform.jsp_jakarta`, (업그레이드 예정이면) `transform.framework_upgrade`, `verify.build[@svc]`
순서다. MSA는 서비스마다 단계를 만들거나, 루트 집계 pom이 모두 묶으면 루트에서 한 번 실행한다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `build_plan` | `sbmig/plan/planner.py` | 줄인 범위면 범위 노트를 맨 앞에 넣고 `_reduced_steps`로 단계를 만든 뒤 `plan.scope = "jdk-jakarta"`로 둔다. |
| 1.1 | `_scope_note` | `sbmig/plan/planner.py` | 첫 노트를 만든다. 업그레이드 예정이면 올릴 버전과 수정 루프가 `upgrade.fix_loop`를 따른다는 것을 쓴다. 아니면 "Java 21과 jakarta 레시피, 그다음 수정 루프가 있는 검증 빌드"라는 고정 문장이다. 이 문장은 `framework.fix_loop`를 읽지 않으므로 수정 루프를 끈 기본 `reduced` 실행에도 같은 문장이 나온다. 실제로 수정 루프를 할지는 10절의 `no_fix_loop`가 정한다. |
| 1.2 | `_reduced_steps` | `sbmig/plan/planner.py` | 줄인 범위의 단계를 만든다. |
| 1.2.1 | `upgraded_profile` | `sbmig/plan/planner.py` | 프로필의 `way`가 `upgrade`인지 본다. 그렇다면 레시피 묶음을 `_upgrade_buckets`로 정한다. |
| 1.2.2 | `_reduced_buckets` | `sbmig/plan/planner.py` | `framework.recipe_sets`(기본 `jdk21`, `jakarta`)의 세트를 넣는다. EE javax import가 없는 순수 Java에는 jakarta를 넣지 않고, 라이브러리로 정하는 세트는 넣지 않는다. |
| 1.2.3 | `_upgrade_buckets` | `sbmig/plan/planner.py` | `upgrade.recipe_sets`가 있으면 그 세트를, 없으면 그 케이스의 전체 이관 세트를 쓴다. 수명 끝 라이브러리 세트는 빼고 안내만 한다. |
| 1.2.4 | `_reduced_transform_step` | `sbmig/plan/planner.py` | `transform.rewrite` 단계를 만든다. 적용할 레시피가 없으면 단계를 빼고 노트를 남긴다. |
| 1.2.5 | `_verify` | `sbmig/plan/planner.py` | `verify.build` 단계를 만든다. |
| 2 | `Orchestrator._advise_plan` | `sbmig/loop/orchestrator.py` | 계획 조언(LLM)을 한다. 수정 루프를 끈 프레임워크 실행은 LLM을 부르지 않는다. |
| 3 | `Orchestrator._target_boot_lines` | `sbmig/loop/orchestrator.py` | 전체 이관의 목표 Boot 줄을 남긴다. 범위가 `full`이 아니면 바로 끝난다. |

`transform.jsp_jakarta`는 jakarta 레시피(업그레이드 예정이면 Boot 4 세트도)가 계획되고 JSP가 있을 때만 들어간다.
`layout.jsp_jakarta_rename: false`면 단계 대신 노트가 남는다.

**읽는 것 / 쓰는 것.** 설정 `framework.recipe_sets`, `upgrade.recipe_sets`, `layout.jsp_jakarta_rename`,
`plan.compile_after_rewrite`(줄인 범위에서는 쓰지 않는다는 노트만 남는다). `plan.json`, 저널 `plan` {`scope`, `name`, `fix_loop`}.

**멈추거나 실패하는 경우.** 이 단계에서 프레임워크 때문에 멈추는 경우는 없다.

## 7. 정규화: 모듈 밖 폴더에서 빌드하는 모듈

**언제 도는지.** `Orchestrator._step_plan`의 끝에서 변환 전 산출물 목록을 만든 바로 뒤, 트리를 바꾸는 첫 단계 전에
`Orchestrator._normalize_layout`을 부른다. 실제로 일하는 조건은 `wanted`가 정한다. 흐름 `full`, dry run 아님, 처리 방법이
`convert`가 아님, `normalize.mode: auto`, 변환 전 산출물 목록이 있음, 이번 실행에서 처음일 때다. 줄인 범위 실행은 처리 방법이
`upgrade`나 `reduced`이고 `normalize.framework`가 켜져 있을 때만 돈다. 그러니 보통 이관, 프레임워크 업그레이드, 줄인 범위
실행에서 돈다. 02 문서는 이 단계를 한 줄로 가리키고 이곳에 자세히 둔다.

하는 일은 이렇다. 모듈의 산출물이 모듈 밖 폴더(`../DEV/src` 같은 곳)의 파일로 만들어지면, 그 파일을 모듈의 표준 폴더로 옮기고 pom의
바깥 경로 설정을 지운다. 그리고 옮긴 트리로 원래 방식의 산출물을 다시 만들어 첫 목록과 양쪽으로, 내용까지 비교한다. 같으면 그
트리로 분석과 계획을 처음부터 다시 한다. 다르면 모두 되돌린다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._normalize_layout` | `sbmig/loop/orchestrator.py` | `normalize_layout`을 부른다. 통과하면 True다. |
| 1.1 | `normalize_layout` | `sbmig/loop/normalize_step.py` | 계획, 옮기기, 증명, 기록을 한다. 되돌리지 못하면 RuntimeError를 던진다. |
| 1.1.1 | `wanted` | `sbmig/loop/normalize_step.py` | 위의 조건을 본다. |
| 1.1.2 | `candidate_entries` | `sbmig/restructure/normalize.py` | 첫 산출물 목록에서 모듈 밖 파일로 만든 항목을 모듈별로 찾는다. 없으면 아무것도 하지 않는다. |
| 1.1.2.1 | `proof_listing` | `sbmig/restructure/normalize.py` | 목록에 두 가지를 더한다. 클래스 폴더의 `.java` 항목 가운데 같은 산출물에 클래스가 없는 것은 리소스 항목으로 넣고, 클래스가 있는 것은 소스 사본이라 뺀다(`with_java`, `java_split`). `WEB-INF/lib`의 jar 가운데 올린 파일과 바이트가 같은 것은 옮길 파일로 넣는다. |
| 1.1.3 | `plan_normalization` | `sbmig/restructure/normalize.py` | 무엇을 어디로 옮길지 계획한다. git이 추적하는지와 무시 규칙도 본다. |
| 1.1.4 | `edit_pom` | `sbmig/restructure/normalize.py` | 모듈 pom에서 바깥 소스, 리소스, war 설정을 지울 새 내용을 만든다. 목록이 설명하지 않는 것은 지우지 않는다. |
| 1.1.4.1 | `other_module_inputs` | `sbmig/restructure/normalize.py` | 다른 모듈의 pom이 읽는 프로젝트 안의 폴더를 찾는다(이 모듈의 폴더 자체는 뺀다). 지울 antrun이 그 폴더에 넣던 파일은 `fed_entries`가 이름으로 풀어 기록한다. |
| 1.1.2.2 | `outdated_why` | `sbmig/restructure/normalize.py` | 첫 목록에 `outdated_deleted`가 있으면 옮기지 않는 이유 한 줄을 만든다. 다시 돈 원래 빌드의 war 플러그인이 다른 빌드 단계가 넣은 파일을 지웠다는 뜻이다. |
| 1.1.5 | `uncompiled_sources` | `sbmig/restructure/normalize.py` | 지울 컴파일 설정의 폴더에서 목록이 설명하지 못하는 java 파일을 돌려준다. 원래 빌드 로그에 컴파일 오류가 있고 `normalize.uncompiled`가 켜져 있으면 그 파일을 소스로 옮기고, 아니면 거절한다. |
| 1.1.5.1 | `uncompiled_record` | `sbmig/restructure/normalize.py` | 컴파일하지 못해 폴더 기준으로 옮긴 소스의 수, 첫 오류, 이름을 기록 한 줄로 만든다. 산출물이 담고 있던 그 소스의 java 사본 수도 센다. |
| 1.1.6 | `_apply` | `sbmig/loop/normalize_step.py` | 계획대로 파일을 옮기고 pom을 쓴다. 덮어쓸 파일은 실행 폴더에 먼저 저장한다. 그 뒤 커밋한다. |
| 1.1.7 | `_prove` | `sbmig/loop/normalize_step.py` | 옮긴 트리를 복사본에서 원래 방식대로 다시 빌드해 목록을 만들고 첫 목록과 비교한다. |
| 1.1.7.1 | `Orchestrator._packaging_observe_run` | `sbmig/loop/orchestrator.py` | 복사본을 만들어 변환 전 빌드를 하고 산출물 목록을 남긴다(`proof=True`). |
| 1.1.8 | `_undo` | `sbmig/loop/normalize_step.py` | 증명이 실패하면 트리를 정규화 전 커밋으로 되돌린다. |
| 1.1.9 | `_undone` | `sbmig/loop/normalize_step.py` | 되돌린 이유를 저널과 기록에 남긴다. 실행은 정규화 없이 계속한다. |
| 2 | `Orchestrator._after_normalize` | `sbmig/loop/orchestrator.py` | 통과하면 보고서를 첫 분석 직전으로 되돌리고 플래그를 붙인 뒤 분석(`Orchestrator._step_analyze`)과 계획(`Orchestrator._step_plan`)을 다시 한다. |
| 3 | `Orchestrator._finalize_normalization` | `sbmig/loop/orchestrator.py` | 실행 끝에 기록과 결과 트리로 인수인계 줄을 쓴다. |
| 3.1 | `finalize_lines` | `sbmig/loop/normalize_step.py` | 정규화 줄을 만들어 인수인계 맨 앞에 둔다. |

**읽는 것 / 쓰는 것.** 설정 `normalize.mode`, `normalize.framework`, `packaging_check.*`(시간 상한). 실행 폴더 `logs/asis-artifacts.json`,
`normalize/asis-artifacts-first.json`(통과했을 때), `normalize/proof-artifacts.json`(증명이 실패했을 때). 커밋
`normalize: <module> builds from its own folders`. 저널 `layout_normalize_applied`, `layout_normalized`,
`layout_normalize_undone`, `layout_normalize_refused`, `replan`. `report.layout_normalization`, 플래그 `layout-normalized`.

**멈추거나 실패하는 경우.** 정규화는 실행을 멈추지 않는다. 계획을 못 세우거나, 시간이 60초보다 적게 남았거나, 증명이 실패하면
되돌리고 지금처럼 진행한다. `KeyboardInterrupt`와 SIGTERM은 되돌린 뒤 다시 던지므로 실행은 다른 곳의 중단과 같게 끝난다. 되돌리기 자체가
실패하면 RuntimeError가 나고 `_run_guard`가 중단으로 기록한다.

## 8. 변환 묶음: 줄인 범위에서 다른 점

### 8.1 `transform.rewrite`

**언제 도는지.** 계획에 이 단계가 있으면 돈다. 본문은 [02-migration.md](02-migration.md)의 레시피 단계(`Orchestrator._step_rewrite`,
OpenRewrite 한 번)와 같다. 줄인 범위(`Orchestrator.reduced_scope`가 True)에서 다른 점만 적는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_rewrite` | `sbmig/loop/orchestrator.py` | 레시피를 한 번 실행하고 `rewrite: <step>`으로 커밋한다. |
| 1.1 | `Orchestrator._write_encodings_reduced` | `sbmig/loop/orchestrator.py` | 재구성이 없으므로 레시피 전에 MS949, EUC-KR 소스가 있는 모듈의 pom에 `project.build.sourceEncoding`을 적는다. |
| 1.2 | `Orchestrator._align_asis_parent_and_retry` | `sbmig/loop/orchestrator.py` | 보통 이관은 as-is 부모 버전이 저장소에 없으면 맞추고 다시 한다. 줄인 범위는 부모를 그대로 두므로 부르지 않는다. |
| 1.3 | `Orchestrator._report_parse_problems` | `sbmig/loop/orchestrator.py` | OpenRewrite가 읽지 못한 파일을 알린다. 줄인 범위는 그 파일이 결과에 그대로 남으므로 인수인계 줄도 남긴다. |
| 1.4 | `Orchestrator._restore_scopes_reduced` | `sbmig/loop/orchestrator.py` | 레시피가 `compile`로 바꾼 as-is `provided` 범위를 되돌리고 커밋한다. |
| 1.5 | `Orchestrator._check_parent_in_rewrite` | `sbmig/loop/orchestrator.py` | 부모 pom을 찾지 못해 실패했는지 본다. 줄인 범위는 어떤 부모든 찾지 못하면 중단한다. |
| 1.5.1 | `Orchestrator._reduced_parent_abort` | `sbmig/loop/orchestrator.py` | LLM 없이 실행을 중단한다. 사유는 `reduced_parent_reason`이 만든다. |
| 1.5.2 | `reduced_parent_reason` | `sbmig/analyze/framework.py` | 부모 pom을 받지 못해 멈출 때의 영어 사유를 만든다. |

성공한 레시피 id는 `_recipes_applied`에 쌓인다. 레시피가 돌지 못하면 `_recipes_missing`에 이유가 남고, 업그레이드 단계가 그것을
본다(8.3절).

### 8.2 `transform.jsp_jakarta`

**언제 도는지.** 계획에 이 단계가 있을 때. 단계의 종류는 `StepKind.RESTRUCTURE`지만 `Orchestrator._step_restructure`가 모드
`jsp_jakarta`를 보고 바로 넘긴다. 재구성은 하지 않는다. OpenRewrite는 JSP를 읽지 않으므로 JSP와 태그 파일의 javax EE 이름만
제자리에서 jakarta로 바꾼다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_restructure` | `sbmig/loop/orchestrator.py` | 단계 모드가 `jsp_jakarta`면 `_step_jsp_jakarta`, `framework_upgrade`면 `_step_framework_upgrade`로 넘긴다. |
| 2 | `Orchestrator._step_jsp_jakarta` | `sbmig/loop/orchestrator.py` | dry run이거나 `layout.jsp_jakarta_rename: false`면 노트만 남긴다. 바꾼 것이 있으면 `transform: JSP javax → jakarta`로 커밋한다. |
| 2.1 | `rename_jsp_files` | `sbmig/restructure/jsp_jakarta.py` | 트리의 JSP와 태그 파일을 읽어 javax EE 이름을 바꾼다. 바꾸지 못한 파일은 `failed`로 돌려준다. |
| 2.2 | `Orchestrator._jsp_jakarta_note` | `sbmig/loop/orchestrator.py` | 바꾼 파일과 참조 수를 단계 노트에 남긴다. 보고서가 이 노트를 읽는다. |

**멈추거나 실패하는 경우.** 이 단계는 실패해도 노트만 남기고 True를 돌려준다. 남은 문제는 검증 빌드가 보여 준다.

### 8.3 `transform.framework_upgrade` (upgrade)

**언제 도는지.** 업그레이드 예정 실행의 계획에만 있고 레시피 다음에 돈다. 레시피는 올라온 그대로의 트리에서 javax를 jakarta로
옮기고, 이 단계가 그 트리 위에 프레임워크를 올린다. 이 단계는 이렇게 건너뛴다.

- 접수에서 예정이 없었으면 노트만 남긴다.
- dry run이면 저널 `framework_upgrade_skipped` {`reason: dry_run`}만 남긴다.
- 레시피가 돌지 못했으면(`_recipes_missing`) 올리지 않는다. jakarta가 아닌 소스 위에 프레임워크의 jakarta 라인을 올리면
  `reduced`보다 나쁘기 때문이다. 이유 코드 `recipes did not run`.
- 파이프라인이 바꿀 것이 없다고 하면(`upgraded=False`) 이유 코드 `nothing to change`.

건너뛰면 `Orchestrator._upgrade_skipped`가 `Orchestrator._upgrade_back_to_reduced`로 프로필을 `reduced` 방식으로 되돌린다.
`way`를 비우고 수정 루프는 `framework.fix_loop`를 따르며, 계획의 범위 노트와 인수인계의 프레임워크 줄을 실제로 한 일로 바꾼다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_framework_upgrade` | `sbmig/loop/orchestrator.py` | 단계 전체다. 실패하면 레시피가 남긴 상태로 되돌리고 `_RunAborted`로 실행을 끝낸다. |
| 1.1 | `Orchestrator._asis_poms` | `sbmig/loop/orchestrator.py` | 지금 트리의 pom마다 as-is 스냅샷 커밋의 바이트를 읽는다. 프로젝트가 고정한 버전과 레시피가 쓴 버전을 구별하는 데 쓴다. |
| 1.2 | `generated_root_option` | `sbmig/loop/upgrade.py` | 결과 전에 지울 임시 루트 pom이 있으면 그 경로를 옵션으로 넘긴다. 업그레이드는 그 pom을 고치지도 보고하지도 않는다. |
| 1.2.1 | `Orchestrator.generated_root_will_go` | `sbmig/loop/orchestrator.py` | 접수가 만든 루트 pom이 최상위 pom 하나를 나열하고(프로필 안에서만 나열된 모듈은 세지 않는다), 범위가 `jdk-jakarta`이며 `convert`가 아니면 True다. |
| 1.3 | `upgrade_project` | `sbmig/fwupgrade/pipeline.py` | 트리 전체의 편집 목록을 만든다. 파일에는 쓰지 않는다. 아래 9절이 안을 설명한다. |
| 1.4 | `check_result` | `sbmig/fwupgrade/pipeline.py` | 쓰기 전에 부품 사이의 약속(벽)을 확인한다. 문제가 하나라도 있으면 실패다. |
| 1.5 | `Orchestrator._upgrade_apply_and_commit` | `sbmig/loop/orchestrator.py` | 편집을 쓰고 업그레이드 커밋을 만든다. 쓰기 전에 바뀔 파일을 모두 실행 폴더에 복사해 둔다. |
| 1.5.1 | `EditApplier.check` | `sbmig/loop/upgrade.py` | 쓰기 전에 모든 편집을 검사한다. 모르는 편집 종류, 절대 경로나 `..`나 `.git` / `.sbmig`로 시작하는 경로, 링크를 지나는 경로, 한 경로의 두 편집, 없는 파일의 이동이나 지우기, 이미 있는 파일 위로의 이동이면 아무것도 쓰지 않고 `ApplyRefused`를 던진다. 바뀔 파일과 새로 생길 파일 목록을 정한다. |
| 1.5.2 | `hidden_existing` | `sbmig/loop/upgrade.py` | 바꿀 기존 파일이 단계 전 커밋에 없고 무시 규칙에 가려져 있으면 찾는다. 나중에 되돌릴 수 없으므로 쓰기 전에 멈춘다. |
| 1.5.3 | `sigterm_as_interrupt.__enter__` | `sbmig/loop/upgrade.py` | 첫 복사부터 커밋이나 되돌리기를 마칠 때까지 메인 스레드의 SIGTERM을 `KeyboardInterrupt`로 바꾼다. 두 번째 SIGTERM은 무시해 되돌리기를 깨지 않는다. 메인 스레드가 아니면 아무것도 하지 않는다. |
| 1.5.4 | `EditApplier.apply` | `sbmig/loop/upgrade.py` | `upgrade/asis/`가 이미 있으면 아무것도 쓰지 않고 거절한다. 바뀔 파일을 그곳에 복사하고 `upgrade/apply.json`(`state: applying`)을 쓴 뒤 편집을 쓴다. 안에서 예외가 나면 스스로 되돌리고 `ApplyFailed`를 던진다. `KeyboardInterrupt` 같은 중단은 되돌린 뒤 그대로 다시 던진다. |
| 1.5.5 | `Orchestrator._upgrade_add_created` | `sbmig/loop/orchestrator.py` | 업그레이드가 새로 만든 파일을 무시 규칙과 상관없이 index에 넣는다. |
| 1.5.6 | `EditApplier.rollback` | `sbmig/loop/upgrade.py` | `apply`가 아직 되돌리지 않았는데 커밋이 실패하면 부른다. 복사본을 바이트와 권한까지 되돌리고 편집이 만든 파일과 빈 폴더를 지운다. 다 되돌리지 못하면 표시 파일을 `state: incomplete`로 남긴다. |
| 1.5.7 | `Orchestrator._upgrade_git_back` | `sbmig/loop/orchestrator.py` | 실패한 업그레이드의 커밋과 index를 단계 전 커밋으로 되돌린다. 레시피의 커밋은 남는다. |
| 1.5.8 | `EditApplier.finish` | `sbmig/loop/upgrade.py` | 커밋 뒤 복사본과 표시 파일을 지운다. |
| 1.6 | `Orchestrator._upgrade_done` | `sbmig/loop/orchestrator.py` | 결과를 기록한다. 코드 변경 화면의 기준 커밋은 바꾸지 않는다(제자리 편집이라 레시피와 함께 보인다). |
| 1.6.1 | `upgrade_info` | `sbmig/loop/upgrade.py` | `report.upgrade`(`UpgradeInfo`)를 만든다. 확인 항목은 업그레이드 규칙 파일의 `report.max_items`(기본 200)개까지다. |
| 1.6.2 | `generated_app_classes` | `sbmig/loop/upgrade.py` | 업그레이드의 쓰기 편집 가운데 바이트에 `@ImportResource`가 있는 `.java` 파일을 XML 빈 옮기기 단계의 후보로 넘긴다. Boot 방식 모듈의 원래 클래스는 업그레이드가 쓰지 않으므로 들어가지 않는다. |
| 1.6.3 | `item_dicts` | `sbmig/loop/upgrade.py` | `upgrade/items.json`에 쓸 확인 항목 전체를 만든다. |
| 1.7 | `Orchestrator._upgrade_refresh` | `sbmig/loop/orchestrator.py` | 수정 루프에 업그레이드 기록을 주고, 버전 결정기를 업그레이드한 트리의 effective pom으로 다시 만든다. |
| 1.7.1 | `Orchestrator._effective_pom_after` | `sbmig/loop/orchestrator.py` | 업그레이드한 트리의 effective pom을 `logs/effective-depmgmt-after-restructure.json`으로 캡처한다(저널 `effective_depmgmt_after`). 캡처하지 못하면 None이고 as-is 빌드의 값만 쓴다. |

**읽는 것 / 쓰는 것.** 실행 폴더 `upgrade/asis/`(쓰는 동안), `upgrade/apply.json`, `upgrade/summary.json`, `upgrade/items.json`,
`logs/effective-depmgmt-after-restructure.json`. 커밋 `upgrade: framework on Spring Boot`. 저널 `framework_upgraded`
{`from_version`, `to_version`, `boot_version`, `modules`, `counts`, `items_total`, `kept_xml`, `removed`, `xml_files`, `moved`,
`commit`}, `framework_upgrade_facts`, `framework_upgrade_skipped`, `framework_way` {`way: reduced`}, `framework_upgrade_failed`.
플래그 `framework-upgraded`(주의 코드가 아니다), `aborted:upgrade-failed`.

**멈추거나 실패하는 경우.** 파이프라인 예외, 벽의 문제, 쓰기 전 거절, 쓰기나 커밋 실패는 모두 `Orchestrator._upgrade_failed`로
`aborted:upgrade-failed`다. 사유는 `framework upgrade failed: `로 시작하고 문제와 트리 상태를 말한다. 트리 상태는 `failed_tail`이 만든다. 레시피가
남긴 트리로 되돌렸는지(`kept`, `restored`) 아니면 다 되돌리지 못했는지(`lost`: 복사본 폴더와 남은 경로)를 말한다. 그 뒤
`_RunAborted`로 실행이 끝나고(종료 코드 3) `_finalize`가 보고서를 남긴다. `KeyboardInterrupt`도 되돌린 뒤 다시 던진다.

## 9. 업그레이드 파이프라인 안: `upgrade_project`

**언제 도는지.** 8.3절의 1.3에서 한 번 돈다. 각 부품은 앞 부품이 남긴 상태(`_State`)를 읽으므로 한 경로에는 편집이 하나다. 모든
프로젝트 파일은 `modules.safe_file`(링크 거절, 일반 파일만)과 `contextxml.read_xml_bytes`(크기 상한)로 읽는다. 읽기를 거절한 파일은
확인 항목 `UNREADABLE`이 되고 건드리지 않는다. 확인 항목의 글에는 이름과 개수만 있고 값은 없다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `upgradable_summary` | `sbmig/fwupgrade/pipeline.py` | 다시 판단한다. 프레임워크가 아니거나 올릴 것이 없으면 `upgraded=False`와 이유를 돌려준다. |
| 2 | `core_published` | `sbmig/fwupgrade/pomplan.py` | core 아티팩트에 대상 버전 릴리스가 없으면 아무것도 바꾸지 않고 `REMOVED_MODULE` 항목만 남긴다. |
| 3 | `read_tree` | `sbmig/fwupgrade/modules.py` | 루트 pom에서 `<modules>`를 따라 pom을 모두 읽는다. 임시 루트 pom이면 그것이 처음 나열한 pom(최상위 pom)이 루트 자리에 선다. |
| 4 | `_survey_xml` | `sbmig/fwupgrade/pipeline.py` | 계획 전에 트리의 모든 `.xml`을 한 번 읽어 이름 바꾸기 범위와 프로젝트 클래스를 정한다. |
| 5 | `_web_module` | `sbmig/fwupgrade/pipeline.py` | `web.xml`이 있는 모듈마다 웹 모듈을 Boot 애플리케이션으로 바꾼다. 읽지 못한 `web.xml`은 오류다(반쪽 웹 모듈은 원본보다 나쁘다). |
| 5.1 | `parse_web_xml` | `sbmig/analyze/webxml.py` | `web.xml`의 서블릿, 필터, 리스너, context-param을 읽는다. |
| 5.2 | `read_dispatcher` | `sbmig/fwupgrade/dispatcher.py` | DispatcherServlet의 컨텍스트 파일을 읽어 모양(mvc, json, other)과 Boot 설정 키를 알아낸다. |
| 5.3 | `_context_files` | `sbmig/fwupgrade/pipeline.py` | 루트 컨텍스트 파일(`applicationContext.xml`, `contextConfigLocation`)과 그 import를 모듈 안에서만 찾는다. 못 찾은 위치는 확인 항목이고 짐작하지 않는다. |
| 5.4 | `plan_context` | `sbmig/fwupgrade/contextxml.py` | Boot가 대신 등록하는 빈, 표준 위치만 읽는 플레이스홀더 설정, 옮길 수 있는 데이터소스를 지운다. 남는 파일에는 [FW-UPGRADE.md 7절](../FW-UPGRADE.md#7-fixes-in-kept-xml-and-in-logging-configuration)의 고침을 한다. 근거가 모자라면 지우지 않고 항목으로 남긴다. |
| 5.4.1 | `decide` | `sbmig/fwupgrade/datasource.py` | 데이터소스 후보를 보고 `application.properties`로 옮길지 정한다. 이름이 `dataSource` 참조 밖에서 쓰이면 옮기지 않는다. |
| 5.5 | `_rewrite_imports` | `sbmig/fwupgrade/pipeline.py` | 웹 루트 아래 컨텍스트 파일을 리소스 폴더로 옮기고, 옮긴 뒤에도 같은 파일을 가리키도록 `<import>`를 `classpath:`로 고친다. |
| 5.6 | `plan_web` | `sbmig/fwupgrade/webplan.py` | `web.xml` 하나와 dispatcher 파일로 웹 모듈의 편집 계획을 만든다. 등록 클래스, 속성, 옮길 dispatcher 파일, 환영 파일이다. |
| 5.7 | `application_source` | `sbmig/fwupgrade/skeleton.py` | `@SpringBootApplication` 클래스 소스를 만든다. 다른 파일이 import하지 않는 루트 컨텍스트 파일만 `@ImportResource`로 부른다(두 번 부르면 빈이 두 번 등록된다). |
| 5.8 | `registrations_source` | `sbmig/fwupgrade/skeleton.py` | `web.xml` 선언을 옮긴 등록 클래스 소스를 만든다. |
| 5.9 | `survey` | `sbmig/fwupgrade/transactions.py` | 남는 컨텍스트 파일에서 트랜잭션 관리자와 선언을 찾는다. |
| 5.10 | `decide` | `sbmig/fwupgrade/transactions.py` | 관리자가 여럿이면 XML의 트랜잭션 선언을 그대로 두고 `spring.autoconfigure.exclude`만 정한다. XML 편집, `primary`, 생성 클래스는 없다. |
| 5.11 | `_merge_props` | `sbmig/fwupgrade/pipeline.py` | 부품들의 속성을 합쳐 `application.properties`에 덧붙인다. 같은 키를 다른 값으로 두 번 주면 처음 것을 쓰고 `WEB_FOLLOWUP` 항목을 남긴다. |
| 6 | `_boot_style_module` | `sbmig/fwupgrade/pipeline.py` | 이미 Boot 방식인 모듈은 설정 파일을 고치지 않고 열릴 수 있는 주소를 항목으로 알린다. |
| 7 | `_other_module` | `sbmig/fwupgrade/pipeline.py` | 웹 모듈이 아닌 모듈의 리소스 폴더 Spring XML에 [FW-UPGRADE.md 7절](../FW-UPGRADE.md#7-fixes-in-kept-xml-and-in-logging-configuration)의 고침을 한다. |
| 7.1 | `fix_spring_xml_report` | `sbmig/fwupgrade/xmlfix.py` | Spring XML 하나에 고침을 하고 알릴 것을 이유 코드별 빈 이름으로 돌려준다. |
| 8 | `_tree_fixes` | `sbmig/fwupgrade/pipeline.py` | 트리 전체의 logback 고침, 프레임워크 서비스와 쿼리 파일의 XML 네임스페이스(`upgrade.xmlns_base`), `MONGO_OPTIONAL` 항목을 처리한다. |
| 8.1 | `fix_logback` | `sbmig/fwupgrade/xmlfix.py` | logback `<logger>`의 `<level value="x"/>`를 속성으로 바꾼다. |
| 8.2 | `add_namespace` | `sbmig/fwupgrade/xmlns.py` | 기본 네임스페이스가 없는 프레임워크 파일의 루트 요소에 `xmlns="<base>/service"` 또는 `/query`를 넣는다. 값이 비면 항목으로 남긴다. |
| 9 | `plan_poms` | `sbmig/fwupgrade/pomplan.py` | 바뀌는 pom의 새 바이트를 만든다. 프레임워크 계열 버전 올리기(낮추지 않는다), 체인 맨 위 pom의 starter parent 또는 Boot BOM과 Java 버전, Boot가 관리하는 아티팩트, 남는 XML이 쓰는 라이브러리, `failOnMissingWebXml`이다. 밖의 부모는 그대로 두고 `PARENT_KEPT` 항목을 남긴다. 대상 버전에 릴리스가 없는 계열 아티팩트는 버전을 두고 `REMOVED_MODULE` 항목을, 웹 모듈도 Boot 방식 모듈도 아닌 모듈은 `NOT_WEB` 항목을 남긴다. `<classifier>`가 있는 계열 의존성은 대상 버전에 그 jar가 없고 classifier 없는 jar만 있을 때 `<classifier>`를 지우고 `CLASSIFIER_REMOVED` 항목을, 저장소에서 확인하지 못했으면 그대로 두고 `CLASSIFIER_KEPT` 항목을 남긴다. `upgrade.drop_classifiers`에 적은 구분자는 저장소에 묻지 않고 지운다. `upgrade.group_id`가 있으면 다른 groupId로 선언한 계열 선언의 `<groupId>`를 그 값으로 바꾸고 `GROUP_CHANGED` 항목을 남긴다. |
| 10 | `_safeguards` | `sbmig/fwupgrade/pipeline.py` | 등록 클래스가 `web.xml` 필터나 `*.jsp` 서블릿을 등록하는 웹 모듈에 보통 이관과 같은 내장 Tomcat 보완 클래스를 만든다. pom 계획 뒤에 정한다. |
| 10.1 | `server_block` | `sbmig/restructure/tomcat_safeguards.py` | Boot 4가 아니거나 내장 서버가 Tomcat이 아니면(선언한 Jetty나 Undertow) 만들지 않을 이유를 돌려준다. |
| 10.2 | `keep_open_needed` | `sbmig/restructure/tomcat_safeguards.py` | forward 뒤 응답을 열어 두는 클래스가 필요한지 정한다. 만들면 웹 루트에 `context.xml`도 쓴다. |
| 10.3 | `jsp_patterns` | `sbmig/restructure/tomcat_safeguards.py` | 프로젝트 서블릿이 받던 `*.jsp` 패턴을 모아 JSP 매핑 클래스를 만들게 한다. |
| 10.4 | `_safeguard_row` | `sbmig/fwupgrade/pipeline.py` | 만든 보완 파일의 기록을 남긴다. 종류, 경로, 빈, 모듈, 쓴 바이트의 SHA-256이다. 마무리 확인(13.2절의 2.2)이 읽는다. |
| 11 | `_loadable_xml` | `sbmig/fwupgrade/pipeline.py` | 업그레이드한 애플리케이션이 불러올 수 있는 Spring XML 목록을 만든다. 보고서의 `xml_files`다. |
| 12 | `_raised_modules` | `sbmig/fwupgrade/pipeline.py` | 계획한 pom으로 버전을 다시 계산해 프레임워크가 올라가는 모듈을 정한다. 모듈 행의 `changed`에 쓴다. |

8.3절의 `check_result`가 이 결과의 벽이다. 경로 하나에 편집 하나, 모든 경로가 트리 안 일반 파일 자리, 다른 편집이 지우는 파일을
쓰는 편집 없음, 애플리케이션 클래스가 가져오는 `classpath:` 위치가 편집 뒤에 그 모듈의 리소스 폴더(`app_resource_roots`, 결과 기록에서
읽는다)에 있음, 확인 항목 코드는 아는 코드여야 한다. 형식이 틀린 항목은 멈추지 않고 고친다. 폴더 이름 규칙으로 판단하지 않고 각
부품이 기록한 사실을 묻는다.

## 10. 검증 빌드와 수정 루프에서 다른 점

**언제 도는지.** `verify.build` 단계는 [02-migration.md](02-migration.md)의 `Orchestrator._step_verify`와 같다. 빌드가 실패했을 때
`Orchestrator._verify_fix_loop`가 수정 루프를 시작할지 정하는 곳이 다르다.

- `Orchestrator.no_fix_loop`가 True면 수정 루프를 하지 않는다. 범위가 `jdk-jakarta`이고 프로필의 `fix_loop`가 False일 때다.
  `reduced` 방식은 `framework.fix_loop`(기본 false), 업그레이드한 실행은 `upgrade.fix_loop`(기본 true)다.
- 수정 루프를 하는 프레임워크 실행과 전환한 실행에는 수정 루프 안에 그물이 있다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._verify_fix_loop` | `sbmig/loop/orchestrator.py` | 실패한 최종 빌드 뒤 수정 루프를 시작할지 정한다. `no_fix_loop`면 남은 오류에 메모를 붙이고 False를 돌려준다. |
| 1.1 | `Orchestrator._fix_loop_key` | `sbmig/loop/orchestrator.py` | 수정 루프를 정한 설정 이름(`framework.fix_loop` 또는 `upgrade.fix_loop`)을 돌려준다. |
| 1.2 | `fix_loop_key` | `sbmig/analyze/framework.py` | 프로필의 `way`로 그 이름을 정한다. 보고서와 화면도 이 함수만 쓴다. |
| 1.3 | `no_fix_loop_note` | `sbmig/analyze/framework.py` | 수정 루프 없이 남긴 오류 항목에 붙일 메모를 만든다. |
| 1.4 | `RunErrors.note_open` | `sbmig/loop/entries.py` | 열린 오류 항목마다 그 메모를 붙인다. |
| 2 | `BuildFixLoop._scope_facts` | `sbmig/loop/fixloop.py` | 수정 프롬프트의 "Scope of this run" 줄을 만든다. 프레임워크 근거마다 "버전을 바꾸지 말고 지우거나 바꾸지 말라"는 줄이다. 전체 범위면 `_conversion_facts`를 쓴다. |
| 2.1 | `BuildFixLoop._conversion_facts` | `sbmig/loop/fixloop.py` | 전환한 실행에서 옮긴 클래스의 공개 시그니처와 옮긴 빈 설정 파일을 지키라는 줄을 만든다. |
| 3 | `BuildFixLoop._framework_rejected` | `sbmig/loop/fixloop.py` | 시도를 커밋하기 전에 `_framework_guard`로 검사하고, 걸리면 그 시도를 받지 않는다. |
| 3.1 | `BuildFixLoop._framework_guard` | `sbmig/loop/fixloop.py` | 줄인 범위에서 시도가 프레임워크 아티팩트 선언이나 `<parent>`를 바꿨는지 본다. 업그레이드한 실행은 업그레이드가 만든 것도 지킨다. |
| 3.2 | `BuildFixLoop._conversion_guard_unsafe` | `sbmig/loop/fixloop.py` | 전환한 실행에서 시도가 프레임워크 아티팩트를 선언했거나 옮긴 클래스와 빈 설정 파일을 지웠는지 본다. |
| 4 | `BuildFixLoop._framework_javax_block` | `sbmig/loop/fixloop.py` | 줄인 범위에서 javax 오류의 라이브러리가 프레임워크 아티팩트 자신이면 LLM 없이 `external_javax_api`로 막는다. |

**읽는 것 / 쓰는 것.** 저널 `verify_loop_skipped` {`reason`: `<설정 이름>: false`, `errors`, `entries`}. 단계 노트
`failed; no fix loop (framework project, …)`. KB의 사례는 범위별로 나뉜다(`sbmig/kb/store.py`의 `run_scope`:
`jdk-jakarta`, `fw-upgrade`, `full`). 마무리에서 `Orchestrator._no_fix_loop_followup`이 수정 루프 없이 빌드가 실패한 실행의
인수인계 첫 줄을 넣는다(`no_fix_loop_followup`).

**멈추거나 실패하는 경우.** 수정 루프를 하지 않아도 실행은 멈추지 않는다. 변환한 트리를 그대로 넘긴다. 결과를 어떻게 읽는지는
13절에 있다.

## 11. 마무리 1: 프레임워크 클래스 옮겨 쓰기 (convert)

**언제 도는지.** `Orchestrator.step_finish`의 첫 일이다. 마무리, 버전 정리, 산출물 비교가 최종 소스를 보도록 먼저 한다.
`Orchestrator._port_not_for`가 이유를 정한다. `off`(`convert.port` 또는 `convert.carry_own`이 꺼짐), `flow`, `dry-run`,
`not-converted`, `nothing-left`(프레임워크를 써서 남은 클래스가 없음)는 기록 없이 끝난다. `stopped`, `build-not-passed`,
`no-view`(as-is 사본이나 `convert/carry.json`이 없음), `no-llm`, `time-budget`은 `port_status = skipped`로 기록한다.

하는 일은 이렇다. 전환의 옮기기가 "프레임워크를 써서" 남긴 클래스를 LLM에 클래스 하나씩 다시 써 달라고 한다. 한 클래스에 많아야 두
번 묻는다. 받아들인 답을 as-is 사본(`convert/asis/`, 뷰)에 넣고 옮기기를 다시 계산해 결과 트리에 반영한다. 계획한 최종 빌드가 모두
통과할 때만 남긴다. 빌드는 많아야 세 번이다. 애플리케이션을 띄워 보지는 않는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._convert_port` | `sbmig/loop/orchestrator.py` | 단계 전체다. 예외를 던지지 않고 끝날 때 as-is 사본을 지운다(`_remove_port_view`). |
| 1.1 | `run_port` | `sbmig/loop/port_step.py` | 옮겨 쓰기 한 번을 실행한다. 무엇이 실패하든 되돌림 경로로 끝낸다. |
| 1.1.1 | `_Step.run` | `sbmig/loop/port_step.py` | 트리가 깨끗한지 보고 LLM 클라이언트(`Orchestrator._port_llm`, 호출마다 실행 예산 1회)를 만든 뒤 순서대로 한다. |
| 1.1.2 | `recarry` | `sbmig/fwconvert/pipeline.py` | 뷰에서 전환의 옮기기를 다시 계산한다. 결과 폴더는 만들지 않는다. |
| 1.1.3 | `_Step._first_matches` | `sbmig/loop/port_step.py` | 다시 계산한 옮기기가 `convert/carry.json`과 같고 옮긴 파일이 결과에 있는지 본다. 다르면 `view-differs` 또는 `layout-changed`로 멈춘다. |
| 1.1.4 | `candidates` | `sbmig/fwconvert/port.py` | 프레임워크를 써서 빠진 클래스를 참조되는 것이 먼저 오도록 줄 세운다. |
| 1.1.5 | `_Step._ask_all` | `sbmig/loop/port_step.py` | 후보마다 차례로 묻는다. `convert.port_max_classes`를 넘거나, `convert.port_max_source_kb`보다 크거나, 읽지 못하거나, 멈춤 요청이나 시간 예산이나 LLM 예산이 다했거나, 이미 실패한 후보를 참조하면 묻지 않고 이유(`not-asked-*`, `needs-left-class`)를 남긴다. 뒤 차례의 후보는 빠진 클래스로 보지 않는다. |
| 1.1.6 | `_Step._request` | `sbmig/loop/port_step.py` | LLM 질문을 만든다. as-is 원문, 프레임워크 타입, 빈 정의, 규칙의 `annotation_mapping`, 관련 소스(이번에 받아들인 참조 클래스, 그다음 옮긴 클래스 가운데 이 클래스가 쓰는 것, 8개와 48,000자까지), 목표 Java와 Boot 버전, 보고서 언어다. `port` 모드에서만 공개 시그니처와 멤버 바이트코드를 붙인다. |
| 1.1.6.1 | `_Step._framework_jars` | `sbmig/loop/port_step.py` | 다시 계산한 첫 옮기기가 읽은 jar 가운데 파일로 있는 것(`convert/fwjars/`에 받아 둔 jar와 분류자 jar 포함, `port.framework_jars`)을 실행마다 한 번 찾고, jar 수와 `javap`가 있는지를 로그에 남긴다. |
| 1.1.6.2 | `resolve_types` | `sbmig/port/members.py` | import에 쓰인 이름을 jar에 실제로 있는 클래스 이름으로 바꾼다. |
| 1.1.6.3 | `public_signatures` | `sbmig/port/signatures.py` | `javap -public -constants`로 프레임워크 타입의 공개 멤버와 상수 값을 읽는다. |
| 1.1.6.4 | `used_members` | `sbmig/port/members.py` | `convert.port_bodies`가 켜져 있으면 클래스가 쓰는 프레임워크 멤버의 본문을 `javap -c` 바이트코드로 보여 준다. 크기 상한은 `convert.port_bodies_max_kb`다. 보여 주지 못한 멤버는 이름이 기록된다. |
| 1.1.7 | `_Step._take` | `sbmig/loop/port_step.py` | 한 클래스를 많아야 두 번 묻고 답을 검사한다. 두 번째 질문에는 앞 답과 문제 문장을 보낸다. |
| 1.1.7.1 | `ask` | `sbmig/port/ask.py` | LLM에 한 번 묻는다. 클래스 소스에 가린 비밀 값이 있으면 보내지 않는다(`not-asked-masked`). 예외를 던지지 않는다. |
| 1.1.7.2 | `build_messages` | `sbmig/port/ask.py` | 시스템 프롬프트(`prompts/port_system_v1.md`)와 사용자 메시지를 만든다. 소스는 `mask_file_text`, 문제와 시그니처는 `mask_text`로 가린다. |
| 1.1.7.3 | `parse_answer` | `sbmig/port/ask.py` | 답을 믿을 수 없는 글로 보고 `<file path="…">` 형식의 파일만 꺼낸다. 입력 길이에 비례하는 일만 한다. |
| 1.1.7.4 | `View.put` | `sbmig/fwconvert/port.py` | 답의 클래스 파일을 뷰의 as-is 자리에 쓰고 새 도우미 타입 파일을 같은 소스 폴더에 만든다. 모두 쓰거나 하나도 쓰지 않는다. |
| 1.1.7.5 | `still_uses` | `sbmig/fwconvert/port.py` | 넣은 클래스가 아직 프레임워크 타입이나 빠진 클래스를 참조하는지 본다. 그렇다면 그 답을 받지 않는다. |
| 1.1.7.6 | `bean_mismatch` | `sbmig/fwconvert/port.py` | 빈 정의가 요구하는 setter와 생성자를 새 클래스가 선언하는지 본다. 안 하면 받지 않는다. |
| 1.1.8 | `_Step._rounds` | `sbmig/loop/port_step.py` | 다시 계산하고 반영하고 커밋(`port: classes rewritten from the framework`)하고 빌드하는 차례를 돈다. 겹친 경로가 있으면 되돌리고 그 클래스를 빼고 다시 돈다. 반영할 것이 없으면 `nothing`이다. |
| 1.1.8.1 | `_Step._recompute` | `sbmig/loop/port_step.py` | 받아들인 클래스를 넣은 뷰로 옮기기를 다시 계산한다. 다시 빠진 클래스는 뷰에서 빼고 이유를 남긴다. |
| 1.1.8.2 | `plan` | `sbmig/fwconvert/port.py` | 첫 옮기기와 다시 계산한 옮기기의 차이를 결과 트리에 반영할 계획으로 만든다. 되살릴 빈 정의도 들어 있다. |
| 1.1.8.3 | `apply` | `sbmig/fwconvert/port.py` | 계획을 결과 트리에 쓴다. 이미 있는 경로의 클래스는 `collision`으로 건너뛴다. |
| 1.1.8.4 | `Orchestrator._port_build` | `sbmig/loop/orchestrator.py` | 계획한 최종 빌드를 검증 단계와 같은 명령으로 다시 한다. 결과는 오류 목록, 수정 루프, KB에 넣지 않는다. |
| 1.1.8.5 | `blame` | `sbmig/fwconvert/port.py` | 빌드 오류가 난 파일로 책임 있는 클래스를 찾는다. 설명되지 않는 오류(플러그인, 의존성)면 `build-unclear`로 되돌린다. |
| 1.1.8.6 | `_Step._reask` | `sbmig/loop/port_step.py` | 책임 있는 클래스를 컴파일 오류와 함께 다시 묻는다. 후보가 아니던 클래스는 `adapt` 모드로 묻는다. |
| 1.1.8.7 | `_Step._settle` | `sbmig/loop/port_step.py` | 트리를 단계 시작 커밋(`head0`)으로 되돌리고 깨끗한지 확인한다. 단계가 만든 무시된 파일도 지운다. |
| 1.1.8.8 | `_Step._applied` | `sbmig/loop/port_step.py` | 빌드가 통과하면 클래스마다 기록 행(가정, 등록 메모, 보여 주지 못한 멤버)을 만든다. |
| 1.1.8.8.1 | `final_result` | `sbmig/fwconvert/port.py` | `_Step._applied` 안에서 불린다. 반영한 뒤의 결과 트리를 설명하는 전환 결과를 만든다. 옮긴 것과 옮기지 않은 것의 기록이 이것으로 바뀐다. |
| 1.1.9 | `_Step.rollback` | `sbmig/loop/port_step.py` | 실패하면 모두 되돌린다. 빌드를 한 적이 있으면 넘겨줄 트리의 산출물을 맞추려고 한 번 더 빌드한다. 되돌리지 못하면 `unconfirmed`다. |
| 1.2 | `Orchestrator._port_record` | `sbmig/loop/orchestrator.py` | 결과를 남긴다. 반영한 경우의 기본 사실(상태, 커밋, 플래그, 줄)을 먼저 하나씩 따로 남긴다. |
| 1.2.1 | `Orchestrator._port_verdict` | `sbmig/loop/orchestrator.py` | 되돌리지 못했으면(`unconfirmed`) 다른 기록보다 먼저 플래그 `convert-port-unconfirmed`와 맨 앞 인수인계 줄을 남긴다. 그 실행은 성공이 아니다. |
| 1.2.2 | `Orchestrator._port_applied_facts` | `sbmig/loop/orchestrator.py` | 반영했으면 통과한 빌드 결과를 실행의 최종 빌드로 바꾸고 `port_status = applied`, 커밋, 플래그 `own-code-ported`, 인수인계 줄을 하나씩 따로 남긴다. |
| 1.2.3 | `Orchestrator._port_record_rest` | `sbmig/loop/orchestrator.py` | 나머지 기록을 부분마다 따로 남긴다. 하나가 실패해도 다른 부분은 남고, 다 남기지 못하면 커밋을 이름으로 말하는 줄이 더해진다. |
| 1.2.3.1 | `apply_carry` | `sbmig/loop/convert.py` | 반영했으면 `final_result`로 옮긴 것과 옮기지 않은 것을 다시 채운다. |
| 1.2.3.2 | `apply_port` | `sbmig/loop/convert.py` | `ConversionInfo`의 `port*`, `ported*` 값을 채운다. LLM 문장은 `port_text`로 가리고 줄바꿈을 없애고 300자로 자른다. |
| 1.2.3.3 | `Orchestrator._port_carry_lines` | `sbmig/loop/orchestrator.py` | 옮긴 것과 옮기지 않은 것의 인수인계 줄을 최종 트리 기준 문장으로 같은 자리에서 바꾼다. |
| 1.2.3.4 | `port_record` | `sbmig/loop/convert.py` | `convert/carry.json`의 `port` 키에 쓸 전체 기록을 만든다. 그 뒤 `carry.json`과 `summary.json`을 다시 쓴다. |

**읽는 것 / 쓰는 것.** 설정 `convert.port`, `convert.port_max_classes`, `convert.port_max_source_kb`, `convert.port_bodies`,
`convert.port_bodies_max_kb`, `build.java_home`(없으면 Maven의 `JAVA_HOME`, `javap`를 찾는다), `llm.*`. 실행 폴더
`convert/asis/`(뷰), `convert/port/`(다시 계산할 때만, 비면 지운다), `convert/carry.json`, `convert/summary.json`,
`convert/fwjars/`. 커밋 `port: classes rewritten from the framework`. 플래그 `own-code-ported`, `convert-port-unconfirmed`. 저널 `convert_port_try` {`name`, `n`, `mode`, `status`, `why`},
`convert_port_build`, `convert_port` {`status`, `reason`, `counts`, `commit`}. LLM의 글은 로그와 저널에 들어가지 않는다.

**멈추거나 실패하는 경우.** 이 단계는 실행의 성공 여부를 바꾸지 않는다. 다만 트리를 되돌리지 못하면(`unconfirmed`)
`Orchestrator.build_succeeded`가 False가 되고 넘긴 트리를 확인한 빌드가 없다는 줄이 맨 앞에 선다. 반영하지 않은 이유 코드는
`port_step.REASONS`(`tree-dirty`, `recarry-failed`, `view-differs`, `build-failed`, `build-unclear`, `apply-failed` 등)다.

## 12. 마무리 2: XML 빈 정의를 Java 설정으로 옮기기

**언제 도는지.** `Orchestrator.step_finish`에서 옮겨 쓰기 바로 다음이다. 이번 실행이 만든 애플리케이션 클래스가 `@ImportResource`로
부르는 Spring XML에만 한다. 처리 방법마다 이렇다.

- `reduced`: 애플리케이션 클래스를 만들지 않으므로 `no-application`으로 기록 없이 끝난다.
- `convert`: 전환이 만든 애플리케이션 클래스(3.4절의 4.3)가 후보다.
- `upgrade`: 업그레이드가 쓴 `@ImportResource` 클래스(8.3절의 1.6.2)가 후보다.
- 보통 이관: 재구성이 만든 Java 파일 가운데 `@ImportResource`가 있는 Application 클래스([02 문서 6절](02-migration.md)의 2.8)가 후보다. 재구성이 지우라고 알린 JNDI 데이터소스 빈은 옮기지 않는다(1.2.2.2).

`Orchestrator._bean_java_not_for`의 이유 가운데 `switch-off`(`beanjava.enabled: false`), `not-a-migration`(remediation, dry run,
`stop_after`, 중단, 멈춤 요청), `no-application`은 저널 `bean_java` {`status: none`} 하나만 남긴다. `build-not-passed`, `no-llm`은
`skipped`로 기록한다. XML 파일마다 LLM에 많아야 두 번 묻고, 다시 한 빌드가 통과한 XML만 Java로 바꾼다. 애플리케이션은 띄워 보지 않는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._bean_java` | `sbmig/loop/orchestrator.py` | 단계 전체다. 예외를 던지지 않는다. |
| 1.1 | `Orchestrator._bean_java_app_classes` | `sbmig/loop/orchestrator.py` | 흐름이 적어 둔 후보 가운데 지금 `@ImportResource`에 문자열이 있는 일반 파일만 고른다. |
| 1.1.1 | `import_literals` | `sbmig/loop/beanjava_step.py` | 자바 소스의 `@ImportResource(...)` 문자열을 쓰인 순서대로 돌려준다. |
| 1.2 | `run_bean_java` | `sbmig/loop/beanjava_step.py` | 옮기기 한 번을 실행한다. 패키지가 없으면 `skipped` / `no-module`이다. 실패는 되돌림 경로로 끝낸다. |
| 1.2.1 | `_Step.run` | `sbmig/loop/beanjava_step.py` | 트리가 깨끗한지 보고 LLM 클라이언트(`Orchestrator._bean_java_llm`)를 만든 뒤 조사, 묻기, 차례를 한다. |
| 1.2.2 | `Orchestrator._bean_java_pinned` | `sbmig/loop/orchestrator.py` | `_Step.run`이 조사 전에 부른다. 흐름이 XML에 남겼다고 알린 빈을 XML 경로마다 모은다(전환이 그대로 둔 데이터소스 포함). 이 빈은 옮기지 않는다. |
| 1.2.2.1 | `bean_java_pinned` | `sbmig/loop/upgrade.py` | 업그레이드가 남긴 빈을 `upgrade/items.json`의 항목(없으면 `report.upgrade.items`)에서 읽는다. |
| 1.2.2.2 | `bean_java_pinned` | `sbmig/loop/layout_facts.py` | 재구성이 담당 팀에 지우라고 알린 JNDI 데이터소스 빈을 읽는다(보통 이관) |
| 1.2.3 | `survey` | `sbmig/beanjava/survey.py` | 애플리케이션 클래스가 가져오는 XML을 모으고 최상위 요소마다 맡길지 정한다. 자기 모듈의 리소스 폴더에 있는 `classpath:` 위치만 따라간다. 네임스페이스 요소, 부모와 자식 정의, 이름이 두 번 정의된 요소, 고정한 빈은 맡기지 않는다. |
| 1.2.4 | `_Step._ask_all` | `sbmig/loop/beanjava_step.py` | 조사가 묻지 않는다고 정하지 않은 XML 파일마다 `_take`를 부른다. |
| 1.2.5 | `_Step._take` | `sbmig/loop/beanjava_step.py` | XML 파일 하나를 많아야 두 번 묻고 답을 검사한다. 멈춤 요청, 시간 예산, LLM 예산이면 묻지 않는다. 두 번째 질문에는 앞 답과 문제 문장을 보낸다. |
| 1.2.5.1 | `signatures_for` | `sbmig/beanjava/survey.py` | `_Step._signatures`가 파일마다 한 번 부른다. 맡기는 요소가 이름을 쓴 프로젝트 클래스의 패키지, import, public 생성자와 setter 시그니처를 만든다. 소스 폴더는 `Orchestrator._bean_java_source_dirs`가 준다. |
| 1.2.5.2 | `ask` | `sbmig/beanjava/ask.py` | LLM에 한 번 묻는다. 물을 수 없는 파일, 가린 글이 없거나 가리지 못한 파일, 프롬프트를 만들지 못한 경우는 보내지 않는다(`not-sent`, 물은 횟수에 넣지 않는다) |
| 1.2.5.2.1 | `build_messages` | `sbmig/beanjava/prompt.py` | XML 파일 하나의 system, user 메시지를 만든다. XML은 조사에서 가린 글을 쓴다. |
| 1.2.5.2.2 | `parse_answer` | `sbmig/beanjava/answer.py` | 답을 형식대로 읽어 `ok` 또는 `invalid`로 돌려준다. 모델이 XML에 남긴 요소는 `<keep-xml>`로 말한다. |
| 1.2.5.3 | `check_answer` | `sbmig/beanjava/checks.py` | `_Step._check`가 부른다. 답을 믿기 전에 검사한다. 빈 이름, 플레이스홀더, 수명 속성, 더한 동작, `\uXXXX` 이스케이프, 다른 답과 겹치는 경로다. |
| 1.2.5.4 | `problems_text` | `sbmig/beanjava/checks.py` | 검사 결과를 다음 질문에 넣을 문장으로 바꾼다. 이름만 쓰고 값은 쓰지 않는다. |
| 1.2.6 | `_Step._rounds` | `sbmig/loop/beanjava_step.py` | 반영하고 커밋(`beanjava: XML bean definitions as Java configuration`)하고 빌드하는 차례를 돈다. 빌드는 많아야 세 번이다. 받아들인 답이 없거나 모든 답이 XML에 남겼으면 `not-applied`다. |
| 1.2.6.1 | `plan_edits` | `sbmig/beanjava/plan.py` | 받아들인 답으로 Java 파일 쓰기, XML 요소 잘라 내기, 빈 XML 지우기, 애플리케이션 클래스의 위치 빼기를 계산한다. 순수 함수다. |
| 1.2.6.2 | `_Step._apply` | `sbmig/loop/beanjava_step.py` | 계획을 결과 트리에 쓴다(임시 파일 뒤 바꿔치기). 지운 `@ImportResource` 위치를 돌려준다. 절대 경로, `..`, `.git` / `.sbmig`, 링크를 지나는 경로는 거절한다. |
| 1.2.6.3 | `Orchestrator._bean_java_build` | `sbmig/loop/orchestrator.py` | 계획한 최종 빌드를 다시 한다. 결과는 오류 목록, 수정 루프, KB에 넣지 않는다. |
| 1.2.6.4 | `blame` | `sbmig/beanjava/plan.py` | 빌드 오류가 가리키는 파일로 탓할 XML을 정한다. 단계가 쓰지 않은 파일이 하나라도 있으면 `unclear`이고 `build-unclear`로 되돌린다. |
| 1.2.6.5 | `_Step._blamed` | `sbmig/loop/beanjava_step.py` | 탓한 XML마다 첫 빌드 뒤라면 한 번 다시 묻고, 아니면 받아들인 답에서 빼고 `build-blamed`로 남긴다. |
| 1.2.6.5.1 | `compile_problems` | `sbmig/beanjava/plan.py` | 탓한 XML이 만든 Java 파일의 컴파일 오류만 `경로:줄: 메시지` 문장으로 만든다. 메시지는 가린다. |
| 1.2.7 | `_Step.rollback` | `sbmig/loop/beanjava_step.py` | 실패하면 모두 되돌린다. 되돌리지 못하면 `unconfirmed`다. |
| 1.3 | `Orchestrator._bean_java_record` | `sbmig/loop/orchestrator.py` | 결과를 `report.bean_java`, `beanjava/record.json`과 `summary.json`, 플래그, 인수인계 줄, 저널 `bean_java`로 부분마다 따로 남긴다. |
| 1.3.1 | `Orchestrator._bean_java_verdict` | `sbmig/loop/orchestrator.py` | 되돌리지 못했으면 다른 기록보다 먼저 플래그 `bean-java-unconfirmed`와 맨 앞 인수인계 줄을 남긴다. |
| 1.3.2 | `Orchestrator._bean_java_flows` | `sbmig/loop/orchestrator.py` | 반영했으면 업그레이드, 전환, 재구성의 기록을 최종 트리에 맞춘다. 흐름마다 따로 고친다. 그 앞에서 통과한 빌드 결과가 최종 빌드가 되고 플래그 `bean-java-applied`가 붙는다. |
| 1.3.2.1 | `after_bean_java` | `sbmig/loop/upgrade.py` | 업그레이드 기록을 최종 트리에 맞춘다. 지운 XML, 지운 불러오는 위치, 옮긴 빈 이름을 반영한다. |
| 1.3.2.2 | `after_bean_java` | `sbmig/loop/convert.py` | 전환 기록의 불러오는 위치 목록(`context_imports`)에서 지운 위치를 뺀다. 옮긴 개수와 `carry.json`은 그대로 둔다. |
| 1.3.2.3 | `after_bean_java` | `sbmig/loop/layout_facts.py` | 재구성 결과와 인수인계 줄을 최종 트리에 맞춘다. |
| 1.3.3 | `Orchestrator._bean_java_accounted_files` | `sbmig/loop/orchestrator.py` | 지운 XML의 원래 파일과 만든 Java 파일을 산출물 비교에 넘긴다. 원래 파일을 정하지 못한 XML은 로그에만 남긴다. |
| 1.3.4 | `applied_line` | `sbmig/loop/beanjava_step.py` | 반영했으면 옮긴 빈 수, 만든 설정 클래스 수와 이름을 담은 인수인계 줄을 만든다. 이 줄은 늘 마지막 줄이다. |

**읽는 것 / 쓰는 것.** 설정 `beanjava.enabled`, `beanjava.max_files`, `beanjava.max_xml_kb`, `llm.*`. 실행 폴더
`beanjava/record.json`, `beanjava/summary.json`, `upgrade/items.json`(읽기). 커밋 `beanjava: XML bean definitions as Java configuration`.
저널 `bean_java_try`, `bean_java_build`, `bean_java` {`status`, `reason`, `counts`, `asks`, `builds`, `commit`}. 플래그
`bean-java-applied`(주의 코드가 아니다), `bean-java-unconfirmed`.

**멈추거나 실패하는 경우.** 성공 여부를 바꾸지 않는다. 되돌리지 못한 경우에만 그 실행은 성공이 아니다. 반영하지 않은 이유 코드는
`beanjava_step.REASONS`(`nothing-to-ask`, `nothing-accepted`, `build-unclear`, `build-failed`, `apply-failed`, `rollback-failed` 등)다.

## 13. 마무리 3: 임시 루트 pom, 마지막 확인, 결과 읽기

### 13.1 접수가 만든 루트 pom 지우기

**언제 도는지.** 루트 pom이 없어 접수가 집계 pom을 만들었고, 그 pom이 최상위 pom 하나를 나열하며(프로필 안에서만 나열된 모듈은 세지 않는다), 프로젝트 구조를 유지하는 실행(범위
`jdk-jakarta`, `convert`가 아님)일 때다. 결과에 sbmig가 만든 루트 pom을 넣지 않기 위해서다. `Orchestrator.step_finish`의 끝에서
한 번(이어지는 취약점 조치보다 먼저), 중단하거나 멈춘 실행은 `Orchestrator._finalize`의 처음에서 한 번 부른다. 이 뒤에는 어떤
단계도 루트에서 Maven을 실행하면 안 된다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 0 | `Orchestrator._end_generated_root` | `sbmig/loop/orchestrator.py` | 실행마다 한 번, 아래 1과 2를 이 순서로 부른다. |
| 1 | `Orchestrator._remove_generated_root` | `sbmig/loop/orchestrator.py` | 조건이 맞으면 루트 `pom.xml`을 지우고 `finalize: generated root pom removed (<module>)`로 커밋한다. 실행마다 한 번이다. |
| 1.1 | `Orchestrator.generated_root_will_go` | `sbmig/loop/orchestrator.py` | 위의 조건을 본다. 업그레이드 파이프라인도 같은 답을 쓴다(8.3절의 1.2). |
| 1.2 | `Orchestrator._root_keep_reason` | `sbmig/loop/orchestrator.py` | 남겨야 할 이유를 찾는다. 루트나 모듈 pom이 없거나, 어떤 pom이 루트 pom을 부모로 쓰거나, `<modules>`가 바뀌었으면 남긴다. |
| 1.3 | `Orchestrator._prefetch_before_removal` | `sbmig/loop/orchestrator.py` | 루트에서 실행해야 하는 Maven 호출의 결과를 지우기 전에 받아 둔다. |
| 2 | `Orchestrator._end_profile_modules` | `sbmig/loop/orchestrator.py` | 접수가 치워 둔 프로필의 모듈 목록을 마무리한다. 루트 pom을 지웠으면 올린 글자 그대로 되돌리고(`finalize: profile module lists put back (…)`), 계획 단계를 시작하기 전에 끝난 실행과 미리 보기 실행이면 루트 pom도 지우고 되돌린다. 그 밖에 루트 pom이 남으면 되돌리지 않는다. 02 문서 9.4절. |

**읽는 것 / 쓰는 것.** 저널 `aggregator_removed` {`path`, `modules`} 또는 `aggregator_kept` {`why`}. 플래그 `aggregator-removed`.
접수의 집계 pom 줄이 지웠다는 줄로 바뀌고 `report.project_name`이 최상위 pom의 artifactId가 된다. 커밋에 실패하면 파일을
되돌리고 경고 한 줄만 남긴다.

### 13.2 `_finalize`에서 다른 점

`Orchestrator._finalize`의 나머지는 [02-migration.md](02-migration.md)와 같다. 프레임워크 실행에서 다른 호출만 적는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._remove_port_view` | `sbmig/loop/orchestrator.py` | 옮겨 쓰기 단계를 거치지 않은 실행이 남긴 `convert/asis/`를 지운다. |
| 2 | `Orchestrator._finalize_webxml_disabled` | `sbmig/loop/orchestrator.py` | 재구성의 등록 클래스와 업그레이드가 웹 모듈마다 만든 등록 클래스(`report.upgrade.web_xml`)의 등록이 결과 코드에 살아 있는지 같은 방법으로 확인한다. 없는 등록마다 인수인계 줄과 플래그 `webxml-registration-disabled`를 남긴다. dry run이면 하지 않는다. |
| 2.1 | `check_registrations` | `sbmig/loop/webxml_disabled.py` | 기록한 등록마다 그 `@Bean` 메서드가 있고 null만 돌려주지 않는지 본다. 메서드가 없으면 기록에 없는 다른 `@Bean` 메서드가 그 클래스를 만드는지 본다. |
| 2.2 | `Orchestrator._upgrade_safeguards_gone` | `sbmig/loop/orchestrator.py` | 업그레이드가 만든 보완 파일이 쓴 그대로가 아니면 그 파일을 돌려준다. 그 파일을 "만들었다"는 확인 항목을 빼고 `<kind>-removed` 항목을 넣으며 `upgrade/items.json`도 같게 바꾼다. 호출한 쪽이 플래그 `tomcat-safeguard-changed`와 줄을 남긴다. |
| 2.2.1 | `Orchestrator._safeguards_not_as_written` | `sbmig/loop/orchestrator.py` | 기록 행마다 지금 파일이 쓴 그대로인지 본다. SHA-256이 없는 옛 기록은 클래스와 `context.xml`의 내용으로 판단한다. |
| 2.2.1.1 | `as_written` | `sbmig/loop/webxml_disabled.py` | 파일 바이트의 SHA-256이 쓸 때와 같은지만 본다. 내용을 해석하지 않는다. |
| 3 | `Orchestrator._no_fix_loop_followup` | `sbmig/loop/orchestrator.py` | 수정 루프 없이 빌드가 실패한 프레임워크 실행이면 인수인계 앞쪽에 한 줄을 넣는다. |
| 3.1 | `no_fix_loop_followup` | `sbmig/analyze/framework.py` | 그 줄을 영어로 만든다. 업그레이드를 적용했는지, 레시피가 돌았는지에 따라 문장이 다르다. |
| 4 | `Orchestrator._finalize_advisories` | `sbmig/loop/orchestrator.py` | 권고를 마무리하면서 프레임워크가 쓰는 라이브러리 줄을 넣는다. |
| 4.1 | `Orchestrator._framework_library_lines` | `sbmig/loop/orchestrator.py` | 프레임워크 실행이면 `framework.runs_on`의 라이브러리를 그대로 둔다는 줄을 최종 트리에서 만든다. 버전으로 거절한 실행은 하지 않는다. |
| 4.2 | `framework_lines` | `sbmig/analyze/framework_libs.py` | 라이브러리마다 줄을 만들고, 프로젝트가 Spring에서 없어진 연결 클래스를 직접 쓰면 그 파일도 적는다. |

보고서를 쓸 때 업그레이드 예정 줄은 결과에 맞는 지난 문장으로 바뀐다(`settle_upgrade_line`, `sbmig/report/writer.py`의
`_settle_kind`). 플래그 `tomcat-safeguard-changed`와 `webxml-registration-disabled`는 주의 플래그다.

### 13.3 결과를 어떻게 읽는가

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.build_succeeded` | `sbmig/loop/orchestrator.py` | `report.success`다. 계획한 최종 빌드가 모두 통과해야 한다(`Orchestrator.final_builds_passed`: 버전 정리, 라이브러리 마무리, 옮겨 쓰기, XML 빈 옮기기 가운데 되돌리지 못한 것이 없음도 포함). 그리고 플래그 `restructure-failed`, `hollow-reactor`, 버전 정리와 라이브러리 마무리의 unconfirmed 플래그, `convert-port-unconfirmed`, `bean-java-unconfirmed`, 중단이 없어야 한다. 줄인 범위는 레시피가 실패했으면(`Orchestrator.conversion_failed`) 빌드가 통과해도 성공이 아니다. |
| 2 | `conversion_complete` | `sbmig/report/result_line.py` | 줄인 범위의 실행이 JDK 21, Jakarta 변환을 끝냈는지 정한다. 중단 없음, 계획한 레시피 단계마다 성공한 결과, 소스 없는 reactor 아님, 최종 빌드 결과 있음이 조건이다. 빌드가 실패해도 True일 수 있다. |
| 3 | `result_label` | `sbmig/report/markdown.py` | 보고서의 결과 낱말을 정한다. 성공이 아니어도 `conversion_complete`면 "변환 완료"로 쓴다. |
| 4 | `console_summary` | `sbmig/report/writer.py` | 콘솔 요약에서도 같은 규칙으로 "변환 완료"를 쓴다. |
| 5 | `Orchestrator.remediation_after_failed_build` | `sbmig/loop/orchestrator.py` | `remediation.after_failed_build: framework`이고 줄인 범위의 최종 빌드가 실패했거나 변환이 실패했으면 그래도 취약점 조치로 넘어간다. |

`conversion_complete`는 "완료" 표시를 정하는 유일한 규칙이다. `success`, 종료 코드, `SBMIG-RESULT`의 `build=`는 이 규칙으로 바뀌지
않는다. 화면(`status()["conversion_complete"]`)과 관리자 화면도 같은 함수를 쓴다. 종료 코드는 성공 0, 끝났지만 오류가 남음 2,
중단 3이다. 취약점 조치로 넘어가는 흐름은 [04-remediation.md](04-remediation.md)에 있다.

## 부록: 처리 방법별로 무엇이 도는가

| 단계 | reduced | convert (전환함) | convert (전환할 것 없음) | upgrade (적용함) | upgrade (건너뜀) |
|---|---|---|---|---|---|
| 버전 하한 | 분석 | 접수 | 접수, 분석 | 분석 | 분석 |
| 작업 트리 | 레시피와 JSP 이름만 | 생성 프로젝트로 바뀜 | 레시피와 JSP 이름만 | 레시피 뒤 제자리 편집 | 레시피와 JSP 이름만 |
| 계획 범위 | `jdk-jakarta` | `full` | `jdk-jakarta` (분석이 찾으면) | `jdk-jakarta` | `jdk-jakarta` |
| 재구성, 구조 검토 | 없음 | 있음 (02) | 없음 | 없음 | 없음 |
| 레시피 | `framework.recipe_sets` | 전체 이관 세트 | `framework.recipe_sets` | `upgrade.recipe_sets` 또는 전체 세트 | 이미 돈 세트 |
| 수정 루프 | `framework.fix_loop` | 있음 + 전환 그물 | `framework.fix_loop` | `upgrade.fix_loop` | `framework.fix_loop` |
| 정규화 | 없음 | 없음 | 없음 | 없음 | 없음 |
| 옮겨 쓰기 | 없음 | 빌드 통과 시 | 없음 | 없음 | 없음 |
| XML 빈 → Java | 없음 | 전환의 앱 클래스 | 없음 | 업그레이드의 앱 클래스 | 없음 |
| 라이브러리 마무리 | 없음 | 있음 (02) | 없음 | 없음 | 없음 |
| 버전 정리 | 없음 | 있음 (02) | 없음 | 있음 | 없음 |
| 임시 루트 pom 지우기 | 조건이 맞으면 | 없음 | 없음 | 조건이 맞으면 | 조건이 맞으면 |
