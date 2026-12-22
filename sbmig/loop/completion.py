"""빌드가 통과한 뒤 지원 종료 라이브러리의 남은 흔적을 수정 루프의 방식(저장 스크립트, LLM, 커밋, 되돌리기)으로 마무리하는 모듈.
빌드 오류가 아니라 흔적 목록이 케이스다.

:class:`CompletionLoop` is a :class:`BuildFixLoop` whose case is a library's leftovers instead of build errors;
it reuses the loop's own try machinery unchanged (``plan_script_step`` for the ladder reuse → augment → new,
``_llm_try`` / ``_run_script`` / ``_apply_edits`` with their script runtime, static check, edit guard and
``fix(…)`` commits, ``_store_script`` / ``_credit_script`` for the KB). What differs is the case and the score:

* the case: one per library and run, L2 ``eol|<library>|<kinds and usage rule ids>`` (``leftover_l2``), case
  id ``eol-<library>-<sha1(L2)[:10]>`` (never a hex id: no build error has it), KB scope ``eol-completion``
  (``COMPLETION_SCOPE``) on every stored version and run record; the errors handed to the prompt are one
  ``BuildError`` per actionable leftover row (``property`` rows are report-only: never in the case, the prompt
  or the score; pom-side usage rows name the pom to edit, so no setting file is ever in a prompt);
* the score: the caller's ``rebuild()`` (every planned final build) and ``detect()`` (the detectors) after each
  applied try; kept when the build passes and the leftovers are a strict subset of the ones before the try
  (``improved``, or ``build_ok`` when none is left), else rolled back to the tree before the try
  (``regressed`` when the build failed or the rebuild raised, ``no_change`` otherwise); a scan that did not
  finish rejects the try (``scan-incomplete``). ``finished`` also needs the advisory's own verification
  (``advisory_clear``), else ``partly`` / ``advisory-still-present``;
* the edit guard (``settings_guard``): a try that changed, created or deleted an ``application*`` /
  ``bootstrap*`` file (tracked or not; contents compared with a snapshot taken before the try) is rejected
  before its commit and those files are written back;
* before every LLM ask: no LLM (``no-llm``), ``max_llm_tries`` 0 (``max-llm-tries``), the run's allowance
  ``budget.llm_allowed()`` (``llm-budget``);
* a roll-back is tried twice and then checked (HEAD = the commit before the try, nothing uncommitted); otherwise
  :class:`CompletionUnconfirmed` and the record's state ``unconfirmed``.

Overrides of the base loop (each a hook the loop already calls): ``_run_scope`` (the scope above),
``_advisory_hints`` (the completion lead + the note section, the advisory id), ``_decline_contradiction`` (a
"nothing to change" answer is always accepted). Nothing of this loop reaches the run's error list, blocked
registry or history: it gets an inactive ``RunErrors`` and its own registry and history. Contract:
docs/INTERFACES.md "v2.1z-cs".
"""
from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

from sbmig.core.models import (
    BuildError,
    DecisionKind,
    ErrorCluster,
    ErrorKind,
    FixAttempt,
    LibraryCompletion,
    LibraryLeftover,
    Phase,
    PhaseResult,
    TriageDecision,
)

from sbmig.errors.cases import COMPLETION_PREFIX as CASE_PREFIX
from sbmig.errors.cases import SCOPE_COMPLETION as COMPLETION_SCOPE

from .fixloop import DECLINED_NOTE, BuildFixLoop, _Round

log = logging.getLogger("sbmig.loop")


def _serve_only(fn: Callable[[str], bool]) -> Any:
    """LLM이 더 달라고 한 파일 가운데 ``fn``이 허락한 것만 보내게 한다. 수정기에 그 기능이 없으면 아무 일도 하지 않는다."""
    try:
        from sbmig.fix.fixer import serve_only
    except ImportError:
        import contextlib
        return contextlib.nullcontext()
    return serve_only(fn)

SETTINGS_SNAPSHOT_MAX = 2000              # 시도 전에 내용을 받아 두는 설정 파일 수의 상한
# 마무리 시도가 바꾸고 LLM에 보낼 수 있는 파일. 고칠 흔적(의존성, import, 사용처)은 pom과 소스만으로 없어진다
EDITABLE_SUFFIXES = (".java", ".kt", ".groovy")


def editable(path: str) -> bool:
    """마무리 시도가 바꿔도 되는 경로인지 반환한다. ``pom.xml``과 소스 파일(.java, .kt, .groovy)만이다."""
    name = str(path or "").replace("\\", "/").rsplit("/", 1)[-1]
    return name == "pom.xml" or name.endswith(EDITABLE_SUFFIXES)
NOTE_FILE = "knowledge/notes/spring-cloud.md"
NOTHING_TO_CHANGE = "nothing-to-change"
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")

LEAD = ("COMPLETION TASK (not a build error): the build of this project PASSES. Each line under 'Errors of this "
        "case' is a leftover of the end-of-life library `{lib}` that the automatic conversion did not finish: "
        "{kinds}. Finish the replacement so that every leftover is gone by the definition of 'finished' below, "
        "keep the build passing, keep public signatures, never re-add the old library. After your change sbmig "
        "rebuilds and searches again; a change that breaks the build or leaves as many leftovers is rolled back. "
        "The leftovers are found by text rules and can be wrong: if a flagged place needs no change, answer "
        "<analysis> and <blocked>nothing to change: one sentence why</blocked> instead of an edit.")


