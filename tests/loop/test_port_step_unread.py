"""The port step says when it could read nothing of the framework (docs/INTERFACES.md "v2.1z-dx" part 2): the JDK
falls back to the one Maven runs with, one INFO line per run gives the jars on disk and whether `javap` was found,
and `PortOutcome.facts_unread` / the port record say `no-jar` or `no-javap` only when a question in mode `port` was
built for a class with framework types and nothing could be read. Fakes only."""
from __future__ import annotations

import logging
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.loop import convert as cv
from sbmig.loop import port_step
from sbmig.loop.port_step import PortDeps

from .test_port_step import F0, ans, pcfg  # noqa: F401 - pcfg is a fixture
from .test_port_step_members import Members, ReqM
from .test_port_step import Scenario

F1 = "com.acme.F1"
LINE = "framework port: framework jars on disk="


class Javap:
    """A scripted `javap_tool`: records the folders it was asked about."""

    def __init__(self, found: bool):
        self.found = found
        self.asked: list[str] = []

    def __call__(self, java_home):
        self.asked.append(java_home)
        return Path(java_home or "/jdk") / "bin" / "javap" if self.found else None


def _scenario(tmp_path, cfg, *, jars=("fw.jar",), javap: Javap | None = None, names=(F0,), sigs=None, types=None):
    s = Scenario(tmp_path, cfg, names=names)
    s.ask.PortRequest = ReqM
    if types is not None:
        for c in s.cands:
            c.framework_types = types
    s.port.framework_jars = lambda first: [Path(j) for j in jars]
    s.sig_calls = []

    def signatures(java_home, jar_list, type_list):
        s.sig_calls.append(java_home)
        return sigs or ""
    s.deps = lambda: PortDeps(recarry=s.recarry, port=s.port, ask=s.ask, signatures=signatures,
                              members=Members(), javap=javap)
    for n in names:
        s.answers[n] = [ans()]
    return s


def _lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith(LINE)]


def _step(cfg, **build):
    cfg = cfg.model_copy(deep=True)
    for k, v in build.items():
        setattr(cfg.build, k, v)
    orch = SimpleNamespace(ws=SimpleNamespace(run_dir="/x"), cfg=cfg, budget=None, _convert_view="/x",
                           _convert_rules=None, _convert_options=None)
    return port_step._Step(orch, SimpleNamespace(), PortDeps(None, None, None, None), port_step.PortOutcome())


# ---------------------------------------------------------------- the JDK folder


def test_java_home_is_the_setting_first(pcfg, monkeypatch):
    monkeypatch.setenv("JAVA_HOME", "/proc-jdk")
    assert _step(pcfg, java_home="/set-jdk", env={"JAVA_HOME": "/env-jdk"})._java_home() == "/set-jdk"


@pytest.mark.parametrize("blank", [None, "", "null", "  ", "NULL"])
def test_a_blank_setting_falls_back_to_build_env_then_the_process(pcfg, monkeypatch, blank):
    monkeypatch.setenv("JAVA_HOME", "/proc-jdk")
    assert _step(pcfg, java_home=blank, env={"JAVA_HOME": "/env-jdk"})._java_home() == "/env-jdk"
    assert _step(pcfg, java_home=blank, env={})._java_home() == "/proc-jdk"
    assert _step(pcfg, java_home=blank, env={"JAVA_HOME": "null"})._java_home() == "/proc-jdk"


def test_nothing_anywhere_is_blank_as_before(pcfg, monkeypatch):
    monkeypatch.delenv("JAVA_HOME", raising=False)
    assert _step(pcfg, java_home=None, env={})._java_home() == ""


def test_the_fallback_reaches_signatures_and_javap(tmp_path, pcfg, monkeypatch):
    pcfg.build.java_home = None
    pcfg.build.env = {}
    monkeypatch.setenv("JAVA_HOME", "/proc-jdk")
    jp = Javap(True)
    s = _scenario(tmp_path, pcfg, javap=jp)
    s.run()
    assert jp.asked == ["/proc-jdk"] and s.sig_calls == ["/proc-jdk"]


# ---------------------------------------------------------------- the log line


@pytest.mark.parametrize("jars,found,line", [
    (("a.jar", "b.jar"), True, "framework port: framework jars on disk=2 javap=found"),
    (("a.jar",), False, "framework port: framework jars on disk=1 javap=missing"),
    ((), True, "framework port: framework jars on disk=0 javap=found"),
    ((), False, "framework port: framework jars on disk=0 javap=missing"),
])
def test_one_line_per_run_in_each_case(tmp_path, pcfg, caplog, jars, found, line):
    s = _scenario(tmp_path, pcfg, jars=jars, javap=Javap(found), names=(F0, F1))
    with caplog.at_level(logging.INFO, logger="sbmig.loop.port_step"):
        s.run()
    assert _lines(caplog) == [line]


def test_the_line_is_written_with_the_members_setting_off(tmp_path, pcfg, caplog):
    pcfg.convert.port_bodies = False
    s = _scenario(tmp_path, pcfg, javap=Javap(True))
    with caplog.at_level(logging.INFO, logger="sbmig.loop.port_step"):
        s.run()
    assert _lines(caplog) == ["framework port: framework jars on disk=1 javap=found"]


