"""빌드가 통과한 뒤 결과가 불러오는 Spring XML의 빈 정의를 LLM으로 Java 설정 클래스로 옮기고, 빌드가 통과한 것만 남기는 모듈.
Java 형태가 정해진 요소는 LLM 없이 옮긴다.

Contract: docs/INTERFACES.md "v2.1z-dv" parts 1, 5, 6 and 9 (B), "v2.1z-fj" and "v2.1z-gc" (elements by rule). `run_bean_java(orch, report, apps)` never raises:
any exception inside goes through the take-back path (`_Abort` reasons, `rollback`). The pure part lives in the
package `sbmig.beanjava` (implementer A) and is resolved lazily (`load_deps`) so that tests pass fakes through
`deps=BeanJavaDeps(...)`. What the step needs from the orchestrator: `ws`, `cfg`, `budget`, `clock`,
`_tidy_stop_reason()`, `_bean_java_build(label)`, `_bean_java_llm()`, `_bean_java_source_dirs()`. The model for
every part (asks, builds, blame, take-back to the start commit, `_settle`, `unconfirmed`) is
`sbmig.loop.port_step`. No text the model wrote and no value of a project file reaches a log line above DEBUG, a
journal event or the record: names, paths and counts only (the record's names are checked against the survey).
"""
from __future__ import annotations

import importlib
import inspect
import logging
import os
import re
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

MAX_ASKS = 2                     # 한 XML 파일에 LLM을 묻는 횟수의 상한
MAX_BUILDS = 3                   # 옮긴 결과를 빌드하는 횟수의 상한
APP_MAX_BYTES = 256 * 1024       # 애플리케이션 클래스를 읽는 크기 상한
MAX_UNRESOLVED_NAMES = 50        # 기록에 남기는 풀지 못한 위치 글자 수의 상한
MAX_LOCATION_CHARS = 200         # 위치 글자 하나를 기록하는 길이 상한. 더 길면 세기만 한다
# 기록해도 되는 위치 글자. classpath: 또는 classpath*: 앞머리(없어도 된다) 뒤에 이름 글자만 온다
_PLAIN_LOCATION = re.compile(r"(?:classpath\*?:)?[A-Za-z0-9_./*${}\-]+")
COMMIT_MESSAGE = "beanjava: XML bean definitions as Java configuration"
FLAG_APPLIED = "bean-java-applied"              # 주의 코드가 아니다
FLAG_UNCONFIRMED = "bean-java-unconfirmed"
RECORD_DIR = "beanjava"                         # 실행 폴더 안에서 단계의 기록을 두는 폴더
RECORD_FILE = "record.json"
SUMMARY_FILE = "summary.json"
# 반영한 단계의 인수인계 줄. 한국어 문장은 sbmig/report/i18n.py에 있다
APPLIED_LINE = ("Spring XML bean definitions were rewritten as Java configuration by the LLM ({n} definition(s) in "
                "{m} class(es)); the build passed and the application was not started: start it and check these "
                "classes: {classes}")
# 규칙으로 옮긴 요소를 말하는 줄. 위의 줄 뒤에 붙거나(RULE_TAIL) 옮긴 빈이 없을 때 혼자 쓴다(RULE_LINE)
RULE_TAIL = "; also moved by rule, without the LLM: {elements} (classes: {classes}); check at start: {checks}"
RULE_LINE = ("Spring XML elements were moved to Java configuration by rule, without the LLM: {elements} (classes: "
             "{classes}); the build passed and the application was not started: start it and check: {checks}")
# 요소의 이름마다 기동할 때 확인할 것. 차례가 곧 줄에 쓰는 차례다
RULE_CHECKS = {"component-scan": "the classes the component scan finds", "aspectj-autoproxy": "the aspects",
               "alias": "the beans used by an alias", "annotation-config": "the beans wired by annotations",
               "scheduled-tasks": "the scheduled jobs run at their times", "scheduler": "the pool of the scheduler"}
# 규칙 요소를 그대로 두지 않는 파일 이유. LLM의 답을 쓰지 못했어도 규칙 요소는 옮긴다
RULE_WHYS = frozenset({"", "nothing-offered", "no-answer", "llm-error", "answer-rejected", "model-kept"})
# 트리를 되돌리지 못한 단계의 인수인계 줄. 인수인계 목록의 맨 앞에 넣는다. 한국어 문장은 sbmig/report/i18n.py에 있다
UNCONFIRMED_LINE = ("bean definitions as Java configuration: the tree could not be put back to commit {sha} when the step "
                    "tried to take its changes back; no build confirmed the delivered tree: compare it with that commit")
STATUSES = ("applied", "not-applied", "skipped", "unconfirmed")
# 기록을 남기지 않는 문 앞의 이유. 나머지 이유는 skipped로 남긴다
NO_TRACE = frozenset({"switch-off", "not-a-migration", "no-application"})
GATE_REASONS = ("switch-off", "not-a-migration", "no-application", "build-not-passed", "no-llm")
# 반영하지 않은 단계의 이유 코드. 문 앞의 이유와 함께 status의 reason에 들어간다
# nothing-to-ask: 보낸 XML 파일이 하나도 없다. nothing-accepted: 물었지만 받아들인 답이 없거나 모든 답이 XML에 남겼다
REASONS = ("nothing-to-ask", "nothing-accepted", "build-unclear", "build-failed", "tree-dirty", "no-llm", "apply-failed",
           "commit-failed", "rollback-failed", "stopped", "time-budget", "no-module")
# 파일 줄의 why 가운데 단계가 정하는 것. 나머지는 survey가 정한다(sbmig.beanjava)
FILE_WHYS = ("no-answer", "llm-error", "answer-rejected", "build-blamed", "rolled-back", "stopped", "time-budget",
             "llm-budget", "rollback-failed")
# 트리를 되돌리지 못한 단계에서 그 단계가 건드린 XML 파일의 상태. 무엇이 남았는지 아무도 모른다
XML_STATE_UNKNOWN = "unknown"
# ask가 보내지 않은 답의 이유와 그 파일 이유. 모르는 이유는 unreadable이다
_NOT_SENT_WHYS = {"not-checked-for-secrets": "not-checked-for-secrets", "not-askable": "nothing-offered",
                  "nothing-offered": "nothing-offered", "prompt-not-built": "unreadable", "unreadable": "unreadable",
                  "too-large": "too-large"}
