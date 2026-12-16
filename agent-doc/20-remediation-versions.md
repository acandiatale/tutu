# 20. 취약점 조치가 고르는 버전과 라이브러리 단위 보고서

> 다루는 것: 조치가 "저장소에 있는 버전"을 정하는 법(저장소 전체 목록과 직접 확인), 한 라이브러리에 취약점이 여럿일 때의 목표 버전, IVAS가 패치 버전을 알려 주지 않을 때(`remediation.policy.no_hint_target`), 라이브러리마다 한 행인 보고서와 담당자용 문장, 올리면 다른 아티팩트를 찾을 수 없는 버전, 맨 위에 pom이 없는 트리.
> 언제 읽나: "저장소에 있는데 없다고 나온다", "버전이 왜 이것인가", "패치 버전이 없는데 왜 올렸나", 보고서의 직접 확인 절을 바꾸기 전에.
> 함께 읽을 파일: [11-remediations.md](11-remediations.md), [12-remediation-report.md](12-remediation-report.md).

---

## 1. 저장소에 있는 버전

조치가 버전 목록을 읽는 곳은 `sbmig/remediations/planner.py`의 `RepositoryVersionSource`다. 아래 조회 객체는
`sbmig/build/repo_versions.py`의 `RepositoryLookup`이다.

- **저장소 전체**: `RepositoryLookup.listing`이 저장소 목록(`repository_urls`: `build.repository_url`, settings 미러, 프로젝트 pom 저장소,
  Central) 모두의 `maven-metadata.xml`을 읽고 합친다. 버전마다 그 버전을 목록에 준 저장소를 기록한다.
  이관 쪽이 쓰는 `versions` / `candidates`는 그대로 "처음 응답한 저장소 하나"의 목록이다.
- **직접 확인**: IVAS가 알려 준 버전이 어느 목록에도 없으면 `RepositoryLookup.probe`가 저장소마다 그 버전의 `.pom`을 받아 본다.
  라이브러리마다 높은 버전부터 3개까지(`PROBE_LIMIT`),
  계획 하나에 30개까지(`PROBE_PLAN_LIMIT`), 요청마다 `build.repository_timeout_seconds`. 목록 조회든 직접 확인이든 두 번 연속
  응답이 없는 저장소는 그 실행에서 다시 묻지 않는다.
- **승인된 호스트만**: 후보는 승인된 호스트(`remediation.allowed_repository_hosts` + 서버 settings의 호스트)가 목록에 주거나
  직접 확인에서 pom을 준 버전뿐이다. 승인되지 않은 호스트만 가진 버전은 목표도 문장도 정하지
  않고, 그런 저장소는 직접 확인하지도, 읽지 못한 저장소로 적지도 않는다. 로컬 저장소에만 있는 버전도 근거가 아니다.
  고른 순서에서 근거가 없는 버전은 건너뛰고 다음 버전을 본다.
- **"저장소에 없다"**: 모든 저장소가 답했고 직접 확인에서도 없을 때만 쓴다("the hinted X is not in the repository"). 목록에 릴리스가
  있으면 그 가운데 가장 새 것을 붙인다("… (the newest release there is 6.2.19)", 사전 릴리스와 날짜형 번호는 빼고, `facts`의 `newest`).
  직접 확인 블록의 이유도 그 값을 쓴다: 「저장소에 7.0.3 이상 버전이 없습니다(저장소에 있는 가장 새 버전: 6.2.19).」(목록의 끝이
  다르면 「저장소 목록에는 …까지 있습니다.」를 덧붙인다). `newest`가 없으면 「… 저장소에는 …까지 있습니다.」 그대로다.
  읽지 못한 저장소가 있으면 "could not be confirmed: <주소> could not be read"이다. 주소에는 계정 정보가 없다(`shown_url`).

## 2. 한 라이브러리에 취약점이 여럿일 때

인벤토리는 같은 라이브러리·버전의 취약점을 한 항목으로 묶는다(`InventoryItem.finding_hints`: 취약점 ID별 힌트).

- 목표 버전은 **모든 취약점의 힌트를 만족하는 가장 낮은 저장소 버전**이다. 한 취약점 힌트 안의 여러 버전("2.12.7.1, 2.13.4.2")은
  버전 라인별 대안이다. 같은 메이저를 먼저 보고, 다른 메이저는 `allow_major`이고 힌트가 그 메이저를 말할 때만 본다.
