# 20. 취약점 조치가 고르는 버전과 라이브러리 단위 보고서

> 다루는 것: 조치가 "저장소에 있는 버전"을 정하는 법(저장소 전체 목록과 직접 확인), 한 라이브러리에 취약점이 여럿일 때의 목표 버전, IVAS가 패치 버전을 알려 주지 않을 때(`remediation.policy.no_hint_target`), 라이브러리마다 한 행인 보고서와 담당자용 문장.
> 언제 읽나: "저장소에 있는데 없다고 나온다", "버전이 왜 이것인가", "패치 버전이 없는데 왜 올렸나", 보고서의 직접 확인 절을 바꾸기 전에.
> 함께 읽을 파일: [11-remediations.md](11-remediations.md), [12-remediation-report.md](12-remediation-report.md).

---

## 1. 저장소에 있는 버전

조치가 버전 목록을 읽는 곳은 `sbmig/remediations/planner.py`의 `RepositoryVersionSource`다. 아래 조회 객체는
`sbmig/build/repo_versions.py`의 `RepositoryLookup`이다.

- **저장소 전체**: `RepositoryLookup.listing`이 저장소 목록(`repository_urls`: `build.repository_url`, settings 미러, 프로젝트 pom 저장소,
  Central) 모두의 `maven-metadata.xml`을 읽고 합친다. 버전마다 그 버전을 목록에 준 저장소를 기록한다.
  이관 쪽이 쓰는 `versions` / `candidates`는 그대로 "처음 응답한 저장소 하나"의 목록이다. 이관의 레시피 버전, Jakarta 조회, 버전 채우기의
  답은 바뀌지 않는다(같은 인스턴스에서 `listing`을 먼저 불러도 같다).
- **직접 확인**: IVAS가 알려 준 버전이 어느 목록에도 없으면 `RepositoryLookup.probe`가 저장소마다 그 버전의 `.pom`을 받아 본다.
  메타데이터 파일이 오래되어 버전이 빠져 있어도 pom이 있으면 찾는다. 라이브러리마다 높은 버전부터 3개까지(`PROBE_LIMIT`),
  계획 하나에 30개까지(`PROBE_PLAN_LIMIT`), 요청마다 `build.repository_timeout_seconds`. 목록 조회든 직접 확인이든 두 번 연속
  응답이 없는 저장소는 그 실행에서 다시 묻지 않는다.
- **승인된 호스트만**: 후보는 승인된 호스트(`remediation.allowed_repository_hosts` + 서버 settings의 호스트)가 목록에 주거나
  직접 확인에서 pom을 준 버전뿐이다(`evidence` = `repository:<host>`). 승인되지 않은 호스트만 가진 버전은 목표도 문장도 정하지
  않고, 그런 저장소는 직접 확인하지도, 읽지 못한 저장소로 적지도 않는다. 로컬 저장소에만 있는 버전도 근거가 아니다.
  고른 순서에서 근거가 없는 버전은 건너뛰고 다음 버전을 본다.
- **"저장소에 없다"**: 모든 저장소가 답했고 직접 확인에서도 없을 때만 쓴다("the hinted X is not in the repository").
  읽지 못한 저장소가 있으면 "could not be confirmed: <주소> could not be read"이고, 보고서는 「읽지 못한 저장소가 있어(<주소>) …
  확인하지 못했습니다.」라고 쓴다. 주소에는 계정 정보가 없다(`shown_url`).

예전 동작(원인): 목록은 처음 응답한 저장소 하나였다. 손으로 올린 버전 몇 개만 가진 hosted 저장소가 먼저 답하면, 그 뒤의
proxy 저장소가 가진 버전이 "저장소에 없다"로 나왔다. 원격 저장소를 못 읽고 로컬 저장소 목록만 있을 때도 같은 문장이 나왔다.

## 2. 한 라이브러리에 취약점이 여럿일 때

인벤토리는 같은 라이브러리·버전의 취약점을 한 항목으로 묶는다(`InventoryItem.patched_versions`: 취약점마다 한 줄,
`InventoryItem.finding_hints`: 취약점 ID별 힌트).

