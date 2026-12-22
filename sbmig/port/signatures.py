"""프레임워크 타입의 공개 시그니처와 상수 값을 `javap`로 읽어 오는 모듈.
`javap` 자식 프로세스를 정해진 옵션과 시간과 바이트 상한으로 돌리는 함수도 여기 하나만 둔다.

Contract: docs/INTERFACES.md "v2.1z-dp", part 4 (`public_signatures`); v2.1z-dw part 1 (constant values, UTF-8
output, the shared bounded runner).
* `<java_home>/bin/javap <utf-8 options> -public -constants -cp <jars> <types…>`; no shell, stdin closed, stderr
  discarded. `-constants` only for a JDK 9+ runtime image (`prints_exact_constants`): JDK 8's javap prints a
  backslash in a value raw, which reads as an escape. The UTF-8 options (`-J-Dfile.encoding`, `-J-Dsun.stdout.encoding`, `-J-Dstdout.encoding`) make the
  child print UTF-8 whatever the locale is: measured on JDK 8, 11, 18, 19 and 21 under `LC_ALL=C` (JDK 8 needs
  `file.encoding`, JDK 18+ `stdout.encoding`; a property a JDK does not know is ignored).
* Types: at most 40, each made of Java identifier characters and dots (an option-looking name cannot pass).
  Jars: regular files only, no path holding the classpath separator.
* `run_javap` is the ONE place that starts `javap`: the option list is chosen in code by a mode name
  (`JAVAP_MODES`), never taken from input; stdout is read by a thread with a raw byte cap; once the cap is reached
  or the time is up the child's whole process group is killed. `sbmig.port.members` calls it too.
* `public_signatures`: byte cap `max_chars * 4 + 4096`; the text read so far is kept when the cap is reached (cut
  at a line, marked). A timeout returns "". A non-zero exit WITH output keeps the output (javap exits 1 when one of
  several types is missing).
* POSIX: `start_new_session=True` so `killpg` reaches grandchildren; Windows: `CREATE_NEW_PROCESS_GROUP` + kill.
"""
from __future__ import annotations

import logging
import os
import re
import signal
import subprocess
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("sbmig.port")

MAX_TYPES = 40
_TYPE_RE = re.compile(r"(?:[^\W\d]|\$)[\w$]*(?:\.(?:[^\W\d]|\$)[\w$]*)*")
_TRUNCATED = "\n… (truncated)"

# 자식이 지역 설정과 상관없이 UTF-8로 출력하게 하는 옵션이다
UTF8_OPTIONS = ("-J-Dfile.encoding=UTF-8", "-J-Dsun.stdout.encoding=UTF-8", "-J-Dstdout.encoding=UTF-8")
# 모드 이름마다 정해진 옵션 목록이다. 입력에서 옵션을 받지 않는다
JAVAP_MODES: dict[str, tuple[str, ...]] = {
    "public": ("-public", "-constants"),
    "public-no-values": ("-public",),
    "bodies": ("-v", "-p"),
}


def prints_exact_constants(javap: Path) -> bool:
    """이 `javap`가 상수 값을 잘못 읽힐 일 없이 찍는지 반환한다. 모듈 런타임(JDK 9 이상)만 그렇다.

    Measured on JDK 8, 11, 18, 19, 21 with a backslash, a control character, an apostrophe, a trailing blank, a
    non-BMP character, U+0085, U+2028, a lone surrogate, a quote and a newline: JDK 11 and later print every value
    as an unambiguous Java literal; JDK 8 prints a backslash raw (`"a\b"` for the value a-backslash-b). JDK 8 has
    no `lib/modules` (and may have no `release` file), so the runtime image decides."""
    try:
        return (Path(javap).parent.parent / "lib" / "modules").is_file()
    except (OSError, ValueError):
        return False


def valid_type_names(types: Sequence[str]) -> list[str]:
    """Java 이름 모양인 타입 이름만 순서대로 최대 40개 골라 반환한다.
    옵션처럼 생긴 이름이나 공백이 든 이름은 빠진다.

    Unique, order kept, at most `MAX_TYPES`, each at most 512 characters."""
    out: list[str] = []
    for t in types or ():
        name = str(t).strip()
        if len(name) <= 512 and _TYPE_RE.fullmatch(name) and name not in out:
            out.append(name)
        if len(out) >= MAX_TYPES:
            break
    return out