- 모두를 만족하는 버전이 없으면 **가장 많은 취약점을 해결하는 버전 가운데 가장 낮은 것**을 제안한다(지금 메이저, 또는 힌트가
  가리키고 `allow_major`인 높은 메이저). 제안의 주의 부류는 `partial`(「일부 취약점만 해결하는 버전」), 만족하지 못한 취약점 ID는
  `Proposal.uncovered`. 무엇이 남는지는
  재검사가 정한다. 아무 취약점도 해결하지 않는 버전은 제안하지 않는다.
- 힌트가 비었거나 버전이 아닌 취약점이 버전 힌트가 있는 취약점과 섞이면, 그 취약점은 `uncovered`에 들어가고 제안은 `partial`이다.
- 지금 버전과 한정어가 같은 버전만 본다(`-jre`는 `-jre`, `-jakarta`로 넘어가지 않음). 힌트 없는 선택도 같다.

## 3. IVAS가 패치 버전을 알려 주지 않을 때

힌트가 없거나 버전이 아닌 값(범위 등)뿐이면 `remediation.policy.no_hint_target`에 따라 고른다.

| 값 | 고르는 버전 |
|---|---|
| `same_major` (기본) | 지금 메이저 안에서 저장소에 있는 가장 새 릴리스. |
| `latest` | `allow_major`가 true면 메이저와 상관없이 가장 새 릴리스. false면 `same_major`와 같다 |
| `off` | 고르지 않는다. `no_candidate_version`("no patched version known …") |

- 사전 릴리스(`allow_prerelease`가 아닐 때), 날짜형 버전(`20030203.000550`), `deny_versions`는 빼고, 근거 규칙은 1절과 같다.
- 제안의 주의 부류는 `no_hint`(「패치 버전 정보 없이 최신 버전으로 올림」)이고 보고서 조치 완료 아래에 그 문장이 붙는다.
- 재검사에서 새 버전에도 취약점이 남으면 다음 라운드는 그 버전보다 새 릴리스가 있을 때만 올린다. 없으면 잔여
  "… and the repository has nothing newer than X on the N.x line"이다. 같은 버전을 다시 올리는 반복은 없다.
- **다른 라이브러리와 함께 쓰는 property는 바꾸지 않는다**: 버전을 property로 정하고 그 property를 다른 아티팩트도 쓰면(직접이든
  dependencyManagement 항목이든) 잔여 `why=no_hint_shared`(「…property(`${…}`)는 다른 라이브러리(…)의 버전도 정합니다」)다. 같은
  property의 다른 라이브러리에 힌트가 있으면 그쪽 목표가 정하고, 힌트 없는 목표가 그 목표를 올리지 않는다. "그 property를
  쓰는 곳"은 그 property로 값을 정하는 다른 property(`<jcl.version>${spring.version}</jcl.version>`, 몇 단계든, 순환은 한 번)를
  쓰는 곳도 센다(`planner._property_users`). 힌트가 있는 버전의 공유 property 규칙(12의 5절 `shared_property`)도 같다.
