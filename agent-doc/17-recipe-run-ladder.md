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
