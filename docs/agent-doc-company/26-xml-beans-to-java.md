# XML 빈 정의를 LLM 으로 Java 설정 클래스로 옮기기 (`beanjava.enabled`)

> 다루는 것: 실행이 만든 Spring Boot 애플리케이션 클래스가 `@ImportResource` 어노테이션으로 불러오는 Spring XML 의 빈 정의를, 빌드가 통과한 뒤 LLM 이 Java 설정 클래스로 다시 쓰고 빌드가 다시 통과할 때만 남기는 단계. 언제 도는지, 어떤 파일과 빈을 맡기고 무엇을 XML 에 남기는지, 답 검사, 빌드와 되돌리기, 기록 읽는 법, 이유 코드, 끄는 법, 결과에서 확인할 것, 코드 자리, 픽스처 추가.
> 언제 읽나: `bean-java-applied` 플래그나 `bean-java-unconfirmed` 플래그가 보일 때, 보고서의 「XML 빈 설정을 Java 설정으로 옮겼습니다」 절이나 「XML 빈 설정」 절을 설명해야 할 때, 어떤 빈이 왜 XML 에 남았는지 볼 때.
> 함께 읽을 파일: [16-framework-upgrade.md](16-framework-upgrade.md), [15-framework-conversion.md](15-framework-conversion.md), [06-company-rules-restructure.md](06-company-rules-restructure.md), [21-framework-port.md](21-framework-port.md), [05-llm-gateway-and-prompts.md](05-llm-gateway-and-prompts.md)

규칙 전체는 `docs/INTERFACES.md` 의 "v2.1z-dv" 절에 있다. 이 파일은 진단에 필요한 것만 쓴다.
프레임워크의 실제 이름은 저장소 어디에도 쓰지 않는다.

## 1. 무엇을 하나, 왜 있나

업무 쪽 요청은 이렇습니다. 결과 프로젝트가 프로젝트의 Spring XML 빈 정의를 불러오기만 하지 말고 Java 코드로도 갖고
있어야 합니다. 대상은 Spring 빈 정의 XML 하나입니다. `web.xml` 파일과 SQL 매퍼 XML 파일은 대상이 아닙니다.

생성한 애플리케이션 클래스가 XML 을 불러오는 처리 방법은 셋이고, 셋 모두에 같은 단계가 돕니다.

- 프레임워크 업그레이드(`upgrade`): `sbmig/fwupgrade/templates/Application.java.j2` 템플릿으로 만든 클래스.
- 전체 진행의 재구성: `sbmig/restructure/templates/Application.java.j2` 템플릿으로 만든 클래스. XML 복사본은 boot 모듈의
  `src/main/resources/legacy-config/` 아래에 있습니다.
- 사내 규정 전환(`convert`): `sbmig/fwconvert/skeleton.py` 모듈이 만든 클래스. 전환이 옮긴 컨텍스트 파일을 불러옵니다.

단계는 이렇게 합니다.

1. 실행의 마지막 빌드가 통과한 뒤, 애플리케이션 클래스가 불러오는 XML 파일을 찾고 최상위 요소마다 LLM 에 맡길지 정합니다.
2. 맡길 요소가 있는 파일마다 LLM 에 한 번 묻습니다. 답은 Java 설정 클래스 하나입니다(도우미 파일 하나까지).
3. 답을 검사하고, 받아들인 답으로 XML 에서 옮긴 요소를 잘라 내고 Java 파일을 씁니다. 커밋 하나를 만들고 실행의 최종
   빌드를 다시 합니다.
4. 빌드가 통과한 XML 파일만 남깁니다. 아니면 그 파일을 되돌립니다.

두 원칙이 있습니다. 컴파일 오류 없이 틀릴 수 있는 것은 LLM 에 아예 맡기지 않습니다(규칙으로 XML 에 남깁니다).
그리고 빌드가 통과한 것만 남깁니다. 애플리케이션은 띄워 보지 않습니다.

판정(종료 코드, `build=`, `success`)은 바꾸지 않습니다. 예외는 하나, 트리를 되돌리지 못한 경우(7절 `unconfirmed`)입니다.

## 2. 언제 돌고 언제 흔적이 없나

자리는 `Orchestrator.step_finish` 안입니다. 프레임워크 클래스 옮겨 쓰기 단계 다음, 라이브러리 마무리 단계 앞입니다.
그래서 마무리, 버전 정리, 산출물 비교가 최종 소스를 봅니다. 타이밍 키 이름은 `bean_java` 입니다.

