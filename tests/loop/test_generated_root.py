"""v2.1z-co: a root pom that intake generated for a single top pom (company shape: `APP/pom.xml` aggregating its
modules beside `DB`, `STATIC`, `DEV`, no root pom) is a tool file in a run that keeps the project's structure
(plan scope `jdk-jakarta`): it is used while the run builds and removed before anything is described or packed.

Every scenario drives the REAL orchestrator (intake generates the pom, the run removes it or keeps it) with the fake
Maven / OpenRewrite of tests/loop/fakes.py; nothing here builds a report by hand."""
from __future__ import annotations

import logging
import zipfile
from pathlib import Path

import pytest

from sbmig.cli import run_exit_code
from sbmig.core.models import Phase
from sbmig.core.workspace import Workspace
from sbmig.loop import upgrade as up
from sbmig.loop.orchestrator import FLAG_AGGREGATOR_REMOVED, ROOT_POM_REMOVED_LINE

from .fakes import (
    FakeBuildRunner,
    FakeRewriteRunner,
    bad_build,
    compile_error,
    journal_events,
    ok_build,
)
from .test_orchestrator import make_orch
from .test_orchestrator_framework import direct_use, fw_profile, reduced_plan

REMOVED_LINE = ROOT_POM_REMOVED_LINE.format(module="APP")
COMMIT = "finalize: generated root pom removed (APP)"
SENTENCE = "The restructure merges them into the company layout."


def _pom(artifact: str, *, packaging: str = "jar", modules: tuple[str, ...] = (), parent: str = "",
         deps: tuple[str, ...] = (), group: str = "com.example.shop") -> str:
    mods = "".join(f"<module>{m}</module>" for m in modules)
    dep = "".join(f"<dependency><groupId>{group}</groupId><artifactId>{d}</artifactId><version>1.0.0</version>"
                  "</dependency>" for d in deps)
    return ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<project xmlns=\"http://maven.apache.org/POM/4.0.0\">\n"
            "  <modelVersion>4.0.0</modelVersion>\n" + parent
            + f"  <groupId>{group}</groupId>\n  <artifactId>{artifact}</artifactId>\n  <version>1.0.0</version>\n"
            f"  <packaging>{packaging}</packaging>\n"
            + (f"  <modules>{mods}</modules>\n" if mods else "")
            + (f"  <dependencies>{dep}</dependencies>\n" if dep else "") + "</project>\n")


def _parent(artifact: str, rel: str | None = None, group: str = "com.example.shop") -> str:
    return (f"  <parent><groupId>{group}</groupId><artifactId>{artifact}</artifactId><version>1.0.0</version>"
            + (f"<relativePath>{rel}</relativePath>" if rel is not None else "") + "</parent>\n")


def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def company_tree(tmp_path: Path, name: str = "shape") -> Path:
    """APP/pom.xml aggregates WEB and BATCH; DB, STATIC, DEV beside it; no root pom. No Java sources: the fake
    profile knows only a root pom, so sources would read as a hollow reactor."""
    src = tmp_path / "src" / name
    _write(src, "APP/pom.xml", _pom("shop-app", packaging="pom", modules=("WEB", "BATCH")))
    _write(src, "APP/WEB/pom.xml", _pom("shop-web", packaging="war", parent=_parent("shop-app")))
    _write(src, "APP/WEB/src/main/resources/app.properties", "k=v\n")
    _write(src, "APP/BATCH/pom.xml", _pom("shop-batch", parent=_parent("shop-app")))
    _write(src, "DB/schema.sql", "create table t (id int);\n")
    _write(src, "STATIC/readme.txt", "static files\n")
    _write(src, "DEV/notes.txt", "dev notes\n")
    return src


def sibling_tree(tmp_path: Path) -> Path:
    """Two top poms, B depends on A, no common aggregator."""
    src = tmp_path / "src" / "siblings"
    _write(src, "A/pom.xml", _pom("lib-a"))
    _write(src, "B/pom.xml", _pom("app-b", deps=("lib-a",)))
    return src


def _ws(src: Path, tmp_path: Path, run_id: str = "t-root") -> Workspace:
    return Workspace.from_input(src, tmp_path / "out", run_id=run_id)


def _cfg(cfg, *, engine: str = "graph", framework: bool = True):
    c = cfg.model_copy(deep=True)
    c.loop.engine = engine
    if framework:
        c.framework.artifacts = ["example-fw-core"]
    return c


def reduced_run(cfg, ws, *, build_fn=None, rewrite=None, engine="graph", **run_kw):
    c = _cfg(cfg, engine=engine)
    build = FakeBuildRunner(ws, fn=build_fn or (lambda w, call: ok_build()))
    orch = make_orch(c, ws, plan=reduced_plan(jsp=False), profile=fw_profile(direct_use()), build=build,
                     rewrite=rewrite or FakeRewriteRunner(ws))
    return orch, orch.run(framework_mode="reduced", **run_kw)


