# 업그레이드 가이드 항목과 sbmig 적용 내용 대응표 (모듈별 가이드)

> 다루는 것: 벤더의 2단계 모듈별 가이드 다섯(MyBatis, MongoDB, UI 연계 모듈, Redis, EAI 연계 모듈)이 요구하는 항목마다 처리 방법 `upgrade` 가 실제로 하는 일.
> 언제 읽나: 산출물 양식에 모듈별 가이드의 적용 내용을 적을 때.
> 함께 읽을 파일: [23-framework-upgrade-guide-map.md](23-framework-upgrade-guide-map.md)(구분의 뜻, 전제, 1단계와 2단계 가이드, 다르게 한 것의 이유), [16-framework-upgrade.md](16-framework-upgrade.md)

구분(자동 적용, 일부 자동 + 확인, 확인 항목으로 안내, 다르게 적용, 하지 않음, 해당 없음)의 뜻은 [23](23-framework-upgrade-guide-map.md) 1절과 같다.
「FW n절」 은 `docs/FW-UPGRADE.md` 의 절이다. 클래스와 키는 `{Fw}`, `{fw}` 자리표시자로 쓰고 모듈 빈은 역할로 부른다.

다섯 가이드에 공통인 sbmig 의 방식: 모듈 빈(DAO, 템플릿, 어댑터, 매니저)은 Java 설정으로 다시 쓰지 않고 컨텍스트 XML 에
남겨 생성한 애플리케이션 클래스의 `@ImportResource` 로 불러온다. 모듈별 Spring Boot starter 는 넣지 않는다. 서비스 XML 이
빈을 이름으로 찾으므로 같은 이름의 정의가 그대로 남는 것이 가이드의 목적(빈 이름 유지)과 같다. 이유는
[23](23-framework-upgrade-guide-map.md) 4절의 「프로젝트 빈」 행이다. 근거 코드: `sbmig/fwupgrade/contextxml.py`(`plan_context`),
`sbmig/fwupgrade/pomplan.py`(starter 를 넣는 곳은 `_web_module` 하나이고 모듈 starter 는 없다).

## 1. MyBatis 모듈 가이드

