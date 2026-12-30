# 웹 화면의 회사 SSO 로그인 (`SBMIG_SSO_*`)

> 다루는 것: 웹 화면과 API 를 회사 SSO 에 로그인한 사람만 쓰게 하는 기능. 켜는 법과 끄는 법, 설정 값, 브라우저가 지나는 길(`/valid`), 서버끼리 하는 세션 확인(validcheck)과 그 판정, 대조 확인, 판정 기억, 요청자 화면과 운영자 로그, `sbmig sso-probe`, 로그인한 사람마다 자기 실행만 보이게 하는 등록자 기록, 알려진 한계.
> 언제 읽나: 웹 파드가 `SSO_CONFIG_INVALID` 로 뜨지 않을 때, 로그인 화면과 이 화면 사이를 오갈 때, 요청자가 「SSO 서버에 연결하지 못했습니다」 같은 화면을 볼 때, 로그의 `sso return:` 줄을 읽을 때.
> 함께 읽을 파일: [09-deploy-and-ops.md](09-deploy-and-ops.md)(배포와 운영), [03-run-debug-and-logs.md](03-run-debug-and-logs.md)

코드는 `sbmig/web/sso.py`(설정, SSO 서버 호출, 판정, 미들웨어)와 `sbmig/web/app.py` 의 `create_app`(연결), 명령은 `sbmig/cli.py` 의
`sso-probe`, 테스트는 `tests/web/test_sso.py` 다. 운영자 설명은 `deploy/README.md` §2 "SSO 로그인", 변수 표는 `deploy/ENV.md` §2.

## 1. 켜고 끄기

- `SBMIG_SSO_BASE_URL`, `SBMIG_SSO_VALID_PATH`, `SBMIG_SSO_LOGIN_PATH`, `SBMIG_SSO_REDIRECT_URL` 중 하나라도 값이 있으면 켜진다.
  모두 비었으면 꺼진 것이고, 그때는 예전과 한 바이트도 다르지 않다(토큰, 열린 모드, 루프백 규칙 그대로).
- 켜졌는데 필수 값이 빠졌거나, 값에 `CHANGE_ME` 가 남았거나, 주소가 http/https 가 아니면 웹 서버가 뜨지 않는다.
  `create_app` 이 `SsoConfigError` 를 던지고, `sbmig serve` 는 그 한 문장을 찍고 종료 코드 2 로 끝난다.
  문장은 `SSO_CONFIG_INVALID: SSO sign-on is switched on (…) but missing …; still CHANGE_ME in …: fill these keys, or remove every SBMIG_SSO_* line to switch SSO off`
  모양이고 키 이름만 있다(값, 호스트는 없다).
- 배포 매니페스트(`deploy/k8s/20-configmap.yaml`)는 `CHANGE_ME_…` 자리표시를 넣은 채로 나간다. 채우기 전에는 웹 파드가 뜨지 않는다.
  끄려면 `SBMIG_SSO_` 줄을 모두 지우고 웹 파드를 재시작한다.
- 웹 파드만 읽는다. Job 파드(81 틀)에는 줄이 없고 환경 변수 대조(`sbmig/web/contract.py` 의 env pin)의 대상도 아니다.

