"""v2.1z-eo P2-R4: the remediation's boundary check ignores an unreadable pom the build never reads.

"Never reads": starting at the build roots (the build targets, else the top pom) and following the readable poms'
main and profile `<modules>` and the in-tree parent of every reached pom, the pom is not reached; a `${` in a
reference, a root that is no pom of the project, a readable pom whose links cannot be read = doubt (today's refusal).
A skipped pom the build reads refuses exactly as today."""
from __future__ import annotations

import types
from pathlib import Path
from typing import Any

import pytest

from sbmig.core.config import RemediationConfig
from sbmig.remediations import i18n, intake
from sbmig.remediations.models import BoundaryFinding

BODY = ("<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId>"
        "<artifactId>example-batch</artifactId><version>1</version></project>")
SHAPES = {
    "ampersand": ('<?xml version="1.0" encoding="UTF-8"?>\n<project><modelVersion>4.0.0</modelVersion>'
                  "<artifactId>example-batch</artifactId><description>batch & jobs</description></project>\n"),
    "comment": f"<!--\n{BODY}\n-->\n",
    "comment-with-declaration": f'<?xml version="1.0" encoding="UTF-8"?>\n<!--\n{BODY}\n-->\n',
    "zero-byte": "",
}
NOTE_KO = "빌드가 읽지 않는 pom입니다. 빌드 대상에서 모듈이나 부모로 닿지 않아 점검에서 빼고 파일은 그대로 두었습니다."


def cfg(**kw):
    return types.SimpleNamespace(remediation=RemediationConfig(**kw))


def pom(aid: str, modules: tuple[str, ...] = (), parent_rel: str | None = "absent", extra: str = "") -> str:
    par = ""
    if parent_rel != "absent":
        par = ("<parent><groupId>com.example</groupId><artifactId>example-app</artifactId><version>1</version>"
               + (f"<relativePath>{parent_rel}</relativePath>" if parent_rel is not None else "") + "</parent>")
    mods = "<modules>" + "".join(f"<module>{m}</module>" for m in modules) + "</modules>" if modules else ""
    return (f"<project><modelVersion>4.0.0</modelVersion>{par}<groupId>com.example</groupId>"
            f"<artifactId>{aid}</artifactId><version>1</version>{mods}{extra}</project>")


