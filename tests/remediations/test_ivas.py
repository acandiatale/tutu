"""IVAS client + scan procedure: no network, no sleeping (fake session, injected sleep / clock)."""
from __future__ import annotations

import hashlib
import json
import logging
from email.parser import BytesParser
from email.policy import HTTP
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote

import pytest
import requests
from urllib3.exceptions import MaxRetryError, NewConnectionError

from sbmig.core.config import RemediationConfig
from sbmig.remediations import interfaces
from sbmig.remediations.ivas import (
    ACTION_MEANINGS,
    IvasHttpClient,
    IvasSettings,
    action_meaning,
    ignore_set,
    ivas_settings,
    project_name,
    readiness,
    run_scan,
    split_findings,
    unknown_actions,
)
from sbmig.remediations.models import Finding, IvasError, IvasUploadUncertain, UploadReceipt

BASE = "https://ivas.invalid/api"
TOKEN = "tok-SECRET-9f8e7d"
PASSWORD = "pw-SECRET-1234"
P, A = "proj-1", "anl-1"


def settings(**kw) -> IvasSettings:
    base = {"base_url": BASE, "user_id": "svc-user", "password": PASSWORD, "timeout_seconds": 5, "upload_timeout_seconds": 50,
                "poll_seconds": 10, "analysis_timeout_seconds": 100, "page_size": 2, "project_prefix": "sbmig"}
    base.update(kw)
    return IvasSettings(**base)


class Resp:
    def __init__(self, status=200, body=None, text=None):
        self.status_code = status
        self._body = body
        self.text = text if text is not None else (json.dumps(body) if body is not None else "")

    def json(self):
        if self._body is None:
            return json.loads(self.text)       # raises ValueError for non-JSON
        return self._body


class FakeSession:
    """Routes (method, path) to handlers. A handler is a Resp, an exception, or a callable(call) → Resp."""

    def __init__(self):
        self.calls: list[dict] = []
        self.routes: dict[tuple[str, str], list] = {}
        self.login_token = TOKEN

    def on(self, method, path, *responses):
        self.routes.setdefault((method, path), []).extend(responses)
        return self

    def request(self, method, url, **kw):
        assert url.startswith(BASE)
        path = url[len(BASE):]
        call = {"method": method, "path": path, **kw}
        data = kw.get("data")
        if data is not None and hasattr(data, "read"):
            call["body"] = None                 # filled by the handler / below
        self.calls.append(call)
        if method == "POST" and path == "/session" and (method, path) not in self.routes:
            return Resp(200, {"token": self.login_token})
        queue = self.routes.get((method, path))
        if not queue:
            raise AssertionError(f"unexpected call {method} {path} {kw.get('params')}")
        h = queue.pop(0) if len(queue) > 1 else queue[0]
        if callable(h) and not isinstance(h, Resp):
            h = h(call)
        if isinstance(h, BaseException):
            raise h
        if data is not None and hasattr(data, "read") and call["body"] is None:
            call["body"] = data.read()
        return h

    def count(self, method, path):
        return sum(1 for c in self.calls if c["method"] == method and c["path"] == path)


@pytest.fixture()
def zip_file(tmp_path) -> Path:
    p = tmp_path / "app.zip"
    p.write_bytes(b"PK\x03\x04" + b"x" * 5000)
    return p


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def status_path(p=P, a=A):
    return f"/projects/SELF/{p}/analysis/{a}/status"


def res(path):
    return f"/projects/SELF/{P}/analysis/{A}/result/{path}"


def summary_body(**totals):
    cats = ["components", "swComponents", "fileComponents", "codeSnippets", "file", "functionComponents",
            "ospkgComponents", "binaryComponents"]
    return {"summary": {"resultCount": {"vulnerabilities": {c: {"total": totals.get(c, 0)} for c in cats}}}}


def page(content, total):
    return Resp(200, {"content": content, "totalElements": total})


def lib_item(cve="CVE-2026-12345", ident="example:lib", version="1.0.0", score=8.0):
    return {"id": cve, "library": {"identifier": ident, "version": version, "info": {"patchedVersion": "1.0.1"}},
            "detectedLocations": [{"filePath": "pom.xml"}], "action": {"actionDivCd": "NE"},
            "rating": [{"version": "v2", "score": 5.0}, {"version": "v3", "score": score}]}


def file_item(cve="CVE-2026-76543", comp="comp-1"):
    return {"id": cve, "fileComponent": {"id": comp, "version": "1.0.0", "info": {}}, "action": {"actionDivCd": "NE"},
            "rating": []}


def parse_multipart(call) -> dict:
    ctype = call["headers"]["Content-Type"]
    raw = b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + call["body"]
    msg = BytesParser(policy=HTTP).parsebytes(raw)
    parts = {}
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        parts[name] = {"ctype": part.get_content_type(), "filename": part.get_filename(),
                       "payload": part.get_payload(decode=True)}
    return parts


def results_session(s: FakeSession, *, summary=None, library=None, sw=None, main=None, potential=None, matched=None):
    s.on("GET", res("summary"), Resp(200, summary or summary_body()))
    s.on("GET", res("libraryvulnerabilities"), *(library or [page([], 0)]))
    s.on("GET", res("swvulnerabilities"), *(sw or [page([], 0)]))
    s.on("GET", res("filecomponentvulnerabilities/main"), *(main or [page([], 0)]))
    s.on("GET", res("filecomponentvulnerabilities/potential"), *(potential or [page([], 0)]))
    for comp, pages in (matched or {}).items():
        s.on("GET", res(f"filecomponents/{comp}/matchedfiles"), *pages)
    return s


def receipt_for(zip_file):
    return UploadReceipt(project_id=P, analysis_id=A, zip_sha256=sha(zip_file), project_name="n")


def scan(s, zip_file, *, rec="auto", stop=None, clock=None, journal=None, **kw):
    client = IvasHttpClient(settings(), session=s, sleep=lambda _x: None)
    if rec == "auto":
        rec = receipt_for(zip_file)
    return run_scan(client, zip_file, sha(zip_file), "baseline", "sbmig-r1-baseline", receipt=rec, stop=stop,
                    journal=journal, settings=settings(**kw), sleep=lambda _x: None,
                    clock=clock or (lambda: 0.0))


# ---------------------------------------------------------------------------- settings / readiness
def test_settings_from_env_and_config():
    cfg = SimpleNamespace(remediation=RemediationConfig(ivas_poll_seconds=7, ivas_page_size=50,
                                                        ivas_analysis_timeout_minutes=2, ivas_project_prefix="x"))
    st = ivas_settings(cfg, env={"IVAS_BASE_URL": "https://ivas.invalid/", "IVAS_USER_ID": "u", "IVAS_PASSWORD": PASSWORD})
    assert st.base_url == "https://ivas.invalid" and st.poll_seconds == 7 and st.page_size == 50
    assert st.analysis_timeout_seconds == 120 and st.project_prefix == "x"
    assert PASSWORD not in repr(st)
    assert readiness(st) == []
    # the earlier name is the template {prefix}-{id}-{label} (the default is in test_ivas_project_name.py)
    assert project_name("{prefix}-{id}-{label}", project="p", remediation_id="r1", label="baseline", created=0.0,
                        prefix=st.project_prefix) == "x-r1-baseline"


def test_readiness_names_missing_values_only():
    probs = readiness(ivas_settings(None, env={}))
    assert probs == ["IVAS_BASE_URL is not set", "IVAS_USER_ID is not set", "IVAS_PASSWORD is not set"]
    st = ivas_settings(None, env={"IVAS_BASE_URL": "http://ivas.invalid", "IVAS_USER_ID": "u", "IVAS_PASSWORD": PASSWORD})
    probs = readiness(st)
    assert len(probs) == 1 and "https" in probs[0] and PASSWORD not in probs[0]
    assert readiness(settings(base_url="http://127.0.0.1:8080")) == []
    assert readiness(settings(base_url="http://localhost:9")) == []
    assert any("credentials" in p for p in readiness(settings(base_url="https://a:b@ivas.invalid")))