- 목표 버전은 **모든 취약점의 힌트를 만족하는 가장 낮은 저장소 버전**이다. 한 취약점 힌트 안의 여러 버전("2.12.7.1, 2.13.4.2")은
  버전 라인별 대안이다. 같은 메이저를 먼저 보고, 다른 메이저는 `allow_major`이고 힌트가 그 메이저를 말할 때만 본다.
- 모두를 만족하는 버전이 없으면 **가장 많은 취약점을 해결하는 버전 가운데 가장 낮은 것**을 제안한다(지금 메이저, 또는 힌트가
  가리키고 `allow_major`인 높은 메이저). 제안의 주의 부류는 `partial`(「일부 취약점만 해결하는 버전」), 만족하지 못한 취약점 ID는
  `Proposal.uncovered`, 메모는 "no repository version meets every IVAS patched hint (…); <버전> meets the most: …". 무엇이 남는지는
  재검사가 정한다. 아무 취약점도 해결하지 않는 버전은 제안하지 않는다.
- 힌트가 비었거나 버전이 아닌 취약점이 버전 힌트가 있는 취약점과 섞이면, 그 취약점은 `uncovered`에 들어가고 제안은 `partial`이다.
- 지금 버전과 한정어가 같은 버전만 본다(`-jre`는 `-jre`, 한정어 없는 버전은 한정어 없는 버전, `-jakarta`·`.redhat-…`로
  넘어가지 않음). 힌트 없는 선택도 같다.

## 3. IVAS가 패치 버전을 알려 주지 않을 때

힌트가 없거나 버전이 아닌 값(범위 등)뿐이면 `remediation.policy.no_hint_target`에 따라 고른다.

| 값 | 고르는 버전 |
|---|---|
| `same_major` (기본) | 지금 메이저 안에서 저장소에 있는 가장 새 릴리스. Java 8 / Spring 5 프로젝트가 다음 메이저 때문에 실행되지 않는 일을 막는다 |
| `latest` | `allow_major`가 true면 메이저와 상관없이 가장 새 릴리스. false면 `same_major`와 같다 |
| `off` | 고르지 않는다. 예전처럼 `no_candidate_version`("no patched version known …") |

- 사전 릴리스(`allow_prerelease`가 아닐 때), 날짜형 버전(`20030203.000550`), `deny_versions`는 빼고, 근거 규칙은 1절과 같다.
- 제안의 주의 부류는 `no_hint`(「패치 버전 정보 없이 최신 버전으로 올림」)이고 보고서 조치 완료 아래에 그 문장이 붙는다.
- 재검사에서 새 버전에도 취약점이 남으면 다음 라운드는 그 버전보다 새 릴리스가 있을 때만 올린다. 없으면 잔여
  "… and the repository has nothing newer than X on the N.x line"(「IVAS가 고친 버전을 알려 주지 않았고, 저장소에도 지금보다 새 릴리스가
  없습니다.」)이다. 같은 버전을 다시 올리는 반복은 없다.
- **다른 라이브러리와 함께 쓰는 property는 바꾸지 않는다**: 버전을 property로 정하고 그 property를 다른 아티팩트도 쓰면(직접이든
  dependencyManagement 항목이든) 잔여 `why=no_hint_shared`(「…property(`${…}`)는 다른 라이브러리(…)의 버전도 정합니다」)다. 같은
  property의 다른 라이브러리에 힌트가 있으면 그쪽 목표가 정하고, 힌트 없는 목표가 그 목표를 올리지 않는다.
