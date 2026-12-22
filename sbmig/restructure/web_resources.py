"""war 플러그인이 빌드하면서 WEB-INF/classes에 복사하던 폴더를 jar 모듈의 빌드가 같은 방식으로 복사하게 하는 모듈.

The restructure drops the as-is `maven-war-plugin` configuration of every pom it rewrites. A `<webResource>`
whose `targetPath` is `WEB-INF/classes` (or below), that is not filtered and is declared in the pom's own
`<build>`, COPIED a folder into the classes of the WAR. The module that keeps the folder now does the same with
one `maven-resources-plugin:copy-resources` execution per webResource (`add_copy_execution`): phase
`process-resources` for a folder of the source tree, `prepare-package` for a folder inside the build directory
(a file a build step makes). `<build><resources>` is never written and nothing that exists in the pom is moved:
the executions go into the existing resources-plugin entry where it stands, or into a new entry placed last; a
`prepare-package` copy needs that entry to be the last plugin (Maven runs the executions of one phase in pom
order). No plugin version and no `<overwrite>` are written. Filtered and profile webResources are named, not
translated. The caller rebases the folders and writes the hand-over lines. Contract: docs/INTERFACES.md "v2.1z-cw".
"""
from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import Any

from sbmig.analyze.source_scanner import clean_pom_dir

from .pom_editor import PomEditor

CLASSES = "WEB-INF/classes"
WAR_KEYS = ("org.apache.maven.plugins:maven-war-plugin",)
RESOURCES_PLUGIN = ("org.apache.maven.plugins", "maven-resources-plugin")
EXECUTION_ID = "web-resources-to-classes"
JAVA_EXCLUDE = "**/*.java"          # 소스 폴더를 품은 리소스 폴더에 더하는 제외 패턴
_BUILD_DIR_RE = re.compile(r"^\$\{(?:project\.)?build\.directory\}")
_BUILD_MARK = "\x00build"
_PROP_RE = re.compile(r"\$\{([^}]+)\}")


@dataclass
class ClasspathWebResource:
    """WEB-INF/classes로 들어가던 webResource 하나를 담는 클래스.

    `directory` is relative to the declaring pom's folder (`in_build` False) or to the build directory
    (`in_build` True, "" = the build directory itself). `why` is set when the entry cannot be translated."""
    pom: str                            # 선언한 pom 경로(워크스페이스 기준)
    raw: str                            # pom에 적힌 directory 값
    target: str                         # WEB-INF/classes 아래 남는 경로. 바로 아래면 빈 값
    directory: str = ""
    in_build: bool = False              # 빌드 폴더(${project.build.directory}) 안이다
    includes: list[str] = field(default_factory=list)
    excludes: list[str] = field(default_factory=list)
    filtering: str | None = None
    java_excluded: bool = False         # 소스 폴더를 품은 폴더라 Java 소스를 제외 목록에 더했다
    why: str = ""                       # 옮기지 못한 이유. 옮길 수 있으면 빈 값

    @property
    def filtered(self) -> bool:
        """war 플러그인이 ``${…}`` 값을 바꿔 넣으며 복사하던 항목이면 True를 반환한다.
        값을 정하는 필터 설정이 war 플러그인에 있어서, 이런 항목은 자동으로 옮기지 않고 인수인계로 알린다."""
        return (self.filtering or "").strip().lower() == "true"


def classes_sub(target: str | None) -> str | None:
    """targetPath가 WEB-INF/classes이거나 그 아래면 WEB-INF/classes 아래 남는 경로를 반환한다.
    다른 경로면 None이다. 바로 아래면 빈 문자열이다."""
    t = posixpath.normpath((target or "").replace("\\", "/").strip().strip("/")) if (target or "").strip() else ""
    if t == CLASSES:
        return ""
    if t.startswith(CLASSES + "/"):
        return t[len(CLASSES) + 1:]
    return None


def _war_confs(ed: PomEditor) -> list[Any]:
    """pom에 선언된 war 플러그인의 ``<configuration>``을 모두 반환한다. ``pluginManagement``에 있는 것도 넣는다."""
    out = []
    for p in ed.plugin_elements("all"):
        if ed.plugin_key(p) in WAR_KEYS:
            conf = ed.child(p, "configuration")
            if conf is not None:
                out.append(conf)
    return out


def _resolve(raw: str, props: dict[str, str]) -> str:
    """빌드 폴더 속성은 표시로 바꾸고 나머지 ``${…}``는 속성 값으로 푼다. 5단계까지 푼다."""
    cur = _BUILD_DIR_RE.sub(_BUILD_MARK, raw.strip().replace("\\", "/"))
    for _ in range(5):
        if "${" not in cur:
            break
        nxt = _PROP_RE.sub(lambda m: m.group(0) if m.group(1) in ("basedir", "project.basedir")
                           else props.get(m.group(1), m.group(0)), cur)
        nxt = _BUILD_DIR_RE.sub(_BUILD_MARK, nxt)
        if nxt == cur:
            break
        cur = nxt
    return cur