| 변수 | 필수 | 뜻 |
|---|---|---|
| `SBMIG_SSO_BASE_URL` | 예 | SSO 서버 기본 주소(http/https) |
| `SBMIG_SSO_VALID_PATH` | 예 | 기본 주소 뒤에 붙는 validcheck 경로 |
| `SBMIG_SSO_LOGIN_PATH` | `REDIRECT_URL` 이 없으면 예 | 브라우저를 보낼 로그인 경로(경로만. `?redir_url=` 은 코드가 붙인다). logincheck(`sso-probe --login`)도 이 경로 |
| `SBMIG_SSO_REDIRECT_URL` | `LOGIN_PATH` 가 없으면 예 | 로그인 화면이 기본 주소 + `LOGIN_PATH` 가 아닐 때 적는 전체 주소 |
| `SBMIG_SSO_COOKIE` | 예 | SSO 세션 쿠키 이름(회사 값, 코드에 기본값 없음) |
| `SBMIG_SSO_RETURN_URL` | 아니오 | `redir_url=` 에 싣는 우리 `/valid` 주소. 없으면 `<scheme>://<Host>/valid` |
| `SBMIG_SSO_TOKEN_FIELD` | 아니오 | `/valid` 에서 세션 값을 싣는 폼 필드와 쿼리 파라미터 이름. 기본은 `SBMIG_SSO_COOKIE` 의 값. `[A-Za-z0-9_.-]` 1~64 자 |
| `SBMIG_SSO_REDIR_PARAM` | 아니오 | 기본 `redir_url` |
| `SBMIG_SSO_REJECT_WORD` | 아니오 | 기본 `Unauthenticated` |
| `SBMIG_SSO_RECHECK_SECONDS` | 아니오 | 기본 60. 통과 판정을 기억하는 초 |
| `SBMIG_SSO_SELF_CHECK` | 아니오 | `0` 이면 대조 확인을 끈다 |
| `SBMIG_SSO_CA_FILE` | 아니오 | https SSO 서버의 CA 묶음. 없으면 `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE`, `SSL_CERT_FILE` 순 |
| `SBMIG_SSO_PERSON_ITEM` | 아니오 | 기본 1. 로그인한 사람의 사용자 ID 가 validcheck 답의 몇 번째 항목인지(판정 항목 다음부터 센다, 1~99). 등록자 기록(8 절)이 켜졌을 때만 쓴다 |
| `SBMIG_SSO_NAME_ITEM` | 아니오 | 기본값 없음. 로그인한 사람의 이름이 validcheck 답의 몇 번째 항목인지(1~99, 세는 법은 위와 같다). 화면 왼쪽 아래의 이름 자리에만 쓴다. 적지 않거나 값이 틀리면 이름 없이 보이고 서버는 그대로 뜬다. 이름은 메모리에만 두고 본인 화면에만 보낸다. 로그에는 `sso user:` 줄 말고는 남기지 않는다 |
| `SBMIG_SSO_USER_FIELDS` | 아니오 | 운영자 로그의 `sso user:` 줄(6 절)에 남길 validcheck 답 항목. 없으면 첫 항목 뒤의 모든 항목을 번호로 남긴다. `<번호>=<이름>` 을 쉼표로 나열하면(예 `1=user_id,2=dept_name`) 그 항목만 그 이름으로 남긴다(번호 1~99, 이름 `[A-Za-z0-9_.-]` 1~40 자, 같은 번호나 이름(대소문자 무시) 두 번 안 됨, 32 개까지). `off` 면 줄을 남기지 않는다. 이것만으로는 SSO 가 켜지지 않는다 |

## 2. SSO 가 유일한 출입구다

켜면 `create_app` 이 미들웨어를 이렇게 둔다.

- `TokenGuard` 는 `token=None, open_network=True` 로 둔다. 토큰 검사는 하지 않고, 다른 사이트에서 온 상태 변경 요청을 403 으로 거절하는 검사만 남는다.
- `SsoGuard` 는 그 바깥에 둔다(Starlette 은 나중에 더한 미들웨어를 바깥에 놓는다). 모든 요청이 먼저 여기를 지난다.
- `SBMIG_WEB_TOKEN`, `SBMIG_WEB_OPEN` 은 접근에 쓰지 않는다. 설정되어 있으면 시작 로그에 한 줄 남긴다. Bearer 토큰만으로는 들어오지 못한다.
- 이 PC(루프백)에서 온 요청도 예외가 아니다.
- 준비 줄의 접근 문구는 `access by company SSO sign-on (SBMIG_SSO_*)` 이다.

## 3. 브라우저가 지나는 길

1. 세션 없이 화면(`/`, `/index.html`, `/classic`, `/admin` 의 GET)을 열면 303 으로 로그인 주소에 보낸다.
   주소는 로그인 주소(기본 주소 + `LOGIN_PATH`. `REDIRECT_URL` 이 있으면 그 값) + `?`(이미 `?` 가 있으면 `&`) + `redir_url=<인코딩한 돌아올 주소>` 다. 이미 남은 `sbmig_sso` 쿠키는 지운다.