def _project(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def _company(root: Path, batch: str, app_modules: tuple[str, ...] = ("WEB",), web_parent: str | None = None,
             app_extra: str = "", **more: str) -> Path:
    return _project(root, {"APP/pom.xml": pom("example-app", app_modules, extra=app_extra),
                           "APP/WEB/pom.xml": pom("example-web", parent_rel=web_parent),
                           "APP/BATCH/pom.xml": batch, **more})


def _batch(findings: list[BoundaryFinding]) -> BoundaryFinding:
    [f] = [f for f in findings if f.path == "APP/BATCH/pom.xml"]
    assert f.code == "unparsable_pom"
    return f


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_an_unreadable_pom_the_build_never_reads_is_ignored_and_named(tmp_path, shape):
    proj = _company(tmp_path, SHAPES[shape])
    f = _batch(intake.check_boundary(proj, cfg(), [], targets=["APP"]))
    assert f.action == "ignore" and f.detail.endswith("; " + intake.UNREAD_POM_NOTE)
    assert NOTE_KO in i18n.ko_display(f.detail)
    assert (proj / "APP/BATCH/pom.xml").read_text(encoding="utf-8") == SHAPES[shape]     # byte for byte


def test_the_note_verbatim():
    assert intake.UNREAD_POM_NOTE == ("not read by the build: no build root reaches it as a module or as a parent, so "
                                      "it is ignored and left as it is")
    ko, raw = i18n.split_known("not well-formed XML (line 1); " + intake.UNREAD_POM_NOTE)
    assert raw == [] and ko == ["XML 문법 오류(줄 1).", NOTE_KO]


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_a_listed_unreadable_pom_refuses_as_today(tmp_path, shape):
    proj = _company(tmp_path, SHAPES[shape], app_modules=("WEB", "BATCH"))
    f = _batch(intake.check_boundary(proj, cfg(), [], targets=["APP"]))
    assert f.action == "refuse" and intake.UNREAD_POM_NOTE not in f.detail


def test_a_profile_module_is_read(tmp_path):
    proj = _company(tmp_path, SHAPES["comment"],
                    app_extra="<profiles><profile><id>b</id><modules><module>BATCH</module></modules></profile>"
                              "</profiles>")
    assert _batch(intake.check_boundary(proj, cfg(), [], targets=["APP"])).action == "refuse"


@pytest.mark.parametrize("rel,action", [("../BATCH", "refuse"), ("../BATCH/pom.xml", "refuse"), ("", "ignore"),
                                        ("${p}/pom.xml", "refuse")])
def test_the_parent_of_a_reached_pom_is_read(tmp_path, rel, action):
    proj = _company(tmp_path, SHAPES["ampersand"], web_parent=rel)
    assert _batch(intake.check_boundary(proj, cfg(), [], targets=["APP"])).action == action


def test_the_default_parent_path_is_followed(tmp_path):
    """APP/BATCH/job is a module of APP whose default parent `../pom.xml` is the unreadable BATCH pom."""
    proj = _company(tmp_path, SHAPES["zero-byte"], app_modules=("WEB", "BATCH/job"),
                    **{"APP/BATCH/job/pom.xml": pom("example-job", parent_rel=None)})
    assert _batch(intake.check_boundary(proj, cfg(), [], targets=["APP"])).action == "refuse"


def test_the_parent_of_a_pom_nothing_reaches_does_not_count(tmp_path):
    proj = _company(tmp_path, SHAPES["comment"], **{"APP/OLD/pom.xml": pom("example-old", parent_rel="../BATCH")})
    assert _batch(intake.check_boundary(proj, cfg(), [], targets=["APP"])).action == "ignore"


def test_an_unresolved_module_entry_is_doubt(tmp_path):
    proj = _company(tmp_path, SHAPES["comment"], app_modules=("WEB", "${more}"))
    assert _batch(intake.check_boundary(proj, cfg(), [], targets=["APP"])).action == "refuse"


def test_without_targets_the_top_pom_is_the_root(tmp_path):
    proj = _company(tmp_path, SHAPES["comment"], **{"pom.xml": pom("example-root", ("APP",))})
    assert _batch(intake.check_boundary(proj, cfg(), [])).action == "ignore"


def test_without_targets_and_without_a_top_pom_it_refuses(tmp_path):
    proj = _company(tmp_path, SHAPES["comment"])
    assert _batch(intake.check_boundary(proj, cfg(), [])).action == "refuse"


@pytest.mark.parametrize("targets", [["NOPE"], ["APP/BATCH"]])
def test_a_root_that_is_missing_or_unreadable_refuses(tmp_path, targets):
    proj = _company(tmp_path, SHAPES["comment"])
    assert _batch(intake.check_boundary(proj, cfg(), [], targets=targets)).action == "refuse"


def test_a_tree_where_every_pom_parses_is_unchanged(tmp_path):
    proj = _company(tmp_path, pom("example-batch"))
    assert intake.check_boundary(proj, cfg(), [], targets=["APP"]) == []
    assert intake.check_boundary(proj, cfg(), []) == []


# ---------------------------------------------------------------------------- the graph passes the targets
def test_the_graph_passes_the_build_targets_and_the_report_names_the_pom(tmp_path):
    from sbmig.remediations import graph

    from .fakes import FakeIntakeFns, Recorder, make_cfg, make_components, make_run

    class TargetsIntake(FakeIntakeFns):
        def __init__(self) -> None:
            super().__init__()
            self.seen: list[Any] = []

        def check_boundary(self, project: Path, cfg: Any, allowed_hosts: list[str],
                           targets: list[str] | None = None) -> list[BoundaryFinding]:
            self.seen.append(targets)
            return [BoundaryFinding(code="unparsable_pom", path="APP/BATCH/pom.xml", action="ignore",
                                    detail="not well-formed XML (line 3); " + intake.UNREAD_POM_NOTE)]

    state, paths = make_run(tmp_path)
    state.build_targets = ["APP"]
    rec = Recorder()
    fns = TargetsIntake()
    graph.run_remediation(state, paths, make_cfg(), make_components(intake=fns), save=rec.save,
                          journal=rec.journal, stop=rec.stop)
    assert fns.seen == [["APP"]]
    md = paths.report_md.read_text(encoding="utf-8")
    assert f"- `APP/BATCH/pom.xml` — 읽을 수 없는 pom: 기록만 함 — XML 문법 오류(줄 3). {NOTE_KO}" in md
    assert "pom 파일을 읽지 못해 작업을 중단했습니다" not in md


# ---------------------------------------------------------------------------- review D1: case
@pytest.mark.parametrize("how", ["main", "profile", "parent"])
def test_a_reference_spelled_in_another_case_reaches_the_pom(tmp_path, how):
    """Maven on a case-insensitive file system reads `<module>batch</module>` as APP/BATCH: it refuses as before."""
    if how == "main":
        proj = _company(tmp_path, SHAPES["comment"], app_modules=("WEB", "batch"))
    elif how == "profile":
        proj = _company(tmp_path, SHAPES["comment"],
                        app_extra="<profiles><profile><id>b</id><modules><module>Batch</module></modules></profile>"
                                  "</profiles>")
    else:
        proj = _company(tmp_path, SHAPES["comment"], web_parent="../batch")
    f = _batch(intake.check_boundary(proj, cfg(), [], targets=["APP"]))
    assert f.action == "refuse" and intake.UNREAD_POM_NOTE not in f.detail
