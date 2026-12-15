# 사내 프레임워크 프로젝트의 사내 규정 전환 (처리 방법 `convert`)

> 다루는 것: 사내 프레임워크 프로젝트를 Spring Boot 프로젝트로 새로 만드는 처리 방법. 고르는 곳, 하는 일, 이름의 출처, 설정 키, 실행에 남는 것, 멈추는 경우, 옮기지 않는 것, 증상, 고칠 자리.
> 언제 읽나: 플래그에 `framework-converted`, `convert-forced`, `aborted:convert-unavailable`, `aborted:convert-failed` 가 있을 때, 전환을 골랐는데 전환되지 않았을 때, 전환한 프로젝트가 빌드되지 않거나 화면이 404를 받을 때.
> 함께 읽을 파일: [13-framework-projects.md](13-framework-projects.md)(첫 번째 방법과 프레임워크 찾기), [06-company-rules-restructure.md](06-company-rules-restructure.md)(전환 뒤의 구조 정리), [03-run-debug-and-logs.md](03-run-debug-and-logs.md), [07-config-and-knowledge.md](07-config-and-knowledge.md)

전환 규칙 전체는 `docs/FW-CONVERT.md` 에 있고, 이 파일은 진단에 필요한 것만 쓴다. 프레임워크의 실제 이름은 저장소에 쓰지
않는다(예시는 `Example`, `com.example`).

## 1. 두 가지 처리 방법과 누가 고르나

| 값 | 화면 이름 | 하는 일 |
|---|---|---|
| `reduced` | 「JDK 21, Jakarta만 적용」 | 프레임워크를 그대로 두고 JDK 21 과 jakarta 만 적용한다([13](13-framework-projects.md)) |
| `convert` | 「사내 규정으로 전환」 | 프로젝트를 Spring Boot 프로젝트(부모 pom + boot / domain / service / store 모듈)로 새로 만들고, 그 결과를 보통 프로젝트처럼 끝까지 이관한다 |

정하는 곳은 셋이고 앞의 것이 이긴다.

1. 화면: 올리기 카드의 「<이름> 프레임워크 프로젝트인가요?」에 예를 고르면 나오는 「<이름> 프레임워크 프로젝트 처리 방법」. 아니요나 무응답이면 값을 보내지 않는다. 질문은 `framework.artifacts` 가 있고 `framework.scope: jdk-jakarta` 이며 전환(`convert.enabled` 와 프레임워크 이름)이나 업그레이드를 쓸 수 있을 때만 보이고(`GET /api/configs` 의 `framework` 안 `convert_available`, `upgrade_available`), 취약점 해결 흐름에서는 숨는다. 값은 `POST /api/runs?framework_mode=`, Job 모드에서는 `SBMIG_FRAMEWORK_MODE` 와 Worker 의 `--framework-mode` 로 간다.
2. CLI: `sbmig run <프로젝트> --framework-mode reduced|upgrade|convert`. 빈 값은 주지 않은 것과 같다.
3. 서버 기본값: `framework.mode`(기본 `upgrade`, [16](16-framework-upgrade.md)). 그 방법을 쓸 수 없는 서버라면 아무것도 고르지 않은 업로드는 `reduced` 로 처리한다.

`convert` 는 흐름 `full` 에서만 뜻이 있다. 고른 값은 `report.json` 과 저널의 `framework_mode` 에 남는다.

## 2. 전환이 하는 일 (접수 단계)

전환은 접수(intake)에서 돈다. as-is 스냅숏 커밋 바로 뒤, 빌드 도구 검사 전이다. 코드는 `sbmig/loop/orchestrator.py`
`_intake_convert`, 도우미는 `sbmig/loop/convert.py`, 변환기는 `sbmig/fwconvert/pipeline.py` `convert_project` 다.

1. 쓸 수 있는지 본다: `convert.enabled`, 프레임워크 이름(`framework.name` 또는 아티팩트에서 만든 이름), 이름의 출처(3절). 안 되면 멈춘다(6절).
2. `convert.versions` 에서 값이 빈 좌표는 저장소에서 최신 정식 릴리스를 찾는다. 못 찾으면 멈춘다.
3. 규칙을 읽는다: `knowledge/fwconvert/rules.yml` 에 `convert.rules` 와 이름 설정을 덧씌운다.
4. 변환기를 실행한다. 원본은 읽기만 하고 결과는 `out/<run id>/convert/out/` 에 쓴다. 순서: 파일 분류 → 이름 → SQL 파일을 mapper 로 → 서비스 XML 을 클래스로 → 화면이 부르는 주소 → Java 생성 → DB 연결 정보 → 뼈대(pom, 애플리케이션 클래스, `application.yml`) → 화면 복사와 JSP·ajax 주소 고치기 → 화면 컨트롤러 → 경계 검사.
5. 서비스 XML 도 SQL 파일도 없는 트리는 `convert.force` 에 따라 전환하거나 올린 그대로 두고 `reduced` 처럼 계속한다(아래 「프레임워크 파일이 없는 트리」).
6. 전환했으면 원본 web.xml 의 선언을 모은 뒤(7절) 작업 트리를 생성한 프로젝트로 바꾼다. as-is 는 첫 커밋에 남는다. 그리고 커밋 `convert: generated Spring Boot project` 를 만든다.

