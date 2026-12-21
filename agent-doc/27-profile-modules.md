# 루트 pom 이 없고 모듈을 프로필 안에서만 나열하는 프로젝트

> 다루는 것: 루트에 `pom.xml` 이 없고 최상위 pom(회사 구조의 `APP/pom.xml`)이 모듈을 `<profiles>` 안의 `<modules>` 로만 나열하는 트리를 실행이 어떻게 읽고 빌드하는지. 접수에서 프로필의 모듈 목록을 치워 두는 일, 실행이 끝날 때 되돌리거나 루트 pom 에 남기는 일, 인수인계 문장, 저널과 기록 파일, 치울 수 없을 때의 동작
> 언제 읽나: 인수인계에 「프로필 안에서만 나열된 모듈」 문장이 보일 때, 플래그 `profile-modules-not-restored` 가 보일 때, 결과의 `APP/pom.xml` 프로필에서 `<modules>` 가 빠졌거나 그대로인 이유를 설명해야 할 때, 이런 프로젝트의 취약점 조치가 조치 전 빌드에서 실패할 때.
> 함께 읽을 파일: [00-what-sbmig-is.md](00-what-sbmig-is.md), [06-company-rules-restructure.md](06-company-rules-restructure.md), [16-framework-upgrade.md](16-framework-upgrade.md), [03-run-debug-and-logs.md](03-run-debug-and-logs.md)

규칙 전체는 `docs/INTERFACES.md` 의 "v2.1z-em" 절에 있다. 이 파일은 진단에 필요한 것만 쓴다.

## 1. 어떤 프로젝트인가

회사 레거시 표준 구조는 맨 위에 `APP`, `DB`, `DEV`, `STATIC` 폴더가 있고 루트 pom 이 없다. `APP/pom.xml` 이 모듈을 묶는데,
프로젝트에 따라 그 목록이 본문 `<modules>` 가 아니라 프로필 안에만 있다.

```xml
<profiles>
  <profile><id>dev</id>
    <modules><module>BATCH</module><module>WEB</module><module>EAR</module></modules>
  </profile>
  <profile><id>prod</id>
    <modules><module>BATCH</module><module>WEB</module><module>EAR</module></modules>
  </profile>
</profiles>
```

sbmig 의 빌드는 프로필을 지정하지 않는다. 그래서 예전에는 이런 트리의 `APP/BATCH/pom.xml` 같은 pom 이 「아무 pom 도 나열하지
않는 pom」으로 읽혀, 서로 묶이지 않은 최상위 pom 이 여럿이라는 이유로 거절되거나 모듈이 빌드에서 빠졌다.

지금은 루트 pom 이 없는 트리에서 **어느 프로필이든 그 안의 `<module>` 은 나열로 읽는다.** 프로필이 가리키는 pom 은 최상위
pom 이 아니고, 접수가 만드는 임시 루트 pom 이 최상위 pom 뒤에 그 모듈을 함께 나열한다.

적용되지 않는 트리: 루트 `pom.xml` 이 있는 트리, 프로필 안에 `<modules>` 가 하나도 없는 트리. 이 둘은 예전과 똑같이 돈다.

## 2. 접수에서 하는 일

프로필이 스스로 켜지는 조건은 여러 가지다(`activeByDefault`, `<jdk>`, 속성, Maven 설정 파일, `.mvn/maven.config`). 어느 프로필이
켜질지 pom 글만 보고 맞히면 틀리는 경우가 있고, 틀리면 모듈이 두 번 나열되어 Maven 이 멈추거나(`duplicated in the reactor`)
모듈이 빌드에서 조용히 빠진다. 그래서 맞히지 않는다.

**실행하는 동안에는 어떤 프로필도 모듈을 나열하지 않게 한다.**

1. 대상 pom: 최상위 pom 과, 거기서 본문과 프로필의 `<modules>` 를 따라 닿는 모든 pom.
2. 그 pom 마다 `<module>` 이 든 프로필 `<modules>` 요소를 파일 글에서 주석 하나로 바꾼다. 주석 안에 원래 요소가 그대로 들어
   있다(`<!--sbmig:profile-modules <modules>…</modules>-->`. 요소 안에 `--` 가 있으면 base64 형태). 요소 밖의 글자, 인코딩,
   줄 끝, BOM 은 그대로다. 프로필 자체(속성, 의존성, 플러그인)는 건드리지 않는다.
3. 임시 루트 pom 이 최상위 pom 과 그 모듈을 모두 나열한다. 좌표(`groupId:artifactId`)가 이미 나열한 pom 과 같은 pom 은
   넣지 않고 인수인계에 이름을 적는다(프로필마다 다른 변형을 두는 경우).
4. 이 수정은 접수 커밋 `intake: generated root aggregator pom (…)` 에 함께 들어간다. 원래 요소는 실행 폴더의
   `logs/profile-modules.json` 에도 적어 둔다.

코드: `sbmig/analyze/profile_modules.py`(글을 바꾸는 함수), `sbmig/analyze/aggregator.py` 의 `plan_aggregator`,
`set_aside_profile_modules`, `sbmig/loop/orchestrator.py` 의 `_intake_aggregator`.

