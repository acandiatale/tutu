"""The chain from a pom that declares the framework with a classifier, through the REAL repository lookup and the
orchestrator's fetch closure, to the port's readers (contract v2.1z-dy part 3).

The local Maven repository is empty; an in-process HTTP server on 127.0.0.1 serves a Maven layout that holds ONLY
`<a>-<v>-RELEASE.jar` (no pom, no plain jar); the settings file has the company's shape: one mirror with
`mirrorOf external:http:*,!some-id` and an active profile with two plain-http repositories on made-up hosts. Maven
Central is pointed at a closed local port (nothing outside the machine is asked). Needs a JDK 21 like
`tests/port/test_classifier_jar_border.py`, and skips without one."""
from __future__ import annotations

import base64
import http.server
import logging
import socket
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.build import repo_versions
from sbmig.build.repo_versions import RepositoryLookup as RealRepositoryLookup   # before conftest's stand-in
from sbmig.core.config import load_config
from sbmig.fwconvert.owncarry import PomTree, framework_types, read_poms
from sbmig.fwconvert.port import framework_jars
from sbmig.loop.fwfetch import FETCH_DIR, JarFetcher
from sbmig.loop.orchestrator import Orchestrator
from sbmig.port.members import used_members
from sbmig.port.signatures import public_signatures
from tests.port.test_classifier_jar_border import APP_SOURCE, POM, TYPE, _classifier_repo
from tests.port.test_members import _jdk21

REPO_ROOT = Path(__file__).resolve().parents[2]
JAR_PATH = "/repository/public/com/example/fw/example-fw-core/1.0.0/example-fw-core-1.0.0-RELEASE.jar"
USER, PASSWORD = "fetch-user", "not-a-real-secret"

SETTINGS = """<settings>
  <servers><server><id>corp-mirror</id><username>{user}</username><password>{password}</password></server></servers>
  <mirrors>
    <mirror><id>corp-mirror</id><mirrorOf>external:http:*,!some-id</mirrorOf>
      <url>http://127.0.0.1:{port}/repository/public/</url></mirror>
  </mirrors>
  <profiles><profile><id>corp</id><repositories>
    <repository><id>corp-releases</id><url>http://nexus.example.invalid/repository/releases/</url></repository>
    <repository><id>corp-libs</id><url>http://nexus.example.invalid/repository/libs/</url></repository>
  </repositories></profile></profiles>
  <activeProfiles><activeProfile>corp</activeProfile></activeProfiles>
</settings>
"""
# the global settings of a Maven 3.8.1+ installation: the default HTTP blocker
GLOBAL_SETTINGS = """<settings><mirrors><mirror><id>maven-default-http-blocker</id>
<mirrorOf>external:http:*</mirrorOf><url>http://0.0.0.0/</url><blocked>true</blocked></mirror></mirrors></settings>
"""


@pytest.fixture(scope="module")
def home() -> str:
    found = _jdk21()
    if not found:
        pytest.skip("no JDK 21 with javac, jar and javap found by /usr/libexec/java_home")
    return found


class _Repo:
    def __init__(self, jar: bytes) -> None:
        self.jar = jar
        self.seen: list[tuple[str, str]] = []           # (path, Authorization header)
        repo = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                repo.seen.append((self.path, self.headers.get("Authorization", "")))
                if self.path == JAR_PATH:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/java-archive")
                    self.send_header("Content-Length", str(len(repo.jar)))
                    self.end_headers()
                    self.wfile.write(repo.jar)
                    return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_args) -> None:
                return

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "_Repo":
        self.thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=10)


def _closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(params=["closed", "silent"])
def central(request):
    """Maven Central as the company sees it: a closed port (refused at once) or a host that accepts the connection
    and never answers (the reviewer's case; each request to it waits the lookup's timeout, 1 s here)."""
    if request.param == "closed":
        yield _closed_port(), None
        return
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(50)
    try:
        yield s.getsockname()[1], 1
    finally:
        s.close()


