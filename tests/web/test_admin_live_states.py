"""v2.1z-fa: what a live card says is so. A remediation that did not start, the upload time after a restart of the web
process, a resumed remediation while it runs and after it ended, and the list when it is longer than its cap."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import pytest

from sbmig.web import admin, contract
from sbmig.web.app import create_app
from sbmig.web.runs import Run

from .test_admin import _env, repo  # noqa: F401 - fixtures
from .test_admin_live import (_ROW, ENDED, LIVE, RUNNING, _age, _journal, _live, _page, _request, _run, _w,
                              needs_node, web)  # noqa: F401 - web is a fixture
from .test_job_mode import TEMPLATE, FakeJobClient

NODE = {"event": "graph_node", "node": "remediation"}
SKIP = {"event": "remediation_skipped", "reason": "not_ready"}


def _utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(iso: str) -> float:
    return datetime.fromisoformat(iso).timestamp()


def _own(rd, status: str, updated: float | None = None) -> None:
    _w(rd / "remediation" / "state.json", json.dumps({"id": rd.name, "status": status, "updated": updated or time.time()}))


def _report(rd, status: str, **over) -> None:
    _w(rd / "report.json", json.dumps({"success": True, "remediation": {"status": status}, **over}))


# ------------------------------------------------------------------------------------- 1. did the remediation run
@pytest.mark.parametrize("events, report, own, chained, status", [
    ([NODE, SKIP], "skipped", None, False, "skipped"),                                        # not ready
    ([SKIP], "skipped", None, False, "skipped"),                                              # stop requested before it
    ([{"event": "graph_node_end", "node": "remediation", "not_started": True}], None, None, False, ""),
    ([NODE], None, None, False, ""),                                                          # the pod died before it began
    ([NODE], "SUCCEEDED", "SUCCEEDED", True, "SUCCEEDED"),
    ([NODE], "INCOMPLETE", "INCOMPLETE", True, "INCOMPLETE"),
    ([NODE], None, "RUNNING", True, "INTERRUPTED"),                                           # the pod died in it
])
def test_an_ended_run_says_whether_its_remediation_was_done(web, events, report, own, chained, status):  # noqa: F811
    app, client, _ = web
    run = _run(app, ENDED, done=True)
    _journal(run.run_dir, *events)
    if report:
        _report(run.run_dir, report)
    if own:
        _own(run.run_dir, own)
    applied = _live(client)[ENDED]["applied"]
    assert (applied["chained_remediation"], applied["remediation_status"]) == (chained, status)


def test_a_running_run_that_skipped_its_remediation_says_so_at_once(web):  # noqa: F811
    app, client, _ = web
    run = _run(app, RUNNING, active=True)
    _journal(run.run_dir, NODE)
    assert _live(client)[RUNNING]["applied"]["chained_remediation"] is True
    _journal(run.run_dir, SKIP)
    assert _live(client)[RUNNING]["applied"]["chained_remediation"] is False


@needs_node
def test_the_card_words_of_skipped_partly_done_and_done_differ():
    out = _page(_ROW + """
row.state = 'finished'; row.result = 'ok'; row.ended = '2026-12-23T10:05:00+09:00'; write(L(0));
const say = async (chained, status) => { row.applied = { ...row.applied, chained_remediation: chained, remediation_status: status };
  await next();
  return els.lives.kids[0].kids[2].kids.map((d) => d.textContent).find((t) => t.startsWith('취약점 조치')); };
