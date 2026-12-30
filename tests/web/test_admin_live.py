"""v2.1z-fa: the admin page's live view. `GET /admin/api/live` (cards) and `GET /admin/api/runs/{id}/log` (a log read by
byte offset) on hand-written run folders and in-memory runs that no thread drives; then the page's own script in node."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import sbmig.web
from sbmig.web import admin, contract
from sbmig.web.app import create_app
from sbmig.web.runs import Run

from .registrants_fake import FakeRegistrants
from .test_admin import ADMIN_COOKIE, _env, _login, repo  # noqa: F401 - fixtures

RUNNING, WAITING = "shop-20261223-100000-aaaa", "shop-20261223-100100-bbbb"
ENDED, OLD = "bill-20261223-090000-cccc", "bill-20261201-090000-dddd"
CAP = admin.LOG_PART_LIMIT


def _w(p: Path, text: str | bytes) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode() if isinstance(text, str) else text)
    return p


def _journal(rd: Path, *events: dict) -> None:
    with open(rd / "journal.jsonl", "a", encoding="utf-8") as fh:
        fh.writelines(json.dumps(e) + "\n" for e in events)


def _request(rd: Path, **over) -> None:
    _w(rd / "control" / "request.json", json.dumps({
        "run_id": rd.name, "accepted_at": datetime.now(timezone.utc).isoformat(), "upload": "x.zip", "configs": ["a.yml"],
        "zip_sha256": "0", "config_digests": {}, "sbmig_version": "x", "mode": "k8s-job", **over}))


def _age(path: Path, seconds: float) -> None:
    t = time.time() - seconds
    os.utime(path, (t, t))


@pytest.fixture
def web(tmp_path, repo):  # noqa: F811
    app = create_app(tmp_path / "out", repo)
    app.state.admin_auth.fail_delay_s = 0
    (tmp_path / "out").mkdir(exist_ok=True)
    client = TestClient(app)
    assert _login(client).status_code == 200
    return app, client, tmp_path / "out"


def _run(app, rid: str, *, started: float | None = None, active=False, done=False, **kw) -> Run:
    mgr = app.state.manager
    rd = Path(mgr.out_dir) / rid
    rd.mkdir(parents=True, exist_ok=True)
    run = Run(rid, rd, rd / "x.zip", started=started or time.time(), **kw)
    if active or done:
        run.active.set()
    if done:
        run.done.set()
    mgr.runs[rid] = run
    return run


def _live(client) -> dict[str, dict]:
    r = client.get("/admin/api/live")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    return {row["run_id"]: row for row in r.json()["runs"]}


def _log(client, rid=RUNNING, **params) -> dict:
    r = client.get(f"/admin/api/runs/{rid}/log", params=params)
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------------------------------------------- /live
def test_both_routes_need_the_admin_session(web):
    app, _, _ = web
    _run(app, RUNNING, active=True)
    stranger = TestClient(app)
    for path in ("/admin/api/live", f"/admin/api/runs/{RUNNING}/log"):
        r = stranger.get(path)
        assert r.status_code == 401 and r.json() == {"error": "login_required"}


def test_waiting_running_and_recently_ended_runs_are_listed_newest_first_and_an_old_one_is_not(web):
    app, client, out = web
    now = time.time()
    run = _run(app, RUNNING, started=now - 60, active=True, project="shop", configs=["a.yml"], framework_mode="upgrade",
               llm_provider="fake", stop_after="plan")
    _w(run.run_dir / "sbmig.log", "one\n")
    _journal(run.run_dir, {"event": "framework_mode", "framework_mode": "upgrade", "chosen": True},
             {"event": "graph_node", "node": "phase", "phase": "transform"})
    _run(app, WAITING, started=now, project="shop")
    app.state.manager._turns.join("another-run")
    app.state.manager._turns.join(WAITING)
    # not in memory: ended before this server started
    for rid, age in ((ENDED, 600), (OLD, 3600)):
        rd = out / rid
        _request(rd, project="bill", flow="remediation",
                 accepted_at=datetime.fromtimestamp(now - 3 * 3600, timezone.utc).isoformat())
        _age(_w(rd / "job-status.json", json.dumps({"run_id": rid, "exit_code": 0})), age)
        _age(rd, age)
    data = client.get("/admin/api/live").json()
    assert datetime.fromisoformat(data["now"]).tzinfo is not None
    assert [r["run_id"] for r in data["runs"]] == [WAITING, RUNNING, ENDED]
    rows = {r["run_id"]: r for r in data["runs"]}

    r = rows[RUNNING]
    assert (r["project"], r["flow"], r["state"], r["step"], r["ended"], r["result"]) == \
        ("shop", "full", "running", "transform", "", "")
    assert r["choices"] == {"flow": "full", "framework_mode": "upgrade", "framework_answer": True, "configs": ["a.yml"],
                            "stop_after": "plan", "llm_provider": "fake"}
    assert r["applied"] == {"framework_mode": "upgrade", "framework_found": None, "chained_remediation": None,
                            "remediation_status": ""}
    assert [(f["key"], f["size"]) for f in r["logs"]] == [("run", 4)]

    w = rows[WAITING]
    assert w["state"] == "queued" and w["queue_position"] == 2 and w["logs"] == [] and w["step"] == ""
    assert w["choices"]["framework_answer"] is None and w["choices"]["configs"] == []
    e = rows[ENDED]
    assert e["state"] == "finished" and e["ended"] and e["result"] and e["flow"] == "remediation"
    assert e["applied"]["chained_remediation"] is None


def test_a_finished_run_in_memory_leaves_the_list_after_the_window(web):
    app, client, _ = web
    run = _run(app, ENDED, started=time.time() - 7200, done=True)
    status = _w(run.run_dir / "web-status.json", json.dumps({"exit_code": 0}))
    assert set(_live(client)) == {ENDED}
    fresh = admin.LiveView(app.state.manager)
    _age(status, admin.LIVE_RECENT_S + 60)
    assert fresh.rows(lambda _rid: True) == []


def test_a_run_that_cannot_be_read_does_not_fail_the_answer(web, monkeypatch):
    app, client, _ = web
    _run(app, RUNNING, active=True, project="shop")
    _run(app, WAITING, project="shop")
    real = app.state.manager.status

    def status(rid):
        if rid == RUNNING:
            raise PermissionError("no entry")
        return real(rid)
    monkeypatch.setattr(app.state.manager, "status", status)
    rows = _live(client)
    assert rows[RUNNING]["state"] == "running" and rows[RUNNING]["project"] == "shop"
    assert rows[WAITING]["state"] == "queued"


def test_no_person_is_in_the_answer(web):
    app, client, _ = web
    _run(app, RUNNING, active=True)
    store = FakeRegistrants()
    app.state.registrants = store
    store.everyone = lambda: {RUNNING: "person-a"}
    r = client.get("/admin/api/live")
    assert r.status_code == 200 and "person-a" not in r.text and "registrant" not in r.text


def test_build_comes_from_build_info_and_falls_back_to_empty_keys(web, monkeypatch):
    _, client, _ = web
    monkeypatch.setattr(contract, "build_info", lambda: {"image_version": "v9", "code": "c", "started": "s"}, raising=False)
    assert client.get("/admin/api/live").json()["build"] == {"image_version": "v9", "code": "c", "started": "s"}

    def broken():
        raise RuntimeError("no build")
    monkeypatch.setattr(contract, "build_info", broken)
    empty = {"image_version": "", "code": "", "started": ""}
    assert client.get("/admin/api/live").json()["build"] == empty
    monkeypatch.delattr(contract, "build_info")
    assert client.get("/admin/api/live").json()["build"] == empty


@pytest.mark.parametrize("events, found, mode", [
    ([], None, "convert"),
    ([{"event": "framework_check", "found": False, "unchecked": []}], False, "convert"),
    ([{"event": "framework_check", "found": False, "unchecked": ["parent: x", "transitive: y"]}], None, "convert"),
    ([{"event": "framework_converted"}, {"event": "framework_check", "found": False, "unchecked": []}], True, "convert"),
    ([{"event": "framework_convert_skipped"}, {"event": "framework_project"}], True, "reduced"),
    ([{"event": "framework_project"}, {"event": "framework_way", "way": "reduced"}], True, "reduced"),
])
def test_what_the_run_applies_can_differ_from_the_choice(web, events, found, mode):
    app, client, _ = web
    run = _run(app, RUNNING, active=True, framework_mode="convert")
    _journal(run.run_dir, {"event": "framework_mode", "framework_mode": "convert"}, *events)
    row = _live(client)[RUNNING]
    assert row["choices"]["framework_mode"] == "convert"
    assert (row["applied"]["framework_found"], row["applied"]["framework_mode"]) == (found, mode)


def test_the_journal_is_read_on_from_the_last_position_and_an_unfinished_line_waits(web):
    app, client, _ = web
    run = _run(app, RUNNING, active=True)
    _journal(run.run_dir, {"event": "graph_node", "node": "intake"})
    assert _live(client)[RUNNING]["step"] == "intake"
    line = json.dumps({"event": "graph_node", "node": "remediation"})
    with open(run.run_dir / "journal.jsonl", "a") as fh:
        fh.write(line[:20])
    assert _live(client)[RUNNING]["step"] == "intake"
    with open(run.run_dir / "journal.jsonl", "a") as fh:
        fh.write(line[20:] + "\n")
    row = _live(client)[RUNNING]
    assert row["step"] == "remediation" and row["applied"]["chained_remediation"] is True


def test_a_resumed_remediation_of_an_ended_run_is_shown_as_running(web):
    app, client, _ = web
    run = _run(app, ENDED, done=True, started=time.time() - 9000)
    _age(_w(run.run_dir / "web-status.json", json.dumps({"exit_code": 0})), 8000)
    assert ENDED not in _live(client)
    resume = Run(ENDED, run.run_dir, run.zip_path, action="remediation-resume")
    resume.active.set()
    app.state.manager.resumes[ENDED] = resume
    row = _live(client)[ENDED]
    assert (row["state"], row["step"], row["ended"]) == ("running", "remediation", "")


@pytest.mark.parametrize("status, word", [
    ({"state": "running"}, ""),
    ({"exit_code": 3, "user_stop": True}, "stopped"),
    ({"exit_code": 3, "abort_reason": "no root pom"}, "refused"),
    ({"exit_code": 3, "abort_reason": "ValueError: x"}, "error"),
    ({"exit_code": 3, "success": False}, "cut"),
    ({"exit_code": 0, "success": True}, "ok"),
    ({"exit_code": 2, "success": False}, "incomplete"),
    ({"exit_code": 2, "success": False, "conversion_complete": True}, "converted"),
    ({"exit_code": 2, "success": False, "build_passed": True, "build_veto": {"flag": "hollow-reactor"}}, "hollow-reactor"),
    ({"exit_code": 2, "success": False, "flow": "remediation", "remediation": {"status": "FAILED"}}, "remediation:FAILED"),
    ({"exit_code": 137}, "exit 137"),
    ({"exit_code": None}, "done"),
])
def test_how_a_run_ended(status, word):
    assert admin.live_result({"state": "finished", **status}) == word


# ---------------------------------------------------------------------------------------------------- /log
def test_the_first_call_starts_at_a_line_start_and_following_returns_exactly_what_was_appended(web):
    app, client, _ = web
    run = _run(app, RUNNING, active=True)
    assert _log(client) == {"key": "run", "offset": 0, "next": 0, "size": 0, "text": "", "more": False, "reset": False}
    path = _w(run.run_dir / "sbmig.log", "".join(f"line {i}\n" for i in range(100)))
    first = _log(client, tail=30)
    assert first["text"] == "line 97\nline 98\nline 99\n" and first["next"] == first["size"] == path.stat().st_size
    assert _log(client, tail=24)["text"] == first["text"]          # the tail begins exactly at a line start
    assert _log(client, offset=first["next"])["text"] == ""
    with open(path, "ab") as fh:
        fh.write("새 줄 하나\nhalf".encode())
    d = _log(client, offset=first["next"])
    assert d["text"] == "새 줄 하나\n" and d["offset"] == first["next"] and d["more"] is False
    with open(path, "ab") as fh:
        fh.write(b" done\n")
    assert _log(client, offset=d["next"])["text"] == "half done\n"


def test_an_unfinished_last_line_is_sent_once_the_file_is_quiet(web):
    app, client, _ = web
    run = _run(app, RUNNING, active=True)
    path = _w(run.run_dir / "sbmig.log", "a\nkilled here")
    assert _log(client)["text"] == "a\n"
    _age(path, 60)
    assert _log(client)["text"] == "a\nkilled here"


def test_a_line_over_the_cap_is_sent_in_pieces_and_no_character_is_split(web):
    app, client, _ = web
    run = _run(app, RUNNING, active=True)
    text = "x" + "가" * CAP + "\nend\n"
    _w(run.run_dir / "sbmig.log", text)
    got, pos, calls = "", 0, 0
    while True:
        d = _log(client, offset=pos)
        assert d["next"] - d["offset"] <= CAP and "\ufffd" not in d["text"]
        got, pos, calls = got + d["text"], d["next"], calls + 1
        if not d["more"]:
            break
    assert got == text and calls >= 3
    assert "\ufffd" not in _log(client, tail=CAP)["text"]
    _w(run.run_dir / "sbmig.log", "가" * CAP)                       # one long line only: the tail starts at a character
    assert "\ufffd" not in _log(client, tail=1000)["text"]


def test_a_call_is_cut_at_the_last_line_end_inside_the_cap(web):
    app, client, _ = web
    run = _run(app, RUNNING, active=True)
    text = "".join(f"line {i}\n" for i in range(20000))
    _w(run.run_dir / "sbmig.log", text)
    d = _log(client, offset=0)
    assert d["more"] is True and d["text"].endswith("\n") and CAP - 20 < d["next"] <= CAP
    assert len(_log(client, tail=10 ** 9)["text"]) <= CAP


def test_a_shorter_file_starts_again_from_the_tail(web):
    app, client, _ = web
    run = _run(app, RUNNING, active=True)
    _w(run.run_dir / "sbmig.log", "new\n")
    d = _log(client, offset=5000)
    assert d["reset"] is True and d["offset"] == 0 and d["text"] == "new\n" and d["next"] == 4


def test_unknown_key_unknown_run_and_path_like_values(web, tmp_path):
    app, client, out = web
    _run(app, RUNNING, active=True)
    _w(out / "_uploads" / "sbmig.log", "secret\n")
    _w(tmp_path / "sbmig.log", "outside\n")
    for key in ("journal", "../sbmig.log", "sbmig.log", ""):
        assert client.get(f"/admin/api/runs/{RUNNING}/log", params={"key": key}).status_code == 400
    for rid in ("nobody-20261223-100000-aaaa", "_uploads", "..", "%2E%2E", "..%2Fout", RUNNING + "%0A"):
        r = client.get(f"/admin/api/runs/{rid}/log")
        assert r.status_code == 404 and "outside" not in r.text and "secret" not in r.text
    (out / "link-20261223-100000-aaaa").symlink_to(tmp_path)
    assert client.get("/admin/api/runs/link-20261223-100000-aaaa/log").status_code == 404
    (out / RUNNING / "sbmig.log").symlink_to(tmp_path / "sbmig.log")
    assert _log(client)["text"] == ""


def test_the_remediation_log_is_withheld_like_in_the_log_zip_and_redacted(web, monkeypatch):
    app, client, _ = web
    monkeypatch.setenv("SBMIG_IVAS_PASSWORD", "hunter2-hunter2")
    run = _run(app, RUNNING, active=True)
    _w(run.run_dir / "remediation" / "remediation.log", "pw hunter2-hunter2 at https://u:p@host/x\n" + "z" * 5000 + "\n")
    text = _log(client, key="remediation")["text"]
    assert text.startswith("pw *** at https://***@host/x\n") and "zzz" not in text
    assert [f["key"] for f in _live(client)[RUNNING]["logs"]] == ["remediation"]
    monkeypatch.setattr(app.state.remediations, "_withheld", lambda rid: True)
    d = _log(client, key="remediation")
    assert d["withheld"] is True and d["text"] == "" and d["size"] == 0
    assert _live(client)[RUNNING]["logs"] == []


def test_the_two_routes_write_nothing(web, tmp_path):
    app, client, _ = web
    run = _run(app, RUNNING, active=True)
    _w(run.run_dir / "sbmig.log", "a\n")
    before = sorted(str(p) for p in tmp_path.rglob("*"))
    _live(client)
    _log(client)
    assert sorted(str(p) for p in tmp_path.rglob("*")) == before


# ---------------------------------------------------------------------------------------------------- the page
STATIC = Path(sbmig.web.__file__).parent / "static"
PAGE = (STATIC / "admin.html").read_text(encoding="utf-8")
MAIN = (Path(__file__).resolve().parents[2] / "sbmig" / "web" / "static" / "agent.html").read_text(encoding="utf-8")
LIVE = PAGE.split("---- 실시간\n", 1)[1].split("---- 시작\n", 1)[0]


def test_the_live_part_puts_text_only_and_sits_above_the_usage():
    assert "innerHTML" not in LIVE and "insertAdjacentHTML" not in LIVE
    assert PAGE.index('id="livebox"') < PAGE.index('id="usagebar"')
    assert "지금 실행 중인 작업이 없습니다." in PAGE and "document.hidden" in LIVE and "expired()" in LIVE


def test_the_words_are_the_main_pages_words():
    # what the main page has no word for: its flow is 취약점 조치만 and the pod step 실행 환경 준비.
    # STOP_AFTER_KO and LLM_KO are not compared: the main page never sends either
    own = {"취약점 해결", "파드"}
    for const in ("STEP_KO", "FLOW_KO", "FW_KO", "END_KO", "REM_SHORT"):
        body = re.search(r"const " + const + r" = \{(.*?)\};", LIVE, re.DOTALL).group(1)
        words = [w for w in re.findall(r"'([^']*[가-힣][^']*)'", body)]
        assert words, const
        for w in words:
            assert w in own or w in MAIN, (const, w)


_DOM = r"""
class El {
  constructor(tag) { this.tag = tag; this.kids = []; this._t = ''; this.hidden = false; this.className = ''; this.parent = null;
    this.dataset = {}; this.style = { setProperty() {} }; this.scrollTop = 0; this.on = {};
    const self = this;
    this.classList = { set: new Set(), add(c) { this.set.add(c); }, remove(c) { this.set.delete(c); }, contains(c) { return this.set.has(c); },
      toggle(c, on) { if (on === undefined) on = !this.set.has(c); on ? this.set.add(c) : this.set.delete(c); } }; }
  get textContent() { return this.kids.length ? this.kids.map((k) => k.textContent).join('') : this._t; }
  set textContent(v) { this.kids = []; this._t = String(v); }
  set innerHTML(v) { this.kids = []; this._t = ''; }
  get children() { return this.kids; }
  get childElementCount() { return this.kids.length; }
  get firstElementChild() { return this.kids[0] || null; }
  _put(k, i) { for (const x of k.tag === '#frag' ? k.kids.splice(0) : [k]) { if (x.parent) x.remove(); x.parent = this; this.kids.splice(i++, 0, x); } }
  append(...ks) { for (const k of ks) this._put(k, this.kids.length); }
  appendChild(k) { this._put(k, this.kids.length); }
  insertBefore(k, ref) { this._put(k, ref ? this.kids.indexOf(ref) : this.kids.length); }
  replaceChildren(...ks) { for (const k of this.kids) k.parent = null; this.kids = []; this._t = ''; this.append(...ks); }
  remove() { if (this.parent) { this.parent.kids.splice(this.parent.kids.indexOf(this), 1); this.parent = null; } }
  addEventListener(t, f) { this.on[t] = f; }
  setAttribute() {} getAttribute() { return null; } removeAttribute() {} focus() {} scrollIntoView() {} closest() { return null; } querySelector() { return null; }
}
const els = {}, calls = [], timers = new Map(); let tid = 0, answers = {}, docOn = {};
globalThis.document = { hidden: false, getElementById: (id) => (els[id] = els[id] || new El('div')), createElement: (t) => new El(t),
  createDocumentFragment: () => new El('#frag'), addEventListener(t, f) { (docOn[t] = docOn[t] || []).push(f); } };
