# 32. javax용 라이브러리의 Jakarta 빌드 찾기와 회사 라이브러리 표

프로젝트가 선언한 라이브러리(jar)가 아직 `javax.*` 타입으로 컴파일되어 있을 때 sbmig 가 그 라이브러리의 Jakarta 빌드를
저장소에서 찾는 방법과, 찾지 못할 때 회사 표(`<kb>/libraries.yml`)에 한 줄을 적어 알려 주는 방법을 설명한다. 계약은
`docs/INTERFACES.md` 의 "v2.1z-e", "v2.1z-fd" 절이다. 설정 키는 [07](07-config-and-knowledge.md) 의 `libraries` 행에 있다.

## 1. 어떤 증상인가

- 빌드 오류에 `jakarta.servlet.http.HttpServletRequest cannot be converted to javax.servlet.http.HttpServletRequest` 같은
  줄이 남고, 수정 루프가 LLM 을 몇 번 부르지 않고 끝난다.
- 저널(`journal.jsonl`)에 `blocked`(`reason: external_javax_api`, `artifact`, `owner_class`, `required_type`,
  `attempts`)와 `only_blocked` 가 남는다.

뜻은 이렇다. 프로젝트 코드는 Jakarta 로 바뀌었는데, 그 코드가 부르는 jar 안의 클래스는 `javax` 타입을 받는다. jar 안의
코드는 프로젝트 소스가 아니라서 sbmig 도 LLM 도 고칠 수 없다. 그래서 이 종류의 오류는 LLM 에
`loop.blocked_policy.external_javax_api` 번(기본 2)만 맡기고 차단한다. 남은 오류가 차단된 것뿐이면 수정 루프를 끝낸다.
jar 파일 자체를 Jakarta 로 변환해 넣는 일은 하지 않는다. 풀리는 길은 그 라이브러리의 Jakarta 빌드로 선언을 바꾸는 것 하나다.

## 2. sbmig 가 Jakarta 빌드를 찾는 순서

차단하기 전에 LLM 없이 저장소를 직접 찾아본다(`libraries.discover_jakarta_builds`). 순서는 아래와 같다.

| 순서 | 어디를 보는가 |
|---|---|
| 1 | 라이브러리 표의 항목(`jakarta_key`, `classifier`). 회사 표와 기본 표를 합쳐 본다(3 절) |
| 2 | 같은 좌표의 더 높은 릴리스 |
| 3 | Nexus 3 검색(`libraries.nexus_search`). 정확한 이름, 이름 앞부분, groupId 마지막 마디 순서로 찾는다 |
| 4 | 이름 규칙으로 만든 형제 좌표(`-jakarta` 를 붙인 이름, 끝 숫자를 올린 이름. `libraries.max_jakarta_probes`) |

3 번에서 같은 artifactId 가 여러 groupId 에 올라가 있으면 후보가 많다. 검색에 걸린 (groupId, artifactId) 쌍은 추리지 않고
전부 확인한다. 순서는 artifactId 가 찾는 것과 같은 쌍이 먼저이고, 그 안에서는 검색 결과에 보인 버전이 높은 쌍이 먼저다.
확인된 빌드가 여럿일 때 무엇을 고를지와 jar 를 열어 볼 후보를 이 순서가 정한다. 폭주를 막는 상한은 쌍 200 개, 검색어마다
20 쪽(Nexus 서버 하나에 모두 합쳐 40 쪽), 라이브러리 하나에 60 초다.

검색어는 정확한 이름(`name=<artifactId>`)을 먼저 묻고, 그다음 `<이름 앞부분>*`, 마지막에 `*` 로 시작하는 것을 묻는다.
새 버전의 Nexus 는 `*` 로 시작하는 검색어를 HTTP 400 으로 거절한다. 거절된 검색어는 저널 `library_lookup` 의 `searched` 에
`search pattern refused with HTTP 400` 으로 남고, 저장소 장애로 세지 않는다. 앞의 두 검색어는 거절되지 않는다.

