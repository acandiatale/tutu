"""The server side of the page: `GET /` and `GET /admin`, `GET /api/me`, `POST /api/inspect`.

Made-up values only: SSO answers on `sso.example.invalid`, the framework `com.example.fw:example-fw-core`."""
from __future__ import annotations

import json
import logging
import shutil
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import sbmig.core.config as core_config
import sbmig.web.app as app_mod
from sbmig.core.config import PACKAGE_ROOT, load_config
from sbmig.web import create_app, inspect, sso
from sbmig.web import registrants as reg
from sbmig.web.app import OPEN_ENV, TOKEN_ENV
from sbmig.web.sso import SsoAnswer, SsoChecker, SsoClient, SsoSettings, name_of_answer

from .registrants_fake import FakeRegistrants

KEY = "EXAMPLE-SESSION-ID"
BASE = "https://sso.example.invalid"
SID = "sid-for-tests-123"
NAME = "홍길동"
SSO_ENV = {sso.BASE_URL_ENV: BASE, sso.VALID_PATH_ENV: "/api/validcheck", sso.REDIRECT_URL_ENV: BASE + "/login",
           sso.COOKIE_ENV: KEY}
E2E = "artifacts.local-e2e.yml"
FW = 'framework:\n  artifacts: ["example-fw-core"]\n'
DEP = "<dependencies><dependency><groupId>{g}</groupId><artifactId>{a}</artifactId></dependency></dependencies>"
FW_DEP = DEP.format(g="com.example.fw", a="example-fw-core")
OTHER_DEP = DEP.format(g="org.example", a="plain-lib")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for n in (*sso.ALL_ENVS, *reg.ALL_ENVS, TOKEN_ENV, OPEN_ENV, "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "SSL_CERT_FILE",
              "SBMIG_FRAMEWORK", "SBMIG_FRAMEWORK__ARTIFACTS", "SBMIG_FRAMEWORK__NAME", "SBMIG_FRAMEWORK__SCOPE"):
        monkeypatch.delenv(n, raising=False)
    monkeypatch.setattr(app_mod, "load_dotenv_files", lambda *a, **k: None)
    monkeypatch.setattr(core_config, "load_dotenv_files", lambda *a, **k: None)


@pytest.fixture
def logs():
    records: list[logging.LogRecord] = []

    class Catch(logging.Handler):
        def emit(self, record):
            records.append(record)

    h = Catch(level=logging.DEBUG)
    lg = logging.getLogger("sbmig")
    level, propagate = lg.level, lg.propagate
    lg.addHandler(h)
    lg.setLevel(logging.DEBUG)
    yield records
    lg.removeHandler(h)
    lg.setLevel(level)
    lg.propagate = propagate


def _app(tmp_path: Path, site: str = FW, **kw):
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True, exist_ok=True)
    shutil.copy(PACKAGE_ROOT / "config" / E2E, repo / "config" / E2E)
    (repo / "config" / "site.yml").write_text(site, encoding="utf-8")
    return create_app(tmp_path / "out", repo, default_configs=[E2E, "site.yml"], **kw)


def _transport(body):
    def handle(request: httpx.Request) -> httpx.Response:
        good = request.headers.get("cookie", "") == f"{KEY}={SID}"
        content = (body if isinstance(body, bytes) else body.encode()) if good else b"Unauthenticated,"
        return httpx.Response(200, content=content)
    return httpx.MockTransport(handle)


def _sso_app(tmp_path, monkeypatch, body, item: str | None = "2", **kw):
    for k, v in SSO_ENV.items():
        monkeypatch.setenv(k, v)
    if item is not None:
        monkeypatch.setenv(sso.NAME_ITEM_ENV, item)
    return _app(tmp_path, sso_transport=_transport(body), **kw)


COOKIE = {"cookie": f"{KEY}={SID}"}


# ── GET / and GET /admin ─────────────────────────────────────────────────────────────────────────────────────────
PAGES = {"/": "agent.html", "/index.html": "agent.html", "/admin": "admin.html"}