TRY_STATUSES = ("taken", "refused", "invalid", "no-answer", "llm-error")
INVALID_PROBLEM = ("the answer was not in the format asked for: one fenced java block preceded by the given path, "
                   "optionally one helper file, and one <keep-xml> tag per declined element")
_NAME_RE = re.compile(r"[A-Za-z_:][\w.:\-]{0,199}")
_LITERAL_RE = re.compile(r'"((?:[^"\\\n]|\\.)*)"')
_ANNOTATION_RE = re.compile(r"@(?:[\w$]+\.)*ImportResource\s*\(([^)]*)\)", re.S)


@dataclass
class BeanJavaDeps:
    """옮기기 단계가 호출하는 바깥 함수를 담는 클래스. 테스트는 가짜를 넣는다."""
    survey: Callable[..., Any]
    signatures_for: Callable[..., str]
    ask: Callable[..., Any]
    check_answer: Callable[..., Any]
    problems_text: Callable[..., Any]
    plan_edits: Callable[..., Any]
    blame: Callable[..., Any]
    compile_problems: Callable[..., Any]
    counts: Callable[..., Any]


def load_deps() -> BeanJavaDeps:
    """실제 모듈을 찾아 ``BeanJavaDeps``로 반환한다. 모듈이 없으면 ImportError를 던진다."""
    bj = importlib.import_module("sbmig.beanjava")
    return BeanJavaDeps(survey=bj.survey, signatures_for=bj.signatures_for, ask=bj.ask,
                        check_answer=bj.check_answer, problems_text=bj.problems_text, plan_edits=bj.plan_edits,
                        blame=bj.blame, compile_problems=bj.compile_problems, counts=bj.counts)


@dataclass
class BeanJavaOutcome:
    """옮기기 단계의 결과를 담는 클래스. 기록은 오케스트레이터의 ``_bean_java_record``가 만든다.

    `files` are the part 6 rows (names validated against the survey). `removed_locations` are the `@ImportResource`
    literals the applied plan took out of the generated application classes; `results` the passing build of an
    applied step."""
    status: str = ""
    reason: str = ""
    commit: str = ""
    asks: int = 0
    builds: int = 0
    files: list[dict[str, Any]] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    unresolved: int = 0
    # 풀지 못한 위치 가운데 이름 글자만으로 된 것. 가린 뒤 MAX_UNRESOLVED_NAMES개까지 남긴다
    unresolved_locations: list[str] = field(default_factory=list)
    # 풀지 못한 위치 가운데 위 이름에 들지 않은 수. 같은 이름을 두 번 풀지 못한 것은 더하지 않는다
    unresolved_unnamed: int = 0
    head0: str = ""
    removed_locations: list[str] = field(default_factory=list)
    # 지운 XML과 원본과 다른 경로에서 줄인 XML마다 올린 프로젝트의 원래 파일. 산출물 비교가 읽는다
    # 지운 파일의 원래 파일을 정하지 못하면 빈 문자열이다
    deleted_origins: dict[str, str] = field(default_factory=dict)
    results: list[Any] = field(default_factory=list)
    seconds: float = 0.0


