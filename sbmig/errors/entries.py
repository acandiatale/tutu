"""실행 하나에서 나온 오류 목록을 관리하는 모듈. ``<실행 디렉토리>/errors.jsonl``과 ``errors.md``를 쓴다.

Spec: docs/v2/PLAN-v2.1.md §3.3.

One :class:`~sbmig.core.models.ErrorEntry` per build error (or restructure pom correction, or review note), in memory
and rewritten whole on every change (runs are sequential — no append-only machinery here; the KB's
``<kb>/errors.jsonl`` gets the finished list at the end of the run, :meth:`sbmig.errors.cases.CaseStore.record_run`).

Lifecycle (the orchestrator / fix loop call these):

    add_build(build, "compile")        the first `mvn compile` after OpenRewrite → every error, status open
    add_pom_verify(pom, note)          a restructure pom correction → status pom-verify (seen restructure)
    add_note(file, text)               a review finding → status note (seen review)
    add_build(build, "build")          `mvn clean package` → only NEW errors are added; open entries no longer
                                       reported are resolved ("build"); verify_poms(build) checks the pom-verify ones
    begin_try(case, round, source)     a fix try on every open entry of the case → FixTry n (1, 2, … per case)
    finish_try(case, n, …)             what the try did: analysis / solution / edits or script / 수정 notes
                                       (``edits``: EditNote per change) / diff / result
    add_build(build, "fix r3")         the build that scores round 3: absent entries whose last try is this round's
                                       (still pending) stay open for the loop's verdict …
    resolve(case, 3, n)                … which resolves the entries gone from that build ("r3 try n")
    block(case, reason) / end_of_run() blocked; open → unresolved

Matching a reported error to an entry: same (case, file, line, message) first; then same (case, file, message) at
the nearest line (an edit above the error moved it — the entry keeps its id and takes the new line); then, for
entries seen at ``compile`` (before the restructure moved the sources), the same (case, message) in a file whose
path ends with the entry's path or shares its ``src/…`` tail (``src/main/java/A.java`` → ``demo-back/src/main/java/
A.java``) — the entry takes the new file / module. An error without a file pairs, in the first two steps, only with
an entry of its own module (an entry or error without a module matches as before): the same module-level message in
the next module is a new entry carrying that module. An entry reported again after it was resolved is reopened (note
``reappeared in …``). Synthetic stand-ins (``mvn exited with code …``, ``build timed out``) never become entries.

An open entry missing from a failed build is only resolved when that build could have shown it ("not visible"
≠ "resolved"): its module built, or the build got at least as far as the entry's stage (pom → resolution →
enforcer → compile → test-compile); a module skipped after another one failed shows nothing. A build that
timed out or failed without parsed errors (``void``) resolves nothing.

Every text is masked (``kb.redact_file`` + built-ins, :mod:`sbmig.kb.redact`) and the workspace roots / home
directory are stripped before it is stored; ``raw`` is capped by ``errors.raw_chars``, a try's ``diff`` by
``errors.diff_chars`` (the full diff is in ``changes.patch``), a try's 수정 notes (``FixTry.edits``) at
``NOTES_MAX`` with their texts capped. Writing never raises (a warning + ``problems``).


"""
from __future__ import annotations

import logging
import posixpath
import re
from pathlib import Path
from typing import Any, Iterable, Optional, Union

from sbmig.core.models import (
    BuildError,
    BuildResult,
    DependencyChange,
    EditHunk,
    EditNote,
    ErrorEntry,
    ErrorKind,
    FixTry,
    ResolvedBy,
    utcnow,
)

from .common import Cleaner, atomic_write, case_id_for, case_id_of, entry_id, first_line, note_text, posix

log = logging.getLogger("sbmig.errors")

ERRORS_FILE = "errors.jsonl"
ERRORS_MD = "errors.md"
MESSAGE_CHARS = 300
NOTE_CHARS = 2000
FACT_CHARS = 2000                     # 항목의 서명 정보(symbol / location / l1 / artifact / goal) 길이 제한
TEXT_CHARS = 4000                     # 시도의 analysis / solution / no_script_reason 길이 제한
MD_DIFF_CHARS = 2000                  # errors.md에 보여 줄 diff 길이. jsonl은 errors.diff_chars를 따른다
NOTES_MAX = 100                       # 시도마다 남길 수정 기록 수. 더 많은 파일을 바꾼 내용은 diff에 있다
NOTE_WHERE_CHARS = 200                # EditNote.where / lines 길이 제한
NOTE_CHANGE_CHARS = 600               # EditNote.change 길이 제한
MD_NOTES = 30                         # errors.md에 시도마다 보여 줄 수정 기록 수
TRIES_CELL_CHANGE = 60                # errors.md 시도 칸에 보여 줄 첫 수정 내용 길이
MAJOR_MAX = 50                        # 시도마다 남길 메이저 업그레이드와 라이브러리 교체 수
MAJOR_MARK = "⚠ 메이저 업그레이드"      # errors.md에서 운영자가 확인할 시도 칸에 붙이는 표시
SYNTHETIC_PREFIXES = ("mvn exited with code", "build timed out")
SUCCESS_RESULTS = frozenset({"improved", "build_ok", "partial"})
# 단계 s의 오류가 사라졌을 때 해결로 보려면 빌드가 s까지 진행했어야 한다. 그래서 오류 종류마다 단계를 둔다
def stage_of(kind: ErrorKind, goal: Optional[str] = None, l2: str = "") -> Optional[int]:
    """이 종류의 오류가 보고되는 Maven 단계 번호(``STAGE``)를 반환한다.
    플러그인 실행 실패는 goal로 정한다. resources는 compile 전, compiler는 compile 단계다.
    surefire / failsafe는 테스트 컴파일 뒤, 나머지는 package 단계로 본다.

    Without a stage for plugin_execution, the compile errors a resources fix uncovers would count as "earlier
    errors hiding the target" and a correct pom fix would be reverted. The goal falls back to the L2's second
    part."""
    if kind == ErrorKind.PLUGIN_EXECUTION:
        g = (goal or "").lower()
        if not g and l2.startswith("plugin_execution|"):
            g = l2.split("|")[1].lower() if l2.count("|") >= 1 else ""
        if "resources" in g:
            return 2
        if "compiler" in g:
            return 3
        if "surefire" in g or "failsafe" in g:
            return 6
        return 5
    return STAGE.get(kind)


def error_stage(e: BuildError) -> Optional[int]:
    """빌드 오류 하나가 보고된 단계 번호를 반환한다. target/ 아래 Windows 파일 잠금 오류는 None을 반환한다.
    환경 문제는 빌드가 어디까지 갔는지 알려 주지 않는다. 그래서 성공한 시도를 되돌리는 근거로 쓰지 않는다."""
    # javac의 "error while writing …\target\classes\X.class (… another process)"도 파일 잠금으로 본다
    if _is_file_lock(e):
        return None
    return stage_of(e.kind, getattr(e, "goal", None), getattr(e, "signature_generic", "") or "")


