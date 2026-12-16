"""PostgreSQL runs as the container `db` of the web pod (deploy/k8s/40-deployment.yaml), from the web image, with its data
in the folder `pgdata` of the data claim `sbmig-data` (10-storage.yaml holds that one claim only; the user, 2026-12-16:
"/data 디렉토리 안에 쌓아야 하는데!"). Only the web pod uses it, so it is reachable on loopback only: the engine listens on
127.0.0.1, the `agent` container reaches it there (the containers of a pod share one network), and nothing exposes
it: no Service, no declared port, no file 60. The settings pinned here are the ones a later edit could break without
anything failing until the pod is applied at the company: `db` mounts only the folder `pgdata` of the data volume and
the data folder lies directly below that mount, the init container `db-dir` makes that folder as uid 1000 first and
adds nothing to what the pod asks for, the passwords come from Secrets, `db` gets nothing else of the agent's (no
envFrom, no kubeconfig), and its only probe counts a starting or recovering engine as alive (`pg_isready` exit 1) so
that the page stays reachable while the database starts."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest
import yaml

K8S = Path(__file__).resolve().parents[2] / "deploy" / "k8s"
OLD_DB = K8S / "60-postgres.yaml"
WEB = K8S / "40-deployment.yaml"
DB_ENV = {"POSTGRES_USER", "POSTGRES_DB", "POSTGRES_PASSWORD", "PGDATA", "SBMIG_WEBDB_PASSWORD", "SBMIG_POD_UID"}


def _docs(path: Path) -> list[dict]:
    return [d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if d]


DATA_CLAIM = "sbmig-data"
DB_DIR = "db-dir"


def _claims() -> list[dict]:
    return _docs(K8S / "10-storage.yaml")


def _web() -> dict:
    (deploy,) = [d for d in _docs(WEB) if d["kind"] == "Deployment"]
    return deploy


def _pod() -> dict:
    return _web()["spec"]["template"]


def _containers() -> dict[str, dict]:
    return {c["name"]: c for c in _pod()["spec"]["containers"]}


def _db() -> dict:
    return _containers()["db"]


def _inits() -> list[dict]:
    return _pod()["spec"].get("initContainers") or []


def _env() -> dict[str, dict]:
    return {e["name"]: e for e in _db()["env"]}


def _all_manifests() -> list[tuple[Path, dict]]:
    return [(path, doc) for path in sorted(K8S.glob("*.yaml")) for doc in _docs(path)]


def _pod_specs(doc: dict) -> list[dict]:
    spec = doc.get("spec") or {}
    template = (spec.get("template") or {}).get("spec")
    return [template] if template else ([spec] if doc.get("kind") == "Pod" else [])


def test_nothing_exposes_the_database():
    """Loopback only: file 60 is gone, and no manifest declares a Service or a StatefulSet for the database, or a
    container port that would carry it (5432, or a port named `postgres`)."""
    assert not OLD_DB.exists(), "60-postgres.yaml must not come back"
    manifests = _all_manifests()
    assert len(manifests) >= 8
    for path, doc in manifests:
        assert doc.get("kind") != "StatefulSet", path.name
        assert not (doc.get("kind") == "Service" and doc["metadata"]["name"] == "sbmig-db"), path.name
        for spec in _pod_specs(doc):
            for c in [*(spec.get("containers") or []), *(spec.get("initContainers") or [])]:
                for port in c.get("ports") or []:
                    assert port.get("containerPort") != 5432 and port.get("name") != "postgres", (path.name, c["name"])
        for port in (doc.get("spec") or {}).get("ports") or [] if doc.get("kind") == "Service" else []:
            assert 5432 not in (port.get("port"), port.get("targetPort")) and port.get("targetPort") != "postgres", path.name


def test_the_db_container_declares_no_port_and_the_agent_connects_on_loopback():
    assert "ports" not in _db()
    agent = {e["name"]: e for e in _containers()["agent"]["env"]}
    assert agent["SBMIG_WEBDB_HOST"]["value"] == "127.0.0.1"
    assert "SBMIG_WEBDB_PORT" not in agent           # the engine's port 5432 is the code's default


def test_the_db_container_runs_the_start_script_of_the_web_image():
    db, agent = _db(), _containers()["agent"]
    assert db["command"] == ["/app/deploy/docker/run-postgres.sh"]
    assert db["image"] == agent["image"]
    assert db["imagePullPolicy"] == "Always"


def test_the_db_container_gets_exactly_its_six_variables_and_nothing_of_the_agent():
    db = _db()
    assert "envFrom" not in db
    env = _env()
    assert set(env) == DB_ENV and len(db["env"]) == len(DB_ENV)
    assert env["POSTGRES_USER"]["value"] == "sbmig" and env["POSTGRES_DB"]["value"] == "sbmig"
    assert env["PGDATA"]["value"] == "/pgdata/main"
    assert env["POSTGRES_PASSWORD"]["valueFrom"] == {"secretKeyRef": {"name": "sbmig-db", "key": "POSTGRES_PASSWORD"}}
    assert env["SBMIG_WEBDB_PASSWORD"]["valueFrom"] == {"secretKeyRef": {"name": "sbmig-web-db", "key": "PASSWORD"}}
    # the pod's uid tells the start script a restart inside this pod from a new pod (R9); never a literal
    assert env["SBMIG_POD_UID"] == {"name": "SBMIG_POD_UID", "valueFrom": {"fieldRef": {"fieldPath": "metadata.uid"}}}
    # Kubernetes derives SBMIG_DB_* from the Service name: none of the container's own names may take that shape
    assert not [n for n in env if n.startswith("SBMIG_DB_")]


def test_the_passwords_come_from_secrets_whose_example_carries_the_key():
    for name in ("POSTGRES_PASSWORD", "SBMIG_WEBDB_PASSWORD"):
        entry = _env()[name]
        assert "value" not in entry
        ref = entry["valueFrom"]["secretKeyRef"]
        example = next(d for d in _docs(K8S / "30-secret.example.yaml") if d["metadata"]["name"] == ref["name"])
        assert example["kind"] == "Secret" and example["metadata"]["namespace"] == "agent"
        assert ref["key"] in example["stringData"]
        assert example["stringData"][ref["key"]].startswith("<"), "the example holds a placeholder, never a value"
    # the web role's password is the one the agent connects with
    agent = {e["name"]: e for e in _containers()["agent"]["env"]}
    assert agent["SBMIG_WEBDB_PASSWORD"]["valueFrom"] == _env()["SBMIG_WEBDB_PASSWORD"]["valueFrom"]


def test_the_storage_file_holds_one_claim_the_data_claim():
    """No claim of the database's own: its data piles up inside the data volume."""
    claims = _claims()
    assert [(d["kind"], d["metadata"]["name"]) for d in claims] == [("PersistentVolumeClaim", DATA_CLAIM)]
    assert claims[0]["metadata"]["namespace"] == "agent"
    assert claims[0]["spec"]["accessModes"] == ["ReadWriteMany"] and claims[0]["spec"]["storageClassName"] == "nfs-csi"