그 뒤는 보통 이관이다. 분석은 모듈이 여럿인 Spring Boot 프로젝트(`SPRING_BOOT`)를 보고, 계획은 `transform.rewrite`(jdk21 +
Spring Boot 4) → `restructure.boot_pom`([06](06-company-rules-restructure.md)) →
`restructure.review` → `verify.build` 와 수정 루프 → 마무리 → 이어지는 취약점 조치다. 트리에 프레임워크가 없으므로 범위
`jdk-jakarta` 도 프레임워크 플래그도 붙지 않는다. 생성한 프로젝트에 루트 pom 이 있으므로 접수가 루트 pom 을 따로 만들지 않는다.

### 프레임워크 파일이 없는 트리 (`convert.force`)

팀이 프레임워크를 자기 방식으로 써서 서비스 XML 도 SQL 파일도 없는 프로젝트가 있다. 이때는 고른 실행인지를 본다. 처리 방법을
이번 실행에 직접 줬으면(화면 선택, `--framework-mode convert`) 고른 실행이고, 서버 기본값으로만 전환이 정해졌으면 아니다.

| 설정 값 | 고른 실행 | 서버 기본값으로 된 실행 |
|---|---|---|
| `chosen`(기본) | 전환한다 | 올린 그대로 둔다 |
| `always` | 전환한다 | 전환한다 |
| `never` | 올린 그대로 둔다 | 올린 그대로 둔다 |

결과에는 뼈대, 모듈 네 개, 화면 파일, 원래 있던 MyBatis mapper, 원본 코드 옮기기(7절)가 가져온 것만 있고 서비스 정의로 만든
코드는 없다. 그래서 원본 코드 옮기기가 꺼져 있거나 옮길 Java 소스와 화면 파일이 없으면 전환하지 않는다. LLM 재작성 단계([21](21-framework-port.md))는 그대로 돈다.

코드 변경 화면(`codediff/`)과 `changes.patch` 는 전환 커밋이 기준이라 그 뒤 이관이 바꾼 것만 보인다(비어 있어도 정상일 수 있다).

## 3. 이름은 어디서 오나

- 업로드 맨 위에 `pom.xml` 파일이 있으면 그 루트 pom 을, 없으면 프로젝트의 최상위 pom 을 읽는다. 최상위 pom 은 어느 pom 도 모듈로 넣지 않은 pom 이다. 하나면 그것, 여럿이면 다른 pom 을 모듈로 묶는 pom 이 딱 하나일 때 그것이다(회사 형태 `APP` / `DB` / `DEV` / `STATIC` 에서는 `APP/pom.xml`. 코드 `sbmig/loop/convert.py` 의 `read_names`, `sbmig/analyze/aggregator.py` 의 `top_poms`).
- 읽은 pom 의 groupId 값(없으면 `<parent>` 의 값)과 artifactId 값을 패키지와 프로젝트 이름으로 쓸 수 있으면 그것을 쓴다. 프로젝트 이름은 artifactId 의 camelCase(`my-shop` → `myShop`, `Project` 를 붙이지 않음), 모듈은 `myShop-boot` / `myShop-domain` / `myShop-service` / `myShop-store`, 패키지는 `<groupId>.myShop`, 생성 pom 의 groupId 는 그 groupId 다. 이때 `convert.package_root`, `convert.domains`, `convert.default_domain` 은 쓰지 않는다.
- 루트 pom 도 최상위 pom 도 이름을 주지 못하면 `convert.package_root` 와 실행의 프로젝트 이름(웹에서 입력한 이름, CLI 는 폴더 이름)을 쓴다. 이름에서 `naming.name_prefixes` 의 접두사(`sample-`, `demo-` …와 `convert.name_prefixes`)를 떼고 `Project` 를 붙이며, 이름이 `<코드>-` 로 시작하고 그 코드가 `convert.domains` 에 있으면 도메인으로 넣는다. `convert.package_root` 도 비어 있으면 멈춘다.

