"""v2.1z-cp, the web side: a run whose final builds passed (`build_passed` true) and that is not a success because of
`hollow-reactor` or `restructure-failed` carries `build_passed` and `build_veto` ({flag, reason, reason_ko}) in its
status (single run and list row), and the admin page words its result with the flag instead of `incomplete`.

Every run folder here is written by the REAL orchestrator (the fakes of tests/loop stand in for Maven, OpenRewrite and
the model): a hollow reactor whose build passes, a restructure that failed with a passing build, an ordinary failed
build, a stopped run, an aborted run with a best-effort build after the abort, a framework run whose conversion is
done, a successful run. An old run folder is the hollow reactor's report without `build_passed`: it reads exactly as
before."""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sbmig.analyze import analyze_project
from sbmig.core.config import PACKAGE_ROOT
from sbmig.core.workspace import Workspace
from sbmig.report.result_line import report_exit_code, report_result_line
from sbmig.web import admin, create_app
from sbmig.web.admin import ADMIN_PASSWORD_ENV, _result_word
from tests.loop.fakes import FakeBuildRunner, FakeRestructurer, bad_build, compile_error, make_project, ok_build
from tests.loop.test_hollow_reactor import HOLLOW
from tests.loop.test_http_blocker_flow import DEP_LOG, blocked_build
from tests.loop.test_orchestrator import FOO, make_orch
from tests.loop.test_v21zck_reduced_run_records import _failing_build
from tests.loop.test_v21zck_reduced_run_records import _run as reduced_run

TEST_PASSWORD = "test-pass"
SALT = "00112233445566778899aabbccddeeff"
ITER = 1000
HOLLOW_KO = "Maven reactor가 컴파일하는 소스가 없습니다."
# the keys this increment adds; a run that is not of the new kind has none of build_veto
NEW = ("build_veto",)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(ADMIN_PASSWORD_ENV, raising=False)
    monkeypatch.delenv("SBMIG_REDACT_OUTPUT", raising=False)
    for key in ("SBMIG_TOKEN", "SBMIG_OPEN"):
        monkeypatch.delenv(key, raising=False)
    hashed = hashlib.pbkdf2_hmac("sha256", TEST_PASSWORD.encode(), bytes.fromhex(SALT), ITER).hex()
    monkeypatch.setattr(admin, "ADMIN_PASSWORD_PBKDF2", {"iterations": ITER, "salt_hex": SALT, "hash_hex": hashed})


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    shutil.copy(PACKAGE_ROOT / "config" / "artifacts.local-e2e.yml", repo / "config" / "artifacts.local-e2e.yml")
    app = create_app(tmp_path / "web", repo)
    app.state.admin_auth.fail_delay_s = 0
    return TestClient(app)


# ------------------------------------------------------------------------------------------- engine-made runs
def _ws(tmp_path: Path, name: str, files: dict[str, str] | None = None) -> Workspace:
    if files is None:
        src = make_project(tmp_path / name)
    else:
        src = tmp_path / name / "src" / "proj"
        for rel, text in files.items():
            p = src / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
    w = Workspace.from_input(src, tmp_path / name / "out", run_id="t-run")
    w.git_init()
    return w


def _engine_run(cfg, tmp_path: Path, kind: str):
    """Drive the real orchestrator into one way of ending; return (report, ws)."""
    if kind == "hollow":
        ws = _ws(tmp_path, kind, HOLLOW)
        rep = make_orch(cfg, ws, analyzer=analyze_project, build=FakeBuildRunner(ws, fn=lambda w, c: ok_build())).run()
    elif kind == "restructure":
        ws = _ws(tmp_path, kind)
        rep = make_orch(cfg, ws, restructurer=FakeRestructurer(ok=False),
                        build=FakeBuildRunner(ws, fn=lambda w, c: ok_build())).run()
    elif kind == "failed":
        ws = _ws(tmp_path, kind)
        rep = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=lambda w, c: bad_build(compile_error(FOO)))).run()
    elif kind == "success":
        ws = _ws(tmp_path, kind)
        rep = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=lambda w, c: ok_build())).run()
    elif kind == "stopped":
        ws = _ws(tmp_path, kind)
        ws.stop_requested = lambda: True          # type: ignore[method-assign]
        rep = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=lambda w, c: ok_build())).run()
    elif kind == "aborted":
        ws = _ws(tmp_path, kind)
        rep, _ = reduced_run(cfg, ws, build_fn=lambda w, c: blocked_build(DEP_LOG))
    elif kind == "fw-done":
        ws = _ws(tmp_path, kind)
        rep, _ = reduced_run(cfg, ws, build_fn=_failing_build)
    else:
        raise AssertionError(kind)
    return rep, ws


