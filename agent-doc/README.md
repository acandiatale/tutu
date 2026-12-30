# agent-doc — 사내 LLM 에게 먹이는 sbmig 문서 묶음

> 다루는 것: 이 폴더의 쓰임새, 파일 목록, 일 종류별로 어떤 파일을 함께 넣어야 하는지, LLM 이 지켜야 할 규칙.
> 언제 읽나: sbmig 를 처음 만지는 사람과 그 사람이 쓰는 LLM 이 맨 먼저 읽는다.
> 함께 읽을 파일: [00-what-sbmig-is.md](00-what-sbmig-is.md) 를 항상 같이 넣는다.

## 이 묶음이 무엇인가

sbmig 는 사내 Maven 프로젝트를 **JDK 21 + Spring Boot 4.1** 로 옮기고 취약한 라이브러리 버전을 조치하는 에이전트다(Ant 프로젝트는 받지 않는다). 이 폴더는 그 코드를 **코드를 직접 못 보는
사내 LLM**(Claude Sonnet / Haiku 급, GPT 급 — 채팅창이든 에이전트 프레임워크든) 에게 설명하기 위해 쓴 한국어 문서 묶음이다. 담당자가
이 파일들을 LLM 에 붙여 넣고 "이 실행이 왜 이렇게 끝났나", "이 규칙을 바꾸려면 어디를 고치나" 를 같이 보게 하는 용도다.

사람이 읽는 긴 설명서는 따로 있다. 처음 맡는 사람이 가장 먼저 읽는 안내 `docs/handover/HANDOVER.md`, 단계마다 부르는 함수를 순서대로 적은 `docs/workflow/README.md`, 설계서 `docs/migration-agent/README.md`, 결정 기록
`docs/v2/PLAN-v2.md` 와 `docs/PLAN.md`, 계약 `docs/INTERFACES.md`. 이 묶음은 그것들을 **LLM 한 번에 들어가는 크기**(파일마다 350 줄 /
30 KB 아래)로 다시 쓴 것이고, 모든 경로·설정 키·명령 이름이 코드와 맞는지 `tests/docs/test_agent_doc.py` 가 검사한다.

## 파일 목록