def test_client_satisfies_protocol():
    assert isinstance(IvasHttpClient(settings(), session=FakeSession()), interfaces.IvasClient)


# ---------------------------------------------------------------------------- login / token handling
def test_login_then_header_and_lazy():
    s = FakeSession().on("GET", status_path(), Resp(200, {"projectId": P, "lbrdrAnlId": A, "anlStatusDivCd": "DONE"}))
    c = IvasHttpClient(settings(), session=s)
    assert s.calls == []                                  # lazy
    assert c.status(P, A) == "DONE"
    assert c.status(P, A) == "DONE"
    login = s.calls[0]
    assert login["path"] == "/session" and login["json"] == {"userId": "svc-user", "password": PASSWORD}
    assert s.count("POST", "/session") == 1
    gets = [x for x in s.calls if x["method"] == "GET"]
    assert all(x["headers"]["X-API-KEY"] == TOKEN for x in gets)
    assert all(x["allow_redirects"] is False for x in s.calls)
    assert all("verify" not in x for x in s.calls)
    assert TOKEN not in repr(c) and PASSWORD not in repr(c)


def test_relogin_once_on_401(caplog):
    caplog.set_level(logging.DEBUG, logger="sbmig.remediations.ivas")
    s = FakeSession().on("GET", status_path(), Resp(401, text=f"expired {TOKEN}"),
                         Resp(200, {"anlStatusDivCd": "WAITING"}))
    c = IvasHttpClient(settings(), session=s)
    assert c.status(P, A) == "WAITING"
    assert s.count("POST", "/session") == 2
    assert TOKEN not in caplog.text and PASSWORD not in caplog.text


def test_second_401_is_error_without_secret(caplog):
    caplog.set_level(logging.DEBUG, logger="sbmig.remediations.ivas")
    s = FakeSession().on("GET", status_path(), Resp(403, text=f"denied token={TOKEN} pw={PASSWORD} " + "y" * 900))
    c = IvasHttpClient(settings(), session=s)
    with pytest.raises(IvasError) as ei:
        c.status(P, A)
    msg = str(ei.value)
    assert TOKEN not in msg and PASSWORD not in msg and "***" in msg and len(msg) < 500
    assert s.count("POST", "/session") == 2
    assert TOKEN not in caplog.text and PASSWORD not in caplog.text


def test_login_rejected_scrubs_password():
    s = FakeSession().on("POST", "/session", Resp(401, text=f"bad password {PASSWORD}"))
    c = IvasHttpClient(settings(), session=s)
    with pytest.raises(IvasError) as ei:
        c.status(P, A)
    assert ei.value.code == "login_failed" and PASSWORD not in str(ei.value)


def test_get_retries_transient_then_gives_up():
    sleeps = []
    s = FakeSession().on("GET", status_path(), Resp(503), requests.exceptions.ReadTimeout("t"),
                         Resp(200, {"anlStatusDivCd": "ANALYSIS"}))
    c = IvasHttpClient(settings(), session=s, sleep=sleeps.append)
    assert c.status(P, A) == "ANALYSIS"
    assert sleeps == [1.0, 2.0]
    s2 = FakeSession().on("GET", status_path(), Resp(429))
    with pytest.raises(IvasError) as ei:
        IvasHttpClient(settings(), session=s2, sleep=lambda _x: None).status(P, A)
    assert s2.count("GET", status_path()) == 3 and ei.value.code == "http_error"


def test_ids_are_quoted_path_segments():
    s = FakeSession().on("GET", "/projects/SELF/a%2Fb/analysis/c%20d/status", Resp(200, {"anlStatusDivCd": "DONE"}))
    assert IvasHttpClient(settings(), session=s).status("a/b", "c d") == "DONE"
    assert unquote("a%2Fb") == "a/b"


# ---------------------------------------------------------------------------- upload
def upload_ok(call):
    call["body"] = call["data"].read()
    return Resp(200, {"projectId": P, "lbrdAnlId": A})


def test_upload_multipart_shape_and_receipt(zip_file):
    s = FakeSession().on("POST", "/projects/SELF/sourcecode", upload_ok)
    c = IvasHttpClient(settings(), session=s)
    r = c.upload(zip_file, "sbmig-r1-baseline")
    assert r == UploadReceipt(project_id=P, analysis_id=A, zip_sha256=sha(zip_file), project_name="sbmig-r1-baseline")
    post = [x for x in s.calls if x["path"] == "/projects/SELF/sourcecode"]
    assert len(post) == 1
    call = post[0]
    assert call["headers"]["X-API-KEY"] == TOKEN
    assert int(call["headers"]["Content-Length"]) == len(call["body"])
    assert not isinstance(call["data"], (bytes, str))      # streamed object, not a loaded body
    assert call["timeout"] == (5, 50)
    parts = parse_multipart(call)
    assert json.loads(parts["analysisRequest"]["payload"]) == {"projectNm": "sbmig-r1-baseline",
                                                               "source": {"type": "ZIP_FILE"}}
    assert parts["analysisRequest"]["ctype"] == "application/json"
    assert parts["file"]["filename"] == "app.zip" and parts["file"]["payload"] == zip_file.read_bytes()


def test_upload_logs_in_fresh_each_time(zip_file):
    s = FakeSession().on("POST", "/projects/SELF/sourcecode", upload_ok)
    s.on("GET", status_path(), Resp(200, {"anlStatusDivCd": "DONE"}))
    c = IvasHttpClient(settings(), session=s)
    c.status(P, A)
    c.upload(zip_file, "n")
    assert s.count("POST", "/session") == 2


def test_upload_analysis_id_alias(zip_file):
    s = FakeSession().on("POST", "/projects/SELF/sourcecode",
                         lambda call: (call.__setitem__("body", call["data"].read()),
                                       Resp(200, {"projectId": 7, "analysisId": 9}))[1])
    r = IvasHttpClient(settings(), session=s).upload(zip_file, "n")
    assert (r.project_id, r.analysis_id) == ("7", "9")


def partial_then(exc):
    def h(call):
        call["data"].read(100)
        raise exc
    return h


def connect_refused():
    nce = NewConnectionError(None, "refused")
    return requests.exceptions.ConnectionError(MaxRetryError(None, "/x", reason=nce))


@pytest.mark.parametrize("handler", [
    requests.exceptions.ReadTimeout("read timed out"),
    partial_then(requests.exceptions.ConnectionError("Connection reset by peer")),
    requests.exceptions.ConnectionError("ambiguous"),           # no connect-failure cause → uncertain
    partial_then(requests.exceptions.ChunkedEncodingError("x")),
    Resp(500, text="boom"),
    Resp(502),
    Resp(302),
    Resp(200, text="<html>ok</html>"),
    Resp(200, {"projectId": P}),
    Resp(201, {"lbrdAnlId": A}),
    Resp(200, ["not", "an", "object"]),
], ids=["read-timeout", "reset", "conn-ambiguous", "chunked", "500", "502", "302", "2xx-html", "no-analysis-id",
        "no-project-id", "2xx-list"])
def test_upload_uncertain_paths_never_retry(zip_file, handler, caplog):
    caplog.set_level(logging.DEBUG, logger="sbmig.remediations.ivas")
    s = FakeSession().on("POST", "/projects/SELF/sourcecode", handler)
    c = IvasHttpClient(settings(), session=s, sleep=lambda _x: None)
    with pytest.raises(IvasUploadUncertain) as ei:
        c.upload(zip_file, "proj-name")
    assert s.count("POST", "/projects/SELF/sourcecode") == 1
    assert ei.value.details["project_name"] == "proj-name"
    assert TOKEN not in str(ei.value) and TOKEN not in caplog.text


