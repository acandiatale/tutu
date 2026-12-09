# 처리 방법 `upgrade` 에서 트랜잭션 관리자가 여러 개일 때 (`TX_MANAGERS`)

> 다루는 것: 업그레이드한 애플리케이션의 XML 에 트랜잭션 관리자가 둘 이상일 때 생기는 문제, sbmig 가 관리자와 `<tx:annotation-driven>` 선언을 세는 규칙, 모듈마다 내리는 판단(설정 한 줄과 확인 항목), 규칙 키, 보고서 문장, 진단, 고칠 자리.
> 언제 읽나: 보고서에 확인 항목 `TX_MANAGERS` 가 있을 때, `application.properties` 에 `TransactionAutoConfiguration` 을 끄는 줄이 있을 때, 업그레이드한 애플리케이션에서 `@Transactional` 호출이 `NoUniqueBeanDefinitionException` 으로 실패하거나 다른 관리자로 실행될 때.
> 함께 읽을 파일: [16-framework-upgrade.md](16-framework-upgrade.md)(처리 방법 `upgrade` 전체), [13-framework-projects.md](13-framework-projects.md)

규칙의 원문은 `docs/FW-UPGRADE.md` 6.4절, 계약은 `docs/INTERFACES.md` 의 해당 절이다. 코드는 `sbmig/fwupgrade/transactions.py`
(`survey`, `decide`)와 `sbmig/fwupgrade/pipeline.py` 의 `_transaction_props`(설정 줄과 항목을 쓰는 곳)다.

## 1. 무엇이 문제인가

업그레이드한 웹 모듈은 Spring Boot 애플리케이션이 되고, 남긴 XML 을 `@ImportResource` 로 불러온다. 같은 이름의 빈은 나중 정의가
이기게 둔다(`spring.main.allow-bean-definition-overriding=true`, 규칙 `boot.xml_import_props`).

이때 Spring Boot 의 `TransactionAutoConfiguration` 이 `@EnableTransactionManagement` 를 켠다. 이 설정이 등록하는 트랜잭션
어드바이저는 `<tx:annotation-driven>` 이 등록하는 빈과 이름이 같아서(`org.springframework.transaction.config.internalTransactionAdvisor`)
XML 의 것을 덮어쓴다. Spring Boot 의 어드바이저는 관리자 이름을 모르고 컨텍스트에서 `TransactionManager` 타입 하나를 찾는다.

Spring Boot 4.1.0 에서 애플리케이션을 띄우고 `@Transactional` 메서드를 호출해 잰 결과다.

| XML | 규칙이 없을 때(자동 설정이 클래스패스에 있음) | 자동 설정을 끈 뒤 |
|---|---|---|
| 관리자 하나, 선언이 그 관리자를 가리킴 | 그 관리자 | 그 관리자 |
| 관리자 둘, `primary` 없음, 선언이 하나를 가리킴 | 호출마다 `NoUniqueBeanDefinitionException`(애플리케이션은 뜬다) | 선언이 가리킨 관리자 |
| 관리자 둘, 다른 쪽이 `primary` | 다른 관리자로 조용히 실행 | 선언이 가리킨 관리자 |
| 관리자 둘, 가리킨 쪽이 `primary` | 가리킨 관리자 | 가리킨 관리자 |
| 관리자 둘, 선언 없음 | `NoUniqueBeanDefinitionException`(예전에는 어노테이션이 무시됐다) | 트랜잭션 없음(예전과 같다) |

이 자동 설정은 war 에 `spring-boot-jdbc`(JDBC 스타터)나 JPA 가 있을 때만 클래스패스에 있다. 데이터소스를 `spring.datasource.*` 로
옮기면 JDBC 스타터가 들어간다. 없는 클래스를 끄는 줄은 Spring Boot 가 받아들인다.

데이터소스를 XML 에 남긴 결과물에는 업그레이드가 `spring-jdbc` 만 넣으므로 이 자동 설정이 없다. 그때는 줄이 없어도
XML 의 선언이 쓰인다(잰 결과: 다른 쪽이 `primary` 여도 선언이 가리킨 관리자). 그래도 줄은 쓴다. 프레임워크나
프로젝트가 JDBC 스타터(MyBatis 스타터, JPA 도 같다)를 끌어오는지는 업그레이드할 때 알 수 없어서다.

## 2. 보는 범위

- 업그레이드가 Spring Boot 애플리케이션으로 **만드는** 웹 모듈만 본다. 처음부터 Spring Boot 애플리케이션이던 모듈은 보지 않는다
  (그 모듈의 `application.properties` 는 고치지 않는다).
- **보는 파일**: 그 애플리케이션의 컨텍스트에 남고 업그레이드가 읽은 Spring XML, 마지막 내용 그대로. 남긴 루트 컨텍스트 파일과
  모듈 안에서 그 파일이 불러오는 파일, 옮겨 불러오는 dispatcher 파일이다.
