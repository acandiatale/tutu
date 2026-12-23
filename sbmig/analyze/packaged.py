"""변환 전 빌드의 산출물에 든 파일이 이관한 결과의 산출물에도 들어 있는지 비교하는 모듈.
산출물은 디스크에 풀지 않고 메모리에서 상한까지만 읽는다.

Three parts, all free of Maven (the orchestrator runs the builds):
- ``layout_evidence``: why mode `auto` observes (raw poms as uploaded, plus the hollow-reactor flags).
- ``list_asis`` / ``index_result``: a bounded reader of the main artifacts in each module's ``target/``. Archives
  are read with ``zipfile`` from the file or from memory, never extracted; a size cap per archive and per entry
  (counted on the DECOMPRESSED bytes read, so a zip-bomb header cannot lie), a cap on the number of entries
  (the central directory's records are counted with the cap before ``zipfile`` parses it, so a lying end
  record cannot pass), a total of decompressed bytes per side, nested archives one
  level (an EAR's WAR / jar members, a WAR's or Boot jar's library jars), names with ``..`` or an absolute path
  skipped. Nothing raises out of the public functions: a problem becomes a note or ``ArchiveError``'s text,
  which the caller turns into state `unknown`.
- ``compare``: the found-rules of docs/INTERFACES.md "v2.1z-cv" against the UNION of the result's artifacts.

Kinds: `class`, `resource`, `page`, `descriptor`, `deliverable` (PackagedEntry). Never required, counted in a
note: `META-INF/MANIFEST.MF`, `META-INF/maven/**`, `*.java` on the classpath, third-party jars. A library jar is
the project's own when its `pom.properties` names a reactor module, or when it has none, its bytes are no file of
the project, and one of its classes has a source in the project (a jar an antrun task built from the sources);
else third-party (name only). Many libraries ship no `pom.properties` (Spring's jars), so "no coordinates" alone
says nothing. A jar of resources only that a build task made is therefore counted as third-party.
"""
from __future__ import annotations

import filecmp
import hashlib
import io
import json
import logging
import os
import posixpath
import re
import struct
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sbmig.core.models import PackagedEntry, PackagingCheck
from sbmig.core.workspace import fix_zip_name

from .pom_parser import pom_encoding, xml_without_declaration

log = logging.getLogger("sbmig.analyze.packaged")

FLAG = "packaged-content-missing"

# 비교하지 않은 이유(state skipped의 why)
SKIP_OFF = "off"                        # packaging_check.mode가 off다
SKIP_CONVERT = "convert"                # 프레임워크 전환 방식이라 작업 트리가 생성한 프로젝트다
SKIP_STANDARD = "standard-layout"       # auto 방식에서 표준이 아닌 배치의 근거가 없다
SKIP_BUILD_FAILED = "build-failed"      # 마지막 빌드가 통과하지 않았다
SKIP_NOT_FINISHED = "not-finished"      # 계획 뒤에 멈추거나 중단돼 비교 단계에 닿지 않았다
SKIP_ANT = "ant-intake"                 # pom을 build.xml에서 만들어서 원래 Maven 빌드가 없다
SKIP_WHYS = (SKIP_OFF, SKIP_CONVERT, SKIP_STANDARD, SKIP_BUILD_FAILED, SKIP_NOT_FINISHED, SKIP_ANT)

# 비교할 수 없었던 이유(state unknown의 why)는 아래 머리 문장 하나로 시작한다. 뒤에는 Maven 줄이나 예외가 붙는다
UNKNOWN_ASIS_BUILD = "the as-is build failed: "
UNKNOWN_ASIS_READ = "the as-is artifacts could not be read: "
UNKNOWN_NO_TIME = "the run's time budget left no time for the as-is build"
# 마지막으로 통과한 빌드 뒤에 시험 빌드가 실행돼 target/의 산출물이 최종 트리의 것이 아니다. 뒤에는 빌드 대상 폴더가 붙고 루트면 빈 값이다
UNKNOWN_TRIAL_BUILD = ("the artifacts in target/ come from a trial build that ran after the last passing build, "
                       "so they are not the final tree's: ")
UNKNOWN_RESULT_READ = "the result's artifacts could not be read: "
# 읽지 못해 비교하지 않은 항목이 있고 빠진 것은 없다. 뒤에는 그 항목 수(숫자)가 붙는다
UNKNOWN_PARTIAL = ("some entries were not read within the size or time limits; everything that was read is in the "
                   "result's artifacts: ")
# 원래 빌드의 산출물에 비교할 항목이 하나도 없었다
UNKNOWN_EMPTY = "the as-is build produced nothing to compare"
# 목록을 만든 원래 빌드가 소스를 컴파일하지 못해 클래스는 비교하지 않았다. 뒤에는 JDK 메이저(설정한 JDK도 컴파일하지
# 못했으면 "8, 21"처럼 둘)와 첫 오류가 붙는다
UNKNOWN_CLASSES = "the classes were not compared: the original build did not compile on JDK "
# 컴파일은 했지만 원래 산출물에 그 모듈의 클래스가 없다(예: 따로 붙인 jar). 뒤에는 모듈과 그 문장이 붙는다
UNKNOWN_ELSEWHERE = "the classes of module "
UNKNOWN_HEADS = (UNKNOWN_ASIS_BUILD, UNKNOWN_ASIS_READ, UNKNOWN_NO_TIME, UNKNOWN_TRIAL_BUILD, UNKNOWN_RESULT_READ,
                 UNKNOWN_PARTIAL, UNKNOWN_EMPTY, UNKNOWN_CLASSES, UNKNOWN_ELSEWHERE)
_CLASSES_WHY = re.compile(r"^" + re.escape(UNKNOWN_CLASSES) + r"(?P<jdk>\d+(?:, \d+)?)"
                          r"(?:; first error: (?P<err>.*)|; no class file from module `(?P<m>[^`]*)` "
                          r"\((?P<n>\d+) Java source\(s\)\)(?: \(\+(?P<more>\d+) more module\(s\)\))?)?$", re.S)
_ELSEWHERE_WHY = re.compile(r"^" + re.escape(UNKNOWN_ELSEWHERE) + r"`(?P<m>[^`]*)` were not compared: the original "
                            r"build compiled them, but the artifacts it packaged hold none of them"
                            r"(?: \(\+(?P<more>\d+) more module\(s\)\))?$")


def classes_uncompared(why: str) -> tuple[str, str] | None:
    """기록의 이유가 컴파일하지 못해 클래스를 비교하지 않았다는 문장이면 (JDK 메이저, 로그의 첫 오류)를 반환한다.
    아니면 None이다. 출력 폴더로 본 이유는 ``classes_no_class``가 읽는다."""
    m = _CLASSES_WHY.match(str(why or ""))
    return (m.group("jdk"), (m.group("err") or "").strip()) if m else None


def classes_no_class(why: str) -> dict[str, Any] | None:
    """이유가 출력 폴더에 class 파일이 없다는 문장이면 {jdk, module, sources, more}를 반환한다. 아니면 None이다."""
    m = _CLASSES_WHY.match(str(why or ""))
    if not m or m.group("n") is None:
        return None
    return {"jdk": m.group("jdk"), "module": m.group("m"), "sources": int(m.group("n")),
            "more": int(m.group("more") or 0)}


def classes_elsewhere(why: str) -> dict[str, Any] | None:
    """이유가 컴파일은 했지만 산출물에 클래스가 없다는 문장이면 {module, more}를 반환한다. 아니면 None이다."""
    m = _ELSEWHERE_WHY.match(str(why or ""))
    return {"module": m.group("m"), "more": int(m.group("more") or 0)} if m else None


def unknown_why(head: str, tail: str = "") -> str:
    """비교할 수 없었던 이유 문장을 머리 문장과 뒤 내용으로 만든다. 300자에서 자른다."""
    return (head + tail)[:300]
ASIS_FILE = "asis-artifacts.json"
RESULT_FILE = "result-artifacts.json"     # 결과 산출물과 항목마다 찾은 방법(path, moved, content)
KINDS = ("class", "resource", "page", "descriptor", "deliverable")
ARCHIVE_EXT = (".jar", ".war", ".ear", ".zip")
PACKAGING_EXT = {"war": ".war", "ear": ".ear", "pom": ""}
WEB_PREFIXES = ("META-INF/resources/", "static/", "public/", "resources/")
JSP_EXT = (".jsp", ".jspx", ".jspf", ".tag", ".tagx")
_PRUNE = frozenset({".git", ".svn", ".hg", ".idea", "node_modules", "__pycache__"})
_MAX_WALK = 200_000
WAR_SCAN_MAX = 8                          # packaging이 war가 아닌 모듈 하나에서 읽는 WAR 수의 상한
_DESCRIPTOR_MAX = 32                      # WAR 하나에서 여는 pom.properties 수의 상한
_DESCRIPTOR_BYTES = 64 * 1024             # 이보다 큰 pom.properties는 읽지 않는다
_POM_PROPERTIES = re.compile(r"^META-INF/maven/([^/]+)/([^/]+)/pom\.properties$")
_WAR_NAMED_MAX = 20                       # 상한을 넘어 읽지 않은 WAR 가운데 메모에 이름을 적는 수
_CHUNK = 64 * 1024
_EOCD = b"PK\x05\x06"


@dataclass
class Caps:
    """산출물을 읽을 때 지키는 상한을 담는 클래스."""
    archive_bytes: int = 512 * 1024 * 1024
    entry_bytes: int = 64 * 1024 * 1024
    entries: int = 100_000
    ratio: int = 200                       # 압축 해제 크기 / 압축 크기가 이보다 크면 내용을 읽지 않는다
    total_read_bytes: int = 4096 * 1024 * 1024   # 한쪽(변환 전 또는 결과)에서 풀어 읽는 바이트의 합 상한
    deadline: float | None = None          # time.monotonic() 기준 읽기 마감 시각. 없으면 시간 제한이 없다
    spent: int = 0                         # 지금까지 풀어 읽은 바이트

    @classmethod
    def from_config(cls, cfg: Any, deadline: float | None = None) -> Caps:
        """``packaging_check`` 설정에서 상한을 만든다. 설정이 없으면 기본값을 쓴다.
        한쪽을 읽을 때마다 새로 만든다. 읽은 양을 이 객체에 센다."""
        pc = getattr(cfg, "packaging_check", None)
        if pc is None:
            return cls(deadline=deadline)
        return cls(archive_bytes=int(pc.max_archive_mb) * 1024 * 1024, entry_bytes=int(pc.max_entry_mb) * 1024 * 1024,
                   entries=int(pc.max_entries),
                   total_read_bytes=int(getattr(pc, "max_total_read_mb", 4096) or 4096) * 1024 * 1024,
                   deadline=deadline)

    def exhausted(self) -> str:
        """더 읽으면 안 되는 이유를 반환한다. 읽은 양이나 시간이 상한에 이른 경우다.
        빈 문자열이면 아직 읽어도 된다. 항목을 읽기 전에 매번 확인하고, 이유가 있으면 그 항목을 읽지 않는다."""
        if self.spent >= self.total_read_bytes:
            return "the read budget"
        if self.deadline is not None and time.monotonic() >= self.deadline:
            return "the time limit"
        return ""


class ArchiveError(Exception):
    """산출물을 상한 안에서 읽지 못했을 때 던지는 예외 클래스."""