class _Abort(Exception):
    """단계를 되돌림 경로로 끝내는 내부 예외."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _get(obj: Any, name: str, default: Any = None) -> Any:
    """dict면 키로, 객체면 속성으로 값을 읽는다. ``sbmig.beanjava``가 주는 결과를 형태와 상관없이 읽는 데 쓴다."""
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def import_literals(text: str | None) -> list[str]:
    """자바 소스의 ``@ImportResource(...)``에 쓰인 XML 위치를 쓰인 순서대로 반환한다.
    XML을 불러오는 애플리케이션 클래스를 찾을 때와, 단계가 소스에서 어떤 위치를 뺐는지 비교할 때 쓴다.
    문자열로 쓴 위치가 없으면 빈 목록이다."""
    out: list[str] = []
    for m in _ANNOTATION_RE.finditer(text or ""):
        out += [x.group(1) for x in _LITERAL_RE.finditer(m.group(1))]
    return out


def applied_line(files: Sequence[Mapping[str, Any]]) -> str:
    """반영한 단계의 인수인계 줄을 반환한다. 옮긴 빈 수, 만든 설정 클래스 수, 그 클래스 이름을 넣는다.
    규칙으로 옮긴 요소가 있으면 그 요소와 기동할 때 확인할 것을 덧붙인다. 옮긴 빈이 없으면 그 내용만 쓴다."""
    moved = [r for r in files if _get(r, "state") == "moved"]
    ruled = [r for r in moved if list(_get(r, "by_rule", None) or [])]
    asked = [r for r in moved if r not in ruled or list(_get(r, "beans_java", None) or [])]
    n = sum(len(list(_get(r, "beans_java", None) or [])) for r in asked)
    names = _class_names(asked)
    line = APPLIED_LINE.format(n=n, m=len(names), classes=", ".join(names)) if asked or not ruled else ""
    if not ruled:
        return line
    tags = [str(t).rsplit(":", 1)[-1] for r in ruled for t in _get(r, "by_rule")]
    kinds = [k for k in RULE_CHECKS if k in tags]
    return line + (RULE_TAIL if line else RULE_LINE).format(
        elements=", ".join(f"{k} {tags.count(k)}" for k in kinds), classes=", ".join(_class_names(ruled, scheduling=True)) or "none needed",
        checks=", ".join(RULE_CHECKS[k] for k in kinds))


def _class_names(rows: Sequence[Mapping[str, Any]], *, scheduling: bool = False) -> list[str]:
    """줄마다 첫 Java 파일인 설정 클래스의 이름을 겹치지 않게 반환한다. Java 파일이 없는 줄은 뺀다.
    ``scheduling``이면 규칙으로 만든 스케줄링 클래스의 이름도 넣는다."""
    names: list[str] = []
    for r in rows:
        java = [str(j) for j in list(_get(r, "java", None) or []) if str(j)]
        simple = [j.replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".java") for j in java]
        # 예약 작업은 설정 클래스 옆의 클래스에 있다. 확인할 사람이 찾도록 함께 말한다
        names += [s for i, s in enumerate(simple) if (i == 0 or (scheduling and s.startswith(simple[0] + "Scheduling")))
                  and s not in names]
    return names


def unresolved_names(locations: Any) -> list[str]:
    """조사가 풀지 못한 위치 가운데 기록해도 되는 이름만 반환한다. 나머지 위치는 개수로만 남는다.
    이름은 ``classpath:``나 ``classpath*:`` 앞머리 뒤에 영문자, 숫자, ``_ . / * $ { } -``만 있는 200자 이하의 글자다.

    The record was written without project text on purpose: a location is kept as text only when it is such
    a plain name (another scheme such as ``file:`` or ``http:``, an ``@``, a ``?``, a space or a longer text
    is not: the renderers count it). What is kept is still passed through ``mask_text``; at most
    ``MAX_UNRESOLVED_NAMES`` entries, each once."""
    return unresolved_record(0, locations, None)[0]


def unresolved_record(total: Any, locations: Any, times: Any) -> tuple[list[str], int]:
    """기록할 위치 이름과, 그 이름에 들지 않은 풀지 못한 위치 수를 반환한다.
    같은 위치를 여러 파일이 불러와 여러 번 풀지 못해도 이름이 기록되면 나머지 수에 더하지 않는다.

    ``total``: the survey's ``unresolved``; ``times``: per location text, how many failed imports it stands
    for (missing = 1). The second number is ``total`` minus the failures of every location whose name is recorded
    (not one literal, not a plain name, or past the cap): never below 0."""
    from sbmig.fix.prompt_mask import mask_text
    out: list[str] = []
    covered = 0
    if isinstance(locations, (str, bytes)) or not isinstance(locations, Sequence):
        locations = []
    if not isinstance(times, Mapping):
        times = {}
    for raw in locations:
        if not isinstance(raw, str):
            continue
        x = raw.strip()
        if len(x) > MAX_LOCATION_CHARS or not _PLAIN_LOCATION.fullmatch(x):
            continue
        text = mask_text(x)
        if not text:
            continue
        if text not in out:
            if len(out) >= MAX_UNRESOLVED_NAMES:
                continue
            out.append(text)
        n = times.get(raw, 1)
        covered += n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 1
    try:
        total_n = int(total or 0)
    except (TypeError, ValueError):
        total_n = 0
    return out, max(0, total_n - covered)


def _takes(fn: Any, name: str) -> bool:
    """함수가 그 이름의 키워드를 받으면 True를 반환한다. 받지 않는 함수에는 그 인자를 빼고 호출한다.
    시그니처를 읽을 수 없으면 받지 않는 것으로 본다."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def _norm(path: Any, root: Path) -> str:
    """빌드 오류의 파일 경로를 결과 루트 기준 경로로 바꾼다. 루트 밖의 절대 경로는 그대로 둔다."""
    f = str(path or "").replace("\\", "/").strip()
    if not f:
        return ""
    if os.path.isabs(f):
        r = str(root).replace("\\", "/").rstrip("/") + "/"
        return f[len(r):] if f.startswith(r) else f
    return f[2:] if f.startswith("./") else f