def _folder(client: TestClient, rid: str, ws: Workspace, report, *, drop: tuple[str, ...] = (),
            stop: bool = False) -> Path:
    """Copy the engine's run files into a web run folder and record how the run ended, as the web does."""
    rd = Path(client.app.state.manager.out_dir) / rid
    rd.mkdir(parents=True)
    data = json.loads((ws.run_dir / "report.json").read_text(encoding="utf-8"))
    for key in drop:
        data.pop(key, None)
    (rd / "report.json").write_text(json.dumps(data), encoding="utf-8")
    if (ws.run_dir / "journal.jsonl").is_file():
        shutil.copy(ws.run_dir / "journal.jsonl", rd / "journal.jsonl")
    (rd / "web-status.json").write_text(json.dumps({"run_id": rid, "exit_code": report_exit_code(report),
                                                    "flow": "full", "upload": f"{rid}.zip",
                                                    "stop_requested": stop}), encoding="utf-8")
    return rd


def _status(client: TestClient, rid: str) -> dict:
    r = client.get(f"/api/runs/{rid}")
    assert r.status_code == 200, r.text
    st = r.json()
    row = next(x for x in client.get("/api/runs").json()["runs"] if x["run_id"] == rid)
    for key in ("success", "exit_code", "build_passed", "build_veto", "conversion_complete"):
        assert row.get(key) == st.get(key), key          # the list row is the same status
    return st


def _admin_results(client: TestClient) -> dict[str, str | None]:
    assert client.post("/admin/api/login", json={"password": TEST_PASSWORD}).status_code == 200
    r = client.get("/admin/api/usage")
    assert r.status_code == 200, r.text
    return {x["run_id"]: x["result"] for p in r.json()["projects"] for x in p["run_list"]}


# ------------------------------------------------------------------------------------------- the new kind
def test_hollow_reactor_with_a_passing_build(cfg, tmp_path, client) -> None:
    rep, ws = _engine_run(cfg, tmp_path, "hollow")
    assert rep.build_passed is True and rep.success is False and "hollow-reactor" in rep.flags
    _folder(client, "hollow-20261130-100000-aaaaaa", ws, rep)
    st = _status(client, "hollow-20261130-100000-aaaaaa")
    assert st["success"] is False and st["exit_code"] == 2 and st["build_passed"] is True
    veto = st["build_veto"]
    assert veto["flag"] == "hollow-reactor"
    # the reason is the report's first hand-over line, as the report wrote it, and its Korean
    assert veto["reason"] == rep.handover.from_here[0]
    assert veto["reason"].startswith("the Maven reactor compiles no sources:")
    assert veto["reason_ko"].startswith(HOLLOW_KO)
    assert "conversion_complete" not in st
    assert _admin_results(client)["hollow-20261130-100000-aaaaaa"] == "hollow-reactor"


def test_restructure_failed_with_a_passing_build(cfg, tmp_path, client) -> None:
    rep, ws = _engine_run(cfg, tmp_path, "restructure")
    assert rep.build_passed is True and rep.success is False and "restructure-failed" in rep.flags
    _folder(client, "rs-20261130-100000-bbbbbb", ws, rep)
    st = _status(client, "rs-20261130-100000-bbbbbb")
    assert st["build_passed"] is True and st["exit_code"] == 2
    veto = st["build_veto"]
    assert veto["flag"] == "restructure-failed"
    assert veto["reason"].startswith("restructure step restructure.apply (layout) failed")
    assert veto["reason"] in rep.handover.from_here
    assert "구조" in veto["reason_ko"] or "재구성" in veto["reason_ko"]
    assert _admin_results(client)["rs-20261130-100000-bbbbbb"] == "restructure-failed"


# ------------------------------------------------------------------------------------------- unchanged kinds
def test_an_old_run_folder_reads_as_before(cfg, tmp_path, client) -> None:
    rep, ws = _engine_run(cfg, tmp_path, "hollow")
    _folder(client, "old-20261130-100000-cccccc", ws, rep, drop=("build_passed",))
    st = _status(client, "old-20261130-100000-cccccc")
    assert "build_passed" not in st and "build_veto" not in st
    assert st["success"] is False and st["exit_code"] == 2
    assert _admin_results(client)["old-20261130-100000-cccccc"] == "incomplete"