def test_the_pages_are_static_files_or_a_plain_404(tmp_path, monkeypatch):
    c = TestClient(_app(tmp_path))
    static = app_mod.STATIC_DIR
    for path, name in PAGES.items():
        r = c.get(path)
        assert r.status_code == 200 and r.text == (static / name).read_text(encoding="utf-8"), path
        assert r.headers["content-type"] == "text/html; charset=utf-8" and r.headers["cache-control"] == "no-store"
    for gone in ("/classic", "/static/index.html", "/temp", "/agent"):
        assert c.get(gone).status_code == 404, gone
    # these two pages are all the package has, and the page addresses are these three
    assert sorted(p.name for p in static.iterdir()) == ["admin.html", "agent.html"]
    assert set(app_mod.PAGE_PATHS) == set(PAGES) and len(app_mod.PAGE_PATHS) == 3
    monkeypatch.setattr(app_mod, "STATIC_DIR", tmp_path)
    for path, name in PAGES.items():
        r = c.get(path)
        assert r.status_code == 404 and f"{name} is missing" in r.text and r.headers["content-type"].startswith("text/plain")


def test_the_routes_need_the_site_token(tmp_path):
    c = TestClient(_app(tmp_path, token="tok-for-tests"), follow_redirects=False)
    assert c.get("/api/me").status_code == 401 and c.post("/api/inspect", content=b"{}").status_code == 401
    for path in PAGES:
        assert c.get(path).status_code == 401 and c.get(path).headers["content-type"].startswith("text/html")
        r = TestClient(c.app, follow_redirects=False).get(path + "?token=tok-for-tests")
        assert r.status_code == 303 and r.headers["location"] == path


def test_the_routes_need_the_sso_sign_on(tmp_path, monkeypatch):
    c = TestClient(_sso_app(tmp_path, monkeypatch, f"OK,p1,{NAME}"), follow_redirects=False)
    for path in PAGES:
        r = c.get(path)
        assert r.status_code == 303 and r.headers["location"].startswith(BASE + "/login"), path
    assert c.get("/api/me").status_code == 401 and c.post("/api/inspect", content=b"{}").status_code == 401
    # back from the sign-on: the mark leaves the address and the new page opens
    h = {"cookie": f"{KEY}={SID}"}
    r = c.get("/?sso=ok", headers=h)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert c.get("/", headers=h).text == (app_mod.STATIC_DIR / "agent.html").read_text(encoding="utf-8")


def test_inspect_refuses_another_site(tmp_path):
    r = TestClient(_app(tmp_path)).post("/api/inspect", content=b"{}", headers={"sec-fetch-site": "cross-site"})
    assert r.status_code == 403


# ── the name ─────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("body, item, name", [
    (f"OK,p1,{NAME}", 2, NAME),
    ("OK,p1, 홍 길동 ", 2, "홍 길동"),
    ("OK,p1,cn=%ED%99%8D%EA%B8%B8%EB%8F%99", 2, NAME),
    ("OK,p1,cn%3D%ED%99%8D%EA%B8%B8%EB%8F%99", 2, NAME),
    ("OK,p1,Gildong%20Hong", 2, "Gildong Hong"),
    ("OK,p1,홍%0A길동", 2, "홍 길동"),
    ("OK,p1,홍\u200b길\x07동", 2, NAME),
    ("OK,p1," + "가" * 60, 2, "가" * 40),
    ("OK,p1,<b>x</b>", 2, "<b>x</b>"),                    # text: the page never uses innerHTML
    ("OK,p1,%ZZ", 2, ""),
    ("OK,p1,", 2, ""),
    ("OK,p1", 2, ""),
    ("OK,p1,x", None, ""),
    (f"OK,p1,{SID}", 2, ""),
    ("OK,p1,x%73id-for-tests-123", 2, ""),
    ("OK,p1,sid-for-\u200btests-123", 2, ""),
    ("OK,p1,홍길동".encode("cp949"), 2, NAME),
    (b"OK,p1,\xff\xff\xff", 2, ""),
])
def test_name_of_answer(body, item, name):
    assert name_of_answer(SsoAnswer(200, body if isinstance(body, bytes) else body.encode()), item, SID) == name


@pytest.mark.parametrize("bad", ["CHANGE_ME", "0", "100", "two", "1.5", "-1", "２"])
def test_a_bad_name_item_never_refuses_the_start(bad, logs):
    s = SsoSettings.from_env({**SSO_ENV, sso.NAME_ITEM_ENV: bad})
    assert s is not None and s.name_item is None
    (line,) = [r.getMessage() for r in logs if sso.NAME_ITEM_ENV in r.getMessage()]
    assert repr(bad) not in line and "CHANGE_ME" not in line


