"""JDK의 ``tools.jar``를 system scope로 선언한 의존성을 pom에서 찾아 지우는 모듈.
올린 그대로 빌드하는 복사본에는 지운 선언을 다시 넣는다.

Contract v2.1z-fi. JDK 9 and later have no `tools.jar`, and Maven refuses to read a pom whose `<systemPath>` is not
absolute on the machine it runs on (`D:/...` on Linux). `strip(ws, cfg)` removes such declarations from the
poms of the tree before the first Maven call; `put_back(root, removed)` writes them, with the path as
`PORTABLE_PATH`, into the copy that a JDK with a `tools.jar` builds as uploaded. Both edit the text of the pom
only at the element (the tokenizer of `profile_modules`): encoding, line ends, comments and an emptied
`<dependencies>` stay as they are.

What counts (`form_of`): scope `system`, the path ends in `tools.jar`, it does not point into the project, and the
coordinates, `java.home` / `JAVA_HOME` or a folder name name the JDK. The `<dependencies>` of a plugin (`<plugins>`
and `<pluginManagement>`, also in a profile) count too: antrun's `<javac>` needs the jar on JDK 8. A dependency that takes scope and path
from a removed management entry (own pom, parents in the tree, BOMs of the tree) goes with it. A pom that cannot
be written back byte for byte, a stray copy and a pom the run leaves out are not touched.
"""
from __future__ import annotations

import html
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from . import pom_parser as pp
from .profile_modules import SetAsideError, _local, _tokens

log = logging.getLogger("sbmig.analyze.jdk_tools_jar")

FLAG = "jdk-tools-jar-removed"
EVENT = "jdk_tools_jar"
JAR_NAME = "tools.jar"
PORTABLE_PATH = "${java.home}/../lib/tools.jar"
FIXED, PORTABLE = "fixed", "portable"

# 프로젝트 안을 가리키는 속성. 이런 경로의 jar는 프로젝트의 것이다
_PROJECT_REF_RE = re.compile(r"\$\{\s*(?:project\.|pom\.|basedir\s*\}|maven\.multiModuleProjectDirectory\s*\}"
                             r"|session\.executionRootDirectory\s*\}|user\.dir\s*\})")
_JAVA_HOME_RE = re.compile(r"(?i)java[._]home")
_JDK_FOLDER_RE = re.compile(r"(?i)(?:jdk|jre|java)")
_ABSOLUTE_RE = re.compile(r"/|[A-Za-z]:/|\$\{")


@dataclass(frozen=True)
class Removed:
    """지운 선언 하나를 담는 클래스. pom 경로, 좌표, 경로의 형태, 있던 자리, 다시 넣을 요소의 글이다."""
    pom: str
    key: str
    form: str                    # fixed는 그 PC에만 있는 경로, portable은 실행하는 JDK를 따라가는 경로
    managed: bool = False        # dependencyManagement 안에 있었으면 True
    profile: int = -1            # 몇 번째 <profile> 안에 있었는지. 프로필 밖이면 -1
    element: str = field(default="", repr=False)
    plugin: str = ""             # 플러그인의 의존성이면 그 플러그인의 artifactId. 이때 managed는 pluginManagement를 뜻한다
    nth: int = 0                 # 같은 자리에 같은 artifactId의 플러그인이 여럿일 때 몇 번째인지


@dataclass
class _Dep:
    """pom 글에서 읽은 ``<dependency>`` 하나의 위치와 값을 담는 클래스."""
    start: int
    end: int
    managed: bool
    profile: int
    block: int = -1                                # 몇 번째 <plugin> 안에 있는지. 플러그인 밖이면 -1
    values: dict[str, str] = field(default_factory=dict)
    path_span: tuple[int, int] = (-1, -1)          # <systemPath> 안쪽 글의 위치


@dataclass
class _Scan:
    """pom 글 하나를 한 번 훑은 결과를 담는 클래스."""
    deps: list[_Dep] = field(default_factory=list)
    # (관리 항목인지, 프로필, 몇 번째 <plugin>인지) -> </dependencies> 위치
    ends: dict[tuple[bool, int, int], int] = field(default_factory=dict)
    # <plugin>마다 (관리 항목인지, 프로필, artifactId, 같은 것 가운데 몇 번째인지)
    plugins: list[tuple[bool, int, str, int]] = field(default_factory=list)
    profile_props: dict[int, dict[str, str]] = field(default_factory=dict)


