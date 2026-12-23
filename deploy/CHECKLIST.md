# 배포 점검표 — 두 이미지와 웹 파드 안의 PostgreSQL

위에서 아래로 한 번에 따라 하는 순서다. 까닭과 드문 경우는 `README.md` 의 절 번호로 가리킨다.
`kubectl` 명령은 클러스터를 다루는 리눅스 호스트의 bash 에서 친다. PC 에서 치는 것은 PowerShell 이라고 적었다.

## 0. 깔리는 것

| 무엇 | 값 |
|---|---|
| 파드 | 웹 파드 `sbmig` 하나와, 업로드마다 뜨는 빌드 Job 파드. DB 만의 파드는 없다 |
| 웹 파드의 컨테이너 | `agent`(웹 화면), `db`(PostgreSQL). 그 앞에 init 컨테이너 `db-dir` 이 잠깐 돌고 끝난다 |
| 웹 파드가 요청하는 양 | CPU 2, 메모리 8Gi. `db-dir` 은 이 값을 늘리지 않는다(README §8 "처음 띄우기") |
| PVC | `sbmig-data` 하나. DB 의 데이터도 이 볼륨의 `pgdata` 폴더에 있다(`agent` 에서 `/data/pgdata/main`) |
| 이미지 | 웹 이미지 `sbmig-web`, 빌드 이미지 `sbmig-build`. 태그는 같은 값 |
| Secret | 쓰던 것(`sbmig-llm`, `agent-kubeconfig`)에 `sbmig-db`, `sbmig-web-db` 둘이 더 있어야 한다 |

## 1. 채울 줄

저장소의 파일을 새로 받아 아래 줄을 채운다. 회사 사본에 따로 고친 줄이 있으면 옮겨 적는다. 줄 번호는 저장소의 파일 기준이다.

| 파일 | 줄 | 그 줄에 있는 것 | 넣을 값 |
|---|---|---|---|
| `k8s/40-deployment.yaml` | 58 | `image: CHANGE_ME_REGISTRY/sbmig-web:CHANGE_ME_TAG` | 웹 이미지의 전체 이름(`db-dir`) |
| `k8s/40-deployment.yaml` | 68 | `image: CHANGE_ME_REGISTRY/sbmig-web:CHANGE_ME_TAG` | 위와 같은 값(`agent`) |
| `k8s/40-deployment.yaml` | 144 | `image: CHANGE_ME_REGISTRY/sbmig-web:CHANGE_ME_TAG` | 위와 같은 값(`db`) |
| `k8s/40-deployment.yaml` | 196 | `secretName: agent-kubeconfig` | kubeconfig Secret 의 이름이 다를 때만 바꾼다 |
| `k8s/81-web-job.template.yaml` | 47 | `image: CHANGE_ME_REGISTRY/sbmig-build:CHANGE_ME_TAG` | 빌드 이미지의 전체 이름. 태그는 웹 이미지와 같다 |
| `k8s/20-configmap.yaml` | 76 | `SBMIG_SSO_BASE_URL` | SSO 서버 기본 주소 |
| `k8s/20-configmap.yaml` | 77 | `SBMIG_SSO_VALID_PATH` | 세션 확인 경로 |
| `k8s/20-configmap.yaml` | 78 | `SBMIG_SSO_LOGIN_PATH` | 로그인 경로 |
| `k8s/20-configmap.yaml` | 79 | `SBMIG_SSO_COOKIE` | SSO 세션 쿠키 이름 |
| `k8s/20-configmap.yaml` | 80 | `SBMIG_SSO_RETURN_URL` | 이 화면의 `/valid` 주소 |
| `k8s/20-configmap.yaml` | 81 | `SBMIG_SSO_TOKEN_FIELD` | 로그인 뒤 오는 폼의 토큰 필드 이름 |

* 40 의 세 `image:` 줄은 언제나 한 값이다. 한 줄만 다르면 `db` 나 `db-dir` 이 다른 이미지로 뜬다.
* 필요할 때만 주석을 푸는 줄: 40 의 36(서비스 계정), 37~38(hostAliases), 39(nodeSelector), 40(imagePullSecrets), 81 의 40~44(같은 뜻의 줄들).
  레지스트리가 pull 에 인증을 요구하면 40 과 81 의 `imagePullSecrets` 를 둘 다 푼다.
* **81 은 이미지 안에 들어간다.** 그래서 81 은 이미지를 빌드하는 체크아웃에서 먼저 채우고, 그다음에 2 절의 빌드를 한다.
* `k8s/10-storage.yaml` 에는 채울 줄이 없다. PVC `sbmig-data` 가 이미 있는 클러스터는 이 파일을 apply 하지 않는다.
* 20 의 그 밖의 값(LLM 게이트웨이 주소, `SBMIG_WEB_MODE`, `SBMIG_JOB_MAX_PARALLEL` 등)은 회사 사본의 값을 그대로 둔다.

