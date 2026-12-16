#!/usr/bin/env bash
# 웹 파드 db 컨테이너의 명령이다. 웹 이미지 안의 PostgreSQL 엔진을 uid 1000 으로 띄운다.
# 환경 변수 이름은 공식 postgres 이미지와 같다. 매니페스트(40)가 그 이름으로 값을 준다.
#   POSTGRES_USER        관리자 계정이다. 꼭 있어야 한다. 이 데이터베이스의 superuser 가 된다.
#   POSTGRES_DB          처음 만들 데이터베이스다. 비우면 POSTGRES_USER 와 같은 이름이다.
#   POSTGRES_PASSWORD    관리자 비밀번호다. 처음 초기화할 때 꼭 있어야 한다.
#   PGDATA               데이터 폴더의 절대 경로다. 꼭 있어야 한다. 그 부모 폴더는 데이터 볼륨의 pgdata 폴더를 마운트한 자리다.
#   SBMIG_WEBDB_USER     웹이 쓰는 계정이다. 비우면 sbmig_web 이다.
#   SBMIG_WEBDB_PASSWORD 웹 계정의 비밀번호다. 있으면 처음 초기화할 때 그 계정과 같은 이름의 스키마를 만든다.
#   PG_MAJOR             엔진의 주 버전이다. 웹 이미지의 ENV 가 준다.
#   SBMIG_POD_UID        이 파드의 uid 다(downward API, metadata.uid). 같은 파드의 컨테이너가 다시 떠도 같고 다른 파드와는 겹치지 않는다.
#   RUN_POSTGRES_TEST_BIN 테스트만 쓰는 엔진 폴더다. 매니페스트는 이 값을 주지 않는다.
# 두 비밀번호는 처음 초기화할 때만 쓴다. 그 뒤의 시작에서는 아무것도 바꾸지 않고 그렇다고 한 줄 남긴다.
# Kubernetes 가 Service 이름으로 만드는 변수는 읽지 않는다.
# 값은 어떤 출력에도 남기지 않는다. 오류 줄은 변수 이름과 규칙만 말한다.
# 처음 초기화는 모두 ${PGDATA}.init 에서 하고 다 끝난 뒤에만 이름을 PGDATA 로 바꾼다.
# 그래서 중간에 죽어도 PGDATA 가 생기지 않고, 다음 시작이 처음부터 다시 한다.
# SIGTERM 과 SIGINT 는 엔진의 fast shutdown 이 되고 SIGQUIT 는 immediate shutdown 이 된다. 스크립트는 엔진의 종료 코드로 끝난다.
# 웹 파드는 Deployment 라서 옛 파드가 내려가는 동안 새 파드가 뜰 수 있다. 엔진 둘이 한 데이터 폴더를 쓰면 데이터가 깨진다.
# 그래서 데이터 폴더에 손대기 전에 ${PGDATA}.lock 에 flock 을 잡고, 다른 컨테이너가 잡고 있으면 그 컨테이너가 끝날 때까지 기다린다.
# 잠금이 노드를 넘지 못하는 볼륨도 있다. 그래서 postmaster.pid 가 남아 있으면 옛 파드의 유예 시간보다 길게 기다린 뒤에 넘겨받는다.
# 남은 postmaster.pid 가 같은 파드(같은 SBMIG_POD_UID)의 것이면 기다리지 않는다. 컨테이너는 앞의 것이 끝난 뒤에만 다시 뜬다.
# 멈추라는 신호는 첫 줄부터 끝까지 한 처리기가 받는다. 엔진을 띄우기 전에 받으면 바로 143 으로 끝나고 엔진은 띄우지 않는다.
# 첫 줄부터 멈추라는 신호를 기억한다. 아래에서 같은 일을 하는 처리기로 바꾼다.
child=""
stop_sig=""
trap 'stop_sig="${stop_sig:-INT}"' TERM INT
trap 'stop_sig=QUIT' QUIT
set -euo pipefail
umask 077

