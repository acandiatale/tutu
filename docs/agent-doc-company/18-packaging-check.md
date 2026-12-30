# 18. 산출물 비교: 원래 빌드가 넣던 파일이 이관한 결과물에도 들어 있는가

> 다루는 것: `packaged-content-missing` 표시와 보고서의 「결과물에 빠진 파일」 항목이 어떻게 만들어지는지, 설정, 볼 파일.
> 언제 읽나: 빌드는 성공했는데 「결과물에 빠진 파일」이 나온 실행, 「결과물 비교」를 하지 못했다는 실행을 볼 때.
> 함께 읽을 파일: [03-run-debug-and-logs.md](03-run-debug-and-logs.md), [06-company-rules-restructure.md](06-company-rules-restructure.md), [17-recipe-run-ladder.md](17-recipe-run-ladder.md).

## 왜 있는가

루트 pom 없이 `APP` / `DEV` 같은 폴더로 나뉜 프로젝트는 원래 빌드가 war 플러그인 설정(`webResources`,
`warSourceDirectory`)이나 antrun 복사로 설정 파일과 JSP를 war에 넣는다. 재구성은 그 설정을 옮기지 않는다. 그래서
파일은 결과 트리에 그대로 있는데 어느 산출물에도 들어가지 않고, 빌드는 통과하고, 애플리케이션은 시작하지 못한다.
빌드 통과만으로는 이 차이가 보이지 않는다.

이 단계는 플러그인 설정을 해석하지 않는다. **원래 산출물 자체**를 만들어 그 안의 목록을 결과 산출물과 비교한다.
어떤 방식으로 넣었든 같은 방법으로 잡힌다. 빠진 파일을 옮겨 주지는 않는다. 알려 주기만 한다.

## 무엇을 하는가

1. 계획을 세운 뒤, 트리를 바꾸는 첫 단계 전에 프로젝트를 `<실행 폴더>/packaging-asis/tree`로 복사한다(`.git`과 올린
   `target/`은 뺀다). 프로젝트 자체는 이 일로 빌드하거나 고치지 않는다.
2. 복사본에서 Maven `package`를 실행한다. 테스트는 건너뛰고 컴파일 오류는 넘긴다(`-Dmaven.compiler.failOnError=false`).
   실행의 settings와 로컬 저장소를 그대로 쓴다.
3. 산출물(war, jar, ear) 안의 목록을 `<실행 폴더>/logs/asis-artifacts.json`에 남기고 복사본을 지운다.
4. 실행의 마지막 빌드가 통과하면 결과 산출물을 같은 방법으로 읽어 비교하고 `report.json`의 `packaging`에 기록한다.

원래 빌드가 실패하면 Maven의 `Failed to execute goal` 줄을 보고 두 가지를 더 해 본다.

| 방식 | 쓰는 때 | 하는 일 |
|---|---|---|
| `unpinned` | 실패한 플러그인이 Maven 기본 생명주기 플러그인(war, ear, ejb, rar, jar, resources, compiler)이고 pom이 버전을 고정했다 | 복사본의 pom에서만 그 `<version>`을 지운다. Maven이 자기 기본 버전을 쓴다. 오래된 war 플러그인(예: 2.2)은 JDK 21에서 실행되지 않는다 |
| `skipped` | 실패한 플러그인이 건너뛰기 표([17](17-recipe-run-ladder.md))에 있다 | 그 건너뛰기 속성을 붙여 다시 빌드한다. 이 플러그인이 산출물에 넣던 파일은 비교에 없다 |

Maven 호출은 모두 합쳐 `packaging_check.max_asis_builds`번까지다. 버전은 실패한 그 모듈의 pom이나 복사본 안의 그 부모 pom이
실패한 그 버전을 고정했을 때만 지운다. 바꾼 뒤 그 플러그인이 더는 실패하지 않을 때만 `packaging.asis_adjustments`와 보고서에
남는다. 효과가 없던 시도는 저널과 `logs/asis-artifacts.json`의 `tried`에만 남는다.

컴파일러가 죽는 프로젝트(JDK 21에서 오래된 Lombok)는 컴파일을 넘기는 속성으로도 빌드되지 않는다. 컴파일을 건너뛰면
뒤의 패키징 플러그인이 클래스를 찾다가 실패한다. 이런 프로젝트는 `unknown`으로 끝난다.

### 원래 빌드용 JDK (`build.asis_java_home`)

