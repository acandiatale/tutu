"""v2.1z-fv part A: an in-house artifact declared under another group id is recognised by the classes of its jar."""
from __future__ import annotations

import logging
import re
import zipfile
from pathlib import Path

import pytest

from sbmig.core.config import ArtifactSpec, Config
from sbmig.core.models import CaseType
from sbmig.report.i18n import tr_line
from sbmig.restructure import PomEditor, Restructurer, other_group

from .helpers import HEAD, dep, java, make_ws, profile
from .test_company_layout import ccfg  # noqa: F401

OFFICIAL, TEAM = "com.example", "com.example.team"


def _jar(repo: Path, g: str, a: str, v: str, classes: list[str]) -> Path:
    path = repo.joinpath(*g.split("."), a, v, f"{a}-{v}.jar")
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
        for c in classes:
            z.writestr(f"com/example/{a.replace('-', '')}/{c}.class", b"\xca\xfe\xba\xbe")
    return path


@pytest.fixture()
def acfg(ccfg: Config, tmp_path: Path) -> Config:  # noqa: F811
    A = ccfg.artifacts
    A.mandatory = [ArtifactSpec(group_id=OFFICIAL, artifact_id="company-core", version="4.0.0")]
    A.optional = [ArtifactSpec(group_id=OFFICIAL, artifact_id="lib-auth", version="4.0.0",
                               aliases=["com.example.old:lib-auth"])]
    ccfg.build.local_repo = str(tmp_path / "m2")
    _jar(tmp_path / "m2", OFFICIAL, "lib-auth", "4.0.0", ["A", "B", "C", "N"])
    _jar(tmp_path / "m2", OFFICIAL, "company-core", "4.0.0", ["A", "B", "C"])
    return ccfg


def _pom(deps: str, more: str = "") -> str:
    return (HEAD + "    <groupId>com.example.shop</groupId>\n    <artifactId>shop</artifactId>\n"
            f"    <version>1.0.0</version>\n{more}    <dependencies>\n{deps}    </dependencies>\n</project>\n")


def _run(tmp_path: Path, cfg: Config, deps: str, more: str = "", *, name: str = "og", params=None, case=CaseType.PURE_JAVA,
         mode: str = "layout"):
    ws = make_ws(tmp_path, {"pom.xml": _pom(deps, more), "src/main/java/com/example/shop/A.java":
                            java("com.example.shop", "A")}, name)
    res = Restructurer().apply(ws, profile(ws, case, group_id="com.example.shop", version="1.0.0",
                                           base_package="com.example.shop"), cfg, mode=mode, params=params)
    assert res.ok, res.error
    decl = {}
    for p in ws.pom_files():
        for d in PomEditor(ws.root / p).dependencies():
            if d.artifact_id in ("lib-auth", "company-core"):
                decl.setdefault(p, []).append(f"{d.key}:{d.version}")
    return ws, res, decl


def _lines(res) -> list[str]:
    return [x for x in res.manual_followups if "under another group id" in x]


def _tree(ws) -> dict[str, bytes]:
    return {p.relative_to(ws.root).as_posix(): p.read_bytes() for p in ws.root.rglob("*")
            if p.is_file() and ".git" not in p.parts}


def test_the_same_library_is_treated_like_a_configured_alias(tmp_path: Path, acfg: Config, caplog) -> None:
    repo = tmp_path / "m2"
    _jar(repo, TEAM, "lib-auth", "1.0", ["A", "B", "Old$Inner", "Gone", "Gone2"])          # 2 of 4: the share is met
    _jar(repo, TEAM, "company-core", "1.0", ["A", "B", "C"])
    deps = dep(TEAM, "lib-auth", "${auth.version}") + dep(TEAM, "company-core", "${core.version}")
    more = ("    <properties>\n        <auth.version>1.0</auth.version>\n        <core.version>1.0</core.version>\n"
            "    </properties>\n")
    with caplog.at_level(logging.INFO, logger="sbmig.restructure"):
        ws, res, decl = _run(tmp_path / "a", acfg, deps, more)
    assert decl == {"pom.xml": [f"{OFFICIAL}:company-core:4.0.0"],
                    "shop-back/pom.xml": [f"{OFFICIAL}:lib-auth:${{auth.version}}"]}
    back = PomEditor(ws.root / "shop-back/pom.xml")
    assert back.get_property("auth.version") == "4.0.0" and not back.has_property("core.version")
    assert res.optional_bumped == [f"{OFFICIAL}:lib-auth 1.0→4.0.0"] and _lines(res) == []
    text = caplog.text
    assert (f"in-house artifact {TEAM}:lib-auth:1.0: 2 of 4 classes are in {OFFICIAL}:lib-auth:4.0.0: treated as it"
            in text)
    assert f"in-house artifact {TEAM}:company-core:1.0: 3 of 3 classes are in" in text
    # the result is the one a configured alias gives (the property of the dropped mandatory one aside)
    alias_deps = dep("com.example.old", "lib-auth", "${auth.version}")
    alias, _, _ = _run(tmp_path / "b", acfg, alias_deps, more.replace(
        "        <core.version>1.0</core.version>\n", ""))
    assert _tree(ws) == _tree(alias)


