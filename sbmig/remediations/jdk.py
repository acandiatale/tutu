"""취약점 조치만 하는 실행이 어느 JDK로 빌드할지 한 번 정하고, 재개할 때 그 JDK를 다시 확인하는 모듈.

Contract: docs/INTERFACES.md "v2.1z-df". `choose` runs once, in `chain.run_only` after the intake accepted the
upload: with `build.asis_java_home` null it returns None and nothing of the run changes; otherwise the folder is
checked by `sbmig.build.asis_jdk.check` (with the remediation gateway's `mvn -v` probe) and the project's Java
level is read from the uploaded poms exactly as the analysis reads them (`pom_parser.parse_poms` ->
`PomInfo.java_version`, inherited inside the tree; no effective properties: the remediation-only flow makes no
Maven call before its baseline build, and none is added for this). The as-is JDK is chosen when it is usable and
`asis_jdk.wanted(level, major)`; else the server's JDK with the reason. The chained remediation never calls this.
`recheck` is the resume check of a stored as-is JDK; `build_cfg` is the config the fix loop builds with.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sbmig.build import asis_jdk

from .models import BuildJdk

log = logging.getLogger("sbmig.remediations.jdk")

SETTING = asis_jdk.SETTING
MAX_ERROR = 400                                    # 기록에 남기는 첫 오류 한 줄의 최대 길이


def server_major(cfg: Any) -> int:
    """서버 JDK의 메이저 버전을 반환한다. 준비 점검이 이 값과 같은지 확인한다."""
    try:
        return int(getattr(cfg.build, "require_java_major", 0) or 21)
    except (TypeError, ValueError):
        return 21


def project_level(project: Path | str) -> int | None:
    """올린 프로젝트의 pom에서 Java 수준(메이저)을 읽는다. 선언이 없거나 읽지 못하면 None을 반환한다.
    이관의 분석과 같은 규칙으로 pom마다 읽고 가장 높은 값을 쓴다."""
    try:
        from sbmig.analyze.analyzer import PathView
        from sbmig.analyze.pom_parser import parse_poms
        poms, _warnings = parse_poms(PathView(project))
    except Exception as e:  # noqa: BLE001 - 수준을 읽지 못하면 선언이 없는 프로젝트로 본다
        log.debug("remediation JDK: the poms were not read: %s", e)
        return None
    return asis_jdk.project_level(poms, None)


def choose(cfg: Any, project: Path | str, probe: Callable[[Any], tuple[bool, str]] | None) -> BuildJdk | None:
    """이번 실행이 빌드에 쓸 JDK를 정한다. ``build.asis_java_home``이 없으면 None을 반환한다.
    - 설정한 JDK를 쓸 수 없으면 경고를 남기고 서버 JDK를 쓴다
    - 프로젝트 수준이 그 JDK보다 높으면 서버 JDK를 쓴다
    - 그 밖에는 설정한 JDK를 쓴다. 수준을 선언하지 않은 프로젝트도 그 JDK로 먼저 빌드한다
    예외를 던지지 않는다.

    `probe(cfg_copy) -> (ok, text)` is the gateway's `mvn -v` (`ServerMaven.maven_probe`); None skips the Maven
    start check (the `release` file then gives the major)."""
    if asis_jdk.configured(cfg) is None:
        return None
    server = server_major(cfg)
    level = project_level(project)
    try:
        found = asis_jdk.check(cfg, run_mvn=probe)
    except Exception as e:  # noqa: BLE001 - 점검이 실패하면 쓸 수 없는 것으로 본다
        found = asis_jdk.Problem(f"the folder could not be checked ({type(e).__name__})")
    if isinstance(found, asis_jdk.Problem):
        log.warning("remediation: WARNING %s=%s cannot be used: %s; every build of this run uses the server's Java %d",
                    SETTING, asis_jdk.configured(cfg), found.why, server)
        return BuildJdk(major=server, source="server", level=level, server_major=server,
                        why=f"{SETTING} cannot be used: {found.why}")
    if found is None:
        return None
    if not asis_jdk.wanted(level, found.major):
        log.info("remediation: the project's Java level %s is above Java %d of %s; every build uses the server's "
                 "Java %d", level, found.major, SETTING, server)
        return BuildJdk(major=server, source="server", level=level, server_major=server, asis_major=found.major,
                        why=f"the project's Java level {level} is above Java {found.major} of {SETTING}")
    why = (f"the project's Java level is {level}" if level is not None
           else "the project declares no Java level; the as-is JDK is tried first")
    log.info("remediation: every build of this run uses Java %d of %s=%s (%s)", found.major, SETTING, found.home, why)
    return BuildJdk(major=found.major, home=found.home, source="asis", level=level, server_major=server,
                    asis_major=found.major, why=why)


def recheck(cfg: Any, jdk: BuildJdk, probe: Callable[[Any], tuple[bool, str]] | None) -> str:
    """재개할 때 저장된 JDK를 아직 쓸 수 있는지 확인한다. 쓸 수 있으면 빈 문자열을, 아니면 이유를 반환한다.
    폴더와 ``bin/javac``가 있고, 메이저 버전이 저장된 값과 같고, 그 JDK로 Maven이 시작돼야 한다.

    The folder is the stored one, not the current setting: a changed setting must not switch the JDK between
    the baseline and a candidate."""
    if record_problem(jdk):
        return record_problem(jdk)
    if not jdk.home:
        return ""
    try:
        home = Path(jdk.home)
        if not home.is_absolute():
            return "the saved JDK folder is not an absolute path"
        if not home.is_dir():
            return f"the folder {home} does not exist"
        if not (home / "bin" / "javac").is_file() and not (home / "bin" / "javac.exe").is_file():
            return f"{home} holds no bin/javac"
        major = asis_jdk.release_major(home)
        if probe is not None:
            ok, text = probe(asis_jdk.with_java_home(cfg, str(home)))
            if not ok:
                return f"Maven does not start with JAVA_HOME={home} ({' '.join(str(text or '').split())[:200]})"
        if major is None:
            major = asis_jdk.java_version_major(home)
        if major is not None and jdk.major is not None and major != jdk.major:
            return f"{home} is now Java {major}, the run started on Java {jdk.major}"
        return ""
    except Exception as e:  # noqa: BLE001 - 확인하지 못하면 쓸 수 없는 것으로 본다
        return f"the folder could not be checked ({type(e).__name__})"


def build_cfg(cfg: Any, jdk: BuildJdk | None) -> Any:
    """이 실행의 JDK로 빌드하는 설정을 반환한다. 서버 JDK면 받은 설정을 그대로 반환한다."""
    if jdk is None or not jdk.home:
        return cfg
    return asis_jdk.with_java_home(cfg, jdk.home)


def first_error(log_path: Path | str | None, project: Path | str | None, summary: str = "",
                known_roots: Any = ()) -> str:
    """빌드 시도의 첫 오류 한 줄을 반환한다. 길면 자른다. 빈 문자열은 반환하지 않는다.
    - 로그 파일의 첫 컴파일 오류(javac 줄)를 프로젝트 기준 경로로 쓴다
    - 컴파일 오류가 없으면 로그의 첫 ``Failed to execute goal`` 줄을 쓴다. 다음 줄에 해석하지 못한 의존성이 있으면 붙인다
    - 그것도 없으면 요약의 첫 ``[ERROR]`` 줄, 그다음은 요약의 마지막 줄을 쓴다. ``COMPILATION ERROR :`` 같은 머리 줄은 오류로 치지 않는다
    서버의 절대 경로는 ``mask_paths``로 가린다. ``known_roots``는 서버의 폴더(로컬 저장소, settings, JDK, 실행 폴더)다.

    The compile error comes from the migration's reader (`normalize_step.compile_error_in_file`: the whole log,
    javac lines relative to `project`)."""
    from sbmig.loop.normalize_step import compile_error_in_file
    pick, coord = "", ""
    if log_path is not None:
        try:
            if Path(log_path).is_file():
                _found, pick = compile_error_in_file(Path(log_path), str(project or ""))
        except OSError:
            pick = ""
    lines = [ln.strip() for ln in str(summary or "").splitlines() if ln.strip()]
    if not pick and log_path is not None:
        pick, coord = _failed_goal_in_file(Path(log_path))
    if not pick:
        pick = next((ln for ln in lines if "Failed to execute goal" in ln), "")
    if not pick:
        pick = next((ln for ln in lines if ln.startswith(("[ERROR]", "[FATAL]")) and not _header(ln)), "")
    if not pick:
        pick = lines[-1] if lines else "the build ended without an error line"
    pick = mask_paths(pick.removeprefix("[ERROR]").removeprefix("[FATAL]").strip(), project, known_roots)
    suffix = f" (dependency: {mask_paths(coord, project, known_roots)})" if coord else ""
    room = MAX_ERROR - len(suffix)
    if len(pick) > room:
        pick = pick[:room - 1] + "…"
    return pick + suffix


_SCAN_LINES = 200_000                             # Failed to execute goal 줄을 찾을 때 읽는 최대 줄 수
_LINE_CAP = 65_536                                # 한 줄에서 보는 최대 바이트
_COORD_LOOKAHEAD = 10                             # goal 줄 뒤에서 dependency 줄을 찾는 줄 수
_COORD_MAX = 200                                  # 기록하는 좌표의 최대 길이


def _failed_goal_in_file(path: Path) -> tuple[str, str]:
    """로그 파일에서 첫 ``Failed to execute goal`` 줄과 그 뒤의 첫 ``dependency:`` 좌표를 찾는다.
    컴파일 오류가 없는 빌드 실패를 한 줄로 설명할 때 쓴다. 좌표는 받지 못한 의존성의 이름이다.
    없거나 읽지 못한 값은 빈 문자열이고, 호출한 쪽은 빌드 요약에서 오류 줄을 찾는다.

    Maven prints an unresolvable dependency on the lines after the goal line as `[ERROR] dependency: g:a:t:v (scope)`;
    only the coordinate (the first word) is kept."""
    goal = ""
    try:
        if not path.is_file():
            return "", ""
        with open(path, "rb") as fh:
            after = 0
            for _ in range(_SCAN_LINES):
                raw = fh.readline(_LINE_CAP)
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not goal:
                    if line.startswith("[ERROR]") and "Failed to execute goal" in line:
                        goal = line
                    continue
                after += 1
                body = line.removeprefix("[ERROR]").strip()
                if body.startswith("dependency:"):
                    words = body[len("dependency:"):].split()
                    return goal, (words[0][:_COORD_MAX] if words else "")
                if after >= _COORD_LOOKAHEAD:
                    break
    except OSError:
        return goal, ""
    return goal, ""


def mask_paths(text: str, project: Path | str | None, known_roots: Any = (), *, keep_lines: bool = False) -> str:
    """기록할 오류 줄에서 서버 경로를 가린다. 프로젝트 폴더는 지워서 프로젝트 기준 경로로 만든다.
    서버의 알려진 폴더(홈, 로컬 저장소, settings 파일의 폴더, JDK, 실행 폴더)는 경로 모양과 관계없이 그대로 찾아 가린다.
    그 밖의 절대 경로는 파일 이름만 남긴다. 비밀 값도 지운다.

    Order: the project folder made relative (literal, both slash directions); every known root replaced as a
    literal prefix by `…` (both slash directions, with `file:` / `file://` / `file:///`, case-insensitive for a
    drive path), so `C:/Users/…`, `file:/home/…` and a folder name with a space are masked; a UNC path under no
    known root by `_UNC_RE`; then `sbmig.rewrite.failure.clean_reason` (registered secrets, URL credentials,
    every other absolute path to `…/<name>`; its own length cap). The patterns of `failure.py` are not changed:
    the migration's own texts stay as they are. A root is replaced only where a path starts (`_PATH_START`), and
    only an absolute root is used (`~` expanded). `keep_lines=True` (a build summary of several lines) stops after
    the known roots and the UNC pattern: no `clean_reason`, so a text without such a path is returned unchanged."""
    if not text:
        return text
    from sbmig.rewrite.failure import clean_reason
    proj = _root_forms(project)
    for root in proj:
        text = _replace_root(text, root, "")
    roots = {r for k in (Path.home(), *known_roots) for r in _root_forms(k)} - set(proj)
    for root in sorted(roots, key=len, reverse=True):
        text = _replace_root(text, root, "…")
    text = _UNC_RE.sub(lambda m: "…\\" + m.group("name"), text)
    if keep_lines:
        return text
    text = clean_reason(text, [str(project)] if project and str(project) != "." else [])
    return _ELLIPSES_RE.sub("…", text)


# 알려진 폴더 밖의 UNC 경로(\\server\share\…\name). 파일 이름만 남긴다
_UNC_RE = re.compile(r"\\\\[^\\\s]+\\[^\\\s]+(?:\\[^\\\s]+)*\\(?P<name>[^\\\s]+)")
_ELLIPSES_RE = re.compile(r"…+")
_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
# 경로가 시작하는 자리: 글의 처음, 공백, 따옴표, 괄호, `=`, `,`, `;`, `:` 뒤. 호스트 이름이나 글자 바로 뒤는 아니다
_PATH_START = r"(?<![^\s'\"(\[{<=,;:])"


def _root_forms(root: Any) -> list[str]:
    """폴더 하나의 표기들(그대로, 실제 경로, / 와 \\ 방향)을 반환한다. 비었거나 너무 짧은 값은 뺀다."""
    if root is None or str(root).strip() in ("", ".", "/", "\\"):
        return []
    raw = str(root).strip()
    if raw.startswith("~"):
        raw = str(Path(raw).expanduser())
    raw = raw.rstrip("/\\")
    absolute = raw.startswith(("/", "\\\\")) or bool(_DRIVE_RE.match(raw + "/"))
    # 상대 경로(src, target)는 프로젝트 안의 경로와 겹친다. 그 표기는 쓰지 않고 절대 경로로 바꾼 표기만 쓴다
    forms = {raw} if absolute else set()
    if not _DRIVE_RE.match(raw + "/") and not raw.startswith("\\\\"):
        try:
            forms.add(str(Path(raw).resolve()).rstrip("/\\"))
        except (OSError, RuntimeError, ValueError):
            pass
    out: set[str] = set()
    for f in forms:
        if len(f) < 3:
            continue
        out.update({f, f.replace("\\", "/"), f.replace("/", "\\")})
    return sorted(out, key=len, reverse=True)


def _replace_root(text: str, root: str, by: str) -> str:
    """``root``로 시작하는 경로 앞부분을 ``by``로 바꾼다. ``file:`` 접두어도 함께 바꾼다. 드라이브 경로는 대소문자를 가리지 않는다.
    root 뒤가 경로 구분자나 경로의 끝일 때만 바꾼다(``/home/al``이 ``/home/alice``를 바꾸지 않게)."""
    flags = re.IGNORECASE if _DRIVE_RE.match(root) else 0
    # `//server/share` 같은 루트는 `http:` 뒤의 `//host`와 헷갈리므로 `:` 뒤에서는 바꾸지 않는다
    start = _PATH_START.replace(";:", ";") if root.startswith(("//", "\\\\")) else _PATH_START
    rx = re.compile(start + r"(?:file:/{0,3})?" + re.escape(root) + r"(?=[\\/]|$|[\s'\";:,)\]])", flags)
    if not by:
        # 프로젝트 폴더는 지워 프로젝트 기준 경로로 만든다. 폴더만 적힌 곳은 "."로 쓴다
        text = re.sub(rx.pattern + r"[\\/]", "", text, flags=flags)
        return rx.sub(".", text)
    return rx.sub(by, text)


def _header(line: str) -> bool:
    """Maven 로그의 머리 줄(``COMPILATION ERROR :``, 빈 ``[ERROR]``, 안내 줄)이면 True를 반환한다.
    빌드 실패를 설명할 오류 줄을 고를 때, 원인을 알려 주지 않는 이런 줄은 건너뛴다."""
    body = line.removeprefix("[ERROR]").removeprefix("[FATAL]").strip()
    return (not body or body.rstrip(" :") in ("COMPILATION ERROR", "COMPILATION WARNING")
            or body.startswith(("To see the full stack trace", "Re-run Maven", "For more information",
                                "-> [Help", "[Help")))


def record_problem(jdk: Any) -> str:
    """state에 저장된 JDK 기록을 쓸 수 있는지 본다. 쓸 수 있으면 빈 문자열을, 아니면 이유(영어)를 반환한다.
    모양이 다른 값(문자열, 숫자가 아닌 메이저, 목록이 아닌 시도 기록)은 쓸 수 없는 기록이다. 예외를 던지지 않는다."""
    if not isinstance(jdk, BuildJdk):
        return "the saved JDK record is not readable"
    if not isinstance(jdk.home, str) or not isinstance(jdk.source, str):
        return "the saved JDK record is not readable"
    for v in (jdk.major, jdk.server_major, jdk.level, jdk.asis_major):
        if not _number_or_none(v):
            return "the saved JDK record is not readable"
    if jdk.home and (jdk.major is None or not Path(jdk.home).is_absolute()):
        return "the saved JDK record is not readable"
    if not isinstance(jdk.tried, list) or not all(isinstance(a, dict) for a in jdk.tried):
        return "the saved JDK record is not readable"
    for a in jdk.tried:
        # 시도 기록의 메이저는 숫자, 통과 여부는 참거짓, 오류와 로그는 글이어야 한다
        if (not _number_or_none(a.get("major")) or not isinstance(a.get("ok", False), bool)
                or not isinstance(a.get("ended", True), bool)
                or not all(isinstance(a.get(k) or "", str) for k in ("error", "log", "source"))):
            return "the saved JDK record is not readable"
    return ""


def _number_or_none(v: Any) -> bool:
    """정수(참거짓 제외)나 None이면 True를 반환한다."""
    return v is None or (isinstance(v, int) and not isinstance(v, bool))


def remediation_scope_facts(cfg: Any, jdk: BuildJdk | None, project: Path | str, applied: Any) -> list[str]:
    """이관 없이 조치만 하는 실행의 수정 루프에 넣을 "Scope of this run" 줄을 만든다.
    프로젝트의 Java 수준, 빌드하는 JDK, 올린 라이브러리 버전, 고쳐도 되는 것과 안 되는 것을 쓴다.

    The level is the stored one when the run chose a JDK, else read from `project`'s poms like `choose` (no Maven
    call). The JDK is the run's (`jdk.major`), else the server's. No path and no setting name."""
    level = jdk.level if jdk is not None else project_level(project)
    major = jdk.major if jdk is not None and isinstance(jdk.major, int) else server_major(cfg)
    lv = f"Java level {level}" if level is not None else "no Java level declared in its poms"
    bumps = "; ".join(f"{p.ga} {p.from_version} -> {p.to_version}" for p in (applied or [])) or "(none recorded)"
    return [
        f"this run: no migration; the project stays as uploaded ({lv}, built with JDK {major}); javax.* stays "
        "javax.*; its frameworks, parent poms and plugins are not changed",
        "the only change of this run: these library versions were raised to fix vulnerabilities: " + bumps,
        "a fix may: change the project's own source files so that they compile against the raised versions "
        "(a renamed, removed or changed API of those libraries)",
        "a fix must not: edit a pom, create, delete or move a file, change the Java level or the JDK, change the "
        "package of a javax.* import, add a library, undo or change a raised version",
    ]


def public_view(jdk: Any) -> dict[str, Any] | None:
    """화면과 보고서 파일에 내보낼 JDK 정보를 만든다. JDK 폴더 경로와 설정 이름은 넣지 않는다.
    기록이 없거나 읽을 수 없으면 None을 반환한다.
    - ``major``, ``source``(asis 또는 server), ``server``, ``level``
    - ``reason``: asis(올린 그대로의 JDK), fallback(그 JDK에서 실패해 서버 JDK로 바꿈), level_above(수준이 더 높음),
      unusable(설정한 JDK를 쓸 수 없음)
    - ``tried``, ``tried_ok``: 끝까지 실행된 조치 전 빌드 시도의 메이저 버전과 통과 여부. 바꾼 적이 없으면 없다

    `attempts` (report.json only, `with_attempts=True`) is not here: see `public_attempts`."""
    if jdk is None or record_problem(jdk):
        return None
    if jdk.source == "server" and any(a.get("source") == "asis" for a in jdk.tried):
        reason = "fallback"
    elif jdk.source == "asis":
        reason = "asis"
    elif jdk.asis_major is not None:
        reason = "level_above"
    else:
        reason = "unusable"
    out: dict[str, Any] = {"major": jdk.major, "source": jdk.source, "server": jdk.server_major, "level": jdk.level,
                           "reason": reason}
    if reason == "level_above":
        out["asis"] = jdk.asis_major
    if jdk.tried:
        out["tried"] = [a.get("major") for a in jdk.tried]
        out["tried_ok"] = [bool(a.get("ok")) for a in jdk.tried]
        ended = [a.get("ended", True) is not False for a in jdk.tried]
        if not all(ended):
            # Maven의 결론 없이 끝난 시도(시간 초과)가 있을 때만 넣는다
            out["tried_ended"] = ended
    return out


def public_attempts(jdk: Any) -> list[dict[str, Any]]:
    """보고서 파일에 넣을 조치 전 빌드 시도 목록(메이저, 출처, 통과 여부, 첫 오류, 실행 폴더 기준 로그)을 반환한다.
    서버의 JDK 폴더 경로는 넣지 않는다. JDK 기록이 없거나 읽을 수 없거나, 기록된 시도가 없으면 빈 목록이다."""
    if jdk is None or record_problem(jdk):
        return []
    keys = ("major", "source", "ok", "ended", "error", "log")
    return [{k: a.get(k) for k in keys} for a in jdk.tried]