애플리케이션 클래스는 이번 실행이 만든 것만 봅니다. 흐름마다 자기 기록에서 경로를 넘깁니다. 업그레이드가 쓴 Java
파일 가운데 `@ImportResource` 어노테이션이 있는 것, 재구성이 만든 Java 파일, 전환의 애플리케이션 클래스입니다. 업로드한
프로젝트에 원래 있던 클래스(이미 Spring Boot 인 프로젝트, 업그레이드의 Boot 모양 모듈)는 보지 않습니다.

| 이유 | 흔적 | 뜻 |
|---|---|---|
| `switch-off` | 없음 | 설정 `beanjava.enabled` 값이 false |
| `not-a-migration` | 없음 | 흐름이 `remediation`, dry run, `--stop-after`, 중단된 실행, 멈춤 요청 |
| `no-application` | 없음 | 이번 실행이 만든 클래스 가운데 XML 을 불러오는 클래스가 없다 |
| `build-not-passed` | `skipped` | 마지막 빌드가 통과하지 않았다 |
| `no-llm` | `skipped` | LLM 을 쓸 수 없다(꺼짐, 연결 오류, 설정 오류, 예산 없음) |

흔적이 없다는 것은 `report.json` 의 `bean_java` 값이 null 값이고, 파일, 플래그, 보고서 문장이 없다는 뜻입니다. 저널에는
`bean_java` 이벤트 하나가 `status: none` 표시와 이유를 담고 남습니다. 단계가 시작된 뒤 트리를 건드리기 전에 끝나는 이유도
`skipped` 입니다. `tree-dirty`(커밋되지 않은 변경), `no-llm`(LLM 클라이언트를 만들지 못함), `no-module`(
`sbmig/beanjava/` 패키지를 불러오지 못함)입니다.

## 3. 어떤 파일을 맡기나

조사는 `sbmig/beanjava/survey.py` 모듈이 합니다. 파일을 읽기만 하고 아무것도 쓰지 않습니다. 프로젝트 파일은 믿을 수 없는
입력으로 봅니다. 링크는 따라가지 않고, 크기 상한을 먼저 보고, 엔터티와 DTD 는 풀지 않습니다. 작업량 상한을 넘으면 남은
파일은 `unreadable` 입니다.

위치는 이럴 때만 따라갑니다.

- 접두어 `classpath:` 또는 `classpath*:` 다음에 경로가 오고, 경로에 `*`, `?`, `${`, `#{` 글자가 없다.
- 그 경로의 파일이 애플리케이션 클래스와 같은 모듈의 `src/main/resources` 아래에 있다. 모듈은 클래스 위로 가장 가까운
  `pom.xml` 폴더입니다. `classpath*:` 위치는 꼭 한 곳에서만 맞아야 합니다.
- XML 안의 `<import resource>` 도 같은 규칙으로 따라갑니다. 접두어가 없는 위치는 불러오는 파일 기준의 상대 경로입니다.

나머지 위치는 열지도 고치지도 않습니다. 기록의 `unresolved` 가 그 개수, `unresolved_locations` 가 적힌 그대로의
위치(가려서 50개까지)입니다. 200자 이하이고 경로 글자만 있는 위치만 적습니다. 앞의 `classpath:`, `classpath*:` 는
있어도 없어도 됩니다(`ctx.xml`, `/WEB-INF/ctx.xml` 도 적습니다). `file:` 같은 다른 접두어나 빈칸, `?` 가 든 위치는
개수에만 넣습니다(`unresolved_unnamed`). 영어 보고서는 늘, 한국어 보고서는 옮긴 실행에서만(「찾지 못한 XML 위치」)
10개까지 보여 주고, 10개 밖의 이름과 `unresolved_unnamed` 를 더한 수를 「그 밖에」 로 씁니다.

파일을 묻지 않는 이유(파일은 바이트 그대로 남습니다):

| 이유 | 뜻 |
|---|---|
| `unreadable` | XML 형식이 아니거나, 루트 요소가 `beans` 요소가 아니거나, 글자를 읽을 수 없거나, 작업량 상한을 넘었다 |
| `too-large` | 설정 `beanjava.max_xml_kb` 값(64 KB)보다 크다 |
| `not-checked-for-secrets` | 프롬프트 가림이 파일을 확인하지 못했다 |
| `shared` | 애플리케이션 클래스 둘 이상이 불러온다 |
| `root-defaults` | 루트 요소에 `profile` 속성이나 파일 전체 기본값(`default-lazy-init` 등)이 있다 |
| `nothing-offered` | 맡길 요소가 하나도 없다 |
| `over-limit` | 설정 `beanjava.max_files` 값(40개)을 넘었다 |