# ------------------------------------------------------------------ 근거(auto 방식)
def _local(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _kids(el: Any, name: str) -> list[Any]:
    return [c for c in (list(el) if el is not None else []) if _local(c.tag) == name]


def _kid(el: Any, name: str) -> Any:
    k = _kids(el, name)
    return k[0] if k else None


def _txt(el: Any) -> str:
    return (el.text or "").strip() if el is not None else ""


def _norm_dir(value: str) -> str:
    """pom에 쓰인 폴더를 비교하기 쉬운 모양으로 바꾼다. 앞의 ``${project.basedir}/``와 ``./``, 끝의 슬래시를 뗀다."""
    v = value.strip().replace("\\", "/")
    for pre in ("${project.basedir}/", "${basedir}/", "${pom.basedir}/", "./"):
        v = v.removeprefix(pre)
    return v.rstrip("/")


def _read_pom_root(path: Path) -> Any:
    """pom 파일을 파싱해 최상위 요소를 반환한다. 인코딩은 파일을 보고 정한다.
    읽지 못하거나 XML이 깨졌거나 8MB를 넘으면 예외를 던진다."""
    data = path.read_bytes()
    if len(data) > 8 * 1024 * 1024:
        raise ValueError("pom too large")
    text = data.decode(pom_encoding(data), errors="replace")
    return ET.fromstring(xml_without_declaration(text).encode("utf-8"))


def _builds(root: Any) -> list[Any]:
    """pom 본문과 모든 프로필의 ``<build>`` 요소를 반환한다."""
    out = [_kid(root, "build")]
    for prof in _kids(_kid(root, "profiles"), "profile"):
        out.append(_kid(prof, "build"))
    return [b for b in out if b is not None]


def _module_lists(root: Any) -> list[Any]:
    """pom 본문과 모든 프로필의 ``<modules>`` 요소를 반환한다."""
    out = [_kid(root, "modules")]
    for prof in _kids(_kid(root, "profiles"), "profile"):
        out.append(_kid(prof, "modules"))
    return [m for m in out if m is not None]


def pom_evidence(rel: str, root: Any) -> list[str]:
    """pom 하나에서 재구성이 표준대로 옮기지 못하는 배치의 근거를 찾아 문장 목록으로 반환한다.
    소스 폴더를 따로 지정했거나 war 플러그인이 다른 폴더를 복사하는 경우 같은 것이다.
    산출물 비교가 auto 방식이면 이런 근거가 있을 때 변환 전 산출물과 결과 산출물을 비교해 빠진 파일을 찾는다.

    Evidence: `<sourceDirectory>` other than `src/main/java`, a `<resource>` directory other than
    `src/main/resources`, maven-war-plugin `warSourceDirectory` (other than `src/main/webapp`) / `webResources` /
    `webXml`, maven-antrun-plugin, build-helper-maven-plugin, a compiler `compileSourceRoots`, a `<module>`
    leaving the pom's folder. Profiles are read too."""
    out: list[str] = []
    base = posixpath.dirname(rel)

    def add(s: str) -> None:
        line = f"{rel}: {s}"
        if line not in out:
            out.append(line)
    for b in _builds(root):
        sd = _txt(_kid(b, "sourceDirectory"))
        if sd and _norm_dir(sd) != "src/main/java":
            add(f"<sourceDirectory> {sd}")
        for res in _kids(_kid(b, "resources"), "resource"):
            d = _txt(_kid(res, "directory"))
            if d and _norm_dir(d) != "src/main/resources":
                add(f"<resource> directory {d}")
        plugins = _kids(_kid(b, "plugins"), "plugin") + _kids(_kid(_kid(b, "pluginManagement"), "plugins"), "plugin")
        for p in plugins:
            aid = _txt(_kid(p, "artifactId"))
            confs = [_kid(p, "configuration")] + [_kid(e, "configuration")
                                                   for e in _kids(_kid(p, "executions"), "execution")]
            confs = [c for c in confs if c is not None]
            if aid == "maven-war-plugin":
                for c in confs:
                    ws = _txt(_kid(c, "warSourceDirectory"))
                    if ws and _norm_dir(ws) != "src/main/webapp":
                        add(f"maven-war-plugin warSourceDirectory {ws}")
                    if _kid(c, "webResources") is not None:
                        add("maven-war-plugin webResources")
                    if _txt(_kid(c, "webXml")):
                        add(f"maven-war-plugin webXml {_txt(_kid(c, 'webXml'))}")
            elif aid == "maven-antrun-plugin":
                add("maven-antrun-plugin")
            elif aid == "build-helper-maven-plugin":
                add("build-helper-maven-plugin")
            elif aid == "maven-compiler-plugin" and any(_kid(c, "compileSourceRoots") is not None for c in confs):
                add("maven-compiler-plugin compileSourceRoots")
    for mods in _module_lists(root):
        for m in _kids(mods, "module"):
            name = _txt(m)
            if not name:
                continue
            target = posixpath.normpath(posixpath.join(base or ".", name.replace("\\", "/")))
            inside = posixpath.normpath(base or ".")
            if target.startswith("../") or target == ".." or (
                    inside != "." and not (target == inside or target.startswith(inside + "/"))):
                add(f"<module> {name} leaves its folder")
    return out


def layout_evidence(root: Path, pom_paths: Iterable[str], flags: Iterable[str] = ()) -> list[str]:
    """올린 pom들과 분석 플래그에서 auto 방식이 비교를 하게 만드는 근거를 모아 반환한다. 근거가 없으면 빈 목록이다.
    읽지 못한 pom은 건너뛴다. 예외를 던지지 않는다.

    `flags`: `hollow-reactor` / `sources-outside-reactor` are evidence on their own (the caller ran the detector).
    A pom whose profile `<modules>` the run set aside (v2.1z-em, `sbmig.analyze.profile_modules`) is read with
    them put back in memory: the evidence is that of the poms as uploaded. The file is not changed."""
    from .profile_modules import holds_marker, put_back
    out: list[str] = []
    for rel in sorted(pom_paths):
        try:
            data = (Path(root) / rel).read_bytes()
            if len(data) > 8 * 1024 * 1024:
                raise ValueError("pom too large")
            enc = pom_encoding(data)
            text = data.decode(enc, errors="replace")
            if holds_marker(text):
                text = put_back(text, enc)[0]       # 실행 중에 치워 둔 프로필 모듈 목록은 올린 그대로 읽는다
            out += pom_evidence(rel, ET.fromstring(xml_without_declaration(text).encode("utf-8")))
        except Exception as e:  # noqa: BLE001 - 읽지 못한 pom은 근거가 아니다
            log.debug("packaging evidence: %s not read: %s", rel, e)
    for f in flags:
        if f in ("hollow-reactor", "sources-outside-reactor") and f not in out:
            out.append(f)
    return out


# ------------------------------------------------------------------ 복사본의 플러그인 버전 고정 풀기
MAVEN_PLUGIN_GROUP = "org.apache.maven.plugins"
# Maven 기본 생명주기에 묶인 플러그인. 버전을 지우면 Maven이 자기 기본 버전을 쓴다
DEFAULT_LIFECYCLE_PLUGINS = ("maven-war-plugin", "maven-ear-plugin", "maven-ejb-plugin", "maven-rar-plugin",
                             "maven-jar-plugin", "maven-resources-plugin", "maven-compiler-plugin")


def _pom_facts(root: Path, pom_paths: Iterable[str]) -> dict[str, dict[str, Any]]:
    """pom마다 좌표(``g``, ``a``), 부모의 좌표(``parent``), 속성(``props``)을 읽어 경로별로 반환한다.
    모듈에서 부모 pom을 따라 올라가거나 속성으로 쓴 플러그인 버전을 풀 때 쓴다. 읽지 못한 pom은 결과에 없다."""
    facts: dict[str, dict[str, Any]] = {}
    for rel in pom_paths:
        try:
            r = _read_pom_root(Path(root) / rel)
        except Exception as e:  # noqa: BLE001 - 읽지 못한 pom은 사슬에 넣지 않는다
            log.debug("packaging: %s not read: %s", rel, e)
            continue
        parent = _kid(r, "parent")
        props = {_local(c.tag): _txt(c) for c in list(_kid(r, "properties") if _kid(r, "properties") is not None
                                                      else [])}
        facts[rel] = {"g": _txt(_kid(r, "groupId")) or _txt(_kid(parent, "groupId")), "a": _txt(_kid(r, "artifactId")),
                      "parent": (_txt(_kid(parent, "groupId")), _txt(_kid(parent, "artifactId"))) if parent is not None
                      else None, "props": props}
    return facts


def module_chain(root: Path, pom_paths: Iterable[str], artifact_id: str) -> list[str]:
    """artifactId가 ``artifact_id``인 모듈의 pom과, 트리 안에 있는 그 부모 pom들을 자식부터 차례로 반환한다.
    변환 전 빌드가 플러그인 때문에 실패했을 때 그 플러그인 버전을 고정한 pom을 찾으려고 호출한다.
    모듈을 찾지 못하거나 그 artifactId인 모듈이 여럿이면 빈 목록이다. 이때는 어느 pom도 고치지 않는다."""
    facts = _pom_facts(root, pom_paths)
    by_ga = {(f["g"], f["a"]): rel for rel, f in facts.items()}
    out: list[str] = []
    found = sorted(r for r, f in facts.items() if f["a"] == artifact_id)
    if len(found) != 1:
        return []                                   # 같은 artifactId가 여럿이면 실패한 모듈을 알 수 없다
    for rel in found:
        cur: str | None = rel
        while cur is not None and cur not in out and len(out) < 64:
            out.append(cur)
            par = facts[cur]["parent"]
            cur = by_ga.get(par) if par else None
    return out


def unpin_plugin(root: Path, chain: list[str], artifact_id: str, version: str) -> list[tuple[str, str]]:
    """복사본의 pom 사슬에서 플러그인 ``artifact_id``를 ``version``으로 고정한 ``<version>``만 지우고 (pom, 적힌 값)을 반환한다.
    - ``chain``은 실패한 모듈의 pom과 트리 안의 부모 pom들이다(``module_chain``)
    - 적힌 값이 속성이면 사슬의 속성으로 풀어서 비교한다. 다른 버전의 고정은 그대로 둔다
    - DOCTYPE이 있는 pom, 읽지 못한 pom은 건드리지 않는다
    프로젝트가 아니라 변환 전 빌드용 복사본에만 호출한다.

    Only plugins of `MAVEN_PLUGIN_GROUP` (groupId absent or equal), in build/plugins, pluginManagement and
    profiles. The file is rewritten as UTF-8 by lxml (no entity resolution, no network)."""
    from lxml import etree
    facts = _pom_facts(root, chain)
    props: dict[str, str] = {}
    for rel in reversed(chain):                       # 부모 값 위에 자식 값을 덮는다
        props.update((facts.get(rel) or {}).get("props") or {})

    def resolved(text: str) -> str:
        for _ in range(4):
            new = _PROP_RE.sub(lambda m: props.get(m.group(1), m.group(0)), text)
            if new == text:
                break
            text = new
        return text
    removed: list[tuple[str, str]] = []
    parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_blank_text=False, strip_cdata=False)
    for rel in chain:
        path = Path(root) / rel
        try:
            data = path.read_bytes()
            if b"<!DOCTYPE" in data or b"<!doctype" in data:
                continue                                # 엔터티를 잃지 않게 DOCTYPE이 있는 pom은 고치지 않는다
            text = data.decode(pom_encoding(data), errors="strict")
            doc = etree.fromstring(xml_without_declaration(text).encode("utf-8"), parser)
        except Exception as e:  # noqa: BLE001 - 읽지 못한 pom은 그대로 둔다
            log.debug("packaging: %s not unpinned: %s", rel, e)
            continue
        hits: list[tuple[Any, Any, str]] = []
        for plugin in doc.iter():
            if _local(plugin.tag) != "plugin":
                continue
            parent = plugin.getparent()
            if parent is None or _local(parent.tag) != "plugins":
                continue
            if _txt(_kid(plugin, "artifactId")) != artifact_id:
                continue
            gid = _txt(_kid(plugin, "groupId"))
            if gid and gid != MAVEN_PLUGIN_GROUP:
                continue
            ver = _kid(plugin, "version")
            if ver is None or resolved(_txt(ver)) != version:
                continue
            hits.append((plugin, ver, _txt(ver)))
        if not hits:
            continue
        for plugin, ver, raw in hits:
            plugin.remove(ver)
        try:
            # 루트 앞의 주석까지 남기도록 문서 전체를 쓴다
            path.write_bytes(etree.tostring(doc.getroottree(), xml_declaration=True, encoding="UTF-8"))
            removed += [(rel, raw) for _p, _v, raw in hits]
        except OSError as e:
            log.warning("packaging: %s could not be rewritten in the copy: %s", rel, e)
    return removed


# ------------------------------------------------------------------ Maven이 파일을 산출물에 넣는 자리
def _norm_root(value: str, base: str) -> str | None:
    """pom에 적힌 폴더를 트리 기준 경로로 바꾼다. 풀지 못한 속성이 남거나 트리 밖이면 None이다."""
    v = _norm_dir(value)
    if not v or "${" in v or v.startswith("/") or re.match(r"^[A-Za-z]:", v):
        return None
    out = posixpath.normpath(posixpath.join(base or ".", v))
    return None if out.startswith("..") else ("" if out == "." else out)


def maven_roots(root: Path, pom_rel: str) -> list[tuple[str, str, str]]:
    """모듈 pom이 정하는 리소스 폴더와 웹 루트를 (트리 기준 폴더, 자리, 산출물 안 접두 경로) 목록으로 반환한다.
    자리는 클래스패스(cp)나 WAR 루트(web)다. pom을 읽지 못하면 Maven 기본값만 반환한다.

    Maven's defaults: `src/main/resources` (cp) when the pom declares no `<resources>`, `src/main/webapp` (web) unless
    the war plugin names `warSourceDirectory`; a `<resource>` with `targetPath` maps below it; war `webResources`
    map to the WAR root below their `targetPath` (`WEB-INF/classes/…` is the classpath). Profiles are not read."""
    base = posixpath.dirname(pom_rel)
    out: list[tuple[str, str, str]] = []
    try:
        r = _read_pom_root(Path(root) / pom_rel)
    except Exception as e:  # noqa: BLE001 - 읽지 못한 pom은 기본값을 쓴다
        log.debug("packaging: roots of %s not read: %s", pom_rel, e)
        r = None
    build = _kid(r, "build") if r is not None else None
    resources = _kids(_kid(build, "resources"), "resource")
    if not resources:
        out.append((posixpath.join(base, "src/main/resources") if base else "src/main/resources", "cp", ""))
    for res in resources:
        d = _norm_root(_txt(_kid(res, "directory")), base)
        if d is not None:
            out.append((d, "cp", _norm_dir(_txt(_kid(res, "targetPath")))))
    web = posixpath.join(base, "src/main/webapp") if base else "src/main/webapp"
    plugins = _kids(_kid(build, "plugins"), "plugin") + _kids(_kid(_kid(build, "pluginManagement"), "plugins"), "plugin")
    for pl in plugins:
        if _txt(_kid(pl, "artifactId")) != "maven-war-plugin":
            continue
        conf = _kid(pl, "configuration")
        ws = _norm_root(_txt(_kid(conf, "warSourceDirectory")), base) if conf is not None else None
        if ws is not None:
            web = ws
        for wr in _kids(_kid(conf, "webResources"), "webResource") if conf is not None else []:
            d = _norm_root(_txt(_kid(wr, "directory")), base)
            if d is None:
                continue
            t = _norm_dir(_txt(_kid(wr, "targetPath")))
            if t == "WEB-INF/classes" or t.startswith("WEB-INF/classes/"):
                out.append((d, "cp", t[len("WEB-INF/classes"):].lstrip("/")))
            else:
                out.append((d, "web", t))
    out.append((web, "web", ""))
    return out


def mapped_paths(path: str, roots: list[tuple[str, str, str]]) -> list[tuple[str, str]]:
    """프로젝트의 파일 하나를 Maven이 산출물의 어디에 넣는지 (클래스패스나 웹, 경로) 목록으로 반환한다.
    ``roots``는 그 모듈의 리소스 폴더와 웹 루트다. 위치가 바뀐 파일을 결과 산출물에서 찾을 때 쓴다.
    어느 루트 아래도 아니면 빈 목록이다. Maven이 그대로 복사하지 않는 파일이라는 뜻이다."""
    out: list[tuple[str, str]] = []
    for d, place, target in roots:
        if d and not path.startswith(d + "/"):
            continue
        below = path[len(d) + 1:] if d else path
        if below:
            out.append((place, f"{target}/{below}" if target else below))
    return out


def module_of(path: str, pom_dirs: set[str]) -> str | None:
    """파일이 속한 모듈 폴더(가장 가까운 위쪽 pom.xml의 폴더)를 반환한다. 없으면 None이다."""
    d = posixpath.dirname(path)
    while True:
        if d in pom_dirs or (d == "" and "" in pom_dirs):
            return d
        if not d:
            return None
        d = posixpath.dirname(d)


# ------------------------------------------------------------------ 모듈과 주 산출물
@dataclass
class ModuleInfo:
    """산출물을 찾을 모듈 하나의 좌표와 폴더를 담는 클래스."""
    dir: str                 # 루트 기준 폴더. 루트는 ""
    group_id: str
    artifact_id: str
    version: str
    packaging: str
    final_name: str = ""     # <build><finalName>. 속성을 풀지 못하면 빈 값이다
    declared: tuple[str, ...] = ()   # 패키징 플러그인 실행이 주 산출물을 target 밖에 쓰는 자리(트리 기준 파일 경로)
    war_declared: tuple[str, ...] = ()   # packaging이 war, ear, pom이 아닌 모듈에서 war 플러그인 실행이 WAR를 쓰는 자리


_PROP_RE = re.compile(r"\$\{([^}]+)\}")
# 패키징마다 주 산출물을 만드는 플러그인과 goal, 산출물 이름을 정하는 설정
_PACKAGER = {"war": ("maven-war-plugin", "war", "warName"), "ear": ("maven-ear-plugin", "ear", "finalName"),
             "jar": ("maven-jar-plugin", "jar", "finalName")}