2. SSO 는 로그인 뒤 브라우저를 `/valid` 로 돌려보낸다. 회사 SSO 는 `application/x-www-form-urlencoded` 폼 POST 로 보낸다(GET 도 받는다).
   `/valid` 는 `SsoGuard` 가 직접 처리하고 앱이나 다른 사이트 검사에 가지 않는다.
   후보는 브라우저의 SSO 쿠키, `SBMIG_SSO_TOKEN_FIELD` 이름(기본은 쿠키 이름)의 폼 필드, 같은 이름의 쿼리 파라미터 순이다(쓸 수 있는
   서로 다른 값만). 이 순서로 하나씩 확인해 처음 통과한 것을 쓴다. 그래서 브라우저에 지난 세션 쿠키가 남아 있어도 폼의 새 값으로 들어온다.
   통과한 것이 없고 그중 확인할 수 없음이 있었으면 503 이다. 같은 이름이 여러 번 오면 처음 값을 쓴다. `charset=UTF-8` 같은 Content-Type 파라미터는 무시한다. 폼이 아닌 본문(다른 Content-Type,
   64 KiB 초과, UTF-8 이 아님)은 세션이 없는 것으로 보고 `sso return:` 줄에 그대로 남긴다.
3. 판정이 통과면 303 으로 `/?sso=ok` 에 보낸다. 통과한 값이 SSO 쿠키가 아니라 폼이나 쿼리에서 왔으면 우리 쿠키 `sbmig_sso`(HttpOnly, Path=/, SameSite=Lax,
   세션 쿠키, `RETURN_URL` 이 https 거나 요청이 https 면 `Secure`)를 남긴다.
4. 거절이거나 세션이 없으면 다시 로그인 주소로 보낸다. 같은 클라이언트가 60 초 안에 세 번째 실패하면 보내지 않고 403 안내 화면을 보인다
   (SSO 와 이 화면 사이에 끝없는 이동이 생기지 않게).
5. 그 밖의 요청은 SSO 쿠키, 그다음 `sbmig_sso` 를 확인한다. 하나라도 통과면 앱으로 넘긴다.
   - 통과한 화면 요청(화면 주소의 GET)에 `sso=ok` 가 있으면 앱으로 넘기지 않고 그 파라미터만 뺀 같은 주소로 303 보낸다(`/?sso=ok` 는 `/`,
     `/admin?sso=ok&x=1` 은 `/admin?x=1`). 주소창에 표시가 남아 있으면 세션이 끝난 뒤 다시 읽을 때 로그인 대신 403 안내가 나오기 때문이다. API 주소는 그대로 넘긴다.
   - 확인할 수 없음(SSO 서버 문제)이 있었으면 503: 화면은 한국어 안내, API 는 JSON `{"error": …, "sso": true}`.
   - 화면 요청인데 쿼리에 `sso=ok` 가 있으면(방금 돌아왔는데 브라우저가 세션을 보내지 않음) 403 안내 화면, 이동하지 않는다.
   - 다른 화면 요청은 1 처럼 로그인 주소로 보낸다. API 는 401 JSON `{"error": "SSO sign-on required: …", "sso": true}`.
   - 웹소켓은 1008 로 닫는다. SSE 는 순수 ASGI 라 그대로 흐른다.
6. 이동하는 곳은 설정한 로그인 주소, `/?sso=ok`, 그리고 표시를 뺀 같은 화면 주소(경로는 화면 주소 목록의 값)뿐이다. 요청에서 온 값이 다른 호스트로 보내지 않는다.
7. 페이지(`index.html`, `admin.html`)는 `fetch` 를 한 번 감싼다. 401 의 JSON 에 `sso: true` 가 있으면 `location.assign('/')` 로 다시 로그인하게 한다(10 초에 한 번까지).

`SBMIG_SSO_RETURN_URL` 이 없으면 돌아올 주소를 요청의 `Host` 로 만든다. `Host` 에 `[A-Za-z0-9.:-[]]` 밖의 문자가 있으면 400 안내 화면이다.

## 4. validcheck 와 판정

- 요청: `POST <BASE_URL>/<VALID_PATH>`, 헤더 `Content-Type: application/x-www-form-urlencoded` 와 `Cookie: <쿠키 이름>=<세션 값>`,
  시간 제한 connect 2 초 · read 4 초 · write 4 초 · pool 2 초, 리다이렉트를 따라가지 않는다, 본문은 64 KiB 까지만 읽는다.
  TLS 검증은 항상 켠다. 프록시는 httpx 기본대로 환경 변수를 따른다. 답의 Set-Cookie 는 저장하지 않는다.
