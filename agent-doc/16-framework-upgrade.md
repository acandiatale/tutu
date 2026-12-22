# 사내 프레임워크 프로젝트의 프레임워크 업그레이드 (처리 방법 `upgrade`)

> 다루는 것: 사내 프레임워크를 그대로 두고 그 프레임워크의 Spring Boot 버전으로 올리는 세 번째 처리 방법. 무엇을 바꾸는지(pom, `web.xml`, dispatcher XML, 컨텍스트 XML, 생성 파일), 설정 키, 실행에 남는 것, 보고서 절과 확인 항목 코드, 멈추는 경우, 하지 않는 것, 증상별로 볼 곳, 고칠 자리.
> 언제 읽나: 플래그에 `framework-upgraded` 가 있을 때, 보고서의 「…프레임워크를 업그레이드했습니다」 절을 설명해야 할 때, 업그레이드한 프로젝트가 빌드되지 않거나 시작하지 않을 때, 업그레이드 규칙을 바꾸기 전에.
> 함께 읽을 파일: [13-framework-projects.md](13-framework-projects.md)(프레임워크 찾기와 줄인 범위), [15-framework-conversion.md](15-framework-conversion.md)(두 번째 방법), [03-run-debug-and-logs.md](03-run-debug-and-logs.md), [07-config-and-knowledge.md](07-config-and-knowledge.md)

규칙 전체는 `docs/FW-UPGRADE.md` 에 있고 이 파일의 절 번호 "FW n절" 은 그 문서의 절이다. 이 파일은 운영자가 실행을
진단하는 데 필요한 것만 쓴다. 프레임워크의 실제 이름, 패키지, groupId, XML 네임스페이스는 회사 값이라 저장소 어디에도 쓰지
않는다. 예시는 `Example`(키는 `example.cache.type` 처럼 소문자), 패키지는 `com.example` 이다.

## 1. 세 가지 처리 방법

| 값 | 화면 이름 | 결과 프로젝트 |
|---|---|---|
| `reduced` | 「JDK 21, Jakarta만 적용」 | 같은 프로젝트, 프레임워크 버전 그대로([13](13-framework-projects.md)) |
| `convert` | 「사내 규정으로 전환」 | 프레임워크가 없는 새 Spring Boot 프로젝트([15](15-framework-conversion.md)) |
| `upgrade` | 「프레임워크 업그레이드」 | 같은 프로젝트를 프레임워크의 Spring Boot 버전 위로 그 자리에서 바꾼 것(이 문서) |

왜 필요한가: 프레임워크의 첫 jakarta 버전부터는 예전 프레임워크 버전을 둔 채 소스만 jakarta 로 바꾸면 컴파일되지 않는다.
그래서 `reduced` 만으로는 빌드가 거의 통과하지 않는다. `upgrade` 는 프레임워크 버전을 올려서 이 문제를 없앤다.

프레임워크의 줄(FW 2절): 예전 줄(Spring 3 to 5, javax, classic 방식), 첫 jakarta 버전(Spring 6.2, classic 방식), Spring Boot
줄(Spring 7, Spring Boot 4.1, Jakarta EE 11, classic 과 Boot 방식 모두). classic 방식은 `WEB-INF/web.xml`, URL 묶음마다
`DispatcherServlet` 과 `<이름>-servlet.xml`, 클래스패스 루트의 `applicationContext.xml` 이다.

## 2. 누가 고르나

- 화면: 프레임워크가 설정되고 업그레이드나 전환을 쓸 수 있으면 프로젝트명 아래에 「<이름> 프레임워크 프로젝트인가요?」(예 / 아니요, 처음엔 고르지 않음)가 보이고, 예일 때만 그 아래 처리 방법이 나온다. 선택지는 「프레임워크 업그레이드」(쓸 수 없으면 「JDK 21, Jakarta만 적용」)와 「사내 규정으로 전환」(쓸 수 있을 때)이고, 서버 기본값이 그중에 없으면 더한다. 미리 고른 값은 늘 서버 기본값이다. 아니요나 답이 없으면 값을 보내지 않고 안내 상자는 「…를 쓰는 프로젝트는」으로 쓴다. 취약점 해결 흐름이면 숨는다. `GET /api/configs` 의 `framework` 에서 `upgrade_available`, `upgrade_fix_loop`, `mode`(실제로 쓰일 기본값, `sbmig/web/runs.py` 의 `effective_default_mode`)를 읽는다.
- CLI: `sbmig run <프로젝트> --framework-mode upgrade`.
- 서버 기본값: `framework.mode`(기본 `upgrade`). 고르지 않았는데 업그레이드를 쓸 수 없으면 `reduced` 로 실행하고 저널 `framework_mode` 에 `fallback` 을 적는다. 화면에서 쓸 수 없는 `upgrade` 를 보내면 업로드에서 400 으로 거절한다. CLI 로 골랐는데 쓸 수 없으면 `aborted:upgrade-unavailable` 로 멈춘다.

