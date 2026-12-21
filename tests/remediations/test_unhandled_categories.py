"""v2.1z-en: an IVAS summary category sbmig reads no detail list for (codeSnippets, file, functionComponents,
ospkgComponents, binaryComponents) no longer makes a scan incomplete under `remediation.unhandled_categories: report`
(default): the count is recorded (`ScanResult.unhandled`), noted, journalled and told once in every report;
`incomplete` keeps the earlier rule byte for byte. `ANALYZING` is an in-progress status."""
from __future__ import annotations

import json
import shutil
import types
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from sbmig.core.config import RemediationConfig
from sbmig.remediations import chain as chain_mod
from sbmig.remediations import i18n
from sbmig.remediations import planner as planner_mod
from sbmig.remediations.ivas import IN_PROGRESS, UNHANDLED_CATEGORIES, ivas_settings
from sbmig.remediations.models import INCOMPLETE, SUCCEEDED, ScanResult, read_json
from sbmig.remediations.report import UNHANDLED_SENTENCE, unhandled_sentence
from sbmig.report.markdown import remediation_lines

from .test_integration import APP, LIB_VERSIONS, LIB_VULN, assert_succeeded_delivery, start, war_pom
from .test_ivas import FakeSession, Resp, done, lib_item, page, results_session, scan, status_path, summary_body
from .test_ivas import zip_file  # noqa: F401 - the fixture

OLD_NOTE = ("summary codeSnippets.total=1 but sbmig has no detail endpoint for codeSnippets; those vulnerabilities are "
            "not in the findings")
NEW_NOTE = ("summary codeSnippets.total=1: sbmig reads no detail list for codeSnippets and changes nothing there; those "
            "items are not in the findings (reported only, remediation.unhandled_categories: report)")
EN = ("IVAS also reports items in categories this tool neither reads nor changes: codeSnippets 1. They are not in the "
      "lists of this report; check them in IVAS.")
KO = ("IVAS 검사 결과에는 이 도구가 다루지 않는 범주의 항목도 있습니다: 코드 스니펫(codeSnippets) 1건. "
      "이 보고서의 목록에는 없으니 IVAS 화면에서 확인해 주세요.")


def lib_session(**totals):
    return results_session(done(FakeSession()), summary=summary_body(components=1, **totals),
                           library=[page([lib_item()], 1)])


# ---------------------------------------------------------------------------- the scan
def test_the_five_categories():
    assert UNHANDLED_CATEGORIES == ("codeSnippets", "file", "functionComponents", "ospkgComponents", "binaryComponents")


def test_a_code_snippet_beside_reconciled_libraries_is_reported_only(zip_file):
    events: list[dict] = []
    r = scan(lib_session(codeSnippets=1), zip_file, journal=events.append)
    assert r.complete and r.incomplete_reasons == [], r.notes
    assert r.unhandled == {"codeSnippets": 1}
    assert [f.id for f in r.findings] == ["CVE-2026-12345"]           # nothing of the snippet in the findings
    assert NEW_NOTE in r.notes and OLD_NOTE not in r.notes
    names = [e["event"] for e in events]
    assert names.count("ivas_unhandled_categories") == 1
    assert names.index("ivas_unhandled_categories") < names.index("ivas_scan_done")
    ev = next(e for e in events if e["event"] == "ivas_unhandled_categories")
    assert ev == {"event": "ivas_unhandled_categories", "label": "baseline", "categories": {"codeSnippets": 1}}
    assert r.to_dict()["unhandled"] == {"codeSnippets": 1}


def test_mode_incomplete_is_the_earlier_result_exactly(zip_file):
    events: list[dict] = []
    r = scan(lib_session(codeSnippets=1), zip_file, journal=events.append, unhandled_categories="incomplete")
    assert not r.complete and r.incomplete_reasons == ["summary_mismatch"]
    assert OLD_NOTE in r.notes and NEW_NOTE not in r.notes
    assert r.unhandled == {} and "unhandled" not in r.to_dict()
    assert "ivas_unhandled_categories" not in [e["event"] for e in events]


def test_several_categories_keep_the_summary_order(zip_file):
    r = scan(lib_session(binaryComponents=2, codeSnippets=1, file=3), zip_file)
    assert r.complete, r.notes
    assert list(r.unhandled.items()) == [("codeSnippets", 1), ("file", 3), ("binaryComponents", 2)]
    assert sum("reads no detail list for" in n for n in r.notes) == 3