## 4. 설정 키 (`convert`)

| 키 | 기본 | 뜻 |
|---|---|---|
| `convert.enabled` | `true` | 끄면 이 방법을 쓸 수 없고 화면에 선택도 나오지 않는다 |
| `convert.force` | `chosen` | 프레임워크 파일이 없는 트리를 전환할지(2절 표). 다른 값은 설정을 읽을 때 거부한다 |
| `convert.package_root` | `""` | pom 에서 이름을 얻지 못한 프로젝트의 패키지 앞부분 |
| `convert.domains` | `[]` | 그런 프로젝트에서 프로젝트 이름 앞의 도메인 코드 |
| `convert.default_domain` | `""` | 위에 맞는 코드가 없을 때의 도메인. 비우면 패키지에 도메인을 넣지 않는다 |
| `convert.name_prefixes` | `[]` | 프로젝트 이름에서 더 떼어 낼 접두사 |
| `convert.group_id` | `""` | 그런 프로젝트의 생성 pom groupId |
| `convert.version` | `"1.0.0"` | 생성 pom 의 version |
| `convert.versions` | MyBatis starter 하나, 값 `""` | 부모 pom 이 관리하지 않아 버전을 적어야 하는 의존성. 빈 값은 저장소의 최신 릴리스 |
| `convert.jdbc_drivers` | 벤더별 드라이버 좌표 | 찾은 DB 의 드라이버. 없는 벤더는 `[DATASOURCE_DRIVER]` |
| `convert.rules` | `{}` | `knowledge/fwconvert/rules.yml` 에 덧씌울 회사 값(`docs/FW-CONVERT.md` 1절) |
| `convert.carry_own` | `true` | 원본의 클래스, 라이브러리, Bean 설정 XML, properties, 클래스패스 파일을 옮긴다(7절). `false` 면 이 기능 전과 같은 결과 |
| `convert.framework_packages` | `[]` | 프레임워크 클래스의 패키지 앞부분(프레임워크 jar 를 못 읽을 때만) |
| `framework.mode` | `upgrade` | 화면·CLI 가 고르지 않았을 때의 처리 방법(쓸 수 없는 서버에서는 `reduced`) |

회사 값은 회사 `config/artifacts.yml` 에 적고 이미지를 다시 굽는다. 생성 pom 에는 안내서의 버전을 쓰지 않는다. Spring Boot
버전은 sbmig 의 목표(`target.spring_boot_version`), Java 는 `target.java_version` 이다.

## 5. 실행에 남는 것

