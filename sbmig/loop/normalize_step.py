"""모듈 밖 폴더에서 산출물을 만드는 모듈을 표준 폴더로 옮기고, 원래 산출물이 같은지 다시 빌드해 확인하는 모듈.

The orchestrator calls `normalize_layout` at the end of planning, right after the as-is listing exists and before
any step changes the tree. Passed: the caller restores the report to what it was before the analysis and runs
analysis and planning once more on the normalised tree (`Orchestrator._after_normalize`), so the profile, the
flags, the plan, the recipes' input and the as-is listing are those of the normalised tree. Not passed: the tree is
back at the commit before, the first listing is back in `logs/asis-artifacts.json`, and the run stops there
(`stop_run`) when going on would deliver a result without those files; a run that keeps the project's directories goes
on as it would without this step, and so does every run with `normalize.on_failure: continue`. A rebuilt artifact that
differs in few entries, none the application is wired from (`normalize.keep_differences`), passes too: the differences are in the record, the journal, the flag `layout-differs` and one hand-over line. From the first file written to the end of the proof a SIGTERM is an interrupt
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
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

from sbmig.core.models import FLOW_FULL, FRAMEWORK_MODE_CONVERT, LayoutNormalization, Phase, StepKind
from sbmig.core.workspace import logs_dir
from sbmig.restructure import normalize as nz

log = logging.getLogger("sbmig.loop.normalize")

FIRST_LISTING = "asis-artifacts-first.json"     # 정규화가 통과했을 때 남겨 두는 첫 목록(옮기기 전 트리)
PROOF_LISTING = "proof-artifacts.json"          # 증명이 실패했을 때 남겨 두는 두 번째 목록


def _tracked(ws: Any):
    """경로 목록에서 git이 추적하는 것만 골라 주는 함수를 만든다. 정규화 계획이 옮길 파일을 정할 때 쓴다."""
    def fn(paths: list[str]) -> set[str]:
        # git을 한 번 불러 추적 목록 전체를 받고 이름으로 고른다. 경로를 인자로 넘기면 호출 수가 파일 수를 따라 늘고,
        # Windows에서는 명령줄 길이 제한에 걸릴 수 있다. 목록을 못 얻으면 추적하지 않는 것으로 본다
        known = set(_tracked_files(ws))
        return {p for p in paths if p in known}
    return fn


def joined_modules(orch: Any, artifact_modules: set[str]) -> set[str]:
    """``<parent>``로만 이어져 접수가 만든 루트 pom에 들어온 산출물 모듈을 반환한다. 정규화 대상으로 삼지 않는다.
    이런 모듈까지 대상이 되면 대상이 둘이 되어, 들어오기 전에는 되던 정규화를 하지 못한다.

    A module belongs to the deepest folder of the generated root's list that holds it (`parent_only`)."""
    g = orch._generated_root_record()
    joined = set(g.get("parent_only") or [])
    listed = joined | set(g.get("modules") or [])
    out: set[str] = set()
    for m in artifact_modules if joined else ():
        over = [d for d in listed if m == d or m.startswith(d + "/")]
        if over and max(over, key=len) in joined:
            out.add(m)
    return out


def wanted(orch: Any) -> bool:
    """이 실행에서 정규화를 해 볼 수 있으면 True를 반환한다.
    전체 이관이고 ``normalize.mode``가 auto이며 원래 산출물 목록이 있을 때다. 한 실행에 한 번만 한다.
    프레임워크 프로젝트 실행은 업그레이드 방식이나 JDK, Jakarta만 올리는 방식이고 ``normalize.framework``가 true일 때만 한다."""
    from sbmig.core.models import FRAMEWORK_MODE_REDUCED, FRAMEWORK_MODE_UPGRADE
    ncfg = getattr(orch.cfg, "normalize", None)
    mode = str(getattr(ncfg, "mode", "auto") or "auto")
    if mode != "auto" or orch._normalization is not None:
        return False
    if orch._flow != FLOW_FULL or orch._dry_run or orch._framework_mode == FRAMEWORK_MODE_CONVERT:
        return False
    if orch.reduced_scope:
        if not bool(getattr(ncfg, "framework", True)):
            return False
        if orch._framework_mode not in (FRAMEWORK_MODE_UPGRADE, FRAMEWORK_MODE_REDUCED):
            return False
    return orch._packaging_asis is not None and orch._packaging is not None