page.show('usage'); await settle();
out.skipped = await say(false, 'skipped'); out.done = await say(true, 'SUCCEEDED'); out.partly = await say(true, 'INCOMPLETE');
out.stopped = await say(true, 'STOPPED');
""")
    assert out == {"skipped": "취약점 조치하지 않음", "done": "취약점 조치이관 후 이어서 진행 (조치 완료)",
                   "partly": "취약점 조치이관 후 이어서 진행 (일부 조치)", "stopped": "취약점 조치이관 후 이어서 진행 (조치 멈춤)"}


# ------------------------------------------------------------------------------------- 2. the upload time
def test_the_upload_time_and_the_order_survive_a_restart_of_the_web_process(tmp_path, repo, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SBMIG_JOB_POLL_S", "0.05")
    monkeypatch.setenv("SBMIG_JOB_TEMPLATE", str(TEMPLATE))
    now = int(time.time())
    ages = {"shop-20261223-100000-aaaaaa": 7200, "bill-20261223-110000-bbbbbb": 3600}
    for n, (rid, age) in enumerate(ages.items()):
        rd = tmp_path / "out" / rid
        _w(rd / "source.zip", b"PK")
        contract.RequestRecord(run_id=rid, accepted_at=_utc(now - age), upload="a.zip", configs=[], zip_sha256="0",
                               config_digests={}, sbmig_version="x", mode="k8s-job", attempt=1, project="shop").write(rd)
        contract.ControlState(run_id=rid, state="running" if n == 0 else "queued", job="sbmig-x" if n == 0 else None,
                              accepted_at=_utc(now - age), attempt=1).write(rd)
    app = create_app(tmp_path / "out", repo, mode="k8s-job", job_client=FakeJobClient(phases=["Running"]))
    try:
        rows = admin.LiveView(app.state.manager).rows(lambda _rid: False)
    finally:
        app.state.manager.closing.set()
        app.state.manager.shutdown()
    assert [(r["run_id"], _ts(r["started"])) for r in rows] == [(rid, now - age) for rid, age in reversed(ages.items())]


def test_an_unknown_upload_time_is_left_out(web):  # noqa: F811
    _, client, out = web
    _w(out / "old-run" / "web-status.json", json.dumps({"exit_code": 0}))
    assert _live(client)["old-run"]["started"] == ""


# ------------------------------------------------------------------------------------- 3. a resumed remediation
def _resume(app, rid: str, *, state: str = "running", ago: float = 0) -> Run:
    rd = app.state.manager.run_dir(rid)
    control = contract.ControlState(run_id=rid, state=state, attempt=2, action=contract.ACTION_REMEDIATION_RESUME,
                                    updated_at=_utc(time.time() - ago))
    control.write(rd, contract.RESUME_STATE_FILE)
    res = Run(rid, rd, rd / "x.zip", action=contract.ACTION_REMEDIATION_RESUME, control=control)
    res.active.set()
    app.state.manager.resumes[rid] = res
    return res


def _finish(res: Run, status: str) -> None:
    _own(res.run_dir, status)
    res.control.transition("finished", exit_code=0).write(res.run_dir, contract.RESUME_STATE_FILE)
    res.done.set()


@pytest.mark.parametrize("in_memory", [True, False])
@pytest.mark.parametrize("flow", ["full", "remediation"])
def test_a_resumed_remediation_runs_ends_and_stays_with_its_own_result(web, monkeypatch, in_memory, flow):  # noqa: F811
    app, client, out = web
    monkeypatch.setattr(app.state.manager, "effective_mode", "local-job")
    now = int(time.time())
    rd = out / ENDED
    _request(rd, accepted_at=_utc(now - 9000), flow=flow)
    contract.ControlState(run_id=ENDED, state="finished", exit_code=0, updated_at=_utc(now - 8000)).write(rd)
    _journal(rd, NODE)
    _report(rd, "STOPPED", success=flow == "full")
    _own(rd, "STOPPED", now - 8000)
    if in_memory:
        _run(app, ENDED, started=now - 9000, done=True, flow=flow, control=contract.ControlState.read(rd))
    for p in (rd / "remediation" / "state.json", rd / "control" / "state.json", rd):
        _age(p, 8000)
    assert _live(client) == {}

    res = _resume(app, ENDED)
    row = _live(client)[ENDED]
    assert (row["state"], row["step"], row["ended"], _ts(row["started"])) == ("running", "remediation", "", now - 9000)
    _finish(res, "SUCCEEDED")
    row = _live(client)[ENDED]
    assert row["state"] == "finished" and _ts(row["started"]) == now - 9000 and _ts(row["ended"]) >= now
    assert row["applied"]["remediation_status"] == "SUCCEEDED"
    assert row["result"] == ("ok" if flow == "full" else "remediation:SUCCEEDED")

    fresh = admin.LiveView(app.state.manager)           # the window counts from the end of the resume
    monkeypatch.setattr(admin.time, "time", lambda real=time.time: real() + admin.LIVE_RECENT_S - 60)
    assert [r["run_id"] for r in fresh.rows(lambda _rid: False)] == [ENDED]
    monkeypatch.setattr(admin.time, "time", lambda real=time.time: real() + 120)
    assert fresh.rows(lambda _rid: False) == []


def test_a_resume_that_ended_before_the_web_process_started_is_found(web, monkeypatch):  # noqa: F811
    app, client, out = web
    monkeypatch.setattr(app.state.manager, "effective_mode", "local-job")
    rd = out / ENDED
    contract.ControlState(run_id=ENDED, state="finished", exit_code=0, updated_at=_utc(time.time() - 8000)).write(rd)
    _report(rd, "STOPPED")
    _own(rd, "RUNNING")
    contract.ControlState(run_id=ENDED, state="lost", attempt=2).write(rd, contract.RESUME_STATE_FILE)
    _age(rd, 8000)
    row = _live(client)[ENDED]
    assert row["state"] == "finished" and time.time() - _ts(row["ended"]) < 60
    assert row["applied"]["remediation_status"] == "INTERRUPTED"


def test_a_resume_inside_the_web_process_is_followed_too(web):  # noqa: F811
    app, client, _ = web
    run = _run(app, ENDED, started=time.time() - 9000, done=True)
    _age(_w(run.run_dir / "web-status.json", json.dumps({"exit_code": 0})), 8000)
    _report(run.run_dir, "STOPPED")
    _own(run.run_dir, "STOPPED", time.time() - 8000)
    assert _live(client) == {}
    active = app.state.remediations._active
    active.update({ENDED, "rem-standalone"})
    row = _live(client)[ENDED]
    assert (row["state"], row["ended"]) == ("queued", "")
    _own(run.run_dir, "RUNNING")
    assert _live(client)[ENDED]["state"] == "running"
    _own(run.run_dir, "INCOMPLETE")
    active.clear()
    row = _live(client)[ENDED]
    assert row["state"] == "finished" and time.time() - _ts(row["ended"]) < 60
    assert row["applied"]["remediation_status"] == "INCOMPLETE"


BIG = """
const rem = { text: '' }; let held = false;
const full = logOf(rem);
answers['/runs/shop-1/log'] = (u) => { if (!u.includes('key=remediation')) return logOf(file)(u);
  if (held) return { key: 'remediation', offset: 0, next: 0, size: 0, text: '', more: false, reset: false, withheld: true };
  const q = new URL('http://x' + u).searchParams, from = Number(q.get('offset') || 0);
  if (from > rem.text.length) return { ...full('?key=remediation'), reset: true };
  return full(u); };
