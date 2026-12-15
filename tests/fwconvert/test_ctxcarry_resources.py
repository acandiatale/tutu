"""The other classpath files (docs/INTERFACES.md "v2.1z-ec"; the PM's decisions D1 to D9): every other regular file
under a classpath root is carried byte for byte to the same classpath path of the boot module, or named by one
`resource` row (excluded, collision, too-large, limit, unreadable, backup, mapper); what another part of the
conversion reads is neither carried nor named."""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

import pytest

from sbmig.fwconvert.carry import KIND_RESOURCE, WHY, CarriedBytes
from sbmig.fwconvert.ctxcarry import carry_context, load_context_rules
from sbmig.fwconvert.datasource import DatasourceScan

from tests.fwconvert.ctxcarry_helpers import BOOT, RES, beans, own_carry, web_xml, write

WEB = "src/main/webapp/WEB-INF/web.xml"
CTX = "src/main/resources/applicationContext.xml"
MARKER = "example-secret-marker-7f3a"


def run(root: Path, *, own=None, taken=frozenset(), rules=None, accounted=(), datasource=None):
    return carry_context(root, own or own_carry(), _fw(), datasource or DatasourceScan(), boot_module=BOOT,
                         taken=frozenset(taken), rules=rules, accounted=frozenset(accounted))


def _fw():
    from sbmig.fwconvert.carry import FrameworkTypes
    return FrameworkTypes(prefixes=("com.example.fw",))


def res_rows(r) -> list[tuple[str, str, str]]:
    return [(x.why, x.name, x.ref) for x in r.rows if x.kind == KIND_RESOURCE]


def data_of(r, path: str) -> bytes:
    hit = [f for f in r.files if f.path == path]
    assert len(hit) == 1, (path, [f.path for f in r.files])
    assert isinstance(hit[0], CarriedBytes)
    return hit[0].data


def table(**limits) -> dict:
    t = copy.deepcopy(load_context_rules())
    t["limits"].update(limits)
    return t


# ---- the measured shape -------------------------------------------------------------------------
def test_the_measured_files_are_carried_and_the_excluded_names_are_rows(tmp_path):
    write(tmp_path, {
        WEB: web_xml(),
        CTX: beans('  <bean id="codes" class="com.example.parcel.CodeTable"/>\n'),
        "src/main/resources/ehcache.xml": "<ehcache><cache name=\"exampleCache\"/></ehcache>\n",
        "src/main/resources/logback.xml": "<configuration/>\n",
        "src/main/resources/codes.properties": "code.N=normal\n",
        "src/main/resources/rules/parcel-rules.xml": "<rules><rule id=\"a\"/></rules>\n",
        "src/main/resources/application.properties": "example.greeting=hello\n",
        "src/main/resources/config/application-dev.yml": "a: 1\n",
        "src/main/resources/META-INF/MANIFEST.MF": "Manifest-Version: 1.0\n",
        "src/main/resources/META-INF/services/com.example.Spi": "com.example.Impl\n",
        "src/main/resources/static/app.txt": "x",
        "src/main/resources/META-INF/resources/page.txt": "x",
        "src/main/resources/templates/mail.txt": "hello\n",
    })
    r = run(tmp_path, own=own_carry(carried=["com.example.parcel.CodeTable"]))
    assert r.resources == [f"{RES}/{x}" for x in ("codes.properties", "ehcache.xml", "logback.xml",
                                                  "rules/parcel-rules.xml", "templates/mail.txt")]
    assert r.logging == ["logback.xml"]
    assert r.counts["resources"] == 5
    assert sorted(res_rows(r)) == sorted([
        ("excluded", "application.properties", "application*.properties"),
        ("excluded", "config/application-dev.yml", "config/application*.yml"),
        ("excluded", "META-INF/MANIFEST.MF", "META-INF/MANIFEST.MF"),
        ("excluded", "META-INF/services/com.example.Spi", "META-INF/services/**"),
        ("excluded", "static/app.txt", "static/**"),
        ("excluded", "META-INF/resources/page.txt", "META-INF/resources/**")])
    assert r.left_counts == {"resource:excluded": 6}
    assert r.sources[f"{RES}/ehcache.xml"] == "src/main/resources/ehcache.xml"
    assert all(f.text == "" for f in r.files if f.path in r.resources)


def test_bytes_are_kept_exactly(tmp_path):
    binary = bytes(range(256)) * 9
    legacy = "name=상품\r\n".encode("cp949")
    crlf = b"<a>\r\n  <b/>\r\n</a>\r\n"
    write(tmp_path, {WEB: web_xml(), CTX: beans(""), "src/main/resources/fonts/example.ttf": binary,
                     "src/main/resources/labels.properties": legacy, "src/main/resources/crlf.xml": crlf})
    r = run(tmp_path)
    assert data_of(r, f"{RES}/fonts/example.ttf") == binary
    assert data_of(r, f"{RES}/labels.properties") == legacy
    assert data_of(r, f"{RES}/crlf.xml") == crlf


