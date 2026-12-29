"""사내 프레임워크 업그레이드를 접수 단계에서 실행할 때 쓰는 상수와 도우미 함수를 모은 모듈.

Used by `Orchestrator._intake_upgrade` (docs/FW-UPGRADE.md section 11). Pure helpers: the constants of the run (flags, folder, commit message, hand-over lines), the facts the pom
rules need (`build_facts`: target version, Boot BOM, published check, runtime versions), applying the pipeline's
edits with a copy of every touched file kept aside (`apply_edits` / `EditApplier`) and the report record
(`upgrade_info`). Nothing here calls Maven; the repository lookup is passed in.

Applying (`EditApplier`): `check()` refuses, before anything is written, an edit whose path is absolute, has `..`,
starts with `.git` / `.sbmig`, passes a symlinked directory, is a symlink or not a regular file, a move whose
destination exists, a write over a directory, and two edits on one path. `apply()` copies every existing file an
edit changes, moves or removes to `<aside>/<same path>` (`shutil.copy2`, read back and compared), writes the marker
(`state: applying`, the paths, the files the edits create) and only then writes: a new file goes through a
temporary file in its folder and `os.replace`. `rollback()` puts every copy back (bytes and mode), removes every
file the edits created and the folders they created when empty, and says whether everything is back. Any
exception inside `apply()` (BaseException too) rolls back before it leaves: `ApplyFailed` for an Exception, the
original otherwise. Versions are compared with `sbmig.build.repo_versions.parse_version` (Maven ordering)."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import stat
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sbmig.core.models import UpgradeInfo, utcnow
from sbmig.fwupgrade.model import EDIT_DELETE, EDIT_MOVE, EDIT_WRITE, Edit, PomFacts

log = logging.getLogger("sbmig.loop")

UPGRADE_COMMIT = "upgrade: framework on Spring Boot"
FLAG_UPGRADED = "framework-upgraded"              # 주의 코드가 아니다
FLAG_UNAVAILABLE = "aborted:upgrade-unavailable"
FLAG_FAILED = "aborted:upgrade-failed"
UPGRADE_DIR = "upgrade"                           # 실행 폴더 안에서 업그레이드 기록을 두는 폴더
ASIDE_DIR = "asis"                                # 바꾸기 전 파일을 옮겨 두는 폴더(업그레이드 폴더 안)
MARKER_FILE = "apply.json"                        # 쓰는 중임을 알리는 표시 파일
SUMMARY_FILE = "summary.json"
ITEMS_FILE = "items.json"
WAY = "upgrade"                                   # FrameworkUse.way 값
KEEP_NAMES = (".git", ".sbmig")
UNAVAILABLE_PREFIX = "framework upgrade is not available: "
FAILED_PREFIX = "framework upgrade failed: "
# 올리지 않고 넘어간 이유 코드(저널 framework_upgrade_skipped의 reason)와 그 인수인계 문장
SKIP_BOOT_LINE = "nothing to upgrade"           # 이미 Boot 라인의 버전이고 Boot 방식이다
SKIP_NOTHING = "nothing to change"              # 올릴 대상이지만 바꿀 파일이 하나도 없다
SKIP_NO_ROOT_POM = "no root pom"                # 루트 pom이 없어 선언을 찾지 못했다(분석은 프레임워크를 찾았다)
SKIP_NOT_DECLARED = "not declared in a pom"     # 분석은 다른 근거로 찾았지만 pom이 선언하지 않았다
SKIP_NO_RECIPES = "recipes did not run"         # 레시피가 건너뛰어졌거나 실패했다
SKIP_REASONS = (SKIP_BOOT_LINE, SKIP_NOTHING, SKIP_NO_ROOT_POM, SKIP_NOT_DECLARED, SKIP_NO_RECIPES, "dry_run")
# 건너뛴 이유의 인수인계 줄. 실행의 방식을 말하므로 나중의 어느 시점에 읽어도 맞는 문장이다
SKIPPED_LINE = ("framework upgrade has nothing to upgrade: the project is already on the framework's Spring Boot line "
                "and in Spring Boot style, so the framework keeps its version; this run is handled the way 'reduced' "
                "(JDK 21 and Jakarta only)")
NOTHING_TO_CHANGE_LINE = ("framework upgrade has nothing to change for the framework's Spring Boot line, so the "
                          "framework keeps its version and nothing is restructured")
NO_ROOT_POM_LINE = ("framework upgrade is not applied: the project has no root pom.xml, so sbmig cannot find the "
                    "framework's declaration to raise; this run is handled the way 'reduced' (JDK 21 and Jakarta only)")
NOT_DECLARED_LINE = ("framework upgrade is not applied: no pom of the project declares the framework (the analysis "
                     "found it another way: a bundled jar, a parent pom outside the project or a transitive "
                     "dependency), so there is no framework version to raise; this run is handled the way 'reduced' "
                     "(JDK 21 and Jakarta only)")
NO_RECIPES_LINE = ("framework upgrade is not applied: the JDK 21 / Jakarta recipes did not run on the project, and the "
                   "framework's Spring Boot line needs the project's sources on jakarta, so the framework keeps its "
                   "version and nothing is restructured")
# 이관 전에 모듈 밖 폴더의 파일을 모듈로 옮긴 실행은 단계에서 건너뛴 줄의 이 끝말을 아래 말로 바꿔 쓴다
NOTHING_RESTRUCTURED = "and nothing is restructured"
NOTHING_CHANGED = "and the upgrade changed no file"
# 단계에서 건너뛴 줄 뒤에 붙는 문장. 이번 실행이 실제로 적용한 레시피를 말한다
RECIPES_APPLIED_TAIL = "; this run applied the recipes "
NO_RECIPES_TAIL = "; no recipes ran in this run, so nothing was converted"
# 저장된 지난 실행의 줄. 보고서와 화면이 이유 코드를 알아보도록 남긴다
OLDER_SKIP_LINES = {
    SKIP_NOTHING: (
        "framework upgrade has nothing to change for the framework's Spring Boot line, so the project is not "
        "upgraded; this run is handled the way 'reduced' (JDK 21 and Jakarta only)",
        "framework upgrade found nothing to change for the framework's Spring Boot line: the project was left as the "
        "recipes made it and migrated as with the way 'reduced'"),
    SKIP_NO_RECIPES: (
        "framework upgrade is not applied: the JDK 21 / Jakarta recipes did not run on the project, and the "
        "framework's Spring Boot line needs the project's sources on jakarta, so the framework keeps its version; "
        "this run is handled the way 'reduced' (JDK 21 and Jakarta only)",
        "framework upgrade was not applied: the JDK 21 / Jakarta recipes did not run on the project, and the "
        "framework's Spring Boot line needs the project's sources on jakarta; the framework keeps its version and "
        "the run was done the way 'reduced'"),
    SKIP_BOOT_LINE: (
        "framework upgrade found nothing to upgrade (the project is already on the framework's Spring Boot line and "
        "in Spring Boot style): the project was left as uploaded and migrated as with the way 'reduced'",
        "framework upgrade found nothing to upgrade (the project is already on the framework's Spring Boot line): "
        "the project was left as uploaded and migrated as with the way 'reduced'"),
    SKIP_NO_ROOT_POM: (
        "framework upgrade was not applied: the project has no root pom.xml, so sbmig could not find the "
        "framework's declaration to raise; the run was done the way 'reduced' (JDK 21 and Jakarta only)",
        "framework upgrade could not look at the project: it has no root pom.xml, so sbmig cannot tell whether it "
        "uses the framework; the project was migrated as an ordinary project"),
    SKIP_NOT_DECLARED: (
        "framework upgrade was not applied: no pom of the project declares the framework (the analysis found it "
        "another way: a bundled jar, a parent pom outside the project or a transitive dependency), so there is no "
        "framework version to raise; the run was done the way 'reduced' (JDK 21 and Jakarta only)",),
}
DEFAULT_ITEM_CAP = 200
BOOT_GROUP = "org.springframework.boot"
FALLBACK_WEB_STARTER = "spring-boot-starter-webmvc"


_STEP_SKIPS = (SKIP_NOTHING, SKIP_NO_RECIPES)       # 레시피 다음 단계에서 정한 건너뜀. 줄 끝에 적용한 레시피를 쓴다


def recipe_names(ids: Iterable[str], cap: int = 20) -> list[str]:
    """레시피 id를 짧은 이름(마지막 점 뒤)으로 바꿔 한 번씩 반환한다. ``cap``개를 넘으면 ``+<n>``을 붙인다."""
    out = list(dict.fromkeys(str(i).rsplit(".", 1)[-1] for i in ids if str(i).strip()))
    out = [n for n in out if re.fullmatch(r"[A-Za-z0-9_$-]{1,120}", n)]
    return out[:cap] + ([f"+{len(out) - cap}"] if len(out) > cap else [])


def recipes_tail(ids: Iterable[str] | None) -> str:
    """단계에서 건너뛴 줄 끝에 붙일 문장을 반환한다. 적용한 레시피가 없으면 변환하지 않았다고 쓴다."""
    names = recipe_names(ids or [])
    return f"{RECIPES_APPLIED_TAIL}{', '.join(names)}" if names else NO_RECIPES_TAIL


def declared_after_upgrade(artifact: str, upgrade: Any, official: str) -> str:
    """업그레이드가 다른 groupId로 선언한 프레임워크 요소를 공식 groupId로 옮겼으면 지금 pom이 선언한 좌표를 반환한다.
    옮기지 않았거나 알 수 없으면 받은 좌표를 그대로 반환한다.

    `artifact` = `<g>:<a>` as the analysis found it (before the upgrade); `upgrade` = `RunReport.upgrade`;
    `official` = `upgrade.group_id`. Moved = an applied upgrade with a `GROUP_CHANGED` item naming `<g>:<a>`
    (`what` is `<old g>:<a>`, or `merged: …` / `duplicate: …`, sbmig/fwupgrade/pomplan.py `_move_groups`; an old
    build replaced by another official artifact is `replaced: <old g>:<a>, <new g>:<a>`)."""
    off = str(official or "").strip()
    g, _, a = str(artifact or "").partition(":")
    if not off or not a or g == off or upgrade is None or not bool(getattr(upgrade, "upgraded", False)):
        return artifact
    for it in list(getattr(upgrade, "items", None) or []):
        if not isinstance(it, dict) or it.get("code") != "GROUP_CHANGED":
            continue
        what = str(it.get("what") or "")
        if what.startswith(f"replaced: {artifact}, "):
            return what.rpartition(", ")[2]
        what = what.split(": ", 1)[1] if what.startswith(("merged: ", "duplicate: ")) else what
        if what == artifact:
            return f"{off}:{a}"
    return artifact


def skipped_line(reason: str = "", recipes: Iterable[str] | None = None, normalized: bool = False) -> str:
    """올리지 않고 넘어간 실행의 인수인계 문장을 이유 코드에 맞게 반환한다. dry run이면 빈 문자열이다.
    단계에서 건너뛴 경우(바꿀 것 없음, 레시피가 돌지 않음)는 이번 실행이 적용한 레시피를 끝에 쓴다.
    ``normalized``면 모듈 밖 폴더의 파일을 모듈로 옮긴 실행이라 구조를 바꾸지 않았다고 쓰지 않는다.

    docs/FW-UPGRADE.md section 11: a step skip names what ran (`recipes` = the ids of the successful rewrite results) and never
    the label "JDK 21 and Jakarta only": a planned upgrade runs the recipe sets of a full run of the case.
    `skip_reason_of(line)` gives the code back for every form, the stored older ones included."""
    head = {SKIP_BOOT_LINE: SKIPPED_LINE, SKIP_NOTHING: NOTHING_TO_CHANGE_LINE, SKIP_NO_ROOT_POM: NO_ROOT_POM_LINE,
            SKIP_NOT_DECLARED: NOT_DECLARED_LINE, SKIP_NO_RECIPES: NO_RECIPES_LINE}.get(reason, "")
    if head and reason in _STEP_SKIPS:
        if normalized:
            head = head.replace(NOTHING_RESTRUCTURED, NOTHING_CHANGED)
        return head + recipes_tail(recipes)
    return head


def skip_reason_of(line: str) -> str:
    """인수인계 줄이 "프레임워크 업그레이드를 건너뛰었다"는 줄인지 보고 이유 코드를 반환한다. 아니면 빈 문자열이다.
    보고서와 화면이 문장만 보고 건너뛴 이유를 알아야 할 때 쓴다. 예전 실행이 남긴 표현도 알아본다."""
    text = str(line or "")
    for code in (SKIP_BOOT_LINE, SKIP_NO_ROOT_POM, SKIP_NOT_DECLARED):
        if text == skipped_line(code) or text in OLDER_SKIP_LINES.get(code, ()):
            return code
    for code in _STEP_SKIPS:
        if text in OLDER_SKIP_LINES.get(code, ()):
            return code
        for norm in (False, True):
            head = skipped_line(code, ["x"], norm).split(RECIPES_APPLIED_TAIL, 1)[0]
            if text.startswith(head) and (text[len(head):] == NO_RECIPES_TAIL or
                                          text[len(head):].startswith(RECIPES_APPLIED_TAIL)):
                return code
    return ""


def failed_tail(tree: str, after_recipes: bool, where: str = "", left: list[str] | None = None) -> str:
    """업그레이드 실패 사유의 끝 문장(지금 트리의 상태)을 반환한다.
    ``after_recipes``면 되돌린 상태가 업로드한 그대로가 아니라 레시피가 남긴 트리다."""
    state = "as the recipes left it" if after_recipes else "as uploaded"
    if tree == "kept":
        return f"the project was left {state}"
    if tree == "restored":
        return f"the project was put back {state}"
    names = ", ".join((left or [])[:10]) + (f", +{len(left) - 10} more" if left and len(left) > 10 else "")
    return f"the files could not all be put back; the copies are in {where} ({names})"


_SAFE_PATH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,119}")


def hidden_existing(git: Callable[..., Any], base: str, paths: Iterable[str]) -> list[str]:
    """바꿀 기존 파일 중 단계 전 커밋에 없고 git 무시 규칙에 걸리는 경로를 반환한다.
    이런 파일은 나중의 되돌리기가 복구하지 못하므로 업그레이드가 쓰기 전에 멈춘다.

    `git` is `Workspace._git`. Ignore rules are the standard ones (`.gitignore` files, the workspace's
    `info/exclude`, the global excludes file), asked with `check-ignore --no-index` so the index state does not
    matter. A git failure is treated as "not hidden" for that chunk (the commit then simply leaves it out)."""
    wanted = [p for p in dict.fromkeys(str(x).replace("\\", "/").strip("/") for x in paths) if p]
    if not wanted:
        return []
    tracked: set[str] = set()
    for i in range(0, len(wanted), 200):
        cp = git("ls-tree", "-r", "-z", "--name-only", base, "--", *wanted[i:i + 200], check=False)
        tracked.update(x for x in (cp.stdout or "").split("\0") if x)
    loose = [p for p in wanted if p not in tracked]
    if not loose:
        return []
    cp = git("check-ignore", "-z", "--no-index", "--stdin", check=False,
             input=("\0".join(loose) + "\0").encode("utf-8"))
    if cp.returncode not in (0, 1):
        return []
    hit = {x for x in (cp.stdout or "").split("\0") if x}
    return [p for p in loose if p in hit]


def hidden_reason(paths: list[str]) -> str:
    """무시 규칙에 가려진 기존 파일 때문에 멈출 때의 사유 문장을 만든다. 안전한 이름만 세 개까지 쓴다.

    A path that does not look like a plain project path is never written; only the count says it is there."""
    safe = [p for p in paths if _SAFE_PATH.fullmatch(p)]
    shown = safe[:3]
    rest = len(paths) - len(shown)
    if shown:
        what = ", ".join(shown) + (f" and {rest} more" if rest else "")
    else:
        what = f"{len(paths)} file{'s' if len(paths) != 1 else ''}"
    return ("the upgrade would change existing files that the project's git ignore rules hide and the as-is "
            f"snapshot does not hold, so a later roll-back could not restore them: {what}; take these paths out "
            "of the ignore rules (.gitignore or .git/info/exclude) and upload again")


class sigterm_as_interrupt:
    """이 구간에서 받은 SIGTERM을 Ctrl-C처럼 ``KeyboardInterrupt``로 바꾼다. 끝나면 이전 처리기를 되돌린다.
    메인 스레드가 아니면 아무것도 하지 않는다.

    Used around the upgrade's apply from the first copy aside to the commit or the completed roll back, so a
    Worker's SIGTERM puts the copies back like an interrupt (docs/FW-UPGRADE.md section 11). Only the first SIGTERM
    raises; a later one inside the window is ignored so it cannot break the roll back it started. The previous
    handler is restored on exit even when it was `SIG_DFL` / `SIG_IGN` or a Python callable; the caller re-raises
    the interrupt after the roll back, and the Worker's own handling of the process end follows."""

    def __init__(self) -> None:
        self.previous: Any = None
        self.installed = False
        self.fired = False

    def __enter__(self) -> "sigterm_as_interrupt":
        import signal
        import threading
        if threading.current_thread() is not threading.main_thread() or not hasattr(signal, "SIGTERM"):
            return self

        def _raise(signum, frame):  # noqa: ARG001 - signal 처리기 형식
            if self.fired:                      # 되돌리는 중에 온 두 번째 SIGTERM은 무시한다
                return
            self.fired = True
            raise KeyboardInterrupt("SIGTERM")

        try:
            self.previous = signal.signal(signal.SIGTERM, _raise)
            self.installed = True
        except (ValueError, OSError):           # 처리기를 걸 수 없는 환경이면 그대로 둔다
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