globalThis.window = { addEventListener() {}, location: { assign() {} } };
globalThis.setTimeout = (f, ms) => { timers.set(++tid, { f, ms }); return tid; };
globalThis.clearTimeout = (t) => timers.delete(t);
globalThis.fetch = async (url) => { calls.push(url); const a = answers[url.split('?')[0].replace('/admin/api', '')];
  const v = typeof a === 'function' ? a(url) : a;
  if (v === undefined) throw new Error('down');
  return { ok: !v.status, status: v.status || 200, json: async () => v }; };
const settle = async () => { for (let i = 0; i < 60; i++) await Promise.resolve(); await new Promise((r) => setImmediate(r)); };
const next = async () => { const t = [...timers].find(([, x]) => x.ms === 3000); timers.delete(t[0]); t[1].f(); await settle(); };
const logOf = (files) => (url) => { const all = files.text, q = new URL('http://x' + url).searchParams;
  const from = q.has('offset') ? Number(q.get('offset')) : 0;
  return { key: 'run', offset: from, next: all.length, size: all.length, text: all.slice(from), more: false, reset: false }; };
"""


def _page(body: str) -> dict:
    script = PAGE.split("<script>", 1)[1].split("</script>", 1)[0]
    code = _DOM + "answers['/session'] = { authenticated: false };\n" + re.sub(
        r"\n\}\)\(\);\s*$", "\n  globalThis.page = { show, openBig, get big() { return big; } };\n})();\n", script) + \
        "\n(async () => { await settle(); const out = {};\n" + body + "\nconsole.log(JSON.stringify(out)); })();"
    done = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


_ROW = """
const file = { text: '' };
const row = { run_id: 'shop-1', project: '<b>shop</b>', flow: 'full', state: 'running', step: 'verify', queue_position: null,
  started: '2026-12-23T10:00:00+09:00', ended: '', result: '', logs: [],
  choices: { flow: 'full', framework_mode: 'upgrade', framework_answer: true, configs: ['a.yml'], stop_after: '', llm_provider: 'fake' },
  applied: { framework_mode: 'reduced', framework_found: true, chained_remediation: null, remediation_status: '' } };
