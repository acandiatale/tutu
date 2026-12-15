"""v2.1z-ed rule 2: in a run that stopped (`aborted`), the stop reason is the FIRST item of 「확인해 주세요」 and every
other item keeps its order after it. Every sentence of the guide that pointed at 「확인해 주세요」의 첫 항목 (the item that
was first before the move) now names its new place. A company requester had read a Struts 1 traces note, listed first,
as the reason the run stopped. The `en` layout is untouched (its goldens pin it)."""
from __future__ import annotations

import pytest

from sbmig.analyze import analyze_project
from sbmig.core.models import BuildResult, HandoverSummary
from sbmig.core.workspace import Workspace
from sbmig.report import guide_ko
from sbmig.report.markdown import render_markdown

from ..loop.fakes import FakeBuildRunner, ok_build
from ..loop.test_orchestrator import make_orch
from .test_guide_ko import aborted_report
from .test_rewrite_failed_report import reduced_failed

STOP = guide_ko.STOP_ITEM_LEAD


def _run(cfg, tmp_path, files: dict[str, str], **run_kw):
    src = tmp_path / "src" / "proj"
    for rel, text in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-run")
    ws.git_init()
    orch = make_orch(cfg, ws, analyzer=analyze_project, build=FakeBuildRunner(ws, fn=lambda w, c: ok_build()))
    return orch.run(**run_kw)


def _check(md: str) -> list[str]:
    body = md.split("## 확인해 주세요", 1)[1].split("\n## ", 1)[0]
    return [ln for ln in body.splitlines() if ln[:1].isdigit()]


def _refused(kind: str, cfg, tmp_path):
    if kind == "adf":
        from ..loop import test_adf_project as m
        files = {**m.BASE, **m.FAM_A, **m.FAM_B, **m.FAM_C, **m.FAM_D}
        return _run(cfg, tmp_path, files), "ADF 프로젝트라 변환이 불가능합니다(근거:"
    if kind == "struts1":
        from ..loop import test_struts1_project as m
        return _run(cfg, tmp_path, m.STRUTS1), "Struts 1 프로젝트라 변환하지 않았습니다."
    from ..loop import test_framework_floor_runs as m
    c = m._cfg(cfg)
    c.upgrade.min_version = c.upgrade.version = "2.0.0"
    src = m._files("1.0.0")
    return _run(c, tmp_path, src, framework_mode="reduced"), "지원하는 버전(2 버전 이상)보다 낮은 Example 프레임워크를 찾은 곳"


@pytest.mark.parametrize("kind", ["adf", "struts1", "floor"])
def test_a_run_refused_at_intake_says_the_stop_first_and_the_finding_second(cfg, tmp_path, kind):
    report, finding = _refused(kind, cfg, tmp_path)
    assert "aborted" in report.flags
    items = _check(render_markdown(report, "ko", cfg))
    assert len(items) == 2
    assert items[0].startswith(f"1. {STOP} — ") and items[1].startswith(f"2. {finding}")
    # the hand-over record keeps its order: the finding first, the stop line after it
    assert report.handover.from_here[0].startswith(("ADF project", "Struts 1 project:", "framework version not supported:"))
    assert report.handover.from_here[1].startswith("run aborted: ")


def test_adf_flag_note_points_at_the_finding_where_it_now_is(cfg, tmp_path):
    report, _ = _refused("adf", cfg, tmp_path)
    md = render_markdown(report, "ko", cfg)
    assert "「ADF 규모」와 「확인해 주세요」의 두 번째 항목을 봐 주세요." in md and "의 첫 항목" not in md


def test_a_failed_conversion_then_a_stop_keeps_every_other_item_in_order():
    before = guide_ko._items_before_stop(_stopped_after_rewrite_failure())
    r = _stopped_after_rewrite_failure()
    after = guide_ko.check_items(r)
    assert after[0] == f"{STOP} — stopped by user (stop.request)"
    assert after[1:] == [x for x in before if not x.startswith(STOP)]
    assert after[1].startswith("**자동 변환 실패**")
    md = render_markdown(r, "ko")
    assert "원인은 「확인해 주세요」의 두 번째 항목에 있습니다." in md and "의 첫 항목" not in md


def _stopped_after_rewrite_failure():
    r = reduced_failed(False)
    r.flags.append("aborted")
    r.manual_followups.append("run aborted: stopped by user (stop.request)")
    return r


def test_the_http_blocker_note_points_at_the_hand_over_line():
    line = ("Maven (3.8.1+) refuses the HTTP repository http://repo.example.test/maven via the blocked mirror "
            "`maven-default-http-blocker` — have the repository served over HTTPS or add a mirror for it")
    r = aborted_report(flags=["infra:http-blocked", "aborted:http-blocked", "aborted"],
                       manual_followups=[line, "run aborted: " + line],
                       final_build=BuildResult(ok=False, goal="clean package", command=[], exit_code=1, duration_s=1,
                                               log_path="/out/run-1/logs/011-build-verify.log"))
    r.handover = HandoverSummary(from_here=[line])
    items = _check(render_markdown(r, "ko"))
    assert items[0].startswith(f"1. {STOP} — ") and items[1].startswith("2. **Maven 저장소 접근 차단**")
    assert "Maven settings를 고쳐 주세요(「확인해 주세요」의 두 번째 항목 참고)" in render_markdown(r, "ko")