Java 6, 7 수준의 프로젝트는 JDK 21에서 하나도 컴파일되지 않아 목록에 클래스가 없다. `build.asis_java_home`에
JDK(예: JDK 8, 빌드 이미지의 `/opt/java8`)를 주면 원래 빌드 두 가지(이 비교의 원래 빌드, 정규화의 증명 빌드)만 그 JDK로 한다.

- 프로젝트의 Java 수준이 그 JDK 메이저 이하이거나 적혀 있지 않을 때만 쓴다. 수준은 분석이 pom마다 읽은 값
  (`release` / `source` / `target`, `maven.compiler.*`, `java.version`)과 접수의 as-is effective 속성 가운데 가장 높은 값이다.
- 그 JDK로 한 번 빌드한다(같은 관대한 옵션, 로그 `asis-package-jdk<n>`). 산출물이 나오고 소스를 컴파일했을 때만 그 목록을
  쓴다. 관대한 옵션 때문에 아무것도 컴파일하지 못해도 BUILD SUCCESS가 나오기 때문이다(예: Java 17용 라이브러리를 쓰는 수준 8
  프로젝트를 JDK 8로, 수준 6 프로젝트를 JDK 18로, `-Werror`). 「컴파일했다」는 두 가지로 정한다(`compile_verdict`):
  Java 소스가 있고 이번 빌드가 빌드한(복사본에 빌드 폴더가 생긴) 모듈마다 원래 빌드가 돈 복사본의 출력 폴더
  (`target/classes`, 컴파일 실행의 `outputDirectory`)에
  class 파일이 하나는 있어야 하고(목록에 무엇이 있는지는 묶은 결과일 뿐이다), 빌드 로그 전체(크기 제한 없이 한 줄씩)에
  컴파일 오류가 없어야 한다. 같은 판단을 클래스 비교와 정규화 거절에도 쓴다. 실패하거나 컴파일하지 못했으면
  `sbmig.log`에 WARNING을 남기고 복사본을 새로 만들고
  위의 JDK 21 단계(기본, `unpinned`, `skipped`)를 그대로 한다. 이 한 번은 `max_asis_builds`에 세지 않는다. JDK 21 단계가 설정이
  없을 때와 같은 횟수를 갖게 하려는 것이다. 시간 상한은 함께 쓴다.
  그 JDK의 빌드가 산출물은 만들었는데 컴파일만 못 했고 JDK 21 단계도 실패하거나 컴파일하지 못하면, 그 JDK의 목록을 쓴다.
  프로젝트가 정한 플러그인 버전으로 만든 산출물이기 때문이다(INFO 한 줄, `asis_from: asis_home`). 증명 빌드도 같은 JDK로 한다.
  같은 복사본에서 두 번째 이후로 돈 빌드의 로그에 war 플러그인의 `deleting outdated resource` 줄이 있으면 목록에
  `outdated_deleted`(수와 이름)를 남긴다. 다른 빌드 단계가 `WEB-INF/lib`에 넣은 파일이 그 산출물에서 빠졌다는 뜻이다.
- 정규화의 증명 빌드는 첫 목록을 만든 JDK로만 한다. 그 JDK에서 실패하면 JDK 21로 넘어가지 않고 증명 실패다(클래스를 바이트로 비교한다).
- `packaging.asis_jdk`와 저널 `packaging_check`의 `asis_jdk`가 목록을 만든 JDK 메이저다. `asis_from`은 목록이 그 설정의
  JDK에서 왔으면 `asis_home`, 이관 JDK에서 왔으면 `migration`이고, `migration_jdk`는 실행의 이관 JDK다(설정이 없거나 쓸 수
  없으면 셋 다 없다). 두 보고서는 목록이 그 설정의 JDK에서 왔을 때만 산출물 비교 부분에 두 JDK를 적는다.
- 증명 빌드가 실패하면 안내 문장은 정해진 말만 쓴다(「빌드가 `플러그인:goal` 실행에서 멈췄습니다」). Maven 줄은 `sbmig.log`와 저널에만 있다. 정규화 거절 문장은 「on this JDK」 대신 그 JDK 이름을 쓴다.
- 쓸 수 없는 설정(폴더 없음, `bin/javac` 없음, 버전을 읽지 못함, Maven이 그 JDK로 시작하지 않음)은 사전 점검의 경고
  `preflight: WARNING build.asis_java_home=… cannot be used: …` 한 줄이고, 실행은 설정이 없을 때와 같다. 변환, 이관 빌드,
  수정 루프, 이관에 이어 하는 취약점 조치는 언제나 `build.java_home`의 JDK다. 취약점 해결만 하는 실행은 아래 절이다.

