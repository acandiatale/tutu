"""사내 프레임워크 버전이 지원하는 버전보다 낮은 프로젝트를 접수 또는 분석에서 거절하는 모듈.

The orchestrator calls `check_intake` right after the Struts 1 check and before the conversion of mode `convert`
(the conversion replaces the tree and the as-is version is gone afterwards; no Maven call), `after_convert` once
`_intake_convert` returned, and `check_analysis` in `_step_analyze` after `_check_framework` finished the evidence
(the transitive lookup included) and before the advisories. A run whose tree the conversion replaced keeps the
intake answer; every other run of flow `full` is judged at analysis. The answer is computed once per run and
written once (journal `framework_floor`, one log line); the report side (flag, lines) is applied again when the
analysis runs a second time on a report restored to its state before the first analysis. With
`framework.min_supported_version` empty or `framework.artifacts` empty nothing here writes anything.
Contract: docs/INTERFACES.md "v2.1z-dn", "v2.1z-gd".
"""
from __future__ import annotations

import logging
from typing import Any

from sbmig.analyze import framework_floor as ff
from sbmig.core.models import FLOW_FULL, FRAMEWORK_MODE_CONVERT

log = logging.getLogger("sbmig.loop.framework_floor")


def floor_value(orch: Any) -> str:
    """이 실행에 쓸 지원 버전 하한을 반환한다. 검사하지 않는 실행이면 빈 문자열이다.
    전체 진행(``full``)이고, 설정 값과 ``framework.artifacts``가 모두 있어야 한다."""
    if orch._flow != FLOW_FULL:
        return ""
    fcfg = getattr(orch.cfg, "framework", None)
    if fcfg is None or not getattr(fcfg, "enabled", False):
        return ""
    return str(getattr(fcfg, "min_supported_version", "") or "").strip()


def _record(orch: Any, res: ff.FloorResult) -> None:
    """판단 결과를 실행에 한 번만 기록한다. 저널 한 줄과 로그 한 줄이다."""
    if getattr(orch, "_fw_floor_written", False):
        return
    orch._fw_floor_written = True
    orch.ws.journal(res.journal())
    line = ff.log_line(res, orch._framework_name())
    if res.result == "below":
        log.error("%s", line)                    # 거절한 프로젝트를 grep으로 찾는 한 줄
    else:
        log.info("%s", line)


def _apply_unknown(orch: Any, report: Any, res: ff.FloorResult) -> None:
    """프레임워크 버전이 지원 범위인지 알 수 없었다는 인수인계 줄을 넣는다. 거절하지 않고 실행은 계속한다."""
    line = ff.unknown_followup(res, orch._framework_name())
    if line not in report.manual_followups:
        report.manual_followups.append(line)


def _refuse(orch: Any, report: Any, res: ff.FloorResult) -> None:
    """거절을 보고서에 남긴다. 플래그, 인수인계 첫 줄, 중단 사유다. 이미 중단한 실행이면 사유를 더하지 않는다."""
    name = orch._framework_name()
    orch._flag(ff.FLOOR_FLAG)
    line = ff.refusal_followup(res, name)
    if line not in report.manual_followups:
        report.manual_followups.insert(orch._first_lines_end(report), line)
    if "aborted" not in report.flags:
        orch._abort(report, ff.abort_reason(res, name))


def check_intake(orch: Any, report: Any) -> bool:
    """처리 방법이 ``convert``인 실행을 전환 전에 판단한다. 거절하면 True를 반환한다. 트리는 바꾸지 않는다.
    통과한 답은 전환이 트리를 바꾼 뒤에야 최종 답이 된다(``after_convert``). 예외를 던지지 않는다."""
    orch._fw_floor_intake = None
    if orch._framework_mode != FRAMEWORK_MODE_CONVERT or not floor_value(orch):
        return False
    try:
        items, how = ff.intake_items(orch.ws, orch.cfg)
    except Exception as e:  # noqa: BLE001 - 판단하지 못하면 거절하지 않는다
        log.warning("framework floor at intake skipped: %s", type(e).__name__)
        return False
    res = ff.judge(items, floor_value(orch), "intake")
    log.debug("framework floor at intake: poms judged by %s", how)
    # 글이 거절하지 않으면 Maven에 한 번 묻고 분석과 같은 항목으로 판단한다. 묻지 못하면 글의 답을 쓴다
    if res.result != "below" and how == "root":
        asked = _intake_capture_judge(orch, floor_value(orch))
        if asked is not None:
            res = asked
    res = _widen(orch, res)
    orch._fw_floor_intake = res
    if res.result != "below":
        return False
    _record(orch, res)
    _refuse(orch, report, res)
    try:
        from sbmig.analyze.pom_parser import parse_poms
        name = orch._intake_project_name(parse_poms(orch.ws)[0])
        if name:
            report.project_name = name
    except Exception as e:  # noqa: BLE001 - 이름은 제목에만 쓴다
        log.debug("project name at intake unavailable: %s", type(e).__name__)
    return True


