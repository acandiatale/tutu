"""The bean step's source folders come from each module's pom (`build/sourceDirectory`, else `src/main/java`) through
the one rule of `sbmig.fwupgrade.modules`, and the locations the survey could not resolve reach the record masked and
capped (contract v2.1z-ea part 2)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.fwupgrade import modules
from sbmig.loop import beanjava_step as bjs
from sbmig.loop.beanjava_step import BeanJavaOutcome
from sbmig.loop.orchestrator import Orchestrator

from .test_beanjava_step import Scenario
from .test_beanjava_step_orch import _bare_orch
from .test_intake_convert import cfg, pipeline  # noqa: F401


def pom(source_directory: str | None = None) -> str:
    build = f"<build><sourceDirectory>{source_directory}</sourceDirectory></build>" if source_directory is not None \
        else ""
    return f"<project><modelVersion>4.0.0</modelVersion>{build}</project>\n"


def write(root: Path, rel: str, text: str = "") -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def source_dirs(root: Path, poms: list[str], outside: tuple[str, ...] = ()) -> list[str]:
    ws = SimpleNamespace(root=root, pom_files=lambda: list(poms), is_ignored=lambda f: False,
                         is_outside_build=lambda rel: any(str(rel).startswith(o) for o in outside))
    return Orchestrator._bean_java_source_dirs(SimpleNamespace(ws=ws))


def test_the_folder_the_pom_names_is_the_source_folder(tmp_path):
    write(tmp_path, "APP/pom.xml", "<project><modules><module>../DEV</module></modules></project>")
    write(tmp_path, "DEV/pom.xml", pom("src"))
    write(tmp_path, "DEV/src/com/example/A.java", "class A {}")
    write(tmp_path, "DEV/src/main/java/com/example/B.java", "class B {}")    # not the folder the pom names
    assert source_dirs(tmp_path, ["APP/pom.xml", "DEV/pom.xml"]) == ["DEV/src"]


def test_the_default_layout_is_as_before(tmp_path):
    write(tmp_path, "pom.xml", "<project><modules><module>a</module><module>b</module></modules></project>")
    write(tmp_path, "src/main/java/R.java", "class R {}")
    write(tmp_path, "a/pom.xml", pom())
    write(tmp_path, "a/src/main/java/A.java", "class A {}")
    write(tmp_path, "b/pom.xml", pom())                              # no source folder: left out
    assert source_dirs(tmp_path, ["a/pom.xml", "b/pom.xml", "pom.xml"]) == ["a/src/main/java", "src/main/java"]


@pytest.mark.parametrize("value", ["..", "../other", "/abs/src", "src\\java", "${src.dir}"])
def test_a_value_that_leaves_the_module_falls_back_to_the_default_folder(tmp_path, value):
    write(tmp_path, "m/pom.xml", pom(value))
    write(tmp_path, "m/src/main/java/A.java", "class A {}")
    write(tmp_path, "other/A.java", "class A {}")
    assert source_dirs(tmp_path, ["m/pom.xml"]) == ["m/src/main/java"]


def test_a_missing_linked_long_or_outside_folder_is_skipped(tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    write(outside, "A.java", "class A {}")
    write(tmp_path, "lnk/pom.xml", pom("src"))
    os.symlink(outside, tmp_path / "lnk" / "src")
    write(tmp_path, "gone/pom.xml", pom("nowhere"))
    write(tmp_path, "long/pom.xml", pom("x" * 5000))
    write(tmp_path, "kept/pom.xml", pom("src"))
    write(tmp_path, "kept/src/A.java", "class A {}")
    poms = ["gone/pom.xml", "kept/pom.xml", "lnk/pom.xml", "long/pom.xml"]
    assert source_dirs(tmp_path, poms, outside=("kept/",)) == []
    assert source_dirs(tmp_path, poms) == ["kept/src"]


def test_the_orchestrator_and_the_upgrade_share_one_rule(tmp_path):
    """The upgrade's plan and module scan and the bean step read the same function: no second copy."""
    import inspect

    from sbmig.fwupgrade import pipeline as fwpipeline
    assert not hasattr(fwpipeline, "_source_dir") and not hasattr(modules, "_source_dir")
    assert "pom_source_dir" in inspect.getsource(Orchestrator._bean_java_source_dirs)
    assert "src/main/java" not in inspect.getsource(Orchestrator._bean_java_source_dirs).split('"""')[-1]


# ---- the record --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("loc", ["classpath:context-extra.xml", "classpath*:ctx-*.xml", "classpath:${env}/a.xml",
                                 "legacy/dao.xml", "a_b-c.$x.xml", "x" * 200])