const put2 = (t) => { rem.text += t; row.logs = held ? [] : [{ key: 'remediation', size: rem.text.length, mtime: '' }]; };
const asked = () => calls.filter((u) => u.includes('key=remediation')).length;
const lines = () => els['biglog-box'].kids.map((k) => k.textContent.split(' ').at(-1));
const end = (at) => { row.state = 'finished'; row.result = 'ok'; row.ended = `2026-12-23T10:${at}:00+09:00`; };
put2(L(0) + L(1)); end('05'); page.show('usage'); await settle(); page.openBig('shop-1', 'remediation'); await settle();
await next(); const n = asked(); await next(); await next(); out.quiet = asked() - n;
"""


@needs_node
def test_the_large_view_follows_a_log_that_grows_again():
    out = _page(_ROW + BIG + """
row.state = 'running'; put2(L(2)); await next(); out.running = lines();
end('40'); put2(L(3)); await next(); out.ended = lines();
put2(L(4)); await next(); out.hiddenTab = lines();
rem.text = L(9); put2(''); await next(); out.restarted = lines();
const k = asked(); await next(); await next(); out.quietAgain = asked() - k;
""")
    assert out == {"quiet": 0, "running": ["m0", "m1", "m2"], "ended": ["m0", "m1", "m2", "m3"],
                   "hiddenTab": ["m0", "m1", "m2", "m3", "m4"], "restarted": ["m9"], "quietAgain": 0}


@needs_node
def test_a_log_withheld_during_the_resume_is_read_anew_when_it_opens():
    out = _page(_ROW + BIG + """