| 가이드 위치 | 가이드가 요구하는 것 | sbmig 가 하는 것 | 구분 | 근거 |
|---|---|---|---|---|
| 1 개요 | 자동 설정이 없으니 DAO 빈은 사용자가 등록하고 SqlSessionFactory 와 SqlSession 은 MyBatis starter 가 만든다 | 둘 다 XML 정의를 그대로 둔다 | 다르게 적용 | FW 2.1, 6절 |
| 2 pom: 부모와 웹 starter | starter parent, 웹 starter | [23](23-framework-upgrade-guide-map.md) 3-2 의 §1 행과 같다 | 일부 자동 + 확인 | FW 4절 P3, P5 |
| 2 pom: MyBatis starter | `mybatis-spring-boot-starter` 를 넣는다 | 넣지 않는다. 프로젝트가 선언한 `mybatis`, `mybatis-spring` 은 Boot BOM 이 관리하지 않아 버전을 그대로 둔다 | 하지 않음 | FW 4절 P4, `sbmig/fwupgrade/pomplan.py` |
| 2 pom: 모듈 버전 | MyBatis 모듈을 Spring Boot 버전으로 | 계열 버전 올리기. 릴리스가 없으면 `REMOVED_MODULE` | 자동 적용 | FW 4절 P2, `sbmig/fwupgrade/pomplan.py`(`_family`) |
| 2 pom: DB 드라이버 | 드라이버 의존성을 둔다 | 선언된 드라이버를 그대로 둔다. Boot BOM 이 관리하는 드라이버는 명시 버전을 지운다 | 자동 적용 | FW 4절 P4, `sbmig/fwupgrade/pomplan.py`(`_managed_versions`) |
| 3 삭제 대상 | `web.xml`, `applicationContext.xml`, SqlSessionFactory·SqlSession·DAO 빈 정의를 지운다 | `web.xml` 은 바꾸고 지운다. 컨텍스트 XML 과 그 안의 MyBatis 빈은 남긴다(`XML_BEANS_KEPT`) | 다르게 적용 | FW 5, 6절 |
| 4.1 SqlSessionFactory, SqlSession | `mybatis.mapper-locations`, `mybatis.configuration.*` 키로 바꾼다 | XML 정의의 `mapperLocations` 등 설정이 그대로 쓰인다. `mybatis.*` 키는 쓰지 않는다 | 다르게 적용 | FW 6절 |
| 4.2 DAO 빈 | DAO 빈을 `@Configuration` 의 `@Bean` 으로 옮긴다 | XML 에 같은 이름으로 남긴다 | 다르게 적용 | FW 6절 |
| 4.3 여러 DAO | DAO 마다 같은 SqlSession 을 주입한다 | XML 의 정의가 그대로 남아 같은 SqlSession 을 쓴다 | 다르게 적용 | FW 6절 |
| 4.4 트랜잭션 매니저 | 프레임워크 전용 트랜잭션 매니저를 직접 등록한다 | XML 의 트랜잭션 매니저 정의를 그대로 둔다. 데이터소스를 옮겼고 그 id 가 `dataSource` 가 아니면 별칭을 남겨 그대로 찾게 한다 | 다르게 적용 | FW 6.3절, `sbmig/fwupgrade/contextxml.py`(`_plan_context`) |
| 4.5 여러 데이터소스 | 데이터소스마다 Properties, SqlSessionFactory, SqlSession, 트랜잭션 매니저를 등록하고 `@MapperScan` 은 팩토리별로 묶는다 | 데이터소스가 둘 이상이면 옮기지 않고 모두 XML 에 남긴다(`DATASOURCE_KEPT`). 매퍼 스캔 설정도 손대지 않는다 | 다르게 적용 | FW 6.3절, `sbmig/fwupgrade/datasource.py`(`decide`) |
| 5 매퍼 XML 위치 | 매퍼 XML 은 클래스패스 아래 그대로 둔다 | 매퍼 XML 을 옮기지 않는다 | 자동 적용 | FW 6절 |
| 6 주요 변경 요약 | 위 항목의 요약 | 위 행들과 같다 | 다르게 적용 | |

## 2. MongoDB 모듈 가이드

| 가이드 위치 | 가이드가 요구하는 것 | sbmig 가 하는 것 | 구분 | 근거 |
|---|---|---|---|---|
| 1 개요 | MongoClient 와 MongoTemplate 은 MongoDB starter 가 만들고 조회·저장·삭제 activity 는 그 템플릿을 쓴다 | MongoDB 설정을 XML 에 그대로 두고 activity 는 그 템플릿을 그대로 쓴다 | 다르게 적용 | FW 2.1, 6절 |
| 2 pom: starter | `spring-data-mongodb` 와 드라이버 대신 `spring-boot-starter-data-mongodb` 를 넣는다 | starter 를 넣지 않는다. 선언된 `spring-data-mongodb` 와 드라이버는 Boot BOM 이 관리하므로 명시 버전을 지워 Boot 버전을 쓰게 한다 | 일부 자동 + 확인 | FW 4절 P4, `sbmig/fwupgrade/pomplan.py`(`_managed_versions`) |
| 2 pom: 모듈 버전 | MongoDB 모듈을 Spring Boot 버전으로 | 계열 버전 올리기. 릴리스가 없으면 `REMOVED_MODULE` | 자동 적용 | FW 4절 P2 |
| 3 삭제 대상 | `mongo:mongo-client`, `mongo:db-factory`, `mongo:template` 정의를 지운다 | 지우지 않는다. `db-factory` 의 `mongo-ref` 속성만 `mongo-client-ref` 로 바꾼다 | 다르게 적용 | FW 7절, `knowledge/fwupgrade/rules.yml`(`xml_fixes.attributes`), `sbmig/fwupgrade/xmlfix.py` |
| 4.1 MongoClient, MongoTemplate | `spring.data.mongodb.uri` 또는 개별 `spring.data.mongodb.*` 키로 바꾼다 | 키를 쓰지 않는다. XML 의 `${…}` 자리표시자는 예전처럼 환경에서 풀린다 | 다르게 적용 | FW 2.1, 6절 |
| 5 주요 변경 요약 | activity 는 별도 DAO 빈 없이 템플릿을 쓴다 | 위 행들과 같다. 조회 activity 결과가 `Optional` 인 점은 `MONGO_OPTIONAL` 로 알린다 | 확인 항목으로 안내 | FW 10절, `sbmig/fwupgrade/pipeline.py`(`_tree_fixes`) |