후보가 Jakarta 빌드인지는 아래 순서로 확인하고, 앞에서 정해지면 뒤는 보지 않는다.

1. 버전이나 classifier, artifactId 에 `jakarta` 표시가 있다.
2. 후보의 pom 이 `jakarta.*` 를 선언한다. `javax.*` 를 선언하면 Jakarta 빌드가 아니다.
3. pom 으로 알 수 없으면 jar 를 내려받아 클래스가 참조하는 패키지를 본다. 라이브러리 하나에 `libraries.max_jar_scans`
   개(기본 20)까지, `libraries.max_jar_scan_mb` 보다 작은 jar 만 연다.

확인된 빌드가 있으면 사전 시도 `sbmig-jakarta` 가 선언한 pom 의 groupId, artifactId, 버전을 그 빌드로 바꾸고
`fix(sbmig-jakarta): <케이스>` 로 커밋한다. 확인하지 못한 후보는 적용하지 않고 프롬프트와 보고서에 후보로만 적는다.
바꿀 빌드는 프로젝트가 쓰는 클래스가 그 jar 안에 있는 것만 고른다. 이름만 비슷한 다른 라이브러리가 pom 에 들어가는 것을
막기 위해서다. 쓰는 클래스를 알 수 없으면 artifactId 가 같은 빌드만 적용하고, 다시 빌드해서 옛 jar 의 클래스를 찾지
못한다는 오류가 새로 나오면 되돌리고 다음 빌드를 쓴다(라이브러리 하나에 5 번까지). 고르지 않은 빌드와 이유는 저널
`jakarta_try` 의 `skipped` 에 남는다. 그래서 Jakarta 빌드가 패키지 이름까지 바꾼 라이브러리는 검색만으로는 바뀌지
않는다. 3 절의 표에 적어야 한다. 표에 적은 빌드는 jar 를 확인하지 않고 그대로 적용한다.

버전은 프로젝트가 적어 둔 자리에 쓴다. 의존성의 `<version>`, 그 버전을 담은 프로퍼티, 프로젝트 자신의
`<dependencyManagement>` 항목 가운데 해당하는 곳을 고치고, 항목을 지우지 않는다. 다른 라이브러리와 함께 쓰는 프로퍼티는
그 라이브러리들도 저장소에 그 버전이 있을 때만 올리고, 아니면 이 의존성에만 `<version>` 을 적는다. 프로젝트 밖(저장소의
부모 pom, 가져온 BOM)이 javax 버전을 관리하면 이 의존성에 `<version>` 을 직접 적는다. 어느 pom 도 선언하지 않고 다른
라이브러리가 끌고 오는 라이브러리는 컴파일이 실패한 모듈의 pom 에 직접 선언한다. Jakarta 빌드의 좌표가 다르면 끌고 오던
의존성에 옛 좌표의 제외(`<exclusions>`)도 적는다. Maven `<profile>` 안에만 있는 선언은 보지 못한다. 적용했다가 빌드가
나빠져 되돌린 교체는 보고서에 버전을 바꿨다는 줄을 남기지 않는다. 사내
프레임워크 아티팩트와 설정에 적은 사내 아티팩트(부모, 필수, 선택)는 이 방법으로 바꾸지 않는다.

## 3. 회사 표에 적기

검색으로 찾지 못하거나 공식 좌표를 못박고 싶으면 회사 표에 적는다. 표의 항목은 1 번 순서라 검색보다 먼저 적용된다.

- 파일은 KB 폴더의 `libraries.yml` 이다(`libraries.company_file`. 절대 경로도 된다). 다시 배포하지 않아도 다음 실행부터
  읽는다.
- 형식은 기본 표(`knowledge/libraries/jakarta_libraries.yml`)와 같다. 견본은
  `knowledge/libraries/libraries.company.example.yml` 이다. 같은 항목을 기본 표에 적어 이미지와 함께 배포해도 된다.

