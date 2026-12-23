"""The registry of registrants (who uploaded which run) in the manifests and the operator text: the web pod (40) carries
the switch and the password of the web role in its `agent` container, the database runs as the `db` container of the
same pod, nothing else carries any of the names, the Secret example holds the key, the names are never compared between
the web pod and a Job pod, the database is reached only inside the pod (no Service, no port), and every command of
deploy/README.md sections 8 and 9 that names a Secret, a key, a role, a schema, a pod, a container or a database names
the one the manifests and the code use."""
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
NAMES = (*registrants.ALL_ENVS, "SBMIG_SSO_PERSON_ITEM", "SBMIG_SSO_NAME_ITEM")
WEB = "deploy/sbmig"                      # every exec of the operator text goes to the web pod's Deployment
OLD_POD = "sbmig-db-0"                     # the separate database pod, named only where the move away from it is told
MOVE_HEADING = "### 따로 뜨던 DB 파드에서 옮기기"


def _docs(name: str) -> list[dict]:
    return [d for d in yaml.safe_load_all((K8S / name).read_text(encoding="utf-8")) if d]


def _deployment() -> dict:
    return next(d for d in _docs("40-deployment.yaml") if d["kind"] == "Deployment")


def _containers() -> dict[str, dict]:
    return {c["name"]: c for c in _deployment()["spec"]["template"]["spec"]["containers"]}


def _web_env() -> dict[str, dict]:
    return {e["name"]: e for e in _containers()["agent"]["env"]}


def _db_container() -> dict:
    return _containers()["db"]


def _db_env() -> dict[str, dict]:
    return {e["name"]: e for e in _db_container()["env"]}


def _db_value(name: str) -> str:
    return _db_env()[name]["value"]


def _password_ref() -> dict:
    return _web_env()[registrants.PASSWORD_ENV]["valueFrom"]["secretKeyRef"]


def _section(number: int) -> str:
    text = README.read_text(encoding="utf-8")
    start = text.index(f"\n## {number}. ")
    end = text.find("\n## ", start + 1)
    return text[start:] if end < 0 else text[start:end]


def _section_9() -> str:
    return _section(9)


def _sub(text: str, heading: str) -> str:
    start = text.index(heading)
    end = text.find("\n### ", start + 1)
    return text[start:] if end < 0 else text[start:end]


def _blocks(text: str) -> list[list[str]]:
    """The shell blocks of a README text (indented ones too), each as its command lines without trailing comments."""
    out = []
    for block in re.findall(r"```bash\n(.*?)```", text, re.S):
        lines = [ln.strip().split("   #", 1)[0].rstrip() for ln in block.splitlines()]
        out.append([ln for ln in lines if ln and not ln.startswith("#")])
    return out


def _kubectl(text: str) -> list[str]:
    return [ln for block in _blocks(text) for ln in block if ln.startswith("kubectl ")]


def _commands() -> list[str]:
    """Every `kubectl` line of the shell blocks of README section 9, without its trailing comment."""
    return _kubectl(_section_9())


EXEC = re.compile(r"kubectl -n agent exec (?:-\w+ )*(\S+)(?: -c (\S+))? -- (\S+)")
DB_PROGRAMS = {"psql", "pg_dump", "pg_dumpall", "createuser", "pg_isready", "rm"}


def test_the_web_pod_switches_the_registry_on_and_takes_the_password_from_the_secret():
    env = _web_env()
    host = env[registrants.HOST_ENV]
    assert host["value"] == "127.0.0.1"        # the db container of the same pod
    assert "ports" not in _db_container()      # loopback only: the engine listens on 127.0.0.1:5432, the default port
    password = env[registrants.PASSWORD_ENV]
    assert "value" not in password
    assert password["valueFrom"]["secretKeyRef"] == {"name": "sbmig-web-db", "key": "PASSWORD"}
    # the shipped manifest relies on the defaults for the rest: the database the db container makes, the web role
    for name in (registrants.PORT_ENV, registrants.NAME_ENV, registrants.USER_ENV, "SBMIG_SSO_PERSON_ITEM",
                 "SBMIG_SSO_NAME_ITEM"):
        assert name not in env, name
    assert registrants.DEFAULT_NAME == _db_value("POSTGRES_DB")
    assert registrants.DEFAULT_USER != _db_value("POSTGRES_USER"), "the web must not use the database's superuser"