def _events(ws, name):
    return [e for e in journal_events(ws) if e.get("event") == name]


def _subjects(ws) -> list[str]:
    return ws._git("log", "--reverse", "--format=%s").stdout.splitlines()


def _patch_paths(ws) -> list[str]:
    text = (ws.run_dir / "changes.patch").read_text(encoding="utf-8")
    return [ln.split(" b/")[-1] for ln in text.splitlines() if ln.startswith("diff --git ")]


def _zip_names(ws) -> list[str]:
    with zipfile.ZipFile(ws.run_dir / "result.zip") as zf:
        return zf.namelist()


def assert_removed(orch, ws, report) -> None:
    root = ws.root
    assert not (root / "pom.xml").exists() and (root / "APP" / "pom.xml").is_file()
    assert COMMIT in _subjects(ws) and not ws.is_dirty()
    assert "aggregator-generated" in report.flags and FLAG_AGGREGATOR_REMOVED in report.flags
    assert _events(ws, "aggregator_removed") == [{**_events(ws, "aggregator_removed")[0], "event": "aggregator_removed",
                                                  "path": "pom.xml", "modules": ["APP"]}]
    assert not _events(ws, "aggregator_kept")
    # the intake's line is replaced in place by the new one
    assert REMOVED_LINE in report.manual_followups
    assert not any(f.startswith("no aggregator pom: sbmig generated") for f in report.manual_followups)
    md = (ws.run_dir / "report.md").read_text(encoding="utf-8")
    assert "no aggregator pom: sbmig generated" not in md
    # nothing delivered holds or lists a root pom.xml
    assert "pom.xml" not in _patch_paths(ws)
    names = _zip_names(ws)
    assert f"{root.name}/pom.xml" not in names and f"{root.name}/APP/pom.xml" in names
    assert not any(c.path == "pom.xml" for c in report.code_changes)
    codediff = ws.run_dir / "codediff"
    if codediff.exists():
        assert '"pom.xml"' not in "".join(p.read_text(encoding="utf-8", errors="replace")
                                          for p in codediff.rglob("*") if p.is_file())


def assert_kept(ws, report) -> None:
    assert (ws.root / "pom.xml").is_file()
    assert COMMIT not in _subjects(ws)
    assert FLAG_AGGREGATOR_REMOVED not in report.flags and not _events(ws, "aggregator_removed")
    assert REMOVED_LINE not in report.manual_followups


# ------------------------------------------------------------------------------------------------ reduced run
def test_reduced_run_removes_the_generated_root(cfg, tmp_path):
    ws = _ws(company_tree(tmp_path), tmp_path)
    orch, report = reduced_run(cfg, ws)
    assert report.success and run_exit_code(report) == 0
    assert_removed(orch, ws, report)
    # the commit comes after the final build; the code-change base still holds the root pom, the net diff deletes it,
    # and the summary does not list it
    rows = ws.numstat_since(report.code_changes_base or orch._change_base)
    assert any(p == "pom.xml" for p, *_ in rows)
    names = [e["event"] for e in journal_events(ws)]
    assert names.index("aggregator_removed") < names.index("report")
    # the generated pom of a run whose restructure is not known says nothing about a restructure
    first = ws._git("show", f"{ws.first_commit()}..HEAD", "--format=", "--", "pom.xml").stdout
    assert "sbmig: generated" in first or "generated" in first
    assert SENTENCE not in first


def test_inline_engine_removes_it_too(cfg, tmp_path):
    ws = _ws(company_tree(tmp_path), tmp_path)
    orch, report = reduced_run(cfg, ws, engine="inline")
    assert_removed(orch, ws, report)


def test_failed_final_build_still_removes_it(cfg, tmp_path):
    ws = _ws(company_tree(tmp_path), tmp_path)
    err = compile_error("APP/WEB/src/main/java/com/example/shop/Web.java")
    orch, report = reduced_run(cfg, ws, build_fn=lambda w, call: bad_build(err))
    assert not report.success and run_exit_code(report) == 2
    assert_removed(orch, ws, report)


def test_verify_steps_point_at_the_module_after_the_removal(cfg, tmp_path):
    ws = _ws(company_tree(tmp_path), tmp_path)
    orch, report = reduced_run(cfg, ws)
    assert [s.target for s in orch._verify_steps()] == ["APP"]
    assert [s.id for s in orch._verify_steps()] == ["verify.build"]
    assert orch._remediation_targets() == ["APP"]