@dataclass
class _Pom:
    raw: Any
    data: bytes
    encoding: str
    text: str
    scan: _Scan


# ------------------------------------------------------------------ 판단
def enabled(cfg: Any) -> bool:
    """``intake.drop_jdk_tools_jar`` 설정이 켜져 있으면 True를 반환한다."""
    return bool(getattr(getattr(cfg, "intake", None), "drop_jdk_tools_jar", False))


def coordinates(cfg: Any) -> set[str]:
    """JDK의 tools.jar로 보는 ``groupId:artifactId`` 집합을 설정에서 읽는다."""
    return {str(c).strip() for c in getattr(getattr(cfg, "intake", None), "jdk_tools_jar_coordinates", None) or []}


def form_of(key: str, scope: Optional[str], system_path: Optional[str], coords: Iterable[str]) -> str:
    """선언이 JDK의 tools.jar를 가리키면 경로의 형태(``fixed`` 또는 ``portable``)를, 아니면 빈 문자열을 반환한다.
    ``system_path``는 pom 속성을 치환한 값이다. 프로젝트 안을 가리키는 속성은 치환하지 않고 넘긴다."""
    path = (system_path or "").strip().replace("\\", "/")
    if (scope or "").strip() != "system" or not path:
        return ""
    folders = path.split("/")
    if folders.pop().lower() != JAR_NAME:
        return ""
    if _PROJECT_REF_RE.search(path) or not _ABSOLUTE_RE.match(path):
        return ""
    home = bool(_JAVA_HOME_RE.search(path))
    if not (home or key in set(coords) or any(_JDK_FOLDER_RE.match(f) for f in folders)):
        return ""
    return PORTABLE if path.startswith("${") and home else FIXED


def _path_props(props: dict[str, str]) -> dict[str, str]:
    """systemPath를 치환할 속성만 남긴다. 프로젝트 폴더를 뜻하는 속성은 뺀다."""
    return {k: v for k, v in props.items() if not _PROJECT_REF_RE.match("${" + k + "}")}


# ------------------------------------------------------------------ pom 글 읽기
_PLUGIN_PATHS = (["build", "plugins", "plugin"], ["build", "pluginManagement", "plugins", "plugin"])


def _scan(text: str) -> _Scan:
    """pom 글에서 본문과 프로필의 ``<dependency>``, ``<dependencies>``의 끝, 프로필 속성을 찾는다.
    ``<build>`` 아래 플러그인의 의존성도 찾는다. 태그 짝이 맞지 않으면 SetAsideError를 던진다."""
    out = _Scan()
    path: list[str] = []
    profile = -1
    plugin = -1
    names: list[tuple[bool, int, str]] = []        # <plugin>마다 (관리 항목인지, 프로필, artifactId)
    dep: Optional[_Dep] = None
    leaf_start = -1
    leaf: list[str] = []

    def inner() -> list[str]:
        # path에서 <project> 또는 <profile>까지를 뺀 나머지. <project> 밖이면 빈 목록이다
        return path[3:] if path[:3] == ["project", "profiles", "profile"] else path[1:] if path[:1] == ["project"] else []

    def place() -> Optional[tuple[bool, int, int]]:
        # path가 의존성 목록의 자리이면 (관리 항목인지, 프로필, 플러그인)을 반환한다
        at, prof = inner(), profile if path[1:2] == ["profiles"] else -1
        if at in (["dependencies"], ["dependencyManagement", "dependencies"]):
            return len(at) == 2, prof, -1
        if at[-1:] == ["dependencies"] and at[:-1] in _PLUGIN_PATHS:
            return "pluginManagement" in at, prof, plugin
        return None

    for t in _tokens(text):
        if t.kind == "start":
            name = _local(t.name)
            here = place() if name == "dependency" and dep is None else None
            path.append(name)
            if path == ["project", "profiles", "profile"]:
                profile += 1
            if name == "plugin" and inner() in _PLUGIN_PATHS:
                plugin += 1
                names.append(("pluginManagement" in path, profile if path[1] == "profiles" else -1, ""))
            if here is not None:
                dep = _Dep(t.start, -1, *here)
            leaf_start, leaf = t.end, []
        elif t.kind == "text":
            leaf.append(html.unescape(text[t.start:t.end]))
        elif t.kind == "cdata":
            leaf.append(text[t.start + 9:t.end - 3])
        elif t.kind == "end":
            if not path or path[-1] != _local(t.name):
                raise SetAsideError(f"unbalanced </{t.name}>")
            here = place()
            if here is not None:
                out.ends[here] = t.start
            name = path.pop()
            value = "".join(leaf).strip()
            if dep is not None and name == "dependency" and place() is not None:
                dep.end = t.end
                out.deps.append(dep)
                dep = None
            elif dep is not None and path[-1] == "dependency":
                dep.values.setdefault(name, value)
                if name == "systemPath":
                    dep.path_span = (leaf_start, t.start)
            elif name == "artifactId" and inner() in _PLUGIN_PATHS:
                names[plugin] = (*names[plugin][:2], value)
            elif path == ["project", "profiles", "profile", "properties"]:
                out.profile_props.setdefault(profile, {})[name] = value
            leaf = []
    if path:
        raise SetAsideError(f"unclosed <{path[-1]}>")
    out.plugins = [(*n, names[:i].count(n)) for i, n in enumerate(names)]
    return out