def test_the_db_container_makes_the_web_role_from_the_same_secret_and_nothing_more():
    """Contract 3: the db container gets exactly these values (the pod uid from the downward API) and no envFrom; it
    makes the role `sbmig_web` (the
    default of both sides, so neither names it) with the password the agent container connects with."""
    db = _db_container()
    env = _db_env()
    assert set(env) == {"POSTGRES_USER", "POSTGRES_DB", "POSTGRES_PASSWORD", "PGDATA", registrants.PASSWORD_ENV, "SBMIG_POD_UID"}
    assert env["SBMIG_POD_UID"]["valueFrom"] == {"fieldRef": {"fieldPath": "metadata.uid"}}   # the guard's "this pod or another"
    assert env[registrants.PASSWORD_ENV]["valueFrom"]["secretKeyRef"] == _password_ref()
    assert env["POSTGRES_PASSWORD"]["valueFrom"]["secretKeyRef"] == {"name": "sbmig-db", "key": "POSTGRES_PASSWORD"}
    assert (_db_value("POSTGRES_USER"), _db_value("POSTGRES_DB"), _db_value("PGDATA")) == ("sbmig", "sbmig", "/pgdata/main")
    assert registrants.DEFAULT_USER == "sbmig_web" and registrants.USER_ENV not in env
    assert "envFrom" not in db
    assert db["command"] == ["/app/deploy/docker/run-postgres.sh"]
    assert [(m["name"], m["mountPath"], m.get("subPath")) for m in db["volumeMounts"]] == [("data", "/pgdata", "pgdata")]
    assert "db-data" not in {m["name"] for m in _containers()["agent"].get("volumeMounts", [])}
    assert "readinessProbe" not in db and "startupProbe" not in db      # the page stays reachable while it starts


def test_the_two_containers_run_the_web_image_and_exec_without_c_reaches_agent():
    containers = _containers()
    assert list(containers) == ["agent", "db"]
    assert containers["agent"]["image"] == containers["db"]["image"]
    assert "/sbmig-web:" in containers["agent"]["image"]
    annotations = _deployment()["spec"]["template"]["metadata"]["annotations"]
    assert annotations["kubectl.kubernetes.io/default-container"] == "agent"
    for name in ("80-build-job.template.yaml", "81-web-job.template.yaml"):
        assert "/sbmig-build:" in (K8S / name).read_text(encoding="utf-8"), name


def test_no_manifest_and_no_operator_line_makes_a_service_for_the_database():
    """The database answers only inside the web pod. The old file 60 is gone; the operator text applies no such file
    and deletes the old Service only while moving away from the separate pod."""
    assert not (K8S / "60-postgres.yaml").exists()
    for manifest in sorted(K8S.glob("*.yaml")):
        for doc in yaml.safe_load_all(manifest.read_text(encoding="utf-8")):
            if doc and doc.get("kind") == "Service":
                assert doc["metadata"]["name"] != "sbmig-db", manifest.name
    text = README.read_text(encoding="utf-8")
    assert "60-postgres.yaml" not in text.replace(_sub(_section(8), MOVE_HEADING), "")
    assert "sbmig-db:5432" not in text


def test_no_other_manifest_carries_any_of_the_names():
    for name in ("20-configmap.yaml", "80-build-job.template.yaml", "81-web-job.template.yaml"):
        text = (K8S / name).read_text(encoding="utf-8")
        assert not [n for n in NAMES if n in text], name
        assert "sbmig-web-db" not in text, name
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
    ours = {registrants.HOST_ENV: "127.0.0.1", registrants.PORT_ENV: "5432", registrants.NAME_ENV: "sbmig",
            registrants.USER_ENV: "sbmig_web", registrants.PASSWORD_ENV: "made-up-throwaway-1", "SBMIG_SSO_PERSON_ITEM": "1",
            "SBMIG_SSO_NAME_ITEM": "2"}
    assert env_pin_names(REPO, ["config/artifacts.example.yml"], {**base, **ours}) == before
    # Kubernetes derives SBMIG_DB_* from the Service name; none of ours may take that shape
    assert not [n for n in NAMES if n.startswith("SBMIG_DB_")]