| 어디 | 무엇 |
|---|---|
| git | 두 번째 커밋 `convert: generated Spring Boot project`. 그 앞은 as-is, 그 뒤는 보통 이관의 커밋들 |
| 플래그 | `framework-converted`(주의 코드가 아니다. 결과 줄의 `attn=` 에 들어가지 않는다). 원본 web.xml 에 결과에 없는 선언이 있으면 `webxml-not-carried`. 원본 코드를 옮겼으면 `own-code-carried`, 결과에 없는 것이 있으면 `own-code-left`, 프레임워크 파일 없이 전환했으면 `convert-forced`(모두 주의 코드가 아니다) |
| 저널 | `framework_mode`(`chosen`: 고른 실행인지), `framework_converted {framework, project, package, modules, counts, queue, errors, datasource, commit, removed, forced, names_from}`. `forced`: 프레임워크 파일 없이 전환했는지, `names_from`: 이름을 읽은 pom(`root pom` 또는 `top pom APP/pom.xml` 꼴). 전환하지 않았으면 `framework_convert_skipped {chosen, reason}`(이유는 8절 표). 전환했으면 `convert_web_xml {files, rows, counts}`(원본 web.xml 파일 수와 종류별 선언 수. 값은 없다) |
| 로그 | `접수: 사내 규정 전환 시작 (…)`, `접수: 사내 규정 전환 완료 - <프로젝트> (<패키지>), 모듈 …, 확인 항목 N건, 오류 N건` |
| 파일 | `out/<run id>/convert/` 의 `queue.json`(확인 항목 전부, 원본 발췌 포함), `summary.json`(`report.json` 의 `conversion`), `carry.json`(옮기지 않은 행 전부) |
| 교체 중 표시 | 트리를 바꾸는 동안에만 `out/<run id>/convert/swap.json` 이 있다. 원본은 `out/<run id>/convert/asis/` 에 두었다가 커밋 뒤(LLM 재작성 단계가 있으면 그 뒤) 없애고, 실패하면 되돌린다. 실행 뒤에도 남아 있으면 교체 도중 프로세스가 죽은 것이다(`swap.json` 의 `state`, `asis_dir`) |
| `report.json` | `framework_mode`, `conversion`: `converted`, `framework`, `project`, `package`, `modules`, `commit`, `counts`, `datasource`(`configured:<벤더>`, `not_found`, `jndi`, `unknown_vendor`, `unresolved`), `queue`, `queue_total`, `unexposed`, `skipped`, `errors`, `web_xml`, `web_xml_total`, `carried`, `carried_libraries`, `context_imports`, `own_module`, `own_left`, `own_left_total`, `own_left_counts`, `forced`, `names_from`(목록은 200건까지) |
| 한국어 보고서 | 머리 표 아래 「<이름> 프레임워크 프로젝트를 사내 규정으로 전환했습니다」: 만든 프로젝트, 이름을 최상위 pom 에서 읽었으면 그 파일(「패키지와 프로젝트 이름은 `APP/pom.xml`에서 가져왔습니다.」), 프레임워크 파일 없이 전환했으면 서비스 정의로 만든 코드가 없다는 한 문장, 개수 표, 실제로 한 단계(`markdown.conversion_stages`), DB 연결, 「원본에서 옮긴 코드와 설정」, 「옮기지 않은 원본 코드와 설정」, 「옮기지 않은 web.xml 설정」, 「직접 확인해 주세요」(종류별 묶음, 묶음마다 20개까지), 「노출하지 않은 주소」, 「주소가 없는 서비스 기능」, 「둘 곳을 짐작해 정한 파일」, 「읽지 않은 파일」, 「전환 중 남은 오류」. 강제 전환의 머리글은 등록되지 않은 원본 컨트롤러 수와 그 주소가 응답하지 않는다는 것을 말하고, 「확인해 주세요」에도 따로 한 항목이 생긴다 |
| 영어 보고서 | 머리 표 아래 `## Framework conversion`(같은 사실과 `names_from`, 이유 꼬리표별 묶음, 옮긴 코드, 옮기지 않은 코드, web.xml 선언) |
| 화면 | 실행·결과 카드의 안내 「<이름> 프레임워크 프로젝트를 사내 규정의 Spring Boot 프로젝트로 전환합니다.」. 프레임워크 파일 없이 전환했으면 한 문장이 더 붙고, 고른 실행을 전환하지 않았으면 그 사실과 이유를 주의 색 안내로 보인다(실행 상태의 `conversion_skipped {reason, chosen}`). 재구성·구조 검토는 실제로 돈다 |

전환하지 않은 실행은 보고서에 전환 절이 없다. 고른 실행이면 인계의 맨 앞에 「사내 규정으로 전환을 선택했지만 전환하지
않았습니다.」 문장과 이유가, 고르지 않은 실행이면 「확인해 주세요」 끝에 「사내 규정 전환은 하지 않았습니다. …」 한 줄이 나온다. 생성한 컨트롤러에 주소가 겹치면 「겹치는 주소」 한 줄이
「확인해 주세요」 앞쪽에 나온다(겹친 채로는 애플리케이션이 시작하지 않는다).

### 확인 항목의 종류 (보고서의 묶음)

이유 문장의 앞 꼬리표로 묶는다(`sbmig/report/guide_ko.py` `CONVERT_GROUPS`). 모르는 대괄호 꼬리표는 외부 호출로 보고, 어느
모양에도 맞지 않으면 「그 밖의 확인 항목」이다.

