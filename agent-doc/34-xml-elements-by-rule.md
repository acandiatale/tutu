# 34. XML 요소를 규칙으로 Java 로 옮기기

XML 빈 정의를 Java 설정으로 옮기는 단계([26](26-xml-beans-to-java.md))가 LLM 에 맡기지 않는 요소 가운데 몇 가지를 정해진
규칙으로 옮기는 부분을 설명한다. 계약은 `docs/INTERFACES.md` 의 "v2.1z-fj" 절과
"v2.1z-gc" 절(예약 작업)이다.

## 1. 왜 있는가

- XML 파일은 요소가 하나라도 남으면 지워지지 않고, 애플리케이션 클래스의 `@ImportResource` 도 남는다.
- LLM 에 맡기지 않는 요소가 그 한 줄이 되는 일이 많다. 실제 프레임워크 업그레이드 실행에서 빈 3 개는 Java 로 갔는데 `<alias>`
  한 줄 때문에 파일이 남았다. 업그레이드가 datasource 빈을 `spring.datasource.*` 속성으로 옮기면서, 예전 id 로 찾는 빈을 위해
  써 넣는 줄이다([16](16-framework-upgrade.md)). 가리키는 빈이 그 파일에 없어서 LLM 에는 맡기지 않는다.
- 이런 요소 가운데 뜻이 정확히 같은 Java 형태가 있는 것은 LLM 없이 옮긴다.

## 2. 대상과 Java 형태

최상위 요소만 본다. 파일의 이유가 비어 있거나 `nothing-offered` 인 파일에서만 옮긴다.

| 요소 | 조건 | Java |
|---|---|---|
| `<alias name="T" alias="A"/>` | 남는 이유가 `alias-target-stays` 이고 같은 파일에 남는 어떤 요소도 `T` 를 정의하지 않는다(옮기는 `task:scheduler` 를 가리키는 별칭은 함께 옮긴다). 속성은 이 둘뿐이고 값에 `${` 나 `#{` 가 없다 | 별칭 등록 클래스 하나. `registry.registerAlias("T", "A")` 를 파일에 적힌 순서로 부른다 |
| `context:annotation-config` | 속성과 자식이 없다 | 쓰지 않는다. Boot 컨텍스트에 같은 처리기가 이미 있다 |
| `context:component-scan` | `base-package` 가 글자 그대로의 패키지 목록이다. 다른 속성과 필터는 3 절 표에 있는 것만 있다 | `@ComponentScan(...)` 한 줄. 기본값은 쓰지 않는다 |
| `aop:aspectj-autoproxy` | 자식이 없고 속성은 `proxy-target-class`, `expose-proxy` 뿐이다 | `@EnableAspectJAutoProxy`. 값이 `true` 인 속성만 쓴다 |
| `task:scheduler` | 속성은 `id` 와 `pool-size` 뿐이다. 같은 이름을 애플리케이션의 다른 XML 요소가 정의하지 않는다 | 같은 이름의 `ThreadPoolTaskScheduler` `@Bean` |
| `task:scheduled-tasks` | 속성은 `scheduler` 뿐이고 자식 `task:scheduled` 가 모두 3 절의 조건에 맞는다 | 작업을 등록하는 `ContextLifecycleScheduledTaskRegistrar` `@Bean` |

## 3. 요소마다 옮기는 것

### component-scan

| XML | Java |
|---|---|
| `base-package` (쉼표, 세미콜론, 공백으로 나눈 목록) | `basePackages` |
| `use-default-filters="false"` | `useDefaultFilters = false` |
| `resource-pattern` | `resourcePattern` |
| `scoped-proxy` (`no`, `interfaces`, `targetClass`) | `scopedProxy` |
| `name-generator`, `scope-resolver` | `nameGenerator`, `scopeResolver` (클래스 리터럴) |
| `include-filter`, `exclude-filter` 의 `annotation`, `assignable`, `custom` | `@ComponentScan.Filter` 의 `classes` |
| `include-filter`, `exclude-filter` 의 `regex`, `aspectj` | `@ComponentScan.Filter` 의 `pattern` |