def _is_file_lock(e: BuildError) -> bool:
    try:
        from sbmig.build.env_errors import file_lock_hit
        return file_lock_hit(f"{e.message or ''}\n{getattr(e, 'raw', '') or ''}") is not None
    except Exception:  # noqa: BLE001 - a stage is never worth a crash
        return False


# 단계 번호: pom(0) -> 의존성 해결(1) -> enforcer, rewrite(2) ->
# compile(3) -> test-compile(4) -> package(5) -> 테스트(6)
STAGE: dict[ErrorKind, int] = {
    ErrorKind.POM_INVALID: 0, ErrorKind.PARENT_RESOLUTION: 0,
    ErrorKind.DEPENDENCY_RESOLUTION: 1, ErrorKind.PLUGIN_RESOLUTION: 1,
    ErrorKind.ENFORCER: 2, ErrorKind.REWRITE: 2,
    ErrorKind.COMPILE: 3, ErrorKind.UNKNOWN: 3,
    ErrorKind.TEST_COMPILE: 4,
    ErrorKind.TEST_FAILURE: 6,
}
POM_KINDS = frozenset({ErrorKind.POM_INVALID, ErrorKind.PARENT_RESOLUTION, ErrorKind.DEPENDENCY_RESOLUTION,
                       ErrorKind.PLUGIN_RESOLUTION, ErrorKind.ENFORCER})
_ROUND_RE = re.compile(r"\bfix r(\d+)\b")

BuildLike = Union[BuildResult, Iterable[BuildError], None]


def is_synthetic(e: BuildError) -> bool:
    """Maven이 죽거나 타임아웃됐을 때 빌드 실행기가 대신 넣는 오류인지 확인한다.
    코드와 무관한 오류라 항목으로 만들지 않는다."""
    return e.kind == ErrorKind.UNKNOWN and not e.file and (e.message or "").startswith(SYNTHETIC_PREFIXES)


def round_of(seen: str) -> int:
    """``seen`` 값에서 라운드 번호를 꺼낸다. ``fix r3``이면 3을, 그 밖의 값이면 0을 반환한다."""
    m = _ROUND_RE.search(seen or "")
    return int(m.group(1)) if m else 0


# ---------------------------------------------------------------------------------------------------------------------
# 자기 시도 없이 빌드에서 사라진 오류를 고쳤을 것으로 보이는 시도 찾기
# ---------------------------------------------------------------------------------------------------------------------
# 되돌렸거나 적용되지 않은 시도는 지금 코드에 남아 있지 않다. 오류를 고친 시도로 볼 수 없다
FIXER_SKIP_RESULTS = ("reverted", "apply_failed", "blocked")
FIXERS_MAX = 3


def _pom_covers(pom: str, file: str) -> int:
    """``pom``이 ``file``을 포함하는 깊이를 반환한다.
    루트 pom은 0, 모듈 pom은 폴더 깊이다. 포함하지 않거나 pom.xml이 아니면 -1이다."""
    if posixpath.basename(pom) != "pom.xml":
        return -1
    d = posixpath.dirname(pom)
    if not d:
        return 0
    return d.count("/") + 1 if file.startswith(d + "/") else -1


def probable_fixers(e: ErrorEntry, tries: Iterable[tuple[str, FixTry]], *, rounds: Optional[Iterable[int]] = None,
                    match: str = "file", limit: int = FIXERS_MAX) -> list[ResolvedBy]:
    """수정 시도 없이 빌드에서 사라진 오류를 고쳤을 것으로 보이는 시도를 찾는다.
    오류가 난 파일이나 그 위의 pom을 바꾼 시도를 같은 파일, 깊은 pom 순으로 최대 ``limit``개 반환한다.
    ``rounds``가 None이면 모든 라운드를 본다. 되돌렸거나 적용되지 않은 시도는 뺀다.

    ``tries`` = ``(case_id, try)`` pairs of any entry. Live calls pass the round the build scores. ``match``
    labels live ("file" / "pom") or "reindex" attribution."""
    file = posix(e.file or "")
    if not file:
        return []
    allowed = {int(r) for r in rounds} if rounds is not None else None
    found: dict[tuple[str, int, int], tuple[tuple[int, int, int, int], ResolvedBy]] = {}
    for case_id, t in tries:
        if not case_id or t.applied == "none" or t.result in FIXER_SKIP_RESULTS or not t.files:
            continue
        if allowed is not None and int(t.round) not in allowed:
            continue
        key = (case_id, int(t.round), int(t.n))
        if key in found:
            continue
        # 같은 파일이면 바로 확정하고(99는 어떤 pom보다 가깝다는 뜻), 아니면 파일을 포함하는 가장 깊은 pom을 고른다
        hit, kind, depth = "", "", -1
        for f in t.files:
            pf = posix(f)
            if pf == file:
                hit, kind, depth = pf, "file", 99
                break
            d = _pom_covers(pf, file)
            if d > depth:
                hit, kind, depth = pf, "pom", d
        if not hit:
            continue
        note = next((n for n in t.edits if posix(n.path) == hit), None)
        what = note_text(note, 160) if note is not None else hit
        rb = ResolvedBy(case_id=case_id, round=int(t.round), n=int(t.n), commit=t.commit or "", files=[hit],
                        match="reindex" if match == "reindex" else kind,
                        text=f"{case_id} r{t.round} try {t.n} — {what}")
        # 정렬 순서는 같은 파일, 깊은 pom, 이른 라운드와 시도 순이다
        found[key] = ((0 if kind == "file" else 1, -depth, int(t.round), int(t.n)), rb)
    return [rb for _, rb in sorted(found.values(), key=lambda x: x[0])][:limit]


def resolved_text(e: ErrorEntry) -> str:
    """오류가 무엇으로 해결됐는지 나타내는 문자열을 만든다.
    ``r3 try 2``, ``build``, 또는 build로 해결된 오류에 추정한 시도를 붙인 형태다.
    errors.md, 보고서의 오류 목록, cases.md가 사용한다.

    ``r3 try 2`` / ``build`` / ``build ← 7a52b1cea8 r1 try 1``."""
    if e.resolved == "build" and e.resolved_by:
        rb = e.resolved_by[0]
        return f"build ← {rb.case_id} r{rb.round} try {rb.n}"
    return e.resolved or ""


def fmt_entry(e: ErrorEntry) -> str:
    """오류 항목을 ``파일:줄 메시지`` 한 줄로 만든다. 파일이 없으면 모듈 이름이나 '-'를 쓴다."""
    loc = e.file or e.module or "-"
    if e.file and e.line:
        loc += f":{e.line}"
    return f"{loc} {e.message}".strip()