@pytest.mark.parametrize("handler,code", [
    (requests.exceptions.ConnectTimeout("connect timed out"), "upload_not_sent"),
    (connect_refused(), "upload_not_sent"),
    (Resp(400, text="bad request"), "upload_rejected"),
    (Resp(401, text=f"token {TOKEN} invalid"), "upload_rejected"),
    (Resp(413), "upload_rejected"),
], ids=["connect-timeout", "refused", "400", "401", "413"])
def test_upload_clear_failures_are_ivas_error(zip_file, handler, code):
    s = FakeSession().on("POST", "/projects/SELF/sourcecode", handler)
    c = IvasHttpClient(settings(), session=s)
    with pytest.raises(IvasError) as ei:
        c.upload(zip_file, "n")
    assert not isinstance(ei.value, IvasUploadUncertain)
    assert ei.value.code == code and TOKEN not in str(ei.value)
    assert s.count("POST", "/projects/SELF/sourcecode") == 1
    assert s.count("POST", "/session") == 1                  # no re-login + retry for the upload


def test_upload_unreadable_file_and_login_failure(tmp_path, zip_file):
    s = FakeSession()
    with pytest.raises(IvasError) as ei:
        IvasHttpClient(settings(), session=s).upload(tmp_path / "missing.zip", "n")
    assert ei.value.code == "upload_not_sent" and s.calls == []
    s2 = FakeSession().on("POST", "/session", Resp(401))
    with pytest.raises(IvasError) as ei:
        IvasHttpClient(settings(), session=s2).upload(zip_file, "n")
    assert not isinstance(ei.value, IvasUploadUncertain) and s2.count("POST", "/projects/SELF/sourcecode") == 0


# ---------------------------------------------------------------------------- status / summary / page
def test_status_id_mismatch():
    for body in ({"projectId": "other", "anlStatusDivCd": "DONE"}, {"lbrdrAnlId": "other", "anlStatusDivCd": "DONE"},
                 {"lbrdAnlId": "x", "anlStatusDivCd": "DONE"}):
        s = FakeSession().on("GET", status_path(), Resp(200, body))
        with pytest.raises(IvasError) as ei:
            IvasHttpClient(settings(), session=s).status(P, A)
        assert ei.value.code == "id_mismatch"


def test_summary_flattens_and_rejects_missing():
    s = FakeSession().on("GET", res("summary"), Resp(200, summary_body(components=1)))
    out = IvasHttpClient(settings(), session=s).summary(P, A)
    assert out["components"] == 1 and len(out) == 8 and sum(out.values()) == 1
    bad = summary_body()
    del bad["summary"]["resultCount"]["vulnerabilities"]["binaryComponents"]
    s2 = FakeSession().on("GET", res("summary"), Resp(200, bad))
    with pytest.raises(IvasError):
        IvasHttpClient(settings(), session=s2).summary(P, A)


def test_page_shapes():
    s = FakeSession().on("GET", res("filecomponents/comp-1/matchedfiles"), page([{"file": {"fullPath": "a.js"}}], 1))
    s.on("GET", res("libraryvulnerabilities"), Resp(200, {"content": [], "totalElements": "0"}))
    c = IvasHttpClient(settings(), session=s)
    pg = c.page(P, A, "matched_files", 0, 100, component_id="comp-1")
    assert pg == interfaces.Page(content=[{"file": {"fullPath": "a.js"}}], total=1)
    assert s.calls[-1]["params"] == {"page": 0, "size": 100}
    with pytest.raises(IvasError):
        c.page(P, A, "library", 0, 100)
    with pytest.raises(IvasError):
        c.page(P, A, "matched_files", 0, 100)


# ---------------------------------------------------------------------------- run_scan
def test_complete_zero_finding_scan_with_upload(zip_file):
    s = FakeSession().on("POST", "/projects/SELF/sourcecode", upload_ok)
    s.on("GET", status_path(), Resp(200, {"anlStatusDivCd": "PREPARING"}), Resp(200, {"anlStatusDivCd": "WAITING"}),
         Resp(200, {"anlStatusDivCd": "ANALYSIS"}), Resp(200, {"anlStatusDivCd": "DONE"}))
    results_session(s)
    receipts, events, sleeps = [], [], []
    client = IvasHttpClient(settings(), session=s, sleep=lambda _x: None)
    r = run_scan(client, zip_file, sha(zip_file), "baseline", "sbmig-r1-baseline", on_receipt=receipts.append,
                 journal=events.append, settings=settings(), sleep=sleeps.append, clock=lambda: 0.0)
    assert r.complete is True and r.incomplete_reasons == [] and r.findings == []
    assert r.status_code == "DONE" and r.receipt.analysis_id == A and len(receipts) == 1
    assert sleeps == [10, 10, 10]
    kinds = [e["event"] for e in events]
    assert kinds[0] == "ivas_upload" and kinds.count("ivas_status") == 4 and kinds[-1] == "ivas_scan_done"
    assert TOKEN not in json.dumps(events)
    assert s.count("POST", "/projects/SELF/sourcecode") == 1


def test_resume_with_receipt_uploads_nothing(zip_file):
    s = results_session(FakeSession().on("GET", status_path(), Resp(200, {"anlStatusDivCd": "DONE"})))
    r = scan(s, zip_file)
    assert r.complete and s.count("POST", "/projects/SELF/sourcecode") == 0


def test_zip_hash_mismatch_makes_no_remote_call(zip_file):
    s = FakeSession()
    rec = UploadReceipt(project_id=P, analysis_id=A, zip_sha256="0" * 64)
    r = scan(s, zip_file, rec=rec)
    assert not r.complete and r.incomplete_reasons == ["zip_hash_mismatch"] and s.calls == []


def test_upload_uncertain_propagates_once(zip_file):
    s = FakeSession().on("POST", "/projects/SELF/sourcecode", requests.exceptions.ReadTimeout("t"))
    receipts = []
    with pytest.raises(IvasUploadUncertain):
        run_scan(IvasHttpClient(settings(), session=s), zip_file, sha(zip_file), "baseline", "n", on_receipt=receipts.append,
            settings=settings(), sleep=lambda _x: None, clock=lambda: 0.0)
    assert receipts == [] and s.count("POST", "/projects/SELF/sourcecode") == 1


def test_clear_upload_failure_is_incomplete_result(zip_file):
    s = FakeSession().on("POST", "/projects/SELF/sourcecode", Resp(400))
    r = run_scan(IvasHttpClient(settings(), session=s), zip_file, sha(zip_file), "baseline", "n", settings=settings(),
                 sleep=lambda _x: None, clock=lambda: 0.0)
    assert not r.complete and r.incomplete_reasons == ["http_error"]


@pytest.mark.parametrize("state", ["FAILED", "ERROR", "CANCELED", "CANCELLED"])
def test_failed_states(zip_file, state):
    s = FakeSession().on("GET", status_path(), Resp(200, {"anlStatusDivCd": "ANALYSIS"}), Resp(200, {"anlStatusDivCd": state}))
    r = scan(s, zip_file)
    assert not r.complete and r.incomplete_reasons == ["analysis_failed"] and r.status_code == state


def test_analysis_timeout(zip_file):
    t = iter(range(0, 1000, 30))
    s = FakeSession().on("GET", status_path(), Resp(200, {"anlStatusDivCd": "ANALYSIS"}))
    r = scan(s, zip_file, clock=lambda: float(next(t)))
    assert r.incomplete_reasons == ["analysis_timeout"] and not r.complete
    assert "not cancelled" in " ".join(r.notes)


