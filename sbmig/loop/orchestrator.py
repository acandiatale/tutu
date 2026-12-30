"""프로젝트 하나의 이관을 처음부터 끝까지 실행하는 모듈.
변환, 재구성, 구조 검토, 검증 빌드를 차례로 실행한다. 빌드가 실패하면 수정 루프로 고치고, 끝에 보고서를 남긴다.

``Orchestrator.run`` is called by the CLI, the web UI, the fleet and ``sbmig.api.migrate``. A failure, a
blocked case, a used-up budget or an internal error still gets the final ``mvn clean package`` attempt and a
report. A run stops early (``aborted:*``, exit 3) only when no build can work, such as Maven missing or the
company parent not found. Ant projects are refused at intake unless ``intake.ant_to_maven: true``, which
synthesizes a pom.xml and goes on.

Flow `full`: intake -> analyze -> plan -> phases -> verify -> report. Flow `remediation`: intake (no project
edits) -> `sbmig.remediations.chain.run_only` -> report (no KB). `loop.engine` graph and inline run the same
`step_*` methods inside the same `_run_guard`, so the reports are equal.

Phases: transform (every OpenRewrite recipe in ONE run, `transform.rewrite`; `transform.compile` only with
`plan.compile_after_rewrite`) -> restructure (every pom correction it reports is an entry with status
`pom-verify`) -> structure review (`StepKind.REVIEW`: critical findings fixed by edits, committed `review: …`;
warnings become `note` entries; a fixed critical issue is an entry resolved by `review`, its script stored
under KB case `review|structure`) -> verify `mvn clean package` (only NEW errors are added; pom-verify entries
are verified) -> on failure the fix loop (`loop.phases.verify`, <= 50 rounds) and the final build again ->
finalize (`end_of_run`, `errors.jsonl` / `errors.md`, `report.error_entries`, `kb.record_run`). Every log line
carries its stage (`sbmig.core.stage`).

A phase is green only on BUILD SUCCESS; the final build runs whenever `loop.always_final_verify` is set.
Blocked clusters live in one run-wide `BlockedRegistry` shared by every phase and are listed in the report's
"Blocked" section (docs/ERROR-HANDLING.md).
"""
from __future__ import annotations

import importlib
import json
import logging
import os
import posixpath
import re
import shutil
import time
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterator, Optional

from sbmig.analyze.framework import fix_loop_key, no_fix_loop_followup, no_fix_loop_note, reduced_parent_reason
from sbmig.build.log_parser import BUILD_EXTENSION_RE
from sbmig.core.config import Config
from sbmig.core.models import (FLOW_FULL, FLOW_REMEDIATION, FRAMEWORK_MODE_CONVERT, FRAMEWORK_MODE_REDUCED,
                               FRAMEWORK_MODE_UPGRADE, GAV,
                               RUN_FLOWS, BlockedItem, BuildError, BuildResult, CaseType, DecisionKind, ErrorKind,
                               IterationRecord, LibraryCompletion, LLMUsage, MigrationPlan, PackagingCheck, Phase,
                               PhaseResult, PlanStep, ProjectProfile, RunReport, StepKind, asked_model_name,
                               merge_model_names, real_model_name, served_beside, utcnow)
from sbmig.core.stage import stage
from sbmig.core.workspace import Workspace, logs_dir
from sbmig.triage.blocked import TRANSFER_CAUSE_PATTERN

from .blocked_registry import BlockedRegistry, default_locator
from .budget import LoopBudget
from .callee import takes_keyword
from .components import LazyFixer, LazyScriptRunner, MissingComponentError, NullKnowledgeBase, lazy_attr
from . import framework_floor_step, jar_cleanup_step, webxml_javax
from .convert import parse_framework_mode
from .entries import REVIEW_L2, CaseScripts, RunErrors
from .fixloop import NOTES_LOGGED, BuildFixLoop, _restore_build_byproducts, _status_paths, refine_build
from .notes import (answer_notes, fallback_guide, log_major_upgrades, note_line, operator_changes, pom_changed,
                    try_notes)

log = logging.getLogger("sbmig.loop")

# 레시피 id를 찾지 못하면 설정이나 코드 오류다. 빌드로는 고칠 수 없으니 그 단계를 중단한다
_MISSING_RECIPE_RE = re.compile(r"(?i)(recipe(?:s|\(s\))? (?:were )?not found|could not find recipe|no recipe(?:s)? (?:found|named)|"
                                r"unknown recipe|recipe\s+\S+\s+(?:does not exist|not found))")
_PARENT_UNRESOLVABLE_RE = re.compile(r"(?i)non-resolvable parent|parent pom|failed to read artifact descriptor")
# 레시피 실행 방식(RewriteResult.rung)을 인수인계 줄에 쓸 말. 첫 방식(forked)이 아니면 뒤 단계에서 성공한 것이다
# 실행 방식의 이름은 `sbmig/rewrite/runner.py`가 정한다
REWRITE_RUNG_WORDS = {
    "forked": "the forked run",
    "tolerant": "compile errors tolerated",
    "skipped": "a failing plugin skipped",
    "nofork": "runNoFork",
    "nofork-stubs": "runNoFork with the project's own modules staged",
}
_BUILD_EXT_IN_TEXT_RE = BUILD_EXTENSION_RE          # 로그 파서와 같은 정규식을 쓴다
# 사전 점검에서 `mvn -v` 출력의 Java 버전을 읽고, JAVA_HOME 문제로 Maven이 시작하지 못한 경우를 가려낸다
_JAVA_VERSION_RE = re.compile(r"(?i)java version:?\s*\"?(?P<v>[0-9][0-9._+-]*)")
_JAVA_RUNTIME_RE = re.compile(r"(?i)runtime:\s*(?P<home>[^,;]+)")
_JAVA_HOME_PROBLEM_RE = re.compile(r"(?i)JAVA_HOME|UnsupportedClassVersionError|Unable to locate a Java Runtime|"
                                   r"java: (?:command )?not found|'java' is not recognized|no java runtime")
# 의존성을 받지 못한 원인이 프로젝트가 아니라 저장소나 네트워크인지 마무리에서 가려낸다. 플릿은 이 값을 보고 멈춘다
# 수정 루프가 repository_unreachable로 차단하는 전송 실패 문구(TRANSFER_CAUSE_PATTERN)도 포함한다
_INFRA_REPO_RE = re.compile(r"(?i)" + TRANSFER_CAUSE_PATTERN + r"|could not transfer|failed to transfer|connection refused|connection reset|timed out|"
                            r"unknown ?host|no route to host|pkix path building failed|"
                            r"(?:status code|return code is):?\s*(?:401|403|5\d\d)\b|"
                            r"was cached in the local repository")
# 멈춤 요청으로 수정 루프를 일찍 끝낸 실행의 중단 사유. 최종 빌드는 실행했으니 STOP_REQUEST_REASON과는 다르다
STOP_LOOP_REASON = ("stopped by user (stop.request) — the fix loop was left early; the last build shows the tree as it "
                    "was left")
# 부모 pom도 의존성 트리도 읽지 못해서 사내 프레임워크인지 알 수 없을 때의 플래그와 인수인계 문장
FRAMEWORK_UNCHECKED_FLAG = "framework-unchecked"
FRAMEWORK_UNCHECKED_LINE = ("framework check could not run (the parent pom and the dependency tree could not be read): if "
                            "this project uses the in-house framework it must not be migrated in full — confirm before "
                            "using the result")


def _framework_undecided(use: Any) -> bool:
    """사내 프레임워크 검사가 아무것도 찾지 못했고, 부모 pom도 의존성 트리도 읽지 못했으면 True를 반환한다.

    True when nothing was found and both deciding sources are in `unchecked` (`parent: …` and `transitive: …`); a
    transitive lookup switched off or not made (dry run, custom runner) is not "could not be read"."""
    unchecked = [str(u) for u in getattr(use, "unchecked", None) or []]
    return not getattr(use, "found", False) and any(u.startswith("parent:") for u in unchecked) \
        and any(u.startswith("transitive:") for u in unchecked)


# 디스크가 가득 차면 infra:disk 플래그를 붙인다. 플릿은 다음 프로젝트까지 실패시키지 않고 멈춘다
# "디스크 공간이 부족"은 한국어 Windows의 문구다
_INFRA_DISK_RE = re.compile(r"(?i)no space left on device|not enough space on the disk|disk quota exceeded|"
                            r"디스크 공간이 부족|ENOSPC")
_DEFAULT_MODE = {StepKind.MSA_POM: "msa_pom", StepKind.RESTRUCTURE: "layout"}
# 사내 프레임워크 프로젝트에서 재구성 없이 JSP 이름 변경만 실행하는 단계의 모드
JSP_JAKARTA_MODE = "jsp_jakarta"
FRAMEWORK_UPGRADE_MODE = "framework_upgrade"        # 레시피 다음에 프레임워크를 올리는 변환 단계(transform.framework_upgrade)
REDUCED_SCOPE = "jdk-jakarta"
# 구조를 유지하는 실행에서 접수가 만든 임시 루트 pom을 지웠을 때의 플래그와 인수인계 줄(docs/INTERFACES.md "v2.1z-co")
# 빌드 뒤 버전 정리의 커밋 메시지. 지운 커밋, 높은 버전을 되돌린 커밋, 모두 되돌린 커밋이다
TIDY_COMMIT = "tidy: versions the parent chain manages"
TIDY_PARTIAL_COMMIT = "tidy: newer versions put back"
TIDY_OLDER_COMMIT = "tidy: older versions put back"
TIDY_REVERT_COMMIT = "tidy: versions put back"
# 관리 버전과 견준 관계. 빌드가 깨지면 앞의 묶음부터 되돌린다
TIDY_ALL = ("same", "older", "newer", "unknown")
TIDY_FIRST_BACK = frozenset({"newer", "unknown"})
TIDY_SECOND_BACK = frozenset({"newer", "unknown", "older"})
# 빌드가 깨진 뒤 pom을 되돌리지 못했을 때의 플래그와 인수인계 문장
FLAG_TIDY_UNCONFIRMED = "version-tidy-unconfirmed"
# 계획이 버전을 찾지 못해 레시피 세트를 뺐다는 메모(sbmig.plan.planner). 그 아티팩트가 있어야 고칠 흔적은 LLM에 묻지 않는다
UNRESOLVED_NOTE_RE = re.compile(r"(?:recipe sets? (?P<sets>[\w ,/.-]{1,200}?) )?left out: (?P<ga>[\w.-]+:[\w.-]+) "
                                r"(?:not found|did not answer|could not be resolved)")
FLAG_COMPLETION_UNCONFIRMED = "library-completion-unconfirmed"
# 프레임워크를 쓰던 클래스를 옮겨 쓴 결과를 되돌리지 못했을 때의 플래그(sbmig.loop.convert와 같은 값)
FLAG_PORT_UNCONFIRMED = "convert-port-unconfirmed"
# XML 빈 정의를 Java 설정으로 옮긴 결과를 되돌리지 못했을 때의 플래그(sbmig.loop.beanjava_step과 같은 값)
FLAG_BEAN_JAVA_UNCONFIRMED = "bean-java-unconfirmed"
# 옮겨 쓰기를 하지 않은 이유 가운데 기록을 남기지 않는 것
PORT_NO_TRACE = frozenset({"off", "flow", "dry-run", "not-converted", "nothing-left"})
# 옮겨 쓰기 단계 앞의 검사가 반환하는 이유 전체. 기록을 남기지 않는 것도 포함한다
PORT_GATE_REASONS = ("off", "flow", "dry-run", "not-converted", "nothing-left", "stopped", "build-not-passed",
                     "no-view", "no-llm", "time-budget")
COMPLETION_UNCONFIRMED_IGNORED_LINE = (
    "end-of-life library completion: {files} could not be put back after a failed try: the project's ignore rules "
    "hide {them} and sbmig keeps no copy of ignored files above the shield's limits, so {files} still {hold} what "
    "the try wrote and no build confirmed the delivered tree; compare {them} with the original upload before using "
    "the result")
COMPLETION_UNCONFIRMED_LINE = ("end-of-life library completion: {files} could not be put back after a failed try, so no "
                               "build confirmed the delivered tree; take {them} from commit {sha} (the tree of the last "
                               "passed build) before using the result")
UNCONFIRMED_LINE = ("version tidy: {poms} could not be put back after a failed rebuild, so no build confirmed the "
                    "delivered tree; take {them} from commit {sha} (the tree of the last passed build) before using "
                    "the result")


def _reach_all(modules_of: dict[str, list[str]], start: str) -> list[str]:
    """``start`` pom에서 ``<modules>``(프로필 포함)로 닿는 모든 pom 경로를 반환한다. 시작 pom도 들어간다."""
    seen: list[str] = []
    todo = [start]
    while todo:
        cur = todo.pop()
        if cur in seen:
            continue
        seen.append(cur)
        todo.extend(modules_of.get(cur, []))
    return sorted(seen)


class _TidyUnconfirmed(Exception):
    """버전 정리가 pom을 되돌리지 못했을 때 쓰는 내부 예외. 되돌리지 못한 pom 목록을 담는다."""

    def __init__(self, bad: list[str], why: str):
        super().__init__(", ".join(bad))
        self.bad, self.why = list(bad), why


def _module_entry(pom: Path, by_module: dict[str, Any]) -> Optional[dict]:
    """pom의 g:a로 캡처의 모듈 항목을 찾아 반환한다. 찾지 못하면 None이다. 예외를 던지지 않는다.

    The planner's lookup rule: the effective g:a (own groupId, else the parent's), else the one entry with the
    same artifactId."""
    try:
        from lxml import etree
        root = etree.fromstring(pom.read_bytes(), etree.XMLParser(recover=True, resolve_entities=False,
                                                                  no_network=True, remove_comments=True))
    except Exception:  # noqa: BLE001 - 읽지 못하면 찾지 못한 것으로 본다
        return None
    if root is None:
        return None

    def text(el: Any, name: str) -> str:
        for c in (el if el is not None else []):
            if isinstance(c.tag, str) and etree.QName(c).localname == name:
                return (c.text or "").strip()
        return ""

    parent = next((c for c in root if isinstance(c.tag, str) and etree.QName(c).localname == "parent"), None)
    aid = text(root, "artifactId")
    gid = text(root, "groupId") or text(parent, "groupId")
    mod = by_module.get(f"{gid}:{aid}")
    if mod is None and aid:
        hits = [v for k, v in by_module.items() if k.split(":")[-1] == aid]
        mod = hits[0] if len(hits) == 1 else None
    return mod if isinstance(mod, dict) else None


def _relation(managed: str, written: str) -> str:
    """적힌 버전이 관리 버전에 비해 같은지, 낮은지, 높은지(same, older, newer)를 반환한다. 비교할 수 없으면 unknown이다."""
    if managed and managed == written:
        return "same"
    try:
        from sbmig.build.repo_versions import parse_version
        a, b = parse_version(managed), parse_version(written)
        return "same" if a == b else "older" if a > b else "newer"
    except Exception:  # noqa: BLE001 - 비교할 수 없는 버전
        return "unknown"


def _write_atomic(path: Path, data: bytes) -> None:
    """파일을 같은 폴더의 임시 파일에 쓰고 바꿔 끼운다. 읽기 전용 파일도 바꾼다. 실패하면 OSError를 던진다.

    The mode of an existing file is kept. The temporary file is removed when anything fails."""
    import stat as _stat
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".sbmig-tidy-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if path.exists():
            os.chmod(tmp, _stat.S_IMODE(os.stat(path).st_mode))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
FLAG_AGGREGATOR_REMOVED = "aggregator-removed"
ROOT_POM_REMOVED_LINE = ("no pom.xml at the project root: sbmig used a temporary root pom listing {module} for this "
                         "run and removed it again; the result keeps the project's own structure, build it from "
                         "{module} as before")
# 정규화로 모듈 밖 폴더의 파일을 모듈로 옮긴 실행은 위 두 줄의 이 부분을 아래 말로 바꿔 쓴다
ROOT_KEEPS_STRUCTURE = "the result keeps the project's own structure"
ROOT_KEEPS_MODULES = "the result keeps the project's own modules"
# 임시 루트 pom이 프로필 안에서만 나열된 모듈도 나열했을 때 지운 뒤의 인수인계 줄
ROOT_POM_REMOVED_PROFILES_LINE = (
    "no pom.xml at the project root: sbmig used a temporary root pom listing {module} and the modules listed only "
    "inside profiles ({dirs}) for this run, then removed it and put those profile lists back as they were; the result "
    "keeps the project's own structure, build it from {module} as before, with the profile or profiles that list "
    "those modules ({ids})")
# 결과에 남은 루트 pom이 나열한 모듈을 다른 pom의 꺼진 프로필도 나열할 때의 인수인계 줄. pom마다 한 줄
PROFILE_TWICE_LINE = (
    "the root pom.xml lists {dirs}, which {pom} lists only inside profiles ({ids}): build from the project root "
    "without those profiles, or from {module} with one of them as before; a build from the root with one of those "
    "profiles lists the modules twice and Maven stops (duplicated in the reactor)")
# 그 프로필 가운데 기본으로 켜지는 프로필이 있으면 위 줄 끝에 붙인다
PROFILE_TWICE_DEFAULT = ("; profile {ids} is active by default, so a plain build from the root lists them twice too: "
                         "build from {module} as before, or remove them from the root pom.xml")
# 프로필의 모듈 목록을 치울 수 없어 예전처럼 읽은 실행의 인수인계 줄
PROFILE_NOT_SET_ASIDE_LINE = ("the modules listed only inside profiles were not followed ({why}): the tree is read as "
                              "before this was possible, and a pom only a profile lists is treated as a pom nothing "
                              "lists")
# 치워 둔 프로필의 모듈 목록을 되돌리지 못한 실행의 첫 인수인계 줄과 플래그
PROFILE_NOT_RESTORED_LINE = ("sbmig set the <modules> of profiles aside for this run and could not put them back in "
                             "{poms}: put the element recorded in logs/profile-modules.json back into each profile "
                             "before you build")
FLAG_PROFILE_NOT_RESTORED = "profile-modules-not-restored"
# 생성한 루트 pom이 남을 때 프로필의 모듈 목록을 되돌리지 않고 뺀 pom마다 남기는 인수인계 줄
PROFILE_LISTS_MOVED_LINE = (
    "sbmig took the <modules> lists out of the profiles ({ids}) of {pom}, because Maven stops when a module is listed "
    "twice (duplicated in the reactor): the root pom.xml lists {dirs} from now on; build from the project root; a "
    "build from {module} with one of those profiles no longer reaches them")
# 최종 루트 pom이 그 목록의 모듈을 하나도 나열하지 않을 때
PROFILE_LISTS_MOVED_NO_ROOT_LINE = (
    "sbmig took the <modules> lists out of the profiles ({ids}) of {pom}, because Maven stops when a module is listed "
    "twice (duplicated in the reactor); a build from {module} with one of those profiles no longer reaches them")
# 그 목록의 모듈 가운데 이제 어느 pom도 나열하지 않는 모듈이 있으면 위 줄 끝에 붙인다
PROFILE_LISTS_MOVED_NOWHERE = "; no pom lists {nowhere} now: add what must be built to the root pom.xml"
# 어느 pom도 나열하지 않게 된 모듈이 이미 빌드한 pom과 좌표가 같을 때, 그 모듈마다 위 줄 대신 붙인다
PROFILE_LISTS_MOVED_SAME = (
    "; {dir} has the same coordinates as {other}, and a build can hold only one of them: this run built and checked "
    "{other} only; {dir} was not built, so nothing says that it builds after the migration; no profile chooses {dir} "
    "any more, and it can be listed only in place of {other} in {lister}, never next to it")
# 계획 단계를 하나도 시작하지 않고 끝난 실행이 목록을 되돌린 이유(저널)
ENDED_BEFORE_PLAN = "the run ended before its first plan step"
DRY_RUN_ENDING = "a dry run applies nothing"
# 프로젝트를 바꾸기 전에 끝나 임시 루트 pom을 지우고 목록을 되돌린 실행의 접수 줄
ROOT_POM_REMOVED_EARLY_LINE = (
    "no pom.xml at the project root: sbmig generated a temporary root pom listing {modules} and set the module "
    "lists of profiles aside; {why}, so the root pom was removed{end}")
ROOT_POM_REMOVED_EARLY_BACK = " and those lists were put back as they were"
EARLY_ENDED = "the run ended before it changed the project"
EARLY_DRY_RUN = "a dry run applies nothing"
GENERATED_ROOT_PREFIX = "no aggregator pom: sbmig generated pom.xml ("
PROFILE_MODULES_RECORD = "profile-modules.json"
# 생성한 루트 pom에 넣지 않은 pom. 좌표가 이미 나열한 pom과 같은 pom이다
PROFILE_SKIPPED_LINE = "poms left out of the generated root ({poms}): {why}; they were not built in this run"


def generated_root_line(path: str, plan: Any) -> str:
    """루트 pom이 없는 프로젝트에 sbmig가 루트 pom을 만들어 넣었다고 알리는 인수인계 줄을 만든다.
    만든 이유, 묶은 모듈, 묶지 않고 뺀 pom을 한 줄에 쓴다."""
    msg = (f"no aggregator pom: sbmig generated {path} ({plan.artifact_id}, modules {', '.join(plan.modules)}) — "
           f"{plan.reason}")
    # 프로필 목록을 치우는 계획에서는 끝의 줄이 끝에 참인 것을 말한다. 이 줄은 맺음 문장을 쓰지 않는다
    if not getattr(plan, "set_aside", None):
        msg += "; the as-is build of each module stays as it was"
    if plan.excluded and "left out" not in plan.reason:
        msg += f"; not linked to them and left out: {', '.join(plan.excluded)}"
    return msg
LEFT_OUT_LINE = ("poms left out of the generated root ({poms}): no aggregator lists them and no module depends on "
                 "them — if they belong to the application, add them to the <modules> of {module}/pom.xml (or the "
                 "generated root pom.xml) and run sbmig again; they were not migrated")
# 어느 <modules>에도 없지만 부모 pom이 애플리케이션 안에 있어 함께 바꾸고 빌드한 pom의 인수인계 줄
PARENT_LINKED_LINE = ("poms no <modules> lists whose parent is in the application ({pairs}): they were changed and "
                      "built together with it — if one of them is no longer used, remove its folder and run sbmig again")
# 루트 pom.xml이 있는 프로젝트에서 그 pom이 모듈로 이어지지 않는 pom의 인수인계 줄. 부모가 바뀐 pom이 있으면 뒷말을 붙인다
UNLISTED_LINE = ("poms the root pom.xml does not list ({poms}): no <modules> entry leads to them, so they and the "
                 "modules they list were not changed and not built in this run — if they belong to the application, "
                 "add them to the <modules> of pom.xml and run sbmig again")
UNLISTED_PARENT_TAIL = "; a pom that inherits from a pom this run changed will not build as it is"
NAMED_POMS_CAP = 5                        # 인수인계 한 줄에 이름을 적는 pom 수. 나머지는 개수만 적는다


def capped_names(names: list[str], cap: int = NAMED_POMS_CAP) -> str:
    """이름을 ``cap``개까지 쉼표로 잇고 나머지는 ``and N more``로 줄인다. 인수인계 줄이 길어지지 않게 한다."""
    more = len(names) - cap
    return ", ".join(names[:cap]) + (f" and {more} more" if more > 0 else "")


ROOT_MODULES_CHANGED = "the root pom's module list was changed during the run"
# 실행 중에 모듈 목록이 바뀌어 남긴 임시 루트 pom의 인수인계 줄
ROOT_POM_CHANGED_LINE = "the generated root pom.xml was changed during the run and now lists {modules}: it stays in the result"
LEFT_OUT_AFTER_REMOVAL_LINE = ("poms left out of the run ({poms}): no aggregator lists them and no module depends on "
                               "them — if they belong to the application, add them to the <modules> of "
                               "{module}/pom.xml and run sbmig again; they were not migrated")
COMPILE_GOAL = "clean compile"            # transform.compile에서 재구성 전에 한 번 컴파일할 때의 goal


def step_stage(step: PlanStep) -> str:
    """계획 단계의 로그 태그를 반환한다. 로그 줄마다 ``[rewrite]``처럼 붙는다.

    One of rewrite / compile / restructure / review / build / fix."""
    k = step.kind
    if k == StepKind.OPENREWRITE:
        return "rewrite"
    if k == StepKind.BUILD:
        return "build" if step.phase == Phase.VERIFY else "compile"
    if k in (StepKind.RESTRUCTURE, StepKind.MSA_POM):
        # JSP 이름 변경 단계는 jakarta 변환의 일부이므로 rewrite 태그를 붙인다
        return "rewrite" if step.params.get("mode") == JSP_JAKARTA_MODE else "restructure"
    if k == StepKind.REVIEW:
        return "review"
    return "fix" if k == StepKind.BUILD_FIX_LOOP else step.phase.value
# 선택 아티팩트 버전 올리기는 실패해도 후속 조치로만 남기고 재구성을 계속한다
NON_FATAL_RESTRUCTURE_MODES = frozenset({"optional_bump"})


def _first_sentence(text: str, limit: int = 160) -> str:
    """LLM 분석의 첫 문장을 ``limit``자까지 잘라서 반환한다. 인수인계 메모에 쓴다."""
    t = " ".join((text or "").split())
    m = re.match(r"(.+?[.!?])(\s|$)", t)
    t = m.group(1) if m else t
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


class _TargetWorkspace:
    """작업 공간 하나를 그 안의 폴더 하나가 루트인 것처럼 보여 주는 클래스. 루트 pom이 없는 서비스를 캡처할 때 쓴다.

    Everything but `root` (the service folder) is the real workspace's: logs, journal, run dir."""

    def __init__(self, ws: Workspace, target: str):
        self._ws = ws
        self.root = ws.root / target

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ws, name)


class _AsisTerminated(BaseException):
    """변환 전 빌드 구간에서 SIGTERM을 받았을 때 그 구간만 빠져나오려고 던지는 내부 예외 클래스."""


class _AsisSigterm:
    """변환 전 빌드 구간에서 받은 SIGTERM을 ``_AsisTerminated``로 바꾸는 클래스. 끝나면 이전 처리기를 되돌린다.
    메인 스레드가 아니면 아무것도 하지 않는다.

    The caller removes the copy, then delivers SIGTERM again to the restored handler. Only the first signal raises;
    a second one inside the window is ignored so it cannot break the clean-up."""

    def __init__(self) -> None:
        self.previous: Any = None
        self.installed = False
        self.fired = False

    def __enter__(self) -> _AsisSigterm:
        import signal
        import threading
        if threading.current_thread() is not threading.main_thread() or not hasattr(signal, "SIGTERM"):
            return self

        def _raise(signum, frame):
            if self.fired:
                return
            self.fired = True
            raise _AsisTerminated()
        try:
            self.previous = signal.signal(signal.SIGTERM, _raise)
            self.installed = True
        except (ValueError, OSError):
            self.installed = False
        return self

    def __exit__(self, *exc: Any) -> None:
        if self.installed:
            import signal
            try:
                signal.signal(signal.SIGTERM, self.previous if self.previous is not None else signal.SIG_DFL)
            except (ValueError, OSError):
                pass
            self.installed = False


class _RunAborted(Exception):
    """실행을 멈출 때 던지는 내부 예외 클래스. 남은 단계와 검증 빌드는 건너뛰지만 보고서는 남긴다.
    Maven이 없거나 parent를 찾을 수 없을 때처럼, 빌드해도 같은 이유로 실패할 때만 쓴다."""


def parse_renames(out: str) -> dict[str, str]:
    """git diff 출력에서 이름이 바뀐 파일만 골라 {이전 경로: 새 경로}로 반환한다.
    입력은 ``git diff --name-status -M -z`` 출력이다. 재구성으로 옮겨진 파일도 차단 목록이 알아보게 하는 데 쓴다.

    Only `R<score>` entries count; `C` (copy) entries are skipped with their two paths."""
    toks = out.split("\0")
    moves: dict[str, str] = {}
    i = 0
    while i < len(toks):
        st = toks[i].strip()
        if not st:
            i += 1
            continue
        if st[0] in "RC" and i + 2 < len(toks):          # 이름 변경과 복사는 뒤에 경로가 두 개 온다
            if st[0] == "R" and toks[i + 1] and toks[i + 2]:
                moves[toks[i + 1]] = toks[i + 2]
            i += 3
        else:
            i += 2
    return moves


def _aborted(flags: list[str]) -> bool:
    return any(f == "aborted" or f.startswith("aborted:") for f in flags)


_PHASE_ORDER = [Phase.INTAKE, Phase.ANALYZE, Phase.PLAN, Phase.TRANSFORM, Phase.JDK21, Phase.SPRING,
                Phase.RESTRUCTURE, Phase.VERIFY, Phase.REPORT]
STOP_AFTER_PHASES = tuple(p for p in _PHASE_ORDER if p != Phase.REPORT)


def parse_stop_after(value: Any) -> Phase | None:
    """``--stop-after`` 값을 단계로 바꾼다. 대소문자를 무시하고 ``report`` 앞 단계만 받는다.
    None이나 빈 문자열이면 끝까지 실행하도록 None을 반환한다.
    잘못된 값이면 ValueError를 던진다.

    Shared by the CLI, the web UI and `sbmig.api.migrate`. The ValueError names the accepted values."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    text = value.value if isinstance(value, Phase) else str(value).strip().lower()
    try:
        phase = Phase(text)
    except ValueError:
        phase = None
    if phase is None or phase not in STOP_AFTER_PHASES:
        raise ValueError(f"stop_after must be one of: {', '.join(p.value for p in STOP_AFTER_PHASES)}")
    return phase


def parse_flow(value: Any) -> str:
    """실행 방식 값(``--flow``)을 ``RUN_FLOWS`` 중 하나로 바꾼다. 대소문자와 앞뒤 공백은 무시한다.
    None이나 빈 문자열이면 ``full``을 반환한다. 모르는 값이면 ValueError를 던진다."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return FLOW_FULL
    text = str(value).strip().lower()
    if text not in RUN_FLOWS:
        raise ValueError(f"flow must be one of: {', '.join(RUN_FLOWS)}")
    return text


def check_flow(flow: Any, stop_after: Phase | None = None, dry_run: bool = False) -> str:
    """실행 방식과 다른 옵션을 함께 쓸 수 있는지 검사하고, 정리한 실행 방식을 반환한다.
    ``remediation``에는 이관 단계가 없다. ``stop_after``나 ``dry_run``과 함께 쓰면 ValueError를 던진다."""
    f = parse_flow(flow)
    if f == FLOW_REMEDIATION and stop_after is not None:
        raise ValueError("--stop-after cannot be combined with --flow remediation (the remediation flow runs no "
                         "migration phases)")
    if f == FLOW_REMEDIATION and dry_run:
        raise ValueError("--dry-run cannot be combined with --flow remediation (the remediation builds and scans the "
                         "project; it has no dry-run mode)")
    return f


class _BudgetedLLM:
    """호출할 때마다 실행 예산(``LoopBudget``)에서 1회를 차감하는 LLM 클라이언트 래퍼 클래스.
    구조 검토도 수정 루프와 같은 예산을 쓰게 하는 데 쓴다. 모델별 사용량은 ``sink``에 모아 보고서 비용 표에 쓴다."""

    def __init__(self, inner: Any, budget: LoopBudget, sink: Optional[dict[str, LLMUsage]] = None,
                 default_model: Optional[str] = None):
        self._inner, self._budget, self._sink = inner, budget, sink
        self._default_model = default_model

    def complete(self, *args: Any, **kwargs: Any) -> Any:
        """LLM을 한 번 호출하고 모델별 토큰 사용량을 모은다.
        예산은 호출 전에 차감한다. 그래서 실패한 호출도 1회로 센다."""
        self._budget.charge_llm(1)
        res = self._inner.complete(*args, **kwargs)
        if self._sink is not None:
            # 이름은 요청한 모델이고, 응답이 알려 준 모델은 served로 남긴다
            model = asked_model_name(getattr(res, "model", ""), kwargs.get("model"), getattr(self._inner, "model", ""),
                                     self._default_model)
            u = LLMUsage(model=model, calls=1, input_tokens=int(getattr(res, "input_tokens", 0) or 0),
                         output_tokens=int(getattr(res, "output_tokens", 0) or 0),
                         served=served_beside(model, list(getattr(res, "served_models", None) or [])))
            self._sink[model] = self._sink.get(model, LLMUsage(model=model)).add(u)
        return res

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


STRAY_POM_TAIL = ("treated as a stray copy (an IDE output / backup folder): not built, not migrated, left where it is; "
                  "delete it from the source, or give it its own coordinates and list it in <modules> if it is a real module")


def ant_refusal_detail(build_file: str, flow: str = FLOW_FULL) -> str:
    """Ant 프로젝트를 거부한 기술적 이유를 한 줄로 만든다. 어느 build.xml을 봤고 왜 변환하지 않는지 담는다.
    후속 조치의 둘째 줄과 저널 ``build_tool.detail``에 쓴다.
    사람에게 보이는 거부 문구는 ``intake.ant_message``다."""
    why = ("the remediation flow builds the project as uploaded and needs a Maven project" if flow == FLOW_REMEDIATION
           else "the Ant → Maven conversion is switched off (intake.ant_to_maven: false)")
    return f"Ant build file {build_file} found and no pom.xml: {why}"


def stray_pom_followup(st: Any) -> str:
    """다른 모듈을 통째로 복사해 둔 폴더 하나에 대한 인수인계 문장을 만든다.
    이 문장은 ``sbmig/report/i18n.py``의 ``PATTERNS``가 한국어로 바꾼다. 문장을 고치면 그쪽도 고친다."""
    return f"pom copy ignored: {st.why()} — {STRAY_POM_TAIL}"



def outside_build_guard(inner: Callable[[Any, str, list[str]], str | None] | None = None
                        ) -> Callable[[Any, str, list[str]], str | None]:
    """수정 루프의 ``edit_guard``로 쓰는 검사 함수를 만든다. 이관한 빌드 밖에 남겨 둔 파일을 바꾼 시도를 거부한다.
    ``inner``가 있으면 이 검사를 통과한 뒤 그 검사도 실행한다.

    The rule reads `Workspace.is_outside_build`, the restructure's record (docs/INTERFACES.md "v2.1z-ct")."""
    def guard(ws: Any, pre: str, touched: list[str]) -> str | None:
        outside = getattr(ws, "is_outside_build", None)
        hit = sorted(t for t in touched if callable(outside) and outside(t))
        if hit:
            return ("files kept outside the migrated build must not change: " + ", ".join(hit[:5])
                    + (f" (+{len(hit) - 5})" if len(hit) > 5 else ""))
        return inner(ws, pre, touched) if inner is not None else None
    return guard

# 업그레이드가 만든 내장 Tomcat 보완 파일의 종류(UpgradeInfo.safeguards의 kind)
SAFEGUARD_KINDS = ("keep-open", "jsp-mapping", "context-xml")


class Orchestrator:
    """프로젝트 하나의 이관을 실행하는 클래스. ``step_*`` 단계를 차례로 실행하고 마지막에 반드시 보고서를 남긴다.
    분석기, Maven, fixer, KB, LLM 같은 협력 객체는 처음 쓸 때 만든다.
    실행 전체가 함께 쓰는 객체는 ``budget``, ``blocked``(차단 목록), ``errors``(오류 목록), ``loop``(수정 루프)다."""
    def __init__(self, cfg: Config, ws: Workspace, *, analyzer: Optional[Callable] = None,
                 planner: Optional[Callable] = None,
                 restructurer: Any = None, rewrite_runner: Any = None, build_runner: Any = None,
                 triager: Any = None, fixer: Any = None, kb: Any = None, llm: Any = None,
                 report_writer: Optional[Callable] = None, clock: Callable[[], float] = time.monotonic,
                 locator: Any = None, effective_capture: Optional[Callable] = None,
                 javax_inventory: Any = None, script_runner: Any = None, reviewer: Any = None,
                 error_list: Optional[Callable[..., Any]] = None, edit_applier: Optional[Callable[..., Any]] = None,
                 source: Any = None, remediation_components: Any = None, tree_reader: Any = None,
                 asis_packager: Optional[Callable[..., Any]] = None):
        """오케스트레이터를 만든다. 협력 객체는 모두 주입할 수 있고, None이면 실제 구현을 처음 쓸 때 만든다.
        ``build_runner``를 직접 주면 실제 Maven이 아닌 것으로 본다.
        그때는 mvn을 실행하는 classpath 분석과 effective pom 캡처를 끈다.

        `script_runner`: ScriptRunnerLike (None = `sbmig.script.ScriptRunner(cfg)`). `reviewer`: a
        StructureReviewerLike or a factory `fn(cfg, llm, runner, kb)` (None =
        `sbmig.review.StructureReviewer`). `error_list`: `fn(ws, cfg, project)` -> the run's error list (None
        = `sbmig.errors.entries.ErrorList. for_workspace`). `edit_applier`: `fn(ws, edits, *, cfg,
        errors=None) -> ScriptRunResult` for the LLM's direct edits (`errors` only when the signature takes
        it; None = `sbmig.script.apply_edits`). Flow `remediation`: `source` = the uploaded ZIP or directory
        (None = read from the `intake` journal line), `remediation_components` = the remediation's
        `Components` (None = the real ones). `asis_packager`: `fn(copy_root, timeout_s, defines) -> (ok, line, maven_text)`
        that packages the copy of the project for the packaging check (None = Maven through `MavenRunner`
        when Maven is real; with an injected build runner and no packager the check is skipped)."""
        self.cfg = cfg
        self.ws = ws
        self.clock = clock
        self._analyzer = analyzer
        self._planner = planner
        self._script_runner = script_runner
        self._reviewer = reviewer
        self._error_list_factory = error_list
        self._edit_applier = edit_applier
        self._restructurer = restructurer
        self._rewrite_runner = rewrite_runner
        self._build_runner = build_runner
        self._triager = triager
        self._fixer = fixer
        self._kb = kb
        self._llm = llm
        self._report_writer = report_writer
        self.budget = LoopBudget.from_config(cfg, clock=clock)
        self.report: Optional[RunReport] = None
        self.profile: Optional[ProjectProfile] = None
        self.plan: Optional[MigrationPlan] = None
        self.loop: Optional[BuildFixLoop] = None
        self.errors = RunErrors(None)               # 실행의 오류 목록(errors.jsonl). step_plan에서 정한다
        self._change_base = ""                      # 자동 변환 직후 커밋. 보고서의 코드 수정 내역이 여기서 시작한다
        self._verify_results: list[BuildResult] = []
        self._rewrite_failures: list[tuple[str, list[str], str]] = []   # 실패한 변환 단계, 레시피 세트, 원인
        self._review_usage: dict[str, LLMUsage] = {}       # 구조 검토의 모델별 LLM 사용량
        self._completion_attempts: list[Any] = []          # 지원 종료 라이브러리 마무리의 시도. LLM 사용량에만 센다
        self._port_usage: dict[str, LLMUsage] = {}         # 프레임워크 클래스 옮겨 쓰기의 모델별 LLM 사용량
        self._port_unconfirmed = False
        self._bean_java_usage: dict[str, LLMUsage] = {}    # XML 빈 정의를 Java 설정으로 옮기는 단계의 모델별 LLM 사용량
        self._bean_java_unconfirmed = False
        self._bean_java_apps: list[str] = []               # 이번 실행이 만든 애플리케이션 클래스 후보(Java 파일 경로)
        self._bean_java_accounted: dict[str, list[str]] = {}   # 옮기고 지운 XML의 원래 파일 -> 만든 Java 파일
        self._bean_java_conv_pins: dict[str, set[str]] = {}    # 전환이 원본 그대로 옮겼다고 알린 빈(XML 경로 -> 이름)
        self._convert_rules: Any = None                    # 전환에 쓴 규칙. 옮겨 쓰기 단계가 다시 쓴다
        self._convert_options: Any = None                  # 전환에 쓴 ConvertOptions
        self._convert_strays: Optional[tuple[str, ...]] = None  # 전환이 읽지 않을 모듈 복사본 폴더. 아직 안 찾았으면 None
        self._convert_view: Optional[Path] = None          # 남겨 둔 as-is 사본 폴더(convert/asis)
        self._review_commit_pre: str | None = None          # 구조 검토 커밋 직전의 HEAD
        self._review_guide_source = ""                     # 구조 검토 안내를 쓴 쪽, "llm" 또는 "sbmig"
        self._restructure_results: list[Any] = []          # 이번 실행의 RestructureResult 목록, 구조 검토의 입력
        self._restructure_modes: list[Optional[str]] = []  # 결과마다의 모드(layout, boot_pom, msa_pom)
        self._restructure_notes: list[str] = []
        self._phase_failed = False
        self._dry_run = False
        self._pending_notes: list[str] = []
        # 차단 목록은 실행 전체에 하나만 둔다. 어느 루프에서 차단한 오류든 다른 루프와 마무리 단계가 함께 본다
        self.blocked = BlockedRegistry()
        # 직접 준 빌드 실행기는 실제 Maven이 아니다. mvn을 띄우는 기능은 끄고, 켜려면 locator / effective_capture를 준다
        self._real_maven = build_runner is None
        self._locator = locator
        self._effective_capture = effective_capture
        # report.javax_api_inventory용 함수. None이면 실제 Maven일 때만 실제 구현을 쓰고, False면 끈다
        self._javax_inventory = javax_inventory
        # 라이브러리 마무리가 "아무도 쓰지 않는 관리 항목"을 판단할 때 Maven이 실제로 가져오는지 묻는 함수(테스트용 주입)
        self._tree_reader = tree_reader
        # 변환 전 산출물을 만들려고 복사본을 빌드하는 함수(테스트용 주입). None이면 실제 Maven일 때만 Maven을 쓴다
        self._asis_packager = asis_packager
        self._packaging: Optional[PackagingCheck] = None        # 접수에서 정한 산출물 비교 기록. 비교는 마무리에서 한다
        self._packaging_asis: Optional[dict[str, Any]] = None   # 변환 전 산출물 목록(asis-artifacts.json의 내용)
        # build.asis_java_home을 사전 점검에서 쓸 수 있다고 본 JDK(asis_jdk.AsisJdk). 쓸 수 없거나 설정이 없으면 None이다
        self._asis_jdk: Any = None
        self._jdk_tools_removed: list[Any] = []          # 접수가 pom에서 지운 JDK tools.jar 선언(jdk_tools_jar.Removed)
        self._asis_listing_home: Optional[str] = None   # 변환 전 목록을 만든 JDK 폴더. 이관 JDK로 만들었으면 None이다
        self._asis_last_text = ""                        # 마지막 원래 빌드가 돌려준 Maven 출력(실패면 끝부분)
        self._asis_last_log: Optional[str] = None        # 마지막 원래 빌드의 로그 파일. 주입한 빌드에는 없다
        self._migration_java_major = 0                   # 사전 점검의 mvn -v가 보인 이관 JDK 메이저. 모르면 0이다
        self._asis_setting = ""                          # build.asis_java_home: usable, unusable, 설정 없음은 빈 값
        self._build_marks: dict[str, tuple[float, bool]] = {}   # 빌드 대상 폴더마다 마지막 최종 빌드의 시작 시각과 결과
        self._normalization: Any = None        # 모듈 밖 폴더를 모듈로 옮긴 결과(LayoutNormalization). 한 실행에 한 번만 한다
        self._pre_analyze: Optional[RunReport] = None   # 첫 분석 직전의 보고서. 정규화 뒤 다시 분석할 때 되돌린다
        self._running = False
        self.abort_reason: str | None = None   # 이번 실행에서 처음 `_abort`한 사유
        self._run_steps: list[PlanStep] = []   # step_plan이 덧붙인 verify.build까지 포함한 실행 단계
        self._verify_done: list[str] = []      # 최종 빌드 결과가 나온 verify 단계 id
        self._parse_problem_files: set[str] = set()   # 변환되지 않은 파일로 이미 알린 소스 파일
        self._unreadable_left_out: list[str] = []      # 읽지 못했고 이번 실행에 들지 않아 접수가 이름을 남긴 pom
        self._flow = FLOW_FULL                 # 현재 실행 방식(full 또는 remediation). _run_guard가 정한다
        self._framework_mode = ""              # 사내 프레임워크 처리 방법(reduced, convert, upgrade). _run_guard가 정한다
        self._framework_mode_chosen = False    # 이번 실행이 처리 방법을 직접 골랐는지. _run_guard가 정한다
        self._convert_names_from = ""          # 전환 이름을 가져온 곳(root pom, top pom <경로>, top poms <경로들>, convert.package_root)
        self._convert_pom_only: list[str] = []  # 전환이 이름을 고를 때 pom만 있어 뺀 최상위 pom
        self._convert_candidates = 0           # 이름은 프레임워크 파일 같지만 읽지 못한 파일 수
        self._upgrade_pending: Any = None      # 접수에서 정한 프레임워크 업그레이드(sbmig.loop.upgrade.PendingUpgrade)
        self._generated_root: Optional[dict[str, Any]] = None   # 접수가 이번 실행에서 만든 루트 pom의 경로, 모듈, 인수인계 줄
        self._root_removed = ""                # 마무리 전에 지운 임시 루트 pom이 나열하던 모듈 폴더. 지우지 않았으면 빈 값이다
        self._root_removal_checked = False     # 임시 루트 pom을 지울지 이미 판단했는지
        self._source = source                 # remediation 실행의 입력 ZIP이나 폴더. None이면 저널의 intake 줄에서 읽는다
        self._remediation_components = remediation_components

    # ------------------------------------------------------------------ 협력 객체(처음 쓸 때 생성)
    @property
    def analyzer(self) -> Callable:
        """분석기(``sbmig.analyze.analyze_project``)를 반환한다. 처음 쓸 때 import한다."""
        if self._analyzer is None:
            self._analyzer = lazy_attr("sbmig.analyze", "analyze_project", "A (analyze)")
        return self._analyzer

    @property
    def planner(self) -> Callable:
        """계획기(``sbmig.plan.build_plan``)를 반환한다. 처음 쓸 때 import한다."""
        if self._planner is None:
            self._planner = lazy_attr("sbmig.plan", "build_plan", "A (plan)")
        return self._planner

    @property
    def script_runner(self) -> Any:
        """수정 루프와 구조 검토가 함께 쓰는 스크립트 실행기(``sbmig.script``)를 반환한다. 처음 쓸 때 만든다."""
        if self._script_runner is None:
            self._script_runner = LazyScriptRunner(
                lambda: lazy_attr("sbmig.script", "ScriptRunner", "S (script)")(self.cfg))
        return self._script_runner

    @property
    def restructurer(self) -> Any:
        """프로젝트를 회사 레이아웃으로 바꾸는 재구성 객체를 반환한다(``sbmig.restructure.Restructurer``)."""
        if self._restructurer is None:
            self._restructurer = lazy_attr("sbmig.restructure", "Restructurer", "B (restructure)")()
        return self._restructurer

    @property
    def rewrite_runner(self) -> Any:
        """OpenRewrite 실행기를 반환한다(``sbmig.rewrite.OpenRewriteRunner``)."""
        if self._rewrite_runner is None:
            cls = lazy_attr("sbmig.rewrite", "OpenRewriteRunner", "C (rewrite)")
            self._rewrite_runner = cls(self.ws, self.cfg, self.kb)
        return self._rewrite_runner

    @property
    def build_runner(self) -> Any:
        """Maven 실행기(``sbmig.build.MavenRunner``)를 반환한다."""
        if self._build_runner is None:
            self._build_runner = lazy_attr("sbmig.build", "MavenRunner", "C (build)")(self.ws, self.cfg)
        return self._build_runner

    @property
    def triager(self) -> Any:
        """트리아지 객체(``sbmig.triage.Triager``)를 반환한다.
        빌드 오류를 케이스로 묶고, 어느 단계에서 처리할지와 차단 정책을 정한다."""
        if self._triager is None:
            from sbmig.triage import Triager
            self._triager = Triager(self.cfg)
        return self._triager

    @property
    def kb(self) -> Any:
        """파일 KB(``sbmig.kb.FileKnowledgeBase``)를 반환한다.
        import할 수 없으면 경고를 남기고 ``NullKnowledgeBase``를 쓴다.
        그때도 실행은 계속되고, 저장된 스크립트만 재사용하지 않는다."""
        if self._kb is None:
            try:
                self._kb = lazy_attr("sbmig.kb", "FileKnowledgeBase", "F (kb)")(self.cfg)
            except MissingComponentError as e:
                log.warning("%s — running without a knowledge base", e)
                self.ws.journal({"event": "warning", "message": str(e)})
                self._kb = NullKnowledgeBase()
        return self._kb

    def llm_client(self) -> Any:
        """LLM 클라이언트(``sbmig.fix.make_llm_client``)를 반환한다. API 키는 환경 변수에서만 읽는다."""
        if self._llm is None:
            self._llm = lazy_attr("sbmig.fix", "make_llm_client", "D (fix)")(self.cfg)
        return self._llm

    @property
    def fixer(self) -> Any:
        """수정 스크립트를 만드는 fixer를 반환한다. 실제 객체는 첫 요청 때 만든다(``LazyFixer``).
        ``fix.plugin``이 있으면 사내 코딩 에이전트 플러그인을 쓴다. 없으면 ``sbmig.fix.LLMFixer``다.

        Plugin = tier 2 (`resolve_fixer_plugin`, docs/ADAPTERS.md); it may run without an sbmig LLM client."""
        if self._fixer is None:
            def make() -> Any:
                spec = getattr(getattr(self.cfg, "fix", None), "plugin", None)
                if spec:
                    try:
                        llm = self.llm_client()
                    except Exception as e:                 # 사내 에이전트는 우리 LLM이 없어도 동작할 수 있다
                        log.info("fix.plugin %s: no sbmig LLM client (%s)", spec, e)
                        llm = None
                    resolve = lazy_attr("sbmig.llm", "resolve_fixer_plugin", "A (llm adapters)")
                    try:
                        fx = resolve(self.cfg, llm)
                    except Exception as e:
                        self.ws.journal({"event": "fixer", "plugin": spec, "error": f"{type(e).__name__}: {e}"})
                        raise
                    self.ws.journal({"event": "fixer", "plugin": spec})
                    return fx
                cls = lazy_attr("sbmig.fix", "LLMFixer", "D (fix)")
                return cls(self.cfg, self.llm_client())
            self._fixer = LazyFixer(make)
        return self._fixer

    # ------------------------------------------------------------------ 실행
    def run(self, stop_after: Phase | None = None, dry_run: bool = False, flow: str = FLOW_FULL,
            framework_mode: str | None = None) -> RunReport:
        """이관을 한 번 실행하고 보고서를 반환한다. 엔진은 ``loop.engine``의 ``graph``(기본)나 ``inline``이다.
        ``flow="remediation"``이면 접수 -> 취약점 조치 -> 보고서 순서로 실행한다.
        ``stop_after``나 ``dry_run``과 함께 쓰면 ValueError를 던진다.
        ``framework_mode``는 사내 프레임워크 프로젝트의 처리 방법이다. None이면 ``framework.mode``를 쓰고,
        모르는 값이면 ValueError를 던진다.

        Both engines call the same `step_*` methods inside the same `_run_guard` (abort / missing-component /
        internal-error handling + `_finalize`), so reports, journals and exit codes are identical apart from
        the graph's additive ``graph_node`` journal events. Graph = `sbmig.graph.run_graph`, inline =
        `_run`."""
        flow = check_flow(flow, stop_after, dry_run)
        self.check_framework_mode(framework_mode)          # 모르는 값은 실행 전에 ValueError
        with self._run_guard(dry_run, flow=flow, framework_mode=framework_mode) as report:
            if self.refused_at_intake(report):
                pass                                # 접수에서 거절한 작업 공간은 아무 단계도 실행하지 않는다
            elif self.engine == "graph":
                from sbmig.graph import run_graph
                run_graph(self, stop_after=stop_after, dry_run=dry_run, flow=flow)
            elif flow == FLOW_REMEDIATION:
                self._run_remediation_flow(report)
            else:
                self._run(report, stop_after, dry_run)
        return report

    @property
    def flow(self) -> str:
        """현재 또는 마지막 실행의 실행 방식(``full``, ``remediation``)을 반환한다."""
        return self._flow

    @property
    def framework_mode(self) -> str:
        """현재 또는 마지막 실행의 사내 프레임워크 처리 방법(``reduced``, ``convert``, ``upgrade``)을 반환한다.
        remediation 실행은 이 값을 쓰지 않아서 빈 문자열이다."""
        return self._framework_mode

    def check_framework_mode(self, value: Any = None) -> str:
        """처리 방법 값을 검사하고 정리한 값을 반환한다. None이나 빈 값이면 ``framework.mode``를 쓴다.
        모르는 값이면 ValueError를 던진다."""
        default = getattr(getattr(self.cfg, "framework", None), "mode", None)
        return parse_framework_mode(value, default)

    @property
    def engine(self) -> str:
        """``loop.engine`` 값(graph, inline)을 반환한다. 비어 있으면 inline이다."""
        return getattr(getattr(self.cfg, "loop", None), "engine", "inline") or "inline"

    @property
    def running(self) -> bool:
        """``_run_guard``가 열려 있는지 반환한다. 실행 중이면 ``self.report``가 그 실행의 보고서다."""
        return self._running

    @contextmanager
    def _run_guard(self, dry_run: bool = False, flow: str = FLOW_FULL,
                   framework_mode: str | None = None) -> Iterator[RunReport]:
        """새 RunReport로 실행을 시작하고, 무슨 일이 있어도 보고서를 남기고 끝낸다.
        - ``_RunAborted``는 조용히 끝낸다
        - 필요한 패키지가 없거나 다른 예외가 나면 중단으로 기록하고 최종 빌드를 시도한다
        - 어떤 경우에도 ``_finalize``(보고서, KB 기록, 산출물)를 실행한다

        Used by `run()` for both engines and by `sbmig.graph.run_graph` / `stream_graph` when called directly.
        A second guard while one is open raises RuntimeError. `framework_mode` None or blank = not chosen:
        `framework.mode`, except that a `convert` default while the conversion is not available
        (`convert_available`), or an `upgrade` default while the upgrade is not available (`upgrade_available`),
        runs as `reduced` (journal `framework_mode` with `fallback`); a chosen value stands.
        An unknown value raises ValueError before the guard opens. Flow `remediation` ignores it (`""`)."""
        if self._running:
            raise RuntimeError("Orchestrator run already in progress")
        mode = self.check_framework_mode(framework_mode)
        chosen = framework_mode is not None and bool(str(framework_mode).strip())
        fallback = ""
        if not chosen and mode == FRAMEWORK_MODE_CONVERT and not self.convert_available():
            # 서버 기본값이 convert인데 전환을 쓸 수 없으면, 고르지 않은 실행은 reduced로 실행한다
            mode = FRAMEWORK_MODE_REDUCED
            fallback = ("framework.mode is convert but the conversion is not available (convert.enabled or the "
                        "framework name): this run, which chose no way, runs as reduced")
        elif not chosen and mode == FRAMEWORK_MODE_UPGRADE and not self.upgrade_available():
            # 서버 기본값이 upgrade인데 업그레이드를 쓸 수 없으면, 고르지 않은 실행은 reduced로 실행한다
            mode = FRAMEWORK_MODE_REDUCED
            fallback = (f"framework.mode is upgrade but the framework upgrade is not available "
                        f"({self._upgrade_unavailable_cause()}): this run, which chose no way, runs as reduced")
        self._running = True
        from sbmig.build.target_boot import begin_run, end_run
        boot_run = begin_run()                      # 목표 Boot 답은 이 실행 안에서 한 번만 정한다
        self._dry_run = dry_run
        self._flow = parse_flow(flow)
        self._framework_mode = mode if self._flow == FLOW_FULL else ""
        self._framework_mode_chosen = chosen
        self._convert_names_from = ""
        self._convert_pom_only = []
        self._convert_candidates = 0
        self.abort_reason = None
        # 같은 객체로 두 번 실행해도 앞 실행의 결과가 보이지 않도록 실행별 상태를 비운다
        self._verify_results = []
        self._rewrite_failures = []
        self._verify_done = []
        self._parse_problem_files = set()
        self._unreadable_left_out = []
        self._run_steps = []
        self._review_usage = {}
        self._completion_attempts = []
        self._completion_unconfirmed = False
        self._llm_exhausted_before_completion = False
        self._port_usage = {}
        self._port_unconfirmed = False
        self._bean_java_usage = {}
        self._bean_java_unconfirmed = False
        self._bean_java_apps = []
        self._bean_java_accounted = {}
        self._bean_java_conv_pins = {}
        self._convert_rules = self._convert_options = None
        self._convert_strays = None
        self._convert_view = None
        self._packaging = None
        self._packaging_asis = None
        self._normalization = None
        self._pre_analyze = None
        framework_floor_step.reset(self)
        self._build_marks = {}
        self._restructure_results = []
        self._restructure_modes = []
        self._restructure_notes = []
        self._mvn_java_problem = self._jdk_problem = ""
        self._after_abort = False
        self._phase_failed = False
        self._pending_notes = []
        self.loop = None
        self.errors = RunErrors(None)
        self._change_base = ""
        self._upgrade_pending = None
        self._upgrade_not_planned = ""
        self._webxml_left = None
        self._generated_root = None
        self._root_removed = ""
        self._root_removal_checked = False
        self._unlisted_noted = False              # 루트 pom이 나열하지 않은 pom을 저널에 남겼는지
        self._javax_prefetched = False
        self._javax_prefetch = None
        self._tidy_unconfirmed = False            # 빌드 뒤 버전 정리가 pom을 되돌리지 못했는지
        self._jars_unconfirmed = False            # jar 정리가 지운 파일을 되돌리지 못했는지
        self._removed_jar_paths: set[str] = set()   # jar 정리가 지운 파일의 경로(지금 트리와 올린 프로젝트)
        self._recipes_missing = ""                # 레시피가 돌지 않은 이유. 업그레이드 단계가 본다
        self._recipes_applied: list[str] = []       # 성공한 OpenRewrite 실행이 적용한 레시피 id. 건너뜀 문장이 쓴다
        t0 = self.clock()
        report = RunReport(run_id=self.ws.run_id, project_name=self.ws.root.name, case_type=CaseType.UNKNOWN,
                           started_at=utcnow())
        self.report = report
        if dry_run:
            report.flags.append("dry-run")
        if self._flow == FLOW_REMEDIATION:
            # 웹 화면이 단계 표시를 고를 수 있도록 첫 저널 줄에 실행 방식을 남긴다
            report.flow = self._flow
            self.ws.journal({"event": "flow", "flow": self._flow})
            # 분석 단계가 없으면 이름이 작업 폴더 이름으로 남는다. 웹에서 입력한 프로젝트명을 보고서 제목에 쓴다
            report.project_name = self._web_project_name() or report.project_name
        else:
            report.framework_mode = self._framework_mode
            ev: dict[str, Any] = {"event": "framework_mode", "framework_mode": self._framework_mode, "chosen": chosen}
            if fallback:
                ev["fallback"] = fallback
                which = "upgrade" if "is upgrade" in fallback else "convert"
                cause = self._upgrade_unavailable_cause() if which == "upgrade" else "convert.enabled 또는 프레임워크 이름"
                log.info("접수: 처리 방법 기본값 %s를 쓸 수 없어 reduced로 실행 (%s)", which, cause)
            self.ws.journal(ev)
        try:
            yield report
        except _RunAborted:
            pass
        except MissingComponentError as e:
            log.error("%s", e)
            self._abort(report, f"missing component: {e}")
            with stage("build"):
                self._final_build_after_abort(report)
        except Exception as e:  # 버그가 있어도 보고서는 남긴다
            log.exception("run failed")
            self._abort(report, f"internal error: {type(e).__name__}: {e}")
            with stage("build"):
                self._final_build_after_abort(report)
        finally:
            try:
                self._running = False
                report.timings_s["total"] = round(self.clock() - t0, 3)
                with stage("report"):
                    self._finalize(report)
                if not dry_run:
                    self._run_hook("teardown", report)             # 보고서를 쓴 뒤 결과와 상관없이 실행한다
            finally:
                end_run(boot_run)

    def _run_hook(self, which: str, report: RunReport) -> bool:
        """``build.setup_command``나 ``build.teardown_command``를 셸 없이 한 번 실행한다.
        setup이 실패하면 빌드할 수 없으니 실행을 중단하고 False를 반환한다.
        teardown 실패는 경고만 남긴다. 명령이 비어 있으면 True를 반환한다.

        Environment adds SBMIG_RUN_ID / SBMIG_RUN_DIR / SBMIG_PROJECT_DIR; timeout `build.hook_timeout_s`
        (600). Journal `build_hook`."""
        b = getattr(self.cfg, "build", None)
        cmd = list(getattr(b, f"{which}_command", None) or [])
        if not cmd:
            return True
        import subprocess
        env = {**os.environ, "SBMIG_RUN_ID": str(self.ws.run_id), "SBMIG_RUN_DIR": str(self.ws.run_dir),
               "SBMIG_PROJECT_DIR": str(self.ws.root)}
        timeout = float(getattr(b, "hook_timeout_s", 600) or 600)
        t0 = self.clock()
        log.info("build %s hook: %s", which, " ".join(cmd))
        try:
            res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout, check=False)
            rc, tail = res.returncode, (res.stdout + res.stderr)[-800:]
        except (OSError, subprocess.TimeoutExpired) as e:
            rc, tail = -1, f"{type(e).__name__}: {e}"
        seconds = round(self.clock() - t0, 1)
        try:
            self.ws.journal({"event": "build_hook", "hook": which, "rc": rc, "seconds": seconds,
                             "command": cmd[0] if cmd else ""})
        except Exception:  # noqa: BLE001 - 저널 문제로 실행 결과가 바뀌지 않게 한다
            pass
        if rc == 0:
            log.info("build %s hook ok (%.1fs)", which, seconds)
            return True
        if which == "setup":
            self._abort(report, f"build.setup_command failed (rc={rc}): {tail.strip()[-300:]}")
            return False
        log.warning("build %s hook failed (rc=%s): %s", which, rc, tail.strip()[-300:])
        return True

    def _verify_steps(self) -> list[PlanStep]:
        """이 실행의 최종 빌드 단계 목록을 반환한다. 루트 aggregator가 없는 MSA는 서비스마다 하나씩이다.
        계획에 빌드 단계가 없어도 ``loop.always_final_verify``가 켜져 있으면 ``verify.build`` 하나를 반환한다.
        임시 루트 pom을 지운 뒤에는 루트를 빌드하던 단계의 대상이 그 pom이 나열하던 모듈 폴더다.

        The synthesized `verify.build` matches what `step_plan` appends. After `_remove_generated_root` the
        steps are copies with `target` = the module dir (same ids), so the chained remediation
        (`sbmig.graph.engine.migration_build_targets`) builds where the delivered tree has its pom
        (docs/INTERFACES.md "v2.1z-co"). docs/INTERFACES.md "v2.1z-em": when the removed root also listed modules only profiles
        list (`_generated_root["profile_modules"]`), a step that built the root becomes one copy per folder of the
        whole generated list (`modules`: the top pom first, then the profile modules), same id, `target` = that
        folder: the top pom alone, without a profile, builds none of them. Copies share the id, so
        `_verify_missing` / `_verify_done` see them as one step (all done or all missing)."""
        steps = list(self._run_steps or (self.plan.steps if self.plan is not None else []))
        out = [s for s in steps if s.kind == StepKind.BUILD and s.phase == Phase.VERIFY]
        if not out and self.plan is not None and self.cfg.loop.always_final_verify:
            out = [PlanStep(id="verify.build", kind=StepKind.BUILD, phase=Phase.VERIFY, title="final mvn clean package",
                            build_goal="clean package", reason="always_final_verify")]
        removed = getattr(self, "_root_removed", "")
        if removed:
            g = getattr(self, "_generated_root", None) or {}
            # 프로필 안에서만 나열된 모듈은 최상위 pom만으로는 빌드되지 않는다. 지운 루트가 나열하던 폴더마다 빌드한다
            folders = ([str(m) for m in (g.get("modules") or [])] if g.get("profile_modules")
                       else [removed, *(str(m) for m in (g.get("parent_only") or []))])
            out = [c for s in out for c in ([s.model_copy(update={"target": f}) for f in folders]
                                            if (s.target or ".") in (".", "") else [s])]
        return out

    def _verify_missing(self) -> list[PlanStep]:
        return [s for s in self._verify_steps() if s.id not in self._verify_done]

    def _final_build_after_abort(self, report: RunReport) -> None:
        """계획을 세운 뒤에 내부 오류나 빠진 패키지로 중단된 실행도 최종 ``mvn clean package``를 시도한다.
        그래야 report.md에 프로젝트에 남은 실제 오류가 나온다. 수정 루프는 실행하지 않는다.
        Maven이 없거나 parent를 찾을 수 없어 일부러 멈춘 실행은 빌드하지 않는다. 같은 이유로 실패하기 때문이다.

        Invariant 1 (build gate). Every final-build step without a result runs: an MSA run whose svc-a verify
        passed before svc-b's step crashed still builds svc-b."""
        if self._dry_run or self.plan is None or not self.cfg.loop.always_final_verify:
            return
        steps = self._verify_missing()
        if not steps:
            return
        self._after_abort = True              # 방금 실패한 실행 위에 수정 루프를 더 돌리지 않고 빌드만 한다
        pr = PhaseResult(phase=Phase.VERIFY, step_ids=[s.id for s in steps], ok=False)
        pr.notes.append("final build after the run aborted (best effort: earlier phases are incomplete)")
        self.ws.journal({"event": "phase_start", "phase": Phase.VERIFY.value, "steps": pr.step_ids,
                         "after_abort": True})
        try:
            for s in steps:
                self._step_verify(pr, s)
        except Exception as e:   # 빌드 실행기 자체가 실패해도 중단 보고서는 지킨다
            log.warning("final build after the abort failed: %s", e)
            pr.notes.append(f"final build failed: {type(e).__name__}: {e}")
        pr.ok = pr.build_ok = bool(self._verify_results) and all(r.ok for r in self._verify_results)
        pr.finished_at = utcnow()
        report.phases.append(pr)
        self.ws.journal({"event": "phase_end", "phase": Phase.VERIFY.value, "ok": pr.ok, "build_ok": pr.build_ok,
                         "iterations": pr.iterations, "attempts": 0, "remaining_errors": len(pr.remaining_errors),
                         "blocked": [], "after_abort": True})

    def build_succeeded(self, report: RunReport) -> bool:
        """이관이 성공했는지 판단한다. ``report.success``가 이 값이다.
        계획한 최종 빌드가 모두 성공해야 한다. 재구성 실패, 소스 없는 reactor, 중단도 없어야 한다.
        그래프의 ``remediation`` 노드는 ``_finalize``보다 먼저 실행되므로 수정 루프의 플래그도 함께 본다.

        Shared by `_finalize` and the graph's `remediation` node."""
        flags = list(report.flags) + (list(self.loop.flags) if self.loop is not None else [])
        # 변환만 하는 실행(프레임워크 프로젝트)은 변환이 실패하면 빌드가 통과해도 성공이 아니다
        return self.final_builds_passed() \
            and "restructure-failed" not in flags and "hollow-reactor" not in flags \
            and FLAG_TIDY_UNCONFIRMED not in flags and FLAG_COMPLETION_UNCONFIRMED not in flags \
            and FLAG_PORT_UNCONFIRMED not in flags and FLAG_BEAN_JAVA_UNCONFIRMED not in flags \
            and not (self.reduced_scope and self.conversion_failed) \
            and not _aborted(flags)

    def final_builds_passed(self) -> bool:
        """계획한 최종 빌드가 모두 실행되어 모두 통과했는지 반환한다. ``report.build_passed``가 이 값이다.
        플래그와 중단 여부는 보지 않는다. 그래서 성공이 아닌 실행도 True일 수 있다.

        The build facts of `build_succeeded` without its vetoes; `_finalize` stores it for the `build=` token
        (`sbmig.report.result_line.report_result_line`). Contract: docs/INTERFACES.md "v2.1z-cp"."""
        # 빌드 뒤 버전 정리가 pom을 되돌리지 못했으면 결과 트리를 확인한 빌드가 없다
        return bool(self._verify_results) and all(r.ok for r in self._verify_results) \
            and not self._verify_missing() and not getattr(self, "_tidy_unconfirmed", False) \
            and not getattr(self, "_completion_unconfirmed", False) \
            and not getattr(self, "_port_unconfirmed", False) \
            and not getattr(self, "_bean_java_unconfirmed", False) \
            and not getattr(self, "_jars_unconfirmed", False)

    @property
    def conversion_failed(self) -> bool:
        """OpenRewrite 변환이 실패한 채로 실행이 계속됐으면 True를 반환한다. 플래그는 ``rewrite-failed``다.

        v2.1z-ay"""
        return bool(self._rewrite_failures)

    @property
    def final_build_failed(self) -> bool:
        """계획한 최종 빌드 가운데 실패한 것이 있는지 반환한다."""
        return any(not r.ok for r in self._verify_results)

    def refused_at_intake(self, report: RunReport) -> bool:
        """작업 공간이 접수에서 거절되었으면 그 사유로 실행을 중단하고 True를 반환한다.
        압축 해제 한도를 넘은 ZIP처럼 ``ws.intake_refusal``이 있는 경우다.
        같은 사유로 이미 중단했으면 다시 기록하지 않는다.

        Same record as the other intake refusals (`run aborted: <reason>`, flag `aborted`, exit 3), before
        preflight, Maven, the LLM or any intake edit. Called first inside the run guard by `run()` (both
        engines, every flow) and by `sbmig.graph.run_graph` / `stream_graph` called directly; the CLI's
        `refuse_intake` may have aborted first."""
        why = getattr(self.ws, "intake_refusal", None)
        if not why:
            return False
        why = str(why)
        if self.abort_reason != why:
            self._abort(report, why)
        return True

    def _abort(self, report: RunReport, why: str) -> None:
        """실행 중단을 기록한다. ``aborted`` 플래그, 후속 조치, ERROR 로그 한 줄, 저널을 남긴다."""
        if "aborted" not in report.flags:
            report.flags.append("aborted")
        report.manual_followups.append(f"run aborted: {why}")
        if self.abort_reason is None:
            self.abort_reason = why
        log.error("run aborted: %s", why)          # 운영자가 grep으로 찾는 한 줄
        self.ws.journal({"event": "abort", "reason": why})

    def _stop(self, stop_after: Phase | None, phase: Phase) -> bool:
        if stop_after is not None and stop_after == phase:
            assert self.report is not None
            self.report.flags.append(f"stopped-after-{phase.value}")
            self.ws.journal({"event": "stop_after", "phase": phase.value})
            return True
        return False

    def _timed(self, key: str, t0: float) -> None:
        assert self.report is not None
        self.report.timings_s[key] = round(self.report.timings_s.get(key, 0.0) + self.clock() - t0, 3)

    def _run(self, report: RunReport, stop_after: Phase | None, dry_run: bool) -> None:
        """LangGraph 없이 같은 단계 순서로 실행한다. ``loop.engine: inline``일 때 쓴다."""
        if not self.step_intake(report, stop_after):
            return
        if not self.step_analyze(report, stop_after):
            return
        groups = self.step_plan(report, stop_after, dry_run)
        if groups is None:
            return
        for phase, items in groups:
            if self._stop_file_abort(report, f"phase {phase.value}"):
                return
            self.step_phase(report, phase, items, stop_after)
        if self.late_stop(report) == "aborted":
            return
        self.step_finish(report, stop_after)
        self._note_inline_remediation(report, stop_after, dry_run)

    def _run_remediation_flow(self, report: RunReport) -> None:
        """inline 엔진에서 ``remediation`` 실행 방식을 실행한다.
        프로젝트를 바꾸지 않는 접수 -> 취약점 조치 순서다.
        보고서는 ``_run_guard``의 마무리 단계가 쓴다.

        Mirrors the graph's intake -> remediation -> finalize nodes."""
        if not self.step_intake(report, None):
            return
        if self._stop_file_abort(report, "remediation"):
            return
        self.step_remediation(report)

    def _note_inline_remediation(self, report: RunReport, stop_after: Phase | None, dry_run: bool) -> None:
        """이관 뒤 취약점 조치를 켰는데 엔진이 inline이라 실행하지 못했다는 것을 보고서와 저널에 남긴다."""
        # 이관 뒤 취약점 조치는 그래프 엔진에서만 이어서 실행한다
        # inline 엔진에서는 그래프였다면 실행했을 때만 건너뛰었다고 한 줄 남긴다
        rem = getattr(self.cfg, "remediation", None)
        if rem is None or not bool(getattr(rem, "after_migration", False)):
            return
        if dry_run or stop_after is not None or "aborted" in report.flags:
            return
        if not self.build_succeeded(report) and not self.remediation_after_failed_build(report):
            return
        try:
            self.ws.journal({"event": "remediation_skipped", "reason": "inline_engine", "scope": "remediation"})
        except Exception:  # noqa: BLE001 - 저널 한 줄 때문에 실행 결과가 바뀌지 않게 한다
            log.debug("remediation_skipped journal line not written", exc_info=True)
        report.remediation = {"status": "skipped", "reason": "inline_engine", "dir": "remediation"}
        log.info("vulnerability remediation not chained: loop.engine is inline (the graph engine chains it)")

    def _stop_file_abort(self, report: RunReport, before: str) -> bool:
        """노드 사이에서 실행 폴더에 ``stop.request`` 파일이 있으면 실행을 중단하고 True를 반환한다.
        그래프 엔진의 ``user_stop``처럼 보고서를 aborted로 표시하고 최종 빌드는 하지 않는다."""
        fn = getattr(self.ws, "stop_requested", None)
        if not callable(fn) or not fn():
            return False
        from sbmig.core.workspace import STOP_REQUEST_REASON
        log.warning("stop requested (stop.request) — stopping before %s (no final build)", before)
        self.ws.journal({"event": "stop_request", "node": before.split()[0], "file": "stop.request"})
        if "aborted" not in report.flags:
            self._abort(report, STOP_REQUEST_REASON)
        return True

    def late_stop(self, report: RunReport) -> str:
        """finalize 직전에 ``stop.request``를 처리하고 결과를 반환한다. 두 엔진이 함께 쓴다.
        - 파일이 없으면 빈 문자열을 반환한다
        - 아직 결과가 없는 최종 빌드가 있으면 ``STOP_REQUEST_REASON``으로 중단한다. ``aborted``를 반환한다
        - 수정 루프가 멈춤 요청으로 끝났으면 ``STOP_LOOP_REASON``으로 중단한다. ``aborted``를 반환한다
        - 최종 빌드가 모두 끝났으면 요청을 무시하고 ``ignored``를 반환한다

        On "ignored" the run finishes as what it is (journal `stop_request` with `ignored`); a chained
        remediation still skips itself because the file is present."""
        fn = getattr(self.ws, "stop_requested", None)
        if not callable(fn) or not fn():
            return ""
        if not self._verify_results or self._verify_missing():
            self._stop_file_abort(report, "finalize")
            return "aborted"
        if self.loop is not None and getattr(self.loop, "stopped_by_request", False):
            log.warning("stop requested (stop.request) — the fix loop was left early; the last build stands")
            self.ws.journal({"event": "stop_request", "node": "finalize", "file": "stop.request", "after": "fix loop"})
            if "aborted" not in report.flags:
                self._abort(report, STOP_LOOP_REASON)
            return "aborted"
        log.warning("stop requested (stop.request) after every final build ran — ignored, the run finishes as it is")
        self.ws.journal({"event": "stop_request", "node": "finalize", "file": "stop.request",
                         "ignored": "every final build ran"})
        return "ignored"

    # ------------------------------------------------------------------ 단계(두 엔진 공용)
    def step_intake(self, report: RunReport, stop_after: Phase | None) -> bool:
        """접수 단계를 실행한다. 여기서 멈추거나 중단하면 False를 반환한다.
        git 스냅샷, 사전 점검(Maven, JDK 21, parent 설정), Maven 프로젝트인지 확인, aggregator 생성,
        as-is effective dependencyManagement 캡처를 한다."""
        # setup 훅은 실행 맨 처음, 가드 안에서 실행한다. 실패해도 다른 중단처럼 보고서와 teardown이 남는다
        if not self._dry_run and not self._run_hook("setup", report):
            raise _RunAborted()
        with stage("intake"):
            return self._step_intake(report, stop_after, edits=self._flow != FLOW_REMEDIATION)

    def _step_intake(self, report: RunReport, stop_after: Phase | None, *, edits: bool = True) -> bool:
        """접수 단계의 본문이다.
        ``edits=False``(remediation 실행)면 프로젝트를 바꾸는 작업은 건너뛴다.
        그때는 설정 경고, 사전 점검, 빌드 도구 확인만 한다.

        With `edits=False` nothing writes into the project or calls Maven on it."""
        t = self.clock()
        if edits:
            self.ws.git_init()
        # 설정 경고는 설정을 읽을 때 콘솔에만 나간다. 실행 로그에 한 번 더 남긴다
        for line in getattr(self.cfg, "_config_warnings", None) or []:
            log.warning("%s", line)
        setter = getattr(self.ws, "set_encoding_candidates", None)
        if callable(setter):
            setter(list(self.cfg.build.encoding_candidates))
        # 루트 집계 pom을 계획하는 곳이 여러 군데라 작업 폴더에 정책을 적어 둔다. 모두 같은 계획을 본다
        self.ws.parent_linked_poms = self.cfg.intake.parent_linked_poms
        self._preflight(report)
        if "settings-not-found" in report.flags:
            self._abort(report, self._settings_problem)
            return False
        if "mvn-not-found" in report.flags:
            if self._mvn_java_problem:
                self._abort(report, f"'{self.cfg.build.mvn}' cannot start: {self._mvn_java_problem} — set "
                                    f"build.java_home (or JAVA_HOME) to a JDK {self._java_major_wanted()} home")
            else:
                self._abort(report, f"'{self.cfg.build.mvn}' is not runnable (install Maven or set build.mvn)")
            return False
        if "jdk-not-21" in report.flags:
            self._abort(report, self._jdk_problem)
            return False
        # Struts 1 프로젝트는 올린 트리 그대로 보고 Maven 호출과 사내 규정 전환 전에 거부한다
        if edits and self._check_struts1(report):
            self._timed("intake", t)
            return False
        # JDK의 tools.jar 선언은 첫 Maven 호출 전에 지운다. 경로가 절대 경로가 아니면 Maven이 pom을 읽지 못한다
        if edits:
            self._intake_jdk_tools_jar(report)
        # 전환할 실행은 트리를 바꾸기 전에 프레임워크 버전을 본다. 지원하지 않는 버전이면 거절한다
        if edits and framework_floor_step.check_intake(self, report):
            self._timed("intake", t)
            return False
        # 사내 규정 전환은 as-is 스냅샷 뒤, 빌드 도구 확인 앞에서 작업 트리를 생성한 프로젝트로 바꾼다
        if edits and not self._intake_convert(report):
            framework_floor_step.after_convert(self, report, ok=False)
            self._timed("intake", t)
            return False
        if edits:
            framework_floor_step.after_convert(self, report)
        if not self._check_build_tool(report, edits=edits):
            self._timed("intake", t)
            return False
        if not edits:
            self._intake_project_settings(report)   # 취약점 조치만 하는 실행도 빌드하므로 .mvn 안내를 남긴다
            self._timed("intake", t)
            return True
        if not self._intake_layout(report):
            self._timed("intake", t)
            return False
        # 프레임워크 업그레이드는 여기서 정하고 사실만 모은다. 루트 pom이 생긴 뒤에 본다. 적용은 변환 단계에서 한다
        if not self._intake_upgrade(report):
            self._timed("intake", t)
            return False
        self._intake_parent_extensions(report)    # 아래 캡처가 첫 Maven 호출이므로 그 전에 확인한다
        self._intake_project_settings(report)
        self._capture_effective(report)
        self._timed("intake", t)
        return not self._stop(stop_after, Phase.INTAKE)

    def _intake_parent_extensions(self, report: RunReport) -> None:
        """사내 부모 pom 체인의 ``<build><extensions>``를 받을 수 있는지 첫 Maven 호출 전에 확인한다.
        상속된 확장은 자식 pom에서 뺄 수 없다. Maven은 어떤 goal이든 먼저 이 확장을 받아야 한다.
        - 저장소에는 있는데 로컬에 오래된 ``*.lastUpdated`` 표식만 있으면 그 표식을 지운다
        - 어디서도 받을 수 없으면 경고와 플래그 ``parent-extension-unresolvable``, 인수인계 한 줄을 남긴다
        실패해도 예외를 던지지 않는다.

        Uses `sbmig.build.parent_extensions.check_parent_build_extensions`; journal
        `parent_build_extensions`."""
        try:
            from sbmig.build.parent_extensions import check_parent_build_extensions
            checks = check_parent_build_extensions(self.cfg, clear_markers=bool(getattr(self.cfg.build, "retry_negative_cache", True)))
            if not checks:
                return
            for c in checks:
                if c.readable:
                    if c.markers_removed:
                        log.info("접수: 사내 부모 체인의 빌드 확장 %s — 저장소에 있음 (%s), 로컬 저장소의 묵은 실패 표식 %d개 제거 (%s): "
                                 "Maven 이 하루 동안 다시 받지 않던 것", c.coordinates, c.where, len(c.markers_removed), ", ".join(c.markers_removed))
                    else:
                        log.info("접수: 사내 부모 체인의 빌드 확장 %s — 읽힘 (%s)", c.coordinates, c.where)
                    if c.where.startswith("repository http"):
                        # sbmig는 build.repository_url에서 읽고 Maven은 settings 미러에서 받는다.
                        # 그래서 sbmig가 찾은 확장도 Maven에서는 404가 날 수 있다
                        log.info("접수: Maven 은 이 URL 이 아니라 settings.xml 의 미러 URL 로 받는다 — 둘이 다른 저장소면 sbmig 는 읽어도 Maven 은 "
                                 "'Unresolveable build extension' 으로 실패할 수 있다(그 미러가 가리키는 저장소에 %s 가 있어야 한다)", c.coordinates)
                    continue
                log.warning("접수: 사내 부모 체인의 빌드 확장 %s (선언: %s) 을 sbmig 가 로컬 저장소에서도 저장소에서도 읽지 못했다 (%s) — Maven 도 "
                            "못 받으면 모든 Maven 호출이 'Unresolveable build extension' 으로 실패한다. Nexus 에 그 pom·jar(와 부모 pom)을 "
                            "올리거나 부모 pom 에서 확장을 빼야 한다(배포 전송 확장은 패키징에 필요 없다)", c.coordinates, c.declared_by, c.where)
                self._flag("parent-extension-unresolvable")
                line = (f"the company parent {c.declared_by} declares the build extension {c.coordinates}, which sbmig could not read "
                        f"from the local repository or the repository set ({c.where}) — if Maven cannot download it either, every Maven "
                        f"call fails with 'Unresolveable build extension' until Nexus serves its pom and jar (and their parent poms) or "
                        f"the parent pom drops it (a deploy transport is never needed for packaging)")
                if line not in report.manual_followups:
                    report.manual_followups.append(line)
            self.ws.journal({"event": "parent_build_extensions", "checks": [c.line() for c in checks],
                             "unresolvable": [c.coordinates for c in checks if not c.readable],
                             "markers_removed": {c.coordinates: c.markers_removed for c in checks if c.markers_removed}})
        except Exception as e:  # noqa: BLE001 - 사전 점검이 실패해도 실행은 계속한다
            log.warning("parent build extension pre-check failed: %s: %s", type(e).__name__, e)

    def _check_build_tool(self, report: RunReport, *, edits: bool = True) -> bool:
        """Maven 프로젝트인지 확인한다. Gradle이거나 빌드 파일이 없으면 Maven 호출 전에 중단한다(exit 3).
        Ant 프로젝트는 ``intake.ant_message``로 거부한다.
        ``intake.ant_to_maven``이 켜져 있고 프로젝트를 바꿀 수 있는 실행이면 pom.xml을 만들어서 계속한다.

        A failed synthesis is refused with its reason. `step_analyze` repeats the check on
        `profile.build_tool` as a fallback."""
        try:
            from sbmig.analyze import detect_build_tool
        except ImportError:  # pragma: no cover - 분석 패키지가 없어도 step_analyze에서 다시 확인한다
            return True
        det = detect_build_tool(self.ws)
        intake = getattr(self.cfg, "intake", None)
        if det.tool == "ant":
            if edits and intake is not None and getattr(intake, "ant_to_maven", False):
                return self._synthesize_ant_pom(report, det)
            return self._refuse_ant(report, det)
        if det.tool != "maven":
            report.flags.append(f"unsupported-build-tool:{det.tool}")
            self._abort(report, det.reason)
            self.ws.journal({"event": "build_tool", "tool": det.tool, "ok": False, "reason": det.reason})
            return False
        self.ws.journal({"event": "build_tool", "tool": "maven", "ok": True})
        return True

    def _refuse_ant(self, report: RunReport, det: Any) -> bool:
        """Ant 프로젝트를 거부한다. 플래그 ``unsupported-build-tool:ant``를 붙이고 exit 3으로 끝난다. 파일은 쓰지 않는다.
        화면의 중단 사유는 ``intake.ant_message`` 그대로다.
        어느 build.xml을 봤는지는 그다음 후속 조치 줄과 저널에만 남긴다."""
        intake = getattr(self.cfg, "intake", None)
        message = str(getattr(intake, "ant_message", "") or "").strip() or det.reason
        build_file = getattr(det, "ant_build_file", None) or "build.xml"
        detail = ant_refusal_detail(build_file, self._flow)
        report.flags.append("unsupported-build-tool:ant")
        self._abort(report, message)
        if detail not in report.manual_followups:
            report.manual_followups.append(detail)
        log.info("접수: %s", detail)
        self.ws.journal({"event": "build_tool", "tool": "ant", "ok": False, "reason": message, "detail": detail,
                         "build_file": build_file})
        return False

    def _synthesize_ant_pom(self, report: RunReport, det: Any) -> bool:
        """build.xml과 폴더 구조를 보고 pom.xml을 만든다. ``intake: pom.xml synthesized from build.xml``로 커밋한다.
        as-is 스냅샷 뒤, effective-pom 캡처 앞에 실행해야 한다.
        그래야 changes.patch에 pom.xml이 추가된 파일로 보이고, 캡처가 그 pom을 쓸 수 있다.
        만들지 못하면 ``unsupported-build-tool:ant``로 중단한다(exit 3).

        `sbmig.analyze.ant.synthesize_pom` writes the file only. Flags `pom-synthesized` (+
        `jar-coordinates-unknown` when unknown jars were declared / left out); result on
        `report.pom_synthesis`. Any failure (module missing, exception, `ok=False`) is the rejection."""
        build_file = getattr(det, "ant_build_file", None) or "build.xml"
        try:
            # 테스트가 sys.modules에 가짜 모듈을 넣을 수 있도록 호출할 때마다 importlib로 찾는다
            synthesize = importlib.import_module("sbmig.analyze.ant").synthesize_pom
        except (ImportError, AttributeError) as e:
            return self._reject_ant(report, f"Ant build.xml detected and no pom.xml: the pom synthesis "
                                            f"(sbmig.analyze.ant) is not available in this installation "
                                            f"({type(e).__name__}: {e}) — convert the build to Maven first")
        try:
            res = synthesize(self.ws, self.cfg)
        except Exception as e:  # 분석기에 버그가 있어도 보고서를 남기고 거부로 끝낸다

            log.exception("pom synthesis failed")
            return self._reject_ant(report, f"pom.xml could not be synthesized from {build_file}: "
                                            f"{type(e).__name__}: {e} (Ant project rejected: convert the build to "
                                            f"Maven first)")
        if not getattr(res, "ok", False):
            why = getattr(res, "error", None) or "unknown reason"
            return self._reject_ant(report, f"pom.xml could not be synthesized from "
                                            f"{getattr(res, 'build_file', None) or build_file}: {why} (Ant project "
                                            f"rejected: convert the build to Maven first)")
        self.ws.commit("intake: pom.xml synthesized from build.xml")
        report.pom_synthesis = res
        self._flag("pom-synthesized")
        if res.unknown_jars:
            self._flag("jar-coordinates-unknown")
        counts = res.counts
        # 운영자가 화면을 보고 옮겨 쓰는 한 줄. manifest에서 찾은 좌표는 참고용이라 미상으로 센다
        log.info("접수: Ant build.xml → pom.xml 합성 (jar %d개: pom.properties %d · 이름표 %d · 조회 %d · 미상 %d)",
                 len(res.jars), counts.get("pom_properties", 0), counts.get("name_table", 0),
                 counts.get("sha1_lookup", 0) + counts.get("name_lookup", 0),
                 counts.get("unknown", 0) + counts.get("manifest", 0))
        self.ws.journal({"event": "pom_synthesized", "pom": res.pom_path, "build_file": res.build_file,
                         "packaging": res.packaging, "jars": len(res.jars), "unknown": len(res.unknown_jars),
                         "dropped": len(res.dropped_jars), "warnings": len(res.warnings)})
        self.ws.journal({"event": "build_tool", "tool": "ant→maven", "ok": True, "build_file": res.build_file})
        return True

    def _reject_ant(self, report: RunReport, why: str) -> bool:
        """pom.xml 생성에 실패한 Ant 프로젝트를 그 이유로 거부한다.
        플래그 ``unsupported-build-tool:ant``, 중단 사유, 저널 ``build_tool``을 남긴다."""
        report.flags.append("unsupported-build-tool:ant")
        self._abort(report, why)
        self.ws.journal({"event": "build_tool", "tool": "ant", "ok": False, "reason": why})
        return False

    # ------------------------------------------------------------------ 사내 규정 전환(접수)
    def _intake_convert(self, report: RunReport) -> bool:
        """처리 방법이 ``convert``면 사내 프레임워크 프로젝트를 Spring Boot 프로젝트로 전환한다.
        전환할 것이 없는 프로젝트는 설정이 무엇이든 멈추지 않고 그대로 둔다.
        전환하면 작업 트리를 생성한 프로젝트로 바꾸고 커밋한다.
        쓸 수 없는 설정이거나 전환이 실패하면 실행을 중단하고 False를 반환한다.

        Only flow `full` with mode `convert` (other runs: True at once). Order:
        1. `convert.enabled` and a framework name, else refuse (an unchosen server default never gets here: the run
           guard turns it into `reduced`);
        2. the rules (`load_rules(name, convert.overlay())`), else refuse;
        3. `pipeline.convertible_summary(ws.root, rules)`: False and not forced -> `_convert_skipped`, no refusal
           whatever else the configuration lacks. Forced (`convert.force` `always`, or `chosen` and the way was
           chosen for this run) needs `convert.carry_own`, else skipped with reason `carry off`; a forced run passes
           `ConvertOptions(force=True)`. A convertible tree never gets `force=True`;
        4. the names (`cv.read_names`): the as-is root pom, else the project's top pom, else `convert.package_root`
           + the entered project name, else refuse with what the pom lacks;
        5. dry run stops here (journal `framework_convert_skipped` reason `dry_run`, the tree is never written; a
           forced tree that `pipeline.nothing_to_carry` calls empty ends as the real run would, `nothing to carry`);
        6. versions (empty values of `convert.versions` from the repository set), else refuse;
        7. `convert_project(ws.root, <run dir>/convert/out, rules, options)`, then `_swap_and_commit`.
        Refusals: flag `aborted:convert-unavailable`, reason `framework conversion is not available: …`. A raise of
        the converter, a result without poms or a failed swap: flag `aborted:convert-failed`, the as-is tree back.
        Converted: commit `convert: generated Spring Boot project` (the second commit), flag `framework-converted`,
        journal `framework_converted`, `report.conversion`, `convert/queue.json` (excerpts scrubbed) +
        `convert/summary.json`, `ws.change_base_commit` = that commit (codediff / changes.patch base).
        A forced result with `converted=False` is skipped with reason `nothing to carry`.
        Contract: docs/INTERFACES.md "v2.1z-cm" and "v2.1z-dq"."""
        self._webxml_left = None
        if self._flow != FLOW_FULL or self._framework_mode != FRAMEWORK_MODE_CONVERT:
            return True
        from sbmig.loop import convert as cv
        ccfg = getattr(self.cfg, "convert", None)
        if ccfg is None or not ccfg.available():
            return self._convert_unavailable(report, "convert.enabled is false",
                                             "choose the way 'reduced' or switch convert.enabled on")
        fw_name = self._framework_name()
        if not fw_name:
            return self._convert_unavailable(report, "the framework has no name (framework.name and "
                                                     "framework.artifacts are empty)",
                                             "set framework.name or framework.artifacts")
        try:
            load_rules = importlib.import_module("sbmig.fwconvert.rules").load_rules
            rules = load_rules(fw_name, dict(ccfg.overlay()))
        except Exception as e:  # noqa: BLE001 - 규칙 파일 문제는 설정 문제로 보고 멈춘다
            return self._convert_unavailable(report, f"the conversion rules could not be loaded ({type(e).__name__}: "
                                                     f"{e})", "check knowledge/fwconvert/rules.yml and convert.rules")
        # 테스트가 sys.modules에 가짜 모듈을 넣을 수 있도록 호출할 때마다 importlib로 찾는다
        try:
            pipeline = importlib.import_module("sbmig.fwconvert.pipeline")
            convertible, candidates = self._has_convertible(pipeline, rules)
        except Exception as e:  # noqa: BLE001 - 판단하지 못하면 전환 실패로 멈춘다. 트리는 그대로다
            log.exception("framework conversion: the convertible check failed")
            return self._convert_failed(report, e, "kept")
        self._convert_candidates = candidates
        forced = False
        if not convertible:
            policy = str(getattr(ccfg, "force", "chosen") or "chosen")
            forced = policy == "always" or (policy == "chosen" and self._framework_mode_chosen)
            if not forced:
                return self._convert_skipped(report, None, fw_name, candidates=candidates,
                                             reason=cv.SKIP_UNREADABLE if candidates > 0 else cv.SKIP_NOTHING)
            if not bool(getattr(ccfg, "carry_own", False)):
                # 옮길 코드가 없으면 화면만 남으므로 강제로 전환하지 않는다
                return self._convert_skipped(report, None, fw_name, candidates=candidates, reason=cv.SKIP_CARRY_OFF)
            log.info("접수: 사내 규정 전환 - 서비스 XML과 SQL 파일이 없지만 전환함 (convert.force: %s)", policy)
        overlay = dict(ccfg.overlay())
        names, problem, names_source = cv.read_names(self.ws, planned=not ccfg.package_root.strip())
        if names is not None:
            # 루트 pom의 groupId가 패키지 앞부분이다. 도메인은 groupId에 이미 들어 있다
            from sbmig.fwconvert.naming import camel
            overlay["naming"] = {**(overlay.get("naming") or {}), "package_root": names.group_id, "domains": [],
                                 "default_domain": ""}
            source, domain, override, group_id = names.artifact_id, "", camel(names.artifact_id), names.group_id
            how = names_source
            try:
                rules = load_rules(fw_name, overlay)
            except Exception as e:  # noqa: BLE001
                return self._convert_unavailable(report, f"the conversion rules could not be loaded "
                                                         f"({type(e).__name__}: {e})",
                                                 "check knowledge/fwconvert/rules.yml and convert.rules")
        elif not ccfg.package_root.strip():
            return self._convert_unavailable(report, f"{problem} and convert.package_root is not set",
                                             "set convert.package_root")
        else:
            log.info("접수: 사내 규정 전환 - pom의 이름을 쓰지 못해 convert.package_root를 씀 (%s)", problem)
            source = self._entered_project_name()
            domain = cv.project_domain(source, ccfg.domains)
            override, group_id, how = "", ccfg.group_id.strip(), "convert.package_root"
        if self._dry_run:
            if forced and self._dry_nothing_to_carry(pipeline, rules):
                # 실제 실행이라도 옮길 것이 없어 건너뛸 트리다. 실제 실행과 같은 줄과 저널을 남긴다
                return self._convert_skipped(report, None, fw_name, candidates=candidates, reason=cv.SKIP_NO_CARRY)
            self.ws.journal({"event": "framework_convert_skipped", "reason": cv.SKIP_DRY_RUN, "source_name": source,
                             "names_from": how, "forced": forced, "chosen": self._framework_mode_chosen})
            log.info("접수: 사내 규정 전환 - dry run이라 작업 트리를 바꾸지 않음")
            return True
        versions: dict[str, str] = {}
        lookup: Any = None
        for key, value in dict(ccfg.versions or {}).items():
            v = str(value or "").strip()
            if not v:
                if lookup is None:
                    lookup = self._convert_version_lookup()
                v = cv.newest_release(lookup, key)
                if not v:
                    return self._convert_unavailable(
                        report, f"no version for {key} (convert.versions has no value for it and the repository set "
                                f"has no release of it)", f'set convert.versions["{key}"]')
                log.info("접수: 사내 규정 전환 - %s 버전은 저장소의 최신 릴리스 %s", key, v)
            versions[str(key)] = v
        model = importlib.import_module("sbmig.fwconvert.model")
        target = getattr(self.cfg, "target", None)
        options = model.ConvertOptions(
            source_name=source, domain=domain, override=override,
            java_version=str(getattr(target, "java_version", "21") or "21"),
            boot_version=str(getattr(target, "spring_boot_version", "") or ""), group_id=group_id,
            version=str(ccfg.version or "1.0.0"), versions=versions, jdbc_drivers=dict(ccfg.jdbc_drivers or {}),
            force=forced, **self._stray_keyword(), **self._carry_options(ccfg, lookup))
        self._convert_names_from = how
        self._convert_pom_only = self._convert_left_out(how)
        # 같은 프로세스가 빌드 뒤 옮겨 쓰기 단계에서 같은 규칙과 옵션으로 다시 계산한다
        self._convert_rules, self._convert_options = rules, options
        conv_dir = self.ws.run_dir / cv.CONVERT_DIR
        out_root = conv_dir / "out"
        try:
            if out_root.is_symlink():
                out_root.unlink()
            elif out_root.exists():
                shutil.rmtree(out_root)              # 같은 실행 폴더에 앞선 시도가 남긴 출력이다
            out_root.mkdir(parents=True)
            log.info("접수: 사내 규정 전환 시작 (%s 프레임워크, 이름: %s, 출처: %s)", fw_name, source, how)
            result = pipeline.convert_project(self.ws.root, out_root, rules, options)
        except Exception as e:  # noqa: BLE001 - 전환기의 버그도 보고서를 남기고 깨끗하게 멈춘다
            log.exception("framework conversion failed")
            return self._convert_failed(report, e, "kept")
        # 출력 폴더를 거부했거나 pom을 쓰지 못한 결과는 전환 실패다. 트리는 as-is 그대로 둔다
        broken = cv.result_problem(result)
        if broken:
            log.error("framework conversion: %s", broken)
            return self._convert_failed(report, broken, "kept")
        if not getattr(result, "converted", False):
            if forced:
                return self._convert_skipped(report, result, fw_name, candidates=candidates, reason=cv.SKIP_NO_CARRY)
            # 전환할 것이 있다고 본 트리에서 파이프라인이 아무것도 만들지 않은 경우다. 문장은 이전과 같다
            return self._convert_skipped(report, result, fw_name, reason=cv.SKIP_NOTHING, policy=False)
        # 원본 web.xml은 트리를 바꾸기 전에 읽는다. 바꾼 뒤에는 as-is 파일이 작업 트리에 없다
        self._webxml_left = self._convert_web_xml(rules)
        return self._swap_and_commit(report, result, fw_name, out_root)

    def _dry_nothing_to_carry(self, pipeline: Any, rules: Any) -> bool:
        """dry run에서 강제 전환할 트리에 옮길 것이 없는지 파이프라인에 묻는다. 읽기만 한다.
        파이프라인에 확인 함수가 없거나 확인이 실패하면 False를 반환한다.

        `pipeline.nothing_to_carry(root, rules)`: the same decision as the forced conversion's own `converted=False`
        (no Java source, no JSP / static file). Only the dry run asks; a real run learns it from `convert_project`
        (no second scan). `rules` is what the real run would pass at this point on either name path (root / top pom:
        reloaded with the pom's package; `convert.package_root`: the rules loaded first)."""
        fn = getattr(pipeline, "nothing_to_carry", None)
        if not callable(fn):
            return False
        try:
            return fn(self.ws.root, rules, **self._stray_keyword()) is True
        except Exception as e:  # noqa: BLE001 - 확인하지 못하면 dry run 저널을 그대로 남긴다
            log.debug("framework conversion: nothing_to_carry failed: %s", type(e).__name__)
            return False

    def _carry_options(self, ccfg: Any, lookup: Any) -> dict[str, Any]:
        """원본 코드를 옮기는 데 필요한 전환 옵션을 반환한다. ``convert.carry_own``이 꺼져 있으면 끈 값만 반환한다.
        프레임워크 jar는 로컬 Maven 저장소 파일과 저장소 조회기로 찾는다. 조회기는 처음 쓸 때 만든다.

        Keys of `ConvertOptions`: `carry_own`, `framework_packages`, `framework_match` (`FrameworkConfig.matches`),
        `local_repo` (`mvn.local_repo_path`), `jar_bytes` (`RepositoryLookup.jar_bytes`, 20 MB cap). Contract:
        docs/INTERFACES.md "v2.1z-do". With `convert.port` on too, `jar_file` = `sbmig.loop.fwfetch.JarFetcher`
        over the same lazily made lookup (docs/INTERFACES.md "v2.1z-dy" part 2)."""
        if not bool(getattr(ccfg, "carry_own", False)):
            return {"carry_own": False}
        fcfg = getattr(self.cfg, "framework", None)
        match = getattr(fcfg, "matches", None) if fcfg is not None else None
        try:
            from sbmig.build.mvn import local_repo_path
            local = str(local_repo_path(self.cfg))
        except Exception:  # noqa: BLE001 - 경로를 모르면 로컬 저장소에서는 찾지 않는다
            local = ""
        holder: dict[str, Any] = {"lookup": lookup}

        def lookup_of() -> Any:
            if holder["lookup"] is None:
                holder["lookup"] = self._convert_version_lookup() or False
            return holder["lookup"]

        def jar_bytes(g: str, a: str, v: str) -> Optional[bytes]:
            fn = getattr(lookup_of(), "jar_bytes", None)
            return fn(g, a, v) if callable(fn) else None

        out = {"carry_own": True, "framework_packages": tuple(str(p) for p in ccfg.framework_packages or []),
               "framework_match": match if callable(match) else None, "local_repo": local, "jar_bytes": jar_bytes,
               "bundled_jars": self._convert_bundled_jars()}
        try:
            # 프레임워크의 공식 groupId와 계열 이름의 앞부분. 옮길 라이브러리가 프레임워크인지 가릴 때 쓴다
            from sbmig.loop.upgrade import family_prefixes
            out["framework_group"] = str(getattr(getattr(self.cfg, "upgrade", None), "group_id", "") or "").strip()
            out["family_prefixes"] = tuple(family_prefixes(self.cfg))
        except Exception as e:  # noqa: BLE001 - 설정을 읽지 못하면 선언된 groupId와 이름으로만 가린다
            log.debug("convert: the framework's group id is not known: %s", type(e).__name__)
        if bool(getattr(ccfg, "port", False)):
            # 옮겨 쓰기가 켜져 있을 때만 프레임워크 jar를 받아 실행 폴더에 둔다. 읽을 단계가 없으면 받지 않는다
            from sbmig.loop import convert as cv
            from sbmig.loop.fwfetch import JarFetcher
            out["jar_file"] = JarFetcher(self.ws.run_dir / cv.CONVERT_DIR, lookup_of, local_repo=local or None)
        return out

    def _convert_bundled_jars(self) -> Optional[tuple[str, ...]]:
        """어떤 pom도 선언하지 않은 as-is 프로젝트 안 jar의 경로를 반환한다. 분석 단계의 동봉 jar와 같은 기준이다.
        찾지 못하면 None을 반환하고 전환이 직접 찾는다.

        The candidate rule of `sbmig.analyze.bundled_jars.scan_bundled_jars` (every `*.jar` the workspace's finder
        sees, build output and ignored dirs left out, minus the jars a pom's system dependency points at), without
        its coordinates lookup."""
        try:
            from sbmig.analyze.bundled_jars import _skipped, declared_system_jars
            from sbmig.analyze.pom_parser import parse_poms
            poms, _ = parse_poms(self.ws)
            declared = declared_system_jars(self.ws, poms)
            strays = tuple(d + "/" for d in self._stray_dirs())
            return tuple(r for r in sorted(self.ws.glob("*.jar")) if not _skipped(self.ws, r) and r not in declared
                         and not r.startswith(strays))
        except Exception as e:  # noqa: BLE001 - 찾지 못하면 전환이 직접 찾는다
            log.debug("framework conversion: bundled jars not listed: %s", type(e).__name__)
            return None

    def _stray_dirs(self) -> tuple[str, ...]:
        """전환이 읽지 않을 모듈 복사본 폴더를 반환한다. 접수가 나중에 무시할 폴더와 같은 기준이다.
        실행마다 한 번만 찾는다. 찾지 못하면 빈 목록이고, 전환은 아무 폴더도 빼지 않는다.

        The rule of `_intake_stray_poms` (`find_stray_pom_copies` + `guard_stray_copies`) on the as-is tree, read
        before the conversion. `ws.ignored_dirs` is not touched: it would outlive the swap to the generated tree.
        Contract: docs/INTERFACES.md "v2.1z-fy" part A."""
        if self._convert_strays is None:
            try:
                from sbmig.analyze.pom_parser import find_stray_pom_copies, guard_stray_copies
                found = find_stray_pom_copies(self.ws)
                found = guard_stray_copies(self.ws, found) if found else []
                self._convert_strays = tuple(sorted({st.dir for st in found if st.dir}))
            except Exception as e:  # noqa: BLE001 - 복사본을 못 찾으면 빼지 않고 읽는다
                log.debug("stray pom detection failed: %s", type(e).__name__)
                self._convert_strays = ()
        return self._convert_strays

    def _stray_keyword(self) -> dict[str, Any]:
        """모듈 복사본 폴더가 있을 때만 ``ignored_dirs`` 인자를 만든다. 없으면 예전과 같은 인자로 호출한다."""
        strays = self._stray_dirs()
        return {"ignored_dirs": strays} if strays else {}

    def _convert_web_xml(self, rules: Any = None) -> Any:
        """전환 결과에 없을 원본 web.xml 선언을 모은다. 값은 담지 않는다. 예외를 던지지 않는다.
        IDE 복사본 폴더는 접수가 무시하는 것과 같게 뺀다. 모으다 실패하면 모른다는 행 하나를 반환한다.
        백업 폴더로 보는 낱말은 전환에 쓴 규칙에서 읽는다. 읽지 못하면 낱말 없이 모은다.

        Rows: `sbmig.fwconvert.webxml_left.collect` on the as-is tree (read before `_swap_and_commit`; after the
        commit the aside folder is removed). `backup_words` = `naming.backup_words(rules)` of the rules passed to
        `convert_project`, so that the carry and `collect` agree on which loose `web.xml` is a backup; when the
        words cannot be read, `collect` runs without the keyword. Contract: docs/INTERFACES.md "v2.1z-dm" and "v2.1z-dq" part 3."""
        from sbmig.fwconvert import webxml_left
        strays = list(self._stray_dirs())
        extra: dict[str, Any] = {}
        try:
            from sbmig.fwconvert.naming import backup_words
            extra["backup_words"] = list(backup_words(rules))
        except Exception as e:  # noqa: BLE001 - 낱말을 읽지 못하면 낱말 없이 모은다
            log.debug("framework conversion: backup words not read: %s", type(e).__name__)
            extra = {}
        try:
            return webxml_left.collect(self.ws, skip_dirs=strays, **extra)
        except Exception as e:  # noqa: BLE001 - 모으지 못하면 없다고 하지 않는다
            log.warning("framework conversion: web.xml declarations not collected: %s", type(e).__name__)
            return webxml_left.unknown()

    def _framework_name(self) -> str:
        """화면과 보고서에 쓰는 사내 프레임워크 이름을 설정에서 읽는다.
        설정하지 않았으면 빈 문자열이다. 이름이 없으면 프레임워크 전환과 업그레이드를 쓸 수 없다."""
        fcfg = getattr(self.cfg, "framework", None)
        try:
            return str(fcfg.display_name() or "") if fcfg is not None else ""
        except Exception:  # noqa: BLE001 - 이름을 만들지 못하면 이름이 없는 것으로 본다
            return ""

    def convert_available(self) -> bool:
        """사내 규정 전환을 쓸 수 있으면 True를 반환한다. ``convert.enabled``와 프레임워크 이름이 있어야 한다."""
        ccfg = getattr(self.cfg, "convert", None)
        return bool(ccfg is not None and ccfg.available() and self._framework_name())

    def _has_convertible(self, pipeline: Any, rules: Any) -> tuple[bool, int]:
        """프로젝트에 전환할 것이 있는지 파이프라인에 확인한다. 읽기만 한다.
        (전환할 것이 있는지, 이름으로 보아 후보인 파일 수)를 반환한다.
        ``convertible_summary``가 먼저이고, 없으면 ``has_convertible``, 그것도 없으면 파일 목록으로 본다.
        후보 수를 알 수 없으면 0으로 본다."""
        fn = getattr(pipeline, "convertible_summary", None)
        if callable(fn):
            ok, n = fn(self.ws.root, rules, **self._stray_keyword())
            return bool(ok), int(n or 0)
        fn = getattr(pipeline, "has_convertible", None)
        if callable(fn):
            return bool(fn(self.ws.root, rules)), 0
        inv = importlib.import_module("sbmig.fwconvert.inventory").scan_tree(self.ws.root, rules)
        return bool(inv.service_xml or inv.sql), 0

    def _swap_and_commit(self, report: RunReport, result: Any, fw_name: str, out_root: Path) -> bool:
        """작업 트리를 생성한 프로젝트로 바꾸고 전환 커밋을 만든다. 커밋 전에는 as-is 파일을 지우지 않는다.
        중간에 실패하면 as-is 항목을 모두 제자리로 되돌리고 중단한다. Ctrl-C 같은 중단도 되돌린 뒤 다시 던진다.

        `cv.TreeSwap`: every top-level entry except `.git` / `.sbmig` is renamed into `<run dir>/convert/asis/`,
        the generated files are moved in, the ignore lines go to `.git/info/exclude`, the commit is made, and
        only then the aside folder is removed (kept for the port step when `_port_may_run`, docs/INTERFACES.md
        "v2.1z-dp"; removed by that step or `_finalize`). On a failure (any BaseException): generated entries removed,
        entries renamed back, `.git/info/exclude` restored, the index reset to the as-is commit (`git reset -q
        <as-is>`, working tree untouched), the abort recorded; a non-Exception (KeyboardInterrupt, SystemExit) is
        raised again after that. Marker `<run dir>/convert/swap.json` (written before the first rename): `state`
        `moving` | `incomplete`, `project_dir`, `asis_dir`, `entries` (the top-level names being moved), `started`
        and, when incomplete, `left` (what is still in the aside folder) and `problems`; removed right after the
        commit or after a complete roll back. A killed process leaves it at `moving`."""
        from sbmig.loop import convert as cv
        asis = self.ws.head()
        conv_dir = self.ws.run_dir / cv.CONVERT_DIR
        aside = conv_dir / "asis"
        marker = conv_dir / cv.SWAP_MARKER
        swap = cv.TreeSwap(self.ws.root, aside)
        exclude = self.ws.root / ".git" / "info" / "exclude"
        exclude_before: bytes | None = exclude.read_bytes() if exclude.is_file() else None
        removed: dict[str, Any] = {}
        mark: dict[str, Any] = {}
        try:
            files, links = cv.generated_paths(out_root)
            if "pom.xml" not in files:
                raise ValueError("the generated project has no root pom.xml")

            def listed(*args: str) -> list[str]:
                out = self.ws._git("ls-files", "-z", *args, check=False).stdout or ""
                return [f for f in out.split("\0") if f]
            ignored = listed("--others", "--ignored", "--exclude-standard")
            removed = {"tracked": len(listed()), "untracked": len(listed("--others", "--exclude-standard")),
                       "ignored": len(ignored), "ignored_sample": ignored[:10], "links_skipped": links[:20]}
            # 첫 이름 바꾸기 전에 표시 파일을 쓴다. 프로세스가 죽어도 as-is 파일이 어디 있는지 알 수 있다
            mark = {"state": "moving", "project_dir": str(self.ws.root), "asis_dir": str(aside),
                    "entries": sorted(e.name for e in self.ws.root.iterdir() if e.name not in cv.KEEP_NAMES),
                    "started": utcnow().isoformat()}
            conv_dir.mkdir(parents=True, exist_ok=True)
            cv.write_marker(marker, mark)
            swap.move_aside()
            removed["moved"] = swap.move_in(out_root, files)
            exclude.parent.mkdir(parents=True, exist_ok=True)
            text = exclude_before.decode("utf-8", errors="replace") if exclude_before is not None else ""
            lines = [ln for ln in self.ws._gitignore_lines() if ln not in set(text.splitlines())]
            if lines:
                with exclude.open("a", encoding="utf-8") as fh:
                    fh.write(("\n" if text and not text.endswith("\n") else "") + "\n".join(lines) + "\n")
            sha = self.ws.commit(cv.CONVERT_COMMIT)
            if sha == asis:
                raise RuntimeError("the conversion commit was not made")
        except BaseException as e:  # noqa: BLE001 - Ctrl-C도 되돌린 뒤 다시 던진다
            self._swap_failed(report, e, swap, asis, aside, marker, mark, exclude, exclude_before)
            if not isinstance(e, Exception):
                raise
            return False
        try:
            marker.unlink(missing_ok=True)       # 커밋이 생겼으니 작업 트리는 온전하다
        except OSError as e:
            log.warning("framework conversion: %s was not removed: %s", marker, e)
        cv.remove_empty_dirs(out_root)
        if self._port_may_run(result):
            # 빌드 뒤 옮겨 쓰기 단계가 전환이 읽은 그대로의 트리를 다시 읽는다. 그 단계나 _finalize가 지운다
            self._convert_view = aside
        else:
            try:
                swap.finish()
            except OSError as e:
                log.warning("framework conversion: the moved-aside as-is files were not removed from %s: %s", aside, e)
        return self._convert_done(report, result, fw_name, sha, removed)

    def _swap_failed(self, report: RunReport, err: BaseException, swap: Any, asis: str, aside: Path, marker: Path,
                     mark: dict, exclude: Path, exclude_before: bytes | None) -> None:
        """트리를 바꾸다 실패했을 때 as-is로 되돌리고 중단을 기록한다. 예외를 던지지 않는다.
        사유는 되돌린 결과를 그대로 말한다. 옮겨 둔 폴더에 남은 것이 있으면 그 폴더와 항목을 쓴다."""
        from sbmig.loop import convert as cv
        try:
            log.error("framework conversion: the working tree could not be replaced: %s: %s", type(err).__name__, err)
        except Exception:  # noqa: BLE001
            pass
        problem, left = "", []
        try:
            problem, left = swap.rollback()
        except BaseException as re:  # noqa: BLE001 - 되돌리기 자체의 버그도 사유에 남긴다
            problem = f"roll back: {type(re).__name__}: {re}"
            try:
                left = sorted(p.name for p in aside.iterdir()) if aside.is_dir() else []
            except OSError:
                left = ["(the folder could not be listed)"]
        try:
            if exclude_before is None:
                exclude.unlink(missing_ok=True)
            else:
                exclude.write_bytes(exclude_before)
        except OSError as ge:
            problem = (problem + "; " if problem else "") + f".git/info/exclude: {type(ge).__name__}: {ge}"
        try:
            if self.ws.head() != asis:
                self.ws._git("reset", "-q", "--soft", asis)
            self.ws._git("reset", "-q", asis, check=False)      # index만 as-is로 맞춘다. 작업 트리는 그대로다
        except Exception as ge:  # noqa: BLE001 - git 정리 실패는 이유에 남긴다
            problem = (problem + "; " if problem else "") + f"git: {type(ge).__name__}: {ge}"
        try:
            if not swap.started:
                marker.unlink(missing_ok=True)
                self._convert_failed(report, err, "kept")
                return
            if left or problem:
                cv.write_marker(marker, {**mark, "state": "incomplete", "left": left, "problems": problem[:500]})
            else:
                marker.unlink(missing_ok=True)
        except OSError as me:
            log.warning("framework conversion: the swap marker %s could not be updated: %s", marker, me)
        if left:
            log.error("framework conversion: the as-is tree could not be put back completely: %s (left in %s: %s)",
                      problem, aside, ", ".join(left[:20]))
            self._convert_failed(report, err, "lost", where=str(aside), detail=problem, left=left)
        elif problem:
            log.error("framework conversion: the as-is tree was put back, but not exactly: %s", problem)
            self._convert_failed(report, err, "inexact", detail=problem)
        else:
            self._convert_failed(report, err, "restored")

    def _entered_project_name(self) -> str:
        """전환할 프로젝트 이름의 바탕이 될 이름을 반환한다. 웹에서 입력한 이름이 먼저다.
        없으면 CLI에 준 폴더 이름(ZIP이면 확장자를 뗀 파일 이름)을 쓰고, 그것도 없으면 작업 폴더 이름을 쓴다."""
        name = self._web_project_name()
        if name:
            return name
        src = self._source
        if src is None:
            try:
                with open(self.ws.journal_path, encoding="utf-8") as fh:
                    for line in fh:
                        try:
                            ev = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(ev, dict) and ev.get("event") == "intake" and ev.get("source"):
                            src = ev["source"]
                            break
            except (OSError, AttributeError, TypeError):
                src = None
        if src is not None:
            p = Path(str(src))
            try:
                stem = p.name if p.is_dir() else p.stem
            except OSError:
                stem = p.stem
            if stem:
                return stem
        return self.ws.root.name

    def _convert_version_lookup(self) -> Any:
        """전환에 쓸 저장소 조회기를 반환한다. 수정 루프의 버전 사전 시도와 같은 저장소 집합을 본다.
        만들 수 없으면 None을 반환한다."""
        try:
            from sbmig.build.repo_versions import RepositoryLookup
            try:
                return RepositoryLookup(self.cfg, project_root=self.ws.root)
            except TypeError:                           # 그 키워드를 받지 않는 조회기
                return RepositoryLookup(self.cfg)
        except Exception as e:  # noqa: BLE001 - 조회기가 없으면 버전을 찾지 못한 것으로 본다
            log.warning("framework conversion: the repository lookup could not start (%s: %s)", type(e).__name__, e)
            return None

    def _convert_unavailable(self, report: RunReport, what: str, fix: str) -> bool:
        """사내 규정 전환을 쓸 수 없어서 실행을 중단한다. 플래그 ``aborted:convert-unavailable``을 붙인다.
        중단 사유는 빠진 설정을 이름으로 말한다. 항상 False를 반환한다."""
        from sbmig.loop.convert import FLAG_UNAVAILABLE, UNAVAILABLE_PREFIX
        self._flag(FLAG_UNAVAILABLE)
        reason = f"{UNAVAILABLE_PREFIX}{what} — {fix}"
        self._abort(report, reason)
        self.ws.journal({"event": "framework_convert_unavailable", "reason": reason})
        return False

    def _convert_failed(self, report: RunReport, err: BaseException | str, tree: str, *, where: str = "",
                        detail: str = "", left: Optional[list[str]] = None) -> bool:
        """전환이 실패해서 실행을 중단한다. 플래그 ``aborted:convert-failed``를 붙이고 항상 False를 반환한다.
        중단 사유는 프로젝트가 지금 어떤 상태인지 그대로 말한다.
        - ``kept``: 작업 트리를 건드리기 전에 실패했다
        - ``restored``: 바꾸던 트리를 as-is로 모두 되돌렸다
        - ``inexact``: as-is 항목은 모두 되돌렸지만 정리하지 못한 것이 있다(``detail``)
        - ``lost``: 다 되돌리지 못했다. 사유에 as-is 파일이 있는 곳(``where``)과 남은 항목(``left``)을 쓴다"""
        from sbmig.loop.convert import FAILED_PREFIX, FLAG_FAILED
        self._flag(FLAG_FAILED)
        text = err if isinstance(err, str) else (f"{type(err).__name__}: {err}" if str(err) else type(err).__name__)
        msg = " ".join(text.split())[:300]
        names = ", ".join((left or [])[:10]) + (f", +{len(left) - 10} more" if left and len(left) > 10 else "")
        tail = {"kept": "the project was left as uploaded",
                "restored": "the project was put back as uploaded",
                "inexact": f"the as-is files were put back, but not everything was cleaned up ({detail[:200]})"}.get(
            tree, f"the as-is files could not all be put back; what is missing is in {where} ({names})")
        reason = f"{FAILED_PREFIX}{msg} — {tail}"
        self._abort(report, reason)
        ev: dict[str, Any] = {"event": "framework_convert_failed", "reason": reason, "tree": tree}
        if where:
            ev.update(asis_dir=where, detail=detail)
        self.ws.journal(ev)
        return False

    def _convert_skipped(self, report: RunReport, result: Any, fw_name: str, *, candidates: int = 0,
                         reason: str = "", policy: bool = True) -> bool:
        """전환하지 않고 트리를 그대로 둔 채 계속한다. 저널 한 줄과 인수인계 한 줄을 남긴다.
        처리 방법을 직접 고른 실행이면 왜 전환하지 않았는지 말하는 문장을 인수인계 맨 앞에 넣는다.
        고르지 않은 실행은 이전과 같은 문장을 끝에 붙인다.

        `reason`: one of `cv.SKIP_NOTHING`, `SKIP_UNREADABLE`, `SKIP_CARRY_OFF`, `SKIP_NO_CARRY` (empty = derived from
        `candidates` as before). `policy=False` = the skip was not the force decision (a convertible tree whose
        pipeline produced nothing): the old line is written even for a chosen run, because the chosen sentence
        would claim a setting that did not decide. Journal `framework_convert_skipped` with `chosen` (the run chose
        the way) and `policy` (the force decision skipped it; the page shows its chosen notice only for both). Contract:
        docs/INTERFACES.md "v2.1z-dq" part 4."""
        from sbmig.loop import convert as cv
        if result is not None:
            report.conversion = cv.conversion_info(result, fw_name)
        cv.remove_empty_dirs(self.ws.run_dir / cv.CONVERT_DIR)
        unreadable = candidates > 0
        if not reason:
            reason = cv.SKIP_UNREADABLE if unreadable else cv.SKIP_NOTHING
        chosen = bool(self._framework_mode_chosen)
        self.ws.journal({"event": "framework_convert_skipped", "reason": reason, "chosen": chosen, "policy": policy,
                         "candidates": candidates,
                         "counts": dict(getattr(result, "counts", None) or {}),
                         "errors": [str(e) for e in getattr(result, "errors", None) or []][:50]})
        if reason == cv.SKIP_CARRY_OFF:
            log.info("접수: 사내 규정 전환 - 서비스 XML과 SQL 파일이 없고 convert.carry_own이 꺼져 있어 프로젝트를 그대로 둠")
        elif reason == cv.SKIP_NO_CARRY:
            log.info("접수: 사내 규정 전환 - 서비스 XML, SQL 파일, 옮길 소스와 화면 파일이 없어 프로젝트를 그대로 둠")
        elif unreadable:
            log.info("접수: 사내 규정 전환 - 프레임워크 파일로 보이는 파일 %d개를 하나도 읽지 못해 프로젝트를 그대로 둠",
                     candidates)
        else:
            log.info("접수: 사내 규정 전환 - 전환할 서비스 XML과 SQL 파일이 없어 프로젝트를 그대로 둠")
        if chosen and policy:
            line = cv.chosen_skipped_line(reason, candidates)
            if line not in report.manual_followups:
                report.manual_followups.insert(0, line)
            return True
        line = cv.unreadable_line(candidates) if unreadable else cv.SKIPPED_LINE
        if line not in report.manual_followups:
            report.manual_followups.append(line)
        return True

    def _convert_done(self, report: RunReport, result: Any, fw_name: str, sha: str, removed: dict) -> bool:
        """전환한 결과를 기록한다. 플래그, 저널, ``report.conversion``, convert/queue.json과 summary.json을 남긴다.
        코드 변경 화면과 changes.patch의 기준 커밋을 전환 커밋으로 정한다."""
        from sbmig.loop import convert as cv
        before = list(report.manual_followups)
        info = cv.conversion_info(result, fw_name, sha, names_from=self._convert_names_from)
        info.pom_only = list(self._convert_pom_only)
        left = getattr(self, "_webxml_left", None)
        if left is not None:
            info.web_xml = [dict(r) for r in left.rows]
            info.web_xml_total = int(left.total)
        # web.xml 행을 먼저 채운다. 그 행이 가리키는 클래스는 옮기지 않은 목록에서 줄이지 않는다
        cv.apply_carry(info, result, self.cfg)
        report.conversion = info
        self._flag(cv.FLAG_CONVERTED)
        # 전환이 만든 애플리케이션 클래스. XML 빈 정의를 옮기는 단계가 읽는다
        self._bean_java_note_apps(lambda: [cv.generated_app_class(result)])
        try:
            self._bean_java_conv_pins = cv.bean_java_pinned(result)
        except Exception as e:  # noqa: BLE001 - 고정하지 못해도 전환은 그대로 간다
            log.debug("bean definitions as Java: the conversion's kept datasource was not read (%s)", type(e).__name__)
        if info.forced:
            self._flag(cv.FLAG_FORCED)
        self.ws.change_base_commit = sha
        conv_dir = self.ws.run_dir / cv.CONVERT_DIR
        try:
            conv_dir.mkdir(parents=True, exist_ok=True)
            # 원본 발췌는 이 파일에만 남긴다. 비밀 값은 가린 뒤 쓴다
            (conv_dir / "queue.json").write_text(json.dumps(cv.safe_queue(result, self.cfg), ensure_ascii=False,
                                                            indent=2), encoding="utf-8")
            (conv_dir / "summary.json").write_text(info.model_dump_json(indent=2), encoding="utf-8")
            if getattr(result, "own", None) is not None or getattr(result, "context", None) is not None:
                (conv_dir / cv.CARRY_FILE).write_text(json.dumps(cv.carry_record(result, self.cfg), ensure_ascii=False,
                                                                 indent=2), encoding="utf-8")
        except OSError as e:
            log.warning("framework conversion: convert/queue.json, summary.json or carry.json not written: %s", e)
        # 웹 화면이 report.json보다 먼저 읽는 줄이다. 모양은 웹과 맞춘 정해진 형태다(queue와 errors는 개수)
        self.ws.journal({"event": "framework_converted", "framework": info.framework, "project": info.project,
                         "package": info.package, "modules": list(info.modules), "counts": dict(info.counts),
                         "queue": int(info.queue_total), "errors": len(info.errors), "datasource": info.datasource,
                         "commit": sha, "removed": removed, "forced": bool(info.forced),
                         "names_from": info.names_from})
        log.info("접수: 사내 규정 전환 완료 - %s (%s), 모듈 %s, 확인 항목 %d건, 오류 %d건", info.project, info.package,
                 ", ".join(info.modules), info.queue_total, len(info.errors))
        self._convert_carry_notes(report, info)
        line = cv.duplicate_followup(info.errors)
        if line and line not in report.manual_followups:
            report.manual_followups.insert(0, line)
        if left is not None:
            # 원본 web.xml의 선언 가운데 결과에 없는 것. 종류별 개수만 남기고 값은 남기지 않는다
            self.ws.journal({"event": "convert_web_xml", "files": len(left.files), "rows": int(left.total),
                             "counts": {k: int(v) for k, v in left.counts.items()}})
            webxml = cv.web_xml_followup(int(left.total), dict(left.counts))
            if webxml:
                self._flag(cv.FLAG_WEBXML)
                log.info("접수: 사내 규정 전환 - 원본 web.xml 선언 %d건은 결과 프로젝트에 없음 (%s)", left.total,
                         ", ".join(f"{k} {v}" for k, v in left.counts.items()))
                if webxml not in report.manual_followups:
                    report.manual_followups.insert(1 if line and line in report.manual_followups else 0, webxml)
        from sbmig.analyze.pom_only import POM_ONLY_CONVERT_LINE
        self._note_pom_only(report, self._convert_pom_only, POM_ONLY_CONVERT_LINE, "convert")
        if info.forced:
            self._forced_lines(report, before)
        return True

    def _convert_left_out(self, names_from: str) -> list[str]:
        """루트 pom이 없는 프로젝트를 전환할 때, 폴더에 pom만 있어서 대상에서 뺀 최상위 pom 목록을 반환한다.
        ``names_from``은 전환할 프로젝트 이름을 어디서 얻었는지다. 최상위 pom에서 얻지 않았으면 찾지 않고 빈 목록을 반환한다.
        찾아도 뺀 pom이 없거나 읽지 못하면 역시 빈 목록이다."""
        from sbmig.loop import convert as cv
        if not str(names_from).startswith((cv.TOP_POM_SOURCE, cv.PLANNED_SOURCE)):
            return []
        from sbmig.analyze.aggregator import pom_only_left_out
        return pom_only_left_out(self.ws)

    def _note_pom_only(self, report: RunReport, poms: list[str], template: str, way: str) -> None:
        """pom만 있어 이번 실행에서 뺀 최상위 pom을 인수인계 줄, 플래그, 저널로 남긴다. 파일은 건드리지 않는다.
        ``way``는 집계 pom을 만든 실행이면 aggregator, 전환이면 convert다.

        One Handover line per pom (`POM_ONLY_LINE` / `POM_ONLY_CONVERT_LINE`), flag `pom-only-left-out`, journal
        `pom_only_left_out` {poms, reason, way} (v2.1z-ef rule 3)."""
        if not poms:
            return
        from sbmig.analyze.pom_only import POM_ONLY_EVENT, POM_ONLY_FLAG, POM_ONLY_REASON
        for pom in poms:
            line = template.format(pom=pom)
            if line not in report.manual_followups:
                report.manual_followups.append(line)
        if POM_ONLY_FLAG not in report.flags:
            report.flags.append(POM_ONLY_FLAG)
        self.ws.journal({"event": POM_ONLY_EVENT, "poms": list(poms), "reason": POM_ONLY_REASON, "way": way})
        log.info("접수: pom만 있는 최상위 pom %d개를 이번 실행에서 뺌 (파일은 그대로 둠) - %s", len(poms), ", ".join(poms))

    def _forced_lines(self, report: RunReport, before: list[str]) -> None:
        """서비스 XML과 SQL 파일 없이 전환한 실행의 인수인계 문장을 전환의 첫 문장 바로 뒤에 넣는다.
        이름만 프레임워크 파일 같은 파일이 있었으면 그 사실을 말하는 문장을 이어서 넣는다.
        전환이 남긴 문장이 없으면 끝에 붙인다."""
        from sbmig.loop import convert as cv
        lines = [cv.FORCED_LINE]
        if self._convert_candidates > 0:
            lines.append(cv.forced_unreadable_line(self._convert_candidates))
        lines = [ln for ln in lines if ln not in report.manual_followups]
        seen = set(before)
        first = next((i for i, ln in enumerate(report.manual_followups) if ln not in seen), None)
        at = len(report.manual_followups) if first is None else first + 1
        report.manual_followups[at:at] = lines

    def _convert_carry_notes(self, report: RunReport, info: Any) -> None:
        """원본 코드를 옮긴 결과를 플래그, 인수인계 두 줄, 저널 한 줄로 남긴다. 옮긴 것도 행도 없으면 아무것도 하지 않는다.
        문장은 ``carry.carried_line``과 ``carry.left_line``이 만든다."""
        from sbmig.fwconvert import carry
        carried = dict(getattr(info, "carried", None) or {})
        total = int(getattr(info, "own_left_total", 0) or 0)
        if not any(carried.values()) and not total:
            return
        # 옮겼지만 빈으로 등록되지 않는 클래스는 결과에 있으므로 옮기지 않은 것으로 세지 않는다
        left = carry.left_count(total, dict(info.own_left_counts))
        if any(carried.values()):
            self._flag(carry.FLAG_CARRIED)
            line = carry.carried_line(carried, info.own_module)
            if line not in report.manual_followups:
                report.manual_followups.append(line)
        if left:
            self._flag(carry.FLAG_LEFT)
            line = carry.left_line(total, dict(info.own_left_counts))
            if line not in report.manual_followups:
                report.manual_followups.append(line)
        self.ws.journal({"event": "convert_carry", "carried": {k: int(v) for k, v in carried.items()},
                         "module": info.own_module, "imports": len(info.context_imports), "left": left,
                         "counts": {k: int(v) for k, v in info.own_left_counts.items()}})
        log.info("접수: 사내 규정 전환 - 원본 코드 옮김 (%s), 옮기지 않음 %d건",
                 ", ".join(f"{k} {v}" for k, v in carried.items()), left)

    # ------------------------------------------------------------------ 프레임워크 업그레이드(접수에서 결정, 변환 단계에서 적용)
    def _intake_upgrade(self, report: RunReport) -> bool:
        """처리 방법이 ``upgrade``면 사내 프레임워크를 올릴지 정하고 필요한 사실을 모은다. 트리는 바꾸지 않는다.
        올리는 일은 레시피 다음의 ``transform.framework_upgrade`` 단계가 한다.
        쓸 수 없는 설정이면 실행을 중단하고 False를 반환한다.

        Only flow `full` with mode `upgrade` (other runs: True at once), placed after `_intake_layout` (a tree
        without a root pom gets its aggregator first). Order (docs/FW-UPGRADE.md section 11):
        1. `upgrade.available()` (enabled and `upgrade.min_version`) and a framework name, else refuse;
        2. the rules (`load_rules(name, overlay)`; the overlay adds `upgrade.family_prefixes`), else refuse;
        3. `pipeline.upgradable_summary`: not a framework project -> True (a tree still without a root pom says so
           in one hand-over line); nothing to upgrade -> journal `framework_upgrade_skipped`, one hand-over line;
        4. dry run: journal `framework_upgrade_skipped` reason `dry_run`;
        5. facts (`build_facts`): no usable target -> refuse naming the artifact and the key;
        6. planned: `self._upgrade_pending`, journal `framework_upgrade_planned`. The profile is marked at analyze
           (`_mark_upgraded`) and the planner adds the step. Refusals: flag `aborted:upgrade-unavailable`."""
        self._upgrade_pending = None
        self._upgrade_not_planned = ""
        if self._flow != FLOW_FULL or self._framework_mode != FRAMEWORK_MODE_UPGRADE:
            return True
        from sbmig.loop import upgrade as up
        ucfg = getattr(self.cfg, "upgrade", None)
        if ucfg is None or not bool(getattr(ucfg, "enabled", False)):
            return self._upgrade_unavailable(report, "upgrade.enabled is false",
                                             "choose the way 'reduced' or switch upgrade.enabled on")
        if not ucfg.available():
            return self._upgrade_unavailable(report, "upgrade.min_version is empty",
                                             "set upgrade.min_version to the first version of the framework's "
                                             "Spring Boot line")
        fw_name = self._framework_name()
        if not fw_name:
            return self._upgrade_unavailable(report, "the framework has no name (framework.name and "
                                                     "framework.artifacts are empty)",
                                             "set framework.name or framework.artifacts")
        try:
            load_rules = importlib.import_module("sbmig.fwupgrade.rules").load_rules
            from sbmig.build.boot_bom import local_repository
            rules = load_rules(fw_name, up.rules_overlay(self.cfg, getattr(self.ws, "ignored_dirs", ()) or (),
                                                         local_repository(self.cfg)))
        except Exception as e:  # noqa: BLE001 - 규칙 파일 문제는 설정 문제로 보고 멈춘다
            return self._upgrade_unavailable(report, f"the upgrade rules could not be loaded ({type(e).__name__})",
                                             "check knowledge/fwupgrade/rules.yml and upgrade.rules")
        fcfg = self.cfg.framework

        def core_match(g: str, a: str) -> bool:
            return bool(fcfg.matches_key(f"{g}:{a}"))
        # 테스트가 sys.modules에 가짜 모듈을 넣을 수 있도록 호출할 때마다 importlib로 찾는다
        try:
            pipeline = importlib.import_module("sbmig.fwupgrade.pipeline")
            summary = pipeline.upgradable_summary(self.ws.root, rules, core_match)
        except Exception as e:  # noqa: BLE001 - 판단하지 못하면 업그레이드 실패로 멈춘다. 트리는 그대로다
            log.error("framework upgrade: the upgradable check failed: %s", type(e).__name__)
            return self._upgrade_failed(report, e, "kept")
        if not getattr(summary, "framework", False):
            # pom이 프레임워크를 선언하지 않았다. 분석이 다른 근거로 찾으면 그때 알린다(_upgrade_not_applied)
            self._upgrade_not_planned = (up.SKIP_NO_ROOT_POM if not (self.ws.root / "pom.xml").is_file()
                                         else up.SKIP_NOT_DECLARED)
            log.info("접수: 프레임워크 업그레이드 - pom이 프레임워크를 선언하지 않아 올리지 않음 (%s)",
                     self._upgrade_not_planned)
            return True
        if not getattr(summary, "upgradable", False):
            return self._upgrade_skipped(report, fw_name, up.SKIP_BOOT_LINE, str(summary.reason or ""),
                                         from_version=str(getattr(summary, "current_version", "") or ""))
        try:
            from sbmig.build.boot_bom import local_repository
            facts = up.build_facts(self.cfg, self._upgrade_lookup(), summary, rules, local_repository(self.cfg))
        except Exception as e:  # noqa: BLE001 - 사실을 모으지 못하면 트리를 건드리지 않고 멈춘다
            log.error("framework upgrade: the repository facts could not be gathered: %s", type(e).__name__)
            return self._upgrade_failed(report, e, "kept")
        for n in facts.notes:
            log.info("접수: 프레임워크 업그레이드 - %s", n)
        if facts.problem or facts.pom is None:
            return self._upgrade_unavailable(report, facts.problem or "no repository facts", "")
        self._upgrade_pending = up.PendingUpgrade(framework=fw_name, rules=rules, core_match=core_match,
                                                  facts=facts, summary=summary)
        self.ws.journal({"event": "framework_upgrade_planned", "framework": fw_name,
                         "from_version": str(summary.current_version or ""), "to_version": facts.target,
                         "boot_version": facts.pom.boot_version, "source": facts.source,
                         **({"notes": self._upgrade_safe_notes(facts.notes)} if facts.notes else {}),
                         **({"dry_run": True} if self._dry_run else {})})
        log.info("접수: 프레임워크 업그레이드 예정 (%s 프레임워크 %s -> %s, Spring Boot %s, 대상 버전 출처: %s). 레시피 다음에 적용",
                 fw_name, summary.current_version or "?", facts.target, facts.pom.boot_version or "?", facts.source)
        return True

    def _upgrade_safe_notes(self, notes: list[str]) -> list[str]:
        """사실을 모으며 남긴 메모를 저널에 쓸 수 있게 다듬는다. 비밀로 보이는 값은 지우고 길이를 줄인다.

        The run folder then shows, for example, that the list of the Boot BOM's imports could not be read and an
        own BOM import was judged by its group id (docs/FW-UPGRADE.md section 4)."""
        from sbmig.loop.convert import scrub_text
        return [" ".join(scrub_text(str(n), self.cfg).split())[:300] for n in list(notes)[:20]]

    def _upgrade_unavailable_cause(self) -> str:
        """프레임워크 업그레이드를 쓸 수 없을 때 어느 설정 때문인지 반환한다. 쓸 수 있으면 빈 문자열이다.
        기본 처리 방법 대신 reduced로 실행한 이유를 저널과 로그에 남길 때 쓴다."""
        ucfg = getattr(self.cfg, "upgrade", None)
        if ucfg is None or not bool(getattr(ucfg, "enabled", False)):
            return "upgrade.enabled is false"
        if not str(getattr(ucfg, "min_version", "") or "").strip():
            return "upgrade.min_version is empty"
        if not self._framework_name():
            return "the framework has no name"
        return ""

    def upgrade_available(self) -> bool:
        """프레임워크 업그레이드를 쓸 수 있으면 True를 반환한다.
        ``upgrade.enabled``, ``upgrade.min_version``, 프레임워크 이름이 모두 있어야 한다."""
        ucfg = getattr(self.cfg, "upgrade", None)
        return bool(ucfg is not None and ucfg.available() and self._framework_name())

    @property
    def upgrade_planned(self) -> bool:
        """이 실행에서 프레임워크 업그레이드를 적용할 예정이면 True를 반환한다. 접수 단계가 정한다."""
        return getattr(self, "_upgrade_pending", None) is not None

    def _upgrade_lookup(self) -> Any:
        """업그레이드의 대상 버전과 릴리스를 찾을 저장소 조회기를 반환한다. 전환과 같은 조회기다.
        만들 수 없으면 None을 반환한다."""
        return self._convert_version_lookup()

    def _step_framework_upgrade(self, pr: PhaseResult, step: PlanStep) -> bool:
        """``transform.framework_upgrade`` 단계를 실행한다. 레시피가 남긴 트리에 업그레이드를 적용하고 커밋한다.
        실패하면 레시피가 남긴 상태로 되돌리고 실행을 중단한다.

        docs/FW-UPGRADE.md section 11: `pipeline.upgrade_project` on the tree the recipes left, `check_result`,
        `_upgrade_apply_and_commit` (copies aside, commit `upgrade: framework on Spring Boot`), then
        `_upgrade_done` (report, flag, journal `framework_upgraded`, files) and `_upgrade_refresh` (what later
        stages read as the project's own). A failure stops the run (`_RunAborted` after `_upgrade_failed`)."""
        self._flush_notes(pr)
        p = getattr(self, "_upgrade_pending", None)
        report = self.report
        assert report is not None
        if p is None:
            pr.notes.append(f"{step.id}: no framework upgrade was planned at intake")
            return True
        from sbmig.loop import upgrade as up
        if self._dry_run:
            pr.notes.append(f"{step.id}: dry-run → framework upgrade not applied")
            self.ws.journal({"event": "framework_upgrade_skipped", "reason": "dry_run", "framework": p.framework})
            return True
        if self._recipes_missing:
            # 레시피가 돌지 않은 소스 위에 프레임워크의 jakarta 라인을 올리면 reduced보다 나쁘다. 올리지 않는다
            pr.notes.append(f"{step.id}: skipped — the recipes did not run ({self._recipes_missing})")
            self._upgrade_skipped(report, p.framework, up.SKIP_NO_RECIPES, self._recipes_missing,
                                  from_version=str(getattr(p.summary, "current_version", "") or ""))
            return True
        try:
            pipeline = importlib.import_module("sbmig.fwupgrade.pipeline")
            model = importlib.import_module("sbmig.fwupgrade.model")
            import dataclasses
            pom_facts = dataclasses.replace(p.facts.pom, asis_poms=self._asis_poms(p.rules))
            # 결과를 내기 전에 지울 임시 루트 pom은 업그레이드가 고치지도 보고하지도 않는다
            root_opt = up.generated_root_option(getattr(self, "_generated_root", None), self.generated_root_will_go())
            options = model.UpgradeOptions(framework=p.framework, core_match=p.core_match, facts=pom_facts,
                                           **({"generated_root": root_opt} if root_opt else {}))
            result = pipeline.upgrade_project(self.ws.root, p.rules, options)
            problems = list(getattr(result, "errors", None) or []) + list(pipeline.check_result(self.ws.root, result, p.rules))
        except Exception as e:  # noqa: BLE001 - 파이프라인의 버그도 보고서를 남기고 깨끗하게 멈춘다
            log.error("framework upgrade failed: %s", type(e).__name__, exc_info=True)
            self._upgrade_failed(report, e, "kept", after_recipes=True)
            raise _RunAborted(self.abort_reason or "framework upgrade failed") from None
        if problems:
            more = f" (+{len(problems) - 1} more)" if len(problems) > 1 else ""
            log.error("framework upgrade: %d problem(s) in the planned edits: %s", len(problems),
                      "; ".join(problems[:5]))
            self._upgrade_failed(report, f"{problems[0]}{more}", "kept", after_recipes=True)
            raise _RunAborted(self.abort_reason or "framework upgrade failed")
        if not getattr(result, "upgraded", False):
            from sbmig.loop import upgrade as up
            self._upgrade_skipped(report, p.framework, up.SKIP_NOTHING, str(result.reason or ""), result=result,
                                  rules=p.rules)
            pr.notes.append(f"{step.id}: nothing to change for the framework's Spring Boot line")
            return True
        if not self._upgrade_apply_and_commit(report, result, p.framework, p.rules):
            raise _RunAborted(self.abort_reason or "framework upgrade failed")
        info = report.upgrade
        pr.notes.append(f"{step.id}: framework {info.from_version or '?'} → {info.to_version} on Spring Boot "
                        f"{info.boot_version or '?'}, {len(result.edits)} file edit(s), {info.items_total} item(s)")
        self._upgrade_refresh(report)
        return True

    def _asis_poms(self, rules: Any) -> Optional[dict[str, bytes]]:
        """지금 트리에 있는 pom마다 as-is 스냅샷 커밋의 내용(올라온 그대로의 바이트)을 반환한다. 예외를 던지지 않는다.
        스냅샷이 없으면 None이다. 스냅샷에 없던 pom과 읽지 못한 내용, 크기 제한을 넘은 내용은 넣지 않는다.

        For the pom rules (`PomFacts.asis_poms`): a version the project pinned is told from one this run's recipes
        wrote. One `git cat-file --batch` over the snapshot's blobs, capped at `files.max_xml_kb`."""
        try:
            base = self.ws.first_commit()
            entries = self.ws.tree_entries(base)
        except Exception as e:  # noqa: BLE001 - 스냅샷이 없으면 비교할 것이 없다
            log.debug("framework upgrade: no as-is snapshot for the pom facts: %s", type(e).__name__)
            return None
        try:
            from sbmig.fwupgrade.contextxml import max_xml_bytes
            limit = max_xml_bytes(rules)
            wanted = [p for p in self.ws.pom_files() if p in entries]
            by_sha: dict[str, list[str]] = {}
            for p in wanted:
                by_sha.setdefault(entries[p][1], []).append(p)
            out: dict[str, bytes] = {}
            for sha, data, _size in self.ws._cat_blobs(list(by_sha), limit):   # noqa: SLF001 - 같은 패키지의 읽기 도구
                if data is not None:
                    for p in by_sha.get(sha, []):
                        out[p] = data
            return out
        except Exception as e:  # noqa: BLE001 - 읽지 못하면 빈 dict다. 그때 pom 규칙은 지금 트리만 본다
            log.warning("framework upgrade: the as-is poms could not be read: %s", type(e).__name__)
            return {}

    def _upgrade_refresh(self, report: RunReport) -> None:
        """업그레이드 커밋 뒤에 이후 단계가 "프로젝트 자신의 것"으로 읽는 정보를 업그레이드한 트리에서 다시 정한다.
        수정 루프에 업그레이드 기록을 주고, 버전 결정기를 업그레이드한 트리의 effective pom으로 다시 만든다. 예외를 던지지 않는다.

        Readers (docs/FW-UPGRADE.md section 11): `BuildFixLoop.upgrade` (scope facts, the fixer's target text) = `report.upgrade`;
        `BuildFixLoop._version_resolver`: the as-is capture (`depmgmt.json`, taken at intake from the uploaded tree)
        stays `asis`, the capture of the upgraded tree (`depmgmt-after-restructure.json`, `_effective_pom_after`)
        becomes `after` (None when it cannot be taken: then the as-is build's versions only). The framework guard
        compares an attempt with its commit's parent (`pre`), which is at or after the upgrade commit."""
        if self.loop is None:
            return
        self.loop.upgrade = report.upgrade
        try:
            from sbmig.build.effective import load_effective

            from .fixloop import VersionResolver
            try:
                asis = load_effective(self.ws) or None
            except Exception:  # noqa: BLE001 - as-is 캡처가 없으면 비워 둔다
                asis = None
            after = self._effective_pom_after()
            self.loop._version_resolver = VersionResolver(asis, after, self.loop._repository)  # noqa: SLF001
            self.ws.journal({"event": "framework_upgrade_facts", "after_capture": after is not None})
        except Exception as e:  # noqa: BLE001 - 버전 결정기를 다시 만들지 못해도 실행은 계속한다
            log.warning("framework upgrade: the fix loop's version facts were not refreshed: %s", type(e).__name__)

    def _upgrade_apply_and_commit(self, report: RunReport, result: Any, fw_name: str, rules: Any) -> bool:
        """편집을 쓰고 업그레이드 커밋을 만든다. 쓰기 전에 바뀔 파일을 모두 실행 폴더에 복사해 둔다.
        중간에 실패하면 복사본을 되돌리고 False를 반환한다. Ctrl-C 같은 중단도 되돌린 뒤 다시 던진다.

        `sbmig.loop.upgrade.EditApplier` copies to `<run dir>/upgrade/asis/`, writes `<run dir>/upgrade/apply.json`
        and then the edits; the commit stages the tree as usual plus the files the upgrade created, force-added
        even when ignore rules hide them (docs/FW-UPGRADE.md section 11). Before anything is written the step stops when an existing
        file it would change, move or remove is untracked at the commit before the step and hidden by the ignore
        rules (`upgrade.hidden_existing`). From the first copy aside to the commit or the completed roll back a
        SIGTERM in the main thread is an interrupt (`upgrade.sigterm_as_interrupt`). On a failure after
        the writes (the commit) the applier rolls back and the index is reset to the commit before the step (the
        recipes' commits stay). The aside folder and the marker are removed after the commit (they
        hold copies of the project's own files) and after a complete roll back."""
        from sbmig.loop import upgrade as up
        pre = self.ws.head()
        udir = self.ws.run_dir / up.UPGRADE_DIR
        aside, marker = udir / up.ASIDE_DIR, udir / up.MARKER_FILE
        ap = up.EditApplier(self.ws.root, list(result.edits), aside, marker)
        try:
            ap.check()
        except up.ApplyRefused as e:
            log.error("framework upgrade: the edits were refused before writing: %s", e)
            return self._upgrade_failed(report, str(e), "kept", after_recipes=True)
        hidden = up.hidden_existing(self.ws._git, pre, ap.touched)
        if hidden:
            # 무시 규칙에 가려진 기존 파일은 나중의 되돌리기가 복구하지 못한다. 아무것도 쓰기 전에 멈춘다
            log.error("framework upgrade: %d existing file(s) hidden by the ignore rules would change", len(hidden))
            return self._upgrade_failed(report, up.hidden_reason(hidden), "kept", after_recipes=True, limit=700)
        with up.sigterm_as_interrupt():
            try:
                ap.apply()
                # 업그레이드가 새로 만든 파일은 무시 규칙에 걸려도 커밋에 넣는다. 기존 파일은 강제로 넣지 않는다
                self._upgrade_add_created(ap.created)
                sha = self.ws.commit(up.UPGRADE_COMMIT, allow_empty=True)
                if sha == pre:
                    raise RuntimeError("the upgrade commit was not made")
            except up.ApplyRefused as e:
                return self._upgrade_failed(report, str(e), "kept", after_recipes=True)
            except up.ApplyFailed as e:
                self._upgrade_git_back(pre)
                return self._upgrade_failed(report, e, "restored" if e.restored else "lost", where=str(aside),
                                            left=e.left, after_recipes=True)
            except BaseException as e:  # noqa: BLE001 - 커밋이 실패해도 되돌린다. Ctrl-C는 되돌린 뒤 다시 던진다
                # apply()가 이미 되돌렸으면 그 결과를 쓴다. 두 번 되돌리지 않는다
                problem, left = ap.rollback() if ap.started else ("", [])
                self._upgrade_git_back(pre)
                tree = "restored" if not problem and not left else "lost"
                if not isinstance(e, Exception):
                    self._upgrade_failed(report, e, tree, where=str(aside), left=left, after_recipes=True,
                                         interrupted=True)
                    raise
                return self._upgrade_failed(report, e, tree, where=str(aside), left=left, after_recipes=True)
        try:
            ap.finish()
        except OSError as e:
            log.warning("framework upgrade: the copies of the files were not removed from %s: %s", aside, e)
        return self._upgrade_done(report, result, fw_name, sha, rules)

    def _upgrade_add_created(self, created: list[str]) -> None:
        """업그레이드가 새로 만든 파일을 무시 규칙과 상관없이 index에 넣는다. 그래야 나중의 되돌리기가 지우지 않는다.

        Only files the applier created (no copy aside: their content is the upgrade's own) are force-added; a
        file that existed is staged by the commit's ordinary `add -A` and never forced (docs/FW-UPGRADE.md section 11)."""
        present = [p for p in created if (self.ws.root / p).is_file()]
        for i in range(0, len(present), 200):
            chunk = present[i:i + 200]
            if self.ws._git("add", "-f", "--", *chunk, check=False).returncode != 0:
                for one in chunk:
                    self.ws._git("add", "-f", "--", one, check=False)

    def _upgrade_git_back(self, base: str) -> None:
        """실패한 업그레이드의 커밋과 index를 단계 전 커밋으로 되돌린다. 작업 트리는 건드리지 않는다. 예외를 던지지 않는다."""
        try:
            if self.ws.head() != base:
                self.ws._git("reset", "-q", "--soft", base)
            self.ws._git("reset", "-q", base, check=False)      # index만 단계 전 커밋으로 맞춘다
        except Exception as e:  # noqa: BLE001 - git 정리 실패는 로그에만 남긴다
            log.warning("framework upgrade: git could not be reset to the commit before the step: %s",
                        type(e).__name__)

    def _upgrade_unavailable(self, report: RunReport, what: str, fix: str) -> bool:
        """프레임워크 업그레이드를 쓸 수 없어서 실행을 중단한다. 플래그 ``aborted:upgrade-unavailable``을 붙인다.
        중단 사유는 빠진 설정이나 아티팩트를 이름으로 말한다. 항상 False를 반환한다."""
        from sbmig.loop.upgrade import FLAG_UNAVAILABLE, UNAVAILABLE_PREFIX
        self._flag(FLAG_UNAVAILABLE)
        reason = f"{UNAVAILABLE_PREFIX}{what}" + (f" — {fix}" if fix else "")
        self._abort(report, reason)
        self.ws.journal({"event": "framework_upgrade_unavailable", "reason": reason})
        return False

    def _upgrade_failed(self, report: RunReport, err: BaseException | str, tree: str, *, where: str = "",
                        left: Optional[list[str]] = None, after_recipes: bool = False,
                        interrupted: bool = False, limit: int = 300) -> bool:
        """업그레이드가 실패해서 실행을 중단한다. 플래그 ``aborted:upgrade-failed``를 붙이고 항상 False를 반환한다.
        중단 사유는 프로젝트가 지금 어떤 상태인지 그대로 말한다.
        - ``kept``: 작업 트리를 건드리기 전에 실패했다
        - ``restored``: 쓰던 파일을 모두 되돌렸다
        - ``lost``: 다 되돌리지 못했다. 사유에 복사본이 있는 곳(``where``)과 남은 경로(``left``)를 쓴다
        ``after_recipes``면 변환 단계의 실패다. 되돌린 상태는 레시피가 남긴 트리다.

        An exception's text goes through `sbmig.loop.convert.scrub_text` (it may quote a project path, never a
        value: the pipeline keeps no value in its sentences)."""
        from sbmig.loop.convert import scrub_text
        from sbmig.loop.upgrade import FAILED_PREFIX, FLAG_FAILED, failed_tail
        self._flag(FLAG_FAILED)
        if isinstance(err, str):
            text = err
        else:
            cause = getattr(err, "cause", None) or err
            text = f"{type(cause).__name__}: {cause}" if str(cause) else type(cause).__name__
        msg = " ".join(scrub_text(text, self.cfg).split())[:limit]
        reason = f"{FAILED_PREFIX}{msg} — {failed_tail(tree, after_recipes, where, left)}"
        self._abort(report, reason)
        ev: dict[str, Any] = {"event": "framework_upgrade_failed", "reason": reason, "tree": tree,
                              "after_recipes": bool(after_recipes), **({"interrupted": True} if interrupted else {})}
        if where and tree == "lost":
            ev.update(asis_dir=where, left=list(left or [])[:50])
        self.ws.journal(ev)
        return False

    def _upgrade_skipped(self, report: RunReport, fw_name: str, reason: str, detail: str, *, from_version: str = "",
                         result: Any = None, rules: Any = None, record: bool = True) -> bool:
        """올릴 것이 없어 트리를 그대로 두고 reduced처럼 계속한다. 저널 한 줄과 인수인계 한 줄을 남긴다.
        ``reason``은 ``sbmig.loop.upgrade``의 건너뛴 이유 코드다. ``record``가 False면 ``report.upgrade``를 채우지 않는다."""
        from sbmig.loop import upgrade as up
        from sbmig.loop.convert import scrub_text
        if record:
            if result is not None:
                info = up.upgrade_info(result, "", up.item_cap(rules))
            else:
                from sbmig.core.models import UpgradeInfo
                info = UpgradeInfo(upgraded=False, framework=fw_name, from_version=from_version)
            info.upgraded = False
            report.upgrade = info
        self.ws.journal({"event": "framework_upgrade_skipped", "reason": reason, "framework": fw_name,
                         "detail": scrub_text(detail, self.cfg)[:300]})
        log.info("프레임워크 업그레이드 - 올리지 않고 프로젝트를 그대로 둠 (%s)", reason)
        self._upgrade_back_to_reduced(report, reason)
        line = up.skipped_line(reason, getattr(self, "_recipes_applied", []),
                               getattr(self._normalization, "state", "") == "normalized")
        if line and line not in report.manual_followups:
            report.manual_followups.append(line)
        return True

    def _upgrade_back_to_reduced(self, report: RunReport, why: str = "") -> None:
        """업그레이드를 적용하지 않은 실행의 프로필을 reduced 방식으로 되돌린다. 예외를 던지지 않는다.
        ``way``를 비우고 수정 루프는 ``framework.fix_loop``를 따른다. 프로필의 이유, 계획의 범위 노트, 인수인계의
        프레임워크 줄도 이번 실행이 실제로 한 일로 바꾼다.

        docs/FW-UPGRADE.md section 11: everything AFTER the skip is the way `reduced` (fix loop setting and scope,
        KB, guard, remediation); what the recipes already did is not rewritten. `_mark_upgraded` set
        `way="upgrade"`, `fix_loop=upgrade.fix_loop` and `reason=upgrade_reason(...)`; the planner's scope note
        said "(upgrade.fix_loop)". The swapped hand-over line names the recipes that ran (none = no conversion)
        and never says "JDK 21 and Jakarta only". `profile.json` and `plan.json` are saved again."""
        prof = self.profile
        use = getattr(prof, "framework", None) if prof is not None else None
        if use is None or getattr(use, "way", "") != "upgrade":
            return
        try:
            from sbmig.analyze import framework as fw
            from sbmig.loop import upgrade as up
            from sbmig.plan.planner import FRAMEWORK_UPGRADE, is_upgrade_scope_note, skipped_scope_note
            names = up.recipe_names(getattr(self, "_recipes_applied", []))
            back = use.model_copy(update={
                "way": "", "fix_loop": bool(getattr(self.cfg.framework, "fix_loop", False)),
                "reason": f"framework upgrade not applied ({why or 'skipped'}) at the step {FRAMEWORK_UPGRADE} → "
                          "scope jdk-jakarta, the way 'reduced' from then on"})
            old_line = fw.framework_followup(use)
            new_line = self._skipped_framework_line(fw, use, names)
            prof.framework = back
            if old_line and old_line in report.manual_followups:
                i = report.manual_followups.index(old_line)
                if new_line and new_line not in report.manual_followups:
                    report.manual_followups[i] = new_line
                else:
                    del report.manual_followups[i]
            plan = self.plan
            if plan is not None:
                for k, n in enumerate(plan.notes):
                    if is_upgrade_scope_note(n):
                        plan.notes[k] = skipped_scope_note(prof, names, why or "skipped")   # 같은 목록을 루프도 본다
                try:
                    self.ws.save_model("plan.json", plan)
                except Exception as e:  # noqa: BLE001 - 계획 파일을 다시 쓰지 못해도 실행은 계속한다
                    log.warning("plan.json not re-saved after the reset: %s", type(e).__name__)
            self.ws.journal({"event": "framework_way", "way": "reduced", "fix_loop": bool(back.fix_loop),
                             "recipes": names})
            self.ws.save_model("profile.json", prof)
        except Exception as e:  # noqa: BLE001 - 프로필을 되돌리지 못해도 실행은 계속한다
            log.warning("framework upgrade: the profile was not set back to the way 'reduced': %s", type(e).__name__)

    @staticmethod
    def _skipped_framework_line(fw: Any, use: Any, names: list[str]) -> str:
        """업그레이드를 건너뛴 실행의 프레임워크 인수인계 줄을 만든다. 적용한 레시피를 쓰고, 없으면 변환하지 않았다고 쓴다."""
        head = fw.upgrade_outcome_line(use, False, built=False, reason=True)
        if not head:
            return ""
        if names:
            return f"{head} 이번 실행에서 적용한 자동 변환 레시피: {', '.join(names)}."
        return f"{head} 이번 실행에서는 자동 변환(OpenRewrite)이 실행되지 않았거나 실패해 JDK 21, Jakarta 변환도 하지 않았습니다."

    def _upgrade_done(self, report: RunReport, result: Any, fw_name: str, sha: str, rules: Any) -> bool:
        """업그레이드한 결과를 기록한다. 플래그, 저널, ``report.upgrade``, upgrade/summary.json과 items.json을 남긴다.
        코드 변경 화면과 changes.patch의 기준 커밋은 바꾸지 않는다. as-is 스냅샷부터 보여 준다.

        Unlike the conversion (`_convert_done`), `ws.change_base_commit` is left alone: the upgrade edits the
        uploaded project in place, and the requester sees those edits with the recipes' in the code-change view."""
        from sbmig.loop import upgrade as up
        info = up.upgrade_info(result, sha, up.item_cap(rules))
        report.upgrade = info
        self._flag(up.FLAG_UPGRADED)
        # 업그레이드가 만든 애플리케이션 클래스. XML 빈 정의를 옮기는 단계가 읽는다
        self._bean_java_note_apps(lambda: up.generated_app_classes(result))
        udir = self.ws.run_dir / up.UPGRADE_DIR
        try:
            udir.mkdir(parents=True, exist_ok=True)
            (udir / up.SUMMARY_FILE).write_text(info.model_dump_json(indent=2), encoding="utf-8")
            (udir / up.ITEMS_FILE).write_text(json.dumps(up.item_dicts(result), ensure_ascii=False, indent=2),
                                              encoding="utf-8")
        except OSError as e:
            log.warning("framework upgrade: upgrade/summary.json or items.json not written: %s", e)
        # 웹 화면이 report.json보다 먼저 읽는 줄이다. 확인 항목과 오류는 개수만 넣는다
        self.ws.journal({"event": "framework_upgraded", "framework": info.framework,
                         "from_version": info.from_version, "to_version": info.to_version,
                         "boot_version": info.boot_version, "modules": list(info.modules), "counts": dict(info.counts),
                         "items_total": int(info.items_total), "items": int(info.items_total),
                         "errors": len(info.errors), "kept_xml": list(info.kept_xml), "removed": len(info.removed),
                         "xml_files": len(info.xml_files),
                         **({"notes": ["the tree has more entries than the walk's budget: xml_files holds only the "
                                       "Spring XML files seen before the budget ended"]}
                            if any(i.code == "UNREADABLE" and i.what == "entry-limit"
                                   for i in getattr(result, "items", None) or []) else {}),
                         "moved": len(info.moved), "commit": sha})
        log.info("프레임워크 업그레이드 완료 - %s %s -> %s (Spring Boot %s), 모듈 %d개, 확인 항목 %d건",
                 info.framework, info.from_version or "?", info.to_version, info.boot_version or "?",
                 len(info.modules), info.items_total)
        return True

    def _mark_upgraded(self, report: RunReport, profile: ProjectProfile, use: Any) -> Any:
        """프레임워크 업그레이드를 적용할 실행이면 프로필의 프레임워크 정보에 그 사실을 적는다.
        ``way``는 ``upgrade``, 수정 루프는 ``upgrade.fix_loop``, 범위는 언제나 jdk-jakarta다(재구성하지 않는다).
        분석이 프레임워크 근거를 찾지 못했으면 접수에서 찾은 core 아티팩트를 근거로 넣는다. 예정이 없으면 그대로 반환한다.

        docs/FW-UPGRADE.md section 11: forced whatever `framework.scope` says and whether or not the analyzer found evidence of its
        own. `reason` carries the planned versions for the planner's scope note (`sbmig.plan.planner.upgrade_reason`);
        the evidence stays the analysis of the uploaded tree."""
        p = getattr(self, "_upgrade_pending", None)
        if p is None:
            return use
        from sbmig.core.models import FrameworkEvidence, FrameworkUse
        from sbmig.loop.upgrade import WAY
        from sbmig.plan.planner import upgrade_reason
        ucfg = getattr(self.cfg, "upgrade", None)
        if use is None:
            use = FrameworkUse(patterns=list(self.cfg.framework.patterns()))
        evidence = list(use.evidence)
        if not evidence:
            s = p.summary
            where = next((d.pom for m in s.modules for d in m.family if d.artifact_id == s.core), "pom.xml")
            evidence = [FrameworkEvidence(artifact=f"{s.group_id}:{s.core}", version=str(s.current_version or ""),
                                          source="direct", where=where)]
        use = use.model_copy(update={
            "way": WAY, "fix_loop": bool(getattr(ucfg, "fix_loop", True)), "scope": "jdk-jakarta",
            "evidence": evidence, "name": use.name or p.framework,
            "reason": upgrade_reason(p.facts.target, p.facts.pom.boot_version if p.facts.pom else "")})
        profile.framework = use
        try:
            self.ws.save_model("profile.json", profile)
        except Exception as e:  # noqa: BLE001 - 프로필 파일을 다시 쓰지 못해도 실행은 계속한다
            log.warning("profile.json not re-saved after the upgrade mark: %s", type(e).__name__)
        return use

    def _upgrade_not_applied(self, report: RunReport, use: Any) -> None:
        """업그레이드를 골랐지만 접수에서 올리지 않기로 했는데 분석이 프레임워크 프로젝트로 보면 그 사실을 알린다.
        저널 ``framework_upgrade_skipped``와 인수인계 한 줄이다. 이번 실행은 reduced 방식이다."""
        why = getattr(self, "_upgrade_not_planned", "")
        if not why or self.upgrade_planned or use is None or not getattr(use, "found", False):
            return
        from sbmig.loop import upgrade as up
        self._upgrade_skipped(report, self._framework_name(), why, f"analysis found the framework ({use.reason})"[:300])
        self._upgrade_not_planned = ""

    def _fix_loop_key(self) -> str:
        """수정 루프를 정하는 설정 이름을 반환한다. 업그레이드한 실행은 ``upgrade.fix_loop``다."""
        return fix_loop_key(getattr(self.profile, "framework", None) if self.profile is not None else None)

    def _intake_layout(self, report: RunReport) -> bool:
        """접수 단계에서 pom 구성을 정리한다. 모두 effective-pom 캡처와 다른 Maven 호출보다 먼저 실행한다.
        - 다른 모듈을 복사해 둔 폴더는 이후 검사에서 뺀다
        - 모듈이 프로젝트에 없는 EAR 루트는 거부한다. EAR에는 코드가 없고, 그 WAR 의존성이 back 모듈로 들어가면 안 된다
        - 루트 pom 없이 서로 의존하는 형제 pom이 있으면 루트 aggregator pom을 만든다
        - reactor에 두 번 포함된 모듈의 중복 ``<module>``을 지운다

        Company shape: APP/BATCH, APP/WEB, APP/EAR without a root pom -> one reactor, merged by the
        restructure (`layout.generate_aggregator`). The stray-pom pass runs first: every later step must see
        the clean pom set."""
        try:
            from sbmig.analyze.aggregator import ear_without_modules
        except ImportError:  # pragma: no cover
            return True
        self._intake_stray_poms(report)          # 이후 단계가 정리된 pom 목록을 보도록 가장 먼저 실행한다
        self._intake_unreadable_poms(report)     # 숨긴 폴더를 뺀 트리에서 본다
        why = ear_without_modules(self.ws)
        if why:
            report.flags.append("ear-without-modules")
            self._abort(report, why)
            self.ws.journal({"event": "ear_without_modules", "reason": why})
            return False
        if getattr(self.cfg.layout, "generate_aggregator", True):
            self._intake_aggregator(report)
        self._intake_reactor_dedupe(report)
        self._intake_build_extensions(report)     # 받을 수 없는 확장은 모든 Maven 호출을 막는다. 첫 호출 전에 정리한다
        return True

    def _intake_jdk_tools_jar(self, report: RunReport) -> None:
        """JDK의 ``tools.jar``를 system scope로 선언한 의존성을 첫 Maven 호출 전에 모든 pom에서 지우고 커밋한다.
        JDK 9부터 이 파일이 없고, 개발자 PC의 경로가 적혀 있으면 다른 OS의 Maven은 pom을 읽지도 못한다.
        올린 그대로 빌드하는 복사본에는 ``_jdk_tools_back``이 다시 넣는다. 예외를 던지지 않는다.

        Contract v2.1z-fi: `sbmig.analyze.jdk_tools_jar`; switch `intake.drop_jdk_tools_jar`; flag
        `jdk-tools-jar-removed`, journal `jdk_tools_jar`, one hand-over line."""
        self._jdk_tools_removed = []
        try:
            from sbmig.analyze import jdk_tools_jar as jt
            removed = jt.strip(self.ws, self.cfg)
            if not removed:
                return
            self._jdk_tools_removed = removed
            self.ws.commit(jt.commit_message(removed))
            self._flag(jt.FLAG)
            line = jt.followup(removed)
            if line not in report.manual_followups:
                report.manual_followups.append(line)
            log.info("접수: JDK의 tools.jar 선언 %d개 제거: %s", len(removed),
                     ", ".join(f"{r.key} in {r.pom}" for r in removed))
            self.ws.journal(jt.journal(removed))
        except Exception as e:  # noqa: BLE001 - 지우지 못하면 선언이 남고 Maven이 그 오류를 보고한다
            log.warning("jdk tools.jar check failed: %s: %s", type(e).__name__, e)

    def _jdk_tools_back(self, tree: Path, home: str) -> None:
        """올린 그대로 빌드할 복사본에 접수가 지운 JDK tools.jar 선언을 다시 넣는다. 그 JDK에 파일이 있을 때만 한다.
        예외를 던지지 않는다."""
        if not self._jdk_tools_removed:
            return
        try:
            from sbmig.analyze import jdk_tools_jar as jt
            if jt.has_tools_jar(home):
                jt.put_back(tree, self._jdk_tools_removed)
        except Exception as e:  # noqa: BLE001 - 넣지 못하면 선언 없이 빌드한다
            log.warning("jdk tools.jar not put into the as-is copy: %s: %s", type(e).__name__, e)

    def _intake_build_extensions(self, report: RunReport) -> None:
        """배포 전송에만 쓰는 build extension을 첫 Maven 호출 전에 모든 pom에서 지운다.
        패키징에는 필요 없는데, 저장소에 없으면 Maven이 ``Unresolveable build extension``으로 멈추기 때문이다.
        지우는 대상은 ``knowledge/libraries/build_extensions.yml`` 목록에 있는 확장이다. 목록에 없으면 기록만 한다.
        지우면 커밋하고 플래그 ``deploy-extensions-removed``와 인수인계 줄을 남긴다. 예외를 던지지 않는다.

        Switch `intake.strip_deploy_extensions`; journal `build_extensions`."""
        if not getattr(self.cfg.intake, "strip_deploy_extensions", True):
            return
        try:
            from sbmig.analyze import build_extensions as bx
            res = bx.strip_deploy_extensions(self.ws, self.cfg)
            if not res.removed and not res.kept:
                return
            if res.removed:
                self.ws.commit(bx.commit_message(res))
                self._flag("deploy-extensions-removed")
                report.manual_followups.extend(f for f in bx.followups(res) if f not in report.manual_followups)
                log.info("접수: 배포 전송 빌드 확장 %d개 제거 (%s) — mvn deploy 전용이라 패키징과 OpenRewrite 에 필요 없다",
                         len(res.removed), ", ".join(f"{r.coordinates} in {r.where()}" for r in res.removed))
            for pom, coords in res.kept:
                log.info("접수: 빌드 확장 %s (%s) 은 배포 전송 목록에 없어 그대로 둔다 — 저장소에 없으면 수정 루프가 다룬다", coords, pom)
            self.ws.journal({"event": "build_extensions", "removed": [f"{r.coordinates} in {r.where()}" for r in res.removed],
                             "kept": [f"{c} in {p}" for p, c in res.kept], "poms": res.poms_changed})
        except Exception as e:  # noqa: BLE001 - 실패해도 Maven이 같은 오류를 보고하니 그대로 계속한다
            log.warning("build extension check failed: %s: %s", type(e).__name__, e)

    def _intake_project_settings(self, report: RunReport) -> None:
        """프로젝트의 ``.mvn/maven.config``가 자기 settings를 지정하면 플래그와 인수인계 줄을 한 번 남긴다.
        ``build.ignore_project_mvn``이 켜져 있으면 ``.mvn`` 폴더 전체를 쓰지 않았다는 안내를 대신 남긴다.
        파일은 바꾸지 않는다. 예외를 던지지 않는다.

        Flag `project-maven-settings-ignored`, or `-used` when Maven still reads a project `-gs`
        (`sbmig.build.mvn.project_settings_note`); journal `project_maven_settings`. The exit code does not
        change."""
        from sbmig.build.mvn import ignore_project_mvn
        if ignore_project_mvn(self.cfg):
            self._intake_project_mvn(report)
            return
        try:
            from sbmig.build.mvn import project_maven_settings, project_settings_ignored, project_settings_note
            found = project_maven_settings(self.ws.root)
            note = project_settings_note(self.cfg, found)
        except Exception as e:  # noqa: BLE001 - 안내 때문에 실행을 멈추지 않는다
            log.debug("project maven settings check failed: %s: %s", type(e).__name__, e)
            return
        if note is None or found is None:
            return
        flag, line = note
        ignored = project_settings_ignored(self.cfg, found)
        self._flag(flag)
        if line not in report.manual_followups:
            report.manual_followups.append(line)
        log.info("intake: %s names its own Maven settings (%s): %s", found.path, found.shown(),
                 "ignored, every build uses the server's settings" if ignored
                 else "Maven still reads its global settings")
        self.ws.journal({"event": "project_maven_settings", "file": found.path, "settings": found.settings,
                         "global_settings": found.global_settings, "offline": found.offline, "ignored": ignored})

    def _intake_project_mvn(self, report: RunReport) -> None:
        """프로젝트의 ``.mvn`` 폴더를 빌드에 쓰지 않았다는 플래그와 인수인계 줄을 한 번 남긴다.
        폴더는 바꾸지 않는다. 예외를 던지지 않는다.

        Flag `project-mvn-ignored` (`sbmig.build.mvn.project_mvn_note`); journal `project_mvn` lists what each
        non-empty `.mvn` folder holds and which options are carried over to the command line."""
        try:
            from sbmig.build.mvn import maven_basedir, project_mvn_folders, project_mvn_note
            folders = project_mvn_folders(self.ws.root, skip=getattr(self.ws, "ignored_dirs", ()) or ())
            note = project_mvn_note(self.cfg, folders)
            if note is None:
                return
            basedir = str(maven_basedir())
        except Exception as e:  # noqa: BLE001 - 안내 때문에 실행을 멈추지 않는다
            log.debug("project .mvn check failed: %s: %s", type(e).__name__, e)
            return
        flag, line = note
        self._flag(flag)
        if line not in report.manual_followups:
            report.manual_followups.append(line)
        carried: list[str] = []
        for f in folders:
            carried += [a for a in f.carried() if a not in carried]
        log.info("intake: %s not read by Maven in this run (MAVEN_BASEDIR=%s); carried over to the command line: %s",
                 ", ".join(f.rel for f in folders), basedir, " ".join(carried) or "nothing")
        self.ws.journal({"event": "project_mvn", "basedir": basedir, "carried": carried, "folders": [
            {"dir": f.rel, "maven_config": list(f.maven_config.options) if f.maven_config is not None else None,
             "jvm_config": f.jvm_options if f.has_jvm_config else None,
             "extensions": f.extensions if f.has_extensions else None,
             "wrapper": f.wrapper, "other_files": f.other_files, "carried": f.carried()} for f in folders]})

    def _intake_stray_poms(self, report: RunReport) -> None:
        """IDE 출력이나 백업 폴더에 복사된 pom을 찾아 그 폴더를 ``ws.ignored_dirs``에 넣는다.
        구조 검토가 이 복사본을 모듈로 등록하면 reactor 중복으로 빌드가 막히기 때문이다.
        플래그 ``stray-pom-ignored``와 복사본마다 인수인계 줄을 남긴다. 파일은 바꾸지 않고, 예외를 던지지 않는다.

        Detector: `sbmig.analyze.pom_parser.find_stray_pom_copies` (same g:a as another pom). Every scan
        prunes `ignored_dirs` like build output. Journal `stray_pom_ignored`."""
        try:
            from sbmig.analyze.pom_parser import find_stray_pom_copies
            strays = find_stray_pom_copies(self.ws)
        except Exception as e:  # noqa: BLE001 - 찾지 못해도 실행은 계속한다
            log.debug("stray pom detection failed: %s: %s", type(e).__name__, e)
            return
        if not strays:
            return
        # 폴더 아래의 pom이 모두 복사본에 속할 때만 그 폴더를 숨긴다. 아니면 그 pom을 복사본으로 보지 않는다
        try:
            from sbmig.analyze.pom_parser import guard_stray_copies
            strays = guard_stray_copies(self.ws, strays)
        except Exception as e:  # noqa: BLE001 - 확인하지 못하면 아무 폴더도 숨기지 않는다
            log.debug("stray pom folder check failed: %s: %s", type(e).__name__, e)
            return
        if not strays:
            return
        ignored = getattr(self.ws, "ignored_dirs", None)
        if isinstance(ignored, set):
            ignored.update(st.dir for st in strays if st.dir)
        self._flag("stray-pom-ignored")
        for st in strays:
            line = stray_pom_followup(st)
            if line not in report.manual_followups:
                report.manual_followups.append(line)
        # 운영자가 화면을 보고 옮겨 쓰는 한국어 한 줄
        log.info("접수: pom 복사본 %d개 무시 — %s", len(strays),
                 "; ".join(f"{st.path} (= {st.duplicate_of}, {st.coordinates})" for st in strays))
        self.ws.journal({"event": "stray_pom_ignored", "poms": [st.path for st in strays],
                         "duplicates_of": [st.duplicate_of for st in strays],
                         "coordinates": [st.coordinates for st in strays], "dirs": sorted(st.dir for st in strays)})

    def _intake_unreadable_poms(self, report: RunReport) -> None:
        """XML로 읽지 못했고 어느 pom도 모듈이나 부모로 가리키지 않는 pom을 이번 실행에서 빼고 한 번 이름을 남긴다.
        파일은 건드리지 않는다. 예외를 던지지 않는다.

        Contract v2.1z-eo part 2, P2-R1: one Handover line per pom (`pom_only.UNREADABLE_LINE`), flag
        `pom-unreadable-left-out`, journal `pom_unreadable_left_out` {poms}. The set is
        `pom_parser.unreadable_left_out`; `parse_poms` gives no warning for those poms, so the plan and the
        Handover's technical notes do not repeat it, and `_report_parse_problems` drops them (P2-R2)."""
        from sbmig.analyze.pom_only import UNREADABLE_EVENT, UNREADABLE_FLAG, UNREADABLE_LINE
        from sbmig.analyze.pom_parser import unreadable_left_out
        poms = unreadable_left_out(self.ws)
        self._unreadable_left_out = list(poms)
        if not poms:
            return
        for pom in poms:
            line = UNREADABLE_LINE.format(pom=pom)
            if line not in report.manual_followups:
                report.manual_followups.append(line)
        if UNREADABLE_FLAG not in report.flags:
            report.flags.append(UNREADABLE_FLAG)
        self.ws.journal({"event": UNREADABLE_EVENT, "poms": list(poms)})
        log.info("접수: XML로 읽지 못했고 어느 pom도 가리키지 않는 pom %d개를 이번 실행에서 뺌 (파일은 그대로 둠) - %s",
                 len(poms), ", ".join(poms))

    def _wall_left_out_poms(self, loop: Any) -> None:
        """접수가 이번 실행에서 뺀 pom을 수정 루프에 알린다. 그 pom을 바꾼 시도는 거부하고 요청에도 한 줄로 알린다.
        뺀 pom이 없으면 아무것도 하지 않는다.

        Contract v2.1z-eq: the list is `_unreadable_left_out` (the intake's); the loop's `edit_guard` is composed
        with `left_out_pom_guard` (both must hold) and `loop.left_out_poms` adds the request line."""
        from .fixloop import left_out_pom_guard
        poms = list(getattr(self, "_unreadable_left_out", None) or [])
        if not poms or loop is None:
            return
        loop.left_out_poms = poms
        loop.edit_guard = left_out_pom_guard(poms, loop.edit_guard)

    def _left_out_refusal(self, changed: list[str]) -> str:
        """구조 검토의 수정이 이번 실행에서 뺀 pom을 건드렸는지 확인한다. 빌드에 쓰지 않는 pom은 받은 그대로 둬야 한다.
        건드렸으면 거부 문장을 반환하고, 호출하는 쪽은 그 수정을 모두 버린다. 아니면 빈 문자열이다."""
        from .fixloop import _status_paths, left_out_pom_guard
        poms = list(getattr(self, "_unreadable_left_out", None) or [])
        if not poms:
            return ""
        touched = sorted({str(x) for x in [*changed, *_status_paths(self.ws)] if x})
        return str(left_out_pom_guard(poms)(self.ws, "", touched) or "")

    def _intake_aggregator(self, report: RunReport) -> None:
        """루트 pom이 없고 형제 pom이 서로 의존하면 루트 aggregator pom을 만들고 커밋한다.
        파일 쓰기에 실패하면 후속 조치 한 줄만 남기고 실행을 계속한다."""
        from sbmig.analyze.aggregator import (plan_aggregator, profile_reading_problem, put_back_profile_modules,
                                              set_aside_profile_modules, write_aggregator)
        plan = plan_aggregator(self.ws)
        if plan is None:
            # 예전처럼 읽어 계획이 없는 트리도 프로필 모듈을 따라가지 않은 이유를 알린다
            self._note_profile_not_set_aside(report, profile_reading_problem(self.ws))
            return
        records: list[dict[str, Any]] = []
        # 실행하는 동안 프로필의 모듈 목록을 치워 둔다. 하나라도 쓰지 못하면 모두 되돌리고 예전처럼 계획한다
        if plan.set_aside:
            from sbmig.analyze.aggregator import NOT_SAFE, SetAsideWriteError
            try:
                records = set_aside_profile_modules(self.ws, plan)
            except SetAsideWriteError as e:
                log.warning("profile module lists not set aside: %s", e)
                fallback = plan_aggregator(self.ws, profiles=False)
                if fallback is None:
                    self._note_profile_not_set_aside(report, NOT_SAFE.format(pom=e.pom))
                    return
                plan = fallback
                plan.profile_not_set_aside = NOT_SAFE.format(pom=e.pom)
        try:
            path = write_aggregator(self.ws, plan, restructure_follows=self._restructure_follows())
            if records:
                rec = logs_dir(self.ws) / PROFILE_MODULES_RECORD
                rec.parent.mkdir(parents=True, exist_ok=True)
                rec.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
            self.ws.commit(f"intake: generated root aggregator pom ({', '.join(plan.modules)})")
        except Exception as e:  # 실패하면 분석은 루트 pom이 없는 상태를 그대로 본다. 실행은 계속한다
            if records:
                put_back_profile_modules(self.ws, records)    # 치운 목록은 바로 되돌린다
            log.warning("could not write the aggregator pom: %s", e)
            report.manual_followups.append(f"sibling poms without a root pom: the aggregator pom could not be written ({type(e).__name__}: {e}) — add a root pom.xml listing {', '.join(plan.modules)}")
            return
        if "aggregator-generated" not in report.flags:
            report.flags.append("aggregator-generated")
        msg = generated_root_line(path, plan)
        report.manual_followups.append(msg)
        self._generated_root = {"path": path, "modules": list(plan.modules), "line": msg}
        # 모두 치울 수 없으면 아무것도 치우지 않고 예전처럼 읽었다. 그 이유를 알린다
        self._note_profile_not_set_aside(report, plan.profile_not_set_aside)
        if records:
            self._generated_root["set_aside"] = [{"pom": r["pom"], "profiles": list(r["profiles"])} for r in records]
            self._generated_root["set_aside_records"] = records
        if plan.profile_modules:
            # 프로필 안에서만 나열된 모듈도 루트가 나열한다. 최상위 pom은 그대로 modules의 앞부분이다
            self._generated_root["profile_modules"] = list(plan.profile_modules)
            self._generated_root["profile_ids"] = list(dict.fromkeys(
                pid for pl in plan.profile_listings for pid in pl.profiles))
        if plan.profile_skipped:
            # 루트에 넣지 않은 pom은 이번 실행에서 빌드되지 않는다. 그 사실을 따로 알린다
            report.manual_followups.append(PROFILE_SKIPPED_LINE.format(
                poms=", ".join(p for p, _ in plan.profile_skipped),
                why="; ".join(dict.fromkeys(w for _, w in plan.profile_skipped))))
            self._generated_root["profile_skipped"] = [list(x) for x in plan.profile_skipped]
        if plan.excluded:
            # 빠진 pom은 <modules>에 넣고 다시 실행하면 함께 이관된다. 그래서 인수인계에 따로 남긴다
            left = LEFT_OUT_LINE.format(poms=", ".join(plan.excluded), module=plan.main_module)
            report.manual_followups.append(left)
            self._generated_root["left_out_line"] = left
            self._generated_root["excluded"] = list(plan.excluded)
        if plan.parent_only:
            self._generated_root["parent_only"] = list(plan.parent_only)
        if plan.parent_linked:
            from sbmig.analyze.aggregator import PARENT_LINK
            line = PARENT_LINKED_LINE.format(pairs=capped_names(
                [PARENT_LINK.format(pom=c, parent=p) for c, p in plan.parent_linked]))
            report.manual_followups.append(line)
            self._generated_root["parent_linked_line"] = line
        if plan.pom_only:
            from sbmig.analyze.pom_only import POM_ONLY_LINE
            self._note_pom_only(report, plan.pom_only, POM_ONLY_LINE, "aggregator")
        log.info("%s", msg)
        event = {"event": "aggregator_generated", "path": path, "artifact_id": plan.artifact_id,
                 "name": plan.name, "modules": plan.modules, "excluded": plan.excluded}
        if plan.profile_modules:
            event["profile_modules"] = list(plan.profile_modules)
        if plan.profile_skipped:
            event["profile_skipped"] = [list(x) for x in plan.profile_skipped]
        if plan.parent_linked:
            event["parent_linked"] = [list(x) for x in plan.parent_linked]
        if plan.parent_only:
            event["parent_only"] = list(plan.parent_only)
        if records:
            event["set_aside"] = [{"pom": r["pom"], "profiles": list(r["profiles"])} for r in records]
        self.ws.journal(event)

    @staticmethod
    def _main_tops(g: dict[str, Any]) -> list[str]:
        """생성한 루트 pom이 나열한 폴더 가운데 애플리케이션의 최상위 pom이 있는 폴더를 반환한다.
        프로필 안에서만 나열된 모듈과 ``<parent>``로만 이어져 더 넣은 모듈은 뺀다."""
        extra = {str(m) for k in ("profile_modules", "parent_only") for m in (g.get(k) or [])}
        return [str(m) for m in (g.get("modules") or []) if str(m) not in extra]

    def _note_profile_not_set_aside(self, report: RunReport, why: str) -> None:
        """프로필 모듈 목록을 치울 수 없어 예전처럼 읽었으면 인수인계 한 줄과 저널을 남긴다. 이유가 없으면 아무것도 하지 않는다."""
        if not why:
            return
        line = PROFILE_NOT_SET_ASIDE_LINE.format(why=why)
        if line not in report.manual_followups:
            report.manual_followups.append(line)
        self.ws.journal({"event": "profile_modules_not_set_aside", "pom": why.split(": ", 1)[0], "why": why})

    def _restructure_follows(self) -> bool:
        """접수 시점에 재구성이 뒤따른다고 알 수 있으면 True를 반환한다.
        프레임워크 검사가 꺼져 있거나 프레임워크 프로젝트도 전체 이관하는 설정일 때만 그렇다.

        Decides only the comment sentence of the generated root pom (`write_aggregator(restructure_follows=)`)."""
        fw = getattr(self.cfg, "framework", None)
        try:
            checked = bool(fw is not None and fw.patterns())
        except Exception:  # noqa: BLE001 - 설정을 읽지 못하면 모른다고 본다
            return False
        return not checked or getattr(fw, "scope", REDUCED_SCOPE) == "full"

    def generated_root_will_go(self) -> bool:
        """접수가 만든 임시 루트 pom을 결과를 내기 전에 지울 실행이면 True를 반환한다.
        최상위 pom 하나를 나열한 pom이고, 프로젝트 구조를 유지하는 실행(범위 jdk-jakarta)일 때다.
        파일이 남아 있는지와 부모로 쓰는 pom이 있는지는 지울 때 따로 확인한다.

        Conditions 1 and 2 of docs/INTERFACES.md "v2.1z-co": this run generated the root pom and its plan lists
        exactly one top pom (`_main_tops`: `modules` minus `profile_modules`, docs/INTERFACES.md "v2.1z-em", and
        `parent_only`, "v2.1z-fl": each of those builds in its own folder as before); flow `full`, a plan exists, its scope is `jdk-jakarta`, not a dry run, mode not
        `convert`. Read by the framework upgrade (`UpgradeOptions.generated_root`) and by `_remove_generated_root`."""
        g = getattr(self, "_generated_root", None)
        # 애플리케이션의 최상위 pom 수로 센다. 프로필이나 <parent> 때문에 덧붙인 모듈은 세지 않는다
        if not g or len(self._main_tops(g)) != 1:
            return False
        if self._flow != FLOW_FULL or self._dry_run or self.plan is None:
            return False
        if self._framework_mode == FRAMEWORK_MODE_CONVERT:
            return False
        return getattr(self.plan, "scope", "full") == REDUCED_SCOPE

    def _root_keep_reason(self, module: str) -> str:
        """임시 루트 pom을 남겨야 하는 이유를 짧게 반환한다. 지워도 되면 빈 문자열이다.
        루트 pom이나 모듈 pom이 없거나, 트리의 pom이 루트 pom을 부모로 쓰면 남긴다.

        Conditions 3 and 4 of "v2.1z-co", plus: the root pom's `<modules>` are still the list intake generated.
        A parent names the root pom by coordinates (artifactId, and groupId
        when both are known) or by an explicit `<relativePath>` that resolves to the root `pom.xml`. Raises when
        the poms cannot be parsed (the caller keeps the file)."""
        root = self.ws.root
        if not (root / "pom.xml").is_file():
            return "the root pom.xml no longer exists"
        if not (root / module / "pom.xml").is_file():
            return f"{module}/pom.xml no longer exists"
        from sbmig.analyze.pom_parser import parse_poms
        poms, _ = parse_poms(self.ws)
        top = next((p for p in poms if p.path == "pom.xml"), None)
        if top is None:
            return "the root pom.xml could not be read"
        generated = [str(m) for m in ((self._generated_root or {}).get("modules") or [])]
        now = [posixpath.normpath(str(m).strip().replace("\\", "/").rstrip("/")) for m in (top.modules or [])]
        if now != [posixpath.normpath(m) for m in generated]:
            self._root_modules_now = [str(m).strip() for m in (top.modules or []) if str(m).strip()]
            return ROOT_MODULES_CHANGED
        for p in poms:
            if p.path == "pom.xml" or p.parent is None:
                continue
            par = p.parent
            same = par.artifact_id == top.artifact_id and (
                not par.group_id or not top.group_id or par.group_id == top.group_id)
            rel = (p.parent_relative_path or "").strip().replace("\\", "/")
            by_path = False
            if rel:
                cand = posixpath.normpath(posixpath.join(posixpath.dirname(p.path) or ".", rel))
                if not cand.endswith(".xml"):
                    cand = posixpath.join(cand, "pom.xml")
                by_path = posixpath.normpath(cand) == "pom.xml"
            if same or by_path:
                return f"{p.path} names the root pom as its <parent>"
        return ""

    def _changed_root_lines(self, report: RunReport, g: dict[str, Any], modules: list[str]) -> None:
        """모듈 목록이 바뀌어 남긴 임시 루트 pom의 인수인계 줄을 결과에 맞춘다.
        바뀐 목록을 말하는 줄을 하나 넣고, 빠진 pom 줄에서는 이제 루트가 나열하는 폴더의 pom을 뺀다.
        다 빠지면 그 줄을 지운다. 접수의 첫 줄은 접수가 만든 것을 말하므로 그대로 둔다.

        `ROOT_POM_CHANGED_LINE` with the module entries as delivered; the left-out line is rebuilt with
        `LEFT_OUT_LINE` (docs/INTERFACES.md "v2.1z-co")."""
        fus = report.manual_followups
        line = ROOT_POM_CHANGED_LINE.format(modules=", ".join(modules))
        if line not in fus:
            pos = fus.index(g["line"]) + 1 if g.get("line") in fus else len(fus)
            fus.insert(pos, line)
        left = str(g.get("left_out_line") or "")
        if not left or left not in fus:
            return
        listed = {posixpath.normpath(m) for m in modules}
        rest = [p for p in (g.get("excluded") or []) if posixpath.normpath(posixpath.dirname(p) or ".") not in listed]
        i = fus.index(left)
        if rest:
            fus[i] = LEFT_OUT_LINE.format(poms=", ".join(rest), module=(self._main_tops(g) or g["modules"])[0])
        else:
            del fus[i]

    def _rename_after_removal(self, report: RunReport, module: str) -> None:
        """임시 루트 pom을 지운 뒤 보고서의 프로젝트 이름을 그 pom이 나열하던 최상위 pom의 artifactId로 바꾼다.
        그 pom을 읽지 못하면 이름을 그대로 둔다. 분석 결과(profile)는 바꾸지 않는다.

        The analysis named the run after the generated root (`_step_analyze`: `profile.name`), a pom that is not
        delivered; the report title, the KB record and every later reader of `report.project_name` take the top
        pom's name instead (docs/INTERFACES.md "v2.1z-co"). Journal `project_renamed` {from, to}."""
        try:
            from sbmig.analyze.pom_parser import parse_poms
            poms, _ = parse_poms(self.ws)
            top = next((p for p in poms if p.path == f"{module}/pom.xml"), None)
            name = str(getattr(top, "artifact_id", "") or "").strip() if top is not None else ""
        except Exception as e:  # noqa: BLE001 - 읽지 못하면 이름을 그대로 둔다
            log.debug("top pom name not read after the root pom removal: %s: %s", type(e).__name__, e)
            return
        if not name or "${" in name or name == report.project_name:
            return
        before = report.project_name
        report.project_name = name
        # 오류 목록(errors.md, errors.jsonl, KB 기록)도 같은 이름을 쓴다. 마무리가 파일을 다시 쓴다
        target = getattr(self.errors, "_target", None)
        if target is not None and hasattr(target, "project"):
            try:
                target.project = name
                for e in list(getattr(target, "entries", None) or []):
                    if getattr(e, "project", None) == before:
                        e.project = name
            except Exception as e:  # noqa: BLE001 - 이름 때문에 마무리가 실패하지 않게 한다
                log.debug("error list not renamed: %s: %s", type(e).__name__, e)
        self.ws.journal({"event": "project_renamed", "from": before, "to": name})

    def _profile_without_root(self, report: RunReport, module: str) -> None:
        """임시 루트 pom을 지운 뒤 보고서의 프로필에서 그 pom을 뺀다. 보고서는 프로젝트의 pom만 세고 보여 준다.
        디스크의 profile.json과 실행 중의 분석 결과(``self.profile``)는 바꾸지 않는다.

        `report.profile` becomes a copy: `poms` without `pom.xml`, `root_pom` = the listed top pom's entry (None
        when the analysis did not see it). The renderers' "As-is" row reads `len(report.profile.poms)`
        (docs/INTERFACES.md "v2.1z-co")."""
        prof = report.profile
        if prof is None:
            return
        try:
            poms = [p for p in (prof.poms or []) if getattr(p, "path", "") != "pom.xml"]
            top = next((p for p in poms if p.path == f"{module}/pom.xml"), None)
            report.profile = prof.model_copy(update={"poms": poms, "root_pom": top})
        except Exception as e:  # noqa: BLE001 - 보고서의 프로필은 분석 그대로 둔다
            log.debug("report profile kept as analysed: %s: %s", type(e).__name__, e)

    def _report_without_root_paths(self, report: RunReport) -> None:
        """임시 루트 pom을 지운 실행이면 보고서의 파일 목록에서 그 pom을 뺀다. 보고서는 결과에 있는 파일만 세고 보여 준다.
        저널과 실행 중에 쓴 파일은 바꾸지 않는다. 예외를 던지지 않는다.

        Lists cleaned (docs/INTERFACES.md "v2.1z-co"): every phase's `rewrite_results` (`changed_files`,
        `parse_problems`, `recipes_applied`; a recipe whose list becomes empty is dropped from that map) and
        `operator_checks` (a check on `pom.xml` is dropped, `files` without it). `code_changes` is cleaned in
        `_finalize_code_changes`, `profile` at the removal. Left as recorded: fix attempts (`phases[].attempts`),
        error entries and unresolved errors: they are what the run's builds and tries did, not files of the
        result. Called right before the report is written."""
        if not getattr(self, "_root_removed", ""):
            return
        root = "pom.xml"
        try:
            for pr in report.phases:
                for rr in pr.rewrite_results:
                    rr.changed_files = [f for f in rr.changed_files if f != root]
                    rr.parse_problems = [f for f in rr.parse_problems if f != root]
                    applied = {k: [f for f in v if f != root] for k, v in (rr.recipes_applied or {}).items()}
                    rr.recipes_applied = {k: v for k, v in applied.items() if v}
            checks = []
            for oc in report.operator_checks:
                if getattr(oc.change, "path", "") == root:
                    continue
                oc.files = [f for f in oc.files if f != root]
                checks.append(oc)
            report.operator_checks = checks
        except Exception as e:  # noqa: BLE001 - 보고서는 반드시 쓴다
            log.warning("report file lists not cleaned of the removed root pom: %s: %s", type(e).__name__, e)

    def _remove_generated_root(self, report: RunReport) -> None:
        """구조를 유지하는 실행이면 마지막 빌드 뒤에 접수가 만든 임시 루트 pom을 지우고 커밋한다.
        결과를 설명하거나 묶는 단계(보고서, changes.patch, result.zip, 이어지는 취약점 조치)보다 먼저 호출한다.
        남겨야 하면 저널에 이유만 남긴다. 실패하면 파일을 그대로 두고 경고 한 줄을 남긴다. 예외를 던지지 않는다.

        Runs once per run: at the end of `step_finish` (before the graph's remediation node) and at the top of
        `_finalize` (aborted / stopped runs). Removed: commit `finalize: generated root pom removed (<module>)`,
        journal `aggregator_removed` {path, modules}, flag `aggregator-removed` (`aggregator-generated` stays),
        the intake's hand-over line replaced by `ROOT_POM_REMOVED_LINE` (`ROOT_POM_REMOVED_PROFILES_LINE` when the
        root also listed profile modules, v2.1z-em), its "poms left out of the generated root"
        line by `LEFT_OUT_AFTER_REMOVAL_LINE`, `report.project_name` set to the top pom's artifactId
        (`_rename_after_removal`). Kept although conditions 1 and 2 hold:
        journal `aggregator_kept` {why}. Called by `_end_generated_root`, which then ends the set-aside profile
        lists by what happened here. Contract: docs/INTERFACES.md "v2.1z-co"."""
        if getattr(self, "_root_removal_checked", False):
            return
        self._root_removal_checked = True
        try:
            if not self.generated_root_will_go():
                return
            g = self._generated_root or {}
            module = self._main_tops(g)[0]
            why = self._root_keep_reason(module)
            if why:
                log.info("마무리: 임시 루트 pom을 남김 (%s)", why)
                self.ws.journal({"event": "aggregator_kept", "why": why})
                if why == ROOT_MODULES_CHANGED:
                    self._changed_root_lines(report, g, list(getattr(self, "_root_modules_now", []) or []))
                return
            # 루트에서 실행해야 하는 Maven 호출은 파일을 지우기 전에 결과를 받아 둔다. 프로필 목록은 아직 치워 둔 채다
            if not getattr(self, "_javax_prefetched", False):
                self._prefetch_before_removal(report)
            data = (self.ws.root / "pom.xml").read_bytes()
            try:
                self.ws.delete("pom.xml")
                self.ws.commit(f"finalize: generated root pom removed ({module})", paths=["pom.xml"])
            except Exception:
                # 커밋하지 못했으면 파일을 되돌린다. 결과에는 빌드에 쓴 트리가 그대로 나간다
                (self.ws.root / "pom.xml").write_bytes(data)
                try:
                    self.ws._git("reset", "-q", "--", "pom.xml", check=False)
                except Exception:  # noqa: BLE001 - 색인을 되돌리지 못해도 파일은 돌아왔다
                    log.debug("index of pom.xml not reset", exc_info=True)
                raise
            self._root_removed = module
            dirs = [str(m) for m in (g.get("profile_modules") or [])]
            new = (ROOT_POM_REMOVED_PROFILES_LINE.format(module=module, dirs=", ".join(dirs),
                                                         ids=", ".join(g.get("profile_ids") or []))
                   if dirs else ROOT_POM_REMOVED_LINE.format(module=module))
            if g.get("parent_only") and not dirs:
                # <parent>로 더 넣은 모듈도 루트가 나열했고, 받은 구조 그대로라 제 폴더에서 빌드한다
                every = ", ".join([module, *(str(m) for m in g["parent_only"])])
                new = new.replace(f"listing {module} for", f"listing {every} for") \
                    .replace(f"build it from {module} as", f"build it from {every} as")
            if getattr(self._normalization, "state", "") == "normalized":
                # 모듈 밖 폴더의 파일을 모듈로 옮긴 실행이다. 구조를 그대로 두었다고 쓰지 않는다
                new = new.replace(ROOT_KEEPS_STRUCTURE, ROOT_KEEPS_MODULES)
            fus = report.manual_followups
            old = str(g.get("line") or "")
            if old and old in fus:
                fus[fus.index(old)] = new
            elif new not in fus:
                fus.append(new)
            left = str(g.get("left_out_line") or "")
            if left and left in fus:
                # 지운 파일을 가리키지 않도록 빠진 pom 안내 줄도 바꾼다
                fus[fus.index(left)] = LEFT_OUT_AFTER_REMOVAL_LINE.format(
                    poms=", ".join(g.get("excluded") or []), module=module)
            self._rename_after_removal(report, module)
            self._profile_without_root(report, module)
            if FLAG_AGGREGATOR_REMOVED not in report.flags:
                report.flags.append(FLAG_AGGREGATOR_REMOVED)
            log.info("마무리: 임시 루트 pom 제거, 빌드는 %s에서 (%s)", module, new)
            self.ws.journal({"event": "aggregator_removed", "path": "pom.xml",
                             "modules": [str(m) for m in (g.get("modules") or [module])]})
        except Exception as e:  # noqa: BLE001 - 마무리는 실패하지 않는다. 파일은 남는다
            log.warning("the generated root pom was kept (could not be removed): %s: %s", type(e).__name__, e)

    def _profile_twice_lines(self, report: RunReport) -> None:
        """결과에 남은 루트 pom이 나열한 폴더를 다른 pom이 프로필 안에서도 나열하면 인수인계에 pom마다 한 줄 남긴다.
        이번 실행이 만든 루트 pom이 프로필 모듈을 덧붙였을 때만 본다. 최종 트리의 글을 직접 읽고 예외를 던지지 않는다.

        docs/INTERFACES.md "v2.1z-em": every profile of every pom other than the root, any activation
        (`aggregator.root_profile_listings`), `PROFILE_TWICE_LINE` per pom; when one of those profiles is
        `activeByDefault`, `PROFILE_TWICE_DEFAULT` is appended (a plain build from the root lists them twice too).
        A tree in which the restructure merged those modules has no such pom: nothing is written."""
        g = getattr(self, "_generated_root", None) or {}
        if not g.get("profile_modules"):
            return
        try:
            if not (self.ws.root / "pom.xml").is_file():
                return
            from sbmig.analyze.aggregator import root_profile_listings
            for pom, dirs, ids, defaults in root_profile_listings(self.ws):
                module = posixpath.dirname(pom) or "."
                line = PROFILE_TWICE_LINE.format(dirs=", ".join(dirs), pom=pom, ids=", ".join(ids), module=module)
                if defaults:
                    line += PROFILE_TWICE_DEFAULT.format(ids=", ".join(defaults), module=module)
                if line not in report.manual_followups:
                    report.manual_followups.append(line)
        except Exception as e:  # noqa: BLE001 - 마무리는 실패하지 않는다
            log.warning("profile listings of the final tree not checked: %s: %s", type(e).__name__, e)

    def _end_generated_root(self, report: RunReport) -> None:
        """이번 실행이 만든 루트 pom과 치워 둔 프로필 모듈 목록을 마무리한다. 실행마다 한 번, 예외를 던지지 않는다.
        루트 pom을 먼저 판단하고(지울 때는 루트의 javax jar 목록을 먼저 받는다), 그 결과에 맞춰 목록을 마무리한다.

        docs/INTERFACES.md "v2.1z-em", at both places the run ends (the end of `step_finish`, the top of
        `_finalize`): 1. `_remove_generated_root` (it takes the root javax inventory before it deletes the root,
        while the lists are still set aside); 2. `_end_profile_modules` by what is true now; 3. the final tree's
        profile hazard lines (`_profile_twice_lines`) when the root is still there."""
        if getattr(self, "_root_end_report", None) is report:
            return
        self._root_end_report = report
        # 프로젝트를 바꾸기 전에 끝났으면 함께 바꾸고 빌드했다는 줄은 사실이 아니다
        line = str((getattr(self, "_generated_root", None) or {}).get("parent_linked_line") or "")
        if line in report.manual_followups and (self._dry_run or not self._plan_step_started()):
            report.manual_followups.remove(line)
        self._remove_generated_root(report)
        self._end_profile_modules(report)
        self._profile_twice_lines(report)

    def _plan_step_started(self) -> bool:
        """이번 실행이 계획 단계를 하나라도 시작했으면 True를 반환한다. 중단 뒤의 마지막 빌드는 세지 않는다.
        저널의 ``phase_start``로 판단한다. 읽지 못하면 시작한 것으로 본다."""
        try:
            path = Path(self.ws.journal_path)
            if not path.is_file():
                return False
            for line in path.read_text(encoding="utf-8").splitlines():
                if '"phase_start"' not in line:
                    continue
                e = json.loads(line)
                if e.get("event") == "phase_start" and not e.get("after_abort"):
                    return True
            return False
        except (OSError, ValueError, TypeError) as e:
            log.debug("plan steps not read from the journal: %s", e)
            return True

    def _set_aside_records(self) -> list[dict[str, Any]]:
        """접수가 치워 둔 프로필 모듈 목록의 기록을 반환한다. 메모리에 없으면 실행 폴더의 기록 파일을 읽는다."""
        g = getattr(self, "_generated_root", None) or {}
        records = list(g.get("set_aside_records") or [])
        if records:
            return records
        try:
            f = logs_dir(self.ws) / PROFILE_MODULES_RECORD
            data = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else []
            return [r for r in data if isinstance(r, dict) and r.get("pom")] if isinstance(data, list) else []
        except (OSError, ValueError) as e:
            log.warning("profile-modules record not read: %s", e)
            return []

    def _end_profile_modules(self, report: RunReport) -> None:
        """치워 둔 프로필 모듈 목록을 지금 참인 것에 맞춰 마무리한다. 이 판단을 하는 곳은 여기 하나다.
        루트 pom이 없어졌으면 그대로 되돌린다. 프로젝트를 바꾸기 전에 끝난 실행이면 루트 pom을 지우고 되돌린다.
        그 밖에 루트 pom이 남으면 목록은 프로필 밖에 둔다. 예외를 던지지 않는다.

        docs/INTERFACES.md "v2.1z-em": the tree a run leaves has either the root and the lists out, or neither root
        nor lists out. Root gone (`_root_removed`, or no root file) = put back exactly. A dry run (`why`
        `DRY_RUN_ENDING`) or a run that started no plan step (a stop, a refusal, an error at intake, analyze or
        plan; `why` `ENDED_BEFORE_PLAN`) = the generated root is removed first (`_remove_root_early`, no Maven),
        then the lists are put back and the intake line becomes `ROOT_POM_REMOVED_EARLY_LINE`; when that removal
        fails the root stays and the lists are put back all the same. Root there otherwise (a full migration,
        several tops, a kept root, a removal that failed) = the lists stay out (`_move_profile_modules`). The
        records come from memory, else from `logs/profile-modules.json` (`_set_aside_records`)."""
        try:
            records = self._set_aside_records()
            if not records:
                return
            gone = bool(getattr(self, "_root_removed", "")) or not (self.ws.root / "pom.xml").is_file()
            if gone:
                self._put_back_profile_modules(report, records, "")
            elif self._dry_run or not self._plan_step_started():
                why = DRY_RUN_ENDING if self._dry_run else ENDED_BEFORE_PLAN
                # 프로젝트를 바꾸기 전에 끝난 실행은 루트 pom도 지우고 목록을 원래대로 되돌린다. 생성한 루트 pom 없이 나간다
                removed = self._remove_root_early(report, why)
                left = self._put_back_profile_modules(report, records, why)
                if removed:
                    self._early_root_line(report, removed, why, left)
            else:
                self._move_profile_modules(report, records)
        except Exception as e:  # noqa: BLE001 - 마무리는 실패하지 않는다
            log.warning("profile module lists not ended: %s: %s", type(e).__name__, e)

    def _put_back_profile_modules(self, report: RunReport, records: list[dict[str, Any]], why: str) -> list[str]:
        """치워 둔 프로필의 ``<modules>`` 요소를 모두 원래대로 되돌리고 커밋한다. 되돌리지 못한 pom이 있으면 플래그와
        첫 인수인계 줄을 남긴다.

        Putting back: `aggregator.put_back_profile_modules` (a pom the restructure merged is skipped;
        a lost comment is inserted into the profile with that id); commit `finalize: profile module lists put back
        (<poms>)`; journal `profile_modules_put_back` {poms, inserted, gone, left} (+ `why` for an early ending);
        anything left or any failure: flag `FLAG_PROFILE_NOT_RESTORED` and `PROFILE_NOT_RESTORED_LINE` first.
        Returns the poms left with lists set aside (empty when everything went back)."""
        left: list[str] = []
        try:
            from sbmig.analyze.aggregator import put_back_profile_modules
            res = put_back_profile_modules(self.ws, records)
            left = list(res["left"])
            if res["put"]:
                self.ws.commit(f"finalize: profile module lists put back ({', '.join(res['put'])})", paths=res["put"])
            event: dict[str, Any] = {"event": "profile_modules_put_back", "poms": res["put"],
                                     "inserted": res["inserted"], "gone": res["gone"], "left": left}
            if why:
                event["why"] = why
            self.ws.journal(event)
            log.info("마무리: 치워 둔 프로필 모듈 목록 되돌림 (%s)", ", ".join(res["put"]) or "-")
        except Exception as e:  # noqa: BLE001 - 되돌리지 못한 것은 아래에서 알린다
            log.warning("profile module lists not put back: %s: %s", type(e).__name__, e)
            left = left or [str(r.get("pom") or "") for r in records]
        if left:
            if FLAG_PROFILE_NOT_RESTORED not in report.flags:
                report.flags.append(FLAG_PROFILE_NOT_RESTORED)
            line = PROFILE_NOT_RESTORED_LINE.format(poms=", ".join(left))
            if line not in report.manual_followups:
                report.manual_followups.insert(0, line)
        return left

    def _generated_root_record(self) -> dict[str, Any]:
        """이번 실행이 만든 루트 pom의 기록을 반환한다. 메모리에 없으면 저널의 마지막 생성 기록을 읽는다.
        그 뒤에 지운 기록이 있거나 읽지 못하면 빈 dict를 반환한다."""
        g = getattr(self, "_generated_root", None)
        if g:
            return g
        found: dict[str, Any] = {}
        try:
            path = Path(self.ws.journal_path)
            if not path.is_file():
                return {}
            for line in path.read_text(encoding="utf-8").splitlines():
                if '"aggregator_' not in line:
                    continue
                e = json.loads(line)
                if e.get("event") == "aggregator_generated":
                    found = {"path": e.get("path"), "modules": list(e.get("modules") or []),
                             "profile_modules": list(e.get("profile_modules") or []),
                             "parent_only": list(e.get("parent_only") or []),
                             "excluded": list(e.get("excluded") or [])}
                elif e.get("event") == "aggregator_removed":
                    found = {}
        except (OSError, ValueError, TypeError) as e:
            log.debug("generated root not read from the journal: %s", e)
            return {}
        return found

    def _remove_root_early(self, report: RunReport, why: str) -> dict[str, Any]:
        """프로젝트를 바꾸기 전에 끝난 실행에서 접수가 만든 루트 pom을 지우고 커밋한다. Maven은 부르지 않는다.
        저널이 생성했다고 기록한 루트 pom만 지운다. 지웠으면 그 루트의 기록을, 지우지 않았거나 실패하면 빈 dict를 반환한다.

        Called by `_end_profile_modules` for a run that set profile lists aside and then was a dry run or started
        no plan step (journal `why` = `DRY_RUN_ENDING` / `ENDED_BEFORE_PLAN`). The root is identified by
        `_generated_root`, else by the journal's last `aggregator_generated` with no `aggregator_removed` after it
        (a rebuilt orchestrator); the file must still carry `AGGREGATOR_MARK`. Commit `finalize: generated root pom
        removed (<top poms>)`, journal `aggregator_removed` {path, modules, why}, flag `aggregator-removed`; the
        report's profile drops `pom.xml`; one top pom: `report.project_name` becomes its artifactId as in
        `_remove_generated_root`; several: the name stays the generated root's `<name>` and `root_pom` is None.
        The delete or its commit failing restores the file and returns {} (the lists still go back)."""
        try:
            from sbmig.analyze.aggregator import AGGREGATOR_MARK
            g = self._generated_root_record()
            if not g or str(g.get("path") or "") != "pom.xml":
                return {}
            root = self.ws.root / "pom.xml"
            if not root.is_file():
                return {}
            data = root.read_bytes()
            if AGGREGATOR_MARK.encode("ascii") not in data:
                return {}
            extra = {str(m) for m in (g.get("profile_modules") or [])}
            tops = [str(m) for m in (g.get("modules") or []) if str(m) not in extra]
            if not tops:
                return {}
            try:
                self.ws.delete("pom.xml")
                self.ws.commit(f"finalize: generated root pom removed ({', '.join(tops)})", paths=["pom.xml"])
            except Exception:
                root.write_bytes(data)
                try:
                    self.ws._git("reset", "-q", "--", "pom.xml", check=False)
                except Exception:  # noqa: BLE001 - 색인을 되돌리지 못해도 파일은 돌아왔다
                    log.debug("index of pom.xml not reset", exc_info=True)
                raise
            main = self._main_tops(g) or tops
            self._root_removed = main[0]
            if len(main) == 1:
                self._rename_after_removal(report, main[0])
                self._profile_without_root(report, main[0])
            elif report.profile is not None:
                try:
                    poms = [p for p in (report.profile.poms or []) if getattr(p, "path", "") != "pom.xml"]
                    report.profile = report.profile.model_copy(update={"poms": poms, "root_pom": None})
                except Exception as e:  # noqa: BLE001 - 보고서의 프로필은 분석 그대로 둔다
                    log.debug("report profile kept as analysed: %s: %s", type(e).__name__, e)
            if FLAG_AGGREGATOR_REMOVED not in report.flags:
                report.flags.append(FLAG_AGGREGATOR_REMOVED)
            self.ws.journal({"event": "aggregator_removed", "path": "pom.xml",
                             "modules": [str(m) for m in (g.get("modules") or [])], "why": why})
            log.info("마무리: 프로젝트를 바꾸기 전에 끝나 임시 루트 pom 제거 (%s)", why)
            return g
        except Exception as e:  # noqa: BLE001 - 마무리는 실패하지 않는다. 파일은 남는다
            log.warning("the generated root pom was kept (could not be removed): %s: %s", type(e).__name__, e)
            return {}

    def _early_root_line(self, report: RunReport, g: dict[str, Any], why: str, left: list[str]) -> None:
        """프로젝트를 바꾸기 전에 끝나 루트 pom을 지운 실행의 접수 인수인계 줄을 한 줄로 바꾼다.
        목록을 모두 되돌렸으면 그 목록이 원래대로라고 쓴다. 예외를 던지지 않는다."""
        try:
            extra = {str(m) for m in (g.get("profile_modules") or [])}
            mods = ", ".join(str(m) for m in (g.get("modules") or []) if str(m) not in extra)
            reason = EARLY_DRY_RUN if why == DRY_RUN_ENDING else EARLY_ENDED
            new = ROOT_POM_REMOVED_EARLY_LINE.format(modules=mods, why=reason,
                                                     end="" if left else ROOT_POM_REMOVED_EARLY_BACK)
            fus = report.manual_followups
            old = str(g.get("line") or "") or next((f for f in fus if f.startswith(GENERATED_ROOT_PREFIX)), "")
            if old and old in fus:
                fus[fus.index(old)] = new
            elif new not in fus:
                fus.append(new)
            lo = str(g.get("left_out_line") or "")
            main = self._main_tops(g)
            if lo and lo in fus and len(main) == 1:
                fus[fus.index(lo)] = LEFT_OUT_AFTER_REMOVAL_LINE.format(
                    poms=", ".join(g.get("excluded") or []), module=main[0])
        except Exception as e:  # noqa: BLE001 - 마무리는 실패하지 않는다
            log.warning("intake line not replaced after the early removal: %s: %s", type(e).__name__, e)

    def _move_profile_modules(self, report: RunReport, records: list[dict[str, Any]]) -> None:
        """생성한 루트 pom이 남는 실행에서 치워 둔 프로필 모듈 목록을 되돌리지 않고 고정 주석으로 바꾸고 커밋한다.
        남은 pom마다 최종 루트 pom을 읽어 인수인계 한 줄을 남긴다. 예외를 던지지 않는다.

        docs/INTERFACES.md "v2.1z-em": the root pom lists those modules from now on; put back, they would be listed
        twice whenever such a profile is on by itself. The line is read from the FINAL root file
        (`aggregator.move_profile_modules`): `PROFILE_LISTS_MOVED_LINE` (or `PROFILE_LISTS_MOVED_NO_ROOT_LINE`
        when the root lists none of them) plus `PROFILE_LISTS_MOVED_NOWHERE` for the entries no pom lists, and
        `PROFILE_LISTS_MOVED_SAME` for each such entry whose `groupId:artifactId` equals a pom the final root
        reaches (`${…}` coordinates are not compared). Commit
        `finalize: profile module lists stay out, the root pom lists those modules (<poms>)`; journal
        `profile_modules_moved` {poms, profiles, modules, nowhere, same_coordinates, gone, left}. A marker still found is only a
        comment: journaled, no flag."""
        try:
            from sbmig.analyze.aggregator import move_profile_modules
            res = move_profile_modules(self.ws, records)
            if res["poms"]:
                self.ws.commit(f"finalize: profile module lists stay out, the root pom lists those modules "
                               f"({', '.join(res['poms'])})", paths=res["poms"])
            self.ws.journal({"event": "profile_modules_moved", "poms": res["poms"], "profiles": res["profiles"],
                             "modules": res["modules"], "nowhere": res["nowhere"],
                             "same_coordinates": res.get("same", {}), "gone": res["gone"],
                             "left": res["left"]})
            for pom in res["poms"]:
                dirs = res["modules"].get(pom) or []
                same = res.get("same", {}).get(pom) or {}
                nowhere = [d for d in (res["nowhere"].get(pom) or []) if d not in same]
                ids = ", ".join(res["profiles"].get(pom) or [])
                module = posixpath.dirname(pom) or "."
                line = (PROFILE_LISTS_MOVED_LINE.format(ids=ids, pom=pom, dirs=", ".join(dirs), module=module)
                        if dirs else PROFILE_LISTS_MOVED_NO_ROOT_LINE.format(ids=ids, pom=pom, module=module))
                if nowhere:
                    line += PROFILE_LISTS_MOVED_NOWHERE.format(nowhere=", ".join(nowhere))
                for d, (other, lister) in same.items():
                    line += PROFILE_LISTS_MOVED_SAME.format(
                        dir=d, other=other, lister="the root pom.xml" if lister == "pom.xml" else lister)
                if line not in report.manual_followups:
                    report.manual_followups.append(line)
        except Exception as e:  # noqa: BLE001 - 마무리는 실패하지 않는다
            log.warning("profile module lists not moved: %s: %s", type(e).__name__, e)

    def _intake_reactor_dedupe(self, report: RunReport) -> None:
        """reactor에 두 번 포함된 모듈의 중복 ``<module>``을 Maven 호출 전에 지운다.
        중복이 있으면 Maven이 reactor 전체를 거부한다. 그러면 OpenRewrite와 빌드가 모두 실패한다.
        - 루트가 아닌 aggregator pom의 중복 줄만 지우고 루트의 모듈 목록은 그대로 둔다
        - 지우면 커밋하고 플래그 ``reactor-duplicate-removed``와 후속 조치를 남긴다
        - 기본으로 꺼진 프로필 안의 중복은 후속 조치 메모만 남긴다
        실패해도 실행을 멈추지 않는다.

        `sbmig.analyze.aggregator.dedupe_reactor`; journal `reactor_dedupe`."""
        try:
            from sbmig.analyze import aggregator as agg
        except ImportError:  # pragma: no cover
            return
        try:
            dups = agg.reactor_duplicates(self.ws)
            if not dups:
                return
            notes = agg.dedupe_reactor(self.ws, duplicates=dups)
            removed = [(d, pom, text) for d in dups for pom, text in d.removed]
            message = agg.reactor_commit_message(dups)
            if message:
                self.ws.commit(message)
                self._flag("reactor-duplicate-removed")
            report.manual_followups.extend(f for f in agg.reactor_followups(dups) if f not in report.manual_followups)
            # 운영자가 화면을 보고 옮겨 쓰는 한 줄
            log.info("접수: reactor 중복 모듈 %d개 정리 (지운 줄 %d · 메모 %d)", len(dups), len(removed),
                     len(notes) - len(removed))
            self.ws.journal({"event": "reactor_dedupe", "duplicates": [d.dir for d in dups],
                             "removed": [f"{pom}: {text}" for _, pom, text in removed],
                             "kept": [f"{d.keep[0]}: {d.keep[1]}" for d in dups if d.keep],
                             "notes": notes})
        except Exception as e:  # noqa: BLE001 - 실패해도 Maven이 같은 오류를 보고하니 그대로 계속한다
            log.warning("reactor duplicate check failed: %s: %s", type(e).__name__, e)

    def step_analyze(self, report: RunReport, stop_after: Phase | None) -> bool:
        """분석 단계를 실행한다. 프로젝트 정보(케이스 타입, Java, Spring/Boot 버전, 라이브러리)와 권고를 만든다.
        여기서 멈추거나 중단하면 False를 반환한다. Maven이 아니거나 pom.xml이 없는 프로젝트가 그렇다.
        ``intake.adf_policy: stop``에 걸린 ADF 프로젝트, 루트 pom이 없는 프로젝트(MSA 제외)도 중단한다.
        ``stop_after``가 analyze일 때도 False다."""
        with stage("analyze"):
            return self._step_analyze(report, stop_after)

    def _step_analyze(self, report: RunReport, stop_after: Phase | None) -> bool:
        """``step_analyze``의 본문이다. 정규화가 폴더를 옮긴 뒤에는 이 메서드로 다시 분석한다.
        False면 실행이 여기서 끝난다. 거절했거나, 중단했거나, ``stop_after``가 analyze일 때다."""
        t = self.clock()
        if self._pre_analyze is None:      # 정규화 뒤 다시 분석할 때 이 상태로 되돌린다
            self._pre_analyze = report.model_copy(deep=True)
        profile = self.analyzer(self.ws, self.cfg)
        self.profile = profile
        report.profile = profile
        report.case_type = profile.case_type
        report.project_name = profile.name or report.project_name
        self.ws.save_model("profile.json", profile)
        self.ws.journal({"event": "analyze", "case_type": profile.case_type.value, "poms": len(profile.poms),
                         "build_tool": profile.build_tool, "java": profile.java_version,
                         "spring_boot": profile.spring_boot_version,
                         "properties_external": len(getattr(getattr(profile, "properties", None), "external", None)
                                                    or [])})
        if self._check_adf(report, profile):
            self._timed("analyze", t)
            return False
        self._check_hollow(report, profile)
        self._note_unlisted_poms(report)
        self._note_bundled_jars(profile)
        # 지원하지 않는 프레임워크 버전이면 ADF처럼 여기서 거절한다. 판단은 프레임워크 검사 안에서 한다
        if self._check_framework(report, profile):
            self._timed("analyze", t)
            return False
        report.advisories = self._evaluate_advisories(profile)
        self._timed("analyze", t)
        if profile.build_tool != "maven":
            self._abort(report, f"build tool '{profile.build_tool}' is not supported (Maven only)")
            return False
        if not profile.poms:
            self._abort(report, "no pom.xml found in the project")
            return False
        if not self._root_pom_present(report, profile):
            return False
        return not self._stop(stop_after, Phase.ANALYZE)

    def _root_pom_present(self, report: RunReport, profile: ProjectProfile) -> bool:
        """루트 pom.xml이 있는지 확인한다. 없으면 MSA가 아닌 한 중단한다(exit 3, 플래그 ``no-root-pom``).
        루트에 pom이 없으면 Maven 호출과 재구성이 모두 실패하기 때문이다.
        MSA는 서비스마다 따로 빌드하니 루트 pom이 없어도 된다."""
        if self.ws.exists("pom.xml") or profile.case_type == CaseType.MSA:
            return True
        try:
            from sbmig.analyze.aggregator import no_root_pom_reason
            why = no_root_pom_reason(self.ws, getattr(self.cfg.layout, "generate_aggregator", True))
        except ImportError:  # pragma: no cover
            why = "no pom.xml at the project root and none was generated"
        report.flags.append("no-root-pom")
        self._abort(report, why)
        self.ws.journal({"event": "no_root_pom", "reason": why})
        return False

    def _check_adf(self, report: RunReport, profile: ProjectProfile) -> bool:
        """분석 단계의 ADF 판단 결과(``profile.adf``)를 적용한다. Oracle ADF 프로젝트는 변환하지 않는다.
        - 근거 종류가 둘 이상이면 플래그 ``adf-project``와 인수인계 첫 줄을 남긴다.
          ``intake.adf_policy: stop``(기본값)이면 Maven과 LLM을 호출하지 않고 중단한다. True를 반환한다.
          ``continue``면 보고만 하고 False를 반환한다
        - 근거가 한 종류뿐이면 플래그 ``adf-traces``와 메모만 남기고 False를 반환한다

        Journal `adf_project` / `adf_traces`. A `.jpr` name or `adf-config.xml` alone is no evidence family
        (decided in `sbmig.analyze.adf`)."""
        summary = getattr(profile, "adf", None)
        if summary is None or not getattr(summary, "families", None):
            return False
        try:
            from sbmig.analyze.adf import ADF_FLAG, TRACES_FLAG, adf_abort_reason, adf_followup, traces_followup
        except ImportError:  # pragma: no cover
            return False
        counts = {"families": list(summary.families), "evidence": dict(summary.evidence), "entities": summary.entities,
                  "tables": summary.tables_total, "view_objects": summary.view_objects, "app_modules": summary.app_modules,
                  "page_defs": summary.page_defs, "task_flows": summary.task_flows, "pages": summary.pages,
                  "java_total": summary.java_total, "java_adf": summary.java_adf, "by_dir": dict(summary.by_dir)}
        if not summary.is_adf:                                   # 근거가 한 종류뿐이면 변환을 계속한다
            self._flag(TRACES_FLAG)
            note = traces_followup(summary)
            if note not in report.manual_followups:
                report.manual_followups.append(note)
            self.ws.journal({"event": "adf_traces", **counts})
            log.warning("%s", note)
            return False
        policy = str(getattr(getattr(self.cfg, "intake", None), "adf_policy", "stop") or "stop")
        self._flag(ADF_FLAG)
        line = adf_followup(summary, policy)
        if line not in report.manual_followups:
            report.manual_followups.insert(0, line)
        self.ws.journal({"event": "adf_project", "policy": policy, **counts})
        log.error("%s", line)                                    # 거부한 ADF 프로젝트를 grep으로 찾는 한 줄
        if policy != "stop":
            return False
        self._abort(report, adf_abort_reason(policy))
        return True

    def _check_struts1(self, report: RunReport) -> bool:
        """올린 트리에서 Struts 1 근거를 찾아 적용한다. Struts 1 프로젝트는 변환하지 않는다.
        - Struts 1 프로젝트면 플래그 ``struts1-project``와 인수인계 첫 줄을 남긴다.
          ``intake.struts1_policy: stop``(기본값)이면 중단하고 True를 반환한다
        - 중단 사유는 ``intake.struts1_message``다. 빌드 도구를 거부하는 트리면 그 거부 문구를, ADF 프로젝트면 ADF 문구를 쓴다
        - 그 밖의 근거나 테스트 소스만 있으면 플래그 ``struts1-traces``와 메모만 남기고 False를 반환한다
        - 검사의 한 부분이 실패했고 찾은 근거로 프로젝트가 아니면 플래그 ``struts1-check-incomplete``와 메모를 남긴다
        예외를 던지지 않는다. 검사가 실패하면 실행은 계속한다.

        Runs at intake before `_intake_convert` (mode `convert` replaces the tree) and before the first Maven call
        on the project (the effective-pom capture), so a refused project costs no Maven, recipe or LLM call. The
        stray pom copies the intake ignores later (`find_stray_pom_copies`, read only) are left out of the scan
        here. Two refusals: a build tool the intake refuses keeps its own abort reason (`_check_build_tool` is
        called here, the Struts flag, line and section are added); an ADF project under `intake.adf_policy: stop`
        is refused by `_check_adf` with both flags, both first lines (ADF first) and `report.adf`. The summary is
        kept on `report.struts1` for every run with evidence. Journal `struts1_project` / `struts1_traces`.
        Contract: docs/INTERFACES.md "v2.1z-cz"."""
        try:
            from sbmig.analyze.pom_parser import find_stray_pom_copies, parse_poms
            from sbmig.analyze.struts1 import (INCOMPLETE_FLAG, STRUTS1_FLAG, TRACES_FLAG, abort_reason,
                                               detect_struts1, incomplete_followup, journal_counts, project_followup,
                                               traces_followup)
            strays = [st.dir for st in find_stray_pom_copies(self.ws) if st.dir]
            poms = parse_poms(self.ws)[0]
            inv = detect_struts1(self.ws, poms, skip_dirs=strays)
        except Exception as e:  # noqa: BLE001 - 검사가 실패해도 실행은 계속한다
            log.warning("Struts 1 check skipped: %s: %s", type(e).__name__, e)
            return False
        if not inv.found and not inv.incomplete:
            return False
        summary = inv.summary()
        report.struts1 = summary
        if not summary.is_project and summary.incomplete:        # 검사를 끝까지 못 했으면 흔적이라고 하지 않는다
            self._flag(INCOMPLETE_FLAG)
            note = incomplete_followup(summary)
            if note not in report.manual_followups:
                report.manual_followups.append(note)
            self.ws.journal({"event": "struts1_check_incomplete", **journal_counts(summary)})
            log.warning("%s", note)
            return False
        if not summary.is_project:                               # Struts 1 프로젝트가 아니면 변환을 계속한다
            self._flag(TRACES_FLAG)
            note = traces_followup(summary)
            if note not in report.manual_followups:
                report.manual_followups.append(note)
            self.ws.journal({"event": "struts1_traces", **journal_counts(summary)})
            log.warning("%s", note)
            return False
        intake = getattr(self.cfg, "intake", None)
        policy = str(getattr(intake, "struts1_policy", "stop") or "stop")
        summary.policy = policy
        self._flag(STRUTS1_FLAG)
        line = project_followup(summary, policy)
        if line not in report.manual_followups:
            report.manual_followups.insert(0, line)
        self.ws.journal({"event": "struts1_project", "policy": policy, **journal_counts(summary)})
        log.error("%s", line)                                    # 거부한 Struts 1 프로젝트를 grep으로 찾는 한 줄
        if policy != "stop":
            return False
        name = self._intake_project_name(poms)
        if name:
            report.project_name = name
        # 빌드 도구를 거부하는 트리는 그 거부 문구로 끝낸다. Struts 1 사실은 위에서 이미 남겼다
        if not self._struts1_build_tool_ok():
            self._check_build_tool(report, edits=True)
            if "aborted" not in report.flags:                    # 판단이 엇갈리면 Struts 1 문구로 끝낸다
                self._abort(report, abort_reason(getattr(intake, "struts1_message", "")))
            return True
        # ADF 프로젝트이기도 하면 ADF 문구로 끝낸다. 두 사실을 모두 남긴다
        if self._struts1_adf_refusal(report):
            return True
        self._abort(report, abort_reason(getattr(intake, "struts1_message", "")))
        return True

    def _struts1_build_tool_ok(self) -> bool:
        """접수가 이 트리의 빌드 도구를 받으면 True를 반환한다. Ant는 ``intake.ant_to_maven``이 켜져 있을 때만 받는다."""
        try:
            from sbmig.analyze import detect_build_tool
            det = detect_build_tool(self.ws)
        except Exception:  # noqa: BLE001 - 판단하지 못하면 Struts 1 거부로 둔다
            return True
        if det.tool == "maven":
            return True
        return det.tool == "ant" and bool(getattr(getattr(self.cfg, "intake", None), "ant_to_maven", False))

    def _struts1_adf_refusal(self, report: RunReport) -> bool:
        """Struts 1로 거부하려는 트리가 ADF 프로젝트이고 ``intake.adf_policy: stop``이면 ADF로 거부하고 True를 반환한다.
        ADF 판단 결과는 ``report.adf``에 남긴다. 아니면 아무것도 하지 않고 False를 반환한다."""
        try:
            from types import SimpleNamespace

            from sbmig.analyze.adf import detect_adf
            adf = detect_adf(self.ws)
        except Exception as e:  # noqa: BLE001 - 판단하지 못하면 Struts 1 거부로 둔다
            log.debug("ADF check beside Struts 1 skipped: %s: %s", type(e).__name__, e)
            return False
        if not adf.is_adf:
            return False
        policy = str(getattr(getattr(self.cfg, "intake", None), "adf_policy", "stop") or "stop")
        if policy != "stop":
            return False
        report.adf = adf.summary()
        return self._check_adf(report, SimpleNamespace(adf=report.adf))

    def _intake_project_name(self, poms: list[Any]) -> str:
        """분석 전에 끝나는 실행의 보고서 제목에 쓸 프로젝트 이름을 반환한다. 모르면 빈 문자열이다.
        루트 pom이 있으면 그 artifactId, 없으면 접수가 만들 루트 집계 pom의 artifactId다."""
        root = next((p for p in poms if p.path == "pom.xml"), None)
        if root is not None and root.artifact_id:
            return root.artifact_id
        try:
            from sbmig.analyze.aggregator import plan_aggregator
            plan = plan_aggregator(self.ws)
        except Exception:  # noqa: BLE001 - 이름은 제목에만 쓴다
            plan = None
        if plan is not None and plan.artifact_id:
            return plan.artifact_id
        roots = [p for p in poms if p.is_root and p.artifact_id]
        return roots[0].artifact_id if len(roots) == 1 else ""

    def _check_hollow(self, report: RunReport, profile: ProjectProfile) -> None:
        """모듈이 아무 소스도 컴파일하지 않는 reactor인지 확인한다. 실행은 멈추지 않는다.
        - 소스가 모듈 안에는 없고 프로젝트의 다른 곳에 있으면 플래그 ``hollow-reactor``와 인수인계 첫 줄을 남긴다.
          이 실행은 성공으로 치지 않는다(exit 2)
        - 모듈 바깥에 java 파일이 더 많기만 하면 ``sources-outside-reactor`` 알림만 남긴다

        Detector `sbmig.analyze.hollow.detect_hollow`; journal `hollow_reactor`."""
        try:
            from sbmig.analyze.hollow import (HOLLOW_FLAG, OUTSIDE_FLAG, detect_hollow, hollow_followup,
                                              outside_followup)
            res = detect_hollow(self.ws, getattr(profile, "poms", None) or [])
        except Exception as e:  # noqa: BLE001 - 검사가 실패해도 실행은 계속한다
            log.warning("hollow-reactor check skipped: %s: %s", type(e).__name__, e)
            return
        if res.hollow:
            self._flag(HOLLOW_FLAG)
            line = hollow_followup(res)
            if line not in report.manual_followups:
                # ADF 줄이나 Struts 1 줄이 이미 맨 앞에 있으면(policy: continue) 그 다음에 넣는다

                from sbmig.analyze.adf import ADF_PREFIX
                from sbmig.analyze.struts1 import PROJECT_PREFIX
                pos = 0
                while pos < len(report.manual_followups) and \
                        report.manual_followups[pos].startswith((ADF_PREFIX, PROJECT_PREFIX)):
                    pos += 1
                report.manual_followups.insert(pos, line)
            log.warning("hollow reactor: %s outside the modules (%s)%s — the run will not count as a success",
                        res.counts_text(), res.by_dir_text(), res.unresolved_text())
            self.ws.journal({"event": "hollow_reactor", **res.as_journal()})
        elif res.sources_outside:
            self._flag(OUTSIDE_FLAG)
            line = outside_followup(res)
            if line not in report.manual_followups:
                report.manual_followups.append(line)
            log.info("sources outside the reactor: %s (%s)", res.counts_text(), res.by_dir_text())
            self.ws.journal({"event": "sources_outside_reactor", **res.as_journal()})

    def _note_unlisted_poms(self, report: RunReport) -> None:
        """루트 pom.xml이 모듈로 이어지지 않는 pom을 인수인계 한 줄과 저널로 알린다. 그 pom은 바꾸지도 빌드하지도 않는다.
        접수가 루트 pom을 만든 프로젝트는 따로 알리므로 여기서는 보지 않는다. 예외를 던지지 않는다.

        Contract v2.1z-fl part B: `sbmig.analyze.unlisted`, `UNLISTED_LINE`, journal `unlisted_poms` {poms, count}.
        Runs at analyze like `_check_hollow`: after a conversion the tree is the generated project (the conversion
        reads the whole upload), so nothing is named there. A second analysis after the normalisation starts from
        the report before the first one: the line is written again, the journal event is not."""
        try:
            if self._generated_root_record():
                return
            from sbmig.analyze.aggregator import PARENT_LINK
            from sbmig.analyze.unlisted import unlisted_tops
            tops = unlisted_tops(self.ws)
            if not tops:
                return
            names = [PARENT_LINK.format(pom=p, parent=par) if par else p for p, par in tops]
            line = UNLISTED_LINE.format(poms=capped_names(names))
            if any(par for _p, par in tops[:NAMED_POMS_CAP]):
                line += UNLISTED_PARENT_TAIL
            if line not in report.manual_followups:
                report.manual_followups.append(line)
            if getattr(self, "_unlisted_noted", False):
                return
            self._unlisted_noted = True
            log.info("분석: 루트 pom.xml이 나열하지 않은 pom %d개는 바꾸거나 빌드하지 않음 - %s", len(tops), capped_names(names))
            self.ws.journal({"event": "unlisted_poms", "poms": [p for p, _par in tops], "count": len(tops)})
        except Exception as e:  # noqa: BLE001 - 알림 때문에 실행이 멈추지 않게 한다
            log.warning("unlisted poms not checked: %s: %s", type(e).__name__, e)

    def _classify_bundled_jars(self, report: RunReport) -> None:
        """동봉 jar 가운데 목표 부모 체인이 이미 관리하는 g:a에 ``superseded: …`` 메모를 붙인다.
        보고서의 동봉 jar 표에 쓴다. 그런 jar는 의존성으로 연결하지 않는다. 예외를 던지지 않는다.

        Managed keys: the post-restructure capture (`effective-depmgmt-after-restructure.json`), else the
        loop's `_managed_keys()`."""
        jars = list(getattr(getattr(report, "profile", None), "bundled_jars", None) or [])
        if not jars:
            return
        try:
            from sbmig.build.effective import AFTER_RESTRUCTURE_FILE, load_effective
            data = load_effective(self.ws, AFTER_RESTRUCTURE_FILE) or {}
            keys = {str(k) for k in (data.get("managed") or {})}
            for mod in (data.get("by_module") or {}).values():
                if isinstance(mod, dict):
                    keys |= {str(k) for k in (mod.get("managed") or {})}
            if not keys and self.loop is not None:
                keys = set(self.loop._managed_keys())  # noqa: SLF001 - 사전 시도와 같은 값을 쓴다
            for j in jars:
                key = f"{j.group_id}:{j.artifact_id}" if j.group_id and j.artifact_id else ""
                if key and key in keys and "superseded:" not in (j.note or ""):
                    mark = f"superseded: {key} is managed by the target parent chain"
                    j.note = f"{j.note}; {mark}" if j.note else mark
        except Exception as e:  # noqa: BLE001 - 보고서 표시 때문에 실행이 실패하지 않게 한다
            log.debug("bundled jar classification skipped: %s: %s", type(e).__name__, e)

    def _note_bundled_jars(self, profile: ProjectProfile) -> None:
        """분석 단계가 찾은 동봉 jar를 기록한다. 프로젝트에 있지만 어떤 pom도 선언하지 않은 jar다.
        플래그 ``bundled-jars``, 저널, 로그 한 줄, ``logs/bundled-jars.json``을 남긴다. 예외를 던지지 않는다.

        Wiring happens elsewhere: the restructure (`layout.wire_bundled_jars`) and the fix loop's pre-try
        `sbmig-bundled` on a build error."""
        try:
            jars = list(getattr(profile, "bundled_jars", None) or [])
            if not jars:
                return
            self._flag("bundled-jars")
            paths = [j.path for j in jars]
            coords = {j.path: (f"{j.group_id}:{j.artifact_id}:{j.version}" if j.group_id and j.artifact_id else None)
                      for j in jars}
            self.ws.journal({"event": "bundled_jars", "jars": paths, "coordinates": coords})
            names = [p.rsplit("/", 1)[-1] for p in paths]
            log.info("분석: 동봉 jar %d개 (pom 미선언) — %s", len(jars),
                     ", ".join(names[:5]) + (" …" if len(names) > 5 else ""))
            out = logs_dir(self.ws)
            out.mkdir(parents=True, exist_ok=True)
            (out / "bundled-jars.json").write_text(
                json.dumps([j.model_dump() for j in jars], ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as e:  # noqa: BLE001 - 기록이 실패해도 실행은 계속한다
            log.warning("bundled-jar record skipped: %s: %s", type(e).__name__, e)

    def _check_framework(self, report: RunReport, profile: ProjectProfile) -> bool:
        """분석 단계의 사내 프레임워크 검사 결과(``profile.framework``)를 기록한다. 예외를 던지지 않는다.
        - 아직 못 찾았으면 실제 Maven일 때만 ``dependency:tree``로 한 번 더 찾는다
        - 찾았으면 플래그 ``framework-project``와 인수인계 줄을 남긴다
        - 부모 pom도 의존성 트리도 읽지 못했으면 플래그 ``framework-unchecked``를 남긴다
        - ``framework.min_supported_version``보다 낮은 버전이면 아무것도 표시하지 않고 True를 반환한다(거절)
        - 이번 실행이 사내 규정으로 전환한 프로젝트면 무엇을 찾아도 전체 이관을 유지한다(``_converted_still_reached``)

        No-op when `profile.framework` is None (no patterns). The tree lookup needs `framework.transitive` !=
        off and no dry run; a failure only adds `transitive: <why>` to `unchecked`; then `decide_scope` again
        and `profile.json` re-saved. `framework-project` is not an attention flag. The Handover line goes
        after an ADF / hollow-reactor first line. Journal `framework_project` / `framework_check`. Contract
        `v2.1z-ak`."""
        use = getattr(profile, "framework", None)
        if use is None and not self.upgrade_planned:
            return False
        try:
            fw = importlib.import_module("sbmig.analyze.framework")
        except ImportError as e:  # pragma: no cover - the module ships with sbmig
            log.warning("framework check skipped: %s", e)
            return False
        try:
            fcfg = getattr(self.cfg, "framework", None)
            if use is not None and not use.found and str(getattr(fcfg, "transitive", "apply")) != "off" \
                    and self._real_maven and not self._dry_run and not self.upgrade_planned:
                try:
                    evidence, why = fw.transitive_evidence(self.ws, self.cfg, profile)
                except Exception as e:  # noqa: BLE001 - 예외를 던지지 않는 함수지만 방어적으로 받는다
                    evidence, why = [], f"{type(e).__name__}: {e}"
                use.evidence.extend(evidence or [])
                if why:
                    use.unchecked.append(f"transitive: {why}")
                use = fw.decide_scope(use, self.cfg)
                profile.framework = use
                self.ws.save_model("profile.json", profile)
            # 지원하지 않는 버전이면 프레임워크 실행으로 표시하기 전에 거절한다. 업그레이드가 채운 근거는 판단하지 않는다
            if framework_floor_step.check_analysis(self, report, profile, use):
                return True
            if framework_floor_step.converted(report):
                self._converted_still_reached(report, profile, use)
                return False
            # 업그레이드할 실행은 근거와 범위를 여기서 정한다. 분석이 근거를 못 찾았어도 프레임워크 실행이다
            use = self._mark_upgraded(report, profile, use)
            self._upgrade_not_applied(report, use)
            if not use.found:
                self.ws.journal({"event": "framework_check", "found": False, "unchecked": list(use.unchecked)})
                # 부모 pom도 의존성 트리도 읽지 못했으면 사내 프레임워크인지 알 수 없다. 실행은 그대로 하고 그 사실만 알린다
                if _framework_undecided(use):
                    self._flag(FRAMEWORK_UNCHECKED_FLAG)
                    log.warning("분석: 사내 프레임워크 여부를 확인하지 못함 (%s)", "; ".join(use.unchecked)[:300])
                    if FRAMEWORK_UNCHECKED_LINE not in report.manual_followups:
                        report.manual_followups.insert(self._first_lines_end(report), FRAMEWORK_UNCHECKED_LINE)
                return False
            self._flag(fw.FLAG)
            self.ws.journal({"event": "framework_project", "scope": use.scope, "artifacts": use.keys(),
                             "evidence": [e.model_dump() for e in use.evidence], "unchecked": list(use.unchecked),
                             "reason": use.reason, "name": use.name, "fix_loop": bool(use.fix_loop),
                             **({"way": use.way} if getattr(use, "way", "") else {})})
            what = "JDK와 jakarta만 적용" if use.reduced else "설정에 따라 전체 이관"
            log.info("분석: 사내 프레임워크 프로젝트 (%s) - %s", fw.summary_text(use), what)
            line = fw.framework_followup(use)
            if line and line not in report.manual_followups:
                report.manual_followups.insert(self._first_lines_end(report), line)
        except Exception as e:  # noqa: BLE001 - 기록이 실패해도 실행은 계속한다
            log.warning("framework check record skipped: %s: %s", type(e).__name__, e)
        return False

    def _converted_still_reached(self, report: RunReport, profile: ProjectProfile, use: Any) -> None:
        """사내 규정으로 전환한 프로젝트의 프레임워크 검사 결과를 기록한다. 이관 범위는 언제나 전체 이관이다.
        프레임워크가 남아 있으면 가져오는 라이브러리를 인수인계 줄로 알린다. 프레임워크 프로젝트로 표시하지는 않는다.

        No flag `framework-project` (its help points to a report block a converted run does not have) and no
        `framework-unchecked` (its line says such a project must not be migrated in full). Journal
        `framework_project` with scope `full` and way `convert`, else `framework_check`. Contract: docs/INTERFACES.md
        "v2.1z-ft"."""
        if use is None:
            return
        if not use.found:
            self.ws.journal({"event": "framework_check", "found": False, "unchecked": list(use.unchecked)})
            if _framework_undecided(use):
                log.warning("분석: 전환한 프로젝트에 사내 프레임워크가 남아 있는지 확인하지 못함 (%s)",
                            "; ".join(use.unchecked)[:300])
            return
        from sbmig.loop import convert as cv
        use = cv.keep_full_scope(use)
        profile.framework = use
        self.ws.save_model("profile.json", profile)
        self.ws.journal({"event": "framework_project", "scope": use.scope, "artifacts": use.keys(),
                         "evidence": [e.model_dump() for e in use.evidence], "unchecked": list(use.unchecked),
                         "reason": use.reason, "name": use.name, "fix_loop": bool(use.fix_loop), "way": use.way})
        own = [f"{p.group_id}:{p.artifact_id}" for p in profile.poms if p.group_id and p.artifact_id]
        line = cv.still_reached_followup(use, own)
        log.info("분석: 전환한 프로젝트에 사내 프레임워크가 남아 있음, 전체 이관 유지 (%s)", use.reason)
        if line and line not in report.manual_followups:
            report.manual_followups.insert(self._first_lines_end(report), line)

    @staticmethod
    def _first_lines_end(report: RunReport) -> int:
        """인수인계 맨 앞의 ADF 줄, Struts 1 줄, 프레임워크 버전 거절 줄, 소스 없는 reactor 줄 바로 다음 위치를 반환한다.
        프레임워크 줄이 여기 들어간다."""
        from sbmig.analyze.adf import ADF_PREFIX
        from sbmig.analyze.framework_floor import FLOOR_PREFIX
        from sbmig.analyze.hollow import HOLLOW_PREFIX
        from sbmig.analyze.struts1 import PROJECT_PREFIX
        pos = 0
        for line in report.manual_followups:
            if not line.startswith((ADF_PREFIX, PROJECT_PREFIX, FLOOR_PREFIX, HOLLOW_PREFIX)):
                break
            pos += 1
        return pos

    @property
    def reduced_scope(self) -> bool:
        """JDK와 jakarta만 올리는 사내 프레임워크 프로젝트 실행이면 True를 반환한다.

        `MigrationPlan.scope` once a plan exists, else `ProjectProfile.reduced_scope`."""
        if self.plan is not None:
            return getattr(self.plan, "scope", "full") == REDUCED_SCOPE
        return bool(getattr(self.profile, "reduced_scope", False)) if self.profile is not None else False

    @property
    def no_fix_loop(self) -> bool:
        """프레임워크 프로젝트를 변환과 빌드 한 번으로 끝내면 True를 반환한다.
        ``framework.fix_loop``가 false(기본값)일 때다. 그때는 수정 루프, 계획 조언, LLM 호출을 하지 않는다.

        Reads `FrameworkUse.fix_loop` recorded at analyze. Contract `v2.1z-aw`."""
        if not self.reduced_scope:
            return False
        use = getattr(self.profile, "framework", None) if self.profile is not None else None
        return not bool(getattr(use, "fix_loop", False))

    def remediation_after_failed_build(self, report: RunReport) -> bool:
        """빌드가 실패해도 취약점 조치를 이어서 실행해야 하면 True를 반환한다.
        ``remediation.after_failed_build``가 ``framework``이고, 프레임워크 프로젝트의 최종 빌드가 실패했을 때다.
        빌드는 통과했지만 변환이 실패한 프레임워크 실행도 True다. 수정 루프를 실행했는지와는 상관없다.

        The other chain conditions (switch, abort, stop) are the caller's; the caller passes
        `baseline_may_fail` only when `final_build_failed`."""
        rem = getattr(self.cfg, "remediation", None)
        if str(getattr(rem, "after_failed_build", "never") or "never") != "framework" or not self.reduced_scope:
            return False
        if not self._verify_results or report.final_build is None:
            return False
        if self.final_build_failed:
            return True
        # 빌드는 통과했지만 변환이 실패해 성공이 아닌 실행도 조치를 이어 간다
        return self.conversion_failed

    def _target_boot_lines(self, report: RunReport, plan: MigrationPlan) -> None:
        """전체 이관의 목표 Boot 답을 기록한다. 계획 노트와 같은 문장을 경고 로그로 남긴다.
        - 체인의 버전이 설정 값과 다르면 저널 ``target_boot`` 한 줄과 경고
        - 체인이 레시피와 다른 메이저에 있으면 경고와 인수인계 한 줄
        - ``parent_manages_spring_boot``가 false인데 체인이 다른 버전을 관리하면 경고
        프레임워크 실행(범위 jdk-jakarta)은 목표 Boot를 묻지 않는다.

        The answer is the run's stored one (`sbmig.build.target_boot.target_boot`, computed once by the planner).
        No flag, no verdict."""
        if getattr(plan, "scope", "full") != "full":
            return
        try:
            from sbmig.build.target_boot import target_boot
            boot = target_boot(self.cfg)
        except Exception as e:  # noqa: BLE001 - 기록 때문에 계획을 실패시키지 않는다
            log.debug("target boot lines skipped: %s", e)
            return
        if boot.differs:
            self.ws.journal(boot.as_journal())
            log.warning("%s", boot.sentence())
        if boot.major_mismatch:
            log.warning("%s", boot.major_sentence())
            if boot.major_sentence() not in report.manual_followups:
                report.manual_followups.append(boot.major_sentence())
        if boot.ignored_chain:
            log.warning("%s", boot.ignored_sentence())

    def step_plan(self, report: RunReport, stop_after: Phase | None,
                  dry_run: bool) -> list[tuple[Phase, list[tuple[int, PlanStep]]]] | None:
        """계획 단계를 실행한다. 계획을 세우고 오류 목록과 ``BuildFixLoop``를 만든 뒤 단계 묶음 목록을 반환한다.
        묶음 순서는 변환 -> 재구성(구조 검토 포함) -> 검증이다. 계획 뒤에 멈추면 None을 반환한다.

        A group = consecutive plan steps of the same phase; MSA plans may repeat a phase per target."""
        with stage("plan"):
            return self._step_plan(report, stop_after, dry_run)

    def _step_plan(self, report: RunReport, stop_after: Phase | None,
                   dry_run: bool) -> list[tuple[Phase, list[tuple[int, PlanStep]]]] | None:
        """``step_plan``의 본문이다. 정규화 뒤에 다시 분석했으면 계획도 이 메서드로 다시 세운다.
        실행할 단계 묶음을 순서대로 반환한다. None이면 단계를 실행하지 않고 끝낸다.
        ``stop_after``가 계획까지이거나, 정규화 뒤의 재분석에서 실행이 끝났을 때다.
        모듈 밖의 파일을 모듈 안으로 옮기지 못해 멈출 때는 ``_RunAborted``를 던진다."""
        profile = self.profile
        assert profile is not None
        t = self.clock()
        plan = self._plan_with_advisories(profile, report.advisories)
        plan = self._advise_plan(plan)
        try:    # pom에 선언된 저장소를 알린다. settings 미러가 덮지 않는 저장소는 후속 조치로 남긴다
            from sbmig.build.mvn import repository_notes
            for n in repository_notes(profile.poms, self.cfg):
                if n not in plan.notes:
                    plan.notes.append(n)
                (log.warning if n.startswith("followup:") else log.info)("%s", n)
        except Exception as e:  # noqa: BLE001 - 안내 때문에 계획을 실패시키지 않는다
            log.debug("repository notes skipped: %s", e)
        self._note_stopped_normalization(plan, report, stop_after)
        self.plan = plan
        report.plan = plan
        self.ws.save_model("plan.json", plan)
        fw_use = getattr(profile, "framework", None)
        self.ws.journal({"event": "plan", "steps": [s.id for s in plan.steps], "notes": plan.notes,
                         "scope": getattr(plan, "scope", "full"), "name": getattr(fw_use, "name", "") or "",
                         "fix_loop": bool(getattr(fw_use, "fix_loop", False))})
        self._target_boot_lines(report, plan)
        for n in plan.notes:
            if n.startswith("followup:"):
                report.manual_followups.append(n[len("followup:"):].strip())
        self._timed("plan", t)
        if self._stop(stop_after, Phase.PLAN):
            return None
        # 4. 단계 실행 ------------------------------------------------------------
        # 오류 목록은 계획 뒤에 연다. 첫 기록은 transform.compile에서 난 오류(seen compile)다
        self._start_error_list(dry_run)
        self.loop = BuildFixLoop(self.cfg, self.ws, self.build_runner, self.triager, self.fixer, self.kb, profile,
                                 plan_notes=plan.notes,
                                 budget=self.budget, dry_run=dry_run, blocked=self.blocked,
                                 locator=self._resolve_locator(), advisories=list(report.advisories or []),
                                 script_runner=self.script_runner, edit_applier=self._edit_applier,
                                 errors=self.errors, edit_guard=outside_build_guard())
        self._wall_left_out_poms(self.loop)        # 이번 실행에서 뺀 pom은 고치지 않는다
        self._handoff_restructure()        # 재구성 뒤에 만든 루프도 재구성 결과를 받게 한다
        # 사내 규정 전환을 한 실행이면 전환 기록을 수정 루프에 넘긴다
        conversion = getattr(report, "conversion", None)
        if conversion is not None and bool(getattr(conversion, "converted", False)):
            self.loop.conversion = conversion
        steps = list(plan.steps)
        # 계획에 최종 빌드가 없어도 always_final_verify가 켜져 있으면 verify.build를 덧붙인다. 최종 빌드는 반드시 한다
        if self.cfg.loop.always_final_verify and not any(s.kind == StepKind.BUILD and s.phase == Phase.VERIFY
                                                         for s in steps):
            steps.append(PlanStep(id="verify.build", kind=StepKind.BUILD, phase=Phase.VERIFY,
                                  title="final mvn clean package", build_goal="clean package",
                                  reason="always_final_verify"))
        self._run_steps = list(steps)
        # 변환 전 산출물은 계획이 실행되기로 정해진 뒤, 트리를 바꾸는 첫 단계 전에 기록한다
        self._packaging_observe(report, stop_after, dry_run)
        # 모듈 밖 폴더에서 산출물을 만드는 모듈이면 표준 폴더로 옮겨 보고, 원래 산출물이 같으면 그 트리로 다시 분석한다
        if self._normalize_layout(report):
            return self._after_normalize(report, stop_after, dry_run)
        self._stop_not_normalized(report)
        groups: list[tuple[Phase, list[tuple[int, PlanStep]]]] = []
        for i, s in enumerate(steps):
            if groups and groups[-1][0] == s.phase:
                groups[-1][1].append((i, s))
            else:
                groups.append((s.phase, [(i, s)]))
        return groups

    def step_phase(self, report: RunReport, phase: Phase, items: list[tuple[int, PlanStep]],
                   stop_after: Phase | None) -> PhaseResult | None:
        """단계 묶음 하나를 실행하고 PhaseResult를 반환한다. 결과는 ``report.phases``에도 넣는다.
        ``stop_after`` 뒤의 묶음이면 None을 반환한다. 수정 루프가 실행을 중단했으면 ``_RunAborted``를 던진다.
        단계 안에서 예외가 나면 그때까지 한 일을 보고서에 남기고 예외를 다시 던진다."""
        if stop_after is not None and _PHASE_ORDER.index(phase) > _PHASE_ORDER.index(stop_after):
            # MSA 계획은 서비스마다 단계가 반복된다. stop_after 뒤의 단계만 건너뛴다
            self.ws.journal({"event": "phase_skipped", "phase": phase.value, "reason": f"stop_after={stop_after.value}"})
            return None
        t = self.clock()
        pr = PhaseResult(phase=phase, step_ids=[s.id for _, s in items], ok=True)
        self.ws.journal({"event": "phase_start", "phase": phase.value, "steps": pr.step_ids})
        try:
            with stage(phase.value):
                self._run_phase(pr, items)
        except BaseException as e:
            # git 타임아웃이나 버그로 예외가 나도 그때까지의 결과(MSA에서 먼저 성공한 서비스 빌드 등)는 보고서에 남긴다
            pr.ok = False
            pr.notes.append(f"phase interrupted: {type(e).__name__}: {e}")
            pr.finished_at = utcnow()
            report.phases.append(pr)        # 차단 항목은 실행 전체의 차단 목록에 이미 있다
            self.ws.journal({"event": "phase_end", "phase": phase.value, "ok": False, "build_ok": pr.build_ok,
                             "iterations": pr.iterations, "attempts": len(pr.attempts),
                             "remaining_errors": len(pr.remaining_errors), "blocked": [b.id for b in pr.blocked],
                             "interrupted": f"{type(e).__name__}: {e}"[:300]})
            raise
        pr.finished_at = utcnow()
        report.phases.append(pr)
        self.ws.journal({"event": "phase_end", "phase": phase.value, "ok": pr.ok, "build_ok": pr.build_ok,
                         "iterations": pr.iterations, "attempts": len(pr.attempts),
                         "remaining_errors": len(pr.remaining_errors), "blocked": [b.id for b in pr.blocked]})
        if self.loop is not None and self.loop.aborted:
            self.ws.journal({"event": "run_aborted", "phase": phase.value, "reason": self.loop.aborted})
            self._timed(phase.value, t)
            raise _RunAborted(self.loop.aborted)
        if not pr.ok and phase != Phase.VERIFY:
            self._phase_failed = True
        self._timed(phase.value, t)
        return pr

    def step_finish(self, report: RunReport, stop_after: Phase | None) -> None:
        """마지막 묶음까지 실행한 뒤 ``stopped-after-*`` 플래그를 남긴다. ``stop_after``가 없거나 verify면 남기지 않는다.
        빌드가 통과한 실행이면 부모 체인이 관리하는 버전 표기를 정리한다(``_version_tidy``).
        구조를 유지하는 실행이면 접수가 만든 임시 루트 pom을 여기서 지운다. 이어지는 취약점 조치보다 먼저다."""
        if stop_after is not None and stop_after != Phase.VERIFY:
            self._stop(stop_after, stop_after)
        # 빌드는 통과했지만 실행하면 실패하는 web.xml 등록을 가장 먼저 고친다. 뒤 단계들이 고친 트리를 본다
        webxml_javax.run(self, report, stop_after)
        # 프레임워크 클래스 옮겨 쓰기가 그다음이다. 마무리, 버전 정리, 산출물 비교가 최종 소스를 본다
        self._convert_port(report, stop_after)
        # XML 빈 정의를 Java 설정으로 옮기기도 마무리, 버전 정리, 산출물 비교보다 먼저다. 그 단계들이 최종 소스를 본다
        self._bean_java(report, stop_after)
        # 라이브러리 마무리는 의존성을 더할 수 있어서 버전 정리보다 먼저 한다. 둘 다 임시 루트 pom을 지우기 전에 한다
        self._library_completion(report, stop_after)
        # 버전 정리는 루트에서 Maven을 실행하므로 임시 루트 pom을 지우기 전에 한다
        self._version_tidy(report, stop_after)
        # 저장소에서 받는 라이브러리의 jar 파일을 지우고 다시 빌드한다. 산출물 비교가 그 빌드의 산출물을 본다
        jar_cleanup_step.run(self, report, stop_after)
        # 산출물 비교는 마지막 빌드 뒤, 임시 루트 pom을 지우기 전에 한다
        self._packaging_compare(report)
        self._end_generated_root(report)          # 임시 루트 pom을 판단한 뒤 치워 둔 프로필 모듈 목록을 마무리한다

    # ------------------------------------------------------------------ 지원 종료 라이브러리 마무리
    def _completion_not_for(self, report: RunReport, stop_after: Phase | None) -> str:
        """빌드 뒤에 지원 종료 라이브러리의 남은 흔적을 마무리할 실행인지 정한다.
        끝까지 간 전체 이관이고 최종 빌드가 통과했을 때만 한다. 이때 빈 문자열을 반환한다.
        아니면 하지 않는 이유를 짧은 코드로 반환한다.

        docs/INTERFACES.md "v2.1z-cs": flow `full`, not a dry run, a plan of scope `full` (a reduced or an
        upgraded framework run is not one), no `--stop-after`, not aborted, every planned final build passed and
        the run a success (`build_succeeded`)."""
        if self._flow != FLOW_FULL:
            return "flow"
        if self._dry_run or "dry-run" in report.flags:
            return "dry-run"
        if self.plan is None:
            return "no-plan"
        if getattr(self.plan, "scope", "full") != "full" or self.reduced_scope:
            return "reduced"
        if stop_after is not None:
            return f"stop_after={stop_after.value}"
        if self.abort_reason is not None or _aborted(report.flags):
            return "aborted"
        if not self.build_succeeded(report):
            return "build"
        return ""

    def _completion_libraries(self, report: RunReport) -> list[str]:
        """마무리할 라이브러리 id를 설정 순서대로 반환한다. 분석이 권고로 찾은 라이브러리만이다."""
        cc = getattr(self.cfg, "completion", None)
        found = {getattr(f, "advisory_id", "") for f in (report.advisories or [])} | \
            {getattr(f, "library", "") for f in (report.advisories or [])}
        return [x for x in list(getattr(cc, "libraries", None) or []) if x in found]

    def _library_completion(self, report: RunReport, stop_after: Phase | None) -> None:
        """빌드가 통과한 실행에서 지원 종료 라이브러리의 남은 흔적을 수정 루프의 방식으로 마무리한다. 예외를 던지지 않는다.
        시도마다 최종 빌드를 다시 하고 흔적을 다시 찾는다. 통과하고 흔적이 줄어든 시도만 남긴다.
        결과는 ``report.library_completions``와 저널 ``library_completion``에 남긴다. 실행의 성공 여부는 바꾸지 않는다.

        Rules (docs/INTERFACES.md "v2.1z-cs"): a run `_completion_not_for` names gets no record (journal
        `library_completion` {ran: false, why} for `--stop-after` only). A library without leftovers gets no
        record. `completion.enabled: false` -> `skipped` `disabled`; a stop request / the time budget ->
        `skipped` `stopped` / `time-budget` (also for the libraries after it); no LLM and no stored script ->
        `skipped` `no-llm`. The tries are `sbmig.loop.completion.CompletionLoop`'s; the rebuilds are rounds of
        every planned final build with the verify step's command (`_verify_builder`, label `eol<n>`), logged and
        journalled (`library_completion_build`) and never put into the error list, the fix loop or the KB's
        error records. A kept try's passing builds replace the verify results (the delivered tree's build); a
        failed one leaves them. After each library the tree must be clean at the commit of its last kept try
        (else it is reset there; failing that, an ERROR and a follow-up line)."""
        try:
            cc = getattr(self.cfg, "completion", None)
            if cc is None:
                return
            why_not = self._completion_not_for(report, stop_after)
            if why_not:
                if why_not.startswith("stop_after="):
                    self.ws.journal({"event": "library_completion", "ran": False, "why": why_not})
                return
            libs = self._completion_libraries(report)
            if not libs:
                return
        except Exception as e:  # noqa: BLE001 - 마무리 단계 때문에 실행 결과가 바뀌지 않게 한다
            log.warning("library completion not started: %s: %s", type(e).__name__, e)
            return
        t0 = self.clock()
        try:
            with stage("verify"):
                self._library_completion_run(report, libs, cc)
        except Exception as e:  # noqa: BLE001 - 마무리 단계 때문에 실행 결과가 바뀌지 않게 한다
            log.warning("library completion failed: %s: %s", type(e).__name__, e)
        finally:
            self._timed("library_completion", t0)

    def _library_completion_run(self, report: RunReport, libs: list[str], cc: Any) -> None:
        """``_library_completion``의 본문이다. 라이브러리마다 남은 흔적을 찾고, 있으면 LLM 수정과 재빌드로 없앤다.
        고칠 흔적이 없는 라이브러리는 기록하지 않는다. 흔적 검사를 끝까지 하지 못하면 고치지 않고 건너뛴다.
        무엇이 남았는지 모르기 때문이다. 건너뛴 이유도 라이브러리마다 기록한다."""
        from sbmig.analyze.leftovers import actionable, load_rules, scan_leftovers

        rules = load_rules(self.cfg)
        engine: Any = None
        stopped = ""
        self._llm_exhausted_before_completion = self.budget.llm_limited and self.budget.llm_exhausted()
        asis = self._asis_maps(report)
        first = scan_leftovers(self.ws, self.cfg, libs, rules=rules, **asis)
        if not first.complete:
            self.ws.journal({"event": "library_completion_scan", "complete": False, "why": first.why,
                             "file": first.file})
            # 검사를 끝까지 하지 못했으면 무엇이 남았는지 모른다. 마무리하지 않는다
            for lib in libs:
                self._completion_record(report, LibraryCompletion(library=lib, state="skipped",
                                                                  why="scan-incomplete"))
            log.warning("라이브러리 마무리: 흔적 검사를 끝까지 하지 못함 (%s%s) — 하지 않음", first.why,
                        f", 파일 {first.file}" if first.file else "")
            return
        for lib in libs:
            scan = scan_leftovers(self.ws, self.cfg, [lib], rules=rules, **asis)
            if not scan.complete:
                self._completion_record(report, LibraryCompletion(library=lib, state="skipped", why="scan-incomplete"))
                continue
            rows = actionable(scan.rows)
            if not rows:
                log.info("라이브러리 마무리: %s 고칠 흔적 없음%s", lib,
                         f" (설정 키 {len(scan.rows)}개는 보고만 함)" if scan.rows else "")
                continue
            rec = None
            stopped = stopped or self._tidy_stop_reason()
            if not getattr(cc, "enabled", True):
                rec = LibraryCompletion(library=lib, state="skipped", why="disabled", before=rows, after=rows)
            elif stopped:
                rec = LibraryCompletion(library=lib, state="skipped", why=stopped, before=rows, after=rows)
            else:
                # 고치려면 저장소에 없는 아티팩트가 필요하면(계획이 그 세트를 뺐다) LLM에 묻지 않는다. 쓰지 않는 관리 항목은 지운다
                missing = self._completion_unavailable(lib, rows, rules)
                unavailable = f"artifact-unavailable: {missing}" if missing else ""
                if engine is None:
                    engine = self._completion_engine()
                base = self.ws.head()
                state = {"head": base}

                def on_kept(results: list[BuildResult], _s=state) -> None:
                    _s["head"] = self.ws.head()
                    self._verify_results = list(results)
                    report.final_build = results[-1]

                rec = engine.complete(lib, rows, rebuild=self._completion_build, rules=rules,
                                      detect=lambda _l=lib: scan_leftovers(self.ws, self.cfg, [_l], rules=rules,
                                                                           **asis),
                                      halt=self._tidy_stop_reason, max_llm=int(getattr(cc, "max_llm_tries", 2) or 0),
                                      on_kept=on_kept, llm_off=self._completion_llm_off(),
                                      advisory_clear=lambda _l=lib: self._advisory_clear(report, _l),
                                      ask_block=unavailable, resolved=self._resolved_by_builds)
                self._completion_attempts = list(engine.attempts)
                # 마무리 루프가 남긴 후속 조치(번들 jar, 메이저 업그레이드 안내 등)도 보고서에 넣는다. 플래그는 넣지 않는다
                report.manual_followups += [f for f in engine.followups if f not in report.manual_followups]
                if rec.state == "unconfirmed" and engine.unconfirmed is not None:
                    self._completion_unconfirm(report, engine.unconfirmed.base, engine.unconfirmed.files,
                                               engine.unconfirmed.why)
                elif not self._completion_settle(state["head"]):
                    rec.state, rec.why = "unconfirmed", "rollback-failed"
                    self._completion_unconfirm(report, state["head"], [])
                if rec.why in ("stopped", "time-budget"):
                    stopped = rec.why
            self._completion_record(report, rec)
            if rec.state == "unconfirmed":
                break                                 # 확인되지 않은 트리 위에서는 더 고치지 않는다

    def _unresolved_artifacts(self, library: str = "") -> list[str]:
        """계획이 저장소에서 버전을 찾지 못해 뺀 아티팩트의 g:a 목록을 계획 메모에서 읽는다.
        ``library``가 있으면 그 라이브러리의 세트(이름이 ``<라이브러리>_``로 시작)를 뺀 메모만 본다."""
        out: list[str] = []
        for n in list(getattr(self.plan, "notes", None) or []):
            for m in UNRESOLVED_NOTE_RE.finditer(str(n)):
                sets = [x for x in re.split(r"[\s/,]+", m.group("sets") or "") if x]
                if library and not any(x.startswith(f"{library}_") or x == library for x in sets):
                    continue
                if m.group("ga") not in out:
                    out.append(m.group("ga"))
        return out

    def _completion_unavailable(self, library: str, rows: list, rules: Any) -> str:
        """그 라이브러리를 고칠 수 없는 이유가 되는, 저장소에 없는 아티팩트의 g:a를 반환한다. 없으면 빈 문자열이다.
        계획이 그 라이브러리의 세트를 뺐으면 흔적이 무엇이든 그렇다. 아니면 모든 흔적이 그 아티팩트를 ``needs``로 둘 때다."""
        import fnmatch
        whole = self._unresolved_artifacts(library)
        if whole:
            return ", ".join(whole)
        missing = self._unresolved_artifacts()
        if not missing or not rows:
            return ""
        found: list[str] = []
        for r in rows:
            rule = rules.get(r.library).usage_rule(r.what) if r.kind == "usage" and rules.get(r.library) else None
            needs = list(getattr(rule, "needs", ()) or ())
            hit = [ga for ga in missing if any(fnmatch.fnmatchcase(ga, p) for p in needs)]
            if not hit:
                return ""
            found += [ga for ga in hit if ga not in found]
        return ", ".join(found)

    def _kept_only_artifacts(self, findings: list) -> None:
        """권고의 as-is g:a 중 이관한 빌드 밖에 남겨 둔 pom에만 있던 것을 빼고 그 사실을 노트로 남긴다.
        보고서가 그 라이브러리를 이관한 빌드에서 바꾸거나 없앤 것처럼 쓰지 않게 하기 위해서다."""
        kept = self._kept_only_keys()
        for f in findings:
            gone = [a for a in f.artifacts if a in kept]
            if not gone:
                continue
            f.artifacts = [a for a in f.artifacts if a not in kept]
            note = ("declared only in poms kept outside the migrated build: " + ", ".join(gone[:5])
                    + (" …" if len(gone) > 5 else ""))
            if note not in f.notes:
                f.notes.append(note)

    def _kept_only_keys(self) -> set[str]:
        """이관한 빌드 밖에 남겨 둔 as-is pom에만 선언된 g:a 집합을 반환한다.
        이관한 빌드가 쓰지 않은 라이브러리라서, 권고와 흔적 검사에서 뺄 때 쓴다. 그런 라이브러리가 없으면 빈 집합이다."""
        outside = getattr(self.ws, "is_outside_build", None)
        if not callable(outside) or not getattr(self.ws, "outside_build", None) or self.profile is None:
            return set()
        poms = [*(self.profile.poms or []), *([self.profile.root_pom] if self.profile.root_pom else [])]
        return {d.key for pi in poms if outside(pi.path) for d in (pi.dependencies or [])} - {
            d.key for pi in poms if not outside(pi.path) for d in (pi.dependencies or [])}

    def _asis_maps(self, report: RunReport) -> dict[str, Any]:
        """흔적 검사에 넘길 변환 전 정보(설정 키 이름, pom의 g:a)을 권고별로 모은다.
        재구성이 이관한 빌드 밖에 남겨 둔 pom에만 있던 g:a는 넣지 않는다. 그 pom은 이관한 빌드가 아니다."""
        found = list(report.advisories or [])
        kept = self._kept_only_keys()
        return {"asis_keys": {f.advisory_id: list(f.asis_keys) for f in found},
                "asis_artifacts": {f.advisory_id: [a for a in f.artifacts if a not in kept] for f in found}}

    def _completion_record(self, report: RunReport, rec: LibraryCompletion) -> None:
        """라이브러리 하나의 마무리 결과를 보고서, 저널, 로그에 남긴다."""
        report.library_completions.append(rec)
        self.ws.journal({"event": "library_completion", "library": rec.library, "state": rec.state,
                         "why": rec.why, "by": list(rec.by), "tries": rec.tries, "before": len(rec.before),
                         "after": len(rec.after),
                         "left": [f"{r.kind}:{r.what}@{r.file}" for r in rec.after][:30]})
        log.info("라이브러리 마무리: %s %s%s, 흔적 %d → %d, LLM %d회", rec.library, rec.state,
                 f" ({rec.why})" if rec.why else "", len(rec.before), len(rec.after), rec.tries)

    def _advisory_clear(self, report: RunReport, library: str) -> bool:
        """그 라이브러리의 권고를 지금 트리로 다시 확인해 교체됐는지 반환한다. 권고가 없으면 True다."""
        found = [f for f in (report.advisories or []) if f.advisory_id == library]
        if not found:
            return True
        from sbmig.advisory import verify_advisories
        copies = [f.model_copy(deep=True) for f in found]
        verify_advisories(copies, self.ws, self.cfg)
        return all(f.outcome == "replaced" for f in copies)

    def _resolved_by_builds(self, candidates: list[str]) -> tuple[Optional[dict[str, str]], str]:
        """계획한 최종 빌드의 대상마다 ``dependency:tree``로 후보 g:a를 Maven이 실제로 가져오는지 묻는다.
        가져오는 후보마다 그 경로(모듈이 직접 선언한 의존성부터)를 담은 dict와 빈 이유를 반환한다.
        트리를 하나라도 읽지 못하면 (None, 이유)다. 모르는 것을 "가져오지 않음"으로 보지 않는다. 예외를 던지지 않는다.

        Reuses `sbmig.build.deptree.dependency_tree_status` / `paths_to` (the framework check and the javax
        inventory run the same plugin call): one full `dependency:tree` per target of the planned final builds
        (`_tree_paths`: every module the target covers must be in the output, else unknown) (`_verify_steps`; a target the root reactor lists is asked from the root with `-pl`, any
        other from its own pom with `-f`). A read only: none of the recipe run's properties, a failure is a
        journal line (`deptree` by the helper, `library_completion_tree` here), never an error of the run. An
        injected `tree_reader(candidates)` replaces it (tests); without one and without real Maven the answer is
        unknown."""
        cands = sorted({c for c in candidates if c and ":" in c})
        if not cands:
            return {}, ""
        try:
            if self._tree_reader is not None:
                got = self._tree_reader(list(cands))
                found, why = (got if isinstance(got, tuple) else (got, ""))
            elif not self._real_maven:
                found, why = None, "no Maven in this run (custom build runner)"
            else:
                found, why = self._tree_paths(cands)
        except Exception as e:  # noqa: BLE001 - 읽지 못하면 아무것도 지우지 않는다
            found, why = None, f"{type(e).__name__}: {e}"
        self.ws.journal({"event": "library_completion_tree", "candidates": cands, "ok": found is not None,
                         "resolved": sorted(found or {}), "why": why[:300] if why else ""})
        return found, why

    def _tree_paths(self, cands: list[str]) -> tuple[Optional[dict[str, str]], str]:
        """실제 Maven으로 대상마다 트리를 읽어 가져오는 후보와 그 경로를 모은다.
        대상의 빌드가 다루는 모듈이 하나라도 트리에 없으면 모르는 것으로 보고 (None, 이유)를 반환한다.

        The tree is read WITHOUT `-Dincludes`: measured with maven-dependency-plugin 3.8.1, a module none of
        whose nodes match the includes prints no line at all, exactly like a module whose pom sets its own
        `<outputFile>` or `<skip>true</skip>`; only a full tree prints every module's root line, so a missing
        root can only mean the module was not read. Expected roots: every reactor project the target's build
        covers (the root reactor for a root target, the target itself for `-pl <t> -am`, the target's own
        reactor for `-f <t>/pom.xml`), keys from the tree's current poms. The expected set is a SUPERSET: every
        module any pom of the reactor names in `<modules>` AND in every profile's `<modules>`, active or not; a
        profile module the build does not activate is then not printed and the tree reads as unknown (the safe
        direction, no reading of profile activation). The candidates are matched here."""
        from sbmig.build import deptree
        key_of, modules_of = self._reactor_modules()
        found: dict[str, str] = {}
        for module, standalone in self._tree_targets():
            roots, why = deptree.dependency_tree_status(self.ws, self.cfg, module, (), standalone=standalone)
            if why:
                return None, why
            if module is None:
                expected = _reach_all(modules_of, "pom.xml")
            elif standalone:
                expected = _reach_all(modules_of, f"{module}/pom.xml")
            else:
                expected = [f"{module}/pom.xml"]
            printed = {r.gav.key for r in roots}
            # 좌표를 읽지 못한 모듈도 확인할 수 없으니 없는 것으로 본다
            missing = [p for p in expected if key_of.get(p) not in printed]
            if missing:
                where = posixpath.dirname(missing[0]) or "the root project"
                return None, f"dependency:tree printed nothing for {where}"
            for path in deptree.paths_to(roots, lambda n: n.gav.key in cands and not n.omitted):
                leaf = path[-1].gav.key
                if leaf in found:
                    continue
                chain = " -> ".join(n.gav.coordinates for n in path[1:])
                found[leaf] = chain if len(path) > 2 else f"{chain} (declared directly)"
        return found, ""

    def _tree_targets(self) -> list[tuple[Optional[str], bool]]:
        """최종 빌드의 대상을 ``dependency:tree``에 넘길 (모듈, 그 pom만으로 묻는지) 목록으로 반환한다. 모듈이 None이면 루트다."""
        from .fixloop import build_target_args
        targets: list[tuple[Optional[str], bool]] = []
        for st in self._verify_steps():
            t = (st.target or "").strip().strip("/")
            if not t or t == ".":
                item: tuple[Optional[str], bool] = (None, False)
            else:
                module, _extra = build_target_args(self.profile, t)
                item = (t, module is not None)        # 루트 reactor가 나열하지 않는 대상은 그 pom만으로 묻는다
            if item not in targets:
                targets.append(item)
        return targets or [(None, False)]

    def _reactor_modules(self) -> tuple[dict[str, str], dict[str, list[str]]]:
        """트리의 pom마다 (g:a, 그 pom이 나열한 모듈 pom 경로)를 모은다. 프로필의 ``<modules>``도 활성 여부와 상관없이 넣는다."""
        from sbmig.analyze.pom_parser import parse_poms
        from sbmig.restructure.pom_editor import PomEditor
        poms, _warnings = parse_poms(self.ws)
        # 좌표는 상속까지 푼 파서 값을 쓴다. 떠도는 사본 pom은 파서가 이미 뺀다
        key_of = {p.path: f"{p.group_id}:{p.artifact_id}" for p in poms if p.group_id and p.artifact_id}
        modules_of: dict[str, list[str]] = {}
        for rel in [p.path for p in poms]:
            try:
                ed = PomEditor(self.ws.abs(rel))
                names = [m.text or "" for m in ed.children(ed.find("modules"), "module")]
                for prof in ed.children(ed.child(ed.root, "profiles"), "profile"):
                    names += [m.text or "" for m in ed.children(ed.find_in(prof, "modules"), "module")]
            except Exception as e:  # noqa: BLE001 - 모듈 목록을 못 읽은 pom은 트리를 모름으로 만든다
                log.debug("reactor modules of %s not read: %s", rel, e)
                modules_of[rel] = [posixpath.join(posixpath.dirname(rel), "(modules not read)")]
                continue
            base = posixpath.dirname(rel)
            out: list[str] = []
            for n in (x.strip() for x in names):
                if not n:
                    continue
                t = posixpath.normpath(posixpath.join(base or ".", n))
                if not t.endswith(".xml"):
                    t = posixpath.join(t, "pom.xml")
                out.append(posixpath.normpath(t))
            modules_of[rel] = out
        return key_of, modules_of

    def _completion_engine(self) -> Any:
        """마무리용 수정 루프를 만든다. 오류 목록, 차단 목록, 시도 이력은 실행의 것과 따로 둔다. 예산은 같이 쓴다."""
        from .completion import CompletionLoop
        eng = CompletionLoop(self.cfg, self.ws, self.build_runner, self.triager, self.fixer, self.kb, self.profile,
                             plan_notes=list(getattr(self.plan, "notes", None) or []), budget=self.budget,
                             advisories=list((self.report.advisories if self.report else None) or []),
                             script_runner=self.script_runner, edit_applier=self._edit_applier)
        eng.edit_guard = outside_build_guard(eng.edit_guard)     # 빌드 밖에 남겨 둔 파일은 고치지 않는다
        self._wall_left_out_poms(eng)
        # 사내 규정 전환을 한 실행이면 마무리 루프도 전환 기록을 받아 수정 루프와 같은 검사를 한다
        conversion = getattr(self.loop, "conversion", None) if self.loop is not None else None
        if conversion is not None:
            eng.conversion = conversion
        if self.loop is not None:
            eng.restructure_results = list(getattr(self.loop, "restructure_results", []) or [])
            eng.restructure_modes = list(getattr(self.loop, "restructure_modes", []) or [])
        return eng

    def _completion_llm_off(self) -> str:
        """라이브러리 마무리에서 LLM을 쓸 수 없는 이유를 반환한다.
        수정 루프에서 이미 LLM 연결이나 설정이 실패했거나, 수정기가 스크립트를 만들지 못하는 경우다.
        둘 다 아니면 빈 문자열이다. LLM 예산이 남았는지는 여기서 확인하지 않는다."""
        loop = self.loop
        if loop is not None and (loop.llm_unavailable or loop.llm_config_error):
            return "llm-unavailable"
        if not callable(getattr(self.fixer, "propose_script", None)):
            return "no-script-fixer"
        return ""

    def _completion_build(self, label: str) -> tuple[bool, list[BuildResult]]:
        """계획한 최종 빌드를 검증 단계와 같은 명령과 대상으로 한 번씩 다시 실행한다. 모두 통과하면 (True, 결과)다.
        결과는 오류 목록, 수정 루프, KB에 넣지 않는다. 로그와 저널에만 남긴다."""
        results: list[BuildResult] = []
        for step in self._verify_steps():
            goal, _flags, build = self._verify_builder(step, label=label)
            res = build()
            results.append(res)
            log.info("라이브러리 마무리: 다시 빌드 %s (%s): %s", label, step.id,
                     "BUILD SUCCESS" if res.ok else f"{res.error_count} error(s)")
            self.ws.journal({"event": "library_completion_build", "label": label, "step": step.id,
                             "target": step.target, "ok": res.ok, "errors": res.error_count, "log": res.log_path})
            if not res.ok:
                return False, results
        return bool(results), results

    def _completion_settle(self, head: str) -> bool:
        """라이브러리 하나를 마친 뒤 프로젝트가 마지막으로 통과한 빌드의 커밋에 깨끗하게 있는지 확인한다.
        아니면 그 커밋으로 한 번 되돌려 본다. 그래도 아니면 False를 반환한다."""
        for _ in (1, 2):
            try:
                if self.ws.head() == head and not self.ws.is_dirty():
                    return True
                log.warning("library completion: the tree is not at %s — reset there", head[:12])
                self.ws.revert_to(head)
            except Exception as e:  # noqa: BLE001 - 한 번 더 확인하고 안 되면 확인되지 않은 트리로 기록한다
                log.error("library completion: the tree could not be put back to %s: %s", head[:12], e)
        try:
            return self.ws.head() == head and not self.ws.is_dirty()
        except Exception:  # noqa: BLE001
            return False

    def _completion_unconfirm(self, report: RunReport, base: str, files: list[str], why: str = "") -> None:
        """되돌리지 못한 마무리 시도를 기록한다. 결과 트리를 확인한 빌드가 없으므로 실행은 성공이 아니다.
        플래그 ``library-completion-unconfirmed``와 그 파일을 말하는 인수인계 줄을 남긴다.

        The one case in which a completion changes the verdict, through the version tidy's path
        (`final_builds_passed` reads `_completion_unconfirmed`). Contract: docs/INTERFACES.md "v2.1z-cs"."""
        self._completion_unconfirmed = True
        self._flag(FLAG_COMPLETION_UNCONFIRMED)
        files = [f for f in files if f]
        # 무시된 파일은 어느 커밋에도 없다. 그 경우는 원래 업로드와 비교하라고 쓴다
        template = COMPLETION_UNCONFIRMED_IGNORED_LINE if why == "ignored-file-changed" else COMPLETION_UNCONFIRMED_LINE
        line = template.format(files=", ".join(files) or "the project", them="it" if len(files) <= 1 else "them",
                               sha=(base or "?")[:12], hold="holds" if len(files) <= 1 else "hold")
        if line not in report.manual_followups:
            report.manual_followups.append(line)
        self.ws.journal({"event": "library_completion_unconfirmed", "base": base, "files": files[:20]})
        log.error("library completion: %s could not be put back; no build confirmed the delivered tree",
                  ", ".join(files) or "the project")

    # ------------------------------------------------------------------ 프레임워크를 쓰던 클래스 옮겨 쓰기
    def _port_may_run(self, result: Any) -> bool:
        """전환 커밋 직후 as-is 사본을 남겨 둘지 정한다. 옮겨 쓰기 단계가 돌 수 있을 때만 True다.

        docs/INTERFACES.md "v2.1z-dp" part 1: both switches on, flow `full`, not a dry run, and the carry left at
        least one class with why `uses-framework`."""
        ccfg = getattr(self.cfg, "convert", None)
        if ccfg is None or not bool(getattr(ccfg, "port", False)) or not bool(getattr(ccfg, "carry_own", False)):
            return False
        if self._flow != FLOW_FULL or self._dry_run:
            return False
        own = getattr(result, "own", None)
        return any(getattr(r, "kind", "") == "class" and getattr(r, "why", "") == "uses-framework"
                   for r in list(getattr(own, "rows", None) or []))

    def _remove_port_view(self) -> None:
        """남겨 둔 as-is 사본 폴더를 지운다. 지우지 못하면 WARNING만 남긴다."""
        view = getattr(self, "_convert_view", None)
        if view is None:
            return
        self._convert_view = None
        try:
            from sbmig.loop import convert as cv
            if view.exists() or view.is_symlink():
                cv.TreeSwap(self.ws.root, view).finish()
        except OSError as e:
            log.warning("framework port: the as-is copy %s was not removed: %s", view, e)

    def _port_not_for(self, report: RunReport, stop_after: Phase | None) -> str:
        """이 실행이 옮겨 쓰기를 하지 않는 이유를 반환한다. 해야 하면 빈 문자열이다.
        ``off``, ``flow``, ``dry-run``, ``not-converted``, ``nothing-left``는 기록을 남기지 않는 이유다.

        Order and codes: docs/INTERFACES.md "v2.1z-dp" part 1 (gate)."""
        ccfg = getattr(self.cfg, "convert", None)
        if ccfg is None or not bool(getattr(ccfg, "port", False)) or not bool(getattr(ccfg, "carry_own", False)):
            return "off"
        if self._flow != FLOW_FULL:
            return "flow"
        if self._dry_run or "dry-run" in report.flags:
            return "dry-run"
        conv = report.conversion
        if conv is None or not getattr(conv, "converted", False):
            return "not-converted"
        if not int((getattr(conv, "own_left_counts", None) or {}).get("class:uses-framework", 0) or 0):
            return "nothing-left"
        if stop_after is not None or self.abort_reason is not None or _aborted(report.flags):
            return "stopped"
        fn = getattr(self.ws, "stop_requested", None)
        try:
            if callable(fn) and fn():
                return "stopped"
        except Exception:  # noqa: BLE001 - 확인하지 못하면 멈춘 것으로 본다
            return "stopped"
        if not self.build_succeeded(report):
            return "build-not-passed"
        from sbmig.loop import convert as cv
        view = self._convert_view
        if view is None or not view.is_dir() or view.is_symlink() or self._convert_rules is None \
                or self._convert_options is None \
                or not (self.ws.run_dir / cv.CONVERT_DIR / cv.CARRY_FILE).is_file():
            return "no-view"
        loop = self.loop
        if self.budget.llm_off or not self.budget.llm_allowed() or (
                loop is not None and (loop.llm_unavailable or loop.llm_config_error)):
            return "no-llm"
        if self.budget.time_exceeded():
            return "time-budget"
        return ""

    def _port_llm(self) -> Any:
        """옮겨 쓰기에 쓸 LLM 클라이언트를 만든다. 호출마다 실행 예산에서 1회를 빼고 사용량을 따로 모은다."""
        return _BudgetedLLM(self.llm_client(), self.budget, sink=self._port_usage, default_model=self.cfg.llm.model)

    def _port_build(self, label: str) -> tuple[bool, list[BuildResult]]:
        """계획한 최종 빌드를 검증 단계와 같은 명령과 대상으로 한 번씩 다시 실행한다. 모두 통과하면 (True, 결과)다.
        결과는 오류 목록, 수정 루프, KB에 넣지 않는다. 로그와 저널(``convert_port_build``)에만 남긴다."""
        results: list[BuildResult] = []
        for step in self._verify_steps():
            _goal, _flags, build = self._verify_builder(step, label=label)
            res = build()
            results.append(res)
            log.info("프레임워크 클래스 옮겨 쓰기: 다시 빌드 %s (%s): %s", label, step.id,
                     "BUILD SUCCESS" if res.ok else f"{res.error_count} error(s)")
            self.ws.journal({"event": "convert_port_build", "label": label, "step": step.id,
                             "target": step.target, "ok": res.ok, "errors": res.error_count, "log": res.log_path})
            if not res.ok:
                return False, results
        return bool(results), results

    def _convert_port(self, report: RunReport, stop_after: Phase | None) -> None:
        """빌드가 통과한 전환 실행에서 프레임워크를 써서 남은 클래스를 LLM으로 옮겨 쓴다. 예외를 던지지 않는다.
        계획한 최종 빌드가 통과할 때만 결과를 남기고, 아니면 되돌린다. 실행의 성공 여부는 바꾸지 않는다.
        트리를 되돌리지 못한 경우에만 실행이 성공이 아니다(``convert-port-unconfirmed``).

        docs/INTERFACES.md "v2.1z-dp" parts 1, 2 and 5. A reason of `PORT_NO_TRACE` leaves no record at all; the
        other gate reasons are `port_status = "skipped"` with the journal event `convert_port`."""
        try:
            why = self._port_not_for(report, stop_after)
        except Exception as e:  # noqa: BLE001 - 옮겨 쓰기 때문에 실행 결과가 바뀌지 않게 한다
            log.warning("framework port not started: %s: %s", type(e).__name__, e)
            self._remove_port_view()
            return
        if why in PORT_NO_TRACE:
            self._remove_port_view()
            return
        from .port_step import PortOutcome, run_port
        t0 = self.clock()
        outcome: Any = None
        try:
            if why:
                outcome = PortOutcome(status="skipped", reason=why)
            else:
                with stage("verify"):
                    outcome = run_port(self, report)
            self._port_record(report, outcome)
        except Exception as e:  # noqa: BLE001 - 옮겨 쓰기 때문에 실행 결과가 바뀌지 않게 한다
            try:
                log.warning("framework port failed: %s: %s", type(e).__name__, e)
                # 기록하다 실패해도 되돌리지 못한 트리의 판정은 남긴다
                if getattr(outcome, "status", "") == "unconfirmed":
                    self._port_verdict(report, outcome)
            except Exception:  # noqa: BLE001 - 이 처리기는 어떤 경우에도 예외를 던지지 않는다
                self._port_unconfirmed = self._port_unconfirmed or getattr(outcome, "status", "") == "unconfirmed"
        finally:
            self._remove_port_view()
            self._timed("convert_port", t0)

    def _port_record(self, report: RunReport, outcome: Any) -> None:
        """옮겨 쓰기 결과를 ``report.conversion``, convert/carry.json, summary.json, 플래그, 인수인계 줄, 저널에 남긴다.
        반영한 경우에는 옮긴 것과 옮기지 않은 것의 기록도 최종 트리 기준으로 다시 채운다.
        반영한 결과의 기본 사실(상태, 커밋, 플래그, 인수인계 줄)은 나머지 기록보다 먼저 하나씩 따로 남긴다.

        docs/INTERFACES.md "v2.1z-dp" part 5. When the rest of the record of an applied port cannot be written, one
        more hand-over line (`cv.PORT_RECORD_INCOMPLETE_LINE`) names the commit; no status or verdict changes."""
        from sbmig.loop import convert as cv
        info = report.conversion
        # 판정과 넘겨줄 빌드 결과는 기록 파일을 쓰기 전에 정한다
        if outcome.status == "unconfirmed":
            self._port_verdict(report, outcome)
        applied = outcome.status == "applied" and outcome.final_result is not None
        if applied:
            self._port_applied_facts(report, info, outcome)
        complete = True
        try:
            if info is not None:
                complete = self._port_record_rest(report, info, outcome, applied)
        except Exception as e:  # noqa: BLE001 - 나머지 기록이 실패해도 반영한 사실은 남긴다
            log.warning("framework port: the record was not completed: %s: %s", type(e).__name__, e)
            complete = False
        if applied:
            if not complete:
                self._port_guarded(lambda: self._port_line(report, cv.port_record_incomplete_line(outcome.commit)))
            # 반영한 줄은 늘 마지막 줄이다
            self._port_guarded(lambda: self._port_last_line(report, info, outcome))
        counts = cv.port_counts(outcome)
        self._port_guarded(lambda: self.ws.journal({
            "event": "convert_port", "status": outcome.status, "reason": outcome.reason, "counts": counts,
            "seconds": outcome.seconds, "commit": outcome.commit}))
        log.info("프레임워크 클래스 옮겨 쓰기: %s%s (옮겨 씀 %d, 함께 들어감 %d, 남음 %d, 빌드 %d, LLM %d회)",
                 outcome.status, f" ({outcome.reason})" if outcome.reason else "", counts["ported"],
                 counts["unlocked"], counts["left"], counts["builds"], counts["llm_calls"])

    @staticmethod
    def _port_guarded(fn: Callable[[], Any]) -> bool:
        """한 부분을 실행하고 성공했는지 반환한다. 실패해도 예외를 던지지 않는다."""
        try:
            fn()
            return True
        except Exception as e:  # noqa: BLE001 - 한 문장이 실패해도 다음 문장은 실행한다
            log.warning("framework port: a part of the record failed: %s: %s", type(e).__name__, e)
            return False

    def _port_last_line(self, report: RunReport, info: Any, outcome: Any) -> None:
        """옮겨 쓰기를 반영했다는 인수인계 줄을 맨 끝으로 옮긴다. 먼저 넣어 둔 같은 줄은 지워 한 번만 나오게 한다."""
        from sbmig.loop import convert as cv
        module = str(getattr(info, "own_module", "") or "") or str(outcome.module or "")
        line = cv.port_applied_line(outcome, module)
        lines = report.manual_followups
        while line in lines:
            lines.remove(line)
        lines.append(line)

    def _port_line(self, report: RunReport, line: str) -> None:
        """옮겨 쓰기의 인수인계 줄을 추가한다. 같은 줄이 있으면 그대로 둔다."""
        if line not in report.manual_followups:
            report.manual_followups.append(line)

    def _port_applied_facts(self, report: RunReport, info: Any, outcome: Any) -> None:
        """반영한 옮겨 쓰기의 기본 사실을 하나씩 따로 남긴다. 한 가지가 실패해도 나머지는 남는다."""
        from sbmig.loop import convert as cv

        def results() -> None:
            if outcome.results:
                self._verify_results = list(outcome.results)
                report.final_build = outcome.results[-1]

        def facts() -> None:
            info.port_status, info.port_commit = "applied", str(outcome.commit or "")

        module = str(getattr(info, "own_module", "") or "") or str(outcome.module or "")
        self._port_guarded(results)
        if info is not None:
            self._port_guarded(facts)
        self._port_guarded(lambda: self._flag(cv.FLAG_PORTED))
        self._port_guarded(lambda: self._port_line(report, cv.port_applied_line(outcome, module)))

    def _port_record_rest(self, report: RunReport, info: Any, outcome: Any, applied: bool) -> bool:
        """옮겨 쓰기의 나머지 기록을 부분마다 따로 남긴다. 모두 남겼으면 True를 반환한다.
        한 부분이 실패해도 나머지 부분은 남긴다. 옮긴 것의 기록을 새로 만들지 못하면 carry.json은 있던 기록을 둔다."""
        from sbmig.fwconvert import carry
        from sbmig.loop import convert as cv
        ok = True
        old: dict[str, str] = {}

        def lines_before() -> None:
            old["carried"] = carry.carried_line(dict(info.carried), info.own_module) \
                if any(info.carried.values()) else ""
            old["left"] = carry.left_line(int(info.own_left_total), dict(info.own_left_counts)) \
                if carry.left_count(int(info.own_left_total), dict(info.own_left_counts)) else ""

        carry_ok = False
        if applied:
            ok &= self._port_guarded(lines_before)
            carry_ok = self._port_guarded(lambda: cv.apply_carry(info, outcome.final_result, self.cfg))
            ok &= carry_ok
        ok &= self._port_guarded(lambda: cv.apply_port(info, outcome, self.cfg))
        if carry_ok and "carried" in old:
            ok &= self._port_guarded(lambda: self._port_carry_lines(report, info, old["carried"], old["left"]))
        conv_dir = self.ws.run_dir / cv.CONVERT_DIR
        path = conv_dir / cv.CARRY_FILE
        record: dict[str, Any] = {}

        def existing() -> None:
            if path.is_file():
                record.update(json.loads(path.read_text(encoding="utf-8")))

        def fresh() -> None:
            made = cv.carry_record(outcome.final_result, self.cfg)
            record.clear()
            record.update(made)

        # 옮긴 것의 기록을 새로 만들지 못하면 있던 기록을 그대로 두고 port만 바꾼다
        ok &= self._port_guarded(existing)
        if carry_ok:
            ok &= self._port_guarded(fresh)

        def port_key() -> None:
            record["port"] = cv.port_record(outcome, self.cfg)

        ok &= self._port_guarded(port_key)
        ok &= self._port_guarded(lambda: path.write_text(json.dumps(record, ensure_ascii=False, indent=2),
                                                         encoding="utf-8"))
        ok &= self._port_guarded(lambda: (conv_dir / "summary.json").write_text(info.model_dump_json(indent=2),
                                                                               encoding="utf-8"))
        return bool(ok)

    def _port_verdict(self, report: RunReport, outcome: Any) -> None:
        """되돌리지 못한 옮겨 쓰기를 판정에 남긴다. 플래그와 맨 앞 인수인계 줄을 남기고 실행은 성공이 아니다.
        판정을 먼저 정하고, 나머지는 하나씩 따로 남긴다. 예외를 던지지 않는다."""
        self._port_unconfirmed = True
        head0 = str(getattr(outcome, "head0", "") or "")

        def flag() -> None:
            from sbmig.loop import convert as cv
            self._flag(cv.FLAG_PORT_UNCONFIRMED)

        def line() -> None:
            from sbmig.loop import convert as cv
            text = cv.port_unconfirmed_line(head0)
            if text not in report.manual_followups:
                report.manual_followups.insert(0, text)
        self._port_guarded(flag)
        self._port_guarded(line)
        self._port_guarded(lambda: log.error("framework port: the tree could not be put back to %s; no build "
                                             "confirmed the delivered tree", (head0 or "?")[:12]))

    def _port_carry_lines(self, report: RunReport, info: Any, old_carried: str, old_left: str) -> None:
        """옮겨 쓴 뒤 옮긴 것과 옮기지 않은 것의 인수인계 줄을 최종 트리 기준으로 바꾼다. 같은 자리에 넣는다."""
        from sbmig.fwconvert import carry
        lines = report.manual_followups
        new_carried = carry.carried_line(dict(info.carried), info.own_module) if any(info.carried.values()) else ""
        left_n = carry.left_count(int(info.own_left_total), dict(info.own_left_counts))
        new_left = carry.left_line(int(info.own_left_total), dict(info.own_left_counts)) if left_n else ""
        for old, new in ((old_carried, new_carried), (old_left, new_left)):
            if not old or old == new or old not in lines:
                continue
            at = lines.index(old)
            if new:
                lines[at] = new
            else:
                del lines[at]
        # 전환 때 옮긴 것이 없었으면 옮긴 것의 줄과 플래그를 새로 남긴다
        if new_carried and not old_carried:
            self._flag(carry.FLAG_CARRIED)
            if new_carried not in lines:
                lines.append(new_carried)
        if not left_n and carry.FLAG_LEFT in report.flags:
            report.flags.remove(carry.FLAG_LEFT)

    # ------------------------------------------------------------------ XML 빈 정의를 Java 설정으로 옮기기
    def _bean_java_note_apps(self, paths: Callable[[], list[str]]) -> None:
        """흐름이 만든 애플리케이션 클래스 후보를 기록한다. 실패해도 실행은 그대로 간다."""
        try:
            seen = getattr(self, "_bean_java_apps", None)
            if seen is None:
                seen = self._bean_java_apps = []
            for p in paths() or []:
                p = str(p or "").replace("\\", "/").strip("/")
                if p and p not in seen:
                    seen.append(p)
        except Exception as e:  # noqa: BLE001 - 기록하지 못한 클래스는 옮기기 단계가 보지 않는다
            log.debug("bean definitions as Java: an application class was not recorded (%s)", type(e).__name__)

    def _bean_java_app_classes(self) -> list[str]:
        """이번 실행이 만든 애플리케이션 클래스 가운데 지금 ``@ImportResource``로 XML을 불러오는 것의 경로를 반환한다.
        XML 빈 정의를 Java로 옮기는 단계가 이 클래스에서 시작해 옮길 XML을 찾는다.
        링크이거나, 너무 크거나, 읽지 못한 파일은 뺀다. 빈 목록이면 시작할 클래스가 없으므로 그 단계를 하지 않는다.

        docs/INTERFACES.md "v2.1z-dv" part 1: the candidates are the flows' own records (`_bean_java_note_apps`:
        the upgrade's written `.java` edits holding `@ImportResource`, the restructure's generated `.java` files,
        the conversion's application path); a candidate counts when it is a regular file (no link) of at most
        `beanjava_step.APP_MAX_BYTES` whose `@ImportResource` names at least one literal."""
        from .beanjava_step import APP_MAX_BYTES, import_literals
        out: list[str] = []
        root = Path(self.ws.root)
        for rel in list(getattr(self, "_bean_java_apps", None) or []):
            try:
                p = root / rel
                if p.is_symlink() or not p.is_file() or p.stat().st_size > APP_MAX_BYTES:
                    continue
                if import_literals(p.read_bytes().decode("utf-8", "replace")):
                    out.append(rel)
            except OSError:
                continue
        return out

    def _bean_java_not_for(self, report: RunReport, stop_after: Phase | None) -> str:
        """이 실행이 XML 빈 정의를 옮기지 않는 이유를 반환한다. 해야 하면 빈 문자열이다.
        ``switch-off``, ``not-a-migration``, ``no-application``은 기록을 남기지 않는 이유다.

        Order and codes: docs/INTERFACES.md "v2.1z-dv" part 1 (gate). `not-a-migration` also covers any
        `--stop-after`, an aborted run and a stop request (the port step's `stopped`)."""
        bcfg = getattr(self.cfg, "beanjava", None)
        if bcfg is None or not bool(getattr(bcfg, "enabled", False)):
            return "switch-off"
        if self._flow != FLOW_FULL or self._dry_run or "dry-run" in report.flags:
            return "not-a-migration"
        if stop_after is not None or self.abort_reason is not None or _aborted(report.flags):
            return "not-a-migration"
        fn = getattr(self.ws, "stop_requested", None)
        try:
            if callable(fn) and fn():
                return "not-a-migration"
        except Exception:  # noqa: BLE001 - 확인하지 못하면 멈춘 것으로 본다
            return "not-a-migration"
        if not self._bean_java_app_classes():
            return "no-application"
        if not self.build_succeeded(report):
            return "build-not-passed"
        loop = self.loop
        if self.budget.llm_off or not self.budget.llm_allowed() or (
                loop is not None and (loop.llm_unavailable or loop.llm_config_error)):
            return "no-llm"
        return ""

    def _bean_java_llm(self) -> Any:
        """옮기기에 쓸 LLM 클라이언트를 만든다. 호출마다 실행 예산에서 1회를 빼고 사용량을 따로 모은다."""
        return _BudgetedLLM(self.llm_client(), self.budget, sink=self._bean_java_usage,
                            default_model=self.cfg.llm.model)

    def _bean_java_pinned(self) -> dict[str, set[str]]:
        """앞 단계가 "XML에 남겼다"거나 "XML에서 지우라"고 안내한 빈의 이름을 XML 경로별로 모은다.
        업그레이드, 전환, 재구성의 기록에서 모은다. XML 빈 정의를 Java로 옮기는 단계는 이 빈을 옮기지 않는다.
        옮기면 안내가 가리키는 빈이 그 XML에 없게 된다. 그런 빈이 없으면 빈 dict다.

        docs/INTERFACES.md "v2.1z-dv" (follow-up 2): the full item list `upgrade/items.json` (the record's `items`
        are capped), else `report.upgrade.items`, read by `upgrade.bean_java_pinned`; plus the conversion's kept
        datasource (`convert.bean_java_pinned`, taken at the conversion); plus the full migration's JNDI datasources
        the restructure told the reader to remove (`layout_facts.bean_java_pinned`)."""
        from sbmig.loop import layout_facts as lf
        from sbmig.loop import upgrade as up
        out: dict[str, set[str]] = {k: set(v) for k, v in dict(getattr(self, "_bean_java_conv_pins", None) or {}).items()}
        for path, names in lf.bean_java_pinned(list(getattr(self, "_restructure_results", None) or [])).items():
            out.setdefault(path, set()).update(names)
        report = self.report
        info = getattr(report, "upgrade", None) if report is not None else None
        if info is None or not getattr(info, "upgraded", False):
            return out
        items: list[Any] = []
        try:
            loaded = json.loads((self.ws.run_dir / up.UPGRADE_DIR / up.ITEMS_FILE).read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                items = [x for x in loaded if isinstance(x, dict)]
        except (OSError, ValueError):
            items = []
        for path, names in up.bean_java_pinned(items or list(info.items or [])).items():
            out.setdefault(path, set()).update(names)
        return out

    def _bean_java_origins(self) -> dict[str, str] | None:
        """결과 트리의 파일마다 올린 프로젝트의 원래 파일을 반환한다. 정하지 못하면 None이다.
        원래 파일이 없는 파일은 내용이 같은 다른 결과 파일의 원래 파일을 쓴다. 산출물 비교도 내용으로 찾는다.

        `_final_origins` pairs one final file with one as-is file. A copy (the restructure copies the context XML into
        `legacy-config/` while the as-is file moves elsewhere) gets no origin there, yet the packaging check credits
        the as-is entry through the copy's bytes (`moved` by sha). So a final file without an origin takes the origin
        of a final file with the same blob, the first in path order."""
        found = self._final_origins()
        if found is None:
            return None
        try:
            entries = self.ws.tree_entries(self.ws.head())
        except Exception as e:  # noqa: BLE001 - 내용으로 찾지 못하면 이름 짝만 쓴다
            log.debug("bean definitions as Java: the tree entries were not read (%s)", type(e).__name__)
            return dict(found)
        by_sha: dict[str, str] = {}
        for f in sorted(found):
            v = entries.get(f)
            if v is not None:
                by_sha.setdefault(v[1], found[f])
        out = dict(found)
        for f in sorted(entries):
            if f not in out and entries[f][1] in by_sha:
                out[f] = by_sha[entries[f][1]]
        return out

    def _bean_java_build(self, label: str) -> tuple[bool, list[BuildResult]]:
        """계획한 최종 빌드를 검증 단계와 같은 명령과 대상으로 한 번씩 다시 실행한다. 모두 통과하면 (True, 결과)다.
        결과는 오류 목록, 수정 루프, KB에 넣지 않는다. 로그와 저널(``bean_java_build``)에만 남긴다."""
        results: list[BuildResult] = []
        for step in self._verify_steps():
            _goal, _flags, build = self._verify_builder(step, label=label)
            res = build()
            results.append(res)
            log.info("XML 빈 정의 옮기기: 다시 빌드 %s (%s): %s", label, step.id,
                     "BUILD SUCCESS" if res.ok else f"{res.error_count} error(s)")
            self.ws.journal({"event": "bean_java_build", "label": label, "step": step.id,
                             "target": step.target, "ok": res.ok, "errors": res.error_count, "log": res.log_path})
            if not res.ok:
                return False, results
        return bool(results), results

    def _bean_java_source_dirs(self) -> list[str]:
        """프로젝트 모듈마다 pom이 정한 main 소스 폴더를 반환한다. 질문에 클래스 시그니처를 붙일 때 쓴다.
        폴더는 ``sbmig.fwupgrade.modules.pom_source_dir``가 정한다. 없거나 링크를 거치거나 빌드 밖인 폴더는 뺀다."""
        from sbmig.analyze.pom_parser import find_pom_files
        from sbmig.fwupgrade.modules import pom_source_dir, safe_dir
        out: list[str] = []
        root = Path(self.ws.root)
        for pom in find_pom_files(self.ws):
            d = posixpath.dirname(str(pom))
            rel = posixpath.normpath(posixpath.join(d, pom_source_dir(root, str(pom))))
            if rel in (".", "") or rel.startswith("../") or rel in out:
                continue
            if safe_dir(root, rel) is not None and not self.ws.is_outside_build(rel):
                out.append(rel)
        return out

    def _bean_java(self, report: RunReport, stop_after: Phase | None) -> None:
        """빌드가 통과한 실행에서 이번 실행이 만든 애플리케이션 클래스가 불러오는 XML의 빈 정의를 LLM으로 옮긴다.
        다시 한 빌드가 통과한 XML 파일만 남기고, 아니면 되돌린다. 예외를 던지지 않는다.
        트리를 되돌리지 못한 경우에만 실행이 성공이 아니다(``bean-java-unconfirmed``).

        docs/INTERFACES.md "v2.1z-dv" parts 1, 5 and 6. A reason of `beanjava_step.NO_TRACE` leaves one journal
        event `bean_java` (`status: none`) and nothing else; the other gate reasons are `status: skipped`."""
        from . import beanjava_step as bjs
        try:
            why = self._bean_java_not_for(report, stop_after)
        except Exception as e:  # noqa: BLE001 - 옮기기 때문에 실행 결과가 바뀌지 않게 한다
            log.warning("bean definitions as Java not started: %s", type(e).__name__)
            return
        if why in bjs.NO_TRACE:
            self._port_guarded(lambda: self.ws.journal({"event": "bean_java", "status": "none", "reason": why}))
            return
        t0 = self.clock()
        outcome: Any = None
        try:
            if why:
                outcome = bjs.BeanJavaOutcome(status="skipped", reason=why)
            else:
                with stage("verify"):
                    outcome = bjs.run_bean_java(self, report, self._bean_java_app_classes())
            self._bean_java_record(report, outcome)
        except Exception as e:  # noqa: BLE001 - 옮기기 때문에 실행 결과가 바뀌지 않게 한다
            try:
                log.warning("bean definitions as Java failed: %s", type(e).__name__)
                # 기록하다 실패해도 되돌리지 못한 트리의 판정은 남긴다
                if getattr(outcome, "status", "") == "unconfirmed":
                    self._bean_java_verdict(outcome, report)
            except Exception:  # noqa: BLE001 - 이 처리기는 어떤 경우에도 예외를 던지지 않는다
                self._bean_java_unconfirmed = self._bean_java_unconfirmed or \
                    getattr(outcome, "status", "") == "unconfirmed"
        finally:
            self._timed("bean_java", t0)

    def _bean_java_verdict(self, outcome: Any, report: Any = None) -> None:
        """되돌리지 못한 옮기기를 판정에 남긴다. 플래그와 맨 앞 인수인계 줄을 남기고 실행은 성공이 아니다. 예외를 던지지 않는다."""
        from .beanjava_step import FLAG_UNCONFIRMED, UNCONFIRMED_LINE
        self._bean_java_unconfirmed = True
        head0 = str(getattr(outcome, "head0", "") or "")
        self._port_guarded(lambda: self._flag(FLAG_UNCONFIRMED))

        def line() -> None:
            target = report if report is not None else self.report
            text = UNCONFIRMED_LINE.format(sha=(head0 or "?")[:12])
            if target is not None and text not in target.manual_followups:
                target.manual_followups.insert(0, text)
        self._port_guarded(line)
        self._port_guarded(lambda: log.error("bean definitions as Java: the tree could not be put back to %s; no "
                                             "build confirmed the delivered tree", (head0 or "?")[:12]))

    def _bean_java_record(self, report: RunReport, outcome: Any) -> None:
        """옮기기 결과를 ``report.bean_java``, beanjava/record.json과 summary.json, 플래그, 인수인계 줄, 저널에 남긴다.
        반영했으면 흐름의 기록(업그레이드, 전환, 재구성)을 최종 트리에 맞춘다. 부분마다 따로 남긴다.

        docs/INTERFACES.md "v2.1z-dv" part 6. The verdict and the build results are set before any file is
        written; the hand-over line of an applied step is the last line."""
        from sbmig.core.models import BeanJavaInfo

        from . import beanjava_step as bjs
        if outcome.status == "unconfirmed":
            self._bean_java_verdict(outcome, report)
        applied = outcome.status == "applied"
        if applied:
            def results() -> None:
                if outcome.results:
                    self._verify_results = list(outcome.results)
                    report.final_build = outcome.results[-1]
            self._port_guarded(results)
            self._port_guarded(lambda: self._flag(bjs.FLAG_APPLIED))
            self._port_guarded(lambda: self._bean_java_flows(report, outcome))
            self._port_guarded(lambda: self._bean_java_accounted_files(outcome))
        info = BeanJavaInfo(status=str(outcome.status or ""), reason=str(outcome.reason or ""),
                            commit=str(outcome.commit or "") if applied else "", asks=int(outcome.asks or 0),
                            builds=int(outcome.builds or 0), files=[dict(r) for r in outcome.files or []],
                            counts={str(k): int(v) for k, v in dict(outcome.counts or {}).items()},
                            unresolved=int(outcome.unresolved or 0),
                            unresolved_locations=bjs.unresolved_names(
                                getattr(outcome, "unresolved_locations", None)),
                            unresolved_unnamed=max(0, int(getattr(outcome, "unresolved_unnamed", 0) or 0)))
        report.bean_java = info
        folder = self.ws.run_dir / bjs.RECORD_DIR

        def files() -> None:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / bjs.RECORD_FILE).write_text(info.model_dump_json(indent=2), encoding="utf-8")
            (folder / bjs.SUMMARY_FILE).write_text(json.dumps(
                {"bean_java": {"status": info.status, "reason": info.reason, "counts": dict(info.counts)}},
                ensure_ascii=False, indent=2), encoding="utf-8")
        self._port_guarded(files)
        if applied:
            def line() -> None:
                text = bjs.applied_line(info.files)
                lines = report.manual_followups
                while text in lines:
                    lines.remove(text)
                lines.append(text)
            self._port_guarded(line)
        self._port_guarded(lambda: self.ws.journal({
            "event": "bean_java", "status": info.status, "reason": info.reason, "counts": dict(info.counts),
            "asks": info.asks, "builds": info.builds, "unresolved": info.unresolved,
            "seconds": float(getattr(outcome, "seconds", 0.0) or 0.0), "commit": info.commit}))
        moved = sum(1 for r in info.files if r.get("state") == "moved")
        log.info("XML 빈 정의 옮기기: %s%s (XML 파일 %d개 중 옮김 %d, LLM %d회, 빌드 %d회)", info.status,
                 f" ({info.reason})" if info.reason else "", len(info.files), moved, info.asks, info.builds)

    def _bean_java_accounted_files(self, outcome: Any) -> None:
        """반영한 옮기기가 지운 XML의 원래 파일과 만든 Java 파일을 산출물 비교에 넘긴다.
        원래 파일을 정하지 못한 파일은 넘기지 않고 로그에만 남긴다. 그 파일은 산출물 비교가 전처럼 본다."""
        java = {str(r.get("xml", "")): [str(j) for j in r.get("java") or []]
                for r in list(outcome.files or []) if isinstance(r, dict)}
        unknown: list[str] = []
        for xml, origin in dict(getattr(outcome, "deleted_origins", None) or {}).items():
            if origin:
                have = self._bean_java_accounted.setdefault(origin, [])
                have += [j for j in java.get(xml, []) if j not in have]
            else:
                unknown.append(xml)
        if unknown:
            log.info("XML 빈 정의 옮기기: 지운 XML %d개는 원래 파일을 정하지 못해 산출물 비교가 전처럼 봅니다: %s",
                     len(unknown), ", ".join(unknown[:10]))

    def _bean_java_flows(self, report: RunReport, outcome: Any) -> None:
        """반영한 옮기기 뒤 업그레이드, 전환, 재구성의 기록을 최종 트리에 맞춘다. 흐름마다 따로 고친다."""
        from sbmig.loop import convert as cv
        from sbmig.loop import layout_facts as lf
        from sbmig.loop import upgrade as up
        rows = [r for r in list(outcome.files or []) if isinstance(r, dict)]
        deleted = [str(r.get("xml", "")) for r in rows if r.get("xml_state") == "deleted"]
        moved = {str(r.get("xml", "")): {str(n) for n in r.get("beans_java") or []}
                 for r in rows if r.get("state") == "moved"}
        removed = [str(x) for x in list(outcome.removed_locations or [])]
        u = report.upgrade
        if u is not None:
            self._port_guarded(lambda: up.after_bean_java(u, self.ws, deleted, removed, moved))
        c = report.conversion
        if c is not None and getattr(c, "converted", False):
            def conversion() -> None:
                if cv.after_bean_java(c, removed):
                    (self.ws.run_dir / cv.CONVERT_DIR / "summary.json").write_text(c.model_dump_json(indent=2),
                                                                                   encoding="utf-8")
            self._port_guarded(conversion)
        self._port_guarded(lambda: lf.after_bean_java(list(getattr(self, "_restructure_results", None) or []),
                                                      report.manual_followups, deleted, removed))

    # ------------------------------------------------------------------ 빌드 뒤 버전 정리
    TIDY_CAPTURE_FILE = "depmgmt-final.json"

    def _tidy_not_for(self, report: RunReport, stop_after: Phase | None) -> str:
        """빌드 뒤에 버전 정리(부모 체인이 관리하는 버전을 pom에서 지우는 일)를 할 실행인지 정한다.
        최종 빌드가 통과한 전체 이관이나 프레임워크 업그레이드에서만 한다. 이때 빈 문자열을 반환한다.
        아니면 하지 않는 이유를 짧은 코드로 반환한다.

        Point 1 of docs/INTERFACES.md "v2.1z-cq": flow `full`, not a dry run, a plan of scope `full` (a
        `convert` run is one) or the framework way `upgrade` whose step was applied, no `--stop-after`, not
        aborted, and the run a success with every planned final build passed (`build_succeeded`)."""
        if self._flow != FLOW_FULL:
            return "flow"
        if self._dry_run or "dry-run" in report.flags:
            return "dry-run"
        if self.plan is None:
            return "no-plan"
        if getattr(self.plan, "scope", "full") != "full":
            upgraded = bool(getattr(getattr(report, "upgrade", None), "upgraded", False))
            if not (self._framework_mode == FRAMEWORK_MODE_UPGRADE and upgraded):
                return "reduced"
        if self.abort_reason is not None or _aborted(report.flags):
            return "aborted"
        if not self.build_succeeded(report):
            return "build"
        if stop_after is not None:
            return f"stop_after={stop_after.value}"
        return ""

    def _version_tidy(self, report: RunReport, stop_after: Phase | None) -> None:
        """마지막 빌드가 통과한 실행에서 부모 체인이 관리하는 의존성의 버전 표기를 한 번 더 지운다. 빌드로 확인한다.
        빌드가 깨지면 더 높게 적혀 있던 버전, 더 낮게 적혀 있던 버전 순서로 되돌리고, 그래도 안 되면 전부 되돌린다.
        결과는 ``report.version_tidy``와 저널 ``version_tidy``에 남긴다. 예외를 던지지 않는다.
        되돌리지 못한 pom이 있으면 실행을 성공으로 보지 않는다.

        Rules (docs/INTERFACES.md "v2.1z-cq"): `layout.final_version_tidy` off, or a run `_tidy_not_for` names,
        writes no record. A stop request or a used-up time budget before anything is applied -> `skipped`
        (`stopped` / `time-budget`); the managed versions come from ONE effective-pom capture of the final tree
        (`logs/effective-depmgmt-final.json`), none -> `skipped` `no-capture`. The plan and the pom edits are
        `sbmig.restructure.version_tidy`'s. Every row is applied and committed as `TIDY_COMMIT` and every planned
        final build runs again with the verify step's command and targets (`_verify_builder`): passes ->
        `applied`. Fails -> the poms are put back byte for byte and the rows without `newer` / `unknown` are
        applied again (`TIDY_PARTIAL_COMMIT`), build 2; fails -> the same without `older` too
        (`TIDY_OLDER_COMMIT`), build 3; a pass -> `partial` (`kept` = what was put back). A step that would leave
        the same rows, or none, is not built. Fails -> everything put back (`TIDY_REVERT_COMMIT`, no further
        build) -> `reverted`. At most three rebuilds. A stop request or the budget between the builds puts back
        what no build confirmed (`reverted` with that reason). A tidy build never reaches the error list, the
        fix loop or the KB; it is logged and journalled (`version_tidy_build`, one line per service build). One
        build = one ROUND of every planned final build in the verify phase's order (an MSA run builds each
        service; a round stops at its first failing build); `builds` counts rounds. The managed versions of a
        run whose final builds have their own targets are captured per target (`_tidy_capture`). A confirming
        build replaces the verify results (the delivered tree's build); a failed one leaves them as they were.
        Before the capture `has_tidy_candidates` (poms only) may answer `nothing` without Maven; a stop request
        or the budget is checked again after the capture. Every putting back writes atomically and is verified
        byte for byte; a pom that cannot be put back -> `unconfirmed`, flag `version-tidy-unconfirmed`,
        `UNCONFIRMED_LINE`, and the run is not a success (the one case where the tidy changes the verdict).
        `commit` = the LAST commit the tidy made (after `reverted`: the put-back commit, whose tree is the last
        passed build's); "" when the tidy committed nothing."""
        try:
            mode = str(getattr(self.cfg.layout, "final_version_tidy", "off") or "off")
        except Exception:  # noqa: BLE001 - 설정을 읽지 못하면 하지 않는다
            return
        if mode not in ("any", "gte"):
            return
        why_not = self._tidy_not_for(report, stop_after)
        if why_not:
            if why_not.startswith("stop_after="):
                # 운영자가 단계를 멈추게 한 실행은 정리하지 않는다. 기록은 남기지 않고 저널 한 줄만 남긴다
                self.ws.journal({"event": "version_tidy", "ran": False, "why": why_not})
            return
        from sbmig.core.models import VersionTidy
        tidy = VersionTidy(state="skipped", mode=mode)
        self._tidy_state: tuple[dict[str, bytes] | None, str, bool] = (None, "", False)
        self._tidy_rows: list[Any] = []
        self._tidy_measured, self._tidy_corrected = "", 0
        t0 = self.clock()
        try:
            with stage("verify"):
                self._version_tidy_run(report, tidy, mode)
        except _TidyUnconfirmed as u:
            self._tidy_unconfirm(report, tidy, u.bad, u.why)
        except Exception as e:  # noqa: BLE001 - 정리 때문에 실행 결과가 바뀌지 않게 한다
            log.warning("version tidy failed: %s: %s", type(e).__name__, e)
            why = f"error: {type(e).__name__}: {e}"[:300]
            snap, base, confirmed = self._tidy_state
            if not confirmed:
                try:
                    if snap is not None:
                        self._tidy_put_back(tidy, snap, base, TIDY_REVERT_COMMIT, why)
                    tidy.kept = list(tidy.removed) + [k for k in tidy.kept if k not in tidy.removed]
                    tidy.removed = []
                    tidy.state = "reverted" if tidy.builds else "skipped"
                    tidy.why = why
                except _TidyUnconfirmed as u:
                    self._tidy_unconfirm(report, tidy, u.bad, why)
                except Exception as e2:  # noqa: BLE001 - 되돌리지 못한 사실은 기록에 남긴다
                    log.error("version tidy: the poms could not be put back: %s: %s", type(e2).__name__, e2)
                    self._tidy_unconfirm(report, tidy, sorted(snap or {}), why)
        finally:
            self._timed("version_tidy", t0)
        with stage("verify"):
            if tidy.state in ("applied", "partial") and tidy.removed:
                self._tidy_measure(tidy)
            self._tidy_record(report, tidy)

    def _version_tidy_run(self, report: RunReport, tidy: Any, mode: str) -> None:
        """버전 정리의 본체. ``tidy``를 채운다. 예외는 호출한 쪽이 받아 되돌린다."""
        if self._tidy_stop_reason():
            tidy.why = self._tidy_stop_reason()
            return
        vt = importlib.import_module("sbmig.restructure.version_tidy")
        scan = getattr(vt, "has_tidy_candidates", None)
        # 지울 후보가 pom에 하나도 없으면 Maven 캡처를 하지 않는다
        if callable(scan) and not scan(self.ws, self.cfg, mode=mode):
            tidy.state = "nothing"
            return
        data = self._tidy_capture()
        if data is None:
            tidy.why = "no-capture"
            return
        if self._tidy_stop_reason():
            # 캡처하는 동안 들어온 멈춤 요청이나 다 쓴 시간 예산
            tidy.why = self._tidy_stop_reason()
            return
        plan = vt.plan_version_tidy(self.ws, self.cfg, data, mode=mode)
        notes = [str(n) for n in list(getattr(plan, "notes", None) or [])][:50]
        for n in notes:
            log.info("version tidy: %s", n)
        if notes:
            self.ws.journal({"event": "version_tidy_notes", "notes": notes})
        if getattr(plan, "skipped", ""):
            tidy.why = str(plan.skipped)
            return
        rows = list(plan.rows_of(TIDY_ALL))
        self._tidy_rows = rows
        if not rows:
            tidy.state = "nothing"
            return
        # 지우기 전의 pom 바이트를 받아 둔다. 되돌릴 때 이 바이트를 그대로 쓴다
        base = self.ws.head()
        snap = {rel: (self.ws.root / rel).read_bytes() for rel in self.ws.pom_files()
                if (self.ws.root / rel).is_file()}
        self._tidy_state = (snap, base, False)
        tidy.removed = rows
        changed = vt.apply_version_tidy(self.ws, plan, relations=TIDY_ALL)
        if not changed:
            self._tidy_put_back(tidy, snap, base, "", "nothing")
            tidy.removed = []
            tidy.state = "nothing"
            return
        self._tidy_commit(tidy, TIDY_COMMIT, self._tidy_paths(snap, base, changed))
        log.info("version tidy: %d version(s) removed → rebuilding", len(rows))
        ok, results = self._tidy_build(tidy)
        if ok:
            self._tidy_confirm(report, results)
            tidy.state = "applied"
            return
        # 깨지면 더 높게 적혀 있던 것부터, 그다음 더 낮게 적혀 있던 것을 되돌린다. 남는 것이 같으면 빌드하지 않는다
        last = rows
        for keep, message in ((TIDY_FIRST_BACK, TIDY_PARTIAL_COMMIT), (TIDY_SECOND_BACK, TIDY_OLDER_COMMIT)):
            left = [r for r in rows if r.relation not in keep]
            if len(left) == len(last):
                continue
            if not left:
                break
            stop = self._tidy_stop_reason()
            if stop:
                self._tidy_revert(snap, base, tidy, stop)
                return
            self._tidy_put_back(tidy, snap, base, "", "build-failed")
            relations = tuple(r for r in TIDY_ALL if r not in keep)
            again = vt.apply_version_tidy(self.ws, plan, relations=relations)
            tidy.removed = left
            tidy.kept = [r for r in rows if r.relation in keep]
            # 다시 지운 pom 말고는 받아 둔 바이트와 같아야 한다
            self._tidy_check(snap, skip=set(again), why="build-failed")
            self._tidy_commit(tidy, message, self._tidy_paths(snap, base, changed))
            last = left
            log.info("version tidy: the build failed; %d version(s) put back → rebuilding", len(tidy.kept))
            ok, results = self._tidy_build(tidy)
            if ok:
                self._tidy_confirm(report, results)
                tidy.state, tidy.why = "partial", "build-failed"
                return
        self._tidy_revert(snap, base, tidy, "build-failed")

    def _tidy_measure(self, tidy: Any) -> None:
        """확인 빌드가 통과한 트리의 관리 버전을 다시 캡처해 지운 행의 ``managed``와 ``relation``을 실제 값으로 고친다.
        캡처하지 못하거나 멈춤 요청, 시간 예산 때문에 하지 못하면 계획한 값을 그대로 둔다. 예외를 던지지 않는다.

        Same capture as before the tidy (`_tidy_capture`, per target for MSA). `dependency` row: the module's
        effective management for the g:a (else its resolved direct version); `management` row: the version the
        module resolves (direct, else managed); `property` rows keep the planner's values. `relation` is
        recomputed from the written and the measured version. A measured value that differs from the planner's
        is logged and counted (`VersionTidy.corrected`). `kept` rows keep the planner's values.
        `VersionTidy.measured`: `measured`, or `planned` when no second capture could be read. Contract: docs/INTERFACES.md "v2.1z-cq"."""
        self._tidy_measured, self._tidy_corrected = "planned", 0
        try:
            stop = self._tidy_stop_reason()
            if stop:
                log.info("version tidy: the managed versions were not measured (%s); the rows show the planned ones",
                         stop)
                return
            data = self._tidy_capture()
            if not isinstance(data, dict) or not data.get("by_module"):
                log.warning("version tidy: the final tree could not be captured again; the rows show the planned "
                            "managed versions")
                return
            by_module: dict[str, Any] = data.get("by_module") or {}
            vt = importlib.import_module("sbmig.restructure.version_tidy")
            rel_of = getattr(vt, "relation_of", None)
            modules: dict[str, Any] = {}
            for row in tidy.removed:
                if row.kind not in ("dependency", "management"):
                    continue
                if row.pom not in modules:
                    modules[row.pom] = _module_entry(self.ws.root / row.pom, by_module)
                mod = modules[row.pom]
                if not isinstance(mod, dict):
                    continue
                managed, direct = dict(mod.get("managed") or {}), dict(mod.get("direct") or {})
                now = (managed.get(row.key) or direct.get(row.key)) if row.kind == "dependency" \
                    else (direct.get(row.key) or managed.get(row.key))
                if not now:
                    continue
                relation = rel_of(now, row.version) if callable(rel_of) else _relation(now, row.version)
                if now != row.managed or relation != row.relation:
                    self._tidy_corrected += 1
                    log.info("version tidy: %s %s in %s now uses %s (planned %s, %s -> %s)", row.kind, row.key,
                             row.pom, now, row.managed or "?", row.relation, relation)
                    row.managed, row.relation = now, relation
            self._tidy_measured = "measured"
        except Exception as e:  # noqa: BLE001 - 측정하지 못하면 계획한 값을 보여 줄 뿐이다
            log.warning("version tidy: measuring the managed versions failed: %s: %s", type(e).__name__, e)
        finally:
            tidy.measured, tidy.corrected = self._tidy_measured, self._tidy_corrected

    def _tidy_commit(self, tidy: Any, message: str, paths: list[str]) -> str:
        """정리가 바꾼 pom을 커밋한다. 새 커밋이 생기면 ``tidy.commit``을 그 커밋으로 바꾼다."""
        before = self.ws.head()
        sha = self.ws.commit(message, paths=paths)
        if sha and sha != before:
            tidy.commit = sha
        return sha

    def _tidy_check(self, snap: dict[str, bytes], *, skip: set[str] = frozenset(), why: str) -> None:
        """받아 둔 pom 바이트와 지금 파일이 같은지 확인한다. ``skip``의 pom은 보지 않는다.
        다르거나 읽을 수 없는 pom이 있으면 ``_TidyUnconfirmed``를 던진다."""
        bad: list[str] = []
        for rel, data in snap.items():
            if rel in skip:
                continue
            try:
                if (self.ws.root / rel).read_bytes() != data:
                    bad.append(rel)
            except OSError:
                bad.append(rel)
        if bad:
            raise _TidyUnconfirmed(sorted(bad), why)

    def _tidy_targets(self) -> list[str]:
        """최종 빌드가 서비스 폴더마다 따로 실행되면 그 폴더를 실행 순서대로 반환한다.
        버전 정리가 관리 버전을 어느 폴더에서 캡처할지 정할 때 쓴다. 빈 목록이면 루트에서 한 번만 캡처한다."""
        out: list[str] = []
        for st in self._verify_steps():
            t = (st.target or "").strip().strip("/")
            if t and t != "." and t not in out:
                out.append(t)
        return out

    def _tidy_capture(self) -> Optional[dict]:
        """최종 트리의 effective dependencyManagement를 최종 빌드 대상마다 캡처해 하나로 합쳐 반환한다.
        대상이 모두 루트면 루트에서 한 번 캡처한다. 하나도 캡처하지 못하면 None이다.
        캡처하지 못한 서비스는 정리하지 않고 저널과 로그에 이름을 남긴다.

        Per target (MSA: one verify step per service): a target the root reactor lists is captured from the
        root with `-pl <target>`; any other target from its own folder (`_TargetWorkspace`). The merge keeps
        every capture's `by_module` (first capture wins a key) and leaves `managed` / `direct` / `properties`
        EMPTY, because services may manage different versions: `sbmig.restructure.version_tidy` judges every pom
        through its own `by_module` entry and leaves a pom without one untouched. Journal
        `version_tidy_capture` {target, ok}. Contract: docs/INTERFACES.md "v2.1z-cq"."""
        targets = self._tidy_targets()
        if not targets:
            return self._capture_effective_named(self.TIDY_CAPTURE_FILE, "effective_depmgmt_final", fresh=True)
        from .fixloop import build_target_args
        merged: dict[str, Any] = {"managed": {}, "direct": {}, "plugins": {}, "properties": {}, "parent": None,
                                  "modules": [], "by_module": {}}
        got = 0
        for t in targets:
            safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in t)
            name = f"depmgmt-final-{safe}.json"
            module, _extra = build_target_args(self.profile, t)
            data = self._capture_target(t, name, at_root=module is None)
            ok = isinstance(data, dict) and bool(data.get("by_module"))
            self.ws.journal({"event": "version_tidy_capture", "target": t, "ok": ok})
            if not ok:
                log.warning("version tidy: the effective pom of %s could not be captured; its poms are left as they "
                            "are", t)
                continue
            got += 1
            for k, v in (data.get("by_module") or {}).items():
                merged["by_module"].setdefault(k, v)
            merged["modules"] += [m for m in (data.get("modules") or []) if m not in merged["modules"]]
        return merged if got else None

    def _capture_target(self, target: str, name: str, *, at_root: bool) -> Optional[dict]:
        """빌드 대상 하나의 effective dependencyManagement를 캡처해 반환한다. 실패하면 None이다. 예외를 던지지 않는다."""
        fn = self._effective_capture
        if fn is None:
            if not self._real_maven:
                self.ws.journal({"event": "effective_depmgmt_final", "target": target, "skipped": "custom build runner"})
                return None
            try:
                fn = lazy_attr("sbmig.build.effective", "capture_effective_depmgmt", "G1 (build)")
            except MissingComponentError as e:
                self.ws.journal({"event": "effective_depmgmt_final", "target": target, "skipped": str(e)})
                return None
        try:
            load = lazy_attr("sbmig.build.effective", "load_effective", "G1 (build)")
            (logs_dir(self.ws) / f"effective-{name}").unlink(missing_ok=True)
            if at_root:
                path = fn(self.ws, self.cfg, module=target, name=name)
            else:
                if not (self.ws.root / target / "pom.xml").is_file():
                    return None
                path = fn(_TargetWorkspace(self.ws, target), self.cfg, name=name)
            data = load(self.ws, name=name) if path is not None else None
        except Exception as e:  # noqa: BLE001 - 캡처하지 못한 서비스는 정리하지 않을 뿐이다
            log.warning("effective dependencyManagement capture of %s failed: %s: %s", target, type(e).__name__, e)
            self.ws.journal({"event": "effective_depmgmt_final", "target": target, "ok": False,
                             "error": f"{type(e).__name__}: {e}"[:300]})
            return None
        self.ws.journal({"event": "effective_depmgmt_final", "target": target, "ok": bool(data),
                         "path": str(path) if path else None})
        return data or None

    def _tidy_stop_reason(self) -> str:
        """빌드가 통과한 뒤의 추가 작업(버전 정리, 라이브러리 마무리, 옮겨 쓰기)을 여기서 멈춰야 하는지 확인한다.
        사용자가 멈추라고 했거나 그 요청이 있는지 확인하지 못하면 ``stopped``를 반환한다.
        실행 시간 예산을 넘었으면 ``time-budget``을 반환한다.
        빈 문자열이면 계속해도 된다."""
        fn = getattr(self.ws, "stop_requested", None)
        try:
            if callable(fn) and fn():
                return "stopped"
        except Exception:  # noqa: BLE001 - 확인하지 못하면 멈춘 것으로 본다
            return "stopped"
        return "time-budget" if self.budget.time_exceeded() else ""

    def _tidy_build(self, tidy: Any) -> tuple[bool, list[BuildResult]]:
        """계획한 최종 빌드를 검증 단계와 같은 명령과 대상으로 다시 실행한다. 모두 통과하면 (True, 결과)다.
        결과는 오류 목록, 수정 루프, KB에 넣지 않는다. 로그와 저널에만 남긴다."""
        tidy.builds += 1
        n = tidy.builds
        results: list[BuildResult] = []
        for step in self._verify_steps():
            goal, _flags, build = self._verify_builder(step, label=f"tidy{n}")
            res = build()
            results.append(res)
            line = f"mvn {goal}: BUILD SUCCESS" if res.ok else f"mvn {goal}: {res.error_count} error(s)"
            log.info("version tidy: rebuild %d (%s): %s", n, step.id, line)
            self.ws.journal({"event": "version_tidy_build", "build": n, "step": step.id, "target": step.target,
                             "ok": res.ok, "errors": res.error_count, "log": res.log_path})
            if not res.ok:
                return False, results
        return bool(results), results

    def _tidy_confirm(self, report: RunReport, results: list[BuildResult]) -> None:
        """버전 정리 뒤의 빌드가 통과했으면 그 결과를 실행의 최종 빌드로 바꾼다.
        정리로 pom이 달라졌으므로, 보고서는 정리한 프로젝트를 빌드한 결과를 보여 줘야 한다."""
        snap, base, _ = self._tidy_state
        self._tidy_state = (snap, base, True)
        self._verify_results = list(results)
        report.final_build = results[-1]

    def _tidy_revert(self, snap: dict[str, bytes], base: str, tidy: Any, why: str) -> None:
        """정리한 것을 모두 되돌리고 ``reverted``로 기록한다. 더 빌드하지 않는다."""
        self._tidy_put_back(tidy, snap, base, TIDY_REVERT_COMMIT, why)
        tidy.kept = list(tidy.removed) + [k for k in tidy.kept if k not in tidy.removed]
        tidy.removed = []
        tidy.state, tidy.why = "reverted", why
        log.info("version tidy: every version put back (%s); the last passed build stands", why)

    def _tidy_paths(self, snap: dict[str, bytes], base: str, changed: list[str]) -> list[str]:
        """정리가 건드린 경로를 반환한다. 받아 둔 pom 가운데 바뀐 것과 정리가 알린 경로다."""
        paths = set(changed)
        for rel, data in snap.items():
            p = self.ws.root / rel
            if not p.is_file() or p.read_bytes() != data:
                paths.add(rel)
        return sorted(paths)

    def _tidy_put_back(self, tidy: Any, snap: dict[str, bytes], base: str, message: str, why: str) -> None:
        """받아 둔 pom 바이트를 그대로 되돌리고 확인한다. ``message``가 있으면 커밋한다.
        되돌리지 못한 pom이 있으면 디스크의 상태를 커밋한 뒤 ``_TidyUnconfirmed``를 던진다.

        Every pom goes back through a temporary file and an atomic replace (`_write_atomic`: a read-only pom
        is replaced too). Paths changed since `base` that are not in the snapshot are taken from `base` (or
        removed when `base` has none). Then every pom's bytes are compared with the snapshot (`_tidy_check`)."""
        touched = set(snap)
        for rel, data in snap.items():
            p = self.ws.root / rel
            try:
                if not p.is_file() or p.read_bytes() != data:
                    _write_atomic(p, data)
            except OSError as e:
                log.error("version tidy: %s could not be put back: %s", rel, e)
        try:
            extra = [f for f in self.ws.changed_files_since(base) if f not in snap] if base else []
        except Exception:  # noqa: BLE001 - git을 읽지 못하면 받아 둔 pom만 되돌린다
            extra = []
        for rel in extra:
            p = self.ws.root / rel
            try:
                cp = self.ws._git_bytes("show", f"{base}:{rel}", check=False)
                if cp.returncode == 0:
                    _write_atomic(p, cp.stdout)
                elif p.is_file() and not self.ws.is_build_output(rel):
                    p.unlink()
            except OSError as e:
                log.error("version tidy: %s could not be put back: %s", rel, e)
            touched.add(rel)
        try:
            self._tidy_check(snap, why=why)
        except _TidyUnconfirmed:
            # 되돌리지 못한 상태도 커밋해서 이력이 결과 트리를 말하게 한다
            try:
                self._tidy_commit(tidy, message or TIDY_REVERT_COMMIT, sorted(touched))
            except Exception as e:  # noqa: BLE001 - 커밋하지 못해도 기록은 남긴다
                log.error("version tidy: the tree could not be committed: %s", e)
            raise
        if message:
            self._tidy_commit(tidy, message, sorted(touched))

    def _tidy_unconfirm(self, report: RunReport, tidy: Any, bad: list[str], why: str) -> None:
        """되돌리지 못한 pom이 있는 정리를 ``unconfirmed``로 기록한다. 실행은 성공이 아니다.
        플래그 ``version-tidy-unconfirmed``와 그 pom을 말하는 인수인계 줄을 남긴다.

        `removed` = the rows the failed tree had removed in the poms that stayed that way, `kept` = the other
        planned rows. `report.success` and `report.build_passed` become false through `build_succeeded` /
        `final_builds_passed` (`_tidy_unconfirmed`): no build confirmed the delivered tree."""
        bad = sorted(bad)
        at_fail = list(tidy.removed)
        tidy.removed = [r for r in at_fail if r.pom in bad]
        planned = list(self._tidy_rows) or at_fail + list(tidy.kept)
        tidy.kept = [r for r in planned if r not in tidy.removed]
        tidy.state, tidy.why = "unconfirmed", why
        self._tidy_unconfirmed = True
        self._flag(FLAG_TIDY_UNCONFIRMED)
        _snap, base, _ = self._tidy_state
        line = UNCONFIRMED_LINE.format(poms=", ".join(bad), them="it" if len(bad) == 1 else "them",
                                       sha=(base or "?")[:12])
        if line not in report.manual_followups:
            report.manual_followups.append(line)
        log.error("version tidy: %s could not be put back; no build confirmed the delivered tree", ", ".join(bad))

    def _tidy_record(self, report: RunReport, tidy: Any) -> None:
        """정리 결과를 보고서, 저널, 로그 한 줄에 남긴다. 업그레이드 기록도 결과에 맞춘다."""
        report.version_tidy = tidy
        if tidy.removed and getattr(getattr(report, "upgrade", None), "upgraded", False):
            try:
                from sbmig.loop import upgrade as up
                up.drop_tidied_pins(report.upgrade, self.ws, list(tidy.removed))
            except Exception as e:  # noqa: BLE001 - 업그레이드 기록 때문에 실행이 실패하지 않게 한다
                log.warning("framework upgrade record not matched to the version tidy: %s: %s", type(e).__name__, e)
        def counts(rows: list) -> dict[str, int]:
            out: dict[str, int] = {}
            for r in rows:
                out[r.relation or "unknown"] = out.get(r.relation or "unknown", 0) + 1
            return out
        self.ws.journal({"event": "version_tidy", "state": tidy.state, "why": tidy.why, "mode": tidy.mode,
                         "removed": len(tidy.removed), "kept": len(tidy.kept), "removed_by": counts(tidy.removed),
                         "kept_by": counts(tidy.kept), "builds": tidy.builds, "commit": tidy.commit,
                         "measured": tidy.measured, "corrected": tidy.corrected})
        log.info("빌드 뒤 버전 정리: %s%s, 지움 %d, 되돌림 %d, 추가 빌드 %d", tidy.state,
                 f" ({tidy.why})" if tidy.why else "", len(tidy.removed), len(tidy.kept), tidy.builds)

    # ------------------------------------------------------------------ 취약점 조치만 하는 실행
    def step_remediation(self, report: RunReport) -> dict:
        """``remediation`` 실행 방식의 취약점 조치 단계를 실행하고 요약 dict를 반환한다.
        업로드한 ZIP으로 ``chain.run_only``를 호출한다. 요약은 ``report.remediation``에 넣는다.
        상태가 ``SUCCEEDED``면 ``report.success``를 True로 한다.
        조치 준비가 안 됐으면 플래그 ``remediation:not-ready``와 빠진 설정 이름을 남긴다. 그리고 중단한다(exit 3).

        The missing names never carry their values."""
        with stage("remediation"):
            from sbmig.remediations import chain
            t0 = self.clock()
            targets, left_out = self._remediation_scope()
            try:
                rs = chain.run_only(self.ws.run_dir, self._remediation_source(), self.cfg, run_id=self.ws.run_id,
                                    journal=self.ws.journal, stop=self._remediation_stop,
                                    components=self._remediation_components, build_targets=targets,
                                    **({"left_out": left_out} if left_out else {}))
            except chain.RemediationNotReady as e:
                self._flag("remediation:not-ready")
                report.remediation = chain.summary(None, self.ws.run_dir,
                                                   skipped={"reason": "not_ready", "missing": list(e.missing)})
                self._abort(report, "vulnerability remediation not started (not ready): " + "; ".join(e.missing))
                return dict(report.remediation)
            finally:
                report.timings_s["remediation"] = round(self.clock() - t0, 3)
            report.remediation = chain.summary(rs, self.ws.run_dir)
            report.success = rs.status == "SUCCEEDED"
            return dict(report.remediation)

    def _web_project_name(self) -> Optional[str]:
        """웹에서 올릴 때 입력한 프로젝트명을 반환한다. 보고서 제목에만 쓴다.
        CLI로 직접 실행했거나 읽지 못하면 None을 반환한다.

        `sbmig.web.contract.display_project`: `control/request.json` in Job modes, the journal's `web_run`
        line in-process, else the project part of a web run id."""
        try:
            from sbmig.web.contract import display_project
            run_dir = getattr(self.ws, "run_dir", None)
            return display_project(run_dir, self.ws.run_id) if run_dir is not None else None
        except Exception:  # noqa: BLE001 - 표시 이름 때문에 실행이 실패하지 않게 한다
            log.debug("entered project name not read", exc_info=True)
            return None

    def _remediation_stop(self) -> bool:
        """취약점 조치 중에 ``stop.request``가 있으면 True를 반환한다. 확인할 수 없으면 멈춤 요청이 없는 것으로 본다."""
        fn = getattr(self.ws, "stop_requested", None)
        try:
            return bool(fn()) if callable(fn) else False
        except OSError:
            return False

    def _remediation_source(self) -> Any:
        """취약점 조치에 넘길 원본을 반환한다. 업로드한 ZIP을 그대로 쓴다.
        생성자에 ``source``가 없으면 저널의 ``intake`` 줄에 기록된 경로를 쓴다.
        ZIP이 아니거나 찾을 수 없으면 프로젝트 폴더를 쓴다. 이 실행 방식은 프로젝트를 바꾸지 않으니 원본과 같다."""
        import zipfile
        from pathlib import Path
        src = self._source
        if src is None:
            try:
                with open(self.ws.journal_path, encoding="utf-8") as fh:
                    for line in fh:
                        try:
                            ev = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(ev, dict) and ev.get("event") == "intake" and ev.get("source"):
                            src = ev["source"]
                            break
            except (OSError, AttributeError, TypeError):
                src = None
        if src is not None:
            p = Path(src)
            try:
                if p.is_file() and zipfile.is_zipfile(p):
                    return p
            except OSError:
                pass
        return self.ws.root

    def _remediation_targets(self) -> list[str]:
        """취약점 조치가 빌드할 폴더 목록을 프로젝트 루트 기준으로 반환한다. ``_remediation_scope``의 첫 값이다."""
        return self._remediation_scope()[0]

    def _remediation_scope(self) -> tuple[list[str], list[str]]:
        """취약점 조치가 빌드할 폴더 목록과 이관처럼 빼고 빌드할 pom 목록을 반환한다. 둘 다 프로젝트 루트 기준이다.
        루트 pom.xml이 있으면 루트에서 한 번 빌드하니 둘 다 빈 목록이다.
        없으면 이관이 만들 루트 pom의 계획을 따른다. 계획이 나열하는 폴더를 빌드하고, 계획이 뺀 pom은 건드리지 않는다.
        계획이 없으면 어떤 ``<modules>``에도 들어 있지 않은 pom의 폴더를 빌드한다.

        Contract v2.1z-el rule 1: with no `pom.xml` at the top, `aggregator.plan_aggregator` decides; its `modules`
        are the targets and its `pom_only` + `excluded` poms are left out (sorted). No plan (separate services):
        the folder of every pom no `<modules>` lists, nothing left out. Any error: today's rule; an error there
        too: `([], [])`. Stray copies are already excluded by `parse_poms`. Read-only. docs/INTERFACES.md "v2.1z-em": the folders
        of `plan.profile_skipped` are targets too, after `plan.modules` (each builds in its own folder)."""
        try:
            if (self.ws.root / "pom.xml").is_file():
                return [], []
        except Exception as e:  # noqa: BLE001 - 실패하면 취약점 조치가 루트에서 빌드한다
            log.debug("remediation build targets not derived: %s: %s", type(e).__name__, e)
            return [], []
        try:
            from sbmig.analyze.aggregator import plan_aggregator
            plan = plan_aggregator(self.ws)
            if plan is not None and plan.modules:
                targets = [posixpath.normpath(m) for m in plan.modules]
                # 좌표가 같아 루트에 넣지 않은 pom도 제 폴더에서 빌드하면 겹치지 않는다
                targets += [d for d in (posixpath.normpath(posixpath.dirname(p) or ".") for p, _ in plan.profile_skipped)
                            if d not in targets]
                left_out = sorted({posixpath.normpath(p) for p in [*plan.pom_only, *plan.excluded]})
                return targets, left_out
        except Exception as e:  # noqa: BLE001 - 계획을 얻지 못하면 예전 규칙으로 정한다
            log.debug("remediation build targets: no aggregator plan: %s: %s", type(e).__name__, e)
        return self._remediation_unlisted(), []

    def _remediation_unlisted(self) -> list[str]:
        """루트 pom이 없는 프로젝트에서 취약점 조치가 따로 빌드할 폴더를 정한다. 다른 pom의 모듈이 아닌 pom의 폴더다.
        루트를 묶는 계획을 얻지 못했을 때 쓴다. 그런 pom이 없거나 읽지 못하면 빈 목록이고, 취약점 조치는 루트에서 빌드한다."""
        try:
            from sbmig.analyze.pom_parser import parse_poms
            poms, _ = parse_poms(self.ws)
            referenced: set[str] = set()
            for p in poms:
                base = posixpath.dirname(p.path) or "."
                for m in p.modules:
                    t = posixpath.normpath(posixpath.join(base, m))
                    referenced.add(posixpath.normpath(t if t.endswith(".xml") else posixpath.join(t, "pom.xml")))
            roots = sorted((p.path for p in poms if p.path not in referenced), key=lambda x: (x.count("/"), x))
            return [posixpath.dirname(r) or "." for r in roots]
        except Exception as e:  # noqa: BLE001 - 실패하면 취약점 조치가 루트에서 빌드한다

            log.debug("remediation build targets not derived: %s: %s", type(e).__name__, e)
            return []

    def _finalize_remediation(self, report: RunReport) -> None:
        """``remediation`` 실행 방식의 마무리를 한다. 조치가 ``SUCCEEDED``이고 중단되지 않았으면 성공이다.
        infra 플래그, 출력 경로, 짧은 보고서를 남긴다.
        오류 목록, KB 기록, changes.patch, result.zip은 만들지 않는다.
        조치 결과 파일은 ``remediation/`` 아래에 있다."""
        report.finished_at = utcnow()
        rem = report.remediation if isinstance(report.remediation, dict) else {}
        report.success = rem.get("status") == "SUCCEEDED" and not _aborted(report.flags)
        try:
            self._infra_flags(report)
        except Exception as e:  # noqa: BLE001 - 보고서는 반드시 남긴다
            log.debug("infra flags not computed: %s", e)
        out = report.outputs
        out["run_dir"] = str(self.ws.run_dir)
        out["project_dir"] = str(self.ws.root)
        out["journal"] = str(self.ws.journal_path)
        out["logs"] = str(self.ws.logs_dir)
        if "md" in self.cfg.report.formats:
            out["report_md"] = str(self.ws.run_dir / "report.md")
        if "json" in self.cfg.report.formats:
            out["report_json"] = str(self.ws.run_dir / "report.json")
        for key, rel in (rem.get("files") or {}).items():
            out[f"remediation_{key}"] = str(self.ws.run_dir / rel)
        writer = self._report_writer
        if writer is None:
            from sbmig.report import write_report
            writer = lambda r, w: write_report(r, w, cfg=self.cfg)      # noqa: E731 - 설정의 report.language를 쓴다
        try:
            paths = writer(report, self.ws) or {}
            out.update({k: v for k, v in paths.items()})
        except Exception as e:
            log.exception("report writing failed")
            report.flags.append(f"report-failed: {e}")
        self.ws.journal({"event": "report", "success": report.success, "flags": report.flags, "flow": report.flow,
                         "remediation": rem.get("status"), "outputs": out})

    def _resolve_locator(self) -> Any:
        if self._locator is not None:
            return self._locator or None
        return default_locator() if self._real_maven else None

    # ------------------------------------------------------------------ 라이브러리 권고(분석, 계획 쪽)
    def _evaluate_advisories(self, profile) -> list:
        """이 프로젝트가 쓰는 EOL 라이브러리의 권고를 찾는다. springfox, hystrix, sleuth 같은 라이브러리다.
        차단하지는 않는다. 스크립트 프롬프트의 힌트와 보고서 인수인계에만 쓴다. 예외를 던지지 않는다.

        Source `knowledge/libraries/advisories.yml`; an unavailable advisory package means no findings. The
        finalize side (outcome, handover, follow-ups) lives in `_finalize`."""
        adv_cfg = getattr(self.cfg, "advisories", None)
        if adv_cfg is None or not adv_cfg.enabled:
            return []
        try:
            from sbmig.advisory import evaluate_advisories
            findings = list(evaluate_advisories(profile, self.cfg) or [])
        except Exception as e:
            log.warning("library advisories unavailable: %s", e)
            self.ws.journal({"event": "advisories", "error": f"{type(e).__name__}: {e}"})
            return []
        findings = self._framework_kept_out(profile, findings)
        self._fill_asis_keys(findings)
        self.ws.journal({"event": "advisories",
                         "findings": [{"id": f.advisory_id, "library": f.library, "status": f.status,
                                       "policy": f.policy, "version": f.detected_version} for f in findings]})
        return findings

    def _framework_kept_out(self, profile, findings: list) -> list:
        """프레임워크 실행이면 프레임워크가 쓰는 라이브러리(``framework.runs_on``)의 권고를 뺀 목록을 반환한다.
        뺀 권고는 저널 ``framework_libraries_kept``에 남긴다. 예외를 던지지 않는다.

        Those libraries get one hand-over line at the end instead (`_framework_library_lines`). Contract
        docs/INTERFACES.md "v2.1z-eb"."""
        try:
            from sbmig.analyze.framework_libs import split_findings
            shown, kept = split_findings(findings, profile, self.cfg)
        except Exception as e:  # noqa: BLE001 - 권고는 그대로 둔다
            log.warning("framework libraries not checked: %s: %s", type(e).__name__, e)
            return findings
        if kept:
            self.ws.journal({"event": "framework_libraries_kept", "findings": [f.advisory_id for f in kept]})
        return shown

    def _framework_library_lines(self, report: RunReport) -> None:
        """프레임워크 실행이면 프레임워크가 쓰는 라이브러리를 그대로 둔다는 인수인계 줄을 최종 트리에서 만들어 넣는다.
        프로젝트가 Spring에서 없어진 연결 클래스를 쓰면 그 파일도 넣는다. 거절한 실행은 프레임워크 실행이 아니다.
        업그레이드가 중간에 멈춘 실행은 모든 파일을 확인하지 못한 것으로 본다. 예외를 던지지 않는다."""
        if self.profile is None or "framework-version-unsupported" in (report.flags or []):
            return
        try:
            from sbmig.analyze.framework_libs import UPGRADE_STOPPED, framework_lines
            from sbmig.loop.upgrade import FLAG_FAILED
            stopped = UPGRADE_STOPPED if FLAG_FAILED in (report.flags or []) else ""
            lines, records = framework_lines(self.ws, self.profile, self.cfg, incomplete=stopped)
        except Exception as e:  # noqa: BLE001 - 보고서는 이 줄 없이도 쓴다
            log.warning("framework library lines skipped: %s: %s", type(e).__name__, e)
            return
        if records:
            self.ws.journal({"event": "framework_libraries", "libraries": records})
        report.manual_followups += [x for x in lines if x not in report.manual_followups]

    def _fill_asis_keys(self, findings: list) -> None:
        """권고마다 변환 전 설정 파일에 있던 그 라이브러리의 설정 키 이름을 ``asis_keys``에 넣는다. 값은 넣지 않는다.
        흔적 검사와 같은 읽기 방식과 접두어 규칙을 쓴다. 읽지 못하면 비워 두고 경고 한 줄을 남긴다. 예외를 던지지 않는다.

        Only the libraries `knowledge/libraries/completion.yml` has setting prefixes for; at most
        `sbmig.analyze.leftovers.ASIS_KEYS_MAX` names each. Contract: docs/INTERFACES.md "v2.1z-cs"."""
        try:
            from sbmig.analyze.leftovers import asis_setting_scan
            ids = [f.advisory_id for f in findings if getattr(f, "advisory_id", "")]
            if not ids:
                return
            keys, complete, why, big = asis_setting_scan(self.ws, self.cfg, ids)
            for f in findings:
                f.asis_keys = list(keys.get(f.advisory_id, []))
            if not complete:
                self.ws.journal({"event": "asis_setting_keys", "complete": False, "why": why, "file": big})
        except Exception as e:  # noqa: BLE001 - 분석이 멈추지 않게 한다
            log.warning("as-is setting keys not recorded: %s: %s", type(e).__name__, e)

    def _plan_with_advisories(self, profile, findings: list):
        """계획기를 호출한다. 권고 목록은 계획기가 ``advisories=`` 인자를 받을 때만 넘긴다.

        Test fakes may not take `advisories=`: a TypeError naming it falls back to a call without them."""
        if findings:
            try:
                plan = self.planner(profile, self.cfg, self.kb, advisories=findings)
            except TypeError as e:
                if "advisories" not in str(e):
                    raise
                log.info("planner does not take advisories (%s); planning without them", e)
                plan = self.planner(profile, self.cfg, self.kb)
            self.ws.journal({"event": "advisories_planned",
                             "findings": [{"id": f.advisory_id, "policy": f.policy} for f in findings]})
            return plan
        return self.planner(profile, self.cfg, self.kb)

    def _capture_effective(self, report: RunReport) -> None:
        """접수 단계에서 아무것도 바꾸기 전에 as-is effective dependencyManagement를 캡처한다.
        인수인계의 바뀐 버전 목록과, as-is 버전을 그대로 이어받을 때 쓴다. 실제 Maven이 아니면 건너뛴다."""
        fn = self._effective_capture
        if fn is None:
            if not self._real_maven:
                self.ws.journal({"event": "effective_depmgmt", "skipped": "custom build runner"})
                return
            try:
                fn = lazy_attr("sbmig.build.effective", "capture_effective_depmgmt", "G1 (build)")
            except MissingComponentError as e:
                self.ws.journal({"event": "effective_depmgmt", "skipped": str(e)})
                return
        try:
            path = fn(self.ws, self.cfg)
        except Exception as e:
            log.warning("effective dependencyManagement capture failed: %s", e)
            self.ws.journal({"event": "effective_depmgmt", "ok": False, "error": f"{type(e).__name__}: {e}"})
            return
        self.ws.journal({"event": "effective_depmgmt", "ok": path is not None, "path": str(path) if path else None})
        if path is not None:
            report.outputs["effective_depmgmt"] = str(path)

    # ------------------------------------------------------------------ 산출물 비교
    def _packaging_observe(self, report: RunReport, stop_after: Phase | None, dry_run: bool = False) -> None:
        """변환 전 빌드의 산출물에 무엇이 들어 있었는지 프로젝트 복사본을 빌드해 기록한다. 예외를 던지지 않는다.
        - 계획이 생긴 뒤, 트리를 바꾸는 첫 단계 전에 호출한다
        - 복사본은 실행 폴더 아래에 만들고 목록을 ``logs/asis-artifacts.json``에 남긴 뒤 지운다
        - 빌드가 실패하거나 산출물을 읽지 못하면 비교 결과를 unknown으로 정한다. 실행은 그대로 계속한다

        docs/INTERFACES.md "v2.1z-cv". Not run at all (record None): flow `remediation`, a dry run,
        `--stop-after`, an injected build runner without `asis_packager`. Skipped: `SKIP_OFF`, `SKIP_CONVERT`
        (the tree is a generated project), `SKIP_ANT` (the pom is sbmig's reading of build.xml), `SKIP_STANDARD`
        (mode auto, no evidence). Evidence = the as-is poms plus the analysis flags `hollow-reactor` /
        `sources-outside-reactor`. The as-is build ladder is `_packaging_observe_run`. Journal `packaging_check`
        {side: asis}; timing key `packaging_asis` only when a build ran. A SIGTERM inside the build window is an
        interrupt (`upgrade.sigterm_as_interrupt`): the copy is removed and the interrupt goes on."""
        from sbmig.analyze import packaged as pk
        if getattr(self._normalization, "state", "") == "normalized":
            return                    # 정규화를 증명한 목록이 이 트리의 원래 산출물 목록이다
        try:
            pc = getattr(self.cfg, "packaging_check", None)
            mode = str(getattr(pc, "mode", "off") or "off")
            if self._flow != FLOW_FULL or self._dry_run or dry_run or stop_after is not None:
                return
            if self._asis_packager is None and not self._real_maven:
                return
            rec = PackagingCheck(state="skipped", mode=mode)
            why = ""
            if mode == "off":
                why = pk.SKIP_OFF
            elif self._framework_mode == FRAMEWORK_MODE_CONVERT:
                why = pk.SKIP_CONVERT
            elif getattr(report, "pom_synthesis", None) is not None:
                why = pk.SKIP_ANT
            if not why:
                rec = rec.model_copy(update={"evidence": self._packaging_evidence(report)})
                if mode == "auto" and not rec.evidence:
                    why = pk.SKIP_STANDARD
            if why:
                self._packaging = rec.model_copy(update={"why": why})
                self.ws.journal({"event": "packaging_check", "side": "asis", "state": "skipped", "why": why})
                return
            self._packaging = rec
            seconds = self._packaging_time_limit(pc)
            if seconds < 60.0:
                self._packaging = rec.model_copy(update={"state": "unknown", "why": pk.unknown_why(pk.UNKNOWN_NO_TIME)})
                self.ws.journal({"event": "packaging_check", "side": "asis", "state": "unknown",
                                 "why": self._packaging.why})
                return
            t0 = self.clock()
            try:
                self._packaging_observe_run(rec, pc, time.monotonic() + seconds)
            finally:
                self._timed("packaging_asis", t0)
        except Exception as e:  # noqa: BLE001 - 비교 준비가 실패해도 실행은 계속한다
            log.warning("packaging check (as-is side) failed: %s: %s", type(e).__name__, e)
            if self._packaging is not None:
                self._packaging = self._packaging.model_copy(update={
                    "state": "unknown", "why": pk.unknown_why(pk.UNKNOWN_ASIS_READ, f"{type(e).__name__}: {e}")})
                self._packaging_asis = None

    def _note_stopped_normalization(self, plan: Any, report: RunReport, stop_after: Phase | None) -> None:
        """계획 뒤에 멈추는 전체 이관이 모듈 밖 폴더를 쓰는 배치를 보였으면 계획 메모 한 줄을 남긴다.
        멈춘 실행은 원래 산출물을 만들지 않아 정규화하지 않는다. 끝까지 하는 실행은 다를 수 있다는 것만 알린다."""
        if stop_after is None or self._flow != FLOW_FULL or self._dry_run:
            return
        if str(getattr(getattr(self.cfg, "normalize", None), "mode", "auto") or "auto") != "auto":
            return
        if not {"hollow-reactor", "sources-outside-reactor"} & set(report.flags):
            return
        from sbmig.restructure.normalize import STOPPED_NOTE
        if STOPPED_NOTE not in plan.notes:
            plan.notes.append(STOPPED_NOTE)

    def _normalize_layout(self, report: RunReport) -> bool:
        """모듈 밖 폴더의 파일을 원래 산출물 목록을 따라 모듈의 표준 폴더로 옮겨 본다. 통과하면 True를 반환한다.
        원래 산출물을 옮긴 트리로 다시 만들어 같지 않으면 모두 되돌리고 False를 반환한다.

        `sbmig.loop.normalize_step.normalize_layout`; docs/INTERFACES.md "v2.1z-da"."""
        from sbmig.loop.normalize_step import normalize_layout
        return normalize_layout(self, report)

    def _stop_not_normalized(self, report: RunReport) -> None:
        """모듈 밖 폴더의 파일을 모듈 안으로 옮기지 못했으면 여기서 실행을 멈춘다. 빌드와 LLM 호출은 하지 않는다.
        멈출 때는 ``_RunAborted``를 던진다. 옮길 것이 없었거나 ``normalize.on_failure``가 continue면 그대로 돌아온다.

        Raised, not returned as None: the graph's `plan` node reads None as "stopped after the plan"."""
        from sbmig.loop.normalize_step import stop_run
        reason = stop_run(self, report)
        if reason:
            raise _RunAborted(reason)

    def _after_normalize(self, report: RunReport, stop_after: Phase | None,
                         dry_run: bool) -> list[tuple[Phase, list[tuple[int, PlanStep]]]] | None:
        """정규화가 통과한 뒤 보고서를 첫 분석 직전으로 되돌리고, 옮긴 트리로 분석과 계획을 한 번 더 실행한다.
        정규화 기록과 플래그는 되돌린 뒤에 넣는다. 인수인계 줄은 마무리에서 쓴다. 첫 분석이 남긴 표시는 남지 않는다.

        The as-is listing of the rerun is the proof's (`_packaging_observe` keeps it). Journal `replan` between the
        two analyses, so the journal shows both in order."""
        import copy as _copy
        from sbmig.restructure.normalize import NORMALIZED_FLAG
        snap = self._pre_analyze
        timings = dict(report.timings_s)
        if snap is not None:
            for name in type(report).model_fields:
                setattr(report, name, _copy.deepcopy(getattr(snap, name)))
        report.timings_s = timings
        report.layout_normalization = self._normalization
        self._flag(NORMALIZED_FLAG)              # 인수인계 줄은 결과 트리를 안 뒤 마무리에서 쓴다(_finalize_normalization)
        self.profile = None
        self.plan = None
        self.loop = None
        self.ws.journal({"event": "replan", "after": "layout_normalized",
                         "module": getattr(self._normalization, "module", "")})
        with stage("analyze"):
            if not self._step_analyze(report, None):
                return None
        return self._step_plan(report, stop_after, dry_run)

    def _packaging_time_limit(self, pc: Any) -> float:
        """변환 전 빌드와 읽기에 쓸 수 있는 초를 반환한다.
        ``timeout_minutes``가 상한이다. 실행 시간 예산이 있으면 남은 시간의 ``budget_share``를 넘지 않는다."""
        limit = float(getattr(pc, "timeout_minutes", 20) or 20) * 60.0
        if float(getattr(self.budget, "max_minutes", 0) or 0) > 0:
            share = float(getattr(pc, "budget_share", 0.2) or 0.0)
            limit = min(limit, max(0.0, self.budget.time_left()) * share)
        return limit

    def _packaging_evidence(self, report: RunReport) -> list[str]:
        """원래 산출물과 결과 산출물을 비교해야 할 만큼 폴더 구조가 특이한지, 올린 pom과 분석 플래그에서 근거를 찾는다.
        읽지 못한 pom은 근거로 세지 않는다. 빈 목록이면 근거를 찾지 못한 것이고, 설정이 auto면 비교를 건너뛴다."""
        from sbmig.analyze.packaged import layout_evidence
        from sbmig.analyze.pom_parser import find_pom_files
        return layout_evidence(self.ws.root, find_pom_files(self.ws), list(report.flags))

    def _packaging_observe_run(self, rec: PackagingCheck, pc: Any, deadline: float, *, proof: bool = False) -> None:
        """복사본을 만들어 변환 전 빌드를 단계별로 실행하고 산출물 목록을 남긴다. 복사본은 끝에 지운다.
        - 빌드는 읽을 시간을 남기고 멈춘다. 남겨 두는 시간은 전체의 4분의 1이고 30초보다 짧지 않다
        - 산출물 읽기는 ``deadline``까지 한다
        - 이 구간에서 SIGTERM을 받으면 복사본을 지우고, 이전 처리기를 되돌린 뒤 같은 신호를 다시 보낸다

        The SIGTERM rule makes the signal end the run exactly as it would at any other moment (no interrupt
        conversion): whatever handled SIGTERM before handles it now. `proof`: the rebuild of a normalised tree
        (`sbmig.loop.normalize_step`); its journal lines carry `"proof": true`."""
        from sbmig.analyze import packaged as pk
        from sbmig.analyze.pom_parser import find_pom_files
        base = Path(self.ws.run_dir) / "packaging-asis"
        tree = base / "tree"
        shutil.rmtree(base, ignore_errors=True)
        poms = find_pom_files(self.ws)
        pom_dirs = {posixpath.dirname(p) for p in poms}

        def ignore(d: str, names: list[str]) -> set[str]:
            rel = Path(d).resolve().relative_to(self.ws.root.resolve()).as_posix()
            rel = "" if rel == "." else rel
            out = {n for n in names if n == ".git"}
            if rel in pom_dirs and "target" in names:
                out.add("target")      # 올린 빌드 결과물은 이번 빌드의 산출물과 섞이지 않게 뺀다
            return out
        started = time.monotonic()
        adjustments: list[dict[str, str]] = []
        tried: list[dict[str, str]] = []
        builds = 0
        # 증명 빌드라면 첫 목록이 컴파일 오류를 담았는지 비우기 전에 본다
        first_uncompiled = proof and bool((self._packaging_asis or {}).get("compile_error"))
        outdated: list[str] = []          # 같은 복사본의 두 번째 이후 빌드에서 war 플러그인이 지운 파일

        def outdated_after(rungs: int) -> list[str]:
            # 한 번에 끝난 빌드는 프로젝트의 플러그인 버전 그대로의 동작이라 보지 않는다
            if rungs < 2:
                return []
            from sbmig.loop.normalize_step import outdated_deleted_in
            return outdated_deleted_in(self._asis_last_log, self._asis_last_text)
        # 이 빌드의 목록만 남게 비운다. 증명 빌드가 실패했는데 첫 목록이 남아 있으면 첫 목록을 자기 자신과 비교하게 된다
        self._packaging_asis = None
        reserve = max(30.0, 0.25 * (deadline - started))
        build_deadline = deadline - reserve
        mark = {"proof": True} if proof else {}
        self._asis_last_text = ""
        home, level = self._asis_jdk_choice(proof)
        jdk_mark: dict[str, Any] = {}
        if self._asis_jdk is not None:
            jdk_mark = {"asis_jdk": self._asis_jdk.major if home else self._migration_major(), "java_level": level}
        self.ws.journal({"event": "packaging_check", "side": "asis", "state": "started", "evidence": rec.evidence,
                         "limit_s": round(deadline - started, 1), "read_reserve_s": round(reserve, 1), **jdk_mark,
                         **mark})
        if self._asis_setting:
            rec = rec.model_copy(update={"asis_setting": self._asis_setting})
        terminated = False
        used: Optional[str] = None
        failed_line = ""
        failed: dict[str, str] = {}
        failed_rec: dict[str, str] = {}
        with _AsisSigterm() as term:
            try:
                shutil.copytree(self.ws.root, tree, symlinks=True, ignore=ignore)
                project = pk.ProjectFiles.walk(tree)
                ok, line, builds = False, "", 0
                asis: Optional[dict[str, Any]] = None
                read_error = ""
                from sbmig.loop.normalize_step import Verdict
                verdict = Verdict(False, "", "")
                rung_error = ""
                rung_verdict = Verdict(False, "", "")
                home_asis: Optional[dict[str, Any]] = None      # 컴파일하지 못한 설정 JDK 빌드의 목록(따로 둔다)
                home_taken = False                               # 이관 JDK 빌드 대신 그 목록을 썼다
                if home is not None:
                    # 올린 그대로의 JDK로 먼저 한 번 빌드한다. 산출물이 나오고 소스를 컴파일했을 때만 그 목록을 쓴다
                    self._jdk_tools_back(tree, home)
                    ok, line, builds = self._asis_jdk_build(tree, build_deadline, home)
                    if ok:
                        asis, read_error = self._asis_listing(tree, poms, project, deadline)
                        if asis is not None:
                            verdict = self._compile_verdict(asis, tree, poms)
                            if verdict[0] and proof and first_uncompiled:
                                pass        # 첫 목록도 이 JDK에서 컴파일하지 못했다. 증명 빌드의 목록은 그대로 쓴다
                            elif verdict[0]:
                                # 오류를 넘기는 옵션 때문에 BUILD SUCCESS가 나와도 컴파일하지 못했으면 이 목록은 쓰지 않는다
                                # 이관 JDK 빌드도 컴파일하지 못하면 이 목록을 쓰므로 따로 둔다
                                rung_verdict = verdict
                                rung_error = verdict[1] or verdict[2]
                                failed = {"kind": "compile", "detail": rung_error}
                                line = f"the build on Java {self._asis_jdk.major} did not compile: {rung_error}"
                                home_asis = asis
                                ok, asis, verdict = False, None, Verdict(False, "", "")
                    else:
                        failed = self._asis_failure(line)
                    used = home if ok else None
                    if not ok:
                        failed_line = line
                        failed_rec = failed
                if home is not None and not ok and not proof:
                    # 그 JDK에서 깨진 빌드의 결과물이 섞이지 않게 복사본을 새로 만들고 이관 JDK의 단계별 빌드를 한다
                    log.warning("packaging check: the as-is build on Java %d was not taken (%s); the builds go on with "
                                "the migration's JDK", self._asis_jdk.major, line)
                    shutil.rmtree(tree, ignore_errors=True)
                    shutil.copytree(self.ws.root, tree, symlinks=True, ignore=ignore)
                    if build_deadline - time.monotonic() < 30.0:
                        line = "the time limit of the as-is build was reached"
                    else:
                        ok, line, more = self._packaging_ladder(tree, poms, build_deadline, adjustments, tried, pc)
                        builds += more
                        if ok:
                            asis, read_error = self._asis_listing(tree, poms, project, deadline)
                            if asis is not None:
                                verdict = self._compile_verdict(asis, tree, poms)
                                outdated = outdated_after(more)
                    if home_asis is not None and not (ok and asis is not None and not verdict.failed):
                        # 이관 JDK 빌드도 실패했거나 컴파일하지 못했다. 프로젝트의 플러그인 버전 그대로 만든 설정 JDK의
                        # 목록을 쓴다. 다른 빌드의 조정은 이 목록에 붙이지 않는다
                        log.info("packaging check: the build on the migration's JDK did not compile either; the "
                                 "listing of the as-is build on Java %d is taken (the project's own plugin versions, "
                                 "no adjustment)", self._asis_jdk.major)
                        ok, asis, verdict, used = True, home_asis, rung_verdict, home
                        adjustments.clear()
                        tried.clear()
                        home_taken = True
                        failed_line, failed_rec = "", {}
                        outdated = []
                elif home is None:
                    ok, line, builds = self._packaging_ladder(tree, poms, build_deadline, adjustments, tried, pc)
                    if ok:
                        asis, read_error = self._asis_listing(tree, poms, project, deadline)
                        if asis is not None:
                            verdict = self._compile_verdict(asis, tree, poms)
                            outdated = outdated_after(builds)
                if not proof:
                    self._asis_listing_home = used
                seconds = round(time.monotonic() - started, 1)
                rec = rec.model_copy(update={"asis_adjustments": list(adjustments)})
                if self._asis_jdk is not None and ok:
                    # 목록을 만든 빌드의 JDK다. 설정한 JDK가 실패해 이관 JDK로 만들었으면 이관 JDK다
                    jdk_mark["asis_jdk"] = self._asis_jdk.major if used else self._migration_major()
                    rec = rec.model_copy(update={"asis_jdk": jdk_mark["asis_jdk"],
                                                 "asis_from": "asis_home" if used else "migration",
                                                 "migration_jdk": self._migration_major(),
                                                 "asis_home_jdk": self._asis_jdk.major,
                                                 "asis_jdk_failed": dict(failed_rec) if failed_line else {}})
                elif self._asis_jdk is not None:
                    jdk_mark["asis_jdk"] = None
                if not ok:
                    self._packaging = rec.model_copy(update={"state": "unknown",
                                                             "why": pk.unknown_why(pk.UNKNOWN_ASIS_BUILD, line)})
                elif asis is None:
                    self._packaging = rec.model_copy(update={"state": "unknown",
                                                             "why": pk.unknown_why(pk.UNKNOWN_ASIS_READ, read_error)})
                else:
                    asis["seconds"] = seconds
                    asis["builds"] = builds
                    asis["adjustments"] = list(adjustments)
                    asis["tried"] = list(tried)
                    if "asis_jdk" in jdk_mark:
                        asis["asis_jdk"] = jdk_mark["asis_jdk"]
                    if failed_line:
                        asis["asis_jdk_failed"] = failed_line
                    if outdated:
                        from sbmig.loop.normalize_step import OUTDATED_NAMES_MAX
                        asis["outdated_deleted"] = {"count": len(outdated), "names": outdated[:OUTDATED_NAMES_MAX]}
                    if verdict.unreadable:
                        asis["compile_unreadable"] = list(verdict.unreadable)
                    if verdict.failed:
                        # 목록을 만든 빌드가 소스를 컴파일하지 못했다. 클래스는 비교하지 않는다(packaged.compare)
                        asis["compile_error"] = verdict.error
                        if verdict.no_class:
                            asis["compile_no_class"] = [list(x) for x in verdict.no_class]
                        if verdict.nothing:
                            # Maven이 컴파일한다고 기록했지만 class 파일이 없던 모듈. 정규화가 이 모듈인지 확인한다
                            asis["compile_nothing"] = [list(x) for x in verdict.nothing]
                        mig = self._asis_jdk.major if used and not home_taken else self._migration_major()
                        if rung_error and (not used or home_taken):
                            # 설정한 JDK도 컴파일하지 못했다. 두 JDK를 적고 첫 오류는 그 JDK의 것을 쓴다
                            asis["compile_jdk"] = f"{self._asis_jdk.major}, {mig}"
                            asis["compile_error"] = rung_verdict.error
                            asis.pop("compile_no_class", None)
                            asis.pop("compile_nothing", None)
                            if rung_verdict.no_class:
                                asis["compile_no_class"] = [list(x) for x in rung_verdict.no_class]
                            if rung_verdict.nothing:
                                asis["compile_nothing"] = [list(x) for x in rung_verdict.nothing]
                        else:
                            asis["compile_jdk"] = mig
                    elif verdict.elsewhere:
                        # 컴파일은 했지만 원래 산출물에 그 클래스가 없다. 그 모듈의 클래스는 비교하지 않는다
                        asis["classes_elsewhere"] = [list(x) for x in verdict.elsewhere]
                    path = logs_dir(self.ws) / pk.ASIS_FILE
                    path.write_text(json.dumps(asis, indent=1, ensure_ascii=False), encoding="utf-8")
                    self._packaging_asis = asis
                    self._packaging = rec.model_copy(update={"asis_artifacts": list(asis["artifacts"])})
            except _AsisTerminated:
                terminated = True
            finally:
                shutil.rmtree(base, ignore_errors=True)
                if base.exists():
                    log.warning("packaging check: the copy %s could not be removed completely", base)
        if terminated or term.fired:
            # 복사본을 지웠고 이전 처리기도 돌아왔다. 같은 신호를 다시 보내 다른 때와 똑같이 끝나게 한다
            import signal
            self._packaging_asis = None
            self._packaging = rec.model_copy(update={"state": "unknown",
                                                     "why": pk.unknown_why(pk.UNKNOWN_ASIS_BUILD, "stopped (SIGTERM)")})
            os.kill(os.getpid(), signal.SIGTERM)
        st = self._packaging
        self.ws.journal({"event": "packaging_check", "side": "asis",
                         "state": "listed" if self._packaging_asis is not None else (st.state if st else ""),
                         "why": st.why if st else "", "adjustments": adjustments, "tried": tried,
                         "builds": builds, "artifacts": list(st.asis_artifacts) if st else [],
                         "entries": len((self._packaging_asis or {}).get("entries") or []),
                         "seconds": round(time.monotonic() - started, 1), **jdk_mark,
                         **({"asis_jdk_failed": failed_line} if failed_line else {}),
                         **({"outdated_deleted": len(outdated)} if outdated and self._packaging_asis is not None
                            else {}), **mark})
        log.info("packaging check: as-is side %s in %.1fs, %d build(s)%s", "listed" if self._packaging_asis else
                 (st.state if st else "?"), time.monotonic() - started, builds,
                 "".join(f", {a['kind']} {a['plugin']}" for a in adjustments))

    def _migration_major(self) -> int:
        """이관 빌드의 JDK 메이저를 반환한다. 사전 점검이 읽은 값, 없으면 ``build.require_java_major``(21)다."""
        return self._migration_java_major or self._java_major_wanted()

    def _asis_jdk_choice(self, proof: bool) -> tuple[Optional[str], Optional[int]]:
        """이번 원래 빌드를 ``build.asis_java_home``의 JDK로 할지 정한다. (JDK 폴더 또는 None, 프로젝트 Java 수준)을 반환한다.
        - 설정한 JDK를 쓸 수 없으면 None이다
        - 증명 빌드는 첫 목록을 만든 JDK를 그대로 쓴다
        - 프로젝트 수준이 그 JDK 메이저보다 높으면 None이다. 수준을 선언하지 않은 프로젝트는 그 JDK로 한다

        The level is `asis_jdk.project_level` over the as-is profile's poms and the intake's effective
        properties (no Maven call). An injected packager that takes no `java_home` keyword cannot use it."""
        from sbmig.build import asis_jdk
        jdk = self._asis_jdk
        if jdk is None:
            return None, None
        packager = self._asis_packager or self._asis_package
        if not takes_keyword(packager, "java_home"):
            return None, None
        if proof:
            return self._asis_listing_home, None
        props: dict[str, Any] = {}
        try:
            from sbmig.build.effective import load_effective
            props = dict(load_effective(self.ws).get("properties") or {})
        except Exception as e:  # noqa: BLE001 - effective 값이 없으면 pom 값만 본다
            log.debug("as-is JDK: effective properties not read: %s", e)
        poms = list(getattr(self.profile, "poms", None) or [])
        level = asis_jdk.project_level(poms, props)
        if not asis_jdk.wanted(level, jdk.major):
            log.info("packaging check: the project's Java level %s is above Java %d of %s; the as-is build uses the "
                     "migration's JDK", level, jdk.major, asis_jdk.SETTING)
            return None, level
        return jdk.home, level

    def _asis_jdk_build(self, tree: Path, deadline: float, home: str) -> tuple[bool, str, int]:
        """복사본을 ``build.asis_java_home``의 JDK로 한 번 빌드한다. (성공 여부, 실패 줄, Maven 호출 수)를 반환한다.
        이관 JDK의 단계별 빌드와 같은 관대한 옵션을 쓰고, 플러그인은 바꾸지 않는다. 컴파일했는지는 목록을 만든 뒤 정한다."""
        packager = self._asis_packager or self._asis_package
        self._asis_last_text, self._asis_last_log = "", None
        out = packager(tree, deadline - time.monotonic(), ["maven.compiler.failOnError=false"], java_home=home)
        ok, line, text = (tuple(out) + ("",))[:3]
        self._asis_last_text = str(text or "")
        return bool(ok), str(line or ""), 1

    def _asis_listing(self, tree: Path, poms: list[str], project: Any, deadline: float
                      ) -> tuple[Optional[dict[str, Any]], str]:
        """복사본의 산출물을 읽어 변환 전 목록을 만든다. (목록 또는 None, 읽지 못한 이유)를 반환한다."""
        from sbmig.analyze import packaged as pk
        caps = pk.Caps.from_config(self.cfg, deadline=deadline)
        try:
            return pk.list_asis(tree, pk.module_infos(tree, poms), project, caps,
                                class_roots=self._class_roots(tree, poms)), ""
        except pk.ArchiveError as e:
            return None, str(e)

    def _compile_verdict(self, asis: dict[str, Any], tree: Path, poms: list[str]) -> Any:
        """목록을 만든 원래 빌드가 소스를 컴파일했는지 정한다. (컴파일하지 못함, 첫 오류, 모듈 이유)를 반환한다.
        산출물과 빌드 로그 전체로 정한다(``normalize_step.compile_verdict``). 예외를 던지지 않는다."""
        from sbmig.analyze import packaged as pk
        from sbmig.loop.normalize_step import compile_verdict
        try:
            from sbmig.build.effective import load_effective
            eff = {str(k): str(v) for k, v in (load_effective(self.ws).get("properties") or {}).items()}
            modules = [(m.dir, m.packaging) for m in pk.module_infos(tree, poms)]
            return compile_verdict(asis, tree, modules, log_path=self._asis_last_log, text=self._asis_last_text,
                                   run_dir=str(self.ws.run_dir), effective=eff)
        except Exception as e:  # noqa: BLE001 - 정하지 못하면 로그만 본다
            log.debug("compile verdict failed: %s: %s", type(e).__name__, e)
            from sbmig.loop.normalize_step import Verdict, compile_error_in
            found, err = compile_error_in(self._asis_last_text, str(self.ws.run_dir))
            return Verdict(found, err, "", unreadable=("*",))

    @staticmethod
    def _asis_failure(line: str) -> dict[str, str]:
        """설정한 JDK의 빌드가 실패한 이유를 정해진 말로 남긴다. Maven 줄에는 서버 경로가 있어 플러그인과 goal만 쓴다."""
        m = re.search(r"Failed to execute goal [\w.-]+:(?P<a>[\w.-]+):[^:\s]+:(?P<g>[\w.-]+)", line or "")
        if m:
            aid = m.group("a")
            aid = aid if len(aid) <= 80 else aid[:79] + "…"
            return {"kind": "stopped", "detail": f"{aid}:{m.group('g')}"}
        return {"kind": "failed", "detail": ""}

    def _class_roots(self, tree: Path, poms: list[str]) -> dict[str, list[str]]:
        """모듈마다 원래 빌드가 컴파일하는 소스 폴더를 반환한다. 같은 클래스의 소스 후보가 여럿일 때 고르는 데 쓴다.
        읽지 못한 모듈은 넣지 않는다. 예외를 던지지 않는다."""
        out: dict[str, list[str]] = {}
        try:
            from sbmig.build.effective import load_effective
            from sbmig.restructure.normalize import compiled_source_roots
            eff = {str(k): str(v) for k, v in (load_effective(self.ws).get("properties") or {}).items()}
            for rel in poms:
                mdir = posixpath.dirname(rel)
                roots = compiled_source_roots(tree, mdir, eff)
                if roots is not None:
                    out[mdir] = roots
        except Exception as e:  # noqa: BLE001 - 소스 폴더를 모르면 예전처럼 고른다
            log.debug("packaging check: compiled source roots not read: %s: %s", type(e).__name__, e)
        return out

    def _packaging_ladder(self, tree: Path, poms: list[str], deadline: float, adjustments: list[dict[str, str]],
                          tried: list[dict[str, str]], pc: Any) -> tuple[bool, str, int]:
        """복사본에서 변환 전 빌드를 실행한다. 실패하면 실패한 플러그인을 바꿔 다시 실행한다.
        (성공 여부, 마지막 실패 줄, Maven 호출 수)를 반환한다.
        - 실패한 모듈과 그 부모 pom이 기본 생명주기 플러그인을 실패한 버전으로 고정했으면 복사본에서 그 버전을 지운다(unpinned)
        - 건너뛰기 속성이 있는 플러그인이면 그 속성을 주고 다시 실행한다(skipped)
        - 다음 빌드가 그 플러그인의 그 버전에서 더는 실패하지 않을 때만 ``adjustments``에 남긴다. 아니면 ``tried``에 남긴다

        The failing plugin and module come only from Maven's `Failed to execute goal … on project <a>` line
        (`sbmig.rewrite.ladder.lifecycle_failure`). The pin is looked for in the failing module's pom and its
        parent chain inside the copy (`packaged.module_chain`), and only a pin that resolves to the failing
        version is removed; without one the next rung follows. The skip rows are the recipe ladder's table plus
        `openrewrite.skip_properties`. A plugin is adjusted once; at most `packaging_check.max_asis_builds`
        calls, all before `deadline`. The defines reach only these calls."""
        from sbmig.analyze import packaged as pk
        from sbmig.rewrite.ladder import (
            SKIP_TABLE_REL,
            lifecycle_failure,
            load_skip_table,
            merge_skip_rows,
            skip_defines,
        )
        packager = self._asis_packager or self._asis_package
        defines = ["maven.compiler.failOnError=false"]
        max_builds = max(1, int(getattr(pc, "max_asis_builds", 4) or 4))
        adjusted: set[str] = set()
        rows: list[Any] | None = None
        pending: tuple[dict[str, str], tuple[str, str, str]] | None = None
        builds = 0
        line = ""
        while True:
            left = deadline - time.monotonic()
            if left < 30.0 and builds:
                return False, line or "the time limit of the as-is build was reached", builds
            builds += 1
            self._asis_last_log = None
            out = packager(tree, left, list(defines))
            ok, line, text = (tuple(out) + ("",))[:3]
            self._asis_last_text = str(text or "")
            fg = None if ok else lifecycle_failure(text or "")
            if pending is not None:
                adj, coords = pending
                same = fg is not None and (fg.group_id, fg.artifact_id, fg.version) == coords
                (tried if same else adjustments).append(adj)
                pending = None
            if ok:
                return True, "", builds
            if builds >= max_builds or fg is None:
                return False, line, builds
            key = f"{fg.group_id}:{fg.artifact_id}"
            if key in adjusted:
                return False, line, builds
            adjusted.add(key)
            coords = (fg.group_id, fg.artifact_id, fg.version)
            if fg.group_id == pk.MAVEN_PLUGIN_GROUP and fg.artifact_id in pk.DEFAULT_LIFECYCLE_PLUGINS:
                chain = pk.module_chain(tree, poms, fg.project)
                if pk.unpin_plugin(tree, chain, fg.artifact_id, fg.version):
                    pending = ({"kind": "unpinned", "plugin": key, "version": fg.version}, coords)
                    continue
            if rows is None:
                path = Path(getattr(self.cfg, "repo_root", "") or ".") / SKIP_TABLE_REL
                rows = merge_skip_rows(load_skip_table(path),
                                       getattr(getattr(self.cfg, "openrewrite", None), "skip_properties", None) or [])
            extra = [d for d in skip_defines(fg, rows) if d not in defines]
            if not extra:
                return False, line, builds
            defines += extra
            pending = ({"kind": "skipped", "plugin": key, "version": fg.version}, coords)

    def _asis_package(self, tree: Path, timeout_s: float, defines: list[str],
                      java_home: Optional[str] = None) -> tuple[bool, str, str]:
        """복사본에서 Maven ``package``를 한 번 실행해 (성공 여부, 실패 이유 한 줄, 출력 끝부분)을 반환한다.
        테스트는 건너뛰고 ``defines``를 ``-D``로 넘긴다. 실행의 빌드로 보이지 않게 ``build`` 저널 줄은 남기지 않는다.
        ``java_home``을 주면 그 JDK로 Maven을 실행한다(``build.asis_java_home``). 로그 이름은 ``asis-package-jdk<n>``이다."""
        from sbmig.build import asis_jdk
        cfg = self.cfg
        label = "asis-package"
        if java_home:
            cfg = asis_jdk.with_java_home(self.cfg, java_home)
            label = asis_jdk.label(self._asis_jdk.major if self._asis_jdk is not None else 0)
        tw = _TargetWorkspace(self.ws, ".")
        tw.root = Path(tree)
        real_journal = self.ws.journal

        def journal(ev: dict) -> None:
            # 변환 전 빌드는 실행의 빌드가 아니다. 화면이 빌드 행으로 보이지 않게 build 줄을 빼고 나머지만 남긴다
            if isinstance(ev, dict) and ev.get("event") == "build":
                return
            real_journal(ev)
        tw.journal = journal
        runner = lazy_attr("sbmig.build", "MavenRunner", "C (build)")(tw, cfg, timeout_s=timeout_s)
        res = runner.run("package", extra_args=[f"-D{d}" for d in defines], label=label,
                         skip_test_compile=True)
        # 컴파일했는지는 로그 파일 전체로 정한다(compile_verdict). 로그 경로를 남겨 둔다
        self._asis_last_log = res.log_path
        if res.ok:
            return True, "", ""
        text = ""
        try:
            with open(res.log_path, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - 2 * 1024 * 1024))
                text = fh.read().decode("utf-8", errors="replace")
        except (OSError, TypeError):
            text = ""
        failing = [ln.strip() for ln in text.splitlines() if "Failed to execute goal" in ln]
        first = next((e.message for e in (res.errors or []) if getattr(e, "message", "")), "")
        line = (failing[-1] if failing else first or res.summary or f"mvn exited with code {res.exit_code}")
        return False, line.strip().splitlines()[0][:250] if line.strip() else "", text

    def _packaging_compare(self, report: RunReport) -> None:
        """마지막 빌드가 통과한 실행에서 결과 산출물을 읽어 변환 전 목록과 비교하고 ``report.packaging``에 남긴다.
        빠진 파일이 있으면 플래그 ``packaged-content-missing``을 붙인다. 실행 결과는 바꾸지 않는다. 예외를 던지지 않는다.
        항목마다 찾은 방법은 ``logs/result-artifacts.json``에 남긴다.

        docs/INTERFACES.md "v2.1z-cv". Final builds not all passed -> skipped `build-failed`. A verify target
        whose LAST build through `_verify_builder` (verify, completion, tidy) failed -> `unknown`
        (`UNKNOWN_TRIAL_BUILD`): its `target/` holds a trial build's output, not the final tree's. Archives older
        than that last build's start are ignored. A file is followed from its as-is source to the final tree
        through the code-change view's origin map (`_packaging_final_files`)."""
        from sbmig.analyze import packaged as pk
        from sbmig.analyze.pom_parser import find_pom_files
        rec = self._packaging
        if rec is None:
            return
        if self._packaging_asis is None:
            self._packaging_record(report, rec)
            return
        if not self.final_builds_passed():
            self._packaging_record(report, rec.model_copy(update={"state": "skipped", "why": pk.SKIP_BUILD_FAILED}))
            return
        try:
            targets = [(st.target or "").strip().strip("/") for st in self._verify_steps()] or [""]
            marks = {("" if t == "." else t): v for t, v in self._build_marks.items()}
            for t in targets:
                t = "" if t == "." else t
                if t in marks and not marks[t][1]:
                    self._packaging_record(report, rec.model_copy(update={
                        "state": "unknown", "why": pk.unknown_why(pk.UNKNOWN_TRIAL_BUILD, t)}))
                    return
            since = {t: v[0] for t, v in marks.items()}
            pc = getattr(self.cfg, "packaging_check", None)
            caps = pk.Caps.from_config(self.cfg)
            idx = pk.index_result(self.ws.root, pk.module_infos(self.ws.root, find_pom_files(self.ws)), caps,
                                  since=since or None, project=pk.ProjectFiles.walk(self.ws.root))
            if not idx.artifacts:
                self._packaging_record(report, rec.model_copy(update={
                    "state": "unknown",
                    "why": pk.unknown_why(pk.UNKNOWN_RESULT_READ, "no module's target/ holds one")}))
                return
            sources = {str(e.get("source")) for e in self._packaging_asis.get("entries") or [] if e.get("source")}
            final_files, origin_note = self._packaging_final_files(sources, caps.entry_bytes)
            found_by: list[dict[str, str]] = []
            out = pk.compare(self._packaging_asis, idx, web_xml_registered="web-xml-registered" in report.flags,
                             max_listed=int(getattr(pc, "max_missing_listed", 200) or 200), mode=rec.mode,
                             evidence=list(rec.evidence), final_files=final_files, found_by=found_by,
                             accounted=dict(getattr(self, "_bean_java_accounted", None) or {}) or None,
                             web_xml_replaced=pk.upgrade_replaced_web_xml(getattr(report, "upgrade", None)),
                             replaced_files=pk.upgrade_replaced_files(getattr(report, "upgrade", None))
                             | frozenset(getattr(self, "_removed_jar_paths", ())))
            notes = list(out.notes) + ([origin_note] if origin_note else [])
            out = out.model_copy(update={"asis_adjustments": list(rec.asis_adjustments), "asis_jdk": rec.asis_jdk,
                                         "asis_from": rec.asis_from, "migration_jdk": rec.migration_jdk,
                                         "asis_setting": rec.asis_setting, "asis_home_jdk": rec.asis_home_jdk,
                                         "asis_jdk_failed": dict(rec.asis_jdk_failed),
                                         "notes": notes[:50]})
            try:
                (logs_dir(self.ws) / pk.RESULT_FILE).write_text(json.dumps(
                    {"artifacts": idx.artifacts, "found_by": found_by,
                     "missing": [{"kind": m.kind, "path": m.path} for m in out.missing]},
                    indent=1, ensure_ascii=False), encoding="utf-8")
            except OSError as e:
                log.warning("packaging check: %s not written: %s", pk.RESULT_FILE, e)
        except Exception as e:  # noqa: BLE001 - 비교가 실패해도 실행 결과는 그대로다
            log.warning("packaging check (result side) failed: %s: %s", type(e).__name__, e)
            out = rec.model_copy(update={"state": "unknown",
                                         "why": pk.unknown_why(pk.UNKNOWN_RESULT_READ, f"{type(e).__name__}: {e}")})
        self._packaging_record(report, out)

    def _final_origins(self) -> dict[str, str] | None:
        """결과 트리의 파일마다 올린 프로젝트의 원래 파일을 반환한다. 코드 변경 화면과 같은 규칙이다.
        정하지 못하면 None을 반환한다. 예외를 던지지 않는다."""
        try:
            from sbmig.report.codediff import CONTENT_LIMIT, compute_origins
            ws = self.ws

            def keep(es: dict) -> dict:
                # 코드 변경 화면과 같게 빌드 결과물과 무시된 파일은 뺀다
                return {p: v for p, v in es.items() if not ws.is_build_output(p) and not ws.is_ignored(p)}
            base_fn = getattr(ws, "base_commit", None)
            base = base_fn() if callable(base_fn) else ws.first_commit()
            asis = keep(ws.tree_entries(base))
            committed = ws.tree_entries(ws.head())
            final = {p: v for p, v in keep(ws.tree_entries(ws.snapshot_tree())).items() if p in committed}
            origins, _deleted, _enc = compute_origins(asis, final, lambda shas: ws._cat_blobs(shas, CONTENT_LIMIT),
                                                      tuple(getattr(ws, "encoding_candidates", ()) or ()))
            return dict(origins)
        except Exception as e:  # noqa: BLE001 - 원래 파일을 정하지 못해도 실행은 계속한다
            log.warning("the origin of the final files could not be computed: %s: %s", type(e).__name__, e)
            return None

    def _finalize_normalization(self, report: RunReport) -> None:
        """정규화가 통과한 실행의 인수인계 줄을 기록과 결과 트리로 쓴다. 예외를 던지지 않는다.

        Lines name upload paths and result paths only (`sbmig.loop.normalize_step.finalize_lines`)."""
        if getattr(self._normalization, "state", "") != "normalized":
            return
        from sbmig.loop.normalize_step import finalize_lines
        finalize_lines(self, report, self._final_origins())

    def _packaging_final_files(self, sources: set[str], cap: int) -> tuple[dict[str, list[tuple[Any, ...]]], str]:
        """원래 프로젝트 파일마다 그 파일에서 온 최종 트리의 파일, 그 sha256, Maven이 산출물에 넣는 자리를 반환한다.
        (사전, 메모)이다.
        같은 경로에 남은 파일과 코드 변경 화면이 정하는 원래 파일(``codediff.compute_origins``)을 쓴다.
        빌드 밖에 남긴 파일은 넣지 않는다. 원래 파일을 정하지 못하면 같은 경로만 보고 메모를 남긴다."""
        note = ""
        found = self._final_origins()
        if found is None:
            note = "moved files were not followed (the origin of the final files could not be computed)"
            origins = {s: s for s in sources if (self.ws.root / s).is_file()}
        else:
            origins = found
        import hashlib

        from sbmig.analyze.packaged import mapped_paths, maven_roots, module_of
        from sbmig.analyze.pom_parser import find_pom_files
        pom_dirs = {posixpath.dirname(p) for p in find_pom_files(self.ws)}
        roots: dict[str, list[tuple[str, str, str]]] = {}
        out: dict[str, list[tuple[str, str, list[tuple[str, str]]]]] = {}
        # 정규화로 옮긴 파일은 목록에 새 자리로 적혀 있다. 원래 트리의 자리를 새 자리로 읽는다
        renamed: dict[str, list[str]] = {}
        norm = self._normalization if getattr(self._normalization, "state", "") == "normalized" else None
        for pair in [*(getattr(norm, "moved", None) or []), *(getattr(norm, "copied", None) or [])]:
            renamed.setdefault(str(pair.get("source", "")), []).append(str(pair.get("target", "")))
        pairs = [(fp, new) for fp, origin in origins.items() for new in renamed.get(origin, [origin])]
        for final_path, origin in pairs:
            if origin not in sources or self.ws.is_outside_build(final_path):
                continue
            sha = ""
            try:
                p = self.ws.root / final_path
                if p.is_file() and p.stat().st_size <= cap:
                    sha = hashlib.sha256(p.read_bytes()).hexdigest()
            except OSError:
                sha = ""
            # 이 파일을 Maven이 산출물의 어디에 넣는지 그 모듈의 리소스 폴더와 웹 루트로 정한다
            mod = module_of(final_path, pom_dirs)
            mapped: list[tuple[str, str]] = []
            if mod is not None:
                if mod not in roots:
                    roots[mod] = maven_roots(self.ws.root, f"{mod}/pom.xml" if mod else "pom.xml")
                mapped = mapped_paths(final_path, roots[mod])
            out.setdefault(origin, []).append((final_path, sha, mapped))
        return out, note

    def _packaging_record(self, report: RunReport, rec: PackagingCheck) -> None:
        """원래 산출물과 결과 산출물을 비교한 기록을 보고서, 저널, 로그에 남긴다.
        결과에서 빠진 파일이 있으면(``missing``) 플래그도 붙인다."""
        from sbmig.analyze.packaged import FLAG, SKIP_NOT_FINISHED
        if rec.state == "skipped" and not rec.why:
            rec = rec.model_copy(update={"why": SKIP_NOT_FINISHED})   # 비교 단계에 닿지 못한 기록이다
        report.packaging = rec
        if rec.state == "missing":
            self._flag(FLAG)
        self.ws.journal({"event": "packaging_check", "side": "result", "state": rec.state, "why": rec.why,
                         "mode": rec.mode, "counts": rec.counts, "evidence": rec.evidence,
                         "asis_artifacts": rec.asis_artifacts, "result_artifacts": rec.result_artifacts,
                         "missing_listed": len(rec.missing),
                         **({"asis_jdk": rec.asis_jdk} if rec.asis_jdk is not None else {})})
        log.info("packaging check: %s%s", rec.state, f" ({rec.why})" if rec.why else "")

    # ------------------------------------------------------------------ 사전 점검
    def _preflight(self, report: RunReport) -> None:
        """사전 점검을 한다. 결과는 저널 ``preflight`` 한 줄과 후속 조치로 남긴다.
        - ``build.settings_file``이 없거나 비어 있으면 플래그 ``settings-not-found``를 붙이고 바로 끝낸다
        - Maven이 실행되는지 본다. JAVA_HOME 문제와 Maven이 없는 경우를 구분한다
        - Maven의 Java가 ``build.require_java_major``(21)인지 본다
        - 사내 parent 설정이 채워졌는지 본다"""
        checks: dict[str, Any] = {}
        # build.settings_file이 없거나 비어 있으면 모든 Maven 호출이 실패한다. Maven을 호출하기 전에 멈춘다
        problem = self._settings_file_problem()
        if problem is not None:
            state, path = problem
            if state == "empty":
                self._settings_problem = (f"Maven settings file is empty: {path} (build.settings_file) — copy the "
                                          "settings.xml there and rerun")
            else:
                self._settings_problem = (f"Maven settings file not found: {path} (build.settings_file) — put the "
                                          "settings.xml there and rerun")
            report.flags.append("settings-not-found")
            log.error("preflight: %s", self._settings_problem)
            self.ws.journal({"event": "preflight", "settings_file": f"{state} ({path})"})
            return
        if self._build_runner is None:
            try:
                avail = lazy_attr("sbmig.build", "maven_available", "C (build)")
                try:
                    res = avail(self.cfg)
                except TypeError:
                    res = avail()
                # 실제 구현은 (ok, detail)을, 테스트 가짜 구현은 bool을 반환한다. 튜플은 늘 참이라서 나눠서 본다
                ok, detail = (bool(res[0]), str(res[1] or "")) if isinstance(res, tuple) else (bool(res), "")
                checks["mvn"] = ok
                if detail:
                    checks["mvn_detail"] = detail
                if not ok:
                    report.flags.append("mvn-not-found")
                    if _JAVA_HOME_PROBLEM_RE.search(detail):     # Maven은 있는데 Java를 찾지 못한 경우
                        self._mvn_java_problem = " ".join(detail.split())[:200]
                        report.manual_followups.append(
                            f"'{self.cfg.build.mvn}' cannot start: {self._mvn_java_problem} — set build.java_home "
                            f"(or JAVA_HOME) to a JDK {self._java_major_wanted()} home ({self._java_home_text()}); "
                            "every build below would fail")
                    else:
                        report.manual_followups.append(f"'{self.cfg.build.mvn}' is not runnable"
                                                       + (f" ({detail})" if detail else "")
                                                       + ": install Maven or set build.mvn; every build below will "
                                                         "fail")
                else:
                    self._check_java_major(report, detail, checks)
            except MissingComponentError as e:
                checks["mvn"] = f"unknown ({e})"
        parent = self.cfg.artifacts.parent
        if not parent.group_id or not parent.artifact_id or "CHANGE" in parent.group_id.upper():
            checks["artifacts.parent"] = "not configured"
            report.manual_followups.append("artifacts.parent is not configured: pass the company artifacts yml "
                                           "with --config")
        else:
            checks["artifacts.parent"] = f"{parent.key}:{parent.version or '-'}"
        for name in ("boot_parent", "comp_parent"):               # 모듈 역할 parent
            spec = getattr(self.cfg.artifacts, name, None)
            if spec is not None:
                checks[f"artifacts.{name}"] = f"{spec.key}:{spec.version or '-'}"
        checks["java_home"] = self.cfg.build.java_home or "(inherited)"
        if isinstance(checks.get("java_major"), int):
            self._migration_java_major = int(checks["java_major"])
        if self._flow != FLOW_REMEDIATION:
            self._check_asis_jdk(checks)
        self.ws.journal({"event": "preflight", **checks})
        if self._build_runner is None:
            self._check_http_blocker()

    def _check_asis_jdk(self, checks: dict[str, Any]) -> None:
        """``build.asis_java_home``을 쓸 수 있는지 본다. 쓸 수 없으면 경고 한 줄만 남기고 이관 JDK로 진행한다.
        설정이 없으면 아무것도 하지 않는다. 예외를 던지지 않는다.

        docs/INTERFACES.md "v2.1z-dc". The Maven check (`mvn -v` with that JAVA_HOME) runs only with real Maven;
        an injected build runner gets the folder checks and the `release` file. Journal: `preflight` key
        `asis_java_home` (`<home> (Java <n>)` or `unusable: <why>`), only when the setting is set."""
        from sbmig.build import asis_jdk
        run_mvn = None
        if self._build_runner is None:
            try:
                run_mvn = lazy_attr("sbmig.build", "maven_available", "C (build)")
            except MissingComponentError:
                run_mvn = None
        found = asis_jdk.check(self.cfg, run_mvn=run_mvn)
        if found is None:
            return
        if isinstance(found, asis_jdk.Problem):
            self._asis_setting = "unusable"
            checks["asis_java_home"] = f"unusable: {found.why}"
            log.warning("preflight: WARNING %s=%s cannot be used: %s; the builds of the project as uploaded use the "
                        "migration's JDK", asis_jdk.SETTING, asis_jdk.configured(self.cfg), found.why)
            return
        self._asis_jdk = found
        self._asis_setting = "usable"
        checks["asis_java_home"] = f"{found.home} (Java {found.major})"
        log.info("preflight: %s=%s (Java %d): used for the builds of the project as uploaded when its Java level is "
                 "%d or lower", asis_jdk.SETTING, found.home, found.major, found.major)

    def _check_http_blocker(self) -> None:
        """Maven settings의 차단용 미러가 ``http://`` 저장소를 가로채면 경고 한 줄과 저널을 남긴다.
        그 저장소에서 받을 게 없을 수도 있으니 중단하지는 않는다.
        Maven이 실제로 거부하면 그때 ``BuildFixLoop.http_blocked_abort``가 중단한다.

        Reads user + global settings (`sbmig.build.env_errors.active_http_blockers`); journal
        `maven_http_blocker_active`."""
        try:
            from sbmig.build.env_errors import active_http_blockers
            found = active_http_blockers(self.cfg, self.ws.root)
        except Exception as e:  # noqa: BLE001 - 사전 점검 때문에 실행이 실패하지 않게 한다
            log.debug("http blocker preflight: %s", e)
            return
        if not found:
            return
        repos = ", ".join(f"{b.repo_id} ({b.url})" for b in found)
        mirrors = ", ".join(dict.fromkeys(f"{b.mirror_id} from {b.mirror_origin}" for b in found))
        log.warning("preflight: Maven's HTTP blocker covers %s (mirror %s) — Maven >= 3.8.1 will refuse to download from it; "
                    "if the build needs it, the run stops: use an https URL or override the mirror in the settings.xml",
                    repos, mirrors)
        self.ws.journal({"event": "maven_http_blocker_active",
                         "repositories": [{"id": b.repo_id, "url": b.url, "declared": b.declared, "mirror": b.mirror_id,
                                           "mirror_origin": b.mirror_origin} for b in found]})

    _mvn_java_problem = ""
    _jdk_problem = ""
    _settings_problem = ""

    def _settings_file_problem(self) -> tuple[str, str] | None:
        """``build.settings_file``에 문제가 있으면 (``missing`` 또는 ``empty``, 경로)를 반환한다.
        파일을 읽을 수 없으면 missing, 비어 있으면 empty다. 설정하지 않았거나 내용이 있으면 None을 반환한다.

        The path is the absolute one Maven would get as `-s`. In the cluster the file is a plain file the
        operator copies onto the data volume, so an empty file means it was created and never filled. Unset =
        Maven's default settings (as on a PC)."""
        value = self.cfg.build.settings_file
        if value is None or not str(value).strip() or str(value).strip().lower() == "null":
            return None
        path = Path(str(value).strip()).expanduser().absolute()
        try:
            if path.is_file() and os.access(path, os.R_OK):
                return ("empty", str(path)) if path.stat().st_size == 0 else None
        except OSError:
            pass
        return ("missing", str(path))

    def _java_major_wanted(self) -> int:
        return int(getattr(self.cfg.build, "require_java_major", 0) or 0) or 21

    def _java_home_text(self) -> str:
        import os
        home = self.cfg.build.java_home or os.environ.get("JAVA_HOME") or ""
        return (f"build.java_home={home}" if self.cfg.build.java_home else
                f"JAVA_HOME={home}" if home else "JAVA_HOME not set: mvn uses the java on PATH")

    def _check_java_major(self, report: RunReport, detail: str, checks: dict[str, Any]) -> None:
        """``mvn -v``의 Java가 ``build.require_java_major``(21)가 아니면 플래그 ``jdk-not-21``을 붙인다.
        그대로 두면 모든 빌드가 수정 루프로는 고칠 수 없는 이유로 실패한다. 그래서 접수 단계가 바로 중단한다.
        버전을 읽을 수 없으면 검사하지 않는다."""
        want = int(getattr(self.cfg.build, "require_java_major", 0) or 0)
        m = _JAVA_VERSION_RE.search(detail or "")
        if want <= 0 or m is None:
            return
        ver = m.group("v").strip(".,")
        parts = re.split(r"[._+-]", ver)
        try:
            major = int(parts[1]) if parts[0] == "1" and len(parts) > 1 else int(parts[0])
        except ValueError:
            return
        checks["java_major"] = major
        if major == want:
            return
        rt = _JAVA_RUNTIME_RE.search(detail or "")
        where = f"runtime {rt.group('home').strip()}" if rt else self._java_home_text()
        # 중단 후속 조치에 그대로 들어가는 한 줄
        self._jdk_problem = (f"Maven runs on Java {ver} ({where}), not Java {want}: set build.java_home (or JAVA_HOME) "
                             f"to a JDK {want} home and rerun")
        report.flags.append("jdk-not-21")
        log.error("preflight: %s", self._jdk_problem)

    # ------------------------------------------------------------------ 단계 묶음
    def _run_phase(self, pr: PhaseResult, items: list[tuple[int, PlanStep]]) -> None:
        """묶음 안의 단계를 차례로 실행한다. 로그에는 단계마다 그 단계의 태그가 붙는다.
        어떤 단계가 묶음을 중단시키면 나머지 단계는 건너뛴다.
        검증 묶음은 최종 빌드가 모두 성공했을 때만 성공이다."""
        aborted = False
        loop_ran = False
        for idx, step in items:
            if aborted:
                pr.notes.append(f"step {step.id} skipped: phase aborted")
                continue
            self.ws.journal({"event": "step_start", "step": step.id, "kind": step.kind.value,
                             "phase": step.phase.value, "target": step.target})
            with stage(step_stage(step)):
                ok, aborted = self._run_step(pr, step, aborted)
            self.ws.journal({"event": "step_end", "step": step.id, "ok": bool(ok)})
            if self.loop is not None and self.loop.aborted:
                pr.ok = False
                break
            loop_ran = loop_ran or step.kind == StepKind.BUILD_FIX_LOOP
        if pr.phase == Phase.VERIFY:
            pr.ok = pr.build_ok = bool(self._verify_results) and all(r.ok for r in self._verify_results)
        elif not loop_ran and pr.ok:
            pr.build_ok = False

    def _run_step(self, pr: PhaseResult, step: PlanStep, aborted: bool) -> tuple[Any, bool]:
        """계획 단계 하나를 종류에 맞게 실행하고 (성공했는지, 묶음을 중단할지)를 반환한다.
        레시피 id를 찾지 못하거나 재구성이 실패하면 묶음을 중단한다. 선택 아티팩트 버전 올리기는 실패해도 계속한다.
        묶음이 중단되어도 최종 빌드는 실행된다."""
        ok: Any = True
        if step.kind == StepKind.OPENREWRITE:
            ok = self._step_rewrite(pr, step)
            if ok is None:          # 레시피 id가 없으면 설정이나 코드 오류다
                aborted, ok = True, False
                pr.ok = False
        elif step.kind == StepKind.REVIEW:
            ok = self._step_review(pr, step)
        elif step.kind == StepKind.BUILD_FIX_LOOP:
            # 중간 수정 루프. 계획기는 만들지 않지만 직접 만든 계획에는 있을 수 있다
            ok = self._step_loop(pr, step)
            pr.ok = ok
        elif step.kind in (StepKind.RESTRUCTURE, StepKind.MSA_POM):
            ok = self._step_restructure(pr, step)
            if not ok and self._step_mode(step) in NON_FATAL_RESTRUCTURE_MODES:
                pr.notes.append(f"{step.id}: failed — continuing with the rest of the {step.phase.value} phase")
            elif not ok:
                aborted = True
                pr.ok = False
        elif step.kind == StepKind.BUILD and step.phase != Phase.VERIFY:
            ok = self._step_compile(pr, step)
        elif step.kind == StepKind.BUILD:
            ok = self._step_verify(pr, step)
        return ok, aborted

    def _flush_notes(self, pr: PhaseResult) -> None:
        if self._pending_notes:
            pr.notes.extend(self._pending_notes)
            self._pending_notes = []

    def _step_rewrite(self, pr: PhaseResult, step: PlanStep) -> Optional[bool]:
        """변환 단계를 실행한다. 계획된 레시피를 OpenRewrite 한 번에 모두 실행하고 ``rewrite: <step>``로 커밋한다.
        - 레시피가 Maven 메타데이터를 받지 못해 ``4.0.x`` 같은 버전 문자열을 남기면 되돌리고 한 번 다시 시도한다
        - 사내 부모의 as-is 버전이 저장소에 없어 실패하면 설정 버전으로 맞추고 한 번 더 실행한다
        - 그 밖의 실패는 기록하고 계속한다. 실제 문제는 빌드에서 드러난다
        레시피 id를 찾지 못하면 설정 오류다. None을 반환해서 묶음을 중단한다."""
        self._flush_notes(pr)
        if self.budget.time_exceeded():
            pr.notes.append(f"{step.id} skipped: run time budget exhausted")
            self._flag("time-budget-exhausted")
            self._recipes_missing = self._recipes_missing or "time budget exhausted"
            return True
        # 선언한 인코딩과 실제 바이트가 다른 pom이 있으면 OpenRewrite 변환 전체가 실패한다. 레시피보다 먼저 바로잡는다
        self._correct_pom_encodings(pr, step)
        if self.reduced_scope:
            # 레시피가 MS949 / EUC-KR 소스를 UTF-8로 읽다가 건너뛰지 않게, OpenRewrite보다 먼저 인코딩을 기록한다
            self._write_encodings_reduced(pr, step)
        if not step.recipes:
            return True
        runner = self.rewrite_runner
        pre = self.ws.head()
        clean_before = self._dry_run or not self.ws.is_dirty()
        res = self._run_rewrite_once(runner, step)
        # 레시피가 Maven 메타데이터를 받지 못하면 `4.0.x` 같은 버전 문자열이 그대로 남는다
        unresolved = self._unresolved_versions(res)
        if unresolved and self.cfg.openrewrite.download_retry > 0 and clean_before:
            wait_s = max(0, int(self.cfg.openrewrite.download_retry_wait_s))
            self.ws.revert_to(pre)                 # 반쯤 해석된 결과를 버리고 실행 전 상태로 되돌린다

            self.ws.journal({"event": "rewrite_unresolved_versions", "step": step.id, "poms": unresolved,
                             "retry": True, "wait_s": wait_s, "log": res.log_path})
            log.warning("%s: literal versions left after the rewrite (%s) → retrying once in %ss", step.id,
                        self._fmt_unresolved(unresolved), wait_s)
            if wait_s:
                getattr(self, "_sleep", time.sleep)(wait_s)
            res = self._run_rewrite_once(runner, step)
            unresolved = self._unresolved_versions(res)
        if unresolved:
            self._report_unresolved_versions(pr, step, res, unresolved)
        # Maven의 HTTP 차단 미러에 막혔으면 부모 버전을 맞추거나 다시 시도해도 풀리지 않는다. 아래에서 실행을 중단한다
        http_blocked = not res.ok and self._http_blocked_text(res)
        # 사내 부모 g:a의 as-is 버전이 저장소에 없어서 실패했으면, 설정 버전으로 맞추고 LLM 없이 한 번 더 실행한다
        # 프레임워크 프로젝트는 부모 pom을 그대로 두니 맞추지 않는다
        if not res.ok and not self._dry_run and not http_blocked and not self.reduced_scope:
            res = self._align_asis_parent_and_retry(pr, step, res, pre, clean_before)
        pr.rewrite_results.append(res)
        if res.ok and not self._dry_run:
            self._recipes_applied += [r for r in (res.recipes or []) if r not in self._recipes_applied]
        sha = None
        if not self._dry_run and self.ws.is_dirty():
            sha = self.ws.commit(f"rewrite: {step.id}")
        rung = str(getattr(res, "rung", "") or "")
        tolerated = [str(t) for t in (getattr(res, "tolerated", None) or [])]
        self.ws.journal({"event": "rewrite", "step": step.id, "ok": res.ok, "recipes": res.recipes,
                         "changed_files": len(res.changed_files), "commit": sha if sha != pre else None,
                         "error": res.error, "log": res.log_path, "dry_run": self._dry_run, "rung": rung,
                         "tolerated": tolerated, "tried": [str(t) for t in (getattr(res, "tried", None) or [])]})
        if res.ok and rung and rung != "forked":
            # 뒤 단계에서 성공한 변환도 온전한 변환이다. 플래그와 인수인계 줄 없이 로그 한 줄만 남긴다
            # 임시 저장소 경로는 저널에 있으니 로그 줄에는 넘긴 속성만 쓴다
            shown = [t for t in tolerated if not t.startswith("maven.repo.local")]
            log.info("%s: the automatic conversion ran with %s%s", step.id, REWRITE_RUNG_WORDS.get(rung, rung),
                     f" ({' '.join('-D' + t for t in shown)})" if shown else "")
        if getattr(res, "parse_problems", None):
            self._report_parse_problems(pr, step, res)
        if res.ok and self.reduced_scope:
            self._restore_scopes_reduced(pr, step)
        if not res.ok and http_blocked and self.loop is not None:
            self.loop.http_blocked_abort(pr, step.phase, res, 0, where=step.id)
            return True
        if not res.ok:
            err = res.error or "OpenRewrite run failed"
            self._check_parent_in_rewrite(pr, step, err)
            if _MISSING_RECIPE_RE.search(err):
                pr.notes.append(f"{step.id}: recipe id not found — {err} (programming/config error, phase aborted)")
                return None
            pr.notes.append(f"{step.id}: OpenRewrite failed ({err}); continuing — the build will show the real "
                            "problem")
            pr.remaining_errors.append(BuildError(kind=ErrorKind.REWRITE, message=err[:500], raw=err,
                                                  module=step.target))
            self._note_rewrite_failed(step, err, res)
        return True

    @staticmethod
    def rewrite_rungs(res: Any) -> list[str]:
        """이 결과까지 실행한 레시피 실행 방식의 이름을 순서대로 반환한다. 같은 이름은 한 번만 넣는다.

        From `RewriteResult.tried` ("<rung>: <reason>" items) then `rung`; empty for a result without them."""
        names = [str(t).split(":", 1)[0].strip() for t in (getattr(res, "tried", None) or [])]
        names.append(str(getattr(res, "rung", "") or "").strip())
        return list(dict.fromkeys(n for n in names if n))

    @classmethod
    def rewrite_tried_clause(cls, res: Any) -> str:
        """OpenRewrite 변환이 실패했을 때 어떤 실행 방식들을 시도했는지 인수인계 줄에 덧붙일 구절을 만든다.
        시도한 방식이 두 가지보다 적으면 빈 문자열이고, 덧붙이지 않는다.

        Shape: `; tried: the forked run, compile errors tolerated, runNoFork with the project's own modules staged`
        (`REWRITE_RUNG_WORDS`, unknown names as they are). Contract docs/INTERFACES.md "v2.1z-cr"."""
        rungs = cls.rewrite_rungs(res)
        if len(rungs) < 2:
            return ""
        return "; tried: " + ", ".join(REWRITE_RUNG_WORDS.get(r, r) for r in rungs)

    def _note_rewrite_failed(self, step: PlanStep, err: str, res: Any = None) -> None:
        """OpenRewrite가 실패했지만 실행은 계속할 때, 플래그 ``rewrite-failed``와 저널을 남긴다.
        인수인계 줄은 마무리 단계에서 ``_rewrite_failed_followup``이 쓴다. 이미 중단된 실행이면 건너뛴다.
        원인은 마지막 실행 방식의 실패이고, 방식을 여럿 시도했으면 그 목록을 한 구절로 붙인다.

        Not for the aborting cases (missing recipe id, HTTP blocker, parent not found). Journal
        `rewrite_failed {step, sets, reason, rungs}` (`reason` = the last rung's, without the clause). A reduced
        run with this flag is not a success (`build_succeeded`). Contracts `v2.1z-ay`, `v2.1z-cr`."""
        self._recipes_missing = self._recipes_missing or "the recipes failed"
        flags = list(self.report.flags if self.report is not None else []) + \
            (list(self.loop.flags) if self.loop is not None else [])
        if _aborted(flags):
            return
        from sbmig.rewrite.failure import FLAG, clean_reason, recipe_set_names
        sets = recipe_set_names([r.id for r in step.recipes], self.cfg)
        reason = clean_reason(err, roots=[str(self.ws.root), str(self.ws.run_dir)])
        clause = self.rewrite_tried_clause(res)
        self._rewrite_failures.append((step.id, sets, reason + clause))
        self._flag(FLAG)
        self.ws.journal({"event": "rewrite_failed", "step": step.id, "sets": sets, "reason": reason,
                         "rungs": self.rewrite_rungs(res)})
        log.warning("%s: the automatic conversion failed (%s): %s%s", step.id, ", ".join(sets), reason, clause)

    def _rewrite_failed_followup(self, report: RunReport) -> None:
        """변환이 실패한 실행의 인수인계 줄을 ADF 줄과 소스 없는 reactor 줄 바로 뒤에 넣는다.
        적용하지 못한 레시피 세트는 모두 넣고, 사유는 첫 번째 것만 쓴다.

        Goes before the framework no-fix-loop line."""
        if not self._rewrite_failures:
            return
        from sbmig.rewrite.failure import rewrite_failed_followup
        sets = list(dict.fromkeys(s for _, names, _ in self._rewrite_failures for s in names))
        line = rewrite_failed_followup(sets, self._rewrite_failures[0][2])
        if line not in report.manual_followups:
            report.manual_followups.insert(self._first_lines_end(report), line)

    def _correct_pom_encodings(self, pr: PhaseResult, step: PlanStep) -> None:
        """XML 선언과 실제 바이트의 인코딩이 다른 pom을 OpenRewrite 실행 전에 맞추고 커밋한다.
        ``layout.legacy_context.correct_pom_encoding``이 꺼져 있으면 아무것도 하지 않는다.
        dry-run이면 메모만 남긴다.
        예외를 던지지 않는다.

        Runs at the start of every `transform.rewrite` (idempotent). `sbmig.restructure.pom_charset.
        correct_pom_encodings`; flag `pom-encoding-corrected`, journal `pom_encodings`, one hand-over line,
        one error-list entry per pom (`seen = transform`). Contract `v2.1z-ay`."""
        from sbmig.core.config import LegacyContextConfig
        switches = getattr(self.cfg.layout, "legacy_context", None) or LegacyContextConfig()
        if not bool(getattr(switches, "correct_pom_encoding", True)):
            return
        try:
            from sbmig.restructure.pom_charset import FLAG, correct_pom_encodings, handover_line
            out = correct_pom_encodings(self.ws, write=not self._dry_run)
            if not out.fixes:
                return
            if self._dry_run:
                pr.notes.append(f"{step.id}: dry-run → pom encodings not corrected: "
                                + ", ".join(f.pom for f in out.fixes))
                return
            if self.ws.is_dirty():
                self.ws.commit("transform: pom encodings corrected")
            self.ws.journal({"event": "pom_encodings", "step": step.id, "entries": out.entries()})
            self._flag(FLAG)
            for f in out.fixes:
                note = f"{f.pom}: {f.note()}"
                pr.notes.append(note)
                log.info("%s: %s", step.id, note)
                self.errors.add_pom_verify(f.pom, f.note(), "transform")
            line = handover_line(out.fixes)
            if self.report is not None and line not in self.report.manual_followups:
                self.report.manual_followups.append(line)
        except Exception as e:  # noqa: BLE001 - 보조 단계다. 실패해도 남은 문제는 OpenRewrite와 빌드가 보여 준다
            log.warning("%s: pom encoding step skipped: %s: %s", step.id, type(e).__name__, e)
            pr.notes.append(f"{step.id}: pom encodings not corrected ({type(e).__name__}: {e})")

    # 레시피가 maven-metadata.xml을 읽지 못했을 때 pom에 남기는 버전 문자열
    UNRESOLVED_VERSIONS_FLAG = "rewrite-unresolved-versions"
    _POM_VALUE_RE = re.compile(r"<([\w.\-]+)>([^<>]*)</\1>")
    _UNRESOLVED_VERSION_RE = re.compile(r"^(?:\d+(?:\.\d+)*\.x|latest\.(?:release|integration|patch))$")

    @staticmethod
    def _fmt_unresolved(unresolved: dict[str, list[str]]) -> str:
        return "; ".join(f"{p}: {', '.join(vs)}" for p, vs in unresolved.items())

    def _run_rewrite_once(self, runner: Any, step: PlanStep) -> Any:
        """변환 단계의 OpenRewrite 레시피를 한 번 실행하고 실행기의 결과를 반환한다. 재시도는 호출하는 쪽이 정한다."""
        # 형제 모듈은 aggregator 루트에서 실행해야 의존성이 해석된다. 그래서 reactor 인자를 만든다
        from .fixloop import build_target_args
        module, reactor_args = build_target_args(self.profile, step.target)
        kwargs = dict(dry_run=self._dry_run, label=step.id)
        # 계획이 정한 레시피 버전(자리표시자: 값)을 실행기에 넘긴다. 받지 않는 실행기에는 넘기지 않는다
        if takes_keyword(runner.run, "recipe_versions"):
            kwargs["recipe_versions"] = (step.params or {}).get("recipe_versions") or {}
        # 실행기가 extra_args를 받는지는 시그니처로 미리 본다. 실행 중 TypeError 때문에 Maven을 두 번 실행하지 않는다
        if takes_keyword(runner.run, "extra_args"):
            return runner.run(list(step.recipes), module=module, extra_args=reactor_args, **kwargs)
        return runner.run(list(step.recipes), module=step.target, **kwargs)

    def _unresolved_versions(self, res: Any) -> dict[str, list[str]]:
        """rewrite가 바꾼 pom에 ``4.0.x``, ``latest.release`` 같은 버전 문자열이 남았으면 pom 경로별로 반환한다.
        실행기가 바뀐 파일을 알려 주지 않으면 모든 pom을 본다. dry-run이거나 실패한 실행이면 빈 dict를 반환한다."""
        if self._dry_run or not getattr(res, "ok", False):
            return {}
        changed = list(getattr(res, "changed_files", None) or [])
        poms = [p for p in changed if p == "pom.xml" or p.endswith("/pom.xml")] if changed else self.ws.pom_files()
        out: dict[str, list[str]] = {}
        for p in sorted(dict.fromkeys(poms)):
            try:
                text = self.ws.read(p)
            except (OSError, UnicodeDecodeError):
                continue
            found = list(dict.fromkeys(m.group(2).strip() for m in self._POM_VALUE_RE.finditer(text)
                                       if self._UNRESOLVED_VERSION_RE.match(m.group(2).strip())))
            if found:
                out[p] = found
        return out

    def _report_unresolved_versions(self, pr: PhaseResult, step: PlanStep, res: Any,
                                    unresolved: dict[str, list[str]]) -> None:
        """해석되지 않은 버전이 남은 이유를 플래그, 단계 메모, 후속 조치로 남긴다. rewrite 결과는 그대로 둔다.
        무엇이 깨지는지는 빌드에서 드러난다."""
        self.ws.journal({"event": "rewrite_unresolved_versions", "step": step.id, "poms": unresolved,
                         "retry": False, "log": getattr(res, "log_path", None)})
        self._flag(self.UNRESOLVED_VERSIONS_FLAG)
        what = self._fmt_unresolved(unresolved)
        pr.notes.append(f"{step.id}: {self.UNRESOLVED_VERSIONS_FLAG} — the recipe run left literal versions "
                        f"({what}); the build will fail on dependency resolution")
        versions = ", ".join(f"`{v}`" for v in dict.fromkeys(v for vs in unresolved.values() for v in vs))
        fu = (f"the recipe run could not download Maven metadata (proxy / rate limit): literal versions {versions} "
              f"remain in {', '.join(unresolved)} — re-run sbmig later or set the versions by hand")
        if self.report is not None and fu not in self.report.manual_followups:
            self.report.manual_followups.append(fu)

    # OpenRewrite가 파싱하지 못한 파일에는 타입 정보가 필요한 레시피가 적용되지 않는다. 보고서에 알린다
    PARSE_PROBLEMS_FLAG = "rewrite-parse-problems"

    def _report_parse_problems(self, pr: PhaseResult, step: PlanStep, res: Any) -> None:
        """OpenRewrite가 파싱하지 못한 소스 파일을 플래그, 단계 메모, WARNING으로 남긴다.
        전체 이관에서는 그 때문에 생기는 빌드 오류를 수정 스크립트가 고친다.
        사내 프레임워크 실행에서는 그 파일이 변환되지 않은 채 남는다. 직접 확인하라는 후속 조치를 한 줄 남긴다.

        The follow-up names only files no earlier step of this run named (an MSA plan has one rewrite step per
        service), first 5 by name and `+N`; a full run gets no follow-up (its fix loop covers those files).
        `PARSE_PROBLEMS_UNKNOWN` (the log had only the plugin's summary line) is never a file name: it gets its own
        line without a count that names the step's rewrite log (run-dir relative), deduplicated by text.
        Contract: docs/INTERFACES.md "v2.1z-ck"."""
        files = [str(f) for f in (getattr(res, "parse_problems", None) or [])]
        # 접수가 이번 실행에 들지 않는다고 이름을 남긴 pom은 변환할 파일로 다시 알리지 않는다
        left = set(getattr(self, "_unreadable_left_out", None) or ())
        if left:
            dropped = [f for f in files if posixpath.normpath(f.replace("\\", "/")) in left]
            files = [f for f in files if f not in dropped]
            if dropped:
                log.debug("%s: rewrite parse problems on poms left out of the run not reported: %s", step.id,
                          ", ".join(dropped))
            if not files:
                return
        self.ws.journal({"event": "rewrite_parse_problems", "step": step.id, "files": files,
                         "log": getattr(res, "log_path", None)})
        self._flag(self.PARSE_PROBLEMS_FLAG)
        shown = ", ".join(files[:5]) + (f", … (+{len(files) - 5})" if len(files) > 5 else "")
        tail = ("the build shows what follows" if self.no_fix_loop else "the fix scripts cover what the build finds")
        pr.notes.append(f"{step.id}: OpenRewrite could not parse {len(files)} source file(s) ({shown}) — recipes "
                        f"that need type information skipped them; {tail}")
        log.warning("%s: rewrite parse problems in %d file(s): %s", step.id, len(files), shown)
        if not self.reduced_scope or self.report is None:
            return
        # 변환만 하는 실행에서는 건너뛴 파일이 그대로 결과에 남는다. 요청 담당자가 볼 후속 조치로 남긴다
        from sbmig.rewrite.runner import PARSE_PROBLEMS_UNKNOWN
        lines: list[str] = []
        new = [f for f in dict.fromkeys(files) if f != PARSE_PROBLEMS_UNKNOWN and f not in self._parse_problem_files]
        if new:
            self._parse_problem_files.update(new)
            listed = ", ".join(new[:5]) + (f", … (+{len(new) - 5})" if len(new) > 5 else "")
            lines.append(f"OpenRewrite could not read {len(new)} source file(s) ({listed}): the JDK 21 / Jakarta "
                         "recipes skipped them, so they are not converted — check and convert them by hand")
        # 로그에 요약 줄만 있으면 파일 이름을 모른다. 개수 없이 그 단계의 rewrite 로그를 가리킨다
        if PARSE_PROBLEMS_UNKNOWN in files:
            # 보고서를 읽는 사람이 찾을 수 있게 실행 폴더 기준 경로로 쓴다. 로그가 없으면 logs/를 가리킨다
            where = str(getattr(res, "log_path", None) or "").replace("\\", "/")
            base = str(getattr(self.ws, "run_dir", "") or "").replace("\\", "/").rstrip("/")
            if base and where.startswith(base + "/"):
                where = where[len(base) + 1:]
            lines.append(f"OpenRewrite could not read some source files (their names are in the rewrite log "
                         f"`{where or 'logs/'}`): the JDK 21 / Jakarta recipes skipped them, so they are not "
                         "converted — check and convert them by hand")
        for fu in lines:
            if fu not in self.report.manual_followups:
                self.report.manual_followups.append(fu)

    @staticmethod
    def _http_blocked_text(res: Any) -> bool:
        """실패한 OpenRewrite 실행이 Maven의 HTTP 차단 미러에 막혔으면 True를 반환한다. 오류 메시지와 로그를 본다."""
        from sbmig.build.env_errors import http_blocker_hit
        return http_blocker_hit(BuildFixLoop.build_text(res)) is not None

    def _check_parent_in_rewrite(self, pr: PhaseResult, step: PlanStep, err: str) -> None:
        """사내 parent를 찾지 못해 OpenRewrite가 실패했으면 수정 루프와 같은 방식으로 실행을 중단한다.
        - 사내 부모가 선언한 build extension을 받지 못한 경우도 LLM 없이 중단한다
        - 프레임워크 프로젝트는 어떤 부모든 찾지 못하면 중단한다
        - 중단하지 않을 때는 레시피가 실행되지 않았다는 사실만 남긴다

        Abort = configured parent missing, or an as-is version with `openrewrite.unresolvable_asis_parent:
        abort`."""
        keys = self.cfg.artifacts.parent_keys()                # 루트 parent와 boot_parent, comp_parent
        if self.loop is None:
            return
        # 사내 부모가 선언한 build extension을 받지 못하면 Maven이 pom을 읽는 단계에서 실패한다. LLM 없이 중단한다
        m_ext = _BUILD_EXT_IN_TEXT_RE.search(err)
        if m_ext:
            chain = self.loop._chain_extensions()          # 같은 패키지
            key = f"{m_ext.group('g')}:{m_ext.group('a')}"
            coords = f"{key}:{m_ext.group('v')}"
            if chain.get(key) == coords:                   # 부모 체인의 g:a:v와 같을 때만 중단한다. 프로젝트가 정한 버전은 수정 루프가 다룬다
                gav = GAV.parse(coords)
                e = BuildError(kind=ErrorKind.POM_INVALID, message=err.splitlines()[0][:500], raw=err[:2000], artifact=gav,
                               module=step.target)
                br = BuildResult(ok=False, goal="rewrite", command=[], exit_code=1, duration_s=0.0, log_path="", errors=[e])
                self.loop._parent_abort(pr, step.phase, br, 0)   # 같은 패키지
                self._merge_blocked(pr, [it for it in self.blocked.items() if it.reason.value == "parent_not_found"])
            # 확장 실패 메시지 끝의 `@ <parent gav>`는 확장을 선언한 부모다. 아래 parent 검사로 넘기지 않는다
            return
        if not _PARENT_UNRESOLVABLE_RE.search(err):
            return
        from sbmig.restructure.asis_parent import classify_parent_misses
        misses = classify_parent_misses(err, self.cfg, self.ws)
        if self.reduced_scope:
            if misses:
                self._reduced_parent_abort(pr, step, err, misses)
            return
        if not misses and any(k in err for k in keys):
            # Maven 메시지에서 좌표를 읽지 못했어도 사내 부모 g:a가 보이면, 설정 버전을 찾지 못한 것으로 본다
            from sbmig.restructure.asis_parent import classify_gav
            key = next(k for k in keys if k in err)
            misses = [classify_gav(GAV.parse(key), self.cfg, self.ws)]
        policy = getattr(self.cfg.openrewrite, "unresolvable_asis_parent", "align")
        abort = [m for m in misses if m.kind == "configured" or (m.kind == "asis-version" and policy == "abort")]
        if abort:
            m = abort[0]
            e = BuildError(kind=ErrorKind.PARENT_RESOLUTION, message=err.splitlines()[0][:500], raw=err[:2000],
                           artifact=m.gav, signature=f"parent_resolution|{m.coordinates}", module=step.target)
            br = BuildResult(ok=False, goal="rewrite", command=[], exit_code=1, duration_s=0.0, log_path="", errors=[e])
            self.loop._parent_abort(pr, step.phase, br, 0)   # noqa: SLF001 - 같은 패키지
            self._merge_blocked(pr, [it for it in self.blocked.items() if it.reason.value == "parent_not_found"])
            return
        # 중단하지 않을 때(정책 continue, 맞춘 뒤에도 실패, 사내가 아닌 부모)는 레시피를 건너뛴 사실만 남긴다
        for m in misses:
            self._report_rewrite_skipped_parent(pr, step, m)

    def _restore_scopes_reduced(self, pr: PhaseResult, step: PlanStep) -> None:
        """재구성이 없는 실행에서, 레시피가 compile로 바꾼 as-is ``provided`` scope를 되돌리고 커밋한다.
        dry-run이면 메모만 남긴다. 실패해도 메모와 경고만 남긴다. 단계는 실패로 보지 않는다.

        Reduced run only, after a successful `transform.rewrite`; uses `sbmig.restructure.scope_restore` with
        the as-is profile as the source of the as-is scopes. Journal `scopes_restored`, one `pom-verify` entry
        per restored scope (same path as `RestructureResult.scope_restored`). Idempotent (MSA: one call per
        transform step)."""
        if self.profile is None:
            return
        if self._dry_run:
            pr.notes.append(f"{step.id}: dry-run → as-is provided scopes not restored")
            return
        try:
            from types import SimpleNamespace

            from sbmig.core.config import LegacyContextConfig
            from sbmig.restructure import legacy_context as lc
            from sbmig.restructure.scope_restore import project_pom_paths, restore_asis_scopes, scope_note
            switches = getattr(self.cfg.layout, "legacy_context", None) or LegacyContextConfig()
            rules = lc.load_rules(self.cfg.resolve_path(lc.RULES_FILE))
            prof = self.profile
            poms = [*prof.poms, *([prof.root_pom] if prof.root_pom else [])]
            out = restore_asis_scopes(self.ws, poms, project_pom_paths(self.ws), rules.scope_successors,
                                      on=bool(getattr(switches, "restore_asis_scopes", True)))
            if self.report is not None:
                self.report.manual_followups += [f for f in out.followups if f not in self.report.manual_followups]
            if not out.restored:
                return
            if self.ws.is_dirty():
                self.ws.commit("transform: as-is provided scopes restored")
            self.ws.journal({"event": "scopes_restored", "step": step.id, "entries": list(out.restored)})
            pr.notes.append(scope_note(out.restored))
            log.info("%s: %s", step.id, scope_note(out.restored))
            self._pom_verify_entries(SimpleNamespace(scope_restored=list(out.restored)), seen="transform")
        except Exception as e:  # noqa: BLE001 - 보조 단계다. 실패해도 남은 문제는 빌드가 보여 준다
            log.warning("%s: as-is scope restore skipped: %s: %s", step.id, type(e).__name__, e)
            pr.notes.append(f"{step.id}: as-is provided scopes not restored ({type(e).__name__}: {e})")

    def _write_encodings_reduced(self, pr: PhaseResult, step: PlanStep) -> None:
        """재구성이 없는 실행에서, MS949나 EUC-KR 소스가 있는 모듈의 pom에 ``project.build.sourceEncoding``을 기록한다.
        JDK 21 javac의 기본 인코딩이 UTF-8이기 때문이다. 기록하면 커밋한다.
        그대로 두는 부모 pom이 정한 값은 as-is 캡처에서 확인한다.
        dry-run이면 메모만 남긴다. 실패해도 메모와 경고만 남긴다.

        Must run before OpenRewrite: the plugin reads sources with the declared charset, and an MS949 file
        without it is a parse problem the recipes skip. A conflicting parent value becomes a Handover
        sentence. Journal `source_encodings`, one `pom-verify` entry per written pom. Idempotent."""
        if self._dry_run:
            pr.notes.append(f"{step.id}: dry-run → source encodings not written")
            return
        try:
            from types import SimpleNamespace

            from sbmig.core.config import LegacyContextConfig
            from sbmig.restructure.source_encoding import write_source_encodings
            switches = getattr(self.cfg.layout, "legacy_context", None) or LegacyContextConfig()
            out = write_source_encodings(self.ws, self.cfg, on=bool(getattr(switches, "write_source_encoding", True)),
                                         capture=self._asis_effective() or {})
            if self.report is not None:
                self.report.manual_followups += [f for f in out.followups if f not in self.report.manual_followups]
            if not out.written:
                return
            if self.ws.is_dirty():
                self.ws.commit("transform: source encodings written")
            self.ws.journal({"event": "source_encodings", "step": step.id, "entries": list(out.written)})
            for n in out.notes:
                if n not in pr.notes:
                    pr.notes.append(n)
                log.info("%s: %s", step.id, n)
            self._pom_verify_entries(SimpleNamespace(source_encodings_written=list(out.written)), seen="transform")
        except Exception as e:  # noqa: BLE001 - 보조 단계다. 실패해도 남은 문제는 빌드가 보여 준다
            log.warning("%s: source encoding step skipped: %s: %s", step.id, type(e).__name__, e)
            pr.notes.append(f"{step.id}: source encodings not written ({type(e).__name__}: {e})")

    def _reduced_parent_abort(self, pr: PhaseResult, step: PlanStep, err: str, misses: list) -> None:
        """사내 프레임워크 프로젝트에서 부모 pom을 찾지 못하면 LLM 없이 실행을 중단한다.
        이 실행은 부모 pom을 바꾸지 않는다. 저장소에 그 pom이 있어야만 빌드할 수 있다.

        Same record as the fix loop's `_parent_abort`: flag `aborted:parent-not-found`, a `parent_not_found`
        blocked item, `run aborted: …` follow-up, journal `abort`. `openrewrite.unresolvable_asis_parent` is
        not consulted."""
        lp = self.loop
        assert lp is not None
        coords = ", ".join(dict.fromkeys(m.coordinates for m in misses))
        settings = self.cfg.build.settings_file or "default"
        # 업그레이드 단계 전이면 프로젝트 자신의 부모 pom이다. 적용한 뒤에만 업그레이드가 남긴 부모 pom이라고 쓴다
        why = reduced_parent_reason(coords, settings, bool(getattr(getattr(self.report, "upgrade", None), "upgraded",
                                                                   False)))
        errors = [BuildError(kind=ErrorKind.PARENT_RESOLUTION, message=err.splitlines()[0][:500], raw=err[:2000],
                             artifact=m.gav, signature=f"parent_resolution|{m.coordinates}", module=step.target)
                  for m in misses]
        try:
            from sbmig.core.models import BlockReason
            from sbmig.triage.blocked import BlockedCandidate, repositories_in
            c = lp.triager.cluster(errors, self.profile)[0]
            cand = BlockedCandidate(reason=BlockReason.PARENT_NOT_FOUND, errors=errors,
                                    repositories=repositories_in(err), evidence=[errors[0].message[:300]])
            lp._register_blocked(step.phase, 0, c, cand,   # noqa: SLF001 - 같은 패키지
                                 f"blocked: parent_not_found — parent {coords} is not resolvable and a framework project "
                                 "keeps its parent; run aborted")
        except Exception as e:  # noqa: BLE001 - 기록이 실패해도 아래 중단은 해야 한다
            log.warning("parent blocked item not recorded: %s: %s", type(e).__name__, e)
        lp.aborted = why
        lp._flag("aborted:parent-not-found")              # noqa: SLF001 - 같은 패키지
        lp._followup(f"run aborted: {why}")               # noqa: SLF001 - 같은 패키지
        pr.notes.append(f"{step.id}: {why}")
        self.ws.journal({"event": "abort", "phase": step.phase.value, "iteration": 0, "reason": why,
                         "scope": REDUCED_SCOPE, "parents": [m.coordinates for m in misses]})
        log.error("run aborted: %s", why)
        self._merge_blocked(pr, [it for it in self.blocked.items() if it.reason.value == "parent_not_found"])

    REWRITE_SKIPPED_PARENT_FLAG = "rewrite-skipped-asis-parent"
    ASIS_PARENT_ALIGNED_FLAG = "asis-parent-aligned"

    def _report_rewrite_skipped_parent(self, pr: PhaseResult, step: PlanStep, miss: Any) -> None:
        """as-is 부모 pom이 저장소에 없어서 레시피가 실행되지 않았다는 사실을 기록한다. 실행은 중단하지 않는다.
        플래그 ``rewrite-skipped-asis-parent``, 저널, 단계 메모, 인수인계 한 줄을 남긴다."""
        company = miss.kind == "asis-version"
        self.ws.journal({"event": "rewrite_skipped_asis_parent", "step": step.id, "parent": miss.coordinates,
                         "company_parent": company,
                         "policy": getattr(self.cfg.openrewrite, "unresolvable_asis_parent", "align")})
        self._flag(self.REWRITE_SKIPPED_PARENT_FLAG)
        what = (f"the as-is version of the company parent ({miss.spec_name} = {miss.target.coordinates})"
                if company and miss.target is not None else "a parent that is not a company parent")
        pr.notes.append(f"{step.id}: {self.REWRITE_SKIPPED_PARENT_FLAG} — the recipes did not run because the as-is parent "
                        f"`{miss.coordinates}` is not in the repository ({what}); the restructure replaces the parent and "
                        "the fix loop covers what the recipes would have changed")
        log.warning("%s: the recipes did not run — the as-is parent %s is not in the repository (%s)", step.id,
                    miss.coordinates, what)
        from sbmig.restructure.asis_parent import skipped_followup
        fu = skipped_followup(miss)
        if self.report is not None and fu not in self.report.manual_followups:
            self.report.manual_followups.append(fu)

    def _align_asis_parent_and_retry(self, pr: PhaseResult, step: PlanStep, res: Any, pre: Optional[str],
                                     clean_before: bool) -> Any:
        """사내 부모의 as-is 버전을 받지 못해 OpenRewrite가 실패했으면, 설정 버전으로 맞추고 다시 실행한다.
        ``openrewrite.unresolvable_asis_parent: align``일 때만 한다. 다시 실행한 결과를 반환한다.
        맞춘 pom은 커밋하고, 플래그 ``asis-parent-aligned``와 인수인계 한 줄을 남긴다.
        설정 버전도 찾지 못한 부모가 섞여 있거나 바꿀 pom이 없으면 ``res``를 그대로 반환한다.

        Journal `asis_parent_aligned`."""
        policy = getattr(self.cfg.openrewrite, "unresolvable_asis_parent", "align")
        if policy != "align":
            return res
        err = res.error or ""
        if not _PARENT_UNRESOLVABLE_RE.search(err):
            return res
        from sbmig.restructure.asis_parent import align_asis_parent, classify_parent_misses
        misses = classify_parent_misses(err, self.cfg, self.ws)
        asis = [m for m in misses if m.kind == "asis-version"]
        if not asis or any(m.kind == "configured" for m in misses):
            return res
        if clean_before and self.ws.is_dirty():
            self.ws.revert_to(pre)                     # 실패한 실행이 남긴 반쪽 결과는 커밋하지 않는다

        aligned = []
        for m in asis:
            r = align_asis_parent(self.ws, m)
            if not r.poms:
                continue
            old, new = m.gav.version, m.target.version
            sha = self.ws.commit(f"transform: as-is parent {m.gav.key} {old} → {new} (as-is version not in the repository)")
            self.ws.journal({"event": "asis_parent_aligned", "step": step.id, "parent": m.gav.key, "from": old, "to": new,
                             "target": m.target.coordinates, "spec": m.spec_name, "poms": list(r.poms),
                             "properties": dict(r.properties), "commit": sha, "where": "rewrite"})
            log.warning("%s: as-is parent %s:%s is not in the repository → set to the configured %s (%s) in %s; "
                        "OpenRewrite runs once more on the target parent's classpath", step.id, m.gav.key, old,
                        m.target.coordinates, m.spec_name, ", ".join(r.poms))
            aligned.append((m, r))
        if not aligned:
            return res
        self._flag(self.ASIS_PARENT_ALIGNED_FLAG)
        for m, r in aligned:
            how = "".join(f" (property `{p}` in {pom})" for pom, p in r.properties.items())
            pr.notes.append(f"{step.id}: {self.ASIS_PARENT_ALIGNED_FLAG} — the as-is parent `{m.coordinates}` is not in the "
                            f"repository; set to the configured `{m.target.coordinates}` ({m.spec_name}) in "
                            f"{', '.join(r.poms)}{how}; OpenRewrite ran once more")
            from sbmig.restructure.asis_parent import aligned_followup
            fu = aligned_followup(m, r.poms)
            if self.report is not None and fu not in self.report.manual_followups:
                self.report.manual_followups.append(fu)
        return self._run_rewrite_once(self.rewrite_runner, step)

    def _merge_blocked(self, pr: PhaseResult, items: list[BlockedItem]) -> None:
        for it in items:
            if all(b.id != it.id for b in pr.blocked):
                pr.blocked.append(it)

    def _step_compile(self, pr: PhaseResult, step: PlanStep) -> bool:
        """변환 뒤 컴파일 단계(``transform.compile``)를 실행한다. ``mvn clean compile``을 한 번 실행하고 고치지는 않는다.
        나온 오류는 모두 오류 목록(seen ``compile``)에 들어간다. 이후 재구성, 검토, 빌드가 이 목록에서 출발한다.
        컴파일 실패는 예상한 결과라서 단계를 실패로 보지 않는다.

        StepKind.BUILD outside the verify phase; only with `plan.compile_after_rewrite`."""
        self._flush_notes(pr)
        if self._dry_run:
            pr.notes.append(f"{step.id}: dry-run → compile skipped")
            return True
        if self.budget.time_exceeded():
            pr.notes.append(f"{step.id} skipped: run time budget exhausted")
            self._flag("time-budget-exhausted")
            return True
        from .fixloop import build_target_args
        module, extra = build_target_args(self.profile, step.target)
        kw: dict[str, Any] = {"extra_args": extra} if extra else {}
        goal = step.build_goal or COMPILE_GOAL
        label = "compile" + (f"-{step.params['service']}" if step.params.get("service") else "")
        t = self.clock()
        before = _status_paths(self.ws)
        try:
            res = refine_build(self.build_runner.run(goal, module=module, label=label,
                                                     skip_test_compile=bool(self.cfg.build.skip_test_compile), **kw))
            _restore_build_byproducts(self.ws, before)
        except Exception as e:  # noqa: BLE001 - 기록용 단계다. 실제 상태는 검증 빌드가 보여 준다
            log.warning("mvn %s failed to run: %s: %s — the error list starts at the first build", goal,
                        type(e).__name__, e)
            pr.notes.append(f"{step.id}: mvn {goal} could not run ({type(e).__name__}: {e})")
            return True
        finally:
            self._timed("compile", t)
        added = self.errors.add_build(res, "compile", void=bool(res.timed_out), scope=step.target)
        pr.iterations += 1
        pr.iteration_records.append(IterationRecord(phase=step.phase, iteration=pr.iterations, build_ok=res.ok,
                                                    error_count=res.error_count,
                                                    signatures=res.signature_multiset(), build_log=res.log_path))
        if res.ok:
            line = f"mvn {goal}: BUILD SUCCESS → 목록 0건"
        else:
            line = (f"mvn {goal}: {res.error_count} error(s) → 목록에 {added}건 (seen=compile)"
                    + (" — timed out" if res.timed_out else ""))
        log.info("%s", line)
        pr.notes.append(f"{step.id}: {line}")
        self.ws.journal({"event": "compile", "step": step.id, "goal": goal, "target": step.target, "ok": res.ok,
                         "errors": res.error_count, "added": added, "log": res.log_path})
        return True

    def _step_loop(self, pr: PhaseResult, step: PlanStep) -> bool:
        """중간 수정 루프 단계(``StepKind.BUILD_FIX_LOOP``)를 실행한다. 직접 작성한 계획에만 있는 단계다.
        계획기는 이 단계를 만들지 않는다. 수정 루프는 보통 최종 빌드가 실패한 뒤 ``_verify_fix_loop``에서 실행된다."""
        self._flush_notes(pr)
        assert self.loop is not None
        if self.budget.time_exceeded():
            pr.notes.append(f"{step.id} skipped: run time budget exhausted ({self.cfg.loop.max_total_minutes} min)")
            self._flag("time-budget-exhausted")
            return False
        pc = self.cfg.loop.phases.get(step.phase.value)
        goal = step.build_goal or (pc.goal if pc else "compile")
        max_it = step.max_iterations or (pc.max_iterations if pc else 5)
        res = self.loop.run(step.phase, goal, max_it, target=step.target)
        pr.iterations += res.iterations
        pr.attempts += res.attempts
        pr.iteration_records += res.iteration_records
        pr.rewrite_results += res.rewrite_results
        pr.remaining_errors = [e for e in pr.remaining_errors if e.kind == ErrorKind.REWRITE and not res.build_ok] \
            + res.remaining_errors
        pr.build_ok = res.build_ok
        pr.notes += [f"{step.id}: {n}" for n in res.notes]
        self._merge_blocked(pr, res.blocked)
        return res.ok

    def _handoff_restructure(self) -> None:
        """이 실행의 재구성 결과와 모드를 수정 루프에 넘긴다.
        수정 루프는 이것으로 LLM 프롬프트의 "Project after the restructure" 절을 만든다.

        Sets `BuildFixLoop.restructure_results` / `restructure_modes`, the source of
        `FixContext.layout_facts`."""
        if self.loop is not None:
            self.loop.restructure_results = list(self._restructure_results)
            self.loop.restructure_modes = list(self._restructure_modes)

    def _step_restructure(self, pr: PhaseResult, step: PlanStep) -> bool:
        """재구성을 실행하고 ``restructure: <step>``로 커밋한다.
        base-parent 지정, ``{name}-boot`` / ``-back`` / ``-front`` 분할, 필수 아티팩트 추가, 선택 아티팩트 버전 올리기를 한다.
        옮긴 파일은 차단 목록에 알리고, pom 수정마다 ``pom-verify`` 항목을 만든다.
        실패하면 플래그 ``restructure-failed``를 붙인다. 그러면 최종 빌드가 통과해도 성공으로 보지 않는다."""
        self._flush_notes(pr)
        assert self.profile is not None and self.report is not None
        mode = self._step_mode(step)
        if mode == JSP_JAKARTA_MODE:
            return self._step_jsp_jakarta(pr, step)
        if mode == FRAMEWORK_UPGRADE_MODE:
            return self._step_framework_upgrade(pr, step)
        if self._dry_run:
            pr.notes.append(f"{step.id}: dry-run → restructure ({mode}) not applied")
            return True
        pre = self.ws.head()
        try:
            res = self._call_restructurer(mode, dict(step.params))
        except MissingComponentError:
            raise
        except Exception as e:
            log.exception("restructure failed")
            pr.notes.append(f"{step.id}: restructure crashed: {type(e).__name__}: {e}")
            self._reset_restructure(step, pre)
            self._restructure_failed(step, mode, f"{type(e).__name__}: {e}")
            return False
        # 재구성이 실패했으면 남긴 커밋과 변경을 되돌려서 단계 전 상태로 둔다
        if not getattr(res, "ok", True):
            self._reset_restructure(step, pre)
        sha = self.ws.commit(f"restructure: {step.id}") if self.ws.is_dirty() else self.ws.head()
        if sha != pre:
            self._follow_moves(step, pre, sha)
        self._pom_verify_entries(res)
        self.report.manual_followups += [f for f in res.manual_followups if f not in self.report.manual_followups]
        for flag in list(getattr(res, "flags", None) or []):      # web-xml-registered 같은 재구성 플래그
            self._flag(flag)
        pr.notes += res.notes
        self._jsp_jakarta_note(pr, step, res)
        self._restructure_results.append(res)            # 구조 검토의 입력
        if getattr(res, "ok", True):
            # 재구성이 만든 Java 파일은 XML 빈 정의를 옮기는 단계가 애플리케이션 클래스를 찾는 기록이다
            self._bean_java_note_apps(lambda: [str(g) for g in list(getattr(res, "generated_files", None) or [])
                                               if str(g).endswith(".java")])
        self._restructure_modes.append(mode)
        self._restructure_notes += [f"{step.id}: {n}" for n in res.notes]
        merged = list(getattr(res, "merged_modules", None) or [])
        kept_boot = getattr(res, "kept_boot_module", None)
        conflicts = list(getattr(res, "merge_conflicts", None) or [])
        seen = {(c.path, c.kept_from) for c in self.report.merge_conflicts}
        for c in conflicts:
            if (c.path, c.kept_from) not in seen:
                seen.add((c.path, c.kept_from))
                self.report.merge_conflicts.append(c)
        # 모듈을 합칠 때 같은 클래스가 겹치면 먼저 온 것을 남긴다. 버린 쪽 클래스는 LLM에 읽기 전용 참고로 보여 준다
        if self.loop is not None:
            self.loop.merge_conflicts = list(self.report.merge_conflicts)
        self._handoff_restructure()
        ph_files = list(getattr(res, "placeholder_files", None) or [])
        ph_keys = list(dict.fromkeys(getattr(res, "placeholders_written", None) or []))
        self._merge_placeholders(ph_files, ph_keys)
        if ph_files or ph_keys:
            self.ws.journal({"event": "placeholders", "step": step.id, "files": ph_files, "keys": len(ph_keys)})
        summary = (f"{step.id} ({mode}): {len(res.changed_files)} file(s) changed, {res.moved_files} moved, "
                   f"{len(res.generated_files)} generated; mandatory added: {', '.join(res.mandatory_added) or '-'}; "
                   f"optional bumped: {', '.join(res.optional_bumped) or '-'}; placeholders: {len(ph_keys)}")
        pr.notes.append(summary)
        self._restructure_notes.append(summary)
        if merged or kept_boot or conflicts:
            differing = sum(1 for c in conflicts if not c.identical)
            pr.notes.append(f"{step.id}: merged modules: {', '.join(merged) or '-'}; kept boot module: "
                            f"{kept_boot or '-'}; merge conflicts: {len(conflicts)} ({differing} differing)")
        self.ws.journal({"event": "restructure", "step": step.id, "mode": mode, "ok": res.ok,
                         "commit": sha if sha != pre else None, "changed_files": len(res.changed_files),
                         "moved": res.moved_files, "generated": res.generated_files,
                         "mandatory_added": res.mandatory_added, "optional_bumped": res.optional_bumped,
                         "optional_added": list(getattr(res, "optional_added", None) or []),
                         "optional_replaced": list(getattr(res, "optional_replaced", None) or []),
                         "bom_properties_removed": list(getattr(res, "bom_properties_removed", None) or []),
                         "version_properties_removed": list(getattr(res, "version_properties_removed", None) or []),
                         "recipe_versions_dropped": list(getattr(res, "recipe_versions_dropped", None) or []),
                         "bom_imports": list(getattr(res, "bom_imports", None) or []),
                         "parent_manages_spring_boot_effective": getattr(res, "parent_manages_spring_boot_effective",
                                                                         None),
                         "merged_modules": merged, "kept_boot_module": kept_boot,
                         "merge_conflicts": len(conflicts), "error": res.error})
        self._journal_restructure_jars(res)
        if not res.ok:
            pr.notes.append(f"{step.id}: restructure failed: {res.error or 'unknown error'} → skipping the rest of "
                            "the restructure phase (verify still runs)")
            self._restructure_failed(step, mode, res.error or "unknown error")
        return res.ok

    def _step_jsp_jakarta(self, pr: PhaseResult, step: PlanStep) -> bool:
        """재구성 없이 JSP와 태그 파일의 javax EE 이름만 jakarta로 바꾸고 커밋한다. 사내 프레임워크 프로젝트용이다.
        dry-run이거나 ``layout.jsp_jakarta_rename``이 false면 메모만 남긴다. 실패해도 메모만 남기고 True를 반환한다.

        `rename_jsp_files` is called the way the restructurer calls it; no RestructureResult reaches the fix
        loop or a structure review. The report reads the note back through `_jsp_jakarta_note`."""
        from types import SimpleNamespace
        if self._dry_run:
            pr.notes.append(f"{step.id}: dry-run → JSP javax → jakarta not applied")
            return True
        if not getattr(self.cfg.layout, "jsp_jakarta_rename", True):
            pr.notes.append(f"{step.id}: JSP javax → jakarta skipped (layout.jsp_jakarta_rename: false)")
            return True
        try:
            from sbmig.restructure.jsp_jakarta import rename_jsp_files
            out = rename_jsp_files(self.ws)
        except Exception as e:  # noqa: BLE001 - 보조 단계다. 실패해도 남은 문제는 빌드가 보여 준다
            log.warning("JSP javax → jakarta skipped: %s: %s", type(e).__name__, e)
            pr.notes.append(f"{step.id}: JSP javax → jakarta skipped: {type(e).__name__}: {e}")
            return True
        if out.renamed:
            log.info("JSP javax → jakarta: %d file(s), %d reference(s) of %d JSP / tag file(s)",
                     out.files, out.refs, out.scanned)
            if self.ws.is_dirty():
                self.ws.commit("transform: JSP javax → jakarta")
            res = SimpleNamespace(jsp_jakarta_files=out.files, jsp_jakarta_refs=out.refs,
                                  jsp_jakarta_renamed=[f"{rel}: {n}" for rel, n in out.renamed.items()])
            self._jsp_jakarta_note(pr, step, res)
        else:
            pr.notes.append(f"{step.id}: JSP javax → jakarta: nothing to rename ({out.scanned} JSP / tag file(s))")
        if out.failed:
            names = sorted(out.failed)
            pr.notes.append(f"{step.id}: JSP javax → jakarta: {len(names)} file(s) not renamed ({', '.join(names[:3])}"
                            f"{' …' if len(names) > 3 else ''}; see sbmig.log)")
        return True

    def _journal_restructure_jars(self, res: Any) -> None:
        """재구성이 동봉 jar를 어떻게 처리했는지 저널에 남긴다.
        연결한 jar마다 ``bundled_jar_wired``를, 연결하지 않은 jar는 모아서 ``bundled_jars_skipped`` 한 줄을 남긴다.
        프로젝트 정보의 같은 jar에 ``restructure: …`` 메모를 붙여 보고서 표에 나오게 한다. 예외를 던지지 않는다."""
        try:
            wired = list(getattr(res, "jars_wired", None) or [])
            skipped = list(getattr(res, "jars_skipped", None) or [])
            for w in wired:
                self.ws.journal({"event": "bundled_jar_wired", "stage": "restructure", "jar": w.get("path"),
                                 "pom": w.get("pom"), "coordinates": w.get("coordinates"), "scope": w.get("scope"),
                                 "placeholder": bool(w.get("placeholder")), "boot_poms": list(w.get("boot_poms") or [])})
            if skipped:
                self.ws.journal({"event": "bundled_jars_skipped", "jars": skipped})
            marks = {str(w.get("path")): f"restructure: wired ({w.get('scope')})" for w in wired}
            marks.update({str(x.get("path")): f"restructure: {x.get('why')}" for x in skipped if x.get("path") not in marks})
            for j in list(getattr(self.profile, "bundled_jars", None) or []):
                mark = marks.get(j.path)
                if mark and mark not in (j.note or ""):
                    j.note = f"{j.note}; {mark}" if j.note else mark
        except Exception as e:  # noqa: BLE001 - 기록이 실패해도 실행은 계속한다
            log.debug("restructure bundled-jar journal skipped: %s: %s", type(e).__name__, e)

    # ------------------------------------------------------------------ 구조 검토
    def _make_reviewer(self) -> tuple[Any, str]:
        """구조 검토기를 만들어 (검토기, LLM을 쓸 수 없는 이유)를 반환한다. 만들지 못하면 (None, 이유)다.
        주입된 검토기가 없으면 예산이 걸린 LLM으로 ``StructureReviewer``를 만든다.
        KB는 None으로 넘긴다. 검토 기록은 커밋 뒤에 오케스트레이터가 남긴다."""
        llm, why = None, ""
        if self.budget.llm_allowed():
            try:
                llm = _BudgetedLLM(self.llm_client(), self.budget, sink=self._review_usage,
                                   default_model=self.cfg.llm.model)
            except Exception as e:  # noqa: BLE001 - LLM이 없으면 검토기가 skipped로 처리한다
                why = f"no LLM client: {type(e).__name__}: {e}"
                log.info("structure review: %s", why)
        else:
            why = f"LLM budget exhausted ({self.budget.llm_text()})"
        made = self._reviewer
        try:
            if made is not None and not isinstance(made, type) and callable(getattr(made, "review", None)):
                return made, why                    # 인스턴스면 그대로 쓴다. 클래스는 팩토리로 본다
            factory = made if callable(made) else lazy_attr("sbmig.review", "StructureReviewer", "R (review)")
            return factory(self.cfg, llm, self.script_runner, None), why
        except Exception as e:  # noqa: BLE001 - 검토기를 만들지 못해도 실행은 계속한다
            return None, f"structure reviewer unavailable: {type(e).__name__}: {e}"

    def _step_review(self, pr: PhaseResult, step: PlanStep) -> bool:
        """구조 검토 단계(``restructure.review``)를 실행한다. 실행을 멈추지 않는다.
        LLM이 재구성된 프로젝트의 pom, 의존성, 모듈 구조, 인코딩이 회사 규칙에 맞는지 보고 critical 문제만 고친다.
        고친 내용은 되돌릴 수 있게 ``review: fix critical structure issues (<n>)``로 커밋한다.
        warning은 보고서와 오류 목록에 메모로 남긴다. 실패하면 결과가 ``failed``, dry-run이면 ``skipped``다.

        The reviewer applies its fix uncommitted; `_commit_review` commits it here."""
        from sbmig.core.models import StructureReview
        self._flush_notes(pr)
        assert self.report is not None
        t = self.clock()
        base = dict(id=f"{self.ws.run_id}:review", run_id=self.ws.run_id,
                    project=(self.profile.name if self.profile is not None and self.profile.name else "")
                    or self.report.project_name or self.ws.root.name,
                    case_type=self.profile.case_type if self.profile is not None else CaseType.UNKNOWN)
        rv: Optional[StructureReview] = None
        pre: Optional[str] = None
        self._mark_change_base(step)
        if not self._dry_run:
            try:
                pre = self.ws.head()
            except Exception:  # noqa: BLE001 - git이 없으면 검토 항목에 diff를 넣지 않는다
                pre = None
        if self._dry_run:
            rv = StructureReview(**base, verdict="skipped", note="dry run: no LLM call, nothing changed")
        elif not getattr(getattr(self.cfg, "review", None), "enabled", True):
            rv = StructureReview(**base, verdict="skipped", note="review.enabled is off")
        else:
            reviewer, why = self._make_reviewer()
            if reviewer is None:
                rv = StructureReview(**base, verdict="failed", note=why)
            else:
                try:
                    rv = reviewer.review(self.ws, self.profile, self.cfg, run_id=self.ws.run_id,
                                         restructure_notes=list(self._restructure_notes),
                                         restructure_results=list(self._restructure_results))
                except Exception as e:  # noqa: BLE001 - 구조 검토는 실행을 멈추지 않는다
                    log.warning("structure review failed: %s: %s", type(e).__name__, e)
                    rv = StructureReview(**base, verdict="failed", note=f"review error: {type(e).__name__}: {e}")
                if rv is None:
                    rv = StructureReview(**base, verdict="failed", note="the reviewer returned nothing")
                if why and rv.verdict == "skipped" and not rv.note:
                    rv.note = why
        self._review_llm_usage(rv)
        sha = self._commit_review(pr, step, rv)
        if sha:
            self._review_major_upgrades(rv, self._review_commit_pre or pre, sha)
        self._review_entries(rv, pre, sha)
        self.report.structure_review = rv
        critical = len(rv.critical)
        status = rv.script_result.status if rv.script_result is not None else None
        self.ws.journal({"event": "structure_review", "step": step.id, "verdict": rv.verdict,
                         "issues": len(rv.issues), "critical": critical, "script_status": status, "commit": sha,
                         "note": (rv.note or "")[:300]})
        ans = getattr(rv, "answer", None)
        how = f"edits ({len(ans.edits)})" if ans is not None and ans.edits else "script"   # 수정 방식
        line = (f"{step.id}: structure review {rv.verdict} ({len(rv.issues)} issue(s), {critical} critical)"
                + (f"; {how} {status}" if status else "") + (f" → commit {sha[:10]}" if sha else "")
                + (f" — {rv.note}" if rv.note else ""))
        pr.notes.append(line[:600])
        log.info("%s", line[:600])
        self._timed("review", t)
        return True

    def _mark_change_base(self, step: PlanStep) -> None:
        """자동 변환이 끝난 지금의 커밋을 보고서 코드 수정 내역의 시작점으로 기억한다. 한 번만 기억한다.
        구조 검토 직전과 첫 검증 빌드 직전 가운데 먼저 오는 쪽에서 호출한다.
        dry-run이거나 git이 없거나 중단 뒤의 빌드면 기억하지 않는다.

        Calling it before the first verify build too gives a base to runs without the review or the
        restructure (`scope=jdk-jakarta`). Journal `code_changes_base`."""
        if self._change_base or self._dry_run or getattr(self, "_after_abort", False):
            return
        try:
            self._change_base = self.ws.head()
        except Exception as e:  # noqa: BLE001 - git이 없으면 보고서에 코드 수정 내역이 없다
            log.debug("code change base not taken: %s", e)
            return
        self.ws.journal({"event": "code_changes_base", "commit": self._change_base, "step": step.id})

    def _commit_review(self, pr: PhaseResult, step: PlanStep, rv: Any) -> Optional[str]:
        """구조 검토가 남긴 변경을 커밋하고 커밋 해시를 반환한다.
        검토의 수정이 성공하지 않았는데 파일이 바뀌어 있으면 그 변경을 버린다. 실패한 검토는 프로젝트를 받은 그대로 둬야 한다.
        커밋할 것이 없거나 dry-run이면 None을 반환한다."""
        self._review_commit_pre = None
        if self._dry_run:
            return None
        try:
            if not self.ws.is_dirty():
                return None
            refused = self._left_out_refusal(list(getattr(rv.script_result, "changed_files", None) or []))
            if refused:
                # 이번 실행에서 뺀 pom을 바꾼 검토 수정은 모두 버린다. 수정은 통째로 남기거나 통째로 버린다
                self.ws.discard_uncommitted()
                self.ws.journal({"event": "edit_guard", "source": "structure-review", "reason": refused})
                log.warning("구조 검토 수정을 버림: 이번 실행에서 뺀 pom을 바꿈 - %s", refused[:300])
                pr.notes.append(f"{step.id}: the structure review's edits were not kept: {refused}"[:600])
                return None
            if rv.script_result is not None and rv.script_result.status == "ok":
                pre = self.ws.head()
                self._review_commit_pre = pre
                sha = self.ws.commit(f"review: fix critical structure issues ({len(rv.critical)})",
                                     paths=list(rv.script_result.changed_files or []) or None)
                if sha == pre:
                    return None
                rv.commit = sha
                # 검토기 메모는 커밋 전에 쓴 것이다. "not committed yet"을 실제 커밋으로 바꾼다
                note = rv.note or ""
                rv.note = (note.replace(" — not committed yet", f" — committed {sha[:10]}")
                           if " — not committed yet" in note else note)
                return sha
            self.ws.discard_uncommitted()
            pr.notes.append(f"{step.id}: the structure review left uncommitted changes without a successful script "
                            "run — discarded")
        except Exception as e:  # noqa: BLE001 - git 문제가 있어도 지금 상태는 빌드가 보여 준다
            log.warning("structure review commit failed: %s: %s", type(e).__name__, e)
            pr.notes.append(f"{step.id}: committing the review script failed: {type(e).__name__}: {e}")
        return None

    def _review_entries(self, rv: Any, pre: Optional[str], sha: Optional[str]) -> None:
        """구조 검토 결과를 오류 목록과 KB에 기록한다. skipped이거나 dry-run이면 아무것도 남기지 않는다.
        - warning과 커밋된 수정이 다루지 못한 critical은 ``note`` 항목으로 남긴다
        - 커밋된 수정이 다룬 critical은 ``review``로 해결된 항목과 시도 하나로 남긴다
        - 응답의 스크립트는 KB 케이스 ``review|structure``에 저장한다
        - 검토의 LLM 호출 수는 첫 해결 항목의 시도에만 기록한다
        예외를 던지지 않는다.

        A resolved try carries source review, 원인 / 해결 / edits / diff / commit and the fix notes from
        `sbmig.loop.notes` (edits' `desc` / `<changes>` + diff lines), logged once as `수정: …` INFO lines;
        tries after the first carry 0 LLM calls and say so in their note."""

        if self._dry_run or rv is None or rv.verdict == "skipped":
            return
        try:
            ans = getattr(rv, "answer", None)
            diff, files = "", []
            if sha and pre:
                try:
                    diff = self.ws.diff(pre, sha)
                    files = self.ws.changed_between(pre, sha)
                except Exception as e:  # noqa: BLE001 - 커밋은 있고 diff 문자열만 없는 경우다
                    log.debug("review diff unavailable: %s", e)
            n_edits = len(getattr(ans, "edits", None) or []) if ans is not None else 0
            applied = ("edits" if n_edits else "script") if sha else "none"
            notes: list = []
            if sha:
                notes = try_notes(answer_notes(ans, edits=bool(n_edits)), diff,       # as-is / to-be 조각도 붙인다
                                  max_lines=int(getattr(getattr(self.cfg, "errors", None), "snippet_lines", 0) or 0))
                for nt in notes[:NOTES_LOGGED]:
                    log.info("수정: %s", note_line(nt))
                if len(notes) > NOTES_LOGGED:
                    log.info("수정: … %d more (errors.md)", len(notes) - NOTES_LOGGED)
            # 검토의 LLM 호출 한 번이 여러 critical을 고친다. 호출 수가 겹치지 않게 첫 항목에만 싣는다
            # 보고서의 LLM 사용량은 따로 _review_llm_usage에서 집계한다
            review_calls = int(rv.llm_usage.calls or 0)
            first_fixed = True
            for issue in rv.issues:
                text = " ".join((issue.problem or "").split()) + (f" — {issue.fix_hint}" if issue.fix_hint else "")
                # 근거 자료에 없는 버전이나 속성을 제시한 이슈는 적용되지 않았다. 검토가 고친 것으로 기록하지 않는다
                if getattr(issue, "unsupported", False):
                    self.errors.add_note(issue.file or "",
                                         f"{issue.severity} (not in the review material, not applied): {text}", "review")
                    continue
                if issue.severity == "critical" and sha:
                    calls = review_calls if first_fixed else 0
                    shared = "" if first_fixed or not review_calls else \
                        f"; the review's {review_calls} LLM call(s) are counted on its first fixed issue"
                    first_fixed = False
                    self.errors.review_fixed(
                        issue.file or "", f"critical: {text}",
                        analysis=(getattr(ans, "analysis", "") if ans is not None else "") or rv.analysis,
                        solution=getattr(ans, "solution", "") if ans is not None else "",
                        no_script_reason=getattr(ans, "no_script_reason", "") if ans is not None else "",
                        applied=applied, files=files, edits=list(notes), diff=diff, commit=sha, result="improved",
                        note=f"fixed by the structure review ({n_edits} edit(s), commit {sha[:10]}){shared}",
                        llm_calls=calls, seconds=0.0,
                        major_upgrades=list(getattr(rv, "major_upgrades", None) or []),
                        verify=(getattr(ans, "verify", "") if ans is not None else "") or "",
                        verify_source=(self._review_guide_source or ("llm" if ans is not None and ans.verify
                                                                      else "")) if getattr(rv, "major_upgrades", None)
                        else "")
                elif issue.severity == "critical":
                    self.errors.add_note(issue.file or "", f"critical (not fixed by the review): {text}", "review")
                else:
                    self.errors.add_note(issue.file or "", f"warning: {text}", "review")
            code = ((getattr(ans, "code", "") if ans is not None else "") or rv.script or "").strip("\n")
            store = CaseScripts.of(self.kb)
            if code.strip() and rv.critical and store.active:
                from sbmig.triage.cluster import l2_case_id
                cs = store.add_script(l2_case_id(REVIEW_L2), REVIEW_L2, code, source="review", run_id=self.ws.run_id,
                                      project=(self.profile.name if self.profile is not None else "") or
                                      self.ws.root.name,
                                      analysis=(getattr(ans, "analysis", "") if ans is not None else "") or rv.analysis,
                                      solution=getattr(ans, "solution", "") if ans is not None else "")
                if cs is not None:
                    self.ws.journal({"event": "review_script_stored", "case": l2_case_id(REVIEW_L2),
                                     "version": getattr(cs, "version", 0), "status": getattr(cs, "status", "")})
        except Exception as e:  # noqa: BLE001 - 기록이 실패해도 실행은 계속한다
            log.warning("recording the structure review failed: %s: %s", type(e).__name__, e)

    def _review_major_upgrades(self, rv: Any, pre: str | None, sha: str) -> None:
        """구조 검토 커밋의 pom 변경에서 메이저 업그레이드와 라이브러리 교체를 찾아 ``rv.major_upgrades``에 남긴다.
        운영자 확인 가이드는 LLM 응답의 ``<verify>``를 쓰고, 없으면 sbmig가 만든다.
        수정 루프와 같은 로그를 남긴다. 변경을 되돌리지는 않는다. 예외를 던지지 않는다.

        A synthesized guide goes into `rv.answer.verify`, or into `rv.note` when there is no answer."""
        try:
            files: list[str] = []
            try:
                files = list(self.ws.changed_between(pre, sha)) if pre else []
            except Exception:  # noqa: BLE001 - 바뀐 파일을 모르면 커밋의 pom을 모두 보게 한다
                files = ["pom.xml"]
            if not pom_changed(files):
                return
            changes = operator_changes(self.ws, pre, sha, self.cfg)
            if not changes:
                return
            rv.major_upgrades = changes
            ans = getattr(rv, "answer", None)
            guide = str(getattr(ans, "verify", "") or "").strip() if ans is not None else ""
            source = "llm" if guide else "sbmig"
            if not guide:
                lang = str(getattr(self.cfg.report, "language", "") or "ko").lower()
                guide = fallback_guide(changes, lang if lang in ("en", "ko") else "ko")
                if ans is not None:
                    ans.verify = guide
                else:
                    rv.note = (f"{rv.note}; " if rv.note else "") + "운영자 확인: " + " / ".join(
                        x.strip() for x in guide.splitlines() if x.strip())[:600]
            self._review_guide_source = source
            log_major_upgrades(changes, guide, self.cfg)
            for ch in changes:
                self.ws.journal({"event": "major_upgrade", "step": "review", "change": ch.model_dump(mode="json"),
                                 "guide_source": source})
        except Exception as e:  # noqa: BLE001 - 보고서용 정보다. 실패해도 검토는 실패로 보지 않는다
            log.debug("review read-back failed: %s: %s", type(e).__name__, e)

    def _review_llm_usage(self, rv: Any) -> None:
        """구조 검토의 LLM 호출을 실행의 사용량과 예산에 더한다. 같은 호출을 두 번 세지 않는다.
        예산이 걸린 클라이언트로 이미 셌으면 그대로 둔다.
        검토기가 자기 클라이언트를 썼으면 ``StructureReview.llm_usage``로 센다."""
        u = getattr(rv, "llm_usage", None)
        if self._review_usage or u is None or not u.calls:
            return
        self.budget.charge_llm(u.calls)
        key = asked_model_name(u.model, self.cfg.llm.model)
        self._review_usage[key] = self._review_usage.get(key, LLMUsage(model=key)).add(
            u.model_copy(update={"model": key}))

    def _follow_moves(self, step: PlanStep, pre: str, sha: str) -> None:
        """재구성이 옮긴 파일(``git diff -M``의 이름 변경)을 차단 목록에 알린다.
        그래서 옮기기 전에 차단된 파일은 ``{name}-back/src/…``로 옮겨진 뒤에도 차단 상태로 남는다.
        git 문제로 실패해도 괜찮다. 옮겨진 파일의 오류를 한 번 더 시도할 뿐이다."""
        try:
            res = self.ws._git("diff", "--name-status", "-M", "-z", pre, sha, check=False)   # noqa: SLF001
            moves = parse_renames(res.stdout or "") if res.returncode == 0 else {}
        except Exception as e:  # noqa: BLE001 - 기록이 실패해도 재구성은 실패로 보지 않는다
            log.debug("restructure moves of %s unavailable: %s", step.id, e)
            return
        if not moves:
            return
        n = self.blocked.note_moves(moves)
        self.ws.journal({"event": "restructure_moves", "step": step.id, "moved": len(moves), "blocked_rekeyed": n})

    def _reset_restructure(self, step: PlanStep, pre: str) -> None:
        """실패한 재구성 단계가 남긴 커밋과 변경을 버리고, 단계 전 커밋 ``pre``로 되돌린다.
        재구성기가 이미 되돌렸으면 아무것도 하지 않는다. 예외를 던지지 않는다.

        Needed so that the follow-up "the tree keeps the as-is layout / parents" is true. Journal
        `restructure_reset`."""
        try:
            moved = bool(pre) and self.ws.head() != pre
            dirty = self.ws.is_dirty()
            if not moved and not dirty:
                return
            if moved:
                self.ws.revert_to(pre)
            else:
                self.ws.discard_uncommitted()
        except Exception as e:  # noqa: BLE001 - git 문제가 있어도 실패 기록은 남긴다
            log.warning("restructure step %s: tree not reset to %s: %s: %s", step.id, pre, type(e).__name__, e)
            return
        log.warning("restructure step %s failed: tree reset to the commit before the step (%s)", step.id, pre[:10])
        self.ws.journal({"event": "restructure_reset", "step": step.id, "to": pre, "commits_dropped": moved})

    def _restructure_failed(self, step: PlanStep, mode: str, why: str) -> None:
        """재구성 실패를 기록해서 성공한 이관처럼 보이지 않게 한다.
        as-is 상태로도 최종 빌드는 통과할 수 있지만, 회사 레이아웃과 parent는 적용되지 않았기 때문이다.
        플래그 ``restructure-failed``(성공 아님, exit 2)와 인수인계 문장을 남긴다.
        선택 아티팩트 버전 올리기의 실패는 후속 조치만 남긴다."""
        assert self.report is not None
        self.ws.journal({"event": "restructure_failed", "step": step.id, "mode": mode, "error": why[:500]})
        if mode == "optional_bump":          # 선택 아티팩트 버전 올리기는 실패해도 후속 조치로만 남긴다
            self.report.manual_followups.append(f"optional artifact bump step {step.id} failed: {why[:300]} — bump "
                                                "the in-house optional artifacts by hand")
            return
        self._flag("restructure-failed")
        self.report.manual_followups.append(
            f"restructure step {step.id} ({mode}) failed: {why[:300]} — the tree keeps the as-is layout / parents; "
            "the final build ran on it, so BUILD SUCCESS here does not mean the migration is complete")

    _MANAGED_POM_RE = re.compile(r"\(([^()]*pom\.xml)\)\s*$")
    _PROCESSOR_PATH_RE = re.compile(r"\(annotationProcessorPaths, (?P<pom>[^()]*pom\.xml)\)\s*$")
    _RECIPE_DROPPED_RE = re.compile(r"^(?P<key>\S+) (?P<explicit>\S+) \(as-is (?P<asis>[^,]+), managed "
                                    r"(?P<managed>[^,]+), (?P<pom>[^()]+)\)\s*$")
    _OPTIONAL_ADDED_RE = re.compile(r"^(?P<key>\S+) → (?P<pom>.+?) \(for (?P<matched>[^()]*)\)\s*$")

    def _pom_verify_entries(self, res: Any, seen: str = "restructure") -> None:
        """재구성이 보고한 pom 수정을 하나씩 오류 목록의 ``pom-verify`` 항목으로 만든다.
        다음 빌드가 그 pom에서 오류를 내지 않으면 해결로 닫힌다.
        parent 지정, 필수 아티팩트 추가, 선택 아티팩트 버전 올리기와 추가, 관리 버전 삭제, as-is 버전 이어받기,
        scope 복원, 소스 인코딩, nonFilteredFileExtensions, 속성 삭제, BOM import, 생성한 pom이 대상이다.

        Each RestructureResult field is a list of strings in a fixed shape; the comments above each loop give
        the input shape -> the entry text. Changing a shape in `sbmig.restructure` needs the matching regex
        here."""
        root = "pom.xml"
        items: list[tuple[str, str]] = []
        for e in list(getattr(res, "parents_set", None) or []):
            pom, sep, what = str(e).partition(": ")
            items.append((pom if sep else root, f"parent {what if sep else e}"))
        for k in list(getattr(res, "mandatory_added", None) or []):
            items.append((root, f"mandatory {k} added"))
        for k in list(getattr(res, "optional_bumped", None) or []):
            items.append((root, f"optional {k}"))
        # "g:a → <pom> (for <matched>[, …])" → 'optional g:a added for <matched> in <pom>'
        for d in list(getattr(res, "optional_added", None) or []):
            m = self._OPTIONAL_ADDED_RE.match(str(d))
            if m:
                key, pom, matched = m.group("key"), m.group("pom"), m.group("matched")
                items.append((pom, f"optional {key} added for {matched} in {pom}"))
        for d in list(getattr(res, "managed_versions_dropped", None) or []):
            m = self._MANAGED_POM_RE.search(str(d))
            items.append((m.group(1) if m else root, f"explicit version dropped: {str(d)[:m.start()].strip() if m else d}"))
        # "g:a <explicit> (as-is <v | ->, managed <m>, <pom>)" → 'explicit version dropped: g:a <explicit> →
        # managed <m> (raised by a recipe from the as-is <v>)'
        for d in list(getattr(res, "recipe_versions_dropped", None) or []):
            m = self._RECIPE_DROPPED_RE.match(str(d))
            if not m:
                continue
            asis = m.group("asis").strip()
            how = (f"raised by a recipe from the as-is {asis}" if asis != "-"
                   else "added by a recipe: not in the as-is build")
            what = f"{m.group('key')} {m.group('explicit')} → managed {m.group('managed').strip()} ({how})"
            items.append((m.group("pom").strip(), f"explicit version dropped: {what}"))
        # "g:a: <v> ← as-is <source> (<pom>)" → 'version carried over from the as-is build: g:a <v>';
        # "g:a: <v> ← repository newest release (…) (<pom>)" → 'version chosen from the repository: g:a <v>'
        for d in list(getattr(res, "versions_pinned", None) or []):
            # annotationProcessorPaths에 넣은 버전은 출처가 여러 가지다. 따로 기록한다
            # "g:a: <v> ← <source> (annotationProcessorPaths, <pom>)" → 'annotation processor path version
            # written: g:a <v> (<source>)'
            pm = self._PROCESSOR_PATH_RE.search(str(d))
            if pm:
                key, _, rest = str(d)[:pm.start()].strip().partition(": ")
                ver, _, how = rest.partition(" ← ")
                items.append((pm.group("pom").strip(),
                              f"annotation processor path version written: {key} {ver.strip()} ({how.strip()})"))
                continue
            m = self._MANAGED_POM_RE.search(str(d))
            head = str(d)[:m.start()].strip() if m else str(d)
            key, _, rest = head.partition(": ")
            ver, _, how = rest.partition(" ← ")
            if how.startswith("Boot "):
                # "g:a: <v> ← Boot <bv> BOM (not managed by the parent chain) (<pom>)"
                bom = how.split(" ", 2)[1] if how.count(" ") >= 1 else "?"
                row = f"version pinned from the Spring Boot {bom} BOM: {key} {ver.strip()} (the parent chain does not " \
                      "manage it)"
                items.append((m.group(1) if m else root, row))
                continue
            what = ("version chosen from the repository" if how.startswith("repository")
                    else "version carried over from the as-is build")
            items.append((m.group(1) if m else root, f"{what}: {key} {ver.strip()}".rstrip()))
        # 레시피가 compile로 바꾼 as-is provided scope를 재구성이 되돌린 경우도 항목으로 남긴다
        # "g:a: compile → provided (as-is scope, <pom>)" →
        # 'scope restored: provided (as-is): g:a (was compile)'
        for d in list(getattr(res, "scope_restored", None) or []):
            m = re.match(r"^(?P<key>\S+): (?P<old>\S+) → provided \(as-is scope, (?P<pom>[^()]+)\)\s*$", str(d))
            if m:
                items.append((m.group("pom").strip(),
                              f"scope restored: provided (as-is): {m.group('key')} (was {m.group('old')})"))
        # "<pom>: project.build.sourceEncoding=MS949 (N files)" → 'source encoding written: …'
        for d in list(getattr(res, "source_encodings_written", None) or []):
            pom, sep, what = str(d).partition(": ")
            items.append((pom if sep else root, f"source encoding written: {what.split(' (')[0]}"))
        # "<pom>: ext1, ext2 → maven-resources-plugin[, maven-war-plugin]" →
        # 'nonFilteredFileExtensions added to maven-resources-plugin in <pom>: ext1, ext2'
        for d in list(getattr(res, "non_filtered_extensions", None) or []):
            pom, sep, rest = str(d).partition(": ")
            exts, _, plugins = rest.partition(" → ")
            pom = pom if sep else root
            plugin_names = plugins.strip() or "maven-resources-plugin"
            items.append((pom, f"nonFilteredFileExtensions added to {plugin_names} in {pom}: {exts.strip()}"))
        # "<pom>: name=value" → 'property name=value removed: it overrides the Spring Boot <v> BOM's name'
        boot = str(getattr(getattr(self.cfg, "target", None), "spring_boot_version", "") or "")
        parent_names = set(getattr(getattr(self.cfg, "layout", None), "parent_property_names", None) or [])
        defined_by: dict[str, str] = dict(getattr(res, "bom_property_sources", None) or {})
        for d in list(getattr(res, "bom_properties_removed", None) or []):
            pom, sep, nv = str(d).partition(": ")
            name = nv.split("=", 1)[0]
            # 지운 속성이 누구의 값을 덮어썼는지 문장에 쓴다. 정의한 BOM이나 부모 체인을 알면 그것을 쓴다.
            # 설정 목록에 있는 이름이면 사내 부모를 쓴다. 둘 다 아니면 Boot BOM이다
            src = defined_by.get(name, "")
            if src.startswith("org.springframework.boot:spring-boot-dependencies:"):
                whose = f"the Spring Boot {src.rsplit(':', 1)[1]} BOM's {name}"
            elif src:
                whose = f"the in-house parent chain's {name} ({src})"
            elif name in parent_names:
                whose = f"the in-house parent's {name}"
            else:
                whose = f"the Spring Boot {boot} BOM's {name}"
            items.append((pom if sep else root, f"property {nv} removed: it overrides {whose}"))
        # "<pom>: g:a ${prop} (property of <pom>)" → 'BOM imported: g:a ${prop} (property of <pom>)'
        for d in list(getattr(res, "bom_imports", None) or []):
            pom, sep, what = str(d).partition(": ")
            items.append((pom if sep else root, f"BOM imported: {what if sep else d}"))
        for d in list(getattr(res, "version_properties_removed", None) or []):
            pom, sep, nv = str(d).partition(": ")
            why = f"version property {nv} removed: no dependency references it after the parent-managed versions " \
                  "were dropped"
            items.append((pom if sep else root, why))
        for g in list(getattr(res, "generated_files", None) or []):
            if PurePosixPath(str(g).replace("\\", "/")).name == "pom.xml":
                items.append((str(g).replace("\\", "/"), "generated by the restructure"))
        for pom, note in items:
            self.errors.add_pom_verify(pom, note, seen)
            log.info("%s: %s (pom-verify #%d)", pom, note, self.errors.size())

    def _jsp_jakarta_note(self, pr: PhaseResult, step: PlanStep, res: Any) -> None:
        """JSP의 javax EE 이름을 바꿨으면 파일 수와 참조 수는 단계 메모로, 파일 목록은 저널로 남긴다.
        RunReport에 담을 필드가 없어서, 보고서가 이 메모를 다시 읽어 숫자를 만든다. 예외를 던지지 않는다.

        Reader: `sbmig.report.handover.jsp_jakarta_counts`. Input fields `jsp_jakarta_files` / `_refs` /
        `_renamed`."""
        try:
            files = int(getattr(res, "jsp_jakarta_files", 0) or 0)
            refs = int(getattr(res, "jsp_jakarta_refs", 0) or 0)
            if files <= 0:
                return
            from sbmig.report.handover import jsp_jakarta_note
            pr.notes.append(jsp_jakarta_note(step.id, files, refs))
            self.ws.journal({"event": "jsp_jakarta", "step": step.id, "files": files, "refs": refs,
                             "renamed": list(getattr(res, "jsp_jakarta_renamed", None) or [])[:500]})
        except Exception as e:  # noqa: BLE001 - 보고서용 정보다. 실패해도 재구성은 실패로 보지 않는다
            log.debug("JSP rename note skipped: %s: %s", type(e).__name__, e)

    def _merge_placeholders(self, files: list[str], keys: list[str]) -> None:
        """재구성이 만든 플레이스홀더 파일과 키를 보고서의 properties 목록에 합친다. 순서는 지키고 중복은 뺀다.
        보고서에 목록이 아직 없으면 프로젝트 정보의 목록에서 시작한다."""
        assert self.report is not None
        base = self.report.properties
        if base is None:
            base = getattr(self.profile, "properties", None)
        if base is None:
            from sbmig.core.models import PropertyInventory
            base = PropertyInventory()
        merged_files = list(base.placeholder_files) + [f for f in files if f not in base.placeholder_files]
        merged_keys = list(base.placeholders_written)
        for k in keys:
            if k not in merged_keys:
                merged_keys.append(k)
        self.report.properties = base.model_copy(update={"placeholder_files": merged_files,
                                                         "placeholders_written": merged_keys})

    @staticmethod
    def _step_mode(step: PlanStep) -> str:
        return str(step.params.get("mode") or _DEFAULT_MODE.get(step.kind, "layout"))

    def _call_restructurer(self, mode: str, params: dict) -> Any:
        """재구성기를 호출한다. ``params``를 받지 못하는 재구성기는 mode만으로 호출한다.
        모드가 ``layout``, ``msa_pom``, ``boot_pom``이면 params에 인자 없는 함수 두 개를 넣는다.
        재구성 뒤 effective pom을 읽는 ``effective_pom``과, 접수 때의 as-is 캡처를 읽는 ``asis_effective``다.

        The restructurer calls `effective_pom` only when it drops managed versions or has as-is versions to
        check."""
        assert self.profile is not None
        r = self.restructurer
        try:
            import inspect
            sig = inspect.signature(r.apply)
            takes_params = "params" in sig.parameters or any(p.kind == p.VAR_KEYWORD for p in sig.parameters.values())
        except (TypeError, ValueError):  # pragma: no cover - builtins / mocks
            takes_params = True
        if mode in ("layout", "msa_pom", "boot_pom"):
            # as-is 버전을 이어받을 때는 drop_managed_versions가 꺼져 있어도 새 부모 체인이 관리하는지 봐야 한다
            # 그래서 재구성 뒤 effective pom을 항상 넘긴다. 이어받은 버전이 있을 때만 실제로 호출된다
            params.setdefault("asis_effective", self._asis_effective)
            params.setdefault("effective_pom", self._effective_pom_after)
        if takes_params:
            return r.apply(self.ws, self.profile, self.cfg, mode=mode, params=params)
        return r.apply(self.ws, self.profile, self.cfg, mode=mode)

    def _asis_effective(self) -> dict | None:
        """접수 때 캡처한 as-is effective pom(``logs/effective-depmgmt.json``)을 읽어 반환한다.
        재구성이 새 부모로 옮기면서 잃은 버전을 채울 때 쓴다.
        파일이 없거나 비었거나 읽을 수 없으면 None을 반환한다. 예외를 던지지 않는다."""
        try:
            load = lazy_attr("sbmig.build.effective", "load_effective", "G1 (build)")
            data = load(self.ws)
        except Exception as e:  # noqa: BLE001 - 캡처가 없으면 버전을 이어받지 않을 뿐이다
            log.debug("as-is effective pom unavailable: %s: %s", type(e).__name__, e)

            return None
        if not isinstance(data, dict) or not (data.get("managed") or data.get("direct")
                                              or data.get("by_module")):
            return None
        return data

    EFFECTIVE_AFTER_FILE = "depmgmt-after-restructure.json"

    def _effective_pom_after(self) -> Optional[dict]:
        """재구성기가 사내 parent를 붙인 뒤의 effective dependencyManagement를 캡처해 반환한다.
        as-is 캡처(``depmgmt.json``)를 덮어쓰지 않게 별도 파일에 저장한다.
        캡처할 수 없으면 None을 반환한다. 그러면 재구성기는 관리 버전 정리를 건너뛴다.

        None also for a custom build runner without a capture and for a capture / loader that takes no
        `name=`."""
        return self._capture_effective_named(self.EFFECTIVE_AFTER_FILE, "effective_depmgmt_after")

    def _capture_effective_named(self, name: str, event: str, *, fresh: bool = False) -> Optional[dict]:
        """지금 트리의 effective dependencyManagement를 ``name`` 파일로 캡처해 dict로 반환한다.
        캡처할 수 없으면 None을 반환한다. 예외를 던지지 않는다.

        `fresh` drops an earlier file of that name first (the capture merges first-wins, a stale file would
        win). Journal `<event>` with ok / skipped / error."""
        fn = self._effective_capture
        if fn is None:
            if not self._real_maven:
                self.ws.journal({"event": event, "skipped": "custom build runner"})
                return None
            try:
                fn = lazy_attr("sbmig.build.effective", "capture_effective_depmgmt", "G1 (build)")
            except MissingComponentError as e:
                self.ws.journal({"event": event, "skipped": str(e)})
                return None
        try:
            load = lazy_attr("sbmig.build.effective", "load_effective", "G1 (build)")
            if fresh:
                (logs_dir(self.ws) / f"effective-{name}").unlink(missing_ok=True)
            path = fn(self.ws, self.cfg, name=name)
            data = load(self.ws, name=name) if path is not None else None
        except TypeError as e:               # name을 받지 못하는 캡처는 depmgmt.json을 덮어쓴다. 쓰지 않는다
            self.ws.journal({"event": event, "skipped": f"capture without name=: {e}"})
            return None
        except Exception as e:
            log.warning("effective dependencyManagement capture (%s) failed: %s", name, e)
            self.ws.journal({"event": event, "ok": False, "error": f"{type(e).__name__}: {e}"})
            return None
        self.ws.journal({"event": event, "ok": bool(data), "path": str(path) if path else None})
        return data or None

    def _step_verify(self, pr: PhaseResult, step: PlanStep) -> bool:
        """검증 빌드 단계를 실행한다. ``mvn clean package -Dmaven.test.skip=true``를 실행하고 결과를 오류 목록에 반영한다.
        실패하면 수정 루프를 실행한 뒤 최종 빌드를 한 번 더 한다. 실행이 성공했는지는 이 최종 빌드로 정한다.
        - HTTP 차단 미러에 막혔으면 수정 루프 없이 중단한다
        - 멈춤 요청으로 루프를 나왔고 그 뒤 바뀐 파일이 없으면, 루프의 마지막 빌드를 최종 빌드로 쓴다"""
        self._flush_notes(pr)
        if self._dry_run:
            pr.notes.append(f"{step.id}: dry-run → final build skipped")
            return True
        if not self.cfg.loop.always_final_verify and self._phase_failed:
            pr.notes.append(f"{step.id}: skipped (an earlier phase failed and loop.always_final_verify=false)")
            return False
        self._mark_change_base(step)
        goal, _skip_flags, _final_build = self._verify_builder(step)
        res = _final_build()
        self._observe_build(goal, res, step.target)
        # Maven의 HTTP 차단 미러에 막혔으면 수정 루프(사전 시도, LLM)를 시작하지 않고 실행을 중단한다
        blocked_http = (not res.ok and self.loop is not None and not getattr(self, "_after_abort", False)
                        and self.loop.http_blocked_abort(pr, step.phase, res, 1, where=step.id))
        # 실패한 빌드를 수정 루프의 첫 빌드로 쓴다. 같은 상태를 다시 빌드하지 않고, 루프가 끝나면 다시 빌드한다
        if not res.ok and not blocked_http and self._verify_fix_loop(pr, step, res):
            if self.loop is not None and self.loop.aborted:
                pr.notes.append(f"{step.id}: final fix loop aborted the run ({self.loop.aborted}); the failed build stands")
            elif self.loop is not None and getattr(self.loop, "left_on_stop", False) \
                    and not getattr(self.loop, "end_rollbacks", 0) and getattr(self.loop, "last_build", None) is not None:
                # 멈춤 요청으로 루프를 빠져나왔고 그 뒤 바뀐 파일이 없으면 다시 빌드하지 않는다
                pr.notes.append(f"{step.id}: final build not repeated — the fix loop left on a stop request and the tree "
                                "is unchanged since its last build")
                log.info("stop requested: the fix loop's last build stands as the final build (tree unchanged)")
                res = self.loop.last_build
                self._observe_build(goal, res, step.target)
            else:
                pr.notes.append(f"{step.id}: final build repeated after the fix loop")
                log.info("repeating `mvn %s` after the fix loop", goal)
                res = _final_build()
                self._observe_build(goal, res, step.target)
        self._verify_results.append(res)
        if step.id not in self._verify_done:
            self._verify_done.append(step.id)
        skip_tests, skip_run = _skip_flags()
        assert self.report is not None
        # MSA는 서비스마다 최종 빌드가 있다. 앞 서비스가 실패했으면 그 결과를 남겨서 보고서가 실패를 보게 한다
        if self.report.final_build is None or self.report.final_build.ok:
            self.report.final_build = res
        pr.iterations += 1
        pr.remaining_errors += res.errors
        pr.iteration_records.append(IterationRecord(phase=Phase.VERIFY, iteration=pr.iterations, build_ok=res.ok,
                                                    error_count=res.error_count, signatures=res.signature_multiset(),
                                                    build_log=res.log_path))
        if skip_tests and getattr(self.cfg.build, "skip_test_compile", False):
            pr.notes.append(f"{step.id}: built with -Dmaven.test.skip=true (build.skip_test_compile: tests are never "
                            "compiled in this configuration)")
        elif skip_tests:
            pr.notes.append(f"{step.id}: built with -Dmaven.test.skip=true (test-compile-skipped earlier)")
        if skip_run:
            pr.notes.append(f"{step.id}: built with -DskipTests (tests-skipped earlier: runtime test failures only)")
        self.ws.journal({"event": "verify", "step": step.id, "target": step.target, "ok": res.ok,
                         "errors": res.error_count, "log": res.log_path, "skip_test_compile": skip_tests,
                         "skip_tests": skip_run})
        return res.ok

    def _verify_builder(self, step: PlanStep, label: str = "verify") -> tuple[str, Callable[[], tuple[bool, bool]],
                                                                            Callable[[], BuildResult]]:
        """검증 빌드 단계의 빌드를 실행하는 함수를 만들어 (goal, 테스트 건너뛰기 판단, 빌드 함수)로 반환한다.
        같은 명령과 대상으로 다시 빌드할 때도 쓴다. 빌드 함수는 빌드가 만든 부산물을 치운다.

        Shared by `_step_verify` and the version tidy's rebuilds (same goal, module, extra args and test-skip
        flags; only the log label differs)."""
        label = label + (f"-{step.params['service']}" if step.params.get("service") else "")
        from .fixloop import build_target_args
        module, extra = build_target_args(self.profile, step.target)
        kw: dict[str, Any] = {"extra_args": extra} if extra else {}
        goal = step.build_goal or "clean package"

        def _skip_flags() -> tuple[bool, bool]:
            # 수정 루프가 테스트 건너뛰기로 바꿨을 수 있다. 빌드할 때마다 빌드 대상별로 다시 읽는다
            tc, ts = self._loop_skips(step.target)
            skip_tests = bool(getattr(self.cfg.build, "skip_test_compile", False)) or tc
            # 테스트 실행 실패만 남았으면 -DskipTests로 패키징한다. -Dmaven.test.skip=true가 있으면 그쪽이 우선이다
            skip_run = ts and not skip_tests
            return skip_tests, skip_run

        def _run_final() -> BuildResult:
            skip_tests, skip_run = _skip_flags()
            if skip_run:
                # skip_tests를 받지 않는 빌드 실행기에는 -DskipTests 인자로 넘긴다. 시그니처로 미리 봐서 빌드는 한 번만 한다
                if takes_keyword(self.build_runner.run, "skip_tests"):
                    return self.build_runner.run(goal, module=module, label=label, skip_test_compile=False,
                                                 skip_tests=True, **kw)
                return self.build_runner.run(goal, module=module, label=label, skip_test_compile=False,
                                             **{**kw, "extra_args": [*extra, "-DskipTests"]})
            return self.build_runner.run(goal, module=module, label=label, skip_test_compile=skip_tests, **kw)

        def _final_build() -> BuildResult:
            before = _status_paths(self.ws)
            started = time.time()
            res = refine_build(_run_final())           # 세분화한 케이스 키를 붙인다(sbmig.triage.cluster)
            _restore_build_byproducts(self.ws, before)
            # 산출물 비교가 이 대상의 산출물이 마지막 빌드의 것인지 본다
            self._build_marks[(step.target or "").strip().strip("/")] = (started, bool(res.ok))
            return res

        return goal, _skip_flags, _final_build

    def _loop_skips(self, target: Optional[str]) -> tuple[bool, bool]:
        """수정 루프가 테스트를 건너뛰기로 했는지 (test-compile 건너뜀, 테스트 실행 건너뜀)으로 반환한다.
        MSA는 빌드 대상인 서비스별로 따로 본다."""
        lp = self.loop
        if lp is None:
            return False, False
        fn = getattr(lp, "skips_for", None)
        if callable(fn):
            try:
                tc, ts = fn(target)
                return bool(tc), bool(ts)
            except Exception:  # pragma: no cover - 다른 구현의 루프 객체
                pass
        return bool(getattr(lp, "test_compile_skipped", False)), bool(getattr(lp, "tests_skipped", False))

    def _verify_fix_loop(self, pr: PhaseResult, step: PlanStep, first: BuildResult) -> bool:
        """최종 빌드가 실패하면 ``loop.phases.verify``의 스크립트 수정 루프를 실행한다. 루프를 실행했으면 True다.
        이관에서 수정 루프가 실행되는 곳은 여기뿐이다. 최종 빌드는 호출한 쪽이 다시 한다.
        - 남은 케이스가 모두 이미 차단됐으면 실행하지 않는다
        - 수정 루프를 끈 프레임워크 프로젝트면 실행하지 않고, 남은 오류에 메모만 붙인다

        Invariant 1: the run still ends on a `clean package`. The loop's build 1 is the failed final build
        itself. A case blocked earlier stays blocked; per-case LLM cap `script.max_llm_tries_per_case`."""
        pc = self.cfg.loop.phases.get(Phase.VERIFY.value)
        if pc is None or not pc.enabled or pc.max_iterations <= 0 or self.loop is None or self._dry_run \
                or getattr(self, "_after_abort", False):
            return False
        if self.budget.time_exceeded():
            pr.notes.append(f"{step.id}: failed; no final fix loop (run time budget exhausted)")
            return False
        if self.no_fix_loop:
            # 프레임워크 프로젝트는 변환 뒤 한 번만 빌드한다. 남은 오류는 그대로 담당자에게 넘긴다
            key = self._fix_loop_key()
            applied = bool(getattr(getattr(self.report, "upgrade", None), "upgraded", False))
            n = self.errors.note_open(no_fix_loop_note(applied, key))
            pr.notes.append(f"{step.id}: failed; no fix loop (framework project, {key}: false) — "
                            f"{first.error_count} error(s) stay for the owners")
            self.ws.journal({"event": "verify_loop_skipped", "step": step.id, "target": step.target,
                             "reason": f"{key}: false", "errors": first.error_count, "entries": n})
            log.info("final build failed with %d error(s); framework project (%s: false) → no fix "
                     "loop, the converted tree is delivered as it is", first.error_count, key)
            return False
        clusters = self.loop._cluster(list(first.errors), step.target)          # noqa: SLF001 - 같은 패키지
        covering = [self.blocked.covering(c) for c in clusters]
        if clusters and all(it is not None for it in covering):
            reasons = sorted({it.reason.value for it in covering if it is not None})
            pr.notes.append(f"{step.id}: failed with blocked case(s) only ({', '.join(reasons)}) → no fix loop; "
                            "see 'Blocked' in the report")
            return False
        self.ws.journal({"event": "verify_loop_start", "step": step.id, "goal": pc.goal, "target": step.target,
                         "max_iterations": pc.max_iterations, "errors": first.error_count,
                         "clusters": [c.id for c in clusters]})
        log.info("final build failed with %d error(s) in %d case(s) → fix loop (mvn %s per round, up to %d round(s))",
                 first.error_count, len(clusters), pc.goal, pc.max_iterations)
        res = self.loop.run(Phase.VERIFY, pc.goal, pc.max_iterations, target=step.target, first_build=first)
        pr.iterations += res.iterations
        pr.attempts += res.attempts
        pr.iteration_records += res.iteration_records
        pr.rewrite_results += res.rewrite_results
        pr.notes += [f"{step.id} loop: {n}" for n in res.notes]
        if BuildFixLoop.test_compile_skipped_in(res) or BuildFixLoop.tests_skipped_in(res):
            # 테스트를 건너뛰어서 통과했으면, 그 테스트 오류는 담당자가 고칠 미해결 오류로 남긴다
            pr.remaining_errors += [e for e in res.remaining_errors if e not in pr.remaining_errors]
        self._merge_blocked(pr, res.blocked)
        self.ws.journal({"event": "verify_loop_end", "step": step.id, "build_ok": res.build_ok,
                         "attempts": len(res.attempts), "iterations": res.iterations,
                         "blocked": [b.id for b in res.blocked]})
        return True

    # ------------------------------------------------------------------ KB
    # 마무리에서 infra:repository를 판단할 때 보는 해석 오류 종류
    _RESOLUTION_KINDS = frozenset({ErrorKind.DEPENDENCY_RESOLUTION, ErrorKind.PARENT_RESOLUTION,
                                   ErrorKind.PLUGIN_RESOLUTION})

    def _advise_plan(self, plan):
        """규칙으로 세운 계획을 저렴한 레시피 모델에게 한 번 더 검토하게 한다. ``plan.advisor: llm``일 때만 한다(기본은 꺼짐).
        모델은 레시피를 추가만 할 수 있다. 실패하면 원래 계획을 반환한다."""
        if self.cfg.plan.advisor != "llm" or self._dry_run or self.profile is None:
            return plan
        # 변환만 하는 프레임워크 프로젝트는 LLM을 호출하지 않는다
        if bool(getattr(self.profile, "reduced_scope", False)) and \
                not bool(getattr(getattr(self.profile, "framework", None), "fix_loop", False)):
            return plan
        try:
            advise = lazy_attr("sbmig.plan", "advise_plan", "A (plan)")
            llm = self.llm_client()
            before = {r.id for st in plan.steps for r in st.recipes}
            plan = advise(plan, self.profile, llm=llm, cfg=self.cfg)
            after = {r.id for st in plan.steps for r in st.recipes}
            self.ws.journal({"event": "plan_advice", "model": self.cfg.llm.recipe_model or self.cfg.llm.model,
                             "added": sorted(after - before),
                             "notes": [n for n in plan.notes if n.startswith("advisor")]})
        except Exception as e:  # 계획 조언은 없어도 된다
            log.warning("plan advisor failed: %s", e)
            self.ws.journal({"event": "plan_advice", "error": f"{type(e).__name__}: {e}"})
        return plan

    # ------------------------------------------------------------------ 오류 목록
    def _start_error_list(self, dry_run: bool) -> None:
        """실행의 오류 목록(``RunErrors``)을 연다. 빌드 오류, pom 수정, 검토 결과, 수정 시도가 여기에 쌓인다.
        dry-run은 아무것도 빌드하지 않으니 빈 목록으로 둔다."""
        self.errors = RunErrors(None)
        if dry_run:
            return
        project = ((self.profile.name if self.profile is not None else "") or
                   (self.report.project_name if self.report is not None else "") or self.ws.root.name)
        self.errors = RunErrors.create(self.ws, self.cfg, project, factory=self._error_list_factory)

    def _observe_build(self, goal: str, res: BuildResult, target: Optional[str]) -> None:
        """최종 빌드 결과를 오류 목록에 반영하고 로그 한 줄을 남긴다.
        새 오류는 추가한다. 더 이상 나오지 않는 열린 항목은 해결로 닫는다. pom-verify 항목도 확인한다.
        타임아웃이거나 오류를 하나도 읽지 못한 실패 빌드면 아무 항목도 닫지 않는다. 오류가 안 보인다고 해결된 것은 아니다.

        Log line shape: `mvn clean package: 25 error(s), 새 에러 2건 추가, pom-verify 1건 resolved`."""
        void = bool(res.timed_out) or (not res.ok and not res.errors)
        added = self.errors.add_build(res, "build", void=void, scope=target)
        poms = self.errors.verify_poms(res)
        if res.ok:
            line = f"mvn {goal}: BUILD SUCCESS"
        else:
            line = f"mvn {goal}: {res.error_count} error(s)" + (", timed out" if res.timed_out else "")
            line += f", 새 에러 {added}건 추가" if self.errors.active else ""
        if poms:
            line += f", pom-verify {poms}건 resolved"
        log.info("%s", line)

    def _no_fix_loop_followup(self, report: RunReport) -> None:
        """수정 루프 없이 실행한 프레임워크 프로젝트의 빌드가 실패했으면, 인수인계 앞쪽에 한 줄 넣는다.
        ADF 줄과 소스 없는 reactor 줄 바로 뒤에 들어간다."""
        if not self.no_fix_loop or not any(not r.ok for r in self._verify_results):
            return
        # 업그레이드를 적용한 실행만 업그레이드 뒤라고 쓴다. 정했지만 적용하지 않은 실행은 설정 이름만 upgrade.fix_loop다
        # 레시피가 실행되지 않았거나 실패한 실행은 변환 뒤라고 쓰지 않는다
        from sbmig.report.markdown import conversion_ran
        line = no_fix_loop_followup(len(report.unresolved), bool(getattr(report.upgrade, "upgraded", False)),
                                    self._fix_loop_key(), converted=conversion_ran(report))
        if line not in report.manual_followups:
            report.manual_followups.insert(self._first_lines_end(report), line)

    def _finalize_errors(self, report: RunReport) -> None:
        """오류 목록을 마무리한다.
        열린 항목은 unresolved로 닫는다. errors.jsonl과 errors.md를 쓰고, 보고서의 오류 항목을 채우고, KB에 기록한다.
        ``NullKnowledgeBase``면 KB에는 기록하지 않는다. 실패해도 실행은 실패로 보지 않고 플래그 ``errors-failed: …``만 남긴다.

        Calls `end_of_run`, `write`, `to_report` (diffs capped) and `kb.record_run`."""
        el = self.errors
        if not el.active or self._dry_run:
            return

        def flag(text: str) -> None:
            if text not in report.flags:
                report.flags.append(text)

        try:
            counts = el.end_of_run()
            report.outputs.update(el.write())
            report.error_entries = el.to_report()
            for p in el.problems[:3]:
                flag(f"errors-failed: {p}")
            kb_n = None
            rec = getattr(self._kb, "record_run", None) if self._kb is not None else None
            if callable(rec):
                with stage("kb"):
                    try:
                        kb_n = rec(el.entries())
                    except Exception as e:  # noqa: BLE001 - KB는 예외를 던지지 않지만 방어적으로 받는다
                        log.warning("kb.record_run failed: %s: %s", type(e).__name__, e)
                        flag(f"errors-failed: kb: {type(e).__name__}: {e}")
            self.ws.journal({"event": "error_list", "counts": counts, "entries": len(report.error_entries),
                             "kb_recorded": kb_n})
            log.info("error list: %d entr%s (%s)%s", len(report.error_entries),
                     "y" if len(report.error_entries) == 1 else "ies",
                     ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "-",
                     f"; {kb_n} recorded in the KB" if kb_n is not None else "")
        except Exception as e:  # noqa: BLE001 - 오류 목록 때문에 실행이 실패하면 안 된다
            log.exception("error list failed")
            flag(f"errors-failed: {type(e).__name__}: {e}")

    def _finalize_pomless(self, report: RunReport) -> None:
        """sbmig가 만든 최소 pom으로 빌드한 라이브러리가 있으면 플래그 ``pomless-library``와 인수인계 한 줄을 남긴다.
        이번 실행이 만든 것과 앞선 실행이 만든 것을 모두 넣는다. Maven은 호출하지 않는다. 예외를 던지지 않는다.

        This run's: the workspace memo of `sbmig.build.pomless`; earlier runs':
        `stubs_used(known_coordinates(ws))`, journal `pomless_stub_used`."""
        try:
            from sbmig.build.pomless import FLAG, handover_line, known_coordinates, memo_for, stubs_used
            libs = list(dict.fromkeys(f"{s['ga']}:{s['version']}" for s in memo_for(self.ws).stubs))
            # 앞선 실행이 만든 최소 pom으로 조용히 빌드된 라이브러리도 같은 줄에 넣는다
            for used in stubs_used(self.cfg, known_coordinates(self.ws), skip=set(libs)):
                lib = f"{used['ga']}:{used['version']}"
                if lib not in libs:
                    libs.append(lib)
                    self.ws.journal({"event": "pomless_stub_used", **used})
                    log.info("maven: %s builds on a minimal pom an earlier run wrote (%s) — the repository has no pom "
                             "for it", lib, used["path"])
            if not libs:
                return
            self._flag(FLAG)
            if FLAG not in report.flags:
                report.flags.append(FLAG)
            line = handover_line(libs)
            if line not in report.manual_followups:
                report.manual_followups.append(line)
        except Exception as e:  # noqa: BLE001 - 안내 때문에 실행을 멈추지 않는다
            log.debug("pomless note failed: %s: %s", type(e).__name__, e)

    def _webxml_record(self) -> tuple[str, list[dict[str, str]]] | None:
        """재구성이 만든 등록 클래스의 경로와 등록 기록을 반환한다. 성공한 마지막 재구성의 것이고, 없으면 None이다."""
        res = self._webxml_result()
        return (str(res.web_xml_file), list(res.web_xml_registrations)) if res is not None else None

    def _webxml_result(self) -> Any:
        """등록 클래스를 만든 성공한 마지막 재구성 결과를 반환한다. 없으면 None이다."""
        for res in reversed(list(getattr(self, "_restructure_results", None) or [])):
            if getattr(res, "ok", True) and getattr(res, "web_xml_file", None) and \
                    getattr(res, "web_xml_registrations", None):
                return res
        return None

    def _finalize_webxml_disabled(self, report: RunReport) -> None:
        """재구성이 web.xml에서 만든 등록이 결과 코드에 살아 있는지 확인하고, 아니면 등록마다 인수인계 줄과 플래그를 남긴다.
        버전을 바꾼 라이브러리에서 오는 등록도 한 줄씩 알린다. 예외를 던지지 않는다.

        Compares the restructure's record with the final generated class (`sbmig.loop.webxml_disabled`, each
        registration by its own bean method). The reason of a missing registration comes from a `MIGRATION-TODO
        web.xml` marker or from what the run knows (the class mapped to a library whose Jakarta lookup found
        nothing); the library from the fix loop's line-class record, else a blocked item, else the marker text.
        A class that is gone or unreadable makes every registration "could not be confirmed". Then, in its own
        guard so that a failure there never drops those lines, every registration whose library version the run
        changed gets one line (`_webxml_library_changes`).
        Contract: `docs/INTERFACES.md` "v2.1z-dd"."""
        if self._dry_run:
            return
        inserted = 0
        records: list[dict[str, str]] = []
        try:
            # 재구성의 등록 클래스와, 업그레이드가 만든 웹 모듈마다의 등록 클래스를 같은 방법으로 확인한다
            targets: list[tuple[str, list[dict[str, str]]]] = []
            rec = self._webxml_record()
            if rec is not None:
                targets.append(rec)
            u = getattr(report, "upgrade", None)
            if u is not None and getattr(u, "upgraded", False):
                targets += [(str(w.get("file", "")), list(w.get("registrations") or []))
                            for w in list(getattr(u, "web_xml", None) or []) if isinstance(w, dict) and w.get("file")]
            upgrade_safeguards = bool(u is not None and getattr(u, "upgraded", False) and getattr(u, "safeguards", None))
            if not targets and not upgrade_safeguards:
                return
            from sbmig.loop.notes import table_entry as _entry
            from sbmig.loop.webxml_disabled import (FLAG, MAX_BYTES, SAFEGUARD_FLAG, UNCONFIRMED_GONE,
                                                    UNCONFIRMED_UNREADABLE, check_registrations, handover_line)
            loop = self.loop
            known: dict[str, str] = {cls: g.coordinates
                                     for cls, (g, _how) in (getattr(loop, "line_class_libraries", None) or {}).items()}
            for it in self.blocked.items():
                if it.owner_class and it.artifact is not None and it.owner_class not in known:
                    known[it.owner_class] = it.artifact.coordinates
            lookups: dict[str, list[str]] = dict(getattr(loop, "jakarta_lookups", None) or {})
            lines: list[str] = []
            for path, record in targets:
                records += record
                text: str | None = None
                why = ""
                try:
                    p = self.ws.abs(path)
                    if not p.is_file():
                        why = UNCONFIRMED_GONE.format(path=path)
                    elif p.stat().st_size > MAX_BYTES:
                        why = UNCONFIRMED_UNREADABLE.format(path=path)
                    else:
                        text = self.ws.read(path)
                except Exception:  # noqa: BLE001 - 읽지 못한 파일은 확인하지 못한 것으로 둔다
                    text, why = None, UNCONFIRMED_UNREADABLE.format(path=path)
                for f in check_registrations(text, record):
                    lib = known.get(f.cls) or (f.marker.library if f.marker is not None else "")
                    key = ":".join(lib.split(":")[:2]) if lib else ""
                    none_found = bool(key) and key in lookups and not lookups[key]
                    # 실행이 라이브러리를 찾았고 Jakarta 빌드가 없다는 것을 알면 그것이 이유다
                    reason = f.marker is not None or (bool(f.cls in known) and none_found)
                    entry = _entry(key, self.cfg) if key and reason else None
                    since = str(getattr(entry, "jakarta_since", "") or "") if entry is not None else ""
                    lines.append(handover_line(f, path, lib, none_found=none_found, jakarta_since=since, why=why,
                                               known=reason))
            # 생성 클래스가 넣은 안전장치(forward 뒤 응답을 열어 두는 빈)는 등록이 아니지만, 사라지면 알린다
            res = self._webxml_result() if hasattr(self, "_webxml_result") else None
            guard = str(getattr(res, "web_xml_safeguard", "") or "") if res is not None else ""
            sha = str(getattr(res, "web_xml_safeguard_sha256", "") or "") if res is not None else ""
            rows = list(getattr(res, "safeguards", None) or []) if res is not None else []
            # 보완 파일 기록이 있으면 그 기록을 본다. 예전 실행의 결과에는 클래스 경로 하나만 있다
            if rows:
                guard_lines = self._restructure_safeguard_lines(rows, report)
            else:
                guard_lines = self._webxml_guard_lines(guard, report, sha) if guard else []
            gone = self._upgrade_safeguards_gone(report) if upgrade_safeguards else []
            # 등록이 빠진 것과 보완 파일이 바뀐 것은 플래그가 따로 있다
            for flag, hit in ((FLAG, bool(lines)), (SAFEGUARD_FLAG, bool(guard_lines or gone))):
                if hit:
                    self._flag(flag)
                    if flag not in report.flags:
                        report.flags.append(flag)
            if lines:
                self.ws.journal({"event": "webxml_registration_disabled", "lines": lines})
            if guard_lines or gone:
                self.ws.journal({"event": "webxml_safeguard_missing", "lines": guard_lines,
                                 **({"upgrade": gone} if gone else {})})
            first = [x for x in dict.fromkeys(lines + guard_lines) if x not in report.manual_followups]
            report.manual_followups[:0] = first
            inserted = len(first)
        except Exception as e:  # noqa: BLE001 - 보고서는 반드시 남긴다
            log.warning("web.xml registration check failed: %s: %s", type(e).__name__, e)
            return
        # 바뀐 라이브러리 줄은 따로 지킨다. 실패해도 위의 줄과 플래그는 남는다
        try:
            changed = self._webxml_library_changes(records) if records else []
            if changed:
                self.ws.journal({"event": "webxml_library_changed", "lines": changed})
                new = [x for x in dict.fromkeys(changed) if x not in report.manual_followups]
                report.manual_followups[inserted:inserted] = new
        except Exception as e:  # noqa: BLE001 - 보고서는 반드시 남긴다
            log.warning("web.xml library version check failed: %s: %s", type(e).__name__, e)

    def _safeguards_not_as_written(self, rows: list[dict[str, Any]]) -> list[dict[str, str]]:
        """보완 파일 기록을 차례로 보고, 결과에 쓴 그대로 있지 않은 파일을 {kind, path, module} 목록으로 반환한다.
        재구성과 업그레이드가 같은 기록 모양을 쓰고, 이 함수 하나로 판단한다. 예외를 던지지 않는다.

        A row with `sha256` is as written only when the file's bytes still have that digest (`as_written`); a
        generated safeguard is never interpreted. A row without one (a record of an older run) is judged by
        `safeguard_live` (class) / `context_xml_live` (`context.xml`). Contract: docs/INTERFACES.md "v2.1z-di"."""
        from sbmig.loop.webxml_disabled import MAX_BYTES, as_written, context_xml_live, safeguard_live
        gone: list[dict[str, str]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            path, kind, bean = str(row.get("path", "")), str(row.get("kind", "")), str(row.get("bean", ""))
            if not path or kind not in SAFEGUARD_KINDS:
                continue
            data: bytes | None = None
            try:
                p = self.ws.abs(path)
                if p.is_file() and p.stat().st_size <= MAX_BYTES:
                    data = p.read_bytes()
            except Exception:  # noqa: BLE001 - 읽지 못한 파일은 없는 것으로 본다
                data = None
            sha = str(row.get("sha256", "") or "")
            if sha:
                live = as_written(data, sha)
            else:
                # 예전 실행의 기록에는 해시가 없다. 그때는 내용으로 판단한다
                text = data.decode("utf-8", errors="replace") if data is not None else None
                live = context_xml_live(text) if kind == "context-xml" else safeguard_live(text, bean)
            if not live:
                gone.append({"kind": kind, "path": path, "module": str(row.get("module", "") or "")})
        return gone

    def _restructure_safeguard_lines(self, rows: list[dict[str, Any]], report: RunReport) -> list[str]:
        """재구성이 만든 보완 파일 가운데 결과에 쓴 그대로 있지 않은 파일마다 인수인계 줄 하나를 반환한다.
        그 파일을 「만들었다」고 하는 재구성의 줄은 뺀다. 두 줄이 서로 다른 말을 하지 않게 하기 위해서다.

        Rows of `RestructureResult.safeguards`, walked by `_safeguards_not_as_written`. A changed keep-open class
        withdraws the line starting `KEEP_OPEN_PREFIX`, a changed JSP mapping class the line that says sbmig added
        it; a changed `context.xml` adds its own line and cuts the keep-open line before what the WAR's
        `context.xml` sets (`KEEP_OPEN_WAR_TAIL`), so the two lines never contradict each other."""
        from sbmig.loop.webxml_disabled import safeguard_changed_line
        from sbmig.restructure.tomcat_safeguards import JSP_MAPPING_CLASS, KEEP_OPEN_PREFIX, KEEP_OPEN_WAR_TAIL
        gone = self._safeguards_not_as_written(rows)
        kinds = {g["kind"] for g in gone}
        if "keep-open" in kinds:
            report.manual_followups[:] = [x for x in report.manual_followups if not str(x).startswith(KEEP_OPEN_PREFIX)]
        elif "context-xml" in kinds:
            # 클래스는 그대로다. 그 줄에서 바뀐 context.xml이 무엇을 정한다는 뒷부분만 뺀다
            report.manual_followups[:] = [str(x).split(KEEP_OPEN_WAR_TAIL, 1)[0] if str(x).startswith(KEEP_OPEN_PREFIX)
                                          and KEEP_OPEN_WAR_TAIL in str(x) else x for x in report.manual_followups]
        if "jsp-mapping" in kinds:
            # 「sbmig가 클래스를 더했다」는 *.jsp 줄만 뺀다. 만들지 못했다는 줄은 남는다
            report.manual_followups[:] = [x for x in report.manual_followups
                                          if not (str(x).startswith("web.xml maps ") and "sbmig added `" in str(x)
                                                  and JSP_MAPPING_CLASS in str(x))]
        return [safeguard_changed_line(g["path"], g["kind"]) for g in gone]

    def _upgrade_safeguards_gone(self, report: RunReport) -> list[dict[str, str]]:
        """업그레이드가 만든 보완 파일이 결과에 쓴 그대로 있지 않으면 그 파일들을 반환한다.
        그 파일을 「만들었다」고 하는 확인 항목은 빼고, 그대로가 아니라는 항목을 하나씩 넣는다. 예외를 던지지 않는다.

        A row with `sha256` is as written only when the file's bytes still have that digest (`as_written`): a
        generated safeguard is not the fix loop's to change, so its content is never interpreted. A row without
        one (a record of an older run) is judged as before: `safeguard_live` for a class, `context_xml_live` for
        `context.xml`. A gone row: its `*-written` items are withdrawn from `report.upgrade.items` (the first
        paragraph's list of generated classes reads them), one item `<kind>-removed` takes their place, and the
        `context-xml-written` item of the SAME web module (`module`) becomes `context-xml-class-changed` when that
        module's keep-open class is not as written. `upgrade/items.json` gets the same changes. Contract:
        docs/INTERFACES.md "v2.1z-di"."""
        u = report.upgrade
        rows = [r for r in list(getattr(u, "safeguards", None) or []) if isinstance(r, dict)]
        gone = self._safeguards_not_as_written(rows)
        if not gone:
            return []
        paths = {g["path"] for g in gone}
        # 클래스가 사라진 웹 모듈의 context.xml만 말을 바꾼다
        modules = {g["module"] for g in gone if g["kind"] == "keep-open" and g["module"]}
        alone = {str(r.get("path", "")) for r in rows if r.get("kind") == "context-xml"
                 and str(r.get("module", "") or "") in modules and str(r.get("path", "")) not in paths}
        written = ("keep-open-written", "jsp-mapping-written", "context-xml-written", "context-xml-written-alone",
                   "context-xml-class-changed")

        def withdrawn(it: Any) -> bool:
            return (isinstance(it, dict) and it.get("code") == "WEB_FOLLOWUP" and str(it.get("file", "")) in paths
                    and str(it.get("what", "") or "").split(": ", 1)[0] in written)

        def reword(items: list[Any]) -> None:
            for it in items:
                if isinstance(it, dict) and it.get("code") == "WEB_FOLLOWUP" and it.get("what") == \
                        "context-xml-written" and str(it.get("file", "")) in alone:
                    it["what"] = "context-xml-class-changed"

        kept = [it for it in list(u.items or []) if not withdrawn(it)]
        dropped = len(u.items or []) - len(kept)
        reword(kept)
        added = [{"code": "WEB_FOLLOWUP", "file": g["path"], "what": f"{g['kind']}-removed"} for g in gone]
        u.items = kept + added
        u.items_total = max(0, int(u.items_total or 0) - dropped + len(added))
        # 실행 폴더의 전체 항목 목록도 같게 고친다. 실패해도 보고서는 그대로 간다
        try:
            from sbmig.loop import upgrade as up
            f = self.ws.run_dir / up.UPGRADE_DIR / up.ITEMS_FILE
            if f.is_file():
                listed = [r for r in json.loads(f.read_text(encoding="utf-8")) if not withdrawn(r)]
                reword(listed)
                f.write_text(json.dumps(listed + added, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as e:  # noqa: BLE001 - 목록 파일을 고치지 못해도 보고서는 남긴다
            log.debug("upgrade items.json not updated: %s: %s", type(e).__name__, e)
        log.warning("업그레이드가 만든 보완 파일이 쓴 그대로가 아님: %s", ", ".join(sorted(paths)))
        return [{"kind": g["kind"], "path": g["path"]} for g in gone]

    def _webxml_guard_lines(self, guard: str, report: RunReport, sha256: str = "") -> list[str]:
        """생성한 안전장치 클래스(forward 뒤 응답을 열어 두는 빈)가 결과에 쓴 그대로 있지 않으면 그 사실을 한 줄로 반환한다.
        그때는 재구성이 남긴 「설정했다」는 줄을 지운다. 두 줄이 서로 다른 말을 하지 않게 하기 위해서다.

        `guard` is the class's path (`RestructureResult.web_xml_safeguard`). With `sha256`
        (`RestructureResult.web_xml_safeguard_sha256`) the file must still have exactly those bytes; a changed or
        removed file gives `safeguard_changed_line`. Without it (a result of an older run): gone, unreadable, no
        `@Bean` method of the recorded name, or a method that only returns `null` gives `safeguard_line`. The
        `META-INF/context.xml` for an external Tomcat is not checked."""
        from sbmig.loop.webxml_disabled import (MAX_BYTES, as_written, safeguard_changed_line, safeguard_line,
                                                safeguard_live)
        from sbmig.restructure.restructurer import KEEP_OPEN_BEAN, KEEP_OPEN_PREFIX
        data: bytes | None = None
        try:
            p = self.ws.abs(guard)
            if p.is_file() and p.stat().st_size <= MAX_BYTES:
                data = p.read_bytes()
        except Exception:  # noqa: BLE001 - 읽지 못한 파일은 없는 것으로 본다
            data = None
        if sha256:
            if as_written(data, sha256):
                return []
            line = safeguard_changed_line(guard)
        else:
            if safeguard_live(data.decode("utf-8", errors="replace") if data is not None else None, KEEP_OPEN_BEAN):
                return []
            line = safeguard_line(guard, KEEP_OPEN_BEAN)
        report.manual_followups[:] = [x for x in report.manual_followups if not str(x).startswith(KEEP_OPEN_PREFIX)]
        return [line]

    def _webxml_library_changes(self, record: list[dict[str, str]]) -> list[str]:
        """web.xml이 등록한 클래스의 라이브러리 버전을 이번 실행이 바꿨으면 등록마다 한 줄을 반환한다. 예외를 던지지 않는다.

        The old coordinates: the fix loop's line-class record, else the as-is declared dependency whose jar holds
        the class. The new: the final poms' declaration of the same g:a (a managed one through the chain or the
        target Boot BOM), else the `sbmig-jakarta` swap of that g:a when the final poms still declare it. Only
        when both are known and differ. Contract: `docs/INTERFACES.md` "v2.1z-dd"."""
        loop = self.loop
        if loop is None or not record:
            return []
        from sbmig.build.class_provider import PLATFORM_PREFIXES, declared_provider
        from sbmig.build.depchanges import major_of
        from sbmig.core.models import GAV
        from sbmig.loop.webxml_disabled import library_changed_line
        from sbmig.triage.blocked import is_project_class
        try:
            from sbmig.build.mvn import local_repo_path
            repo = local_repo_path(self.cfg)
        except Exception:  # noqa: BLE001
            repo = None
        known = dict(getattr(loop, "line_class_libraries", None) or {})
        swaps = dict(getattr(loop, "jakarta_swaps", None) or {})
        final: dict[str, str | None] = {}
        for pom, g in loop._declared_dependencies():
            v = g.version
            if v and "${" in v:
                ed = loop._pom_editor(pom)
                try:
                    v = ed.resolve(v) if ed is not None else None
                except Exception:  # noqa: BLE001
                    v = None
                v = None if v and "${" in v else v
            if not v:
                kv = loop._known_version(g.key, None)
                v = kv[1] if kv else None
            final.setdefault(g.key, v)
        asis: list[GAV] | None = None
        out: list[str] = []
        for r in record:
            cls = r.get("cls", "")
            if not cls or cls.startswith(PLATFORM_PREFIXES) or is_project_class(self.ws, self.profile, cls):
                continue
            old = known[cls][0] if cls in known else None
            if old is None:
                if asis is None:
                    asis = self._asis_declared(loop)
                old = declared_provider(repo, asis, cls)
            if old is None or not old.version:
                continue
            if old.key in final and final[old.key]:
                new = GAV(group_id=old.group_id, artifact_id=old.artifact_id, version=final[old.key])
            elif old.key in swaps:
                try:
                    new = GAV.parse(swaps[old.key])
                except ValueError:
                    continue
                if new.key not in final:
                    continue                             # 되돌려져 최종 pom에 없다
                new = new.model_copy(update={"version": final[new.key] or new.version})
            else:
                continue
            if not new.version or (new.key == old.key and new.version == old.version):
                continue
            major = major_of(old.version) is not None and major_of(new.version) is not None and \
                major_of(old.version) != major_of(new.version)
            out.append(library_changed_line(r.get("kind", ""), r.get("name", ""), cls, old.coordinates,
                                            new.coordinates, major=major))
        return out

    def _asis_declared(self, loop: Any) -> list[Any]:
        """as-is pom들이 선언한 의존성을 as-is 빌드의 버전으로 반환한다. 버전을 모르면 None으로 둔다."""
        out: list[Any] = []
        seen: set[str] = set()
        for pi in [*(getattr(self.profile, "poms", None) or [])]:
            for g in getattr(pi, "dependencies", None) or []:
                if not g.group_id or not g.artifact_id or g.key in seen:
                    continue
                seen.add(g.key)
                v = g.version if g.version and "${" not in g.version else None
                if not v:
                    try:
                        v = loop._versions().asis_fact(g.key)[0]
                    except Exception:  # noqa: BLE001
                        v = None
                out.append(g.model_copy(update={"version": v}))
        return out

    def _flag(self, flag: str) -> None:
        if self.report is not None and flag not in self.report.flags:
            self.report.flags.append(flag)

    def _finalize_operator_checks(self, report: RunReport) -> None:
        """보고서의 "운영자 확인 필요" 항목을 만든다. 예외를 던지지 않는다.
        수정 시도와 구조 검토가 만든 메이저 업그레이드와 라이브러리 교체마다 하나씩 만든다. 플래그 ``major-upgrade``를 붙인다.
        최종 결과에 남은 변경만 넣는다. 같은 (pom, 라이브러리, 버전)은 마지막 시도의 것 하나만 남긴다.

        Result in `report.operator_checks`; filtering by `still_applied` (see `_operator_checks`)."""
        try:
            checks = self._operator_checks(report)
        except Exception as e:  # noqa: BLE001 - 이것 때문에 보고서를 잃으면 안 된다
            log.warning("operator checks failed: %s: %s", type(e).__name__, e)
            return
        report.operator_checks = checks
        if checks:
            self._flag("major-upgrade")
            log.warning("운영자 확인 필요: 메이저 업그레이드 %d건 (report Handover \"운영자 확인 필요\")", len(checks))
            self.ws.journal({"event": "operator_checks", "count": len(checks),
                             "changes": [c.change.text for c in checks]})

    def _operator_checks(self, report: RunReport) -> list:
        """운영자 확인 항목을 모아 반환한다.
        구조 검토 커밋 -> 오류 목록의 시도(라운드, 번호 순) 순서로 모은다. 그중 최종 결과에 남은 것만 ``still_applied``로 거른다.
        적용되지 않았거나, 악화되어 되돌렸거나, 적용에 실패한 시도는 뺀다. 오류 목록이 없으면 FixAttempt 기록을 쓴다."""
        from sbmig.core.models import OperatorCheck

        from .fixloop import ROLLED_BACK_NOTE
        by_commit = {a.commit: a for pr in report.phases for a in pr.attempts if a.commit}
        found: dict[tuple, OperatorCheck] = {}

        def add(ch: Any, **kw: Any) -> None:
            key = (ch.path, ch.key, ch.after)
            found.pop(key, None)                    # 같은 변경은 마지막 시도의 가이드와 커밋을 쓴다

            found[key] = OperatorCheck(kind="library_replaced" if ch.kind == "replaced" else "major_upgrade",
                                       change=ch, **kw)

        rv = report.structure_review
        if rv is not None and rv.commit and not rv.reverted:
            ans = rv.answer
            for ch in rv.major_upgrades or []:
                add(ch, source="review", commit=rv.commit or "", guide=(ans.verify if ans is not None else "") or "",
                    guide_source=self._review_guide_source or ("llm" if ans is not None and ans.verify else "sbmig"))
        tries: list[tuple[str, Any]] = []
        seen: set[tuple] = set()
        for e in list(self.errors.entries() or []):
            for t in getattr(e, "tries", None) or []:
                k = (getattr(e, "case_id", ""), getattr(t, "n", 0), getattr(t, "round", 0))
                if k in seen or not getattr(t, "major_upgrades", None) or getattr(t, "source", "") == "review":
                    continue
                seen.add(k)
                tries.append((str(getattr(e, "case_id", "") or ""), t))
        tries.sort(key=lambda ct: (getattr(ct[1], "round", 0), getattr(ct[1], "n", 0)))
        if tries:
            for case_id, t in tries:
                if getattr(t, "applied", "none") == "none" or t.result in ("regressed", "reverted", "apply_failed") \
                        or ROLLED_BACK_NOTE in (t.note or ""):
                    continue
                att = by_commit.get(t.commit) if t.commit else None
                for ch in t.major_upgrades:
                    add(ch, case_id=case_id, source=f"fix r{t.round} try {t.n}", commit=t.commit or "",
                        guide=t.verify or "",
                        guide_source=(getattr(t, "verify_source", "") or (att.verify_source if att is not None
                                                                           and att.verify_source else "sbmig")),
                        files=list(t.files or []))
        else:                                       # 오류 목록이 없으면 같은 정보를 가진 시도 기록을 쓴다
            for pr in report.phases:
                for a in pr.attempts:
                    if not a.major_upgrades or not a.applied or a.outcome in ("regressed", "reverted",
                                                                               "apply_failed") \
                            or any(n.startswith(ROLLED_BACK_NOTE) for n in a.notes):
                        continue
                    for ch in a.major_upgrades:
                        add(ch, case_id=a.script_case_id, source=f"fix {a.id}", commit=a.commit or "",
                            guide=a.verify, guide_source=a.verify_source or "sbmig",
                            files=list(dict.fromkeys(c.new_path or c.path for c in a.changes)))
        out = []
        for c in found.values():
            if self._still_applied(c.change):
                out.append(c)
        return out

    def _still_applied(self, change: Any) -> bool:
        """그 변경이 최종 결과에 아직 남아 있으면 True를 반환한다.
        판단하지 못하면 남은 것으로 본다. 놓치는 것보다 한 번 더 보여 주는 편이 낫다.

        `sbmig.build.depchanges.still_applied`."""
        try:
            from sbmig.build.depchanges import still_applied
            return bool(still_applied(self.ws, change))
        except Exception as e:  # noqa: BLE001
            log.debug("still_applied(%s) unavailable: %s: %s", getattr(change, "key", "?"), type(e).__name__, e)
            return True

    # ------------------------------------------------------------------ 마무리
    def _finalize_blocked(self, report: RunReport, unresolved: list[BuildError]) -> None:
        """보고서의 차단 목록을 만든다. 이 실행의 모든 차단 항목을 id 기준으로 중복 없이 모은다.
        최종 빌드가 성공했으면 오류가 더 이상 보이지 않는 항목은 뺀다.
        다만 테스트를 건너뛰어서 통과한 테스트 오류 항목은 남긴다."""
        items: list[BlockedItem] = []
        for it in [*self.blocked.items(), *(b for pr in report.phases for b in pr.blocked)]:
            if all(x.id != it.id for x in items):
                items.append(it)
        if report.success:
            still = {e.signature for e in unresolved}
            kept: list[BlockedItem] = []
            for it in items:
                tests_only = bool(it.errors) and all(e.kind == ErrorKind.TEST_COMPILE for e in it.errors)
                runtime_only = bool(it.errors) and all(e.kind == ErrorKind.TEST_FAILURE for e in it.errors)
                if (tests_only and "test-compile-skipped" in report.flags) or \
                        (runtime_only and "tests-skipped" in report.flags) or (set(it.signatures) & still):
                    kept.append(it)
                else:
                    self.ws.journal({"event": "blocked_resolved", "id": it.id, "reason": it.reason.value,
                                     "note": "not present in the green final build"})
            items = kept
        report.blocked = items

    def _resolve_javax_inventory(self) -> Optional[Callable]:
        """javax jar 목록을 만드는 함수를 반환한다. 꺼져 있으면 None을 반환한다.
        주입된 함수가 있으면 그것을 쓴다. False가 주입됐으면 끈다.
        기본 구현 ``sbmig.build.deptree``는 mvn을 실행하므로 실제 Maven일 때만 쓴다."""
        if self._javax_inventory is False:
            return None
        if self._javax_inventory is not None:
            return self._javax_inventory
        if not self._real_maven:
            return None
        from sbmig.build.deptree import javax_api_inventory
        return javax_api_inventory

    def _javax_jars(self, report: RunReport) -> Optional[list]:
        """javax EE API jar 목록을 ``mvn dependency:tree``로 구한다. 건너뛰거나 실패하면 None을 반환한다.

        Runs at the project root (`sbmig.build.deptree`). After `_prefetch_before_removal` the stored answer is
        returned instead, because the root pom it needs is gone (docs/INTERFACES.md "v2.1z-co")."""
        if getattr(self, "_javax_prefetched", False):
            return self._javax_prefetch
        if not getattr(self.cfg.report, "javax_api_inventory", True) or self._dry_run:
            return None
        if not any(pr.phase in (Phase.SPRING, Phase.TRANSFORM) for pr in report.phases):
            return None                              # jakarta 변환을 하지 않았으면 찾을 것이 없다
        fn = self._resolve_javax_inventory()
        if fn is None:
            return None
        try:
            return list(fn(self.ws, self.cfg, self.profile) or [])
        except Exception as e:
            log.warning("javax API inventory failed: %s: %s", type(e).__name__, e)
            return None

    def _prefetch_before_removal(self, report: RunReport) -> None:
        """임시 루트 pom을 지우기 전에 루트에서 실행하는 Maven 호출의 결과를 받아 둔다. 지금은 javax jar 목록 하나다.
        마무리가 나중에 이 결과를 쓴다. 예외를 던지지 않는다.

        The only Maven call after the removal point that starts at the project root is the javax inventory
        (`_finalize_javax_inventory`); the chained remediation builds the verify steps' targets (the module dir)."""
        self._javax_prefetch = self._javax_jars(report)
        self._javax_prefetched = True

    def _finalize_javax_only_jars(self, report: RunReport, errors: list[BuildError]) -> None:
        """프로젝트 안의 jar 가운데 Jakarta를 지원하지 않는 것을 찾아 보고서에 남긴다. 실패해도 실행에는 영향이 없다.
        ``errors``는 최종 빌드에 남은 오류다. Jakarta로 바꾸지 않은 실행과 dry run에서는 하지 않는다. Contract: docs/INTERFACES.md "v2.1z-gl"."""
        if self._dry_run or not any(pr.phase in (Phase.SPRING, Phase.TRANSFORM) for pr in report.phases):
            return
        try:
            from sbmig.analyze.javax_jars import find_javax_jars, jakarta_run
            if not jakarta_run(report, self.cfg):
                return
            loop = getattr(self, "loop", None)
            replaced = loop._system_swapped() if loop is not None else []
            left = [*errors, *(e for b in report.blocked for e in b.errors)]     # 막힌 항목은 오류를 일부만 담는다
            report.javax_only_jars = find_javax_jars(self.ws, self.cfg, self.profile, left, replaced)
        except Exception as e:  # noqa: BLE001 - 안내 한 줄 때문에 실행이 실패하지 않게 한다
            log.warning("javax-only jar check failed: %s: %s", type(e).__name__, e)

    def _finalize_javax_inventory(self, report: RunReport) -> None:
        """최종 빌드 뒤 classpath에 남은 javax EE API jar를 ``mvn dependency:tree``로 찾는다.
        그 jar를 끌어오는 직접 의존성도 찾는다. 보고서 섹션, 플래그 ``javax-api-on-classpath``, 후속 조치를 남긴다.
        javax 관련 차단 항목에는 원인 의존성(via)과 그 라이브러리를 바꾸라는 제안을 붙인다. 실패해도 실행에는 영향이 없다.

        Skipped when no jakarta migration phase ran (`Phase.SPRING` / `Phase.TRANSFORM`) or
        `report.javax_api_inventory` is off. The jars come from `_javax_jars` (taken before a root pom removal)."""
        jars = self._javax_jars(report)
        if jars is None:
            return
        report.javax_api_jars = jars
        try:
            from .blocked_registry import fill_via
            fill_via(self.blocked.items(), jars, self.cfg)
            # 프레임워크 프로젝트에서 javax jar가 프레임워크 아티팩트를 거쳐 들어왔으면 제안 문구에 그 아티팩트를 넣는다
            from .fixloop import framework_via_suggestions
            framework_via_suggestions(self.blocked.items(), self.profile, self.cfg)
        except Exception as e:  # pragma: no cover - 보고서는 반드시 남긴다
            log.warning("blocked via attribution failed: %s: %s", type(e).__name__, e)
        vias = list(dict.fromkeys(j.via.coordinates for j in jars if j.via is not None))
        self.ws.journal({"event": "javax_api_inventory", "jars": [j.artifact.coordinates for j in jars],
                         "via": vias})
        if not jars:
            return
        if "javax-api-on-classpath" not in report.flags:
            report.flags.append("javax-api-on-classpath")
        named = ", ".join(f"`{v}`" for v in vias[:3]) + (f" (+{len(vias) - 3} more)" if len(vias) > 3 else "")
        if not named:
            named = "declared directly in the poms (remove them)"
        fu = (f"{len(jars)} javax API jar(s) still on the classpath after the migration (see the report section) — "
              f"the libraries that drag them in need Jakarta builds: {named}")
        if fu not in report.manual_followups:
            report.manual_followups.append(fu)

    def _finalize_advisories(self, report: RunReport) -> None:
        """라이브러리 권고를 마무리한다. 최종 결과에서 다시 확인하고 후속 조치와 인수인계 섹션을 만든다.
        예외를 던지지 않는다. 종료 코드도 바꾸지 않는다.

        Re-detection sets each finding's `outcome`; the Handover = versions replaced + "from here on, your
        team"."""
        findings = list(report.advisories or [])
        if findings and not self._dry_run:
            try:
                from sbmig.advisory import verify_advisories
                verified = verify_advisories(findings, self.ws, self.cfg)
                if verified is not None:
                    findings = list(verified)
                    report.advisories = findings
                self._kept_only_artifacts(findings)
            except Exception as e:
                log.warning("advisory verification failed: %s", e)
                self.ws.journal({"event": "advisories_verified", "error": f"{type(e).__name__}: {e}"})
            self._leftovers_not_replaced(findings)
            self.ws.journal({"event": "advisories_verified",
                             "findings": [{"id": f.advisory_id, "policy": f.policy, "outcome": f.outcome}
                                          for f in findings]})
        if findings:
            self._advisory_usage(report, findings)
            self._attribute_llm_fixes(report, findings)
            try:
                from sbmig.advisory import followups_for
                fus = list(followups_for(findings) or [])
            except Exception as e:
                log.warning("advisory follow-ups unavailable: %s", e)
                fus = []
            report.manual_followups += [f for f in dict.fromkeys(fus) if f not in report.manual_followups]
        self._framework_library_lines(report)
        if self.profile is None:
            # 접수에서 거부한 Struts 1 프로젝트는 프로필이 없어도 거부 사실과 규모를 인수인계 맨 앞에 둔다
            if "struts1-project" in report.flags or "framework-version-unsupported" in report.flags:
                from sbmig.report.handover import build_handover
                report.handover = build_handover(None, self.ws, report, cfg=self.cfg)
            return
        effective: dict = {}
        try:
            from sbmig.build.effective import load_effective
            effective = load_effective(self.ws) or {}
        except Exception as e:
            log.debug("as-is effective pom unavailable for the handover: %s", e)
        try:
            from sbmig.report.handover import build_handover
            report.handover = build_handover(self.profile, self.ws, report, effective=effective, cfg=self.cfg)
        except Exception as e:  # pragma: no cover - build_handover는 예외를 던지지 않는다
            log.warning("handover failed: %s", e)
            return
        h = report.handover
        self.ws.journal({"event": "handover", "changes": len(h.changes), "carried_over": len(h.carried_over),
                         "from_here": len(h.from_here)})

    def _advisory_usage(self, report: RunReport, findings: list) -> None:
        """usage 절이 있는 권고마다 프로젝트가 그 라이브러리를 쓰는 방식을 실행이 남긴 트리에서 읽어 기록한다.
        교체된 권고는 읽지 않는다. 멈춘 실행은 멈춘 때의 트리를 읽었다고 적는다. 예외를 던지지 않는다.

        Journal `advisory_usage` (library, case, file counts, why incomplete; no path, no content, no value).
        Contract docs/INTERFACES.md "v2.1z-eg"."""
        try:
            from sbmig.advisory.usage import apply_usage
            from sbmig.report.guide_ko import _aborted
            todo = [f for f in findings if f.outcome != "replaced"]
            records = apply_usage(todo, self.ws, self.cfg, self.profile, flags=list(report.flags or []),
                                  as_left=_aborted(report))
        except Exception as e:  # noqa: BLE001 - 보고서는 이 기록 없이도 쓴다
            log.warning("advisory usage not read: %s: %s", type(e).__name__, e)
            return
        if records:
            self.ws.journal({"event": "advisory_usage", "advisories": records})

    def _leftovers_not_replaced(self, findings: list) -> None:
        """교체됐다고 판정된 권고 가운데 최종 트리에 고칠 흔적이 남은 라이브러리는 still-present로 바꾼다. 예외를 던지지 않는다.

        Only the libraries `completion.libraries` lists; `property` rows (report-only) never change an outcome;
        a scan that did not finish changes nothing. The note names up to five leftovers (`completion: leftovers
        remain (<kind> <what> in <file>, …)`). Contract: docs/INTERFACES.md "v2.1z-cs"."""
        try:
            libs = set(getattr(getattr(self.cfg, "completion", None), "libraries", None) or [])
            todo = [f for f in findings if f.outcome == "replaced" and f.advisory_id in libs]
            if not todo:
                return
            from sbmig.analyze.leftovers import actionable, scan_leftovers
            asis = self._asis_maps(RunReport.model_construct(advisories=list(findings)))
            scan = scan_leftovers(self.ws, self.cfg, [f.advisory_id for f in todo], **asis)
            if not scan.complete:
                return
            rows = actionable(scan.rows)
            for f in todo:
                mine = [r for r in rows if r.library == f.advisory_id]
                if not mine:
                    continue
                f.outcome = "still-present"
                shown = ", ".join(f"{r.kind} {r.what} in {r.file}" for r in mine[:5]) + (" …" if len(mine) > 5 else "")
                note = f"completion: leftovers remain ({shown})"
                if note not in f.notes:
                    f.notes.append(note)
        except Exception as e:  # noqa: BLE001 - 권고 결과 때문에 보고서를 잃지 않게 한다
            log.warning("advisory leftovers not checked: %s: %s", type(e).__name__, e)

    @staticmethod
    def _attribute_llm_fixes(report: RunReport, findings: list) -> None:
        """권고 힌트를 넣고 성공한 LLM 수정이 있으면, 그 수정이 바꾼 파일과 원인 첫 문장을 권고에 붙인다.
        인수인계에서 LLM이 그 권고를 어떻게 처리했는지 보여 주기 위해서다. 인수인계를 만들기 전에 호출한다.

        Successful = `FixAttempt.advisory_ids` set, a script decision, applied, outcome improved / build_ok,
        cluster not left unresolved. Fills `AdvisoryFinding.llm_fixed_files` / `llm_fix_notes`."""
        good = [a for pr in report.phases for a in pr.attempts
                if a.advisory_ids and a.decision.kind == DecisionKind.SCRIPT and a.applied
                and a.outcome in ("improved", "build_ok") and a.cluster_resolved is not False]
        for f in findings:
            files: list[str] = []
            notes: list[str] = []
            for a in good:
                if f.advisory_id not in a.advisory_ids:
                    continue
                for ch in a.changes:
                    for p in (ch.path, ch.new_path):
                        p = (p or "").replace("\\", "/").removeprefix("./")
                        if p and p not in files:
                            files.append(p)
                note = _first_sentence(a.analysis, 160)
                if note and note not in notes:
                    notes.append(note)
            f.llm_fixed_files, f.llm_fix_notes = files, notes

    def _usage_by_model(self, report: RunReport, plan_usage: Optional[LLMUsage]) -> list[LLMUsage]:
        """수정 시도, 계획 조언, 구조 검토의 LLM 사용량을 모델별로 모아 반환한다. 보고서의 비용 표에 쓴다."""
        by: dict[str, LLMUsage] = {}

        def acc(u: Optional[LLMUsage], fallback: str) -> None:
            if u is None or not (u.calls or u.input_tokens or u.output_tokens):
                return
            # 행 이름은 요청한 모델이다. 비었거나 `unknown` 같은 값이면 시도의 모델과 설정의 모델 순으로 쓴다
            key = asked_model_name(u.model, fallback, self.cfg.llm.model)
            by[key] = by.get(key, LLMUsage(model=key)).add(
                u.model_copy(update={"model": key, "served": served_beside(key, u.served)}))
        for a in [a for pr in report.phases for a in pr.attempts] + list(self._completion_attempts):
            acc(a.llm_usage, a.model or self.cfg.llm.model)
        if plan_usage is not None:
            acc(plan_usage, self.cfg.llm.recipe_model or self.cfg.llm.model)
        for k, u in self._review_usage.items():
            acc(u, k or self.cfg.llm.model)
        for k, u in self._port_usage.items():
            acc(u, k or self.cfg.llm.model)
        for k, u in getattr(self, "_bean_java_usage", {}).items():
            acc(u, k or self.cfg.llm.model)
        return list(by.values())

    def _infra_flags(self, report: RunReport) -> None:
        """인프라 문제로 끝난 실행에 ``infra:<종류>`` 플래그를 붙인다.
        플릿은 이 플래그를 보고 멈춘다. 다음 프로젝트까지 연달아 실패시키지 않기 위해서다.

        Kinds (fleet circuit breaker):
        - `infra:llm`: llm-unavailable / llm-config-error and the run did not succeed
        - `infra:maven`: mvn-not-found or settings-not-found; `infra:jdk`: jdk-not-21 or Maven failing on
          JAVA_HOME
        - `infra:http-blocked` (first, instead of repository): a real Maven HTTP blocker hit
        - `infra:repository`: parent not resolvable, or every remaining error is a resolution error whose text
          points at the repository / network (`_INFRA_REPO_RE`)
        - `infra:disk`, `infra:file-lock`: a failed final build on a full disk / a Windows file lock under
          target/"""
        flags = report.flags
        add: list[str] = []
        if ("llm-unavailable" in flags or "llm-config-error" in flags) and not report.success:
            add.append("infra:llm")                 # 그래도 성공한 실행은 그 이유로 끝난 것이 아니다
        if "mvn-not-found" in flags:
            add.append("infra:jdk" if self._mvn_java_problem else "infra:maven")
        if "jdk-not-21" in flags:
            add.append("infra:jdk")
        if "settings-not-found" in flags:
            add.append("infra:maven")
        # HTTP 차단 미러는 운영자가 Maven settings를 고쳐야 한다. infra:repository와 따로 표시한다
        http_blocked = "aborted:http-blocked" in flags or (not report.success and self._http_blocker_trouble())
        if http_blocked:
            add.insert(0, "infra:http-blocked")
        elif "aborted:parent-not-found" in flags or self._repository_trouble():
            add.append("infra:repository")
        if not report.success and self._disk_full():
            add.append("infra:disk")                # 플릿이 다음 프로젝트까지 실패시키지 않고 멈추게 한다
        # 다시 시도해도 target/ 파일 잠금으로 실패했으면 빌드 PC 환경 문제다. 플릿이 나중에 다시 실행하게 한다
        if not report.success and self._file_lock_trouble():
            add.append("infra:file-lock")
        for f in add:
            if f not in flags:
                flags.append(f)

    def _file_lock_trouble(self) -> bool:
        """실패한 최종 빌드 중 하나라도 Windows 파일 잠금으로 끝났으면 True를 반환한다."""
        from sbmig.build.env_errors import file_lock_hit

        return any(file_lock_hit(f"{e.message}\n{e.raw}", self.cfg) is not None for r in self._verify_results
                   if not r.ok for e in r.errors)

    def _http_blocker_trouble(self) -> bool:
        """실패한 최종 빌드 중 하나라도 Maven의 HTTP 차단 미러에 막혔으면 True를 반환한다."""
        from sbmig.build.env_errors import http_blocker_hit

        return any(http_blocker_hit(f"{e.message}\n{e.raw}") is not None for r in self._verify_results
                   if not r.ok for e in r.errors)

    def _disk_full(self) -> bool:
        return any(_INFRA_DISK_RE.search(f"{e.message}\n{e.raw}") for r in self._verify_results if not r.ok
                   for e in r.errors)

    def _repository_trouble(self) -> bool:
        failed = [r for r in self._verify_results if not r.ok]
        errs = [e for r in failed for e in r.errors]
        if not failed or not errs:
            return False
        return all(e.kind in self._RESOLUTION_KINDS and _INFRA_REPO_RE.search(f"{e.message}\n{e.raw}")
                   for e in errs)

    def _finalize_code_changes(self, report: RunReport) -> None:
        """자동 변환 뒤에 수정 단계들이 고친 파일 목록(``report.code_changes``)을 채운다. 보고서의 코드 변경 화면이 쓴다.
        고친 파일이 없거나, 비교할 시작 커밋이 없거나(dry-run 등), 비교에 실패하면 빈 목록이다.
        목록을 만들지 못해도 보고서는 나온다.

        The base is the commit `_mark_change_base` took."""
        base = "" if self._dry_run else (getattr(self, "_change_base", "") or "")
        try:
            from sbmig.report.changes import collect_code_changes
            collect_code_changes(self.ws, report, base, self.cfg)
        except Exception as e:  # noqa: BLE001 - 이 목록 때문에 보고서를 잃으면 안 된다
            log.warning("code changes not collected: %s", e)
        if getattr(self, "_root_removed", ""):
            # 지운 임시 루트 pom은 프로젝트의 파일이 아니다. 삭제한 파일로 보여 주지 않는다
            kept = [c for c in report.code_changes if not (c.path == "pom.xml" and c.status == "deleted")]
            report.code_changes_total = max(0, report.code_changes_total - (len(report.code_changes) - len(kept)))
            report.code_changes = kept

    def _finalize_code_diff(self) -> None:
        """웹 화면의 「코드 변경」 기록(``codediff/``)을 쓴다. dry-run이면 건너뛴다.
        실패하면 경고 로그만 남긴다. 예외를 던지지 않는다.

        `report.code_diff: false` and a project without `.git` are `sbmig.report.codediff.write_code_diff`'s
        to handle (journal `code_diff_skipped`, removes an earlier record in the same run folder). Not listed
        in `report.outputs`."""
        if self._dry_run:
            return
        try:
            from sbmig.report.codediff import write_code_diff
            write_code_diff(self.ws, self.cfg, run_id=self.ws.run_id)
        except Exception as e:  # noqa: BLE001 - 코드 변경 화면 때문에 실행이 실패하지 않게 한다
            log.warning("code diff not written: %s", e)

    def _finalize(self, report: RunReport) -> None:
        """실행을 마무리한다. ``_run_guard``가 어떤 경우에도 호출한다.
        순서: LLM 사용량과 비용 -> 수정 루프의 플래그와 후속 조치 -> 성공 판단 -> 미해결 오류와 차단 목록
        -> infra 플래그 -> 운영자 확인 -> 권고와 인수인계 -> 오류 목록과 KB -> 보고서 -> patch와 zip.
        오래 걸리는 patch와 zip은 마지막에 만든다."""
        if self._flow == FLOW_REMEDIATION:
            self._finalize_remediation(report)
            return
        # 계획 뒤에 멈추거나 중단돼 비교하지 못한 실행은 그 사실만 남긴다
        if self._packaging is not None and report.packaging is None and self.plan is not None:
            rec = self._packaging
            if self._packaging_asis is not None:
                from sbmig.analyze.packaged import SKIP_NOT_FINISHED
                rec = rec.model_copy(update={"state": "skipped", "why": SKIP_NOT_FINISHED})
            self._packaging_record(report, rec)
        # 중단되거나 멈춘 실행은 step_finish를 거치지 않는다. 마지막 빌드 뒤인 여기서 임시 루트 pom을 판단한다
        self._end_generated_root(report)
        self._remove_port_view()                   # 옮겨 쓰기 단계를 거치지 않은 실행이 남긴 as-is 사본
        self._finalize_normalization(report)
        report.finished_at = utcnow()
        usage = LLMUsage()
        for pr in report.phases:
            for a in pr.attempts:
                usage = usage.add(a.llm_usage)
        for a in self._completion_attempts:        # 지원 종료 라이브러리 마무리
            usage = usage.add(a.llm_usage)
        for u in self._review_usage.values():      # 구조 검토
            usage = usage.add(u.model_copy(update={"model": usage.model}))
        for u in self._port_usage.values():        # 프레임워크 클래스 옮겨 쓰기
            usage = usage.add(u.model_copy(update={"model": usage.model}))
        for u in self._bean_java_usage.values():   # XML 빈 정의를 Java 설정으로 옮기기
            usage = usage.add(u.model_copy(update={"model": usage.model}))
        usage.calls = max(usage.calls, self.budget.llm_calls)
        plan_usage = getattr(getattr(self, "plan", None), "llm_usage", None)
        if plan_usage is not None and plan_usage.calls:
            usage = usage.add(plan_usage)          # 계획 조언(레시피 모델) 호출
        report.llm_usage_by_model = self._usage_by_model(report, plan_usage)
        if usage.calls or usage.input_tokens or usage.output_tokens:
            # 모든 호출이 실패해 행이 없는 실행도 이름이 남도록 합계에도 요청한 이름을 둔다
            first = next((a.model for pr in report.phases for a in pr.attempts if real_model_name(a.model)), "")
            rows = report.llm_usage_by_model
            usage = usage.model_copy(update={
                "model": asked_model_name(usage.model, rows[0].model if rows else "", first, self.cfg.llm.model),
                "served": merge_model_names(*(r.served for r in rows))})
        report.llm_usage = usage
        try:
            from sbmig.report.cost import compute_llm_cost
            report.llm_cost = compute_llm_cost(report.llm_usage_by_model, self.cfg)
        except Exception as e:  # pragma: no cover - 비용 계산 때문에 실행이 실패하지 않게 한다
            log.warning("llm cost not computed: %s", e)
        if self.loop is not None:
            for f in self.loop.flags:
                if f not in report.flags:
                    report.flags.append(f)
            report.manual_followups += [f for f in self.loop.followups if f not in report.manual_followups]
            keep = getattr(self.loop, "without_replaced_wiring", None)
            if callable(keep):                   # 저장소 의존성으로 바꾼 jar를 올리라는 줄은 뺀다
                report.manual_followups[:] = keep(report.manual_followups)
        self._classify_bundled_jars(report)      # 보고서용으로 관리되는 g:a의 동봉 jar에 superseded를 붙인다
        # 호출 상한(loop.max_llm_calls > 0)에 닿았거나, -1(플릿 전체 예산 소진)인데 LLM이 필요한 케이스가 있었다
        # 마무리 단계가 마지막 남은 호출을 썼으면 그 단계 전에는 다 쓰지 않았다. 그 실행에는 플래그를 붙이지 않는다
        by_completion = bool(self._completion_attempts) and not self._llm_exhausted_before_completion
        # 옮겨 쓰기는 예산이 남았을 때만 묻는다. 그 단계가 마지막 호출을 썼어도 플래그를 붙이지 않는다
        by_completion = by_completion or any(u.calls for u in self._port_usage.values()) \
            or any(u.calls for u in self._bean_java_usage.values())
        if (self.budget.llm_limited and self.budget.llm_exhausted() and not by_completion) or (
                self.budget.llm_off and any(it.reason.value == "budget_exhausted" for it in self.blocked.items())):
            self._flag("llm-budget-exhausted")
        built = bool(self._verify_results) or any(pr.iterations for pr in report.phases)
        if getattr(self.cfg.build, "skip_test_compile", False) and not self._dry_run and built:
            # 빌드를 한 번이라도 했을 때만 남긴다. 빌드 전에 중단된 실행에는 이 후속 조치가 없다
            self._flag("tests-not-compiled")
            fu = ("test sources were neither compiled nor run (build.skip_test_compile: true): the owning team "
                  "compiles and fixes the tests (`mvn test-compile`) before relying on CI")
            if fu not in report.manual_followups:
                report.manual_followups.append(fu)
        # 중단된 실행은 성공이 아니다. 계획한 최종 빌드가 모두 실행되어 모두 성공해야 성공이다
        # MSA에서 일부 서비스만 통과했거나 소스 없는 reactor면 빌드가 통과해도 성공이 아니다
        report.success = self.build_succeeded(report)
        # 성공 판단과 별개로 최종 빌드가 실제로 어땠는지 남긴다. build= 값이 이것을 읽는다
        report.build_passed = self.final_builds_passed()
        # 미해결 오류는 as-is 담당자가 봐야 하는 오류다
        unresolved: list[BuildError] = []
        for r in self._verify_results:
            if not r.ok:
                unresolved += r.errors
        if not self._verify_results and report.phases:
            unresolved += report.phases[-1].remaining_errors
        if "test-compile-skipped" in report.flags:
            for pr in report.phases:
                if BuildFixLoop.test_compile_skipped_in(pr):
                    unresolved += [e for e in pr.remaining_errors if e not in unresolved]
        if "tests-skipped" in report.flags:
            for pr in report.phases:
                if BuildFixLoop.tests_skipped_in(pr):
                    unresolved += [e for e in pr.remaining_errors if e not in unresolved]
        if report.properties is None and self.profile is not None:
            report.properties = getattr(self.profile, "properties", None)
        self._finalize_javax_inventory(report)
        try:
            self._finalize_blocked(report, unresolved)
        except Exception as e:  # 보고서는 반드시 남긴다
            log.exception("finalizing the blocked items failed")

            report.flags.append(f"blocked-finalize-failed: {e}")
        report.unresolved = [e for e in unresolved if not self.blocked.is_blocked_error(e)]
        self._finalize_javax_only_jars(report, unresolved)
        self._finalize_webxml_disabled(report)
        self._no_fix_loop_followup(report)
        # 변환 실패 줄은 프레임워크 줄보다 앞에 와야 한다. 그래서 나중에 같은 위치에 넣는다
        self._rewrite_failed_followup(report)
        self._finalize_pomless(report)
        self._infra_flags(report)
        out = report.outputs
        out["run_dir"] = str(self.ws.run_dir)
        out["project_dir"] = str(self.ws.root)
        out["journal"] = str(self.ws.journal_path)
        out["logs"] = str(self.ws.logs_dir)
        for name in ("profile.json", "plan.json"):
            if (self.ws.run_dir / name).exists():
                out[name.replace(".json", "")] = str(self.ws.run_dir / name)
        # zip을 만들다 중단되어도 중요한 결과는 남아야 한다. KB 기록과 보고서를 먼저 쓰고 patch와 zip은 마지막에 만든다
        # 경로는 미리 보고서에 넣고, 만들지 못하면 다시 뺀다
        want_diff = bool(self.cfg.report.include_diff and (self.ws.root / ".git").exists())
        want_zip = bool(self.cfg.report.zip_result and not self._dry_run)
        if want_diff:
            out["diff"] = str(self.ws.run_dir / "changes.patch")
        if want_zip:
            out["zip"] = str(self.ws.run_dir / "result.zip")
        if "md" in self.cfg.report.formats:
            out["report_md"] = str(self.ws.run_dir / "report.md")
        if "json" in self.cfg.report.formats:
            out["report_json"] = str(self.ws.run_dir / "report.json")
        self._finalize_operator_checks(report)
        self._finalize_advisories(report)
        self._finalize_errors(report)
        self._finalize_code_changes(report)
        self._report_without_root_paths(report)
        if getattr(self._normalization, "state", "") == "normalized":
            from sbmig.loop.normalize_step import upload_paths
            upload_paths(self, report)             # 옮긴 뒤의 자리 대신 올린 프로젝트의 자리를 보여 준다
        writer = self._report_writer
        if writer is None:
            from sbmig.report import write_report
            writer = lambda r, w: write_report(r, w, cfg=self.cfg)      # noqa: E731 - 설정의 report.language를 쓴다

        def write() -> None:
            try:
                paths = writer(report, self.ws) or {}
                out.update({k: v for k, v in paths.items()})
            except Exception as e:
                log.exception("report writing failed")
                report.flags.append(f"report-failed: {e}")
        write()
        dropped: list[str] = []
        if want_diff:
            try:
                out["diff"] = str(self.ws.write_patch())
            except Exception as e:
                log.warning("could not write changes.patch: %s", e)
                dropped.append(str(out.pop("diff", "")))
        if want_zip:
            try:
                out["zip"] = str(self.ws.zip_result())
            except Exception as e:
                log.warning("could not write result.zip: %s", e)
                dropped.append(str(out.pop("zip", "")))
        if dropped:                        # 보고서가 없는 파일을 가리키게 된다. 한 번 더 쓴다

            write()
        self._finalize_code_diff()
        self.ws.journal({"event": "report", "success": report.success, "build_passed": report.build_passed,
                         "flags": report.flags, "unresolved": len(report.unresolved), "blocked": len(report.blocked),
                         "llm_calls": report.llm_usage.calls,
                         "outputs": out})