## 4. XML 에 남는 빈과 그 이유

`<import>` 요소와 `<description>` 요소는 정의가 아니라서 목록에도 없고 늘 남습니다. 나머지 최상위 요소에 1부터 번호를
매깁니다. LLM 에 맡기는 것은 이름(id 또는 name)이 있는 `<bean>`, `<alias>`, id 가 있는 `util:` 요소뿐이고, 아래 이유가
하나도 없을 때만입니다. 이유는 위에서부터 처음 맞는 것 하나입니다.

| 이유 | 요소 | 남기는 까닭 |
|---|---|---|
| `kept-by-run` | 앞 단계가 XML 에 남겼다고 독자에게 알린 빈 | 그 단계의 설명과 결과가 어긋나지 않게 |
| `nested-beans` | 안쪽 `<beans>` | 프로파일 묶음이라 순서와 조건이 바뀐다 |
| `namespace-element` | 다른 네임스페이스 요소(`context:`, `tx:`, `aop:`, `mvc:`, 프레임워크 것) | Java 로 바꾸면 동작이 달라지기 쉽다 |
| `no-name` | 이름 없는 빈 | 옮긴 뒤 같은 빈인지 확인할 수 없다 |
| `parent-child` | `abstract="true"`, `parent` 속성, 다른 정의가 부모로 가리키는 빈 | 합쳐지는 값이 컴파일 오류 없이 달라진다 |
| `factory-reference` | `&` 글자로 시작하는 참조나 값 | 잰 결과 빌드도 되고 뜨기도 하는데 동작이 달라졌다 |
| `namespace-inside` | 안에 다른 네임스페이스의 요소나 `p:`, `c:` 밖의 속성 | 위와 같다 |
| `method-injection` | `<lookup-method>`, `<replaced-method>` | 위와 같다 |
| `autowire` | 값이 `no`, `default` 둘 다 아닌 autowire 속성 | 위와 같다 |
| `masked-value` | 가림이 값을 바꾸는 요소(비밀번호 같은 값, 이름이 비밀인 `<prop>` 요소의 글, `<value>` 안의 비밀 키 줄, `Password=x;` 모양, 이름에 password, pwd, secret, credential, passphrase 가 든 속성의 글자 값, 이름이 key 인 속성의 글자 값) | 가린 값은 LLM 에 보내지 않는다. 그래서 `passwordMinLength` 같은 속성의 빈도 남는다 |
| `name-defined-twice` | 조사한 파일 어디에서든 같은 이름을 다른 요소가 정의 | 덮어쓰기 순서가 바뀐다. 둘 다 남기고 별칭을 따라 퍼진다 |
| `alias-target-stays` | 가리키는 빈이 같은 파일의 맡긴 요소가 아닌 `<alias>`(다른 이유를 모두 본 뒤 정함) | 별칭은 그 빈과 함께 있어야 한다 |

`kept-by-run` 이유의 출처는 셋입니다. 첫째는 업그레이드의 확인 항목 `DATASOURCE_KEPT`, `CORE_BEAN_KEPT`,
`PLACEHOLDER_KEPT`, `TX_MANAGERS` 항목이 가리키는 빈입니다. 읽는 함수는 `sbmig/loop/upgrade.py` 의 `bean_java_pinned` 함수이고,
`out/<run id>/upgrade/items.json` 파일을 먼저 읽습니다. 그래서 데이터소스, 프레임워크 핵심 빈, 플레이스홀더 설정, 트랜잭션
관리자는 업그레이드가 남긴 자리에 그대로 있습니다. 파일이 없는 항목은 아무것도 고정하지 않습니다. 둘째는 전환이
원본 그대로 옮겼다고 알린 데이터소스 빈입니다(`sbmig/loop/convert.py` 의 `bean_java_pinned` 함수). 옮긴 컨텍스트 파일
모두에서 고정합니다. 셋째는 전체 진행의 재구성이 담당 팀에 지우라고 알린 JNDI 데이터소스 빈입니다
(`sbmig/loop/layout_facts.py` 의 `bean_java_pinned` 함수). `legacy-config/` 복사본에서 고정합니다.

LLM 은 맡긴 요소 가운데 더 남길 수 있습니다. 그 빈의 이유는 `model-kept` 입니다. 그 빈을 가리키는 별칭도 다시 묻지 않고
함께 남고, 이유는 `alias-target-stays` 입니다. 남는 요소 가운데 몇 가지는 규칙으로 옮깁니다([34](34-xml-elements-by-rule.md)).

