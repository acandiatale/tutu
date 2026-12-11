# 프레임워크를 쓰던 클래스를 LLM 으로 옮겨 쓰기 (`convert.port`)

> 다루는 것: 사내 규정 전환(`convert`)에서 사내 프레임워크를 쓴다는 이유로 결과에 넣지 않은 원본 클래스를, 빌드가 통과한 뒤 LLM 이 프레임워크 없이 다시 쓰고 그 클래스와 Bean 정의를 결과에 되돌려 넣는 단계. LLM 에 주는 것, 묻기와 되돌리기, 기록과 보고서, 이유 코드, 설정 키, 한계.
> 언제 읽나: `own-code-ported` 플래그나 `convert-port-unconfirmed` 플래그가 보일 때, 보고서의 「프레임워크를 쓰던 클래스를 옮겨 쓴 결과」 절을 설명해야 할 때, 옮겨 쓴 클래스가 왜 빠졌는지 볼 때.
> 함께 읽을 파일: [15-framework-conversion.md](15-framework-conversion.md)(전환과 원본 코드 옮기기), [05-llm-gateway-and-prompts.md](05-llm-gateway-and-prompts.md), [03-run-debug-and-logs.md](03-run-debug-and-logs.md)

규칙 전체는 `docs/FW-CONVERT.md` 3.9 와 `docs/INTERFACES.md` 의 "v2.1z-dp", "v2.1z-dw" 절에 있다. 이 파일은 진단에 필요한 것만 쓴다.
프레임워크의 실제 이름은 저장소 어디에도 쓰지 않는다.

## 1. 무엇을 하나

전환의 원본 코드 옮기기는 사내 프레임워크 타입을 쓰는 클래스(`class:uses-framework`), 그 클래스를 가리키는 클래스
(`class:refers-to-left`), 그 클래스들의 Bean 정의를 결과에 넣지 않고 이름만 남긴다([15](15-framework-conversion.md) 7절).
이 단계는 그 다음이다.

1. 실행의 마지막 빌드가 통과한 뒤, 남긴 클래스(`uses-framework`)를 하나씩 LLM 에 맡겨 프레임워크 없이 다시 쓰게 한다.
2. 다시 쓴 소스를 원본 트리 사본(as-is 보기)에 넣고, **전환이 쓰던 코드 그대로** 옮기기를 다시 계산한다.
3. 다시 계산해서 옮길 수 있게 된 클래스와 Bean 정의를 결과에 넣고 커밋 하나를 만든 뒤 최종 빌드를 다시 한다.
4. 빌드가 통과할 때만 남긴다. 아니면 되돌린다.

판정(종료 코드, `build=`, `success`)은 바꾸지 않는다. 예외는 하나(5절 `unconfirmed`)다. 애플리케이션은 띄워 보지
않는다. 그래서 들어온 클래스는 모두 보고서에 「동작을 확인할 것」으로 나오고, LLM 이 무엇을 가정했는지가 같이 나온다. 코드 자리는 14절에 있다.

## 2. 언제 돌고 언제 돌지 않나

자리는 `Orchestrator.step_finish` 안, 라이브러리 마무리 단계 앞이다(뒤 단계가 최종 소스를 본다). 타이밍 키
`convert_port`. as-is 보기(`out/<run id>/convert/asis/` 폴더)는 두 스위치가 켜지고, 흐름이 전체 진행(`full`)이고, dry run
이 아니고, `uses-framework` 클래스가 남았을 때만 둔다. 단계가 끝나면 지우고(남으면 실행 끝에서), 못 지우면 WARNING 만 남는다.

| 이유 | 흔적 | 뜻 |
|---|---|---|
| `off`, `flow`, `dry-run`, `not-converted`, `nothing-left` | 없음(저널 없음, 기록 칸 비어 있음) | 스위치가 꺼졌거나, 흐름이 전체 진행(`full`)이 아니거나, 전환하지 않았거나, 남긴 클래스가 없다 |
| `stopped` | `port_status: skipped` + 저널 `convert_port` | `--stop-after`, 중단된 실행, 멈춤 요청 |
| `build-not-passed` | 같음 | 마지막 빌드가 통과하지 않았다 |
| `no-view` | 같음 | as-is 보기나 보관한 입력이 없다 |
| `no-llm` | 같음 | 설정 `loop.max_llm_calls` 값이 -1 이거나, LLM 을 쓸 수 없거나, 예산에 호출이 남지 않았다 |
| `time-budget` | 같음 | 실행 시간 예산이 남지 않았다 |

