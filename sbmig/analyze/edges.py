"""system scope jar, 다른 JVM 언어, 낮은 Java 버전, 소스 인코딩처럼 분석 단계에서 주의할 점을 찾는 모듈.
실행을 막지 않는다. ``profile.warnings``와 ``LibraryUsage``에만 남긴다.

Called by ``analyze_project``; the report, the structure review and the fix prompt read the findings, and the
restructure uses :func:`resolve_system_path`. :func:`system_dependencies` / :func:`system_dep_findings` advise
moving system-scope jars to the in-house Nexus; :func:`language_findings` finds Kotlin, Groovy and Scala
sources and source-generating plugins; :func:`java_level_findings` does not reject a Java 1.7 or lower project
but leaves it to ``UpgradeToJava21`` and the fix loop; :func:`encoding_findings` finds sources saved as cp949
or euc-kr without a ``sourceEncoding`` declaration. Files are only read; an unreadable file never raises.

Background: docs/ERROR-HANDLING.md E7, S3–S6, X6.
"""
from __future__ import annotations

import posixpath
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

from sbmig.core.models import LibraryUsage, PomInfo

from . import jdk_tools_jar
from .pom_parser import (
    WorkspaceView,
    _child,
    _children,
    _text,
    interpolate,
    is_skipped_path,
    pom_dir,
    read_pom_text,
    xml_without_declaration,
)

CODEGEN_PLUGINS = ("protobuf-maven-plugin", "jaxb2-maven-plugin", "openapi-generator-maven-plugin",
                   "maven-jaxb2-plugin", "querydsl-maven-plugin",
                   # WSDL에서 Java 코드를 만드는 SOAP 클라이언트 생성기
                   "cxf-codegen-plugin", "jaxws-maven-plugin")
# 플러그인별 안내 문구. "groupId:artifactId"가 키이고 경고 끝에 붙는다
# The cxf text names "handler jakarta-library-floor", which no longer exists.
# Versions checked on Maven Central.
CODEGEN_HINTS = {
    "org.apache.cxf:cxf-codegen-plugin": (
        "CXF 3.x generates javax.xml.ws / javax.jws code; 4.x generates jakarta.* — keep cxf-codegen-plugin on the same "
        "4.x line as the org.apache.cxf runtime (handler jakarta-library-floor raises both to 4.2.4, "
        "knowledge/libraries/jakarta_libraries.yml)"),
    "org.codehaus.mojo:jaxws-maven-plugin": (
        "org.codehaus.mojo:jaxws-maven-plugin (last 2.6) runs JAX-WS 2.x wsimport and generates javax.xml.ws code that "
        "no longer compiles after the jakarta migration — move to com.sun.xml.ws:jaxws-maven-plugin 4.0.5 (jakarta "
        "wsimport; wsdlDirectory / wsdlFiles / packageName / sourceDestDir keep their names) plus the "
        "com.sun.xml.ws:jaxws-rt runtime, or regenerate with cxf-codegen-plugin 4.x"),
    "com.sun.xml.ws:jaxws-maven-plugin": (
        "com.sun.xml.ws:jaxws-maven-plugin below 3.0 generates javax.xml.ws code; 4.0.x (latest 4.0.5) generates "
        "jakarta.xml.ws code"),
}
LANGUAGES = (("kotlin", "*.kt", "Kotlin"), ("groovy", "*.groovy", "Groovy"), ("scala", "*.scala", "Scala"))
LANGUAGE_PLUGINS = {"kotlin": ("kotlin-maven-plugin",), "groovy": ("gmavenplus-plugin", "gmaven-plugin"),
                    "scala": ("scala-maven-plugin", "maven-scala-plugin")}
# 이 순서로 엄격하게 디코딩해 본다. ASCII만 있으면 utf-8이다. 그다음은 한국 레거시 코드에 많은 cp949다
ENCODING_CANDIDATES = ("utf-8", "cp949", "euc-kr")
_BASEDIR_RE = re.compile(r"\$\{(?:project\.)?basedir\}")
# 최상위 pom 디렉토리. sbmig는 항상 프로젝트 루트에서 mvn을 실행하므로 프로젝트 루트와 같다
# Ant용 pom을 만들 때 system jar 경로에 쓴다
_TOPDIR_RE = re.compile(r"\$\{maven\.multiModuleProjectDirectory\}")


