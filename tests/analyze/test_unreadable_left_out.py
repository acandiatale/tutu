"""v2.1z-eo parts 2 and 3 (analyze side).

Part 2: a pom.xml `parse_poms` cannot read that no parsed pom lists as a module (main or profile) or names as its
in-tree parent is not part of the run: `parse_poms` gives no "pom skipped" warning for it, `unreadable_left_out`
names it, and rule Z1 of the pom-only leave-out no longer counts it. Part 3: the stray-copy rule never calls a pom a
copy of a pom under its own folder, and a folder is hidden only when every pom under it was named a copy."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.analyze import pom_only as po
from sbmig.analyze.aggregator import plan_aggregator, pom_only_left_out
from sbmig.analyze.analyzer import PathView
from sbmig.analyze.pom_parser import (
    StrayPom,
    copies_hiding_only_copies,
    find_stray_pom_copies,
    parse_poms,
    stray_pom_copies,
    unreadable_left_out,
)

from .helpers import pom

BODY = ("<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId>"
        "<artifactId>example-batch</artifactId><version>1</version></project>")
# P2-R5: every shape the rules are tested with
SHAPES = {
    "ampersand": ('<?xml version="1.0" encoding="UTF-8"?>\n<project><modelVersion>4.0.0</modelVersion>'
                  "<artifactId>example-batch</artifactId><description>batch & jobs</description></project>\n"),
    "comment": f"<!--\n{BODY}\n-->\n",
    "comment-with-declaration": f'<?xml version="1.0" encoding="UTF-8"?>\n<!--\n{BODY}\n-->\n',
    "zero-byte": "",
}
WEB_SRC = {"APP/WEB/src/main/java/com/example/web/Hello.java": "package com.example.web;\npublic class Hello {}\n"}


def _write(root: Path, files: dict[str, str]) -> PathView:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return PathView(root)


def _company(root: Path, batch: str | None, app_modules: tuple[str, ...] = ("WEB",), app_extra: str = "") -> PathView:
    """APP/pom.xml aggregating WEB (the company shape without a root pom), plus APP/BATCH/pom.xml when given."""
    app = pom("example-app", group="com.example", packaging="pom", modules=app_modules)
    if app_extra:
        app = app.replace("</project>", app_extra + "</project>")
    files = {"APP/pom.xml": app,
             "APP/WEB/pom.xml": pom("example-web", group=None, packaging="war",
                                    parent=("com.example", "example-app", "1.0.0")), **WEB_SRC}
    if batch is not None:
        files["APP/BATCH/pom.xml"] = batch
    return _write(root, files)


def _skips(warnings: list[str]) -> list[str]:
    return [w for w in warnings if w.startswith("pom skipped")]


# ---------------------------------------------------------------------------------------- P2-R1: not in the run
@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_an_unreadable_pom_nothing_reaches_is_left_out_without_a_warning(tmp_path, shape):
    ws = _company(tmp_path, SHAPES[shape])
    poms, warnings = parse_poms(ws)
    assert sorted(p.path for p in poms) == ["APP/WEB/pom.xml", "APP/pom.xml"]
    assert _skips(warnings) == [] and not po.parser_skipped(warnings)
    assert unreadable_left_out(ws) == ["APP/BATCH/pom.xml"]
    assert (tmp_path / "APP/BATCH/pom.xml").read_text(encoding="utf-8") == SHAPES[shape]   # never touched


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_the_plan_is_the_plan_of_the_tree_without_it(tmp_path, shape):
    with_it = plan_aggregator(_company(tmp_path / "a", SHAPES[shape]))
    without = plan_aggregator(_company(tmp_path / "b", None))
    assert with_it is not None and without is not None
    assert (with_it.modules, with_it.reason, with_it.excluded, with_it.pom_only) == \
        (without.modules, without.reason, without.excluded, without.pom_only)


def test_the_line_and_its_pattern():
    line = po.UNREADABLE_LINE.format(pom="APP/BATCH/pom.xml")
    assert line == ("APP/BATCH/pom.xml could not be read as XML: not part of this run (what it would build was neither "
                    "converted nor built; the file is left as it is)")
    m = po.POM_ONLY_LINE_RE.match(line)
    assert m and m.group("pom") == "APP/BATCH/pom.xml" and m.group("unread") == "" and not m.group("conv")
    assert po.UNREADABLE_FLAG == "pom-unreadable-left-out" and po.UNREADABLE_EVENT == "pom_unreadable_left_out"
    assert po.POM_ONLY_LINE_RE.match(po.POM_ONLY_LINE.format(pom="x/pom.xml")).group("unread") is None


def test_the_korean_sentence():
    from sbmig.report.i18n import tr_line
    assert tr_line("ko", po.UNREADABLE_LINE.format(pom="APP/BATCH/pom.xml")) == (
        "`APP/BATCH/pom.xml`: 이 pom 파일은 XML로 읽을 수 없고 어느 pom도 모듈이나 부모로 가리키지 않아 이번 실행에 "
        "넣지 않았습니다. 이 pom이 빌드하던 소스가 있다면 변환하거나 빌드하지 않았습니다. 파일은 그대로 두었습니다.")


# ---------------------------------------------------------------------------------------- in the run: as today
@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_a_listed_unreadable_pom_keeps_todays_warning(tmp_path, shape):
    ws = _company(tmp_path, SHAPES[shape], app_modules=("WEB", "BATCH"))
    _poms, warnings = parse_poms(ws)
    assert len(_skips(warnings)) == 1 and "APP/BATCH/pom.xml" in _skips(warnings)[0]
    assert unreadable_left_out(ws) == []


def test_a_pom_listed_only_in_a_profile_is_in_the_run(tmp_path):
    ws = _company(tmp_path, SHAPES["ampersand"],
                  app_extra="<profiles><profile><id>batch</id><modules><module>BATCH</module></modules>"
                            "</profile></profiles>")
    assert len(_skips(parse_poms(ws)[1])) == 1 and unreadable_left_out(ws) == []


@pytest.mark.parametrize("rel,in_run", [(None, True), ("../BATCH", True), ("../BATCH/pom.xml", True), ("", False),
                                        ("../pom.xml", False), ("${batch.dir}/pom.xml", True)])
def test_a_pom_named_as_parent_is_in_the_run(tmp_path, rel, in_run):
    """APP/BATCH/job/pom.xml names `../pom.xml` (the default) as parent; APP/X names `../BATCH`; empty = repository."""
    ws = _company(tmp_path, SHAPES["comment"])
    child = "APP/BATCH/job/pom.xml" if rel is None else "APP/X/pom.xml"
    _write(tmp_path, {child: pom("example-job", parent=("com.example", "example-batch", "1"), relative_path=rel)})
    assert (unreadable_left_out(ws) == []) is in_run
    assert bool(_skips(parse_poms(ws)[1])) is in_run


def test_a_module_entry_with_an_unresolved_property_is_doubt(tmp_path):
    ws = _company(tmp_path, SHAPES["zero-byte"], app_modules=("WEB", "${extra.module}"))
    assert unreadable_left_out(ws) == [] and len(_skips(parse_poms(ws)[1])) == 1


def test_the_root_pom_is_always_in_the_run(tmp_path):
    ws = _write(tmp_path, {"pom.xml": SHAPES["comment"], "APP/pom.xml": pom("example-app")})
    assert unreadable_left_out(ws) == [] and len(_skips(parse_poms(ws)[1])) == 1


def test_a_tree_where_no_pom_parses_is_as_today(tmp_path):
    ws = _write(tmp_path, {"APP/BATCH/pom.xml": SHAPES["ampersand"]})
    assert unreadable_left_out(ws) == [] and len(_skips(parse_poms(ws)[1])) == 1


def test_a_tree_where_every_pom_parses_is_unchanged(tmp_path):
    ws = _company(tmp_path, pom("example-batch", group="com.example"))
    poms, warnings = parse_poms(ws)
    assert warnings == [] and unreadable_left_out(ws) == []
    assert sorted(p.path for p in poms) == ["APP/BATCH/pom.xml", "APP/WEB/pom.xml", "APP/pom.xml"]


# ---------------------------------------------------------------------------------------- P2-R3: rule Z1
def _tree_a(root: Path, **more: str) -> PathView:
    from .test_pom_only import tree_a
    return tree_a(root, **more)


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_z1_a_skipped_pom_outside_the_run_does_not_switch_the_leave_out_off(tmp_path, shape):
    ok = _tree_a(tmp_path / "ok")
    bad = _tree_a(tmp_path / "bad", **{"DEV/old/pom.xml": SHAPES[shape]})
    assert pom_only_left_out(ok) == pom_only_left_out(bad) == ["APP/BATCH/pom.xml"]
    p_ok, p_bad = plan_aggregator(ok), plan_aggregator(bad)
    assert p_ok is not None and p_bad is not None
    assert (p_bad.modules, p_bad.reason, p_bad.pom_only) == (p_ok.modules, p_ok.reason, p_ok.pom_only)
    assert unreadable_left_out(bad) == ["DEV/old/pom.xml"]


# ---------------------------------------------------------------------------------------- P3: stray copies
def _app_web(root: Path, v_app: str, v_web: str) -> PathView:
    """The probe's smallest tree: APP aggregates WEB and both have the coordinates g:app."""
    return _write(root, {
        "APP/pom.xml": pom("app", group="g", version=v_app, packaging="pom", modules=("WEB",)),
        "APP/WEB/pom.xml": pom("app", group="g", version=v_web, packaging="jar")})