위 표의 이유는 `sbmig/loop/orchestrator.py` 의 `PORT_GATE_REASONS` 에 있다. 단계가 시작된
뒤의 이유는 8절에 있다. 이 단계와 라이브러리 마무리 단계는 실행의 LLM 예산(`loop.max_llm_calls`)을 함께 쓰고, 이 단계가
먼저 묻는다.

## 3. LLM 에 주는 것과 가리는 것

요청의 role 값은 `port` 하나다. 사용자 메시지 첫 줄은 `port: <클래스 전체 이름>`(빌드 오류 뒤 옮길 수 있게 된 다른 클래스를 고칠 때는
`adapt: <이름>`). 재생 픽스처는 `replay_role: port` 와 이 줄을 찾는 `match` 로 답을 고른다.

- 클래스 소스와 패키지 경로(`com/example/Foo.java`).
- 쓰는 프레임워크 타입의 공개 시그니처와 상수 값: 읽은 jar 파일과 로컬 저장소의 분류자 jar(pom 의 `<classifier>`)에
  빌드 JDK 로 `javap -public -constants` 실행, 타입 40개, 12,000자까지. static, 와일드카드 임포트는 jar 의 클래스로
  풀어 묻는다. jar 파일이 없으면 주지 않고 보고서와 로그 `framework jars on disk=` 가 알린다.
- 클래스가 쓰는 프레임워크 멤버의 본문(`javap -c` 바이트코드, `convert.port_bodies`): 소스가 부르는 메서드, 생성자, static
  초기화, 그 본문이 부르는 프레임워크 메서드. 문자열 값은 클래스 파일에서 읽는다. 상한을 넘거나 확인하지 못했거나 jar 에 없는
  멤버는 `Not shown:` 줄에 이름만 둔다(클래스째면 `타입.*`).
- 그 클래스의 Bean 정의: 이름과 개수만(속성 이름, 생성자 인자 수, init / destroy / factory 메서드). 값은 없다.
- 어노테이션 대응표는 규칙에 `annotation_mapping` 항목이 있을 때만 보낸다. 기본 규칙(`knowledge/fwconvert/rules.yml`)에는
  없다.
- 그 클래스가 가리키는 다른 소스 8개까지(이번 실행에서 받아들인 클래스 먼저, 다음에 옮긴 클래스, 모두 48,000자).
- 대상: Java 21, 실행의 Spring Boot 버전, `jakarta.*`. 가정 문장의 언어는 보고서 언어다.
- 소스, 다른 소스, 앞 답은 `sbmig/fix/prompt_mask.py` 의 `mask_file_text` 함수를, 문제 문장과 시그니처는 `mask_text`
  함수를 거친다(가리는 모양은 10절).
- **가림에 걸리는 소스는 보내지 않는다.** 클래스 자기 소스에 가림이 바꾸는 값(주소 안의 비밀번호 등)이 있으면 그 클래스는
  묻지 않는다(`not-asked-masked`, 묻기도 LLM 호출도 아님). 그 값을 뺀 채 다시 쓰면 값이 아무 표시 없이 사라지기 때문이다.
  다른 소스와 앞 답 안의 그런 값은 가린 채 보낸다.
  가림 검사를 끝내지 못한 소스는 행 `not-asked-unreadable` 에 남는다.

프롬프트의 규칙: 다른 클래스와 Bean 정의가 쓰는 공개 멤버를 지킨다. pom, XML, 설정 파일은 바꾸지 않는다. 등록 코드를
쓰지 않는다. 프레임워크 없이 지킬 수 없는 동작은 가정 한 줄로 쓰거나 `<blocked>` 블록 하나로 답한다. 보여 준 상수 값과
본문은 그대로 옮기고, 보지 못한 프레임워크 멤버는 짐작을 가정 한 줄로 쓴다.

답의 모양(`<file>`, `<assumptions>`, `<registration>`, `<blocked>`)과 형식 규칙은 `docs/FW-CONVERT.md` 3.9 에 있다.

## 4. 클래스마다 두 번 묻기

묻는 순서: 다른 후보의 소스가 가리키는 후보가 먼저, 나머지와 순환은 이름순. 아직 차례를 기다리는 후보는 「남긴 클래스」로
치지 않으므로, 서로 가리키는 후보 둘도 모두 옮겨 쓸 수 있다(하나가 끝내 옮겨지지 않으면 다른 쪽은 다시 계산에서 빠진다).
한 클래스는 단계 전체에서 **많아야 두 번** 묻는다(빌드 오류 뒤에 다시 묻는 것도 포함).

