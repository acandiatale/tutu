# 19. web.xml 등록과 JSP 위치: 결과물이 원래 화면을 그대로 내게 하는 규칙

> 다루는 것: web.xml이 등록한 라이브러리 필터·서블릿·리스너의 Jakarta 빌드와 Tomcat 11 안전장치, `*.jsp`에 매핑한 프로젝트 서블릿, WEB-INF 아래 JSP를 옮기지 않는 경우.
> 언제 읽나: 빌드와 기동은 되는데 화면이 404로 나오거나, 빈 화면이거나, 장식 없이 나오는 실행을 볼 때.
> 함께 읽을 파일: [06-company-rules-restructure.md](06-company-rules-restructure.md), [18-packaging-check.md](18-packaging-check.md).

---

## web.xml이 등록한 라이브러리 필터, 서블릿, 리스너

재구성은 web.xml의 등록을 생성 클래스 `WebXmlRegistrations`에 `new FilterRegistrationBean<>(new a.b.C())`처럼 전체 이름으로 쓴다.
그 라이브러리가 아직 `javax.servlet`이면 빌드 오류는 `cannot access javax.servlet.Filter`라서 javac 문구에 라이브러리 이름이 없다.
프로젝트 classpath에 `javax.servlet-api`가 있으면 오류가 `cannot infer type arguments for FilterRegistrationBean<>`뿐이라 문구에 `javax`도 없다.
이때는 생성 클래스의 오류 줄이 만드는 라이브러리 클래스의 class 파일이 `javax/servlet/`을 참조하는지로 같은 경우임을 안다(`BuildFixLoop._javax_case`).

- 이런 오류는 오류 줄의 클래스(전체 이름, 또는 import로 풀리는 이름)로 라이브러리를 찾는다(`sbmig/build/class_provider.py`,
  `BuildFixLoop._line_class_library`). 이름으로 빼는 것은 `java.`, `javax.`, `jakarta.`뿐이다. 오류가 javax 타입을 말하면
  class 파일이 그 패키지(`javax/servlet/`)를 참조하는 클래스만 원인으로 본다. 그래서 Spring의 `FilterRegistrationBean`은
  원인이 되지 않고, `com.sun.*`(JAX-WS 리스너, Jersey 1 서블릿)도 찾는다. 선언된 의존성의 로컬 저장소 jar, 동봉 jar 목록,
  마지막으로 classpath 순서다. classpath는 결과와 상관없이 실행당 한 번만 구하고, 실패도 기억한다. 읽지 못하는 jar(CRC 오류,
  깨진 압축)는 건너뛴다. 저널 `library_mapped`의 `how`가 찾은 방법이다.
- 그다음은 이름이 나온 오류와 같다. `library_lookup`으로 Jakarta 빌드를 찾고, 있으면 LLM 없이 `sbmig-jakarta`가 바꾼다(`jakarta_try`).
  없으면 프롬프트에 라이브러리, 버전, 클래스, 찾아본 결과와 표(`jakarta_since`)가 아는 첫 Jakarta 버전이 간다.
  이런 오류 경우에는 KB 에 저장된 스크립트를 다시 쓰지 않는다(저널 `script_reuse_skipped`). 빈을 주석 처리하는 스크립트가
  적는 이유는 그 실행 하나에만 맞는 말이기 때문이다. 스크립트 파일은 지우지 않는다.
- 빌드가 통과해도 등록이 동작하지 않는 경우가 있다. classpath 에 `javax.servlet-api` 가 있으면 javax 리스너, 그리고 Spring
  필터 클래스를 상속한 javax 필터는 컴파일이 통과한다. 결과 애플리케이션은 뜨지 않거나 요청마다 500 을 낸다. 그래서 검증
  빌드가 통과한 뒤 생성 클래스가 등록한 라이브러리 클래스를 최종 classpath 에서 읽는다(`sbmig/loop/webxml_javax.py`).
  클래스나 같은 jar 안 상위 클래스의 상위 타입, 메서드와 필드의 타입이 `javax.servlet` 이면 위와 같은 방법으로 Jakarta
  빌드를 찾아 LLM 없이 바꾸고 다시 빌드한다. Jakarta 빌드가 없거나 바꾼 것이 통하지 않으면 그 등록을 생성 클래스에서
  빼고 `MIGRATION-TODO web.xml` 표시를 남긴 뒤 다시 빌드하며, 아래 줄과 플래그로 알린다. 문자열이나 애노테이션에
  `javax.servlet` 이 나올 뿐인 클래스, 프로젝트 자신의 클래스는 건드리지 않는다. 뺀 뒤의 빌드가 실패하면 등록을
  되돌리고 「결과에 등록되어 있지만 동작하지 않는다」는 줄을 쓴다.