def _left_out(ws: Any, poms: list[Any]) -> set[str]:
    """이번 실행이 빼고 파일을 그대로 두는 pom의 경로를 반환한다. 루트 pom이 있으면 빼는 pom이 없다."""
    from .aggregator import _subtree, plan_aggregator, pom_only_left_out
    by_path = {p.path: p for p in poms}
    if "pom.xml" in by_path:
        return set()
    plan = plan_aggregator(ws)
    if plan is None:
        return set(pom_only_left_out(ws))
    tops = [by_path[t] for t in [*plan.excluded, *plan.pom_only] if t in by_path]
    starts = [by_path[m + "/pom.xml"] for m in plan.modules if m + "/pom.xml" in by_path]
    kept = {q.path for s in starts for q in _subtree(s, by_path)}
    return {q.path for t in tops for q in _subtree(t, by_path)} - kept


def _read_poms(ws: Any) -> dict[str, _Pom]:
    """이번 실행이 쓰는 pom을 모두 읽는다. 부모 연결과 속성도 채운다. 그대로 되돌려 쓸 수 없는 pom은 뺀다."""
    from .aggregator import _pom_text
    infos = pp.parse_poms(ws)[0]
    use = {p.path for p in infos} - _left_out(ws, infos)
    raws = [r for r in pp._read_raw_poms(ws)[0] if r.path in {p.path for p in infos}]
    pp.build_pom_infos(raws)
    out: dict[str, _Pom] = {}
    for r in raws:
        if r.path not in use:
            continue
        read = _pom_text(ws, r.path)
        if read is None:
            log.warning("jdk tools.jar: %s cannot be written back byte for byte, not looked at", r.path)
            continue
        try:
            out[r.path] = _Pom(r, *read, _scan(read[2]))
        except SetAsideError as e:
            log.warning("jdk tools.jar: %s not looked at (%s)", r.path, e)
    return out


def _props(pom: _Pom, poms: dict[str, _Pom], profile: int) -> dict[str, str]:
    """선언 하나에 쓰이는 속성을 모은다. 같은 프로필의 값이 먼저이고, 본문의 값, 다른 프로필의 값 순서다."""
    out: dict[str, str] = {}
    for r in pp._chain(pom.raw):
        for props in poms[r.path].scan.profile_props.values() if r.path in poms else ():
            out.update(props)
    out.update(pom.raw.effective_props)
    out.update(pom.scan.profile_props.get(profile, {}))
    return out


def _identity(dep: _Dep, props: dict[str, str]) -> tuple[str, str, str]:
    """Maven이 의존성과 관리 항목을 맞출 때 쓰는 (g:a, type, classifier)를 반환한다."""
    def value(name: str) -> str:
        return (pp.interpolate(dep.values.get(name, ""), props) or "").strip()
    return f"{value('groupId')}:{value('artifactId')}", value("type") or "jar", value("classifier")