@pytest.mark.parametrize("why, classes", [
    ("only 1 of its 4 classes are in the in-house jar", ["A", "X", "Y", "Z"]),
    ("the classes of the two jars could not be compared", None)])
def test_what_cannot_be_shown_stays_and_is_named_once(tmp_path: Path, acfg: Config, caplog, why: str,
                                                      classes: list[str] | None) -> None:
    if classes:
        _jar(tmp_path / "m2", TEAM, "lib-auth", "1.0", classes)
    with caplog.at_level(logging.INFO, logger="sbmig.restructure"):
        _, res, decl = _run(tmp_path / "a", acfg, dep(TEAM, "lib-auth", "1.0"))
    assert decl["shop-back/pom.xml"] == [f"{TEAM}:lib-auth:1.0"] and res.optional_bumped == []
    (line,) = _lines(res)
    assert f"`{TEAM}:lib-auth`" in line and f"`{OFFICIAL}:lib-auth`" in line and why in line
    assert ("left as it is" if classes else f"in-house artifact {TEAM}:lib-auth:1.0: not read") in caplog.text


@pytest.mark.parametrize("decl", [
    dep(TEAM, "lib-auth"), dep(TEAM, "lib-auth", "${nowhere}"), dep(TEAM, "lib-auth", "[1.0,2.0)"),
    dep(TEAM, "lib-auth", "1.0", extra="            <type>pom</type>\n")])
def test_no_version_or_no_plain_jar_is_left(tmp_path: Path, acfg: Config, decl: str) -> None:
    _jar(tmp_path / "m2", TEAM, "lib-auth", "1.0", ["A", "B"])
    ws, res, _ = _run(tmp_path / "a", acfg, decl)
    assert len(_lines(res)) == 1 and TEAM in ws.read("shop-back/pom.xml")


def test_a_newer_team_version_is_left(tmp_path: Path, acfg: Config) -> None:
    """The floor policy keeps a newer version; the official group id may not have it."""
    _jar(tmp_path / "m2", TEAM, "lib-auth", "5.1", ["A", "B"])
    _, res, decl = _run(tmp_path / "a", acfg, dep(TEAM, "lib-auth", "5.1"))
    assert decl["shop-back/pom.xml"] == [f"{TEAM}:lib-auth:5.1"]
    assert "its version 5.1 is newer than the in-house 4.0.0" in _lines(res)[0]


def test_a_managed_declaration_and_the_as_is_version(tmp_path: Path, acfg: Config) -> None:
    _jar(tmp_path / "m2", TEAM, "lib-auth", "1.0", ["A", "B"])
    mgmt = ("    <dependencyManagement>\n    <dependencies>\n" + dep(TEAM, "lib-auth", "1.0")
            + "    </dependencies>\n    </dependencyManagement>\n")
    ws, res, _ = _run(tmp_path / "a", acfg, dep(TEAM, "lib-auth"), mgmt, name="m")
    assert _lines(res) == [] and not any(TEAM + "<" in ws.read(p) for p in ws.pom_files())
    data = {"direct": {f"{TEAM}:lib-auth": "1.0"}, "managed": {f"{TEAM}:lib-auth": "1.0"}, "by_module": {}}
    _, res, decl = _run(tmp_path / "b", acfg, dep(TEAM, "lib-auth"), name="c", params={"asis_effective": lambda: data})
    assert decl["shop-back/pom.xml"] == [f"{OFFICIAL}:lib-auth:4.0.0"] and _lines(res) == []