# ---- the company shape ----------------------------------------------------------------------------
COMPANY = {
    "DEV/src/com/example/parcel/CodeTable.java": "package com.example.parcel;\npublic class CodeTable {}\n",
    "DEV/src/context-main.xml": beans('  <bean id="codes" class="com.example.parcel.CodeTable"/>\n'
                                      '  <bean id="cacheManager" class="com.example.fw.cache.ExampleCacheManager"/>\n'),
    "DEV/src/context-extra.xml": beans('  <bean id="other" class="com.example.parcel.CodeTable"/>\n'),
    "DEV/src/ehcache.xml": "<ehcache><cache name=\"exampleCache\"/></ehcache>\n",
    "DEV/src/logback.xml": "<configuration><!-- source --></configuration>\n",
    "DEV/src/com/example/parcel/rules.xml": "<rules/>\n",
    "DEV/WebContent/WEB-INF/web.xml": web_xml("classpath:context-main.xml classpath:context-extra.xml"),
    "DEV/WebContent/WEB-INF/classes/com/example/parcel/CodeTable.class": b"\xca\xfe\xba\xbe",
    "DEV/WebContent/WEB-INF/classes/ehcache.xml": "<ehcache><cache name=\"exampleCache\"/></ehcache>\n",
    "DEV/WebContent/WEB-INF/classes/logback.xml": "<configuration><!-- stale --></configuration>\n",
    "DEV/WebContent/WEB-INF/classes/only-here.properties": "a=1\n",
    "DEV/ui/src/config.json": "{}",
}


def test_the_company_shape_reads_the_java_source_folder_and_the_build_output_loses(tmp_path):
    write(tmp_path, COMPANY)
    own = own_carry(carried=["com.example.parcel.CodeTable"])
    own.source_roots = ["DEV/src"]
    r = run(tmp_path, own=own)
    assert r.counts["context_files"] == 2
    # the cache configuration is carried although its framework bean is left (carried means unchanged)
    assert ("bean", "framework-class") in {(x.kind, x.why) for x in r.rows}
    # every source-root file before any build-output file, shallow classpath paths first (R5)
    assert r.resources == [f"{RES}/{x}" for x in ("ehcache.xml", "logback.xml", "com/example/parcel/rules.xml",
                                                  "only-here.properties")]
    assert data_of(r, f"{RES}/logback.xml") == COMPANY["DEV/src/logback.xml"].encode()
    # equal bytes in the build output: one carry and no row; other bytes: a collision naming the kept file
    assert res_rows(r) == [("collision", "logback.xml", "DEV/src/logback.xml")]
    assert not any(p.endswith((".java", ".class", "config.json")) for p in r.resources)


def test_a_src_folder_counts_only_as_a_java_source_folder(tmp_path):
    write(tmp_path, {"DEV/src/com/example/A.java": "package com.example;\nclass A {}\n",
                     "DEV/src/notes.txt": "n",
                     "DEV/ui/src/main.config": "front-end",
                     "DEV/ui/src/app.xml": "<app/>"})
    own = own_carry()
    own.source_roots = ["DEV/src"]
    assert run(tmp_path, own=own).resources == [f"{RES}/notes.txt"]
    # without a plan, a src folder that holds a .java file
    assert run(tmp_path).resources == [f"{RES}/notes.txt"]
    own.source_roots = []
    assert run(tmp_path, own=own).resources == []


def test_backup_roots_are_skipped_beside_a_live_root_and_read_alone(tmp_path):
    write(tmp_path, {"DEV/src/com/example/A.java": "package com.example;\nclass A {}\n",
                     "DEV/src/live.txt": "l",
                     "DEV/backup/src/com/example/A.java": "package com.example;\nclass A {}\n",
                     "DEV/backup/src/old.txt": "o", "DEV/backup/src/old2.txt": "o"})
    own = own_carry()
    own.source_roots = ["DEV/src", "DEV/backup/src"]
    r = run(tmp_path, own=own)
    assert r.resources == [f"{RES}/live.txt"]
    assert res_rows(r) == [("backup", "DEV/backup/src", "3")]
    alone = tmp_path / "alone"
    write(alone, {"DEV/backup/src/com/example/A.java": "package com.example;\nclass A {}\n",
                  "DEV/backup/src/old.txt": "o"})
    own.source_roots = ["DEV/backup/src"]
    r = run(alone, own=own)
    assert r.resources == [f"{RES}/old.txt"] and res_rows(r) == []


