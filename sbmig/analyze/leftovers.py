"""자동 변환 뒤에 남은 지원 종료 라이브러리의 흔적(pom 항목, import, 설정 키, 빠진 것이 있는 사용처)을 찾는 모듈.
git이 추적하는 파일만 읽고 예외를 던지지 않는다.

Entry points: :func:`scan_leftovers` (rows + whether the scan finished) and :func:`find_leftovers` (the rows
only). Callers: the completion step before and after every try, the advisory outcome and the report at
finalize. Contract: docs/INTERFACES.md "v2.1z-cs".

Where the rules come from: dependency / management patterns are the library's OWN lists (the analyzer's
``LIBRARY_RULES`` deps + the advisory's ``artifacts``), so a leftover and the advisory's outcome never disagree;
``knowledge/libraries/completion.yml`` (+ ``completion.extra_files``, merged by library id, later wins) adds
import prefixes, setting-key prefixes and usage rules.

What "finished" means per kind (a row disappears exactly when this holds):

* ``dependency`` / ``management``: no ``<dependency>`` whose g:a matches, in ``<dependencies>`` resp.
  ``<dependencyManagement>`` of any tracked pom (comments and ``<exclusion>`` entries are not dependencies;
  profiles and plugin dependencies count).
* ``import``: no ``import`` line of a tracked source starts with one of the prefixes (comments skipped).
* ``property`` (REPORT-ONLY, never given to the LLM): no key of a tracked ``application*`` / ``bootstrap*``
  ``.properties`` / ``.yml`` / ``.yaml`` starts with one of the prefixes; plus the Zipkin endpoint value: the key
  ``management.tracing.export.zipkin.endpoint`` (or the deprecated ``management.zipkin.tracing.endpoint``) with a
  value that does not visibly end in ``/api/v2/spans`` (a ``${…}`` placeholder is flagged unless its default
  visibly ends so).
* ``usage``: rule-specific, always about what an edit in the row's file can clear. ``expect_in: file``: the
  name found by ``find`` is declared in the same file (``declared``) and no declaration window matches
  ``expect``; a name declared nowhere in the file is not flagged. ``expect_in: module-pom`` / ``any-pom``: no
  parsed ``<dependencies>`` entry of the module's pom chain (resp. of any pom) matches ``expect_deps``; the row's
  file is the module pom to edit. ``find_deps`` (pom rules): a pom whose own ``<dependencies>`` match it is
  checked against ``expect_deps`` in its own chain.

Completeness (``LeftoverScan.complete``): False when git did not list the files (``not-git`` / ``git: …``),
more than ``completion.max_files`` candidate files (``max-files``), a candidate larger than
``completion.max_file_kb`` (``max-file-kb``, the path in ``LeftoverScan.file``; default 8192 KiB: generated
sources of a few MiB are normal and the scans are linear) or an exception (``error: <Type>``). Binary candidates (NUL in the
first 8 KiB) and symbolic links / submodules (not regular in git's index) are skipped without making the scan
incomplete.

Linear by construction: every source / settings file is read line by line; ``find`` / ``declared`` / ``expect``
run on one line or on a window of at most ``WINDOW`` characters from a line start (``re.match``); poms go through a
single-pass tag scanner (an unclosed ``<!--`` ends the scan of that pom). At most ``MAX_MATCHES`` find hits per
file and rule and ``MAX_DECLS`` declarations per name.
"""
from __future__ import annotations

import fnmatch
import logging
import os
import posixpath
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

from sbmig.core.models import LibraryLeftover

log = logging.getLogger("sbmig.analyze")

KINDS = ("dependency", "management", "import", "property", "usage")
ACTIONABLE = ("dependency", "management", "import", "usage")       # property는 보고만 한다
SOURCE_GLOBS = ("*.java", "*.kt", "*.groovy")
SETTINGS_GLOBS = ("application*.properties", "application*.yml", "application*.yaml",
                  "bootstrap*.properties", "bootstrap*.yml", "bootstrap*.yaml")
EXPECT_IN = ("file", "module-pom", "any-pom")
ENDPOINT_KEYS = ("management.tracing.export.zipkin.endpoint", "management.zipkin.tracing.endpoint")
ENDPOINT_SUFFIX = "/api/v2/spans"
# 변환 전 키가 있었을 때만 값을 확인해야 하는 새 키: (새 키, 변환 전 키). 업스트림 레시피가 이름만 바꾸고 값의 뜻은 다르다
RENAMED_VALUE_CHECKS = {"sleuth": (("management.tracing.propagation.type", "spring.sleuth.propagation.type"),
                                   # spring.sleuth.enabled는 내보내기만 끄는 키로 옮겨진다. 추적 자체는 켜진 채다
                                   ("management.tracing.export.enabled", "spring.sleuth.enabled"))}
ASIS_KEYS_MAX = 200                        # 권고 하나에 남기는 변환 전 설정 키 이름 수의 상한
MAX_MATCHES = 200
MAX_DECLS = 50
WINDOW = 1200
BINARY_PROBE = 8192
GIT_TIMEOUT_S = 120

_TAG_RE = re.compile(r"<(/?)([A-Za-z_][\w.:-]{0,100})[^<>]{0,2000}?(/?)>")
_IMPORT_RE = re.compile(r"[ \t]*import[ \t]+(?:static[ \t]+)?([A-Za-z_$][\w$.]{0,300})")
_YAML_KEY_RE = re.compile(r"([ ]*)(?:\"([^\"]{1,200})\"|'([^']{1,200})'|([^\s#'\"{}\[\],&*!|>%@`-][^:#]{0,200}?))"
                          r"[ \t]*:(?:[ \t]+(.{0,2000}))?$")
