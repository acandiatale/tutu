"""The archive reader and the comparison of what the as-is artifacts held with what the result's artifacts hold:
layout evidence for mode `auto`, the main artifact of a module, the P4 rules per kind, the bounded list of missing
entries, and the reader's walls against hostile archives (many entries, a zip bomb ratio, `..` names, nesting)."""
from __future__ import annotations

import hashlib
import io
import os
import time
import zipfile
from pathlib import Path

import pytest

from sbmig.analyze import packaged as pk

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def _pom(aid: str, packaging: str = "jar", body: str = "", gid: str = "com.example", ver: str = "1.0") -> str:
    return (f'<?xml version="1.0"?><project {NS}><modelVersion>4.0.0</modelVersion><groupId>{gid}</groupId>'
            f"<artifactId>{aid}</artifactId><version>{ver}</version><packaging>{packaging}</packaging>{body}</project>")


def _zip(entries: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data.encode() if isinstance(data, str) else data)
    return buf.getvalue()


def _write(root: Path, files: dict[str, bytes | str]) -> None:
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data.encode() if isinstance(data, str) else data)


# ------------------------------------------------------------------ evidence
def test_evidence_names_each_nonstandard_layout_and_nothing_for_a_standard_pom(tmp_path):
    war = ("<build><sourceDirectory>src</sourceDirectory><resources><resource><directory>conf</directory></resource>"
           "</resources><plugins><plugin><artifactId>maven-war-plugin</artifactId><configuration>"
           "<warSourceDirectory>${project.basedir}/WebContent</warSourceDirectory><webResources><webResource>"
           "<directory>src</directory></webResource></webResources><webXml>cfg/web.xml</webXml></configuration>"
           "</plugin><plugin><artifactId>maven-antrun-plugin</artifactId></plugin>"
           "<plugin><artifactId>maven-compiler-plugin</artifactId><executions><execution><configuration>"
           "<compileSourceRoots><r>../x</r></compileSourceRoots></configuration></execution></executions></plugin>"
           "</plugins></build>")
    _write(tmp_path, {"APP/pom.xml": _pom("all", "pom", "<modules><module>../DEV</module><module>./EAR</module>"
                                                       "</modules>"),
                      "DEV/pom.xml": _pom("web", "war", war),
                      "STD/pom.xml": _pom("std", "war", "<build><sourceDirectory>${basedir}/src/main/java"
                                                        "</sourceDirectory></build>")})
    ev = pk.layout_evidence(tmp_path, ["APP/pom.xml", "DEV/pom.xml", "STD/pom.xml"], ["hollow-reactor", "x"])
    assert "APP/pom.xml: <module> ../DEV leaves its folder" in ev
    assert not any("./EAR" in e for e in ev)
    for want in ("DEV/pom.xml: <sourceDirectory> src", "DEV/pom.xml: <resource> directory conf",
                 "DEV/pom.xml: maven-war-plugin warSourceDirectory ${project.basedir}/WebContent",
                 "DEV/pom.xml: maven-war-plugin webResources", "DEV/pom.xml: maven-war-plugin webXml cfg/web.xml",
                 "DEV/pom.xml: maven-antrun-plugin", "DEV/pom.xml: maven-compiler-plugin compileSourceRoots",
                 "hollow-reactor"):
        assert want in ev
    assert not any(e.startswith("STD/") for e in ev) and "x" not in ev
    assert pk.layout_evidence(tmp_path, ["STD/pom.xml", "missing/pom.xml"]) == []


def test_profile_builds_and_plugin_management_count_as_evidence(tmp_path):
    body = ("<profiles><profile><id>p</id><build><pluginManagement><plugins><plugin>"
            "<artifactId>build-helper-maven-plugin</artifactId></plugin></plugins></pluginManagement></build>"
            "</profile></profiles>")
    _write(tmp_path, {"pom.xml": _pom("a", "jar", body)})
    assert pk.layout_evidence(tmp_path, ["pom.xml"]) == ["pom.xml: build-helper-maven-plugin"]


# ------------------------------------------------------------------ main artifact
def test_main_artifact_by_final_name_and_siblings_and_age(tmp_path):
    _write(tmp_path, {"m/pom.xml": _pom("web", "war", "<build><finalName>${project.artifactId}-app</finalName></build>"),
                      "m/target/web-app.war": _zip({"index.jsp": "x"}),
                      "m/target/web-app-sources.jar": _zip({"a": "b"}),
                      "m/target/original-web-app.war": _zip({"a": "b"}),
                      "m/target/kcm.jar": _zip({"a": "b"}),
                      "m/target/notes.txt": "x"})
    mod = pk.module_infos(tmp_path, ["m/pom.xml"])[0]
    assert mod.final_name == "web-app"
    main, others, _notes = pk.module_archives(tmp_path, mod)
    assert main is not None and main.name == "web-app.war"
    assert [o.name for o in others] == ["kcm.jar"]
    old = time.time() - 3600
    os.utime(tmp_path / "m/target/kcm.jar", (old, old))
    main, others, notes = pk.module_archives(tmp_path, mod, since=time.time() - 60)
    assert main is not None and others == [] and any("kcm.jar: older than the last build" in n for n in notes)