# ---- what other parts account for -------------------------------------------------------------------
def test_accounted_files_and_the_datasource_files_are_neither_carried_nor_named(tmp_path):
    write(tmp_path, {WEB: web_xml(), CTX: beans(""),
                     "src/main/resources/service/a-service.xml": "<service/>",
                     "src/main/resources/sql/a.example_sql": "<queryMap/>",
                     "src/main/resources/jdbc.properties": f"jdbc.password={MARKER}\n",
                     "src/main/resources/lib/vendor.jar": b"PK",
                     "src/main/resources/x/Y.class": b"\xca\xfe"})
    ds = DatasourceScan()
    ds.info.source = "src/main/resources/jdbc.properties"
    ds.password_files = ["src/main/resources/jdbc.properties"]
    r = run(tmp_path, datasource=ds,
            accounted={"src/main/resources/service/a-service.xml", "src/main/resources/sql/a.example_sql"})
    assert r.resources == [] and res_rows(r) == []


def test_a_mapper_nobody_converts_is_a_row_and_a_converted_one_is_silent(tmp_path):
    write(tmp_path, {WEB: web_xml(), CTX: beans(""),
                     "src/main/resources/mapper/a.xml": '<mapper namespace="a"><select id="x"/></mapper>',
                     "src/main/resources/mybatis/b.xml": '<mapper namespace="b"/>',
                     "src/main/resources/mybatis-config.xml":
                         '<?xml version="1.0"?>\n<!DOCTYPE configuration PUBLIC "-//mybatis.org//DTD Config 3.0//EN" '
                         '"http://mybatis.org/dtd/mybatis-3-config.dtd">\n<configuration/>',
                     "src/main/resources/log4j2.xml": "<Configuration/>"})
    r = run(tmp_path, accounted={"src/main/resources/mybatis/b.xml"})
    assert sorted(res_rows(r)) == [("mapper", "mapper/a.xml", ""), ("mapper", "mybatis-config.xml", "")]
    assert r.resources == [f"{RES}/log4j2.xml"] and r.logging == ["log4j2.xml"]


def test_bean_files_keep_their_own_rows(tmp_path):
    write(tmp_path, {WEB: web_xml(), CTX: beans(""), "src/main/resources/unused-context.xml": beans("")})
    r = run(tmp_path)
    assert ("context", "not-declared") in {(x.kind, x.why) for x in r.rows}
    assert r.resources == [] and res_rows(r) == []


# ---- collisions --------------------------------------------------------------------------------------
def test_collisions_fold_case_and_catch_file_folder_clashes(tmp_path):
    write(tmp_path, {WEB: web_xml(), CTX: beans(""),
                     "src/main/resources/gen.txt": "mine",
                     "src/main/resources/mybatis": "a file where the result has a folder",
                     "src/main/resources/Codes.txt": "upper",
                     "src/main/webapp/WEB-INF/classes/codes.txt": "lower"})
    taken = {f"{RES}/GEN.txt", f"{RES}/mybatis/mapper/x.xml"}
    r = run(tmp_path, taken=taken)
    assert r.resources == [f"{RES}/Codes.txt"]
    assert sorted(res_rows(r)) == sorted([
        ("collision", "gen.txt", f"{RES}/GEN.txt"),
        ("collision", "mybatis", f"{RES}/mybatis/mapper/x.xml"),
        ("collision", "codes.txt", "src/main/resources/Codes.txt")])


def test_the_same_path_with_the_same_bytes_twice_is_one_carry(tmp_path):
    write(tmp_path, {"a/src/main/resources/x.txt": "same", "b/src/main/resources/x.txt": "same"})
    r = run(tmp_path)
    assert r.resources == [f"{RES}/x.txt"] and res_rows(r) == []


# ---- caps ---------------------------------------------------------------------------------------------
def test_a_huge_sparse_file_is_too_large_without_being_read(tmp_path):
    write(tmp_path, {"src/main/resources/small.txt": "s"})
    big = tmp_path / "src/main/resources/huge.bin"
    with open(big, "wb") as fh:
        fh.truncate(100 * 1024 ** 2)   # sparse: past the 8,192 KB cap, never read
    r = run(tmp_path)
    assert r.resources == [f"{RES}/small.txt"]
    assert res_rows(r) == [("too-large", "huge.bin", "")]


def test_ten_thousand_files_meet_the_count_cap_and_the_row_cap(tmp_path):
    files = {f"src/main/resources/d{i // 500:02d}/f{i:05d}.txt": "x" for i in range(10_000)}
    write(tmp_path, files)
    r = run(tmp_path)
    assert r.counts["resources"] == 5000 and len(r.resources) == 5000
    assert r.left_counts == {"resource:limit": 5000}
    assert len([x for x in r.rows if x.why == "limit"]) == 1000
    assert r.resources[-1] == f"{RES}/d09/f04999.txt"