def test_a_javap_lookup_that_raises_is_missing_and_never_raises(tmp_path, pcfg, caplog):
    def boom(java_home):
        raise OSError("no")
    s = _scenario(tmp_path, pcfg)
    s.deps = lambda: PortDeps(recarry=s.recarry, port=s.port, ask=s.ask, signatures=lambda *a, **k: "",
                              members=Members(), javap=boom)
    with caplog.at_level(logging.INFO, logger="sbmig.loop.port_step"):
        out = s.run()
    assert out.status == "applied" and _lines(caplog) == ["framework port: framework jars on disk=1 javap=missing"]
    assert out.facts_unread == "no-javap"


def test_framework_jars_that_raise_count_as_none(tmp_path, pcfg, caplog):
    s = _scenario(tmp_path, pcfg, javap=Javap(True))
    s.port.framework_jars = lambda first: (_ for _ in ()).throw(RuntimeError("jar"))
    with caplog.at_level(logging.INFO, logger="sbmig.loop.port_step"):
        out = s.run()
    assert _lines(caplog) == ["framework port: framework jars on disk=0 javap=found"] and out.facts_unread == "no-jar"


@pytest.mark.parametrize("found", [True, False])
def test_a_deps_without_javap_uses_the_real_lookup(tmp_path, pcfg, caplog, found):
    jdk = tmp_path / "jdk"
    (jdk / "bin").mkdir(parents=True)
    if found:
        (jdk / "bin" / ("javap.exe" if os.name == "nt" else "javap")).write_bytes(b"")
    pcfg.build.java_home = str(jdk)
    s = _scenario(tmp_path, pcfg, javap=None)
    with caplog.at_level(logging.INFO, logger="sbmig.loop.port_step"):
        out = s.run()
    assert _lines(caplog) == [f"framework port: framework jars on disk=1 javap={'found' if found else 'missing'}"]
    assert out.facts_unread == ("" if found else "no-javap")


# ---------------------------------------------------------------- facts_unread


@pytest.mark.parametrize("jars,found,want", [
    (("fw.jar",), True, ""),
    ((), True, "no-jar"),
    ((), False, "no-jar"),
    (("fw.jar",), False, "no-javap"),
])
def test_facts_unread_follows_jars_and_javap(tmp_path, pcfg, jars, found, want):
    out = _scenario(tmp_path, pcfg, jars=jars, javap=Javap(found)).run()
    assert out.status == "applied" and out.facts_unread == want
    rec = cv.port_record(out)
    assert rec.get("facts_unread", "") == want and (("facts_unread" in rec) == bool(want))


def test_no_framework_types_sets_nothing(tmp_path, pcfg):
    out = _scenario(tmp_path, pcfg, jars=(), javap=Javap(False), types=()).run()
    assert out.facts_unread == "" and "facts_unread" not in cv.port_record(out)


def test_the_adapt_mode_alone_sets_nothing(tmp_path, pcfg):
    s = _scenario(tmp_path, pcfg, jars=(), javap=Javap(False))
    step = port_step._Step(s.orch, SimpleNamespace(language="en"), s.deps(), port_step.PortOutcome())
    step.first = s.first
    step.view = SimpleNamespace(ported=lambda: {})
    step._request(s.cands[0], "adapt", "class F0 {}", None, ())
    assert step.out.facts_unread == ""
    step._request(s.cands[0], "port", "class F0 {}", None, ())
    assert step.out.facts_unread == "no-jar"


def test_the_members_setting_off_with_jar_and_javap_sets_nothing(tmp_path, pcfg):
    pcfg.convert.port_bodies = False
    out = _scenario(tmp_path, pcfg, javap=Javap(True), sigs="class Base {}").run()
    assert out.facts_unread == ""


def test_the_members_setting_off_without_a_jar_still_says_no_jar(tmp_path, pcfg):
    pcfg.convert.port_bodies = False
    assert _scenario(tmp_path, pcfg, jars=(), javap=Javap(True)).run().facts_unread == "no-jar"


def test_a_class_not_asked_sets_nothing(tmp_path, pcfg):
    s = _scenario(tmp_path, pcfg, jars=(), javap=Javap(False))
    s.cands[0].size = 10 ** 9                      # over port_max_source_kb: never asked
    out = s.run()
    assert out.facts_unread == "" and "facts_unread" not in cv.port_record(out)


def test_the_value_survives_a_status_other_than_applied(tmp_path, pcfg):
    s = _scenario(tmp_path, pcfg, jars=(), javap=Javap(False))
    s.answers[F0] = [ans("blocked", reason="no")]
    out = s.run()
    assert out.status == "nothing" and out.facts_unread == "no-jar"
    assert cv.port_record(out)["facts_unread"] == "no-jar"


@pytest.mark.parametrize("value,want", [("no-jar", "no-jar"), ("no-javap", "no-javap"), ("", ""), ("odd", "")])
def test_apply_port_sets_the_model_field(value, want):
    from sbmig.core.models import ConversionInfo
    out = SimpleNamespace(status="applied", reason="", counts={}, commit="", ported=[], left=[], facts_unread=value)
    info = ConversionInfo()
    cv.apply_port(info, out)
    assert info.port_facts_unread == want
    assert ConversionInfo().port_facts_unread == ""


@pytest.mark.parametrize("value", ["", None, "odd", 3])
def test_an_unknown_value_is_never_recorded(value):
    out = SimpleNamespace(status="applied", reason="", counts={}, commit="", ported=[], left=[], facts_unread=value)
    assert "facts_unread" not in cv.port_record(out)