def test_name_item_unset_or_good(logs):
    assert SsoSettings.from_env(SSO_ENV).name_item is None
    assert SsoSettings.from_env({**SSO_ENV, sso.NAME_ITEM_ENV: " 2 "}).name_item == 2
    assert not [r for r in logs if sso.NAME_ITEM_ENV in r.getMessage()]


def test_me_without_sso_and_without_the_setting(tmp_path, monkeypatch):
    r = TestClient(_app(tmp_path)).get("/api/me", headers={"sbmig.name": "x"})
    assert r.json() == {"name": ""} and r.headers["cache-control"] == "no-store"
    c = TestClient(_sso_app(tmp_path / "b", monkeypatch, f"OK,p1,{NAME}", item=None))
    assert c.get("/api/me", headers=COOKIE).json() == {"name": ""}


@pytest.mark.parametrize("recheck", ["60", "0"])
def test_me_gives_the_name_only_and_it_reaches_no_log_and_no_file(tmp_path, monkeypatch, logs, recheck):
    monkeypatch.setenv(sso.USER_FIELDS_ENV, "off")
    monkeypatch.setenv(sso.RECHECK_ENV, recheck)
    store = FakeRegistrants()
    app = _sso_app(tmp_path, monkeypatch, f"OK,person-secret,{NAME}", registrants=store)
    with TestClient(app) as c:
        for _ in range(2):
            r = c.get("/api/me", headers=COOKIE)
            assert r.json() == {"name": NAME} and "person-secret" not in r.text
        assert c.get("/api/runs", headers=COOKIE).status_code == 200
        assert c.post("/api/inspect", headers=COOKIE, json={"poms": [], "jars": []}).status_code == 200
    text = "\n".join(r.getMessage() for r in logs)
    assert NAME not in text and "person-secret" not in text
    assert NAME not in repr(store.calls) + repr(store.rows)
    for f in tmp_path.rglob("*"):
        assert not f.is_file() or NAME.encode() not in f.read_bytes()


def test_me_works_without_the_registry(tmp_path, monkeypatch):
    c = TestClient(_sso_app(tmp_path, monkeypatch, f"OK,p1,{NAME}"))
    assert c.get("/api/me", headers=COOKIE).json() == {"name": NAME}


def test_the_name_lives_as_long_as_the_cached_verdict():
    import asyncio
    settings = SsoSettings.from_env({**SSO_ENV, sso.NAME_ITEM_ENV: "2"})
    checker = SsoChecker(settings, SsoClient(settings, transport=_transport(f"OK,p1,{NAME}")))

    async def go():
        out = [await checker.check_named(SID), await checker.check_named(SID), await checker.check(SID),
               await checker.check_named("other")]
        await checker.client.aclose()
        return out

    first, second, plain, other = asyncio.run(go())
    assert first == second == ("valid", None, "", NAME) and plain == ("valid", None, "")
    assert other == ("invalid", None, "", "")


# ── POST /api/inspect ────────────────────────────────────────────────────────────────────────────────────────────

def _pom(body: str = "", artifact: str = "app", head: str = "<?xml version='1.0' encoding='EUC-KR'?>") -> str:
    return (f"{head}<project xmlns='http://maven.apache.org/POM/4.0.0'><groupId>g</groupId>"
            f"<artifactId>{artifact}</artifactId><version>1</version>{body}</project>")


def _ask(tmp_path, poms: dict[str, str], jars=(), site: str = FW):
    r = TestClient(_app(tmp_path, site)).post(
        "/api/inspect", content=json.dumps({"poms": [{"path": p, "text": t} for p, t in poms.items()], "jars": list(jars)}))
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
    assert not list((tmp_path / "out").rglob("*.xml")) and set(r.json()) == {"framework"}
    return r.json()["framework"]


PARENT = "<parent><groupId>com.example.fw</groupId><artifactId>{a}</artifactId><version>1</version>{r}</parent>"
ROOT_PROP = _pom("<properties><fw.art>example-fw-core</fw.art></properties><modules><module>web</module></modules>", "root")
CHILD = _pom("<parent><groupId>g</groupId><artifactId>root</artifactId><version>1</version></parent>"
             + DEP.format(g="com.example.fw", a="${fw.art}"), "web")


