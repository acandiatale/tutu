"""The port step shows the LLM the framework members a class uses (docs/INTERFACES.md "v2.1z-dw" part 4):
`PortDeps.members` is called once per class asked in mode `port`, its text goes into `PortRequest.members`, one
INFO line per class gives the counts, and a taken class's row carries `members_not_shown`. Fakes only."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pydantic
import pytest

from sbmig.core.config import ConvertConfig
from sbmig.loop import port_step
from sbmig.loop.port_step import PortDeps

from .fakes import journal_events
from .test_port_step import F0, F0_DEST, Req, Scenario, _fail, ans, pcfg  # noqa: F401 - pcfg is a fixture

F1 = "com.acme.F1"
TEXT = "// com.example.fw.Base\n  public static void go();\n    Code:\n       0: ldc #2 // String \"|\"\n"


@dataclass
class ReqM(Req):
    members: str = ""


class Members:
    """A scripted `used_members`: records every call, answers `facts` (or raises `error`)."""

    def __init__(self, facts=None, error: Exception | None = None):
        self.facts = facts if facts is not None else SimpleNamespace(text=TEXT, shown=("Base.go",), not_shown=())
        self.error = error
        self.calls: list[dict] = []

    def __call__(self, java_home, jars, types, source, **kw):
        self.calls.append({"java_home": java_home, "jars": list(jars), "types": list(types), "source": source, **kw})
        if self.error is not None:
            raise self.error
        return self.facts


def _scenario(tmp_path, cfg, members: Members | None, names=(F0,), jars=("fw.jar",), req=ReqM):
    s = Scenario(tmp_path, cfg, names=names)
    s.ask.PortRequest = req
    s.port.framework_jars = lambda first: [Path(j) for j in jars]
    s.deps = lambda: PortDeps(recarry=s.recarry, port=s.port, ask=s.ask, signatures=lambda *a, **k: "",
                              members=members)
    return s


def _lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "framework members" in r.getMessage()]


def test_the_members_text_is_sent_once_per_class_and_the_same_on_the_second_ask(tmp_path, pcfg, caplog):
    m = Members()
    s = _scenario(tmp_path, pcfg, m)
    s.answers[F0] = [ans(text="package com.acme;\nclass F0 { v1 }\n"), ans(text="class F0 { v2 }")]
    s.builds = [_fail(F0_DEST)]
    with caplog.at_level(logging.INFO, logger="sbmig.loop.port_step"):
        out = s.run()
    assert out.status == "applied"
    first, second = s.ask.requests
    assert first.members == TEXT and second.members == TEXT
    [call] = m.calls
    assert call["types"] == ["com.example.fw.Base"] and call["jars"] == [Path("fw.jar")]
    assert "extends com.example.fw.Base" in call["source"]
    assert call["max_chars"] == 24_000 and isinstance(call["cache"], dict)
    assert _lines(caplog) == [f"framework port: {F0}: framework members shown=1 not_shown=0 chars={len(TEXT)}"]


def test_one_cache_dict_serves_every_class_of_the_run(tmp_path, pcfg):
    m = Members()
    s = _scenario(tmp_path, pcfg, m, names=(F0, F1))
    s.answers[F0] = [ans()]
    s.answers[F1] = [ans()]
    s.run()
    assert len(m.calls) == 2 and m.calls[0]["cache"] is m.calls[1]["cache"]


def test_the_not_shown_labels_go_into_the_taken_row_capped_at_40(tmp_path, pcfg):
    labels = tuple(f"Base.m{i:02d}" for i in range(45))
    s = _scenario(tmp_path, pcfg, Members(SimpleNamespace(text=TEXT, shown=(), not_shown=labels)))
    s.answers[F0] = [ans()]
    out = s.run()
    row = {r["name"]: r for r in out.ported}[F0]
    assert row["members_not_shown"] == list(labels[:40])


def test_no_not_shown_key_when_every_member_was_shown(tmp_path, pcfg):
    s = _scenario(tmp_path, pcfg, Members())
    s.unlocked = ["com.acme.U"]
    s.answers[F0] = [ans()]
    out = s.run()
    assert all("members_not_shown" not in r for r in out.ported)


def test_the_bytecode_and_the_labels_reach_no_journal_event(tmp_path, pcfg):
    s = _scenario(tmp_path, pcfg, Members(SimpleNamespace(text=TEXT, shown=(), not_shown=("Base.secretLabel",))))
    s.answers[F0] = [ans()]
    s.run()
    dumped = repr(journal_events(s.ws))
    assert "ldc" not in dumped and "secretLabel" not in dumped


@pytest.mark.parametrize("error", [RuntimeError("boom"), OSError("gone"), ValueError("bad")])
def test_an_exception_means_no_section_and_the_class_is_asked_all_the_same(tmp_path, pcfg, caplog, error):
    s = _scenario(tmp_path, pcfg, Members(error=error))
    s.answers[F0] = [ans()]
    with caplog.at_level(logging.INFO, logger="sbmig.loop.port_step"):
        out = s.run()
    assert out.status == "applied" and s.ask.requests[0].members == ""
    assert _lines(caplog) == [f"framework port: {F0}: framework members shown=0 not_shown=0 chars=0"]
    assert "members_not_shown" not in out.ported[0]


@pytest.mark.parametrize("facts", [SimpleNamespace(text="", shown=(), not_shown=()), None,
                                   SimpleNamespace(text=b"bytes", shown=(), not_shown=())])
def test_an_empty_or_odd_result_means_no_section(tmp_path, pcfg, facts):
    m = Members()
    m.facts = facts
    s = _scenario(tmp_path, pcfg, m)
    s.answers[F0] = [ans()]
    assert s.run().status == "applied" and s.ask.requests[0].members == ""


def test_the_setting_off_never_reads_the_members(tmp_path, pcfg, caplog):
    pcfg.convert.port_bodies = False
    m = Members()
    s = _scenario(tmp_path, pcfg, m)
    s.answers[F0] = [ans()]
    with caplog.at_level(logging.INFO, logger="sbmig.loop.port_step"):
        s.run()
    assert m.calls == [] and s.ask.requests[0].members == "" and _lines(caplog) == []


def test_no_framework_jar_on_disk_never_reads_the_members(tmp_path, pcfg):
    m = Members()
    s = _scenario(tmp_path, pcfg, m, jars=())
    s.answers[F0] = [ans()]
    s.run()
    assert m.calls == [] and s.ask.requests[0].members == ""


def test_the_size_setting_is_kb_times_1000(tmp_path, pcfg):
    pcfg.convert.port_bodies_max_kb = 5
    m = Members()
    s = _scenario(tmp_path, pcfg, m)
    s.answers[F0] = [ans()]
    s.run()
    assert m.calls[0]["max_chars"] == 5000


def test_a_request_type_without_members_is_built_as_before(tmp_path, pcfg):
    s = _scenario(tmp_path, pcfg, Members(), req=Req)
    s.answers[F0] = [ans()]
    assert s.run().status == "applied" and not hasattr(s.ask.requests[0], "members")


def test_the_adapt_mode_never_gets_members(tmp_path, pcfg):
    m = Members()
    s = _scenario(tmp_path, pcfg, m)
    step = port_step._Step(s.orch, SimpleNamespace(language="en"), s.deps(), port_step.PortOutcome())
    step.first = s.first
    step.view = SimpleNamespace(ported=lambda: {})
    cand = s.cands[0]
    req = step._request(cand, "adapt", "class F0 {}", None, ())
    assert req.members == "" and req.signatures == "" and m.calls == []
    assert step._request(cand, "port", "class F0 {}", None, ()).members == TEXT


def test_load_deps_names_used_members():
    members = pytest.importorskip("sbmig.port.members")
    assert port_step.load_deps().members is members.used_members


def test_the_two_settings_default_and_bounds():
    c = ConvertConfig()
    assert c.port_bodies is True and c.port_bodies_max_kb == 24
    assert ConvertConfig(port_bodies_max_kb=1).port_bodies_max_kb == 1
    assert ConvertConfig(port_bodies_max_kb=256).port_bodies_max_kb == 256
    for bad in (0, 257, -1):
        with pytest.raises(pydantic.ValidationError):
            ConvertConfig(port_bodies_max_kb=bad)


def test_default_yml_sets_the_two_keys_beside_the_source_cap():
    text = (Path(__file__).resolve().parents[2] / "config" / "default.yml").read_text(encoding="utf-8")
    at = text.index("  port_max_source_kb: 64\n")
    tail = text[at:at + 800]
    assert "\n  port_bodies: true\n" in tail and "\n  port_bodies_max_kb: 24\n" in tail