- 읽지 않고 그대로 불러오는 파일(읽지 못한 파일, 모듈 밖 `classpath:` 위치, 패턴)은 보지 않는다. 판단은 본 것으로만 한다.
- XML 은 `contextxml.parse_xml` 이 읽은 결과만 쓴다. 따로 원문을 훑지 않으므로 XML 크기 제한과 엔티티 거부가 그대로 적용된다.

## 3. 트랜잭션 관리자를 세는 규칙

이름 있는 빈 정의(최상위나 중첩 `<beans profile>` 안. 안쪽 빈과 `abstract="true"` 는 아니다) 가운데 다음 하나에 해당하면 관리자다.

| 기준 | 내용 | 규칙 키 |
|---|---|---|
| (a) 클래스 | 클래스 단순 이름이 이 낱말로 끝난다 | `transactions.manager_class_suffixes` (기본 `TransactionManager`) |
| (b) 선언 | `tx:annotation-driven` 이나 `tx:advice` 의 `transaction-manager` 가 가리킨다. 속성이 없으면 `transactionManager` | 없음 |
| (c) 참조 | 다른 빈이 이 이름의 속성으로 가리킨다(`<property ref>`, `<ref bean>`, `p:…-ref`) | `transactions.manager_ref_properties` (기본 `transactionManager`) |

바로잡는 규칙:

- `<alias>` 와 `name` 속성의 여러 이름은 관리자 하나다.
- `transactions.jta_wrappers`(기본 `JtaTransactionManager`, 단순 이름의 끝으로 맞춘다) 빈이 `transactionManager`, `userTransaction`
  속성이나 생성자로 받는 빈은 JTA 서버의 객체라서 세지 않는다. 흔한 Atomikos 모양(`UserTransactionManager` + `JtaTransactionManager`)은
  관리자 하나다.
- (b), (c) 가 가리키는 이름을 본 파일 어디에서도 정의하지 않으면 다른 곳에 정의된 관리자로 센다.
- `<tx:jta-transaction-manager/>` 는 `transactionManager` 를 정의한다.
- `tx:` 는 접두어가 아니라 네임스페이스 주소로 판단한다. `mvc:annotation-driven` 은 선언이 아니다.
- `${…}`, `#{…}` 가 든 이름은 따라가지 않는다(실행 때 정해진다).
- 같은 이름을 두 번 정의하면 나중 정의로 판단한다(덮어쓰기와 같다).

**선언**은 본 파일의 `tx:annotation-driven` 요소와 그 요소가 가리키는 관리자다.

## 4. 모듈마다 내리는 판단

| 관리자 수(M), 선언 수(D) | `application.properties` | 확인 항목 `TX_MANAGERS` |
|---|---|---|
| M < 2 | 바꾸지 않는다(이 규칙이 없을 때와 바이트까지 같다) | 없음 |
| M >= 2, D >= 1, `primary="true"` 관리자가 하나뿐이고 모든 선언이 그 관리자를 가리킴 | 바꾸지 않는다 | 없음 |
| M >= 2, D >= 1, 그 밖 | `spring.autoconfigure.exclude` 에 `boot.tx_declared_excludes` 의 클래스를 쓴다 | `declaration-kept: <관리자들>` |
| 위와 같지만 줄을 쓸 수 없음 | 바꾸지 않는다 | `declaration-replaced: <관리자들>` |
| M >= 2, D = 0 | 바꾸지 않는다 | `no-declaration: <관리자들>` |

- 선언들이 서로 다른 관리자를 가리키면 항목에 `; declarations-differ: <이름들>` 이 붙는다. 컨텍스트가 하나라 먼저 읽힌 선언만 적용된다.
- **줄을 쓸 수 없는 경우**: 규칙 목록이 비었을 때(끈 것), 프로젝트의 `application.properties`(또는 업그레이드의 앞선 설정)가 이미
  이 키를 다른 값으로 정했을 때. 기존 줄은 고치지 않는다(`WEB_FOLLOWUP` `already-set` 이 따로 남는다). 기존 값에 우리 클래스가 이미
  모두 있으면 선언이 살아 있으므로 `declaration-kept` 다.
- **키는 하나다.** DataSource 빈이 없어 datasource 자동 설정을 끄는 줄(`boot.no_datasource_excludes`)도 쓰는 모듈이면 한 줄에 두
  목록을 쓴다. datasource 클래스가 먼저 오고, 주석도 둘을 함께 말하는 한 줄이다.
- 항목의 파일은 첫 선언이 있는 XML(선언이 없으면 첫 관리자를 정의한 XML)이다. 항목 글에는 이름만 있고, 이름 문자로 된 짧은 이름만 쓴다.

**하지 않는 것**: XML 파일은 고치지 않는다. 어떤 빈에도 `primary` 를 붙이지 않는다. Java 클래스를 만들지 않는다. XML 수정은 조사가
모든 것을 보지 못한 곳에서 애플리케이션을 멈추게 하는 변경이고, 생성한 `TransactionManagementConfigurer` 는 프레임워크나 프로젝트에
이미 하나가 있으면 실패한다. 자동 설정을 끄면 XML 의 선언이 예전 애플리케이션처럼 동작하므로, 관리자를 잘못 둘로 세어도 예전보다
나빠지지 않는다.

