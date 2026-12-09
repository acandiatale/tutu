### 원본에서 옮긴 코드와 설정

원본 프로젝트가 직접 만든 클래스와 설정 가운데 옛 프레임워크와 얽히지 않은 것을 결과 프로젝트에 옮겼습니다. 옮길 때 클래스의 내용은 바꾸지 않았습니다.

- Java 클래스 17개: 모듈(`shopApp-boot`)의 `src/main/java` 아래에 원래 패키지 그대로 두었습니다.
- 라이브러리 2개: 원본 pom에 선언된 의존성을 모듈(`shopApp-boot`)의 pom에 넣었습니다. 넣은 의존성: `org.apache.commons:commons-lang3`, `org.apache.commons:commons-dbcp2`
- Spring Bean 설정 파일 2개(Bean 11개): 모듈(`shopApp-boot`)의 클래스패스로 옮겼습니다. 애플리케이션 클래스가 `@ImportResource`로 다음 위치를 불러옵니다: `classpath:applicationContext.xml`. 기존 XML 설정처럼 같은 이름의 Bean은 나중 정의가 앞의 정의를 덮어쓰도록 해 두었습니다.
- 뺀 Bean의 이름을 계속 쓸 수 있도록 별칭(alias) 1개를 넣었습니다.
- properties 파일 2개: Bean 설정 파일이 읽는 파일을 같은 클래스패스로 옮겼습니다.

옮긴 Bean 설정 파일과 properties 파일에 적힌 값은 비밀번호까지 올린 파일 그대로 결과에 들어 있습니다. 결과 프로젝트도 올린 프로젝트와 같은 방법으로 다뤄 주세요.

옮긴 클래스가 스스로 읽는 파일(어떤 Bean 설정 파일도 이름을 적지 않은 properties 파일이나 다른 파일)은 옮기지 않았고 어느 목록에도 없습니다. 그런 파일은 원본 프로젝트에 있습니다.

**옮겼지만 Bean으로 등록되지 않는 클래스 (1건)**

결과 프로젝트에 옮겼지만 애플리케이션이 이 패키지를 찾아보지 않아 Bean으로 등록되지 않습니다. 필요한 클래스는 직접 등록해 주세요. 원본 화면 주소를 받는 컨트롤러는 새로 만든 컨트롤러와 주소가 겹칠 수 있으니 확인한 뒤 등록해 주세요.

- `com.example.shop.web.LegacyController` (결과 파일 `shopApp-boot/src/main/java/com/example/shop/web/LegacyController.java`, 어노테이션 `@Controller`)

**애플리케이션은 시작해 보지 않았습니다.** 옮긴 클래스와 Bean 설정이 실제로 동작하는지는 애플리케이션을 시작해야 알 수 있습니다. 시작할 때 Bean을 만들지 못하면 보통 넷 가운데 하나입니다. 결과 프로젝트에 없는 라이브러리, 새 버전에서 없어진 클래스, 원래 서버에서 받던 값(JNDI, 시스템 속성, 프로젝트 밖의 파일), 아래 목록의 Bean을 `@Autowired`, `@Qualifier`, `@Resource`로 주입받는 옮긴 클래스입니다. 오류 메시지에 나온 Bean과 클래스 이름으로 아래 목록을 먼저 찾아 보고, 없으면 원본 pom과 원본 설정 파일을 확인해 주세요.

### 옮기지 않은 원본 코드와 설정

원본에 있었지만 결과 프로젝트에 넣지 않은 것이 25건 있습니다. 이유별로 묶었고, 값은 적지 않고 이름만 적었습니다.

**옛 프레임워크를 쓰는 클래스 (1건)**

옛 프레임워크의 클래스를 쓰고 있어 결과 프로젝트에서는 컴파일되지 않습니다. 그래서 옮기지 않았습니다. 이 클래스가 하던 일이 필요하면 프레임워크 없이 다시 작성해 주세요.

- `com.example.shop.util.MaskingService` (원본 `src/MaskingService.java`, 쓰는 프레임워크 클래스 `com.example.fw.core.FwStrings`)

**옮기지 않은 클래스를 쓰는 클래스 (1건)**

옮기지 않은 다른 클래스를 쓰고 있어 함께 남겼습니다. 쓰는 클래스를 먼저 옮기면 이 클래스도 옮길 수 있습니다.

- `com.example.shop.web.FwAwareReporter` (원본 `src/FwAwareReporter.java`, 쓰는 클래스 `com.example.shop.util.MaskingService`)

**패키지와 이름이 겹치는 클래스 (1건)**