# ------------------------------------------------------------------ the comparison
def _asis_tree(tmp_path: Path) -> tuple[Path, list[pk.ModuleInfo], pk.ProjectFiles]:
    root = tmp_path / "asis"
    own_jar = _zip({"com/example/lib/Codes.class": b"c1", "lib.xml": "<x/>"})
    bundled = _zip({"vendor/Crypto.class": b"v"})
    third = _zip({"META-INF/maven/org.x/x-core/pom.properties": "version=1", "org/x/X.class": b"x"})
    plain = _zip({"org/y/Y.class": b"y", "y.properties": "y=1"})           # no pom.properties (like Spring's jars)
    _write(root, {
        "DEV/pom.xml": _pom("orders-web", "war", "<build><finalName>orders-web</finalName></build>"),
        "DEV/src/com/example/A.java": "class A {}",
        "DEV/lib-src/com/example/lib/Codes.java": "class Codes {}",
        "DEV/src/app.properties": "a=1",
        "DEV/src/ctxWeb.xml": "<beans id='web'/>",
        "DEV/WebContent/index.jsp": "<%= 1 %>",
        "DEV/WebContent/css/site.css": "body{}",
        "DEV/WebContent/WEB-INF/lib/vendor-crypto.jar": bundled,
        "DEV/target/orders-web.war": _zip({
            "META-INF/MANIFEST.MF": "Manifest-Version: 1.0",
            "META-INF/maven/com.example/orders-web/pom.properties": "v=1",
            "WEB-INF/classes/com/example/A.class": b"A",
            "WEB-INF/classes/com/example/A$1.class": b"A1",
            "WEB-INF/classes/com/example/A.java": "class A {}",
            "WEB-INF/classes/app.properties": "a=1",
            "WEB-INF/classes/applicationContext.xml": "<beans id='web'/>",
            "WEB-INF/classes/renamed.properties": "a=1",
            "WEB-INF/web.xml": "<web-app><servlet/></web-app>",
            "WEB-INF/config/action-servlet.xml": "<beans/>",
            "WEB-INF/lib/orders-lib.jar": own_jar,
            "WEB-INF/lib/vendor-crypto.jar": bundled,
            "WEB-INF/lib/x-core-1.jar": third,
            "WEB-INF/lib/y-2.jar": plain,
            "index.jsp": "<%= 1 %>",
            "css/site.css": "body{}",
        }),
        "DEV/target/orders-kcm.jar": _zip({"k": "k"}),
    })
    project = pk.ProjectFiles.walk(root)
    return root, pk.module_infos(root, ["DEV/pom.xml"]), project


def test_asis_listing_kinds_sources_and_what_is_never_required(tmp_path):
    root, mods, project = _asis_tree(tmp_path)
    assert "DEV/target/orders-web.war" not in project.sizes     # a module's target/ is not project content
    asis = pk.list_asis(root, mods, project, pk.Caps())
    by = {(e["kind"], e["path"]): e for e in asis["entries"]}
    assert asis["artifacts"] == ["DEV/target/orders-web.war"]
    assert by[("class", "com/example/A.class")]["source"] == "DEV/src/com/example/A.java"
    assert by[("class", "com/example/A$1.class")]["source"] == "DEV/src/com/example/A.java"
    # the same content under another name points at the file it came from
    assert by[("resource", "applicationContext.xml")]["source"] == "DEV/src/ctxWeb.xml"
    assert by[("page", "index.jsp")]["source"] == "DEV/WebContent/index.jsp"
    assert by[("page", "WEB-INF/config/action-servlet.xml")]["source"] == ""
    assert ("descriptor", "WEB-INF/web.xml") in by
    # a jar the build made itself is opened: its classes are on the as-is classpath
    assert by[("class", "com/example/lib/Codes.class")]["artifact"] == "orders-web.war!WEB-INF/lib/orders-lib.jar"
    assert ("resource", "lib.xml") in by
    # a bundled jar (its bytes are a project file), a jar with foreign Maven coordinates and a jar without
    # coordinates whose classes have no source in the project are third-party
    assert ("class", "vendor/Crypto.class") not in by and ("class", "org/x/X.class") not in by
    assert set(asis["third_party"]) == {"orders-web.war!WEB-INF/lib/vendor-crypto.jar",
                                        "orders-web.war!WEB-INF/lib/x-core-1.jar",
                                        "orders-web.war!WEB-INF/lib/y-2.jar"}
    assert ("resource", "y.properties") not in by
    assert by[("deliverable", "orders-kcm.jar")]["module"] == "DEV"
    assert asis["ignored"]["metadata"] == 2 and asis["ignored"]["java-source"] == 1
    assert not any(e["path"].endswith(".java") for e in asis["entries"])


