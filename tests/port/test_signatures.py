"""Bounded `javap -public` of framework types (docs/INTERFACES.md "v2.1z-dp", part 4)."""
from __future__ import annotations

import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from sbmig.port.signatures import public_signatures

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="fake javap scripts are POSIX shell")


def _fake_jdk(root: Path, script: str) -> Path:
    home = root / "jdk"
    (home / "bin").mkdir(parents=True)
    javap = home / "bin" / "javap"
    javap.write_text("#!/bin/sh\n" + script, encoding="utf-8")
    javap.chmod(javap.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return home


def _jar(root: Path) -> Path:
    jar = root / "fw.jar"
    jar.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    return jar


def _gone(pid: int, wait_s: float = 5.0) -> bool:
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        # a zombie reparented to init still answers kill(0) until reaped; ask ps for its state
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        if not out or out.startswith("Z"):
            return True
        time.sleep(0.05)
    return False


def test_output_is_returned_and_arguments_are_passed(tmp_path):
    args = tmp_path / "args.txt"
    home = _fake_jdk(tmp_path, f'printf "%s\\n" "$@" > "{args}"\necho "Compiled from \\"Base.java\\""\n'
                               'echo "public abstract class com.example.fw.Base {"\necho "}"\n')
    jar = _jar(tmp_path)
    out = public_signatures(str(home), [jar], ["com.example.fw.Base", "com.example.fw.Base", "-version", "a b",
                                                "com.example.fw.Inner$Part"])
    assert out == "public abstract class com.example.fw.Base {\n}"
    assert args.read_text().splitlines() == ["-public", "-cp", str(jar.absolute()), "com.example.fw.Base",
                                             "com.example.fw.Inner$Part"]


def test_at_most_forty_types(tmp_path):
    args = tmp_path / "args.txt"
    home = _fake_jdk(tmp_path, f'printf "%s\\n" "$@" > "{args}"\necho ok\n')
    public_signatures(str(home), [_jar(tmp_path)], [f"com.example.T{i}" for i in range(60)])
    assert len(args.read_text().splitlines()) == 3 + 40


@pytest.mark.parametrize("case", ["no-home", "no-javap", "no-jar", "dir-jar", "no-types", "exit1"])
def test_empty_on_any_failure(tmp_path, case):
    home = _fake_jdk(tmp_path, "exit 1\n" if case == "exit1" else "echo ok\n")
    jar = _jar(tmp_path)
    if case == "no-home":
        assert public_signatures("", [jar], ["a.B"]) == ""
        return
    if case == "no-javap":
        (tmp_path / "empty").mkdir()
        assert public_signatures(str(tmp_path / "empty"), [jar], ["a.B"]) == ""
        return
    jars = {"no-jar": [tmp_path / "missing.jar"], "dir-jar": [tmp_path]}.get(case, [jar])
    types = [] if case == "no-types" else ["a.B"]
    assert public_signatures(str(home), jars, types) == ""


def test_non_zero_exit_with_output_keeps_the_output(tmp_path):
    home = _fake_jdk(tmp_path, 'echo "public class a.B {"\necho "}"\nexit 1\n')
    assert public_signatures(str(home), [_jar(tmp_path)], ["a.B", "a.Missing"]) == "public class a.B {\n}"


def test_sleeping_javap_is_killed_with_its_children(tmp_path):
    pids = tmp_path / "pids"
    home = _fake_jdk(tmp_path, f'sleep 60 &\necho "$$ $!" > "{pids}"\nwait\n')
    t0 = time.monotonic()
    assert public_signatures(str(home), [_jar(tmp_path)], ["a.B"], timeout_s=1.0) == ""
    assert time.monotonic() - t0 < 10
    for pid in map(int, pids.read_text().split()):
        assert _gone(pid), f"process {pid} still running"


def test_fifty_megabytes_of_output_is_capped(tmp_path):
    pids = tmp_path / "pids"
    home = _fake_jdk(tmp_path, f'echo "$$" > "{pids}"\nyes "public void method();" | head -c 52428800\n')
    t0 = time.monotonic()
    out = public_signatures(str(home), [_jar(tmp_path)], ["a.B"], timeout_s=20.0, max_chars=12000)
    assert time.monotonic() - t0 < 10
    assert 0 < len(out) <= 12000
    assert out.endswith("(truncated)")
    assert _gone(int(pids.read_text().split()[0]))


def _real_jdk() -> str:
    try:
        cp = subprocess.run(["/usr/libexec/java_home", "-v", "21"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return ""
    home = cp.stdout.strip()
    ok = cp.returncode == 0 and home and all((Path(home) / "bin" / t).is_file() for t in ("javac", "jar", "javap"))
    return home if ok else ""


def test_real_javap_reads_a_jar_built_here(tmp_path):
    home = _real_jdk()
    if not home:
        pytest.skip("no JDK 21 found by /usr/libexec/java_home")
    src = tmp_path / "src" / "com" / "example" / "fw"
    src.mkdir(parents=True)
    (src / "Base.java").write_text(
        "package com.example.fw;\n"
        "public abstract class Base {\n"
        "    public abstract String execute(String key);\n"
        "    protected void hidden() {}\n"
        "    public static int VERSION() { return 1; }\n"
        "}\n", encoding="utf-8")
    classes = tmp_path / "classes"
    bin_ = Path(home) / "bin"
    subprocess.run([str(bin_ / "javac"), "-d", str(classes), str(src / "Base.java")], check=True, timeout=120,
                   capture_output=True)
    jar = tmp_path / "example-fw-core.jar"
    subprocess.run([str(bin_ / "jar"), "cf", str(jar), "-C", str(classes), "."], check=True, timeout=120,
                   capture_output=True)
    out = public_signatures(home, [jar], ["com.example.fw.Base"], timeout_s=60.0)
    assert "public abstract class com.example.fw.Base" in out
    assert "public abstract java.lang.String execute(java.lang.String);" in out
    assert "hidden" not in out
    assert "Compiled from" not in out