const live = { now: '2026-12-23T10:03:05+09:00', build: { image_version: 'v1', code: '', started: '2026-12-23T09:00:00+09:00' }, runs: [row] };
const write = (t) => { file.text += t; row.logs = [{ key: 'run', size: file.text.length, mtime: '' }]; };
answers['/live'] = live; answers['/runs/shop-1/log'] = logOf(file);
const L = (i, lv) => `2026-12-23 10:00:00,000 ${lv || 'INFO'}    [intake] sbmig.x: m${i}\\n`;
"""
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


@needs_node
def test_a_card_shows_the_choices_and_the_last_twelve_lines_and_stops_asking_after_the_end():
    out = _page(_ROW + """
for (let i = 0; i < 20; i++) write(L(i));
page.show('usage'); await settle();
const card = els.lives.kids[0]; out.card = card.textContent; out.lines = card.kids[3].kids.map((k) => k.textContent);
out.stamp = els.livestamp.textContent; out.build = els.buildline.textContent;
write('part'); await next(); write('ial\\n'); await next();
out.last = card.kids[3].kids.at(-1).textContent; out.same = els.lives.kids[0] === card;
row.state = 'finished'; row.result = 'incomplete'; row.ended = '2026-12-23T10:05:00+09:00'; write(L('end'));
await next(); out.ended = card.textContent;
const n = calls.filter((u) => u.includes('/log')).length; write(L('late')); await next(); await next();
out.after = calls.filter((u) => u.includes('/log')).length - n;
live.runs = []; await next(); out.none = els.lives.kids.length === 0 && els.liveempty.hidden === false;
""")
    for text in ("<b>shop</b>", "실행 중", "단계: 빌드 검증", "올린 지 3분 5초", "사내 프레임워크 프로젝트예",
                 "처리 방법프레임워크 업그레이드", "적용한 처리 방법JDK 21, Jakarta만 적용", "설정 파일a.yml", "fake — LLM 없이"):
        assert text in out["card"], text
    assert len(out["lines"]) == 12 and out["lines"][-1] == "10:00:00 INFO    [intake] m19"
    assert out["stamp"] == "10:03:05 기준" and out["build"] == "버전 v1 · 서버 시작 2026-12-23 09:00"
    assert out["last"] == "partial" and out["same"] is True
    assert "미완료" in out["ended"] and "10:05에 끝남" in out["ended"] and "mend" in out["ended"]
    assert out["after"] == 0 and out["none"] is True


@needs_node
def test_the_large_view_follows_keeps_its_line_limit_and_marks_detail_lines():
    out = _page(_ROW + """