| 꼬리표 | 보고서 묶음 | 사람이 할 일 |
|---|---|---|
| `[DATASOURCE]` | DB 연결 설정 | `spring.datasource` 값을 넣는다(원본 정의를 옮겼으면 그 정의의 값) |
| `[DATASOURCE_PASSWORD]` | DB 비밀번호 | 실행 환경에 `SPRING_DATASOURCE_PASSWORD` 를 넣는다 |
| `[DATASOURCE_DRIVER]` | JDBC 드라이버 | boot 모듈 pom 에 드라이버를 넣거나 `convert.jdbc_drivers` 에 벤더를 더한다 |
| `[STUB_SPRING_LOGIC]` | 빈 구현으로 남긴 서비스 | router 만 있는 서비스를 직접 구현한다 |
| `[java_only]`, `[2b]`, `[3]` | Java 코드로만 동작하는 기능 / SQL 문을 알 수 없는 DB 기능 / 원본 클래스를 확인하지 못한 기능 | 빈 메서드를 원본 클래스를 보고 채운다 |
| `[AMBIGUOUS_SQL_KEY]`, `[NO_SQL_KEY]`, `[UNKNOWN_SQL_KEY]` | SQL 문을 정할 수 없는 기능 / SQL 키가 없는 DB 기능 / SQL 문을 찾지 못한 기능 | 키를 SQL 파일 둘이 정의했거나, 키가 없거나, 키가 가리키는 SQL 문이 없다(호출하면 오류). 원본 서비스 정의를 보고 SQL 문을 연결한다 |
| 그 밖의 `[<꼬리표>]` | 외부 시스템 호출 | 호출 방식을 정해 구현한다(꼬리표는 `convert.rules` 의 외부 호출 분류) |
| `[CUSTOM_ACTIVITY]` | 프로젝트에서 만든 activity 클래스 | SQL 호출 하나로 바뀐 클래스의 빠진 로직을 확인한다 |
| `[BEAN_DIALECT]` | 전환하지 않은 서비스 XML | bean 형식 서비스를 직접 옮긴다 |
| `[ENDPOINT_DUPLICATE]`, `[ENDPOINT_VERB]` | 주소가 겹쳐 만들지 않은 기능 / 지원하지 않는 HTTP 메서드 | 필요하면 주소를 직접 더한다 |
| `[AJAX_NO_CONTROLLER]`, `[AJAX_UNMATCHED]` | 받는 컨트롤러가 없는 화면 호출 / 주소를 바꾸지 못한 스크립트 | 서비스 이름과 호출 주소를 고친다 |
| `[JSP_PATH]`, `FRONTEND_MISSING` | 경로를 고치지 못한 JSP / 복사되지 않은 화면 파일 | 빠진 파일과 경로를 확인한다 |
| `risk_score>=0.7` | 직접 검토가 필요한 클래스 | 리플렉션·스레드·배치 코드를 어떻게 옮길지 정한다 |

## 6. 멈추는 경우와 할 일

두 플래그 모두 접수에서 멈추고 종료 코드 3, 빌드는 하지 않는다. 두 거부 모두 전환하기로 한 트리에서만 생긴다(프레임워크 파일이 있거나 `convert.force` 로 전환하는 트리). 중단 이유는 영어로 저장되고 보고서·화면에는 한국어로
나온다(`sbmig/report/i18n.py`).

| 플래그 | 중단 이유(앞부분 `framework conversion is not available:` / `framework conversion failed:`) | 할 일 |
|---|---|---|
| `aborted:convert-unavailable` | `convert.enabled is false` | `reduced` 로 다시 신청하거나 `convert.enabled` 를 켠다 |
| 〃 | `the framework has no name (…)` | `framework.name` 이나 `framework.artifacts` 를 설정한다 |
| 〃 | `the project has no root pom to take the package from and convert.package_root is not set` | pom 이 하나도 없다. pom 이 있는 형태로 다시 올리거나 `convert.package_root` 에 값을 넣는다 |
| 〃 | `the project has no root pom and <n> separate top poms (…)`, `the top pom <path> …` 문장 | 최상위 pom 이 여럿이거나 그 pom 의 groupId·artifactId 값을 쓸 수 없다. 그 pom 을 고치거나 `convert.package_root` 에 값을 넣는다 |
| 〃 | `no version for <g:a> (…)` | `convert.versions` 에 그 좌표의 버전을 적거나 저장소 설정을 확인한다 |
| 〃 | `the conversion rules could not be loaded (…)` | `convert.rules` 의 YAML 을 확인한다 |
| `aborted:convert-failed` | `the output folder was refused (…)` | 실행 폴더가 프로젝트 폴더 안에 있지 않은지 본다 |
| 〃 | `the generated project has no poms (…)` | 버전·groupId 설정을 본다 |
| 〃 | `<예외 종류>: <메시지>` | `sbmig.log` 의 `framework conversion failed` 스택을 본다 |

`aborted:convert-failed` 는 끝에 `the project was left as uploaded`(as-is 커밋으로 되돌림) 또는 `the as-is tree could not be
restored` 가 붙는다. 뒤쪽이면 작업 트리를 믿지 말고 실행을 새로 시작한다.

`framework.min_supported_version` 이 있으면 전환 전에 프레임워크 버전을 보고, 더 낮으면 플래그 `framework-version-unsupported`,
종료 코드 3 으로 멈춘다(저널 `framework_floor`, [00](00-what-sbmig-is.md)). 버전을 못 읽었으면 멈추지 않는다.