# ---------------------------------------------------------------------------
# system scope 의존성
# ---------------------------------------------------------------------------
@dataclass
class SystemDep:
    """``<scope>system</scope>`` 의존성 하나를 담는 클래스.
    선언한 pom, 좌표, 원래 ``<systemPath>``, 해석한 경로, 프로젝트 안에 있는지, 파일이 있는지를 담는다."""
    pom: str                    # 선언한 pom의 상대 경로
    group_id: str
    artifact_id: str
    version: Optional[str]
    system_path: str            # pom에 쓰인 그대로의 <systemPath>
    resolved: Optional[str]     # 프로젝트 기준 상대 경로나 절대 경로. 해석하지 못하면 None
    inside: bool                # 해석한 경로가 프로젝트 안이면 True
    exists: bool

    @property
    def key(self) -> str:
        """``groupId:artifactId`` 형식의 좌표 키를 반환한다."""
        return f"{self.group_id}:{self.artifact_id}"


def resolve_system_path(raw: str, declaring_dir: str, props: Optional[dict[str, str]] = None,
                        root: Optional[Path] = None) -> tuple[Optional[str], bool]:
    """``declaring_dir``의 pom이 선언한 ``<systemPath>``를 해석해 (경로, 프로젝트 안에 있는지)를 반환한다.
    프로젝트 안이면 상대 경로를, 밖이면 절대 경로를 반환한다. 속성을 치환하지 못하면 (None, False)를 반환한다.
    ``${basedir}``와 ``${project.basedir}``는 프로젝트 루트가 아니라 선언한 pom의 디렉토리다.
    ``${maven.multiModuleProjectDirectory}``는 프로젝트 루트다."""
    value = (raw or "").strip()
    rel_base = declaring_dir or "."
    # interpolate가 basedir를 루트 같은 엉뚱한 값으로 바꾸지 않도록 먼저 표식으로 바꿔 둔다
    value = _BASEDIR_RE.sub(lambda _m: "\0BASEDIR\0", value)
    value = _TOPDIR_RE.sub(lambda _m: "\0TOPDIR\0", value)
    value = interpolate(value, dict(props or {})) or ""
    if "${" in value or not value:
        return None, False
    if value.startswith("\0TOPDIR\0"):
        rest = value[len("\0TOPDIR\0"):].lstrip("/\\").replace("\0BASEDIR\0", rel_base)
        p = posixpath.normpath(rest.replace("\\", "/")) if rest else "."
    elif value.startswith("\0BASEDIR\0"):
        rest = value[len("\0BASEDIR\0"):].lstrip("/\\")
        p = posixpath.normpath(posixpath.join(rel_base, rest.replace("\\", "/")))
    else:
        value = value.replace("\0BASEDIR\0", rel_base)
        if value.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", value):
            if root is not None:
                try:
                    return Path(value).resolve().relative_to(Path(root).resolve()).as_posix(), True
                except (ValueError, OSError):
                    pass
            return value, False
        p = posixpath.normpath(posixpath.join(rel_base, value.replace("\\", "/")))
    if p == ".." or p.startswith("../"):
        return p, False
    return p, True


def _dep_elements(root: ET.Element) -> Iterable[ET.Element]:
    """pom의 모든 ``<dependency>`` 요소를 반환한다. dependencies, dependencyManagement, profile 안의 것을 포함한다."""
    yield from _children(_child(root, "dependencies"), "dependency")
    dm = _child(root, "dependencyManagement")
    yield from _children(_child(dm, "dependencies"), "dependency")
    for prof in _children(_child(root, "profiles"), "profile"):
        yield from _children(_child(prof, "dependencies"), "dependency")