| 파일 | 한 줄 요약 | 크기 감 |
|---|---|---|
| [00-what-sbmig-is.md](00-what-sbmig-is.md) | sbmig 가 무엇이고 무엇까지 하는지, 흐름 한 장, 불변식, 용어표 | 항상 넣는다 |
| [01-repo-map.md](01-repo-map.md) | 폴더·패키지 지도, 진입점, "이 일을 하려면 이 파일" 표 | 코드를 고칠 때 |
| [02-flow-and-nodes.md](02-flow-and-nodes.md) | 실행 단계마다 코드 위치, 읽는 것·결정·남기는 것, 실패하는 방식 | 흐름을 따라갈 때 |
| [03-run-debug-and-logs.md](03-run-debug-and-logs.md) | 실행 명령, 실행 디렉터리 지도, 로그 줄, 저널 이벤트, 종료 코드, 진단 절차와 요약 카드 | 실행 결과를 볼 때 |
| [04-cases-scripts-kb.md](04-cases-scripts-kb.md) | 케이스(오류 서명)와 사다리, 채점, 스크립트 실행기, KB 파일, `sbmig kb` 명령 | 수정 루프·KB 를 볼 때 |
| [05-llm-gateway-and-prompts.md](05-llm-gateway-and-prompts.md) | LLM 공급자와 게이트웨이, `.env` 변수, 프롬프트와 답 형식, 노트·권고, 사용량의 모델 이름(요청한 role과 실제 모델) | LLM 호출이나 사용량·비용을 볼 때 |
| [06-company-rules-restructure.md](06-company-rules-restructure.md) | 회사 레이아웃·버전·동봉 jar·접수 규칙이 코드에 어떻게 들어 있는지 | 회사 규칙을 바꿀 때 |
| [07-config-and-knowledge.md](07-config-and-knowledge.md) | 설정 파일의 층과 절, 회사 파일 만드는 법, `knowledge/` 데이터 | 설정을 바꿀 때 |
| [08-dev-conventions-and-tests.md](08-dev-conventions-and-tests.md) | 코드를 고칠 때의 규약(한국어 주석, 불변식, YAML 우선), 테스트, 체크리스트 | 코드를 고칠 때 |
| [09-deploy-and-ops.md](09-deploy-and-ops.md) | PC·리눅스·컨테이너·쿠버네티스 두 모양, 플릿, KB 이동, 문제 보고 | 설치·운영할 때 |
| [10-open-items-and-history.md](10-open-items-and-history.md) | 지금까지 온 길, 회사 실행에서 겪은 사례, 열린 결정 | 배경이 필요할 때 |
| [11-remediations.md](11-remediations.md) | 이관이 BUILD SUCCESS 로 끝난 빌드 파드에서 이어 돌거나 실행 방식 `remediation` 으로 따로 도는 취약점 조치(별도 그래프, `/api/remediations`, IVAS, 버전 글자 수정, 깨진 후보 빌드의 수정 루프(작업 복사본)): 노드, 상태별 할 일, 진단, 설정 키, 고칠 자리 | 조치 작업을 볼 때 |
| [12-remediation-report.md](12-remediation-report.md) | 조치 보고서의 절과 절마다 할 일, 사내 라이브러리 안내(담당자 몫으로 빠지는 항목), 제안의 적용 범위, 용어표, 영어 문장을 한국어로 보여 주는 규칙 | 조치 보고서를 읽거나 바꿀 때 |
| [13-framework-projects.md](13-framework-projects.md) | 사내 프레임워크 아티팩트를 쓰는 프로젝트: 찾는 곳과 순서, JDK 21과 jakarta 변환 뒤 빌드 1회만 하고 오류는 고치지 않는 실행(범위 `jdk-jakarta`), 켜는 법, 프레임워크 이름, 결과 줄·보고서·화면, 진단할 줄, 수정 루프를 켰을 때와 조치에서 달라지는 것 | 프레임워크 프로젝트를 볼 때 |
| [14-boot-single-module-split.md](14-boot-single-module-split.md) | 모듈이 하나인 Spring Boot 앱을 boot / back / front 로 나누는 규칙: 적용 조건, 모듈마다 가는 것, 테스트, 인수인계 세 줄, 알려진 한계, `wrap` | Boot 프로젝트의 결과 구조를 볼 때 |
| [15-framework-conversion.md](15-framework-conversion.md) | 사내 프레임워크 프로젝트를 Spring Boot 프로젝트로 새로 만드는 처리 방법 `convert`: 누가 고르는지(화면, `--framework-mode`, `framework.mode`), 접수에서 하는 일, 이름의 출처(루트 pom), `convert` 설정 키, 커밋·플래그·저널·`convert/queue.json`·보고서 절, 멈추는 경우와 할 일, 옮기지 않는 것, 증상표, 고칠 자리 | 전환한 실행을 볼 때 |
| [16-framework-upgrade.md](16-framework-upgrade.md) | 사내 프레임워크를 그대로 두고 그 프레임워크의 Spring Boot 버전으로 올리는 처리 방법 `upgrade`: 세 방법의 차이, 누가 고르는지, 접수에서 하는 일, pom·`web.xml`·dispatcher·컨텍스트 XML·데이터소스·생성 파일 규칙, `upgrade` 설정 키, 커밋·플래그·`report.json`·보고서 절, 확인 항목 코드와 할 일, 멈추는 경우, 하지 않는 것, 증상표, 고칠 자리 | 업그레이드한 실행을 볼 때 |
| [17-recipe-run-ladder.md](17-recipe-run-ladder.md) | 올린 그대로는 JDK 21에서 빌드되지 않는 프로젝트의 자동 변환(OpenRewrite): 네 가지 실행 방식과 쓰는 때, `openrewrite.ladder` / `skip_retries` / `skip_properties`, 건너뛰기 표, 저널 `rung` / `tolerated` / `tried`, 로그 줄, 진단. 지원 종료 라이브러리(Hystrix, Sleuth, Springfox)의 마무리 단계: `completion` 설정, `library_completions`의 `state` / `why` / `by`, 레시피 버전과 빠진 묶음 | 변환이 실패했거나 일부만 된 실행을 볼 때, 권고가 「교체 완료」가 아닐 때 |
| [18-packaging-check.md](18-packaging-check.md) | 산출물 비교: 원래 빌드가 war / jar에 넣던 파일이 이관한 결과물에도 들어 있는지 보는 단계, `packaged-content-missing`, 보고서의 「결과물에 빠진 파일」, `packaging_check` 설정, `logs/asis-artifacts.json`, 올린 그대로 빌드하는 JDK(`build.asis_java_home`, 취약점 해결만 하는 실행의 JDK 포함) | 빌드는 성공했는데 설정 파일이나 JSP가 결과물에 없다는 실행을 볼 때 |
| [19-web-registrations-and-jsp.md](19-web-registrations-and-jsp.md) | web.xml이 등록한 라이브러리 필터·서블릿·리스너의 Jakarta 빌드와 Tomcat 11 안전장치(`KeepResponseOpenAfterForward`), `*.jsp`에 매핑한 프로젝트 서블릿(`JspServletMappingForProject`), 프로젝트 코드가 WEB-INF 아래 경로를 가리킬 때 JSP를 옮기지 않는 규칙 | 빌드와 기동은 되는데 화면이 404, 빈 화면, 장식 없는 화면으로 나오는 실행을 볼 때 |
| [20-remediation-versions.md](20-remediation-versions.md) | 취약점 조치가 고르는 버전: 저장소 전체 목록과 직접 확인(「저장소에 없다」는 모두 답했을 때만), 한 라이브러리의 여러 취약점, 패치 버전이 없을 때(`remediation.policy.no_hint_target`), 라이브러리마다 한 행인 보고서와 직접 확인 절의 필요한 조치·이유·할 일 | 조치가 고른 버전이나 직접 확인 절을 볼 때 |
| [21-framework-port.md](21-framework-port.md) | 사내 규정 전환에서 사내 프레임워크를 쓴다고 남긴 클래스를 빌드가 통과한 뒤 LLM 이 다시 쓰고 그 클래스와 Bean 정의를 되돌려 넣는 단계(`convert.port`): 언제 도는지, LLM 에 주는 것과 가리는 것, 클래스마다 두 번 묻기, 빌드와 되돌리기, 기록·저널·보고서 절, 이유 코드와 할 일, 픽스처로 실행 확인하는 법, 알려진 한계 | `own-code-ported` 플래그가 있거나 옮겨 쓴 클래스를 볼 때 |
| [22-web-sso.md](22-web-sso.md) | 웹 화면의 회사 SSO 로그인(`SBMIG_SSO_*`): 켜고 끄기, 설정 값, SSO 가 유일한 출입구인 것, 브라우저가 지나는 길(`/valid`), validcheck 와 판정, 대조 확인과 판정 기억, 요청자 화면과 `sso return:` 로그, `sbmig sso-probe`, 알려진 한계 | 웹 파드가 `SSO_CONFIG_INVALID` 로 뜨지 않거나 로그인이 오갈 때 |
| [23-framework-upgrade-guide-map.md](23-framework-upgrade-guide-map.md) | 벤더의 프레임워크 업그레이드 가이드(1단계, 2단계 사용자용)의 항목마다 처리 방법 `upgrade` 가 하는 일: 구분(자동 적용, 일부 자동 + 확인, 확인 항목으로 안내, 다르게 적용, 하지 않음, 해당 없음), 근거 파일, 가이드와 다르게 한 것과 이유, 가이드에 없지만 하는 일, 사람이 확인할 것 | 산출물 양식에 가이드 적용 내용을 적을 때 |
| [24-framework-upgrade-guide-map-modules.md](24-framework-upgrade-guide-map-modules.md) | 같은 대응표의 모듈별 가이드 다섯(MyBatis, MongoDB, UI 연계 모듈, Redis, EAI 연계 모듈): 항목마다 sbmig 가 하는 일, 구분, 근거 | 산출물 양식에 모듈별 가이드 적용 내용을 적을 때 |
| [25-framework-upgrade-transactions.md](25-framework-upgrade-transactions.md) | 처리 방법 `upgrade` 에서 XML 에 트랜잭션 관리자가 여러 개일 때: Spring Boot 의 트랜잭션 자동 설정이 `<tx:annotation-driven>` 선언을 대신하는 문제(잰 결과), 관리자와 선언을 세는 규칙, 설정 한 줄(`spring.autoconfigure.exclude`)과 확인 항목 `TX_MANAGERS`, 규칙 키, 보고서 문장, 진단 | 항목 `TX_MANAGERS` 가 있거나 `@Transactional` 호출이 실패할 때 |
| [26-xml-beans-to-java.md](26-xml-beans-to-java.md) | 실행이 만든 애플리케이션 클래스가 불러오는 Spring XML 의 빈 정의를 빌드가 통과한 뒤 LLM 이 Java 설정 클래스로 옮기고 빌드가 다시 통과할 때만 남기는 단계(`beanjava.enabled`): 세 처리 방법에서 언제 돌고 언제 흔적이 없는지, 맡기는 파일과 XML 에 남는 빈의 이유, 답 검사, 빌드와 되돌리기, `record.json` 읽는 법, 이유 표, 끄는 법, 결과에서 확인할 것(띄워 보지 않음), 코드 자리, 픽스처 추가 | `bean-java-applied` 플래그가 있거나 어떤 빈이 왜 XML 에 남았는지 볼 때 |
| [27-profile-modules.md](27-profile-modules.md) | 루트 pom 이 없고 최상위 pom 이 모듈을 프로필 안에서만 나열하는 프로젝트: 접수가 프로필의 모듈 목록을 실행하는 동안 치워 두는 일, 끝날 때 되돌리거나 루트 pom 에 남기는 조건, 인수인계 문장, 저널과 기록 파일, 치울 수 없을 때, 취약점 조치의 한계 | 프로필 모듈이 있는 프로젝트를 볼 때 |
| [28-ivas-scan-incomplete.md](28-ivas-scan-incomplete.md) | 취약점 조치가 검사 미완료(`scan_incomplete`)로 끝났을 때 사유별로 어느 쪽 문제인지 가리는 법: 요약과 상세 목록의 대조, sbmig 가 읽지 않는 요약 범주를 보고서에 알리는 동작(`remediation.unhandled_categories`), 분석 상태 코드, 볼 파일과 저널, IVAS 에 올리는 프로젝트 이름의 틀(`remediation.ivas_project_name`)과 업로드가 거절됐을 때 | IVAS 검사가 미완료로 끝났거나 보고서에 읽지 않는 범주 문장이 보일 때, IVAS 프로젝트 이름을 바꿀 때 |
| [29-classifier-unread-pom-copies.md](29-classifier-unread-pom-copies.md) | 프레임워크 업그레이드가 `<classifier>` 를 지우거나 두는 조건과 보고서 묶음, XML 로 읽을 수 없는 pom 을 실행에서 빼는 조건과 취약점 조치의 빌드 설정 점검, 「pom 복사본 무시」 가 묶음 pom 을 가리지 않는 조건, 묶음 pom 과 모듈의 좌표가 같을 때의 결과 | 구분자 묶음이나 플래그 `pom-unreadable-left-out`, 「(none)」 거절 문의가 보일 때 |
| [30-framework-group-id-mvn-guard.md](30-framework-group-id-mvn-guard.md) | 프레임워크를 다른 groupId 로 선언한 프로젝트를 `upgrade.group_id` 로 올리는 규칙과 보고서 묶음, LLM 답이 `.mvn/` 아래를 쓰지 못하게 한 것 | 「… 이름으로 선언하고 있고 … 올릴 수 없습니다」 문장이 나오거나, 수정 시도가 프로젝트의 settings 파일만 고치다 끝났을 때 |
| [31-removed-bundled-jars.md](31-removed-bundled-jars.md) | 최종 빌드 뒤에 저장소에서 받는 라이브러리의 jar 파일을 지우는 단계: 규칙, 지우지 않는 이유 코드, 확인 방법, 상태와 플래그, `layout.remove_bundled_jars` | 결과에서 jar 파일이 없어졌거나 플래그 `bundled-jars-removed`, `bundled-jars-unconfirmed`, `bundled-jars-not-restored` 가 보일 때 |
| [32-javax-library-table.md](32-javax-library-table.md) | javax 용 라이브러리의 Jakarta 빌드 찾기: 차단(`external_javax_api`)의 뜻, 저장소를 찾아보는 순서와 확인 방법, 회사 표 `libraries.yml` 에 적는 법(`jakarta_key`, groupId 자리의 `*`), 저널 `library_lookup` | 빌드 오류에 javax 와 jakarta 타입이 맞지 않는다는 줄이 남고 수정 루프가 일찍 끝날 때, 같은 라이브러리가 여러 groupId 로 저장소에 있을 때 |
| [33-jdk-tools-jar.md](33-jdk-tools-jar.md) | JDK 의 `tools.jar` 를 `system` scope 로 선언한 의존성을 접수가 지우는 규칙: 대상, 올린 그대로 빌드에 다시 넣는 조건, 플래그와 저널, `intake.drop_jdk_tools_jar`, 지운 뒤 남는 컴파일 오류 | 빌드 오류에 `systemPath` 가 `must specify an absolute path` 라는 줄이 있을 때, 플래그 `jdk-tools-jar-removed` 가 보일 때 |
| [34-xml-elements-by-rule.md](34-xml-elements-by-rule.md) | XML 빈을 Java 로 옮기는 단계가 LLM 없이 규칙으로 옮기는 요소: `<alias>`, `context:annotation-config`, `context:component-scan`, `aop:aspectj-autoproxy` 의 조건과 Java 형태, 놓이는 곳, 기록의 `by_rule`, 원래와 다른 점 | 빈은 옮겨졌는데 XML 파일과 `@ImportResource` 가 남았을 때, 결과에 `…Aliases` 클래스나 `@ComponentScan` 줄이 보일 때 |
| [35-unlisted-poms.md](35-unlisted-poms.md) | 어느 `<modules>` 에도 없는 pom: 부모가 애플리케이션 안의 pom 이면 함께 바꾸고 빌드하는 조건, 그 밖의 pom 을 보고서에 적는 문장, 설정 `intake.parent_linked_poms` | 따로 빌드하는 배치 폴더가 결과에서 바뀌었는지 묻는 문의가 왔을 때, 보고서에 묶이지 않은 pom 문장이 나왔을 때 |
| [36-jars-without-jakarta.md](36-jars-without-jakarta.md) | 프로젝트 안의 jar 가 예전 `javax` API 로 컴파일되어 Jakarta 를 지원하지 않을 때 보고서가 그 jar 의 이름을 적는 규칙: 두 가지 문장, 대상과 대상이 아닌 jar, 기록 `javax_only_jars`, 한계 | 빌드가 `javax` 타입 때문에 실패했는데 어느 jar 때문인지 물을 때, 보고서의 「Jakarta를 지원하지 않는 jar」 항목이 맞는지 확인할 때 |