def test_the_byte_cap_stops_every_later_file(tmp_path):
    write(tmp_path, {"src/main/resources/a.bin": b"a" * 600 * 1024, "src/main/resources/b.bin": b"b" * 600 * 1024,
                     "src/main/resources/c.bin": b"c"})
    t = table(max_resources_mb=1)
    r = run(tmp_path, rules=t)
    assert r.resources == [f"{RES}/a.bin"]
    assert res_rows(r) == [("limit", "b.bin", ""), ("limit", "c.bin", "")]


# ---- hostile input ---------------------------------------------------------------------------------------
@pytest.mark.skipif(sys.platform.startswith("win"), reason="links and FIFOs")
def test_links_and_special_files_are_unreadable_rows(tmp_path):
    outside = tmp_path / "outside"
    write(outside, {"secret.txt": MARKER, "dir/a.txt": MARKER})
    project = tmp_path / "project"
    write(project, {"src/main/resources/ok.txt": "ok"})
    os.symlink(outside / "secret.txt", project / "src/main/resources/link.txt")
    os.symlink(outside / "dir", project / "src/main/resources/linkdir")
    os.mkfifo(project / "src/main/resources/pipe")
    r = run(project)
    assert r.resources == [f"{RES}/ok.txt"]
    assert sorted(res_rows(r)) == [("unreadable", "link.txt", ""), ("unreadable", "linkdir", ""),
                                   ("unreadable", "pipe", "")]
    assert all(MARKER.encode() not in f.data for f in r.files)


@pytest.mark.skipif(sys.platform == "darwin" or sys.platform.startswith("win"),
                    reason="the file system refuses a name that is not UTF-8")
def test_a_name_that_is_not_utf8_is_an_unreadable_row(tmp_path):
    folder = tmp_path / "src/main/resources"
    folder.mkdir(parents=True)
    (folder / "ok.txt").write_text("ok")
    with open(os.path.join(os.fsencode(folder), b"bad\xff.txt"), "wb") as fh:
        fh.write(b"x")
    r = run(tmp_path)
    assert r.resources == [f"{RES}/ok.txt"]
    assert res_rows(r) == [("unreadable", "bad\\xff.txt", "")]
    json.dumps([x.as_dict() for x in r.rows], ensure_ascii=False).encode("utf-8")


def test_no_value_of_a_file_enters_a_row(tmp_path):
    write(tmp_path, {WEB: web_xml(), CTX: beans(""),
                     "src/main/resources/settings.properties": f"password={MARKER}\n",
                     "src/main/resources/application.properties": f"password={MARKER}\n",
                     "src/main/resources/huge.txt": MARKER * 100})
    r = run(tmp_path, rules=table(max_resource_kb=1))
    text = json.dumps([x.as_dict() for x in r.rows] + r.errors + r.skipped + r.resources + r.logging)
    assert MARKER not in text
    assert {w for w, _n, _r in res_rows(r)} == {"excluded", "too-large"}


# ---- the table ----------------------------------------------------------------------------------------
def test_a_table_without_the_section_takes_the_shipped_one_and_an_empty_list_means_none(tmp_path):
    write(tmp_path, {"src/main/resources/application.properties": "a=1\n"})
    t = load_context_rules()
    t.pop("resources")
    r = run(tmp_path, rules=t)
    assert res_rows(r) == [("excluded", "application.properties", "application*.properties")]
    t["resources"] = {"excluded": []}
    r = run(tmp_path, rules=t)
    assert r.resources == [f"{RES}/application.properties"] and res_rows(r) == []


def test_the_row_cap_and_the_reasons_are_knowledge():
    shipped = load_context_rules()
    assert shipped["limits"]["max_resource_kb"] == 8192 and shipped["limits"]["max_resources"] == 5000
    assert shipped["limits"]["max_resources_mb"] == 64 and shipped["limits"]["max_resource_rows"] == 1000
    assert WHY[KIND_RESOURCE] == ("excluded", "collision", "too-large", "limit", "unreadable", "backup", "mapper",
                                  "datasource-copy", "skipped-folder")


def test_a_tree_with_nothing_else_writes_no_resource_key(tmp_path):
    write(tmp_path, {WEB: web_xml(), CTX: beans('  <bean id="a" class="com.example.A"/>\n')})
    r = run(tmp_path, own=own_carry(carried=["com.example.A"]))
    assert "resources" not in r.counts and r.resources == [] and r.left_counts == {}


# ---- review round 1 (R1 to R8) ------------------------------------------------------------------------
PW = f"jdbc.url=jdbc:h2:mem:x\njdbc.password={MARKER}\n"


def _ds(rel: str) -> DatasourceScan:
    ds = DatasourceScan()
    ds.info.source = rel
    ds.password_files = [rel]
    return ds


@pytest.mark.parametrize(("stale", "rows"), [
    (PW, []),                                                                # the same bytes: no row
    ("jdbc.password=another-value\n", [("datasource-copy", "jdbc.properties", "")])])   # other bytes: S2
