# Deploy and image

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

### Image pulls (2026-11-18).
- **Image pulls (2026-11-18).** The company pushes the same image tag every time; with `IfNotPresent` each node kept
  the build it had pulled first (the approval list of v2.1z-ar "came back" because the build pods ran old code). The
  manifests now say `imagePullPolicy: Always`; after a push the operator restarts the web pod, build pods pull at
  start. When a deployed change "does not arrive", ask which image the BUILD pod runs before anything else.

**The page says which build runs (v2.1z-ez, 2026-12-23).** The user: the deploy is hard to confirm, "우리가 인프라가
아니다보니". `--build-arg SBMIG_IMAGE_VERSION=<free text>` on BOTH builds becomes an image variable (the last
instruction before `CMD`, so a new value breaks no layer cache; not a config key, never pinned between pods) →
`contract.image_version()` (cleaned, 64 at most; without it the checkout's commit read from `.git` FILES, never a
`git` process: the web pod runs no git and an image has no `.git`) → `contract.build_info()` → `GET /api/configs`
`build` and `GET /admin/api/live` `build` → the last line of both pages, 「버전 … · 코드 … · 서버 시작 …」. The
build pod prints `sbmig <code> image_version=…` before its checks and journals it in `worker_started`. The two pods'
values are not compared: a build pod with other code is already refused by the digest. When a change "does not
arrive", ask for the page's bottom line first; `서버 시작` tells whether the pod restarted at all. The main page must
not get a `<footer>` element (`test_run_naming.py::test_page_has_no_footer`): the line is a `<p>` at the end of
`<main>`.