def normalize_layout(orch: Any, report: Any) -> bool:
    """정규화를 해 보고, 옮긴 트리로 다시 만든 원래 산출물이 양쪽으로 같거나 조금만 다르면 True를 반환한다.
    - 대상이 없거나 옮길 파일이 없으면 로그와 저널에 한 줄만 남기고 False를 반환한다
    - 하지 않을 이유가 있으면 그 줄을 남기고 False를 반환한다
    - 클래스와 배포 서술자, ``web.xml``이 가리키는 설정 파일이 모두 같고 다른 항목이 적으면(``normalize.keep_differences``)
      옮긴 채로 두고 다른 항목을 기록에 남긴다
    - 클래스가 다르거나 다른 항목이 많거나 빌드를 못 하면 모두 되돌리고 False를 반환한다
    - 중단(Ctrl-C, SIGTERM)이 오면 모두 되돌린 뒤 다시 던진다
    True면 호출한 쪽이 분석과 계획을 다시 실행한다. False면 호출한 쪽이 ``stop_run``으로 실행을 멈출지 정한다.
    되돌리지 못하면 RuntimeError를 던진다.

    Journal `layout_normalized` / `layout_normalize_undone` / `layout_normalize_refused` / `layout_normalize_none`. The
    flag of a passed normalisation is added by the caller after it restored the report; its hand-over lines at the end
    of the run."""
    if not wanted(orch):
        return False
    from sbmig.analyze.packaged import module_infos
    from sbmig.analyze.pom_parser import find_pom_files
    ws = orch.ws
    first: dict[str, Any] = orch._packaging_asis
    # 계획과 증명은 소스 사본이 아닌 클래스패스 java 파일도 리소스 항목으로 본다
    first_j = nz.proof_listing(first)
    module_hint = ""
    uncompiled: list[str] = []          # 원래 빌드가 컴파일하지 못해 소스 폴더 기준으로 옮기는 소스
    uncompiled_error = ""
    try:
        poms = find_pom_files(ws)
        infos = module_infos(ws.root, poms)
        artifact_modules = {m.dir for m in infos if m.packaging != "pom" and m.dir}
        joined = joined_modules(orch, artifact_modules)
        groups = nz.candidate_entries(first_j, artifact_modules, is_outside_build=ws.is_outside_build,
                                      exists=lambda p: (ws.root / p).is_file(), skip=joined)
        if not groups:
            return _nothing(orch, "no-outside-entry",
                            "the as-is artifacts hold no file from outside a module; nothing to move")
        module_hint = min(groups)
        if first.get("outdated_deleted"):
            # 같은 복사본에서 다시 한 빌드의 war 플러그인이 파일을 지웠다. 이 목록은 프로젝트의 빌드가 만드는 산출물이 아니다
            raise nz.Refused(nz.outdated_why(first, jdk_name(orch)))
        effective = _effective_props(ws)
        files = _tracked_files(ws)
        java_files = [f for f in files if f.endswith(".java")]

        def plan_and_edit(listing: dict[str, Any], extra: list[tuple[str, str]] | None) -> tuple[Any, Any, dict[str, str]]:
            p = nz.plan_normalization(ws.root, listing, artifact_modules, is_outside_build=ws.is_outside_build,
                                      tracked=_tracked(ws), java_files=java_files,
                                      class_roots=lambda m: nz.compiled_source_roots(ws.root, m, effective),
                                      uncompiled=extra, skip=joined)
            if p is None:
                return None, None, {}
            # 옮길 jar를 가리키는 systemPath는 새 자리로 바꾼다. 고치지 않는 곳에서도 가리키면 옮기지 않고 복사한다
            named = nz.follow_system_paths(ws.root, p, poms, effective)
            others = []
            for rel in poms:
                if rel != posixpath.join(p.module, "pom.xml"):
                    try:
                        others.append((ws.root / rel).read_bytes()[: nz.POM_READ_MAX].decode("utf-8",
                                                                                              errors="replace"))
                    except OSError:
                        continue
            res_dir = posixpath.join(p.module, nz.STANDARD["resource"]) + "/"
            placed = any(t.startswith(res_dir) for t in [m.target for m in p.moves] + list(p.already))
            # 다른 모듈이 이 모듈 안에서 읽는 폴더. 지울 실행이 그곳에 넣던 파일은 따로 알린다
            inputs = nz.other_module_inputs(ws.root, p.module, [m.dir for m in infos], effective)
            return p, nz.edit_pom(ws.root, p.module, effective=effective, other_pom_texts=others,
                                  resources_placed=placed, other_inputs=inputs, files=files,
                                  system_paths=named), named
        plan, edit, named_jars = plan_and_edit(first_j, None)
        if plan is None:
            return _nothing(orch, "nothing-to-move", ALREADY_INSIDE.format(module=module_hint))
        # 지울 컴파일 설정의 소스 폴더에 목록이 설명하지 못하는 java 파일이 있으면 옮기지 않는다
        loose = nz.uncompiled_sources(java_files, edit.stopped_roots, first, plan.module, edit.stopped_filters)
        if loose:
            # 원래 빌드가 컴파일했는지는 목록을 만들 때 정했다(compile_verdict). 같은 판단을 여기서도 쓴다
            # 로그에 오류 문장이 없으면 산출물이 보인 사실(클래스가 나오지 않았다)을 그대로 말한다
            err = str(first.get("compile_error") or "") if "compile_error" in first else ""
            if nz.compiled_nothing_of(err) is not None:
                # 오류 문장 없이 class 파일만 없던 빌드다. Maven이 이 모듈을 컴파일한다고 기록했을 때만 오류로 본다
                n = {str(x[0]): int(x[1]) for x in first.get("compile_nothing") or []}.get(plan.module)
                err = nz.compiled_nothing_sentence(plan.module, n) if n else ""
            if not err:
                raise nz.Refused(nz.unaccounted_why(loose, edit.stopped_roots, first, plan.module))
            if not bool(getattr(getattr(orch.cfg, "normalize", None), "uncompiled", True)):
                raise nz.Refused(nz.uncompiled_why(loose, err, jdk_name(orch)))
            # 컴파일하지 못한 소스는 컴파일러의 소스 폴더 기준으로 옮기고, 그 클래스는 증명에서 비교하지 않는다
            extra = _with_roots(loose, edit.stopped_roots)
            first_j = nz.proof_listing(first, loose)
            plan, edit, named_jars = plan_and_edit(first_j, extra)
            if plan is None:
                return _nothing(orch, "nothing-to-move", ALREADY_INSIDE.format(module=module_hint))
            uncompiled = sorted(loose)
            uncompiled_error = err
        if "compile_error" in first:
            # 클래스가 없는 java 파일이 리소스인지 소스인지는 지울 컴파일 설정의 소스 폴더로만 정한다
            folders, n = nz.unread_compile(first, plan.module, edit.stopped_roots, loose)
            if n:
                raise nz.Refused(nz.unread_compile_why(posixpath.join(plan.module, "pom.xml"), folders, n))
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
    # pom을 고치면 EAR의 작업 폴더를 채우던 복사 작업을 읽을 수 없어 먼저 읽어 둔다
    ear_from = nz.ear_copies(ws.root, plan.module, effective, [m.source for m in plan.moves])
    ear: dict[str, Any] | None = None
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
            # 컴파일하지 못한 소스와 그 새 자리(같은 내용이 이미 있어 옮기지 않은 자리도)다
            moved_loose = set(uncompiled) | {posixpath.join(plan.module, nz.STANDARD["class"],
                                                            f[len(r):].lstrip("/") if r else f)
                                             for f, r in _with_roots(uncompiled, edit.stopped_roots)}
            loose_modules = [plan.module] if uncompiled else []
            ok, counts, diffs, why = _prove(orch, first, first_bytes, rec0, touched, uncompiled, moved_loose,
                                            loose_modules)
            cut = nz.drop_ear(ws.root, plan.module) if not ok and nz.stopped_in_ear(why) else None
            if cut is not None:
                # 지운 복사 작업이 EAR의 파일을 넣던 모듈이다. EAR 없이 한 번만 더 만들어 비교한다
                pom_rel = posixpath.join(plan.module, "pom.xml")
                (Path(ws.root) / pom_rel).write_bytes(cut[0])
                sha = ws.commit(nz.EAR_COMMIT_MESSAGE.format(module=plan.module), paths=[pom_rel])
                log.info("normalize: the proof build stopped in the EAR plugin; %d execution(s) of it removed from %s, the "
                         "as-is artifact is built once more", cut[1]["count"], pom_rel)
                ok, counts, diffs, why = _prove(orch, first, first_bytes, rec0, touched, uncompiled, moved_loose,
                                                loose_modules, without_ear=plan.module)
                if ok:
                    ear = {**cut[1], "artifact": plan.artifact,
                           "folders": list(dict.fromkeys(f for fs in ear_from.values() for f in fs))}
                else:
                    why = f"{why}; {nz.EAR_TRIED}"
        except Exception as e:  # noqa: BLE001 - 옮기거나 증명하다 실패하면 되돌리고 지금처럼 진행한다
            _undo(orch, pre, plan)
            _restore_first(orch, first, first_bytes, rec0, None)
            return _undone(orch, report, plan, f"the step failed ({type(e).__name__}: {e})", {}, [])
        except BaseException:
            # 중단은 트리와 첫 목록을 되돌린 뒤 그대로 다시 던진다. 실행은 다른 곳의 중단과 똑같이 끝난다
            _undo(orch, pre, plan)
            _restore_first(orch, first, first_bytes, rec0, None)
            _undone(orch, report, plan, "the run was interrupted", {}, [])
            raise
        if not ok:
            _undo(orch, pre, plan)
            return _undone(orch, report, plan, why, counts, diffs)
    proof = orch._packaging_asis
    try:
        (Path(ws.run_dir) / "normalize").mkdir(parents=True, exist_ok=True)
        (Path(ws.run_dir) / "normalize" / FIRST_LISTING).write_bytes(first_bytes)
    except OSError as e:
        log.warning("normalize: the first listing was not kept: %s", e)
    if uncompiled and isinstance(proof, dict):
        # 남는 목록은 증명의 것이다. 컴파일 오류와 JDK는 올린 프로젝트의 자리와 JDK로 적은 첫 목록의 것을 쓴다
        for k in ("compile_error", "compile_jdk"):
            if k in first:
                proof[k] = first[k]
        try:
            (logs_dir(ws) / "asis-artifacts.json").write_text(json.dumps(proof, indent=1, ensure_ascii=False),
                                                              encoding="utf-8")
        except OSError as e:
            log.warning("normalize: the kept listing was not rewritten: %s", e)
    files = _tracked_files(ws)
    fed = nz.fed_record(edit.fed)
    fed_sources = {str(x.get("source") or "") for r in fed for x in r["entries"]}
    # 다른 모듈의 산출물에 들어가던 파일은 "원래 산출물에 없던 파일"이 아니다. 그 파일은 따로 한 줄로 알린다
    # systemPath 때문에 원래 자리에 둔 파일도 산출물에 들어 있던 파일이라 따로 알린다
    told = fed_sources | set(plan.kept)
    if ear is not None:
        told |= {f for f in files if any(f == d or f.startswith(d + "/") for d in ear["folders"])}
        for r in edit.removals:
            # EAR의 폴더를 채우던 복사는 표준 빌드가 대신하지 않는다. 더는 실행하지 않는 작업이다
            r.gone += [t for t in r.taken if t in ear_from]
            r.taken = [t for t in r.taken if t not in ear_from]
    left = nz.left_files([f for f in files if f not in told], plan.tops, {m.source for m in plan.moved})
    sc = nz.source_copies(first, plan.module)
    uc = (nz.uncompiled_record(uncompiled, uncompiled_error, listing=first, module=plan.module) if uncompiled
          else None)
    if uc and diffs:
        uc["differs"] = True                  # 보고서가 "나머지 파일은 모두 같다"고 쓰지 않게 한다
    sp = nz.system_path_record(plan, edit, named_jars)
    copies = fed + ([sc] if sc else []) + ([uc] if uc else []) + ([sp] if sp else []) + ([ear] if ear else [])
    ant = nz.ant_files_naming(ws.root, [f for f in files if posixpath.basename(f) == "build.xml"],
                              {m.source for m in plan.moved})
    rec = LayoutNormalization(
        state="normalized", module=plan.module, artifact=plan.artifact, pom=posixpath.join(plan.module, "pom.xml"),
        tops=list(plan.tops), moved=[_move_dict(m) for m in plan.moved], copied=[_move_dict(m) for m in plan.copied],
        replaced=[{"target": t, "source": next((m.source for m in plan.moves if m.target == t), ""),
                   "saved": saved.get(t, "")} for t in plan.replaced],
        removed=[r.what for r in edit.removals] + ([f"{ear['label']}: assembled the EAR"] if ear else []), removals=[r.as_dict() for r in edit.removals] + copies, left=left,
        ant_files=ant, proof=counts, commit=sha, why=why, differences=[nz.diff_text(d) for d in diffs[:10]],
        difference_counts=nz.difference_counts(diffs), hidden=list(plan.hidden))
    orch._normalization = rec
    ws.journal({"event": "layout_normalized", "module": plan.module, "commit": sha,
                "moved": rec.moved, "copied": rec.copied, "replaced": rec.replaced, "removed": rec.removed,
                "carried": {r.label: r.carried for r in edit.removals if r.carried},
                "proof": counts, "entries": len((proof or {}).get("entries") or []),
                "left": {k: len(v) for k, v in left.items()}, "ant_files": ant,
                **({"source_copies": {"count": sc["count"], "files": sc["files"]}} if sc else {}),
                **({"fed_elsewhere": fed} if fed else {}),
                **({"system_paths": {"count": sp["count"], "copied": len(sp["kept"])}} if sp else {}),
                **({"ear_dropped": {"count": ear["count"], "folders": ear["folders"]}} if ear else {}),
                **({"hidden": rec.hidden} if rec.hidden else {}),
                **({"uncompiled": len(uncompiled), "compile_error": uncompiled_error} if uncompiled else {}),
                **({"differences": rec.differences, "difference_counts": rec.difference_counts} if diffs else {})})
    if sp:
        log.info("normalize: %d <systemPath> value(s) of %s now name the files at their new place (%s); %d file(s) copied, "
                 "not moved, for a <systemPath> in another pom or a profile", sp["count"], rec.pom,
                 ", ".join(sp["folders"]) or "-", len(sp["kept"]))
    if rec.hidden:
        k = len(rec.hidden)
        log.info("normalize: %d file(s) the project's ignore rules hide were copied into %s, the originals stay: %s%s",
                 k, plan.module, ", ".join(rec.hidden[:5]), f" (+{k - 5} more)" if k > 5 else "")
    if diffs:
        n = rec.difference_counts
        log.warning("normalize: %s builds from its own folders now (%d moved, %d copied); kept although the rebuilt "
                    "artifact differs (%d lost, %d changed, %d added of %d): %s",
                    plan.module, len(plan.moved), len(plan.copied), n["lost"], n["changed"], n["added"],
                    _compared(counts), why)
    elif uncompiled:
        log.info("normalize: %s builds from its own folders now (%d moved, %d copied); the as-is artifact is the same "
                 "apart from the classes, which were not compared because the original build did not compile "
                 "(%d source file(s) moved by the compiler's source folder)",
                 plan.module, len(plan.moved), len(plan.copied), len(uncompiled))
    else:
        log.info("normalize: %s builds from its own folders now (%d moved, %d copied); the as-is artifact is the "
                 "same", plan.module, len(plan.moved), len(plan.copied))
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
    if "/../" in rel:
        # 따로 띄운 javac는 pom에 쓰인 경로(APP/WEB/../../DEV/src)를 그대로 출력한다. 읽는 사람이 아는 경로로 줄인다
        rel = posixpath.normpath(rel)
        rel = "" if rel.startswith("../") else rel
    msg = m.group("msg").strip()
    return f"{rel}:[{m.group('lc')}] {msg}" if rel else msg