# ------------------------------------------------------------------------------------------------ kept
def test_full_migration_keeps_the_root_pom(cfg, tmp_path):
    ws = _ws(company_tree(tmp_path), tmp_path)
    c = _cfg(cfg, framework=False)
    orch = make_orch(c, ws, build=FakeBuildRunner(ws, fn=lambda w, call: ok_build()))
    report = orch.run()
    assert_kept(ws, report)
    assert not _events(ws, "aggregator_kept")
    assert any(f.startswith("no aggregator pom: sbmig generated pom.xml") for f in report.manual_followups)
    assert "pom.xml" in [n.split("/", 1)[1] for n in _zip_names(ws) if "/" in n]
    # a full migration without the framework check: the restructure follows, the sentence stays
    assert SENTENCE in ws._git("show", f"{ws.first_commit()}..HEAD", "--format=", "--", "pom.xml").stdout \
        or SENTENCE in (ws.root / "pom.xml").read_text(encoding="utf-8")


def test_several_top_poms_keep_the_root_pom(cfg, tmp_path):
    ws = _ws(sibling_tree(tmp_path), tmp_path)
    orch, report = reduced_run(cfg, ws)
    assert "aggregator-generated" in report.flags
    assert_kept(ws, report)
    assert not _events(ws, "aggregator_kept")          # condition 1 does not hold: nothing to say
    assert any(f.startswith("no aggregator pom: sbmig generated pom.xml") for f in report.manual_followups)
    assert [s.target for s in orch._verify_steps()] == [None]


@pytest.mark.parametrize("how", ["coordinates", "relative_path"])
def test_a_pom_naming_the_root_as_parent_keeps_it(cfg, tmp_path, how):
    """The conversion (standing in for the fix loop) wires APP/pom.xml to the generated root."""
    ws = _ws(company_tree(tmp_path), tmp_path)

    def wire(w, refs):
        from sbmig.analyze.pom_parser import parse_poms
        poms, _ = parse_poms(w)
        root = next(p for p in poms if p.path == "pom.xml")
        par = _parent(root.artifact_id, None, root.group_id or "com.example.shop") if how == "coordinates" \
            else _parent("some-other-parent", "../pom.xml")
        w.write("APP/pom.xml", _pom("shop-app", packaging="pom", modules=("WEB", "BATCH"), parent=par))
        return ["APP/pom.xml"]
    orch, report = reduced_run(cfg, ws, rewrite=FakeRewriteRunner(ws, effect=wire))
    assert_kept(ws, report)
    [kept] = _events(ws, "aggregator_kept")
    assert kept["why"] == "APP/pom.xml names the root pom as its <parent>"
    assert any(f.startswith("no aggregator pom: sbmig generated pom.xml") for f in report.manual_followups)
    assert f"{ws.root.name}/pom.xml" in _zip_names(ws)


def test_a_missing_module_pom_keeps_it(cfg, tmp_path):
    ws = _ws(company_tree(tmp_path), tmp_path)

    def drop(w, refs):
        w.delete("APP/pom.xml")
        return ["APP/pom.xml"]
    orch, report = reduced_run(cfg, ws, rewrite=FakeRewriteRunner(ws, effect=drop))
    assert_kept(ws, report)
    assert _events(ws, "aggregator_kept")[0]["why"] == "APP/pom.xml no longer exists"


def test_a_run_stopped_before_a_plan_keeps_it(cfg, tmp_path):
    ws = _ws(company_tree(tmp_path), tmp_path)
    orch, report = reduced_run(cfg, ws, stop_after=Phase.INTAKE)
    assert orch.plan is None and "aggregator-generated" in report.flags
    assert_kept(ws, report)
    assert not _events(ws, "aggregator_kept")


def test_a_dry_run_keeps_it(cfg, tmp_path):
    ws = _ws(company_tree(tmp_path), tmp_path)
    orch, report = reduced_run(cfg, ws, dry_run=True)
    assert (ws.root / "pom.xml").is_file() and FLAG_AGGREGATOR_REMOVED not in report.flags


def test_an_exception_while_removing_keeps_it_and_the_run_ends(cfg, tmp_path, caplog, monkeypatch):
    ws = _ws(company_tree(tmp_path), tmp_path)
    real = ws.commit

    def commit(message, *a, **k):
        if message.startswith("finalize:"):
            raise OSError("disk says no")
        return real(message, *a, **k)
    monkeypatch.setattr(ws, "commit", commit)
    with caplog.at_level(logging.WARNING, logger="sbmig"):
        orch, report = reduced_run(cfg, ws)
    assert report.success and run_exit_code(report) == 0
    assert (ws.root / "pom.xml").is_file() and not ws.is_dirty()
    assert_kept(ws, report)
    warns = [r for r in caplog.records if r.levelno == logging.WARNING and "generated root pom was kept" in r.getMessage()]
    assert len(warns) == 1 and "disk says no" in warns[0].getMessage()
    assert (ws.run_dir / "report.md").is_file() and (ws.run_dir / "result.zip").is_file()
    assert f"{ws.root.name}/pom.xml" in _zip_names(ws)
    assert [s.target for s in orch._verify_steps()] == [None]