def completion_case_id(library: str, l2: str) -> str:
    """완료 케이스의 KB 케이스 id ``eol-<라이브러리>-<sha1(L2) 앞 10자>``를 반환한다.
    빌드 오류 케이스의 id와 형태가 달라서 두 종류의 저장 스크립트가 섞이지 않는다."""
    from sbmig.errors.cases import completion_case_id as from_l2
    return from_l2(l2) or f"{CASE_PREFIX}{library}-{hashlib.sha1(l2.encode('utf-8')).hexdigest()[:10]}"


def is_completion_case(case_id: str | None) -> bool:
    """완료 케이스의 id인지 확인한다. 빌드 오류 케이스 id는 16진수라 이 접두어로 시작하지 않는다."""
    return bool(case_id) and str(case_id).startswith(CASE_PREFIX)


def note_section(root: Path, library: str) -> str:
    """지식 노트에서 ``## completion: <라이브러리>`` 절의 본문을 반환한다.
    이 라이브러리를 어디까지 바꾸면 끝난 것인지 설명하는 글이다. LLM에 보내는 요청에 넣는다.
    그 라이브러리의 절이 없거나 노트를 읽지 못하면 빈 문자열이고, 설명 없이 요청한다."""
    try:
        text = (root / NOTE_FILE).read_text(encoding="utf-8")
    except OSError:
        return ""
    lines = text.replace("\r\n", "\n").split("\n")
    want = re.compile(rf"(?i)^completion:\s*{re.escape(library)}\s*$")
    heads = [(i, len(m.group(1)), m.group(2)) for i, ln in enumerate(lines) if (m := _HEADING_RE.match(ln))]
    pick = next((h for h in heads if want.match(h[2])), None)
    if pick is None:
        return ""
    i, level, _ = pick
    end = next((j for j, lv, _ in heads if j > i and lv <= level), len(lines))
    return "\n".join(lines[i + 1:end]).strip()


def _line_of(text: str, needle: re.Pattern[str] | str) -> int | None:
    """흔적이 파일의 몇 번째 줄에 있는지 찾는다. 1부터 센다. 찾지 못하면 None이다."""
    m = needle.search(text) if isinstance(needle, re.Pattern) else None
    if m is None and isinstance(needle, str):
        k = text.find(needle)
        return text.count("\n", 0, k) + 1 if k >= 0 else None
    return text.count("\n", 0, m.start()) + 1 if m else None


def leftover_errors(root: Path, rows: list[LibraryLeftover], l2: str, rules: Any = None,
                    max_bytes: int = 1024 * 1024, held: Optional[dict[str, str]] = None) -> list[BuildError]:
    """흔적 행마다 프롬프트에 넣을 BuildError를 만든다. 파일의 줄 번호는 찾을 수 있을 때만 붙인다.
    pom을 봐야 하는 사용처 규칙은 그 모듈 pom을 가리키는 줄을 하나 더 넣는다."""
    out: list[BuildError] = []
    seen: set[tuple[str, str]] = set()
    for r in rows:
        text = ""
        try:
            p = root / r.file
            if not p.is_symlink() and p.is_file():
                with open(p, "rb") as fh:
                    text = fh.read(max_bytes).decode("utf-8", "replace")
        except OSError:
            text = ""
        rule = rules.get(r.library).usage_rule(r.what) if rules and r.kind == "usage" and rules.get(r.library) else None
        if r.kind in ("dependency", "management"):
            msg = (f"leftover of {r.library} ({r.kind}): `{r.what}` is still declared in "
                   f"{'<dependencyManagement>' if r.kind == 'management' else '<dependencies>'}")
            line = _line_of(text, f"<artifactId>{r.what.split(':', 1)[-1]}</artifactId>")
        elif r.kind == "import":
            msg = f"leftover of {r.library} (import): an import of `{r.what}*` is still there"
            line = _line_of(text, f"import {r.what}")
        elif r.kind == "property":
            msg = f"leftover of {r.library} (setting): the key `{r.what}` is still set"
            line = _line_of(text, r.what.rsplit(".", 1)[-1])
        else:
            msg = f"leftover of {r.library} (usage rule {r.what}): {rule.what if rule else r.what}"
            line = _line_of(text, rule.find) if rule else None
        sig = f"{l2}|{r.kind}|{r.what}"
        out.append(BuildError(kind=ErrorKind.UNKNOWN, message=msg, file=r.file, line=line, raw=msg,
                              signature=sig, signature_generic=l2))
        if rule is not None and rule.expect_in == "module-pom":
            d = r.file.rsplit("/", 1)[0] if "/" in r.file else ""
            while True:
                pom = f"{d}/pom.xml" if d else "pom.xml"
                if (root / pom).is_file():
                    break
                if not d:
                    pom = ""
                    break
                d = d.rsplit("/", 1)[0] if "/" in d else ""
            if pom and (pom, r.what) not in seen:
                seen.add((pom, r.what))
                m = f"leftover of {r.library} (usage rule {r.what}): the module pom of {r.file} lacks what the rule expects"
                out.append(BuildError(kind=ErrorKind.UNKNOWN, message=m, file=pom, raw=m, signature=f"{sig}|pom",
                                      signature_generic=l2))
    return out