# ------------------------------------------------------------------ 찾기
def _managed_form(ident: tuple[str, str, str], raw: Any, poms: dict[str, _Pom],
                  hits: dict[tuple[str, int], str], seen: set[str]) -> Optional[str]:
    """``raw``에서 가장 가까운 관리 항목이 지울 선언이면 그 형태를, 다른 항목이면 빈 문자열을, 없으면 None을 반환한다.
    자기 pom부터 부모 순서로 보고, 그다음에 프로젝트 안의 BOM을 본다."""
    boms: list[Any] = []
    for r in reversed(pp._chain(raw)):
        pom = poms.get(r.path)
        if pom is None or r.path in seen:
            continue
        seen.add(r.path)
        found = []
        for d in pom.scan.deps:
            if not d.managed or d.block >= 0:
                continue
            i = _identity(d, _props(pom, poms, d.profile))
            if i == ident:
                found.append(hits.get((r.path, d.start), ""))
            elif d.values.get("scope") == "import":
                boms += [p.raw for p in poms.values() if f"{p.raw.eff_group}:{p.raw.artifact_id}" == i[0]]
        if found:
            return found[0] if all(found) else ""
    for b in boms:
        form = _managed_form(ident, b, poms, hits, seen)
        if form is not None:
            return form
    return None


def _find(poms: dict[str, _Pom], coords: set[str], root: Path) -> dict[tuple[str, int], str]:
    """지울 선언을 (pom 경로, 요소 위치) -> 형태로 반환한다."""
    hits: dict[tuple[str, int], str] = {}
    for rel, pom in poms.items():
        for d in pom.scan.deps:
            if "systemPath" not in d.values:
                continue
            props = _props(pom, poms, d.profile)
            path = pp.interpolate(d.values["systemPath"], _path_props(props)) or ""
            form = form_of(_identity(d, props)[0], pp.interpolate(d.values.get("scope"), props), path, coords)
            if form and not _inside(path, root):
                hits[(rel, d.start)] = form
    # 플러그인의 의존성은 dependencyManagement의 영향을 받지 않는다
    if not any(d.managed and d.block < 0 and (rel, d.start) in hits for rel, pom in poms.items() for d in pom.scan.deps):
        return hits
    for rel, pom in poms.items():
        for d in pom.scan.deps:
            if d.managed or d.block >= 0 or "systemPath" in d.values or d.values.get("scope", "") not in ("", "system"):
                continue
            form = _managed_form(_identity(d, _props(pom, poms, d.profile)), pom.raw, poms, hits, set())
            if form:
                hits[(rel, d.start)] = form
    return hits


def _inside(path: str, root: Path) -> bool:
    """글로 쓴 절대 경로가 프로젝트 폴더 안이면 True를 반환한다."""
    try:
        return Path(path).is_absolute() and Path(path).resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


# ------------------------------------------------------------------ 고치기
def _cut(text: str, start: int, end: int) -> tuple[int, int]:
    """요소가 줄을 혼자 쓰면 들여쓰기와 줄 끝까지 넓힌 범위를, 아니면 받은 범위를 반환한다."""
    line = text.rfind("\n", 0, start) + 1
    stop = text.find("\n", end)
    if stop >= 0 and not text[line:start].strip() and not text[end:stop].strip():
        return line, stop + 1
    return start, end


def _portable_element(text: str, d: _Dep) -> str:
    a, b = d.path_span
    if a < 0:
        return text[d.start:d.end]
    return text[d.start:a] + PORTABLE_PATH + text[b:d.end]


def strip(ws: Any, cfg: Any) -> list[Removed]:
    """JDK의 tools.jar를 가리키는 선언을 모든 pom에서 지우고 지운 것을 반환한다. 커밋은 호출하는 쪽이 한다.
    pom 하나라도 쓰지 못하면 이미 고친 pom을 원래 바이트로 되돌리고 예외를 다시 던진다."""
    if not enabled(cfg):
        return []
    # 대부분의 프로젝트에는 이 이름이 없다. 그때는 pom을 해석하지 않는다
    root = Path(ws.root)
    if not any(_names_jar(root / rel) for rel in pp.find_pom_files(ws)):
        return []
    poms = _read_poms(ws)
    hits = _find(poms, coordinates(cfg), root)
    removed: list[Removed] = []
    written: list[tuple[Path, bytes]] = []
    try:
        for rel in sorted({r for r, _s in hits}):
            pom = poms[rel]
            text = pom.text
            gone = [d for d in pom.scan.deps if (rel, d.start) in hits]
            for d in gone:
                key = _identity(d, _props(pom, poms, d.profile))[0]
                name, nth = pom.scan.plugins[d.block][2:] if d.block >= 0 else ("", 0)
                removed.append(Removed(rel, key, hits[(rel, d.start)], d.managed, d.profile,
                                       _portable_element(pom.text, d), name, nth))
            for d in reversed(gone):
                a, b = _cut(text, d.start, d.end)
                text = text[:a] + text[b:]
            written.append((root / rel, pom.data))
            (root / rel).write_bytes(text.encode(pom.encoding))
    except Exception:
        for path, data in written:
            path.write_bytes(data)
        raise
    return removed