@pytest.mark.parametrize("poms, jars, detected", [
    ({"p/pom.xml": _pom(FW_DEP)}, (), True),
    ({"p/pom.xml": _pom("<name>한글 \ufffd</name>" + FW_DEP)}, (), True),
    ({"pom.xml": ROOT_PROP, "web/pom.xml": CHILD}, (), True),                 # a property of the parent in the project
    ({"pom.xml": _pom(OTHER_DEP)}, (), False),
    ({"pom.xml": _pom(f"<dependencyManagement>{FW_DEP}</dependencyManagement>")}, (), False),
    ({"pom.xml": _pom(OTHER_DEP)}, ("W/WEB-INF/lib/example-fw-core-1.2.jar",), True),
    ({"pom.xml": _pom(OTHER_DEP)}, ("W\\WEB-INF\\lib\\example-fw-core-1.2.jar",), True),
    ({"pom.xml": _pom(OTHER_DEP)}, ("target/x/WEB-INF/lib/example-fw-core-1.2.jar",), False),   # build output
    ({"pom.xml": _pom(OTHER_DEP)}, ("lib/example-fw-core-extra-1.2.jar",), False),
    ({"pom.xml": _pom(PARENT.format(a="example-fw-core", r=""))}, (), None),   # a parent alone: the run does not count it
    ({"pom.xml": _pom(PARENT.format(a="example-fw-core", r="") + FW_DEP)}, (), True),
    ({"pom.xml": _pom(OTHER_DEP), "x/pom.xml": "<project><broken"}, (), False),   # skipped, as the run does
    ({"pom.xml": "<project><broken"}, (), None),
    ({"pom.xml": "\ud800"}, (), None),
    ({}, (), None),
    ({}, ("lib/example-fw-core-1.2.jar",), None),
    ({"node_modules/pom.xml": _pom(FW_DEP)}, (), None),                        # the run does not read it either
    ({"../../etc/pom.xml": _pom(OTHER_DEP), "/abs/pom.xml": _pom(OTHER_DEP, "b")}, (), False),
])
def test_inspect_answers(tmp_path, poms, jars, detected):
    assert _ask(tmp_path, poms, jars) == {"detected": detected, "name": "Example"}


@pytest.mark.parametrize("poms", [
    {"p/pom.xml": _pom(FW_DEP)}, {"pom.xml": ROOT_PROP, "web/pom.xml": CHILD}, {"pom.xml": _pom(OTHER_DEP)},
    {"pom.xml": _pom(FW_DEP, "a"), "a/bin/pom.xml": _pom(FW_DEP, "a")},
])
def test_inspect_says_what_the_analysis_of_the_same_files_says(tmp_path, poms):
    from sbmig.analyze.analyzer import PathView
    from sbmig.analyze.framework import detect_framework
    from sbmig.analyze.pom_parser import parse_poms
    for p, t in poms.items():
        f = tmp_path / "tree" / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(t, encoding="utf-8")
    (tmp_path / "c.yml").write_text(FW, encoding="utf-8")
    ws, cfg = PathView(tmp_path / "tree"), load_config(PACKAGE_ROOT / "config" / E2E, tmp_path / "c.yml", repo_root=PACKAGE_ROOT)
    run = bool(detect_framework(ws, cfg, parse_poms(ws)[0], [], effective={}).evidence)
    assert _ask(tmp_path, poms)["detected"] is run


@pytest.mark.parametrize("site", ["framework:\n  artifacts: []\n", FW + "  scope: full\n"])
def test_inspect_without_a_configured_framework_cannot_tell(tmp_path, site):
    assert _ask(tmp_path, {"pom.xml": _pom(FW_DEP)}, site=site) == {"detected": None, "name": ""}


ENTITY = "<!DOCTYPE project [<!ENTITY a 'example-fw-core'>]>"


def _bomb(refs: int, dep: bool = True) -> str:
    props = "".join(f"<p{i}>{f'${{p{i + 1}}}' * refs}</p{i}>" for i in range(12)) + "<p12>x</p12>"
    return _pom(f"<properties>{props}</properties>" + DEP.format(g="g", a="${p0}" if dep else "plain"))


