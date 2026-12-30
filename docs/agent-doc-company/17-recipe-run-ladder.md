# 17. 자동 변환(OpenRewrite) 실행 방식: 올린 그대로는 JDK 21에서 빌드되지 않는 프로젝트

자동 변환은 `rewrite-maven-plugin:run`을 한 번 실행하는 단계다(`sbmig/rewrite/runner.py`의 `RewriteRunner.run`).
이 goal은 레시피 전에 Maven 생명주기를 `process-test-classes`까지 따로 실행한다(fork). 그래서 올린 그대로는 JDK 21에서
컴파일되지 않는 프로젝트(없어진 JDK API, 오래된 Lombok, `<source>1.5</source>`)나, 프로젝트의 다른 플러그인 실행이 실패하는
프로젝트는 레시피까지 가지 못한다. 예전에는 그다음 `runNoFork` 한 번이 마지막이었는데, 이 방식은 모든 의존성이 풀려야 해서
같은 reactor의 다른 모듈(한 번도 빌드되지 않은 형제 모듈)을 저장소에서 찾다가 실패했다. 다중 모듈 프로젝트는 변환 전체를
잃고 `rewrite-failed`로 끝났다([00](00-what-sbmig-is.md)의 「자동 변환이 실패한 실행」).

지금은 실패한 곳에 따라 다음 방식을 고르는 사다리를 탄다(`sbmig/rewrite/ladder.py`, `RewriteRunner._ladder`). 이 사다리는
레시피 실행에만 있다. **여기서 붙이는 속성은 레시피 실행에만 붙고, 실행의 실제 빌드(`mvn clean package` 등)에는 절대 붙지
않는다.** MSA, `-pl <모듈> -am` 실행, 사내 프레임워크의 축소 실행, 업그레이드의 레시피 실행도 모두 같은 메서드를 거친다.

## 다섯 가지 방식과 쓰는 때

| 순서 | `rung` | 방식 | 언제 쓰나 |
|---|---|---|---|
| 1 | `forked` | 평소 실행(`run`, fork). 힙 부족, 내려받기 실패, `-U` 재시도는 예전 그대로 | 항상 처음 |
| 2 | `tolerant` | `run`을 `-Dmaven.compiler.failOnError=false`로 다시 실행 | fork한 생명주기가 컴파일러에서 실패했을 때(컴파일 오류, 지원하지 않는 source / target, 테스트 컴파일 오류). 한 번만 |
| 3 | `skipped` | 실패한 플러그인의 건너뛰기 속성을 붙여 `run`을 다시 실행. 2의 속성은 그대로 둔다 | 다른 플러그인 실행이 실패했을 때(`Failed to execute goal <g>:<a>:<v>:<goal> (<id>) on project <p>`)이고 그 플러그인이 표에 있을 때. 한 번에 플러그인 하나, 서로 다른 플러그인을 `openrewrite.skip_retries`개까지 |
| 4 | `nofork` | `runNoFork`를 예전 그대로 한 번 실행. 임시 저장소도 대역 jar도 없다. 로컬 저장소나 원격 저장소에 형제 모듈의 진짜 jar가 있으면 그것을 쓴다 | 앞 단계가 모두 실패했을 때 |
| 5 | `nofork-stubs` | `runNoFork`를 다시 실행. 로컬 저장소에 **없는** reactor 모듈만 jar(앞 단계가 남긴 `target/classes`, 없으면 빈 jar)와 그 모듈의 pom을 실행 폴더의 임시 저장소 `<실행 폴더>/rewrite-repo/`에 두고 `-Dmaven.repo.local=<임시 저장소>` `-Dmaven.repo.local.tail=<원래 로컬 저장소>`를 붙인다 | 4가 reactor 모듈을 찾지 못해 의존성 해결에서 실패했을 때. 로컬 저장소에 있는 모듈은 넣지 않는다(진짜 jar를 빈 jar가 가리지 않게) |