def tries_text(e: ErrorEntry, with_change: bool = False) -> str:
    """오류의 시도들을 한 줄로 요약한다. 시도마다 번호, 출처, 적용 방식, 결과를 쓴다.
    ``with_change``가 참이면 첫 수정 기록 내용(60자까지)과 메이저 업그레이드 표시를 붙인다.

    ``1 llm-new edits improved → 2 kb-script v2 script build_ok``; with ``with_change`` (errors.md):
    ``1 llm-new edits improved (jaxb-runtime 의존성을 추가합니다)``."""
    parts = []
    for t in e.tries:
        bits = [str(t.n), t.source] + ([f"v{t.script_version}"] if t.script_version else []) + [t.applied, t.result]
        first = next((" ".join((getattr(x, "change", "") or "").split()) for x in (t.edits or [])
                      if getattr(x, "change", "")), "") if with_change else ""
        if first:
            bits.append(f"({first if len(first) <= TRIES_CELL_CHANGE else first[:TRIES_CELL_CHANGE - 1] + '…'})")
        if with_change and getattr(t, "major_upgrades", None):
            bits.append(f"{MAJOR_MARK} {len(t.major_upgrades)}")
        parts.append(" ".join(bits))
    return " → ".join(parts)


def change_line(c: Any) -> str:
    """메이저 버전 변경 하나를 한 줄로 만든다.
    좌표, 이전과 이후 버전, 섹션, pom 경로를 쓰고 사람이 승인했으면 ``approved``를 붙인다.

    `org.sitemesh:sitemesh 2.4.2 → 3.2.1 (dependencies, demo-back/pom.xml), approved`."""
    text = getattr(c, "text", None) or f"{getattr(c, 'key', '?')}"
    return (f"{text} ({getattr(c, 'section', 'dependencies')}, {getattr(c, 'path', '-')})"
            + (", approved" if getattr(c, "approved", False) else ""))


def _src_tail(path: str) -> str:
    """경로에서 첫 ``src/``부터의 부분을 반환한다.
    재구성으로 모듈 폴더가 바뀐 파일도 이 부분은 같으므로, 옮겨진 파일을 알아보는 데 쓴다.
    ``src/``가 없는 경로는 빈 문자열이고, 그때는 옮겨진 파일로 보지 않는다."""
    p = "/" + posix(path)
    i = p.find("/src/")
    return p[i + 1:] if i >= 0 else ""


def _moved(old: str, new: str) -> bool:
    """재구성 단계에서 ``old`` 파일이 ``new``로 옮겨졌는지 확인한다.
    한쪽 경로가 다른 쪽으로 끝나거나 ``src/`` 이후 부분이 같으면 같은 파일로 본다."""
    old, new = posix(old), posix(new)
    if not old or not new or old == new:
        return False
    if new.endswith("/" + old) or old.endswith("/" + new):
        return True
    t = _src_tail(old)
    return bool(t) and t == _src_tail(new)


def _module_dir(pom: str) -> Optional[str]:
    """모듈 pom 경로에서 모듈 폴더 이름을 반환한다. 루트 pom이면 None을 반환한다.

    ``demo-back/pom.xml`` → ``demo-back``."""
    p = posix(pom).rsplit("/", 1)
    return p[0].rsplit("/", 1)[-1] if len(p) == 2 and p[0] else None


class _Build:
    """오류 목록 관점에서 빌드 하나의 결과를 담는 클래스.
    실제 오류, 결과를 믿을 수 없는 빌드(void)인지, 도달한 단계(``reached``)를 담는다."""

    def __init__(self, build: BuildLike, void: bool = False):
        self.result = build if isinstance(build, BuildResult) else None
        errs = list(self.result.errors if self.result is not None else (build or []))
        self.real = [e for e in errs if not is_synthetic(e)]
        r = self.result
        self.ok = (r.ok if r is not None else not errs) and not void
        # 타임아웃됐거나, 실패했는데 파싱된 오류가 없는 빌드는 void다. 어떤 오류도 해결로 보지 않는다
        self.void = bool(void) or (r is not None and (bool(r.timed_out) or (not r.ok and not self.real))) or \
            (r is None and bool(errs) and not self.real)
        self.reached = max((error_stage(e) if error_stage(e) is not None else -1
                            for e in self.real if e.kind != ErrorKind.UNKNOWN or e.file), default=-1)

    def can_show(self, e: ErrorEntry) -> bool:
        """지금 보이지 않는 오류 ``e``를 이 빌드가 보고할 수 있었는지 확인한다.
        void 빌드, 다른 모듈이 실패해서 건너뛴 모듈의 오류, 빌드가 그 오류의 단계까지 가지 못한 경우는 False다.
        이때는 해결됐는지 알 수 없다."""
        if self.void:
            return False
        if self.ok or not self.real:
            return True
        r, m = self.result, e.module
        if r is not None:
            if m and m in (r.modules_built or []):
                return True
            failed = {r.failed_module} | {x.module for x in self.real if x.module}
            if m and r.failed_module and m not in failed:
                return False                              # 다른 모듈이 실패해서 이 모듈은 빌드되지 않았다
        st = stage_of(e.kind, None, e.l2 or "")
        return st is not None and self.reached >= st



def _same_module(c: "ErrorEntry", x: BuildError) -> bool:
    """파일 없는 오류가 이 항목과 같은 모듈의 오류인지 판단한다. 어느 한쪽에 모듈이 없으면 같다고 본다.
    Maven은 처음 실패한 모듈에서 멈춘다. 그래서 모듈 1을 고친 뒤 모듈 2에서 같은 메시지가 나오면 다른 오류다.

    docs/INTERFACES.md "v2.1z-cb". An error with a file is placed by its file (always True here); the
    missing-module case keeps older data working."""
    if x.file or posix(c.file):
        return True
    return not c.module or not x.module or c.module == x.module

