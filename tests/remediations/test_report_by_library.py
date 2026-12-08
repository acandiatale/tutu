"""report.md reads by library: one row per library in every table, the summary counts libraries, and the section for the
owners says per library what is needed, why sbmig did not do it and what to do (sbmig/remediations/report.py)."""
from __future__ import annotations

import re

from sbmig.remediations import report
from sbmig.remediations.models import (
    INCOMPLETE,
    BuildOutcome,
    DeliveryInfo,
    Finding,
    Proposal,
    RemediationState,
    Residual,
    RoundPlan,
    RoundState,
    RunPaths,
    ScanResult,
    TextEdit,
    write_json_atomic,
)

from .test_report import _detached, _section

LIB = "com.example.json:json-core"


def _state(tmp_path, residuals, *, proposals=(), final=None):
    paths = RunPaths(tmp_path / "run")
    base = [
        Finding(id="CVE-2026-1001", kind="library", identifier=LIB, version="2.12.3", patched_version="2.12.7.1",
                action="NE", score=7.5),
        Finding(id="CVE-2026-1002", kind="library", identifier=LIB, version="2.12.3", patched_version="2.13.4.2",
                action="NE", score=9.1),
        Finding(id="CVE-2026-1003", kind="library", identifier=LIB, version="2.12.3", patched_version="2.15.0",
                action="NE", score=5.3),
        Finding(id="CVE-2026-2001", kind="library", identifier="com.example.util:text-kit", version="1.4.0",
                action="NE", score=6.1),
        Finding(id="CVE-2026-5001", kind="library", identifier="com.example.xml:xml-parse", version="1.0.1",
                patched_version="1.0.5", action="NE", score=6.5),
    ]
    write_json_atomic(paths.scan("baseline"), ScanResult(label="baseline", zip_sha256="a" * 64, complete=True,
                                                         findings=base).to_dict())
    left = [f for f in base if final is None or f.identifier in final]
    write_json_atomic(paths.scan("final-r1"), ScanResult(label="final-r1", zip_sha256="b" * 64, complete=True,
                                                         findings=left).to_dict())
    write_json_atomic(paths.plan(1), RoundPlan(round=1, source_tree_hash="t", policy_hash="p", proposals=list(proposals),
                                               residuals=list(residuals)).to_dict())
    state = RemediationState(
        id="rem-1", name="app.zip", status=INCOMPLETE, reason="residual_findings",
        reasons=["residual_findings", "no_candidate_version"], baseline_scan="scans/baseline.json",
        final_scan="scans/final-r1.json", baseline_build=BuildOutcome(ok=True, exit_code=0, log="baseline/build.log"),
        rounds=[RoundState(round=1, applied=[p.id for p in proposals], build=BuildOutcome(ok=True), committed=True,
                           scan_label="final-r1")],
        delivery=DeliveryInfo(path="delivery/result.zip", sha256="b" * 64, size=10, files=3, tree_hash="x", round=1,
                              scanned=True),
        residuals=list(residuals))
    return state, paths


def _res(ga, version, detail, facts=None, ids=(), reason="no_candidate_version", origin="direct_literal"):
    return Residual(ga=ga, version=version, origin=origin, reason=reason, detail=detail, finding_ids=list(ids),
                    modules=["."], facts=dict(facts or {}))


REPO_SHORT = ("repository listed 1.0.1, 1.0.2, 1.0.3; excluded: 1.0.2 (< patched hint 1.0.5), 1.0.3 (< patched hint "
              "1.0.5); needed > 1.0.1 and ≥ patched hint 1.0.5; the hinted 1.0.5 is not in the repository")
UNREAD = ("repository listed 1.0.1; excluded: nothing; needed > 1.0.1 and ≥ patched hint 1.0.5; the hinted 1.0.5 could "
          "not be confirmed: https://nexus.invalid/repository/releases/ could not be read")


def _reader_part(md):
    return md.split("## 처리 기록", 1)[0]


def test_the_owner_reads_what_is_needed_why_and_what_to_do(tmp_path):
    r = _res("com.example.xml:xml-parse", "1.0.1", REPO_SHORT, {"why": "repo_short", "need": "1.0.5", "repo_max": "1.0.3"},
             ["CVE-2026-5001"], origin="parent_managed")
    state, paths = _state(tmp_path, [r])
    md = report.build_report_md(state, paths)
    people = _section(md, "직접 확인이 필요한 취약점")
    assert "| 🟡 6.5 | `com.example.xml:xml-parse` | 1.0.1 | 1.0.5 이상 | 1건: 🟡 CVE-2026-5001 (6.5) |" in people
    block = people.split("### `com.example.xml:xml-parse` 1.0.1", 1)[1]
    assert "- 필요한 조치: 1.0.5 이상으로 올려야 합니다(지금 1.0.1)." in block
    assert "- 조치하지 못한 이유: 저장소에 1.0.5 이상 버전이 없습니다. 저장소에는 1.0.3까지 있습니다." in block
    assert "- 해야 할 일: 저장소 담당자에게 1.0.5 이상 버전을 저장소에 올려 달라고 요청해 주세요." in block
    reader = _reader_part(md)
    for gone in ("보다 높고", "저장소에 있는 버전:", "제외한 버전:", "| 구분 |"):
        assert gone not in reader, gone
    record = md.split("## 처리 기록", 1)[1]
    assert "· `no_candidate_version` · 저장소에 있는 버전: 1.0.1, 1.0.2, 1.0.3." in record    # the raw facts stay there
    assert _detached(md) == []


