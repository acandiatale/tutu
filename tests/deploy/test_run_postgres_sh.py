"""v2.1z-ej: deploy/docker/run-postgres.sh, the command of the web pod's `db` container.

The engine is not run here (the real proof runs the web image with Docker); these tests run every refusal that
needs no engine with bash (a PG_MAJOR that has no engine folder, a stand-in `id` on PATH for root and for a uid
without a passwd entry), and pin the lines that carry behaviour as whole lines, so a disabled or changed line fails.
Every environment value is hostile text: a refusal names the variable and the rule, never the value."""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "docker" / "run-postgres.sh"
README = ROOT / "deploy" / "README.md"
NO_BASH = shutil.which("bash") is None or os.name == "nt"
NO_ENGINE_MAJOR = "987"        # /usr/lib/postgresql/987 exists nowhere
HOSTILE = "pw 'x' \"y\" \\z $(touch PWNED) ; `id`"


def _lines() -> list[str]:
    return [ln.strip() for ln in SCRIPT.read_text(encoding="utf-8").splitlines()]


def _stand_in_id(tmp_path: Path, uid: str, has_name: bool) -> str:
    bindir = tmp_path / "fakebin"
    bindir.mkdir(exist_ok=True)
    fake = bindir / "id"
    fake.write_text("#!/bin/sh\n"
                    f'case "$1" in -u) echo {uid} ;; -un) {"echo person-a" if has_name else "exit 1"} ;; *) exit 1 ;; esac\n',
                    encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    return str(bindir)


def _run(tmp_path: Path, path_first: str | None = None, **env: str) -> subprocess.CompletedProcess[str]:
    base = {k: v for k, v in os.environ.items() if not k.startswith(("POSTGRES_", "SBMIG_", "PG"))}
    base.update({"PG_MAJOR": NO_ENGINE_MAJOR, "POSTGRES_USER": "sbmig", "POSTGRES_PASSWORD": HOSTILE,
                 "PGDATA": str(tmp_path / "pgdata" / "main")})
    if path_first:
        base["PATH"] = path_first + os.pathsep + base.get("PATH", "")
    base.update(env)
    base = {k: v for k, v in base.items() if v != "<unset>"}
    (tmp_path / "pgdata").mkdir(exist_ok=True)
    return subprocess.run(["bash", str(SCRIPT)], env=base, cwd=str(tmp_path), capture_output=True, text=True,
                          timeout=60, check=False)


def _one_refusal(r: subprocess.CompletedProcess[str], *words: str) -> str:
    assert r.returncode == 2, r.stdout + r.stderr
    lines = r.stderr.strip().splitlines()
    assert len(lines) == 1, r.stderr
    assert lines[0].startswith("run-postgres: ERROR: "), lines
    for w in words:
        assert w in lines[0], (w, lines[0])
    assert r.stdout == ""
    return lines[0]


# --- the lines that carry behaviour, as whole lines -------------------------------------------------------------

@pytest.mark.parametrize("line", [
    # R1
    '[ "$uid" != 0 ] || refuse "this script does not run as root: run it as the image user (uid 1000)"',
    'id -un >/dev/null 2>&1 || refuse "the current uid has no passwd entry: run it as the image user (uid 1000)"',
    # R6: no child inherits the passwords
    "unset POSTGRES_PASSWORD SBMIG_WEBDB_PASSWORD",
    # R3: a folder that cannot be made is one refusal (some file systems answer the access test wrongly)
    'mkdir -m 0700 -- "$init" 2>/dev/null || refuse "the parent folder of PGDATA is not writable for this uid: give the data volume to uid 1000 (fsGroup)"',
    # R3: the admin password through a pipe, every TCP connection with a password, the end of pg_hba.conf checked
    'run_step "$BIN/initdb" -D "$init" --username="$POSTGRES_USER" --pwfile=<(printf \'%s\\n\' "$admin_pw") \\',
    "--auth-local=trust --auth-host=scram-sha-256 --encoding=UTF8 --locale=C.UTF-8 --no-instructions >&2",
    "printf '\\n# run-postgres.sh: every TCP connection needs a password\\nhost all all all scram-sha-256\\n' >> \"$init/pg_hba.conf\"",
    'if [ "$(tail -n 1 "$init/pg_hba.conf")" != "host all all all scram-sha-256" ]; then',
    # R3: the temporary engine has no TCP port and a socket folder of its own
    'temp_sock="$(mktemp -d /tmp/run-postgres.XXXXXX)"',
    '-o "-c listen_addresses=\'\' -c unix_socket_directories=\'$temp_sock\' -c log_min_error_statement=panic -c log_statement=none" start >&2',
    'local psql=("$BIN/psql" -X -q -v ON_ERROR_STOP=1 -h "$temp_sock" -U "$POSTGRES_USER" --no-password)',
    "\\getenv web_pw RUN_POSTGRES_WEB_PW",
    "CREATE ROLE :\"role\" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'web_pw';",
    'CREATE SCHEMA :"role" AUTHORIZATION :"role";',
    # R3: a failure inside the first initialisation stops the temporary engine and says so
    "trap 'on_init_exit' EXIT",
    # R5: TERM and INT are a FAST shutdown (the engine's own SIGTERM is a smart one), QUIT an immediate one
    "trap 'on_stop INT' TERM INT",
    # R10: one handler from the first line; QUIT wins over an earlier TERM; long steps are jobs that are waited for
    'if [ "$1" = QUIT ] || [ -z "$stop_sig" ]; then',
    '"$@" <&0 &',
    'run_step rm -rf -- "$init"',
    "trap 'on_stop QUIT' QUIT",
    # one engine per data folder: a lock the engine inherits, waited for without a limit; the pid-file fallback
    'LOCK_FILE="${PGDATA}.lock"',
    'OWNER_FILE="${PGDATA}.owner"',
    'if [ -z "${SBMIG_POD_UID:-}" ]; then',
    'elif [[ "$SBMIG_POD_UID" =~ ^[A-Za-z0-9-]{1,64}$ ]]; then',
    'me="$SBMIG_POD_UID"',
    "wait_began=$SECONDS",
    'elif { exec 9>>"$LOCK_FILE"; } 2>/dev/null; then',
    'flock_bin="$(command -v flock 2>/dev/null || true)"',
    'if [ -z "$flock_bin" ] || [ ! -x "$flock_bin" ]; then',
    "flock -n -E 75 9 || lock_rc=$?",
    'say "another database container still holds $LOCK_FILE: waiting until it is gone"',
    "run_step flock 9",
    'say "the data volume does not carry file locks ($LOCK_FILE): going on without the lock"',
    'if [ -e "$PGDATA/postmaster.pid" ]; then',
    'if [ -n "$me" ] && [ "$owner" = "$me" ]; then',
    'while [ -e "$PGDATA/postmaster.pid" ] && [ "$((SECONDS - wait_began))" -lt "$TAKEOVER_WAIT_S" ]; do',
    'say "$PGDATA/postmaster.pid is still there ${TAKEOVER_WAIT_S}s after the wait began: taking over: the engine recovers by itself if it was not shut down cleanly"',
    # the owner is written whole, just before the engine starts
    'if ! { printf \'%s\\n\' "$me" > "${OWNER_FILE}.tmp" && mv -f -- "${OWNER_FILE}.tmp" "$OWNER_FILE"; } 2>/dev/null; then',
    # R5: loopback only, and the engine does not inherit the ignored INT / QUIT of a background job
    '( trap - INT QUIT; exec "$BIN/postgres" -D "$PGDATA" -p 5432 -c "listen_addresses=127.0.0.1" ) &',
    # R5: a stop that was asked for is sent again until the engine has ended; the engine's own status at the end
    'kill -s "$stop_sig" "$child" 2>/dev/null || true',
    'wait "$child" 2>/dev/null || status=$?',
    'exit "$status"',
])
def test_a_line_that_carries_behaviour_is_there_whole(line: str):
    assert line in _lines(), line


def test_the_script_is_lf_bash_strict_and_never_reads_the_service_variables():
    raw = SCRIPT.read_bytes()
    assert b"\r" not in raw
    text = raw.decode("utf-8")
    assert text.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in _lines()
    assert "SBMIG_DB_" not in text
    assert "STOPSIGNAL" not in text
    # one engine start, loopback only; no wildcard anywhere
    starts = [ln for ln in _lines() if "exec \"$BIN/postgres\"" in ln or ln.startswith('"$BIN/postgres"')]
    assert len(starts) == 1, starts
    assert "listen_addresses=*" not in text and "listen_addresses='*'" not in text
    # the temporary engine never answers on the normal socket folder, and the script never names it
    assert "/var/run/postgresql" not in text
    # the two passwords: the forward of a stop is INT or QUIT only, never the engine's smart TERM
    assert not [ln for ln in _lines() if re.search(r'on_stop TERM|forward TERM|kill -s TERM "\$child"|kill -TERM "\$child"', ln)]
    # the state the EXIT trap reads is global (a `local` there dies with `unbound variable` under set -u)
    assert not [ln for ln in _lines() if ln.startswith("local") and re.search(r"\b(temp_started|temp_sock|init_running|init)=", ln)]
    for name in ("init_running=0", "temp_started=0", 'temp_sock=""', 'init="${PGDATA}.init"'):
        assert name in _lines(), name


def _readme_section(number: int) -> str:
    text = README.read_text(encoding="utf-8")
    m = re.search(rf"^## {number}\. .*?(?=^## \d+\. |\Z)", text, re.M | re.S)
    assert m, f"README has no heading '## {number}.'"
    return m.group(0)


def test_the_readme_sections_the_script_names_hold_what_it_points_at():
    text = SCRIPT.read_text(encoding="utf-8")
    assert "dump and restore (deploy/README.md §8)" in text
    s8 = _readme_section(8)
    assert "PostgreSQL" in s8.splitlines()[0]
    assert "pg_dump" in s8 and "ON_ERROR_STOP" in s8
    assert "no web role was made (deploy/README.md §9 makes one by hand for a data folder that already exists)" in text
    s9 = _readme_section(9)
    assert "데이터 폴더가 이미 있을 때" in s9 and "createuser" in s9 and "sbmig_web" in s9


# --- refusals, run for real ----------------------------------------------------------------------------------------

@pytest.mark.skipif(NO_BASH, reason="bash required")
@pytest.mark.parametrize("uid, has_name, rule", [
    ("0", True, "this script does not run as root"),
    ("4242", False, "the current uid has no passwd entry"),
])
def test_root_and_a_uid_without_a_passwd_entry_are_refused(tmp_path: Path, uid, has_name, rule):
    _one_refusal(_run(tmp_path, path_first=_stand_in_id(tmp_path, uid, has_name)), rule)
    assert sorted(p.name for p in (tmp_path / "pgdata").iterdir()) == []


@pytest.mark.skipif(NO_BASH, reason="bash required")
@pytest.mark.parametrize("var, value, rule", [
    ("POSTGRES_USER", "<unset>", "POSTGRES_USER is not set"),
    ("POSTGRES_USER", "", "POSTGRES_USER is not set"),
    ("POSTGRES_USER", "Sbmig", "POSTGRES_USER must be"),
    ("POSTGRES_USER", "x;$(touch PWNED)", "POSTGRES_USER must be"),
    ("POSTGRES_USER", "pg_admin", "POSTGRES_USER must be"),
    ("POSTGRES_USER", "a" * 64, "POSTGRES_USER must be"),
    ("POSTGRES_DB", "db\"x", "POSTGRES_DB must be"),
    ("SBMIG_WEBDB_USER", "web user", "SBMIG_WEBDB_USER must be"),
    ("SBMIG_WEBDB_USER", "sbmig", "SBMIG_WEBDB_USER must differ"),
    ("PGDATA", "<unset>", "PGDATA is not set"),
    ("PGDATA", "pgdata/main", "PGDATA must be an absolute path"),
    ("PGDATA", "/pgdata/../etc", "PGDATA must be an absolute path"),
    ("PGDATA", "/pgdata/main/", "PGDATA must be an absolute path"),
    ("PGDATA", "/pgdata/ma in", "PGDATA must be an absolute path"),
    ("PG_MAJOR", "<unset>", "PG_MAJOR is not set"),
    ("PG_MAJOR", "17;id", "PG_MAJOR must be a number"),
    ("POSTGRES_PASSWORD", "first\nsecond", "POSTGRES_PASSWORD must not hold a newline"),
    ("POSTGRES_PASSWORD", "", "POSTGRES_PASSWORD is not set: it is required at the first initialisation"),
    ("SBMIG_WEBDB_PASSWORD", "first\r\nsecond", "SBMIG_WEBDB_PASSWORD must not hold a newline"),
])
def test_a_missing_or_malformed_value_is_refused_in_one_line_without_the_value(tmp_path: Path, var, value, rule):
    line = _one_refusal(_run(tmp_path, **{var: value}), var, rule)
    if value not in ("", "<unset>"):
        for part in value.splitlines():
            assert part not in line.replace(f"{var} ", ""), (part, line)
    assert not (tmp_path / "PWNED").exists()
    assert sorted(p.name for p in (tmp_path / "pgdata").iterdir()) == []


@pytest.mark.skipif(NO_BASH, reason="bash required")
@pytest.mark.parametrize("var, value", [
    *[(v, name) for v in ("POSTGRES_USER", "SBMIG_WEBDB_USER")
      for name in ("public", "none", "current_user", "current_role", "session_user", "user")],
    ("POSTGRES_DB", "template0"),
    ("POSTGRES_DB", "template1"),
])
def test_names_postgresql_reserves_are_refused_before_anything_is_made(tmp_path: Path, var, value):
    env = {var: value}
    if var == "POSTGRES_USER":
        env["POSTGRES_DB"] = "sbmig"
    line = _one_refusal(_run(tmp_path, **env), var, "must not be")
    assert "template0 or template1" in line if var == "POSTGRES_DB" else "reserves for roles" in line
    assert sorted(p.name for p in (tmp_path / "pgdata").iterdir()) == []


@pytest.mark.skipif(NO_BASH, reason="bash required")
def test_no_engine_folder_for_the_major(tmp_path: Path):
    _one_refusal(_run(tmp_path), "this image holds no PostgreSQL engine", f"PG_MAJOR={NO_ENGINE_MAJOR}",
                 f"/usr/lib/postgresql/{NO_ENGINE_MAJOR}/bin")
    assert not (tmp_path / "PWNED").exists()
    assert sorted(p.name for p in (tmp_path / "pgdata").iterdir()) == []


@pytest.mark.skipif(NO_BASH, reason="bash required")
def test_a_data_folder_of_another_major_is_refused_before_anything_else(tmp_path: Path):
    data = tmp_path / "pgdata" / "main"
    data.mkdir(parents=True)
    (data / "PG_VERSION").write_text("16\n", encoding="utf-8")
    data.chmod(0o750)
    _one_refusal(_run(tmp_path), "made by PostgreSQL 16", f"runs PostgreSQL {NO_ENGINE_MAJOR}",
                 "dump and restore (deploy/README.md §8)")
    assert (data / "PG_VERSION").read_text(encoding="utf-8") == "16\n"
    # a PG_VERSION that is not a number is not echoed
    (data / "PG_VERSION").write_text("$(touch PWNED)\n", encoding="utf-8")
    line = _one_refusal(_run(tmp_path), "made by PostgreSQL (unreadable)")
    assert "PWNED" not in line and not (tmp_path / "PWNED").exists()


@pytest.mark.skipif(NO_BASH, reason="bash required")
def test_the_parent_folder_must_be_there(tmp_path: Path):
    _one_refusal(_run(tmp_path, PGDATA=str(tmp_path / "nomount" / "main")), "parent folder of PGDATA does not exist")
    assert not (tmp_path / "nomount").exists()


@pytest.mark.skipif(NO_BASH or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="bash, and not root")
@pytest.mark.parametrize("mode, rule", [(0o000, "is not searchable for this uid"), (0o500, "is not writable for this uid")])
def test_a_parent_folder_this_uid_cannot_use_is_refused_in_one_line(tmp_path: Path, mode, rule):
    parent = tmp_path / "ro"
    parent.mkdir()
    parent.chmod(mode)
    try:
        _one_refusal(_run(tmp_path, PGDATA=str(parent / "main")), "parent folder of PGDATA", rule)
    finally:
        parent.chmod(0o700)
    assert sorted(p.name for p in parent.iterdir()) == []


@pytest.mark.skipif(NO_BASH, reason="bash required")
def test_a_pgdata_that_is_not_ours_is_refused_with_its_own_sentence(tmp_path: Path):
    pg = tmp_path / "pgdata"
    pg.mkdir()
    (tmp_path / "elsewhere").mkdir()
    (pg / "link").symlink_to(tmp_path / "elsewhere")
    _one_refusal(_run(tmp_path, PGDATA=str(pg / "link")), "PGDATA is a symbolic link")
    (pg / "afile").write_text("x", encoding="utf-8")
    _one_refusal(_run(tmp_path, PGDATA=str(pg / "afile")), "PGDATA exists and is not a folder")
    (pg / "full").mkdir()
    (pg / "full" / "someone-elses-file").write_text("x", encoding="utf-8")
    _one_refusal(_run(tmp_path, PGDATA=str(pg / "full")), "PGDATA exists, is not empty and holds no PG_VERSION")
    assert sorted(p.name for p in (pg / "full").iterdir()) == ["someone-elses-file"]
    assert sorted(p.name for p in pg.iterdir()) == ["afile", "full", "link"]
    assert sorted(p.name for p in (tmp_path / "elsewhere").iterdir()) == []


def test_the_wait_loop_resends_a_stop_until_the_engine_has_ended():
    """A stop signal can be lost while the engine starts; the loop sends it again every second until the engine ends."""
    text = SCRIPT.read_text(encoding="utf-8")
    loop = """while engine_alive; do
    if [ -z "$stop_sig" ]; then
        # 엔진이 끝나거나 신호가 오면 돌아온다.
        last_rc=0
        wait "$child" || last_rc=$?
    else
        kill -s "$stop_sig" "$child" 2>/dev/null || true
        sleep 1 &
        wait "$!" || true
    fi
done
"""
    assert loop in text
    assert text.index('child=$!') < text.index(loop) < text.index('wait "$child" 2>/dev/null || status=$?')


def test_the_lock_and_the_takeover_wait_come_before_anything_touches_the_data_folder():
    text = SCRIPT.read_text(encoding="utf-8")
    lock = text.index('elif { exec 9>>"$LOCK_FILE"; } 2>/dev/null; then')
    pid_wait = text.index('if [ -e "$PGDATA/postmaster.pid" ]; then')
    # the function body is defined earlier; what matters is where it is CALLED, and where the engine starts
    assert lock < pid_wait < text.index("\n    first_init\n") < text.index('exec "$BIN/postgres"')
    assert lock < text.index('chmod 0700 "$PGDATA"')
    # nothing removes the lock file
    assert not [ln for ln in _lines() if "LOCK_FILE" in ln and re.search(r"\brm\b|unlink", ln)]


def test_the_takeover_wait_is_longer_than_the_web_pods_grace_period():
    m = re.search(r"^TAKEOVER_WAIT_S=(\d+)$", SCRIPT.read_text(encoding="utf-8"), re.M)
    assert m, "TAKEOVER_WAIT_S"
    manifest = (ROOT / "deploy" / "k8s" / "40-deployment.yaml").read_text(encoding="utf-8")
    grace = re.findall(r"^\s*terminationGracePeriodSeconds:\s*(\d+)", manifest, re.M)
    assert grace, "40-deployment.yaml has no terminationGracePeriodSeconds"
    assert int(m.group(1)) > max(int(g) for g in grace), (m.group(1), grace)


def test_the_owner_is_written_after_the_waits_and_right_before_the_engine():
    text = SCRIPT.read_text(encoding="utf-8")
    owner_write = text.index('printf \'%s\\n\' "$me" > "${OWNER_FILE}.tmp"')
    assert text.index("# R3: 처음 초기화다") < text.index("\n    first_init\n") < owner_write < text.index('exec "$BIN/postgres"')
    # one deadline for the whole wait, counted from the start of the lock wait
    assert text.index("wait_began=$SECONDS") < text.index('elif { exec 9>>"$LOCK_FILE"; } 2>/dev/null; then')
    assert text.count("wait_began=") == 1


# --- the script RUN with stand-ins for the engine programs ------------------------------------------------------
# The engine folder is given through RUN_POSTGRES_TEST_BIN (the manifest never sets it: pinned below). `flock` is a
# stand-in on PATH that locks the inherited descriptor with fcntl.flock, so the lock is real on this PC too. The
# script reads /proc to see whether the engine still runs; where there is no /proc (this Mac) it uses `kill -0`:
# the /proc branch is run only in the web image (Docker proofs), and pinned here by its lines.

import signal  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402

# Python, not bash: bash 3.2 (this Mac) cannot take back the INT / QUIT a background job ignores, the image's bash 5
# can (proved in the image); the engine itself installs its own handlers as PostgreSQL does.
STANDIN_POSTGRES = """#!{python}
import os, signal, sys, time
d = sys.argv[sys.argv.index("-D") + 1]
log = os.environ["STANDIN_LOG"]
def note(text):
    with open(log, "a") as f:
        f.write(text + "\\n")
note("engine-start " + d)
with open(os.path.join(d, "postmaster.pid"), "w") as f:
    f.write(str(os.getpid()) + "\\n")
first_int = [True]
def end(code):
    try:
        os.remove(os.path.join(d, "postmaster.pid"))
    except OSError:
        pass
    sys.exit(code)
def on_int(*_):
    note("engine-got INT")
    if os.environ.get("STANDIN_SLOW_FAST"):      # a fast shutdown that does not end: only QUIT ends it
        return
    end(0)
def on_quit(*_):
    note("engine-got QUIT")
    end(3)
def on_term(*_):
    note("engine-got TERM")
    end(0)
signal.signal(signal.SIGINT, on_int)
signal.signal(signal.SIGQUIT, on_quit)
signal.signal(signal.SIGTERM, on_term)
while True:
    time.sleep(0.05)
"""
STANDIN_INITDB = r"""#!/usr/bin/env bash
D=""
for a in "$@"; do case "$a" in --pwfile=*) cat "${a#--pwfile=}" > /dev/null ;; esac; done
while [ $# -gt 0 ]; do case "$1" in -D) D="$2"; shift 2 ;; *) shift ;; esac; done
echo "initdb-start $D" >> "$STANDIN_LOG"
if [ -n "${STANDIN_SLOW_INITDB:-}" ]; then sleep "$STANDIN_SLOW_INITDB"; fi
echo "${STANDIN_MAJOR}" > "$D/PG_VERSION"
printf 'local all all trust\nhost all all 127.0.0.1/32 scram-sha-256\n' > "$D/pg_hba.conf"
"""
STANDIN_PG_CTL = r"""#!/usr/bin/env bash
D=""; action=""
for a in "$@"; do case "$a" in start|stop) action="$a" ;; esac; done
while [ $# -gt 0 ]; do case "$1" in -D) D="$2"; shift 2 ;; -o) echo "pg_ctl-o $2" >> "$STANDIN_LOG"; shift 2 ;; *) shift ;; esac; done
echo "pg_ctl-$action $D" >> "$STANDIN_LOG"
if [ "$action" = start ]; then
    echo 4242 > "$D/postmaster.pid"
    if [ -n "${STANDIN_SLOW_PG_CTL:-}" ]; then sleep "$STANDIN_SLOW_PG_CTL"; fi
else
    rm -f "$D/postmaster.pid"
fi
"""
STANDIN_PSQL = r"""#!/usr/bin/env bash
cat > /dev/null
echo "psql $*" >> "$STANDIN_LOG"
"""
STANDIN_FLOCK = """#!{python}
import fcntl, sys
args, nonblock, conflict = sys.argv[1:], False, 1
while args and args[0].startswith("-"):
    a = args.pop(0)
    if a == "-n":
        nonblock = True
    elif a == "-E":
        conflict = int(args.pop(0))
    elif a == "-u":
        fcntl.flock(int(args[0]), fcntl.LOCK_UN)
        sys.exit(0)
try:
    fcntl.flock(int(args[0]), fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblock else 0))
except BlockingIOError:
    sys.exit(conflict)
"""
STANDIN_SLOW_RM = r"""#!/usr/bin/env bash
echo "rm-start" >> "$STANDIN_LOG"
sleep "${STANDIN_SLOW_RM:-0}"
exec /bin/rm "$@"
"""
# The script asks for /tmp/run-postgres.XXXXXX (right for the image). On this PC a stand-in makes that folder under
# the test's own folder, so a run that is killed or times out leaves nothing in /tmp.
STANDIN_MKTEMP = r"""#!/usr/bin/env bash
echo "mktemp $*" >> "$STANDIN_LOG"
if [ "$1" = -d ] && [ "$2" = /tmp/run-postgres.XXXXXX ]; then
    exec {real} -d "$STANDIN_TMP/run-postgres.XXXXXX"
fi
exec {real} "$@"
"""
# A stand-in that stops the script between two steps: it sends TERM to the script (its parent), then does its work
# and returns 0, so only a look for a stop AFTER it can end the script.
STANDIN_STOPPING = r"""#!/usr/bin/env bash
case " $* " in *"$STANDIN_STOP_WHEN"*) echo "stop-sent-by-{name} $*" >> "$STANDIN_LOG"; kill -TERM "$PPID" ;; esac
exec {real} "$@"
"""
POD_A = "11111111-aaaa-4aaa-8aaa-000000000001"
POD_B = "22222222-bbbb-4bbb-8bbb-000000000002"


def _default_signals() -> None:
    """INT and QUIT at their default, as PID 1 of a container has them (a test runner may start us with them ignored,
    and bash cannot trap a signal that was ignored when it started)."""
    for sig in (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM):
        signal.signal(sig, signal.SIG_DFL)


class Run:
    """One run of the script with stand-ins; its stderr goes to a file."""

    def __init__(self, tmp: Path, name: str, **env: str):
        self.tmp, self.err_path = tmp, tmp / f"{name}.err"
        base = {k: v for k, v in os.environ.items() if not k.startswith(("POSTGRES_", "SBMIG_", "PG", "STANDIN_"))}
        base.update({"PG_MAJOR": "17", "POSTGRES_USER": "sbmig", "POSTGRES_PASSWORD": HOSTILE,
                     "SBMIG_WEBDB_PASSWORD": "throwaway web 'pw'", "PGDATA": str(tmp / "pgdata" / "main"),
                     "RUN_POSTGRES_TEST_BIN": str(tmp / "engine"), "STANDIN_LOG": str(tmp / "standin.log"),
                     "STANDIN_MAJOR": "17", "SBMIG_POD_UID": POD_A, "STANDIN_TMP": str(tmp / "tmp"),
                     "PATH": f"{tmp / 'tools'}{os.pathsep}{base.get('PATH', '')}"})
        base.update(env)
        base = {k: v for k, v in base.items() if v != "<unset>"}
        self.err = open(self.err_path, "w", encoding="utf-8")
        self.p = subprocess.Popen([shutil.which("bash"), str(SCRIPT)], env=base, cwd=str(tmp), stdout=subprocess.DEVNULL,
                                  stderr=self.err, start_new_session=True, preexec_fn=_default_signals)

    def text(self) -> str:
        return self.err_path.read_text(encoding="utf-8")

    def wait_for(self, needle: str, seconds: float = 15) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if needle in self.text() or needle in _standin_log(self.tmp):
                return
            if self.p.poll() is not None:
                break
            time.sleep(0.05)
        raise AssertionError(f"not seen: {needle!r}\n--- stderr\n{self.text()}\n--- stand-ins\n{_standin_log(self.tmp)}")

    def stop(self, sig: int = signal.SIGTERM, seconds: float = 15) -> tuple[int, float]:
        t0 = time.monotonic()
        self.p.send_signal(sig)
        rc = self.p.wait(timeout=seconds)
        return rc, time.monotonic() - t0

    def close(self) -> None:
        if self.p.poll() is None:
            os.killpg(self.p.pid, signal.SIGKILL)
            self.p.wait()
        self.err.close()


def _standin_log(tmp: Path) -> str:
    p = tmp / "standin.log"
    return p.read_text(encoding="utf-8") if p.exists() else ""


@pytest.fixture
def stand_ins(tmp_path: Path) -> Path:
    if NO_BASH:
        pytest.skip("bash required")
    engine, tools = tmp_path / "engine", tmp_path / "tools"
    engine.mkdir()
    tools.mkdir()
    for folder, name, body in ((engine, "postgres", STANDIN_POSTGRES.format(python=sys.executable)), (engine, "initdb", STANDIN_INITDB),
                               (engine, "pg_ctl", STANDIN_PG_CTL), (engine, "psql", STANDIN_PSQL),
                               (tools, "flock", STANDIN_FLOCK.format(python=sys.executable))):
        f = folder / name
        f.write_text(body, encoding="utf-8")
        f.chmod(0o755)
    mk = tools / "mktemp"
    mk.write_text(STANDIN_MKTEMP.replace("{real}", shutil.which("mktemp")), encoding="utf-8")
    mk.chmod(0o755)
    (tmp_path / "tmp").mkdir()
    (tmp_path / "pgdata").mkdir()
    return tmp_path


def _stopping_stand_in(tmp: Path, name: str) -> None:
    f = tmp / "tools" / name
    f.write_text(STANDIN_STOPPING.replace("{real}", shutil.which(name)).replace("{name}", name), encoding="utf-8")
    f.chmod(0o755)


def _lock_is_held(lock: Path) -> bool:
    import fcntl
    with open(lock, "a") as f:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        return False


def test_the_manifest_never_gives_the_test_engine_folder():
    for f in (ROOT / "deploy" / "k8s").glob("*.yaml"):
        assert "RUN_POSTGRES_TEST_BIN" not in f.read_text(encoding="utf-8"), f


def test_a_first_start_initialises_runs_the_engine_holding_the_lock_and_writes_the_pod_uid(stand_ins: Path):
    r = Run(stand_ins, "a")
    try:
        r.wait_for("engine-start")
        lock = stand_ins / "pgdata" / "main.lock"
        # the engine HOLDS the lock while it runs (an `exec 9>&-` or `flock -u 9` before the start releases it)
        assert _lock_is_held(lock)
        assert (stand_ins / "pgdata" / "main.owner").read_text(encoding="utf-8") == POD_A + "\n"
        assert (stand_ins / "pgdata" / "main" / "PG_VERSION").is_file()
        assert not (stand_ins / "pgdata" / "main.init").exists()
        # the temporary engine had a socket folder of its own, and it is gone
        assert "mktemp -d /tmp/run-postgres.XXXXXX" in _standin_log(stand_ins)     # what the image gets
        sock = re.search(r"unix_socket_directories='([^']+)'", _standin_log(stand_ins)).group(1)
        assert sock.startswith(str(stand_ins / "tmp" / "run-postgres.")) and not Path(sock).exists()
        # the web password never reaches a command line
        assert "throwaway" not in _standin_log(stand_ins)
        rc, took = r.stop()
        assert rc == 0 and took < 5, (rc, took, r.text())
        assert "engine-got INT" in _standin_log(stand_ins)          # TERM to the script = INT (fast) to the engine
        assert not _lock_is_held(lock)
    finally:
        r.close()


def test_a_second_script_on_the_same_folder_waits_for_the_lock_and_starts_no_engine(stand_ins: Path):
    a = Run(stand_ins, "a")
    b = None
    try:
        a.wait_for("engine-start")
        b = Run(stand_ins, "b", SBMIG_POD_UID=POD_B)
        b.wait_for("another database container still holds")
        time.sleep(1.5)
        assert _standin_log(stand_ins).count("engine-start") == 1
        assert b.p.poll() is None
        a.stop()
        b.wait_for("is ours")
        deadline = time.monotonic() + 10
        while _standin_log(stand_ins).count("engine-start") < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert _standin_log(stand_ins).count("engine-start") == 2, b.text()
        assert "postmaster.pid exists" not in b.text()      # a clean stop removed the pid file: no wait
    finally:
        a.close()
        if b:
            b.close()


def test_quit_wins_over_an_earlier_term(stand_ins: Path):
    r = Run(stand_ins, "a", STANDIN_SLOW_FAST="1")       # the engine does not end on INT (a fast shutdown that hangs)
    try:
        r.wait_for("engine-start")
        r.p.send_signal(signal.SIGTERM)
        r.wait_for("engine-got INT")
        r.p.send_signal(signal.SIGQUIT)
        try:
            rc = r.p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            rc = None
        log = _standin_log(stand_ins)
        assert "engine-got QUIT" in log, log
        assert rc == 3, (rc, r.text())                    # the script ends with the engine's own status
    finally:
        r.close()


def test_a_left_over_init_folder_is_removed_and_the_initialisation_begins_again(stand_ins: Path):
    left = stand_ins / "pgdata" / "main.init"
    left.mkdir()
    (left / "half-written").write_text("x", encoding="utf-8")
    r = Run(stand_ins, "a")
    try:
        r.wait_for("engine-start")
        assert "removing " + str(left) + ", left by a first initialisation that did not finish" in r.text()
        assert not left.exists() and (stand_ins / "pgdata" / "main" / "PG_VERSION").is_file()
    finally:
        r.close()


@pytest.mark.parametrize("phase, env, wait_for", [
    ("stale removal", {"STANDIN_SLOW_RM": "20"}, "rm-start"),
    ("initdb", {"STANDIN_SLOW_INITDB": "20"}, "initdb-start"),
    ("temporary engine start", {"STANDIN_SLOW_PG_CTL": "20"}, "pg_ctl-start"),
])
def test_a_stop_before_the_engine_ends_the_script_at_once_and_no_engine_starts(stand_ins: Path, phase, env, wait_for):
    if phase == "stale removal":
        (stand_ins / "pgdata" / "main.init").mkdir()
        rm = stand_ins / "tools" / "rm"
        rm.write_text(STANDIN_SLOW_RM, encoding="utf-8")
        rm.chmod(0o755)
    r = Run(stand_ins, "a", **env)
    try:
        r.wait_for(wait_for)
        rc, took = r.stop()
        assert rc == 143 and took < 5, (phase, rc, took, r.text())
        lines = [ln for ln in r.text().splitlines() if ln.startswith("run-postgres: stopped before the engine started")]
        assert len(lines) == 1, r.text()
        assert "engine-start" not in _standin_log(stand_ins)
        assert "starting PostgreSQL" not in r.text()
        assert not (stand_ins / "pgdata" / "main").exists()
        assert "ERROR" not in r.text()
        if phase == "temporary engine start":
            assert "pg_ctl-stop" in _standin_log(stand_ins)       # the temporary engine is stopped
    finally:
        r.close()


def _existing_data(tmp: Path, owner: str | None) -> None:
    data = tmp / "pgdata" / "main"
    data.mkdir()
    (data / "PG_VERSION").write_text("17\n", encoding="utf-8")
    (data / "postmaster.pid").write_text("12345\n", encoding="utf-8")     # left by an engine that was killed
    if owner is not None:
        (tmp / "pgdata" / "main.owner").write_text(owner + "\n", encoding="utf-8")


def test_a_pid_file_of_this_pod_is_no_reason_to_wait(stand_ins: Path):
    _existing_data(stand_ins, POD_A)
    r = Run(stand_ins, "a")
    try:
        r.wait_for("engine-start", seconds=5)
        assert "was left by an engine of this pod (pod uid 11111111...): no wait" in r.text()
        assert POD_A not in r.text()                     # only the first 8 characters are printed
    finally:
        r.close()


@pytest.mark.parametrize("owner, env", [
    (POD_B, {}),                                 # another pod
    (None, {}),                                  # no owner file
    (POD_A, {"SBMIG_POD_UID": "<unset>"}),       # this container does not know its pod
    (POD_A, {"SBMIG_POD_UID": "x y;$(id)"}),     # not a uid: treated as not set
])
def test_a_pid_file_of_another_or_an_unknown_pod_is_waited_for_and_a_stop_ends_the_wait(stand_ins: Path, owner, env):
    _existing_data(stand_ins, owner)
    r = Run(stand_ins, "a", **env)
    try:
        r.wait_for("waiting up to")
        assert "left by another pod or an unknown one" in r.text()
        time.sleep(1.2)
        assert "engine-start" not in _standin_log(stand_ins)
        rc, took = r.stop()
        assert rc == 143 and took < 5, (rc, took, r.text())
        assert "run-postgres: stopped before the engine started: nothing was changed" in r.text()
        if "SBMIG_POD_UID" in env and env["SBMIG_POD_UID"] != "<unset>":
            assert "SBMIG_POD_UID is not a pod uid" in r.text() and "$(id)" not in r.text()
        # an unknown pod never writes the owner file
        assert (stand_ins / "pgdata" / "main.owner").exists() == (owner is not None)
    finally:
        r.close()


def test_the_takeover_wait_is_set_once():
    assert len([ln for ln in _lines() if ln.startswith("TAKEOVER_WAIT_S=")]) == 1
    assert "TAKEOVER_WAIT_S=75" in _lines()


def test_a_missing_flock_program_and_a_lock_file_that_cannot_be_opened_get_one_line_each(stand_ins: Path):
    (stand_ins / "tools" / "flock").rename(stand_ins / "tools" / "flock.off")
    tools = stand_ins / "tools"
    # a PATH with the programs the script needs and no flock
    for name in ("bash", "env", "id", "head", "tail", "tr", "dirname", "ls", "rm", "mkdir", "mktemp", "chmod", "mv",
                 "sync", "sleep", "grep", "cat", "rmdir"):
        target = shutil.which(name)
        if target and not (tools / name).exists():
            (tools / name).symlink_to(target)
    r = Run(stand_ins, "a", PATH=str(tools))
    try:
        r.wait_for("engine-start")
        assert "run-postgres: no flock program in this image: going on without the lock" in r.text()
        assert "does not carry file locks" not in r.text() and "command not found" not in r.text()
    finally:
        r.close()
    (tools / "flock.off").rename(tools / "flock")
    # data folder exists, its parent cannot be written: the lock file cannot be made
    parent = stand_ins / "pgdata"
    (parent / "main.lock").exists() and (parent / "main.lock").rename(parent / "old-lock")
    (parent / "main.owner").exists() and (parent / "main.owner").rename(parent / "old-owner")
    (parent / "main" / "postmaster.pid").exists() and (parent / "main" / "postmaster.pid").rename(parent / "old-pid")
    (stand_ins / "standin.log").rename(stand_ins / "standin-first-run.log")
    parent.chmod(0o500)
    try:
        r = Run(stand_ins, "b")
        r.wait_for("engine-start")
        text = r.text()
        assert f"run-postgres: could not open {parent / 'main.lock'}: going on without the lock" in text
        assert not re.search(r"line \d+:", text), text           # no bare shell error
        r.stop()
        r.close()
    finally:
        parent.chmod(0o700)


def test_without_a_pod_uid_no_owner_is_written(stand_ins: Path):
    r = Run(stand_ins, "a", SBMIG_POD_UID="<unset>")
    try:
        r.wait_for("engine-start")
        assert not (stand_ins / "pgdata" / "main.owner").exists()
        assert not (stand_ins / "pgdata" / "main.owner.tmp").exists()
    finally:
        r.close()


def test_the_host_name_is_never_the_pod_identity(stand_ins: Path):
    """A pod template may set `hostname:`; then every pod has the same host name. Only SBMIG_POD_UID counts."""
    import socket
    _existing_data(stand_ins, socket.gethostname())
    r = Run(stand_ins, "a", SBMIG_POD_UID="<unset>", HOSTNAME=socket.gethostname())
    try:
        r.wait_for("waiting up to")
        assert "was left by an engine of this pod" not in r.text()
    finally:
        r.close()
    assert "HOSTNAME" not in SCRIPT.read_text(encoding="utf-8")


def test_the_last_look_for_a_stop_comes_right_before_the_engine_starts():
    text = SCRIPT.read_text(encoding="utf-8")
    assert ('stop_if_asked\nsay "starting PostgreSQL $PG_MAJOR on 127.0.0.1 port 5432 with $PGDATA"\n'
            '( trap - INT QUIT; exec "$BIN/postgres"') in text


def test_a_flock_that_cannot_be_run_counts_as_missing(stand_ins: Path):
    f = stand_ins / "tools" / "flock"
    f.chmod(0o644)                                  # found on PATH, but not a program
    r = Run(stand_ins, "a")
    try:
        r.wait_for("engine-start")
        assert "run-postgres: no flock program in this image: going on without the lock" in r.text()
        assert not re.search(r"line \d+:|Permission denied", r.text()), r.text()
    finally:
        r.close()


def test_a_stop_is_recorded_from_the_first_command_on():
    """PID 1 ignores a signal it has no handler for: the first commands of the script set one (R10)."""
    code = [ln for ln in _lines() if ln and not ln.startswith("#")]
    assert code[:4] == ['child=""', 'stop_sig=""', "trap 'stop_sig=\"${stop_sig:-INT}\"' TERM INT",
                        "trap 'stop_sig=QUIT' QUIT"], code[:4]
    assert code.index("trap 'on_stop INT' TERM INT") < code.index("stop_if_asked")



def test_a_missing_pod_uid_is_said_once_at_every_start(stand_ins: Path):
    line = ("run-postgres: SBMIG_POD_UID is not set: after an unclean end a restart of this pod's container waits up "
            "to 75s like a new pod; set it in deploy/k8s/40-deployment.yaml (the db container, fieldRef metadata.uid)")
    r = Run(stand_ins, "first", SBMIG_POD_UID="<unset>")            # a first start
    try:
        r.wait_for("engine-start")
        assert r.text().count(line) == 1, r.text()
        r.stop()
    finally:
        r.close()
    for name, env in (("empty", {"SBMIG_POD_UID": ""}), ("set", {})):
        r = Run(stand_ins, name, **env)
        try:
            r.wait_for("starting PostgreSQL")
            assert r.text().count(line) == (1 if name == "empty" else 0), r.text()
            assert "SBMIG_POD_UID is not a pod uid" not in r.text()
            r.stop()
        finally:
            r.close()


def test_a_stop_between_stopping_the_temporary_engine_and_the_rename_keeps_the_folder_unmade(stand_ins: Path):
    """The stop arrives while `rm` removes the temporary socket folder: no run_step is running, only the look after
    the temporary engine's stop can end the script before the rename."""
    _stopping_stand_in(stand_ins, "rm")
    r = Run(stand_ins, "a", STANDIN_STOP_WHEN=str(stand_ins / "tmp" / "run-postgres."))
    try:
        rc = r.p.wait(timeout=20)
        assert "stop-sent-by-rm" in _standin_log(stand_ins), _standin_log(stand_ins)
        assert rc == 143, (rc, r.text())
        assert ("run-postgres: stopped before the engine started: the first initialisation did not finish: "
                f"{stand_ins / 'pgdata' / 'main'} was not made, the next start begins again") in r.text(), r.text()
        assert not (stand_ins / "pgdata" / "main").exists() and (stand_ins / "pgdata" / "main.init").is_dir()
        assert "engine-start" not in _standin_log(stand_ins) and "starting PostgreSQL" not in r.text()
    finally:
        r.close()


def test_a_stop_between_the_initialisation_and_the_engine_start_starts_no_engine(stand_ins: Path):
    """The stop arrives while `chmod` puts the new data folder to 0700, after the last step of the initialisation:
    only the last look before the engine start can keep the engine from starting."""
    _stopping_stand_in(stand_ins, "chmod")
    data = stand_ins / "pgdata" / "main"
    r = Run(stand_ins, "a", STANDIN_STOP_WHEN=f" {data} ")
    try:
        rc = r.p.wait(timeout=20)
        assert "stop-sent-by-chmod" in _standin_log(stand_ins), _standin_log(stand_ins)
        assert rc == 143, (rc, r.text())
        assert (f"run-postgres: stopped before the engine started: the first initialisation is done ({data}) and the "
                "engine was not started") in r.text(), r.text()
        assert "engine-start" not in _standin_log(stand_ins) and "starting PostgreSQL" not in r.text()
    finally:
        r.close()


def test_a_stop_between_steps_of_a_later_start_starts_no_engine(stand_ins: Path):
    """An existing data folder: the stop arrives during `chmod 0700` of it, right before the engine would start."""
    data = stand_ins / "pgdata" / "main"
    data.mkdir()
    (data / "PG_VERSION").write_text("17\n", encoding="utf-8")
    _stopping_stand_in(stand_ins, "chmod")
    r = Run(stand_ins, "a", STANDIN_STOP_WHEN=f" {data} ")
    try:
        rc = r.p.wait(timeout=20)
        assert rc == 143, (rc, r.text())
        assert "run-postgres: stopped before the engine started: nothing was changed" in r.text(), r.text()
        assert "engine-start" not in _standin_log(stand_ins)
    finally:
        r.close()