_PROP_RE = re.compile(r"((?:\\.|[^=:\s\\]){1,300})[ \t]*(?:[=:][ \t]*|[ \t]+)?(.{0,2000})")


@dataclass
class UsageRule:
    """사용처 규칙 하나를 담는 클래스. ``find``는 한 줄에서 찾는다."""
    id: str
    what: str
    files: tuple[str, ...]
    find: "re.Pattern[str]"
    expect_in: str = "file"
    expect: str = ""                          # file: 선언 창에 re.match할 식({name})
    declared: str = ""                        # file: 선언 줄에 re.match할 식({name})
    expect_deps: tuple[str, ...] = ()         # module-pom / any-pom: 있어야 하는 의존성 g:a 패턴
    when: Optional["re.Pattern[str]"] = None
    find_deps: tuple[str, ...] = ()           # pom 규칙: 그 pom의 <dependencies>에 이 g:a가 있으면 검사한다
    needs: tuple[str, ...] = ()               # 이 흔적을 고치려면 있어야 하는 아티팩트(g:a 패턴). 저장소에 없으면 묻지 않는다
    asis_deps: tuple[str, ...] = ()           # 변환 전 프로젝트가 이 g:a를 선언했을 때만 검사한다(any-pom 규칙)

    def compiled(self, template: str, name: str) -> Optional["re.Pattern[str]"]:
        """이름을 넣은 식을 반환한다. 컴파일하지 못하면 None이다."""
        try:
            return re.compile(template.replace("{name}", re.escape(name)))
        except re.error:
            return None


@dataclass
class LibraryRules:
    """라이브러리 하나의 흔적 규칙을 담는 클래스."""
    id: str
    dependencies: list[str] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    properties: list[str] = field(default_factory=list)
    usage: list[UsageRule] = field(default_factory=list)

    def usage_rule(self, rule_id: str) -> Optional[UsageRule]:
        """id로 사용처 규칙을 찾는다. 없으면 None이다."""
        return next((u for u in self.usage if u.id == rule_id), None)


@dataclass(frozen=True)
class LeftoverScan:
    """흔적 검사 결과를 담는 클래스. ``complete``가 False면 남은 것을 모른다는 뜻이다(``why``에 이유)."""
    rows: list[LibraryLeftover]
    complete: bool
    why: str = ""
    file: str = ""                            # 크기 상한을 넘은 파일(프로젝트 기준 경로). 운영자가 이유를 보게 한다


def actionable(rows: Iterable[LibraryLeftover]) -> list[LibraryLeftover]:
    """수정 루프가 고칠 흔적만 반환한다. 설정 키(property)는 보고만 하므로 뺀다."""
    return [r for r in rows if r.kind in ACTIONABLE]


# ---------------------------------------------------------------------------------------------- 규칙 읽기
def _rule_files(cfg: Any) -> list[Path]:
    """지원 종료 라이브러리의 흔적을 찾는 규칙 파일의 경로를 반환한다.
    기본 파일(``completion.file``)이 먼저고 추가 파일(``completion.extra_files``)이 뒤에 온다."""
    cc = getattr(cfg, "completion", None)
    names = [getattr(cc, "file", "") or "knowledge/libraries/completion.yml"] + list(getattr(cc, "extra_files", None)
                                                                                      or [])
    out: list[Path] = []
    for n in names:
        try:
            out.append(cfg.resolve_path(n) if hasattr(cfg, "resolve_path") else Path(n))
        except Exception as e:  # noqa: BLE001 - 경로를 만들 수 없으면 그 파일은 건너뛴다
            log.warning("completion rules file %s skipped: %s", n, e)
    return out


def _strings(v: Any) -> list[str]:
    """규칙 파일의 값을 문자열 목록으로 바꾼다. 값 하나만 썼어도 목록으로 만들고 빈 값은 뺀다."""
    return [str(x) for x in ([v] if isinstance(v, str) else (v or [])) if str(x).strip()]


def _usage(lib: str, row: Any) -> Optional[UsageRule]:
    """사용처 규칙 한 줄을 만든다. 잘못된 줄이면 경고를 남기고 None을 반환한다."""
    if not isinstance(row, dict):
        return None
    rid = str(row.get("id") or "").strip()
    try:
        files = tuple(_strings(row.get("files")) or SOURCE_GLOBS)
        where = str(row.get("expect_in") or "file")
        find_deps = tuple(_strings(row.get("find_deps")))
        asis_deps = tuple(_strings(row.get("asis_deps")))
        if not rid or not (row.get("find") or find_deps or asis_deps) or where not in EXPECT_IN:
            raise ValueError("id, find (or find_deps / asis_deps) and a known expect_in are required")
        if find_deps and where != "module-pom":
            raise ValueError("find_deps needs expect_in module-pom")
        if asis_deps and where != "any-pom":
            raise ValueError("asis_deps needs expect_in any-pom")
        rule = UsageRule(id=rid, what=str(row.get("what") or rid), files=files, find_deps=find_deps,
                         needs=tuple(_strings(row.get("needs"))), asis_deps=asis_deps,
                         find=re.compile(str(row.get("find") or "(?!)")),
                         expect_in=where, expect=str(row.get("expect") or ""), declared=str(row.get("declared") or ""),
                         expect_deps=tuple(_strings(row.get("expect_deps"))),
                         when=re.compile(str(row["when"])) if row.get("when") else None)
        if where == "file" and not (rule.expect and rule.declared):
            raise ValueError("expect_in file needs declared and expect")
        if where != "file" and not rule.expect_deps:
            raise ValueError(f"expect_in {where} needs expect_deps")
        for t in (rule.expect, rule.declared):
            if t:
                re.compile(t.replace("{name}", "x"))
        return rule
    except (re.error, ValueError, TypeError) as e:
        log.warning("completion rule %s/%s dropped: %s", lib, rid or "?", e)
        return None


