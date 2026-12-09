"""A chosen conversion converts a tree without framework files, and a project without a root pom takes its names from
its top pom (docs/INTERFACES.md "v2.1z-dq" parts 1, 2 and the orchestrator side of part 4).

The pipeline is the fake of test_intake_convert (stubbed `convertible_summary` / `convert_project`), except the last
test, which drives the real pipeline on a rootless tree without framework files."""
# ruff: noqa: F811 - the fixtures cfg and pipeline are imported from test_intake_convert
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.core.models import Phase
from sbmig.core.workspace import Workspace
from sbmig.fwconvert.model import ConvertResult
from sbmig.loop import convert as cv
from sbmig.report.result_line import ATTENTION_FLAGS

from .test_intake_convert import (  # noqa: F401 - pytest fixtures
    GENERATED,
    _asis_kept,
    _events,
    _orch,
    _subjects,
    _tree,
    _ws,
    cfg,
    converted_result,
    pipeline,
)

APP_AGG = ("<project><modelVersion>4.0.0</modelVersion><groupId>com.example.shop</groupId>"
           "<artifactId>shop-app</artifactId><version>1.0</version><packaging>pom</packaging>"
           "<modules><module>WEB</module></modules></project>\n")
APP_WEB = ("<project><modelVersion>4.0.0</modelVersion><parent><groupId>com.example.shop</groupId>"
           "<artifactId>shop-app</artifactId><version>1.0</version></parent><artifactId>shop-web</artifactId>"
           "<packaging>war</packaging></project>\n")
APP_ALONE = ("<project><modelVersion>4.0.0</modelVersion><groupId>com.example.shop</groupId>"
             "<artifactId>shop-app</artifactId><version>1.0</version><packaging>war</packaging></project>\n")


def _pom(group: str, artifact: str, modules: tuple[str, ...] = ()) -> str:
    mods = "".join(f"<module>{m}</module>" for m in modules)
    return (f"<project><modelVersion>4.0.0</modelVersion><groupId>{group}</groupId><artifactId>{artifact}</artifactId>"
            f"<version>1.0</version>" + (f"<packaging>pom</packaging><modules>{mods}</modules>" if mods else "")
            + "</project>\n")


def _tree_ws(tmp_path: Path, files: dict[str, str], name: str = "shop-up") -> Workspace:
    src = tmp_path / "src" / name
    base = {"svc/order.xml": "<service id='order'/>\n", "STATIC/css/a.css": "a{}\n",
            "DB/README.txt": "tables\n"}
    for rel, text in {**base, **files}.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return Workspace.from_input(src, tmp_path / "out", run_id="t-force")


def _rootless(tmp_path: Path, **kw) -> Workspace:
    return _tree_ws(tmp_path, {"APP/pom.xml": APP_AGG, "APP/WEB/pom.xml": APP_WEB}, **kw)


def _forced_result(**kw) -> ConvertResult:
    res = converted_result(**kw)
    res.forced = True
    return res


# ---------------------------------------------------------------- part 1: the force decision


def test_unchosen_run_without_framework_files_is_unchanged(cfg, tmp_path, pipeline):
    fake = pipeline(convertible=(False, 0))
    ws = _ws(tmp_path)
    before = _tree(ws.root)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE)              # the server default, not chosen
    assert fake.calls == [] and _asis_kept(ws, before)
    assert report.manual_followups[-1] == cv.SKIPPED_LINE
    assert not any(ln.startswith(cv.CHOSEN_SKIPPED_HEAD) for ln in report.manual_followups)
    ev = _events(ws, "framework_convert_skipped")[0]
    assert ev["reason"] == cv.SKIP_NOTHING and ev["chosen"] is False


def test_unchosen_unreadable_candidates_keep_their_old_line(cfg, tmp_path, pipeline):
    pipeline(convertible=(False, 4))
    ws = _ws(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE)
    assert report.manual_followups[-1] == cv.unreadable_line(4)
    assert _events(ws, "framework_convert_skipped")[0]["reason"] == cv.SKIP_UNREADABLE