채우지 않은 자리가 남았는지는 아래 한 줄로 본다. 주석이 아닌 줄이 하나라도 나오면 웹 파드가 뜨지 않는다. 첫 블록은 PC 의 PowerShell, 둘째 블록은 bash 다.

```powershell
Select-String -Path deploy\k8s\20-configmap.yaml,deploy\k8s\40-deployment.yaml,deploy\k8s\81-web-job.template.yaml -Pattern 'CHANGE_ME' | Where-Object { $_.Line -notmatch '^\s*#' }
```

```bash
grep -nH CHANGE_ME deploy/k8s/20-configmap.yaml deploy/k8s/40-deployment.yaml deploy/k8s/81-web-job.template.yaml | grep -vE '^[^:]+:[0-9]+:[[:space:]]*#'
```

## 2. 이미지 만들기 (PC, PowerShell)

두 이미지는 언제나 함께, 같은 체크아웃에서, 같은 인자로 만든다. 회사 레포의 루트에서 친다(README §1 "회사 레포 구조").
사내 미러나 프록시 인자를 쓰던 망이면 두 빌드에 같은 인자를 모두 붙인다(README §1 의 인자 표).

```powershell
Copy-Item deploy\docker\root.dockerignore.example .dockerignore
docker build --build-arg APP_DIR=src/migration-agent --build-arg DEPLOY_DIR=deploy --build-arg REQUIRE_CONFIG=artifacts.yml --build-arg SBMIG_IMAGE_VERSION=<표시할 값> -f deploy\docker\Dockerfile.web -t sbmig-web:<tag> .
docker build --build-arg APP_DIR=src/migration-agent --build-arg DEPLOY_DIR=deploy --build-arg REQUIRE_CONFIG=artifacts.yml --build-arg SBMIG_IMAGE_VERSION=<표시할 값> -f deploy\docker\Dockerfile.build -t sbmig-build:<tag> .
docker run --rm sbmig-web:<tag> python -m sbmig.cli version
docker run --rm sbmig-build:<tag> python -m sbmig.cli version
```

| 볼 것 | 맞는 결과 |
|---|---|
| 마지막 두 줄 | 둘 다 `sbmig 0.1.0+<12자>` 이고 **글자까지 같다**. 다르면 push 하지 않고 두 이미지를 다시 만든다 |
| `<표시할 값>` | 빌드할 때마다 달라지는 값을 두 빌드에 같게 넣는다(예: `$(git rev-parse --short HEAD)`). 올린 뒤 화면 맨 아래 줄의 「버전」이 이 값이면 새 이미지가 뜬 것이다(README §1) |
| 빌드가 `config/artifacts.yml is missing from the build context` 로 멈춤 | `src\migration-agent\config\artifacts.yml` 이 없다. 회사 설정 파일을 그 자리에 둔다 |
| 웹 이미지 빌드가 PostgreSQL 메이저를 말하며 멈춤 | 베이스 이미지가 주는 메이저가 기본값과 다르다. README §8 "새 메이저" |

그다음 두 이미지를 레지스트리에 올린다. 직접 push 하지 못하면 tar 로 넘긴다(README §1.1). 올라간 **전체 이름**을 1 절의 네 `image:` 줄에 넣는다. `k8s/80-build-job.template.yaml` 을 쓰는 곳은 그 파일의 `image:` 에도 빌드 이미지의 이름을 넣는다.

## 3. 올리는 순서와 각 줄이 찍는 것

이 절은 sbmig 이 이미 돌던 클러스터의 순서다. namespace `agent`, PVC `sbmig-data`, Secret `sbmig-llm`, kubeconfig Secret, Service `sbmig` 는 있는 것으로 본다.
sbmig 을 처음 까는 클러스터는 그것들을 먼저 만든다(README §3 "켜는 법"). PVC 는 `kubectl apply -f deploy/k8s/10-storage.yaml` 이고 `persistentvolumeclaim/sbmig-data created` 가 찍힌다. 없으면 웹 파드가 `Pending` 에 머문다.
DB 의 데이터가 이미 다른 자리에 있는 클러스터는 이 절보다 4 절을 먼저 읽는다.

```bash
kubectl -n agent create secret generic sbmig-db --from-literal=POSTGRES_PASSWORD='<DB 비밀번호>'
kubectl -n agent create secret generic sbmig-web-db --from-literal=PASSWORD='<웹 계정 비밀번호>'
kubectl apply -f deploy/k8s/20-configmap.yaml
kubectl apply -f deploy/k8s/40-deployment.yaml
kubectl -n agent rollout status deploy/sbmig --timeout=180s
kubectl -n agent get pods
kubectl -n agent logs deploy/sbmig -c db
kubectl -n agent exec deploy/sbmig -c db -- pg_isready -h 127.0.0.1 -U sbmig -d sbmig
kubectl -n agent logs deploy/sbmig | grep 'registrants:'
```

