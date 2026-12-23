"""A module whose packaging is not `war` may still build a WAR (an execution of the war plugin beside the empty
lifecycle jar). The as-is listing and the result index read such a WAR as an artifact of that module, before the
EAR that packs it again, and leave every other tree as it was."""
from __future__ import annotations

import io
import os
import time
import zipfile
from pathlib import Path

import pytest

from sbmig.analyze import packaged as pk

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def _pom(aid: str, packaging: str, body: str = "") -> str:
    return (f'<?xml version="1.0"?><project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example.shop</groupId>'
            f"<artifactId>{aid}</artifactId><version>1.0</version><packaging>{packaging}</packaging>{body}</project>")


def _zip(entries: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


def _write(root: Path, files: dict[str, bytes | str]) -> None:
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data.encode() if isinstance(data, str) else data)


def _list(root: Path, *dirs: str) -> dict:
    return pk.list_asis(root, pk.module_infos(root, [f"{d}/pom.xml" for d in dirs]), pk.ProjectFiles.walk(root),
                        pk.Caps())


def _index(root: Path, *dirs: str, since: dict[str, float] | None = None) -> pk.ResultIndex:
    return pk.index_result(root, pk.module_infos(root, [f"{d}/pom.xml" for d in dirs]), pk.Caps(), since=since)


WAR = _zip({"WEB-INF/classes/com/example/shop/Cart.class": "cafe", "WEB-INF/classes/shop.properties": "a=1",
            "WEB-INF/classes/com/example/shop/Cart.java": "class Cart {}", "WEB-INF/web.xml": "<web-app/>",
            "index.jsp": "j"})
EMPTY_JAR = _zip({"META-INF/MANIFEST.MF": "Manifest-Version: 1.0\n"})
WAR_EXEC = """<properties><EX_EAR>${basedir}/target/ear</EX_EAR></properties>
<build><finalName>shop-app</finalName><plugins><plugin><artifactId>maven-war-plugin</artifactId><executions>
  <execution><id>shop-war</id><phase>package</phase><goals><goal>war</goal></goals>
    <configuration><warName>shop-web</warName><outputDirectory>${EX_EAR}</outputDirectory></configuration></execution>
</executions></plugin></plugins></build>"""


def _shop(root: Path) -> None:
    """The photographed shape: a jar module with an empty jar and its WAR under target/ear, and an EAR of that WAR."""
    _write(root, {"APP/WEB/pom.xml": _pom("shop-web", "jar", WAR_EXEC), "APP/WEB/target/shop-app.jar": EMPTY_JAR,
                  "APP/WEB/target/ear/shop-web.war": WAR,
                  "APP/EAR/pom.xml": _pom("shop-ear", "ear", "<build><finalName>shop</finalName></build>"),
                  "APP/EAR/target/shop.ear": _zip({"shop-web.war": WAR, "META-INF/application.xml": "<application/>"})})


# ------------------------------------------------------------------ A1, A2: found, read first, credited to the module
def test_the_war_a_jar_module_built_is_read_first_and_owns_its_entries(tmp_path):
    _shop(tmp_path)
    listing = _list(tmp_path, "APP/EAR", "APP/WEB")
    assert listing["artifacts"] == ["APP/WEB/target/ear/shop-web.war", "APP/WEB/target/shop-app.jar",
                                    "APP/EAR/target/shop.ear"]
    assert {(e["kind"], e["path"]) for e in listing["entries"]} == {
        ("class", "com/example/shop/Cart.class"), ("resource", "shop.properties"),
        ("descriptor", "WEB-INF/web.xml"), ("page", "index.jsp")}
    assert {(e["module"], e["artifact"]) for e in listing["entries"]} == {("APP/WEB", "shop-web.war")}
    assert [(r["module"], r["artifact"]) for r in listing["java_sources"]] == [("APP/WEB", "shop-web.war")]
    assert listing["deliverables"] == []


@pytest.mark.parametrize("place", ["shop-web.war", "ear/shop-web.war", "a/b/c/shop-web.WAR"])
def test_a_war_is_found_at_any_depth_without_a_pom_that_says_so(tmp_path, place):
    _write(tmp_path, {"W/pom.xml": _pom("shop-web", "jar"), "W/target/shop-web-1.0.jar": EMPTY_JAR,
                      f"W/target/{place}": WAR})
    listing = _list(tmp_path, "W")
    assert listing["artifacts"] == [f"W/target/{place}", "W/target/shop-web-1.0.jar"]
    assert listing["deliverables"] == [] and not [e for e in listing["entries"] if e["kind"] == "deliverable"]


