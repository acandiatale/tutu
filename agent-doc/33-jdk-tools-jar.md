# 33. JDK 의 tools.jar 를 가리키는 선언 지우기

pom 이 JDK 안의 `tools.jar` 파일을 `system` scope 의존성으로 선언한 프로젝트를 접수 단계가 어떻게 다루는지 설명한다. 계약은
`docs/INTERFACES.md` 의 "v2.1z-fi" 절이다. 프로젝트 안의 jar 를 가리키는 `system` scope 선언은 이 규칙의 대상이 아니고
[06](06-company-rules-restructure.md) 의 규칙을 따른다.

## 1. 왜 있는가

- `tools.jar` 는 JDK 8 까지 JDK 폴더의 `lib/tools.jar` 에 있던 JDK 의 파일이다. 컴파일러, Attach API, 디버거 인터페이스 같은
  JDK 도구의 클래스가 들어 있다. JDK 9 부터는 이 파일이 없고 그 클래스는 JDK 에 들어 있다.
- 옛 프로젝트는 이 파일을 `<scope>system</scope>` 과 `<systemPath>` 로 선언한다. 경로를 개발자 PC 의 JDK 폴더로 적어 둔
  pom 도 있다(`D:/dev/jdk1.7.0_80/lib/tools.jar` 같은 모양).
- Maven 은 `systemPath` 가 절대 경로가 아니면 pom 을 읽지 않는다. Windows 의 드라이브 경로는 Linux 에서 절대 경로가 아니다.
  그래서 빌드 파드에서는 그 pom 을 읽는 모든 Maven 호출이 `must specify an absolute path` 로 끝난다. 접수의 첫 Maven
  호출부터 그렇다.
- 이 규칙이 없으면 선언이 그대로 남고, 보고서는 jar 를 Nexus 에 올려 달라고 안내한다. JDK 의 파일이라 맞지 않는 안내다.

## 2. 대상

`<dependencies>` 나 `<dependencyManagement>` 의 `<dependency>`, 그리고 플러그인(`<build>` 의 `<plugins>` 와 `<pluginManagement>`)이
자기 `<dependencies>` 에 적은 `<dependency>` 가운데 아래를 모두 만족하는 것이다. `<profile>` 안의 선언도 본다.

| 조건 | 내용 |
|---|---|
| scope | `system` |
| 경로의 끝 | `systemPath` 가 `tools.jar` 로 끝난다. 대소문자는 가리지 않고 `\` 는 `/` 로 본다 |
| 프로젝트 밖 | 경로가 `${project.basedir}`, `${basedir}` 같은 프로젝트 폴더 속성이나 상대 경로가 아니다. 절대 경로로 적었어도 프로젝트 폴더 안이면 대상이 아니다 |
| JDK 를 가리킴 | 좌표가 `intake.jdk_tools_jar_coordinates` 목록에 있거나, 경로에 `java.home` 이나 `JAVA_HOME` 이 있거나, 경로의 폴더 이름이 `jdk`, `jre`, `java` 로 시작한다 |

경로에 쓴 속성은 부모 pom 과 프로필까지 따라가 풀어 본다. 프로젝트 폴더를 뜻하는 속성은 풀지 않는다. scope 를 적지 않은
선언은 그 선언을 관리하던 가장 가까운 `<dependencyManagement>` 항목이 지워질 때만 함께 지운다. 플러그인의 의존성은 프로젝트의
`<dependencyManagement>` 가 관리하지 않으므로 이 경우에 들지 않는다. 플러그인은 선언만 잃고 실행 설정과 다른 의존성은 그대로다.

## 3. 하는 일

| 때 | 하는 일 |
|---|---|
| 접수, 첫 Maven 호출 전 | 대상 선언을 모든 pom 에서 지우고 커밋한다(`intake: the JDK's own tools.jar is no longer a dependency`). 선언 요소만 잘라 내고 pom 의 다른 바이트는 그대로 둔다. 요소 옆의 주석과 비게 된 `<dependencies>` 는 남는다 |
| 올린 그대로 빌드 | `build.asis_java_home` 의 JDK 에 `lib/tools.jar` 가 있으면, 그 JDK 로 빌드하는 복사본에만 선언을 `${java.home}/../lib/tools.jar` 경로로 다시 넣는다. JDK 21 로 다시 시도하는 복사본에는 넣지 않는다. 플러그인의 선언도 같다(antrun 의 `<javac>` 는 JDK 8 에서 이 파일이 없으면 실패한다) |
| 그 뒤 | JDK 21 로 도는 Maven 호출과 결과의 pom 에는 이 선언이 없다. 구조 변환도 이 선언을 `lib` 로 옮기지 않고, 분석도 Nexus 에 올리라고 안내하지 않는다 |