def test_an_unreadable_repository_is_said_as_such_to_the_owner(tmp_path):
    r = _res("com.example.xml:xml-parse", "1.0.1", UNREAD,
             {"why": "repo_short", "need": "1.0.5", "repo_max": "1.0.1",
              "unreadable": "https://nexus.invalid/repository/releases/"}, ["CVE-2026-5001"])
    state, paths = _state(tmp_path, [r])
    md = report.build_report_md(state, paths)
    block = _section(md, "직접 확인이 필요한 취약점")
    assert ("- 조치하지 못한 이유: 읽지 못한 저장소가 있어(https://nexus.invalid/repository/releases/) 1.0.5 이상 버전이 "
            "있는지 확인하지 못했습니다.") in block
    assert "저장소에 없습니다" not in _reader_part(md)
    assert "읽지 못한 저장소(https://nexus.invalid/repository/releases/)가 있어 있는지 확인하지 못했습니다." in md


def test_no_hint_with_nothing_newer_tells_the_owner_to_ask_ivas(tmp_path):
    r = _res("com.example.util:text-kit", "1.4.0",
             "no patched version known (IVAS gave none) and the repository has nothing newer than 1.4.0 on the 1.x line",
             {"why": "no_hint_nothing_newer", "line": "1.x"}, ["CVE-2026-2001"])
    state, paths = _state(tmp_path, [r])
    block = _section(report.build_report_md(state, paths), "직접 확인이 필요한 취약점")
    assert "| `com.example.util:text-kit` | 1.4.0 | 알 수 없음 |" in block
    assert "- 필요한 조치: IVAS 담당자에게 이 취약점을 고친 버전을 확인해야 합니다(지금 1.4.0)." in block
    assert "- 조치하지 못한 이유: IVAS가 고친 버전을 알려 주지 않았고, 저장소에도 지금보다 새 릴리스가 없습니다." in block
    assert "- 해야 할 일: IVAS 담당자에게 이 취약점을 고친 버전을 확인해 달라고 요청해 주세요." in block


def test_a_library_with_several_residuals_is_one_row_and_one_block(tmp_path):
    a = _res(LIB, "2.12.3", REPO_SHORT.replace("1.0", "2.1"), {"why": "repo_short", "need": "2.15.0", "repo_max": "2.14.0"},
             ["CVE-2026-1001", "CVE-2026-1002"])
    b = _res(LIB, "2.12.3", "module(s) app-x do not inherit from the root pom.xml: an override entry there would not "
             "reach them", ids=["CVE-2026-1003"], reason="manual_review", origin="transitive")
    state, paths = _state(tmp_path, [a, b])
    md = report.build_report_md(state, paths)
    people = _section(md, "직접 확인이 필요한 취약점")
    rows = [ln for ln in people.splitlines() if ln.startswith("| ") and LIB in ln]
    assert len(rows) == 1 and "3건: 🔴 CVE-2026-1002 (9.1)" in rows[0]
    assert people.count(f"### `{LIB}`") == 1 and people.count("- 조치하지 못한 이유:") == 2
    assert md.startswith("# 취약점 조치 결과") and "## 직접 확인이 필요한 취약점 — 라이브러리 1개" in md


def test_needed_version_comes_from_the_highest_finding_when_facts_are_missing(tmp_path):
    # an older state: no facts, the hints of the baseline scan decide
    old = _res(LIB, "2.12.3", "the repository gave no evidence for 2.15.0", ids=["CVE-2026-1001"])
    state, paths = _state(tmp_path, [old])
    people = _section(report.build_report_md(state, paths), "직접 확인이 필요한 취약점")
    assert f"| `{LIB}` | 2.12.3 | 2.15.0 이상 |" in people
    assert "- 조치하지 못한 이유: 승인된 저장소에서 2.15.0 버전을 확인하지 못했습니다." in people
    assert "- 해야 할 일: 운영 담당자에게 승인된 저장소에서 이 버전을 확인하지 못했다고 알려 주세요." in people