class ErrorList:
    """실행 하나의 오류 목록을 관리하는 클래스.
    실행에서는 ``ErrorList.for_workspace(ws, cfg, project)``로 만든다.
    항목은 메모리에 두고 바뀔 때마다 파일을 통째로 다시 쓴다. 테스트에서는 직접 만든다."""

    def __init__(self, run_dir: Union[str, Path], run_id: str, *, project: str = "", cfg: Any = None,
                 roots: Iterable[Any] = ()):
        self.run_dir = Path(run_dir)
        self.run_id = run_id or ""
        self.project = project or ""
        ec = getattr(cfg, "errors", None)
        self.diff_chars = int(getattr(ec, "diff_chars", 6000) or 0)
        self.raw_chars = int(getattr(ec, "raw_chars", 600) or 0)
        self.md_view = bool(getattr(ec, "md_view", True))
        self.clean = Cleaner(cfg, roots)
        self.entries: list[ErrorEntry] = []
        self._by_id: dict[str, ErrorEntry] = {}
        self._from_build: set[str] = set()       # add_build가 만든 항목. 빌드 오류는 이 항목과만 짝짓는다
        self._present: set[str] = set()          # void가 아닌 마지막 빌드가 보고한 항목
        self._tries: dict[tuple[str, int], tuple[FixTry, list[str]]] = {}   # (케이스, n)별 시도와 그 항목들
        self._last: Optional[_Build] = None      # void가 아닌 마지막 빌드
        self.builds = 0
        self.problems: list[str] = []

    @classmethod
    def for_workspace(cls, ws: Any, cfg: Any = None, project: str = "") -> "ErrorList":
        """Workspace로 오류 목록을 만든다. 프로젝트 루트와 실행 디렉토리를 텍스트에서 지울 경로로 넘긴다."""
        return cls(ws.run_dir, ws.run_id, project=project or ws.root.name, cfg=cfg, roots=(ws.root, ws.run_dir))

    @property
    def path(self) -> Path:
        """실행 디렉토리의 ``errors.jsonl`` 경로를 반환한다."""
        return self.run_dir / ERRORS_FILE

    @property
    def md_path(self) -> Path:
        """실행 디렉토리의 ``errors.md``(사람이 보는 표) 경로를 반환한다."""
        return self.run_dir / ERRORS_MD

    # ------------------------------------------------------------------ 항목 만들기
    def _message(self, e: BuildError) -> str:
        return self.clean(first_line(e.message or e.raw, MESSAGE_CHARS))

    def _new(self, *, case_id: str, l2: str, kind: ErrorKind, file: Optional[str], line: Optional[int],
             module: Optional[str], message: str, raw: str, seen: str, status: str, note: str = "") -> ErrorEntry:
        """오류 항목 하나를 만들어 목록에 넣고 반환한다. 빌드 오류, 재구성의 pom 수정, 검토 메모가 모두 여기서 만들어진다.
        항목 ID는 실행, 케이스, 파일, 줄, 메시지로 계산한다. 이미 있는 ID와 겹치면 번호를 붙여 다시 계산한다."""
        eid = entry_id(self.run_id, case_id, file, line, message)
        n = 1
        while eid in self._by_id:                         # sha1 앞부분이 겹칠 때만 실행된다
            n += 1
            eid = entry_id(self.run_id, case_id, file, line, f"{message}#{n}")
        # 현재 서명 규칙 버전을 sig에 남긴다. 그래야 KB 재서명이 이전 규칙으로 만든 기록만 다시 계산한다
        # 메모 항목에도 남겨야 record_run이 매번 재서명하지 않는다
        e = ErrorEntry(id=eid, run_id=self.run_id, project=self.project, case_id=case_id, l2=l2, kind=kind,
                       file=file or None, line=line or None, module=module or None, message=message, raw=raw,
                       seen=seen, status=status, note=note, sig=_current_sig() if l2 else 0)
        self.entries.append(e)
        self._by_id[eid] = e
        return e

    def _from_error(self, e: BuildError, seen: str) -> ErrorEntry:
        entry = self._new(case_id=case_id_of(e), l2=e.signature_generic or "", kind=e.kind,
                          file=posix(e.file) or None, line=e.line, module=e.module, message=self._message(e),
                          raw=self.clean(e.raw or e.message, self.raw_chars), seen=seen, status="open")
        self._facts(entry, e)
        return entry

    def _facts(self, entry: ErrorEntry, e: BuildError) -> None:
        """오류의 서명 정보를 항목에 기록한다. L1, javac ``symbol`` / ``location``, ``g:a[:v]``, 플러그인 goal이다.
        서명 규칙이 바뀌면 KB 재서명이 이 값으로 L2를 다시 계산한다. 값은 ``message``처럼 마스킹을 거친다.

        ``sig`` = the current rule version when the entry has an L2, else 0."""
        c = self.clean
        art = getattr(e, "artifact", None)
        coords = ""
        if art is not None:
            try:
                coords = art.coordinates
            except Exception:  # noqa: BLE001 - an odd GAV: no coordinates
                coords = ""
        entry.l1 = c(e.signature or "", FACT_CHARS)
        entry.symbol = c(e.symbol or "", FACT_CHARS)
        entry.location = c(e.location or "", FACT_CHARS)
        entry.artifact = c(coords, FACT_CHARS)
        entry.goal = c(e.goal or "", FACT_CHARS)
        entry.sig = _current_sig() if entry.l2 else 0

    def _match(self, errors: list[BuildError]) -> tuple[list[tuple[ErrorEntry, BuildError]], list[BuildError]]:
        """빌드 오류를 기존 항목과 짝짓는다. 찾는 순서는 정확히 일치하는 항목
        -> 같은 파일과 메시지 중 줄이 가장 가까운 항목 -> 재구성으로 옮겨진 파일의 항목이다.
        (짝지은 쌍, 짝이 없는 오류)를 반환한다. 짝이 없는 오류만 새 항목이 된다.

        Rules: see the module doc. A file-less error pairs only with an entry of its module in the first two
        steps (`_same_module`)."""
        cands = [e for e in self.entries if e.id in self._from_build]
        keyed = [(case_id_of(x), posix(x.file), x.line or 0, self._message(x), x) for x in errors]
        used: set[str] = set()
        pairs: list[tuple[ErrorEntry, BuildError]] = []
        rest = []
        exact: dict[tuple, list[ErrorEntry]] = {}
        for c in cands:
            exact.setdefault((c.case_id, posix(c.file), c.line or 0, c.message), []).append(c)
        for k in keyed:
            hit = next((c for c in exact.get(k[:4], []) if c.id not in used and _same_module(c, k[4])), None)
            if hit is not None:
                used.add(hit.id)
                pairs.append((hit, k[4]))
            else:
                rest.append(k)
        rest2 = []
        for cid, f, line, msg, x in rest:                 # 같은 파일인데 줄이 움직인 경우
            opts = [c for c in cands if c.id not in used and c.case_id == cid and posix(c.file) == f
                    and c.message == msg and _same_module(c, x)]
            if opts:
                hit = min(opts, key=lambda c: abs((c.line or 0) - line))
                used.add(hit.id)
                hit.line = line or None
                self._facts(hit, x)                       # 같은 케이스, 같은 L2이므로 최신 정보로 갱신한다
                pairs.append((hit, x))
            else:
                rest2.append((cid, f, line, msg, x))
        unmatched = []
        for cid, f, line, msg, x in rest2:                # 재구성이 파일을 옮긴 경우. compile에서 본 항목만
            opts = [c for c in cands if c.id not in used and c.case_id == cid and c.message == msg
                    and c.seen == "compile" and _moved(c.file or "", f)]
            if opts:
                hit = min(opts, key=lambda c: abs((c.line or 0) - line))
                used.add(hit.id)
                hit.file, hit.line, hit.module = f or None, line or None, x.module or hit.module
                self._facts(hit, x)
                pairs.append((hit, x))
            else:
                unmatched.append(x)
        return pairs, unmatched

    def add_build(self, errors: BuildLike, seen: str, *, round: Optional[int] = None, void: bool = False
                  ) -> list[ErrorEntry]:
        """빌드 하나의 오류를 목록에 합치고 새로 생긴 항목을 반환한다.
        사라진 항목은 이 빌드가 보고할 수 있었을 때만 ``build``로 해결한다.
        결과를 기다리는 시도가 있으면 ``resolve``에 맡긴다. 해결됐던 항목이 다시 보이면 다시 연다.

        Pass a BuildResult when possible (it says whether the build was ok / timed out and which modules
        built). ``round`` = the fix round whose tries this build scores (default: from ``seen``, ``fix r3`` →
        3). ``void`` = the build says nothing (also implied by a timed-out BuildResult, or a failed one
        without parsed errors)."""
        b = _Build(errors, void)
        rnd = round_of(seen) if round is None else int(round)
        self.builds += 1
        pairs, unmatched = self._match(b.real)
        present: set[str] = set()
        for entry, _err in pairs:
            present.add(entry.id)
            if entry.status in ("resolved", "unresolved"):
                entry.note = _join(entry.note, f"reappeared in {seen}" + (f" (was resolved: {entry.resolved})"
                                                                            if entry.resolved else ""))
                entry.status, entry.resolved, entry.script = "open", "", ""
        new: list[ErrorEntry] = []
        # 파일 없는 오류는 모듈마다 다른 오류다. 같은 빌드 안의 중복을 셀 때 모듈도 키에 넣는다
        taken = {(x.case_id, posix(x.file), x.line or 0, x.message, "" if x.file else (err.module or ""))
                 for x, err in pairs}
        for err in unmatched:
            k = (case_id_of(err), posix(err.file), err.line or 0, self._message(err),
                 "" if err.file else (err.module or ""))
            if k in taken:
                continue                                  # 한 빌드에 같은 오류가 두 번 나오면 항목 하나로 센다
            taken.add(k)
            e = self._from_error(err, seen)
            self._from_build.add(e.id)
            new.append(e)
            present.add(e.id)
        resolved = 0
        if not b.void:
            for e in self.entries:
                if e.status != "open" or e.id in present or e.id not in self._from_build or not b.can_show(e):
                    continue
                last = e.tries[-1] if e.tries else None
                # 이 빌드가 결과를 평가하는 시도가 있다. 여기서 build로 닫으면 시도의 성과가 사라진다.
                # resolve()에 맡긴다
                if last is not None and last.round == rnd and rnd and last.result == "pending":
                    continue
                by = last if last is not None and last.result in SUCCESS_RESULTS else None
                self._resolve_entry(e, by)
                # 시도 없이 사라진 오류는 같은 라운드에 그 파일이나 위의 pom을 바꾼 시도가 고친 것으로 기록한다
                if by is None and e.case_id:
                    e.resolved_by = probable_fixers(e, self._all_tries(), rounds=[rnd])
                resolved += 1
            self._present = present
            self._last = b
        else:
            # void 빌드로는 해결됐는지 판단하지 않는다. 이번에 보인 항목만 추가한다
            self._present |= present
        self.write()
        log.debug("error list: build %s → %d new, %d resolved, %d open%s", seen, len(new), resolved,
                  sum(1 for e in self.entries if e.status == "open"), " (void build)" if b.void else "")
        return new

    def add_pom_verify(self, file: str, note: str, seen: str = "restructure") -> ErrorEntry:
        """sbmig가 고친 pom 하나를 항목(status pom-verify)으로 추가한다. ``seen``은 고친 단계다(기본 restructure).
        다음 빌드에서 ``verify_poms``가 확인한다.
        같은 pom에 같은 첫 줄의 항목이 있으면 기존 항목을 반환한다.

        `seen` is `transform` for the corrections of a reduced run."""
        f = posix(self.clean(file)) or "pom.xml"
        text = self.clean(note, NOTE_CHARS)
        msg = first_line(text, MESSAGE_CHARS)
        old = self._by_id.get(entry_id(self.run_id, "", f, 0, msg))
        if old is not None:
            return old
        e = self._new(case_id="", l2="", kind=ErrorKind.UNKNOWN, file=f, line=None, module=_module_dir(f),
                      message=msg, raw="", seen=seen or "restructure", status="pom-verify", note=text)
        self.write()
        return e

    def add_note(self, file: Optional[str], text: str, seen: str = "review", *, status: str = "note",
                 l2: str = "", kind: ErrorKind = ErrorKind.UNKNOWN) -> ErrorEntry:
        """정보성 항목을 추가한다.
        구조 검토 warning은 status note로, 수정 시도로 고칠 지적은 ``open``으로 둔다.
        같은 파일에 같은 첫 줄의 메모가 있으면 다시 추가하지 않고 기존 항목을 반환한다."""
        f = posix(self.clean(file or "")) or None
        body = self.clean(text, NOTE_CHARS)
        msg = first_line(body, MESSAGE_CHARS)
        cid = case_id_for(l2)
        old = self._by_id.get(entry_id(self.run_id, cid, f, 0, msg))
        if old is not None:
            return old
        e = self._new(case_id=cid, l2=l2, kind=kind, file=f, line=None, module=_module_dir(f) if f else None,
                      message=msg, raw="", seen=seen, status=status, note=body if body != msg else "")
        self.write()
        return e

    def verify_poms(self, build: BuildLike) -> list[ErrorEntry]:
        """pom-verify 항목 중 ``build``에서 그 pom에 오류가 없는 것을 해결로 바꾸고 반환한다.
        오류가 있으면 pom-verify로 두고 오류를 ``note``에 기록한다. void 빌드로는 아무것도 확인하지 않는다."""
        b = _Build(build)
        if b.void:
            return []
        done = []
        for e in self.entries:
            if e.status != "pom-verify":
                continue
            hits = [x for x in b.real if _pom_hit(e, x)]
            if hits:
                msg = f"build: {first_line(self.clean(hits[0].message or hits[0].raw), MESSAGE_CHARS)}"
                if msg not in (e.note or ""):
                    e.note = _join(e.note, msg)
            else:
                e.status, e.resolved = "resolved", "build"
                done.append(e)
        self.write()
        return done

    # ------------------------------------------------------------------ tries
    def begin_try(self, case_id: str, round: int, source: str, script_version: int = 0, *,
                  entry_ids: Optional[Iterable[str]] = None) -> FixTry:
        """케이스의 열린 항목 전부(또는 ``entry_ids``의 항목)에 새 시도 n을 추가한다.
        항목들이 FixTry 객체 하나를 함께 쓴다. 그래서 케이스의 모든 오류에 같은 시도가 기록된다.

        n = the case's next number in this run. ``entry_ids`` = a review fix on its notes."""
        if entry_ids is not None:
            targets = [self._by_id[i] for i in entry_ids if i in self._by_id]
        else:
            targets = [e for e in self.entries if e.case_id == case_id and e.status == "open"]
        n = 1 + max((k[1] for k in self._tries if k[0] == case_id), default=0)
        t = FixTry(n=n, round=int(round or 0), source=source, script_version=int(script_version or 0))
        for e in targets:
            e.tries.append(t)
        self._tries[(case_id, n)] = (t, [e.id for e in targets])
        self.write()
        return t

    def get_try(self, case_id: str, n: int) -> Optional[FixTry]:
        """케이스의 n번째 시도를 반환한다. 없으면 None을 반환한다."""
        hit = self._tries.get((case_id, n))
        return hit[0] if hit else None

    def finish_try(self, case_id: str, n: int, *, analysis: Optional[str] = None, solution: Optional[str] = None,
                   no_script_reason: Optional[str] = None, applied: Optional[str] = None,
                   files: Optional[Iterable[str]] = None, diff: Optional[str] = None, commit: Optional[str] = None,
                   result: Optional[str] = None, note: Optional[str] = None, llm_calls: Optional[int] = None,
                   seconds: Optional[float] = None, script_version: Optional[int] = None,
                   edits: Optional[Iterable[Any]] = None, major_upgrades: Iterable[Any] | None = None,
                   verify: str | None = None, verify_source: str | None = None) -> Optional[FixTry]:
        """시도 n의 내용(원인, 해결, 바뀐 파일, diff, 수정 기록, 결과 등)을 채운다.
        None인 인자는 기존 값을 그대로 둔다. 적용 후 한 번, 결과 평가 후 한 번 더 호출한다.

        Texts are masked; the diff is capped by ``errors.diff_chars``. ``edits`` = the 수정 notes (``EditNote``
        or dicts: where / change by the LLM, lines from the diff); ``major_upgrades`` = the try's major
        upgrades / library replacements (``DependencyChange`` or dicts), ``verify`` = the 운영자 확인 guide for
        them (capped at TEXT_CHARS)."""
        t = self.get_try(case_id, n)
        if t is None:
            log.warning("error list: no try %s of case %s to finish", n, case_id or "-")
            return None
        if analysis is not None:
            t.analysis = self.clean(analysis, TEXT_CHARS)
        if solution is not None:
            t.solution = self.clean(solution, TEXT_CHARS)
        if no_script_reason is not None:
            t.no_script_reason = self.clean(no_script_reason, TEXT_CHARS)
        if applied is not None:
            t.applied = applied
        if files is not None:
            t.files = list(dict.fromkeys(posix(self.clean(f)) for f in files if f))
        if diff is not None:
            t.diff = self.clean(diff, self.diff_chars)
        if edits is not None:
            t.edits = self._notes(edits)
        if major_upgrades is not None:
            t.major_upgrades = self._changes(major_upgrades)
        if verify is not None:
            t.verify = self.clean(verify, TEXT_CHARS)
        if verify_source is not None:
            t.verify_source = verify_source if verify_source in ("llm", "sbmig") else ""
        if commit is not None:
            t.commit = commit or ""
        if result is not None:
            t.result = result
        if note is not None:
            t.note = self.clean(note, NOTE_CHARS)
        if llm_calls is not None:
            t.llm_calls = int(llm_calls)
        if seconds is not None:
            t.seconds = round(float(seconds), 1)
        if script_version is not None:
            t.script_version = int(script_version)
        self.write()
        return t

    def _notes(self, notes: Iterable[Any]) -> list[EditNote]:
        """시도의 수정 기록을 마스킹하고 길이를 제한해 반환한다.
        읽을 수 없는 기록은 건너뛴다. 그래도 시도를 실패로 만들지 않는다.
        변경 부분(``hunks``)은 ``errors.snippet_lines``로 이미 잘려 있다. 길이는 자르지 않고 마스킹만 한다.
        읽을 수 없는 변경 부분은 빼고 기록 자체는 남긴다."""
        out: list[EditNote] = []
        for x in notes or []:
            try:
                if isinstance(x, EditNote):
                    n, hunks = x, list(x.hunks)
                else:
                    d = x if isinstance(x, dict) else {k: getattr(x, k, "") for k in ("path", "where", "change",
                                                                                       "lines", "source", "hunks")}
                    hunks = _hunk_items(d.get("hunks"))
                    n = EditNote.model_validate(
                        {k: v for k, v in d.items() if k != "hunks" and v not in (None, "")
                         and (k != "source" or v in ("llm", "diff"))})
            except Exception:  # noqa: BLE001 - a malformed note (no path) is left out
                continue
            out.append(EditNote(path=posix(self.clean(n.path)) or "-", where=self.clean(n.where, NOTE_WHERE_CHARS),
                                change=self.clean(n.change, NOTE_CHANGE_CHARS),
                                lines=(n.lines or "")[:NOTE_WHERE_CHARS], source=n.source,
                                hunks=[EditHunk(lines=(h.lines or "")[:NOTE_WHERE_CHARS], before=self.clean(h.before),
                                                after=self.clean(h.after), truncated=bool(h.truncated))
                                       for h in hunks]))
            if len(out) >= NOTES_MAX:
                break
        return out

    def _changes(self, items: Iterable[Any]) -> list[DependencyChange]:
        """시도의 메이저 업그레이드 목록을 마스킹해 반환한다. 읽을 수 없는 항목은 건너뛴다."""
        out: list[DependencyChange] = []
        for x in items or []:
            try:
                c = x if isinstance(x, DependencyChange) else DependencyChange.model_validate(
                    x if isinstance(x, dict) else x.model_dump())
            except Exception as e:  # noqa: BLE001 - a malformed change (no path / key / kind) is left out
                log.debug("error list: dependency change skipped: %s: %s", type(e).__name__, e)
                continue
            out.append(c.model_copy(update={
                "path": posix(self.clean(c.path)) or "-", "key": self.clean(c.key, NOTE_WHERE_CHARS),
                "before": self.clean(c.before, NOTE_WHERE_CHARS) if c.before else c.before,
                "after": self.clean(c.after, NOTE_WHERE_CHARS) if c.after else c.after,
                "replaced_by": self.clean(c.replaced_by, NOTE_WHERE_CHARS) if c.replaced_by else c.replaced_by,
                "note": self.clean(c.note, NOTE_CHANGE_CHARS)}))
            if len(out) >= MAJOR_MAX:
                break
        return out

    def _all_tries(self) -> list[tuple[str, FixTry]]:
        """이 실행의 모든 시도를 ``(case_id, try)`` 목록으로 반환한다. (케이스, 라운드, n)마다 하나씩이다."""
        out: dict[tuple[str, int, int], tuple[str, FixTry]] = {}
        for x in self.entries:
            for t in x.tries:
                out.setdefault((x.case_id, int(t.round), int(t.n)), (x.case_id, t))
        return list(out.values())

    def _resolve_entry(self, e: ErrorEntry, t: Optional[FixTry], how: str = "") -> None:
        """항목을 해결 상태로 바꾼다.
        해결 방식은 ``how``가 있으면 그 값이다. 시도가 없으면 ``build``, 구조 검토 시도면 ``review``다.
        저장된 스크립트가 고쳤으면 ``script``에 ``cases/<id>/fix_v<N>.py``를 넣는다."""
        e.status = "resolved"
        if how:
            e.resolved = how
        elif t is None:
            e.resolved = "build"
        else:
            e.resolved = f"r{t.round} try {t.n}" if t.round else "review"
        e.script = f"cases/{e.case_id}/fix_v{t.script_version}.py" \
            if t is not None and t.applied == "script" and t.script_version and e.case_id else ""

    def resolve(self, case_id: str, round: int, n: int, *, entry_ids: Optional[Iterable[str]] = None,
                how: str = "") -> list[ErrorEntry]:
        """수정 루프가 시도 n의 결과를 반영한다.
        아직 열려 있고 마지막 빌드에서 사라진 항목을 ``r<round> try <n>``으로 해결한다.
        구조 검토 시도면 ``review``로 해결한다. ``entry_ids``가 있으면 그 항목만 해결한다.
        ``how``가 있으면 해결 방식을 그 값으로 쓴다. 해결한 항목을 반환한다."""
        hit = self._tries.get((case_id, n))
        t = hit[0] if hit else None
        if entry_ids is not None:
            targets = [self._by_id[i] for i in entry_ids if i in self._by_id]
        else:
            ids = hit[1] if hit else []
            targets = [self._by_id[i] for i in ids if i in self._by_id and i not in self._present]
        if t is None:
            how = how or (f"r{round} try {n}" if round else "review")
        out = []
        for e in targets:
            if e.status in ("resolved", "blocked"):
                continue
            self._resolve_entry(e, t, how)
            out.append(e)
        self.write()
        return out

    def block(self, case_id: str, reason: str) -> list[ErrorEntry]:
        """케이스의 열린 항목을 모두 차단 상태로 바꾼다. 차단 사유는 ``note``에 기록한다."""
        text = self.clean(reason, NOTE_CHARS)
        out = []
        for e in self.entries:
            if e.case_id == case_id and e.status == "open":
                e.status = "blocked"
                e.note = _join(e.note, f"blocked: {text}" if text else "blocked")
                out.append(e)
        self.write()
        return out

    def end_of_run(self) -> dict[str, int]:
        """실행 종료 시 열린 항목을 정리하고 상태별 개수를 반환한다.
        마지막 빌드가 보고할 수 있었는데 보이지 않은 항목은 마지막 시도로 해결한다.
        나머지 열린 항목은 unresolved로 바꾼다.

        Those absent entries were left for a verdict that never came; resolved by the last try, else
        ``build``."""
        for e in self.entries:
            if e.status != "open":
                continue
            if e.id in self._from_build and e.id not in self._present and e.tries and self._last is not None \
                    and self._last.can_show(e):
                last = e.tries[-1]
                self._resolve_entry(e, last if last.result in SUCCESS_RESULTS | {"pending"} else None)
            else:
                e.status = "unresolved"
        self.write()
        return self.counts()

    # ------------------------------------------------------------------ 조회
    def entries_for(self, case_id: str) -> list[ErrorEntry]:
        """케이스의 항목을 상태와 관계없이 모두 반환한다."""
        return [e for e in self.entries if e.case_id == case_id]

    def open_cases(self, present_only: bool = False) -> dict[str, list[ErrorEntry]]:
        """열린 항목을 처음 본 순서대로 케이스별로 묶어 반환한다.
        ``present_only``가 참이면 마지막 빌드가 보고한 항목만 담는다."""
        out: dict[str, list[ErrorEntry]] = {}
        for e in self.entries:
            if e.status == "open" and e.case_id and (not present_only or e.id in self._present):
                out.setdefault(e.case_id, []).append(e)
        return out

    def present(self, entry: ErrorEntry) -> bool:
        """마지막 빌드가 이 항목을 보고했는지 확인한다."""
        return entry.id in self._present

    def counts(self) -> dict[str, int]:
        """상태별 항목 수를 세어 반환한다."""
        out: dict[str, int] = {}
        for e in self.entries:
            out[e.status] = out.get(e.status, 0) + 1
        return out

    def get(self, entry_id_: str) -> Optional[ErrorEntry]:
        """ID로 항목 하나를 찾는다. 없으면 None을 반환한다."""
        return self._by_id.get(entry_id_)

    def to_report(self) -> list[ErrorEntry]:
        """RunReport에 넣을 항목 복사본을 만든다. raw와 diff는 길이를 제한하고 변경 부분은 뺀다.

        raw ≤ ``errors.raw_chars``, diffs ≤ ``errors.diff_chars``. The hunks stay out because the report is
        size-bounded; the whole code lives in ``errors.jsonl``, the KB and the per-error JSON files."""
        out = []
        for e in self.entries:
            c = e.model_copy(deep=True)
            c.raw = _cap(c.raw, self.raw_chars)
            for t in c.tries:
                t.diff = _cap(t.diff, self.diff_chars)
                for n in t.edits:
                    n.hunks = []
            out.append(c)
        return out

    # ------------------------------------------------------------------ 파일 쓰기
    def write(self) -> None:
        """``errors.jsonl``을 통째로 원자적으로 다시 쓴다.
        ``errors.md_view``가 켜져 있으면 ``errors.md``도 쓴다.
        디스크 문제가 있어도 실행을 멈추지 않는다. 경고와 ``problems``만 남긴다."""
        try:
            atomic_write(self.path, "".join(e.model_dump_json() + "\n" for e in self.entries))
            if self.md_view:
                atomic_write(self.md_path, render_md(self.entries, project=self.project, run_id=self.run_id))
        except Exception as e:  # noqa: BLE001 - the list is a record; a disk problem never fails the run
            msg = f"{type(e).__name__}: {e}"
            if msg not in self.problems:
                self.problems.append(msg)
                log.warning("error list: could not write %s: %s", self.path, msg)

    @staticmethod
    def load(path: Union[str, Path]) -> list[ErrorEntry]:
        """``errors.jsonl``에서 항목을 읽어 반환한다. 읽을 수 없는 줄은 건너뛴다."""
        out = []
        p = Path(path)
        if not p.is_file():
            return out
        with open(p, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.strip():
                    try:
                        out.append(ErrorEntry.model_validate_json(line))
                    except ValueError:
                        continue
        return out


def _hunk_items(raw: Any) -> list[EditHunk]:
    """저장된 기록이나 외부에서 받은 기록에서 읽을 수 있는 변경 부분만 꺼낸다.
    수정 전후가 모두 빈 부분은 버린다. ``EditHunk``, dict, 같은 필드를 가진 객체를 받는다."""
    out: list[EditHunk] = []
    if not isinstance(raw, (list, tuple)):
        return out
    for h in raw:
        try:
            if isinstance(h, EditHunk):
                got = h
            elif isinstance(h, dict):
                got = EditHunk.model_validate({k: v for k, v in h.items() if v is not None})
            elif hasattr(h, "before") or hasattr(h, "after"):
                got = EditHunk(lines=str(getattr(h, "lines", "") or ""), before=str(getattr(h, "before", "") or ""),
                               after=str(getattr(h, "after", "") or ""), truncated=bool(getattr(h, "truncated", False)))
            else:
                continue
        except Exception:  # noqa: BLE001, S112 - a malformed hunk is left out
            continue
        if got.before or got.after:
            out.append(got)
    return out


def _current_sig() -> int:
    """현재 서명 규칙 버전(``sbmig.build.signatures.SIGNATURE_VERSION``)을 반환한다.
    호출할 때마다 새로 읽는다."""
    from sbmig.build import signatures

    return int(getattr(signatures, "SIGNATURE_VERSION", 1) or 1)


def _cap(text: str, limit: int) -> str:
    if limit and len(text or "") > limit:
        return text[:limit] + f"\n…[{len(text) - limit} more characters]"
    return text or ""


def _join(old: str, new: str) -> str:
    return f"{old}; {new}" if old else new


def _pom_hit(e: ErrorEntry, x: BuildError) -> bool:
    """빌드 오류 ``x``가 pom-verify 항목 ``e``의 pom에 관한 오류인지 확인한다.
    파일이 같거나, 파일 없는 pom 관련 오류이면서 모듈이 같으면 참이다."""
    f = posix(x.file)
    if f:
        return f == posix(e.file)
    return x.kind in POM_KINDS and bool(x.module) and x.module == e.module


# --------------------------------------------------------------------------- errors.md
def guide_lines(text: str) -> list[str]:
    """운영자 확인 가이드 텍스트를 줄 목록으로 바꾼다. 앞의 글머리표와 빈 줄은 뺀다."""
    return [x for x in (re.sub(r"^\s*[-*•]\s+", "", ln).strip() for ln in (text or "").splitlines()) if x]


def _cell(text: Any, limit: int = 160) -> str:
    s = " ".join(str(text or "").split()).replace("|", "\\|")
    return s if len(s) <= limit else s[: limit - 1] + "…"


def render_md(entries: list[ErrorEntry], *, project: str = "", run_id: str = "") -> str:
    """``errors.md`` 내용을 만든다.
    오류 표와 케이스별 시도 내용(원인, 해결, 수정 기록, 메이저 변경, diff)을 쓴다.

    Table columns: ``#``, seen, status, case, file:line, message, tries, resolved."""
    counts: dict[str, int] = {}
    for e in entries:
        counts[e.status] = counts.get(e.status, 0) + 1
    title = " — ".join(x for x in (project, run_id) if x)
    L = [f"# Error list{' — ' + title if title else ''}", "",
         f"{len(entries)} entr{'y' if len(entries) == 1 else 'ies'}: "
         + (" · ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "none")
         + f" (written {utcnow().strftime('%Y-%m-%d %H:%M:%S')} UTC)", "",
         "| # | seen | status | case | file:line | message | tries | resolved |",
         "|---|---|---|---|---|---|---|---|"]
    for i, e in enumerate(entries, 1):
        loc = (e.file or e.module or "-") + (f":{e.line}" if e.file and e.line else "")
        msg = e.message + (f" — {e.note}" if e.note and e.status in ("pom-verify", "blocked", "note") else "")
        L.append(f"| {i} | {_cell(e.seen, 20)} | {e.status} | {e.case_id or '-'} | {_cell(loc, 90)} | "
                 f"{_cell(msg)} | {_cell(tries_text(e, with_change=True), 260) or '-'} | "
                 f"{_cell(resolved_text(e), 60) or '-'} |")
    seen_tries: dict[tuple[str, int], tuple[FixTry, list[int]]] = {}
    for i, e in enumerate(entries, 1):
        for t in e.tries:
            seen_tries.setdefault((e.case_id, t.n), (t, []))[1].append(i)
    if seen_tries:
        L += ["", "## Tries", ""]
        for (cid, n), (t, rows) in seen_tries.items():
            head = (f"### case {cid or '-'} try {n} — round {t.round}, {t.source}"
                    + (f" v{t.script_version}" if t.script_version else "")
                    + f", applied {t.applied}, result **{t.result}**"
                    + (f", commit {t.commit[:10]}" if t.commit else "")
                    + (f", {t.llm_calls} LLM call(s)" if t.llm_calls else "")
                    + (f", {t.seconds:.0f}s" if t.seconds else ""))
            L += [head, "", f"- entries: {', '.join('#' + str(r) for r in rows)}"]
            for label, text in (("원인", t.analysis), ("해결", t.solution), ("스크립트 없음", t.no_script_reason),
                                ("note", t.note)):
                if text:
                    L.append(f"- {label}: {_cell(text, 1200)}")
            if t.edits:
                L.append("- 수정:")
                L += [f"  - {_cell(note_text(x), 600)}" for x in t.edits[:MD_NOTES]]
                if len(t.edits) > MD_NOTES:
                    L.append(f"  - … {len(t.edits) - MD_NOTES} more (errors.jsonl)")
            if t.major_upgrades:
                L.append(f"- 메이저 변경 ({MAJOR_MARK}, 운영자 확인 필요):")
                L += [f"  - {_cell(change_line(x), 400)}" for x in t.major_upgrades[:MD_NOTES]]
            if t.verify:
                L.append("- 운영자 확인:")
                L += [f"  - {_cell(x, 600)}" for x in guide_lines(t.verify)[:MD_NOTES]]
            if t.files:
                L.append(f"- files: {', '.join(t.files)}")
            if t.diff:
                d = t.diff if len(t.diff) <= MD_DIFF_CHARS else t.diff[:MD_DIFF_CHARS] + "\n… (full diff in errors.jsonl / changes.patch)"
                # diff 안의 ```가 마크다운 코드 블록을 닫지 않도록 비슷한 문자로 바꾼다
                L += ["", "```diff", d.replace("```", "ʼʼʼ"), "```"]
            L.append("")
    return "\n".join(L).rstrip() + "\n"