- logincheck 는 같은 함수(`SsoClient._post`)에 `LOGIN_PATH` 를 준 것이다.
- 판정
  - **통과**: 상태 200, 첫 쉼표 항목(BOM 과 공백 제거)이 비지 않았고, 거절 단어가 아니고(대소문자 무시), `<` 로 시작하지 않는다.
  - **거절**: 첫 항목이 거절 단어다.
  - **확인할 수 없음**: 그 밖의 모든 답(다른 상태 코드, 빈 본문, HTML, 연결 실패, 시간 초과).
- 판정에는 첫 항목만 쓴다. 두 번째 항목부터는 판정에 쓰지 않는다(운영자 로그의 `sso user:` 줄에 남길 때만 읽는다).
- 세션 값은 모든 문자가 RFC 6265 쿠키 문자이고 길이가 1~4096 일 때만 쓴다. 아니면 없는 것으로 보고 보내지 않는다(`;`, 줄바꿈이 든 값 포함).

## 5. 대조 확인과 판정 기억

- **대조 확인**: 프로세스마다 처음 통과 판정을 믿기 전에 임의 값(`secrets.token_urlsafe(24)`)으로 validcheck 를 한 번 부른다.
  그 답이 거절이 아니면 그 경로는 세션을 구분하지 못한다(경로가 틀렸거나 무엇에든 200 을 주는 페이지). 그동안 모든 판정은
  확인할 수 없음(503)이고, 30 초에 한 번까지 다시 확인한다. 로그는 `sso self-check passed` 또는 `sso self-check FAILED`.
  `SBMIG_SSO_SELF_CHECK=0` 이면 하지 않는다.
- **기억**: 세션 값의 sha256 으로 기억한다. 통과는 `RECHECK_SECONDS` 동안, 거절은 그것과 10 초 중 짧은 동안, 확인할 수 없음은 기억하지 않는다.
  최대 10,000 개. 같은 세션 값으로 동시에 온 요청은 SSO 서버에 한 번만 묻는다. 기억이 끝나면 다시 묻기 때문에, 로그아웃한 세션은 그 뒤에 거절된다.

## 6. 요청자 화면과 운영자 로그

요청자 화면은 고정 문장이고 요청에서 온 값, 설정 이름, 서버 경로, 예외 문장을 넣지 않는다. 각 화면에 「다시 시도」(`/`) 링크가 있다.

| 상태 | 제목 | 할 일 |
|---|---|---|
| 503 | SSO 서버에 연결하지 못했습니다 | 잠시 뒤에 다시 시도해 주시기 바랍니다. |
| 403 | SSO 로그인을 확인하지 못했습니다 | 1분 정도 기다린 뒤 다시 시도해 주시기 바랍니다. |
| 403 | 브라우저에 로그인 정보가 저장되지 않았습니다 | 브라우저의 쿠키 차단 설정을 확인한 뒤 다시 시도해 주시기 바랍니다. |
| 400 | 요청 주소를 확인하지 못했습니다 | 주소창에 이 화면의 주소를 다시 입력해 주시기 바랍니다. |

운영자 로그(영어, 로거 `sbmig.web.sso`). 세션 값은 어느 줄에도 없다.

- `sso return: method=POST content_type=form cookie=absent form=[EXAMPLE-SESSION-ID] query=[]`: `/valid` 로 돌아올 때마다.
  `content_type` 은 `form`, `other`(다른 Content-Type), `none`(헤더 없음)이고, 64 KiB 를 넘거나 UTF-8 이 아닌 폼은 줄 끝에 `(… ignored)` 가 붙는다. SSO 가 세션을 도메인 쿠키로
  주는지(`cookie=present`), 폼이나 쿼리로 주는지가 여기서 보인다. 이름은 `[A-Za-z0-9_.-]` 로 바꾸고 20 개, 40 자까지. `cookie=unusable` 은
  쿠키는 왔지만 쓸 수 없는 값이다.