@pytest.mark.parametrize("text, detected", [
    (_pom(DEP.format(g="com.example.fw", a="&a;"), head=ENTITY), None),
    (_bomb(4), None),
    (_bomb(12), None),
    (_pom("<properties><a>${a}${a}${a}</a></properties>" + DEP.format(g="g", a="${a}")), None),
    (_pom("<properties><v>${v}${v}${v}</v></properties>").replace("<version>1<", "<version>${v}<"), None),
    (_bomb(12, dep=False), False),               # no dependency name uses them: dropped, never expanded
], ids=["doctype", "refs4", "refs12", "self", "version", "unused"])
def test_a_hostile_pom_is_answered_quickly(tmp_path, text, detected):
    app = _app(tmp_path)
    t = time.monotonic()
    r = TestClient(app).post("/api/inspect", json={"poms": [{"path": "pom.xml", "text": text}]})
    assert r.json()["framework"]["detected"] is detected
    assert time.monotonic() - t < 5


def test_a_refused_pom_does_not_hide_a_match_in_another(tmp_path):
    assert _ask(tmp_path, {"a/pom.xml": _pom(head=ENTITY), "b/pom.xml": _pom(FW_DEP, "b")})["detected"] is True


@pytest.mark.parametrize("body", [
    b"", b"not json", b"[]", b"\xff\xfe", b'{"poms": {}}', b'{"jars": "x"}', b'{"poms": ["x"]}',
    b'{"poms": [{"path": "pom.xml"}]}', b'{"poms": [{"path": 1, "text": "x"}]}', b'{"jars": [1]}', b'{"jars": [""]}',
    b"[" * 200_000,
    json.dumps({"jars": ["a.jar"] * 5001}).encode(),
    json.dumps({"poms": [{"path": "pom.xml", "text": "x"}] * 201}).encode(),
    json.dumps({"poms": [{"path": "pom.xml", "text": "x" * (1024 * 1024 + 1)}]}).encode(),
    json.dumps({"jars": ["d/" * 600 + "a.jar"]}).encode(),
    json.dumps({"jars": ["a" * 256]}).encode(),
], ids=range(17))
def test_a_bad_request_is_400_with_a_korean_sentence(tmp_path, body):
    r = TestClient(_app(tmp_path)).post("/api/inspect", content=body)
    assert r.status_code == 400 and set(r.json()) == {"error", "message_ko"}
    assert r.json()["message_ko"].endswith("확인하지 못했습니다.")


def test_the_body_cap_holds_with_and_without_a_content_length(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "INSPECT_MAX_BODY", 1000)
    c = TestClient(_app(tmp_path))
    assert c.post("/api/inspect", content=b"x" * 1001).status_code == 400
    r = c.post("/api/inspect", content=(b"x" * 100 for _ in range(11)))
    assert r.status_code == 400 and "too large" in r.json()["error"]


def test_the_log_holds_counts_only(tmp_path, logs):
    _ask(tmp_path, {"secret-dir/pom.xml": _pom("<name>secret-text</name>"), "secret-dir/b/pom.xml": "<secret-root/>"},
         ("secret-dir/secret.jar",))
    text = "\n".join(r.getMessage() for r in logs)
    assert "secret" not in text and "inspect: poms=2 jars=1 detected=False" in text


def test_a_failing_check_is_cannot_tell_and_names_the_class_only(tmp_path, monkeypatch, logs):
    def boom(*_a):
        raise RuntimeError("secret-detail")
    monkeypatch.setattr(inspect, "detect", boom)
    assert _ask(tmp_path, {"pom.xml": _pom()}) == {"detected": None, "name": "Example"}
    text = "\n".join(r.getMessage() for r in logs)
    assert "RuntimeError" in text and "secret-detail" not in text


def test_a_second_check_waits_and_then_cannot_tell(tmp_path, monkeypatch):
    monkeypatch.setattr(inspect, "WAIT_S", 0.1)
    with inspect._ONE_CHECK:
        assert _ask(tmp_path, {"pom.xml": _pom(FW_DEP)})["detected"] is None
    monkeypatch.setattr(inspect, "WAIT_S", 10)
    inspect._ONE_CHECK.acquire()
    threading.Timer(0.3, inspect._ONE_CHECK.release).start()
    assert _ask(tmp_path, {"pom.xml": _pom(FW_DEP)})["detected"] is True


def test_inspect_creates_no_run(tmp_path):
    app = _app(tmp_path)
    c = TestClient(app)
    c.post("/api/inspect", json={"poms": [{"path": "pom.xml", "text": _pom(FW_DEP)}]})
    assert c.get("/api/runs").json()["runs"] == []


# ── the time of a check grows with the size of the input, not with its square ───────────────────────────────────────