묻기마다 저널 `convert_port_try` 한 줄이 남는다: `n`(몇 번째), `mode`(`port` 또는 `adapt`), `status`, `why`.

| `status` | 뜻 |
|---|---|
| `taken` | 모든 검사를 통과해 as-is 보기에 들어갔다(`why` 빈 값) |
| `refused` | 다시 쓴 답이 검사에 걸렸다. `why` 값이 그 검사(`invalid-answer`, `still-uses-framework`, `bean-mismatch`) |
| `invalid` | 답의 형식이 틀렸다 |
| `blocked` | LLM 이 거절했다 |
| `no-answer`, `llm-error` | 쓸 만한 답이 없었거나 클라이언트 오류 |

답은 다음을 차례로 통과해야 받아들인다.

1. 형식이 맞다(`sbmig/port/ask.py`).
2. 파일을 as-is 보기에 넣을 수 있다: 클래스 파일은 이름과 패키지를 지키고, 도우미는 선언한 타입의 패키지 경로에 새로
   만드는 파일이며(파일 하나에 최상위 타입 하나), 생성 패키지 루트나 프레임워크 패키지, 소스 루트 밖에 둘 수 없고, 첫
   옮기기나 생성 파일이 차지한 결과 경로와 겹치면 안 된다. 클래스 파일은 원본이 선언한 최상위 타입을 그대로 선언한다. 전부
   넣거나 하나도 넣지 않는다.
3. 클래스와 도우미가 더 이상 프레임워크 타입이나 남긴 클래스를 가리키지 않는다(옮기기와 같은 참조 검사. 프레임워크 타입의
   전체 이름과 똑같은 문자열도 쓰는 것으로 본다).
4. Bean 정의가 부르는 멤버가 있다: 속성마다 `public` setter(매개변수 하나, `static` 아님), 인자 수와 매개변수 수가 같은
   생성자(`private` 아님, 정의가 준 인자 이름 포함), 매개변수 없는 init / destroy, `static` factory 메서드(`factory-bean`
   정의면 생성자와 factory 는 안 봄), lookup / replaced 이름. 생성자 말고는 물려받아도 된다: 부모가 도우미나 프로젝트
   소스면 8단계까지 읽고, 라이브러리 부모 아래에서 없는 멤버는 원본이 프로젝트 안에 갖고 있던 것만 따진다. 후보는 모두 원본의
   `public` setter 를 지키고(자식 클래스의 Bean 정의가 쓸 수 있다), Bean 인 후보는 생성자 매개변수 수도 지킨다.
   프레임워크 타입 매개변수를 받는 것은 예외다. 매개변수
   타입은 바뀌어도 되고, `extends` 부분이 그대로면 원본에도 없던 멤버는 묻지 않는다.

두 번째 질문은 답이 잘못됐거나 위 검사에 걸렸을 때만 한다. 원본 소스를 다시 보내고, 문제 문장과 받지 않은 답의 파일을
붙인다. 질문이 남지 않았으면 그 클래스는 옮겨 쓰지 않고(`invalid-answer`, `still-uses-framework`, `bean-mismatch`) 원본
바이트를 as-is 보기에 되돌린다. `<blocked>` 답, 쓸 만한 답이 없는 응답, 클라이언트 오류는 다시 묻지 않고 끝난다(`blocked`,
`no-answer`). 하나도 받아들이지 못했으면 상태 `nothing` 이고 빌드는 하지 않는다. 멈춤 이유가
묻기를 끝냈으면 그 이유(`stopped`, `time-budget`)가 `nothing` 옆의 `port_reason` 에 남는다.

## 5. 다시 계산, 적용, 빌드, 되돌리기

1. **다시 계산**(많아야 세 바퀴): as-is 보기에서 옮기기를 다시 계산하고 첫 옮기기와의 차이를 계획으로 만든다. 클래스
   `how`: `ported`(다시 쓴 후보), `unchanged`(원본 그대로), `renamed`(레시피를 거치지 않아 Jakarta 표의 javax 이름만 바꾼
   원본), `adapted`(컴파일 오류 뒤 LLM 이 고친 후보 아닌 클래스). 그래도 남는 후보는 빼고(`needs-left-class` 또는 `still-uses-framework`) 다시 계산한다.
   계획을 믿을 수 없으면(내용 없는 클래스, 첫 옮기기에 있던 파일이 같은 경로에 없음) 적용하지 않고 되돌린다(`recarry-failed`).