@dataclass
class PendingUpgrade:
    """접수 단계가 정한 업그레이드를 변환 단계까지 들고 가는 클래스. 규칙, 사실, 판정을 담는다."""
    framework: str
    rules: Any
    core_match: Any
    facts: Any
    summary: Any


def generated_root_option(record: Any, will_go: bool) -> str:
    """접수가 만든 임시 루트 pom 가운데 결과에서 지울 pom의 경로를 업그레이드 옵션 값으로 반환한다.
    업그레이드가 곧 없어질 pom을 프로젝트의 pom으로 다루지 않게 알리는 값이다.
    만든 pom이 없거나, 그 pom을 지우지 않는 실행이거나, 묶은 최상위 pom이 하나가 아니면 빈 문자열이다.

    `record` is `Orchestrator._generated_root` ({path, modules, line} or None); `will_go` is
    `Orchestrator.generated_root_will_go()` (a single top pom, a run that keeps the project's structure). The
    value goes to `UpgradeOptions.generated_root` (docs/INTERFACES.md "v2.1z-co"). Top poms are counted:
    `modules` minus `profile_modules` (the modules only profiles list, docs/INTERFACES.md "v2.1z-em") and
    `parent_only` (the poms joined only through their `<parent>`, docs/INTERFACES.md "v2.1z-fl")."""
    if not will_go or not isinstance(record, dict):
        return ""
    if len(record.get("modules") or []) - len(record.get("profile_modules") or []) \
            - len(record.get("parent_only") or []) != 1:
        return ""
    return str(record.get("path") or "")