업그레이드를 쓸 수 있는지는 `upgrade.enabled`, `upgrade.min_version`(Boot 줄의 첫 버전, 회사 값)과 프레임워크 이름
(`FrameworkConfig.display_name`)이 정한다. `UpgradeConfig.available` 이 앞의 둘을 보고, 엔진(`Orchestrator.upgrade_available`)과
화면(`sbmig/web/runs.py` 의 `upgrade_available`)이 이름까지 본다.

## 3. 접수에서 정하고, 레시피 다음 단계에서 올린다

코드는 `sbmig/loop/orchestrator.py`(`_intake_upgrade`, `_step_framework_upgrade` 와 도우미), `sbmig/loop/upgrade.py`, 편집 목록은
`sbmig/fwupgrade/pipeline.py` 다. 흐름 `full` 이고 처리 방법이 `upgrade` 일 때만 돈다.

**접수**(사내 규정 전환과 레이아웃 정리 다음, 트리는 바꾸지 않는다): 쓸 수 있는지(`upgrade.enabled`, `upgrade.min_version`, 이름)와
규칙(`load_rules`, `rules_overlay`: `upgrade.*` 회사 값과 `framework.artifacts` 의 계열 접두어)을 보고, 안 되면
`aborted:upgrade-unavailable`. 내용으로 판단한다(FW 3절, `upgradable_summary`): 계열 아티팩트를 선언한 pom 이 없으면 보통
실행이다. 이미 Boot 줄의 버전이고 Boot 방식이면 건너뛴다(reason `nothing to upgrade`, `report.upgrade` 는 `upgraded: false` 로
남는다). 사실을 모은다(`build_facts`: 대상 버전 = `upgrade.version` 또는 저장소의 최신 릴리스, `parse_version` 비교, Boot BOM,
배포 여부는 조회기나 로컬 저장소의 버전 폴더). 쓸 대상이 없거나 `upgrade.min_version` 보다 낮거나 배포되지 않았으면
`aborted:upgrade-unavailable`. 끝으로 저널 `framework_upgrade_planned {framework, from_version, to_version, boot_version, source,
dry_run}` 를 남긴다(dry run 도 사실을 모으고 단계를 계획한다).

**분석**은 업로드한 그대로의 트리를 본다. 예정이 있으면 프로필의 `FrameworkUse` 에 `way: "upgrade"`, `fix_loop` =
`upgrade.fix_loop`, 범위 `jdk-jakarta` 를 적는다(`_mark_upgraded`). 분석이 프레임워크를 찾았는데 루트 pom 이 없거나(reason `no root
pom`) pom 이 선언하지 않았으면(`not declared in a pom`: 동봉 jar, 밖의 부모, 다른 라이브러리) 여기서 건너뛴다.

**계획**(`sbmig/plan/planner.py` 의 `upgraded_profile`, `_upgrade_buckets`): `transform.rewrite` → `transform.jsp_jakarta`(JSP 가
있을 때) → `transform.framework_upgrade` → `verify.build`. 레시피는 업그레이드 **전에** 업로드한 그대로의 트리에서 돈다.
`upgrade.recipe_sets` 가 비면 그 케이스의 전체 이관과 같은 세트, 적으면 그 세트다(`framework.recipe_sets` 와 같은 표). 재구성,
회사 부모, 구조 검토는 하지 않는다. 수정 루프는 `upgrade.fix_loop` 를 따른다. 그 실행에서 배운 수정 스크립트는 KB 범위
`fw-upgrade` 로 기록된다(`sbmig/errors/cases.py` 의 `SCOPE_UPGRADED`).

**`transform.framework_upgrade` 단계**: 레시피가 돌지 않았으면(`recipes did not run`)이나 dry run 이면 건너뛴다. 레시피가 남긴
트리로 편집 목록을 만들고(`upgrade_project`) 경계 검사(`check_result`)를 한다. 파이프라인 오류나 구조 문제(한 경로 여러 편집,
쓰면서 지우기, 없는 `classpath:` 위치)는 `aborted:upgrade-failed`, 트리는 레시피가 남긴 그대로다. 바꿀 것이 없으면 건너뛴다
(`nothing to change`). `EditApplier` 가 쓰기 전 검사를 하고, 바뀔 파일을 `out/<run id>/upgrade/asis/` 에 복사하고 `apply.json` 을
쓴 뒤 편집을 쓰고 편집한 경로만 커밋한다(`upgrade: framework on Spring Boot`). 실패하면(Ctrl-C 포함) 되돌리고 멈춘다.