def test_a_build_output_copy_of_the_password_file_is_never_carried(tmp_path, stale, rows):
    write(tmp_path, {WEB: web_xml(), CTX: beans(""), "src/main/resources/jdbc.properties": PW,
                     "src/main/webapp/WEB-INF/classes/jdbc.properties": stale,
                     "src/main/webapp/WEB-INF/classes/X.class": b"\xca\xfe"})
    r = run(tmp_path, datasource=_ds("src/main/resources/jdbc.properties"))
    assert r.resources == [] and res_rows(r) == rows
    assert all(MARKER.encode() not in f.data for f in r.files)


def test_an_accounted_path_is_taken_at_every_root(tmp_path):
    write(tmp_path, {"src/main/resources/service/a-service.xml": "<service/>",
                     "src/main/webapp/WEB-INF/classes/service/a-service.xml": "<service>old</service>"})
    r = run(tmp_path, accounted={"src/main/resources/service/a-service.xml"})
    assert r.resources == [] and res_rows(r) == []


def test_a_renamed_copy_of_the_password_file_is_a_datasource_copy_row(tmp_path):
    write(tmp_path, {WEB: web_xml(), CTX: beans(""), "src/main/resources/jdbc.properties": PW,
                     "src/main/resources/jdbc.properties.orig": PW, "src/main/resources/same-size.txt": "x" * len(PW)})
    r = run(tmp_path, datasource=_ds("src/main/resources/jdbc.properties"))
    assert res_rows(r) == [("datasource-copy", "jdbc.properties.orig", "")]
    assert r.resources == [f"{RES}/same-size.txt"]


def test_folders_pruned_by_name_inside_a_classpath_folder_are_rows(tmp_path):
    write(tmp_path, {"src/main/resources/com/example/build/Messages.properties": "x=1\n",
                     "src/main/resources/com/example/target/codes.txt": "x",
                     "src/main/resources/.settings/app.conf": "x", "src/main/resources/CVS/notes.txt": "x",
                     "build/out.txt": "outside every classpath folder: no row"})
    r = run(tmp_path)
    # CVS is one of Maven's default excludes: never packaged, so no row (S3)
    assert sorted(res_rows(r)) == [("skipped-folder", ".settings", ""),
                                   ("skipped-folder", "com/example/build", ""),
                                   ("skipped-folder", "com/example/target", "")]
    assert r.resources == []


def test_a_java_file_the_class_carry_did_not_judge_is_a_classpath_file(tmp_path, monkeypatch):
    write(tmp_path, {"src/main/java/com/example/A.java": "package com.example;\nclass A {}\n",
                     "src/main/resources/templates/Gen.java": "// a template\n"})
    own = own_carry()
    own.source_roots = ["src/main/java"]
    own.java_sources = frozenset({"src/main/java/com/example/A.java"})
    r = run(tmp_path, own=own)
    assert r.resources == [f"{RES}/templates/Gen.java"] and res_rows(r) == []
    # a .java file in a source folder of the class carry that it did not judge: only past its candidate cap
    own.source_roots = ["src/main/java", "src/main/resources"]
    assert run(tmp_path, own=own).resources == [f"{RES}/templates/Gen.java"]
    monkeypatch.setattr("sbmig.fwconvert.owncarry.JAVA_CAP", 1)
    assert ("limit", "templates/Gen.java", "") in res_rows(run(tmp_path, own=own))


def test_a_build_output_file_never_wins_a_file_folder_clash(tmp_path):
    write(tmp_path, {"src/main/resources/rules/parcel-rules.xml": "<rules/>",
                     "src/main/resources/a.txt": "a",
                     "src/main/webapp/WEB-INF/classes/rules": "a file where the source has a folder",
                     "src/main/webapp/WEB-INF/classes/a.txt/inner.txt": "a folder where the source has a file",
                     "src/main/webapp/WEB-INF/classes/x.class": b"\xca\xfe"})
    r = run(tmp_path)
    assert r.resources == [f"{RES}/a.txt", f"{RES}/rules/parcel-rules.xml"]
    assert sorted(res_rows(r)) == [("collision", "a.txt/inner.txt", f"{RES}/a.txt"),
                                   ("collision", "rules", f"{RES}/rules/parcel-rules.xml")]


def test_the_limit_drops_the_deepest_files_first(tmp_path):
    files = {f"src/main/resources/many/d{i // 500:02d}/f{i:05d}.txt": "x" for i in range(10_000)}
    files.update({"src/main/resources/logback.xml": "<configuration/>",
                  "src/main/resources/messages_ko.properties": "m=1\n",
                  "src/main/resources/rules/parcel-rules.xml": "<rules/>"})
    write(tmp_path, files)
    r = run(tmp_path)
    for x in ("logback.xml", "messages_ko.properties", "rules/parcel-rules.xml"):
        assert f"{RES}/{x}" in r.resources
    assert r.left_counts == {"resource:limit": 5003}


