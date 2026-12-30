"""최종 빌드가 통과한 뒤, 빌드가 저장소에서 받는 라이브러리와 같은 프로젝트 안 jar 파일을 지우고 다시 빌드해 확인하는 모듈.
확인하지 못한 것은 모두 되돌린다. 무엇을 지울지는 ``sbmig.restructure.jar_cleanup``이 정한다.

Contract "v2.1z-ex", part S. `run(orch, report, stop_after)` is called once by `Orchestrator.step_finish`, after the version
tidy and before the packaging check. No Exception leaves it; a KeyboardInterrupt / SystemExit is put back, recorded and raised
again. Record: `logs/removed-jars.json` = `RunReport.removed_jars`. At most
two confirming builds; when everything goes back one more build follows, so that the last build is always one of the tree
the run delivers. The fix loop, the error list and the KB never see these builds.

After a framework conversion (v2.1z-gf) the same removal and the same confirming build also take the jar files the
conversion copied and no pom of the result names (`copied_files`), also in a run `not_for` leaves out and when the
libraries of the build cannot be read."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import posixpath
import shutil
import tempfile
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from sbmig.core.models import BuildResult
from sbmig.core.stage import stage
from sbmig.core.workspace import logs_dir
from sbmig.restructure import jar_cleanup as jc

log = logging.getLogger(__name__)

RECORD_FILE = "removed-jars.json"
COMMIT = "jars: files the build takes from the repository removed"
PARTIAL_COMMIT = "jars: files the rebuild did not confirm put back"
COPIED_COMMIT = "jars: files the conversion copied and the result does not use removed"
REVERT_COMMIT = "jars: removed files put back"
LEFT_COMMIT = "jars: some removed files could not be put back"
FLAG_REMOVED = "bundled-jars-removed"
FLAG_UNCONFIRMED = "bundled-jars-unconfirmed"
# 지운 파일이나 고친 pom을 되돌리지 못한 상태와 그 플래그. 모두 되돌린 "unconfirmed"와 다르며 실행은 성공이 아니다
STATE_NOT_RESTORED = "not-restored"
FLAG_NOT_RESTORED = "bundled-jars-not-restored"
ARCHIVES = (".jar", ".war", ".ear", ".zip")
ASK_SECONDS = 5.0                       # 라이브러리가 원격 저장소에 있는지 물을 때 저장소 하나를 기다리는 시간
# 기록의 why에 들어가는 문장. 보고서가 한국어로 옮기므로 바꾸면 sbmig/report/i18n.py도 함께 바꾼다
WHY_TREE = "the libraries the build resolves could not be read from Maven"
WHY_ARTIFACTS = "the artifacts of the final build could not be read"
WHY_STOPPED = "the run was asked to stop"
WHY_TIME = "the time budget of the run was used up"
WHY_BUILD = "the build failed without the jar files"
WHY_CONTENT = "the rebuilt result did not hold the libraries as expected"
WHY_ERROR = "the step ended with an internal error"
WHY_LEFT = "some files could not be put back, compare the result with the project before it is used"


class _Skip(Exception):
    """아무것도 바꾸기 전에 단계를 그만둘 때 쓰는 내부 예외. 이유 문장을 담는다."""


class _Back(Exception):
    """바꾼 것을 모두 되돌려야 할 때 쓰는 내부 예외. 이유 문장을 담는다."""


def not_for(orch: Any, report: Any, stop_after: Any) -> bool:
    """이 실행에서 jar 정리를 하지 않으면 True를 반환한다.
    설정을 껐거나, 동봉 jar가 없거나, 최종 빌드가 통과하지 않은 실행이다. 이런 실행에는 아무 기록도 남기지 않는다."""
    if not getattr(orch.cfg.layout, "remove_bundled_jars", True):
        return True
    if not list(getattr(orch.profile, "bundled_jars", None) or []):
        return True
    # "reduced"는 레시피만 적용하는 프레임워크 실행이다. 버전 정리는 빼지만 jar 정리는 한다
    why = orch._tidy_not_for(report, stop_after)
    if why == "reduced":
        return stop_after is not None or orch.abort_reason is not None or not orch.build_succeeded(report)
    return bool(why)


def copied_files(orch: Any, report: Any, stop_after: Any) -> dict[str, str]:
    """사내 규정 전환이 결과로 복사한 jar 파일을 전환 기록(convert/carry.json)에서 읽어 결과 경로와 원본 경로로 반환한다.
    전환한 실행이 아니거나, 설정을 껐거나, 끝까지 가지 않았거나, 최종 빌드가 통과하지 않았으면 빈 dict다.
    기록을 읽지 못해도 빈 dict이고, 그때는 아무 파일도 전환이 복사한 것으로 보지 않는다."""
    from .convert import CARRY_FILE, CONVERT_DIR
    from .orchestrator import _aborted
    if not getattr(getattr(report, "conversion", None), "converted", False) \
            or not getattr(orch.cfg.layout, "remove_bundled_jars", True) \
            or stop_after is not None or orch._dry_run or "dry-run" in report.flags \
            or orch.abort_reason is not None or _aborted(report.flags) or not orch.final_builds_passed():
        return {}
    path = Path(orch.ws.run_dir) / CONVERT_DIR / CARRY_FILE
    if not path.is_file():
        return {}
    try:
        files = json.loads(path.read_text(encoding="utf-8"))["jars"]["files"]
        return {str(dest): str(source) for source, dest in files.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        log.warning("jar clean-up: the jar files the conversion copied could not be read: %s: %s", type(e).__name__, e)
        return {}


def run(orch: Any, report: Any, stop_after: Any) -> None:
    """jar 정리를 한 번 실행하고 결과를 보고서, 저널, ``logs/removed-jars.json``에 남긴다. 예외를 던지지 않는다.
    Ctrl+C처럼 실행을 끝내는 중단은 모두 되돌리고 기록한 뒤 그대로 다시 던진다.
    되돌리지 못한 파일이 있을 때만 실행을 성공으로 보지 않는다."""
    try:
        ordinary = not not_for(orch, report, stop_after)
        copied = copied_files(orch, report, stop_after)
        if not ordinary and not copied:
            return
    except Exception as e:  # noqa: BLE001 - 정리 때문에 실행 결과가 바뀌지 않게 한다
        log.warning("jar clean-up not started: %s: %s", type(e).__name__, e)
        return
    t0 = orch.clock()
    step = _Step(orch, report, copied, ordinary)
    try:
        rec = step.run()
    except Exception as e:  # noqa: BLE001 - 정리 때문에 실행 결과가 바뀌지 않게 한다
        log.warning("jar clean-up failed: %s: %s", type(e).__name__, e)
        rec = step.ended(WHY_ERROR)
    except BaseException:
        _record(orch, report, step.interrupted(), step)
        raise
    finally:
        step.close()
        orch._timed("bundled_jars_cleanup", t0)
    _record(orch, report, rec, step)


def _record(orch: Any, report: Any, rec: dict[str, Any], step: _Step) -> None:
    """기록을 남긴다. 기록하지 못해도 예외를 던지지 않는다."""
    try:
        with stage("verify"):
            _write(orch, report, rec, step)
    except Exception as e:  # noqa: BLE001 - 기록하지 못해도 실행은 계속한다
        log.warning("jar clean-up: the record could not be written: %s: %s", type(e).__name__, e)


def _write(orch: Any, report: Any, rec: dict[str, Any], step: _Step) -> None:
    """기록을 보고서, 파일, 저널, 로그 한 줄에 남기고 플래그를 붙인다."""
    report.removed_jars = rec
    if any("why" not in r for r in rec["removed"]):       # 플래그는 저장소의 라이브러리로 바꾼 파일이 있다는 뜻이다
        orch._flag(FLAG_REMOVED)
    if rec["removed"]:
        orch._removed_jar_paths = {p for r in rec["removed"] for p in (r["path"], r["upload_path"]) if p}
        orch._removed_jar_paths |= {r.file.jar.path for r in step.rows}
        drop_lines(orch, report, rec["removed"])
        drop_scope_lines(orch, report, {(r["ga"], r["scope_edit"]) for r in rec["removed"] if r["scope_edit"]})
    if rec["state"] == "unconfirmed":
        orch._flag(FLAG_UNCONFIRMED)
    if rec["state"] == STATE_NOT_RESTORED:
        orch._flag(FLAG_NOT_RESTORED)
    orch.ws.journal({"event": "bundled_jars_cleanup", "state": rec["state"], "why": rec["why"],
                     "removed": len(rec["removed"]), "kept": len(rec["kept"]), "builds": step.builds,
                     "only_copies": [{"path": r["path"], "why": r["why"]} for r in rec["kept"]
                                     if r.get("why") in (jc.ONLY_COPY, jc.NOT_ASKED, jc.PROJECT_REPOSITORY)],
                     **({"not_restored": rec["not_restored"]} if "not_restored" in rec else {})})
    if rec["state"] == "skipped":
        log.warning("jar clean-up skipped, no jar file was removed: %s%s", rec["why"],
                    f" ({step.detail})" if step.detail else "")
    log.info("동봉 jar 정리: %s%s, 지움 %d, 남김 %d, 추가 빌드 %d", rec["state"],
             f" ({rec['why']})" if rec["why"] else "", len(rec["removed"]), len(rec["kept"]), step.builds)
    (logs_dir(orch.ws) / RECORD_FILE).write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")


def _remote_lookup(cfg: Any, root: Path) -> Any:
    """다른 PC에서도 접근할 수 있는 저장소에만 묻는 조회기를 만든다. 저장소와 자격증명은 다른 기능의 조회기와 같다.
    로컬 저장소와 ``file:`` 주소는 보지 않는다. 한 번 묻는 시간은 ``ASK_SECONDS``초를 넘지 않고, 잇따라 답하지 않는 저장소에는
    다시 묻지 않는다."""
    from sbmig.build.repo_versions import RepositoryLookup

    class RemoteLookup(RepositoryLookup):
        def _local_dir(self, group_id: str, artifact_id: str) -> None:
            return None

        def repository_urls(self) -> list[tuple[str, tuple[str, str] | None, str]]:
            return [x for x in super().repository_urls() if x[0].lower().startswith(("http://", "https://"))]

    lookup = RemoteLookup(cfg, project_root=root)
    lookup.timeout = min(lookup.timeout, ASK_SECONDS)
    return lookup


class _Step:
    """jar 정리 한 번의 상태를 담는 클래스. 되돌릴 때 쓸 원본과 지금까지 한 빌드 수를 들고 있다."""

    def __init__(self, orch: Any, report: Any, copied: dict[str, str] | None = None, ordinary: bool = True):
        self.orch, self.report, self.ws = orch, report, orch.ws
        self.copied = dict(copied or {})        # 전환이 복사한 파일의 결과 경로와 원본 경로. 전환한 실행에만 있다
        self.ordinary = ordinary                # 저장소의 라이브러리로 바꿀 파일도 찾을지
        self.unused: list[jc.JarFile] = []      # 전환이 복사했지만 결과의 pom이 가리키지 않는 파일
        self.root = Path(orch.ws.root)
        self.rows: list[jc.Planned] = []        # 지운 파일. 되돌린 파일은 뺀다
        self.planned: list[jc.Planned] = []     # 처음에 지우기로 한 파일 전부
        self.kept: list[dict[str, str]] = []
        self.candidates: list[jc.JarFile] = []
        self.copies: list[jc.Copy] = []         # 지우기 전 트리의 모든 jar 파일
        self.before: list[Any] = []             # 지우기 전 산출물마다 안에 든 jar
        self.bundled: set[str] = set()
        self.local = jc.LocalJars(None)
        self.repositories = jc.FileRepositories()   # 프로젝트 pom이 file: 주소로 적은 저장소
        self.lookup: Any = None                     # 원격 저장소 조회기. 물을 라이브러리가 있을 때만 만든다
        self.poms: dict[str, bytes] = {}        # 지우기 전의 pom 바이트
        self.store: Path | None = None          # 지운 파일을 옮겨 두는 실행 폴더 안의 임시 폴더
        self.base = ""
        self.tries = 0                          # 지운 트리를 확인한 빌드 수
        self.builds = 0                         # 되돌린 뒤의 빌드까지 모두 센 수
        self.verified: tuple[list[BuildResult], Any] = (list(orch._verify_results), report.final_build)
        self.changed = False                    # 트리를 바꾸기 시작했는지
        self.done = False                       # 지운 트리를 빌드로 확인했는지
        self.put_back = False                   # 바꾼 것을 모두 되돌려 커밋했는지
        self.detail = ""                        # 로그에만 쓰는 자세한 이유

    def close(self) -> None:
        """임시 폴더를 지운다. 되돌리지 못한 파일이 있으면 원본이 남아 있으므로 지우지 않는다."""
        if self.store is not None and (self.done or not any(p.is_file() for p in self.store.rglob("*"))):
            shutil.rmtree(self.store, ignore_errors=True)

    def kept_all(self) -> list[dict[str, str]]:
        """아무것도 지우지 않고 끝난 실행의 남긴 파일 목록을 반환한다."""
        return [*self.kept, *(jc.kept_row(r.file, jc.NOT_CONFIRMED) for r in self.planned)]

    def not_tried(self) -> list[dict[str, str]]:
        """아무것도 바꾸기 전에 그만둔 실행의 남긴 파일 목록을 반환한다. 후보는 시도하지 않은 것으로 적는다."""
        return [*(jc.kept_row(f, jc.NOT_TRIED) for f in [*self.unused, *self.candidates]), *self.kept]

    def ended(self, why: str) -> dict[str, Any]:
        """단계가 끝까지 가지 못했을 때의 기록을 반환한다. 디스크의 파일이 모두 원래대로인지 다시 보고 정한다."""
        if not self.changed:
            return jc.record("skipped", why, kept=self.not_tried())
        if self.lost():
            return self.not_restored()
        self.orch._verify_results, self.report.final_build = self.verified
        return jc.record("unconfirmed", why, kept=self.kept_all())

    def interrupted(self) -> dict[str, Any]:
        """실행을 끝내는 중단을 받았을 때 모두 되돌리고 기록을 반환한다. 더 빌드하지 않는다. 예외를 던지지 않는다."""
        try:
            if self.changed and not self.put_back:
                return self._give_up(WHY_STOPPED)
            self._distrust_artifacts()
        except Exception as e:  # noqa: BLE001 - 중단을 그대로 다시 던져야 한다
            log.error("jar clean-up: the put-back after an interrupt failed: %s: %s", type(e).__name__, e)
        return self.ended(WHY_STOPPED)

    def lost(self) -> list[str]:
        """지금 디스크에서 이 단계 전과 내용이 다르거나 없는 파일의 경로를 반환한다. 읽지 못한 파일도 넣는다."""
        def same(rel: str, sha: str) -> bool:
            try:
                return hashlib.sha256((self.root / rel).read_bytes()).hexdigest() == sha
            except OSError:
                return False
        want = {r.file.path: r.file.sha256 for r in self.planned}
        want.update({p: hashlib.sha256(data).hexdigest() for p, data in self.poms.items()})
        return sorted(p for p, sha in want.items() if not same(p, sha))

    def not_restored(self) -> dict[str, Any]:
        """되돌리지 못한 실행의 기록을 반환하고 실행을 성공으로 보지 않게 한다. 없어진 파일은 남긴 목록에서 뺀다."""
        self.orch._jars_unconfirmed = True
        lost = self.lost()
        log.error("jar clean-up: no build confirmed the delivered tree, not put back: %s", ", ".join(lost) or "-")
        # target에는 다른 트리의 산출물이 있다. 산출물 비교가 그것을 결과로 보지 않게 한다
        self._distrust_artifacts()
        return jc.record(STATE_NOT_RESTORED, WHY_LEFT, kept=[k for k in self.kept_all() if k["path"] not in lost],
                         not_restored=lost)

    def _distrust_artifacts(self) -> None:
        """target의 산출물이 지금 트리의 것이 아니라고 표시한다. 산출물을 읽는 뒤 단계는 이 표시를 보고 읽지 않는다."""
        marks = self.orch._build_marks
        marks.update({t: (started, False) for t, (started, _ok) in marks.items()})

    # -------------------------------------------------------------- 순서
    def run(self) -> dict[str, Any]:
        """후보를 고르고, 지우고, 빌드로 확인한 뒤 기록을 반환한다."""
        with stage("verify"):
            files = self.candidates = self._candidates()
            if not files and not self.unused:
                return jc.record("nothing", kept=self.kept)
            try:
                self._plan(files)
            except _Skip as s:
                return jc.record("skipped", str(s), kept=self.not_tried())
            if not self.planned:
                return jc.record("nothing", kept=self.kept)
            try:
                self._apply_and_confirm()
            except Exception as e:  # noqa: BLE001 - 어떤 이유든 모두 되돌린다
                why = str(e) if isinstance(e, _Back) else WHY_ERROR
                if not isinstance(e, _Back):
                    log.warning("jar clean-up failed: %s: %s", type(e).__name__, e)
                return self._give_up(why)
            self.done = True
            return jc.record("done", removed=self.rows, kept=self.kept)

    def _stop(self) -> str:
        """여기서 멈춰야 하는 이유 문장을 반환한다. 빈 문자열이면 계속한다."""
        return {"stopped": WHY_STOPPED, "time-budget": WHY_TIME}.get(self.orch._tidy_stop_reason(), "")

    # -------------------------------------------------------------- 후보와 계획
    def _candidates(self) -> list[jc.JarFile]:
        """동봉 jar를 지금 트리에서 찾아 후보만 반환한다. 후보가 될 수 없는 파일은 이유와 함께 ``kept``에 넣는다."""
        from sbmig.analyze.edges import system_dependencies
        from sbmig.analyze.pom_parser import parse_poms
        ws = self.ws
        self.base = ws.head()
        poms = [p.path for p in parse_poms(ws)[0]]
        tree = ws.glob("*.jar")
        first = ws.first_commit()
        upload = ws.tree_entries(first)
        committed = ws.tree_entries(self.base)
        by_blob: dict[str, list[str]] = {}
        for p, (_mode, blob) in upload.items():
            if p.lower().endswith(".jar"):
                by_blob.setdefault(blob, []).append(p)

        def upload_of(rel: str, listed: str) -> str:
            same = by_blob.get(_blob_sha(self.root / rel), [])
            named = [p for p in same if posixpath.basename(p) == posixpath.basename(rel)]
            return next((p for p in (rel, listed) if p in same), "") or next(iter(sorted(named) or sorted(same)), "")

        dirs = {posixpath.dirname(p) for p in poms}
        listed = list(getattr(self.orch.profile, "bundled_jars", None) or [])
        files = jc.find_files(self.root, tree, listed, upload_of, dirs) if self.ordinary else []
        self.copies = jc.tree_copies(self.root, tree, dirs)
        self.bundled = {f.sha256 for f in files}
        system = {d.resolved for d in system_dependencies(ws, parse_poms(ws)[0]) if d.inside and d.resolved}
        texts = {p: ws.read(p) for p in ws.pom_files()}
        # 모듈을 나누면 pom의 자리가 바뀌므로 올린 pom이 적은 저장소 폴더도 본다
        uploaded = [(p, ws.file_at(first, p) or "") for p in upload if posixpath.basename(p) == "pom.xml"] if files else []
        self.repositories = jc.file_repositories([*uploaded, *texts.items()])
        roots = jc.web_roots(self.root, poms, [*upload, *committed])
        out: list[jc.JarFile] = []

        def restorable(f: jc.JarFile) -> bool:
            entry, p = committed.get(f.path), self.root / f.path
            return entry is not None and not p.is_symlink() and entry[1] == _blob_sha(p)

        for f in files:
            why = jc.never_reason(f, system=system, pom_texts=texts.values(), roots=roots, restorable=restorable(f),
                                  repositories=self.repositories)
            if why:
                self.kept.append(jc.kept_row(f, why))
            else:
                out.append(f)
        for f in jc.find_copied(self.root, tree, listed, self.copied, dirs) if self.copied else []:
            source = upload.get(f.upload_path)
            if source is not None and source[1] != _blob_sha(self.root / f.path):
                continue                        # 복사한 뒤에 내용이 바뀌었으면 전환이 복사한 파일이 아니다
            if why := jc.named_reason(f, system=system, pom_texts=texts.values()) \
                    or ("" if restorable(f) else jc.NOT_RESTORABLE):
                self.kept.append(jc.kept_row(f, why))
            else:
                self.unused.append(f)
        return out

    def _artifacts(self) -> list[Any]:
        """마지막 빌드의 산출물마다 안에 든 jar를 읽어 반환한다. 읽지 못하면 ArchiveError를 던진다."""
        from sbmig.analyze import packaged as pk
        from sbmig.analyze.pom_parser import find_pom_files
        since = {("" if t == "." else t): v[0] for t, v in self.orch._build_marks.items()}
        return pk.artifact_jars(self.root, pk.module_infos(self.root, find_pom_files(self.ws)),
                                pk.Caps.from_config(self.orch.cfg), since=since or None)

    def _chain(self, pom: str) -> list[str]:
        from sbmig.restructure.restructurer import pom_chain
        return pom_chain(self.ws, pom)

    def _plan(self, files: list[jc.JarFile]) -> None:
        """산출물과 Maven이 받는 라이브러리를 읽고 지울 파일을 정한다. 읽지 못하면 _Skip을 던진다.
        전환이 복사했지만 쓰이지 않는 파일은 라이브러리 목록이 필요 없어서, 그 목록만 읽지 못했으면 그런 파일은 지운다."""
        from sbmig.build.mvn import local_repo_path
        if why := self._stop():
            raise _Skip(why)
        try:
            artifacts = self._artifacts()
        except Exception as e:  # 산출물을 모르면 아무것도 지우지 않는다
            self.detail = f"{type(e).__name__}: {e}"[:300]
            raise _Skip(WHY_ARTIFACTS) from e
        libs: dict[str, jc.ModuleLibs] = {}
        if files:
            try:
                libs = self._libs()
            except _Skip as s:
                if not self.unused:
                    raise
                log.warning("jar clean-up: %s (%s); only the files the conversion copied and no pom names are removed",
                            s, self.detail)
                self.kept += [jc.kept_row(f, jc.NOT_TRIED) for f in files]
                files = []
        if why := self._stop():
            raise _Skip(why)
        self.local = jc.LocalJars(local_repo_path(self.orch.cfg))
        plan = jc.plan(files, self.kept, root=self.root, libs=libs, artifacts=artifacts, chain_of=self._chain,
                       local=self.local, bundled=self.bundled, copies=self.copies,
                       repositories=self.repositories, ask=self._ask)
        gone = {r.file.path for r in plan.rows}
        unused = [jc.Planned(f, jc.Lib("", "", ""), unused=True) for f in self.unused if f.path not in gone]
        gone |= {r.file.path for r in unused}
        self.planned, self.kept = [*plan.rows, *unused], [k for k in plan.kept if k["path"] not in gone]
        self.before = artifacts

    def _ask(self, lib: jc.Lib) -> str:
        """로컬 저장소에 직접 설치했거나 출처를 모르는 라이브러리의 jar가 원격 저장소에 있는지 묻고 ``found``, ``absent``,
        ``unreadable`` 가운데 하나를 반환한다. 물을 수 없거나 실행을 멈춰야 하면 ``unreadable``이다. 이런 라이브러리가 없는 실행은 조회기를 만들지 않는다."""
        group, _, artifact = lib.ga.partition(":")
        if self._stop():
            return "unreadable"
        try:
            if self.lookup is None:
                self.lookup = _remote_lookup(self.orch.cfg, self.root)
            state = self.lookup.jar_state(group, artifact, lib.version, lib.classifier or None)
        except Exception as e:  # noqa: BLE001 - 묻지 못하면 파일을 남긴다
            log.warning("jar clean-up: the repositories could not be asked for %s: %s: %s", lib.ga, type(e).__name__, e)
            return "unreadable"
        log.info("jar clean-up: %s:%s was not fetched from a remote repository on this machine; asked the repositories: %s",
                 lib.ga, lib.version, state)
        return state

    def _libs(self) -> dict[str, jc.ModuleLibs]:
        """최종 빌드의 대상마다 ``dependency:tree``로 모듈이 받는 라이브러리를 읽는다. 읽지 못하면 _Skip을 던진다.
        트리를 읽는 Maven이 target의 산출물을 빈 파일로 바꿀 수 있어서, 읽은 뒤 산출물을 원래대로 되돌린다."""
        if not self.orch._real_maven:
            self.detail = "custom build runner"
            raise _Skip(WHY_TREE)
        from sbmig.build import deptree
        roots: list[Any] = []
        with _KeptArtifacts(self.ws):
            self._forget_trees()
            for module, standalone in self.orch._tree_targets():
                got, why = deptree.dependency_tree_status(self.ws, self.orch.cfg, module, (), standalone=standalone)
                if why:
                    self.detail = str(why)[:300]
                    raise _Skip(WHY_TREE)
                roots += got
        key_of, _modules = self.orch._reactor_modules()
        libs = jc.module_libs(roots, key_of)
        if not libs:
            self.detail = "dependency:tree printed no module of the project"
            raise _Skip(WHY_TREE)
        return libs

    def _forget_trees(self) -> None:
        """저장해 둔 의존성 트리를 쓰지 않게 한다. 저장본은 모듈 pom이 바뀐 것을 모를 수 있다."""
        for p in logs_dir(self.ws).glob("deptree-*.meta.json"):
            p.unlink(missing_ok=True)

    # -------------------------------------------------------------- 지우기와 확인
    def _apply_and_confirm(self) -> None:
        """파일을 지우고 빌드로 확인한다. 확인하지 못한 파일은 한 번만 되돌려 다시 확인한다.
        그래도 확인하지 못하면 _Back을 던진다."""
        self.poms = {p: (self.root / p).read_bytes() for p in self.ws.pom_files() if (self.root / p).is_file()}
        self.store = Path(tempfile.mkdtemp(prefix=".jars-", dir=str(self.ws.run_dir)))
        self.changed = True
        self._remove(self.planned, COPIED_COMMIT if all(r.unused for r in self.planned) else COMMIT)
        log.info("jar clean-up: %d file(s) removed → rebuilding", len(self.rows))
        results, bad = self._confirm()
        if bad:
            back = jc.with_shared_edits(bad, self.rows)
            left = [r for r in self.planned if not any(r is x for x in back)]
            if not left:
                raise _Back(WHY_CONTENT)
            if why := self._stop():
                raise _Back(why)
            self._restore()
            self._remove(left, PARTIAL_COMMIT)
            log.info("jar clean-up: %d file(s) put back → rebuilding", len(back))
            results, bad = self._confirm()
            if bad:
                raise _Back(WHY_CONTENT)
            self.kept += [jc.kept_row(r.file, jc.NOT_CONFIRMED) for r in back]
        self._forget_trees()
        # 확인한 빌드가 이 실행의 최종 빌드다
        self.orch._verify_results = list(results)
        self.report.final_build = results[-1]

    def _confirm(self) -> tuple[list[BuildResult], list[jc.Planned]]:
        """다시 빌드하고 산출물을 읽어 (빌드 결과, 확인되지 않은 파일)을 반환한다. 빌드가 실패하면 _Back을 던진다.
        지운 파일과 상관없어야 할 산출물이 달라졌으면, 그 변화를 일으켰을 수 있는 파일도 확인되지 않은 것으로 본다."""
        self.tries += 1
        ok, results = self._build(f"jars{self.tries}")
        if not ok:
            self._warn_failed(results)
            raise _Back(WHY_BUILD)
        artifacts = self._artifacts()
        bad = jc.failed(self.rows, artifacts, self.local, self.bundled, self.copies)
        other, back = jc.changed_elsewhere(self.rows, self.before, artifacts)
        if other:
            log.warning("jar clean-up: the libraries of %s changed although no removed file was to change them; put back: %s",
                        ", ".join(other), ", ".join(r.file.path for r in back))
            bad += [r for r in back if not any(r is x for x in bad)]
        return results, bad

    def _warn_failed(self, results: Sequence[BuildResult]) -> None:
        """지운 뒤의 빌드가 실패했을 때 로그 파일과 첫 오류를 한 줄로 남긴다. 어떤 jar 때문인지 찾는 실마리다."""
        from sbmig.remediations.jdk import first_error
        res = results[-1] if results else None
        if res is None:
            return
        log.warning("jar clean-up: the build failed without the jar files, see %s: %s", posixpath.basename(
            str(res.log_path).replace("\\", "/")), first_error(res.log_path, self.root, res.summary))

    def _build(self, label: str) -> tuple[bool, list[BuildResult]]:
        """계획한 최종 빌드를 검증 단계와 같은 명령과 대상으로 다시 실행한다. 모두 통과하면 (True, 결과)다."""
        self.builds += 1
        results: list[BuildResult] = []
        for st in self.orch._verify_steps():
            goal, _flags, build = self.orch._verify_builder(st, label=label)
            res = build()
            results.append(res)
            log.info("jar clean-up: rebuild %s (%s): mvn %s: %s", label, st.id, goal,
                     "BUILD SUCCESS" if res.ok else f"{res.error_count} error(s)")
            self.ws.journal({"event": "bundled_jars_cleanup_build", "label": label, "step": st.id, "target": st.target,
                             "ok": res.ok, "errors": res.error_count, "log": res.log_path})
            if not res.ok:
                return False, results
        return bool(results), results

    def _remove(self, rows: Sequence[jc.Planned], message: str) -> None:
        """파일을 트리에서 임시 폴더로 옮기고 ``provided`` 선언을 고친 뒤 한 번에 커밋한다. 비게 된 폴더도 지운다."""
        assert self.store is not None
        self.rows = list(rows)
        # 여기서 프로세스가 죽어도 저널만 보고 무엇을 되돌려야 하는지 알 수 있게 바꾸기 전에 남긴다
        self.ws.journal({"event": "bundled_jars_cleanup_remove", "files": [r.file.path for r in rows],
                         "poms": sorted({e.pom for r in rows for e in r.edits}), "before": self.base,
                         "store": self.store.name})
        for r in rows:
            src, dst = self.root / r.file.path, self.store / r.file.path
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            for d in src.parents:
                if d == self.root or any(d.iterdir()):
                    break
                d.rmdir()
        jc.apply_scope_edits(self.root, [e for r in rows for e in r.edits], self._chain)
        self.ws.commit(message, paths=self._touched())

    def _touched(self) -> list[str]:
        """이 단계가 바꾸는 경로를 반환한다. 지우기로 한 파일과 scope를 고치는 pom이다."""
        return sorted({p for r in self.planned for p in (r.file.path, *(e.pom for e in r.edits))})

    def _restore(self) -> None:
        """지운 파일과 고친 pom을 모두 원래대로 되돌리고 바이트로 확인한다. 하나라도 다르면 OSError를 던진다."""
        from .orchestrator import _write_atomic
        assert self.store is not None
        bad: list[str] = []
        for r in self.planned:
            dst, kept = self.root / r.file.path, self.store / r.file.path
            try:
                if kept.is_file():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(kept), str(dst))
                if hashlib.sha256(dst.read_bytes()).hexdigest() != r.file.sha256:
                    bad.append(r.file.path)
            except OSError as e:
                log.error("jar clean-up: %s could not be put back: %s", r.file.path, e)
                bad.append(r.file.path)
        for rel, data in self.poms.items():
            p = self.root / rel
            try:
                if not p.is_file() or p.read_bytes() != data:
                    _write_atomic(p, data)
                if p.read_bytes() != data:
                    bad.append(rel)
            except OSError as e:
                log.error("jar clean-up: %s could not be put back: %s", rel, e)
                bad.append(rel)
        self.rows = []
        if bad:
            raise OSError(", ".join(sorted(bad)))

    def _commit_back(self, message: str) -> None:
        """되돌린 트리를 커밋한다. 결과 ZIP은 디스크의 파일로 만들어서, 커밋하지 못해도 결과는 되돌린 그대로다."""
        try:
            self.ws.commit(message, paths=self._touched())
        except Exception as e:  # noqa: BLE001 - 디스크의 파일이 되돌아왔는지로 상태를 정한다
            log.warning("jar clean-up: the put-back was not committed: %s: %s", type(e).__name__, e)

    def _give_up(self, why: str) -> dict[str, Any]:
        """모두 되돌리고, 산출물도 되돌린 트리의 것이 되게 한 번 더 빌드한 뒤 기록을 반환한다.
        그 빌드의 결과는 실행의 결과를 바꾸지 않는다. 되돌리지 못한 파일이 있으면 실행은 성공이 아니다."""
        self._forget_trees()
        try:
            self._restore()
        except OSError as e:
            log.error("jar clean-up: some files could not be put back: %s", e)
            self._commit_back(LEFT_COMMIT)
            return self.not_restored()
        self._commit_back(REVERT_COMMIT)
        self.put_back = True
        self.orch._verify_results, self.report.final_build = self.verified
        log.info("jar clean-up: every file put back (%s)", why)
        if self.tries and why != WHY_STOPPED:
            ok, _results = self._build("jars-base")
            if not ok:
                log.warning("jar clean-up: the build of the tree as it was before the step did not pass this time; the "
                            "result of the run stays the one of the build before the step")
        elif self.tries:
            # 다시 빌드하지 않았으니 target에는 되돌리기 전 트리의 산출물이 있다. 산출물 비교가 그것을 결과로 보지 않게 한다
            self._distrust_artifacts()
        return jc.record("unconfirmed", why, kept=self.kept_all())


def _blob_sha(path: Path) -> str:
    """파일의 git blob sha를 반환한다. 커밋에 같은 바이트가 들어 있는지 git을 실행하지 않고 비교할 때 쓴다."""
    data = path.read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class _KeptArtifacts:
    """``with`` 블록이 끝나면 모듈마다 ``target/`` 바로 아래의 산출물을 들어올 때와 같게 되돌리는 클래스."""

    def __init__(self, ws: Any):
        self.ws, self.root = ws, Path(ws.root)
        self.copy: tempfile.TemporaryDirectory[str] | None = None
        self.before: dict[str, tuple[int, int]] = {}

    def _archives(self) -> dict[str, tuple[int, int]]:
        out: dict[str, tuple[int, int]] = {}
        for pom in self.ws.pom_files():
            target = self.root / posixpath.dirname(pom) / "target"
            if target.is_symlink() or not target.is_dir():
                continue
            for p in target.iterdir():
                if p.name.lower().endswith(ARCHIVES) and p.is_file() and not p.is_symlink():
                    st = p.stat()
                    out[p.relative_to(self.root).as_posix()] = (st.st_mtime_ns, st.st_size)
        return out

    def __enter__(self) -> _KeptArtifacts:
        self.before = self._archives()
        self.copy = tempfile.TemporaryDirectory(prefix=".artifacts-", dir=str(self.ws.run_dir))
        for i, rel in enumerate(self.before):
            shutil.copy2(self.root / rel, Path(self.copy.name) / str(i))
        return self

    def __exit__(self, *_exc: object) -> None:
        assert self.copy is not None
        try:
            now = self._archives()
            for i, (rel, mark) in enumerate(self.before.items()):
                if now.get(rel) != mark:
                    (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(Path(self.copy.name) / str(i), self.root / rel)
                    os.utime(self.root / rel, ns=(mark[0], mark[0]))
            for rel in set(now) - set(self.before):
                (self.root / rel).unlink(missing_ok=True)
        finally:
            self.copy.cleanup()


# ------------------------------------------------------------------ 앞 단계가 남긴 문장
def drop_lines(orch: Any, report: Any, removed: Iterable[dict[str, Any]]) -> None:
    """앞 단계의 인수인계 줄 가운데 지운 파일로 무언가 하라고 말하는 줄을 지우거나, 그 파일을 뺀 줄로 바꾼다.
    전환 기록의 복사한 jar 목록에서도 지운 파일을 뺀다."""
    from sbmig.restructure.bundled_jars import unused_jar_followup
    from sbmig.restructure.system_jars import webinf_left_followup
    paths = {str(r["path"]) for r in removed}
    names = {posixpath.basename(p) for p in paths}
    still = {posixpath.basename(p) for p in orch.ws.glob("*.jar")}
    new_of: dict[str, str | None] = {unused_jar_followup(n): None for n in names - still}
    for res in list(getattr(orch, "_restructure_results", None) or []):
        left_now: list[tuple[list[str], str]] = []
        for left, where in list(getattr(res, "webinf_left", None) or []):
            rest = [x for x in left if x not in paths]
            if rest != list(left):
                new_of[webinf_left_followup(list(left), where)] = webinf_left_followup(rest, where) if rest else None
            left_now.append((rest, where))
        if left_now:
            res.webinf_left = left_now
    for lines in (report.manual_followups, getattr(orch.loop, "followups", None)):
        if isinstance(lines, list):
            lines[:] = [new for ln in lines if (new := new_of.get(ln, ln)) is not None]
    conv = getattr(report, "conversion", None)
    carried = list(getattr(conv, "carried_jars", None) or [])
    if carried:
        rest = [x for x in carried if x not in paths]
        conv.carried_jars = rest
        if isinstance(conv.carried, dict) and conv.carried.get("jars"):
            conv.carried["jars"] = max(len(rest), int(conv.carried["jars"]) - (len(carried) - len(rest)))


def drop_scope_lines(orch: Any, report: Any, edits: set[tuple[str, str]]) -> None:
    """앞 단계가 scope를 ``provided``로 되돌렸다고 남긴 문장에서, 이 단계가 그 scope를 고친 라이브러리를 뺀다.
    ``edits``는 (g:a, 고친 pom)이다. 남는 라이브러리가 없는 문장은 지운다. 단계 메모와 오류 목록의 항목이 대상이다."""
    from sbmig.restructure.scope_restore import SCOPE_NOTE_PREFIX
    if not edits:
        return

    def about(item: str) -> bool:
        return any(item.startswith(f"{ga}: ") and item.endswith(f"(as-is scope, {pom})") for ga, pom in edits)

    for pr in report.phases or []:
        notes: list[str] = []
        for n in pr.notes:
            head, sep, items = str(n).partition(SCOPE_NOTE_PREFIX)
            if sep:
                rest = [x for x in items.split("; ") if not about(x)]
                if not rest:
                    continue
                n = head + sep + "; ".join(rest)
            notes.append(n)
        pr.notes[:] = notes
    entries = getattr(getattr(orch.errors, "_target", None), "entries", None)
    if isinstance(entries, list):
        entries[:] = [e for e in entries if not any(
            e.file == pom and str(e.message).startswith(f"scope restored: provided (as-is): {ga} (was ") for ga, pom in edits)]
