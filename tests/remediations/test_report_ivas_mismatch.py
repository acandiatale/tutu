"""「직접 확인이 필요한 취약점」 of report.md for a library IVAS reports at a version Maven does not resolve
(group `ivas_vs_maven`): the version cell, the need cell and the owner lines say what sbmig knows, and IVAS's
locations are listed (sbmig/remediations/report.py, i18n.ivas_mismatch)."""
from __future__ import annotations

from sbmig.remediations import report
from sbmig.remediations.models import (
    BuildOutcome,
    Finding,
    RemediationState,
    Residual,
    RunPaths,
    ScanResult,
    write_json_atomic,
)

from .test_report import _detached, _section

L4 = "org.apache.logging.log4j:log4j-core"
LIB = "com.example:lib"
OTHER = "com.example:other"
TITLE = "직접 확인이 필요한 취약점"


def _render(tmp_path, units, *, findings=None):
    """units: (ga, version, [details], cve, locations, patched). Returns the 「직접 확인」 section."""
    paths = RunPaths(tmp_path / "run")
    res, finds = [], []
    for ga, version, details, cve, locs, patched in units:
        for d in details:
            res.append(Residual(ga=ga, version=version, origin="unmapped", reason="manual_review", detail=d,
                                finding_ids=[cve]))
        finds.append(Finding(id=cve, kind="library", identifier=ga, version=version, action="NE", score=9.0,
                             locations=list(locs), patched_version=patched))
    finds += findings or []
    write_json_atomic(paths.scan("baseline"), ScanResult(label="baseline", zip_sha256="a" * 64, complete=True,
                                                         findings=finds).to_dict())
    st = RemediationState(id="rem-1", name="app.zip", status="INCOMPLETE", reason="manual_review",
                          baseline_scan="scans/baseline.json", baseline_build=BuildOutcome(ok=True, exit_code=0, log="b.log"),
                          residuals=res)
    md = report.build_report_md(st, paths)
    return _section(md, TITLE), md


def _block(sec: str, head: str) -> str:
    return sec.split(f"### {head}\n", 1)[1].split("\n### ", 1)[0]


def _row(sec: str, ga: str) -> str:
    return next(ln for ln in sec.splitlines() if ln.startswith("| ") and f"`{ga}`" in ln)


# ---------------------------------------------------------------------------- case A
def test_version_mismatch_one_maven_version(tmp_path):
    sec, md = _render(tmp_path, [(L4, "3.0.0-beta3", ["IVAS reports 3.0.0-beta3, Maven resolves 2.26.1"], "CVE-2026-1",
                                  [], "")])
    assert _row(sec, L4).split(" | ")[2:4] == ["2.26.1 (IVAS 보고: 3.0.0-beta3)", "확인 필요"]
    b = _block(sec, f"`{L4}` 3.0.0-beta3")
    assert b.splitlines() == [
        "",
        ("- 필요한 조치: IVAS 담당자에게 이 라이브러리를 어느 파일에서 3.0.0-beta3 버전으로 찾았는지 확인해야 합니다. "
        "Maven 빌드가 사용하는 버전: 2.26.1."),
        ("- 조치하지 못한 이유: IVAS는 3.0.0-beta3 버전을 보고했지만, Maven은 2.26.1 버전을 사용합니다. "
        "Maven 빌드에 3.0.0-beta3 버전이 없어 바꿀 곳을 찾지 못했습니다."),
        ("- 해야 할 일: IVAS 담당자에게 3.0.0-beta3 버전이 검출된 위치를 확인해 주세요. 지금 사용하는 버전(2.26.1)에도 "
        "같은 취약점이 있는지 함께 확인해 주세요."),
    ]
    assert "지금 3.0.0-beta3" not in md and "pom의 버전을 직접 올려" not in sec
    assert _detached(sec) == [], _detached(sec)