클래스 이름은 클래스 리터럴로 쓴다. 같은 모듈의 소스에 public 으로 있는 클래스이거나 Spring 의 스테레오타입, 웹 바인딩,
컨텍스트 어노테이션 패키지의 클래스일 때만 옮긴다. 값에 플레이스홀더가 있거나, 표에 없는 속성이나 자식이 있거나, 값 앞뒤에
공백이 있으면 그 요소는 XML 에 그대로 남는다(이유 `namespace-element`). `annotation-config` 속성은 읽지 않는다.

### 예약 작업

Spring 의 파서가 만드는 객체를 그대로 만든다. `@EnableScheduling` 은 쓰지 않는다.

| XML | Java |
|---|---|
| `task:scheduler` 의 `pool-size` (1 이상의 십진수, 없어도 된다) | `setPoolSize` |
| `task:scheduled` 의 `cron` | `CronTask` |
| `task:scheduled` 의 `fixed-delay`, `fixed-rate` (밀리초, 십진수) 와 `initial-delay` | `IntervalTask`. `initial-delay` 가 없으면 0 |
| `ref`, `method` | 이름으로 찾은 빈의 메서드를 부르는 `ScheduledMethodRunnable` |
| `task:scheduled-tasks` 의 `scheduler` | 이름으로 찾은 스케줄러. 없으면 Spring 이 작업 전용 스레드 하나를 쓴다 |

- 작업마다 `cron`, `fixed-delay`, `fixed-rate` 가운데 정확히 하나가 있어야 한다. `trigger`, 플레이스홀더, SpEL, 빈 값, 앞뒤
  공백이 있으면 남는다. 작업 하나를 옮길 수 없으면 그 `task:scheduled-tasks` 전체가 XML 에 남는다.
- 작업이 부르는 빈은 Java 에 있어도 XML 에 있어도 된다. 종료할 때는 작업이 먼저 멈추고 그 빈이 없어진다.

## 4. Java 가 놓이는 곳

- XML 파일마다 설정 클래스는 하나다([26](26-xml-beans-to-java.md) 의 대상 클래스).
- LLM 의 답이 반영된 파일: 답이 쓴 설정 클래스의 `@Configuration` 줄 바로 위에 어노테이션 줄을 넣는다. 그런 줄이 하나만 있지
  않으면 넣지 않고 요소를 XML 에 둔다.
- 답이 없는 파일: 본문이 빈 설정 클래스를 직접 쓴다. `annotation-config` 만 있던 파일에는 클래스를 만들지 않는다.
- 별칭은 설정 클래스 옆의 `<설정 클래스 이름>Aliases` 클래스가 등록하고, 설정 클래스가 `@Import` 로 가져온다. 빈이 아니라
  `ImportBeanDefinitionRegistrar` 다. 별칭은 빈이 만들어지기 전에 있어야 해서 빈 정의를 읽는 동안 등록한다.
- 스케줄러와 예약 작업은 설정 클래스 옆의 `<설정 클래스 이름>Scheduling` 클래스에 `@Bean` 메서드로 쓴다. 설정 클래스는 LLM 이 쓴
  글일 수 있어서 메서드를 넣지 않는다. 이 클래스는 컴포넌트 스캔이 찾는다. `task:` 요소만 있던 파일에는 이 클래스만 만든다.
- 한 파일의 `aspectj-autoproxy` 여러 개는 어노테이션 하나가 된다.
- 프롬프트와 답 검사는 그대로다. 이 요소들은 LLM 에 보이는 XML 에서 전과 같이 「남는 요소」 다.

## 5. 실행

- LLM 에 물을 것이 없어도 규칙으로 옮길 요소가 있으면 반영과 빌드로 간다. 전에는 `nothing-to-ask` 로 끝났다.
- 답이 없거나 거절된 파일도 규칙 요소는 옮긴다. 그때 맡겼던 빈의 남는 이유는 `no-answer`, `llm-error`,
  `answer-rejected` 가운데 하나다.
