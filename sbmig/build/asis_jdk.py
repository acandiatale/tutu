"""올린 그대로의 프로젝트를 빌드할 때만 쓰는 JDK(``build.asis_java_home``)를 점검하고 쓸지 정하는 모듈.
이 JDK는 이관의 원래 빌드와 증명 빌드, 그리고 취약점 조치만 하는 실행의 빌드에 쓴다.

Contract: docs/INTERFACES.md "v2.1z-dc" (the migration's builds of the project as uploaded) and "v2.1z-df" (every
Maven call of a remediation-only run, `sbmig.remediations.jdk`). `check(cfg, run_mvn=...)` is the preflight: the folder exists, holds
`bin/javac`, its major is read from its `release` file (else from `mvn -v`, else from `bin/java -version`), and Maven starts on it (`mvn -v`
with that `JAVA_HOME`); any failure is a `Problem` sentence, never an exception, and the run then behaves as
with the setting null. `project_level(profile, effective_props)` is the project's Java level: the highest of
the levels the analysis recorded per as-is pom (`PomInfo.java_version`: the compiler plugin's release /
source / target, `maven.compiler.*`, `java.version`, inherited inside the tree) and the same keys of the
intake's as-is effective properties (they carry a parent outside the tree, e.g. Spring Boot's
`java.version`); None = no level declared. `wanted(level, major)`: no level or a level at or below the JDK's
major. Nothing here starts a build of the project.
"""
from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("sbmig.build.asis_jdk")

SETTING = "build.asis_java_home"
# 프로젝트의 Java 수준을 읽는 effective 속성 이름
LEVEL_KEYS = ("maven.compiler.release", "maven.compiler.source", "maven.compiler.target", "java.version")
_RELEASE_RE = re.compile(r'^JAVA_VERSION\s*=\s*"?(?P<v>[0-9][0-9._+-]*)"?\s*$', re.MULTILINE)
_MVN_JAVA_RE = re.compile(r"(?i)java version:?\s*\"?(?P<v>[0-9][0-9._+-]*)")


@dataclass(frozen=True)
class AsisJdk:
    """쓸 수 있는 JDK 하나를 담는 클래스. 설치 폴더(절대 경로)와 메이저 버전이다."""
    home: str
    major: int


@dataclass(frozen=True)
class Problem:
    """설정한 JDK를 쓸 수 없는 이유 한 줄을 담는 클래스."""
    why: str


def major_of(version: Optional[str]) -> Optional[int]:
    """Java 버전 표기를 메이저 숫자로 바꾼다. ``1.8.0_362``와 ``8``은 8, ``1.6``은 6, ``21.0.1``은 21이다.
    읽지 못하면 None을 반환한다."""
    if not version:
        return None
    parts = re.split(r"[._+-]", str(version).strip())
    try:
        if parts[0] == "1" and len(parts) > 1:
            return int(parts[1])
        return int(parts[0])
    except ValueError:
        return None