def _resolve(text: str, props: dict[str, str]) -> str:
    """``${…}`` 식을 속성 값으로 바꾼다. 값이 다시 식이면 10번까지 풀고, 모르는 속성은 식 그대로 둔다."""
    for _ in range(10):
        new = _PROP_RE.sub(lambda m: props.get(m.group(1), m.group(0)), text)
        if new == text:
            break
        text = new
    return text


def declared_outputs(r: Any, mdir: str, packaging: str, props: dict[str, str], final_name: str,
                     *, lifecycle: bool = True) -> tuple[str, ...]:
    """모듈의 패키징 플러그인 실행이 주 산출물을 쓰는 자리를 트리 기준 파일 경로로 반환한다.
    ``outputDirectory``를 적은 실행만 본다. 꺼진 실행, classifier를 붙인 실행, 풀지 못한 값, 트리 밖은 뺀다.
    ``lifecycle``이 False이면 Maven이 스스로 돌리는 기본 실행이 없는 모듈이라서 goal을 적은 실행만 본다.

    Maven writes the main artifact of a module whose packaging plugin execution sets `outputDirectory` (and
    `warName` / `finalName`) to that folder, not to `target/`; the artifact is read where the build put it
    (an exploded-WAR build that packs `${work}/ear/<name>.war` for an EAR). Plugin-level configuration applies to
    every execution; an execution's own value wins. `${basedir}` is the module folder, `${project.build.directory}`
    its `target`. `lifecycle=False` asks for another packaging's plugin (a `jar` module whose pom runs
    `maven-war-plugin:war` itself): Maven binds no `default-war` there, so only an execution that names the goal
    writes a WAR."""
    spec = _PACKAGER.get(packaging)
    if spec is None:
        return ()
    aid, goal, name_key = spec
    p = dict(props)
    base = mdir or "."
    for k in ("basedir", "project.basedir", "pom.basedir"):
        p[k] = base
    p.setdefault("project.build.directory", posixpath.join(base, "target"))
    p.setdefault("project.build.finalName", final_name)
    out: list[str] = []
    for pl in _kids(_kid(_kid(r, "build"), "plugins"), "plugin"):
        if _txt(_kid(pl, "artifactId")) != aid:
            continue
        pconf = {_local(c.tag): _txt(c) for c in list(_kid(pl, "configuration") if _kid(pl, "configuration")
                                                       is not None else [])}
        execs = _kids(_kid(pl, "executions"), "execution")
        runs: list[dict[str, str]] = []
        if lifecycle and not any(_txt(_kid(ex, "id")) == f"default-{goal}" for ex in execs):
            runs.append(dict(pconf))                       # 기본 실행은 플러그인 수준 설정으로 돈다
        for ex in execs:
            eid, phase = _txt(_kid(ex, "id")), _txt(_kid(ex, "phase"))
            goals = [_txt(g) for g in _kids(_kid(ex, "goals"), "goal")]
            if phase == "none" or (goal not in goals and not (lifecycle and eid == f"default-{goal}")):
                continue
            conf = _kid(ex, "configuration")
            runs.append({**pconf, **{_local(c.tag): _txt(c) for c in list(conf if conf is not None else [])}})
        for c in runs:
            od, cls = c.get("outputDirectory", ""), c.get("classifier", "")
            if not od or cls:
                continue
            name = _resolve(c.get(name_key, "") or final_name, p)
            d = _resolve(od, p).replace("\\", "/")
            if not name or "${" in name or "/" in name or "${" in d or d.startswith("/") or re.match(r"^[A-Za-z]:", d):
                continue
            rel = posixpath.normpath(posixpath.join(d, f"{name}{PACKAGING_EXT.get(packaging, '.jar')}"))
            if rel.startswith("..") or rel in out:
                continue
            out.append(rel)
    return tuple(out)


def module_infos(root: Path, pom_paths: Iterable[str]) -> list[ModuleInfo]:
    """pom 경로마다 산출물 이름을 정하는 데 필요한 좌표를 읽어 반환한다. 읽지 못한 pom은 뺀다."""
    out: list[ModuleInfo] = []
    for rel in sorted(pom_paths):
        try:
            r = _read_pom_root(Path(root) / rel)
        except Exception as e:  # noqa: BLE001 - 읽지 못한 pom은 건너뛴다
            log.debug("packaging: %s not read: %s", rel, e)
            continue
        parent = _kid(r, "parent")
        aid = _txt(_kid(r, "artifactId"))
        if not aid:
            continue
        gid = _txt(_kid(r, "groupId")) or _txt(_kid(parent, "groupId"))
        ver = _txt(_kid(r, "version")) or _txt(_kid(parent, "version"))
        props = {"project.artifactId": aid, "artifactId": aid, "project.version": ver, "version": ver,
                 "project.groupId": gid, "groupId": gid}
        for c in list(_kid(r, "properties") if _kid(r, "properties") is not None else []):
            props.setdefault(_local(c.tag), _txt(c))
        fn = _txt(_kid(_kid(r, "build"), "finalName"))
        for _ in range(4):
            fn2 = _PROP_RE.sub(lambda m, p=props: p.get(m.group(1), m.group(0)), fn)
            if fn2 == fn:
                break
            fn = fn2
        if "${" in fn:
            fn = ""
        packaging = _txt(_kid(r, "packaging")) or "jar"
        try:
            declared = declared_outputs(r, posixpath.dirname(rel), packaging, props, fn or f"{aid}-{ver}")
        except Exception as e:  # noqa: BLE001 - 정하지 못하면 target만 본다
            log.debug("packaging: output folders of %s not read: %s", rel, e)
            declared = ()
        war_declared: tuple[str, ...] = ()
        if packaging not in PACKAGING_EXT:
            try:
                war_declared = declared_outputs(r, posixpath.dirname(rel), "war", props, fn or f"{aid}-{ver}",
                                                lifecycle=False)
            except Exception as e:  # noqa: BLE001 - 정하지 못하면 target 아래에서 찾은 WAR만 본다
                log.debug("packaging: WAR folders of %s not read: %s", rel, e)
        out.append(ModuleInfo(dir=posixpath.dirname(rel), group_id=gid, artifact_id=aid, version=ver,
                              packaging=packaging, final_name=fn, declared=declared,
                              war_declared=war_declared))
    return out


def _is_sibling_of(name: str, stem: str) -> bool:
    """주 산출물 옆에 함께 생기는 파일이면 True를 반환한다. 주 산출물을 고를 때와 결과물을 셀 때 뺀다.
    Boot 재포장 전의 원본(``.original``, ``original-``)과 소스, javadoc jar다."""
    return name.startswith("original-") or name.endswith((".original", "-sources.jar", "-javadoc.jar")) \
        or (bool(stem) and name.startswith(stem + "-") and name.endswith(("-sources.jar", "-javadoc.jar")))


def module_archives(root: Path, mod: ModuleInfo, since: float | None = None
                    ) -> tuple[Path | None, list[Path], list[str]]:
    """모듈의 ``target/``에서 (주 산출물, 그 밖의 산출물, 메모)를 찾아 반환한다. 주 산출물을 못 정하면 None이다.
    ``since``가 있으면 그 시각보다 오래된 파일은 이번 빌드가 만든 것이 아니라서 뺀다."""
    notes: list[str] = []
    tdir = Path(root) / mod.dir / "target"
    if not tdir.is_dir():
        return _declared_main(root, mod, since, notes), [], notes
    files: list[Path] = []
    for p in sorted(tdir.iterdir()):
        if not p.is_file() or p.is_symlink() or not p.name.lower().endswith(ARCHIVE_EXT):
            continue
        if since is not None:
            try:
                if p.stat().st_mtime < since - 2.0:
                    notes.append(f"{mod.dir or '.'}/target/{p.name}: older than the last build, not read")
                    continue
            except OSError:
                continue
        files.append(p)
    ext = PACKAGING_EXT.get(mod.packaging, ".jar")
    main: Path | None = None
    if ext:
        wanted = [f"{mod.final_name}{ext}"] if mod.final_name else []
        wanted.append(f"{mod.artifact_id}-{mod.version}{ext}")
        for w in wanted:
            main = next((f for f in files if f.name == w), None)
            if main is not None:
                break
        if main is None:
            cands = [f for f in files if f.name.endswith(ext) and not _is_sibling_of(f.name, "")]
            if len(cands) == 1:
                main = cands[0]
            elif cands:
                notes.append(f"{mod.dir or '.'}: main artifact not decided among {', '.join(c.name for c in cands)}")
            else:
                main = _declared_main(root, mod, since, notes)
    stem = main.name[: -len(ext)] if main is not None and ext else ""
    others = [f for f in files if f != main and not _is_sibling_of(f.name, stem)]
    return main, others, notes


def _art_rel(root: Path, mod: ModuleInfo, main: Path) -> str:
    """주 산출물의 트리 기준 경로를 반환한다. ``target/`` 밖에서 찾은 산출물은 그 자리를 쓴다."""
    try:
        return Path(main).relative_to(Path(root)).as_posix()
    except ValueError:
        return f"{mod.dir}/target/{main.name}".lstrip("/")


def _declared_main(root: Path, mod: ModuleInfo, since: float | None, notes: list[str]) -> Path | None:
    """``target/``에 주 산출물이 없을 때 패키징 플러그인 실행이 적은 자리에서 찾는다. 정확히 하나일 때만 반환한다."""
    found: list[Path] = []
    for rel in mod.declared:
        p = Path(root) / rel
        try:
            if not p.is_file() or p.is_symlink():
                continue
            if since is not None and p.stat().st_mtime < since - 2.0:
                notes.append(f"{rel}: older than the last build, not read")
                continue
        except OSError:
            continue
        found.append(p)
    if len(found) > 1:
        notes.append(f"{mod.dir or '.'}: main artifact not decided among {', '.join(mod.declared)}")
        return None
    return found[0] if found else None


def _build_wars(root: Path, mod: ModuleInfo, since: float | None, notes: list[str]) -> list[Path]:
    """packaging이 war가 아닌 모듈에서 빌드가 만든 WAR를 모두 찾아 경로순으로 반환한다.
    이런 모듈은 Maven이 빈 jar만 만들고 실제 내용은 플러그인 실행이 만든 WAR에 들어 있을 수 있어서 따로 찾는다.
    ``target/classes``와 ``target/test-classes``의 WAR는 리소스나 테스트 파일이라서 찾지 않는다.
    빈 목록이면 WAR를 만들지 않는 모듈이고, packaging이 war, ear, pom인 모듈도 언제나 빈 목록이다.

    Two places: every `*.war` regular file under `target/` at any depth (no symlink followed, no folder named
    `WEB-INF` entered, nor the module's own `target/classes` and `target/test-classes`: a WAR there is a file of
    the jar or of the tests, and a deliberately broken one must not stop the listing), and the files `war_declared`
    names. Only a file with the extension is looked at on disk,
    so the walk stays one directory listing per folder. `since` as in `module_archives`."""
    if mod.packaging in PACKAGING_EXT:
        return []
    base = Path(root)
    found: dict[str, Path] = {}
    tdir = base / mod.dir / "target"
    if not tdir.is_symlink():
        for d, dirs, files in os.walk(tdir):
            top = Path(d) == tdir
            dirs[:] = [x for x in dirs if x != "WEB-INF" and not (top and x in ("classes", "test-classes"))]
            for f in files:
                if f.lower().endswith(".war"):
                    p = Path(d) / f
                    found[p.relative_to(base).as_posix()] = p
    for rel in mod.war_declared:
        found.setdefault(rel, base / rel)
    out: list[Path] = []
    for rel, p in sorted(found.items()):
        try:
            if p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(base.resolve()):
                continue
            if since is not None and p.stat().st_mtime < since - 2.0:
                notes.append(f"{rel}: older than the last build, not read")
                continue
        except OSError:
            continue
        out.append(p)
    return out


def _same_file_content(a: Path, b: Path) -> bool:
    """두 파일의 내용이 바이트까지 같으면 True를 반환한다. 읽지 못하면 다른 파일로 본다."""
    try:
        return filecmp.cmp(a, b, shallow=False)
    except OSError:
        return False


def _maven_owners(zf: zipfile.ZipFile, mod: ModuleInfo) -> list[tuple[str, str]]:
    """WAR 안의 pom.properties에서 (groupId, artifactId)를 읽어 반환한다. 어느 프로젝트가 만든 WAR인지 알 수 있다.
    빈 목록이면 pom.properties가 없거나 읽을 수 없어서 누가 만들었는지 모르는 WAR다.

    Names first, then only those small entries: at most `_DESCRIPTOR_MAX` of them (the ones at the module's own
    coordinates before the others) and `_DESCRIPTOR_BYTES` of each, counted on the bytes really read."""
    found = [(m.group(1), m.group(2), i) for i in zf.infolist() if (m := _POM_PROPERTIES.match(i.filename))]
    found.sort(key=lambda x: (x[1] != mod.artifact_id, x[0] != mod.group_id))
    out: list[tuple[str, str]] = []
    for _g, _a, info in found[:_DESCRIPTOR_MAX]:
        try:
            with zf.open(info) as f:
                data = f.read(_DESCRIPTOR_BYTES + 1)
        except Exception as e:  # noqa: BLE001 - 읽지 못한 pom.properties는 없는 것으로 본다
            log.debug("packaging: %s not read: %s", info.filename, e)
            continue
        if len(data) > _DESCRIPTOR_BYTES:
            continue
        pairs = [ln.partition("=") for ln in data.decode("latin-1").splitlines() if not ln.lstrip().startswith(("#", "!"))]
        props = {k.strip(): v.strip() for k, _eq, v in pairs}
        if props.get("groupId") and props.get("artifactId"):
            out.append((props["groupId"], props["artifactId"]))
    return out


def _war_skip_reason(path: Path, mod: ModuleInfo, caps: Caps) -> str:
    """``target/`` 아래에서 찾은 WAR를 이 모듈의 산출물로 읽으면 안 되는 이유를 반환한다. 빈 문자열이면 읽는다.
    압축 파일로 열 수 없는 파일과 다른 프로젝트가 만든 WAR가 그렇다. 이유가 있으면 메모만 남기고 목록은 계속 만든다.

    Another project's: the WAR holds Maven descriptors and none names the module's own `groupId:artifactId`. A
    coordinate of the module that is still a `${…}` expression cannot be compared and counts as equal."""
    try:
        with open(path, "rb") as fp, _open_zip(fp, os.fstat(fp.fileno()).st_size, caps, path.name) as zf:
            owners = _maven_owners(zf, mod)
    except (ArchiveError, OSError) as e:
        return f"not read as an archive ({str(e) if isinstance(e, ArchiveError) else type(e).__name__})"

    def same(own: str, other: str) -> bool:
        return not own or "${" in own or own == other

    if not owners or any(same(mod.group_id, g) and same(mod.artifact_id, a) for g, a in owners):
        return ""
    return f"built by another project ({', '.join(f'{g}:{a}' for g, a in owners[:3])}), not read"


