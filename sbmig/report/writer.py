"""실행 디렉토리에 report.json과 report.md를 쓰고, 콘솔에 실행 요약(rich 표)을 출력하는 모듈.

After the final build and the KB record the orchestrator calls `write_report` and the CLI calls
`console_summary`; then the CLI prints the `SBMIG-RESULT` line. report.json is the same in every language;
only report.md follows `report.language`. The company's Windows console (cp949) cannot print characters such
as the em dash, so console lines stay ASCII where possible.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from sbmig.core.models import RunReport

from .errors import (
    OPEN_STATUSES,
    case_rows,
    counts_text,
    entries_of,
    entry_text,
    seen_groups,
    stats_text,
    status_counts,
    tries_text,
    where,
)
from .i18n import normalize
from .markdown import (
    BLOCKED_TITLE,
    blocked_count_line,
    converted_nothing,
    group_by_file,
    render_markdown,
    upgraded,
)
from .result_line import conversion_complete, passed_build_veto

log = logging.getLogger("sbmig.report")


def report_language(cfg: Any = None) -> str:
    """보고서 언어(``cfg.report.language``, "en" 또는 "ko")를 반환한다.
    설정이 없거나 모르는 값이면 "en"을 반환한다."""
    return normalize(getattr(getattr(cfg, "report", None), "language", None) if cfg is not None else None)


def write_report(report: RunReport, ws: Any, cfg: Any = None, *, language: Optional[str] = None) -> dict[str, str]:
    """실행 디렉토리에 report.json과 report.md를 쓰고 두 경로를 반환한다.
    report.md는 ``language``(없으면 설정의 언어)로 만든다.
    ``cfg``는 ``render_markdown``에도 넘긴다. javax jar 섹션이 회사 그룹을 판단할 때 쓴다.

    Returns {"report_json": path, "report_md": path}."""
    run_dir = ws.run_dir
    run_dir.mkdir(parents=True, exist_ok=True)
    out: dict[str, str] = {}
    jp = run_dir / "report.json"
    out["report_json"] = str(jp)
    mp = run_dir / "report.md"
    out["report_md"] = str(mp)
    report.outputs.update({k: v for k, v in out.items() if k not in report.outputs})
    settle_report(report)         # 업그레이드 방식 실행의 예정 문장을 결과 문장으로 바꾼 뒤에 쓴다
    jp.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    mp.write_text(render_markdown(report, language=normalize(language) if language else report_language(cfg),
                                  cfg=cfg), encoding="utf-8")
    log.info("report written: %s", mp)
    return out


def settle_report(report: RunReport) -> RunReport:
    """업그레이드 방식 실행이면 분석 때 쓴 프레임워크 예정 줄을 결과에 맞는 지난 문장으로 보고서 안에서 바꾼다.
    report.json, 콘솔, 보고서 렌더러가 모두 같은 줄을 읽게 한다. 다시 호출해도 바뀌지 않는다. 같은 보고서를 반환한다.

    `markdown.settled_upgrade_report` decides (the facts `built` / `reason` come from the report); only
    `manual_followups` and `handover.from_here` are assigned back, so a run that is not in the upgrade way is
    untouched and writes the same bytes."""
    try:
        _settle_kind(report)
        from .markdown import settled_upgrade_report
        done = settled_upgrade_report(report)
    except Exception as e:  # noqa: BLE001 - 문장을 바꾸지 못해도 보고서는 쓴다
        log.warning("report: the framework upgrade line was not settled: %s", type(e).__name__)
        return report
    if done is report:
        return report
    report.manual_followups = list(done.manual_followups)
    if report.handover is not None and done.handover is not None:
        report.handover.from_here = list(done.handover.from_here)
    return report


def upgrade_raised(report: RunReport) -> bool:
    """적용한 업그레이드가 프레임워크 버전을 바꿨으면 True를 반환한다. 올리기 전 버전을 모르면 바꾼 것으로 본다.

    The same rule as the report's own (`markdown.version_kept`), so both settle to the same sentence."""
    from .markdown import version_kept
    u = getattr(report, "upgrade", None)
    return u is None or not version_kept(u)


