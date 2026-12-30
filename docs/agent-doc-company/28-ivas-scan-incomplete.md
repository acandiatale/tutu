# IVAS 검사가 미완료로 끝날 때

> 다루는 것: 취약점 조치가 「검사 미완료」(`INCOMPLETE`, 사유 `scan_incomplete`)로 끝났을 때 사유별로 어느 쪽 문제인지 가리는 법. 요약과 상세 목록의 대조, sbmig 가 읽지 않는 요약 범주, 분석 상태 코드, IVAS 에 올리는 프로젝트 이름
> 언제 읽나: 결과 문장이 `baseline scan incomplete: …` 나 `final scan incomplete: …` 일 때, 보고서에 「IVAS 검사 결과에는 이 도구가 다루지 않는 범주의 항목도 있습니다」 문장이 보일 때, IVAS 쪽 문제인지 sbmig 쪽 문제인지 답해야 할 때.
> 함께 읽을 파일: [11-remediations.md](11-remediations.md), [12-remediation-report.md](12-remediation-report.md), [03-run-debug-and-logs.md](03-run-debug-and-logs.md), [09-deploy-and-ops.md](09-deploy-and-ops.md)

## 1. 왜 미완료라는 상태가 있나

조치는 IVAS 의 상세 목록을 읽어서 "남은 취약점 0건" 을 판정한다. 목록을 일부만 읽었는데 그것을 모르면 취약점이 남아 있어도
조치 완료로 보고하게 된다. 그래서 다 읽었다고 확인하지 못한 검사는 0건으로 보지 않고 미완료로 끝낸다. 미완료는
"취약점이 있다" 도 "IVAS 가 고장났다" 도 아니고 "이 검사 결과를 믿고 판정할 수 없다" 는 뜻이다.

판정에 쓰는 것은 **라이브러리 목록**뿐이다. 조치는 pom 의 라이브러리 버전만 바꾼다. 프로젝트 파일에서 찾은 항목과 아래 3절의
범주는 보고서에 알리기만 한다.

## 2. 어디를 보나

| 볼 곳 | 무엇이 있나 |
|---|---|
| 결과 문장 | `baseline scan incomplete: <사유들>` (조치 전 검사), `final scan incomplete: <사유들>` (다시 검사) |
| 조치 폴더의 `scans/<라벨>.json` | `complete`, `incomplete_reasons`(사유 이름), `notes`(사유를 설명하는 문장, 숫자 포함), `counts`(요약의 범주별 건수), `unhandled`(3절, 있을 때만) |
| 저널 | `ivas_status`(상태 코드가 바뀔 때), `ivas_pages`(종류별 받은 수와 전체 수), `ivas_unhandled_categories`(3절), `ivas_scan_done` |

`notes` 의 문장이 답이다. 사유 이름만으로는 어느 범주의 어떤 숫자가 달랐는지 알 수 없다. 라벨은 조치 전 검사가 `baseline`,
다시 검사가 `final-r<라운드>` 다.

## 3. sbmig 가 읽지 않는 요약 범주

IVAS 요약에는 범주가 여덟 개 있다. sbmig 가 상세 목록을 읽는 것은 `components`(라이브러리), `swComponents`, `fileComponents`
셋이다. 나머지 다섯은 읽지도 고치지도 않는다.

| 요약의 키 | 보고서에 쓰는 이름 |
|---|---|
| `codeSnippets` | 코드 스니펫 |
| `file` | 파일 범주 |
| `functionComponents` | 함수 컴포넌트 |
| `ospkgComponents` | OS 패키지 컴포넌트 |
| `binaryComponents` | 바이너리 컴포넌트 |

이 범주에 건수가 있을 때의 동작은 `remediation.unhandled_categories` 가 정한다.

| 값 | 동작 |
|---|---|
| `report` (기본) | 검사는 완료다. 라이브러리 조치를 그대로 진행한다. 범주별 건수를 `scans/<라벨>.json` 의 `unhandled` 와 저널 `ivas_unhandled_categories` 에 남기고, 조치 보고서 요약과 이관 보고서의 취약점 조치 부분에 한 번 알린다. 결과 판정과 남은 취약점 수에는 넣지 않는다 |
| `incomplete` | 건수가 하나라도 있으면 검사 미완료(`summary_mismatch`)로 끝낸다. `unhandled` 는 비어 있다 |

보고서 문장은 이렇다.