def _home(value: Any) -> Optional[str]:
    """설정에 쓴 JDK 경로를 정리한다. 비어 있거나 문자열 ``null``이면 설정하지 않은 것으로 보고 None을 반환한다."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() == "null":
        return None
    return text


def configured(cfg: Any) -> Optional[str]:
    """설정 값을 반환한다. 비어 있거나 null이면 None이다."""
    return _home(getattr(getattr(cfg, "build", None), "asis_java_home", None))


def release_major(home: Path) -> Optional[int]:
    """JDK 폴더의 ``release`` 파일에서 메이저 버전을 읽는다. 없거나 읽지 못하면 None을 반환한다."""
    try:
        text = (home / "release").read_text(encoding="utf-8", errors="replace")[:8192]
    except OSError:
        return None
    m = _RELEASE_RE.search(text)
    return major_of(m.group("v")) if m else None


def java_version_major(home: Path) -> Optional[int]:
    """JDK 폴더의 ``bin/java -version``으로 메이저 버전을 읽는다. 실행하지 못하거나 읽지 못하면 None을 반환한다.
    ``release`` 파일이 없는 JDK(macOS용 일부 배포본)에 쓴다."""
    import subprocess
    java = home / "bin" / ("java.exe" if os.name == "nt" else "java")
    if not java.is_file():
        return None
    try:
        cp = subprocess.run([str(java), "-version"], capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                            encoding="utf-8", errors="replace", check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r'version "(?P<v>[0-9][0-9._+-]*)"', (cp.stderr or "") + (cp.stdout or ""))
    return major_of(m.group("v")) if m else None


def with_java_home(cfg: Any, home: str) -> Any:
    """``build.java_home``만 ``home``으로 바꾼 설정 복사본을 반환한다. 원래 설정은 바꾸지 않는다.

    A config object without `model_copy` (a test namespace) is copied shallowly with the new `build`."""
    build = cfg.build.model_copy(update={"java_home": home})
    if hasattr(cfg, "model_copy"):
        return cfg.model_copy(update={"build": build})
    import copy
    out = copy.copy(cfg)
    out.build = build
    return out


def check(cfg: Any, *, run_mvn: Optional[Callable[[Any], tuple[bool, str]]] = None) -> AsisJdk | Problem | None:
    """사전 점검으로 설정한 JDK를 쓸 수 있는지 본다. 설정이 없으면 None을 반환한다.
    - 폴더가 없거나 ``bin/javac``가 없으면 Problem을 반환한다
    - 메이저 버전은 ``release`` 파일에서 읽고, 없으면 ``mvn -v``의 Java 버전에서 읽는다
    - ``run_mvn``이 있으면 그 JDK로 ``mvn -v``를 실행해 Maven이 시작되는지 본다
    예외를 던지지 않는다.

    `run_mvn(cfg_copy) -> (ok, text)` is `sbmig.build.mvn.maven_available` in production; None (an injected
    build runner in tests) skips the Maven check and then needs the `release` file for the major."""
    value = configured(cfg)
    if value is None:
        return None
    try:
        home = Path(value).expanduser().absolute()
        if home.exists() and not home.is_dir():
            return Problem(f"{home} is a file, not a folder")
        if not home.is_dir():
            return Problem(f"the folder {home} does not exist")
        javac = home / "bin" / ("javac.exe" if os.name == "nt" else "javac")
        if not javac.is_file():
            return Problem(f"{home} holds no bin/javac (a JDK, not a JRE, is needed)")
        major = release_major(home)
        if run_mvn is not None:
            ok, text = run_mvn(with_java_home(cfg, str(home)))
            if not ok:
                detail = " ".join(str(text or "").split())[:200]
                return Problem(f"Maven does not start with JAVA_HOME={home}" + (f" ({detail})" if detail else ""))
            if major is None:
                m = _MVN_JAVA_RE.search(text or "")
                major = major_of(m.group("v")) if m else None
        if major is None:
            major = java_version_major(home)
        if major is None:
            return Problem(f"the Java version of {home} could not be read (no release file, no answer from bin/java)")
        return AsisJdk(home=str(home), major=major)
    except Exception as e:  # noqa: BLE001 - 사전 점검은 실행을 멈추지 않는다
        return Problem(f"the folder could not be checked ({type(e).__name__}: {e})")


def project_level(poms: Iterable[Any], effective_props: Optional[dict[str, Any]] = None) -> Optional[int]:
    """올린 프로젝트의 Java 수준(메이저)을 반환한다. 선언한 값이 없으면 None이다.
    pom마다 분석이 기록한 값과 as-is effective 속성 가운데 가장 높은 값이다."""
    levels: list[int] = []
    for p in poms or []:
        m = major_of(getattr(p, "java_version", None))
        if m is not None:
            levels.append(m)
    for k in LEVEL_KEYS:
        v = (effective_props or {}).get(k)
        if isinstance(v, str) and "${" not in v:
            m = major_of(v)
            if m is not None:
                levels.append(m)
    return max(levels) if levels else None


def wanted(level: Optional[int], major: int) -> bool:
    """올린 프로젝트를 ``build.asis_java_home``의 JDK로 빌드해도 되면 True를 반환한다.
    프로젝트의 Java 수준(``level``)이 그 JDK의 메이저 이하이거나, 선언한 수준이 없으면 된다.
    False면 그 JDK로는 컴파일할 수 없는 프로젝트다. 호출하는 쪽은 원래 쓰던 JDK로 빌드한다."""
    return level is None or level <= major


def label(major: int) -> str:
    """이관 전 프로젝트를 빌드한 로그의 이름을 만든다(``asis-package-jdk8``).
    이름에 JDK 메이저를 넣어서 이관용 JDK로 빌드한 로그(``asis-package``)와 구분한다."""
    return f"asis-package-jdk{major}"
