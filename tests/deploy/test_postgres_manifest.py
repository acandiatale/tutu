"""deploy/k8s/60-postgres.yaml: one PostgreSQL pod whose data lives on a PVC of its own (declared in 10-storage.yaml, so
taking 60 down never deletes the data). The settings pinned here are the ones a later edit could break without
anything failing until the pod is applied at the company: the web Service must not select the database pod, the data
folder must lie below a mount of its own, the password must come from a Secret, and every probe must name the account
(uid 1000 has no passwd entry in the image, so `pg_isready` without `-U` ends with "no attempt")."""
from __future__ import annotations

from pathlib import Path, PurePosixPath

import yaml

K8S = Path(__file__).resolve().parents[2] / "deploy" / "k8s"
DB = K8S / "60-postgres.yaml"


def _docs(path: Path) -> list[dict]:
    return [d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if d]


def _one(kind: str) -> dict:
    found = [d for d in _docs(DB) if d["kind"] == kind]
    assert len(found) == 1, f"{DB.name} holds {len(found)} {kind} documents"
    return found[0]


def _claim() -> dict:
    found = [d for d in _docs(K8S / "10-storage.yaml") if d["metadata"]["name"] == "sbmig-db"]
    assert len(found) == 1 and found[0]["kind"] == "PersistentVolumeClaim"
    return found[0]


def _container() -> dict:
    containers = _one("StatefulSet")["spec"]["template"]["spec"]["containers"]
    assert len(containers) == 1
    return containers[0]


def _env() -> dict[str, dict]:
    return {e["name"]: e for e in _container()["env"]}


def test_every_document_is_in_the_company_namespace_and_named_sbmig_db():
    docs = [*_docs(DB), _claim()]
    assert sorted(d["kind"] for d in docs) == ["PersistentVolumeClaim", "Service", "StatefulSet"]
    assert {d["metadata"]["namespace"] for d in docs} == {"agent"}
    assert {d["metadata"]["name"] for d in docs} == {"sbmig-db"}


def test_taking_the_database_manifest_down_does_not_delete_the_data():
    assert not [d for d in _docs(DB) if d["kind"] == "PersistentVolumeClaim"], "`kubectl delete -f` would delete the data"
    assert "volumeClaimTemplates" not in _one("StatefulSet")["spec"]
    assert _claim()["spec"]["accessModes"] == ["ReadWriteOnce"]


def test_the_web_service_does_not_select_the_database_pod_and_the_database_service_selects_only_it():
    pod_labels = _one("StatefulSet")["spec"]["template"]["metadata"]["labels"]
    web_selector = next(d for d in _docs(K8S / "50-service.yaml") if d["kind"] == "Service")["spec"]["selector"]
    assert any(pod_labels.get(k) != v for k, v in web_selector.items()), "the web Service would route to the database pod"

    db_selector = _one("Service")["spec"]["selector"]
    assert db_selector == _one("StatefulSet")["spec"]["selector"]["matchLabels"]
    assert all(pod_labels.get(k) == v for k, v in db_selector.items())
    for other in ("40-deployment.yaml", "81-web-job.template.yaml", "80-build-job.template.yaml"):
        for doc in _docs(K8S / other):
            labels = (doc.get("spec", {}).get("template", {}).get("metadata", {}) or {}).get("labels", {})
            assert any(labels.get(k) != v for k, v in db_selector.items()), f"the database Service would select {other}"


def test_one_pod_and_the_service_the_statefulset_names_exists():
    sts = _one("StatefulSet")
    assert sts["spec"]["replicas"] == 1          # two engines on one data folder corrupt it
    assert sts["spec"]["serviceName"] == _one("Service")["metadata"]["name"]
    port = _one("Service")["spec"]["ports"][0]
    assert port["port"] == 5432
    assert port["targetPort"] in {p["name"] for p in _container()["ports"]}


def test_the_data_folder_lies_below_a_mount_of_its_own_on_the_database_claim():
    spec = _one("StatefulSet")["spec"]["template"]["spec"]
    mounts = {m["name"]: m["mountPath"] for m in _container()["volumeMounts"]}
    volumes = {v["name"]: v for v in spec["volumes"]}
    assert set(mounts) == set(volumes) == {"data"}
    assert volumes["data"]["persistentVolumeClaim"]["claimName"] == _claim()["metadata"]["name"]

    mount, pgdata = PurePosixPath(mounts["data"]), PurePosixPath(_env()["PGDATA"]["value"])
    assert mount in pgdata.parents, "PGDATA must be a folder below the mount, never the mount point itself"
    # the image declares its own volume below /var/lib/postgresql (the exact path differs by major version); a data
    # folder there may land on that throwaway volume instead of the claim
    image_area = PurePosixPath("/var/lib/postgresql")
    assert image_area not in (mount, *mount.parents) and image_area not in (pgdata, *pgdata.parents)