def _check_exec(line: str, allow_old_pod: bool) -> None:
    for m in EXEC.finditer(line):
        target, container, program = m.groups()
        if target == OLD_POD:
            assert allow_old_pod and container is None, line
            continue
        assert target == WEB, line
        if program in DB_PROGRAMS:
            assert container == "db", line          # a database program reaches the engine's container
        else:
            assert container is None, line          # anything else goes to agent, the default container


def test_the_commands_of_readme_sections_8_and_9_name_what_the_manifests_name():
    admin, database = _db_value("POSTGRES_USER"), _db_value("POSTGRES_DB")
    role = registrants.DEFAULT_USER
    ref = _password_ref()
    commands = _commands()
    assert len(commands) >= 10, commands

    # the role and its schema by hand (a data folder that exists), and the Secrets, exactly as measured
    assert f"kubectl -n agent exec -it {WEB} -c db -- createuser -U {admin} -P {role}" in commands
    assert f"kubectl -n agent exec {WEB} -c db -- psql -U {admin} -d {database} -c 'create schema {role} authorization {role}'" in commands
    assert (f"kubectl -n agent create secret generic {ref['name']} --from-literal={ref['key']}='<웹 계정 비밀번호>'"
            in commands)

    seen_web_secret = seen_password = 0
    section_8 = _section(8)
    move = _sub(section_8, MOVE_HEADING)
    everything = ([(ln, False, True) for ln in commands] + [(ln, False, False) for ln in _kubectl(section_8.replace(move, ""))]
                  + [(ln, True, False) for ln in _kubectl(move)])
    for line, in_move, in_9 in everything:
        assert "-n agent" in line or line.startswith(("kubectl apply -f deploy/k8s/",)), line
        _check_exec(line, allow_old_pod=in_move)
        for m in re.finditer(r"-U (\S+)", line):
            assert m.group(1) == admin, line           # every database command runs as the administrator account
        for m in re.finditer(r"-d (\S+)", line):
            assert m.group(1) == database, line
        for m in re.finditer(r"create secret generic (\S+) --from-literal=([A-Z_]+)=", line):
            assert (m.group(1), m.group(2)) in {(ref["name"], ref["key"]), ("sbmig-db", "POSTGRES_PASSWORD")}, line
            seen_web_secret += in_9 and m.group(1) == ref["name"]
        for m in re.finditer(r"\\password (\w+)", line):
            assert m.group(1) in (role, admin), line
            seen_password += in_9 and m.group(1) == role
        for m in re.finditer(r"\\d[un] (\w+)", line):
            assert m.group(1) == role, line
        if "rollout" in line or "scale" in line:
            assert f"deploy/{_deployment()['metadata']['name']}" in line, line
        assert not re.search(r"sts/|statefulset|delete service", line) or in_move, line
    assert seen_web_secret == 2 and seen_password == 1      # made once, replaced once when the password changes
    assert OLD_POD not in section_8.replace(move, "") and OLD_POD not in _section_9()


ROLES_DUMP = "kubectl -n agent exec deploy/sbmig -c db -- pg_dumpall -U sbmig --roles-only > sbmig-roles.sql"
ROLES_RESTORE = "kubectl -n agent exec -i deploy/sbmig -c db -- psql -U sbmig -d sbmig -f - < sbmig-roles.sql"
DB_DUMP = "kubectl -n agent exec deploy/sbmig -c db -- pg_dump --clean --if-exists -U sbmig sbmig > sbmig-db.sql"
DB_RESTORE = "kubectl -n agent exec -i deploy/sbmig -c db -- psql -1 -v ON_ERROR_STOP=1 -U sbmig -d sbmig -f - < sbmig-db.sql"
OLD_ROLES_DUMP = ROLES_DUMP.replace("deploy/sbmig -c db", OLD_POD)
OLD_DB_DUMP = DB_DUMP.replace("deploy/sbmig -c db", OLD_POD)
RESTART = "kubectl -n agent rollout restart deploy/sbmig"
PG_READY = "kubectl -n agent exec deploy/sbmig -c db -- pg_isready -h 127.0.0.1 -U sbmig -d sbmig"


