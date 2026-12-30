# 업그레이드 가이드 항목과 sbmig 적용 내용 대응표 (1단계, 2단계)

> 다루는 것: 벤더의 프레임워크 업그레이드 가이드(1단계, 2단계 사용자용)가 요구하는 항목마다 처리 방법 `upgrade` 가 실제로 하는 일, 가이드와 다르게 한 것과 그 이유, 가이드에 없지만 하는 일, 실행 뒤 사람이 확인할 것.
> 언제 읽나: 산출물 양식에 가이드 적용 내용을 적을 때, 가이드의 어떤 지시를 sbmig 가 했는지 안 했는지 답해야 할 때.
> 함께 읽을 파일: [24-framework-upgrade-guide-map-modules.md](24-framework-upgrade-guide-map-modules.md)(모듈별 가이드 다섯), [16-framework-upgrade.md](16-framework-upgrade.md)(처리 방법 `upgrade` 전체), [13-framework-projects.md](13-framework-projects.md)

표 한 행은 가이드의 지시 하나다. `가이드 위치` 는 가이드의 절 번호(1단계 가이드는 절 번호가 없어 제목을 줄여 쓴다)이고,
`sbmig 가 하는 것` 은 지금의 코드가 하는 일이다. 「FW n절」 은 `docs/FW-UPGRADE.md` 의 절이다. 사내 프레임워크의 실제 이름과
좌표는 쓰지 않는다. 클래스와 키는 `{Fw}`(프레임워크 이름), `{fw}`(소문자) 자리표시자로 쓴다. 프레임워크의 버전 줄은
이전 버전 계열, 첫 jakarta 버전, Spring Boot 버전(다음 메이저)이라고 부른다.

## 1. 구분

| 구분 | 뜻 |
|---|---|
| 자동 적용 | 실행 안에서 가이드가 요구하는 결과를 만든다 |
| 일부 자동 + 확인 | 근거가 다 갖춰질 때만 자동으로 하고, 아니면 그대로 두고 확인 항목으로 남긴다 |
| 확인 항목으로 안내 | 바꾸지 않는다. 보고서의 확인 항목(코드는 [16](16-framework-upgrade.md) 8절)으로 사람에게 넘긴다 |
| 다르게 적용 | 가이드와 다른 방법으로 같은 목적을 이룬다. 이유는 4절 |
| 하지 않음 | 이 처리 방법은 하지 않는다. 빌드 오류가 되면 수정 루프(`upgrade.fix_loop`, 기본 켜짐)가 고치고, 남으면 담당자가 한다 |
| 해당 없음 | sbmig 가 받는 프로젝트에는 생기지 않는 일이다 |

## 2. 전제

- 대상 실행: 처리 방법 `upgrade`. `upgrade.min_version`(Spring Boot 버전의 첫 버전, 회사 값)이 설정되고 `upgrade.enabled` 가 켜져 있고 프레임워크가 설정된 서버에서만 쓸 수 있다. 화면에서 요청자가 「<이름> 유지 · 업그레이드」를 고르고, 고르지 않으면 서버 기본값 `framework.mode` 를 따른다([16](16-framework-upgrade.md) 2절).
- 대상 프로젝트: pom 이 사내 프레임워크 계열 아티팩트를 선언한 Maven 프로젝트. 이미 Spring Boot 버전이고 Boot 방식이면 건너뛴다(FW 3절).
- 실행 순서: 접수에서 판단과 사실 모으기, 레시피(JDK 21, jakarta, Spring 프로젝트면 Spring Framework 7)는 업로드한 그대로의 트리에서 먼저, JSP 의 javax 이름 변환, 업그레이드 단계 `transform.framework_upgrade`(커밋 `upgrade: framework on Spring Boot`), 빌드와 수정 루프 순서다([16](16-framework-upgrade.md) 3절).
- 대상 버전: 프레임워크는 `upgrade.version`(비우면 저장소의 최신 릴리스, `upgrade.min_version` 보다 낮으면 멈춤), Spring Boot 는 `target.spring_boot_version`, Java 는 `target.java_version`.

## 3-1. 1단계 가이드 (이전 버전 계열에서 첫 jakarta 버전으로)

