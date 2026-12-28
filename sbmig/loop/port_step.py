"""프레임워크를 써서 결과에 넣지 못한 클래스를 빌드가 통과한 뒤 LLM으로 옮겨 쓰고, 빌드가 통과할 때만 남기는 모듈.

Contract: docs/INTERFACES.md "v2.1z-dp" part 2. `run_port(orch, report)` never raises: any exception inside goes
through the roll-back path. The pure part (`sbmig.fwconvert.pipeline.recarry`, `sbmig.fwconvert.port`) and the
asking part (`sbmig.port.ask`, `sbmig.port.signatures`) are resolved lazily (`load_deps`) so that tests pass fakes
through `deps=PortDeps(...)`. What the step needs from the orchestrator: `ws`, `cfg`, `budget`, `clock`,
`_convert_view`, `_convert_rules`, `_convert_options`, `_tidy_stop_reason()`, `_port_build(label)`,
`_port_llm()`, `_framework_name()`, `_remove_port_view()`. The LLM's text never reaches a log line or a journal
event here; the record goes through `sbmig.loop.convert.port_text` only.

v2.1z-dw: with `convert.port_bodies` on, a class asked in mode `port` also gets `deps.members(...)`
(`sbmig.port.members.used_members`) once per class, with the run's cache; the text goes into `PortRequest.members`
(no section when empty or on any exception), one INFO line per class gives the counts, and a taken class's row
carries `members_not_shown` (at most 40 labels, key absent when empty). No bytecode is written by the step.

v2.1z-dx: `_java_home` falls back to `build.env` `JAVA_HOME`, then the process's `JAVA_HOME` (the JDK Maven runs
with). The jars are resolved once per run (`_framework_jars`), which logs `framework jars on disk=<n>
javap=<found|missing>`. When a question in mode `port` is built for a class with framework types and there is no
jar file (`no-jar`) or no `javap` (`no-javap`), `PortOutcome.facts_unread` says so; `port_record` and the reports
show it. `PortDeps.javap` = `sbmig.port.signatures.javap_tool`; a `PortDeps` built without it uses that real
function too (it only looks at a folder).

v2.1z-dx part 4b: a candidate's `framework_types` are import names as written (a static import of a member, a
`.*` form). `_types` asks `PortDeps.types` (`sbmig.port.members.resolve_types`) once per class for the type names
behind them, with the class source, the run's jars and `member_cache`; `_signatures` and `_members` both read
that result. No resolver, no jar file or an exception = the names as given. `PortRequest.framework_types`,
`_note_unread`, the log lines and the record keep the names as given. A resolver that takes `own` also gets the
simple names of the project's classes of the class's package (`_own_names`): the `.java` files beside the as-is
file (helper files an answer added there left out) united with `port.own_names(first, package)` when the port
module has it (a split package across roots or modules); at most `OWN_NAMES_CAP`; either half may fail alone.
"""
from __future__ import annotations

import dataclasses
import importlib
import inspect
import json
import logging
import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

log = logging.getLogger(__name__)

MAX_ASKS = 2                     # 한 클래스에 LLM을 묻는 횟수의 상한
MAX_BUILDS = 3                   # 옮겨 쓴 결과를 빌드하는 횟수의 상한
CONTEXT_FILES = 8                # 질문에 함께 보내는 다른 소스 파일 수의 상한
CONTEXT_CHARS = 48_000           # 함께 보내는 소스의 전체 글자 수 상한
PROBLEM_CHARS = 4_000            # 다시 물을 때 보내는 문제 설명의 글자 수 상한
OWN_NAMES_CAP = 5_000           # 같은 패키지 클래스 이름을 resolve_types에 넘기는 수의 상한
MEMBERS_NOT_SHOWN_CAP = 40       # 기록에 남기는 보여 주지 못한 멤버 라벨 수의 상한

# 단계가 옮겨 쓰지 못한 클래스에 남기는 이유 코드. 두 보고서가 모두 설명한다
LEFT_WHYS = ("blocked", "no-answer", "invalid-answer", "still-uses-framework", "bean-mismatch", "needs-left-class",
             "build-failed", "collision", "not-asked-cap", "not-asked-size", "not-asked-unreadable",
             "not-asked-masked", "not-asked-budget", "not-asked-time", "rolled-back")
# 반영하지 않은 단계가 남기는 port_reason 코드. _tidy_stop_reason의 두 값을 포함한다
REASONS = ("tree-dirty", "no-llm", "recarry-failed", "view-differs", "layout-changed", "stopped", "time-budget",
           "build-failed", "build-unclear", "apply-failed", "commit-failed", "rollback-failed")
HOWS = ("ported", "unchanged", "renamed", "adapted")       # 클래스가 결과에 들어간 방법
# convert_port_try 저널의 status 값. taken과 refused는 단계가 답을 어떻게 했는지, 나머지는 답 자체의 상태다
TRY_STATUSES = ("taken", "refused", "blocked", "invalid", "no-answer", "llm-error")
# 프레임워크에서 아무것도 읽지 못한 이유. no-jar는 jar 파일이 없을 때, no-javap는 javap가 없을 때다
FACTS_UNREAD = ("no-jar", "no-javap")
# 다시 계산한 옮기기가 클래스를 남긴 이유와 단계의 이유 코드. 나머지는 invalid-answer로 남긴다
_ROW_WHY = {"refers-to-left": "needs-left-class", "uses-framework": "still-uses-framework",
            "collision": "collision", "port-failed": "build-failed"}


@dataclass
class PortDeps:
    """옮겨 쓰기 단계가 호출하는 바깥 모듈을 담는 클래스. 테스트는 가짜를 넣는다."""
    recarry: Callable[..., Any]          # sbmig.fwconvert.pipeline.recarry
    port: Any                            # sbmig.fwconvert.port 모듈
    ask: Any                             # sbmig.port.ask 모듈 (PortRequest, PortFile, ask)
    signatures: Callable[..., str]       # sbmig.port.signatures.public_signatures
    members: Callable[..., Any] | None = None   # sbmig.port.members.used_members. 없으면 바이트코드 절을 넣지 않는다
    javap: Callable[[str], Any] | None = None   # sbmig.port.signatures.javap_tool. 없으면 그 함수를 직접 찾는다
    types: Callable[..., Sequence[str]] | None = None   # sbmig.port.members.resolve_types. 없으면 이름을 그대로 쓴다


def load_deps() -> PortDeps:
    """실제 모듈을 찾아 ``PortDeps``로 반환한다. 모듈이 없으면 ImportError를 던진다."""
    pipeline = importlib.import_module("sbmig.fwconvert.pipeline")
    port = importlib.import_module("sbmig.fwconvert.port")
    ask = importlib.import_module("sbmig.port.ask")
    sig = importlib.import_module("sbmig.port.signatures")
    members = importlib.import_module("sbmig.port.members")
    return PortDeps(recarry=pipeline.recarry, port=port, ask=ask, signatures=sig.public_signatures,
                    members=members.used_members, javap=sig.javap_tool,
                    types=getattr(members, "resolve_types", None))