### 치울 수 없을 때

하나라도 걸리면 **아무것도 치우지 않고 예전처럼 읽는다.** 인수인계에 이유 한 줄이 남고 저널에 `profile_modules_not_set_aside`
가 남는다.

| 걸리는 경우 | 이유 문구 |
|---|---|
| 프로필의 `<module>` 값에 `${` 가 있거나, 프로젝트 밖을 가리키거나, 가리키는 pom 이 없다 | `the module entry … of profile … cannot be followed` |
| pom 을 읽고 다시 쓸 때 글자가 달라지거나, 8 MiB 를 넘거나, 요소를 찾지 못하거나, 이미 표시 주석이 들어 있거나, 쓰기에 실패했다 | `the profile's <modules> element cannot be set aside safely` |

`<module>` 이 없는 프로필 `<modules>`(비어 있거나 주석만 있는 것)는 그대로 두고, 문제로 보지 않는다.

## 3. 실행이 끝날 때

`_end_generated_root` 가 실행마다 한 번, 마지막 단계의 끝과 `_finalize` 의 처음에서 돈다. 임시 루트 pom 을 지울지 먼저
처리하고, 그 결과를 보고 프로필 목록을 마무리한다.

| 끝난 상태 | 프로필의 모듈 목록 | 커밋 / 저널 |
|---|---|---|
| 임시 루트 pom 을 지웠다(구조를 유지하는 실행, 최상위 pom 하나) | 올린 글자 그대로 되돌린다 | `finalize: profile module lists put back (…)`, `profile_modules_put_back` |
| 계획 단계를 하나도 시작하지 않았다(거절, 접수나 분석 뒤 멈춤), 또는 미리 보기 실행 | 임시 루트 pom 도 지우고(Maven 은 부르지 않는다) 올린 글자 그대로 되돌린다. 결과에 임시 루트 pom 이 없다 | `finalize: generated root pom removed (…)` 뒤에 위와 같은 커밋. 저널 `aggregator_removed` 와 `profile_modules_put_back` 에 `why` 가 붙는다 |
| 계획 단계를 시작한 실행에서 루트 pom 이 남았다(전체 이관, 최상위 pom 이 여럿, 남기기로 한 루트, 지우기 실패) | 되돌리지 않는다. 주석이 「루트 pom.xml 이 나열한다」는 짧은 주석으로 바뀐다 | `finalize: profile module lists stay out, the root pom lists those modules (…)`, `profile_modules_moved` |

루트 pom 이 남을 때 되돌리지 않는 이유: 되돌리면 루트 pom 과 프로필이 같은 모듈을 나열한다. 그 프로필이 스스로 켜지는
프로젝트는 루트에서 빌드할 때마다 Maven 이 멈춘다. 실행이 확인한 빌드와 결과로 나가는 트리가 달라지면 안 된다.

그래서 실행이 남기는 트리는 둘 가운데 하나다. 루트 pom 이 있고 목록은 빠져 있거나, 루트 pom 이 없고 목록은 되돌아와 있다.
일찍 끝난 실행에서 지우는 루트 pom 은 이번 실행이 만들었다고 기록한 파일뿐이다(실행의 기록, 없으면 저널의 마지막
`aggregator_generated`. 파일에 생성 표시가 그대로 있어야 한다). 올린 프로젝트에 있던 루트 pom 은 지우지 않는다. 지우기에
실패하면 루트 pom 은 남고 목록은 되돌아가며, 인수인계가 루트에서 그 프로필로 빌드하면 모듈이 두 번 나열된다고 알린다.

전체 이관에서 재구성이 `APP/pom.xml` 을 합쳐 없앴으면 되돌릴 pom 이 없다(저널의 `gone`).

되돌리지 못한 pom 이 있으면 플래그 `profile-modules-not-restored` 와 인수인계 첫 줄이 남는다. 이때는
`logs/profile-modules.json` 의 요소를 그 프로필에 손으로 넣은 뒤 빌드해야 한다.

## 4. 인수인계 문장(한국어 보고서 기준)

| 상황 | 문장의 뜻 |
|---|---|
| 접수 | 프로필 안에서만 나열된 모듈도 루트 pom 에 함께 넣었고, 실행하는 동안 그 프로필의 모듈 목록은 치워 두었다 |
| 임시 루트 pom 을 지움 | 임시 루트 pom 은 결과에 넣지 않았고 치워 둔 목록은 원래대로 되돌렸다. 빌드는 예전처럼 `APP` 에서 쓰던 프로필을 지정해서 한다 |
| 루트 pom 이 남음 | 그 모듈은 이제 루트 pom 이 직접 나열하고 프로필의 모듈 목록은 뺐다. 빌드는 프로젝트 루트에서 한다. `APP` 에서 그 프로필로 빌드하면 그 모듈은 함께 빌드되지 않는다 |
| 어느 pom 도 나열하지 않는 모듈이 생김 | 위 문장 끝에 그 모듈 이름과, 빌드해야 하는 모듈은 루트 pom 에 추가하라는 말이 붙는다 |
| 좌표가 같은 변형 모듈이 빠짐(루트 pom 이 남음) | 그 모듈은 다른 모듈과 좌표가 같아 한 빌드에 하나만 들어간다. 이번 실행은 다른 쪽만 빌드해서 확인했고, 빠진 모듈은 빌드하지 않아 이관 뒤에 빌드되는지 확인하지 못했다. 나열하려면 그 자리에 바꿔 넣어야 하고 함께 나열하면 Maven 이 멈춘다 |
| 계획 전에 끝남, 미리 보기 실행 | 임시 루트 pom 을 만들고 목록을 치워 두었지만 프로젝트를 바꾸기 전에 끝나, 루트 pom 을 지우고 목록을 원래대로 되돌렸다 |
| 좌표가 같아 넣지 않은 pom | 이번 실행에서 빌드되지 않았다 |