FLOOR_CAPTURE_FILE = "depmgmt-floor.json"       # 접수 판단용 effective pom 캡처. 접수의 as-is 캡처와 다른 파일이다


def _intake_capture_judge(orch: Any, floor: str) -> ff.FloorResult | None:
    """올린 트리의 effective pom을 한 번 캡처해 분석과 같은 항목으로 판단한다. 캡처할 수 없으면 None을 반환한다.
    dry run이거나 실제 Maven도 주입한 캡처도 없으면 묻지 않는다. 예외를 던지지 않는다.

    Never `logs/effective-depmgmt.json`: after a conversion the ordinary intake capture describes the generated
    tree alone (the restructure reads it). No dependency tree here (no `transitive` item)."""
    if orch._dry_run or (getattr(orch, "_effective_capture", None) is None and not orch._real_maven):
        return None
    try:
        capture = orch._capture_effective_named(FLOOR_CAPTURE_FILE, "effective_depmgmt_floor", fresh=True)
        if not capture:
            return None
        items = ff.capture_items(orch.ws, orch.cfg, capture)
    except Exception as e:  # noqa: BLE001 - Maven에 묻지 못하면 글의 답을 쓴다
        log.warning("framework floor at intake: the capture was not used: %s", type(e).__name__)
        return None
    res = ff.judge(items, floor, "intake")
    res.capture = True
    return res


def _widen(orch: Any, res: ff.FloorResult, poms: list[Any] | None = None,
           capture: dict | None = None) -> ff.FloorResult:
    """설정한 아티팩트만으로 답이 없으면 넓은 근거를 더해 다시 판단한다. 답이 있으면 그대로 반환한다.
    - 같은 이름을 다른 groupId로 선언한 것을 먼저 더한다
    - 그래도 항목이 하나도 없고 업그레이드할 실행이면 업그레이드가 올릴 선언으로 판단한다
    예외를 던지지 않는다. 넓은 근거를 읽지 못하면 받은 답을 그대로 쓴다.

    `poms` None = intake: the poms are read here, and the floor's own capture when the answer came from it."""
    if not ff.undecided(res):
        return res
    try:
        if poms is None:
            from sbmig.analyze.pom_parser import parse_poms
            from sbmig.build.effective import load_effective
            poms = parse_poms(orch.ws)[0]
            capture = load_effective(orch.ws, FLOOR_CAPTURE_FILE) if res.capture else None
        more = ff.other_group_items(orch.ws, orch.cfg, poms, capture)
        pending = getattr(orch, "_upgrade_pending", None)
        if not more and not res.items and pending is not None:
            more = ff.upgrade_family_items(orch.ws, orch.cfg, poms, capture, pending.rules, pending.core_match)
    except Exception as e:  # noqa: BLE001 - 판단하지 못하면 거절하지 않는다
        log.warning("framework floor: the wider evidence was not read: %s", type(e).__name__)
        return res
    if not more:
        return res
    wide = ff.judge([*res.items, *more], res.floor, res.checked)
    wide.capture = res.capture
    return wide


def after_convert(orch: Any, report: Any, ok: bool = True) -> None:
    """전환이 트리를 바꿨거나 전환 단계에서 실행이 끝났으면 접수의 답을 최종 답으로 기록한다.
    트리를 바꾸지 않고 계속하는 실행은 분석이 다시 판단한다."""
    res: ff.FloorResult | None = getattr(orch, "_fw_floor_intake", None)
    if res is None or (ok and not converted(report)):
        return
    _record(orch, res)
    if res.result == "unknown":
        _apply_unknown(orch, report, res)