# ------------------------------------------------------------------------------------------------ chained remediation
def test_chained_remediation_builds_from_the_top_pom_folder(cfg, tmp_path, monkeypatch):
    from sbmig.remediations import chain
    from sbmig.remediations import intake as rem_intake
    from sbmig.remediations.models import IntakeRejected
    from tests.graph.test_engine import ChainSpy
    spy = ChainSpy()
    monkeypatch.setattr(chain, "run_after_migration", spy)
    c = cfg.model_copy(deep=True)
    c.remediation.after_migration = True
    ws = _ws(company_tree(tmp_path), tmp_path)
    orch, report = reduced_run(c, ws)
    assert_removed(orch, ws, report)
    [call] = spy.calls
    assert call["build_targets"] == ["APP"]
    assert "pom.xml" not in call["project_files"] and "APP" in call["project_files"]
    names = [e["event"] for e in journal_events(ws)]
    assert names.index("aggregator_removed") < names.index("remediation_end")
    # the real source ZIP and the remediation's intake accept the tree with those targets, and only with them
    src_zip = tmp_path / "scan" / "original.zip"
    src_zip.parent.mkdir()
    chain.source_zip(ws.root, src_zip, exclude_dirs=[])
    with zipfile.ZipFile(src_zip) as zf:
        assert "pom.xml" not in zf.namelist() and "APP/pom.xml" in zf.namelist()
    res = rem_intake.accept_zip(src_zip, tmp_path / "rem-ok", rem_intake.limits_from_config(c),
                                build_targets=chain.clean_targets(call["build_targets"]))
    assert res is not None
    with pytest.raises(IntakeRejected):
        rem_intake.accept_zip(src_zip, tmp_path / "rem-root", rem_intake.limits_from_config(c),
                              build_targets=chain.clean_targets(["."]))


# ------------------------------------------------------------------------------------------------ upgrade option
def test_generated_root_option():
    rec = {"path": "pom.xml", "modules": ["APP"], "line": "x"}
    assert up.generated_root_option(rec, True) == "pom.xml"
    assert up.generated_root_option(rec, False) == ""
    assert up.generated_root_option({**rec, "modules": ["A", "B"]}, True) == ""
    assert up.generated_root_option(None, True) == ""


def test_will_go_follows_the_rule(cfg, tmp_path):
    ws = _ws(company_tree(tmp_path), tmp_path)
    orch, report = reduced_run(cfg, ws, stop_after=Phase.INTAKE)
    assert orch._generated_root == {**orch._generated_root, "path": "pom.xml", "modules": ["APP"]}
    assert orch.generated_root_will_go() is False          # no plan
    orch.plan = reduced_plan(jsp=False)
    assert orch.generated_root_will_go() is True
    orch._framework_mode = "convert"
    assert orch.generated_root_will_go() is False
    orch._framework_mode = "reduced"
    orch.plan = orch.plan.model_copy(update={"scope": "full"})
    assert orch.generated_root_will_go() is False


def test_upgrade_run_passes_the_option_and_removes_the_root(cfg, tmp_path, monkeypatch):
    """Mode `upgrade` on the company shape: the pipeline gets `generated_root="pom.xml"` and the delivered tree has
    no root pom."""
    from sbmig.build import boot_bom
    from tests.fwupgrade.test_pipeline import classic, write
    from tests.loop import test_intake_upgrade as tu
    facts = boot_bom.BootBomFacts(version="4.1.0", managed={"org.springframework:spring-webmvc": "7.0.1"},
                                  properties={"spring-framework.version": "7.0.1"}, sources=["fake"])
    monkeypatch.setattr(boot_bom, "load_boot_bom_facts", lambda cfg, version=None: facts)
    c = cfg.model_copy(deep=True)
    c.framework.artifacts = [tu.CORE]
    c.framework.mode = "upgrade"
    c.build.local_repo = str(tmp_path / "m2")
    c.upgrade.versions = {"org.jboss:jboss-vfs": "3.3.2.Final"}
    c.upgrade.min_version = tu.TARGET
    c.loop.engine = "graph"
    src = tmp_path / "src" / "shape-up"
    classic(src / "APP")
    write(src, "DB/schema.sql", "create table t (id int);\n")
    write(src, "STATIC/index.html", "<p>hi</p>\n")
    ws = _ws(src, tmp_path, run_id="t-up-root")
    from sbmig.fwupgrade import pipeline
    seen: list[str] = []
    real = pipeline.upgrade_project

    def spy(root, rules, options):
        seen.append(options.generated_root)
        return real(root, rules, options)
    monkeypatch.setattr(pipeline, "upgrade_project", spy)
    orch = tu._run_orch(c, ws)
    report = orch.run()
    assert seen == ["pom.xml"], report.manual_followups[:3]
    assert up.FLAG_UPGRADED in report.flags and "aborted" not in report.flags, report.manual_followups[:3]
    assert_removed(orch, ws, report)
    assert up.UPGRADE_COMMIT in _subjects(ws)
    assert _subjects(ws).index(up.UPGRADE_COMMIT) < _subjects(ws).index(COMMIT)


