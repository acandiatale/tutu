"""모듈 밖 폴더에서 산출물을 만드는 모듈을 표준 폴더로 옮기고, 원래 산출물이 같은지 다시 빌드해 확인하는 모듈.

The orchestrator calls `normalize_layout` at the end of planning, right after the as-is listing exists and before
any step changes the tree. Passed: the caller restores the report to what it was before the analysis and runs
analysis and planning once more on the normalised tree (`Orchestrator._after_normalize`), so the profile, the
flags, the plan, the recipes' input and the as-is listing are those of the normalised tree. Not passed: the tree is
back at the commit before, the first listing is back in `logs/asis-artifacts.json`, the run goes on as it would
without this step. From the first file written to the end of the proof a SIGTERM is an interrupt
(`upgrade.sigterm_as_interrupt`): the tree is put back and the interrupt goes on. The hand-over lines of a passed
normalisation are written at the end of the run (`finalize_lines`), from the record and the final tree.
Contract: docs/INTERFACES.md "v2.1z-da".
"""
from __future__ import annotations

import json
import logging
import os
import posixpath
import re
import shutil
import time
from pathlib import Path
from typing import Any

from sbmig.core.models import FLOW_FULL, FRAMEWORK_MODE_CONVERT, LayoutNormalization
from sbmig.core.workspace import logs_dir
from sbmig.restructure import normalize as nz

log = logging.getLogger("sbmig.loop.normalize")

FIRST_LISTING = "asis-artifacts-first.json"     # 정규화가 통과했을 때 남겨 두는 첫 목록(옮기기 전 트리)
PROOF_LISTING = "proof-artifacts.json"          # 증명이 실패했을 때 남겨 두는 두 번째 목록


def _git_list(ws: Any, args: list[str], paths: list[str]) -> set[str]:
    if not paths:
        return set()
    try:
        cp = ws._git_bytes(*args, check=False, input=b"\0".join(os.fsencode(p) for p in paths) + b"\0")
    except Exception as e:  # noqa: BLE001 - git을 묻지 못하면 아무것도 확인되지 않은 것으로 본다
        log.debug("normalize: git %s failed: %s", args[0], e)
        return set()
    return {os.fsdecode(x) for x in (cp.stdout or b"").split(b"\0") if x}


def _tracked(ws: Any):
    def fn(paths: list[str]) -> set[str]:
        out: set[str] = set()
        for i in range(0, len(paths), 200):
            try:
                cp = ws._git_bytes("ls-files", "-z", "--", *paths[i:i + 200], check=False)
            except Exception:  # noqa: BLE001 - 추적 여부를 모르면 추적하지 않는 것으로 본다
                continue
            out |= {os.fsdecode(x) for x in (cp.stdout or b"").split(b"\0") if x}
        return out
    return fn


def _ignored(ws: Any):
    return lambda paths: _git_list(ws, ["check-ignore", "-z", "--stdin"], paths)


def wanted(orch: Any) -> bool:
    """이 실행에서 정규화를 해 볼 수 있으면 True를 반환한다.
    전체 이관이고 ``normalize.mode``가 auto이며 원래 산출물 목록이 있을 때다. 한 실행에 한 번만 한다."""
    mode = str(getattr(getattr(orch.cfg, "normalize", None), "mode", "auto") or "auto")
    if mode != "auto" or orch._normalization is not None:
        return False
    if orch._flow != FLOW_FULL or orch._dry_run or orch._framework_mode == FRAMEWORK_MODE_CONVERT:
        return False
    if orch.reduced_scope:
        return False
    return orch._packaging_asis is not None and orch._packaging is not None