건너뛸 때마다 저널 `framework_upgrade_skipped` 와 인수인계 한 줄(reason 별 문장, `skipped_line`)이 남고 `reduced` 처럼 계속한다.

### 지키는 규칙 (docs 와 코드가 같이 지킨다)

1. classic 의 덮어쓰기를 지킨다: XML 을 불러오는 애플리케이션은 `spring.main.allow-bean-definition-overriding=true`(`boot.xml_import_props`).
2. `classpath:` 패턴 위치는 쓰인 그대로 불러오고 좁히지 않는다. 볼 수 없는 파일이 있으면 데이터소스를 옮기지 않는다.
3. 읽지 못한 것은 버리지 않는다: 읽지 못한 루트 컨텍스트는 그대로 불러오고, 읽지 못한 dispatcher 파일은 업그레이드를 멈춘다.
4. 어느 모듈에서도 새 주소를 열지 않는다. 전환한 classic 웹 모듈은 `web.xml` 이 말하는 대로 없는 모양을 끈다(`application.properties` 의 `{fw}.web.mvc.enabled=false` 같은 줄: 새 버전은 모양을 기본으로 켠다). Spring Boot 방식 모듈은 고치지 않는다: 그 모듈의 버전이 Spring Boot 를 지원하는 첫 버전을 넘어 올라가면 `shape-may-open` 항목이 모양마다 끄는 키를 알려 준다.
5. 단계는 레시피가 필요하다: 레시피가 돌지 않았으면 단계를 건너뛴다.
6. 순간마다 맞는 문장: 보고서는 도달한 순간보다 뒤를 말하지 않는다(4절).
7. 이름의 비밀 검사는 넓게: 비밀로 보이는 매개변수는 설정 키로 읽고(`secret-from-property`), 업로드에 없는 파일은 커밋하지 않는다.
8. 항목 글은 멈출 이유가 아니고 다른 것으로 다시 읽지 않는다(7절).
9. 「올린 그대로」 가 아니라 「업로드한 그대로」, 「올리다」 는 프레임워크를 올리는 뜻으로만 쓴다.
10. 무시 규칙(`.gitignore`, `.git/info/exclude`)에 가려진 기존 파일을 고치거나 옮기거나 지워야 하면 쓰기 전에 멈춘다(`aborted:upgrade-failed`, `upgrade.hidden_reason`: 경로를 무시 규칙에서 빼고 다시 올린다). 업그레이드가 새로 만든 파일은 가려져 있어도 커밋한다. `${…}` 가 든 컨텍스트 위치는 쓰인 그대로 불러온다(`placeholder-location`).
11. 수정 루프의 보호: 업그레이드 기록의 `xml_files`(업그레이드가 읽고 남긴 Spring XML 전부)와 `@ImportResource` 목록을 지우거나 옮기거나 Bean, `<import>` 를 줄이거나 `<import>` 의 `resource` 를 바꾼 시도는 되돌린다(`xml_files` 가 없는 예전 기록은 import 를 따라간다).

## 4. 보고서가 순간을 따르는 곳

- 분석은 업로드한 트리를 보고 인수인계는 그것과 최종 pom 을 비교한다. 「전환 내용」 에는 업그레이드가 바꾼 버전도 있고, 비고는 업그레이드 커밋이 바꾼 버전을 「프레임워크 업그레이드」 로 쓴다(`sbmig/report/handover.py` 의 `_upgrade_touches`).
- 사내 프레임워크 절의 「한 일」 은 실제로 한 것만 쓴다. 없으면 「아직 없습니다」.
- 분석 때 쓴 예정 문장(`framework_followup`)은 보고서에서 지난 문장으로 바뀐다(`sbmig/analyze/framework.py` 의 `settle_upgrade_line`).
- 골랐지만 올리지 않은 실행은 굵은 문장이 이유를 말한다(이유 줄, dry run, 단계 전에 끝남: `markdown.upgrade_end`).
- 빌드 전에 끝난 실행은 빌드 결과를 가리키지 않는다. 전 버전을 못 읽었으면(`unknown`) 그렇다고 쓴다. 전 버전은 트리에서 가장 낮은 버전이고, 모듈마다 다르면 모듈 표에 버전(`modules[].from_version`)도 쓴다.
- 변환이 끝난 실행은 빌드가 실패해도 완료로 표시한다(`conversion_complete`, [13](13-framework-projects.md)).
- 적용한 업그레이드를 말하는 모든 글(첫 문단, 굵은 문장, 인수인계 줄 `upgrade_outcome_line(..., kind=, raised=, whole=)`, 플래그 설명)은 `markdown.upgrade_kind`(없앤 파일에 `web.xml` 이 있으면 `application`, 아니면 `versions`), 버전이 움직였는지, 모든 모듈을 바꿨는지(`whole_project_made`, 일부면 웹 모듈 이름)를 따른다. 화면의 `upgrade.kind` 와 `converted` 도 같다. 「한 일」 의 변환은 성공한 OpenRewrite 결과가 있을 때만 쓴다(`conversion_ran`). 수정 루프 설정 이름은 `analyze.framework.fix_loop_key`(건너뛴 실행은 `framework.fix_loop`).
- 외부 설정 표에서 옮긴 파일은 결과 경로로 쓰고(줄 번호는 알 때만), 고친 파일, 키나 파일이 사라진 곳은 「업그레이드 전 위치」 로 쓴다. 모듈의 `application.properties` 가 키를 읽으면 그렇다고 쓴다(`handover.mark_upgraded_refs`).
- 쓸 수 없어 멈춘 사유는 「이 서버의 설정으로는 … 운영 담당자에게 전달해 주세요.」 로 시작한다.
- 중단·건너뛴 이유와 경계 검사 문장은 영어로 남고 보고서(ko)와 화면에서는 `sbmig/report/i18n.py` 패턴으로 한국어가 된다.