- 실행 끝에 재구성의 등록 기록과 최종 생성 클래스를 비교한다(`sbmig/loop/webxml_disabled.py`). 주석, 문자열, 텍스트 블록을
  지운 코드에서 등록마다 기록한 빈 메서드를 본다. 그 메서드가 있고 `@Bean`이며 `null`만 반환하지 않으면 등록된 것이다. 메서드가
  없으면 다른 등록의 메서드가 아닌 `@Bean` 메서드가 그 클래스를 만들 때만 등록된 것이다. 등록되지 않았으면 등록마다
  「확인해 주세요」 첫머리에 한 줄을 쓰고 `attn=…webxml-registration-disabled`를 붙인다. 이유는 `MIGRATION-TODO web.xml` 표시가
  있거나 실행이 라이브러리를 찾았는데 Jakarta 빌드가 없을 때만 쓴다. 생성 클래스가 없거나 읽지 못하면 「확인하지 못했다」는 줄이
  된다. 판정은 바뀌지 않는다.
- 등록한 클래스의 라이브러리 버전을 이번 실행이 바꿨으면(사전 시도나 수정) 등록마다 설정과 화면을 새 버전에서 확인해 달라는
  줄을 하나 쓴다(저널 `webxml_library_changed`, 플래그 없음).
- WEB-INF 아래 XML 중 Spring 빈 파일(루트 요소 `beans`)과 `web.xml`이 아닌 것(SiteMesh `decorators.xml`, URL rewrite 설정)은
  boot 보관 폴더(`asis-webinf/`)에 더해 front jar의 `META-INF/resources/WEB-INF/` 같은 경로에도 복사한다(이동으로 세지 않고,
  노트에 파일 이름을 적는다). 그 파일이 옮겨질 JSP가 있는 `/WEB-INF/<폴더>/…`를 가리키면 WEB-INF 아래 JSP를 하나도 옮기지
  않는다(아래 절).
- web.xml이 필터를 하나 이상 등록하고 Spring Boot 4(Tomcat 11)이며 내장 서버가 Tomcat이면(pom 모델로 판단, Jetty나 Undertow
  선언이 없으면 Tomcat으로 본다. Tomcat starter를 exclusion으로 뺀 것만으로는 다른 서버가 아니다. 주석과 꺼진 프로필은
  보지 않는다) 별도 생성 클래스 `KeepResponseOpenAfterForward`를 만든다. `@ConditionalOnClass(name = …)`라서 외부 Tomcat에서는
  읽히지 않는다. Tomcat 11은 forward가 끝나면 응답을 닫아서 SiteMesh처럼 체인 뒤에 쓰는 필터가 빈 화면(`200`,
  `Content-Length: 0`)을 보내기 때문이다. 결과가 WAR면 boot 모듈 `src/main/webapp/META-INF/context.xml`에
  `suspendWrappedResponseAfterForward="false"`를 쓴다(이미 있으면 고치지 않고 안내만). 실행 jar면 외부 Tomcat 이야기는 하지 않는다.
  실행 끝에 이 클래스나 생성한 `context.xml`이 쓴 그대로가 아니면(SHA-256 비교) 「설정했다」는 줄 대신 그 파일마다 줄 하나와
  플래그 `tomcat-safeguard-changed`를 남긴다. 예전 실행의 결과는 빈 메서드로 판단한다. 계약: `docs/INTERFACES.md` "v2.1z-dd".

## `*.jsp`에 매핑한 프로젝트 서블릿

Spring Boot 4 내장 Tomcat은 `*.jsp`, `*.jspx`를 자체 JSP 서블릿에 먼저 매핑하고 바꿀 수 없게 둔다. 그래서 web.xml이 프로젝트
서블릿을 `*.jsp`에 매핑해도 생성한 등록은 경고 없이 무시되고 404가 난다(외부 Tomcat에서는 프로젝트 매핑이 이긴다).

- 생성 클래스가 등록하는 서블릿에 `*.jsp`나 `*.jspx`가 있으면 boot 모듈에 `JspServletMappingForProject`를 만든다
  (`Restructurer._write_jsp_mapping`). `TomcatContextCustomizer` 빈이 `jsp` 서블릿을 바꿀 수 있게 표시한다. 빈 메서드 이름은
  클래스의 빈 이름과 달라야 한다(같으면 기동이 실패한다).
