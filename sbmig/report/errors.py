"""실행의 오류 목록(``RunReport.error_entries``)을 보고서에 쓰기 좋은 형태로 가공하는 모듈.

Output: counts, `seen` groups, the tries cell, diff +/- per file and one row per case ("Fixes by case",
with the kept tries' edit notes from `FixTry.edits`).

Called at the report step by markdown.py (report.md), writer.py (console summary) and result_line.py (the
open / resolved counts of ``SBMIG-RESULT``). Main functions: ``status_counts``, ``seen_groups``,
``tries_text``, ``diff_stats``, ``case_rows``, ``review_entries``. Nothing is rendered or translated here.
Empty lists and entries with missing fields (older KB records, plugin results) never raise."""
from __future__ import annotations

import re
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from sbmig.errors.common import note_text

STATUS_ORDER = ("unresolved", "open", "blocked", "pom-verify", "resolved", "note")
# SBMIG-RESULT의 `open=`에 세는 상태. 마무리 단계에서 open은 unresolved로 바뀐다
OPEN_STATUSES = ("open", "unresolved")
SEEN_ORDER = ("compile", "transform", "restructure", "review", "build")
# 되돌렸거나 적용되지 않아서 최종 결과에 남지 않은 시도의 결과
KEPT_RESULTS_EXCLUDED = ("regressed", "reverted", "apply_failed")
_FIX_ROUND_RE = re.compile(r"^fix r(\d+)\b")
_RESOLVED_TRY_RE = re.compile(r"^r(\d+) try (\d+)$")
_GIT_HEADER_RE = re.compile(r"^diff --git a/(.+?) b/(.+)$")


def entries_of(report: Any) -> list[Any]:
    """이번 실행에서 만난 빌드 오류와 그 오류를 고치려 한 시도의 기록(``error_entries``)을 반환한다.
    보고서가 고친 오류, 남은 오류, 파일별 수정 내용을 이 기록에서 읽는다.
    빈 목록이 빌드가 통과했다는 뜻은 아니다. 빌드 전에 멈춘 실행이나 이 기록이 없는 이전 보고서도 빈 목록이다."""
    return list(getattr(report, "error_entries", None) or [])


def status_counts(entries: Iterable[Any]) -> "OrderedDict[str, int]":
    """상태별 개수를 ``STATUS_ORDER`` 순서로 반환한다. 모르는 상태는 뒤에 알파벳순으로 붙이고 0인 것은 뺀다."""
    c = Counter(str(getattr(e, "status", "") or "open") for e in entries)
    keys = [s for s in STATUS_ORDER if c.get(s)] + sorted(k for k in c if k not in STATUS_ORDER and c[k])
    return OrderedDict((k, c[k]) for k in keys)


def open_count(entries: Iterable[Any]) -> int:
    """아직 해결되지 않은 오류(open, unresolved) 개수를 반환한다. ``SBMIG-RESULT``의 ``open=`` 값이다."""
    return sum(1 for e in entries if getattr(e, "status", "") in OPEN_STATUSES)


def resolved_count(entries: Iterable[Any]) -> int:
    """해결된 오류 개수를 반환한다. ``SBMIG-RESULT``의 ``resolved=`` 값이다."""
    return sum(1 for e in entries if getattr(e, "status", "") == "resolved")


def counts_text(counts: "OrderedDict[str, int] | dict[str, int]") -> str:
    """``"resolved 23, unresolved 2"`` 형태의 개수 문자열을 만든다.
    상태 이름은 식별자다. 그래서 어느 언어 보고서에서도 영어 그대로 쓴다."""
    return ", ".join(f"{k} {v}" for k, v in counts.items() if v)


def seen_rank(seen: str) -> tuple[int, int, str]:
    """오류가 처음 나온 단계(``seen``)의 정렬 키를 반환한다.
    순서는 compile, transform, restructure, review, build, fix r1, r2 …, 나머지다.
    r10이 r2 앞에 오지 않도록 ``fix rN``은 라운드 번호를 숫자로 비교한다."""
    s = (seen or "").strip()
    if s in SEEN_ORDER:
        return (SEEN_ORDER.index(s), 0, "")
    m = _FIX_ROUND_RE.match(s)
    if m:
        return (len(SEEN_ORDER), int(m.group(1)), s)
    return (len(SEEN_ORDER) + 1, 0, s)


def ordered(entries: Iterable[Any]) -> list[Any]:
    """오류를 ``seen`` 단계 순서(``seen_rank``)로 정렬한다. 같은 단계 안에서는 원래 순서를 유지한다."""
    es = list(entries)
    return [e for _, e in sorted(enumerate(es), key=lambda ie: (seen_rank(str(getattr(ie[1], "seen", "") or "-")),
                                                                 ie[0]))]