문장은 실행이 끝난 뒤의 트리를 읽어 쓴다. 루트 pom 이 남는 경우의 모듈 이름은 최종 루트 pom 에서 읽는다.

## 5. 다른 부분이 보는 것

- 프레임워크 업그레이드: 임시 루트 pom 의 최상위 pom 수는 프로필 모듈을 빼고 센다. `APP/pom.xml` 하나와 프로필 모듈이면
  최상위 pom 은 하나이므로 임시 루트 pom 은 끝에 지워지고, 프로젝트 이름과 패키지는 `APP/pom.xml` 에서 읽는다.
- 포장 검사(`sbmig/analyze/packaged.py` 의 `layout_evidence`)는 치워 둔 pom 을 올린 그대로 읽는다. `../DEV` 처럼 폴더 밖을
  가리키는 프로필 모듈은 여전히 검사를 하게 만드는 근거다.
- 한국어 보고서의 「직접 수정한 파일」(`sbmig/report/changes.py` 의 `collect_code_changes`)은 치워 둔 pom 을 올린 그대로와
  비교한다. 되돌린 실행에서는 `APP/pom.xml` 이 목록에 나오지 않고, 루트 pom 이 남은 실행에서는 `<modules>` 가 빠진 것이
  그대로 보인다.
- 리액터 중복 정리: 한 pom 이 같은 모듈을 여러 블록에 같은 글자로 나열하고 다른 pom 은 나열하지 않으면 한 번 나열한
  것으로 본다.

## 6. 취약점 조치

- 조치만 하는 실행(`remediation`)은 아무것도 고치지 않는다. 빌드 대상은 임시 루트 pom 계획의 모듈과, 좌표가 같아 빠진 pom 의
  폴더다.
- 이관에 이어 도는 조치: 임시 루트 pom 을 지운 실행은 임시 루트 pom 이 나열했던 폴더마다 따로 빌드한다(예: `APP`,
  `APP/BATCH`, `APP/WEB`, `APP/EAR`).
- **알려진 한계**: 폴더마다 따로 빌드하므로 모듈끼리 의존하면(예: `APP/WEB` 이 옆 모듈을 쓴다) 조치 전 빌드가 실패한다.
  한 리액터로 빌드하는 것은 아직 만들지 않았다.

## 7. 진단 순서

1. 저널에서 `aggregator_generated` 를 본다. `profile_modules`(덧붙인 모듈), `set_aside`(치운 pom 과 프로필), `profile_skipped`
   (좌표가 같아 뺀 pom)가 있다. `profile_modules_not_set_aside` 가 있으면 치우지 못했고 예전처럼 읽은 실행이다.
2. 끝을 본다. `aggregator_removed` 뒤의 `profile_modules_put_back`(되돌림) 또는 `profile_modules_moved`(루트 pom 에 남김).
   둘에 `why` 가 있으면 계획 전에 끝났거나 미리 보기 실행이라 루트 pom 까지 지운 것이다.
   `left` 가 비어 있지 않으면 되돌리지 못한 pom 이 있다.
3. 최종 빌드 로그의 리액터에 모듈이 모두 있는지 본다. 빠진 모듈이 있으면 2 절의 「넣지 않은 pom」과 4 절의 「어느 pom 도
   나열하지 않는 모듈」에 이름이 있는지 확인한다.
4. 결과의 pom 에 `sbmig:profile-modules` 라는 글자가 남아 있으면 안 된다. 남아 있으면 플래그와 인수인계 첫 줄이 함께 있어야
   한다.

## 8. 테스트와 픽스처

- `tests/analyze/test_profile_modules.py`: 글을 바꾸는 함수(치우고 되돌리면 글자가 같다, 여러 인코딩, 깨진 표시).
- `tests/analyze/test_aggregator_profiles.py`: 계획, 치울 수 없는 경우, 리액터 중복.
- `tests/loop/test_em_profile_modules.py`: 접수와 끝맺음, 실제 Maven 으로 확인하는 통합 테스트.
- 픽스처: `fixtures/projects/rootless-profile-modules`, `fixtures/projects/rootless-profile-active`(전체 이관),
  `fixtures/projects/fw-upgrade-profile-modules`(프레임워크 업그레이드).