- 2를 쓰면 컴파일되는 모듈은 형제 모듈에 클래스를 주고, 컴파일되지 않는 모듈도 소스에서 파싱된다. 같은 플러그인이 속성을 붙이고도
  또 실패하거나 컴파일러가 2의 속성으로도 또 실패하면 fork 방식은 끝나고 4로 간다. 4가 성공하면 5는 하지 않는다.
- 생명주기 밖의 실패(부모 pom을 받지 못함, 의존성 해결, 레시피 오류)는 다른 방식으로 풀리지 않으므로 1의 결과를 그대로 쓴다.
- 5의 임시 저장소는 Maven 3.9 이상(`maven.repo.local.tail`)에서만 만든다. 더 오래된 Maven이거나 원래 로컬 저장소가 실제 폴더가
  아니면 4에서 끝난다. 공유 로컬 저장소에는 아무것도 쓰지 않는다. 임시 저장소는 그 실행이 끝나면 지운다. 도중에 죽은 실행은
  폴더를 남길 수 있고, 같은 실행 폴더에서 변환이 다시 시작될 때 지운다.
- 5의 로그 줄은 넣은 모듈 수와 그 가운데 클래스가 없는(빈 jar) 모듈 수를 적는다. 빈 jar가 있으면 그 모듈의 타입이 필요한
  레시피가 몇 곳을 건너뛸 수 있다.
- `openrewrite.ladder: false`면 예전처럼 동작한다: fork한 실행이 compile에서 실패했을 때만 임시 저장소 없이 `runNoFork`를 한 번 한다.
- 모듈 클래스가 빠진 채 파싱되면 타입 정보가 약해서, 프로젝트 **자체** 클래스의 타입이 필요한 레시피는 몇 곳을 건너뛸 수 있다.
  그래도 변환이 하나도 없는 것보다 훨씬 낫다. 이것 때문에 따로 만든 장치는 없다.

2나 3에서 성공한 변환은 온전한 변환이다. 플래그도 인수인계 줄도 붙지 않고, 운영자는 저널과 로그에서 확인한다.

## 설정과 건너뛰기 표

| 키 | 기본값 | 뜻 |
|---|---|---|
| `openrewrite.ladder` | `true` | 사다리를 켠다. `false`면 위의 예전 동작 |
| `openrewrite.skip_retries` | `3` | 3단계에서 연달아 건너뛸 서로 다른 플러그인 수. `0`이면 건너뛰지 않는다 |
| `openrewrite.skip_properties` | `[]` | 회사 플러그인 줄 `{plugin: "<g>:<a>" 또는 "<a>", property: "<이름>" 또는 "<이름>=<값>"}`. 여기 적은 플러그인은 기본 표의 그 플러그인 줄을 모두 대신한다 |

기본 표는 `knowledge/rewrite/skip_properties.yml`이다(antrun `maven.antrun.skip`, enforcer `enforcer.skip`, checkstyle, pmd,
spotbugs, findbugs, jacoco, git-commit-id 두 가지, exec, frontend 두 속성, license 두 가지, animal-sniffer). 실패하던 실행이
그 속성으로 BUILD SUCCESS가 되는 것을 실제 Maven으로 확인한 줄만 있다(`verified`에 확인한 플러그인 버전). 한 플러그인에 줄이
여럿이면 모두 붙는다. 표에 없는 플러그인이 실패하면 3단계를 건너뛰고 4로 간다(로그 `… failed and has no skip property in the table`).
회사 빌드에만 있는 플러그인이 레시피 실행을 막으면 회사 yml의 `openrewrite.skip_properties`에 줄을 더한다.

## 남는 기록

저널 `rewrite` 이벤트(`journal.jsonl`):

| 필드 | 뜻 |
|---|---|
| `rung` | 이 결과를 낸 방식: `forked`, `tolerant`, `skipped`, `nofork`, `nofork-stubs`(예전 기록에는 없거나 빈 값) |
| `tolerated` | 그 실행에 붙인 Maven 속성(`maven.compiler.failOnError=false`, `maven.antrun.skip=true`, 4단계의 `maven.repo.local…`) |
| `tried` | 앞서 실패한 방식과 짧은 이유(`<rung>: <이유>`)를 순서대로 |

