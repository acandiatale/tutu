"""``mvn dependency:tree``로 어떤 의존성이 어떤 jar를 classpath에 가져오는지 찾는 모듈.
아직 javax API jar를 끌어오는 라이브러리를 찾는 데 쓴다.

The orchestrator calls ``javax_api_inventory`` after the final build (``report.javax_api_inventory``).
``dependency_tree`` caches the output in ``logs/deptree-<module>.txt`` and recomputes it when a pom
changes; ``parse_tree`` / ``paths_to`` read the plugin output into nodes and find the paths to a node. A
Maven or file failure never raises: an empty list, a log line and a journal ``deptree`` event.

``sbmig.build.classpath`` maps the class a javac error names to its jar. For a bare
``incompatible types: jakarta.persistence.Query cannot be converted to javax.persistence.Query`` that is the *type's*
jar (``javax.persistence:javax.persistence-api:2.2``), not the library that still uses javax (``org.qlrm:qlrm:2.1.1``).
The dependency tree knows: ``mvn dependency:tree -Dincludes=javax.persistence:*`` prints the path root → qlrm → API.

``dependency_tree`` gives one root per reactor module that printed a tree. ``dependency_tree_status`` returns
``(roots, why)`` so a caller can tell "Maven failed" from "nothing matched". ``javax_api_inventory`` feeds the
report section "javax API jars still on the classpath" and ``BlockedItem.via``.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from sbmig.core.config import Config
from sbmig.core.models import GAV, JavaxApiJar
from sbmig.core.workspace import Workspace, logs_dir

from .classpath import _PACKAGE_SKIPS, _has_modules, _module_dir, _pom_stamp, _safe
from .mvn import base_command, mvn_env, run_logged, with_project_mvn
from .pomless import memo_for, run_logged_with_stubs

log = logging.getLogger("sbmig.build.deptree")

DEPTREE_TIMEOUT_S = 10 * 60
DEPENDENCY_PLUGIN = "org.apache.maven.plugins:maven-dependency-plugin:3.8.1"

# javax EE API의 ``-Dincludes`` 패턴(groupId:artifactId:type:version glob)
# jakarta.*-api 1.x / 2.x와 servlet 4, el 3은 좌표만 새것이고 패키지는 javax.*다. 그래서 함께 넣는다
JAVAX_API_PATTERNS: tuple[str, ...] = (
    "javax.persistence:*", "org.hibernate.javax.persistence:*", "javax.servlet:*", "javax.validation:*",
    "javax.annotation:*", "javax.inject:*", "javax.transaction:*", "javax.xml.bind:*", "javax.ws.rs:*",
    "javax.jms:*", "javax.mail:*", "com.sun.mail:javax.mail", "javax.websocket:*", "javax.el:*",
    "javax.activation:*", "javax.enterprise:*", "javax.faces:*", "javax.batch:*", "javax.json:*",
    "javax.security.enterprise:*",
    "jakarta.persistence:jakarta.persistence-api:*:2.*", "jakarta.servlet:jakarta.servlet-api:*:4.*",
    "jakarta.validation:jakarta.validation-api:*:2.*", "jakarta.annotation:jakarta.annotation-api:*:1.*",
    "jakarta.xml.bind:jakarta.xml.bind-api:*:2.*", "jakarta.transaction:jakarta.transaction-api:*:1.*",
    "jakarta.inject:jakarta.inject-api:*:1.*", "jakarta.ws.rs:jakarta.ws.rs-api:*:2.*",
    "jakarta.el:jakarta.el-api:*:3.*", "jakarta.mail:jakarta.mail-api:*:1.*",
    "jakarta.activation:jakarta.activation-api:*:1.*",
)


@dataclass
class TreeNode:
    """dependency:tree의 노드 하나를 담는 클래스.
    좌표, scope, 깊이, 자식, 생략 메모, 출력된 좌표 텍스트를 담는다."""
    gav: GAV
    scope: Optional[str] = None
    depth: int = 0
    children: list["TreeNode"] = field(default_factory=list)
    note: str = ""                       # 예: "(omitted for duplicate)", "(version managed from 2.0)"
    root: bool = False
    text: str = ""                       # 출력된 좌표 그대로 (g:a:type[:classifier]:version[:scope])

    @property
    def omitted(self) -> bool:
        """중복이나 충돌 때문에 생략된 노드면 True를 반환한다. 생략된 노드의 jar는 다른 경로로 들어온다."""
        return "omitted for" in self.note

    def walk(self) -> Iterable["TreeNode"]:
        """자신과 모든 자손 노드를 깊이 우선으로 순회한다."""
        yield self
        for c in self.children:
            yield from c.walk()


# ---------------------------------------------------------------------------
# 트리 파싱
# ---------------------------------------------------------------------------
# 가지 줄은 들여쓰기 3칸이 깊이 1이다
_BRANCH_RE = re.compile(r"^(?P<indent>(?:[| ] {2})*)(?:\+- |\\- )(?P<node>.+)$")


def _parse_node(raw: str, depth: int) -> Optional[TreeNode]:
    """노드 텍스트를 TreeNode로 파싱한다. 읽지 못하면 None을 반환한다.
    루트와 자식은 좌표 형식이 다르다. verbose 출력의 생략 괄호도 읽는다."""
    s = raw.strip()
    note = ""
    # verbose 출력의 예: "(g:a:jar:1.0:compile - omitted for duplicate)"
    if s.startswith("(") and s.endswith(")"):
        inner = s[1:-1]
        coords, _, rest = inner.partition(" - ")
        s, note = coords.strip(), f"({rest.strip()})" if rest else ""
    else:
        m = re.match(r"^(\S+)\s*(.*)$", s)
        if not m:
            return None
        s, note = m.group(1), m.group(2).strip()
    parts = s.split(":")
    scope: Optional[str] = None
    classifier: Optional[str] = None
    if depth == 0:                                         # 루트: g:a:packaging[:classifier]:version
        if len(parts) == 4:
            g, a, typ, v = parts
        elif len(parts) == 5:
            g, a, typ, classifier, v = parts
        else:
            return None
    else:                                                  # 자식: g:a:type[:classifier]:version[:scope]
        if len(parts) == 6:
            g, a, typ, classifier, v, scope = parts
        elif len(parts) == 5:
            g, a, typ, v, scope = parts
        elif len(parts) == 4:
            g, a, typ, v = parts
        else:
            return None
    if not g or not a:
        return None
    gav = GAV(group_id=g, artifact_id=a, version=v or None, scope=scope, classifier=classifier or None,
              type=None if typ in ("jar", "") else typ)
    return TreeNode(gav=gav, scope=scope, depth=depth, note=note, root=depth == 0, text=s)


def parse_tree(text: str) -> list[TreeNode]:
    """``dependency:tree`` 출력 텍스트를 루트 노드 목록으로 파싱한다.
    여러 트리가 이어 붙은 출력도 읽는다. [INFO], [WARNING] 접두어가 붙어 있어도 된다. 읽지 못하는 줄은 건너뛴다."""
    roots: list[TreeNode] = []
    stack: list[TreeNode] = []
    for line in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.rstrip()
        if not line.strip():
            continue
        line = re.sub(r"^\[(?:INFO|WARNING)\]\s?", "", line)     # 콘솔 출력을 저장한 트리도 읽는다
        m = _BRANCH_RE.match(line)
        if m:
            depth = len(m.group("indent")) // 3 + 1
            node = _parse_node(m.group("node"), depth)
            if node is None or not stack:
                continue
            while stack and stack[-1].depth >= depth:
                stack.pop()
            if not stack:
                continue
            stack[-1].children.append(node)
            stack.append(node)
            continue
        if line[:1] in (" ", "|", "+", "\\"):
            continue
        node = _parse_node(line, 0)
        if node is None:
            continue
        roots.append(node)
        stack = [node]
    return roots


def paths_to(roots: Iterable[TreeNode], predicate: Callable[[TreeNode], bool]) -> list[list[TreeNode]]:
    """루트에서 ``predicate``에 맞는 노드까지의 경로를 모두 반환한다. 루트 노드 자신은 비교 대상에서 뺀다."""
    out: list[list[TreeNode]] = []

    def visit(node: TreeNode, path: list[TreeNode]) -> None:
        for c in node.children:
            p = [*path, c]
            if predicate(c):
                out.append(p)
            visit(c, p)

    for r in roots:
        visit(r, [r])
    return out


# ---------------------------------------------------------------------------
# includes 패턴
# ---------------------------------------------------------------------------
def matches_pattern(gav: GAV, pattern: str) -> bool:
    """좌표가 플러그인의 ``groupId:artifactId:type:version`` glob 패턴에 맞으면 True를 반환한다.
    패턴의 뒤쪽 부분이 없으면 어떤 값이든 맞는다."""
    segs = pattern.split(":")
    vals = [gav.group_id, gav.artifact_id, gav.type or "jar", gav.version or ""]
    return all(fnmatch.fnmatchcase(v, p or "*") for v, p in zip(vals, segs))


def is_javax_api(gav: Optional[GAV]) -> bool:
    """좌표가 javax EE API jar(``JAVAX_API_PATTERNS``)인지 반환한다."""
    return gav is not None and any(matches_pattern(gav, p) for p in JAVAX_API_PATTERNS)


# ---------------------------------------------------------------------------
# 플러그인 실행
# ---------------------------------------------------------------------------
def _includes_suffix(includes: list[str]) -> str:
    if not includes:
        return ""
    return "-" + hashlib.sha1(",".join(sorted(includes)).encode("utf-8")).hexdigest()[:8]


def _run_tree(ws: Workspace, cfg: Config, mdir: str, name: str, out_file: Path, includes: list[str], *,
              package: bool, standalone: bool = False):
    """``dependency:tree``를 한 번 실행한다.
    모듈이면 ``-pl <dir> -am``을 붙인다. ``package=True``면 빈 jar를 만드는 package도 함께 실행한다.
    ``standalone``이면 루트 reactor 없이 ``-f <dir>/pom.xml``로 그 pom만 실행한다."""
    cmd = base_command(cfg)
    if mdir and standalone:
        cmd += ["-f", f"{mdir}/pom.xml"]     # 루트 reactor에 속하지 않은 서비스 루트
    elif mdir:
        cmd += ["-pl", mdir, "-am"]          # 상위 reactor 모듈의 트리도 같은 파일에 이어 붙는다
    if package:
        cmd += ["package", *_PACKAGE_SKIPS]
    cmd += [f"{DEPENDENCY_PLUGIN}:tree", f"-DoutputFile={out_file}", "-DappendOutput=true"]
    if includes:
        cmd.append("-Dincludes=" + ",".join(includes))
    cmd.append("-q")
    cmd = with_project_mvn(cfg, cmd, ws.root, top=ws.root)     # 프로젝트 .mvn 대신 옮겨 넘길 옵션을 넣는다
    log_path = ws.new_log_path(f"deptree-{name}{'-pkg' if package else ''}")
    # 저장소에 pom이 없는 라이브러리 때문에 실패하면 최소 pom을 두고 다시 실행한다
    return run_logged_with_stubs(cfg, cmd, cwd=ws.root, env=mvn_env(cfg), log_path=log_path, timeout_s=DEPTREE_TIMEOUT_S,
                                 journal=ws.journal, memo=memo_for(ws), project_root=ws.root, runner=run_logged)


def dependency_tree(ws: Workspace, cfg: Config, module: Optional[str] = None,
                    includes: Iterable[str] = ()) -> list[TreeNode]:
    """``module``의 의존성 트리를 반환한다. None이면 루트를 보고, 루트가 aggregator면 reactor 전체를 본다.
    캐시와 package 재시도 방식은 classpath 조회와 같다.
    예외를 던지지 않는다. 실패하면 빈 목록을 반환한다."""
    return dependency_tree_status(ws, cfg, module, includes)[0]


def dependency_tree_status(ws: Workspace, cfg: Config, module: Optional[str] = None,
                           includes: Iterable[str] = (), *,
                           standalone: bool = False) -> tuple[list[TreeNode], Optional[str]]:
    """``dependency_tree``와 같고, 트리를 읽지 못한 이유도 함께 반환한다. 예외를 던지지 않는다.
    읽었으면 ``(트리, None)``이다. Maven이 실패했거나 모르는 모듈이면 ``([], 이유)``다.
    ``standalone``이면 루트 reactor 밖의 pom을 ``-pl <dir> -am`` 대신 ``-f``로 실행한다.

    `(roots, None)` may hold no matching node: the plugin ran and nothing matched."""
    incl = [i for i in (includes or ()) if i]
    mdir: Optional[str] = None
    try:
        mdir = _module_dir(ws, module)
        if mdir is None:
            log.info("deptree: unknown module %r", module)
            return [], f"unknown module {module}"
        out_dir = logs_dir(ws)
        out_dir.mkdir(parents=True, exist_ok=True)
        name = (_safe(mdir.replace("/", "__")) if mdir else "root") + ("-f" if standalone and mdir else "") \
            + _includes_suffix(incl)
        out_file = out_dir / f"deptree-{name}.txt"
        meta_file = out_dir / f"deptree-{name}.meta.json"
        stamp = _pom_stamp(ws, mdir)
        if out_file.is_file() and meta_file.is_file():
            try:
                if json.loads(meta_file.read_text(encoding="utf-8")).get("poms") == stamp:
                    return parse_tree(out_file.read_text(encoding="utf-8")), None
            except (OSError, ValueError):
                pass
        out_file.unlink(missing_ok=True)
        sa = bool(standalone and mdir)
        pr, log_path = _run_tree(ws, cfg, mdir, name, out_file, incl, package=False, standalone=sa)
        has_modules = _pom_has_modules(ws, f"{mdir}/pom.xml") if sa else _has_modules(ws)
        if (pr.exit_code != 0 or not out_file.is_file()) and has_modules:
            # reactor 형제 모듈은 같은 세션에서 package돼야 해석된다. 빈 jar를 만드는 package와 함께 다시 실행한다
            out_file.unlink(missing_ok=True)
            pr, log_path = _run_tree(ws, cfg, mdir, name, out_file, incl, package=True, standalone=sa)
        if pr.exit_code != 0 or not out_file.is_file():
            log.warning("deptree: dependency:tree failed for %s (exit %s, see %s)", mdir or "root", pr.exit_code,
                        log_path)
            ws.journal({"event": "deptree", "module": mdir or None, "ok": False, "includes": incl,
                        "log": str(log_path)})
            why = "timed out" if getattr(pr, "timed_out", False) else f"exit {pr.exit_code}"
            return [], f"dependency:tree failed for {mdir or 'root'} ({why}, see {log_path})"
        meta_file.write_text(json.dumps({"poms": stamp, "includes": incl}), encoding="utf-8")
        roots = parse_tree(out_file.read_text(encoding="utf-8"))
        ws.journal({"event": "deptree", "module": mdir or None, "ok": True, "includes": incl,
                    "log": str(log_path), "roots": len(roots)})
        return roots, None
    except Exception as exc:                 # 보고서용 부가 정보다. 실패해도 호출한 쪽은 계속한다
        log.warning("deptree(%s): %s: %s", module, type(exc).__name__, exc)
        return [], f"{type(exc).__name__}: {exc}"


def _pom_has_modules(ws: Workspace, rel: str) -> bool:
    try:
        return "<module>" in ws.read(rel)
    except OSError:
        return False


# ---------------------------------------------------------------------------
# 남은 javax API jar 찾기
# ---------------------------------------------------------------------------
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _pom_key(ws: Workspace, rel: str) -> Optional[str]:
    """pom의 ``groupId:artifactId``를 반환한다.
    groupId가 없으면 ``<parent>``에서 가져온다. 읽지 못하면 None을 반환한다."""
    try:
        root = ET.fromstring(ws.read(rel))
    except Exception:
        return None
    vals: dict[str, str] = {}
    parent_group = None
    for child in root:
        tag = _local(child.tag)
        if tag in ("groupId", "artifactId"):
            vals[tag] = (child.text or "").strip()
        elif tag == "parent":
            for pc in child:
                if _local(pc.tag) == "groupId":
                    parent_group = (pc.text or "").strip()
    a = vals.get("artifactId")
    g = vals.get("groupId") or parent_group
    return f"{g}:{a}" if a and g else None


def module_dirs(ws: Workspace) -> list[str]:
    """프로젝트에서 pom이 있는 모든 디렉토리를 반환한다. 의존성 트리를 어느 모듈까지 확인했는지 셀 때 쓴다.
    루트가 먼저 오고, 목록에서 빈 문자열은 루트를 뜻한다. ``src/`` 아래 pom은 모듈이 아니므로 뺀다."""
    out: list[str] = []
    for rel in ws.pom_files():
        if "/src/" in f"/{rel}":
            continue
        d = rel[:-len("pom.xml")].rstrip("/")
        if d not in out:
            out.append(d)
    out.sort(key=lambda d: (d != "", d))
    return out


def _scope_of(node: TreeNode) -> Optional[str]:
    return node.scope or node.gav.scope


def javax_api_inventory(ws: Workspace, cfg: Config, profile: Any = None) -> list[JavaxApiJar]:
    """모듈별 classpath에 있는 javax EE API jar와 그것을 가져오는 직접 의존성(``via``)을 찾는다.
    루트에서 먼저 실행한다. 거기서 트리가 나오지 않은 모듈만 ``-pl <dir> -am``으로 따로 실행한다.
    예외를 던지지 않는다. 실패하면 빈 목록을 반환한다.

    `via` is the first non-reactor node on the path; test-scope paths count only when no other path exists;
    one entry per (API jar, via), the shortest path first."""
    try:
        dirs = module_dirs(ws)
        key_to_dir: dict[str, str] = {}
        aid_to_dir: dict[str, str] = {}
        for d in dirs:
            k = _pom_key(ws, f"{d}/pom.xml" if d else "pom.xml")
            if k:
                key_to_dir.setdefault(k, d)
                aid_to_dir.setdefault(k.split(":", 1)[1], d)

        trees: list[tuple[str, TreeNode]] = []          # (모듈 디렉토리, 루트)
        covered: set[str] = set()

        def collect(roots: list[TreeNode]) -> None:
            for r in roots:
                d = key_to_dir.get(r.gav.key, aid_to_dir.get(r.gav.artifact_id))
                if d is None:
                    d = r.gav.artifact_id
                if d in covered:
                    continue
                covered.add(d)
                trees.append((d, r))

        collect(dependency_tree(ws, cfg, None, JAVAX_API_PATTERNS))
        for d in dirs:
            if d and d not in covered:
                collect(dependency_tree(ws, cfg, d, JAVAX_API_PATTERNS))

        reactor = {r.gav.key for _, r in trees} | set(key_to_dir)
        found: list[tuple[int, JavaxApiJar]] = []
        for d, root in trees:
            paths = [p for p in paths_to([root], lambda n: is_javax_api(n.gav) and not n.omitted)]
            non_test = [p for p in paths if _scope_of(p[-1]) != "test"]
            for p in (non_test or paths):
                leaf = p[-1]
                rest = p[1:-1]
                via_node = next((n for n in rest if n.gav.key not in reactor), None)   # reactor 형제는 건너뛴다
                found.append((len(p), JavaxApiJar(
                    artifact=leaf.gav, module=d or None, scope=_scope_of(leaf),
                    path=[n.text or n.gav.coordinates for n in p],
                    via=via_node.gav if via_node is not None else None,
                    declared=not rest)))
        found.sort(key=lambda t: t[0])                   # 짧은 경로부터. 라이브러리를 선언한 모듈이 먼저 온다
        out: list[JavaxApiJar] = []
        seen: set[tuple[str, str]] = set()
        for _, j in found:
            k = (j.artifact.key, j.via.key if j.via else "")
            if k in seen:
                continue
            seen.add(k)
            out.append(j)
        return out
    except Exception as exc:
        log.warning("javax_api_inventory: %s: %s", type(exc).__name__, exc)
        return []