- `sso return: session from form, verdict valid (candidates: 2)`: 통과한 값이 어디서 왔는지(없으면 `none`), 판정, 확인한 후보 수.
- `sso: sign-on could not be checked (status=502)` 같은 줄: 확인할 수 없음의 이유(30 초에 한 번까지).
- uvicorn 접근 로그의 `/valid?…` 는 쿼리를 `<hidden>` 으로 가린다(세션 값이 쿼리로 올 수 있다).
- `sso user: 1=kim01, 2=E0000001, 3=개발1팀 (answer items: 4)`: 로그인한 사람의 validcheck 답 항목이다.
  최종 판정이 통과(대조 확인까지 통과)인 세션 값마다 프로세스에서 한 번만 남는다. 기억이 끝나 다시 물어도 같은 세션 값이면 다시 남기지 않는다.
  `answer items` 는 답의 쉼표 항목 수(첫 항목 포함)다. 비어 있는 항목은 `(empty)` 다.
  - `SBMIG_SSO_USER_FIELDS` 가 없으면 첫 항목 뒤의 모든 항목을 번호로 남긴다. 앞에서부터 32 개까지이고, 더 있으면 끝이 `(answer items: 41, first 32 written)` 처럼 된다.
    첫 항목뿐인 답은 `sso user: (no items after the verdict) (answer items: 1)` 이다. `user_id=kim01` 처럼 제 이름을 달고 온 항목도 그대로 남겨서 서버가 보내는 이름이 보인다.
  - `<번호>=<이름>` 목록(예 `1=user_id,2=dept_name`)을 적으면 그 항목만 적은 순서대로 `sso user: user_id=kim01, dept_name=E0000001 (answer items: 4)` 처럼 남긴다.
    답에 그 번호의 항목이 없으면 `(absent)` 다. 항목이 `user_id=kim01` 이나 `user_id: kim01` 처럼 제 이름을 달고 오면 이름 부분을 떼고 값만 남긴다.
  - `off` 면 이 줄을 남기지 않는다.

  답의 글자는 UTF-8, 선언된 charset, CP949 순으로 읽는다. 선언된 charset 이 ISO-8859-1, ASCII, windows-1252 처럼 컨테이너가 스스로 붙이는 1바이트 charset 이면 건너뛴다(어떤 바이트든 읽혀서 한글이 깨진다).
  퍼센트 인코딩(`%EA%B0%9C…`)으로 온 항목은 풀어서 보여 준다. 풀린 바이트는 UTF-8, 그다음 CP949 로 읽고, 한 번만 푼다. `100%` 처럼 형식에 맞지 않거나 어느 쪽으로도 읽히지 않는 항목은 받은 그대로 보여 준다.
  줄바꿈과 제어 문자(인코딩을 푼 뒤의 것 포함)는 `?` 로 바꾸고 120 자를 넘는 값은 잘라 `…` 를 붙인다. 값이 세션 값이면(인코딩되어 왔어도) `(session value)` 로 쓴다.
  이 값들은 로그인한 사람의 개인정보다. 로그를 그에 맞게 다루고, 이 줄을 원하지 않는 곳에서는 `SBMIG_SSO_USER_FIELDS=off` 로 둔다.

## 7. `sbmig sso-probe`

웹 파드에서 `python -m sbmig.cli sso-probe` (`--login` 이면 logincheck 도). 출력 예:

```
sso settings: SBMIG_SSO_BASE_URL=set (https) SBMIG_SSO_VALID_PATH=set SBMIG_SSO_LOGIN_PATH=unset … SBMIG_SSO_CA_FILE=unset
ca bundle: default
validcheck (random session value): status=200 fields=1 first field is the reject word: yes
negative control: PASS (verdict invalid)
```

설정은 `set` / `unset` 과 주소의 scheme 만 찍는다(호스트, 경로, 값은 찍지 않는다). 연결 실패는 `transport=timeout` 처럼
`timeout`, `dns`, `refused`, `tls-verify`, `other:<예외 클래스>` 만 찍는다. 종료 코드는 대조 확인 통과 0, 실패 1, SSO 설정이 없거나 틀리면 3.

## 8. 사람마다 자기 실행만 (등록자 기록)

SSO 로그인 위에서 동작한다. 누가 어느 실행을 올렸는지 웹 파드의 `db` 컨테이너(PostgreSQL, `127.0.0.1`)에 적고, 로그인한 사람에게는 자기가 올린 실행만 보인다. 관리자 페이지는 모든 실행을 본다.
운영자 설명(계정과 Secret 만들기, 끄는 법, 예전 실행 지우기, 백업)은 `deploy/README.md` §9, 변수 표는 `deploy/ENV.md` §11 이다.
코드는 `sbmig/web/registrants.py`(설정, DB 기록), `sbmig/web/registrant_guard.py`(실행 주소의 미들웨어), `sbmig/web/sso.py`(사용자 ID 읽기)다.

