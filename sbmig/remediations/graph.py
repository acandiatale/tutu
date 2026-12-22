"""취약점 조치 흐름을 LangGraph로 실행하는 모듈. 이관 그래프(``sbmig/graph/engine.py``)와는 별개다.

Nodes in order: baseline_build -> baseline_scan -> inventory -> plan -> apply -> build -> freeze_delivery ->
rescan -> evaluate -> report. evaluate goes back to inventory while findings remain and rounds are left. A
resume starts again at `state.next_node`. What the fix loop changed reaches the candidate only through
`_overlay_fix`.

Rules the flow keeps:
- The state is saved at every node boundary.
- A failed baseline build never reaches scan / plan. Only a `state.baseline_tolerated` run goes on; it
  commits a round only when the candidate build adds no error the baseline lacked, and it never ends
  SUCCEEDED with a change no build confirmed.
- An upload whose outcome is unknown is never sent again; a remote IVAS analysis is never recorded as
  cancelled.
- The candidate is built in a separate copy and committed to accepted/ only after it was verified.
- The rescan scans the exact bytes (sha256) of the result ZIP; SUCCEEDED only when every evaluate
  condition holds.
- Failed candidate build: `remediation.failed_candidate: include` (default) freezes the failing tree as
  the result ZIP (build_ok=False, no rescan, FAILED) and keeps an earlier round's verified ZIP as
  `delivery/result-r<k>-verified.zip`; `discard` delivers nothing of it.
- A candidate with a change outside version text, or whose resolution differs from the plan, is never
  delivered, whatever the setting.
- Every proposal of the plan is applied; nothing waits for a person.
- After every candidate build the manifest files the build removed or changed are put back to the bytes of
  accepted/ + the applied proposals + the reported fix.
- The result ZIP is written under a temporary name in delivery/ first; result.zip is replaced and recorded
  in the state only after that succeeded.
- When the intake left build output out, the baseline scan and a no-change delivery use
  original/scan-source.zip.

Run folder (`RunPaths`): `original/source.zip` (the upload, never changed), `original/manifest.json`,
`original/scan-source.zip` (only when the intake left build output out: a deterministic ZIP of accepted/ over the
manifest paths, scanned at baseline and delivered as the no-change result; its sha256 is `state.scan_source_sha256`),
`accepted/`, `baseline/`, `rounds/<n>/`, `scans/`, `delivery/` (`result.zip`, `delivery.json`, a kept
`result-r<k>-verified.zip`, and only during a swap `.result.next.zip` + `.result.next.json`), `state.json`,
`journal.jsonl`, `remediation.log`, `report.md`, `report.json`, `fix.patch`.

Independent LangGraph of the remediation feature (not the migration graph). Only small JSON values live in the graph
state; the `RemediationState`, the run paths and the `Components` live in a holder closed over by the node functions.
Entry point: `run_remediation`; helpers for the service: `new_state`, `can_resume`, `approval_removed`;
`build_graph` (node list for tests); `default_components(cfg)` wires the real implementations lazily.
"""
from __future__ import annotations

import functools
import hashlib
import logging
import os
import posixpath
import re
import shutil
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from sbmig.core import scrub as _scrub

from . import fsops
from .inhouse import inhouse_keys
from .interfaces import Components, Journal, StopCheck
from .inventory import is_file_residual
from .ivas import files_reported, split_files
from .matching import finding_key, ga_key, version_key
from .models import (
    RISK_NO_HINT,
    D_AUTO,
    AWAITING_CONFIRMATION,
    FAILED,
    INCOMPLETE,
    LEGACY_APPROVAL_MESSAGE,
    LEGACY_APPROVAL_MESSAGE_KO,
    LEGACY_AWAITING_APPROVAL,
    NODES,
    QUEUED,
    R_BASELINE_BUILD_FAILED,
    R_BOUNDARY_REFUSED,
    R_CANDIDATE_BUILD_FAILED,
    R_INHOUSE_ARTIFACT,
    R_INTERNAL_ERROR,
    R_MANUAL_REVIEW,
    R_NO_CANDIDATE_VERSION,
    R_NOT_READY,
    R_RESIDUAL_FINDINGS,
    R_RESOLUTION_MISMATCH,
    R_ROUNDS_EXHAUSTED,
    R_SCAN_INCOMPLETE,
    R_STOP_REQUESTED,
    R_TEXT_ONLY_VIOLATION,
    R_UPLOAD_UNCERTAIN,
    R_ZIP_HASH_MISMATCH,
    RESUMABLE,
    RUNNING,
    STOPPED,
    SUCCEEDED,
    TERMINAL,
    DeliveryInfo,
    FixResult,
    IntakeResult,
    Inventory,
    IvasUploadUncertain,
    NotReady,
    Proposal,
    RemediationState,
    Residual,
    ResolvedModel,
    RoundPlan,
    RoundState,
    RunPaths,
    ScanResult,
    StateConflict,
    UploadReceipt,
    read_json,
    sha256_file,
    write_json_atomic,
)

# 효과가 없어 수정본에서 다시 뺀 override 제안의 decision 값이다. 적용한 뒤 빌드 결과로 정해진다
D_INEFFECTIVE = "ineffective"
# 힌트 없이 고른 버전이 수정본 빌드를 깨뜨려 되돌린 제안의 decision 값이다
D_TAKEN_BACK = "taken_back"
TAKEN_BACK_LOG = "build-without-newest.log"     # 되돌린 뒤 다시 한 수정본 빌드의 로그(rounds/<r>/ 아래)
# 올린 버전 때문에 다른 아티팩트가 저장소에 없는 버전을 찾게 되어 되돌린 제안의 decision 값이다
D_STRANDS = "strands_artifact"
# 앞 라운드에서 그렇게 되돌린 변경이라 이 라운드에서는 적용하지 않은 제안의 decision 값이다
D_STRANDS_SKIPPED = "strands_artifact_skipped"
STRANDS_LOG = "build-put-back.log"              # 그 제안을 되돌린 뒤 다시 한 수정본 빌드의 로그(rounds/<r>/ 아래)
# 그렇게 되돌린 제안이 남기는 조치하지 못한 항목의 문장이다. i18n의 한국어 규칙이 이 영어 문장을 알아본다
STRANDS_NOT_FOUND_NEWEST = ("version {t} cannot be used: with it the build asks for {x}:{t}, which Maven could not find "
                            "(the newest release of {x} the repository lists is {m}); the change was put back")
STRANDS_NOT_FOUND = ("version {t} cannot be used: with it the build asks for {x}:{t}, which Maven could not find; "
                     "the change was put back")
STRANDS_UNMANAGED = "version {t} cannot be used: with it nothing manages the version of {x} any more; the change was put back"
STRANDS_TOGETHER = " together with {o}"         # 여럿을 함께 되돌렸을 때 문장 끝에 붙인다
# 부모 pom이나 BOM을 올린 제안을 되돌렸을 때의 문장이다. {via}는 올린 부모 pom이나 BOM이다
STRANDS_NOT_FOUND_NEWEST_VIA = ("version {t} of {via} cannot be used: with it the build asks for {x}:{t}, which Maven "
                                "could not find (the newest release of {x} the repository lists is {m}); the change was "
                                "put back")
STRANDS_NOT_FOUND_VIA = ("version {t} of {via} cannot be used: with it the build asks for {x}:{t}, which Maven could not "
                         "find; the change was put back")
STRANDS_UNMANAGED_VIA = ("version {t} of {via} cannot be used: with it nothing manages the version of {x} any more; the "
                         "change was put back")
# 되돌려 본 제안의 decision 값이다. 그 빌드가 같은 아티팩트로 다시 실패하면 되살리고, 아니면 D_STRANDS로 확정한다
D_STRANDS_TRIAL = "strands_artifact_trial"
log = logging.getLogger("sbmig.remediations.graph")

ROUTE = "route"
BASELINE_LABEL = "baseline"
# 수정본 복사와 적용이 끝났다는 표시 파일이다. 수정본 폴더 밖(rounds/<n>/)에 두어 결과 ZIP에 들어가지 않게 한다
CANDIDATE_READY = "candidate.ready.json"
EXPECTED_FILE = "expected.json"         # 라운드 수정본의 manifest 경로마다 기대하는 크기와 sha256(rounds/<r>/ 아래)
# 수정본이 state에 기록된 변경을 다 담고 있는지 알 수 없어서 내보내지 않았을 때의 문장
CANDIDATE_NOT_VOUCHED = ("the round {r} candidate was not delivered: the files on disk are not the complete change set "
                         "this state records")
# 빌드 뒤 수정본을 기대한 상태로 되돌리지 못했을 때의 문장
CANDIDATE_NOT_RESTORED = ("the round {r} candidate could not be put back to its expected state after the build ({n} "
                          "path(s), first: {p}: {t}); nothing of this round was delivered")
# 결과 ZIP을 쓰지 못했을 때의 문장. 앞의 결과 ZIP이 있으면 그것이 그대로 남았다고 쓴다
DELIVERY_NOT_WRITTEN = "the result ZIP of round {r} could not be written ({t}: {e}); {left}"
DELIVERY_LEFT_KEPT = "delivery/result.zip is still the result ZIP of round {k}"
DELIVERY_LEFT_NONE = "no result ZIP exists; the original is preserved as original/source.zip"
# result.zip은 바꿨지만 기록 파일을 쓰지 못했을 때의 문장. 결과 ZIP은 이미 새 라운드의 결과다
DELIVERY_RECORD_NOT_WRITTEN = ("delivery/result.zip is now the result ZIP of round {r}, but {what} could not be written "
                               "({t}: {e}); the record is completed the next time this run is opened")
REPORT_NOT_WRITTEN = "report not written"   # 보고서 노드가 실패했을 때 상태 메시지에 한 번만 붙이는 말
NEXT_ZIP = ".result.next.zip"           # 새 결과 ZIP을 먼저 쓰는 임시 이름(delivery/ 아래)
NEXT_JSON = ".result.next.json"         # 결과 ZIP을 바꾸는 중이라는 기록(delivery/ 아래)
WHY_NO_MARKER = "no completeness marker"
WHY_OTHER_APPLIED = "the completeness marker names other proposals than the state"
WHY_NO_CANDIDATE = "the candidate folder is missing"
WHY_NO_PROOF = "no record that the applied files were stored completely"
# 라운드마다 노드가 7개 실행된다. LangGraph 기본 한도 25로는 모자라서 넉넉히 둔다
RECURSION_BASE = 100
RECURSION_PER_ROUND = 20
# 성공이 아닌 사유의 우선순위. 결과를 믿을 수 없는 사유가 먼저고, state.reason에는 첫 번째 사유가 들어간다
_REASON_ORDER = (R_SCAN_INCOMPLETE, R_ZIP_HASH_MISMATCH, R_CANDIDATE_BUILD_FAILED, R_RESIDUAL_FINDINGS,
                 R_MANUAL_REVIEW, R_NO_CANDIDATE_VERSION, R_INHOUSE_ARTIFACT)
# 예외 메시지에서 마스킹할 값을 고르는 단어. 이름에 이 단어가 든 환경 변수의 값과 IVAS 아이디를 가린다
_SECRET_WORDS = ("PASSWORD", "PASSWD", "SECRET", "TOKEN", "API_KEY", "APIKEY", "CREDENTIAL", "PRIVATE_KEY")
_SECRET_NAMES = ("IVAS_USER_ID", "IVAS_PASSWORD")
_URL_USERINFO = re.compile(r"(?P<scheme>[A-Za-z][A-Za-z0-9+.\-]*://)[^\s/@'\"<>]+@")
_MIN_SECRET_LEN = 4


class RemediationGraphState(TypedDict, total=False):
    """그래프 상태를 담는 TypedDict. 실행 id, 방금 실행한 노드, 라운드, 멈춤 표시, 다음 노드만 둔다."""
    id: str
    node: str
    round: int
    halt: bool
    next: str


# ---------------------------------------------------------------------------- helpers
def _now() -> float:
    return time.time()


def scrub_message(text: str, root: Path | None = None, limit: int = 2000) -> str:
    """사람이 읽을 메시지에서 비밀 값, URL의 계정 정보, 실행 폴더의 절대 경로를 지운다. 예외를 던지지 않는다.
    마스킹에 실패하면 ``[message withheld]``를 반환한다."""
    try:
        out = str(text)
        values = set()
        for k, v in os.environ.items():
            up = k.upper()
            if (up in _SECRET_NAMES or any(w in up for w in _SECRET_WORDS)) and v and len(v) >= _MIN_SECRET_LEN:
                values.add(v)
        for v in sorted(values, key=len, reverse=True):   # 짧은 값이 긴 값의 일부만 지우지 않도록 긴 값부터 처리한다
            out = out.replace(v, "***")
        out = _URL_USERINFO.sub(lambda m: f"{m.group('scheme')}***@", out)
        if root is not None:
            for r in {str(Path(root).resolve()), str(root)}:
                out = out.replace(r + os.sep, "").replace(r, ".")
        return _scrub.scrub(out)[:limit]
    except Exception:  # noqa: BLE001 - 마스킹에 실패하면 원문 대신 정해진 문구를 쓴다
        return "[message withheld]"


def _safe_rmtree(p: Path) -> None:
    if p.is_symlink() or p.is_file():
        fsops.unlink(p)
    elif p.exists():
        fsops.rmtree(p)


def _unlink_quiet(p: Path) -> None:
    try:
        p.unlink()
    except FileNotFoundError:
        pass


def _copy_atomic(src: Path, dst: Path) -> None:
    """``src``를 같은 폴더의 임시 파일에 복사하고 fsync한 뒤 ``dst``로 바꾼다."""
    tmp = dst.with_name(f".{dst.name}.copy-tmp")
    try:
        shutil.copyfile(src, tmp)
        # Windows의 fsync는 읽기 전용 핸들을 거부한다. 그래서 쓰기 가능한 핸들로 연다
        with open(tmp, "r+b") as f:
            os.fsync(f.fileno())
        fsops.replace(tmp, dst)
    except BaseException:
        _unlink_quiet(tmp)
        raise


class DeliveryNotWritten(Exception):
    """새 결과 ZIP을 쓰지 못했을 때 던지는 예외. 이전 결과 ZIP은 그대로 남는다.

    Raised by `_Holder.install_delivery` when the new result ZIP could not be written (full disk, read-only folder);
    the previous delivery is untouched. The message is `DELIVERY_NOT_WRITTEN`."""

    def __init__(self, round: int, error: BaseException, left: str, root: Path | None = None):
        self.round, self.left = round, left
        text = scrub_message(str(error), root, 300)
        super().__init__(DELIVERY_NOT_WRITTEN.format(r=round, t=type(error).__name__, e=text, left=left))


class DeliveryRecordNotWritten(Exception):
    """result.zip을 바꾼 뒤 ``delivery.json``이나 state를 쓰지 못했을 때 던지는 예외.
    result.zip은 이미 새 라운드의 결과다. 기록은 다음에 실행 폴더를 열 때 채운다.

    Raised by `_Holder.install_delivery` after `os.replace` succeeded when `delivery/delivery.json` and / or the
    state file could not be written. The swap is rolled forward: `state.delivery` (in memory) is the new ZIP, the
    marker `delivery/.result.next.json` stays so that `recover_delivery` completes the records on the next entry.
    `failed` = [(run-relative record path, exception)]; the message is `DELIVERY_RECORD_NOT_WRITTEN`."""

    def __init__(self, round: int, failed: list[tuple[str, BaseException]], root: Path | None = None):
        self.round, self.failed = round, list(failed)
        first = self.failed[0][1]
        what = " and ".join(f[0] for f in self.failed)
        text = scrub_message(str(first), root, 300)
        super().__init__(DELIVERY_RECORD_NOT_WRITTEN.format(r=round, what=what, t=type(first).__name__, e=text))


class ScanSourceChanged(Exception):
    """조치 전 검사에 쓴 ZIP의 sha256이 기록한 값과 다를 때 던지는 예외.
    ``original/scan-source.zip``을 다시 만들었을 때 확인한다.
    바꾼 것이 없어 그 ZIP을 결과 ZIP으로 복사했을 때도 확인한다.

    The scan source ZIP cannot be made again with the sha256 the state recorded; the run ends FAILED
    `zip_hash_mismatch` with `SCAN_SOURCE_CHANGED`."""


SCAN_SOURCE_CHANGED = ("the scan source ZIP (original/scan-source.zip) could not be made again with the sha256 recorded "
                       "in the state")


def recover_delivery(paths: RunPaths, state: RemediationState) -> bool:
    """결과 ZIP을 바꾸던 중에 끝난 실행을 정리한다. state를 바꿨으면 True를 반환한다.
    - result.zip이 이미 새 ZIP이면 state와 ``delivery.json``을 새 ZIP에 맞춘다
    - 아니면 임시 파일을 지우고 이전 결과 ZIP을 그대로 둔다

    Repair a swap `_Holder.install_delivery` left half done (`delivery/.result.next.json` present): result.zip already
    has the new sha256 → `state.delivery` and `delivery.json` become the recorded new info (the old bytes, when they
    were a verified delivery, are in the kept copy); otherwise the swap is rolled back (the temporary ZIP removed, a
    verified copy this swap made removed when it is a byte copy of the result.zip that is still there). Leftover
    temporary files of a frozen ZIP (`.result.next.zip*`) and of a verified copy a kill interrupted
    (`.result-r<k>-verified.zip.copy-tmp`) are removed. Never raises for an unreadable marker. Called at every entry
    that can see a run folder again: `run_remediation`, `repair_final` (`chain.resume`, `chain._repair_report`, the
    service's startup recovery and its repair of a final state whose owner is gone)."""
    folder = paths.delivery_zip.parent
    nz, nj = folder / NEXT_ZIP, folder / NEXT_JSON
    if not folder.is_dir():
        return False
    changed = False
    data = read_json(nj) if nj.exists() else None
    info = None
    if isinstance(data, dict) and isinstance(data.get("delivery"), dict):
        try:
            info = DeliveryInfo.from_dict(data["delivery"])
        except TypeError:
            info = None
    if info is not None:
        cur = sha256_file(paths.delivery_zip) if paths.delivery_zip.is_file() else ""
        if cur and cur == info.sha256:
            if state.delivery is None or state.delivery.sha256 != info.sha256:
                state.delivery = info
                changed = True
            if read_json(paths.delivery_json) != state.delivery.to_dict():
                write_json_atomic(paths.delivery_json, state.delivery.to_dict())
            log.warning("remediation %s: a result ZIP swap that the run did not finish was completed (round %s)",
                        state.id, info.round)
        else:
            vrel = str(data.get("verified") or "")
            vz = paths.root / vrel if vrel else None
            if vz is not None and vz.is_file() and cur and sha256_file(vz) == cur:
                _unlink_quiet(vz)
                _unlink_quiet(vz.with_suffix(".json"))
            log.warning("remediation %s: a result ZIP swap that the run did not finish was rolled back (round %s)",
                        state.id, info.round)
    # 결과 ZIP 임시 파일과, 검증한 ZIP을 복사하던 중에 끝나 남은 임시 파일을 지운다
    for f in [nz, *folder.glob(f"{NEXT_ZIP}.*"), *folder.glob(f".{NEXT_ZIP}.*"),
              *folder.glob(".result-r*-verified.zip.copy-tmp")]:
        _unlink_quiet(f)
    _unlink_quiet(nj)
    return changed


def delivery_swap_pending(paths: RunPaths) -> bool:
    """결과 ZIP을 바꾸다 남은 기록(``delivery/.result.next.json``)이나 임시 파일이 있는지 확인한다.

    Whether `recover_delivery` has something to do: the swap marker or a temporary file of a swap is left."""
    folder = paths.delivery_zip.parent
    if not folder.is_dir():
        return False
    return ((folder / NEXT_JSON).exists() or (folder / NEXT_ZIP).exists()
            or any(folder.glob(".result-r*-verified.zip.copy-tmp")) or any(folder.glob(f".{NEXT_ZIP}.*")))