같은 패키지에 같은 이름의 클래스가 원본에 둘 이상 있어 하나만 옮겼습니다. 옮긴 파일은 관련 이름에 적었습니다. 여기 적힌 파일이 맞는 쪽이면 결과 프로젝트의 파일을 바꿔 주세요.

- `com.example.shop.domain.ProductVO` (원본 `backup/ProductVO.java`)

**전환이 만든 파일과 경로가 겹친 클래스 (1건)**

전환이 만든 파일이 같은 경로에 있어 그 파일을 남기고 원본 클래스는 옮기지 않았습니다. 두 파일을 비교해 필요한 내용을 합쳐 주세요.

- `com.example.shop.shopApp.ShopAppApplication` (원본 `src/ShopAppApplication.java`)

**읽지 못한 클래스 파일 (1건)**

파일을 읽을 수 없거나 패키지와 클래스 이름을 찾지 못해 옮기지 않았습니다. 원본 파일을 직접 확인해 주세요.

- `src/main/java/Broken.java`

**결과 프로젝트가 대신 만드는 Bean (1건)**

데이터 소스, 트랜잭션 관리자, MyBatis 설정처럼 결과 프로젝트가 직접 만드는 Bean입니다. 둘이 되면 안 되므로 복사본에서 뺐습니다. 원본 정의에 있던 옵션 가운데 새 설정에 없는 것이 있는지 확인해 주세요. 옮긴 Bean 설정 파일에 프로젝트가 직접 만든 데이터 소스 클래스(예: 여러 DB 가운데 하나를 고르는 라우팅 데이터 소스)로 만든 Bean이 남아 있으면, Spring Boot는 `spring.datasource`로 데이터 소스를 만들지 않습니다. 그러면 `dataSource` Bean이 없다는 오류로 시작이 멈춥니다. 이때는 그 Bean이 감싸던 데이터 소스를 프로젝트에 직접 정의하거나, 하나만 감쌌다면 감싸는 Bean을 지워 주세요.

- `dataSource` (클래스 `org.apache.commons.dbcp2.BasicDataSource`, 원본 `src/main/resources/applicationContext.xml`, 대신 쓰는 설정 `application.yml`)

**두 번째 데이터 소스 Bean (1건)**

결과 프로젝트는 데이터 소스를 하나만 둡니다. 데이터 소스가 둘이면 Spring Boot가 데이터 소스 하나를 전제로 만드는 트랜잭션 관리자와 MyBatis 설정을 만들지 않으므로 복사본에서 뺐습니다. 두 번째 DB 연결이 필요하면 원본 정의를 보고 직접 설정해 주세요.

- `batchDs` (클래스 `org.apache.commons.dbcp2.BasicDataSource`, 원본 `src/main/resources/applicationContext.xml`)

**화면 처리용 Bean (1건)**

뷰 리졸버, 핸들러 매핑처럼 화면 요청을 처리하는 Bean입니다. Spring Boot와 새로 만든 화면 설정이 이 일을 하므로 옮기지 않았습니다. 같은 동작이 필요하면 새 설정에 직접 넣어 주세요.

- `viewResolver` (클래스 `org.springframework.web.servlet.view.InternalResourceViewResolver`, 원본 `src/main/resources/applicationContext.xml`)

**옛 프레임워크 클래스가 필요한 Bean (1건)**

옛 프레임워크의 클래스로 만들었거나 속성 값으로 그 클래스를 지정한 Bean입니다. 결과 프로젝트에는 그 클래스가 없어서 뺐습니다. 하던 일이 필요하면 다른 방법으로 다시 만들어 주세요.

- `okResult` (클래스 `com.example.fw.core.FwResult`, 원본 `src/main/resources/applicationContext.xml`)

**옮기지 않은 클래스가 필요한 Bean (1건)**

Bean의 클래스나 속성 값으로 지정한 클래스를 옮기지 않아서 Bean 정의도 뺐습니다. 그 클래스를 옮기면 이 Bean 정의도 다시 넣어 주세요.

- `maskingService` (클래스 `com.example.shop.util.MaskingService`, 원본 `src/main/resources/applicationContext.xml`)

**결과에 없는 Bean을 참조하는 Bean (1건)**

복사본에서 뺀 Bean을 참조하거나, 옮기지 않은 클래스가 어노테이션으로 등록하던 것으로 보이는 Bean을 참조하고 있어 함께 뺐습니다. 참조하는 Bean을 되살리거나 결과 프로젝트에 같은 이름의 Bean이 있으면 이 Bean도 다시 넣을 수 있습니다.

