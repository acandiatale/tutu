"""프레임워크 타입의 공개 시그니처를 `javap`로 읽어 오는 모듈.
실패하면 어떤 경우든 빈 문자열을 반환한다.

Contract: docs/INTERFACES.md "v2.1z-dp", part 4 (`public_signatures`).
* `<java_home>/bin/javap -public -cp <jars> <types…>`; no shell, stdin closed, stderr discarded.
* Types: at most 40, each made of Java identifier characters and dots (an option-looking name cannot pass).
  Jars: regular files only, no path holding the classpath separator.
* stdout is read by a thread with a byte cap (`max_chars * 4 + 4096`); once the cap is reached the child's whole
  process group is killed and the text read so far is kept (cut at a line, marked). A timeout kills the group and
  returns "". A non-zero exit WITH output keeps the output (javap exits 1 when one of several types is missing).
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
from pathlib import Path

log = logging.getLogger("sbmig.port")

MAX_TYPES = 40
_TYPE_RE = re.compile(r"(?:[^\W\d]|\$)[\w$]*(?:\.(?:[^\W\d]|\$)[\w$]*)*")
_TRUNCATED = "\n… (truncated)"


def _type_names(types: Sequence[str]) -> list[str]:
    out: list[str] = []
    for t in types or ():
        name = str(t).strip()
        if len(name) <= 512 and _TYPE_RE.fullmatch(name) and name not in out:
            out.append(name)
        if len(out) >= MAX_TYPES:
            break
    return out


def _jar_paths(jars: Sequence[Path]) -> list[str]:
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


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            proc.kill()
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass


def _trim(text: str, max_chars: int) -> str:
    # 상한을 넘으면 줄 단위로 자르고 잘렸다는 표시를 붙인다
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
    """프레임워크 jar에서 타입들의 공개 멤버 시그니처를 `javap -public`으로 읽어 반환한다.
    JDK나 `javap`가 없거나, 타입이나 jar가 없거나, 시간이 넘거나, 실행에 실패하면 빈 문자열을 반환한다.
    출력이 길면 `max_chars`에서 잘라 반환하고, 자식 프로세스는 프로세스 그룹째 끝낸다.

    Never raises; never leaves a child running."""
    try:
        return _run(java_home, jars, types, timeout_s, max_chars)
    except Exception as e:  # noqa: BLE001 - 시그니처는 없어도 되는 자료다
        log.debug("javap failed (%s)", type(e).__name__)
        return ""


def _run(java_home: str, jars: Sequence[Path], types: Sequence[str], timeout_s: float, max_chars: int) -> str:
    home = str(java_home or "").strip()
    if not home or home.lower() == "null" or max_chars <= 0:
        return ""
    javap = Path(home).expanduser().absolute() / "bin" / ("javap.exe" if os.name == "nt" else "javap")
    if not javap.is_file():
        return ""
    names = _type_names(types)
    cp = _jar_paths(jars)
    if not names or not cp:
        return ""
    cmd = [str(javap), "-public", "-cp", os.pathsep.join(cp), *names]
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kw["start_new_session"] = True
    env = dict(os.environ)
    env["JAVA_HOME"] = str(javap.parent.parent)
    try:
        proc = subprocess.Popen(cmd, env=env, **kw)  # noqa: S603 - 셸 없이 고정된 인자로 실행한다
    except OSError as e:
        log.debug("javap not started (%s)", type(e).__name__)
        return ""
    limit = max_chars * 4 + 4096
    buf = bytearray()
    full = threading.Event()

    def reader() -> None:
        stream = proc.stdout
        try:
            while True:
                chunk = stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)
                if not chunk:
                    return
                buf.extend(chunk[: limit - len(buf)])
                if len(buf) >= limit:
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
            proc.wait(timeout=max(1.0, min(5.0, timeout_s)))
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
    if timed_out:
        log.debug("javap timed out after %.1f s", timeout_s)
        return ""
    text = bytes(buf).decode("utf-8", errors="replace")
    if not text.strip():
        log.debug("javap gave no output (exit %s)", proc.returncode)
        return ""
    out = _trim(text, max_chars)
    log.debug("javap: %d type(s), %d chars kept (exit %s%s)", len(names), len(out), proc.returncode,
              ", output capped" if full.is_set() else "")
    return out