변환이 끝내 실패하면 저널 `rewrite_failed {step, sets, reason, rungs}`이 붙는다. `reason`은 마지막 방식의 실패 이유다.
방식을 둘 이상 실행했으면 인수인계 맨 앞 줄의 원인 뒤에 `; tried: the forked run, compile errors tolerated, …`가 붙고,
한국어 안내서에는 「다음 방법으로 실행해 보았습니다: 일반 실행, 컴파일 오류를 넘기고 실행, 실패한 플러그인을 건너뛰고 실행,
컴파일 없이 실행.」처럼 나온다(`sbmig/report/i18n.py`의 `REWRITE_RUNG_KO`). 방식을 하나만 실행했으면 줄은 예전과 같다.

## 로그에서 보는 줄(`sbmig.log`)

```
rewrite: forked run failed in compile → retrying with compile errors tolerated
rewrite: tolerant run failed in <플러그인 goal> → retrying with maven-antrun-plugin skipped (maven.antrun.skip=true)
rewrite: <플러그인 goal> still fails with its skip property → no more skipping
rewrite: <플러그인 goal> failed and has no skip property in the table
rewrite: <플러그인 goal> failed; 3 plugin(s) already skipped (openrewrite.skip_retries) → no more skipping
rewrite: skipped run failed → retrying with runNoFork (2 reactor module(s) in a private repository)
rewrite: <Maven 버전> has no maven.repo.local.tail (Maven 3.9 or newer) → runNoFork without the reactor modules in a private repository
transform.rewrite: the automatic conversion ran with compile errors tolerated (-Dmaven.compiler.failOnError=false)
transform.rewrite: the automatic conversion failed (jdk21, jakarta): <이유>; tried: the forked run, …
```

마지막 두 줄은 오케스트레이터가 쓴다(단계 id가 앞에 붙는다). 앞의 줄들은 재시도 한 번에 한 줄이다.

## 진단

| 증상 | 볼 곳 |
|---|---|
| 변환은 됐는데 일부 레시피가 몇 곳을 건너뜀 | 저널 `rewrite`의 `rung`이 `tolerant` / `skipped` / `nofork-stubs`인지. 모듈 클래스가 빠져 타입 정보가 약했던 것 |
| `rewrite-failed`인데 `tried`가 비어 있음 | 생명주기 밖의 실패(부모 pom, 의존성, 레시피). `reason`을 본다 |
| 같은 회사 플러그인 때문에 매번 실패 | `openrewrite.skip_properties`에 그 플러그인의 건너뛰기 속성을 더한다 |
| 4단계가 임시 저장소 없이 실행됨 | 로그의 Maven 버전 줄 또는 `the local repository Maven uses is not an existing folder` |

## 레시피 뒤의 마무리: 지원 종료 라이브러리를 끝까지 교체하기

Hystrix, Sleuth, Springfox는 레시피가 대부분을 바꾸지만 몇 가지를 남길 수 있다(예: Sleuth의 `<dependencyManagement>` 항목,
`spring.zipkin.*` 키, Resilience4j fallback 메서드의 `Throwable` 파라미터, reactor 모듈의 springdoc 의존성). 옛 jar도
컴파일되므로 빌드는 성공하지만 실행 중에는 동작하지 않는다. 그래서 검증이 끝나 모든 최종 빌드가 통과한 뒤, 버전 정리 전에
마무리 단계가 한 번 돈다(`Orchestrator._library_completion`, `sbmig/loop/orchestrator.py`).

- 흔적은 `sbmig/analyze/leftovers.py`의 `scan_leftovers`로 찾는다(git이 관리하는 파일만 본다). 흔적 하나는
  `LibraryLeftover {library, kind, file, what}`이다. `kind`는 `dependency`, `management`, `import`, `property`, `usage`다.
  의존성은 권고 자신의 아티팩트 패턴으로, import 접두어, 설정 키 접두어, `usage` 규칙(`what`이 규칙 id: `hystrix.fallback-throwable`,
  `hystrix.aspect-starter`, `sleuth.tracing-bridge`, `springfox.springdoc-dependency`, `springfox.openapi-annotations-dependency`)은
  `knowledge/libraries/completion.yml`로 찾는다. 검사가 끝나지 않으면(git 없음, 파일 수 상한, 오류) 남은 것은 "모름"이다.
