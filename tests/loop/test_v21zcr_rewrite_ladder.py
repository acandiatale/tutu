"""INTERFACES "v2.1z-cr": the recipe run's ladder as the ENGINE sees it. The real orchestrator, a fake rewrite runner
that returns the result of a given rung (`RewriteResult.rung` / `tolerated` / `tried`): the journal's `rewrite`
event, the report record, the hand-over line of a failure after all rungs, no flag and no line for a success on a
later rung; the full run, the reduced (framework) run, the framework upgrade's recipe run and an MSA plan."""
from __future__ import annotations

import json
import logging

import pytest

from sbmig.core.models import CaseType, RewriteResult, RunReport
from sbmig.loop.orchestrator import REWRITE_RUNG_WORDS, Orchestrator
from sbmig.report.result_line import conversion_complete
from sbmig.rewrite.failure import HANDOVER_PREFIX

from .fakes import FakeBuildRunner, journal_events, make_profile, ok_build, v2_msa_plan
from .test_orchestrator import make_orch
from .test_orchestrator_framework import reduced_orch

SIBLING = ("Could not find artifact com.example.shop:shop-domain:jar:1.0-SNAPSHOT in nexus "
           "(https://nexus.example/repository/public/)")
TOLERANT = ["maven.compiler.failOnError=false"]
SKIPPED = ["maven.compiler.failOnError=false", "maven.antrun.skip=true"]
ALL_TRIED = ["forked: compile: cannot find symbol sun.misc.BASE64Encoder",
             "tolerant: plugin org.apache.maven.plugins:maven-antrun-plugin failed",
             "skipped: plugin org.apache.maven.plugins:maven-enforcer-plugin failed"]

# (rung, tolerated, tried) of a success on each later rung
LATER = {
    "tolerant": (TOLERANT, ["forked: compile: cannot find symbol"]),
    "skipped": (SKIPPED, ["forked: compile: cannot find symbol",
                          "tolerant: plugin org.apache.maven.plugins:maven-antrun-plugin failed"]),
    "nofork": ([], ["forked: compile: cannot find symbol"]),
    "nofork-stubs": ([], ["forked: compile: cannot find symbol", "tolerant: plugin antrun failed",
                          "skipped: plugin antrun failed"]),
}


class LadderRewrite:
    """A rewrite runner whose every run ends on the given rung."""

    def __init__(self, ws, *, ok=True, rung="tolerant", tolerated=(), tried=(), error=None, changed=("Foo.java",)):
        self.ws, self.ok, self.rung, self.error = ws, ok, rung, error
        self.tolerated, self.tried, self.changed = list(tolerated), list(tried), list(changed)
        self.runs: list[dict] = []

    def run(self, recipes, *, module=None, dry_run=False, label="", extra_args=None, **kw):
        self.runs.append({"module": module, "extra_args": list(extra_args or []), "label": label})
        changed = []
        if self.ok and not dry_run:
            for i, f in enumerate(self.changed):
                rel = f"converted/{module or 'root'}/{i}-{f}"
                self.ws.write(rel, "class X {}\n")
                changed.append(rel)
        return RewriteResult(ok=self.ok, recipes=[r.id for r in recipes], changed_files=changed, error=self.error,
                             dry_run=dry_run, forked=self.rung not in ("nofork", "nofork-stubs"), rung=self.rung,
                             tolerated=list(self.tolerated), tried=list(self.tried))


def later(ws, rung: str) -> LadderRewrite:
    tolerated, tried = LATER[rung]
    return LadderRewrite(ws, rung=rung, tolerated=tolerated, tried=tried)


def all_failed(ws, error: str = SIBLING) -> LadderRewrite:
    return LadderRewrite(ws, ok=False, rung="nofork-stubs", tried=ALL_TRIED, error=error)


def full_orch(cfg, ws, rewrite):
    return make_orch(cfg, ws, rewrite=rewrite, build=FakeBuildRunner(ws, fn=lambda w, c: ok_build()))


def rewrite_events(ws) -> list[dict]:
    return [e for e in journal_events(ws) if e.get("event") == "rewrite" and "step" in e]


def saved_results(ws) -> list[dict]:
    rep = json.loads((ws.run_dir / "report.json").read_text())
    return [rr for p in rep["phases"] for rr in p["rewrite_results"]]