class _Holder:
    """노드 함수들이 공유하는 무거운 객체를 그래프 상태 밖에 모아 두는 클래스."""

    def __init__(self, state: RemediationState, paths: RunPaths, cfg: Any, components: Components,
                 save: Callable[[RemediationState], None], journal: Journal, stop: StopCheck):
        self.state, self.paths, self.cfg, self.c = state, paths, cfg, components
        self._save, self._journal, self._stop = save, journal, stop
        self._paths_list: list[str] | None = None
        self._unknown_noted: set[str] = set()
        # deliver_failed_candidate가 남겨 둔 이전 결과 ZIP이 빌드로 확인되지 않은 것이면 True
        self.kept_unconfirmed = False
        # 이관 없이 조치만 하는 실행이면 True다. run_remediation이 정한다
        self.remediation_only = False
        self.apply_jdk()

    def apply_jdk(self) -> None:
        """state에 정한 JDK를 Maven 게이트웨이에 알린다. JDK를 정하지 않은 실행이면 아무것도 하지 않는다."""
        jdk = self.state.jdk
        use = getattr(getattr(self.c, "maven", None), "use_java_home", None)
        # 읽을 수 없는 기록이면 JDK를 정하지 않는다. run_remediation이 그 작업을 빌드 없이 끝낸다
        if jdk is not None and callable(use) and _jdk_usable(jdk):
            use(jdk.home or None)

    @property
    def build_cfg(self) -> Any:
        """수정 루프가 빌드에 쓸 설정을 반환한다. 이 실행의 JDK가 서버 JDK가 아니면 그 JDK로 바꾼 복사본이다."""
        from .jdk import build_cfg
        return build_cfg(self.cfg, self.state.jdk if _jdk_usable(self.state.jdk) else None)

    # -- plumbing
    def save(self) -> None:
        self.state.updated = _now()
        self._save(self.state)

    def journal(self, event: dict[str, Any]) -> None:
        try:
            self._journal({"remediation": self.state.id, **event})
        except Exception:  # 저널 한 줄을 못 써도 노드는 실패시키지 않는다
            log.debug("journal line not written: %s", event.get("event"), exc_info=True)

    def stop(self) -> bool:
        try:
            return bool(self._stop())
        except Exception:  # noqa: BLE001 - 중지 표시를 읽지 못하면 중지 요청이 없는 것으로 본다
            return False

    def time_left(self) -> float | None:
        """실행 시간 한도에서 남은 초를 반환한다. 한도가 없으면(중지 확인 함수에 ``time_left``가 없으면) None이다.

        Seconds left of the run's time budget (`chain._Budget.wrap` attaches `time_left` to the stop check)."""
        fn = getattr(self._stop, "time_left", None)
        if not callable(fn):
            return None
        try:
            left = fn()
        except Exception:  # noqa: BLE001 - 남은 시간을 알 수 없으면 한도가 없는 것으로 본다
            return None
        return float(left) if left is not None else None

    @property
    def rcfg(self) -> Any:
        return self.cfg.remediation

    @property
    def paths_list(self) -> list[str]:
        if self._paths_list is None:
            self._paths_list = list(self.c.intake.manifest_paths(self.paths.manifest))
        return self._paths_list

    @property
    def project_root(self) -> str:
        return self.state.intake.project_root if self.state.intake else "."

    def project(self, base: Path) -> Path:
        return self.paths.project(base, self.project_root)

    @property
    def outside_build(self) -> list[str]:
        """이관이 빌드 밖에 남겨 둔 파일 목록(프로젝트 루트 기준)을 반환한다. 이관에 이어 실행할 때만 있다.

        Read from the migration's run folder (`<run dir>/outside-build.json`, the parent of `remediation/`); a
        remediation-only run has no restructure and so no list."""
        import json

        from sbmig.core.workspace import OUTSIDE_BUILD_FILE
        try:
            data = json.loads((self.paths.root.parent / OUTSIDE_BUILD_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [str(x) for x in data if isinstance(x, str)] if isinstance(data, list) else []

    @property
    def project_paths(self) -> list[str]:
        """프로젝트 루트 기준의 manifest 파일 경로 목록. ``verify_text_only``에서 쓴다."""
        pr = self.project_root
        if pr in ("", "."):
            return list(self.paths_list)
        prefix = pr.rstrip("/") + "/"
        return [p[len(prefix):] for p in self.paths_list if p.startswith(prefix)]

    @property
    def outside_paths(self) -> list[str]:
        """프로젝트 폴더 밖에 있는 manifest 파일 경로 목록.
        ZIP이 최상위 폴더로 감싸여 있을 때 그 폴더 옆의 파일들이다."""
        pr = self.project_root
        if pr in ("", "."):
            return []
        prefix = pr.rstrip("/") + "/"
        return [p for p in self.paths_list if not p.startswith(prefix)]

    @property
    def target_kw(self) -> dict[str, Any]:
        """Maven 게이트웨이에 넘길 빌드 대상(이관의 최종 빌드 대상 폴더)을 반환한다.
        비어 있으면 넘기지 않고 루트에서 한 번 빌드한다."""
        targets = list(getattr(self.state, "build_targets", None) or [])
        return {"targets": targets} if targets else {}

    def build_outcome(self, outcome: Any, log_path: Path) -> Any:
        """빌드 결과를 정리해서 반환한다. 로그 경로는 실행 폴더 기준 상대 경로로 바꾼다.
        요약에서는 비밀 값과 절대 경로를 지운다.
        빌드 대상이 여럿이면 게이트웨이가 알려 준 실패한 대상의 로그를 쓴다."""
        given = Path(outcome.log) if getattr(outcome, "log", "") else None
        outcome.log = self.rel(given if given is not None and given.is_absolute() and given.exists() else log_path)
        outcome.summary = scrub_message(outcome.summary or "", self.paths.root, 4000)
        if outcome.summary:
            # Maven이 요약에 남긴 서버 폴더(홈, 로컬 저장소, JDK 등)를 가린다. 그런 경로가 없으면 요약은 그대로다
            from .jdk import mask_paths
            outcome.summary = mask_paths(outcome.summary, None, _server_roots(self), keep_lines=True)
        return outcome

    @property
    def baseline_tree(self) -> Path:
        return self.paths.root / "baseline" / "tree"

    def rel(self, p: Path) -> str:
        try:
            return self.paths.rel(p)
        except ValueError:
            return Path(p).name

    # -- status helpers
    def halt(self, status: str, reason: str, next_node: str, message: str = "") -> None:
        """확인, 중지 같은 대기 상태로 작업을 멈춘다. 보고서 노드는 실행하지 않는다."""
        st = self.state
        st.status, st.reason, st.next_node, st.message = status, reason, next_node, message
        st.reasons = [reason]

    @property
    def baseline_failed_tolerated(self) -> bool:
        """조치 전 빌드가 실패했지만 그 실패를 받아들이고 이어 가는 실행인지 확인한다."""
        st = self.state
        return bool(st.baseline_tolerated and st.baseline_build is not None and not st.baseline_build.ok)

    @property
    def nothing_unconfirmed(self) -> bool:
        """확정한 라운드 가운데 빌드로 확인하지 못한 변경이 하나도 없는지 확인한다.
        바꾼 버전이 없거나, 버전을 바꾼 수정본의 빌드가 모두 통과했을 때 True다."""
        return not any(rs.committed and rs.applied and rs.build_tolerated for rs in self.state.rounds)

    def finish(self, status: str, reason: str, message: str = "", reasons: list[str] | None = None) -> str:
        """최종 상태(FAILED / INCOMPLETE / SUCCEEDED)를 정하고 다음 노드로 보고서 노드를 반환한다.
        조치 전 빌드 실패를 받아들인 실행은 아래처럼 끝낸다.
        - FAILED면 상태는 그대로 두고 사유 끝에 ``baseline_build_failed``를 붙인다
        - 빌드로 확인하지 못한 변경이 있으면 INCOMPLETE로 끝낸다. 첫 사유는 ``baseline_build_failed``다
        - 확인하지 못한 변경이 없으면 그 사유를 빼고 원래대로 끝낸다

        Tolerated baseline failure: FAILED keeps its reasons and gets `baseline_build_failed` appended. Otherwise, when
        a committed round applied a proposal whose candidate build failed with the baseline's errors (changes no build
        confirmed), the status is INCOMPLETE with `baseline_build_failed` first; when none did (the delivery is the
        original, or every candidate build passed), `baseline_build_failed` is dropped and the run ends as it would
        without the tolerance: SUCCEEDED when nothing else is left (the reason list empty), INCOMPLETE with its own
        reasons otherwise."""
        st = self.state
        reasons = list(reasons) if reasons is not None else ([reason] if reason else [])
        if self.baseline_failed_tolerated and status != FAILED and self.nothing_unconfirmed:
            # 빌드로 확인하지 못한 변경이 없다. 조치 전 빌드 실패는 사유에서 뺀다
            reasons = [x for x in reasons if x != R_BASELINE_BUILD_FAILED]
            status = status if reasons else SUCCEEDED
            reason = reasons[0] if reasons else ""
        elif self.baseline_failed_tolerated:
            # 빌드로 확인하지 못한 변경이 있어서 성공으로 끝내지 않는다. 실패가 아니면 조치 전 빌드 실패를 첫 사유로 둔다
            reasons = [x for x in reasons if x != R_BASELINE_BUILD_FAILED]
            if status == FAILED:
                reasons.append(R_BASELINE_BUILD_FAILED)
            else:
                status, reasons = INCOMPLETE, [R_BASELINE_BUILD_FAILED, *reasons]
            reason = reasons[0]
        st.status, st.reason = status, reason
        st.reasons = reasons
        if message:
            st.message = message
        self.fill_counts()
        return "report"

    def discard_delivery(self) -> None:
        """실패한 수정본 정책이 discard일 때 결과 ZIP을 남기지 않는다."""
        self.state.delivery = None
        for p in (self.paths.delivery_zip, self.paths.delivery_json):
            if p.exists():
                p.unlink()

    def verified_earlier(self, r: int) -> bool:
        """지금 delivery/result.zip이 라운드 ``r`` 이전에 빌드, 확정, 재검사까지 마친 결과 ZIP인지 확인한다.
        재검사는 완료됐고 sha256이 같아야 한다."""
        st = self.state
        d = st.delivery
        committed = [rs.round for rs in st.rounds if rs.committed and rs.round < r]
        final = self.load_scan(st.final_scan)
        return bool(d is not None and (d.build_ok or d.build_tolerated) and committed and d.round == max(committed) and final is not None
                    and final.complete and final.zip_sha256 == d.sha256 and self.paths.delivery_zip.is_file()
                    and sha256_file(self.paths.delivery_zip) == d.sha256)

    def discard_candidate(self, r: int) -> None:
        """라운드 ``r``의 수정본을 버린다.
        정책이 discard이거나, 버전 문자열 밖의 변경이 있거나, 의존성 결과가 계획과 다를 때 호출한다.
        이전 라운드에서 빌드, 확정, 재검사까지 마친 결과 ZIP이 있으면 그대로 둔다. 없으면 결과 ZIP을 지운다."""
        if self.verified_earlier(r):
            self.journal({"event": "earlier_delivery_kept", "round": r, "delivery_round": self.state.delivery.round})
            return
        self.discard_delivery()

    # -- candidate completeness marker
    def _ready_path(self, r: int) -> Path:
        return self.paths.round_dir(r) / CANDIDATE_READY

    def mark_candidate(self, r: int) -> None:
        """라운드 ``r``의 수정본이 복사와 적용을 모두 마쳤다는 표시를 남긴다.
        표시에는 적용한 제안 id 목록과 ``expected.json``의 sha256이 들어간다.

        Written after copy + apply (and the text-only check) of round `r`'s candidate and after `applied/` and
        `expected.json` were stored (`_write_expected`): `{round, applied, expected}` where `expected` is the sha256 of
        `rounds/<r>/expected.json`. The `expected` key is the proof that the applied files are stored completely; a
        marker without it (written by an earlier version) does not vouch for the candidate."""
        data: dict[str, Any] = {"round": r, "applied": list(self.round_state(r).applied)}
        exp = self.paths.round_dir(r) / EXPECTED_FILE
        if exp.is_file():
            data["expected"] = sha256_file(exp)
        write_json_atomic(self._ready_path(r), data)

    def unmark_candidate(self, r: int) -> None:
        """수정본을 지우거나 다시 만들기 전에 완료 표시를 지운다."""
        try:
            self._ready_path(r).unlink()
        except FileNotFoundError:
            pass

    def vouch_problem(self, r: int) -> str:
        """라운드 ``r``의 수정본을 빌드나 전달에 쓸 수 없는 이유를 반환한다. 빈 문자열이면 써도 된다.
        제안을 적용하다가 파드가 끝나면 수정본이 반만 만들어져 있을 수 있다. 재개한 실행이 그것을 가려낸다.
        이유가 있으면 빌드 단계는 적용 단계로 돌아가 ``accepted/``에서 수정본을 다시 만들게 한다.

        "" when the candidate exists, its completeness marker names exactly the state's `applied` of round `r`, and the
        marker carries the sha256 of `rounds/<r>/expected.json`, which names the same round and `applied` and lists
        `applied_files` that all exist under `rounds/<r>/applied/`. Else the reason (`WHY_*`), journaled as `why`."""
        data = read_json(self._ready_path(r))
        applied = list(self.round_state(r).applied)
        if not isinstance(data, dict):
            return WHY_NO_MARKER
        if data.get("applied") != applied:
            return WHY_OTHER_APPLIED
        if not self.paths.candidate(r).is_dir():
            return WHY_NO_CANDIDATE
        exp = self.paths.round_dir(r) / EXPECTED_FILE
        want = data.get("expected")
        if not isinstance(want, str) or not want or not exp.is_file() or sha256_file(exp) != want:
            return WHY_NO_PROOF
        rec = read_json(exp)
        if (not isinstance(rec, dict) or rec.get("round") != r or rec.get("applied") != applied
                or _rows(rec) is None):
            # 실행 비트가 없는 표(배포되지 않은 이전 코드가 쓴 것)도 증명으로 보지 않고 다시 적용한다
            return WHY_NO_PROOF
        ad = _applied_dir(self, r)
        if any(not (ad / str(x)).is_file() for x in rec.get("applied_files") or []):
            return WHY_NO_PROOF
        return ""

    def candidate_vouched(self, r: int) -> bool:
        """라운드 ``r``의 수정본을 빌드나 전달에 쓸 수 있는지 확인한다. ``vouch_problem``이 빈 문자열이면 True다."""
        return not self.vouch_problem(r)

    def deliver_failed_candidate(self, r: int) -> str | None:
        """빌드에 실패한 라운드 ``r``의 수정본을 결과 ZIP으로 만든다. 정책이 include일 때 호출한다.
        accepted/는 바꾸지 않는다.
        - 이전 라운드에서 검증한 결과 ZIP은 ``delivery/result-r<k>-verified.zip``으로 복사해 두고 그 경로를 반환한다
        - 검증한 ZIP이 없으면 빈 문자열을 반환한다
        - 수정본 완료 표시가 없으면 아무것도 만들지 않고 None을 반환한다

        The delivery gets build_ok=False, scanned=False.
        None (nothing frozen, nothing moved) when the state does not vouch for the candidate (`candidate_vouched`).
        The candidate is synchronised with its expected bytes right before it is frozen (`_sync_candidate`, recorded
        in `build_changed`); a path that cannot be put back raises `CandidateNotRestored` before anything is moved.
        The ZIP is written through `install_delivery` (frozen under a temporary name first, the verified ZIP COPIED
        aside only after that); a freeze that fails raises `DeliveryNotWritten` with the previous delivery intact."""
        st, p = self.state, self.paths
        if not self.candidate_vouched(r):
            self.journal({"event": "candidate_not_vouched", "round": r})
            return None
        # 마지막 빌드 뒤에 Maven이 또 실행됐을 수 있다. 내보내기 직전에 기대하는 바이트로 다시 맞춘다.
        # 맞추지 못하면 CandidateNotRestored를 던진다. 이전 라운드의 결과 ZIP은 그대로 남는다
        _sync_candidate(self, r, p.candidate(r))
        earlier = st.delivery if self.verified_earlier(r) else None
        # 이 라운드의 실패한 수정본을 이미 결과 ZIP으로 두고 상태를 저장한 뒤 끝났던 노드에 다시 들어온 경우다
        again = (earlier is None and st.delivery is not None and st.delivery.round == r and not st.delivery.build_ok
                 and not st.delivery.build_tolerated)
        self.kept_unconfirmed = bool(earlier is not None and earlier.build_tolerated and not earlier.build_ok)
        # 새 ZIP을 임시 이름으로 다 쓴 뒤에만 검증한 ZIP을 복사해 두고 result.zip을 바꾼다. 쓰지 못하면 이전 결과가 그대로 남는다
        kept = self.install_delivery(
            lambda out: self.c.intake.freeze_delivery(p.candidate(r), out, r, self.paths_list), r,
            build_ok=False, keep_verified=earlier is not None)
        if earlier is not None:
            self.journal({"event": "verified_delivery_kept", "round": r, "delivery_round": earlier.round, "file": kept,
                          "sha256": earlier.sha256})
        elif again:
            # 앞선 진입이 복사해 둔 검증한 ZIP을 그대로 알린다
            vz = find_verified_zip(p)
            m = re.fullmatch(r"result-r([0-9]{1,4})-verified\.zip", vz.name) if vz is not None else None
            if m is not None and int(m.group(1)) < r:
                kept = self.rel(vz)
                info = read_json(vz.with_suffix(".json"))
                self.kept_unconfirmed = bool(isinstance(info, dict) and info.get("build_tolerated")
                                             and not info.get("build_ok"))
        self.journal({"event": "failed_candidate_delivered", "round": r, "sha256": st.delivery.sha256})
        return kept

    # -- writing result.zip (one durable order for every delivery)
    def delivery_left(self) -> str:
        """결과 ZIP을 쓰지 못했을 때 지금 남아 있는 결과를 알리는 영어 문장을 만든다."""
        d = self.state.delivery
        if d is not None and self.paths.delivery_zip.is_file():
            return DELIVERY_LEFT_KEPT.format(k=d.round)
        return DELIVERY_LEFT_NONE

    def install_delivery(self, make: Callable[[Path], DeliveryInfo], r: int, *, build_ok: bool = True,
                         build_tolerated: bool = False, keep_verified: bool = False,
                         after: Callable[[DeliveryInfo], None] | None = None) -> str:
        """새 결과 ZIP을 임시 이름(``delivery/.result.next.zip``)으로 다 만든 뒤 result.zip과 바꾼다.
        그다음 ``delivery.json``과 state에 기록한다.
        - 만들지 못하면 이전 결과는 그대로 두고 ``DeliveryNotWritten``을 던진다
        - ``keep_verified``면 이전에 검증한 ZIP을 ``result-r<k>-verified.zip``으로 복사해 두고 그 경로를 반환한다

        The durable order (each step atomic; `recover_delivery` repairs a kill between them on the next entry):
        1. `make(delivery/.result.next.zip)` freezes the new ZIP under a temporary name;
        2. `delivery/.result.next.json` = `{delivery: <new info>, verified: <kept path or "">}` (the swap is pending);
        3. with `keep_verified`, the current result.zip is COPIED to `result-r<k>-verified.zip` (+ `.json`);
        4. `os.replace(.result.next.zip, result.zip)`;
        5. `state.delivery` = the new info and `after(info)` (the caller's other fields that describe the new ZIP,
        e.g. the no-change delivery's `final_scan`), so the state saved next is complete for the node's re-entry;
        6. `delivery.json` = the new info; 7. the state saved; 8. `.result.next.json` removed.
        An exception in steps 1–4 removes what this call made and raises `DeliveryNotWritten` (the previous delivery,
        its `delivery.json` and `state.delivery` untouched); a `ScanSourceChanged` from `make` is cleaned up the same
        way and raised as it is (`zip_hash_mismatch`). Once the replace happened the swap is rolled FORWARD: every
        later step is tried; when `delivery.json` or the state cannot be written the marker stays (so
        `recover_delivery` completes the records on the next entry) and `DeliveryRecordNotWritten` is raised, with
        `state.delivery` already the new ZIP. Returns the kept verified ZIP's path or "".

        Re-entry (v2.1z-bo): the state saved in step 7 is a mid-node save; every caller sets what its node's re-entry
        needs before it (the node functions' docstrings and INTERFACES "v2.1z-bo" list what a kill right after it
        does)."""
        st, p = self.state, self.paths
        folder = p.delivery_zip.parent
        nz, nj = folder / NEXT_ZIP, folder / NEXT_JSON
        made: list[Path] = []
        kept = ""
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for f in (nz, nj):
                _unlink_quiet(f)
            made.append(nz)
            info = make(nz)
            info.path = self.rel(p.delivery_zip)
            info.build_ok, info.build_tolerated, info.scanned = bool(build_ok), bool(build_tolerated), False
            d = st.delivery if keep_verified else None
            vz = verified_zip_path(p, d.round) if d is not None else None
            kept = self.rel(vz) if vz is not None else ""
            # 바꾸는 중이라는 기록을 검증한 ZIP 복사 전에 남긴다. 여기서 끝나도 다음 진입 때 복사본까지 정리된다
            made.append(nj)
            write_json_atomic(nj, {"delivery": info.to_dict(), "verified": kept})
            if d is not None and vz is not None:
                made += [vz, vz.with_suffix(".json")]
                _copy_atomic(p.delivery_zip, vz)
                vinfo = DeliveryInfo.from_dict(d.to_dict())
                vinfo.path, vinfo.scanned = kept, True
                write_json_atomic(vz.with_suffix(".json"), vinfo.to_dict())
            fsops.replace(nz, p.delivery_zip)
        except ScanSourceChanged:
            # 검사용 ZIP과 다른 바이트를 결과 ZIP으로 두지 않는다. 쓰기 실패가 아니므로 그대로 던진다(zip_hash_mismatch)
            for f in reversed(made):
                _unlink_quiet(f)
            raise
        except Exception as e:  # noqa: BLE001 - 어떤 이유로든 새 ZIP을 쓰지 못하면 이전 결과를 그대로 둔다
            for f in reversed(made):
                _unlink_quiet(f)
            err = DeliveryNotWritten(r, e, self.delivery_left(), self.paths.root)
            log.error("remediation round %s: %s", r, err)
            self.journal({"event": "delivery_not_written", "round": r, "error": type(e).__name__,
                          "kept_round": st.delivery.round if st.delivery is not None else None})
            raise err from e
        # result.zip을 바꾼 뒤에는 되돌리지 않는다. state가 새 ZIP을 가리키도록 남은 기록을 모두 시도한다.
        # 기록을 쓰지 못하면 표시 파일을 남긴다. 다음 진입 때 recover_delivery가 마저 맞춘다
        st.delivery = info
        if after is not None:
            after(info)
        failed: list[tuple[str, BaseException]] = []
        try:
            write_json_atomic(p.delivery_json, st.delivery.to_dict())
        except Exception as e:  # noqa: BLE001 - 디스크가 가득 차도 state는 저장해 본다
            failed.append((self.rel(p.delivery_json), e))
        try:
            self.save()
        except Exception as e:  # noqa: BLE001 - 저장하지 못하면 다음 진입 때 표시 파일로 맞춘다
            failed.append((self.rel(p.state), e))
        if failed:
            err = DeliveryRecordNotWritten(r, failed, self.paths.root)
            log.error("remediation round %s: %s", r, err)
            self.journal({"event": "delivery_record_not_written", "round": r, "records": [f[0] for f in failed],
                          "error": type(failed[0][1]).__name__})
            raise err
        try:
            _unlink_quiet(nj)
        except OSError:
            log.warning("remediation round %s: the result ZIP swap marker was not removed; the next entry removes it", r)
        return kept

    def mark_scanned(self) -> None:
        """재검사가 완료됐고 검사한 ZIP이 지금 결과 ZIP과 같으면(sha256) ``delivery.scanned``를 켠다. 아니면 끈다."""
        d = self.state.delivery
        if d is None:
            return
        final = self.load_scan(self.state.final_scan)
        d.scanned = bool((d.build_ok or d.build_tolerated) and final is not None and final.complete
                         and final.zip_sha256 == d.sha256)

    # -- data helpers
    def load_scan(self, rel: str) -> ScanResult | None:
        """저장한 검사 결과를 읽어 반환한다. 경로가 비었거나 읽을 수 없으면 None을 반환한다.
        ``remediation.file_components``가 count면 파일 목록을 다 읽지 못한 검사를 미완료로 본다.

        A stored scan through `ivas.count_view` with the current `remediation.file_components`."""
        if not rel:
            return None
        data = read_json(self.paths.root / rel)
        if not isinstance(data, dict):
            return None
        from .ivas import count_view
        return count_view(ScanResult.from_dict(data), self.file_mode)

    def load_plan(self, n: int) -> RoundPlan | None:
        data = read_json(self.paths.plan(n))
        return RoundPlan.from_dict(data) if isinstance(data, dict) else None

    def round_state(self, n: int) -> RoundState:
        for rs in self.state.rounds:
            if rs.round == n:
                return rs
        rs = RoundState(round=n)
        self.state.rounds.append(rs)
        self.state.rounds.sort(key=lambda r: r.round)
        return rs

    def before_tree(self, n: int) -> Path:
        """라운드 n에서 비교 기준이 되는 이전 빌드 폴더를 반환한다.
        그 전에 확정된 마지막 수정본이다. 없으면 조치 전 빌드에 쓴 폴더다."""
        committed = [rs.round for rs in self.state.rounds if rs.committed and rs.round < n]
        return self.paths.candidate(max(committed)) if committed else self.baseline_tree

    def all_plans(self) -> list[RoundPlan]:
        out = []
        for rs in self.state.rounds:
            p = self.load_plan(rs.round)
            if p is not None:
                out.append(p)
        return out

    def fill_counts(self) -> None:
        """``state.counts``를 채운다. 취약점 수는 검사 결과의 행에서 센다.
        남은 항목 수는 직접 확인 항목과 사내 항목의 행에서 센다.

        What each count counts:
        - `baseline_findings` / `final_findings`: actionable rows of the baseline / final scan (IVAS findings, not
          inventory items), so a finding whose library was split into an in-house item and a project item is one row;
          `*_ignored`: the rows of an `ignore_actions` code; `*_file_findings` (only under
          `remediation.file_components: report`): the file-component rows, listed in the report and counted nowhere else;
          left out for a scan whose file lists were not read (no rows), which `file_lists_unread` counts instead.
        - `fixed`: baseline actionable findings (kind, CVE id, identifier compared case-insensitively) absent from the
          complete final scan: a finding still reported for any module is not fixed, whichever part was changed.
        - `residual`: residual ROWS in the state (one per g:a, version, reason after `_merge_residuals`); a library split
          into an in-house part and a project part left for review is two rows, one per section.
        - `residual_inhouse`: the `inhouse_artifact` rows among them (one per in-house item).
        - `proposals` / `proposals_applied`: proposals of every round and the applied ones; a variant override is its
          own proposal.
        - `*_libraries` (`libcount.counts`): the same libraries the report counts, one group each; only with a
          complete baseline scan."""
        st = self.state
        base = self.load_scan(st.baseline_scan)
        final = self.load_scan(st.final_scan)
        plans = self.all_plans()
        props = [p for pl in plans for p in pl.proposals]
        applied = {pid for rs in st.rounds for pid in rs.applied}
        counts: dict[str, int] = {
            "rounds": len(st.rounds),
            "residual": len(st.residuals),
            "proposals": len(props),
            "proposals_applied": len(applied),
            # 사내 아티팩트 담당자가 처리해야 할 항목 수다. 보고서가 담당자 연락 안내와 함께 보여 준다
            "residual_inhouse": sum(1 for x in st.residuals if x.reason == R_INHOUSE_ARTIFACT),
        }
        # *_findings는 조치 대상만 센다. ignore_actions 코드의 항목은 *_ignored로 따로 센다
        # report 모드의 파일 컴포넌트는 *_file_findings로 따로 센다
        report_files = files_reported(self.file_mode)
        # 파일 목록을 끝까지 읽지 못한 검사는 0건으로 세지 않고 file_lists_unread로 따로 센다
        unread = 0
        base_act: list[Any] = []
        if base is not None and base.complete:
            base_act, base_ign = self.split(base)
            counts["baseline_findings"] = len(base_act)
            counts["baseline_ignored"] = len(base_ign)
            if report_files:
                unread += not base.file_complete
                if base.file_complete or self.files(base):
                    counts["baseline_file_findings"] = len(self.files(base))
        if final is not None and final.complete:
            final_act, final_ign = self.split(final)
            counts["final_findings"] = len(final_act)
            counts["final_ignored"] = len(final_ign)
            if report_files and st.final_scan != st.baseline_scan:
                unread += not final.file_complete
            if report_files and (final.file_complete or self.files(final)):
                counts["final_file_findings"] = len(self.files(final))
            if base is not None and base.complete:
                def k(f: Any) -> str:
                    # IVAS가 같은 라이브러리를 다른 대소문자로 보고해도 같은 취약점으로 센다. 보고서와 같은 키를 쓴다
                    return finding_key(f.kind, f.id, f.identifier)
                left = {k(f) for f in final_act}
                counts["fixed"] = len({k(f) for f in base_act} - left)
        if unread:
            counts["file_lists_unread"] = unread
        if base is not None and base.complete:
            # 화면과 이관 보고서가 라이브러리 수로 보여 줄 수 있도록 보고서와 같은 규칙으로 센다
            from . import libcount
            by_id = {x.id: x for x in props}
            committed = [by_id[pid] for rs in st.rounds if rs.committed for pid in rs.applied if pid in by_id]
            final_act = self.split(final)[0] if final is not None and final.complete else None
            counts.update(libcount.counts(libcount.split(base_act, final_act, committed, st.residuals)))
        st.counts = counts

    # -- file components (remediation.file_components)
    @property
    def file_mode(self) -> str:
        """``remediation.file_components`` 값을 반환한다. 이전 설정 객체에 없으면 report다."""
        return str(getattr(self.rcfg, "file_components", "report") or "report")

    def files(self, scan: ScanResult) -> list[Any]:
        """검사 결과에서 파일 컴포넌트 항목(라이브러리가 아니라 파일에 대해 나온 항목)을 골라 반환한다.
        report 모드에서 보고서에만 싣고 성공 판단에는 넣지 않는다.
        count 모드면 이 항목도 라이브러리처럼 조치 대상으로 세므로 빈 목록이다.
        report 모드의 빈 목록은 항목이 없거나 파일 검사가 끝나지 않았다는 뜻이다. ``file_complete``로 구분한다."""
        return split_files(list(scan.findings), self.file_mode)[1]

    # -- action codes (remediation.ignore_actions)
    @property
    def ignored_codes(self) -> frozenset[str]:
        from .ivas import ignore_set
        return ignore_set(getattr(self.rcfg, "ignore_actions", None))

    def split(self, scan: ScanResult) -> tuple[list[Any], list[Any]]:
        """검사 결과를 (조치 대상, 제외 항목)으로 나눈다.
        제외 항목은 ``ignore_actions`` 코드의 항목이다. 보고서에는 남지만 계획과 남은 취약점 수에는 들어가지 않는다.
        모르는 코드나 빈 코드는 조치 대상으로 보고 저널에 한 번만 남긴다.

        Under `remediation.file_components: report` the file findings are in neither list (`files`)."""
        from .ivas import split_findings, unknown_actions
        rest, _files = split_files(list(scan.findings), self.file_mode)
        act, ign = split_findings(rest, self.ignored_codes)
        new = [c for c in unknown_actions(rest) if c not in self._unknown_noted]
        if new:
            self._unknown_noted.update(new)
            log.info("IVAS action codes outside the known table treated as actionable: %s", ", ".join(new))
            self.journal({"event": "ivas_action_unknown", "codes": new, "label": scan.label})
        return act, ign

    # -- the original ZIP as the delivery (nothing changed)
    def deliver_original(self) -> None:
        """바꾼 것이 없을 때 조치 전에 검사한 ZIP을 그대로 결과 ZIP으로 둔다. 재검사 결과는 조치 전 검사 결과를 쓴다.
        빌드 산출물을 뺀 업로드면 ``original/scan-source.zip``을, 아니면 원본 ZIP을 쓴다.

        The no-change delivery (round 0) is the bytes the baseline scan uploaded (`scan_source`): the upload itself when
        the intake left nothing out (byte for byte as before), else `original/scan-source.zip`. Written through
        `install_delivery`, which sets `final_scan` (= the baseline scan) and `delivery.scanned` before its mid-node
        state save (v2.1z-bo): a kill right after that save re-enters the node with a state that already says what the
        uninterrupted node would have left (the callers skip `deliver_original` when a delivery exists). A
        `ScanSourceChanged` raised by the copy reaches the node as it is (`zip_hash_mismatch`)."""
        st, p = self.state, self.paths
        src, sha = self.scan_source()

        def copy(out: Path) -> DeliveryInfo:
            _copy_atomic(src, out)
            got = sha256_file(out)
            if got != sha:
                raise ScanSourceChanged(SCAN_SOURCE_CHANGED)
            return DeliveryInfo(path=self.rel(p.delivery_zip), sha256=got, size=out.stat().st_size,
                                files=st.intake.files if st.intake else 0,
                                tree_hash=st.intake.tree_hash if st.intake else "", round=0)
        def scanned(_info: DeliveryInfo) -> None:
            # 결과 ZIP이 조치 전에 검사한 ZIP과 같은 바이트다. 그 sha256을 빠짐없이 검사했으면 scanned로 본다.
            # install_delivery가 state를 저장하기 전에 채운다. 노드 도중에 끝나도 다시 들어온 노드가 이어서 판단한다
            st.final_scan = st.baseline_scan
            self.mark_scanned()
        # 원본도 빌드되지 않았으면 빌드로 확인한 결과 ZIP이 아니다
        tolerated = self.baseline_failed_tolerated
        self.install_delivery(copy, 0, build_ok=not tolerated, build_tolerated=tolerated, after=scanned)

    # -- what the baseline scan uploads (and a no-change delivery is)
    def _scanned_original_before(self) -> bool:
        """이전 버전이 시작한 실행이 조치 전 검사에 원본 ZIP을 이미 올렸거나 올리는 중인지 확인한다."""
        st = self.state
        sha = st.intake.zip_sha256 if st.intake else ""
        if not sha:
            return False
        if st.pending_upload.get(BASELINE_LABEL) == sha:
            return True
        rec = st.pending_receipt.get(BASELINE_LABEL)
        if isinstance(rec, dict) and rec.get("zip_sha256") == sha:
            return True
        data = read_json(self.paths.root / st.baseline_scan) if st.baseline_scan else None
        return isinstance(data, dict) and data.get("zip_sha256") == sha

    def scan_source(self) -> tuple[Path, str]:
        """조치 전 검사에 올리고, 바꾼 것이 없을 때 결과 ZIP으로 쓰는 ZIP의 경로와 sha256을 반환한다.
        빌드 산출물을 뺀 업로드면 accepted/로 ``original/scan-source.zip``을 만들어 쓴다.
        처음 만든 sha256은 state에 기록한다. 다시 만든 ZIP의 sha256이 다르면 ``ScanSourceChanged``를 던진다.

        `(original/source.zip, intake.zip_sha256)` when `intake.build_output_files == 0` (today's bytes) or when a run
        started by an earlier version already sent the original to the baseline scan (`_scanned_original_before`: its
        recorded upload / receipt / scan names the original's sha256 and no scan-source sha was recorded). Otherwise
        `original/scan-source.zip` = `intake.freeze_delivery(accepted/, …, 0, manifest paths)`, deterministic: without a
        recorded `state.scan_source_sha256` it is (re)made and its sha256 recorded and saved; with one, the file is used
        when it has that sha256, else made again, and a different sha256 raises `ScanSourceChanged`."""
        st, p = self.state, self.paths
        orig = (p.original_zip, st.intake.zip_sha256 if st.intake else "")
        if st.intake is None or not st.intake.build_output_files:
            return orig
        if not st.scan_source_sha256 and self._scanned_original_before():
            return orig
        out = p.scan_source
        want = st.scan_source_sha256
        if want and out.is_file() and sha256_file(out) == want:
            return out, want
        info = self.c.intake.freeze_delivery(p.accepted, out, 0, self.paths_list)
        if want and info.sha256 != want:
            log.error("remediation %s: %s", st.id, SCAN_SOURCE_CHANGED)
            raise ScanSourceChanged(SCAN_SOURCE_CHANGED)
        if not want:
            st.scan_source_sha256 = info.sha256
            self.save()
            self.journal({"event": "scan_source_made", "sha256": info.sha256, "files": info.files,
                          "left_out": st.intake.build_output_files})
            log.info("remediation %s: the scan source ZIP leaves the upload's %d build output file(s) out (%s)", st.id,
                     st.intake.build_output_files, info.sha256)
        return out, info.sha256

    # -- one IVAS scan with the upload-safety rules
    def scan(self, node: str, label: str, zip_path: Path, sha: str, project_name: str) -> ScanResult | None:
        """IVAS 검사를 한 번 실행하고 결과를 반환한다. 확인 대기로 멈췄으면 None을 반환한다.
        - 업로드 전에 ``pending_upload``, 접수 정보를 받으면 ``pending_receipt``를 저장한다. 검사가 끝나면 둘 다 지운다
        - 접수 정보가 있으면 다시 올리지 않고 그 분석을 이어서 조회한다
        - 결과를 모르는 업로드가 있으면 ``AWAITING_CONFIRMATION``으로 멈춘다

        Order of the records: pending_upload -> pending_receipt -> cleared."""
        st = self.state
        receipt: UploadReceipt | None = None
        if label in st.pending_receipt:
            receipt = UploadReceipt.from_dict(st.pending_receipt[label])
            self.journal({"event": "scan_resume", "label": label, "analysis": receipt.analysis_id})
        elif label in st.pending_upload:
            # 이전 업로드의 결과를 모른다. IVAS에 같은 ZIP이 두 번 들어가지 않도록 자동으로 다시 올리지 않는다
            self.halt(AWAITING_CONFIRMATION, R_UPLOAD_UNCERTAIN, node,
                      f"the upload of scan '{label}' was sent but its result is unknown; check IVAS and confirm before resuming")
            self.journal({"event": "upload_uncertain", "label": label})
            return None
        else:
            st.pending_upload[label] = sha
            self.save()

        def on_receipt(r: UploadReceipt) -> None:
            st.pending_receipt[label] = r.to_dict()
            st.pending_upload.pop(label, None)
            self.save()
            self.journal({"event": "scan_receipt", "label": label, "analysis": r.analysis_id})

        try:
            res = self.c.scan(self.c.ivas, zip_path, sha, label, project_name, receipt=receipt, on_receipt=on_receipt,
                              stop=self.stop, journal=self.journal)
        except IvasUploadUncertain as e:
            st.pending_upload[label] = sha
            self.halt(AWAITING_CONFIRMATION, R_UPLOAD_UNCERTAIN, node,
                      scrub_message(f"the upload of scan '{label}' has an unknown result: {e}", self.paths.root))
            self.journal({"event": "upload_uncertain", "label": label})
            return None

        if not res.complete and R_STOP_REQUESTED in res.incomplete_reasons:
            # 원격 분석은 IVAS에서 계속 진행된다. 접수 정보를 남겨서 재개할 때 다시 올리지 않고 이어서 조회한다
            if res.receipt is not None:
                st.pending_receipt[label] = res.receipt.to_dict()
                st.pending_upload.pop(label, None)
            elif label not in st.pending_receipt:
                st.pending_upload.pop(label, None)      # 접수 정보도 불확실 예외도 없으면 올리기 전에 멈춘 경우다
            msg = (f"stop requested during scan '{label}'; the remote IVAS analysis keeps running and resume continues "
                   "polling it without uploading again") if label in st.pending_receipt else \
                f"stop requested before scan '{label}' uploaded anything"
            self.halt(STOPPED, R_STOP_REQUESTED, node, msg)
            self.journal({"event": "scan_stopped", "label": label})
            return None

        st.pending_upload.pop(label, None)
        st.pending_receipt.pop(label, None)
        write_json_atomic(self.paths.scan(label), res.to_dict())
        self.journal({"event": "scan_done", "label": label, "complete": res.complete, "findings": len(res.findings),
                      "incomplete_reasons": list(res.incomplete_reasons)})
        files = self.files(res)
        if files or not res.file_complete:
            # 파일 컴포넌트는 보고서에만 싣는다. 몇 건이고 무엇을 읽지 못했는지 남긴다
            self.journal({"event": "file_findings_reported", "label": label, "findings": len(files),
                          "unread": sum(1 for f in files if f.files_unread), "file_complete": res.file_complete})
        from .ivas import count_view
        # 저장한 파일은 그대로 두고, 이 실행의 판단은 지금 설정으로 본 결과로 한다
        return count_view(res, self.file_mode)


# ---------------------------------------------------------------------------- nodes
def _baseline_build(h: _Holder) -> str | None:
    """첫 단계. 아무것도 고치지 않은 프로젝트를 빌드해 조치 전에도 빌드되는지 확인한다.
    먼저 Maven 준비 상태와 거부해야 할 pom이 있는지 본다. 올린 그대로의 JDK로 실패하면 서버 JDK로 한 번 더 빌드한다.
    빌드가 통과하면 조치 전 검사로 넘어간다. 실패하면 조치를 끝낸다.
    이관에서 이미 실패를 받아들인 실행이면 오류 수를 기록하고 계속한다. 시간 초과처럼 결론이 없는 빌드는 받아들이지 않는다."""
    st, c = h.state, h.c
    problems = list(c.maven.readiness())
    if problems:
        return h.finish(FAILED, R_NOT_READY, "; ".join(scrub_message(p) for p in problems))
    accepted_project = h.project(h.paths.accepted)
    # 빌드 대상을 알면 넘긴다. 빌드가 읽지 않는 pom은 읽지 못해도 막지 않는다
    from sbmig.loop.callee import takes_keyword
    targets = list(getattr(st, "build_targets", None) or [])
    bkw = {"targets": targets} if targets and takes_keyword(c.intake.check_boundary, "targets") else {}
    st.boundary = list(c.intake.check_boundary(accepted_project, h.cfg, list(c.maven.allowed_hosts()), **bkw))
    refused = [b for b in st.boundary if b.action == "refuse"]
    if refused:
        # 읽을 수 없는 pom은 화면에서도 이유가 보이도록 경로 뒤에 이유를 붙인다
        return h.finish(FAILED, R_BOUNDARY_REFUSED,
                        "; ".join(f"{b.code}: {b.path}" + (f": {b.detail}" if b.code == "unparsable_pom" and b.detail
                                                           else "") for b in refused))
    # 따로 복사한 폴더에서 빌드한다. accepted/에 target/이 생기면 결과 ZIP의 파일 목록이 원본과 달라진다
    tree = h.baseline_tree
    _safe_rmtree(tree)
    c.intake.copy_tree(h.paths.accepted, tree, h.paths_list)
    jdk = st.jdk if _jdk_usable(st.jdk) else None
    if jdk is not None and jdk.source == "server" and any(a.get("source") == "asis" for a in jdk.tried):
        # 올린 그대로의 JDK로 한 빌드는 이미 끝까지 실행되어 실패했다. 서버 JDK 시도만 한다(그 로그는 다시 쓰지 않는다)
        outcome = _baseline_on_server_jdk(h, tree, fresh=False)
    else:
        outcome = h.build_outcome(c.maven.package(h.project(tree), h.paths.baseline_log, h.stop, **h.target_kw),
                                  h.paths.baseline_log)
        st.baseline_build = outcome
        if not outcome.ok and jdk is not None and jdk.home and not h.stop():
            if not _has_verdict(outcome):
                # 시간 초과처럼 Maven의 결론 없이 끝난 빌드는 JDK 탓이 아니다. 다른 JDK로 다시 빌드하지 않는다
                return _asis_without_verdict(h, outcome, tree)
            # 올린 그대로의 JDK에서 실패했다. 서버 JDK로 한 번만 더 빌드한다(수준을 선언하지 않은 Java 17 프로젝트도 있다)
            _record_asis_attempt(h, outcome, tree)
            outcome = _baseline_on_server_jdk(h, tree, fresh=True)
    st.baseline_build = outcome
    if not outcome.ok:
        if h.stop():
            h.halt(STOPPED, R_STOP_REQUESTED, "baseline_build", "stop requested during the baseline build")
            return None
        if st.baseline_tolerated and outcome.exit_code is not None and not outcome.timed_out:
            # 취약점 검사는 오픈소스 라이브러리를 보므로 빌드 오류가 있어도 이어 간다. 시간 초과나 실행 실패는 비교할 로그가 없어서 뺀다
            from . import maven as maven_mod
            errors = maven_mod.build_errors(_read_log(h, outcome), h.project(tree))
            h.journal({"event": "remediation_baseline_failed", "tolerated": True, "errors": errors,
                       "log": outcome.log, "exit_code": outcome.exit_code})
            log.warning("remediation %s: the baseline build failed (%d error(s), %s); going on with the scan because "
                        "the failure is tolerated for this run", st.id, errors, outcome.log)
            return "baseline_scan"
        if jdk is not None and jdk.fell_back:
            return h.finish(FAILED, R_BASELINE_BUILD_FAILED, _both_jdks_failed(jdk, _timeout_seconds(h) / 60.0))
        return h.finish(FAILED, R_BASELINE_BUILD_FAILED, outcome.summary)
    return "baseline_scan"


def _jdk_usable(jdk: Any) -> bool:
    """state에 저장된 JDK 기록을 읽을 수 있으면 True를 반환한다. 없거나 모양이 다르면 False다."""
    from .jdk import record_problem
    return jdk is not None and not record_problem(jdk)


def _has_verdict(outcome: Any) -> bool:
    """빌드가 Maven의 결론(성공이나 실패)으로 끝났으면 True를 반환한다. 시간 초과나 실행하지 못한 빌드는 False다."""
    return not outcome.timed_out and outcome.exit_code is not None


# 올린 그대로의 JDK로 한 조치 전 빌드가 시간 안에 끝나지 않았을 때 상태 메시지의 첫 문장(i18n 규칙 baseline_jdk_timeout)
BASELINE_TIMED_OUT = "the baseline build with Java {m} did not finish within {n}"
# 서버 JDK로 한 두 번째 시도가 시간 안에 끝나지 않았을 때 상태 메시지의 첫 문장(i18n 규칙 baseline_jdk_failed_then_timeout)
FAILED_THEN_TIMED_OUT = "the baseline build failed on Java {a}, and the build on Java {s} did not finish within {n}"


def minutes_text(minutes: float) -> str:
    """제한 시간을 영어로 쓴다. 1이면 "1 minute", 그 밖에는 "N minutes"다."""
    n = f"{minutes:g}"
    return f"{n} minute" if n == "1" else f"{n} minutes"


def _timeout_seconds(h: _Holder) -> float:
    """빌드 한 번의 제한 시간(초)을 반환한다. 시간 초과로 끝난 빌드를 설명하는 문장에 쓴다."""
    return float(getattr(h.cfg.remediation, "build_timeout_minutes", 0) or 0) * 60.0


def _asis_without_verdict(h: _Holder, outcome: Any, tree: Path) -> str | None:
    """올린 그대로의 JDK로 한 조치 전 빌드가 결론 없이 끝났을 때 시도 하나를 기록하고 FAILED로 끝낸다.
    시간 초과면 그 JDK와 제한 시간을 상태 메시지에 넣는다. 다른 JDK로 다시 빌드하지 않는다.

    Same status and reason as a timed-out baseline without the setting (`baseline_build_failed`, the build summary
    in the message); the attempt's error is `timed out after N s`, else the first error line of the build."""
    st, jdk = h.state, h.state.jdk
    secs = _timeout_seconds(h)
    err = f"timed out after {secs:.0f} s" if outcome.timed_out else _attempt_error(h, outcome, tree)
    jdk.tried = [{"major": jdk.major, "source": "asis", "ok": False, "ended": False, "error": err, "log": outcome.log}]
    h.journal({"event": "remediation_jdk_no_verdict", "major": jdk.major, "timed_out": bool(outcome.timed_out),
               "error": err, "log": outcome.log})
    log.warning("remediation %s: the baseline build on Java %s ended without a result from Maven (%s); the other JDK "
                "is not tried", st.id, jdk.major, err)
    if outcome.timed_out:
        head = BASELINE_TIMED_OUT.format(m=jdk.major, n=minutes_text(secs / 60.0))
        return h.finish(FAILED, R_BASELINE_BUILD_FAILED, " | ".join(x for x in (head, outcome.summary) if x))
    return h.finish(FAILED, R_BASELINE_BUILD_FAILED, outcome.summary)


def _attempt_error(h: _Holder, outcome: Any, tree: Path) -> str:
    """끝까지 실행된 빌드 시도의 첫 오류 한 줄을 반환한다. 로그 파일의 첫 컴파일 오류가 먼저다."""
    from .jdk import first_error
    return first_error(h.paths.root / str(outcome.log or ""), h.project(tree), outcome.summary,
                       known_roots=_server_roots(h))


def _server_roots(h: _Holder) -> list[str]:
    """오류 줄에서 가릴 서버 폴더 목록을 반환한다. 로컬 저장소, settings 파일의 폴더, JDK 폴더, 실행 폴더다.
    홈 폴더는 ``jdk.mask_paths``가 늘 더한다."""
    b = getattr(h.cfg, "build", None)
    out = [getattr(b, "local_repo", None), getattr(b, "java_home", None), getattr(b, "asis_java_home", None)]
    settings = getattr(b, "settings_file", None)
    if settings:
        out.append(str(Path(str(settings)).expanduser().parent))
    jdk = h.state.jdk
    if jdk is not None and isinstance(getattr(jdk, "home", None), str):
        out.append(jdk.home)
    out += [str(h.paths.root), str(h.paths.root.parent)]
    return [str(x) for x in out if x]


def _record_asis_attempt(h: _Holder, first: Any, tree: Path) -> None:
    """끝까지 실행되어 실패한 올린 그대로의 JDK 빌드를 기록하고 이후 모든 Maven 호출을 서버 JDK로 바꾼다.
    바꾼 상태를 바로 저장한다. 그 뒤에 끝나도 재개는 서버 JDK로만 빌드한다."""
    from .jdk import SETTING
    st, jdk = h.state, h.state.jdk
    asis_major, server = jdk.major, jdk.server_major
    err = _attempt_error(h, first, tree)
    jdk.tried = [{"major": asis_major, "source": "asis", "ok": False, "ended": True, "error": err, "log": first.log}]
    jdk.home, jdk.source, jdk.major = "", "server", server
    jdk.why = f"the baseline build failed on Java {asis_major} of {SETTING}; tried once more on the server's JDK"
    h.apply_jdk()
    h.save()
    h.journal({"event": "remediation_jdk_fallback", "from_major": asis_major, "to_major": server,
               "setting": SETTING, "error": err, "log": first.log})
    log.warning("remediation %s: the baseline build failed on Java %s (%s): %s; building once more on the server's "
                "Java %s", st.id, asis_major, SETTING, err, server)


def _baseline_on_server_jdk(h: _Holder, tree: Path, *, fresh: bool) -> Any:
    """조치 전 빌드를 서버 JDK로 실행하고 그 결과를 반환한다. 로그는 ``baseline/build-jdk<N>.log``다.
    빌드가 끝까지 실행되었을 때만(통과든 실패든) ``state.jdk.tried``에 기록한다. 중지로 끝나면 기록하지 않는다.

    `fresh=False` = a resume after the as-is attempt was recorded: the copy made by the node is used as it is.
    A stop before or during this build leaves the attempt "not built"; the resume builds it."""
    st, c, jdk = h.state, h.c, h.state.jdk
    server = jdk.server_major
    if fresh:
        # 첫 빌드가 남긴 결과물이 섞이지 않게 복사본을 새로 만든다
        _safe_rmtree(tree)
        c.intake.copy_tree(h.paths.accepted, tree, h.paths_list)
    log_path = h.paths.baseline_log.with_name(f"build-jdk{server}.log")
    outcome = h.build_outcome(c.maven.package(h.project(tree), log_path, h.stop, **h.target_kw), log_path)
    if h.stop() and not outcome.ok:
        return outcome
    jdk.tried = [a for a in jdk.tried if a.get("source") != "server"]
    ended = _has_verdict(outcome)
    err = ("" if outcome.ok else _attempt_error(h, outcome, tree) if ended
           else f"timed out after {_timeout_seconds(h):.0f} s" if outcome.timed_out else _attempt_error(h, outcome, tree))
    jdk.tried.append({"major": server, "source": "server", "ok": bool(outcome.ok), "ended": ended, "error": err,
                      "log": outcome.log})
    h.journal({"event": "remediation_jdk_fallback_done", "major": server, "ok": bool(outcome.ok), "ended": ended,
               **({} if outcome.ok else {"error": jdk.tried[-1]["error"]})})
    if outcome.ok:
        log.info("remediation %s: the baseline build passed on the server's Java %s; the run goes on with it",
                 st.id, server)
    return outcome


# 두 JDK 모두에서 조치 전 빌드가 실패했을 때 상태 메시지의 첫 문장(i18n 규칙 baseline_both_jdks)
BOTH_JDKS_FAILED = "the baseline build failed on both JDKs (Java {a}, then Java {s})"


def _both_jdks_failed(jdk: Any, minutes: float = 0.0) -> str:
    """두 JDK로 해 본 조치 전 빌드의 상태 메시지를 만든다. JDK마다 첫 오류를 붙인다. 설정 이름은 넣지 않는다.
    두 번째 시도가 결론 없이 끝났으면(시간 초과) "실패"가 아니라 "제한 시간 안에 끝나지 않음"으로 쓴다."""
    a, s = jdk.tried[0], jdk.tried[-1]
    if s.get("ended", True) is False:
        head = FAILED_THEN_TIMED_OUT.format(a=a.get("major"), s=s.get("major"), n=minutes_text(minutes))
    else:
        head = BOTH_JDKS_FAILED.format(a=a.get("major"), s=s.get("major"))
    return " | ".join([head, f"Java {a.get('major')}: {a.get('error') or '-'}",
                       f"Java {s.get('major')}: {s.get('error') or '-'}"])


def _read_log(h: _Holder, outcome: Any) -> str:
    """빌드 결과에 기록된 로그 파일을 읽는다. 빌드 오류를 세거나 조치 전 빌드와 비교할 때 쓴다.
    로그가 없거나 읽지 못하면 빈 문자열이고, 호출하는 쪽은 로그에서 알아낼 것이 없는 것으로 본다."""
    try:
        p = h.paths.root / str(outcome.log or "")
        return p.read_text(encoding="utf-8", errors="replace") if outcome.log and p.is_file() else ""
    except OSError:
        return ""


def _baseline_scan(h: _Holder) -> str | None:
    """조치 전 프로젝트를 취약점 점검 시스템에 올려 검사한다. 이 결과로 무엇을 조치할지 정한다.
    같은 파일을 이미 끝까지 검사했으면 다시 올리지 않고 저장한 결과를 쓴다.
    조치할 항목이 있으면 인벤토리 단계로 간다. 없으면 원본을 그대로 결과 ZIP으로 정하고 평가 단계로 간다.
    검사가 끝나지 않았으면 0건으로 보지 않고 미완료로 끝낸다. 검사한 파일이 올린 파일과 다르면 실패로 끝낸다."""
    st, p = h.state, h.paths
    # 업로드에서 빌드 산출물을 뺐으면 accepted/를 묶은 검사용 ZIP을, 아니면 원본 ZIP을 올린다
    zip_path, sha = h.scan_source()
    is_original = zip_path == p.original_zip
    # 올리기 전에 원본이 접수 때와 같은 바이트인지 확인한다. 검사용 ZIP은 scan_source가 sha256으로 이미 확인했다.
    # 접수 정보로 이어서 조회할 때는 이미 올린 뒤라서 확인하지 않는다
    if is_original and BASELINE_LABEL not in st.pending_receipt and sha256_file(p.original_zip) != sha:
        return h.finish(FAILED, R_ZIP_HASH_MISMATCH, "the original ZIP no longer has the sha256 recorded at intake")
    what = "the original ZIP" if is_original else "the scan source ZIP"
    name = ivas_project_name(h, BASELINE_LABEL)
    stored = _stored_baseline(h, sha)
    if stored is not None:
        # 이 노드가 같은 바이트를 이미 끝까지 검사하고 저장했다(노드 도중에 상태를 저장한 뒤 끝난 경우). 다시 올리지 않는다
        h.journal({"event": "baseline_scan_reused", "sha256": sha})
        log.info("remediation %s: the stored baseline scan of the same bytes is used; nothing is uploaded again", st.id)
        res = stored
    else:
        res = h.scan("baseline_scan", BASELINE_LABEL, zip_path, sha, name)
    if res is None:
        return None
    st.baseline_scan = h.rel(p.scan(BASELINE_LABEL))
    if R_ZIP_HASH_MISMATCH in res.incomplete_reasons:
        return h.finish(FAILED, R_ZIP_HASH_MISMATCH, f"IVAS analysed bytes whose sha256 differs from {what}")
    if not res.complete:
        # 끝나지 않은 검사를 0건으로 보지 않는다. 계획도 만들지 않는다
        return h.finish(INCOMPLETE, R_SCAN_INCOMPLETE, "baseline scan incomplete: " + ", ".join(res.incomplete_reasons))
    if res.zip_sha256 != sha:
        return h.finish(FAILED, R_ZIP_HASH_MISMATCH, "IVAS scanned a ZIP whose sha256 differs from "
                        + ("the original" if is_original else "the scan source ZIP"))
    actionable, _ignored = h.split(res)
    if not actionable:
        # 조치 대상이 없다(0건이거나 모두 ignore_actions 코드). 바꿀 것이 없으니 원본을 그대로 전달한다
        h.deliver_original()
        return "evaluate"
    st.round = max(st.round, 1)
    return "inventory"


def _stored_baseline(h: _Holder, sha: str) -> ScanResult | None:
    """같은 sha256을 끝까지 검사해 저장한 조치 전 검사 결과가 있으면 반환한다. 업로드나 접수가 남아 있으면 None이다.

    v2.1z-bo: `baseline_scan` never uploads again when the state names the stored baseline scan, no upload or
    receipt is pending for it, and that scan is complete with the sha256 about to be uploaded. That is the state a
    mid-node save leaves when the node delivered the original (nothing to fix) and the pod died before the node end."""
    st = h.state
    if (not st.baseline_scan or st.baseline_scan != h.rel(h.paths.scan(BASELINE_LABEL))
            or BASELINE_LABEL in st.pending_upload or BASELINE_LABEL in st.pending_receipt):
        return None
    res = h.load_scan(st.baseline_scan)
    if res is None or not res.complete or res.zip_sha256 != sha:
        return None
    return res


def _inventory(h: _Holder) -> str | None:
    """취약한 라이브러리마다 어느 pom의 무엇이 그 버전을 정하는지 알아낸다. 라운드의 첫 단계다.
    Maven이 해석한 의존성과 최신 점검 결과를 맞춰 ``inventory.json``에 쓰고 계획 단계로 간다.
    의존성 해석이나 점검 결과가 온전하지 않으면 추측하지 않고 미완료로 끝낸다."""
    st, c, p = h.state, h.c, h.paths
    r = max(st.round, 1)
    st.round = r
    rd = p.round_dir(r)
    rd.mkdir(parents=True, exist_ok=True)
    before = c.maven.resolve(h.project(h.before_tree(r)), rd / "work-before", **h.target_kw)
    write_json_atomic(rd / "before.json", before.to_dict())
    if not before.complete:
        return h.finish(INCOMPLETE, R_MANUAL_REVIEW, "Maven resolution incomplete: " + "; ".join(before.notes))
    scan = h.load_scan(st.final_scan or st.baseline_scan)
    if scan is None or not scan.complete:
        # 읽을 수 없거나 끝나지 않은 검사를 0건으로 보지 않는다. 빈 목록으로 계획하지 않는다
        return h.finish(INCOMPLETE, R_SCAN_INCOMPLETE, "the scan this round plans from is missing or incomplete")
    # ignore_actions 코드(기본값 없음, 예: PC 패치 완료, IG 조치 예외)의 항목은 인벤토리와 계획에 넘기지 않는다
    findings, _ignored = h.split(scan)
    inv = c.inventory(h.project(p.accepted), findings, before, inhouse=inhouse_keys(h.cfg))
    write_json_atomic(rd / "inventory.json", inv.to_dict())
    if not inv.complete:
        return h.finish(INCOMPLETE, R_MANUAL_REVIEW, "inventory incomplete: " + "; ".join(inv.notes))
    h.round_state(r)
    return "plan"


def _current_policy_hash(h: _Holder) -> str:
    """현재 서버 정책의 해시를 반환한다. 계획을 다시 만들지 않고도 기존 계획이 낡았는지 판단할 때 쓴다.
    계획 함수에 ``policy_hash(cfg)``가 있으면 그 값이다. 없거나 실패하면 state에 저장된 값을 반환한다."""
    fn = getattr(h.c.plan, "policy_hash", None)
    if callable(fn):
        try:
            return str(fn(h.cfg) or "")
        except Exception:  # noqa: BLE001 - 해시를 구하지 못하면 state에 저장된 값을 쓴다
            log.debug("policy hash of the plan function unavailable", exc_info=True)
    return h.state.policy_hash


def _residual_key(x: Residual) -> tuple[str, str, str, str]:
    """조치하지 못한 항목이 같은 것인지 비교하는 키를 만든다. 키가 같은 항목은 보고서에 한 번만 나오도록 합친다."""
    # 규칙 3b로 되돌린 항목은 같은 되돌림끼리만 합친다. 다른 항목과 합치면 그 표시와 문장을 잃는다
    return (ga_key(x.ga), version_key(x.version), x.reason, str((x.facts or {}).get("put_back", "")))


def _merge_residuals(st: RemediationState, residuals: list[Residual]) -> None:
    """이번 라운드에서 조치하지 못한 항목을 state에 합친다. (g:a, 버전, 사유)마다 한 항목으로 둔다.
    g:a와 버전은 대소문자를 구분하지 않는다. 이미 있는 항목이면 모듈, 사내 아티팩트, 모듈별 출처를 합친다.
    경로와 IVAS 표기는 비어 있을 때만 채운다.

    Sources are unioned by (module, variant)."""
    by_key = {_residual_key(x): x for x in st.residuals}
    for x in residuals:
        key = _residual_key(x)
        old = by_key.get(key)
        if old is None:
            by_key[key] = x
            st.residuals.append(x)
            continue
        old.modules = sorted(set(old.modules or []) | set(x.modules or []))
        old.inhouse = sorted(set(old.inhouse or []) | set(x.inhouse or []))
        if not old.via and x.via:
            old.via = list(x.via)
        have = {(s.module, s.variant) for s in old.sources or []}
        extra = [s for s in x.sources or [] if (s.module, s.variant) not in have]
        if extra:
            old.sources = sorted([*(old.sources or []), *extra], key=lambda s: (s.module, s.variant))
        if not old.reported_version and x.reported_version:
            old.reported_version = x.reported_version


def _ineffective_key(p: Proposal) -> tuple[str, ...]:
    """효과가 없어 뺀 override 제안을 planner의 ``rejected`` 키로 바꾼다. 키는 (g:a, 목표 버전, 변종, pom)이다.
    같은 실행에서는 그 pom에 같은 제안을 다시 하지 않는다.

    Applies to proposals whose decision is `D_INEFFECTIVE`."""
    from .apply import override_variant
    pom = next((e.pom for e in p.edits if e.op == "insert"), "")
    return (p.ga, p.to_version, override_variant(p), pom)


def _inventory_items(h: _Holder, r: int) -> dict[tuple[str, str], Any]:
    """라운드의 인벤토리 항목을 (g:a, 버전) 비교 키로 찾을 수 있게 dict로 반환한다.
    적용하지 못하거나 되돌린 제안을 조치하지 못한 항목으로 남길 때 출처와 모듈을 여기서 가져온다.
    인벤토리 파일이 없으면 빈 dict이고, 그 항목은 제안에 있는 정보만으로 만든다."""
    data = read_json(h.paths.round_dir(r) / "inventory.json")
    if not isinstance(data, dict):
        return {}
    inv = Inventory.from_dict(data)
    out: dict[tuple[str, str], Any] = {}
    for it in inv.items:
        out.setdefault((ga_key(it.ga), version_key(it.version)), it)
    return out


def _plan(h: _Holder) -> str | None:
    """인벤토리를 보고 어떤 라이브러리를 어느 버전으로 올릴지 정해 ``plan.json``에 쓴다.
    재개한 실행이고 소스와 정책이 그대로면 이미 만든 계획을 다시 쓴다.
    앞에서 효과가 없었거나 빌드를 깨뜨려 되돌린 제안은 다시 제안하지 않는다.
    적용할 제안이 있으면 적용 단계로, 없으면 평가 단계로 간다."""
    st, c, p = h.state, h.c, h.paths
    r = st.round
    rs = h.round_state(r)
    tree_hash = c.intake.tree_hash(p.accepted, h.paths_list)
    current = _current_policy_hash(h)
    policy_changed = bool(current and current != st.policy_hash)
    if policy_changed:
        # 서버 정책이 바뀌었으면 이 라운드의 계획을 지금 정책으로 다시 만든다
        h.journal({"event": "policy_changed", "round": r})
        st.policy_hash = current
    existing = h.load_plan(r)
    reuse = (existing is not None and existing.source_tree_hash == tree_hash and existing.policy_hash == st.policy_hash
             and all(x.source_tree_hash == tree_hash and x.policy_hash == st.policy_hash for x in existing.proposals))
    if reuse:
        plan = existing
        h.journal({"event": "plan_reused", "round": r, "proposals": len(plan.proposals)})
    else:
        rejected = {_ineffective_key(x) for k in range(1, r) if (pl := h.load_plan(k)) is not None
                    for x in pl.proposals if x.decision == D_INEFFECTIVE}
        # 힌트 없이 고른 버전이 앞 라운드에서 빌드를 깨뜨렸으면 이 실행에서는 다시 제안하지 않는다
        rejected |= {(planner_taken_back(), x.ga, x.to_version) for k in range(1, r)
                     if (pl := h.load_plan(k)) is not None for x in pl.proposals if x.decision == D_TAKEN_BACK}
        if existing is not None:
            # 소스 해시나 정책 해시가 달라진 낡은 계획이다. 기록으로만 남기고 새로 만든다
            rejected |= {_ineffective_key(x) for x in existing.proposals if x.decision == D_INEFFECTIVE}
            stale = p.round_dir(r) / "plan.stale.json"
            write_json_atomic(stale, existing.to_dict())
            h.journal({"event": "plan_stale", "round": r})
        inv_data = read_json(p.round_dir(r) / "inventory.json")
        inv = Inventory.from_dict(inv_data) if isinstance(inv_data, dict) else Inventory(complete=False)
        plan = c.plan(h.project(p.accepted), inv, h.cfg, c.versions, round=r, source_tree_hash=tree_hash,
                      rejected=rejected)
        if not st.policy_hash and plan.policy_hash:
            st.policy_hash = plan.policy_hash
        elif plan.policy_hash != st.policy_hash:
            log.warning("planner policy hash %s differs from the run's %s", plan.policy_hash[:12], st.policy_hash[:12])
            h.journal({"event": "policy_hash_differs", "round": r})
        _not_again(h, r, plan)
        write_json_atomic(p.plan(r), plan.to_dict())
        h.journal({"event": "plan_written", "round": r, "proposals": len(plan.proposals),
                   "residuals": len(plan.residuals)})
    rs.plan = h.rel(p.plan(r))
    _merge_residuals(st, plan.residuals)
    if not plan.to_apply():
        if st.delivery is None:
            h.deliver_original()
        return "evaluate"
    return "apply"


def _not_again(h: _Holder, r: int, plan: RoundPlan) -> None:
    """앞 라운드에서 다른 아티팩트를 남겨 되돌린 변경을 이 라운드의 계획에서 빼낸다. 같은 실행에서는 다시 하지 않는다.
    앞 라운드의 그 항목을 되돌린 제안의 id로 찾아 같은 항목을 계획에 남긴다. 찾지 못하면 지어낸 문장을 쓰지 않는다.

    A proposal of a new plan with the g:a and target (`version_key`) of an earlier round's `D_STRANDS` proposal gets
    the decision `D_STRANDS_SKIPPED` (so `to_apply` leaves it out; fix list 1, F5: it was never applied here).
    Fix list 7, M1: the earlier residuals are found by `facts.put_back` (the earlier proposal's id), not by g:a, so a
    parent / BOM raise finds the vulnerable library's residual; each becomes a plan residual that is the SAME item
    (g:a, version, modules, `via`, facts, so `_merge_residuals` folds it into the earlier one: one block, the reason
    once) with "; not proposed again in this run" on its detail. Journal `strands_artifact_not_again`; when no
    earlier residual is found it says `earlier_record: "not found"` and no residual is written."""
    earlier: dict[tuple[str, str], Proposal] = {}
    for k in range(1, r):
        pl = h.load_plan(k)
        for x in (pl.proposals if pl is not None else []):
            if x.decision == D_STRANDS:
                earlier.setdefault((ga_key(x.ga), version_key(x.to_version)), x)
    if not earlier:
        return
    for x in plan.proposals:
        first = earlier.get((ga_key(x.ga), version_key(x.to_version)))
        if first is None or x.decision != D_AUTO:
            continue
        x.decision = D_STRANDS_SKIPPED
        was = [y for y in h.state.residuals if first.id in _put_back_ids(y)]
        for y in was:
            again = Residual.from_dict(y.to_dict())
            again.detail = y.detail + "; not proposed again in this run"
            plan.residuals.append(again)
        h.journal({"event": "strands_artifact_not_again", "round": r, "proposal": x.id, "ga": x.ga,
                   "to": x.to_version, "earlier": first.id, **({} if was else {"earlier_record": "not found"})})


def _apply(h: _Holder) -> str | None:
    """프로젝트를 복사한 수정본을 새로 만들고 계획의 버전 변경을 pom에 적용한다. 원본 폴더는 건드리지 않는다.
    적용하지 못한 제안은 직접 확인할 항목으로 남긴다. 하나도 적용하지 못했으면 평가 단계로 간다.
    적용한 뒤 버전 글 말고 다른 것이 바뀌었는지 확인한다. 바뀌었으면 수정본을 버리고 실패로 끝낸다."""
    st, c, p = h.state, h.c, h.paths
    r = st.round
    rs = h.round_state(r)
    # 시도 도중에 멈춘 라운드면 계획과 상태의 표시를 먼저 맞춘다. 다시 적용할 제안은 아래에서 계획대로 적용된다
    applied0 = set(rs.applied)
    restored, changed = _reconcile_trials(h, r)
    if changed:
        h.save()
        _count_restarts(h, r, restored, restored - applied0)
    plan = h.load_plan(r)
    if plan is None:
        raise RuntimeError(f"round {r} has no plan file")
    cand = p.candidate(r)
    h.unmark_candidate(r)
    _safe_rmtree(cand)
    _safe_rmtree(_applied_dir(h, r))
    _safe_rmtree(_expected_path(h, r))
    c.intake.copy_tree(p.accepted, cand, h.paths_list)
    to_apply = plan.to_apply()
    result = c.apply.apply_proposals(h.project(cand), to_apply)
    p.patch(r).parent.mkdir(parents=True, exist_ok=True)
    p.patch(r).write_text(result.patch or "", encoding="utf-8")
    write_json_atomic(p.round_dir(r) / "apply.json", result.to_dict())
    rs.applied = list(result.applied)
    by_id = {x.id: x for x in plan.proposals}
    # 건너뛴 제안은 적용되지 않았으니 직접 확인 항목으로 남긴다. 출처와 IVAS 표기는 인벤토리 항목에서 가져온다
    items = _inventory_items(h, r) if result.skipped else {}
    skipped: list[Residual] = []
    for pid, why in sorted(result.skipped.items()):
        prop = by_id.get(pid)
        it = items.get((ga_key(prop.ga), version_key(prop.from_version))) if prop is not None else None
        skipped.append(Residual(ga=prop.ga if prop else pid, version=prop.from_version if prop else "",
                                origin="proposal", reason=R_MANUAL_REVIEW, detail=f"proposal {pid} not applied: {why}",
                                finding_ids=list(prop.finding_ids) if prop else [],
                                modules=sorted(set(prop.modules) | set(prop.also_modules)) if prop else [],
                                # 제안에 출처가 없으면(이전 버전이 만든 계획) 인벤토리 항목의 출처를 쓴다
                                sources=(list(prop.sources) if prop is not None and prop.sources
                                         else list(it.sources or []) if it is not None else []),
                                reported_version=(it.reported_version or "") if it is not None else ""))
    _merge_residuals(st, skipped)
    applied = [by_id[pid] for pid in result.applied if pid in by_id]
    if not applied:
        if st.delivery is None:
            h.deliver_original()
        return "evaluate"
    violations = list(c.apply.verify_text_only(h.project(p.accepted), h.project(cand), applied, h.project_paths))
    # verify_text_only는 프로젝트 폴더만 본다. 그 밖의 파일(``__MACOSX/`` 등)은 여기서 확인한다
    outside = h.outside_paths
    if outside and c.intake.tree_hash(p.accepted, outside) != c.intake.tree_hash(cand, outside):
        violations.append("a file outside the project folder differs from the accepted tree")
    if violations:
        rs.verify_problems = violations
        h.discard_candidate(r)
        return h.finish(FAILED, R_TEXT_ONLY_VIOLATION, "; ".join(violations[:5]))
    _write_expected(h, r, _store_applied(h, r, cand, result, applied))
    h.mark_candidate(r)
    return "build"


def _applied_proposals(h: _Holder, r: int) -> list[Proposal]:
    plan = h.load_plan(r)
    rs = h.round_state(r)
    by_id = {x.id: x for x in (plan.proposals if plan else [])}
    return [by_id[pid] for pid in rs.applied if pid in by_id]


def _commit(h: _Holder, cand: Path) -> None:
    """수정본의 manifest 파일들로 새 accepted/ 폴더를 만든다.
    accepted.new에 먼저 만든 뒤 이름을 바꿔 교체한다."""
    acc = h.paths.accepted
    new, old = acc.with_name(acc.name + ".new"), acc.with_name(acc.name + ".old")
    _safe_rmtree(new)
    _safe_rmtree(old)
    h.c.intake.copy_tree(cand, new, h.paths_list)
    fsops.replace(acc, old)
    fsops.replace(new, acc)
    _safe_rmtree(old)


def _recover_accepted(paths: RunPaths) -> None:
    """두 번의 이름 바꾸기 사이에 서버가 내려갔을 때 accepted/ 폴더를 복구한다."""
    acc = paths.accepted
    new, old = acc.with_name(acc.name + ".new"), acc.with_name(acc.name + ".old")
    if not acc.exists():
        if new.exists() and old.exists():
            fsops.replace(new, acc)            # 새 폴더는 첫 이름 바꾸기 전에 다 복사했으니 완전하다
        elif old.exists():
            fsops.replace(old, acc)
    if acc.exists():
        _safe_rmtree(new)
        _safe_rmtree(old)


def _build_failed(h: _Holder, r: int, outcome: Any) -> str | None:
    """수정본 빌드가 실패했을 때 정책(``failed_candidate``)대로 끝낸다."""
    st, p = h.state, h.paths
    rs = h.round_state(r)
    if h.stop():
        h.halt(STOPPED, R_STOP_REQUESTED, "build", f"stop requested during the round {r} candidate build")
        return None
    if getattr(h.rcfg, "failed_candidate", "include") == "include":
        # 실패한 수정본도 결과 ZIP으로 내보낸다. 성공일 수 없으니 재검사하지 않는다. accepted/와 원본 ZIP은 그대로다
        try:
            kept = h.deliver_failed_candidate(r)
        except (DeliveryNotWritten, DeliveryRecordNotWritten) as e:
            # 실패한 수정본의 ZIP을 쓰지 못했거나, result.zip을 바꾼 뒤 기록을 쓰지 못한 경우다
            return h.finish(FAILED, R_INTERNAL_ERROR, f"{e} | {outcome.summary}" if outcome.summary else str(e))
        if kept is None:
            # 완성 표시가 없는 수정본은 일부만 복사됐을 수 있다. 결과 ZIP으로 내보내지 않는다
            h.discard_candidate(r)
            return h.finish(FAILED, R_CANDIDATE_BUILD_FAILED,
                            f"{CANDIDATE_NOT_VOUCHED.format(r=r)} | {outcome.summary}")
        ids = ", ".join(rs.applied) or "-"
        msg = (f"delivery/result.zip contains the round {r} change set whose candidate build FAILED "
               f"(proposals: {ids}; build log {h.rel(p.build_log(r))}); it was not rescanned; "
               "the original is preserved as original/source.zip")
        if kept and h.kept_unconfirmed:
            # 조치 전 빌드 실패를 받아들인 실행의 이전 결과 ZIP은 재검사만 했고 빌드로 확인하지 못했다
            msg += f"; the scanned delivery of an earlier round (its build was not confirmed) is kept as {kept}"
        elif kept:
            msg += f"; the verified delivery of an earlier round is kept as {kept}"
        return h.finish(FAILED, R_CANDIDATE_BUILD_FAILED, f"{msg} | {outcome.summary}")
    # 정책이 discard면 실패한 수정본은 결과 ZIP에 넣지 않는다. 이전 라운드에서 검증한 결과 ZIP은 남는다
    h.discard_candidate(r)
    msg = outcome.summary
    if st.delivery is not None:
        msg = (f"round {r} candidate discarded; delivery/result.zip is the verified state of round "
               f"{st.delivery.round}, without the failed change | {msg}")
    return h.finish(FAILED, R_CANDIDATE_BUILD_FAILED, msg)


def _baseline_errors_only(h: _Holder, r: int, outcome: Any, cand: Path) -> bool:
    """조치 전 빌드도 실패한 실행에서 실패한 수정본 빌드의 오류를 조치 전 빌드와 비교한다.
    새 오류가 없으면 True를 반환한다.

    Only when the baseline build failed and that was tolerated (`state.baseline_tolerated`) and no stop is pending:
    `maven.compare_with_baseline` over the two logs (its docstring says what is compared and what it cannot show).
    The result goes to `RoundState.build_compare` / `build_tolerated` and the journal (`remediation_candidate_compared`).
    True = the round goes on (resolution check, commit, frozen delivery, rescan) although the build failed."""
    rs = h.round_state(r)
    rs.build_compare, rs.build_tolerated = {}, False
    if not h.baseline_failed_tolerated or h.stop():
        return False
    from . import maven as maven_mod
    bb = h.state.baseline_build
    cmp = maven_mod.compare_with_baseline(bb, _read_log(h, bb), h.project(h.baseline_tree),
                                          outcome, _read_log(h, outcome), h.project(cand))
    rs.build_compare, rs.build_tolerated = cmp, bool(cmp.get("same"))
    h.journal({"event": "remediation_candidate_compared", "round": r, "same": rs.build_tolerated,
               "baseline_errors": cmp.get("baseline_errors"), "candidate_errors": cmp.get("candidate_errors"),
               "new": list(cmp.get("new") or [])[:5], "why": cmp.get("why", "")})
    if rs.build_tolerated:
        log.info("remediation round %s: the candidate build failed with the baseline build's errors only (%s of %s); "
                 "going on without a build confirmation", r, cmp.get("candidate_errors"), cmp.get("baseline_errors"))
    return rs.build_tolerated


def _new_errors_text(cmp: dict[str, Any]) -> str:
    """수정본 빌드가 조치 전 빌드와 다르게 실패했다고 알리는 영어 문장을 만든다. 실패 메시지 앞에 붙인다.
    새 오류가 있으면 그 수와 앞의 몇 개를, 없으면 비교 결과가 다른 까닭을 쓴다.
    조치 전 빌드가 통과한 실행처럼 비교하지 않은 경우에는 빈 문자열이라 아무것도 붙지 않는다."""
    if not cmp:
        return ""
    new = list(cmp.get("new") or [])
    if new:
        return (f"the candidate build failed with {len(new)} error(s) the baseline build did not have: "
                + "; ".join(new[:3]))
    return f"the candidate build failed differently from the baseline build: {cmp.get('why') or 'not comparable'}"


def _candidate_failed(h: _Holder, r: int, outcome: Any) -> str | None:
    """수정본 빌드 실패를 정책대로 끝낸다. 조치 전 빌드와 비교한 결과가 있으면 그 문장을 메시지 앞에 붙인다."""
    nxt = _build_failed(h, r, outcome)
    extra = _new_errors_text(h.round_state(r).build_compare)
    if extra and nxt == "report":
        h.state.message = f"{extra} | {h.state.message}" if h.state.message else extra
    return nxt


def _verify(h: _Holder, r: int, cand: Path, proposals: list[Proposal]) -> list[str]:
    """수정본의 의존성을 다시 해석해서 제안대로 바뀌었는지 확인한다. 검증 결과 줄 목록을 반환한다."""
    c, p = h.c, h.paths
    after = c.maven.resolve(h.project(cand), p.round_dir(r) / "work-after", **h.target_kw)
    write_json_atomic(p.resolved(r), after.to_dict())
    packaged = list(c.maven.packaged(h.project(cand), **h.target_kw))
    before_data = read_json(p.round_dir(r) / "before.json")
    before = ResolvedModel.from_dict(before_data) if isinstance(before_data, dict) else ResolvedModel(complete=False)
    return list(c.apply.verify_resolution(proposals, before, after, packaged))


class CandidateNotRestored(Exception):
    """빌드 뒤 수정본의 manifest 경로 일부를 기대하는 바이트로 되돌리지 못했을 때 던지는 예외.

    Raised by `_sync_candidate` when `sync_tree_table` could not put every path back; `_build` turns
    it into FAILED `internal_error` (`CANDIDATE_NOT_RESTORED`) without committing or delivering the candidate."""

    def __init__(self, round: int, failed: list[tuple[str, str, str]]):
        self.round, self.failed = round, list(failed)
        first = self.failed[0] if self.failed else ("-", "Error", "")
        super().__init__(CANDIDATE_NOT_RESTORED.format(r=round, n=len(self.failed), p=first[0], t=first[1]))


def _build(h: _Holder) -> str | None:
    """수정본 빌드 노드. 빌드 뒤 수정본을 기대하는 상태로 되돌리지 못하면 FAILED로 끝낸다.
    이때 이 라운드는 확정하지도 내보내지도 않는다.

    `_build_round`, with `CandidateNotRestored` → `discard_candidate` (an earlier verified delivery stays; a frozen
    failed candidate is never made because the sync before freezing raised first) and FAILED `internal_error` with
    `CANDIDATE_NOT_RESTORED`; journal `candidate_not_restored`."""
    try:
        return _build_round(h)
    except CandidateNotRestored as e:
        r = e.round
        log.error("remediation round %s: %s", r, e)
        h.journal({"event": "candidate_not_restored", "round": r, "count": len(e.failed),
                   "paths": [f[0] for f in e.failed[:5]], "errors": [f[1] for f in e.failed[:5]]})
        h.discard_candidate(r)
        return h.finish(FAILED, R_INTERNAL_ERROR, str(e))


def _build_round(h: _Holder) -> str | None:
    """수정본을 빌드하고, 라이브러리 버전이 계획대로 바뀌었는지 확인한 뒤 이 라운드의 결과로 확정한다.
    수정본이 온전한지 알 수 없거나 되돌려 본 제안을 다시 적용해야 하면 적용 단계로 돌아가 다시 만든다.
    효과가 없던 override만 문제면 라운드에 한 번만 그것을 빼고 다시 빌드한다.
    그 밖에 계획과 다르면 수정본을 버리고 실패로 끝낸다."""
    st, c, p = h.state, h.c, h.paths
    r = st.round
    rs = h.round_state(r)
    cand = p.candidate(r)
    # 수정 루프 도중에 파드가 끝났으면 무엇을 하든 먼저 그 LLM 사용량을 기록한다
    _settle_leftover_loop(h, r)
    applied0 = set(rs.applied)
    restored, changed = _reconcile_trials(h, r)
    if restored:
        # 되돌려 보던 제안의 기록이 없다. 도움이 됐다고 보지 않고 다시 적용한 수정본을 만든다
        h.unmark_candidate(r)
        st.next_node = "apply"
        h.save()
        _count_restarts(h, r, restored, restored - applied0)
        return "apply"
    if changed:
        h.save()
    why = h.vouch_problem(r)
    if why:
        # 복사나 적용 도중에 파드가 끝났거나 이전 버전이 만든 수정본이다. 완전한지 알 수 없으니 accepted/에서 다시 만든다
        h.journal({"event": "candidate_rebuilt", "round": r, "why": why})
        log.warning("remediation round %s: the candidate is made again from accepted/ (%s)", r, why)
        return "apply"
    outcome, nxt = _run_build(h, r, cand)
    if outcome is None:
        return nxt
    applied = _applied_proposals(h, r)
    lines = _verify(h, r, cand, applied)
    rs.verify_problems = lines
    problems = [ln for ln in lines if not ln.startswith("info:")]
    if problems:
        split = getattr(c.apply, "split_ineffective", None)
        drop, other = split(applied, lines) if callable(split) else ([], problems)
        plan = h.load_plan(r)
        dropped = [x.id for x in (plan.proposals if plan else []) if x.decision == D_INEFFECTIVE]
        if drop and not other and dropped:
            # 중단 뒤 재개로 이미 한 번 빼고 다시 만든 수정본이다. 중단이 없었을 때처럼 두 번째 문제는 실패로 끝낸다
            h.discard_candidate(r)
            return h.finish(FAILED, R_RESOLUTION_MISMATCH,
                            "; ".join(problems[:5]) + f" | after removing the ineffective override entr(ies) "
                            f"{', '.join(dropped)}")
        if drop and not other:
            return _drop_ineffective(h, r, applied, drop, problems)
        h.discard_candidate(r)
        return h.finish(FAILED, R_RESOLUTION_MISMATCH, "; ".join(problems[:5]))
    return _commit_round(h, r, cand)


def _package(h: _Holder, r: int, cand: Path, log_path: Path, *, confirming: bool = False) -> Any:
    """수정본을 빌드하고 빌드 결과를 반환한다. 빌드가 지우거나 바꾼 manifest 파일은 기대하는 바이트로 되돌린다.
    빌드 결과는 되돌리기 전에 라운드에 기록한다. 되돌리기에 실패해도 빌드 결과는 남는다.

    The one place a candidate is built (first build, confirming build, the build after a dropped override): the
    build, then `_sync_candidate` (v2.1z-bk), so verify, commit and freezing always see accepted + the applied edits
    (+ the reported fix). The outcome is recorded in the round BEFORE the sync, which may raise
    `CandidateNotRestored`: a first build sets `rs.build` (and clears `build_compare`, `build_tolerated`,
    `fix_first_build`); a confirming build that passed sets `rs.build` (a failed one leaves the first build there)."""
    outcome = h.build_outcome(h.c.maven.package(h.project(cand), log_path, h.stop, **h.target_kw), log_path)
    rs = h.round_state(r)
    if not confirming:
        rs.build, rs.build_compare, rs.build_tolerated = outcome, {}, False
        rs.fix_first_build = None
    elif outcome.ok:
        rs.build = outcome
    _sync_candidate(h, r, cand)
    return outcome


APPLIED_DIR = "applied"                 # 제안을 적용한 직후의 파일 바이트를 두는 폴더(rounds/<r>/ 아래)


def _applied_dir(h: _Holder, r: int) -> Path:
    return h.paths.round_dir(r) / APPLIED_DIR


def _store_applied(h: _Holder, r: int, cand: Path, result: Any,
                   proposals: list[Proposal]) -> dict[str, tuple[int, str, bool]]:
    """제안이 고친 파일의 적용 직후 바이트를 ``rounds/<r>/applied/<경로>``에 둔다. 이름이 pom.xml이 아닌 pom도 들어간다.

    v2.1z-bk: at the end of `apply` (and of the re-apply after a dropped override) the files the proposals edited —
    `ApplyResult.changed_files` and every edit's `pom`, whatever its name — are stored with the candidate's bytes after
    apply, at their manifest path (relative to the ZIP top). The folder is made anew each time, so a remade candidate
    keeps no file of a dropped proposal. Returns `{path: (size, sha256, exec)}` of the stored files (hashed from the
    bytes already in memory, no extra read)."""
    d = _applied_dir(h, r)
    _safe_rmtree(d)
    pr = h.project_root
    prefix = "" if pr in ("", ".") else pr.rstrip("/") + "/"
    edited = set(getattr(result, "changed_files", None) or [])
    edited |= {e.pom for x in proposals for e in (x.edits or []) if getattr(e, "pom", "")}
    listed = set(h.paths_list)
    stored: dict[str, tuple[int, str, bool]] = {}
    d.mkdir(parents=True, exist_ok=True)
    for prel in sorted(edited):
        rel = prefix + str(prel).replace("\\", "/").strip("/")
        src = cand / rel
        if rel not in listed or ".." in rel.split("/") or src.is_symlink() or not src.is_file():
            continue
        dst = d / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        data = src.read_bytes()
        dst.write_bytes(data)
        exec_bit = bool(os.lstat(src).st_mode & 0o111)
        os.chmod(dst, 0o755 if exec_bit else 0o644)
        stored[rel] = (len(data), hashlib.sha256(data).hexdigest(), exec_bit)
    return stored


def _expected_path(h: _Holder, r: int) -> Path:
    return h.paths.round_dir(r) / EXPECTED_FILE


def _prefix(h: _Holder) -> str:
    pr = h.project_root
    return "" if pr in ("", ".") else pr.rstrip("/") + "/"


Row = tuple  # (크기, sha256, 실행 비트)


def _rows(data: Any) -> dict[str, Row] | None:
    """``expected.json``의 ``files``를 {경로: (크기, sha256, 실행 비트)}로 바꾼다.
    형식이 맞지 않거나 실행 비트가 없으면 None을 반환한다.

    Rows are `[size, sha256, exec]`; a table without the exec bit is not used: the candidate is applied again
    and the table rebuilt."""
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        return None
    out: dict[str, Row] = {}
    try:
        for k, v in data["files"].items():
            if not (isinstance(v, (list, tuple)) and len(v) == 3 and isinstance(v[2], bool)):
                return None
            out[str(k)] = (int(v[0]), str(v[1]), bool(v[2]))
    except (TypeError, ValueError):
        return None
    return out


def _with_rows(base: dict[str, Row], extra: dict[str, Row]) -> dict[str, Row]:
    """``base``에 ``extra``의 행을 넣는다. 실행 비트가 None인 행은 ``base``의 실행 비트를 이어받는다."""
    out = dict(base)
    for k, v in extra.items():
        exec_bit = v[2] if len(v) > 2 and v[2] is not None else (base[k][2] if k in base and len(base[k]) > 2 else False)
        out[k] = (v[0], v[1], exec_bit)
    return out


def _fix_rows(h: _Holder, fix: FixResult | None) -> dict[str, Row]:
    """수정 루프가 고친 파일(``fixloop/fixed/``)의 (크기, sha256, None)을 manifest 경로별로 반환한다.
    덮어써도 수정본 파일의 권한은 그대로다. 그래서 실행 비트는 None으로 두고 ``_with_rows``에서 원래 행의 값을 쓴다."""
    if fix is None or not fix.fixed or not fix.changed or not fix.fixed_dir:
        return {}
    root = h.paths.root / fix.fixed_dir
    out: dict[str, Row] = {}
    for x in fix.changed:
        f = root / str(x).strip("/")
        if f.is_file() and not f.is_symlink():
            out[_prefix(h) + str(x).strip("/")] = (f.stat().st_size, sha256_file(f), None)
    return out


def _accepted_table(h: _Holder, r: int) -> dict[str, Row]:
    """accepted/의 파일 표(manifest 경로별 크기, sha256, 실행 비트)를 만든다. 가능하면 accepted/를 다시 읽지 않는다.

    Candidates, each accepted only when its `intake.table_hash` equals the round plan's `source_tree_hash` (the tree
    hash `_plan` computed from accepted/ with its one walk of the round): the expected table of the last committed
    round (`rounds/<k>/expected.json` with that round's fixed files substituted, since a round commits its synced
    candidate), then `original/manifest.json` (size + sha256 of the upload; the exec bit then comes from an lstat of
    each accepted/ file, no read). When neither matches (a round committed by an earlier version, or a table without
    the exec bit), accepted/ is hashed once (`intake.file_table`)."""
    from .intake import file_table, table_hash
    paths = h.paths_list
    plan = h.load_plan(r)
    want = plan.source_tree_hash if plan is not None else ""
    tries: list[tuple[str, dict[str, Row]]] = []
    committed = [x for x in h.state.rounds if x.committed and x.round < r]
    if committed:
        last = max(committed, key=lambda x: x.round)
        rows = _rows(read_json(_expected_path(h, last.round)))
        if rows is not None:
            tries.append((f"round {last.round}", _with_rows(rows, _fix_rows(h, last.fix))))
    man = read_json(h.paths.manifest)
    if isinstance(man, dict) and isinstance(man.get("entries"), list):
        rows = {}
        for e in man["entries"]:
            if isinstance(e, dict) and "path" in e and "size" in e and "sha256" in e:
                rows[str(e["path"])] = (int(e["size"]), str(e["sha256"]), None)
        tries.append(("manifest", rows))
    listed = set(paths)
    for name, rows in tries:
        if want and table_hash(rows, paths) == want:
            log.debug("remediation round %s: the expected table starts from the %s table", r, name)
            out: dict[str, Row] = {}
            for k, v in rows.items():
                if k not in listed:
                    continue
                exec_bit = v[2]
                if exec_bit is None:
                    # manifest에는 실행 비트가 없다. accepted/의 권한만 읽고 내용은 읽지 않는다
                    try:
                        exec_bit = bool(os.lstat(h.paths.accepted / k).st_mode & 0o111)
                    except OSError:
                        exec_bit = False
                out[k] = (v[0], v[1], exec_bit)
            return out
    log.info("remediation round %s: no recorded table matches accepted/; hashing it once", r)
    return file_table(h.paths.accepted, paths)


def _write_expected(h: _Holder, r: int, stored: dict[str, Row]) -> None:
    """라운드 ``r``의 기대 값 표와 적용한 파일 목록을 ``expected.json``에 기록한다.
    표는 manifest 경로별 크기, sha256, 실행 비트다.

    `rounds/<r>/expected.json` = `{schema: 2, round, applied, applied_files, files: {path: [size, sha256, exec]}}`: accepted/
    (`_accepted_table`) with the files stored under `applied/` substituted. Written after `applied/` and before
    `mark_candidate`, whose marker carries this file's sha256: together they are the proof that the candidate's
    applied files are stored completely."""
    rs = h.round_state(r)
    files = _with_rows(_accepted_table(h, r), stored)
    write_json_atomic(_expected_path(h, r), {
        "schema": 2, "round": r, "applied": list(rs.applied), "applied_files": sorted(stored),
        "files": {k: [v[0], v[1], bool(v[2])] for k, v in sorted(files.items())}})


def _expected_table(h: _Holder, r: int, *, with_fix: bool = True) -> dict[str, Row] | None:
    """라운드 ``r``의 기대 값 표(크기, sha256, 실행 비트)를 반환한다. 표가 없으면 None을 반환한다.
    ``with_fix``면 수정 루프가 고친 파일의 값으로 바꿔 넣는다."""
    rows = _rows(read_json(_expected_path(h, r)))
    if rows is None:
        return None
    if with_fix:
        rows = _with_rows(rows, _fix_rows(h, h.round_state(r).fix))
    return rows


def _expected(h: _Holder, r: int, *, with_fix: bool = True) -> Callable[[str], Path]:
    """manifest 경로를 받아 수정본이 가져야 할 바이트가 든 파일의 경로를 반환하는 함수를 만든다.

    Lookup order: `fixloop/fixed/<path>` when the path is in `rs.fix.changed` of a fixed fix (and `with_fix`);
    else `rounds/<r>/applied/<path>` when stored (the `applied_files` of `expected.json`, or a walk of
    `applied/` without it); else `accepted/<path>`."""
    rs = h.round_state(r)
    acc, ad = h.paths.accepted, _applied_dir(h, r)
    prefix = _prefix(h)
    fixed: dict[str, Path] = {}
    fix = rs.fix
    if with_fix and fix is not None and fix.fixed and fix.changed and fix.fixed_dir:
        root = h.paths.root / fix.fixed_dir
        fixed = {prefix + str(x).strip("/"): root / str(x).strip("/") for x in fix.changed}
    applied: set[str] = set()
    rec = read_json(_expected_path(h, r))
    if isinstance(rec, dict) and isinstance(rec.get("applied_files"), list):
        applied = {str(x) for x in rec["applied_files"]}
    elif ad.is_dir():
        for dirpath, _dirs, files in os.walk(ad):
            base = Path(dirpath).relative_to(ad).as_posix()
            applied |= {f if base == "." else f"{base}/{f}" for f in files}

    def expected(rel: str) -> Path:
        if rel in fixed:
            return fixed[rel]
        return ad / rel if rel in applied else acc / rel
    return expected


def _sync_candidate(h: _Holder, r: int, cand: Path, *, with_fix: bool = True,
                    record: bool = True) -> tuple[list[str], list[str]]:
    """수정본의 manifest 파일을 기대하는 바이트로 맞추고 (없던 경로, 바뀐 경로)를 반환한다.
    ``record``면 되돌린 경로를 빌드가 바꾼 파일로 기록한다. 되돌리지 못한 경로가 있으면 ``CandidateNotRestored``를 던진다.

    With `rounds/<r>/expected.json` (always there for a vouched candidate): `intake.sync_tree_table` against that
    table (+ the fix's files), so each candidate file is read at most once and an expected file is opened only for a
    path that differs; a missing or unreadable table (never the case for a vouched candidate: every caller builds or
    freezes only after `vouch_problem` or `_write_expected`) counts as a path that could not be put back. A missing
    path is restored, a differing path overwritten. With `record` (after a build, before committing, before freezing
    a failed candidate) the paths go into `RoundState.build_changed` (sorted union) and the journal gets `build_side_changes` (`round`, `missing`,
    `changed` counts, the first 5 changed `paths`; `missing_paths` too) and, for restored files,
    `manifest_files_restored`. Every path is tried; when any could not be put back the paths that were are still
    recorded, the journal gets `candidate_sync_failed` (`round`, `count`, `paths` = first 5, `errors` = their error
    types) and `CandidateNotRestored` is raised: the round must neither commit nor deliver this candidate."""
    from .intake import SyncFailed
    rs = h.round_state(r)
    failed: list[tuple[str, str, str]] = []
    table = _expected_table(h, r, with_fix=with_fix)
    try:
        if table is None:
            # 완성 표시가 있는 수정본에는 표가 늘 있다. 표가 없으면 맞췄다고 할 수 없으니 되돌리지 못한 것으로 본다
            raise FileNotFoundError(f"the expected table of round {r} is missing")
        missing, changed = h.c.intake.sync_tree_table(cand, _expected(h, r, with_fix=with_fix), table,
                                                      h.paths_list)
        missing, changed = list(missing or []), list(changed or [])
    except SyncFailed as e:
        missing, changed, failed = list(e.missing), list(e.changed), list(e.failed)
    except Exception as e:  # noqa: BLE001 - 어느 경로에서 멈췄는지 모르는 실패도 되돌리지 못한 것으로 본다
        missing, changed, failed = [], [], [("-", type(e).__name__, "")]
    if record and (missing or changed):
        rs.build_changed = sorted(set(rs.build_changed) | set(missing) | set(changed))
        log.warning("remediation round %s: the build removed %d and changed %d file(s) of the upload; they were put "
                    "back as the remediation left them (%s)", r, len(missing), len(changed),
                    ", ".join([*changed, *missing][:5]))
        h.journal({"event": "build_side_changes", "round": r, "missing": len(missing), "changed": len(changed),
                   "paths": changed[:5], "missing_paths": missing[:5]})
        if missing:
            h.journal({"event": "manifest_files_restored", "round": r, "count": len(missing), "paths": missing[:5]})
    if failed:
        log.error("remediation round %s: %d path(s) of the candidate could not be put back (%s)", r, len(failed),
                  ", ".join(f"{f[0]}: {f[1]}" for f in failed[:5]))
        h.journal({"event": "candidate_sync_failed", "round": r, "count": len(failed),
                   "paths": [f[0] for f in failed[:5]], "errors": [f[1] for f in failed[:5]]})
        raise CandidateNotRestored(r, failed)
    return missing, changed


def _run_build(h: _Holder, r: int, cand: Path, *, first_log: Path | None = None) -> tuple[Any | None, str | None]:
    """수정본을 빌드한다. 실패하면 빌드 오류 수정 루프와 확인 빌드까지 실행한다.
    힌트 없이 고른 버전이 있으면 그 버전을 둔 채 수정 루프를 먼저 실행하고, 고치지 못하면 그 버전을 되돌린다.
    라운드를 이어 가면 (빌드 결과, None)을, 여기서 끝내면 (None, 다음 노드)를 반환한다.

    `_build` re-entry rules (v2.1z-bj): `rs.fix` is never cleared here. A recorded fixed result → overlay
    (idempotent) and the confirming build (`_confirm_fix`); a recorded loop that ran and did not fix → the
    build runs and, when it fails, the loop is not run again; a recorded loop that never started (stop / time)
    is forgotten and may start now; a recorded loop that ran and ended `stop requested` is not a verdict: it
    is moved to `rs.fix_discarded` (reason kept, usage still counted; journal `remediation_fix_discarded`) and
    the loop may run again (`time budget used up` and every other not-fixed reason stay final); no record →
    first build, the loop when `_fix_wanted`, confirming build. A leftover `fixloop/` of a killed loop is
    settled first (`_settle_leftover_loop`), whatever happens next.

    Only a loop that did not start because of a stop or the time budget is forgotten (a folder setup that
    failed stays the round's verdict, as in the uninterrupted run). A round whose last discarded fix ended the
    round (`FixResult.ended_round`: a fix the loop had just returned that could not be applied) does not run
    the loop again at the node's entry (a kill right after the discard's state save re-enters here; the
    uninterrupted run ended the round as not fixed). The calls right after a stored fix of an earlier entry
    was found not usable on this one discard it with `ended_round` False, so the loop may run again.

    Versions chosen without a patched version (`_no_hint_applied`, contract `docs/INTERFACES.md` "v2.1z-dl").
    With `remediation.no_hint_fix_loop` on, a failed first build with such versions applied runs the loop on the
    whole candidate first (when `_fix_wanted`); fixed and confirmed → the round goes on with every proposal
    (journal `no_hint_kept_by_fix` per such proposal); any other end with those versions still applied → the
    loop's result is set aside (`_set_aside_first_loop`: `rs.fix_discarded`, `R_FIX_TAKEN_BACK`, folder
    `fixloop-before-take-back/`), the versions are taken back (`_take_back_no_hint`, `after_fix_loop`) and built
    once; still failing → the loop may run once more on the candidate without them, then the rules above. Loop
    not possible → taken back at once. Switch off → taken back at once, journal without `after_fix_loop`
    (the order before the switch existed). A stop pending after the first loop → `_fix_not_applied` (STOPPED).
    Re-entry rows of this order (each one ends as the run without the kill would):
    - killed during the first loop → the leftover `fixloop/` is settled as interrupted (`fix_discarded`); the
      entry builds, fails and runs the loop again (as for any interrupted loop);
    - after `rs.fix` of the first loop is saved, not fixed → build, fails → set aside, take back;
    - after a first loop that did not start is saved (not started for time; such a result is not forgotten while
      those versions are applied) → build, fails → take back. A loop that did not start is never set aside:
      `rs.fix` is cleared in memory and saved by the take-back's own save, so the round's `fix` / `fix_discarded`
      are those of the switch-off order; a stop that halts before that save leaves no record either, as there;
    - after `rs.fix` is saved fixed → `_confirm_fix(fresh=False, take_back=True)`: passes → kept; fails →
      set aside, take back;
    - after a failed confirming build is saved (`error: confirming build failed`) → build, fails → set aside;
    - after the set-aside save, before the take-back's save (`_set_aside_pending`) → build, fails → take back
      without a loop (the folder is renamed if the kill came before that);
    - after the take-back's save (`next_node=apply`, the versions out of `rs.applied`) → `apply` makes the
      candidate again and this node runs as for a round without such versions; once the plan records the
      take-back, the node's first build writes `build-without-newest.log` (`_first_build_log`), so the log of the
      build that failed with those versions stays. `first_log` overrides it (`_drop_ineffective`: `build.log`).

    The first loop gets `first_loop_seconds` (the time the order without it could not have used)."""
    rs = h.round_state(r)
    _settle_leftover_loop(h, r)
    fix = rs.fix
    guesses = bool(_no_hint_applied(h, r))
    loop_first = guesses and _no_hint_loop_first(h)
    if fix is not None and not fix.fixed and not fix.attempted and fix.reason in (R_FIX_STOP, R_FIX_TIME) \
            and not (loop_first and fix.reason == R_FIX_TIME):
        rs.fix = fix = None
    if fix is not None and fix.attempted and not fix.fixed and fix.reason == R_FIX_STOP:
        # 중지 요청으로 멈춘 루프는 결과로 보지 않는다. 버린 결과로 옮기고 다시 실행할 수 있게 한다. 사용량은 계속 센다
        rs.fix_discarded = [*rs.fix_discarded, FixResult.from_dict(fix.to_dict())]
        rs.fix = fix = None
        h.save()
        h.journal({"event": "remediation_fix_discarded", "round": r, "reason": R_FIX_STOP, "changed": 0})
        log.info("remediation round %s: the build fix loop stopped on request earlier; it may run again", r)
    unusable = fix is None and bool(rs.fix_discarded) and rs.fix_discarded[-1].ended_round
    take = False
    if fix is not None and fix.fixed:
        if not loop_first:
            return _confirm_fix(h, r, cand, fresh=False)
        outcome, nxt = _confirm_fix(h, r, cand, fresh=False, take_back=True)
        if nxt != TAKE_BACK:
            return _kept_by_fix(h, r, outcome, nxt)
        take, outcome = True, rs.build
    else:
        outcome = _package(h, r, cand, first_log or _first_build_log(h, r))
        if outcome.ok or _baseline_errors_only(h, r, outcome, cand):
            _settle_trial(h, r)
            return outcome, None
        if _stranded(h, r, cand, outcome) or _trial_ids(h, r) or _book(h, r)["open"]:
            # 다른 아티팩트를 남긴 버전은 소스를 고쳐도 소용이 없다. 수정 루프와 힌트 없이 고른 버전의 되돌리기보다 먼저 되돌린다
            ended, outcome = _strand_passes(h, r, cand, outcome)
            if outcome is None:
                return None, ended
            if outcome.ok or h.round_state(r).build_tolerated:
                return outcome, None
            guesses = bool(_no_hint_applied(h, r))
            loop_first = guesses and _no_hint_loop_first(h)
        if guesses and not loop_first:
            # 수정 루프를 먼저 실행하지 않는 설정이다. 고른 버전을 바로 되돌린다. LLM은 호출하지 않는다
            take = fix is None
        elif loop_first:
            take = True
            if fix is None and not _set_aside_pending(rs) and not unusable and _fix_wanted(h, r):
                # 고른 버전을 둔 채 수정 루프를 먼저 실행한다. 고치지 못하면 그다음에 되돌린다
                _run_fix(h, r, outcome, cand, first_loop=True)
                if rs.fix is not None and rs.fix.fixed:
                    confirmed, nxt = _confirm_fix(h, r, cand, fresh=True, take_back=True)
                    if nxt != TAKE_BACK:
                        return _kept_by_fix(h, r, confirmed, nxt)
                    outcome = rs.build or outcome
                elif h.stop():
                    return None, _fix_not_applied(h, r, outcome)
    if take:
        first = rs.fix
        if loop_first and first is not None and not first.attempted:
            # 고른 버전을 둔 채 시작하지 못한 루프는 버린 결과가 아니다. 기록을 지우고 되돌리기가 저장할 때 함께 저장한다
            # 그 전에 끝나면 저장된 결과가 남아 재개도 루프 없이 되돌린다
            rs.fix, rs.fix_first_build = None, None
            gone = None
        else:
            gone = _set_aside_first_loop(h, r) if loop_first else None
        after = (gone is not None and gone.attempted) if loop_first else None
        tried = gone is not None and gone.attempted and (gone.source_built or bool(gone.discarded_changed))
        ended, outcome = _take_back_no_hint(h, r, cand, outcome, after_fix_loop=after, fix_tried=tried)
        if outcome is None:
            return None, ended
        if outcome.ok or _baseline_errors_only(h, r, outcome, cand):
            return outcome, None
        fix = rs.fix
        unusable = fix is None and bool(rs.fix_discarded) and rs.fix_discarded[-1].ended_round
    if fix is None and not unusable and _fix_wanted(h, r):
        _run_fix(h, r, outcome, cand)
    if rs.fix is None or not rs.fix.fixed:
        nxt = _fix_not_applied(h, r, outcome)
        if unusable and rs.fix is None and nxt == "report":
            # 앞선 진입에서 고친 내용을 쓸 수 없어 버린 라운드다. 중단이 없었을 때와 같은 문장으로 끝낸다
            suffix = f"automatic build fix: {R_FIX_UNUSABLE}"
            h.state.message = f"{h.state.message} | {suffix}" if h.state.message else suffix
        return None, nxt
    return _confirm_fix(h, r, cand, fresh=True)


def _first_build_log(h: _Holder, r: int) -> Path:
    """라운드의 첫 수정본 빌드가 쓸 로그 경로를 반환한다.
    힌트 없이 고른 버전을 되돌린 라운드면 ``build-without-newest.log``다. 그 버전을 넣고 실패한 빌드의 로그를 덮어쓰지 않는다.

    The round's plan marks the take-back (`D_TAKEN_BACK`) before the candidate without those versions is made; a
    resume that rebuilds that candidate (a kill during the take-back's build) writes `TAKEN_BACK_LOG` again, and
    `rs.build.log` names it. `_drop_ineffective` passes its own `first_log` (the round's `build.log`, as before)."""
    plan = h.load_plan(r)
    if plan is not None and any(x.decision == D_TAKEN_BACK for x in plan.proposals):
        return h.paths.round_dir(r) / TAKEN_BACK_LOG
    if plan is not None and any(x.decision in (D_STRANDS, D_STRANDS_TRIAL) for x in plan.proposals):
        return h.paths.round_dir(r) / STRANDS_LOG
    return h.paths.build_log(r)


def _kept_by_fix(h: _Holder, r: int, outcome: Any, nxt: str | None) -> tuple[Any | None, str | None]:
    """수정 루프가 고쳐서 확인 빌드가 통과했으면 힌트 없이 고른 버전마다 남긴다는 저널을 쓴다. 받은 값을 그대로 반환한다."""
    if outcome is not None and nxt is None:
        rs = h.round_state(r)
        n = len(rs.fix.changed) if rs.fix is not None else 0
        for x in _no_hint_applied(h, r):
            h.journal({"event": "no_hint_kept_by_fix", "round": r, "proposal": x.id, "ga": x.ga,
                       "from": x.from_version, "to": x.to_version, "changed": n})
            log.info("remediation round %s: %s %s -> %s (no patched version known) stays: the build fix loop made the "
                     "build pass (%d file(s) changed)", r, x.ga, x.from_version, x.to_version, n)
    return outcome, nxt


FIX_LOG = "build-fixed.log"             # 수정 루프가 고친 수정본을 다시 빌드한 로그(rounds/<r>/ 아래)
FIX_DIR = "fixloop"                     # 수정 루프의 저널과 로그를 두는 폴더(rounds/<r>/ 아래)
R_FIX_CONFIRM_FAILED = "error: confirming build failed"


R_FIX_DISCARDED = "discarded: the candidate was remade"
R_FIX_UNUSABLE = "discarded: the stored fix is not usable"
LOOP_FILE = "loop.json"                 # 루프를 시작하기 전에 fixloop/에 쓰는 표시 파일
INTERRUPTED_DIR = "fixloop-interrupted-{n}"
R_FIX_STOP = "stop requested"
# 힌트 없이 고른 버전을 둔 채 실행한 수정 루프가 빌드를 통과시키지 못해 그 버전을 되돌렸을 때 버린 결과의 사유
R_FIX_TAKEN_BACK = "versions chosen without a patched version were taken back"
FIRST_LOOP_DIR = "fixloop-before-take-back"   # 되돌리기 전에 실행한 수정 루프의 저널과 로그를 남기는 폴더(rounds/<r>/ 아래)
TAKEN_BACK_TRIED = " after an automatic source fix did not make it pass"   # 되돌린 항목의 detail에 붙이는 말
TAKE_BACK = "\x00take-back"       # _confirm_fix가 고른 버전을 되돌리라고 호출한 쪽에 돌려주는 값. 노드 이름이 아니다
FIX_NO_ATTEMPT = "automatic build fix made no attempt"   # 루프는 시작했지만 소스 수정을 한 번도 시도하지 않았다
R_FIX_TIME = "time budget used up"
FIX_STOPPED = "stop requested during the round {r} build fix"   # 수정 루프 도중에 중지 요청을 받았을 때의 STOPPED 문장
FIX_RESERVE_MIN_SECONDS = 300.0         # 수정 루프 뒤 실패한 수정본을 내보낼 시간으로 남겨 두는 최소 초


def fix_made_no_attempt(fix: Any) -> bool:
    """수정 루프가 시작은 했지만 소스 수정을 한 번도 시도하지 못하고 끝난 결과인지 확인한다.

    `attempted` and not `fixed` with `attempts == 0`, except a result that had been a fix (a failed confirming build,
    a discarded fix: their reason says what happened to the fix)."""
    if fix is None or not getattr(fix, "attempted", False) or getattr(fix, "fixed", False):
        return False
    reason = str(getattr(fix, "reason", "") or "")
    if reason == R_FIX_CONFIRM_FAILED or reason.startswith("discarded:") or getattr(fix, "discarded_changed", None):
        return False
    return not int(getattr(fix, "attempts", 0) or 0)


def _fix_wanted(h: _Holder, r: int) -> bool:
    """실패한 수정본 빌드에 빌드 오류 수정 루프를 실행할지 확인한다.
    스위치가 켜져 있고, 수정 루프 구현이 있고, 조치 전 빌드가 통과했고, 적용한 제안이 있어야 한다.
    중지 요청과 남은 시간은 ``_run_fix``가 확인한다. 그때는 시작하지 않은 결과로 남긴다."""
    st = h.state
    if getattr(h.c, "fixer", None) is None or not getattr(h.rcfg, "fix_loop", False):
        return False
    bb = st.baseline_build
    if h.baseline_failed_tolerated or bb is None or not bb.ok:
        return False
    return bool(h.round_state(r).applied)


def _fix_journal_end(h: _Holder, r: int, res: FixResult) -> None:
    h.journal({"event": "remediation_fix_loop", "round": r, "phase": "end", "attempted": res.attempted,
               "fixed": res.fixed, "iterations": res.iterations, "llm_calls": res.llm_calls,
               "changed": len(res.changed), "reason": res.reason})


def fix_loop_seconds(h: _Holder, first: Any) -> float:
    """수정 루프에 줄 시간(초)을 계산한다. 실패한 수정본을 내보낼 시간은 남겨 둔다.
    ``fix_loop_max_minutes``는 넘지 않는다.

    v2.1z-bj: `min(fix_loop_max_minutes × 60, time_left − reserve)`, `reserve = max(300, 2 × the round's first
    candidate build, 2 × the baseline build)` in seconds; `time_left` None → the cap alone."""
    cap, left, reserve = _fix_time(h, first)
    if left is None:
        return cap
    return min(cap, left - reserve)


def _fix_time(h: _Holder, first: Any) -> tuple[float, float | None, float]:
    """빌드 오류 수정 루프를 얼마나 실행할 수 있는지 정하는 값 셋을 초 단위로 반환한다.
    차례로 루프의 시간 한도, 실행 전체의 남은 시간(한도가 없으면 None), 남겨 둘 시간이다.
    루프 뒤의 일을 마칠 수 있도록 앞선 빌드 시간의 두 배를 남겨 둔다. 정해진 최소 시간보다 짧으면 최소 시간이다."""
    cap = float(getattr(h.rcfg, "fix_loop_max_minutes", 30) or 30) * 60.0
    bb = h.state.baseline_build
    reserve = max(FIX_RESERVE_MIN_SECONDS, 2.0 * float(getattr(first, "seconds", 0.0) or 0.0),
                  2.0 * float(getattr(bb, "seconds", 0.0) or 0.0) if bb is not None else 0.0)
    return cap, h.time_left(), reserve


def first_loop_seconds(h: _Holder, first: Any) -> float:
    """힌트 없이 고른 버전을 둔 채 실행하는 첫 수정 루프에 줄 시간(초)을 계산한다.
    되돌린 뒤의 빌드와 그다음 수정 루프가 쓸 시간은 먼저 남겨 둔다.

    With a time limit the first loop may use only time the order without it could not have used:
    `after = time_left − reserve − one candidate build` (the take-back's build, estimated from the round's first
    candidate build as the reserve is) and `min(cap, after − min(cap, after))`; below `MIN_LOOP_SECONDS` it does
    not start and the versions are taken back at once. Without a limit the cap alone, as `fix_loop_seconds`.
    Contract: `docs/INTERFACES.md` "v2.1z-dl"."""
    cap, left, reserve = _fix_time(h, first)
    if left is None:
        return cap
    after = left - reserve - float(getattr(first, "seconds", 0.0) or 0.0)
    return min(cap, after - min(cap, after))


def _settle_old_loop(h: _Holder, r: int, work: Path, *, remove_recorded: bool = True) -> None:
    """라운드에 남은 이전 ``fixloop/`` 폴더를 정리한다.
    - 정상으로 기록된 루프의 폴더는 ``remove_recorded``일 때 지운다
    - 중간에 끝난 루프는 LLM 사용량을 ``rs.fix_discarded``에 넣고 state를 저장한다. 그다음 폴더 이름을 바꿔 남긴다

    The folder's `loop.json` names the loop; a loop whose token is on no recorded `FixResult` of the round
    (`rs.fix`, `rs.fix_discarded`) was killed. A folder without the file counts as recorded when the round
    records an attempted loop without a token (written by an earlier version); otherwise it is given a fresh
    token in its `loop.json` first. Killed → `fixer.interrupted_result` recovers its usage from the loop's own
    journal, the result (with the folder's token as `loop_id`) is appended to `rs.fix_discarded` and SAVED,
    journal `remediation_fix_interrupted`, and only then is the folder renamed `fixloop-interrupted-<n>/` (a
    failed rename removes it). A folder whose token is already recorded on an interrupted result (a kill
    between that save and the rename) is only renamed, so the usage is counted once whatever the kill point. A
    folder of a loop recorded normally is removed only with `remove_recorded` (before a new loop starts).
    After the rename the work copy `tree/` is removed (`_drop_work_copy`); the journal and the logs stay."""
    from .fixer import R_INTERRUPTED, interrupted_result
    if not (work.exists() or work.is_symlink()):
        return
    if work.is_symlink() or not work.is_dir():
        if remove_recorded:
            _safe_rmtree(work)
        return
    rs = h.round_state(r)
    data = read_json(work / LOOP_FILE)
    token = str(data.get("loop") or "") if isinstance(data, dict) else ""
    recorded = [f for f in [rs.fix, *rs.fix_discarded] if f is not None]
    if not token:
        if any(f.attempted and not f.loop_id for f in recorded):
            if remove_recorded:
                _safe_rmtree(work)
            return
        token = f"{h.state.id}-fix-r{r}-interrupted-{os.urandom(4).hex()}"
        try:
            write_json_atomic(work / LOOP_FILE, {"loop": token, "round": r})
        except OSError:
            token = ""
    hit = next((f for f in recorded if token and f.loop_id == token), None)
    if hit is not None and hit.reason == R_FIX_TAKEN_BACK:
        # 되돌리기 전에 실행한 루프의 폴더는 지우지 않고 이름을 바꿔 남긴다
        _keep_first_loop(h, r, work)
        return
    if hit is not None and not str(hit.reason or "").startswith(R_INTERRUPTED):
        if remove_recorded:
            _safe_rmtree(work)
        return
    rd = h.paths.round_dir(r)
    n = 1
    while (rd / INTERRUPTED_DIR.format(n=n)).exists():
        n += 1
    dst = rd / INTERRUPTED_DIR.format(n=n)
    if hit is None:
        res = interrupted_result(work, h.cfg)
        res.loop_id = token
        rs.fix_discarded = [*rs.fix_discarded, res]
        h.save()
        log.warning("remediation round %s: a fix loop that the run did not finish was found (%d LLM call(s)%s); kept as "
                    "%s", r, res.llm_calls, ", usage unknown" if res.reason.endswith(")") else "", h.rel(dst))
        h.journal({"event": "remediation_fix_interrupted", "round": r, "folder": h.rel(dst),
                   "llm_calls": res.llm_calls, "reason": res.reason})
    try:
        fsops.replace(work, dst)
    except OSError as e:
        log.warning("remediation round %s: the interrupted fix loop folder was not renamed: %s", r, e)
        try:
            _safe_rmtree(work)
        except OSError:
            log.warning("remediation round %s: the interrupted fix loop folder was not removed", r, exc_info=True)
        return
    _drop_work_copy(h, r, dst)


def _keep_first_loop(h: _Holder, r: int, work: Path) -> None:
    """되돌리기 전에 실행한 수정 루프의 폴더를 ``fixloop-before-take-back/``으로 옮긴다. 작업 복사본은 지운다.

    Called for a `fixloop/` whose token is on the round's `R_FIX_TAKEN_BACK` result, both right after that result
    is saved and when a later entry finds the folder (a kill between the save and the rename), so the second loop
    of the round never removes it. A folder of that name that already exists stays; the new one then gets
    `fixloop-before-take-back-<n>/`. A failed rename leaves `fixloop/` as it is (WARNING); the next loop's
    `_settle_old_loop` then tries again before it prepares its folder."""
    rd = h.paths.round_dir(r)
    dst = rd / FIRST_LOOP_DIR
    n = 2
    while dst.exists() or dst.is_symlink():
        dst = rd / f"{FIRST_LOOP_DIR}-{n}"
        n += 1
    try:
        fsops.replace(work, dst)
    except OSError as e:
        log.warning("remediation round %s: the folder of the fix loop before the take-back was not renamed: %s", r, e)
        return
    _drop_work_copy(h, r, dst)


def _first_loop_token(h: _Holder, r: int, work: Path) -> bool:
    """남아 있는 수정 루프 폴더가 제안을 되돌리기 전에 실행한 루프의 것이면 True를 반환한다.
    그 루프의 결과는 이미 버렸다. 재개한 실행이 이 폴더를 새 루프의 결과로 잘못 쓰지 않게 한다."""
    if work.is_symlink() or not work.is_dir():
        return False
    data = read_json(work / LOOP_FILE)
    token = str(data.get("loop") or "") if isinstance(data, dict) else ""
    rs = h.round_state(r)
    return bool(token) and any(f.loop_id == token and f.reason == R_FIX_TAKEN_BACK for f in rs.fix_discarded)


def _drop_work_copy(h: _Holder, r: int, folder: Path) -> None:
    """사용량을 기록하고 저장한 중단된 루프 폴더에서 작업 복사본(``tree/``)을 지운다. 저널과 로그는 남긴다.

    The work copy of an interrupted loop (`fixloop-interrupted-<n>/tree`, with its own `.git` and `target/`)
    is removed once the loop's usage is recorded and saved; best effort, WARNING on failure."""
    tree = folder / "tree"
    if not (tree.exists() or tree.is_symlink()):
        return
    try:
        _safe_rmtree(tree)
    except OSError as e:
        log.warning("remediation round %s: the work copy of the interrupted fix loop was not removed (%s): %s", r,
                    h.rel(tree), type(e).__name__)


def _settle_leftover_loop(h: _Holder, r: int) -> None:
    """라운드에 중간에 끝난 수정 루프의 폴더가 남아 있으면 그 사용량을 기록한다.
    정상으로 기록된 루프의 폴더는 그대로 둔다.

    Called at the start of the build node, of `_run_build` and of the report node, whatever happens next (the build
    passes, a stop is pending, no time, the loop switched off): `_settle_old_loop(remove_recorded=False)`."""
    work = h.paths.round_dir(r) / FIX_DIR
    if work.exists() or work.is_symlink():
        _settle_old_loop(h, r, work, remove_recorded=False)


def _run_fix(h: _Holder, r: int, outcome: Any, cand: Path, *, first_loop: bool = False) -> None:
    """실패한 수정본 빌드에 빌드 오류 수정 루프를 실행한다. 결과는 ``rs.fix``에 넣고 바로 state를 저장한다.
    고쳤으면 처음 실패한 빌드를 ``rs.fix_first_build``로 남긴다. 수정본은 건드리지 않는다.

    Not started (`attempted: false`) when less than `fixer.MIN_LOOP_SECONDS` of `fix_loop_seconds` is left
    (`time budget used up`) or a stop is pending (`stop requested`). An older `fixloop/` of the round is settled
    first (`_settle_old_loop`). The state is saved right after the loop returns, before anything touches the
    candidate, together with `rs.fix.tree_hash`. A fixer that raises (a programming error) is a not-fixed
    result `error: <Type>: <msg>`; the candidate was not touched, so it is delivered like any other failed one. Its
    usage is read from the loop's own journal (`fixer.usage_from_folder`; unreadable → `usage_unknown`)."""
    from .fixer import MIN_LOOP_SECONDS
    st, c, p = h.state, h.c, h.paths
    rs = h.round_state(r)
    rd = p.round_dir(r)
    work = rd / FIX_DIR
    # 고른 버전을 둔 채 실행하는 첫 루프는 되돌린 뒤의 루프가 쓸 시간을 남긴다
    seconds = first_loop_seconds(h, outcome) if first_loop else fix_loop_seconds(h, outcome)
    if seconds < MIN_LOOP_SECONDS or h.stop():
        rs.fix = FixResult(attempted=False, reason=R_FIX_TIME if seconds < MIN_LOOP_SECONDS else R_FIX_STOP)
        log.info("remediation round %s: the build fix loop was not started (%s)", r, rs.fix.reason)
        h.journal({"event": "remediation_fix_loop", "round": r, "phase": "not_started", "reason": rs.fix.reason})
        h.save()
        return
    token = f"{st.id}-fix-r{r}-{os.urandom(4).hex()}"
    try:
        if work.exists() or work.is_symlink():
            _settle_old_loop(h, r, work)
        if _first_loop_token(h, r, work):
            # 되돌리기 전 루프의 폴더를 옮기지 못했다. 지우지 않고 이 루프를 시작하지 않는다
            raise RuntimeError("the folder of the fix loop before the take-back could not be moved")
        _safe_rmtree(work)
        work.mkdir(parents=True, exist_ok=True)
        write_json_atomic(work / LOOP_FILE, {"loop": token, "round": r})
    except Exception as e:  # noqa: BLE001 - 폴더를 준비하지 못하면 루프를 시작하지 않고 고치지 못한 것으로 이어 간다
        # 수정본은 건드리지 않았다. 실패한 수정본을 그대로 내보낸다
        log.warning("remediation round %s: the fix loop folder could not be prepared: %s", r, type(e).__name__,
                    exc_info=True)
        rs.fix = FixResult(attempted=False, fixed=False,
                           reason=scrub_message(f"error: {type(e).__name__}: {e}", p.root, 500))
        h.save()
        h.journal({"event": "remediation_fix_loop", "round": r, "phase": "not_started", "reason": rs.fix.reason})
        return
    deadline = time.monotonic() + seconds
    h.journal({"event": "remediation_fix_loop", "round": r, "phase": "start"})
    log.info("remediation round %s: the candidate build failed; running the build fix loop (%.0f s at most)", r,
             seconds)
    try:
        from sbmig.loop.callee import takes_keyword

        extra: dict[str, Any] = {}
        kept = h.outside_build
        if kept and takes_keyword(c.fixer.run, "outside_build"):
            extra["outside_build"] = kept                 # 이관이 빌드 밖에 남겨 둔 파일은 수정 루프가 다루지 않는다
        if h.remediation_only and takes_keyword(c.fixer.run, "fix_scope"):
            # 이관하지 않는 실행이다. LLM에 이관 목표 대신 이 실행의 범위를 알린다
            from .jdk import remediation_scope_facts
            extra["fix_scope"] = ("remediation", remediation_scope_facts(h.cfg, st.jdk, h.project(cand),
                                                                         _applied_proposals(h, r)))
        res = c.fixer.run(h.build_cfg, h.project(cand), work, run_id=f"{st.id}-fix-r{r}",
                          targets=list(getattr(st, "build_targets", None) or []),
                          applied=_applied_proposals(h, r), manifest_paths=h.project_paths, first_outcome=outcome,
                          stop=h.stop, deadline=deadline, journal=h.journal, **extra)
    except Exception as e:  # noqa: BLE001 - 수정 루프는 예외를 던지지 않는 계약이지만, 던져도 조치 실행은 계속한다
        # 수정본은 읽기만 했으니 완성 표시는 그대로 둔다. 고치지 못한 다른 경우처럼 실패한 수정본을 내보낸다
        log.warning("remediation round %s: the fix loop raised %s", r, type(e).__name__, exc_info=True)
        rs.fix = FixResult(attempted=True, reason=scrub_message(f"error: {type(e).__name__}: {e}", p.root, 500),
                           loop_id=token)
        # 루프가 저널에 남긴 사용량을 읽는다. 읽지 못하면 모르는 것으로 표시한다(0회로 세지 않는다)
        from .fixer import usage_from_folder
        usage_from_folder(rs.fix, work, h.cfg)
        h.save()
        _fix_journal_end(h, r, rs.fix)
        return
    if not first_loop:
        res.source_built = False       # 첫 루프의 결과에서만 읽는 값이다. 그 밖의 루프 기록에는 남기지 않는다
    if res.patch:
        res.patch = h.rel(Path(res.patch))
    if res.fixed_dir:
        res.fixed_dir = h.rel(Path(res.fixed_dir))
    if not res.fixed:
        res.changed, res.patch, res.fixed_dir, res.retry_passed = [], "", "", False
    res.loop_id = token
    res.tree_hash = ""
    if res.fixed and res.changed:
        res.tree_hash = _fix_tree_hash(h, r, res)
    rs.fix = res
    if res.fixed:
        rs.fix_first_build = outcome
    h.save()
    _fix_journal_end(h, r, res)


def _fix_tree_hash(h: _Holder, r: int, fix: FixResult) -> str:
    """고친 파일을 넣었을 때의 수정본 해시를 계산한다. 수정본은 바꾸지 않는다. 만들 수 없으면 빈 문자열을 반환한다.

    The hash of the candidate's manifest paths with the fix's bytes substituted, computed and saved together
    with `rs.fix` (the candidate is not touched for it). Same rows as `intake.tree_hash`; "" when it cannot be made.
    Computed from `rounds/<r>/expected.json` plus the fix's files (no read of the tree); "" without that table (both
    callers run only after a build of a vouched candidate, which has it)."""
    from .intake import table_hash
    try:
        table = _expected_table(h, r, with_fix=False)
        if table is None:
            return ""
        # 기대 값 표에 고친 파일의 값을 넣어 계산한다. 수정본 파일은 읽지 않는다
        return table_hash(_with_rows(table, _fix_rows(h, fix)), h.paths_list)
    except Exception:  # noqa: BLE001 - 해시를 만들 수 없으면 재개할 때 다시 계산한다
        log.debug("fix tree hash not computed", exc_info=True)
        return ""


def _fix_paths(h: _Holder, fix: FixResult, r: int) -> list[str] | None:
    """덮어쓸 경로(``rs.fix.changed``)를 확인해서 반환한다.
    경로가 하나라도 manifest의 기존 파일이 아니거나 수정 루프가 바꿀 수 없는 파일이면 None을 반환한다.
    고친 파일이 없을 때도 None이다.

    Every path is checked again with the fixer's `is_editable` rule (the poms Maven reads under another name
    included, read from the candidate) and against the manifest."""
    from .fixer import is_editable, maven_pom_paths
    p = h.paths
    allowed = set(h.project_paths)
    src_root = p.root / fix.fixed_dir if fix.fixed_dir else None
    if src_root is None or not src_root.is_dir():
        return None
    base = p.candidate(r) if p.candidate(r).is_dir() else p.accepted
    other_poms = maven_pom_paths(h.project(base), list(getattr(h.state, "build_targets", None) or []))
    out: list[str] = []
    for rel in fix.changed:
        rel = str(rel).replace("\\", "/").strip("/")
        src = src_root / rel
        if rel not in allowed or ".." in rel.split("/") or src.is_symlink() or not src.is_file():
            return None
        if not is_editable(rel, other_poms):
            return None
        out.append(rel)
    return out


def _copy_over(src: Path, dst: Path) -> None:
    """``dst`` 파일의 내용을 ``src``의 바이트로 바꾼다. 내용이 같으면 쓰지 않고, 권한은 그대로 둔다."""
    data = src.read_bytes()
    if dst.is_file() and not dst.is_symlink() and dst.read_bytes() == data:
        return
    if dst.is_symlink() or not dst.is_file():
        raise RuntimeError(f"not an existing file of the candidate: {dst.name}")
    tmp = dst.with_name(f".{dst.name}.fix-tmp")
    tmp.write_bytes(data)
    os.chmod(tmp, os.lstat(dst).st_mode & 0o777)
    fsops.replace(tmp, dst)


def _overlay_fix(h: _Holder, r: int) -> bool:
    """``fixloop/fixed/``의 고친 파일을 수정본의 같은 경로에 덮어쓴다. 여러 번 호출해도 결과가 같다.
    ``_fix_paths``가 None이거나 수정본에 그 파일이 없으면 아무것도 바꾸지 않는다. 이때 False를 반환한다."""
    rs = h.round_state(r)
    fix = rs.fix
    paths = _fix_paths(h, fix, r) if fix is not None else None
    if paths is None:
        return False
    cand = h.project(h.paths.candidate(r))
    if any(not (cand / rel).is_file() or (cand / rel).is_symlink() for rel in paths):
        return False
    src_root = h.paths.root / fix.fixed_dir
    for rel in paths:
        _copy_over(src_root / rel, cand / rel)
    return True


def _drop_fix_files(h: _Holder, fix: FixResult) -> None:
    """버린 수정 내용의 ``fix.patch``와 ``fixed/`` 폴더를 지운다. state를 저장한 뒤에만 호출한다."""
    for rel in (fix.patch, fix.fixed_dir):
        if rel:
            target = h.paths.root / rel
            try:
                _safe_rmtree(target)
            except OSError as e:
                log.warning("remediation: %s not removed: %s", rel, e)


def _discard_fix(h: _Holder, r: int, reason: str, *, ends_round: bool = False) -> None:
    """수정 루프가 고친 내용을 버린다. 결과는 ``rs.fix_discarded``로 옮기고 ``rs.fix``를 비운다. 사용량은 계속 센다.
    state를 저장한 뒤에 고친 파일을 지운다. 덮어쓴 파일은 되돌리지 않는다.
    수정본은 호출한 쪽이 맞추거나 다시 만든다.

    `ends_round`: this discard ends the round as not fixed (the fresh path of `_confirm_fix`); recorded as
    `FixResult.ended_round` in the same save, so a kill right after it re-enters without a second loop."""
    rs = h.round_state(r)
    fix = rs.fix
    if fix is None:
        return
    gone = FixResult.from_dict(fix.to_dict())
    gone.fixed, gone.reason, gone.retry_passed = False, reason, False
    gone.discarded_changed = sorted(set(gone.discarded_changed) | set(gone.changed))
    gone.changed, gone.patch, gone.fixed_dir, gone.tree_hash = [], "", "", ""
    gone.ended_round = ends_round
    rs.fix_discarded = [*rs.fix_discarded, gone]
    rs.fix, rs.fix_first_build = None, None
    h.save()
    _drop_fix_files(h, fix)
    h.journal({"event": "remediation_fix_discarded", "round": r, "reason": reason,
               "changed": len(gone.discarded_changed)})
    log.info("remediation round %s: the build fix was discarded (%s)", r, reason)


def _confirm_fix(h: _Holder, r: int, cand: Path, *, fresh: bool,
                 take_back: bool = False) -> tuple[Any | None, str | None]:
    """기록된 수정 내용을 수정본에 덮어쓰고 확인 빌드를 실행한다.
    - 통과하면 (확인 빌드 결과, None)을 반환한다
    - 실패하면 덮어쓴 파일을 되돌리고 고치지 못한 것으로 끝낸다
    - 확인 빌드 전이나 도중에 중지 요청이 있으면 고친 내용을 그대로 두고 멈춘다

    `fresh` = the loop just ran on this candidate. Overlay first (idempotent), then the confirming build into
    `rounds/<r>/build-fixed.log`. On re-entry (resume, remade candidate) the paths are checked again
    (`_fix_paths`), the candidate is brought to the expected files (fix included) and its hash compared with
    `rs.fix.tree_hash`; a path that fails the check or a different hash means the stored fix is not usable:
    discarded (`discarded: the stored fix is not usable`), the candidate synchronised without it, and the
    round builds as if no loop had run (a fix the loop has just returned that fails the check ends the round
    as not fixed instead, so the loop never runs twice on one candidate for it). A stop right before or during
    the confirming build discards nothing: the overlay and `rs.fix` stay, the node halts STOPPED with
    `next_node = build`, and a resume confirms again. Only a confirming build that failed with no stop pending
    discards the fix: the overlay is undone first, then the state is saved (`fixed = False`, `reason: error:
    confirming build failed`, `changed` → `discarded_changed`), and only then are `fix.patch` and `fixed/`
    removed; `rs.build` = the first failed build again; then `_candidate_failed`.

    `take_back` (versions chosen without a patched version are applied and the loop ran first): the two endings
    that would end the round as not fixed (a fresh fix that cannot be applied, a failed confirming build) do their
    clean-up as described and return `(None, TAKE_BACK)` instead, with `rs.build` = the first failed build, so the
    caller takes those versions back. A fresh fix that cannot be applied is discarded as `R_FIX_TAKEN_BACK`."""
    rs = h.round_state(r)
    fix = rs.fix
    assert fix is not None
    paths = list(fix.changed)
    if paths:
        if not _overlay_fix(h, r):
            log.warning("remediation round %s: the recorded build fix cannot be applied to the candidate", r)
            first = rs.fix_first_build or rs.build
            if take_back and fresh:
                # 고른 버전을 되돌릴 라운드다. 이 결과는 되돌리기 전 루프의 결과로 버린다
                _discard_fix(h, r, R_FIX_TAKEN_BACK)
                _sync_candidate(h, r, cand, record=False)
                rs.build = first or rs.build
                return None, TAKE_BACK
            _discard_fix(h, r, R_FIX_UNUSABLE, ends_round=fresh and first is not None)
            _sync_candidate(h, r, cand, record=False)
            if fresh and first is not None:
                # 방금 실행한 루프의 결과다. 루프를 다시 실행하지 않고 고치지 못한 것으로 끝낸다
                rs.build = first
                nxt = _candidate_failed(h, r, first)
                suffix = f"automatic build fix: {R_FIX_UNUSABLE}"
                h.state.message = f"{h.state.message} | {suffix}" if h.state.message else suffix
                return None, nxt
            return _run_build(h, r, cand)
        if not fresh:
            # 중간에 끝난 빌드가 남긴 변경을 되돌린다. 그다음 같은 수정본에서 고친 내용인지 해시로 확인한다
            _sync_candidate(h, r, cand)
            th = _fix_tree_hash(h, r, fix)
            if fix.tree_hash and th and fix.tree_hash != th:
                log.warning("remediation round %s: the candidate with the recorded build fix differs from the one it "
                            "was made for", r)
                _discard_fix(h, r, R_FIX_UNUSABLE)
                _sync_candidate(h, r, cand, record=False)
                return _run_build(h, r, cand)
            if not fix.tree_hash and th:
                fix.tree_hash = th
                h.save()
    if h.stop():
        h.halt(STOPPED, R_STOP_REQUESTED, "build",
               f"stop requested before the round {r} confirming build; the build fix is kept and confirmed on resume")
        return None, None
    fixed_log = h.paths.round_dir(r) / FIX_LOG
    confirm = _package(h, r, cand, fixed_log, confirming=True)
    if confirm.ok:
        log.info("remediation round %s: the build fix passed the confirming build (%d file(s) changed%s)", r,
                 len(paths), ", the first build failure was transient" if fix.retry_passed else "")
        return confirm, None
    if h.stop():
        h.halt(STOPPED, R_STOP_REQUESTED, "build",
               f"stop requested during the round {r} confirming build; the build fix is kept and confirmed again on "
               "resume")
        return None, None
    old = FixResult.from_dict(fix.to_dict())
    fix.fixed, fix.reason, fix.retry_passed = False, R_FIX_CONFIRM_FAILED, False
    fix.discarded_changed = sorted(set(fix.discarded_changed) | set(paths))
    fix.changed, fix.patch, fix.fixed_dir, fix.tree_hash = [], "", "", ""
    first = rs.fix_first_build or confirm
    rs.build, rs.fix_first_build = first, None
    if paths:
        _sync_candidate(h, r, cand, record=False)       # 덮어쓴 파일을 되돌린다(상태를 저장하기 전에)
    log.warning("remediation round %s: the build fix did not pass the confirming build (%s); the change was reset",
                r, confirm.log)
    h.save()
    _drop_fix_files(h, old)
    _fix_journal_end(h, r, fix)
    if take_back:
        return None, TAKE_BACK
    return None, _fix_not_applied(h, r, first)


def _fix_not_applied(h: _Holder, r: int, outcome: Any) -> str | None:
    """수정 루프가 고치지 못한 수정본 빌드 실패를 정책대로 끝낸다. 루프의 사유는 메시지 끝에 붙인다.
    - 루프가 시도했으면 ``automatic build fix: <사유>``를 붙인다
    - 시작했지만 시도가 하나도 없으면 ``automatic build fix made no attempt: <사유>``를 붙인다
    - 시작하지 않았으면 ``automatic build fix not started: <사유>``를 붙인다

    A loop that ran and ended `stop requested` while the stop is still pending halts STOPPED with
    `FIX_STOPPED` ("stop requested during the round <r> build fix", no suffix); a stop during a candidate build keeps
    "stop requested during the round <r> candidate build"."""
    fix = h.round_state(r).fix
    if fix is not None and fix.attempted and not fix.fixed and fix.reason == R_FIX_STOP and h.stop():
        # 수정 루프 도중에 중지 요청을 받았다. 수정본 빌드 중의 중지와 구별하고 루프 사유는 덧붙이지 않는다
        h.halt(STOPPED, R_STOP_REQUESTED, "build", FIX_STOPPED.format(r=r))
        return None
    nxt = _candidate_failed(h, r, outcome)
    if fix is not None and not fix.fixed and fix.reason:
        if not fix.attempted:
            label = "automatic build fix not started"
        elif fix_made_no_attempt(fix):
            label = FIX_NO_ATTEMPT
        else:
            label = "automatic build fix"
        suffix = f"{label}: {fix.reason}"
        h.state.message = f"{h.state.message} | {suffix}" if h.state.message else suffix
    return nxt


def _commit_round(h: _Holder, r: int, cand: Path) -> str:
    """수정본을 기대하는 바이트로 다시 맞춘 뒤 accepted/로 확정한다. 마지막 빌드 뒤의 Maven 호출이 바꾼 파일도 기록한다."""
    rs = h.round_state(r)
    _sync_candidate(h, r, cand)
    _commit(h, cand)
    rs.committed = True
    h.journal({"event": "round_committed", "round": r, "applied": list(rs.applied)})
    return "freeze_delivery"


def _drop_ineffective(h: _Holder, r: int, applied: list[Proposal], drop: list[Proposal],
                      problems: list[str]) -> str | None:
    """효과가 없던 override 항목을 빼고 수정본을 다시 만든다. 그 수정본을 한 번 더 빌드하고 검증한다.
    다시 만들 시간이 없거나 두 번째 검증도 실패하면 ``resolution_mismatch``로 끝낸다.

    The only problems of the round are inserted override entries whose governed modules still resolve the old
    version (`apply.split_ineffective`). They are dropped: plan decision `ineffective` (`D_INEFFECTIVE`), one
    `manual_review` residual each, journal `override_ineffective`; the candidate is rebuilt from accepted/
    with the remaining proposals only (byte for byte what applying them alone gives) and built + verified ONCE
    more. Nothing left → the round ends like a round with nothing to apply. A stop / used-up time budget
    before the rebuild, a failed second build or a second verification problem → the round's usual failure
    (FAILED `resolution_mismatch`, or the failed-build path). A build fix of the round is discarded first
    (`rs.fix_discarded`, `discarded: the candidate was remade`), and the remade candidate is built through
    `_run_build`, so its failing build may run the fix loop once more. Only a FIXED fix is discarded (a
    recorded not-fixed result stays in `rs.fix`); `rounds/<r>/applied/` is made anew for the remaining
    proposals."""
    st, c, p = h.state, h.c, h.paths
    rs = h.round_state(r)
    cand = p.candidate(r)
    ids = ", ".join(x.id for x in drop)
    if h.stop():
        h.discard_candidate(r)
        return h.finish(FAILED, R_RESOLUTION_MISMATCH,
                        "; ".join(problems[:5]) + f" | the ineffective override entr(ies) {ids} were not removed and "
                        "rebuilt: a stop was requested or the time budget is used up")
    plan = h.load_plan(r)
    gone = {x.id for x in drop}
    items = _inventory_items(h, r)
    groups: dict[tuple[str, str], list[Proposal]] = {}
    for x in drop:
        pom = next((e.pom for e in x.edits if e.op == "insert"), "")
        groups.setdefault((ga_key(x.ga), version_key(x.from_version)), []).append(x)
        h.journal({"event": "override_ineffective", "round": r, "proposal": x.id, "pom": pom, "ga": x.ga,
                   "modules": list(x.modules)})
        log.info("remediation round %s: override entry %s in %s had no effect on %s; removed, rebuilding without it",
                 r, x.id, pom, x.ga)
    # 남은 항목은 (g:a, 버전, 사유)마다 하나다. 같은 라이브러리에서 뺀 항목은 pom을 모두 모아 한 항목으로 만든다
    residuals: list[Residual] = []
    for key, xs in groups.items():
        x = xs[0]
        poms = [next((e.pom for e in y.edits if e.op == "insert"), "") for y in xs]
        it = items.get(key)
        if len(xs) == 1:
            detail = (f"the override entry in {poms[0]} did not change the resolved version of {x.ga} "
                      f"({x.from_version} stays): a dependency declared with a version, here or in a parent, wins "
                      "over <dependencyManagement>; the entry was removed again")
        else:
            detail = (f"the override entries in {', '.join(poms)} did not change the resolved version of {x.ga} "
                      f"({x.from_version} stays): a dependency declared with a version, here or in a parent, wins "
                      "over <dependencyManagement>; the entries were removed again")
        srcs = [sc for y in xs for sc in y.sources]
        residuals.append(Residual(
            ga=x.ga, version=x.from_version, origin=it.origin if it is not None else "proposal", reason=R_MANUAL_REVIEW,
            detail=detail, finding_ids=sorted({f for y in xs for f in y.finding_ids}),
            modules=sorted({m for y in xs for m in [*y.modules, *y.also_modules]}),
            sources=srcs or (list(it.sources or []) if it is not None else []),
            reported_version=(it.reported_version or "") if it is not None else ""))
    _merge_residuals(st, residuals)
    keep = [x for x in applied if x.id not in gone]
    if rs.fix is not None and rs.fix.fixed:
        # 고친 내용은 지금 수정본에 대한 것이라서 다시 만들기 전에 버린다. 고치지 못한 기록은 그대로 둔다.
        # 완성 표시를 먼저 지운다. 버린 뒤 파드가 끝나도 고친 소스가 남은 수정본을 그대로 빌드하지 않는다
        h.unmark_candidate(r)
        _discard_fix(h, r, R_FIX_DISCARDED)
    rs.applied = [x.id for x in keep]
    # 수정본을 지우기 전에 적용 목록과 next_node=apply를 저장한다. 어디서 끝나도 재개하면 accepted/에서 다시 만든다.
    # 저장과 plan.json 기록 사이에서 끝나면 apply가 뺄 제안까지 다시 적용한다. 그러면 build가 같은 판단을 한 번 더 한다
    h.unmark_candidate(r)
    st.next_node = "apply"
    h.save()
    if plan is not None:
        for x in plan.proposals:
            if x.id in gone:
                x.decision = D_INEFFECTIVE
        write_json_atomic(p.plan(r), plan.to_dict())
    _safe_rmtree(cand)
    _safe_rmtree(_applied_dir(h, r))
    _safe_rmtree(_expected_path(h, r))
    if not keep:
        # 남은 변경이 없으면 적용할 것이 없던 라운드와 같이 끝낸다
        if st.delivery is None:
            h.deliver_original()
        return "evaluate"
    c.intake.copy_tree(p.accepted, cand, h.paths_list)
    result = c.apply.apply_proposals(h.project(cand), keep)
    p.patch(r).write_text(result.patch or "", encoding="utf-8")
    write_json_atomic(p.round_dir(r) / "apply.json", result.to_dict())
    if result.skipped or list(result.applied) != rs.applied:
        h.discard_candidate(r)
        return h.finish(FAILED, R_RESOLUTION_MISMATCH,
                        "; ".join(problems[:5]) + f" | the candidate without {ids} could not be rebuilt: "
                        + "; ".join(f"{k}: {v}" for k, v in sorted(result.skipped.items())))
    violations = list(c.apply.verify_text_only(h.project(p.accepted), h.project(cand), keep, h.project_paths))
    if violations:
        rs.verify_problems = violations
        h.discard_candidate(r)
        return h.finish(FAILED, R_TEXT_ONLY_VIOLATION, "; ".join(violations[:5]))
    _write_expected(h, r, _store_applied(h, r, cand, result, keep))
    h.mark_candidate(r)
    # 다시 만든 수정본의 빌드가 실패하면 같은 조건에서 수정 루프를 한 번 더 실행할 수 있다. 로그 이름은 예전 그대로다
    outcome, nxt = _run_build(h, r, cand, first_log=h.paths.build_log(r))
    if outcome is None:
        return nxt
    lines = _verify(h, r, cand, keep)
    rs.verify_problems = lines
    again = [ln for ln in lines if not ln.startswith("info:")]
    if again:
        h.discard_candidate(r)
        return h.finish(FAILED, R_RESOLUTION_MISMATCH,
                        "; ".join(again[:5]) + f" | after removing the ineffective override entr(ies) {ids}")
    return _commit_round(h, r, cand)


def planner_taken_back() -> str:
    """계획을 만들 때 넘기는 제외 목록에서 '빌드를 깨뜨려 되돌린 버전'을 표시하는 값을 반환한다.
    이 표시가 붙은 버전은 다음 라운드에서 다시 제안하지 않는다."""
    from .planner import TAKEN_BACK
    return TAKEN_BACK


def _no_hint_applied(h: _Holder, r: int) -> list[Proposal]:
    """이 라운드에 적용한 제안 가운데 쓸 수 있는 패치 버전 정보 없이 새 릴리스로 고른 것(``no_hint``)을 반환한다.
    추측으로 고른 버전이라 빌드가 실패하면 이 제안들만 되돌리고 다시 빌드할 수 있다."""
    return [x for x in _applied_proposals(h, r) if RISK_NO_HINT in x.risks]


def _no_hint_loop_first(h: _Holder) -> bool:
    """패치 버전 정보 없이 고른 버전으로 빌드가 실패했을 때 무엇을 먼저 할지 설정에서 읽는다.
    True면 수정 루프로 빌드 오류를 먼저 고쳐 보고, False면 바로 그 버전을 되돌린다."""
    return bool(getattr(h.rcfg, "no_hint_fix_loop", True))


def _set_aside_pending(rs: RoundState) -> bool:
    """수정 루프의 결과는 버렸지만 제안은 아직 되돌리지 않은 상태면 True를 반환한다.
    그 사이에 중단된 실행을 재개할 때, 수정 루프를 다시 실행하지 않고 되돌리는 단계로 바로 가려고 확인한다."""
    return bool(rs.fix_discarded) and rs.fix_discarded[-1].reason == R_FIX_TAKEN_BACK


def _set_aside_first_loop(h: _Holder, r: int) -> FixResult | None:
    """고른 버전을 되돌리기 전에 그 버전을 둔 채 실행한 수정 루프의 결과를 버린 결과로 옮긴다.
    그 루프의 폴더는 ``fixloop-before-take-back/``으로 남긴다. 옮긴 결과를 반환한다. 루프 기록이 없으면 None이다.

    `rs.fix` (not fixed, or a fix discarded on the way) is appended to `rs.fix_discarded` with reason
    `R_FIX_TAKEN_BACK` and `ended_round` False (usage still counted; the loop may run again in the round), SAVED,
    then its fix files are removed and journal `remediation_fix_discarded` is written; the loop's folder is renamed
    last (`_keep_first_loop`). Called again after a kill, it only renames the folder and returns the recorded
    result."""
    rs = h.round_state(r)
    fix = rs.fix
    if fix is not None:
        gone = FixResult.from_dict(fix.to_dict())
        gone.fixed, gone.reason, gone.retry_passed, gone.ended_round = False, R_FIX_TAKEN_BACK, False, False
        gone.discarded_changed = sorted(set(gone.discarded_changed) | set(gone.changed))
        gone.changed, gone.patch, gone.fixed_dir, gone.tree_hash = [], "", "", ""
        rs.fix_discarded = [*rs.fix_discarded, gone]
        rs.fix, rs.fix_first_build = None, None
        h.save()
        _drop_fix_files(h, fix)
        h.journal({"event": "remediation_fix_discarded", "round": r, "reason": R_FIX_TAKEN_BACK,
                   "changed": len(gone.discarded_changed)})
    work = h.paths.round_dir(r) / FIX_DIR
    if _first_loop_token(h, r, work):
        _keep_first_loop(h, r, work)
    return rs.fix_discarded[-1] if _set_aside_pending(rs) else None


def _take_back_no_hint(h: _Holder, r: int, cand: Path, outcome: Any, *, after_fix_loop: bool | None = None,
                       fix_tried: bool = False) -> tuple[str | None, Any]:
    """힌트 없이 고른 버전의 제안을 되돌리고 수정본을 다시 만들어 한 번 더 빌드한다.
    (끝낼 때의 다음 노드, 새 빌드 결과)를 반환한다. 빌드했으면 다음 노드는 None이고, 여기서 끝내면 빌드 결과가 None이다.

    The proposals of `_no_hint_applied` are marked `D_TAKEN_BACK` in the plan (so `to_apply` leaves them out and
    the next rounds' planner gets them in `rejected`), each becomes a `manual_review` residual with facts
    `why=no_hint_broke_build`, `target`, `error` (the first error line of the failed build), journal
    `no_hint_taken_back` per proposal and `no_hint_rebuilt` for the second build. The candidate is made again
    from accepted/ with the remaining proposals (the same steps as `_drop_ineffective`: save with
    `next_node=apply` first) and built once more into `TAKEN_BACK_LOG`; the first build's log stays. Nothing
    left → the round ends like a round with nothing to apply. A stop first → STOPPED as for any build.

    `after_fix_loop` (None = `remediation.no_hint_fix_loop` off: the key is left out of the journal) is written
    into every `no_hint_taken_back` event; `fix_tried` adds `fix_tried: true` to the residuals' facts (a loop made
    at least one attempt on the candidate with those versions) and `TAKEN_BACK_TRIED` to their detail, before the
    error line."""
    st = h.state
    rs = h.round_state(r)
    if h.stop():
        h.halt(STOPPED, R_STOP_REQUESTED, "build", f"stop requested during the round {r} candidate build")
        return None, None
    back = _no_hint_applied(h, r)
    gone = {x.id for x in back}
    error = _attempt_error(h, outcome, cand)
    items = _inventory_items(h, r)
    from .planner import TAKEN_BACK_DETAIL, TAKEN_BACK_GROUP
    residuals: list[Residual] = []
    for x in back:
        # 여럿을 함께 되돌렸으면 어느 것이 빌드를 깨뜨렸는지 모른다. 문장도 그렇게 쓴다
        others = sorted({y.ga for y in back if y.ga != x.ga})
        it = items.get((ga_key(x.ga), version_key(x.from_version)))
        ev = {"event": "no_hint_taken_back", "round": r, "proposal": x.id, "ga": x.ga, "from": x.from_version,
              "to": x.to_version, "error": error}
        if after_fix_loop is not None:
            ev["after_fix_loop"] = bool(after_fix_loop)
        h.journal(ev)
        log.info("remediation round %s: the candidate build failed; %s %s -> %s (no patched version known) is put "
                 "back and the round is built again", r, x.ga, x.from_version, x.to_version)
        detail = ((TAKEN_BACK_GROUP.format(t=x.to_version, o=", ".join(others)) if others
                   else TAKEN_BACK_DETAIL.format(t=x.to_version)) + (TAKEN_BACK_TRIED if fix_tried else "")
                  + (f": {error}" if error else ""))
        residuals.append(Residual(
            ga=x.ga, version=x.from_version, origin=it.origin if it is not None else "proposal", reason=R_MANUAL_REVIEW,
            detail=detail, finding_ids=list(x.finding_ids), modules=sorted(set(x.modules) | set(x.also_modules)),
            sources=list(x.sources) or (list(it.sources or []) if it is not None else []),
            reported_version=(it.reported_version or "") if it is not None else "",
            facts={"why": "no_hint_broke_build", "target": x.to_version, **({"error": error} if error else {}),
                   **({"with": ", ".join(others)} if others else {}), **({"fix_tried": "true"} if fix_tried else {})}))
    _merge_residuals(st, residuals)
    ended, again = _remake_without(h, r, cand, gone, D_TAKEN_BACK, TAKEN_BACK_LOG,
                                   "the version(s) chosen without a patched version")
    if again is None:
        return ended, None
    h.journal({"event": "no_hint_rebuilt", "round": r, "ok": bool(again.ok), "applied": list(rs.applied),
               "taken_back": sorted(gone)})
    return None, again


def _remake_without(h: _Holder, r: int, cand: Path, gone: set[str], decision: str, log_name: str,
                    what: str, restore: set[str] | frozenset[str] = frozenset(),
                    on_saved: Callable[[], None] | None = None) -> tuple[str | None, Any]:
    """적용한 제안 가운데 ``gone``을 빼고 수정본을 다시 만들어 한 번 더 빌드한다.
    (끝낼 때의 다음 노드, 새 빌드 결과)를 반환한다. 빌드했으면 다음 노드는 None이고, 여기서 끝내면 빌드 결과가 None이다.

    The one implementation of "put these proposals back and build again" (`_take_back_no_hint`,
    `_put_back_stranding`): `rs.applied` without them, saved with `next_node=apply` first; their plan decision
    becomes `decision` (so `to_apply` leaves them out); the candidate is made again from accepted/ with the
    remaining proposals and built once into `rounds/<r>/<log_name>`. Nothing left = the round ends like a round
    with nothing to apply. `what` names the removed proposals in the FAILED message when the candidate cannot be
    made again. `restore` (rule 3b's tries, fix list 2 G1): proposals put back on trial that are applied again;
    their decision becomes `auto` and they rejoin in the plan's order."""
    st, c, p = h.state, h.c, h.paths
    rs = h.round_state(r)
    if restore:
        plan0 = h.load_plan(r)
        ids = set(rs.applied) | set(restore)
        keep = [x for x in (plan0.proposals if plan0 else []) if x.id in ids and x.id not in gone]
    else:
        keep = [x for x in _applied_proposals(h, r) if x.id not in gone]
    rs.applied = [x.id for x in keep]
    h.unmark_candidate(r)
    st.next_node = "apply"
    strands = decision in (D_STRANDS, D_STRANDS_TRIAL) or bool(restore)

    def write_plan() -> None:
        plan = h.load_plan(r)
        if plan is not None:
            for x in plan.proposals:
                if x.id in gone:
                    x.decision = decision
                elif x.id in restore:
                    x.decision = D_AUTO
            write_json_atomic(p.plan(r), plan.to_dict())
    if strands:
        # 규칙 3b의 단계는 계획을 먼저 쓴다. 저장한 상태는 늘 디스크의 계획과 맞고, 그 사이에 끝나면 계획이 상태를 따른다
        write_plan()
        h.save()
        if on_saved is not None:
            # 상태를 저장한 뒤에만 이 단계를 시도 기록에 센다
            on_saved()
    else:
        h.save()
        write_plan()
    _safe_rmtree(cand)
    _safe_rmtree(_applied_dir(h, r))
    _safe_rmtree(_expected_path(h, r))
    if not keep:
        # 남은 변경이 없으면 적용할 것이 없던 라운드와 같이 끝낸다
        if st.delivery is None:
            h.deliver_original()
        return "evaluate", None
    c.intake.copy_tree(p.accepted, cand, h.paths_list)
    result = c.apply.apply_proposals(h.project(cand), keep)
    p.patch(r).write_text(result.patch or "", encoding="utf-8")
    write_json_atomic(p.round_dir(r) / "apply.json", result.to_dict())
    if result.skipped or list(result.applied) != rs.applied:
        h.discard_candidate(r)
        return h.finish(FAILED, R_CANDIDATE_BUILD_FAILED,
                        f"the round {r} candidate without {what} could not "
                        "be made again: " + "; ".join(f"{k}: {v}" for k, v in sorted(result.skipped.items()))), None
    violations = list(c.apply.verify_text_only(h.project(p.accepted), h.project(cand), keep, h.project_paths))
    if violations:
        rs.verify_problems = violations
        h.discard_candidate(r)
        return h.finish(FAILED, R_TEXT_ONLY_VIOLATION, "; ".join(violations[:5])), None
    _write_expected(h, r, _store_applied(h, r, cand, result, keep))
    h.mark_candidate(r)
    st.next_node = "build"
    h.save()
    return None, _package(h, r, cand, p.round_dir(r) / log_name)


# Maven이 아티팩트를 찾지 못했다고 말하는 세 모양이다. 마지막은 Maven 3.9가 이전 실패를 기억할 때 쓰는 모양이다
_NOT_FOUND_FORMS = (r"Could not find artifact {c}(?![\w.\-])", r"Failure to find {c}(?![\w.\-])",
                    r"(?<![\w.\-]){c} was not found in ")
_MISSING_VERSION = re.compile(r"'dependencies\.dependency\.version' for (?P<ga>[\w.\-]+:[\w.\-]+)(?::[\w.\-]+)* is missing")


def _not_found(text: str, g: str, a: str, v: str) -> bool:
    """Maven 로그가 ``g:a:...:v``를 저장소에서 찾지 못했다고 말하면 True를 반환한다. 전송 오류는 찾지 못한 것이 아니다."""
    c = re.escape(g) + ":" + re.escape(a) + r"(?::[\w.\-]+){0,2}:" + re.escape(v)
    return any(re.search(f.format(c=c), text) for f in _NOT_FOUND_FORMS)


class _Hit:
    """실패한 빌드가 남긴 아티팩트 하나와 그 때문에 되돌릴 수 있는 제안 묶음을 담는 클래스.
    ``same``은 그 아티팩트와 groupId가 같은 제안, ``rest``는 나머지다."""

    def __init__(self, case: str, x: str, v: str, error: str, same: list[Proposal], rest: list[Proposal]):
        self.case, self.x, self.v, self.error, self.same, self.rest = case, x, v, error, same, rest

    def __bool__(self) -> bool:
        """되돌릴 수 있는 제안이 하나라도 있으면 True다."""
        return bool(self.same or self.rest)


def _stranded(h: _Holder, r: int, cand: Path, outcome: Any) -> _Hit | None:
    """실패한 수정본 빌드가 다른 아티팩트를 남긴 실패인지 본다. 첫 번째로 남은 아티팩트와 되돌릴 수 있는 제안을 반환한다.
    해당하지 않으면 None이다. 경우는 ``not_found``나 ``unmanaged``다.
    빌드 대상이 여럿이면 실패한 대상 안에 있는 제안만 되돌릴 수 있다. 되돌려 보는 중인 제안도 후보에 넣는다.

    Contract v2.1z-el rule 3b with fix lists 1 (F1, F2) and 2 (G1), read from the failed target's log (`_read_log`,
    else the outcome's summary) through `log_parser.parse_maven_log`. The candidates are the applied proposals with
    an edit or a module inside the build target whose log this is (`_failed_target`) plus those put back on trial
    (`D_STRANDS_TRIAL`). Then, for the FIRST match:
    (i) a `DEPENDENCY_RESOLUTION` error with a version whose g:a is no candidate's or applied proposal's and that
    Maven could not FIND (`_NOT_FOUND_FORMS`; a transfer error is not that), at a version equal (`version_key`) to
    the target of at least one candidate; not an artifact of type `pom` and not one reported under "Failed to read
    artifact descriptor for" an applied proposal's own artifact at its target (F2). `same` = the candidates with
    that target and the stranded artifact's groupId, `rest` = the other candidates with that target
    (`_strand_passes` decides which go back);
    (ii) otherwise a `POM_INVALID` error "'dependencies.dependency.version' for G:A:type is missing" while the round
    applied parent / BOM proposals in that target: those proposals (`same`, one try).
    A parent POM that cannot be resolved is `PARENT_RESOLUTION` and never matches. The error line is the first
    error line of the attempt (`_attempt_error`), for (ii) the matching Maven line (the attempt's first line is the
    header "Some problems were encountered while processing the POMs")."""
    from sbmig.build.log_parser import parse_maven_log
    from sbmig.core.models import ErrorKind
    from .models import K_BOM_VERSION, K_PARENT_VERSION
    target = _failed_target(h, outcome)
    trial = _trial_proposals(h, r)
    applied = [p for p in _applied_proposals(h, r) if target is None or _in_target(p, target)] + trial
    if not applied:
        return None
    text = _read_log(h, outcome) or str(outcome.summary or "")
    try:
        errors = parse_maven_log(text, h.project(cand))
    except Exception:  # noqa: BLE001 - 읽지 못하면 오늘의 흐름 그대로다
        log.debug("remediation round %s: the failed build log was not parsed", r, exc_info=True)
        return None
    every = _applied_proposals(h, r) + trial
    own = {ga_key(x.ga) for x in every}
    closed = set(_book(h, r)["closed"])
    for e in errors:
        a = e.artifact
        if e.kind != ErrorKind.DEPENDENCY_RESOLUTION or a is None or not a.version or (a.type or "") == "pom":
            continue
        x = f"{a.group_id}:{a.artifact_id}"
        if ga_key(x) in own or not _not_found(text, a.group_id, a.artifact_id, a.version):
            continue
        if f"{ga_key(x)}|{version_key(a.version)}" in closed:
            continue
        if any(_own_descriptor_failed(e.raw or "", y) for y in every):
            continue
        cands = [p for p in applied if version_key(p.to_version) == version_key(a.version)]
        if not cands:
            continue
        same = [p for p in cands if p.ga.split(":", 1)[0].lower() == a.group_id.lower()]
        rest = [p for p in cands if p not in same]
        return _Hit("not_found", x, a.version, _attempt_error(h, outcome, cand), same, rest)
    managed = [p for p in applied if p.kind in (K_PARENT_VERSION, K_BOM_VERSION)]
    if not managed:
        return None
    for e in errors:
        m = _MISSING_VERSION.search(e.message or "") if e.kind == ErrorKind.POM_INVALID else None
        if m and f"{ga_key(m.group('ga'))}|" in closed:
            continue
        if m:
            from .jdk import mask_paths
            line = mask_paths(_HELP_TAIL.sub("", e.message.strip()), h.project(cand), _server_roots(h))
            return _Hit("unmanaged", m.group("ga"), "", line, managed, [])
    return None


STRANDS_BOOK = "strands.json"   # 규칙 3b의 시도 횟수 기록(rounds/<r>/ 아래). 재개해도 이어서 센다
TRIES_PER_ARTIFACT = 3          # 남은 아티팩트 하나에 결과를 본 시도의 최대 수
RESTARTS_PER_PROPOSAL = 1       # 기록이 없어 다시 적용한 제안 하나의 최대 횟수. 넘으면 모두 함께 되돌린다


def _book(h: _Holder, r: int) -> dict[str, Any]:
    """라운드의 시도 기록을 읽는다. 없거나 읽지 못하면 빈 기록이다."""
    data = read_json(h.paths.round_dir(r) / STRANDS_BOOK)
    book = data if isinstance(data, dict) else {}
    book.setdefault("steps", 0)
    book.setdefault("tries", {})
    book.setdefault("artifacts", [])
    book.setdefault("restarts", {})
    book.setdefault("together", False)
    book.setdefault("open", {})       # 마지막 단계로 되돌린 아티팩트: 다음 빌드가 그 아티팩트를 더 찾지 않아야 남긴다
    book.setdefault("closed", [])     # 되돌림이 아무것도 설명하지 못해 이 라운드에서 더 다루지 않는 아티팩트
    return book


def _write_book(h: _Holder, r: int, book: dict[str, Any]) -> None:
    """라운드의 시도 기록을 파일에 쓴다. 중단됐다가 재개해도 시도 횟수를 이어서 센다."""
    write_json_atomic(h.paths.round_dir(r) / STRANDS_BOOK, book)


def _hit_key(hit: "_Hit") -> str:
    """시도 기록에서 아티팩트 하나를 가리키는 키(``g:a|버전``)를 만든다. 아티팩트마다 시도 횟수를 센다."""
    return f"{ga_key(hit.x)}|{version_key(hit.v)}"


def _bound_reached(h: _Holder, r: int, hit: "_Hit", book: dict[str, Any]) -> str:
    """제안을 되돌리고 다시 빌드하는 일을 더 해도 되는지 본다. 끝없이 반복하지 않게 하는 상한이다.
    상한에 이르렀으면 어느 상한인지 문장으로 반환한다. 빈 문자열이면 더 해 봐도 된다.

    Fix list 4, J1 rule 3 (does not rely on rules 1 and 2): at most `TRIES_PER_ARTIFACT` tries whose build this run
    saw per stranded artifact (`tries`, counted when a try is settled or undone and for a final step); at most as
    many stranded artifacts as the round has proposals (`artifacts`); at most `4 × proposals + 4` steps of any kind
    in the round (`steps`: every put-back and every apply-again, a restart included)."""
    plan = h.load_plan(r)
    n = max(1, len(plan.proposals) if plan else 1)
    key = _hit_key(hit)
    if int(book["tries"].get(key, 0)) >= TRIES_PER_ARTIFACT:
        return f"tries per stranded artifact ({TRIES_PER_ARTIFACT})"
    if key not in book["artifacts"] and len(book["artifacts"]) >= n:
        return f"stranded artifacts per round ({n})"
    if int(book["steps"]) >= 4 * n + 4:
        return f"steps per round ({4 * n + 4})"
    return ""


def _trial_proposals(h: _Holder, r: int) -> list[Proposal]:
    """이 라운드에서 시험 삼아 되돌려 둔 제안(``D_STRANDS_TRIAL``)을 계획 순서로 반환한다.
    다음 빌드의 결과를 보고 되돌린 것을 확정하거나 다시 적용한다."""
    plan = h.load_plan(r)
    return [x for x in (plan.proposals if plan else []) if x.decision == D_STRANDS_TRIAL]


def _trial_ids(h: _Holder, r: int) -> set[str]:
    return {x.id for x in _trial_proposals(h, r)}


def _is_trial(x: Residual) -> bool:
    """시험 삼아 되돌린 제안 때문에 임시로 남긴 항목이면 True를 반환한다. 확정되기 전에는 없어질 수 있다."""
    return (x.facts or {}).get("trial") == "true"


def _settle_trial(h: _Holder, r: int) -> None:
    """되돌려 본 제안의 빌드가 그 아티팩트로 더는 실패하지 않았다. 되돌린 것을 확정한다(decision ``D_STRANDS``).
    되돌려 본 제안이 없으면 아무것도 하지 않는다."""
    plan = h.load_plan(r)
    if plan is None or not any(x.decision == D_STRANDS_TRIAL for x in plan.proposals):
        return
    for x in plan.proposals:
        if x.decision == D_STRANDS_TRIAL:
            x.decision = D_STRANDS
    # 계획을 먼저 쓴다. 그 사이에 끝나면 재개가 표시만 남은 항목을 확정한다(_reconcile_trials)
    write_json_atomic(h.paths.plan(r), plan.to_dict())
    for x in h.state.residuals:
        if _is_trial(x):
            x.facts = {k: v for k, v in x.facts.items() if k != "trial"}
    h.save()


def _trial_matches(h: _Holder, hit: _Hit) -> bool:
    """되돌려 본 제안이 지금 실패와 같은 아티팩트(같은 g:a와 목표 버전) 때문이었으면 True를 반환한다.
    True면 되돌려도 같은 실패가 남은 것이다. False면 앞의 실패는 없어졌으므로 되돌린 것을 확정한다."""
    return any(_is_trial(x) and ga_key(x.facts.get("stranded", "")) == ga_key(hit.x)
               and (not hit.v or version_key(x.facts.get("target", "")) == version_key(hit.v))
               for x in h.state.residuals)


def _time_for_try(h: _Holder, outcome: Any) -> bool:
    """한 번 더 되돌려 보고 빌드할 시간이 있는지 본다. 제한 시간이 없으면 True다.
    남은 시간이 예비 시간과 빌드 두 번(되돌려 본 빌드, 모두 되돌린 빌드)보다 적으면 False다."""
    left = h.time_left()
    if left is None:
        return True
    one = max(float(getattr(outcome, "seconds", 0) or 0), 60.0)
    return left >= FIX_RESERVE_MIN_SECONDS + 2 * one


def _strand_passes(h: _Holder, r: int, cand: Path, outcome: Any) -> tuple[str | None, Any]:
    """다른 아티팩트를 남긴 실패가 남아 있는 동안 제안을 되돌리고 다시 빌드한다. ``_take_back_no_hint``와 같은 모양으로 반환한다.
    되돌려 본 빌드가 같은 아티팩트로 다시 실패하면 그 제안을 되살리고 다음 묶음을 되돌려 본다.

    Fix list 2, G1: for one stranded X:V with `same` S (X's groupId) and `rest` R, the tries are
    1. without S (decision `D_STRANDS_TRIAL`, residual facts `trial`); the rebuild no longer names X:V: S stays put
       back (`_settle_trial`);
    2. else S is applied again (journal `strands_artifact_applied_again`) and the candidate is built without R
       (on trial); no longer X:V: R stays put back, S has no residual and decision `auto`;
    3. else S and R go back together, as before fix list 1.
    S or R empty: one try, final at once; no time for a further try (`_time_for_try`): step 3 at once. A rebuild that
    passes, is tolerated, fails without naming X:V or names another artifact settles the trial first. State lives in
    the plan (decisions) and the residuals (`trial`, `put_back`), so a resume takes the steps up where they were.

    Fix list 3, H1: the undo of a try, the restore and their record are one step for a stop (`_put_back_stranding`
    with `undo`: the stop check comes first); a proposal on trial without its trial residual is never read as "the
    try helped" (`_reconcile_trials` applies it again and the tries go on from there).

    Fix list 4, J1: the round's book (`STRANDS_BOOK`) counts the steps; `together` (rule 2) makes every further
    step final; a bound (`_bound_reached`, rule 3) ends the put-back: trials are settled, journal
    `strands_artifact_bound`, and the failing candidate goes on as before this increment. Every pass of the loop
    either returns or makes a step that builds."""
    plan0 = h.load_plan(r)
    cap = 4 * max(1, len(plan0.proposals) if plan0 else 1) + 4
    passes = 0
    while True:
        passes += 1
        if passes > cap:
            # 기록과 상관없이 이 호출 안에서 지키는 상한이다. 단계가 저장되지 않아도 고리는 여기서 끝난다
            return _end_tries(h, r, outcome, "", f"passes in one call ({cap})")
        applied0 = set(h.round_state(r).applied)
        restored, changed = _reconcile_trials(h, r)
        if changed:
            h.save()
        if restored:
            if int(_book(h, r)["steps"]) >= cap:
                return _end_tries(h, r, outcome, "", f"steps per round ({_book(h, r)['steps']})")
            lost = restored - applied0
            ended, outcome = _apply_again(h, r, cand, restored,
                                          on_saved=lambda restored=restored, lost=lost: _count_restarts(h, r, restored,
                                                                                                        lost))
            if outcome is None:
                return ended, None
            continue
        if not outcome.ok and h.stop():
            # 중지 요청으로 빌드하지 않았거나 도중에 멈춘 빌드는 시도의 결과가 아니다. 그대로 두고 호출한 쪽이 멈춘다
            return None, outcome
        judged = _judge_settled(h, r, cand, outcome)
        if judged is not None:
            return judged
        if outcome.ok or _baseline_errors_only(h, r, outcome, cand):
            _settle_counted(h, r)
            return None, outcome
        hit = _stranded(h, r, cand, outcome)
        trial = _trial_ids(h, r)
        if trial and (not hit or not _trial_matches(h, hit)):
            # 되돌려 본 것이 그 아티팩트의 실패를 없앴다
            _settle_counted(h, r)
            trial = set()
            hit = _stranded(h, r, cand, outcome)
        if not hit:
            return None, outcome
        book = _book(h, r)
        key = _hit_key(hit)
        why = _bound_reached(h, r, hit, book)
        forced = False
        if why:
            if why.startswith("tries") and key not in book.get("finals", []):
                # 시도 횟수에 닿았지만 빌드가 아직 그 아티팩트를 찾는다. 모두 함께 되돌리는 마지막 단계를 한 번 한다
                forced = True
                h.journal({"event": "strands_artifact_bound", "round": r, "stranded": hit.x, "bound": why,
                           "then": "everything that names it goes back together"})
            else:
                return _end_tries(h, r, outcome, hit.x, why)
        same, rest = list(hit.same), list(hit.rest)
        both = [*same, *rest]
        alone = not forced and not book["together"] and _time_for_try(h, outcome)
        step_two = bool(trial) and trial == {p.id for p in same} and bool(rest) and alone
        step_one = not trial and bool(same) and bool(rest) and alone
        final = not step_one and not step_two
        # 이 단계의 상태를 저장한 뒤에만 센다. 저장 전에 끝나면 이 단계는 없었던 것이다
        decided = 1 if trial else 0
        hit_x, hit_v = hit.x, hit.v

        def count(book: dict[str, Any], key: str = key, final: bool = final, decided: int = decided,
                  hit_x: str = hit_x, hit_v: str = hit_v) -> None:
            if key not in book["artifacts"]:
                book["artifacts"].append(key)
            book["steps"] = int(book["steps"]) + 1
            book["tries"][key] = int(book["tries"].get(key, 0)) + decided + (1 if final else 0)
            if final:
                book.setdefault("finals", [])
                if key not in book["finals"]:
                    book["finals"].append(key)
                # 다음 빌드가 이 아티팩트를 아직 찾으면 이 되돌림은 아무것도 설명하지 못한 것이다(_judge_settled)
                book["open"][key] = {"x": hit_x, "v": hit_v}

        def on_saved(count: Callable[[dict[str, Any]], None] = count) -> None:
            _commit_book(h, r, count)
        if step_one:
            ended, outcome = _put_back_stranding(h, r, cand, outcome, hit, same, trial=True, on_saved=on_saved)
        elif step_two:
            ended, outcome = _put_back_stranding(h, r, cand, outcome, hit, rest, trial=True, restore=trial, undo=True,
                                                 on_saved=on_saved)
        else:
            # 한쪽만 있으면 그것을, 시간이 없거나 시도가 끝났으면 둘 다 함께 되돌린다
            ended, outcome = _put_back_stranding(h, r, cand, outcome, hit, both, restore=trial, undo=bool(trial),
                                                 on_saved=on_saved)
        if outcome is None:
            return ended, None


def _names(h: _Holder, cand: Path, outcome: Any, x: str, v: str) -> bool:
    """실패한 빌드가 아직 그 아티팩트(``x``, 목표 버전 ``v``)를 찾는다고 말하면 True를 반환한다.
    ``v``가 비어 있으면 버전 지정이 없다는 실패(경우 ii)를 본다."""
    if outcome.ok:
        return False
    from sbmig.build.log_parser import parse_maven_log
    from sbmig.core.models import ErrorKind
    text = _read_log(h, outcome) or str(outcome.summary or "")
    try:
        errors = parse_maven_log(text, h.project(cand))
    except Exception:  # noqa: BLE001 - 읽지 못하면 찾지 않는 것으로 본다
        return False
    g, _, a = x.partition(":")
    for e in errors:
        art = e.artifact
        if v and e.kind == ErrorKind.DEPENDENCY_RESOLUTION and art is not None and art.version \
                and ga_key(f"{art.group_id}:{art.artifact_id}") == ga_key(x) \
                and version_key(art.version) == version_key(v) and _not_found(text, g, a, art.version):
            return True
        if not v and e.kind == ErrorKind.POM_INVALID:
            m = _MISSING_VERSION.search(e.message or "")
            if m and ga_key(m.group("ga")) == ga_key(x):
                return True
    return False


def _judge_settled(h: _Holder, r: int, cand: Path, outcome: Any) -> tuple[str | None, Any] | None:
    """마지막 단계로 되돌린 아티팩트를 다음 빌드로 판단한다. 계속 이어 가면 None을 반환한다.
    빌드가 아직 그 아티팩트를 찾으면 그 아티팩트 때문에 되돌린 제안을 모두 다시 적용하고, 그 아티팩트를 이 라운드에서 닫는다.
    그 뒤의 빌드 결과는 이 규칙이 없을 때처럼 실패한 수정본의 흐름으로 넘긴다.

    Fix list 6, L1 (G1's rule at every settled step): `book["open"]` holds the artifacts a final step put back
    (the together step, the forced final step, the tries-over step, the short-on-time step, the single try). A build
    that passes or fails without naming X:V keeps the put-back (the entry leaves `open`). A build that still names
    it: every proposal put back for X:V in the round is applied again (decision `auto`, its residuals removed,
    journal `strands_artifact_explained_nothing`), X:V is closed for the round (`closed`, `_stranded` skips it), the
    candidate is made again with them and built once, and that outcome goes on as a failing candidate (the no-hint
    take-back, the fix loop, `candidate_build_failed`). The apply-again counts as a step after its save."""
    book = _book(h, r)
    if not book["open"]:
        return None
    still = {k: o for k, o in book["open"].items() if _names(h, cand, outcome, o["x"], o.get("v", ""))}
    if not still:
        _commit_book(h, r, lambda b: b.update(open={}))
        return None
    plan = h.load_plan(r)
    ids: set[str] = set()
    drop: list[Residual] = []
    for x in h.state.residuals:
        f = x.facts or {}
        if f.get("why") != "strands_artifact":
            continue
        for k, o in still.items():
            if ga_key(f.get("stranded", "")) == ga_key(o["x"]) and (
                    not o.get("v") or version_key(f.get("target", "")) == version_key(o["v"])):
                pids = [i for i in _put_back_ids(x) if plan is not None
                        and any(p.id == i and p.decision == D_STRANDS for p in plan.proposals)]
                if pids:
                    ids.update(pids)
                    drop.append(x)
    for k, o in still.items():
        h.journal({"event": "strands_artifact_explained_nothing", "round": r, "stranded": o["x"],
                   "version": o.get("v", ""), "proposals": sorted(ids),
                   "why": "the build without them still names the artifact"})
        log.info("remediation round %s: putting back %s did not stop the build asking for %s %s; they are applied "
                 "again and the failed candidate goes on as before", r, ", ".join(sorted(ids)) or "-", o["x"],
                 o.get("v", ""))

    def close(book: dict[str, Any]) -> None:
        book["steps"] = int(book["steps"]) + (1 if ids else 0)
        for k in still:
            if k not in book["closed"]:
                book["closed"].append(k)
            book["open"].pop(k, None)
    if not ids:
        # 그 제안은 이미 다시 적용되어 있다(저장 뒤에 끊긴 재개). 닫기만 한다
        _commit_book(h, r, close)
        return None, outcome
    h.state.residuals = [x for x in h.state.residuals if not any(x is d for d in drop)]
    ended, again = _remake_without(h, r, cand, set(), D_STRANDS, STRANDS_LOG, "the version(s) applied again",
                                   restore=ids, on_saved=lambda: _commit_book(h, r, close))
    if again is None:
        return ended, None
    return None, again


def _settle_counted(h: _Holder, r: int) -> None:
    """시험 삼아 되돌린 제안을 확정하고 아티팩트별 시도 횟수를 하나 늘린다.
    되돌린 뒤의 빌드가 통과했거나 앞의 실패가 없어졌을 때 호출한다. 되돌려 본 제안이 없으면 아무것도 하지 않는다."""
    keys = {f"{ga_key(x.facts.get('stranded', ''))}|{version_key(x.facts.get('target', ''))}"
            for x in h.state.residuals if _is_trial(x)}
    if not keys and not _trial_ids(h, r):
        return
    _settle_trial(h, r)

    def change(book: dict[str, Any]) -> None:
        for k in keys:
            book["tries"][k] = int(book["tries"].get(k, 0)) + 1
    # 확정한 상태를 저장한 뒤에 센다
    _commit_book(h, r, change)


def _end_tries(h: _Holder, r: int, outcome: Any, stranded: str, why: str) -> tuple[str | None, Any]:
    """시도의 상한에 닿았다. 되돌려 보던 것은 확정하고, 실패한 수정본은 이 규칙이 생기기 전의 흐름으로 넘긴다."""
    h.journal({"event": "strands_artifact_bound", "round": r, "stranded": stranded, "bound": why})
    log.warning("remediation round %s: the put-back of rule 3b stops at its bound (%s); the failed candidate goes on "
                "as before", r, why)
    _settle_trial(h, r)
    return None, outcome


def _undo_trial(h: _Holder) -> None:
    """되돌려 본 제안이 남긴 조치하지 못한 항목을 지운다. 그 제안은 되살리거나 다른 제안과 함께 다시 되돌린다."""
    h.state.residuals = [x for x in h.state.residuals if not _is_trial(x)]


TRY_LOG = "build-put-back-try{k}.log"         # 도움이 되지 않아 되살린 시도의 빌드 로그(rounds/<r>/ 아래, 시도 순서)


def _keep_try_log(h: _Holder, r: int) -> str:
    """되살린 시도의 빌드 로그를 ``build-put-back-try<k>.log``로 옮겨 남긴다. 옮긴 로그의 실행 폴더 기준 경로를 반환한다.
    로그가 없으면 빈 문자열이다."""
    rd = h.paths.round_dir(r)
    src = rd / STRANDS_LOG
    if not src.is_file():
        return ""
    k = 1
    while (rd / TRY_LOG.format(k=k)).exists():
        k += 1
    dst = rd / TRY_LOG.format(k=k)
    try:
        fsops.replace(src, dst)
    except OSError:
        log.warning("remediation round %s: the log of the try was not kept (%s)", r, src)
        return ""
    # Maven의 캐시된 실패 뒤에 -U로 다시 한 빌드의 로그도 그 시도와 함께 남긴다
    retry = src.with_name(f"{src.stem}-U{src.suffix}")
    if retry.is_file():
        try:
            fsops.replace(retry, dst.with_name(f"{dst.stem}-U{dst.suffix}"))
        except OSError:
            log.warning("remediation round %s: the retry log of the try was not kept (%s)", r, retry)
    return h.rel(dst)


def _put_back_ids(x: Residual) -> list[str]:
    """조치하지 못한 항목이 어느 제안을 되돌려서 생겼는지 제안 ID로 반환한다(facts ``put_back``).
    다른 아티팩트를 찾지 못하게 만들어 되돌린 제안의 항목에만 있다. 그 밖의 항목이면 빈 목록이다."""
    f = x.facts or {}
    if f.get("why") != "strands_artifact":
        return []
    return [i for i in str(f.get("put_back", "")).split(",") if i]


def _reconcile_trials(h: _Holder, r: int) -> tuple[set[str], bool]:
    """계획의 되돌림 표시를 저장한 상태에 맞춘다. (다시 적용할 제안, 바꾼 것이 있는지)를 반환한다.
    되돌려 보는 중인 제안에 그 항목이 없으면 도움이 됐다고 보지 않는다. 그 제안을 다시 적용하고 시도를 이어 간다.

    Fix lists 3 (H1) and 4 (J1, J2). The steps of rule 3b write the plan first and then save the state, so a saved
    state always says what the plan should say; this makes the plan follow it for every proposal of the round that
    the plan or a residual marks as put back: a trial residual (`trial`, `put_back`) → `D_STRANDS_TRIAL`, an
    ordinary rule-3b residual → `D_STRANDS`, neither → `auto` (the step the plan was ahead of never happened: the
    proposal is applied again; its try's log is kept). Rule 2: each such apply-again counts in the round's book
    (`restarts`); a proposal applied again more than `RESTARTS_PER_PROPOSAL` times sets `together` (the tries are
    over: everything that names the artifact goes back in one step), journal `strands_artifact_tries_over`.
    The caller saves the state, then counts the apply-again (`_count_restarts`, fix list 5 K1: a step counts only
    once its state is saved) and makes the candidate again."""
    plan = h.load_plan(r)
    if plan is None:
        return set(), False
    trial_ids: set[str] = set()
    final_ids: set[str] = set()
    for x in h.state.residuals:
        ids = set(_put_back_ids(x))
        (trial_ids if _is_trial(x) else final_ids).update(ids)
    changed = False
    restored: set[str] = set()
    for x in plan.proposals:
        if x.decision not in (D_STRANDS, D_STRANDS_TRIAL) and x.id not in trial_ids | final_ids:
            continue
        want = D_STRANDS_TRIAL if x.id in trial_ids else D_STRANDS if x.id in final_ids else D_AUTO
        if x.decision == want:
            continue
        if want == D_AUTO:
            restored.add(x.id)
        x.decision = want
        changed = True
    if not changed:
        return set(), False
    write_json_atomic(h.paths.plan(r), plan.to_dict())
    if restored:
        h.journal({"event": "strands_artifact_applied_again", "round": r, "proposals": sorted(restored),
                   "why": "the try was not recorded", **({"log": lg} if (lg := _keep_try_log(h, r)) else {})})
    return restored, True


def _apply_again(h: _Holder, r: int, cand: Path, restored: set[str],
                 on_saved: Callable[[], None] | None = None) -> tuple[str | None, Any]:
    """다시 적용하기로 한 제안을 넣어 수정본을 다시 만들고 빌드한다. ``_remake_without``와 같은 모양으로 반환한다."""
    return _remake_without(h, r, cand, set(), D_STRANDS, STRANDS_LOG,
                           "the version(s) applied again", restore=restored, on_saved=on_saved)


def _commit_book(h: _Holder, r: int, change: Callable[[dict[str, Any]], None]) -> None:
    """시도 기록을 읽어 ``change``로 고친 뒤 쓴다. 단계의 상태를 저장한 뒤에만 부른다."""
    book = _book(h, r)
    change(book)
    _write_book(h, r, book)


def _count_restarts(h: _Holder, r: int, restored: set[str], lost: set[str] | None = None) -> None:
    """다시 적용한 제안을 기록에 센다. 그 상태를 저장한 뒤에만 부른다.
    상태가 그 제안을 빼고 있었는데 기록이 없었던 경우만 규칙 2의 다시 시작으로 센다. 두 번째면 모두 함께 되돌린다.

    Fix list 5, K1: `lost` = the restored proposals the saved state had taken out of the candidate (a record that
    was lost, rule 2). A proposal the state still had applied only means the plan was ahead of a step a kill lost:
    that is a step that was never taken, not a restart; it counts as a step for the steps bound only."""
    if not restored:
        return
    lost = set(restored) if lost is None else set(lost)

    def change(book: dict[str, Any]) -> None:
        book["steps"] = int(book["steps"]) + 1
        for i in sorted(lost):
            book["restarts"][i] = int(book["restarts"].get(i, 0)) + 1
        if not book["together"] and any(int(book["restarts"][i]) > RESTARTS_PER_PROPOSAL for i in lost):
            book["together"] = True
            h.journal({"event": "strands_artifact_tries_over", "round": r, "proposals": sorted(restored),
                       "why": "a try was not recorded twice"})
    _commit_book(h, r, change)


_TARGET_HEAD = re.compile(r"^build target (?P<t>\S+):\s*$", re.M)


def _failed_target(h: _Holder, outcome: Any) -> str | None:
    """빌드 대상이 여럿이면 실패한 빌드 대상을 반환한다. 대상이 하나 이하면 None이다(모든 제안이 그 빌드에 있다).
    실패한 대상을 알 수 없으면 빈 문자열을 반환한다. 그러면 어떤 제안도 되돌리지 않는다.

    `ServerMaven.package` stops at the first failing target and starts its summary with "build target <t>:"."""
    targets = list(getattr(h.state, "build_targets", None) or [])
    if len(targets) <= 1:
        return None
    m = _TARGET_HEAD.search(str(getattr(outcome, "summary", "") or ""))
    return posixpath.normpath(m.group("t")) if m else ""


def _in_target(p: Proposal, target: str) -> bool:
    """제안이 고친 pom이나 모듈 가운데 하나라도 빌드 대상 폴더 안에 있으면 True를 반환한다.
    빌드 대상이 여럿일 때 실패한 대상과 상관없는 제안을 되돌리지 않으려고 확인한다.
    ``target``이 빈 문자열이면 어느 대상이 실패했는지 모르는 것이라 항상 False다."""
    if not target:
        return False
    if target == ".":
        return True
    places = [posixpath.dirname(e.pom) or "." for e in p.edits] + [m for m in [*p.modules, *p.also_modules]]
    for q in places:
        q = posixpath.normpath(q)
        if q == target or q.startswith(target + "/"):
            return True
    return False


def _own_descriptor_failed(raw: str, p: Proposal) -> bool:
    """Maven이 제안 자신의 아티팩트를 목표 버전에서 읽지 못했다고 말하면 True를 반환한다. 그 밑에 찾지 못한 것은 남은 아티팩트가 아니다."""
    g, _, a = p.ga.partition(":")
    c = re.escape(g) + ":" + re.escape(a) + r"(?::[\w.\-]+){0,2}:" + re.escape(p.to_version) + r"(?![\w.\-])"
    return re.search(r"Failed to read artifact descriptor for " + c, raw, re.I) is not None


_HELP_TAIL = re.compile(r"\s*->\s*\[Help \d+\]\s*$")


def _newest_listed(h: _Holder, ga: str) -> str:
    """저장소에 있는 ``ga``의 버전 중 가장 새 릴리스를 반환한다.
    새 버전이 없는 아티팩트 때문에 제안을 되돌렸을 때, 어디까지 나와 있는지 사유에 함께 쓴다.
    목록을 얻지 못하거나 릴리스가 없으면 빈 문자열이고 사유에서 그 부분을 뺀다."""
    from .planner import _newest_release
    g, _, a = ga.partition(":")
    try:
        return _newest_release(list(h.c.versions.versions(g, a) or []))
    except Exception:  # noqa: BLE001 - 목록을 얻지 못하면 괄호를 쓰지 않는다
        log.debug("remediation: the versions of %s were not listed", ga, exc_info=True)
        return ""


def _items_behind(h: _Holder, r: int, p: Proposal) -> list[Any]:
    """부모나 BOM을 올린 제안이 실제로 고치려던 취약한 라이브러리를 인벤토리에서 찾아 반환한다.
    그 제안을 되돌리면 부모나 BOM이 아니라 이 라이브러리들이 조치하지 못한 항목으로 남는다.
    빈 목록이면 찾지 못한 것이고, 제안 자체를 남은 항목으로 기록한다.

    Fix list 1, F3: the residual of a put-back parent / BOM raise is the item behind its `finding_ids`, as a proposal
    that was never made would leave it."""
    data = read_json(h.paths.round_dir(r) / "inventory.json")
    if not isinstance(data, dict) or not p.finding_ids:
        return []
    ids = set(p.finding_ids)
    return [it for it in Inventory.from_dict(data).items
            if ids & set(it.finding_ids or []) and ga_key(it.ga) != ga_key(p.ga)]


def _strand_detail(p: Proposal, hit: _Hit, m: str, others: list[str], via: str = "") -> str:
    """되돌린 제안 하나의 조치하지 못한 이유 문장(영어)을 만든다. ``via``가 있으면 올린 부모 pom이나 BOM의 이름을 넣는다."""
    t, x = p.to_version, hit.x
    if hit.case == "not_found":
        if via:
            text = (STRANDS_NOT_FOUND_NEWEST_VIA.format(t=t, via=via, x=x, m=m) if m
                    else STRANDS_NOT_FOUND_VIA.format(t=t, via=via, x=x))
        else:
            text = STRANDS_NOT_FOUND_NEWEST.format(t=t, x=x, m=m) if m else STRANDS_NOT_FOUND.format(t=t, x=x)
    else:
        text = STRANDS_UNMANAGED_VIA.format(t=t, via=via, x=x) if via else STRANDS_UNMANAGED.format(t=t, x=x)
    return text + (STRANDS_TOGETHER.format(o=", ".join(others)) if others else "")


def _put_back_stranding(h: _Holder, r: int, cand: Path, outcome: Any, hit: _Hit, back: list[Proposal], *,
                        trial: bool = False, restore: set[str] | frozenset[str] = frozenset(),
                        undo: bool = False, on_saved: Callable[[], None] | None = None) -> tuple[str | None, Any]:
    """다른 아티팩트를 남긴 제안을 되돌리고 수정본을 다시 만들어 한 번 더 빌드한다. ``_take_back_no_hint``와 같은 모양으로 반환한다.
    ``trial``이면 되돌려 보는 것이고, ``restore``는 다시 적용할 제안이다.

    Contract v2.1z-el rule 3b: each proposal of `back` becomes a `manual_review` residual (detail `STRANDS_*`, the
    `_VIA` forms for a parent / BOM raise whose residual is the item behind it (F3, G2); facts `why=strands_artifact`,
    `target`, `stranded`, `newest` when the version source lists a release of the stranded artifact, `error`, `with`
    when several were put back together, `via`, and `trial: "true"` while on trial), journal
    `strands_artifact_applied_again` (proposals, stranded) when `restore` is given, `strands_artifact_put_back` per
    proposal and `strands_artifact_rebuilt` for the build of what is left (`_remake_without`, plan decision
    `D_STRANDS` or `D_STRANDS_TRIAL`, log `STRANDS_LOG`). A stop first: STOPPED as for any build."""
    st = h.state
    if h.stop():
        h.halt(STOPPED, R_STOP_REQUESTED, "build", f"stop requested during the round {r} candidate build")
        return None, None
    gone = {x.id for x in back}
    restore = set(restore) - gone
    kept_log = ""
    if undo:
        # 시도를 되살리고 기록하는 것은 한 단계다. 중지 확인은 이 앞에만 있고 다음 저장까지 끼어드는 것이 없다
        _undo_trial(h)
        kept_log = _keep_try_log(h, r)
    if restore:
        h.journal({"event": "strands_artifact_applied_again", "round": r, "proposals": sorted(restore),
                   "stranded": hit.x, **({"log": kept_log} if kept_log else {})})
    items = _inventory_items(h, r)
    m = _newest_listed(h, hit.x) if hit.case == "not_found" else ""
    residuals: list[Residual] = []
    for p in back:
        others = sorted({y.ga for y in back if y.ga != p.ga})
        error = hit.error
        h.journal({"event": "strands_artifact_put_back", "round": r, "proposal": p.id, "ga": p.ga,
                   "from": p.from_version, "to": p.to_version, "stranded": hit.x, "error": error,
                   **({"trial": True} if trial else {})})
        log.info("remediation round %s: the candidate build failed on %s; %s %s -> %s is put back%s and the round is "
                 "built again", r, hit.x, p.ga, p.from_version, p.to_version, " on trial" if trial else "")
        facts = {"why": "strands_artifact", "target": p.to_version, "stranded": hit.x, **({"newest": m} if m else {}),
                 **({"error": error} if error else {}), **({"with": ", ".join(others)} if others else {}),
                 "put_back": p.id, **({"trial": "true"} if trial else {})}
        it = items.get((ga_key(p.ga), version_key(p.from_version)))
        behind = [] if it is not None else _items_behind(h, r, p)
        if behind:
            # 부모나 BOM을 올린 제안이다. 남는 항목은 취약한 라이브러리이고 부모나 BOM은 사실(via)로 둔다
            detail = _strand_detail(p, hit, m, others, via=p.ga)
            for b in behind:
                mods = sorted(set(b.modules or []) & (set(p.modules) | set(p.also_modules))) or sorted(b.modules or [])
                residuals.append(Residual(
                    ga=b.ga, version=b.version, origin=b.origin, reason=R_MANUAL_REVIEW, detail=detail,
                    finding_ids=sorted(set(b.finding_ids or []) & set(p.finding_ids)) or list(b.finding_ids or []),
                    modules=mods, via=list(b.via or []), inhouse=sorted(set(b.inhouse or [])),
                    sources=[sc for sc in (b.sources or []) if not mods or sc.module in mods] or list(b.sources or []),
                    reported_version=b.reported_version or "", facts={**facts, "via": p.ga}))
            continue
        residuals.append(Residual(
            ga=p.ga, version=p.from_version, origin=it.origin if it is not None else "proposal", reason=R_MANUAL_REVIEW,
            detail=_strand_detail(p, hit, m, others), finding_ids=list(p.finding_ids),
            modules=sorted(set(p.modules) | set(p.also_modules)),
            sources=list(p.sources) or (list(it.sources or []) if it is not None else []),
            reported_version=(it.reported_version or "") if it is not None else "", facts=facts))
    _merge_residuals(st, residuals)
    ended, again = _remake_without(h, r, cand, gone, D_STRANDS_TRIAL if trial else D_STRANDS, STRANDS_LOG,
                                   "the version(s) that leave another artifact without a release", restore=restore,
                                   on_saved=on_saved)
    if again is None:
        return ended, None
    h.journal({"event": "strands_artifact_rebuilt", "round": r, "ok": bool(again.ok),
               "applied": list(h.round_state(r).applied), "put_back": sorted(gone)})
    return None, again


def _freeze_delivery(h: _Holder) -> str | None:
    """확정한 accepted/를 결과 ZIP으로 만든다.
    ZIP을 쓰지 못하면 이전 결과 ZIP이 그대로 남는다. ``_wrap``이 ``DeliveryNotWritten``을 받아 FAILED로 끝낸다."""
    st, p = h.state, h.paths
    # 조치 전과 같은 오류로 빌드가 실패한 변경이 들어 있으면 빌드로 확인한 결과 ZIP이 아니다
    tolerated = h.baseline_failed_tolerated and any(rs.committed and rs.build_tolerated for rs in st.rounds)
    h.install_delivery(lambda out: h.c.intake.freeze_delivery(p.accepted, out, st.round, h.paths_list), st.round,
                       build_ok=not tolerated, build_tolerated=tolerated)
    return "rescan"


def ivas_project_name(h: _Holder, label: str) -> str:
    """이 작업이 IVAS에 올릴 때 쓸 프로젝트 이름을 만든다. 틀은 ``remediation.ivas_project_name``이다.
    입력한 프로젝트명은 이관 보고서 제목과 같은 규칙으로 찾는다.

    Used only when a scan uploads: a stored receipt keeps the name it was uploaded with (the scan polls by ids)."""
    from sbmig.core.config import DEFAULT_IVAS_PROJECT_NAME

    from . import ivas as ivas_mod
    from .chain import web_project
    st = h.state
    entered = web_project(h.paths.root.parent, st.id, from_run_id=True)
    from .chain import SOURCE_NAME
    from .service import DEFAULT_UPLOAD_NAME
    # 이관에 이어 실행한 조치와 파일 이름 없이 올린 조치의 기본 이름은 모든 실행이 같이 쓴다. 그래서 작업 ID를 쓴다
    project = ivas_mod.name_project(entered, st.name, st.id, generic=(SOURCE_NAME, DEFAULT_UPLOAD_NAME))
    template = str(getattr(h.rcfg, "ivas_project_name", DEFAULT_IVAS_PROJECT_NAME) or DEFAULT_IVAS_PROJECT_NAME)
    return ivas_mod.project_name(template, project=project, remediation_id=st.id, label=label, created=st.created,
                                 prefix=str(getattr(h.rcfg, "ivas_project_prefix", "sbmig")))


def _rescan(h: _Holder) -> str | None:
    """확정한 결과 ZIP을 취약점 점검 시스템에 다시 올려 취약점이 없어졌는지 검사하고 평가 단계로 간다.
    검사한 파일이 결과 ZIP과 한 바이트라도 다르면 결과를 믿을 수 없으므로 실패로 끝낸다.
    검사가 끝나지 않았으면 미완료로 끝낸다. None이면 검사가 확인 대기로 멈춘 것이다."""
    st, p = h.state, h.paths
    r = st.round
    label = f"final-r{r}"
    if st.delivery is None or not p.delivery_zip.is_file():
        return h.finish(FAILED, R_ZIP_HASH_MISMATCH, "the delivery ZIP is missing")
    # 재검사한 ZIP이 확정한 바이트와 같아야 검사 결과가 결과 ZIP에 대한 것이 된다
    if sha256_file(p.delivery_zip) != st.delivery.sha256:
        return h.finish(FAILED, R_ZIP_HASH_MISMATCH, "the delivery ZIP changed after it was frozen")
    name = ivas_project_name(h, label)
    res = h.scan("rescan", label, p.delivery_zip, st.delivery.sha256, name)
    if res is None:
        return None
    h.round_state(r).scan_label = label
    st.final_scan = h.rel(p.scan(label))
    h.mark_scanned()
    write_json_atomic(p.delivery_json, st.delivery.to_dict())
    if R_ZIP_HASH_MISMATCH in res.incomplete_reasons or (res.zip_sha256 and res.zip_sha256 != st.delivery.sha256):
        return h.finish(FAILED, R_ZIP_HASH_MISMATCH, "IVAS scanned a ZIP whose sha256 differs from the delivery ZIP")
    if not res.complete:
        return h.finish(INCOMPLETE, R_SCAN_INCOMPLETE, "final scan incomplete: " + ", ".join(res.incomplete_reasons))
    return "evaluate"


def _evaluate(h: _Holder) -> str | None:
    """마지막 검사 결과를 보고 한 라운드를 더 할지, 성공이나 미완료로 끝낼지 정한다.
    - 취약점이 남았고 이번 라운드를 확정했고 라운드가 남았으면 인벤토리 단계로 돌아간다
    - 빌드, 검사, 결과 ZIP에 문제가 없고 남은 항목도 없으면 성공이다
    - 하나라도 걸리면 미완료이고, 걸린 이유를 모두 기록한다. 첫 번째가 대표 이유다"""
    st = h.state
    final = h.load_scan(st.final_scan)
    complete = final is not None and final.complete
    # 남은 취약점은 조치 대상만 센다. ignore_actions 코드의 항목은 성공 판단과 다음 라운드 판단에 넣지 않는다
    remaining = len(h.split(final)[0]) if complete else 0
    last = next((rs for rs in st.rounds if rs.round == st.round), None)
    committed_last = bool(last and last.committed)
    max_rounds = int(h.rcfg.max_rounds)
    if complete and remaining and committed_last and st.round < max_rounds:
        st.round += 1
        h.journal({"event": "next_round", "round": st.round, "remaining": remaining})
        return "inventory"

    reasons: set[str] = set()
    if (st.baseline_build is None or not st.baseline_build.ok) and not (h.baseline_failed_tolerated and h.nothing_unconfirmed):
        # 조치 전 빌드 실패를 받아들인 실행은 빌드로 확인하지 못한 변경이 있을 때만 이 사유를 둔다
        reasons.add(R_BASELINE_BUILD_FAILED)
    for rs in st.rounds:
        if rs.applied and not (rs.build is not None and (rs.build.ok or rs.build_tolerated) and rs.committed):
            reasons.add(R_CANDIDATE_BUILD_FAILED)
    if not complete:
        reasons.add(R_SCAN_INCOMPLETE)
    if st.delivery is None or final is None or final.zip_sha256 != st.delivery.sha256:
        reasons.add(R_ZIP_HASH_MISMATCH)
    if st.delivery is not None:
        # scanned 필드가 없는 이전 state를 재개해도 같은 규칙으로 다시 계산한다
        h.mark_scanned()
        if not st.delivery.build_ok and not st.delivery.build_tolerated:
            reasons.add(R_CANDIDATE_BUILD_FAILED)
        elif not st.delivery.scanned:
            reasons.add(R_ZIP_HASH_MISMATCH if complete else R_SCAN_INCOMPLETE)
    if files_reported(h.file_mode):
        # 설정이 생기기 전이나 count 모드에서 만든 파일 컴포넌트 항목은 report 모드에서 남은 항목이 아니다
        dropped = [x for x in st.residuals if is_file_residual(x)]
        if dropped:
            st.residuals = [x for x in st.residuals if not is_file_residual(x)]
            h.journal({"event": "file_residuals_dropped", "residuals": len(dropped)})
    residual_reasons = [x.reason or R_MANUAL_REVIEW for x in st.residuals]
    reasons.update(residual_reasons)
    if remaining:
        reasons.add(R_RESIDUAL_FINDINGS)
        if committed_last and st.round >= max_rounds:
            reasons.add(R_ROUNDS_EXHAUSTED)
    ordered = [x for x in (R_BASELINE_BUILD_FAILED,) + _REASON_ORDER if x in reasons]
    ordered += sorted(x for x in reasons if x not in ordered and x != R_ROUNDS_EXHAUSTED)
    if R_ROUNDS_EXHAUSTED in reasons:
        ordered.append(R_ROUNDS_EXHAUSTED)
    if h.baseline_failed_tolerated:
        st.message = tolerated_message(st)
    if not ordered:
        if not h.baseline_failed_tolerated:
            st.message = ""
        return h.finish(SUCCEEDED, "", reasons=[])
    return h.finish(INCOMPLETE, ordered[0], reasons=ordered)


# 조치 전 빌드 실패를 받아들인 실행이 끝날 때 state.message의 앞부분. i18n의 한국어 규칙과 보고서가 이 문장을 알아본다
TOLERATED_HEAD = "the project did not build before the remediation either"


def tolerated_message(st: RemediationState) -> str:
    """조치 전 빌드 실패를 받아들인 실행의 결과를 설명하는 영어 문장을 만든다.
    버전을 바꿨는지, 바꿨다면 그 변경을 빌드로 확인했는지에 따라 문장이 다르다.
    빌드로 확인하지 못했으면 원래 있던 오류에서 멈췄고 새 오류는 없었다고 알린다.

    The English sentence of a run whose failed baseline build was tolerated: the baseline's error count, whether
    versions were changed and scanned again, that no build confirmed them, and what the comparison showed."""
    cmps = [rs.build_compare for rs in st.rounds if rs.committed and rs.build_tolerated and rs.build_compare]
    base_n = cmps[-1].get("baseline_errors") if cmps else None
    head = TOLERATED_HEAD + (f" ({base_n} error(s) in baseline/build.log)" if isinstance(base_n, int) else "")
    if not cmps:
        if any(rs.committed for rs in st.rounds):
            return f"{head}; the changed versions were built and scanned again"
        return f"{head}; no version was changed, so there was nothing for a build to confirm"
    last = cmps[-1]
    return (f"{head}; the changed versions were scanned again, but no build confirmed them: the candidate build "
            f"stopped at the same errors as the baseline build ({last.get('candidate_errors')} error(s), none new)")


def _report(h: _Holder) -> str | None:
    """마지막 단계. 결과가 무엇이든 보고서(``report.md``, ``report.json``)를 쓴다.
    도중에 끝난 수정 루프가 있으면 그 LLM 사용량을 먼저 정리해 보고서에 넣는다."""
    from . import report as report_mod  # report.py는 그래프에서만 쓰므로 여기서 import한다
    for rs in list(h.state.rounds):
        # 빌드 노드를 다시 거치지 않고 끝난 실행에도 중간에 끝난 수정 루프의 LLM 사용량이 빠지지 않게 한다
        try:
            _settle_leftover_loop(h, rs.round)
        except Exception:  # noqa: BLE001 - 사용량 정리가 보고서를 막지 않게 한다
            log.warning("remediation round %s: a leftover fix loop folder was not settled", rs.round, exc_info=True)
    # 위험도 경계값이다. 화면 표시에만 쓰므로 정책 해시에 넣지 않는다. 이전 설정 객체에 없으면 기본값을 쓴다
    severity = (getattr(h.rcfg, "severity_red", 9.0), getattr(h.rcfg, "severity_orange", 7.0),
                getattr(h.rcfg, "severity_yellow", 4.0))
    report_mod.write_report(h.state, h.paths, ignore_actions=sorted(h.ignored_codes),
                            inhouse_message=getattr(h.rcfg, "inhouse_message", None), severity=severity,
                            inhouse=inhouse_keys(h.cfg), file_components=h.file_mode)
    return None


_NODE_FNS: dict[str, Callable[[_Holder], str | None]] = {
    "baseline_build": _baseline_build, "baseline_scan": _baseline_scan, "inventory": _inventory, "plan": _plan,
    "apply": _apply, "build": _build, "freeze_delivery": _freeze_delivery, "rescan": _rescan, "evaluate": _evaluate,
    "report": _report,
}


def _without_report_note(message: str) -> str:
    """상태 메시지 끝에 붙은 보고서 실패 문장(`` | report not written: …``)을 뗀 메시지를 반환한다.

    The note the report node appends once when it fails is always the message's tail (later changes prepend); it is
    removed when the report is written on a later entry, so neither the state nor the new report keeps it."""
    text = message or ""
    cut = text.find(f" | {REPORT_NOT_WRITTEN}")
    if cut >= 0:
        return text[:cut]
    return "" if text.startswith(REPORT_NOT_WRITTEN) else text


# ---------------------------------------------------------------------------- graph
def _wrap(name: str, h: _Holder) -> Callable[[RemediationGraphState], dict]:
    """노드 함수에 노드 경계 처리를 덧붙인 함수를 반환한다.
    순서는 중지 확인 -> RUNNING 저장, node_start -> 노드 실행 -> node_end 저장이다.
    예외가 나면 FAILED internal_error로 바꾸고 보고서 노드로 간다. 대기 상태로 멈추면 보고서 없이 그래프를 끝낸다."""
    fn = _NODE_FNS[name]

    def node(gs: RemediationGraphState) -> dict:
        st = h.state
        if name == "report":
            # 보고서는 끝 상태에서만 실행한다. 여기서 실패해도 보고서로 다시 돌아가지 않는다
            h.journal({"event": "node_start", "node": name, "round": st.round})
            # report.json이 저장되는 state.json과 같도록 시각과 노드를 먼저 정한다. 저장할 때 시각을 다시 찍지 않는다
            before, before_msg = st.updated, st.message
            # 앞선 진입에서 붙인 보고서 실패 문장은 이번에 보고서를 쓰면 맞지 않는다. 떼고 쓴다
            st.message = _without_report_note(st.message)
            st.node, st.next_node, st.updated = name, "report", _now()
            try:
                fn(h)
            except Exception as e:  # noqa: BLE001 - 보고서 실패가 끝 상태를 덮어쓰지 않게 한다
                log.error("report node failed: %s", scrub_message(traceback.format_exc(), h.paths.root, 20000))
                if REPORT_NOT_WRITTEN in (before_msg or ""):
                    # 앞선 진입에서 이미 실패를 기록했다. 문장을 다시 붙이지 않고 시각도 그대로 둔다
                    st.message, st.updated = before_msg, before
                else:
                    st.message = (st.message + " | " if st.message else "") + \
                        scrub_message(f"{REPORT_NOT_WRITTEN}: {type(e).__name__}: {e}", h.paths.root)
                    st.updated = _now()
            h._save(st)
            h.journal({"event": "node_end", "node": name, "status": st.status})
            return {"node": name, "halt": True, "next": END, "round": st.round}
        if h.stop() or st.stop_requested:
            h.halt(STOPPED, R_STOP_REQUESTED, name, f"stop requested before node {name}")
            h.save()
            h.journal({"event": "stopped", "node": name})
            return {"node": name, "halt": True, "next": END, "round": st.round}
        st.status, st.node, st.next_node = RUNNING, name, name
        h.save()
        h.journal({"event": "node_start", "node": name, "round": st.round})
        try:
            nxt = fn(h)
        except Exception as e:  # noqa: BLE001 - 노드의 예상 못 한 오류도 보고서까지 간다
            # 예외 메시지에 URL 자격 증명 같은 비밀 값이 있을 수 있다. traceback도 마스킹한 뒤 로그에 기록한다
            log.error("remediation node %s failed: %s", name, scrub_message(traceback.format_exc(), h.paths.root, 20000))
            if isinstance(e, (DeliveryNotWritten, DeliveryRecordNotWritten)):
                # 예외 문장이 남은 결과 ZIP이나 이미 바뀐 새 결과 ZIP을 알려 준다. 그대로 메시지로 쓴다
                nxt = h.finish(FAILED, R_INTERNAL_ERROR, scrub_message(str(e), h.paths.root))
            elif isinstance(e, ScanSourceChanged):
                nxt = h.finish(FAILED, R_ZIP_HASH_MISMATCH, scrub_message(str(e), h.paths.root))
            else:
                reason = e.code if isinstance(e, NotReady) else R_INTERNAL_ERROR
                nxt = h.finish(FAILED, reason, scrub_message(f"{type(e).__name__}: {e}", h.paths.root))
        h.journal({"event": "node_end", "node": name, "status": st.status, "next": nxt, "round": st.round})
        if nxt is None:                       # 노드가 대기 상태로 멈춘 경우다
            h.save()
            return {"node": name, "halt": True, "next": END, "round": st.round}
        st.next_node = nxt
        h.save()
        return {"node": name, "halt": False, "next": nxt, "round": st.round}

    node.__name__ = name
    return node


def build_graph(holder: Any) -> Any:
    """``holder``를 쓰는 StateGraph를 만들어 컴파일한다.
    진입 노드 ``route``가 ``state.next_node``로 바로 건너뛴다. 그 뒤로 ``NODES``가 이어진다."""
    targets = {n: n for n in NODES}
    targets[END] = END

    def route(gs: RemediationGraphState) -> dict:
        st = holder.state
        nxt = st.next_node if st.next_node in NODES else NODES[0]
        if st.status in TERMINAL:
            nxt = END
        return {"id": st.id, "node": ROUTE, "round": st.round, "halt": False, "next": nxt}

    def router(gs: RemediationGraphState) -> str:
        return gs.get("next") or END

    g = StateGraph(RemediationGraphState)
    g.add_node(ROUTE, route)
    for n in NODES:
        g.add_node(n, _wrap(n, holder))
    g.add_edge(START, ROUTE)
    g.add_conditional_edges(ROUTE, router, targets)
    for n in NODES:
        g.add_conditional_edges(n, router, targets)
    return g.compile()


def run_remediation(state: RemediationState, paths: RunPaths, cfg: Any, components: Components, *,
                    save: Callable[[RemediationState], None], journal: Journal, stop: StopCheck,
                    remediation_only: bool = False) -> RemediationState:
    """취약점 조치 하나를 ``state.next_node``부터 실행한다.
    ``remediation_only``면 이관 없이 조치만 하는 실행이다. 수정 루프의 LLM 요청이 그 범위를 쓴다.
    끝 상태나 대기 상태(AWAITING_CONFIRMATION / STOPPED)가 되면 멈춘다.
    노드 경계마다 ``save``를 호출한다.
    - 이미 끝 상태면 결과 ZIP 기록과 남은 보고서만 맞추고 반환한다
    - 이전 버전이 남긴 승인 대기 상태면 아무것도 하지 않는다"""
    # 결과 ZIP을 바꾸던 중에 끝났으면 state를 디스크의 결과 ZIP과 먼저 맞춘다
    if recover_delivery(paths, state):
        save(state)
    # 승인을 기다리던 이전 버전의 작업은 끝난 작업처럼 다루고 아무것도 실행하지 않는다
    if state.status == LEGACY_AWAITING_APPROVAL:
        return state
    if state.status in TERMINAL:
        # 보고서 노드 도중에 끝난 작업이면 보고서만 쓴다
        repair_final(state, paths, cfg, save=save, journal=journal)
        return state
    _recover_accepted(paths)
    holder = _Holder(state, paths, cfg, components, save, journal, stop)
    # 조치만 하는 실행으로 시작한 state면 호출한 쪽이 알려 주지 않아도 그 범위를 쓴다
    holder.remediation_only = bool(remediation_only) or state.remediation_only
    if state.status in RESUMABLE or state.status == QUEUED:
        state.reason, state.message = "", ""
    if _stored_jdk_unusable(holder):
        return holder.state
    graph = build_graph(holder)
    max_rounds = int(getattr(cfg.remediation, "max_rounds", 3) or 3)
    limit = RECURSION_BASE + RECURSION_PER_ROUND * max(1, max_rounds)
    graph.invoke(RemediationGraphState(id=state.id, node="", round=state.round, halt=False, next=""),
                 config={"recursion_limit": limit})
    return holder.state


# 재개할 때 저장된 JDK를 쓸 수 없으면 남기는 상태 메시지(i18n 규칙 jdk_gone)
JDK_GONE = ("the JDK this run builds with (Java {m}) can no longer be used; the run does not go on with another JDK "
            "(the baseline and the candidates must be built with the same JDK)")
# 저장된 JDK 기록을 읽을 수 없을 때의 상태 메시지(i18n 규칙 jdk_record_bad)
JDK_RECORD_BAD = ("the JDK this run builds with cannot be read from its saved state; the run does not go on with "
                  "another JDK (the baseline and the candidates must be built with the same JDK)")


def _stored_jdk_unusable(h: _Holder) -> bool:
    """이어서 실행하는 작업의 저장된 JDK를 더 이상 쓸 수 없으면 FAILED ``not_ready``로 끝내고 True를 반환한다.
    처음 시작하는 작업(아직 실행한 노드가 없음)과 서버 JDK로 빌드하는 작업은 확인하지 않는다.
    끝낼 때 보고서를 쓴다. 다른 JDK로 바꿔 이어 가지 않는다.

    docs/INTERFACES.md "v2.1z-df". The check is `jdk.recheck` with the gateway's `mvn -v` probe."""
    st = h.state
    jdk = st.jdk
    if jdk is None:
        return False
    from .jdk import SETTING, recheck, record_problem
    bad = record_problem(jdk)
    if not bad and (not jdk.home or not st.node):
        return False
    why = bad or recheck(h.cfg, jdk, getattr(h.c.maven, "maven_probe", None))
    if not why:
        return False
    major = getattr(jdk, "major", None) if not bad else None
    home = getattr(jdk, "home", None) if not bad else None
    log.error("remediation %s: the stored JDK (Java %s, %s of %s) can no longer be used: %s; the run ends not_ready",
              st.id, major, home, SETTING, why)
    h.journal({"event": "remediation_jdk_unusable", "major": major, "home": home, "setting": SETTING, "why": why})
    h.finish(FAILED, R_NOT_READY, JDK_RECORD_BAD if bad else JDK_GONE.format(m=major))
    st.next_node = "report"
    h.save()
    write_pending_report(st, h.paths, h.cfg, save=h._save, journal=h._journal)
    return True


def report_written(paths: RunPaths, state: RemediationState) -> bool:
    """이 state로 보고서를 썼는지 확인한다. report.md가 있고 report.json에 담긴 ``updated``가 같으면 True다.

    The report node stamps `state.updated`, writes `fix.patch`, `report.json` (which embeds the state) and
    `report.md`, then saves the state without stamping again; so a report belongs to this state exactly when
    `report.md` exists and `report.json["state"]["updated"]` equals `state.updated`."""
    if not paths.report_md.is_file():
        return False
    data = read_json(paths.report_json)
    rec = data.get("state") if isinstance(data, dict) else None
    return isinstance(rec, dict) and rec.get("updated") == state.updated


def report_pending(paths: RunPaths, state: RemediationState) -> bool:
    """끝 상태로 보고서 노드에 들어갔지만 보고서를 다 쓰지 못한 작업인지 확인한다.

    A final status (`TERMINAL`) whose next node is `report` (every final status the graph saves) and whose report was
    not written for it (`report_written`): a kill during the report node. States that ended outside the graph (an
    intake rejection, a start that failed) never had a report node and are not pending."""
    return state.status in TERMINAL and state.next_node == "report" and not report_written(paths, state)


def write_pending_report(state: RemediationState, paths: RunPaths, cfg: Any, *,
                         save: Callable[[RemediationState], None], journal: Journal) -> bool:
    """보고서 노드 도중에 끝난 작업의 보고서를 쓴다. 합친 ``fix.patch``도 쓴다. 쓸 것이 없으면 False를 반환한다.

    Runs the report node once (`_report` through `_wrap`, so the same stamps and saves) for a `report_pending` state;
    nothing else of the graph runs. Called on the next entry of a run folder: `run_remediation` (in-process service,
    `chain._drive`) and `chain`'s entries for an existing state (`run_after_migration`, `run_only`, `resume`)."""
    if not report_pending(paths, state):
        return False
    log.warning("remediation %s: the report of the %s run was not written; writing it now", state.id, state.status)
    holder = _Holder(state, paths, cfg, None, save, journal, lambda: False)    # type: ignore[arg-type]
    holder.journal({"event": "report_rewritten", "status": state.status})
    _wrap("report", holder)(RemediationGraphState(id=state.id, node="", round=state.round, halt=False, next=""))
    return True


def repair_final(state: RemediationState, paths: RunPaths, cfg: Any, *, save: Callable[[RemediationState], None],
                 journal: Journal) -> bool:
    """끝 상태의 실행 폴더를 정리한다. 고친 것이 있으면 True를 반환한다.
    결과 ZIP을 바꾸던 기록이 남았으면 마저 맞춘다. 쓰지 못한 보고서가 있으면 쓴다.

    v2.1z-bo: `recover_delivery` (the state saved when it changed; journal `delivery_recovered`) then
    `write_pending_report`. The caller holds the run claim. The status, the reasons and the message are left as they
    are (the report node stamps `updated` and writes the report for this state)."""
    changed = recover_delivery(paths, state)
    if changed:
        save(state)
        try:
            journal({"remediation": state.id, "event": "delivery_recovered",
                     "round": state.delivery.round if state.delivery is not None else None})
        except Exception:  # noqa: BLE001 - 저널 한 줄 때문에 복구를 멈추지 않는다
            log.debug("journal line not written: delivery_recovered", exc_info=True)
    wrote = write_pending_report(state, paths, cfg, save=save, journal=journal)
    return changed or wrote


def final_repair_needed(paths: RunPaths, state: RemediationState) -> bool:
    """끝 상태인데 결과 ZIP 기록이나 보고서를 맞춰야 하는지 확인한다.

    A final state (`TERMINAL`) with a swap left half done (`delivery_swap_pending`) or a pending report
    (`report_pending`)."""
    return state.status in TERMINAL and (delivery_swap_pending(paths) or report_pending(paths, state))


# ---------------------------------------------------------------------------- service helpers
def verified_zip_path(paths: RunPaths, round: int) -> Path:
    """실패한 수정본이 result.zip을 차지할 때 라운드 ``round``의 검증한 ZIP을 복사해 둘 경로를 반환한다."""
    return paths.delivery_zip.with_name(f"result-r{int(round)}-verified.zip")


def find_verified_zip(paths: RunPaths) -> Path | None:
    """``delivery/result-r<k>-verified.zip``을 찾아 반환한다. 여럿이면 k가 가장 큰 것을 반환한다. 없으면 None이다."""
    folder = paths.delivery_zip.parent
    if not folder.is_dir():
        return None
    found = []
    for f in folder.glob("result-r*-verified.zip"):
        m = re.fullmatch(r"result-r([0-9]{1,4})-verified\.zip", f.name)
        if m and f.is_file() and not f.is_symlink():
            found.append((int(m.group(1)), f))
    return max(found)[1] if found else None


def new_state(remediation_id: str, name: str, cfg: Any, intake: IntakeResult, configs: list[str], *,
              policy_hash: str) -> RemediationState:
    """접수가 끝난 취약점 조치의 첫 state를 만든다. QUEUED, 라운드 1, 첫 노드부터 시작하고 정책 해시를 담는다."""
    now = _now()
    return RemediationState(id=remediation_id, name=name, status=QUEUED, created=now, updated=now, node="",
                            next_node=NODES[0], round=1, configs=list(configs or []), policy_hash=policy_hash,
                            intake=intake)


def can_resume(state: RemediationState) -> bool:
    """재개할 수 있는 state인지 확인한다. 확인 대기, 중지, 중단 상태이고 다음 노드가 알려진 노드여야 한다.

    A state an earlier version saved in `AWAITING_APPROVAL` never can (`approval_removed`)."""
    return state.status in RESUMABLE and state.next_node in NODES


def approval_removed(state: RemediationState) -> StateConflict | None:
    """이전 버전이 남긴 승인 대기 state면 재개를 거절하는 오류를 반환한다. 아니면 None을 반환한다.

    The refusal for a state an earlier version saved in `AWAITING_APPROVAL`: `StateConflict` (HTTP 409) with the
    English reason as its message and the Korean sentence of the page in `details["message_ko"]`; None otherwise."""
    if state.status != LEGACY_AWAITING_APPROVAL:
        return None
    return StateConflict(f"remediation {state.id}: {LEGACY_APPROVAL_MESSAGE}", status=state.status,
                         message_ko=LEGACY_APPROVAL_MESSAGE_KO)


def default_components(cfg: Any, journal: Journal | None = None) -> Components:
    """운영용 구성 요소 묶음을 만든다. IVAS, Maven, 저장소, 접수, 인벤토리, 계획, 적용, 수정 루프 구현을 연결한다.
    ``journal``을 주면 Maven 게이트웨이가 실행 환경 경고(``maven_project_config``)를 그 저널에 기록한다.
    버전 근거는 승인된 호스트(``ServerMaven.allowed_hosts``)의 저장소에서 온 것만 인정한다.

    Imported lazily so the graph module never depends on them at import time."""
    from . import apply as apply_mod
    from . import fixer as fixer_mod
    from . import intake as intake_mod
    from . import inventory as inventory_mod
    from . import ivas as ivas_mod
    from . import maven as maven_mod
    from . import planner as planner_mod
    settings = ivas_mod.ivas_settings(cfg)
    maven = maven_mod.ServerMaven(cfg, journal=journal)
    return Components(
        ivas=ivas_mod.IvasHttpClient(settings),
        scan=functools.partial(ivas_mod.run_scan, settings=settings),
        maven=maven,
        versions=planner_mod.RepositoryVersionSource(cfg, allowed_hosts=maven.allowed_hosts),
        intake=intake_mod,
        inventory=inventory_mod.build_inventory,
        plan=planner_mod.plan_round,
        apply=apply_mod,
        fixer=fixer_mod.RemediationFixer(),
    )