# ------------------------------------------------------------------------------------------------ names after removal
def test_removed_root_names_the_run_after_the_top_pom(cfg, tmp_path):
    import json
    ws = _ws(company_tree(tmp_path), tmp_path)
    orch, report = reduced_run(cfg, ws)
    assert_removed(orch, ws, report)
    assert report.project_name == "shop-app"
    assert json.loads((ws.run_dir / "report.json").read_text(encoding="utf-8"))["project_name"] == "shop-app"
    assert (ws.run_dir / "report.md").read_text(encoding="utf-8").splitlines()[0] == "# Migration report — shop-app"
    [ev] = _events(ws, "project_renamed")
    assert ev["to"] == "shop-app" and ev["from"] != "shop-app"
    # the analysis snapshot keeps the generated root
    assert report.profile is not None and report.profile.name == ev["from"]


def test_kept_root_keeps_the_analysis_name(cfg, tmp_path):
    ws = _ws(sibling_tree(tmp_path), tmp_path)
    orch, report = reduced_run(cfg, ws)
    assert_kept(ws, report)
    assert not _events(ws, "project_renamed")


def test_left_out_line_no_longer_points_at_the_removed_root(cfg, tmp_path):
    src = company_tree(tmp_path)
    _write(src, "TOOLS/pom.xml", _pom("shop-tools"))              # unlinked: no aggregator lists it, nobody uses it
    ws = _ws(src, tmp_path)
    orch, report = reduced_run(cfg, ws)
    assert orch._generated_root["excluded"] == ["TOOLS/pom.xml"]
    assert_removed(orch, ws, report)
    expected = ("poms left out of the run (TOOLS/pom.xml): no aggregator lists them and no module depends on them — if they "
                "belong to the application, add them to the <modules> of APP/pom.xml and run sbmig again; they were "
                "not migrated")
    assert expected in report.manual_followups
    assert not any(f.startswith("poms left out of the generated root") for f in report.manual_followups)
    assert not any("generated root pom.xml" in f for f in report.manual_followups)
    assert expected in (ws.run_dir / "report.md").read_text(encoding="utf-8")


def test_left_out_line_stays_when_the_root_stays(cfg, tmp_path):
    src = company_tree(tmp_path)
    _write(src, "TOOLS/pom.xml", _pom("shop-tools"))
    ws = _ws(src, tmp_path)
    c = _cfg(cfg, framework=False)
    report = make_orch(c, ws, build=FakeBuildRunner(ws, fn=lambda w, call: ok_build())).run()
    assert_kept(ws, report)
    assert any(f.startswith("poms left out of the generated root (TOOLS/pom.xml):") and "(or the generated root pom.xml)" in f
               for f in report.manual_followups)


# ------------------------------------------------------------------------------------------------ one name, own poms
def test_every_file_written_after_the_removal_carries_the_new_name(cfg, tmp_path):
    import json
    from sbmig.report.result_line import report_result_line
    ws = _ws(company_tree(tmp_path), tmp_path)
    err = compile_error("APP/WEB/src/main/resources/app.properties").model_copy(update={"module": "shop-web"})
    orch, report = reduced_run(cfg, ws, build_fn=lambda w, call: bad_build(err))
    assert_removed(orch, ws, report)
    old = _events(ws, "project_renamed")[0]["from"]
    assert (ws.run_dir / "errors.md").read_text(encoding="utf-8").splitlines()[0] == \
        f"# Error list — shop-app — {ws.run_id}"
    rows = [json.loads(ln) for ln in (ws.run_dir / "errors.jsonl").read_text(encoding="utf-8").splitlines() if ln]
    assert rows and {r["project"] for r in rows} == {"shop-app"}
    assert {e.project for e in report.error_entries} == {"shop-app"}
    assert {e.project for e in orch.errors.entries()} == {"shop-app"}      # what kb.record_run receives
    for name in ("report.md", "errors.md", "errors.jsonl"):
        assert old not in (ws.run_dir / name).read_text(encoding="utf-8"), name
    # report.json: everything but the analysis snapshot (`profile`, decision 1) carries the new name
    saved = json.loads((ws.run_dir / "report.json").read_text(encoding="utf-8"))
    assert saved["project_name"] == "shop-app" and saved["profile"]["name"] == old
    assert old not in json.dumps({k: v for k, v in saved.items() if k != "profile"})
    assert old not in report_result_line(report)
    [rep] = _events(ws, "report")
    assert old not in json.dumps(rep)


