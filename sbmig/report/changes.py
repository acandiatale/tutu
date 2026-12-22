"""자동 변환 뒤에 sbmig가 고친 파일을 모아 보고서의 "코드 수정 내역"을 만드는 모듈.
변환 직후 커밋과 지금 파일을 git으로 비교해서 파일마다 ``CodeChange`` 하나를 만든다.

Base = the commit right after the automatic conversion (OpenRewrite, restructure). Notes = the kept tries'
LLM-written `EditNote`s, reasons = the last kept try's `analysis` per (file, case).

A file several tries changed is one entry; a reverted change does not appear. Build output, binaries and
files under .git are left out. Text is redacted the way errors.md is. A git failure raises nothing and leaves
the list empty."""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Optional

from sbmig.core.models import CodeChange
from sbmig.report.errors import diff_stats, entries_of, kept

log = logging.getLogger(__name__)

DIFF_FILES = 30            # 정렬 순서로 앞 N개 파일만 diff 본문을 남긴다
DIFF_LINES = 80            # 파일 하나에 남기는 diff 줄 수. 넘치면 자른다
MAX_FILES = 500            # 목록에 넣는 최대 파일 수. code_changes_total은 전체를 센다
REASON_CHARS = 300         # 수정 이유는 이 길이 근처의 문장 경계에서 자른다

_STATUS = {"M": "modified", "A": "added", "D": "deleted"}
_SENTENCE_END = re.compile(r"(?<=[.!?。])\s+")


def _norm(path: Any) -> str:
    return str(path or "").replace("\\", "/").strip().removeprefix("./").strip("/")


def _order_key(path: str) -> tuple[int, str]:
    if path.endswith(".java"):
        return 0, path
    if path.rsplit("/", 1)[-1] == "pom.xml":
        return 1, path
    return 2, path


def _excluded(ws: Any, path: str) -> bool:
    parts = path.split("/")
    if ".git" in parts:
        return True
    try:
        if ws.is_build_output(path):
            return True
        is_ignored = getattr(ws, "is_ignored", None)
        return bool(is_ignored and is_ignored(path))
    except Exception:  # noqa: BLE001 - 판단할 수 없는 경로는 목록에 그대로 넣는다
        return False