def jdk_name(orch: Any) -> str:
    """정규화를 거절하는 문장에 쓸, 원래 빌드를 실행한 JDK의 이름을 반환한다.
    ``build.asis_java_home``을 쓸 수 없는 실행은 JDK가 하나라 ``this JDK``다."""
    major = getattr(getattr(orch, "_packaging", None), "asis_jdk", None)
    if getattr(orch, "_asis_jdk", None) is None or not isinstance(major, int):
        return "this JDK"
    return f"JDK {major}"


_LINE_MAX = 64 * 1024                       # 한 줄에서 읽는 상한. 그보다 긴 줄은 앞부분만 본다
_WERROR = "warnings found and -Werror specified"


# 플러그인 실행의 시작 줄: "[INFO] --- maven-compiler-plugin:3.3:compile (id) @ 모듈 ---", 새 Maven은 "compiler:3.3:compile"
_GOAL_HEAD = re.compile(r"^\[INFO\] --- (?:\S+:)?(?P<plugin>[^\s:]+):[^\s:]+:(?P<goal>[\w-]+) \(.*\) @ (?P<aid>\S+) ---$")
# 플러그인 실행이 끝났음을 알려 주는 줄. 오류 묶음을 두르는 긴 줄표는 끝이 아니다
_GOAL_END = re.compile(r"^\[INFO\] (?:(?:---|>>>|<<<) |-+< .* >-+$|BUILD (?:SUCCESS|FAILURE)|Reactor Summary)")
_COMPILING = re.compile(r"^\[INFO\]\s+Compiling (?P<n>\d+) source files?(?: with \S+ \[.*?\])? to (?P<dir>\S.*)$")