def test_a_plain_name_is_recorded(loc):
    assert bjs.unresolved_names([loc]) == [loc]


@pytest.mark.parametrize("loc", ["https://user:pw@host/x.xml", "file:/abs.xml", "http:x.xml", "classpath:a@b.xml",
                                 "classpath:a.xml?x=1", "classpath:a b.xml", "classpath:b\n.xml", "x" * 201,
                                 "/WEB-INF/a.xml#x", "classpath:#{x}.xml", "classpath:a\\b.xml", "jar:classpath:a.xml"])
def test_any_other_location_is_only_counted(loc):
    assert bjs.unresolved_names([loc]) == []


def test_unresolved_names_are_capped_and_once_each():
    names = bjs.unresolved_names(["classpath:a.xml", "  classpath:a.xml ", 7, None, "file:/x.xml"]
                                 + [f"classpath:n{i}.xml" for i in range(60)])
    assert names[:2] == ["classpath:a.xml", "classpath:n0.xml"]
    assert len(names) == bjs.MAX_UNRESOLVED_NAMES == 50
    for bad in (None, "classpath:a.xml", b"x", 3, {"a": 1}):
        assert bjs.unresolved_names(bad) == []


def test_the_unnamed_count_leaves_out_every_failure_of_a_recorded_name():
    # one name failing twice: no unnamed location
    assert bjs.unresolved_record(2, ["classpath:gone.xml"], {"classpath:gone.xml": 2}) == (["classpath:gone.xml"], 0)
    # one name next to two only-counted locations
    assert bjs.unresolved_record(3, ["classpath:a.xml", "file:/x.xml", "https://u:p@h/x.xml"], {}) == \
        (["classpath:a.xml"], 2)
    # a location that is not one literal has no text: counted only
    assert bjs.unresolved_record(2, ["classpath:a.xml"], {"classpath:a.xml": 1}) == (["classpath:a.xml"], 1)
    # past the cap of 50
    locs = [f"classpath:n{i}.xml" for i in range(55)]
    names, unnamed = bjs.unresolved_record(55, locs, {})
    assert len(names) == 50 and unnamed == 5
    # odd inputs never raise and never go below 0
    assert bjs.unresolved_record("x", None, None) == ([], 0)
    assert bjs.unresolved_record(1, ["classpath:a.xml"], {"classpath:a.xml": 9}) == (["classpath:a.xml"], 0)
    assert bjs.unresolved_record(3, ["classpath:a.xml"], {"classpath:a.xml": True}) == (["classpath:a.xml"], 2)


def test_the_step_carries_the_surveyed_names_into_its_outcome(tmp_path):
    s = Scenario(tmp_path)
    plain = s.survey

    def survey(*a, **k):
        got = plain(*a, **k)
        got.unresolved_locations = ["classpath:context-extra.xml", "https://u:secret@host/c.xml", "file:/x.xml"]
        return got
    s.survey = survey
    out = s.run()
    assert out.unresolved == 1
    assert out.unresolved_locations == ["classpath:context-extra.xml"]
    assert out.unresolved_unnamed == 0          # the survey says 1 failure in all; the named one covers it


def test_a_survey_without_names_gives_an_empty_list(tmp_path):
    out = Scenario(tmp_path).run()
    assert out.unresolved == 1 and out.unresolved_locations == [] and out.unresolved_unnamed == 1


def test_the_record_holds_the_names_and_the_journal_does_not(cfg, tmp_path, pipeline):  # noqa: F811
    orch, report, ws = _bare_orch(cfg, tmp_path, pipeline)
    orch._bean_java_record(report, BeanJavaOutcome(
        status="not-applied", reason="build-failed", unresolved=3,
        unresolved_locations=["classpath:context-extra.xml", "https://user:pw@host/x.xml", "file:/srv/app/x.xml"],
        unresolved_unnamed=2))
    assert report.bean_java.unresolved == 3 and report.bean_java.unresolved_unnamed == 2
    assert report.bean_java.unresolved_locations == ["classpath:context-extra.xml"]
    rec = json.loads((ws.run_dir / "beanjava" / "record.json").read_text(encoding="utf-8"))
    assert rec["unresolved_locations"] == ["classpath:context-extra.xml"]
    dumped = report.model_dump_json()
    assert "host/x.xml" not in dumped and "/srv/app" not in dumped and "user:" not in dumped
    from sbmig.report import render_markdown
    for lang in ("en", "ko"):
        text = render_markdown(report, lang)
        assert "host/x.xml" not in text and "/srv/app" not in text, lang
    journal = (ws.run_dir / "journal.jsonl").read_text(encoding="utf-8")
    assert "context-extra" not in journal