| 가이드 위치 | 가이드가 요구하는 것 | sbmig 가 하는 것 | 구분 | 근거 |
|---|---|---|---|---|
| 머리말: 기준 환경 | Spring 6.2, Java 17 이상, Jakarta EE 10(Servlet 6)을 기준으로 맞춘다 | 레시피가 JDK 21 과 javax 에서 jakarta 로의 변환을 하고, Spring 프로젝트면 Spring Framework 7 세트를 함께 돌린다. 그 뒤 프레임워크를 Spring Boot 버전으로 올리므로 첫 jakarta 버전을 건너 바로 간다 | 자동 적용 | FW 11절, `sbmig/plan/planner.py`(`_upgrade_buckets`, `_case_buckets`) |
| 머리말: SDK 교체 | IDE 설정의 SDK 폴더를 백업하고 바꾼다. SDK 밖의 라이브러리는 직접 바꾼다 | IDE SDK 를 쓰지 않는다. Maven 의존성으로만 다룬다(아래 행들) | 해당 없음 | FW 4절 |
| 머리말: Ant 빌드 | Java 프로젝트는 `build.xml` 의 버전을 점검한다 | Ant 프로젝트는 접수에서 받지 않는다(`intake.ant_to_maven` 기본 꺼짐) | 해당 없음 | `config/default.yml`(`intake`) |
| 라이브러리 비교: 프레임워크 모듈 | 프레임워크 모듈 아티팩트를 새 버전으로 바꾼다 | 같은 groupId 이고 핵심 아티팩트 이름의 접두어로 시작하는 계열 의존성과 관리 항목을 대상 버전으로 올린다. 속성으로 쓴 버전은 속성을 바꾼다. 낮추지 않는다. 트리에 버전이 없으면 루트 pom 관리 항목에 넣는다 | 자동 적용 | FW 4절 P1, P2, `sbmig/fwupgrade/pomplan.py`(`_family`), `sbmig/fwupgrade/modules.py`(`member`) |
| 라이브러리 비교: 없어진 모듈 | 사용 빈도가 낮은 모듈 네 개는 삭제됐다 | 대상 버전 릴리스가 없는 계열 아티팩트는 버전을 그대로 두고 `REMOVED_MODULE` 로 알린다. 대신할 모듈은 프레임워크 담당자에게 묻는다 | 확인 항목으로 안내 | FW 4절 P2, `sbmig/fwupgrade/pomplan.py`(`_family`) |
| 라이브러리 비교: UI 연계 모듈 교체 | 예전 UI 연계 모듈을 새 UI 연계 모듈로 바꾸고 벤더 jar 를 따로 받는다 | 모듈 이름을 바꾸지 않는다. 예전 모듈에 대상 버전 릴리스가 없으면 `REMOVED_MODULE` 이다. 벤더 jar 의존성은 넣지 않는다 | 확인 항목으로 안내 | `sbmig/fwupgrade/pomplan.py`(`_family`) |
| 라이브러리 비교: 라이선스 API | 라이선스 API 아티팩트 버전을 올린다 | 계열(groupId 가 같고 이름이 계열 접두어로 시작하거나 `framework.artifacts` 에 맞는 것)에 드는 아티팩트만 올린다. 라이선스 API 아티팩트가 계열에 들지 않으면 버전을 그대로 둔다 | 하지 않음 | `sbmig/fwupgrade/modules.py`(`member`) |
| 라이브러리 비교: 오픈소스 라이브러리 | Spring, commons, Jackson, Quartz, logback, slf4j, MongoDB, Redis, MyBatis, POI 등을 표의 버전으로 맞춘다. Maven 은 의존성이 따라온다 | Spring Boot BOM 이 관리하는 라이브러리(Spring, Jackson, Quartz, logback, HttpClient 5, jedis, dbcp2 등)는 명시 버전을 지워 Boot 버전을 쓰게 한다. 올라온 pom 이 BOM 보다 높게 고정한 버전은 둔다. BOM 이 관리하지 않는 것(POI, MyBatis, commons-dbcp 1 등)은 버전을 그대로 둔다 | 일부 자동 + 확인 | FW 4절 P3, P4, `sbmig/fwupgrade/pomplan.py`(`_boot_management`, `_managed_versions`) |
| 라이브러리 비교: HttpClient | commons-httpclient 3 을 httpclient5 로 바꾸고 직접 쓴 소스는 고친다 | Spring Framework 7 세트 안의 HttpClient 4 에서 5 로 가는 레시피가 돈다. commons-httpclient 3 소스는 레시피 대상이 아니다 | 하지 않음 | `knowledge/recipes/catalog.yml`(`UpgradeApacheHttpClient_5`) |
| 라이브러리 비교: Jackson 1 | jackson-asl 을 Jackson 2 로 바꾼다 | Spring 프로젝트면 Spring Framework 7 세트 안의 Codehaus 에서 FasterXML 로 가는 레시피가 돈다 | 자동 적용 | `knowledge/recipes/catalog.yml`(`CodehausToFasterXML`) |
| 라이브러리 비교: log4j, portlet, struts | log4j(logback 이 기본), portlet, struts 라이브러리는 삭제됐다 | 이 의존성들을 지우지 않는다. Struts 1 을 쓰는 프로젝트는 접수에서 거절한다(`intake.struts1_policy`) | 하지 않음 | `sbmig/fwupgrade/pomplan.py`, `config/default.yml`(`intake`) |
| 소스변경: DataSource 설정 | dbcp 클래스를 dbcp2 로, `maxActive` 를 `maxTotal` 로 바꾼다 | 클래스와 속성 이름을 바꾸지 않는다. 데이터소스가 2단계 조건을 다 갖추면 `spring.datasource.*` 로 옮기고(3-2 의 §5.4), 남는 XML 이 쓰는 풀 라이브러리가 클래스패스에 남도록 pom 에 넣는다 | 다르게 적용 | FW 6.3, 7절, `knowledge/fwupgrade/rules.yml`(`boot.kept_class_libraries`), `sbmig/fwupgrade/pomplan.py`(`_kept_libraries`) |
| 소스변경: JSON 뷰 | Jackson 1 JSON 뷰를 Jackson 2 JSON 뷰로 바꾼다 | 속성이 없는 Jackson 1 뷰 빈만 지금의 Jackson JSON 뷰로 바꾸고 `XML_BEANS_KEPT`(`json-view-replaced`)로 알린다. 속성이 있으면 그대로 두고 `json-view-kept`. Jackson 2 뷰는 손대지 않는다 | 다르게 적용 | FW 7절, `knowledge/fwupgrade/rules.yml`(`xml_fixes`), `sbmig/fwupgrade/xmlfix.py`(`fix_plan`) |
| 소스변경: logback | `<logger>` 안의 `<level>` 요소를 logger 의 `level` 속성으로 옮긴다 | `logback.xml`, `logback-test.xml`, `logback-spring.xml` 에서 `<level value>` 하나뿐인 logger 를 `level` 속성으로 바꾼다 | 자동 적용 | FW 7절, `sbmig/fwupgrade/xmlfix.py`(`fix_logback`), `sbmig/fwupgrade/pipeline.py`(`_tree_fixes`) |
| 소스변경: Quartz | `<ref local>` 을 `<ref bean>` 으로, Quartz 의 `*Bean` 세 클래스를 `*FactoryBean` 으로, 스키마 주소를 바꾼다 | 앞의 둘은 남는 모든 Spring XML 에서 바꾼다. 스키마 주소는 바꾸지 않는다(Spring 7 의 `spring-beans` 는 버전이 붙은 예전 주소를 지금 스키마로 잇는다). Quartz 버전은 Boot BOM 이 정한다 | 자동 적용 | FW 7절, `knowledge/fwupgrade/rules.yml`(`xml_fixes`), `sbmig/fwupgrade/xmlfix.py` |
| 소스변경: REST 컨트롤러 PathVariable | `@PathVariable` 에 이름을 적어 예외를 막는다 | 소스는 고치지 않는다. 대신 컴파일에 `-parameters` 가 켜져 이름 없는 `@PathVariable` 도 동작한다(Boot starter parent 의 설정, 프로젝트 밖 부모를 둔 pom 은 `maven.compiler.parameters`) | 다르게 적용 | FW 4절 P3, `sbmig/fwupgrade/pomplan.py`(`_boot_management`) |
| 소스변경: 엑셀(POI) | POI 의 바뀐 상수와 메서드로 소스를 고친다 | 소스를 고치지 않고 POI 버전도 올리지 않는다 | 하지 않음 | FW 12절 |
| MongoDB: 저장소 설정 | 스키마 주소, `mongo-ref` 를 `mongo-client-ref` 로, client 에 id, MongoTemplate 의 `writeConcern` 삭제 | `db-factory` 의 `mongo-ref` 만 `mongo-client-ref` 로 바꾼다. 나머지 셋은 하지 않는다 | 일부 자동 + 확인 | FW 7절, `knowledge/fwupgrade/rules.yml`(`xml_fixes.attributes`), `sbmig/fwupgrade/xmlfix.py` |
| MongoDB: 조회 결과 | 프레임워크의 MongoDB 조회 activity 결과가 `Optional` 이 되어 꺼내는 코드를 고친다 | 서비스 XML 이 그 activity 를 쓰면 `MONGO_OPTIONAL` 로 알린다. 코드는 고치지 않는다(빌드로는 드러나지 않는다) | 확인 항목으로 안내 | FW 10절, `sbmig/fwupgrade/pipeline.py`(`_tree_fixes`) |
| 기타: 라이선스 | 이전 버전 계열 사용자는 라이선스를 새로 받는다 | 웹 모듈이 있으면 `CONFIG_PATH` 항목이 설정 폴더와 라이선스 파일을 준비하라고 알린다 | 확인 항목으로 안내 | FW 9절, `sbmig/fwupgrade/pipeline.py` |
| 기타: XML 네임스페이스 | 프레임워크 XML 문서에 `xmlns` 를 넣는다 | `upgrade.xmlns_base` 가 있으면 네임스페이스가 없는 서비스 XML 과 SQL 파일의 루트에 넣는다. 값이 없거나 DOCTYPE·스키마 위치가 있는 파일은 넣지 않고 `XMLNS` 로 개수를 알린다 | 일부 자동 + 확인 | FW 8절, `sbmig/fwupgrade/xmlns.py`, `sbmig/fwupgrade/pipeline.py`(`_tree_fixes`) |