def test_a_classifier_jar_only_the_repository_holds_reaches_the_port(home, tmp_path, monkeypatch, caplog, central):
    central_port, timeout = central
    started = time.monotonic()
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("LANG", "C")
    caplog.set_level(logging.DEBUG)
    built = _classifier_repo(home, tmp_path / "fw")
    jar = (built / "com/example/fw/example-fw-core/1.0.0/example-fw-core-1.0.0-RELEASE.jar").read_bytes()

    project = tmp_path / "project"
    project.mkdir()
    (project / "pom.xml").write_text(POM, encoding="utf-8")
    m2 = tmp_path / "m2"
    m2.mkdir()
    maven_home = tmp_path / "maven"
    (maven_home / "conf").mkdir(parents=True)
    (maven_home / "conf" / "settings.xml").write_text(GLOBAL_SETTINGS, encoding="utf-8")
    monkeypatch.setenv("MAVEN_HOME", str(maven_home))
    monkeypatch.delenv("M2_HOME", raising=False)
    monkeypatch.setattr(repo_versions, "CENTRAL", f"http://127.0.0.1:{central_port}/maven2/")
    run_dir = tmp_path / "run"

    with _Repo(jar) as server:
        settings = tmp_path / "settings.xml"
        settings.write_text(SETTINGS.format(port=server.port, user=USER, password=PASSWORD), encoding="utf-8")
        cfg = load_config(REPO_ROOT / "config" / "artifacts.local-e2e.yml", repo_root=REPO_ROOT)
        cfg.build.settings_file = str(settings)
        cfg.build.local_repo = str(m2)
        cfg.build.repository_url = None
        cfg.build.offline = False
        if timeout is not None:
            cfg.build.repository_timeout_seconds = timeout
        lookup = RealRepositoryLookup(cfg, project_root=project)

        urls = [(u, o) for u, _c, o in lookup.repository_urls()]
        mirror = f"http://127.0.0.1:{server.port}/repository/public/"
        assert urls[0][0] == mirror, urls
        assert "settings mirror 'corp-mirror' (mirrorOf external:http:*,!some-id) covering corp-releases" in urls[0][1]
        assert not any("nexus.example.invalid" in u for u, _o in urls), urls

        # the orchestrator's own options, with the port on: the real closures over the real lookup
        stub = SimpleNamespace(cfg=cfg, ws=SimpleNamespace(run_dir=run_dir),
                               _convert_version_lookup=lambda: pytest.fail("the given lookup is used"),
                               _convert_bundled_jars=lambda: None)
        opts = Orchestrator._carry_options(stub, SimpleNamespace(carry_own=True, port=True, framework_packages=[]),
                                           lookup)
        assert isinstance(opts["jar_file"], JarFetcher) and Path(opts["local_repo"]) == m2

        tree = PomTree(read_poms(project))
        fw = framework_types(project, tree, match=lambda g, a: g == "com.example.fw", name="Example",
                             local_repo=Path(opts["local_repo"]), jar_bytes=opts["jar_bytes"],
                             jar_file=opts["jar_file"])

    fetched = run_dir / "convert" / FETCH_DIR / "com.example.fw" / "example-fw-core-1.0.0-RELEASE.jar"
    assert fw.classifier_jars == [str(fetched)] and fetched.read_bytes() == jar
    assert fw.jar_files == [] and fw.packages == frozenset()
    assert fw.notes == ["com.example.fw:example-fw-core:1.0.0: no plain jar read; example-fw-core-1.0.0-RELEASE.jar "
                        "fetched from the repository (declared classifier), given to the port's readers"]
    assert list(m2.rglob("*")) == []                                   # the local repository stays empty
    paths = [p for p, _a in server.seen]
    assert JAR_PATH in paths, paths
    assert paths.count(JAR_PATH) == 1
    token = base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode("ascii")
    assert dict(server.seen)[JAR_PATH] == f"Basic {token}"
    assert PASSWORD not in caplog.text and token not in caplog.text
    assert (f"framework conversion: example-fw-core-1.0.0-RELEASE.jar fetched from the repository for the port "
            f"({len(jar)} bytes)") in caplog.text

    # a Central that never answers costs one timeout for the plain jar (asked after the mirror's 404), no more
    if timeout is not None:
        assert time.monotonic() - started < 20
        assert any("maven2/com/example/fw/example-fw-core/1.0.0/example-fw-core-1.0.0.jar" in r.getMessage()
                   and "imeout" in r.getMessage() for r in caplog.records), caplog.text

    # the port's readers, as in the classifier border test
    first = SimpleNamespace(result=SimpleNamespace(framework_types=fw))
    jars = framework_jars(first)
    assert jars == [fetched]
    sigs = public_signatures(home, jars, [TYPE], timeout_s=60.0)
    assert 'PARAM_DELIMS = "|"' in sigs and "splitParams(java.lang.String)" in sigs, sigs
    facts = used_members(home, jars, [TYPE], APP_SOURCE, timeout_s=60.0)
    assert "FwParamUtil.splitParams" in facts.shown, facts
    assert "Code:" in facts.text and "java/util/regex/Pattern.quote" in facts.text, facts.text
