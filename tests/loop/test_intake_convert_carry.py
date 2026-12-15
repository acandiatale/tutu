"""The carry of the project's own code in the intake step (docs/INTERFACES.md "v2.1z-do"): the options that reach the
converter, the record in report.json (capped rows, uncapped counts), convert/carry.json, the two flags, the two
hand-over lines and the journal event. The converter is the fake of test_intake_convert."""
from __future__ import annotations

import json

from sbmig.core.models import Phase
from sbmig.fwconvert import carry
from sbmig.fwconvert.carry import ContextCarry, LeftRow, LibraryDep, OwnCarry
from sbmig.loop import convert as cv

from .fakes import journal_events
from .test_intake_convert import _orch, _ws, cfg, converted_result, pipeline  # noqa: F401 - pytest fixtures


def _carried_result(rows: int = 3):
    res = converted_result()
    own = OwnCarry(module="myShop-boot", carried={"com.acme.A": "myShop-boot/src/main/java/com/acme/A.java"},
                   libraries=["org.apache.commons:commons-lang3"],
                   deps=[LibraryDep("org.apache.commons", "commons-lang3", "3.12.0", source="pom.xml")],
                   stereotyped={"com.acme.A": "@Service"})
    own.rows = [LeftRow(carry.KIND_CLASS, f"com.acme.F{i}", "uses-framework", file=f"F{i}.java",
                        ref="com.example.fw.X") for i in range(rows)]
    own.rows.append(LeftRow(carry.KIND_LIBRARY, "com.example.fw:example-fw-core", "framework", file="pom.xml"))
    ctx = ContextCarry(imports=["classpath:applicationContext.xml"], counts={"context_files": 2, "beans": 7,
                                                                            "properties": 1, "aliases": 1},
                       rows=[LeftRow(carry.KIND_PROPERTY, "classpath:jdbc.properties", "file-missing",
                                     file="applicationContext.xml", ref="password=s3cr3t-Never")])
    res.own, res.context = own, ctx
    return res


def test_the_options_carry_the_switch_and_the_framework_readers(cfg, tmp_path, pipeline):  # noqa: F811
    fake = pipeline()
    _orch(cfg, _ws(tmp_path)).run(stop_after=Phase.INTAKE)
    opts = fake.calls[0][3]
    assert opts.carry_own is True and callable(opts.framework_match) and opts.framework_match("g", "example-fw-core")
    assert callable(opts.jar_bytes) and opts.local_repo and opts.framework_packages == ()


def test_switched_off_the_options_say_so_and_nothing_is_recorded(cfg, tmp_path, pipeline):  # noqa: F811
    c = cfg.model_copy(deep=True)
    c.convert.carry_own = False
    fake = pipeline()
    ws = _ws(tmp_path)
    report = _orch(c, ws).run(stop_after=Phase.INTAKE)
    assert fake.calls[0][3].carry_own is False and fake.calls[0][3].framework_match is None
    conv = report.conversion
    assert conv.carried == {} and conv.own_left == [] and conv.own_left_total == 0 and conv.own_module == ""
    assert carry.FLAG_CARRIED not in report.flags and carry.FLAG_LEFT not in report.flags
    assert not (ws.run_dir / "convert" / cv.CARRY_FILE).exists()
    assert not [e for e in journal_events(ws) if e.get("event") == "convert_carry"]


def test_a_carried_run_records_flags_lines_journal_and_the_whole_list(cfg, tmp_path, pipeline):  # noqa: F811
    pipeline(_carried_result(rows=230))
    ws = _ws(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE)
    conv = report.conversion
    assert conv.carried == {"classes": 1, "libraries": 1, "context_files": 2, "beans": 7, "properties": 1,
                            "resources": 0, "aliases": 1, "jars": 0}
    assert conv.carried_jars == []
    assert conv.carried_libraries == ["org.apache.commons:commons-lang3"]
    assert conv.context_imports == ["classpath:applicationContext.xml"] and conv.own_module == "myShop-boot"
    assert conv.own_left_total == 232 and len(conv.own_left) == carry.ROWS_CAP
    assert {r["kind"] for r in conv.own_left} == {"class", "library", "property"}      # every kind before any is cut
    assert conv.own_left_counts == {"class:uses-framework": 230, "library:framework": 1, "property:file-missing": 1}
    assert carry.FLAG_CARRIED in report.flags and carry.FLAG_LEFT in report.flags
    assert carry.carried_line(conv.carried, "myShop-boot") in report.manual_followups
    assert carry.left_line(232, conv.own_left_counts) in report.manual_followups
    ev = [e for e in journal_events(ws) if e.get("event") == "convert_carry"]
    assert ev and ev[0]["left"] == 232 and ev[0]["carried"]["classes"] == 1 and ev[0]["imports"] == 1
    record = json.loads((ws.run_dir / "convert" / cv.CARRY_FILE).read_text(encoding="utf-8"))
    assert len(record["rows"]) == 232 and record["classes"] == {"com.acme.A": "myShop-boot/src/main/java/com/acme/A.java"}
    assert record["libraries"][0]["version"] == "3.12.0" and record["stereotyped"] == {"com.acme.A": "@Service"}
    text = (ws.run_dir / "convert" / cv.CARRY_FILE).read_text(encoding="utf-8")
    assert "s3cr3t-Never" not in text and "s3cr3t-Never" not in json.dumps(report.model_dump(mode="json"))


