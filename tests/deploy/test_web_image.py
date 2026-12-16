"""v2.1z-ej: two images from one checkout, the web image (agent + db containers of the web pod) and the build image.

The images are not built here; both Dockerfiles are read as text the way test_v21zcg_image_jdk.py reads one
(continuations joined, comments dropped). The shared steps must be textually the same, so that two images built
from one checkout with the same arguments hold the same /app (sbmig_version equal: the build pod refuses a run
otherwise). save-image.sh is run with a fake `docker` on PATH."""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCKER = ROOT / "deploy" / "docker"
WEB = DOCKER / "Dockerfile.web"
BUILD = DOCKER / "Dockerfile.build"
SAVE = DOCKER / "save-image.sh"


def _instructions(path: Path) -> list[str]:
    out, buf = [], ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        if s.endswith("\\"):
            buf += s[:-1] + " "
            continue
        out.append(re.sub(r"\s+", " ", buf + s))
        buf = ""
    return out


def _steps(run: str) -> list[str]:
    return [s.strip() for s in run[len("RUN "):].split("&&")]


def _env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for ln in _instructions(path):
        if ln.startswith("ENV "):
            for m in re.finditer(r"(\w+)=(\S+)", ln[4:]):
                out[m.group(1)] = m.group(2)
    return out


def test_the_old_single_dockerfile_is_gone():
    assert not (DOCKER / "Dockerfile").exists()
    assert WEB.is_file() and BUILD.is_file()


@pytest.mark.parametrize("prefix", [
    "ARG PYTHON_IMAGE=", "FROM ", "ARG APT_MIRROR=", "ARG PIP_INDEX_URL=", "ARG PIP_TRUSTED_HOST=", "ARG APP_DIR=",
    "ARG DEPLOY_DIR=", "ARG REQUIRE_CONFIG=", "RUN useradd ", "COPY ", "RUN python /tmp/pip-deps.py",
    "RUN for f in $REQUIRE_CONFIG", "RUN sed -i 's/\\r$//'", "WORKDIR ", "USER ", "EXPOSE ", "CMD ",
    "ENV SBMIG_MAX_UPLOAD_MB=",
])
def test_the_shared_steps_are_textually_the_same(prefix: str):
    web = [ln for ln in _instructions(WEB) if ln.startswith(prefix)]
    build = [ln for ln in _instructions(BUILD) if ln.startswith(prefix)]
    assert web, prefix
    assert web == build, (prefix, web, build)


def test_the_apt_mirror_line_is_the_same_first_step():
    def first_steps(path: Path) -> list[str]:
        return [_steps(ln)[0] for ln in _instructions(path) if ln.startswith("RUN ") and "apt-get" in ln]
    web, build = first_steps(WEB), first_steps(BUILD)
    assert len(web) == 1 and len(build) == 2
    assert web[0] == build[0] == build[1]
    assert web[0].startswith('if [ -n "$APT_MIRROR" ]; then sed -i "s|http://deb.debian.org|${APT_MIRROR%/}|g"')


def test_the_shared_environment_is_the_same():
    web, build = _env(WEB), _env(BUILD)
    for name in ("PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE", "PIP_NO_CACHE_DIR", "PYTHONPATH", "HOME",
                 "SBMIG_MAX_UPLOAD_MB"):
        assert web.get(name) == build.get(name) is not None, name
    assert web["PYTHONPATH"] == "/app"


def _apt_installs(path: Path) -> str:
    return " ".join(s for ln in _instructions(path) if ln.startswith("RUN ") for s in _steps(ln)
                    if s.startswith("apt-get install"))


def test_the_build_image_names_no_postgresql_package():
    text = "\n".join(_instructions(BUILD)).lower()
    assert "postgres" not in text
    assert "pg_major" not in text


def test_the_web_image_has_no_jdk_maven_or_git():
    text = "\n".join(_instructions(WEB))
    low = text.lower()
    for word in ("corretto", "maven", "openjdk", "javac", "ln -s"):
        assert word not in low, word
    installs = _apt_installs(WEB)
    for pkg in ("git", "maven", "unzip", "curl"):
        assert not re.search(rf"(^|\s){pkg}(\s|$)", installs), (pkg, installs)


# names the build image sets that the web image may leave out or set differently (none today: the two pods'
# environments are compared for every ${NAME} a config file uses, contract.env_pin_names)
ENV_NOT_SHARED: frozenset[str] = frozenset()
WEB_ONLY_ENV = {"PG_MAJOR", "PATH"}


def test_the_web_image_sets_every_variable_of_the_build_image_to_the_same_value():
    web, build = _env(WEB), _env(BUILD)
    for name, value in build.items():
        if name in ENV_NOT_SHARED:
            continue
        assert web.get(name) == value, (name, web.get(name), value)
    assert {"JAVA_HOME", "JAVA21_HOME", "JAVA8_HOME"} <= set(build)
    assert set(web) - set(build) == WEB_ONLY_ENV