def test_compare_rules_per_kind(tmp_path):
    root, mods, project = _asis_tree(tmp_path)
    asis = pk.list_asis(root, mods, project, pk.Caps())
    res = tmp_path / "res"
    lib = _zip({"META-INF/maven/com.example/orders-comp/pom.properties": "v=1",
                "com/example/A.class": b"A2", "META-INF/resources/css/site.css": "body{}"})
    _write(res, {
        "boot/pom.xml": _pom("orders-boot"),
        "comp/pom.xml": _pom("orders-comp"),
        "boot/target/orders-boot-1.0.jar": _zip({
            "BOOT-INF/classes/legacy-config/applicationContext.xml": "<other/>",
            "BOOT-INF/classes/somewhere/else.properties": "a=1",     # same bytes as app.properties
            "BOOT-INF/lib/orders-comp-1.0.jar": lib,
            "org/springframework/boot/loader/X.class": b"l"}),
        "comp/target/orders-comp-1.0.jar": lib,
        "comp/target/orders-kcm.jar": _zip({"k": "k"}),
    })
    idx = pk.index_result(res, pk.module_infos(res, ["boot/pom.xml", "comp/pom.xml"]), pk.Caps())
    assert idx.artifacts == ["boot/target/orders-boot-1.0.jar", "comp/target/orders-comp-1.0.jar"]
    sha = _sha
    # the run moved ctxWeb.xml to legacy-config/applicationContext.xml and app.properties elsewhere
    finals = {"DEV/src/ctxWeb.xml": [("boot/src/main/resources/legacy-config/applicationContext.xml", sha("<other/>"))],
              "DEV/src/app.properties": [("boot/src/main/resources/somewhere/else.properties", sha("a=1"))]}
    found_by: list = []
    rec = pk.compare(asis, idx, max_listed=200, mode="always", final_files=finals, found_by=found_by)
    assert rec.state == "missing"
    miss = {(m.kind, m.path) for m in rec.missing}
    assert ("class", "com/example/A.class") not in miss                      # same class path
    assert ("class", "com/example/A$1.class") in miss
    assert ("resource", "applicationContext.xml") not in miss                # followed to its final file
    assert ("resource", "app.properties") not in miss
    by = {(f["kind"], f["path"]): f["by"] for f in found_by}
    assert by[("resource", "applicationContext.xml")] == "moved" and by[("page", "css/site.css")] == "path"
    # without the origin map the same files are missing: no name or content shortcut
    bare = {(m.kind, m.path) for m in pk.compare(asis, idx).missing}
    assert ("resource", "applicationContext.xml") in bare and ("resource", "app.properties") in bare
    assert ("page", "css/site.css") not in miss                              # META-INF/resources/<path>
    assert ("page", "index.jsp") in miss and ("descriptor", "WEB-INF/web.xml") in miss
    assert ("deliverable", "orders-kcm.jar") not in miss
    assert rec.counts["descriptor"] == {"asis": 1, "found": 0, "missing": 1}
    assert sum(c["asis"] for c in rec.counts.values()) == len(asis["entries"])
    assert any(n.startswith("not compared: ") and "third-party library jars" in n for n in rec.notes)
    # the registrations generated from web.xml stand for the descriptor
    again = pk.compare(asis, idx, web_xml_registered=True)
    assert ("descriptor", "WEB-INF/web.xml") not in {(m.kind, m.path) for m in again.missing}


def test_everything_found_is_ok(tmp_path):
    root, mods, project = _asis_tree(tmp_path)
    asis = pk.list_asis(root, mods, project, pk.Caps())
    idx = pk.index_result(root, mods, pk.Caps(), project=project)
    rec = pk.compare(asis, idx)
    assert rec.state == "ok" and not rec.missing
    assert all(c["missing"] == 0 for c in rec.counts.values())


def test_missing_list_is_bounded_and_every_kind_and_folder_shows():
    entries = [{"kind": "resource", "path": f"r{i}.xml", "source": f"A/r{i}.xml", "module": "A"} for i in range(50)]
    entries += [{"kind": "page", "path": f"p{i}.jsp", "source": f"B/p{i}.jsp", "module": "B"} for i in range(50)]
    entries += [{"kind": "class", "path": "X.class", "source": "", "module": "C"},
                {"kind": "resource", "path": "z.xml", "source": "D/z.xml", "module": "D"}]
    rec = pk.compare({"entries": entries, "artifacts": ["a.war"]}, pk.ResultIndex(), max_listed=6)
    assert rec.state == "missing" and len(rec.missing) == 6
    assert {m.kind for m in rec.missing} == {"class", "resource", "page"}
    assert {m.source.split("/")[0] for m in rec.missing if m.source} | {"C"} == {"A", "B", "C", "D"}
    assert rec.counts["resource"]["missing"] == 51 and rec.counts["page"]["missing"] == 50
    assert "102 missing, 6 listed" in rec.notes


# ------------------------------------------------------------------ hostile archives
def test_too_many_entries_is_refused_before_the_directory_is_parsed(tmp_path):
    p = tmp_path / "many.jar"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_STORED) as z:
        for i in range(5000):
            z.writestr(f"e{i}.txt", b"")
    t0 = time.monotonic()
    with pytest.raises(pk.ArchiveError, match="more than 100 entries, over the cap"):
        pk._Scanner(pk.Caps(entries=100), set(), set(), pk.Listing()).scan_file(p, "many.jar")
    assert time.monotonic() - t0 < 2.0


def test_zip_bomb_entry_is_named_not_inflated(tmp_path):
    p = tmp_path / "bomb.jar"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("big.txt", b"\0" * (20 * 1024 * 1024))        # about 20 KB on disk
        z.writestr("ok.txt", b"fine")
    listing = pk.Listing()
    t0 = time.monotonic()
    pk._Scanner(pk.Caps(), set(), set(), listing).scan_file(p, "bomb.jar")
    assert time.monotonic() - t0 < 2.0
    big = next(i for i in listing.items if i.path == "big.txt")
    assert big.sha256 == "" and listing.unread == 1
    assert next(i for i in listing.items if i.path == "ok.txt").sha256 == hashlib.sha256(b"fine").hexdigest()


def test_entry_cap_counts_decompressed_bytes(tmp_path):
    p = tmp_path / "a.jar"
    p.write_bytes(_zip({"x.bin": os.urandom(4096)}))
    listing = pk.Listing()
    pk._Scanner(pk.Caps(entry_bytes=1024), set(), set(), listing).scan_file(p, "a.jar")
    assert listing.items[0].sha256 == "" and listing.unread == 1


def test_unsafe_names_are_skipped_and_nesting_stops_one_level_down(tmp_path):
    inner2 = _zip({"deep/D.class": b"d"})
    inner = _zip({"lib/inner2.jar": inner2, "I.class": b"i"})
    war = _zip({"../evil.jsp": "x", "/abs.jsp": "x", "C:/win.jsp": "x", "ok.jsp": "x",
                "WEB-INF/lib/own.jar": inner})
    ear = tmp_path / "app.ear"
    ear.write_bytes(_zip({"web.war": war, "lib/own2.jar": inner, "META-INF/application.xml": "<a/>"}))
    listing = pk.Listing()
    pk._Scanner(pk.Caps(), set(), set(), listing, project_class=lambda n: True).scan_file(ear, "app.ear")
    paths = {i.path for i in listing.items}
    assert "ok.jsp" in paths and "I.class" in paths
    assert not any("evil" in p or "abs" in p or "win" in p for p in paths)
    assert "deep/D.class" not in paths                                     # never two levels down
    assert listing.ignored.get("nested-two-levels", 0) >= 1
    assert any("unsafe name" in n for n in listing.notes)