def test_stop_keeps_remote_running(zip_file):
    flags = iter([False, False, True])
    s = FakeSession().on("GET", status_path(), Resp(200, {"anlStatusDivCd": "WAITING"}))
    r = scan(s, zip_file, stop=lambda: next(flags))
    assert r.incomplete_reasons == ["stop_requested"]
    text = " ".join(r.notes)
    assert "keeps running" in text and "not cancelled" in text
    assert s.count("GET", status_path()) == 2


def test_unknown_status_kept_polling(zip_file):
    s = results_session(FakeSession().on("GET", status_path(), Resp(200, {"anlStatusDivCd": "QUEUEING"}),
                                         Resp(200, {"anlStatusDivCd": "DONE"})))
    r = scan(s, zip_file)
    assert r.complete and any("QUEUEING" in n for n in r.notes)


def test_status_id_mismatch_in_scan(zip_file):
    s = FakeSession().on("GET", status_path(), Resp(200, {"projectId": "zzz", "anlStatusDivCd": "DONE"}))
    r = scan(s, zip_file)
    assert r.incomplete_reasons == ["id_mismatch"]


def done(s):
    return s.on("GET", status_path(), Resp(200, {"anlStatusDivCd": "DONE"}))


def test_multi_page_library(zip_file):
    items = [lib_item(f"CVE-2026-{i}") for i in range(5)]
    s = results_session(done(FakeSession()), summary=summary_body(components=5),
                        library=[page(items[0:2], 5), page(items[2:4], 5), page(items[4:], 5)])
    r = scan(s, zip_file)
    assert r.complete, r.notes
    assert [f.id for f in r.findings] == sorted(f"CVE-2026-{i}" for i in range(5))
    f = r.findings[0]
    assert (f.kind, f.identifier, f.version, f.patched_version, f.action, f.score, f.locations) == \
        ("library", "example:lib", "1.0.0", "1.0.1", "NE", 8.0, ["pom.xml"])
    params = [c["params"]["page"] for c in s.calls if c["path"] == res("libraryvulnerabilities")]
    assert params == [0, 1, 2]
    assert r.counts["components"] == 5


def test_file_components_with_matched_files_pagination(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(fileComponents=2),
                        main=[page([file_item("CVE-1", "comp-1"), file_item("CVE-2", "comp-1")], 2)],
                        potential=[page([file_item("CVE-3", "comp 2")], 1)],
                        matched={"comp-1": [page([{"file": {"fullPath": "one/vendor.js"}},
                                                  {"file": {"fullPath": "two/vendor.js"}}], 3),
                                            page([{"file": {"fullPath": "three/vendor.js"}}], 3)],
                                 "comp%202": [page([{"file": {"fullPath": "x.js"}}], 1)]})
    r = scan(s, zip_file)
    assert r.complete, r.notes
    by = {f.id: f for f in r.findings}
    assert by["CVE-1"].locations == ["one/vendor.js", "two/vendor.js", "three/vendor.js"]
    assert by["CVE-1"].kind == "file_component" and by["CVE-1"].component_id == "comp-1"
    assert by["CVE-1"].identifier == "comp-1"
    assert by["CVE-3"].kind == "file_component_potential" and by["CVE-3"].locations == ["x.js"]
    # matched files fetched once per component
    assert s.count("GET", res("filecomponents/comp-1/matchedfiles")) == 2


def test_sw_items_are_unsupported(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(swComponents=1),
                        sw=[page([{"id": "CVE-SW-1"}], 1)])
    r = scan(s, zip_file)
    assert not r.complete and r.incomplete_reasons == ["unsupported_sw"] and r.findings == []


def test_page_missing_on_error(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(components=1),
                        library=[page([lib_item("A"), lib_item("B")], 3), Resp(404)])
    r = scan(s, zip_file)
    assert not r.complete
    assert "page_missing" in r.incomplete_reasons and "http_error" in r.incomplete_reasons
    assert len(r.findings) == 2                               # kept, but not "complete"


def test_page_missing_on_early_empty_page(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(components=1),
                        library=[page([lib_item("A"), lib_item("B")], 4), page([], 4)])
    r = scan(s, zip_file)
    assert r.incomplete_reasons == ["page_missing"]


def test_total_mismatch_when_total_changes(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(components=1),
                        library=[page([lib_item("A"), lib_item("B")], 3), page([lib_item("C")], 4), page([], 4)])
    r = scan(s, zip_file)
    assert "total_mismatch" in r.incomplete_reasons


def test_total_mismatch_when_more_items_than_total(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(components=1),
                        library=[page([lib_item("A"), lib_item("B")], 1)])
    r = scan(s, zip_file)
    assert r.incomplete_reasons == ["total_mismatch"]


def test_paging_fault_repeat_with_a_lost_row_is_a_summary_mismatch_in_exact_mode(zip_file):
    # A repeated on page 1 while a third vulnerability was lost: rows == totalElements, but 2 distinct vs summary 3
    s = results_session(done(FakeSession()), summary=summary_body(components=3),
                        library=[page([lib_item("A"), lib_item("B")], 3), page([lib_item("A")], 3)])
    r = scan(s, zip_file)
    assert r.incomplete_reasons == ["summary_mismatch"] and len(r.findings) == 2
    assert any("components.total=3 but 2 distinct library vulnerabilities in 3 rows" in n for n in r.notes), r.notes


def test_duplicate_matched_file(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(fileComponents=1), main=[page([file_item()], 1)],
                        matched={"comp-1": [page([{"file": {"fullPath": "a.js"}}, {"file": {"fullPath": "a.js"}}], 2)]})
    r = scan(s, zip_file, file_components="count")                 # today's rule
    assert r.incomplete_reasons == ["duplicate_result"]
    r = scan(s, zip_file)                                          # report: the component is listed, marked
    assert r.complete and r.findings[0].files_unread and r.findings[0].locations == ["a.js"]


def test_page_safety_cap(zip_file):
    # every page is short (1 item for size 2) → the safety cap stops the walk
    s = results_session(done(FakeSession()), summary=summary_body(components=1),
                        library=[lambda call: page([lib_item(f"X{call['params']['page']}")], 1000)])
    r = scan(s, zip_file, page_size=2)
    assert "page_missing" in r.incomplete_reasons
    assert s.count("GET", res("libraryvulnerabilities")) == 502   # 1000/2 + 2


def test_summary_mismatch(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(components=0), library=[page([lib_item()], 1)])
    r = scan(s, zip_file)
    assert r.incomplete_reasons == ["summary_mismatch"]
    assert any("summary check (exact)" in n and "not confirmed" in n for n in r.notes)


def test_summary_components_must_equal_distinct_library_vulnerabilities_exactly(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(components=2), library=[page([lib_item()], 1)])
    r = scan(s, zip_file)
    assert r.incomplete_reasons == ["summary_mismatch"] and not r.complete
    assert any("components.total=2 but 1 distinct library vulnerabilities in 1 rows" in n for n in r.notes)


def test_summary_check_nonzero_relaxes_components(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(components=2), library=[page([lib_item()], 1)])
    r = scan(s, zip_file, summary_check="nonzero")
    assert r.complete, r.notes
    assert any("summary check (nonzero)" in n for n in r.notes)
    s = results_session(done(FakeSession()), summary=summary_body(components=0), library=[page([lib_item()], 1)])
    assert scan(s, zip_file, summary_check="nonzero").incomplete_reasons == ["summary_mismatch"]