def test_a_failed_upgrade_lists_the_stop_first():
    from sbmig.loop import upgrade as up_mod

    from .test_framework_upgrade_report import converted, framework_followup, info
    r = converted()
    r.framework_mode = "upgrade"
    r.profile.framework.way = "upgrade"
    r.flags += ["aborted", up_mod.FLAG_FAILED]
    r.manual_followups = [framework_followup(r.profile.framework),
                          "run aborted: " + up_mod.FAILED_PREFIX + "RuntimeError: x — the project was left as the recipes left it"]
    r.upgrade = info(upgraded=False, items=[], items_total=0)
    before = guide_ko._items_before_stop(r)
    after = guide_ko.check_items(r)
    assert before[-1].startswith(STOP) and after[0] == before[-1] and after[1:] == before[:-1]


# --------------------------------------------------------------------------------------- unchanged
def test_a_run_that_did_not_stop_is_unchanged():
    r = reduced_failed(False)
    assert guide_ko.check_items(r) == guide_ko._items_before_stop(r)
    assert guide_ko.check_items(r)[0].startswith("**자동 변환 실패**")
    assert "원인은 「확인해 주세요」의 첫 항목에 있습니다." in render_markdown(r, "ko")


def test_a_stop_that_was_already_first_changes_nothing():
    r = aborted_report()
    assert guide_ko._first_item_shift(r) == 0
    assert guide_ko.check_items(r)[0].startswith(STOP)


# ------------------------------------------------------------------------------- review fixes (W1, W4)
def _upgrade_run(stopped: bool):
    from sbmig.loop import upgrade as up_mod

    from .test_framework_upgrade_report import converted, framework_followup, info
    r = converted()
    r.framework_mode = "upgrade"
    r.profile.framework.way = "upgrade"
    r.upgrade = info(upgraded=False, items=[], items_total=0)
    if stopped:
        r.flags += ["aborted", up_mod.FLAG_FAILED]
        tail = ["run aborted: " + up_mod.FAILED_PREFIX + "RuntimeError: x — the project was left as the recipes left it"]
    else:
        tail = [up_mod.skipped_line("nothing to upgrade")]
    r.manual_followups = [framework_followup(r.profile.framework)] + tail
    return r


def test_a_failed_upgrade_points_at_the_first_item_not_below():
    md = render_markdown(_upgrade_run(True), "ko")
    assert guide_ko.UP_REASON_FIRST_KO in md and guide_ko.UP_REASON_BELOW_KO not in md
    items = _check(md)
    assert items[0].startswith(f"1. {STOP} — ")
    assert any(guide_ko.UP_REASON_FIRST_KO in x for x in items[1:])


def test_an_upgrade_that_was_skipped_keeps_the_item_below():
    md = render_markdown(_upgrade_run(False), "ko")
    assert guide_ko.UP_REASON_BELOW_KO in md and guide_ko.UP_REASON_FIRST_KO not in md
    items = _check(md)
    at = next(i for i, x in enumerate(items) if guide_ko.UP_REASON_BELOW_KO in x)
    assert at + 1 < len(items)                                           # the reason really is a later item


def test_the_pointer_text_is_the_framework_sentence():
    from sbmig.analyze.framework import UPGRADE_NOT_APPLIED_BODY
    assert guide_ko.UP_REASON_BELOW_KO in UPGRADE_NOT_APPLIED_BODY


def _blocked(stopped: bool):
    from sbmig.core.models import BlockedItem, BlockReason, Phase
    item = BlockedItem(id="b1", reason=list(BlockReason)[0], phase=Phase.VERIFY, cluster_id="c1",
                       suggestion="publish the parent")
    if stopped:
        return aborted_report(flags=["aborted:parent-not-found", "aborted"], blocked=[item],
                              manual_followups=["run aborted: the configured parent com.example:base-parent:4.0.0 is not "
                                                "resolvable"])
    return aborted_report(flags=[], manual_followups=[], blocked=[item])


BLOCKED_HEAD = "프로젝트 안에서 해결할 수 없어 손대지 않은 항목이 1건 있습니다. 라이브러리 담당자나 환경 쪽의 조치가 필요합니다."


def test_a_stopped_run_does_not_say_the_rest_went_on():
    md = render_markdown(_blocked(True), "ko")
    section = md.split("## 진행하지 않은 항목", 1)[1].split("\n## ", 1)[0]
    assert f"\n{BLOCKED_HEAD}\n" in section and "나머지 전환은 그대로 진행했습니다" not in md


def test_a_run_that_did_not_stop_keeps_the_sentence():
    md = render_markdown(_blocked(False), "ko")
    assert f"\n{BLOCKED_HEAD} 나머지 전환은 그대로 진행했습니다.\n" in md
