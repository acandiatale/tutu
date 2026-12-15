"""v2.1z-ef rule 3 on the run side: a top pom that holds only itself, left out of a tree without a root pom, is
named once per pom in the Handover, with the flag `pom-only-left-out` and the journal event `pom_only_left_out`,
and the file is never touched. Drives the real orchestrator with the fakes of tests/loop."""
# ruff: noqa: F811 - the fixtures cfg and pipeline are imported from test_intake_convert
from __future__ import annotations

from pathlib import Path

from sbmig.analyze.pom_only import (POM_ONLY_CONVERT_LINE, POM_ONLY_EVENT, POM_ONLY_FLAG, POM_ONLY_LINE,
                                    POM_ONLY_REASON)
from sbmig.core.models import Phase
from sbmig.core.workspace import Workspace

from .fakes import FakeBuildRunner, journal_events, ok_build
from .test_generated_root import _cfg, reduced_run
from .test_intake_convert import _orch, cfg, pipeline  # noqa: F401 - pytest fixtures
from .test_orchestrator import make_orch

DEV = ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<project xmlns=\"http://maven.apache.org/POM/4.0.0\">\n"
       "  <modelVersion>4.0.0</modelVersion>\n  <groupId>com.example.shop</groupId>\n"
       "  <artifactId>shop-web</artifactId>\n  <version>1.0.0</version>\n  <packaging>war</packaging>\n"
       "  <build><sourceDirectory>src</sourceDirectory></build>\n</project>\n")
BATCH = ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<project xmlns=\"http://maven.apache.org/POM/4.0.0\">\n"
         "  <modelVersion>4.0.0</modelVersion>\n  <groupId>com.example.shop</groupId>\n"
         "  <artifactId>shop-batch</artifactId>\n  <version>1.0.0</version>\n</project>\n")
LINE = "APP/BATCH/pom.xml holds only its pom: nothing to build; not part of this run (the file is left as it is)"
CONVERT_LINE = ("APP/BATCH/pom.xml holds only its pom: nothing to build; not part of this run (the file is left as it "
                "is; the generated project does not contain it)")
REASON = ("no pom.xml at the project root; DEV/pom.xml is the only top-level pom with something to build "
          "(APP/BATCH/pom.xml holds only its pom) — a root aggregator pom listing DEV lets Maven run from the "
          "project root")


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def tree_a(tmp_path: Path, extra: dict[str, str] | None = None) -> Path:
    src = tmp_path / "src" / "shop-a"
    _write(src, {"DEV/pom.xml": DEV, "DEV/src/app.properties": "k=v\n", "APP/BATCH/pom.xml": BATCH,
                 **(extra or {})})
    return src


def _ws(src: Path, tmp_path: Path, run_id: str = "t-pom-only") -> Workspace:
    return Workspace.from_input(src, tmp_path / "out", run_id=run_id)


def _events(ws, name):
    return [e for e in journal_events(ws) if e.get("event") == name]


def test_the_texts():
    assert POM_ONLY_REASON == "holds only its pom: nothing to build; not part of this run"
    assert POM_ONLY_LINE.format(pom="APP/BATCH/pom.xml") == LINE
    assert POM_ONLY_CONVERT_LINE.format(pom="APP/BATCH/pom.xml") == CONVERT_LINE
    assert (POM_ONLY_FLAG, POM_ONLY_EVENT) == ("pom-only-left-out", "pom_only_left_out")