## 5. 규칙 키 (`knowledge/fwupgrade/rules.yml`)

| 키 | 기본값 | 뜻 |
|---|---|---|
| `boot.tx_declared_excludes` | `org.springframework.boot.transaction.autoconfigure.TransactionAutoConfiguration` | 끌 자동 설정의 전체 이름. 대상 Boot 의 jar 에서 읽은 이름이다 |
| `transactions.manager_class_suffixes` | `TransactionManager` | 3절 (a) |
| `transactions.manager_ref_properties` | `transactionManager` | 3절 (c) |
| `transactions.jta_wrappers` | `JtaTransactionManager` | JTA 서버 객체를 받는 빈 |

회사 덧씌우기(`upgrade.rules`)로 끄려면 `boot: {tx_declared_excludes: null}` 을 쓴다. 덧씌우기의 목록은 원래 목록에 **더해지므로**
빈 목록 `[]` 으로는 꺼지지 않는다.

## 6. 보고서

한국어 안내서와 영어 보고서 모두 업그레이드 절의 「직접 확인해 주세요」에 묶음 「XML에 여러 개 있는 트랜잭션 관리자」("Several transaction
managers")가 있고, 사유마다 문장이 있다(`sbmig/report/guide_ko.py`, `sbmig/report/markdown.py` 의 사유 표).

| 사유 | 요청자가 할 일 |
|---|---|
| `declaration-kept` | 자동 설정을 껐다는 사실과 위치. `@Transactional` 메서드가 예전 관리자로 실행되는지 확인한다 |
| `declaration-replaced` | 자동 설정을 끄지 못했다. 결과물에 JDBC 스타터나 JPA 가 있으면 선언 대신 Spring Boot 설정이 적용된다. `spring.autoconfigure.exclude` 에 `TransactionAutoConfiguration` 을 직접 넣는다 |
| `declarations-differ` | 먼저 읽힌 선언만 적용된다. 어느 선언이 적용되는지 확인한다 |
| `no-declaration` | 결과물에 JDBC 스타터나 JPA 가 있으면 예전에 무시되던 `@Transactional` 이 적용된다. 쓰는 코드가 있으면 관리자 이름을 지정한다 |

## 7. 진단

| 보이는 것 | 뜻과 할 일 |
|---|---|
| `@Transactional` 호출마다 `NoUniqueBeanDefinitionException`, 항목 `declaration-replaced` | 줄을 쓰지 못했다. 기존 `spring.autoconfigure.exclude` 에 클래스를 더한다 |
| 같은 예외, 항목 `no-declaration` | 예전에 트랜잭션이 없던 코드다. `@Transactional("관리자")` 로 이름을 주거나 어노테이션을 뺀다 |
| 같은 예외, 항목 없음 | 관리자 하나는 보지 못한 파일(모듈 밖 XML, 패턴)에 있다. 그 파일을 확인하고 줄을 직접 넣는다 |
| 다른 관리자로 실행됨, 항목 없음 | 위와 같다. `primary` 관리자가 보지 못한 파일에 있을 수 있다 |
| 항목 `declaration-replaced` 나 `no-declaration` 이 있는데 예외가 없음 | 결과물에 `spring-boot-jdbc` 가 없어 자동 설정이 없다. XML 의 선언대로 동작하므로 할 일이 없다 |
| 줄이 있는데 트랜잭션 없이 실행됨 | 선언이 꺼진 프로필 안에 있다. 그 프로필을 켜거나 선언을 프로필 밖으로 옮긴다 |

## 8. 고칠 자리

- 세는 규칙: `sbmig/fwupgrade/transactions.py` 의 `survey`. 판단: `decide`.
- 설정 줄, 키 합치기, 이미 정한 키: `sbmig/fwupgrade/pipeline.py` 의 `_transaction_props`, `_exclude_value`. 보는 파일 모으기는 같은 파일의
  `_web_module`(`seen`).
- 항목 코드: `sbmig/fwupgrade/model.py` 의 `ITEM_CODES`. 문장: 두 보고서의 사유 표와 묶음 표. 새 사유는 `TX_REASONS` 와 두 표에 함께 넣는다.

## 확인하는 법

```
grep -n "TX_REASONS\|def survey\|def decide" sbmig/fwupgrade/transactions.py
grep -n "tx_declared_excludes" -B3 -A12 knowledge/fwupgrade/rules.yml
.venv/bin/python -m pytest -q tests/fwupgrade/test_transactions.py tests/fwupgrade/test_transactions_pipeline.py
.venv/bin/python -m pytest -q -m integration tests/fwupgrade/test_pipeline_boot_tx.py
```

픽스처 `fixtures/projects/fw-upgrade-txmanagers` 는 관리자 둘과 선언 하나로 실제 파이프라인을 돈다(`scripts/e2e.py --only fw-upgrade-txmanagers`).