def test_an_ordinary_failed_build(cfg, tmp_path, client) -> None:
    rep, ws = _engine_run(cfg, tmp_path, "failed")
    assert rep.build_passed is False and " build=FAIL " in report_result_line(rep, 2)
    _folder(client, "bad-20261130-100000-dddddd", ws, rep)
    st = _status(client, "bad-20261130-100000-dddddd")
    assert st["build_passed"] is False and "build_veto" not in st and st["exit_code"] == 2
    assert _admin_results(client)["bad-20261130-100000-dddddd"] == "incomplete"


def test_a_stopped_run(cfg, tmp_path, client) -> None:
    rep, ws = _engine_run(cfg, tmp_path, "stopped")
    assert report_exit_code(rep) == 3
    _folder(client, "stop-20261130-100000-eeeeee", ws, rep, stop=True)
    st = _status(client, "stop-20261130-100000-eeeeee")
    assert st["user_stop"] is True and "build_veto" not in st and st.get("build_passed") is not True
    assert _admin_results(client)["stop-20261130-100000-eeeeee"] == "aborted"


def test_an_aborted_run_with_a_build_after_the_abort(cfg, tmp_path, client) -> None:
    rep, ws = _engine_run(cfg, tmp_path, "aborted")
    assert "aborted:http-blocked" in rep.flags and report_exit_code(rep) == 3
    _folder(client, "abort-20261130-100000-ffffff", ws, rep)
    st = _status(client, "abort-20261130-100000-ffffff")
    assert st["exit_code"] == 3 and "build_veto" not in st and st.get("abort_reason")
    assert _admin_results(client)["abort-20261130-100000-ffffff"] == "aborted"


def test_a_framework_run_whose_conversion_is_done(cfg, tmp_path, client) -> None:
    rep, ws = _engine_run(cfg, tmp_path, "fw-done")
    _folder(client, "fw-20261130-100000-121212", ws, rep)
    st = _status(client, "fw-20261130-100000-121212")
    assert st["conversion_complete"] is True and st["build_passed"] is False and "build_veto" not in st
    assert _admin_results(client)["fw-20261130-100000-121212"] == "converted"


def test_a_successful_run(cfg, tmp_path, client) -> None:
    rep, ws = _engine_run(cfg, tmp_path, "success")
    assert rep.success is True
    _folder(client, "ok-20261130-100000-343434", ws, rep)
    st = _status(client, "ok-20261130-100000-343434")
    assert st["success"] is True and st["build_passed"] is True and "build_veto" not in st
    assert _admin_results(client)["ok-20261130-100000-343434"] == "ok"


# ------------------------------------------------------------------------------------------- edges
def test_a_pod_that_died_after_the_report_is_not_marked(cfg, tmp_path, client) -> None:
    rep, ws = _engine_run(cfg, tmp_path, "hollow")
    rd = _folder(client, "dead-20261130-100000-565656", ws, rep)
    (rd / "web-status.json").write_text(json.dumps({"run_id": rd.name, "exit_code": 137, "flow": "full"}),
                                        encoding="utf-8")
    st = _status(client, rd.name)
    assert "build_veto" not in st and st["build_passed"] is True


def test_remediation_flow_has_no_veto(cfg, tmp_path, client) -> None:
    rep, ws = _engine_run(cfg, tmp_path, "hollow")
    rd = _folder(client, "rem-20261130-100000-787878", ws, rep)
    (rd / "web-status.json").write_text(json.dumps({"run_id": rd.name, "exit_code": 2, "flow": "remediation"}),
                                        encoding="utf-8")
    assert "build_veto" not in _status(client, rd.name)


@pytest.mark.parametrize("over", [{"handover": None}, {"handover": {"from_here": "x"}}, {"handover": 3},
                                  {"manual_followups": None, "handover": None}, {"flags": "hollow-reactor"}])
def test_odd_shapes_still_answer(cfg, tmp_path, client, over) -> None:
    rep, ws = _engine_run(cfg, tmp_path, "hollow")
    rd = _folder(client, "odd-20261130-100000-909090", ws, rep)
    data = json.loads((rd / "report.json").read_text(encoding="utf-8"))
    data.update(over)
    (rd / "report.json").write_text(json.dumps(data), encoding="utf-8")
    st = _status(client, rd.name)
    assert st["exit_code"] == 2
    if "flags" not in over:
        assert st["build_veto"]["flag"] == "hollow-reactor"
    assert client.get("/admin/api/usage").status_code in (200, 401)