## 5. 업그레이드가 바꾸는 것 (FW 4 to 9절)

모든 모듈은 바이트를 읽고 편집 목록을 돌려줄 뿐 쓰지 않는다(`sbmig/fwupgrade/model.py`). 프로젝트 파일은 믿지 않는 입력이다
(일반 파일만, 크기 상한 `max_xml_kb`, DTD·엔티티·네트워크 없이). 읽지 못한 파일은 그대로 두고 `UNREADABLE` 이 된다.

| 대상 | 하는 일 | 모듈 |
|---|---|---|
| pom | 계열 아티팩트(프로젝트가 빌드하는 모듈은 아니다)를 대상 버전으로, 릴리스가 없으면 `REMOVED_MODULE`. 루트 부모는 `spring-boot-starter-parent`, 부모가 있으면 Boot BOM import. Boot BOM 이 관리하는 버전을 지우고 웹 모듈에 필요한 starter, `boot.runtime_dependencies`, Boot 플러그인을 넣는다 | `sbmig/fwupgrade/modules.py`, `sbmig/fwupgrade/pomplan.py`(`plan_poms`) |
| `web.xml` | 읽지 못하면 업그레이드 전체가 멈춘다(`aborted:upgrade-failed`). `plan_registrations` 로 필터·서블릿·리스너를 등록 클래스로, 세션 시간을 `server.servlet.session.timeout` 으로, 프레임워크 필터·서블릿은 `{fw}.web.*` 키로. 대응 키가 없는 init-param 은 `WEB_INIT_PARAM`, 옮기지 못한 설정은 `WEB_FOLLOWUP`. 다 옮기면 파일을 지운다 | `sbmig/fwupgrade/webplan.py`(`dispatcher_servlets`, `plan_web`) |
| dispatcher XML | mvc 모양은 `{fw}.web.mvc.url-pattern` 과 `spring.mvc.view.prefix` / `.suffix`, json 모양은 `{fw}.web.json.url-pattern`. 없는 모양은 끈다(규칙 4). 나머지 빈이 있으면 `src/main/resources/<서블릿>-servlet.xml` 로 옮겨 불러오고 `DISPATCHER_CARRIED`, 이미 있는 빈 id 와 겹치면 불러오지 않고 `DISPATCHER_NOT_CARRIED` | `sbmig/fwupgrade/dispatcher.py`(`read_dispatcher`), `webplan.py` |
| 컨텍스트 XML | 자바로 다시 쓰지 않는다. 스스로 등록되는 core 빈은 설정이 기본 모양이고 트리 어디에서도 참조하지 않을 때만 지우고 설정을 키로 남긴다(아니면 `CORE_BEAN_KEPT`, `PropertyOverrideConfigurer` 가 있으면 `property-override`). 프레임워크 설정 파일 하나만 읽는 placeholder 빈은 지운다(아니면 `PLACEHOLDER_KEPT`). webapp 아래 파일은 리소스 루트로 옮기고(하위 경로 유지, 이름이 겹치면 `webinf-`), 풀리지 않을 `<import resource>` 는 `classpath:` 위치로 바꾼다. `contextConfigLocation` 의 위치를 모듈 안에서 찾지 못하면 추측하지 않고 `WEB_FOLLOWUP`. 남는 파일은 `XML_BEANS_KEPT` | `sbmig/fwupgrade/contextxml.py`(`read_context`, `plan_context`, `apply_spans`) |
| 데이터소스 | dbcp `BasicDataSource` 하나이고 비밀번호가 값으로 적혀 있지 않고 URL 에 계정이 없을 때만 `spring.datasource.*` 로 옮긴다(다른 속성은 `DATASOURCE_OPTIONS`, 못 옮기면 `DATASOURCE_KEPT`). 값으로 적힌 비밀번호는 쓰지 않는다 | `sbmig/fwupgrade/datasource.py`(`candidate`, `decide`) |
| 남는 XML 고치기 | 필요 없는 고침은 하지 않는다: 새 버전에 없는 클래스만 바꾼다. Jackson 1 JSON 뷰는 속성이 없는 Bean 만 지금의 뷰로(`json-view-replaced`, 속성이 있으면 `json-view-kept`), quartz `*Bean` 을 `*FactoryBean` 으로, `<ref local>` 을 `<ref bean>` 으로, `mongo-ref` 를 `mongo-client-ref` 로. 연결 풀과 `MappingJackson2JsonView` 는 그대로 두고, 남긴 XML 이 쓰는 클래스의 라이브러리를 모듈이 선언하지 않으면 pom 에 넣는다(`boot.kept_class_libraries`, 못 찾으면 `RUNTIME_DEPENDENCY`). logback 의 `<level value>` 하나뿐인 logger 를 `level` 속성으로 | `sbmig/fwupgrade/xmlfix.py`(`fix_spring_xml`, `fix_logback`) |
| 네임스페이스 | `upgrade.xmlns_base` 가 있으면 네임스페이스가 없는 서비스 XML·SQL 파일 루트에 넣는다. 없으면 `XMLNS` | `sbmig/fwupgrade/xmlns.py`(`missing_namespace`, `add_namespace`) |
| 생성 파일 | `<Name>Application.java`(`@ImportResource` 는 다른 파일이 불러오지 않는 루트 컨텍스트 파일만, 패키지는 루트 groupId 에 `.boot`), `WebXmlRegistrations.java`, Tomcat 보완 클래스(19), `application.properties`(없는 키만) | `sbmig/fwupgrade/skeleton.py`, `templates/Application.java.j2` |