## 7. 옮기지 않는 것

- 원본 web.xml 의 선언(필터, 서블릿, 리스너, 오류 페이지, 세션 만료 시간, 컨텍스트 설정 등). 생성한 프로젝트에는 web.xml 이 없고 등록도 하지 않는다. 대신 트리를 바꾸기 전에 원본의 web.xml 을 `sbmig/analyze/webxml.py` 로 읽어 선언마다 한 행을 `conversion.web_xml` 에 남긴다. 설정 값은 이름만 남긴다. 읽지 못한 파일은 「읽지 못한 파일」 행이다. 행은 200건까지(필터, 서블릿, 리스너 먼저).
- 원본 코드 중 옛 프레임워크와 얽힌 것. 아래 「원본 코드 옮기기」를 본다. 옮긴 클래스의 어노테이션 매핑(`docs/FW-CONVERT.md` 3.8)과 javax 이름 바꾸기는 하지 않는다(뒤의 레시피가 한다).

- 안내서 도구의 검증 게이트(빌드는 이관의 빌드가, 화면 파일 비교는 `FRONTEND_MISSING` 이 대신한다), 뼈대의 예외 처리기·HTTP 메서드 필터·Gson·OpenAPI·인터셉터·H2 데모, `docs/FW-CONVERT.md` 5절의 것들. 6절의 열린 결정은 회사와 정할 때까지 지금 동작 그대로다.
- 웹 루트 밖의 정적 파일(`STATIC/`): 정적 폴더 맨 위에 놓이고 내려주는 주소는 없다. 웹 루트 밖의 JSP 도 맨 위에 놓이며, 웹 루트 안에 같은 이름의 화면이 있으면 그 이름의 화면 컨트롤러가 맨 위 사본을 보여 준다. 어느 규칙도 읽지 않는 폴더(`DB/` 등)는 결과에 없다.
- 옮긴 Bean 설정에 남은 Bean 의 클래스가 소스에도 라이브러리에도 없으면 빌드는 되지만 시작할 때 멈춘다(`ClassNotFoundException`, 행 없음).

### 원본 코드 옮기기 (`convert.carry_own`)

코드: `sbmig/fwconvert/owncarry.py`, `sbmig/fwconvert/ctxcarry.py`, `sbmig/fwconvert/carry.py`, 목록 `knowledge/fwconvert/carry.yml`.