def test_every_volume_of_the_web_pod_from_a_claim_is_the_data_claim():
    claimed = [v for v in _pod()["spec"]["volumes"] if "persistentVolumeClaim" in v]
    assert [(v["name"], v["persistentVolumeClaim"]) for v in claimed] == [("data", {"claimName": DATA_CLAIM})]
    assert "db-data" not in {v["name"] for v in _pod()["spec"]["volumes"]}


def test_the_db_container_mounts_only_the_pgdata_folder_of_the_data_volume():
    assert _db()["volumeMounts"] == [{"name": "data", "mountPath": "/pgdata", "subPath": "pgdata"}]


def test_pgdata_lies_directly_below_the_mount_of_the_db_container():
    """The script needs the parent of PGDATA to be the mounted folder (it makes `main.init`, `main.lock`, `main.owner`
    beside the data folder): the parent IS the mount path, never above it, never the mount point itself."""
    (mount,) = _db()["volumeMounts"]
    pgdata = PurePosixPath(_env()["PGDATA"]["value"])
    assert pgdata.parent == PurePosixPath(mount["mountPath"])
    assert pgdata != PurePosixPath("/pgdata/db"), "the folder of the old StatefulSet is never opened"


def _run_init(tmp_path: Path, mkdir_exit: int) -> tuple[list[str], int, str]:
    """Run the init container's `sh -c` text with a stand-in `mkdir` that records its arguments and exits with
    `mkdir_exit`: nothing on this machine is made."""
    bin_dir = tmp_path / f"init-bin-{mkdir_exit}"
    bin_dir.mkdir()
    log = tmp_path / f"mkdir-{mkdir_exit}.log"
    fake = bin_dir / "mkdir"
    fake.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\necho "mkdir: stand-in failure" >&2\nexit {mkdir_exit}\n'
                    if mkdir_exit else f'#!/bin/sh\necho "$*" >> "{log}"\nexit 0\n', encoding="utf-8")
    fake.chmod(0o755)
    (init,) = _inits()
    r = subprocess.run(["sh", "-c", init["command"][2]], env={"PATH": f"{bin_dir}:/usr/bin:/bin"},
                       capture_output=True, text=True, timeout=30)
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return calls, r.returncode, r.stdout + r.stderr


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("sh"), reason="needs sh")
def test_the_init_container_ends_with_status_0_when_the_folder_cannot_be_made(tmp_path: Path):
    """`/data/pgdata` a file, a folder the export will not let uid 1000 make: the pod still starts, `agent` serves the
    page, and the step's log keeps mkdir's own message and points at the `db` log."""
    calls, code, output = _run_init(tmp_path, mkdir_exit=1)
    assert calls == ["-p -m 0700 /data/pgdata"] and code == 0
    assert "mkdir: stand-in failure" in output
    assert "db-dir: /data/pgdata was not made: the log of the db container says what is wrong" in output


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("sh"), reason="needs sh")
def test_the_init_container_makes_the_folder_db_mounts_before_db_starts(tmp_path: Path):
    """The kubelet resolves `subPath` when it starts `db`, after every init container; a folder the kubelet has to make
    belongs to the kubelet's user (on an NFS export maybe not writable for uid 1000). `db-dir` makes it as the pod's
    uid 1000, and it makes exactly the folder `db` mounts, seen through its own mount of the same volume. It is a helper,
    never a gate: a database that cannot start never takes the page down, so the step always ends with status 0 (the
    `db` container's own checks then say what is wrong)."""
    inits = _inits()
    assert [c["name"] for c in inits] == [DB_DIR]
    (init,) = inits
    assert init["command"][:2] == ["sh", "-c"] and len(init["command"]) == 3
    assert init["volumeMounts"] == [{"name": "data", "mountPath": "/data"}]
    (db_mount,) = _db()["volumeMounts"]
    expected = PurePosixPath(init["volumeMounts"][0]["mountPath"]) / db_mount["subPath"]
    assert expected == PurePosixPath("/data/pgdata")
    calls, code, _ = _run_init(tmp_path, mkdir_exit=0)
    assert (calls, code) == (["-p -m 0700 /data/pgdata"], 0)
    assert init["volumeMounts"][0]["name"] == db_mount["name"]
    # nothing of the agent's: no environment, no Secret, no kubeconfig; it runs as the pod's uid
    assert "env" not in init and "envFrom" not in init and "securityContext" not in init
    assert _pod()["spec"]["securityContext"]["runAsUser"] == 1000
    assert init["image"] == _containers()["agent"]["image"] and init["imagePullPolicy"] == "Always"
    assert not [k for k in init if k in ("ports", "livenessProbe", "readinessProbe", "startupProbe", "restartPolicy")]