def test_a_war_is_read_when_the_lifecycle_left_no_jar(tmp_path):
    _write(tmp_path, {"W/pom.xml": _pom("shop-web", "jar"), "W/target/ear/shop-web.war": WAR})
    assert _list(tmp_path, "W")["artifacts"] == ["W/target/ear/shop-web.war"]


def test_wars_below_web_inf_symlinks_and_folders_are_not_artifacts(tmp_path):
    _write(tmp_path, {"W/pom.xml": _pom("shop-web", "jar"), "W/target/shop-web-1.0.jar": EMPTY_JAR,
                      "W/target/ear/shop-web.war": WAR, "W/target/x/WEB-INF/deep/in.war": WAR,
                      "W/target/dir.war/readme.txt": "x", "elsewhere/other.war": WAR})
    os.symlink(tmp_path / "elsewhere", tmp_path / "W/target/linked")
    os.symlink(tmp_path / "elsewhere/other.war", tmp_path / "W/target/link.war")
    assert _list(tmp_path, "W")["artifacts"] == ["W/target/ear/shop-web.war", "W/target/shop-web-1.0.jar"]


def test_a_declared_war_outside_target_is_read_and_a_switched_off_one_is_not(tmp_path):
    out = WAR_EXEC.replace("${basedir}/target/ear", "${basedir}/../dist")
    _write(tmp_path, {"W/pom.xml": _pom("shop-web", "jar", out), "W/target/shop-app.jar": EMPTY_JAR,
                      "dist/shop-web.war": WAR})
    assert pk.module_infos(tmp_path, ["W/pom.xml"])[0].war_declared == ("dist/shop-web.war",)
    assert _list(tmp_path, "W")["artifacts"] == ["dist/shop-web.war", "W/target/shop-app.jar"]
    plugin_level = ("<build><plugins><plugin><artifactId>maven-war-plugin</artifactId><configuration><outputDirectory>"
                    "${basedir}/../dist</outputDirectory></configuration>%s</plugin></plugins></build>")
    for name, body in (("off", out.replace("<phase>package</phase>", "<phase>none</phase>")),
                       ("classified", out.replace("<warName>", "<classifier>x</classifier><warName>")),
                       ("other-goal", out.replace("<goal>war</goal>", "<goal>exploded</goal>")),
                       # Maven binds no default-war in a jar module: settings alone write nothing
                       ("settings-only", plugin_level % ""),
                       ("no-goal", plugin_level % "<executions><execution><id>default-war</id></execution></executions>")):
        _write(tmp_path, {f"{name}/pom.xml": _pom("shop-web", "jar", body)})
        assert pk.module_infos(tmp_path, [f"{name}/pom.xml"])[0].war_declared == (), name


def test_at_most_the_cap_is_read_in_path_order_and_the_rest_is_named(tmp_path):
    n = pk.WAR_SCAN_MAX + 2
    _write(tmp_path, {"W/pom.xml": _pom("shop-web", "jar"),
                      **{f"W/target/w{i:02d}.war": _zip({f"p{i}.jsp": "j"}) for i in range(n)}})
    listing = _list(tmp_path, "W")
    assert pk.WAR_SCAN_MAX == 8
    assert listing["artifacts"] == [f"W/target/w{i:02d}.war" for i in range(8)]
    note = next(x for x in listing["notes"] if "not read (at most 8 per module)" in x)
    assert "W/target/w08.war, W/target/w09.war" in note and "w07" not in note
    assert listing["deliverables"] == []


# ------------------------------------------------------------------ A3: the result side
def test_the_result_index_reads_the_same_wars(tmp_path):
    _shop(tmp_path)
    idx = _index(tmp_path, "APP/WEB")
    assert idx.artifacts == ["APP/WEB/target/ear/shop-web.war", "APP/WEB/target/shop-app.jar"]
    assert "com/example/shop/Cart.class" in idx.cp_paths and "index.jsp" in idx.web_paths and idx.has_web_xml
    assert {"shop-web.war", "shop-app.jar"} <= idx.deliverables


def test_a_war_older_than_the_last_build_is_not_read(tmp_path):
    _shop(tmp_path)
    _write(tmp_path, {"APP/WEB/target/top.war": WAR})
    old = time.time() - 3600
    for rel in ("ear/shop-web.war", "top.war"):
        os.utime(tmp_path / "APP/WEB/target" / rel, (old, old))
    idx = _index(tmp_path, "APP/WEB", since={"": time.time() - 60})
    assert idx.artifacts == ["APP/WEB/target/shop-app.jar"] and "index.jsp" not in idx.web_paths
    assert sorted(idx.notes) == ["APP/WEB/target/ear/shop-web.war: older than the last build, not read",
                                 "APP/WEB/target/top.war: older than the last build, not read"]