## 3. UI 연계 모듈 가이드

| 가이드 위치 | 가이드가 요구하는 것 | sbmig 가 하는 것 | 구분 | 근거 |
|---|---|---|---|---|
| 1 개요 | 어댑터 빈은 사용자가 `@Configuration` 으로 등록한다 | 어댑터 빈 정의를 그대로 둔다. 루트 컨텍스트에 있으면 남겨 불러오고, dispatcher XML 에 있으면 그 파일을 옮겨 불러온다(`DISPATCHER_CARRIED`) | 다르게 적용 | FW 5.1, 6절 |
| 2 pom: 모듈 버전 | UI 연계 모듈을 Spring Boot 버전으로 | 계열 버전 올리기. 릴리스가 없으면 `REMOVED_MODULE` | 자동 적용 | FW 4절 P2 |
| 2 pom: 벤더 jar | 벤더의 jakarta 용 jar 를 `provided` 로 둔다 | 벤더 jar 의존성을 더하거나 scope 를 바꾸지 않는다. 프로젝트가 선언한 그대로다 | 하지 않음 | `sbmig/fwupgrade/pomplan.py` |
| 3 삭제 대상 | `web.xml`, dispatcher XML, 어댑터 빈 정의를 옮긴다 | `web.xml` 은 바꾸고 지운다. 어댑터가 든 dispatcher 파일은 프레임워크 모양이 아니므로 옮겨 불러온다 | 일부 자동 + 확인 | FW 5.1절, `sbmig/fwupgrade/webplan.py` |
| 4.1 어댑터 빈 | `@Bean` 으로 등록한다 | 위 1 개요 행과 같다 | 다르게 적용 | FW 5.1, 6절 |
| 4.2 UI 전용 주소 패턴 | `web.xml` 의 UI 전용 서블릿 매핑을 `{fw}.web.mvc.url-pattern` 으로 옮긴다 | 그 dispatcher 파일이 mvc 모양이면 매핑을 `{fw}.web.mvc.url-pattern` 으로 쓴다. 모양이 아니면 파일을 옮겨 불러오고, 핸들러 매핑의 키가 그 dispatcher 의 주소 안에 있으면 order 를 넣어 응답하게 한다(`order-set`, 아니면 `order-not-set`) | 일부 자동 + 확인 | FW 5.1절, `knowledge/fwupgrade/rules.yml`(`dispatcher.carried_mapping_order`), `sbmig/fwupgrade/webplan.py` |
| 5 주요 변경 요약 | 위 항목의 요약 | 위 행들과 같다. 웹 모듈마다 `single-dispatcher` 항목이 주소를 확인하라고 알린다 | 확인 항목으로 안내 | FW 5.2절, `sbmig/fwupgrade/pipeline.py` |

## 4. Redis 모듈 가이드