Spring Boot 애플리케이션으로 바꾼 웹 모듈마다 늘 서 있는 항목 `single-dispatcher` 가 있다: 예전에는 dispatcher 마다 자기 url-pattern 만 받았고, 이제는 `/` 의 dispatcher 하나가 정적 파일, Bean 인 어노테이션 컨트롤러, `WEB-INF` 밖의 JSP 를 모두 자기 주소에서 낸다. 다른 주소 항목은 그 세부다.

옮겨 불러오는 dispatcher 파일은 예전에는 자기 컨텍스트였고 이제 애플리케이션 컨텍스트 하나에 합쳐진다. 같은 동작은 약속하지 않는다. 묶음 문장이 그 경계를 한 번 말하고, 파일에서 보이는 위험마다 `DISPATCHER_CARRIED` 항목에 사유와 할 일을 쓴다(`dispatcher.DISPATCHER_CARRIED_REASONS`, 예: `order-not-set` 은 그 매핑 주소가 응답하지 않으니 패턴을 좁히고 order 를 정하라는 뜻). 바꾸지 못한 모양은 같은 항목에 `<DISPATCHER_REASONS 코드>: <빈 id>` 로 들어온다.

모든 규칙의 바탕: 근거가 다 갖춰지지 않으면 프로젝트의 정의를 그 자리에 두고 항목으로 남긴다. 선언된 것은 속성, 등록, 남긴 정의, 항목 가운데 하나 없이 사라지지 않는다.

`web.xml` 이 없는 모듈은 애플리케이션으로 바꾸지 않고 `NOT_WEB` 이 된다. 모듈 행의 `boot_style`, `changed`, `edited` 가 「처리」 칸을 정한다. `{fw}.config.path` 는 안 쓰고 `CONFIG_PATH` 항목이 알린다.

## 6. 설정 키 (`upgrade`)