def test_version_mismatch_two_maven_versions_and_a_patched_hint(tmp_path):
    sec, _md = _render(tmp_path, [(L4, "3.0.0-beta3", ["IVAS reports 3.0.0-beta3, Maven resolves 2.17.0, 2.26.1"],
                                   "CVE-2026-1", [], "2.25.3")])
    assert _row(sec, L4).split(" | ")[2:4] == ["2.17.0, 2.26.1 (IVAS 보고: 3.0.0-beta3)", "2.25.3 이상"]
    b = _block(sec, f"`{L4}` 3.0.0-beta3")
    assert ("- 필요한 조치: IVAS 담당자에게 이 라이브러리를 어느 파일에서 3.0.0-beta3 버전으로 찾았는지 확인해야 합니다. "
            "Maven 빌드가 사용하는 버전: 2.17.0, 2.26.1. IVAS가 알려 준 패치 버전: 2.25.3.") in b
    assert "지금 사용하는 버전(2.17.0, 2.26.1)에도" in b


def test_maven_versions_of_several_residuals_are_unioned_in_first_seen_order(tmp_path):
    sec, _md = _render(tmp_path, [(LIB, "3.0", ["IVAS reports 3.0, Maven resolves 2.5, 2.1",
                                                "IVAS reports 3.0, Maven resolves 2.1, 2.7"], "CVE-2026-2", [], "")])
    assert _row(sec, LIB).split(" | ")[2] == "2.5, 2.1, 2.7 (IVAS 보고: 3.0)"
    b = _block(sec, f"`{LIB}` 3.0")
    assert "Maven 빌드가 사용하는 버전: 2.5, 2.1, 2.7." in b
    assert b.count("- 해야 할 일:") == 1 and b.count("- 필요한 조치:") == 1


# ---------------------------------------------------------------------------- case B
def test_no_version_with_maven_versions(tmp_path):
    sec, _md = _render(tmp_path, [(LIB, "", [f"IVAS reports {LIB} without a version; Maven resolves 1.0, 1.1"],
                                   "CVE-2026-3", [], "")])
    assert _row(sec, LIB).split(" | ")[2:4] == ["1.0, 1.1 (IVAS 보고: 버전 없음)", "확인 필요"]
    b = _block(sec, f"`{LIB}` -")
    assert b.splitlines()[1:] == [
        ("- 필요한 조치: IVAS가 이 라이브러리를 버전 없이 보고했습니다. IVAS 담당자에게 어느 파일에서 찾았는지 확인해야 "
        "합니다. Maven 빌드가 사용하는 버전: 1.0, 1.1."),
        f"- 조치하지 못한 이유: IVAS가 {LIB} 라이브러리를 버전 없이 보고했습니다. Maven이 사용하는 버전: 1.0, 1.1.",
        "- 해야 할 일: IVAS 담당자에게 이 라이브러리가 검출된 위치와 버전을 확인해 주세요.",
    ]


def test_no_version_without_maven_versions(tmp_path):
    sec, _md = _render(tmp_path, [(LIB, "", [f"IVAS reports {LIB} without a version"], "CVE-2026-3", [], "")])
    assert _row(sec, LIB).split(" | ")[2:4] == ["-", "확인 필요"]
    b = _block(sec, f"`{LIB}` -")
    assert ("- 필요한 조치: IVAS가 이 라이브러리를 버전 없이 보고했습니다. IVAS 담당자에게 어느 파일에서 찾았는지 확인해야 "
            "합니다.\n") in b + "\n"
    assert "Maven 빌드가 사용하는 버전" not in b