- **빌드를 깨뜨리면 수정 루프가 먼저, 못 고치면 되돌린다** (`remediation.no_hint_fix_loop`, 기본 true, 정책 해시에 들어가지
  않는다): 수정본 빌드가 실패하고 바꾼 것 가운데 힌트 없이 고른 버전이 있으면, 그 버전을 둔 채 빌드 오류 수정 루프가 수정본 전체를
  고친다(한도는 `fix_loop_max_iterations` / `fix_loop_max_minutes` 그대로). 실행 시간 한도가 있으면 첫 루프는 되돌린 뒤의 빌드와
  그다음 루프가 쓸 시간을 먼저 남기고 남는 시간만 쓴다(`first_loop_seconds`: 남은 시간에서 예비 시간과 수정본 빌드 한 번을 뺀 값
  `after`, 한도 `cap`이면 `min(cap, after − min(cap, after))`). 1분이 안 되면 첫 루프는 시작하지 않고 바로 되돌린다. 시작하지 않은
  루프는 버린 결과로 남기지 않는다(저널 `not_started`와 실제 사유만 남고, 라운드 기록과 보고서는 스위치를 끈 실행과 같다). 고쳐서 확인
  빌드가 통과하면 모든 제안을 그대로 두고 라운드를 이어 간다(저널 `no_hint_kept_by_fix`, 보고서 블록의 「빌드: 이 버전을 넣은
  수정본의 빌드가 실패해, 소스 파일을 자동으로 고쳐 빌드를 통과시켰습니다. …」 줄. 「어느 버전이 빌드를 깨뜨렸는지는 나누어 확인하지
  않았습니다.」는 라운드에 적용한 제안이 둘 이상일 때만 붙는다). 그 밖의 끝(못 고침, 고친 내용을 쓸 수 없음, 확인 빌드 실패)이면 그 루프의 결과를 버린 결과로
  옮기고(사유 `versions chosen without a patched version were taken back`, 폴더 `rounds/<n>/fixloop-before-take-back/`) 라운드의
  힌트 없는 제안을 모두 되돌린다(`decision: taken_back`, 저널 `no_hint_taken_back`에 `after_fix_loop`) 나머지로 수정본을 다시
  만들어 한 번 더 빌드한다(`rounds/<n>/build-without-newest.log`, 저널 `no_hint_rebuilt`). 통과하면 라운드를 이어 가고, 되돌린
  라이브러리는 잔여 `why=no_hint_broke_build`(올려 본 버전과 첫 오류, 루프의 시도가 소스 파일을 실제로 바꾸고 빌드까지 했으면
  `fix_tried`와 「되돌리기 전에 소스를 자동으로 고쳐 보았지만 빌드가 통과하지 않았습니다.」. 모든 시도가 거절되었으면 둘 다 없다)다.
  되돌린 뒤의 빌드는 재개해도 `build-without-newest.log`에 쓰고, 버전을 넣고 실패한 `build.log`는 덮어쓰지 않는다. 이 실행에서는 다시 제안하지 않는다. 그래도 실패하면 힌트 없는 버전이
  빠진 수정본으로 수정 루프가 한 번 더 돌 수 있고, 그다음은 예전과 같다(`candidate_build_failed`). 루프를 실행할 수 없거나
  (`fix_loop: false`, 조치 전 빌드 실패) `no_hint_fix_loop: false`면 루프 없이 바로 되돌린다. 버전이 여럿이면 함께 되돌리며, 그중
  하나만 고칠 수 있었어도 나누어 다루지 않는다. 계약: `docs/INTERFACES.md` "v2.1z-dl".
- 이 값은 정책 해시에 들어간다(`policy_hash`, `remediation.policy` 전체). 이전 코드로 멈춘 실행은 이어 갈 때 해시가 달라 그 라운드를
  다시 계획한다.

## 4. 라이브러리 단위 보고서

`report.md`의 모든 표는 라이브러리(g:a와 쓰는 버전)마다 한 행이다. 취약점은 「N건: ID (점수), …」로 행 안에 적는다.