def test_every_pg_isready_of_the_text_asks_over_tcp():
    text = README.read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines() if "pg_isready" in ln and "kubectl" in ln]
    assert len(lines) >= 4, lines
    for line in lines:
        assert PG_READY in line, line


def test_every_backup_takes_the_roles_and_every_restore_puts_them_in_first():
    """A database dump names the web role as the owner of its schema: restored into a new data folder without the role
    it stops at `role "sbmig_web" does not exist` and nothing goes in. A new data folder already holds both roles and
    the empty schema (and the web may have made its table), so the dump is taken with `--clean --if-exists`: the
    restore drops and makes the schema again (measured with Docker: both roles report `already exists`, the row is there)."""
    section_8, section_9 = _section(8), _section(9)
    move = _sub(section_8, MOVE_HEADING)
    assert ROLES_DUMP in section_8 and ROLES_DUMP in section_9
    for text in (section_8, section_9):
        for line in text.splitlines():
            if "pg_dumpall" in line:
                assert "--roles-only" in line, line
            if "pg_dump " in line and "kubectl" in line:
                assert "--clean --if-exists" in line, line
    restores = 0
    move_blocks = _blocks(move)
    for block in _blocks(section_8) + _blocks(section_9):
        dump, roles_dump = (OLD_DB_DUMP, OLD_ROLES_DUMP) if OLD_DB_DUMP in block else (DB_DUMP, ROLES_DUMP)
        for ln in block:
            if "psql" in ln and "< sbmig-db.sql" in ln:
                assert ln == DB_RESTORE, ln           # one transaction, stop at the first error
            if "psql" in ln and "< sbmig-roles.sql" in ln:
                assert ln == ROLES_RESTORE, ln        # no ON_ERROR_STOP: `role … already exists` is expected
            if "pg_dump " in ln:
                assert ln in (DB_DUMP, OLD_DB_DUMP), ln
                assert ln == DB_DUMP or block in move_blocks, ln
        if DB_RESTORE in block:
            restores += 1
            assert ROLES_RESTORE in block, block
            assert block.index(ROLES_RESTORE) < block.index(DB_RESTORE), block
            assert RESTART in block[block.index(DB_RESTORE):], block      # the web pod forgets what it remembered
            if "kubectl -n agent rollout status deploy/sbmig" in block:
                # a freshly started db: the temporary engine of the first initialisation answers on the socket only, so
                # only the TCP form proves the real engine (measured with the web image: the socket form said
                # `accepting connections` while the temporary engine ran, then the engine went down)
                assert block.index(PG_READY) < block.index(ROLES_RESTORE), block
            if roles_dump in block:
                assert block.index(roles_dump) < block.index(ROLES_RESTORE), block
        if dump in block:
            assert roles_dump in block, block
            check = 'grep -c "PostgreSQL database cluster dump complete" sbmig-roles.sql'
            assert check in block and block.index(roles_dump) < block.index(check), block
    assert restores >= 3          # section 8's backup and restore, its new major, and the move from the separate pod
    for text in (section_8, section_9):
        assert 'role "sbmig" already exists' in text and 'role "sbmig_web" already exists' in text


def test_the_move_from_the_separate_pod_deletes_the_statefulset_before_the_web_pod_is_applied():
    (block,) = _blocks(_sub(_section(8), MOVE_HEADING))

    def at(line: str) -> int:
        assert block.count(line) == 1, (line, block)
        return block.index(line)

    dumps = max(at(OLD_DB_DUMP), at(OLD_ROLES_DUMP))
    delete = at("kubectl -n agent delete statefulset sbmig-db")
    service = at("kubectl -n agent delete service sbmig-db")
    apply = at("kubectl apply -f deploy/k8s/40-deployment.yaml")
    restore = at(DB_RESTORE)
    assert dumps < delete < service < apply < at(ROLES_RESTORE) < restore < at(RESTART), block
    assert "delete pvc" not in " ".join(block) and "delete -f" not in " ".join(block)


