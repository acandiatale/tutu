"""원본 pom의 빌드가 classpath 폴더 밖에서 클래스 폴더로 복사하는 파일을 찾는 모듈.
전환은 이 파일을 옮기지 않으므로 보고서에 이름을 남긴다.

Contract: docs/INTERFACES.md "v2.1z-fy" part D. Read only, four places of a pom's own `<build>`: `<resources>`, an
antrun `<copy>` / `<move>` / `<sync>`, `maven-resources-plugin` `copy-resources`, and the war plugin's
`webResources`. "The classes" = the module's output folder (`<outputDirectory>`, else `target/classes`) or any
`WEB-INF/classes`. Paths are resolved by the rules of `sbmig.restructure.normalize`. Not read: profiles, a build
inherited from a parent pom, a nested `<mapper>`, archives (`unzip`), a source that is itself build output."""
from __future__ import annotations

import os
import posixpath
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from .inventory import SKIP_DIRS, tree_walk

_WEB_CLASSES = "WEB-INF/classes"
_COPY_TASKS = ("copy", "move", "sync")
_ANTRUN = "maven-antrun-plugin"
_RESOURCES = "maven-resources-plugin"
_WAR = "maven-war-plugin"
# 이 이름이 없는 pom에는 찾을 설정이 없다. 파싱하지 않고 건너뛴다
_MARKS = (b"<resource", _ANTRUN.encode(), _RESOURCES.encode(), b"webResources")