def test_full_migration_names_the_pom_and_leaves_it_alone(cfg, tmp_path):
    ws = _ws(tree_a(tmp_path), tmp_path)
    before = (ws.root / "APP/BATCH/pom.xml").read_bytes()
    report = make_orch(_cfg(cfg, framework=False), ws, build=FakeBuildRunner(ws, fn=lambda w, call: ok_build())).run()
    assert "aggregator-generated" in report.flags and POM_ONLY_FLAG in report.flags
    assert report.manual_followups.count(LINE) == 1
    intake = next(f for f in report.manual_followups if f.startswith("no aggregator pom: sbmig generated pom.xml"))
    assert REASON in intake and "is the only top-level pom —" not in intake
    assert _events(ws, POM_ONLY_EVENT) == [{**_events(ws, POM_ONLY_EVENT)[0], "event": POM_ONLY_EVENT,
                                            "poms": ["APP/BATCH/pom.xml"], "reason": POM_ONLY_REASON,
                                            "way": "aggregator"}]
    gen = _events(ws, "aggregator_generated")[0]
    assert gen["modules"] == ["DEV"] and gen["excluded"] == []
    assert (ws.root / "APP/BATCH/pom.xml").read_bytes() == before
    assert "APP/BATCH" not in (ws.root / "pom.xml").read_text(encoding="utf-8")
    assert "APP/BATCH/pom.xml" not in ws._git("diff", "--name-only", f"{ws.first_commit()}..HEAD").stdout


def test_a_run_that_removes_the_generated_root_keeps_the_line(cfg, tmp_path):
    ws = _ws(tree_a(tmp_path), tmp_path)
    before = (ws.root / "APP/BATCH/pom.xml").read_bytes()
    _orch_, report = reduced_run(cfg, ws)
    assert report.manual_followups.count(LINE) == 1 and POM_ONLY_FLAG in report.flags
    assert (ws.root / "APP/BATCH/pom.xml").read_bytes() == before


def test_a_batch_folder_with_a_class_keeps_todays_refusal(cfg, tmp_path):
    src = tree_a(tmp_path, {"APP/BATCH/src/main/java/com/example/shop/Job.java": "class Job {}\n"})
    ws = _ws(src, tmp_path)
    report = make_orch(_cfg(cfg, framework=False), ws, build=FakeBuildRunner(ws, fn=lambda w, call: ok_build())).run()
    assert POM_ONLY_FLAG not in report.flags and not _events(ws, POM_ONLY_EVENT)
    assert "aggregator-generated" not in report.flags
    assert not any(f.startswith("APP/BATCH/pom.xml holds only") for f in report.manual_followups)


def test_the_conversion_takes_the_names_from_dev_and_names_the_pom(cfg, tmp_path, pipeline):
    fake = pipeline()
    ws = _ws(tree_a(tmp_path, {"svc/order.xml": "<service id='order'/>\n"}), tmp_path)
    before = (ws.root / "APP/BATCH/pom.xml").read_bytes()
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    assert fake.calls and fake.calls[0][3].source_name == "shop-web"
    assert report.conversion.names_from == "top pom DEV/pom.xml"
    assert report.manual_followups.count(CONVERT_LINE) == 1 and POM_ONLY_FLAG in report.flags
    ev = _events(ws, POM_ONLY_EVENT)
    assert len(ev) == 1 and ev[0]["poms"] == ["APP/BATCH/pom.xml"] and ev[0]["way"] == "convert"
    assert (tmp_path / "src" / "shop-a" / "APP/BATCH/pom.xml").read_bytes() == before


def test_a_conversion_from_a_single_top_pom_says_nothing(cfg, tmp_path, pipeline):
    pipeline()
    src = tmp_path / "src" / "shop-one"
    _write(src, {"DEV/pom.xml": DEV, "svc/order.xml": "<service id='order'/>\n"})
    ws = _ws(src, tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    assert report.conversion.names_from == "top pom DEV/pom.xml"
    assert POM_ONLY_FLAG not in report.flags and not _events(ws, POM_ONLY_EVENT)


def test_y2_orch_convert_any_source_only_a_top_pom_source_asks(cfg, tmp_path, monkeypatch):
    """`_convert_left_out` asks for left-out poms only when the conversion took its names from a top pom."""
    import sbmig.analyze.aggregator as agg
    monkeypatch.setattr(agg, "pom_only_left_out", lambda ws: ["APP/BATCH/pom.xml"])
    ws = _ws(tree_a(tmp_path), tmp_path)
    orch = _orch(cfg, ws)
    assert orch._convert_left_out("top pom DEV/pom.xml") == ["APP/BATCH/pom.xml"]
    assert orch._convert_left_out("root pom") == [] and orch._convert_left_out("convert.package_root") == []
    assert orch._convert_left_out("") == []