class _CompileSection:
    """로그를 차례로 읽으며 지금 줄이 컴파일러 플러그인의 ``compile`` 실행 안에 있는지 기억하는 클래스.
    ``aid``는 그 실행의 모듈 artifactId다. 다른 실행 안이거나 실행 밖이면 None이다. ``testCompile``은 세지 않는다."""

    def __init__(self) -> None:
        self.aid: str | None = None

    def read(self, ln: str) -> None:
        """로그 한 줄을 읽어 ``aid``를 고친다. 줄은 앞뒤 공백을 뗀 것이다."""
        if not ln.startswith("[INFO] "):
            return
        m = _GOAL_HEAD.match(ln)
        if m:
            ours = m.group("plugin") in ("maven-compiler-plugin", "compiler") and m.group("goal") == "compile"
            self.aid = m.group("aid") if ours else None
        elif _GOAL_END.match(ln):
            self.aid = None


def _error_of_line(ln: str, run_dir: str, compiling: bool = False) -> tuple[bool, str] | None:
    """Maven 로그 한 줄이 컴파일 오류인지 확인한다. ``run_dir``은 오류 문장에서 서버 경로를 지우는 데 쓴다.
    ``compiling``은 컴파일러 플러그인의 ``compile`` 실행 안의 줄인지다. 그 안에서는 파일 이름이 없는 ``error:`` 줄도 오류다.
    - (True, 오류 문장): 오류 내용이 있는 줄이다
    - (True, ""): ``COMPILATION ERROR``처럼 오류가 있다는 표시뿐인 줄이다. 내용은 뒤의 줄에서 찾는다
    - None: 컴파일 오류가 아니다"""
    s = ln.strip()
    if s.startswith("[ERROR]"):
        body = s[len("[ERROR]"):].strip()
        if body.startswith("COMPILATION ERROR"):
            return True, ""
        if _WERROR in body:
            return True, _WERROR
        if _JAVAC_LINE.match(body) or nz._SOURCE_LEVEL.search(body):  # noqa: SLF001
            return True, compile_error_text(body, run_dir).replace("`", "'")[:200]
        if compiling and body.startswith("error:"):
            return True, body[len("error:"):].strip().replace("`", "'")[:200]
    elif s.startswith("[WARNING]"):
        body = s[len("[WARNING]"):].strip()
        if body.startswith("error:"):
            return True, body[len("error:"):].strip().replace("`", "'")[:200]
        m = _JAVAC_LINE.match(body)
        if m and m.group("msg").strip().startswith("error:"):
            return True, compile_error_text(body.replace("] error: ", "] ", 1), run_dir).replace("`", "'")[:200]
    return None


def _scan(lines: Any, run_dir: str) -> tuple[bool, str]:
    """로그 줄을 차례로 읽어 (컴파일 오류가 있는지, 첫 오류 문장)을 반환한다. 오류 문장을 찾으면 바로 멈춘다.
    오류가 없거나, 있다는 표시만 있고 내용을 찾지 못했으면 문장은 빈 문자열이다."""
    found = False
    section = _CompileSection()
    for ln in lines:
        section.read(ln.strip())
        hit = _error_of_line(ln, run_dir, section.aid is not None)
        if hit is None:
            continue
        if hit[1]:
            return True, hit[1]
        found = True
    return found, ""


def compile_error_in(text: str, run_dir: str = "") -> tuple[bool, str]:
    """Maven 로그 글에 컴파일 오류가 있는지와 첫 오류 줄을 반환한다. 줄에 서버의 절대 경로는 넣지 않는다.

    Read as errors: `[ERROR] COMPILATION ERROR`, `[ERROR] warnings found and -Werror specified`, an `[ERROR]` javac
    line `<file>.java:[l,c] …`, an `[ERROR]` source level line, and the `[WARNING] error: …` / `[WARNING]
    <file>.java:[l,c] error: …` lines older compiler plugins print when `failOnError=false` turns javac's errors into
    warnings. Inside a `compile` execution of the compiler plugin every `[ERROR] error: …` line is an error too (a
    forked javac's error without a file). A plain `[WARNING]` javac line is a warning. The log alone never decides "it compiled": see
    `compile_verdict`."""
    return _scan((text or "").splitlines(), run_dir)


def _file_lines(path: Any) -> Iterator[str]:
    """로그 파일을 한 줄씩 읽어 돌려준다. 한 줄은 앞의 64 KiB만 돌려주고 나머지는 버린다.
    파일 크기에 상한이 없어 큰 로그도 메모리에 모두 올리지 않는다. 읽지 못하면 OSError를 던진다."""
    with open(path, "rb") as fh:
        while True:
            chunk = fh.readline(_LINE_MAX)
            if not chunk:
                return
            if not chunk.endswith(b"\n"):
                while True:
                    rest = fh.readline(_LINE_MAX)
                    if not rest or rest.endswith(b"\n"):
                        break
            yield chunk.decode("utf-8", errors="replace")


def compile_error_in_file(path: Any, run_dir: str = "") -> tuple[bool, str]:
    """Maven 로그 파일을 처음부터 끝까지 한 줄씩 읽어 컴파일 오류가 있는지와 첫 오류 줄을 반환한다.
    파일 크기에는 상한이 없고 한 줄은 앞의 64 KiB만 본다. 읽지 못하면 (False, "")를 반환한다."""
    try:
        return _scan(_file_lines(path), run_dir)
    except OSError:
        return False, ""