| 키 | 기본 | 뜻 |
|---|---|---|
| `upgrade.enabled` | `true` | 끄면 화면에 「JDK 21, Jakarta만 적용」 이 나온다 |
| `upgrade.version` | `""` | 올릴 버전. 비우면 최신 릴리스 |
| `upgrade.min_version` | `""` | 회사 값. Boot 줄의 첫 버전. 찾은 버전이 낮으면 멈춘다. 비우면 못 쓴다 |
| `upgrade.group_id` | `""` | 공식 groupId. [30](30-framework-group-id-mvn-guard.md) |
| `upgrade.drop_classifiers` | `[]` | 묻지 않고 뗄 구분자. [29](29-classifier-unread-pom-copies.md) |
| `upgrade.xmlns_base` | `""` | 회사 값. XML 네임스페이스의 앞부분 |
| `upgrade.fix_loop` | `true` | 업그레이드 뒤 빌드 오류를 고칠지. `framework.fix_loop` 와 따로다 |
| `upgrade.recipe_sets` | `[]` | 업그레이드 전에 도는 레시피 세트. 비우면 전체 이관과 같은 세트 |
| `upgrade.versions` | `org.jboss:jboss-vfs` 값 `""` | Boot 가 관리하지 않는 의존성의 버전. 빈 값은 최신 릴리스 |
| `upgrade.rules` | `{}` | `knowledge/fwupgrade/rules.yml` 에 덧씌울 값 |

회사 값은 회사 `config/artifacts.yml` 에 적는다. 규칙 파일의 `report.max_items`(200)가 `report.json` 의 항목 상한이다.

## 7. 실행에 남는 것

| 어디 | 무엇 |
|---|---|
| git | 레시피 커밋들 뒤에 `transform.framework_upgrade` 단계가 만드는 커밋 `upgrade: framework on Spring Boot`(편집한 경로만). 코드 변경 화면과 `changes.patch` 는 as-is 스냅숏부터 비교하므로 업그레이드가 바꾼 것도 보인다 |
| 플래그 | `framework-upgraded`, `framework-project` |
| 저널 | `framework_upgrade_planned`, `framework_upgraded`(버전, 모듈, 개수, `moved`, `commit`), `framework_upgrade_facts`. 건너뛰면 `framework_upgrade_skipped {reason, framework, detail}`(`sbmig/loop/upgrade.py` 의 `SKIP_REASONS`). 멈추면 `framework_upgrade_unavailable` 또는 `framework_upgrade_failed {reason, tree, after_recipes, interrupted}` |
| 파일 | `out/<run id>/upgrade/summary.json`(`report.json` 의 `upgrade`), `upgrade/items.json`(확인 항목 전부). `asis/` 와 `apply.json` 은 되돌리기가 다 끝나지 않았을 때만 남는다 |
| 화면 | `GET /api/runs/{id}` 의 `upgrade`: `state`(`planned`, `upgraded`, `skipped`, `failed`, `not_applied`, `unavailable`), `reason`, `detail`, `kind`, `dry_run`, 멈춘 곳(`after_recipes`, `tree`, `interrupted`), 버전, `modules`, `items_total`, `ended`, `built`, `converted`. 멈춘 실행의 카드는 한국어 사유 전체를 보여 준다 |
| `report.json` | `upgrade`(`UpgradeInfo`): `upgraded`, 버전(`from_version` 이 `unknown` 이면 못 읽음), `modules`, `commit`, `counts`(`COUNT_KEYS`), `items`(상한까지), `items_total`, `kept_xml`, `moved`, `moves`, `removed`(없앤 파일만), `errors` |
| 보고서 | 머리 표 아래 「<이름> 프레임워크를 업그레이드했습니다」 / `## Framework upgraded`: 버전, 모듈, 개수(0 은 빼고), 불러오는 XML, 옮긴 파일, 없앤 파일, 「직접 확인해 주세요」(코드별 묶음, 묶음마다 할 일 한 문장). 「확인해 주세요」 의 첫 항목이 이 절을 가리킨다 |

건너뛴 업그레이드는 업그레이드 절이 없다. 항목의 `what` 은 `<사유>`, `<사유>: <이름>` 이나 이름뿐이고 부분은 `; ` 로 잇는다.
사유는 만든 모듈의 `*_REASONS` 코드이고(부분의 첫 `": "` 앞에서만 읽는다) 보고서가 말로 바꾼다(`UPGRADE_REASONS_KO`,
`UPGRADE_REASONS_EN`, 테스트 `tests/report/test_upgrade_followups_ko.py` 가 모든 코드를 본다). `model.ITEM_NAMES_FIRST` 밖의 코드에서
사유도 이름도 아닌 부분은 「내용은 파일에서 확인해 주세요」 다. 이름은 `md_span` / `md_text` 로만 쓴다. 이름은 부분마다 20개까지,
마지막 `+<n>` 은 「외 n개」 다. 부분이 셋 이상인 항목은 파일 한 줄 아래 부분마다 하위 줄이다.

## 8. 확인 항목 코드 (FW 10절)

묶음과 문장은 `UPGRADE_GROUPS_KO`(guide_ko.py)와 `UPGRADE_GROUPS_EN`(markdown.py)에 같은 순서로 있다. 모르는 코드는 「그 밖의 확인 항목」 에 코드와 함께 묶인다.

