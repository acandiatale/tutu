# sbmig 는 무엇인가

> 다루는 것: sbmig 의 목적, 회사의 네 가지 프로젝트 유형과 결과물, v2 흐름 한 장 그림, 불변조건 7개, v2 가 생긴 이유, 운영 모델, 용어표.
> 언제 읽나: 이 문서 묶음을 처음 열었을 때 가장 먼저. 다른 파일의 용어가 낯설 때 용어표를 다시 본다.
> 함께 읽을 파일: [01-repo-map.md](01-repo-map.md), [02-flow-and-nodes.md](02-flow-and-nodes.md), [06-company-rules-restructure.md](06-company-rules-restructure.md), [../CLAUDE.md](../CLAUDE.md)

## 1. 한 문단 요약

sbmig 는 회사의 Maven 프로젝트를 **JDK 21 + Spring Boot 4.1.0** 으로 옮기는 사내 이관 에이전트다(Python 3.10+,
명령 `sbmig`). 입력은 as-is 프로젝트 폴더나 zip 이고, 출력은 회사 레이아웃으로 바뀐 프로젝트(git 저장소, 단계마다 커밋)와
보고서다. **끝의 기준은 하나다: `mvn clean package -Dmaven.test.skip=true` 가 BUILD SUCCESS**(변환만 하는 사내 프레임워크 실행은 변환도 성공해야 한다, 아래 "자동 변환이 실패한 실행"). 테스트는 컴파일도 실행도
하지 않는다(현업 결정 "테스트는 다 스킵", `build.skip_test_compile: true`, 플래그 `tests-not-compiled`). 기동(runtime) 오류는
as-is 담당팀의 몫이다 — sbmig 는 빌드와 패키징까지만 책임지고, 나머지는 **인수인계(Handover)**(한국어 보고서의 「확인해 주세요」)로 넘긴다.

목표 버전은 `target.java_version` ("21"), `target.spring_boot_version` ("4.1.0"), `target.spring_framework_version` 에 있다.

## 2. 회사의 네 가지 프로젝트 유형과 결과물

분석이 프로젝트 종류(`CaseType`, `sbmig/core/models.py`)를 정한다: `pure_java`, `spring_legacy`, `spring_boot`,
`servlet_tomcat`, `msa` (+ `unknown`). 판정 코드는 `sbmig/analyze/classifier.py`.

| 유형 | 코드 값 | 재구성 모드 | 결과물 모양 |
|---|---|---|---|
| 순수 Java | `pure_java` | `layout` | 루트 aggregator(부모 `base-parent`) + `{name}-boot`(Boot 설정만, 부모 `boot-jar`) + `{name}-back`(모든 소스, 부모 `comp-jar`). 실행 가능한 jar |
| Spring Framework 4/5 (Boot 없음) | `spring_legacy` | `layout` | 위와 같음 + 웹 리소스가 있으면 `{name}-front`. JSP 가 있으면 boot 모듈은 실행 가능한 WAR |
| Spring Boot 2/3 | `spring_boot` | `boot_pom` | 모듈 여럿: 디렉토리는 그대로, pom 만 바꿈. 루트 → `base-parent`, `*-boot` 앱 모듈 → `boot-jar`, 나머지 → `comp-jar`. 모듈 하나(루트 pom 이 곧 앱)면 `layout`: 위 분할처럼 `{name}-boot`(Application 클래스와 Boot 설정) / `{name}-back` / `{name}-front`(`layout.boot_single_module: split` 기본, [14](14-boot-single-module-split.md)) |
| Tomcat 서블릿 전용 | `servlet_tomcat` | `layout` | `spring_legacy` 와 같은 분할. web.xml 등록은 생성 클래스 `WebXmlRegistrations` 로 옮긴다 |
| MSA (배포 서비스 여럿) | `msa` | `msa_pom` | 서비스마다 pom 만(부모·필수·선택 아티팩트). 디렉토리 구조는 손대지 않음 |

`{name}` 은 루트 artifactId 다(`layout.project_name` 으로 덮어쓸 수 있음). 좌표는 전부 설정에서 읽는다 — 이 문서의
`com.company.platform:base-parent` 같은 값은 `config/artifacts.example.yml` 의 자리표시자다. 자세한 규칙은
[06-company-rules-restructure.md](06-company-rules-restructure.md).

## 3. v2 흐름 한 장