# ------------------------------------------------------------------ what the walk finds and does not read
def _descriptor(gid: str, aid: str) -> dict[str, str]:
    return {f"META-INF/maven/{gid}/{aid}/pom.properties": f"#Generated by Maven\nversion=1.0\ngroupId={gid}\n"
                                                          f"artifactId={aid}\n"}


def _war(extra: dict[str, bytes | str]) -> bytes:
    return _zip({"index.jsp": "j", "WEB-INF/classes/com/example/shop/Cart.class": "cafe", **extra})


@pytest.mark.parametrize("place", ["data/broken.war", "broken.war"])
def test_an_unreadable_war_the_walk_found_is_skipped_with_a_note(tmp_path, place):
    _write(tmp_path, {"A/pom.xml": _pom("shop-tool", "jar"), "A/target/shop-tool-1.0.jar": _zip({"a.properties": "x"}),
                      f"A/target/{place}": "not a zip", "A/target/ok/shop-web.war": WAR,
                      "W/pom.xml": _pom("shop-web", "war"), "W/target/shop-web-1.0.war": _zip({"b.jsp": "b"})})
    listing = _list(tmp_path, "A", "W")
    assert listing["artifacts"] == ["A/target/ok/shop-web.war", "A/target/shop-tool-1.0.jar",
                                    "W/target/shop-web-1.0.war"]
    assert any(n.startswith(f"A/target/{place}: not read as an archive (") for n in listing["notes"])
    # one directly in target/ keeps being named, as before
    assert listing["deliverables"] == ([] if "/" in place else ["A/target/broken.war"])
    idx = _index(tmp_path, "A", "W")
    assert idx.artifacts == listing["artifacts"] and any("broken.war: not read as" in n for n in idx.notes)


def test_an_unreadable_war_the_pom_declares_stops_the_listing_like_a_main_artifact(tmp_path):
    _shop(tmp_path)
    _write(tmp_path, {"APP/WEB/target/ear/shop-web.war": "not a zip"})
    with pytest.raises(pk.ArchiveError):
        _list(tmp_path, "APP/WEB")


def test_a_war_of_another_project_is_not_read_for_the_module(tmp_path):
    # a repackaged (not byte-equal) copy of a war module's WAR in a module that sorts first, and a third-party WAR
    _write(tmp_path, {"A/pom.xml": _pom("shop-dist", "jar"), "A/target/shop-dist-1.0.jar": EMPTY_JAR,
                      "A/target/dist/web.war": _war({"extra.html": "e", **_descriptor("com.example.shop", "shop-web")}),
                      "A/target/cargo/console.war": _war({"c.html": "c", **_descriptor("org.example.third", "console")}),
                      "W/pom.xml": _pom("shop-web", "war"),
                      "W/target/shop-web-1.0.war": _war(_descriptor("com.example.shop", "shop-web"))})
    listing = _list(tmp_path, "A", "W")
    assert listing["artifacts"] == ["A/target/shop-dist-1.0.jar", "W/target/shop-web-1.0.war"]
    assert {(e["path"], e["module"]) for e in listing["entries"]} == {
        ("index.jsp", "W"), ("com/example/shop/Cart.class", "W")}
    want = {"A/target/cargo/console.war: built by another project (org.example.third:console), not read",
            "A/target/dist/web.war: built by another project (com.example.shop:shop-web), not read"}
    assert want <= set(listing["notes"])
    idx = _index(tmp_path, "A", "W")
    assert idx.artifacts == listing["artifacts"] and want <= set(idx.notes) and "c.html" not in idx.web_paths


OWN = _descriptor("com.example.shop", "shop-web")
BAD_NAME = "META-INF/maven/org.example.third/console/pom.properties"