OPEN = "${" * 300_000                  # 600 KB, never closed: about 7 minutes of processor time with a plain pattern
PROP = "<properties><fw.art>{}</fw.art></properties>"
LONG_NS = "u" * 400_000
CPU_LIMIT_S = 5.0                      # processor time of the process, so a loaded machine does not fail the test


def _dep(artifact: str) -> str:
    return DEP.format(g="com.example.fw", a=artifact)


def _in_time(tmp_path, poms):
    app = _app(tmp_path)
    body = json.dumps({"poms": [{"path": p, "text": t} for p, t in poms.items()]}).encode()
    t = time.process_time()
    r = TestClient(app).post("/api/inspect", content=body)
    assert time.process_time() - t < CPU_LIMIT_S
    assert r.status_code == 200, r.text
    return r.json()["framework"]["detected"]


@pytest.mark.parametrize("text, detected", [
    (_pom(_dep(OPEN)), None),
    (_pom(PROP.format(OPEN)), None),                                          # refused also when nothing uses it
    (_pom(PROP.format(OPEN) + _dep("${fw.art}")), None),
    (_pom(f"<parent><groupId>g</groupId><artifactId>p</artifactId><version>{OPEN}</version></parent>"), None),
    (_pom(f"<properties><{OPEN}>x</p></properties>"), None),             # no XML name: a broken pom, the only one
    (_pom(_dep("${" + OPEN + "}")), None),
    (_pom(_dep("${" + "a" * 300_000 + "}")), None),                           # closed, very long
    (_pom(_dep("${" + "a" * 201 + "}")), None),
    (_pom(_dep("${" + "a" * 200 + "}")), False),
    (_pom("<properties><a>$</a><b>" + "${a}{" * 1900 + "</b></properties>" + _dep("${b}")), None),   # joins into ${${...
    (_pom(f"<description>{OPEN}</description>" + FW_DEP), True),              # no pattern reads a description
    (f"<project xmlns='{LONG_NS}'><artifactId>a</artifactId>" + "<b/>" * 100_000 + "</project>", None),
    (_pom("<properties><re>^[a-z]{2}$</re></properties>" + FW_DEP), True),    # an ordinary value with $ and {
], ids=["artifact", "property", "used-property", "parent-version", "property-name", "reference-name", "long-name",
        "name-201", "name-200", "joined", "description", "namespace", "ordinary"])
def test_a_pom_made_to_scan_for_ever_is_answered_in_time(tmp_path, text, detected):
    assert _in_time(tmp_path, {"pom.xml": text}) is detected


def test_two_hundred_such_poms_in_one_request(tmp_path):
    text = "${" * 45_000                                                      # 200 of them fill the 20 MB of a request
    places = (_dep(text), PROP.format(text), _dep("${" + text + "}"),
              f"<parent><groupId>g</groupId><artifactId>p</artifactId><version>{text}</version></parent>")
    assert _in_time(tmp_path, {f"m{i}/pom.xml": _pom(places[i % 4], f"m{i}") for i in range(200)}) is None


def test_a_refused_pom_beside_a_plain_match_still_matches(tmp_path):
    assert _in_time(tmp_path, {"a/pom.xml": _pom(_dep(OPEN)), "b/pom.xml": _pom(FW_DEP, "b")}) is True


def test_another_request_is_answered_while_such_a_check_runs(tmp_path, monkeypatch):
    """Both requests go to one server. The check is held open after its work, so `/api/me` surely comes while it runs."""
    done, me_answered = threading.Event(), threading.Event()
    real = inspect.detect

    def held(upload, cfg):
        out = real(upload, cfg)
        done.set()
        assert me_answered.wait(30)
        return out

    monkeypatch.setattr(inspect, "detect", held)
    answers = []
    body = json.dumps({"poms": [{"path": "pom.xml", "text": _pom(_dep(OPEN))}]}).encode()
    with TestClient(_app(tmp_path)) as c:
        before = time.process_time()
        t = threading.Thread(target=lambda: answers.append(c.post("/api/inspect", content=body).json()))
        t.start()
        try:
            while not done.is_set():                                          # while the text is being read
                assert c.get("/api/me").json() == {"name": ""}
                assert time.process_time() - before < CPU_LIMIT_S
            assert t.is_alive() and c.get("/api/me").json() == {"name": ""}
        finally:
            me_answered.set()
            t.join(30)
    assert answers == [{"framework": {"detected": None, "name": "Example"}}]
