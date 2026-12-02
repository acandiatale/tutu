"""The orchestrator's part of the run's target Spring Boot (through `Orchestrator.run`): a full plan whose parent
chain manages another Boot version than `target.spring_boot_version` writes one journal line `target_boot` and logs
the plan note's sentence as a WARNING; a chain on another major adds a WARNING and one hand-over line; an explicit
`parent_manages_spring_boot: false` against the chain is a WARNING; the preflight reads no chain; the answer is
computed once per run and again for the next run. Chain facts injected."""
from __future__ import annotations

import logging

import pytest

from sbmig.build import parent_chain
from sbmig.build import target_boot as target_boot_mod
from sbmig.build.target_boot import target_boot
from sbmig.core.config import ArtifactSpec, Config
from sbmig.core.models import Phase

from .fakes import journal_events, v2_plan
from .test_orchestrator import make_orch

BASE = "com.example.corp:base-parent:4.0.0"
SENTENCE = f"target Spring Boot 4.2.0 from the parent chain {BASE}; target.spring_boot_version says 4.1.0"


@pytest.fixture()
def chain(cfg: Config, monkeypatch):
    """`chain(<boot>)` makes the chain manage that Boot; returns the list of answers computed (one per chain read
    for the target; other readers of the chain, as the intake's, are not counted)."""
    cfg.artifacts.parent = ArtifactSpec(group_id="com.example.corp", artifact_id="base-parent", version="4.0.0")
    cfg.artifacts.boot_parent = None
    cfg.artifacts.comp_parent = None
    reads: list[str] = []

    def make(boot: str | None) -> list[str]:
        def load(c):
            if boot is None:
                return parent_chain.ParentChainFacts(sources=["unreadable"])
            return parent_chain.ParentChainFacts(
                roots=[BASE], managed={"org.springframework.boot:spring-boot": boot}, properties={"x.version": "1"},
                root_managed={BASE: {"org.springframework.boot:spring-boot": boot}}, reaches_boot_bom=True,
                sources=["test chain"], poms=2)
        monkeypatch.setattr(parent_chain, "load_parent_chain_facts", load)
        real = target_boot_mod.from_facts

        def counted(c, facts):
            reads.append(boot or "-")
            return real(c, facts)
        monkeypatch.setattr(target_boot_mod, "from_facts", counted)
        return reads
    return make


def _planner(p, c, k):
    target_boot(c)                                         # the real planner asks once; asking again costs nothing
    target_boot(c)
    return v2_plan()


def _run(cfg, ws, **kw):
    return make_orch(cfg, ws, planner=_planner).run(**kw)


def _warnings(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


def test_chain_42_journal_line_and_warning_at_plan_time(cfg, ws, chain, caplog) -> None:
    reads = chain("4.2.0")
    with caplog.at_level(logging.WARNING, logger="sbmig"):
        report = _run(cfg, ws, stop_after=Phase.PLAN)
    ev = [e for e in journal_events(ws) if e["event"] == "target_boot"]
    assert len(ev) == 1 and ev[0]["sentence"] == SENTENCE and ev[0]["version"] == "4.2.0"
    assert _warnings(caplog).count(SENTENCE) == 1
    assert not any("preflight: WARNING" in w for w in _warnings(caplog))
    assert not any(m.startswith("the parent chain manages Spring Boot ") for m in report.manual_followups)
    assert len(reads) == 1                                 # once per run


def test_another_major_warns_and_is_a_handover_line(cfg, ws, chain, caplog) -> None:
    chain("5.0.0")
    with caplog.at_level(logging.WARNING, logger="sbmig"):
        report = _run(cfg, ws, stop_after=Phase.PLAN)
    major = [m for m in report.manual_followups if m.startswith("the parent chain manages Spring Boot 5.0.0 ")]
    assert len(major) == 1 and major[0] in _warnings(caplog)


def test_explicit_false_against_the_chain_warns(cfg, ws, chain, caplog) -> None:
    chain("4.2.0")
    cfg.artifacts.parent_manages_spring_boot = False
    with caplog.at_level(logging.WARNING, logger="sbmig"):
        _run(cfg, ws, stop_after=Phase.PLAN)
    assert [w for w in _warnings(caplog) if w.startswith("artifacts.parent_manages_spring_boot is false while")]
    assert not [e for e in journal_events(ws) if e["event"] == "target_boot"]


def test_chain_at_the_setting_writes_nothing(cfg, ws, chain, caplog) -> None:
    chain("4.1.0")
    with caplog.at_level(logging.WARNING, logger="sbmig"):
        _run(cfg, ws, stop_after=Phase.PLAN)
    assert not [e for e in journal_events(ws) if e["event"] == "target_boot"]
    assert not [w for w in _warnings(caplog) if "Spring Boot" in w]


def test_the_preflight_reads_no_chain(cfg, ws, chain) -> None:
    reads = chain("4.2.0")
    _run(cfg, ws, stop_after=Phase.INTAKE)
    assert reads == []


def test_an_unreadable_chain_is_read_once_per_run_and_again_next_run(cfg, ws, chain) -> None:
    reads = chain(None)
    orch = make_orch(cfg, ws, planner=_planner)
    orch.run(stop_after=Phase.PLAN)
    assert len(reads) == 1
    orch.run(stop_after=Phase.PLAN)
    assert len(reads) == 2