def test_result_word_rule() -> None:
    base = {"success": False, "build_passed": True, "flags": ["hollow-reactor"], "flow": "full"}
    assert _result_word(2, base) == "hollow-reactor"
    assert _result_word(None, base) == "hollow-reactor"
    assert _result_word(2, {**base, "flags": ["restructure-failed"]}) == "restructure-failed"
    assert _result_word(2, {k: v for k, v in base.items() if k != "build_passed"}) == "incomplete"
    assert _result_word(2, {**base, "build_passed": False}) == "incomplete"
    assert _result_word(3, base) == "aborted"
    assert _result_word(137, base) == "exit 137"
    assert _result_word(2, {**base, "flags": ["hollow-reactor", "aborted"]}) == "incomplete"


def test_admin_page_words_the_new_results_in_the_caution_colour() -> None:
    import sbmig.web
    page = (Path(sbmig.web.__file__).parent / "static" / "admin.html").read_text(encoding="utf-8")
    assert "'hollow-reactor': ['warn', '소스 미이관 (빌드 통과)']" in page
    assert "'restructure-failed': ['warn', '재구성 실패 (빌드 통과)']" in page
    assert "'not-converted': ['warn', '변환 실패 (빌드 통과)']" in page
    # the words of the other results are unchanged
    assert "incomplete: ['warn', '미완료'], converted: ['ok', '변환 완료']," in page


# ------------------------------------------------------------------------------------------- order of the names
def _reduced_hollow_conversion_failed(cfg, tmp_path, monkeypatch):
    """The review's case: a framework run (reduced scope) whose conversion failed, whose build passed, on a tree that
    is also a hollow reactor, with the chained remediation switched on."""
    from tests.loop.fakes import FakeRewriteRunner
    from tests.loop.test_orchestrator_framework import FakeFw, install, reduced_orch
    install(monkeypatch, FakeFw())
    ws = _ws(tmp_path, "reduced-hollow", HOLLOW)
    c = cfg.model_copy(deep=True)
    c.remediation.after_migration = True
    rw = FakeRewriteRunner(ws, ok=False, error="Failed to parse pom: Invalid UTF-8 middle byte 0xce")
    orch, *_ = reduced_orch(c, ws, rewrite=rw)
    return orch.run(), ws


def test_a_failed_conversion_is_named_before_the_veto(cfg, tmp_path, client, monkeypatch) -> None:
    from sbmig.report.markdown import converted_nothing, result_label
    from sbmig.report.result_line import passed_build_veto
    rep, ws = _reduced_hollow_conversion_failed(cfg, tmp_path, monkeypatch)
    # the engine's facts: both names hold, and the reports' head names the failed conversion
    assert rep.build_passed is True and not rep.success
    assert passed_build_veto(rep) == "hollow-reactor" and converted_nothing(rep)
    assert result_label(rep) == "❌ NOT CONVERTED (the build passed)"
    rd = _folder(client, "convfail-20261130-100000-aabbcc", ws, rep)
    st = _status(client, rd.name)
    # the page and the admin page give it the reports' first name: the failed conversion, the build passed
    assert st["build_passed"] is True and "conversion_complete" not in st
    assert st["success"] is False and st["exit_code"] == 2
    veto = st["build_veto"]
    assert veto["flag"] == "rewrite-failed"
    assert veto["reason"].startswith("the automatic conversion (OpenRewrite) failed")
    assert veto["reason"] in rep.handover.from_here and veto.get("reason_ko")
    assert _admin_results(client)[rd.name] == "not-converted"
    # the same report without build_passed (an older folder) reads exactly as before this increment
    rd2 = _folder(client, "convfail-20261130-100001-ddeeff", ws, rep, drop=("build_passed",))
    old = _status(client, rd2.name)
    assert "build_veto" not in old and "build_passed" not in old
    assert _admin_results(client)[rd2.name] == "incomplete"


def test_the_plain_hollow_reactor_keeps_the_veto(cfg, tmp_path) -> None:
    from sbmig.web.runs import converted_nothing_in
    rep, ws = _engine_run(cfg, tmp_path, "hollow")
    data = json.loads((ws.run_dir / "report.json").read_text(encoding="utf-8"))
    assert converted_nothing_in(data) is False
    assert _result_word(2, data) == "hollow-reactor"
    for odd in (None, [], "x", {"flags": "rewrite-failed"}, {"flags": ["rewrite-failed"], "plan": "x"}):
        assert converted_nothing_in(odd) is False