def compiled_lines(lines: Iterable[str]) -> list[tuple[str, int, str]]:
    """빌드 로그에서 Maven이 컴파일한다고 기록한 줄을 (모듈 artifactId, 소스 수, 출력 폴더)로 모아 반환한다.
    pom의 설정을 읽지 못해도 무엇을 어디로 컴파일했는지 이 줄로 알 수 있다. 테스트 컴파일은 넣지 않는다.
    빈 목록이면 이번 빌드가 새로 컴파일한 소스가 없는 것이다. 폴더는 로그에 쓰인 그대로다.

    Read: `Compiling N source file(s) to <dir>` and `Compiling N source files with javac [..] to <dir>` under a
    `--- …compiler:<version>:compile (<id>) @ <artifactId> ---` header. `Nothing to compile` gives no row."""
    out: list[tuple[str, int, str]] = []
    section = _CompileSection()
    for raw in lines:
        ln = raw.strip()
        section.read(ln)
        if section.aid is None:
            continue
        m = _COMPILING.match(ln)
        if m:
            out.append((section.aid, int(m.group("n")), m.group("dir")))
    return out


def copy_path(raw: str, bases: list[str], module: str | None) -> str | None:
    """로그에 쓰인 폴더를 빌드한 복사본 기준 경로로 바꾼다. ``bases``는 복사본 폴더의 절대 경로다.
    상대 경로는 ``module`` 폴더에서 시작한다. Windows 경로도 읽는다. 복사본 밖이거나 시작 폴더를 모르면 None이고,
    호출하는 쪽은 그 줄을 쓰지 않는다."""
    d = raw.strip().replace("\\", "/")
    if "\ufffd" in d:
        return None                                # 읽지 못한 문자가 있으면 어느 폴더인지 알 수 없다
    drive = re.match(r"^[A-Za-z]:/", d) is not None
    if not drive and not d.startswith("/"):
        if module is None or re.match(r"^[A-Za-z]:", d):
            return None
        rel = posixpath.normpath(posixpath.join(module, d))
        return None if rel == ".." or rel.startswith("../") else ("" if rel == "." else rel)
    d = posixpath.normpath(d)
    for base in bases:
        b = posixpath.normpath(base.replace("\\", "/"))
        same = d[: len(b)].lower() == b.lower() if drive else d.startswith(b)
        if same and d[len(b): len(b) + 1] in ("", "/"):
            return d[len(b):].strip("/")
    return None


def compiled_nothing(rows: list[tuple[str, int, str]], tree: Any, modules: list[tuple[str, str]],
                     listing: dict[str, Any], effective: dict[str, str] | None = None) -> list[tuple[str, int]]:
    """Maven이 컴파일한다고 기록했지만 그 출력 폴더에 class 파일이 하나도 없는 모듈을 (폴더, 소스 수)로 반환한다.
    ``rows``는 ``compiled_lines``의 결과다. 출력 폴더를 담은 가장 깊은 모듈을 그 소스의 모듈로 본다.
    모듈의 클래스가 원래 산출물 목록에 있거나 기록한 다른 출력 폴더에 있으면 컴파일한 모듈이므로 넣지 않는다.
    빈 목록이면 기록한 컴파일이 모두 class 파일을 남겼거나, 확인할 수 있는 줄이 없는 것이다.

    An empty folder alone proves nothing: a build may jar and delete a second output folder, and an execution that
    only runs annotation processors (`-proc:only`) writes no class. A folder no built module holds belongs to the module that logged the line. A module whose only sources are
    `package-info.java` is left out: javac writes no class for them."""
    root = Path(tree)
    bases = list(dict.fromkeys([str(root.absolute()), str(root.resolve())]))
    dirs = [m for m, packaging in modules if (packaging or "jar") != "pom"]
    by_aid: dict[str, list[str]] = {}
    for mod, aid in nz.artifact_ids(root, dirs).items():
        by_aid.setdefault(aid, []).append(mod)
    compiled = {str(e.get("module") or "") for e in listing.get("entries") or []
                if isinstance(e, dict) and e.get("kind") == "class"}
    out: dict[str, int] = {}
    for aid, n, raw in rows:
        named = by_aid.get(aid) or []
        logged = named[0] if len(named) == 1 else None      # 같은 이름의 모듈이 둘이면 어느 쪽인지 정하지 않는다
        folder = copy_path(raw, bases, logged)
        if n <= 0 or folder is None:
            continue
        owners = [m for m in dirs if not m or folder == m or folder.startswith(m + "/")]
        owner = max(owners, key=len) if owners else logged
        if owner is None:
            continue
        if any(f.is_file() for f in (root / folder).rglob("*.class")):
            compiled.add(owner)
        else:
            out[owner] = max(n, out.get(owner, 0))
    return [(m, n) for m, n in out.items() if m not in compiled and not nz.only_package_info(root, m, effective)]


_OUTDATED = re.compile(r"^\[INFO\]\s+deleting outdated resource (?P<name>\S.*?)\s*$")
OUTDATED_NAMES_MAX = 20                     # 목록에 두는 이름 수의 상한. 수는 전체 수다


def outdated_deleted_in(log_path: Any = None, text: str = "") -> list[str]:
    """war 플러그인이 웹 애플리케이션 폴더에서 지운 파일(``deleting outdated resource <이름>``)을 로그 순서대로 반환한다.
    로그 파일이 있으면 처음부터 끝까지 한 줄씩 읽고, 없으면 ``text``를 읽는다. 읽지 못하면 빈 목록이다.

    The war plugin from 3.3.0 on (`outdatedCheckPath`, default `WEB-INF/lib/`) logs this line at INFO for every file
    of the webapp folder older than the start of the build; the line is in 3.3.2, 3.4.0 and 3.5.1."""
    out: list[str] = []
    try:
        for ln in (_file_lines(log_path) if log_path else (text or "").splitlines()):
            m = _OUTDATED.match(ln.strip())
            if m and m.group("name") not in out:
                out.append(m.group("name"))
    except OSError:
        return []
    return out


class Verdict(NamedTuple):
    """원래 빌드가 소스를 컴파일했는지 정한 결과를 담는 클래스.
    ``failed``: 컴파일하지 못함, ``error``: 로그의 첫 오류, ``reason``: 로그에 오류가 없을 때의 영어 사실 문장,
    ``no_class``: (모듈, java 수), ``elsewhere``: (모듈, class 수), ``unreadable``: 출력 폴더를 정하지 못한 모듈.
    ``nothing``: 로그에 오류 문장이 없고 Maven이 컴파일한다고 기록했지만 class 파일이 없는 (모듈, 소스 수).
    이때 ``error``는 오류 문장 대신 그 사실 문장이다."""
    failed: bool
    error: str
    reason: str
    no_class: tuple = ()
    elsewhere: tuple = ()
    unreadable: tuple = ()
    nothing: tuple = ()