@dataclass
class ModuleReads:
    """모듈 하나에서 읽을 산출물과 이름만 남길 산출물을 담는 클래스."""
    mod: ModuleInfo
    files: list[Path]         # 읽을 순서대로. 빌드가 만든 WAR가 먼저고 packaging의 주 산출물이 마지막이다
    others: list[Path]        # 읽지 않고 이름만 남기는 산출물
    notes: list[str]


def module_reads(root: Path, modules: Iterable[ModuleInfo], caps: Caps,
                 since_of: Callable[[ModuleInfo], float | None] | None = None) -> list[ModuleReads]:
    """모듈마다 읽을 산출물을 정해 받은 순서대로 반환한다. 변환 전 목록과 결과 목록이 같은 규칙으로 읽도록 함께 쓴다.
    packaging이 war가 아닌 모듈의 빌드가 만든 WAR를 먼저 읽는다. 그래야 그 WAR의 파일이 EAR가 아니라 만든 모듈의 것으로 남는다.
    ``target/`` 아래에서 찾았을 뿐인 WAR는 열 수 없거나 다른 프로젝트가 만든 것이면 메모만 남기고 읽지 않는다.
    ``since_of``는 모듈마다 마지막 빌드를 시작한 시각을 알려 준다. 없으면 파일 시각을 보지 않는다.

    At most `WAR_SCAN_MAX` such WARs per module; the rest are named in a note. None of them is among `others`. A WAR
    with the same bytes as the main artifact of a `war` module is a copy the build put there (a distribution module):
    it is left as it was, so the entries stay with the module that built it. A WAR only the walk found is also left
    as it was, with a note, when `_war_skip_reason` gives one. A WAR the pom declares (`war_declared`) is the
    module's by its pom: it is read without that question, and an unreadable one raises `ArchiveError` in the
    caller, as an unreadable declared main artifact does."""
    plans: list[ModuleReads] = []
    wars_of: list[list[Path]] = []
    built: list[Path] = []                                  # packaging이 war인 모듈의 주 산출물
    for mod in modules:
        since = since_of(mod) if since_of is not None else None
        main, others, notes = module_archives(root, mod, since)
        war_notes: list[str] = []
        wars_of.append(_build_wars(root, mod, since, war_notes))
        notes += [n for n in war_notes if n not in notes]
        if mod.packaging == "war" and main is not None:
            built.append(main)
        plans.append(ModuleReads(mod, [main] if main is not None else [], others, notes))
    for plan, found in zip(plans, wars_of):
        candidates = [w for w in found if not any(_same_file_content(w, b) for b in built)]
        wars: list[Path] = []
        over: list[Path] = []
        for w in candidates:
            if len(wars) >= WAR_SCAN_MAX:
                over.append(w)                              # 상한을 채운 뒤에는 열어 보지 않는다
                continue
            rel = _art_rel(root, plan.mod, w)
            why = "" if rel in plan.mod.war_declared else _war_skip_reason(w, plan.mod, caps)
            if why:
                plan.notes.append(f"{rel}: {why}")
            else:
                wars.append(w)
        plan.others = [o for o in plan.others if o not in wars and o not in over]
        rest = [_art_rel(root, plan.mod, w) for w in over]
        if rest:
            more = f" and {len(rest) - _WAR_NAMED_MAX} more" if len(rest) > _WAR_NAMED_MAX else ""
            plan.notes.append(f"{plan.mod.dir or '.'}: {len(wars) + len(rest)} WAR files, {len(rest)} not read (at most "
                              f"{WAR_SCAN_MAX} per module): {', '.join(rest[:_WAR_NAMED_MAX])}{more}")
        plan.files = wars + plan.files
    return plans


# ------------------------------------------------------------------ 산출물 읽기
def _safe_name(name: str) -> bool:
    """압축 항목 이름이 산출물 안의 상대 경로면 True를 반환한다. 절대 경로와 ``..``가 든 이름은 읽지 않는다."""
    n = name.replace("\\", "/")
    if n.startswith("/") or re.match(r"^[A-Za-z]:", n):
        return False
    return ".." not in n.split("/")


def _central_directory(fp: Any, size: int) -> tuple[int, int]:
    """ZIP 끝 레코드(ZIP64 포함)에서 중앙 디렉터리의 실제 시작 위치와 크기를 읽어 반환한다.
    끝 레코드가 없거나 숫자가 맞지 않으면 ValueError를 던진다.

    The start is computed back from where the end record sits (start = end position - directory size), so a
    file with data in front (a self-extracting stub) is read the way zipfile reads it."""
    tail = min(size, 66 * 1024 + 22)
    fp.seek(size - tail)
    data = fp.read(tail)
    i = data.rfind(_EOCD)
    if i < 0 or i + 22 > len(data):
        raise ValueError("no end of central directory record")
    eocd_pos = size - tail + i
    cd_size, cd_off = struct.unpack("<II", data[i + 12:i + 20])
    end = eocd_pos
    loc = i - 20
    has_locator = loc >= 0 and data[loc:loc + 4] == b"PK\x06\x07"
    # ZIP64 끝 레코드가 있으면 그쪽 숫자를 쓴다. 끝 레코드의 항목 수는 믿지 않는다
    if has_locator or cd_size == 0xFFFFFFFF or cd_off == 0xFFFFFFFF or data[i + 10:i + 12] == b"\xff\xff":
        if not has_locator:
            raise ValueError("ZIP64 locator missing")
        rec_off = struct.unpack("<Q", data[loc + 8:loc + 16])[0]
        fp.seek(rec_off if rec_off < size else 0)
        rec = fp.read(56)
        if len(rec) < 56 or rec[:4] != b"PK\x06\x06":
            raise ValueError("ZIP64 end record missing")
        cd_size = struct.unpack("<Q", rec[40:48])[0]
        end = rec_off
    start = end - cd_size
    if cd_size < 0 or start < 0:
        raise ValueError("central directory does not fit the file")
    return start, cd_size


def _count_entries(fp: Any, size: int, cap: int) -> int:
    """중앙 디렉터리의 항목을 직접 세어 반환한다. ``cap``을 넘으면 ``cap + 1``에서 멈춘다.
    끝 레코드가 적은 수를 믿지 않는다. 레코드가 디렉터리 크기와 맞지 않으면 ValueError를 던진다."""
    start, cd_size = _central_directory(fp, size)
    pos, end, n = start, start + cd_size, 0
    fp.seek(pos)
    while pos < end:
        head = fp.read(46)
        if len(head) < 46 or head[:4] != b"PK\x01\x02":
            raise ValueError("central directory record broken")
        k = struct.unpack("<HHH", head[28:34])
        pos += 46 + sum(k)
        if pos > end:
            raise ValueError("central directory record runs past the directory")
        fp.seek(pos)
        n += 1
        if n > cap:
            return n
    return n


def _restore_names(zf: zipfile.ZipFile) -> None:
    """UTF-8 플래그 없이 기록된 한글 항목 이름을 원래 이름으로 고친다. 고친 이름으로도 항목을 읽을 수 있다.
    오래된 war 플러그인이 이런 이름을 쓴다. 그대로 두면 깨진 이름으로 파일을 옮기고 결과와도 비교하게 된다.

    `orig_filename` stays as read: `ZipFile.open` compares it with the local header."""
    for info in zf.infolist():
        name = fix_zip_name(info)
        if name == info.filename:
            continue
        if zf.NameToInfo.get(info.filename) is info:
            del zf.NameToInfo[info.filename]
        info.filename = name
        zf.NameToInfo[name] = info


def _open_zip(fp: Any, size: int, caps: Caps, label: str) -> zipfile.ZipFile:
    """열린 파일 ``fp``를 ZIP으로 연다. 크기나 항목 수가 상한을 넘거나 ZIP이 아니면 ArchiveError를 던진다.
    항목 수는 ``zipfile``이 읽기 전에 중앙 디렉터리를 직접 세어 확인한다. ``fp``를 닫는 것은 호출한 쪽이다."""
    if size > caps.archive_bytes:
        raise ArchiveError(f"{label}: {size} bytes, over the cap of {caps.archive_bytes}")
    try:
        n = _count_entries(fp, size, caps.entries)
        if n > caps.entries:
            raise ArchiveError(f"{label}: more than {caps.entries} entries, over the cap")
        fp.seek(0)
        zf = zipfile.ZipFile(fp)
    except ArchiveError:
        raise
    except Exception as e:
        raise ArchiveError(f"{label}: not a readable archive ({type(e).__name__}: {e})") from e
    if len(zf.infolist()) > caps.entries:
        zf.close()
        raise ArchiveError(f"{label}: over {caps.entries} entries")
    _restore_names(zf)
    return zf


class _Reader:
    """산출물 하나를 읽는 동안 상한과 메모를 들고 있는 클래스."""

    def __init__(self, caps: Caps):
        self.caps = caps
        self.notes: list[str] = []
        self.unread: int = 0                 # 상한 때문에 내용을 읽지 않은 항목 수
        self.budget_hit = ""                 # 읽기 예산이나 시간을 다 써서 멈춘 이유
        self.last_unread = ""                # 마지막으로 읽은 항목을 읽지 못한 이유. 읽었으면 빈 값이다

    def read(self, zf: zipfile.ZipFile, info: zipfile.ZipInfo, *, keep: bool) -> tuple[str, int, bytes | None]:
        """항목 하나를 상한까지 읽어 (sha256, 크기, 내용)을 반환한다. ``keep``이 아니면 내용은 None이다.
        상한을 넘거나 압축 비율이 비정상이면 sha256은 빈 문자열이다."""
        self.last_unread = ""
        if info.compress_size and info.file_size / max(info.compress_size, 1) > self.caps.ratio \
                and info.file_size >= 1024 * 1024:
            self.unread += 1
            self.last_unread = "the ratio cap"
            return "", info.file_size, None
        why = self.caps.exhausted()
        if why:
            # 읽기 예산이나 시간을 다 쓴 뒤의 항목은 이름만 남긴다. 경로로는 여전히 찾을 수 있다
            self.unread += 1
            self.budget_hit = self.budget_hit or why
            self.last_unread = why
            return "", info.file_size, None
        h = hashlib.sha256()
        buf = io.BytesIO() if keep else None
        n = 0
        try:
            with zf.open(info) as f:
                while True:
                    chunk = f.read(_CHUNK)
                    if not chunk:
                        break
                    n += len(chunk)
                    self.caps.spent += len(chunk)
                    if n > self.caps.entry_bytes or self.caps.spent > self.caps.total_read_bytes:
                        self.unread += 1
                        self.last_unread = "the size cap" if n > self.caps.entry_bytes else "the read budget"
                        return "", n, None
                    h.update(chunk)
                    if buf is not None:
                        buf.write(chunk)
        except Exception as e:  # noqa: BLE001 - 깨진 항목은 내용 없이 이름만 남긴다
            self.notes.append(f"{info.filename}: not readable ({type(e).__name__})")
            self.last_unread = "an unreadable entry"
            return "", n, None
        return h.hexdigest(), n, (buf.getvalue() if buf is not None else None)


@dataclass
class Item:
    """산출물 안 항목 하나의 자리와 내용 해시를 담는 클래스."""
    role: str                 # cp(클래스패스), web(웹 루트), descriptor, ignored
    path: str                 # 그 자리 기준 경로
    sha256: str
    size: int
    artifact: str             # 산출물 이름. 안에 든 jar면 "바깥!안"
    empty: bool = False       # 아무것도 선언하지 않은 web.xml인지
    names: list[str] | None = None   # web.xml이 이름을 대는 설정 파일. web.xml이 아니거나 읽지 못했으면 None이다
    unread: str = ""          # 내용을 읽지 못한 이유(상한, 예산, 시간). 읽었으면 빈 값이다


@dataclass
class Listing:
    """산출물들을 읽은 결과를 담는 클래스."""
    items: list[Item] = field(default_factory=list)
    third_party: list[str] = field(default_factory=list)       # 바깥!안 이름
    ignored: dict[str, int] = field(default_factory=dict)      # 비교하지 않는 항목 종류별 수
    notes: list[str] = field(default_factory=list)
    unread: int = 0
    budget_hit: str = ""      # 읽기 예산이나 시간을 다 써서 내용을 읽지 않기 시작한 이유
    nested: dict[str, list[str]] = field(default_factory=dict)   # 안에 든 프로젝트 jar마다 pom.properties의 g:a
    nested_sha: dict[str, tuple[int, str]] = field(default_factory=dict)   # 안에 든 프로젝트 jar마다 (크기, sha256)
    # WAR의 WEB-INF/lib에 든 jar 가운데 프로젝트에 같은 바이트의 파일이 있는 것: (산출물 안 경로, sha256, 크기, 산출물)
    lib_copies: list[tuple[str, str, int, str]] = field(default_factory=list)


def _ignored_meta(path: str) -> str | None:
    """빌드 도구가 만드는 메타데이터(MANIFEST, Maven 정보, 서명 파일)면 ``metadata``를 반환한다.
    이런 파일은 빌드할 때마다 달라질 수 있어 비교하지 않고 수만 센다. None이면 비교할 파일이다."""
    if path == "META-INF/MANIFEST.MF" or path.startswith("META-INF/maven/") or path in ("META-INF/", "META-INF"):
        return "metadata"
    if path.startswith("META-INF/") and (path == "META-INF/INDEX.LIST" or path.endswith((".SF", ".RSA", ".DSA"))):
        return "metadata"
    return None


def _not_compared(name: str) -> bool:
    """두 jar의 내용을 비교할 때 빼는 항목이면 True를 반환한다.
    디렉터리, INDEX.LIST, ``META-INF/maven/**``, ``META-INF/`` 바로 아래의 서명 파일이다. MANIFEST.MF는 비교한다."""
    if name.endswith("/") or name == "META-INF/INDEX.LIST" or name.startswith("META-INF/maven/"):
        return True
    rest = name[len("META-INF/"):] if name.startswith("META-INF/") else None
    # 끝이 대문자인 이름만 서명 파일로 본다. 소문자 `k.sf`는 비교한다(의심스러우면 비교하는 쪽을 택한다)
    return rest is not None and "/" not in rest and rest.endswith((".SF", ".RSA", ".DSA", ".EC"))