write(L(0) + L(1, 'DEBUG') + '  belongs to it\\n' + L(2));
page.show('usage'); await settle();
page.openBig('shop-1'); await settle();
const box = els['biglog-box'];
out.classes = box.kids.map((k) => k.className); out.hidden = box.classList.contains('nodebug') || box.className.includes('nodebug');
write(L(3)); await next(); out.count = box.kids.length;
box.scrollHeight = 1000; box.clientHeight = 100; box.scrollTop = 200; box.on.scroll();
out.follow = page.big.follow; out.button = els['biglog-follow'].textContent;
write(Array.from({ length: 3100 }, (_, i) => L(i)).join('')); await next();
out.max = box.kids.length; out.note = els['biglog-note'].textContent; out.noteShown = !els['biglog-note'].hidden; out.top = box.scrollTop;
els['biglog-follow'].on.click(); out.again = page.big.follow && box.scrollTop === 1000;
els['biglog-close'].on.click(); out.closed = els.biglog.hidden && page.big === null;
""")
    assert out["classes"] == ["INFO", "DEBUG", "DEBUG", "INFO"] and out["hidden"] is True
    assert out["count"] == 5 and out["follow"] is False and out["button"] == "따라가기 켜기" and out["top"] == 200
    assert out["max"] == 3000 and out["noteShown"] and "3,000줄" in out["note"]
    assert out["again"] is True and out["closed"] is True


@needs_node
def test_a_failed_call_is_said_and_retried_a_hidden_tab_asks_nothing_and_a_401_goes_to_the_login():
    out = _page(_ROW + """
page.show('usage'); await settle();
delete answers['/live']; await next(); out.note = els.livenote.textContent;
answers['/live'] = live; await next(); out.cleared = els.livenote.textContent;
document.hidden = true; docOn.visibilitychange.forEach((f) => f());
out.timers = [...timers.values()].filter((t) => t.ms === 3000).length;
const n = calls.length; document.hidden = false; docOn.visibilitychange.forEach((f) => f()); await settle(); out.resumed = calls.length > n;
answers['/live'] = { status: 401 }; await next();
out.login = els['view-login'].hidden === false && els.livebox.hidden === true && els.lives.kids.length === 0;
out.stopped = [...timers.values()].filter((t) => t.ms === 3000).length;
""")
    assert "계속 다시 시도합니다" in out["note"] and out["cleared"] == ""
    assert out["timers"] == 0 and out["resumed"] is True and out["login"] is True and out["stopped"] == 0