def test_a_library_mismatch_beside_an_unhandled_count_stays_incomplete(zip_file):
    s = results_session(done(FakeSession()), summary=summary_body(components=2, codeSnippets=1),
                        library=[page([lib_item()], 1)])
    r = scan(s, zip_file)
    assert not r.complete and r.incomplete_reasons == ["summary_mismatch"]
    mismatch = [n for n in r.notes if "but" in n and "summary" in n]
    assert mismatch == ["summary components.total=2 but 1 distinct library vulnerabilities in 1 rows were returned "
                        "over all pages (remediation.ivas_summary_check: exact)"]
    assert r.unhandled == {"codeSnippets": 1} and NEW_NOTE in r.notes


def test_nonzero_mode_reports_only_too(zip_file):
    r = scan(lib_session(codeSnippets=1), zip_file, summary_check="nonzero")
    assert r.complete and r.unhandled == {"codeSnippets": 1}, r.notes
    r = scan(lib_session(codeSnippets=1), zip_file, summary_check="nonzero", unhandled_categories="incomplete")
    assert r.incomplete_reasons == ["summary_mismatch"] and r.unhandled == {}


def test_all_zero_is_the_same_scan_in_both_modes(zip_file):
    events_a: list[dict] = []
    events_b: list[dict] = []
    a = scan(lib_session(), zip_file, journal=events_a.append)
    b = scan(lib_session(), zip_file, journal=events_b.append, unhandled_categories="incomplete")
    assert a.complete and b.complete and events_a == events_b
    assert "unhandled" not in a.to_dict() and "unhandled" not in b.to_dict()
    # the two dicts differ only in the tail of the summary-check note
    tail = "; categories without a detail endpoint "
    cats = "codeSnippets, file, functionComponents, ospkgComponents, binaryComponents"
    note_a = next(n for n in a.notes if n.startswith("summary check ("))
    note_b = next(n for n in b.notes if n.startswith("summary check ("))
    assert note_a.endswith(tail + "are reported only, never compared: " + cats)
    assert note_b.endswith(tail + "must be 0: " + cats)
    assert note_a.split(tail)[0] == note_b.split(tail)[0]
    other_a = {**a.to_dict(), "notes": [n for n in a.notes if n != note_a]}
    other_b = {**b.to_dict(), "notes": [n for n in b.notes if n != note_b]}
    assert other_a == other_b


def test_analyzing_is_in_progress(zip_file):
    assert "ANALYZING" in IN_PROGRESS
    s = lib_session()
    s.routes[("GET", status_path())] = [Resp(200, {"anlStatusDivCd": "ANALYZING"}), Resp(200, {"anlStatusDivCd": "DONE"})]
    r = scan(s, zip_file)
    assert r.complete and not [n for n in r.notes if "anlStatusDivCd" in n], r.notes
    # another unknown code keeps the note and the polling
    s = lib_session()
    s.routes[("GET", status_path())] = [Resp(200, {"anlStatusDivCd": "QUEUED_X"}), Resp(200, {"anlStatusDivCd": "DONE"})]
    r = scan(s, zip_file)
    assert r.complete and "unknown anlStatusDivCd 'QUEUED_X': kept polling" in r.notes


def test_an_older_stored_scan_loads_without_the_field():
    old = {"label": "baseline", "zip_sha256": "x", "complete": True, "findings": [], "counts": {"components": 0},
           "incomplete_reasons": [], "notes": [], "file_complete": True}
    r = ScanResult.from_dict(json.loads(json.dumps(old)))
    assert r.unhandled == {} and r.to_dict() == {**old, "receipt": None, "status_code": ""}


# ---------------------------------------------------------------------------- the setting
def test_the_setting_defaults_to_report_and_refuses_other_values():
    assert RemediationConfig().unhandled_categories == "report"
    assert RemediationConfig(unhandled_categories="incomplete").unhandled_categories == "incomplete"
    with pytest.raises(ValidationError):
        RemediationConfig(unhandled_categories="ignore")
    assert ivas_settings(SimpleNamespace(remediation=RemediationConfig()), env={}).unhandled_categories == "report"
    cfg = SimpleNamespace(remediation=RemediationConfig(unhandled_categories="incomplete"))
    assert ivas_settings(cfg, env={}).unhandled_categories == "incomplete"