- **빌드를 깨뜨리면 수정 루프가 먼저, 못 고치면 되돌린다** (`remediation.no_hint_fix_loop`, 기본 true, 정책 해시 밖). 다른 아티팩트를 남긴 실패(5절)는 이보다 먼저 되돌린다. 수정본 빌드가 실패하고 바꾼 것 가운데 힌트 없이 고른 버전이 있으면, 그 버전을 둔 채 빌드 오류 수정 루프가 수정본 전체를
  고친다. 실행 시간 한도가 있으면 첫 루프는 되돌린 뒤의 빌드와
  다음 루프 몫을 남긴다(`first_loop_seconds`). 1분이 안 되면 첫 루프는 시작하지 않고 바로 되돌린다. 시작하지 않은
  루프는 버린 결과로 남기지 않는다(저널 `not_started`와 사유만). 고쳐서 확인
  빌드가 통과하면 모든 제안을 그대로 두고 라운드를 이어 간다(저널 `no_hint_kept_by_fix`, 보고서 블록의 「빌드: 이 버전을 넣은
  수정본의 빌드가 실패해, 소스 파일을 자동으로 고쳐 빌드를 통과시켰습니다. …」 줄). 그 밖의 끝(못 고침, 고친 내용을 쓸 수 없음, 확인 빌드 실패)이면 그 루프의 결과를 버린 결과로
  옮기고(`rounds/<n>/fixloop-before-take-back/`) 라운드의
  힌트 없는 제안을 모두 되돌린다(`decision: taken_back`, 저널 `no_hint_taken_back`에 `after_fix_loop`) 나머지로 수정본을 다시
  만들어 한 번 더 빌드한다(`rounds/<n>/build-without-newest.log`, 저널 `no_hint_rebuilt`). 통과하면 라운드를 이어 가고, 되돌린
  라이브러리는 잔여 `why=no_hint_broke_build`(올려 본 버전과 첫 오류, 루프의 시도가 소스를 바꾸고 빌드까지 했으면
  `fix_tried`와 「되돌리기 전에 소스를 자동으로 고쳐 보았지만 …」)다.
  되돌린 뒤의 빌드는 재개해도 `build-without-newest.log`에 쓴다. 이 실행에서는 다시 제안하지 않는다. 그래도 실패하면 힌트 없는 버전이
  빠진 수정본으로 수정 루프가 한 번 더 돌 수 있고, 그다음은 `candidate_build_failed`다. 루프를 실행할 수 없거나
  (`fix_loop: false`, 조치 전 빌드 실패) `no_hint_fix_loop: false`면 루프 없이 바로 되돌린다. 버전이 여럿이면 나누지 않고 함께 되돌린다.
- 이 값은 정책 해시에 들어간다(`policy_hash`, `remediation.policy` 전체). 해시가 다른 열린 계획은 다시 계획한다.

## 4. 라이브러리 단위 보고서

`report.md`의 모든 표는 라이브러리(g:a와 쓰는 버전)마다 한 행이다. 취약점은 「N건: ID (점수), …」로 행 안에 적는다.

- **라이브러리 묶음** (`sbmig/remediations/libcount.py`): 조치 전 라이브러리마다 묶음 하나다. 조치 완료(이 실행이 버전을
  바꾸었고 재검사에 그 g:a가 없음) → 사내 라이브러리 담당자 요청 → 버전을 올렸지만 취약점이 남음(바꾸었고 아직 보고됨) →
  직접 확인 필요(바꾸지 않았고 할 일이 있음) → 그 밖의 라이브러리. 버전을 바꾸지 않은 라이브러리는 재검사에 나오지 않아도
  조치 완료가 아니다(직접 확인 블록에 「이번 재검사에서는 … 보고되지 않았습니다」). 묶음의 합이 조치 전 라이브러리 수다. 잔여와
  제안은 g:a로 맞춘다. 보고서와 상태 집계의 모든 수가 이 묶음을 쓴다. 사내 라이브러리의 프로젝트 쪽 할 일은
  사내 절에 쓴다.
- **요약**: 첫 문장에 라이브러리 수와 취약점 수. 표 `결과 / 라이브러리`는 위 묶음과 「합계 (조치 전)」. 제외한 라이브러리는 표
  아래 한 문장. 위험도 표도 라이브러리 수(가장 높은 점수로 센다).
- **「조치 완료」는 한 가지 뜻**: 재검사에서 남은 것이 없는 라이브러리. 버전을 올렸는데 남은 라이브러리는 「버전을 올렸지만 취약점이
  남은 라이브러리」 절(라이브러리마다 필요한 조치·이유·할 일 세 줄,
  없으면 「남은 까닭」 한 줄). 재검사가 없으면 「적용한 변경」.
- **상태 집계** (`state.counts`의 `*_libraries`, 화면과 이관 보고서가 읽는다): `fixed`·`inhouse`·`raised`·`manual`·`other`의 합이
  `baseline_libraries`다.
- **결과 블록, 해야 할 일**: 라이브러리 수로 쓴다.
- **조치 완료**: 같은 라이브러리의 제안은 여러 pom을 고쳤어도 한 행이고 「수정한 곳」에 모두 적는다.
- **직접 확인이 필요한 취약점**: 표 `위험도 / 라이브러리 / 지금 버전 / 필요한 버전 / 취약점` 다음에 라이브러리마다 블록 하나.
  - 「필요한 조치」: 「2.15.0 이상으로 올려야 합니다(지금 2.12.3).」 필요한 버전은 `Residual.facts`의 `need`, 없으면 조치 전 검사의 힌트.
  - 「조치하지 못한 이유」, 「해야 할 일」: `Residual.facts`의 `why`(`repo_short`, `only_major`, `major_not_hinted`,
    `no_hint_nothing_newer`, `no_hint_off`, `hint_not_plain`, `meets_hint`, `dated`, `pin`, `no_evidence`)와 `repo_max`, `line`,
    `unreadable`로 만든다. `facts`가 없는 이전 상태는 설명 문장의 묶음(`GROUPS`) 문장을 쓴다.