def no_class_sentence(module: str, sources: int, more: int = 0) -> str:
    """출력 폴더에 class 파일이 없는 모듈을 한 문장으로 쓴다. JDK는 쓰지 않는다."""
    where = nz.cs(module) if module else "the project root"
    return (f"module {where}: the original build produced no class file from its {sources} Java source(s)"
            + (f" (+{more} more module(s))" if more else ""))


def compile_verdict(listing: dict[str, Any], tree: Any, modules: list[tuple[str, str]], *, log_path: Any = None,
                    text: str = "", run_dir: str = "", effective: dict[str, str] | None = None) -> Verdict:
    """원래 빌드가 소스를 컴파일했는지 정한다.
    - 출력 폴더로 본다: Java 소스가 있는 모듈의 출력 폴더에 class 파일이 하나도 없으면 컴파일하지 못한 것이다
    - 로그로 본다: 빌드 로그 전체를 한 줄씩 읽어 컴파일 오류를 찾는다
    - 둘을 맞춰 본다: Maven이 컴파일한다고 기록했는데 출력 폴더에도 원래 산출물에도 클래스가 없으면 컴파일하지 못한 것이다
    하나라도 걸리면 컴파일하지 못한 것이다. 컴파일했지만 원래 산출물에 클래스가 없는 모듈은 따로 돌려준다.

    One decision for three uses: whether the as-is JDK's build is taken, whether the listing's classes are compared
    (`listing["compile_error"]`, `listing["classes_elsewhere"]`), and the normalisation's refusal. `log_path` (a file
    on disk) wins over `text`. `tree` is the copy the as-is build ran in; the output folders are read there. A module
    whose output folders cannot be decided is judged by the log alone (`unreadable`). The log's own `Compiling N
    source files to <dir>` lines need no pom (`compiled_nothing`): a build that printed no error sentence, left
    that folder without a class file and packaged no class of the module gives a non-empty `error`, the fact sentence."""
    if log_path:
        found, err = compile_error_in_file(log_path, run_dir)
    else:
        found, err = compile_error_in(text, run_dir)
    try:
        facts = nz.compile_facts(tree, modules, listing, effective)
    except Exception as e:  # noqa: BLE001 - 출력 폴더를 읽지 못하면 로그만으로 정한다
        log.debug("compile verdict: output folders not read: %s: %s", type(e).__name__, e)
        facts = nz.CompileFacts(unreadable=["*"])
    nothing: list[tuple[str, int]] = []
    try:
        rows = compiled_lines(_file_lines(log_path) if log_path else (text or "").splitlines())
        nothing = compiled_nothing(rows, tree, modules, listing, effective)
    except Exception as e:  # noqa: BLE001 - 컴파일 줄을 확인하지 못하면 나머지로 정한다
        log.debug("compile verdict: the compile lines were not checked: %s: %s", type(e).__name__, e)
    known = {m for m, _n in facts.no_class}
    facts.no_class += [x for x in nothing if x[0] not in known]
    empty = {m for m, _n in nothing}
    facts.elsewhere = [x for x in facts.elsewhere if x[0] not in empty]
    if err:
        nothing = []                               # 로그의 오류 문장이 있으면 그 문장이 까닭이다
    elif nothing:
        err = nz.compiled_nothing_sentence(*nothing[0], len(nothing) - 1)
    reason = ""
    if facts.no_class:
        mod, n = facts.no_class[0]
        reason = no_class_sentence(mod, n, len(facts.no_class) - 1)
    return Verdict(bool(found or facts.no_class), err, reason, tuple(facts.no_class), tuple(facts.elsewhere),
                   tuple(facts.unreadable), tuple(nothing))


def _with_roots(files: list[str], roots: list[str]) -> list[tuple[str, str]]:
    """파일마다 그 파일이 들어 있는 소스 폴더를 붙여 반환한다. 폴더는 ``uncompiled_sources``와 같은 순서로 고른다."""
    out: list[tuple[str, str]] = []
    for f in files:
        r = next((r for r in roots if r is not None and (not r or f == r or f.startswith(r + "/"))), None)
        if r is not None:
            out.append((f, r))
    return out


def _move_dict(m: nz.Move) -> dict[str, str]:
    return {"source": m.source, "target": m.target, "source_root": m.source_root, "tail": m.tail}


def _listing_bytes(ws: Any, first: dict[str, Any]) -> bytes:
    """옮기기 전 산출물 목록 파일의 내용을 받아 둔다. 확인 빌드가 이 파일을 덮어쓰므로, 실패하면 이 내용으로 되돌린다.
    파일을 읽을 수 없으면 메모리에 있는 목록으로 같은 내용을 만든다."""
    try:
        return (logs_dir(ws) / "asis-artifacts.json").read_bytes()
    except OSError:
        return json.dumps(first, indent=1, ensure_ascii=False).encode("utf-8")


def _effective_props(ws: Any) -> dict[str, str]:
    """접수 때 캡처한 effective pom의 속성을 반환한다. pom의 ``${…}`` 경로를 풀 때 쓴다.
    캡처가 없거나 읽지 못하면 빈 dict이고, pom에 직접 선언된 속성만으로 푼다."""
    try:
        from sbmig.build.effective import load_effective
        return {str(k): str(v) for k, v in (load_effective(ws).get("properties") or {}).items()}
    except Exception:  # noqa: BLE001 - effective 값이 없으면 pom 값만 쓴다
        return {}


def _tracked_files(ws: Any) -> list[str]:
    """git이 추적하는 파일의 경로를 모두 반환한다. 목록을 얻지 못하면 빈 목록이다."""
    try:
        cp = ws._git_bytes("ls-files", "-z", check=False)
        return [os.fsdecode(x) for x in (cp.stdout or b"").split(b"\0") if x]
    except Exception:  # noqa: BLE001 - 목록을 못 얻으면 남은 파일을 말하지 않는다
        return []


def _replaced_dir(ws: Any) -> Path:
    """덮어쓸 모듈 파일의 사본을 두는 실행 폴더 안의 폴더를 반환한다."""
    return Path(ws.run_dir) / "normalize" / "replaced"


def _apply(orch: Any, plan: nz.Plan, edit: nz.PomEdit) -> dict[str, str]:
    """계획대로 파일을 옮기고 pom을 쓴다. 덮어쓸 파일은 실행 폴더에 먼저 저장한다. 저장한 경로를 반환한다."""
    ws = orch.ws
    root = Path(ws.root)
    saved: dict[str, str] = {}
    base = _replaced_dir(ws)
    for t in plan.replaced:
        dst = base / t
        dst.parent.mkdir(parents=True, exist_ok=True)
        part = dst.with_name(dst.name + ".part")
        shutil.copy2(root / t, part)
        os.replace(part, dst)                      # 되돌리기가 이 사본을 쓰므로 끝까지 저장한 것만 제 이름을 갖는다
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