def test_the_setting_is_read_from_the_environment(monkeypatch):
    from sbmig.core import config as config_mod
    from sbmig.core.config import PACKAGE_ROOT, load_config
    for key in [k for k in config_mod.os.environ if k.startswith("SBMIG_") and "__" in k]:
        monkeypatch.delenv(key)
    yml = PACKAGE_ROOT / "config" / "artifacts.local-e2e.yml"
    assert load_config(yml).remediation.unhandled_categories == "report"
    monkeypatch.setenv("SBMIG_REMEDIATION__UNHANDLED_CATEGORIES", "incomplete")
    assert config_mod._warn_unknown_keys(config_mod._env_override_dict(), label="env: ") == []
    assert load_config(yml).remediation.unhandled_categories == "incomplete"
    monkeypatch.setenv("SBMIG_REMEDIATION__UNHANDLED_CATEGORIES", "ignore")
    with pytest.raises(ValidationError, match="unhandled_categories"):
        load_config(yml)


def test_the_setting_is_not_in_the_policy_hash():
    def cfg(mode: str):
        return SimpleNamespace(remediation=RemediationConfig(unhandled_categories=mode), artifacts=None)
    assert planner_mod.policy_hash(cfg("report")) == planner_mod.policy_hash(cfg("incomplete"))


# ---------------------------------------------------------------------------- the sentence
def test_the_sentence_and_its_korean():
    assert unhandled_sentence({"codeSnippets": 1}) == EN == UNHANDLED_SENTENCE.format(items="codeSnippets 1")
    assert unhandled_sentence({}) == "" and unhandled_sentence(None) == "" and unhandled_sentence({"file": 0}) == ""
    assert i18n.ko_text(EN) == KO == i18n.ko_display(EN)
    two = unhandled_sentence({"codeSnippets": 1, "binaryComponents": 2})
    assert i18n.ko_text(two) == (
        "IVAS 검사 결과에는 이 도구가 다루지 않는 범주의 항목도 있습니다: 코드 스니펫(codeSnippets) 1건, "
        "바이너리 컴포넌트(binaryComponents) 2건. 이 보고서의 목록에는 없으니 IVAS 화면에서 확인해 주세요.")
    for cat in UNHANDLED_CATEGORIES:
        assert f"({cat}) 4건" in i18n.ko_text(unhandled_sentence({cat: 4}))


# ---------------------------------------------------------------------------- whole runs on the fake IVAS
def run(tmp_path, name: str, extra: dict[str, int], **kw):
    env = start(tmp_path / name, {"pom.xml": war_pom(), **APP}, versions=LIB_VERSIONS, **kw)
    env.ivas.extra_summary = dict(extra)
    return env, env.run()


def test_a_run_with_a_code_snippet_ends_as_it_would_without_it(tmp_path):
    plain, out0 = run(tmp_path, "plain", {}, vulns=LIB_VULN)
    env, out = run(tmp_path, "snippet", {"codeSnippets": 1}, vulns=LIB_VULN)
    assert_succeeded_delivery(env, out)
    assert (out.status, out.reason, out.reasons, out.counts) == (out0.status, out0.reason, out0.reasons, out0.counts)
    assert env.paths.delivery_zip.read_bytes() == plain.paths.delivery_zip.read_bytes()
    # one event per scan that has such items: the baseline and the rescan
    assert [e["label"] for e in env.events("ivas_unhandled_categories")] == ["baseline", "final-r1"]
    assert plain.events("ivas_unhandled_categories") == []
    assert read_json(env.paths.scan("baseline"))["unhandled"] == {"codeSnippets": 1}
    assert "unhandled" not in read_json(plain.paths.scan("baseline"))
    # report.json: the key always, {} when none
    assert read_json(env.paths.report_json)["unhandled_categories"] == {"codeSnippets": 1}
    assert read_json(plain.paths.report_json)["unhandled_categories"] == {}
    # report.md: the Korean sentence once, and otherwise the report of the run without the snippet
    md, md0 = (e.paths.report_md.read_text(encoding="utf-8") for e in (env, plain))
    assert md.count(KO) == 1 and KO not in md0
    # the folded processing record lists the summary counts as they are: codeSnippets 1 there, 0 in the plain run
    assert md.replace("\n" + KO + "\n", "").replace("codeSnippets 1건", "codeSnippets 0건") == md0