- `KeepResponseOpenAfterForward`처럼 `@ConditionalOnClass(name = …)`로 막아 외부 Tomcat은 읽지 않는다. Spring Boot 4와 내장
  Tomcat일 때만 만들고, 아니면 java -jar에서 매핑이 무시된다는 줄만 쓴다.
- 이제 `.jsp` 주소와 forward는 모두 프로젝트 서블릿이 받는다. 기존 Tomcat과 같다. `@WebServlet`의 패턴은 읽지 않는다.
- 실행 끝에 이 클래스가 쓴 그대로가 아니면 「더했다」는 줄을 빼고 서블릿이 호출되지 않을 수 있다는 줄과 플래그
  `tomcat-safeguard-changed`를 남긴다.
  계약: `docs/INTERFACES.md` "v2.1z-dh".

## 프레임워크 업그레이드에서도 같은 두 클래스를 만든다

업그레이드 방식(`framework.mode: upgrade`)은 자기 템플릿으로 `WebXmlRegistrations`를 만든다. 그 결과에도 위의 두 클래스가 필요하다.
판단, 이름 규칙, 소스, `context.xml` 내용은 한 곳(`sbmig/restructure/tomcat_safeguards.py`)에 있고 재구성과 업그레이드가 함께 쓴다.

- 언제: 등록 클래스가 web.xml 필터를 하나 이상 등록하고, Spring Boot 4이고, 웹 모듈과 트리 안 부모 pom이 업그레이드 뒤에
  Jetty나 Undertow를 쓰지 않으면 `KeepResponseOpenAfterForward`를 만든다. 등록 클래스가 `*.jsp`나 `*.jspx`에 매핑된 프로젝트
  서블릿을 등록하면 `JspServletMappingForProject`를 만든다. pom 계획이 끝난 뒤에 정한다(`pipeline._safeguards`).
- 어디에: 등록 클래스 옆, 애플리케이션 패키지다. 이름이 있으면 `Sbmig`를 붙이고 둘 다 있으면 만들지 않는다. 덮어쓰지 않는다.
  필터가 있으면 웹 루트(`WEB-INF/web.xml`이 있는 폴더)에 `META-INF/context.xml`도 쓴다. 빌드가 WAR에 담는 웹 루트
  (`src/main/webapp`이나 war 플러그인의 `warSourceDirectory`)일 때만 쓴다. 이미 있으면 고치지 않는다.
- 알림: 업그레이드 보고서의 `WEB_FOLLOWUP` 항목이다. `keep-open-written`, `context-xml-written`, `jsp-mapping-written`은 만든 것,
  `keep-open-names-taken`, `jsp-mapping-names-taken`, `jsp-mapping-not-tomcat`, `jsp-mapping-not-boot-4`는 만들지 못한 것,
  `context-xml-extend`는 기존 `context.xml`에 속성을 더해 달라는 것이다. 클래스 없이 `context.xml`만 만들었으면
  `context-xml-written-alone`이다. 업그레이드 절 첫 문단도 만든 클래스를 말한다.
- 생성한 보완 파일은 수정 루프가 바꿀 것이 아니다. 파일을 쓸 때 바이트의 SHA-256 값을 기록한다(업그레이드
  `UpgradeInfo.safeguards`, 재구성 `RestructureResult.safeguards`. 두 흐름 모두 만든 파일마다 한 줄이다. 클래스 둘과
  `context.xml`이다). 내용을 해석하지 않고 그 값과만 비교한다. 프로젝트에 원래 있던 `context.xml`은 기록하지 않는다.
- 실행 끝 확인: 두 흐름이 같은 코드(`Orchestrator._finalize_webxml_disabled`)를 쓴다. 업그레이드의 등록 기록(`UpgradeInfo.web_xml`)도
  본다. 보완 파일이 쓴 그대로가 아니면 「만들었다」는 항목을 빼고 `keep-open-removed`, `jsp-mapping-removed`, `context-xml-removed`
  항목(묶음 「바뀌었거나 지워진 Tomcat 보완 파일」)을 남긴다. 같은 웹 모듈의 `context.xml` 항목만 `context-xml-class-changed`로
  바꾼다. 재구성은 파일마다 안내 줄 하나를 남기고(빈 화면, 서블릿이 호출되지 않음, 외부 Tomcat의 빈 화면), 그 파일을 만들었다는
  줄은 뺀다. `context.xml`만 바뀌었으면 클래스 줄에서 WAR의 `context.xml` 이야기만 뺀다. 두 흐름 모두 플래그 `tomcat-safeguard-changed`를 붙인다. `webxml-registration-disabled`는 등록이 빠졌을 때만이다.