def _own_artifacts(cfg: Any) -> dict[str, list[str]]:
    """라이브러리 id마다 그 라이브러리로 보는 아티팩트 패턴(``g:a``)을 모아 반환한다.
    규칙 파일에 같은 목록을 또 쓰지 않도록 분석기 규칙과 권고 목록에 있는 패턴을 가져온다.
    둘 중 하나를 읽지 못하면 경고를 남기고 나머지만 쓴다."""
    out: dict[str, list[str]] = {}
    try:
        from sbmig.analyze.libraries import LIBRARY_RULES
        for r in LIBRARY_RULES:
            out.setdefault(r.name, []).extend(r.deps)
    except Exception as e:  # noqa: BLE001 - 분석기 규칙을 읽지 못하면 권고 목록만 쓴다
        log.warning("leftovers: the analyzer's library rules are unavailable: %s", e)
    try:
        from sbmig.advisory.catalog import load_advisories
        for e in load_advisories(cfg).entries:
            pats = list(getattr(e, "artifacts", None) or [])
            for key in {e.id, getattr(e, "library", "") or e.id}:
                lst = out.setdefault(key, [])
                lst.extend(p for p in pats if p not in lst)
    except Exception as e:  # noqa: BLE001 - 권고 목록을 읽지 못하면 분석기 규칙만 쓴다
        log.warning("leftovers: the advisory catalog is unavailable: %s", e)
    return out


def load_rules(cfg: Any) -> dict[str, LibraryRules]:
    """흔적 규칙을 라이브러리 id별로 읽어 반환한다. 읽지 못한 파일은 경고만 남긴다. 예외를 던지지 않는다."""
    import yaml

    out: dict[str, LibraryRules] = {}
    own = _own_artifacts(cfg)
    for path in _rule_files(cfg):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except FileNotFoundError:
            log.warning("completion rules file %s not found", path)
            continue
        except Exception as e:  # noqa: BLE001 - 깨진 규칙 파일 때문에 실행이 멈추지 않게 한다
            log.warning("completion rules file %s unreadable: %s: %s", path, type(e).__name__, e)
            continue
        libs = data.get("libraries") if isinstance(data, dict) else None
        for lib, row in (libs.items() if isinstance(libs, dict) else []):
            if not isinstance(row, dict):
                continue
            lib = str(lib)
            usage = [u for u in (_usage(lib, r) for r in (row.get("usage") or [])) if u]
            out[lib] = LibraryRules(id=lib, dependencies=list(dict.fromkeys(own.get(lib, []))),
                                    imports=_strings(row.get("imports")), properties=_strings(row.get("properties")),
                                    usage=usage)
    return out


# ---------------------------------------------------------------------------------------------- 파일 모으기
class _Incomplete(Exception):
    """검사를 끝까지 하지 못했다는 뜻의 내부 예외. ``file``은 원인이 된 파일이다."""

    def __init__(self, why: str, file: str = ""):
        super().__init__(why)
        self.file = file


def _root_of(view: Any) -> Path:
    """프로젝트 루트 경로를 반환한다. 경로(str, Path)면 그 경로이고, 아니면 ``view.root``다."""
    if isinstance(view, (str, os.PathLike)):
        return Path(view)
    return Path(str(getattr(view, "root")))


