"""모듈 밖 폴더에서 산출물을 만드는 모듈을, 원래 산출물 목록을 따라 표준 Maven 폴더로 옮기는 모듈.

The listing is `<run dir>/logs/asis-artifacts.json` (`sbmig.analyze.packaged.list_asis`): every entry names the
project file it came from (`source`). This module only plans, edits, compares and words; the orchestrator
(`sbmig.loop.normalize_step`) applies the plan, commits, rebuilds the as-is artifact in a copy and undoes
everything when the proof fails. Rules (docs/INTERFACES.md "v2.1z-da"):
* a candidate is a module M with a main artifact and at least one class / resource / page / descriptor entry whose
  source is a project file outside M, not inside another module that builds an artifact, not kept outside the build;
* the source of a class is the file under a source root M's as-is build compiles (`compiled_source_roots`); several
  candidate files and not exactly one under those roots: no normalisation;
* targets: `src/main/java/<package path>/<Name>.java`, `src/main/resources/<entry path>`,
  `src/main/webapp/<entry path>`, `src/main/webapp/WEB-INF/web.xml`; a source with several entries is moved for the
  entry that carries its file name and copied for the others; a file of M at a target that differs is replaced;
* the pom of M loses what READ from outside, judged on resolved values (`${basedir}`, chained properties of M's pom,
  its parents in the tree and the as-is effective properties, Ant `<property>` values of the same target; anything
  still unresolved is not judged): compiler executions (their own settings carried to the plugin level, a conflict
  refuses; their includes / excludes are never carried, they only filtered the removed folders), antrun executions whose tasks read outside (whole), build-helper executions, `<sourceDirectory>`,
  `<resource>`, war `warSourceDirectory` / `webResources` / `webXml`; with a removed compiler execution the
  `default-compile` / `default-testCompile` switched off by `<phase>none</phase>`; then the properties only those
  used and a plugin entry this left empty. An antrun execution that only WRITES outside stays. Profiles and
  `pluginManagement` are not edited. When the edited pom still reaches outside, no normalisation;
* a plugin-level compiler setting the removed execution sets to another value takes that value when no compiler
  execution other than the switched-off defaults stays (else refused); `basedir` is a path, dropped;
  `default-resources` switched off comes back when the plan places a file under `src/main/resources`;
* `.java` files on the classpath (`java_sources` of the listing): a copy whose class the same artifact holds is not
  carried and is recorded (`source_copies`); one without a class is an ordinary resource entry (`with_java`);
* a removed antrun task that copied from outside into a folder another module's pom reads (`other_module_inputs`)
  is named with the entries it fed (`fed_entries`), not counted as done by the standard build;
* the proof is two-way (`proof_compare`): nothing lost, nothing changed (classes by their bytes too), nothing added;
  a few differences are kept (`few_differences`), counted per kind, never in a file the application is wired from
  (`wiring_check`);
* a `<systemPath>` of M's pom that names a moved file gets the file's new place (`follow_system_paths`, `edit_pom`);
  a file that another pom, a parent of M or a profile of M names the same way is copied, the original stays;
* a proof build that stops in the EAR plugin of a module of another packaging is tried once more without that plugin's
  executions (`stopped_in_ear`, `drop_ear`): the copy that filled the EAR's work folder went with the removed execution;
* the listing has one row per module that packaged an entry, so a file two modules package is refused, and an entry of
  a library jar belongs to the module that built the jar, not to the application that bundles it.
Project files are untrusted: bounded reads, no entity resolution, no path leaves the project root, never raises
out of `plan_normalization` / `edit_pom` except `Refused` (a bad file becomes the refusal line).
"""
from __future__ import annotations

import functools
import logging
import os
import posixpath
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sbmig.analyze.packaged import CONFIG_EXT

log = logging.getLogger("sbmig.restructure.normalize")

NORMALIZED_FLAG = "layout-normalized"            # 모듈 밖 폴더의 파일을 모듈로 옮겼고 원래 산출물이 같음을 확인했다
NOT_NORMALIZED_FLAG = "layout-not-normalized"    # 옮겨 보았지만 원래 산출물이 달라져 모두 되돌렸다
DIFFERS_FLAG = "layout-differs"                  # 옮긴 채로 두었지만 다시 만든 원래 산출물에 다른 항목이 있다
DONE_PREFIX = "layout normalized: "
NOT_PREFIX = "layout not normalized: "
COMMIT_MESSAGE = "normalize: {module} builds from its own folders"
EAR_COMMIT_MESSAGE = "normalize: {module} no longer assembles its EAR"
STOPPED_NOTE = ("a complete run builds the original artifact first and may move the sources of a module that builds "
                "from folders outside itself into the module's standard folders before migrating; this run stopped "
                "before that point")

KINDS = ("class", "resource", "page", "descriptor")
STANDARD = {"class": "src/main/java", "resource": "src/main/resources", "page": "src/main/webapp",
            "descriptor": "src/main/webapp"}
_PROP_RE = re.compile(r"\$\{([^}]+)\}")
_PKG_RE = re.compile(r"^\s*package\s+([A-Za-z_$][\w$]*(?:\s*\.\s*[A-Za-z_$][\w$]*)*)\s*;", re.MULTILINE)
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT = re.compile(r"//[^\n]*")
JAVA_READ_MAX = 256 * 1024
POM_READ_MAX = 8 * 1024 * 1024
LINE_LIMIT = 480                                  # 인수인계 한 줄의 길이 상한. 영어 보고서의 목록이 500자에서 자른다
# antrun 작업의 경로 속성. 읽는 쪽과 쓰는 쪽을 나눈다
# 읽는 쪽: <ant>/<subant>의 antfile과 dir, <property file>/<loadproperties srcfile>/<import file>, classpath와
# <classpath>/<pathelement>의 location과 path(여러 경로), 그 밖의 원본 경로 속성이다
_ANT_READ_ATTRS = ("file", "dir", "src", "srcdir", "basedir", "webxml", "location", "manifest", "includesfile",
                   "antfile", "srcfile", "classpath", "path")
_ANT_LIST_ATTRS = ("classpath", "path")           # 경로 여러 개를 ; 나 : 로 이은 속성
_ANT_WRITE_ATTRS = ("todir", "tofile", "destfile", "destdir", "dest")
_ANT_PATH_ATTRS = _ANT_READ_ATTRS + _ANT_WRITE_ATTRS
_ANT_WRITE_TASKS = ("mkdir", "delete", "touch")   # 이 작업의 경로는 모두 쓰는 쪽이다
_COMPILER = "maven-compiler-plugin"
_ANTRUN = "maven-antrun-plugin"
_HELPER = "build-helper-maven-plugin"
_WAR = "maven-war-plugin"
_EAR = "maven-ear-plugin"
# 지운 컴파일 실행에서 플러그인 수준으로 옮기지 않는 설정(파일 거르기 설정과 경로 설정)
_COMPILER_FILTERS = ("includes", "excludes", "testIncludes", "testExcludes")
_COMPILER_PATH_SETTINGS = ("compileSourceRoots", "outputDirectory", "generatedSourcesDirectory",
                           "generatedTestSourcesDirectory", "testCompileSourceRoots", "basedir")
_RESOURCES = "maven-resources-plugin"
# 플러그인 수준에 쓸 때 속성 참조를 풀린 값으로 쓰는 컴파일러 수준 설정. 레시피가 이 값을 release로 바꾸며 속성은 그대로 둔다
_COMPILER_LEVELS = ("source", "target", "release", "testSource", "testTarget", "testRelease")


class Refused(Exception):
    """정규화를 하지 않는 이유 한 줄을 담는 예외. 호출한 쪽은 그 줄을 인수인계에 남긴다."""


@dataclass
class Move:
    """파일 하나를 옮기거나 복사하는 계획 한 줄을 담는 클래스."""
    op: str                     # move | copy
    source: str                 # 올린 프로젝트 기준 경로
    target: str
    kind: str                   # 목록 항목의 종류
    entry: str                  # 목록 항목의 경로(산출물 안)
    source_root: str            # 같은 줄로 묶어 알릴 원래 폴더
    target_root: str
    tail: str = ""              # 원래 폴더 아래의 경로. 결과 트리의 폴더를 정할 때 쓴다


@dataclass
class Plan:
    """모듈 하나의 정규화 계획을 담는 클래스."""
    module: str
    artifact: str
    moves: list[Move] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)     # 덮어쓸 모듈 파일(내용이 산출물과 다르다)
    already: list[str] = field(default_factory=list)      # 같은 내용이 이미 그 자리에 있는 대상
    tops: list[str] = field(default_factory=list)         # 원래 파일이 있던 최상위 폴더
    hidden: list[str] = field(default_factory=list)       # git이 추적하지 않아 옮기지 않고 복사하는 원래 파일
    kept: list[str] = field(default_factory=list)         # 고치지 않는 systemPath가 가리켜 옮기지 않고 복사하는 원래 파일

    @property
    def moved(self) -> list[Move]:
        """원래 폴더에서 모듈의 표준 폴더로 옮길 파일만 반환한다."""
        return [m for m in self.moves if m.op == "move"]

    @property
    def copied(self) -> list[Move]:
        """복사할 파일만 반환한다. 산출물의 여러 곳에 들어가던 파일, 산출물에서 이름이 바뀌던 파일,
        git이 추적하지 않는 파일(``hidden``), 고치지 않는 systemPath가 가리키는 파일(``kept``)이다."""
        return [m for m in self.moves if m.op == "copy"]


@dataclass
class Removal:
    """pom에서 지운 것 하나와 그것이 하던 일을 담는 클래스.
    ``taken``은 이제 표준 빌드가 모듈의 표준 폴더에서 하는 일, ``gone``은 더는 하지 않는 작업이다."""
    what: str                   # 한 줄 설명(경로는 코드 표기)
    kind: str                   # execution | element | property | plugin | switch
    label: str = ""             # `plugin` execution `id` (phase …)
    taken: list[str] = field(default_factory=list)
    gone: list[str] = field(default_factory=list)
    carried: list[str] = field(default_factory=list)      # 플러그인 수준으로 옮긴 컴파일러 설정
    dropped: list[str] = field(default_factory=list)      # 옮기지 않고 버린 파일 거르기 설정
    overridden: list[str] = field(default_factory=list)   # 지운 실행의 값으로 바꾼 플러그인 수준 컴파일러 설정
    values: dict[str, str] = field(default_factory=dict)  # 속성 참조 대신 풀린 값으로 쓴 컴파일러 수준 설정

    def as_dict(self) -> dict[str, Any]:
        """실행 기록에 저장할 dict로 바꾼다. 인수인계 줄은 실행 끝에 이 기록으로 만든다."""
        out = {"what": self.what, "kind": self.kind, "label": self.label, "taken": list(self.taken),
               "gone": list(self.gone), "carried": list(self.carried), "dropped": list(self.dropped)}
        if self.overridden:
            out["overridden"] = list(self.overridden)
        if self.values:
            out["values"] = dict(self.values)
        return out


@dataclass
class PomEdit:
    """정규화한 pom의 새 내용과 지운 것을 담는 클래스. ``stopped_roots``는 지운 것이 컴파일하던 소스 폴더다.
    ``stopped_filters``는 그 폴더마다 지운 실행의 (includes, excludes) 패턴이다."""
    data: bytes
    removals: list[Removal] = field(default_factory=list)
    stopped_roots: list[str] = field(default_factory=list)
    stopped_filters: dict[str, tuple[list[str], list[str]]] = field(default_factory=dict)
    fed: list[dict[str, str]] = field(default_factory=list)   # 지운 실행이 다른 모듈이 읽는 폴더에 넣던 파일
    system_paths: int = 0                                 # 옮긴 파일의 새 자리로 바꾼 systemPath의 수


# ------------------------------------------------------------------ 경로
def _inside(path: str, folder: str) -> bool:
    """경로가 폴더이거나 그 아래면 True를 반환한다. 폴더가 빈 문자열이면 프로젝트 루트라서 항상 True다."""
    return not folder or path == folder or path.startswith(folder + "/")


def cs(name: object) -> str:
    """이름 하나를 Markdown 코드 표기로 감싼다. 이름에 백틱이 있으면 가장 긴 백틱 묶음보다 긴 울타리로 감싼다.
    이름이 백틱으로 시작하거나 끝나면 울타리 안쪽에 빈칸을 둔다."""
    s = str(name)
    if "`" not in s:
        return f"`{s}`"
    fence = "`" * (max(len(x) for x in re.findall(r"`+", s)) + 1)
    pad = " " if s.startswith("`") or s.endswith("`") else ""
    return f"{fence}{pad}{s}{pad}{fence}"


def _safe_rel(path: str) -> str | None:
    """산출물 목록에서 읽은 경로를 정리해 반환한다.
    빈 경로이거나, 절대 경로이거나, 프로젝트 안의 파일을 가리키지 않으면 None이고, 쓰지 않는다."""
    p = str(path or "").replace("\\", "/")
    if not p or p.startswith("/") or re.match(r"^[A-Za-z]:", p):
        return None
    n = posixpath.normpath(p)
    if n == "." or n.startswith("../") or n == "..":
        return None
    return n


def _top_of(source: str, module: str) -> str:
    """옮긴 파일이 원래 있던 폴더 가운데 모듈과 갈라지는 첫 폴더를 반환한다(``DEV``, ``APP/common``).
    그 폴더에 옮기지 않고 남은 파일이 있는지 담당 팀에 폴더 단위로 알릴 때 쓴다."""
    sp, mp = source.split("/"), module.split("/") if module else []
    i = 0
    while i < len(sp) - 1 and i < len(mp) and sp[i] == mp[i]:
        i += 1
    return "/".join(sp[: i + 1]) if i < len(sp) - 1 else posixpath.dirname(source) or source


def _strip_tail(path: str, tail: str) -> str:
    """파일 경로에서 산출물 안의 경로(``tail``)를 떼어 원래 폴더를 구한다. 끝이 다르면 파일이 있는 폴더를 반환한다."""
    return path[: -len(tail)].rstrip("/") if tail and path.endswith("/" + tail) else posixpath.dirname(path)