- 저장소의 버전 목록과 제외한 버전은 접힌 처리 기록의 「조치하지 못한 항목의 원래 기록」에만 있다.
- 사람이 읽는 절에는 제안 ID(`p-1-1`)와 맨 `.`이 없다(「프로젝트 루트」). 날짜형 지금 버전은 「<버전> 이상의 일반 버전이
  필요합니다」, 이미 가장 새 릴리스로 올렸는데 남은 라이브러리는 「IVAS 담당자에게 … 확인해야 합니다」. 저장소를 읽지 못했거나
  승인된 저장소가 버전을 확인해 주지 않았으면 「운영 담당자에게 … 알려 주세요」.
  「저장소에 없다」고 쓰지 않는 경우: 저장소 목록에 승인된 호스트가 하나도 없음(`why=no_approved_host`, 운영 담당자에게 승인할
  호스트를 알림), 계획의 확인 횟수를 넘어 확인하지 못함(`unchecked`, 다시 실행), 힌트 없이 새 릴리스는 있지만 고를 수 없음
  (`why=no_hint_not_eligible`: 가장 새 것과 그 까닭).
  함께 되돌린 라이브러리의 할 일은 하나씩 올려 어느 버전이 빌드를 깨뜨리는지 확인하는 것이다(코드를 고치라고 하지 않는다).
- `Residual.facts`, `Proposal.uncovered`, `InventoryItem.finding_hints`는 비어 있으면 저장하지 않는다.

## 5. 올리면 다른 아티팩트를 찾을 수 없는 버전

조치는 버전 글자만 바꾸고 의존성을 빼거나 바꾸지 않는다. 그래서 올린 버전 때문에 빌드가 저장소에 없는 아티팩트를 찾게 되면
그 버전을 올리지 않고, 어느 아티팩트가 막는지 알린다. 예: Spring Framework 7에는 `org.springframework:spring-jcl` 아티팩트가
없다(6.2.x에서 끝남). 두 곳에서 본다.

- **프로젝트 글자로 보이는 것(계획)**: 3절의 공유 property 규칙(property를 거친 것까지). 추측은 없고, 간접으로만
  오는 아티팩트는 올리기를 막지 않는다.
