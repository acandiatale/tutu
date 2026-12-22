"""The as-is listing reads a main artifact where the module's packaging plugin execution wrote it (an exploded-WAR
build that packs `${work}/ear/<warName>.war` instead of `target/<finalName>.war`), and lists the `.java` files on an
artifact's classpath apart from the compared entries (`java_sources`), with the project file each came from."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

from sbmig.analyze import packaged as pk

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def _pom(aid: str, packaging: str, body: str = "") -> str:
    return (f'<?xml version="1.0"?><project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId>'
            f"<artifactId>{aid}</artifactId><version>1.0</version><packaging>{packaging}</packaging>{body}</project>")


def _zip(entries: dict[str, str]) -> bytes:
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


WAR_EXEC = """<properties><W>${project.build.directory}</W><EAR>${W}/ear</EAR></properties>
<build><plugins><plugin><artifactId>maven-war-plugin</artifactId><version>2.2</version><executions>
  <execution><id>default-war</id><phase>none</phase></execution>
  <execution><id>pack</id><phase>package</phase><goals><goal>war</goal></goals>
    <configuration><warName>shop</warName><outputDirectory>${EAR}</outputDirectory></configuration></execution>
</executions></plugin></plugins></build>"""


def test_the_main_artifact_is_read_where_the_packaging_execution_wrote_it(tmp_path):
    _write(tmp_path, {"APP/WEB/pom.xml": _pom("web", "war", WAR_EXEC),
                      "APP/WEB/target/ear/shop.war": _zip({"WEB-INF/classes/a/B.class": "x", "index.jsp": "j"}),
                      "APP/WEB/target/ear/META-INF/x.xml": "<x/>"})
    infos = pk.module_infos(tmp_path, ["APP/WEB/pom.xml"])
    assert infos[0].declared == ("APP/WEB/target/ear/shop.war",)
    main, others, _notes = pk.module_archives(tmp_path, infos[0])
    assert main == tmp_path / "APP/WEB/target/ear/shop.war" and others == []
    listing = pk.list_asis(tmp_path, infos, pk.ProjectFiles.walk(tmp_path), pk.Caps())
    assert listing["artifacts"] == ["APP/WEB/target/ear/shop.war"]
    assert {(e["kind"], e["path"], e["module"]) for e in listing["entries"]} == {
        ("class", "a/B.class", "APP/WEB"), ("page", "index.jsp", "APP/WEB")}


def test_target_wins_and_a_switched_off_or_classified_execution_names_no_place(tmp_path):
    # an artifact in target/ is the main one, as before
    _write(tmp_path, {"A/pom.xml": _pom("a", "war", WAR_EXEC), "A/target/a-1.0.war": _zip({"index.jsp": "j"}),
                      "A/target/ear/shop.war": _zip({"index.jsp": "j"})})
    a = pk.module_infos(tmp_path, ["A/pom.xml"])[0]
    assert pk.module_archives(tmp_path, a)[0] == tmp_path / "A/target/a-1.0.war"
    off = WAR_EXEC.replace("<phase>package</phase>", "<phase>none</phase>")
    cls = WAR_EXEC.replace("<warName>shop</warName>", "<warName>shop</warName><classifier>x</classifier>")
    unres = WAR_EXEC.replace("${EAR}", "${NOT_SET}/ear")
    outside = WAR_EXEC.replace("${EAR}", "/abs/ear")
    for name, body in (("B", off), ("C", cls), ("D", unres), ("E", outside)):
        _write(tmp_path, {f"{name}/pom.xml": _pom(name.lower(), "war", body)})
        assert pk.module_infos(tmp_path, [f"{name}/pom.xml"])[0].declared == (), name


def test_plugin_level_output_folder_applies_to_the_default_execution(tmp_path):
    body = ("<build><finalName>app</finalName><plugins><plugin><artifactId>maven-war-plugin</artifactId>"
            "<configuration><outputDirectory>${basedir}/../dist</outputDirectory></configuration>"
            "</plugin></plugins></build>")
    _write(tmp_path, {"M/pom.xml": _pom("m", "war", body), "dist/app.war": _zip({"index.jsp": "j"})})
    m = pk.module_infos(tmp_path, ["M/pom.xml"])[0]
    assert m.declared == ("dist/app.war",)
    assert pk.module_archives(tmp_path, m)[0] == tmp_path / "dist/app.war"


def test_java_files_on_the_classpath_are_listed_apart_with_their_source(tmp_path):
    src = "package a;\npublic class B {}\n"
    _write(tmp_path, {"W/pom.xml": _pom("w", "war"), "DEV/src/a/B.java": src, "DEV/src/a/Old.java": "class Old {}",
                      "W/target/w-1.0.war": _zip({"WEB-INF/classes/a/B.class": "cafe", "WEB-INF/classes/a/B.java": src,
                                                  "WEB-INF/classes/a/Old.java": "class Old {}"})})
    infos = pk.module_infos(tmp_path, ["W/pom.xml"])
    listing = pk.list_asis(tmp_path, infos, pk.ProjectFiles.walk(tmp_path), pk.Caps())
    assert listing["ignored"]["java-source"] == 2
    assert not any(e["path"].endswith(".java") for e in listing["entries"])      # never compared
    rows = {r["path"]: r for r in listing["java_sources"]}
    assert rows["a/B.java"]["source"] == "DEV/src/a/B.java" and rows["a/Old.java"]["source"] == "DEV/src/a/Old.java"
    assert {r["kind"] for r in rows.values()} == {"java"} and rows["a/B.java"]["artifact"] == "w-1.0.war"


def test_a_listing_without_java_files_has_no_java_key(tmp_path):
    _write(tmp_path, {"W/pom.xml": _pom("w", "war"), "W/target/w-1.0.war": _zip({"index.jsp": "j"})})
    listing = pk.list_asis(tmp_path, pk.module_infos(tmp_path, ["W/pom.xml"]), pk.ProjectFiles.walk(tmp_path),
                           pk.Caps())
    assert "java_sources" not in listing


def test_every_file_an_applied_upgrade_removed_is_found_replaced_and_others_are_still_compared():
    from sbmig.core.models import UpgradeInfo
    removed = ["APP/WEB/src/main/webapp/WEB-INF/web.xml", "APP/WEB/src/main/webapp/WEB-INF/action-servlet.xml"]
    up = UpgradeInfo(upgraded=True, removed=removed + ["./APP/WEB/src/main/webapp/WEB-INF/json-servlet.xml"])
    files = pk.upgrade_replaced_files(up)
    assert files == frozenset(removed + ["APP/WEB/src/main/webapp/WEB-INF/json-servlet.xml"])
    assert pk.upgrade_replaced_files(UpgradeInfo(upgraded=False, removed=removed)) == frozenset()
    assert pk.upgrade_replaced_files(None) == frozenset()

    def e(kind, path, src):
        return {"kind": kind, "path": path, "module": "APP/WEB", "sha256": "s", "source": src, "artifact": "w.war"}
    asis = {"entries": [e("descriptor", "WEB-INF/web.xml", removed[0]),
                        e("page", "WEB-INF/action-servlet.xml", removed[1]),
                        e("page", "WEB-INF/json-servlet.xml", "APP/WEB/src/main/webapp/WEB-INF/json-servlet.xml"),
                        e("page", "WEB-INF/other.xml", "APP/WEB/src/main/webapp/WEB-INF/other.xml"),
                        e("class", "a/B.class", "APP/WEB/src/main/webapp/WEB-INF/action-servlet.xml")]}
    found_by: list = []
    rec = pk.compare(asis, pk.ResultIndex(), replaced_files=files, found_by=found_by)
    assert rec.counts["page"] == {"asis": 3, "found": 2, "missing": 1} and rec.counts["descriptor"]["found"] == 1
    assert sorted(m.path for m in rec.missing) == ["WEB-INF/other.xml", "a/B.class"]     # a class is never credited
    assert {f["path"]: f["by"] for f in found_by}["WEB-INF/action-servlet.xml"] == pk.FOUND_BY_REPLACED
    # a removed file the result still has at its path is found by that path
    idx = pk.ResultIndex(web_paths={"WEB-INF/action-servlet.xml"})
    found_by = []
    pk.compare(asis, idx, replaced_files=files, found_by=found_by)
    assert {f["path"]: f["by"] for f in found_by}["WEB-INF/action-servlet.xml"] == "path"
    # without the new argument the record is what it was
    assert pk.compare(asis, pk.ResultIndex()).counts["page"]["missing"] == 3


def test_a_jar_under_web_inf_lib_that_is_an_upload_file_is_listed_with_its_source(tmp_path):
    vendor = _zip({"com/v/Box.class": "cafe"})
    resolved = _zip({"org/x/Y.class": "beef", "META-INF/maven/org.x/y/pom.properties": "groupId=org.x"})
    _write(tmp_path, {"W/pom.xml": _pom("w", "war"), "DEV/web/WEB-INF/lib/vendor.jar": vendor,
                      "W/target/w-1.0.war": _zip({"index.jsp": "j"})})
    # the archive must hold the jar bytes exactly
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("index.jsp", "j")
        z.writestr("WEB-INF/lib/vendor.jar", vendor)
        z.writestr("WEB-INF/lib/y-1.0.jar", resolved)
    (tmp_path / "W/target/w-1.0.war").write_bytes(buf.getvalue())
    listing = pk.list_asis(tmp_path, pk.module_infos(tmp_path, ["W/pom.xml"]), pk.ProjectFiles.walk(tmp_path),
                           pk.Caps())
    assert [(r["path"], r["source"], r["module"]) for r in listing["lib_files"]] == [
        ("WEB-INF/lib/vendor.jar", "DEV/web/WEB-INF/lib/vendor.jar", "W")]          # the resolved one stays a library
    assert "w-1.0.war!WEB-INF/lib/y-1.0.jar" in listing["third_party"]
    assert not any(e["path"].endswith(".jar") for e in listing["entries"])          # the packaging check is unchanged