2. **적용**: `.java` 파일은 새로 만들기만 한다. 이미 있는 경로면 트리를 되돌리고 그 클래스를 빼고(`collision`) 빌드 없이 계획을
   다시 만든다. Bean 설정 파일 쪽은 **전부 쓰거나 하나도 쓰지 않는다**. 설정 파일 하나라도 바이트가 전환 커밋 때와 다르거나,
   새로 만들 파일이 이미 있거나, 고칠 애플리케이션 클래스나 `application.yml` 파일이 생성한 모양이 아니거나, 빠진 클래스가
   있으면 설정 파일은 하나도 쓰지 않고 Bean 은 모두 `bean:not-restored` 행이다(클래스는 넣는다). pom, 다른 설정 파일, boot
   모듈 밖은 건드리지 않는다. 커밋은 하나, `port: classes rewritten from the
   framework`. 쓰다가 실패하거나 as-is 보기를 되돌리지 못하면 되돌린다(`apply-failed`).
3. **빌드**: 계획된 최종 빌드 전부(`mvn clean package`, 라벨 `port1`, `port2`, `port3`, 저널 `convert_port_build`). 오류 목록,
   수정 루프, KB 에는 들어가지 않는다.
4. 통과 = 상태 `applied`. 실패하면 오류 파일이 모두 이 단계가 쓴 것일 때 그 클래스를 탓한다. 질문이 남은 후보는 모드
   `port` 에서 원본 소스, 컴파일되지 않은 답의 파일, 그 오류를 보내 다시 묻고, 옮길 수 있게 된 다른 클래스는 모드 `adapt`
   에서 자기 소스와 오류를 보낸다. 질문이 남지 않은 클래스는 뺀다(`build-failed`. 후보 아닌 클래스는 클래스
   행 `class:port-failed` 에 남긴다). 트리를 단계 전 커밋으로 돌리고 다음 바퀴로 간다. 이 단계가 쓰지 않은 파일의 오류나 파일
   없는 오류는 되돌리기(`build-unclear`), 세 번째 실패나 돌지 못한 빌드도 되돌리기(`build-failed`), 멈춤 이유도 되돌리기다.
5. **되돌리기**: 단계 전 커밋으로 돌린 뒤 트리가 깨끗한지 본다. 포트 빌드를 한 번이라도 했고 멈춤 이유가 없으면 최종
   빌드를 한 번 더 한다(`port-base`, 디스크의 산출물을 넘겨줄 트리에 맞춘다. 결과는 저널에만). 상태 `rolled-back`, 단계가
   넣으려던 클래스는 모두 `rolled-back` 행이고 커밋도 `ported` 행도 없다. 무시 규칙에 걸리는 경로에 단계가 만든 파일은
   단계가 직접 지운다(git 이 지우지 않는다). 두 번 해도 깨끗하지 않으면 상태 `unconfirmed`, 플래그
   `convert-port-unconfirmed`(주의 코드), `exit=2 build=FAIL`, 커밋을 적은 인계 첫 줄.

멈춤 요청과 SIGTERM 도 되돌리기로 끝난다.

## 6. 다시 넣는 것과 넣지 않는 것

| 다시 넣는다 | 넣지 않는다 |
|---|---|
| 받아들인 후보 클래스(`ported`)와 그 도우미 파일 | `<blocked>` 답으로 거절한 클래스, 두 번 물어도 통과하지 못한 클래스 |
| 다시 계산해서 옮길 수 있게 된 다른 원본 클래스(`unchanged`, `renamed`, `adapted`) | 거절한 클래스를 가리키는 클래스(그대로 `refers-to-left`, LLM 에 묻지 않는다) |
| 그 클래스들의 Bean 정의(설정 파일이 모두 전환 커밋 때 그대로이고 빠진 클래스가 없을 때) | 위 조건이 하나라도 깨지면 Bean 전부(`bean:not-restored`) |
| 필요한 `@ImportResource` 항목 | 프레임워크가 직접 부르던 것의 등록(인터셉터, 리스너, 작업): `<registration>` 문장으로만 알린다 |

적용하면 전환 기록이 최종 트리를 말하도록 그 자리에서 고쳐져, 마무리 단계의 가드가 옮겨 쓴 클래스도 지킨다.
`convert/carry.json` 파일에는 어느 상태든 `port` 키가 붙는다.

## 7. 실행에 남는 것