- `property`(설정 키, Zipkin endpoint 값)는 보고만 한다. 마무리 단계는 설정 파일을 절대 고치지 않고, 설정 키는 케이스도
  만들지 않고 `finished` / `replaced`도 막지 않는다. `management.`로 시작하는 키는 값을 확인할 키, 나머지는 더 이상 읽지 않는
  옛 키로 보고서에 나온다. `what`에는 키 이름만 있고 값은 없다.
- 흔적이 있는 라이브러리마다 케이스 하나를 만들고 세 단계로 고친다. 먼저 LLM 없이, 어느 pom도 더 선언하지 않고 어느
  빌드에도 더 들어오지 않는 그 라이브러리의 `<dependencyManagement>` 항목을 sbmig가 직접 지운다(커밋
  `fix(sbmig:stale-management): <라이브러리>`, 빌드 라벨 `eol0`. `import` 범위 항목, 프로필 안의 관리 항목, 속성은 건드리지
  않는다). 다른 의존성을 통해 아직 들어오는 아티팩트의 항목은 그 버전을 고정하고 있으므로 지우지 않는다. 그런 항목은
  LLM에도 묻지 않고, 어떤 시도가 그 항목을 지우면 그 시도를 되돌린다(`held-entry-removed`). 기록의 `why`에
  `held-management: <g:a> via <의존성>`으로 남는다. 의존성 트리를 읽지 못했거나 빌드가 다루는 모듈이 트리에 빠져 있으면
  아무것도 지우지 않고, 어떤 시도도 그런 항목을 지우지 못한다(`why`에 `unchecked-management: <g:a>`). 이 경우 항목은
  보고서에 남고 담당 팀이 직접 지운다. 그다음 KB의 저장된 스크립트, 마지막으로
  LLM이다. LLM에 묻기 전마다 실행의 LLM 허용량을 확인한다. 단계마다 최종 빌드와 검출을 다시 한다. 빌드가 통과하고 흔적이
  줄었을 때만 남기고, 아니면 마지막으로 통과한 상태로 되돌린다.
- 시도가 바꿀 수 있는 파일은 `pom.xml`과 `.java`, `.kt`, `.groovy`뿐이고, LLM에 보내는 파일도 git이 관리하는 그 종류뿐이다.
- 설정은 `completion` 절이다: `completion.enabled`(false면 찾기만 하고 기록은 `skipped`), `completion.max_llm_tries`(기본 2,
  0이면 `skipped`), `completion.libraries`(기본 hystrix, sleuth, springfox).
- 결과는 `report.json`의 `library_completions`와 저널 이벤트 `library_completion`에 남는다. 교체할 흔적이 없던 라이브러리는
  기록이 없다. 사내 프레임워크 실행(JDK 21, Jakarta만 적용과 프레임워크 업그레이드), dry run, `--stop-after`, 성공하지 않은
  실행에서는 돌지 않는다.

`state` 읽는 법:

| `state` | 뜻 | 보고서 |
|---|---|---|
| `finished` | 교체할 흔적이 모두 없어졌고 빌드가 통과했다. `by`는 바꾼 방법(`sbmig:stale-management`, `script:<case>:v<N>`, `llm`), `tries`는 LLM 요청 수(관리 항목만 지우고 끝났으면 0) | 한국어: 「교체했습니다」만. 영어: 마무리 절에 `by`, `tries` |
| `partly` | 일부 흔적만 없어졌다. `after`가 남은 것 | 양쪽 모두 남은 것을 파일별로 |
| `not-finished` | 시도가 도움이 되지 않아 시도 전 상태로 되돌렸다. `why`: `build-failed`, `no-improvement`, `apply-failed`, `nothing-to-change: …`, `stopped`, `time-budget`, `artifact-unavailable: <g:a>`(저장소에 대체 아티팩트가 없어 묻지 않았다) | 한국어: 빌드 뒤에 바꾸려 했지만 빌드가 통과한 상태로 두었다는 문장, 사유, 남은 것 |
| `skipped` | 고치지 않았다. `why`: `disabled`, `no-llm`, `llm-budget`, `max-llm-tries`, `stopped`, `time-budget`, `scan-incomplete` | 남은 것과 사유(양쪽 모두) |
| `unconfirmed` | 실패한 시도를 되돌리지 못했다. 플래그 `library-completion-unconfirmed`, 실행은 성공이 아니다(exit 2) | 한국어: 「확인해 주세요」 첫 항목 「빌드로 확인되지 않은 결과」와 되돌리지 못한 파일, 커밋. 영어: 표, 마무리 절, 플래그 설명 |