def family_prefixes(cfg: Any) -> list[str]:
    """``framework.artifacts`` 패턴에서 프레임워크 계열 artifactId의 공통 접두어 목록을 만든다.
    ``example-fw-core``는 ``example-fw-``가 된다. ``*``가 있으면 그 앞까지가 접두어다."""
    from sbmig.fwupgrade.modules import family_prefix
    out: list[str] = []
    fw = getattr(cfg, "framework", None)
    try:
        patterns = list(fw.patterns()) if fw is not None else []
    except Exception:  # noqa: BLE001 - 설정이 없으면 접두어도 없다
        patterns = []
    for p in patterns:
        art = str(p).split(":")[-1].strip()
        head = art.split("*", 1)[0]
        if not head:
            continue
        pre = head if "*" in art else family_prefix(head)
        if pre and pre not in out:
            out.append(pre)
    return out


def rules_overlay(cfg: Any, ignored: Any = (), local_repo: Any = None) -> dict[str, Any]:
    """업그레이드 규칙 파일에 덧씌울 값을 반환한다. ``upgrade.overlay()``에 ``upgrade.family_prefixes``를 더한다.
    ``ignored``는 작업 공간이 검사에서 빼는 폴더다. ``files.ignored_paths``로 넣는다.
    ``local_repo``는 로컬 Maven 저장소 경로다. ``upgrade.local_repository``로 넣는다."""
    ucfg = getattr(cfg, "upgrade", None)
    out = dict(ucfg.overlay()) if ucfg is not None else {}
    if local_repo:
        out["upgrade"] = {**(out.get("upgrade") or {}), "local_repository": str(local_repo)}
    paths = sorted({str(p).strip("/") for p in ignored or () if str(p).strip("/")})
    if paths:
        out["files"] = {**(out.get("files") or {}), "ignored_paths": paths}
    prefixes = family_prefixes(cfg)
    if prefixes:
        out["upgrade"] = {**(out.get("upgrade") or {}), "family_prefixes": prefixes}
    return out


# ---------------------------------------------------------------------------
# 저장소와 Boot BOM에서 얻는 사실
# ---------------------------------------------------------------------------
@dataclass
class UpgradeFacts:
    """업그레이드에 필요한 사실을 담는 클래스. ``problem``이 있으면 업그레이드할 수 없다.

    `problem` is one English sentence naming the artifact and the config key to set; `pom` is the `PomFacts` for
    the pipeline (None with a problem). `notes` are log lines (Boot BOM unreadable, a runtime version not found)."""
    target: str = ""
    source: str = ""                               # "upgrade.version" | "repository"
    problem: str = ""
    pom: PomFacts | None = None
    bom_version: str = ""
    bom_managed: int = 0
    notes: list[str] = field(default_factory=list)


def _versions(lookup: Any, g: str, a: str) -> list[str]:
    """저장소에 있는 아티팩트의 버전 목록을 조회한다. 올릴 버전이 실제로 있는지 확인할 때 쓴다.
    버전이 없거나, 저장소를 조회할 수단이 없거나, 조회에 실패하면 빈 목록이다."""
    if lookup is None:
        return []
    try:
        return [str(v) for v in (lookup.versions(g, a) or []) if v]
    except Exception:  # noqa: BLE001 - 조회 실패는 버전이 없는 것으로 본다
        return []


def local_has(local_repo: Path | None, g: str, a: str, v: str) -> bool:
    """로컬 Maven 저장소의 그 버전 폴더에 pom이나 jar 파일이 있으면 True를 반환한다. 링크는 따라가지 않는다.
    받기에 실패한 표시 파일(``*.lastUpdated``)만 있는 폴더는 릴리스로 보지 않는다."""
    if local_repo is None or not g or not a or not v or "/" in v or ".." in v:
        return False
    d = Path(local_repo).joinpath(*g.split("."), a, v)
    try:
        if not stat.S_ISDIR(os.lstat(d).st_mode):
            return False
        for ext in ("pom", "jar"):
            st = os.lstat(d / f"{a}-{v}.{ext}") if os.path.lexists(d / f"{a}-{v}.{ext}") else None
            if st is not None and stat.S_ISREG(st.st_mode) and st.st_size > 0:
                return True
    except OSError:
        return False
    return False


def web_starter(cfg: Any) -> tuple[str, str]:
    """웹 애플리케이션에 넣을 Spring MVC starter를 ``layout.starter_by_case``에서 읽어 반환한다.
    ``spring_legacy`` 행을 먼저 보고, 쓸 수 없으면 ``servlet_tomcat`` 행을 본다."""
    table = dict(getattr(getattr(cfg, "layout", None), "starter_by_case", None) or {})
    for case in ("spring_legacy", "servlet_tomcat"):
        name = str(table.get(case) or "").strip()
        if name and name != "auto" and ":" not in name:
            return BOOT_GROUP, name
    return BOOT_GROUP, FALLBACK_WEB_STARTER