def system_dependencies(ws: WorkspaceView, poms: list[PomInfo]) -> list[SystemDep]:
    """모든 pom의 system scope 의존성을 찾아 경로를 해석하고 파일이 있는지 확인한다.
    속성은 프로젝트 안의 부모 체인에서 모은다. 읽을 수 없는 pom은 건너뛴다."""
    root = Path(ws.root)
    out: list[SystemDep] = []
    for p in poms:
        # pom_parser와 같은 방식으로 읽는다
        # EUC-KR, MS949 인코딩 선언을 떼지 않으면 expat의 ValueError로 분석 전체가 실패한다
        try:
            tree = ET.fromstring(xml_without_declaration(read_pom_text(ws, p.path)).encode("utf-8"))
        except (ET.ParseError, OSError, ValueError, LookupError):
            continue
        props: dict[str, str] = {}
        chain: list[PomInfo] = []
        cur: Optional[PomInfo] = p
        while cur is not None and cur not in chain:   # 프로젝트 안의 부모 체인. artifactId로만 대략 찾는다
            chain.append(cur)
            nxt = None
            if cur.parent_in_repo and cur.parent is not None:
                nxt = next((q for q in poms if q.artifact_id == cur.parent.artifact_id and q is not cur), None)
            cur = nxt
        for q in reversed(chain):
            props.update(q.properties)
        props.setdefault("project.version", p.version or "")
        for el in _dep_elements(tree):
            scope = (_text(el, "scope") or "").strip()
            sp = _text(el, "systemPath")
            if scope != "system" and not sp:
                continue
            resolved, inside = resolve_system_path(sp or "", pom_dir(p.path), props, root)
            exists = False
            if resolved is not None:
                exists = (root / resolved).is_file() if inside else Path(resolved).is_file()
            out.append(SystemDep(pom=p.path, group_id=interpolate(_text(el, "groupId"), props) or "",
                                 artifact_id=interpolate(_text(el, "artifactId"), props) or "",
                                 version=interpolate(_text(el, "version"), props), system_path=sp or "",
                                 resolved=resolved, inside=inside, exists=exists))
    return out


def system_dep_findings(deps: list[SystemDep], cfg: Any = None) -> tuple[list[str], Optional[LibraryUsage]]:
    """system scope 의존성마다 사내 Nexus에 올려 일반 의존성으로 바꾸라는 경고를 한 줄씩 만든다.
    JDK의 tools.jar는 올릴 jar가 아니므로 뺀다(``cfg``의 ``intake.drop_jdk_tools_jar``가 켜져 있을 때).
    경고와 ``system-scope-jars`` LibraryUsage를 함께 반환한다. 의존성이 없으면 ([], None)을 반환한다."""
    if jdk_tools_jar.enabled(cfg):
        coords = jdk_tools_jar.coordinates(cfg)
        deps = [d for d in deps if d.inside or not jdk_tools_jar.form_of(d.key, "system", d.resolved or d.system_path, coords)]
    warnings: list[str] = []
    evidence: list[str] = []
    for d in deps:
        if not d.system_path:
            where = "no <systemPath>"
        elif d.resolved is None:
            where = f"systemPath {d.system_path} (unresolvable property)"
        else:
            state = "exists" if d.exists else "MISSING"
            loc = "in project" if d.inside else "outside the project"
            where = f"systemPath {d.system_path} → {d.resolved} ({state}, {loc})"
        warnings.append(f"system-scoped dependency {d.key} in {d.pom}: {where}; it should be installed into the "
                        "company repository (Nexus) and declared as a normal dependency")
        evidence.append(f"pom:{d.key}" + (f":{d.version}" if d.version else ""))
        if d.resolved:
            evidence.append(f"file:{d.resolved}" + ("" if d.exists else " (missing)"))
    if not deps:
        return [], None
    return warnings, LibraryUsage(name="system-scope-jars", evidence=evidence)