def normalize_layout(orch: Any, report: Any) -> bool:
    """정규화를 해 보고, 옮긴 트리로 다시 만든 원래 산출물이 양쪽으로 같으면 True를 반환한다.
    - 대상이 없으면 아무것도 하지 않고 False를 반환한다
    - 하지 않을 이유가 있으면 그 줄을 남기고 False를 반환한다
    - 증명이 실패하거나 빌드를 못 하면 모두 되돌리고 False를 반환한다
    - 중단(Ctrl-C, SIGTERM)이 오면 모두 되돌린 뒤 다시 던진다
    True면 호출한 쪽이 분석과 계획을 다시 실행한다. 되돌리지 못하면 RuntimeError를 던진다.

    Journal `layout_normalized` / `layout_normalize_undone` / `layout_normalize_refused`. The flag of a passed
    normalisation is added by the caller after it restored the report; its hand-over lines at the end of the run."""
    if not wanted(orch):
        return False
    from sbmig.analyze.packaged import module_infos
    from sbmig.analyze.pom_parser import find_pom_files
    ws = orch.ws
    first: dict[str, Any] = orch._packaging_asis
    module_hint = ""
    try:
        poms = find_pom_files(ws)
        infos = module_infos(ws.root, poms)
        artifact_modules = {m.dir for m in infos if m.packaging != "pom" and m.dir}
        groups = nz.candidate_entries(first, artifact_modules, is_outside_build=ws.is_outside_build,
                                      exists=lambda p: (ws.root / p).is_file())
        if not groups:
            return False
        module_hint = min(groups)
        effective = _effective_props(ws)
        files = _tracked_files(ws)
        plan = nz.plan_normalization(ws.root, first, artifact_modules, is_outside_build=ws.is_outside_build,
                                     tracked=_tracked(ws), ignored=_ignored(ws),
                                     java_files=[f for f in files if f.endswith(".java")],
                                     class_roots=lambda m: nz.compiled_source_roots(ws.root, m, effective))
        if plan is None:
            return False
        others = []
        for rel in poms:
            if rel != posixpath.join(plan.module, "pom.xml"):
                try:
                    others.append((ws.root / rel).read_bytes()[: nz.POM_READ_MAX].decode("utf-8", errors="replace"))
                except OSError:
                    continue
        edit = nz.edit_pom(ws.root, plan.module, effective=effective, other_pom_texts=others)
        # 지울 컴파일 설정의 소스 폴더에 목록이 설명하지 못하는 java 파일이 있으면 옮기지 않는다
        loose = nz.uncompiled_sources([f for f in files if f.endswith(".java")], edit.stopped_roots, first,
                                      plan.module, edit.stopped_filters)
        if loose:
            found, err = _first_compile_error(ws)
            raise nz.Refused(nz.uncompiled_why(loose, err) if found
                             else nz.unaccounted_why(loose, edit.stopped_roots, first, plan.module))
        if ws.status_paths():
            raise nz.Refused("the working tree has changes that are not committed")
    except nz.Refused as e:
        return _refused(orch, report, module_hint, str(e))
    except Exception as e:  # noqa: BLE001 - 계획을 세우지 못하면 지금처럼 진행한다
        log.warning("normalize: not tried: %s: %s", type(e).__name__, e)
        return _refused(orch, report, module_hint, f"the plan could not be made ({type(e).__name__})")
    pc = getattr(orch.cfg, "packaging_check", None)
    if orch._packaging_time_limit(pc) < 60.0:
        # 두 번째 원래 빌드를 할 시간이 없다. 아무것도 옮기지 않는다
        return _undone(orch, report, plan, "no time was left to rebuild the as-is artifact", {}, [])
    from sbmig.loop.upgrade import sigterm_as_interrupt
    pre = ws.head()
    saved: dict[str, str] = {}
    first_bytes = _listing_bytes(ws, first)
    rec0 = orch._packaging
    with sigterm_as_interrupt():
        try:
            saved = _apply(orch, plan, edit)
            sha = ws.commit(nz.COMMIT_MESSAGE.format(module=plan.module),
                            paths=sorted({m.source for m in plan.moved} | {m.target for m in plan.moves}
                                         | {posixpath.join(plan.module, "pom.xml")}))
            ws.journal({"event": "layout_normalize_applied", "module": plan.module, "commit": sha,
                        "moved": len(plan.moved), "copied": len(plan.copied), "replaced": plan.replaced})
            touched = {m.source for m in plan.moves} | set(plan.replaced)
            ok, counts, diffs, why = _prove(orch, first, first_bytes, rec0, touched)
        except Exception as e:  # noqa: BLE001 - 옮기거나 증명하다 실패하면 되돌리고 지금처럼 진행한다
            _undo(orch, pre)
            _restore_first(orch, first, first_bytes, rec0, None)
            return _undone(orch, report, plan, f"the step failed ({type(e).__name__}: {e})", {}, [])
        except BaseException:
            # 중단은 트리와 첫 목록을 되돌린 뒤 그대로 다시 던진다. 실행은 다른 곳의 중단과 똑같이 끝난다
            _undo(orch, pre)
            _restore_first(orch, first, first_bytes, rec0, None)
            _undone(orch, report, plan, "the run was interrupted", {}, [])
            raise
        if not ok:
            _undo(orch, pre)
            return _undone(orch, report, plan, why, counts, diffs)
    proof = orch._packaging_asis
    try:
        (Path(ws.run_dir) / "normalize").mkdir(parents=True, exist_ok=True)
        (Path(ws.run_dir) / "normalize" / FIRST_LISTING).write_bytes(first_bytes)
    except OSError as e:
        log.warning("normalize: the first listing was not kept: %s", e)
    files = _tracked_files(ws)
    left = nz.left_files(files, plan.tops, {m.source for m in plan.moved})
    ant = nz.ant_files_naming(ws.root, [f for f in files if posixpath.basename(f) == "build.xml"],
                              {m.source for m in plan.moved})
    rec = LayoutNormalization(
        state="normalized", module=plan.module, artifact=plan.artifact, pom=posixpath.join(plan.module, "pom.xml"),
        tops=list(plan.tops), moved=[_move_dict(m) for m in plan.moved], copied=[_move_dict(m) for m in plan.copied],
        replaced=[{"target": t, "source": next((m.source for m in plan.moves if m.target == t), ""),
                   "saved": saved.get(t, "")} for t in plan.replaced],
        removed=[r.what for r in edit.removals], removals=[r.as_dict() for r in edit.removals], left=left,
        ant_files=ant, proof=counts, commit=sha)
    orch._normalization = rec
    ws.journal({"event": "layout_normalized", "module": plan.module, "commit": sha,
                "moved": rec.moved, "copied": rec.copied, "replaced": rec.replaced, "removed": rec.removed,
                "carried": {r.label: r.carried for r in edit.removals if r.carried},
                "proof": counts, "entries": len((proof or {}).get("entries") or []),
                "left": {k: len(v) for k, v in left.items()}, "ant_files": ant})
    log.info("normalize: %s builds from its own folders now (%d moved, %d copied); the as-is artifact is the same",
             plan.module, len(plan.moved), len(plan.copied))
    return True