class _Pom:
    """pom 하나의 빌드 설정에서 (원본 폴더나 파일, 놓는 곳)을 모으는 클래스."""

    def __init__(self, root: Path, module: str, el: Any, limit: int) -> None:
        """``el``은 pom의 루트 요소다. ``limit``은 원본 폴더 하나에서 살펴보는 파일 수의 한도다."""
        from sbmig.restructure import normalize as nz
        self.nz, self.root, self.module, self.limit = nz, root, module, limit
        self.j = nz._Judge(root, module, nz.module_properties(root, module))
        self.build = nz._kid(el, "build")
        out = nz._txt(nz._kid(self.build, "outputDirectory")) or "target/classes"
        self.classes = self.j.rel(out)

    def cp_of(self, dest: str) -> str | None:
        """놓는 경로(프로젝트 기준)가 클래스 폴더 안이면 classpath 기준 경로를 반환한다. 밖이면 None이다."""
        head, sep, tail = f"/{dest}".rpartition(f"/{_WEB_CLASSES}/")
        if sep:
            return tail or None
        if self.classes and dest.startswith(self.classes + "/"):
            return dest[len(self.classes) + 1:]
        return None

    def files(self, base: str, inc: list[str], exc: list[str]) -> Iterator[str]:
        """``base`` 아래에서 패턴에 맞는 일반 파일을 ``base`` 기준 경로로 낸다. 빌드 결과물 폴더는 보지 않는다."""
        if any(seg in SKIP_DIRS for seg in base.split("/")):
            return
        top = self.root / base if base else self.root
        if top.is_symlink():
            return
        seen = 0
        for cur, dirs, names in tree_walk(top):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not os.path.islink(os.path.join(cur, d)))
            for name in sorted(names):
                seen += 1
                if seen > self.limit:
                    return
                path = os.path.join(cur, name)
                rel = Path(path).relative_to(top).as_posix()
                if self.nz.compiled_by(rel, inc, exc) and os.path.isfile(path) and not os.path.islink(path):
                    yield rel

    def _folder(self, j: Any, raw: str, dest: str | None, inc: list[str], exc: list[str],
                flat: bool = False) -> Iterator[tuple[str, str]]:
        """폴더 하나를 ``dest``로 복사하는 설정에서 클래스 폴더에 놓이는 파일을 (원본, classpath 경로)로 낸다."""
        base = j.rel(raw) if raw else None
        if base is None or dest is None:
            return
        inc, exc = ([self.nz.resolve_text(x, j.props) for x in xs if x] for xs in (inc, exc))
        for below in self.files(base, inc, exc):
            cp = self.cp_of(posixpath.join(dest, posixpath.basename(below) if flat else below))
            if cp:
                yield posixpath.join(base, below), cp

    def _patterns(self, el: Any, name: str) -> list[str]:
        """``<includes>``나 ``<excludes>`` 요소의 패턴을 반환한다."""
        return [self.nz._txt(k) for k in self.nz._kids(self.nz._kid(el, name)) if self.nz._txt(k)]

    def _resources(self, holder: Any, dest: str | None, child: str = "resource") -> Iterator[tuple[str, str]]:
        """``<resource>`` 목록을 읽는다. ``dest``는 놓는 폴더이고 ``<targetPath>``는 그 아래다."""
        nz = self.nz
        for r in nz._kids(holder, child):
            target = nz.resolve_text(nz._txt(nz._kid(r, "targetPath")), self.j.props).replace("\\", "/").strip("/")
            at = None if dest is None or "${" in target else posixpath.normpath(posixpath.join(dest, target))
            yield from self._folder(self.j, nz._txt(nz._kid(r, "directory")), at, self._patterns(r, "includes"),
                                    self._patterns(r, "excludes"))

    def _ant(self, target: Any) -> Iterator[tuple[str, str]]:
        """antrun ``<target>``의 복사 작업을 읽는다. 앞 작업이 정한 ``<property>`` 값으로 경로를 푼다."""
        nz = self.nz
        props: dict[str, str] = {}
        for task in nz._kids(target):
            name, j = nz._local(task), self.j.with_props(props)
            at = {str(k).lower(): v for k, v in task.attrib.items()}
            if name == "property":
                v = at.get("value") if at.get("value") is not None else at.get("location")
                if at.get("name") and v is not None and at["name"] not in props:
                    props[at["name"]] = nz.resolve_text(v, j.props)
                continue
            if name not in _COPY_TASKS:
                continue
            todir = j.rel(at["todir"]) if at.get("todir") else None
            if at.get("file"):
                src = j.rel(at["file"])
                to = j.rel(at["tofile"]) if at.get("tofile") else \
                    posixpath.join(todir, posixpath.basename(src)) if src and todir is not None else None
                cp = self.cp_of(to) if to else None
                if src and cp and os.path.isfile(self.root / src) and not os.path.islink(self.root / src):
                    yield src, cp
            flat = str(at.get("flatten") or "").lower() in ("true", "yes", "on")
            for fs in task.iter():
                if nz._local(fs) != "fileset":
                    continue
                fa = {str(k).lower(): v for k, v in fs.attrib.items()}
                pats = []
                for one, many in (("include", "includes"), ("exclude", "excludes")):
                    pats.append([x.get("name") or "" for x in nz._kids(fs, one)]
                                + (fa.get(many) or "").replace(",", " ").split())
                yield from self._folder(j, fa.get("dir") or "", todir, pats[0], pats[1], flat)

    def copies(self) -> Iterator[tuple[str, str]]:
        """이 pom의 빌드가 클래스 폴더에 놓는 파일을 (원본 경로, classpath 경로)로 낸다."""
        nz = self.nz
        yield from self._resources(nz._kid(self.build, "resources"), self.classes)
        for pl in nz._kids(nz._kid(self.build, "plugins"), "plugin"):
            aid, conf = nz._txt(nz._kid(pl, "artifactId")), nz._kid(pl, "configuration")
            runs = [ex for ex in nz._kids(nz._kid(pl, "executions"), "execution")
                    if nz._txt(nz._kid(ex, "phase")) != "none"]
            if aid == _WAR:
                for c in [conf] + [nz._kid(ex, "configuration") for ex in runs]:
                    # 웹 폴더는 산출물 안의 경로로 본다. WEB-INF/classes 아래만 classpath다
                    web = nz._kid(c, "webResources")
                    for child in ("resource", "webResource"):
                        yield from self._resources(web, "war", child)
                continue
            for ex in runs:
                own = nz._kid(ex, "configuration")
                goals = [nz._txt(g) for g in nz._kids(nz._kid(ex, "goals"))]
                if aid == _ANTRUN and "run" in goals:
                    target = nz._ant_target(ex)
                    if target is None:
                        target = nz._ant_target(pl)
                    yield from self._ant(target)
                elif aid == _RESOURCES and "copy-resources" in goals:
                    out = nz._txt(nz._kid(own, "outputDirectory")) or nz._txt(nz._kid(conf, "outputDirectory"))
                    holder = nz._kid(own, "resources")
                    yield from self._resources(holder if holder is not None else nz._kid(conf, "resources"),
                                               self.j.rel(out) if out else None)


def copied_into_classes(root: Path, poms: Iterable[str], limit: int, max_bytes: int) -> list[tuple[str, str, str]]:
    """``poms``의 빌드가 클래스 폴더로 복사하는 원본 파일을 (원본 경로, classpath 경로, pom 경로)로 반환한다.
    같은 파일은 처음 찾은 것 하나만 넣는다. 읽지 못한 pom은 건너뛴다. 경로는 모두 원본 루트 기준이다."""
    from .owncarry import _read_capped
    base = Path(root).resolve()
    out: dict[str, tuple[str, str, str]] = {}
    for rel in poms:
        data, _err = _read_capped(base / rel, max_bytes)
        if data is None or not any(m in data for m in _MARKS):
            continue
        try:
            from sbmig.restructure.normalize import _parse
            pom = _Pom(base, posixpath.dirname(rel), _parse(data), limit)
            for src, cp in pom.copies():
                out.setdefault(src, (src, cp, rel))
        except Exception:  # noqa: BLE001 - 읽지 못한 빌드 설정은 없는 것으로 본다. 전환은 계속한다
            continue
    return [out[k] for k in sorted(out)]