| 줄 | 찍혀야 하는 것 |
|---|---|
| Secret 두 줄 | `secret/sbmig-db created`, `secret/sbmig-web-db created`. `already exists` 면 그대로 둔다. 두 비밀번호는 서로 다른 값, 영문과 숫자로만 |
| 20 | 두 줄: `configmap/sbmig-config …`, `configmap/sbmig-env …`. 끝은 `configured` 이고 바뀐 것이 없으면 `unchanged` |
| 40 | `deployment.apps/sbmig configured`. 처음 까는 클러스터는 `created` |
| `rollout status` | `deployment "sbmig" successfully rolled out`. `error: timed out waiting for the condition` 이면 아래 첫 항목을 본다 |
| `get pods` | `sbmig-…` 파드가 `Init:0/1`, `1/2 Running` 을 지나 `2/2 Running` |
| `logs … -c db` | 처음이면 `run-postgres: first initialisation of /pgdata/main` 으로 시작하는 줄이 있고, 끝에 `database system is ready to accept connections` |
| `pg_isready` | `127.0.0.1:5432 - accepting connections` |
| `registrants:` | `registrants: registry on (…)` 다음 줄이 `registrants: ready` |

* **`rollout status` 가 `timed out` 으로 끝나도 틀린 명령이 아니다.** `db` 가 뜨지 못하는 동안에는 이 명령이 성공으로 끝나지 않는다. 바로 `get pods` 를 본다. `Init:0/1` 이나 `PodInitializing` 이면 아직 뜨는 중이다(이미지는 `Init:0/1` 동안 받는다). 그 상태가 이어지는 동안에는 같은 명령을 다시 친다. 그 밖의 상태면 5 절로 간다.
* **Secret 둘을 만들기 전에 40 을 apply 하지 않는다.** 옛 웹 파드가 먼저 내려가고 새 파드는 Secret 이 없어 뜨지 못한다(README §9 "켜는 순서").
* 화면은 DB 가 답하면 바로, 늦어도 웹 컨테이너가 시작하고 48 초쯤 뒤에 열린다.
* 데이터가 어디 있는지 보려면 `kubectl -n agent exec deploy/sbmig -- ls -ldn /data/pgdata /data/pgdata/main` 을 친다. 두 줄 모두 셋째 칸이 `1000` 이다. 다른 숫자면 NFS 가 uid 를 바꾸는 것이다(README §8 "뜨지 않을 때").

## 4. 전에 만든 것이 있을 때

먼저 무엇이 있는지 본다.

```bash
kubectl -n agent get statefulset,service,pvc | grep sbmig-db
```

| 나오는 것 | 뜻 | 할 일 |
|---|---|---|
| 아무것도 없다 | DB 를 처음 깐다 | 3 절 그대로 |
| `statefulset.apps/sbmig-db`, `service/sbmig-db`(`persistentvolumeclaim/sbmig-db` 도 함께 나온다) | DB 가 파드로 따로 떠 있다 | 그 데이터가 필요하면 README §8 "따로 뜨던 DB 파드에서 옮기기". 필요 없으면 아래 "버리고 새로" |
| `persistentvolumeclaim/sbmig-db` 한 줄만 | 웹 파드의 `db` 가 그 PVC 를 쓰고 있거나, PVC 만 만들어 두었다 | 그 데이터가 필요하면 README §8 "PVC `sbmig-db` 에서 옮기기". 필요 없으면 아래 "버리고 새로" |

**버리고 새로**(옛 DB 의 등록자 기록을 옮기지 않는다). 있는 것만 지운다. 없는 것은 `not found` 로 끝나고 그대로 두면 된다.

```bash
kubectl -n agent delete statefulset sbmig-db
kubectl -n agent get pods
kubectl -n agent delete service sbmig-db
```

`sbmig-db-0` 이 목록에서 없어진 뒤에 3 절을 한다. 새 웹 파드가 `2/2` 로 뜨고 `registrants: ready` 를 본 다음에 옛 PVC 를 지운다.

```bash
kubectl -n agent describe pvc sbmig-db | grep -i 'used by'
kubectl -n agent delete pvc sbmig-db
```