def converted(report: Any) -> bool:
    """이번 실행의 사내 규정 전환이 프로젝트를 바꿨으면 True를 반환한다.
    True면 올린 프로젝트의 pom이 남아 있지 않다. 분석이 다시 판단할 수 없어서 접수 때의 답을 최종으로 쓴다."""
    from sbmig.loop.convert import FLAG_CONVERTED
    return FLAG_CONVERTED in (getattr(report, "flags", None) or [])


def check_analysis(orch: Any, report: Any, profile: Any, use: Any) -> bool:
    """분석기가 찾은 프레임워크 근거(``use``)로 판단한다. 거절하면 True를 반환한다. 예외를 던지지 않는다.
    업그레이드가 근거를 채우기 전에, 실행을 프레임워크 실행으로 표시하기 전에 호출한다.
    - 전환이 트리를 바꾼 실행은 판단하지 않는다
    - 설정한 아티팩트만으로 답이 없으면 넓은 근거를 더 본다(``_widen``)
    - 그래도 항목이 없는데 업그레이드할 실행이면 버전을 모르는 것(unknown)으로 본다
    - 분석을 두 번 해도 답과 기록은 한 번이다

    Items are the analyzer's evidence (the transitive lookup included); `direct` only from the poms of the build
    (`intake_poms`), as at intake."""
    floor = floor_value(orch)
    if not floor or converted(report):
        return False
    res: ff.FloorResult | None = getattr(orch, "_fw_floor_analysis", None)
    if res is None:
        _warn_upgrade_floor(orch, floor)
        if use is None and not orch.upgrade_planned:
            return False
        try:
            from sbmig.analyze.framework import _load_capture
            capture = _load_capture(orch.ws)
        except Exception as e:  # noqa: BLE001 - 캡처를 못 읽으면 pom에서 읽은 버전을 쓴다
            log.debug("framework floor: capture unavailable: %s", type(e).__name__)
            capture = None
        try:
            poms = list(getattr(profile, "poms", None) or [])
            build = [p.path for p in ff.intake_poms(orch.ws, poms)[0]]
            facts = ff.text_facts(orch.ws, orch.cfg) if use is not None else None
            items = ff.analysis_items(use, orch.cfg, poms, capture, build, facts) if use is not None else []
        except Exception as e:  # noqa: BLE001 - 판단하지 못하면 거절하지 않는다
            log.warning("framework floor at analysis skipped: %s", type(e).__name__)
            return False
        res = _widen(orch, ff.judge(items, floor, "analysis"), poms, capture)
        if res.result == "not-found" and orch.upgrade_planned:
            res.result = "unknown"                # 업그레이드할 실행인데 판단할 버전이 없다
        orch._fw_floor_analysis = res
        _record(orch, res)
    if res.result == "below":
        _refuse(orch, report, res)
        return True
    if res.result == "unknown":
        _apply_unknown(orch, report, res)
    return False


def _warn_upgrade_floor(orch: Any, floor: str) -> None:
    """업그레이드할 수 있는 프로젝트가 모두 거절되는 설정이면 실행마다 한 번 경고한다. 처리 방법이 upgrade인 실행만 본다.

    The upgrade raises a project to `upgrade.min_version` or later, but the floor judges the version as uploaded:
    with a floor that is not below `upgrade.min_version` every project the way could raise is refused."""
    from sbmig.core.models import FRAMEWORK_MODE_UPGRADE
    if getattr(orch, "_fw_floor_warned", False) or orch._framework_mode != FRAMEWORK_MODE_UPGRADE:
        return
    orch._fw_floor_warned = True
    ucfg = getattr(orch.cfg, "upgrade", None)
    try:
        available = bool(ucfg is not None and ucfg.available())
    except Exception:  # noqa: BLE001 - 판단하지 못하면 경고하지 않는다
        available = False
    min_version = str(getattr(ucfg, "min_version", "") or "").strip()
    if available and ff.below(floor, min_version) is not True:
        log.warning("framework.min_supported_version=%s is not below upgrade.min_version=%s: every project the "
                    "upgrade way could raise is refused before the upgrade (the floor judges the version as "
                    "uploaded); set the floor below upgrade.min_version", floor, min_version)


def reset(orch: Any) -> None:
    """실행을 시작할 때 앞 실행의 버전 판단 상태를 비운다."""
    orch._fw_floor_intake = None
    orch._fw_floor_analysis = None
    orch._fw_floor_written = False
    orch._fw_floor_warned = False