held = true; row.state = 'running'; put2(L(2)); await next(); await next(); out.held = lines();
end('40'); await next(); await next(); out.stillHeld = lines();
held = false; put2(L(3)); await next(); out.open = lines();
""")
    assert out == {"quiet": 0, "held": ["m0", "m1"], "stillHeld": ["m0", "m1"], "open": ["m0", "m1", "m2", "m3"]}


@needs_node
def test_a_card_reads_its_log_again_when_a_resume_ended_behind_a_hidden_tab():
    out = _page(_ROW + """
write(L(0)); row.state = 'finished'; row.result = 'ok'; row.ended = '2026-12-23T10:05:00+09:00';
page.show('usage'); await settle(); await next();
write(L(7)); live.runs = [{ ...row, ended: '2026-12-23T10:40:00+09:00' }]; await next(); out.text = els.lives.kids[0].kids[3].textContent;
""")
    assert out["text"].endswith("m7")


# ------------------------------------------------------------------------------------- 4. more runs than the cap
def test_the_cap_keeps_running_then_the_next_in_line_then_the_last_ended(web, monkeypatch):  # noqa: F811
    app, client, _ = web
    monkeypatch.setattr(admin, "LIVE_MAX_RUNS", 4)
    now, turns = time.time(), app.state.manager._turns
    first = _run(app, "first-20261223-100000-aaaa", started=now - 1000, active=True)
    line = [f"w{i}-20261223-100000-aaaa" for i in range(3)]
    for i, rid in enumerate(line):
        _run(app, rid, started=now - 900 + i)
        turns.join(rid)
    for rid, ended in (("late-20261223-100000-aaaa", 10), ("early-20261223-100000-aaaa", 600)):
        run = _run(app, rid, started=now - 5, done=True)
        _age(_w(run.run_dir / "web-status.json", json.dumps({"exit_code": 0})), ended)
    d = client.get("/admin/api/live").json()
    assert {r["run_id"] for r in d["runs"]} == {first.run_id, *line} and d["hidden"] == 2
    monkeypatch.setattr(admin, "LIVE_MAX_RUNS", 3)
    d = client.get("/admin/api/live").json()
    assert [r["run_id"] for r in d["runs"]] == [line[1], line[0], first.run_id] and d["hidden"] == 3
    monkeypatch.setattr(admin, "LIVE_MAX_RUNS", 5)
    assert "late-20261223-100000-aaaa" in _live(client)
    monkeypatch.setattr(admin, "LIVE_MAX_RUNS", 50)
    assert client.get("/admin/api/live").json()["hidden"] == 0


@needs_node
def test_the_page_says_how_many_runs_are_not_shown():
    out = _page(_ROW + """
live.hidden = 0; page.show('usage'); await settle(); out.none = els.livemore.hidden;
live.hidden = 12; await next(); out.text = els.livemore.hidden ? '' : els.livemore.textContent;
delete live.hidden; await next(); out.gone = els.livemore.hidden;
""")
    assert out == {"none": True, "text": "실행이 많아 1건만 보입니다. 보이지 않는 실행이 12건 더 있습니다.", "gone": True}
    assert "innerHTML" not in LIVE