- **켜고 끄기**: 웹 파드의 `SBMIG_WEBDB_HOST` 에 값이 있으면 켜진다(배포 매니페스트 40 에는 켜진 채로 들어 있다). 나머지는 `SBMIG_WEBDB_PORT`, `SBMIG_WEBDB_NAME`,
  `SBMIG_WEBDB_USER`, `SBMIG_WEBDB_PASSWORD` 다. 켜졌는데 SSO 가 꺼져 있거나 값이 규칙에 맞지 않으면 웹 서버가 `WEBDB_CONFIG_INVALID: …` 로 뜨지 않는다.
  `SBMIG_WEBDB_HOST` 가 없으면 등록자 기록은 없다. 로그인한 모든 사람이 모든 실행을 보고, 답에 `person` 이 없고, DB 드라이버를 읽지도 않는다.
  이 기능이 없는 옛 이미지도 이 값들을 읽지 않으므로 같은 모습이다. 켜진 웹 파드는 시작 로그에 `registrants:` 줄을 남기므로, 그 줄이 없으면 꺼진 것이다.
- **사람**: 세션을 통과시킨 validcheck 답에서 `SBMIG_SSO_PERSON_ITEM` 번째 항목(기본 1)을 4 절의 판정과 같은 방식으로 읽는다. 앞뒤 공백과 BOM 만 떼고,
  자르거나 가리거나 인코딩을 풀지 않는다. 비었거나, 128 자를 넘거나, 제어 문자 같은 쓸 수 없는 글자가 있거나, 세션 값이 들어 있으면 사람이 없는 것으로 본다.
  사람은 판정과 함께 기억한다(5 절과 같은 시간). 그래서 기억된 세션은 SSO 서버에 다시 묻지 않는다.
- **사람이 없을 때**: 화면은 「로그인한 사용자를 확인하지 못했습니다」 「관리자에게 문의해 주시기 바랍니다.」(403), API 는 403 JSON
  `{"error": "the SSO answer does not name the signed-on person", "code": "no_person", "sso": true}` 다. 로그에는 세션마다 한 번 WARNING 이 남는다.
  답의 항목 수, 찾은 번호, 어긴 규칙만 있고 값은 없다. 번호가 틀렸다면 6 절의 `sso user:` 줄에서 사용자 ID 가 몇 번째인지 보고 `SBMIG_SSO_PERSON_ITEM` 을 고친다.
- **지키는 주소**: `/api/runs/<id>…` 와 `/api/remediations/<id>…`(정확히 `/api/remediations/readiness` 는 빼고). 그 사람이 등록하지 않은 id 는 남의 것이든,
  기록이 없든, 없는 실행이든 모두 같은 404 `{"error": "unknown run"}`(`Cache-Control: no-store`)이고 앱까지 가지 않는다. 목록(`GET /api/runs`,
  `GET /api/remediations`)은 그 사람의 실행만으로 만들고, 실행 목록의 답에는 `person` 이 붙는다. 이전 화면(`/classic`)은 목록 위에 「<사용자 ID> 님이 등록한 프로젝트만 보입니다.」를 보인다.
  메인 화면에서는 관리자도 자기 실행만 본다. 관리자 페이지(`/admin/api/…`)는 지키지 않으며 모든 실행과 등록자 칸을 보인다(기록이 없으면 `-`, 단독 조치는 그 표의 줄이 아니다).
  켜져 있는 동안 스레드 덤프 `GET /api/threads` 는 403 이다. 대신 `kubectl -n agent exec deploy/sbmig -- sh -c 'kill -USR1 1'`(이미지에 `kill` 프로그램이
  없어 셸을 거친다. `-c` 가 없으면 파드 주석으로 `agent` 컨테이너에 가고, 서버가 그 컨테이너의 PID 1)을 보내면 로그에 `thread dump written to out/threads-<시각>.txt …` 가 남는다(컨테이너 안 `/app/out`; 못 쓰면 덤프가 로그에 나온다).
