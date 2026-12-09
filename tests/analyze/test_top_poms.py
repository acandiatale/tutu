"""`sbmig.analyze.aggregator.top_poms`: the top poms the root aggregator plan works from, with how many poms each
reaches through its `<modules>` (docs/INTERFACES.md "v2.1z-dq" part 2)."""
from __future__ import annotations

from pathlib import Path

from sbmig.analyze.aggregator import plan_aggregator, top_poms
from sbmig.analyze.analyzer import PathView


def _pom(g: str, a: str, modules: tuple[str, ...] = ()) -> str:
    mods = "".join(f"<module>{m}</module>" for m in modules)
    return (f"<project><modelVersion>4.0.0</modelVersion><groupId>{g}</groupId><artifactId>{a}</artifactId>"
            f"<version>1</version>" + (f"<packaging>pom</packaging><modules>{mods}</modules>" if mods else "")
            + "</project>\n")


def _write(root: Path, files: dict[str, str]) -> PathView:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return PathView(root)


def test_company_layout_has_one_aggregating_top(tmp_path):
    ws = _write(tmp_path, {"APP/pom.xml": _pom("com.example", "app", ("WEB", "../DEV")),
                           "APP/WEB/pom.xml": _pom("com.example", "web"), "DEV/pom.xml": _pom("com.example", "dev")})
    tops = top_poms(ws)
    assert [t.path for t in tops] == ["APP/pom.xml"] and tops[0].reach == 3 and tops[0].aggregates
    assert tops[0].pom.artifact_id == "app"
    assert plan_aggregator(ws).modules == ["APP"]                    # the same top the aggregator plan lists


def test_order_is_depth_then_path_and_reach_counts_itself(tmp_path):
    ws = _write(tmp_path, {"b/pom.xml": _pom("com.example", "b"), "a/x/pom.xml": _pom("com.example", "x"),
                           "c/pom.xml": _pom("com.example", "c", ("k",)), "c/k/pom.xml": _pom("com.example", "k")})
    tops = top_poms(ws)
    assert [t.path for t in tops] == ["b/pom.xml", "c/pom.xml", "a/x/pom.xml"]
    assert [t.reach for t in tops] == [1, 2, 1] and [t.aggregates for t in tops] == [False, True, False]


def test_stray_ide_copy_is_left_out(tmp_path):
    ws = _write(tmp_path, {"APP/pom.xml": _pom("com.example", "app", ("boot",)),
                           "APP/boot/pom.xml": _pom("com.example", "boot"),
                           "APP/boot/bin/pom.xml": _pom("com.example", "boot")})
    assert [t.path for t in top_poms(ws)] == ["APP/pom.xml"]


def test_a_root_pom_is_a_top_like_any_other(tmp_path):
    ws = _write(tmp_path, {"pom.xml": _pom("com.example", "root", ("m",)), "m/pom.xml": _pom("com.example", "m")})
    assert [(t.path, t.reach) for t in top_poms(ws)] == [("pom.xml", 2)]


def test_no_pom_no_top(tmp_path):
    (tmp_path / "README").write_text("x", encoding="utf-8")
    assert top_poms(PathView(tmp_path)) == []