- **Maven만 보여 주는 것(그래프, `graph._stranded`)**: 수정본 빌드가 실패하고(11의 1.1 비교로 견딘 경우는 아님) 실패한 대상의 로그가
  다음 가운데 하나면 수정 루프와 힌트 없는 버전 되돌리기보다 먼저 되돌린다. 되돌릴 수 있는 제안은 그 로그의 빌드 대상 안에 수정
  pom이나 모듈이 있는 것뿐이다(대상이 여럿이면 요약의 `build target <t>:` 줄이 실패한 대상을 말하고, 그것을 모르면 아무것도 되돌리지 않는다.
  빌드가 통과한 대상에만 있는 제안은 되돌리지 않는다).
  - (i) 적용한 제안의 아티팩트가 아닌 아티팩트 `X`의 한 버전을 Maven이 찾지 못했고(`Could not find artifact`, `Failure to find`, `… was not found in`
    세 모양. 전송 오류는 아님) 그 버전이 그런 제안 하나 이상의 목표 버전과 같다: 그 목표 버전인 제안이 후보다. 후보를 groupId가
    `X`의 것과 같은 S와 나머지 R로 나누어 차례로 해 본다. ① S 없이 빌드해 `X`를 더 찾지 않으면 S를 되돌린다. ② 아니면 S를 다시
    넣고 R 없이 빌드해 `X`를 더 찾지 않으면 R를 되돌린다. S는 적용한 채로 남고 잔여도, 되돌림 표시도, 「다시 올리지 않음」도 없다.
    ③ 아니면 S와 R를 함께 되돌린다. S나 R가 비면 한 번만 해 본다. 남은 실행 시간이 예비 300초와 빌드 두 번(한 번은 지난 빌드 시간, 적어도 60초)보다 적으면 바로 ③이다(`_time_for_try`). 되돌림은
    그 빌드가 `X`를 더 찾지 않을 때만 남는다. 확정하는 단계(③, 한 번만 해 보는 시도, 시간이 없을 때, 아래의 마지막 단계와 시도를
    끝낸 단계) 뒤의 빌드가 아직 `X`를 찾으면(`_judge_settled`) 라운드에 `X` 때문에 되돌린 제안을 모두 다시 넣고(`auto`, 잔여 없음),
    `X`를 라운드에서 닫는다. 그 수정본은 이 규칙이 없을 때처럼 실패한 수정본의 흐름으로 간다(힌트 없는 버전 되돌리기, 수정 루프,
    `candidate_build_failed`, 로그 `build-put-back.log`). 끝내 적용된 제안에는 잔여·표시가 없다. 한계: 후보는 목표 버전이
    `X`의 버전과 같은 제안뿐이라, 저장소에 없는 다른 번호의 아티팩트를 찾게 하는 올림은 되돌리지 않고 실패한 수정본이 된다.
  - (ii) 그렇지 않고 `'dependencies.dependency.version' for G:A:type is missing`이며 라운드가 그 대상에 부모·BOM 버전 제안을
    적용했다: 그 제안들.
  - 해당하지 않는 것(보통 흐름): 제안 자신의 아티팩트를 못 찾음, 형식이 `pom`인 아티팩트를 못 찾음, 적용한 제안 자신의 아티팩트를 목표
    버전에서 읽지 못했다는 `Failed to read artifact descriptor for` 아래에 보고된 것, 부모 POM을 못 풂, 목표 버전이 같은 제안이 없음.
- 되돌리기(`_put_back_stranding`)는 힌트 없는 버전 되돌리기와 같은 구현(`_remake_without`)이다: 계획의 `decision`이
  `strands_artifact`(처리 기록 「다른 라이브러리 때문에 되돌림」), 나머지 제안으로 수정본을 다시 만들어 한 번 더 빌드한다(`rounds/<n>/build-put-back.log`는
  결과를 남긴 빌드의 로그, 되살린 시도의 로그는 `build-put-back-try<k>.log`(재시도는 `…-try<k>-U.log`), k는 1부터). 남은 제안이 없으면 적용할 것 없는 라운드처럼 끝난다. 다시 실패하고 다른 아티팩트로 또 해당하면 한 번 더 되돌린다(아래 상한까지). 그다음은 3절(힌트 없는 버전)과 수정 루프(11의 2절)의 흐름이다. 힌트·pin·힌트 없는 선택 모두 같다.
- 되돌린 제안마다 잔여 `manual_review`. 부모·BOM 버전 제안이면 잔여는 그 제안의 취약점 ID 뒤에 있는 취약한 라이브러리 항목이다
  (제안을 내지 않았을 때와 같은 g:a·버전·출처·모듈, `graph._items_behind`). 부모·BOM은 `facts`의 `via`다. `facts`(`why=strands_artifact`,
  `stranded`, `newest`, `with` 등, 목록은 `docs/INTERFACES.md`)의 `newest`는 버전 소스의 목록에서만 오고, 잔여의 모듈은 그 판의 제안 것만이다. 모든 잔여에 `put_back`(제안 id)이 있고 같은
  put-back의 잔여와만 합쳐진다. 같은 라이브러리의 다른 잔여와 따로 남아 블록에 이유가 둘이면 이유마다 「(`a` 모듈)」이 붙는다. `detail`:
  "version {t} cannot be used: with it the build asks for {x}:{t}, which Maven could not find …", (ii)는 "… nothing manages the
  version of {x} any more; …"(정확한 글은 `docs/INTERFACES.md`). `via`가 있으면(부모·BOM을 올린 제안) "version {t} of {via} …", 한국어 「이 라이브러리의 버전을 정하는 {via}의 버전을 {t} 버전으로 올릴 수 없습니다.
  그렇게 올리면 …」.
  직접 확인 블록의 할 일은 그 라이브러리를 더 쓰는지 담당 팀이 확인하는 것이다(sbmig는 의존성을 빼거나 바꾸지 않는다고 함께 쓴다).
  `via`가 있으면 할 일도 `{via}`의 버전을 올리라고 말한다.