- 빌드가 실패해 파일이 지목되면 그 파일의 답과 규칙 요소를 함께 되돌린다. 규칙으로 넣은 줄에서 난 컴파일 오류로는 다시 묻지
  않는다.
- 요소가 모두 빠진 XML 은 지우고, 그 파일을 가져오던 `<import>` 와 `@ImportResource` 의 위치도 뺀다. 이 부분은 전과 같다.
- 한도, 커밋, 되돌리기는 [26](26-xml-beans-to-java.md) 과 같다.

## 6. 기록과 보고서

- `out/<run id>/beanjava/record.json` 의 파일 행에 `by_rule`(옮긴 요소의 태그 목록)이 있고, `counts` 에 `elements_rule` 이 있다.
- 보고서는 규칙으로 옮긴 요소를 따로 적는다(옮긴 형태와 띄워서 확인할 것). 빈은 옮기지 않고 요소만 옮긴 실행도 `applied` 다.
- 플래그는 그대로 `bean-java-applied` 다.

## 7. 원래와 같은 것, 다른 것

| 항목 | 내용 |
|---|---|
| 스캔으로 등록되는 클래스와 이름 | 같다. 원래와 결과를 띄워 비교했다 |
| 스캔한 클래스와 이름이 같은 `<bean>` | 두 쪽 모두 `<bean>` 정의가 이긴다 |
| 애스펙트 | 같은 프록시가 만들어진다 |
| 별칭 | `getBean(별칭)` 이 대상 빈과 같은 객체다. 다른 파일의 `ref` 와 `@Qualifier` 로도 찾는다 |
| 예약 작업 | 스케줄러의 이름, 풀 크기, 스레드 이름과 작업의 시각, 대상 빈, 메서드가 같다. 원래와 결과를 띄워 비교했다 |
| 작업 객체 | XML 은 작업 객체마다 이름 없는 빈을 따로 등록한다. Java 는 등록기 안에서 만든다 |
| 등록 순서 | 다르다. 스캔한 클래스가 XML 요소의 자리가 아니라 명시한 정의들보다 먼저 등록된다. `@Order` 없이 `List` 로 주입받는 순서가 달라질 수 있다 |

## 8. 한계

- `tx:annotation-driven`, `context:property-placeholder`, `aop:config`, `mvc:`, `cache:`, `task:executor`,
  `task:annotation-driven`, 프레임워크의 요소는 옮기지 않는다.
- 업그레이드가 XML 에 두기로 한 빈(datasource, 트랜잭션 매니저 등)과 그 빈을 가리키는 고정된 별칭은 그대로 남는다.
- 대상이 같은 파일의 다른 별칭인 별칭은 남는다.
- `name-generator`, `scope-resolver`, `scoped-proxy`, `custom` 과 `aspectj` 필터는 만든 글만 확인했고 띄워 보지는 않았다.
- `task:scheduled-tasks` 안에 주석으로 막아 둔 작업은 요소와 함께 없어진다.
- 프로젝트의 Java `@Bean` 이 옮기는 스케줄러와 같은 이름을 쓰는지는 보지 않는다. cron 식이 맞는지도 보지 않는다.
- 예약 작업은 회사 프로젝트로 확인하지 않았다.
- 애플리케이션은 이 단계에서 띄우지 않는다. 띄워서 확인할 것은 보고서가 적는다.

## 9. 코드 자리

| 파일 | 하는 일 |
|---|---|
| `sbmig/beanjava/elements.py` | 옮길 수 있는 요소 가리기(`rule_form`), 어노테이션 줄과 클래스 글 만들기 |
| `sbmig/beanjava/survey.py` | 요소마다 규칙 형태 붙이기, 별칭 등록 클래스와 스케줄링 클래스의 이름 정하기 |
| `sbmig/beanjava/plan.py` | 규칙 요소를 편집 계획에 넣기 |
| `sbmig/loop/beanjava_step.py` | 물을 것이 없는 실행의 반영과 빌드, 되돌리기 |
| `sbmig/report/beanjava.py` | 보고서 문장 |

예제는 `fixtures/projects/spring-xml-beanjava-scan` 이다.
