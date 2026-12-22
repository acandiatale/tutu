# 사내 프레임워크, KB, 수정 스크립트, 프롬프트

이 문서는 `sbmig` 를 넘겨받는 엔지니어를 위한 설계 문서입니다. 사내 프레임워크 프로젝트를 어떻게 처리하는지, KB 가 어떻게 돌아가는지, 수정 스크립트가 어떤 구조로 실행되는지, KB 의 케이스가 어떻게 생기고 매칭되는지, 어떤 상황에서 어떤 프롬프트가 나가는지를 지금 코드 기준으로 적습니다.
식별자, 경로, 설정 키, 저널 이벤트, 플래그는 코드 그대로 영어로 적습니다. 숫자는 `config/default.yml` 의 기본값이고 키를 함께 적습니다. 프레임워크의 실제 이름은 적지 않고 「사내 프레임워크」 또는 자리표시자(`Example`, `example-fw-core`, `com.example`)로 씁니다.

## 목차

1. [사내 프레임워크 프로젝트 처리](#1-사내-프레임워크-프로젝트-처리)
2. [KB 구동](#2-kb-구동)
3. [수정 스크립트의 실행 구조와 API](#3-수정-스크립트의-실행-구조와-api)
4. [KB 수명 주기와 매칭](#4-kb-수명-주기와-매칭)
5. [프롬프트](#5-프롬프트)

## 다섯 부분의 관계

1. 분석이 사내 프레임워크를 찾으면 처리 방법(`reduced`, `upgrade`, `convert`)이 실행의 범위와 단계를 정합니다(1절).
2. 어느 방법이든 빌드가 실패하면 수정 루프가 돌 수 있고, 수정 루프는 빌드 오류를 케이스(L2 서명)로 묶어 KB 에서 먼저 찾습니다(4절).
3. KB 에 쓸 스크립트가 없으면 LLM 에 묻고(5절), 받은 스크립트나 편집은 `sbmig.script` 의 자식 프로세스에서 돕니다(3절).
4. 시도는 커밋한 뒤 다시 빌드해 채점하고, 결과는 KB 의 스크립트 버전에 실적으로 남습니다(2절, 4절).
5. 다음 프로젝트는 같은 L2 를 만나면 LLM 없이 그 스크립트를 다시 씁니다.

---

## 1. 사내 프레임워크 프로젝트 처리

### 1.1 프레임워크 프로젝트로 보는 조건

검사는 `framework.artifacts`(기본 `[]`)가 비어 있으면 하지 않습니다. 패턴은 `artifactId` 또는 `groupId:artifactId` 이고 `*` 를 쓸 수 있으며, 실제 좌표는 회사 `config/artifacts.yml` 에만 적습니다.
코드는 `sbmig/analyze/framework.py` 입니다. 분석 단계가 `detect_framework` 와 `decide_scope` 를 호출하고, `Orchestrator._check_framework` 가 간접 의존성 검사(`transitive_evidence`)를 더합니다.

| 순서 | 근거(`source`) | 찾는 곳 | Maven 호출 |
|---|---|---|---|
| 1 | `direct` | 프로젝트 pom 의 `<dependencies>`(`<dependencyManagement>` 만 있는 것은 근거가 아님) | 없음 |
| 2 | `parent` | 접수에서 캡처한 as-is effective pom(`logs/effective-depmgmt.json`)에만 있는 의존성. 프로젝트 밖 부모에서 상속한 것 | 없음 |
| 3 | `bundled` | 어떤 pom 도 선언하지 않은 트리 안의 jar | 없음 |
| 4 | `transitive` | 앞 셋이 없고 `framework.transitive` 가 `off` 가 아닐 때 `dependency:tree` | 대상마다 1회 |

- 범위 판정(`decide_scope`): `framework.scope` 가 `jdk-jakarta`(기본)이고 1, 2, 3 의 근거가 있거나, 4 의 근거가 있고 `framework.transitive: apply`(기본)이면 실행의 범위가 `jdk-jakarta` 입니다(`FrameworkUse`, `MigrationPlan.scope`). 그 밖에는 `full` 입니다.
- 부모 pom 과 의존성 트리를 둘 다 읽지 못하면 플래그 `framework-unchecked` 를 남기고 `full` 로 계속합니다.
- 이름은 `framework.name`, 비어 있으면 `FrameworkConfig.display_name` 이 아티팩트 이름에서 만듭니다(`example-fw-core` 에서 `Example`).
- `framework.min_supported_version` 이 있으면 그보다 낮은 프레임워크 버전은 멈춥니다(종료 코드 3, 플래그 `framework-version-unsupported`, 저널 `framework_floor`, `sbmig/loop/framework_floor_step.py`).

### 1.2 처리 방법을 정하는 것

| 값 | 화면 이름 | 결과 |
|---|---|---|
| `reduced` | 「JDK 21, Jakarta만 적용」 | 같은 프로젝트, 프레임워크 버전 그대로, JDK 21 과 jakarta 만 |
| `upgrade` | 「프레임워크 업그레이드」 | 같은 프로젝트를 프레임워크의 Spring Boot 줄로 올리고 그 자리에서 Boot 프로젝트로 바꿈 |
| `convert` | 「사내 규정으로 전환」 | 프레임워크가 없는 새 Spring Boot 프로젝트를 만들고 보통 이관을 끝까지 함 |

값은 업로드마다 정할 수 있고, 앞의 것이 이깁니다.

1. 실행마다 준 값: 웹 `POST /api/runs?framework_mode=`, Job 모드의 `SBMIG_FRAMEWORK_MODE`, CLI `sbmig run <프로젝트> --framework-mode`.
2. 서버 기본값 `framework.mode`(기본 `upgrade`).
3. 서버 기본값이 쓸 수 없는 방법이면 고르지 않은 실행은 `reduced` 로 돌고 저널 `framework_mode` 에 `fallback` 을 남깁니다(`Orchestrator._run_guard`). 직접 고른 값은 바꾸지 않습니다. 쓸 수 없으면 접수에서 멈춥니다.

쓸 수 있는지는 설정이 정합니다. `upgrade` 는 `upgrade.enabled`(기본 `true`), `upgrade.min_version`(기본 `""`, 회사 값), 프레임워크 이름이 모두 있어야 합니다(`Orchestrator.upgrade_available`). `convert` 는 `convert.enabled`(기본 `true`)와 프레임워크 이름이 있어야 합니다(`Orchestrator.convert_available`). 그래서 `upgrade.min_version` 을 적지 않은 서버의 기본 동작은 `reduced` 입니다. 값 검사는 `sbmig/loop/convert.py` 의 `parse_framework_mode` 입니다. 처리 방법은 흐름 `full` 에서만 뜻이 있고, 흐름 `remediation` 은 이 값을 쓰지 않습니다.

```mermaid
flowchart TD
  A["analyze: framework.artifacts 패턴으로 근거 찾기"] --> E{"근거가 있고 범위가 jdk-jakarta 인가"}
  E -->|"아니오"| FULL["보통 전체 이관 (scope full)"]
  E -->|"예"| M{"실행마다 준 framework_mode 가 있나"}
  M -->|"있음"| C["그 값 (쓸 수 없으면 aborted:...-unavailable)"]
  M -->|"없음"| D["서버 기본값 framework.mode"]
  D --> AV{"그 방법을 쓸 수 있나"}
  AV -->|"예"| C2["기본값 그대로"]
  AV -->|"아니오"| R["reduced (저널 framework_mode 의 fallback)"]
  C --> W{"방법"}
  C2 --> W
  R --> W
  W -->|"reduced"| WR["1.3 줄인 실행"]
  W -->|"upgrade"| WU["1.4 프레임워크 업그레이드"]
  W -->|"convert"| WC["1.5 사내 규정 전환"]
```

`convert` 는 접수에서 트리를 바꾸므로 분석보다 먼저 돕니다. 위 그림은 판단의 순서이고, 실제 단계의 위치는 아래 각 절에 적습니다.

### 1.3 `reduced`: JDK 21 과 Jakarta 만

계획(`sbmig/plan/planner.py`)의 범위가 `jdk-jakarta` 이고 단계는 `transform.rewrite`, (JSP 가 있으면) `transform.jsp_jakarta`, `verify.build` 뿐입니다. 레시피는 `framework.recipe_sets`(기본 `[jdk21, jakarta]`)의 세트만 돕니다.

```mermaid
flowchart TD
  P["plan: scope jdk-jakarta"] --> E1["transform: pom 인코딩 정정, project.build.sourceEncoding 기록"]
  E1 --> RW["transform.rewrite: framework.recipe_sets 레시피 1회"]
  RW --> SC["as-is provided scope 되돌리기"]
  SC --> JSP["transform.jsp_jakarta: JSP 의 javax 이름"]
  JSP --> B["verify.build: 빌드 1회"]
  B --> FL{"framework.fix_loop"}
  FL -->|"false (기본)"| SKIP["수정 루프 없음, 저널 verify_loop_skipped"]
  FL -->|"true"| LOOP["수정 루프 (보호 키, _framework_guard)"]
  SKIP --> REM["이어지는 취약점 조치 (빌드가 실패해도)"]
  LOOP --> REM
```

- 커밋 순서는 (고친 pom 이 있으면 `transform: pom encodings corrected`,) `transform: source encodings written`, `rewrite: transform.rewrite`, `transform: as-is provided scopes restored`, `transform: JSP javax → jakarta` 입니다.
- `framework.fix_loop: false`(기본)이면 `Orchestrator.no_fix_loop` 이 수정 루프와 계획 조언을 막습니다. 사전 시도, 저장 스크립트, LLM 호출이 모두 없고, 남은 오류는 한국어 안내서의 「변환 뒤 남은 빌드 오류」 절에 나옵니다.
- 부모 pom 을 Maven 이 받지 못하면 LLM 없이 `aborted:parent-not-found` 로 멈춥니다(`Orchestrator._reduced_parent_abort`).
- 변환이 끝났으면 빌드가 실패해도 화면과 보고서는 완료로 적습니다(`sbmig.report.result_line.conversion_complete`). 종료 코드 2 와 `build=FAIL` 은 그대로입니다.

### 1.4 `upgrade`: 프레임워크를 Spring Boot 줄로

코드는 `Orchestrator._intake_upgrade`, `Orchestrator._step_framework_upgrade`, `sbmig/loop/upgrade.py`, 편집 목록은 `sbmig/fwupgrade/pipeline.py`(`upgrade_project`, `check_result`)입니다. 규칙 전체는 `docs/FW-UPGRADE.md` 에 있습니다.

```mermaid
flowchart TD
  I["intake: 쓸 수 있는지, upgradable_summary, build_facts"] -->|"대상 버전 없음, min_version 미만"| AB["aborted:upgrade-unavailable"]
  I -->|"계열 아티팩트를 선언한 pom 없음"| N["보통 실행"]
  I -->|"이미 Boot 줄이고 Boot 방식"| SK["건너뜀: nothing to upgrade"]
  I -->|"예정"| PL["저널 framework_upgrade_planned"]
  PL --> AN["analyze: FrameworkUse.way upgrade, scope jdk-jakarta"]
  AN -->|"no root pom, not declared in a pom"| SK2["건너뜀"]
  AN --> RW["transform.rewrite: 업로드한 트리에서 레시피"]
  RW --> JSP["transform.jsp_jakarta"]
  JSP --> UP["transform.framework_upgrade: 편집 목록, 경계 검사, EditApplier"]
  UP -->|"recipes did not run, nothing to change"| SK3["건너뜀, reduced 처럼 계속"]
  UP -->|"검사, 쓰기 실패"| AF["aborted:upgrade-failed, 트리 되돌림"]
  UP -->|"적용"| CM["커밋 upgrade: framework on Spring Boot"]
  CM --> B["verify.build"]
  B --> FL{"upgrade.fix_loop"}
  FL -->|"true (기본)"| LOOP["수정 루프 (KB 범위 fw-upgrade, 업그레이드 가드)"]
  FL -->|"false"| REM["이어지는 취약점 조치"]
  LOOP --> REM
```

- 레시피는 업그레이드 **전에**, 업로드한 그대로의 트리에서 돕니다. 세트는 `upgrade.recipe_sets`(기본 `[]` 이면 그 케이스의 전체 이관과 같은 세트)입니다.
- 대상 버전은 `upgrade.version`, 비어 있으면 저장소의 최신 릴리스입니다.
- 건너뛸 때는 저널 `framework_upgrade_skipped` 와 인수인계 한 줄을 남기고 뒤의 단계를 `reduced` 처럼 돕니다. 이유 목록은 `sbmig/loop/upgrade.py` 의 `SKIP_REASONS` 입니다.
- 재구성, 회사 부모, 구조 검토는 하지 않습니다. 수정 루프는 `upgrade.fix_loop` 를 따르고 `framework.fix_loop` 와는 따로입니다.

### 1.5 `convert`: 사내 규정 전환

코드는 `Orchestrator._intake_convert`, `sbmig/loop/convert.py`, 변환기 `sbmig/fwconvert/pipeline.py` 의 `convert_project` 입니다. 규칙 전체는 `docs/FW-CONVERT.md` 에 있습니다.

```mermaid
flowchart TD
  I["intake: as-is 스냅숏 커밋 뒤"] --> AV{"convert.enabled 와 프레임워크 이름"}
  AV -->|"없음"| AU["aborted:convert-unavailable"]
  AV -->|"있음"| CS{"convertible_summary: 서비스 XML, SQL 파일"}
  CS -->|"있음"| NM["read_names: 루트 pom, 없으면 최상위 pom"]
  CS -->|"없음"| FO{"convert.force"}
  FO -->|"전환 안 함"| KEEP["업로드 그대로, 저널 framework_convert_skipped"]
  FO -->|"전환함"| NM
  NM --> CV["convert_project: out/run id/convert/out 에 생성"]
  CV -->|"예외, pom 없음"| AF["aborted:convert-failed, as-is 되돌림"]
  CV --> SW["트리 교체, 커밋 convert: generated Spring Boot project"]
  SW --> FULL["보통 이관: restructure.boot_pom, 구조 검토, verify.build, 수정 루프"]
  FULL --> PORT["빌드 통과 뒤 convert.port: 남긴 클래스를 LLM 으로 옮겨 쓰기"]
  PORT --> REM["라이브러리 마무리, 버전 정리, 취약점 조치"]
```

`convert.force`(기본 `chosen`)는 프레임워크 파일이 없는 트리를 다룹니다.

| `convert.force` | 이번 실행이 직접 고른 `convert` | 서버 기본값으로 된 `convert` |
|---|---|---|
| `chosen` | 전환 | 업로드 그대로 |
| `always` | 전환 | 전환 |
| `never` | 업로드 그대로 | 업로드 그대로 |

강제 전환은 `convert.carry_own`(기본 `true`)이 켜져 있어야 하고, 플래그 `convert-forced` 가 붙습니다. 전환한 트리에는 프레임워크가 없으므로 범위 `jdk-jakarta` 가 붙지 않습니다. 이후 단계의 이름은 `docs/migration-agent/README.md` 와 같습니다.

프로젝트의 코드와 설정을 옮기는 단계(`sbmig/fwconvert/carry.py`, `owncarry.py`, `ctxcarry.py`, `frontcopy.py`)는 pom 이 가리키지 않는 폴더도 찾습니다. 아래는 모두 빌드 파일이 알려 주지 않을 때만 켜지는 대체 규칙입니다.

| 대상 | 먼저 보는 곳 | 대체 규칙이 켜지는 조건 | 대체 규칙 |
|---|---|---|---|
| Java 소스 | pom 이 선언한 컴파일 폴더 | 소스를 컴파일하는 애플리케이션 pom 이 하나도 없을 때 | `.java` 의 package 줄로 소스 폴더를 짐작 |
| 웹 루트 | 규칙의 이름 목록(`files.webapp_roots`) | 목록의 폴더에 파일이 하나도 없을 때 | `WEB-INF` 폴더를 가진 폴더(가장 바깥 것) |
| `web.xml` | `WEB-INF` 안의 것 | 선언이 있는 `web.xml` 이 없고 루트 컨텍스트도 찾지 못할 때 | `WEB-INF` 밖의 `web.xml` |

- 백업으로 보이는 폴더는 크기와 상관없이 뒤로 미룹니다. 경로 조각이 `files.backup_words` 의 낱말(`old`, `bak`, `backup` 등), 낱말 뒤에 숫자만 붙은 것(`bak2`), 여섯 자리 이상 숫자일 때입니다(`naming.backup_like`). 그런 폴더의 `WEB-INF` 밖 `web.xml` 은 선언이 있는 다른 것이 있으면 읽지 않고 보고서의 「읽지 않은 파일」에 적습니다. 이름으로만 구분하므로 목록에 없는 이름의 복사본은 알아보지 못합니다.
- 화면 처리용 Bean 설정 파일(디스패처의 컨텍스트)은 옮기지 않습니다(행 `context:web-layer`). 거기서만 스캔되던 프로젝트의 컨트롤러는 클래스로는 옮기지만 Bean 으로 등록되지 않습니다(행 `class:not-scanned`). 그 컨트롤러가 받던 주소는 결과에서 응답하지 않고, 보고서 머리와 「확인해 주세요」의 「등록되지 않은 컨트롤러」가 개수와 목록을 알려 줍니다.
- 데이터베이스 설정이 없는 강제 전환 프로젝트에는 JDBC 와 MyBatis starter 를 넣지 않습니다.
- 웹 루트가 아닌 폴더(`STATIC/`)의 정적 파일은 파일 이름만으로 정적 폴더 맨 위에 놓이고, 어느 규칙도 읽지 않는 폴더(`DB/`)는 결과에 없습니다.

### 1.6 방법별 수정 루프와 이어지는 취약점 조치

| 방법 | 수정 루프 | 루프 안의 보호 | KB 범위 | 취약점 조치 |
|---|---|---|---|---|
| `reduced` | `framework.fix_loop`(기본 `false`) | 프레임워크 선언, 버전, `<parent>` 를 바꾼 시도는 커밋 전에 되돌림(`BuildFixLoop._framework_guard`, 저널 `framework_guard`). 프레임워크 자신이 javax 면 LLM 없이 `external_javax_api` | `jdk-jakarta` | 빌드가 실패해도 이어짐 |
| `upgrade` | `upgrade.fix_loop`(기본 `true`) | 위에 더해 업그레이드가 남긴 XML 과 `@ImportResource` 목록(`UpgradeInfo.xml_files`, `BuildFixLoop._upgrade_guard_unsafe`) | `fw-upgrade` | 빌드가 실패해도 이어짐 |
| `convert` | 보통 이관과 같음 | 프레임워크 아티팩트 선언, 옮긴 클래스와 Bean 설정 파일 삭제를 되돌림(`BuildFixLoop._conversion_guard_unsafe`) | `full` | 빌드가 통과했을 때 |

- 빌드가 실패한 프레임워크 실행의 조치는 `remediation.after_failed_build: framework`(기본)일 때입니다(`Orchestrator.remediation_after_failed_build`, 범위 `jdk-jakarta` 인 실행). `never` 면 통과한 실행만 조치합니다. 조치 전체는 `remediation.after_migration` 이 켜져 있어야 합니다.
- 조치에서 프레임워크와 그것이 가져오는 라이브러리는 사내 몫이라 제안하지 않습니다(`remediation.inhouse_groups` 의 `framework`).

### 1.7 루트 pom 이 없는 모양

회사 프로젝트는 `APP` / `DB` / `DEV` / `STATIC` 아래 `APP/pom.xml` 이 모듈을 묶고 루트 pom 이 없는 경우가 많습니다. 접수는 이런 트리에 루트 aggregator 를 만들어 Maven 과 분석이 업로드 루트에서 시작하게 합니다.

| 방법 | 만든 루트 pom 처리 |
|---|---|
| `reduced`, `upgrade` | 최상위 pom 하나를 묶으려고 만든 루트면 마지막 단계 뒤에 지우고 커밋합니다(`Orchestrator._remove_generated_root`, 커밋 `finalize: generated root pom removed (<dir>)`, 플래그 `aggregator-removed`). pom 이 그 루트를 `<parent>` 로 쓰거나 실행 중에 `<modules>` 가 바뀌었으면 남깁니다(저널 `aggregator_kept`) |
| `upgrade` 추가 | 업그레이드는 그 루트를 편집하지 않고 프로젝트의 최상위 pom 이 대신합니다(`UpgradeOptions.generated_root`). 분석에 루트 pom 이 없으면 업그레이드를 건너뜁니다(reason `no root pom`) |
| `convert` | 이름을 루트 pom, 없으면 최상위 pom(어느 pom 도 모듈로 넣지 않은 pom, `sbmig/analyze/aggregator.py` 의 `top_poms`)에서 읽습니다. 최상위 pom 이 여럿이면 다른 pom 을 묶는 것이 딱 하나일 때 그것입니다. 그래도 정할 수 없으면 폴더에 pom 파일만 있는 최상위 pom 을 빼서 정해질 때 그 pom 을 빼고(파일은 그대로, 플래그 `pom-only-left-out`) 인수인계에 이름을 남깁니다. 생성한 프로젝트는 자기 루트 pom 을 가집니다 |

### 1.8 방법마다 건드리지 않는 것

| 방법 | 건드리지 않는 것 |
|---|---|
| `reduced` | 부모 pom, 모듈 구조, Spring 과 Spring Boot 줄, 프레임워크 버전, 회사 부모와 필수 아티팩트, `framework.recipe_sets` 밖의 레시피 |
| `upgrade` | Java 소스, `javax` API 아티팩트, compiler 설정, 테스트 라이브러리, 회사 부모, 프로젝트가 직접 빌드하는 모듈의 버전. 근거가 부족한 정의는 그 자리에 두고 확인 항목으로 남김 |
| `convert` | 원본 `web.xml` 선언(행으로만 남김, `conversion.web_xml`), 프레임워크와 얽힌 원본 클래스(`class:uses-framework`, 뒤의 `convert.port` 단계가 옮겨 쓰기를 시도), 애플리케이션 실행 확인 |

### 1.9 사람이 보는 플래그와 결과 줄

| 자리 | 값 |
|---|---|
| `SBMIG-RESULT` | 범위를 줄인 실행은 ` scope=jdk-jakarta`. 수정 루프가 꺼져 있으면 이관 몫의 LLM 호출이 0 이고 `llm=` 에는 이어 돈 조치의 호출만 들어감 |
| 플래그(주의 코드 아님) | `framework-project`, `framework-unchecked`, `framework-upgraded`, `framework-converted`, `convert-forced`, `own-code-carried`, `own-code-left`, `webxml-not-carried`, `own-code-ported`, `aggregator-removed` |
| 멈춤(종료 코드 3) | `aborted:convert-unavailable`, `aborted:convert-failed`, `aborted:upgrade-unavailable`, `aborted:upgrade-failed`, `aborted:parent-not-found`, `framework-version-unsupported` |
| 주의 코드 | `convert-port-unconfirmed`(옮겨 쓰기를 되돌린 뒤 트리를 확인하지 못함, `exit=2 build=FAIL`) |
| 저널 | `framework_project`, `framework_check`, `framework_mode`, `verify_loop_skipped`, `framework_upgrade_planned`, `framework_upgraded`, `framework_upgrade_skipped`, `framework_converted`, `framework_convert_skipped`, `convert_port`, `aggregator_removed` |

보고서는 머리 표 바로 아래 `## <이름> 프레임워크 프로젝트` 절에서 「<이름> 프레임워크는 JDK 21, Jakarta만 적용합니다.」(이름이 없으면 「사내 프레임워크 프로젝트는 …」)를 굵게 보여 줍니다. 진단 순서는 `agent-doc/13-framework-projects.md`, `agent-doc/15-framework-conversion.md`, `agent-doc/16-framework-upgrade.md`, `agent-doc/21-framework-port.md` 에 있습니다.

---

## 2. KB 구동

KB 는 파일뿐입니다(DB 없음). 위치는 `kb.dir`(기본 `kb-v2`)이고, 읽고 쓰는 입구는 `sbmig/kb/store.py` 의 `FileKnowledgeBase`, 데이터를 가진 쪽은 `sbmig/errors/cases.py` 의 `CaseStore` 입니다. 원본은 `errors.jsonl` 이고 나머지는 파생입니다.

### 2.1 폴더와 파일

| 경로 | 내용 |
|---|---|
| `kb-v2/errors.jsonl` | 모든 실행의 오류 항목. 실행 끝에 덧붙이고 이미 있는 id 는 건너뜀. 항목마다 서명 사실 `sig`, `l1`, `symbol`, `location`, `artifact`, `goal`, 옛 케이스 id `was` |
| `kb-v2/cases.md` | 사람용 케이스 표(`errors.md_view` 가 켜져 있을 때) |
| `kb-v2/cases/<case_id>/case.json` | 케이스 하나(`CaseInfo`) |
| `kb-v2/cases/<case_id>/fix_v<N>.py` | 저장 스크립트 버전 N |
| `kb-v2/cases/<case_id>/errors/<run id>-<entry id>.json` | 오류 한 건씩(`errors.json_files`). 케이스 없는 항목은 `cases/_other/` |
| `kb-v2/kb.json` | 이 KB 를 어느 서명 규칙까지 재서명했는지(`sig`)와 건너뛴 케이스(`skipped`). 재서명 중에만 `resign-pending.json` |
| `kb-v2/.lock`, `.lock.breaker`, `.lock.probe.*` | 잠금(2.3절) |
| `kb-v2/libraries.yml`, `kb-v2/jar_names.yml` | 사람이 더하는 라이브러리 표와 jar 이름 표 |

케이스 폴더 하나는 이렇게 생겼습니다.

```
kb-v2/cases/3f2a9c01d7/
  case.json          case_id, l2, name, kind, projects, seen, resolved, scripts[], last_analysis,
                     last_solution, updated_at, sig, aliases (+ pin, last_result)
  fix_v1.py          llm-new 이 저장한 첫 버전
  fix_v2.py          v1 을 보강한 버전 (scripts[1].parent = 1)
  errors/
    <run id>-<entry id>.json
```

`scripts[]` 한 칸(`CaseScript`)은 `version`, `file`, `status`, `source`, `created_by`, `project`, `successes`, `failures`, `projects`, `last_result`, `parent`, `reason`, `last_failure`, `runs[]`(실행 기록, `errors.script_runs` 30개, 기록마다 `scope`), `non_idempotent`, `round_trip`, `scope` 입니다. `case.json` 의 모르는 필드는 다시 저장해도 남습니다. 비밀 값이 든 스크립트는 가려서 저장하고 바로 `retired` 가 됩니다(규칙 `kb.redact_file`).

### 2.2 실행 중 누가 언제 쓰나

| 시점 | 호출 | 읽기 / 쓰기 |
|---|---|---|
| 프로세스의 첫 조회 | `FileKnowledgeBase.match` 안의 첫 검사 | `kb.json` 이 옛 규칙이면 재서명(4.3절) |
| 라운드의 케이스마다 | `BuildFixLoop` 가 `FileKnowledgeBase.match` 호출 | 읽기: 사람의 `pin`, 지난 해결 힌트, 먼저 돌릴 버전(`CaseStore.best`) |
| LLM 답에 스크립트가 있을 때 | `BuildFixLoop._store_script` 가 `CaseStore.add_script` 호출 | 쓰기: `fix_v<N>.py`(같은 코드는 한 번만), `scripts[]` 에 `unverified` 버전 |
| 스크립트 실행 직후 | `BuildFixLoop._idempotency_check` 가 `CaseStore.mark_non_idempotent` 호출 | 두 번째 실행이 또 바꾸면 그 버전에 `non_idempotent` |
| 다음 빌드의 채점 뒤 | `BuildFixLoop._credit_script` 가 `CaseStore.credit` 호출 | 쓰기: 성공 / 실패 수, `runs[]`, `last_failure`, `proven` 승격 |
| 실행 끝(마무리) | `Orchestrator` 가 `FileKnowledgeBase.record_run` 호출 | 쓰기: `errors.jsonl` 덧붙임, 케이스의 seen / resolved / projects / 마지막 원인과 해결, 오류별 JSON, `cases.md` |

KB 를 쓰지 않는 실행도 있습니다. 흐름 `remediation` 과 이어지는 조치의 수정 루프는 `NullKnowledgeBase` 를 씁니다(재사용도 기록도 없음). `scripts/e2e.sh` 와 테스트는 `out/` 아래 KB 만 씁니다.

### 2.3 잠금

모든 KB 쓰기는 `sbmig/kb/lock.py` 의 `kb_lock` 안에서 일어납니다. 잠금 구간 안에서는 LLM 이나 Maven 을 부르지 않습니다.

- 잠금 파일 `<kb>/.lock` 은 배타적 생성(`O_CREAT | O_EXCL`)으로 만들고 `{pid, host, at, token, cmd}` 를 담습니다. 한 프로세스 안에서는 다시 들어갈 수 있습니다.
- 기다리는 쪽은 `kb.lock_timeout_seconds`(기본 300, 0 이하는 300)까지 기다립니다. 그보다 오래됐거나 같은 호스트의 pid 가 없으면 낡은 잠금으로 보고 깹니다. 시간 안에 못 잡으면 경고 한 줄을 남기고 잠금 없이 진행합니다. 실행을 실패시키지 않습니다.
- 나이는 KB 파일 시스템의 시계로 잽니다(`.lock.probe.*` 를 잠깐 만들어 mtime 을 읽음). NFS 에서 파드마다 시계가 달라도 판단이 같습니다.
- 낡은 잠금을 깨는 일은 `.lock.breaker` 를 잡은 한 프로세스만 합니다. 다시 읽고, 다시 판단하고, 옮긴 파일이 판단한 그 파일인지 확인합니다.
- 오래 걸리는 구간(`sbmig kb reindex`, import, export)은 `keep_alive` 로 잠금을 갱신합니다.

### 2.4 여러 파드가 나눠 쓰기

웹 파드와 빌드 파드 여럿(`SBMIG_JOB_MAX_PARALLEL`)이 공유 볼륨의 KB 폴더 하나를 씁니다.

- 쓰기는 잠금 안에서 파일을 다시 읽고 원자적으로 바꿉니다.
- 새 케이스 폴더와 `fix_v<N>.py` 는 배타적 생성으로 만듭니다. 임시 파일 `.fix.*.tmp` 가 잠깐 생깁니다.
- 서버가 있다고 하는 `case.json` 을 읽지 못하면(NFS 캐시) 덮어쓰지 않고 기다립니다.
- 옛 이미지의 파드가 옛 규칙으로 쓴 줄은 다음 실행의 `record_run` 이 재서명합니다.
- 같은 KB 는 같은 설정끼리만 나눠 씁니다. 라이브러리 타입인지를 `build.external_package_prefixes` 와 사내 groupId 로 정하므로, 설정이 다르면 같은 오류에 다른 케이스 id 가 나옵니다.

### 2.5 CLI

위치는 그룹 옵션 `sbmig kb --kb-dir <dir> …` 또는 `--config` 로 바꿉니다.

| 명령 | 용도 |
|---|---|
| `sbmig kb errors list` / `sbmig kb errors show <id>` | 실행, 케이스별 오류 항목 / 항목 하나와 모든 시도 |
| `sbmig kb cases list` / `sbmig kb cases show <case_id>` | 케이스 표 / case.json, 스크립트 코드, 계보, 실행 기록 |
| `sbmig kb cases retire <case_id> <N>` / `sbmig kb cases activate <case_id> <N>` | 버전을 끄기 / 다시 켜기(`round_trip` 표시도 풀림) |
| `sbmig kb cases pin <case_id> block[:REASON]` / `sbmig kb cases unpin <case_id>` | 시도 없이 차단으로 고정 / 해제 |
| `sbmig kb stats`, `sbmig kb validate` | 숫자 / 파일 점검(문제가 있으면 exit 1) |
| `sbmig kb export <OUT.zip>` / `sbmig kb import <IN.zip>` | 다른 PC 로 옮기기(기본 병합, `--replace` 는 기존 것을 `.bak-*` 로) |
| `sbmig kb reindex [--dry-run]` | 옛 규칙의 기록을 재서명하고 케이스 수치와 실행 기록을 다시 셈 |

버전을 고정하는 명령은 없습니다. 나쁜 버전을 `retire` 하면 다음 순위가 쓰입니다.

---

## 3. 수정 스크립트의 실행 구조와 API

수정 스크립트는 `sbmig.script` 로만 돕니다. 정적 검사, `python -I` 자식 프로세스, 프로젝트 폴더로 제한된 도우미 `p`, 시간 제한과 프로세스 트리 종료입니다. 실수를 막는 가드이지 악의적 작성자를 막는 샌드박스가 아닙니다.

### 3.1 케이스에서 채점까지

```mermaid
sequenceDiagram
  participant L as BuildFixLoop (sbmig/loop/fixloop.py)
  participant K as FileKnowledgeBase / CaseStore
  participant F as LLMFixer (sbmig/fix/fixer.py)
  participant R as ScriptRunner (sbmig/script/runner.py)
  participant H as harness.py (python -I 자식)
  participant G as Workspace (git)
  participant M as Maven
  L->>K: match(cluster)
  K-->>L: pin, 힌트, best 버전
  alt 저장 스크립트가 없거나 실패
    L->>F: propose_script(ws, cluster, ctx)
    F-->>L: ScriptProposal (code, edits, analysis)
    L->>K: add_script (unverified)
  end
  L->>R: run(ws, code, errors)
  R->>R: check_script (정적 검사)
  R->>H: payload.json, script.timeout_seconds
  H->>H: def fix(p), FixHelper 로 파일 변경
  H-->>R: result.json (status, changed_files, log)
  R-->>L: ScriptRunResult
  L->>R: 같은 스크립트 한 번 더 (멱등성 검사)
  L->>L: 가드 (_framework_guard, edit_guard), _fill_versions
  L->>G: _commit (바뀐 경로만)
  L->>M: 다음 라운드 빌드
  M-->>L: BuildResult
  L->>L: _score (improved, partial, no_change, regressed, inconclusive)
  L->>G: 도움이 안 된 시도는 다음 시도 전에 되돌림
  L->>K: credit(case_id, version, result)
```

### 3.2 정적 검사

`sbmig/script/check.py` 의 `check_script` 가 실행할 수 없는 이유를 문장 목록으로 돌려줍니다. 빈 목록이면 실행합니다. 같은 문장이 LLM 피드백에도 쓰입니다.

| 검사 | 규칙 |
|---|---|
| 모양 | 모듈 수준 `def fix(p)` 하나, 위치 인자 정확히 하나 |
| import | `ALLOWED_IMPORTS`(`re`, `json`, `textwrap`, `fnmatch`, `posixpath`, `itertools`, `collections`, `functools`, `string`, `math`)와 `script.extra_allowed_imports`. `REFUSED_MODULES`(`os`, `sys`, `subprocess`, `socket`, `pathlib`, `importlib`, `shutil`, `ctypes`, `threading`, `multiprocessing`, `builtins`, `io`)는 설정으로도 안 됨 |
| 내장 이름 | `REFUSED_NAMES`: `open`, `exec`, `eval`, `compile`, `__import__`, `globals`, `locals`, `vars`, `getattr`, `setattr`, `delattr`, `input`, `breakpoint`, `help`, `memoryview` |
| 속성 | `_` 로 시작하는 속성, 허용 모듈을 거쳐 막힌 모듈에 닿는 속성(`REFUSED_ATTRIBUTES`) |
| 길이 | `script.max_code_chars`(기본 30000) |

### 3.3 자식 프로세스

- `ScriptRunner.run` 이 정적 검사를 다시 하고, 프로젝트 밖의 새 임시 폴더에 `fix_script.py` 와 `payload.json` 을 쓴 뒤 `<python> -I -X utf8 sbmig/script/harness.py <payload>` 를 자기 프로세스 그룹으로 실행합니다. 인터프리터는 `script.python`(비면 sbmig 를 돌리는 Python)입니다.
- 자식 환경에서는 이름에 KEY, TOKEN, SECRET, PASSW, CREDENTIAL, AUTH 가 든 변수와 `LLM_` 로 시작하는 변수를 뺍니다(`_child_env`).
- `harness.py` 는 허용 모듈을 먼저 불러온 뒤 최소한의 내장 이름과 검사하는 `__import__` 만 주고 `fix(p)` 를 부릅니다. sbmig 자체는 import 할 수 없습니다.
- 결과는 `result.json`(`status` `ok` / `error`, `changed_files`, `log`)이고, 로그와 바뀐 파일은 줄마다 flush 하는 저널에도 남아 시간 초과로 죽어도 읽을 수 있습니다.
- 실행기는 커밋하지 않습니다. 커밋과 되돌리기는 루프의 몫입니다. 상태는 `ScriptRunStatus` 의 `ok`, `error`, `timeout`, `rejected` 입니다.

### 3.4 도우미 API `p` (`sbmig/script/api.py`)

`p` 는 `FixHelper` 이고 `p.pom(...)` 은 `PomHelper` 를 돌려줍니다. 경로는 모두 프로젝트 기준 상대 경로이고 구분자는 `/` 입니다. 아래가 두 클래스의 공개 멤버 전부입니다.

| 멤버 | 하는 일 |
|---|---|
| `p.errors` | 이 케이스의 모든 오류 dict 목록(`file`, `line`, `column`, `message`, `symbol`, `location`, `kind`, `module`, `signature`, `signature_generic`, `artifact`). 프롬프트에 보이지 않은 것까지 |
| `p.files(glob="**/*")` | 맞는 파일의 정렬된 상대 경로. `.git/`, `node_modules/`, Maven 빌드 출력 제외 |
| `p.exists(path)` | 파일이나 폴더가 있는지 |
| `p.read(path)` | 감지한 인코딩으로 읽은 텍스트, 줄끝 `\n` |
| `p.write(path, text)` | 원래 인코딩, 줄끝, BOM 을 지켜 씀. 새 파일은 UTF-8. 바이트가 바뀌면 True |
| `p.replace(path, old, new, count=-1)` | 글자 그대로 치환, 횟수 반환 |
| `p.sub(path, pattern, repl, count=0, flags=0)` | `re.subn` 치환, 횟수 반환 |
| `p.create(path, text="")` | 새 파일. 있으면 `FileExistsError` |
| `p.delete(path)` | 파일이나 폴더 삭제. 없었으면 False |
| `p.move(src, dst)` | 파일이나 폴더 이동. `dst` 가 있으면 `FileExistsError` |
| `p.pom(path="pom.xml")` | pom 편집기(서식과 주석 유지, `save()` 전에는 쓰지 않음) |
| `p.log(msg)` | 로그 줄. 시도와 함께 KB 에 남음(`script.log_lines` 200 줄까지). `print` 도 로그로 감 |
| `add_dependency(g, a, version=None, scope=None, type=None, classifier=None)` | `<dependencies>` 에 추가, 있으면 주어진 필드 채움 |
| `add_managed_dependency(g, a, version=None, scope=None, type=None, classifier=None)` | `<dependencyManagement>` 에 추가 |
| `remove_dependency(g, a)` / `remove_managed_dependency(g, a)` | 직접 선언 / 관리 선언 삭제 |
| `set_dependency_version(g, a, version)` | 직접, 관리 선언의 버전 변경. `${property}` 면 그 속성 값. None 이면 `<version>` 삭제 |
| `add_exclusion(g, a, ex_g, ex_a)` | g:a 의 모든 선언에 `<exclusion>` |
| `set_property(key, value)` / `remove_property(key)` / `get_property(key)` | `<properties>` 값 쓰기 / 지우기 / 읽기 |
| `set_plugin_version(g, a, version)` | build 와 pluginManagement 의 플러그인 버전. g 가 빈 값이면 `org.apache.maven.plugins` |
| `has_dependency(g, a)` | 선언돼 있는지 |
| `dependencies(managed=False)` | 선언 목록(dict: group_id, artifact_id, version, scope, type, classifier, optional) |
| `text()` | 저장될 pom 텍스트 |
| `save()` | 파일에 씀. 쓰기 직전에 경로 규칙을 다시 검사 |

같은 표가 프롬프트에도 들어갑니다(`helper_api_doc`, `_API_ROWS`). API 를 바꾸면 이 표와 `docs/INTERFACES.md` 의 "Script contract (S)" 를 함께 고칩니다.

### 3.5 스크립트가 할 수 없는 것

- 절대 경로, 드라이브 문자, 프로젝트를 벗어나는 `..`, `.git/` 아래, `target/` 같은 빌드 출력 쓰기, 실제 위치가 프로젝트 밖인 심볼릭 링크. 모두 `PathRefused` 이고 잡아도 실패로 보고됩니다.
- `.mvn/` 폴더 아래 쓰기. 이 실행의 빌드는 프로젝트의 `.mvn/` 과 프로젝트 안의 Maven settings 파일을 읽지 않으므로 거기를 고쳐도 빌드가 달라지지 않습니다. 읽기는 됩니다. `<edits>` 답도 같습니다.
- 네트워크, 다른 프로세스, 다른 코드 실행, 파일 직접 열기.
- 루프의 가드가 커밋 전에 막는 것: 범위를 줄인 실행의 프레임워크 선언과 `<parent>` 변경(`_framework_guard`), 전환 프로젝트의 옮긴 클래스 삭제, 취약점 조치에서 목록 밖 경로와 삭제(`_edit_guard_rejected`, 저널 `edit_guard`).

### 3.6 시간 제한과 종료

`script.timeout_seconds`(기본 60)을 넘으면 프로세스 트리째 죽입니다. POSIX 는 프로세스 그룹, Windows 는 `taskkill /T /F` 입니다. 상태는 `timeout` 이고, 그때까지 저널에 남은 바뀐 파일은 루프가 버립니다. 웹 서버나 인터프리터가 끝날 때도 등록된 자식을 함께 죽입니다.

### 3.7 스크립트 대신 편집

- LLM 답의 `<edits>`(JSON 목록: `replace`, `write`, `create`, `delete`, `move`, `pom`)는 `sbmig/script/edits.py` 가 리터럴만 든 `def fix(p)` 로 합성해(`edits_script`) 같은 러너로 돕니다. 편집도 같은 경로 규칙과 시간 제한을 받습니다.
- 새 스크립트 답(`llm-new`)은 편집을 바로 적용하고 `<script>` 는 KB 에 `unverified` 로 저장합니다. 한쪽이 안 먹으면 같은 답의 다른 쪽을 적용합니다.
- `<no_script>` 와 `<edits>` 만 온 답은 이 프로젝트에만 맞는 수정입니다(출처 `llm-edit`). 스크립트로 저장하지 않고, 케이스마다 `script.max_edit_tries_per_case`(기본 4)번까지입니다.

### 3.8 커밋, 채점, 되돌리기

- 커밋은 `BuildFixLoop._commit` 이 스크립트나 편집이 보고한 경로만 넣습니다. 메시지는 `fix(script:<case>:v<N> <mode>): <cluster>`, `fix(edits:<case> <source>): <cluster>`, 사전 시도는 `fix(<source>): <cluster>` 입니다.
- 커밋 전에 LLM 이 버전을 비워 둔 의존성은 `_fill_versions` 가 채웁니다(부모 체인이 관리하면 버전 없음, 아니면 as-is 빌드의 버전).
- 채점은 다음 빌드 뒤 `BuildFixLoop._score` 가 합니다. 오류는 (위치, 서명)으로 비교합니다.

| 결과 | 조건 | 뒤처리 | KB |
|---|---|---|---|
| `build_ok` | 빌드 성공 | 유지 | 성공 |
| `improved` | 대상 오류가 모두 사라지고 빌드가 그 단계까지 감 | 유지 | 성공 |
| `partial` | 일부만 사라짐, 손댄 파일에 새 오류 없음 | 케이스의 다음 시도 전에 되돌림(마지막 시도면 남김) | 실적 없음 |
| `no_change` | 그대로 | 되돌림 | 실패 |
| `regressed`, `reverted` | 손댄 파일에 새 오류, 오류 수가 `loop.regression_ratio`(1.5)배 초과, pom 수정 뒤 구조적 오류 | `loop.revert_on_regression` 이면 되돌림 | 실패 |
| `inconclusive` | 빌드가 판단하지 못함(시간 초과 등) | 루프 끝에 마지막 시도면 되돌림 | 실적 없음 |
| `apply_failed` | 적용 실패, 가드에 걸림 | 커밋 안 한 변경 버림 | 실패 |

- 되돌리기: 개선되지 않은 시도는 그 케이스의 다음 시도 전에 `BuildFixLoop._rollback_previous` 가 되돌립니다(HEAD 면 reset, 아니면 `git revert`). 루프가 끝날 때 마지막 시도가 `no_change` / `inconclusive` 면 `BuildFixLoop._rollback_unhelpful` 이 되돌립니다(저널 `script_rollback`).
- 다른 케이스의 수정을 되돌려 그 오류를 되살린 스크립트는 `round_trip` 으로 표시되어 LLM 없이는 다시 쓰지 않습니다(`loop.trade_back`, 기본 `observe`).

---

## 4. KB 수명 주기와 매칭

### 4.1 케이스와 스크립트 버전의 수명 주기

```mermaid
stateDiagram-v2
  state "케이스 없음" as NoCase
  state "케이스 (case.json)" as Case
  state "unverified" as Unv
  state "proven" as Prov
  state "retired" as Ret
  state "round_trip (재사용 안 함)" as Trip
  state "non_idempotent (재사용 안 함)" as NonIdem
  state "옛 id 는 aliases 로" as Moved
  [*] --> NoCase
  NoCase --> Case: record_run 이 L2 있는 항목을 씀
  NoCase --> Unv: LLM 답의 script 를 add_script
  Case --> Unv: add_script (신규 또는 보강, parent 기록)
  Unv --> Unv: credit 실패 또는 만든 프로젝트에서 성공
  Unv --> Prov: 만든 프로젝트가 아닌 곳에서 성공
  Prov --> Prov: credit 성공 또는 실패
  Unv --> NonIdem: 두 번째 실행이 또 바꿈
  Unv --> Trip: 다른 케이스의 수정을 되돌림
  Prov --> Trip: 다른 케이스의 수정을 되돌림
  Trip --> Unv: 표시 해제, 원래 unverified (다시 성공 또는 activate)
  Trip --> Prov: 표시 해제, 원래 proven (다시 성공 또는 activate)
  Unv --> Ret: kb cases retire
  Prov --> Ret: kb cases retire
  Ret --> Unv: activate (다른 곳 해결 이력 없음)
  Ret --> Prov: activate (다른 곳 해결 이력 있음)
  Case --> Moved: 재서명으로 L2 가 바뀜
  Moved --> Case: 새 case_id 폴더로 이동
```

- 케이스는 L2 서명 하나입니다. 폴더 이름은 `sha1(L2)[:10]`(`case_id_for`, `sbmig/errors/common.py`)입니다.
- 버전 상태(`status`): `unverified`(저장할 때), `proven`(만든 프로젝트가 아닌 곳에서 해결했을 때), `retired`(사람이 끔). `non_idempotent` 와 `round_trip` 은 상태가 아니라 재사용을 막는 표시입니다. `round_trip` 은 같은 코드가 다시 성공하거나 `activate` 로 풀리고, `non_idempotent` 는 풀리지 않습니다. 성공은 `improved` / `build_ok`, 실패는 `no_change`, `regressed`, `reverted`, `apply_failed`, `blocked`, `round_trip` 입니다. `partial` / `inconclusive` 는 `last_result` 만 바꿉니다(`CaseStore.credit`).
- 보강(augment)은 이번 실행의 마지막 스크립트를 바탕으로 한 **완전한** 새 버전이고 `parent` 에 바탕 버전을 적습니다.
- 사람의 고정: `case.json` 의 `pin`(`block[:<reason>]`)이 있으면 스크립트도 LLM 도 시도하지 않고 차단합니다.

### 4.2 범위

버전(`CaseScript.scope`)과 실행 기록(`ScriptRun.scope`)은 만든 실행의 범위를 남깁니다(`sbmig/errors/cases.py`).

| 범위 | 어떤 실행 |
|---|---|
| `full` (빈 값도 같음) | 보통 이관, 사내 규정 전환 |
| `jdk-jakarta` | `reduced` 이고 수정 루프를 켠 실행 |
| `fw-upgrade` | 업그레이드를 적용한 실행 |
| `eol-completion` | 지원 종료 라이브러리 마무리(`sbmig/loop/completion.py`, 케이스 id 는 `eol-` 로 시작해 빌드 오류 매칭에 나오지 않음) |

- 순위는 범위가 같은 버전이 먼저입니다. 다른 범위의 버전은 같은 범위 버전이 없을 때만, 실행당 하나까지 돌립니다.
- 성공 / 실패 수, `last_failure`, `proven` 은 버전 자기 범위의 실행만 셉니다. 다른 범위의 실행은 `runs[]` 에만 남습니다.
- 범위를 줄인 실행의 가드가 다른 범위 버전을 되돌리면 `out_of_scope` 로 기록하고 실패로 세지 않습니다.

### 4.3 서명 규칙이 바뀔 때: 재서명과 별칭

- `SIGNATURE_VERSION`(지금 2, `sbmig/build/signatures.py`)이 서명 규칙의 이름입니다. L2 가 달라지는 규칙을 고치면 버전을 올리고 `SIGNATURE_CHANGES` 에 바뀐 오류 분류를 적습니다.
- 재서명(`sbmig/errors/resign.py`, `CaseStore.resign`)은 바뀐 분류의 항목만 저장된 서명 사실로 다시 계산합니다. L2 가 달라진 항목은 새 `case_id` 를 받고 옛 id 는 항목의 `was` 에 남습니다.
- 케이스 폴더는 항목을 따라갑니다. 모두 한 곳으로 가면 폴더째 옮기고 옛 id 를 `aliases` 에 둡니다. 갈라지면 스크립트는 그것을 돌린 항목을 따릅니다. `pin` 도 함께 갑니다.
- 도는 때: `sbmig kb reindex`, 프로세스의 첫 `match` 에서 `kb.json` 이 옛 규칙일 때, `record_run` 뒤 옛 규칙의 줄이 남았을 때. 실패해도 실행은 멈추지 않습니다(WARNING 한 줄). 옮길 자리를 다른 서명이 차지한 케이스는 `kb.json` 의 `skipped` 에 남습니다.
- `credit` 과 `add_script` 가 옮겨 간 id 를 받으면 `aliases` 를 따라 지금 케이스에 기록합니다. `sbmig kb cases show | pin | unpin` 도 옛 id 를 받습니다.

### 4.4 매칭: 빌드 오류에서 실행할 시도까지

```mermaid
flowchart TD
  L["Maven 로그"] --> P["로그 파서, fill_signatures (sbmig/build/signatures.py)"]
  P --> S["L1 = signature (구체), L2 = signature_generic (일반)"]
  S --> RF["refine_signature: 포괄 L2 세분 (sbmig/triage/cluster.py)"]
  RF --> CL["cluster_errors: 케이스로 묶기, 근본 원인 먼저"]
  CL --> ID["case_id_for: sha1(L2) 앞 10자"]
  ID --> PT{"LLM 없는 사전 시도가 맞나 (_pre_tries)"}
  PT -->|"예"| PRE["sbmig-version, sbmig-resources, sbmig-bundled, sbmig-jakarta"]
  PT -->|"아니오"| M["FileKnowledgeBase.match"]
  M --> G{"정확 일치 보호: CaseStore.same_case"}
  G -->|"저장된 L2 가 다름"| NEW0["그 케이스는 없는 것으로 봄"]
  G -->|"같음"| PIN{"pin 이 있나"}
  PIN -->|"block"| BLK["BLOCKED (사람이 고정)"]
  PIN -->|"없음"| PS["plan_script_step (sbmig/triage/scripts.py)"]
  NEW0 --> PS
  PS --> RE{"재사용할 버전이 남았나 (script.reuse, reuse_versions)"}
  RE -->|"예"| REUSE["kb-script: CaseStore.best 순서, LLM 0회"]
  RE -->|"아니오"| CAP{"LLM 요청이 max_llm_tries_per_case 미만인가"}
  CAP -->|"아니오"| BR["BLOCKED repeated_failure"]
  CAP -->|"예"| AUG{"이번 실행의 스크립트가 있고 보강이 max_augments_per_case 미만인가"}
  AUG -->|"예"| A["llm-augment: 완전한 새 버전"]
  AUG -->|"아니오"| N["llm-new: edits 적용, script 저장"]
```

| 단계 | 함수와 파일 | 규칙과 한도 |
|---|---|---|
| 서명 | `fill_signatures`, `signature_for` (`sbmig/build/signatures.py`) | L2 에는 경로, 줄, 버전, 숫자, 모듈 이름을 넣지 않음. 리액터 artifactId 는 `<module>` 로 가림(`set_reactor_modules`). 라이브러리 타입의 멤버는 타입까지 키 |
| 세분 | `refine_signature` (`sbmig/triage/cluster.py`) | 둘째 칸이 `build` / `other` 인 포괄 L2 를 원문 첫 줄로 나눔 |
| 묶기 | `cluster_errors` | 같은 L2 의 오류는 파일이 여럿이어도 한 케이스. 한 라운드에서 손대는 케이스는 `loop.max_clusters_per_iteration`(8)개까지 |
| 케이스 id | `case_id_for` (`sbmig/errors/common.py`) | `sha1(L2)[:10]`. L2 가 없으면 `sha1(kind\|file\|L1)[:10]` |
| 사전 시도 | `BuildFixLoop._pre_tries` | 사다리로 세지 않고 저장하지 않음 |
| 조회 | `FileKnowledgeBase.match` | 찾지 못한 id 는 건너뜀. 실패해도 예외 없음 |
| 정확 일치 보호 | `CaseStore.same_case` | 10자리가 겹쳤거나 손으로 고친 `case.json` 은 재사용도 기록도 하지 않음(`case id <id> is held by another signature`) |
| 순위 | `CaseStore.best`, `stored_best`, `stored_next` | (범위가 같은지, `proven` 인지, 버전 번호) 큰 순. `retired`, `non_idempotent`, `round_trip`, 코드 없는 버전 제외 |
| 재사용 | `plan_script_step` | 위치 집합마다 `script.reuse_versions`(1)개. 새 위치에서는 이번 실행에서 다른 위치를 해결한 버전을 먼저 다시 실행 |
| 보강 | 같음 | 케이스마다 `script.max_augments_per_case`(15)번 |
| 신규와 차단 | 같음 | 신규 + 보강이 `script.max_llm_tries_per_case`(20)에 닿으면 `repeated_failure`. 모든 위치를 합치면 그 2배까지. 거절은 `script.max_declines_per_case`(1)번 뒤 차단 |
| 프로젝트 밖 원인 | `classify_blocked` (`sbmig/triage/blocked.py`) | `loop.blocked_policy.<사유>` 만큼만 LLM 시도(예: `external_javax_api` 2, `repository_unreachable` 0) |
| 실행 전체 한도 | `loop.max_llm_calls` | 0 은 제한 없음, 양수는 그 횟수, -1 은 LLM 없이 저장 스크립트만 |

---

## 5. 프롬프트

모든 호출은 `make_llm_client(cfg)`(`sbmig/fix/client.py`)가 만든 클라이언트 하나를 지납니다. `llm.record_dir` 가 있으면 호출마다 `llm-NNNN.json` 으로 기록합니다. 요청의 `role` 은 게이트웨이가 목적을 구분하는 값이고, agent 게이트웨이(`llm.gateway: agent`)에서는 `params.role` 에 모델 이름(`llm.model` 또는 `llm.escalation_model`)이 들어갑니다.

### 5.1 상황별 호출 표

| 상황 | system 프롬프트 | user 메시지를 만드는 함수 | 넣는 것 | 기대하는 답 | 켜는 설정 | role / 모델 |
|---|---|---|---|---|---|---|
| 빌드 오류 케이스의 새 스크립트 | `sbmig/fix/prompts/script_system_v1.md`(scope `full`) | `LLMFixer.build_script_messages` + `ContextPacker.pack_script`, 틀 `script_user_v1.md.j2` | 케이스 머리말, 재구성 사실, 오류, pom 발췌, 버전 사실, 권고, KB 힌트, 앞선 시도, 노트, 소스 발췌 | `<analysis>`, `<solution>`, `<edits>`, `<changes>`, `<script>` 또는 `<no_script>`, 필요하면 `<verify>`, `<blocked>` | 수정 루프(`loop.phases.verify`), `loop.max_llm_calls` | `fix` / `llm.model` |
| 같은 케이스의 보강 | 같음 | 같은 함수, mode `augment` | 위에 더해 바탕 스크립트와 그 결과 | 바탕을 대체하는 완전한 `<script>` | `script.max_augments_per_case` | `fix` / `llm.model` |
| 케이스 세션 이어가기 | 보내지 않음(세션이 기억) | `LLMFixer.build_thread_turn` | 바뀐 절만(`THREAD_TURN_KEYS`) | 보강과 같음 | `llm.case_thread`(기본 false), 거절되면 `llm.thread_fallback_full` | 바탕과 같은 모델일 때만 |
| 문맥 라운드 | 앞 대화 그대로 | `LLMFixer.serve_context` + `_follow_up` | 요청한 파일, grep 결과 | 쓸 수 있는 답 | `llm.max_context_rounds`(2) | 같은 role |
| 피드백 라운드 | 앞 대화 그대로 | `LLMFixer.script_feedback_message` + `_follow_up` | 정적 검사 문장, 읽지 못한 편집, 잘린 답 | 고친 답 | 한 번 | 같은 role |
| 더 센 모델 | 같은 프롬프트 | 같음 | 같음 | 같음 | 케이스의 세 번째 LLM 요청부터, 또는 정체 단계가 `loop.stall_limit`(2) 이상 | `fix_escalation` / `llm.escalation_model`(비면 `llm.model`) |
| 범위를 줄인 실행의 수정 | 같은 파일의 scope `jdk-jakarta` 소개와 규칙 | 같음. `Project after the restructure` 대신 `Scope of this run`(`FixContext.scope_facts`) | 프레임워크 근거마다 버전을 바꾸지 말라는 줄, 부모 체인 버전 사실 | 같음 | `framework.fix_loop: true` | `fix` |
| 업그레이드한 실행의 수정 | 같은 파일의 scope `jdk-jakarta` 업그레이드 문장(`upgrade_of`) | 같음 | 업그레이드한 두 버전, 부모 체인 사실 | 같음 | `upgrade.fix_loop` | `fix` |
| 운영자 확인 안내 | `sbmig/fix/prompts/verify_system_v1.md` | `LLMFixer.build_verify_messages` | 프로젝트, 케이스 오류, 의존성 변경, 해결 방법, 적용한 diff | `<verify>` 줄만 | 메이저 변경이 `<verify>` 없이 적용됐을 때, `libraries.verify_guide_llm` | `verify_guide` / 케이스와 같은 모델 |
| 구조 검토 | `sbmig/review/prompts/review_v1.md` | `collect_review_input(...).render()` (`sbmig/review/inputs.py`) | 재구성한 pom 전부, 재구성 메모, 부모 체인 사실, 인코딩, 필터링 리소스 | `<review>` JSON(critical / warning), critical 은 `<edits>` | `review.enabled`, `review.fix_critical`, `review.ask_script`. 범위 `jdk-jakarta` 실행은 단계가 없음 | `structure_review` / `llm.model` |
| 구조 검토 다시 묻기 | 앞 대화 그대로 | `RETRY_MESSAGE`, `EDITS_RETRY_MESSAGE`, `APPLY_RETRY_MESSAGE` | 읽지 못한 이유, 적용 실패 이유 | 같은 형식 | 답이 안 읽힐 때 한 번, 적용이 실패할 때 한 번 | 같음 |
| 전환의 프레임워크 클래스 옮겨 쓰기 | `sbmig/port/prompts/port_system_v1.md` | `build_messages` (`sbmig/port/ask.py`), 첫 줄 `port: <클래스>` 또는 `adapt: <클래스>` | 클래스 소스, 프레임워크 타입의 공개 시그니처, Bean 정의의 이름과 개수, 가리키는 다른 소스 | `<file>`, `<assumptions>`, `<registration>` 또는 `<blocked>` | `convert.port`, `convert.port_max_classes`, `convert.port_max_source_kb`, 클래스마다 두 번까지 | `port` / `llm.model` |
| 지원 종료 라이브러리 마무리 | 스크립트 프롬프트(scope `full`) | `CompletionLoop` 가 `LLMFixer.propose_script` 호출, 마무리 안내와 노트 절(`note_section`) | 남은 흔적 행, `knowledge/notes/spring-cloud.md` 의 마무리 절 | 스크립트 또는 편집, 바꿀 것이 없으면 `<blocked>` | `completion.enabled`, `completion.max_llm_tries`(2) | `fix` |
| 취약점 조치 후보의 빌드 오류 | 스크립트 프롬프트. 흐름 `remediation` 은 scope `remediation` 문장 | `run_fix_loop` (`sbmig/remediations/fixer.py`)가 `BuildFixLoop` 로 `propose_script` | 올린 버전(`plan_notes`), pom 을 고치지 말라는 규칙 | 소스 편집 | `remediation.fix_loop`, `remediation.fix_loop_max_iterations`(10) | `fix` |
| 계획 조언 | 코드 안 문장 "You are a senior Java/Spring migration planner. …" | `_advisor_prompt` (`sbmig/plan/planner.py`) | 프로필 요약, 규칙 기반 계획, 더할 수 있는 레시피 목록 | JSON(더할 레시피, 우려) | `plan.advisor: llm`(기본 `none`). 범위 `jdk-jakarta` 계획은 바꾸지 않음 | `plan_advisor` / `llm.recipe_model` |
| 게이트웨이 확인 | "You are a helpful assistant."(`--no-system` 이면 없음) | `probe_messages`, `probe_llm` (`sbmig/fix/company.py`), `PROBE_PROMPT` | "Reply with the single word: pong" | 아무 답 | `sbmig llm-probe`, 플릿 preflight | `other`(company provider 는 실제 실행과 같은 본문을 직접 한 번 보냄) |

### 5.2 스크립트 프롬프트의 네 가지 문장

`load_script_prompts`(`sbmig/fix/fixer.py`)가 같은 `script_system_v1.md` 를 Jinja2 로 채웁니다. `LLMFixer.script_prompts(scope, upgrade)` 가 무엇을 쓸지 정하고, scope 는 `BuildFixLoop._prompt_scope` 가 줍니다.

| scope | 언제 | 다른 점 |
|---|---|---|
| `full` | 보통 이관, 전환, 라이브러리 마무리, 이어지는 조치 | 목표 Boot 와 회사 부모 규칙, 버전 사실 `new parent chain` 다음 `target Boot BOM` |
| `jdk-jakarta` | `reduced` 이고 `framework.fix_loop: true` | Java 21 과 jakarta 만, 프레임워크 버전과 `<parent>` 를 바꾸지 말라는 규칙, 버전 사실은 `parent chain` |
| `jdk-jakarta` + upgrade | 업그레이드를 적용한 실행 | 업그레이드 뒤의 부모 체인, 업그레이드한 버전 |
| `remediation` | 흐름 `remediation` 의 조치 수정 루프 | pom 수정과 파일 생성, 삭제, 이동 API 줄을 빼고 `<verify>` 를 받지 않음 |

### 5.3 보내기 전에 가리는 것

- `LLMFixer._call` 은 모든 메시지를 `mask_text`(`sbmig/fix/prompt_mask.py`)로 거릅니다(URL 안의 비밀번호, Oracle thin 주소의 비밀번호). 운영자 확인 안내의 diff 는 `mask_diff` 를 지납니다.
- 옮겨 쓰기는 소스에 가릴 값이 있으면 그 클래스를 아예 묻지 않습니다(`not-asked-masked`).
- 가림 토큰을 트리에 쓰려는 시도는 커밋 전에 받지 않습니다(`BuildFixLoop._mask_token_rejected`).
- 답의 `<analysis>`, `<solution>`, `<changes>` 는 `describe_language`(`sbmig/script/notes.py`)가 정한 언어로 쓰게 합니다. `report.language: ko` 면 한국어입니다.

### 5.4 LLM 을 부르는 코드 자리

| 파일 | 함수 |
|---|---|
| `sbmig/fix/fixer.py` | `LLMFixer.propose_script`, `LLMFixer.verify_guide` (둘 다 `LLMFixer._call` 을 거침) |
| `sbmig/review/reviewer.py` | `StructureReviewer._call` (`_ask`, `_apply_retry` 에서) |
| `sbmig/port/ask.py` | `ask` (`sbmig/loop/port_step.py` 의 `run_port` 에서) |
| `sbmig/plan/planner.py` | `advise_plan` |
| `sbmig/fix/company.py` | `probe_llm` |
| `sbmig/loop/fixloop.py` | `BuildFixLoop` 가 `fixer.propose_script`, `fixer.verify_guide` 를 호출(보통 이관, 프레임워크 실행, `CompletionLoop`, `run_fix_loop`) |

새 호출을 더하면 이 표와 5.1 표, `agent-doc/05-llm-gateway-and-prompts.md` 를 함께 고칩니다. 플러그인 접점(`LLMRequest` / `LLMResponse`, `FixerLike.propose_script`)은 바꾸지 않습니다.