def _settle_kind(report: RunReport) -> None:
    """분석 때 "올릴 예정"이라고 쓴 프레임워크 줄을, 실제로 한 업그레이드 종류와 버전 변화에 맞는 지난 문장으로 바꾼다.
    보고서를 쓰기 직전에 호출하고, 후속 작업과 인수인계의 같은 줄을 ``report`` 안에서 바꾼다.
    업그레이드를 적용하지 않은 실행이면 아무것도 바꾸지 않는다.

    `docs/FW-UPGRADE.md` section 11: `kind` = `markdown.upgrade_kind`, `raised` = `upgrade_raised`, `whole` =
    `markdown.whole_project_made`; `built` / `reason` as
    `markdown.settled_upgrade_report` decides them. Runs before that function, which then finds no planned line
    left to settle (its own call stays the fallback for a report rendered without the writer)."""
    from sbmig.analyze.framework import settle_upgrade_line

    from .markdown import upgrade_end, upgrade_kind, upgraded, whole_project_made
    use = getattr(getattr(report, "profile", None), "framework", None)
    if use is None or not upgrade_end(report) or not upgraded(report):
        return
    facts = dict(built=report.final_build is not None, reason=upgrade_end(report) == "reason",
                 kind=upgrade_kind(report.upgrade), raised=upgrade_raised(report),
                 whole=whole_project_made(report.upgrade))
    report.manual_followups = settle_upgrade_line(list(report.manual_followups or []), use, True, **facts)
    if report.handover is not None:
        report.handover.from_here = settle_upgrade_line(list(report.handover.from_here or []), use, True, **facts)


def advisory_lines(report: RunReport) -> list[str]:
    """콘솔과 CLI에 쓸 권고 줄을 만든다. 권고마다 한 줄, 그리고 인수인계 개수 한 줄이다."""
    out: list[str] = []
    for f in report.advisories:
        out.append(f"advisory {f.advisory_id} → {f.outcome}")
    h = report.handover
    if h is not None:
        out.append(f"handover: {len(h.changes)} versions replaced, {len(h.carried_over)} carried over, "
                   f"{len(h.from_here)} items for the owners")
    return out


def properties_console_line(report: RunReport) -> Optional[str]:
    """인수인계에 외부 설정 키가 있으면 콘솔 한 줄을 만든다. 형식은 ``properties to set: N (placeholders in <파일>)``이다.
    키 목록과 플레이스홀더 파일은 같은 조사 결과에서 읽는다. ``report.properties``가 없으면 ``profile.properties``다.
    외부 설정 키가 없으면 None을 반환한다."""
    from .handover import external_to_set

    h = report.handover
    if h is None or not h.properties_to_set:
        return None
    inv = report.properties if report.properties is not None else getattr(report.profile, "properties", None)
    n = len(external_to_set(inv)) or len(h.properties_to_set)
    files = list(getattr(inv, "placeholder_files", None) or [])
    return f"properties to set: {n}" + (f" (placeholders in {', '.join(files)})" if files else "")


def review_console_line(report: RunReport) -> Optional[str]:
    """구조 검토 결과를 콘솔 한 줄로 만든다. cp949 콘솔에서 깨지지 않게 em dash와 백틱을 뺀다.
    검토가 없었으면 None을 반환한다."""
    rv = report.structure_review
    if rv is None:
        return None
    from .markdown import review_summary
    return "structure review: " + review_summary(rv).replace(" — ", " - ").replace("`", "")


def error_list_console_line(report: RunReport) -> Optional[str]:
    """오류 목록을 전체 수, 상태별 수, 단계별 수가 담긴 콘솔 한 줄로 만든다.
    오류 목록이 없으면 None을 반환한다.
    예: ``error list: 25 - resolved 23, unresolved 2 (compile 23, restructure 1, build 1)``"""
    entries = entries_of(report)
    if not entries:
        return None
    by_seen = ", ".join(f"{k} {len(v)}" for k, v in seen_groups(entries).items())
    return f"error list: {len(entries)} - {counts_text(status_counts(entries))} ({by_seen})"


CONSOLE_CASES = 15
CONSOLE_OPEN = 10