def test_the_password_comes_from_the_secret_and_the_example_carries_the_key():
    password = _env()["POSTGRES_PASSWORD"]
    assert "value" not in password
    ref = password["valueFrom"]["secretKeyRef"]
    example = next(d for d in _docs(K8S / "30-secret.example.yaml") if d["metadata"]["name"] == ref["name"])
    assert example["kind"] == "Secret" and example["metadata"]["namespace"] == "agent"
    assert ref["key"] in example["stringData"]
    assert example["stringData"][ref["key"]].startswith("<"), "the example holds a placeholder, never a value"


def test_the_pod_runs_as_the_uid_the_web_pod_writes_the_storage_class_with():
    """The shipped value. README section 8 tells an operator whose NFS export rewrites uids to put that uid into the
    database manifest; such an edit of a company checkout is expected and is not what this test guards."""
    db = _one("StatefulSet")["spec"]["template"]["spec"]["securityContext"]
    web = next(d for d in _docs(K8S / "40-deployment.yaml") if d["kind"] == "Deployment")
    assert db == web["spec"]["template"]["spec"]["securityContext"]
    assert db["runAsUser"] != 0
    claims = {d["metadata"]["name"]: d for d in _docs(K8S / "10-storage.yaml")}
    assert _claim()["spec"]["storageClassName"] == claims["sbmig-data"]["spec"]["storageClassName"]


def test_every_probe_names_the_account_and_asks_over_tcp():
    container = _container()
    env = _env()
    assert env["POSTGRES_USER"]["value"] and env["POSTGRES_DB"]["value"]
    for name in ("startupProbe", "readinessProbe", "livenessProbe"):
        command = container[name]["exec"]["command"]
        assert command[:2] == ["sh", "-c"], f"{name}: the account comes from the container's environment"
        line = command[2]
        assert line.startswith("pg_isready ")
        assert '-U "$POSTGRES_USER"' in line and '-d "$POSTGRES_DB"' in line, name
        assert "-h 127.0.0.1" in line, f"{name}: the server of the first initialisation listens on no TCP port"
        ports = {p["containerPort"] for p in container["ports"]}
        assert any(f"-p {port} " in line + " " for port in ports), f"{name}: asks a port the container does not open"
    startup = container["startupProbe"]
    assert startup["periodSeconds"] * startup["failureThreshold"] >= 300      # a first initialisation on slow storage


def test_the_engine_gets_time_to_shut_down_cleanly():
    assert _one("StatefulSet")["spec"]["template"]["spec"]["terminationGracePeriodSeconds"] >= 30


def test_the_image_is_a_placeholder_and_no_other_placeholder_is_left():
    text = DB.read_text(encoding="utf-8")
    assert _container()["image"] == "CHANGE_ME_REGISTRY/postgres:CHANGE_ME_TAG"
    active = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    assert active.count("CHANGE_ME") == 2


def test_the_variables_kubernetes_derives_from_the_service_name_are_not_compared_between_pods():
    """Kubernetes puts `<SERVICE>_SERVICE_HOST`, `<SERVICE>_PORT=tcp://…` and six more into every pod of the namespace
    that starts after the Service exists. The Service is named `sbmig-db`, so the names start with `SBMIG_`: a web pod
    started before the Service and a Job pod started after it must still pass the environment comparison."""
    from sbmig.web.contract import env_pin_names

    service = _one("Service")
    prefix = service["metadata"]["name"].upper().replace("-", "_")
    port = service["spec"]["ports"][0]
    tcp = f"{prefix}_PORT_{port['port']}_TCP"
    link = {f"{prefix}_SERVICE_HOST": "10.0.0.9", f"{prefix}_SERVICE_PORT": str(port["port"]),
            f"{prefix}_SERVICE_PORT_{port['name'].upper()}": str(port["port"]), f"{prefix}_PORT": "tcp://10.0.0.9:5432",
            tcp: "tcp://10.0.0.9:5432", f"{tcp}_PROTO": "tcp", f"{tcp}_PORT": str(port["port"]), f"{tcp}_ADDR": "10.0.0.9"}
    assert all(name.startswith("SBMIG_") for name in link)
    repo = K8S.parents[1]
    base = {"SBMIG_KB__DIR": "/data/kb-v2"}
    before = env_pin_names(repo, ["config/artifacts.example.yml"], dict(base))
    assert env_pin_names(repo, ["config/artifacts.example.yml"], {**base, **link}) == before