def _decode(ws: Any, path: str, data: bytes) -> str:
    """git이 출력한 파일 diff를 문자열로 바꾼다. UTF-8을 먼저 시도하고, 아니면 프로젝트에 있는 그 파일의 인코딩을 쓴다.
    파일이 없거나 인코딩을 알 수 없으면 cp949로 읽는다. 읽지 못한 문자는 대체 문자로 바꾸고 예외를 던지지 않는다."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        enc = ws.encoding_of(path) if ws.exists(path) else "cp949"
    except Exception:  # noqa: BLE001
        enc = "cp949"
    try:
        return data.decode(enc or "utf-8", errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def hunks_only(diff: str) -> list[str]:
    """파일 하나의 unified diff에서 헤더(diff --git, index, ---, +++)를 빼고 첫 @@ 줄부터 반환한다."""
    # splitlines는 \f, \x1c 같은 문자에서도 줄을 나누므로 \n으로만 나눈다
    lines = [ln.removesuffix("\r") for ln in (diff or "").split("\n")]
    if lines and lines[-1] == "":
        lines.pop()
    for i, line in enumerate(lines):
        if line.startswith("@@"):
            return lines[i:]
    return []


def first_sentences(text: str, limit: int = REASON_CHARS) -> str:
    """텍스트를 앞 문장들만 남겨 ``limit``자 안쪽에서 문장 경계로 자른다.
    첫 문장이 이미 길면 그 문장을 ``limit``자에서 자른다."""
    t = " ".join((text or "").split())
    if len(t) <= limit:
        return t
    out = ""
    for s in (p for p in _SENTENCE_END.split(t) if p and p.strip()):
        cand = (out + " " + s.strip()).strip() if out else s.strip()
        if len(cand) > limit:
            break
        out = cand
    return out or (t[:limit].rstrip() + "…")


def _note_sentence(n: Any) -> str:
    where = " ".join(str(getattr(n, "where", "") or "").split())
    change = " ".join(str(getattr(n, "change", "") or "").split())
    if not change:
        return ""
    if not where or where.lower() in change.lower():
        return change
    return f"{where}: {change}"


def _kept_tries(report: Any) -> list[tuple[str, Any]]:
    """오류 목록의 시도 가운데 최종 결과에 남은 것을 (케이스, 시도)로 한 번씩 반환한다."""
    out: list[tuple[str, Any]] = []
    seen: set[Any] = set()
    for e in entries_of(report):
        cid = str(getattr(e, "case_id", "") or getattr(e, "id", "") or "")
        for t in getattr(e, "tries", None) or []:
            key = (cid, getattr(t, "round", 0), getattr(t, "n", 0), getattr(t, "commit", ""))
            if key in seen or id(t) in seen:
                continue
            seen.add(key)
            seen.add(id(t))
            if kept(t):
                out.append((cid, t))
    return out


def _try_files(t: Any) -> set[str]:
    files = {_norm(f) for f in getattr(t, "files", None) or [] if f}
    files |= {_norm(f) for f in diff_stats(str(getattr(t, "diff", "") or "")) if f and f != "?"}
    return files


def _notes_and_reasons(report: Any, clean: Any) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """바뀐 파일마다 보고서에 쓸 설명을 수정 루프의 기록에서 모은다. 최종 결과에 남은 시도만 본다.
    (경로별 수정 내용, 경로별 수정 이유)를 반환한다. 내용은 LLM이 수정마다 남긴 메모이고, 이유는 케이스별 마지막 원인 분석이다.
    수정 루프가 고치지 않은 파일은 두 dict에 없다."""
    notes: dict[str, list[str]] = {}
    reasons: dict[str, list[str]] = {}
    case_reason: dict[tuple[str, str], str] = {}        # (경로, 케이스)마다 최종 결과에 남은 마지막 시도의 원인 분석
    for cid, t in _kept_tries(report):
        for n in getattr(t, "edits", None) or []:
            if getattr(n, "source", "llm") != "llm":
                continue
            s = clean(_note_sentence(n))
            p = _norm(getattr(n, "path", ""))
            if s and p and s not in notes.setdefault(p, []):
                notes[p].append(s)
        analysis = str(getattr(t, "analysis", "") or "").strip()
        if analysis:
            for p in _try_files(t):
                case_reason[(p, cid)] = analysis
    for (p, _cid), text in case_reason.items():
        r = first_sentences(clean(text))
        if r and r not in reasons.setdefault(p, []):
            reasons[p].append(r)
    return notes, reasons


def _cleaner(ws: Any, cfg: Any) -> Any:
    try:
        from sbmig.errors.common import Cleaner
        return Cleaner(cfg, (ws.root, ws.run_dir))
    except Exception as e:  # noqa: BLE001 - 마스킹할 수 없으면 원문을 남기지 않고 아무것도 저장하지 않는다
        log.warning("code changes: text cleaner unavailable: %s", e)
        return None


def collect_code_changes(ws: Any, report: Any, base_sha: Optional[str], cfg: Any = None) -> None:
    """변환 직후 커밋(``base_sha``)과 지금 파일을 비교해서 ``report.code_changes`` / ``code_changes_total`` /
    ``code_changes_base``를 채운다. base가 없으면 빈 목록으로 둔다. git이 실패하면 WARNING 한 줄을 남긴다.
    예외는 던지지 않는다.

    Statuses come from `git diff --no-renames`: a moved file is the old path `deleted` + the new path `added`.
    A pom whose base text holds the profile lists the run set aside (v2.1z-em, `sbmig.analyze.profile_modules`) is
    compared with those lists put back, i.e. with the pom as uploaded (`_as_uploaded`): no difference left = not
    listed and not counted; else the counts and the diff are those against the uploaded text."""
    report.code_changes = []
    report.code_changes_total = 0
    report.code_changes_base = ""
    if not base_sha:
        return
    try:
        rows = ws.numstat_since(base_sha)
    except Exception as e:  # noqa: BLE001 - 목록 없이 보고서를 만든다
        log.warning("code changes not collected (git diff from %s failed): %s", str(base_sha)[:10], e)
        return
    clean = _cleaner(ws, cfg)
    if clean is None:
        return
    # 줄이 하나도 바뀌지 않은 수정(실행 권한만 바뀐 파일)은 코드 수정이 아니므로 뺀다
    files = sorted(((_norm(p), st, a, r) for p, st, a, r in rows
                    if _norm(p) and a is not None and r is not None and not _excluded(ws, _norm(p))
                    and not (_STATUS.get(st, "modified") == "modified" and not int(a or 0) and not int(r or 0))),
                   key=lambda x: _order_key(x[0]))
    adjusted = _as_uploaded(ws, base_sha, files)
    files = [(p, st, a, r) for p, st, a, r in ((p, st, *adjusted[p][:2]) if p in adjusted else (p, st, a, r)
                                               for p, st, a, r in files)
             if not (p in adjusted and adjusted[p][2] is None)]
    try:
        notes, reasons = _notes_and_reasons(report, clean)
    except Exception as e:  # noqa: BLE001 - 설명이 없어도 목록은 쓸모가 있다
        log.warning("code changes: notes / reasons not read: %s", e)
        notes, reasons = {}, {}
    out: list[CodeChange] = []
    for i, (path, st, added, removed) in enumerate(files[:MAX_FILES]):
        diff, truncated = "", False
        if i < DIFF_FILES:
            try:
                lines = (adjusted[path][2] if path in adjusted
                         else hunks_only(_decode(ws, path, ws.diff_file_bytes(base_sha, path))))
                if len(lines) > DIFF_LINES:
                    lines, truncated = lines[:DIFF_LINES], True
                diff = clean("\n".join(lines)) if lines else ""
            except Exception as e:  # noqa: BLE001 - 이 파일만 diff 없이 넣는다
                log.debug("code changes: diff of %s not read: %s", path, e)
                diff, truncated = "", False
        out.append(CodeChange(path=clean(path) or path, status=_STATUS.get(st, "modified"),  # type: ignore[arg-type]
                              added=int(added or 0), removed=int(removed or 0),
                              notes=list(notes.get(path, [])), reasons=list(reasons.get(path, [])),
                              diff=diff, truncated=truncated))
    _mark_port_files(ws, report, out)
    _port_origins(ws, report, out, clean, set(_norm(p) for p, *_ in files[:DIFF_FILES]))
    report.code_changes = out
    report.code_changes_total = len(files)
    report.code_changes_base = str(base_sha)


def _as_uploaded(ws: Any, base_sha: str, files: list[tuple[str, str, Any, Any]]
                 ) -> dict[str, tuple[int, int, list[str] | None]]:
    """base가 프로필 목록을 치워 둔 표시를 가진 pom마다 목록을 되돌린 글과 지금 파일을 비교한다.
    {경로: (더한 줄 수, 뺀 줄 수, diff 줄 또는 차이가 없으면 None)}를 반환한다. 표시가 없는 파일은 들어 있지 않다."""
    import difflib

    from sbmig.analyze.pom_parser import pom_encoding
    from sbmig.analyze.profile_modules import holds_marker, put_back
    out: dict[str, tuple[int, int, list[str] | None]] = {}
    for path, _st, _a, _r in files:
        if not path.endswith("pom.xml"):
            continue
        try:
            base = ws._git_bytes("show", f"{base_sha}:{path}", check=False).stdout or b""
            enc = pom_encoding(base)
            text = base.decode(enc, errors="replace")
            if not holds_marker(text):
                continue
            uploaded = put_back(text, enc)[0]
            cur = (Path(ws.root) / path)
            final = cur.read_bytes().decode(pom_encoding(cur.read_bytes()), errors="replace") if cur.is_file() else ""
            if uploaded == final:
                out[path] = (0, 0, None)
                continue
            a_lines, b_lines = uploaded.splitlines(), final.splitlines()
            diff = list(difflib.unified_diff(a_lines, b_lines, lineterm=""))
            added = sum(1 for ln in diff if ln.startswith("+") and not ln.startswith("+++"))
            removed = sum(1 for ln in diff if ln.startswith("-") and not ln.startswith("---"))
            out[path] = (added, removed, hunks_only("\n".join(diff)))
        except Exception as e:  # noqa: BLE001 - 비교하지 못하면 git의 비교를 그대로 쓴다
            log.debug("code changes: %s not compared with the uploaded text: %s", path, e)
    return out


def port_source(value: Any) -> str:
    """LLM이 옮겨 쓴 클래스의 원본 경로가 프로젝트 안의 상대 경로인지 확인하고 그대로 반환한다.
    기록과 보고서가 이 경로로 원본 파일을 찾기 전에 호출한다.
    프로젝트 안의 상대 경로로 볼 수 없으면 빈 문자열이고, 원본을 모르는 것으로 본다.
    빈 값, 절대 경로, 역슬래시나 콜론이 있는 값, ``..``이나 빈 이름이 든 경로가 그렇다."""
    s = str(value or "").strip()
    if not s or s.startswith("/") or "\\" in s or ":" in s or any(p in ("", ".", "..") for p in s.split("/")):
        return ""
    return s


def port_sources(rows: Any) -> dict[str, str]:
    """옮겨 쓴 클래스 행에서 결과 파일 경로마다 원본 경로를 모아 반환한다. 원본을 모르는 행은 뺀다."""
    out: dict[str, str] = {}
    for x in rows or []:
        if isinstance(x, dict) and x.get("how") in ("ported", "unchanged", "renamed", "adapted"):
            src, dest = port_source(x.get("source")), _norm(x.get("file"))
            if src and dest:
                out[dest] = src
    return out


def _port_origins(ws: Any, report: Any, changes: list[CodeChange], clean: Any, with_diff: set[str]) -> None:
    """옮겨 쓴 클래스 파일을 올린 프로젝트의 원본 파일(첫 커밋)과 비교한 결과로 바꾼다.
    원본을 모르거나, 첫 커밋에 일반 파일로 없거나, git이 실패하면 그 파일은 그대로 둔다. 예외는 던지지 않는다.

    The base of the list (the conversion commit) does not hold the as-is sources; the run's first commit does. Two
    trees holding only these files (the as-is blob and the final blob at the final path) are compared, so the
    numbers and the hunks follow the same rules as every other file. Contract: docs/INTERFACES.md "v2.1z-dp"
    part 5 ("A rewritten class is shown against its original")."""
    c = getattr(report, "conversion", None)
    if c is None or str(getattr(c, "port_status", "") or "") != "applied":
        return
    sources = port_sources(getattr(c, "ported", None))
    targets = [x for x in changes if x.by == "port" and _norm(x.path) in sources]
    if not targets:
        return
    try:
        from sbmig.report.codediff import _numstat
        asis = ws.tree_entries(ws.first_commit())
        final = ws.tree_entries(ws.snapshot_tree())
        pairs = [(x, _norm(x.path), sources[_norm(x.path)]) for x in targets]
        pairs = [(x, p, s) for x, p, s in pairs if s in asis and p in final]
        if not pairs:
            return
        base = ws.make_tree((final[p][0], asis[s][1], p) for _, p, s in pairs)
        new = ws.make_tree((final[p][0], final[p][1], p) for _, p, _ in pairs)
        stats = {p: (a, r) for p, a, r in _numstat(ws._git_bytes("diff", "--no-renames", "--numstat", "-z", base,
                                                                 new).stdout or b"")}
    except Exception as e:  # noqa: BLE001 - 비교하지 못하면 지금까지의 행을 그대로 둔다
        log.warning("code changes: rewritten classes not compared with their originals: %s", e)
        return
    for x, p, s in pairs:
        a, r = stats.get(p, (None, None))
        if p not in stats or a is None or r is None:
            continue                                        # 바이너리이거나 git이 말하지 않은 파일은 그대로 둔다
        diff, truncated = "", False
        if p in with_diff:
            try:
                raw = ws._git_bytes("diff", "--no-color", "--no-renames", base, new, "--", p).stdout or b""
                lines = hunks_only(_decode(ws, p, raw))
                if len(lines) > DIFF_LINES:
                    lines, truncated = lines[:DIFF_LINES], True
                diff = clean("\n".join(lines)) if lines else ""
            except Exception as e:  # noqa: BLE001 - 이 파일은 지금까지의 행을 그대로 둔다
                log.debug("code changes: %s not compared with %s: %s", p, s, e)
                continue
        x.status = "modified"
        x.origin = clean(s) or s
        x.added, x.removed, x.diff, x.truncated = int(a), int(r), diff, truncated


def _mark_port_files(ws: Any, report: Any, changes: list[CodeChange]) -> None:
    """프레임워크를 쓰던 클래스를 옮겨 쓴 커밋이 담은 파일에 ``by = "port"``를 적는다.
    커밋이 없으면 아무것도 하지 않는다. 커밋의 파일 목록을 읽지 못하면 WARNING 한 줄을 남기고 표시하지 않는다.

    The file list is the commit's own (`git diff <sha>^ <sha>`), never guessed from names; a file the commit holds
    and a later step changed stays a port file. Contract: docs/INTERFACES.md "v2.1z-dp" part 5."""
    sha = str(getattr(getattr(report, "conversion", None), "port_commit", "") or "").strip()
    if not sha:
        return
    try:
        files = {_norm(p) for p in ws.changed_between(f"{sha}^", sha)}
    except Exception as e:  # noqa: BLE001 - 표시 없이 보고서를 만든다
        log.warning("code changes: files of the port commit %s not read: %s", sha[:10], e)
        return
    for c in changes:
        if _norm(c.path) in files:
            c.by = "port"