코드는 `sbmig/analyze/jdk_tools_jar.py` 이고 `Orchestrator._intake_jdk_tools_jar` 가 부른다.

## 4. 보이는 것

- 플래그 `jdk-tools-jar-removed`. `SBMIG-RESULT` 의 `attn=` 에 나온다.
- 저널 `jdk_tools_jar`: `poms`(pom 경로 `pom`, 좌표 `key`, 경로 모양 `form` = `fixed` 또는 `portable`, 있던 곳 `in` =
  `dependencies`, `management`, `plugin`)와 지운 수 `removed`.
  경로 값은 적지 않는다.
- 보고서의 「확인해 주세요」 에 한 줄: 선언을 지운 pom 과 좌표(플러그인의 선언이면 플러그인 이름도), 그리고 JDK 에서 없어진
  클래스를 쓰는 코드는 컴파일 오류로 나타난다는 안내.
- `sbmig.log` 의 `접수: JDK의 tools.jar 선언` 줄.

## 5. 설정

| 키 | 기본값 | 뜻 |
|---|---|---|
| `intake.drop_jdk_tools_jar` | `true` | `false` 면 선언을 그대로 둔다. 경로에 파일이 없으면 빌드가 실패한다 |
| `intake.jdk_tools_jar_coordinates` | `jdk.tools:jdk.tools`, `com.sun:tools`, `sun.jdk:tools` | `tools.jar` 의 좌표로 보는 `groupId:artifactId` 목록 |

## 6. 선언을 지운 뒤의 코드

| `tools.jar` 에 있던 것 | JDK 21 에서 |
|---|---|
| 컴파일러 API (`com.sun.tools.javac`, `com.sun.source`) | JDK 에 있다. 선언 없이 컴파일된다 |
| Attach API (`com.sun.tools.attach`) | JDK 에 있다 |
| 디버거 인터페이스 (`com.sun.jdi`) | JDK 에 있다 |
| 옛 javadoc API (`com.sun.javadoc`) | 없다. 쓰는 코드는 컴파일 오류가 난다 |
| JAXB, 웹 서비스 코드 생성 도구 | 없다. 별도 라이브러리로 바꿔야 한다 |
| `sun.tools` 로 시작하는 내부 클래스 | 직접 쓸 수 없다 |

아래 세 줄에 해당하는 코드가 있으면 최종 빌드의 컴파일 오류로 남고, 수정 루프가 도는 실행에서는 그 오류를 다른 컴파일
오류와 같이 다룬다.

## 7. 한계

- 취약점 조치만 하는 실행은 올린 프로젝트를 고치지 않으므로 이 규칙이 돌지 않는다.
- 실행에서 뺀 pom, pom 복사본, 읽은 바이트 그대로 다시 쓸 수 없는 pom 은 건드리지 않는다.
- 라이브러리의 pom 이나 트리 밖의 부모 pom 이 선언한 것은 건드리지 못한다.
- 접수가 이 단계 뒤에서 거절하는 실행에도 플래그와 안내 줄이 남는다.
- 확인하지 않은 것: 실제 Windows 와 Linux 에서의 실행, `<dependencyManagement>`, `<pluginManagement>`, 프로필 안의 선언을 실제 Maven 으로 돌린 결과.