def seen_groups(entries: Iterable[Any]) -> "OrderedDict[str, list[tuple[int, Any]]]":
    """오류를 ``seen`` 단계별로 묶어 ``{seen: [(번호, 오류)]}``를 반환한다.
    번호는 정렬 순서대로 1부터 매겨 보고서의 오류 목록이 위에서 아래로 이어지게 한다."""
    groups: "OrderedDict[str, list[tuple[int, Any]]]" = OrderedDict()
    for i, e in enumerate(ordered(entries), 1):
        groups.setdefault(str(getattr(e, "seen", "") or "-"), []).append((i, e))
    return groups


def try_text(t: Any) -> str:
    """시도 하나를 ``번호 출처 [v버전] [edits] 결과`` 형태의 문자열로 만든다.
    예: ``1 llm-new edits improved``, ``2 kb-script v2 build_ok``"""
    parts = [str(getattr(t, "n", "") or "?"), str(getattr(t, "source", "") or "?")]
    if getattr(t, "script_version", 0):
        parts.append(f"v{t.script_version}")
    if getattr(t, "applied", "none") == "edits":
        parts.append("edits")
    parts.append(str(getattr(t, "result", "") or "pending"))
    return " ".join(parts)


def tries_text(tries: Iterable[Any]) -> str:
    """오류 하나의 시도들을 `` · ``로 이은 문자열을 반환한다. 오류 표의 tries 칸에 쓴다."""
    return " · ".join(try_text(t) for t in tries)


def where(e: Any) -> str:
    """오류 위치를 ``파일:줄``로 반환한다. 파일이 없으면 모듈을, 둘 다 없으면 빈 문자열을 반환한다.
    pom-verify나 note 항목은 둘 다 없을 수 있다."""
    f = getattr(e, "file", None)
    if f:
        line = getattr(e, "line", None)
        return f"{f}:{line}" if line else str(f)
    return str(getattr(e, "module", None) or "")


def entry_text(e: Any) -> str:
    """오류 내용을 반환한다. 메시지가 없으면 note를 반환한다.
    pom-verify 항목의 note는 재구성이 한 일이다. note 항목의 note는 경고 내용이다."""
    return str(getattr(e, "message", "") or getattr(e, "note", "") or "")


# ---------------------------------------------------------------------------- diff 통계
def diff_stats(diff: str, files: Iterable[str] = ()) -> "OrderedDict[str, list[int]]":
    """unified diff에서 파일별 [추가, 삭제] 줄 수를 센다.
    파일 헤더가 없는 diff는 ``files``에 파일이 하나뿐일 때만 그 파일 것으로 본다.
    diff가 잘려서 보이지 않는 파일은 [0, 0]으로 둔다.

    Headers: `git diff` headers or bare `---` / `+++` pairs."""
    out: "OrderedDict[str, list[int]]" = OrderedDict()
    cur: Optional[str] = None
    in_hunk = False
    for line in (diff or "").splitlines():
        m = _GIT_HEADER_RE.match(line)
        if m:
            cur, in_hunk = m.group(2), False
            out.setdefault(cur, [0, 0])
            continue
        if not in_hunk and line.startswith("--- "):
            continue
        if not in_hunk and line.startswith("+++ "):
            p = line[4:].strip().split("\t")[0]
            if p != "/dev/null":
                cur = p.removeprefix("b/")
                out.setdefault(cur, [0, 0])
            continue
        if line.startswith("@@"):
            # 변경 조각 안에서 "--- ", "+++ "로 시작하는 줄은 삭제, 추가된 내용이다. 헤더로 보지 않는다
            in_hunk = True
            if cur is None:
                only = [f for f in files if f]
                cur = only[0] if len(only) == 1 else "?"
                out.setdefault(cur, [0, 0])
            continue
        if not in_hunk or cur is None:
            continue
        if line.startswith("+"):
            out[cur][0] += 1
        elif line.startswith("-"):
            out[cur][1] += 1
    for f in files or ():
        if f and f not in out:
            out[f] = [0, 0]
    if out.get("?") == [0, 0]:
        del out["?"]
    return out


def merge_stats(stats: Iterable["OrderedDict[str, list[int]]"]) -> "OrderedDict[str, list[int]]":
    """여러 ``diff_stats`` 결과를 파일별로 더한다. 케이스의 여러 시도를 한 줄로 합칠 때 쓴다."""
    out: "OrderedDict[str, list[int]]" = OrderedDict()
    for s in stats:
        for f, (a, r) in s.items():
            cur = out.setdefault(f, [0, 0])
            cur[0] += a
            cur[1] += r
    return out