def test_a_file_where_a_package_folder_or_a_class_of_the_module_is_is_a_collision(tmp_path):
    write(tmp_path, {"src/main/resources/com/example/util": "a file named like a package folder",
                     "src/main/resources/com/example/Gen.class.txt": "fine",
                     "src/main/resources/com/example/app/App.class/x.txt": "a folder where a class file is",
                     "src/main/resources/com/example/ok.txt": "a file inside a package folder is fine"})
    own = own_carry(carried=["com.example.util.WeightUtil"])
    r = run(tmp_path, own=own, taken={f"{BOOT}/src/main/java/com/example/app/App.java"})
    assert sorted(res_rows(r)) == [
        ("collision", "com/example/app/App.class/x.txt", f"{BOOT}/src/main/java/com/example/app/App.java"),
        ("collision", "com/example/util", f"{BOOT}/src/main/java/com/example/util/WeightUtil.java")]
    assert sorted(r.resources) == [f"{RES}/com/example/Gen.class.txt", f"{RES}/com/example/ok.txt"]


def test_a_folder_ending_in_webinf_classes_is_no_root_unless_it_is_that_folder(tmp_path):
    write(tmp_path, {"web/XWEB-INF/classes/a.txt": "x", "web/WEB-INF/classes/b.txt": "y"})
    r = run(tmp_path)
    assert r.resources == [f"{RES}/b.txt"]


def test_the_backup_row_counts_regular_files_only(tmp_path):
    write(tmp_path, {"DEV/src/com/example/A.java": "package com.example;\nclass A {}\n",
                     "DEV/backup/src/old.txt": "o"})
    os.symlink(tmp_path / "DEV/backup/src/old.txt", tmp_path / "DEV/backup/src/link.txt")
    own = own_carry()
    own.source_roots = ["DEV/src", "DEV/backup/src"]
    r = run(tmp_path, own=own)
    assert ("backup", "DEV/backup/src", "1") in res_rows(r)



# ---- review round 2 (S1 to S4) ------------------------------------------------------------------------
# the reviewer's blocker tree (company shape; a stale `jdbc-old.properties` in WEB-INF/classes sorts before the real
# `DEV/src/jdbc.properties`, so the scan takes the password key from the stale file); the names git ignores are made
# by the test
REVIEW_TREE = Path(__file__).parent / "data" / "resources_blocker"


def _secret_ds(source: str, files: list[str], keys: list[str]) -> DatasourceScan:
    ds = DatasourceScan()
    ds.info.source = source
    ds.password_files = list(files)
    ds.secret_keys = list(keys)
    return ds


@pytest.mark.parametrize("real_name", ["jdbc.properties", "db/connection-settings.properties"])
def test_a_file_that_defines_the_password_key_is_never_carried(tmp_path, real_name):
    """The reviewer's blocker: the scan took the password from a stale twin; the real file must not be carried."""
    write(tmp_path, {
        "DEV/src/com/example/A.java": "package com.example;\nclass A {}\n",
        "DEV/src/parcel-datasource.xml": beans('  <bean id="dataSource" class="org.apache.commons.dbcp2.BasicDataSource">'
                                               '<property name="password" value="${jdbc.password}"/></bean>\n'),
        f"DEV/src/{real_name}": f"jdbc.url=jdbc:h2:mem:x\njdbc.password={MARKER}\n",
        "DEV/WebContent/WEB-INF/classes/jdbc-old.properties": "jdbc.password=an-older-made-up-value\n",
        "DEV/WebContent/WEB-INF/classes/A.class": b"\xca\xfe"})
    own = own_carry()
    own.source_roots = ["DEV/src"]
    ds = _secret_ds("DEV/src/parcel-datasource.xml",
                    ["DEV/src/parcel-datasource.xml", "DEV/WebContent/WEB-INF/classes/jdbc-old.properties"],
                    ["jdbc.password"])
    r = run(tmp_path, own=own, datasource=ds)
    assert ("datasource-copy", real_name, "") in res_rows(r)
    assert all(MARKER.encode() not in f.data for f in r.files)


def test_the_scan_names_the_secret_keys_and_never_their_values(tmp_path):
    from sbmig.fwconvert.datasource import scan_datasource
    from tests.fwconvert.ctxcarry_helpers import RULES
    write(tmp_path, {
        "ds-context.xml": beans('  <bean id="dataSource" class="org.apache.commons.dbcp2.BasicDataSource">'
                                '<property name="url" value="${db.url}"/><property name="password" value="${db.pw}"/>'
                                '</bean>\n'),
        "a.properties": f"db.url=jdbc:h2:mem:x\ndb.pw=${{db.inner}}\ndb.inner={MARKER}\n"})
    scan = scan_datasource(tmp_path, ["ds-context.xml", "a.properties"], RULES)
    assert scan.secret_keys == ["db.pw", "db.inner"]
    assert MARKER not in repr(scan)