_JAVAC_LINE = re.compile(r"^(?P<path>(?:[A-Za-z]:)?[/\\][^\[]*?\.java):\[(?P<lc>\d+(?:,\d+)?)\] ?(?P<msg>.*)$")


def compile_error_text(body: str, run_dir: str = "") -> str:
    """원래 빌드 로그의 오류 줄 하나를 ``<프로젝트 기준 경로>:[줄,칸] <메시지>`` 꼴로 바꾼다.
    실행 폴더와 복사본 폴더(``packaging-asis/tree/``)는 떼고, 그래도 절대 경로면 경로를 빼고 메시지만 둔다."""
    m = _JAVAC_LINE.match(body)
    if not m:
        return body
    path = m.group("path").replace("\\", "/")
    marker = "/packaging-asis/tree/"
    if marker in path:
        rel = path.split(marker, 1)[1]
    elif run_dir and path.startswith(run_dir.rstrip("/") + "/"):
        rel = path[len(run_dir.rstrip("/")) + 1:]
    else:
        rel = ""
    msg = m.group("msg").strip()
    return f"{rel}:[{m.group('lc')}] {msg}" if rel else msg


def _first_compile_error(ws: Any) -> tuple[bool, str]:
    """처음 만든 원래 빌드의 로그에 컴파일 오류가 있는지와 첫 오류 줄을 반환한다. 줄에 서버의 절대 경로는 넣지 않는다."""
    try:
        logs = sorted(logs_dir(ws).glob("*asis-package*.log"))
    except OSError:
        return False, ""
    for path in logs[:1]:
        try:
            with open(path, "rb") as fh:
                text = fh.read(4 * 1024 * 1024).decode("utf-8", errors="replace")
        except OSError:
            return False, ""
        found = False
        for ln in text.splitlines():
            s = ln.strip()
            if not s.startswith("[ERROR]"):
                continue
            body = s[len("[ERROR]"):].strip()
            if body.startswith("COMPILATION ERROR"):
                found = True
                continue
            if _JAVAC_LINE.match(body) or nz._SOURCE_LEVEL.search(body):  # noqa: SLF001
                return True, compile_error_text(body, str(ws.run_dir)).replace("`", "'")[:200]
        return found, ""
    return False, ""