- **라이브러리 묶음** (`sbmig/remediations/libcount.py`): 조치 전 라이브러리마다 묶음 하나다. 조치 완료(이 실행이 버전을
  바꾸었고 재검사에 그 g:a가 없음) → 사내 라이브러리 담당자 요청 → 버전을 올렸지만 취약점이 남음(바꾸었고 아직 보고됨) →
  직접 확인 필요(바꾸지 않았고 할 일이 있음) → 그 밖의 라이브러리. 버전을 바꾸지 않은 라이브러리는 재검사에 나오지 않아도
  조치 완료가 아니다(직접 확인 블록에 「이번 재검사에서는 … 보고되지 않았습니다」). 묶음의 합이 조치 전 라이브러리 수다. 잔여와
  제안은 g:a로 맞춘다. 요약의 행, 라이브러리가 나오는 절(하나뿐), 절 제목의 수, 결과 문장, 할 일, 이관 보고서의 조치 절, 상태
  집계가 모두 이 묶음을 쓴다. 버전을 올렸지만 남은 라이브러리의 할 일(필요한 조치·이유·할 일)은 그 절에, 사내 라이브러리의
  프로젝트 쪽 할 일은 사내 절(「… — 프로젝트에서 할 일」)에 쓴다.
- **요약**: 첫 문장에 라이브러리 수와 취약점 수. 표 `결과 / 라이브러리`는 위 묶음과 「합계 (조치 전)」. 제외한 라이브러리는 표
  아래 한 문장. 위험도 표도 라이브러리 수(가장 높은 점수로 센다).
- **「조치 완료」는 한 가지 뜻**: 재검사에서 남은 것이 없는 라이브러리. 버전을 올렸는데 남은 라이브러리는 「버전을 올렸지만 취약점이
  남은 라이브러리」 절(표에 「남은 취약점」, 라이브러리마다 취약점이 남은 이유와 해야 할 일: 담당자의 할 일이 있으면 필요한
  조치·이유·할 일 세 줄이 머리 줄 바로 아래에, 없으면 「남은 까닭」 한 줄). 재검사가 없으면 「적용한 변경」.
- **상태 집계** (`state.counts`, 화면과 이관 보고서가 읽는다): `baseline_libraries`, `changed_libraries`, `inhouse_libraries`,
  `manual_libraries`, `other_libraries`, 재검사가 끝났으면 `final_libraries`, `fixed_libraries`, `raised_libraries`.
  `fixed`·`inhouse`·`raised`·`manual`·`other`의 합이 `baseline_libraries`다.
  한국어 이관 보고서의 조치 절은 「- 라이브러리: 조치 전 N개(취약점 M건), 조치 완료 …, 조치 후 남은 라이브러리 …」.
- **결과 블록, 해야 할 일**: 라이브러리 수로 쓴다(「라이브러리 5개(취약점 7건) 가운데 3개를 조치했고 …」, 「(라이브러리 1개)」).
- **조치 완료**: 같은 라이브러리의 제안은 여러 pom을 고쳤어도 한 행이고 「수정한 곳」에 모두 적는다.
- **직접 확인이 필요한 취약점**: 표 `위험도 / 라이브러리 / 지금 버전 / 필요한 버전 / 취약점` 다음에 라이브러리마다 블록 하나.
  - 「필요한 조치」: 「2.15.0 이상으로 올려야 합니다(지금 2.12.3).」 필요한 버전은 `Residual.facts`의 `need`, 없으면 조치 전 검사의 힌트.
  - 「조치하지 못한 이유」, 「해야 할 일」: `Residual.facts`의 `why`(`repo_short`, `only_major`, `major_not_hinted`,
    `no_hint_nothing_newer`, `no_hint_off`, `hint_not_plain`, `meets_hint`, `dated`, `pin`, `no_evidence`)와 `repo_max`, `line`,
    `unreadable`로 만든다. `facts`가 없는 이전 상태는 설명 문장의 묶음(`GROUPS`) 문장을 쓴다.
  - 「들어온 경로」 또는 「사용 모듈」.
- 「필요한 버전: … 보다 높고 패치 버전 … 이상」, 「저장소에 있는 버전 / 제외한 버전」 목록은 접힌 처리 기록의 「조치하지 못한 항목의
  원래 기록」에만 있다.