```
 입력(폴더 / zip)
      |
      v
 [intake 접수] ---- 풀기 한도 넘은 ZIP / Struts 1 / Gradle / Ant / pom·build.xml 없음 / EAR 만 ----> 중단 (exit 3)
  - Maven 만. Ant(build.xml)는 "Maven 변환 후 신청 부탁드립니다." 로 거절(intake.ant_to_maven: true 면 pom 합성 후 계속)
  - 루트 pom 없는 형제 pom -> 루트 aggregator 생성. 구조를 유지하는 실행은 최상위 pom 이 하나면 결과 전에 지움
  - pom 복사본(stray) 무시, reactor 중복 정리, 사전 점검(Maven, JDK 21, 부모 설정)
  - as-is effective dependencyManagement 캡처
      |
      v
 [analyze 분석] ---- ADF 근거 2계열 이상 ----> 중단 (exit 3, adf-project)
  - 프로필(유형, Java, Spring/Boot 버전, 라이브러리), 권고(안내만)
  - 동봉 jar 스캔, 속 빈 리액터 판정(hollow-reactor -> 성공 아님)
      |
      v
 [plan 계획]  규칙 기반, LLM 없음 -> plan.json
      |
      v
 [transform 변환]  OpenRewrite 1회(레시피: Java 21 / jakarta / Boot 4 ...), 빌드 없음
      |
      v
 [restructure 재구성]  회사 레이아웃, 부모 pom, 필수·선택 아티팩트, 버전 정리,
                       동봉 jar 연결, 필터링 바이너리, JSP javax->jakarta   (LLM 없음)
      |
      v
 [structure review 구조 검토]  LLM 1회: critical -> 편집 적용 + 커밋, warning -> 보고서
      |
      v
 [verify 검증 빌드]  mvn clean package -Dmaven.test.skip=true
      |  실패
      v
 [script fix loop 수정 루프]  케이스(L2 서명)별 사다리:
      pre-try(sbmig-*, LLM 0회) -> 재사용(KB 저장 스크립트) -> 보강(LLM) -> 신규(LLM) -> 차단
      시도마다 커밋 -> 재빌드로 채점 -> 도움 안 되면 되돌림       (최대 50 라운드)
      |
      v
 [최종 빌드]  mvn clean package 를 반드시 한 번 더(도움 안 된 마지막 시도는 그 전에 되돌림;
              멈춤 요청으로 루프를 나왔고 트리가 그대로면 루프의 마지막 빌드가 최종 빌드)
      |
      v
 [finalize 마무리]  report.md(요청자용 안내서) / report.json / SBMIG-RESULT 한 줄
                    + KB 기록(kb-v2/: 오류 목록, 케이스, 저장 스크립트)
```

위 그림은 실행 방식 `full`(전체 진행)이다. 이관이 BUILD SUCCESS 로 끝나면(사내 프레임워크 실행은 실패해도) 마무리 뒤에 취약점 조치가 이어 돌 수 있다. 실행 방식
`remediation`(취약점 해결, `sbmig run --flow remediation`)은 접수 → 취약점 조치 → 마무리만 지나간다: 이관 단계·KB 없이(LLM은 깨진 후보 빌드의 수정 루프만) 올린
프로젝트를 그대로 빌드·검사·조치한다([11-remediations.md](11-remediations.md)).

사내 프레임워크 아티팩트(`framework.artifacts`)를 쓰는 프로젝트는 분석에서 범위 `jdk-jakarta`로 정해진다. 위 그림에서 재구성,
구조 검토, 수정 루프를 빼고 JDK 21과 jakarta 레시피, 빌드 1회만 돈다. 빌드 오류는 고치지 않고(LLM 호출 없음) 보고서에 남긴다(`framework.fix_loop: true`면 수정 루프가 돈다).
취약점 조치는 빌드가 실패해도 이어진다(버전을 바꿨으면 빌드 미확인 `INCOMPLETE`). 부모 pom과 프레임워크 버전은 그대로 둔다. 결과 줄에 `scope=jdk-jakarta`가 붙고, 화면과
보고서에 `<이름> 프레임워크는 JDK 21, Jakarta만 적용합니다.`가 나온다([13-framework-projects.md](13-framework-projects.md)).