- 수정 루프의 업그레이드 검사(`_upgrade_guard_unsafe`)는 보완 파일이 쓴 그대로가 아니게 되는 시도를 모두 되돌리고 그 저장 버전을
  다시 쓰지 않는다. 지우기, 옮기기, 서식 바꾸기도 같다. 등록 클래스는 검사하지 않는다(실행 끝 확인이 알린다).
  생성한 애플리케이션 클래스를 고쳐 보완 클래스를 스캔하지 않게 하는 수정은 보지 못한다.
- 이런 필터나 서블릿이 없는 업그레이드는 결과가 전과 같다. 생성 클래스에는 날짜를 쓰지 않는다.
- 하지 않는 것: 전환 방식(`convert`), 축소 방식, `web.xml` 없이 프레임워크가 등록하는 필터, `@WebServlet("*.jsp")`.
  형제 모듈을 통해서만 Jetty나 Undertow가 들어오는 웹 모듈도 클래스를 받는다(그 서버에서는 쓰이지 않는다).
  업그레이드의 등록 클래스는 자기 템플릿이라 재구성 템플릿의 일부(등록하지 않은 이유, 메모)가 없다. 계약: `docs/INTERFACES.md` "v2.1z-di".

## WEB-INF 아래 경로를 가리키는 코드가 있으면 JSP를 옮기지 않는다

회사 레이아웃은 `WEB-INF/<폴더>/…`의 JSP를 `WEB-INF/jsp/<폴더>/…`로 옮긴다. sbmig가 고치지 않는 곳이 그 경로를 들고 있으면
(`"/WEB-INF/pages" + path`로 forward하거나 `getResource`로 읽는 서블릿) 결과는 빌드되고 기동되지만 화면은 404가 된다. 폴더 하나만
남기면 더 나빠진다. `/WEB-INF/` prefix가 여러 폴더를 덮거나 폴더끼리 상대 경로로 include하면 404와 500이 난다. 그래서 front 모듈마다
한 번만 정한다. 이유가 하나라도 있으면 `WEB-INF/jsp` 밖의 JSP를 하나도 옮기지 않는다(`Restructurer._webinf_keep`,
`sbmig/restructure/webinf_refs.py`).

- 이유는 넷이다. WEB-INF 경로를 가리키는 라이브러리 설정 파일(SiteMesh `decorators.xml` 등), Java 소스의 문자열 리터럴
  (텍스트 블록 포함), 웹 루트의 JSP / 태그 파일에 있는 `/WEB-INF/<이름>`, `web.xml`의 `param-value`다. 옮겨질 JSP 폴더나
  `WEB-INF` 바로 아래 JSP 파일을 가리킬 때만 센다. `/WEB-INF/`에서 끝나는 Java 문자열(`"/WEB-INF/" + dir`)은 실행 중에 경로를
  만드는 코드라서 그것도 이유다.
- 테스트 소스(`src/test/java`, `src/test/resources`)가 아닌 `.java` 파일은 모두 읽는다. 빌드가 컴파일하지 않는 파일이 근거가
  되어도 JSP가 제자리에 남을 뿐이고, 컴파일하는 파일을 빠뜨리면 화면이 깨진다. 주석은 근거가 아니다.
- 폴더는 디렉토리가 아니라 웹 경로로 판단한다. `<targetPath>WEB-INF/pages</targetPath>`로 복사되는 JSP도 `pages`다.
- 판단은 함수 하나(`kept_top`)가 한다. 그래서 JSP 배치, `spring.mvc.view.prefix`, legacy-config의 prefix, `jsp-file` 서블릿, 오류
  페이지가 늘 같은 답을 쓴다. Java view resolver의 prefix도 문자열이라서 이유가 된다.
- 안내 줄은 front 모듈마다 하나다. 옮기지 않은 JSP 수와 이유마다 파일(as-is 경로, 세 개까지와 나머지 개수)을 쓴다.
- 읽는 양에 상한이 있고(파일마다, 전체) 한 번만 훑는다. 아무것도 가리키지 않는 프로젝트의 결과는 전과 같다.
- 한계: 예외나 로그 문구 안의 문자열, 빌드가 컴파일하지 않는 `.java` 파일도 근거가 된다(JSP가 제자리에 남을 뿐이다). `.properties` 값, Kotlin / Groovy 소스는 읽지
  않는다. 같은 폴더를 `<webResources>` 두 항목에 적은 모듈은 첫 항목만 읽는다(전부터 있던 틈이고 여기서 고치지 않았다).
  계약: `docs/INTERFACES.md` "v2.1z-dg".