def test_not_a_zip_is_an_archive_error(tmp_path):
    p = tmp_path / "broken.war"
    p.write_bytes(b"not a zip at all")
    with pytest.raises(pk.ArchiveError, match="not a readable archive"):
        pk._Scanner(pk.Caps(), set(), set(), pk.Listing()).scan_file(p, "broken.war")


def test_no_artifact_at_all_is_an_archive_error(tmp_path):
    _write(tmp_path, {"pom.xml": _pom("a")})
    with pytest.raises(pk.ArchiveError, match="left no artifact"):
        pk.list_asis(tmp_path, pk.module_infos(tmp_path, ["pom.xml"]), pk.ProjectFiles.walk(tmp_path), pk.Caps())


def test_an_entry_an_ear_repeats_belongs_to_the_module_that_built_it(tmp_path):
    war = _zip({"index.jsp": "x", "WEB-INF/web.xml": "<web-app/>"})
    _write(tmp_path, {"APP/EAR/pom.xml": _pom("app-ear", "ear"), "APP/EAR/target/app-ear-1.0.ear": _zip({"web.war": war}),
                      "DEV/pom.xml": _pom("web", "war"), "DEV/target/web-1.0.war": war})
    mods = pk.module_infos(tmp_path, ["APP/EAR/pom.xml", "DEV/pom.xml"])
    asis = pk.list_asis(tmp_path, mods, pk.ProjectFiles.walk(tmp_path), pk.Caps())
    page = next(e for e in asis["entries"] if e["path"] == "index.jsp")
    assert (page["module"], page["artifact"]) == ("DEV", "web-1.0.war")
    assert asis["artifacts"] == ["DEV/target/web-1.0.war", "APP/EAR/target/app-ear-1.0.ear"]