**자동 변환이 실패한 실행.** 올린 그대로는 JDK 21에서 빌드되지 않는 프로젝트를 위해 레시피 실행은 실패한 곳에 따라 다른 방식으로 다시 실행한다(컴파일 오류를 넘기고, 실패한 플러그인을 건너뛰고, 마지막에 runNoFork. 설정 `openrewrite.ladder`, 저널 `rung` / `tolerated` / `tried`: [17](17-recipe-run-ladder.md)). 그래도 실패하면(실행을 이미 멈추게 하는 원인이 아닐 때) 이관은 이어 가되 그 사실을 남긴다
(`sbmig/rewrite/failure.py`, `Orchestrator._note_rewrite_failed`): 저널 `rewrite_failed {step, sets, reason}`(적용하지 못한 레시피 세트 이름, 이유는
첫 줄·비밀 지움·상대 경로·300자 이하), 플래그 `rewrite-failed`(결과 줄 `attn=`의 맨 앞), 인수인계 맨 앞 줄(수정 루프 없는 실행의 줄보다 앞:
「자동 변환(OpenRewrite)이 실패해 다음 변환을 적용하지 못했습니다: …. 원인: …. 파일은 변환되지 않았고, 빌드는 변환하지 않은 상태로 실행했습니다.
원인을 해결한 뒤 마이그레이션을 다시 실행해 주세요.」 방식을 둘 이상 실행했으면 원인 뒤에 「다음 방법으로 실행해 보았습니다: …」), 한국어 안내서의 「확인해 주세요」 첫 항목(멈춘 실행은 중단 사유 다음) 「자동 변환 실패」와 앞 문장(보통 실행: 「자동 변환(OpenRewrite)이 실패해 Java 21, Jakarta, Spring 버전 변환 레시피가 적용되지 않았습니다. …」; 변환만 하는 실행: 「빌드는 통과했지만 JDK 21과 Jakarta 자동 변환이 실패해 아무것도 변환되지 않았습니다. 그래서 이번 실행은 성공이 아닙니다. …」). 보통 실행은
빌드가 판정한다(재구성과 수정 루프가 빌드를 통과시킬 수 있다). **변환만 하는 사내 프레임워크 실행(범위 `jdk-jakarta`)은 변환이 실패하면 빌드가
통과해도 성공이 아니다**(`Orchestrator.build_succeeded`의 `not (self.reduced_scope and self.conversion_failed)`): `exit=2 build=ok … attn=rewrite-failed`,
머리 표 「❌ 변환 실패 (빌드는 통과)」(en `❌ NOT CONVERTED (the build passed)`), 프레임워크 절은 한 일에서 변환을 빼고 「**JDK 21과 Jakarta 변환이
실패해 아무것도 변환되지 않았습니다.**」로 알린다. 이어지는 취약점 조치는 `remediation.after_failed_build: framework`면 그래도 돌고, 빌드가 실패했을
때만 `baseline_may_fail`이다. 플릿 요약(`sbmig/fleet/runner.py`)은 이 경우를 빌드 실패로 적는다(열린 과제, 10).