새 주제는 다음 번호(16, 17 …)로 더하고 이 표와 아래 "일 종류별" 표에 한 줄씩 적는다. 날짜·버전 꼬리표는 여전히 10 번에만 쓴다.

## 일 종류별로 넣을 파일

| 하려는 일 | 넣을 파일 |
|---|---|
| 끝난 실행이 왜 그렇게 끝났는지 진단 | 00, 03, 04 (+ 실행 디렉터리의 `report.md`, `errors.md`, `sbmig.log` 발췌) |
| LLM 이 이상한 답을 한 이유 | 00, 05, 04 (+ `llm.record_dir` 의 기록 파일 하나) |
| 회사 규칙(부모 pom, 모듈, 버전, jar) 을 바꾸기 | 00, 06, 07, 08, 01 (모듈 하나인 Boot 앱은 + 14) |
| 설정만 바꾸기 | 00, 07 (+ `config/default.yml` 의 해당 절 — 주석이 한국어 설명이다) |
| 코드 고치기 전 온보딩 | 00, 01, 02, 08 |
| 설치·배포·쿠버네티스 | 00, 09 (+ `deploy/README.md`), SSO 로그인은 + 22 |
| "왜 이렇게 만들었나" 배경 | 00, 10 (+ `docs/v2/PLAN-v2.md`) |
| 취약점 조치 작업 진단·규칙 변경 | 00, 11 (+ 실행 폴더의 `state.json`, `journal.jsonl`, 검사 파일 발췌), 고른 버전은 + 20, 배포는 + 09 |
| 조치 보고서 읽기, 사내 라이브러리 안내·보고서 문장 변경 | 00, 11, 12, 20 (+ 실행 폴더의 `remediation/report.md`) |
| 사내 프레임워크 프로젝트의 실행 진단·규칙 변경 | 00, 13, 03 (+ 저널의 `framework_project` / `framework_check` 줄), 조치 쪽은 + 12 |
| 사내 규정으로 전환한 실행의 진단·전환 규칙 변경 | 00, 15, 13, 03 (+ 실행 폴더의 `convert/queue.json`, 저널의 `framework_converted` 줄), 규칙은 + `docs/FW-CONVERT.md`, LLM 으로 옮겨 쓴 클래스는 + 21 |
| XML 빈 정의를 Java 설정으로 옮긴 결과 진단 | 00, 26, 03 (+ 실행 폴더의 `beanjava/record.json`, 저널의 `bean_java` / `bean_java_try` 줄), 처리 방법별 배경은 + 16, 15, 06 |
| 모듈을 프로필 안에서만 나열하는 프로젝트의 실행 진단 | 00, 27, 03 (+ 저널의 `aggregator_generated`, `profile_modules_put_back` / `profile_modules_moved` 줄, 실행 폴더의 `logs/profile-modules.json`), 업그레이드는 + 16 |