# ---------------------------------------------------------------------------- case C
def test_absent_from_the_maven_build(tmp_path):
    sec, _md = _render(tmp_path, [(LIB, "1.2.3", [f"IVAS reports {LIB} 1.2.3, Maven does not resolve {LIB} in any module"],
                                   "CVE-2026-4", [], "1.2.4")])
    assert _row(sec, LIB).split(" | ")[2:4] == ["Maven 빌드에 없음 (IVAS 보고: 1.2.3)", "1.2.4 이상"]
    b = _block(sec, f"`{LIB}` 1.2.3")
    assert b.splitlines()[1:] == [
        ("- 필요한 조치: IVAS 담당자에게 이 라이브러리를 어느 파일에서 찾았는지 확인해야 합니다. Maven 빌드는 이 라이브러리를 "
        "사용하지 않습니다."),
        (f"- 조치하지 못한 이유: IVAS는 {LIB} 1.2.3 버전을 보고했지만, 어느 모듈에서도 Maven이 {LIB} 라이브러리를 사용하지 "
        "않습니다."),
        "- 해야 할 일: IVAS 담당자에게 1.2.3 버전이 검출된 위치를 확인해 주세요.",
    ]


# ---------------------------------------------------------------------------- units that stay as before
OLD_A = ["- 필요한 조치: IVAS 담당자에게 이 취약점을 고친 버전을 확인해야 합니다(지금 3.0.0-beta3).",
         ("- 조치하지 못한 이유: IVAS는 3.0.0-beta3 버전을 보고했지만, Maven은 2.26.1 버전을 사용합니다. Maven 의존성 분석은 "
         "완전하지 않습니다."),
         "- 해야 할 일: 담당 팀에서 확인한 뒤 pom의 버전을 직접 올려 주세요."]


def test_an_incomplete_resolution_renders_as_before(tmp_path):
    sec, _md = _render(tmp_path, [(L4, "3.0.0-beta3", [("IVAS reports 3.0.0-beta3, Maven resolves 2.26.1 (resolution "
                                                       "incomplete)")], "CVE-2026-1", ["app/x.jar"], "")])
    assert _row(sec, L4).split(" | ")[2:4] == ["3.0.0-beta3", "알 수 없음"]
    assert _block(sec, f"`{L4}` 3.0.0-beta3").splitlines()[1:] == OLD_A


def test_one_complete_and_one_incomplete_residual_render_as_before(tmp_path):
    sec, _md = _render(tmp_path, [(L4, "3.0.0-beta3", ["IVAS reports 3.0.0-beta3, Maven resolves 2.26.1",
                                                       ("IVAS reports 3.0.0-beta3, Maven resolves 2.26.1 (resolution "
                                                       "incomplete)")], "CVE-2026-1", [], "")])
    b = _block(sec, f"`{L4}` 3.0.0-beta3")
    assert OLD_A[0] in b and OLD_A[2] in b and "IVAS 보고" not in sec and "IVAS가 찾은 위치" not in b


def test_a_unit_mixing_this_group_with_another_reason_renders_as_before(tmp_path):
    sec, _md = _render(tmp_path, [(LIB, "1.0", ["IVAS reports 1.0, Maven resolves 1.1",
                                                ("transitive dependency com.example:lib resolves as a non-jar type or with "
                                                "a classifier (type/classifier variant (jar/linux)); a plain override "
                                                "entry would not govern it")], "CVE-2026-5", ["app/x.jar"], "")])
    assert _row(sec, LIB).split(" | ")[2:4] == ["1.0", "알 수 없음"]
    b = _block(sec, f"`{LIB}` 1.0")
    assert "- 필요한 조치: IVAS 담당자에게 이 취약점을 고친 버전을 확인해야 합니다(지금 1.0)." in b
    assert "- 조치하지 못한 이유: IVAS는 1.0 버전을 보고했지만, Maven은 1.1 버전을 사용합니다." in b
    assert "- 해야 할 일: 담당 팀에서 확인한 뒤 pom의 버전을 직접 올려 주세요." in b
    assert "IVAS가 찾은 위치" not in b and "IVAS 보고" not in sec