**빌드 뒤 버전 정리.** 실행 방식 `full`, 범위 `full`(프레임워크 `upgrade`는 그 단계가 적용됐을 때, `convert`는 포함)에서 계획한 최종
빌드가 모두 통과하면, 생성한 루트 pom을 지우기 전·마무리 전·취약점 조치 전에 부모 체인(사내 부모, Spring Boot BOM과 가져온 BOM, 프로젝트
자신의 `<dependencyManagement>`)이 관리하는 버전 표기를 한 번 더 지운다(`Orchestrator`). 설정 `layout.final_version_tidy`: `any`(기본,
관리되면 지운다) / `gte`(관리 버전이 같거나 더 새로울 때만) / `off`. 관리 버전은 최종 트리의 effective pom(Maven 1회)에서 읽고, 읽지 못하면
추측하지 않고 건너뛴다. 손대지 않는 것은 재구성과 같다(사내 아티팩트와 부모, 리액터 모듈, `system` scope, classifier·jar가 아닌 type,
플러그인, 풀 수 없는 `${…}`). 지울 표기마다 적힌 버전과 관리 버전의 관계 `relation`이 붙는다: `same`, `older`(지우면 올라간다),
`newer`(지우면 내려간다), `unknown`(비교 불가, `newer`처럼 다룬다). 진행: 모두 지운 커밋 `tidy: versions the parent chain manages` → 검증
단계와 같은 빌드 → 실패하면 `newer`·`unknown`을 되살려 빌드 2 → 실패하면 `older`도 되살려 빌드 3 → 실패하면 모두 되살리고 더 빌드하지
않는다(추가 빌드 최대 3번, 되살릴 때마다 커밋). `older`는 대개 수정 루프가 빌드를 통과시키려고 일부러 적은 버전이라 따로 되살린다. 실패한
정리 빌드에는 수정 루프를 돌리지 않으며, 실행의 판정(`success`, `build_passed`, 종료 코드)은 전달하는 트리를 확인한 마지막 빌드의 것이다.
정리가 성공한 실행을 실패로 바꾸는 일은 없다. 중지 요청이나 시간 제한이 빌드 사이에 오면 통과한 빌드가 확인하지 않은 것은 모두 되살린다.
기록은 report.json의 `version_tidy`(`state`, `why`, `mode`, `removed`, `kept`, `builds`, `commit`, 행마다 `pom`·`key`·`kind`·`version`·`managed`·`relation`)와
저널 `version_tidy`(개수와 상태)다. `state` 읽는 법: `applied` = 모두 지웠고 빌드 통과, `partial` = `kept`를 되살리고 `removed`만 지운 채
통과(`older`까지 되살렸으면 빌드 3번), `reverted` = 모두 되살림(`why`: `build-failed`, `time-budget`, `stopped`, `error`; 결과 pom은
마지막으로 통과한 빌드의 것과 바이트까지 같다), `nothing` = 지울 것 없음, `skipped` = `why`가 `no-capture`, `time-budget`, `stopped`,
`error`, `unconfirmed` = 실패한 정리 빌드 뒤 pom을 되돌리지 못함(플래그 `version-tidy-unconfirmed`, 실행은 성공이 아니다, 종료 코드 2, 후속 조치 한 줄이 마지막으로 통과한 빌드의 커밋을 가리킨다; 정리가 판정을 바꾸는 유일한 경우). `commit`은 정리가 남긴 마지막 커밋이다. `applied`·`partial`이면 확인 빌드 뒤 관리 버전을 Maven에서 다시 읽어 지운 행을 고쳐 쓴다(`measured`: `measured` / 읽지 못하면 `planned`, 보고서가 한 문장으로 알린다; `corrected` = 예상과 달라 고친 행 수). 설정이 `off`이거나 대상이 아닌 실행(축소 범위, 드라이런, 빌드 실패, 중단)에는 기록이 없다. 보고서: 한국어 안내서는 「전환 내용」에 지운
개수와 짧은 표, 되살렸으면 「확인해 주세요」에 관리 버전보다 높은 버전 / 낮은 버전 항목을 따로 쓰고, 영어 보고서는 "Version tidy" 절에 상태,
방식, 추가 빌드 수, 행마다 관계를 쓴다. 취약점 조치가 일부러 높여 적는 버전은 정리 뒤에 쓰므로 그대로 남는다(그 결과를 나중에 다시 이관하면
그 실행의 정리가 지운다). 규약은 `docs/INTERFACES.md`의 빌드 뒤 버전 정리 절이다.

단계마다 코드 위치와 입출력은 [02-flow-and-nodes.md](02-flow-and-nodes.md) 에 있다.

## 4. 불변조건 7개 (깨면 안 된다)

| # | 불변조건 | 뜻 |
|---|---|---|
| 1 | **빌드 게이트** | 실행은 최종 `mvn clean package` 시도와 미해결 오류 목록이 담긴 보고서 없이 끝나지 않는다. 수정 루프는 모든 시도를 재빌드로 채점하고 도움이 안 된 것은 되돌린다 |
| 2 | 회사 특이사항은 설정에 | 회사 좌표·규칙은 config / knowledge YAML 에 두고 Python 코드에 넣지 않는다 |
| 3 | KB 는 파일 | 지식베이스는 파일 기반이다. 데이터베이스 금지 |
| 4 | 플러그인 이음새 고정 | `LLMRequest` / `LLMResponse` (1단), `FixerLike.propose_script` (2단), `sbmig.api.migrate(...)` 의 모양을 바꾸지 않는다 |
| 5 | 레시피 id 의 출처는 하나 | `knowledge/recipes/catalog.yml` 만이 레시피 id 목록이다. `sbmig recipes check` 와 스냅숏 테스트가 어긋남을 잡는다. 레시피 BOM 은 3.37.0 고정 |
| 6 | 테스트는 `out/` 에만 | 테스트·데모 실행은 `out/` 아래에만 쓴다. 저장소의 KB 폴더에 쓰지 않는다 |
| 7 | 수정 스크립트 격리 | 스크립트는 `sbmig.script` 로만 돈다: 정적 검사, `python -I` 자식 프로세스, 프로젝트 폴더로 제한된 도우미 API `p`, 시간 제한 + 프로세스 트리 종료. 실수를 막는 장치이지 악의적 작성자를 막는 샌드박스는 아니다 |

## 5. 왜 v2 인가

이전 사내 에이전트는 두 가지로 실패했다.