def jar_entry_digests(data: bytes, caps: Caps, label: str = "jar") -> dict[str, str]:
    """jar 바이트의 항목마다 sha256을 구해 {경로: sha256}으로 반환한다. 두 jar의 내용이 같은지 볼 때 쓴다.
    디렉터리, INDEX.LIST, ``META-INF/maven/**``, ``META-INF/`` 바로 아래의 서명 파일은 넣지 않는다.
    MANIFEST.MF는 다른 항목처럼 바이트로 비교한다.
    상한 안에서 다 읽지 못하면 ArchiveError를 던진다. 일부만 읽은 결과는 반환하지 않는다.

    Uses the packaging check's bounded reader (`_open_zip`, `_Reader`): the entry count is counted before
    `zipfile` sees the archive, every entry is read up to `caps.entry_bytes`, the sum up to
    `caps.total_read_bytes`, and a suspicious compression ratio is not read. Signature files are only the ones
    directly in `META-INF/` (`META-INF/services/p.SF` is compared); the packaging check's own `_ignored_meta`
    is not used here and stays as it is. `META-INF/MANIFEST.MF` is an entry like any other: the JVM reads
    loading switches from it (`Multi-Release`, `Sealed`, `Class-Path`) and programs read its
    `Implementation-*` values, so only the same bytes count as the same. A name that occurs twice raises (two
    entries under one name are not one content)."""
    zf = _open_zip(io.BytesIO(data), len(data), caps, label)
    reader = _Reader(caps)
    out: dict[str, str] = {}
    with zf:
        for info in zf.infolist():
            name = info.filename
            if _not_compared(name):
                continue
            digest, _size, _body = reader.read(zf, info, keep=False)
            if not digest:
                raise ArchiveError(f"{label}: {name} not read ({reader.last_unread or 'unreadable'})")
            if name in out:
                raise ArchiveError(f"{label}: {name} occurs twice")
            out[name] = digest
    return out


def _pom_props_keys(zf: zipfile.ZipFile) -> list[str]:
    """jar 안의 pom.properties 경로에서 ``groupId:artifactId``를 읽어 반환한다. 어느 모듈이 만든 jar인지 알 수 있다.
    빈 목록이면 pom.properties가 없는 jar다."""
    keys: list[str] = []
    for n in zf.namelist():
        m = re.match(r"^META-INF/maven/([^/]+)/([^/]+)/pom\.properties$", n)
        if m:
            keys.append(f"{m.group(1)}:{m.group(2)}")
    return keys


class _Scanner:
    """산출물의 종류(war, Boot jar, ear, jar)에 따라 항목을 자리별로 나누는 클래스."""

    def __init__(self, caps: Caps, own_keys: set[str], project_hashes: set[str], listing: Listing,
                 project_class: Callable[[str], bool] | None = None):
        self.caps = caps
        self.own_keys = own_keys
        self.project_hashes = project_hashes
        self.project_class = project_class
        self.out = listing

    def _own(self, inner: zipfile.ZipFile, sha: str) -> bool:
        """안에 든 jar가 이 프로젝트가 만든 jar인지 판단한다.
        - pom.properties가 있으면 그 좌표가 reactor 모듈일 때만 프로젝트의 것이다
        - 없으면 프로젝트 소스로 컴파일한 클래스가 하나라도 있을 때만 프로젝트의 것이다
        - 프로젝트에 같은 바이트의 파일이 있으면 동봉한 외부 jar다"""
        keys = _pom_props_keys(inner)
        if keys:
            return any(k in self.own_keys for k in keys)
        if sha and sha in self.project_hashes:
            return False
        if self.project_class is None:
            return False
        return any(self.project_class(n) for n in inner.namelist() if n.endswith(".class"))

    def scan_file(self, path: Path, name: str) -> None:
        """디스크의 산출물 하나를 읽는다. 읽지 못하면 ArchiveError를 던진다."""
        with open(path, "rb") as fp:
            size = os.fstat(fp.fileno()).st_size
            with _open_zip(fp, size, self.caps, name) as zf:
                self._scan(zf, name, depth=0)

    def _scan(self, zf: zipfile.ZipFile, name: str, depth: int) -> None:
        """산출물 하나의 항목을 모두 보고 클래스패스(``cp``), 웹(``web``), web.xml(``descriptor``)로 나눠 담는다.
        종류는 이름이 아니라 안의 폴더로 정한다. ``.ear``만 확장자로 본다.
        안에 든 war와 jar는 :meth:`_nested`에 넘긴다. 이름이 안전하지 않은 항목은 메모만 남기고 건너뛴다."""
        names = [i.filename for i in zf.infolist()]
        kind = "ear" if name.lower().endswith(".ear") else (
            "war" if any(n.startswith("WEB-INF/") for n in names) else (
                "boot" if any(n.startswith("BOOT-INF/") for n in names) else "jar"))
        rd = _Reader(self.caps)
        for info in zf.infolist():
            p = info.filename
            if p.endswith("/"):
                continue
            if not _safe_name(p):
                self.out.notes.append(f"{name}: entry {p[:120]!r} skipped (unsafe name)")
                continue
            if kind == "ear":
                if p.lower().endswith((".war", ".jar")) and "/" not in p.strip("/").removeprefix("lib/"):
                    self._nested(zf, info, name, depth, rd, as_war=p.lower().endswith(".war"))
                continue
            if kind == "war":
                if p.startswith("WEB-INF/classes/"):
                    self._add(zf, info, rd, "cp", p[len("WEB-INF/classes/"):], name)
                elif re.match(r"^WEB-INF/lib(-provided)?/[^/]+\.jar$", p):
                    self._nested(zf, info, name, depth, rd, lib=p)
                elif p == "WEB-INF/web.xml":
                    self._add(zf, info, rd, "descriptor", p, name)
                elif p.startswith("org/springframework/boot/loader/"):
                    continue
                else:
                    self._add(zf, info, rd, "web", p, name)
            elif kind == "boot":
                if p.startswith("BOOT-INF/classes/"):
                    self._add(zf, info, rd, "cp", p[len("BOOT-INF/classes/"):], name)
                elif re.match(r"^BOOT-INF/lib/[^/]+\.jar$", p):
                    self._nested(zf, info, name, depth, rd)
            else:
                self._add(zf, info, rd, "cp", p, name)
        self.out.notes += rd.notes
        self.out.unread += rd.unread
        self.out.budget_hit = self.out.budget_hit or rd.budget_hit

    def _add(self, zf: zipfile.ZipFile, info: zipfile.ZipInfo, rd: _Reader, role: str, path: str, art: str) -> None:
        """항목 하나를 해시와 함께 목록에 담는다. 빌드 메타데이터는 담지 않고 수만 센다.
        web.xml은 내용까지 읽어 선언이 하나도 없는 파일인지도 표시한다."""
        if role != "descriptor":
            meta = _ignored_meta(path)
            if meta:
                self.out.ignored[meta] = self.out.ignored.get(meta, 0) + 1
                return
        sha, size, data = rd.read(zf, info, keep=role == "descriptor")
        empty = role == "descriptor" and data is not None and web_xml_declares_nothing(data)
        names = web_xml_names(data) if role == "descriptor" and data is not None else None
        self.out.items.append(Item(role=role, path=path, sha256=sha, size=size, artifact=art, empty=empty,
                                   names=names, unread=rd.last_unread))

    def _nested(self, zf: zipfile.ZipFile, info: zipfile.ZipInfo, outer: str, depth: int, rd: _Reader,
                as_war: bool = False, lib: str = "") -> None:
        """산출물 안에 든 war나 jar를 한 단계까지만 열어 본다.
        war와 이 프로젝트가 만든 jar는 안의 파일까지 담고, 외부 라이브러리 jar는 이름만 남긴다.
        열지 못하면 메모를 남기고 넘어간다."""
        label = f"{outer}!{info.filename}"
        if depth >= 1:
            # 두 단계 아래의 산출물은 열지 않는다. 이름만 센다
            self.out.ignored["nested-two-levels"] = self.out.ignored.get("nested-two-levels", 0) + 1
            return
        sha, size, data = rd.read(zf, info, keep=True)
        if lib and sha and sha in self.project_hashes:
            # 프로젝트의 파일을 그대로 복사해 넣은 jar다. 정규화가 그 파일을 옮기도록 따로 남긴다
            self.out.lib_copies.append((lib, sha, size, outer))
        if data is None:
            self.out.notes.append(f"{label}: not opened (over the size cap or unreadable)")
            self.out.third_party.append(label)
            return
        try:
            inner = _open_zip(io.BytesIO(data), len(data), self.caps, label)
        except ArchiveError as e:
            self.out.notes.append(str(e))
            return
        with inner:
            if not as_war and not self._own(inner, sha):
                self.out.third_party.append(label)
                return
            self.out.nested[label] = _pom_props_keys(inner)
            self.out.nested_sha[label] = (size, sha)
            self._scan(inner, label, depth=depth + 1)


# ------------------------------------------------------------------ 변환 전 산출물 목록
# web.xml에서 이것만 있으면 아무것도 선언하지 않은 것으로 본다
_WEBXML_NEUTRAL = frozenset({"description", "display-name", "icon", "distributable", "module-name"})


def web_xml_declares_nothing(data: bytes) -> bool:
    """web.xml이 서블릿, 필터, 리스너, 매핑, 오류 페이지 같은 선언을 하나도 하지 않으면 True를 반환한다.
    설명, 표시 이름, 아이콘 같은 요소만 있는 파일이 그렇다. 읽지 못하면 False다.

    Parsed with entity resolution and network access off; the input is already capped by the entry size."""
    from lxml import etree
    head = data[:4096]
    i = head.find(b"<!DOCTYPE")
    if i >= 0 and b"[" in head[i:head.find(b">", i) + 1 if head.find(b">", i) >= 0 else len(head)]:
        return False                                # 내부 DTD가 있으면 무엇을 선언하는지 알 수 없다
    try:
        parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
        root = etree.fromstring(data, parser)
    except Exception:  # noqa: BLE001 - 읽지 못한 web.xml은 무언가 선언한 것으로 본다
        return False
    if _local(root.tag) != "web-app":
        return False
    for c in root:
        if c.tag is etree.Entity:                   # 엔터티 참조는 무엇이든 담을 수 있다
            return False
        if isinstance(c.tag, str) and _local(c.tag) not in _WEBXML_NEUTRAL:
            return False
    return True


# web.xml이 이름을 대는 파일 가운데 설정 파일로 보는 확장자. 값에는 `*.css` 같은 요청 경로도 있어서 나머지는 뺀다
CONFIG_EXT = (".xml", ".properties", ".yml", ".yaml", ".json", ".conf", ".cfg", ".ini")


def web_xml_names(data: bytes) -> list[str] | None:
    """web.xml이 이름을 대는 설정 파일을 산출물 안의 경로로 바꿔 정렬해 반환한다.
    애플리케이션은 이 파일들로 조립되므로, 정규화가 하나라도 잃으면 옮긴 것을 그대로 둘 수 없다.
    빈 목록이면 이름을 댄 설정 파일이 없는 것이고, None이면 web.xml을 읽지 못해 알 수 없는 것이다.

    Read: every `param-value` (context-param and init-param), split as Spring splits locations, and the two default
    files Spring looks for when no `contextConfigLocation` is given (`WEB-INF/applicationContext.xml` with a
    ContextLoaderListener, `WEB-INF/<name>-servlet.xml` for a DispatcherServlet). `classpath:` and
    `/WEB-INF/classes/` are cut, so a name is the entry's path in the listing. A name may be an Ant pattern; a
    `${…}` part becomes `*`."""
    from lxml import etree
    if b"<!ENTITY" in data:
        return None                                 # 엔터티가 든 값은 풀지 않으므로 무엇을 가리키는지 알 수 없다
    try:
        parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
        root = etree.fromstring(data, parser)
    except Exception:  # noqa: BLE001 - 읽지 못한 web.xml은 무엇을 가리키는지 모르는 것으로 본다
        return None
    context = "contextConfigLocation"
    out: set[str] = set()

    def params(el: Any, tag: str) -> dict[str, str]:
        return {_txt(_kid(x, "param-name")): _txt(_kid(x, "param-value")) for x in _kids(el, tag)}

    def add(value: str, every: bool = False) -> None:
        for loc in re.split(r"[,;\s]+", value):
            low = loc.lower()
            if low.startswith(("file:", "http:", "https:", "jar:")):
                continue
            name = _PROP_RE.sub("*", loc)
            name = name.split(":", 1)[1] if low.startswith(("classpath:", "classpath*:")) else name
            name = name.replace("\\", "/").lstrip("/").removeprefix("./").removeprefix("WEB-INF/classes/")
            if name and (every or name.lower().endswith(CONFIG_EXT)):
                out.add(name)
    shared = params(root, "context-param")
    for k, v in shared.items():
        add(v, k == context)
    if context not in shared and any(_txt(_kid(x, "listener-class")).endswith("ContextLoaderListener")
                                     for x in _kids(root, "listener")):
        add("/WEB-INF/applicationContext.xml")
    for el in _kids(root, "servlet") + _kids(root, "filter"):
        own = params(el, "init-param")
        for k, v in own.items():
            add(v, k == context)
        if context not in own and _txt(_kid(el, "servlet-class")).endswith("DispatcherServlet"):
            add(f"/WEB-INF/{_txt(_kid(el, 'servlet-name'))}-servlet.xml")
    return sorted(out)


def _kind_of(item: Item) -> str | None:
    """산출물 항목의 종류(descriptor, page, class, resource)를 정한다. 종류마다 결과에서 찾는 방법이 다르다.
    클래스패스에 든 ``.java`` 파일이면 None이다. 실행에 쓰이지 않으므로 비교하지 않는다."""
    if item.role == "descriptor":
        return "descriptor"
    if item.role == "web":
        return "page"
    if item.path.endswith(".class"):
        return "class"
    if item.path.endswith(".java"):
        return None
    return "resource"


