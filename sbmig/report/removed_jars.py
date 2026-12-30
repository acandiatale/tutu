"""프로젝트에서 지운 jar 파일의 기록(``RunReport.removed_jars``)을 두 보고서의 문장으로 만드는 모듈.
최종 빌드 뒤에 저장소의 라이브러리로 바꾼 jar와, 전환이 복사했지만 결과가 쓰지 않는 jar를 다룬다.

The record has the shape of ``logs/removed-jars.json``. The English hand-over line has its Korean pattern in
`sbmig/report/i18n.py`; a changed sentence here needs the same change there."""
from __future__ import annotations

import posixpath
from typing import Any, Optional

from .i18n import jar_cleanup_left_ko, jar_cleanup_not_done_ko

CLEANUP_PREFIX = "bundled jar clean-up"        # 인수인계 줄의 머리. 한국어 안내서는 이 줄 대신 전환 내용의 절을 쓴다
CLEANUP_FILE = "logs/removed-jars.json"        # 남긴 이유까지 담은 전체 기록(실행 폴더 기준)
CLEANUP_TITLE_KO = "저장소의 라이브러리로 바꾼 jar 파일"
UNUSED_TITLE_KO = "결과에서 쓰지 않아 지운 jar 파일"
UNUSED_WHY = "copied-not-used"                 # 전환이 복사했지만 쓰이지 않아 지운 행의 이유 코드. sbmig/restructure/jar_cleanup.py의 값과 같다
UNUSED_NAMES = 5                               # 인수인계 줄에 적는 파일 이름 수
NOT_RESTORED = "not-restored"                  # 지웠다가 되돌리지 못한 파일이 있는 실행의 상태
NOT_DONE_STATES = ("unconfirmed", "skipped", NOT_RESTORED)
LEFT_LINE = (f"{CLEANUP_PREFIX}: the result without the jar files was not confirmed and some files could not be put back, so no build "
             "confirmed the delivered result — compare its jar files and poms with the uploaded project before it is used")
ROWS_MAX_KO = 30                               # 안내서 표의 최대 줄 수
LOST_MAX = 10                                  # 되돌리지 못한 파일을 적는 수
MOVED_CLAUSE = " of them were jar files removed after the final build "   # 모듈 밖 폴더 정리의 줄에 붙는 문장
LINE_MAX = 1000                                # 영어 보고서에 쓰는 인수인계 한 줄의 최대 길이
LIBS_MAX = 5                                   # 한 문장에 적는 라이브러리 수


def record(report: Any) -> Optional[dict[str, Any]]:
    """보고서에 쓸 jar 정리 기록을 dict로 반환한다.
    None이면 정리 단계를 실행하지 않았거나 지울 jar가 없었던 실행이다. 두 보고서는 그때 아무것도 쓰지 않는다."""
    raw = getattr(report, "removed_jars", None)
    if raw is not None and not isinstance(raw, dict) and hasattr(raw, "model_dump"):
        raw = raw.model_dump()
    if not isinstance(raw, dict) or str(raw.get("state") or "") not in ("done", *NOT_DONE_STATES):
        return None
    return raw


def not_put_back(report: Any) -> bool:
    """지운 jar 파일이나 고친 pom을 원래대로 되돌리지 못한 실행이면 True를 반환한다. 이런 실행은 성공이 아니다."""
    rec = record(report)
    return rec is not None and rec.get("state") == NOT_RESTORED


def _fit(values: list[str], most: int, room: int) -> str:
    """값을 쉼표로 잇는다. ``most``개나 ``room``자를 넘는 값은 빼고 그 수를 끝에 적는다. 첫 값은 길어도 적는다."""
    from .markdown import md_span
    spans = [md_span(x, 200) for x in values[:most]]
    while len(spans) > 1 and len(", ".join(spans)) + len(f" and {len(values)} more") > room:
        spans.pop()
    rest = len(values) - len(spans)
    return ", ".join(spans) + (f" and {rest} more" if rest else "")