1. 수정 LLM 이 **빌드를 돌리지 않고 "끝났다"** 고 했다 → sbmig 는 루프의 주인이 오케스트레이터다. LLM 은 고칠 거리(스크립트·편집)만
   내고, 끝났는지는 Maven 이 정한다(불변조건 1).
2. **작은 LLM 의 레시피 선택**이 약했다 → 계획은 결정적(규칙 기반, `sbmig/plan/planner.py`)이다.

v2 는 현업의 결정 "레시피가 무엇을 바꿀지 모르니 넣지 않는다" 에서 나왔다. 그래서 OpenRewrite 는 꼭 필요한 세트만 **한 번** 돈다:
`UpgradeToJava21`, 필요할 때 `JavaxMigrationToJakarta`, Boot 프로젝트는 `UpgradeSpringBoot_4_0` + `SpringBootProperties_4_1`,
`spring_legacy` 는 `UpgradeSpringFramework_7_0` 과 쓰는 경우만 Security / Batch / Hibernate 레시피, `servlet_tomcat` 은 Servlet 6
제거 API 세트. 그 밖의 모든 문제는 **빌드 오류**로 두고, LLM 이 쓴 **파이썬 수정 스크립트**가 고친다. 스크립트는 오류 케이스별로
KB 에 저장되어 다음 프로젝트가 LLM 호출 없이 재사용한다. 레시피 세트는 `openrewrite.recipes` 에 있다.

## 6. 운영 모델

- 에이전트 **하나**가 프로젝트 **약 500 개**를 **엄격히 하나씩 차례로** 이관한다(`sbmig fleet`, `sbmig/fleet/`).
- 모든 실행이 같은 파일 KB(`kb.dir`, 기본 `kb-v2/`)를 쓴다. 앞 프로젝트가 저장한 스크립트를 뒤 프로젝트가 먼저 재사용한다
  (사다리의 "재사용" 칸, LLM 0회). 사람은 `sbmig kb cases list` / `sbmig kb cases show <case_id>` 로 본다.
- EOL 라이브러리(springfox, hystrix, sleuth …)에 `block` 정책은 **없다**("500 개가 모두 완벽할 수 없다"). 권고는 안내만:
  수정 프롬프트의 힌트 + 보고서 「확인해 주세요」. 교체는 레시피가 한다: Springfox · Sleuth 는 Boot 4 상위 레시피, Hystrix 는 사내 레시피(Resilience4j).
- LLM 키는 환경 변수(`LLM_API_KEY` 등, `.env`)에서만 온다. 키를 저장소·설정·로그에 쓰지 않는다.
- 회사 LLM 게이트웨이와 사내 에이전트 프레임워크는 어댑터 이음새(`llm.plugin`, `fix.plugin`)로 끼운다
  ([05-llm-gateway-and-prompts.md](05-llm-gateway-and-prompts.md)).

## 7. 종료 코드와 결과 한 줄

| 종료 코드 | 뜻 |
|---|---|
| 0 | 최종 빌드 성공, 차단 없음, 성공 판정 |
| 2 | 끝까지 돌았지만 성공이 아님: 미해결 오류·차단 케이스 남음, 재구성 실패, `hollow-reactor` 등 |
| 3 | 중단·거부: Maven 아님(Ant 포함), 풀기 한도를 넘은 ZIP, 루트 pom 없음, ADF, Maven/JDK 문제, 사내 부모 pom 해석 불가, 사용자 멈춤(최종 빌드가 다 끝난 뒤의 멈춤 요청은 무시) |

**사내 프레임워크 실행의 완료 표시.** 사내 프레임워크 프로젝트(범위 `jdk-jakarta`, [13](13-framework-projects.md))는 JDK 21, Jakarta 변환까지가
맡은 일이다. 그래서 변환을 끝낸 실행은 그 뒤 빌드가 실패해도(종료 코드 2, `build=FAIL` 그대로) 사람이 보는 자리에서 완료로 적는다.
판정은 `sbmig.report.result_line.conversion_complete` 한 곳이고 `report.json`에 이미 있는 값만 읽는다(이전 실행도 같은 규칙으로 보인다):

- 이관 실행이고 계획의 범위가 `jdk-jakarta`다.
- 플래그에 `aborted`, `aborted:<사유>`, `mvn-not-found`, `rewrite-failed`, `hollow-reactor`가 없다.
- 계획한 OpenRewrite 단계(레시피가 있는 것)마다 실행 결과가 있고 실패한 결과가 없다. 서비스마다 단계가 있는 MSA에서 시간 예산 때문에
  한 단계를 건너뛰면 완료가 아니다.