def test_the_new_major_moves_the_old_data_folder_aside_inside_the_data_volume():
    """The data folder lies in the folder `pgdata` of the data claim: a new major never deletes a claim. The backup is
    taken while the old engine runs, the old folder is moved aside only after the new engine refused it (the `db`
    container then restarts again and again, so the move runs in `agent`, which sees the folder at `/data/pgdata`), and
    the restore waits for the real engine on TCP."""
    text = _section(8)
    (block,) = [b for b in _blocks(text) if any(" mv " in ln and "/data/pgdata/main " in ln for ln in b)]
    (move,) = [ln for ln in block if " mv " in ln]
    assert move.startswith(f"kubectl -n agent exec {WEB} -- mv "), move          # no -c: the default container, agent
    assert re.search(r" /data/pgdata/main /data/pgdata/main-pg\d+$", move), move
    restarts = [i for i, ln in enumerate(block) if ln == RESTART]
    logs = block.index("kubectl -n agent logs deploy/sbmig -c db")
    at_move = block.index(move)
    assert block.index(DB_DUMP) < block.index(ROLES_DUMP) < restarts[0] < logs < at_move < restarts[1]
    assert restarts[1] < block.index(PG_READY) < block.index(ROLES_RESTORE) < block.index(DB_RESTORE) < restarts[-1]
    # the dump comes before anything that changes the data folder: before the first restart that brings the new engine
    first_change = min(restarts[0], at_move)
    assert max(block.index(DB_DUMP), block.index(ROLES_DUMP)) < first_change
    # the old folder is moved aside, never deleted, and no claim is deleted or applied in this block
    assert not [ln for ln in block if re.search(r"(^|\s)rm\s|rmdir|delete ", ln)], block
    joined = " ".join(block)
    assert "pvc" not in joined and "scale " not in joined and "apply -f" not in joined and "10-storage" not in joined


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
    # the lines reach the agent container (no -c), whose data volume is /data and whose output folder is /data/out:
    # the web image's command line says so
    assert " -c " not in line.split(" -- ", 1)[0]
    assert '"--out", "/data/out"' in (REPO / "deploy" / "docker" / "Dockerfile.web").read_text(encoding="utf-8")
    agent_mounts = {m["mountPath"] for m in _containers()["agent"]["volumeMounts"]}
    assert "/data" in agent_mounts


def test_the_thread_dump_line_needs_no_container_and_the_text_says_where_it_goes():
    line = "kubectl -n agent exec deploy/sbmig -- sh -c 'kill -USR1 1'"
    text = _section_9()
    assert line in text
    around = " ".join(text[text.index(line):text.index(line) + 300].split())
    assert "`agent`" in around and "PID 1" in around


def test_the_switch_on_order_is_secrets_then_the_web_deployment_then_the_log():
    """40 uses Recreate: applied without a Secret, the old web pod is gone and the new one cannot start, so the page is
    down until the Secrets exist. Both containers read a Secret: db `sbmig-db` and `sbmig-web-db`, agent `sbmig-web-db`."""
    text = _section_9()
    order = _sub(text, "### 켜는 순서")
    block = _blocks(order)[0]
    ref = _password_ref()

    def at(fragment: str) -> int:
        found = [i for i, line in enumerate(block) if fragment in line]
        assert len(found) == 1, (fragment, block)
        return found[0]

    db_secret = at("create secret generic sbmig-db --from-literal=POSTGRES_PASSWORD=")
    web_secret = at(f"create secret generic {ref['name']} --from-literal={ref['key']}=")
    apply = at("kubectl apply -f deploy/k8s/40-deployment.yaml")
    status = at("kubectl -n agent rollout status deploy/sbmig")
    check = at("logs deploy/sbmig | grep 'registrants:'")
    assert db_secret < web_secret < apply < status < check, block
    assert not [ln for ln in block if "createuser" in ln or "create schema" in ln]      # made at the first initialisation

    # the warning stands right after the block that holds the apply line, and the line before the apply points at it
    raw = order.splitlines()
    apply_raw = next(i for i, line in enumerate(raw) if line.startswith("kubectl apply -f deploy/k8s/40-deployment.yaml"))
    assert "Secret 이 없으면 다음 줄을 치지 않는다" in raw[apply_raw - 1]
    after = order[order.index("```", order.index("```bash") + 3) + 3:].lstrip("\n")
    assert after.startswith("**Secret 없이 40 을 apply 하지 않는다.**"), after[:80]
    assert "Recreate" in after.split("\n\n", 1)[0] and "CreateContainerConfigError" in after.split("\n\n", 1)[0]

    # the delete lines of the runs made before the switch are best typed right before that apply
    before = _sub(text, "### 켜기 전에 올라온 실행")
    assert "`kubectl apply -f deploy/k8s/40-deployment.yaml` 앞에" in before