def conversion_lines(report: RunReport) -> list[str]:
    return [ln for ln in report.manual_followups if ln.startswith(HANDOVER_PREFIX)]


# ------------------------------------------------------------------------------------------------ the clause helpers
def test_rungs_and_clause_from_a_result():
    res = RewriteResult(ok=False, recipes=[], rung="nofork-stubs", tried=ALL_TRIED)
    assert Orchestrator.rewrite_rungs(res) == ["forked", "tolerant", "skipped", "nofork-stubs"]
    assert Orchestrator.rewrite_tried_clause(res) == (
        "; tried: the forked run, compile errors tolerated, a failing plugin skipped, runNoFork with the project's "
        "own modules staged")
    # a second skipped plugin is the same rung: named once
    two = RewriteResult(ok=False, recipes=[], rung="skipped", tried=["forked: x", "skipped: antrun", "skipped: y"])
    assert Orchestrator.rewrite_rungs(two) == ["forked", "skipped"]
    # rung 4a (plain runNoFork) before 4b: both named, in order
    four = RewriteResult(ok=False, recipes=[], rung="nofork-stubs", tried=["forked: x", "nofork: Could not find artifact"])
    assert Orchestrator.rewrite_tried_clause(four) == (
        "; tried: the forked run, runNoFork, runNoFork with the project's own modules staged")
    # one rung only, or an old result without the fields: no clause
    assert Orchestrator.rewrite_tried_clause(RewriteResult(ok=False, recipes=[], rung="forked")) == ""
    assert Orchestrator.rewrite_tried_clause(RewriteResult(ok=False, recipes=[])) == ""
    assert Orchestrator.rewrite_tried_clause(None) == ""
    assert set(REWRITE_RUNG_WORDS) == {"forked", "tolerant", "skipped", "nofork", "nofork-stubs"}


# ------------------------------------------------------------------------------------------------ full run: success on a later rung
@pytest.mark.parametrize("rung", list(LATER))
def test_success_on_a_later_rung_is_a_full_conversion(cfg, ws, caplog, rung):
    rw = later(ws, rung)
    with caplog.at_level(logging.INFO, logger="sbmig.loop"):
        report = full_orch(cfg, ws, rw).run()
    tolerated, tried = LATER[rung]
    assert "rewrite-failed" not in report.flags and not conversion_lines(report)
    assert report.success
    [ev] = rewrite_events(ws)
    assert ev["ok"] is True and ev["rung"] == rung and ev["tolerated"] == tolerated and ev["tried"] == tried
    assert not [e for e in journal_events(ws) if e.get("event") == "rewrite_failed"]
    [rr] = saved_results(ws)
    assert (rr["rung"], rr["tolerated"], rr["tried"], rr["ok"]) == (rung, tolerated, tried, True)
    assert rr["forked"] is (rung not in ("nofork", "nofork-stubs"))
    lines = [r.getMessage() for r in caplog.records if "the automatic conversion ran with" in r.getMessage()]
    assert lines == [f"transform.rewrite: the automatic conversion ran with {REWRITE_RUNG_WORDS[rung]}"
                     + (f" ({' '.join('-D' + t for t in tolerated)})" if tolerated else "")]
    assert all(r.levelno == logging.INFO for r in caplog.records if "the automatic conversion ran with" in r.getMessage())


def test_success_on_the_first_rung_logs_nothing_extra(cfg, ws, caplog):
    rw = LadderRewrite(ws, rung="forked")
    with caplog.at_level(logging.INFO, logger="sbmig.loop"):
        full_orch(cfg, ws, rw).run()
    assert not [r for r in caplog.records if "the automatic conversion ran with" in r.getMessage()]
    [ev] = rewrite_events(ws)
    assert (ev["rung"], ev["tolerated"], ev["tried"]) == ("forked", [], [])