def build_facts(cfg: Any, lookup: Any, summary: Any, rules: Any, local_repo: Path | None) -> UpgradeFacts:
    """대상 버전과 Boot BOM, 릴리스 여부를 모아 ``UpgradeFacts``로 반환한다. 예외를 던지지 않는다.
    - 대상 버전은 ``upgrade.version``이고, 비어 있으면 저장소에서 core 아티팩트의 최신 릴리스를 찾는다
    - 찾지 못했거나 ``upgrade.min_version``보다 낮으면 ``problem``에 이유를 쓴다
    - core 아티팩트에 그 버전 릴리스가 없으면 ``problem``에 이유를 쓴다
    - 릴리스 여부는 조회기가 그 버전을 알려 주거나 로컬 저장소에 그 버전 폴더가 있으면 True다
    - ``upgrade.group_id``를 설정했으면 core 아티팩트를 그 groupId로 찾는다

    With `upgrade.group_id` empty the floor refusal also says how the project declares the framework and names
    the setting, because a team that re-published the framework under its own group id has only old versions
    there (docs/INTERFACES.md "v2.1z-ep")."""
    from sbmig.build.boot_bom import load_boot_bom_facts
    from sbmig.build.repo_versions import parse_version
    from sbmig.loop.convert import newest_release

    ucfg = getattr(cfg, "upgrade", None)
    g, core = str(getattr(summary, "group_id", "") or ""), str(getattr(summary, "core", "") or "")
    official = str(getattr(ucfg, "group_id", "") or "").strip()
    if official:
        g = official                              # 공식 groupId로 릴리스를 찾는다
    key = f"{g}:{core}"
    out = UpgradeFacts()
    configured = str(getattr(ucfg, "version", "") or "").strip()
    if configured:
        out.target, out.source = configured, "upgrade.version"
    else:
        out.target, out.source = newest_release(lookup, key), "repository"
    if not out.target:
        out.problem = (f"no release of {key} was found in the repository set and upgrade.version is empty — set "
                       "upgrade.version to the framework's first Spring Boot version")
        return out
    floor = str(getattr(ucfg, "min_version", "") or "").strip()
    if floor and parse_version(out.target) < parse_version(floor):
        where = "upgrade.version" if configured else "the newest release in the repository set"
        if official:
            out.problem = (f"{key} {out.target} ({where}) is below upgrade.min_version {floor} — publish {key} "
                           f"{floor} or later, or set upgrade.version / upgrade.min_version")
        else:
            out.problem = (f"{key} {out.target} ({where}) is below upgrade.min_version {floor} — the project "
                           f"declares the framework as {key}; publish {key} {floor} or later, set upgrade.version "
                           "/ upgrade.min_version, or set upgrade.group_id when the framework is published under "
                           "another group id")
        return out
    cache: dict[tuple[str, str], bool] = {}

    def published(group: str, artifact: str) -> bool:
        k = (group, artifact)
        if k not in cache:
            cache[k] = out.target in _versions(lookup, group, artifact) or local_has(local_repo, group, artifact,
                                                                                    out.target)
        return cache[k]

    if not published(g, core):
        out.problem = (f"{key} has no release {out.target} in the repository set or the local repository — publish "
                       "it or set upgrade.version to a published version")
        return out
    target = getattr(cfg, "target", None)
    boot = str(getattr(target, "spring_boot_version", "") or "").strip()
    java = str(getattr(target, "java_version", "21") or "21").strip()
    bom = load_boot_bom_facts(cfg, boot or None)
    managed = {k for k in (bom.managed or {})}
    if bom.empty:
        out.notes.append(f"the Spring Boot BOM {boot or '?'} could not be read ({'; '.join(bom.sources)[:200]}): "
                         "versions the BOM manages stay in the poms")
    runtime: dict[str, str] = {}
    pinned = dict(getattr(ucfg, "versions", None) or {})
    for d in rules.get("boot.runtime_dependencies", None) or []:
        if not isinstance(d, dict) or not d.get("group_id") or not d.get("artifact_id"):
            continue
        k = f"{d['group_id']}:{d['artifact_id']}"
        v = str(pinned.get(k) or "").strip() or newest_release(lookup, k)
        runtime[k] = v
        if not v:
            out.notes.append(f"no version for {k} (upgrade.versions is empty and the repository set has no release)")
    # 남는 XML 클래스의 라이브러리(boot.kept_class_libraries)도 BOM이 관리하지 않으면 버전을 미리 찾아 둔다
    table = rules.get("boot.kept_class_libraries", None) or {}
    for lib in (table.values() if isinstance(table, dict) else []):
        if not isinstance(lib, dict) or not lib.get("group_id") or not lib.get("artifact_id"):
            continue
        k = f"{lib['group_id']}:{lib['artifact_id']}"
        if k in managed or k in runtime:
            continue
        runtime[k] = str(pinned.get(k) or "").strip() or newest_release(lookup, k)
    out.bom_version, out.bom_managed = bom.version or boot, len(managed)
    # Boot BOM이 import하는 BOM. 프로젝트가 직접 import한 같은 BOM을 정확한 규칙으로 판단하는 데 쓴다
    bom_imports: dict[str, str] | None = None
    if not bom.empty:
        from sbmig.fwupgrade.pomplan import boot_bom_imports
        bom_imports = boot_bom_imports(cfg, out.bom_version) or None
        if bom_imports is None:
            out.notes.append(f"the BOMs the Spring Boot BOM {out.bom_version or '?'} imports could not be read: an "
                             "own BOM import is judged by its group id")
    out.pom = PomFacts(target_version=out.target, boot_version=boot, java_version=java, published=published,
                       managed=lambda group, artifact: f"{group}:{artifact}" in managed,
                       bom_properties={n for n in (bom.properties or {}) if n.endswith("version")},
                       runtime_versions=runtime, web_starter=web_starter(cfg),
                       managed_versions={str(k): str(v) for k, v in (bom.managed or {}).items()},
                       bom_property_values={str(k): str(v) for k, v in (bom.properties or {}).items()
                                            if str(k).endswith("version")},
                       bom_imports=bom_imports, jar_state=_jar_state_of(lookup),
                       jar_classes=_jar_classes_of(lookup, local_repo),
                       family_names=_family_names(local_repo, official, core, out.target, rules))
    return out


def configured_target(cfg: Any, lookup: Callable[[], Any], core: str) -> str:
    """프로젝트를 보지 않고 설정과 저장소만으로 프레임워크를 올릴 대상 버전을 정한다. 예외를 던지지 않는다.
    ``upgrade.version``이고, 비어 있으면 공식 groupId로 배포한 core 아티팩트의 최신 릴리스다(``build_facts``와 같다).
    찾지 못했거나 ``upgrade.min_version``보다 낮으면 빈 문자열이다. ``lookup``은 저장소 조회기를 반환하는 함수다."""
    from sbmig.build.repo_versions import parse_version
    from sbmig.loop.convert import newest_release
    try:
        ucfg = cfg.upgrade
        found = str(ucfg.version or "").strip() or newest_release(lookup(), f"{ucfg.group_id.strip()}:{core}")
        floor = str(ucfg.min_version or "").strip()
        return "" if found and floor and parse_version(found) < parse_version(floor) else found
    except Exception as e:  # noqa: BLE001 - 정하지 못하면 대상 버전을 모르는 것으로 본다
        log.debug("framework target version unavailable: %s: %s", type(e).__name__, e)
        return ""


FAMILY_NAMES_MAX = 20                  # 클래스를 읽을 공식 아티팩트 이름 수의 상한
OLD_BUILD_MAX_JARS = 40                # 옛 빌드를 비교하려고 한 실행에서 읽는 jar 수의 상한
OLD_BUILD_MAX_SECONDS = 60             # 그 jar들을 읽고 받는 데 쓰는 시간의 상한. 받기 전에 확인한다