```text
IVAS 검사 결과에는 이 도구가 다루지 않는 범주의 항목도 있습니다: 코드 스니펫(codeSnippets) 1건. 이 보고서의 목록에는 없으니 IVAS 화면에서 확인해 주세요.
```

건수는 보고서가 마지막 검사로 보여 주는 검사의 것이다(완료된 다시 검사, 없으면 완료된 조치 전 검사). 미완료로 끝난 검사의
건수와 조치 전 검사에만 있던 건수는 알리지 않는다. 이 항목이 무엇인지는 IVAS 화면에서만 볼 수 있다. sbmig 는 건수만 안다.

`report` 일 때 검사 메모는 이렇게 남는다.

```text
summary codeSnippets.total=1: sbmig reads no detail list for codeSnippets and changes nothing there; those items are not in the findings (reported only, remediation.unhandled_categories: report)
```

## 4. 사유별 진단

| 사유 | 뜻 | 어느 쪽인가 | 할 일 |
|---|---|---|---|
| `analysis_failed` | IVAS 분석이 실패 상태로 끝났다 | IVAS | IVAS 화면에서 그 분석을 확인하고 다시 실행한다 |
| `analysis_timeout` | `remediation.ivas_analysis_timeout_minutes` 안에 분석이 끝나지 않았다. 원격 분석은 계속 돈다 | IVAS 가 느리거나 한도가 짧다 | IVAS 화면에서 그 분석이 끝났는지 본 뒤 다시 실행한다. 자주 나오면 한도를 늘린다 |
| `http_error` | 업로드가 거절됐거나 상태, 요약, 목록을 읽다 실패했다. 응답 형식이 달랐을 때도 이 사유다 | 연결이나 IVAS 응답 | `notes` 의 문장에서 어느 요청인지 본다. 업로드 거절은 7절 |
| `page_missing` | 목록의 한 쪽을 읽지 못했거나 받은 수가 전체보다 적다 | 연결이나 IVAS 응답 | 다시 실행한다 |
| `total_mismatch` | 쪽을 넘기는 동안 전체 수가 바뀌었거나 받은 수와 다르다 | IVAS 응답 | 다시 실행한다. 되풀이되면 IVAS 팀에 그 문장을 보낸다 |
| `duplicate_result` | 같은 줄이 다른 쪽에서 똑같이 한 번 더 왔다 | IVAS 응답 | 다시 실행한다. 되풀이되면 IVAS 팀에 그 문장을 보낸다 |
| `summary_mismatch` | 요약의 건수와 상세 목록이 맞지 않는다 | 5절 | 5절 |
| `unsupported_sw` | IVAS 가 SW 취약점을 보고했다. sbmig 가 아직 다루지 않는 종류다 | sbmig 의 범위 | IVAS 화면에서 직접 확인한다 |
| `id_mismatch` | 상태 응답의 프로젝트나 분석 ID 가 요청한 것과 다르다 | IVAS 응답 | IVAS 팀에 그 문장을 보낸다 |
| `zip_hash_mismatch` | 재개할 때 저장해 둔 접수 정보의 sha256 이 지금 검사하려는 ZIP 과 다르다. IVAS 에 묻는 것이 아니다 | 실행 폴더의 파일 | 다시 실행한다 |
| `file_components_unread` | 프로젝트 파일 쪽 목록을 다 읽지 못했다. `remediation.file_components` 가 `count` 일 때만 사유가 된다 | 연결이나 IVAS 응답 | 다시 실행한다 |

중지 요청으로 조회를 멈춘 검사는 사유 `stop_requested` 를 남기지만 조치는 미완료가 아니라 중지됨으로 끝난다. 재개하면 다시
올리지 않고 이어서 조회한다.

## 5. `summary_mismatch` 를 가르는 법

`notes` 의 문장이 셋 중 하나다.

| 문장의 모양 | 뜻 | 할 일 |
|---|---|---|
| `summary components.total=N but M distinct library vulnerabilities in R rows were returned over all pages (remediation.ivas_summary_check: exact)` | 요약의 라이브러리 취약점 수와 상세 목록에서 센 서로 다른 취약점 수가 다르다 | 두 수를 IVAS 화면의 수와 견준다. IVAS 가 세는 방식이 다른 것이면 `remediation.ivas_summary_check` 를 `nonzero` 로 바꾼다 |
| `summary swComponents.total=N but the sw pages report M items` | 한쪽은 0 이고 다른 쪽은 0 이 아니다. `fileComponents` 의 같은 문장은 `remediation.file_components` 가 `count` 일 때만 사유가 되고, `report` 일 때는 메모로만 남는다 | IVAS 팀에 그 문장을 보낸다 |
| `summary <범주>.total=N but sbmig has no detail endpoint for <범주>; those vulnerabilities are not in the findings` | 3절의 범주에 건수가 있고 설정이 `incomplete` 다 | 기본값 `report` 로 두면 이 사유는 나오지 않는다 |