def lost_files(report: Any) -> list[str]:
    """되돌리지 못한 jar 파일과 pom의 경로를 반환한다.
    그런 실행이 아니거나, 경로를 적지 않던 예전 기록이면 빈 목록이다."""
    raw = (record(report) or {}).get("not_restored") if not_put_back(report) else None
    paths = [" ".join(str(x or "").split()) for x in raw] if isinstance(raw, (list, tuple)) else []
    return list(dict.fromkeys(x for x in paths if x))


def not_put_back_item_ko(report: Any) -> Optional[str]:
    """되돌리지 못한 파일이 있는 실행에서 안내서의 첫 확인 항목을 만든다. 그런 실행이 아니면 None이다."""
    if not not_put_back(report):
        return None
    from .markdown import md_span
    lost = lost_files(report)
    text = f"**빌드로 확인되지 않은 결과** — {jar_cleanup_left_ko()}"
    if not lost:
        return text
    subs = [md_span(x, 200) for x in lost[:LOST_MAX]]
    if len(lost) > LOST_MAX:
        subs.append(f"외 {len(lost) - LOST_MAX}개")
    return f"{text} 되돌리지 못한 파일은 다음과 같습니다." + "".join(f"\n- {x}" for x in subs)


def _rows(rec: Optional[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    return [x for x in (rec or {}).get(key) or [] if isinstance(x, dict)]


def removed_rows(report: Any) -> list[dict[str, Any]]:
    """실제로 지운 jar의 행을 반환한다. 되돌렸거나 건너뛴 실행은 지운 파일이 없으므로 빈 목록이다."""
    rec = record(report)
    return _rows(rec, "removed") if rec is not None and rec.get("state") == "done" else []


def _text(row: dict[str, Any], key: str) -> str:
    return " ".join(str(row.get(key) or "").split())


def is_unused(row: dict[str, Any]) -> bool:
    """전환이 복사했지만 결과의 pom이 쓰지 않아 지운 파일의 행이면 True를 반환한다. 대신 쓰는 라이브러리가 없는 행이다."""
    return _text(row, "why") == UNUSED_WHY


def replaced_rows(report: Any) -> list[dict[str, Any]]:
    """지운 jar 가운데 빌드가 저장소에서 같은 라이브러리를 받는 것의 행을 반환한다."""
    return [x for x in removed_rows(report) if not is_unused(x)]


def unused_rows(report: Any) -> list[dict[str, Any]]:
    """지운 jar 가운데 전환이 복사했지만 결과가 쓰지 않는 것의 행을 반환한다."""
    return [x for x in removed_rows(report) if is_unused(x)]


def unused_line(report: Any) -> Optional[str]:
    """전환이 복사한 jar 가운데 결과가 쓰지 않아 지운 것을 알리는 인수인계 한 줄을 영어로 만든다. 그런 파일이 없으면 None이다."""
    from .markdown import md_span
    rows = unused_rows(report)
    if not rows:
        return None
    paths = [_text(x, "path") for x in rows]
    folder = md_span(posixpath.dirname(paths[0]), 200)
    head = (f"{CLEANUP_PREFIX}: {len(rows)} jar file(s) the conversion had copied into {folder} removed, no pom of the result "
            "uses them; the upload still has them, declare one from there when the program needs it at run time: ")
    return head + _fit([posixpath.basename(x) for x in paths], UNUSED_NAMES, LINE_MAX - len(head))


def coordinates(row: dict[str, Any]) -> str:
    """지운 jar 대신 빌드가 저장소에서 받는 라이브러리를 ``g:a:버전``으로 쓴다. 버전을 모르면 ``g:a``만 쓴다."""
    return ":".join(x for x in (_text(row, "ga"), _text(row, "version")) if x)


def other_version(row: dict[str, Any]) -> bool:
    """지운 파일의 버전과 빌드가 받는 버전이 다르면 True를 반환한다. 한쪽을 모르면 False다."""
    old, new = _text(row, "file_version"), _text(row, "version")
    return bool(old and new and old != new)


def row_for(rows: list[dict[str, Any]], path: str) -> Optional[dict[str, Any]]:
    """분석이 적은 jar 경로에 해당하는 지운 jar의 행을 찾는다. 올린 위치를 먼저 보고, 없으면 지우기 전 위치를 본다.
    None이면 그 jar는 지우지 않은 것이다."""
    p = str(path or "").replace("\\", "/")
    return next((x for key in ("upload_path", "path") for x in rows if p and _text(x, key) == p), None)


def _scoped(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [x for x in rows if _text(x, "scope_edit")]


def scope_poms(report: Any) -> set[str]:
    """jar를 지우면서 ``provided`` 설정을 해제한 pom의 경로를 반환한다. 코드 수정 내역의 diff에 그 사실을 적는 데 쓴다."""
    return {_text(x, "scope_edit") for x in _scoped(removed_rows(report))}


def handover_line(report: Any) -> Optional[str]:
    """인수인계에 넣을 jar 정리 결과 한 줄을 영어로 만든다. 쓸 기록이 없으면 None이고 줄을 넣지 않는다."""
    from .markdown import BUNDLED_TITLE      # markdown이 이 모듈을 import하므로 함수 안에서 가져온다
    rec = record(report)
    if rec is None:
        return None
    if not_put_back(report):
        lost = lost_files(report)
        head = f"{LEFT_LINE}; not back: "
        return head + _fit(lost, LOST_MAX, LINE_MAX - len(head)) if lost else LEFT_LINE
    state, why = rec.get("state"), _text(rec, "why").rstrip(".")
    if state in NOT_DONE_STATES:
        head = (f"{CLEANUP_PREFIX} was put back, no jar file was removed" if state == "unconfirmed" else
                f"{CLEANUP_PREFIX} did not run, no jar file was removed")
        return head + (f": {why}" if why else "")
    rows, kept = replaced_rows(report), len(_rows(rec, "kept"))
    if not rows and unused_rows(report):       # ``unused_line``이 말한다
        return None
    if not rows:
        return f"{CLEANUP_PREFIX}: no jar file was removed, {kept} kept — the reasons are in `{CLEANUP_FILE}`"
    line = (f"{CLEANUP_PREFIX}: {len(rows)} jar file(s) removed, the build takes the same libraries from the repository "
            "and a rebuild confirmed the result")
    differ = sum(1 for x in rows if other_version(x))
    if differ:
        line += f"; {differ} of them had another version than the build takes now: verify what uses them"
    libs = list(dict.fromkeys(_text(x, "ga") for x in _scoped(rows)))
    tail = (f"; {kept} jar file(s) kept (reasons in `{CLEANUP_FILE}`)" if kept else "") + f" — see \"{BUNDLED_TITLE}\""
    if libs:
        line += "; no longer `provided`, so that the result packages the library: "
        line += _fit(libs, LIBS_MAX, LINE_MAX - len(line) - len(tail))
    return line + tail


def removed_jars_ko(report: Any) -> list[str]:
    """안내서의 ``## 전환 내용`` 끝에 붙일 jar 정리 결과를 만든다. 지운 파일의 표와 이유, ``provided`` 설정을 해제한 라이브러리,
    전환이 복사했지만 결과가 쓰지 않아 지운 파일이다.
    되돌렸거나 건너뛴 실행에는 지운 파일이 없다는 것과 이유만 쓴다. 쓸 기록이 없으면 빈 목록이다."""
    rec = record(report)
    if rec is None or not_put_back(report):      # 되돌리지 못한 실행은 첫 확인 항목이 말한다
        return []
    if rec.get("state") in NOT_DONE_STATES:
        return [jar_cleanup_not_done_ko(str(rec["state"]), _text(rec, "why"), known_only=True), ""]
    return _replaced_ko(replaced_rows(report)) + _unused_ko(unused_rows(report))


def _unused_ko(rows: list[dict[str, Any]]) -> list[str]:
    """전환이 복사했지만 결과가 쓰지 않아 지운 jar의 절을 만든다. 그런 파일이 없으면 빈 목록이다."""
    from .markdown import md_span
    if not rows:
        return []
    folder = md_span(posixpath.dirname(_text(rows[0], "path")), 200)
    L = [f"### {UNUSED_TITLE_KO}", "",
         f"전환하면서 {folder} 폴더에 복사했던 jar 파일 {len(rows)}개를 지웠습니다. 결과 프로젝트의 어느 pom도 이 파일을 쓰지 않기 "
         "때문입니다. 지운 뒤 다시 빌드해 성공을 확인했습니다. 올려 주신 프로젝트에는 그대로 있으니, 실행할 때 필요한 jar가 있으면 "
         "거기서 가져와 pom에 추가해 주세요.", ""]
    L += [f"- {md_span(_text(x, 'upload_path') or _text(x, 'path'), 200)}" for x in rows[:ROWS_MAX_KO]]
    if len(rows) > ROWS_MAX_KO:
        L.append(f"- 외 {len(rows) - ROWS_MAX_KO}개")
    return [*L, ""]


def _replaced_ko(rows: list[dict[str, Any]]) -> list[str]:
    """저장소의 라이브러리로 바꾸고 지운 jar의 절을 만든다. 그런 파일이 없으면 빈 목록이다."""
    from .markdown import md_cell_span, md_span
    if not rows:
        return []
    L = [f"### {CLEANUP_TITLE_KO}", "",
         f"프로젝트 안에 있던 jar 파일 {len(rows)}개를 지웠습니다. 같은 라이브러리를 이제 Maven이 저장소에서 받아 오므로 "
         "파일이 더는 필요하지 않고, 남겨 두면 예전 파일이 결과물에 함께 들어갈 수 있기 때문입니다. 지운 뒤 다시 빌드해 "
         "성공을 확인했습니다.", "",
         "| 지운 파일 | 라이브러리 | 지운 파일의 버전 | 이제 쓰는 버전 |", "|---|---|---|---|"]
    for x in rows[:ROWS_MAX_KO]:
        old, new = _text(x, "file_version"), _text(x, "version")
        L.append(f"| {md_cell_span(_text(x, 'upload_path') or _text(x, 'path'), 200)} | {md_cell_span(_text(x, 'ga'), 160)} | "
                 f"{md_cell_span(old, 60) if old else '-'} | {md_cell_span(new, 60) if new else '-'} |")
    L.append("")
    if len(rows) > ROWS_MAX_KO:
        L += [f"그 밖에 지운 jar 파일이 {len(rows) - ROWS_MAX_KO}개 더 있습니다.", ""]
    scoped = _scoped(rows)
    if scoped:
        libs = list(dict.fromkeys(f"{md_span(_text(x, 'ga'), 160)}({md_span(_text(x, 'scope_edit'), 200)})" for x in scoped))
        more = f" 외 {len(libs) - LIBS_MAX}개" if len(libs) > LIBS_MAX else ""
        L += ["다음 라이브러리는 `provided`로 지정되어 있어서, 이제 애플리케이션과 함께 패키징되도록 pom에서 그 설정을 "
              f"해제했습니다: {', '.join(libs[:LIBS_MAX])}{more}", ""]
    if any(other_version(x) for x in rows):
        L += ["지운 파일과 이제 쓰는 버전이 다른 라이브러리는, 그 라이브러리를 쓰는 기능이 전과 같이 동작하는지 확인해 "
              "주세요.", ""]
    return L


SCOPE_DIFF_NOTE = "jar 파일을 지우면서 `provided` 설정을 해제한 줄도 이 diff에 있습니다(위 「전환 내용」)."