def tracked_files(view: Any) -> list[str]:
    """git이 추적하는 일반 파일의 상대 경로를 반환한다. 링크와 하위 모듈은 뺀다.
    git이 답하지 않으면 ``_Incomplete``를 던진다."""
    root = _root_of(view)
    try:
        cp = subprocess.run(["git", "-c", "core.quotepath=off", "ls-files", "-s", "-z"], cwd=str(root),
                            capture_output=True, timeout=GIT_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        raise _Incomplete(f"git: {type(e).__name__}") from e
    if cp.returncode != 0:
        err = (cp.stderr or b"").decode("utf-8", "replace")
        raise _Incomplete("not-git" if "not a git repository" in err else f"git: {err.strip()[:120]}")
    out: list[str] = []
    ignored = getattr(view, "is_ignored", None) if not isinstance(view, (str, os.PathLike)) else None
    # 재구성이 이관한 빌드 밖에 남겨 둔 파일은 남은 사용처가 아니다
    outside = getattr(view, "is_outside_build", None) if not isinstance(view, (str, os.PathLike)) else None
    for item in (cp.stdout or b"").split(b"\0"):
        if not item or b"\t" not in item:
            continue
        meta, path = item.split(b"\t", 1)
        mode = meta.split(b" ", 1)[0]
        if mode not in (b"100644", b"100755"):
            continue                               # 링크(120000)와 하위 모듈(160000)은 읽지 않는다
        rel = path.decode("utf-8", "replace")
        if (callable(ignored) and ignored(rel)) or (callable(outside) and outside(rel)):
            continue
        out.append(rel)
    return out


def walked_files(view: Any, max_files: int) -> list[str]:
    """git 작업 트리가 아닐 때 쓰는 목록이다. 폴더를 직접 훑어 일반 파일의 상대 경로를 반환한다.
    .git, target, node_modules와 링크는 들어가지 않는다. ``max_files``개를 넘으면 ``_Incomplete``다."""
    root = _root_of(view)
    outside = getattr(view, "is_outside_build", None) if not isinstance(view, (str, os.PathLike)) else None
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(str(root)):
        dirnames[:] = sorted(d for d in dirnames if d not in (".git", "target", "node_modules", ".idea"))
        rel_dir = os.path.relpath(dirpath, str(root)).replace(os.sep, "/")
        for name in sorted(filenames):
            p = Path(dirpath) / name
            if p.is_symlink():
                continue
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            if callable(outside) and outside(rel):
                continue
            out.append(rel)
            if len(out) > max_files * 50:
                raise _Incomplete("max-files")
    return out


def _match(name: str, globs: Iterable[str]) -> bool:
    return any(fnmatch.fnmatch(name, g) for g in globs)


@dataclass
class _Tree:
    """후보 파일과 읽은 내용을 담는 클래스."""
    root: Path
    max_bytes: int
    poms: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    settings: list[str] = field(default_factory=list)
    others: list[str] = field(default_factory=list)
    texts: dict[str, Optional[str]] = field(default_factory=dict)
    _lines: dict[str, list[tuple[int, str]]] = field(default_factory=dict)

    def lines(self, rel: str) -> list[tuple[int, str]]:
        """파일의 (줄 시작 위치, 줄) 목록을 한 번 만들어 둔다. 소스는 주석과 빈 줄을 뺀다."""
        if rel not in self._lines:
            text = self.read(rel) or ""
            if _match(posixpath.basename(rel), SOURCE_GLOBS):
                self._lines[rel] = list(code_lines(text))
            else:
                out, pos = [], 0
                for ln in text.split("\n"):
                    if ln.strip():
                        out.append((pos, ln))
                    pos += len(ln) + 1
                self._lines[rel] = out
        return self._lines[rel]

    def read(self, rel: str) -> Optional[str]:
        """파일을 읽어 문자열로 반환한다. 바이너리나 읽기 실패는 None이다. 상한보다 크면 ``_Incomplete``다."""
        if rel in self.texts:
            return self.texts[rel]
        text: Optional[str] = None
        p = self.root / rel
        try:
            if not p.is_symlink() and p.is_file():
                with open(p, "rb") as fh:
                    data = fh.read(self.max_bytes + 1)
                if len(data) > self.max_bytes:
                    raise _Incomplete("max-file-kb", rel)
                if b"\x00" not in data[:BINARY_PROBE]:
                    text = data.decode("utf-8", "replace")
        except OSError:
            text = None
        self.texts[rel] = text
        return text


def _tree(view: Any, cfg: Any, rules: dict[str, LibraryRules], listing: Optional[list[str]] = None) -> _Tree:
    """검사할 파일을 pom, 소스, 설정 파일, 그 밖에 규칙이 보는 파일로 나눠 담는다. 어느 쪽도 아닌 파일은 뺀다.
    ``listing``이 없으면 git이 추적하는 파일을 본다.
    ``completion.max_files``를 넘으면 ``_Incomplete``를 던진다. 일부만 보고 흔적이 없다고 하지 않기 위해서다."""
    cc = getattr(cfg, "completion", None)
    max_files = max(1, int(getattr(cc, "max_files", 20000) or 20000))
    max_bytes = max(1, int(getattr(cc, "max_file_kb", 8192) or 8192)) * 1024
    t = _Tree(root=_root_of(view), max_bytes=max_bytes)
    usage_globs = {g for r in rules.values() for u in r.usage for g in u.files}
    n = 0
    for rel in (listing if listing is not None else tracked_files(view)):
        name = posixpath.basename(rel)
        bucket = (t.poms if name == "pom.xml" else t.sources if _match(name, SOURCE_GLOBS)
                  else t.settings if _match(name, SETTINGS_GLOBS) else t.others if _match(name, usage_globs) else None)
        if bucket is None:
            continue
        n += 1
        if n > max_files:
            raise _Incomplete("max-files")
        bucket.append(rel)
    return t


# ---------------------------------------------------------------------------------------------- 종류별 검사
def pom_entries(text: str) -> list[tuple[str, str]]:
    """pom 텍스트에서 (g:a, ``dependency`` 또는 ``management``) 목록을 한 번 훑어 반환한다.
    주석과 exclusion은 의존성이 아니다. 닫히지 않은 주석을 만나면 거기서 멈춘다."""
    return pom_info(text)[1]


def pom_info(text: str) -> tuple[str, list[tuple[str, str]]]:
    """pom 텍스트를 한 번 훑어 (그 pom의 g:a, 의존성 목록)을 반환한다. groupId가 없으면 parent의 것을 쓴다."""
    out: list[tuple[str, str]] = []
    own: dict[str, str] = {}
    stack: list[str] = []
    cur: Optional[dict[str, str]] = None
    cur_mgmt = False
    pos, n = 0, len(text)
    while pos < n:
        lt = text.find("<", pos)
        if lt < 0:
            break
        if text.startswith("<!--", lt):
            end = text.find("-->", lt + 4)
            if end < 0:
                break
            pos = end + 3
            continue
        if text.startswith("<?", lt) or text.startswith("<!", lt):
            gt = text.find(">", lt + 2)
            if gt < 0:
                break
            pos = gt + 1
            continue
        m = _TAG_RE.match(text, lt)
        if not m:
            pos = lt + 1
            continue
        closing, name, selfclose = m.group(1) == "/", m.group(2), m.group(3) == "/"
        local = name.rsplit(":", 1)[-1]
        if closing:
            if local in stack:
                while stack and stack.pop() != local:
                    pass
            if local == "dependency" and cur is not None:
                if cur.get("groupId") and cur.get("artifactId"):
                    out.append((f"{cur['groupId']}:{cur['artifactId']}", "management" if cur_mgmt else "dependency"))
                cur = None
        elif not selfclose:
            if local == "dependency" and stack and stack[-1] == "dependencies":
                cur, cur_mgmt = {}, "dependencyManagement" in stack
            elif cur is not None and local in ("groupId", "artifactId") and stack and stack[-1] == "dependency":
                end = text.find("<", m.end())
                if end < 0:
                    break
                cur[local] = text[m.end():end].strip()
            elif local in ("groupId", "artifactId") and stack in (["project"], ["project", "parent"]):
                end = text.find("<", m.end())
                if end < 0:
                    break
                own.setdefault(("parent-" if len(stack) == 2 else "") + local, text[m.end():end].strip())
            stack.append(local)
        pos = m.end()
    g = own.get("groupId") or own.get("parent-groupId") or ""
    pg = own.get("parent-groupId") or g
    # 형제 모듈을 ${project.groupId}로 적는 일이 흔하다. 그 pom의 groupId로 바꿔 둔다
    subst = {"${project.groupId}": g, "${pom.groupId}": g, "${groupId}": g, "${project.parent.groupId}": pg,
             "${parent.groupId}": pg, "${project.artifactId}": own.get("artifactId", "")}
    out = [(":".join(subst.get(x, x) or x for x in ga.split(":", 1)), where) for ga, where in out]
    return (f"{g}:{own['artifactId']}" if g and own.get("artifactId") else ""), out


def property_items(rel: str, text: str) -> list[tuple[str, str]]:
    """설정 파일의 (키, 값) 목록을 반환한다. yml은 들여쓰기로 이어 붙인 경로다. 값이 있는 키와 목록을 가진 키만 낸다."""
    lines = text.splitlines()
    if rel.endswith(".properties"):
        items: list[tuple[str, str]] = []
        cont = False
        for ln in lines:
            s = ln.strip()
            if cont:
                cont = s.endswith("\\")
                continue
            if not s or s[0] in "#!":
                continue
            m = _PROP_RE.match(s)
            if m:
                items.append((m.group(1).replace("\\", ""), m.group(2).strip()))
            cont = s.endswith("\\")
        return items
    items = []
    stack: list[tuple[int, str]] = []
    block = -1                                     # 블록 스칼라(| >)의 들여쓰기. 그보다 깊은 줄은 값이다
    for i, ln in enumerate(lines):
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        if ln.startswith("---") or ln.startswith("..."):
            stack, block = [], -1
            continue
        indent = len(ln) - len(ln.lstrip(" "))
        if block >= 0:
            if indent > block:
                continue
            block = -1
        if ln.lstrip().startswith("- "):
            continue
        m = _YAML_KEY_RE.match(ln.rstrip())
        if not m:
            continue
        key = (m.group(2) or m.group(3) or m.group(4) or "").strip()
        value = (m.group(5) or "").strip()
        while stack and stack[-1][0] >= indent:
            stack.pop()
        path = ".".join([k for _, k in stack] + [key])
        if value and not value.startswith("#"):
            items.append((path, value))
            if value[:1] in "|>":
                block = indent
            continue
        nxt = next((x for x in lines[i + 1:i + 50] if x.strip() and not x.lstrip().startswith("#")), "")
        if nxt.lstrip().startswith("- ") and len(nxt) - len(nxt.lstrip(" ")) >= indent:
            items.append((path, ""))               # 목록 값을 가진 키
        stack.append((indent, key))
    return items


def property_keys(rel: str, text: str) -> list[str]:
    """설정 파일의 키 이름만 반환한다(:func:`property_items`의 키).
    어떤 라이브러리의 설정이 있는지 볼 때 쓴다. 비밀 값일 수 있는 설정 값은 넘기지 않는다."""
    return [k for k, _ in property_items(rel, text)]


def _endpoint_unfinished(value: str) -> bool:
    """Zipkin 엔드포인트 값이 확인이 필요한지 반환한다. 눈에 보이게 ``/api/v2/spans``로 끝나지 않으면 확인 대상이다.
    자리표시자(``${ZIPKIN_URL:http://zipkin:9411}``)도 그 기본값이나 실제 값을 모르므로 확인 대상이다."""
    v = value.split(" #", 1)[0].strip().strip("'\"").strip().replace("\\", "")
    if "${" in v:
        v = v.rstrip("}")                          # ${X:…/api/v2/spans}의 기본값은 끝이 보인다
    return bool(v) and not v.rstrip("/").endswith(ENDPOINT_SUFFIX)


def code_lines(text: str) -> Iterable[tuple[int, str]]:
    """소스의 (줄 시작 위치, 줄)을 내놓는다. 줄 주석과 블록 주석 안의 줄은 뺀다. 한 번 훑는다."""
    pos = 0
    in_block = False
    for ln in text.split("\n"):
        start = pos
        pos += len(ln) + 1
        s = ln.lstrip()
        if not s:
            continue                               # 빈 줄은 볼 것이 없다
        if in_block:
            if "*/" in ln:
                in_block = False
            continue
        if s.startswith("//"):
            continue
        if s.startswith("/*"):
            in_block = "*/" not in s[2:]
            continue
        yield start, ln


def _module_poms(rel: str, poms: set[str]) -> list[str]:
    """파일이 속한 모듈의 pom과 그 위 폴더의 pom을 가까운 것부터 반환한다.
    그 파일을 컴파일할 때 어떤 의존성이 있는지 찾는 데 쓴다. 첫 번째가 파일이 속한 모듈의 pom이다.
    위로 올라가도 pom이 없으면 빈 목록이다."""
    out: list[str] = []
    d = posixpath.dirname(rel)
    while True:
        p = f"{d}/pom.xml" if d else "pom.xml"
        if p in poms:
            out.append(p)
        if not d:
            return out
        d = posixpath.dirname(d)


def module_entries(pom: str, poms: set[str], entries: dict[str, list[tuple[str, str]]],
                   coords: dict[str, str]) -> list[tuple[str, str]]:
    """모듈이 쓰는 의존성 항목을 모은다. 그 pom과 위 폴더의 pom, 그리고 의존하는 형제 모듈의 같은 범위다.
    형제 모듈은 좌표로 찾고 따라간 모듈 수는 pom 수를 넘지 않는다."""
    by_coord = {c: p for p, c in coords.items() if c}
    seen: set[str] = set()
    todo = [pom]
    out: list[tuple[str, str]] = []
    while todo:
        cur = todo.pop()
        if cur in seen:
            continue
        seen.add(cur)
        for p in _module_poms(cur, poms):
            for e in entries.get(p, []):
                out.append(e)
                sib = by_coord.get(e[0]) if e[1] == "dependency" else None
                if sib and sib not in seen:
                    todo.append(sib)
    return out


def _deps_match(pats: Iterable[str], entries: Iterable[tuple[str, str]]) -> bool:
    """pom 항목 가운데 패턴에 맞는 ``<dependencies>`` 선언이 있으면 True를 반환한다.
    ``dependencyManagement`` 같은 다른 위치의 항목은 실제로 쓰는 것이 아니라서 세지 않는다."""
    pats = list(pats)
    return any(where == "dependency" and any(fnmatch.fnmatchcase(ga, p) for p in pats) for ga, where in entries)


def _file_rule_hit(rule: UsageRule, text: str, names: list[str], lines: list[tuple[int, str]]) -> bool:
    """한 파일 안에서 답을 찾는 규칙을 검사한다. True면 고쳐야 할 사용처가 남아 있는 파일이다.
    찾은 이름이 이 파일에 선언돼 있는데 어느 선언도 규칙이 기대하는 모양(``expect``)이 아닐 때 True다.
    그 밖에는 False다. 선언이 이 파일에 없어 판단할 수 없는 경우도 False다."""
    for name in names:
        decl = rule.compiled(rule.declared, name)
        want = rule.compiled(rule.expect, name)
        if decl is None or want is None:
            continue
        decls = 0
        ok = False
        for start, ln in lines:
            if name not in ln or not decl.match(ln[:WINDOW]):
                continue
            decls += 1
            if want.match(text, start, min(len(text), start + WINDOW)):
                ok = True
                break
            if decls >= MAX_DECLS:
                break
        if decls and not ok:
            return True
    return False


def _usage_rows(lib: str, rule: UsageRule, t: _Tree, entries: dict[str, list[tuple[str, str]]],
                coords: Optional[dict[str, str]] = None, asis_artifacts: Iterable[str] = ()) -> list[LibraryLeftover]:
    """사용처 규칙 하나를 프로젝트에 적용해, 교체가 덜 끝난 곳을 파일마다 한 줄씩 반환한다.
    규칙은 셋 중 하나다.
    - ``asis_deps``: 변환 전에 있던 아티팩트의 일을 지금 맡은 의존성이 있는지 본다
    - ``find_deps``: 어떤 의존성을 선언한 pom에 함께 있어야 할 의존성이 있는지 본다
    - 그 밖: 소스와 설정 파일에서 사용처를 찾고, 필요한 선언이나 의존성이 있는지 본다"""
    rows: dict[str, LibraryLeftover] = {}
    pom_set = set(t.poms)
    if rule.asis_deps:
        # 변환 전 프로젝트에 있던 아티팩트가 하던 일을 최종 트리의 어느 pom도 맡지 않으면 루트 pom에 한 줄 남긴다
        had = [ga for ga in asis_artifacts if any(fnmatch.fnmatchcase(str(ga), p) for p in rule.asis_deps)]
        if had and t.poms and not _deps_match(rule.expect_deps, [e for es in entries.values() for e in es]):
            root = "pom.xml" if "pom.xml" in pom_set else sorted(t.poms, key=lambda p: (p.count("/"), p))[0]
            rows[root] = LibraryLeftover(library=lib, kind="usage", file=root, what=rule.id)
        return list(rows.values())
    if rule.find_deps:
        # pom 규칙: 이 pom이 선언한 의존성이 검사를 시작하고, 이 pom과 위쪽 pom의 <dependencies>가 답한다
        for pom in t.poms:
            if not _deps_match(rule.find_deps, entries.get(pom, [])):
                continue
            if not _deps_match(rule.expect_deps, module_entries(pom, pom_set, entries, coords or {})):
                rows[pom] = LibraryLeftover(library=lib, kind="usage", file=pom, what=rule.id)
        return list(rows.values())
    all_entries = [e for es in entries.values() for e in es]
    candidates = [r for r in (t.sources + t.settings + t.others) if _match(posixpath.basename(r), rule.files)]
    for rel in candidates:
        text = t.read(rel)
        if not text:
            continue
        names: list[str] = []
        when = rule.when is None
        for _start, ln in t.lines(rel):
            if not when and rule.when.search(ln):
                when = True
            m = rule.find.search(ln)
            if m:
                names.append(m.groupdict().get("name") or "")
                if len(names) >= MAX_MATCHES:
                    break
        if not names or not when:
            continue
        if rule.expect_in == "file":
            if _file_rule_hit(rule, text, list(dict.fromkeys(names)), t.lines(rel)):
                rows[rel] = LibraryLeftover(library=lib, kind="usage", file=rel, what=rule.id)
            continue
        chain = _module_poms(rel, pom_set)
        have = all_entries if rule.expect_in == "any-pom" else (
            module_entries(chain[0], pom_set, entries, coords or {}) if chain else [])
        if not _deps_match(rule.expect_deps, have):
            target = chain[0] if chain else ("pom.xml" if "pom.xml" in pom_set else rel)
            rows[target] = LibraryLeftover(library=lib, kind="usage", file=target, what=rule.id)
    return list(rows.values())


def scan_leftovers(view: Any, cfg: Any, libraries: Optional[Iterable[str]] = None, *,
                   rules: Optional[dict[str, LibraryRules]] = None,
                   asis_keys: Optional[dict[str, Iterable[str]]] = None,
                   asis_artifacts: Optional[dict[str, Iterable[str]]] = None) -> LeftoverScan:
    """프로젝트에 남은 지원 종료 라이브러리의 흔적을 찾아 결과와 검사를 끝까지 했는지를 반환한다. 예외를 던지지 않는다.
    ``libraries``가 없으면 설정 ``completion.libraries``의 라이브러리를 모두 본다.
    행은 (라이브러리, 종류, 파일, 내용) 순으로 정렬되고 같은 행은 한 번만 나온다.
    ``asis_keys``(라이브러리 id: 변환 전 설정 키 이름, ``AdvisoryFinding.asis_keys``)가 있으면 이름만 바뀌고 값의 뜻이 다른
    키(``RENAMED_VALUE_CHECKS``)도 확인할 값으로 낸다. ``asis_artifacts``(라이브러리 id: 변환 전 g:a,
    ``AdvisoryFinding.artifacts``)가 있으면 ``asis_deps`` 규칙도 본다."""
    try:
        return LeftoverScan(rows=_find(view, cfg, libraries, rules, asis_keys, asis_artifacts), complete=True)
    except _Incomplete as e:
        log.warning("leftover search incomplete (%s%s): what is left is unknown", e,
                    f": {e.file} is larger than completion.max_file_kb" if e.file else "")
        return LeftoverScan(rows=[], complete=False, why=str(e), file=e.file)
    except Exception as e:  # noqa: BLE001 - 흔적 검사 때문에 실행을 멈추지 않는다
        log.warning("leftover search failed: %s: %s — what is left is unknown", type(e).__name__, e)
        return LeftoverScan(rows=[], complete=False, why=f"error: {type(e).__name__}")


def find_leftovers(view: Any, cfg: Any, libraries: Optional[Iterable[str]] = None, *,
                   rules: Optional[dict[str, LibraryRules]] = None,
                   asis_keys: Optional[dict[str, Iterable[str]]] = None,
                   asis_artifacts: Optional[dict[str, Iterable[str]]] = None) -> list[LibraryLeftover]:
    """:func:`scan_leftovers`가 찾은 흔적만 반환한다.
    빈 목록은 남은 흔적이 없거나 검사를 끝까지 하지 못했다는 뜻이다. 둘을 구분해야 하면 ``scan_leftovers``를 쓴다."""
    return scan_leftovers(view, cfg, libraries, rules=rules, asis_keys=asis_keys, asis_artifacts=asis_artifacts).rows


def _key_norm(key: str) -> str:
    """설정 키를 느슨한 표기(대소문자, ``-``, ``_``)와 상관없이 비교할 수 있게 만든다."""
    return re.sub(r"[-_]", "", key).lower()


def _advised_first(library: str, keys: Iterable[str]) -> list[str]:
    """보고서가 따로 설명하는 키(``sbmig.report.eol.ADVISED_ASIS_KEYS``)를 앞에, 나머지를 이름순으로 둔다.
    상한으로 자를 때 그 키가 밀려나지 않게 하기 위해서다."""
    try:
        from sbmig.report import eol
        advised = getattr(eol, "ADVISED_ASIS_KEYS", None)
        if advised is None:
            advised = {lib: tuple(r[0] for r in rows) for lib, rows in getattr(eol, "DELETED_KEYS", {}).items()}
        want = {_key_norm(k) for k in advised.get(library, ())}
    except Exception:  # noqa: BLE001 - 목록을 읽지 못하면 이름순만 쓴다
        want = set()
    keys = sorted(set(keys))
    return [k for k in keys if _key_norm(k) in want] + [k for k in keys if _key_norm(k) not in want]


def asis_setting_keys(view: Any, cfg: Any, libraries: Optional[Iterable[str]] = None, *,
                      rules: Optional[dict[str, LibraryRules]] = None, limit: int = ASIS_KEYS_MAX
                      ) -> tuple[dict[str, list[str]], bool, str]:
    """변환 전 프로젝트의 설정 키 이름을 라이브러리별로 찾아 (키 이름, 끝까지 했는지, 이유)를 반환한다.
    :func:`asis_setting_scan`과 같고 원인이 된 파일만 뺐다. 끝까지 하지 못했으면 키 이름은 비어 있다."""
    keys, complete, why, _file = asis_setting_scan(view, cfg, libraries, rules=rules, limit=limit)
    return keys, complete, why


def asis_setting_scan(view: Any, cfg: Any, libraries: Optional[Iterable[str]] = None, *,
                      rules: Optional[dict[str, LibraryRules]] = None, limit: int = ASIS_KEYS_MAX
                      ) -> tuple[dict[str, list[str]], bool, str, str]:
    """변환 전 트리의 설정 파일에서 라이브러리별 설정 키 이름을 찾아 (id: 정렬한 이름, 끝까지 했는지, 이유)로 반환한다.
    값은 담지 않는다. git 작업 트리가 아니면 폴더를 직접 훑는다. 예외를 던지지 않는다.

    Same reader and prefix rules as kind `property` (`property_items`, the `_Tree` caps); at most `limit` names
    per library. Not complete -> ({}, False, why) and one WARNING."""
    try:
        every = rules if rules is not None else load_rules(cfg)
        wanted = set(libraries) if libraries is not None else set(every)
        chosen = {k: v for k, v in every.items() if k in wanted and v.properties}
        if not chosen:
            return {}, True, "", ""
        cc = getattr(cfg, "completion", None)
        try:
            listing = tracked_files(view)
        except _Incomplete as e:
            if str(e) != "not-git":
                raise
            listing = walked_files(view, max(1, int(getattr(cc, "max_files", 20000) or 20000)))
        settings_only = [r for r in listing if _match(posixpath.basename(r), SETTINGS_GLOBS)]
        t = _tree(view, cfg, {}, listing=settings_only)
        out: dict[str, list[str]] = {}
        for rel in t.settings:
            keys = property_keys(rel, t.read(rel) or "")
            for lib, r in chosen.items():
                for k in keys:
                    if any(k.startswith(p) or k + "." == p for p in r.properties):
                        out.setdefault(lib, []).append(k)
        return {lib: _advised_first(lib, v)[:max(0, int(limit))] for lib, v in out.items()}, True, "", ""
    except _Incomplete as e:
        log.warning("as-is setting keys not read (%s%s): the list stays empty", e,
                    f": {e.file} is larger than completion.max_file_kb" if e.file else "")
        return {}, False, str(e), e.file
    except Exception as e:  # noqa: BLE001 - 분석이 멈추지 않게 한다
        log.warning("as-is setting keys not read: %s: %s — the list stays empty", type(e).__name__, e)
        return {}, False, f"error: {type(e).__name__}", ""


def _find(view: Any, cfg: Any, libraries: Optional[Iterable[str]],
          rules: Optional[dict[str, LibraryRules]],
          asis_keys: Optional[dict[str, Iterable[str]]] = None,
          asis_artifacts: Optional[dict[str, Iterable[str]]] = None) -> list[LibraryLeftover]:
    """:func:`scan_leftovers`의 본체. pom 의존성, import, 설정 키, 사용처 규칙에서 라이브러리의 흔적을 모은다.
    흔적이 없거나 검사할 라이브러리가 없으면 빈 목록이다. 파일을 다 볼 수 없으면 ``_Incomplete``를 던진다."""
    every = rules if rules is not None else load_rules(cfg)
    if libraries is None:
        libraries = list(getattr(getattr(cfg, "completion", None), "libraries", None) or every)
    wanted = {str(x) for x in libraries}
    chosen = {k: v for k, v in every.items() if k in wanted}
    if not chosen:
        return []
    t = _tree(view, cfg, chosen)
    rows: set[tuple[str, str, str, str]] = set()
    infos = {p: pom_info(t.read(p) or "") for p in t.poms}
    entries = {p: i[1] for p, i in infos.items()}
    coords = {p: i[0] for p, i in infos.items()}
    imports: dict[str, list[str]] = {}
    for rel in t.sources:
        text = t.read(rel)
        if text and "import" in text:
            imports[rel] = [m.group(1) for _s, ln in t.lines(rel) if (m := _IMPORT_RE.match(ln))]
    items = {rel: property_items(rel, t.read(rel) or "") for rel in t.settings}
    for lib, r in chosen.items():
        for pom, ents in entries.items():
            for ga, where in ents:
                if any(fnmatch.fnmatchcase(ga, g) for g in r.dependencies):
                    rows.add((lib, where, pom, ga))
        for rel, names in imports.items():
            for name in names:
                pre = next((p for p in r.imports if name.startswith(p) or name + "." == p), None)
                if pre:
                    rows.add((lib, "import", rel, pre))
        for rel, kv in items.items():
            for k, v in kv:
                if any(k.startswith(p) or k + "." == p for p in r.properties):
                    rows.add((lib, "property", rel, k))
                elif lib == "sleuth" and k in ENDPOINT_KEYS and _endpoint_unfinished(v):
                    rows.add((lib, "property", rel, k))
                elif any(k == new and old in set((asis_keys or {}).get(lib, ()))
                         for new, old in RENAMED_VALUE_CHECKS.get(lib, ())):
                    rows.add((lib, "property", rel, k))       # 이름만 바뀐 키: 값의 뜻을 확인해야 한다
        for u in r.usage:
            for row in _usage_rows(lib, u, t, entries, coords, (asis_artifacts or {}).get(lib, ())):
                rows.add((row.library, row.kind, row.file, row.what))
    order = {k: i for i, k in enumerate(KINDS)}
    return [LibraryLeftover(library=a, kind=b, file=c, what=d)
            for a, b, c, d in sorted(rows, key=lambda x: (x[0], order.get(x[1], 9), x[2], x[3]))]


def declared_dependencies(view: Any, cfg: Any) -> Optional[set[str]]:
    """git이 추적하는 pom들이 ``<dependencies>``(프로필, 플러그인 의존성 포함)에 선언한 g:a 집합을 반환한다.
    ``${project.groupId}``는 그 pom의 groupId로 바꾼다. 끝까지 읽지 못하면 None이다. 예외를 던지지 않는다."""
    try:
        t = _tree(view, cfg, {})
        out: set[str] = set()
        for p in t.poms:
            out |= {ga for ga, where in pom_info(t.read(p) or "")[1] if where == "dependency"}
        return out
    except _Incomplete as e:
        log.warning("declared dependencies not read (%s)", e)
        return None
    except Exception as e:  # noqa: BLE001 - 읽지 못하면 아무것도 지우지 않는다
        log.warning("declared dependencies not read: %s: %s", type(e).__name__, e)
        return None


def leftover_l2(library: str, rows: Iterable[LibraryLeftover]) -> str:
    """완료 케이스의 L2 서명 ``eol|<라이브러리>|<종류와 규칙 id 정렬>``을 만든다. 설정 키와 파일 이름은 넣지 않는다."""
    parts = sorted({f"usage:{r.what}" if r.kind == "usage" else r.kind for r in actionable(rows)})
    return f"eol|{library}|{','.join(parts)}"