## 3-2. 2단계 가이드 (사용자용, 첫 jakarta 버전에서 Spring Boot 버전으로)

| 가이드 위치 | 가이드가 요구하는 것 | sbmig 가 하는 것 | 구분 | 근거 |
|---|---|---|---|---|
| 개요 | `applicationContext.xml`, `web.xml`, dispatcher XML 없이 Java 설정과 자동 설정으로 바꾼다 | `web.xml` 과 알아본 dispatcher XML 은 설정 키로 바꾸고 지운다. 컨텍스트 XML 은 남겨 `@ImportResource` 로 불러온다 | 다르게 적용 | FW 5, 6절 |
| §1 pom: 부모 | `spring-boot-starter-parent` 를 부모로 둔다 | 부모가 없는 최상위 pom 은 starter parent(`target.spring_boot_version`)를 받는다. 프로젝트 밖 부모가 있으면 그대로 두고 Boot BOM 을 import 하고 `PARENT_KEPT` 로 알린다 | 일부 자동 + 확인 | FW 4절 P3, `sbmig/fwupgrade/pomplan.py`(`_boot_management`) |
| §1 pom: 웹 starter | `spring-boot-starter-web` 을 넣는다 | 웹 모듈에 Spring MVC starter(`layout.starter_by_case` 의 값, 기본 `spring-boot-starter-webmvc`)를 넣는다 | 자동 적용 | FW 4절 P5, `sbmig/fwupgrade/pomplan.py`(`_web_module`), `sbmig/loop/upgrade.py`(`web_starter`) |
| §1 pom: 핵심 모듈 | 핵심 모듈을 Spring Boot 버전으로 둔다 | 계열 버전 올리기(3-1 의 프레임워크 모듈 행) | 자동 적용 | FW 4절 P2 |
| §1 pom: JDBC starter | JDBC 를 쓰면 `spring-boot-starter-jdbc` 를 넣는다 | 데이터소스를 `spring.datasource.*` 로 옮긴 웹 모듈에만 넣는다. 데이터소스가 XML 에 남으면 starter 대신 `spring-jdbc` 를 넣는다(Boot 의 데이터소스 자동 설정을 켜지 않기 위해서다) | 일부 자동 + 확인 | FW 4절 P5, P7, `sbmig/fwupgrade/pomplan.py`(`_web_module`, `_jdbc_library`) |
| §1 pom: Boot 플러그인 | `spring-boot-maven-plugin` 을 넣는다 | 웹 모듈에 넣는다(starter parent 아래면 버전 없이) | 자동 적용 | FW 4절 P5, `sbmig/fwupgrade/pomplan.py`(`_web_module`) |
| §2 삭제: `web.xml` | 지우고 내장 Tomcat 자동 설정으로 대신한다 | 모든 선언을 키, 등록 클래스, 확인 항목 가운데 하나로 옮긴 뒤 지운다. 읽지 못하면 업그레이드를 멈춘다 | 자동 적용 | FW 5, 5.2절, `sbmig/fwupgrade/webplan.py`(`plan_web`) |
| §2 삭제: `applicationContext.xml` | 지우고 핵심 자동 설정으로 대신한다 | 지우지 않는다. 자동 등록되는 기본 빈만 빼고(§5.1) 나머지는 남겨 불러온다. `XML_BEANS_KEPT` 가 파일과 빈 개수를 알린다 | 다르게 적용 | FW 6절, `sbmig/fwupgrade/contextxml.py`(`plan_context`) |
| §2 삭제: dispatcher, JSON dispatcher | 지우고 웹 자동 설정으로 대신한다 | 프레임워크의 mvc, json 모양이면 키로 바꾸고 지운다. 그 밖의 빈이 있으면 `src/main/resources` 로 옮겨 불러오고 `DISPATCHER_CARRIED` 로 알린다 | 일부 자동 + 확인 | FW 5.1절, `sbmig/fwupgrade/dispatcher.py`(`read_dispatcher`), `sbmig/fwupgrade/webplan.py` |
| §2 삭제: WebSocket dispatcher | WebSocket 스위치를 켜고 설정 클래스를 구현한다 | 다른 dispatcher 파일처럼 옮겨 불러온다. `{fw}.web.web-socket.enabled` 는 쓰지 않는다 | 확인 항목으로 안내 | FW 12절, `sbmig/fwupgrade/webplan.py` |
| §3 설정: 설정 경로 | `{fw}.config.path` 를 쓰거나 `-DCONFIG_PATH` 를 그대로 쓴다 | `{fw}.config.path` 를 쓰지 않는다(실행 환경의 값이다). `CONFIG_PATH` 항목이 알린다 | 확인 항목으로 안내 | FW 9절, `sbmig/fwupgrade/pipeline.py` |
| §3, §6 문자 인코딩 | 인코딩 필터 대신 인코딩 키를 쓴다 | `{Fw}CharacterEncodingFilter` 를 Spring 의 인코딩 필터와 같은 규칙으로 바꾼다. 키는 가이드가 적은 `server.servlet.encoding.*` 가 아니라 Spring Boot 4.1 의 `spring.servlet.encoding.charset`, `spring.servlet.encoding.force` 다 | 자동 적용 | FW 5.2절, `sbmig/fwupgrade/webplan.py`(`_skip_table`), `knowledge/config/web_xml_rules.yml` |
| §3, §6 세션 시간 | `server.servlet.session.timeout` | `web.xml` 의 세션 시간을 분 단위로 쓴다. 0 이하면 확인 항목 | 자동 적용 | FW 5.2절, `sbmig/fwupgrade/webplan.py`(`_plan_web`) |
| §3 데이터소스 키 | `spring.datasource.*` 와 Hikari 키로 바꾼다 | §5.4 행과 같다 | 일부 자동 + 확인 | FW 6.3절 |
| §3, §8.2 MVC 주소와 JSP 뷰 경로 | `{fw}.web.mvc.url-pattern`, `spring.mvc.view.prefix` / `.suffix` | mvc 모양 dispatcher 의 매핑과 뷰 리졸버에서 읽어 쓴다. 프로젝트에 없던 모양은 `{fw}.web.mvc.enabled=false` 로 끈다 | 자동 적용 | FW 5.1절, `knowledge/fwupgrade/rules.yml`(`dispatcher.shapes`) |
| §3 JSON 주소 | `{fw}.web.json.url-pattern` | json 모양 dispatcher 에서 읽어 쓴다. 없으면 `{fw}.web.json.enabled=false` | 자동 적용 | FW 5.1절, `sbmig/fwupgrade/webplan.py` |
| §3 REST 컨트롤러 | `{fw}.web.restful.enabled=true` | dispatcher 파일에 프레임워크의 REST 컨트롤러 빈이 있을 때 쓴다 | 자동 적용 | FW 5.1절, `sbmig/fwupgrade/webplan.py`(`_plan_web`) |
| §3, §6 EAI 수신 서블릿 | `{fw}.web.http-receiver.*` | `{Fw}HttpReceiverAdapter` 서블릿을 `enabled`, `url-pattern` 과 이름이 맞는 init-param 키로 바꾼다. 맞는 키가 없으면 `WEB_INIT_PARAM` | 일부 자동 + 확인 | FW 5.2절, `sbmig/fwupgrade/webplan.py`(`_servlet_props`) |
| §3, §6 캐시 초기화 서블릿 | `{fw}.web.cache-clear.*` | `{Fw}CacheClearServlet` 을 같은 규칙으로 바꾼다 | 일부 자동 + 확인 | FW 5.2절, `sbmig/fwupgrade/webplan.py`(`_servlet_props`) |
| §3, §5.7 MessageSource | `spring.messages.basename` 으로 대신한다 | 바꾸지 않는다. `messageSource` 빈은 컨텍스트 XML 에 남아 그대로 동작한다 | 다르게 적용 | FW 6절 |
| §4 진입점 | `@SpringBootApplication` 클래스를 만든다 | 웹 모듈마다 `<Name>Application.java` 를 만든다. 패키지는 프로젝트의 루트 패키지, `@ImportResource` 로 남긴 XML 을 불러오고 `SpringBootServletInitializer` 를 상속한다. 이미 Boot 애플리케이션 클래스가 있으면 만들지 않는다 | 자동 적용 | FW 9절, `sbmig/fwupgrade/skeleton.py`, `sbmig/fwupgrade/templates/Application.java.j2` |
| §5.0, §5.1 핵심 빈 | 자동 등록되는 기본 빈은 XML 에서 빼고, 캐시 설정 파일을 바꾸면 직접 정의한다 | 기본 모양이고 트리 어디에서도 부모로 쓰지 않는 기본 빈만 지우고 설정은 키(`{fw}.cache.type`, `{fw}.service.loader`, `{fw}.service.preloading`)로 남긴다. 속성을 더한 빈(캐시 설정 파일 지정 포함)은 남기고 `CORE_BEAN_KEPT` | 일부 자동 + 확인 | FW 6.1절, `knowledge/fwupgrade/rules.yml`(`core_beans`), `sbmig/fwupgrade/contextxml.py`(`_core_decision`) |
| §5.2 설정 파일 치환 | placeholder 빈을 지우고 프레임워크가 설정 파일을 환경에 넣게 한다 | `${CONFIG_PATH}` 아래 `{fw}.properties` 하나만 읽는 빈만 지운다. 풀리지 않는 값을 무시하는 설정(가이드 예시의 모양)이 있거나 다른 위치를 읽으면 남기고 `PLACEHOLDER_KEPT`. `spring.config.additional-location` 은 쓰지 않는다 | 일부 자동 + 확인 | FW 6.2절, `sbmig/fwupgrade/contextxml.py`(`_placeholder_decision`) |
| §5.3 라이선스 파일 | 라이선스 파일을 설정 폴더에 둔다 | `CONFIG_PATH` 항목이 알린다 | 확인 항목으로 안내 | FW 9절 |
| §5.4 JDBC | 데이터소스는 `spring.datasource.*` 로, 트랜잭션 매니저와 DAO 는 `@Configuration` 으로 옮긴다 | 데이터소스는 조건(유일한 데이터소스, 비밀번호가 비었거나 자리표시자, 참조가 Spring·프레임워크 클래스의 `dataSource` 속성뿐, 컨텍스트를 다 읽음 등)이 맞을 때만 옮기고 별칭을 남긴다. 아니면 `DATASOURCE_KEPT`. 트랜잭션 매니저와 DAO 는 XML 에 남긴다 | 다르게 적용 | FW 6.3절, `sbmig/fwupgrade/datasource.py`(`candidate`, `decide`), `sbmig/fwupgrade/contextxml.py` |
| §5.5 다중 데이터소스 | 데이터소스마다 `@ConfigurationProperties` 빈을 만든다 | 데이터소스가 둘 이상이면 하나도 옮기지 않고 XML 에 남긴다(`DATASOURCE_KEPT`) | 다르게 적용 | FW 6.3절, `sbmig/fwupgrade/datasource.py` |
| §5.6, §10.4 MyBatis | `mybatis.*` 키와 MyBatis starter, DAO 빈은 `@Configuration` 으로 | XML 의 정의를 그대로 둔다. starter 와 `mybatis.*` 키는 넣지 않는다([24](24-framework-upgrade-guide-map-modules.md)) | 다르게 적용 | FW 6절, `sbmig/fwupgrade/pomplan.py` |
| §6 지연 트랜잭션 필터 | `{fw}.web.filter.lazy-tx.enabled=true` | `{Fw}LazyTransactionReleaseFilter` 를 그 키로 바꾼다 | 자동 적용 | FW 5.2절, `knowledge/fwupgrade/rules.yml`(`web.filters`) |
| §6 DispatcherServlet | Spring Boot 가 자동 등록한다 | `web.xml` 의 dispatcher 선언은 옮기지 않고 Boot 의 dispatcher 하나가 받는다. 경로 접두사 하나뿐이면 `spring.mvc.servlet.path` 로 주소를 지킨다. 늘 `single-dispatcher` 항목을 남긴다 | 자동 적용 | FW 5.2절, `sbmig/fwupgrade/pipeline.py`, `sbmig/fwupgrade/webplan.py` |
| §7 로깅 설정 | `logback-spring.xml` 을 표준 위치에 둔다 | 파일 이름과 위치를 바꾸지 않는다(Spring Boot 는 `logback.xml` 도 읽는다). `<level>` 고침만 한다 | 하지 않음 | FW 7절, `sbmig/fwupgrade/xmlfix.py` |
| §8.1 JSP 의존성 | `tomcat-embed-jasper` 와 Jakarta JSTL 두 아티팩트를 넣는다 | JSP 가 있는 웹 모듈에 Jasper 를, JSP 가 JSTL 을 쓰면 Jakarta JSTL 둘을 넣고 javax 시절 JSTL 선언을 지운다 | 자동 적용 | FW 4절 P5, `sbmig/fwupgrade/pomplan.py`(`_web_module`, `_drop_javax_jstl`) |
| §8.3 JSP 위치 | JSP 는 `src/main/webapp` 아래에 둔다 | JSP 를 옮기지 않는다. war 로 패키징하므로 웹 루트에 그대로 둔다 | 해당 없음 | FW 4절 P6 |
| §8.4 배포 방식 | 내장 Tomcat 이나 war 를 고른다 | 웹 모듈은 war 다. `spring-boot-starter-tomcat` 은 `provided`, `failOnMissingWebXml=false`, 애플리케이션 클래스가 `SpringBootServletInitializer` 를 상속해 외장 Tomcat 과 `java -jar` 모두 된다 | 자동 적용 | FW 4절 P6, `sbmig/fwupgrade/pomplan.py`(`_web_module`) |
| §9 로더 호환성 | 쿼리·서비스 로더는 그대로 둔다 | 손대지 않는다. 벤더 샘플을 따라 `org.jboss:jboss-vfs`(runtime)를 넣는다. 버전을 못 찾으면 `RUNTIME_DEPENDENCY` | 자동 적용 | FW 2.1, 4절 P5, `knowledge/fwupgrade/rules.yml`(`boot.runtime_dependencies`) |
| §10.1~§10.3 모듈 요약 | 자동 설정이 없는 모듈의 빈은 사용자가 등록한다 | 모듈 빈은 모두 XML 에 남겨 불러온다. 모듈별 행은 [24](24-framework-upgrade-guide-map-modules.md) | 다르게 적용 | FW 2.1, 6절 |
| §10.5 MongoDB | MongoDB starter 와 `spring.data.mongodb.uri` | [24](24-framework-upgrade-guide-map-modules.md) 의 MongoDB 표 | 다르게 적용 | FW 6절 |
| §10.6 Redis | Redis starter, Redis 키, DAO 빈 등록 | [24](24-framework-upgrade-guide-map-modules.md) 의 Redis 표 | 다르게 적용 | FW 6절 |
| §10.7 UI 연계 모듈 | 어댑터 빈을 `@Configuration` 으로, 벤더 jar 의존성 | [24](24-framework-upgrade-guide-map-modules.md) 의 UI 연계 모듈 표 | 다르게 적용 | FW 6절 |
| §10.8 스케줄 모듈 | Quartz starter, 스케줄러 빈 등록 | 스케줄러 빈은 XML 에 남긴다. Quartz starter 는 넣지 않는다. Quartz 클래스 고침은 3-1 의 Quartz 행. 이 모듈의 상세 가이드는 받은 자료에 없다 | 다르게 적용 | FW 6, 7절 |
| §10.9 EAI 연계 모듈 | 매니저 빈을 `@Configuration` 으로 | [24](24-framework-upgrade-guide-map-modules.md) 의 EAI 연계 모듈 표 | 다르게 적용 | FW 6절 |