| 가이드 위치 | 가이드가 요구하는 것 | sbmig 가 하는 것 | 구분 | 근거 |
|---|---|---|---|---|
| 1 개요 | ConnectionFactory 와 RedisTemplate 은 Redis starter 가, DAO 빈은 사용자가 만든다 | 셋 다 XML 정의를 그대로 둔다 | 다르게 적용 | FW 2.1, 6절 |
| 2 pom: starter | `spring-data-redis` 와 jedis 대신 `spring-boot-starter-data-redis` 를 넣는다. jedis 를 쓰려면 Lettuce 를 빼고 jedis 를 넣는다 | starter 를 넣지 않는다. 선언된 `spring-data-redis` 와 jedis 는 Boot BOM 이 관리하므로 명시 버전을 지워 Boot 버전을 쓰게 한다. XML 의 jedis 연결 팩토리가 그대로 쓰인다 | 일부 자동 + 확인 | FW 4절 P4, `sbmig/fwupgrade/pomplan.py`(`_managed_versions`) |
| 2 pom: 모듈 버전 | Redis 모듈을 Spring Boot 버전으로 | 계열 버전 올리기. 릴리스가 없으면 `REMOVED_MODULE` | 자동 적용 | FW 4절 P2 |
| 3 삭제 대상 | 연결 팩토리, RedisTemplate, DAO 빈 정의를 지운다 | 지우지 않는다(`XML_BEANS_KEPT`) | 다르게 적용 | FW 6절 |
| 4.1 연결 팩토리, RedisTemplate | `spring.data.redis.*` 키와 Lettuce 풀 키로 바꾼다. 키 직렬화 설정이 있다 | 키를 쓰지 않는다. XML 정의의 호스트, 포트, 비밀번호 자리표시자와 직렬화 설정이 그대로 남는다 | 다르게 적용 | FW 6절 |
| 4.2 DAO 빈 | `@Bean` 으로 등록한다 | XML 에 같은 이름으로 남긴다 | 다르게 적용 | FW 6절 |
| 5 주요 변경 요약 | 위 항목의 요약 | 위 행들과 같다 | 다르게 적용 | |

## 5. EAI 연계 모듈 가이드

| 가이드 위치 | 가이드가 요구하는 것 | sbmig 가 하는 것 | 구분 | 근거 |
|---|---|---|---|---|
| 1 개요 | 매니저 빈은 사용자가 `@Configuration` 으로 등록한다. 메시지 전송 activity 가 그 빈을 쓴다 | 매니저 빈 정의를 XML 에 그대로 둔다 | 다르게 적용 | FW 2.1, 6절 |
| 2 pom: 모듈 버전 | EAI 연계 모듈을 Spring Boot 버전으로 | 계열 버전 올리기. 릴리스가 없으면 `REMOVED_MODULE` | 자동 적용 | FW 4절 P2 |
| 2 pom: 어댑터 아티팩트 | 쓰는 어댑터 아티팩트 하나를 넣는다 | 더하거나 바꾸지 않는다. 프로젝트가 선언한 그대로다 | 하지 않음 | `sbmig/fwupgrade/pomplan.py` |
| 3 삭제 대상 | `web.xml`, `applicationContext.xml`, 매니저 빈 정의를 옮긴다 | `web.xml` 은 바꾸고 지운다. 컨텍스트 XML 과 매니저 빈은 남긴다 | 다르게 적용 | FW 5, 6절 |
| 4.1 매니저 빈 | 속성 파일 경로, 브로커 이름, 주기를 `application.properties` 의 사용자 키로 옮기고 `@Value` 로 주입해 같은 빈 이름으로 등록한다 | 키를 만들지 않는다. XML 정의가 속성, destroy 메서드, 자리표시자와 함께 같은 이름으로 남는다(서비스 XML 이 찾는 이름) | 다르게 적용 | FW 6절 |
| 5 주요 변경 요약 | 위 항목의 요약 | 위 행들과 같다 | 다르게 적용 | |

## 6. 모듈 빈을 쓰는 프로젝트에서 사람이 확인할 것

1. 애플리케이션을 기동해 모듈 빈이 만들어지는지 본다. 빌드 게이트는 기동 오류를 보지 않는다.
2. pom 의 MyBatis 와 MyBatis-Spring 버전이 Spring 7 에서 동작하는 버전인지 본다(Boot BOM 이 관리하지 않아 그대로 둔다).
3. UI 연계 모듈과 EAI 연계 모듈의 벤더 아티팩트가 jakarta 빌드인지 본다.
4. `DISPATCHER_CARRIED` 항목의 dispatcher 주소(UI 전용 주소 패턴 포함)를 열어 본다.
5. MongoDB 조회 결과를 쓰는 코드(`MONGO_OPTIONAL`)를 본다.

## 확인하는 법

```
grep -n "starter" sbmig/fwupgrade/pomplan.py | head
grep -n "attributes" -A2 knowledge/fwupgrade/rules.yml
```