| 어디 | 무엇 |
|---|---|
| `report.json` 의 `conversion` | `port_status`(`applied`, `nothing`, `rolled-back`, `skipped`, `unconfirmed`, 비면 돌지 않음), `port_reason`, `port`(개수 열두 가지, 이름은 11절의 `convert_port` 줄. `unlocked` 는 다시 쓰지 않고 들어온 클래스 전부, `helpers` 는 LLM 이 새로 만든 파일), `ported`(행 `name`, `file`, `source`(올린 트리에서 그 클래스의 원본 파일), `how`, `helpers`, `assumptions`, `registration`, `beans`, 본문을 보여 주지 못한 멤버가 있을 때만 `members_not_shown`, 200행까지, 전체는 `ported_total`), `port_left`(행 `name`, `why`, `note`, 전체는 `port_left_total`), `port_commit` |
| 저널 | `convert_port` {status, reason, counts, seconds, commit}, `convert_port_try` {name, n, mode, status, why}, `convert_port_build` {label, step, target, ok, errors, log}. 이름, 코드, 개수만 |
| 플래그 | `own-code-ported`(적용, 주의 코드 아님), `convert-port-unconfirmed`(주의 코드) |
| 인계 줄 | 적용: `framework conversion: <n> class(es) that used the framework were rewritten by the LLM and <m> more were brought into <module>; …`(함께 들어온 클래스가 없으면 `and <m> more were` 부분이 없다). 적용했는데 기록을 다 쓰지 못하면 한 줄 더(`… the record of the LLM rewrite of the framework classes is incomplete …`)와 커밋. 상태 `unconfirmed` 에서는 되돌리지 못한 커밋을 적은 첫 줄. 한국어 패턴은 `sbmig/report/i18n.py` |
| 보고서 | 한국어 「프레임워크를 쓰던 클래스를 옮겨 쓴 결과」, 영어 "Classes rewritten from the framework", 옮기기 절 뒤. `port_status` 값이 비면 절이 없다 |
| LLM 사용량 | `llm_usage` 에 이 단계의 호출이 더해진다(메타데이터 `step: convert.port`) |
| 코드 변경 | 단계 커밋의 파일은 보고서 둘 다 따로 묶는다. 다시 쓴 클래스는 `source` 의 원본 파일과 비교해 보여 준다(코드 변경 화면에서는 옮겨진 파일처럼 보인다). 도우미 파일과 설정 파일은 자동 변환 직후와 비교한다 |

보고서 절은 적용했으면 개수 문장, 클래스마다 결과 경로와 LLM 의 가정(LLM 이 한 말이라고 표시), 내용을 보여 주지 못한 프레임워크 멤버, 등록 메모, 도우미 파일,
되살린 Bean, 다시 쓰지 않고 들어온 클래스, 옮겨 쓰지 않은 클래스의 이유별 묶음을 보인다. 다른 상태는 문단 하나와 그 묶음이다.
적용한 뒤 옮기기 절의 클래스 수는 종류별로 나뉜다. LLM 의 글은 `sbmig/core/scrub.py` 에서 지우고 잘라서 기록하고, 찍을 때
이스케이프한다.

## 8. 이유 코드와 할 일

`port_reason`(단계가 시작된 뒤 반영하지 않고 끝난 이유, `sbmig/loop/port_step.py` 의 `REASONS`):

| 코드 | 뜻과 할 일 |
|---|---|
| `tree-dirty` | 단계 시작 때 작업 트리가 깨끗하지 않았다. 내부 문제라 `sbmig.log`, 저널을 보고한다 |
| `no-llm` | 묻기 전에 LLM 을 쓸 수 없었다. LLM 설정(`.env`)과 설정 `loop.max_llm_calls` 값을 본다 |
| `recarry-failed` | 다시 계산이 실패했거나 계획을 믿을 수 없었다. 내부 문제다 |
| `view-differs` | as-is 보기에서 다시 계산한 옮기기가 `convert/carry.json` 내용과 다르다. 같은 업로드로 다시 실행해 본다 |
| `layout-changed` | 전환 뒤 레시피나 수정 루프가 옮긴 클래스나 Bean 설정 파일을 옮겼다. 남긴 클래스는 직접 옮긴다 |
| `stopped`, `time-budget` | 멈춤 요청이나 시간 예산. 결과는 옮기기만 한 전환이다 |
| `build-failed` | 세 번째 포트 빌드도 실패했거나 빌드가 돌지 못했다. 되돌렸다. `convert_port_build` 의 `log` 경로를 본다 |
| `build-unclear` | 이 단계가 쓰지 않은 파일이나 파일 없는 곳의 오류라 어느 클래스 탓인지 정할 수 없었다. 되돌렸다. 빌드 로그의 첫 오류를 본다 |
| `apply-failed` | 계획을 쓰지 못했거나 as-is 보기를 되돌리지 못해 되돌렸다 |
| `commit-failed` | 커밋을 만들지 못해 되돌렸다 |
| `rollback-failed` | 되돌린 뒤에도 트리가 깨끗하지 않다(`unconfirmed`). 인계 첫 줄의 커밋으로 트리를 확인한다 |