## 4. 가이드와 다르게 한 것

| 무엇 | 가이드 | sbmig | 이유 |
|---|---|---|---|
| 프로젝트 빈 | DAO, 트랜잭션, 모듈 빈을 Java 설정으로 다시 쓴다 | XML 에 남겨 `@ImportResource` 로 불러온다. `XML_BEANS_KEPT` 로 알린다 | 남긴 XML 은 속성, 직렬화 설정, destroy 메서드까지 같은 정의다. 실제 프로젝트는 가이드 예시보다 많은 설정을 가진다. 기동할 때만 드러나는 오류는 빌드로 걸러지지 않는다 |
| 데이터소스 옮기기 | 데이터소스를 `spring.datasource.*` 로 옮긴다 | 조건이 다 맞을 때만 옮긴다. 옮기는 것은 드라이버, URL, 계정, 비밀번호(자리표시자만), `minIdle`, `maxTotal`/`maxActive`, `defaultAutoCommit` 뿐이다. 나머지 옵션은 `DATASOURCE_OPTIONS` | 프로젝트 클래스의 setter 가 예전 풀 클래스를 받는지 XML 만으로는 알 수 없다. 값으로 적힌 비밀번호는 어디에도 쓰지 않는다 |
| 풀 클래스 | dbcp 를 dbcp2 로, `maxActive` 를 `maxTotal` 로 | 이름을 바꾸지 않고 그 라이브러리를 클래스패스에 남긴다 | 다른 빈의 상속, `getMaxActive` 호출, `#{pool.maxActive}`, `PropertyOverrideConfigurer` 가 있으면 이름 바꾸기가 기동을 멈춘다. 그대로 두면 이런 경우에도 기동한다 |
| JSON 뷰 | Jackson 2 뷰로 | 속성 없는 Jackson 1 뷰만 지금의 Jackson 뷰로, Jackson 2 뷰는 그대로 | 대상 버전에 없는 클래스만 바꾼다. Jackson 2 뷰는 아직 동작한다 |
| `applicationContext.xml` | 지운다 | 남기고 불러온다. `spring.main.allow-bean-definition-overriding=true` 를 쓴다 | 예전 Spring 처럼 같은 이름의 정의가 겹쳐도 기동하게 한다 |
| PathVariable | 소스에 이름을 적는다 | `-parameters` 컴파일 설정 | 소스를 고치지 않고 같은 결과를 낸다 |
| 핵심 빈과 placeholder | 지운다 | 기본 모양일 때만 지운다 | 속성을 더한 정의는 프로젝트 것이다. 남긴 빈이 자동 설정을 이기므로 그 빈에는 `{fw}.*` 키가 듣지 않는다 |
| 애플리케이션 클래스 패키지 | 정하지 않는다 | 프로젝트의 루트 패키지. 등록 클래스와 설정 클래스는 루트 groupId 에 `.boot` 를 붙인 패키지에 두고, 시작 클래스는 `scanBasePackages` 로 그 패키지만 스캔한다 | 시작 클래스는 Boot 관례대로 루트에 두되, 예전 컨텍스트가 읽지 않던 클래스를 스캔하지 않게 한다 |