def test_a_result_that_carried_nothing_and_left_nothing_stays_at_the_defaults(cfg, tmp_path, pipeline):  # noqa: F811
    res = converted_result()
    res.own, res.context = OwnCarry(module="myShop-boot"), ContextCarry()
    pipeline(res)
    ws = _ws(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE)
    assert report.conversion.carried == {} and report.conversion.own_module == ""
    assert carry.FLAG_CARRIED not in report.flags and carry.FLAG_LEFT not in report.flags


def test_only_left_rows_give_the_left_flag_alone(cfg, tmp_path, pipeline):  # noqa: F811
    res = converted_result()
    res.own = OwnCarry(module="myShop-boot", rows=[LeftRow(carry.KIND_LIBRARY, "javax.servlet:javax.servlet-api",
                                                           "container", file="pom.xml")])
    pipeline(res)
    report = _orch(cfg, _ws(tmp_path)).run(stop_after=Phase.INTAKE)
    assert carry.FLAG_LEFT in report.flags and carry.FLAG_CARRIED not in report.flags
    assert report.conversion.carried["classes"] == 0 and report.conversion.own_left_total == 1


def test_the_library_count_always_equals_the_library_list(cfg, tmp_path, pipeline):  # noqa: F811
    res = _carried_result()
    res.own.libraries = ["a:b", "c:d", "e:f"]
    pipeline(res)
    ws = _ws(tmp_path)
    conv = _orch(cfg, ws).run(stop_after=Phase.INTAKE).conversion
    assert conv.carried["libraries"] == len(conv.carried_libraries) == 3
    record = json.loads((ws.run_dir / "convert" / cv.CARRY_FILE).read_text(encoding="utf-8"))
    assert record["carried"]["libraries"] == 3 and record["jars"] == {"count": 0, "files": {}}


def test_copied_jars_are_counted_and_listed_by_their_result_path(cfg, tmp_path, pipeline):  # noqa: F811
    res = _carried_result()
    res.own.jars = {"WebContent/WEB-INF/lib/z-vendor.jar": "myShop-boot/lib/z-vendor.jar",
                    "WebContent/WEB-INF/lib/a-seed.jar": "myShop-boot/lib/a-seed.jar"}
    pipeline(res)
    ws = _ws(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE)
    conv = report.conversion
    assert conv.carried["jars"] == 2
    assert conv.carried_jars == ["myShop-boot/lib/a-seed.jar", "myShop-boot/lib/z-vendor.jar"]
    record = json.loads((ws.run_dir / "convert" / cv.CARRY_FILE).read_text(encoding="utf-8"))
    assert record["jars"]["count"] == conv.carried["jars"] == record["carried"]["jars"]
    [ev] = [e for e in journal_events(ws) if e.get("event") == "convert_carry"]
    assert ev["carried"]["jars"] == 2
    assert carry.carried_line(conv.carried, "myShop-boot") in report.manual_followups    # wording unchanged


def test_rows_named_by_web_xml_survive_the_cap_and_the_kept_datasource_reaches_the_record():
    from sbmig.core.models import ConversionInfo
    res = _carried_result(rows=250)
    res.own.rows.append(LeftRow(carry.KIND_CLASS, "com.acme.web.ZFwFilter", "uses-framework", file="Z.java",
                                ref="com.example.fw.X"))
    res.context.datasource_kept = {"name": "dataSource", "file": "src/main/resources/applicationContext.xml"}
    info = ConversionInfo(converted=True)
    info.web_xml = [{"kind": "filter", "name": "zFilter", "cls": "com.acme.web.ZFwFilter"}]
    cv.apply_carry(info, res)
    assert len(info.own_left) > carry.ROWS_CAP - 1
    assert "com.acme.web.ZFwFilter" in [r["name"] for r in info.own_left]
    assert info.datasource_kept == {"name": "dataSource", "file": "src/main/resources/applicationContext.xml"}


def test_the_datasource_item_names_the_kept_definition():
    from sbmig.fwconvert.datasource import DatasourceScan
    from sbmig.fwconvert.model import ConvertOptions, DatasourceInfo
    from sbmig.fwconvert.pipeline import _datasource_queue
    scan = DatasourceScan(info=DatasourceInfo(configured=False, reason="unresolved", source="ctx.xml"))
    opts = ConvertOptions(source_name="x")
    plain = _datasource_queue(scan, opts)[0].reason
    kept = _datasource_queue(scan, opts, True, {"name": "mallDs", "file": "ctx.xml"})[0].reason
    assert plain.endswith("application.yml has no spring.datasource keys")
    assert kept == plain + ("; the project's own datasource definition mallDs (ctx.xml) is carried as written and "
                            "is what the application connects with")