- 옮기는 것(boot 모듈로): 소스 폴더의 Java 클래스(그대로), pom 의존성, 루트 컨텍스트에서 `<import>` 로 닿는 Bean XML(`@ImportResource`), 그 XML 이 읽는 properties 파일, 클래스패스 폴더(`src/main/resources`, `WEB-INF/classes`, Java 소스 폴더인 `src`)의 그 밖의 파일(같은 경로에 그대로, `sbmig/fwconvert/rescarry.py`). 파일은 비밀번호까지 원본 그대로다.
- 그 밖의 파일 가운데 옮기지 않은 것은 `resource:<이유>` 행이다(`excluded`, `collision`, `too-large`, `limit`, `unreadable`, `backup`, `mapper`, `datasource-copy`, `skipped-folder`). 목록과 한도는 `knowledge/fwconvert/context_beans.yml` 에 있다. Maven 이 패키지에 넣지 않는 이름(`.DS_Store`, `.svn` 등)과 `src` 가 아닌 소스 폴더, pom 의 `<build><resources>` 폴더의 파일은 옮기지도 적지도 않는다.
- 소스 폴더는 이 순서다. pom 이 선언한 폴더(`<sourceDirectory>`, 없으면 `src/main/java`, 컴파일러 플러그인의 `compileSourceRoots`, build-helper 의 추가 소스. 트리 안에서 풀리는 값만), 그다음, war pom(없으면 모든 pom)이 `.java` 파일을 하나도 컴파일하지 않을 때만, `package` 줄로 찾은 폴더다. 백업 같은 이름의 폴더(`files.backup_words`)가 뒤, 그다음 Java 파일이 많은 순이다. 클래스를 가져온 폴더마다 「둘 곳을 짐작해 정한 파일」에 한 줄. pom 이 컴파일하는 폴더가 있으면 그 밖은 읽지 않는다(`DEV/backup/src` 같은 복사본도). 같은 클래스가 또 나오면 뒤의 것은 `class:duplicate` 행이다. 경로가 패키지와 맞지 않는 파일은 `class:unreadable` 행이다.
- 웹 루트: `files.webapp_roots` 이름의 폴더가 복사할 화면 파일을 하나도 갖지 않을 때만, `WEB-INF` 하위 폴더가 있는 폴더(`DEV/public_html`)를 그 경로로 웹 루트로 본다. `WEB-INF` 밖의 web.xml 파일은 정식 web.xml 파일에 선언이 없고 예전 규칙이 루트 컨텍스트를 못 찾을 때만 읽는다(`ctxcarry.loose_web_xmls_allowed`). 그런 파일 가운데 백업 같은 이름의 폴더에 있는 것은 선언이 있는 다른 것이 있으면 읽지 않는다(「읽지 않은 파일」에 한 줄). 선언한 위치가 보통 규칙으로 파일을 못 찾으면 경로 끝이 같은 파일이 트리에 딱 하나일 때 그 파일을 쓴다(「둘 곳을 짐작해 정한 파일」에 한 줄).
- 어떤 pom 도 선언하지 않은 업로드의 jar 는 boot 모듈 `lib` 폴더에 복사만 한다(연결은 뒤의 bundled jar 처리). 프레임워크 jar 와 컨테이너 API jar 는 복사하지 않는다(`library:framework` / `library:container`).
- 옮기지 않은 것은 `종류:이유` 행 하나씩, 이름만 남는다(`sbmig/fwconvert/carry.py` 의 `WHY`). `class:not-scanned`·`class:registered-twice`([21](21-framework-port.md) 12절) 행은 결과에 있는 클래스라 옮기지 않은 개수에 들지 않는다.
- 데이터 소스는 하나: `application.yml` 에 넣었으면 그것(원본 Bean 은 `bean:replaced`), 아니면 원본 정의를 옮긴다(`datasource_kept`). JNDI 조회는 옮기지 않는다.
- 남긴 클래스를 빌드 뒤 LLM 으로 옮겨 쓰는 단계: [21](21-framework-port.md).
- 실행은 시작해 보지 않는다. `class:not-scanned` 행의 컨트롤러는 결과에 있지만 등록되지 않아 그 주소로는 404 응답이 온다. 필요한 클래스는 직접 등록한다.

## 8. 증상별로 볼 곳

| 증상 | 먼저 볼 것 | 보통 원인 |
|---|---|---|
| 전환을 골랐는데 전환되지 않았다 | 인계 맨 앞 줄, 저널 `framework_convert_skipped` 의 `reason` 과 `chosen` | `carry off`(원본 코드 옮기기가 꺼짐), `nothing to carry`(옮길 소스와 화면 파일이 없음, dry run 도 같다), `nothing to convert`·`nothing readable`(서버 설정이 `convert.force: never`), `dry_run`. `chosen` 값이 false 면 서버 기본값으로만 `convert` 가 된 실행이다(`convert.force: always` 설정이면 전환한다) |
| 루트 pom 이 없다고 멈춘다 | 중단 이유 문장 | pom 이 하나도 없거나, 최상위 pom 이 여럿이거나, 그 pom 의 groupId·artifactId 값을 쓸 수 없다(6절). 최상위 pom 이 하나이고 값이 바르면 멈추지 않는다 |
| 서비스 코드가 하나도 생성되지 않았다 | 플래그 `convert-forced`, 저널 `framework_converted` 의 `forced` | 프레임워크 파일이 없는 트리라 정상이다(2절) |
| 화면에 처리 방법 선택이 없다 | `GET /api/configs` 의 `framework` 안 `configured`, `convert_available`, `upgrade_available` | `framework.artifacts` 가 비었거나, 전환과 업그레이드를 모두 쓸 수 없다. 선택은 질문에 예를 고른 뒤에 보인다 |
| 패키지·모듈 이름이 이상하다 | 저널 `framework_converted` 의 `names_from`, 로그 `접수: 사내 규정 전환 시작 (…)` | 그 pom 의 groupId / artifactId 가 쓰였다. pom 이 없으면 3절 마지막 규칙 |
| 원본 클래스가 결과에 없다(소스가 `DEV/src` 같은 곳에 있음) | 「옮기지 않은 원본 코드와 설정」, 「둘 곳을 짐작해 정한 파일」 | 경로가 패키지와 맞지 않거나(`class:unreadable`), pom 이 컴파일하는 폴더 밖이라 읽지 않았다(7절) |
| 애플리케이션이 시작하지 않는다(DataSource 설정 오류) | 「DB 연결」 줄, `conversion.datasource` | 원본에서 DB 를 못 찾았다(`not_found`, `jndi`, `unknown_vendor`, `unresolved`) |
| 애플리케이션이 시작하지 않는다(같은 매핑 두 번) | 「겹치는 주소」, `conversion.errors` | 생성한 컨트롤러 두 개가 같은 주소를 받는다 |
| 화면이 404 를 받는다 | 「노출하지 않은 주소」, `[AJAX_NO_CONTROLLER]`, `[AJAX_UNMATCHED]`, 「Bean으로 등록되지 않는 클래스」 | 화면이 부르지 않는다고 본 기능, 주소를 못 바꾼 스크립트, 등록되지 않은 원본 컨트롤러 |
| 화면 파일이 없다 | `FRONTEND_MISSING`, 「읽지 않은 파일」 | `WEB-INF` 안의 정적 파일, 이름 충돌 |
| 기능을 부르면 `UnsupportedOperationException` | 5절 표의 빈 구현 꼬리표 | 빈 구현으로 남긴 메서드다. `convert/queue.json` 의 `excerpt` 에 원본이 있다 |
| 빌드가 실패한다 | [03](03-run-debug-and-logs.md), [04](04-cases-scripts-kb.md) | 보통 회사 부모·버전 쪽이다 |
| 필터가 돌지 않는다, 오류 페이지나 세션 시간이 다르다 | 보고서 「옮기지 않은 web.xml 설정」, 저널 `convert_web_xml` | 원본 web.xml 의 선언은 옮기지 않는다. 표의 것을 Spring Boot 에 직접 등록한다 |
| 시작할 때 `BeanCreationException`, `CannotLoadBeanClassException` | 보고서 「옮기지 않은 원본 코드와 설정」, `convert/carry.json` | 7절 「원본 코드 옮기기」의 흔한 원인. 옮긴 클래스 때문에 빌드가 막히면 `convert.carry_own: false` |