`port_left` 의 `why`(클래스마다):

| 코드 | 뜻 | 할 일 |
|---|---|---|
| `blocked` | LLM 이 거절했다(메모에 이유). 다시 묻지 않는다 | 메모의 동작을 사람이 옮긴다 |
| `no-answer` | 쓸 만한 답이 없었거나 클라이언트 오류. 다시 묻지 않는다 | 게이트웨이 상태를 보고 다시 실행한다 |
| `invalid-answer` | 두 번 다 형식이 틀렸거나, 파일을 넣을 수 없었거나, 가림 토큰이 들어 있었다 | 메모를 본다 |
| `still-uses-framework` | 두 번 물어도 프레임워크나 남긴 클래스를 가리켰다 | 메모의 타입을 사람이 바꾼다 |
| `bean-mismatch` | Bean 정의가 부르는 멤버가 없어졌다 | 메모의 멤버를 살려서 옮긴다 |
| `needs-left-class` | 가리키는 다른 후보가 옮겨지지 않았다(메모에 그 클래스) | 그 클래스부터 해결한다 |
| `build-failed` | 고친 답도 컴파일되지 않았다 | `convert_port_build` 의 `log` 를 본다 |
| `collision` | 결과에 같은 경로의 파일이 이미 있어서 뺐다 | 결과의 그 파일을 확인한다 |
| `not-asked-cap`, `not-asked-size` | 상한(`convert.port_max_classes`, `convert.port_max_source_kb`)을 넘었다 | 상한을 올리거나 직접 옮긴다 |
| `not-asked-unreadable` | 소스를 읽을 수 없거나 비밀 값 검사를 끝내지 못했다 | 직접 옮긴다 |
| `not-asked-masked` | 소스에 LLM 에 보내지 않는 값(주소 안의 비밀번호 등)이 있다 | 직접 옮기고 그 값은 설정이나 비밀 값 저장소로 뺀다 |
| `not-asked-budget`, `not-asked-time` | LLM 예산이나 시간이 남지 않았다 | 예산을 늘려 다시 실행한다 |
| `rolled-back` | 받아들였지만 단계 전체를 되돌렸다 | `port_reason` 값을 본다 |

## 9. 설정 키

| 키 | 기본 | 뜻 |
|---|---|---|
| `convert.port` | `true` | 이 단계를 켠다. 값이 `false` 일 때(또는 `convert.carry_own: false` 일 때) 트리, 보고서 둘, `report.json`(실행 id 와 시간 빼고), `convert/carry.json`, 저널이 이 단계가 없던 실행과 바이트까지 같다 |
| `convert.port_max_classes` | `30` | 한 실행에서 묻는 클래스 수. 1 이상(더 작은 값은 설정을 읽을 때 거절한다) |
| `convert.port_max_source_kb` | `64` | 이보다 큰 소스 파일은 묻지 않는다. 1 이상 |
| `convert.port_bodies` | `true` | 클래스가 쓰는 프레임워크 멤버의 본문을 질문에 넣는다. `false` 면 시그니처와 상수 값만 보낸다 |
| `convert.port_bodies_max_kb` | `24` | 본문 절의 크기 상한(KB). 1 부터 256 |

설명은 `config/default.yml` 의 `convert` 절 주석에 한국어로 있다.

## 10. 알려진 한계

- 결과를 띄우지 않는다. 다시 쓴 클래스는 컴파일되고 Bean 멤버를 지키지만, 프레임워크가 해 주던 동작과 같은지는 담당자가
  확인한다. 되살린 Bean 이나 새로 들어온 클래스 때문에, 이 단계 없이는 뜨던 결과가 뜨지 않을 수 있다.