def test_a_unit_of_another_reason_is_untouched_beside_a_mismatch_unit(tmp_path):
    sec, _md = _render(tmp_path, [
        (OTHER, "2.0", ["version of com.example:other comes from the built-in property project.version"], "CVE-2026-6",
         ["app/y.jar"], ""),
        (L4, "3.0.0-beta3", ["IVAS reports 3.0.0-beta3, Maven resolves 2.26.1"], "CVE-2026-1", ["app/x.jar"], ""),
    ])
    assert _row(sec, OTHER).split(" | ")[2:4] == ["2.0", "알 수 없음"]
    b = _block(sec, f"`{OTHER}` 2.0")
    assert b.splitlines()[1] == "- 필요한 조치: IVAS 담당자에게 이 취약점을 고친 버전을 확인해야 합니다(지금 2.0)."
    assert "IVAS가 찾은 위치" not in b
    assert "IVAS가 찾은 위치: `app/x.jar`" in _block(sec, f"`{L4}` 3.0.0-beta3")


# ---------------------------------------------------------------------------- IVAS locations
def test_locations_keep_ivas_order_dedupe_cap_and_drop_unsafe_paths(tmp_path):
    locs = ["app/b.jar", "/opt/server/app/a.jar", "app/a.jar", "app/b.jar", "app\\c.jar", "../outside/d.jar",
            "C:/work/e.jar", "app/d.jar", "app/e.jar"]
    extra = Finding(id="CVE-2026-9", kind="library", identifier=L4, version="3.0.0-beta3", action="NE", score=5.0,
                    locations=["app/f.jar", "app/a.jar", "app/g.jar"])
    sec, _md = _render(tmp_path, [(L4, "3.0.0-beta3", ["IVAS reports 3.0.0-beta3, Maven resolves 2.26.1"], "CVE-2026-1",
                                   locs, "")], findings=[extra])
    # the unit's residuals name only CVE-2026-1: a finding of another id is not the unit's
    b = _block(sec, f"`{L4}` 3.0.0-beta3")
    assert "- IVAS가 찾은 위치: `app/b.jar`, `app/a.jar`, `app/c.jar`, `app/d.jar`, `app/e.jar`\n" in b + "\n"
    lines = b.splitlines()
    assert lines.index(next(x for x in lines if x.startswith("- IVAS가 찾은 위치"))) == \
        lines.index(next(x for x in lines if x.startswith("- 해야 할 일"))) + 1
    assert "/opt/server" not in sec and "outside" not in sec and "C:/" not in sec


def test_locations_over_five_say_how_many_more(tmp_path):
    locs = [f"app/lib/x{i}.jar" for i in range(8)] + ["app/lib/x0.jar"]
    sec, _md = _render(tmp_path, [(L4, "3.0.0-beta3", ["IVAS reports 3.0.0-beta3, Maven resolves 2.26.1"], "CVE-2026-1",
                                   locs, "")])
    want = ", ".join(f"`app/lib/x{i}.jar`" for i in range(5)) + " 외 3곳"
    assert f"- IVAS가 찾은 위치: {want}" in sec


def test_locations_with_markdown_characters_are_escaped(tmp_path):
    sec, _md = _render(tmp_path, [(LIB, "1.2.3", [f"IVAS reports {LIB} 1.2.3, Maven does not resolve {LIB} in any module"],
                                   "CVE-2026-4", ["app/a|b.jar", "app/c`d.jar"], "")])
    assert "- IVAS가 찾은 위치: `app/a\\|b.jar`, `app/c'd.jar`" in sec


def test_no_location_line_without_safe_locations(tmp_path):
    sec, _md = _render(tmp_path, [(LIB, "", [f"IVAS reports {LIB} without a version"], "CVE-2026-3",
                                   ["/abs/x.jar", "../y.jar"], "")])
    assert "IVAS가 찾은 위치" not in sec
    sec, _md = _render(tmp_path, [(LIB, "", [f"IVAS reports {LIB} without a version"], "CVE-2026-3", [], "")])
    assert "IVAS가 찾은 위치" not in sec