@dataclass
class PortOutcome:
    """옮겨 쓰기 단계의 결과를 담는 클래스. 기록은 ``sbmig.loop.convert.apply_port``와 ``port_record``가 만든다.

    `ported` rows hold the LLM's raw assumptions / registration note; they are scrubbed and capped only when
    recorded. `results` are the passing builds of an applied port, `final_result` is `port.final_result(...)`."""
    status: str = ""                                     # applied, nothing, rolled-back, skipped, unconfirmed
    reason: str = ""
    counts: dict[str, int] = field(default_factory=dict)
    ported: list[dict[str, Any]] = field(default_factory=list)
    left: list[dict[str, str]] = field(default_factory=list)
    commit: str = ""
    head0: str = ""
    module: str = ""
    results: list[Any] = field(default_factory=list)
    final_result: Any = None
    seconds: float = 0.0
    facts_unread: str = ""                               # FACTS_UNREAD 가운데 하나. 읽었거나 묻지 않았으면 빈 문자열


class _Abort(Exception):
    """단계를 되돌림 경로로 끝내는 내부 예외."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _takes_keyword(fn: Any, name: str) -> bool:
    from sbmig.loop.callee import takes_keyword
    return takes_keyword(fn, name)


def _get(obj: Any, name: str, default: Any = None) -> Any:
    """dict이면 키로, 객체면 속성으로 값을 읽는다. 다른 모듈의 결과가 둘 중 어느 형태든 같은 코드로 읽는다."""
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _takes(fn: Any, name: str) -> bool:
    """호출할 함수나 클래스가 그 이름의 인자를 받으면 True를 반환한다. 받지 않는 구현에는 그 인자를 넘기지 않는다.
    시그니처를 읽을 수 없으면 받지 않는 것으로 본다."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def _as_dict(obj: Any) -> dict[str, Any]:
    fn = getattr(obj, "as_dict", None)
    if callable(fn):
        return dict(fn())
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    if isinstance(obj, Mapping):
        return dict(obj)
    return dict(getattr(obj, "__dict__", {}) or {})