Haiku 급 모델은 한 번에 세 파일 안팎이 안전하고, Sonnet / GPT 급은 묶음 전체를 넣어도 된다.

## LLM 이 지켜야 할 규칙 (붙여 넣을 때 같이 준다)

1. **이 문서는 코드의 요약이고 코드가 진실이다.** 문서와 코드가 다르면 코드를 따르고, 다른 점을 보고한다. 각 파일 끝의
   "확인하는 법" 에 있는 명령으로 주장을 검증할 수 있다.
2. **버전과 좌표를 추측하지 않는다.** 라이브러리 버전은 부모 체인 → 목표 Boot BOM → as-is → 저장소 순으로 사실에서만 온다.
   사내 아티팩트 좌표는 문서 어디에도 실물이 없다(`com.company.platform:base-parent` 같은 자리표시자만). 실물은 회사 PC 의
   `config/artifacts.yml` 에만 있다.
3. **회사 고유값은 Python 코드가 아니라 `config/` 와 `knowledge/` 의 YAML 에 넣는다.** 폴더 이름으로 판단하는 규칙을 코드에
   넣지 않는다(내용 기반으로 판단한다).
4. **비밀값은 환경 변수(`.env`)에만 있다.** 키·토큰을 yml, 코드, 로그, 문서에 쓰지 않는다. `.env` 파일 내용을 출력하지 않는다.
5. **코드를 고치면** `sbmig/` 모듈과 공개 정의에 한국어 docstring 을 먼저 두고(영어 원문은 남긴다), 해당 폴더 테스트와
   `tests/docs` 를 돌리고, `docs/PLAN.md` 에 한 줄을 남긴다. 자세한 절차는 [08-dev-conventions-and-tests.md](08-dev-conventions-and-tests.md).
6. **테스트·데모 실행의 산출물은 `out/` 아래에만** 쓴다. 저장소 안의 KB 와 fixtures 를 실행으로 더럽히지 않는다.
7. **빌드가 끝나지 않은 수정을 "끝났다" 고 하지 않는다.** sbmig 의 모든 시도는 재빌드가 채점하고, 사람도 같은 기준을 쓴다.

## 이 묶음을 손보는 법

파일을 고치거나 더하면 `.venv/bin/python -m pytest tests/docs/test_agent_doc.py -p no:cacheprovider` 를 돌린다. 백틱 안의 저장소 경로가
실제로 있는지, `절.키` 모양의 설정 키가 진짜 키인지, `sbmig <명령>` 이 등록된 명령인지, 상대 링크가 열리는지, 파일 크기가 한도
안인지, 이 README 가 모든 파일을 적고 있는지 검사한다. 실행 시점 경로는 `out/<run id>/…`, `kb-v2/cases/<case_id>/…` 처럼
자리표시자로 쓴다. 날짜와 버전 꼬리표(v2.1z-… 등)는 10 번 파일에만 쓴다. 나머지는 "지금의 코드" 를 설명한다.
