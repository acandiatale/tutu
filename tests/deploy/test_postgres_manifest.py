"""PostgreSQL runs as the container `db` of the web pod (deploy/k8s/40-deployment.yaml), from the web image, with its data
on a claim of its own (10-storage.yaml). The user (2026-12-16): only the web pod uses it, so it is reachable on loopback
only: the engine listens on 127.0.0.1, the `agent` container reaches it there (the containers of a pod share one
network), and nothing exposes it: no Service, no declared port, no file 60. The settings pinned here are the ones a
later edit could break without anything failing until the pod is applied at the company: the data folder must lie
below a mount of its own on the database claim, the passwords must come from Secrets, `db` must get nothing of the
agent's (no envFrom, no kubeconfig, no data volume), and its only probe must count a starting or recovering engine as
alive (`pg_isready` exit 1) so that the page stays reachable while the database starts."""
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


def _claim() -> dict:
    found = [d for d in _docs(K8S / "10-storage.yaml") if d["metadata"]["name"] == "sbmig-db"]
    assert len(found) == 1 and found[0]["kind"] == "PersistentVolumeClaim"
    return found[0]


def _web() -> dict:
    (deploy,) = [d for d in _docs(WEB) if d["kind"] == "Deployment"]
    return deploy


def _pod() -> dict:
    return _web()["spec"]["template"]


def _containers() -> dict[str, dict]:
    return {c["name"]: c for c in _pod()["spec"]["containers"]}


def _db() -> dict:
    return _containers()["db"]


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
    claim = _claim()
    assert claim["metadata"]["namespace"] == "agent" and claim["spec"]["accessModes"] == ["ReadWriteOnce"]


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


def test_the_data_folder_lies_below_a_mount_of_its_own_on_the_database_claim():
    db = _db()
    assert [(m["name"], m["mountPath"]) for m in db["volumeMounts"]] == [("db-data", "/pgdata")]
    assert not [m for m in db["volumeMounts"] if m.get("readOnly") or m.get("subPath")]
    volumes = {v["name"]: v for v in _pod()["spec"]["volumes"]}
    assert volumes["db-data"] == {"name": "db-data", "persistentVolumeClaim": {"claimName": _claim()["metadata"]["name"]}}

    mount, pgdata = PurePosixPath("/pgdata"), PurePosixPath(_env()["PGDATA"]["value"])
    assert mount in pgdata.parents, "PGDATA must be a folder below the mount, never the mount point itself"
    assert pgdata != PurePosixPath("/pgdata/db"), "the folder of the old StatefulSet is never opened"
    # no other container of the pod sees the database's files
    others = [n for n, c in _containers().items() if n != "db" and
              [m for m in c.get("volumeMounts") or [] if m["name"] == "db-data"]]
    assert others == []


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