### 취약점 해결만 하는 실행의 JDK

실행 방식 `remediation`(화면의 취약점 해결, `--flow remediation`)은 올린 그대로의 프로젝트를 빌드한다. 계약:
`docs/INTERFACES.md` "v2.1z-df", 코드 `sbmig/remediations/jdk.py`.

- JDK는 실행마다 한 번 정한다(`chain._choose_jdk`, 접수 직후). 설정이 없으면 정하지 않고 모든 것이 예전과 같다. 설정을 쓸 수
  있고(`asis_jdk.check`, 조치 게이트웨이의 `mvn -v`) 올린 pom의 Java 수준이 그 JDK 이하이거나 적혀 있지 않으면 그 JDK, 아니면
  서버 JDK다. effective 속성은 보지 않는다(이 실행은 조치 전 빌드 앞에 Maven을 부르지 않는다). 쓸 수 없으면 WARNING
  `remediation: WARNING build.asis_java_home=… cannot be used`.
- 정한 JDK는 `remediation/state.json`의 `jdk`(폴더 `home`, `major`, `source`, `level`, `tried`)와 저널 `remediation_jdk`
  (출처, 수준, 설정 이름, 폴더)에 남는다. 조치 전 빌드, `dependency:tree`, 수정본 빌드, 수정 루프와 그 확인 빌드, 다른 파드의
  재개까지 모든 Maven 호출이 그 JDK다(`ServerMaven.use_java_home`, 로그 `remediation mvn … (cwd=…, JAVA_HOME=…)`).
- 조치 전 빌드가 그 JDK에서 끝까지 돌고 실패하면 서버 JDK로 한 번 더 빌드한다(저널 `remediation_jdk_fallback`, `…_done`).
  로그는 시도마다 따로다: 처음 시도 `baseline/build.log`, 서버 JDK `baseline/build-jdk21.log`(처음 로그는 다시 쓰지 않는다).
  시도는 빌드가 끝까지 돌았을 때만(통과든 실패든) `tried`에 남는다. 그 사이 중지되면 그 시도는 「빌드 안 함」이고 재개가 빌드한다.
  둘 다 실패하면 FAILED `baseline_build_failed`, 메시지 `the baseline build failed on both JDKs (Java 8, then Java 21) | Java 8:
  <첫 오류> | Java 21: <첫 오류>`. 첫 오류는 로그의 첫 컴파일 오류 줄(`normalize_step.compile_error_in_file`, 프로젝트 기준
  경로), 없으면 `Failed to execute goal` 줄이고 Maven이 그 아래에 찍은 `dependency:` 좌표를 붙인다. 비어 있는 일은 없다. 그 밖의
  서버 경로(홈, 로컬 저장소, settings 폴더, JDK 폴더, 실행 폴더)는 `jdk.mask_paths`가 경로 모양(`C:/…`, `file:`, 띄어쓰기)과
  관계없이 그 폴더를 `…`로 가린다. 그 밖의 절대 경로와 UNC 경로는 파일 이름만 남긴다.
- 처음 JDK의 빌드가 시간 초과처럼 Maven의 결론 없이 끝나면 서버 JDK로 다시 빌드하지 않는다. 시도 하나(`timed out after <N> s`)를
  남기고 FAILED `baseline_build_failed`, 메시지 `the baseline build with Java 8 did not finish within <n> minutes | …`,
  보고서 「JDK(버전 8)로 한 조치 전 빌드가 제한 시간 <n>분 안에 끝나지 않았습니다.」, 저널 `remediation_jdk_no_verdict`.
- 실행 종류는 `state.json`의 `flow`(`remediation`)에 시작할 때 남는다. 재개는 이 값으로 수정 루프의 범위와 조치 전 빌드 문장을
  정한다. 이 값이 없는 이전 state만 실행의 `report.json`을 본다(그 파일은 실행이 끝날 때 쓰므로 죽은 파드는 남기지 않는다).
- 재개 때 저장된 폴더(지금 설정이 아니다)를 다시 확인한다(`jdk.recheck`). 없거나, 버전이 다르거나, Maven이 시작하지 않거나,
  기록을 읽을 수 없으면(상대 경로, 다른 모양의 값) 빌드 없이 FAILED `not_ready`(저널 `remediation_jdk_unusable`). 다른 JDK로
  바꿔 이어 가지 않는다.