# ------------------------------------------------------------------------------------------------ full run: all rungs failed
def test_failure_after_all_rungs_names_the_last_reason_and_the_rungs(cfg, ws, caplog):
    rw = all_failed(ws, f"{SIBLING} -> [Help 1]\n[ERROR] the rest of the log")
    with caplog.at_level(logging.WARNING, logger="sbmig.loop"):
        report = full_orch(cfg, ws, rw).run()
    assert "rewrite-failed" in report.flags
    line = ("the automatic conversion (OpenRewrite) failed — recipe sets not applied: jdk21, spring_boot_4; reason: "
            f"{SIBLING} -> [Help 1]; tried: the forked run, compile errors tolerated, a failing plugin skipped, runNoFork "
            "with the project's own modules staged — the files were not converted and the build ran on the unconverted "
            "tree; fix the cause and run the migration again")
    assert report.manual_followups[0] == line
    [ev] = rewrite_events(ws)
    assert ev["ok"] is False and ev["rung"] == "nofork-stubs" and ev["tried"] == ALL_TRIED and ev["tolerated"] == []
    [failed] = [e for e in journal_events(ws) if e.get("event") == "rewrite_failed"]
    assert failed["reason"] == f"{SIBLING} -> [Help 1]"
    assert failed["rungs"] == ["forked", "tolerant", "skipped", "nofork-stubs"]
    [rr] = saved_results(ws)
    assert rr["rung"] == "nofork-stubs" and rr["tried"] == ALL_TRIED and rr["forked"] is False
    assert any("the automatic conversion failed" in r.getMessage() and "; tried: the forked run" in r.getMessage()
               for r in caplog.records)


def test_a_long_reason_keeps_the_clause(cfg, ws):
    """The reason is cut at its own limit; the clause comes after it, so it is never cut away."""
    long = "Could not resolve dependencies " + "x" * 600
    report = full_orch(cfg, ws, all_failed(ws, long)).run()
    [line] = conversion_lines(report)
    assert "…; tried: the forked run, compile errors tolerated, a failing plugin skipped, runNoFork" in line


def test_one_rung_failure_keeps_todays_line(cfg, ws):
    """A failure before any other rung (a missing parent, a parse error) has no clause: today's sentence."""
    rw = LadderRewrite(ws, ok=False, rung="forked", error="Failed to parse pom.xml")
    report = full_orch(cfg, ws, rw).run()
    [line] = conversion_lines(report)
    assert "; reason: Failed to parse pom.xml — the files were not converted" in line and "tried:" not in line


def test_the_ladder_switched_off_still_names_both_tries(cfg, ws):
    """`openrewrite.ladder: false` is today's run then runNoFork; the runner still fills rung / tried."""
    c = cfg.model_copy(deep=True)
    c.openrewrite.ladder = False
    rw = LadderRewrite(ws, ok=False, rung="nofork", tried=["forked: compile: cannot find symbol"], error=SIBLING)
    report = full_orch(c, ws, rw).run()
    [line] = conversion_lines(report)
    assert f"; reason: {SIBLING}; tried: the forked run, runNoFork — the files" in line


def test_the_three_settings_default(cfg):
    import yaml

    from sbmig.core.config import DEFAULT_CONFIG_PATH, OpenRewriteConfig
    d = OpenRewriteConfig()
    assert (d.ladder, d.skip_retries, d.skip_properties) == (True, 3, [])
    shipped = OpenRewriteConfig(**yaml.safe_load(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))["openrewrite"])
    assert (shipped.ladder, shipped.skip_retries, shipped.skip_properties) == (True, 3, [])
    assert (cfg.openrewrite.ladder, cfg.openrewrite.skip_retries) == (True, 3)
    row = {"plugin": "com.example.build:check-plugin", "property": "check.skip"}
    assert OpenRewriteConfig(skip_properties=[row]).skip_properties == [row]
    with pytest.raises(ValueError):
        OpenRewriteConfig(skip_retries=-1)


# ------------------------------------------------------------------------------------------------ the reduced (framework) run
@pytest.mark.parametrize("rung", ["tolerant", "skipped", "nofork-stubs"])
def test_reduced_run_success_on_a_later_rung_is_converted(cfg, ws, rung):
    orch, *_ = reduced_orch(cfg, ws, rewrite=later(ws, rung))
    report = orch.run()
    assert "rewrite-failed" not in report.flags and not conversion_lines(report)
    assert conversion_complete(report) and conversion_complete(json.loads(report.model_dump_json()))
    [ev] = rewrite_events(ws)
    assert ev["rung"] == rung and ev["tolerated"] == LATER[rung][0]
    assert [rr["rung"] for rr in saved_results(ws)] == [rung]


def test_reduced_run_failure_after_all_rungs(cfg, ws):
    orch, *_ = reduced_orch(cfg, ws, rewrite=all_failed(ws))
    report = orch.run()
    assert "rewrite-failed" in report.flags and not conversion_complete(report)
    [line] = conversion_lines(report)
    assert f"; reason: {SIBLING}; tried: the forked run, compile errors tolerated" in line