## 5. LLM 에 주는 것과 받는 것

요청의 role 값은 `beanjava` 하나입니다. 사용자 메시지 첫 줄은 `beanjava: <XML 경로>` 입니다. 시스템 프롬프트는
`sbmig/beanjava/prompts/beanjava_system_v1.md` 입니다.

보내는 것:

- XML 경로와 가린 XML 전체(자르지 않습니다). 가리는 함수는 `sbmig/fix/prompt_mask.py` 의 `mask_file_text` 입니다. XML 주석은
  모두 빈 주석 `<!---->` 으로 바꿔 보냅니다. 잘라 낼 구간은 원래 바이트로 계산합니다.
- 최상위 요소의 번호 목록. 요소마다 `offered` 또는 `stays (<이유>)` 표시가 붙습니다.
- 쓸 클래스 하나의 경로, 패키지, 이름. 패키지와 폴더는 애플리케이션 클래스와 같습니다. 이름은 XML 파일 이름을
  CamelCase 모양으로 바꾸고 뒤에 `BeanConfig` 글자를 붙입니다(`applicationContext-dao.xml` 파일이면 `ApplicationContextDaoBeanConfig`).
  같은 이름의 파일이 있거나, 다른 XML 이 먼저 썼거나, 첫 글자를 소문자로 바꾼 이름이 빈 이름과 같으면 숫자를 붙입니다.
- 맡긴 요소가 가리키는 프로젝트 클래스마다 패키지, import 줄, public 생성자와 setter 시그니처. 클래스 30개, 클래스마다
  80줄, 모두 24,000자까지입니다. 프로젝트 클래스는 모듈 pom 의 `build/sourceDirectory` 가 가리키는 폴더에서 찾습니다. 그 값이
  없거나 `${`, `..`, 절대 경로, 역슬래시가 들어 있으면 `src/main/java` 입니다(`sbmig/fwupgrade/modules.py` 의 `source_dir`).

받는 것: 주어진 경로 줄 다음의 ```` ```java ```` 블록 하나(경로를 펜스 안 첫 줄에 써도 받습니다), 같은 폴더의 도우미 파일
하나까지, 남길 요소마다 `<keep-xml bean="이름">이유</keep-xml>` 태그 하나. 그 밖의 글은 쓰지 않습니다. 태그의 이유
글은 DEBUG 로그에만 남습니다.

재생 픽스처는 `replay_role: beanjava` 값, 그리고 첫 줄을 찾는 `match` 값으로 답을 고릅니다. 사내 게이트웨이를 1단계
어댑터로 붙였다면 어댑터도 role 값 `beanjava` 그대로 받습니다(`docs/ADAPTERS.md` 의 "Roles").

## 6. 답 검사

답을 믿기 전에 `sbmig/beanjava/checks.py` 모듈이 봅니다. 문제가 있으면 그 문제를 알려 주고 한 번 더 묻습니다. 두 번째
답에도 문제가 있으면 파일 이유가 `answer-rejected` 값이고 파일은 그대로 남습니다. 결과는 코드와 이름뿐이고 값은 없습니다.

| 코드 | 답이 이럴 때 |
|---|---|
| `format` | 형식이 틀렸다. 세부 코드 하나가 붙는다(펜스가 닫히지 않음, 경로 없음, 파일 셋 이상, 폴더 밖 경로, 이미 있는 파일 경로, 타입이 하나가 아님, 패키지가 다름, `@Configuration` 없음, 주 파일 없음, 유니코드 이스케이프 글자 `unicode-escape`, 안쪽 타입의 `@Bean` 메서드 `nested-bean` 등) |
| `unknown-keep` | 남기겠다는 이름이 맡긴 요소도 남는 요소도 아니다 |
| `path-taken` | 이 단계에서 이미 받아들인 다른 답이 쓰는 경로를 쓴다. 질문에는 그 폴더에서 이미 쓰인 경로가 들어간다 |
| `bean-missing` | 옮긴 요소의 이름(id, 각 name, 그 요소를 가리키는 별칭)이 주 클래스의 `@Bean` 선언 하나에 모두 있지 않다. 이름은 문자열이나 같은 클래스(또는 도우미)의 문자열 상수로 씁니다. 별칭을 따로 메서드로 만들거나 이름을 풀 수 없으면 빠진 것으로 본다 |
| `bean-extra` | 주 클래스의 `@Bean` 선언이 옮긴 요소에 없는 이름을 쓴다 |
| `class-missing` | 옮긴 요소의 클래스가 단순 이름으로 없다 |
| `placeholder-lost` | 옮긴 요소의 `${…}`, `#{…}` 글이 문자열에 그대로 없다(`getProperty` 호출의 첫 문자열 인자로 쓴 키도 셉니다) |
| `attribute-lost` | scope, `lazy-init`, `primary`, `depends-on`, `init-method`, `destroy-method`(close, shutdown 밖) 설정을 주 클래스가 말하지 않는다. 말했는지만 보고 맞는지는 보지 않는다 |
| `destroy-lost` | `AutoCloseable`, `Closeable` 인터페이스를 직접 구현한 클래스의 빈에 `destroyMethod = ""` 값을 써서 닫지 않게 했다 |
| `adds-behaviour` | `@ComponentScan`, `@Import`, `@ImportResource`, `@PropertySource`, `@Profile`, `@Conditional…`, `@Enable…`, `@SpringBootApplication` 가운데 하나를 썼거나, static 초기화 블록, 최상위 클래스의 초기화 블록, `Runtime.getRuntime`, `ProcessBuilder`, `System.exit` 가운데 하나가 있거나, 도우미 파일에 Spring 어노테이션이 있다 |
| `mask-token` | 가림 표시가 Java 글에 있다 |
| `factory-call` | `&` 글자로 시작하는 문자열, `FACTORY_BEAN_PREFIX`, 또는 FactoryBean 을 돌려주는 형제 `@Bean` 메서드 호출(인자가 있어도, `.getObject()` 없이) |