`unconfirmed` 하나만 빼면 이 단계는 실행 결과를 바꾸지 않는다(버전 정리의 `unconfirmed`와 같은 규칙). 마무리 빌드의 실패는
오류 목록, 미해결 수, KB의 빌드 오류 케이스에 들어가지 않는다.

### 레시피가 쓰는 버전과 빠진 묶음

레시피가 pom에 쓰는 버전은 실행 전에 sbmig가 정한다. Spring Boot starter는 목표 Boot 버전이고, springdoc과 Resilience4j
starter는 저장소의 최신 안정 릴리스다(RC, 마일스톤, 스냅샷은 쓰지 않는다). 상위 pom이나 BOM이 관리하는 아티팩트에는 버전을
쓰지 않는다. 정한 값은 계획 메모 `transform: recipe versions: …`와 저널 `rewrite` 이벤트의 `versions`에 남는다.

저장소에서 버전을 찾지 못하면 그 라이브러리의 레시피 묶음을 통째로 뺀다. 계획 메모가 이유를 구분한다.

| 계획 메모 | 뜻 | 할 일 |
|---|---|---|
| `recipe set <묶음> left out: <g:a> not found in the repository` | 저장소가 답했고 그 아티팩트가 없다 | 저장소에 아티팩트를 올리고 다시 실행한다 |
| `… not found (the repository did not answer)` | 연결 실패, 시간 초과, 5xx | 저장소 연결을 확인하고 다시 실행한다 |

묶음이 빠진 라이브러리는 그대로 남고 권고는 `still-present`다. 마무리 단계도 LLM에 묻지 않는다(`not-finished`,
`artifact-unavailable: <g:a>`). 우리 레시피는 옛 라이브러리의 `<dependencyManagement>` 항목을 바꾸거나 지우지 않는다.
서비스별로 레시피를 돌릴 때 다른 서비스의 pom이 그 항목에 기대고 있을 수 있어서다. 쓰지 않게 된 항목은 위의 첫 단계가 지운다.

### 로그와 저널에서 보는 줄

- `라이브러리 마무리: <라이브러리>의 쓰지 않는 관리 항목 N개를 LLM 없이 지움 (…)`: 첫 단계가 지웠다.
- `라이브러리 마무리: 다시 빌드 eol<n> (<단계>): BUILD SUCCESS` 또는 `N error(s)`: 시도 뒤의 확인 빌드다. 실패해도 실행 결과는 그대로다.
- `라이브러리 마무리: <라이브러리> <state> (<why>), 흔적 A → B, LLM N회`: 라이브러리 하나의 결과다.
- `라이브러리 마무리: 흔적 검사를 끝까지 하지 못함 (…)`: 파일 수나 크기 상한(`completion.max_files`, `max_file_kb`)에 걸렸다.
- 저널: `library_completion_start`, `library_completion_try`, `library_completion_build`, `library_completion`,
  `library_completion_unconfirmed`. 관리 항목 단계는 `library_completion_tree`(`ok: false`면 의존성 트리를 읽지 못해
  아무것도 지우지 않았다. `why`에 이유)와 `library_completion_stale`(`removed` 지운 항목, `held` 아직 들어와서 둔 항목과 경로).

### 되돌리기와 LLM에 보내는 내용(수정 루프 전체에 적용)