def stats_text(stats: "OrderedDict[str, list[int]]", limit: int = 6, code: bool = True, minus: str = "−") -> str:
    """파일별 +/- 줄 수를 한 문자열로 만든다. 앞 ``limit``개만 쓰고 나머지는 "(+N more)"로 줄인다.
    회사 Windows 콘솔(cp949)은 유니코드 마이너스를 출력하지 못한다. 그래서 콘솔은 ``code=False, minus="-"``로 호출한다.

    "`pom.xml` (+6 −0), `A.java` (+1 −1) (+2 more)"; a file whose capped diff shows nothing has no counts."""
    q = "`" if code else ""
    items = []
    for f, (a, r) in list(stats.items())[:limit]:
        items.append(f"{q}{f}{q}" + (f" (+{a} {minus}{r})" if a or r else ""))
    if len(stats) > limit:
        items.append(f"(+{len(stats) - limit} more)")
    return ", ".join(items)


def kept(t: Any) -> bool:
    """시도의 변경이 실제로 적용되어 지금 프로젝트에 남아 있으면 True를 반환한다.
    되돌렸거나 적용하지 못한 시도는 False다."""
    return getattr(t, "applied", "none") != "none" and getattr(t, "result", "") not in KEPT_RESULTS_EXCLUDED


# ---------------------------------------------------------------------------- 케이스별 수정
@dataclass
class CaseRow:
    """"Fixes by case" 표의 한 줄, 즉 케이스 하나의 정보를 담는 데이터 클래스.
    오류 수, 해결 수, 시도, 원인과 해결 방법, 남은 변경, 저장된 스크립트 경로, 메이저 업그레이드 수를 담는다."""
    case_id: str
    name: str = ""                                 # 첫 오류의 메시지
    entries: int = 0
    resolved: int = 0
    open: int = 0
    tries: list[Any] = field(default_factory=list)   # 케이스의 시도. 중복을 빼고 처음 나온 순서다
    analysis: str = ""                             # 결과를 정한 시도의 원인
    solution: str = ""                             # 해결 방법
    no_script_reason: str = ""
    changes: "OrderedDict[str, list[int]]" = field(default_factory=OrderedDict)
    edits: list[Any] = field(default_factory=list)   # 최종 결과에 남은 시도의 수정 기록
    script: str = ""                               # cases/<id>/fix_vN.py. 해결한 스크립트, 없으면 최신 버전
    script_version: int = 0
    seen: str = ""
    major_upgrades: int = 0                        # 결과를 정한 시도의 메이저 업그레이드와 교체 수


def _try_key(t: Any) -> tuple:
    return (getattr(t, "round", 0), getattr(t, "n", 0), getattr(t, "source", ""), getattr(t, "script_version", 0),
            getattr(t, "commit", ""))


def _deciding_try(tries: list[Any], resolved_marks: list[str]) -> Optional[Any]:
    """케이스의 결과를 정한 시도를 반환한다. 보고서의 원인과 해결 방법 칸이 이 시도에서 나온다.
    고르는 순서는 오류의 ``resolved`` 표시(``r3 try 1``)가 가리키는 시도 -> 원인과 해결 글이 있는 마지막 시도
    -> 마지막 시도다."""
    for mark in resolved_marks:
        m = _RESOLVED_TRY_RE.match(mark or "")
        if m:
            rnd, n = int(m.group(1)), int(m.group(2))
            hit = next((t for t in tries if getattr(t, "round", 0) == rnd and getattr(t, "n", 0) == n), None)
            if hit is not None:
                return hit
    with_text = [t for t in tries if getattr(t, "analysis", "") or getattr(t, "solution", "")]
    return with_text[-1] if with_text else (tries[-1] if tries else None)