- 최종 빌드 결과가 있다(통과 여부는 보지 않는다).

| 자리 | 변환을 끝냈고 빌드가 실패한 실행 |
|---|---|
| 화면 | 제목 「JDK 21, Jakarta 변환을 마쳤습니다. 변환 뒤 빌드는 통과하지 않았습니다」(성공 색), 「지난 실행」 「완료」, 빌드 검증 단계는 빨간 실패 표시 대신 주의 색 느낌표, 레일 아래 「변환 뒤 빌드는 통과하지 않았습니다. 남은 오류는 보고서에 있습니다.」 |
| 상태(`GET /api/runs/{id}`, 목록) | `conversion_complete: true`. 종료 코드가 0·2가 아닌 실행(파드가 죽은 경우 등)에는 붙지 않는다 |
| 관리자 화면 | 결과 `converted`, 「변환 완료」 |
| 보고서 | 머리 표 「✅ JDK 21, Jakarta 변환 완료 (변환 뒤 빌드는 실패)」(en `✅ CONVERTED (the build does not pass)`), 그 아래 문단이 변환을 마쳤다는 말로 시작한다. 남은 오류 절은 그대로다 |

바뀌지 않는 것: `success`, 종료 코드, `SBMIG-RESULT`의 모든 값, 플릿의 `incomplete`, 오류 목록. OpenRewrite가 읽지 못해 변환하지 않은 파일과
javax가 남은 JSP는 완료 표시를 막지 않고 「확인해 주세요」에 적는다(읽지 못한 파일은 「변환되지 않은 파일」 줄에 이름과 함께). 변환이 실패했거나 중단된 실행은 이전과 같이 보인다.

마지막 줄 `SBMIG-RESULT run=<id> exit=<n> build=<ok|FAIL> unresolved=<n> blocked=<n> … attn=<codes> review=<v>` 는 운영자가 회사 PC
화면에서 손으로 옮겨 적는 줄이다(`sbmig/report/result_line.py`). 읽는 법은 [03-run-debug-and-logs.md](03-run-debug-and-logs.md).

## 8. 용어표

