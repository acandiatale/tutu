"""v2.1z-fl on the run side. Part A: a pom no `<modules>` lists whose parent is in the application joins the generated
root, is named once and, in a run that keeps the structure, does not keep that root in the result. Part B: the poms a
root pom.xml does not list are named once. Drives the real orchestrator with the fakes of tests/loop."""
# ruff: noqa: F811 - the fixture cfg is imported from test_intake_convert
from __future__ import annotations

from sbmig.core.models import Phase
from sbmig.loop.orchestrator import LEFT_OUT_AFTER_REMOVAL_LINE, PARENT_LINKED_LINE, UNLISTED_LINE, UNLISTED_PARENT_TAIL
from sbmig.report.i18n import tr_line

from .fakes import FakeBuildRunner, ok_build
from .test_generated_root import _cfg, _events, _parent, _pom, _write, _ws, company_tree, reduced_run
from .test_intake_convert import cfg  # noqa: F401 - pytest fixture
from .test_orchestrator import make_orch

LINKED = PARENT_LINKED_LINE.format(pairs="APP/NIGHT/pom.xml (parent APP/pom.xml)")


def _full(cfg, ws, **kw):
    orch = make_orch(_cfg(cfg, framework=False), ws, build=FakeBuildRunner(ws, fn=lambda w, call: ok_build()))
    return orch, orch.run(**kw)


def _night(tmp_path, extra: bool = False):
    src = company_tree(tmp_path)
    _write(src, "APP/NIGHT/pom.xml", _pom("shop-night", parent=_parent("shop-app")))
    _write(src, "APP/NIGHT/src/main/resources/night.properties", "k=v\n")
    if extra:
        _write(src, "OLD/pom.xml", _pom("shop-old"))
    return src


# ---------------------------------------------------------------------------------------------- part A
def test_a_full_migration_joins_the_pom_and_names_it_once(cfg, tmp_path):
    ws = _ws(_night(tmp_path), tmp_path)
    _orch, report = _full(cfg, ws)
    assert report.manual_followups.count(LINKED) == 1
    assert not any(f.startswith("poms left out") for f in report.manual_followups)
    [ev] = _events(ws, "aggregator_generated")
    assert ev["modules"] == ["APP", "APP/NIGHT"] and ev["excluded"] == []
    assert ev["parent_linked"] == [["APP/NIGHT/pom.xml", "APP/pom.xml"]]
    assert "<module>APP/NIGHT</module>" in (ws.root / "pom.xml").read_text(encoding="utf-8")
    assert not _events(ws, "unlisted_poms")                          # the generated root's lines own this tree


def test_leave_keeps_the_run_of_before(cfg, tmp_path):
    ws = _ws(_night(tmp_path), tmp_path)
    c = cfg.model_copy(deep=True)
    c.intake.parent_linked_poms = "leave"
    _orch, report = _full(c, ws)
    assert not any(f.startswith("poms no <modules> lists") for f in report.manual_followups)
    assert any(f.startswith("poms left out of the generated root (APP/NIGHT/pom.xml)") for f in report.manual_followups)
    [ev] = _events(ws, "aggregator_generated")
    assert ev["modules"] == ["APP"] and "parent_linked" not in ev and "parent_only" not in ev


def test_a_run_that_keeps_the_structure_removes_the_root_and_builds_both_folders(cfg, tmp_path):
    ws = _ws(_night(tmp_path, extra=True), tmp_path)
    orch, report = reduced_run(cfg, ws)
    assert not (ws.root / "pom.xml").exists() and (ws.root / "APP/NIGHT/pom.xml").is_file()
    assert report.manual_followups.count(LINKED) == 1 and report.project_name == "shop-app"
    [line] = [f for f in report.manual_followups if f.startswith("no pom.xml at the project root")]
    assert "listing APP, APP/NIGHT for this run" in line and line.endswith("build it from APP, APP/NIGHT as before")
    assert LEFT_OUT_AFTER_REMOVAL_LINE.format(poms="OLD/pom.xml", module="APP") in report.manual_followups
    assert [s.target for s in orch._verify_steps()] == ["APP", "APP/NIGHT"]