def _move_dict(m: nz.Move) -> dict[str, str]:
    return {"source": m.source, "target": m.target, "source_root": m.source_root, "tail": m.tail}


def _listing_bytes(ws: Any, first: dict[str, Any]) -> bytes:
    try:
        return (logs_dir(ws) / "asis-artifacts.json").read_bytes()
    except OSError:
        return json.dumps(first, indent=1, ensure_ascii=False).encode("utf-8")


def _effective_props(ws: Any) -> dict[str, str]:
    try:
        from sbmig.build.effective import load_effective
        return {str(k): str(v) for k, v in (load_effective(ws).get("properties") or {}).items()}
    except Exception:  # noqa: BLE001 - effective 값이 없으면 pom 값만 쓴다
        return {}


def _tracked_files(ws: Any) -> list[str]:
    try:
        cp = ws._git_bytes("ls-files", "-z", check=False)
        return [os.fsdecode(x) for x in (cp.stdout or b"").split(b"\0") if x]
    except Exception:  # noqa: BLE001 - 목록을 못 얻으면 남은 파일을 말하지 않는다
        return []


def _apply(orch: Any, plan: nz.Plan, edit: nz.PomEdit) -> dict[str, str]:
    """계획대로 파일을 옮기고 pom을 쓴다. 덮어쓸 파일은 실행 폴더에 먼저 저장한다. 저장한 경로를 반환한다."""
    ws = orch.ws
    root = Path(ws.root)
    saved: dict[str, str] = {}
    base = Path(ws.run_dir) / "normalize" / "replaced"
    for t in plan.replaced:
        dst = base / t
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / t, dst)
        saved[t] = dst.relative_to(Path(ws.run_dir)).as_posix()
    for m in plan.copied:                          # 원래 파일을 옮기기 전에 복사부터 한다
        dst = root / m.target
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / m.source, dst)
    for m in plan.moved:
        dst = root / m.target
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            dst.unlink()
        shutil.move(str(root / m.source), str(dst))
    # 옮긴 뒤 비게 된 폴더는 지운다. git은 빈 폴더를 기록하지 않으니 되돌릴 때 필요한 폴더는 다시 생긴다
    for m in plan.moved:
        d = (root / m.source).parent
        while d != root and root in d.parents:
            try:
                d.rmdir()
            except OSError:
                break
            d = d.parent
    (root / plan.module / "pom.xml").write_bytes(edit.data)
    return saved


def _prove(orch: Any, first: dict[str, Any], first_bytes: bytes, rec: Any, touched: set[str] | None = None
           ) -> tuple[bool, dict[str, dict[str, int]], list[dict[str, str]], str]:
    """옮긴 트리를 복사본에서 원래 방식대로 다시 빌드해 목록을 만들고 첫 목록과 양쪽으로 비교한다.
    (통과, 종류별 수, 차이 목록, 실패 이유)를 반환한다. 실패하면 첫 목록과 기록을 되돌려 둔다."""
    pc = getattr(orch.cfg, "packaging_check", None)
    seconds = orch._packaging_time_limit(pc)
    if seconds < 60.0:
        return False, {}, [], "no time was left to rebuild the as-is artifact"
    t0 = orch.clock()
    try:
        orch._packaging_observe_run(rec, pc, time.monotonic() + seconds, proof=True)
    except Exception as e:  # noqa: BLE001 - 다시 빌드하지 못하면 증명하지 못한 것이다
        orch._packaging_asis = None
        orch._packaging = rec.model_copy(update={"why": f"{type(e).__name__}: {e}"})
    finally:
        orch._timed("normalize_proof", t0)
    second = orch._packaging_asis
    if second is None:
        why = getattr(orch._packaging, "why", "") or "no listing"
        _restore_first(orch, first, first_bytes, rec, None)
        return False, {}, [], f"the as-is artifact could not be rebuilt from the new layout: {why}"
    ok, counts, diffs = nz.proof_compare(first, second)
    if not ok:
        _restore_first(orch, first, first_bytes, rec, second)
        return False, counts, diffs, nz.proof_why(diffs, touched)
    return True, counts, diffs, ""