def test_file_and_sw_summary_stay_zero_vs_nonzero_in_exact_mode(zip_file):
    # fileComponents.total=5 vs 1 row: the mapping is not confirmed, only zero / non-zero is compared
    s = results_session(done(FakeSession()), summary=summary_body(fileComponents=5), main=[page([file_item()], 1)],
                        matched={"comp-1": [page([{"file": {"fullPath": "a.js"}}], 1)]})
    r = scan(s, zip_file)
    assert r.complete, r.notes


def test_ivas_settings_reads_summary_check():
    from sbmig.remediations.ivas import ivas_settings
    assert ivas_settings(SimpleNamespace(remediation=RemediationConfig()), env={}).summary_check == "exact"
    cfg = SimpleNamespace(remediation=RemediationConfig(ivas_summary_check="nonzero"))
    assert ivas_settings(cfg, env={}).summary_check == "nonzero"


def test_summary_category_without_endpoint(zip_file):
    # remediation.unhandled_categories: incomplete keeps the earlier rule; the default `report` is in
    # test_unhandled_categories.py
    s = results_session(done(FakeSession()), summary=summary_body(binaryComponents=2))
    r = scan(s, zip_file, unhandled_categories="incomplete")
    assert r.incomplete_reasons == ["summary_mismatch"] and r.unhandled == {}


def test_summary_unreadable_is_http_error(zip_file):
    s = results_session(done(FakeSession()))
    s.routes[("GET", res("summary"))] = [Resp(200, {"summary": {}})]
    r = scan(s, zip_file)
    assert r.incomplete_reasons == ["http_error"] and not r.complete


def test_malformed_item_is_not_dropped_silently(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(components=2),
                        library=[page([lib_item("A"), {"library": {"identifier": "x:y"}}], 2)])
    r = scan(s, zip_file)
    assert r.incomplete_reasons == ["http_error"] and any("malformed" in n for n in r.notes)


def test_stop_before_upload_sends_nothing(zip_file):
    s = FakeSession()
    r = run_scan(IvasHttpClient(settings(), session=s), zip_file, sha(zip_file), "baseline", "n", stop=lambda: True,
                 settings=settings(), sleep=lambda _x: None, clock=lambda: 0.0)
    assert r.incomplete_reasons == ["stop_requested"] and s.calls == []


def test_request_errors_before_sending_are_ivas_errors_not_crashes():
    class Broken(FakeSession):
        def request(self, method, url, **kw):
            self.calls.append({"method": method, "url": url})
            raise requests.exceptions.MissingSchema("Invalid URL '/session': No scheme supplied")

    c = IvasHttpClient(settings(), session=Broken())
    with pytest.raises(IvasError) as e:
        c.status(P, A)
    assert e.value.code == "login_failed" and PASSWORD not in str(e.value)

    s = FakeSession()

    def invalid(call):
        raise requests.exceptions.InvalidURL("bad url")
    s.on("GET", status_path(), invalid)
    with pytest.raises(IvasError) as e:
        IvasHttpClient(settings(), session=s).status(P, A)
    assert e.value.code == "http_error"


# ---------------------------------------------------------------------------- file component ids with "|" (company: ossId)
def test_pipe_component_id_is_one_encoded_path_segment():
    s = FakeSession().on("GET", res("filecomponents/11560%7C934982/matchedfiles"),
                         page([{"file": {"fullPath": "a.js"}}], 1))
    pg = IvasHttpClient(settings(), session=s).page(P, A, "matched_files", 0, 100, component_id="11560|934982")
    assert pg.total == 1
    assert s.calls[-1]["path"].endswith("/result/filecomponents/11560%7C934982/matchedfiles")


def test_pipe_component_id_round_trips_into_the_finding(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(fileComponents=1),
                        main=[page([file_item("CVE-1", "11560|934982")], 1)],
                        matched={"11560%7C934982": [page([{"file": {"fullPath": "web/lib.js"}}], 1)]})
    r = scan(s, zip_file)
    assert r.complete, r.notes
    f = r.findings[0]
    assert f.component_id == "11560|934982" and f.locations == ["web/lib.js"]
    assert not any("ossId" in n for n in r.notes)


@pytest.mark.parametrize("item", [
    {"id": "CVE-1", "fileComponent": {"ossId": "11560|934982", "version": "1.0"}, "action": {"actionDivCd": "NE"}},
    {"id": "CVE-1", "ossId": "11560|934982", "fileComponent": {"version": "1.0"}, "action": {"actionDivCd": "NE"}},
])
def test_oss_id_is_used_only_without_file_component_id_and_noted(zip_file, item):
    s = results_session(done(FakeSession()), summary=summary_body(fileComponents=1), main=[page([item], 1)],
                        matched={"11560%7C934982": [page([{"file": {"fullPath": "web/lib.js"}}], 1)]})
    r = scan(s, zip_file)
    assert r.complete, r.notes
    assert r.findings[0].component_id == "11560|934982"
    assert any("ossId" in n and "no fileComponent.id" in n for n in r.notes)


def test_file_component_id_wins_over_oss_id(zip_file):
    item = file_item("CVE-1", "comp-1")
    item["fileComponent"]["ossId"] = "11560|934982"
    s = results_session(done(FakeSession()), summary=summary_body(fileComponents=1), main=[page([item], 1)],
                        matched={"comp-1": [page([{"file": {"fullPath": "a.js"}}], 1)]})
    r = scan(s, zip_file)
    assert r.complete and r.findings[0].component_id == "comp-1"


# ---------------------------------------------------------------------------- action codes
def test_action_code_table_and_helpers():
    assert ACTION_MEANINGS == {"NE": "조치 필요", "NP": "조치계획 미등록", "PL": "조치예정", "OT": "조치일 경과",
                               "PC": "패치 완료", "IG": "조치 예외"}
    assert action_meaning(" pc ") == "패치 완료" and action_meaning("") == "코드 없음"
    assert action_meaning("ZZ") == "알 수 없는 코드"
    assert ignore_set(None) == frozenset() and ignore_set([" ig ", "", "pc"]) == {"PC", "IG"}
    assert ignore_set(SimpleNamespace(remediation=RemediationConfig())) == frozenset()     # default: nothing ignored
    assert ignore_set([]) == frozenset()
    assert ignore_set(SimpleNamespace(remediation=RemediationConfig(ignore_actions=["ne"]))) == {"NE"}
    fs = [Finding(id="a", kind="library", identifier="x", action="NE"),
          Finding(id="b", kind="library", identifier="x", action=" pc"),
          Finding(id="c", kind="library", identifier="x", action=""),
          Finding(id="d", kind="library", identifier="x", action="zz")]
    act, ign = split_findings(fs, ignore_set(["PC", "IG"]))
    assert [f.id for f in act] == ["a", "c", "d"] and [f.id for f in ign] == ["b"]
    act, ign = split_findings(fs, ignore_set(None))                 # default: every code is actionable
    assert [f.id for f in act] == ["a", "b", "c", "d"] and ign == []
    assert unknown_actions(fs) == ["(empty)", "ZZ"]


# ---------------------------------------------------------------------------- file components: report only (v2.1z-bc)
def _file_scan(zip_file, mode, *, main=None, matched=None, summary=None):
    s = results_session(done(FakeSession()), summary=summary or summary_body(components=1, fileComponents=1),
                        library=[page([lib_item()], 1)], main=main, matched=matched)
    return scan(s, zip_file, file_components=mode), s


def test_report_mode_a_404_on_matched_files_lists_the_finding_without_files(zip_file):
    """The cluster's case: the matched-files call answered 404. With `report` the scan stays complete, the component
    is kept and marked, the note names the component and the cleaned error."""
    s_main = [page([file_item("CVE-F1", "11560|934982")], 1)]
    r, _s = _file_scan(zip_file, "report", main=s_main, matched={"11560%7C934982": [Resp(404, {"error": "nf"})]})
    assert r.complete and r.incomplete_reasons == [] and r.file_complete, (r.incomplete_reasons, r.notes)
    f = next(x for x in r.findings if x.kind == "file_component")
    assert f.files_unread and f.locations == [] and f.component_id == "11560|934982"
    assert any("matched_files(11560|934982)" in n and "404" in n for n in r.notes), r.notes
    assert [x.kind for x in r.findings].count("library") == 1