주석 안의 이름은 세지 않습니다. 모양에 대한 규칙은 없습니다. 맞는 답을 모양 때문에 거절하지 않습니다.

## 7. 반영, 빌드, 되돌리기

LLM 에 보낸 파일이 하나도 없으면(모든 파일이 `nothing-offered` 이거나 비밀 확인을 못 해 보내지 않음) 상태는 `not-applied`,
이유는 `nothing-to-ask` 값입니다. 물었지만 받아들인 답이 없거나 모든 답이 XML 에 남겼으면 이유는 `nothing-accepted`
값입니다. 둘 다 빌드는 하지 않습니다. 멈춤 요청이나 시간 예산으로 끝나면 `stopped`, `time-budget` 값입니다. 받아들인 답이 있으면:

1. 계획을 세웁니다(`sbmig/beanjava/plan.py` 의 `plan_edits`). Java 파일을 쓰고, XML 은 원래 바이트에서 옮긴 요소의
   구간만 잘라 냅니다. 요소 바로 위 주석과 빈 줄도 함께 갑니다. 나머지는 바이트 그대로입니다. 이미 있는 파일은 덮어쓰지
   않습니다.
2. 비어 버린 파일은 지웁니다. 지운 파일의 위치는 애플리케이션 클래스의 `@ImportResource` 목록에서 빠지고, 마지막
   위치가 빠지면 어노테이션과 import 줄도 빠집니다. 파일을 불러오기만 하던 XML 파일(`nothing-offered`)에서는 그
   `<import>` 줄을 빼고, 그래서 비면 그 파일도 지웁니다. 애플리케이션 클래스에 따라가지 못한 위치가 하나라도 있으면
   그 클래스의 파일은 지우지 않습니다(패턴이 그 파일을 가리킬 수 있습니다).
3. 커밋 하나(`beanjava: XML bean definitions as Java configuration`)를 만들고 실행의 최종 빌드 명령으로 다시 빌드합니다.
4. 통과하면 `applied` 입니다. 그 빌드가 실행의 최종 빌드가 됩니다.
5. 실패하면 오류마다 파일을 봅니다. 모든 오류가 단계가 쓴 Java 파일을 가리켜야 합니다. 아니면 이유 `build-unclear` 값으로
   모두 되돌립니다. 첫 빌드 뒤에는 한 번만 물은 파일에 자기 클래스의 컴파일 오류를 주고 다시 묻습니다. 두 번 물은 파일은
   되돌립니다(`build-blamed`). 다시 계획하고 빌드합니다.
6. 빌드는 세 번까지입니다. 남은 파일이 없거나 세 번째도 실패하면 이유 `build-failed` 값으로 모두 되돌립니다.