- 전환 커밋 뒤에 바뀐 Bean 설정 파일은 다시 쓰지 않는다(`bean:not-restored`). 클래스는 결과에 있어도 Bean 은 빠진다.
- 옮길 수 있게 된 다른 클래스는 레시피를 거치지 않았다. javax 이름만 바꾸고, 그래도 컴파일되지 않으면 LLM 에 한 번 묻는다.
- 가림이 잡는 모양은 주소 안의 비밀번호, 주소의 `password=` 같은 매개변수, Oracle thin 주소의 비밀번호다(그런 소스는
  `not-asked-masked`). Java 파일에서 비밀처럼 보이는 이름에 넣은 문자열(`String password = "…"`)은 가리지 않고 보낸다.
- 다시 쓴 클래스가 프레임워크 타입 이름을 이어 붙인 문자열이나 properties 값으로만 쓰면 보이지 않는다. 빌드는 통과하고 그
  이름을 읽을 때 실패한다.
- Bean 검사는 이름과 매개변수 수만 본다. 매개변수 타입, 원본도 라이브러리 부모에서 받던 멤버, SpEL, 어노테이션 연결, 다시 쓰지
  않은 자식 클래스의 정의가 부모에서 받는 init / destroy / lookup 메서드는 안 본다.
  쓰지 않는 생성자도 남아야 해서, 그 생성자를 static factory 로 바꾼 답은 받지 않는다.
- 도우미 타입의 단순 이름이 같은 패키지 다른 클래스가 와일드카드 import(또는 `java.lang`)로 쓰는 타입을 가리면, 이 단계가
  쓰지 않은 파일에서 빌드가 실패해 단계를 되돌린다(`build-unclear`).
- 프레임워크 패키지 아래의, 끝 부분이 대문자로 시작하는 점 이름과 똑같은 문자열은 그런 타입이 없어도 프레임워크 타입으로
  보고 답을 받지 않는다.
- 레시피가 옮긴 Bean 설정 파일 안의 `javax` 클래스 이름을 바꾸면(예: `javax.validation.Validation`) 그 파일이 전환
  커밋과 달라져 Bean 은 하나도 되살리지 않는다.
- 시그니처와 멤버 본문은 디스크의 jar 파일에서만 읽는다. 본문을 줘도 동작이 같다는 보장은 아니다.
- 되돌린 뒤 확인 빌드가 돌지 않았거나 통과하지 않았으면 디스크의 산출물은 마지막 포트 빌드의 것이다.
- 전환 커밋과 실행 끝 사이에 파드가 죽으면 `convert/asis/` 폴더가 실행 폴더에 남는다.
- 전환이 남긴 클래스의 호출부용 생성 코드, 클래스가 스스로 읽는 classpath 자원, `web.xml` 등록은 다루지 않는다.

## 11. 실행 확인하는 법 (픽스처 값)

픽스처 `fixtures/projects/fw-convert-port` 의 실측 값이다.

| 볼 곳 | 값 |
|---|---|
| 결과 줄 | `exit=0 build=ok … llm=8`(구조 검토 1번, 이 단계 7번) |
| 저널 `convert_port_try` | MaskingService 1 `taken` / AuditBridge 1 `blocked` / InvoiceNumberer 1 `taken` / StatusReporter 1 `refused`(`still-uses-framework`), 2 `taken` / LoginCheckHook 1 `taken` / `port1` 실패 뒤 InvoiceNumberer 2 `taken`. FileDropClient 줄은 없다 |
| 저널 `convert_port_build` | `port1` 실패(오류 1개, 다시 쓴 InvoiceNumberer 의 없는 메서드), `port2` 통과 |
| 저널 `convert_port` | status `applied`, counts candidates 6, asked 5, ported 4, unlocked 1, left 2, builds 2, llm_calls 7, beans 5, context_files 1, helpers 1, renamed 1, adapted 0 |
| `convert/carry.json` | `port` 키에 위와 같은 상태와 개수, `ported` 행 5개(4개 `ported`, MaskedUserResolver `renamed`, 모두 `source` 있음), `left` 행 2개(AuditBridge `blocked`, FileDropClient `not-asked-masked`) |
| 실행 폴더 | `convert/port`, `convert/asis` 폴더 없음. 가린 비밀번호는 보고서, `report.json`, 저널, `convert/carry.json`, 로그에 없다 |
| 보고서 | 절 「프레임워크를 쓰던 클래스를 옮겨 쓴 결과」, 묶음 「보내면 안 되는 값이 있어 맡기지 않은 클래스」, 인계 줄 `… 4 class(es) … and 1 more were brought into deskApp-boot; …` |

## 12. 옮기기의 두 알림 행 (결과에 있는 클래스)

옮기기 자체가 남기는 행 두 가지다. 결과에 있는 클래스라 옮기지 않은 개수에 들지 않는다.

