"""최종 빌드가 통과한 뒤, 컴파일은 되지만 실행하면 실패하는 web.xml 등록을 찾아 고치거나 빼는 모듈.
javax.servlet용으로 만든 라이브러리의 리스너나 필터가 그런 등록이다. 컴파일러가 알려 주지 않아서 빌드는 통과한다.

Contract "v2.1z-ff", second round. `run(orch, report, stop_after)` is called once, first in `Orchestrator.step_finish`.
A live registration of a generated class (the restructure's record, the framework upgrade's `web_xml` rows) whose class
comes from a library jar is read from the module's classpath (`class_provider.javax_servlet_class`). For a javax one the
fix loop's own `sbmig-jakarta` swap runs without an LLM call; it is kept only when the final builds pass again and the
class read again is no javax class. Otherwise the bean method is commented out under a `MIGRATION-TODO web.xml` marker and
the builds run again; when they fail the class is put back and one hand-over line says that the registration cannot run.
The last build is always one of the delivered tree. A run without a library-owned registration costs nothing. No
Exception leaves `run`.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sbmig.core.models import GAV, BuildError, BuildResult, ErrorKind, Phase, PhaseResult
from sbmig.core.stage import stage
from sbmig.core.workspace import logs_dir
from sbmig.loop import webxml_disabled as wd

log = logging.getLogger(__name__)

COMMIT_OUT = "web.xml: registrations of javax.servlet libraries commented out"
# 주석 표시에 적는 이유. 이번 실행에서 실제로 한 일만 쓴다
WHY_NONE = "no jakarta build of {ga} found in the repositories sbmig asked"
WHY_NOT_ASKED = "{ga} is built on javax.servlet; sbmig asked no repository for a jakarta build"
WHY_NOT_KEPT = "{ga} is built on javax.servlet; the swap to {new} was reverted"
WHY_NOT_SWAPPED = "{ga} is built on javax.servlet; sbmig did not swap it to a jakarta build"
WHY_UNKNOWN = "the library behind this class is built on javax.servlet"


@dataclass
class Registration:
    """생성한 클래스에 살아 있는 라이브러리 등록 하나를 담는 클래스. 생성 파일 경로, 등록 기록, 라이브러리다."""
    path: str
    row: dict[str, str]
    lib: GAV | None = None
    how: str = "module classpath"
    why: str = field(default="", compare=False)       # 뺄 때 주석 표시에 적는 이유

    @property
    def cls(self) -> str:
        """등록하는 클래스의 FQCN."""
        return self.row.get("cls", "")

    @property
    def module(self) -> str:
        """생성 파일이 있는 모듈 폴더. 루트 모듈이면 빈 문자열이다."""
        head, sep, _tail = f"/{self.path}".partition("/src/")
        return head.strip("/") if sep else ""


def run(orch: Any, report: Any, stop_after: Any) -> None:
    """실행하면 실패하는 등록을 찾아 라이브러리를 바꾸거나 등록을 뺀다. 예외를 던지지 않는다.
    중간에 실패하면 마지막으로 빌드를 통과한 상태로 되돌린다. 중단 신호는 되돌린 뒤 그대로 다시 던진다."""
    try:
        if orch._dry_run or orch.abort_reason is not None or (stop_after is not None and stop_after != Phase.VERIFY) \
                or not orch.final_builds_passed():
            return
        step = _Step(orch, report)
        regs = step.library_registrations()
        if not regs:
            return
    except Exception as e:  # noqa: BLE001 - 이 확인 때문에 실행 결과가 바뀌지 않게 한다
        log.warning("web.xml registration check not started: %s: %s", type(e).__name__, e)
        return
    t0 = orch.clock()
    try:
        with stage("verify"):
            step.run(regs)
    except Exception as e:  # noqa: BLE001 - 통과한 마지막 상태로 되돌리고 실행은 계속한다
        log.warning("web.xml registration check failed: %s: %s", type(e).__name__, e)
        step.back_to_verified()
    except BaseException:
        step.back_to_verified()
        raise
    finally:
        orch._timed("webxml_javax", t0)


class _Step:
    """확인 한 번의 상태를 담는 클래스. 마지막으로 빌드를 통과한 커밋과 그 빌드 결과를 들고 있다."""

    def __init__(self, orch: Any, report: Any):
        self.orch, self.report, self.ws, self.loop = orch, report, orch.ws, orch.loop
        self.verified: tuple[str, list[BuildResult], Any] = (self.ws.head(), list(orch._verify_results),
                                                             report.final_build)
        self.builds = 0
        self.unbuilt = False                    # 마지막 빌드 뒤에 트리를 바꿨는지
        self.classpaths: dict[str, list[Path]] = {}

    # -------------------------------------------------------------- 등록 찾기
    def library_registrations(self) -> list[Registration]:
        """생성한 클래스에 살아 있고 클래스가 프로젝트 것이 아닌 등록을 반환한다. Maven은 실행하지 않는다."""
        from sbmig.build.class_provider import PLATFORM_PREFIXES
        from sbmig.triage.blocked import is_project_class
        targets: list[tuple[str, list[dict[str, str]]]] = []
        rec = self.orch._webxml_record()
        if rec is not None:
            targets.append(rec)
        u = getattr(self.report, "upgrade", None)
        if u is not None and getattr(u, "upgraded", False):
            targets += [(str(w["file"]), list(w.get("registrations") or []))
                        for w in list(getattr(u, "web_xml", None) or []) if isinstance(w, dict) and w.get("file")]
        out: list[Registration] = []
        for path, rows in targets:
            p = self.ws.abs(path)
            if not p.is_file() or p.stat().st_size > wd.MAX_BYTES:
                continue
            gone = {(f.kind, f.name, f.cls) for f in wd.check_registrations(self.ws.read(path), rows)
                    if f.state == "missing"}
            for r in rows:
                cls = r.get("cls", "")
                if cls and not cls.startswith(PLATFORM_PREFIXES) \
                        and (r.get("kind", ""), r.get("name", ""), cls) not in gone \
                        and not is_project_class(self.ws, self.orch.profile, cls):
                    out.append(Registration(path, r))
        return out

    def _classpath(self, module: str, *, maven: bool) -> list[Path]:
        """모듈의 최종 classpath를 반환한다. 구하지 못했으면 선언된 의존성 가운데 버전이 확실한 jar만 반환한다."""
        if module in self.classpaths:
            return self.classpaths[module]
        entries: list[Path] = []
        loc = self.orch._resolve_locator() if maven else None
        if loc is not None and hasattr(loc, "module_classpath"):
            from sbmig.loop.jar_cleanup_step import _KeptArtifacts
            # 저장해 둔 classpath는 다른 모듈의 pom이 바뀐 것을 모를 수 있다
            for p in logs_dir(self.ws).glob("classpath-*.meta.json"):
                p.unlink(missing_ok=True)
            with _KeptArtifacts(self.ws):       # classpath를 구하는 Maven이 산출물을 빈 파일로 바꿀 수 있다
                entries = [Path(x) for x in (loc.module_classpath(self.ws, self.orch.cfg, module or None) or [])]
        self.classpaths[module] = entries or self._declared_jars()
        return self.classpaths[module]

    def _declared_jars(self) -> list[Path]:
        from sbmig.build.class_provider import _repo_jar
        from sbmig.build.mvn import local_repo_path
        if self.loop is None:
            return []
        repo, out = local_repo_path(self.orch.cfg), []
        for g in self.loop._declared_with_versions():
            v = g.version or (self.loop._known_version(g.key, None) or ("", ""))[1]
            if v:
                out.append(_repo_jar(repo, g, v))
        return out

    def javax_of(self, regs: list[Registration], *, maven: bool = True) -> list[Registration]:
        """등록 가운데 지금 classpath의 클래스가 javax.servlet용인 것을 라이브러리 좌표와 함께 반환한다."""
        return [r for r in regs if self._read(r, maven=maven) is True]

    def _read(self, r: Registration, *, maven: bool = True) -> bool | None:
        """등록 클래스를 classpath에서 처음 나오는 jar에서 읽는다. javax용이면 True, 아니면 False다.
        jar를 찾지 못했거나 읽지 못했으면 None이다."""
        from sbmig.build.class_provider import MAX_JAR_BYTES, class_entries, javax_servlet_class
        from sbmig.build.classpath import _jar_entries
        wanted = class_entries(r.cls)
        for jar in self._classpath(r.module, maven=maven):
            if jar.suffix.lower() != ".jar" or not jar.is_file() or jar.stat().st_size > MAX_JAR_BYTES:
                continue
            if any(e in _jar_entries(jar) for e in wanted):
                got = javax_servlet_class(jar, r.cls)
                if got:
                    r.lib = self._coordinates(jar)
                return got
        return None

    def _coordinates(self, jar: Path) -> GAV | None:
        """jar의 좌표를 반환한다. 프로젝트 안의 jar면 분석이 알아낸 좌표를 쓴다. 모르면 None이다."""
        from sbmig.build.classpath import gav_for_jar
        from sbmig.build.mvn import local_repo_path
        root = Path(self.ws.root).resolve()
        if jar.resolve().is_relative_to(root):
            rel = jar.resolve().relative_to(root).as_posix()
            j = next((j for j in getattr(self.orch.profile, "bundled_jars", None) or []
                      if j.path == rel and j.group_id and j.artifact_id), None)
            return GAV(group_id=j.group_id, artifact_id=j.artifact_id, version=j.version or None) if j else None
        return gav_for_jar(jar, local_repo_path(self.orch.cfg))

    # -------------------------------------------------------------- 순서
    def run(self, regs: list[Registration]) -> None:
        """등록을 확인하고, 라이브러리 교체, 등록 빼기 순서로 처리한 뒤 결과를 저널에 남긴다."""
        stop = self.orch._tidy_stop_reason()
        bad = self.javax_of(regs, maven=stop != "stopped")
        self.ws.journal({"event": "webxml_javax", "checked": [r.cls for r in regs], "javax": [
            {"kind": r.row.get("kind", ""), "name": r.row.get("name", ""), "class": r.cls,
             "library": r.lib.coordinates if r.lib else ""} for r in bad], **({"stop": stop} if stop else {})})
        if not bad:
            return
        log.warning("컴파일은 되지만 실행하면 실패하는 web.xml 등록 %d개 (javax.servlet 라이브러리): %s", len(bad),
                    ", ".join(f"{r.cls} ({r.lib.coordinates if r.lib else '?'})" for r in bad))
        swap = not stop and self._loop_on()
        for r in bad:
            self._remember(r, journal=not swap)     # 교체를 시도하면 수정 루프가 저널에 남긴다
        if stop == "stopped":                   # 멈추라고 했으면 더 고치지도 빌드하지도 않고 알리기만 한다
            self._cannot_run(bad)
            return
        rest = self._swap(bad) if swap else bad
        if rest:
            self._take_out(rest)
        if self.unbuilt:
            self._build()

    def _remember(self, r: Registration, *, journal: bool) -> None:
        # 실행 끝의 등록 확인이 이 기록으로 라이브러리와 버전 변경을 알린다
        if self.loop is None or r.lib is None:
            return
        self.loop.line_class_libraries[r.cls] = (r.lib, r.how)
        if journal:
            self.ws.journal({"event": "library_mapped", "case": "", "owner_class": r.cls, "key": r.lib.key,
                             "version": r.lib.version, "how": r.how})

    def _loop_on(self) -> bool:
        """이 실행의 수정 루프가 켜져 있으면 True를 반환한다. 꺼져 있으면 라이브러리를 바꾸지 않는다."""
        pc = self.orch.cfg.loop.phases.get(Phase.VERIFY.value)
        return self.loop is not None and not self.orch.no_fix_loop and pc is not None and pc.enabled \
            and pc.max_iterations > 0 and not self.loop.aborted and not getattr(self.orch, "_after_abort", False)

    # -------------------------------------------------------------- 라이브러리 교체
    def _swap(self, bad: list[Registration]) -> list[Registration]:
        """라이브러리마다 수정 루프의 ``sbmig-jakarta`` 교체를 한 번 시도하고, 여전히 실패할 등록을 반환한다."""
        rest = list(bad)
        tried: set[str] = set()
        for r in bad:
            if r.lib is None or r.lib.key in tried or not any(r is x for x in rest):
                continue
            tried.add(r.lib.key)
            mine = [x for x in rest if x.lib is not None and x.lib.key == r.lib.key]
            why = "" if self.orch._tidy_stop_reason() else self._swap_one(r, mine)
            if why == "kept":
                rest = [x for x in rest if not any(x is m for m in mine)]
            for m in mine:
                m.why = why
        return rest

    def _swap_one(self, r: Registration, mine: list[Registration]) -> str:
        """라이브러리 하나를 확인된 Jakarta 빌드로 바꾸고 다시 빌드한다. 남겼으면 ``kept``를 반환한다.
        아니면 되돌리고 주석 표시에 적을 이유를 반환한다."""
        from sbmig.loop.fixloop import _Round
        loop, lib = self.loop, r.lib
        assert lib is not None
        c = self._case(r)
        if c is None or not loop._jakarta_targets(c):
            return self._no_swap(lib)
        pr = next((p for p in reversed(self.report.phases) if p.phase == Phase.VERIFY), None) \
            or PhaseResult(phase=Phase.VERIFY)
        st = _Round(phase=Phase.VERIFY, iteration=pr.iterations + 1, build=self.verified[1][-1], target=None,
                    stall_level=0, others={})
        before, swaps = self.ws.head(), dict(loop.jakarta_swaps)
        if not loop._jakarta_attempt(pr, st, c):
            return self._no_swap(lib)
        att = pr.attempts[-1]
        new = loop.jakarta_swaps.get(lib.key, "")
        self.unbuilt = True
        ok = self._build(keep=False)
        self.classpaths.clear()
        # 빌드가 통과해도 다시 읽은 클래스가 javax용이 아니라고 확인된 것만 남긴다
        good = ok and all(self._read(m) is False for m in mine)
        att.errors_after = 0 if ok else self.last[-1].error_count
        if good:
            att.outcome, att.cluster_resolved = "build_ok", True
            self._confirm()
        else:
            self.ws.revert_to(before)
            self.unbuilt = True
            self.classpaths.clear()
            loop.jakarta_swaps.clear()
            loop.jakarta_swaps.update(swaps)
            att.outcome, att.cluster_resolved = "reverted", False
            att.notes.append(f"reverted to {before[:10]}: " + ("the class is still built on javax.servlet" if ok
                                                               else "the build failed with it"))
            self.ws.journal({"event": "revert", "phase": Phase.VERIFY.value, "to": before, "attempts": [att.id]})
            for m in mine:
                m.lib = lib
        loop._sync_try(att)
        self.ws.journal({"event": "attempt_scored", "phase": Phase.VERIFY.value, "attempt": att.id,
                         "cluster": att.cluster_id, "outcome": att.outcome, "cluster_resolved": att.cluster_resolved,
                         "errors_after": att.errors_after})
        return "kept" if good else WHY_NOT_KEPT.format(ga=lib.key, new=new or "a jakarta build")

    def _no_swap(self, lib: GAV) -> str:
        """바꾸지 않은 라이브러리의 이유를 반환한다. 저장소를 조회하지 않았으면 조회했다고 쓰지 않는다."""
        found = self.loop.jakarta_lookups.get(lib.key) if self.loop is not None else None
        if found is None:
            return WHY_NOT_ASKED.format(ga=lib.key)
        return (WHY_NOT_SWAPPED if found else WHY_NONE).format(ga=lib.key)

    def _case(self, r: Registration) -> Any:
        """등록 줄을 가리키는 오류 하나로 수정 루프의 케이스를 만든다. 등록 줄을 찾지 못하면 None이다.
        빌드에서 나온 오류가 아니므로 오류 목록과 KB에는 넣지 않는다."""
        line = wd.creation_line(self.ws.read(r.path), r.row)
        if not line:
            return None
        from sbmig.build.signatures import fill_signatures
        e = fill_signatures(BuildError(kind=ErrorKind.COMPILE, file=r.path, line=line, module=r.module or None,
                                       message=f"{r.cls} compiles but cannot run: it is built on the old servlet API"))
        return next(iter(self.loop._cluster([e], None)), None)

    # -------------------------------------------------------------- 등록 빼기
    def _take_out(self, rest: list[Registration]) -> None:
        """등록의 빈 메서드를 이유와 함께 주석으로 바꾸고 다시 빌드한다.
        빌드가 실패하면 생성 파일을 되돌리고, 등록이 실행되지 않는다는 줄을 남긴다."""
        texts: dict[str, str] = {}
        done: list[Registration] = []
        for r in rest:
            text = texts.get(r.path) or self.ws.read(r.path)
            why = r.why or (self._no_swap(r.lib) if r.lib is not None else WHY_UNKNOWN)
            new = wd.commented_out(text, r.row, why)
            if new is not None:
                texts[r.path] = new
                done.append(r)
        stay = [r for r in rest if not any(r is d for d in done)]
        if texts:
            before = self.ws.head()
            for path, text in texts.items():
                self.ws.write(path, text)
            self.ws.commit(COMMIT_OUT, paths=list(texts))
            self.unbuilt = True
            if self._build(keep=False):
                self._confirm()
            else:
                self.ws.revert_to(before)
                self.unbuilt = True
                stay = rest
        self.ws.journal({"event": "webxml_javax_out", "out": [r.cls for r in rest if not any(r is s for s in stay)],
                         "stay": [r.cls for r in stay]})
        self._cannot_run(stay)

    def _cannot_run(self, stay: list[Registration]) -> None:
        """결과에 남았지만 실행되지 않는 등록마다 인수인계 줄을 맨 앞에 넣고 플래그를 붙인다."""
        lines = [wd.cannot_run_line(r.row.get("kind", ""), r.row.get("name", ""), r.cls,
                                    r.lib.coordinates if r.lib else "") for r in stay]
        if lines:
            self.orch._flag(wd.FLAG)
            self.report.manual_followups[:0] = [x for x in dict.fromkeys(lines)
                                                if x not in self.report.manual_followups]

    # -------------------------------------------------------------- 빌드
    def _build(self, *, keep: bool = True) -> bool:
        """계획한 최종 빌드를 검증 단계와 같은 명령과 대상으로 다시 실행한다. 모두 통과하면 True다.
        ``keep``이면 결과가 무엇이든 실행의 최종 빌드로 삼는다. 결과물 트리를 빌드한 것이기 때문이다."""
        self.builds += 1
        self.last: list[BuildResult] = []
        for st in self.orch._verify_steps():
            goal, _flags, build = self.orch._verify_builder(st, label=f"webxml{self.builds}")
            res = build()
            self.last.append(res)
            log.info("web.xml registrations: rebuild %d (%s): mvn %s: %s", self.builds, st.id, goal,
                     "BUILD SUCCESS" if res.ok else f"{res.error_count} error(s)")
            self.ws.journal({"event": "webxml_javax_build", "build": self.builds, "step": st.id, "target": st.target,
                             "ok": res.ok, "errors": res.error_count, "log": res.log_path})
            if not res.ok:
                break
        self.unbuilt = False
        if keep:
            self._confirm()
        return bool(self.last) and all(x.ok for x in self.last)

    def _confirm(self) -> None:
        # 결과물 트리를 빌드한 마지막 결과가 이 실행의 최종 빌드다
        self.orch._verify_results = list(self.last)
        self.report.final_build = self.last[-1]
        self.verified = (self.ws.head(), list(self.last), self.last[-1])

    def back_to_verified(self) -> None:
        """마지막으로 빌드를 통과한 트리와 그 빌드 결과로 되돌린다. 더 빌드하지 않는다. 예외를 던지지 않는다."""
        try:
            sha, results, final = self.verified
            self.ws.revert_to(sha)
            self.orch._verify_results, self.report.final_build = list(results), final
            if self.builds:                     # target에는 다른 트리의 산출물이 있을 수 있다
                marks = self.orch._build_marks
                marks.update({t: (started, False) for t, (started, _ok) in marks.items()})
        except Exception as e:  # noqa: BLE001 - 되돌리지 못한 것을 로그로 남긴다
            log.error("web.xml registration check: the tree could not be put back: %s: %s", type(e).__name__, e)
