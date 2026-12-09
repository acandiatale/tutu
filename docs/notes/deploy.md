# Deploy and image

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

### Image pulls (2026-11-18).
- **Image pulls (2026-11-18).** The company pushes the same image tag every time; with `IfNotPresent` each node kept
  the build it had pulled first (the approval list of v2.1z-ar "came back" because the build pods ran old code). The
  manifests now say `imagePullPolicy: Always`; after a push the operator restarts the web pod, build pods pull at
  start. When a deployed change "does not arrive", ask which image the BUILD pod runs before anything else.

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