@pytest.mark.parametrize("v_web", ["1", "2"])
def test_a_pom_is_never_a_copy_of_a_pom_under_its_own_folder(tmp_path, v_web):
    ws = _app_web(tmp_path, "1", v_web)
    assert find_stray_pom_copies(ws) == []
    poms, warnings = parse_poms(ws)
    assert sorted(p.path for p in poms) == ["APP/WEB/pom.xml", "APP/pom.xml"] and warnings == []
    plan = plan_aggregator(ws)
    assert plan is not None and plan.modules == ["APP"]


def test_reachable_only_through_the_candidate_is_not_reachable(tmp_path):
    """APP/pom.xml lists ../DEV and has DEV's coordinates: DEV is reached only through APP, so APP is no copy."""
    ws = _write(tmp_path, {"APP/pom.xml": pom("dev", group="g", packaging="pom", modules=("../DEV",)),
                           "DEV/pom.xml": pom("dev", group="g", packaging="war")})
    assert find_stray_pom_copies(ws) == []


def test_a_folder_holding_a_pom_that_is_no_copy_is_not_hidden(tmp_path):
    ws = _write(tmp_path, {"pom.xml": pom("root", packaging="pom", modules=("boot",)),
                           "boot/pom.xml": pom("app-boot"),
                           "backup/pom.xml": pom("app-boot"),
                           "backup/tools/pom.xml": pom("app-tools")})
    assert find_stray_pom_copies(ws) == []
    assert "backup/pom.xml" in [p.path for p in parse_poms(ws)[0]]