## 9. 고칠 자리

| 바꾸려는 것 | 파일 |
|---|---|
| 접수 순서, 이름의 출처, 멈추는 조건과 중단 이유 | `sbmig/loop/orchestrator.py`(`_intake_convert`, `_convert_unavailable`, `_convert_failed`), `sbmig/loop/convert.py` |
| 중단 이유·인수인계 줄의 한국어 | `sbmig/report/i18n.py` |
| 보고서의 전환 절 | 두 보고서(`sbmig/report/guide_ko.py`, `sbmig/report/markdown.py`)의 `framework_conversion_lines`. 둘 다 고친다 |
| 변환 단계 순서, 경계 검사, 개수 | `sbmig/fwconvert/pipeline.py` |
| 원본 web.xml 선언 행 | `sbmig/fwconvert/webxml_left.py`, 보고서 절은 두 보고서의 `web_xml_left_lines` |
| 원본 코드 옮기기, 소스 폴더, 선언한 위치 찾기 | `sbmig/fwconvert/owncarry.py`, `sbmig/fwconvert/ctxcarry.py`, 보고서 절은 두 보고서의 `carry_lines` |
| pom·애플리케이션 클래스·`application.yml` | `sbmig/fwconvert/skeleton.py`, DB 연결 읽기는 `sbmig/fwconvert/datasource.py` |
| SQL 파일, 서비스 XML, 생성 클래스, 화면 복사, ajax | `sbmig/fwconvert/` 의 해당 모듈(`docs/FW-CONVERT.md` 8절 표) |
| 회사 낱말(activity 클래스, 외부 호출 낱말, 위험 점수) | 회사 yml 의 `convert.rules`(코드가 아니다) |
| 화면의 선택과 안내 | `sbmig/web/static/index.html`, `sbmig/web/runs.py`(`convert_available`), `sbmig/web/app.py` |
| 처리 방법 값의 전달 | `sbmig/web/contract.py`, `sbmig/web/worker.py`, `sbmig/cli.py` |

규칙을 바꾸면 `docs/FW-CONVERT.md` 도 고친다. 새 확인 항목 꼬리표는 보고서 묶음(`CONVERT_GROUPS`)에도 한 줄을 더한다.

## 확인하는 법

```
grep -n "def _intake_convert" -A30 sbmig/loop/orchestrator.py           # 접수 순서와 이름의 출처
grep -n "PREFIX\|_LINE\|FLAG_" sbmig/loop/convert.py                    # 플래그와 인계 줄의 원문
grep -n "^convert:" -A32 config/default.yml                             # 설정 키와 한국어 설명
.venv/bin/python -m pytest tests/fwconvert tests/loop/test_intake_convert.py tests/report/test_framework_conversion_report.py -q
```