def read_package(path: Path) -> str | None:
    """java 소스의 ``package`` 선언을 반환한다. 선언이 없으면 빈 문자열, 읽지 못하면 None이다.
    파일 앞의 UTF-8 BOM은 건너뛴다."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(JAVA_READ_MAX)
    except OSError:
        return None
    text = raw.decode("utf-8", errors="replace").lstrip("﻿")
    text = _LINE_COMMENT.sub("", _BLOCK_COMMENT.sub("", text))
    m = _PKG_RE.search(text)
    return re.sub(r"\s+", "", m.group(1)) if m else ""


def java_candidates(files: Iterable[str], class_path: str) -> list[str]:
    """클래스 파일 경로(``a/b/C$In.class``)에 맞는 java 소스 후보를 모두 반환한다. 경로 끝이 패키지 경로와 같아야 한다."""
    stem = class_path[: -len(".class")].split("$", 1)[0] if class_path.endswith(".class") else class_path
    tail = stem + ".java"
    return sorted(f for f in files if f == tail or f.endswith("/" + tail))


# ------------------------------------------------------------------ 계획
def candidate_entries(listing: dict[str, Any], artifact_modules: set[str], *,
                      is_outside_build: Callable[[str], bool] = lambda _p: False,
                      exists: Callable[[str], bool] = lambda _p: True,
                      skip: Iterable[str] = ()) -> dict[str, list[dict[str, Any]]]:
    """모듈마다 모듈 밖 프로젝트 파일에서 온 목록 항목을 모아 반환한다. 대상이 없으면 빈 dict다.
    다른 산출물 모듈 안의 파일, 빌드 밖에 남겨 둔 파일, 지금 트리에 없는 파일은 넣지 않는다.
    ``skip``의 모듈은 정규화 대상이 아니다. 그래도 산출물 모듈이라 그 안의 파일은 다른 모듈로 옮기지 않는다."""
    left = set(skip)
    out: dict[str, list[dict[str, Any]]] = {}
    for e in listing.get("entries") or []:
        if not isinstance(e, dict) or e.get("kind") not in KINDS:
            continue
        mod = str(e.get("module") or "")
        src = _safe_rel(str(e.get("source") or ""))
        if src is None or not mod or mod in left or mod not in artifact_modules or _inside(src, mod):
            continue
        if any(_inside(src, other) for other in artifact_modules if other and other != mod
               and not _inside(mod, other)):
            continue                                   # 다른 모듈의 파일이면 그 모듈의 일이다
        if is_outside_build(src) or not exists(src):
            continue
        out.setdefault(mod, []).append(e)
    return out


def _built_artifact(e: dict[str, Any]) -> str:
    """목록 항목을 담은 산출물 가운데 항목의 모듈이 만든 것의 이름을 반환한다. 보고서가 모듈과 함께 보여 준다.
    보통은 가장 바깥 산출물이다. 애플리케이션 안에 든 라이브러리 jar의 항목이면 그 라이브러리 jar다."""
    chain = str(e.get("artifact") or "").split("!")
    return posixpath.basename(chain[-1]) if "outer" in e else chain[0]


def _check_class_sources(listing: dict[str, Any], module: str, java_files: list[str],
                         roots: list[str] | None) -> None:
    """모듈의 클래스마다 원래 소스가 하나로 정해지는지 본다. 정해지지 않으면 Refused를 던진다.
    후보가 여럿이면 모듈의 원래 빌드가 컴파일하는 소스 폴더 아래 후보가 정확히 하나여야 한다."""
    for e in listing.get("entries") or []:
        if not isinstance(e, dict) or e.get("kind") != "class" or str(e.get("module") or "") != module:
            continue
        path = str(e.get("path") or "")
        cands = java_candidates(java_files, path)
        if len(cands) <= 1:
            continue
        under = [c for c in cands if any(_inside(c, r) for r in (roots or []))]
        if len(under) != 1:
            raise Refused(f"the class {cs(path)} matches several source files and not exactly one of them is under a "
                          f"source folder the module's original build compiles: {_spans(cands, 4)}")
        src = str(e.get("source") or "")
        if src and src != under[0]:
            raise Refused(f"the listing names {cs(src)} as the source of {cs(path)}, but the module's original build "
                          f"compiles {cs(under[0])}")


def plan_normalization(root: Path, listing: dict[str, Any], artifact_modules: set[str], *,
                       is_outside_build: Callable[[str], bool] = lambda _p: False,
                       tracked: Callable[[list[str]], set[str]] | None = None,
                       ignored: Callable[[list[str]], set[str]] | None = None,
                       java_files: Iterable[str] | None = None,
                       class_roots: Callable[[str], list[str] | None] | None = None,
                       uncompiled: Iterable[tuple[str, str]] | None = None,
                       skip: Iterable[str] = ()) -> Plan | None:
    """원래 산출물 목록에서 정규화 계획을 만든다. 대상 모듈이 없으면 None을 반환한다.
    하지 않을 이유가 있으면 그 한 줄로 Refused를 던진다.
    ``tracked``는 git이 추적하는 경로를 돌려준다. 추적하지 않는 원래 파일은 옮기지 않고 복사만 한다.
    되돌리기가 git reset이라서, 추적하지 않는 파일을 옮기면 되돌릴 때 잃는다.
    ``ignored``는 받기만 하고 쓰지 않는다. 옮길 위치가 무시 규칙에 걸려도 정규화 커밋이 강제로 추적한다.
    ``java_files``와 ``class_roots``(모듈 폴더를 받아 원래 빌드가 컴파일하는 소스 폴더를 돌려준다)가 있으면
    클래스의 원래 소스가 하나로 정해지는지도 본다.
    ``uncompiled``는 원래 빌드가 컴파일하지 못한 (java 파일, 소스 폴더)다. 소스 폴더 아래 경로 그대로 모듈의
    ``src/main/java``로 옮기고, 다른 파일과 같은 검사를 거친다.
    ``skip``은 대상에서 뺄 모듈이다."""
    root = Path(root)
    groups = candidate_entries(listing, artifact_modules, is_outside_build=is_outside_build,
                               exists=lambda p: (root / p).is_file(), skip=skip)
    if not groups:
        return None
    if len(groups) > 1:
        names = ", ".join(f"{cs(m)}" for m in sorted(groups))
        raise Refused(f"two modules build from folders outside themselves ({names}); one module at a time is "
                      "normalised")
    module, entries = next(iter(groups.items()))
    if java_files is not None:
        _check_class_sources(listing, module, sorted(java_files), class_roots(module) if class_roots else None)
    # 같은 원래 파일을 다른 모듈의 산출물도 담고 있으면 옮기지 않는다
    srcs = {str(e.get("source")) for e in entries}
    for e in listing.get("entries") or []:
        if isinstance(e, dict) and str(e.get("source") or "") in srcs and str(e.get("module") or "") != module:
            raise Refused(f"{cs(e.get('source'))} is also packaged by {cs(e.get('module'))}")
    artifacts = sorted({_built_artifact(e) for e in entries})
    plan = Plan(module=module, artifact=", ".join(artifacts))
    by_target: dict[str, tuple[str, dict[str, Any]]] = {}
    for e in sorted(entries, key=lambda x: (str(x.get("source")), str(x.get("kind")), str(x.get("path")))):
        kind, path, src = str(e["kind"]), str(e.get("path") or ""), str(e["source"])
        rel = _safe_rel(path)
        if rel is None:
            raise Refused(f"the artifact entry {cs(path)} has a path that cannot be placed")
        if (root / src).is_symlink():
            raise Refused(f"{cs(src)} is a symbolic link")
        if kind == "class":
            if not src.endswith(".java"):
                raise Refused(f"the class {cs(path)} comes from {cs(src)}, which is not a .java source")
            if posixpath.basename(src) == "module-info.java":
                raise Refused(f"{cs(src)} is a module descriptor (`module-info.java`)")
            pkg_dir = posixpath.dirname(rel)
            pkg = read_package(root / src)
            if pkg is None:
                raise Refused(f"{cs(src)} could not be read")
            if pkg.replace(".", "/") != pkg_dir:
                raise Refused(f"{cs(src)} declares package {cs(pkg or '(none)')}, but the artifact holds its class at "
                              f"{cs(path)}")
            name = posixpath.basename(src)
            target = posixpath.join(module, STANDARD[kind], pkg_dir, name)
            tail = posixpath.join(pkg_dir, name) if pkg_dir else name
        elif kind == "descriptor":
            target = posixpath.join(module, STANDARD[kind], "WEB-INF/web.xml")
            tail = ""
        else:
            target = posixpath.join(module, STANDARD[kind], rel)
            tail = rel
        prev = by_target.get(target)
        if prev is not None:
            if prev[0] != src:
                raise Refused(f"{cs(prev[0])} and {cs(src)} would both go to {cs(target)}")
            continue                                   # 같은 소스의 안쪽 클래스는 한 번만 옮긴다
        by_target[target] = (src, e)
        matched = bool(tail) and src.endswith("/" + tail)
        plan.moves.append(Move(op="copy", source=src, target=target, kind=kind, entry=path,
                               source_root=_strip_tail(src, tail),
                               target_root=posixpath.join(module, STANDARD[kind]) if matched
                               else posixpath.dirname(target),
                               tail=tail if matched else posixpath.basename(src)))
    # 컴파일되지 않은 소스는 목록에 클래스가 없다. 컴파일러의 소스 폴더 아래 경로로 자리를 정한다
    for src, src_root in sorted(set(uncompiled or ())):
        if (root / src).is_symlink():
            raise Refused(f"{cs(src)} is a symbolic link")
        tail = src[len(src_root):].lstrip("/") if src_root else src
        if _safe_rel(tail) is None:
            raise Refused(f"{cs(src)} has a path that cannot be placed")
        target = posixpath.join(module, STANDARD["class"], tail)
        prev = by_target.get(target)
        if prev is not None:
            if prev[0] != src:
                raise Refused(f"{cs(prev[0])} and {cs(src)} would both go to {cs(target)}")
            continue
        by_target[target] = (src, {})
        plan.moves.append(Move(op="copy", source=src, target=target, kind="class", entry="", source_root=src_root,
                               target_root=posixpath.join(module, STANDARD["class"]), tail=tail))
    # 대소문자만 다른 대상은 대소문자를 구분하지 않는 파일 시스템에서 한 파일이 된다
    folded: dict[str, str] = {}
    for t in sorted(by_target):
        other = folded.setdefault(t.lower(), t)
        if other != t:
            raise Refused(f"{cs(other)} and {cs(t)} differ only in letter case")
    # 원래 파일마다 이름이 같은 대상 하나로 옮기고 나머지는 복사한다
    by_source: dict[str, list[Move]] = {}
    for m in plan.moves:
        by_source.setdefault(m.source, []).append(m)
    for src, ms in by_source.items():
        same = sorted((m for m in ms if posixpath.basename(m.target) == posixpath.basename(src)),
                      key=lambda m: m.target)
        if same:
            same[0].op = "move"
    sources_all = {str(e.get("source") or "") for e in listing.get("entries") or [] if isinstance(e, dict)}
    for m in list(plan.moves):
        tp = root / m.target
        if tp.is_symlink() or tp.is_dir():
            raise Refused(f"{cs(m.target)} is not a plain file")
        if tp.is_file():
            if m.target in sources_all:
                raise Refused(f"{cs(m.target)} is itself the source of another artifact entry")
            if _same_bytes(tp, root / m.source):
                plan.already.append(m.target)
                plan.moves.remove(m)                   # 같은 내용이 이미 있다. 원래 파일은 그대로 둔다
                continue
            plan.replaced.append(m.target)
    srcs_l = sorted({m.source for m in plan.moves})
    if tracked is not None and srcs_l:
        pom = posixpath.join(module, "pom.xml")
        known = tracked(srcs_l)                        # git은 한 번만 묻는다. 파일마다 물으면 프로세스를 파일 수만큼 띄운다
        plan.hidden = [s for s in srcs_l if s not in known]
        if plan.hidden and pom not in tracked([pom]):
            # 고칠 pom도 추적하지 않는다고 나오면 git의 목록을 얻지 못한 것이다. 모든 파일을 복사로 바꾸지 않는다
            raise Refused(f"{cs(pom)} is not tracked by git in the run's copy")
        untracked = set(plan.hidden)
        for m in plan.moves:
            if m.source in untracked:
                m.op = "copy"
    plan.tops = sorted({_top_of(m.source, module) for m in plan.moves})
    if not plan.moves:
        return None
    return plan


def _same_bytes(a: Path, b: Path) -> bool:
    """두 파일의 내용이 같으면 True를 반환한다. 옮길 곳에 같은 파일이 이미 있으면 옮기지 않아도 된다.
    읽지 못하면 다른 것으로 본다."""
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        return a.read_bytes() == b.read_bytes()
    except OSError:
        return False


# ------------------------------------------------------------------ pom 읽기와 속성
def _local(el: Any) -> str:
    """요소 이름에서 네임스페이스를 뺀 이름을 반환한다. 주석처럼 요소가 아니면 빈 문자열이다."""
    tag = getattr(el, "tag", None)
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _kids(el: Any, name: str | None = None) -> list[Any]:
    """바로 아래의 하위 요소를 반환한다. ``name``을 주면 그 이름만 고른다. ``el``이 None이면 빈 목록이다."""
    if el is None:
        return []
    return [c for c in el if isinstance(getattr(c, "tag", None), str) and (name is None or _local(c) == name)]


def _kid(el: Any, name: str) -> Any:
    k = _kids(el, name)
    return k[0] if k else None


def _txt(el: Any) -> str:
    return (el.text or "").strip() if el is not None else ""


def _parse(data: bytes) -> Any:
    """pom 바이트를 XML로 읽어 루트 요소를 반환한다. 올린 파일은 믿을 수 없어서 외부 엔티티와 네트워크를 쓰지 않는다.
    너무 큰 pom이면 ``Refused``를, XML이 깨졌으면 파서의 예외를 던진다."""
    from lxml import etree

    from sbmig.analyze.pom_parser import pom_encoding, xml_without_declaration
    if len(data) > POM_READ_MAX:
        raise Refused("a pom is too large to read")
    text = data.decode(pom_encoding(data), errors="replace")
    parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_comments=False, huge_tree=False)
    return etree.fromstring(xml_without_declaration(text).encode("utf-8"), parser)


def _props_of(root_el: Any) -> dict[str, str]:
    """pom 하나의 최상위 ``<properties>``를 이름과 값의 dict로 반환한다."""
    return {_local(c): _txt(c) for c in _kids(_kid(root_el, "properties"))}


def _pom_chain(root: Path, module: str) -> list[tuple[str, Any]]:
    """모듈의 pom과 트리 안의 부모 pom을 (프로젝트 기준 경로, 루트 요소)로 반환한다. 모듈의 pom이 처음이다.
    읽지 못하거나 트리 밖에 있는 pom에서 멈춘다."""
    chain: list[tuple[str, Any]] = []
    rel = posixpath.join(module, "pom.xml") if module else "pom.xml"
    seen: set[str] = set()
    while rel and rel not in seen and len(chain) < 16:
        seen.add(rel)
        p = root / rel
        if not p.is_file():
            break
        try:
            el = _parse(p.read_bytes())
        except Exception:  # noqa: BLE001 - 읽지 못한 부모는 사슬에 넣지 않는다
            break
        chain.append((rel, el))
        parent = _kid(el, "parent")
        if parent is None:
            break
        rp = _txt(_kid(parent, "relativePath")) or "../pom.xml"
        nxt = posixpath.normpath(posixpath.join(posixpath.dirname(rel) or ".", rp))
        if not nxt.endswith(".xml"):
            nxt = posixpath.join(nxt, "pom.xml")
        if nxt.startswith(".."):
            break
        rel = nxt
    return chain


def module_properties(root: Path, module: str, effective: dict[str, str] | None = None) -> dict[str, str]:
    """모듈 pom의 경로를 풀 때 쓸 속성을 반환한다. 모듈 pom이 먼저, 트리 안 부모 pom, as-is effective 값 순이다.
    ``basedir``, ``project.basedir``, ``project.build.directory``처럼 Maven이 정하는 값도 넣는다."""
    root = Path(root)
    mdir = (root / module).resolve()
    out: dict[str, str] = {}
    chain = [el for _rel, el in _pom_chain(root, module)]
    for el in reversed(chain):                     # 부모 값 위에 자식 값을 덮는다
        out.update(_props_of(el))
    for k, v in (effective or {}).items():
        out.setdefault(str(k), str(v))
    me = chain[0] if chain else None
    aid = _txt(_kid(me, "artifactId")) if me is not None else ""
    ver = (_txt(_kid(me, "version")) or _txt(_kid(_kid(me, "parent"), "version"))) if me is not None else ""
    gid = (_txt(_kid(me, "groupId")) or _txt(_kid(_kid(me, "parent"), "groupId"))) if me is not None else ""
    build = _kid(me, "build") if me is not None else None
    target = str(mdir / "target")
    builtins = {"basedir": str(mdir), "project.basedir": str(mdir), "pom.basedir": str(mdir),
                "project.build.directory": target, "project.build.outputDirectory": str(mdir / "target/classes"),
                "project.artifactId": aid, "artifactId": aid, "project.version": ver, "version": ver,
                "project.groupId": gid, "groupId": gid}
    fn = _txt(_kid(build, "finalName")) if build is not None else ""
    builtins["project.build.finalName"] = fn or (f"{aid}-{ver}" if aid else "")
    out.update(builtins)
    out["project.build.finalName"] = resolve_text(out["project.build.finalName"], out)
    return out


def resolve_text(text: str, props: dict[str, str]) -> str:
    """``${name}``을 속성 값으로 바꾼다. 모르는 이름은 그대로 남긴다. 사슬은 열 번까지 따라간다."""
    for _ in range(10):
        new = _PROP_RE.sub(lambda m: props.get(m.group(1), m.group(0)), text)
        if new == text:
            break
        text = new
    return text


class _Judge:
    """모듈 기준으로 경로가 모듈 밖을 가리키는지 판단하는 클래스."""

    def __init__(self, root: Path, module: str, props: dict[str, str]):
        self.root = Path(root).resolve()
        self.mdir = (self.root / module).resolve()
        self.props = props

    def with_props(self, extra: dict[str, str]) -> _Judge:
        """속성을 더한 새 객체를 반환한다. Ant 작업 안에서만 쓰는 ``<property>`` 값까지 풀 때 쓴다."""
        j = _Judge.__new__(_Judge)
        j.root, j.mdir, j.props = self.root, self.mdir, {**self.props, **extra}
        return j

    def abs_path(self, raw: str) -> Path | None:
        """경로 값을 풀어 절대 경로로 반환한다. 풀지 못한 ``${…}``가 남으면 None이다."""
        v = resolve_text((raw or "").strip(), self.props).replace("\\", "/")
        if not v or "${" in v or "@{" in v:
            return None
        p = Path(v) if (v.startswith("/") or re.match(r"^[A-Za-z]:", v)) else self.mdir / v
        return Path(os.path.normpath(str(p)))

    def outside(self, raw: str) -> bool:
        """pom에 쓰인 경로가 모듈 폴더 밖이면 True를 반환한다. 이런 경로를 읽는 설정이 정규화가 지울 대상이다.
        경로가 비었거나 풀지 못한 ``${…}``가 남으면 어디인지 알 수 없어서 False다."""
        p = self.abs_path(raw)
        if p is None:
            return False
        try:
            p.relative_to(self.mdir)
            return False
        except ValueError:
            return True

    def rel(self, raw: str) -> str | None:
        """경로를 프로젝트 기준 상대 경로로 반환한다. 프로젝트 밖이거나 풀지 못하면 None이다."""
        p = self.abs_path(raw)
        if p is None:
            return None
        try:
            r = p.relative_to(self.root).as_posix()
            return "" if r == "." else r
        except ValueError:
            return None

    def shown(self, raw: str) -> str:
        """경로를 프로젝트 기준으로 보여 줄 문자열을 반환한다. 프로젝트 밖이거나 풀지 못하면 적힌 대로 쓴다."""
        r = self.rel(raw)
        return (r or ".") if r is not None else raw.strip()


def _system_paths(root_el: Any) -> list[tuple[Any, bool]]:
    """pom에 있는 의존성의 ``<systemPath>`` 요소를 모두 (요소, 고칠 수 있는지)로 반환한다.
    프로필 안의 것은 고치지 않는다. 플러그인의 의존성과 dependencyManagement에 있는 것도 넣는다."""
    return [(el, not any(_local(a) == "profiles" for a in el.iterancestors()))
            for el in root_el.iter() if _local(el) == "systemPath" and _local(el.getparent()) == "dependency"]


def _named_source(j: _Judge, raw: str, sources: dict[str, Any], by_lower: dict[str, str]) -> str | None:
    """``<systemPath>``에 쓰인 경로가 ``sources``의 파일이면 그 파일의 경로를 반환한다. 아니거나 풀지 못하면 None이다.
    ``by_lower``는 소문자로 바꾼 경로에서 실제 경로를 찾는 표다. 대소문자만 다르면 디스크에서 같은 파일인지 확인한다."""
    rel = j.rel(raw)
    if not rel or rel in sources:
        return rel or None
    src = by_lower.get(rel.lower())
    try:
        return src if src is not None and os.path.samefile(j.root / src, j.root / rel) else None
    except OSError:
        return None


def follow_system_paths(root: Path, plan: Plan, poms: Iterable[str],
                        effective: dict[str, str] | None = None) -> dict[str, str]:
    """옮길 파일을 가리키는 ``<systemPath>``를 찾아 {원래 파일: 새 자리}로 반환한다. ``edit_pom``이 이 표로 모듈 pom을 고친다.
    고치지 않는 곳에서도 그 파일을 가리키면 계획을 옮기기에서 복사로 바꾸고 ``plan.kept``에 남긴다. 원래 파일이 그대로
    있어야 그 선언이 계속 동작한다. 고치지 않는 곳은 다른 pom, 모듈의 부모 pom, 모듈 pom의 프로필이다.

    Every pom is judged with its own folder and properties, and the declarations of its parents in the tree are judged
    in its place too: Maven resolves an inherited `${basedir}` against the inheriting module."""
    root = Path(root)
    moves = {m.source: m for m in plan.moved}
    by_lower = {s.lower(): s for s in moves}
    own = posixpath.join(plan.module, "pom.xml")
    out: dict[str, str] = {}
    for rel in sorted({own, *poms}) if moves else []:
        spots = [(p, el, editable) for p, top in _pom_chain(root, posixpath.dirname(rel))
                 for el, editable in _system_paths(top)]
        if not spots:
            continue
        j = _Judge(root, posixpath.dirname(rel), module_properties(root, posixpath.dirname(rel), effective))
        for p, el, editable in spots:
            src = _named_source(j, _txt(el), moves, by_lower)
            if src is None:
                continue
            if rel == own and p == own and editable:
                out[src] = moves[src].target
            else:
                moves[src].op = "copy"
                if src not in plan.kept:
                    plan.kept.append(src)
    plan.kept.sort()
    return out


def _switched_off_defaults(plugin: Any) -> list[Any]:
    """컴파일러 플러그인에서 ``<phase>none</phase>``으로 꺼 둔 기본 컴파일 실행을 반환한다.
    모듈 밖 소스를 따로 컴파일하던 모듈이 쓰는 설정이다. 소스를 표준 폴더로 옮기면 다시 켜야 한다."""
    return [ex for ex in _kids(_kid(plugin, "executions"), "execution")
            if _txt(_kid(ex, "id")) in ("default-compile", "default-testCompile") and _txt(_kid(ex, "phase")) == "none"]


def _config_list(conf: Any, name: str, props: dict[str, str]) -> list[str]:
    """컴파일러 설정에서 목록을 받는 요소(``name``)의 값을 쓰인 순서대로 반환한다.
    하위 요소로 나열한 것과, 쉼표로 이은 글로 바로 쓴 것을 모두 읽는다. Maven은 둘을 같은 목록으로 받는다.
    빈 목록이면 요소가 없거나 비어 있는 것이다.

    The text form is resolved before it is split, as Maven does: a property may hold several values."""
    el = _kid(conf, name)
    kids = _kids(el)
    if kids:
        return [_txt(k) for k in kids]
    # 요소 안의 주석 뒤에 글이 이어질 수 있어 주석을 뺀 글 전체를 읽는다
    text = "" if el is None else "".join([el.text or ""] + [c.tail or "" for c in el])
    return [x.strip() for x in resolve_text(text.strip(), props).split(",") if x.strip()]


def _config_roots(conf: Any, props: dict[str, str]) -> list[str]:
    """컴파일 실행의 ``<compileSourceRoots>``에 쓰인 소스 폴더를 반환한다. 빈 목록이면 따로 정하지 않은 것이다."""
    return _config_list(conf, "compileSourceRoots", props)


def _config_filters(conf: Any, props: dict[str, str]) -> tuple[list[str], list[str]]:
    """컴파일러 설정의 ``<includes>``와 ``<excludes>`` 패턴을 반환한다. 빈 목록이면 그 설정이 없는 것이다."""
    inc, exc = (_config_list(conf, name, props) for name in ("includes", "excludes"))
    return [x for x in inc if x], [x for x in exc if x]


def compiled_source_roots(root: Path, module: str, effective: dict[str, str] | None = None) -> list[str] | None:
    """모듈의 원래 빌드가 컴파일하는 소스 폴더를 프로젝트 기준 경로로 반환한다. pom을 읽지 못하면 None이다.
    ``<sourceDirectory>``(기본 ``src/main/java``, 기본 컴파일을 끈 모듈은 빼고), 컴파일 실행의
    ``compileSourceRoots``, build-helper ``add-source``의 폴더다. 프로젝트 밖 폴더와 풀지 못한 값은 뺀다."""
    rel = posixpath.join(module, "pom.xml") if module else "pom.xml"
    try:
        el = _parse((Path(root) / rel).read_bytes())
    except Exception:  # noqa: BLE001 - 읽지 못하면 모른다고 답한다
        return None
    j = _Judge(Path(root), module, module_properties(Path(root), module, effective))
    build = _kid(el, "build")
    sd = _txt(_kid(build, "sourceDirectory")) or "src/main/java"
    out: list[str] = []

    def add(raw: str) -> None:
        r = j.rel(raw)
        if r is not None and r not in out:
            out.append(r)
    default_on = True
    for pl in _kids(_kid(build, "plugins"), "plugin"):
        aid = _txt(_kid(pl, "artifactId"))
        if aid == _COMPILER:
            if any(_txt(_kid(ex, "id")) == "default-compile" for ex in _switched_off_defaults(pl)):
                default_on = False
            for ex in _kids(_kid(pl, "executions"), "execution"):
                if _txt(_kid(ex, "phase")) == "none" or _txt(_kid(ex, "id")) == "default-testCompile":
                    continue
                roots = _config_roots(_kid(ex, "configuration"), j.props)
                for r in roots:
                    if r:
                        add(r)
                if not roots and "testCompile" not in [_txt(g) for g in _kids(_kid(ex, "goals"))] and \
                        _txt(_kid(ex, "id")) != "default-compile":
                    add(sd)                             # 소스 폴더를 따로 적지 않은 컴파일 실행은 기본 폴더를 컴파일한다
        elif aid == _HELPER:
            for ex in _kids(_kid(pl, "executions"), "execution"):
                if "add-source" in [_txt(g) for g in _kids(_kid(ex, "goals"))]:
                    for s in _kids(_kid(_kid(ex, "configuration"), "sources")):
                        if _txt(s):
                            add(_txt(s))
    if default_on:
        add(sd)
    return out


# ------------------------------------------------------------------ pom이 모듈 밖에서 읽는 곳
@dataclass
class Reach:
    """pom이 모듈 밖에서 읽는 곳 하나를 담는 클래스. ``el``은 지울 요소다."""
    el: Any
    kind: str                   # execution | element
    what: str
    plugin: Any = None
    label: str = ""
    taken: list[str] = field(default_factory=list)
    gone: list[str] = field(default_factory=list)
    roots: list[str] = field(default_factory=list)          # 지우면 더는 컴파일하지 않는 소스 폴더(프로젝트 기준)
    includes: list[str] = field(default_factory=list)       # 그 실행이 컴파일하던 파일의 includes / excludes 패턴
    excludes: list[str] = field(default_factory=list)
    fed: list[dict[str, str]] = field(default_factory=list)  # 다른 모듈이 읽는 폴더에 넣던 파일
    unnamed: list[tuple[str, dict[str, str]]] = field(default_factory=list)  # 그 폴더에 무엇을 넣는지 모르는 작업


def _exec_label(plugin: str, ex: Any) -> str:
    """플러그인 실행 하나를 사람이 pom에서 찾을 수 있는 이름(플러그인, id, phase)으로 만든다. 기록과 안내에 쓴다."""
    eid = _txt(_kid(ex, "id")) or "default"
    phase = _txt(_kid(ex, "phase"))
    return f"{cs(plugin)} execution {cs(eid)}" + (f" (phase {phase})" if phase else "")


def ant_tasks(target: Any, j: _Judge) -> list[tuple[str, bool, bool]]:
    """antrun ``<target>``의 작업을 차례로 (설명, 모듈 밖에서 읽는지, 모듈 밖에 쓰는지)로 반환한다.
    같은 target 안의 ``<property>`` 값은 뒤 작업의 경로를 풀 때 쓴다. 풀지 못한 경로는 판단하지 않는다.
    ``mkdir``, ``delete``, ``touch``의 경로는 모두 쓰는 쪽이다."""
    props: dict[str, str] = {}
    out: list[tuple[str, bool, bool]] = []
    for task in _kids(target):
        name = _local(task)
        jj = j.with_props(props)
        if name == "property" and task.get("file") is None:
            n, v = task.get("name"), task.get("value") if task.get("value") is not None else task.get("location")
            if n and v is not None and n not in props:      # Ant 속성은 처음 정한 값이 남는다
                props[n] = resolve_text(v, jj.props)
            continue
        reads: list[str] = []
        writes: list[str] = []
        r_out = w_out = False
        for el in task.iter():
            if not isinstance(getattr(el, "tag", None), str):
                continue
            attrs = {str(k).lower(): v for k, v in el.attrib.items()}      # Ant 속성 이름은 대소문자를 가리지 않는다
            for a in _ANT_PATH_ATTRS:
                v = attrs.get(a)
                if not v:
                    continue
                is_write = a in _ANT_WRITE_ATTRS or name in _ANT_WRITE_TASKS
                for one in (_path_list(v) if a in _ANT_LIST_ATTRS else [v]):
                    s, outside = jj.shown(one), jj.outside(one)
                    bucket = writes if is_write else reads
                    if s not in bucket:
                        bucket.append(s)
                    if is_write:
                        w_out = w_out or outside
                    else:
                        r_out = r_out or outside
        text = name
        if reads:
            text += " " + ", ".join(f"{cs(p)}" for p in reads)
        if writes:
            joint = " " if name in _ANT_WRITE_TASKS and not reads else " to "
            text += joint + ", ".join(f"{cs(p)}" for p in writes)
        out.append((text, r_out, w_out))
    return out


def _path_list(value: str) -> list[str]:
    """``a;b`` 나 ``a:b`` 꼴의 경로 목록을 나눈다. Windows 드라이브 문자(``C:``)는 나누지 않는다."""
    parts = [x for x in re.split(r"[;:]", value) if x != ""]
    out: list[str] = []
    for x in parts:
        if out and re.fullmatch(r"[A-Za-z]", out[-1]) and x.startswith(("\\", "/")):
            out[-1] = out[-1] + ":" + x
        else:
            out.append(x)
    return out or [value]


def _ant_target(ex: Any) -> Any:
    """antrun 실행에서 Ant 작업이 들어 있는 요소를 찾는다. ``<target>``이 먼저고, 없으면 예전 이름인 ``<tasks>``다.
    둘 다 없으면 None이다."""
    conf = _kid(ex, "configuration")
    if conf is None:
        return None
    t = _kid(conf, "target")
    return t if t is not None else _kid(conf, "tasks")


def other_module_inputs(root: Path, module: str, modules: Iterable[str],
                        effective: dict[str, str] | None = None) -> list[tuple[str, str]]:
    """다른 모듈의 pom이 ``<build>`` 설정에서 읽는 프로젝트 안의 폴더를 (모듈, 폴더)로 반환한다.
    폴더 이름은 보지 않고 풀린 값만 본다. 읽지 못한 pom, 풀지 못한 값, 프로젝트 밖, 정규화할 모듈을 품는 폴더는 뺀다.

    The folder may lie anywhere in the project (an EAR reading `APP/target/ear`, which the WAR module's build fills),
    not only inside the normalised module. A folder that is the normalised module or holds it is left out: every
    write of the module would lie in it."""
    out: list[tuple[str, str]] = []
    for m in sorted(set(modules)):
        if m == module or _inside(m, module) or _inside(module, m):
            continue
        rel = posixpath.join(m, "pom.xml") if m else "pom.xml"
        try:
            el = _parse((Path(root) / rel).read_bytes())
        except Exception as e:  # noqa: BLE001 - 읽지 못한 pom은 보지 않는다
            log.debug("normalize: %s not read for its input folders: %s", rel, e)
            continue
        j = _Judge(Path(root), m, module_properties(Path(root), m, effective))
        for node in (_kid(el, "build").iter() if _kid(el, "build") is not None else []):
            if not isinstance(getattr(node, "tag", None), str) or _kids(node):
                continue
            v = _txt(node)
            if not v or len(v) > 400 or ("/" not in v and "${" not in v):
                continue
            r = j.rel(v)
            if r and not _inside(module, r) and (m, r) not in out:
                out.append((m, r))
    return out


UNNAMED = {"unnamed": "1"}                          # 다른 모듈이 읽는 폴더에 무엇을 넣는지 이름을 댈 수 없는 작업의 표시


def fed_entries(target: Any, j: _Judge, inputs: list[tuple[str, str]], files: Iterable[str]
                ) -> list[list[dict[str, str]]]:
    """antrun ``<target>``의 작업마다, 다른 모듈이 읽는 폴더(``inputs``)에 넣는 파일을 반환한다.
    ``ant_tasks``와 같은 순서의 목록이다. 항목은 {module, folder, entry, source}다. 그 폴더에 쓰는데 파일 이름을 댈 수
    없는 작업(``copy``가 아닌 작업, 풀지 못한 경로, 고르는 파일이 없는 fileset)은 ``[UNNAMED]``다.

    Only `copy` with `file` or `<fileset dir>` (include / exclude names, matched against the tracked files) is
    named. `mkdir` writes no file and is ignored. With no `inputs` nothing is judged."""
    props: dict[str, str] = {}
    out: list[list[dict[str, str]]] = []
    files = sorted(files)
    for task in _kids(target):
        name = _local(task)
        jj = j.with_props(props)
        if name == "property" and task.get("file") is None:
            n, v = task.get("name"), task.get("value") if task.get("value") is not None else task.get("location")
            if n and v is not None and n not in props:
                props[n] = resolve_text(v, jj.props)
            continue
        got: list[dict[str, str]] = []
        out.append(got)
        if not inputs or name == "mkdir":
            continue
        hit: tuple[str, str] | None = None
        dest_rel: str | None = None
        unknown = False
        for el in task.iter():
            if not isinstance(getattr(el, "tag", None), str):
                continue
            attrs = {str(k).lower(): v for k, v in el.attrib.items()}
            for a in _ANT_WRITE_ATTRS + (("file", "dir") if name in _ANT_WRITE_TASKS else ()):
                v = attrs.get(a)
                if not v:
                    continue
                if jj.abs_path(v) is None:
                    unknown = True                         # 풀지 못한 경로다. 다른 모듈의 폴더인지 모른다
                    continue
                r = jj.rel(v)
                h = next(((m, f) for m, f in inputs if r is not None and _inside(r, f)), None)
                if h is not None:
                    hit, dest_rel = h, r
        if hit is None:
            if unknown:
                got.append(dict(UNNAMED))
            continue
        attrs = {str(k).lower(): v for k, v in task.attrib.items()}
        if name != "copy" or dest_rel is None or not (attrs.get("todir") or attrs.get("tofile")):
            got.append(dict(UNNAMED, module=hit[0], folder=hit[1]))
            continue
        pairs: list[tuple[str, str]] = []                   # (원래 파일, 대상 폴더 아래 경로)
        one = attrs.get("file")
        if one:
            src = jj.rel(one)
            if src is None or src not in files:
                got.append(dict(UNNAMED, module=hit[0], folder=hit[1]))
                continue
            pairs.append((src, posixpath.basename(src) if attrs.get("todir") else ""))
        sets = [fs for fs in task.iter() if isinstance(getattr(fs, "tag", None), str) and _local(fs) == "fileset"]
        bad = False
        for fs in sets:
            d = fs.get("dir")
            base = jj.rel(d) if d else None
            if base is None:
                bad = True
                break
            inc = [x.get("name") for x in _kids(fs, "include") if x.get("name")] + \
                [x for x in (fs.get("includes") or "").replace(",", " ").split() if x]
            exc = [x.get("name") for x in _kids(fs, "exclude") if x.get("name")] + \
                [x for x in (fs.get("excludes") or "").replace(",", " ").split() if x]
            n_before = len(pairs)
            inc_r = [resolve_text(x, jj.props) for x in inc]        # 패턴은 파일마다가 아니라 한 번만 푼다
            exc_r = [resolve_text(x, jj.props) for x in exc]
            pre = base + "/" if base else ""
            for f in files:
                if not f.startswith(pre):
                    continue
                below = f[len(pre):]
                if below and compiled_by(below, inc_r, exc_r):
                    pairs.append((f, below))
            if len(pairs) == n_before:
                bad = True                                  # 올린 파일이 아닌 것(빌드 결과물)을 넣는다
                break
        if bad or not pairs:
            got.append(dict(UNNAMED, module=hit[0], folder=hit[1]))
            continue
        for src, below in pairs:
            at = posixpath.join(dest_rel, below) if below else dest_rel
            entry = at[len(hit[1]):].lstrip("/") if hit[1] else at
            got.append({"module": hit[0], "folder": hit[1], "entry": entry, "source": src})
    return out


def find_reaches(root_el: Any, j: _Judge, inputs: list[tuple[str, str]] | None = None,
                 files: Iterable[str] = ()) -> list[Reach]:
    """pom의 ``<build>``에서 모듈 밖에서 읽는 곳을 찾아 반환한다. 프로필과 pluginManagement는 보지 않는다.
    모듈 밖에 쓰기만 하는 antrun 실행은 여기 들지 않는다."""
    out: list[Reach] = []
    build = _kid(root_el, "build")
    if build is None:
        return out
    sd = _kid(build, "sourceDirectory")
    if sd is not None and j.outside(_txt(sd)):
        what = f"`<sourceDirectory>` {cs(j.shown(_txt(sd)))}"
        out.append(Reach(sd, "element", what, label=what, taken=[what], roots=[r for r in [j.rel(_txt(sd))] if r]))
    for res in _kids(_kid(build, "resources"), "resource"):
        d = _txt(_kid(res, "directory"))
        if d and j.outside(d):
            what = f"`<resource>` {cs(j.shown(d))}"
            out.append(Reach(res, "element", what, label=what, taken=[what]))
    for pl in _kids(_kid(build, "plugins"), "plugin"):
        aid = _txt(_kid(pl, "artifactId"))
        execs = _kids(_kid(pl, "executions"), "execution")
        if aid == _COMPILER:
            for ex in execs:
                conf = _kid(ex, "configuration")
                roots = _config_roots(conf, j.props)
                inc, exc = _config_filters(conf, j.props)
                outd = _txt(_kid(conf, "outputDirectory"))
                bad = [r for r in roots if r and j.outside(r)] + ([outd] if outd and j.outside(outd) else [])
                if bad:
                    src = ", ".join(f"{cs(j.shown(r))}" for r in roots if r) or "its sources"
                    into = f" into {cs(j.shown(outd))}" if outd else ""
                    label = _exec_label(aid, ex)
                    did = f"compiled {src}{into}"
                    out.append(Reach(ex, "execution", f"{label}: {did}", pl, label=label, taken=[did],
                                     roots=[x for x in (j.rel(r) for r in roots if r) if x is not None],
                                     includes=inc, excludes=exc))
        elif aid == _ANTRUN:
            for ex in execs:
                target = _ant_target(ex)
                if target is None:
                    continue
                tasks = ant_tasks(target, j)
                if not any(r for _t, r, _w in tasks):
                    continue                            # 모듈 밖에 쓰기만 하는 실행은 정규화가 지울 일이 아니다
                label = _exec_label(aid, ex)
                fed = fed_entries(target, j, inputs, files) if inputs else [[] for _ in tasks]
                # 다른 모듈이 읽는 폴더에 넣던 작업은 표준 빌드가 대신하지 않는다. 더는 실행하지 않는 작업이다
                taken = [t for (t, r, _w), f in zip(tasks, fed) if r and not f]
                gone = [t for (t, r, _w), f in zip(tasks, fed) if not r or f]
                unnamed = [(t, f[0]) for (t, _r, _w), f in zip(tasks, fed) if f and "unnamed" in f[0]]
                out.append(Reach(ex, "execution", f"{label}: " + ", ".join(t for t, _r, _w in tasks), pl,
                                 label=label, taken=taken, gone=gone,
                                 fed=[dict(x, label=label) for f in fed for x in f if "unnamed" not in x],
                                 unnamed=unnamed))
        elif aid == _HELPER:
            for ex in execs:
                conf = _kid(ex, "configuration")
                dirs = [_txt(s) for s in _kids(_kid(conf, "sources"))]
                dirs += [_txt(_kid(r, "directory")) for r in _kids(_kid(conf, "resources"))]
                bad = [d for d in dirs if d and j.outside(d)]
                if bad:
                    goals = ",".join(_txt(g) for g in _kids(_kid(ex, "goals"))) or "goal"
                    label = _exec_label(aid, ex)
                    did = f"{goals} " + ", ".join(f"{cs(j.shown(d))}" for d in bad)
                    srcs = [_txt(s) for s in _kids(_kid(conf, "sources"))]
                    out.append(Reach(ex, "execution", f"{label}: {did}", pl, label=label, taken=[did],
                                     roots=[x for x in (j.rel(s) for s in srcs if s) if x is not None]))
        elif aid == _WAR:
            confs = [_kid(pl, "configuration")] + [_kid(ex, "configuration") for ex in execs]
            for conf in (c for c in confs if c is not None):
                for name in ("warSourceDirectory", "webXml"):
                    el = _kid(conf, name)
                    if el is not None and j.outside(_txt(el)):
                        what = f"{cs(_WAR)} `<{name}>` {cs(j.shown(_txt(el)))}"
                        out.append(Reach(el, "element", what, pl, label=what, taken=[what]))
                wrs = _kid(conf, "webResources")
                for wr in _kids(wrs):
                    d = _txt(_kid(wr, "directory"))
                    if d and j.outside(d):
                        tp = _txt(_kid(wr, "targetPath"))
                        what = f"{cs(_WAR)} `<webResource>` {cs(j.shown(d))}" + (f" `<targetPath>` {cs(tp)}" if tp else "")
                        out.append(Reach(wr, "element", what, pl, label=what, taken=[what]))
    return out


def _canon(el: Any, props: dict[str, str]) -> str:
    """설정 요소의 값을 비교할 수 있는 문자열로 만든다. 속성은 풀고 공백은 무시한다."""
    kids = _kids(el)
    if not kids:
        return resolve_text(_txt(el), props)
    return "[" + ",".join(f"{_local(k)}={_canon(k, props)}" for k in kids) + "]"


def _shown_value(el: Any, props: dict[str, str]) -> str:
    """컴파일러 설정 값을 거절 문장에 넣을 수 있게 80자 안으로 줄인다."""
    v = _canon(el, props)
    return v if len(v) <= 80 else v[:77] + "..."


def _staying(plugin: Any, removed: list[Any]) -> list[str]:
    """pom을 고친 뒤에도 남는 컴파일 실행의 id를 반환한다. 지울 실행과 꺼 둔 기본 실행은 뺀다.
    남는 실행 때문에 컴파일러 설정을 바꿀 수 없다는 거절 문장에 쓴다."""
    keep = list(removed) + _switched_off_defaults(plugin)
    return [_txt(_kid(ex, "id")) or "default" for ex in _kids(_kid(plugin, "executions"), "execution")
            if not any(ex is k for k in keep)]


def _alone(plugin: Any, removed: list[Any]) -> bool:
    """pom을 고친 뒤 남는 컴파일 실행이 없으면 True를 반환한다. 꺼 둔 기본 실행은 세지 않는다.
    True면 플러그인 수준의 컴파일러 설정을 지운 실행의 값으로 바꿔도 다른 컴파일에 영향이 없다."""
    keep = list(removed) + _switched_off_defaults(plugin)
    return all(any(ex is k for k in keep) for ex in _kids(_kid(plugin, "executions"), "execution"))


def _level_text(c: Any, props: dict[str, str]) -> str | None:
    """컴파일러 수준 설정이 속성 참조이고 그 값이 끝까지 풀리면 풀린 값을 반환한다. 아니면 None이다."""
    if _local(c) not in _COMPILER_LEVELS or _kids(c):
        return None
    raw = _txt(c)
    if "${" not in raw:
        return None
    v = resolve_text(raw, props).strip()
    return v if v and "${" not in v else None


def _carry_compiler_settings(ed: Any, reaches: list[Reach], props: dict[str, str],
                             j: _Judge, over: dict[int, list[str]] | None = None,
                             values: dict[int, dict[str, str]] | None = None
                             ) -> tuple[dict[int, list[str]], dict[int, list[str]]]:
    """지울 컴파일 실행의 경로가 아닌 설정을 컴파일러 플러그인 수준 ``<configuration>``으로 옮긴다.
    플러그인 수준에 같은 값이 있으면 그대로 둔다. 다른 값이 있으면, 남는 컴파일 실행이 없을 때는 지운 실행의 값으로
    바꾸고(``over``에 실행마다 이름을 남긴다) 남는 실행이 있으면 Refused를 던진다.
    파일 거르기 설정(``_COMPILER_FILTERS``)은 옮기지 않는다. 그 실행이 컴파일하던 폴더에만 걸리던 것이라 플러그인 수준에
    두면 모듈의 다른 소스와, 재구성 뒤 합쳐진 다른 모듈의 소스까지 거른다. 그 패턴이 빼던 파일은 옮기지 않으므로 모듈 폴더에서
    거를 것도 없다. 실행마다 (옮긴 설정 이름, 버린 거르기 설정 이름)을 반환한다.
    source, target, release처럼 컴파일러 수준을 정하는 설정이 끝까지 풀리는 속성 참조면 풀린 값을 쓰고 ``values``에 남긴다.
    풀리지 않으면 적힌 그대로 쓴다."""
    planned: dict[tuple[int, str], tuple[Any, str]] = {}      # (플러그인, 설정 이름) -> (요소, 실행 표시)
    names: dict[int, list[str]] = {}
    dropped: dict[int, list[str]] = {}
    overrides: list[tuple[Any, Any, Any, str]] = []           # (실행 요소, 플러그인 수준 요소, 새 값 요소, 이름)
    over = over if over is not None else {}
    values = values if values is not None else {}
    ov_seen: dict[tuple[int, str], tuple[Any, str]] = {}
    owner: dict[tuple[int, str], Any] = {}                    # (플러그인, 설정 이름) -> 그 값을 준 실행 요소
    removed = [r.el for r in reaches]
    for r in reaches:
        if r.kind != "execution" or r.plugin is None or _txt(_kid(r.plugin, "artifactId")) != _COMPILER:
            continue
        conf = _kid(r.el, "configuration")
        pconf = _kid(r.plugin, "configuration")
        eid = _txt(_kid(r.el, "id")) or "default"
        for c in _kids(conf):
            name = _local(c)
            if name in _COMPILER_PATH_SETTINGS:
                continue
            if name in _COMPILER_FILTERS:
                dropped.setdefault(id(r.el), []).append(name)
                continue
            mine = _canon(c, props)
            have = _kid(pconf, name)
            if have is not None:
                if _canon(have, props) != mine and _alone(r.plugin, removed):
                    # 남는 컴파일 실행이 없으면 플러그인 수준 값은 지운 실행만 쓰던 값으로 바꾼다
                    key = (id(r.plugin), name)
                    if key in ov_seen and _canon(ov_seen[key][0], props) != mine:
                        raise Refused(f"two removed compiler executions set `<{name}>` differently "
                                      f"({cs(ov_seen[key][1])} and {cs(eid)})")
                    if key not in ov_seen:
                        ov_seen[key] = (c, eid)
                        overrides.append((r.el, have, c, name))
                    continue
                if _canon(have, props) != mine:
                    stay = _staying(r.plugin, removed)
                    raise Refused(f"the removed execution {cs(eid)} sets the compiler setting `<{name}>` to "
                                  f"{cs(_shown_value(c, props))}, the compiler plugin's own configuration sets "
                                  f"{cs(_shown_value(have, props))}, and the compiler execution(s) "
                                  f"{_spans(stay, 3)} stay and compile with that value")
                continue
            key = (id(r.plugin), name)
            if key in planned:
                if _canon(planned[key][0], props) != mine:
                    raise Refused(f"two removed compiler executions set `<{name}>` differently "
                                  f"({cs(planned[key][1])} and {cs(eid)})")
                continue
            planned[key] = (c, eid)
            owner[key] = r.el
            names.setdefault(id(r.el), []).append(name)
    for (pid, name), (c, _eid) in planned.items():
        plugin = next(r.plugin for r in reaches if id(r.plugin) == pid)
        pconf = ed.child(plugin, "configuration")
        if pconf is None:
            pconf = ed._insert_ordered(plugin, "configuration")
        new = ed.copy_into(pconf, c)
        lv = _level_text(c, props)
        if lv is not None:
            new.text = lv                          # 레시피가 속성을 그대로 두고 release로 바꾸므로 풀린 값을 쓴다
            values.setdefault(id(owner[(pid, name)]), {})[name] = lv
    for ex_el, have, c, name in overrides:
        lv = _level_text(c, props)
        if not _kids(have) and not _kids(c):
            have.text = lv if lv is not None else c.text   # 값만 바꾼다. 주위의 공백과 주석은 그대로다
        else:
            parent = have.getparent()
            ed.remove_node(have)
            ed.copy_into(parent, c)
        if lv is not None:
            values.setdefault(id(ex_el), {})[name] = lv
        over.setdefault(id(ex_el), []).append(name)
    return names, dropped


def edit_pom(root: Path, module: str, *, effective: dict[str, str] | None = None,
             other_pom_texts: Iterable[str] = (), resources_placed: bool = False,
             other_inputs: list[tuple[str, str]] | None = None, files: Iterable[str] = (),
             system_paths: dict[str, str] | None = None) -> PomEdit:
    """모듈 pom에서 모듈 밖에서 읽던 것을 지운 새 내용과 지운 것의 목록을 반환한다.
    지울 컴파일 실행의 설정은 플러그인 수준으로 옮긴다. 다른 값과 부딪히거나, 지운 뒤에도 모듈 밖을 가리키면
    Refused를 던진다. 파일은 쓰지 않는다. ``other_pom_texts``는 다른 pom들의 내용이다. 그곳에서 쓰는 속성은 지우지 않는다.
    ``system_paths``(``follow_system_paths``의 결과)에 있는 파일을 가리키는 ``<systemPath>``는 새 자리로 바꾼다."""
    from sbmig.restructure.pom_editor import PomEditor
    rel = posixpath.join(module, "pom.xml") if module else "pom.xml"
    path = Path(root) / rel
    try:
        data = path.read_bytes()
        if len(data) > POM_READ_MAX:
            raise Refused(f"{cs(rel)} is too large to read")
        if b"<!DOCTYPE" in data or b"<!doctype" in data:
            raise Refused(f"{cs(rel)} has a DOCTYPE and is not edited")
        ed = PomEditor(path)
    except Refused:
        raise
    except Exception as e:
        raise Refused(f"{cs(rel)} could not be read ({type(e).__name__})") from e
    props = module_properties(Path(root), module, effective)
    j = _Judge(Path(root), module, props)
    reaches = find_reaches(ed.root, j, other_inputs, list(files))
    if not reaches:
        raise Refused(f"{cs(rel)} names no folder outside the module that sbmig knows how to remove")
    for r in reaches:
        if r.unnamed:
            task, info = r.unnamed[0]
            if "folder" in info:
                raise Refused(f"the removed {r.label} writes into {cs(info['folder'])}, which the build of "
                              f"{cs(info.get('module') or '.')} packages, with a task whose files sbmig cannot name "
                              f"({task}), so it is not removed")
            raise Refused(f"the removed {r.label} has a task that writes to a path sbmig cannot resolve ({task}) "
                          "while another module packages a folder of this module, so it is not removed")
    over: dict[int, list[str]] = {}
    values: dict[int, dict[str, str]] = {}
    carried, dropped = _carry_compiler_settings(ed, reaches, props, j, over, values)
    removals: list[Removal] = []
    touched_plugins: list[Any] = []
    removed_text: list[str] = []
    from lxml import etree
    compiler_hit = False
    for r in reaches:
        removed_text.append(etree.tostring(r.el, encoding="unicode", with_tail=False))
        if r.plugin is not None and r.plugin not in touched_plugins:
            touched_plugins.append(r.plugin)
        if r.plugin is not None and _txt(_kid(r.plugin, "artifactId")) == _COMPILER and r.kind == "execution":
            compiler_hit = True
        names = carried.get(id(r.el), [])
        parent = r.el.getparent()
        ed.remove_node(r.el)
        while parent is not None and _local(parent) in ("resources", "webResources", "executions", "configuration"):
            grand = parent.getparent()
            if ed.children(parent) or (parent.text or "").strip():
                break
            ed.remove_if_empty(parent)
            parent = grand
        removals.append(Removal(r.what, r.kind, label=r.label, taken=list(r.taken), gone=list(r.gone),
                                carried=list(names), dropped=list(dropped.get(id(r.el), [])),
                                overridden=list(over.get(id(r.el), [])),
                                values=dict(values.get(id(r.el), {}))))
    if compiler_hit:
        for pl in touched_plugins:
            if _txt(_kid(pl, "artifactId")) != _COMPILER:
                continue
            for ex in _switched_off_defaults(pl):
                removed_text.append(etree.tostring(ex, encoding="unicode", with_tail=False))
                parent = ex.getparent()
                label = _exec_label(_COMPILER, ex)
                removals.append(Removal(f"{label}: Maven's own compile step, switched off", "switch", label=label))
                ed.remove_node(ex)
                ed.remove_if_empty(parent)
    if resources_placed:
        # 계획이 src/main/resources에 파일을 두면 꺼 둔 기본 리소스 복사를 다시 켠다. 테스트 리소스는 그대로 둔다
        for pl in _kids(_kid(_kid(ed.root, "build"), "plugins"), "plugin"):
            if _txt(_kid(pl, "artifactId")) != _RESOURCES:
                continue
            for ex in _kids(_kid(pl, "executions"), "execution"):
                if _txt(_kid(ex, "id")) != "default-resources" or _txt(_kid(ex, "phase")) != "none":
                    continue
                removed_text.append(etree.tostring(ex, encoding="unicode", with_tail=False))
                parent = ex.getparent()
                label = _exec_label(_RESOURCES, ex)
                removals.append(Removal(f"{label}: Maven's own resource copy, switched off", "switch-resources",
                                        label=label))
                ed.remove_node(ex)
                ed.remove_if_empty(parent)
                if pl not in touched_plugins:
                    touched_plugins.append(pl)
    for pl in touched_plugins:
        rest = [c for c in _kids(pl) if _local(c) not in ("groupId", "artifactId", "version")]
        if not rest and pl.getparent() is not None:
            plugins = pl.getparent()
            what = f"the {cs(_txt(_kid(pl, 'artifactId')))} entry, empty now"
            removals.append(Removal(what, "plugin", label=what))
            ed.remove_node(pl)
            ed.remove_if_empty(plugins)
    pointed = 0
    if system_paths:
        by_lower = {s.lower(): s for s in system_paths}
        for el, editable in _system_paths(ed.root):
            src = _named_source(j, _txt(el), system_paths, by_lower) if editable else None
            if src is not None:
                el.text = "${project.basedir}/" + posixpath.relpath(system_paths[src], module or ".")
                pointed += 1
    # 지운 부분만 쓰던 속성을 지운다. 남은 pom과 다른 pom이 쓰는 속성은 둔다
    others = "\n".join(other_pom_texts)
    wanted = {m.group(1) for t in removed_text for m in _PROP_RE.finditer(t)}
    gone: list[str] = []
    props_el = ed.child(ed.root, "properties")
    progress = True
    while progress and props_el is not None:
        progress = False
        text = ed.to_string()
        for p in list(ed.children(props_el)):
            name = _local(p)
            if name not in wanted or name in gone:
                continue
            ref = "${" + name + "}"
            own = etree.tostring(p, encoding="unicode", with_tail=False)
            if text.count(ref) - own.count(ref) > 0 or ref in others:
                continue                                   # 남은 pom이나 다른 pom이 쓴다
            ed.remove_node(p)
            gone.append(name)
            wanted |= {m.group(1) for m in _PROP_RE.finditer(own)}
            progress = True
            break
    if props_el is not None and not ed.children(props_el):
        ed.remove_if_empty(props_el)
    if gone:
        removals.append(Removal("properties " + ", ".join(f"{cs(g)}" for g in gone), "property",
                                label="properties", gone=[f"{cs(g)}" for g in gone]))
    left = find_reaches(ed.root, _Judge(Path(root), module, props))
    if left:
        raise Refused(f"{cs(rel)} would still reach outside the module ({left[0].what})")
    stopped = list(dict.fromkeys(r for x in reaches for r in x.roots))
    filters: dict[str, tuple[list[str], list[str]]] = {}
    for x in reaches:
        for r in x.roots:
            if x.includes or x.excludes:
                filters[r] = (list(x.includes), list(x.excludes))
    return PomEdit(data=ed.to_bytes(), removals=removals, stopped_roots=stopped, stopped_filters=filters,
                   fed=[x for r in reaches for x in r.fed], system_paths=pointed)


# ------------------------------------------------------------------ 클래스패스의 java 파일
SOURCE_COPIES = "source-copies"


def java_split(listing: dict[str, Any], uncompiled: Iterable[str] = ()
               ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """목록의 클래스패스 java 파일(``java_sources``)을 (소스 사본, 보통 파일)로 나눠 반환한다.
    소스 사본은 같은 산출물의 클래스가 그 파일에서 컴파일된 java 파일이다. 나머지는 보통 리소스 파일이다.
    ``uncompiled``는 원래 빌드가 컴파일하지 못한 소스다. 그 파일도 소스 사본으로 본다."""
    compiled = {(str(e.get("artifact") or ""), str(e.get("source") or "")) for e in listing.get("entries") or []
                if isinstance(e, dict) and e.get("kind") == "class" and e.get("source")}
    loose = set(uncompiled)
    copies: list[dict[str, Any]] = []
    plain: list[dict[str, Any]] = []
    for r in listing.get("java_sources") or []:
        if not isinstance(r, dict):
            continue
        src = str(r.get("source") or "")
        (copies if src and ((str(r.get("artifact") or ""), src) in compiled or src in loose) else plain).append(r)
    return copies, plain


def with_java(listing: dict[str, Any], uncompiled: Iterable[str] = ()) -> dict[str, Any]:
    """정규화가 계획하고 증명할 목록을 반환한다. 소스 사본이 아닌 클래스패스 java 파일을 리소스 항목으로 넣는다.
    원래 목록은 바꾸지 않는다. 소스 사본은 어느 쪽에도 넣지 않는다."""
    _copies, plain = java_split(listing, uncompiled)
    if not plain:
        return listing
    out = dict(listing)
    out["entries"] = list(listing.get("entries") or []) + [{**r, "kind": "resource", "java": True} for r in plain]
    return out


def proof_listing(listing: dict[str, Any], uncompiled: Iterable[str] = ()) -> dict[str, Any]:
    """정규화가 계획하고 증명할 목록을 반환한다. ``with_java``에 더해, WAR의 ``WEB-INF/lib``에 든 jar 가운데 올린
    파일과 바이트가 같은 것(``lib_files``)을 웹 파일 항목으로 넣는다. 원래 목록은 바꾸지 않는다.
    ``uncompiled``(원래 빌드가 컴파일하지 못한 소스)의 java 파일은 리소스 항목으로 넣지 않는다.

    Such a jar is a file the removed copy carried (an antrun `lib/**` include), not a library Maven resolved: it is
    moved to `src/main/webapp/WEB-INF/lib/<name>` and compared by its bytes both ways like any page. A jar no upload
    file matches stays a library (never in `lib_files`)."""
    out = with_java(listing, uncompiled)
    libs = [r for r in listing.get("lib_files") or [] if isinstance(r, dict)]
    if not libs:
        return out
    out = dict(out)
    out["entries"] = list(out.get("entries") or []) + [{**r, "kind": "page", "lib": True} for r in libs]
    return out


def source_copies(listing: dict[str, Any], module: str, limit: int = 20) -> dict[str, Any] | None:
    """모듈 산출물의 소스 사본을 기록 한 줄로 반환한다(수와 앞의 이름). 없으면 None이다.
    컴파일하지 못한 소스의 사본은 넣지 않는다. 그 사본은 ``uncompiled_record``가 센다."""
    copies = [r for r in java_split(listing)[0] if str(r.get("module") or "") == module]
    if not copies:
        return None
    files = sorted({str(r.get("source") or "") for r in copies})
    arts = sorted({_built_artifact(r) for r in copies})
    return {"kind": SOURCE_COPIES, "label": "source copies", "what": f"{len(copies)} source copies",
            "count": len(copies), "files": files[:limit], "artifact": ", ".join(arts)}


FED_ELSEWHERE = "fed-elsewhere"
FED_LIMIT = 10_000                                 # 기록에 두는 파일 수의 상한. 보고서 절이 모두 적는다


def fed_record(fed: list[dict[str, str]]) -> list[dict[str, Any]]:
    """지운 플러그인 실행이 다른 모듈의 폴더에 복사해 주던 파일을 모듈과 폴더별로 묶는다.
    이제 그 복사를 하지 않는다는 것을 담당 팀에 알릴 기록이다. 파일 이름은 ``FED_LIMIT``개까지, 수는 전체를 남긴다."""
    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    for x in fed:
        key = (str(x.get("label") or ""), str(x.get("module") or ""), str(x.get("folder") or ""))
        rec = out.setdefault(key, {"kind": FED_ELSEWHERE, "label": key[0], "module": key[1], "folder": key[2],
                                   "what": f"files fed to {key[1]}", "entries": []})
        item = {"entry": str(x.get("entry") or ""), "source": str(x.get("source") or "")}
        if item not in rec["entries"]:
            rec["entries"].append(item)
    for rec in out.values():
        rec["count"] = len(rec["entries"])
        rec["entries"] = rec["entries"][:FED_LIMIT]          # 기록에는 앞의 것만 둔다. 수는 전체 수다
    return list(out.values())


def fed_line(rec: dict[str, Any]) -> str:
    """지운 실행이 다른 모듈이 산출물로 묶는 폴더에 넣던 파일을 이제 넣지 않는다는 인수인계 한 줄을 만든다.
    그 모듈을 결과에서 뺀 실행과 남긴 실행 모두에 맞는 문장이다."""
    entries = list(rec.get("entries") or [])
    n = int(rec.get("count") or len(entries))
    items = [f"{x['entry']} ({x['source']})" for x in entries]
    head = (f"{DONE_PREFIX}the removed {rec.get('label')} also copied {n} upload file(s) into "
            f"{cs(rec.get('folder') or '.')}, which the module {cs(rec.get('module') or '.')} packages; the normalised "
            "build does not, so add them to that module where it is still built (entry, upload file): ")
    full = "; the full list is in the section \"Layout normalisation\""
    line = head
    for k in range(min(6, len(items)), 0, -1):
        more = n - k
        line = (head + ", ".join(f"{cs(x)}" for x in items[:k])
                + (f" (+{more} more){full}" if more > 0 else ""))
        if len(line) <= LINE_LIMIT:
            break
    return line


def source_copies_line(rec: dict[str, Any]) -> str:
    """원래 산출물에 클래스와 함께 들어 있던 ``.java`` 파일이 이제 들어가지 않는다고 알리는 인수인계 줄을 만든다.
    줄이 길면 파일 이름을 줄이고 수는 그대로 쓴다."""
    n = int(rec.get("count") or 0)
    files = list(rec.get("files") or [])
    head = (f"{DONE_PREFIX}{n} `.java` file(s) that the as-is {cs(rec.get('artifact') or '?')} held beside the "
            "classes compiled from them are not packaged any more (their classes are, and the files are the "
            "module's sources now): ")
    line = head
    for k in range(min(6, len(files)), 0, -1):          # 보여 주는 이름 수를 줄여 한 줄에 맞춘다. 수는 전체 수다
        more = n - k
        line = head + ", ".join(f"{cs(x)}" for x in files[:k]) + (f" (+{more} more)" if more > 0 else "")
        if len(line) <= LINE_LIMIT:
            break
    return line


UNCOMPILED = "uncompiled-sources"


def uncompiled_record(files: Iterable[str], error: str, limit: int = 20, listing: dict[str, Any] | None = None,
                      module: str = "") -> dict[str, Any]:
    """원래 빌드가 컴파일하지 못한 소스를 기록으로 만든다(수, 첫 오류, 앞의 이름 ``limit``개).
    클래스가 없어서 산출물로 확인하지 못하고 소스 폴더만 보고 옮긴 파일이라, 담당 팀에 따로 알린다.
    ``listing``이 있으면 산출물에 들어 있던 그 소스의 복사본 수(``copies``)도 센다."""
    names = sorted(set(files))
    rec = {"kind": UNCOMPILED, "label": "uncompiled sources", "what": f"{len(names)} uncompiled sources",
           "count": len(names), "error": str(error or ""), "files": names[:limit]}
    loose = set(names)
    copies = [r for r in (listing or {}).get("java_sources") or [] if isinstance(r, dict)
              and str(r.get("module") or "") == module and str(r.get("source") or "") in loose]
    if copies:
        rec["copies"] = len(copies)
    return rec


# Maven이 컴파일한다고 기록했지만 class 파일이 남지 않은 모듈의 문장. 로그에 오류 문장이 없을 때 첫 오류 대신 쓴다
_CS_RE = r"(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)"
COMPILED_NOTHING = re.compile(rf"(?:module (?P<m>{_CS_RE})|the project root): Maven compiled (?P<n>\d+) Java "
                              r"source\(s\) and left no class file(?: \(\+(?P<more>\d+) more module\(s\)\))?")


def compiled_nothing_sentence(module: str, sources: int, more: int = 0) -> str:
    """Maven이 소스를 컴파일한다고 기록했는데 class 파일이 하나도 남지 않은 모듈을 한 문장으로 쓴다.
    오류를 출력하지 않고 실패한 컴파일에는 첫 오류가 없으므로, 보고서와 인수인계 줄이 그 대신 이 문장을 쓴다."""
    where = f"module {cs(module)}" if module else "the project root"
    return (f"{where}: Maven compiled {sources} Java source(s) and left no class file"
            + (f" (+{more} more module(s))" if more else ""))


def compiled_nothing_of(text: str) -> dict[str, Any] | None:
    """``compiled_nothing_sentence``가 만든 문장이면 {module, sources, more}를 반환한다. 다른 글이면 None이다.
    보고서가 이 문장을 컴파일 오류로 소개하지 않고 사실로 쓰려고 구분한다. 프로젝트 루트면 ``module``은 빈 문자열이다."""
    m = COMPILED_NOTHING.fullmatch(str(text or "").strip())
    if m is None:
        return None
    span = m.group("m") or ""
    name = span.strip("`")
    if span.startswith("``") and name.startswith(" ") and name.endswith(" "):
        name = name[1:-1]                          # 이름이 백틱으로 시작하거나 끝나면 cs가 안쪽에 빈칸을 넣는다
    return {"module": name, "sources": int(m.group("n")), "more": int(m.group("more") or 0)}


def _first_error_text(error: str) -> str:
    """문장의 괄호 안에 쓸 컴파일 실패의 까닭을 만든다. 로그의 오류는 첫 오류로, class 파일이 없다는 사실은 그대로 쓴다."""
    if compiled_nothing_of(error) is not None:
        return error
    return f"first error: {cs(error if len(error) <= 160 else error[:157] + '...')}"


def uncompiled_text(rec: dict[str, Any]) -> str:
    """컴파일하지 못한 소스를 옮긴 사실을 보고서 문장 하나로 만든다. 인수인계 줄도 이 문장으로 시작한다.
    산출물이 그 소스의 java 사본을 담고 있었으면 그 사본을 더는 넣지 않는다는 말을 덧붙인다."""
    k = int(rec.get("copies") or 0)
    held = (f"; the {k} `.java` file(s) the as-is artifact held as copies of them are not packaged any more"
            if k else "")
    return (f"The project as uploaded did not compile here ({_first_error_text(str(rec.get('error') or ''))}), so its "
            f"{int(rec.get('count') or 0)} source file(s) were moved by the compiler's source folder and its classes "
            f"were not compared{held}; "
            + ("the other files of the artifact were compared, and what differs is told separately."
               if rec.get("differs") else "every other file of the artifact is the same."))


def uncompiled_line(rec: dict[str, Any]) -> str:
    """컴파일하지 못한 소스를 옮겼다는 인수인계 한 줄을 만든다. 줄에 들어가는 만큼 이름을 넣고 수는 늘 쓴다."""
    text = uncompiled_text(rec)
    head = f"{DONE_PREFIX}{text[0].lower()}{text[1:-1]}; moved: "
    files = list(rec.get("files") or [])
    n = int(rec.get("count") or len(files))
    line = head[: -len("; moved: ")]
    for k in range(min(6, len(files)), 0, -1):
        more = n - k
        line = head + ", ".join(f"{cs(x)}" for x in files[:k]) + (f" (+{more} more)" if more > 0 else "")
        if len(line) <= LINE_LIMIT:
            break
    return line


# ------------------------------------------------------------------ 증명
def proof_compare(first: dict[str, Any], second: dict[str, Any], class_modules: Iterable[str] = ()
                  ) -> tuple[bool, dict[str, dict[str, int]], list[dict[str, str]]]:
    """두 목록을 양쪽으로 비교한다. (통과, 종류별 수, 차이 목록)을 반환한다.
    - 첫 목록의 항목은 두 번째 목록의 같은 모듈 산출물에 같은 경로, 같은 sha256으로 있어야 한다. 클래스도 내용을 본다.
      클래스가 들어 있는 자리(``WEB-INF/classes``나 안에 든 jar)는 달라도 된다. 다른 산출물은 같은 이름이면 된다
    - 두 번째 목록에만 있는 클래스, 리소스, 웹 파일, web.xml이 첫 목록의 모듈에 있으면 안 된다
    - ``class_modules``(원래 빌드가 컴파일하지 못한 모듈)의 클래스는 어느 쪽으로도 비교하지 않는다.
      오류가 있는 javac는 파일을 받는 순서에 따라 일부 클래스만 쓰므로 두 빌드의 클래스가 이동과 상관없이 다를 수 있다
    차이는 ``{"what": lost | changed | added, "kind", "path", "module"}``이다."""
    def key(e: dict[str, Any]) -> tuple[str, str, str]:
        return (str(e.get("module") or ""), str(e.get("kind") or ""), str(e.get("path") or ""))
    skip = set(class_modules)

    def kept(e: Any) -> bool:
        return isinstance(e, dict) and not (skip and e.get("kind") == "class" and str(e.get("module") or "") in skip)
    firsts = [e for e in first.get("entries") or [] if kept(e)]
    seconds = [e for e in second.get("entries") or [] if kept(e)]
    idx: dict[tuple[str, str, str], dict[str, Any]] = {}
    for e in seconds:
        idx.setdefault(key(e), e)
    counts: dict[str, dict[str, int]] = {}
    diffs: list[dict[str, str]] = []
    for e in firsts:
        mod, kind, path = key(e)
        c = counts.setdefault(kind, {"asis": 0, "found": 0})
        c["asis"] += 1
        other = idx.get((mod, kind, path))
        src = str(e.get("source") or "")
        if other is None:
            d = {"what": "lost", "kind": kind, "path": path, "module": mod, "source": src}
            if e.get("unread") and not src:
                d["unread"] = str(e.get("unread"))           # 첫 목록이 상한 때문에 읽지 못해 원래 파일을 몰랐다
            diffs.append(d)
            continue
        if kind != "deliverable":
            sha = str(e.get("sha256") or "")
            if not sha or sha != str(other.get("sha256") or ""):
                diffs.append({"what": "changed", "kind": kind, "path": path, "module": mod, "source": src})
                continue
        c["found"] += 1
    known = {key(e) for e in firsts}
    modules = {key(e)[0] for e in firsts}
    for e in seconds:
        k = key(e)
        if k[1] in KINDS and k[0] in modules and k not in known:
            diffs.append({"what": "added", "kind": k[1], "path": k[2], "module": k[0],
                          "source": str(e.get("source") or "")})
            known.add(k)
    return not diffs, counts, diffs


def difference_counts(diffs: list[dict[str, str]]) -> dict[str, int]:
    """차이를 없어진 항목, 내용이 달라진 항목, 새로 들어간 항목으로 나눠 센다. 차이가 없으면 빈 사전이다."""
    return {w: sum(1 for d in diffs if d["what"] == w) for w in ("lost", "changed", "added")} if diffs else {}


# 애플리케이션을 조립하는 배포 서술자. 목록에서 종류가 descriptor인 web.xml 밖의 것은 경로로 알아본다
_DEPLOYMENT_DESCRIPTORS = frozenset({
    "META-INF/application.xml", "META-INF/application-client.xml", "META-INF/ejb-jar.xml", "META-INF/persistence.xml",
    "META-INF/web-fragment.xml", "META-INF/context.xml", "META-INF/ra.xml"})


def wiring_check(listing: dict[str, Any]) -> Callable[[dict[str, str]], bool]:
    """차이 하나가 애플리케이션을 조립하는 파일의 것인지 답하는 함수를 원래 산출물 목록으로 만들어 반환한다.
    이런 파일을 잃으면 빌드는 되어도 필터나 컨텍스트가 등록되지 않는다. 그래서 차이가 하나뿐이어도 옮긴 채로 두지 않는다.
    클래스, 배포 서술자(``web.xml``과 ``META-INF``의 서술자), ``web.xml``이 이름을 대는 설정 파일이 그렇다.
    읽지 못한 ``web.xml``이 있으면 무엇을 가리키는지 모르므로 XML 파일을 모두 그런 파일로 본다."""
    names: set[str] = set()
    unread = False
    for e in listing.get("entries") or []:
        if isinstance(e, dict) and e.get("kind") == "descriptor":
            unread = unread or not isinstance(e.get("names"), list)
            names |= {str(n) for n in e.get("names") or []}
    # 이름은 Ant 패턴일 수 있다. 확장자는 산출물의 경로에서 본다
    named = _glob_any(tuple(sorted(names))) if names else None

    def wired(d: dict[str, str]) -> bool:
        kind, path = d["kind"], d["path"]
        if kind in ("class", "descriptor") or path in _DEPLOYMENT_DESCRIPTORS:
            return True
        if kind not in ("resource", "page"):
            return False
        return (unread and path.lower().endswith(".xml")) or bool(
            named is not None and path.lower().endswith(CONFIG_EXT) and named.match(path))
    return wired


def few_differences(diffs: list[dict[str, str]], counts: dict[str, dict[str, int]], share: float,
                    wired: Callable[[dict[str, str]], bool] = lambda d: d["kind"] in ("class", "descriptor")) -> bool:
    """차이가 있어도 옮긴 채로 둘 만큼 적으면 True를 반환한다. False면 호출한 쪽이 모두 되돌린다.
    ``counts``는 비교한 원래 항목의 종류별 수, ``share``는 ``normalize.keep_differences``다. 0이면 언제나 False다.
    - ``wired``(``wiring_check``)가 고른 파일은 하나만 달라도 False다. 예전 클래스가 섞이거나 등록과 컨텍스트가 빠지면
      빌드가 되어도 애플리케이션이 시작하지 않거나 옛 코드로 동작할 수 있다
    - 화면, 리소스, 다른 산출물은 종류마다 그 종류의 항목 수에서 비율을 구한다. 종류마다 하나까지는 언제나 된다.
      클래스가 많은 프로젝트가 화면을 모두 잃는 일이 없게 다른 종류의 수는 섞지 않는다
    없어진 것, 달라진 것, 새로 들어간 것을 모두 더해 센다."""
    if share <= 0 or any(wired(d) for d in diffs):
        return False
    by_kind: dict[str, int] = {}
    for d in diffs:
        by_kind[d["kind"]] = by_kind.get(d["kind"], 0) + 1
    return all(n <= max(1, int(share * int(counts.get(k, {}).get("asis", 0)))) for k, n in by_kind.items())


def diff_text(d: dict[str, str]) -> str:
    """옮기기 전후의 산출물에서 다른 항목 하나를 저널과 기록에 남길 한 줄로 만든다."""
    return f"{d['what']}: {d['kind']} {cs(d['path'])} of {cs(d['module'] or '.')}"


def proof_why(diffs: list[dict[str, str]], moved: set[str] | None = None) -> str:
    """증명이 실패한 이유를 차이의 종류마다 한 문장씩, 이름은 다섯 개까지 넣어 만든다.
    ``moved``는 이 단계가 옮기거나 덮어쓴 파일이다. 그 밖의 파일이 달라졌으면 빌드에 따라 바뀌는 값일 수 있다고 쓴다.
    새로 들어간 항목은 프로젝트의 원래 파일(클래스면 그 java 파일)로 이름을 대고, 모르면 산출물 안 경로로 댄다.
    인수인계 한 줄에 들어가지 않으면 종류마다 보여 주는 이름 수를 줄인다(수는 그대로 쓴다)."""
    for k in (5, 3, 2, 1):
        why = _proof_why(diffs, moved or set(), k)
        if len(why) <= LINE_LIMIT - 160:
            break
    return why


def _proof_why(diffs: list[dict[str, str]], moved: set[str], k: int) -> str:
    """``proof_why``의 문장을 만든다. 차이를 종류별로 나누고 종류마다 이름을 ``k``개까지 쓴다."""
    parts: list[str] = []
    lost = [d["path"] for d in diffs if d["what"] == "lost" and not d.get("unread")]
    unread = [d["path"] for d in diffs if d["what"] == "lost" and d.get("unread")]
    changed_classes = [d["path"] for d in diffs if d["what"] == "changed" and d["kind"] == "class"]
    changed_ours = [d["path"] for d in diffs if d["what"] == "changed" and d["kind"] != "class"
                    and d.get("source") in moved]
    changed_other = [d.get("source") or d["path"] for d in diffs if d["what"] == "changed" and d["kind"] != "class"
                     and d.get("source") not in moved]
    added = [d.get("source") or d["path"] for d in diffs if d["what"] == "added"]
    if unread:
        parts.append(f"the original artifacts held {len(unread)} entry(ies) sbmig could not read within its size "
                     f"limits ({_spans(unread, k)}), so it could not tell which upload file each came from and did not "
                     "move them")
    if lost:
        parts.append(f"the rebuilt artifacts lack {len(lost)} entry(ies) the original held ({_spans(lost, k)})")
    if changed_classes:
        parts.append(f"{len(changed_classes)} class(es) came out different from the original build "
                     f"({_spans(changed_classes, k)})")
    if changed_ours:
        parts.append(f"{len(changed_ours)} file(s) have other content than in the original artifacts "
                     f"({_spans(changed_ours, k)})")
    if changed_other:
        parts.append(f"{len(changed_other)} file(s) sbmig did not move have other content in the two builds "
                     f"({_spans(changed_other, k)}): the usual causes are a build-time value (a timestamp, a build "
                     "number) or a property only the removed settings defined, and the module is left as it is")
    if added:
        parts.append(f"the module's own folders hold {len(added)} file(s) the original build did not package "
                     f"({_spans(added, k)}): remove them or wire them into the build and run again")
    return "; ".join(parts)


@functools.lru_cache(maxsize=8192)
def _glob_src(pattern: str) -> str:
    """Maven의 includes / excludes 패턴(``**/legacy/**``)을 정규식 문자열로 바꾼다. 같은 패턴은 한 번만 바꾼다."""
    p = pattern.strip().replace("\\", "/")
    if p.endswith("/"):
        p += "**"
    out, i = "", 0
    while i < len(p):
        if p.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif p.startswith("**", i):
            out, i = out + ".*", i + 2
        elif p[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif p[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(p[i]), i + 1
    return out


def _glob_re(pattern: str) -> re.Pattern[str]:
    """Maven의 includes / excludes 패턴 하나를 정규식으로 바꾼다."""
    return _glob_any((pattern,))


@functools.lru_cache(maxsize=256)
def _glob_any(patterns: tuple[str, ...]) -> re.Pattern[str]:
    """패턴 여러 개 가운데 하나에 맞는지 보는 정규식 하나를 만든다. 같은 패턴 묶음은 한 번만 컴파일한다."""
    return re.compile("(?:" + "|".join(f"(?:{_glob_src(x)})" for x in patterns) + ")$")


def compiled_by(rel: str, includes: list[str], excludes: list[str]) -> bool:
    """소스 폴더 기준 경로가 includes / excludes 패턴으로 컴파일 대상인지 반환한다. includes가 없으면 모든 java다.
    패턴 묶음은 정규식 하나로 한 번만 컴파일한다(파일 수와 패턴 수의 곱만큼 컴파일하지 않는다)."""
    if includes and not _glob_any(tuple(includes)).match(rel):
        return False
    return not (excludes and _glob_any(tuple(excludes)).match(rel))


def uncompiled_sources(java_files: Iterable[str], roots: Iterable[str], listing: dict[str, Any], module: str,
                       filters: dict[str, tuple[list[str], list[str]]] | None = None) -> list[str]:
    """지우려는 컴파일 설정의 소스 폴더에 있는데 원래 산출물 목록의 어떤 클래스도 원래 파일로 대지 않는 java 파일을 반환한다.
    ``package-info.java``와 ``module-info.java``, 그 실행의 includes / excludes가 뺀 파일은 넣지 않는다.
    빈 목록이면 목록이 그 폴더를 모두 설명한다."""
    roots = [r for r in roots if r is not None]
    if not roots:
        return []
    known = class_sources(listing, module)
    out: list[str] = []
    for f in sorted(java_files):
        if posixpath.basename(f) in ("package-info.java", "module-info.java") or f in known:
            continue
        for r in roots:
            if not _inside(f, r):
                continue
            inc, exc = (filters or {}).get(r, ([], []))
            if compiled_by(f[len(r):].lstrip("/") if r else f, inc, exc):
                out.append(f)
            break
    return out


def compile_filters(root: Path, module: str, effective: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """모듈의 컴파일러 플러그인이 컴파일할 파일을 고르는 includes / excludes 패턴을 모아 반환한다.
    일부러 컴파일하지 않는 소스를 "컴파일하지 못했다"고 세지 않게 하려는 것이다.
    패턴이 없거나 pom을 읽지 못하면 둘 다 빈 목록이고, 모든 소스를 컴파일 대상으로 본다."""
    rel = posixpath.join(module, "pom.xml") if module else "pom.xml"
    try:
        el = _parse((Path(root) / rel).read_bytes())
    except Exception:  # noqa: BLE001 - 읽지 못하면 거르는 설정이 없다고 본다
        return [], []
    props = module_properties(Path(root), module, effective)
    inc: list[str] = []
    exc: list[str] = []
    for pl in _kids(_kid(_kid(el, "build"), "plugins"), "plugin"):
        if _txt(_kid(pl, "artifactId")) != _COMPILER:
            continue
        confs = [_kid(pl, "configuration")] + [_kid(ex, "configuration") for ex in _kids(_kid(pl, "executions"),
                                                                                         "execution")
                                               if _txt(_kid(ex, "phase")) != "none"]
        for c in confs:
            more_inc, more_exc = _config_filters(c, props)
            inc += more_inc
            exc += more_exc
    return inc, exc


def output_folders(root: Path, module: str, effective: dict[str, str] | None = None) -> list[str] | None:
    """모듈의 원래 빌드가 클래스를 쓰는 폴더를 프로젝트 기준 경로로 반환한다. pom을 읽지 못하면 None이다.
    ``<build><outputDirectory>``(기본 ``target/classes``)와 컴파일 실행이 따로 적은 ``outputDirectory``다."""
    rel = posixpath.join(module, "pom.xml") if module else "pom.xml"
    try:
        el = _parse((Path(root) / rel).read_bytes())
    except Exception:  # noqa: BLE001 - 읽지 못하면 모른다고 답한다
        return None
    j = _Judge(Path(root), module, module_properties(Path(root), module, effective))
    build = _kid(el, "build")
    out: list[str] = []

    def add(raw: str) -> None:
        r = j.rel(raw)
        if r is not None and r not in out:
            out.append(r)
    add(_txt(_kid(build, "outputDirectory")) or "${project.build.directory}/classes")
    for pl in _kids(_kid(build, "plugins"), "plugin"):
        if _txt(_kid(pl, "artifactId")) != _COMPILER:
            continue
        for ex in _kids(_kid(pl, "executions"), "execution"):
            od = _txt(_kid(_kid(ex, "configuration"), "outputDirectory"))
            if od and _txt(_kid(ex, "phase")) != "none":
                add(od)
    return out


def _was_built(root: Path, module: str, outs: list[str], effective: dict[str, str] | None) -> bool:
    """이번 원래 빌드가 그 모듈을 빌드했는지 본다. 빌드 폴더나 출력 폴더가 복사본에 있으면 빌드한 것이다.
    복사본에는 올린 ``target/``이 없으므로 그 폴더는 이번 빌드가 만든 것이다."""
    if any((root / o).is_dir() for o in outs):
        return True
    rel = posixpath.join(module, "pom.xml") if module else "pom.xml"
    try:
        el = _parse((root / rel).read_bytes())
    except Exception:  # noqa: BLE001 - 읽지 못하면 빌드했다고 본다
        return True
    j = _Judge(root, module, module_properties(root, module, effective))
    d = j.rel(_txt(_kid(_kid(el, "build"), "directory")) or "${project.build.directory}")
    return d is None or (root / d).is_dir()


@dataclass
class CompileFacts:
    """모듈마다 원래 빌드가 소스를 컴파일했는지 출력 폴더로 본 결과를 담는 클래스.
    ``no_class``: (폴더, java 수) 출력 폴더에 class 파일이 없다. ``elsewhere``: (폴더, class 수) 컴파일했지만
    원래 산출물 목록에 그 클래스가 없다. ``unreadable``: 출력 폴더를 정하지 못한 모듈이다."""
    no_class: list[tuple[str, int]] = field(default_factory=list)
    elsewhere: list[tuple[str, int]] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)


def compile_facts(root: Path, modules: Iterable[tuple[str, str]], listing: dict[str, Any],
                  effective: dict[str, str] | None = None) -> CompileFacts:
    """Java 소스가 있는 모듈마다 원래 빌드가 그 소스를 컴파일했는지 출력 폴더의 class 파일로 정한다.
    - 출력 폴더에 class 파일이 하나도 없으면 컴파일하지 못한 것이다
    - class 파일은 있는데 원래 산출물 목록에 그 소스의 클래스가 없으면 컴파일은 했고 다른 곳에 묶은 것이다
    packaging이 pom인 모듈, 이번 빌드의 reactor에 없어 빌드 폴더가 없는 모듈은 보지 않는다. 테스트 소스, ``package-info``와 ``module-info``는 세지 않는다.

    `modules`: (folder relative to `root`, packaging); `root` is the copy the as-is build ran in, so the output
    folders exist. Whether the module compiled is a fact of the build's output folder, never of the listing: a WAR
    whose classes go to an attached `-classes.jar` compiled. "Packaged elsewhere" is said only for a module whose
    own artifact the listing read (an artifact under its `target/` or an entry of that module): a jar inside an EAR
    is an archive two levels down the listing never opens, and is left as before. A listed class counts for a
    module when its `source` lies under the module's roots or its class path names one of those java files."""
    facts = CompileFacts()
    classes = [e for e in listing.get("entries") or [] if isinstance(e, dict) and e.get("kind") == "class"]
    sources = {str(e.get("source") or "") for e in classes}
    listed = {str(e.get("module") or "") for e in listing.get("entries") or [] if isinstance(e, dict)}
    arts = [str(a).replace("\\", "/") for a in listing.get("artifacts") or []]
    tails = set()
    for e in classes:
        path = str(e.get("path") or "")
        if path.endswith(".class"):
            tails.add(re.sub(r"\$[^/]*$", "", path[:-len(".class")]) + ".java")
    for module, packaging in modules:
        if (packaging or "jar") == "pom":
            continue
        roots = compiled_source_roots(Path(root), module, effective)
        if not roots:
            continue
        inc, exc = compile_filters(Path(root), module, effective)
        count = 0
        seen = False
        for r in roots:
            base = Path(root) / r
            if not base.is_dir():
                continue
            for f in sorted(base.rglob("*.java")):
                if not f.is_file() or f.name in ("package-info.java", "module-info.java"):
                    continue
                rel = f.relative_to(base).as_posix()
                if not compiled_by(rel, inc, exc):
                    continue
                count += 1
                if not seen and (posixpath.join(r, rel) in sources or rel in tails):
                    seen = True
        if not count:
            continue
        outs = output_folders(Path(root), module, effective)
        if outs is None:
            facts.unreadable.append(module)
            continue
        if not _was_built(Path(root), module, outs, effective):
            continue                       # 이번 빌드의 reactor에 없는 모듈이다(빌드 폴더가 생기지 않았다)
        n_class = sum(1 for o in outs if (Path(root) / o).is_dir()
                      for f in (Path(root) / o).rglob("*.class") if f.is_file())
        if n_class == 0:
            facts.no_class.append((module, count))
        elif not seen:
            own = (module + "/target/") if module else "target/"
            if module in listed or any(a.startswith(own) for a in arts):
                facts.elsewhere.append((module, n_class))
    return facts


def artifact_ids(root: Path, modules: Iterable[str]) -> dict[str, str]:
    """모듈 폴더마다 pom의 artifactId를 반환한다. 빌드 로그의 모듈 이름으로 폴더를 찾을 때 쓴다.
    pom을 읽지 못한 모듈은 넣지 않는다."""
    out: dict[str, str] = {}
    for module in modules:
        try:
            el = _parse((Path(root) / module / "pom.xml").read_bytes())
        except Exception:  # noqa: BLE001 - 읽지 못한 pom의 모듈은 이름을 모르는 것으로 둔다
            continue
        aid = _txt(_kid(el, "artifactId"))
        if aid:
            out[module] = aid
    return out


def only_package_info(root: Path, module: str, effective: dict[str, str] | None = None) -> bool:
    """모듈의 소스 폴더에 있는 java 파일이 모두 ``package-info.java``면 True를 반환한다.
    이런 파일은 컴파일에 성공해도 class 파일이 없을 수 있어, 컴파일하지 못한 것으로 세지 않는다.
    소스 폴더를 정하지 못했거나 java 파일이 없으면 False다."""
    names = {f.name for r in compiled_source_roots(Path(root), module, effective) or []
             if (Path(root) / r).is_dir() for f in (Path(root) / r).rglob("*.java")}
    return names == {"package-info.java"}


def class_sources(listing: dict[str, Any], module: str) -> set[str]:
    """원래 산출물의 클래스가 어느 java 파일에서 나왔는지 모아 반환한다. 원래 빌드가 실제로 컴파일한 소스다.
    소스 폴더에 있는데 여기 없는 파일은 컴파일되지 않은 것으로 본다."""
    return {str(e.get("source") or "") for e in listing.get("entries") or []
            if isinstance(e, dict) and e.get("kind") == "class" and str(e.get("module") or "") == module}


_SOURCE_LEVEL = re.compile(r"(Source option \d+ is no longer supported|release version \d+ not supported|"
                           r"Target option \d+ is no longer supported)", re.IGNORECASE)


def _named(head: str, files: list[str], tail: str, budget: int) -> str:
    """거절 이유에 파일 이름을 넣는다. ``budget``자 안에 들어가게 이름 수를 5개에서 줄이고, 하나는 넘쳐도 쓴다."""
    for n in range(min(5, len(files)), 0, -1):
        text = head + _spans(files, n) + tail
        if len(text) <= budget or n == 1:
            return text
    return head + tail


def uncompiled_why(files: list[str], first_error: str, jdk: str = "this JDK") -> str:
    """원래 빌드가 컴파일 오류를 냈고 그 소스를 설명할 수 없어 정규화하지 않는 이유 한 줄을 만든다.
    줄에 들어가는 만큼 파일 이름을 넣고 수는 늘 쓴다. 소스 수준 오류일 때만 source / target을 말한다.
    ``jdk``는 원래 빌드를 실행한 JDK의 이름이다(``JDK 8``). JDK가 하나뿐인 실행은 ``this JDK``다."""
    err = f"; {_first_error_text(first_error)}" if first_error else ""
    advice = (f"raise the compiler's source / target to a level {jdk} compiles, then run again"
              if _SOURCE_LEVEL.search(first_error or "") else f"make these sources compile on {jdk}, then run again")
    return _named(f"the original build did not compile {len(files)} source file(s) on {jdk}: ",
                  files, f"{err}; sbmig cannot tell what the artifact holds, so {advice}", LINE_LIMIT - 130)


def outdated_why(listing: dict[str, Any], jdk: str = "this JDK") -> str:
    """다시 한 원래 빌드의 war 플러그인이 다른 빌드 단계가 넣은 파일을 지워 정규화하지 않는 이유 한 줄을 만든다.
    빌드를 다시 하며 바꾼 플러그인을 괄호 안에 쓰고, 줄에 들어가는 만큼 지운 파일 이름을 넣는다. 수는 늘 쓴다."""
    od = dict(listing.get("outdated_deleted") or {})
    names = [str(x) for x in od.get("names") or []]
    n = int(od.get("count") or len(names))
    changes = []
    for a in listing.get("adjustments") or []:
        if not isinstance(a, dict):
            continue
        aid = str(a.get("plugin") or "").split(":")[-1]
        if a.get("kind") == "unpinned":
            changes.append(f"another version of {cs(aid)}")
        elif a.get("kind") == "skipped":
            changes.append(f"{cs(aid)} skipped")
    how = f" ({', '.join(changes)})" if changes else ""
    head = (f"the upload was rebuilt here after its own build did not run on {jdk}{how}; that build removed {n} "
            "file(s) other build steps had put into the web application")
    tail = ", so the as-is artifact is not the one the project's own build makes"
    text = head + tail
    for k in range(min(5, len(names)), 0, -1):
        more = n - k
        text = (head + " (" + ", ".join(f"{cs(x)}" for x in names[:k]) + (f", +{more} more" if more > 0 else "")
                + ")" + tail)
        if len(text) <= LINE_LIMIT - 150:
            break
    return text


def unaccounted_why(files: list[str], roots: list[str], listing: dict[str, Any], module: str) -> str:
    """컴파일 오류는 없는데 목록이 설명하지 못하는 소스 때문에 정규화하지 않는 이유 한 줄을 만든다. 사실만 말한다."""
    known = class_sources(listing, module)
    empty = [r for r in roots if r is not None and not any(_inside(k, r) for k in known)]
    empty_files = [f for f in files if any(_inside(f, r) for r in empty)]
    if empty and len(empty_files) == len(files):
        where = ", ".join(f"{cs(r)}" for r in empty[:3])
        return (f"the original build produced no class from {where} ({len(files)} source file(s)), so sbmig cannot "
                "tell what the artifact needs from it; the module is left as it is")
    return _named(f"{len(files)} source file(s) produced no class of their own name in the original artifact (",
                  files, "): a file whose types have other names, or a file the build leaves out in a way sbmig does "
                  "not read; the module is left as it is", LINE_LIMIT - 130)


def unread_compile(listing: dict[str, Any], module: str, stopped_roots: Iterable[str],
                   loose: Iterable[str] = ()) -> tuple[list[str], int]:
    """컴파일하지 못한 빌드의 산출물이 담은 java 파일 가운데, 지울 컴파일 설정의 소스 폴더에 없는 것을 찾는다.
    그 파일이 든 소스 폴더(파일이 많은 순서)와 파일 수를 반환한다. 이런 파일은 pom이 sbmig가 읽지 못하는 방식으로
    컴파일하는 소스일 수 있다. 클래스가 없다고 리소스로 옮기면 소스를 잃으므로, 하나라도 있으면 정규화하지 않는다.
    수가 0이면 모든 java 파일을 옮길 곳을 컴파일 설정으로 정할 수 있다. 모듈 안의 파일은 옮기지 않으므로 세지 않는다."""
    roots = [r for r in stopped_roots if r is not None]
    folders: dict[str, set[str]] = {}
    for r in java_split(listing, loose)[1]:
        src = _safe_rel(str(r.get("source") or ""))
        if src is None or str(r.get("module") or "") != module or _inside(src, module):
            continue
        if not any(_inside(src, x) for x in roots):
            folders.setdefault(_strip_tail(src, str(r.get("path") or "")), set()).add(src)
    names = sorted(folders, key=lambda f: (-len(folders[f]), f))
    return names, len(set().union(*folders.values()))


def unread_compile_why(pom: str, folders: list[str], n: int) -> str:
    """산출물이 담은 java 파일을 pom이 어떻게 컴파일하는지 읽지 못해 정규화하지 않는 이유 한 줄을 만든다."""
    why = ""
    for k in (3, 2, 1):                            # 폴더 이름이 길면 보여 주는 수를 줄인다
        why = (f"the original build did not compile here, and its artifact holds {n} `.java` file(s) from "
               f"{_spans([f or '.' for f in folders], k)} without their classes; sbmig does not read how {cs(pom)} "
               "compiles them, so it cannot tell sources from plain files; the module is left as it is")
        if len(why) <= LINE_LIMIT - 130:
            break
    return why


# ------------------------------------------------------------------ 남은 파일과 Ant
def left_files(files: Iterable[str], tops: Iterable[str], moved_sources: set[str]) -> dict[str, list[str]]:
    """파일을 옮긴 원래 폴더(``tops``)에 옮기지 않고 남은 파일을 폴더별로 반환한다.
    산출물에 들어가지 않던 파일이라 옮길 근거가 없었던 것이다. 담당 팀이 확인하도록 인수인계 줄로 알린다."""
    out: dict[str, list[str]] = {}
    tops = sorted(set(tops), key=len, reverse=True)
    for f in sorted(files):
        if f in moved_sources:
            continue
        top = next((t for t in tops if _inside(f, t)), None)
        if top is not None:
            out.setdefault(top, []).append(f)
    return out


def ant_files_naming(root: Path, ant_files: Iterable[str], moved: set[str]) -> dict[str, list[str]]:
    """Ant ``build.xml``마다 옮긴 파일이나 옮긴 파일이 있던 폴더를 가리키는 경로를 반환한다. 없으면 빈 dict다.
    경로는 build.xml의 ``basedir``을 기준으로 푼다. Ant 속성이 든 값은 보지 않는다."""
    root = Path(root)
    dirs: set[str] = set()
    for m in moved:
        d = posixpath.dirname(m)
        while d:
            dirs.add(d)
            d = posixpath.dirname(d)
    out: dict[str, list[str]] = {}
    for rel in sorted(ant_files):
        try:
            el = _parse((root / rel).read_bytes())
        except Exception:  # noqa: BLE001 - 읽지 못한 build.xml은 말하지 않는다
            continue
        if _local(el) != "project":
            continue
        base = posixpath.normpath(posixpath.join(posixpath.dirname(rel) or ".", el.get("basedir") or "."))
        hits: list[str] = []
        own = posixpath.dirname(rel)
        for node in el.iter():
            if node is el or not isinstance(getattr(node, "tag", None), str):
                continue
            for a in _ANT_PATH_ATTRS:
                v = node.get(a)
                if not v or "${" in v or v.startswith("/"):
                    continue
                p = posixpath.normpath(posixpath.join(base, v.replace("\\", "/")))
                if p.startswith(".."):
                    continue
                p = "" if p == "." else p
                if not p or _inside(own, p):
                    continue                           # build.xml이 있는 폴더나 그 위 폴더는 옮긴 곳이 아니다
                if (p in moved or p in dirs) and p not in hits:
                    hits.append(p)
        if hits:
            out[rel] = hits
    return out




# ------------------------------------------------------------------ 인수인계 문장
def _spans(items: Iterable[str], limit: int = 6) -> str:
    """이름을 코드 표기로 ``limit``개까지 나열하고 나머지는 개수로 쓴다."""
    items = list(items)
    shown = ", ".join(f"{cs(x)}" for x in items[:limit])
    return shown + (f" (+{len(items) - limit} more)" if len(items) > limit else "")


def _fit(head: str, items: list[str], tail: str = "") -> str:
    """``head`` + 이름 목록 + ``tail``이 ``LINE_LIMIT`` 안에 들어가도록 보여 줄 이름 수를 줄여 한 줄을 만든다."""
    for n in range(min(6, len(items)), 0, -1):
        line = head + _spans(items, n) + tail
        if len(line) <= LINE_LIMIT:
            return line
    return head + _spans(items, 1) + tail


def _first(items: list[str], k: int, noun: str = "tasks") -> str:
    """목록의 앞 ``k``개를 잇는다. 다 보여 주지 못하면 전체 수를 앞에 쓴다."""
    if k >= len(items):
        return ", ".join(items)
    return f"{len(items)} {noun}, the first {k}: " + ", ".join(items[:k])


def _capped(items: list[str], budget: int, noun: str = "tasks") -> str:
    """설명 목록을 ``budget`` 글자 안에서 잇는다. 넘치면 전체 수와 앞의 것들만 쓴다."""
    whole = ", ".join(items)
    if len(whole) <= budget:
        return whole
    shown: list[str] = []
    for it in items:
        if len(", ".join(shown + [it])) > budget - 40:
            break
        shown.append(it)
    if not shown:
        return f"{len(items)} {noun}"
    return f"{len(items)} {noun}, the first {len(shown)}: " + ", ".join(shown)


def _settings(names: list[str], values: dict[str, str], limit: int = 8) -> str:
    """설정 이름 목록을 코드 표기로 잇는다. 풀린 값으로 쓴 설정은 그 값을 괄호 안에 붙인다."""
    shown = [cs(f"<{n}>") + (f" ({cs(values[n])})" if n in values else "") for n in names[:limit]]
    return ", ".join(shown) + (f" (+{len(names) - limit} more)" if len(names) > limit else "")


SYSTEM_PATHS = "system-paths"                      # 기록의 종류: 옮긴 파일을 가리키던 systemPath


def system_path_record(plan: Plan, edit: PomEdit, targets: dict[str, str]) -> dict[str, Any] | None:
    """새 자리로 바꾼 ``<systemPath>``의 수와 그 폴더, 옮기지 않고 복사한 파일을 기록 하나로 만든다. 없으면 None이다.
    ``targets``는 ``follow_system_paths``의 결과다."""
    if not edit.system_paths and not plan.kept:
        return None
    kept = set(plan.kept)
    return {"kind": SYSTEM_PATHS, "count": edit.system_paths, "kept": list(plan.kept),
            "folders": sorted({posixpath.dirname(t) for t in targets.values()}),
            "kept_folders": sorted({posixpath.dirname(m.target) for m in plan.copied if m.source in kept})}


def system_path_line(pom: str, rec: dict[str, Any]) -> str:
    """옮긴 파일을 가리키던 ``<systemPath>``를 어떻게 했는지 알리는 인수인계 한 줄을 만든다. pom, 수, 폴더만 쓴다."""
    parts: list[str] = []
    if rec.get("count"):
        parts.append(f"{rec['count']} `<systemPath>` value(s) in the upload's {cs(pom)} were changed to name the files "
                     f"in {_spans(rec.get('folders') or [], 2)}, where those files were taken before the migration")
    if rec.get("kept"):
        parts.append(f"{len(rec['kept'])} file(s) were copied into {_spans(rec.get('kept_folders') or [], 2)}, not moved, "
                     "because a `<systemPath>` in another pom or in a profile names the original")
    return DONE_PREFIX + "; ".join(parts)


EAR_WRAP = "ear-wrap"                              # 기록의 종류: 옮긴 뒤 조립할 수 없어 지운 EAR 실행
EAR_TRIED = "the build without the EAR was tried too"


def stopped_in_ear(why: str) -> bool:
    """증명이 실패한 이유가 EAR 플러그인에서 멈춘 빌드면 True를 반환한다. ``why``는 ``rebuild_failed_why``의 문장이다."""
    return f": the build stopped in `{_EAR}:" in why


def _ear_executions(root_el: Any) -> list[tuple[Any, Any]]:
    """pom의 ``<build>``에서 goal을 실행하는 EAR 플러그인 실행을 (플러그인, 실행)으로 반환한다. 꺼 둔 실행은 뺀다.
    packaging이 ``ear``인 모듈은 EAR가 그 모듈의 산출물이므로 빈 목록이다."""
    if _txt(_kid(root_el, "packaging")) == "ear":
        return []
    return [(pl, ex) for pl in _kids(_kid(_kid(root_el, "build"), "plugins"), "plugin")
            if _txt(_kid(pl, "artifactId")) == _EAR
            for ex in _kids(_kid(pl, "executions"), "execution")
            if _txt(_kid(ex, "phase")) != "none" and _kids(_kid(ex, "goals"), "goal")]


def ear_copies(root: Path, module: str, effective: dict[str, str] | None = None,
               moved: Iterable[str] = ()) -> dict[str, list[str]]:
    """EAR의 작업 폴더를 모듈 밖 파일로 채우던 antrun ``copy`` 작업을 {작업 설명: 원래 폴더나 파일}로 반환한다.
    pom을 고치기 전에 호출한다. ``moved``(옮길 파일)가 들어 있는 폴더는 EAR만의 것이 아니라서 뺀다.
    EAR 실행이 없거나 읽지 못하면 비어 있다. 예외를 던지지 않는다.

    The work folder is what the EAR executions name as `earSourceDirectory` / `workDirectory`; a path that stays
    unresolved is not judged. Task texts are those of `ant_tasks`, so they match `Removal.taken`."""
    try:
        chain = _pom_chain(Path(root), module)
        execs = _ear_executions(chain[0][1]) if chain else []
        if not execs:
            return {}
        j = _Judge(Path(root), module, module_properties(Path(root), module, effective))
        work = {r for pl, ex in execs for conf in (_kid(pl, "configuration"), _kid(ex, "configuration"))
                for name in ("earSourceDirectory", "workDirectory") if (r := j.rel(_txt(_kid(conf, name))))}
        moved = list(moved)
        out: dict[str, list[str]] = {}
        for pl in _kids(_kid(_kid(chain[0][1], "build"), "plugins"), "plugin"):
            if _txt(_kid(pl, "artifactId")) != _ANTRUN:
                continue
            for ex in _kids(_kid(pl, "executions"), "execution"):
                target = _ant_target(ex)
                tasks = [t for t in _kids(target) if _local(t) != "property" or t.get("file") is not None]
                for task, (text, reads_out, _w) in zip(tasks, ant_tasks(target, j) if tasks else []):
                    to = j.rel(task.get("todir") or task.get("tofile") or "")
                    if _local(task) != "copy" or not reads_out or not to or not any(_inside(to, w) for w in work):
                        continue
                    froms = [task.get("file")] + [fs.get("dir") for fs in _kids(task, "fileset")]
                    rels = [r for f in froms if f and j.outside(f) and (r := j.rel(f))]
                    if rels and not any(_inside(m, r) for m in moved for r in rels):
                        out[text] = rels
        return out
    except Exception as e:  # noqa: BLE001 - 원래 폴더를 몰라도 정규화는 그대로 한다
        log.debug("normalize: the EAR's copy tasks were not read: %s: %s", type(e).__name__, e)
        return {}


def drop_ear(root: Path, module: str) -> tuple[bytes, dict[str, Any]] | None:
    """모듈 pom에서 EAR 플러그인 실행을 지운 새 내용과 그 기록을 반환한다. 지울 실행이 없으면 None이다. 파일은 쓰지 않는다.
    꺼 둔 실행은 그대로 두고, 실행과 설정이 하나도 남지 않은 플러그인 항목은 함께 지운다."""
    from sbmig.restructure.pom_editor import PomEditor
    ed = PomEditor(Path(root) / module / "pom.xml")
    execs = _ear_executions(ed.root)
    if not execs:
        return None
    labels = [_exec_label(_EAR, ex) for _pl, ex in execs]
    goals = [_txt(g) for _pl, ex in execs for g in _kids(_kid(ex, "goals"), "goal")]
    for pl, ex in execs:
        parent = ex.getparent()
        ed.remove_node(ex)
        ed.remove_if_empty(parent)
        if pl.getparent() is not None and all(_local(c) in ("groupId", "artifactId", "version") for c in _kids(pl)):
            plugins = pl.getparent()
            ed.remove_node(pl)
            ed.remove_if_empty(plugins)
    return ed.to_bytes(), {"kind": EAR_WRAP, "label": ", ".join(labels), "count": len(labels),
                           "gone": list(dict.fromkeys(goals))}


def without_ear(listing: dict[str, Any], module: str) -> dict[str, Any]:
    """목록에서 모듈이 조립하던 EAR 파일 항목을 뺀 사본을 반환한다. 일부러 뺀 EAR를 없어진 항목으로 세지 않게 한다."""
    return {**listing, "entries": [e for e in listing.get("entries") or [] if not (
        isinstance(e, dict) and e.get("kind") == "deliverable" and str(e.get("module") or "") == module
        and str(e.get("path") or "").lower().endswith(".ear"))]}


def ear_line(pom: str, rec: dict[str, Any]) -> str:
    """EAR를 조립하던 실행을 지웠다고 알리는 인수인계 한 줄을 만든다. EAR만의 파일이 있는 폴더를 알면 함께 쓴다."""
    own = (f" The EAR's own files came from a copy step that read from outside the module; they stay in "
           f"{_spans(rec['folders'], 3)}.") if rec.get("folders") else ""
    return (f"{DONE_PREFIX}the upload's {cs(pom)} no longer assembles the EAR: {rec.get('count')} {cs(_EAR)} execution(s) "
            f"were removed, because the rebuild from the new layout stopped there.{own} Everything that was compared with "
            f"the as-is artifact is in {cs(rec.get('artifact'))}, which the module still builds")


def removal_lines(pom: str, removals: list[dict[str, Any]]) -> list[str]:
    """pom에서 지운 것마다 인수인계 한 줄을 만든다. 줄마다 ``LINE_LIMIT`` 안에 들어가게 목록을 줄인다.
    빠짐없는 목록은 보고서의 정리 절에 있다."""
    head = f"{DONE_PREFIX}removed from the upload's {cs(pom)}"
    out: list[str] = []
    for r in removals:
        kind, label = str(r.get("kind") or ""), str(r.get("label") or r.get("what") or "")
        vals = dict(r.get("values") or {})
        if kind in (SOURCE_COPIES, FED_ELSEWHERE, UNCOMPILED, SYSTEM_PATHS, EAR_WRAP):
            continue                                    # pom에서 지운 것이 아니다. record_lines가 따로 쓴다
        taken, gone, carried = list(r.get("taken") or []), list(r.get("gone") or []), list(r.get("carried") or [])
        if kind == "execution" and _COMPILER in label:
            line = (f"{head} because it read from outside the module: {label}, which {taken[0] if taken else 'compiled'}"
                    "; the standard build now compiles the module's own `src/main/java` instead")
            if carried:
                line += (f"; its settings {_settings(carried, vals)} now stand in the compiler plugin's own "
                         "configuration")
        elif kind == "execution" and _ANTRUN in label:
            base = f"{head} because it read from outside the module: {label}; what "
            mid = " took from outside the module now comes from the module's standard folders through the standard build"
            tk = len(taken)
            while tk > 1 and len(base + _first(taken, tk) + mid) > LINE_LIMIT:
                tk -= 1
            out.append(base + _first(taken, tk) + mid)
            if gone:                                     # 더는 실행하지 않는 작업은 따로 한 줄로 쓴다
                gbase = f"{head}: {label} also ran these tasks, which no longer run: "
                gn = len(gone)
                while gn > 1 and len(gbase + _first(gone, gn)) > LINE_LIMIT:
                    gn -= 1
                out.append(gbase + _first(gone, gn))
            continue
        elif kind == "execution":
            line = (f"{head} because it read from outside the module: {label}, which {taken[0] if taken else 'ran'}"
                    "; the standard build now uses the module's standard folders instead")
        elif kind == "element":
            line = (f"{head} because it pointed outside the module: {label}; the standard build now takes those files "
                    "from the module's standard folders")
        elif kind == "switch":
            line = f"{head}: {label}, which had switched Maven's standard compile step off"
        elif kind == "switch-resources":
            line = (f"{head}: {label}, which had switched Maven's standard copy of `src/main/resources` off; the "
                    "files placed there are packaged by it now")
        elif kind == "plugin":
            line = f"{head}: {label}"
        elif kind == "property":
            line = (f"{head}: the properties only the removed parts used: "
                    + _capped(gone, LINE_LIMIT - len(head) - 60, "properties"))
        else:
            line = f"{head}: {r.get('what')}"
        out.append(line)
        over = list(r.get("overridden") or [])
        if kind == "execution" and over:                 # 바꾼 플러그인 수준 설정은 따로 한 줄로 쓴다
            out.append(f"{DONE_PREFIX}in the upload's {cs(pom)} the compiler plugin's own "
                       f"{_settings(over, vals)} now hold the values of the removed {label}, which was "
                       "the only execution that compiled; the values they replaced applied to no compile step")
        dropped = list(r.get("dropped") or [])
        if kind == "execution" and dropped:              # 버린 파일 거르기 설정은 따로 한 줄로 쓴다
            out.append(f"{head}: the file filters {_spans([f'<{c}>' for c in dropped], 4)} of {label} were not kept: "
                       "they only applied to the folders it compiled, and the files they left out stay where they are")
    return out


def final_places(moved: list[dict[str, Any]], origins: dict[str, str] | None) -> tuple[dict[str, int], int] | None:
    """옮긴 파일이 결과 트리의 어느 폴더에 있는지 폴더마다 센다. (폴더별 수, 결과에서 찾지 못한 수)이다.
    ``origins``(결과 파일 -> 올린 파일)가 없으면 None이다."""
    if origins is None:
        return None
    by_origin: dict[str, list[str]] = {}
    for final, origin in origins.items():
        by_origin.setdefault(origin, []).append(final)
    places: dict[str, int] = {}
    missing = 0
    for m in moved:
        finals = sorted(by_origin.get(str(m.get("source") or ""), []))
        if not finals:
            missing += 1
            continue
        f = finals[0]
        tail = str(m.get("tail") or "")
        place = _strip_tail(f, tail)
        places[place] = places.get(place, 0) + 1
    return places, missing


def summary_line(rec: Any, places: tuple[dict[str, int], int] | None, replaced_n: int = 0,
                 removed_n: int = 0) -> str:
    """정규화가 통과한 실행의 첫 인수인계 줄을 만든다. 올린 프로젝트의 폴더와 결과 트리의 폴더만 말한다.
    ``removed_n``은 옮긴 파일 가운데 빌드가 저장소에서 받는 라이브러리라서 최종 빌드 뒤에 지운 jar의 수다.
    ``replaced_n``은 옮긴 파일 가운데 프레임워크 업그레이드가 대신할 설정을 쓰고 지운 파일의 수다."""
    moved = list(getattr(rec, "moved", None) or [])
    hidden = set(getattr(rec, "hidden", None) or [])
    hidden |= {s for r in getattr(rec, "removals", None) or [] if isinstance(r, dict) and r.get("kind") == SYSTEM_PATHS
               for s in r.get("kept") or []}
    # git이 추적하지 않아 복사한 파일은 hidden_line이, systemPath 때문에 복사한 파일은 system_path_line이 따로 알린다. 옮긴 파일이 하나도 없을 때만 여기서 센다
    copied = [m for m in getattr(rec, "copied", None) or [] if m.get("source") not in hidden]
    if not moved:
        moved = list({m["source"]: m for m in getattr(rec, "copied", None) or [] if m.get("source") in hidden}.values())
    groups: dict[str, int] = {}
    for m in moved:
        groups[str(m.get("source_root") or "")] = groups.get(str(m.get("source_root") or ""), 0) + 1
    total = sum(int(v.get("asis", 0)) for v in (getattr(rec, "proof", None) or {}).values())
    if getattr(rec, "difference_counts", None):      # 다른 항목이 있는데 옮긴 채로 둔 실행은 같은 항목 수도 쓴다
        total = f"{sum(int(v.get('found', 0)) for v in rec.proof.values())} of {total}"
    cp = f"; {len(copied)} copied under another name the artifact used" if copied else ""

    def head(froms: str) -> str:
        return (f"{DONE_PREFIX}{cs(rec.module)} built its artifact from folders of the upload outside the module "
                f"({_spans(getattr(rec, 'tops', None) or [], 3)}); before the migration {len(moved)} file(s) were "
                f"taken from them into the module ({froms}){cp}, and the as-is {cs(rec.artifact)} rebuilt from that "
                f"layout held the same {total} entries")
    line = head(", ".join(f"{n} from {cs(a)}" for a, n in sorted(groups.items())))
    if len(line) > LINE_LIMIT - 110:                 # 원래 폴더가 많으면 수만 쓰고 목록은 정리 절에 둔다
        line = head(f"from {len(groups)} upload folders, listed in the section \"Layout normalisation\"")
    if places is None:
        return line + "; where they are in the result could not be determined"
    found, missing = places
    if found:
        n = sum(found.values())
        line += (f"; in the result {n} of them are in {len(found)} folder(s), listed in the section "
                 "\"Layout normalisation\"")
    if replaced_n:
        line += (f"; {replaced_n} of them were replaced by the framework upgrade (listed under \"Removed files\" in "
                 "the section \"Framework upgraded\")")
    if removed_n:
        line += (f"; {removed_n} of them were jar files removed after the final build because the build takes the same "
                 "libraries from the repository")
    if missing:
        line += f"; {missing} of them are not in the result under their own content"
    return line


def record_lines(rec: Any, places: tuple[dict[str, int], int] | None, replaced_n: int = 0,
                 removed_n: int = 0) -> list[str]:
    """정규화가 통과한 실행의 인수인계 줄을 기록에서 모두 만든다. 실행 끝에 결과 트리를 알고 나서 호출한다."""
    lines = [summary_line(rec, places, replaced_n, removed_n)]
    if hidden := list(getattr(rec, "hidden", None) or []):
        lines.append(hidden_line(rec.module, hidden))
    lines += [uncompiled_line(r) for r in getattr(rec, "removals", None) or []
              if isinstance(r, dict) and r.get("kind") == UNCOMPILED]
    lines += removal_lines(str(getattr(rec, "pom", "") or f"{rec.module}/pom.xml"),
                           list(getattr(rec, "removals", None) or []))
    lines += [system_path_line(str(getattr(rec, "pom", "") or f"{rec.module}/pom.xml"), r)
              for r in getattr(rec, "removals", None) or [] if isinstance(r, dict) and r.get("kind") == SYSTEM_PATHS]
    lines += [ear_line(str(getattr(rec, "pom", "") or f"{rec.module}/pom.xml"), r)
              for r in getattr(rec, "removals", None) or [] if isinstance(r, dict) and r.get("kind") == EAR_WRAP]
    lines += [fed_line(r) for r in getattr(rec, "removals", None) or []
              if isinstance(r, dict) and r.get("kind") == FED_ELSEWHERE]
    lines += [source_copies_line(r) for r in getattr(rec, "removals", None) or []
              if isinstance(r, dict) and r.get("kind") == SOURCE_COPIES]
    for r in getattr(rec, "replaced", None) or []:
        lines.append(f"{DONE_PREFIX}the upload's {cs(r.get('target'))} was replaced by the upload's {cs(r.get('source'))}, "
                     f"which is what the as-is artifact held; the replaced file is saved in the run folder as "
                     f"{cs(r.get('saved'))}")
    for top, files in sorted((getattr(rec, "left", None) or {}).items()):
        lines.append(_fit(f"{DONE_PREFIX}{len(files)} file(s) of the upload folder {cs(top)} that the as-is artifacts "
                          "did not hold stay where they were, in the upload and in the result: ", list(files)))
    for f, hits in sorted((getattr(rec, "ant_files", None) or {}).items()):
        lines.append(_fit(f"{DONE_PREFIX}the Ant file {cs(f)} names folders and files of the upload that were moved (",
                          list(hits), "): that Ant build no longer works"))
    return lines


def hidden_line(module: str, files: list[str]) -> str:
    """git이 추적하지 않아 옮기지 않고 복사한 파일을 알리는 인수인계 줄을 만든다. 원래 파일은 제자리에 있다."""
    return _fit(f"{DONE_PREFIX}{len(files)} file(s) were copied into {cs(module)}, not moved, because the project's git "
                "ignore rules hide them; the originals stay where they were: ", list(files))


def undone_line(module: str, why: str) -> str:
    """모듈 밖의 파일을 옮겨 봤지만 원래 산출물과 같지 않아 되돌렸다고 알리는 인수인계 줄을 만든다.
    ``why``는 되돌린 이유다. 실행은 올린 구조 그대로 계속한다."""
    return (f"{NOT_PREFIX}{cs(module)} builds its artifact from folders outside the module; moving those files into "
            f"the module was tried and undone ({why}); the run goes on with the layout as uploaded")


def differs_line(module: str, why: str) -> str:
    """파일을 모듈 안으로 옮긴 채로 두었지만 다시 만든 산출물이 원래와 다르다고 알리는 인수인계 줄을 만든다.
    ``why``는 다른 파일의 이름이 든 문장(``proof_why``)이다. 담당자가 결과에서 그 파일을 확인한다."""
    return (f"{cs(module)} builds from its own folders now, but the artifact rebuilt from them is not the same as the "
            f"original: {why}. Check these files in the result.")


STOP_CAUSE = "builds its artifact from folders outside the module, and those files could not be moved into it"


def stop_reason(module: str, why: str) -> str:
    """모듈 밖의 파일을 모듈 안으로 옮기지 못해 실행을 멈출 때의 중단 사유를 만든다.
    ``why``는 옮기지 못한 이유로, 되돌린 경우와 옮기지 않은 경우의 인수인계 줄에 쓰는 문장과 같다."""
    return f"{cs(module)} {STOP_CAUSE}: {why}"


def refused_line(module: str, why: str) -> str:
    """모듈 밖의 파일로 산출물을 만드는 모듈이 있지만 옮기지 않았다고 알리는 인수인계 줄을 만든다.
    ``why``는 옮기지 않은 이유다. ``module``이 비어 있으면 모듈 이름 없이 쓴다."""
    head = f"{cs(module)} builds its artifact from folders outside the module" if module else \
        "a module builds its artifact from folders outside the module"
    return f"{NOT_PREFIX}{head}, and the files were not moved: {why}"