def test_a_folder_of_copies_only_is_still_hidden(tmp_path):
    ws = _write(tmp_path, {"pom.xml": pom("root", packaging="pom", modules=("boot", "tools")),
                           "boot/pom.xml": pom("app-boot"), "tools/pom.xml": pom("app-tools"),
                           "backup/pom.xml": pom("app-boot"), "backup/tools/pom.xml": pom("app-tools")})
    assert sorted((s.path, s.duplicate_of) for s in find_stray_pom_copies(ws)) == [
        ("backup/pom.xml", "boot/pom.xml"), ("backup/tools/pom.xml", "tools/pom.xml")]


def test_the_folder_guard_counts_poms_the_parser_skipped_and_repeats():
    a = StrayPom(path="x/pom.xml", duplicate_of="b/pom.xml", coordinates="g:b", nested=False)
    b = StrayPom(path="x/y/pom.xml", duplicate_of="c/pom.xml", coordinates="g:c", nested=False)
    assert copies_hiding_only_copies([a, b], ["x/pom.xml", "x/y/pom.xml"]) == [a, b]
    assert copies_hiding_only_copies([a, b], ["x/pom.xml", "x/y/pom.xml", "x/y/z/pom.xml"]) == []
    assert copies_hiding_only_copies([a], ["x/pom.xml", "x/y/pom.xml"]) == []


def test_the_rule_on_raw_poms_keeps_the_boot_bin_copy():
    from sbmig.analyze.pom_parser import parse_pom_text
    raws = [parse_pom_text(pom("app", packaging="pom", modules=("boot",)), "pom.xml"),
            parse_pom_text(pom("app-boot"), "boot/pom.xml"),
            parse_pom_text(pom("app-boot"), "boot/bin/pom.xml")]
    [s] = stray_pom_copies(raws, ["pom.xml", "boot/pom.xml", "boot/bin/pom.xml"])
    assert (s.path, s.duplicate_of, s.nested) == ("boot/bin/pom.xml", "boot/pom.xml", True)