def test_the_db_container_has_only_a_liveness_probe_with_the_contract_timing():
    """A pod is ready only when every container is: a readiness or startup probe on `db` would take the page down
    while the database starts, initialises or recovers."""
    db = _db()
    assert "readinessProbe" not in db and "startupProbe" not in db
    probe = db["livenessProbe"]
    assert (probe["initialDelaySeconds"], probe["periodSeconds"], probe["failureThreshold"]) == (60, 30, 20)
    assert probe["timeoutSeconds"] >= 5        # the Kubernetes default of 1 s would fail a slow but alive engine
    command = probe["exec"]["command"]
    assert command[:2] == ["sh", "-c"]
    line = command[2]
    assert line.startswith("pg_isready ")
    assert '-U "$POSTGRES_USER"' in line and '-d "$POSTGRES_DB"' in line
    assert "-h /var/run/postgresql" in line, "the socket: the temporary engine of the first initialisation has no TCP"
    assert "-p 5432" in line


def _probe(exit_code: int | None, tmp_path: Path) -> int:
    """Run the probe's `sh -c` text with a stand-in `pg_isready` that exits with `exit_code` (None: not installed)."""
    bin_dir = tmp_path / f"bin-{exit_code}"
    bin_dir.mkdir()
    if exit_code is not None:
        fake = bin_dir / "pg_isready"
        fake.write_text(f"#!/bin/sh\nexit {exit_code}\n", encoding="utf-8")
        fake.chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "POSTGRES_USER": "sbmig", "POSTGRES_DB": "sbmig"}
    line = _db()["livenessProbe"]["exec"]["command"][2]
    return subprocess.run(["sh", "-c", line], env=env, capture_output=True, timeout=30).returncode


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("sh"), reason="needs sh")
def test_the_probe_fails_only_when_the_engine_does_not_answer_at_all(tmp_path: Path):
    """pg_isready: 0 accepting, 1 rejecting (starting up or recovering), 2 no response, 3 no attempt."""
    assert _probe(0, tmp_path) == 0
    assert _probe(1, tmp_path) == 0
    assert _probe(2, tmp_path) != 0
    assert _probe(3, tmp_path) != 0
    if shutil.which("pg_isready", path="/usr/bin:/bin") is None:
        assert _probe(None, tmp_path) != 0       # a missing client is never "alive"


def test_only_the_db_container_gets_the_pod_uid_and_it_is_never_compared_between_pods():
    """The uid differs in every pod by design: in the web pod's environment comparison it would refuse every Job."""
    from sbmig.web.contract import env_pin_names

    holders = [n for n, c in _containers().items() if "SBMIG_POD_UID" in {e["name"] for e in c.get("env") or []}]
    assert holders == ["db"]
    for path in sorted(K8S.glob("*.yaml")):
        if path != WEB:
            assert "SBMIG_POD_UID" not in path.read_text(encoding="utf-8"), path.name
    repo = K8S.parents[1]
    base = {"SBMIG_KB__DIR": "/data/kb-v2"}
    before = env_pin_names(repo, ["config/artifacts.example.yml"], dict(base))
    assert env_pin_names(repo, ["config/artifacts.example.yml"], {**base, "SBMIG_POD_UID": "0f0e-made-up"}) == before


def test_the_comment_that_counts_the_db_variables_says_six():
    text = WEB.read_text(encoding="utf-8")
    assert "받는 값은 아래 env 여섯 줄뿐이다." in text and len(DB_ENV) == 6
    assert "다섯 줄" not in text