def _sha(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def test_a_moved_and_converted_jsp_is_found_and_missing_when_not_packaged():
    """A JSP the restructure moved into the front module and the jakarta rename changed: neither its path nor its
    bytes are in the result, but the file it became is."""
    asis = {"artifacts": ["shop.war"], "entries": [
        {"kind": "page", "path": "WEB-INF/views/notice/list.jsp", "sha256": _sha("<%@ page import='javax.x' %>"),
         "source": "src/main/webapp/WEB-INF/views/notice/list.jsp", "module": ""}]}
    final = "shop-front/src/main/resources/META-INF/resources/WEB-INF/jsp/views/notice/list.jsp"
    finals = {"src/main/webapp/WEB-INF/views/notice/list.jsp": [(final, _sha("<%@ page import='jakarta.x' %>"))]}
    packaged = pk.ResultIndex(artifacts=["shop-front.jar"],
                              cp_items=[("META-INF/resources/WEB-INF/jsp/views/notice/list.jsp",
                                         _sha("<%@ page import='jakarta.x' %>"))])
    packaged.cp_paths = {p for p, _ in packaged.cp_items}
    by: list = []
    assert pk.compare(asis, packaged, final_files=finals, found_by=by).state == "ok"
    assert by == [{"kind": "page", "path": "WEB-INF/views/notice/list.jsp", "by": "moved"}]
    not_packaged = pk.ResultIndex(artifacts=["shop-boot.war"], web_items=[("index.jsp", _sha("x"))])
    rec = pk.compare(asis, not_packaged, final_files=finals)
    assert rec.state == "missing" and rec.missing[0].path == "WEB-INF/views/notice/list.jsp"


def test_a_filtered_resource_is_found_by_its_final_path():
    asis = {"entries": [{"kind": "resource", "path": "config/app.properties", "sha256": _sha("v=${x}"),
                         "source": "src/main/resources/config/app.properties"}]}
    finals = {"src/main/resources/config/app.properties": [("back/src/main/resources/config/app.properties",
                                                            _sha("v=${x}"), [("cp", "config/app.properties")])]}
    idx = pk.ResultIndex(cp_items=[("config/app.properties", _sha("v=1"))])   # Maven filtering changed the bytes
    assert pk.compare(asis, idx, final_files=finals).state == "ok"


def test_two_context_files_against_one_legacy_copy_one_found_one_missing():
    asis = {"entries": [
        {"kind": "resource", "path": "config/a/context.xml", "sha256": _sha("a"), "source": "src/config/a/context.xml"},
        {"kind": "resource", "path": "config/b/context.xml", "sha256": _sha("b"), "source": "src/config/b/context.xml"}]}
    finals = {"src/config/a/context.xml": [("boot/src/main/resources/legacy-config/context.xml", _sha("a"))]}
    idx = pk.ResultIndex(cp_items=[("legacy-config/context.xml", _sha("a"))])
    rec = pk.compare(asis, idx, final_files=finals)
    assert [m.path for m in rec.missing] == ["config/b/context.xml"]


def test_an_unrelated_legacy_copy_of_the_same_name_finds_nothing():
    asis = {"entries": [{"kind": "resource", "path": "app.properties", "sha256": _sha("mine"),
                         "source": "src/app.properties"}]}
    idx = pk.ResultIndex(cp_items=[("legacy-config/app.properties", _sha("other"))])
    assert pk.compare(asis, idx, final_files={}).state == "missing"


def test_without_a_source_one_result_file_credits_one_entry():
    img = _sha("png")
    asis = {"entries": [{"kind": "page", "path": "img/a/logo.png", "sha256": img},
                        {"kind": "page", "path": "img/b/logo.png", "sha256": img}]}
    idx = pk.ResultIndex(cp_items=[("static/img/c/logo.png", img)])
    by: list = []
    rec = pk.compare(asis, idx, found_by=by)
    assert rec.counts["page"] == {"asis": 2, "found": 1, "missing": 1} and [f["by"] for f in by] == ["content"]
    assert pk.compare(asis, pk.ResultIndex(cp_items=[("static/img/c/logo.png", img),
                                                     ("static/img/d/logo.png", img)])).state == "ok"


def test_a_web_xml_that_declares_nothing_needs_no_carrying(tmp_path):
    assert pk.web_xml_declares_nothing(b'<?xml version="1.0"?><web-app version="3.1"><display-name>x</display-name>'
                                       b"</web-app>")
    assert not pk.web_xml_declares_nothing(b"<web-app><welcome-file-list/></web-app>")
    assert not pk.web_xml_declares_nothing(b"<web-app><context-param/></web-app>")
    assert not pk.web_xml_declares_nothing(b'<!DOCTYPE web-app [<!ENTITY e "x">]><web-app>&e;<servlet/></web-app>')
    assert not pk.web_xml_declares_nothing(b"<web-app><broken")
    war = tmp_path / "a.war"
    war.write_bytes(_zip({"WEB-INF/web.xml": '<web-app version="3.1"/>', "index.jsp": "x"}))
    listing = pk.Listing()
    pk._Scanner(pk.Caps(), set(), set(), listing).scan_file(war, "a.war")
    assert [i.empty for i in listing.items if i.role == "descriptor"] == [True]
    asis = {"entries": [{"kind": "descriptor", "path": "WEB-INF/web.xml", "empty": True},
                        {"kind": "descriptor", "path": "WEB-INF/web.xml"}]}
    rec = pk.compare(asis, pk.ResultIndex())
    assert rec.counts["descriptor"] == {"asis": 2, "found": 1, "missing": 1}


def test_unpin_removes_only_the_failing_version_in_the_module_chain(tmp_path):
    parent = _pom("parent", "pom", "<properties><w>2.2</w></properties><modules><module>web</module>"
                  "<module>other</module></modules><build><pluginManagement><plugins><plugin>"
                  "<artifactId>maven-war-plugin</artifactId><version>${w}</version></plugin></plugins>"
                  "</pluginManagement></build>")
    web = ('<?xml version="1.0"?><project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0'
           "</modelVersion><parent><groupId>com.example</groupId><artifactId>parent</artifactId><version>1.0</version>"
           "</parent><artifactId>web</artifactId><packaging>war</packaging><build><plugins><plugin>"
           "<artifactId>maven-war-plugin</artifactId><version>2.2</version></plugin><plugin><groupId>org.other"
           "</groupId><artifactId>maven-war-plugin</artifactId><version>2.2</version></plugin><plugin>"
           "<artifactId>maven-jar-plugin</artifactId><version>2.2</version></plugin></plugins></build></project>")
    other = _pom("other", "war", "<build><plugins><plugin><artifactId>maven-war-plugin</artifactId>"
                 "<version>2.2</version></plugin></plugins></build>")
    _write(tmp_path, {"pom.xml": parent, "web/pom.xml": web, "other/pom.xml": other})
    poms = ["pom.xml", "web/pom.xml", "other/pom.xml"]
    chain = pk.module_chain(tmp_path, poms, "web")
    assert chain == ["web/pom.xml", "pom.xml"]
    assert pk.unpin_plugin(tmp_path, chain, "maven-war-plugin", "3.0") == []          # another version stays
    removed = pk.unpin_plugin(tmp_path, chain, "maven-war-plugin", "2.2")
    assert removed == [("web/pom.xml", "2.2"), ("pom.xml", "${w}")]
    text = (tmp_path / "web/pom.xml").read_text(encoding="utf-8")
    assert text.count("<version>2.2</version>") == 2                                  # org.other and jar plugin keep
    assert "<version>2.2</version>" in (tmp_path / "other/pom.xml").read_text()       # not in the failing chain
    assert pk.module_chain(tmp_path, poms, "nobody") == []


def test_unpin_leaves_a_pom_with_a_doctype_alone(tmp_path):
    pom = ('<?xml version="1.0"?><!DOCTYPE project [<!ENTITY v "2.2">]><project><artifactId>a</artifactId>'
           "<build><plugins><plugin><artifactId>maven-war-plugin</artifactId><version>2.2</version></plugin>"
           "</plugins></build></project>")
    _write(tmp_path, {"pom.xml": pom})
    assert pk.unpin_plugin(tmp_path, ["pom.xml"], "maven-war-plugin", "2.2") == []
    assert (tmp_path / "pom.xml").read_text() == pom


def test_an_end_record_that_lies_about_the_count_is_still_capped(tmp_path):
    import struct
    p = tmp_path / "lie.war"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_STORED) as z:
        for i in range(3000):
            z.writestr(f"e{i}", b"")
    data = bytearray(p.read_bytes())
    i = data.rfind(b"PK\x05\x06")
    struct.pack_into("<HH", data, i + 8, 1, 1)
    p.write_bytes(bytes(data))
    with pytest.raises(pk.ArchiveError, match="more than 100 entries"):
        pk._Scanner(pk.Caps(entries=100), set(), set(), pk.Listing()).scan_file(p, "lie.war")
    broken = tmp_path / "broken.war"
    good = bytearray(_zip({"a": "b"}))
    j = good.rfind(b"PK\x05\x06")
    struct.pack_into("<I", good, j + 12, 5)                    # a directory size that does not add up
    broken.write_bytes(bytes(good))
    with pytest.raises(pk.ArchiveError, match="not a readable archive"):
        pk._Scanner(pk.Caps(), set(), set(), pk.Listing()).scan_file(broken, "broken.war")