# ---------------------------------------------------------------------------------------- the company's APP / APP/EAR
def _app_ear(root: Path, profile: bool, v_ear: str) -> PathView:
    """APP aggregates WEB and EAR; EAR has APP's groupId:artifactId (company run: `APP/pom.xml (= APP/EAR/pom.xml)`)."""
    app = pom("app", group="g", version="1", packaging="pom", modules=("WEB",) if profile else ("WEB", "EAR"))
    if profile:
        app = app.replace("</project>", "<profiles><profile><id>ear</id><modules><module>EAR</module></modules>"
                                        "</profile></profiles></project>")
    return _write(root, {"APP/pom.xml": app, "APP/WEB/pom.xml": pom("app-web", group="g", version="1"),
                         "APP/EAR/pom.xml": pom("app", group="g", version=v_ear, packaging="ear")})


@pytest.mark.parametrize("profile", [False, True])
@pytest.mark.parametrize("v_ear", ["1", "2"])
def test_neither_the_aggregator_nor_its_ear_module_is_a_copy(tmp_path, profile, v_ear):
    ws = _app_ear(tmp_path, profile, v_ear)
    assert find_stray_pom_copies(ws) == []
    assert sorted(p.path for p in parse_poms(ws)[0]) == ["APP/EAR/pom.xml", "APP/WEB/pom.xml", "APP/pom.xml"]


def test_a_nested_copy_a_profile_does_not_list_is_still_a_copy(tmp_path):
    ws = _write(tmp_path, {"pom.xml": pom("root", packaging="pom", modules=("boot",)) .replace(
        "</project>", "<profiles><profile><id>x</id><modules><module>other</module></modules></profile></profiles>"
                      "</project>"),
        "boot/pom.xml": pom("app-boot"), "boot/bin/pom.xml": pom("app-boot"), "other/pom.xml": pom("app-other")})
    assert [s.path for s in find_stray_pom_copies(ws)] == ["boot/bin/pom.xml"]


# ---------------------------------------------------------------------------------------- PM decision on P3-R2
def _backup_aggregator(root: Path, **more: str) -> PathView:
    """`backup/` copies the aggregator `app` with its module `core` and holds `extra`, a module that only the copy
    lists and that has no other original."""
    files = {"pom.xml": pom("root", packaging="pom", modules=("app",)),
             "app/pom.xml": pom("app-agg", packaging="pom", modules=("core",)),
             "app/core/pom.xml": pom("app-core"),
             "backup/pom.xml": pom("app-agg", packaging="pom", modules=("core", "extra")),
             "backup/core/pom.xml": pom("app-core"),
             "backup/extra/pom.xml": pom("app-extra")}
    files.update(more)
    return _write(root, files)


def test_a_backup_aggregator_with_a_module_of_its_own_stays_hidden(tmp_path):
    ws = _backup_aggregator(tmp_path)
    assert [(s.path, s.duplicate_of) for s in find_stray_pom_copies(ws)] == [("backup/pom.xml", "app/pom.xml")]
    poms, warnings = parse_poms(ws)
    assert "backup/pom.xml" not in [p.path for p in poms]
    assert [w for w in warnings if w.startswith("pom ignored (stray copy)")]


def test_a_skipped_pom_only_the_copy_lists_is_part_of_the_copy(tmp_path):
    ws = _backup_aggregator(tmp_path, **{"backup/extra/pom.xml": SHAPES["comment"]})
    assert [s.path for s in find_stray_pom_copies(ws)] == ["backup/pom.xml"]


def test_a_copy_folder_holding_a_pom_listed_from_outside_is_not_hidden(tmp_path):
    ws = _write(tmp_path, {"pom.xml": pom("root", packaging="pom", modules=("boot", "backup/tools")),
                           "boot/pom.xml": pom("app-boot"),
                           "backup/pom.xml": pom("app-boot"),
                           "backup/tools/pom.xml": pom("app-tools")})
    assert find_stray_pom_copies(ws) == []
    assert "backup/pom.xml" in [p.path for p in parse_poms(ws)[0]]


def test_a_copy_folder_holding_a_parent_named_from_outside_is_not_hidden(tmp_path):
    ws = _write(tmp_path, {"pom.xml": pom("root", packaging="pom", modules=("boot", "svc")),
                           "boot/pom.xml": pom("app-boot"),
                           "backup/pom.xml": pom("app-boot"),
                           "backup/parent/pom.xml": pom("app-parent", packaging="pom"),
                           "svc/pom.xml": pom("app-svc", parent=("com.acme", "app-parent", "1.0.0"),
                                              relative_path="../backup/parent")})
    assert find_stray_pom_copies(ws) == []


