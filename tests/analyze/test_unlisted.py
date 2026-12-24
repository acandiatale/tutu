"""v2.1z-fl part B: the poms a root pom.xml does not reach (`sbmig.analyze.unlisted`), and the line that names them."""
from __future__ import annotations

from pathlib import Path

from sbmig.analyze.analyzer import PathView
from sbmig.analyze.unlisted import unlisted_poms, unlisted_tops
from sbmig.loop.orchestrator import UNLISTED_LINE, capped_names


def _pom(aid: str, *, modules=(), parent: str = "", rel: str | None = None, profile=()) -> str:
    r = f"<relativePath>{rel}</relativePath>" if rel is not None else ""
    par = f"<parent><groupId>com.example</groupId><artifactId>{parent}</artifactId><version>1</version>{r}</parent>" \
        if parent else ""

    def mods(ms):
        return "<modules>" + "".join(f"<module>{m}</module>" for m in ms) + "</modules>" if ms else ""
    prof = f"<profiles><profile><id>p</id>{mods(profile)}</profile></profiles>" if profile else ""
    return (f'<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>{par}'
            f"<groupId>com.example</groupId><artifactId>{aid}</artifactId><version>1</version>"
            f"<packaging>{'pom' if modules or profile else 'jar'}</packaging>{mods(modules)}{prof}</project>")


def _tree(root: Path, files: dict[str, str]) -> PathView:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return PathView(root)


ROOT = {"pom.xml": _pom("root", modules=["web"]), "web/pom.xml": _pom("web", parent="root")}


def test_a_listed_module_is_not_named(tmp_path):
    assert unlisted_poms(_tree(tmp_path, ROOT)) == []


def test_an_unlisted_folder_with_a_pom_and_sources_is_named(tmp_path):
    ws = _tree(tmp_path, {**ROOT, "batch/pom.xml": _pom("batch"), "batch/src/main/java/Job.java": "class Job {}\n"})
    assert unlisted_poms(ws) == ["batch/pom.xml"] and unlisted_tops(ws) == [("batch/pom.xml", "")]


def test_only_the_top_of_an_unlisted_reactor_is_named(tmp_path):
    ws = _tree(tmp_path, {**ROOT, "ops/pom.xml": _pom("ops", modules=["a", "../b"]), "ops/a/pom.xml": _pom("a"),
                          "b/pom.xml": _pom("b")})
    assert unlisted_poms(ws) == ["ops/pom.xml"]


def test_a_parent_pom_of_a_listed_module_is_not_named(tmp_path):
    files = {"pom.xml": _pom("root", modules=["web"]), "base/pom.xml": _pom("base", parent="top", rel="../top/pom.xml"),
             "top/pom.xml": _pom("top")}
    assert unlisted_poms(_tree(tmp_path / "a", {
        **files, "web/pom.xml": _pom("web", parent="base", rel="../base/pom.xml")})) == []
    # found by its coordinates when the path names another place
    assert unlisted_poms(_tree(tmp_path / "b", {**files, "web/pom.xml": _pom("web", parent="base", rel="")})) == []


def test_a_module_only_a_profile_lists_is_not_named(tmp_path):
    ws = _tree(tmp_path, {**ROOT, "pom.xml": _pom("root", modules=["web"], profile=["batch"]),
                          "batch/pom.xml": _pom("batch")})
    assert unlisted_poms(ws) == []


def test_poms_that_are_no_modules_are_not_named(tmp_path):
    ws = _tree(tmp_path, {**ROOT, "web/src/test/resources/demo/pom.xml": _pom("demo"),
                          "web/target/classes/x/pom.xml": _pom("x")})
    assert unlisted_poms(ws) == []


def test_doubt_about_what_the_root_reaches_names_nothing(tmp_path):
    extra = {"batch/pom.xml": _pom("batch")}
    assert unlisted_poms(_tree(tmp_path / "expr", {**ROOT, **extra, "pom.xml": _pom("root", modules=["web", "${more}"])})) == []
    assert unlisted_poms(_tree(tmp_path / "bad", {**ROOT, **extra, "web/pom.xml": "<project>"})) == []
    # Windows and macOS read <module>batch</module> as the folder BATCH
    assert unlisted_poms(_tree(tmp_path / "case", {"pom.xml": _pom("root", modules=["batch"]),
                                                   "BATCH/pom.xml": _pom("batch")})) == []


def test_a_tree_without_a_root_pom_gives_nothing(tmp_path):
    assert unlisted_poms(_tree(tmp_path, {"APP/pom.xml": _pom("app"), "BATCH/pom.xml": _pom("batch")})) == []


def test_a_pom_nested_in_a_single_module_project_is_named_with_its_parent(tmp_path):
    ws = _tree(tmp_path, {"pom.xml": _pom("root"), "batch/pom.xml": _pom("batch", parent="root"),
                          "tools/pom.xml": _pom("tools", parent="root", rel="../batch/pom.xml")})
    assert unlisted_tops(ws) == [("batch/pom.xml", "pom.xml"), ("tools/pom.xml", "")]


def test_the_line_names_five_poms_and_counts_the_rest(tmp_path):
    ws = _tree(tmp_path, {**ROOT, **{f"b{i}/pom.xml": _pom(f"b{i}") for i in range(6)}})
    line = UNLISTED_LINE.format(poms=capped_names(unlisted_poms(ws)))
    assert "(b0/pom.xml, b1/pom.xml, b2/pom.xml, b3/pom.xml, b4/pom.xml and 1 more)" in line and "b5" not in line