@pytest.mark.parametrize("extra", [
    OWN, {}, {**OWN, **_descriptor("org.example.third", "overlay")},        # its own, none, its own beside an overlay's
    {BAD_NAME: "no coordinates here"}, {BAD_NAME: "groupId=org.example.third\nartifactId=console\n" + "#" * 70_000},
], ids=["own", "no-descriptor", "own-and-overlay", "unparsable", "too-big"])
@pytest.mark.parametrize("declared", [True, False])
def test_the_modules_own_war_is_read_with_and_without_a_descriptor(tmp_path, extra, declared):
    _shop(tmp_path)
    war = _war(extra)
    _write(tmp_path, {"APP/WEB/target/ear/shop-web.war": war, "APP/EAR/target/shop.ear": _zip({"shop-web.war": war})})
    if not declared:
        _write(tmp_path, {"APP/WEB/pom.xml": _pom("shop-web", "jar", "<build><finalName>shop-app</finalName></build>")})
    listing = _list(tmp_path, "APP/EAR", "APP/WEB")
    assert listing["artifacts"][0] == "APP/WEB/target/ear/shop-web.war"
    assert {e["module"] for e in listing["entries"]} == {"APP/WEB"} and len(listing["entries"]) == 2


def test_a_module_whose_group_id_is_an_expression_keeps_its_war(tmp_path):
    pom = _pom("shop-web", "jar").replace("<groupId>com.example.shop</groupId>", "<groupId>${ex.group}</groupId>")
    _write(tmp_path, {"W/pom.xml": pom, "W/target/ear/shop-web.war": _war(OWN)})
    assert _list(tmp_path, "W")["artifacts"] == ["W/target/ear/shop-web.war"]


def test_skipped_wars_do_not_use_up_the_cap(tmp_path):
    _write(tmp_path, {"W/pom.xml": _pom("shop-web", "jar"), "W/target/z/shop-web.war": WAR,
                      **{f"W/target/a{i:02d}/x.war": "not a zip" for i in range(pk.WAR_SCAN_MAX + 1)}})
    assert _list(tmp_path, "W")["artifacts"] == ["W/target/z/shop-web.war"]


# ------------------------------------------------------------------ A4: nothing else changes
@pytest.mark.parametrize("folder", ["classes", "test-classes"])
def test_a_war_kept_as_a_resource_or_a_test_file_is_not_an_artifact(tmp_path, folder):
    _write(tmp_path, {"W/pom.xml": _pom("shop-web", "jar"),
                      "W/target/shop-web-1.0.jar": _zip({"com/example/shop/Cart.class": "cafe"})})
    before, idx_before = _list(tmp_path, "W"), _index(tmp_path, "W")
    _write(tmp_path, {f"W/target/{folder}/good.war": WAR, f"W/target/{folder}/samples/broken.war": "not a zip"})
    assert _list(tmp_path, "W") == before and _index(tmp_path, "W") == idx_before
    # only the top level of target/ is meant: a folder of that name further down is walked
    _write(tmp_path, {f"W/target/ear/{folder}/shop-web.war": WAR})
    assert _list(tmp_path, "W")["artifacts"] == [f"W/target/ear/{folder}/shop-web.war", "W/target/shop-web-1.0.jar"]


@pytest.mark.parametrize("packaging,ext", [("war", ".war"), ("ear", ".ear"), ("pom", "")])
def test_a_war_ear_or_pom_module_is_read_as_before(tmp_path, packaging, ext):
    files = {"M/pom.xml": _pom("shop", packaging, WAR_EXEC), "M/target/ear/shop-web.war": WAR,
             "M/target/extra.zip": EMPTY_JAR}
    if ext:
        files[f"M/target/shop-app{ext}"] = _zip({"WEB-INF/web.xml": "<web-app/>", "a.jsp": "a"})
    _write(tmp_path, files)
    listing = _list(tmp_path, "M")
    assert listing["artifacts"] == ([f"M/target/shop-app{ext}"] if ext else [])
    assert listing["deliverables"] == ["M/target/extra.zip"]


def test_a_copy_of_a_war_modules_artifact_does_not_take_its_entries(tmp_path):
    # a distribution module, earlier by path, copies the WAR another module built
    _write(tmp_path, {"A/pom.xml": _pom("shop-dist", "jar"), "A/target/shop-dist-1.0.jar": EMPTY_JAR,
                      "A/target/dist/shop-web.war": WAR, "A/target/shop-web.war": WAR,
                      "W/pom.xml": _pom("shop-web", "war"), "W/target/shop-web-1.0.war": WAR})
    listing = _list(tmp_path, "A", "W")
    assert listing["artifacts"] == ["A/target/shop-dist-1.0.jar", "W/target/shop-web-1.0.war"]
    assert {e["module"] for e in listing["entries"] if e["kind"] != "deliverable"} == {"W"}
    assert listing["deliverables"] == ["A/target/shop-web.war"]            # named, as before
