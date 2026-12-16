"""The registry of registrants (who uploaded which run) in the manifests and the operator text: the web pod (40) carries
the switch and the password of the web role, nothing else carries any of the names, the Secret example holds the key,
the names are never compared between the web pod and a Job pod, and every command of deploy/README.md section 9 that
names a Secret, a key, a role, a schema, a pod or a database names the one the manifests and the code use."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from sbmig.web import registrants

REPO = Path(__file__).resolve().parents[2]
K8S = REPO / "deploy" / "k8s"
README = REPO / "deploy" / "README.md"
NAMES = (*registrants.ALL_ENVS, "SBMIG_SSO_PERSON_ITEM")


def _docs(name: str) -> list[dict]:
    return [d for d in yaml.safe_load_all((K8S / name).read_text(encoding="utf-8")) if d]


def _web_env() -> dict[str, dict]:
    deploy = next(d for d in _docs("40-deployment.yaml") if d["kind"] == "Deployment")
    (container,) = deploy["spec"]["template"]["spec"]["containers"]
    return {e["name"]: e for e in container["env"]}


def _db() -> tuple[dict, dict]:
    docs = _docs("60-postgres.yaml")
    service = next(d for d in docs if d["kind"] == "Service")
    sts = next(d for d in docs if d["kind"] == "StatefulSet")
    return service, sts


def _db_env() -> dict[str, str]:
    (container,) = _db()[1]["spec"]["template"]["spec"]["containers"]
    return {e["name"]: e.get("value") for e in container["env"]}


def _password_ref() -> dict:
    return _web_env()[registrants.PASSWORD_ENV]["valueFrom"]["secretKeyRef"]


def _section(number: int) -> str:
    text = README.read_text(encoding="utf-8")
    start = text.index(f"\n## {number}. ")
    end = text.find("\n## ", start + 1)
    return text[start:] if end < 0 else text[start:end]


def _section_9() -> str:
    return _section(9)


def _blocks(text: str) -> list[list[str]]:
    """The shell blocks of a README text (indented ones too), each as its command lines without trailing comments."""
    out = []
    for block in re.findall(r"```bash\n(.*?)```", text, re.S):
        lines = [ln.strip().split("   #", 1)[0].rstrip() for ln in block.splitlines()]
        out.append([ln for ln in lines if ln and not ln.startswith("#")])
    return out


def _commands() -> list[str]:
    """Every `kubectl` line of the shell blocks of README section 9, without its trailing comment."""
    return [ln for block in _blocks(_section_9()) for ln in block if ln.startswith("kubectl ")]


def test_the_web_pod_switches_the_registry_on_and_takes_the_password_from_the_secret():
    env = _web_env()
    service, _ = _db()
    host = env[registrants.HOST_ENV]
    assert host["value"] == service["metadata"]["name"] == "sbmig-db"
    assert service["spec"]["ports"][0]["port"] == registrants.DEFAULT_PORT     # the port is left at its default
    password = env[registrants.PASSWORD_ENV]
    assert "value" not in password
    assert password["valueFrom"]["secretKeyRef"] == {"name": "sbmig-web-db", "key": "PASSWORD"}
    # the shipped manifest relies on the defaults for the rest: the database the image makes, the web role
    for name in (registrants.PORT_ENV, registrants.NAME_ENV, registrants.USER_ENV, "SBMIG_SSO_PERSON_ITEM"):
        assert name not in env, name
    assert registrants.DEFAULT_NAME == _db_env()["POSTGRES_DB"]
    assert registrants.DEFAULT_USER != _db_env()["POSTGRES_USER"], "the web must not use the database's superuser"


def test_no_other_manifest_carries_any_of_the_names():
    for name in ("20-configmap.yaml", "80-build-job.template.yaml", "81-web-job.template.yaml", "60-postgres.yaml"):
        text = (K8S / name).read_text(encoding="utf-8")
        assert not [n for n in NAMES if n in text], name
        assert "sbmig-web-db" not in text or name == "60-postgres.yaml", name     # 60 names it in a comment only
    sbmig_env = next(d for d in _docs("20-configmap.yaml") if d["metadata"]["name"] == "sbmig-env")
    assert not [k for k in sbmig_env["data"] if k.startswith(("SBMIG_WEBDB", "SBMIG_DB_"))]


def test_the_secret_example_holds_the_key_as_a_placeholder():
    ref = _password_ref()
    (example,) = [d for d in _docs("30-secret.example.yaml") if d["metadata"]["name"] == ref["name"]]
    assert example["kind"] == "Secret" and example["metadata"]["namespace"] == "agent"
    assert list(example["stringData"]) == [ref["key"]]
    assert example["stringData"][ref["key"]] == "<웹 계정 비밀번호>"
    # a Secret of its own: the database's own Secret keeps the superuser's password only
    (db_secret,) = [d for d in _docs("30-secret.example.yaml") if d["metadata"]["name"] == "sbmig-db"]
    assert list(db_secret["stringData"]) == ["POSTGRES_PASSWORD"]


def test_the_names_are_not_compared_between_the_web_pod_and_a_job_pod():
    from sbmig.web.contract import env_pin_names

    base = {"SBMIG_KB__DIR": "/data/kb-v2"}
    before = env_pin_names(REPO, ["config/artifacts.example.yml"], dict(base))
    ours = {registrants.HOST_ENV: "sbmig-db", registrants.PORT_ENV: "5432", registrants.NAME_ENV: "sbmig",
            registrants.USER_ENV: "sbmig_web", registrants.PASSWORD_ENV: "made-up-throwaway-1", "SBMIG_SSO_PERSON_ITEM": "1"}
    assert env_pin_names(REPO, ["config/artifacts.example.yml"], {**base, **ours}) == before
    # Kubernetes derives SBMIG_DB_* from the Service name; none of ours may take that shape
    assert not [n for n in NAMES if n.startswith("SBMIG_DB_")]


def test_the_commands_of_readme_section_9_name_what_the_manifests_name():
    commands = _commands()
    service, sts = _db()
    pod = sts["metadata"]["name"] + "-0"
    admin, database = _db_env()["POSTGRES_USER"], _db_env()["POSTGRES_DB"]
    role = registrants.DEFAULT_USER
    ref = _password_ref()
    assert len(commands) >= 8, commands

    # the two commands that make the role and its schema, and the Secret, exactly as measured on PostgreSQL 16
    assert f"kubectl -n agent exec -it {pod} -- createuser -U {admin} -P {role}" in commands
    assert f"kubectl -n agent exec {pod} -- psql -U {admin} -d {database} -c 'create schema {role} authorization {role}'" in commands
    assert (f"kubectl -n agent create secret generic {ref['name']} --from-literal={ref['key']}='<웹 계정 비밀번호>'"
            in commands)

    seen_secret = seen_password = 0
    for line in commands:
        assert "-n agent" in line or line.startswith(("kubectl apply -f deploy/k8s/",)), line
        for m in re.finditer(r"exec (?:-\w+ )*(\S+) --", line):
            assert m.group(1) in (pod, "deploy/sbmig"), line
        for m in re.finditer(r"-U (\S+)", line):
            assert m.group(1) == admin, line           # every database command runs as the administrator account
        for m in re.finditer(r"-d (\S+)", line):
            assert m.group(1) == database, line
        for m in re.finditer(r"create secret generic (\S+) --from-literal=([A-Z_]+)=", line):
            assert (m.group(1), m.group(2)) == (ref["name"], ref["key"]), line
            seen_secret += 1
        for m in re.finditer(r"\\password (\w+)", line):
            assert m.group(1) == role, line
            seen_password += 1
        for m in re.finditer(r"\\du (\w+)", line):
            assert m.group(1) == role, line
        for m in re.finditer(r"\\dn (\w+)", line):
            assert m.group(1) == role, line
        if "rollout" in line and "deploy/" in line:
            web = next(d for d in _docs("40-deployment.yaml") if d["kind"] == "Deployment")
            assert f"deploy/{web['metadata']['name']}" in line, line
    assert seen_secret == 2 and seen_password == 1      # made once, replaced once when the password changes


ROLES_DUMP = "kubectl -n agent exec sbmig-db-0 -- pg_dumpall -U sbmig --roles-only > sbmig-roles.sql"
ROLES_RESTORE = "kubectl -n agent exec -i sbmig-db-0 -- psql -U sbmig -d sbmig -f - < sbmig-roles.sql"
DB_DUMP = "kubectl -n agent exec sbmig-db-0 -- pg_dump -U sbmig sbmig > sbmig-db.sql"
DB_RESTORE = "kubectl -n agent exec -i sbmig-db-0 -- psql -1 -v ON_ERROR_STOP=1 -U sbmig -d sbmig -f - < sbmig-db.sql"


def test_every_backup_takes_the_roles_and_every_restore_puts_them_in_first():
    """A database dump names the web role as the owner of its schema: restored into a new data folder without the role
    it stops at `role "sbmig_web" does not exist` and nothing goes in (measured on a throwaway cluster)."""
    section_8, section_9 = _section(8), _section(9)
    assert ROLES_DUMP in section_8 and ROLES_DUMP in section_9
    for text in (section_8, section_9):
        for line in text.splitlines():
            if "pg_dumpall" in line:
                assert "--roles-only" in line, line
    restores = 0
    for block in _blocks(section_8) + _blocks(section_9):
        lines = [ln for ln in block if "sbmig-db.sql" in ln or "sbmig-roles.sql" in ln]
        for ln in lines:
            if "psql" in ln and "< sbmig-db.sql" in ln:
                assert ln == DB_RESTORE, ln           # one transaction, stop at the first error
            if "psql" in ln and "< sbmig-roles.sql" in ln:
                assert ln == ROLES_RESTORE, ln        # no ON_ERROR_STOP: `role "sbmig" already exists` is expected
        if DB_RESTORE in block:
            restores += 1
            assert ROLES_RESTORE in block, block
            assert block.index(ROLES_RESTORE) < block.index(DB_RESTORE), block
            if ROLES_DUMP in block:
                assert block.index(ROLES_DUMP) < block.index(ROLES_RESTORE), block
        if DB_DUMP in block:
            assert ROLES_DUMP in block, block
            check = 'grep -c "PostgreSQL database cluster dump complete" sbmig-roles.sql'
            assert check in block and block.index(ROLES_DUMP) < block.index(check), block
    assert restores >= 2          # section 8's backup and restore, and its major-version upgrade
    assert 'role "sbmig" already exists' in section_8 and 'role "sbmig" already exists' in section_9


def _delete_lines() -> dict[str, str]:
    """The inner `sh -c "…"` commands of section 9 that look at or delete old runs."""
    found = re.findall(r'kubectl -n agent exec deploy/sbmig -- sh -c "(find /data/out[^"]*)"', _section_9())
    assert found, "no find line in README section 9"
    lines = {}
    for inner in found:
        kind = "look" if inner.endswith("-print") else "delete"
        area = "extra" if "/data/out/_" in inner else "runs"
        assert (kind, area) not in lines, inner
        lines[(kind, area)] = inner
    assert set(lines) == {("look", "runs"), ("delete", "runs"), ("delete", "extra")}, sorted(lines)
    return lines


def _tree(root: Path) -> None:
    out = root / "data" / "out"
    for d in ("run-a/project", "run-b", "-dash-run", "name with space", "_uploads", "_remediations/r1",
              "_remediations/.incoming", ".hidden-dir"):
        (out / d).mkdir(parents=True, exist_ok=True)
    for f in ("run-a/source.zip", "sbmig-web.log", "threads-1.txt", "README.txt", "_uploads/.incoming-x.part",
              "_uploads/run-a-a.zip", "_remediations/r1/state.json"):
        (out / f).write_text("x", encoding="utf-8")
    for d, f in (("kb-v2/cases", "c.json"), (".m2/repository", "x.jar")):
        (root / "data" / d).mkdir(parents=True)
        (root / "data" / d / f).write_text("x", encoding="utf-8")


def _left(root: Path) -> set[str]:
    return {p.relative_to(root / "data").as_posix() for p in (root / "data").rglob("*")}


def _run(inner: str, root: Path) -> str:
    command = inner.replace("/data/out", (root / "data" / "out").as_posix())
    assert command.count(str(root)) == inner.count("/data/out")
    done = subprocess.run(["sh", "-c", command], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout


KEPT = {".m2", ".m2/repository", ".m2/repository/x.jar", "kb-v2", "kb-v2/cases", "kb-v2/cases/c.json", "out",
        "out/sbmig-web.log", "out/threads-1.txt", "out/README.txt", "out/.hidden-dir", "out/_uploads",
        "out/_uploads/.incoming-x.part", "out/_remediations", "out/_remediations/.incoming"}
IN_PROCESS = {"out/_uploads/run-a-a.zip", "out/_remediations/r1", "out/_remediations/r1/state.json"}


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("sh") or not shutil.which("find"),
                    reason="needs sh and find")
def test_the_delete_lines_of_readme_section_9_remove_exactly_the_runs(tmp_path: Path):
    """The lines are typed by hand on the web pod; here they run on a copy of its output folder. A run is a folder
    directly under the output folder whose name does not start with `_` (what `RunManager.list_runs` lists)."""
    lines = _delete_lines()
    _tree(tmp_path)
    looked = {Path(p).name for p in _run(lines[("look", "runs")], tmp_path).splitlines()}
    assert looked == {"run-a", "run-b", "-dash-run", "name with space"}

    _run(lines[("delete", "runs")], tmp_path)
    assert _left(tmp_path) == KEPT | IN_PROCESS

    _run(lines[("delete", "extra")], tmp_path)        # in-process mode only: uploads and stand-alone remediations
    assert _left(tmp_path) == KEPT


def test_the_delete_lines_can_be_typed_by_hand():
    """No `!` (history expansion in an interactive bash or zsh), no `$`, no backslash; the outer quotes are double."""
    for inner in _delete_lines().values():
        assert not set(inner) & set("!$\\`\""), inner
        assert inner.startswith("find /data/out") and "-mindepth 1 -maxdepth 1" in inner


def test_runs_are_deleted_only_below_the_output_folder_and_the_knowledge_base_is_never_named():
    deletes = [c for c in _commands() if "rm " in c]
    assert len(deletes) == 1
    (line,) = deletes
    assert "find /data/out -mindepth 1 -maxdepth 1 -type d" in line
    assert "kb" not in line and ".m2" not in line and "/data " not in line + " "
    # the web pod's output folder is /data/out: the image's command line says so
    assert '"--out", "/data/out"' in (REPO / "deploy" / "docker" / "Dockerfile").read_text(encoding="utf-8")


def test_the_switch_on_order_is_role_then_secret_then_the_web_deployment():
    """40 uses Recreate: applied without the Secret, the old web pod is gone and the new one cannot start, so the page
    is down until the Secret exists. The role must exist before the Secret holds its password."""
    text = _section_9()
    start = text.index("### 켜는 순서")
    order = text[start:text.index("\n### ", start + 1)]
    (block,) = _blocks(order)
    ref = _password_ref()

    def at(fragment: str) -> int:
        found = [i for i, line in enumerate(block) if fragment in line]
        assert len(found) == 1, (fragment, block)
        return found[0]

    createuser, schema = at("createuser -U"), at("create schema sbmig_web")
    secret = at(f"create secret generic {ref['name']} --from-literal={ref['key']}=")
    apply = at("kubectl apply -f deploy/k8s/40-deployment.yaml")
    check = at("logs deploy/sbmig | grep 'registrants:'")
    assert createuser < schema < secret < apply < check, block

    # the warning stands right after the block that holds the apply line, and the line before the apply points at it
    raw = order.splitlines()
    apply_raw = next(i for i, line in enumerate(raw) if line.startswith("kubectl apply -f deploy/k8s/40-deployment.yaml"))
    assert "Secret 이 없으면 다음 줄을 치지 않는다" in raw[apply_raw - 1]
    after = order[order.index("```", order.index("```bash") + 3) + 3:].lstrip("\n")
    assert after.startswith("**Secret 없이 40 을 apply 하지 않는다.**"), after[:80]
    assert "Recreate" in after.split("\n\n", 1)[0] and "CreateContainerConfigError" in after.split("\n\n", 1)[0]