def _decode(data: bytes) -> str | None:
    """Java 소스를 UTF-8이나 CP949로 읽는다. 둘 다 아니면 None이고, 그 소스는 LLM에 보내지 않는다."""
    for enc in ("utf-8", "cp949"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def _package_path(name: str) -> str:
    return name.replace(".", "/") + ".java"


def port_source(value: Any) -> str:
    """옮겨 쓴 클래스의 원본 경로를 보고서에 기록해도 되는 형태로 바꾼다.
    규칙은 ``sbmig.loop.convert.port_source``에 있다."""
    from sbmig.loop.convert import port_source as safe
    return safe(value)


def _left_why(row_why: str, note: str) -> tuple[str, str]:
    """클래스를 옮기지 못한 이유를 이 단계의 (이유 코드, 메모)로 바꾼다. 보고서가 이 코드로 문장을 고른다.
    아는 이유가 아니면 LLM의 답이 맞지 않은 것(``invalid-answer``)으로 보고, 원래 이유를 메모에 남긴다."""
    if row_why in _ROW_WHY:
        return _ROW_WHY[row_why], note
    return "invalid-answer", row_why or note


class _Step:
    """옮겨 쓰기 한 번의 상태를 들고 순서대로 실행하는 클래스."""

    def __init__(self, orch: Any, report: Any, deps: PortDeps, out: PortOutcome):
        self.orch, self.report, self.deps, self.out = orch, report, deps, out
        self.ws, self.cfg, self.budget = orch.ws, orch.cfg, orch.budget
        ccfg = getattr(self.cfg, "convert", None)
        self.max_classes = int(getattr(ccfg, "port_max_classes", 30) or 0)
        self.max_bytes = int(getattr(ccfg, "port_max_source_kb", 64) or 0) * 1024
        self.bodies = bool(getattr(ccfg, "port_bodies", True))
        self.bodies_chars = min(max(int(getattr(ccfg, "port_bodies_max_kb", 24) or 24), 1), 256) * 1000
        self.view_root = Path(orch._convert_view)
        self.rules, self.options = orch._convert_rules, orch._convert_options
        self.port_dir = Path(self.ws.run_dir) / "convert" / "port"
        self.asks: dict[str, int] = {}
        self.taken: dict[str, dict[str, Any]] = {}       # 받아들인 답의 가정, 등록 메모, 모드
        self.left: dict[str, dict[str, str]] = {}        # 옮겨 쓰지 못한 클래스
        self.withheld: dict[str, str] = {}
        self.builds = 0
        self.llm_calls = 0
        self.rounds = 0
        self.head0 = ""
        self.llm: Any = None
        self.first: Any = None
        self.view: Any = None
        self.cands: list[Any] = []
        self.by_name: dict[str, Any] = {}
        self.jars: list[Path] | None = None
        self.sigs: dict[tuple[str, ...], str] = {}
        self.javap_found: bool | None = None             # 이번 실행의 JDK에 javap가 있는지. 처음 jar를 찾을 때 정한다
        self.resolved: dict[str, tuple[str, ...]] = {}    # 클래스마다 두 읽기에 넘길 타입 이름
        self.member_cache: dict[Any, Any] = {}           # used_members가 클래스 사이에 다시 쓰는 캐시
        self.facts: dict[str, tuple[str, tuple[str, ...]]] = {}   # 클래스마다 (바이트코드 절, 보여 주지 못한 라벨)
        self.created: set[str] = set()                   # 반영이 새로 만들고 아직 되돌리지 않은 결과 경로
        self.brought: set[str] = set()                   # 결과 트리에 들여온 클래스(다시 쓴 것과 그대로인 것)
        self.ask_stop = ""                               # 묻기를 끝낸 멈춤 이유(stopped, time-budget)
        self.first_round = True                          # 첫 묻기 차례인지. 빌드가 실패한 뒤에는 기다리는 후보가 없다

    # ---------------------------------------------------------------- 결과 기록
    def _leave(self, name: str, why: str, note: str = "") -> None:
        """클래스를 옮겨 쓰지 못한 것으로 기록한다. 담당 팀이 직접 옮길 목록에 이유와 함께 나온다."""
        self.left[name] = {"name": name, "why": why, "note": note}

    def _finish(self, status: str, reason: str = "", **counts: int) -> None:
        """단계의 결과(상태, 이유, 남은 클래스, 개수)를 ``PortOutcome``에 채운다. ``_Step``을 만든 뒤에는 모든 경로가 여기서 끝난다."""
        self.out.status, self.out.reason = status, reason
        self.out.head0 = self.head0
        self.out.left = list(self.left.values())
        c = {"candidates": len(self.cands), "asked": sum(1 for n in self.asks.values() if n),
             "ported": 0, "unlocked": 0, "left": len(self.left), "builds": self.builds,
             "llm_calls": self.llm_calls, "beans": 0, "context_files": 0, "helpers": 0, "renamed": 0, "adapted": 0}
        c.update({k: int(v) for k, v in counts.items()})
        self.out.counts = c
        if status != "applied":
            # 반영하지 않은 결과에는 옮겨 쓴 흔적을 남기지 않는다
            self.out.commit, self.out.ported, self.out.results, self.out.final_result = "", [], [], None

    # ---------------------------------------------------------------- 1~2: 시작 확인
    def run(self) -> None:
        """전환이 옮기지 못한 프레임워크 사용 클래스를 LLM으로 다시 쓰고, 빌드가 통과하면 결과에 반영한다.
        순서: 전환 때의 계산을 재현해 결과와 같은지 확인 -> 클래스마다 LLM에 요청 -> 반영하고 빌드
        시작할 조건이 안 되면 ``skipped``, 반영할 클래스가 없으면 ``nothing``으로 끝낸다.
        도중에 실패하면 ``_Abort``를 던지고, 호출하는 쪽이 프로젝트를 되돌린다."""
        self.head0 = self.ws.head()
        if not self.head0 or self.ws.is_dirty():
            self._finish("skipped", "tree-dirty")
            return
        try:
            self.llm = self.orch._port_llm()
        except Exception as e:  # noqa: BLE001 - LLM 클라이언트를 만들지 못하면 묻지 않는다
            log.info("framework port: no LLM client (%s)", type(e).__name__)
            self._finish("skipped", "no-llm")
            return
        self.first = self.deps.recarry(self.view_root, self.rules, self.options, scratch=self.port_dir / "first")
        if list(_get(self.first, "errors", None) or []) or _get(_get(self.first, "result"), "own") is None:
            self._finish("skipped", "recarry-failed")
            return
        why = self._first_matches()
        if why:
            self._finish("skipped", why)
            return
        self.view = self.deps.port.View(self.view_root, self.first)
        self.cands = list(self.deps.port.candidates(self.view_root, self.first) or [])
        self.by_name = {c.name: c for c in self.cands}
        self._ask_all()
        if not self.view.ported():
            self._finish("nothing", self.ask_stop)
            return
        self._rounds()

    def _first_matches(self) -> str:
        """다시 계산한 전환이 실제로 반영된 전환과 같은지 확인한다. 다르면 새로 옮길 클래스를 맞춰 넣을 수 없다.
        같으면 빈 문자열이다. 저장된 전환 기록과 다르거나 그 기록을 읽지 못하면 ``view-differs``,
        전환이 만든 파일이 결과에 없으면 ``layout-changed``이고, 이 단계를 건너뛴다."""
        from sbmig.loop import convert as cv
        result = _get(self.first, "result")
        try:
            stored = json.loads((Path(self.ws.run_dir) / cv.CONVERT_DIR / cv.CARRY_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "view-differs"
        if isinstance(stored, dict):
            stored.pop("port", None)
        mine = json.loads(json.dumps(cv.carry_record(result, self.cfg), ensure_ascii=False))
        if mine != stored:
            return "view-differs"
        root = Path(self.ws.root)
        paths = list((mine.get("classes") or {}).values())
        paths += [str(_get(f, "path", "") or "") for f in list(_get(_get(result, "context"), "files", None) or [])]
        for rel in paths:
            p = root / rel
            if not rel or p.is_symlink() or not p.is_file():
                return "layout-changed"
        return ""

    # ---------------------------------------------------------------- 3~4: 묻기
    def _ask_all(self) -> None:
        """후보 클래스를 차례로 LLM에 보내 다시 쓴 코드를 받는다. 받아들인 답은 뷰(원본 복사본)에 넣는다.
        상한(클래스 수, 소스 크기, 시간, LLM 예산)에 걸리거나, 중지 요청이 있거나, 소스를 읽지 못하면
        요청하지 않고 이유와 함께 남긴다.
        옮기지 못한 클래스를 참조하는 후보도 요청하지 않는다. 결과에 없는 클래스를 쓰게 되기 때문이다."""
        ended: set[str] = set()                 # 옮겨 쓰지 못하고 끝난 후보
        stopped = ""
        for i, cand in enumerate(self.cands):
            name = cand.name
            # 아직 차례가 오지 않은 후보는 빠진 클래스로 보지 않는다. 서로 참조하는 후보를 함께 옮길 수 있다
            waiting = tuple(c.name for c in self.cands[i + 1:])
            if i >= self.max_classes:
                self._leave(name, "not-asked-cap")
            elif self.max_bytes and int(getattr(cand, "size", 0) or 0) > self.max_bytes:
                self._leave(name, "not-asked-size")
            elif self._source(cand) is None:
                self._leave(name, "not-asked-unreadable")
            else:
                stopped = stopped or self.orch._tidy_stop_reason()
                need = sorted(set(getattr(cand, "refs", None) or ()) & ended)
                if stopped:
                    self.ask_stop = self.ask_stop or stopped
                    self._leave(name, "not-asked-time")
                elif not self.budget.llm_allowed():
                    self._leave(name, "not-asked-budget")
                elif need:
                    self._leave(name, "needs-left-class", need[0])
                else:
                    ok, why, note = self._take(cand, "port", waiting=waiting)
                    if ok:
                        continue
                    self._leave(name, why, note)
            ended.add(name)

    def _source(self, cand: Any) -> str | None:
        """뷰에 있는 클래스의 지금 소스를 읽는다. 이미 다시 쓴 클래스면 다시 쓴 코드다.
        링크거나, 파일이 없거나 읽지 못하거나, 인코딩을 알 수 없으면 None이다."""
        p = self.view_root / str(cand.file)
        try:
            if p.is_symlink() or not p.is_file():
                return None
            return _decode(p.read_bytes())
        except OSError:
            return None

    def _java_home(self) -> str:
        """javap를 찾을 JDK 폴더를 반환한다. build.java_home이 비어 있으면 Maven이 쓰는 JAVA_HOME을 쓴다."""
        build = getattr(self.cfg, "build", None)

        def given(value: Any) -> str:
            text = str(value or "").strip() if isinstance(value, (str, os.PathLike)) or value is None else ""
            return "" if text.lower() == "null" else text
        home = given(getattr(build, "java_home", None))
        if not home:
            env = getattr(build, "env", None)
            home = given(env.get("JAVA_HOME")) if isinstance(env, Mapping) else ""
        return home or given(os.environ.get("JAVA_HOME"))

    def _framework_jars(self) -> list[Path]:
        """프레임워크 jar 파일 목록을 반환한다. 실행마다 한 번만 찾고, 찾을 때 jar 수와 javap가 있는지를 로그에 남긴다."""
        if self.jars is None:
            try:
                self.jars = list(self.deps.port.framework_jars(self.first) or [])
            except Exception as e:  # noqa: BLE001 - jar를 찾지 못하면 jar가 없는 것으로 본다
                log.debug("framework port: framework jars not resolved (%s)", type(e).__name__)
                self.jars = []
            self.javap_found = self._javap_found()
            log.info("framework port: framework jars on disk=%d javap=%s", len(self.jars),
                     "found" if self.javap_found else "missing")
        return self.jars

    def _javap_found(self) -> bool:
        """이번 실행의 JDK에 ``javap``가 있으면 True를 반환한다. 없으면 프레임워크 jar의 메서드를 읽을 수 없다."""
        fn = self.deps.javap
        try:
            if not callable(fn):
                fn = importlib.import_module("sbmig.port.signatures").javap_tool
            return fn(self._java_home()) is not None
        except Exception as e:  # noqa: BLE001 - 찾지 못하면 javap가 없는 것으로 본다
            log.debug("framework port: javap not looked up (%s)", type(e).__name__)
            return False

    def _note_unread(self, cand: Any) -> None:
        """프레임워크 jar나 ``javap``가 없어서 LLM에 프레임워크 코드를 보여 줄 수 없었다면 그 이유를 결과에 남긴다.
        이때 LLM은 프레임워크 코드를 보지 못하고 답한다. 프레임워크 타입을 쓰지 않는 클래스면 남기지 않는다."""
        if self.out.facts_unread or not tuple(getattr(cand, "framework_types", None) or ()):
            return
        jars = self._framework_jars()
        if not jars:
            self.out.facts_unread = "no-jar"
        elif not self.javap_found:
            self.out.facts_unread = "no-javap"

    def _types(self, cand: Any, source: str) -> tuple[str, ...]:
        """시그니처와 바이트코드를 물을 프레임워크 타입 이름을 반환한다. 클래스마다 한 번만 정한다.
        static import나 `.*` import로 적힌 이름은 jar에 있는 클래스 이름으로 바꾼다. 바꾸지 못하면 적힌 그대로다."""
        name = cand.name
        if name in self.resolved:
            return self.resolved[name]
        given = tuple(str(x) for x in (getattr(cand, "framework_types", None) or ()))
        out = given
        fn = self.deps.types
        if given and callable(fn):
            try:
                jars = self._framework_jars()
                if jars:
                    kw: dict[str, Any] = {"cache": self.member_cache}
                    if _takes_keyword(fn, "own"):
                        kw["own"] = self._own_names(cand)
                    got = tuple(str(x) for x in (fn(jars, list(given), source, **kw) or ()))
                    out = got or given
            except Exception as e:  # noqa: BLE001 - 바꾸지 못하면 적힌 이름을 그대로 쓴다
                log.debug("framework port: framework types not resolved (%s)", type(e).__name__)
                out = given
        self.resolved[name] = out
        return out

    def _own_names(self, cand: Any) -> tuple[str, ...]:
        """클래스와 같은 패키지에 있는 프로젝트 클래스의 단순 이름을 반환한다.
        as-is 파일 옆의 `.java` 파일과 옮기기가 아는 같은 패키지 클래스를 합친다. 한쪽을 읽지 못해도 다른 쪽은 쓴다."""
        names = set(self._folder_names(cand))
        fn = getattr(self.deps.port, "own_names", None)
        if callable(fn):
            name = str(cand.name)
            try:
                names.update(str(x) for x in (fn(self.first, name.rpartition(".")[0]) or ()))
            except Exception as e:  # noqa: BLE001 - 옮기기 목록을 읽지 못하면 폴더 목록만 쓴다
                log.debug("framework port: own names not read from the carry (%s)", type(e).__name__)
        return tuple(sorted(n for n in names if n)[:OWN_NAMES_CAP])

    def _folder_names(self, cand: Any) -> tuple[str, ...]:
        """클래스의 as-is 파일과 같은 폴더에 있는 `.java` 파일의 이름(확장자 뺀 것)을 반환한다.
        답이 새로 만든 파일은 뺀다. 폴더를 읽지 못하면 빈 튜플이다."""
        try:
            rel = PurePosixPath(str(cand.file).replace("\\", "/"))
            folder = self.view_root / rel.parent
            if folder.is_symlink() or not folder.is_dir():
                return ()
            added: set[str] = set()
            ported = getattr(self.view, "ported", None)
            if callable(ported):
                for rels in (ported() or {}).values():
                    added.update(str(r) for r in list(rels)[1:])
            names: set[str] = set()
            with os.scandir(folder) as entries:
                for e in entries:
                    if len(names) >= OWN_NAMES_CAP:
                        break
                    if not e.name.endswith(".java") or len(e.name) <= 5:
                        continue
                    if str(rel.parent / e.name) in added or not e.is_file(follow_symlinks=False):
                        continue
                    names.add(e.name[:-5])
            return tuple(sorted(names))
        except (OSError, ValueError) as e:
            log.debug("framework port: own package not listed (%s)", type(e).__name__)
            return ()

    def _signatures(self, cand: Any, source: str) -> str:
        """클래스가 쓰는 프레임워크 타입의 공개 메서드 목록을 jar에서 읽는다. LLM이 무엇을 대신할지 알게 요청에 넣는다.
        쓰는 타입이 없거나, jar가 없거나, 읽지 못하면 빈 문자열이고, 이 목록 없이 요청한다."""
        types = self._types(cand, source)
        if not types:
            return ""
        if types not in self.sigs:
            try:
                jars = self._framework_jars()
                self.sigs[types] = str(self.deps.signatures(self._java_home(), jars, list(types)) or "") \
                    if jars else ""
            except Exception as e:  # noqa: BLE001 - 시그니처가 없으면 소스만 보낸다
                log.debug("framework port: signatures not read (%s)", type(e).__name__)
                self.sigs[types] = ""
        return self.sigs[types]

    def _members(self, cand: Any, source: str) -> tuple[str, tuple[str, ...]]:
        """클래스가 쓰는 프레임워크 멤버의 바이트코드 절과 보여 주지 못한 라벨을 반환한다. 클래스마다 한 번만 읽는다.
        설정이 꺼져 있거나 읽지 못하면 빈 절이다. 그래도 클래스는 묻는다."""
        name = cand.name
        if name in self.facts:
            return self.facts[name]
        text, shown, hidden = "", (), ()
        types = list(self._types(cand, source))
        fn = self.deps.members
        if self.bodies and callable(fn):
            try:
                jars = self._framework_jars()
                if jars and types:
                    facts = fn(self._java_home(), jars, types, source, max_chars=self.bodies_chars,
                               cache=self.member_cache)
                    text = _get(facts, "text", "")
                    text = text if isinstance(text, str) else ""
                    shown = tuple(str(x) for x in (_get(facts, "shown", None) or ()))
                    hidden = tuple(str(x) for x in (_get(facts, "not_shown", None) or ()))
            except Exception as e:  # noqa: BLE001 - 바이트코드가 없으면 절 없이 묻는다
                log.debug("framework port: members not read (%s)", type(e).__name__)
                text, shown, hidden = "", (), ()
            log.info("framework port: %s: framework members shown=%d not_shown=%d chars=%d", name, len(shown),
                     len(hidden), len(text))
        self.facts[name] = (text, hidden[:MEMBERS_NOT_SHOWN_CAP])
        return self.facts[name]

    def _context(self, cand: Any, source: str) -> tuple[Any, ...]:
        """LLM이 함께 봐야 할 다른 클래스의 소스를 고른다. 다시 쓴 코드가 실제로 있는 메서드를 호출하게 하려는 것이다.
        이번 실행에서 다시 쓴 클래스가 먼저고, 그다음은 전환이 그대로 옮긴 클래스 가운데 이 소스가 참조하는 것이다.
        파일 수와 전체 길이에 상한이 있어서 넘는 것은 넣지 않는다."""
        mk = self.deps.ask.PortFile
        files: list[Any] = []
        used = 0

        def add(path: str, text: str) -> None:
            nonlocal used
            if len(files) < CONTEXT_FILES and used + len(text) <= CONTEXT_CHARS:
                files.append(mk(path, text))
                used += len(text)
        # 이번 실행에서 받아들인 클래스가 먼저다
        ported = self.view.ported()
        for ref in sorted(set(getattr(cand, "refs", None) or ())):
            other = self.by_name.get(ref)
            if ref in ported and other is not None:
                text = self._source(other)
                if text is not None:
                    add(_package_path(ref), text)
        own = _get(_get(self.first, "result"), "own")
        pkg = cand.name.rsplit(".", 1)[0] if "." in cand.name else ""
        for fqn, dest in sorted((_get(own, "carried", None) or {}).items()):
            if len(files) >= CONTEXT_FILES:
                break
            simple = fqn.rsplit(".", 1)[-1]
            same = pkg and fqn.rsplit(".", 1)[0] == pkg
            if not (re.search(rf"\bimport\s+{re.escape(fqn)}\s*;", source)
                    or (same and re.search(rf"\b{re.escape(simple)}\b", source))):
                continue
            try:
                p = Path(self.ws.root) / str(dest)
                text = _decode(p.read_bytes()) if p.is_file() and not p.is_symlink() else None
            except OSError:
                text = None
            if text is not None:
                add(_package_path(fqn), text)
        return tuple(files)

    def _request(self, cand: Any, mode: str, source: str, previous: Mapping[str, str] | None,
                 problems: tuple[str, ...]) -> Any:
        """클래스 하나를 다시 써 달라는 LLM 요청을 만든다.
        ``mode``가 port면 프레임워크를 쓰는 클래스를 다시 쓰는 요청이고, 프레임워크 정보를 함께 넣는다.
        adapt면 프레임워크 정보를 넣지 않는다. 다른 클래스가 바뀌어 빌드가 깨진 클래스를 맞추는 요청이다.
        ``previous``와 ``problems``는 다시 요청할 때의 앞 답과 문제점이다."""
        opts = self.options
        target = {"java": str(getattr(opts, "java_version", "") or "21"),
                  "boot": str(getattr(opts, "boot_version", "")
                              or getattr(getattr(self.cfg, "target", None), "spring_boot_version", "") or "")}
        language = str(getattr(self.report, "language", "")
                       or getattr(getattr(self.cfg, "report", None), "language", "") or "en")
        prev = tuple(self.deps.ask.PortFile(str(p), str(t)) for p, t in (previous or {}).items())
        extra: dict[str, Any] = {}
        if mode == "port":
            self._note_unread(cand)
            members = self._members(cand, source)[0]
            # 절이 없으면 요청 모양을 전과 같게 둔다
            if members.strip() and _takes(self.deps.ask.PortRequest, "members"):
                extra["members"] = members
        return self.deps.ask.PortRequest(
            **extra,
            name=cand.name, path=_package_path(cand.name), source=source, mode=mode,
            framework=str(self.orch._framework_name() or ""),
            framework_types=tuple(getattr(cand, "framework_types", None) or ()),
            signatures=self._signatures(cand, source) if mode == "port" else "",
            beans=tuple(_as_dict(b) for b in (getattr(cand, "beans", None) or ())),
            mapping=self._mapping(),
            context=self._context(cand, source), target=target, language=language,
            previous=prev, problems=problems)

    def _mapping(self) -> str:
        """프레임워크 애너테이션을 무엇으로 바꿀지 설명한 글을 전환 규칙에서 꺼낸다. 규칙에 없으면 빈 문자열이다."""
        data = getattr(self.rules, "data", None)
        value = data.get("annotation_mapping") if isinstance(data, Mapping) else None
        return value if isinstance(value, str) else ""

    def _drop(self, name: str) -> None:
        """뷰에서 클래스를 빼고 as-is 바이트를 되돌린다. 되돌리지 못한 것이 있으면 되돌림 경로로 끝낸다."""
        bad = self.view.drop(name)
        if bad:
            log.warning("framework port: the as-is view could not be put back for %s (%d path(s))", name, len(bad))
            raise _Abort("apply-failed")

    def _as_is(self, cand: Any) -> str | None:
        """클래스의 as-is 원문을 반환한다. 뷰에 답이 들어 있으면 넣기 전의 바이트를 읽는다."""
        orig = getattr(self.view, "original", None)
        data = orig(str(cand.file)) if callable(orig) else None
        return _decode(data) if data is not None else self._source(cand)

    def _view_files(self, cand: Any) -> dict[str, str]:
        """뷰에 들어 있는 이 클래스의 답 파일을 패키지 경로로 반환한다. 클래스 파일이 맨 앞이다."""
        root = str(getattr(cand, "source_root", "") or "")
        out: dict[str, str] = {}
        for rel in list(self.view.ported().get(cand.name) or []):
            rel = str(rel)
            p = self.view_root / rel
            try:
                text = _decode(p.read_bytes()) if p.is_file() and not p.is_symlink() else None
            except OSError:
                text = None
            if text is not None:
                out[rel[len(root) + 1:] if root and rel.startswith(root + "/") else rel] = text
        return out

    def _still_uses(self, cand: Any, waiting: tuple[str, ...]) -> list[str]:
        """LLM의 답이 결과에 없는 타입을 아직 참조하는지 확인하고 그 이름을 반환한다. 빈 목록이면 답을 받아들일 수 있다.
        ``waiting``은 아직 차례가 오지 않은 후보다. 나중에 옮길 수 있으므로 참조해도 된다."""
        fn = self.deps.port.still_uses
        if waiting and _takes(fn, "waiting"):
            return list(fn(self.view, cand, self.first, waiting=waiting) or [])
        return list(fn(self.view, cand, self.first) or [])

    def _uses_problems(self, uses: list[str]) -> tuple[str, ...]:
        """아직 참조하는 이름을 무엇을 바꿔야 하는지 말하는 문장으로 바꾼다. 이름만 담는다."""
        split = getattr(self.deps.port, "uses_split", None)
        fw: list[str] = []
        left: list[str] = []
        other: list[str] = list(uses)
        if callable(split):
            try:
                fw, left, other = (list(x) for x in split(uses, self.first))
            except Exception as e:  # noqa: BLE001 - 나누지 못하면 줄을 그대로 보낸다
                log.debug("framework port: uses_split failed (%s)", type(e).__name__)
                fw, left, other = [], [], list(uses)
        lines = [f"still refers to the framework type {n}: remove the use" for n in fw]
        lines += [f"refers to the class {n}, which is not part of the result and will not be: remove the reference, "
                  "or answer blocked when the class makes no sense without it" for n in left]
        lines += [str(x) if not re.fullmatch(r"[\w.$]+", str(x))
                  else f"still refers to {x}, which is not part of the result: remove the reference" for x in other]
        return ("\n".join(lines)[:PROBLEM_CHARS],)

    def _take(self, cand: Any, mode: str, problems: tuple[str, ...] = (),
              waiting: tuple[str, ...] = ()) -> tuple[bool, str, str]:
        """한 클래스를 남은 횟수 안에서 묻고 답을 검사한다. (받아들였는지, 이유, 메모)를 반환한다."""
        name = cand.name
        # port 모드는 늘 as-is 원문을 보내고, 뷰에 있는 앞 답은 previous로 보낸다
        source = self._as_is(cand) if mode == "port" else self._source(cand)
        if source is None:
            return False, "not-asked-unreadable", ""
        previous: Mapping[str, str] | None = (self._view_files(cand) or None) \
            if mode == "port" and name in self.view.ported() else None
        last = ("not-asked-budget", "")
        while self.asks.get(name, 0) < MAX_ASKS:
            stop = self.orch._tidy_stop_reason()
            if stop or not self.budget.llm_allowed():
                if stop:
                    self.ask_stop = self.ask_stop or stop
                if not self.asks.get(name, 0):
                    last = ("not-asked-time" if stop else "not-asked-budget", "")
                break
            req = self._request(cand, mode, source, previous, problems)
            n = self.asks[name] = self.asks.get(name, 0) + 1
            self.llm_calls += 1
            meta = {"run_id": getattr(self.ws, "run_id", ""), "project": str(getattr(self.report, "project_name", "")
                                                                            or ""),
                    "phase": "verify", "step": "convert.port"}
            ans = self.deps.ask.ask(self.llm, self.cfg, req, metadata=meta)
            status = str(_get(ans, "status", "") or "no-answer")
            why = ""
            uses: list[str] = []
            if status == "not-sent":
                # 아무것도 보내지 않았다. 물은 것으로 세지 않는다
                self.asks[name] -= 1
                self.llm_calls -= 1
                masked = getattr(self.deps.ask, "REASON_MASKED", None)
                if masked and str(_get(ans, "reason", "") or "") == masked:
                    return False, "not-asked-masked", ""
                return False, "not-asked-unreadable", ""
            if status == "blocked":
                self._journal_try(name, n, mode, status, "blocked")
                return False, "blocked", str(_get(ans, "reason", "") or "")
            if status in ("no-answer", "llm-error"):
                self._journal_try(name, n, mode, status, "no-answer")
                return False, "no-answer", ""
            files = {str(k): str(v) for k, v in dict(_get(ans, "files", None) or {}).items()}
            if status != "ported":
                why, note = "invalid-answer", str(_get(ans, "reason", "") or "invalid answer")
            else:
                if name in self.view.ported():
                    self._drop(name)              # 빌드 뒤 다시 물을 때는 앞 답을 먼저 치운다
                probs = list(self.view.put(cand, files) or [])
                if probs:
                    why, note = "invalid-answer", "; ".join(str(p) for p in probs)
                else:
                    uses = self._still_uses(cand, waiting)
                    mism = [] if uses else list(self.deps.port.bean_mismatch(self.view, cand) or [])
                    if uses or mism:
                        self._drop(name)
                        why = "still-uses-framework" if uses else "bean-mismatch"
                        note = ", ".join(str(x) for x in (uses or mism))
            # 저널에는 답이 주장한 상태가 아니라 단계가 그 답을 어떻게 했는지 남긴다
            done = status if status != "ported" else ("refused" if why else "taken")
            self._journal_try(name, n, mode, done, why)
            if not why:
                self.taken[name] = {"assumptions": list(_get(ans, "assumptions", None) or []),
                                    "registration": str(_get(ans, "registration", "") or ""), "mode": mode}
                hidden = self.facts.get(name, ("", ()))[1] if mode == "port" else ()
                if hidden:
                    self.taken[name]["members_not_shown"] = list(hidden)
                return True, "", ""
            last = (why, note)
            problems = self._uses_problems(uses) if why == "still-uses-framework" else (note[:PROBLEM_CHARS],)
            previous = files
        return False, last[0], last[1]

    def _journal_try(self, name: str, n: int, mode: str, status: str, why: str) -> None:
        self.ws.journal({"event": "convert_port_try", "name": name, "n": n, "mode": mode, "status": status,
                         "why": why})

    # ---------------------------------------------------------------- 5: 다시 계산하고 반영
    def _recompute(self) -> tuple[Any, Any]:
        """다시 쓴 클래스를 넣은 상태로 전환을 다시 계산해 (반영할 계획, 계산 결과)를 반환한다.
        전환이 받지 않은 클래스는 빼고 다시 계산한다. 뺄 것이 없을 때까지 되풀이한다.
        계산에 오류가 있거나 상한까지 끝나지 않으면 ``_Abort``를 던진다."""
        for _ in range(len(self.cands) + len(self.withheld) + 8):
            self.rounds += 1
            now = self.deps.recarry(self.view_root, self.rules, self.options,
                                    scratch=self.port_dir / f"round{self.rounds}", withheld=dict(self.withheld))
            own = _get(_get(now, "result"), "own")
            if list(_get(now, "errors", None) or []) or own is None:
                raise _Abort("recarry-failed")
            carried = _get(own, "carried", None) or {}
            dropped = [n for n in self.view.ported() if n not in carried]
            if not dropped:
                return self.deps.port.plan(self.view, self.first, now, self.view.ported()), now
            for name in dropped:
                row = (_get(own, "left", None) or {}).get(name)
                why, note = _left_why(str(_get(row, "why", "") or ""), str(_get(row, "ref", "") or ""))
                self._drop(name)
                self.taken.pop(name, None)
                self._leave(name, why, note)
        raise _Abort("recarry-failed")

    def _baseline(self, rel: str) -> bytes | None:
        """전환 커밋 때의 파일 내용을 반환한다. 반영할 때 그 뒤로 파일이 바뀌었는지 비교하는 기준이다.
        전환 커밋을 모르거나, 그 커밋에 없는 파일이거나, 읽지 못하면 None이고, 그 파일은 바꾸지 않는다."""
        sha = str(getattr(getattr(self.report, "conversion", None), "commit", "") or "")
        if not sha:
            return None
        path = str(rel).replace("\\", "/").lstrip("/")
        try:
            cp = self.ws._git_bytes("show", f"{sha}:{path}", check=False)
        except Exception:  # noqa: BLE001 - 읽지 못하면 그 파일은 바꾸지 않는다
            return None
        return cp.stdout if cp.returncode == 0 else None

    def _rounds(self) -> None:
        """다시 쓴 클래스를 결과 프로젝트에 반영하고 커밋한 뒤 빌드로 확인한다. 빌드는 ``MAX_BUILDS``번까지 한다.
        빌드가 깨지면 반영한 것을 되돌리고, 오류가 난 클래스를 LLM에 다시 요청하거나 뺀 뒤 다시 반영한다.
        빌드하기 전에 옮길 클래스가 남지 않으면 ``nothing``으로 끝낸다.
        한 번이라도 빌드한 뒤에 남지 않거나, 계속할 수 없으면 ``_Abort``를 던진다."""
        from sbmig.loop import convert as cv
        port = self.deps.port
        while True:
            plan, now = self._recompute()
            problems = [str(x) for x in list(_get(plan, "problems", None) or [])]
            if problems:
                for line in problems[:20]:
                    log.warning("framework port: the plan cannot be applied: %s", line)
                raise _Abort("recarry-failed")
            empty = getattr(plan, "empty", None)
            if not isinstance(empty, bool):
                empty = not list(_get(plan, "classes", None) or []) and not list(_get(plan, "context", None) or [])
            if empty:
                if self.builds:
                    raise _Abort("build-failed")      # 앞 빌드의 산출물이 디스크에 있으니 되돌림 경로로 끝낸다
                self._finish("nothing")
                return
            stop = self.orch._tidy_stop_reason()
            if stop:
                raise _Abort(stop)
            before = self._existing(plan)
            try:
                applied = port.apply(Path(self.ws.root), plan, baseline=self._baseline)
            except Exception as e:  # noqa: BLE001 - 반영하다 실패하면 되돌린다
                log.warning("framework port: apply failed (%s)", type(e).__name__)
                raise _Abort("apply-failed") from None
            # 되돌린 뒤 무시 규칙에 가려 남을 수 있는 파일은 단계가 만든 것만 지운다
            self.created |= {str(w) for w in list(_get(applied, "written", None) or []) if str(w) not in before}
            collided = [str(_get(s, "name", "") or "") for s in list(_get(applied, "skipped", None) or [])
                        if _get(s, "why") == "collision" and _get(s, "name")]
            if collided:
                if not self._settle():
                    raise _Abort("rollback-failed")
                for name in collided:
                    self.withheld[name] = "collision"
                    if name in self.view.ported():
                        self._drop(name)
                    self.taken.pop(name, None)
                    self._leave(name, "collision")
                continue
            written = [str(p) for p in list(_get(applied, "written", None) or [])]
            try:
                sha = self.ws.commit(cv.PORT_COMMIT, paths=written)
            except Exception as e:  # noqa: BLE001 - 커밋하지 못하면 되돌린다
                log.warning("framework port: commit failed (%s)", type(e).__name__)
                raise _Abort("commit-failed") from None
            if not written or sha == self.head0 or self.ws.is_dirty():
                raise _Abort("commit-failed")
            stop = self.orch._tidy_stop_reason()
            if stop:
                raise _Abort(stop)
            # 되돌릴 때 이번 차례에 들여온 클래스를 모두 rolled-back으로 남긴다
            self.brought = {str(_get(pc, "name", "")) for pc in list(_get(plan, "classes", None) or [])}
            self.builds += 1
            try:
                ok, results = self.orch._port_build(f"port{self.builds}")
            except Exception as e:  # noqa: BLE001 - 빌드 자체가 실패하면 되돌린다
                log.warning("framework port: the port build failed to run (%s)", type(e).__name__)
                raise _Abort("build-failed") from None
            if ok:
                self._applied(plan, now, applied, sha, list(results))
                return
            files = [str(_get(e, "file", "") or "") for r in results if not _get(r, "ok", False)
                     for e in list(_get(r, "errors", None) or [])]
            if not files or not all(files):
                raise _Abort("build-unclear")         # 파일이 없는 오류(플러그인, 의존성)는 단계가 만든 것이 아니다
            names, clear = port.blame(plan, files)
            if not clear:
                raise _Abort("build-unclear")         # 세 번째 빌드라도 설명되지 않으면 이 이유가 먼저다
            if self.builds >= MAX_BUILDS:
                raise _Abort("build-failed")
            if not self._settle():
                raise _Abort("rollback-failed")
            self._reask(plan, now, list(names), results)

    def _reask(self, plan: Any, now: Any, names: list[str], results: list[Any]) -> None:
        """빌드 오류가 난 클래스를 그 오류와 함께 LLM에 다시 요청한다.
        원본을 찾지 못하거나, 요청 횟수를 다 썼거나, 답을 받아들이지 못하면 결과에서 빼고, 옮기지 못한 클래스로 기록한다."""
        how = {str(_get(c, "name", "")): c for c in list(_get(plan, "classes", None) or [])}
        for name in names:
            errs = []
            pc = how.get(name)
            mine = {str(_get(pc, "dest", ""))} | {str(h[0] if isinstance(h, tuple) else _get(h, "dest", ""))
                                                   for h in list(_get(pc, "helpers", None) or [])}
            for r in results:
                for e in list(_get(r, "errors", None) or []):
                    if str(_get(e, "file", "") or "") in mine:
                        errs.append(f"{_get(e, 'file', '')}:{_get(e, 'line', '')}: {_get(e, 'message', '')}")
            problems = ("\n".join(errs)[:PROBLEM_CHARS] or "the class did not compile",)
            cand = self.by_name.get(name)
            mode = "port"
            if cand is None:
                # 후보가 아니던 클래스는 원본 파일을 찾아 같은 모양으로 만든다. 못 찾으면 묻지 않는다
                target = getattr(self.deps.port, "adapt_candidate", None) or getattr(self.deps.port, "class_target", None)
                cand = target(self.view_root, self.first, name) if callable(target) else None
                mode = "adapt"
            if cand is not None and self.asks.get(name, 0) < MAX_ASKS:
                ok, why, note = self._take(cand, mode, problems)
                if ok:
                    continue
                if why.startswith("not-asked"):
                    why, note = "build-failed", ""
            else:
                why, note = "build-failed", ""
            if name in self.view.ported():
                self._drop(name)
            if name not in self.by_name:
                self.withheld[name] = "port-failed"
            self.taken.pop(name, None)
            self._leave(name, why, note)

    def _applied(self, plan: Any, now: Any, applied: Any, sha: str, results: list[Any]) -> None:
        """빌드가 통과한 옮겨 쓰기의 결과를 채운다. 보고서가 쓸 클래스별 기록(원본, 새 파일, LLM의 가정, 빈)을 만든다."""
        skipped_beans = {str(_get(s, "name", "") or "") for s in list(_get(applied, "skipped", None) or [])
                         if _get(s, "why") == "not-restored"}
        ported_n = unlocked = helpers_n = 0
        rows: list[dict[str, Any]] = []
        by_how: dict[str, int] = {}
        for pc in list(_get(plan, "classes", None) or []):
            name = str(_get(pc, "name", ""))
            how = str(_get(pc, "how", "") or "")
            info = self.taken.get(name, {})
            helpers = [str(h[0] if isinstance(h, tuple) else _get(h, "dest", ""))
                       for h in list(_get(pc, "helpers", None) or [])]
            cand = self.by_name.get(name)
            source = str(_get(pc, "source", "") or "") or (str(getattr(cand, "file", "") or "") if cand else "")
            rows.append({"name": name, "file": str(_get(pc, "dest", "") or ""), "source": port_source(source),
                         "how": how,
                                    "helpers": helpers, "assumptions": list(info.get("assumptions") or []),
                                    "registration": str(info.get("registration") or ""),
                                    "beans": [b for b in list(_get(pc, "beans", None) or []) if b not in skipped_beans]})
            if info.get("members_not_shown"):
                # 비어 있으면 키를 두지 않는다. 그래서 기록과 보고서가 전과 같다
                rows[-1]["members_not_shown"] = list(info["members_not_shown"])[:MEMBERS_NOT_SHOWN_CAP]
            helpers_n += len(helpers)
            by_how[how] = by_how.get(how, 0) + 1
            if how == "ported":
                ported_n += 1
            else:
                unlocked += 1
        for row in list(_get(plan, "left", None) or []):
            name = str(_get(row, "name", "") or "")
            if name and name not in self.left:
                why, note = _left_why(str(_get(row, "why", "") or ""), str(_get(row, "note", "") or ""))
                self._leave(name, why, note)
        final = self.deps.port.final_result(plan, applied)
        module = str(_get(now, "boot_module", "") or _get(_get(_get(now, "result"), "own"), "module", "") or "")
        # 실패할 수 있는 것을 모두 마친 뒤에 결과를 채운다
        self.out.ported, self.out.commit, self.out.results, self.out.final_result = rows, sha, results, final
        self.out.module = module
        self._finish("applied", "", ported=ported_n, unlocked=unlocked, helpers=helpers_n,
                     renamed=by_how.get("renamed", 0), adapted=by_how.get("adapted", 0),
                     beans=len(list(_get(applied, "beans", None) or [])),
                     context_files=len(list(_get(applied, "context_files", None) or [])))

    # ---------------------------------------------------------------- 6: 되돌리기
    def _existing(self, plan: Any) -> set[str]:
        """반영할 파일 가운데 결과 프로젝트에 이미 있는 것의 경로를 반환한다.
        되돌릴 때 이 단계가 새로 만든 파일만 지우려고, 반영하기 전에 확인해 둔다."""
        paths: list[str] = []
        for pc in list(_get(plan, "classes", None) or []):
            paths.append(str(_get(pc, "dest", "") or ""))
            paths += [str(h[0] if isinstance(h, tuple) else _get(h, "dest", ""))
                      for h in list(_get(pc, "helpers", None) or [])]
        paths += [str(_get(f, "dest", "") or "") for f in list(_get(plan, "context", None) or [])]
        paths += [str(_get(plan, k, "") or "") for k in ("app_path", "yml_path")]
        root = Path(self.ws.root)
        return {p for p in paths if p and ((root / p).exists() or (root / p).is_symlink())}

    def _sweep(self) -> None:
        # git clean은 무시된 파일을 지우지 않는다. 단계가 만들고 커밋되지 않은 파일을 직접 지운다
        root = Path(self.ws.root)
        for rel in sorted(self.created):
            p = root / rel
            try:
                if p.is_file() or p.is_symlink():
                    p.unlink()
            except OSError as e:
                log.warning("framework port: %s was not removed: %s", rel, type(e).__name__)

    def _clean_at_head0(self) -> bool:
        """프로젝트가 단계를 시작하기 전 상태로 완전히 돌아왔으면 True를 반환한다. 만든 파일도 남아 있지 않아야 한다."""
        if self.ws.head() != self.head0 or self.ws.is_dirty():
            return False
        root = Path(self.ws.root)
        return not any((root / rel).exists() for rel in self.created)

    def _settle(self) -> bool:
        """트리를 ``head0``으로 되돌리고 깨끗한지 확인한다. 두 번 해도 안 되면 False를 반환한다.
        단계가 만든 파일이 무시 규칙에 가려 남아 있으면 그 파일도 지운다."""
        for _ in (1, 2):
            try:
                if self._clean_at_head0():
                    self.created = set()
                    return True
                self.ws.revert_to(self.head0)
                self._sweep()
            except Exception as e:  # noqa: BLE001 - 한 번 더 확인한다
                log.error("framework port: the tree could not be put back to %s: %s", self.head0[:12],
                          type(e).__name__)
        try:
            ok = self._clean_at_head0()
        except Exception:  # noqa: BLE001
            return False
        if ok:
            self.created = set()
        return ok

    def rollback(self, reason: str) -> None:
        """옮겨 쓴 것을 모두 되돌린다. 트리를 되돌리지 못하면 상태가 ``unconfirmed``다."""
        clean = bool(self.head0) and self._settle()
        try:
            names = list(self.view.ported()) if self.view is not None else []
        except Exception:  # noqa: BLE001
            names = list(self.taken)
        for name in dict.fromkeys(names + list(self.taken) + sorted(self.brought)):
            if name:
                self._leave(name, "rolled-back")
        if not clean:
            self._finish("unconfirmed", "rollback-failed")
            return
        self._finish("rolled-back", reason)
        if self.builds and not self.orch._tidy_stop_reason():
            try:
                self.orch._port_build("port-base")    # 디스크의 산출물을 넘겨줄 트리의 것으로 맞춘다
            except Exception as e:  # noqa: BLE001 - 확인 빌드의 실패는 결과를 바꾸지 않는다
                log.warning("framework port: the confirming build failed to run (%s)", type(e).__name__)


def run_port(orch: Any, report: Any, *, deps: PortDeps | None = None) -> PortOutcome:
    """프레임워크를 써서 남은 클래스를 LLM으로 옮겨 쓰고, 계획한 최종 빌드가 통과하면 결과에 남긴다.
    예외를 던지지 않는다. 중간에 무엇이 실패하든 되돌림 경로로 끝내고, 끝날 때 as-is 사본 폴더를 지운다.

    Sequence and codes: docs/INTERFACES.md "v2.1z-dp" part 2. A KeyboardInterrupt / SystemExit is rolled back,
    then raised again."""
    out = PortOutcome()
    t0 = orch.clock()
    step: _Step | None = None
    try:
        step = _Step(orch, report, deps if deps is not None else load_deps(), out)
        # 전환이 읽지 않은 모듈 복사본 폴더는 옮겨 쓰기도 읽지 않는다
        from sbmig.fwconvert.inventory import ignoring
        with ignoring(step.view_root, getattr(step.options, "ignored_dirs", None) or ()):
            step.run()
    except _Abort as a:
        _safe_rollback(step, out, a.reason)
    except Exception as e:  # noqa: BLE001 - 어떤 예외도 실행 결과를 바꾸지 않게 되돌린다
        log.warning("framework port failed: %s", type(e).__name__)
        _safe_rollback(step, out, "apply-failed")
    except BaseException:
        _safe_rollback(step, out, "stopped")
        raise
    finally:
        out.seconds = round(orch.clock() - t0, 3)
        remove = getattr(orch, "_remove_port_view", None)
        if callable(remove):
            remove()
        _remove_empty_port_dir(orch)
    return out


def _remove_empty_port_dir(orch: Any) -> None:
    # 다시 계산할 때 쓴 convert/port 폴더가 비어 있으면 지운다. 다른 폴더는 건드리지 않는다
    try:
        folder = Path(orch.ws.run_dir) / "convert" / "port"
        if folder.is_dir() and not folder.is_symlink() and not any(folder.iterdir()):
            folder.rmdir()
    except Exception as e:  # noqa: BLE001 - 지우지 못해도 결과는 같다
        log.debug("framework port: convert/port was not removed (%s)", type(e).__name__)


def _safe_rollback(step: _Step | None, out: PortOutcome, reason: str) -> None:
    """단계가 도중에 끝났을 때 프로젝트를 시작 전으로 되돌리고 결과를 채운다. 예외를 던지지 않는다.
    시작 커밋을 기억하기 전이면 바꾼 것이 없으므로 ``skipped``다.
    프로젝트가 시작 커밋 상태로 돌아왔으면 ``rolled-back``, 확인하지 못하면 ``unconfirmed``로 남긴다."""
    if step is None or not step.head0:
        # 트리를 건드리기 전에 끝났다
        if step is not None:
            step._finish("skipped", reason)
            return
        out.status, out.reason = "skipped", reason
        return
    try:
        step.rollback(reason)
    except Exception as e:  # noqa: BLE001 - 되돌리기 자체가 실패하면 확인되지 않은 트리로 본다
        log.error("framework port: the roll-back failed (%s)", type(e).__name__)
        try:
            ok = bool(step.head0) and step.ws.head() == step.head0 and not step.ws.is_dirty()
        except Exception:  # noqa: BLE001
            ok = False
        step._finish("rolled-back" if ok else "unconfirmed", reason if ok else "rollback-failed")