def valid_jar_paths(jars: Sequence[Path]) -> list[str]:
    """일반 파일인 jar의 절대 경로만 순서대로 골라 반환한다.
    클래스패스 구분자가 든 경로는 빠진다.

    Unique, order kept; a directory, a device or a missing path is dropped."""
    out: list[str] = []
    for j in jars or ():
        try:
            p = Path(j).expanduser().absolute()
            if os.pathsep in str(p) or not p.is_file() or str(p) in out:
                continue
        except (OSError, ValueError):
            continue
        out.append(str(p))
    return out


def javap_tool(java_home: str) -> Path | None:
    """JDK 폴더에서 `javap` 실행 파일을 찾아 반환한다. 없으면 None을 반환한다.

    `java_home` "" or "null" = None."""
    home = str(java_home or "").strip()
    if not home or home.lower() == "null":
        return None
    try:
        javap = Path(home).expanduser().absolute() / "bin" / ("javap.exe" if os.name == "nt" else "javap")
        return javap if javap.is_file() else None
    except (OSError, ValueError):
        return None


@dataclass(frozen=True)
class JavapOutput:
    """`javap` 한 번의 실행 결과를 담는다.

    `data` = raw stdout bytes read (at most the cap); `started` = the child was started; `timed_out` = the time ran
    out (the group was killed); `capped` = the byte cap was reached (the group was killed, `data` ends mid-way);
    `returncode` = the exit code, None when unknown."""
    data: bytes = b""
    started: bool = False
    timed_out: bool = False
    capped: bool = False
    returncode: int | None = None


def _kill_group(proc: subprocess.Popen) -> None:
    """`javap` 자식을 프로세스 그룹째 강제로 끝낸다. Windows에서는 자식 하나만 끝낸다. 이미 끝났으면 아무 일도 없다."""
    try:
        if os.name == "nt":
            proc.kill()
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass


def run_javap(javap: Path, mode: str, classpath: Sequence[str], names: Sequence[str], *, timeout_s: float,
              max_bytes: int) -> JavapOutput:
    """`javap`를 모드에 정해진 옵션으로 한 번 실행하고 표준 출력을 바이트 상한까지 읽어 반환한다.
    시간이 넘거나 상한에 닿으면 자식을 프로세스 그룹째 끝낸다. 예외를 내지 않는다.

    `classpath` and `names` must already be validated (`valid_jar_paths`, `valid_type_names`); an unknown mode,
    an empty classpath or no name = nothing is started. Never leaves a child running."""
    try:
        return _run_javap(javap, mode, classpath, names, timeout_s, max_bytes)
    except Exception as e:  # noqa: BLE001 - 호출하는 쪽은 결과가 없어도 계속한다
        log.debug("javap run failed (%s)", type(e).__name__)
        return JavapOutput()


def _run_javap(javap: Path, mode: str, classpath: Sequence[str], names: Sequence[str], timeout_s: float,
               max_bytes: int) -> JavapOutput:
    """``run_javap``의 실제 작업을 한다. 자식을 실행하고, 출력은 따로 만든 스레드가 읽는다.
    그래서 `javap`가 아무것도 출력하지 않고 멈춰도 정한 시간에 끝낼 수 있다."""
    opts = JAVAP_MODES.get(mode)
    if opts is None or not classpath or not names or max_bytes <= 0 or timeout_s <= 0:
        return JavapOutput()
    cmd = [str(javap), *UTF8_OPTIONS, *opts, "-cp", os.pathsep.join(classpath), *names]
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kw["start_new_session"] = True
    env = dict(os.environ)
    env["JAVA_HOME"] = str(Path(javap).parent.parent)
    try:
        proc = subprocess.Popen(cmd, env=env, **kw)  # noqa: S603 - 셸 없이 고정된 인자로 실행한다
    except OSError as e:
        log.debug("javap not started (%s)", type(e).__name__)
        return JavapOutput()
    buf = bytearray()
    full = threading.Event()

    def reader() -> None:
        stream = proc.stdout
        try:
            while True:
                chunk = stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)
                if not chunk:
                    return
                buf.extend(chunk[: max_bytes - len(buf)])
                if len(buf) >= max_bytes:
                    full.set()
                    return
        except (OSError, ValueError):
            return

    t = threading.Thread(target=reader, name="javap-reader", daemon=True)
    t.start()
    t.join(timeout_s)
    timed_out = t.is_alive()
    if timed_out or full.is_set():
        _kill_group(proc)
    else:
        # 출력은 끝났다. 남은 종료만 기다리고, 그래도 끝나지 않으면 끝낸다
        try:
            proc.wait(timeout=max(0.5, min(5.0, timeout_s)))
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_group(proc)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    t.join(2)
    try:
        if proc.stdout:
            proc.stdout.close()
    except OSError:
        pass
    return JavapOutput(data=bytes(buf), started=True, timed_out=timed_out, capped=full.is_set(),
                       returncode=proc.returncode)


