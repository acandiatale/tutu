"""v2.1z-fp: the class name lists of the framework's jars (docs/INTERFACES.md "v2.1z-fp", sbmig/build/fwindex.py)."""
from __future__ import annotations

import io
import os
import zipfile
from pathlib import Path

import pytest

from sbmig.build import fwindex
from sbmig.build.fwindex import FamilyIndex, jar_classes, local_jar, safe_coordinates

G = "com.example.fw"
CORE = (G, "example-fw-core", "2.0.0")
WEB = (G, "example-fw-web", "2.0.0")


def jar_bytes(*entries: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for e in entries:
            z.writestr(e, b"x")
    return buf.getvalue()


def test_only_top_level_classes_with_plain_names_are_listed(tmp_path):
    data = jar_bytes("com/example/fw/core/Foo.class", "com/example/fw/core/Foo$Inner.class",
                     "com/example/fw/core/package-info.class", "module-info.class", "META-INF/MANIFEST.MF",
                     "META-INF/versions/21/com/example/fw/core/Later.class", "../evil/Out.class",
                     "com/example/../fw/Dots.class", "/abs/Root.class", "com//example/Gap.class",
                     "BOOT-INF/classes/com/example/App.class", "com/example/fw/bad name/Sp.class",
                     "com/example/fw/core/Line\nBreak.class", "com/example/fw/core/app.properties", "Bare.class")
    want = ["com.example.fw.core.Foo", "Bare"]
    assert jar_classes(data) == want
    f = tmp_path / "in" / "a.jar"
    f.parent.mkdir()
    f.write_bytes(data)
    assert jar_classes(f) == want
    assert [p.name for p in tmp_path.rglob("*")] == ["in", "a.jar"]              # nothing was extracted


def test_no_entry_is_decompressed(monkeypatch):
    data = jar_bytes("com/example/fw/core/Foo.class")
    monkeypatch.setattr(zipfile.ZipFile, "open", lambda *a, **k: pytest.fail("an entry was opened"))
    assert jar_classes(data) == ["com.example.fw.core.Foo"]


def test_what_cannot_be_read_is_none(tmp_path, monkeypatch):
    assert jar_classes(b"not a zip") is None and jar_classes(b"") is None
    assert jar_classes(tmp_path / "missing.jar") is None and jar_classes(tmp_path) is None
    good = jar_bytes("a/b/C.class", "a/b/D.class")
    assert jar_classes(good[:-30]) is None
    monkeypatch.setattr(fwindex, "JAR_MAX_ENTRIES", 1)
    assert jar_classes(good) is None
    monkeypatch.setattr(fwindex, "JAR_MAX_ENTRIES", 2)
    assert jar_classes(good) == ["a.b.C", "a.b.D"]
    monkeypatch.setattr(fwindex, "JAR_MAX_BYTES", len(good) - 1)
    assert jar_classes(good) is None


@pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW"), reason="no O_NOFOLLOW here")
def test_a_link_is_not_followed(tmp_path):
    real = tmp_path / "real.jar"
    real.write_bytes(jar_bytes("a/b/C.class"))
    link = tmp_path / "link.jar"
    link.symlink_to(real)
    assert jar_classes(link) is None and jar_classes(real) == ["a.b.C"]


def test_local_jar_and_coordinates(tmp_path):
    path, state = local_jar(tmp_path, *CORE)
    assert path == tmp_path / "com/example/fw/example-fw-core/2.0.0/example-fw-core-2.0.0.jar" and state == "absent"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"x")
    assert local_jar(tmp_path, *CORE) == (path, "file")
    path.unlink()
    path.mkdir()
    assert local_jar(tmp_path, *CORE) == (path, "other")
    assert safe_coordinates(*CORE) and safe_coordinates("a", "b_c", "1.0-SNAPSHOT")
    for bad in ("", "..", "a..b", "a/b", "${v}", "[1,2)", "1.0\n", ".x"):
        assert not safe_coordinates(G, "example-fw-core", bad) and not safe_coordinates(bad, "a", "1")


def test_holders_and_classes_named():
    idx = FamilyIndex([(*CORE, [f"{G}.core.Foo", f"{G}.core.sub.Bar", f"{G}.util.Text"]),
                       (*WEB, [f"{G}.web.Foo", f"{G}.util.Text2"])])
    assert idx.holders(f"{G}.core") == [CORE]
    assert idx.holders(f"{G}.util") == [CORE, WEB]                               # a split package: input order
    assert idx.holders(G) == [] and idx.holders(f"{G}.cor") == []                # only classes directly in it
    assert idx.classes_named("Foo") == [(f"{G}.core.Foo", *CORE), (f"{G}.web.Foo", *WEB)]
    assert idx.classes_named("Nope") == []
    assert idx.jars == [(*CORE, 3), (*WEB, 2)] and not idx.empty and idx.package_count == 4
    assert idx.version_of(G, "example-fw-web") == "2.0.0" and idx.version_of("other", "example-fw-web") == ""


def test_covers_is_the_common_package_of_a_jar():
    idx = FamilyIndex([(*CORE, [f"{G}.core.Foo", f"{G}.util.Text"])])
    assert idx.covers(G) and idx.covers(f"{G}.old.api")
    assert not idx.covers("com.example") and not idx.covers("com.example.fwx") and not idx.covers("org.other")
    one = FamilyIndex([(*CORE, [f"{G}.core.Foo"])])
    assert one.covers(f"{G}.core.x") and not one.covers(f"{G}.util")
    # shorter than three segments, or a class without a package: no root, nothing is claimed. A two-segment
    # prefix (`com.example`) is a company's, not the framework's: it would claim the company's other libraries
    for classes in (["com.a.X", "com.b.Y"], ["com.a.X", "org.b.Y"], [f"{G}.core.Foo", "Bare"], ["Bare"],
                    [f"{G}.core.Foo", "com.example.other.Y"]):
        idx = FamilyIndex([(*CORE, classes)])
        assert not idx.covers("com.a") and not idx.covers(f"{G}.core") and not idx.empty


def test_an_empty_index():
    for idx in (FamilyIndex(), FamilyIndex([(*CORE, [])])):
        assert idx.empty and idx.holders(G) == [] and not idx.covers(G)


def test_the_module_does_not_import_the_loop():
    assert "import sbmig.loop" not in Path(fwindex.__file__).read_text(encoding="utf-8")
    assert "from sbmig.loop" not in Path(fwindex.__file__).read_text(encoding="utf-8")