- 수정 루프의 LLM 요청은 범위 `remediation`이다(`jdk.remediation_scope_facts`): 이관 목표, 재구성 정보, 이관 노트 없이
  「Scope of this run」에 Java 수준, JDK, 올린 버전과 고쳐도 되는 것만 넣는다. system 프롬프트는 이 루프가 받는 것만
  보여 준다(수정은 `replace`, `write`만, pom 편집과 파일 생성·삭제·이동 API 없음, KB·`<verify>`·Jakarta 문장 없음). 이관에 이어 하는 조치의 요청은 예전 그대로다.
- 화면이 내려받는 파일(`remediation-report.json`, 실행의 `report.json`, 두 보고서)에는 JDK 폴더와 설정 이름이 없다. 메이저
  버전과 이유(`reason`: asis, fallback, level_above, unusable)만 있다. 폴더는 재개에 필요해서 `state.json`, 저널, 로그에만 있다.
- 보고서: 서버 JDK가 아닌 JDK로 빌드했으면 「이 프로젝트는 작성된 Java 버전에 맞춰 JDK(버전 8)로 빌드했습니다.」(수준이 없으면
  「pom에 Java 버전이 적혀 있지 않아」), 둘 다 실패했으면 「JDK(버전 8)와 JDK(버전 21)로 각각 빌드해 보았지만 모두
  실패했습니다.」, 재개 때 JDK가 없으면 「이 작업을 시작할 때 쓴 JDK(버전 8)를 서버에서 더 이상 쓸 수 없어서 이어서 빌드하지
  않았습니다.」. 영어 보고서는 처음 시도한 JDK와 그 뒤 빌드의 JDK를 적는다.
- 한계: 이런 실행이 기다리는 동안 이미지를 이전 것으로 되돌리면 이전 코드는 저장된 JDK를 모르고 수정본을 JDK 21로 빌드한다.
  되돌리기 전에 그런 실행은 끝까지 돌게 두고, 되돌린 뒤에는 멈춘 실행, 끊긴 실행, 확인을 기다리는 실행을 재개하지 않는다(모두 이전
  코드가 재개한다). 서버 JDK로 다시 한 빌드가 시간 초과면 「JDK(버전 8)로 한 조치 전 빌드는 실패했고, JDK(버전 21)로 다시 한
  빌드는 제한 시간 <n>분 안에 끝나지 않았습니다.」라고 쓴다(시도마다 `ended`). 처음 JDK 빌드 도중에 멈추면 그 시도는 남지 않고 재개가 다시 빌드한다. 화면이 보여 주는 `sbmig.log`와 저널에는 JDK
  폴더와 설정 이름이 있다(기술 로그다. 보고서와 상태 문장에는 없다). 단독 업로드 `POST /api/remediations`(in-process만, 화면은 쓰지 않는다)는 JDK를
  정하지 않는다.

원래 빌드에 쓰는 시간은 `timeout_minutes`까지이고, 실행에 시간 예산이 있으면 남은 시간의 `budget_share`까지다. 60초가
안 남으면 빌드하지 않고 `unknown`으로 적는다. 산출물을 읽는 시간도 같은 상한 안에 든다.

## 무엇을 「들어 있다」고 보는가

| 종류 | 원래 산출물에서 | 결과물에서 볼 자리 |
|---|---|---|
| `class` | 컴파일된 클래스 | 어느 산출물이든 클래스패스의 같은 경로 |
| `resource` | 클래스패스의 클래스 아닌 파일 | 클래스패스 |
| `page` | 웹 루트의 파일, `WEB-INF` 아래 파일 | war의 루트, 또는 클래스패스의 `META-INF/resources` / `static` / `public` / `resources` 아래. JSP가 아닌 `WEB-INF` 아래 설정 파일은 클래스패스도 본다 |
| `descriptor` | `WEB-INF/web.xml` | 결과 war에 있거나, 실행이 등록 클래스를 만들었거나, 아무것도 선언하지 않은 파일이다. 프레임워크 업그레이드가 지우고 대신한 바로 그 `web.xml`(`report.upgrade.removed`)도 찾은 것이다 |
| `deliverable` | 모듈의 `target/`에 함께 만든 다른 jar, zip | 결과의 `target/`에 같은 이름의 파일 |

클래스가 아닌 항목은 이 순서로 찾는다.