| 한국어 | 영어 | 코드 이름 / 위치 | 뜻 |
|---|---|---|---|
| 접수 | intake | `Orchestrator.step_intake` | 입력 검사(Ant·Gradle 거절), aggregator 생성, 사전 점검 |
| 분석 / 프로필 | analyze / profile | `analyze_project`, `ProjectProfile` | 유형·Java·Spring/Boot 버전·라이브러리 파악 |
| 계획 | plan | `build_plan`, `MigrationPlan` | 실행할 단계 목록(`transform.rewrite`, `restructure.*`, `verify.build`) |
| 변환(OpenRewrite 1회) | transform.rewrite | `sbmig/rewrite/runner.py` | Java 21 / jakarta / Boot 4 레시피를 한 번에 |
| 재구성 | restructure | `Restructurer.apply` | 회사 레이아웃, 부모 pom, 버전 정리 (LLM 없음) |
| 구조 검토 | structure review | `StructureReviewer` | LLM 이 pom·모듈·인코딩·리소스를 회사 규칙으로 검토 |
| 검증 빌드 | verify.build | `_step_verify` | `mvn clean package -Dmaven.test.skip=true` |
| 수정 루프 / 라운드 | fix loop / round | `BuildFixLoop` (`sbmig/loop/fixloop.py`) | 빌드 실패 → 케이스별 시도 → 재빌드 반복 |
| 케이스 / 케이스 ID | case / case_id | `sha1(L2)[:10]` | 오류 사례 하나. 폴더 `kb-v2/cases/<case_id>/` |
| L1 / L2 서명 | L1 / L2 signature | `sbmig/build/signatures.py` | 경로·숫자·이름을 지운 정규화 키. L2 가 더 거칠고 케이스를 정한다 |
| 클러스터 | cluster | `sbmig/triage/cluster.py` | 한 라운드에 같은 케이스로 묶인 오류들 |
| 사다리 | ladder | `sbmig/triage/scripts.py` | 케이스가 다음에 받을 단계: 재사용 → 보강 → 신규 → 차단 |
| 재사용 / 보강 / 신규 | reuse / augment / new | 출처 `kb-script` / `llm-augment` / `llm-new` | 저장본 그대로(LLM 0회) / LLM 이 이번 실행의 마지막 스크립트를 고침 / LLM 이 새로 씀 |
| 사전 시도 | pre-try | `sbmig-version`, `sbmig-resources`, `sbmig-jakarta`, `sbmig-bundled` | LLM 전에 sbmig 가 결정적으로 한 번 고침(버전 채우기, 필터링 제외 확장자, jakarta 빌드 교체, 동봉 jar 연결) |
| 시도 | try / attempt | `FixAttempt` | 스크립트(또는 편집) 한 번 + 재빌드 + 점수 |
| 저장된 스크립트 | stored script | `kb-v2/cases/<case_id>/fix_v<N>.py` | 케이스 폴더에 버전별로 쌓이는 수정 스크립트 |
| 스크립트 없는 직접 수정 | `no_script` + edits | `sbmig/script/edits.py` | LLM 이 스크립트 대신 편집 목록을 돌려줌 |
| 채점 | scoring | `_score` (fixloop) | 재빌드 결과로 개선 / 부분 / 변화 없음 / 악화 / 판정 불가 |
| 되돌리기 | rollback / revert | `script_rollback` 저널 | 도움이 안 된 시도의 커밋을 되돌림(케이스의 다음 시도 전, 그리고 루프가 끝날 때 마지막 시도가 `no_change` / `inconclusive` 면 최종 빌드 전) |
| 차단 / 차단 정책 | BLOCKED / blocked_policy | `loop.blocked_policy`, `sbmig/triage/blocked.py` | 더 시도하지 않는 케이스와 그 기준. `repeated_failure`, `needs_owner` 등 |
| 소유팀 결정 | needs_owner | `BlockReason.NEEDS_OWNER` | LLM 이 프로젝트 밖 장애물을 이유로 거절 → 담당팀이 정함 |
| 지식베이스(파일) | KB | `kb.dir`, `sbmig/errors/cases.py` | `errors.jsonl`, `cases.md`, `cases/<case_id>/` — DB 금지 |
| 재색인 | reindex | `sbmig kb reindex` | 원본 오류 기록으로 케이스·실적을 다시 셈 |
| 인수인계 | Handover | `sbmig/report/handover.py` | 사람이 이어서 할 일. ko 보고서는 「확인해 주세요」, en 보고서는 맨 앞 Handover 절 |
| 코드 수정 내역 | code changes | `sbmig/report/changes.py`, `RunReport.code_changes` | 자동 변환 직후 커밋과 최종 트리 사이의 파일별 순변경(diff). ko 보고서 「코드 수정 내역」 |
| 운영자 확인 필요 | operator check | `major=` 필드 | 메이저 업그레이드·라이브러리 교체 등 사람이 봐야 하는 것 |
| 권고 | advisory | `knowledge/libraries/advisories.yml` | EOL 라이브러리 안내(차단 없음) |
| 필수 / 선택 사내 아티팩트 | mandatory / optional | `artifacts.mandatory`, `artifacts.optional` | 루트 pom 의 필수 2개, 쓰던 것만 올리는 선택 8개 |
| 사내 부모 pom | base-parent / boot-jar / comp-jar | `artifacts.parent`, `artifacts.boot_parent`, `artifacts.comp_parent` | 루트 / boot 모듈 / 그 밖 모듈의 부모 |
| 부모 체인 | parent chain | `sbmig/build/parent_chain.py` | 사내 부모 pom 의 `<parent>` 와 BOM import 를 따라 읽은 관리 버전·속성 |
| 사내 프레임워크 프로젝트 / 범위 | framework project / scope | `framework.artifacts`, `MigrationPlan.scope` | 사내 프레임워크를 쓰는 프로젝트. 범위 `jdk-jakarta`는 재구성·구조 검토·빌드 오류 수정 없이 JDK 21과 jakarta 변환, 빌드 1회만 한다 |
| 동봉 jar | bundled jar | `sbmig/analyze/bundled_jars.py`, `sbmig/restructure/bundled_jars.py` | 트리 안에 있지만 어떤 pom 도 선언하지 않은 jar(`WEB-INF/lib` …) |
| 속 빈 리액터 | hollow reactor | `sbmig/analyze/hollow.py`, 플래그 `hollow-reactor` | 모듈이 컴파일하는 소스가 없고 진짜 소스는 트리의 다른 곳 → 성공 아님 |
| 떠도는 pom 복사본 | stray pom copy | `find_stray_pom_copies` (`sbmig/analyze/pom_parser.py`) | IDE 출력·백업 폴더 안의 모듈 통째 복사본 → 무시 |
| ADF 프로젝트 | Oracle ADF (JDeveloper) | `sbmig/analyze/adf.py`, 플래그 `adf-project` | 근거 2계열 이상이면 변환하지 않고 중단 |
| Struts 1 프로젝트 | Struts 1 (javax.servlet 전용) | `sbmig/analyze/struts1.py`, 플래그 `struts1-project` | 코드가 쓰고 설정이나 빌드가 가져오거나, 코드는 없어도 web.xml이 Struts 1 서블릿을 등록하고 그 서블릿이 읽는 설정 파일에 action 매핑이 있으면 접수에서 Maven 호출 전에 중단 |
| 지원하지 않는 프레임워크 버전 | framework version floor | `sbmig/analyze/framework_floor.py`, `framework.min_supported_version`, 플래그 `framework-version-unsupported` | 사내 프레임워크의 가장 낮은 버전이 이 값보다 낮으면 거절(exit 3). 앞쪽 숫자만 비교(`4.0.0-SNAPSHOT`은 `4`보다 낮지 않다). `convert`는 접수에서 전환 전에(pom 글로 거절할 수 없으면 Maven에 한 번 묻는다), 나머지는 분석에서 프레임워크 실행으로 표시하기 전에. 빌드에 드는 pom만 보고(test 범위 제외), 설정한 이름으로 답이 없으면 groupId만 다른 선언, 그다음 업그레이드가 올릴 선언을 본다. 트리 안의 jar는 같은 모듈에 Maven이 아는 항목이 없을 때만 본다. profile이나 `.mvn/maven.config`가 바꿀 수 있는 버전은 pom 글로 읽지 않는다. 판단한 버전을 모두 읽었을 때만 통과한다. 값은 따옴표 안에 숫자와 점만(`"2"`, 환경 변수는 쓰인 그대로), `upgrade.min_version`보다 낮아야 한다(아니면 경고). 버전을 못 읽으면 거절하지 않고 한 줄 남긴다. 거절한 실행에는 프레임워크 안내도 범위도 없다. 비우면 검사 안 함 |
| 합성 pom | Ant → Maven | `sbmig/analyze/ant.py` | build.xml 만 있는 프로젝트에 pom.xml 을 만들어 줌. `intake.ant_to_maven: true` 일 때만(기본은 거절) |
| 생성 aggregator | generated aggregator | `sbmig/analyze/aggregator.py` | 루트 pom 없는 형제 pom 들을 묶는 루트 pom. 구조를 유지하는 실행(범위 `jdk-jakarta`)에서 최상위 pom 이 하나면 마지막 빌드 뒤, 보고서·`changes.patch`·`result.zip` 보다 먼저 지운다: 커밋 `finalize: generated root pom removed (…)`, 플래그 `aggregator-removed`, 저널 `aggregator_removed`(남길 때는 `aggregator_kept`). 이어지는 취약점 조치는 최상위 pom 의 폴더(예: `APP`)에서 빌드한다. 모듈을 프로필 안에서만 나열하는 트리는 [27](27-profile-modules.md) |
| 케이스 스레드 | case thread | `llm.case_thread` | 한 케이스의 보강 요청이 게이트웨이 세션을 이어 받는 방식(기본 꺼짐) |
| 재생 / 가짜 LLM | replay / fake provider | `llm.provider: fake` | 오프라인 테스트용 LLM 응답 재생(`replay/llm-NNN.json`) |
| 회사 LLM 게이트웨이 | company gateway | `sbmig/fix/company.py`, `llm.gateway` | `LLM_BASE_URL` 로 가는 `requests.post` 한 번 |
| 일괄 실행 | fleet | `sbmig fleet` | 여러 프로젝트를 순차로 |
| 현업 / 운영자 | business team / operator | — | 요청한 팀 / 도구를 돌리는 사람 |

## 확인하는 법

```
.venv/bin/python -m sbmig.cli --help                       # 명령 목록
grep -n "class CaseType" -A8 sbmig/core/models.py          # 유형 값
grep -n "^target:" -A4 config/default.yml                  # 목표 버전
grep -n "def report_exit_code" -A12 sbmig/report/result_line.py   # 종료 코드 0 / 2 / 3
grep -n "TrySource" -A2 sbmig/core/models.py               # 시도 출처(pre-try 이름 포함)
grep -n "recipes:" -A40 config/default.yml                 # 레시피 세트
grep -n "max_iterations" config/default.yml                # 수정 루프 라운드 수
sed -n 1,40p sbmig/errors/cases.py                         # KB 폴더 모양
.venv/bin/python -m pytest tests/docs/test_agent_doc.py -p no:cacheprovider -q
```