def classpath_web_resources(ed: PomEditor, props: dict[str, str] | None = None) -> list[ClasspathWebResource]:
    """pom 하나에서 targetPath가 WEB-INF/classes 아래인 war 플러그인 webResource 목록을 반환한다.
    ``props``는 pom 밖에서 온 속성 값이다(as-is effective pom). pom 자신의 속성이 먼저다.
    풀지 못한 ``${…}``, 절대 경로, 빌드 폴더 밖 표시가 있으면 ``why``에 이유를 담는다.

    Child element names of `<webResources>` are not checked: Maven fills a typed list, so `<resource>` and
    `<webResource>` mean the same. build/plugins and pluginManagement are both read; profiles are not."""
    merged = {**(props or {}), **ed.properties()}
    build = ed.find("build")
    build_dir = (ed.text_of(build, "directory") or "").strip() if build is not None else ""
    out: list[ClasspathWebResource] = []
    seen: set[tuple[str, str]] = set()
    rel = str(ed.path)
    for conf in _war_confs(ed):
        for r in ed.children(ed.child(conf, "webResources")):
            sub = classes_sub(ed.text_of(r, "targetPath"))
            if sub is None:
                continue
            raw = (ed.text_of(r, "directory") or "").strip()
            if (raw, sub) in seen:
                continue
            seen.add((raw, sub))
            item = ClasspathWebResource(pom=rel, raw=raw, target=sub,
                                        includes=[t for x in ed.children(ed.child(r, "includes"), "include")
                                                  if (t := (x.text or "").strip())],
                                        excludes=[t for x in ed.children(ed.child(r, "excludes"), "exclude")
                                                  if (t := (x.text or "").strip())],
                                        filtering=ed.text_of(r, "filtering"))
            if not raw:
                item.why = "no <directory>"
                out.append(item)
                continue
            text = _resolve(raw, merged)
            if text.startswith(_BUILD_MARK):
                rest = text[len(_BUILD_MARK):]
                if "${" in rest or _BUILD_MARK in rest or (rest and not rest.startswith("/")):
                    item.why = "the directory holds a property that is not resolved"
                else:
                    item.in_build, item.directory = True, posixpath.normpath(rest.strip("/")) if rest.strip("/") \
                        else ""
                    if item.directory.startswith(".."):
                        item.why = "the directory leaves the build directory"
            elif _BUILD_MARK in text or "${" in text:
                item.why = "the directory holds a property that is not resolved"
            else:
                d = clean_pom_dir(text, allow_parent=True)
                if d is None:
                    item.why = "the directory is absolute or not a project folder"
                elif not build_dir and (d == "target" or d.startswith("target/")):
                    # 빌드 폴더를 바꾸지 않은 pom에서 target은 빌드 폴더다
                    item.in_build, item.directory = True, d[len("target"):].strip("/")
                else:
                    item.directory = d
            out.append(item)
    return out


def profile_classes_web_resources(ed: PomEditor) -> list[tuple[str, str]]:
    """``<profile>`` 안에서 파일을 WEB-INF/classes로 복사하던 webResource를 (profile id, directory) 목록으로 반환한다.
    프로필은 켜질지 알 수 없어 자동으로 옮기지 않는다. 담당 팀에 알릴 줄을 만드는 데 쓴다."""
    out: list[tuple[str, str]] = []
    for prof in ed.children(ed.find("profiles"), "profile"):
        pid = ed.text_of(prof, "id") or "?"
        build = ed.child(prof, "build")
        for plugins in (ed.child(build, "plugins"), ed.child(ed.child(build, "pluginManagement"), "plugins")):
            for p in ed.children(plugins, "plugin"):
                if ed.plugin_key(p) not in WAR_KEYS:
                    continue
                for r in ed.children(ed.child(ed.child(p, "configuration"), "webResources")):
                    if classes_sub(ed.text_of(r, "targetPath")) is not None:
                        out.append((pid, (ed.text_of(r, "directory") or "").strip()))
    return out


CONFLICT_KEYS = ("resources", "outputDirectory", "includes", "excludes", "filtering", "skip")


def resources_plugin_conflict(ed: PomEditor) -> list[str]:
    """pom이 maven-resources-plugin에 플러그인 수준 ``<configuration>``으로 복사 설정을 주면 그 이름 목록을 반환한다.
    그 설정은 새로 적는 실행에 합쳐지므로, 있으면 복사 단계를 쓰지 않는다."""
    found: list[str] = []
    for p in ed.plugin_elements("all"):
        if ed.plugin_key(p) != ":".join(RESOURCES_PLUGIN):
            continue
        conf = ed.child(p, "configuration")
        found += [k for k in CONFLICT_KEYS if ed.child(conf, k) is not None and k not in found]
    return found