되돌릴 때는 단계를 시작한 커밋으로 돌아가고, HEAD 가 그 커밋인지, 변경이 없는지, 단계가 만든 파일이 남지 않았는지
확인합니다. 빌드를 한 뒤였으면 확인 빌드(`beanjava-base`)를 한 번 더 해서 디스크의 산출물을 맞춥니다. 두 번 해도 되돌리지
못하면 `unconfirmed` 입니다. 플래그 `bean-java-unconfirmed` 표시가 붙고 인수인계 맨 앞에 시작 커밋과 비교하라는 줄이 들어가며,
실행은 성공이 아닙니다(`exit=2`, `build=FAIL`).

이 단계는 수정 루프를 돌리지 않고, 스크립트, KB 기록, 오류 목록을 남기지 않습니다. 멈춤 요청과 시간 예산은 묻기, 반영,
빌드 전마다 보고, LLM 예산은 묻기 전마다 봅니다.

## 8. 기록 읽는 법

- `report.json` 의 `bean_java`: `status`(`applied`, `not-applied`, `skipped`, `unconfirmed`), `reason`, `commit`, `asks`,
  `builds`, `files`, `counts`, `unresolved`, `unresolved_locations`, `unresolved_unnamed`.
- `out/<run id>/beanjava/record.json`: 같은 내용입니다. `out/<run id>/beanjava/summary.json` 파일은 상태, 이유, 개수만 담습니다.
- 저널: `bean_java`(끝 요약), `bean_java_try`(파일마다 물은 결과: `taken`, `refused`, `invalid`, `no-answer`,
  `llm-error` 가운데 하나, 그리고 검사 코드), `bean_java_build`(빌드마다 label, 통과 여부, 오류 수).
- 플래그: `bean-java-applied`(주의 플래그가 아님), `bean-java-unconfirmed`.

`files` 의 한 줄은 XML 파일 하나입니다.

| 칸 | 뜻 |
|---|---|
| `xml`, `app` | 단계 전 XML 경로, 그 파일을 불러오는 애플리케이션 클래스 |
| `state` | `moved`(옮김) 또는 `unchanged` |
| `why` | 옮기지 않은 파일의 이유(3절, 9절). 옮긴 파일은 빈 값 |
| `xml_state` | `deleted`(지움), `reduced`(일부 남음), `kept`(그대로), `unknown`(되돌리지 못해 상태를 모름) |
| `java` | 만든 Java 파일 경로. 첫 파일이 설정 클래스 |
| `beans_java` | 옮긴 빈 이름 |
| `beans_xml` | 옮긴 파일에 남은 빈과 이유(4절). 이름 없는 요소는 태그 이름 |
| `asks` | 이 파일에 물은 횟수 |
| `unnamed` | 조사가 본 이름이 아니라서 적지 않고 센 수(0이면 칸이 없음) |

값, 소스 줄, LLM 이 쓴 글은 기록 어디에도 없습니다.

## 9. 이유 표

단계의 이유(`reason`):

| 이유 | 상태 | 할 일 |
|---|---|---|
| `nothing-to-ask` | `not-applied` | 보낸 파일이 없다. `files` 칸의 `why` 값을 본다 |
| `nothing-accepted` | `not-applied` | `bean_java_try` 이벤트에서 파일마다 결과를 본다 |
| `build-unclear` | `not-applied` | 단계가 쓰지 않은 파일의 오류다. `bean_java_build` 의 로그를 본다 |
| `build-failed` | `not-applied` | 세 번 빌드해도 통과하지 않았다 |
| `apply-failed`, `commit-failed` | `not-applied` | 파일 쓰기나 커밋이 실패했다. `sbmig.log` 파일의 WARNING 줄을 본다 |
| `stopped`, `time-budget` | `not-applied` | 멈춤 요청, 시간 예산 |
| `tree-dirty`, `no-llm`, `no-module`, `build-not-passed` | `skipped` | 2절 |
| `rollback-failed` | `unconfirmed` | 결과를 시작 커밋과 비교한다 |

파일의 이유(`why`)는 3절의 이유에 더해 이렇습니다. `model-kept`(LLM 이 맡긴 요소를 모두 남김), `no-answer`, `llm-error`,
`answer-rejected`(검사를 두 번 통과하지 못했거나 이미 있는 경로를 씀), `build-blamed`(그 파일의 클래스 때문에 빌드가
실패), `rolled-back`(썼다가 되돌림), `stopped`, `time-budget`, `llm-budget`(묻기 전에 멈춤이나 예산이 끝남),
`rollback-failed`(상태가 `unconfirmed` 값일 때 단계가 건드린 파일, `xml_state` 칸은 `unknown`).