class _Step:
    """옮기기 한 번의 상태를 들고 순서대로 실행하는 클래스."""

    def __init__(self, orch: Any, report: Any, apps: Sequence[str], deps: BeanJavaDeps, out: BeanJavaOutcome):
        self.orch, self.report, self.deps, self.out = orch, report, deps, out
        self.apps = [str(a) for a in apps]
        self.ws, self.cfg, self.budget = orch.ws, orch.cfg, orch.budget
        self.root = Path(self.ws.root)
        self.head0 = ""
        self.llm: Any = None
        self.survey: Any = None
        self.files: dict[str, Any] = {}                  # XML 경로 -> survey의 파일
        self.asks: dict[str, int] = {}
        self.asks_total = 0
        self.accepted: dict[str, Any] = {}               # XML 경로 -> 받아들인 답
        self.why: dict[str, str] = {}                    # 묻고도 옮기지 않은 XML 파일의 이유
        self.sigs: dict[str, str] = {}
        self.builds = 0
        self.created: set[str] = set()                   # 단계가 새로 만들고 아직 되돌리지 않은 경로
        self.plan: Any = None
        self.applied_once = False                        # 결과 트리에 한 번이라도 썼는지
        self.touched: set[str] = set()                   # 단계가 쓰거나 지운 XML 파일과 받아들인 파일
        self.unknown: set[str] = set()                   # 되돌리지 못해 상태를 모르는 XML 파일
        self.origins: dict[str, str] | None = None      # 결과 파일 -> 올린 프로젝트의 원래 파일(지우기 전에 읽는다)
        self.ask_stop = ""
        self.taken_back: set[str] = set()                # 빌드 오류 때문에 답과 규칙 요소를 모두 되돌린 XML 파일

    # ---------------------------------------------------------------- 규칙으로 옮기는 요소
    def _rule_files(self) -> list[str]:
        """LLM의 답과 상관없이 규칙으로 옮길 요소가 있는 XML 파일의 경로를 반환한다. 그대로 두기로 한 파일은 뺀다."""
        return [p for p, f in self.files.items() if list(_get(f, "by_rule", None) or []) and p not in self.taken_back
                and str(self.why.get(p) or _get(f, "why", "") or "") in RULE_WHYS]

    def _plan(self, accepted: Mapping[str, Any], rules: Sequence[str]) -> Any:
        """편집 계획을 만든다. ``rules``에 없는 파일의 규칙 요소는 XML에 둔다."""
        fn = self.deps.plan_edits
        if not _takes(fn, "leave"):
            return fn(self.survey, dict(accepted))
        return fn(self.survey, dict(accepted), leave=frozenset(self.files) - set(rules))

    # ---------------------------------------------------------------- 결과 기록
    def _rows(self, status: str) -> list[dict[str, Any]]:
        """파일마다 기록할 줄을 만든다. 이름은 survey가 본 것만 남긴다."""
        accepted = self.accepted if status == "applied" else {}
        try:
            plan = self.plan if status == "applied" and self.plan is not None else \
                self._plan(accepted, ())
            rows = [dict(r) for r in list(_get(plan, "rows", None) or [])]
        except Exception as e:  # noqa: BLE001 - 줄을 만들지 못하면 survey에서 만든다
            log.warning("bean definitions as Java: the rows were not planned (%s)", type(e).__name__)
            rows = []
        by_xml = {str(_get(r, "xml", "")): r for r in rows}
        out: list[dict[str, Any]] = []
        for path, f in self.files.items():
            row = by_xml.get(path) or {"xml": path, "app": str(_get(f, "app", "") or ""), "state": "unchanged",
                                       "why": str(_get(f, "why", "") or ""), "xml_state": "kept", "java": [],
                                       "beans_java": [], "beans_xml": [], "asks": 0}
            if path in self.why:
                # 규칙 요소만 옮긴 파일에서 맡겼던 빈이 남은 이유는 그 파일의 답을 쓰지 못한 이유다
                row = {**row, "beans_xml": [b if _get(b, "why") else {"name": _get(b, "name", ""),
                                                                    "why": self.why[path]}
                                            for b in list(_get(row, "beans_xml", None) or [])]}
            row = self._clean_row(row, f)
            row["asks"] = int(self.asks.get(path, 0))
            if status == "unconfirmed" and path in self.unknown:
                # 트리를 되돌리지 못했다. 이 파일이 지금 어떤 상태인지 말하지 않는다
                row.update({"state": "unchanged", "java": [], "beans_java": [], "by_rule": [],
                            "xml_state": XML_STATE_UNKNOWN, "why": "rollback-failed"})
                out.append(row)
                continue
            if row["state"] != "moved":
                row["java"], row["beans_java"], row["by_rule"] = [], [], []
                if status != "applied":
                    row["xml_state"] = "kept"             # 반영하지 않았으면 XML은 그대로다
                if path in self.why:
                    row["why"] = self.why[path]
            out.append(row)
        return out

    def _clean_row(self, row: Mapping[str, Any], f: Any) -> dict[str, Any]:
        """줄의 이름을 survey가 본 이름과 태그로 거른다. 거른 이름은 ``unnamed`` 개수로만 남긴다."""
        names: set[str] = set()
        tags: set[str] = set()
        for el in list(_get(f, "elements", None) or []):
            names |= {str(n) for n in list(_get(el, "names", None) or [])}
            tags.add(str(_get(el, "tag", "") or ""))
        dropped = 0
        java_names: list[str] = []
        for n in list(_get(row, "beans_java", None) or []):
            if str(n) in names and _NAME_RE.fullmatch(str(n)):
                java_names.append(str(n))
            else:
                dropped += 1
        xml_rows: list[dict[str, str]] = []
        for b in list(_get(row, "beans_xml", None) or []):
            n, why = str(_get(b, "name", "") or ""), str(_get(b, "why", "") or "")
            if (n in names or n in tags) and _NAME_RE.fullmatch(n) and re.fullmatch(r"[a-z][a-z\-]{0,40}", why):
                xml_rows.append({"name": n, "why": why})
            else:
                dropped += 1
        state = str(_get(row, "state", "") or "unchanged")
        xml_state = str(_get(row, "xml_state", "") or "kept")
        out = {"xml": str(_get(row, "xml", "") or ""), "app": str(_get(row, "app", "") or ""),
               "state": state if state in ("moved", "unchanged") else "unchanged",
               "why": str(_get(row, "why", "") or ""),
               "xml_state": xml_state if xml_state in ("deleted", "reduced", "kept", XML_STATE_UNKNOWN) else "kept",
               "java": [str(j) for j in list(_get(row, "java", None) or [])],
               "beans_java": java_names, "beans_xml": xml_rows,
               "by_rule": [str(t) for t in list(_get(row, "by_rule", None) or [])
                           if str(t) in tags and _NAME_RE.fullmatch(str(t))], "asks": 0}
        if dropped:
            out["unnamed"] = dropped
        return out

    def _finish(self, status: str, reason: str = "") -> None:
        """단계의 결과를 ``out``에 채운다. 어떻게 끝나든 마지막에 호출한다. 보고서와 기록 파일이 이 값을 읽는다.
        상태, 이유, LLM에 요청한 횟수, 빌드 횟수, XML 파일마다의 줄을 넣는다.
        ``applied``가 아니면 커밋과 빌드 결과를 비운다. 결과에 남은 변경이 없기 때문이다."""
        self.out.status, self.out.reason = status, reason
        self.out.head0 = self.head0
        self.out.asks, self.out.builds = self.asks_total, self.builds
        self.out.unresolved = int(_get(self.survey, "unresolved", 0) or 0) if self.survey is not None else 0
        if self.survey is not None:
            self.out.unresolved_locations, self.out.unresolved_unnamed = unresolved_record(
                self.out.unresolved, _get(self.survey, "unresolved_locations", None),
                _get(self.survey, "unresolved_times", None))
        if self.survey is not None:
            self.out.files = self._rows(status)
            try:
                self.out.counts = {str(k): int(v) for k, v in dict(self.deps.counts(self.out.files) or {}).items()}
            except Exception as e:  # noqa: BLE001 - 개수를 세지 못해도 줄은 남긴다
                log.warning("bean definitions as Java: the counts were not made (%s)", type(e).__name__)
                self.out.counts = {}
        if status != "applied":
            self.out.commit, self.out.results, self.out.removed_locations = "", [], []
            self.out.deleted_origins = {}

    # ---------------------------------------------------------------- 시작
    def run(self) -> None:
        """단계를 처음부터 끝까지 실행한다. 옮길 XML을 조사하고, 파일마다 LLM에 요청하고, 받은 답을 반영해 빌드한다.
        시작 커밋을 모르거나, 커밋하지 않은 변경이 있거나, LLM 클라이언트를 만들 수 없으면 ``skipped``로 끝낸다.
        이때 프로젝트는 건드리지 않는다.
        중간에 멈춰야 하면 ``_Abort``를 던진다. 호출하는 쪽이 받아서 시작 커밋으로 되돌린다."""
        head0 = self.ws.head()
        if not head0 or self.ws.is_dirty():
            self._finish("skipped", "tree-dirty")
            return
        try:
            self.llm = self.orch._bean_java_llm()
        except Exception as e:  # noqa: BLE001 - LLM 클라이언트를 만들지 못하면 묻지 않는다
            log.info("bean definitions as Java: no LLM client (%s)", type(e).__name__)
            self._finish("skipped", "no-llm")
            return
        self.head0 = head0
        pinned = self._pinned()
        if pinned:
            self.survey = self.deps.survey(self.root, list(self.apps), cfg=self.cfg, pinned=pinned)
        else:
            self.survey = self.deps.survey(self.root, list(self.apps), cfg=self.cfg)
        self.files = {str(_get(f, "path", "")): f for f in list(_get(self.survey, "files", None) or [])}
        self._ask_all()
        self._rounds()

    def _pinned(self) -> dict[str, set[str]]:
        """이번 실행의 앞 단계가 "XML에 남겼다"고 이미 알린 빈의 이름을 XML 경로별로 반환한다.
        이 빈은 Java로 옮기지 않는다. 옮기면 보고서가 앞에서 한 말과 결과가 달라진다.
        빈 dict는 그런 빈이 없거나 읽지 못했다는 뜻이다. 그때는 모든 빈을 옮길 대상으로 본다."""
        fn = getattr(self.orch, "_bean_java_pinned", None)
        if not callable(fn):
            return {}
        try:
            return {str(k): set(v) for k, v in dict(fn() or {}).items() if v}
        except Exception as e:  # noqa: BLE001 - 읽지 못하면 고정하지 않는다
            log.warning("bean definitions as Java: the kept beans were not read (%s)", type(e).__name__)
            return {}

    def _origins(self, edits: Sequence[Any]) -> None:
        """이 단계가 지우거나 줄일 XML이 올린 프로젝트의 어느 파일에서 왔는지 미리 읽어 ``self.origins``에 둔다.
        산출물 비교가 그 XML을 "빠진 파일"로 잘못 보지 않게 하는 데 쓴다. 지운 뒤에는 알 수 없어서 바꾸기 전에 읽는다.
        바꿀 XML이 없으면 아무것도 하지 않는다. 읽지 못하면 빈 dict로 두고, 결과에는 원래 파일이 빈 문자열로 남는다."""
        if self.origins is not None:
            return
        if not any(str(_get(e, "kind", "")) == "delete" or str(_get(e, "path", "")) in self.files for e in edits):
            return
        fn = getattr(self.orch, "_bean_java_origins", None)
        found: Any = None
        try:
            found = fn() if callable(fn) else None
        except Exception as e:  # noqa: BLE001 - 원래 파일을 모르면 산출물 비교가 전처럼 본다
            log.debug("bean definitions as Java: origins not read (%s)", type(e).__name__)
        self.origins = {str(k): str(v) for k, v in dict(found or {}).items()} if found is not None else {}

    # ---------------------------------------------------------------- 묻기
    def _ask_all(self) -> None:
        """옮길 수 있는 XML 파일마다 LLM에 요청한다. 받아들인 답은 ``accepted``에, 옮기지 않는 이유는 ``why``에 둔다."""
        for path, f in self.files.items():
            if str(_get(f, "why", "") or ""):
                continue                                  # survey가 묻지 않는다고 정한 파일
            ok, got = self._take(f)
            if ok:
                self.accepted[path] = got
            else:
                self.why[path] = got

    def _signatures(self, f: Any) -> str:
        """XML 파일의 빈이 쓰는 클래스들의 시그니처를 프롬프트에 넣을 텍스트로 반환한다. 파일마다 한 번만 만든다.
        보여 줄 클래스가 없거나 만들지 못하면 빈 문자열이고, 시그니처 없이 요청한다."""
        path = str(_get(f, "path", ""))
        if path not in self.sigs:
            try:
                dirs = list(self.orch._bean_java_source_dirs() or [])
                self.sigs[path] = str(self.deps.signatures_for(self.root, f, source_dirs=dirs) or "")
            except Exception as e:  # noqa: BLE001 - 시그니처가 없으면 XML만 보낸다
                log.debug("bean definitions as Java: signatures not read (%s)", type(e).__name__)
                self.sigs[path] = ""
        return self.sigs[path]

    def _take(self, f: Any, previous: Any = None, problems: Sequence[str] = ()) -> tuple[bool, Any]:
        """한 XML 파일을 남은 횟수 안에서 묻고 답을 검사한다. (받아들였는지, 답 또는 이유)를 반환한다."""
        path = str(_get(f, "path", ""))
        last = ""
        while self.asks.get(path, 0) < MAX_ASKS:
            stop = self.orch._tidy_stop_reason()
            if stop:
                self.ask_stop = self.ask_stop or stop
                return False, last or stop
            if not self.budget.llm_allowed():
                return False, last or "llm-budget"
            n = self.asks[path] = self.asks.get(path, 0) + 1
            self.asks_total += 1
            meta = {"run_id": getattr(self.ws, "run_id", ""),
                    "project": str(getattr(self.report, "project_name", "") or ""),
                    "phase": "verify", "step": "beanjava"}
            extra = {"written": self._written(path)} if _takes(self.deps.ask, "written") else {}
            ans = self.deps.ask(self.llm, self.cfg, f, self._signatures(f), metadata=meta, previous=previous,
                                problems=tuple(problems), **extra)
            status = str(_get(ans, "status", "") or "no-answer")
            if status == "not-sent":
                # 아무것도 보내지 않았다. 물은 것으로 세지 않는다
                self.asks[path] -= 1
                self.asks_total -= 1
                reason = str(_get(ans, "reason", "") or "")
                return False, last or _NOT_SENT_WHYS.get(reason, "unreadable")
            if status in ("no-answer", "llm-error"):
                self._journal_try(path, n, status)
                return False, status
            findings: list[Any] = []
            if status == "ok":
                findings = list(self._check(f, ans) or [])
                if not findings:
                    self._journal_try(path, n, "taken")
                    return True, ans
                self._journal_try(path, n, "refused", [str(_get(x, "code", "") or "") for x in findings])
                problems = tuple(str(p) for p in (self.deps.problems_text(findings) or ()))
            else:
                self._journal_try(path, n, "invalid")
                try:
                    found = list(self._check(f, ans) or [])
                    problems = tuple(str(p) for p in (self.deps.problems_text(found) or ())) if found else ()
                except Exception as e:  # noqa: BLE001 - 문장을 만들지 못하면 정한 문장으로 묻는다
                    log.debug("bean definitions as Java: format problems not made (%s)", type(e).__name__)
                    problems = ()
                problems = problems or (INVALID_PROBLEM,)
            previous = ans
            last = "answer-rejected"
        return False, last or "answer-rejected"

    def _written(self, path: str) -> tuple[str, ...]:
        """이번 단계에서 받아들인 다른 XML 파일의 답이 쓰는 Java 경로를 받아들인 순서대로 반환한다.
        되돌린 파일의 경로는 없다. 묻는 파일 자신의 앞 답은 넣지 않는다(고쳐 쓴 답이 같은 경로를 쓴다)."""
        out: list[str] = []
        for x, a in self.accepted.items():
            if x == path:
                continue
            for k in dict(_get(a, "files", None) or {}):
                k = str(k).replace("\\", "/")
                if k not in out:
                    out.append(k)
        return tuple(out)

    def _check(self, f: Any, ans: Any) -> Any:
        """답을 검사한다. 이번 단계에서 받아들인 다른 파일의 답이 쓰는 경로를 함께 넘긴다(``path-taken``)."""
        fn = self.deps.check_answer
        if not _takes(fn, "written"):
            return fn(self.survey, f, ans)
        return fn(self.survey, f, ans, written=self._written(str(_get(f, "path", ""))))

    def _journal_try(self, path: str, n: int, status: str, codes: Sequence[str] = ()) -> None:
        """LLM에 한 번 요청한 결과를 저널에 남긴다. 답의 내용은 넣지 않고 경로, 횟수, 상태, 문제 코드만 남긴다."""
        event: dict[str, Any] = {"event": "bean_java_try", "xml": path, "n": n, "status": status}
        if codes:
            event["findings"] = sorted({c for c in codes if re.fullmatch(r"[a-z][a-z\-]{0,40}", c)})
        self.ws.journal(event)

    # ---------------------------------------------------------------- 반영, 빌드, 책임
    def _nothing_reason(self) -> str:
        """반영할 것이 없을 때의 이유를 반환한다. 멈춤 이유, 아무것도 묻지 않음, 물었지만 받아들인 것 없음 순서다.
        규칙으로 옮길 요소도 없을 때만 부른다."""
        if self.ask_stop:
            return self.ask_stop
        return "nothing-accepted" if self.asks_total else "nothing-to-ask"

    def _stop(self) -> None:
        """중지 요청이 있거나 시간이 모자라면 ``_Abort``를 던져 단계를 끝낸다. 프로젝트를 바꾸기 전과 빌드 전에 호출한다."""
        stop = self.orch._tidy_stop_reason()
        if stop:
            raise _Abort(stop)

    def _rounds(self) -> None:
        """받아들인 답을 프로젝트에 반영하고 커밋한 뒤 빌드한다. 빌드가 통과하면 ``applied``로 끝낸다.
        빌드가 실패하면 오류를 일으킨 XML 파일을 찾아 되돌리고, 그 파일만 다시 요청하거나 빼고서 다시 빌드한다.
        중지 요청, 커밋 실패, 원인 XML을 모르는 오류, 빌드 횟수 상한 등으로 계속할 수 없으면 ``_Abort``로 모두 되돌린다.
        반영할 것이 남지 않으면 ``not-applied``다. 이미 빌드했다면 산출물도 되돌려야 하므로 ``_Abort``를 던진다."""
        while True:
            rules = self._rule_files()
            if not self.accepted and not rules:
                if self.builds:
                    raise _Abort("build-failed")          # 앞 빌드의 산출물이 디스크에 있으니 되돌림 경로로 끝낸다
                self._finish("not-applied", self._nothing_reason())
                return
            plan = self._plan(self.accepted, rules)
            edits = list(_get(plan, "edits", None) or [])
            if not edits:
                for xml in list(self.accepted):
                    self.why[xml] = "model-kept"           # 답이 맡긴 요소를 모두 XML에 남겼다
                self.accepted = {}
                if self.builds:
                    raise _Abort("build-failed")
                self._finish("not-applied", self._nothing_reason())
                return
            self._stop()
            self.plan = plan
            self._origins(edits)
            removed = self._apply(edits)
            try:
                sha = self.ws.commit(COMMIT_MESSAGE, paths=[str(_get(e, "path", "")) for e in edits])
            except Exception as e:  # noqa: BLE001 - 커밋하지 못하면 되돌린다
                log.warning("bean definitions as Java: commit failed (%s)", type(e).__name__)
                raise _Abort("commit-failed") from None
            if not sha or sha == self.head0 or self.ws.is_dirty():
                raise _Abort("commit-failed")
            self._stop()
            self.builds += 1
            try:
                ok, results = self.orch._bean_java_build(f"beanjava{self.builds}")
            except Exception as e:  # noqa: BLE001 - 빌드 자체가 실패하면 되돌린다
                log.warning("bean definitions as Java: the build failed to run (%s)", type(e).__name__)
                raise _Abort("build-failed") from None
            results = list(results or [])
            if ok:
                self.out.commit, self.out.results, self.out.removed_locations = sha, results, removed
                gone = [str(_get(e, "path", "")) for e in edits if str(_get(e, "kind", "")) == "delete"]
                self.out.deleted_origins = {x: (self.origins or {}).get(x, "") for x in gone}
                for x in [str(_get(e, "path", "")) for e in edits if str(_get(e, "kind", "")) == "write"]:
                    # 다른 경로로 복사된 XML은 내용으로 찾는다. 줄어든 파일은 찾지 못해 "빠진 파일"이 되므로 함께 넘긴다
                    origin = (self.origins or {}).get(x, "") if x in self.files else ""
                    if origin and origin != x:
                        self.out.deleted_origins[x] = origin
                self._finish("applied")
                return
            errors = [e for r in results if not _get(r, "ok", False) for e in list(_get(r, "errors", None) or [])]
            files = [_norm(_get(e, "file", ""), self.root) for e in errors]
            if not files or not all(files):
                raise _Abort("build-unclear")             # 파일이 없는 오류(플러그인, 의존성)는 단계가 만든 것이 아니다
            b = self.deps.blame(files, plan)
            unclear = bool(_get(b, "unclear", True))
            blamed = [str(x) for x in list(_get(b, "xml", None) or [])]
            if unclear or not blamed:
                raise _Abort("build-unclear")
            if self.builds >= MAX_BUILDS:
                raise _Abort("build-failed")
            if not self._settle():
                raise _Abort("rollback-failed")
            self._blamed(plan, blamed, errors)

    def _blamed(self, plan: Any, blamed: Sequence[str], errors: Sequence[Any]) -> None:
        """빌드 오류를 일으킨 XML 파일들을 처리한다.
        첫 빌드였고 요청할 횟수가 남았으면 컴파일 오류를 알려 주고 다시 요청한다.
        새 답을 받아들이면 다음 빌드에 쓴다. 아니면 그 파일을 빼고 XML 그대로 둔다."""
        owner = {str(k): str(v) for k, v in dict(_get(plan, "owner", None) or {}).items()}
        for xml in blamed:
            if xml not in self.accepted:
                self.taken_back.add(xml)               # 답 없이 규칙 요소만 옮긴 파일이다
                self.why[xml] = "build-blamed"
                continue
            f = self.files.get(xml)
            errors_of, rule_made = self._answer_errors(plan, errors)
            if f is not None and self.builds == 1 and self.asks.get(xml, 0) < MAX_ASKS and xml not in rule_made:
                mine = [j for j, x in owner.items() if x == xml]
                try:
                    problems = tuple(str(p) for p in (self.deps.compile_problems(errors_of, mine) or ()))
                except Exception as e:  # noqa: BLE001 - 문제 문장을 만들지 못하면 짧은 문장으로 묻는다
                    log.debug("bean definitions as Java: compile problems not made (%s)", type(e).__name__)
                    problems = ()
                ok, got = self._take(f, previous=self.accepted[xml],
                                     problems=problems or ("the generated class did not compile",))
                if ok:
                    self.accepted[xml] = got
                    continue
                why = got if got in ("no-answer", "llm-error", "answer-rejected") else "build-blamed"
            else:
                why = "build-blamed"
            del self.accepted[xml]
            self.taken_back.add(xml)
            self.why[xml] = why

    def _answer_errors(self, plan: Any, errors: Sequence[Any]) -> tuple[list[Any], set[str]]:
        """(LLM이 쓴 줄 번호로 바꾼 오류 목록, 규칙으로 넣은 줄이나 파일에서 오류가 난 XML 경로)를 반환한다.
        LLM은 규칙으로 넣은 줄을 모른다. 그 줄의 오류는 다시 물어도 고칠 수 없다."""
        inserted = dict(_get(plan, "inserted", None) or {})
        own = set(_get(plan, "rule_only", None) or ())
        owner = dict(_get(plan, "owner", None) or {})
        out: list[Any] = []
        rule_made: set[str] = set()
        for e in errors:
            path, line = _norm(_get(e, "file", ""), self.root), _get(e, "line")
            path = next((k for k in owner if path == k or path.endswith("/" + k)), path)
            before, n = inserted.get(path, (0, 0))
            if path in own or (n and isinstance(line, int) and before < line <= before + n):
                rule_made.add(str(owner.get(path, "")))
            elif n and isinstance(line, int) and line > before + n:
                e = {"file": path, "line": line - n, "message": _get(e, "message", "")}
            out.append(e)
        return out, rule_made

    def _apply(self, edits: Sequence[Any]) -> list[str]:
        """계획의 쓰기와 지우기를 결과 트리에 한다. 지운 ``@ImportResource`` 위치를 반환한다."""
        apps = set(self.apps)
        removed: list[str] = []
        self.applied_once = True
        self.touched |= set(self.accepted)
        self.touched |= {str(_get(e, "path", "") or "").replace("\\", "/") for e in edits} & set(self.files)
        try:
            for e in edits:
                rel = str(_get(e, "path", "") or "").replace("\\", "/")
                kind = str(_get(e, "kind", "") or "")
                p = self._safe(rel)
                if kind == "write":
                    data = _get(e, "data", b"")
                    data = data.encode("utf-8") if isinstance(data, str) else bytes(data or b"")
                    if rel in apps and p.is_file():
                        before = p.read_bytes().decode("utf-8", "replace")
                        after = data.decode("utf-8", "replace")
                        now = set(import_literals(after))
                        removed += [x for x in import_literals(before) if x not in now and x not in removed]
                    if not p.exists():
                        self.created.add(rel)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".beanjava-")
                    try:
                        with os.fdopen(fd, "wb") as fh:
                            fh.write(data)
                        os.replace(tmp, p)
                    finally:
                        if os.path.exists(tmp):
                            os.unlink(tmp)
                elif kind == "delete":
                    if p.is_file():
                        p.unlink()
                        self._drop_empty(p.parent)
                else:
                    raise ValueError("unknown edit kind")
        except _Abort:
            raise
        except Exception as e:  # noqa: BLE001 - 반영하다 실패하면 되돌린다
            log.warning("bean definitions as Java: apply failed (%s)", type(e).__name__)
            raise _Abort("apply-failed") from None
        return removed

    def _drop_empty(self, folder: Path) -> None:
        """지운 파일의 폴더가 비었으면 지운다. 결과 루트까지 올라가며 빈 폴더만 지운다. 실패해도 그대로 간다."""
        try:
            while folder != self.root and self.root in folder.parents and not folder.is_symlink() \
                    and folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
                folder = folder.parent
        except OSError as e:
            log.debug("bean definitions as Java: an empty folder was not removed (%s)", type(e).__name__)

    def _safe(self, rel: str) -> Path:
        """결과 트리 안의 경로를 반환한다. 절대 경로, ``..``, ``.git``, 링크를 지나는 경로는 거절한다."""
        parts = rel.split("/")
        if not rel or os.path.isabs(rel) or ".." in parts or parts[0] in (".git", ".sbmig") or "" in parts:
            raise _Abort("apply-failed")
        cur = self.root
        for part in parts:
            cur = cur / part
            if cur.is_symlink():
                raise _Abort("apply-failed")
        if cur.exists() and not cur.is_file():
            raise _Abort("apply-failed")
        return cur

    # ---------------------------------------------------------------- 되돌리기
    def _sweep(self) -> None:
        # git clean은 무시된 파일을 지우지 않는다. 단계가 만들고 커밋되지 않은 파일을 직접 지운다
        for rel in sorted(self.created):
            p = self.root / rel
            try:
                if p.is_file() or p.is_symlink():
                    p.unlink()
            except OSError as e:
                log.warning("bean definitions as Java: %s was not removed: %s", rel, type(e).__name__)

    def _clean_at_head0(self) -> bool:
        """프로젝트가 단계를 시작한 커밋 상태 그대로인지 확인한다. 단계가 만든 파일이 하나라도 남아 있으면 False다."""
        if self.ws.head() != self.head0 or self.ws.is_dirty():
            return False
        return not any((self.root / rel).exists() for rel in self.created)

    def _settle(self) -> bool:
        """트리를 ``head0``으로 되돌리고 깨끗한지 확인한다. 두 번 해도 안 되면 False를 반환한다."""
        for _ in (1, 2):
            try:
                if self._clean_at_head0():
                    self.created = set()
                    return True
                self.ws.revert_to(self.head0)
                self._sweep()
            except Exception as e:  # noqa: BLE001 - 한 번 더 확인한다
                log.error("bean definitions as Java: the tree could not be put back to %s: %s", self.head0[:12],
                          type(e).__name__)
        try:
            ok = self._clean_at_head0()
        except Exception:  # noqa: BLE001
            return False
        if ok:
            self.created = set()
        return ok

    def rollback(self, reason: str) -> None:
        """옮긴 것을 모두 되돌린다. 트리를 되돌리지 못하면 상태가 ``unconfirmed``다."""
        clean = bool(self.head0) and self._settle()
        # 아무것도 쓰기 전에 멈췄으면 그 이유를 남긴다. 쓴 뒤라면 되돌린 것이다
        why = reason if not self.applied_once and reason in ("stopped", "time-budget") else "rolled-back"
        for xml in list(self.accepted):
            self.why[xml] = why
        for xml in self._rule_files():
            self.why.setdefault(xml, why)              # 답을 쓰지 못한 이유가 이미 있으면 그대로 둔다
        if not clean:
            self.unknown = (set(self.touched) | set(self.accepted)) if self.applied_once else set()
            self.accepted = {}
            self._finish("unconfirmed", "rollback-failed")
            return
        self.accepted = {}
        self._finish("not-applied", reason)
        if self.builds and not self.orch._tidy_stop_reason():
            try:
                self.orch._bean_java_build("beanjava-base")   # 디스크의 산출물을 넘겨줄 트리의 것으로 맞춘다
            except Exception as e:  # noqa: BLE001 - 확인 빌드의 실패는 결과를 바꾸지 않는다
                log.warning("bean definitions as Java: the confirming build failed to run (%s)", type(e).__name__)