def _convert_review_tree(tmp_path, files: dict | None = None):
    import shutil
    from sbmig.fwconvert.model import ConvertOptions
    from sbmig.fwconvert.pipeline import convert_project
    from sbmig.fwconvert.rules import load_rules
    src = tmp_path / "src"
    shutil.copytree(REVIEW_TREE, src)
    write(src, files or {})
    rules = load_rules("Example", {"naming": {"package_root": "com.example.parcel", "domains": [],
                                              "default_domain": ""}})
    opts = ConvertOptions(source_name="parcel", override="parcelApp", group_id="com.example.parcel",
                          boot_version="4.1.0", versions={"org.mybatis.spring.boot:mybatis-spring-boot-starter": "3.0.4"},
                          jdbc_drivers={"h2": "com.h2database:h2"}, force=True, carry_own=True)
    out = tmp_path / "out"
    return convert_project(src, out, rules, opts), out


def _marked(out: Path, marker: bytes) -> list[Path]:
    return [p for p in out.rglob("*") if p.is_file() and marker in p.read_bytes()]


def test_the_reviewers_blocker_tree(tmp_path):
    res, out = _convert_review_tree(tmp_path, {"DEV/src/.DS_Store": "x", "DEV/src/codes.properties~": "k=v\n",
                                               "DEV/src/CVS/Entries": "x"})
    rows = {(x.why, x.name) for x in res.context.rows if x.kind == "resource"}
    assert ("datasource-copy", "jdbc.properties") in rows
    assert [p for p in out.rglob("*") if p.is_file() and b"co-review-secret-77" in p.read_bytes()] == []
    # Maven's default excludes: neither carried nor named (S3)
    assert not any(p.endswith((".DS_Store", "codes.properties~")) for p in res.context.resources)
    assert not any(n.endswith((".DS_Store", "~")) or n == "CVS" for _w, n in rows)


def test_maven_default_excludes_are_neither_carried_nor_named(tmp_path):
    files = {"src/main/resources/.DS_Store": b"\x00\x01", "src/main/resources/codes.properties~": "x=1\n",
             "src/main/resources/#notes#": "x", "src/main/resources/._codes.properties": "x",
             "src/main/resources/SCCS/s.codes": "x",
             "src/main/resources/node_modules/a.js": "x", "src/main/resources/keep.txt": "k"}
    files.update({f"src/main/resources/com/example/p{i:03d}/CVS/Entries": "x" for i in range(300)})
    files.update({f"src/main/resources/com/example/p{i:03d}/m.txt": "m" for i in range(300)})
    write(tmp_path, files)
    r = run(tmp_path)
    assert res_rows(r) == [("skipped-folder", "node_modules", "")]
    assert f"{RES}/keep.txt" in r.resources and len(r.resources) == 301
    assert not any(p.endswith(("~", ".DS_Store", "#")) or "/SCCS/" in p or "/._" in p for p in r.resources)


def test_the_name_matcher_is_linear_and_exact():
    from sbmig.fwconvert.rescarry import name_match
    assert name_match("*~", "codes.properties~") and not name_match("*~", "codes.properties")
    assert name_match("#*#", "#a#") and not name_match("#*#", "#a")
    assert name_match(".#*", ".#lock") and name_match("._*", "._x") and name_match("%*%", "%x%")
    assert not name_match(".DS_Store", ".ds_store")
    import time
    t = time.monotonic()
    assert not name_match("*a*a*a*a*b", "a" * 5000)
    assert time.monotonic() - t < 2


def test_a_source_root_at_the_project_root_does_not_turn_java_files_into_limit_rows(tmp_path):
    write(tmp_path, {"com/example/A.java": "package com.example;\nclass A {}\n",
                     "src/main/resources/templates/Gen.java": "// a template\n"})
    own = own_carry()
    own.source_roots = [""]
    own.java_sources = frozenset({"com/example/A.java"})
    r = run(tmp_path, own=own)
    assert r.resources == [f"{RES}/templates/Gen.java"] and res_rows(r) == []



# ---- review round 3 (T1 to T3) ------------------------------------------------------------------------
SECRET = b"co-review-secret-77"
PLAIN = b"jdbc.driver=org.h2.Driver\njdbc.user=sa\n"
# the real file (DEV/src/jdbc.properties) and the stale twin that wins the scan (it sorts first); the real file
# defines only the key the secret came from by its route, not jdbc.password
ROUTES = {
    "password in the URL": (b"jdbc.url=jdbc:h2:mem:co;USER=sa;PASSWORD=" + SECRET + b"\n" + PLAIN,
                            b"jdbc.url=jdbc:h2:mem:co;USER=sa;PASSWORD=older78\njdbc.password=x\n"),
    "user information in the URL": (b"jdbc.url=jdbc:postgresql://sa:" + SECRET + b"@db.example/x\n" + PLAIN,
                                    b"jdbc.url=jdbc:postgresql://sa:older78@db.example/x\njdbc.password=x\n"),
    "a user value that is not a plain name": (b"jdbc.user=sa/" + SECRET + b"\njdbc.url=jdbc:h2:mem:co\n",
                                              b"jdbc.user=sa/older78\njdbc.password=x\njdbc.url=jdbc:h2:mem:co\n"),
}