say() { printf 'run-postgres: %s\n' "$*" >&2; }
refuse() { printf 'run-postgres: ERROR: %s\n' "$*" >&2; exit 2; }

# 멈추라는 신호를 받는 처리기다. 첫 줄부터 끝까지 같다. PID 1 은 처리기가 없는 신호를 무시하기 때문이다.
# SIGTERM 과 SIGINT 는 엔진의 fast shutdown(SIGINT), SIGQUIT 는 immediate shutdown 이다. QUIT 이 앞선 신호보다 우선한다.
# 엔진을 띄우기 전에 멈출 때 남기는 말이다. 단계마다 바뀐다.
stop_note="nothing was changed"
on_stop() {
    if [ "$1" = QUIT ] || [ -z "$stop_sig" ]; then
        stop_sig="$1"
    fi
    if [ -n "$child" ]; then
        kill -s "$stop_sig" "$child" 2>/dev/null || true
    fi
}
trap 'on_stop INT' TERM INT
trap 'on_stop QUIT' QUIT
# 엔진을 띄우기 전에 멈추라는 신호가 왔으면 한 줄 남기고 143 으로 끝난다.
stop_if_asked() {
    if [ -n "$stop_sig" ] && [ -z "$child" ]; then
        say "stopped before the engine started: $stop_note"
        exit 143
    fi
}
# 오래 걸릴 수 있는 명령은 작업으로 띄우고 기다린다. 그래야 기다리는 동안 신호를 받는다. 신호가 오면 그 명령을 멈추고 끝낸다.
run_step() {
    local p rc
    "$@" <&0 &
    p=$!
    while :; do
        rc=0
        wait "$p" || rc=$?
        if [ -n "$stop_sig" ]; then
            kill -TERM "$p" 2>/dev/null || true
            wait "$p" 2>/dev/null || true
            stop_if_asked
        fi
        if ! kill -0 "$p" 2>/dev/null; then
            return "$rc"
        fi
    done
}

# 계정 이름의 규칙이다. 소문자, 숫자, 밑줄만 쓰고 63자를 넘지 않으며 pg_ 로 시작하지 않는다.
NAME_RULE='^[a-z_][a-z0-9_]{0,62}$'
# PostgreSQL 이 계정 이름으로 받지 않는 말이다. 규칙에 맞아도 초기화 중에 실패하므로 먼저 거부한다.
RESERVED_ROLES=" public none current_user current_role session_user user "
# 데이터베이스 이름으로 쓸 수 없는 이름이다. initdb 가 이미 만들어 둔다.
RESERVED_DBS=" template0 template1 "
check_name() {
    local var="$1" value="$2"
    if [[ ! "$value" =~ $NAME_RULE ]] || [[ "$value" == pg_* ]]; then
        refuse "$var must be 1 to 63 characters of a-z, 0-9 and _, start with a letter or _, and not start with pg_"
    fi
}
check_role() {
    check_name "$1" "$2"
    if [[ "$RESERVED_ROLES" == *" $2 "* ]]; then
        refuse "$1 must not be a name PostgreSQL reserves for roles (public, none, current_user, current_role, session_user, user)"
    fi
}
check_db() {
    check_name "$1" "$2"
    if [[ "$RESERVED_DBS" == *" $2 "* ]]; then
        refuse "$1 must not be template0 or template1: initdb makes those itself"
    fi
}
# 비밀번호에는 줄바꿈과 캐리지 리턴을 쓸 수 없다. initdb 의 비밀번호 파일은 첫 줄만 읽는다.
check_password() {
    local var="$1" value="$2"
    case "$value" in
        *$'\n'* | *$'\r'*) refuse "$var must not hold a newline or a carriage return" ;;
    esac
}