def test_report_mode_a_500_on_the_file_list_keeps_the_scan_complete(zip_file):
    r, _s = _file_scan(zip_file, "report", main=[Resp(500, {"error": "boom"})] * 3)
    assert r.complete and r.incomplete_reasons == [] and not r.file_complete, r.notes
    assert any(n.startswith("file_main: page 0 could not be read") for n in r.notes), r.notes
    assert any("file components are only listed" in n for n in r.notes), r.notes
    assert [f.kind for f in r.findings] == ["library"]


def test_report_mode_a_file_summary_mismatch_is_a_note(zip_file):
    r, _s = _file_scan(zip_file, "report", summary=summary_body(components=1, fileComponents=4))
    assert r.complete and "summary_mismatch" not in r.incomplete_reasons and not r.file_complete, r.notes
    assert any("summary fileComponents.total=4" in n for n in r.notes)


def test_report_mode_keeps_the_library_and_sw_rules(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(components=2),
                        library=[page([lib_item()], 1)])
    r = scan(s, zip_file, file_components="report")
    assert not r.complete and "summary_mismatch" in r.incomplete_reasons


def test_report_mode_a_file_finding_returned_twice_is_a_note(zip_file):
    """A duplicate inside the file lists is a failure of the file part: a note under `report`, as before under `count`."""
    main = [page([file_item("CVE-F1", "comp-1"), file_item("CVE-F1", "comp-1")], 2)]
    matched = {"comp-1": [page([{"file": {"fullPath": "a.js"}}], 1)]}
    r, _s = _file_scan(zip_file, "report", main=main, matched=matched)
    assert r.complete and r.incomplete_reasons == [] and not r.file_complete, r.notes
    assert any("returned more than once" in n for n in r.notes)
    assert [f.kind for f in r.findings].count("file_component") == 1
    r, _s = _file_scan(zip_file, "count", main=main, matched=matched)
    assert not r.complete and r.incomplete_reasons == ["duplicate_result"]


def test_count_mode_keeps_todays_rule(zip_file):
    s_main = [page([file_item("CVE-F1", "comp-1")], 1)]
    r, _s = _file_scan(zip_file, "count", main=s_main, matched={"comp-1": [Resp(404, {"error": "nf"})]})
    assert not r.complete and r.incomplete_reasons == ["http_error", "page_missing"], r.incomplete_reasons
    r, _s = _file_scan(zip_file, "count", main=[Resp(500, {"error": "boom"})] * 3)
    assert not r.complete and "page_missing" in r.incomplete_reasons


def test_ivas_settings_reads_file_components():
    from types import SimpleNamespace

    from sbmig.core.config import RemediationConfig
    from sbmig.remediations.ivas import ivas_settings
    assert ivas_settings(SimpleNamespace(remediation=RemediationConfig())).file_components == "report"
    assert ivas_settings(SimpleNamespace(remediation=RemediationConfig(file_components="count"))).file_components == "count"


# ---------------------------------------------------------------------------- library rows listed once per place
def lib_row(cve, ident="com.example:lib", version="1.0.0", loc="pom.xml", action="NE", score=7.5, patched="1.0.1"):
    return {"id": cve, "library": {"identifier": ident, "version": version, "info": {"patchedVersion": patched}},
            "detectedLocations": [{"filePath": loc}], "action": {"actionDivCd": action},
            "rating": [{"version": "v3", "score": score}]}


def _photographed_rows():
    """28 vulnerabilities, the first 26 found in two places: 54 rows on ONE page."""
    first = [lib_row(f"CVE-0000-{1000 + i}", ident=f"com.example:lib-{i}", loc="app/pom.xml") for i in range(28)]
    second = [lib_row(f"CVE-0000-{1000 + i}", ident=f"com.example:lib-{i}", loc="web/pom.xml") for i in range(26)]
    return first + second


def test_rows_listed_once_per_place_are_merged_and_the_summary_counts_distinct_vulnerabilities(zip_file):
    rows = _photographed_rows()
    events = []
    s = results_session(done(FakeSession()), summary=summary_body(components=28), library=[page(rows, 54)])
    r = scan(s, zip_file, page_size=100, journal=events.append)
    assert r.complete and r.incomplete_reasons == [], r.notes
    assert len(r.findings) == 28
    by = {f.id: f for f in r.findings}
    assert by["CVE-0000-1000"].locations == ["app/pom.xml", "web/pom.xml"]
    assert by["CVE-0000-1027"].locations == ["app/pom.xml"]
    repeats = [n for n in r.notes if "listed 2 times (locations merged)" in n]
    assert len(repeats) == 26
    assert "library: library|CVE-0000-1000|com.example:lib-0|1.0.0 listed 2 times (locations merged)" in r.notes
    assert any("components==library distinct vulnerabilities (exact)" in n for n in r.notes)
    lib = [e for e in events if e.get("event") == "ivas_pages" and e["kind"] == "library"]
    assert lib == [{"event": "ivas_pages", "label": "baseline", "kind": "library", "items": 54, "total": 54,
                    "pages": 1, "distinct": 28}]


def test_the_same_rows_with_summary_27_stay_a_summary_mismatch(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(components=27), library=[page(_photographed_rows(), 54)])
    r = scan(s, zip_file, page_size=100)
    assert not r.complete and r.incomplete_reasons == ["summary_mismatch"]
    assert ("summary components.total=27 but 28 distinct library vulnerabilities in 54 rows were returned over all "
            "pages (remediation.ivas_summary_check: exact)") in r.notes


def test_a_key_listed_three_times(zip_file):
    rows = [lib_row("CVE-0000-0001", loc=p) for p in ("a/pom.xml", "b/pom.xml", "c/pom.xml")]
    s = results_session(done(FakeSession()), summary=summary_body(components=1), library=[page(rows, 3)])
    r = scan(s, zip_file, page_size=100)
    assert r.complete, r.notes
    (f,) = r.findings
    assert f.locations == ["a/pom.xml", "b/pom.xml", "c/pom.xml"]
    assert "library: library|CVE-0000-0001|com.example:lib|1.0.0 listed 3 times (locations merged)" in r.notes


def test_rows_that_disagree_take_the_row_that_needs_more(zip_file):
    rows = [lib_row("CVE-0000-0002", loc="a/pom.xml", action="IG", score=5.0, patched="1.0.1"),
            lib_row("CVE-0000-0002", loc="b/pom.xml", action="NE", score=9.1, patched="1.0.2")]
    s = results_session(done(FakeSession()), summary=summary_body(components=1), library=[page(rows, 2)])
    r = scan(s, zip_file, page_size=100)
    assert r.complete, r.notes
    (f,) = r.findings
    # IG (조치 예외) is closed, NE is open: NE wins; the higher score wins; the first patched version is kept
    assert (f.action, f.score, f.patched_version, f.locations) == ("NE", 9.1, "1.0.1", ["a/pom.xml", "b/pom.xml"])
    assert ("library: library|CVE-0000-0002|com.example:lib|1.0.0 listed 2 times (locations merged, "
            "action IG / NE: kept NE, score 5 / 9.1: kept 9.1, patchedVersion 1.0.1 / 1.0.2: kept 1.0.1)") in r.notes