def test_the_postgresql_server_comes_from_the_debian_repository_without_a_cluster():
    args = dict(re.findall(r"^ARG (\w+)=(.*)$", "\n".join(_instructions(WEB)), re.M))
    assert re.fullmatch(r"\d+", args["POSTGRES_MAJOR"]), args
    runs = [ln for ln in _instructions(WEB) if ln.startswith("RUN ") and "apt-get install" in ln]
    assert len(runs) == 1, runs
    steps = _steps(runs[0])

    def first(pred) -> int:
        return next(i for i, s in enumerate(steps) if pred(s))

    common = first(lambda s: s.startswith("apt-get install") and "postgresql-common" in s)
    cluster_off = first(lambda s: "create_main_cluster = false" in s and "createcluster.conf" in s and s.startswith("sed"))
    server = first(lambda s: s.startswith("apt-get install") and '"postgresql-${POSTGRES_MAJOR}"' in s)
    major_check = first(lambda s: '"$engine_major" != "$POSTGRES_MAJOR"' in s)
    data_check = first(lambda s: "/var/lib/postgresql" in s and "exit 1" in s)
    assert 0 < common < cluster_off < server < major_check < data_check
    # no extra apt source, no key download
    text = runs[0]
    for word in ("apt.postgresql.org", "gpg", "apt-key", "curl", "wget", "sources.list.d/pgdg"):
        assert word not in text, word
    for msg in re.findall(r'echo "ERROR: .*?>&2', text):
        assert not re.search(r"[ㄱ-힝]", msg), msg


def test_the_web_image_environment_for_the_db_container():
    env = _env(WEB)
    assert env["PG_MAJOR"] == "${POSTGRES_MAJOR}"
    assert env["PATH"].startswith("/usr/lib/postgresql/${POSTGRES_MAJOR}/bin:")
    ins = _instructions(WEB)
    sock = [ln for ln in ins if "/var/run/postgresql" in ln and ln.startswith("RUN ")]
    assert sock and "chown sbmig:sbmig /var/run/postgresql" in sock[0]
    # after the user exists, before USER
    i_user = next(i for i, ln in enumerate(ins) if ln.startswith("RUN useradd "))
    assert i_user < ins.index(sock[0]) < ins.index("USER sbmig")
    # no VOLUME for database data and no STOPSIGNAL (Kubernetes sends SIGTERM, the script makes it a fast shutdown)
    assert [ln for ln in ins if ln.startswith("VOLUME")] == ['VOLUME ["/data"]']
    assert not any(ln.startswith("STOPSIGNAL") for ln in ins)


def test_the_web_header_says_what_the_image_is_for():
    head = WEB.read_text(encoding="utf-8").split("ARG PYTHON_IMAGE", 1)[0]
    for word in ("agent", "db", "JDK", "run-postgres.sh", "SBMIG_WEB_MODE=k8s-job"):
        assert word in head, word


FAKE_DOCKER = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE_DOCKER_LOG"
case "$1" in
  buildx) exit 0 ;;
  build) exit 0 ;;
  run)
    for a in "$@"; do case "$a" in sbmig-web:*) img=web ;; sbmig-build:*) img=build ;; esac; done
    case "$*" in *sbmig_version*) if [ "$img" = build ] && [ -n "${FAKE_BUILD_VERSION:-}" ]; then echo "$FAKE_BUILD_VERSION"; else echo "0.1.0+abcdef012345"; fi ;; esac
    exit 0 ;;
  save)
    shift; out=""; while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac; done
    printf 'tar' > "$out"; exit 0 ;;
