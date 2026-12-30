# 36. Jakarta 를 지원하지 않는 jar 안내

프로젝트에 파일로 들어 있는 jar 가 예전 `javax` API 로 컴파일되어 있을 때, 보고서가 그 jar 의 이름을 알려 주는 규칙을 설명한다.
계약은 `docs/INTERFACES.md` 의 "v2.1z-gl" 절이다.

## 1. 왜 있는가

프로젝트 코드를 Jakarta 로 바꿔도 `lib` 의 jar 안에 있는 클래스는 바뀌지 않는다. 그 jar 를 쓰는 코드는 컴파일되지 않는데, javac 의
메시지에는 `javax.servlet` 같은 타입만 나오고 jar 의 이름은 나오지 않는다. 담당자는 어느 jar 를 바꿔야 하는지 알 수 없었다.

## 2. 보이는 것

「확인해 주세요」 의 항목으로 나온다. jar 마다 하나다. 영어 보고서에서는 Handover 의 줄이다.

| 경우 | 문장 | 순서 |
|---|---|---|
| 남은 빌드 오류가 이 jar 의 클래스를 쓴다 | 「**Jakarta를 지원하지 않는 jar** — `lib/example-lib.jar` 파일은 Jakarta를 지원하지 않습니다. …」. 오류의 파일과 줄을 적는다 | 남은 오류를 가리키는 항목 바로 뒤 |
| 이어진 오류는 없지만, 이 jar 의 클래스가 옮겨진 타입을 상속하거나 구현한다 | 「… 파일은 예전 `javax.servlet` API를 사용합니다. …」. 빌드가 성공한 실행에도 나온다 | 보통 항목 사이 |

같은 오류에 jar 가 둘 이상 해당하면 모두 적고, 원인일 수 있다고만 쓴다. 성공 여부, 종료 코드, 플래그, `SBMIG-RESULT` 는 바뀌지 않는다.

기록은 `report.json` 의 `javax_only_jars` 다. 읽지 못한 jar 는 보고서에 쓰지 않고 이 기록의 `unread` 에 이유만 남긴다.

## 3. 대상

- 최종 pom 이 `system` scope 로 선언한 프로젝트 안의 jar 와 `WEB-INF/lib` 폴더의 jar. 내용이 같은 파일은 하나로 본다.
- Jakarta 로 바꾼 실행에서만 본다. dry run 과 취약점 조치만 하는 실행에서는 보지 않는다.
- 말하지 않는 jar: 사내 프레임워크의 jar, 부모 pom 이나 저장소의 라이브러리로 대체된 jar, 컨테이너가 주는 API, 쓰지 않는다고
  판단한 jar, `javax` 와 `jakarta` 를 모두 참조하는 jar.
- `javax.sql` 처럼 JDK 에 남은 패키지, `javax.transaction.xa`, JSR-305 의 `javax.annotation.Nonnull` 은 옮겨진 것으로 보지 않는다.

## 4. 한계

- 상위 타입이 다른 jar 에 있으면 따라가지 않는다. 리플렉션으로 쓰는 타입도 알 수 없다.
- 옮겨진 패키지를 참조만 하고 상속하지 않는 jar 는, 이어진 빌드 오류가 없으면 말하지 않는다.
- `package … does not exist` 와 `cannot find symbol` 오류는 원인이 다른 경우가 많아 jar 와 잇지 않는다.
- 저장소에서 받는 라이브러리는 대상이 아니다. 「클래스패스에 남은 javax API jar」 절과 진행하지 않은 항목이 다룬다.
- 실제 회사 프로젝트에서는 확인하지 못했다.

## 5. 코드 자리

| 하는 일 | 자리 |
|---|---|
| jar 읽기, 오류와 잇기 | `sbmig/analyze/javax_jars.py` 의 `find_javax_jars` |
| 옮겨진 패키지 | `sbmig/core/ee_packages.py` |
| 부르는 곳 | `sbmig/loop/orchestrator.py` 의 `_finalize_javax_only_jars` |
| 영어 줄과 한국어 문장 | `sbmig/report/handover.py` 의 `javax_jar_lines`, `sbmig/report/i18n.py` |
| 항목의 순서 | `sbmig/report/guide_ko.py` 의 `_items_before_stop` |