@dataclass
class ProjectFiles:
    """올린 프로젝트의 파일 목록(크기)과 java 소스 위치를 담는 클래스. 빌드하기 전에 만든다."""
    root: Path
    sizes: dict[str, int] = field(default_factory=dict)
    java_by_name: dict[str, list[str]] = field(default_factory=dict)
    truncated: bool = False

    @classmethod
    def walk(cls, root: Path) -> ProjectFiles:
        """``root`` 아래 파일을 훑어 목록을 만든다. 모듈의 ``target/``과 ``.git``은 뺀다."""
        pf = cls(root=Path(root))
        n = 0
        for d, dirs, files in os.walk(root):
            dirs[:] = sorted(x for x in dirs if x not in _PRUNE and not (x == "target" and "pom.xml" in files))
            for f in sorted(files):
                n += 1
                if n > _MAX_WALK:
                    pf.truncated = True
                    return pf
                full = Path(d) / f
                rel = full.relative_to(root).as_posix()
                try:
                    if full.is_symlink():
                        continue
                    pf.sizes[rel] = full.stat().st_size
                except OSError:
                    continue
                if f.endswith(".java"):
                    pf.java_by_name.setdefault(f, []).append(rel)
        return pf

    def hashes_for(self, sizes: set[int], cap: int) -> dict[str, list[str]]:
        """크기가 ``sizes`` 중 하나인 프로젝트 파일의 sha256을 구해 {sha256: [경로]}로 반환한다.
        산출물에 든 파일이 프로젝트의 어느 파일에서 왔는지 내용으로 찾을 때 쓴다.
        크기가 다르면 내용도 다르므로 읽지 않는다. ``cap``보다 크거나 읽지 못한 파일은 뺀다."""
        out: dict[str, list[str]] = {}
        for rel, size in self.sizes.items():
            if size not in sizes or size > cap:
                continue
            try:
                h = hashlib.sha256()
                with open(self.root / rel, "rb") as f:
                    for chunk in iter(lambda: f.read(_CHUNK), b""):
                        h.update(chunk)
                out.setdefault(h.hexdigest(), []).append(rel)
            except OSError:
                continue
        return out

    def java_sources(self, class_path: str) -> list[str]:
        """클래스 파일 경로(``com/x/Foo$Bar.class``)에 맞는 java 소스 후보를 모두 정렬해 반환한다.
        같은 패키지의 같은 파일이 여러 폴더에 있으면 후보가 여럿이다.
        빈 목록이면 이름이 맞는 소스를 찾지 못한 것이다. 이름이 다른 파일에 선언한 클래스도 찾지 못한다."""
        stem = class_path[: -len(".class")].split("$", 1)[0]
        tail = stem + ".java"
        return sorted(rel for rel in self.java_by_name.get(posixpath.basename(tail), [])
                      if rel == tail or rel.endswith("/" + tail))

    def java_source(self, class_path: str, roots: list[str] | None = None) -> str:
        """클래스 파일 경로(``com/x/Foo$Bar.class``)에 맞는 java 소스의 경로를 반환한다. 없으면 빈 문자열이다.
        후보가 여럿이고 ``roots``(그 모듈의 원래 빌드가 컴파일하는 소스 폴더)를 알면 그 아래 후보가 하나일 때만
        그 파일을 반환하고, 아니면 빈 문자열이다. ``roots``를 모르면 이름순 첫 후보다."""
        cands = self.java_sources(class_path)
        if len(cands) <= 1 or roots is None:
            return cands[0] if cands else ""
        under = [c for c in cands if any(not r or c == r or c.startswith(r + "/") for r in roots)]
        return under[0] if len(under) == 1 else ""


def list_asis(root: Path, modules: list[ModuleInfo], project: ProjectFiles, caps: Caps,
              class_roots: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """빌드한 복사본에서 모듈마다 산출물을 읽어 변환 전 목록을 반환한다. ``asis-artifacts.json``의 내용이다.
    산출물을 하나도 찾지 못하거나 읽지 못하면 ArchiveError를 던진다.

    Shape: {"artifacts": [module-relative paths], "entries": [{kind, path, artifact, module, size, sha256,
    source}], "third_party": [names], "ignored": {...}, "notes": [...]}, plus "java_sources" (rows of kind `java`
    for the `.java` files on an artifact's classpath, first artifact wins; never compared by `compare`, read by
    the layout normalisation) when there are any, and "lib_files" (rows of kind `lib`: a jar under a WAR's
    `WEB-INF/lib` whose bytes equal a project file, with that file as `source`; also never compared by `compare`).
    One row per (module, kind, path): two modules that package a file at the same path give two rows, the first artifact
    read wins inside a module (within a module the WARs its build wrote come before the packaging's own artifact,
    `module_reads`). `module` is the module that BUILT the entry's archive (`_nested_owner`): an entry of a library jar
    a reactor module built is that module's, and the row's `outer` names the module whose artifact bundles the jar. EAR
    modules are read last, and a nested archive of an EAR whose builder is not known adds nothing that another row
    already lists. A `descriptor` row carries `names` (`web_xml_names`) when its web.xml could be read. Deliverables
    carry no hash and are listed once per name. `class_roots` (module folder -> the source
    folders its as-is build compiles) decides between several sources of one class: exactly one under those
    folders is the source, otherwise none is named; a module without roots keeps the first by name."""
    own_keys = {f"{m.group_id}:{m.artifact_id}" for m in modules}
    # 산출물 안 jar가 프로젝트에 그대로 있던 파일인지 보려고 jar 파일의 sha256만 미리 구한다
    jar_sizes = {s for r, s in project.sizes.items() if r.endswith(".jar")}
    jar_hashes = project.hashes_for(jar_sizes, caps.entry_bytes)
    project_jar_hashes = set(jar_hashes)
    listing = Listing()
    artifacts: list[str] = []
    deliverables: list[tuple[str, str, str]] = []      # (이름, 모듈 폴더, 경로)
    by_item_module: list[tuple[Item, str]] = []
    lib_module: list[tuple[tuple[str, str, int, str], str]] = []
    # EAR 모듈은 마지막에 읽는다. 같은 파일이면 그 파일을 만든 WAR, jar 모듈의 것으로 남는다
    plans = module_reads(root, sorted(modules, key=lambda m: (m.packaging == "ear", m.dir)), caps)
    ears = {m.dir for m in modules if m.packaging == "ear"}
    for plan in plans:
        mod = plan.mod
        listing.notes += plan.notes
        for o in plan.others:
            deliverables.append((o.name, mod.dir, f"{mod.dir}/target/{o.name}".lstrip("/")))
        for art in plan.files:
            artifacts.append(_art_rel(root, mod, art))
            start = len(listing.items)
            lib_start = len(listing.lib_copies)
            _Scanner(caps, own_keys, project_jar_hashes, listing,
                     project_class=lambda n: bool(project.java_source(n))).scan_file(art, art.name)
            by_item_module += [(it, mod.dir) for it in listing.items[start:]]
            lib_module += [(x, mod.dir) for x in listing.lib_copies[lib_start:]]
    if not artifacts and not deliverables:
        raise ArchiveError("the as-is build left no artifact in any module's target/")
    needed = {it.size for it, _m in by_item_module if it.sha256}
    hashes = project.hashes_for(needed, caps.entry_bytes)
    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()        # (모듈, 종류, 경로)
    listed: set[tuple[str, str]] = set()           # 어느 모듈에서든 이미 나온 (종류, 경로)
    ignored = dict(listing.ignored)
    built_by = _nested_owner(root, plans, listing)
    roots_of: dict[str, list[tuple[str, str, str]]] = {}
    by_key = {f"{m.group_id}:{m.artifact_id}": m.dir for m in modules}

    def roots_for(it: Item, mdir: str) -> list[str] | None:
        # 안에 든 jar의 클래스는 그 jar를 만든 모듈의 소스 폴더로 고른다. 그 모듈을 모르면 아무 파일도 대지 않는다
        if class_roots is None:
            return None
        keys = listing.nested.get(it.artifact) if "!" in it.artifact else None
        if it.artifact in built_by:
            return class_roots.get(built_by[it.artifact], [])
        if keys:
            mods = sorted({by_key[k] for k in keys if k in by_key})
            return class_roots.get(mods[0], []) if len(mods) == 1 else []
        return class_roots.get(mdir)

    java_rows: list[dict[str, Any]] = []
    for it, outer in by_item_module:
        kind = _kind_of(it)
        mdir = built_by.get(it.artifact, outer)
        at = (kind or "java", it.path)
        # EAR 안의 산출물을 어느 모듈이 만들었는지 모르면, 다른 모듈에서 이미 나온 항목은 그 모듈의 것이다
        again = (mdir, *at) in seen or (outer in ears and it.artifact not in built_by and at in listed)
        seen.add((mdir, *at))
        listed.add(at)
        if kind is None:
            ignored["java-source"] = ignored.get("java-source", 0) + 1
            # 클래스패스의 java 파일은 비교하지 않는다. 정규화가 읽도록 이름과 원래 파일만 따로 남긴다
            if not again:
                src = ""
                if it.sha256 and hashes.get(it.sha256):
                    src = min(hashes[it.sha256], key=lambda c: (not (not mdir or c.startswith(mdir + "/")),
                                                                not (c == it.path or c.endswith("/" + it.path)), c))
                java_rows.append({"kind": "java", "path": it.path, "artifact": it.artifact, "module": mdir,
                                  "size": it.size, "sha256": it.sha256, "source": src,
                                  **({"outer": outer} if outer != mdir else {})})
            continue
        if again:
            continue
        src = ""
        if kind == "class":
            # 같은 이름의 소스가 여럿이면 그 모듈의 원래 빌드가 컴파일하는 소스 폴더 아래의 파일이다
            src = project.java_source(it.path, roots_for(it, mdir))
        elif it.sha256 and hashes.get(it.sha256):
            # 같은 내용의 파일이 여럿이면 산출물을 만든 모듈 안, 경로 끝이 항목 경로와 같은 파일 순으로 고른다
            cands = sorted(hashes[it.sha256],
                           key=lambda c: (not (not mdir or c.startswith(mdir + "/")),
                                          not (c == it.path or c.endswith("/" + it.path)), c))
            src = cands[0]
        if not src and kind in ("resource", "page"):
            src = _source_by_path(root, mdir, kind, it.path, project, roots_of)
        row = {"kind": kind, "path": it.path, "artifact": it.artifact, "module": mdir,
               "size": it.size, "sha256": it.sha256, "source": src}
        if outer != mdir:
            row["outer"] = outer
        if it.names is not None:
            row["names"] = it.names
        if it.empty:
            row["empty"] = True
        if it.unread:
            row["unread"] = it.unread
        entries.append(row)
    for name, mdir, _p in deliverables:
        if ("deliverable", name) in listed:
            continue
        listed.add(("deliverable", name))
        entries.append({"kind": "deliverable", "path": name, "artifact": name, "module": mdir, "size": 0,
                        "sha256": "", "source": ""})
    ignored["third-party-jar"] = len(set(listing.third_party))
    notes = list(dict.fromkeys(listing.notes))
    if listing.unread:
        caps_hit = ", ".join(sorted({it.unread for it, _m in by_item_module if it.unread})) or "a cap"
        notes.append(f"{listing.unread} entries were listed by name only ({caps_hit})")
    if project.truncated:
        notes.append(f"the project holds more than {_MAX_WALK} files; sources were looked up among the first ones")
    out = {"artifacts": artifacts, "deliverables": [p for _n, _m, p in deliverables], "entries": entries,
           "third_party": sorted(set(listing.third_party)), "ignored": ignored, "notes": notes}
    if java_rows:
        out["java_sources"] = java_rows
    lib_rows: list[dict[str, Any]] = []
    for (path, sha, size, art), mdir in lib_module:
        if any(r["path"] == path and r["module"] == mdir for r in lib_rows):
            continue                                       # 같은 모듈의 다른 산출물이 다시 담고 있다. 처음 것이 남는다
        cands = jar_hashes.get(sha) or []
        if not cands:
            continue
        src = min(cands, key=lambda c: (not (not mdir or c.startswith(mdir + "/")),
                                        not (c == path or c.endswith("/" + path)), c))
        lib_rows.append({"kind": "lib", "path": path, "artifact": art, "module": mdir, "size": size, "sha256": sha,
                         "source": src})
    if lib_rows:
        out["lib_files"] = lib_rows
    return out


def _nested_owner(root: Path, plans: list[ModuleReads], listing: Listing) -> dict[str, str]:
    """다른 산출물 안에 든 프로젝트 jar와 war마다 그것을 만든 모듈의 폴더를 {안에 든 산출물: 폴더}로 반환한다.
    안에 든 파일은 담은 애플리케이션이 아니라 만든 모듈의 것이다. 이 구분이 없으면 라이브러리의 파일을 애플리케이션으로 옮긴다.
    만든 모듈을 하나로 정하지 못한 산출물은 넣지 않는다. 호출하는 쪽은 그 안의 파일을 담은 모듈의 것으로 본다.

    Decided by the bytes first (the nested archive is the file a module's build left in its `target/`), then by the
    coordinates of its `pom.properties` when they name exactly one module."""
    by_key: dict[str, set[str]] = {}
    by_size: dict[int, list[tuple[Path, str]]] = {}
    for plan in plans:
        by_key.setdefault(f"{plan.mod.group_id}:{plan.mod.artifact_id}", set()).add(plan.mod.dir)
        for f in plan.files:
            try:
                by_size.setdefault(f.stat().st_size, []).append((f, plan.mod.dir))
            except OSError:
                continue
    digests: dict[Path, str] = {}

    def digest(f: Path) -> str:
        if f not in digests:
            h = hashlib.sha256()
            try:
                with open(f, "rb") as fp:
                    for chunk in iter(lambda: fp.read(_CHUNK), b""):
                        h.update(chunk)
                digests[f] = h.hexdigest()
            except OSError:
                digests[f] = ""
        return digests[f]

    out: dict[str, str] = {}
    for label, keys in listing.nested.items():
        size, sha = listing.nested_sha.get(label, (0, ""))
        dirs = {d for f, d in by_size.get(size, []) if sha and digest(f) == sha}
        if len(dirs) != 1:
            dirs = {d for k in keys for d in by_key.get(k, ())}
        if len(dirs) == 1:
            out[label] = dirs.pop()
    return out


def _source_by_path(root: Path, mdir: str, kind: str, path: str, project: ProjectFiles,
                    roots_of: dict[str, list[tuple[str, str, str]]]) -> str:
    """내용으로 원래 파일을 찾지 못한 항목의 원래 파일을 경로로 찾는다. 후보가 정확히 하나일 때만 반환한다.
    산출물을 만든 모듈의 리소스 폴더나 웹 루트 아래에서 항목 경로와 같은 파일이 후보다."""
    if mdir not in roots_of:
        pom = f"{mdir}/pom.xml" if mdir else "pom.xml"
        roots_of[mdir] = maven_roots(root, pom)
    place = "cp" if kind == "resource" else "web"
    found: set[str] = set()
    for d, pl, target in roots_of[mdir]:
        if pl != place:
            continue
        rel = path
        if target:
            if not path.startswith(target.rstrip("/") + "/"):
                continue
            rel = path[len(target.rstrip("/")) + 1:]
        cand = f"{d}/{rel}" if d else rel
        if cand in project.sizes:
            found.add(cand)
    return found.pop() if len(found) == 1 else ""


# ------------------------------------------------------------------ 결과 산출물
@dataclass
class ResultIndex:
    """이관한 결과의 산출물을 합친 조회용 목록을 담는 클래스."""
    artifacts: list[str] = field(default_factory=list)
    cp_paths: set[str] = field(default_factory=set)
    cp_hashes: set[str] = field(default_factory=set)
    web_paths: set[str] = field(default_factory=set)
    web_hashes: set[str] = field(default_factory=set)
    has_web_xml: bool = False
    deliverables: set[str] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)
    cp_items: list[tuple[str, str]] = field(default_factory=list)     # (클래스패스 경로, sha256)
    web_items: list[tuple[str, str]] = field(default_factory=list)    # (WAR 루트 경로, sha256)
    modules: dict[str, ResultIndex] = field(default_factory=dict)     # 모듈 폴더마다 그 모듈의 산출물만 담은 목록

    def add(self, items: Iterable[Item]) -> None:
        """산출물에서 읽은 항목을 자리(클래스패스, 웹, web.xml)별 조회용 목록에 넣는다."""
        for it in items:
            if it.role == "cp":
                self.cp_items.append((it.path, it.sha256))
                self.cp_paths.add(it.path)
                if it.sha256:
                    self.cp_hashes.add(it.sha256)
                    if it.path.startswith(WEB_PREFIXES):
                        self.web_hashes.add(it.sha256)
            elif it.role == "web":
                self.web_items.append((it.path, it.sha256))
                self.web_paths.add(it.path)
                if it.sha256:
                    self.web_hashes.add(it.sha256)
            elif it.role == "descriptor":
                self.has_web_xml = True