def _restore_first(orch: Any, first: dict[str, Any], first_bytes: bytes, rec: Any, second: dict | None) -> None:
    ws = orch.ws
    try:
        (logs_dir(ws) / "asis-artifacts.json").write_bytes(first_bytes)
        if second is not None:
            (Path(ws.run_dir) / "normalize").mkdir(parents=True, exist_ok=True)
            (Path(ws.run_dir) / "normalize" / PROOF_LISTING).write_text(
                json.dumps(second, indent=1, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        log.warning("normalize: the first listing could not be written back: %s", e)
    orch._packaging_asis = first
    orch._packaging = rec


def _undo(orch: Any, pre: str) -> None:
    """트리를 정규화 전 커밋으로 되돌린다. 덮어쓴 파일도 커밋에서 돌아온다. 되돌리지 못하면 RuntimeError를 던진다."""
    ws = orch.ws
    try:
        ws.revert_to(pre)
    except Exception as e:
        raise RuntimeError(f"the normalisation could not be undone: {type(e).__name__}: {e}") from e
    if ws.head() != pre or ws.status_paths():
        raise RuntimeError("the normalisation could not be undone: the tree is not back at the commit before")


def _undone(orch: Any, report: Any, plan: nz.Plan, why: str, counts: dict, diffs: list[dict[str, str]]) -> bool:
    texts = [nz.diff_text(d) for d in diffs[:10]]
    rec = LayoutNormalization(state="undone", module=plan.module, artifact=plan.artifact, why=why,
                              pom=posixpath.join(plan.module, "pom.xml"), tops=list(plan.tops),
                              moved=[_move_dict(m) for m in plan.moved], copied=[_move_dict(m) for m in plan.copied],
                              proof=counts, differences=texts)
    orch._normalization = rec
    report.layout_normalization = rec
    orch._flag(nz.NOT_NORMALIZED_FLAG)
    line = nz.undone_line(plan.module, why)
    if line not in report.manual_followups:
        report.manual_followups.insert(orch._first_lines_end(report), line)
    orch.ws.journal({"event": "layout_normalize_undone", "module": plan.module, "why": why, "proof": counts,
                     "differences": texts, "head": orch.ws.head()})
    log.warning("normalize: undone for %s: %s", plan.module, why)
    return False


def _refused(orch: Any, report: Any, module: str, why: str) -> bool:
    rec = LayoutNormalization(state="refused", module=module, why=why)
    orch._normalization = rec
    report.layout_normalization = rec
    line = nz.refused_line(module, why)
    if line not in report.manual_followups:
        report.manual_followups.insert(orch._first_lines_end(report), line)
    orch.ws.journal({"event": "layout_normalize_refused", "module": module, "why": why})
    log.info("normalize: not tried for %s: %s", module or "?", why)
    return False


def finalize_lines(orch: Any, report: Any, origins: dict[str, str] | None) -> None:
    """정규화가 통과한 실행의 인수인계 줄을 기록과 결과 트리로 만들어 맨 앞에 둔다. 예외를 던지지 않는다.
    ``origins``는 결과 파일마다 올린 프로젝트의 원래 파일이다. 없으면 결과의 폴더는 말하지 않는다."""
    rec = getattr(orch, "_normalization", None)
    if getattr(rec, "state", "") != "normalized":
        return
    try:
        places = nz.final_places(list(rec.moved), origins)
        rec.result_places = dict(places[0]) if places is not None else {}
        report.layout_normalization = rec
        lines = nz.record_lines(rec, places)
    except Exception as e:  # noqa: BLE001 - 문장을 만들지 못해도 실행은 끝난다
        log.warning("normalize: the hand-over lines could not be written: %s: %s", type(e).__name__, e)
        return
    keep = [ln for ln in report.manual_followups if not str(ln).startswith(nz.DONE_PREFIX)]
    report.manual_followups[:] = lines + keep


def _path_map(rec: Any) -> tuple[dict[str, str], dict[str, str]]:
    """옮긴 자리(파일, 폴더)를 올린 프로젝트의 자리로 되돌리는 표를 반환한다. 폴더는 원래 폴더가 하나일 때만 넣는다."""
    files = {str(m.get("target")): str(m.get("source")) for m in [*(rec.moved or []), *(rec.copied or [])]}
    roots: dict[str, set[str]] = {}
    for m in [*(rec.moved or []), *(rec.copied or [])]:
        tgt, tail = str(m.get("target") or ""), str(m.get("tail") or "")
        troot = tgt[: -len(tail)].rstrip("/") if tail and tgt.endswith("/" + tail) else posixpath.dirname(tgt)
        roots.setdefault(troot, set()).add(str(m.get("source_root") or ""))
    folders = {k: next(iter(v)) for k, v in roots.items() if len(v) == 1 and k}
    return files, folders


def _mapped(text: str, files: dict[str, str], folders: dict[str, str]) -> str:
    import re
    for old in sorted(files, key=len, reverse=True):
        text = re.sub(rf"(?<![\w/.-]){re.escape(old)}(?![\w/.-])", files[old].replace("\\", r"\\"), text)
    for old in sorted(folders, key=len, reverse=True):
        text = re.sub(rf"(?<![\w/.-]){re.escape(old)}(?![\w.-]|/[\w.-])", folders[old].replace("\\", r"\\"), text)
    return text


def upload_paths(orch: Any, report: Any) -> None:
    """정규화가 옮긴 자리를 가리키는 보고서 문장과 경로를 올린 프로젝트의 자리로 되돌린다. 예외를 던지지 않는다.
    두 번째 분석과 그 뒤 단계는 옮긴 뒤의 자리(모듈의 표준 폴더)를 적는다. 그 자리는 올린 프로젝트에도 결과에도 없다.

    Mapped: the externalized-config references (the table of properties to set), the plan notes, every phase's
    notes, the hand-over (every string and list of strings in it) and the manual follow-ups other than the
    normalisation's own lines. A moved file maps to its upload source; a module folder maps to the one upload
    folder its files came from (a folder fed from several upload folders is left as written). Called right before
    the report is written; the journal and the files of the run are not changed."""
    rec = getattr(orch, "_normalization", None)
    if getattr(rec, "state", "") != "normalized":
        return
    files, folders = _path_map(rec)
    try:
        for inv in (getattr(report, "properties", None), getattr(getattr(report, "profile", None), "properties", None)):
            for f in list(getattr(inv, "findings", None) or []):
                for r in list(getattr(f, "refs", None) or []):
                    if getattr(r, "file", None) in files:
                        r.file = files[r.file]
        plan = getattr(report, "plan", None)
        if plan is not None:
            plan.notes = [_mapped(n, files, folders) for n in plan.notes]
        for pr in report.phases or []:
            pr.notes = [_mapped(n, files, folders) for n in getattr(pr, "notes", None) or []]
        report.manual_followups = [ln if str(ln).startswith(nz.DONE_PREFIX) else _mapped(ln, files, folders)
                                   for ln in report.manual_followups]
        h = getattr(report, "handover", None)
        if h is not None:
            for name in type(h).model_fields:
                v = getattr(h, name)
                if isinstance(v, str):
                    setattr(h, name, v if v.startswith(nz.DONE_PREFIX) else _mapped(v, files, folders))
                elif isinstance(v, list) and all(isinstance(x, str) for x in v):
                    setattr(h, name, [x if x.startswith(nz.DONE_PREFIX) else _mapped(x, files, folders) for x in v])
    except Exception as e:  # noqa: BLE001 - 경로를 되돌리지 못해도 실행은 끝난다
        log.warning("normalize: report paths not mapped back to the upload: %s: %s", type(e).__name__, e)