def test_every_table_has_one_row_per_library(tmp_path):
    props = [Proposal(id=f"p-1-{n}", round=1, ga=LIB, from_version="2.12.3", to_version="2.15.0",
                      kind="managed_override" if n > 1 else "direct_version", evidence="repository:nexus.invalid",
                      finding_ids=["CVE-2026-1001", "CVE-2026-1002", "CVE-2026-1003"],
                      edits=[TextEdit(pom=pom, line=10, old="2.12.3", new="2.15.0")])
             for n, pom in ((1, "pom.xml"), (2, "app-a/pom.xml"), (3, "app-b/pom.xml"))]
    props.append(Proposal(id="p-1-4", round=1, ga="com.example.util:text-kit", from_version="1.4.0", to_version="1.9.2",
                          kind="direct_version", risks=["no_hint"], evidence="repository:nexus.invalid",
                          finding_ids=["CVE-2026-2001"], edits=[TextEdit(pom="pom.xml", line=20, old="1.4.0", new="1.9.2")],
                          note=("no patched version known (IVAS gave none): the newest release 1.9.2 of the 1.x line is "
                                "proposed; the rescan shows whether it fixes the finding")))
    xml = _res("com.example.xml:xml-parse", "1.0.1", REPO_SHORT, {"why": "repo_short", "need": "1.0.5",
                                                                  "repo_max": "1.0.3"}, ["CVE-2026-5001"])
    state, paths = _state(tmp_path, [xml], proposals=props, final=["com.example.xml:xml-parse"])
    md = report.build_report_md(state, paths)
    for line_block in re.findall(r"(?:^\|.*\|\n)+", md + "\n", flags=re.M):
        rows = [ln for ln in line_block.splitlines()[2:]]
        libs = [m.group(1) for ln in rows if (m := re.search(r"`([\w.\-]+:[\w.\-]+)`", ln))]
        assert len(libs) == len(set(libs)), line_block
    done = _section(md, "조치 완료")
    row = next(ln for ln in done.splitlines() if ln.startswith("| ") and LIB in ln)
    assert "`app-a/pom.xml`, `app-b/pom.xml`, `pom.xml` 10행" in row and "3건:" in row
    kit = next(ln for ln in done.splitlines() if ln.startswith("| ") and "text-kit" in ln)
    assert "| 패치 버전 정보 없이 최신 버전으로 올림 |" in kit
    assert ("IVAS가 패치 버전을 알려 주지 않아 지금 쓰는 1.x 버전 중 저장소에 있는 가장 새 릴리스(1.9.2)로 "
            "올렸습니다.") in done
    glance = _section(md, "요약")
    assert glance.lstrip().startswith("조치 전 검사에서 라이브러리 3개, 취약점 5건을 찾았습니다. 조치 후 남은 것은 "
                                      "라이브러리 1개, 취약점 1건입니다.")
    assert "| 결과 | 라이브러리 |" in glance and "| 조치 완료 | 2개 |" in glance
    assert "| 위험도 | 기준 (IVAS 점수) | 조치 전 | 조치 후 |" in glance and "건 |" not in glance
    record = md.split("## 처리 기록", 1)[1]
    assert f"| `{LIB}` | 2.12.3 → 2.15.0 | p-1-1, p-1-2, p-1-3 |" in record
    assert "남은 취약점 전체 목록 — 라이브러리 1개, 취약점 1건" in md
    assert _detached(md) == []


def test_a_date_stamped_current_version_asks_for_a_normal_version(tmp_path):
    r = _res("com.example.xml:xml-parse", "1.0.1", "the current version 20040616 is date-stamped and cannot be "
             "compared with the IVAS patched hint 1.0.5; not chosen automatically", {"why": "dated", "need": "1.0.5"},
             ["CVE-2026-5001"])
    r.version = "20040616"
    state, paths = _state(tmp_path, [r])
    block = _section(report.build_report_md(state, paths), "직접 확인이 필요한 취약점")
    assert "- 필요한 조치: 1.0.5 이상의 일반 버전이 필요합니다(지금 20040616)." in block
    assert "높거나 같습니다" not in block


