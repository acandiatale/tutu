"""The framework version floor in mode `upgrade` (docs/INTERFACES.md "v2.1z-dn"): the analysis judges the analyzer's
own evidence before the run is marked a framework run, so the evidence the upgrade fills in (the lowest version of the
framework's whole group under the core's name) is never judged; a refused run carries no framework mark."""
from __future__ import annotations

from sbmig.report.result_line import report_result_line

from .fakes import journal_events
from .test_intake_upgrade import (  # noqa: F401 - the module's fixtures (cfg, bom) are used here
    FLAG_UPGRADED,
    _events,
    _fw_profile,
    _run_orch,
    _ws,
    bom,
    cfg,
)

UNKNOWN = ("framework version not judged: the Example framework version could not be read, so whether it is supported "
           "(version 2 or later) was not judged")


def _floor(cfg, value: str):
    c = cfg.model_copy(deep=True)
    c.framework.min_supported_version = value
    return c


def test_the_core_below_the_floor_is_refused_before_anything_is_marked(cfg, tmp_path):
    ws = _ws(tmp_path)
    report = _run_orch(_floor(cfg, "2"), ws, profile=_fw_profile(version="1.0.0")).run()
    assert {"aborted", "framework-version-unsupported"} <= set(report.flags)
    assert "framework-project" not in report.flags and FLAG_UPGRADED not in report.flags
    assert not _events(ws, "framework_project") and not _events(ws, "plan") and not _events(ws, "framework_upgraded")
    ev = _events(ws, "framework_floor")
    assert [(e["result"], e["checked"]) for e in ev] == [("below", "analysis")]
    assert "scope=" not in report_result_line(report)
    assert report.profile.framework.way == ""                      # _mark_upgraded never ran


def test_nothing_found_by_the_analyzer_judges_the_declarations_the_upgrade_raises(cfg, tmp_path):
    """The declaration itself is judged (1.0.0 here), never the evidence `_mark_upgraded` would fill in."""
    ws = _ws(tmp_path)
    report = _run_orch(_floor(cfg, "2"), ws, profile=_fw_profile(evidence=False)).run()
    assert {"aborted", "framework-version-unsupported"} <= set(report.flags)
    ev = _events(ws, "framework_floor")
    assert [(e["result"], e["lowest"], {i["source"] for i in e["items"]}) for e in ev] == [
        ("below", "1.0.0", {"upgrade-family"})]
    assert not report.profile.framework.evidence and report.profile.framework.way == ""


def test_nothing_found_and_nothing_to_judge_is_unknown(cfg, tmp_path, monkeypatch):
    """The upgrade would fill in the core's name with the group's lowest version (1.0.0 here): never judged."""
    from sbmig.analyze import framework_floor as ff
    monkeypatch.setattr(ff, "upgrade_family_items", lambda *a: [])
    ws = _ws(tmp_path)
    report = _run_orch(_floor(cfg, "2"), ws, profile=_fw_profile(evidence=False)).run()
    assert "aborted" not in report.flags and "framework-version-unsupported" not in report.flags
    ev = _events(ws, "framework_floor")
    assert [(e["result"], e["items"]) for e in ev] == [("unknown", [])]
    assert report.manual_followups.count(UNKNOWN) == 1
    assert report.profile.framework.evidence and report.profile.framework.evidence[0].version == "1.0.0"


def test_at_or_above_the_floor_only_the_event_differs(cfg, tmp_path):
    on_ws, off_ws = _ws(tmp_path / "on"), _ws(tmp_path / "off")
    on = _run_orch(_floor(cfg, "1"), on_ws, profile=_fw_profile()).run()
    off = _run_orch(_floor(cfg, ""), off_ws, profile=_fw_profile()).run()
    assert FLAG_UPGRADED in on.flags and on.flags == off.flags and on.manual_followups == off.manual_followups
    assert report_result_line(on).split(" run=")[1] == report_result_line(off).split(" run=")[1]
    assert on.profile.framework == off.profile.framework
    names_on = [e["event"] for e in journal_events(on_ws)]
    names_off = [e["event"] for e in journal_events(off_ws)]
    assert [n for n in names_on if n != "framework_floor"] == names_off and names_on.count("framework_floor") == 1
    assert _events(on_ws, "framework_floor")[0]["result"] == "ok"


def test_a_floor_not_below_upgrade_min_version_warns_once(cfg, tmp_path, caplog):
    import logging
    with caplog.at_level(logging.WARNING):
        _run_orch(_floor(cfg, "2"), _ws(tmp_path / "a"), profile=_fw_profile(version="2.0.0")).run()
    warns = [r for r in caplog.records if "is not below upgrade.min_version" in r.message]
    assert len(warns) == 1 and warns[0].levelno == logging.WARNING
    assert "framework.min_supported_version=2" in warns[0].message and "upgrade.min_version=2.0.0" in warns[0].message
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        report = _run_orch(_floor(cfg, "1.5"), _ws(tmp_path / "b"), profile=_fw_profile(version="2.0.0")).run()
    assert not [r for r in caplog.records if "is not below upgrade.min_version" in r.message]
    assert not [m for m in report.manual_followups if "upgrade.min_version" in m]