## 5. 가이드에 없지만 sbmig 가 하는 것

- JDK 21 과 jakarta 레시피를 업그레이드 전에 업로드한 그대로의 트리에서 돌리고, JSP·태그 파일의 javax 이름을 jakarta 로 바꾼다.
- 필터, 서블릿, 리스너, 오류 페이지를 등록 클래스 `WebXmlRegistrations.java` 로 옮기고 순서와 매핑 범위를 지킨다. 비밀로 보이는 init-param 은 소스에 쓰지 않고 `web.init.<빈>.<이름>` 키에서 읽게 한다(`WEB_INIT_PARAM`).
- Spring Boot 4 의 내장 Tomcat 보완 클래스를 일반 이관과 같은 규칙으로 만든다([19](19-web-registrations-and-jsp.md)).
- 주소에 관한 상시 항목 `single-dispatcher` 를 웹 모듈마다 남긴다. 예전 dispatcher 는 자기 url-pattern 만 받았고 이제 하나가 모든 주소를 받는다는 뜻이다.
- 확인 항목 코드로 사람이 할 일을 묶어 보고서에 쓴다([16](16-framework-upgrade.md) 8절).
- XML 에 트랜잭션 관리자가 여럿이고 `<tx:annotation-driven>` 선언이 있으면 Spring Boot 의 트랜잭션 자동 설정을 꺼서 선언이 예전처럼 쓰이게 하고 항목 `TX_MANAGERS` 를 남긴다([25](25-framework-upgrade-transactions.md)).
- 실패하면 바뀐 파일을 실행 폴더에 복사해 둔 것으로 되돌린다. 무시 규칙에 가려진 기존 파일을 고쳐야 하면 쓰기 전에 멈춘다.
- 빌드는 반드시 한다. 빌드 오류는 수정 루프가 고치고, 수정 루프의 보호가 불러오는 XML, `@ImportResource`, 빈 정의를 줄이는 시도를 되돌린다(`sbmig/loop/fixloop.py` 의 `_upgrade_guard_unsafe`).