- **시도의 기록과 재개**: 되돌려 보는 동안은 `decision`이 `strands_artifact_trial`, 잔여에 `trial`이 붙는다. 확정되면
  `strands_artifact`가 되고 `trial`이 빠지며, 되살리면 그 잔여가 지워진다. 계획을 먼저 쓰고 상태를 저장하며, 재개는 저장된 상태에
  계획을 맞춘다(`_reconcile_trials`, 잔여가 없으면 `auto`로 다시 넣고 시도를 처음부터). 저장한 상태가 수정본에서 뺐던 제안의 기록이 사라져 다시 넣는 일은 라운드에서
  제안마다 한 번이고, 두 번째면 그 아티팩트를 말하는 제안을 모두 한 번에 되돌린다(저널 `strands_artifact_tries_over`). 끊겨서 하지
  못한 단계를 계획만 앞서 적었으면 그 제안을 다시 넣되 단계로만 센다. 모든 셈은 상태를 저장한 뒤 `rounds/<n>/strands.json`에 한다. 멈추거나 끊겨도 끝은 끊기지 않은 실행과 같다.
- **상한**(`_bound_reached`): 남은 아티팩트 하나에 결과를 본 시도 3번. 닿았는데 빌드가 아직 그 아티팩트를 찾으면 그것을 말하는
  제안을 모두 한 번에 되돌리는 마지막 단계를 한 번 한다(저널 `strands_artifact_bound`에 `then`). 라운드의 남은 아티팩트는 계획의 제안
  수까지, 라운드의 단계(되돌림과 다시 넣음)는 4 × 제안 수 + 4까지, 한 호출 안에서 도는 횟수도 4 × 제안 수 + 4까지다. 이 셋에 닿거나
  마지막 단계를 한 뒤 다시 시도 상한에 닿으면 되돌려 보던 것을 확정하고 저널 `strands_artifact_bound`(bound), 실패한 수정본은 이
  규칙이 없을 때의 흐름으로 간다. 확정한 단계의 아티팩트는 `strands.json`의 `open`에 두고 다음 빌드로 판정한 뒤 빼며, 아무것도
  설명하지 못한 아티팩트는 `closed`에 넣는다.
- 저널: 제안마다 `strands_artifact_put_back`(되돌려 보는 중이면 `"trial": true`), 다시
  넣은 제안 `strands_artifact_applied_again`(`log`, 기록 없는 시도면 `why`), 다시 한 빌드 `strands_artifact_rebuilt`, 위의 `strands_artifact_tries_over`, `strands_artifact_bound`, 판정 `strands_artifact_explained_nothing`(stranded, version, proposals, why). 같은 실행의 다음 라운드는 앞 라운드에서 되돌린 g:a와 목표 버전의 제안을 다시 적용하지 않는다:
  `decision` `strands_artifact_skipped`(처리 기록 「앞 라운드에서 되돌려 다시 올리지 않음」). 앞 잔여는 `put_back`(앞 제안 id)으로
  찾고, 계획 잔여는 그와 같은 항목(부모·BOM이면 취약한 라이브러리, `via` 포함)의 문장 끝에 "; not proposed again in this run"을
  붙인 것이라 앞 잔여에 합쳐진다(블록 하나, 이유 한 번). 앞 잔여를 못 찾으면 잔여를 쓰지 않는다. 저널
  `strands_artifact_not_again`(proposal, ga, to, earlier, 못 찾으면 `earlier_record: "not found"`).

## 6. 맨 위에 pom이 없는 트리

이관이 루트 집계 pom을 만들고 거기에 들지 않는 pom을 빼는 트리(06)를 조치도 같은 모양으로 다룬다.

- **빌드 대상**(취약점 해결만 하는 실행, `Orchestrator._remediation_scope`): 맨 위에 `pom.xml`이 있으면 루트에서 한 번(빈 목록). 없으면
  `aggregator.plan_aggregator`의 계획이 나열하는 모듈 폴더들이 대상이다. 계획이 뺀 pom(폴더에 pom만 있는 최상위 pom, 집계 pom 옆의
  연결 안 된 pom)은 빌드·해석·수정하지 않고 파일도 그대로다(IVAS는 ZIP 전체를 검사하므로 그 pom의 라이브러리도 보고될 수 있다). 계획이 없으면(서비스마다 따로) 어떤 `<modules>`에도 없는 pom의
  폴더마다, 계획을 구하다 오류가 나면 그 규칙, 그것도 실패하면 루트에서 빌드한다. ZIP이 폴더로 감싸여 있으면 대상과 뺀 pom에
  같은 앞부분이 붙는다(`chain.zip_targets`).