@pytest.mark.parametrize("codes, kept", [
    (("IG", "NE"), "NE"),          # an open code beats a closed one
    (("PC", "IG"), "PC"),          # every row closed: the first row's code
    (("IG", ""), ""),              # an empty code is open
    (("IG", "ZZ"), "ZZ"),          # an unknown code is open
    (("NE", "PL"), "NE"),          # several open codes: the first
])
def test_the_merged_action_is_the_first_open_code(zip_file, codes, kept):
    rows = [lib_row("CVE-0000-0005", loc=f"m{i}/pom.xml", action=c) for i, c in enumerate(codes)]
    s = results_session(done(FakeSession()), summary=summary_body(components=1), library=[page(rows, 2)])
    (f,) = scan(s, zip_file, page_size=100).findings
    assert f.action == kept


def test_a_stored_merged_finding_stays_actionable_when_ig_is_ignored_later(zip_file):
    """The merge does not read remediation.ignore_actions: a scan stored under the default and split again after
    the operator set ignore_actions: [IG] keeps a vulnerability that one place calls NE."""
    rows = [lib_row("CVE-0000-0006", loc="a/pom.xml", action="IG"), lib_row("CVE-0000-0006", loc="b/pom.xml")]
    s = results_session(done(FakeSession()), summary=summary_body(components=1), library=[page(rows, 2)])
    r = scan(s, zip_file, page_size=100)
    stored = [Finding.from_dict(json.loads(json.dumps(f.to_dict()))) for f in r.findings]
    act, ign = split_findings(stored, ignore_set(["IG"]))
    assert [f.action for f in act] == ["NE"] and ign == []
    assert not hasattr(IvasSettings(), "ignore_actions")


def test_a_repeat_note_stays_short_however_many_values_the_server_sends(zip_file):
    rows = [lib_row("CVE-0000-0007", loc=f"m{i}/pom.xml", patched=f"9.{i}.0-" + "x" * 50, action=f"Z{i}")
            for i in range(400)]
    s = results_session(done(FakeSession()), summary=summary_body(components=1), library=[page(rows, 400)])
    r = scan(s, zip_file, page_size=1000)
    assert r.complete, r.incomplete_reasons
    (f,) = r.findings
    assert len(f.locations) == 400 and f.action == "Z0" and f.patched_version.startswith("9.0.0-")
    note = next(n for n in r.notes if "listed 400 times" in n)
    assert len(note) < 600, len(note)
    assert "action Z0 / Z1 / Z2 / Z3 / Z4 … +395 more: kept Z0" in note
    assert "patchedVersion 9.0.0-" + "x" * 34 + "… / " in note and "… +395 more: kept 9.0.0-" in note


def test_a_nan_score_never_wins(zip_file):
    # across rows: the NaN row has no score (read per row), the merge keeps 9.8
    rows = [lib_row("CVE-0000-0008", loc="a/pom.xml", score=float("nan")), lib_row("CVE-0000-0008", loc="b/pom.xml",
                                                                                     score=9.8)]
    s = results_session(done(FakeSession()), summary=summary_body(components=1), library=[page(rows, 2)])
    r = scan(s, zip_file, page_size=100)
    (f,) = r.findings
    assert f.score == 9.8
    assert any("score - / 9.8: kept 9.8" in n for n in r.notes), r.notes
    # inside one row: a NaN or infinite rating is skipped, a row with only non-finite ratings has no score
    item = lib_row("CVE-0000-0009")
    item["rating"] = [{"score": float("nan")}, {"score": float("inf")}, {"score": 6.1}]
    only_bad = lib_row("CVE-0000-0010", ident="com.example:other")
    only_bad["rating"] = [{"score": float("nan")}]
    s = results_session(done(FakeSession()), summary=summary_body(components=2), library=[page([item, only_bad], 2)])
    by = {f.id: f.score for f in scan(s, zip_file, page_size=100).findings}
    assert by == {"CVE-0000-0009": 6.1, "CVE-0000-0010": None}


def test_an_empty_first_patched_version_does_not_hide_the_hint(zip_file):
    rows = [lib_row("CVE-0000-0003", loc="a/pom.xml", patched=""), lib_row("CVE-0000-0003", loc="b/pom.xml")]
    s = results_session(done(FakeSession()), summary=summary_body(components=1), library=[page(rows, 2)])
    (f,) = scan(s, zip_file, page_size=100).findings
    assert f.patched_version == "1.0.1"


def test_rows_fewer_than_total_elements_stay_incomplete_with_repeats(zip_file):
    rows = [lib_row("CVE-0000-0004", loc="a/pom.xml"), lib_row("CVE-0000-0004", loc="b/pom.xml")]
    s = results_session(done(FakeSession()), summary=summary_body(components=1), library=[page(rows, 3), page([], 3)])
    r = scan(s, zip_file, page_size=100)
    assert not r.complete and r.incomplete_reasons == ["page_missing"]
    assert any("summary check (exact): components: not compared (library pages incomplete)" in n for n in r.notes)


def test_a_repeat_on_the_next_page_is_merged_in_exact_mode(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(components=2),
                        library=[page([lib_row("A", loc="a/pom.xml"), lib_row("B")], 3),
                                 page([lib_row("A", loc="b/pom.xml")], 3)])
    r = scan(s, zip_file)
    assert r.complete, r.notes
    assert {f.id: f.locations for f in r.findings} == {"A": ["a/pom.xml", "b/pom.xml"], "B": ["pom.xml"]}


def test_nonzero_mode_keeps_duplicate_result_for_an_identical_row_on_another_page(zip_file):
    # the same row served on two pages: the paging fault nonzero mode cannot see in the summary
    s = results_session(done(FakeSession()), summary=summary_body(components=3),
                        library=[page([lib_row("A"), lib_row("B")], 3), page([lib_row("A")], 3)])
    r = scan(s, zip_file, summary_check="nonzero")
    assert r.incomplete_reasons == ["duplicate_result"] and len(r.findings) == 2
    assert ("library: library|A|com.example:lib|1.0.0 returned again on page 1, identical to a row of page 0"
            in r.notes)
    # a row of the same key with another location on the next page is a second place: merged
    s = results_session(done(FakeSession()), summary=summary_body(components=2),
                        library=[page([lib_row("A", loc="a/pom.xml"), lib_row("B")], 3),
                                 page([lib_row("A", loc="b/pom.xml")], 3)])
    r = scan(s, zip_file, summary_check="nonzero")
    assert r.complete, r.notes
    assert {f.id: f.locations for f in r.findings}["A"] == ["a/pom.xml", "b/pom.xml"]
    # an identical row on the SAME page is merged
    s = results_session(done(FakeSession()), summary=summary_body(components=1),
                        library=[page([lib_row("A"), lib_row("A")], 2)])
    r = scan(s, zip_file, summary_check="nonzero")
    assert r.complete and len(r.findings) == 1, r.notes


def test_no_repeats_no_merge_note(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(components=2),
                        library=[page([lib_row("A"), lib_row("B", ident="com.example:other")], 2)])
    r = scan(s, zip_file)
    assert r.complete and len(r.findings) == 2, r.notes
    assert not any("listed" in n or "returned again" in n for n in r.notes)


def test_repeat_notes_are_bounded_and_disagreements_come_first(zip_file):
    rows = []
    for i in range(60):
        rows += [lib_row(f"CVE-0000-{i:04d}", loc="a/pom.xml"),
                 lib_row(f"CVE-0000-{i:04d}", loc="b/pom.xml", score=9.9 if i == 59 else 7.5)]
    s = results_session(done(FakeSession()), summary=summary_body(components=60), library=[page(rows, 120)])
    r = scan(s, zip_file, page_size=200)
    assert r.complete and len(r.findings) == 60, r.notes
    listed = [n for n in r.notes if " listed 2 times " in n]
    assert len(listed) == 50 and "CVE-0000-0059" in listed[0] and "score 7.5 / 9.9: kept 9.9" in listed[0]
    assert "library: 10 more keys listed more than once (locations merged)" in r.notes