def _jar_classes_of(lookup: Any, local_repo: Path | None) -> Callable[[str, str, str], frozenset[str] | None]:
    """jar의 최상위 클래스 이름을 읽는 함수를 만든다. 로컬 저장소의 jar를 먼저 읽고, 없으면 저장소에서 받는다.
    읽지 못했거나 개수나 시간 상한을 넘으면 None을 돌려준다. 같은 jar는 한 번만 읽고 예외를 던지지 않는다."""
    from sbmig.build.fwindex import jar_classes, local_jar, safe_coordinates
    cache: dict[tuple[str, str, str], frozenset[str] | None] = {}
    fetch = getattr(lookup, "jar_bytes", None) if lookup is not None else None
    spent = 0.0

    def load(g: str, a: str, v: str) -> frozenset[str] | None:
        path, state = local_jar(Path(local_repo), g, a, v) if local_repo is not None else (None, "absent")
        if state == "other":
            return None
        source = path if state == "file" else (fetch(g, a, v) if callable(fetch) else None)
        names = jar_classes(source) if source else None
        return frozenset(names) if names is not None else None

    def classes(g: str, a: str, v: str) -> frozenset[str] | None:
        nonlocal spent
        key = (g, a, v)
        if key in cache:
            return cache[key]
        if not safe_coordinates(g, a, v) or len(cache) >= OLD_BUILD_MAX_JARS or spent >= OLD_BUILD_MAX_SECONDS:
            return None
        t0 = time.monotonic()
        try:
            cache[key] = load(g, a, v)
        except Exception as e:  # noqa: BLE001 - 읽지 못한 jar는 클래스를 모르는 것으로 둔다
            log.debug("framework upgrade: a jar could not be read: %s", type(e).__name__)
            cache[key] = None
        spent += time.monotonic() - t0
        return cache[key]
    return classes


def _family_names(local_repo: Path | None, official: str, core: str, target: str, rules: Any) -> tuple[str, ...]:
    """공식 groupId에서 클래스를 읽을 계열 아티팩트 이름을 반환한다. core와, 로컬 저장소에 대상 버전 jar가 있는 것이다.
    로컬 저장소는 그 groupId의 폴더 하나만 본다. 링크는 따라가지 않고 이름은 20개까지만 담는다."""
    if not official or not core:
        return ()
    from sbmig.build.fwindex import local_jar, safe_coordinates
    from sbmig.fwupgrade.modules import Framework, family_prefix, family_prefixes
    names: set[str] = set()
    try:
        fw = Framework(group_id=official, core=core, prefix=family_prefix(core), prefixes=family_prefixes(rules))
        base = Path(local_repo).joinpath(*official.split(".")) if local_repo is not None else None
        if base is not None and stat.S_ISDIR(os.lstat(base).st_mode):
            for a in sorted(os.listdir(base)):
                if a == core or not safe_coordinates(official, a, target) or not fw.looks_named(official, a):
                    continue
                if all(os.path.lexists(d) and stat.S_ISDIR(os.lstat(d).st_mode) for d in (base / a, base / a / target)) \
                        and local_jar(Path(local_repo), official, a, target)[1] == "file":
                    names.add(a)
    except Exception as e:  # noqa: BLE001 - 폴더를 읽지 못하면 core만 본다
        log.debug("framework upgrade: the local family could not be listed: %s", type(e).__name__)
    return (core, *sorted(names)[:FAMILY_NAMES_MAX - 1])


def _jar_state_of(lookup: Any) -> Any:
    """조회기에 jar 파일 확인 함수가 있으면 그 함수를 반환한다. 없으면 None이다. 그때 classifier는 확인하지 않는다."""
    ask = getattr(lookup, "jar_state", None) if lookup is not None else None
    return ask if callable(ask) else None


# ---------------------------------------------------------------------------
# 편집 적용
# ---------------------------------------------------------------------------
class ApplyRefused(ValueError):
    """편집을 쓰기 전에 거부했을 때 던지는 예외. 트리는 건드리지 않았다."""


class ApplyFailed(RuntimeError):
    """편집을 쓰다가 실패했을 때 던지는 예외. 되돌린 결과를 함께 담는다.

    `restored` = every file is back as it was; `problem` / `left` say what is not (paths only)."""

    def __init__(self, cause: BaseException, restored: bool, problem: str = "", left: list[str] | None = None):
        super().__init__(f"{type(cause).__name__}: {cause}" if str(cause) else type(cause).__name__)
        self.cause = cause
        self.restored = restored
        self.problem = problem
        self.left = list(left or [])


def _rel_problem(rel: str) -> str:
    """편집할 경로가 프로젝트 안의 상대 경로인지 확인한다. 문제가 있으면 이유 문장을, 없으면 빈 문자열을 반환한다.
    절대 경로, ``..``, ``KEEP_NAMES``에 있는 폴더를 거부한다."""
    if not rel or rel.startswith("/") or "\\" in rel or "\x00" in rel or (len(rel) > 1 and rel[1] == ":"):
        return f"{rel or '(empty)'}: not a path inside the project"
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts) or parts[0] in KEEP_NAMES:
        return f"{rel}: not a path inside the project"
    return ""


def _disk_state(root: Path, rel: str) -> tuple[str, str]:
    """경로의 상태를 ("file" | "missing" | "bad", 이유)로 반환한다. 가는 길의 링크나 파일은 "bad"다."""
    cur = Path(root)
    parts = rel.split("/")
    for i, part in enumerate(parts):
        cur = cur / part
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            return "missing", ""
        except OSError as e:
            return "bad", f"{rel}: cannot be checked ({type(e).__name__})"
        last = i == len(parts) - 1
        if stat.S_ISLNK(st.st_mode):
            return "bad", f"{rel}: goes through a symbolic link"
        if last:
            return ("file", "") if stat.S_ISREG(st.st_mode) else ("bad", f"{rel}: not a regular file")
        if not stat.S_ISDIR(st.st_mode):
            return "bad", f"{rel}: a parent of the path is not a folder"
    return "missing", ""