def case_rows(entries: Iterable[Any]) -> list[CaseRow]:
    """시도가 있었거나 해결된 케이스마다 한 줄을 오류 목록 순서로 만든다.
    시도 하나가 케이스의 모든 오류에 똑같이 기록된다. 그래서 중복은 뺀다.
    변경 통계와 수정 기록은 최종 결과에 남은 시도만 센다."""
    rows: "OrderedDict[str, CaseRow]" = OrderedDict()
    marks: dict[str, list[str]] = {}
    scripts: dict[str, list[str]] = {}
    for e in ordered(entries):
        tries = list(getattr(e, "tries", None) or [])
        status = getattr(e, "status", "")
        cid = str(getattr(e, "case_id", "") or "")
        # 케이스가 없는 레코드(pom-verify, note)와 시도하지 않은 열린 오류는 "Fixes by case"에 넣지 않는다
        if not cid or (not tries and status != "resolved"):
            continue
        row = rows.get(cid)
        if row is None:
            row = rows[cid] = CaseRow(case_id=cid, name=entry_text(e), seen=str(getattr(e, "seen", "") or ""))
        row.entries += 1
        row.resolved += status == "resolved"
        row.open += status in OPEN_STATUSES
        have = {_try_key(t) for t in row.tries}
        row.tries += [t for t in tries if _try_key(t) not in have]
        if getattr(e, "resolved", ""):
            marks.setdefault(cid, []).append(e.resolved)
        if getattr(e, "script", ""):
            scripts.setdefault(cid, []).append(e.script)
    for cid, row in rows.items():
        row.tries.sort(key=lambda t: (getattr(t, "round", 0), getattr(t, "n", 0)))
        d = _deciding_try(row.tries, marks.get(cid, []))
        if d is not None:
            row.analysis = getattr(d, "analysis", "") or ""
            row.solution = getattr(d, "solution", "") or ""
            row.no_script_reason = getattr(d, "no_script_reason", "") or ""
            row.major_upgrades = len(getattr(d, "major_upgrades", None) or []) if kept(d) else 0
        if not row.no_script_reason:
            row.no_script_reason = next((t.no_script_reason for t in reversed(row.tries)
                                         if getattr(t, "no_script_reason", "")), "")
        row.changes = merge_stats(diff_stats(getattr(t, "diff", "") or "", getattr(t, "files", None) or [])
                                  for t in row.tries if kept(t))
        row.edits = kept_notes(row.tries)
        # 해결한 저장 스크립트를 먼저 쓰고, 없으면 시도에 쓰인 가장 높은 버전의 스크립트를 쓴다
        if scripts.get(cid):
            row.script = scripts[cid][-1]
            m = re.search(r"fix_v(\d+)\.py$", row.script)
            row.script_version = int(m.group(1)) if m else 0
        else:
            versions = [getattr(t, "script_version", 0) for t in row.tries if getattr(t, "script_version", 0)]
            if versions:
                row.script_version = max(versions)
                row.script = f"cases/{cid}/fix_v{row.script_version}.py"
    return list(rows.values())


def kept_notes(tries: Iterable[Any]) -> list[Any]:
    """최종 결과에 남은 시도들의 수정 기록(``FixTry.edits``)을 처음 나온 순서로 반환한다.
    같은 (경로, 줄, 내용)은 한 번만 넣는다."""
    out: list[Any] = []
    seen: set[tuple[str, str, str]] = set()
    for t in tries:
        if not kept(t):
            continue
        for n in getattr(t, "edits", None) or []:
            k = (str(getattr(n, "path", "") or ""), str(getattr(n, "lines", "") or ""),
                 " ".join(str(getattr(n, "change", "") or "").split()))
            if k not in seen:
                seen.add(k)
                out.append(n)
    return out


def notes_text(notes: Iterable[Any], limit: int = 8, sep: str = "; ") -> str:
    """수정 기록마다 경로, 줄, 내용을 한 줄로 이어 붙인다.
    앞 ``limit``개만 쓰고 나머지는 "(+N more)"로 줄인다.

    Each note through `sbmig.errors.common.note_text`."""
    ns = list(notes)
    items = [note_text(n) for n in ns[:limit]]
    if len(ns) > limit:
        items.append(f"(+{len(ns) - limit} more)")
    return sep.join(items)


def review_entries(entries: Iterable[Any]) -> list[Any]:
    """구조 검토가 만들었거나 고친 오류를 반환한다. ``seen=review``이거나 ``source=review`` 시도가 있는 오류다."""
    return [e for e in entries if getattr(e, "seen", "") == "review"
            or any(getattr(t, "source", "") == "review" for t in getattr(e, "tries", None) or [])]


def review_changes(entries: Iterable[Any]) -> "OrderedDict[str, list[int]]":
    """구조 검토의 시도 가운데 최종 결과에 남은 것의 파일별 [+, -] 줄 수를 반환한다.
    보고서 "Structure review"의 변경 줄에 쓴다."""
    seen: set[tuple] = set()
    stats = []
    for e in review_entries(entries):
        for t in getattr(e, "tries", None) or []:
            if getattr(t, "source", "") != "review" or not kept(t) or _try_key(t) in seen:
                continue
            seen.add(_try_key(t))
            stats.append(diff_stats(getattr(t, "diff", "") or "", getattr(t, "files", None) or []))
    return merge_stats(stats)