- `fwAwareReporter` (클래스 `com.example.shop.web.FwAwareReporter`, 원본 `src/main/resources/applicationContext.xml`, 참조하는 Bean `okResult`)

**옮기지 않은 설정 요소 (1건)**

트랜잭션, AOP, 스케줄 같은 설정 요소는 복사본에서 뺐습니다. 같은 기능이 필요하면 Spring Boot 방식으로 다시 설정해 주세요.

- `tx:annotation-driven` (원본 `src/main/resources/applicationContext.xml`)

**화면 처리용 Bean 설정 파일 (1건)**

서블릿이 읽던 파일이거나 화면 처리 설정만 담은 파일이라 옮기지 않았습니다. 그대로 불러오면 화면 요청을 새 컨트롤러 대신 이 설정이 처리할 수 있습니다. 파일에 적힌 클래스 가운데 옮길 수 있는 것은 클래스로 옮겼습니다.

- `WebContent/WEB-INF/dispatcher-servlet.xml`

**어디서도 불러오지 않는 Bean 설정 파일 (1건)**

web.xml이나 다른 설정 파일이 불러오지 않는 파일이라 옮기지 않았습니다. 코드에서 직접 읽던 파일이면 직접 옮겨 주세요.

- `src/main/resources/old-context.xml`

**찾지 못한 설정 위치 (1건)**

원본에 적힌 위치가 가리키는 파일이 없거나, 실행할 때 값이 정해지는 위치라서 불러오지 않았습니다. 그 위치의 파일이 필요하면 직접 옮기고 불러오도록 설정해 주세요.

- `classpath*:conf/${env}/*.xml` (원본 `WebContent/WEB-INF/web.xml`)

**읽지 못한 Bean 설정 파일 (1건)**

XML 형식이 올바르지 않거나 파일이 너무 커서 읽지 못해 옮기지 않았습니다. 원본 파일을 확인해 주세요.

- `src/main/resources/broken.xml`

**전환이 만든 파일과 경로가 겹친 Bean 설정 파일 (1건)**

전환이 만든 파일이 같은 경로에 있어 원본 파일은 옮기지 않았습니다. 두 파일을 비교해 필요한 내용을 합쳐 주세요.

- `WebContent/WEB-INF/applicationContext.xml`

**옛 프레임워크 라이브러리 (1건)**

옛 프레임워크의 라이브러리라 넣지 않았습니다.

- `com.example.fw:example-fw-core` (원본 `pom.xml`)

**서버가 제공하는 API (1건)**

서블릿, JSP 같은 API는 내장 Tomcat과 Spring Boot가 제공하므로 넣지 않았습니다.

- `javax.servlet:javax.servlet-api` (원본 `pom.xml`)

**테스트용 라이브러리 (1건)**

테스트 범위의 의존성이라 넣지 않았습니다. 테스트를 옮길 때 함께 넣어 주세요.

- `junit:junit` (원본 `pom.xml`)

**파일 경로로 지정한 라이브러리 (1건)**

pom에서 파일 경로로 지정한 의존성(system 범위)이라 넣지 않았습니다. 사내 저장소에 올린 뒤 일반 의존성으로 넣어 주세요.

- `com.vendor:crypto` (원본 `pom.xml`)

**읽지 못한 pom이나 jar (1건)**

pom이나 프로젝트 안의 jar를 읽지 못해 결과에 넣지 못했습니다. 원본 파일을 확인해 주세요.

- `sub/pom.xml`

**결과의 lib 폴더에서 이름이 겹친 jar (1건)**

프로젝트에 들어 있던 jar를 결과 프로젝트의 lib 폴더로 옮기다가 같은 이름의 파일이 이미 있어 옮기지 않았습니다. 두 jar가 같은 라이브러리인지 확인하고, 다르면 이름을 바꿔 넣어 주세요.

- `WebContent/WEB-INF/lib/crypto.jar` (이름이 겹친 파일 `lib/crypto.jar`)

**찾지 못한 properties 파일 (1건)**

Bean 설정 파일이 읽는 properties 파일이 원본에 없습니다. 실행 환경에서 따로 주던 파일이면 결과 프로젝트에도 같은 방법으로 넣어 주세요.

- `classpath:features.properties` (원본 `src/main/resources/applicationContext.xml`)

**전환이 만든 파일과 경로가 겹친 properties 파일 (1건)**

전환이 만든 파일이 같은 경로에 있어 원본 파일은 옮기지 않았습니다. 두 파일을 비교해 필요한 키를 합쳐 주세요.

- `src/main/resources/application.properties`