def write_marker(path: Path, data: dict[str, Any]) -> None:
    """표시 파일을 원자적으로 쓴다. 실패하면 OSError를 던진다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class EditApplier:
    """파이프라인의 편집을 작업 트리에 쓰는 클래스. 쓰기 전에 바뀔 파일을 모두 따로 복사해 둔다.
    실패하면 복사본을 제자리로 되돌리고 편집이 만든 파일을 지운다.

    Lifecycle: `check()` → `apply()` → the caller commits → `finish()`; on a failure after `apply()` returned (the
    commit), the caller calls `rollback()`. See the module docstring for the rules."""

    def __init__(self, root: Path, edits: Iterable[Edit], aside: Path, marker: Path):
        self.root, self.aside, self.marker = Path(root), Path(aside), Path(marker)
        self.edits = list(edits)
        self.touched: list[str] = []                # 바꾸기 전에 복사해 둔 기존 파일
        self.created: list[str] = []                # 편집이 새로 만드는 파일
        self.modes: dict[str, int] = {}
        self.made_dirs: list[Path] = []
        self.started = False
        self.checked = False

    # ---- 검사 ----
    def check(self) -> None:
        """쓰기 전에 편집을 모두 검사한다. 하나라도 문제가 있으면 아무것도 쓰지 않고 ``ApplyRefused``를 던진다."""
        problems: list[str] = []
        seen: set[str] = set()
        touched: list[str] = []
        created: list[str] = []
        for e in self.edits:
            if e.kind not in (EDIT_WRITE, EDIT_MOVE, EDIT_DELETE):
                problems.append(f"{e.path}: unknown edit kind")
                continue
            paths = [e.path] + ([e.dest] if e.kind == EDIT_MOVE else [])
            for p in paths:
                pr = _rel_problem(p)
                if pr:
                    problems.append(pr)
                elif p in seen:
                    problems.append(f"{p}: two edits for one path")
                seen.add(p)
            if any(_rel_problem(p) for p in paths):
                continue
            state, why = _disk_state(self.root, e.path)
            if state == "bad":
                problems.append(why)
                continue
            if e.kind == EDIT_WRITE:
                (touched if state == "file" else created).append(e.path)
                continue
            if state != "file":
                problems.append(f"{e.path}: the file to {'move' if e.kind == EDIT_MOVE else 'remove'} does not exist")
                continue
            touched.append(e.path)
            if e.kind == EDIT_MOVE:
                dstate, dwhy = _disk_state(self.root, e.dest)
                if dstate == "bad":
                    problems.append(dwhy)
                elif dstate == "file":
                    problems.append(f"{e.dest}: a move would overwrite an existing file")
                else:
                    created.append(e.dest)
        if problems:
            raise ApplyRefused("; ".join(dict.fromkeys(problems))[:600])
        self.touched, self.created = sorted(dict.fromkeys(touched)), sorted(dict.fromkeys(created))
        self.checked = True

    # ---- 쓰기 ----
    def apply(self) -> None:
        """편집을 쓴다. 쓰기 전에 바뀔 파일을 복사해 두고 표시 파일을 남긴다.
        실패하면 되돌린 뒤 ``ApplyFailed``를 던진다. Ctrl-C 같은 중단은 되돌린 뒤 그대로 다시 던진다."""
        if not self.checked:
            self.check()
        if os.path.lexists(self.aside):
            raise ApplyRefused(f"{self.aside} exists already: nothing was written")
        try:
            self._copy_aside()
            write_marker(self.marker, {"state": "applying", "project_dir": str(self.root), "asis_dir": str(self.aside),
                                       "touched": self.touched, "created": self.created,
                                       "started": utcnow().isoformat()})
            self.started = True
            for e in self.edits:
                self._one(e)
        except BaseException as err:
            problem, left = self.rollback()
            self.started = False                    # 이미 되돌렸다. 호출하는 쪽이 다시 되돌리지 않는다
            self.rolled_back = (problem, left)
            if not isinstance(err, Exception):
                raise
            raise ApplyFailed(err, restored=not problem and not left, problem=problem, left=left) from err

    def _copy_aside(self) -> None:
        """바뀔 파일을 모두 따로 복사하고 권한도 기억한다. 실패했을 때 이 복사본으로 되돌린다.
        복사본이 원본과 다르면 OSError를 던진다. 아직 아무 파일도 바꾸기 전이다."""
        for rel in self.touched:
            src = self.root / rel
            dst = self.aside / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            self.modes[rel] = stat.S_IMODE(os.lstat(src).st_mode)
            shutil.copy2(src, dst, follow_symlinks=False)
            if dst.read_bytes() != src.read_bytes():
                raise OSError(f"the copy of {rel} differs from the file")

    def _mkdirs(self, folder: Path) -> None:
        """없는 폴더를 만들고 만든 폴더를 기억한다. 되돌릴 때 새로 만든 폴더를 지우기 위해서다."""
        missing: list[Path] = []
        cur = folder
        while not os.path.lexists(cur) and cur != self.root:
            missing.append(cur)
            cur = cur.parent
        for d in reversed(missing):
            os.mkdir(d)
            self.made_dirs.append(d)

    def _put(self, rel: str, data: bytes, mode: int | None) -> None:
        """파일 하나에 내용을 쓴다. 기존 파일은 임시 파일에 쓴 뒤 바꿔 넣어서, 도중에 멈춰도 반쯤 쓴 파일이 남지 않는다.
        ``mode``는 원래 파일의 권한이다. None이면 권한을 따로 맞추지 않는다."""
        target = self.root / rel
        self._mkdirs(target.parent)
        if not os.path.lexists(target):
            # 새 파일은 바로 만든다. 권한은 umask를 따른다
            with open(target, "xb") as fh:
                fh.write(data)
            if mode is not None:
                os.chmod(target, mode)
            return
        fd, tmp = tempfile.mkstemp(prefix=".sbmig-", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            if mode is not None:
                os.chmod(tmp, mode)
            os.replace(tmp, target)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _one(self, e: Edit) -> None:
        """편집 하나(쓰기, 옮기기, 지우기)를 프로젝트에 반영한다. 실패하면 예외를 던지고 ``apply``가 모두 되돌린다."""
        if e.kind == EDIT_WRITE:
            self._put(e.path, e.data, self.modes.get(e.path))
        elif e.kind == EDIT_MOVE and not e.data:
            # 내용 없는 옮김은 파일을 그대로 옮긴다(읽지 못한 파일을 바이트 그대로 옮길 때)
            target = self.root / e.dest
            self._mkdirs(target.parent)
            os.rename(self.root / e.path, target)
        elif e.kind == EDIT_MOVE:
            self._put(e.dest, e.data, self.modes.get(e.path))
            os.unlink(self.root / e.path)
        else:
            os.unlink(self.root / e.path)

    # ---- 되돌리기 ----
    rolled_back: tuple[str, list[str]] | None = None

    def rollback(self) -> tuple[str, list[str]]:
        """복사해 둔 파일을 모두 제자리로 되돌리고 편집이 만든 파일을 지운다. 예외를 던지지 않는다.
        (실패 내용, 되돌리지 못한 경로)를 반환한다. 둘 다 비어 있어야 모두 되돌린 것이다."""
        if self.rolled_back is not None:
            return self.rolled_back
        problems: list[str] = []
        left: list[str] = []
        for rel in self.created:
            p = self.root / rel
            try:
                if os.path.lexists(p):
                    os.unlink(p)
            except OSError as e:
                problems.append(f"{rel}: {type(e).__name__}")
                left.append(rel)
        for rel in self.touched:
            src = self.aside / rel
            target = self.root / rel
            try:
                if not os.path.lexists(src):
                    if not self.started:
                        continue                    # 복사하다 실패했다. 아직 쓴 파일이 없어 원래 파일은 그대로다
                    raise FileNotFoundError(str(src))
                data = src.read_bytes()
                if not (os.path.lexists(target) and stat.S_ISREG(os.lstat(target).st_mode)
                        and target.read_bytes() == data):
                    self._put(rel, data, self.modes.get(rel))
                mode = self.modes.get(rel)
                if mode is not None and stat.S_IMODE(os.lstat(target).st_mode) != mode:
                    os.chmod(target, mode)
            except OSError as e:
                problems.append(f"{rel}: {type(e).__name__}")
                left.append(rel)
        for d in sorted(self.made_dirs, key=lambda x: len(x.parts), reverse=True):
            try:
                os.rmdir(d)
            except OSError:
                pass
        if not problems:
            self._drop_aside()
        else:
            try:
                write_marker(self.marker, {"state": "incomplete", "project_dir": str(self.root),
                                           "asis_dir": str(self.aside), "left": left})
            except OSError:
                pass
        return "; ".join(problems)[:500], left

    def _drop_aside(self) -> None:
        """모두 되돌린 뒤 필요 없어진 복사본과 표시 파일을 지운다. 지우지 못해도 넘어간다. 프로젝트는 이미 원래대로다."""
        try:
            if self.aside.exists():
                shutil.rmtree(self.aside)
            Path(self.marker).unlink(missing_ok=True)
        except OSError:
            pass

    def finish(self) -> None:
        """커밋이 생긴 뒤 복사해 둔 파일과 표시 파일을 지운다. 실패하면 OSError를 던진다."""
        if self.aside.exists():
            shutil.rmtree(self.aside)
        Path(self.marker).unlink(missing_ok=True)

    def paths(self) -> list[str]:
        """편집이 건드리는 경로(옮긴 곳 포함)를 반환한다. 커밋할 경로 목록이다."""
        out: list[str] = []
        for e in self.edits:
            out.append(e.path)
            if e.kind == EDIT_MOVE and e.dest:
                out.append(e.dest)
        return sorted(dict.fromkeys(out))


def apply_edits(root: Path, edits: Iterable[Edit], aside: Path, marker: Path) -> EditApplier:
    """편집을 검사하고 작업 트리에 쓴 뒤 그 적용기를 반환한다. 커밋이 실패하면 반환한 적용기로 되돌린다.
    검사에 걸리면 아무것도 쓰지 않고 ``ApplyRefused``를 던진다. 쓰다 실패하면 되돌린 뒤 ``ApplyFailed``를 던진다."""
    ap = EditApplier(root, edits, aside, marker)
    ap.check()
    ap.apply()
    return ap


# ---------------------------------------------------------------------------
# 보고서 기록
# ---------------------------------------------------------------------------
def item_dicts(result: Any) -> list[dict[str, str]]:
    """업그레이드가 담당 팀에 확인을 부탁할 항목을 기록용 dict 목록으로 바꾼다. 보고서와 ``items.json``이 쓴다.
    ``code``는 항목 종류, ``file``은 확인할 파일, ``what``은 그 파일 안의 대상이다."""
    return [{"code": str(i.code), "file": str(i.file or ""), "what": str(i.what or "")}
            for i in list(getattr(result, "items", None) or [])]


def move_pairs(result: Any) -> list[dict[str, str]]:
    """업그레이드가 옮긴 파일마다 원래 경로와 새 경로를 ``{from, to}``로 반환한다. 새 경로 순서다.

    Read from the result's `move` edits (`Edit.path` -> `Edit.dest`), the same source as `moved` (the destinations
    of `pipeline`'s move set), so the `to` values equal `moved` one for one."""
    pairs = {str(e.dest): str(e.path) for e in getattr(result, "edits", None) or []
             if getattr(e, "kind", "") == EDIT_MOVE and getattr(e, "dest", "") and getattr(e, "path", "")}
    return [{"from": pairs[d], "to": d} for d in sorted(pairs)]