## 10. 다른 기록과 맞추기

반영한 뒤 단계가 흐름의 기록을 최종 트리에 맞춥니다. 지운 XML 을 불러온다고 말하는 문장이 남지 않게 하려는 것입니다.

- 업그레이드: 불러오는 목록(`kept_xml`)과 수정 루프가 지키는 목록(`xml_files`)에서 지운 것을 뺍니다. `XML_BEANS_KEPT`
  항목은 옮긴 이름을 빼고, 지운 파일의 항목은 없앱니다. 다른 항목은 파일이 지워져도 남고, 보고서는 그 자리를 「지운
  원래 파일」이라고 씁니다. 업그레이드의 개수(남긴 빈 수 포함)는 업그레이드가 한 일 그대로 둡니다. 함수는
  `sbmig/loop/upgrade.py` 의 `after_bean_java` 입니다.
- 전환: 불러오는 위치 목록에서 지운 위치를 뺍니다. 옮긴 개수와 `convert/carry.json` 파일은 전환이 한 일 그대로입니다.
  함수는 `sbmig/loop/convert.py` 의 `after_bean_java` 입니다.
- 재구성: 불러오는 목록, 생성 파일 목록, 인수인계 줄 `XML bean configs imported via @ImportResource (…)` 에서 지운
  것을 뺍니다. 재구성 단계의 메모와 `application.properties` 파일의 주석은 바꾸지 않습니다. 함수는
`sbmig/loop/layout_facts.py` 의 `after_bean_java` 입니다.

산출물 비교([18-packaging-check.md](18-packaging-check.md))는 단계가 지운 XML 을 빠졌다고 하지 않습니다. 원래 파일을 아는
경우(이름이 바뀐 짝이 없는 복사본은 내용이 같은 파일로 찾습니다) `accounted` 칸에 세고 찾은 방법은 `moved-to-java` 입니다. 원래 파일을 정하지 못한 지운 파일은 전처럼 비교하고 로그에
그 사실을 남깁니다.

## 11. 끄는 법

회사 설정 yml 에 `beanjava.enabled: false` 한 줄을 둡니다. 그러면 실행은 단계가 없던 때와 같고, 결과는 전처럼 XML 을
불러옵니다. 페이지와 요청마다의 선택은 없습니다. 파일 수와 크기 상한은 `beanjava.max_files`, `beanjava.max_xml_kb`
입니다. 묻는 횟수(파일마다 2번)와 빌드 횟수(3번)는 코드에 고정되어 있습니다.

기존 픽스처의 기대값이 이 단계 때문에만 바뀐다면 그 픽스처의 설정에 `beanjava.enabled: false` 한 줄을 둡니다.

## 12. 결과에서 확인할 것

빌드는 통과했지만 애플리케이션은 띄우지 않았습니다. 그래서 한국어 보고서의 「확인해 주세요」에 만든 클래스 이름과 함께
띄워서 확인하라는 항목이 하나 들어갑니다. 결과를 받은 사람이 볼 것은 이렇습니다.

- 띄웠을 때 빈이 모두 만들어지는지. 시작할 때나 호출할 때만 나는 오류는 이 단계가 잡지 못합니다.
- 빈 정의 순서가 바뀝니다. 스캔된 설정 클래스의 `@Bean` 메서드가 XML 보다 먼저 등록되어, 싱글턴이 만들어지는 순서가
  달라질 수 있습니다.
- 조사가 보지 못한 곳(따라가지 못한 위치, 라이브러리의 XML, 프레임워크)에 같은 이름이 있으면 덮어쓰기 규칙으로 옮긴
  빈과 부딪칠 수 있습니다.
- XML 글은 믿을 수 없는 입력입니다. LLM 을 움직이려고 쓴 글이 들어 있을 수 있고, 만든 클래스는 6절의 검사만 받습니다.
- 검사가 잡지 못하는 것: 타입이 맞아서 바뀐 순서가 드러나지 않는 생성자 인자, 다른 빈 참조 대신 새로 만든 객체
  (빈 `b` 대신 `new Beta()`), Object 를 돌려준다고 선언한 FactoryBean 메서드, 메서드 참조, 매개변수로 받은 FactoryBean.
- 이름 없이 값만 쓴 `<constructor-arg>` 요소의 비밀 값은 이름으로 가릴 수 없어서 가리지 않고 보냅니다.
- 검사는 실수를 막는 장치이고 격리 장치가 아닙니다. 안쪽 클래스의 초기화 블록, `new Thread(...)`, `@Bean` 메서드 안의 파일
  삭제는 거절하지 않습니다.