# ------------------------------------------------------------------------------------------------ the framework upgrade's recipe run
def test_upgrade_recipe_run_records_the_rung(cfg, tmp_path, monkeypatch):
    from .test_intake_upgrade import _full_run, _ws
    _bom(monkeypatch)
    ws = _ws(tmp_path)
    c = _upgrade_cfg(cfg, tmp_path)
    rw = later(ws, "tolerant")
    report = _full_run(c, ws, rewrite=rw)
    assert rw.runs and "rewrite-failed" not in report.flags and report.upgrade.upgraded
    [ev] = rewrite_events(ws)
    assert ev["step"] == "transform.rewrite" and ev["rung"] == "tolerant" and ev["tolerated"] == TOLERANT
    assert [rr["rung"] for rr in saved_results(ws)] == ["tolerant"]


def test_upgrade_recipe_run_failure_after_all_rungs(cfg, tmp_path, monkeypatch):
    from .test_intake_upgrade import _full_run, _ws
    _bom(monkeypatch)
    from .test_intake_upgrade import _run_orch
    ws = _ws(tmp_path)
    report = _run_orch(_upgrade_cfg(cfg, tmp_path), ws, rewrite=all_failed(ws)).run()
    # the recipes failed, so the upgrade step after them does not apply (as before the ladder)
    assert "rewrite-failed" in report.flags and "framework-upgraded" not in report.flags
    [line] = conversion_lines(report)
    assert "; tried: the forked run, compile errors tolerated, a failing plugin skipped, runNoFork" in line


def _upgrade_cfg(cfg, tmp_path):
    """The upgrade tests' configuration (tests/loop/test_intake_upgrade.py `cfg`), built here."""
    from tests.fwupgrade.test_pipeline import CORE

    from .test_intake_upgrade import TARGET
    c = cfg.model_copy(deep=True)
    c.framework.artifacts = [CORE]
    c.framework.mode = "upgrade"
    c.build.local_repo = str(tmp_path / "m2")
    c.upgrade.versions = {"org.jboss:jboss-vfs": "3.3.2.Final"}
    c.upgrade.min_version = TARGET
    return c


def _bom(monkeypatch):
    """The Boot BOM facts without reading a pom (as tests/loop/test_intake_upgrade.py `bom`)."""
    from sbmig.build import boot_bom
    facts = boot_bom.BootBomFacts(version="4.1.0", managed={"org.springframework:spring-webmvc": "7.0.1"},
                                  properties={"spring-framework.version": "7.0.1"}, sources=["fake"])
    monkeypatch.setattr(boot_bom, "load_boot_bom_facts", lambda cfg, version=None: facts)


# ------------------------------------------------------------------------------------------------ MSA: the ladder per service
def test_msa_ladder_per_service(cfg, ws):
    class PerService(LadderRewrite):
        def run(self, recipes, *, module=None, **kw):
            if module == "svc-b":
                self.ok, self.rung, self.tried, self.tolerated, self.error = False, "nofork-stubs", ALL_TRIED, [], SIBLING
            return super().run(recipes, module=module, **kw)

    rw = PerService(ws, rung="tolerant", tolerated=TOLERANT, tried=["forked: compile: x"])
    report = make_orch(cfg, ws, plan=v2_msa_plan(), build=FakeBuildRunner(ws, fn=lambda w, c: ok_build()),
                       rewrite=rw, profile=make_profile(CaseType.MSA)).run()
    assert [r["module"] for r in rw.runs] == ["svc-a", "svc-b"]
    evs = {e["step"]: e for e in rewrite_events(ws)}
    assert evs["transform.rewrite@svc-a"]["rung"] == "tolerant" and evs["transform.rewrite@svc-a"]["ok"] is True
    assert evs["transform.rewrite@svc-b"]["rung"] == "nofork-stubs" and evs["transform.rewrite@svc-b"]["ok"] is False
    assert [rr["rung"] for rr in saved_results(ws)] == ["tolerant", "nofork-stubs"]
    assert "rewrite-failed" in report.flags
    [failed] = [e for e in journal_events(ws) if e.get("event") == "rewrite_failed"]
    assert failed["step"] == "transform.rewrite@svc-b"
    [line] = conversion_lines(report)
    assert f"; reason: {SIBLING}; tried: the forked run" in line
