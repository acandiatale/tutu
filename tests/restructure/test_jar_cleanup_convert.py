"""v2.1z-gf: a file the conversion copied goes when no pom of the result names it (`sbmig.restructure.jar_cleanup`):
which files count, what the rebuilt artifacts must show, the record row."""
from __future__ import annotations

import pytest

from sbmig.analyze.packaged import ArtifactJars, JarEntry
from sbmig.core.models import JarCoordinate
from sbmig.restructure import jar_cleanup as jc

from .test_jar_cleanup import GA, World, jar_bytes, pom, write

LIB = "app-boot/lib/"


def file(path: str = LIB + "example-lib-1.0.jar", sha: str = "s1") -> jc.JarFile:
    return jc.JarFile(path, "WEB-INF/lib/example-lib-1.0.jar", sha, 3, JarCoordinate(path=path), "app-boot")


def unused(f: jc.JarFile) -> jc.Planned:
    return jc.Planned(f, jc.Lib("", "", ""), unused=True)


def war(*entries: tuple[str, str], name: str = "app-boot/target/app.war") -> ArtifactJars:
    return ArtifactJars(name, "app-boot", True, [JarEntry(path=p, size=3, sha256=s) for p, s in entries])


def test_only_the_copied_files_at_their_place_are_found_with_or_without_coordinates(tmp_path):
    w = World(tmp_path).pom("app-boot/pom.xml", pom("app-boot"), "com.example:app-boot")
    known, plain = jar_bytes(), jar_bytes(props=False)
    write(w.root / LIB / "pub-text-1.0.jar", known)
    write(w.root / LIB / "example-lib-1.0.jar", plain)
    write(w.root / LIB / "own.jar", plain)
    listed = [w.bundle(LIB + "pub-text-1.0.jar", known).jar]
    copied = {LIB + "pub-text-1.0.jar": "lib/pub-text-1.0.jar", LIB + "example-lib-1.0.jar": "x/example-lib-1.0.jar",
              LIB + "gone.jar": "lib/gone.jar"}
    tree = [LIB + n for n in ("pub-text-1.0.jar", "example-lib-1.0.jar", "own.jar")]
    found = jc.find_copied(w.root, tree, listed, copied, {"", "app-boot"})
    assert [(f.path, f.upload_path, f.ga, f.module) for f in found] == [
        (LIB + "example-lib-1.0.jar", "x/example-lib-1.0.jar", "", "app-boot"),
        (LIB + "pub-text-1.0.jar", "lib/pub-text-1.0.jar", GA, "app-boot")]


@pytest.mark.parametrize("system, text, why", [
    ({LIB + "Example-Lib-1.0.jar"}, "", jc.SYSTEM),
    (set(), "<file>lib/EXAMPLE-lib-1.0.jar</file>", jc.NAMED_IN_POM),
    (set(), "<a><![CDATA[<!-- example-lib-1.0.jar -->]]></a>", jc.NAMED_IN_POM),
    (set(), "<!-- lib/example-lib-1.0.jar -->", ""),
    (set(), "<artifactId>example-lib</artifactId>", "")])
def test_only_a_pom_that_names_the_file_keeps_it(system, text, why):
    assert jc.named_reason(file(), system=system, pom_texts=[text]) == why


def test_the_rebuilt_artifacts_must_hold_the_same_libraries():
    row = unused(file())
    before = [war(("WEB-INF/lib/a.jar", "a"))]
    assert jc.failed([row], before, jc.LocalJars(None), set(), []) == []
    assert jc.changed_elsewhere([row], before, before) == ([], [])
    # an artifact that packaged the file, or lost anything else, puts it back
    held = [war(("WEB-INF/lib/a.jar", "a"), ("WEB-INF/lib/example-lib-1.0.jar", "s1"))]
    assert jc.changed_elsewhere([row], held, before) == (["app-boot/target/app.war"], [row])
    assert jc.changed_elsewhere([row], before, [war()]) == (["app-boot/target/app.war"], [row])


def test_only_the_file_an_artifact_packaged_goes_back():
    one, two = unused(file()), unused(file(LIB + "other.jar", "s2"))
    held = [war(("WEB-INF/classes/other.jar", "s2"))]
    assert jc.changed_elsewhere([one, two], held, [war()])[1] == [two]


def test_the_record_row_has_its_own_reason_and_the_ordinary_row_does_not():
    ordinary = jc.Planned(file(LIB + "z.jar"), jc.Lib(GA, "2.0", "compile"), version="2.0")
    rows = jc.record("done", removed=[ordinary, unused(file())])["removed"]
    assert rows[0] == {"path": LIB + "example-lib-1.0.jar", "upload_path": "WEB-INF/lib/example-lib-1.0.jar", "ga": "",
                       "file_version": "", "version": "", "module": "app-boot", "artifacts": [], "scope_edit": "",
                       "why": "copied-not-used"}
    assert "why" not in rows[1]