- 시도를 되돌릴 때 프로젝트의 ignore 규칙이 숨기는 파일(예: `application-local.yml`)이 지워지지 않는다. 실행 폴더의
  `ignored-shield/`에 받아 두었다가 되돌릴 때 다시 놓는다(파일 하나 8 MiB, 전체 256 MiB, 2,000개까지). 저널
  `ignored_shield`, `ignored_restored`, `ignored_not_restored`.
- LLM에 보내는 메시지에서 URL 안의 비밀번호와 비밀로 보이는 설정 키의 값은 `__SBMIG_MASKED_SECRET__`로 바뀐다. 이 토큰을
  프로젝트 파일에 더 써 넣는 수정은 거절한다. `${…}` 같은 플레이스홀더는 그대로 보낸다.

보고서 쪽(`sbmig/report/eol.py`, 마무리 단계에서 `handover.build_handover`가 호출한다):

- 흔적 검사와 소스, pom 읽기가 모두 끝났을 때만 권고를 최종 프로젝트에 맞춘다. 권고의 `left`에 남은 흔적(설정 키 포함)을 적고,
  할 일 문장은 해당하는 부분(`PARTS`)만 남긴다(예: `GroupedOpenApi` 빈이 없으면 그 빈을 확인하라는 문장은 빠진다). Sleuth의
  교체한 라이브러리는 최종 pom에 있는 것(`spring-boot-starter-zipkin`이면 그것과, 그것이 가져오는 추적 모듈)으로 쓴다. 고른
  결과는 권고의 `notes`에 `followup parts: …`로 남는다. `knowledge/libraries/advisories.yml`의 세 할 일 문장은 부분을 이어 붙인
  문장과 같아야 한다.
- 검사가 끝나지 않았으면 할 일 문장을 모두 보여 주고 남은 것에 대해서는 아무것도 말하지 않는다(`notes`: `followup parts: not
  fitted (leftover scan incomplete: <why>)`).
- 표, 「확인해 주세요」 항목, 마무리 절은 같은 상태(`advisory_state`)를 읽는다. 기록과 최종 검사가 다르면 최종 검사를 따르고
  기록을 옆에 적는다. 이미 pom에 들어간 대체 라이브러리를 할 일로 가리키지 않는다.
- 이 기능 전에 만든 `report.json`도 인수인계의 추가, 삭제 줄이 라이브러리 일부를 바꿨다고 보여 주면 「일부를 교체했지만 아직 남은
  부분이 있습니다」로 읽힌다(예전의 「자동으로 바꾸지 않았습니다」는 그런 실행에서 틀린 문장이었다).
- 자동 변환이 pom에 직접 적은 버전(springdoc 스타터, `io.swagger.core.v3:swagger-annotations-jakarta`)은 「이제부터 할 일」의
  한 줄(`confirm the versions the conversion wrote …`)로만 확인을 부탁한다. 재구성의 「confirm … in …」 줄이 이미 부탁한
  아티팩트는 그 줄에서 뺀다. 버전의 출처는 문장에 쓰지 않는다.
- `spring.sleuth.enabled`가 as-is에 있었으면 옮겨 간 `management.tracing.export.enabled`를 값을 확인할 설정으로 보여 준다.
  이 키는 trace 내보내기와 전파만 끄고 추적 자체는 남긴다(Spring Boot 4.1에 추적 전체를 끄는 키는 없다).
- 자동 변환이 옮기지 않는 `spring.zipkin.encoding`(새 키는 `JSON`, `PROTO3`만 받음)과 `spring.sleuth.propagation.type`(새 키는
  `W3C`, `B3`, `B3_MULTI`)은 옛 키 목록과 따로, 키마다 담당 팀이 할 일을 붙여 보여 준다.
- 업스트림 Sleuth 레시피가 지우는 `spring.sleuth.sampler.rate`, `spring.sleuth.supports-join`, `spring.sleuth.trace-id128`은
  권고의 `asis_keys`(분석 때 읽은 as-is 설정 키 이름)에 있고 최종 프로젝트에 없을 때, 무엇이 대신하는지와 함께 보여 준다
  (`sbmig/report/eol.py`의 `DELETED_KEYS`).