def test_zip64_archives_are_counted(tmp_path):
    p = tmp_path / "z64.jar"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
        for i in range(70000):                                 # more than 0xFFFF: a ZIP64 end record
            z.writestr(f"e{i}", b"")
    listing = pk.Listing()
    pk._Scanner(pk.Caps(), set(), set(), listing).scan_file(p, "z64.jar")
    assert len(listing.items) == 70000
    with pytest.raises(pk.ArchiveError, match="more than 1000 entries"):
        pk._Scanner(pk.Caps(entries=1000), set(), set(), pk.Listing()).scan_file(p, "z64.jar")


def test_the_read_budget_lists_the_rest_by_name(tmp_path):
    p = tmp_path / "many.war"
    one = b"\0" * (1024 * 1024)
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(30):
            z.writestr(f"WEB-INF/classes/b{i}.bin", one)
    listing = pk.Listing()
    caps = pk.Caps(total_read_bytes=5 * 1024 * 1024, ratio=10 ** 9)
    t0 = time.monotonic()
    pk._Scanner(caps, set(), set(), listing).scan_file(p, "many.war")
    assert time.monotonic() - t0 < 2.0 and len(listing.items) == 30
    assert sum(1 for i in listing.items if i.sha256) <= 6 and listing.budget_hit == "the read budget"
    late = pk.Caps(deadline=time.monotonic() - 1, ratio=10 ** 9)
    l2 = pk.Listing()
    pk._Scanner(late, set(), set(), l2).scan_file(p, "many.war")
    assert l2.budget_hit == "the time limit" and not any(i.sha256 for i in l2.items)


def test_every_reason_is_a_listed_constant():
    assert len(set(pk.SKIP_WHYS)) == 6 and "ant-intake" in pk.SKIP_WHYS
    assert len(set(pk.UNKNOWN_HEADS)) == 9 and pk.UNKNOWN_PARTIAL in pk.UNKNOWN_HEADS
    assert all(pk.unknown_why(h, "x" * 400).startswith(h) and len(pk.unknown_why(h, "x" * 400)) == 300
               for h in pk.UNKNOWN_HEADS)
    import re as _re
    src = (Path(pk.__file__).parents[1] / "loop" / "orchestrator.py").read_text(encoding="utf-8")
    block = src[src.index("    def _packaging_observe("):src.index("    def _packaging_record(")]
    assert not _re.search(r'"why":\s*f?"', block)      # the orchestrator writes no reason text of its own


# ------------------------------------------------------------------ only what was compared is called missing
def _war_tree(tmp_path, project: dict, war: dict, name="asis"):
    root = tmp_path / name
    war = dict(war, **({} if "WEB-INF/web.xml" in war else {"WEB-INF/web.xml": "<web-app><servlet/></web-app>"}))
    _write(root, dict(project, **{"pom.xml": _pom("app", "war"), "target/app-1.0.war": _zip(war)}))
    return root, pk.module_infos(root, ["pom.xml"])


def test_an_entry_read_after_the_time_limit_gets_its_source_by_path_and_is_followed(tmp_path):
    jsp = "<%@ page import='javax.servlet.http.HttpSession' %>"
    root, mods = _war_tree(tmp_path, {"src/main/webapp/WEB-INF/views/list.jsp": jsp},
                           {"WEB-INF/web.xml": "<web-app><servlet/></web-app>", "WEB-INF/views/list.jsp": jsp})
    asis = pk.list_asis(root, mods, pk.ProjectFiles.walk(root), pk.Caps(deadline=time.monotonic() - 1))
    e = next(x for x in asis["entries"] if x["path"].endswith("list.jsp"))
    assert e["sha256"] == "" and e["unread"] == "the time limit"
    assert e["source"] == "src/main/webapp/WEB-INF/views/list.jsp"
    final = "front/src/main/resources/META-INF/resources/WEB-INF/jsp/views/list.jsp"
    finals = {e["source"]: [(final, _sha(jsp.replace("javax", "jakarta")),
                             [("cp", "META-INF/resources/WEB-INF/jsp/views/list.jsp")])]}
    idx = pk.ResultIndex(cp_items=[("META-INF/resources/WEB-INF/jsp/views/list.jsp", "x")], has_web_xml=True)
    assert pk.compare(asis, idx, final_files=finals).state == "ok"


def test_an_unread_entry_no_rule_finds_is_uncompared_never_missing(tmp_path):
    root, mods = _war_tree(tmp_path, {}, {"WEB-INF/web.xml": "<web-app><servlet/></web-app>", "a.jsp": "a",
                                          "WEB-INF/classes/x.properties": "x"})
    asis = pk.list_asis(root, mods, pk.ProjectFiles.walk(root), pk.Caps(deadline=time.monotonic() - 1))
    idx = pk.ResultIndex(has_web_xml=True, cp_items=[("x.properties", "h")])
    idx.cp_paths = {"x.properties"}
    rec = pk.compare(asis, idx)
    assert rec.state == "unknown" and rec.why == pk.UNKNOWN_PARTIAL + "1" and rec.missing == []
    assert rec.counts["page"] == {"asis": 1, "found": 0, "missing": 0, "uncompared": 1}
    assert any("not compared (listed by name only: the time limit)" in n for n in rec.notes)
    # something really missing beside it: the state is missing, the unread entry still is not
    asis["entries"].append({"kind": "page", "path": "b.jsp", "sha256": "s", "source": "", "module": ""})
    rec = pk.compare(asis, idx)
    assert rec.state == "missing" and [m.path for m in rec.missing] == ["b.jsp"]
    assert rec.counts["page"]["uncompared"] == 1