- **뺀 pom의 기록**: `state.left_out`(비면 저장하지 않음), 저널 `remediation_build_targets`의 `left_out`(비면 없음), 조치 보고서
  「변경하지 않은 것」의 한 줄 「프로젝트 맨 위에 pom.xml이 없어 빌드할 pom은 이관할 때와 같은 규칙으로 정했습니다. … 파일은
  그대로 두었습니다: `…`」(`report.left_out_line`), 영어 이관
  보고서의 조치 절 한 줄. 할 일이 아니라 알아 둘 사실이다.
- **뺀 pom이 보고된 라이브러리를 선언할 때**(`report.left_out_declarations`): 보고서가 설명하는 라이브러리(남은 취약점, 잔여)를
  뺀 pom이 `<dependency>`(프로젝트, `<dependencyManagement>`, 프로필)로 선언하면 그 라이브러리 블록에 한 줄을 더한다: 「참고: 빌드
  대상에서 빠진 `batch/pom.xml` 파일에도 이 라이브러리가 선언되어 있습니다(버전 2.11.0). 이 실행은 그 파일을 바꾸지 않았습니다.
  그 파일을 쓰고 있다면 버전을 직접 올려 주세요.」(버전 괄호는 값이 글자 그대로일 때만, 파일이 여럿이면 하나씩). 영어 이관 보고서는
  한 줄(`chain.summary`의 `left_out_declares`). pom은 `accepted/`에서
  `inventory.parse_pom_file`로 읽고, 못 읽은 pom은 문장 없이 건너뛴다. 좁히는 규칙 셋:
  - 한 pom 안에서는 버전이 글자 그대로 적힌 선언이 이긴다(버전 없는 선언이 관리 항목의 버전을 가리지 않는다).
  - 필요한 버전을 말하는 블록(직접 확인)에서, 뺀 pom이 글자 그대로 적은 버전이 그보다 낮지 않으면(조치의 버전 순서로 비교) 문장이
    없다. 필요한 버전을 모르거나 버전이 글자 그대로가 아니거나 다른 블록(「남은 까닭」)이면 문장을 쓴다.
  - 직접 확인 블록이 IVAS 버전과 Maven 버전이 다르다고 말하고(Maven에 없음 / 다른 버전) 뺀 pom이 보고된 버전을 그대로
    선언하면({x}) 두 줄이 바뀐다. 「필요한 조치: 빌드 대상에서 빠진 pom 파일이 이 라이브러리를 {x} 버전으로 선언하고 있습니다. 그 파일을
    쓰는지 확인해야 합니다.」 뒤에 「Maven 빌드는 이 라이브러리를 사용하지 않습니다.」 또는 「Maven 빌드가 사용하는 버전: {ys}.」(패치
    버전이 있으면 그것도), 「해야 할 일: 아래 참고에 적힌 파일을 쓰고 있는지 확인해 주세요.」(다른 버전이면
    「지금 사용하는 버전({ys})에도 같은 취약점이 있는지는 IVAS 담당자에게 확인해 주세요.」를 더함). 그 밖에는 두 줄이 그대로다.
  - 한계: 뺀 pom을 거쳐 간접으로만 검사에 잡히는 라이브러리에는 문장이 없다.
- **버전 지정을 넣을 pom**: 인벤토리가 의존성을 구한 reactor 루트(`Inventory.roots`)를 계획도 같이 읽는다.
  모듈을 빌드 대상별로 묶어 대상의 최상위 pom이 루트 pom 역할을 한다
  (`planner._override_places`): 그 pom을 상속하는 모듈은 거기에, 상속하지 않는 모듈은 자기 pom에(`module_overrides`). 두 대상에 닿은
  모듈은 그 pom을 상속하는 대상이 먼저, 아니면 처음 닿은 대상이다. 같은 버전 지정이 두 대상에 필요하면 제안도 둘이다. 어느 대상도
  닿지 않은 모듈은 자기 pom에 넣는다.