# R1: root, passwd 항목이 없는 uid, 빠지거나 틀린 값은 거부한다.
uid="$(id -u)"
[ "$uid" != 0 ] || refuse "this script does not run as root: run it as the image user (uid 1000)"
id -un >/dev/null 2>&1 || refuse "the current uid has no passwd entry: run it as the image user (uid 1000)"

[ -n "${PG_MAJOR:-}" ] || refuse "PG_MAJOR is not set: it comes from the web image"
[[ "$PG_MAJOR" =~ ^[0-9]{1,3}$ ]] || refuse "PG_MAJOR must be a number"
[ -n "${POSTGRES_USER:-}" ] || refuse "POSTGRES_USER is not set: it names the administrator account"
check_role POSTGRES_USER "$POSTGRES_USER"
POSTGRES_DB="${POSTGRES_DB:-$POSTGRES_USER}"
check_db POSTGRES_DB "$POSTGRES_DB"
SBMIG_WEBDB_USER="${SBMIG_WEBDB_USER:-sbmig_web}"
check_role SBMIG_WEBDB_USER "$SBMIG_WEBDB_USER"
[ "$SBMIG_WEBDB_USER" != "$POSTGRES_USER" ] || refuse "SBMIG_WEBDB_USER must differ from POSTGRES_USER: the web role is not the administrator"
[ -n "${PGDATA:-}" ] || refuse "PGDATA is not set: it names the data folder below the data volume"
if [[ ! "$PGDATA" =~ ^(/[A-Za-z0-9._-]+)+$ ]] || [[ "$PGDATA/" == */./* ]] || [[ "$PGDATA/" == */../* ]]; then
    refuse "PGDATA must be an absolute path of a-z, A-Z, 0-9, ., _ and -, with no . or .. part and no trailing /"
fi

# 비밀번호는 셸 변수로만 들고 환경에서 지운다. 그래서 엔진과 클라이언트 프로세스가 물려받지 않는다.
admin_pw="${POSTGRES_PASSWORD:-}"
web_pw="${SBMIG_WEBDB_PASSWORD:-}"
check_password POSTGRES_PASSWORD "$admin_pw"
check_password SBMIG_WEBDB_PASSWORD "$web_pw"
unset POSTGRES_PASSWORD SBMIG_WEBDB_PASSWORD

# R4: 데이터 폴더의 주 버전이 엔진과 다르면 거부한다. 엔진을 찾기 전에 본다.
check_data_major() {
    local data_major
    data_major="$(head -n 1 "$PGDATA/PG_VERSION" | tr -d '[:space:]')"
    if [ "$data_major" != "$PG_MAJOR" ]; then
        [[ "$data_major" =~ ^[0-9]{1,3}$ ]] || data_major="(unreadable)"
        refuse "the data folder was made by PostgreSQL $data_major and this image runs PostgreSQL $PG_MAJOR: dump and restore (deploy/README.md §8)"
    fi
}

parent="$(dirname "$PGDATA")"
[ -d "$parent" ] || refuse "the parent folder of PGDATA does not exist: mount the data volume there"
[ -x "$parent" ] || refuse "the parent folder of PGDATA is not searchable for this uid: give the data volume to uid 1000 (fsGroup)"
if [ -s "$PGDATA/PG_VERSION" ]; then
    check_data_major
else
    # 처음 초기화가 필요하다. 엔진을 찾기 전에 할 수 있는 검사를 먼저 한다.
    [ -n "$admin_pw" ] || refuse "POSTGRES_PASSWORD is not set: it is required at the first initialisation of the data folder"
    [ -w "$parent" ] || refuse "the parent folder of PGDATA is not writable for this uid: give the data volume to uid 1000 (fsGroup)"
    if [ -L "$PGDATA" ]; then
        refuse "PGDATA is a symbolic link: the data folder must be a real folder below the data volume"
    fi
    if [ -e "$PGDATA" ] && [ ! -d "$PGDATA" ]; then
        refuse "PGDATA exists and is not a folder: move it away by hand"
    fi
    if [ -d "$PGDATA" ] && [ -n "$(ls -A "$PGDATA")" ]; then
        refuse "PGDATA exists, is not empty and holds no PG_VERSION: it is not a data folder of this script; move it away by hand"
    fi
fi

# R2: 엔진은 /usr/lib/postgresql/$PG_MAJOR/bin 에 있다. 테스트만 RUN_POSTGRES_TEST_BIN 으로 다른 폴더를 준다.
BIN="/usr/lib/postgresql/$PG_MAJOR/bin"
if [ -n "${RUN_POSTGRES_TEST_BIN:-}" ]; then
    [[ "$RUN_POSTGRES_TEST_BIN" =~ ^(/[A-Za-z0-9._-]+)+$ ]] || refuse "RUN_POSTGRES_TEST_BIN must be an absolute path of a-z, A-Z, 0-9, ., _ and -"
    BIN="$RUN_POSTGRES_TEST_BIN"
fi
if [ ! -x "$BIN/postgres" ] || [ ! -x "$BIN/initdb" ] || [ ! -x "$BIN/pg_ctl" ]; then
    refuse "this image holds no PostgreSQL engine for PG_MAJOR=$PG_MAJOR (no postgres, initdb or pg_ctl in $BIN): the db container must run the web image"
fi


# 한 데이터 폴더에는 엔진이 하나만 돈다. 데이터 폴더에 손대기 전에 확인한다.
# 엔진의 postmaster.pid 는 컨테이너마다 프로세스 번호가 따로라서 다른 컨테이너의 엔진을 알아보지 못한다.
LOCK_FILE="${PGDATA}.lock"
# 엔진을 띄운 파드의 uid 를 적는 파일이다.
OWNER_FILE="${PGDATA}.owner"
# postmaster.pid 가 남아 있을 때 기다리는 최대 시간(초)이다. 웹 파드의 terminationGracePeriodSeconds(40-deployment.yaml, 60)보다 길어야 한다.
# 옛 파드의 엔진은 그 시간 안에 내려가거나 kubelet 이 끝낸다. 그래서 이 시간이 지나면 넘겨받아도 된다.
# 이 시간은 잠금을 기다리기 시작한 때부터 센다. 잠금을 기다린 시간도 여기에 들어간다.
TAKEOVER_WAIT_S=75

# 이 파드의 uid 다. 글자, 숫자, - 로 된 64자 이하만 받는다. 맞지 않으면 없는 것으로 본다(그러면 늘 기다린다).
# 없으면 그렇다고 시작할 때마다 한 줄 남긴다. 그 값은 40-deployment.yaml 의 db 컨테이너가 준다.
me=""
if [ -z "${SBMIG_POD_UID:-}" ]; then
    say "SBMIG_POD_UID is not set: after an unclean end a restart of this pod's container waits up to ${TAKEOVER_WAIT_S}s like a new pod; set it in deploy/k8s/40-deployment.yaml (the db container, fieldRef metadata.uid)"
elif [[ "$SBMIG_POD_UID" =~ ^[A-Za-z0-9-]{1,64}$ ]]; then
    me="$SBMIG_POD_UID"
else
    say "SBMIG_POD_UID is not a pod uid (1 to 64 of A-Z, a-z, 0-9 and -): treated as not set"
fi
# 로그에는 uid 의 앞 8자만 쓴다.
me_short="${me:0:8}"
stop_note="nothing was changed"
stop_if_asked
wait_began=$SECONDS
# fd 9 는 엔진까지 물려받는다. 잠금은 이 fd 를 가진 프로세스가 모두 끝나야 풀린다. 잠금 파일은 지우지 않는다.
# bash 의 command -v 는 실행할 수 없는 파일도 찾는다. 그래서 실행할 수 있는지도 본다.
flock_bin="$(command -v flock 2>/dev/null || true)"
if [ -z "$flock_bin" ] || [ ! -x "$flock_bin" ]; then
    say "no flock program in this image: going on without the lock"
elif { exec 9>>"$LOCK_FILE"; } 2>/dev/null; then
    lock_rc=0
    flock -n -E 75 9 || lock_rc=$?
    if [ "$lock_rc" = 75 ]; then
        say "another database container still holds $LOCK_FILE: waiting until it is gone"
        run_step flock 9
        say "the other database container is gone after $((SECONDS - wait_began))s: $LOCK_FILE is ours"
    elif [ "$lock_rc" != 0 ]; then
        say "the data volume does not carry file locks ($LOCK_FILE): going on without the lock"
    fi
else
    say "could not open $LOCK_FILE: going on without the lock"
fi
stop_if_asked
# postmaster.pid 가 남아 있으면 그 엔진을 띄운 파드를 본다.
# 이 파드의 엔진이었으면 그 컨테이너는 이미 끝났다. 컨테이너는 앞의 것이 끝난 뒤에만 다시 뜬다. 그래서 기다리지 않는다.
# 다른 파드의 엔진이었거나 알 수 없으면, 내려가는 중일 수 있으므로 기한까지 기다린다.
if [ -e "$PGDATA/postmaster.pid" ]; then
    owner=""
    if [ -r "$OWNER_FILE" ]; then
        owner="$(head -n 1 "$OWNER_FILE" 2>/dev/null || true)"
    fi
    if [ -n "$me" ] && [ "$owner" = "$me" ]; then
        say "$PGDATA/postmaster.pid was left by an engine of this pod (pod uid $me_short...): no wait, the engine recovers by itself if it was not shut down cleanly"
    else
        say "$PGDATA/postmaster.pid exists and was left by another pod or an unknown one: an engine in a pod that is being stopped may still run, or the last engine was not shut down cleanly; waiting up to $((wait_began + TAKEOVER_WAIT_S - SECONDS))s more for it to go"
        while [ -e "$PGDATA/postmaster.pid" ] && [ "$((SECONDS - wait_began))" -lt "$TAKEOVER_WAIT_S" ]; do
            run_step sleep 1
        done
        if [ -e "$PGDATA/postmaster.pid" ]; then
            say "$PGDATA/postmaster.pid is still there ${TAKEOVER_WAIT_S}s after the wait began: taking over: the engine recovers by itself if it was not shut down cleanly"
        else
            say "$PGDATA/postmaster.pid is gone after $((SECONDS - wait_began))s: the other engine was shut down cleanly"
        fi
    fi
fi
stop_if_asked

# R3: 처음 초기화다. 모든 일은 ${PGDATA}.init 에서 한다.
# 아래 값은 EXIT trap 이 읽으므로 전역이다.
init="${PGDATA}.init"
init_running=0
temp_started=0
temp_sock=""

stop_temp() {
    if [ "$temp_started" = 1 ]; then
        "$BIN/pg_ctl" -D "$init" -m immediate -w -t 30 stop >/dev/null 2>&1 || true
        temp_started=0
    fi
    if [ -n "$temp_sock" ]; then
        rm -rf -- "$temp_sock"
        temp_sock=""
    fi
}
# 처음 초기화가 끝나지 못하면 임시 엔진을 멈추고 한 줄 남긴다. PGDATA 는 생기지 않았다.
# 멈추라는 신호로 끝났으면 그 한 줄은 stop_if_asked 가 이미 남겼다.
on_init_exit() {
    local rc=$?
    if [ "$init_running" = 1 ]; then
        stop_temp
        if [ -z "$stop_sig" ]; then
            say "ERROR: the first initialisation failed (exit $rc): $PGDATA was not made, the next start begins again"
        fi
    fi
}

first_init() {
    # 남은 ${PGDATA}.init 은 이 스크립트가 지난번에 끝내지 못한 것이다. 지우고 처음부터 한다.
    if [ -e "$init" ] || [ -L "$init" ]; then
        say "removing ${init}, left by a first initialisation that did not finish"
        stop_note="${init} was not removed completely: the next start removes it again"
        run_step rm -rf -- "$init"
    fi
    stop_if_asked

    # 접근 권한 검사를 그대로 믿지 않는 파일 시스템도 있다. 폴더를 만들지 못하면 여기서 한 줄로 거부한다.
    mkdir -m 0700 -- "$init" 2>/dev/null || refuse "the parent folder of PGDATA is not writable for this uid: give the data volume to uid 1000 (fsGroup)"
    say "first initialisation of $PGDATA (PostgreSQL $PG_MAJOR) in ${init}"
    stop_note="the first initialisation did not finish: $PGDATA was not made, the next start begins again"
    init_running=1
    trap 'on_init_exit' EXIT
    stop_if_asked

    # 비밀번호는 파이프로 준다. 명령줄과 파일에 남지 않는다.
    run_step "$BIN/initdb" -D "$init" --username="$POSTGRES_USER" --pwfile=<(printf '%s\n' "$admin_pw") \
        --auth-local=trust --auth-host=scram-sha-256 --encoding=UTF8 --locale=C.UTF-8 --no-instructions >&2

    # TCP 연결은 127.0.0.1 도 늘 비밀번호를 묻는다. host 줄에 trust 가 있으면 멈춘다.
    printf '\n# run-postgres.sh: every TCP connection needs a password\nhost all all all scram-sha-256\n' >> "$init/pg_hba.conf"
    if [ "$(tail -n 1 "$init/pg_hba.conf")" != "host all all all scram-sha-256" ]; then
        say "ERROR: pg_hba.conf of the new data folder does not end with the line host all all all scram-sha-256"
        exit 1
    fi
    if grep -Eq '^[[:space:]]*host[a-z]*[[:space:]].*[[:space:]]trust([[:space:]]|$)' "$init/pg_hba.conf"; then
        say "ERROR: pg_hba.conf of the new data folder has a host line with trust"
        exit 1
    fi
    stop_if_asked

    # 임시 엔진은 TCP 를 열지 않고 자기만의 소켓 폴더에서 받는다. 그래서 pg_isready 와 운영자의 psql 이 이 엔진에 닿지 않는다.
    # 실패한 문장은 로그에 남기지 않는다(비밀번호가 문장 안에 있다).
    temp_sock="$(mktemp -d /tmp/run-postgres.XXXXXX)"
    chmod 0700 "$temp_sock"
    temp_started=1
    run_step "$BIN/pg_ctl" -D "$init" -w -t 120 \
        -o "-c listen_addresses='' -c unix_socket_directories='$temp_sock' -c log_min_error_statement=panic -c log_statement=none" start >&2

    local psql=("$BIN/psql" -X -q -v ON_ERROR_STOP=1 -h "$temp_sock" -U "$POSTGRES_USER" --no-password)
    if [ "$POSTGRES_DB" != postgres ]; then
        run_step "${psql[@]}" -d postgres -v "dbname=$POSTGRES_DB" >&2 <<'SQL'
\set VERBOSITY terse
CREATE DATABASE :"dbname";
SQL
        say "made the database $POSTGRES_DB"
    fi
    if [ -n "$web_pw" ]; then
        # 웹 계정의 비밀번호는 psql 의 환경 변수로만 건네고 \getenv 로 psql 변수에 담는다. 그 psql 이 끝나면 지운다.
        export RUN_POSTGRES_WEB_PW="$web_pw"
        run_step "${psql[@]}" -d "$POSTGRES_DB" -v "role=$SBMIG_WEBDB_USER" >&2 <<'SQL'
\set VERBOSITY terse
\set SHOW_CONTEXT never
\getenv web_pw RUN_POSTGRES_WEB_PW
CREATE ROLE :"role" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'web_pw';
\unset web_pw
CREATE SCHEMA :"role" AUTHORIZATION :"role";
SQL
        unset RUN_POSTGRES_WEB_PW
        say "made the role $SBMIG_WEBDB_USER and its schema in $POSTGRES_DB"
    else
        say "SBMIG_WEBDB_PASSWORD is not set: no web role was made (deploy/README.md §9 makes one by hand for a data folder that already exists)"
    fi

    run_step "$BIN/pg_ctl" -D "$init" -m fast -w -t 120 stop >&2
    temp_started=0
    stop_temp
    stop_if_asked

    if [ -d "$PGDATA" ]; then
        rmdir -- "$PGDATA"
    fi
    sync
    mv -- "$init" "$PGDATA"
    sync
    init_running=0
    trap - EXIT
    stop_note="the first initialisation is done ($PGDATA) and the engine was not started"
    say "first initialisation done: $PGDATA"
}

if [ ! -s "$PGDATA/PG_VERSION" ]; then
    first_init
else
    # R7: 두 비밀번호는 처음 초기화 때만 쓴다.
    say "the data folder exists: POSTGRES_PASSWORD and SBMIG_WEBDB_PASSWORD are applied only at the first initialisation, nothing was changed"
fi

# R4: 처음 초기화가 만든 폴더도 한 번 더 본다.
check_data_major
chmod 0700 "$PGDATA"

# R5: 엔진은 자식으로 돌고 로그는 stderr 로 나간다.
# 엔진은 127.0.0.1 에서만 받는다. 같은 파드의 agent 컨테이너만 닿는다.
# 이 값은 시작할 때마다 명령줄로 준다. 그래서 데이터 폴더의 설정 파일이 아니라 이 스크립트가 정한다.
# pg_hba.conf 는 모든 TCP 주소에 비밀번호를 묻는다. 그래서 나중에 열 때 데이터 폴더를 바꿀 필요가 없다.
# bash 는 & 로 띄운 명령에서 SIGINT 와 SIGQUIT 를 무시하게 한다. 그래서 엔진은 그 무시를 풀고 exec 로 띄운다.
# 멈추라는 신호를 받으면 그 신호를 기억하고, 엔진이 끝날 때까지 1초마다 다시 보낸다. 신호 하나를 놓쳐도 멈춘다.
engine_alive() {
    local _pid _comm state
    if [ -d /proc/self ]; then
        [ -r "/proc/$child/stat" ] || return 1
        read -r _pid _comm state _ < "/proc/$child/stat" 2>/dev/null || return 1
        [ "$state" != Z ]
    else
        # /proc 이 없는 곳(테스트를 돌리는 PC)에서는 kill -0 으로 본다.
        kill -0 "$child" 2>/dev/null
    fi
}
# 엔진을 띄우기 바로 전에 이 파드의 uid 를 적는다. 임시 파일에 다 쓴 뒤 이름을 바꾼다. uid 가 없으면 적지 않는다.
if [ -n "$me" ]; then
    if ! { printf '%s\n' "$me" > "${OWNER_FILE}.tmp" && mv -f -- "${OWNER_FILE}.tmp" "$OWNER_FILE"; } 2>/dev/null; then
        say "could not write $OWNER_FILE: after an unclean end a restart of this pod's container waits like a new pod"
    fi
fi
stop_if_asked
say "starting PostgreSQL $PG_MAJOR on 127.0.0.1 port 5432 with $PGDATA"
( trap - INT QUIT; exec "$BIN/postgres" -D "$PGDATA" -p 5432 -c "listen_addresses=127.0.0.1" ) &
child=$!
last_rc=0
while engine_alive; do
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
# 엔진의 진짜 종료 코드다. 위의 wait 가 이미 받았으면 그 값을 쓴다.
status=0
wait "$child" 2>/dev/null || status=$?
if [ "$status" = 127 ]; then
    status="$last_rc"
fi
say "PostgreSQL ended with status $status"
exit "$status"