1. 볼 자리에 같은 경로가 있다.
2. 그 항목의 원본 파일(`source`)이 결과 트리에서 어느 파일이 됐는지 따라간다(같은 경로, 또는 「코드 변경」 화면이 쓰는 원본 찾기).
   그 파일이 볼 자리에 들어 있으면 찾은 것이다. 내용이 같거나, Maven이 그 파일을 넣는 경로(모듈의 리소스 폴더와 웹 루트 기준)와
   같아야 한다. 옮기면서 내용이 바뀐 파일(예: `javax`를 `jakarta`로 바꾼 JSP, `legacy-config/`로 복사한 설정 XML)이 이
   규칙으로 잡힌다. 이관한 빌드 밖에 둔 파일은 세지 않는다.
3. 원본 파일을 모르는 항목은 내용이 같은 파일이 볼 자리에 있으면 찾은 것이다.

2번과 3번에서 결과 파일 하나는 한 항목에만 쓴다. 같은 그림 파일이 원래 두 곳에 있었고 결과물에 하나만 있으면 하나는 빠진 것이다.

**비교한 것이 없으면 `ok`가 아니다.** 원래 산출물에 항목이 하나도 없으면 `unknown`이다. 목록을 만든 원래 빌드가 소스를
컴파일하지 못했으면(위의 판단) 클래스는 비교하지 않는다: 클래스는 빠진 목록에 넣지 않고, 다른 것이 빠졌으면 `missing`, 아니면
`unknown`이며, 두 보고서가 그 JDK와 첫 오류를 적는다(설정한 JDK도 컴파일하지 못했으면 두 JDK와 그 JDK의 첫 오류). 한 모듈이
컴파일하지 못하면 모든 모듈의 클래스를 비교하지 않는다. 컴파일은 했는데 그 모듈의 클래스가 원래 산출물에 없으면(따로 붙인
`-classes.jar` 등) 그 모듈의 클래스는 「다른 곳에 묶여 비교하지 않았다」고 따로 적는다(컴파일하지 못했다고 하지 않는다).
이유마다 문장이 따로 있고, 이유를 「첫 오류」로 적지 않는다. 한국어 안내는 서버 설정 이름을 쓰지 않는다. 영어 보고서만 설정이 없으면
`build.asis_java_home`을 지정할 수 있다고, 설정했지만 쓸 수 없으면 사전 점검 WARNING을 보라고 적고, 설정한 JDK의 빌드를 쓰지
않았으면 그 이유를 한 줄로 적는다.

**「빠졌다」는 실제로 비교한 항목에만 말한다.** 크기나 시간 상한 때문에 내용을 읽지 못했고 위 규칙으로도 찾지 못한 항목은
`counts`의 `uncompared`로 따로 센다. 빠진 것이 없고 이런 항목만 있으면 결과는 `unknown`이다.

항목마다 무엇으로 찾았는지는 `logs/result-artifacts.json`에 남는다(`path`, `moved`, `content`, `registered`, `empty`).

라이브러리 jar는 비교하지 않는다. 버전이 바뀌는 것이 이관의 목적이고, 그 내용은 보고서의 의존성 부분이 다룬다.

## 결과와 표시

| `packaging.state` | 뜻 | 사람이 보는 것 |
|---|---|---|
| `missing` | 원래 산출물에 있던 것 중 결과물에 없는 것이 있다 | `attn=`에 `packaged-content-missing`, 「확인해 주세요」 첫 항목 「결과물에 빠진 파일」 |
| `ok` | 모두 들어 있다 | 한국어 보고서에는 없다 |
| `unknown` | 원래 산출물이나 결과 산출물을 만들거나 읽지 못했다. `why`에 이유 | 「확인해 주세요」 끝의 한 줄 「결과물 비교」 |
| `skipped` | 비교하지 않았다. `why`에 코드 | 한국어 보고서에는 없다 |

`skipped`의 코드: `off`(설정), `standard-layout`(`auto`에서 표준 배치), `convert`(사내 프레임워크 변환 방식),
`ant-intake`(Ant에서 만든 pom), `build-failed`(마지막 빌드가 통과하지 않음), `not-finished`(끝까지 가지 않은 실행).
기록이 아예 없는 실행: dry run, `--stop-after`, 취약점 해결만 하는 실행, 계획 전에 중단된 실행.

**이 비교는 실행 결과를 바꾸지 않는다.** `exit=`, `build=`, 성공 여부는 빌드가 정한다.

## 설정 (`packaging_check`)