Jakarta 빌드가 다른 좌표에 있을 때는 `jakarta_key` 를 적는다.

```yaml
version: 1
libraries:
  - key: com.example.sys:ex-sso-client          # 프로젝트 pom 에 지금 적힌 좌표
    jakarta_key: com.example.sso:ex-sso-client  # Jakarta 빌드가 있는 좌표
    jakarta_since: "2.0.0"                      # Jakarta 로 컴파일한 첫 버전
    version: "2.0.0"
```

같은 라이브러리를 시스템마다 자기 groupId 로 저장소에 올려 groupId 가 여러 개면 `key` 의 groupId 자리에 `*` 를 적는다.
어떤 groupId 로 선언했든 이 한 줄이 맞는다.

```yaml
  - key: "*:ex-sso-client"
    jakarta_key: com.example.sso:ex-sso-client
    jakarta_since: "2.0.0"
    version: "2.0.0"
```

| 규칙 | 내용 |
|---|---|
| 따옴표 | `"*:이름"` 처럼 따옴표가 꼭 있어야 한다. 없으면 YAML 문법 오류가 되어 파일 전체를 읽지 못한다 |
| `*` 의 자리 | `key` 의 groupId 전체 자리에만 쓴다. artifactId, `old_keys`, `jakarta_key` 나 이름의 일부에 쓴 항목은 경고를 남기고 건너뛴다. 다른 항목은 그대로 쓴다 |
| 먼저 쓰는 항목 | groupId 까지 정확히 적은 항목(회사 표든 기본 표든)이 있으면 그 좌표에는 그 항목을 쓴다. `*` 항목은 나머지 groupId 에 쓴다 |
| 이미 바뀐 선언 | 선언이 이미 `jakarta_key` 좌표이고 버전이 `jakarta_since` 이상이면 그대로 둔다 |

## 4. 무엇을 찾았는지 보는 법

| 볼 것 | 내용 |
|---|---|
| 저널 `library_lookup` | 라이브러리마다 한 줄. `key`, `current`, `versions_found`(같은 좌표에서 찾은 버전 수), `jakarta_builds`(확인된 빌드), `unverified`(확인하지 못한 후보), `searched`(찾아본 방법), `search_found`(검색에 걸린 좌표 전부), `error` |
| 저널 `jakarta_try` | 사전 시도가 선언을 바꿔 본 기록 |
| 저널 `blocked` | 끝내 차단한 오류. `artifact` 가 그 라이브러리, `required_type` 이 jar 가 요구한 타입 |
| 로그 `jakarta 빌드 탐색 <좌표>: …` | 확인된 빌드를 찾았을 때 남는 줄 |

`unverified` 는 Jakarta 빌드가 아니라는 뜻이 아니다. pom 으로 알 수 없었고 jar 를 열어 보는 한도나 시간 한도 안에 들지 못한
후보도 여기에 남는다.

## 5. 알아 둘 한도

- 검색은 검색어마다 20 쪽, 확인은 200 쌍, 60 초까지다. 그 안에 들지 못한 좌표는 찾지 못하고, 저널의 `searched` 에 몇 개
  가운데 몇 개를 확인했는지 남는다. 이때는 회사 표에 적는다.
- 이름이 전혀 다른 Jakarta 빌드는 검색으로 찾을 수 없다. 회사 표의 `jakarta_key` 로만 알려 줄 수 있다.
- 저장소 주소가 Nexus 3 형식(`…/repository/<이름>/`)이 아니면 3 번 검색은 건너뛴다.
- 검색으로 찾으면 다른 시스템이 자기 groupId 로 올린 Jakarta 사본으로 바뀔 수도 있다. 공식 좌표가 정해져 있으면 회사
  표에 적어 그 좌표로 고정한다.
- 저장소에 Jakarta 빌드가 없으면 sbmig 가 할 수 있는 일이 없다. 그 라이브러리를 만든 팀이 Jakarta 빌드를 올려야 한다.