def _names_jar(path: Path) -> bool:
    """파일에 ``tools.jar``라는 글이 있으면 True를 반환한다. UTF-16 pom은 0 바이트를 빼고 본다."""
    try:
        return JAR_NAME.encode() in path.read_bytes().replace(b"\0", b"").lower()
    except OSError:
        return False


def has_tools_jar(java_home: str) -> bool:
    """JDK 폴더에 ``lib/tools.jar``가 있으면 True를 반환한다."""
    return (Path(java_home) / "lib" / JAR_NAME).is_file()


def put_back(root: Path, removed: Iterable[Removed]) -> int:
    """지운 선언을 ``root`` 아래 복사본의 pom에 다시 넣고 넣은 수를 반환한다. 경로는 실행하는 JDK를 따라가는 형태다.
    올린 그대로 빌드하는 복사본에만 쓴다. 자리를 찾지 못한 선언은 건너뛴다."""
    from types import SimpleNamespace

    from .aggregator import _pom_text
    view = SimpleNamespace(root=root)
    by_pom: dict[str, list[Removed]] = {}
    for r in removed:
        by_pom.setdefault(r.pom, []).append(r)
    done = 0
    for rel, rows in by_pom.items():
        read = _pom_text(view, rel)
        if read is None:
            log.warning("jdk tools.jar: %s of the as-is copy not read, the declaration is not put back", rel)
            continue
        _data, enc, text = read
        try:
            scan = _scan(text)
        except SetAsideError as e:
            log.warning("jdk tools.jar: %s of the as-is copy not read (%s)", rel, e)
            continue
        ends = {(m, p, *(scan.plugins[b][2:] if b >= 0 else ("", 0))): pos for (m, p, b), pos in scan.ends.items()}
        spots = [(ends.get((r.managed, r.profile, r.plugin, r.nth)), r.element) for r in rows]
        places = [(pos, element) for pos, element in spots if pos is not None]
        if len(places) < len(rows):
            log.warning("jdk tools.jar: %d declaration(s) of %s have no place in the as-is copy", len(rows) - len(places),
                        rel)
        for pos, element in sorted(places, key=lambda x: x[0], reverse=True):
            text = text[:pos] + element + text[pos:]
        (Path(root) / rel).write_bytes(text.encode(enc))
        done += len(places)
    return done


# ------------------------------------------------------------------ 알림
def commit_message(removed: list[Removed]) -> str:
    """접수 커밋의 제목과 본문을 만든다."""
    return (f"intake: the JDK's own tools.jar is no longer a dependency ({len(removed)})\n\n"
            + "\n".join(f"- {r.key} in {r.pom}" for r in removed))


def followup(removed: list[Removed]) -> str:
    """인수인계 한 줄을 만든다. ``sbmig/report/i18n.py``의 ``PATTERNS``가 한국어로 바꾼다. 고치면 그쪽도 고친다."""
    where: dict[str, list[str]] = {}
    for r in removed:
        poms = where.setdefault(r.pom, [])
        name = f"{r.key} (plugin {r.plugin})" if r.plugin else r.key
        if name not in poms:
            poms.append(name)
    names = "; ".join(f"`{pom}` ({', '.join(keys)})" for pom, keys in where.items())
    return (f"the JDK's own `tools.jar` was declared as a system-scope dependency: {names} — JDK 9 and later have no such "
            "file, its classes are part of the JDK; the declaration was removed; code that uses classes the JDK no "
            "longer has shows up as compile errors")


def journal(removed: list[Removed]) -> dict[str, Any]:
    """저널 한 줄의 내용을 만든다. 경로 값은 넣지 않는다."""
    return {"event": EVENT, "poms": [{"pom": r.pom, "key": r.key, "form": r.form, "in": _place_name(r)}
                                     for r in removed], "removed": len(removed)}


def _place_name(r: Removed) -> str:
    """선언이 있던 자리의 이름을 반환한다. ``dependencies``, ``management``, ``plugin`` 가운데 하나다."""
    return "plugin" if r.plugin else "management" if r.managed else "dependencies"