## 6. 사람이 확인할 것

1. 보고서의 「…프레임워크를 업그레이드했습니다」 절의 「직접 확인해 주세요」 항목을 코드별로 처리한다.
2. 실행 환경마다 설정 폴더(`-DCONFIG_PATH`)와 라이선스 파일을 준비한다(`CONFIG_PATH`).
3. 애플리케이션을 기동해 주요 화면과 주소를 열어 본다. 특히 `single-dispatcher`, `DISPATCHER_CARRIED`, `WEB_FOLLOWUP` 이 가리키는 주소다.
4. XML 에 남은 데이터소스와 빈(`DATASOURCE_KEPT`, `XML_BEANS_KEPT`, `CORE_BEAN_KEPT`, `PLACEHOLDER_KEPT`)이 예전처럼 동작하는지 본다.
5. 옮긴 데이터소스의 풀 옵션(`DATASOURCE_OPTIONS`)을 Hikari 설정으로 넣을지 정한다.
6. `REMOVED_MODULE`, `RUNTIME_DEPENDENCY` 는 프레임워크 담당자와 대신할 모듈과 버전을 정한다.
7. MongoDB 조회 결과(`MONGO_OPTIONAL`), POI, commons-httpclient 3 처럼 소스가 바뀌어야 하는 곳을 본다.

## 확인하는 법

```
grep -n "def _family\|def _boot_management\|def _web_module" sbmig/fwupgrade/pomplan.py
grep -n "xml_fixes" -A20 knowledge/fwupgrade/rules.yml
.venv/bin/python -m pytest tests/fwupgrade -q
```