def _compared(counts: dict[str, dict[str, int]]) -> int:
    """비교한 첫 목록의 항목 수를 종류별 수에서 더한다. 옮긴 채로 둔 실행의 로그가 이 수를 쓴다."""
    return sum(int(c.get("asis", 0)) for c in counts.values())


def _prove(orch: Any, first: dict[str, Any], first_bytes: bytes, rec: Any, touched: set[str] | None = None,
           uncompiled: list[str] | None = None, moved_loose: set[str] | None = None,
           class_modules: list[str] | None = None, without_ear: str = ""
           ) -> tuple[bool, dict[str, dict[str, int]], list[dict[str, str]], str]:
    """옮긴 트리를 복사본에서 원래 방식대로 다시 빌드해 목록을 만들고 첫 목록과 양쪽으로 비교한다.
    (통과, 종류별 수, 차이 목록, 이유)를 반환한다. 실패하면 첫 목록과 기록을 되돌려 둔다.
    다른 항목이 적어 옮긴 채로 둘 때도 통과다. 이때는 차이 목록과 이유가 차 있고, 다시 만든 산출물의 목록이 남는다.
    ``uncompiled``는 원래 빌드가 컴파일하지 못한 소스, ``moved_loose``는 그 소스와 새 자리다. 그 java 사본은
    리소스로 보지 않는다. ``class_modules``의 클래스는 어느 쪽으로도 비교하지 않는다.
    ``without_ear``는 EAR 실행을 지운 모듈이다. 그 모듈의 EAR 파일은 비교하지 않는다."""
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
        raw = getattr(orch._packaging, "why", "") or "no listing"
        _restore_first(orch, first, first_bytes, rec, None)
        # 읽는 사람에게는 정해진 문장만 쓴다. Maven 줄에는 서버 경로가 들어 있어 로그와 저널(증명의 packaging_check)에만 남긴다
        log.warning("normalize: the proof build failed: %s", raw)
        return False, {}, [], rebuild_failed_why(raw)
    before = nz.proof_listing(first, uncompiled or ())
    ok, counts, diffs = nz.proof_compare(nz.without_ear(before, without_ear) if without_ear else before,
                                         nz.proof_listing(second, sorted(moved_loose or ())), class_modules or ())
    if not ok:
        why = nz.proof_why(diffs, touched)
        share = float(getattr(getattr(orch.cfg, "normalize", None), "keep_differences", 0.1))
        if nz.few_differences(diffs, counts, share, nz.wiring_check(first)):
            return True, counts, diffs, why
        _restore_first(orch, first, first_bytes, rec, second)
        return False, counts, diffs, why
    return True, counts, diffs, ""


REBUILD_FAILED = "the as-is artifact could not be rebuilt from the new layout"
_FAILED_GOAL = re.compile(r"Failed to execute goal (?P<g>[\w.-]+):(?P<a>[\w.-]+):[^:\s]+:(?P<goal>[\w.-]+)")


def rebuild_failed_why(raw: str) -> str:
    """증명 빌드가 실패한 이유를 정해진 문장으로 만든다. 멈춘 플러그인과 goal만 넣고 Maven 줄은 넣지 않는다."""
    from sbmig.analyze import packaged as pk
    m = _FAILED_GOAL.search(raw or "")
    if m:
        # 아주 긴 플러그인 이름은 80자에서 자른다
        aid = m.group("a") if len(m.group("a")) <= 80 else m.group("a")[:79] + "…"
        return f"{REBUILD_FAILED}: the build stopped in {nz.cs(aid + ':' + m.group('goal'))}"
    if (raw or "").startswith(pk.UNKNOWN_ASIS_READ):
        return f"{REBUILD_FAILED}: its artifacts could not be read"
    if (raw or "").startswith(pk.UNKNOWN_NO_TIME):
        return f"{REBUILD_FAILED}: no time was left for the build"
    if (raw or "").startswith(pk.UNKNOWN_ASIS_BUILD):
        return f"{REBUILD_FAILED}: the build failed"
    return f"{REBUILD_FAILED}: the build did not produce it"


def _restore_first(orch: Any, first: dict[str, Any], first_bytes: bytes, rec: Any, second: dict | None) -> None:
    """정규화를 되돌릴 때 산출물 목록도 옮기기 전 것으로 되돌린다. 실행의 마지막 산출물 비교가 이 목록을 기준으로 쓴다.
    ``second``는 옮긴 뒤 다시 빌드한 목록이다. 있으면 왜 달랐는지 볼 수 있게 실행 폴더에 남긴다."""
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


def _undo(orch: Any, pre: str, plan: nz.Plan) -> None:
    """트리를 정규화 전 커밋으로 되돌린다. 덮어쓴 파일도 커밋에서 돌아온다. 되돌리지 못하면 RuntimeError를 던진다.
    git이 추적하지 않던 파일은 커밋에 없다. 그 자리에 새로 만든 파일은 지우고, 덮어쓴 파일은 저장해 둔 사본으로 되돌린다."""
    ws = orch.ws
    root = Path(ws.root)
    try:
        for t in {m.target for m in plan.moves} - set(plan.replaced):
            if (root / t).is_file():
                (root / t).unlink()                    # 커밋하기 전에 실패했으면 무시 규칙에 걸린 파일을 git이 지우지 않는다
        ws.revert_to(pre)
        known = set(_tracked_files(ws)) if plan.replaced else set()
        for t in plan.replaced:
            copy = _replaced_dir(ws) / t
            if t not in known and copy.is_file():
                (root / t).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(copy, root / t)
    except Exception as e:
        raise RuntimeError(f"the normalisation could not be undone: {type(e).__name__}: {e}") from e
    if ws.head() != pre or ws.status_paths():
        raise RuntimeError("the normalisation could not be undone: the tree is not back at the commit before")


def _undone(orch: Any, report: Any, plan: nz.Plan, why: str, counts: dict, diffs: list[dict[str, str]]) -> bool:
    """옮겨 봤지만 원래 산출물과 같다고 확인하지 못해 되돌린 결과를 기록한다. 프로젝트는 이미 되돌린 뒤다.
    보고서 기록, 플래그, 인수인계 줄, 저널에 이유와 다른 파일(10개까지)을 남긴다.
    항상 False를 반환한다. ``normalize_layout``이 그대로 반환하고, 실행을 멈출지는 ``stop_run``이 정한다."""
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
    """대상 모듈은 있지만 옮기지 않기로 한 이유를 기록과 인수인계 줄에 남긴다. 프로젝트는 건드리지 않았다.
    항상 False를 반환한다. ``normalize_layout``이 그대로 반환한다."""
    rec = LayoutNormalization(state="refused", module=module, why=why)
    orch._normalization = rec
    report.layout_normalization = rec
    line = nz.refused_line(module, why)
    if line not in report.manual_followups:
        report.manual_followups.insert(orch._first_lines_end(report), line)
    orch.ws.journal({"event": "layout_normalize_refused", "module": module, "why": why})
    log.info("normalize: not tried for %s: %s", module or "?", why)
    return False


