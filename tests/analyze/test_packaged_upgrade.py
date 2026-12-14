"""The packaging check on a framework-upgrade run (docs/INTERFACES.md "v2.1z-ea"): the as-is `web.xml` the upgrade
removed and replaced is found `registered` by FOLLOWING THE FILE (the entry's source is the removed path), never by a
run-wide switch; another module's `web.xml` is still compared; a run without an applied upgrade is unchanged."""
from __future__ import annotations

from sbmig.analyze import packaged as pk
from sbmig.core.models import UpgradeInfo

DEV_XML = "DEV/WebContent/WEB-INF/web.xml"
ADMIN_XML = "ADMIN/WebContent/WEB-INF/web.xml"


def _entry(module: str, source: str | None) -> dict:
    e = {"kind": "descriptor", "path": "WEB-INF/web.xml", "artifact": f"{module.lower()}.war", "module": module,
         "sha256": "x" * 64}
    if source is not None:
        e["source"] = source
    return e


def _asis(*entries: dict) -> dict:
    return {"entries": list(entries), "artifacts": [f"{e['module']}/target/{e['artifact']}" for e in entries]}


def test_the_replaced_web_xml_is_found_registered_and_the_check_is_ok():
    found_by: list = []
    rec = pk.compare(_asis(_entry("DEV", DEV_XML)), pk.ResultIndex(), found_by=found_by,
                     web_xml_replaced=frozenset({DEV_XML}))
    assert rec.state == "ok" and rec.missing == []
    assert rec.counts["descriptor"] == {"asis": 1, "found": 1, "missing": 0}
    assert found_by == [{"kind": "descriptor", "path": "WEB-INF/web.xml", "by": "registered"}]
    # the same comparison without the upgrade's record: missing, as before
    bare = pk.compare(_asis(_entry("DEV", DEV_XML)), pk.ResultIndex())
    assert bare.state == "missing" and [(m.kind, m.source) for m in bare.missing] == [("descriptor", DEV_XML)]


def test_another_modules_web_xml_the_upgrade_did_not_replace_is_still_compared():
    found_by: list = []
    rec = pk.compare(_asis(_entry("DEV", DEV_XML), _entry("ADMIN", ADMIN_XML)), pk.ResultIndex(),
                     found_by=found_by, web_xml_replaced={DEV_XML})
    assert rec.state == "missing"
    assert [(m.module, m.source) for m in rec.missing] == [("ADMIN", ADMIN_XML)]
    assert rec.counts["descriptor"] == {"asis": 2, "found": 1, "missing": 1}
    assert [f["by"] for f in found_by] == ["registered"]


def test_an_entry_without_a_source_is_not_credited_by_the_upgrade():
    rec = pk.compare(_asis(_entry("DEV", None)), pk.ResultIndex(), web_xml_replaced={DEV_XML})
    assert rec.state == "missing" and rec.counts["descriptor"]["missing"] == 1


def test_an_unread_entry_stays_uncompared_unless_it_is_the_replaced_file():
    unread = dict(_entry("ADMIN", ADMIN_XML), unread="entry-bytes")
    rec = pk.compare(_asis(_entry("DEV", DEV_XML), unread), pk.ResultIndex(), web_xml_replaced={DEV_XML})
    assert rec.state == "unknown" and rec.counts["descriptor"] == {"asis": 2, "found": 1, "missing": 0,
                                                                   "uncompared": 1}


def test_without_the_upgrades_record_the_record_is_byte_identical():
    asis = _asis(_entry("DEV", DEV_XML), _entry("ADMIN", ADMIN_XML))
    base = pk.compare(asis, pk.ResultIndex(), mode="auto").model_dump_json()
    for replaced in (None, frozenset(), [], {"DEV/WebContent/WEB-INF/other.xml"}, {"OTHER/WEB-INF/web.xml"}):
        assert pk.compare(asis, pk.ResultIndex(), mode="auto", web_xml_replaced=replaced).model_dump_json() == base


def test_the_full_migrations_switch_is_unchanged_and_still_run_wide():
    asis = _asis(_entry("DEV", DEV_XML), _entry("ADMIN", ADMIN_XML))
    found_by: list = []
    rec = pk.compare(asis, pk.ResultIndex(), web_xml_registered=True, found_by=found_by)
    assert rec.state == "ok" and rec.counts["descriptor"] == {"asis": 2, "found": 2, "missing": 0}
    assert [f["by"] for f in found_by] == ["registered", "registered"]


def test_replaced_web_xml_comes_only_from_an_applied_upgrade():
    removed = [DEV_XML, "DEV/WebContent/WEB-INF/dispatcher-servlet.xml"]
    assert pk.upgrade_replaced_web_xml(None) == frozenset()
    # skipped (the record of a skip has upgraded=False) or nothing removed: nothing is credited
    assert pk.upgrade_replaced_web_xml(UpgradeInfo(upgraded=False, removed=removed)) == frozenset()
    assert pk.upgrade_replaced_web_xml(UpgradeInfo(upgraded=True)) == frozenset()
    # only web.xml rows; a dispatcher XML the upgrade removed is no descriptor
    assert pk.upgrade_replaced_web_xml(UpgradeInfo(upgraded=True, removed=removed)) == frozenset({DEV_XML})
    # paths are compared in one shape
    assert pk.upgrade_replaced_web_xml(UpgradeInfo(upgraded=True, removed=["./DEV/WebContent/WEB-INF/web.xml",
                                                                           "ADMIN\\WebContent\\WEB-INF\\web.xml"])) \
        == frozenset({DEV_XML, ADMIN_XML})
    rec = pk.compare(_asis(dict(_entry("DEV", "./" + DEV_XML))), pk.ResultIndex(),
                     web_xml_replaced=pk.upgrade_replaced_web_xml(UpgradeInfo(upgraded=True, removed=removed)))
    assert rec.state == "ok"