def test_the_report_counts_only_the_projects_poms(cfg, tmp_path):
    import json
    from sbmig.core.models import PomInfo
    from sbmig.report.markdown import render_markdown
    ws = _ws(company_tree(tmp_path), tmp_path)
    prof = fw_profile(direct_use())
    prof.poms = [PomInfo(path="pom.xml", artifact_id="shop-app-aggregator", packaging="pom", is_root=True),
                 PomInfo(path="APP/pom.xml", artifact_id="shop-app", packaging="pom"),
                 PomInfo(path="APP/WEB/pom.xml", artifact_id="shop-web", packaging="war"),
                 PomInfo(path="APP/BATCH/pom.xml", artifact_id="shop-batch")]
    prof.root_pom = prof.poms[0]
    c = _cfg(cfg)
    orch = make_orch(c, ws, plan=reduced_plan(jsp=False), profile=prof,
                     build=FakeBuildRunner(ws, fn=lambda w, call: ok_build()))
    report = orch.run(framework_mode="reduced")
    assert_removed(orch, ws, report)
    assert [p.path for p in report.profile.poms] == ["APP/pom.xml", "APP/WEB/pom.xml", "APP/BATCH/pom.xml"]
    assert report.profile.root_pom is not None and report.profile.root_pom.path == "APP/pom.xml"
    assert "3 pom(s)" in render_markdown(report) and "pom 3개" in render_markdown(report, "ko")
    assert "4 pom(s)" not in (ws.run_dir / "report.md").read_text(encoding="utf-8")
    saved = json.loads((ws.run_dir / "report.json").read_text(encoding="utf-8"))["profile"]
    assert [p["path"] for p in saved["poms"]] == ["APP/pom.xml", "APP/WEB/pom.xml", "APP/BATCH/pom.xml"]
    # the analysis snapshot on disk and in the run keep the generated root
    on_disk = json.loads((ws.run_dir / "profile.json").read_text(encoding="utf-8"))
    assert [p["path"] for p in on_disk["poms"]][0] == "pom.xml" and len(on_disk["poms"]) == 4
    assert len(orch.profile.poms) == 4


class _RecipeRunner(FakeRewriteRunner):
    """The recipes write `maven.compiler.release` into the generated root and one file of the project."""

    def run(self, recipes, **kw):
        res = super().run(recipes, **kw)
        self.ws.write("APP/WEB/src/main/resources/app.properties", "k=v2\n")
        text = self.ws.read("pom.xml").replace("<packaging>pom</packaging>",
                                                "<packaging>pom</packaging><properties>"
                                                "<maven.compiler.release>21</maven.compiler.release></properties>")
        self.ws.write("pom.xml", text)
        files = ["APP/WEB/src/main/resources/app.properties", "pom.xml"]
        return res.model_copy(update={"changed_files": files, "parse_problems": ["pom.xml"],
                                      "recipes_applied": {"r.Both": files, "r.RootOnly": ["pom.xml"]}})


def test_the_report_lists_no_file_of_the_removed_root(cfg, tmp_path):
    import json
    from sbmig.report.markdown import render_markdown
    ws = _ws(company_tree(tmp_path), tmp_path)
    orch, report = reduced_run(cfg, ws, rewrite=_RecipeRunner(ws))
    assert_removed(orch, ws, report)
    [rr] = report.phases[0].rewrite_results
    assert rr.changed_files == ["APP/WEB/src/main/resources/app.properties"]
    assert rr.parse_problems == []
    assert rr.recipes_applied == {"r.Both": ["APP/WEB/src/main/resources/app.properties"]}
    saved = json.loads((ws.run_dir / "report.json").read_text(encoding="utf-8"))
    assert saved["phases"][0]["rewrite_results"][0]["changed_files"] == ["APP/WEB/src/main/resources/app.properties"]
    ko = render_markdown(report, "ko")
    assert "OpenRewrite 레시피로 파일 1개를 변환했습니다" in ko and "파일 2개" not in ko
    en = (ws.run_dir / "report.md").read_text(encoding="utf-8")
    [row] = [ln for ln in en.splitlines() if ln.startswith("| transform |") and "UpgradeToJava21" in ln]
    assert row.split("|")[3].strip() == "1", row
    # what the run wrote while it worked stays as it was
    [jr] = _events(ws, "rewrite")
    assert jr["changed_files"] == 2