def test_a_library_already_raised_to_the_newest_and_still_reported(tmp_path):
    kit = Proposal(id="p-1-1", round=1, ga="com.example.util:text-kit", from_version="1.4.0", to_version="1.9.2",
                   kind="direct_version", risks=["no_hint"], evidence="repository:nexus.invalid",
                   finding_ids=["CVE-2026-2001"], edits=[TextEdit(pom="pom.xml", line=20, old="1.4.0", new="1.9.2")])
    r = _res("com.example.util:text-kit", "1.9.2", "no patched version known (IVAS gave none) and the repository has "
             "nothing newer than 1.9.2 on the 1.x line", {"why": "no_hint_nothing_newer", "line": "1.x"},
             ["CVE-2026-2001"])
    state, paths = _state(tmp_path, [r], proposals=[kit], final=["com.example.util:text-kit"])
    md = report.build_report_md(state, paths)
    # one library, one section: the raised section carries the owner's three sentences
    assert "## 직접 확인이 필요한 취약점" not in md
    raised = _section(md, "버전을 올렸지만 취약점이 남은 라이브러리")
    assert "남은 까닭" not in raised                     # the owner's reason line says it; no second sentence
    assert "취약점이 남은 이유와 해야 할 일을 적었습니다." in raised
    block = raised.split("- **`text-kit` 1.4.0 → 1.9.2**\n", 1)[1].splitlines()
    assert block[0] == "  - 필요한 조치: IVAS 담당자에게 이 취약점을 고친 버전을 확인해야 합니다(지금 1.9.2, 저장소의 가장 새 릴리스)."
    assert block[1].startswith("  - 조치하지 못한 이유: ") and block[2].startswith("  - 해야 할 일: ")
    assert block[3].startswith("  - 버전 확인: ")                 # what to do first, then the change itself
    assert "가장 새 릴리스로 이미 올렸지만(지금 1.9.2), 재검사에서 아직 보고됩니다." in raised
    assert "  - 해야 할 일: IVAS 담당자에게 어느 버전에서 이 취약점이 고쳐졌는지 확인해 주세요." in raised
    head = md.splitlines()[3]
    assert "1개는 버전을 올렸지만 재검사에서 아직 보고되고, 2개는 이번 실행에서 다루지 않았습니다." in head
    assert "| 버전을 올렸지만 취약점이 남음 | 1개 |" in _section(md, "요약")
    assert "`.`" not in md.split("## 처리 기록")[0] and "p-1-1" not in md.split("## 처리 기록")[0]


def test_the_migration_report_counts_libraries_like_the_remediation_report():
    from sbmig.report.markdown import _remediation_libraries_ko
    counts = {"baseline_libraries": 5, "baseline_findings": 8, "fixed_libraries": 4, "final_libraries": 1,
              "final_findings": 1}
    assert _remediation_libraries_ko(counts) == ("- 라이브러리: 조치 전 5개(취약점 8건), 조치 완료 4개, 조치 후 남은 "
                                                 "라이브러리 1개(취약점 1건)")
    assert _remediation_libraries_ko({"baseline_findings": 8}) == ""


def test_the_three_owner_blocks_that_are_not_not_in_the_repository(tmp_path):
    rows = [
        _res("com.example.json:json-core", "2.12.3", "no approved repository host in the repository set "
             "(http://127.0.0.1:8081/a/): the versions could not be checked",
             {"why": "no_approved_host", "need": "2.15.0", "hosts": "http://127.0.0.1:8081/a/"}, ["CVE-2026-1001"]),
        _res("com.example.xml:xml-parse", "1.0.1", "repository listed nothing; excluded: nothing; needed > 1.0.1 and "
             "≥ patched hint 1.0.5; the hinted 1.0.5 could not be confirmed: the check limit of this run was reached",
             {"why": "repo_short", "need": "1.0.5", "unchecked": "1.0.5"}, ["CVE-2026-5001"]),
        _res("com.example.util:text-kit", "1.4.0", "no patched version known (IVAS gave none) and no newer release of "
             "the repository is eligible: the newest, 2.0.0, is on another major (2.x)",
             {"why": "no_hint_not_eligible", "newest": "2.0.0", "cause": "on_another_major", "line": "1.x"},
             ["CVE-2026-2001"]),
    ]
    state, paths = _state(tmp_path, rows)
    md = report.build_report_md(state, paths)
    people = _section(md, "직접 확인이 필요한 취약점")
    assert ("- 조치하지 못한 이유: 버전을 확인할 승인된 저장소가 없습니다. 조회한 저장소(http://127.0.0.1:8081/a/)는 "
            "승인된 호스트가 아닙니다.") in people
    assert "- 해야 할 일: 운영 담당자에게 어느 저장소 호스트를 승인해야 하는지 알려 주세요" in people
    assert ("- 조치하지 못한 이유: 1.0.5 이상 버전이 저장소에 있는지 확인하지 못했습니다(이번 실행의 확인 횟수를 넘음).") in people
    assert ("- 조치하지 못한 이유: IVAS가 고친 버전을 알려 주지 않았습니다. 저장소에 더 새 릴리스(가장 새 것: 2.0.0)가 있지만, "
            "다른 메이저 버전이어서 자동으로 올리지 않았습니다.") in people
    for gone in ("저장소에 없습니다", "저장소에 올려 달라고", "None.x"):
        assert gone not in md.split("## 처리 기록")[0], gone
    assert _detached(md) == []