def test_a_run_that_changed_nothing_does_not_say_it_changed_the_pom(cfg, tmp_path):
    ws = _ws(_night(tmp_path), tmp_path)
    _orch, report = _full(cfg, ws, stop_after=Phase.ANALYZE)
    assert LINKED not in report.manual_followups and _events(ws, "aggregator_generated")[0]["parent_linked"]


def test_the_remediation_takes_the_joined_pom_as_a_target(cfg, tmp_path):
    ws = _ws(_night(tmp_path, extra=True), tmp_path)
    orch = make_orch(_cfg(cfg, framework=False), ws)
    assert orch._remediation_scope() == (["APP", "APP/NIGHT"], ["OLD/pom.xml"])


# ---------------------------------------------------------------------------------------------- part B
def _with_root(tmp_path, parent: str = ""):
    src = tmp_path / "src" / "listed"
    _write(src, "pom.xml", _pom("shop", packaging="pom", modules=("web",)))
    _write(src, "web/pom.xml", _pom("shop-web", parent=_parent("shop")))
    _write(src, "batch/pom.xml", _pom("shop-batch", parent=parent))
    _write(src, "batch/src/main/resources/batch.properties", "k=v\n")
    return src


def test_the_unlisted_pom_is_named_once_in_every_kind_of_run(cfg, tmp_path):
    line = UNLISTED_LINE.format(poms="batch/pom.xml")
    for i, run in enumerate((_full, reduced_run)):
        ws = _ws(_with_root(tmp_path / str(i)), tmp_path / str(i), run_id=f"t-{i}")
        before = (ws.root / "batch/pom.xml").read_bytes()
        _orch, report = run(cfg, ws)
        assert report.manual_followups.count(line) == 1
        [ev] = _events(ws, "unlisted_poms")
        assert ev["poms"] == ["batch/pom.xml"] and ev["count"] == 1
        assert (ws.root / "batch/pom.xml").read_bytes() == before
        assert line in (ws.run_dir / "report.md").read_text(encoding="utf-8")


def test_the_korean_report_names_it(cfg, tmp_path):
    c = cfg.model_copy(deep=True)
    c.report.language = "ko"
    ws = _ws(_with_root(tmp_path, parent=_parent("shop")), tmp_path)
    _orch, report = _full(c, ws)
    line = UNLISTED_LINE.format(poms="batch/pom.xml (parent pom.xml)") + UNLISTED_PARENT_TAIL
    assert report.manual_followups.count(line) == 1
    ko = tr_line("ko", line)
    assert ko.startswith("`batch/pom.xml`(부모 `pom.xml`) 파일은 루트 `pom.xml`의 `<modules>`로")
    assert (ws.run_dir / "report.md").read_text(encoding="utf-8").count(ko) == 1


def test_a_failure_of_the_check_does_not_stop_the_run(cfg, tmp_path, monkeypatch):
    import sbmig.analyze.unlisted as un

    def boom(ws):
        raise RuntimeError("no")
    monkeypatch.setattr(un, "unlisted_tops", boom)
    ws = _ws(_with_root(tmp_path), tmp_path)
    _orch, report = _full(cfg, ws)
    assert not any(f.startswith("poms the root pom.xml") for f in report.manual_followups)
    assert not any(f.startswith("aborted") for f in report.flags)


def test_the_policy_is_a_setting():
    from pathlib import Path

    from sbmig.core.config import IntakeConfig, load_config
    repo = Path(__file__).resolve().parents[2]
    assert IntakeConfig().parent_linked_poms == "join"
    assert load_config(repo / "config" / "artifacts.local-e2e.yml", repo_root=repo).intake.parent_linked_poms == "join"