def index_result(root: Path, modules: list[ModuleInfo], caps: Caps,
                 since: dict[str, float] | None = None, project: ProjectFiles | None = None) -> ResultIndex:
    """결과 트리의 모듈마다 산출물을 읽어 조회용 목록을 반환한다. 읽지 못한 산출물이 있으면 ArchiveError를 던진다.
    ``since``는 {빌드 대상 폴더: 마지막 빌드를 시작한 시각}이다. 그보다 오래된 산출물은 이번 빌드의 것이 아니라서 뺀다.

    A module belongs to the longest target folder that holds it ("" = the root holds every module)."""
    idx = ResultIndex()
    listing = Listing()
    own_keys = {f"{m.group_id}:{m.artifact_id}" for m in modules}

    def started(mod: ModuleInfo) -> float | None:
        owners = [k for k in since or {} if k in ("", ".") or mod.dir == k or mod.dir.startswith(k.rstrip("/") + "/")]
        return since[max(owners, key=len)] if since and owners else None

    for plan in module_reads(root, sorted(modules, key=lambda m: m.dir), caps, started):
        idx.notes += plan.notes
        # 읽은 산출물의 이름도 넣는다. 변환 전에는 이름만 남긴 산출물이 결과에서는 주 산출물일 수 있다
        idx.deliverables.update(p.name for p in plan.others + plan.files)
        start = len(listing.items)
        for art in plan.files:
            idx.artifacts.append(_art_rel(root, plan.mod, art))
            _Scanner(caps, own_keys, set(), listing,
                     project_class=(lambda n: bool(project.java_source(n))) if project is not None else None
                     ).scan_file(art, art.name)
        if plan.files:
            own = idx.modules[plan.mod.dir] = ResultIndex()
            own.add(listing.items[start:])
    idx.add(listing.items)
    idx.notes += list(dict.fromkeys(listing.notes))
    if listing.budget_hit:
        idx.notes.append(f"the result entries read after {listing.budget_hit} was used up are listed by name only")
    return idx


# ------------------------------------------------------------------ 산출물 안의 jar 목록
@dataclass
class JarEntry:
    """산출물 안에 든 jar 하나의 자리와 내용 해시를 담는 클래스."""
    path: str                 # 산출물 안 경로
    sha256: str               # 내용을 읽지 못했으면 빈 값이다. 이때는 어떤 파일의 사본인지 알 수 없다
    size: int
    keys: tuple[str, ...] = ()   # jar의 pom.properties에 적힌 g:a. 비어 있으면 pom.properties가 없는 jar다


@dataclass
class ArtifactJars:
    """산출물 하나와 그 안에 든 jar를 모두 담는 클래스."""
    artifact: str             # 트리 기준 경로. EAR 안의 WAR면 "바깥!안"
    module: str               # 산출물을 만든 모듈 폴더. 루트는 ""
    deployable: bool          # WAR이거나 Spring Boot 실행 파일이면 True
    jars: list[JarEntry] = field(default_factory=list)


def artifact_jars(root: Path, modules: Iterable[ModuleInfo], caps: Caps,
                  since: dict[str, float] | None = None) -> list[ArtifactJars]:
    """모듈마다 마지막 빌드의 산출물을 열어 안에 든 jar를 모두 나열한다. jar 파일을 지워도 되는지 정할 때 쓴다.
    모듈의 산출물을 읽지 못하거나 읽기 예산을 다 쓰면 ArchiveError를 던진다. 일부만 읽은 목록은 반환하지 않는다.
    이름만 남기는 그 밖의 산출물은 열 수 없으면 건너뛴다.

    Same choice of archives as `index_result` (`module_reads`, `since` = {target folder: start of its last build}) plus
    the other archives directly in `target/` (a Boot executable with a classifier, an assembly). A WAR inside an EAR is
    an artifact of its own, one level deep."""
    out: list[ArtifactJars] = []

    def started(mod: ModuleInfo) -> float | None:
        owners = [k for k in since or {} if k in ("", ".") or mod.dir == k or mod.dir.startswith(k.rstrip("/") + "/")]
        return since[max(owners, key=len)] if since and owners else None

    for plan in module_reads(root, sorted(modules, key=lambda m: m.dir), caps, started):
        for path in [*plan.files, *plan.others]:
            name = _art_rel(root, plan.mod, path)
            try:
                with open(path, "rb") as fp, _open_zip(fp, os.fstat(fp.fileno()).st_size, caps, name) as zf:
                    out += _jars_of(zf, name, plan.mod.dir, caps, depth=0)
            except (ArchiveError, OSError) as e:
                if path in plan.files or caps.exhausted():
                    raise ArchiveError(f"{name}: {e}") from e
                log.debug("packaging: %s not read: %s", name, e)
    return out


def _jars_of(zf: zipfile.ZipFile, name: str, module: str, caps: Caps, depth: int) -> list[ArtifactJars]:
    """열린 산출물 하나에 든 jar를 읽는다. 바로 안에 든 WAR는 따로 떼어 자기 목록으로 만든다."""
    reader = _Reader(caps)
    names = zf.namelist()
    art = ArtifactJars(name, module, name.lower().endswith(".war") or any(n.startswith("BOOT-INF/") for n in names))
    out = [art]
    for info in zf.infolist():
        low = info.filename.lower()
        if info.is_dir() or not low.endswith((".jar", ".war")):
            continue
        if low.endswith(".war"):
            if depth == 0:
                with tempfile.TemporaryFile() as tmp:
                    copied = 0
                    with zf.open(info) as src:
                        while chunk := src.read(_CHUNK):
                            copied += len(chunk)
                            caps.spent += len(chunk)
                            if copied > caps.archive_bytes or caps.exhausted():
                                raise ArchiveError(f"{name}!{info.filename}: over the read limits")
                            tmp.write(chunk)
                    with _open_zip(tmp, copied, caps, f"{name}!{info.filename}") as inner:
                        out += _jars_of(inner, f"{name}!{info.filename}", module, caps, depth=1)
            continue
        sha, _size, data = reader.read(zf, info, keep=True)
        if reader.budget_hit:
            raise ArchiveError(f"{name}: {reader.budget_hit} was used up")
        keys: tuple[str, ...] = ()
        if data is not None:
            try:
                with _open_zip(io.BytesIO(data), len(data), caps, info.filename) as inner_jar:
                    keys = tuple(_pom_props_keys(inner_jar))
            except ArchiveError as e:
                log.debug("packaging: %s", e)
        art.jars.append(JarEntry(info.filename, sha, info.file_size, keys))
    return out


# ------------------------------------------------------------------ 비교
def _is_jsp(path: str) -> bool:
    return path.lower().endswith(JSP_EXT)


def _places(kind: str, path: str, r: ResultIndex) -> list[tuple[str, str, str]]:
    """as-is 항목의 종류에 맞는 결과 산출물의 자리를 (자리, 경로, sha256) 목록으로 반환한다.
    페이지는 WAR 루트와 웹 접두사 아래, 리소스는 클래스패스다. JSP가 아닌 WEB-INF 아래 파일은 클래스패스도 본다."""
    if kind == "resource":
        return [("cp", p, h) for p, h in r.cp_items]
    if kind != "page":
        return []
    out = [("web", p, h) for p, h in r.web_items]
    if path.startswith("WEB-INF/") and not _is_jsp(path):
        out += [("cp", p, h) for p, h in r.cp_items]
    else:
        out += [("cp", p, h) for p, h in r.cp_items if p.startswith(WEB_PREFIXES)]
    return out


def _same_path_items(e: dict[str, Any], r: ResultIndex) -> set[tuple[str, str, str]]:
    """as-is 항목과 같은 상대 경로로 맞는 결과 항목을 (클래스패스나 웹, 경로, sha256) 집합으로 반환한다.
    비교를 시작할 때 먼저 모아 두고, 이 결과 항목은 위치가 바뀐 다른 as-is 항목의 짝으로 다시 쓰지 않는다.
    같은 경로가 없거나 클래스, web.xml이면 빈 집합이다."""
    kind, path = e.get("kind"), str(e.get("path") or "")
    # 같은 경로 규칙(``_found_by``)과 같은 기준인 cp_paths, web_paths로 판단한다
    if kind == "resource" and path in r.cp_paths:
        return {("cp", p, h) for p, h in r.cp_items if p == path}
    if kind == "page":
        web = {("web", p, h) for p, h in r.web_items if p == path and path in r.web_paths}
        return web | {("cp", p, h) for p, h in r.cp_items
                      if p in r.cp_paths and any(p == pre + path for pre in WEB_PREFIXES)}
    return set()


def _found_by(e: dict[str, Any], r: ResultIndex, web_xml_registered: bool,
              final_files: dict[str, list[tuple[Any, ...]]], credited: set[tuple[str, str, str]],
              web_xml_replaced: frozenset[str] = frozenset(), replaced_files: frozenset[str] = frozenset()) -> str:
    """as-is 항목을 결과 산출물에서 찾은 방법(path, moved, content, registered)을 반환한다. 못 찾으면 빈 문자열이다.
    - path: 같은 상대 경로가 그 종류의 자리에 있다
    - moved: 원래 프로젝트 파일을 따라간다. 그 파일에서 온 최종 파일을 결과가 같은 내용이나
      Maven이 그 파일을 넣는 자리(``mapped_paths``)에 담고 있다
    - content: 원래 파일을 모를 때만 같은 내용을 찾는다
    moved와 content에서 결과 항목 하나는 as-is 항목 하나에만 쓴다"""
    kind, path, sha = e.get("kind"), str(e.get("path") or ""), str(e.get("sha256") or "")
    if kind == "class":
        return "path" if path in r.cp_paths else ""
    up = bool(replaced_files) and _rel(str(e.get("source") or "")) in replaced_files
    if kind == "descriptor":
        if r.has_web_xml:
            return "path"
        if web_xml_registered or up or (web_xml_replaced and _rel(str(e.get("source") or "")) in web_xml_replaced):
            # 전체 이관이 등록을 옮겼거나, 이번 업그레이드가 바로 이 web.xml을 지우고 Spring Boot 설정으로 바꿨다
            return "registered"
        return "empty" if e.get("empty") else ""
    if up:
        # 이번 업그레이드가 Spring Boot 설정을 쓴 뒤 일부러 지운 파일이다. 결과에 있으면 그 규칙으로 찾은 것이다
        return _found_by(e, r, web_xml_registered, final_files, credited, web_xml_replaced) or FOUND_BY_REPLACED
    if kind == "deliverable":
        return "path" if path in r.deliverables else ""
    if kind == "resource" and path in r.cp_paths:
        return "path"
    if kind == "page" and (path in r.web_paths or any(p + path in r.cp_paths for p in WEB_PREFIXES)):
        return "path"
    places = _places(str(kind), path, r)
    source = str(e.get("source") or "")
    if source:
        for item in final_files.get(source, []):
            fsha = item[1]
            mapped = set(item[2]) if len(item) > 2 else set()
            for place, p, h in places:
                if (place, p, h) in credited:
                    continue
                if (fsha and h == fsha) or (place, p) in mapped:
                    credited.add((place, p, h))
                    return "moved"
        return ""
    if not sha:
        return ""
    for place, p, h in places:
        if h == sha and (place, p, h) not in credited:
            credited.add((place, p, h))
            return "content"
    return ""


def _folder(e: dict[str, Any]) -> str:
    """빠진 항목을 묶어 보여 줄 폴더를 반환한다. 원래 파일의 폴더이고, 원래 파일을 모르면 모듈 폴더다."""
    src = str(e.get("source") or "")
    if src:
        return posixpath.dirname(src) or "."
    return str(e.get("module") or ".")