def test_mode_incomplete_stops_the_run_as_before(tmp_path):
    env, out = run(tmp_path, "inc", {"codeSnippets": 1}, vulns=LIB_VULN, unhandled_categories="incomplete")
    assert out.status == INCOMPLETE and out.reason == "scan_incomplete", (out.reason, out.message)
    assert "summary_mismatch" in out.message
    assert read_json(env.paths.report_json)["unhandled_categories"] == {}
    assert KO not in env.paths.report_md.read_text(encoding="utf-8")


def test_no_actionable_finding_delivers_the_original_and_says_it(tmp_path):
    env, out = run(tmp_path, "none", {"codeSnippets": 1}, vulns={})
    assert out.status == SUCCEEDED, (out.reason, out.message)
    assert env.paths.delivery_zip.read_bytes() == env.upload and len(env.ivas.uploads) == 1
    assert out.counts.get("baseline_findings") == 0
    assert env.paths.report_md.read_text(encoding="utf-8").count(KO) == 1
    assert read_json(env.paths.report_json)["unhandled_categories"] == {"codeSnippets": 1}


def test_the_baseline_had_items_and_the_final_scan_none_says_nothing(tmp_path):
    env = start(tmp_path / "gone", {"pom.xml": war_pom(), **APP}, versions=LIB_VERSIONS, vulns=LIB_VULN)
    env.ivas.extra_summary = {"codeSnippets": 1}

    def clear(aid: str, k: int) -> None:
        if aid != "anl-1":
            env.ivas.extra_summary = {}
    env.ivas.on_status = clear
    out = env.run()
    assert_succeeded_delivery(env, out)
    assert read_json(env.paths.scan("baseline"))["unhandled"] == {"codeSnippets": 1}
    assert read_json(env.paths.report_json)["unhandled_categories"] == {}
    assert KO not in env.paths.report_md.read_text(encoding="utf-8")


def test_the_migration_report_tells_it_once_in_both_layouts(tmp_path):
    env, out = run(tmp_path, "chain", {"codeSnippets": 1}, vulns=LIB_VULN)
    run_dir = tmp_path / "run"
    shutil.copytree(env.paths.root, run_dir / chain_mod.CHAIN_DIR)
    rem = chain_mod.summary(out, run_dir)
    assert rem["unhandled_categories"] == {"codeSnippets": 1}
    en = "\n".join(remediation_lines(types.SimpleNamespace(remediation=dict(rem))))
    ko = "\n".join(remediation_lines(types.SimpleNamespace(remediation=dict(rem)), "ko"))
    assert en.count(EN) == 1 and f"- {EN}" in en
    assert ko.count(KO) == 1 and f"- {KO}" in ko and "IVAS also reports" not in ko
    # counts are untouched: the snippet is no remaining library vulnerability and nothing fixed
    assert rem["counts"]["final_findings"] == 0 and rem["counts"]["fixed"] == 1
    # without the key nothing is said, and the lines are those of the earlier code
    bare = {k: v for k, v in rem.items() if k != "unhandled_categories"}
    en0 = "\n".join(remediation_lines(types.SimpleNamespace(remediation=bare)))
    assert en0 == en.replace(f"- {EN}\n", "") and "IVAS also reports" not in en0
    plain, out0 = run(tmp_path, "plain", {}, vulns=LIB_VULN)
    run0 = tmp_path / "run0"
    shutil.copytree(plain.paths.root, run0 / chain_mod.CHAIN_DIR)
    assert "unhandled_categories" not in chain_mod.summary(out0, run0)


# ---------------------------------------------------------------------------- the category's name, and which scan speaks
def test_the_file_category_is_not_read_as_the_file_component_list():
    ko = i18n.ko_text(unhandled_sentence({"codeSnippets": 1, "file": 2}))
    assert ko == ("IVAS 검사 결과에는 이 도구가 다루지 않는 범주의 항목도 있습니다: 코드 스니펫(codeSnippets) 1건, "
                  "파일 범주(file) 2건. 이 보고서의 목록에는 없으니 IVAS 화면에서 확인해 주세요.")