- 종료 호출은 자기 소스가 `AutoCloseable`, `Closeable` 인터페이스를 구현한 클래스만 검사합니다(`destroy-lost`). jar 에 있는
  클래스이면 XML 빈에는 없던 `close()`, `shutdown()` 호출이 종료할 때 Java 빈에 생길 수 있습니다.
- 전체 진행에서 boot 모듈의 `application.properties` 파일에 재구성이 쓴 주석(`spring.main.*` 두 줄 위)은 불러오는 XML 이
  모두 없어져도 `@ImportResource` 어노테이션을 말합니다. 일부러 둡니다. 두 설정은 Java 로 옮긴 같은 정의에도 필요하고,
  빌드에는 그 수정이 필요 없습니다.
- 맡기지 않는 것: 네임스페이스 요소, 이름 없는 빈, 부모와 자식 정의, 애플리케이션 클래스와 다른 모듈의 XML, 패턴이나
  플레이스홀더가 든 위치.

## 13. 코드 자리

| 파일 | 하는 일 |
|---|---|
| `sbmig/beanjava/survey.py` | 파일 찾기, 요소마다 맡길지와 남는 이유, 대상 클래스, 프로젝트 클래스 시그니처 |
| `sbmig/beanjava/appclass.py` | 생성한 애플리케이션 클래스의 위치 읽기와 빼기(생성한 모양일 때만) |
| `sbmig/beanjava/prompt.py`, `sbmig/beanjava/ask.py` | 메시지 만들기, 한 번 묻기 |
| `sbmig/beanjava/answer.py`, `sbmig/beanjava/checks.py` | 답 읽기, 답 검사 |
| `sbmig/beanjava/plan.py` | 쓸 파일과 지울 파일, 기록 행, 빌드 오류 탓하기, 개수 |
| `sbmig/beanjava/model.py` | 기록 클래스와 이유 코드 목록 |
| `sbmig/loop/beanjava_step.py` | 묻기, 반영, 빌드, 되돌리기(`run_bean_java`) |
| `sbmig/loop/orchestrator.py` | 문 앞 이유(`_bean_java_not_for`), 기록(`_bean_java_record`), 흐름 기록 맞추기 |
| `sbmig/report/beanjava.py` | 두 보고서의 절과 이유마다의 문장 |

테스트는 `tests/beanjava/`, `tests/loop/test_beanjava_step.py`, `tests/loop/test_beanjava_step_orch.py`,
`tests/report/test_bean_java_report.py` 입니다. `tests/beanjava/test_integration_start.py` 파일은 실제 Maven 으로 결과를
빌드하고 띄워서 원래 빈이 모두 같은 클래스로 있는지 봅니다(`-m integration`).

## 14. 픽스처 추가하는 법

처리 방법마다 픽스처 하나를 기준으로 삼습니다. 새 픽스처는 이렇게 만듭니다.

1. `fixtures/projects/` 아래에 프로젝트를 둡니다. 애플리케이션 클래스가 불러오게 될 XML 에 맡길 빈과 남을 빈(예:
   `tx:annotation-driven` 요소, `&` 참조)도 섞어 둡니다.
2. 픽스처의 `sbmig.e2e.yml` 에서 `llm.provider: fake` 값, 그리고 `replay:` 글자로 시작하는 `llm.base_url` 값을 둡니다.
3. `replay/llm-NNN.json` 파일에 XML 파일마다 답 하나를 둡니다. `replay_role` 값은 `beanjava`, `match` 값은
   `^beanjava: <XML 경로>$` 모양입니다. 같은 `match` 값의 항목이 둘이면 파일 순서대로 첫 묻기, 두 번째 묻기에 씁니다.
   경로는 단계가 보는 결과 트리의 경로입니다(재구성이면 boot 모듈의 `legacy-config/` 아래).
4. 답 본문은 실제 형식 그대로 씁니다. 주어진 경로 한 줄, ```` ```java ```` 블록, 남길 빈의 `<keep-xml>` 태그입니다.
5. `expected.json` 파일에 플래그 `bean-java-applied`, `bean_java` 저널 이벤트의 상태와 개수, 남은 XML 과 만든 Java 파일을
   적습니다.

다른 단계의 재생 항목에 `replay_role` 값이 없으면 그 항목이 이 단계의 요청에도 답할 수 있습니다. 항목마다 role 을
적어 두는 편이 안전합니다.