# ---------------------------------------------------------------------------
# 다른 JVM 언어와 소스 생성기
# ---------------------------------------------------------------------------
def _files(ws: WorkspaceView, pattern: str) -> list[str]:
    """``pattern``에 맞는 파일의 posix 경로 목록을 반환한다. 빌드 출력 등은 뺀다. 실패하면 빈 목록을 반환한다."""
    try:
        return [f.replace("\\", "/") for f in ws.glob(pattern) if not is_skipped_path(f.replace("\\", "/"))]
    except Exception:  # pragma: no cover - 검색 실패는 파일이 없는 것으로 본다
        return []


def language_findings(ws: WorkspaceView, poms: list[PomInfo]) -> tuple[list[str], list[LibraryUsage]]:
    """Java가 아닌 JVM 언어와 소스 생성 플러그인을 찾아 경고와 LibraryUsage로 남긴다.
    sbmig는 Java 코드만 고친다.
    생성 코드는 생성기가 jakarta, Java 21용으로 만들어야 한다. 그래서 플러그인 버전은 사람이 확인해야 한다."""
    warnings: list[str] = []
    libs: list[LibraryUsage] = []
    plugin_ids = {pl.artifact_id: p.path for p in poms for pl in p.plugins}
    for name, pattern, label in LANGUAGES:
        files = _files(ws, pattern)
        plugins = [a for a in LANGUAGE_PLUGINS[name] if a in plugin_ids]
        if not files and not plugins:
            continue
        ev = [f"file:{pattern}({len(files)})"] if files else []
        ev += [f"plugin:{a}" for a in plugins]
        sample = ", ".join(files[:3])
        warnings.append(f"{len(files)} {label} file(s) present" + (f" ({sample})" if sample else "")
                        + (f", plugin {', '.join(plugins)}" if plugins else "")
                        + ": not migrated by sbmig (OpenRewrite Java recipes and the LLM fixer only handle Java); "
                          "compile errors there are reported as blocked (unsupported_source)")
        libs.append(LibraryUsage(name=name, evidence=ev))
    for aid in CODEGEN_PLUGINS:
        hits = sorted({p.path for p in poms for pl in p.plugins if pl.artifact_id == aid})
        if not hits:
            continue
        ver = next((pl.version for p in poms for pl in p.plugins if pl.artifact_id == aid and pl.version), None)
        groups = sorted({pl.group_id or "" for p in poms for pl in p.plugins if pl.artifact_id == aid})
        hint = next((CODEGEN_HINTS[f"{g}:{aid}"] for g in groups if f"{g}:{aid}" in CODEGEN_HINTS), None)
        warnings.append(f"source generator plugin {aid}{':' + ver if ver else ''} in {', '.join(hits)}: generated "
                        "sources are not rewritten (the generator itself must emit jakarta/Java 21 compatible code; "
                        "check the plugin version and its jakarta options)" + (f" — {hint}" if hint else ""))
        libs.append(LibraryUsage(name=f"codegen:{aid}", version=ver, evidence=[f"pom:{h}" for h in hits]
                                 + [f"plugin:{g}:{aid}" for g in groups if g]))
    return warnings, libs


# ---------------------------------------------------------------------------
# Java 버전
# ---------------------------------------------------------------------------
def normalize_java_version(v: Optional[str]) -> Optional[str]:
    """Java 버전 표기를 통일한다. 7 이하는 1.x 표기로 바꾸고 그 밖의 값은 그대로 둔다.
    ``1.7``, ``7``, ``1.7.0``은 모두 ``1.7``이 된다."""
    if not v:
        return v
    m = re.fullmatch(r"\s*(?:1\.)?([0-9]+)(?:\.[0-9]+)*\s*", v)
    if not m:
        return v
    major = int(m.group(1))
    if major <= 7 and (v.strip().startswith("1.") or major >= 5):
        return f"1.{major}"
    return v


def legacy_java_level(v: Optional[str]) -> bool:
    """JDK 21이 컴파일하지 못하는 소스 수준(1.1부터 1.7까지)이면 True를 반환한다."""
    n = normalize_java_version(v)
    return n in ("1.1", "1.2", "1.3", "1.4", "1.5", "1.6", "1.7")