esac
exit 0
"""


def _fake_docker(tmp_path: Path) -> dict[str, str]:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "docker"
    fake.write_text(FAKE_DOCKER, encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    return {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}",
            "FAKE_DOCKER_LOG": str(tmp_path / "docker.log"), "SBMIG_IMAGE_OUT": str(tmp_path / "images")}


@pytest.mark.skipif(shutil.which("bash") is None or os.name == "nt", reason="bash required")
def test_save_image_builds_and_saves_both_with_the_same_arguments(tmp_path: Path):
    env = _fake_docker(tmp_path)
    r = subprocess.run(["bash", str(SAVE), "t1", "--build-arg", "REQUIRE_CONFIG=artifacts.yml"], env=env,
                       capture_output=True, text=True, timeout=60, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8").splitlines()
    builds = [c for c in calls if c.startswith("build ")]
    assert len(builds) == 2
    assert "Dockerfile.web -t sbmig-web:t1 --build-arg REQUIRE_CONFIG=artifacts.yml" in builds[0]
    assert "Dockerfile.build -t sbmig-build:t1 --build-arg REQUIRE_CONFIG=artifacts.yml" in builds[1]
    assert all("--platform linux/amd64" in b for b in builds)
    images = tmp_path / "images"
    for kind in ("web", "build"):
        assert (images / f"sbmig-{kind}-t1.tar").is_file()
        assert (images / f"sbmig-{kind}-t1.tar.sha256").read_text(encoding="utf-8").split()[1] == f"sbmig-{kind}-t1.tar"
        for line in (f"docker load -i sbmig-{kind}-t1.tar", f"docker tag sbmig-{kind}:t1 <registry>/<project>/sbmig-{kind}:t1",
                     f"docker push <registry>/<project>/sbmig-{kind}:t1"):
            assert line in r.stdout, line


@pytest.mark.skipif(shutil.which("bash") is None or os.name == "nt", reason="bash required")
def test_save_image_saves_nothing_when_the_two_builds_differ(tmp_path: Path):
    env = {**_fake_docker(tmp_path), "FAKE_BUILD_VERSION": "0.1.0+999999999999"}
    r = subprocess.run(["bash", str(SAVE), "t2"], env=env, capture_output=True, text=True, timeout=60, check=False)
    assert r.returncode == 1
    assert "different builds of sbmig" in r.stderr
    assert not any((tmp_path / "images").glob("*.tar"))


def test_save_image_refuses_latest():
    if shutil.which("bash") is None or os.name == "nt":
        pytest.skip("bash required")
    r = subprocess.run(["bash", str(SAVE), "latest"], capture_output=True, text=True, timeout=30, check=False)
    assert r.returncode == 2


# --- whole instructions and whole steps (a disabled or weakened line must fail) ---------------------------------

def _pg_run_steps() -> list[str]:
    runs = [ln for ln in _instructions(WEB) if ln.startswith("RUN ") and "apt-get install" in ln]
    assert len(runs) == 1, runs
    return _steps(runs[0])


def test_every_error_line_of_the_postgresql_step_stops_the_build():
    errors = [s for s in _pg_run_steps() if 'echo "ERROR:' in s]
    # create_main_cluster, package missing, engine missing, major, extra majors, a data folder made at build
    assert len(errors) == 6, errors
    for s in errors:
        assert s.startswith("if ") and s.endswith('>&2; exit 1; fi'), s


def test_the_major_mismatch_and_build_time_cluster_checks_are_whole():
    steps = _pg_run_steps()
    assert ('if [ "$engine_major" != "$POSTGRES_MAJOR" ]; then echo "ERROR: the engine reports \'$engine_version\', '
            'major \'$engine_major\', but POSTGRES_MAJOR is $POSTGRES_MAJOR. Check POSTGRES_MAJOR." >&2; exit 1; fi') in steps
    assert any(s.startswith('if [ -n "$(ls -A /var/lib/postgresql 2>/dev/null)" ] || [ -n "$(ls -A /etc/postgresql 2>/dev/null)" ]; then')
               and s.endswith("exit 1; fi") for s in steps)


def test_a_major_this_debian_does_not_offer_stops_with_one_english_line_before_the_install():
    steps = _pg_run_steps()
    check = next(i for i, s in enumerate(steps) if s.startswith('if ! apt-cache show "postgresql-${POSTGRES_MAJOR}" >/dev/null 2>&1; then'))
    server = next(i for i, s in enumerate(steps) if s == 'apt-get install -y --no-install-recommends "postgresql-${POSTGRES_MAJOR}"')
    common = next(i for i, s in enumerate(steps) if s.endswith("apt-get install -y --no-install-recommends postgresql-common"))
    assert common < check < server
    s = steps[check]
    assert "apt-cache depends postgresql" in s and "Depends: postgresql-" in s
    assert "--build-arg POSTGRES_MAJOR=${offered:-<the major it offers>}" in s and "dump and restore" in s
    assert s.endswith(">&2; exit 1; fi")
    msg = re.search(r'echo "(ERROR: .*?)" >&2', s).group(1)
    assert not re.search(r"[^\x00-\x7f]", msg), msg        # English, plain ASCII for any console


def test_the_socket_folder_belongs_to_the_image_user():
    assert "RUN mkdir -p /var/run/postgresql && chown sbmig:sbmig /var/run/postgresql && chmod 2775 /var/run/postgresql" \
        in _instructions(WEB)
    assert not [ln for ln in _instructions(WEB) if "/var/run/postgresql" in ln and ("root" in ln or "755" in ln.replace("2775", ""))]


def test_the_header_says_what_a_server_outside_job_dispatch_mode_does():
    head = WEB.read_text(encoding="utf-8").split("ARG PYTHON_IMAGE", 1)[0]
    assert "어떤 업로드도 실행하지 못한다" in head and "git 도 JDK 도 없다" in head
    assert "Job dispatch mode" in head
    assert "JDK 검사에서 끝난다" not in head


def test_save_image_names_manifests_that_exist():
    text = SAVE.read_text(encoding="utf-8")
    names = set(re.findall(r"\b\d\d-[a-z0-9.-]+\.yaml\b", text))
    assert {"40-deployment.yaml", "80-build-job.template.yaml", "81-web-job.template.yaml"} <= names, names
    k8s = ROOT / "deploy" / "k8s"
    for name in names:
        assert (k8s / name).is_file(), name