def test_a_skipped_pom_listed_from_outside_keeps_the_folder_visible(tmp_path):
    ws = _write(tmp_path, {"pom.xml": pom("root", packaging="pom", modules=("boot", "backup/tools")),
                           "boot/pom.xml": pom("app-boot"), "backup/pom.xml": pom("app-boot"),
                           "backup/tools/pom.xml": SHAPES["ampersand"]})
    assert find_stray_pom_copies(ws) == []


# ---------------------------------------------------------------------------------------- PM decision on E4
def _profile_ear(root: Path, v_ear: str | None, app_props: str = "") -> PathView:
    app = pom("app", group="g", version="1", packaging="pom", modules=("WEB",)).replace(
        "</project>", f"{app_props}<profiles><profile><id>ear</id><modules><module>EAR</module></modules></profile>"
                      "</profiles></project>")
    return _write(root, {"APP/pom.xml": app, "APP/WEB/pom.xml": pom("app-web", group="g", version="1"),
                         "APP/EAR/pom.xml": pom("app", group="g", version=v_ear, packaging="ear")})


def test_e3_a_profile_module_with_the_same_version_is_left_out_as_today(tmp_path):
    plan = plan_aggregator(_profile_ear(tmp_path, "1"))
    assert plan is not None and plan.modules == ["APP"] and plan.profile_modules == []
    assert plan.profile_skipped == [("APP/EAR/pom.xml", "same coordinates as APP/pom.xml")]


def test_e4_a_profile_module_with_another_version_is_built(tmp_path):
    plan = plan_aggregator(_profile_ear(tmp_path, "2"))
    assert plan is not None and plan.modules == ["APP", "APP/EAR"] and plan.profile_modules == ["APP/EAR"]
    assert plan.profile_skipped == [] and plan.set_aside == ["APP/pom.xml"]


@pytest.mark.parametrize("v_ear", ["${ear.version}", None])
def test_a_version_that_cannot_be_read_counts_as_equal(tmp_path, v_ear):
    """`${ear.version}` that nothing defines, or no version (and no parent): today's reading, left out."""
    plan = plan_aggregator(_profile_ear(tmp_path, v_ear))
    assert plan is not None and plan.profile_modules == []
    assert plan.profile_skipped == [("APP/EAR/pom.xml", "same coordinates as APP/pom.xml")]


def test_a_version_the_tree_resolves_is_compared(tmp_path):
    """EAR's `${ear.version}` comes from its in-tree parent APP (`<ear.version>2</ear.version>`): resolved, differs."""
    ws = _profile_ear(tmp_path, "${ear.version}", app_props="<properties><ear.version>2</ear.version></properties>")
    ear = pom("app", group="g", version="${ear.version}", packaging="ear", parent=("g", "app", "1"))
    (tmp_path / "APP/EAR/pom.xml").write_text(ear, encoding="utf-8")
    plan = plan_aggregator(ws)
    assert plan is not None and plan.profile_modules == ["APP/EAR"] and plan.profile_skipped == []


# ---------------------------------------------------------------------------------------- review D1: case
@pytest.mark.parametrize("how", ["main", "profile", "parent"])
def test_a_reference_spelled_in_another_case_names_the_skipped_pom(tmp_path, how):
    """Maven on a case-insensitive file system reads `<module>batch</module>` as APP/BATCH: doubt = in the run."""
    if how == "main":
        ws = _company(tmp_path, SHAPES["ampersand"], app_modules=("WEB", "batch"))
    elif how == "profile":
        ws = _company(tmp_path, SHAPES["ampersand"],
                      app_extra="<profiles><profile><id>b</id><modules><module>Batch</module></modules></profile>"
                                "</profiles>")
    else:
        ws = _company(tmp_path, SHAPES["ampersand"])
        _write(tmp_path, {"APP/X/pom.xml": pom("example-x", parent=("com.example", "example-batch", "1"),
                                               relative_path="../batch/pom.xml")})
    assert unreadable_left_out(ws) == []
    assert len(_skips(parse_poms(ws)[1])) == 1


def test_an_exact_case_reference_to_another_folder_still_leaves_it_out(tmp_path):
    ws = _company(tmp_path, SHAPES["ampersand"], app_modules=("WEB", "BATCH2"))
    assert unreadable_left_out(ws) == ["APP/BATCH/pom.xml"]