ALREADY_INSIDE = "every file {module} takes from outside itself is already in the module; nothing to move"


def _nothing(orch: Any, why: str, text: str) -> bool:
    """옮길 것이 없어 정규화를 시작하지 않은 이유를 로그 한 줄과 저널 한 줄로 남긴다. 보고서에는 쓰지 않는다.
    항상 False를 반환한다. ``normalize_layout``이 그대로 반환하고, 실행은 계속한다."""
    orch.ws.journal({"event": "layout_normalize_none", "why": why})
    log.info("normalize: %s", text)
    return False


def folders_keep_working(orch: Any, report: Any) -> bool:
    """모듈 밖의 폴더가 이관한 뒤에도 그대로 쓰이는 실행이면 True를 반환한다. 옮기지 못했어도 멈출 까닭이 없다.
    프로젝트의 폴더를 그대로 두고 pom만 고치는 보통 이관이 그렇다. 상대 경로로 가리키던 폴더가 제자리에 있다.
    아래 가운데 하나면 False다. 계속하면 그 파일들이 빠진 결과를 내놓을 수 있다.
    - 프레임워크 프로젝트 실행이다. 방식과 상관없고, 사용자가 프레임워크 방식을 직접 고른 실행도 그렇다
    - 모듈에 소스가 없고 다른 곳에 있다는 플래그(``hollow-reactor``)가 있다
    - 재구성이 소스를 회사 레이아웃으로 옮기거나, 계획에서 재구성 단계를 찾지 못했다"""
    # ``_framework_mode``는 보통 실행에도 기본값이 들어 있어서 그 값만으로는 프레임워크 실행인지 알 수 없다
    if orch.reduced_scope or orch._framework_mode_chosen or {"framework-project", "hollow-reactor"} & set(report.flags):
        return False
    # 변환 단계에도 종류가 RESTRUCTURE인 단계(JSP 변환)가 있다. 소스를 옮기는 것은 재구성 묶음의 단계뿐이다
    kinds = {s.kind for s in getattr(orch.plan, "steps", None) or [] if s.phase == Phase.RESTRUCTURE}
    return StepKind.MSA_POM in kinds and StepKind.RESTRUCTURE not in kinds


def stop_run(orch: Any, report: Any) -> str:
    """모듈 밖의 파일을 모듈 안으로 옮기지 못한 실행이면 중단을 기록하고 그 사유를 반환한다. 아니면 빈 문자열이다.
    - 되돌렸거나 옮기지 않은 기록이 있고 ``normalize.on_failure``가 stop일 때만 멈춘다
    - 모듈 밖의 폴더가 이관한 뒤에도 그대로 쓰이는 실행이면 멈추지 않는다(``folders_keep_working``). 기록과 인수인계 줄은 남는다
    - 어느 모듈인지 알기 전에 실패한 기록이면 멈추지 않는다. 밖의 파일을 쓰는 모듈이 있는지 모르기 때문이다
    - 같은 이유를 말하는 인수인계 줄은 지운다. 중단 사유가 한 번만 말한다"""
    rec = getattr(orch, "_normalization", None)
    module = str(getattr(rec, "module", "") or "")
    if getattr(rec, "state", "") not in ("undone", "refused") or not module:
        return ""
    if str(getattr(getattr(orch.cfg, "normalize", None), "on_failure", "stop") or "stop") != "stop":
        return ""
    if folders_keep_working(orch, report):
        log.info("normalize: the run goes on; it keeps the project's directories, so the folders %s builds from stay "
                 "where its pom names them", module)
        return ""
    said = {nz.undone_line(module, rec.why), nz.refused_line(module, rec.why)}
    report.manual_followups[:] = [ln for ln in report.manual_followups if ln not in said]
    reason = nz.stop_reason(module, rec.why)
    orch._abort(report, reason)
    return reason


def _tell_differences(orch: Any, report: Any, rec: Any) -> None:
    """옮긴 채로 두었지만 다시 만든 산출물이 원래와 다른 실행에 플래그와 인수인계 한 줄을 남긴다.
    차이가 없던 실행에는 아무것도 하지 않는다. 옮긴 뒤 보고서를 분석 전으로 되돌리므로 마무리에서 호출한다."""
    if not getattr(rec, "difference_counts", None):
        return
    orch._flag(nz.DIFFERS_FLAG)
    line = nz.differs_line(rec.module, rec.why)
    if line not in report.manual_followups:
        report.manual_followups.insert(orch._first_lines_end(report), line)


def finalize_lines(orch: Any, report: Any, origins: dict[str, str] | None) -> None:
    """정규화가 통과한 실행의 인수인계 줄을 기록과 결과 트리로 만들어 맨 앞에 둔다. 예외를 던지지 않는다.
    ``origins``는 결과 파일마다 올린 프로젝트의 원래 파일이다. 없으면 결과의 폴더는 말하지 않는다."""
    rec = getattr(orch, "_normalization", None)
    if getattr(rec, "state", "") != "normalized":
        return
    try:
        from sbmig.analyze.packaged import upgrade_replaced_files
        # 프레임워크 업그레이드가 대신할 설정을 쓰고 지운 파일은 "결과에서 찾지 못한 파일"이 아니다. 따로 센다
        gone = upgrade_replaced_files(getattr(report, "upgrade", None))
        found = set((origins or {}).values())
        dropped = [m for m in rec.moved if origins is not None and str(m.get("target") or "") in gone
                   and str(m.get("source") or "") not in found]
        # 저장소의 라이브러리로 바꾸고 지운 jar 파일도 찾지 못한 파일이 아니다. 업그레이드가 지운 파일과 섞어 세지 않는다
        jars = set(getattr(orch, "_removed_jar_paths", None) or ())
        removed = [m for m in rec.moved if m not in dropped and str(m.get("source") or "") not in found
                   and {str(m.get("target") or ""), str(m.get("source") or "")} & jars]
        places = nz.final_places([m for m in rec.moved if m not in dropped and m not in removed], origins)
        replaced_n = len(dropped)
        rec.result_places = dict(places[0]) if places is not None else {}
        report.layout_normalization = rec
        lines = nz.record_lines(rec, places, replaced_n, len(removed))
    except Exception as e:  # noqa: BLE001 - 문장을 만들지 못해도 실행은 끝난다
        log.warning("normalize: the hand-over lines could not be written: %s: %s", type(e).__name__, e)
        _tell_differences(orch, report, rec)
        return
    keep = [ln for ln in report.manual_followups if not str(ln).startswith(nz.DONE_PREFIX)]
    report.manual_followups[:] = lines + keep
    _tell_differences(orch, report, rec)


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
    """보고서 문장 안의 옮긴 경로를 올린 프로젝트의 원래 경로로 바꾼다. 읽는 사람은 자기 프로젝트의 경로만 안다.
    ``files``와 ``folders``는 옮긴 경로에서 원래 경로를 찾는 표다."""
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
