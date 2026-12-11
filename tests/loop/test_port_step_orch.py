"""The port step inside a run (docs/INTERFACES.md "v2.1z-dp" parts 1 and 5): the as-is view kept and removed, the
gate, the record in report.json / convert/carry.json, the flags and hand-over lines, the one verdict change, and a
run with the step skipped that ends exactly as the same run with the switch off. The converter is the fake of
test_intake_convert; the port's own modules are faked through `port_step.load_deps`."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.cli import run_exit_code
from sbmig.core.models import ConversionInfo, Phase
from sbmig.fwconvert import carry
from sbmig.fwconvert.carry import ContextCarry, LeftRow, OwnCarry
from sbmig.loop import convert as cv
from sbmig.loop import port_step
from sbmig.loop.orchestrator import FLAG_PORT_UNCONFIRMED, PORT_NO_TRACE, Orchestrator
from sbmig.loop.port_step import PortOutcome

from .fakes import journal_events, ok_build
from .test_intake_convert import _generated_profile, _orch, _ws, cfg, converted_result, pipeline  # noqa: F401
from .test_port_step import F0, FakeAsk, FakePort, ans

F0_SRC = "src/com/acme/F0.java"


def _left_result():
    res = converted_result()
    row = LeftRow(carry.KIND_CLASS, F0, "uses-framework", file=F0_SRC, ref="com.example.fw.Base")
    res.own = OwnCarry(module="myShop-boot", left={F0: row}, rows=[row])
    res.context = ContextCarry()
    return res


def _project_ws(base: Path):
    ws = _ws(base)
    p = ws.root / F0_SRC
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("package com.acme;\nclass F0 extends com.example.fw.Base {}\n", encoding="utf-8")
    return ws


def _events(ws, name):
    return [e for e in journal_events(ws) if e.get("event") == name]


# ---------------------------------------------------------------- the as-is view


def test_the_view_is_kept_after_the_conversion_commit_and_gone_at_the_end(cfg, tmp_path, pipeline):
    pipeline(_left_result())
    ws = _project_ws(tmp_path)
    orch = _orch(cfg, ws)
    seen = {}
    real = orch._convert_port

    def spy(report, stop_after):
        seen["view"] = orch._convert_view is not None and (orch._convert_view / F0_SRC).is_file()
        seen["inputs"] = orch._convert_rules is not None and orch._convert_options is not None
        return real(report, stop_after)
    orch._convert_port = spy
    report = orch.run()
    assert seen == {"view": True, "inputs": True}, report.flags
    assert not (ws.run_dir / "convert" / "asis").exists()


def test_a_run_stopped_at_intake_removes_the_view_at_finalize(cfg, tmp_path, pipeline):
    pipeline(_left_result())
    ws = _project_ws(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE)
    assert cv.FLAG_CONVERTED in report.flags and not (ws.run_dir / "convert" / "asis").exists()
    assert not _events(ws, "convert_port") and report.conversion.port_status == ""


@pytest.mark.parametrize("switch", ["port", "carry_own"])
def test_with_a_switch_off_the_view_is_not_kept(cfg, tmp_path, pipeline, switch):
    pipeline(_left_result())
    c = cfg.model_copy(deep=True)
    setattr(c.convert, switch, False)
    ws = _project_ws(tmp_path)
    orch = _orch(c, ws)
    kept = {}
    real = orch._convert_done

    def spy(report, *a, **k):
        kept["view"] = orch._convert_view
        kept["dir"] = (ws.run_dir / "convert" / "asis").exists()
        return real(report, *a, **k)
    orch._convert_done = spy
    orch.run(stop_after=Phase.INTAKE)
    assert kept == {"view": None, "dir": False}


def test_nothing_left_for_using_the_framework_keeps_no_view(cfg, tmp_path, pipeline):
    res = _left_result()
    res.own.rows[0] = LeftRow(carry.KIND_CLASS, F0, "refers-to-left", file=F0_SRC)
    pipeline(res)
    ws = _project_ws(tmp_path)
    orch = _orch(cfg, ws)
    real = orch._convert_done
    kept = {}

    def spy(report, *a, **k):
        kept["dir"] = (ws.run_dir / "convert" / "asis").exists()
        return real(report, *a, **k)
    orch._convert_done = spy
    orch.run(stop_after=Phase.INTAKE)
    assert kept == {"dir": False}


# ---------------------------------------------------------------- the gate


def _gate_self(cfg, tmp_path, **kw):
    view = tmp_path / "view"
    view.mkdir(exist_ok=True)
    run_dir = tmp_path / "run"
    (run_dir / "convert").mkdir(parents=True, exist_ok=True)
    (run_dir / "convert" / cv.CARRY_FILE).write_text("{}", encoding="utf-8")
    budget = SimpleNamespace(llm_off=False, llm_allowed=lambda: True, time_exceeded=lambda: False)
    me = SimpleNamespace(cfg=cfg, _flow="full", _dry_run=False, abort_reason=None, budget=budget, loop=None,
                         ws=SimpleNamespace(run_dir=run_dir, stop_requested=lambda: False),
                         _convert_view=view, _convert_rules=object(), _convert_options=object(),
                         build_succeeded=lambda r: True)
    for k, v in kw.items():
        setattr(me, k, v)
    return me


def _gate_report(**kw):
    conv = ConversionInfo(converted=True, own_left_counts={"class:uses-framework": 2})
    for k, v in kw.items():
        setattr(conv, k, v)
    return SimpleNamespace(flags=[], conversion=conv)


@pytest.mark.parametrize("case, expected", [
    ("off", "off"), ("carry_off", "off"), ("flow", "flow"), ("dry", "dry-run"), ("unconverted", "not-converted"),
    ("none_left", "nothing-left"), ("stop_after", "stopped"), ("aborted", "stopped"), ("stop_file", "stopped"),
    ("build", "build-not-passed"), ("no_view", "no-view"), ("no_carry_file", "no-view"), ("no_rules", "no-view"),
    ("llm_off", "no-llm"), ("llm_unavailable", "no-llm"), ("time", "time-budget"), ("go", ""),
])
def test_the_gate_names_each_reason_in_order(cfg, tmp_path, case, expected):
    c = cfg.model_copy(deep=True)
    me = _gate_self(c, tmp_path)
    report = _gate_report()
    stop_after = None
    if case == "off":
        c.convert.port = False
    elif case == "carry_off":
        c.convert.carry_own = False
    elif case == "flow":
        me._flow = "remediation"
    elif case == "dry":
        me._dry_run = True
    elif case == "unconverted":
        report.conversion = None
    elif case == "none_left":
        report.conversion.own_left_counts = {"class:refers-to-left": 1}
    elif case == "stop_after":
        stop_after = Phase.VERIFY
    elif case == "aborted":
        report.flags = ["aborted"]
    elif case == "stop_file":
        me.ws.stop_requested = lambda: True
    elif case == "build":
        me.build_succeeded = lambda r: False
    elif case == "no_view":
        me._convert_view = tmp_path / "missing"
    elif case == "no_carry_file":
        (me.ws.run_dir / "convert" / cv.CARRY_FILE).unlink()
    elif case == "no_rules":
        me._convert_rules = None
    elif case == "llm_off":
        me.budget.llm_allowed = lambda: False
    elif case == "llm_unavailable":
        me.loop = SimpleNamespace(llm_unavailable=True, llm_config_error=False)
    elif case == "time":
        me.budget.time_exceeded = lambda: True
    assert Orchestrator._port_not_for(me, report, stop_after) == expected
    assert (expected in PORT_NO_TRACE) == (expected in ("off", "flow", "dry-run", "not-converted", "nothing-left"))


# ---------------------------------------------------------------- records


def _orch_with_report(cfg, tmp_path, pipeline):
    pipeline(_left_result())
    ws = _project_ws(tmp_path)
    orch = _orch(cfg, ws)
    report = orch.run(stop_after=Phase.INTAKE)
    orch.report = report
    orch._verify_results = [ok_build("clean package")]
    report.flags = [f for f in report.flags if not f.startswith("stopped-after")]
    return orch, report, ws


def test_an_unconfirmed_port_changes_the_verdict_and_leads_the_hand_over(cfg, tmp_path, pipeline):
    orch, report, ws = _orch_with_report(cfg, tmp_path, pipeline)
    assert orch.final_builds_passed()
    orch._port_record(report, PortOutcome(status="unconfirmed", reason="rollback-failed", head0="a" * 40,
                                          left=[{"name": F0, "why": "rolled-back", "note": ""}]))
    assert FLAG_PORT_UNCONFIRMED == cv.FLAG_PORT_UNCONFIRMED and FLAG_PORT_UNCONFIRMED in report.flags
    assert report.manual_followups[0] == cv.port_unconfirmed_line("a" * 40)
    assert "aaaaaaaaaaaa" in report.manual_followups[0]
    assert not orch.final_builds_passed() and not orch.build_succeeded(report)
    assert report.conversion.port_status == "unconfirmed" and report.conversion.port_left_total == 1
    [ev] = _events(ws, "convert_port")
    assert ev["status"] == "unconfirmed" and ev["reason"] == "rollback-failed"
    record = json.loads((ws.run_dir / "convert" / cv.CARRY_FILE).read_text(encoding="utf-8"))
    assert record["port"]["status"] == "unconfirmed" and record["rows"]           # the carry record stays


def test_a_rolled_back_port_adds_only_the_port_key_and_changes_no_verdict(cfg, tmp_path, pipeline):
    orch, report, ws = _orch_with_report(cfg, tmp_path, pipeline)
    before = json.loads((ws.run_dir / "convert" / cv.CARRY_FILE).read_text(encoding="utf-8"))
    flags, lines = list(report.flags), list(report.manual_followups)
    orch._port_record(report, PortOutcome(status="rolled-back", reason="build-failed",
                                          left=[{"name": F0, "why": "rolled-back", "note": ""}]))
    after = json.loads((ws.run_dir / "convert" / cv.CARRY_FILE).read_text(encoding="utf-8"))
    assert {k: v for k, v in after.items() if k != "port"} == before and after["port"]["reason"] == "build-failed"
    assert report.flags == flags and report.manual_followups == lines and orch.build_succeeded(report)


def test_an_applied_port_rewrites_the_carry_record_and_the_lines(cfg, tmp_path, pipeline):
    orch, report, ws = _orch_with_report(cfg, tmp_path, pipeline)
    old_left = carry.left_line(1, {"class:uses-framework": 1})
    assert carry.FLAG_LEFT in report.flags and old_left in report.manual_followups
    final = _left_result()
    final.own = OwnCarry(module="myShop-boot", carried={F0: "myShop-boot/src/main/java/com/acme/F0.java"})
    passing = ok_build("clean package")
    out = PortOutcome(status="applied", counts={"ported": 1, "unlocked": 0, "builds": 1, "llm_calls": 1},
                      ported=[{"name": F0, "file": "myShop-boot/src/main/java/com/acme/F0.java", "how": "ported",
                               "helpers": [], "assumptions": ["a\nb"] * 10, "registration": "", "beans": ["f0"]}],
                      commit="b" * 40, results=[passing], final_result=final, module="myShop-boot")
    orch._port_record(report, out)
    conv = report.conversion
    assert conv.port_status == "applied" and conv.port_commit == "b" * 40 and conv.carried["classes"] == 1
    assert conv.own_left_total == 0 and conv.ported[0]["assumptions"] == ["a b"] * 8
    assert cv.FLAG_PORTED in report.flags and carry.FLAG_LEFT not in report.flags
    assert old_left not in report.manual_followups
    assert carry.carried_line(conv.carried, "myShop-boot") in report.manual_followups
    assert cv.port_applied_line(out, "myShop-boot") in report.manual_followups
    assert orch._verify_results == [passing] and report.final_build is passing
    record = json.loads((ws.run_dir / "convert" / cv.CARRY_FILE).read_text(encoding="utf-8"))
    assert record["classes"] == {F0: "myShop-boot/src/main/java/com/acme/F0.java"} and record["rows"] == []
    assert record["port"]["ported"][0]["name"] == F0
    summary = json.loads((ws.run_dir / "convert" / "summary.json").read_text(encoding="utf-8"))
    assert summary["port_status"] == "applied"


def test_the_applied_line_has_the_agreed_wording():
    out = PortOutcome(status="applied", counts={"ported": 2, "unlocked": 3})
    assert cv.port_applied_line(out, "myShop-boot") == (
        'framework conversion: 2 class(es) that used the framework were rewritten by the LLM and 3 more were brought '
        'into myShop-boot; the application was not started: check each class listed under "Classes rewritten from '
        'the framework"')
    assert cv.port_unconfirmed_line("0123456789abcdef") == (
        "framework conversion: the tree could not be put back to commit 0123456789ab after the LLM rewrite of the "
        "framework classes was rolled back; no build confirmed the delivered tree: compare it with that commit")


# ---------------------------------------------------------------- whole runs


def _normal(obj, roots):
    text = json.dumps(obj, sort_keys=True, ensure_ascii=False)
    for r in roots:
        text = text.replace(str(r), "<root>")
    text = re.sub(r"\b[0-9a-f]{40}\b", "<sha>", text)                   # commits carry their time
    text = re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)?", "<time>", text)
    return json.loads(text)


def _run_files(ws) -> list[str]:
    out = []
    for dirpath, dirnames, filenames in os.walk(ws.run_dir):
        rel = Path(dirpath).relative_to(ws.run_dir)
        if rel.parts[:1] == ("project",):
            dirnames[:] = []
            continue
        out += [(rel / f).as_posix() for f in filenames]
    return sorted(out)


def _full_run(cfg, base: Path, pipeline):
    pipeline(_left_result())
    ws = _project_ws(base)
    report = _orch(cfg, ws, analyzer=_generated_profile).run()
    return ws, report


def test_a_skipped_port_ends_exactly_as_the_run_with_the_switch_off(cfg, tmp_path, pipeline):
    off = cfg.model_copy(deep=True)
    off.convert.port = False
    off.loop.max_llm_calls = -1
    on = off.model_copy(deep=True)
    on.convert.port = True
    ws_a, rep_a = _full_run(off, tmp_path / "a", pipeline)
    ws_b, rep_b = _full_run(on, tmp_path / "b", pipeline)
    assert rep_a.success and run_exit_code(rep_a) == run_exit_code(rep_b) == 0
    [ev] = _events(ws_b, "convert_port")
    assert (ev["status"], ev["reason"]) == ("skipped", "no-llm") and not _events(ws_a, "convert_port")
    roots = [ws_a.run_dir, ws_b.run_dir, ws_a.root, ws_b.root]

    def report_dict(ws):
        d = json.loads((ws.run_dir / "report.json").read_text(encoding="utf-8"))
        for k in ("run_id", "started_at", "finished_at", "timings_s"):
            d.pop(k, None)
        conv = d.get("conversion") or {}
        for k in ("port_status", "port_reason", "port", "ported", "ported_total", "port_left", "port_left_total",
                  "port_commit", "port_facts_unread"):
            conv.pop(k, None)
        return _normal(d, roots)

    a, b = report_dict(ws_a), report_dict(ws_b)
    for d in (a, b):           # times inside phases and builds
        for p in d.get("phases") or []:
            p.pop("started_at", None), p.pop("finished_at", None)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert set(rep_b.timings_s) - set(rep_a.timings_s) == {"convert_port"}
    names_a = [e["event"] for e in journal_events(ws_a)]
    names_b = [e["event"] for e in journal_events(ws_b) if e["event"] != "convert_port"]
    assert names_a == names_b
    assert _run_files(ws_a) == _run_files(ws_b)
    assert not (ws_a.run_dir / "convert" / "asis").exists() and not (ws_b.run_dir / "convert" / "asis").exists()


def test_a_whole_run_applies_the_port_with_the_fakes(cfg, tmp_path, pipeline, monkeypatch):
    ws, holder = None, {}

    class S:                 # the parts of the unit-test scenario the fakes read
        answers = {F0: [ans(text="package com.acme;\nclass F0 {}\n")]}
        unlocked: list = []
        collide: set = set()
        raise_in = ""
        applied: list = []
        plan_problems: list = []
        plan_empty = False
        view = None
        cands: list = []

    s = S()
    port = FakePort(s)
    ask = FakeAsk(s)

    def recarry(view, rules, options, *, scratch, withheld=None):
        holder.setdefault("n", 0)
        holder["n"] += 1
        if holder["n"] == 1:
            return SimpleNamespace(result=holder["first"], skeleton=[], boot_module="myShop-boot", errors=[])
        res = _left_result()
        res.own = OwnCarry(module="myShop-boot", carried={n: f"myShop-boot/src/main/java/{n.replace('.', '/')}.java"
                                                          for n in s.view.files})
        return SimpleNamespace(result=res, skeleton=[], boot_module="myShop-boot", errors=[])

    from .test_port_step import Cand
    s.cands = [Cand(F0, F0_SRC)]
    first = _left_result()
    pipeline(first)
    holder["first"] = first
    monkeypatch.setattr(port_step, "load_deps", lambda: port_step.PortDeps(recarry, port, ask, lambda *a, **k: ""))
    ws = _project_ws(tmp_path)
    orch = _orch(cfg, ws, analyzer=_generated_profile)
    orch.llm_client = lambda: SimpleNamespace(complete=lambda *a, **k: SimpleNamespace(
        model="m", input_tokens=10, output_tokens=5, served_models=[]))
    report = orch.run()
    conv = report.conversion
    assert report.success and conv.port_status == "applied", (conv.port_status, conv.port_reason, report.flags)
    assert cv.FLAG_PORTED in report.flags and (ws.root / "myShop-boot/src/main/java/com/acme/F0.java").is_file()
    assert [e["label"] for e in _events(ws, "convert_port_build")] == ["port1"]
    assert report.timings_s.get("convert_port") is not None
    assert report.llm_usage.calls >= 1 and "llm-budget-exhausted" not in report.flags
    assert not (ws.run_dir / "convert" / "asis").exists()
    log = ws._git("log", "--format=%s").stdout.splitlines()
    assert cv.PORT_COMMIT in log


# ---------------------------------------------------------------- convert.py records


def test_port_text_scrubs_joins_lines_and_caps():
    assert cv.port_text("one\r\ntwo\nthree") == "one two three"
    assert len(cv.port_text("x" * 1000)) == cv.PORT_TEXT_CAP
    assert "s3cr3t" not in cv.port_text("password=s3cr3t")


def test_apply_port_caps_rows_and_keeps_totals():
    info = ConversionInfo(converted=True)
    out = PortOutcome(status="applied", reason="", counts={"ported": 250},
                      ported=[{"name": f"c{i}", "assumptions": [f"a{j}" for j in range(12)],
                               "registration": "r\n" * 400} for i in range(250)],
                      left=[{"name": f"l{i}", "why": "blocked" if i % 2 else "no-answer", "note": "n"}
                            for i in range(260)], commit="c")
    cv.apply_port(info, out)
    assert info.ported_total == 250 and len(info.ported) == carry.ROWS_CAP
    assert len(info.ported[0]["assumptions"]) == cv.PORT_ASSUMPTIONS_CAP
    assert "\n" not in info.ported[0]["registration"] and len(info.ported[0]["registration"]) <= 300
    assert info.port_left_total == 260 and len(info.port_left) == carry.ROWS_CAP
    assert {r["why"] for r in info.port_left} == {"blocked", "no-answer"}
    assert info.port["ported"] == 250 and set(info.port) == set(cv.PORT_COUNT_KEYS)
    rec = cv.port_record(out)
    assert len(rec["ported"]) == 250 and len(rec["left"]) == 260


def test_apply_carry_twice_describes_the_second_result():
    info = ConversionInfo(converted=True)
    info.web_xml = [{"kind": "filter", "name": "f", "cls": F0}]
    first = _left_result()
    first.context.datasource_kept = {"name": "ds", "file": "a.xml"}
    cv.apply_carry(info, first)
    second = _left_result()
    second.own = OwnCarry(module="myShop-boot", carried={F0: "x/F0.java"})
    cv.apply_carry(info, second)
    assert info.carried["classes"] == 1 and info.own_left == [] and info.own_left_total == 0
    assert info.own_left_counts == {} and info.datasource_kept == {}
    assert info.web_xml == [{"kind": "filter", "name": "f", "cls": F0}]


@pytest.mark.parametrize("status", ["unconfirmed", "applied"])
def test_the_verdict_and_the_build_results_do_not_depend_on_the_record(cfg, tmp_path, pipeline, monkeypatch,
                                                                       status):
    orch, report, ws = _orch_with_report(cfg, tmp_path, pipeline)
    passing = ok_build("clean package")
    out = PortOutcome(status=status, reason="rollback-failed" if status == "unconfirmed" else "", head0="c" * 40,
                      results=[passing] if status == "applied" else [], final_result=_left_result(),
                      counts={"ported": 1})

    def broken(*a, **k):
        raise OSError("record failed")
    monkeypatch.setattr(cv, "apply_port", broken)
    monkeypatch.setattr(port_step, "run_port", lambda o, r: out)
    monkeypatch.setattr(orch, "_port_not_for", lambda r, s: "")
    orch._convert_port(report, None)                         # never raises
    if status == "unconfirmed":
        assert FLAG_PORT_UNCONFIRMED in report.flags and not orch.final_builds_passed()
        assert report.manual_followups[0] == cv.port_unconfirmed_line("c" * 40)
    else:
        assert orch._verify_results == [passing] and report.final_build is passing


def _applied_outcome():
    final = _left_result()
    final.own = OwnCarry(module="myShop-boot", carried={F0: "myShop-boot/src/main/java/com/acme/F0.java"})
    return PortOutcome(status="applied", counts={"ported": 1}, commit="d" * 40, results=[ok_build("clean package")],
                       final_result=final, module="myShop-boot",
                       ported=[{"name": F0, "file": "x", "how": "ported", "helpers": [], "assumptions": [],
                                "registration": "", "beans": []}])


@pytest.mark.parametrize("broken", ["apply_carry", "carry_record", "apply_port"])
def test_an_applied_port_is_never_silent_when_the_record_fails(cfg, tmp_path, pipeline, monkeypatch, broken):
    orch, report, ws = _orch_with_report(cfg, tmp_path, pipeline)

    def boom(*a, **k):
        raise RuntimeError("record")
    monkeypatch.setattr(cv, broken, boom)
    out = _applied_outcome()
    orch._port_record(report, out)
    conv = report.conversion
    assert conv.port_status == "applied" and conv.port_commit == "d" * 40 and cv.FLAG_PORTED in report.flags
    assert cv.port_applied_line(out, "myShop-boot") in report.manual_followups
    assert cv.port_record_incomplete_line("d" * 40) in report.manual_followups
    assert "dddddddddddd" in cv.port_record_incomplete_line("d" * 40)
    assert orch._verify_results == out.results and orch.build_succeeded(report)
    assert _events(ws, "convert_port")[-1]["status"] == "applied"


def test_a_complete_record_has_no_incomplete_line(cfg, tmp_path, pipeline):
    orch, report, ws = _orch_with_report(cfg, tmp_path, pipeline)
    out = _applied_outcome()
    orch._port_record(report, out)
    assert cv.port_record_incomplete_line("d" * 40) not in report.manual_followups
    assert report.manual_followups[-1] == cv.port_applied_line(out, "myShop-boot")
    assert report.manual_followups.count(cv.port_applied_line(out, "myShop-boot")) == 1


def test_the_verdict_can_never_abort_the_run(cfg, tmp_path, pipeline, monkeypatch):
    orch, report, ws = _orch_with_report(cfg, tmp_path, pipeline)

    def boom(*a, **k):
        raise RuntimeError("flag")
    monkeypatch.setattr(orch, "_flag", boom)
    orch._port_verdict(report, PortOutcome(status="unconfirmed", head0="e" * 40))
    assert orch._port_unconfirmed and not orch.final_builds_passed()
    assert report.manual_followups[0] == cv.port_unconfirmed_line("e" * 40)
    # the step's handler cannot raise either, also when the record and the verdict raise
    orch2, report2, _ = _orch_with_report(cfg, tmp_path / "two", pipeline)
    monkeypatch.setattr(port_step, "run_port", lambda o, r: PortOutcome(status="unconfirmed", head0="e" * 40))
    monkeypatch.setattr(orch2, "_port_not_for", lambda r, s: "")
    monkeypatch.setattr(orch2, "_port_record", boom)
    monkeypatch.setattr(orch2, "_port_verdict", boom)
    orch2._convert_port(report2, None)
    assert orch2._port_unconfirmed and not orch2.final_builds_passed()


def _full_applied_outcome():
    out = _applied_outcome()
    out.counts = {"candidates": 5, "asked": 5, "ported": 4, "unlocked": 1, "left": 1, "builds": 2, "llm_calls": 7,
                  "beans": 5, "context_files": 1, "helpers": 1, "renamed": 1, "adapted": 0}
    out.ported = [{"name": f"com.acme.P{i}", "file": f"myShop-boot/src/main/java/com/acme/P{i}.java",
                   "source": f"src/com/acme/P{i}.java", "how": "ported", "helpers": [], "assumptions": ["a"],
                   "registration": "", "beans": []} for i in range(4)]
    out.left = [{"name": "com.acme.Blocked", "why": "blocked", "note": "r"}]
    return out


@pytest.mark.parametrize("broken", ["apply_carry", "carry_record"])
def test_the_port_record_is_written_when_the_carry_refresh_fails(cfg, tmp_path, pipeline, monkeypatch, broken):
    from sbmig.report.guide_ko import render_guide_ko
    from sbmig.report.markdown import render_markdown
    orch, report, ws = _orch_with_report(cfg, tmp_path, pipeline)
    before = json.loads((ws.run_dir / "convert" / cv.CARRY_FILE).read_text(encoding="utf-8"))

    def boom(*a, **k):
        raise RuntimeError("carry")
    monkeypatch.setattr(cv, broken, boom)
    out = _full_applied_outcome()
    orch._port_record(report, out)
    conv = report.conversion
    assert conv.port_status == "applied" and conv.port == out.counts
    assert len(conv.ported) == 4 and [r["why"] for r in conv.port_left] == ["blocked"]
    incomplete = cv.port_record_incomplete_line(out.commit)
    assert report.manual_followups.count(incomplete) == 1
    assert report.manual_followups[-1] == cv.port_applied_line(out, "myShop-boot")
    record = json.loads((ws.run_dir / "convert" / cv.CARRY_FILE).read_text(encoding="utf-8"))
    assert record["port"]["status"] == "applied" and len(record["port"]["ported"]) == 4
    assert {k: v for k, v in record.items() if k != "port"} == before          # the carry part as it was
    summary = json.loads((ws.run_dir / "convert" / "summary.json").read_text(encoding="utf-8"))
    assert summary["port_status"] == "applied" and summary["port"] == out.counts and len(summary["ported"]) == 4
    if broken == "apply_carry":
        en = render_markdown(report, "en", cfg=orch.cfg)
        ko = render_guide_ko(report, orch.cfg)
        assert "0 of the 0" not in en and "클래스 0개 가운데 0개" not in ko
        assert "com.acme.P0" in en and "com.acme.P0" in ko


def test_the_carry_part_is_refreshed_when_the_port_part_fails(cfg, tmp_path, pipeline, monkeypatch):
    orch, report, ws = _orch_with_report(cfg, tmp_path, pipeline)

    def boom(*a, **k):
        raise RuntimeError("port")
    monkeypatch.setattr(cv, "apply_port", boom)
    out = _full_applied_outcome()
    orch._port_record(report, out)
    conv = report.conversion
    assert conv.carried["classes"] == 1 and conv.own_left_total == 0          # apply_carry ran
    assert report.manual_followups.count(cv.port_record_incomplete_line(out.commit)) == 1
    assert report.manual_followups[-1] == cv.port_applied_line(out, "myShop-boot")
    record = json.loads((ws.run_dir / "convert" / cv.CARRY_FILE).read_text(encoding="utf-8"))
    assert record["classes"] == {F0: "myShop-boot/src/main/java/com/acme/F0.java"} and record["port"]