@pytest.mark.parametrize("route", list(ROUTES))
def test_a_file_that_defines_the_url_or_user_key_a_secret_came_from_is_never_carried(tmp_path, route):
    real, stale = ROUTES[route]
    res, out = _convert_review_tree(tmp_path, {"DEV/src/jdbc.properties": real,
                                               "DEV/WebContent/WEB-INF/classes/jdbc-old.properties": stale})
    rows = {(x.why, x.name) for x in res.context.rows if x.kind == "resource"}
    assert ("datasource-copy", "jdbc.properties") in rows
    assert _marked(out, SECRET) == []


KEY_FORMS = {
    "a key continued over two lines": b"jdbc.pass\\\n    word=" + SECRET + b"\n",
    "an escaped dot in the key": b"jdbc\\.password=" + SECRET + b"\n",
    "a unicode escape in the key": b"jdbc\\u002epassword=" + SECRET + b"\n",
}


@pytest.mark.parametrize("form", list(KEY_FORMS))
def test_a_password_key_written_with_an_escape_is_found(tmp_path, form):
    res, out = _convert_review_tree(tmp_path, {"DEV/src/jdbc.properties": KEY_FORMS[form]})
    rows = {(x.why, x.name) for x in res.context.rows if x.kind == "resource"}
    assert ("datasource-copy", "jdbc.properties") in rows
    assert _marked(out, SECRET) == []


def test_over_one_megabyte_the_plain_key_name_is_still_required(tmp_path):
    from sbmig.fwconvert.rescarry import PARSE_ALWAYS_BYTES, _Step
    pad = b"# pad\n" * (PARSE_ALWAYS_BYTES // 6 + 1)
    assert _Step._defines(b"jdbc\\u002epassword=x\n", ["jdbc.password"])
    assert not _Step._defines(pad + b"jdbc\\u002epassword=x\n", ["jdbc.password"])
    assert _Step._defines(pad + b"jdbc.password=x\n", ["jdbc.password"])


PLEXUS_3_6_NAMES = ["*~", "#*#", ".#*", "%*%", "._*", "CVS", ".cvsignore", "RCS", "SCCS", "vssver.scc", "project.pj",
                    ".svn", ".arch-ids", ".bzr", ".MySCMServerInfo", ".DS_Store", ".metadata", ".hg", ".git",
                    "BitKeeper", "ChangeSet", "_darcs", ".darcsrepo", "-darcs-backup*", ".darcs-temp-mail"]
PLEXUS_3_6_FOLDERS = ["CVS", "RCS", "SCCS", ".svn", ".arch-ids", ".bzr", ".metadata", ".hg", ".git", "BitKeeper",
                      "ChangeSet", "_darcs", ".darcsrepo"]


def test_the_default_excludes_are_exactly_plexus_utils_3_6():
    res = load_context_rules()["resources"]
    assert res["maven_excluded_names"] == PLEXUS_3_6_NAMES
    assert res["maven_excluded_folders"] == PLEXUS_3_6_FOLDERS


def test_maven_excludes_files_and_folders_as_plexus_does(tmp_path):
    out_names = ["CVS", ".svn", ".git", "RCS", "SCCS", ".hg", ".bzr", ".metadata", "_darcs"]
    files = {f"src/main/resources/files/{n}": "x" for n in out_names}
    files.update({f"src/main/resources/{d}/inner.txt": "x" for d in ("BitKeeper", "ChangeSet", ".darcsrepo")})
    kept = [".gitattributes", ".gitmodules", ".gitignore", ".hgignore", ".hgtags", ".hgsub", ".hgsubstate",
            ".bzrignore", ".make.state", ".nse_depinfo", "=RELEASE-ID", "=meta-update", "=update"]
    files.update({f"src/main/resources/kept/{n}": "x" for n in kept})
    files.update({"src/main/resources/.DS_Store/inner.txt": "x", "src/main/resources/dir~/inner.txt": "x"})
    write(tmp_path, files)
    r = run(tmp_path)
    assert res_rows(r) == []
    assert sorted(r.resources) == sorted([f"{RES}/kept/{n}" for n in kept]
                                         + [f"{RES}/.DS_Store/inner.txt", f"{RES}/dir~/inner.txt"])