- **업로드**: 실행 id 를 잡은 직후, 이관을 시작하기 전에 등록자를 적는다. 적지 못하면 잡은 폴더를 지우고 아무것도 시작하지 않는다(503).
- **DB 에 물을 수 없을 때**: 목록과 새 업로드는 503 `registry_unavailable` 이고, 화면은 「등록자 정보를 확인하지 못했습니다. 잠시 뒤에 다시 시도해
  주시기 바랍니다.」를 보인다. 모든 실행을 보여 주는 쪽으로 물러서는 일은 없다. 웹 파드는 이미 물어본 실행의 등록자를 기억하므로, 이미 열어 둔 실행 화면은
  그 등록자에게 계속 보일 수 있다. 실패한 뒤 5 초 동안은 다시 접속하지 않고, DB 가 돌아오면 같은 웹 파드가 5 초쯤 뒤부터 다시 답한다(재시작 없이).
  관리자 페이지의 사용량은 그대로 보이고 등록자 칸만 비며 「등록자 정보를 읽지 못했습니다.」가 붙는다.
- **표를 손으로 고쳤을 때**: 기억해 둔 등록자는 웹 파드를 재시작할 때까지 그대로 쓰인다. 표의 줄을 손으로 지우거나 바꾼 뒤에는 웹 파드를 재시작한다.
- **기록에 남는 곳**: 사용자 ID 는 개인정보다. DB 의 표, 관리자 페이지, 그 사람 자신의 화면에 있다. 웹 파드 로그에는 6 절의 `sso user:` 줄(SSO 답의 항목)에만
  있고 `SBMIG_SSO_USER_FIELDS=off` 면 그것도 없다. 등록자 기록은 로그 줄, 실행 폴더, 저널, 보고서에 사용자 ID 를 쓰지 않는다.
  DB 비밀번호는 로그, 예외 문장, `repr` 어디에도 나오지 않는다.
- **시작 로그**: 시작할 때 DB 가 답하기를 `START_WAIT_S`(45 초)까지 기다린다(같은 파드의 `db` 가 함께 뜨므로). 서버는 그 뒤에야 요청을 받아서, DB 가 늦으면 시작마다 최대 48 초쯤 화면이 열리지 않는다. 그 뒤에는 등록자 기록이 필요한 요청만 503 이다. 기다리기 시작하면
  `registrants: the database at … does not answer yet: waiting up to 45s` 한 줄. 결과는 `registrants: registry on (host …, port …, database …, role …, person = answer item 1)` 다음에 `registrants: ready`, 또는
  `registrants: cannot ask the registry at <주소>:<포트>/<DB> as <계정> (<예외 이름> <SQLSTATE>); requests that need it are refused for 5s` 와
  `registrants: not reachable at start (…)` 두 줄이다. DB 에 물을 수 없는 동안은 요청마다 `cannot ask the registry …` 가 또 남으므로, 마지막 줄이 아니라
  `registry on` 다음의 결과 줄을 본다(뒤의 `cannot ask` 줄도 "켜졌지만 지금 물을 수 없다" 는 뜻이다). SQLSTATE 가 없으면 `-` 로 찍힌다: `(InterfaceError -)` 는 DB 에 닿지 못한 것, `28P01` 은 비밀번호가 틀렸거나 계정이 없는 것이다(`kubectl -n agent exec deploy/sbmig -c db -- psql -U sbmig -d sbmig -c '\du sbmig_web'` 로 가린다. `deploy/README.md` §9).
  켰는데 SSO 가 꺼져 있으면 `sbmig serve` 가 시작 안내 줄 전에 `WEBDB_CONFIG_INVALID` 한 문장을 찍고 종료 코드 2 로 끝나며, 파드는 다시 뜨기를 되풀이한다.
- **켜기 전의 실행**: 등록자 기록이 없어서 켠 뒤에는 아무의 목록에도 나오지 않는다. 관리자 페이지에는 보인다. 옮겨 적는 기능은 없다.

## 9. 알려진 한계

- 돌아오는 폼에서 세션 값을 싣는 필드 이름은 회사 값이다(`SBMIG_SSO_TOKEN_FIELD`, 기본은 쿠키 이름). `sso return:` 줄의 `form=[…]` 에서 실제 이름을 확인한다.
- 실패 횟수는 클라이언트 주소와 `X-Forwarded-For` 첫 값으로 센다. 앞단 프록시가 이 헤더를 주지 않으면 모든 사람이 한 주소로 보여, 1 분에 세 번의 실패가 모두에게 걸릴 수 있다.
- 앞단 프록시나 인그레스의 접근 로그는 sbmig 가 가릴 수 없다. 세션 값이 쿼리로 오면 그 로그에 남을 수 있다.
- 판정 기억과 실패 횟수는 프로세스 메모리에만 있다. 웹 파드를 재시작하면 처음부터 다시 묻는다.