def test_a_kept_root_keeps_its_rewrite_files(cfg, tmp_path):
    ws = _ws(company_tree(tmp_path), tmp_path)
    orch, report = reduced_run(cfg, ws, rewrite=_RecipeRunner(ws), dry_run=False, stop_after=None)
    assert_removed(orch, ws, report)              # guard of the scenario above; the full migration keeps the lists:
    ws2 = _ws(company_tree(tmp_path / "b"), tmp_path / "b", run_id="t-root-b")
    c = _cfg(cfg, framework=False)
    rep2 = make_orch(c, ws2, rewrite=_RecipeRunner(ws2), build=FakeBuildRunner(ws2, fn=lambda w, call: ok_build())).run()
    assert_kept(ws2, rep2)
    assert "pom.xml" in rep2.phases[0].rewrite_results[0].changed_files


# ------------------------------------------------------------------------------------------------ review: S1, S2
class _MavenAtRoot:
    """Stands in for `sbmig.build.deptree.javax_api_inventory`: like Maven it needs the root pom of the folder it
    runs in, and it answers one javax jar dragged in by a library."""

    def __init__(self):
        self.calls: list[bool] = []

    def __call__(self, ws, cfg, profile):
        from sbmig.core.models import GAV, JavaxApiJar
        has_root = (ws.root / "pom.xml").is_file()
        self.calls.append(has_root)
        if not has_root:
            raise RuntimeError("there is no POM in this directory")
        return [JavaxApiJar(artifact=GAV(group_id="javax.servlet", artifact_id="servlet-api", version="2.5"),
                            via=GAV(group_id="com.example", artifact_id="old-lib", version="1.0"))]


def _inventory_run(cfg, tmp_path, *, keep: bool, monkeypatch, sub: str):
    from sbmig.loop.orchestrator import Orchestrator
    from sbmig.report.result_line import report_result_line
    ws = _ws(company_tree(tmp_path / sub), tmp_path / sub, run_id=f"t-{sub}")
    inv = _MavenAtRoot()
    if keep:
        monkeypatch.setattr(Orchestrator, "_root_keep_reason", lambda self, module: "kept for the comparison")
    c = _cfg(cfg)
    orch = make_orch(c, ws, plan=reduced_plan(jsp=False), profile=fw_profile(direct_use()),
                     build=FakeBuildRunner(ws, fn=lambda w, call: ok_build()), javax_inventory=inv)
    report = orch.run(framework_mode="reduced")
    monkeypatch.undo()
    return orch, ws, report, inv, report_result_line(report)


def test_maven_results_are_the_same_whether_the_root_goes_or_stays(cfg, tmp_path, monkeypatch):
    o1, ws1, gone, inv1, line1 = _inventory_run(cfg, tmp_path, keep=False, monkeypatch=monkeypatch, sub="gone")
    o2, ws2, kept, inv2, line2 = _inventory_run(cfg, tmp_path, keep=True, monkeypatch=monkeypatch, sub="kept")
    assert_removed(o1, ws1, gone)
    assert (ws2.root / "pom.xml").is_file() and _events(ws2, "aggregator_kept")
    # the inventory ran once, while the root pom was there, in both runs
    assert inv1.calls == [True] and inv2.calls == [True]
    assert [j.artifact.coordinates for j in gone.javax_api_jars] == [j.artifact.coordinates for j in kept.javax_api_jars]
    assert gone.javax_api_jars and "javax-api-on-classpath" in gone.flags
    only_removal = {FLAG_AGGREGATOR_REMOVED}
    assert [f for f in gone.flags if f not in only_removal] == kept.flags

    def attn(line):
        return next(p for p in line.split() if p.startswith("attn="))
    assert attn(line1) == attn(line2)
    assert "javax-api-on-classpath" in attn(line1), line1
    removal_lines = {REMOVED_LINE}
    old_line = next(f for f in kept.manual_followups if f.startswith("no aggregator pom: sbmig generated"))
    assert [f for f in gone.manual_followups if f not in removal_lines] == \
        [f for f in kept.manual_followups if f != old_line]
    assert any("javax API jar(s) still on the classpath" in f for f in gone.manual_followups)