def upgrade_info(result: Any, commit: str = "", cap: int = DEFAULT_ITEM_CAP) -> UpgradeInfo:
    """업그레이드 결과로 report.json의 ``upgrade``를 만든다. 확인 항목은 ``cap``개까지 넣는다."""
    items = item_dicts(result)
    counts = {str(k): int(v) for k, v in dict(getattr(result, "counts", None) or {}).items()
              if isinstance(v, (int, float)) and not isinstance(v, bool)}
    return UpgradeInfo(
        upgraded=bool(getattr(result, "upgraded", False)), framework=str(getattr(result, "framework", "") or ""),
        from_version=str(getattr(result, "from_version", "") or ""),
        to_version=str(getattr(result, "to_version", "") or ""),
        boot_version=str(getattr(result, "boot_version", "") or ""),
        modules=[{str(k): str(v) for k, v in dict(m).items()} for m in getattr(result, "modules", None) or []],
        commit=commit, counts=counts, items=items[:max(0, int(cap))], items_total=len(items),
        kept_xml=[str(x) for x in getattr(result, "kept_xml", None) or []],
        removed=[str(x) for x in getattr(result, "removed", None) or []],
        moved=[str(x) for x in getattr(result, "moved", None) or []],
        moves=move_pairs(result),
        xml_files=[str(x) for x in getattr(result, "xml_files", None) or []],
        errors=[str(x) for x in getattr(result, "errors", None) or []],
        web_xml=[{"file": str(w.get("file", "")), "registrations": [dict(r) for r in w.get("registrations") or []]}
                 for w in getattr(result, "web_xml", None) or [] if isinstance(w, dict)],
        safeguards=[{str(k): str(v) for k, v in dict(s).items()} for s in getattr(result, "safeguards", None) or []])


PIN_KEPT_CODE = "BOM_PIN_KEPT"
PINS_KEPT_COUNT = "newer_pins_kept"


def _pin_at(text: str | None, row: Any) -> bool:
    """업그레이드 커밋의 pom 내용에 정리한 버전 표기가 같은 값으로 있었는지 반환한다. 읽지 못하면 False다."""
    if not text:
        return False
    from lxml import etree
    try:
        root = etree.fromstring(text.encode("utf-8"), etree.XMLParser(recover=True, resolve_entities=False,
                                                                      no_network=True, remove_comments=True))
    except (etree.XMLSyntaxError, ValueError):
        return False
    if root is None:
        return False

    def local(el: Any) -> str:
        return etree.QName(el).localname if isinstance(el.tag, str) else ""

    props: dict[str, str] = {}
    for el in root.iter():
        if local(el) == "properties":
            for p in el:
                if isinstance(p.tag, str):
                    props.setdefault(local(p), (p.text or "").strip())
    kind, key, version = str(row.kind or ""), str(row.key or ""), str(row.version or "")
    if kind == "property":
        return props.get(key) == version
    g, _, a = key.partition(":")
    for el in root.iter():
        if local(el) != "dependency":
            continue
        vals = {local(c): (c.text or "").strip() for c in el if isinstance(c.tag, str)}
        if vals.get("groupId") != g or vals.get("artifactId") != a:
            continue
        v = vals.get("version", "")
        m = re.fullmatch(r"\$\{([^}]+)\}", v)
        if v == version or (m and props.get(m.group(1)) == version):
            return True
    return False


def drop_tidied_pins(info: UpgradeInfo, ws: Any, removed: Iterable[Any]) -> int:
    """빌드 뒤 버전 정리가 지운 고정 버전을 업그레이드 기록에서 뺀다. 뺀 확인 항목 수를 반환한다.
    ``BOM_PIN_KEPT`` 항목과 그대로 둔 버전 수(``newer_pins_kept``)를 고치고 upgrade/ 아래 기록도 다시 쓴다.

    A `BOM_PIN_KEPT` item `{file, what=g:a}` goes when a removed row has the same pom and key (`management`
    rows: the import entry). `newer_pins_kept` drops by the removed `newer` / `unknown` rows whose pom held the
    same value at the upgrade commit (`info.commit`), never below 0. `items` keeps the cap it had (`items_total`
    is the full count); `items.json` / `summary.json` are rewritten. Rows the tidy put back are not passed in,
    so their items stay. Contract: docs/INTERFACES.md "v2.1z-cq" point 5."""
    rows = [r for r in removed if r is not None]
    if not rows or not info.upgraded:
        return 0
    def norm(p: Any) -> str:
        return str(p or "").replace("\\", "/").removeprefix("./") or "pom.xml"

    gone = {(norm(r.pom), str(r.key)) for r in rows}
    udir = Path(ws.run_dir) / UPGRADE_DIR
    full: list[dict[str, str]] = []
    try:
        loaded = json.loads((udir / ITEMS_FILE).read_text(encoding="utf-8"))
        if isinstance(loaded, list):
            full = [dict(x) for x in loaded if isinstance(x, dict)]
    except (OSError, ValueError):
        full = []
    capped = info.items_total > len(info.items)
    if not full:
        full = [dict(x) for x in info.items]
    keep = [x for x in full if not (x.get("code") == PIN_KEPT_CODE and (norm(x.get("file")), str(x.get("what")))
                                    in gone)]
    dropped = len(full) - len(keep)
    lowered = 0
    if info.counts.get(PINS_KEPT_COUNT):
        texts: dict[str, str | None] = {}
        for r in rows:
            if r.relation not in ("newer", "unknown"):
                continue
            pom = norm(r.pom)
            if pom not in texts:
                texts[pom] = ws.file_at(info.commit, pom) if info.commit else None
            if _pin_at(texts[pom], r):
                lowered += 1
        lowered = min(lowered, int(info.counts[PINS_KEPT_COUNT]))
        info.counts[PINS_KEPT_COUNT] = int(info.counts[PINS_KEPT_COUNT]) - lowered
    if not dropped and not lowered:
        return 0
    if dropped:
        cap = len(info.items) if capped else len(keep)
        info.items = keep[:cap]
        info.items_total = max(0, info.items_total - dropped)
    try:
        udir.mkdir(parents=True, exist_ok=True)
        if dropped:
            (udir / ITEMS_FILE).write_text(json.dumps(keep, ensure_ascii=False, indent=2), encoding="utf-8")
        (udir / SUMMARY_FILE).write_text(info.model_dump_json(indent=2), encoding="utf-8")
    except OSError:
        pass
    return dropped


def item_cap(rules: Any) -> int:
    """보고서에 넣는 확인 항목 수 상한(``report.max_items``)을 반환한다. 값이 잘못되면 기본값이다."""
    try:
        n = int(rules.get("report.max_items", DEFAULT_ITEM_CAP))
        return n if n >= 0 else DEFAULT_ITEM_CAP
    except (TypeError, ValueError, AttributeError):
        return DEFAULT_ITEM_CAP


__all__ = [
    "NOTHING_TO_CHANGE_LINE", "NO_ROOT_POM_LINE", "NOT_DECLARED_LINE", "NO_RECIPES_LINE", "SKIP_NOT_DECLARED",
    "SKIP_NO_RECIPES", "PendingUpgrade", "SKIP_BOOT_LINE", "SKIP_NOTHING",
    "SKIP_NO_ROOT_POM", "SKIP_REASONS", "failed_tail", "recipe_names", "recipes_tail", "skip_reason_of", "family_prefixes", "rules_overlay",
    "ASIDE_DIR",
    "FAILED_PREFIX",
    "FLAG_FAILED",
    "FLAG_UNAVAILABLE",
    "FLAG_UPGRADED",
    "ITEMS_FILE",
    "MARKER_FILE",
    "SKIPPED_LINE",
    "SUMMARY_FILE",
    "UNAVAILABLE_PREFIX",
    "UPGRADE_COMMIT",
    "UPGRADE_DIR",
    "WAY",
    "ApplyFailed",
    "ApplyRefused",
    "EditApplier",
    "UpgradeFacts",
    "apply_edits",
    "build_facts",
    "drop_tidied_pins",
    "generated_root_option",
    "item_cap",
    "item_dicts",
    "local_has",
    "skipped_line",
    "upgrade_info",
    "web_starter",
]