- 사람이 읽는 절에는 제안 ID(`p-1-1`)와 맨 `.`이 없다(「프로젝트 루트」). 날짜형 지금 버전은 「<버전> 이상의 일반 버전이
  필요합니다」, 이미 가장 새 릴리스로 올렸는데 남은 라이브러리는 「IVAS 담당자에게 … 확인해야 합니다」. 저장소를 읽지 못했거나
  승인된 저장소가 버전을 확인해 주지 않았으면 「운영 담당자에게 … 알려 주세요」(요청자에게 서버를 고치라고 하지 않는다).
  「저장소에 없다」고 쓰지 않는 경우: 저장소 목록에 승인된 호스트가 하나도 없음(`why=no_approved_host`, 운영 담당자에게 승인할
  호스트를 알림), 계획의 확인 횟수를 넘어 확인하지 못함(`unchecked`, 다시 실행), 힌트 없이 새 릴리스는 있지만 고를 수 없음
  (`why=no_hint_not_eligible`: 가장 새 것과 까닭(다른 형식, 버전 표기로 본 사전 릴리스, 다른 메이저, 날짜 번호, 금지)).
  함께 되돌린 라이브러리의 할 일은 하나씩 올려 어느 버전이 빌드를 깨뜨리는지 확인하는 것이다(코드를 고치라고 하지 않는다).
  수정본 빌드가 끝내 실패한 라운드는 머리 문단에 제안 ID 없이 라이브러리 수를 쓰고, 할 일은 라운드를 끝낸 빌드의 로그를 가리킨다.
  「변경하지 않은 것」은 결과 ZIP에 들어간 변경으로 쓴다.
- 「구분」이라는 열이나 제목은 없다. 저장 데이터(`state.json`, `plan.json`, `report.json`)와 API는 모양이 같다. 새 필드
  (`Residual.facts`, `Proposal.uncovered`, `InventoryItem.finding_hints`)는 비어 있으면 저장하지 않는다.

## 5. 증상과 볼 곳

| 증상 | 볼 곳 |
|---|---|
| 저장소에 있는 버전인데 직접 확인 절에 나온다 | 처리 기록의 원래 기록. "could not be confirmed"면 그 저장소의 연결·계정. 승인 호스트가 아니면 `remediation.allowed_repository_hosts` |
| 패치 버전이 없는데 버전을 올렸다 | 조치 완료의 주의 칸 `no_hint`. 원치 않으면 `remediation.policy.no_hint_target: off` |
| 취약점이 남는 버전으로 올렸다 | 주의 칸 `partial`, `plan.json`의 `uncovered` |
| 힌트 없이 올린 버전이 결과에 없다 | 저널 `no_hint_taken_back`(첫 오류), 직접 확인 절의 그 라이브러리 블록 |
| `sbmig repo-probe`는 없다고 하는데 조치는 찾았다 | `repo-probe`는 이관과 같은 "처음 응답한 저장소" 목록을 보여 준다 |

## 6. 고칠 자리

| 바꿀 것 | 파일 |
|---|---|
| 저장소 전체 목록, 직접 확인 | `sbmig/build/repo_versions.py` (`listing`, `probe`) |
| 근거, 확인 수 | `sbmig/remediations/planner.py` (`RepositoryVersionSource`, `PROBE_LIMIT`) |
| 목표 버전 규칙 | `sbmig/remediations/planner.py` (`_choose_target`, `_no_hint_choice`) |
| 영어 문장의 한국어 | `sbmig/remediations/i18n.py` (`RULES`, 표본은 `tests/remediations/test_i18n.py`) |
| 보고서 문장 | `sbmig/remediations/report.py` (`_why_todo`, `_TODO`, `_manual_section`, `_summary_section`) |
| 되돌리기 | `sbmig/remediations/graph.py` (`_take_back_no_hint`) |
| 라이브러리 묶음 | `sbmig/remediations/libcount.py` |
| 테스트 | `tests/remediations/test_repository_set.py`, `tests/remediations/test_planner_targets.py`, `tests/remediations/test_report_by_library.py`, `tests/remediations/test_no_hint_take_back.py` |