def test_msa_module_gets_the_configured_version_of_a_mandatory_one(tmp_path: Path, acfg: Config) -> None:
    _jar(tmp_path / "m2", TEAM, "company-core", "1.0", ["A"])
    _, _, decl = _run(tmp_path / "a", acfg, dep(TEAM, "company-core", "1.0"), mode="msa_pom", case=CaseType.MSA)
    assert decl == {"pom.xml": [f"{OFFICIAL}:company-core:4.0.0"]}


def test_the_jar_comes_from_the_repository_when_the_local_one_has_none(tmp_path: Path, acfg: Config, monkeypatch) -> None:
    data = _jar(tmp_path / "remote", TEAM, "lib-auth", "1.0", ["A", "B"]).read_bytes()
    asked = []

    class Lookup:
        def __init__(self, cfg, **kw) -> None:
            pass

        def jar_bytes(self, g, a, v):
            asked.append(f"{g}:{a}:{v}")
            return data

    monkeypatch.setattr("sbmig.build.repo_versions.RepositoryLookup", Lookup)
    _, _, decl = _run(tmp_path / "a", acfg, dep(TEAM, "lib-auth", "1.0"))
    assert decl["shop-back/pom.xml"] == [f"{OFFICIAL}:lib-auth:4.0.0"] and asked == [f"{TEAM}:lib-auth:1.0"]


def test_nothing_is_read_without_such_a_declaration(tmp_path: Path, acfg: Config, monkeypatch) -> None:
    """The official name, a configured alias, another artifact and the project's own module ask for no jar."""
    monkeypatch.setattr(other_group.JarReader, "_load", lambda *a: pytest.fail("a jar was read"))
    deps = (dep(OFFICIAL, "company-core", "1.0") + dep("com.example.old", "lib-auth", "1.0")
            + dep(TEAM, "lib-other", "1.0"))
    _, res, _ = _run(tmp_path / "a", acfg, deps)
    assert _lines(res) == []
    child = (HEAD + "    <parent>\n        <groupId>com.example.shop</groupId>\n        <artifactId>shop</artifactId>\n"
             "        <version>1.0.0</version>\n    </parent>\n    <artifactId>{}</artifactId>\n{}</project>\n")
    use = "    <dependencies>\n" + dep("${project.groupId}", "lib-auth", "${project.version}") + "    </dependencies>\n"
    ws = make_ws(tmp_path / "b", {
        "pom.xml": _pom("", "    <packaging>pom</packaging>\n    <modules>\n        <module>lib-auth</module>\n"
                            "        <module>web</module>\n    </modules>\n"),
        "lib-auth/pom.xml": child.format("lib-auth", ""), "web/pom.xml": child.format("web", use),
        "web/src/main/java/com/example/shop/A.java": java("com.example.shop", "A"),
        "lib-auth/src/main/java/com/example/shop/B.java": java("com.example.shop", "B")}, "own")
    res = Restructurer().apply(ws, profile(ws, CaseType.PURE_JAVA, group_id="com.example.shop", version="1.0.0",
                                           packaging="pom", base_package="com.example.shop"), acfg)
    assert res.ok and _lines(res) == []


def test_reads_are_capped_and_a_broken_reader_changes_nothing(tmp_path: Path, acfg: Config, monkeypatch) -> None:
    monkeypatch.setattr(other_group, "MAX_JARS", 1)
    read = other_group.JarReader(acfg, lambda: None)
    assert read(OFFICIAL, "lib-auth", "4.0.0") and read(OFFICIAL, "company-core", "4.0.0") is None
    assert read(OFFICIAL, "lib-auth", "4.0.0") and read(OFFICIAL, "../x", "1") is None
    monkeypatch.setattr("sbmig.restructure.restructurer.adopt_other_groups",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    _, _, decl = _run(tmp_path / "a", acfg, dep(TEAM, "lib-auth", "1.0"))
    assert decl["shop-back/pom.xml"] == [f"{TEAM}:lib-auth:1.0"]


def test_the_handover_line_reads_in_korean() -> None:
    for why in ("only 1 of its 4 classes are in the in-house jar", "its version 5.1 is newer than the in-house 4.0.0",
                "the classes of the two jars could not be compared"):
        line = other_group.not_same_followup(f"{TEAM}:lib-auth", f"{OFFICIAL}:lib-auth", why)
        ko = tr_line("ko", line)
        assert ko != line and f"`{TEAM}:lib-auth`" in ko and f"`{OFFICIAL}:lib-auth`" in ko
        assert all(x in ko for x in re.findall(r"\d+(?:\.\d+)*", why)) and "declare" not in ko