| 코드 | 보고서 묶음 | 담당자가 할 일 |
|---|---|---|
| `CONFIG_PATH` | 실행 환경의 설정 경로와 라이선스 | 실행 환경마다 `-DCONFIG_PATH` 폴더와 라이선스 파일을 준비한다 |
| `REMOVED_MODULE` | 새 버전이 없는 프레임워크 모듈 | 대신 쓸 모듈을 프레임워크 담당자에게 묻는다 |
| `CLASSIFIER_REMOVED`, `CLASSIFIER_KEPT` | jar 구분자 묶음 둘 | [29](29-classifier-unread-pom-copies.md) 1 절 |
| `PARENT_KEPT` | 그대로 둔 프로젝트 밖의 부모 pom | Boot BOM 만 가져왔다. 부모가 예전 버전을 정하지 않는지 확인한다 |
| `BOM_PIN_KEPT` | 그대로 둔 Spring Boot BOM 버전 | 대상보다 높은 Boot BOM 을 가져온다. 의도한 것인지 본다 |
| `DATASOURCE_KEPT` | XML에 그대로 둔 DB 연결 | 항목의 이유를 보고 연결을 확인한다 |
| `DATASOURCE_OPTIONS` | 확인할 DB 연결 옵션 | 옮기지 않았거나 기본값이 된 옵션을 `spring.datasource.hikari` 설정으로 넣는다 |
| `XML_BEANS_KEPT` | XML 설정 파일에 남겨 둔 Bean | 불러오는 XML 의 빈이 예전처럼 동작하는지 본다 |
| `CORE_BEAN_KEPT` | XML에 남긴 프레임워크 기본 Bean | 남긴 설정이 필요한지 본다. 이 빈에는 `{fw}.*` 키가 듣지 않는다 |
| `PLACEHOLDER_KEPT` | 남겨 둔 설정값 치환 Bean | 읽는 파일이 실행 환경에 있는지 본다. `local-override-set` 은 클래스를 바꾸며 `localOverride=true` 로 파일 값이 이기게 한 것이다 |
| `DISPATCHER_CARRIED` | 옮겨서 불러오는 dispatcher 설정 | 시작해서 그 dispatcher 의 주소를 열어 본다. 항목마다 사유의 할 일을 한다 |
| `DISPATCHER_NOT_CARRIED` | 불러오지 않은 dispatcher 설정 | 겹치는 빈을 정리하고 필요하면 불러오게 한다 |
| `WEB_INIT_PARAM` | 옮기지 않은 서블릿 초기 설정값 | 항목대로 값을 넣는다. 비밀 값 키는 없으면 시작하지 않는다 |
| `WEB_FOLLOWUP` | 사유가 `webplan.NOT_CONVERTED_REASONS` 면 「`web.xml`에서 옮기지 않은 선언」, 그 밖(`CHECK_REASONS`)은 「`web.xml`과 dispatcher에서 확인할 설정」. 파이프라인 코드의 묶음은 `markdown.PIPELINE_GROUPS` 한 표다(`boot-app-present` 는 옮기지 않은 선언) | 앞은 필요하면 직접 옮기고, 뒤는 예전처럼 동작하는지 확인한다 |
| `RUNTIME_DEPENDENCY` | 추가하지 못한 실행용 라이브러리 | pom 에 직접 넣거나 `upgrade.versions` 에 버전을 적는다 |
| `NOT_WEB` | 웹 애플리케이션이 아닌 모듈 | 배치·`main` 실행이 되는지 본다 |
| `MONGO_OPTIONAL` | MongoDB 조회 결과의 형식 | `Optional` 이 된 조회 결과를 쓰는 코드를 본다 |
| `XMLNS` | 네임스페이스를 넣지 않은 프레임워크 파일 | `upgrade.xmlns_base` 를 설정하거나 파일에 직접 넣는다 |
| `UNREADABLE` | 읽지 못한 파일 | 손대지 않은 파일에 업그레이드할 설정이 있는지 본다 |

`WEB_FOLLOWUP` 의 필터와 시작 페이지 사유: `filter-scope-wider`(`/` 에 걸린 필터가 이제 합친 dispatcher 의 모든 주소에서 돈다), `filter-dispatcher-types`(종류가 다른 매핑을 모든 종류로 합쳐 등록), `welcome-file-not-served`(Spring Boot 가 열지 않는 시작 페이지, `welcome-files-not-listed`), `annotated-controllers`(Bean 이 된 어노테이션 컨트롤러가 이제 자기 주소에서 응답한다, 소스가 많아 보지 못하면 `annotated-controllers-unchecked`), `root-files-open`(`/` 나 `/*` 의 dispatcher 뒤에 있던 웹앱 파일이 이제 열린다), `filter-order-differs`(두 매핑이 있는 필터의 순서가 달라짐), `filter-without-mapping`(매핑 없는 필터는 등록하지 않는다), `shape-may-open`(위 규칙 4).