def settings_snapshot(root: Path) -> dict[str, bytes]:
    """프로젝트의 application / bootstrap 설정 파일 내용을 모두 받아 둔다. git이 무시하는 파일도 포함한다.
    링크는 따라가지 않는다. 상한을 넘으면 받은 만큼만 반환한다."""
    import fnmatch
    import os

    from sbmig.analyze.leftovers import SETTINGS_GLOBS
    out: dict[str, bytes] = {}
    for dirpath, dirnames, filenames in os.walk(str(root)):
        dirnames[:] = [d for d in dirnames if d not in (".git", "target", "node_modules")]
        for name in filenames:
            if not any(fnmatch.fnmatch(name, g) for g in SETTINGS_GLOBS):
                continue
            p = Path(dirpath) / name
            try:
                if p.is_symlink():
                    continue
                out[p.relative_to(root).as_posix()] = p.read_bytes()
            except OSError:
                continue
            if len(out) >= SETTINGS_SNAPSHOT_MAX:
                return out
    return out


class CompletionLoop(BuildFixLoop):
    """지원 종료 라이브러리의 흔적을 케이스 하나로 고치는 수정 루프 클래스. 시도 방식은 수정 루프와 같다."""

    def __init__(self, *args: Any, **kw: Any):
        super().__init__(*args, **kw)
        self._lead: list[str] = []
        self._library = ""
        self.attempts: list[FixAttempt] = []          # 이 실행의 모든 완료 시도. LLM 사용량 집계에 쓴다
        self.unconfirmed: Optional["CompletionUnconfirmed"] = None   # 되돌리지 못한 시도
        self._settings_before: dict[str, bytes] = {}
        self._held: dict[str, str] = {}               # 남긴 관리 항목의 g:a: Maven이 그것을 가져오는 경로
        self._unchecked: dict[str, str] = {}          # 트리를 읽지 못해 남긴 관리 항목의 g:a: 읽지 못한 이유
        if self.edit_guard is None:
            self.edit_guard = self.settings_guard

    # ------------------------------------------------------------------ 수정 루프의 훅
    def settings_guard(self, ws: Any, pre: str, touched: list[str]) -> Optional[str]:
        """설정 파일을 바꾼 시도를 거부하는 검사 함수다. 수정 루프의 ``edit_guard``로 넘긴다.
        시도 전에 받아 둔 내용과 다르거나 새로 생긴 설정 파일이 있으면 거부 문장을 반환한다."""
        from sbmig.analyze.leftovers import SETTINGS_GLOBS
        import fnmatch
        now = settings_snapshot(Path(ws.root))
        before = self._settings_before
        changed = sorted({k for k in set(now) | set(before) if now.get(k) != before.get(k)}
                         | {t for t in touched if any(fnmatch.fnmatch(t.rsplit("/", 1)[-1], g) for g in SETTINGS_GLOBS)})
        others = sorted(t for t in touched if not editable(t) and t not in changed)
        if not changed and not others:
            return None
        # 거부한 뒤 수정 루프가 커밋하지 않은 변경을 버린다. git이 무시하는 파일은 여기서 직접 되돌린다
        for k in changed:
            try:
                p = Path(ws.root) / k
                if k in before:
                    if not p.is_symlink():
                        p.write_bytes(before[k])
                elif p.is_file() and not p.is_symlink():
                    p.unlink()
            except OSError as e:
                log.error("library completion: the settings file %s could not be put back: %s", k, e)
        if changed:
            return ("a library completion never edits setting files (application* / bootstrap*): "
                    + ", ".join(changed[:5]) + " — the setting keys are listed for the owners instead")
        return ("a library completion changes only pom.xml and source files (.java, .kt, .groovy): "
                + ", ".join(others[:5]) + " is not one of them")

    def _run_scope(self) -> str:
        """이 루프가 KB에 남기는 스크립트와 기록의 범위 이름을 반환한다. 빌드 오류를 고친 스크립트와 구분된다."""
        return COMPLETION_SCOPE

    def _advisory_hints(self, c: ErrorCluster) -> tuple[list[str], list[str]]:
        """프롬프트 앞에 넣을 안내문과 라이브러리 이름을 반환한다. 빌드 오류 대신 남은 흔적을 고치라는 안내다."""
        return list(self._lead), [self._library] if self._library else []

    def _decline_contradiction(self, c: ErrorCluster, reason: str) -> str:
        return ""                                     # 바꿀 것이 없다는 답은 결과다. 다시 묻지 않는다

    def _declined_reason(self, ans: Any, code: str, edits: list) -> str:
        # 바꿀 것이 없다는 답은 <blocked>로 밝힌 경우만 인정한다. 분석만 있는 답은 쓸 수 없는 답이다
        if not " ".join(str(getattr(ans, "blocked_reason", "") or "").split()):
            return ""
        return super()._declined_reason(ans, code, edits)

    # ------------------------------------------------------------------ 라이브러리 하나
    def complete(self, library: str, rows: list[LibraryLeftover], *, rebuild: Callable[[str], tuple[bool, Any]],
                 detect: Callable[[], Any], halt: Callable[[], str], max_llm: int,
                 on_kept: Callable[[Any], None], rules: Any = None, llm_off: str = "",
                 advisory_clear: Optional[Callable[[], bool]] = None, ask_block: str = "",
                 resolved: Optional[Callable[[list[str]], tuple[Optional[dict[str, str]], str]]] = None
                 ) -> LibraryCompletion:
        """라이브러리 하나의 흔적을 저장 스크립트, LLM 순서로 고쳐 보고 결과 기록을 반환한다.
        시도마다 다시 빌드하고 흔적을 다시 찾는다. 빌드가 통과하고 흔적이 줄어든 시도만 남기고 나머지는 되돌린다.
        되돌리지 못하면 상태는 unconfirmed다. 그 밖의 예외는 던지지 않는다.

        `rows` = the actionable leftovers (no `property` rows); `detect()` returns a `LeftoverScan` (or a list,
        taken as complete); its `property` rows are ignored. `advisory_clear()` = the advisory's own verification
        finds nothing; `finished` needs it. First, without the LLM, the stale `<dependencyManagement>` entries
        (`_stale_management`). `ask_block` (e.g. `artifact-unavailable: <g:a>`): no LLM ask at all; what is left
        after the stale step ends `not-finished` with that why."""
        from sbmig.analyze.leftovers import actionable
        rows = actionable(rows)
        rec = LibraryCompletion(library=library, before=list(rows), after=list(rows))
        # 프로젝트의 ignore 규칙이 숨기는 파일의 내용을 받아 둔다. 되돌릴 때 그 파일도 원래대로 놓는다
        shield = getattr(self.ws, "shield_ignored", None)
        if callable(shield):
            try:
                shield()
            except Exception as e:  # noqa: BLE001 - 받아 두지 못해도 설정 파일 검사는 따로 한다
                log.warning("library completion: ignored files not shielded: %s", e)
        try:
            self._complete(rec, library, rows, rebuild, detect, halt, max_llm, on_kept, rules, llm_off,
                           advisory_clear, ask_block, resolved)
        except CompletionUnconfirmed as u:
            rec.state, rec.why = "unconfirmed", u.why
            self.unconfirmed = u
        except Exception as e:  # noqa: BLE001 - 완료 단계 때문에 실행 결과가 바뀌지 않게 한다
            log.warning("library completion of %s failed: %s: %s", library, type(e).__name__, e)
            rec.why = f"error: {type(e).__name__}: {e}"[:300]
            if not rec.by:
                rec.state = "not-finished" if rec.tries else "skipped"
        return rec

    def _ask_blocked(self, step: Any, llm_off: str) -> str:
        """LLM 단계를 할 수 없는 이유를 반환한다. 할 수 있으면 빈 문자열이다. 묻기 전마다 확인한다."""
        if llm_off or self.llm_unavailable:
            return "no-llm"
        if int(getattr(step, "llm_limit", 0) or 0) <= 0:
            return "max-llm-tries"
        if not self.budget.llm_allowed():
            return "llm-budget"
        return ""

    def _complete(self, rec: LibraryCompletion, library: str, rows: list[LibraryLeftover], rebuild: Callable,
                  detect: Callable, halt: Callable[[], str], max_llm: int, on_kept: Callable, rules: Any,
                  llm_off: str, advisory_clear: Optional[Callable[[], bool]], ask_block: str = "",
                  resolved: Optional[Callable] = None) -> None:
        """``complete``의 본문이다. 라이브러리 하나의 흔적을 고쳐 보며 ``rec``에 상태, 시도, 남은 흔적을 채운다.
        먼저 LLM 없이 쓸모없어진 ``<dependencyManagement>`` 항목을 지운다. 그다음 저장 스크립트와 LLM을 차례로 쓴다.
        되돌리지 못한 시도가 있으면 ``CompletionUnconfirmed``를 던진다."""
        from sbmig.analyze.leftovers import actionable, leftover_l2
        from sbmig.triage.scripts import plan_script_step

        # LLM 없이 먼저: 어느 pom도 더 선언하지 않는 관리 항목을 지운다
        self._held, self._unchecked = {}, {}          # 라이브러리마다 새로 판단한다
        rows, stale = self._stale_management(library, list(rows), rebuild, detect, halt, on_kept, resolved)
        # 남긴 관리 항목(다른 의존성을 거쳐 아직 들어오는 것)은 묻지도, 세지도, 지우게 두지도 않는다
        held_rows = [r for r in rows if r.kind == "management" and (r.what in self._held or r.what in self._unchecked)]
        held_keys = {(r.kind, r.file, r.what) for r in held_rows}
        rows = [r for r in rows if (r.kind, r.file, r.what) not in held_keys]
        if stale == "kept":
            rec.by.append("sbmig:stale-management")
        l2 = leftover_l2(library, rows)
        cid = completion_case_id(library, l2)
        root = Path(self.ws.root)
        self._library = library
        kinds = ", ".join(sorted({r.kind for r in rows}))
        section = note_section(Path(getattr(self.cfg, "repo_root", ".") or "."), library)
        self._lead = [LEAD.format(lib=library, kinds=kinds)]
        known = [r for r in held_rows if r.what in self._held]
        unknown = [r for r in held_rows if r.what not in self._held]
        if known:
            self._lead.append("These `<dependencyManagement>` entries MUST STAY (no pom declares them, but the artifact "
                              "still arrives through another dependency, so the entry pins the version Maven "
                              "resolves; a change that removes one is rolled back):\n"
                              + "\n".join(f"- `{r.what}` in {r.file}, arrives through {self._held.get(r.what, '?')}"
                                           for r in known))
        if unknown:
            reason = next(iter(self._unchecked.values()), "") or "unknown"
            self._lead.append("These `<dependencyManagement>` entries MUST STAY (no pom declares them, but the "
                              f"dependency tree could not be read completely ({reason[:200]}), so nothing shows "
                              "whether another dependency still brings the artifact; a change that removes one is "
                              "rolled back):\n" + "\n".join(f"- `{r.what}` in {r.file}" for r in unknown))
        if section:
            self._lead.append(f"What 'finished' means for `{library}` (knowledge note, section completion: "
                              f"{library}):\n{section}")
        cfg2 = self.cfg.model_copy(deep=True)
        cfg2.script.max_llm_tries_per_case = max(0, int(max_llm))
        cfg2.script.max_augments_per_case = max(0, int(max_llm) - 1)
        cfg2.script.reuse_versions = 1
        pr = PhaseResult(phase=Phase.VERIFY)
        current = list(rows)
        kept = stale == "kept"
        why = ask_block if (ask_block and current) else ""
        if rows and not ask_block:
            # 스크립트나 LLM에 넘길 흔적이 남았을 때만 케이스가 시작된다(남긴 관리 항목은 빼고 센다)
            log.info("완료 케이스 %s (%s): 흔적 %d개 — %s", cid, library, len(rows),
                     ", ".join(f"{r.kind} {r.what} @ {r.file}" for r in rows[:6]) + (" …" if len(rows) > 6 else ""))
            self.ws.journal({"event": "library_completion_start", "library": library, "case": cid, "l2": l2,
                             "leftovers": len(rows)})
        for n in range(1, max(1, int(max_llm)) + 3):
            if not current or ask_block:
                break                                 # 남은 것이 없거나 물어도 고칠 수 없다
            errors = leftover_errors(root, current, l2, rules)
            c = ErrorCluster(id=f"{cid}", kind=ErrorKind.UNKNOWN, errors=errors, case_id=cid,
                             signatures=list(dict.fromkeys(e.signature for e in errors)))
            step = plan_script_step(c, [a for a in pr.attempts if a.outcome != "pending"],
                                    self.cases if self.cases.active else None, cfg2, scope=COMPLETION_SCOPE)
            if step.mode is None:
                if not pr.attempts and int(max_llm) <= 0:
                    why = why or "max-llm-tries"
                break
            if step.needs_llm:
                blocked = self._ask_blocked(step, llm_off)
                if blocked:
                    why = why if why.startswith(NOTHING_TO_CHANGE) else (blocked if not pr.attempts else why or blocked)
                    break
            stop = halt()
            if stop:
                why = stop
                break
            with _serve_only(self._served()):
                att = self._one_try(pr, c, step, n)
            self.attempts.append(att)
            if att.script_mode in ("new", "augment"):
                rec.tries += 1
            if att.outcome == "blocked" and any(x.startswith(DECLINED_NOTE) for x in att.notes):
                reason = next(x for x in att.notes if x.startswith(DECLINED_NOTE))[len(DECLINED_NOTE):]
                why = f"{NOTHING_TO_CHANGE}: {reason}"[:400]
                break
            if not att.applied:
                why = "apply-failed"
                self._credit_script(att)
                self._check_unrestorable(att)
                continue
            gone = self._held_gone(held_rows)
            if gone:
                # 남긴 관리 항목을 지운 시도는 빌드 결과와 상관없이 되돌린다. 스크립트에는 실패로 기록한다
                att.outcome = "reverted"
                att.notes.append("rejected: it removed a held <dependencyManagement> entry: " + ", ".join(gone))
                why = "held-entry-removed"
                self._roll_back(att, "it removed a <dependencyManagement> entry that still pins a resolved version"
                                if not any(g in self._unchecked for g in gone) else
                                "it removed a <dependencyManagement> entry the dependency tree could not clear")
                self._credit_script(att)
                self.ws.journal({"event": "library_completion_try", "library": library, "case": cid,
                                 "attempt": att.id, "mode": att.script_mode, "version": att.script_version,
                                 "source": att.source, "outcome": att.outcome, "reason": "held-entry-removed",
                                 "held_removed": gone})
                continue
            stop = halt()
            if stop:                                  # 빌드로 확인하지 못한 시도는 남기지 않는다
                self._roll_back(att, "a stop request or the time budget before the rebuild")
                att.outcome = "reverted"
                why = stop
                break
            try:
                ok, results = rebuild(f"eol{n}")
            except Exception as e:  # noqa: BLE001 - 빌드를 확인하지 못한 시도는 실패한 빌드와 같다
                log.warning("library completion: the rebuild raised %s: %s — the try is rolled back",
                            type(e).__name__, e)
                ok, results = False, []
            scan = detect() if ok else None
            complete = bool(getattr(scan, "complete", True)) if scan is not None else True
            after = actionable(getattr(scan, "rows", scan) or []) if scan is not None else list(current)
            after = [r for r in after if (r.kind, r.file, r.what) not in held_keys]
            before_set = {(r.kind, r.file, r.what) for r in current}
            after_set = {(r.kind, r.file, r.what) for r in after}
            att.errors_before, att.errors_after = len(current), len(after)
            if ok and complete and after_set < before_set:
                att.outcome = "build_ok" if not after else "improved"
                current, kept = list(after), True
                rec.by.append(f"script:{cid}:v{att.script_version}" if self._script_ran.get(id(att))
                              and att.script_version and not att.edits_applied else "llm")
                on_kept(results)
                log.info("완료 시도 유지: %s, 남은 흔적 %d개", att.id, len(after))
                why = ""
            else:
                att.outcome = "regressed" if not ok else "no_change"
                why = "build-failed" if not ok else ("scan-incomplete" if not complete else "no-improvement")
                self._roll_back(att, "the build failed" if not ok else "the leftovers were not fewer"
                                if complete else "the leftover search did not finish")
            self._credit_script(att)
            self.ws.journal({"event": "library_completion_try", "library": library, "case": cid, "attempt": att.id,
                             "mode": att.script_mode, "version": att.script_version, "source": att.source,
                             "outcome": att.outcome, "build_ok": ok, "before": len(before_set),
                             "after": len(after_set)})
            if not current or why == "scan-incomplete":
                break
        rec.after = list(current) + list(held_rows)
        clear = not held_rows
        if not current and clear and advisory_clear is not None:
            try:
                clear = bool(advisory_clear())
            except Exception as e:  # noqa: BLE001 - 확인하지 못하면 끝났다고 하지 않는다
                log.warning("library completion: the advisory verification failed: %s", e)
                clear = False
        if not current and clear:
            rec.state, rec.why = "finished", ""
        elif kept or (not current and not held_rows):
            rec.state = "partly"
            rec.why = "advisory-still-present" if not current and not held_rows else (
                why if why in ("stopped", "time-budget", "scan-incomplete", "held-entry-removed")
                or why.startswith(NOTHING_TO_CHANGE) else "")
        elif not current:                             # 남은 것이 남긴 관리 항목뿐이다. 묻지 않았다
            rec.state, rec.why = "not-finished", ""
        elif not pr.attempts and not ask_block and stale not in ("build-failed", "no-improvement"):
            rec.state, rec.why = "skipped", why or "no-llm"
        else:
            rec.state, rec.why = "not-finished", why or "no-improvement"
        if stale in ("build-failed", "no-improvement") and rec.state != "finished":
            # LLM 없이 지운 관리 항목이 빌드를 깨서 되돌렸다는 사실을 기록에 남긴다
            note = f"stale-management: {stale}"
            rec.why = f"{rec.why}; {note}" if rec.why and rec.why != note else note
        for r in held_rows:
            # 남긴 관리 항목마다 무엇을 거쳐 들어오는지 짧게 남긴다(전체 경로는 저널에 있다)
            if r.what in self._held:
                first = (self._held.get(r.what, "") or "?").split(" -> ", 1)[0].replace(" (declared directly)", "")
                note = f"held-management: {r.what} via {first}"
            else:                                     # 트리를 읽지 못해 무엇이 가져오는지 모른다
                note = f"unchecked-management: {r.what}"
            if note not in rec.why.split("; "):
                rec.why = f"{rec.why}; {note}" if rec.why else note

    def _held_gone(self, held_rows: list[LibraryLeftover]) -> list[str]:
        """남긴 관리 항목 가운데 지금 그 pom에 없는 것의 g:a 목록을 반환한다. pom을 읽지 못하면 없는 것으로 본다."""
        from sbmig.analyze.leftovers import pom_info
        out: list[str] = []
        texts: dict[str, Optional[set[str]]] = {}
        for r in held_rows:
            if r.file not in texts:
                try:
                    data = (Path(self.ws.root) / r.file).read_text(encoding="utf-8", errors="replace")
                    texts[r.file] = {ga for ga, where in pom_info(data)[1] if where == "management"}
                except OSError:
                    texts[r.file] = None
            have = texts[r.file]
            if have is None or r.what not in have:
                out.append(r.what)
        return sorted(set(out))

    def _stale_management(self, library: str, rows: list[LibraryLeftover], rebuild: Callable, detect: Callable,
                          halt: Callable[[], str], on_kept: Callable, resolved: Optional[Callable] = None
                          ) -> tuple[list[LibraryLeftover], str]:
        """어느 pom도 더 선언하지 않는 그 라이브러리의 ``<dependencyManagement>`` 항목을 LLM 없이 지우는 시도를 한 번 한다.
        빌드가 통과하고 흔적이 줄면 남기고, 아니면 되돌린다. (남은 흔적, 결과)를 반환한다.
        결과는 ""(할 것 없음), kept, build-failed, no-improvement 중 하나다.

        Edited with `sbmig.restructure.pom_editor.PomEditor` (the editor the version tidy uses); only entries of
        the project's own `<dependencyManagement>` (not a profile's), never one with `<scope>import</scope>`,
        never a property. "Declared" = any `<dependencies>` entry of any tracked pom (profiles and plugins
        included, `${project.groupId}` resolved) AND no target of the planned final builds resolves
        (`resolved(candidates)`, one full `dependency:tree` per target, every covered module present): an entry
        whose artifact still arrives transitively pins its version, so it is HELD (`_held`: g:a -> path): never
        asked about, outside the "fewer leftovers" comparison, named in the prompt's lead as an entry that must
        stay, protected (a try after which it is gone is rolled back, `held-entry-removed`), and kept in the
        record's `after` with `held-management: <g:a> via <first dependency>` in `why`. A tree that cannot be
        read completely (or no `resolved`) removes nothing and makes EVERY candidate held the same way
        (`_unchecked`: g:a -> the reason), with `unchecked-management: <g:a>` in `why`: an undeclared entry
        goes, by sbmig or by any try, only when a complete tree shows nothing resolves it. Commit
        `fix(sbmig:stale-management): <library>`; the planned
        final builds run again (label `eol0`) and the detectors again; a roll-back that fails raises
        :class:`CompletionUnconfirmed` like any try."""
        from sbmig.analyze.leftovers import actionable, declared_dependencies
        from sbmig.restructure.pom_editor import PomEditor

        stale = [r for r in rows if r.kind == "management"]
        if not stale:
            return rows, ""
        declared = declared_dependencies(self.ws, self.cfg)
        if declared is None:
            return rows, ""
        stale = [r for r in stale if r.what not in declared]
        if not stale or halt():
            return rows, ""
        # 선언한 pom이 없어도 다른 의존성을 거쳐 들어오면 그 항목이 버전을 정한다. Maven에 한 번 묻는다
        cands = sorted({r.what for r in stale})
        try:
            found, why = resolved(cands) if resolved is not None else (None, "no dependency tree reader")
        except Exception as e:  # noqa: BLE001 - 읽지 못하면 아무것도 지우지 않는다
            found, why = None, f"{type(e).__name__}: {e}"
        if found is None:
            log.info("라이브러리 마무리: %s의 의존성 트리를 읽지 못해 관리 항목을 지우지 않음 (%s)", library, why)
            self.ws.journal({"event": "library_completion_stale", "library": library, "removed": [], "held": {},
                             "unknown": why[:300] if why else "unknown", "unchecked": cands})
            # 무엇이 가져오는지 모르는 항목은 남긴 항목처럼 지키고 묻지 않는다
            self._unchecked.update({ga: (why or "unknown")[:300] for ga in cands})
            return rows, ""
        held = {ga: via for ga, via in found.items() if ga in cands}
        self._held.update(held)
        stale = [r for r in stale if r.what not in held]
        if held:
            log.info("라이브러리 마무리: 아직 다른 의존성을 거쳐 들어오는 관리 항목은 남김 — %s",
                     "; ".join(f"{k} via {v}" for k, v in held.items()))
        if not stale:
            self.ws.journal({"event": "library_completion_stale", "library": library, "removed": [], "held": held})
            return rows, ""
        base = self.ws.head()
        changed: list[str] = []
        gone: set[str] = set()
        try:
            for pom in sorted({r.file for r in stale}):
                ed = PomEditor(self.ws.abs(pom))
                gas = {r.what for r in stale if r.file == pom}
                hit = [el for el in ed.dependency_elements(True)
                       if f"{ed.text_of(el, 'groupId') or ''}:{ed.text_of(el, 'artifactId') or ''}" in gas
                       and (ed.text_of(el, "scope") or "") != "import"]
                for el in hit:
                    gone.add(f"{ed.text_of(el, 'groupId') or ''}:{ed.text_of(el, 'artifactId') or ''}")
                    ed.remove_node(el)
                if hit:
                    ed.remove_if_empty(ed.find("dependencyManagement/dependencies"))
                    ed.remove_if_empty(ed.find("dependencyManagement"))
                    ed.save()
                    changed.append(pom)
        except Exception as e:  # noqa: BLE001 - 고치지 못한 pom이 있으면 지운 것을 모두 되돌린다
            log.warning("library completion: stale management entries not removed: %s: %s", type(e).__name__, e)
            self._roll_back(_Base(base), "the pom editor failed")
            return rows, ""
        # 실제로 지운 항목만 남긴다(프로필 안의 관리 항목처럼 이 단계가 손대지 않는 것은 빠진다)
        self.ws.journal({"event": "library_completion_stale", "library": library, "removed": sorted(gone),
                         "held": held})
        if not changed:
            return rows, ""
        self.ws.commit(f"fix(sbmig:stale-management): {library}", paths=changed)
        log.info("라이브러리 마무리: %s의 쓰지 않는 관리 항목 %d개를 LLM 없이 지움 (%s) — 다시 빌드", library, len(stale),
                 ", ".join(changed))
        try:
            ok, results = rebuild("eol0")
        except Exception as e:  # noqa: BLE001 - 빌드를 확인하지 못한 변경은 실패한 빌드와 같다
            log.warning("library completion: the rebuild raised %s: %s", type(e).__name__, e)
            ok, results = False, []
        scan = detect() if ok else None
        complete = bool(getattr(scan, "complete", True)) if scan is not None else True
        after = actionable(getattr(scan, "rows", scan) or []) if scan is not None else list(rows)
        before_set = {(r.kind, r.file, r.what) for r in rows}
        after_set = {(r.kind, r.file, r.what) for r in after}
        outcome = "kept" if ok and complete and after_set < before_set else ("build-failed" if not ok else
                                                                            "no-improvement")
        self.ws.journal({"event": "library_completion_try", "library": library, "attempt": f"eol-{library}-stale",
                         "mode": "sbmig", "source": "sbmig:stale-management", "outcome": outcome, "build_ok": ok,
                         "before": len(before_set), "after": len(after_set), "files": changed})
        if outcome == "kept":
            on_kept(results)
            return list(after), outcome
        self._roll_back(_Base(base), "the build failed" if not ok else "the leftovers were not fewer")
        return rows, outcome

    def _one_try(self, pr: PhaseResult, c: ErrorCluster, step: Any, n: int) -> FixAttempt:
        """사다리의 한 단계(재사용, 보강, 신규)를 수정 루프의 함수로 실행한다. 결과 평가는 호출한 쪽이 한다."""
        from sbmig.core.models import BuildResult
        build = BuildResult(ok=True, goal="clean package", command=[], exit_code=0, duration_s=0.0, log_path="",
                            errors=list(c.errors))
        st = _Round(phase=Phase.VERIFY, iteration=n, build=build, target=None, stall_level=0, others={}, round=n, n=n)
        d = TriageDecision(cluster_id=c.id, kind=DecisionKind.SCRIPT, rationale=step.why or "library completion")
        att = self._new_attempt(Phase.VERIFY, n, n, c, d, build)
        att.id = f"eol-{self._library}-{n}"
        self._settings_before = settings_snapshot(Path(self.ws.root))
        att.script_mode, att.script_case_id = step.mode, step.case_id
        if step.mode == "reuse":
            att.source = "kb-script"
            att.script_version, att.script_code = step.version, step.code
            att.analysis = f"stored completion script {step.case_id} v{step.version} (reused, no LLM call)"
            self._begin_try(att, st)
            self._run_script(att, c, step.code, st)
        else:
            base = self._script_base(c, step) if step.mode == "augment" else None
            self._llm_try(att, c, st, step, base)
        self._record(pr, att)
        return att

    def _roll_back(self, att: FixAttempt, why: str) -> None:
        """시도 전의 커밋으로 프로젝트를 되돌린다. 실패하면 한 번 더 시도한다.
        그래도 그 커밋과 같지 않거나 커밋하지 않은 변경이 남으면 ``CompletionUnconfirmed``를 던진다."""
        base = att.base_commit
        for n in (1, 2):
            try:
                if self.ws.is_dirty():
                    self.ws.discard_uncommitted()
                if base:
                    self.ws.revert_to(base)
                restore = getattr(self.ws, "restore_ignored", None)
                if callable(restore):
                    restore()                      # git이 바뀐 것으로 보지 못하는 무시된 파일도 원래대로 놓는다
            except Exception as e:  # noqa: BLE001 - 한 번 더 시도하고, 그래도 안 되면 아래에서 확인한다
                att.notes.append(f"rollback {n} failed: {type(e).__name__}: {e}")
                log.error("library completion: %s could not be rolled back (try %d): %s", att.id, n, e)
                continue
            if self._at(base):
                att.notes.append(f"rolled back: {why}")
                log.info("완료 시도 되돌림: %s (%s)", att.id, why)
                self._check_unrestorable(att)
                return
        raise CompletionUnconfirmed(base or "", self._differs(base), "rollback-failed")

    def _check_unrestorable(self, att: FixAttempt) -> None:
        """되돌린 뒤에도 원래대로 놓을 수 없는 무시된 파일이 바뀌었으면 ``CompletionUnconfirmed``를 던진다.

        Only paths the try itself wrote (`shield_mark` before the apply, `shield_touched_since_mark` right after
        it, before any build): a file the build rewrites is nobody's concern. `shield_not_restored(paths)` then
        says which of them are still not as they were; absent on a workspace without it."""
        # 수정 루프가 적용 직전과 직후(빌드 전)에 잰 이 시도의 기록만 본다. 빌드가 다시 쓴 파일은 들어가지 않는다
        left = [str(x) for x in (self.ignored_unrestored(att) or [])]
        if left:
            att.notes.append("ignored files changed and could not be put back: " + ", ".join(left[:5]))
            raise CompletionUnconfirmed(att.base_commit or "", left, "ignored-file-changed")

    def _served(self) -> Callable[[str], bool]:
        """LLM에 보낼 수 있는 파일인지 판단하는 함수를 만든다. git이 추적하는 pom과 소스 파일만이다."""
        from sbmig.analyze.leftovers import tracked_files
        try:
            tracked = {t for t in tracked_files(self.ws) if editable(t)}
        except Exception:  # noqa: BLE001 - 목록을 얻지 못하면 아무 파일도 보내지 않는다
            tracked = set()

        def ok(path: str) -> bool:
            return str(path or "").replace("\\", "/").removeprefix("./") in tracked
        return ok

    def _at(self, base: str) -> bool:
        """프로젝트가 ``base`` 커밋에 있고 커밋하지 않은 변경이 없으면 True다. 확인하지 못하면 False다."""
        try:
            return (not base or self.ws.head() == base) and not self.ws.is_dirty()
        except Exception:  # noqa: BLE001 - git이 답하지 않으면 확인되지 않은 것이다
            return False

    def _differs(self, base: str) -> list[str]:
        """되돌리기에 실패했을 때 ``base`` 커밋과 다른 파일과 커밋하지 않은 파일을 찾는다. 많으면 앞의 20개만 쓴다.
        사람이 직접 확인할 파일로 예외 문구에 넣는다. 빈 목록이면 그런 파일이 없거나 git으로 알아내지 못한 것이다."""
        out: list[str] = []
        try:
            if base:
                out += list(self.ws.changed_files_since(base))
        except Exception:  # noqa: BLE001
            pass
        try:
            out += sorted(self.ws.status_paths())
        except Exception:  # noqa: BLE001
            pass
        return list(dict.fromkeys(out))[:20]


class _Base:
    """LLM 없이 sbmig가 한 시도를 되돌릴 때 쓰는 최소한의 시도 기록이다(시작 커밋과 메모)."""

    def __init__(self, base: str):
        self.base_commit, self.notes, self.id = base, [], "stale-management"


class CompletionUnconfirmed(Exception):
    """실패한 시도를 되돌리지 못해 빌드로 확인된 트리가 아니라는 뜻의 예외."""

    def __init__(self, base: str, files: list[str], why: str):
        super().__init__(f"{why}: {', '.join(files) or 'the project'} differ from {base[:12]}")
        self.base, self.files, self.why = base, list(files), why