def per_analysis(env, by_aid: dict[str, dict[str, int]]):
    """Set the fake IVAS summary extras per analysis (anl-1 = baseline, anl-2 = rescan) when its status is polled."""
    def hook(aid: str, _k: int) -> None:
        env.ivas.extra_summary = dict(by_aid.get(aid, {}))
    env.ivas.on_status = hook


def ko_of(n: int) -> str:
    return KO.replace("1건", f"{n}건")


@pytest.mark.parametrize("baseline,expected", [({"codeSnippets": 1}, {"codeSnippets": 1}), ({}, {})])
def test_an_incomplete_rescan_never_speaks_the_baseline_does(tmp_path, baseline, expected):
    """The incomplete rescan's 7 must not be told; the complete baseline's 1 is."""
    env = start(tmp_path / "r", {"pom.xml": war_pom(), **APP}, versions=LIB_VERSIONS, vulns=LIB_VULN)
    per_analysis(env, {"anl-1": baseline, "anl-2": {"codeSnippets": 7, "components": 5}})
    out = env.run()
    assert out.status == INCOMPLETE and out.reason == "scan_incomplete", (out.reason, out.message)
    rescan = read_json(env.paths.scan("final-r1"))
    assert rescan["complete"] is False and rescan["unhandled"] == {"codeSnippets": 7}
    assert read_json(env.paths.report_json)["unhandled_categories"] == expected
    md = env.paths.report_md.read_text(encoding="utf-8")
    assert ko_of(7) not in md and md.count(KO) == (1 if expected else 0)
    run_dir = tmp_path / "run"
    shutil.copytree(env.paths.root, run_dir / chain_mod.CHAIN_DIR)
    assert chain_mod.summary(out, run_dir).get("unhandled_categories") == (expected or None)


def test_an_incomplete_baseline_with_a_snippet_says_nothing_about_it(tmp_path):
    env = start(tmp_path / "b", {"pom.xml": war_pom(), **APP}, versions=LIB_VERSIONS, vulns=LIB_VULN)
    env.ivas.extra_summary = {"codeSnippets": 1, "components": 5}          # a library mismatch beside the snippet
    out = env.run()
    assert out.status == INCOMPLETE and out.reason == "scan_incomplete", (out.reason, out.message)
    base = read_json(env.paths.scan("baseline"))
    assert base["complete"] is False and base["incomplete_reasons"] == ["summary_mismatch"]
    assert base["unhandled"] == {"codeSnippets": 1}
    assert read_json(env.paths.report_json)["unhandled_categories"] == {}
    assert KO not in env.paths.report_md.read_text(encoding="utf-8")
    run_dir = tmp_path / "run"
    shutil.copytree(env.paths.root, run_dir / chain_mod.CHAIN_DIR)
    assert "unhandled_categories" not in chain_mod.summary(out, run_dir)


def test_count_mode_reads_the_scans_as_the_report_does(tmp_path):
    """A rescan stored under `report` whose file part was not read is incomplete for `count`: the sentence then
    speaks for the baseline, as the report's numbers do."""
    from .test_integration import FILE_COMPONENTS, JS
    from sbmig.remediations.report import build_report_json, build_report_md, unhandled_categories
    env = start(tmp_path / "c", {"pom.xml": war_pom(), **APP, JS: "/*! jQuery v1.8.1 */\n"}, versions=LIB_VERSIONS,
                vulns=LIB_VULN, file_components=FILE_COMPONENTS)

    def hook(aid: str, _k: int) -> None:
        env.ivas.extra_summary = {"codeSnippets": 1 if aid == "anl-1" else 7}
        env.ivas.file_list_status = 500 if aid == "anl-2" else None
    env.ivas.on_status = hook
    out = env.run()
    assert out.status == SUCCEEDED, (out.reason, out.message)
    assert read_json(env.paths.scan("final-r1"))["file_complete"] is False
    assert unhandled_categories(out, env.paths) == {"codeSnippets": 7}
    assert unhandled_categories(out, env.paths, "count") == {"codeSnippets": 1}
    assert build_report_json(out, env.paths, file_components="count")["unhandled_categories"] == {"codeSnippets": 1}
    md = build_report_md(out, env.paths, file_components="count")
    assert md.count(KO) == 1 and ko_of(7) not in md