def test_a_filtered_web_inf_file_gets_its_source_by_path_and_is_followed(tmp_path):
    root, mods = _war_tree(tmp_path, {"src/main/webapp/WEB-INF/config/app.properties": "version=${project.version}"},
                           {"WEB-INF/config/app.properties": "version=1.0"})
    asis = pk.list_asis(root, mods, pk.ProjectFiles.walk(root), pk.Caps())
    e = asis["entries"][0]
    assert e["source"] == "src/main/webapp/WEB-INF/config/app.properties"
    finals = {e["source"]: [("boot/src/main/resources/asis-webinf/config/app.properties", _sha("x"),
                             [("cp", "asis-webinf/config/app.properties")])]}
    idx = pk.ResultIndex(cp_items=[("asis-webinf/config/app.properties", _sha("version=2.0"))], has_web_xml=True)
    assert pk.compare(asis, idx, final_files=finals).state == "ok"


def test_source_by_path_needs_exactly_one_candidate(tmp_path):
    body = ("<build><resources><resource><directory>conf</directory></resource><resource><directory>more</directory>"
            "</resource></resources></build>")
    root = tmp_path / "t"
    _write(root, {"pom.xml": _pom("app", "jar", body), "conf/a.properties": "1", "more/a.properties": "2",
                  "conf/b.properties": "3", "target/app-1.0.jar": _zip({"a.properties": "9", "b.properties": "8"})})
    asis = pk.list_asis(root, pk.module_infos(root, ["pom.xml"]), pk.ProjectFiles.walk(root), pk.Caps())
    src = {e["path"]: e["source"] for e in asis["entries"]}
    assert src == {"a.properties": "", "b.properties": "conf/b.properties"}


def test_maven_roots_follow_the_pom(tmp_path):
    body = ("<build><resources><resource><directory>${project.basedir}/conf</directory><targetPath>cfg"
            "</targetPath></resource></resources><plugins><plugin><artifactId>maven-war-plugin</artifactId>"
            "<configuration><warSourceDirectory>WebContent</warSourceDirectory><webResources><webResource>"
            "<directory>src</directory><targetPath>WEB-INF/classes</targetPath></webResource><webResource>"
            "<directory>../STATIC</directory></webResource></webResources></configuration></plugin></plugins></build>")
    _write(tmp_path, {"DEV/pom.xml": _pom("web", "war", body), "plain/pom.xml": _pom("p")})
    roots = pk.maven_roots(tmp_path, "DEV/pom.xml")
    assert ("DEV/conf", "cp", "cfg") in roots and ("DEV/WebContent", "web", "") in roots
    assert ("DEV/src", "cp", "") in roots and ("STATIC", "web", "") in roots
    assert ("DEV/src/main/resources", "cp", "") not in roots          # declared <resources> replace the default
    assert pk.mapped_paths("DEV/conf/a/x.xml", roots) == [("cp", "cfg/a/x.xml")]
    assert pk.mapped_paths("DEV/WebContent/WEB-INF/jsp/a.jsp", roots) == [("web", "WEB-INF/jsp/a.jsp")]
    assert pk.mapped_paths("DEV/other/x.xml", roots) == []
    plain = pk.maven_roots(tmp_path, "plain/pom.xml")
    assert ("plain/src/main/resources", "cp", "") in plain and ("plain/src/main/webapp", "web", "") in plain
    assert pk.module_of("DEV/WebContent/a.jsp", {"DEV", "plain"}) == "DEV"
    assert pk.module_of("x/y.txt", {"DEV"}) is None


def test_no_arbitrary_tail_finds_an_unrelated_file():
    """A settings file left in an unpackaged folder and a different file of the same name at the result's root."""
    asis = {"entries": [
        {"kind": "page", "path": "WEB-INF/config/app.properties", "sha256": _sha("db=asis"),
         "source": "src/main/webapp/WEB-INF/config/app.properties"},
        {"kind": "resource", "path": "config/ledger.properties", "sha256": _sha("ledger=asis"),
         "source": "DEV/src/config/ledger.properties"}]}
    finals = {"src/main/webapp/WEB-INF/config/app.properties":
              [("shop-back/src/main/webapp/WEB-INF/config/app.properties", _sha("db=asis"), [])],
              "DEV/src/config/ledger.properties": [("module/comp-jar/src/config/ledger.properties",
                                                    _sha("ledger=asis"), [])]}
    idx = pk.ResultIndex(cp_items=[("app.properties", _sha("unrelated=1")), ("ledger.properties", _sha("else"))])
    rec = pk.compare(asis, idx, final_files=finals)
    assert rec.state == "missing" and len(rec.missing) == 2


def test_one_packaged_image_credits_one_of_two_identical_as_is_copies(tmp_path):
    img = "PNG same bytes"
    root, mods = _war_tree(tmp_path, {"src/main/webapp/img/a/logo.png": img, "src/main/webapp/img/b/logo.png": img},
                           {"img/a/logo.png": img, "img/b/logo.png": img})
    asis = pk.list_asis(root, mods, pk.ProjectFiles.walk(root), pk.Caps())
    src = {e["path"]: e["source"] for e in asis["entries"] if e["kind"] == "page"}
    assert src == {"img/a/logo.png": "src/main/webapp/img/a/logo.png",
                   "img/b/logo.png": "src/main/webapp/img/b/logo.png"}         # each its own source
    finals = {s: [(f"front/src/main/resources/static/{p}", _sha(img), [("cp", f"static/{p}")])] for p, s in src.items()}
    idx = pk.ResultIndex(cp_items=[("static/img/c/logo.png", _sha(img))], has_web_xml=True)
    rec = pk.compare(asis, idx, final_files=finals)
    assert rec.counts["page"] == {"asis": 2, "found": 1, "missing": 1}