def _trim(text: str, max_chars: int) -> str:
    """`javap` 출력을 프롬프트에 넣을 길이로 줄인다. ``Compiled from`` 줄은 뺀다.
    ``max_chars``를 넘으면 줄 단위로 자르고 잘렸다는 표시를 붙인다."""
    lines = [ln for ln in text.splitlines() if not ln.startswith("Compiled from ")]
    out = "\n".join(lines).strip()
    if len(out) <= max_chars:
        return out
    room = max(0, max_chars - len(_TRUNCATED))
    cut = out[:room]
    nl = cut.rfind("\n")
    if nl > 0:
        cut = cut[:nl]
    return (cut + _TRUNCATED)[:max_chars]


def public_signatures(java_home: str, jars: Sequence[Path], types: Sequence[str], *, timeout_s: float = 20.0,
                      max_chars: int = 12000) -> str:
    """프레임워크 jar에서 타입들의 공개 멤버 시그니처와 상수 값을 `javap -public -constants`로 읽어 반환한다.
    JDK나 `javap`가 없거나, 타입이나 jar가 없거나, 시간이 넘거나, 실행에 실패하면 빈 문자열을 반환한다.
    출력이 길면 `max_chars`에서 잘라 반환하고, 자식 프로세스는 프로세스 그룹째 끝낸다.

    Never raises; never leaves a child running."""
    try:
        return _run(java_home, jars, types, timeout_s, max_chars)
    except Exception as e:  # noqa: BLE001 - 시그니처는 없어도 되는 자료다
        log.debug("javap failed (%s)", type(e).__name__)
        return ""


def _run(java_home: str, jars: Sequence[Path], types: Sequence[str], timeout_s: float, max_chars: int) -> str:
    """``public_signatures``의 실제 작업을 한다. 시그니처를 얻지 못하면 빈 문자열이다.
    볼 타입이나 jar가 없을 때, `javap`가 없거나 시간을 넘기거나 아무것도 출력하지 않을 때가 그렇다.
    `javap`가 상수의 문자열 값을 정확히 출력하지 못하는 JDK면 상수 값 없이 시그니처만 읽는다."""
    if max_chars <= 0:
        return ""
    javap = javap_tool(java_home)
    if javap is None:
        return ""
    names = valid_type_names(types)
    cp = valid_jar_paths(jars)
    if not names or not cp:
        return ""
    mode = "public" if prints_exact_constants(javap) else "public-no-values"
    res = run_javap(javap, mode, cp, names, timeout_s=timeout_s, max_bytes=max_chars * 4 + 4096)
    if not res.started:
        return ""
    if res.timed_out:
        log.debug("javap timed out after %.1f s", timeout_s)
        return ""
    text = res.data.decode("utf-8", errors="replace")
    if not text.strip():
        log.debug("javap gave no output (exit %s)", res.returncode)
        return ""
    out = _trim(text, max_chars)
    log.debug("javap: %d type(s), %d chars kept (exit %s%s)", len(names), len(out), res.returncode,
              ", output capped" if res.capped else "")
    return out