def test_a_merged_finding_reaches_the_inventory_and_the_plan_with_both_locations(zip_file, tmp_path):
    """Both places reach the inventory. A library Maven resolves is located through the dependency tree (the IVAS
    locations are not read); a library Maven does not resolve is looked up by its IVAS locations, so a jar
    bundled in two places is a vendored item with both paths and the plan leaves it to manual review."""
    from sbmig.remediations import planner
    from sbmig.remediations.inventory import build_inventory
    from sbmig.remediations.models import (
        O_DIRECT_LITERAL,
        O_VENDORED,
        Inventory,
        ModuleResolution,
        ResolvedDep,
        ResolvedModel,
    )

    project = tmp_path / "proj"
    for rel, text in {
        "pom.xml": "<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId>"
                   "<artifactId>root</artifactId><version>1</version><packaging>pom</packaging>"
                   "<modules><module>app</module><module>web</module></modules></project>\n",
        "app/pom.xml": "<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId>"
                       "<artifactId>app</artifactId><version>1</version>\n<dependencies><dependency>"
                       "<groupId>com.example</groupId><artifactId>lib</artifactId>\n<version>1.0.0</version>\n"
                       "</dependency></dependencies></project>\n",
        "web/pom.xml": "<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId>"
                       "<artifactId>web</artifactId><version>1</version>\n<dependencies><dependency>"
                       "<groupId>com.example</groupId><artifactId>lib</artifactId>\n<version>1.0.0</version>\n"
                       "</dependency></dependencies></project>\n",
        "app/WEB-INF/lib/old-1.0.jar": "jar", "web/WEB-INF/lib/old-1.0.jar": "jar"}.items():
        (project / rel).parent.mkdir(parents=True, exist_ok=True)
        (project / rel).write_text(text, encoding="utf-8")
    rows = [lib_row("CVE-0000-0010", loc="app/pom.xml"), lib_row("CVE-0000-0011", ident="com.example:old",
                                                                  version="1.0", loc="app/WEB-INF/lib/old-1.0.jar"),
            lib_row("CVE-0000-0010", loc="web/pom.xml"), lib_row("CVE-0000-0011", ident="com.example:old",
                                                                  version="1.0", loc="web/WEB-INF/lib/old-1.0.jar")]
    s = results_session(done(FakeSession()), summary=summary_body(components=2), library=[page(rows, 4)])
    r = scan(s, zip_file, page_size=100)
    assert r.complete and len(r.findings) == 2, r.notes

    lib = ResolvedDep(group_id="com.example", artifact_id="lib", version="1.0.0", direct=True)
    resolved = ResolvedModel(complete=True, modules=[
        ModuleResolution(dir=d, group_id="com.example", artifact_id=d, version="1", dependencies=[lib])
        for d in ("app", "web")])
    inv = build_inventory(project, r.findings, resolved)
    by = {it.ga: it for it in inv.items if it.origin == O_VENDORED}
    assert by["com.example:old"].paths == ["app/WEB-INF/lib/old-1.0.jar", "web/WEB-INF/lib/old-1.0.jar"]
    direct = sorted((it.location.pom, it.finding_ids) for it in inv.items if it.origin == O_DIRECT_LITERAL)
    assert direct == [("app/pom.xml", ["CVE-0000-0010"]), ("web/pom.xml", ["CVE-0000-0010"])]

    class Source:
        def versions(self, g, a):
            return ["1.0.0", "1.0.1"]

        def evidence(self, g, a, v):
            return "repository:repo.invalid"

    cfg = SimpleNamespace(remediation=RemediationConfig())
    plan = planner.plan_round(project, Inventory(items=inv.items), cfg, Source(), round=1, source_tree_hash="t" * 64)
    assert sorted(e.pom for p in plan.proposals for e in p.edits) == ["app/pom.xml", "web/pom.xml"]
    assert [(x.ga, x.reason) for x in plan.residuals] == [("com.example:old", "manual_review")]


def test_the_merge_itself_skips_a_nan_score():
    from sbmig.remediations.ivas import _merge_library_rows
    rows = [Finding(id="CVE-0000-0011", kind="library", identifier="com.example:lib", version="1", score=float("nan")),
            Finding(id="CVE-0000-0011", kind="library", identifier="com.example:lib", version="1", score=9.8)]
    merged, differs = _merge_library_rows(rows)
    assert merged.score == 9.8 and differs == ["score nan / 9.8: kept 9.8"]


# ---------------------------------------------------------------------------- every row's action code decides the scope
def _merged(*codes):
    rows = [Finding(id="CVE-0000-0020", kind="library", identifier="com.example:lib", version="1", action=c,
                    locations=[f"m{i}/pom.xml"]) for i, c in enumerate(codes)]
    from sbmig.remediations.ivas import _merge_library_rows
    return _merge_library_rows(rows)[0]


@pytest.mark.parametrize("codes", [("IG", "NE"), ("PC", "IG"), ("IG", "PC")])
@pytest.mark.parametrize("ignore", [(), ("IG",), ("NE",), ("PC",), ("IG", "NE"), ("PC", "IG")])
def test_a_merged_finding_is_ignored_only_when_every_row_code_is(codes, ignore):
    for order in (codes, tuple(reversed(codes))):
        f = _merged(*order)
        assert f.actions == list(order)
        act, ign = split_findings([f], ignore_set(list(ignore)))
        expect_ignored = all(c in ignore for c in codes)
        assert (len(ign) == 1) is expect_ignored and (len(act) == 1) is not expect_ignored, (order, ignore)


@pytest.mark.parametrize("code", ["NE", "PC", "IG", "", "ZZ"])
@pytest.mark.parametrize("ignore", [(), ("IG",), ("NE",), ("PC", "IG"), ("ZZ",)])
def test_a_one_row_finding_is_split_as_before(code, ignore):
    f = Finding(id="CVE-0000-0021", kind="library", identifier="com.example:lib", version="1", action=code)
    assert f.actions == []
    _act, ign = split_findings([f], ignore_set(list(ignore)))
    assert bool(ign) is (bool(code) and code in ignore)


def test_a_finding_stored_before_actions_existed_reads_as_before():
    old = {"id": "CVE-0000-0022", "kind": "library", "identifier": "com.example:lib", "version": "1", "action": "IG",
           "locations": ["pom.xml"], "score": 7.5}
    f = Finding.from_dict(old)
    assert f.actions == [] and f.action == "IG"
    assert split_findings([f], ignore_set(["IG"])) == ([], [f])
    assert split_findings([f], ignore_set(["NE"])) == ([f], [])


def test_actions_round_trip_through_a_stored_scan(zip_file):
    from sbmig.remediations.models import ScanResult
    rows = [lib_row("CVE-0000-0023", loc="a/pom.xml", action="IG"), lib_row("CVE-0000-0023", loc="b/pom.xml"),
            lib_row("CVE-0000-0024", ident="com.example:one")]
    s = results_session(done(FakeSession()), summary=summary_body(components=2), library=[page(rows, 3)])
    r = scan(s, zip_file, page_size=100)
    back = ScanResult.from_dict(json.loads(json.dumps(r.to_dict())))
    by = {f.id: f for f in back.findings}
    assert (by["CVE-0000-0023"].action, by["CVE-0000-0023"].actions) == ("NE", ["IG", "NE"])
    assert (by["CVE-0000-0024"].action, by["CVE-0000-0024"].actions) == ("NE", [])
    assert back.to_dict() == r.to_dict()
    # an unknown code in a non-representative row is still reported as unknown
    assert unknown_actions([_merged("NE", "ZZ")]) == ["ZZ"]