* `Used By` 가 `<none>` 일 때만 지운다. 파드 이름이 나오면 그 파드가 아직 그 PVC 를 쓰는 것이다(옛 40 이 떠 있다).
* 이 명령은 옛 데이터를 지운다. 되돌릴 수 없다.
* **같은 이름의 Secret `sbmig-db` 는 지우지 않는다.** 새 `db` 컨테이너가 읽는다.
* 등록자 기록 없이 올라와 있던 실행을 지우는 법은 README §9 "켜기 전에 올라온 실행" 이다.

## 5. 뜨지 않을 때

웹 파드가 `READY 1/2` 이고 STATUS 가 `Error` 와 `CrashLoopBackOff` 를 오갈 때는 `agent` 와 `db` 가운데 어느 쪽이 다시 뜨는지부터 가린다. `get pods` 의 한 줄은 두 경우가 똑같다.
`kubectl -n agent describe pod <파드 이름>` 의 `Containers:` 아래에서 컨테이너마다 `State` 와 `Restart Count` 를 본다. 숫자가 올라가는 쪽이 다시 뜨는 컨테이너다.

| 보이는 것 | 볼 곳 | 뜻과 할 일 |
|---|---|---|
| 파드가 `Pending` | `kubectl -n agent describe pod <파드 이름>` 의 Events, `kubectl -n agent get pvc sbmig-data` | Events 에 `Insufficient cpu` 나 `Insufficient memory` 가 있으면 웹 파드(CPU 2, 메모리 8Gi)가 들어갈 노드가 없는 것이다. PVC 가 `Bound` 가 아니면 저장소 문제다. 어느 쪽이든 그 줄을 인프라팀에 전달한다 |
| `CreateContainerConfigError` | `kubectl -n agent describe pod <파드 이름>` 의 Events | `secret "…" not found`. 그 Secret 을 만들면 파드가 스스로 다시 시도한다 |
| `Init:ErrImagePull`, `Init:ImagePullBackOff`(앞의 `Init:` 없이 나오기도 한다) | `kubectl -n agent describe pod <파드 이름>` 의 Events | `image:` 줄의 이름이나 태그가 틀렸거나 pull 인증이 필요하다(1 절) |
| `READY 1/2`, 다시 뜨는 쪽이 `agent` | `kubectl -n agent logs deploy/sbmig --previous` | `SSO_CONFIG_INVALID` 는 20 의 SSO 값이다. `the job template … still has the repository placeholder CHANGE_ME` 는 81 을 채우지 않은 채 이미지를 만든 것이다 |
| `READY 1/2`, 다시 뜨는 쪽이 `db` | `kubectl -n agent logs deploy/sbmig -c db --previous` | 마지막 줄들이 이유다. 화면은 열리고 목록과 업로드만 거절된다. 아래 두 줄이 흔하다 |
| `db` 로그에 `the parent folder of PGDATA …` | `kubectl -n agent logs deploy/sbmig -c db-dir`, `kubectl -n agent exec deploy/sbmig -- ls -ldn /data/pgdata` | `/data/pgdata` 가 없거나, 그 이름의 파일이 있거나, uid 1000 의 폴더가 아니다. `ls` 줄의 첫 글자가 `d` 면 폴더, `-` 면 파일이다. 두 출력을 인프라팀에 전달하고, 고친 뒤 웹 파드를 재시작한다(README §8 "뜨지 않을 때") |
| `db` 로그가 `dump and restore (deploy/README.md §8)` 로 끝남 | README §8 "새 메이저" | 데이터 폴더와 이미지의 PostgreSQL 메이저가 다르다 |
| `registrants: not reachable at start` | 그 바로 위의 `registrants: cannot ask the registry …` 줄 | 괄호 안이 이유다(README §9 "웹 파드 로그의 `registrants:` 줄") |
| 올린 실행이 바로 "웹 파드와 빌드 파드의 프로그램 버전이 서로 달라 진행하지 않았습니다" 로 끝남 | README §1 "두 파드의 빌드가 다를 때" | 두 이미지를 올리고 웹 파드를 재시작하지 않았거나, 두 이미지를 다른 체크아웃이나 다른 인자로 만들었다 |

* 웹 파드가 `Terminating` 에 걸려 있어도 `kubectl delete pod --force` 를 쓰지 않는다(README §8 "강제로 지우지 않는다").
* 두 이미지를 다시 올린 뒤에는 `kubectl -n agent rollout restart deploy/sbmig` 를 친다. 그 전에 올라온 실행은 다시 올린다.

## 6. 끝났는지 보는 것

1. 브라우저로 화면을 연다. SSO 로그인을 지나 목록이 보인다.
2. 작은 프로젝트 하나를 올린다. `kubectl -n agent get pods` 에 빌드 파드가 하나 떴다가 끝난다.
3. 다른 사람으로 로그인하면 그 실행이 목록에 보이지 않는다. 관리자 페이지에서는 보인다.