def java_level_findings(poms: list[PomInfo]) -> list[str]:
    """Java 1.7 이하를 선언한 pom마다 경고를 한 줄씩 만든다.
    실행은 거부하지 않는다. ``UpgradeToJava21``과 수정 루프가 컴파일 오류를 고친다."""
    out: list[str] = []
    for p in poms:
        if legacy_java_level(p.java_version):
            out.append(f"{p.path}: Java source/target level {p.java_version} cannot be compiled by JDK 21 (minimum 8); "
                       "UpgradeToJava21 sets release 21 and adds the JAXB / JAX-WS / common-annotations jars; removed "
                       "JDK APIs (sun.misc, sun.security, com.sun.image, javax.activation) are reported by the "
                       "jdk-removed-apis advisory and ported by the build-fix loop (`_` / `enum` identifiers are "
                       "compile errors fixed there too)")
    return out


# ---------------------------------------------------------------------------
# 소스 인코딩
# ---------------------------------------------------------------------------
def detect_encoding(data: bytes, candidates: Iterable[str] = ENCODING_CANDIDATES) -> Optional[str]:
    """후보 인코딩으로 순서대로 엄격하게 디코딩해 처음 성공한 인코딩을 반환한다.
    BOM이 있으면 ``utf-8-sig``를 반환한다. 모두 실패하면 None을 반환한다."""
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    for enc in candidates:
        try:
            data.decode(enc)
            return enc
        except (UnicodeDecodeError, LookupError):
            continue
    return None


def declared_source_encoding(poms: list[PomInfo]) -> Optional[str]:
    """pom이 선언한 소스 인코딩을 반환한다. 선언이 없으면 None을 반환한다.
    ``project.build.sourceEncoding``을 먼저 보고, 없으면 maven-compiler-plugin의 ``<encoding>``을 본다."""
    for p in poms:
        v = p.properties.get("project.build.sourceEncoding")
        if v:
            return v
        for pl in p.plugins:
            if pl.artifact_id == "maven-compiler-plugin":
                enc = pl.configuration.get("encoding")
                if isinstance(enc, str) and enc:
                    return enc
    return None


def encoding_findings(ws: WorkspaceView, poms: list[PomInfo],
                      java_files: Optional[list[str]] = None) -> tuple[list[str], Optional[LibraryUsage]]:
    """``sourceEncoding`` 선언 없이 UTF-8이 아닌 자바 소스가 있으면 경고와 ``legacy-encoding`` LibraryUsage를 남긴다.
    JDK 21은 기본 인코딩이 UTF-8이라 cp949 소스의 한글이 빌드 오류 없이 깨진 채 컴파일된다.

    The warning text names `convert-utf8`, a handler that no longer exists."""
    # 인코딩 선언이 있으면 파일을 열어 보지 않는다. javac가 그 인코딩으로 읽는다
    if declared_source_encoding(poms):
        return [], None
    root = Path(ws.root)
    files = java_files if java_files is not None else _files(ws, "*.java")
    bad: list[tuple[str, Optional[str]]] = []
    for rel in files:
        try:
            data = (root / rel).read_bytes()
        except OSError:
            continue
        enc = detect_encoding(data)
        if enc not in ("utf-8", "utf-8-sig"):
            bad.append((rel, enc))
    if not bad:
        return [], None
    encs = sorted({e or "unknown" for _, e in bad})
    sample = ", ".join(f for f, _ in bad[:3])
    w = (f"sources are not UTF-8 (sample: {sample}; detected {', '.join(encs)}; {len(bad)} file(s)): set "
         "project.build.sourceEncoding or enable convert-utf8")
    return [w], LibraryUsage(name="legacy-encoding", evidence=encs)


__all__ = ["CODEGEN_HINTS", "CODEGEN_PLUGINS", "SystemDep", "declared_source_encoding", "detect_encoding", "encoding_findings",
           "java_level_findings", "language_findings", "legacy_java_level", "normalize_java_version",
           "resolve_system_path", "system_dep_findings", "system_dependencies"]