- **이 트리의 잔여 문장**: 대상의 pom을 못 읽음 "… the pom.xml of build target <T> is not readable", 루트 목록이 없는 옛 인벤토리 "… its build targets are not known"(다시 실행), `module_overrides: false`면 "module(s) … do not inherit
  from APP/pom.xml: …"(그 pom의 경로). "the root pom.xml is not readable"은 맨 위의 pom.xml이
  있는데 못 읽을 때만이다.
- 맨 위에 pom이 있는 트리에는 이 절의 것이 없다. 서비스마다 빌드하는 트리는 어떤 `<modules>`에도
  없는 pom의 폴더마다 빌드하고 뺀 pom이 없으며, 버전 지정은 위 규칙대로 그 서비스의 최상위 pom에 들어간다.

## 7. 증상과 볼 곳

| 증상 | 볼 곳 |
|---|---|
| 저장소에 있는 버전인데 직접 확인 절에 나온다 | 처리 기록의 원래 기록. "could not be confirmed"면 그 저장소의 연결·계정. 승인 호스트가 아니면 `remediation.allowed_repository_hosts` |
| 패치 버전이 없는데 버전을 올렸다 | 조치 완료의 주의 칸 `no_hint`. 원치 않으면 `remediation.policy.no_hint_target: off` |
| 취약점이 남는 버전으로 올렸다 | 주의 칸 `partial`, `plan.json`의 `uncovered` |
| 힌트 없이 올린 버전이 결과에 없다 | 저널 `no_hint_taken_back`(첫 오류), 직접 확인 절의 그 라이브러리 블록 |
| 올림이 모두 적용된 채, 되돌려 본 뒤에도 수정본이 실패했다 | 저널 `strands_artifact_explained_nothing`, 실패한 수정본의 로그 `rounds/<n>/build-put-back.log` |
| 되돌리다가 `candidate_build_failed`로 끝났다 | 저널 `strands_artifact_bound`(`bound`), `rounds/<n>/strands.json`, `build-put-back-try<k>.log` |
| 올린 버전이 결과에 없고 다른 라이브러리 때문이라고 한다 | 저널 `strands_artifact_put_back`(`stranded`, `error`), `rounds/<n>/build.log`(되돌리기 전), `build-put-back-try<k>.log`, `build-put-back.log` |
| 맨 위에 pom이 없는데 어떤 pom이 빌드되지 않았다 | 저널 `remediation_build_targets`의 `targets`·`left_out`, 보고서 「변경하지 않은 것」 |
| `sbmig repo-probe`는 없다고 하는데 조치는 찾았다 | `repo-probe`는 이관과 같은 "처음 응답한 저장소" 목록을 보여 준다 |

## 8. 고칠 자리

| 바꿀 것 | 파일 |
|---|---|
| 저장소 전체 목록, 직접 확인 | `sbmig/build/repo_versions.py` (`listing`, `probe`) |
| 근거, 확인 수 | `sbmig/remediations/planner.py` (`RepositoryVersionSource`, `PROBE_LIMIT`) |
| 목표 버전 규칙 | `sbmig/remediations/planner.py` (`_choose_target`, `_no_hint_choice`) |
| 영어 문장의 한국어 | `sbmig/remediations/i18n.py` (`RULES`, 표본은 `tests/remediations/test_i18n.py`) |
| 보고서 문장 | `sbmig/remediations/report.py` (`_why_todo`, `_TODO`, `_manual_section`, `_summary_section`) |
| 되돌리기 | `sbmig/remediations/graph.py` (`_take_back_no_hint`, `_put_back_stranding`, `_remake_without`, `_stranded`, `_not_again`) |
| 맨 위에 pom이 없는 트리 | `sbmig/loop/orchestrator.py` (`_remediation_scope`), `sbmig/remediations/chain.py` (`run_only`의 `left_out`), `sbmig/remediations/planner.py` (`_override_places`), `sbmig/remediations/inventory.py` (`ProjectPoms.targets_of`) |
| 라이브러리 묶음 | `sbmig/remediations/libcount.py` |
| 테스트 | `tests/remediations/test_repository_set.py`, `tests/remediations/test_planner_targets.py`, `tests/remediations/test_report_by_library.py`, `tests/remediations/test_no_hint_take_back.py`, `tests/remediations/test_strands_artifact.py`, `tests/remediations/test_planner_rootless.py`, `tests/remediations/test_planner_property_chain.py`, `tests/loop/test_remediation_rootless.py` |