def _norm(d: str | None) -> str:
    """pom에 쓰인 폴더를 서로 비교할 수 있게 모듈 기준 경로로 맞춘다. 앞의 ``${basedir}``는 지운다."""
    v = re.sub(r"^\$\{(?:project\.)?basedir\}/?", "", (d or "").strip().replace("\\", "/"))
    return posixpath.normpath(v.strip("/")) if v.strip("/") else ""


def holds_sources(directory: str, source_dirs: list[str]) -> bool:
    """리소스로 복사할 폴더가 모듈의 소스 폴더이거나 그 안에 소스 폴더가 있으면 True를 반환한다.
    True면 Java 소스가 jar에 들어가지 않게 제외 목록에 넣어야 한다."""
    d = _norm(directory)
    return any(s == d or s.startswith(d + "/") for s in map(_norm, source_dirs) if s)


def add_copy_execution(ed: PomEditor, item: ClasspathWebResource, directory: str) -> tuple[str, str]:
    """webResource 하나를 copy-resources 실행으로 적고 (실행 id, "")를 반환한다. 적지 못하면 ("", 이유)다.
    - 소스 트리 폴더는 process-resources, 빌드 폴더 안 폴더는 prepare-package 단계다
    - maven-resources-plugin 항목이 있으면 그 자리에서 실행만 더하고, 없으면 마지막 플러그인으로 새로 만든다
    - prepare-package 복사는 그 항목이 마지막 플러그인일 때만 적는다. 파일을 만드는 단계 뒤에 실행돼야 하기 때문이다"""
    plugins = ed.find("build/plugins")
    found = ed.find_plugins(*RESOURCES_PLUGIN, where="build")
    if found:
        plugin = found[0]
        last = ed.children(plugins, "plugin")[-1] if plugins is not None else None
        if item.in_build and plugin is not last:
            return "", ("the module's maven-resources-plugin entry is not its last plugin, so a copy at "
                        "prepare-package could run before the step that makes the file")
    else:
        plugins = ed.ensure_path("build/plugins")
        plugin = ed._build_value(plugins, "plugin", {"groupId": RESOURCES_PLUGIN[0],
                                                     "artifactId": RESOURCES_PLUGIN[1]})
        plugins.remove(plugin)
        ed._append(plugins, plugin)
    taken = {ed.text_of(x, "id") for x in ed.children(ed.child(plugin, "executions"), "execution")}
    eid, i = EXECUTION_ID, 2
    while eid in taken:
        eid, i = f"{EXECUTION_ID}-{i}", i + 1
    execs = ed.child(plugin, "executions")
    if execs is None:
        execs = ed._build_value(plugin, "executions", None)
        plugin.remove(execs)
        ed._position_new(plugin, execs)
    ex = ed._build_value(execs, "execution", {"id": eid,
                                              "phase": "prepare-package" if item.in_build else "process-resources",
                                              "goals": ["copy-resources"]})
    out_dir = "${project.build.outputDirectory}" + (f"/{item.target}" if item.target else "")
    conf = ed._build_value(ex, "configuration", {"outputDirectory": out_dir})
    res = ed._build_value(conf, "resources", None)
    el = ed._build_value(res, "resource", {"directory": directory})
    if item.includes:
        ed._build_value(el, "includes", item.includes)
    excludes = [*item.excludes, *([JAVA_EXCLUDE] if item.java_excluded and JAVA_EXCLUDE not in item.excludes else [])]
    if excludes:
        ed._build_value(el, "excludes", excludes)
    ed.reindent(plugin)
    return eid, ""


def describe(item: ClasspathWebResource, directory: str) -> str:
    """인수인계 줄에 넣을 항목 한 개의 설명을 반환한다. 이름과 패턴은 코드 구간으로 쓴다.
    영어 문구는 i18n 패턴과 맞춰야 한다."""
    from sbmig.report.markdown import md_span

    bits = ["copy-resources at " + ("prepare-package" if item.in_build else "process-resources")]
    if item.target:
        bits.append(f"into {md_span(item.target)}")
    if item.includes:
        bits.append("includes " + ", ".join(md_span(x) for x in item.includes))
    if item.excludes:
        bits.append("excludes " + ", ".join(md_span(x) for x in item.excludes))
    if item.java_excluded:
        bits.append(f"Java sources excluded {md_span(JAVA_EXCLUDE)}")
    return f"{md_span(directory)} ({'; '.join(bits)})"