| 행 | 뜻 | 할 일 |
|---|---|---|
| `class:not-scanned` | 등록 어노테이션이 붙은 클래스를 옮겼지만 옮긴 component-scan 도 생성한 애플리케이션의 스캔도 닿지 않고 Bean 정의도 없다 | 필요하면 스캔을 더하거나 Bean 으로 정의한다 |
| `class:registered-twice` | 생성한 애플리케이션의 스캔이 등록하는 클래스를 옮긴 Bean 설정 파일도 다른 이름으로 정의한다(행의 `ref`). Bean 이 둘이라 타입으로 주입받는 곳이 있으면 시작이 멈춘다 | 어노테이션이나 그 정의 가운데 하나를 지운다 |

스캔 이름은 등록 어노테이션 값이 문자열 하나일 때(없으면 기본 이름)만 안다. 상수, 이어 붙인 문자열, 어노테이션 두 개면
행이 없다. 같은 이름의 정의, `abstract` 정의, `factory-bean` 정의는 세지 않고, `<beans profile>` 안의 정의는 센다. 두 행은
포트를 꺼도 나온다. 한국어 보고서는 `registered-twice` 묶음을 확인 항목 맨 앞에 둔다. 픽스처
`fixtures/projects/fw-convert-beans` 에 둘 다 있다: AuditTrail `not-scanned`, ShopClock `registered-twice`(Bean 은
`shopClock`, `clock` 둘, 타입 주입이 없어 시작한다).

## 13. 증상별로 볼 곳

| 증상 | 먼저 볼 것 | 보통 원인 |
|---|---|---|
| 남긴 클래스가 있는데 절이 없다 | 저널의 `convert_port` 줄, 2절 표 | 흔적 없는 이유 |
| `port_status: rolled-back` | `port_reason`, 저널 `convert_port_build` | `build-unclear`(다른 파일의 컴파일 오류), `build-failed`(세 번째 실패), 멈춤 |
| 클래스는 들어왔는데 Bean 이 없다 | `own_left` 의 `bean:not-restored` | 레시피나 수정 루프가 그 설정 파일을 바꿨다 |
| 시작할 때 Bean 오류 | 「프레임워크를 쓰던 클래스를 옮겨 쓴 결과」, LLM 의 가정 | 되살린 Bean 이 참조하는 것이 결과에 없다 |
| `convert-port-unconfirmed` | 인계 첫 줄의 커밋 | 되돌리기 뒤 트리가 깨끗하지 않았다 |
| 구분자나 기본값이 원본과 다르다 | 보고서의 「보여 주지 못한 프레임워크 멤버」 줄, 로그 `framework jars on disk=` | 본문이 상한을 넘었거나 jar 가 디스크에 없다 |

## 14. 고칠 자리

| 바꾸려는 것 | 파일 |
|---|---|
| 게이트, 자리, as-is 보기를 남기고 지우는 규칙 | `sbmig/loop/orchestrator.py`(`_convert_port`, `step_finish`) |
| 단계의 순서, 바퀴, 빌드, 되돌리기 | `sbmig/loop/port_step.py` |
| 후보, 넣기 규칙, 검사, 계획, 적용, 오류 탓하기 | `sbmig/fwconvert/port.py`, 다시 계산은 `sbmig/fwconvert/pipeline.py` |
| 프롬프트, 답 형식, 가림 | `sbmig/port/ask.py`, 시그니처는 `sbmig/port/signatures.py`, 멤버 본문은 `sbmig/port/members.py` |
| 기록, `convert/carry.json` 의 `port` 키 | `sbmig/loop/convert.py` |
| 보고서 절 | `sbmig/report/guide_ko.py`, `sbmig/report/markdown.py`(둘 다 고친다), 인계 줄 한국어는 `sbmig/report/i18n.py` |

픽스처는 `fixtures/projects/fw-convert-port`(아홉 가지 모양, 재생 답 7개, 그 README 의 표), 비교용은 `fixtures/projects/fw-convert-beans`
(`convert: {port: false}`). 규칙을 바꾸면 `docs/FW-CONVERT.md` 3.9 를 같이 고친다.

## 확인하는 법

```
grep -n "REASONS\|LEFT_WHYS\|def run_port" sbmig/loop/port_step.py   # 이유 코드와 단계 순서
grep -n "jars on disk" sbmig/loop/port_step.py   # jar 로그 줄
grep -n "convert_port" sbmig/loop/*.py   # 저널 이벤트
```