def _bounded(missing: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """빠진 항목을 상한까지 고른다. 종류와 폴더의 묶음마다 하나씩 돌아가며 골라서 모든 묶음이 보이게 한다."""
    if len(missing) <= limit:
        return missing
    groups: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for e in missing:
        k = (KINDS.index(e["kind"]) if e.get("kind") in KINDS else len(KINDS), _folder(e))
        groups.setdefault(k, []).append(e)
    for v in groups.values():
        v.sort(key=lambda x: str(x.get("path")))
    picked: list[dict[str, Any]] = []
    i = 0
    while len(picked) < limit:
        took = False
        for k in sorted(groups):
            if i < len(groups[k]) and len(picked) < limit:
                picked.append(groups[k][i])
                took = True
        if not took:
            break
        i += 1
    return picked


# 빈 정의를 Java 설정으로 옮기고 지운 XML 항목을 찾은 방법 칸에 쓰는 말
FOUND_BY_MOVED = "moved-to-java"


def _rel(path: str) -> str:
    """트리 기준 경로를 비교할 수 있는 모양(슬래시, 앞의 ``./`` 없음)으로 바꾼다. 빈 경로는 빈 문자열이다."""
    p = str(path or "").strip().replace("\\", "/")
    return posixpath.normpath(p).lstrip("/") if p else ""


def upgrade_replaced_web_xml(upgrade: Any) -> frozenset[str]:
    """이번 실행의 프레임워크 업그레이드가 지우고 Spring Boot 설정으로 바꾼 ``web.xml``의 경로를 반환한다.
    산출물 비교가 이 web.xml을 결과에서 빠진 파일로 세지 않도록 호출한다.
    업그레이드가 적용되지 않았거나 지운 web.xml이 없으면 빈 집합이고, 결과에 없는 web.xml은 빠진 파일로 센다.

    `upgrade` is `RunReport.upgrade` (`UpgradeInfo`) or None. Only a record with `upgraded` true counts (a skipped
    upgrade has `upgraded=False`; a failed or rolled-back one leaves no record), and only its `removed` rows whose
    file name is `web.xml`: the upgrade removes a `web.xml` only after its web plan wrote what replaces it (the
    application class, `application.properties`, the registrations of `web_xml`). Paths are tree-relative, as the
    as-is listing's `source` is. docs/INTERFACES.md "v2.1z-ea"."""
    if upgrade is None or not bool(getattr(upgrade, "upgraded", False)):
        return frozenset()
    rows = [_rel(str(x)) for x in list(getattr(upgrade, "removed", None) or []) if x]
    return frozenset(r for r in rows if r and posixpath.basename(r) == "web.xml")


FOUND_BY_REPLACED = "replaced-by-upgrade"


def upgrade_replaced_files(upgrade: Any) -> frozenset[str]:
    """이번 실행의 프레임워크 업그레이드가 대신할 설정을 쓴 뒤 지운 파일(web.xml, dispatcher XML)의 경로를 반환한다.
    산출물 비교와 인수인계 안내가 이 파일들을 잃어버린 파일이 아니라 일부러 바꾼 파일로 다룬다.
    업그레이드가 적용되지 않았거나 지운 파일이 없으면 빈 집합이다.

    Every `removed` row of an applied `UpgradeInfo` (the upgrade removes a file only after writing what replaces
    it); `upgrade_replaced_web_xml` is the `web.xml` part of the same rows. Tree-relative paths."""
    if upgrade is None or not bool(getattr(upgrade, "upgraded", False)):
        return frozenset()
    return frozenset(r for r in (_rel(str(x)) for x in list(getattr(upgrade, "removed", None) or []) if x) if r)


def _judged_alone(entries: list[dict[str, Any]], result: ResultIndex) -> set[str]:
    """여러 모듈이 같은 경로로 담은 항목을 결과의 같은 모듈 산출물에서 찾아야 하는 모듈 폴더를 반환한다.
    모든 산출물을 합쳐서만 보면 한 모듈이 그 파일을 잃어도 다른 모듈의 것이 대신 맞아서 드러나지 않는다.
    빈 집합이면 같은 경로를 두 모듈이 담은 적이 없거나 이관이 모듈을 나누고 합친 것이고, 합친 목록에서 찾는다.

    A module counts when the result has an artifact of the same folder and every entry only that module held, as far as
    the result holds it at its path at all, is in that artifact (at least one): the run kept the module's content."""
    holders: dict[tuple[str, str], set[str]] = {}
    for e in entries:
        holders.setdefault((str(e.get("kind")), str(e.get("path"))), set()).add(str(e.get("module") or ""))
    shared = {m for ms in holders.values() if len(ms) > 1 for m in ms}
    kept: dict[str, bool] = {}
    for e in entries:
        m, kind, path = str(e.get("module") or ""), str(e.get("kind")), str(e.get("path") or "")
        if m not in shared or m not in result.modules or kind not in ("class", "resource", "page") \
                or len(holders[(kind, path)]) > 1:
            continue
        own = result.modules[m]
        if path in result.cp_paths if kind == "class" else _same_path_items(e, result):
            here = path in own.cp_paths if kind == "class" else bool(_same_path_items(e, own))
            kept[m] = kept.get(m, True) and here
    return {m for m, ok in kept.items() if ok}


def compare(asis: dict[str, Any], result: ResultIndex, *, web_xml_registered: bool = False,
            max_listed: int = 200, mode: str = "", evidence: list[str] | None = None,
            final_files: dict[str, list[tuple[Any, ...]]] | None = None,
            found_by: list[dict[str, str]] | None = None,
            accounted: Mapping[str, Sequence[str]] | None = None,
            web_xml_replaced: Iterable[str] | None = None,
            replaced_files: Iterable[str] | None = None) -> PackagingCheck:
    """변환 전 목록과 결과 산출물을 비교해 기록을 반환한다. 빠진 것이 있으면 state는 missing, 없으면 ok다.
    ``final_files``는 {원래 프로젝트 파일: [(최종 파일, sha256, 산출물 안 (자리, 경로) 목록)]}다.
    읽지 못한 항목을 어느 규칙으로도 찾지 못하면 빠졌다고 하지 않고 ``uncompared``로 센다. ``found_by``를 주면 찾은 항목마다
    찾은 방법을 담는다(기록용, 보고서에는 넣지 않는다).

    `missing` is bounded by `max_listed` (`_bounded`), sorted by kind, folder and path; `counts[kind]` has the
    totals for every kind the as-is artifacts held. Entries with a source are judged before the ones without, so
    the content rule's one-credit-per-result-entry never takes a result file a source-backed entry follows to.
    An entry several modules packaged at the same path is looked for in each module's own result artifact when the run
    kept that module (`_judged_alone`), else in the union.
    `accounted` = {as-is source: Java class paths}: the XML files the bean-definitions step deleted on purpose after
    moving their definitions to Java configuration (docs/INTERFACES.md "v2.1z-dv"). An entry whose `source` is
    there is neither missing nor found: `counts[kind]["accounted"]` (the key exists only when above 0) and
    `found_by` with `by = FOUND_BY_MOVED`. Without `accounted` the record is what it was.
    `web_xml_replaced` = the as-is `web.xml` paths this run's framework upgrade removed and replaced
    (`upgrade_replaced_web_xml`): a `descriptor` entry whose `source` is one of them is found `registered`, as
    with `web_xml_registered`, but per file: another module's `web.xml` is still compared. Without it the record
    is what it was (docs/INTERFACES.md "v2.1z-ea"). `replaced_files` (`upgrade_replaced_files`) extends the same
    rule to every file the upgrade removed after writing its replacement: an entry of any kind but `class` whose
    `source` is one of them is found (`by = FOUND_BY_REPLACED`, a `web.xml` `registered`); other files are still
    compared."""
    counts: dict[str, dict[str, int]] = {}
    gone = {str(k) for k in (accounted or {}) if k}
    replaced = frozenset(r for r in (_rel(str(x)) for x in (web_xml_replaced or ())) if r)
    replaced_all = frozenset(r for r in (_rel(str(x)) for x in (replaced_files or ())) if r)
    missing: list[dict[str, Any]] = []
    uncompared: list[dict[str, Any]] = []
    credited_in: dict[str | None, set[tuple[str, str, str]]] = {None: set()}     # None은 합친 목록이다
    entries = list(asis.get("entries") or [])
    alone = _judged_alone(entries, result)
    holders: dict[tuple[str, str], set[str]] = {}
    for e in entries:
        holders.setdefault((str(e.get("kind")), str(e.get("path"))), set()).add(str(e.get("module") or ""))
    # 목록을 만든 빌드에 컴파일 오류가 있었으면 클래스가 빠졌거나 모자랄 수 있다. 클래스는 비교하지 않는다
    no_classes = asis.get("compile_error") is not None
    if no_classes:
        counts["class"] = {"asis": 0, "found": 0, "missing": 0}
    # 같은 경로 규칙은 제한 없이 먼저 정한다. 그 규칙이 맞춘 결과 항목은 다른 항목의 moved, content에 쓰지 않는다
    for e in entries:
        credited_in[None].update(_same_path_items(e, result))
        m = str(e.get("module") or "")
        if m in alone:
            credited_in.setdefault(m, set()).update(_same_path_items(e, result.modules[m]))
    same_file: dict[tuple[str, ...], str] = {}     # 합친 목록에서 이미 찾은 (종류, 경로, 원래 파일, 내용)과 찾은 방법
    for e in sorted(entries, key=lambda x: not x.get("source")):
        kind = str(e.get("kind") or "")
        mod = str(e.get("module") or "")
        place = mod if mod in alone and len(holders[(kind, str(e.get("path")))]) > 1 else None
        c = counts.setdefault(kind, {"asis": 0, "found": 0, "missing": 0})
        c["asis"] += 1
        if gone and str(e.get("source") or "") in gone:
            # 빈 정의를 Java 설정으로 옮기고 일부러 지운 XML이다. 빠진 것도 찾은 것도 아니다
            c["accounted"] = c.get("accounted", 0) + 1
            if found_by is not None:
                found_by.append({"kind": kind, "path": str(e.get("path") or ""), "by": FOUND_BY_MOVED})
            continue
        same = (kind, str(e.get("path")), str(e.get("source") or ""), str(e.get("sha256") or ""))
        by = same_file.get(same, "") if place is None else ""
        if not by:
            by = _found_by(e, result if place is None else result.modules[place], web_xml_registered,
                           final_files or {}, credited_in[place], replaced, replaced_all)
            if place is None and by in ("moved", "content"):
                same_file[same] = by               # 두 모듈이 함께 담던 파일 하나는 결과의 파일 하나로 맞춘다
        if by:
            c["found"] += 1
            if found_by is not None:
                found_by.append({"kind": kind, "path": str(e.get("path") or ""), "by": by})
        elif no_classes and kind == "class":
            c["uncompared"] = c.get("uncompared", 0) + 1
        elif e.get("unread") and kind in ("resource", "page", "descriptor"):
            # 읽지 못한 항목은 비교한 것이 아니다. 빠졌다고 하지 않는다
            c["uncompared"] = c.get("uncompared", 0) + 1
            uncompared.append(e)
        else:
            c["missing"] += 1
            missing.append(e)
    listed = _bounded(missing, max(1, int(max_listed)))
    listed.sort(key=lambda e: (KINDS.index(e["kind"]) if e.get("kind") in KINDS else 9, _folder(e), str(e.get("path"))))
    ign = asis.get("ignored") or {}
    notes: list[str] = []
    parts = [f"{ign[k]} {label}" for k, label in (("metadata", "manifest / Maven metadata entries"),
                                                  ("java-source", "Java source files on the classpath"),
                                                  ("third-party-jar", "third-party library jars"),
                                                  ("nested-two-levels", "archives two levels down"))
             if ign.get(k)]
    if parts:
        notes.append("not compared: " + ", ".join(parts))
    if len(missing) > len(listed):
        notes.append(f"{len(missing)} missing, {len(listed)} listed")
    if uncompared:
        caps = ", ".join(sorted({str(e.get("unread")) for e in uncompared}))
        notes.append(f"{len(uncompared)} entries were not compared (listed by name only: {caps})")
    notes += [n for n in (asis.get("notes") or []) + result.notes if n not in notes]
    if asis.get("compile_unreadable"):
        notes.append("whether the as-is build compiled was decided by its log alone for "
                     f"{len(asis['compile_unreadable'])} module(s) whose output folders could not be read")
    order = {k: i for i, k in enumerate(KINDS)}
    state, why = ("missing", "") if missing else (("unknown", unknown_why(UNKNOWN_PARTIAL, str(len(uncompared))))
                                                  if uncompared else ("ok", ""))
    if no_classes:
        # "빠졌다", "모두 있다"는 비교한 것에만 말한다. 클래스를 비교하지 않았으니 ok가 아니다
        err = str(asis.get("compile_error") or "")
        nc = [x for x in asis.get("compile_no_class") or [] if isinstance(x, (list, tuple)) and len(x) == 2]
        if err:
            tail = f"; first error: {err}"
        elif nc:
            tail = (f"; no class file from module `{nc[0][0]}` ({int(nc[0][1])} Java source(s))"
                    + (f" (+{len(nc) - 1} more module(s))" if len(nc) > 1 else ""))
        else:
            tail = ""
        why = (UNKNOWN_CLASSES + f"{asis.get('compile_jdk') or ''}" + tail)[:600]
        state = "missing" if missing else "unknown"
    elif asis.get("classes_elsewhere"):
        # 컴파일은 했다. 그 모듈의 클래스는 원래 산출물에 없어서 비교하지 않았다
        el = [x for x in asis.get("classes_elsewhere") or [] if isinstance(x, (list, tuple)) and x]
        why = (UNKNOWN_ELSEWHERE + f"`{el[0][0]}` were not compared: the original build compiled them, but the "
               "artifacts it packaged hold none of them" + (f" (+{len(el) - 1} more module(s))" if len(el) > 1 else ""))
        state = "missing" if missing else "unknown"
    elif not entries:
        state, why = "unknown", UNKNOWN_EMPTY
    return PackagingCheck(
        state=state, why=why, mode=mode, evidence=list(evidence or []),
        asis_artifacts=list(asis.get("artifacts") or []), result_artifacts=list(result.artifacts),
        counts={k: counts[k] for k in sorted(counts, key=lambda k: order.get(k, 9))},
        missing=[PackagedEntry(kind=str(e.get("kind")), path=str(e.get("path")), artifact=str(e.get("artifact") or ""),
                               module=str(e.get("module") or ""), source=str(e.get("source") or "")) for e in listed],
        notes=notes[:50])


# ------------------------------------------------------------------ 변환 전 목록 읽기(재구성용)
LISTING_MAX_BYTES = 64 * 1024 * 1024


def load_asis_listing(run_dir: Any) -> dict[str, Any] | None:
    """실행 폴더의 변환 전 산출물 목록(``logs/asis-artifacts.json``)을 읽어 반환한다.
    파일이 없거나, 너무 크거나, 읽지 못하거나, 모양이 다르면 None을 반환한다. 예외는 던지지 않는다."""
    try:
        p = Path(run_dir) / "logs" / ASIS_FILE
        if not p.is_file() or p.stat().st_size > LISTING_MAX_BYTES:
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001 - 목록이 없으면 판단할 근거가 없는 것으로 본다
        log.debug("as-is listing not read: %s: %s", type(e).__name__, e)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        return None
    return data


def declared_entry(listing: dict[str, Any] | None, location: str, *, web_xml: str = "") -> dict[str, Any] | None:
    """web.xml이 선언한 컨텍스트 위치에 해당하는 변환 전 WAR의 항목을 반환한다. 정할 수 없으면 None이다.
    - ``/WEB-INF/classes/<p>``: WAR 자신의 클래스패스 항목 ``<p>``
    - ``classpath:<p>``: WAR에 든 클래스패스 항목 ``<p>``(WAR 안 jar 포함)
    - 그 밖의 ``/<p>``: WAR의 웹 항목 ``<p>``
    와일드카드, ``${…}``, ``file:``이나 URL 위치는 정하지 않는다.
    여러 WAR에 같은 항목이 있으면 ``web_xml``(as-is 경로)이 있는 모듈이 만든 산출물의 항목을 고른다."""
    if not listing:
        return None
    loc = (location or "").strip()
    if not loc or "${" in loc or "*" in loc or "?" in loc:
        return None
    low = loc.lower()
    if low.startswith(("file:", "http:", "https:", "jar:")):
        return None
    if low.startswith(("classpath:", "classpath*:")):
        kind, path, own = "resource", loc.split(":", 1)[1].lstrip("/"), False
    else:
        path = posixpath.normpath(loc.lstrip("/")) if loc.lstrip("/") else ""
        if path.startswith("WEB-INF/classes/"):
            kind, path, own = "resource", path[len("WEB-INF/classes/"):], True
        else:
            kind, own = "page", True
    if not path or path.startswith(".."):
        return None
    hits: list[dict[str, Any]] = []
    for e in listing.get("entries") or []:
        if not isinstance(e, dict) or e.get("kind") != kind or e.get("path") != path:
            continue
        chain = str(e.get("artifact") or "").split("!")
        if (own and chain[-1].lower().endswith(".war")) or (not own and any(x.lower().endswith(".war")
                                                                             for x in chain)):
            hits.append(e)
    if not hits:
        return None

    def owns(e: dict[str, Any]) -> int:
        m = str(e.get("outer", e.get("module")) or "")     # 안에 든 jar의 항목은 그 jar를 담은 WAR의 모듈로 고른다
        return len(m) + 1 if web_xml and (not m or web_xml.startswith(m + "/")) else 0

    return max(hits, key=owns)