def test_a_web_xml_with_an_internal_subset_or_an_entity_declares_something():
    assert not pk.web_xml_declares_nothing(b'<!DOCTYPE web-app [<!ENTITY s "<servlet/>">]><web-app>&s;</web-app>')
    assert not pk.web_xml_declares_nothing(b'<!DOCTYPE web-app [<!ENTITY s SYSTEM "x.xml">]><web-app version="2.4">'
                                           b"&s;</web-app>")
    assert not pk.web_xml_declares_nothing(b'<!DOCTYPE web-app [ ]><web-app/>')
    assert pk.web_xml_declares_nothing(b'<!DOCTYPE web-app PUBLIC "-//Sun//DTD Web 2.3//EN" "web-app_2_3.dtd">'
                                       b"<web-app><display-name>x</display-name></web-app>")
    assert pk.web_xml_declares_nothing(b"<web-app><!-- <servlet/> --></web-app>")


def test_two_modules_with_the_failing_artifact_id_unpin_nothing(tmp_path):
    _write(tmp_path, {"web/pom.xml": _pom("web", "war", "<build><plugins><plugin><artifactId>maven-war-plugin"
                                         "</artifactId><version>2.2</version></plugin></plugins></build>"),
                      "x/web/pom.xml": _pom("web", "war", "", gid="h")})
    assert pk.module_chain(tmp_path, ["web/pom.xml", "x/web/pom.xml"], "web") == []


def test_a_result_file_matched_by_the_same_path_is_not_credited_again(tmp_path):
    """Two identical images with their own sources; the result serves only img/a at its path: one found, one missing."""
    img = "PNG same bytes"
    root, mods = _war_tree(tmp_path, {"src/main/webapp/img/a/logo.png": img, "src/main/webapp/img/b/logo.png": img},
                           {"img/a/logo.png": img, "img/b/logo.png": img})
    asis = pk.list_asis(root, mods, pk.ProjectFiles.walk(root), pk.Caps())
    src = {e["path"]: e["source"] for e in asis["entries"] if e["kind"] == "page"}
    finals = {s: [(f"front/src/main/resources/static/{p}", _sha(img), [("cp", f"static/{p}")])] for p, s in src.items()}
    idx = pk.ResultIndex(cp_items=[("static/img/a/logo.png", _sha(img))], has_web_xml=True)
    idx.cp_paths = {"static/img/a/logo.png"}
    by: list = []
    rec = pk.compare(asis, idx, final_files=finals, found_by=by)
    assert rec.counts["page"] == {"asis": 2, "found": 1, "missing": 1}
    assert [m.path for m in rec.missing] == ["img/b/logo.png"]
    assert {(f["path"], f["by"]) for f in by if f["kind"] == "page"} == {("img/a/logo.png", "path")}


def test_a_check_that_compared_nothing_is_never_ok():
    from sbmig.analyze.packaged import ResultIndex
    empty = pk.compare({"entries": [], "artifacts": ["target/a.jar"]}, ResultIndex(), mode="always")
    assert (empty.state, empty.why) == ("unknown", pk.UNKNOWN_EMPTY)
    asis = {"entries": [{"kind": "class", "path": "a/A.class", "sha256": "1", "module": ""}],
            "compile_error": "x.java:[1,1] boom", "compile_jdk": 21, "artifacts": ["target/a.jar"]}
    out = pk.compare(asis, ResultIndex(), mode="always")
    assert out.state == "unknown" and out.missing == []
    assert out.counts["class"] == {"asis": 1, "found": 0, "missing": 0, "uncompared": 1}
    assert pk.classes_uncompared(out.why) == ("21", "x.java:[1,1] boom")
    nothing = pk.compare({"entries": [], "compile_error": "", "compile_jdk": 8}, ResultIndex(), mode="always")
    assert nothing.state == "unknown" and pk.classes_uncompared(nothing.why) == ("8", "")
    assert nothing.counts["class"] == {"asis": 0, "found": 0, "missing": 0}


def test_no_class_file_and_classes_packaged_elsewhere_have_reasons_of_their_own():
    from sbmig.analyze.packaged import ResultIndex
    page = {"kind": "page", "path": "index.jsp", "sha256": "1", "module": ""}
    nc = pk.compare({"entries": [page], "compile_error": "", "compile_jdk": 21, "compile_no_class": [["web", 3]]},
                    ResultIndex(), mode="always")
    assert nc.state == "missing" and pk.classes_no_class(nc.why) == {"jdk": "21", "module": "web", "sources": 3,
                                                                     "more": 0}
    assert "first error" not in nc.why
    el = pk.compare({"entries": [page], "classes_elsewhere": [["", 1]]}, ResultIndex(), mode="always")
    assert el.state == "missing" and pk.classes_elsewhere(el.why) == {"module": "", "more": 0}
    assert pk.classes_uncompared(el.why) is None
    alone = pk.compare({"entries": [], "classes_elsewhere": [["a", 2], ["b", 1]]}, ResultIndex(), mode="always")
    assert alone.state == "unknown" and pk.classes_elsewhere(alone.why) == {"module": "a", "more": 1}
    note = pk.compare({"entries": [page], "compile_unreadable": ["x"]}, ResultIndex(), mode="always")
    assert any("decided by its log alone for 1 module(s)" in n for n in note.notes)