def run_bean_java(orch: Any, report: Any, apps: Sequence[str], *, deps: BeanJavaDeps | None = None) -> BeanJavaOutcome:
    """이번 실행이 만든 애플리케이션 클래스가 불러오는 XML의 빈 정의를 LLM으로 옮기고, 빌드가 통과하면 남긴다.
    예외를 던지지 않는다. 중간에 무엇이 실패하든 되돌림 경로로 끝낸다.

    Sequence and codes: docs/INTERFACES.md "v2.1z-dv" part 5. A KeyboardInterrupt / SystemExit is rolled back,
    then raised again. Missing package `sbmig.beanjava`: `skipped` / `no-module`."""
    out = BeanJavaOutcome()
    t0 = orch.clock()
    step: _Step | None = None
    try:
        try:
            used = deps if deps is not None else load_deps()
        except (ImportError, AttributeError) as e:
            log.warning("bean definitions as Java: the package is not there (%s)", type(e).__name__)
            out.status, out.reason = "skipped", "no-module"
            return out
        step = _Step(orch, report, apps, used, out)
        step.run()
    except _Abort as a:
        _safe_rollback(step, out, a.reason)
    except Exception as e:  # noqa: BLE001 - 어떤 예외도 실행 결과를 바꾸지 않게 되돌린다
        log.warning("bean definitions as Java failed: %s", type(e).__name__)
        _safe_rollback(step, out, "apply-failed")
    except BaseException:
        _safe_rollback(step, out, "stopped")
        raise
    finally:
        out.seconds = round(orch.clock() - t0, 3)
    return out