def console_summary(report: RunReport, console: Optional[Any] = None) -> None:
    """``sbmig run``이 끝날 때 콘솔 요약을 출력한다.
    순서는 결과, 오류 수, 차단, 권고, 케이스별 수정, 열린 오류, 구조 검토, LLM 비용, 외부 설정, 후속 작업이다.
    ``SBMIG-RESULT`` 줄은 이 다음에 CLI가 출력한다."""
    from rich.console import Console
    from rich.table import Table

    console = console or Console()
    settle_report(report)          # write_report가 이미 바꿨으면 그대로다
    ok = "[bold green]BUILD SUCCESS[/]" if report.success else "[bold red]NOT BUILDING[/]"
    if converted_nothing(report):        # 빌드는 통과했지만 변환이 실패한 프레임워크 실행
        ok = "[bold red]NOT CONVERTED (the build passed)[/]"
    elif not report.success and conversion_complete(report) and upgraded(report):
        # 프레임워크 업그레이드를 적용하고 변환을 마친 실행. 보고서 머리 표의 결과 칸과 같은 이름이다
        ok = "[bold yellow]UPGRADED AND CONVERTED (the build does not pass)[/]"
    elif not report.success and conversion_complete(report):    # 변환을 마친 프레임워크 실행. 빌드가 실패해도 변환 완료다
        ok = "[bold yellow]CONVERTED (the build does not pass)[/]"
    elif passed_build_veto(report) == "hollow-reactor":       # 빌드는 통과했지만 소스가 reactor 밖에 있어 이관되지 않았다
        ok = "[bold red]SOURCES NOT MIGRATED (the build passed)[/]"
    elif passed_build_veto(report) == "restructure-failed":   # 빌드는 통과했지만 재구성이 실패했다
        ok = "[bold red]RESTRUCTURE FAILED (the build passed)[/]"
    # 콘솔 줄은 ASCII로 쓴다. cp949 콘솔(Windows, 리다이렉트, 작업 스케줄러)은 em dash나 체크 표시를 출력하지 못한다.
    # CLI도 stdout / stderr에 errors="replace"를 건다
    console.print(f"\n[bold]{report.project_name}[/] ({report.case_type.value}) - {ok}   run {report.run_id}")
    el = error_list_console_line(report)
    if el:
        console.print(el, markup=False, highlight=False)
    if report.blocked:
        console.print(f"[bold yellow]blocked:[/] {blocked_count_line(report.blocked).replace(' — ', ' - ')}")
    for line in advisory_lines(report):
        console.print(line, markup=False, highlight=False)
    entries = entries_of(report)
    rows = case_rows(entries)
    if rows:
        t = Table(title=f"fixes by case ({len(rows)})", show_lines=False)
        for col in ("case", "errors", "tries", "changes", "script"):
            t.add_column(col, overflow="fold")
        for row in rows[:CONSOLE_CASES]:
            script = (f"v{row.script_version} {row.script}" if row.script_version else row.script) or \
                ("no script" if row.no_script_reason else "-")
            t.add_row(row.case_id, f"{row.resolved}/{row.entries} resolved",
                      tries_text(row.tries).replace(" · ", "; ")[:120] or "-",
                      stats_text(row.changes, limit=3, code=False, minus="-") or "-", script)
        if len(rows) > CONSOLE_CASES:
            t.caption = f"... {len(rows) - CONSOLE_CASES} more (report.md, Fixes by case)"
        console.print(t)
    left = [(i, e) for rows_ in seen_groups(entries).values() for i, e in rows_ if e.status in OPEN_STATUSES]
    if left:
        ut = Table(title=f"unresolved ({len(left)})")
        for col in ("#", "where", "case", "message"):
            ut.add_column(col, overflow="fold")
        for i, e in left[:CONSOLE_OPEN]:
            ut.add_row(str(i), where(e) or "-", e.case_id or "-", entry_text(e)[:160])
        if len(left) > CONSOLE_OPEN:
            ut.caption = f"... {len(left) - CONSOLE_OPEN} more (report.md, Error list)"
        console.print(ut)
    # 오류 목록을 남기기 전에 멈춘 실행만 이전 형식의 unresolved 표를 쓴다
    elif report.unresolved and not entries:
        ut = Table(title=f"unresolved ({len(report.unresolved)})")
        ut.add_column("file")
        ut.add_column("errors")
        for key, errs in list(group_by_file(report.unresolved).items())[:15]:
            ut.add_row(key, "\n".join(e.message[:120] for e in errs[:3]) + (" …" if len(errs) > 3 else ""))
        console.print(ut)
    rl = review_console_line(report)
    if rl:
        console.print(rl, markup=False, highlight=False)
    u = report.llm_usage
    console.print(f"LLM: {u.calls} call(s), {u.input_tokens}/{u.output_tokens} tokens"
                  + (f"   flags: {', '.join(report.flags)}" if report.flags else ""))
    if report.llm_cost is not None and (report.llm_cost.by_model or u.calls):
        from .cost import fmt_money
        c = report.llm_cost
        extra = f" (+ unpriced: {', '.join(c.unpriced_models)})" if c.unpriced_models else ""
        console.print(f"LLM cost: {fmt_money(c.total, c.currency)}{extra}")
    if report.blocked:
        bt = Table(title=f"{BLOCKED_TITLE} ({len(report.blocked)})")
        for col in ("reason", "artifact / owner", "files", "suggestion"):
            bt.add_column(col, overflow="fold")
        for b in report.blocked[:15]:
            who = b.artifact.coordinates if b.artifact else (b.owner_class or "-")
            bt.add_row(b.reason.value, who, ", ".join(b.files[:3]) + (" …" if len(b.files) > 3 else ""),
                       b.suggestion[:200])
        console.print(bt)
    pl = properties_console_line(report)
    if pl:
        console.print(pl, markup=False, highlight=False)
    for f in report.manual_followups[:10]:
        console.print(f"[yellow]follow-up[/] {f}")
    if report.outputs.get("report_md"):
        console.print(f"report: {report.outputs['report_md']}")