def generated_app_classes(result: Any) -> list[str]:
    """업그레이드가 쓴 Java 파일 가운데 ``@ImportResource``를 담은 파일의 경로를 반환한다. 만든 애플리케이션 클래스다.

    The upgrade's own edits (`EDIT_WRITE` of a `.java` path whose bytes hold `@ImportResource`, the filter
    `sbmig.fwupgrade.pipeline` applies to its generated application class); a Boot-style module's own class is
    never written by the upgrade, so it is never listed. Read by the bean-definitions step (docs/INTERFACES.md
    "v2.1z-dv" part 1)."""
    out: list[str] = []
    for e in list(getattr(result, "edits", None) or []):
        path = str(getattr(e, "path", "") or "").replace("\\", "/")
        data = getattr(e, "data", b"") or b""
        if getattr(e, "kind", "") == EDIT_WRITE and path.endswith(".java") and isinstance(data, bytes) \
                and b"@ImportResource" in data and path not in out:
            out.append(path)
    return out


# XML_BEANS_KEPT 항목은 이름 목록과 "<이유>: <이름 목록>" 부분을 "; "로 잇는다
_BEANS_KEPT_CODE = "XML_BEANS_KEPT"


def _names_left(what: str, moved: set[str]) -> str:
    """"XML에 남긴 빈" 안내(``XML_BEANS_KEPT``)에서 뒤 단계가 Java로 옮긴 빈의 이름을 뺀다.
    안내가 결과와 달라지지 않게 하려는 것이다. 빈 문자열이면 남은 빈이 없다는 뜻이다."""
    parts = str(what or "").split("; ")
    first = [n for n in parts[0].split(", ") if n and n not in moved]
    if not first:
        return ""
    rest: list[str] = []
    for part in parts[1:]:
        head, sep, names = part.partition(": ")
        if not sep:
            rest.append(part)
            continue
        kept = [n for n in names.split(", ") if n and n not in moved]
        rest.append(f"{head}: {', '.join(kept)}" if kept else head)
    return "; ".join([", ".join(first), *rest])


def after_bean_java(info: UpgradeInfo, ws: Any, deleted: Iterable[str], removed: Iterable[str],
                    moved: dict[str, set[str]]) -> bool:
    """XML 빈 정의를 Java 설정으로 옮긴 뒤 업그레이드 기록을 최종 트리에 맞춘다. 바꾼 것이 있으면 True다.
    지운 XML은 불러오는 목록과 수정 루프가 지키는 목록에서 빼고, 옮긴 빈 이름은 남긴 빈 항목에서 뺀다.

    docs/INTERFACES.md "v2.1z-dv" part 6: `kept_xml` loses the `@ImportResource` literals the step removed,
    `xml_files` the deleted paths; an `XML_BEANS_KEPT` item of a deleted file goes, one of a reduced file loses the
    moved names (and goes when none is left). An item of any other code stays, also on a deleted file: its matter
    (an option not carried, a check for the reader) is still there; the reports name the place as the original
    file.
    `items` keeps its cap (`items_total` is the full count); `upgrade/items.json` and `summary.json` are rewritten.
    `moved` / `removed` lists and every count stay as recorded (contract 11.11): `counts.beans_kept` is the
    upgrade's count of the `<bean>` declarations it did not act on (`contextxml`, its `handled` set and its own file
    list), which cannot be recounted on the final files without running the upgrade's reading again; the reports
    say the count was taken before the move."""
    if not info.upgraded:
        return False
    gone = {str(p).replace("\\", "/") for p in deleted if p}
    lits = {str(x) for x in removed if x}
    changed = False
    kept = [x for x in info.kept_xml if x not in lits]
    if kept != info.kept_xml:
        info.kept_xml, changed = kept, True
    files = [x for x in info.xml_files if str(x).replace("\\", "/") not in gone]
    if files != info.xml_files:
        info.xml_files, changed = files, True
    udir = Path(ws.run_dir) / UPGRADE_DIR
    full: list[dict[str, str]] = []
    try:
        loaded = json.loads((udir / ITEMS_FILE).read_text(encoding="utf-8"))
        if isinstance(loaded, list):
            full = [dict(x) for x in loaded if isinstance(x, dict)]
    except (OSError, ValueError):
        full = []
    capped = info.items_total > len(info.items)
    if not full:
        full = [dict(x) for x in info.items]

    def fix(items: list[dict[str, str]]) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        for it in items:
            path = str(it.get("file", "") or "").replace("\\", "/")
            if it.get("code") != _BEANS_KEPT_CODE:
                out.append(it)                           # 다른 종류의 항목은 파일을 지워도 남는다
                continue
            if path in gone:
                continue                                 # XML에 남긴 빈 항목은 지운 파일과 함께 없어진다
            if not moved.get(path):
                out.append(it)
                continue
            what = _names_left(str(it.get("what", "") or ""), moved.get(path) or set())
            if what:
                out.append({**it, "what": what})
        return out

    new_full = fix(full)
    items_changed = new_full != full
    if items_changed:
        dropped = len(full) - len(new_full)
        cap = len(info.items) if capped else len(new_full)
        info.items = new_full[:cap]
        info.items_total = max(0, int(info.items_total) - dropped)
        changed = True
    if changed:
        try:
            udir.mkdir(parents=True, exist_ok=True)
            if items_changed:
                (udir / ITEMS_FILE).write_text(json.dumps(new_full, ensure_ascii=False, indent=2), encoding="utf-8")
            (udir / SUMMARY_FILE).write_text(info.model_dump_json(indent=2), encoding="utf-8")
        except OSError:
            pass
    return changed


# 업그레이드가 일부러 XML에 남겼다고 보고서가 말하는 빈의 항목. DATASOURCE_OPTIONS는 업그레이드가 옮긴 빈이라 넣지 않는다
PINNED_CODES = ("DATASOURCE_KEPT", "CORE_BEAN_KEPT", "PLACEHOLDER_KEPT", "TX_MANAGERS")
_PIN_NAME = re.compile(r"[A-Za-z_][\w.\-]{0,63}")


def bean_java_pinned(result: Any) -> dict[str, set[str]]:
    """업그레이드가 XML에 남겼다고 알린 빈을 XML 경로마다 반환한다. XML 빈 정의를 옮기는 단계가 이 빈을 옮기지 않는다.

    docs/INTERFACES.md "v2.1z-dv" (follow-up): items of `PINNED_CODES` (rows `{code, file, what}` or objects with
    those fields; `result` may be the items themselves, an `UpgradeInfo` or the pipeline result). `what` is parts
    joined by "; ", each `<reason>: <first name>[, details]` (`contextxml.item_what`): the first name of each part
    is the bean id. `TX_MANAGERS` names every transaction manager of its first part (`transactions.TxDecision.what`)
    and every name of a `declarations-differ` part, all bean names. A part without names, an item without a file
    and a name that is not a bean name pin nothing (a class's simple name pins nothing: a nameless bean is never
    offered)."""
    items = result if isinstance(result, (list, tuple)) else list(getattr(result, "items", None) or [])
    out: dict[str, set[str]] = {}
    for it in items:
        get = it.get if isinstance(it, dict) else (lambda k, d=None, _it=it: getattr(_it, k, d))
        code = str(get("code", "") or "")
        path = str(get("file", "") or "").replace("\\", "/").strip("/")
        # 경로 없는 DATASOURCE_KEPT는 아무도 읽지 못한 파일에 대한 문장이라 조사한 파일의 빈과 관계없다. 고정하지 않는다
        if code not in PINNED_CODES or not path:
            continue
        names: set[str] = set()
        for part in str(get("what", "") or "").split("; "):
            _head, sep, rest = part.partition(": ")
            if not sep:
                continue
            found = [n.strip() for n in rest.split(",") if n.strip()]
            if code == "TX_MANAGERS":
                names |= {n for n in found if _PIN_NAME.fullmatch(n)}
            elif found and _PIN_NAME.fullmatch(found[0]):
                names.add(found[0])
        if names:
            out.setdefault(path, set()).update(names)
    return out