def test_chosen_run_without_framework_files_is_forced(cfg, tmp_path, pipeline):
    fake = pipeline(_forced_result(), convertible=(False, 0))
    ws = _ws(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    assert len(fake.calls) == 1 and fake.calls[0][3].force is True
    assert cv.FLAG_CONVERTED in report.flags and cv.FLAG_FORCED in report.flags
    assert report.conversion.forced is True and report.conversion.names_from == "root pom"
    assert _events(ws, "framework_mode")[0]["chosen"] is True
    assert not _events(ws, "framework_convert_skipped")


def test_always_forces_an_unchosen_run(cfg, tmp_path, pipeline):
    cfg.convert.force = "always"
    fake = pipeline(_forced_result(), convertible=(False, 0))
    ws = _ws(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE)
    assert fake.calls[0][3].force is True and cv.FLAG_FORCED in report.flags


@pytest.mark.parametrize("candidates,reason", [(0, cv.SKIP_NOTHING), (2, cv.SKIP_UNREADABLE)])
def test_never_skips_a_chosen_run_and_says_so_first(cfg, tmp_path, pipeline, candidates, reason):
    cfg.convert.force = "never"
    fake = pipeline(convertible=(False, candidates))
    ws = _ws(tmp_path)
    before = _tree(ws.root)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    assert fake.calls == [] and _asis_kept(ws, before)
    assert report.manual_followups[0] == cv.chosen_skipped_line(reason, candidates)
    assert cv.SKIPPED_LINE not in report.manual_followups
    assert cv.unreadable_line(candidates) not in report.manual_followups
    ev = _events(ws, "framework_convert_skipped")[0]
    assert ev["reason"] == reason and ev["chosen"] is True and ev["candidates"] == candidates
    assert ev["policy"] is True


def test_carry_off_is_never_forced(cfg, tmp_path, pipeline):
    cfg.convert.carry_own = False
    fake = pipeline(convertible=(False, 0))
    ws = _ws(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    assert fake.calls == [] and not_converted(report)
    assert report.manual_followups[0] == cv.chosen_skipped_line(cv.SKIP_CARRY_OFF)
    ev = _events(ws, "framework_convert_skipped")[0]
    assert ev["reason"] == cv.SKIP_CARRY_OFF and ev["chosen"] is True


def test_carry_off_unchosen_always_keeps_the_old_line(cfg, tmp_path, pipeline):
    cfg.convert.carry_own = False
    cfg.convert.force = "always"
    pipeline(convertible=(False, 0))
    ws = _ws(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE)
    assert report.manual_followups[-1] == cv.SKIPPED_LINE
    assert _events(ws, "framework_convert_skipped")[0]["reason"] == cv.SKIP_CARRY_OFF


def test_forced_pipeline_answering_not_converted_is_nothing_to_carry(cfg, tmp_path, pipeline):
    fake = pipeline(ConvertResult(converted=False), convertible=(False, 0))
    ws = _ws(tmp_path)
    before = _tree(ws.root)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    assert len(fake.calls) == 1 and fake.calls[0][3].force is True
    assert _asis_kept(ws, before) and not_converted(report)
    assert report.manual_followups[0] == cv.chosen_skipped_line(cv.SKIP_NO_CARRY)
    ev = _events(ws, "framework_convert_skipped")[0]
    assert ev["reason"] == cv.SKIP_NO_CARRY and ev["chosen"] is True
    assert report.conversion is not None and not report.conversion.converted


@pytest.mark.parametrize("force", ["chosen", "always", "never"])
def test_a_convertible_tree_never_gets_force(cfg, tmp_path, pipeline, force):
    cfg.convert.force = force
    fake = pipeline()
    ws = _ws(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    assert fake.calls[0][3].force is False and cv.FLAG_FORCED not in report.flags
    assert report.conversion.forced is False and cv.FORCED_LINE not in report.manual_followups


def test_a_convertible_tree_whose_pipeline_produces_nothing_keeps_the_old_line(cfg, tmp_path, pipeline):
    """Not the force decision: the chosen sentence would claim a setting that did not decide."""
    pipeline(ConvertResult(converted=False), convertible=True)
    ws = _ws(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    assert report.manual_followups[-1] == cv.SKIPPED_LINE
    ev = _events(ws, "framework_convert_skipped")[0]
    assert ev["reason"] == cv.SKIP_NOTHING and ev["chosen"] is True and ev["policy"] is False


def test_dry_run_event_says_whether_it_would_be_forced(cfg, tmp_path, pipeline):
    fake = pipeline(convertible=(False, 0))
    ws = _rootless(tmp_path)
    _orch(cfg, ws).run(stop_after=Phase.INTAKE, dry_run=True, framework_mode="convert")
    ev = _events(ws, "framework_convert_skipped")[0]
    assert fake.calls == [] and ev["reason"] == cv.SKIP_DRY_RUN
    assert ev["forced"] is True and ev["names_from"] == "top pom APP/pom.xml" and ev["chosen"] is True


def not_converted(report) -> bool:
    return cv.FLAG_CONVERTED not in report.flags and not any(f.startswith("aborted") for f in report.flags)


# ---------------------------------------------------------------- part 4: flag, journal and hand-over of a forced run


def test_forced_conversion_flag_journal_and_line_order(cfg, tmp_path, pipeline):
    dup = "GET /api/order: claimed by OrderController.list and ShopController.list"
    pipeline(_forced_result(errors=[dup]), convertible=(False, 3))
    ws = _rootless(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    first = cv.duplicate_followup([dup])
    lines = report.manual_followups
    i = lines.index(first)
    assert lines[i + 1] == cv.FORCED_LINE and lines[i + 2] == cv.forced_unreadable_line(3)
    assert cv.unreadable_line(3) not in lines
    assert cv.FLAG_FORCED in report.flags and cv.FLAG_FORCED not in ATTENTION_FLAGS
    assert cv.FLAG_CONVERTED not in ATTENTION_FLAGS
    ev = _events(ws, "framework_converted")[0]
    assert ev["forced"] is True and ev["names_from"] == "top pom APP/pom.xml"
    assert report.conversion.names_from == "top pom APP/pom.xml"


def test_forced_line_without_other_conversion_lines_is_appended(cfg, tmp_path, pipeline):
    pipeline(_forced_result(), convertible=(False, 0))
    ws = _ws(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    assert report.manual_followups.count(cv.FORCED_LINE) == 1
    assert not any(ln.startswith("framework conversion: ") and "none could be read" in ln
                   for ln in report.manual_followups)


def test_forced_unreadable_line_text():
    assert cv.forced_unreadable_line(2) == ("framework conversion: 2 files look like framework files by name, but none "
                                            "could be read as one; nothing was generated from them")


def test_unforced_conversion_journal_carries_the_new_fields(cfg, tmp_path, pipeline):
    pipeline()
    ws = _ws(tmp_path)
    _orch(cfg, ws).run(stop_after=Phase.INTAKE)
    ev = _events(ws, "framework_converted")[0]
    assert ev["forced"] is False and ev["names_from"] == "root pom"


# ---------------------------------------------------------------- part 2: names of a project without a root pom


@pytest.mark.parametrize("files", [
    {"APP/pom.xml": APP_AGG, "APP/WEB/pom.xml": APP_WEB},
    {"APP/pom.xml": APP_ALONE},
])
def test_one_top_pom_gives_the_names(cfg, tmp_path, pipeline, files):
    fake = pipeline()
    ws = _tree_ws(tmp_path, files)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    rules, opts = fake.calls[0][2], fake.calls[0][3]
    assert rules.get("naming.package_root") == "com.example.shop" and opts.source_name == "shop-app"
    assert opts.group_id == "com.example.shop"
    assert report.conversion.names_from == "top pom APP/pom.xml"


def test_several_tops_with_one_aggregator_take_that_one(cfg, tmp_path, pipeline):
    fake = pipeline()
    ws = _tree_ws(tmp_path, {"APP/pom.xml": APP_AGG, "APP/WEB/pom.xml": APP_WEB,
                             "TOOLS/pom.xml": _pom("com.example.tools", "tools")})
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    assert fake.calls[0][3].group_id == "com.example.shop"
    assert report.conversion.names_from == "top pom APP/pom.xml"


@pytest.mark.parametrize("files,n,shown", [
    ({"A/pom.xml": _pom("com.example.a", "a"), "B/pom.xml": _pom("com.example.b", "b")}, 2, "A/pom.xml, B/pom.xml"),
    ({"A/pom.xml": _pom("com.example.a", "a", ("x",)), "A/x/pom.xml": _pom("com.example.a", "x"),
      "B/pom.xml": _pom("com.example.b", "b", ("y",)), "B/y/pom.xml": _pom("com.example.b", "y")},
     2, "A/pom.xml, B/pom.xml"),
    ({f"T{i}/pom.xml": _pom("com.example.t", f"t{i}") for i in range(7)}, 7,
     "T0/pom.xml, T1/pom.xml, T2/pom.xml, T3/pom.xml, T4/pom.xml"),
])
def test_separate_top_poms_refuse_without_package_root(cfg, tmp_path, pipeline, files, n, shown):
    cfg.convert.package_root = ""
    fake = pipeline()
    ws = _tree_ws(tmp_path, files)
    report = _orch(cfg, ws).run(framework_mode="convert")
    problem = (f"the project has no root pom and {n} separate top poms ({shown}); the package cannot be taken from "
               "one of them")
    assert cv.FLAG_UNAVAILABLE in report.flags and fake.calls == []
    assert _events(ws, "abort")[0]["reason"] == (f"framework conversion is not available: {problem} and "
                                                 "convert.package_root is not set — set convert.package_root")


def test_separate_top_poms_fall_back_to_the_package_root(cfg, tmp_path, pipeline):
    cfg.convert.package_root = "com.example"
    fake = pipeline()
    ws = _tree_ws(tmp_path, {"A/pom.xml": _pom("com.example.a", "a"), "B/pom.xml": _pom("com.example.b", "b")})
    report = _orch(cfg, ws, source=tmp_path / "src" / "shop-up").run(stop_after=Phase.INTAKE,
                                                                       framework_mode="convert")
    assert fake.calls[0][2].get("naming.package_root") == "com.example" and fake.calls[0][3].source_name == "shop-up"
    assert report.conversion.names_from == "convert.package_root"


@pytest.mark.parametrize("pom,named", [
    ("<project><artifactId>shop</artifactId></project>\n", "the top pom APP/pom.xml has no groupId"),
    ("<project><groupId>com.acme</groupId></project>\n", None),            # dropped by the parser: no top pom
    ("<project><groupId>kr.co.my-corp</groupId><artifactId>shop</artifactId></project>\n",
     "the top pom APP/pom.xml's groupId 'kr.co.my-corp' cannot be used as a package"),
    ("<project><groupId>com.acme</groupId><artifactId>${app}</artifactId></project>\n",
     "the top pom APP/pom.xml's artifactId '${app}' cannot be used as a project name"),
])
def test_top_pom_problems_are_named(cfg, tmp_path, pipeline, pom, named):
    cfg.convert.package_root = ""
    pipeline()
    ws = _tree_ws(tmp_path, {"APP/pom.xml": pom})
    _orch(cfg, ws).run(framework_mode="convert")
    reason = _events(ws, "abort")[0]["reason"]
    named = named or "the project has no root pom to take the package from"
    assert reason == f"framework conversion is not available: {named} and convert.package_root is not set — set " \
                     "convert.package_root"


def test_read_names_top_pom_sentences(tmp_path):
    """Every top-pom sentence of the reading rules, straight from `read_names` (the parser drops a pom it cannot
    parse, so the unreadable and no-artifactId sentences are reached by a pom that changes between the two reads)."""
    ws = _tree_ws(tmp_path, {"APP/pom.xml": APP_ALONE})
    names, problem, source = cv.read_names(ws)
    assert names == cv.PomNames("com.example.shop", "shop-app") and problem == "" and source == "top pom APP/pom.xml"
    p = cv._read_pom_names
    root = ws.root
    (root / "APP" / "pom.xml").write_text("<project><groupId>", encoding="utf-8")
    assert p(root / "APP/pom.xml", "APP/pom.xml", "the top pom APP/pom.xml")[1] == \
        "the top pom APP/pom.xml cannot be read (not well-formed XML)"
    (root / "APP" / "pom.xml").write_text("<project><groupId>com.acme</groupId></project>", encoding="utf-8")
    assert p(root / "APP/pom.xml", "APP/pom.xml", "the top pom APP/pom.xml")[1] == \
        "the top pom APP/pom.xml has no artifactId"


def test_a_root_pom_takes_exactly_the_old_path(cfg, tmp_path, pipeline):
    """A root pom present: its names, its sentences; a top pom below is never read."""
    ws = _tree_ws(tmp_path, {"pom.xml": "<project><artifactId>shop</artifactId></project>\n",
                             "APP/pom.xml": APP_ALONE})
    names, problem, source = cv.read_names(ws)
    assert names is None and problem == "the root pom has no groupId" and source == "root pom"
    assert cv.read_root_pom(ws.root) == (None, "the root pom has no groupId")
    ws2 = _tree_ws(tmp_path / "two", {"pom.xml": _pom("com.example.root", "root-app", ("APP",)),
                                      "APP/pom.xml": APP_ALONE})
    assert cv.read_names(ws2) == (cv.PomNames("com.example.root", "root-app"), "", "root pom")


def test_names_are_never_taken_from_a_generated_aggregator(cfg, tmp_path, pipeline):
    """The conversion runs before intake writes a root pom: no `com.example` / `app` fallback name reaches it."""
    fake = pipeline()
    ws = _tree_ws(tmp_path, {"APP/pom.xml": _pom("org.sample.web", "web-app", ("WEB",)),
                             "APP/WEB/pom.xml": _pom("org.sample.web", "web")})
    _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    opts = fake.calls[0][3]
    assert opts.group_id == "org.sample.web" and opts.source_name == "web-app"


# ---------------------------------------------------------------- part 2: no aggregator after a rootless conversion


def test_no_aggregator_is_generated_after_a_rootless_conversion(cfg, tmp_path, pipeline):
    pipeline(_forced_result(), convertible=(False, 0))
    ws = _rootless(tmp_path)
    orch = _orch(cfg, ws)
    report = orch.run(stop_after=Phase.INTAKE, framework_mode="convert")
    assert cv.FLAG_CONVERTED in report.flags
    assert "aggregator-generated" not in report.flags and not _events(ws, "aggregator_generated")
    assert orch._generated_root is None
    assert (ws.root / "pom.xml").read_text(encoding="utf-8") == GENERATED["pom.xml"]
    assert _subjects(ws)[:2] == ["sbmig: as-is snapshot", cv.CONVERT_COMMIT]


def test_the_chosen_state_is_reset_per_run(cfg, tmp_path, pipeline):
    pipeline(convertible=(False, 0))
    ws = _ws(tmp_path)
    orch = _orch(cfg, ws)
    with orch._run_guard(False, framework_mode="convert"):
        assert orch._framework_mode_chosen is True
    with orch._run_guard(False):
        assert orch._framework_mode_chosen is False


# ---------------------------------------------------------------- the real pipeline (part 1 of another implementer)


def test_real_pipeline_converts_a_rootless_tree_without_framework_files(cfg, tmp_path):
    """No stub: `sbmig.fwconvert.pipeline` honours `ConvertOptions.force` on a tree with no service XML and no SQL
    file, and the names come from `APP/pom.xml`."""
    files = {"APP/pom.xml": APP_AGG, "APP/WEB/pom.xml": APP_WEB,
             "APP/WEB/src/main/java/com/example/shop/web/HelloController.java":
                 "package com.example.shop.web;\n\npublic class HelloController {\n    public String hi() { "
                 "return \"hi\"; }\n}\n",
             "APP/WEB/src/main/webapp/index.jsp": "<html><body>hi</body></html>\n"}
    src = tmp_path / "src" / "shop-real"
    for rel, text in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-real")
    orch = _orch(cfg, ws)
    orch._convert_version_lookup = lambda: None                    # no network
    report = orch.run(stop_after=Phase.INTAKE, framework_mode="convert")
    assert not any(f.startswith("aborted") for f in report.flags), (report.flags, _events(ws, "abort"))
    assert cv.FLAG_CONVERTED in report.flags and cv.FLAG_FORCED in report.flags
    assert report.conversion.forced is True and report.conversion.names_from == "top pom APP/pom.xml"
    assert report.conversion.package.startswith("com.example.shop")
    assert (ws.root / "pom.xml").is_file() and "aggregator-generated" not in report.flags


# ---------------------------------------------------------------- dry run: a forced tree with nothing to carry


def _with_check(fn):
    """Adds `nothing_to_carry` to the faked pipeline module the `pipeline` fixture installed."""
    import sys
    sys.modules["sbmig.fwconvert.pipeline"].nothing_to_carry = fn


def test_dry_run_of_a_tree_with_nothing_to_carry_ends_as_the_real_run(cfg, tmp_path, pipeline):
    fake = pipeline(ConvertResult(converted=False), convertible=(False, 0))
    asked: list = []
    _with_check(lambda root, rules: asked.append((root, rules)) or True)
    ws = _ws(tmp_path)
    before = _tree(ws.root)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE, dry_run=True, framework_mode="convert")
    assert fake.calls == [] and _asis_kept(ws, before) and asked and asked[0][0] == ws.root
    evs = _events(ws, "framework_convert_skipped")
    assert len(evs) == 1 and evs[0]["reason"] == cv.SKIP_NO_CARRY
    assert evs[0]["chosen"] is True and evs[0]["policy"] is True
    assert report.manual_followups[0] == cv.chosen_skipped_line(cv.SKIP_NO_CARRY)

    # the real run of the same tree writes the same event fields and the same line
    ws2 = _ws(tmp_path / "real")
    report2 = _orch(cfg, ws2).run(stop_after=Phase.INTAKE, framework_mode="convert")
    ev2 = _events(ws2, "framework_convert_skipped")[0]
    assert {k: ev2[k] for k in ("reason", "chosen", "policy")} == {k: evs[0][k] for k in ("reason", "chosen", "policy")}
    assert report2.manual_followups[0] == report.manual_followups[0]


def test_dry_run_of_a_forced_tree_with_something_to_carry_keeps_the_dry_run_event(cfg, tmp_path, pipeline):
    pipeline(convertible=(False, 0))
    _with_check(lambda root, rules: False)
    ws = _ws(tmp_path)
    _orch(cfg, ws).run(stop_after=Phase.INTAKE, dry_run=True, framework_mode="convert")
    ev = _events(ws, "framework_convert_skipped")
    assert len(ev) == 1 and ev[0]["reason"] == cv.SKIP_DRY_RUN and ev[0]["forced"] is True


@pytest.mark.parametrize("variant", ["absent", "raises", "not-a-bool"])
def test_dry_run_without_a_usable_check_keeps_the_dry_run_event(cfg, tmp_path, pipeline, variant):
    pipeline(convertible=(False, 0))
    if variant == "raises":
        def boom(root, rules):
            raise RuntimeError("x")
        _with_check(boom)
    elif variant == "not-a-bool":
        _with_check(lambda root, rules: "yes")
    ws = _ws(tmp_path)
    _orch(cfg, ws).run(stop_after=Phase.INTAKE, dry_run=True, framework_mode="convert")
    ev = _events(ws, "framework_convert_skipped")
    assert len(ev) == 1 and ev[0]["reason"] == cv.SKIP_DRY_RUN and ev[0]["forced"] is True


def test_dry_run_of_an_unforced_tree_never_asks(cfg, tmp_path, pipeline):
    pipeline()                                                      # convertible: force stays False

    def no(root, rules):
        raise AssertionError("asked for a convertible tree")
    _with_check(no)
    ws = _ws(tmp_path)
    _orch(cfg, ws).run(stop_after=Phase.INTAKE, dry_run=True, framework_mode="convert")
    ev = _events(ws, "framework_convert_skipped")
    assert ev[0]["reason"] == cv.SKIP_DRY_RUN and ev[0]["forced"] is False


def test_a_real_run_never_asks_the_check(cfg, tmp_path, pipeline):
    pipeline(ConvertResult(converted=False), convertible=(False, 0))

    def no(root, rules):
        raise AssertionError("a real run asks the pipeline only through convert_project")
    _with_check(no)
    ws = _ws(tmp_path)
    _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    ev = _events(ws, "framework_convert_skipped")
    assert len(ev) == 1 and ev[0]["reason"] == cv.SKIP_NO_CARRY


def _real_pipeline_has_check() -> bool:
    import importlib
    return callable(getattr(importlib.import_module("sbmig.fwconvert.pipeline"), "nothing_to_carry", None))


@pytest.mark.skipif(not _real_pipeline_has_check(), reason="sbmig.fwconvert.pipeline.nothing_to_carry not there yet")
def test_real_pipeline_dry_run_and_real_run_agree_on_nothing_to_carry(cfg, tmp_path):
    """No stub: a rootless tree with poms only (no Java source, no page), chosen, carry on."""
    def make(base: Path) -> Workspace:
        src = base / "src" / "empty-app"
        for rel, text in {"APP/pom.xml": APP_AGG, "APP/WEB/pom.xml": APP_WEB, "DB/README.txt": "x\n"}.items():
            p = src / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        return Workspace.from_input(src, base / "out", run_id="t-empty")

    events = []
    for dry in (True, False):
        ws = make(tmp_path / ("dry" if dry else "real"))
        orch = _orch(cfg, ws)
        orch._convert_version_lookup = lambda: None
        report = orch.run(stop_after=Phase.INTAKE, dry_run=dry, framework_mode="convert")
        # a skipped run goes on, and intake generates the root aggregator for the rootless tree
        assert not_converted(report) and "aggregator-generated" in report.flags, report.flags
        assert cv.CONVERT_COMMIT not in _subjects(ws)
        ev = _events(ws, "framework_convert_skipped")
        assert len(ev) == 1
        events.append((ev[0]["reason"], report.manual_followups[0]))
    assert events[0] == events[1] == (cv.SKIP_NO_CARRY, cv.chosen_skipped_line(cv.SKIP_NO_CARRY))


# ---------------------------------------------------------------- the backup words reach webxml_left.collect


def _recording_collect(monkeypatch, seen: list):
    from sbmig.fwconvert import webxml_left

    def collect(ws, skip_dirs=(), max_bytes=None, backup_words=None):
        seen.append({"skip_dirs": list(skip_dirs), "backup_words": backup_words})
        return webxml_left.unknown()
    monkeypatch.setattr(webxml_left, "collect", collect)


def test_collect_gets_the_backup_words_of_the_run_rules(cfg, tmp_path, pipeline, monkeypatch):
    from sbmig.fwconvert.naming import backup_words
    cfg.convert.rules = {"files": {"backup_words": ["old", "attic"]}}
    fake = pipeline()
    seen: list = []
    _recording_collect(monkeypatch, seen)
    ws = _ws(tmp_path)
    _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    assert len(seen) == 1 and "attic" in seen[0]["backup_words"]
    assert seen[0]["backup_words"] == backup_words(fake.calls[0][2])


def test_collect_gets_the_built_in_words_without_an_overlay(cfg, tmp_path, pipeline, monkeypatch):
    from sbmig.fwconvert.naming import BACKUP_WORDS
    pipeline()
    seen: list = []
    _recording_collect(monkeypatch, seen)
    _orch(cfg, _ws(tmp_path)).run(stop_after=Phase.INTAKE, framework_mode="convert")
    assert seen[0]["backup_words"] == list(BACKUP_WORDS)


def test_unreadable_words_still_collect(cfg, tmp_path, pipeline, monkeypatch):
    from sbmig.fwconvert import naming
    pipeline()
    seen: list = []
    _recording_collect(monkeypatch, seen)

    def boom(rules):
        raise RuntimeError("words")
    monkeypatch.setattr(naming, "backup_words", boom)
    report = _orch(cfg, _ws(tmp_path)).run(stop_after=Phase.INTAKE, framework_mode="convert")
    assert len(seen) == 1 and seen[0]["backup_words"] is None and cv.FLAG_CONVERTED in report.flags


WEB_XML = ('<?xml version="1.0"?><web-app xmlns="https://jakarta.ee/xml/ns/jakartaee" version="6.0">'
           "<filter><filter-name>{name}</filter-name><filter-class>com.example.{name}</filter-class></filter>"
           "</web-app>\n")


def test_real_collect_reads_the_loose_web_xml_and_not_its_backup(cfg, tmp_path, pipeline):
    pipeline()
    ws = _tree_ws(tmp_path, {"APP/pom.xml": APP_AGG, "APP/WEB/pom.xml": APP_WEB,
                             "DEV/config/web/web.xml": WEB_XML.format(name="LiveFilter"),
                             "DEV/config_old/web/web.xml": WEB_XML.format(name="OldFilter")})
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="convert")
    rows = report.conversion.web_xml
    assert rows, report.conversion
    text = repr(rows)
    assert "DEV/config/web/web.xml" in text and "config_old" not in text and "OldFilter" not in text