| 키 | 기본값 | 뜻 |
|---|---|---|
| `mode` | `auto` | `auto`: pom에 표준이 아닌 배치가 보일 때만 비교한다. `always`: 전체 이관마다 비교한다. `off`: 하지 않는다 |
| `timeout_minutes` | 20 | 원래 빌드에 쓰는 시간 상한. 실행의 남은 시간이 더 짧으면 그쪽을 따른다 |
| `max_asis_builds` | 4 | 원래 빌드를 다시 해 보는 횟수까지 합친 Maven 호출 수 |
| `max_missing_listed` | 200 | 이름을 적는 빠진 파일 수. 전체 수는 `counts`에 있다 |
| `budget_share` | 0.2 | 실행에 시간 예산이 있을 때 원래 빌드와 산출물 읽기에 쓰는 남은 시간의 비율 |
| `max_archive_mb` / `max_entry_mb` / `max_entries` | 512 / 64 / 100000 | 읽는 산출물의 크기, 안의 파일 하나, 항목 수의 상한 |
| `max_total_read_mb` | 4096 | 한쪽 산출물에서 풀어 읽는 크기의 합. 넘으면 나머지는 이름으로만 비교한다 |

`auto`가 비교를 켜는 근거는 `packaging.evidence`에 한 줄씩 남는다: 기본이 아닌 `<sourceDirectory>`나 `<resource>` 폴더,
war 플러그인의 `warSourceDirectory` / `webResources` / `webXml`, antrun, build-helper, 컴파일러의 `compileSourceRoots`,
폴더 밖으로 나가는 `<module>` 경로, 분석 표시 `hollow-reactor` / `sources-outside-reactor`.

## 볼 곳

| 알고 싶은 것 | 볼 곳 |
|---|---|
| 무엇이 빠졌나 | `report.json`의 `packaging.missing`(종류, 경로, 원래 산출물, 원래 모듈, 프로젝트의 원본 파일 `source`) |
| 종류별 수 | `packaging.counts` |
| 원래 산출물에 무엇이 있었나 | `logs/asis-artifacts.json` |
| 원래 빌드가 어떻게 끝났나 | 실행 로그의 `asis-package` Maven 로그, 저널 `packaging_check`(`side: asis`). 저널에 `build` 줄은 남기지 않는다 |
| 비교 결과와 찾은 방법 | 저널 `packaging_check`(`side: result`), `logs/result-artifacts.json` |

## 빠진 것 중 재구성이 스스로 넣는 것

비교는 알려 주기만 하지만, 가장 흔한 원인 하나는 재구성이 처음부터 막는다(`sbmig/restructure/web_resources.py`).

- war 플러그인의 `webResources` 중 `WEB-INF/classes`로 가던 것은 그 폴더를 가진 모듈(보통 `-back`)의 pom에 복사 실행으로 옮긴다.
  `maven-resources-plugin`의 `copy-resources` 실행 하나이고 id는 `web-resources-to-classes`다. 소스 트리의 폴더는
  `process-resources`에, 빌드가 만드는 폴더(`target` 아래)는 `prepare-package`에 건다.
- pom의 `<resources>` 선언은 건드리지 않는다. 원래 있던 플러그인은 옮기지 않는다.
- 옮기지 않고 안내만 하는 경우: `filtering`이 켜진 것, `<profile>` 안의 것, 경로를 풀지 못한 것, 모듈의
  `maven-resources-plugin`에 플러그인 단위 설정이 있는 것. 안내 줄은 「webResource … was not carried to …」로 시작한다.

`web.xml`이 가리키는 Spring 컨텍스트 파일이 프로젝트에 없을 때(빌드가 복사해 만드는 파일)는 원래 산출물 목록에서 그 파일이
어느 원본의 복사본인지 찾아 `legacy-config/` 아래에 선언된 이름으로 넣고 불러온다. 결과물이 그 파일을 제공한다는 것을
확인할 수 없으면 불러오지 않고 `legacy-context-not-found` 표시와 안내 줄을 남긴다. 애플리케이션은 그 컨텍스트 없이 시작한다.
라이브러리 jar가 제공하는 컨텍스트라면 생성된 `Application`에 `@ImportResource`를 직접 더한다.

## 모듈 밖 폴더를 모듈로 옮기기 (`normalize`)