def _safe_rollback(step: _Step | None, out: BeanJavaOutcome, reason: str) -> None:
    """단계가 중간에 멈췄을 때 바꾼 것을 되돌리고 결과를 남긴다. 예외를 던지지 않는다.
    - 프로젝트를 건드리기 전에 멈췄으면 ``skipped``
    - 시작 커밋으로 되돌렸으면 ``not-applied``
    - 되돌리지 못했으면 ``unconfirmed``. 결과 프로젝트가 시작 커밋과 같다고 확인하지 못했다는 뜻이다"""
    if step is None or not step.head0:
        # 트리를 건드리기 전에 끝났다
        if step is not None:
            try:
                step._finish("skipped", reason)
                return
            except Exception:  # noqa: BLE001
                pass
        out.status, out.reason = "skipped", reason
        return
    try:
        step.rollback(reason)
    except Exception as e:  # noqa: BLE001 - 되돌리기 자체가 실패하면 확인되지 않은 트리로 본다
        log.error("bean definitions as Java: the roll-back failed (%s)", type(e).__name__)
        try:
            ok = bool(step.head0) and step.ws.head() == step.head0 and not step.ws.is_dirty()
        except Exception:  # noqa: BLE001
            ok = False
        try:
            step._finish("not-applied" if ok else "unconfirmed", reason if ok else "rollback-failed")
        except Exception:  # noqa: BLE001
            out.status, out.reason = ("not-applied", reason) if ok else ("unconfirmed", "rollback-failed")