def test_the_log_check_reads_the_result_line_after_registry_on_and_names_the_wait():
    from sbmig.web.registrants import START_WAIT_S

    check = " ".join(_sub(_section_9(), "### 웹 파드 로그의 `registrants:` 줄").split())
    assert "`registry on` 줄 **바로 다음** 줄을 본다" in check
    assert f"waiting up to {START_WAIT_S:g}s" in check and f"{START_WAIT_S:g} 초" in check
    assert "registrants: ready" in check and "host 127.0.0.1" in check


def test_the_log_samples_are_the_console_lines_kubectl_logs_prints():
    """`kubectl logs` shows the console format (time column `[MM/DD/YY HH:MM:SS]` only where it changes, no logger
    name), not the format of the web log file (`2026-… ,NNN INFO [-] sbmig.web: …`); lines captured from the web image's
    server with its output piped."""
    check = _sub(_section_9(), "### 웹 파드 로그의 `registrants:` 줄")
    samples = [ln for block in re.findall(r"```\n(.*?)```", check, re.S) for ln in block.splitlines() if ln.strip()]
    assert len(samples) >= 7, samples
    for line in samples:
        assert re.match(r"(\[\d\d/\d\d/\d\d \d\d:\d\d:\d\d\]| {19}) (INFO |WARNING) +\[-\] registrants: ", line), line
        assert "sbmig.web" not in line


def test_28p01_is_read_as_a_wrong_password_or_a_missing_role():
    check = " ".join(_sub(_section_9(), "### 웹 파드 로그의 `registrants:` 줄").split())
    bullet = check[check.index("`(DatabaseError 28P01)`"):]
    assert "kubectl -n agent exec deploy/sbmig -c db -- psql -U sbmig -d sbmig -c '\\du sbmig_web'" in bullet
    assert "데이터 폴더가 이미 있을 때" in bullet and "웹 계정의 비밀번호 바꾸기" in bullet


def test_the_one_engine_lines_of_section_8_are_the_lines_the_start_script_prints():
    """The guard's log lines are quoted word for word; only the folder, the seconds and the pod name vary (measured with
    the web image: two containers on one volume, the old engine frozen, a restart after a kill, a new container after
    a kill)."""
    script = (REPO / "deploy" / "docker" / "run-postgres.sh").read_text(encoding="utf-8")
    text = _section(8)
    quoted = [ln.strip() for ln in text.splitlines() if ln.strip().startswith("run-postgres: ")]
    quoted += re.findall(r"`((?:the data volume does not carry file locks|could not open /pgdata/main\.lock|no flock program|"
                         r"SBMIG_POD_UID is not a pod uid|could not write /pgdata/main\.owner|stopped before the engine started|"
                         r"the first initialisation did not finish)[^`]*)`", text)
    assert len(quoted) >= 12, quoted
    variable = r"/pgdata/main(?:\.lock|\.owner|/postmaster\.pid)?|\d+s\b|<uid 앞 8 자>|<n>s"
    for line in quoted:
        for fragment in re.split(variable, line.removeprefix("run-postgres: ")):
            fragment = fragment.strip()
            if len(fragment) > 6:
                assert fragment in script, (fragment, line)
    for name in ("/pgdata/main.lock", "/pgdata/main.owner", "SBMIG_POD_UID"):
        assert name in text
    assert "stopped while waiting" not in text and "<파드 이름>" not in text
