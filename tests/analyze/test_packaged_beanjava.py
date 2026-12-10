"""The packaging check after the bean-definitions step (docs/INTERFACES.md "v2.1z-dv", follow-up 1): an as-is entry
whose source is an XML file the step deleted on purpose is `accounted` (neither missing nor found, its own found-by
word); a file the step only reduced is still followed as before; without `accounted` the record is unchanged."""
from __future__ import annotations

from sbmig.analyze import packaged as pk

from .test_packaged import _asis_tree, _pom, _sha, _write, _zip

JAVA = "boot/src/main/java/com/example/CtxWebBeanConfig.java"


def _result(tmp_path, ctx: str | None):
    res = tmp_path / "res"
    jar = {"BOOT-INF/classes/app.properties": "a=1"}
    if ctx is not None:
        jar["BOOT-INF/classes/legacy-config/applicationContext.xml"] = ctx
    _write(res, {"boot/pom.xml": _pom("orders-boot"), "boot/target/orders-boot-1.0.jar": _zip(jar)})
    return pk.index_result(res, pk.module_infos(res, ["boot/pom.xml"]), pk.Caps())


def test_a_deleted_xml_is_accounted_never_missing_and_never_found(tmp_path):
    root, mods, project = _asis_tree(tmp_path)
    asis = pk.list_asis(root, mods, project, pk.Caps())
    idx = _result(tmp_path, None)                           # the step deleted the copy of ctxWeb.xml
    found_by: list = []
    rec = pk.compare(asis, idx, found_by=found_by, accounted={"DEV/src/ctxWeb.xml": [JAVA]})
    miss = {(m.kind, m.path) for m in rec.missing}
    assert ("resource", "applicationContext.xml") not in miss
    assert rec.counts["resource"]["accounted"] == 1
    c = rec.counts["resource"]
    assert c["asis"] == c["found"] + c["missing"] + c["accounted"] + c.get("uncompared", 0)
    by = {(f["kind"], f["path"]): f["by"] for f in found_by}
    assert by[("resource", "applicationContext.xml")] == pk.FOUND_BY_MOVED == "moved-to-java"
    # the same comparison without the step's record calls it missing, as before
    bare = pk.compare(asis, idx)
    assert ("resource", "applicationContext.xml") in {(m.kind, m.path) for m in bare.missing}
    assert all("accounted" not in v for v in bare.counts.values())


def test_without_accounted_the_record_is_byte_identical(tmp_path):
    root, mods, project = _asis_tree(tmp_path)
    asis = pk.list_asis(root, mods, project, pk.Caps())
    idx = _result(tmp_path, None)
    base = pk.compare(asis, idx, mode="always").model_dump_json()
    assert pk.compare(asis, idx, mode="always", accounted=None).model_dump_json() == base
    assert pk.compare(asis, idx, mode="always", accounted={}).model_dump_json() == base
    # a name that is no entry's source changes nothing either
    assert pk.compare(asis, idx, mode="always", accounted={"DEV/src/other.xml": [JAVA]}).model_dump_json() == base


def test_a_reduced_file_with_changed_bytes_is_still_followed_and_not_missing(tmp_path):
    root, mods, project = _asis_tree(tmp_path)
    asis = pk.list_asis(root, mods, project, pk.Caps())
    reduced = "<beans id='web'><!-- the moved definitions were cut --></beans>"
    idx = _result(tmp_path, reduced)
    finals = {"DEV/src/ctxWeb.xml": [("boot/src/main/resources/legacy-config/applicationContext.xml", _sha(reduced))]}
    found_by: list = []
    rec = pk.compare(asis, idx, final_files=finals, found_by=found_by, accounted={})
    assert ("resource", "applicationContext.xml") not in {(m.kind, m.path) for m in rec.missing}
    by = {(f["kind"], f["path"]): f["by"] for f in found_by}
    assert by[("resource", "applicationContext.xml")] == "moved"