def test_a_root_pom_whose_modules_changed_is_kept(cfg, tmp_path):
    ws = _ws(company_tree(tmp_path), tmp_path)

    def add_module(w, refs):
        w.write("TOOL/pom.xml", _pom("shop-tool"))
        w.write("pom.xml", w.read("pom.xml").replace("<module>APP</module>",
                                                     "<module>APP</module>\n        <module>TOOL</module>"))
        return ["pom.xml", "TOOL/pom.xml"]
    orch, report = reduced_run(cfg, ws, rewrite=FakeRewriteRunner(ws, effect=add_module))
    assert_kept(ws, report)
    [kept] = _events(ws, "aggregator_kept")
    assert kept["why"] == "the root pom's module list was changed during the run"
    assert any(f.startswith("no aggregator pom: sbmig generated pom.xml") for f in report.manual_followups)
    assert [s.target for s in orch._verify_steps()] == [None]


def test_properties_the_recipes_add_do_not_keep_it(cfg, tmp_path):
    ws = _ws(company_tree(tmp_path), tmp_path)
    orch, report = reduced_run(cfg, ws, rewrite=_RecipeRunner(ws))
    assert_removed(orch, ws, report)


def test_a_run_stopped_after_the_plan_says_used_not_built(cfg, tmp_path):
    ws = _ws(company_tree(tmp_path), tmp_path)
    orch, report = reduced_run(cfg, ws, stop_after=Phase.PLAN)
    assert not (ws.root / "pom.xml").exists()
    assert REMOVED_LINE in report.manual_followups and "used a temporary root pom listing APP for this run" in REMOVED_LINE
    assert " built " not in REMOVED_LINE


def test_a_kept_edited_root_is_described_as_delivered(cfg, tmp_path):
    """TOOL/pom.xml sits beside APP unlinked (left out at intake); the run adds it to the root's <modules>."""
    from sbmig.loop.orchestrator import LEFT_OUT_LINE, ROOT_POM_CHANGED_LINE
    src = company_tree(tmp_path)
    _write(src, "TOOL/pom.xml", _pom("shop-tool"))
    _write(src, "OTHER/pom.xml", _pom("shop-other"))
    ws = _ws(src, tmp_path)

    def edit_root(w, refs):
        w.write("pom.xml", w.read("pom.xml").replace("<module>APP</module>",
                                                     "<module>APP</module>\n        <module>TOOL</module>"))
        return ["pom.xml"]
    orch, report = reduced_run(cfg, ws, rewrite=FakeRewriteRunner(ws, effect=edit_root))
    assert orch._generated_root["excluded"] == ["OTHER/pom.xml", "TOOL/pom.xml"]
    assert_kept(ws, report)
    assert _events(ws, "aggregator_kept")[0]["why"] == "the root pom's module list was changed during the run"
    changed = ("the generated root pom.xml was changed during the run and now lists APP, TOOL: it stays in the result")
    assert ROOT_POM_CHANGED_LINE.format(modules="APP, TOOL") == changed
    assert report.manual_followups.count(changed) == 1
    first = next(f for f in report.manual_followups if f.startswith("no aggregator pom: sbmig generated pom.xml"))
    assert report.manual_followups.index(changed) == report.manual_followups.index(first) + 1   # intake's line stays
    left = [f for f in report.manual_followups if f.startswith("poms left out of the generated root")]
    assert left == [LEFT_OUT_LINE.format(poms="OTHER/pom.xml", module="APP")]
    assert changed in (ws.run_dir / "report.md").read_text(encoding="utf-8")


def test_a_kept_edited_root_listing_every_left_out_pom_drops_the_line(cfg, tmp_path):
    src = company_tree(tmp_path)
    _write(src, "TOOL/pom.xml", _pom("shop-tool"))
    ws = _ws(src, tmp_path)

    def edit_root(w, refs):
        w.write("pom.xml", w.read("pom.xml").replace("<module>APP</module>",
                                                     "<module>APP</module>\n        <module>TOOL</module>"))
        return ["pom.xml"]
    orch, report = reduced_run(cfg, ws, rewrite=FakeRewriteRunner(ws, effect=edit_root))
    assert_kept(ws, report)
    assert not any(f.startswith("poms left out of the generated root") for f in report.manual_followups)
    assert "the generated root pom.xml was changed during the run and now lists APP, TOOL: it stays in the result" \
        in report.manual_followups


def test_a_full_migration_with_left_out_poms_is_unchanged(cfg, tmp_path):
    src = company_tree(tmp_path)
    _write(src, "TOOL/pom.xml", _pom("shop-tool"))
    ws = _ws(src, tmp_path)
    c = _cfg(cfg, framework=False)
    report = make_orch(c, ws, build=FakeBuildRunner(ws, fn=lambda w, call: ok_build())).run()
    assert not any("was changed during the run" in f for f in report.manual_followups)
    assert any(f.startswith("poms left out of the generated root (TOOL/pom.xml):") for f in report.manual_followups)