원래 산출물 목록에서 어떤 모듈의 산출물 항목이 그 모듈 밖 프로젝트 파일(예: `DEV/src`, `DEV/config`)에서 왔다면, 전체 이관과
프레임워크 실행(업그레이드, 줄인 범위. 변환 방식은 아니다)은 계획 직후 그 파일을 모듈의 `src/main/java`, `src/main/resources`, `src/main/webapp`으로 옮긴다(커밋
`normalize: <모듈> builds from its own folders`). 클래스의 원래 파일은 모듈의 원래 빌드가 컴파일하던 소스 폴더 아래의 파일이다.
후보가 여럿인데 하나로 정해지지 않으면 옮기지 않는다. pom에서는 모듈 밖에서 읽던 것(컴파일 실행, 읽는 antrun 실행, build-helper,
`sourceDirectory`, `resources`, war 설정)을 지운다. 지우면 더는 컴파일하지 않는 소스 폴더의 java 파일이 원래 산출물 목록의
어떤 클래스와도 이어지지 않을 때는 원래 빌드 로그를 본다. 그 실행의 `<excludes>` / `<includes>`가 뺀 파일은 세지 않는다(그 자리에 남는다).
로그에 컴파일 오류가 있으면(`normalize.uncompiled: true`, 기본) 그 java 파일을 컴파일 소스 폴더 기준 경로 그대로
`src/main/java`로 옮기고, 그 모듈의 클래스는 증명에서 양쪽 모두 비교하지 않는다. 오류가 있는 javac는 파일 순서에 따라 클래스를
일부만 쓰기 때문이다. 클래스가 아닌 항목은 그대로 비교한다. 기록 종류 `uncompiled-sources`와 저널 `layout_normalized`의
`uncompiled`, `compile_error`에 남고, 두 보고서가 올린 그대로는 컴파일되지 않았다는 것과 첫 오류, 옮긴 수를 알린다.
설정이 `false`면 옮기지 않고 첫 오류와 할 일을 한 줄로 알린다. 로그에 오류가 없으면 설정과 상관없이 옮기지 않고 사실만(그 폴더에서 클래스가
나오지 않았다, 또는 그 파일이 같은 이름의 클래스를 만들지 않았다) 알린다. 첫 목록에 `outdated_deleted`가 있으면 컴파일 여부와
상관없이 옮기지 않는다. 그 산출물은 프로젝트의 빌드가 만드는 것과 다르기 때문이다. 지운 컴파일 실행의 설정은 컴파일러 플러그인 설정으로 옮기고, 같은 이름에 다른
값이 있으면 옮기지 않는다. 파일 거르기 설정(`<includes>`, `<excludes>`, `<testIncludes>`, `<testExcludes>`)은
옮기지 않는다. 그 실행이 컴파일하던 폴더에만 걸리던 것이고, 플러그인 설정으로 옮기면 재구성이 합친 다른 모듈의 소스까지 거른다.
모듈 밖에 쓰기만 하는 antrun 실행은 그대로 둔다. 그다음 옮긴 구조로 원래 산출물을 복사본에서 다시 만들어
양쪽으로 비교한다. 빠진 것(`lost`), 달라진 것(`changed`, 클래스는 바이트까지), 새로 든 것(`added`)이 없으면
분석과 계획을 다시 하고 그 구조로 이관한다(`attn=…layout-normalized`, 저널 `layout_normalized`, `replan`). 클래스, 서술자, `web.xml` 이 가리키는 설정은 같고 다른 파일이 종류별로 적으면
(`normalize.keep_differences`) 옮긴 채로 가며 알린다(`layout-differs`). 아니면
모두 되돌리고 멈춘다(`layout-not-normalized`, 저널 `layout_normalize_undone`. `normalize.on_failure: continue` 나 폴더를 그대로 두는 일반 실행은 계속). SIGTERM 도 되돌린 뒤
던진다. 안내는 실행 끝에 올린 폴더와 결과 폴더로만 쓰고, 「모듈 밖 폴더 정리」 절에 지운 실행의 작업을
모두 적는다. 설정은 `normalize.mode`(`auto`, `off`), `normalize.framework`(`false`: 프레임워크 실행은 안 옮긴다)다.
계약: `docs/INTERFACES.md` "v2.1z-da", "v2.1z-es", "v2.1z-ew".

회사 pom 에서 만난 모양은 이렇게 다룬다.