`remediation.ivas_summary_check` 는 `exact`(기본)일 때 요약의 `components` 건수와 서로 다른 라이브러리 취약점 수가 같아야
한다. IVAS 는 한 취약점을 발견한 위치마다 한 줄씩 보내므로 같은 취약점의 여러 줄은 하나로 합쳐 센다. `nonzero` 는 0 인지
아닌지만 본다. `swComponents` 와 `fileComponents` 는 어느 값이든 0 인지 아닌지만 본다.

대조할 때마다 무엇을 어떻게 견줬는지 메모 한 줄이 남는다. 끝부분은 설정에 따라 다르다.

```text
summary check (exact): components==library distinct vulnerabilities (exact), …; categories without a detail endpoint are reported only, never compared: codeSnippets, file, functionComponents, ospkgComponents, binaryComponents
```

`incomplete` 일 때는 끝부분이 `categories without a detail endpoint must be 0: …` 다.

## 6. 분석 상태 코드

IVAS 가 돌려주는 상태 코드는 이렇게 읽는다.

| 코드 | 뜻 |
|---|---|
| `PREPARING`, `WAITING`, `ANALYSIS`, `ANALYZING` | 진행 중. `remediation.ivas_poll_seconds` 마다 다시 조회한다 |
| `DONE` | 끝났다. 요약과 목록을 읽는다 |
| `FAILED`, `ERROR`, `CANCELED`, `CANCELLED` | 실패. `analysis_failed` |
| 그 밖의 코드 | 메모 `unknown anlStatusDivCd '<코드>': kept polling` 을 남기고 계속 조회한다. 미완료 사유가 아니다 |

모르는 코드가 실패를 뜻하는 것이었다면 한도까지 기다린 뒤 `analysis_timeout` 으로 끝난다. 그 메모가 보이면 코드의 뜻을
IVAS 팀에 확인한다.

## 7. IVAS 에 올리는 프로젝트 이름

조치는 한 번 실행에 IVAS 로 두 번 이상 올린다(조치 전 검사, 라운드마다 다시 검사). 올릴 때 쓰는 프로젝트 이름은
`remediation.ivas_project_name` 틀로 만든다. 기본값은 `{project}-{date}` 이고, 화면에서 `myproj` 로 올린 실행이면
`myproj-20261221` 이 된다.

| 자리 표시자 | 값 |
|---|---|
| `{project}` | 올릴 때 입력한 프로젝트명 그대로. 입력한 이름이 기록에 없는 화면 실행은 실행 id 의 앞부분. 화면을 거치지 않은 조치는 조치의 이름(`.zip` 제외), 이름이 없거나 기본 이름이면 조치 id |
| `{date}`, `{time}` | `YYYYMMDD`, `HHMMSS`. 조치 하나에 시각은 하나다. 조치 id 가 `<이름>-YYYYMMDD-HHMMSS-<난수>` 모양이면(화면에서 올린 실행의 id) 그 시각, 아니면 조치를 만든 시각. 파드의 시간대로 찍힌 값이라 화면에 보이는 실행 id 의 날짜와 같다 |
| `{label}` | `baseline`(조치 전 검사), `final-r<라운드>`(다시 검사) |
| `{id}` | 조치 id. 화면에서 올린 실행은 실행 id |
| `{prefix}` | `remediation.ivas_project_prefix` 값 |

- 틀에는 자리 표시자 여섯 개와 영문자, 숫자, `_`, `.`, `-` 만 쓸 수 있고 `{project}` 나 `{id}` 가 있어야 한다. 아니면 설정을
  읽을 때 거절한다.
- 값에 든 다른 문자는 `-` 로 바꾼다. 이름은 100자에서 자르고 끝에 남은 `-`, `_`, `.` 는 지운다.
- 예전 이름은 틀 `{prefix}-{id}-{label}` 이다(`sbmig-<조치 id>-baseline`).
- 이름은 올릴 때만 쓴다. 이미 올린 검사는 프로젝트 ID 와 분석 ID 로 조회하므로 틀을 바꿔도 다시 올리거나 이름을 바꾸지
  않는다. 재개한 실행은 다음 업로드부터 그때의 틀을 쓴다.