### Containers / Kubernetes (2026-11-04)
- **Containers / Kubernetes (2026-11-04)**: `deploy/` — one image (`deploy/docker/Dockerfile`: Python + JDK 21 + Maven, code at
  `/app` on `PYTHONPATH`, never `pip install`ed into site-packages because `config/` / `knowledge/` sit beside `sbmig/`), k8s
  manifests for two operating shapes — the web-UI agent (PVCs, ConfigMap with the company yml using container paths, Secret =
  `.env`, Deployment with 1 replica) and the infra team's one-Job-per-request model (`deploy/docker/run-job.sh` runs the whole
  migration in the Job pod on an emptyDir and pushes the project branch `sbmig/<run id>`, the report and the git-hosted KB out
  before exiting; `80-build-job.template.yaml`, `submit-job.sh`). The exec-into-a-builder layout was removed (history: INTERFACES
  v2.1z-r/s); `build.setup_command` / `teardown_command` remain generic hooks. **2026-11-05: the web pod can dispatch Jobs itself** (`sbmig serve --mode k8s-job` /
  `SBMIG_WEB_MODE=k8s-job`): upload → `/data/out/<run id>/source.zip` on the shared RWX PVC → Job from `81-web-job.template.yaml` →
  the pod runs `sbmig run --run-id` into the same run dir, the web tails its journal / log (engine `graph_node_end` lines → UI `node`
  events, a '파드' step first), `stop.request` stops it between nodes; `sbmig/web/k8s.py` is a requests-based in-cluster client
  (no `kubernetes` wheel). Up to `SBMIG_JOB_MAX_PARALLEL` Jobs at a time since v2.1z-ae (below); the remediation-style `/api/migrations` is next. Comments in `deploy/` are Korean (the company's
  reviewers asked). `deploy/README.md` is the operator text. **2026-11-09 (the infra team's agent model, their temporary manifest)**: `K8sClient.connect()`
  uses the kubeconfig named by `KUBECONFIG` when present (the infra team mounts a kubeconfig Secret at `/etc/kube/config`; token / client-certificate
  users, `exec` refused) else the in-cluster service account; an explicit `KUBECONFIG` also keeps `k8s-job` from degrading to `local-job` on a dev PC.
  The web pod reads the Job template from ITS OWN IMAGE (`/app/deploy/k8s/81-web-job.template.yaml`, the code's default; since 2026-11-18 —
  the user had edited 81 and rebuilt, and the build pods kept the old setting because 40 pointed at a ConfigMap `sbmig-job-template` that has
  to be re-created by hand: "우리 이미지안에 내용을 읽게 하려고 81번 Dockerfile 만들때 복사 뜨는거 아니었어?"). The company builds from a checkout in
  which 81 is filled; a template that still carries `CHANGE_ME` stops the web pod at startup (`MIGRATION_TEMPLATE_INVALID`). The ConfigMap
  route (`SBMIG_JOB_TEMPLATE` + a mount) is the commented alternative in 40. `.dockerignore` drops only the filled `30-secret.yaml`. Company values in the manifests: namespace `agent`,
  `nfs-csi` ReadWriteMany, the image name from the infra team's registry (per push). Real company hostnames / IPs never go into the repo — placeholders. **v2.1z-ac (2026-11-09, the deployment team's spec built here — their own
  AI-written Main/Worker stays parked on a company branch, unverified)**: `sbmig/web/contract.py` is the Main ↔ Worker file contract (`control/request.json`
  pins zip sha256 / config digests / sbmig version at intake, `control/state.json` is Main's atomic control state with intent-before-create and an
  owner token, `job-status.json` carries run id + attempt); `sbmig/web/worker.py` (`python -m sbmig.web.worker`, the Job command) verifies the pins, runs
  `sbmig run`, redacts secrets (`sbmig/web/redact.py`), turns raw LLM records off unless `SBMIG_WORKER_LLM_RECORDS=1`; `RunManager` validates the template and
  its RBAC at startup (`validate_worker_template`, `can_i`), adopts an existing Job on 409 / transport errors, recovers queued / running runs after a restart,
  deletes only Jobs carrying its own `sbmig-owner` label and waits for them to vanish, and never reports an unverified result as success. **2026-11-10 (user: "일단 굽자!")**:
  the company `config/artifacts.yml` is **baked into the image** (the Dockerfile copies `config/`; the company build adds
  `--build-arg REQUIRE_CONFIG=artifacts.yml`, which stops the build when the git-ignored file is missing), ConfigMap `sbmig-config` carries
  `settings.xml` only (since v2.1z-al the source of the plain file `/data/.m2/settings.xml`: mounted at `/etc/sbmig/settings.xml` in 40 and copied once by the operator; 80 mounts it at `/data/.m2/settings.xml`), and the machine paths of a PC-tested yml are overridden by literal `SBMIG_<SECTION>__<KEY>` env lines in each manifest
  (`SBMIG_BUILD__SETTINGS_FILE` / `JAVA_HOME` / `MVN` / `LOCAL_REPO`, `SBMIG_SCRIPT__PYTHON` in 40 / 80 / 81; `SBMIG_KB__DIR` and
  `SBMIG_LLM__RECORD_DIR=${LLM_RECORD_DIR:-}` in 40 only — never in `sbmig-env`, which 80 reads by `envFrom`). The 81 template has one
  `configMapKeyRef` per `sbmig-env` key (no `envFrom` there): a new key in the ConfigMap needs its line in 81, `tests/deploy/test_manifests.py`
  pins this. `contract.is_secret_name` exempts config overrides (`…__MAX_OUTPUT_TOKENS` is not a secret); the Worker drops the record-dir
  variables from the child unless `SBMIG_WORKER_LLM_RECORDS=1`. No secret goes into the baked file. **v2.1z-ad (2026-11-10, a review of the Job
  dispatch code — four findings, all real)**: (1) `_watch_job` returns only once the Job is confirmed ended: a Kubernetes API outage never
  fails the run or frees its slot (journal `job_api_unavailable` / `job_api_back`; `SBMIG_JOB_API_GRACE_S` is a notice only), a pod
  lingering after its `job-status.json` is deleted after `SBMIG_JOB_EXIT_GRACE_S` (120); (2) a Job is ours only with BOTH the `sbmig-owner`
  and the run label — an unlabelled same-name Job is neither adopted nor deleted; (3) **env pins**: the Main that creates the Job writes
  `env_pins` (`sha256[:16]` per name: every `${VAR}` placeholder of the run's config files + every `SBMIG_<SECTION>__<KEY>` override and whole-section `SBMIG_<SECTION>`;
  secret-looking names and the record dir never; `SBMIG_KB__DIR` ↔ `SBMIG_KB_DIR` alias) and `env_pin_policy` into `control/state.json`
  with the `creating` transition, and the Worker compares its own environment (plus `SBMIG_CONFIG` / `SBMIG_STOP_AFTER` /
  `SBMIG_LLM_PROVIDER` against `request.json`) before it runs anything — `SBMIG_JOB_ENV_PIN = refuse | warn | off` on the web pod
  (default refuse in `k8s-job`, off elsewhere; refuse = exit 3 `worker_refused` naming the keys, warn = journal `worker_env_differs`).
  **Operator rule: image only → restart the web pod; `sbmig-env` (20) → apply 20, restart the web pod; 40 → apply 40; the Job
  template (81) → build and push the image, restart the web pod.** (4) redaction at write time: `SBMIG_REDACT_OUTPUT=1` (literal in 40 / 80, forced by the Worker on its child)
  hooks `sbmig/core/scrub.py` into every log / journal line (`sbmig.web.redact.install_output_redaction`; fail closed — a line that cannot
  be cleaned is withheld, the CLI exits 3 when the hook cannot be installed), the Worker redacts the child's pipe line by line, and result
  files other than `sbmig.log` / `journal.jsonl` answer HTTP 409 until the final pass is over. A `local-job` Worker takes only
  `contract.RUN_ENV` values from the template (container paths had leaked into the local run). An override value must never be left
  empty (`SBMIG_X__Y: ""` is YAML null and wipes the yml value). `LLM_RECIPE_MODEL` is forwarded by 81 like the other LLM keys.
  **Shipped defaults (2026-11-10, the user twice: "내가 다 줬는데 안채워놨엉")**: the manifests go out with what the company runs with
  switched on — `SBMIG_WEB_MODE: "k8s-job"` and `SBMIG_K8S_NAMESPACE: "agent"` in `sbmig-env`, the kubeconfig model in 40 (env
  `KUBECONFIG=/etc/kube/config`, the `/etc/kube` mount, Secret volume `agent-kubeconfig`); `45-web-rbac.yaml` + the commented
  `serviceAccountName` line are the alternative for a cluster without a kubeconfig Secret. A value or mode the user has given is
  never left as a commented "later" line; only hosts, IPs and secrets stay placeholders, and the reply lists them (file + key).
  **v2.1z-ae (2026-11-10, the user: "초반엔 무서우니까 3명까지는 빌드파드가 돌아가는 구조 … 나머지는 대기하라고 알림")**: `SBMIG_JOB_MAX_PARALLEL`
  (web pod, read at startup; code default 1, shipped `"3"` in `sbmig-env`; `in-process` is always 1 — process-global LLM counter, per-thread log)
  is the number of build Jobs at a time; `runs._FifoTurns(slots)` keeps upload order and hands out slot numbers (lowest free, from 1):
  `ControlState.slot`, Job env `SBMIG_JOB_SLOT`, re-occupied as recorded after a web-pod restart (`occupy`, over the limit allowed). The
  Worker gives slot k ≥ 2 its own Maven local repository `<base>-slot<k>` (inside `/data/.m2`; `SBMIG_BUILD__LOCAL_REPO` in the child's
  environment only, after the env-pin check; never fails a run; journal `worker_slot`) — one repository written by several Maven
  processes is the thing avoided. `status()` carries `parallel {slots, running, waiting}` and, for a waiting run, `queue {position, ahead}`;
  the page shows the place in line and a notice on the upload card when every slot is busy. The shared file KB stays one folder: every
  write goes through `<kb>/.lock` (re-read + atomic replace inside), hardened for several pods (exclusive creates for a new case and for
  `fix_v<N>.py`, lock age on the KB file system's clock, exclusive LLM record files). Not in the 81 template, not an env pin; the 80 model (`run-job.sh`, git KB) stays
  sequential. Contract: `docs/INTERFACES.md` "v2.1z-ae"; operator text: `deploy/README.md` §3 "동시에 여러 건". Not measured on the
  company cluster / NFS yet; the gateway's concurrency limit for one app token is the company's to confirm.
  **v2.1z-al (2026-11-17, the user: "/data/.m2에 뒀으면 좋겠어 일관되게")**: the Maven local repository is `/data/.m2/repository` on PVC
  `sbmig-data` (`SBMIG_BUILD__LOCAL_REPO` literal in 40 / 80 / 81, slots `repository-slot<k>` beside it); no `sbmig-m2` PVC, no `m2`
  volume in 40 / 81 (a mount nested in the NFS volume can fail under root squash), 80 mounts its own `m2` volume at `/data/.m2`.
  Right after ("Settings도 저기로 옮겨가야하지않아!?"): `SBMIG_BUILD__SETTINGS_FILE=/data/.m2/settings.xml` in 40 / 80 / 81; then
  ("configmap 에 설정되어있으면 파드 배포할때 자동으로 나가는게 아니야?", "어차피 … 웹 파드 재배포 하면 복사 필요 없는거 아냐? 만들어지는거
  아니야?"): a ConfigMap mount nested in `/data` was tried; it needed a mount point, and the initContainer that made it failed on a file
  owned by another user (`touch: … Permission denied`). Final (the user: "어차피 /data 볼륨 마운트를 하는데 … 하나 마운트 된곳에다가
  다같이 쓰면 안되는거야?", "어차피 settings.xml은 바뀔일이 거의 없잖아? 일반 파일로 두고 가는것도 좋을거 같은데!"): `/data/.m2/settings.xml`
  is a PLAIN FILE on the data volume; nothing is mounted inside `/data` in 40 / 81, no initContainer; ConfigMap `sbmig-config` is the
  reviewed source, mounted read-only at `/etc/sbmig/settings.xml` in 40, and the operator copies it once (`kubectl -n agent exec
  deploy/sbmig -- sh -c "mkdir -p /data/.m2 && cp /etc/sbmig/settings.xml /data/.m2/settings.xml"`, as the pod's user; again after
  each change + web-pod restart); no copy code in sbmig. 80 (no data PVC) keeps the ConfigMap mount at `/data/.m2/settings.xml` in its
  emptyDir. A set but missing or EMPTY `build.settings_file` aborts at intake before any Maven call (flag `settings-not-found`, exit
  3, both flows; both messages point at the copy); the web pod warns once at startup. Operator steps: `deploy/README.md` §3 "Maven 설정과 로컬 저장소".
  **v2.1z-af (same day, the user: "코드 검토 동시성 이슈 될만한거 … 찾아봐줘", five read-only reviews, every finding reproduced first)**:
  a Job run's terminal `control/state.json` is written while its slot is still held; recovery keeps the recorded slot number even when
  two runs recorded the same one (a new run only gets a number nobody holds); any failing API poll is "API unavailable"; a `Failed`
  Job whose pod is still terminating has not ended; **a stop on a waiting Job run leaves the line at once** (`_FifoTurns.withdraw`).
  The Worker handles SIGTERM (stops the child's whole process tree, Maven included, writes `job-status.json` with the reason) and
  falls back to a pod-local Maven repository (`pod_local: true`), not the shared one. KB: `_confirm_new` never overwrites a
  `case.json` the server says exists (`CaseUnreadable`, waits up to 75 s for the NFS cache), stale-lock breaking is serialized by
  `<kb>/.lock.breaker`, `kb.lock.keep_alive` refreshes the lock in long sections, `_claim_script` never replaces. LLM client:
  `llm.busy_wait_seconds` (600: a 429 / 5xx with Retry-After queues instead of failing) and `llm.auth_retries` (2: a 401 right after
  an exchange). The page re-attaches by itself after a web-pod restart. Contract: `docs/INTERFACES.md` "v2.1z-af". To ask the gateway
  team: the concurrency limit per app token, and whether a new token exchange revokes earlier tokens.
  **v2.1z-aq (2026-11-17, company cluster: a second build pod sat in `ContainerCreating` for 28 minutes)**: a stop while the Job is
  `Creating` / `Pending` deletes our Job at once (`_owned` rule, waits until gone, STOPPED, journal `job_deleted_before_start`; a
  running pod keeps the grace, a running remediation resume is never deleted). Past `SBMIG_JOB_PENDING_NOTICE_S` (300 since 2026-11-18, the user: "5분 넘게 생성 안되면 띄우도록 하자" — a healthy pod needs over 3 minutes there; 0 = off)
  Main tells the page why the pod does not start (waiting reason, `PodScheduled=False`, pod events via `K8sClient.pod_events`;
  `status().job.pending`, journal `job_pod_pending`) and never acts on it; contract `docs/INTERFACES.md` "v2.1z-aq".

### A PostgreSQL pod beside the agent, which nothing in sbmig uses yet (2026-12-16, v2.1z-eh)
- **Changed by v2.1z-ej (the entry "Two images, and PostgreSQL inside the web pod" below):** the database is a
  container of the web pod, reachable on 127.0.0.1 only; `60-postgres.yaml`, the Service and StatefulSet
  `sbmig-db`, the pod `sbmig-db-0`, `/pgdata/db`, `SBMIG_WEBDB_HOST=sbmig-db` and the hand-made web role
  (`createuser -P`) named below are gone or replaced. What is said about the roles, the Secrets and the
  registry still holds.
- **A PostgreSQL pod beside the agent, which nothing in sbmig uses yet (2026-12-16, v2.1z-eh).** The user asked for a
  PostgreSQL image with its data on a PVC ("postgresql 이미지 하나 추가해주고 데이터 마운트는 pvc에다"), as the base for a
  page that shows each signed-on person only the projects they registered. That page is NOT built: no `sbmig/` code
  connects, 40 / 81 / `sbmig-env` carry no database value, and Invariant 3 stands (the knowledge base stays file-based;
  this database is for the web's own records). Files: `deploy/k8s/60-postgres.yaml` (Service + StatefulSet `sbmig-db`,
  one replica), the claim `sbmig-db` in `10-storage.yaml`, the Secret `sbmig-db` in `30-secret.example.yaml`, README §8,
  ENV.md §10, `tests/deploy/test_postgres_manifest.py`.
  What was measured, and on what: the official image's start script and documentation were read (fetched 2026-12-16;
  tags then: 19.0, 18.7, 17.12, 16.16, 15.20); the container settings were run with Docker on `postgres:16-alpine` and
  `postgres:19` (uid 1000, first initialisation, restart on the same data, group-writable data folder put back to 0700
  by the start script, password checked from a second container); the manifest itself was applied to a throwaway k3s
  (storage class swapped to `local-path`, image `postgres:17`): pod ready, two client pods connected at once through
  the Service name, a wrong password refused, the pod deleted and the row still there, `\password` then the old value
  refused. After the review the README's procedures were followed on a second k3s as written: the Secret made twice
  (`AlreadyExists`), the password change with the Secret replaced through `--dry-run=client -o yaml | kubectl apply`,
  a dump checked with `grep -c` (a dump of 17 ends with an `\unrestrict` line, so reading the last two lines does
  not show the completion marker), the tag alone changed to 19 (`database files are incompatible with server`,
  CrashLoopBackOff; tag put back and the pod deleted: ready, row kept), then the major-version order (60 down: the
  claim stays Bound; claim deleted and made again; 19 up; restore with `ON_ERROR_STOP`: row there). The restore the
  README gives (`psql -1 -v ON_ERROR_STOP=1 … -f -`) was run with Docker on 16: a dump with a failing last statement
  leaves nothing behind, and the good dump then goes in whole.
  NOT measured: NFS (`nfs-csi`), the company registry, a node failure.
  Rules that came out of it:
  (1) **The data folder is a folder below a mount of our own** (`/pgdata` → `PGDATA=/pgdata/db`), never the image's
  place: the image declares a volume at `/var/lib/postgresql/data` up to 17 and at `/var/lib/postgresql` from 18, and
  containerd mounts a throwaway volume there (seen in k3s with 17: a separate, empty mount). With `PGDATA` set to
  anything else the start script's "old data" check of 18+ does not run.
  (2) **Every probe names the account** (`pg_isready -U … -d …` through `sh -c`): uid 1000 has no passwd entry in the
  image, and on the Debian image `pg_isready` without `-U` answers "no attempt" (exit 3) while the server is up. The
  probe asks 127.0.0.1 because the first initialisation's temporary server opens no TCP port.
  (3) **The database pod never carries `app: sbmig`**: the web Service (50) selects that label, and Job pods carry it.
  (4) **The claim is not in the file that is taken down**: `kubectl delete -f 60-postgres.yaml` must leave the data.
  (5) **A Service name makes environment variables**: Kubernetes puts `SBMIG_DB_SERVICE_HOST`, `SBMIG_DB_PORT=tcp://…`
  and six more into every pod of the namespace that starts later. They are not compared between the web pod and Job
  pods (`env_pin_names` takes names with `__` or a section name; pinned by a test), but a setting of our own must never
  be named `SBMIG_DB_PORT` or `SBMIG_DB_SERVICE_*`.
  (6) The password of the Secret is applied once, at the first initialisation; `127.0.0.1` inside the pod is `trust`
  (the image's `pg_hba.conf`), so a check from inside the pod proves nothing about the password.
  (7) **Nothing but the StatefulSet keeps a second engine off the data.** ReadWriteOnce is not enforced across nodes
  by an NFS class, and PostgreSQL's lock file does not see across containers (the engine is PID 1 in each, so the file
  looks like its own stale one). Hence the README rule: never force-delete `sbmig-db-0`.
  (8) `POSTGRES_USER` is given to `initdb --username`, so the account `sbmig` is the superuser of this database.
  The image's stop signal (SIGINT, a fast shutdown) was read from the image configuration with `docker inspect`, not
  from the fetched files. Seen and left: `/dev/shm` stays at the container default (64 MB; the image's documentation
  names `could not resize shared memory segment` for large parallel queries); `fsGroup` may make the kubelet walk the
  volume at every start (`fsGroupChangePolicy` is not set, as in the web pod); the reviewer's finding that a first
  initialisation killed after `initdb` leaves a ready pod without the database or without the `pg_hba.conf` host line
  is answered by a README sentence only.
  For the code that will use it: the image needs a PostgreSQL driver (a new wheel through the company's PyPI proxy);
  only the web pod needs a connection for a per-person list (Job pods write run folders, not the database); **the web
  application must connect with a role of its own that is not a superuser** (a superuser passes row-level security
  and can run `COPY … TO PROGRAM`), and a backup then also needs the roles (`pg_dumpall --roles-only`; `pg_dump`
  does not write them).

### The web pod connects to the PostgreSQL pod as a role of its own (2026-12-16, v2.1z-ei)
- **Changed by v2.1z-ej (the entry "Two images, and PostgreSQL inside the web pod" below):** the database is a
  container of the web pod, reachable on 127.0.0.1 only; `60-postgres.yaml`, the Service and StatefulSet
  `sbmig-db`, the pod `sbmig-db-0`, `/pgdata/db`, `SBMIG_WEBDB_HOST=sbmig-db` and the hand-made web role
  (`createuser -P`) named below are gone or replaced. What is said about the roles, the Secrets and the
  registry still holds.
- **The web pod connects to the PostgreSQL pod as a role of its own (2026-12-16, v2.1z-ei).** The registry of
  who registered which run (docs/notes/web-ui.md, "A signed-on person sees only the runs they registered") is the
  first user of the database of v2.1z-eh. Rules that are easy to break:
  (1) **The settings live in 40's own `env:` and nowhere else**: `SBMIG_WEBDB_HOST=sbmig-db` and
  `SBMIG_WEBDB_PASSWORD` from the Secret `sbmig-web-db` (key `PASSWORD`). Not in ConfigMap 20 (a key of its
  compared groups must also be in 81) and not in 80 / 81: a build pod never connects. The names start with
  `SBMIG_WEBDB_`, not `SBMIG_DB_` (Kubernetes derives `SBMIG_DB_*` variables from the Service `sbmig-db`), and
  `env_pin_names` must not pick them up (`tests/deploy/test_registrant_manifest.py`).
  (2) **40 ships with the separation ON** (the user's values ship active). 40 is `Recreate`: applying it without
  the Secret removes the old web pod and leaves the new one in `CreateContainerConfigError`, so the page is down
  until the Secret exists (measured on a throwaway k3s); the README gives the Secret step before the apply.
  Removing the two entries switches it off. **An image built before this increment ignores the two entries**:
  the pod runs, everybody sees every run, and the only sign is that no `registrants:` line is in the log and
  the list has no 「… 님이 등록한 프로젝트만 보입니다.」 line. The README's check after the apply is that line.
  (3) **The web role is not the administrator account.** `sbmig` (Secret `sbmig-db`) is the database's superuser
  and is used only by an operator through `kubectl exec`; the web connects as `sbmig_web`, made with
  `createuser -P` (the password is asked, never on a command line) and owner of the schema `sbmig_web`. The table
  is created by the web application at its first connection.
  (4) **The image needs the driver**: `pg8000` and what it depends on come through the PyPI proxy at image build
  (`project.dependencies`, all pure-Python wheels). An image built before this increment has no driver.
  (5) A backup now needs the roles too (`pg_dumpall --roles-only`), and the README's order for a restore into an
  empty data folder is part of the contract with the operator: change it only after running it.
  (6) Run folders made before the separation are deleted by the operator with one README line confined to the
  run folder; that line must never reach the knowledge base folder or the Maven repository, and a test reads the
  README for it.

### Two images, and PostgreSQL inside the web pod (2026-12-16, v2.1z-ej)
- **Changed by v2.1z-ek (the same day; the user: "/data 디렉토리 안에 쌓아야 하는데!"):** the database's data is
  not on a claim of its own any more. It is the folder `pgdata` of the data volume (claim `sbmig-data`):
  `/data/pgdata/main` for every container that mounts the whole volume, `/pgdata/main` inside `db`, which mounts
  only that folder (`subPath: pgdata`). The claim `sbmig-db` and the volume `db-data` named below are gone; the
  SECRET `sbmig-db` stays. `PGDATA` and `run-postgres.sh` did not change. Rules that are easy to break:
  (a) **The init container `db-dir` is a helper, never a gate.** It makes `/data/pgdata` as uid 1000 before `db`
  starts, because the kubelet makes a missing `subPath` folder as its own user (measured on k3s `local-path`:
  `drwxrwsrwx 0 1000`; on an NFS export uid 1000 may not be able to write there). Its command always ends with
  status 0: a database that cannot start must never keep the page from starting, so what is wrong is said by the
  `db` container's own checks and the pod stays `READY 1/2`. An init container runs only when the POD starts:
  after a repair the web pod is restarted.
  (b) **An init container's requests equal its limits and stay below the containers' sum** (100m / 64Mi): the
  pod stays QoS `Guaranteed` and still asks for CPU 2 / 8Gi (Kubernetes takes the larger of the containers' sum
  and the largest init container). This is the license rule (1) below; `tests/deploy/test_manifests.py` pins it.
  (c) **40 has three `image:` lines with one value** (`db-dir`, `agent`, `db`).
  (d) **Moving a cluster from the claim `sbmig-db` is a dump and a restore** (README §8): the new 40 applied
  over the old one starts an EMPTY database in the data volume, the old data stays unopened on the old claim.
  (e) `kubectl rollout status` does not end as a success while `db` refuses its data folder (measured: it
  times out), so every documented `rollout status` carries `--timeout=180s` and the documents say what
  `timed out` means; `get pods` prints the same line for a restarting `agent` and a restarting `db`, so a
  trouble table first tells the container (`describe pod`, `Restart Count`). A page for an operator is
  followed on a cluster by someone who did not write it before it ships: every finding of this review was
  in the sentences, none in the manifests.
  (f) **`deploy/CHECKLIST.md` names manifest lines by number**: `tests/deploy/test_checklist.py` pins every row,
  so a manifest line that moves takes its row along in the same change.
  Known and accepted: a build pod of the Job template (81) mounts the whole claim as uid 1000 and can read or
  damage `/data/pgdata`; a site with block storage gives `db` a claim of its own (the commented alternative in
  40). Not tried: `nfs-csi` (whether uid 1000 may make a folder at the export's top; ownership of a folder the
  kubelet made; file locks across nodes).
- **Two images, and PostgreSQL inside the web pod (2026-12-16, v2.1z-ej).** The company's cluster product is
  licensed per vCPU of the pods that are started (the user: "파드 자체를 띄울때 vcpu당 라이센스 비용이 있다"), so the
  one image became a web image and a build image, and the PostgreSQL pod of v2.1z-eh became a container of the web
  pod. Rules that are easy to break:
  (1) **Never add a pod, and never raise a CPU request or limit, in `deploy/k8s/` without telling the user.**
  Prefer a container in a pod that exists. Not known: whether the product counts requests or limits (the manifests
  keep them equal) and how it counts the short-lived Job pods. Measured on this Mac (arm64, a small fixture, one
  upload, samples every 15 s; min / median / max): `agent` 1 / 5 / 874m, `db` 1 / 1 / 7m, the Job pod 504 / 840 /
  1165m. The place to lower them is the two `resources` blocks of 40.
  (2) **Both images are built from ONE checkout with the same arguments, `REQUIRE_CONFIG` included.**
  `sbmig version` is a digest of `sbmig/**/*.py`, `config/*.yml` and `knowledge/**`, not of an image; the build
  pod compares that value and nothing compares image names. A tree that changes between the two builds gives two
  builds that refuse each other: build from a frozen copy (`save-image.sh` builds both and compares the values).
  (3) **Every `ENV` name of the build image is in the web image with the same value**, the Java homes included,
  though the web image holds no JDK: `contract.env_pin_names` compares between the two pods every `${NAME}` a
  config file uses, and a name set in one pod only refuses every run. One image could not differ from itself, so
  this showed only in a real upload on a cluster. `tests/deploy/test_web_image.py` compares the two Dockerfiles.
  (4) **The database is reachable on loopback only** (the user: only the web pod uses it; it is opened "나중에
  필요하면", when build pods read knowledge from it). The engine listens on 127.0.0.1; there is no Service and no
  declared port. Opening it later is a Service plus the listen address in `run-postgres.sh`; the data folder is
  not touched, because its `pg_hba.conf` already asks every TCP address for the password. Never `trust` on a host
  line, also not for 127.0.0.1: the web process must not be able to become the administrator.
  (5) **A pod is ready only when every container is.** So `db` has no readiness probe, and the Service (50) has
  `publishNotReadyAddresses: true`: with one replica there is no other pod to send to, and without it a `db` that
  cannot start takes the page away. Side effect: a pod that is being stopped stays an endpoint until it is gone.
  Not measured: an Ingress controller that reads `ready` / `serving` itself.
  (6) **A Deployment starts the next pod while the old one is still stopping.** `Recreate` holds only for a
  rollout; `kubectl delete pod`, an eviction and a drain do not wait (the StatefulSet of v2.1z-eh did), and
  PostgreSQL's own `postmaster.pid` check does not see across containers. `run-postgres.sh` therefore takes an
  exclusive `flock` on `${PGDATA}.lock`, on a descriptor the engine inherits, before it touches the volume, and,
  for a volume that carries no locks across nodes, waits for a `postmaster.pid` left by ANOTHER pod to go, at most
  `TAKEOVER_WAIT_S` (75 s, counted from the start of the lock wait; it must stay longer than the pod's
  `terminationGracePeriodSeconds`, and a test reads both files). A pid file left by this pod itself
  (`${PGDATA}.owner` holds the pod's uid, given to `db` as `SBMIG_POD_UID` by the downward API) is not waited
  for: an engine killed inside the pod is back at once. **"This pod" is never the host name**: a pod template can
  set `hostname:`, and a reviewer destroyed a data folder with two containers of one host name on a volume whose
  locks did not reach the other container. Not covered: a node that lost contact while its pod still runs, and
  two pods started at the same moment, on a volume without locks. Every operator command names `deploy/sbmig`, which is why the web pod did not become a
  StatefulSet.
  (7) **bash starts a `&` job with INT and QUIT ignored** when job control is off: a forwarded stop was lost in
  the engine's first milliseconds (7 of 15 tries). The engine is started through a subshell that resets both, and
  a stop is sent again every second until the engine has ended. **PID 1 ignores a signal it has no handler
  for**: a script that is a container's first process keeps one handler from its first line to its last, and a
  long command runs as a job that is waited for (a trap does not run while a foreground command runs).
  (8) **Nothing outside the script sees an engine before the real one runs**: the temporary engine of the first
  initialisation has a socket folder of its own, and an operator's `pg_isready` uses `-h 127.0.0.1`. The two
  Secrets' passwords are applied once, at the first initialisation; a restored roles file brings back the
  passwords of the backup; `28P01` in the web log is a wrong password or a missing role.
  (9) **The web server waits up to 45 s for the database at start, and the page does not open during the wait**
  (uvicorn listens only after the lifespan's start-up has returned). A document must not promise otherwise.
  (10) **A console that is not a terminal gets 200 columns and no padding** (`cli.LOG_COLUMNS`, equal to
  `worker.CHILD_COLUMNS`): at 80 columns `kubectl logs | grep 'registrants:'` lost the cause at the line's end.
  The operator's samples in the README are in the console's format, not the log file's.
  (11) **A deploy increment is reviewed by running the manifests from zero on a cluster, with one real upload.**
  The two defects that mattered here (two engines on one data folder; every upload refused by the environment
  comparison) were invisible to the unit tests and to Docker-only checks. And a shell script's tests must RUN it
  (stand-ins on PATH, the lock looked at from outside): tests that pinned its lines passed while the lock was
  released under a running engine.
  Measured on Docker and throwaway k3s clusters on this Mac (arm64, local-path storage). Not measured: the
  company cluster, `nfs-csi` (file locks across nodes, a slow first initialisation), the company apt mirror
  serving `postgresql-17`, the company Ingress, amd64.