| 모양 | 하는 일 |
|---|---|
| war 플러그인의 자체 실행이 WAR 를 `target` 바로 아래가 아닌 곳에 쓴다 | 모듈의 `target` 에 산출물이 없으면 그 실행이 쓰는 곳에서 읽는다. 그 실행은 pom 에 그대로 둔다 |
| packaging 이 jar 인 모듈의 빌드가 `target` 아래에 WAR 를 만든다 | 그 WAR 를 모듈의 산출물로 먼저 읽는다(8개까지). `classes`, `test-classes`, `WEB-INF` 안의 것, 읽을 수 없는 것, 다른 프로젝트의 것은 뺀다 |
| 컴파일 실행의 소스 폴더나 `<includes>` 를 값으로 바로 적었다 | 쉼표로 나눠 읽는다 |
| Maven 이 컴파일한다고 기록한 출력 폴더에 class 가 없고 오류 줄도 없다 | 목록에 그 모듈의 class 가 없으면 컴파일 오류로 다룬다 |
| 컴파일되지 않은 원본인데 class 없는 `.java` 를 어느 컴파일 실행이 읽는지 알 수 없다 | 옮기지 않고 pom, 폴더, 개수를 알린다 |
| 지운 컴파일 실행의 `source`, `target` 이 플러그인 설정과 다르다 | 다른 컴파일 실행이 남지 않으면 지운 실행의 값을 플러그인 설정에 쓴다(값이 속성 참조이면 풀린 값을 쓴다). 남으면 옮기지 않고 남는 실행의 이름을 알린다 |
| `default-resources` 가 `<phase>none</phase>` 으로 꺼져 있다 | `src/main/resources` 에 파일을 넣을 때 다시 켠다. `default-testResources` 는 그대로 둔다 |
| antrun 이 소스 폴더 전체를 클래스 폴더로 복사해 `.java` 가 산출물에 들어 있다 | 같은 산출물에 그 클래스가 있으면 소스 사본으로 보고 개수와 이름만 알린다(저널 `source_copies`). 클래스가 없는 `.java` 는 리소스로 옮긴다 |
| 지운 antrun 이 다른 모듈(EAR)이 읽는 폴더에 파일을 넣었다 | 옮기기는 계속하고 그 파일을 보고서의 「모듈 밖 폴더 정리」 절에 모두 적는다(저널 `fed_elsewhere`). 그 모듈을 계속 만들면 파일을 넣어야 한다. 이름을 댈 수 없는 것(`jar` 작업, 빌드 결과물)을 넣었으면 옮기지 않는다 |
| antrun 이 올린 jar 를 `WEB-INF/lib` 로 복사했다 | 올린 파일과 바이트까지 같으면 `src/main/webapp/WEB-INF/lib` 로 옮기고 비교한다. 그 jar 의 `<systemPath>` 도 새 위치로 바꾼다. Maven 이 받은 jar 는 라이브러리로 둔다 |

EAR 자체에 든 파일은 목록에 없어 비교하지 못한다. 옮긴 뒤 빌드가 `maven-ear-plugin` 에서 멈추면 그 실행을 지우고 다시 비교한다. war 플러그인의 자체 실행이 남으므로 프레임워크 실행의 결과에는 WAR 가 둘 생긴다. 원래 위치는 일반 WAR 이고 실행형은 `target` 아래에 있다. Java 6, 7 수준의 프로젝트도 위의 `build.asis_java_home` 이 있어야 옮길 수 있다.

## web.xml 등록과 JSP 위치

web.xml이 등록한 라이브러리(필터, 서블릿, 리스너)의 Jakarta 빌드, `*.jsp`에 매핑한 프로젝트 서블릿, WEB-INF 아래 JSP를
옮기지 않는 경우는 [19-web-registrations-and-jsp.md](19-web-registrations-and-jsp.md)에 있다.

## 한계

- 리소스만 든 jar를 빌드 작업이 따로 만드는 경우 그 jar는 라이브러리로 본다.
- 함께 만든 다른 산출물은 이름만 비교한다.
- 원래 빌드는 `build.asis_java_home`이 없거나 쓰지 않는 프로젝트면 JDK 21로 돈다. 그 밖의 JDK가 있어야 패키징되는 프로젝트,
  컴파일러가 죽는 프로젝트는 `unknown`으로 끝난다.
- 원래 빌드 중에는 중지 요청을 확인하지 않는다. 시간 상한만 있다. 그 사이 파드가 종료되면 복사본을 지우고, 다른 시점에 종료될 때와 똑같이 끝난다.
- 버전 정리가 pom을 되돌리고 빌드하지 않은 실행은 `target/`의 산출물이 마지막으로 성공한 빌드의 것이 아니라서 `unknown`이다.