- 보고서와 화면에는 이 이름이 나오지 않는다. `scans/<라벨>.json` 의 `receipt.project_name` 과 로그의
  `ivas: uploading … as project <이름>` 줄에 있다.

**기본값이면 같은 이름이 여러 번 올라간다.** 조치 전 검사, 다시 검사, 같은 날 같은 프로젝트의 다른 실행이 모두
`<프로젝트명>-<날짜>` 다. 회사 IVAS 가 같은 이름을 받아 주는지는 확인되지 않았다. 거절하면 이렇게 보인다.

| 볼 곳 | 보이는 것 |
|---|---|
| 결과 | `INCOMPLETE`, 사유 `scan_incomplete`, 문장 `baseline scan incomplete: http_error` 또는 `final scan incomplete: http_error` |
| 보고서 | 「IVAS 검사가 끝나지 않았습니다」, 사유 「IVAS 응답 오류」. 응답 본문은 나오지 않는다 |
| `scans/<라벨>.json` 의 `notes` | `upload failed before IVAS accepted it (upload_rejected): IVAS upload rejected: HTTP <코드>: <응답 본문 300자까지>` |

거절된 업로드는 다시 보내지 않는다. 보고서는 IVAS 에서 분석 상태를 확인하고 다시 실행하라고 안내하지만, 이름 때문에 거절된
것이면 다시 실행해도 같은 날에는 같은 이름이라 또 거절된다. 틀에 시각이나 구분을 넣는다. 이미지를 다시 빌드할 필요는 없다.

```yaml
SBMIG_REMEDIATION__IVAS_PROJECT_NAME: "{project}-{date}-{time}-{label}"
```

환경변수 값은 적은 그대로 읽는다. yml 설정 파일에 쓸 때는 따옴표로 감싼다.

**업로드 결과를 알 수 없어 확인을 기다릴 때**(`AWAITING_CONFIRMATION`, `upload_uncertain`)는 운영자가 IVAS 화면에서 그
업로드를 찾아 프로젝트 ID 와 분석 ID 를 입력한다. 기본 틀이면 조치 전 검사와 다시 검사, 같은 날의 다른 실행이 같은 이름이라
이름으로는 가릴 수 없다. 올린 시각으로 찾는다. 다른 분석의 ID 를 넣어도 sbmig 는 알아채지 못하고 그 분석의 결과로
판정한다. 이런 확인이 잦으면 틀에 `{time}` 과 `{label}` 을 넣어 업로드마다 이름이 다르게 한다.

## 8. 설정

| 설정 | 환경변수 | 기본값 |
|---|---|---|
| `remediation.unhandled_categories` | `SBMIG_REMEDIATION__UNHANDLED_CATEGORIES` | `report` |
| `remediation.ivas_summary_check` | `SBMIG_REMEDIATION__IVAS_SUMMARY_CHECK` | `exact` |
| `remediation.file_components` | `SBMIG_REMEDIATION__FILE_COMPONENTS` | `report` |
| `remediation.ivas_analysis_timeout_minutes` | `SBMIG_REMEDIATION__IVAS_ANALYSIS_TIMEOUT_MINUTES` | 120 |
| `remediation.ivas_project_name` | `SBMIG_REMEDIATION__IVAS_PROJECT_NAME` | `{project}-{date}` |

다섯 값 모두 정책 해시에 들어가지 않는다. 바꿔도 열려 있던 계획은 그대로다. 클러스터에서는 `deploy/k8s/20-configmap.yaml` 의
주석을 풀어 값을 넣고 웹 파드를 재시작한다. 빌드 파드는 `deploy/k8s/81-web-job.template.yaml` 의 키 줄로 그 값을 받는다.

## 확인하는 법

```bash
python -m pytest tests/remediations/test_unhandled_categories.py tests/remediations/test_ivas_project_name.py tests/remediations/test_ivas.py -q -p no:cacheprovider
```

고칠 자리는 `sbmig/remediations/ivas.py` 의 `run_scan`, `_reconcile`, `IN_PROGRESS`, `UNHANDLED_CATEGORIES`, `project_name` 과
`sbmig/remediations/report.py` 의 `unhandled_categories`, `unhandled_sentence`, 한국어 문장은 `sbmig/remediations/i18n.py` 다.