## 9. 멈추는 경우와 할 일

`aborted:upgrade-unavailable` 은 접수에서, `aborted:upgrade-failed` 는 접수나 `transform.framework_upgrade` 단계에서 멈춘다. 종료 코드 3, 빌드는 하지 않는다. 사유는 영어로 저장되고 보고서와 화면에는 한국어로 나온다(`sbmig/report/i18n.py`).

| 플래그 | 언제 | 할 일 |
|---|---|---|
| `aborted:upgrade-unavailable` | 설정이 막는다(`upgrade.enabled`, `upgrade.min_version`, 이름), 규칙을 읽지 못했다, 대상 버전이 없거나 낮다 | 운영 담당자가 저장소를 확인하고 `upgrade.version` / `upgrade.min_version` 을 맞춘다. 아니면 `reduced` 로 다시 신청한다 |
| `aborted:upgrade-failed` | 판단이나 사실 모으기의 예외, 파이프라인 오류, 경계 검사나 쓰기 전 검사(3절), 쓰기나 커밋 실패, 무시 규칙에 가려진 기존 파일 | 사유 끝이 트리의 상태다(`left as uploaded`, `left as` / `put back as the recipes left it`, `could not all be put back; the copies are in <폴더>`). 마지막이면 복사본을 확인한 뒤 새로 실행한다. 원인은 `sbmig.log` 의 스택을 본다 |

## 10. 하지 않는 것, 확인하지 않은 것 (FW 12절)

- Java 소스, `javax` API 아티팩트, compiler 설정, 테스트 라이브러리는 고치지 않는다(레시피, 수정 루프, 담당자의 몫).
- 실제 프레임워크로는 돌려 보지 않았다. 로컬 검사는 대역(`fixtures/libs/example-fw`, `tests/fwupgrade/standin.py`)이다.

## 11. 증상별로 볼 곳

| 증상 | 먼저 볼 것 | 보통 원인 |
|---|---|---|
| 업그레이드 커밋이 없다 | 저널 `framework_upgrade_skipped` 의 reason | 이미 Boot 방식, 계열 아티팩트 없음, dry run |
| 주소가 404 다 | `{fw}.web.mvc.url-pattern`, `{fw}.web.json.enabled`, `order-not-set` 항목 | 없던 모양은 껐다, 매핑에 순서가 없다 |
| 빌드가 실패한다 | [03](03-run-debug-and-logs.md), [04](04-cases-scripts-kb.md), `upgrade.fix_loop` | 프레임워크 API 변경, 수정 루프 꺼짐 |

## 12. 고칠 자리

| 바꾸려는 것 | 파일 |
|---|---|
| 규칙 낱말과 표(빈 이름, 키, 클래스, 상한) | `knowledge/fwupgrade/rules.yml`, 회사 값은 회사 yml 의 `upgrade.rules` |
| 기록 형식(편집, 항목 코드, 개수 키) | `sbmig/fwupgrade/model.py`(공유 계약. 코드를 더하면 보고서 두 표에도 더한다) |
| pom 규칙 | `sbmig/fwupgrade/pomplan.py`, 모듈 찾기는 `sbmig/fwupgrade/modules.py` |
| 컨텍스트 XML, 데이터소스, XML 고치기, 네임스페이스 | `sbmig/fwupgrade/contextxml.py`, `datasource.py`, `xmlfix.py`, `xmlns.py` |
| `web.xml`, dispatcher, 생성 파일 | `sbmig/fwupgrade/webplan.py`, `dispatcher.py`, `skeleton.py` |
| 보고서의 업그레이드 절과 사내 프레임워크 절 | `sbmig/report/guide_ko.py`, `sbmig/report/markdown.py`(둘 다 고친다), 저장된 영어 줄의 한국어는 `sbmig/report/i18n.py` |

규칙을 바꾸면 `docs/FW-UPGRADE.md` 를 같이 고친다.

## 확인하는 법

```
grep -n "ITEM_CODES\|COUNT_KEYS" -A6 sbmig/fwupgrade/model.py         # 확인 항목 코드와 개수 키
grep -n "def _intake_upgrade\|def _step_framework_upgrade" sbmig/loop/orchestrator.py
grep -n "PREFIX\|_LINE\|FLAG_" sbmig/loop/upgrade.py    # 플래그, 중단 이유, 인수인계 줄
.venv/bin/python -m pytest tests/fwupgrade tests/report/test_framework_upgrade_report.py tests/report/test_upgrade_followups_ko.py -q
```
