"""생성한 애플리케이션 클래스가 가져오는 Spring XML 파일을 찾고, 최상위 요소마다 모델에 맡길지 정하는 모듈.
파일을 읽기만 하고 아무것도 쓰거나 부르지 않는다.

Contract: docs/INTERFACES.md "v2.1z-dv" part 2 (and the signatures paragraph of part 3).

Project files are untrusted input. Reuse of the XML wall of ``sbmig/fwupgrade/contextxml.py``: every path goes
through ``sbmig.fwconvert.port._safe`` (no link anywhere on the way, a regular file at the end, inside the root),
the bytes through ``read_xml_bytes`` (``O_NOFOLLOW``, at most the cap plus one byte read) and ``parse_xml`` (lxml with
entities, DTD loading and network off, then the linear byte scanner that gives every element and attribute its
offsets; nothing is re-serialised). On top of that a work budget is charged per element, attribute and file; when
it runs out the files not yet read are ``unreadable``. Nothing raises out of ``survey`` or ``signatures_for``.

Resolution: a location is followed only when it is ``classpath:<p>`` or ``classpath*:<p>`` without ``*``, ``?``,
``${`` or ``#{`` and ``<p>`` is a regular file under a resource root of the application class's own module
(``src/main/resources`` plus ``resource_roots(module)``, module-relative). ``classpath*:`` must match exactly one
root. An ``<import>`` without a prefix is relative to the importing file's classpath path (as Spring's
``createRelative`` does) and then resolved like ``classpath:``; a leading ``/`` or any other prefix is
``unresolved``. ``<import>`` elements inside a nested ``<beans>`` are not followed and count as unresolved.

Element rules, first that holds wins, in the order of the contract's table. One reading added (named in the report):
an element whose name another definition of any surveyed file uses as ``parent`` is ``parent-child`` too (moving a
parent into Java would change what the XML child merges with, without a compile error).
``name-defined-twice``: a name defined by two elements (a bean's id and names, an alias's ``alias``, a ``util:`` id,
the definitions inside a nested ``<beans>``) marks both, and an alias marks its target and the reverse.
Masking: each top-level element and each gap between them is masked alone; when the pieces joined differ from the
whole file masked, the file is ``not-checked-for-secrets``.
"""
from __future__ import annotations

import logging
import os
import posixpath
import re
import stat
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from sbmig.beanjava.appclass import read_locations, scanned_package, shape_of
from sbmig.beanjava.elements import ALIAS, SCHEDULER, SCHEDULING, is_public_class, name_counts, rule_form
from sbmig.beanjava.model import AppClass, Element, Importer, Survey, Target, XmlFile
from sbmig.fix.prompt_mask import WITHHELD, mask_file_text
from sbmig.fwconvert import owncarry as oc
from sbmig.fwconvert import port as fwport
from sbmig.fwupgrade import contextxml as cx
from sbmig.fwupgrade.modules import pom_source_dir

log = logging.getLogger("sbmig.beanjava")

UTIL_NS = "http://www.springframework.org/schema/util"
DEFAULT_MAX_FILES = 40
DEFAULT_MAX_XML_KB = 64
MAX_APP_BYTES = 1024 * 1024
MAX_JAVA_BYTES = 256 * 1024
MAX_SURVEY_FILES = 2000             # 한 실행에서 따라가는 XML 파일 수의 상한
WORK_BUDGET = 20_000_000            # 요소, 속성, 파일, 위치마다 깎는 작업량
RESOLVE_COST = 40                   # 위치 하나를 풀 때 깎는 작업량
MAX_FOLDER_ENTRIES = 20_000
MAX_PLACEHOLDER_CHARS = 2000
MAX_SIG_CLASSES = 30
MAX_UNRESOLVED_NAMES = 200          # 풀지 못한 위치 글자를 모으는 상한. 기록에 남길지는 단계가 정한다
MAX_LOCATION_CHARS = 300            # 위치 글자 하나를 모으는 길이 상한
MAX_SIG_LINES = 80
MAX_SIG_CHARS = 24_000

# 빈의 수명과 순서를 정하는 속성. 옮긴 Java가 이 값을 말하는지 검사한다
LIFECYCLE_ATTRS = ("scope", "lazy-init", "primary", "depends-on", "init-method", "destroy-method", "factory-method",
                   "factory-bean")
_ROOT_DEFAULTS = {"default-lazy-init": ("false", "default"), "default-autowire": ("no", "default"),
                  "default-merge": ("false", "default"), "default-init-method": (), "default-destroy-method": (),
                  "default-autowire-candidates": ()}
_REF_ATTRS = frozenset({"ref", "bean", "local", "parent", "depends-on"})
_SPLIT = re.compile(r"[,;\s]+")
_STEM_PART = re.compile(r"[A-Za-z0-9]+")
_PACKAGE = re.compile(r"\bpackage\s+([A-Za-z_$][\w$]*(?:\s*\.\s*[A-Za-z_$][\w$]*)*)\s*;")
_FQN = re.compile(r"(?:[A-Za-z_$][\w$]*\.)+[A-Za-z_$][\w$]*")


class _OverBudget(Exception):
    """조사의 작업량을 넘었을 때 내부에서 쓰는 예외."""


class _Budget:
    """조사가 쓸 수 있는 작업량을 세는 클래스. 비정상으로 큰 XML 때문에 조사가 끝나지 않는 일을 막는다."""

    def __init__(self, n: int) -> None:
        self.left = n

    def charge(self, k: int = 1) -> None:
        """작업량을 ``k``만큼 깎는다. 남은 양이 없으면 ``_OverBudget``을 던진다."""
        self.left -= k
        if self.left < 0:
            raise _OverBudget()


class _Rules:
    """``contextxml``의 읽기 함수에 크기 상한을 넘기는 작은 규칙 객체."""

    def __init__(self, kb: int) -> None:
        self.kb = kb

    def get(self, path: str, default: Any = None) -> Any:
        """``files.max_xml_kb``를 조회하면 이 조사의 크기 상한을, 다른 키면 ``default``를 반환한다."""
        return self.kb if path == "files.max_xml_kb" else default


def _limits(cfg: Any) -> tuple[int, int]:
    """설정에서 (LLM에 요청할 파일 수의 상한, XML 크기 상한 KB)를 읽는다. 값이 없거나 숫자가 아니면 기본값을 쓴다."""
    bj = getattr(cfg, "beanjava", cfg)
    try:
        files = max(1, int(getattr(bj, "max_files", DEFAULT_MAX_FILES)))
    except (TypeError, ValueError):
        files = DEFAULT_MAX_FILES
    try:
        kb = max(1, int(getattr(bj, "max_xml_kb", DEFAULT_MAX_XML_KB)))
    except (TypeError, ValueError):
        kb = DEFAULT_MAX_XML_KB
    return files, kb


def _is_file(root: Path, rel: str) -> bool:
    """프로젝트 안에 있는 일반 파일이면 True를 반환한다. 링크를 거치는 경로는 False다."""
    return fwport._safe(root, rel, exist=True) is not None


def _module_of(root: Path, rel: str) -> str:
    """이 파일이 속한 Maven 모듈의 폴더를 반환한다. 위로 올라가며 처음 만나는 ``pom.xml``의 폴더다.
    빈 문자열은 프로젝트 루트를 뜻한다. ``pom.xml``을 찾지 못했을 때도 루트로 본다."""
    d = posixpath.dirname(rel)
    while True:
        if _is_file(root, f"{d}/pom.xml" if d else "pom.xml"):
            return d
        if not d:
            return ""
        d = posixpath.dirname(d)


def _join(*parts: str) -> str:
    return "/".join(p.strip("/") for p in parts if p and p.strip("/"))


def _norm(p: str) -> str | None:
    """상대 경로의 ``.``과 ``..``을 정리해 반환한다.
    비었거나, 절대 경로거나, 역슬래시나 NUL 문자가 있거나, 기준 폴더 자신이거나 그 밖으로 나가면 None이다."""
    if not p or "\\" in p or "\x00" in p:
        return None
    n = posixpath.normpath(p)
    if n in (".", "") or n.startswith("../") or n == ".." or n.startswith("/"):
        return None
    return n


def _app_class(root: Path, rel: str) -> AppClass | None:
    """애플리케이션 클래스 하나를 읽어 패키지, 모듈, 가져오는 XML 위치를 담는다. 조사의 출발점이다.
    파일을 읽지 못하면 None이다. 그 클래스는 건너뛴다."""
    data = fwport._read(root, rel, MAX_APP_BYTES)
    if data is None:
        return None
    text = oc._decode_java(data)[0]
    locs, bad = read_locations(text)
    m = _PACKAGE.search(oc.strip_java(text))
    pkg = re.sub(r"\s+", "", m.group(1)) if m else ""
    scan = scanned_package(text, pkg)
    folder = _package_folder(rel, pkg, scan) if scan is not None else None
    # 설정 클래스를 스캔되는 곳에 둘 수 없으면 생성한 모양으로 보지 않는다. 아무것도 고치지 않는다
    return AppClass(path=rel, module=_module_of(root, rel), package=pkg, text=text,
                    shape=shape_of(text, locs) if folder is not None else "", locations=tuple(locs), unresolved=bad,
                    scan_package=scan or "", scan_folder=folder or "", placed=folder is not None)


def _package_folder(path: str, package: str, scan: str) -> str | None:
    """애플리케이션 클래스와 같은 소스 폴더 아래에서 ``scan`` 패키지의 폴더를 반환한다.
    스캔하는 패키지가 자기 패키지면 클래스가 있는 폴더다.
    클래스의 경로가 패키지 경로로 끝나지 않으면 소스 폴더를 알 수 없어 None이다."""
    folder = posixpath.dirname(path)
    if scan == package:
        return folder
    tail = package.replace(".", "/")
    if tail and folder != tail and not folder.endswith("/" + tail):
        return None
    return _join(folder[:len(folder) - len(tail)], scan.replace(".", "/"))


class _Walker:
    """애플리케이션 클래스에서 시작해 ``<import>``를 따라가며 XML 파일을 모으는 클래스.
    찾은 파일은 ``files``에, 읽은 XML 구조는 ``docs``에, 따라가지 못한 위치는 ``missed``에 쌓인다."""

    def __init__(self, root: Path, kb: int, resource_roots: Callable[[str], Sequence[str]] | None) -> None:
        self.root = Path(root)
        self.rules = _Rules(kb)
        self.resource_roots = resource_roots
        self.budget = _Budget(WORK_BUDGET)
        self.files: dict[str, XmlFile] = {}
        self.docs: dict[str, Any] = {}
        self.cp: dict[str, str] = {}              # 파일의 classpath 경로
        self.apps_of: dict[str, set[str]] = {}
        self.order: list[str] = []
        self.out_of_budget = False
        self.resolved: dict[tuple[str, str | None, str], tuple[str, str] | None] = {}
        self.missed: list[str] = []               # 풀지 못한 위치 글자. 쓰인 그대로, 한 번씩
        self.missed_n: dict[str, int] = {}        # 남긴 위치 글자마다 풀지 못한 횟수

    def roots_of(self, module: str) -> list[str]:
        """``classpath:`` 위치의 파일을 찾아볼 리소스 폴더를 프로젝트 기준 경로로 반환한다.
        ``src/main/resources``가 맨 앞이고, 호출하는 쪽이 모듈의 다른 리소스 폴더를 알려 주면 그 뒤에 붙인다."""
        roots = [_join(module, "src/main/resources")]
        if self.resource_roots is not None:
            try:
                extra = list(self.resource_roots(module) or ())[:50]
            except Exception:  # noqa: BLE001 - 호출하는 쪽의 함수가 실패하면 기본 폴더만 쓴다
                extra = []
            for r in extra:
                n = _norm(str(r).replace("\\", "/").strip("/"))
                if n:
                    roots.append(_join(module, n))
        return list(dict.fromkeys(roots))

    def miss(self, loc: str) -> None:
        """풀지 못한 위치 글자를 한 번만, 상한까지 남긴다. 빈 글자는 남기지 않는다."""
        loc = (loc or "").strip()[:MAX_LOCATION_CHARS]
        if loc and loc not in self.missed_n and len(self.missed) < MAX_UNRESOLVED_NAMES:
            self.missed.append(loc)
            self.missed_n[loc] = 0
        if loc in self.missed_n:
            self.missed_n[loc] += 1

    def resolve(self, loc: str, module: str, base_cp: str | None) -> tuple[str, str] | None:
        """위치를 (파일 경로, classpath 경로)로 바꾼다. 따라가지 않는 위치면 None이다.
        결과는 (모듈, 가져오는 파일의 폴더, 위치)마다 한 번만 구하고, 부를 때마다 작업량을 깎는다."""
        try:
            self.budget.charge(RESOLVE_COST)
        except _OverBudget:
            # 작업량이 다 떨어지면 더 따라가지 않는다. 풀지 못한 위치로 센다
            self.out_of_budget = True
            return None
        key = (module, posixpath.dirname(base_cp) if base_cp is not None else None, loc)
        if key not in self.resolved:
            self.resolved[key] = self._resolve(loc, module, base_cp)
        return self.resolved[key]

    def _resolve(self, loc: str, module: str, base_cp: str | None) -> tuple[str, str] | None:
        """Spring이 읽는 규칙대로 위치 하나가 모듈의 어느 파일인지 찾아 (파일 경로, classpath 경로)를 반환한다.
        ``classpath:``와 ``classpath*:``만 따라간다. 접두어가 없으면 가져오는 XML의 폴더를 기준으로 본다.
        다른 접두어나 와일드카드나 플레이스홀더가 있거나, 쓸 수 없는 경로거나, 파일이 없으면 None이다.
        ``classpath*:``에 맞는 파일이 둘 이상일 때도 None이다.
        그런 위치는 풀지 못한 위치로 세고 따라가지 않는다."""
        loc = (loc or "").strip()
        star = False
        if loc.startswith("classpath*:"):
            p, star = loc[len("classpath*:"):], True
        elif loc.startswith("classpath:"):
            p = loc[len("classpath:"):]
        elif base_cp is not None and ":" not in loc and not loc.startswith("/"):
            p = posixpath.join(posixpath.dirname(base_cp), loc)
        else:
            return None
        if any(t in p for t in ("*", "?", "${", "#{")):
            return None
        cp = _norm(p.lstrip("/"))
        if cp is None:
            return None
        hits = [_join(r, cp) for r in self.roots_of(module) if _is_file(self.root, _join(r, cp))]
        if not hits or (star and len(hits) > 1):
            return None
        return hits[0], cp

    def visit(self, app: AppClass, rel: str, cp: str, importer: Importer, counts: list[int]) -> None:
        """XML 파일 하나와 그 파일이 ``<import>``로 가져오는 파일을 모두 읽어 ``files``에 모은다.
        이미 읽은 파일이면 가져오는 곳만 더 기록한다. 파일을 지울 때 가져오는 곳을 모두 고쳐야 하기 때문이다.
        따라가지 못한 ``<import>``는 ``counts[0]``에 센다. 하나라도 있으면 이 애플리케이션의 XML은 지우지 않는다."""
        todo: list[tuple[str, str, Importer]] = [(rel, cp, importer)]
        while todo:
            # 스택으로 훑는다. Spring처럼 문서 순서대로 깊이 먼저 따라간다
            path, cpath, imp = todo.pop()
            f = self.files.get(path)
            if f is not None:
                f.importers.append(imp)
                self.apps_of.setdefault(path, set()).add(app.path)
                continue
            if len(self.files) >= MAX_SURVEY_FILES:
                counts[0] += 1
                continue
            f = self.load(path, app)
            f.importers.append(imp)
            self.files[path] = f
            self.order.append(path)
            self.cp[path] = cpath
            self.apps_of.setdefault(path, set()).add(app.path)
            doc = self.docs.get(path)
            if doc is None:
                continue
            children: list[tuple[str, str, Importer]] = []
            for el in doc.root.children:
                if el.ns == doc.root.ns and el.local == "beans":
                    counts[0] += sum(1 for d in _walk(el, self.budget) if d.ns == doc.root.ns and d.local == "import")
                if not (el.ns == doc.root.ns and el.local == "import"):
                    continue
                a = el.attr("resource")
                loc = a.value if a is not None and a.plain else ""
                hit = self.resolve(loc, app.module, cpath) if loc else None
                ximp = Importer(kind="xml", path=path, location=loc, editable=True, start=el.start, end=el.end,
                                target=hit[0] if hit else "")
                f.imports.append(ximp)
                if hit is None:
                    counts[0] += 1
                    self.miss(loc)
                    continue
                children.append((hit[0], hit[1], ximp))
            todo.extend(reversed(children))

    def load(self, path: str, app: AppClass) -> XmlFile:
        """XML 파일 하나를 읽어 원래 바이트와 구조를 담는다. 예외를 던지지 않고 항상 ``XmlFile``을 반환한다.
        읽지 못했거나 Spring 빈 XML이 아니면 ``why``에 이유가 들어간다. 그런 파일은 LLM에 보내지 않는다."""
        f = XmlFile(path=path, app=app.path, module=app.module)
        if self.out_of_budget:
            f.why = "unreadable"
            return f
        try:
            self.budget.charge(1000)
            p = fwport._safe(self.root, path, exist=True)
            if p is None:
                f.why = "unreadable"
                return f
            data, problem = cx.read_xml_bytes(p, self.rules)
            if data is None:
                f.why = "too-large" if problem == "too-large" else "unreadable"
                return f
            f.data = data
            self.budget.charge(len(data) // 16)
            doc, problem = cx.parse_xml(data, self.rules)
            if doc is None:
                f.why = "too-large" if problem == "too-large" else "unreadable"
                return f
            if not cx.beans_root(doc):
                f.why = "unreadable"
                return f
            self.budget.charge(len(doc.elements))
            f.encoding = doc.encoding
            self.docs[path] = doc
        except _OverBudget:
            self.out_of_budget = True
            f.why = "unreadable"
        except Exception as e:  # noqa: BLE001 - 읽지 못한 파일은 이유가 있는 행이다
            log.debug("beanjava survey: %s not read (%s)", path, type(e).__name__)
            f.why = "unreadable"
        return f


def _walk(el: Any, budget: _Budget):
    """요소와 그 아래 요소를 문서 순서대로 낸다. 재귀 없이 훑는다."""
    stack = [el]
    while stack:
        cur = stack.pop()
        budget.charge(1 + len(cur.attrs))
        yield cur
        stack.extend(reversed(cur.children))


def _names_of(el: Any, beans_ns: str) -> tuple[tuple[str, ...], str]:
    """요소가 정의하는 빈 이름들과, 별칭이면 그 별칭이 가리키는 이름을 반환한다.
    ``<bean>``, ``<alias>``, ``util:`` 요소만 이름을 정의한다. 이름이 없는 요소는 옮기지 않고 XML에 남긴다.
    별칭이 아니면 두 번째 값은 빈 문자열이다."""
    if el.ns == beans_ns and el.local == "bean":
        bid = el.get("id").strip()
        names = [bid] if bid else []
        names += [n for n in cx.split_names(el.get("name")) if n not in names]
        return tuple(names), ""
    if el.ns == beans_ns and el.local == "alias":
        alias, target = el.get("alias").strip(), el.get("name").strip()
        return ((alias,) if alias and target else ()), target
    if el.ns == UTIL_NS:
        uid = el.get("id").strip()
        return ((uid,) if uid else ()), ""
    return (), ""


def _placeholders(data: bytes, start: int, end: int, enc: str) -> tuple[str, ...]:
    """요소 안의 ``${…}``와 ``#{…}`` 글을 찾아 반환한다. 주석은 뺀다. 괄호는 짝을 맞춘다."""
    text, _plain = cx._expand_entities(cx._strip_comments(data[start:end]).decode(enc or "utf-8", "replace"))
    out: list[str] = []
    i, n = 0, len(text)
    while True:
        a, b = text.find("${", i), text.find("#{", i)
        cands = [x for x in (a, b) if x >= 0]
        if not cands:
            break
        s = min(cands)
        depth, j = 0, s + 1
        stop = min(n, s + MAX_PLACEHOLDER_CHARS)
        while j < stop:
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if j >= stop:
            i = s + 2
            continue
        out.append(text[s:j + 1])
        i = j + 1
    return tuple(dict.fromkeys(out))


def _reason(el: Any, doc: Any, budget: _Budget, parent_refs: set[str]) -> str:
    """요소가 규칙으로 남는 이유를 반환한다. 맡길 수 있으면 빈 문자열이다. 이름과 가리기는 따로 본다."""
    root_ns = doc.root.ns
    beans = el.ns == root_ns
    if el.ns == root_ns and el.local == "beans":
        return "nested-beans"
    if not (beans and el.local in ("bean", "alias")) and el.ns != UTIL_NS:
        return "namespace-element"
    names, _target = _names_of(el, root_ns)
    if not names:
        return "no-name"
    if el.local == "bean" and el.ns == root_ns:
        if el.get("abstract").strip() == "true" or el.attr("parent") is not None:
            return "parent-child"
        if any(n in parent_refs for n in names):
            return "parent-child"
    nodes = list(_walk(el, budget))
    for node in nodes:
        for a in node.attrs:
            if a.qname.startswith("xmlns"):
                continue
            if any(t.startswith("&") for t in _SPLIT.split(a.value.strip()) if t):
                return "factory-reference"
        if node.ns == root_ns and node.local == "value":
            text, _ok = cx.element_text(doc, node)
            if text.strip().startswith("&"):
                return "factory-reference"
    for node in nodes:
        if node is not el and node.ns not in (root_ns, UTIL_NS):
            return "namespace-inside"
        for a in node.attrs:
            if a.qname.startswith("xmlns") or not a.prefix:
                continue
            if a.ns not in (cx.P_NS, cx.C_NS):
                return "namespace-inside"
    for node in nodes:
        if node.ns == root_ns and node.local in ("lookup-method", "replaced-method"):
            return "method-injection"
    for node in nodes:
        a = node.attr("autowire")
        if a is not None and a.value.strip() not in ("", "no", "default"):
            return "autowire"
    return ""


def _root_defaults(doc: Any) -> bool:
    """``<beans>``에 파일 전체 빈에 적용되는 설정이 있으면 True를 반환한다. ``default-lazy-init``, ``profile`` 같은 속성이다.
    빈을 하나씩 Java로 옮기면 이 설정이 사라진다. 그래서 True인 파일은 LLM에 보내지 않는다.
    값이 Spring 기본값과 같으면 없는 것으로 본다."""
    for a in doc.root.attrs:
        if a.prefix:
            continue
        if a.local == "profile":
            return True
        if a.local in _ROOT_DEFAULTS:
            ok = _ROOT_DEFAULTS[a.local]
            v = a.value.strip()
            if v and v not in ok:
                return True
    return False


_COMMENT = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>", re.S)


def empty_comments(text: str) -> str:
    """XML 글의 주석을 빈 주석으로 바꿔 반환한다. CDATA 안의 글은 주석이 아니다."""
    if "<!--" not in text:
        return text
    return _COMMENT.sub(lambda m: m.group(0) if m.group(0).startswith("<![") else "<!---->", text)


def _mask_pieces(path: str, data: bytes, enc: str, tops: list[Any]) -> tuple[str, set[int], bool]:
    """주석을 비운 파일 전체를 가린 글, 가린 값이 있는 최상위 요소의 시작 위치, 조각별 결과가 전체와 같은지를 반환한다.
    모델에는 주석 글을 보내지 않는다. 자르는 구간은 원래 바이트로 계산하므로 바뀌지 않는다."""
    whole = empty_comments(data.decode(enc, "replace"))
    masked = mask_file_text(path, whole)
    if masked == WITHHELD:
        return masked, set(), False
    if masked == whole:
        return masked, set(), True
    pieces: list[str] = []
    changed: set[int] = set()
    pos = 0
    for el in tops:
        gap = empty_comments(data[pos:el.start].decode(enc, "replace"))
        mg = mask_file_text(path, gap)
        piece = empty_comments(data[el.start:el.end].decode(enc, "replace"))
        mp = mask_file_text(path, piece)
        if WITHHELD in (mg, mp):
            return masked, changed, False
        pieces += [mg, mp]
        if mp != piece:
            changed.add(el.start)
        pos = el.end
    tail = empty_comments(data[pos:].decode(enc, "replace"))
    mt = mask_file_text(path, tail)
    if mt == WITHHELD:
        return masked, changed, False
    pieces.append(mt)
    return masked, changed, "".join(pieces) == masked


def _camel(stem: str) -> str:
    """XML 파일 이름으로 Java 설정 클래스 이름을 만든다. ``context-datasource``는 ``ContextDatasourceBeanConfig``가 된다."""
    parts = _STEM_PART.findall(stem)
    name = "".join(p[:1].upper() + p[1:] for p in parts)
    if not name or name[0].isdigit():
        name = "Xml" + name
    return name + "BeanConfig"


def decapitalize(name: str) -> str:
    """Spring이 클래스 이름으로 정하는 빈 이름을 반환한다. 첫 문자를 소문자로 바꾼다.
    앞의 두 문자가 모두 대문자면 그대로 둔다. 새 설정 클래스의 이름이 기존 빈 이름과 겹치는지 볼 때 쓴다."""
    if len(name) > 1 and name[0].isupper() and name[1].isupper():
        return name
    return name[:1].lower() + name[1:]


def _folder_names(root: Path, folder: str) -> frozenset[str]:
    """폴더에 이미 있는 파일 이름을 소문자로 반환한다. 새 Java 파일이 기존 파일을 덮어쓰지 않게 이름을 고를 때 쓴다.
    폴더를 열지 못하거나 경로에 링크가 있으면 빈 집합이다. 그때는 겹치는 이름이 없는 것으로 본다."""
    out: set[str] = set()
    try:
        real = Path(root)
        for part in (folder.split("/") if folder else []):
            real = real / part
            if not stat.S_ISDIR(os.lstat(real).st_mode):
                return frozenset()
        with os.scandir(real) as it:
            for i, e in enumerate(it):
                if i >= MAX_FOLDER_ENTRIES:
                    break
                out.add(e.name.lower())
    except OSError:
        return frozenset(out)
    return frozenset(out)


def survey(root: Path, app_classes: Sequence[str], *, cfg: Any,
           resource_roots: Callable[[str], Sequence[str]] | None = None,
           pinned: Mapping[str, Collection[str]] | None = None) -> Survey:
    """애플리케이션 클래스들이 가져오는 XML 파일을 모으고 요소마다 맡길지 정한 결과를 반환한다. 예외를 던지지 않는다.
    읽지 못한 파일은 이유가 있는 행이다. ``pinned``에 이름이 있는 요소는 ``kept-by-run``으로 남는다.

    ``pinned``: XML path as the survey writes it (project-relative) to bean names an earlier step of the run said it
    kept in the XML. An element is pinned when one of its names (id, each part of ``name``, the id of any other
    element) is in its file's set, or when an ``<alias>`` (in any surveyed file) whose ``alias`` is in the alias's
    file's set points at it; an ``<alias>`` that points at a pinned name is pinned too. ``kept-by-run`` comes before
    every other stay reason."""
    try:
        return _survey(Path(root), list(app_classes or ()), cfg, resource_roots, _pin_sets(pinned))
    except Exception as e:  # noqa: BLE001
        log.debug("beanjava survey failed (%s)", type(e).__name__)
        return Survey()


def _pin_sets(pinned: Any) -> dict[str, frozenset[str]]:
    """``pinned``를 경로마다 이름 집합으로 바꿔 반환한다. 모양이 틀린 항목은 버린다."""
    out: dict[str, frozenset[str]] = {}
    if not isinstance(pinned, Mapping):
        return out
    for path, names in pinned.items():
        if not isinstance(path, str) or isinstance(names, (str, bytes)):
            continue
        try:
            got = frozenset(n.strip() for n in names if isinstance(n, str) and n.strip())
        except TypeError:
            continue
        if got:
            out[path.replace("\\", "/")] = got
    return out


def _survey(root: Path, app_classes: list[str], cfg: Any,
            resource_roots: Callable[[str], Sequence[str]] | None,
            pins: dict[str, frozenset[str]] | None = None) -> Survey:
    """조사를 순서대로 실행한다. 파일마다 옮길 수 있는지는 가져오는 XML을 모두 읽은 뒤에 정한다.
    1. 애플리케이션 클래스마다 가져오는 XML을 따라가며 모은다. 읽지 못한 클래스는 건너뛴다
    2. 최상위 요소마다 LLM에 맡길지, XML에 남길지 정한다
    3. 파일마다 LLM에 보낼지와 새 클래스 이름을 정하고, 그 폴더에 이미 있는 파일 이름을 모은다"""
    max_files, kb = _limits(cfg)
    w = _Walker(root, kb, resource_roots)
    apps: dict[str, AppClass] = {}
    unresolved = 0
    for rel in app_classes:
        rel = str(rel).replace("\\", "/")
        if rel in apps or fwport._clean(rel) is None:
            continue
        app = _app_class(root, rel)
        if app is None:
            continue
        counts = [app.unresolved]
        for loc in app.locations:
            hit = w.resolve(loc, app.module, None)
            if hit is None:
                counts[0] += 1
                w.miss(loc)
                continue
            imp = Importer(kind="app", path=rel, location=loc, editable=bool(app.shape))
            w.visit(app, hit[0], hit[1], imp, counts)
        app = replace(app, unresolved=counts[0])
        apps[rel] = app
        unresolved += counts[0]
    files = [w.files[p] for p in w.order]
    # 요소를 읽는 일은 따로 센다. 찾는 동안 작업량이 떨어져도 이미 읽은 파일은 그대로 판단한다
    w.budget = _Budget(WORK_BUDGET)
    _classify(w, files, pins or {})
    names: set[str] = set()
    for f in files:
        for e in f.elements:
            names.update(e.names)
    _decide(w, files, apps, max_files, names)
    taken: dict[str, frozenset[str]] = {}
    for f in files:
        folder = f.target.folder
        if folder and folder not in taken:
            taken[folder] = _folder_names(root, folder)
    return Survey(files=files, unresolved=unresolved, apps=apps, names=frozenset(names), taken=taken,
                  unresolved_locations=list(w.missed), unresolved_times=dict(w.missed_n))


def _classify(w: _Walker, files: list[XmlFile], pins: dict[str, frozenset[str]]) -> None:
    """모든 파일의 최상위 요소를 읽어 LLM에 맡길지, 어떤 이유로 XML에 남길지 정하고 ``f.elements``를 채운다.
    이름은 다른 파일에서도 쓰이므로 모든 파일의 이름을 먼저 모은 뒤에 정한다.
    같은 이름이 두 번 정의됐거나 별칭의 대상이 XML에 남으면 함께 남긴다.
    LLM에 보낼 글도 여기서 비밀 값을 가려 ``f.masked``에 둔다. 제대로 가렸는지 확인하지 못한 파일은 보내지 않는다."""
    parent_refs: set[str] = set()
    pinned_targets: set[str] = set()           # 고정된 별칭이 가리키는 이름
    defs: dict[str, list[tuple[str, int]]] = {}
    for f in files:
        doc = w.docs.get(f.path)
        if doc is None:
            continue
        try:
            for el in doc.elements:
                w.budget.charge(1)
                a = el.attr("parent") if el.local == "bean" and el.ns == doc.root.ns else None
                if a is not None and a.value.strip():
                    parent_refs.add(a.value.strip())
            for el in doc.root.children:
                if el.ns == doc.root.ns and el.local == "beans":
                    for d in _walk(el, w.budget):
                        if d is el or d.parent is None or d.parent.local != "beans":
                            continue
                        for n in _names_of(d, doc.root.ns)[0]:
                            defs.setdefault(n, []).append((f.path, el.start))
                    continue
                names, target = _names_of(el, doc.root.ns)
                for n in names:
                    defs.setdefault(n, []).append((f.path, el.start))
                if target and any(n in pins.get(f.path, ()) for n in names):
                    pinned_targets.add(target)
        except _OverBudget:
            w.out_of_budget = True
            f.why = "unreadable"
            w.docs.pop(f.path, None)
    dup = {n for n, owners in defs.items() if len(set(owners)) > 1}
    for f in files:
        doc = w.docs.get(f.path)
        if doc is None:
            continue
        try:
            tops = list(doc.root.children)
            listed: list[tuple[Any, tuple[str, ...], str, str]] = []
            for el in tops:
                if el.ns == doc.root.ns and el.local in ("import", "description"):
                    continue
                names, target = _names_of(el, doc.root.ns)
                own = names or ((el.get("id").strip(),) if el.get("id").strip() else ())
                pin = pins.get(f.path, frozenset())
                if any(n in pin or n in pinned_targets for n in own) or (target and target in pin | pinned_targets):
                    why = "kept-by-run"
                else:
                    why = _reason(el, doc, w.budget, parent_refs)
                listed.append((el, names, target, why))
            # 맡길 요소가 하나도 없으면 가린 글이 쓰일 일이 없다. 가리는 일을 건너뛴다
            changed: set[int] = set()
            if any(not why for _el, _n, _t, why in listed):
                masked, changed, agree = _mask_pieces(f.path, f.data, doc.encoding, tops)
                f.masked = masked if agree else ""
                if not agree:
                    f.why = "not-checked-for-secrets"
            for idx, (el, names, target, why) in enumerate(listed, start=1):
                if not why and el.start in changed:
                    why = "masked-value"
                classes = tuple(dict.fromkeys(
                    d.get("class").strip() for d in _walk(el, w.budget) if d.attr("class") is not None
                    and d.get("class").strip()))
                ph = _placeholders(f.data, el.start, el.end, doc.encoding) if not why else ()
                attrs = tuple((a, el.get(a).strip()) for a in LIFECYCLE_ATTRS if el.attr(a) is not None)
                fms = tuple(dict.fromkeys(
                    (d.get("factory-bean").strip(), d.get("class").strip(), d.get("factory-method").strip())
                    for d in _walk(el, w.budget) if d.get("factory-method").strip()))
                f.elements.append(Element(index=idx, tag=el.qname, names=names, offered=not why, stay_why=why,
                                          start=el.start, end=el.end, cls=el.get("class").strip(),
                                          placeholders=ph, target=target, classes=classes, attrs=attrs,
                                          factory_methods=fms))
        except _OverBudget:
            w.out_of_budget = True
            f.why = "unreadable"
            f.elements = []
    # 같은 이름을 두 요소가 정의하면 둘 다 남는다. 별칭과 그 대상도 함께 남는다
    marked = {(f.path, e.start) for f in files for e in f.elements if any(n in dup for n in e.names)}
    by_name = {n: (f.path, e.start) for f in files for e in f.elements for n in e.names if n not in dup}
    changed_any = True
    while changed_any:
        changed_any = False
        for f in files:
            for e in f.elements:
                key = (f.path, e.start)
                if e.target:
                    tgt = by_name.get(e.target)
                    if tgt is not None and (key in marked) != (tgt in marked):
                        marked.update((key, tgt))
                        changed_any = True
                    elif e.target in dup and key not in marked:
                        marked.add(key)
                        changed_any = True
    for f in files:
        f.elements = [e if not (e.offered and (f.path, e.start) in marked) else
                      replace(e, offered=False, stay_why="name-defined-twice", placeholders=())
                      for e in f.elements]
    # 별칭은 대상이 같은 파일에서 맡기는 요소일 때만 맡긴다. Java에는 다른 곳의 빈에 붙이는 별칭이 없다
    for f in files:
        targets = {n for e in f.elements if e.offered and not e.target for n in e.names}
        f.elements = [replace(e, offered=False, stay_why="alias-target-stays", placeholders=())
                      if e.offered and e.target and e.target not in targets else e for e in f.elements]


def _decide(w: _Walker, files: list[XmlFile], apps: dict[str, AppClass], max_files: int, names: set[str]) -> None:
    """파일마다 LLM에 보낼지를 정한다. 보내지 않는 파일은 ``why``에 이유를 남긴다.
    애플리케이션 둘이 함께 쓰는 파일, 맡길 요소가 없는 파일, 상한(``max_files``)을 넘은 파일은 보내지 않는다.
    보낼 파일에는 새로 만들 Java 클래스의 이름과 경로를 정해 둔다.
    빈을 모두 옮겼을 때 XML 파일을 지워도 되는지(``deletable``)도 여기서 정한다.
    LLM 없이 규칙으로 옮길 요소도 여기서 표시한다. LLM에 보내지 않는 파일은 맡길 요소가 없는 파일만 해당한다."""
    asked = 0
    classes: dict[tuple[str, str], bool] = {}
    used: dict[str, set[str]] = {}
    factories: dict[tuple[str, str], tuple[bool, bool]] = {}
    counted: dict[str, Counter[str]] = {}       # 애플리케이션마다 가져오는 모든 XML에서 이름을 정의한 횟수
    for f in files:
        doc = w.docs.get(f.path)
        for a in w.apps_of.get(f.path, ()) if doc is not None else ():
            counted.setdefault(a, Counter()).update(name_counts(doc))
    for f in files:
        doc = w.docs.get(f.path)
        app = apps.get(f.app)
        if not f.why:
            if len(w.apps_of.get(f.path, ())) > 1:
                f.why = "shared"
            elif doc is not None and _root_defaults(doc):
                f.why = "root-defaults"
            elif not f.offered or (app is not None and not app.placed):
                f.why = "nothing-offered"
            elif asked >= max_files:
                f.why = "over-limit"
            else:
                asked += 1
        f.deletable = bool(app is not None and app.unresolved == 0 and f.importers
                           and all(i.editable for i in f.importers))
        if app is None or not app.placed or f.why not in ("", "nothing-offered"):
            continue
        _mark_rules(w, f, doc, classes, counted.get(f.app, Counter()))
        if f.why and not f.by_rule:
            continue
        f.target = _target(w.root, app, f.path, names, used)
        if any(e.rule.kind == ALIAS for e in f.by_rule):
            f.aliases_class = _free_name(f.target.class_name + "Aliases", used[app.scan_folder])
        if any(e.rule.kind in SCHEDULING for e in f.by_rule):
            f.scheduling_class = _free_name(f.target.class_name + "Scheduling", used[app.scan_folder],
                                            lambda x: decapitalize(x) in names)
        if f.why:
            continue
        f.elements = [_with_factory(w.root, f.module, e, factories) if e.offered else e for e in f.elements]


def _mark_rules(w: _Walker, f: XmlFile, doc: Any, classes: dict[tuple[str, str], bool],
                counted: Mapping[str, int]) -> None:
    """파일에서 규칙으로 옮길 수 있는 요소에 그 Java 형태를 붙인다. 나머지 요소는 그대로 둔다.
    ``counted``는 같은 애플리케이션의 XML 전체에서 이름마다 정의한 횟수다. 두 번 이상 정의한 스케줄러는 옮기지 않는다.
    옮기는 스케줄러는 XML에 남지 않으므로, 그 스케줄러를 가리키는 별칭도 옮길 수 있다."""
    if doc is None or not any(e.stay_why in ("namespace-element", "alias-target-stays") for e in f.elements):
        return
    source = module_source(w.root, f.module)

    def is_class(name: str) -> bool:
        key = (f.module, name)
        if key not in classes:
            data = fwport._read(w.root, _join(source, name.split("$", 1)[0].replace(".", "/") + ".java"),
                                MAX_JAVA_BYTES) if source else None
            classes[key] = data is not None and is_public_class(oc._decode_java(data)[0], name)
        return classes[key]

    defined = set(name_counts(doc))
    twice = {n for n, k in counted.items() if k > 1}
    tops = {el.start: el for el in doc.root.children}

    def mark(e: Element) -> Element:
        if e.offered or e.start not in tops:
            return e
        return replace(e, rule=rule_form(tops[e.start], beans_ns=doc.root.ns, stay_why=e.stay_why, defined=defined,
                                         is_class=is_class, twice=twice))

    f.elements = [mark(e) if e.stay_why == "namespace-element" else e for e in f.elements]
    defined -= {e.rule.scheduler for e in f.by_rule if e.rule.kind == SCHEDULER}
    f.elements = [mark(e) if e.stay_why == "alias-target-stays" else e for e in f.elements]


_FACTORY_TYPES = frozenset({"FactoryBean", "SmartFactoryBean", "AbstractFactoryBean"})
_CLOSEABLE_TYPES = frozenset({"AutoCloseable", "Closeable"})


def class_header(code: str, simple: str) -> tuple[str, list[str]] | None:
    """주석과 문자열을 지운 코드에서 타입 선언의 (extends 이름, implements 목록)을 반환한다. 없으면 None이다.
    타입 인수는 지우고 소스에 쓰인 이름 그대로 둔다."""
    m = re.search(r"(?<![\w$.@])(?:class|interface|enum|record)\s+" + re.escape(simple) + r"\b", code)
    if m is None:
        return None
    brace = code.find("{", m.end(), m.end() + 4000)
    head = fwport._outside_parens(code[m.end():brace if brace >= 0 else m.end() + 4000], "<", ">")
    ext = re.search(r"\bextends\s+([\w$.]+(?:\s*,\s*[\w$.]+)*)", head)
    imp = re.search(r"\bimplements\s+([\w$.\s,]+)", head)
    extends = re.sub(r"\s+", "", ext.group(1)) if ext else ""
    implements = [x.strip() for x in (imp.group(1).split(",") if imp else []) if x.strip()]
    return extends, implements


def _with_factory(root: Path, module: str, e: Element, memo: dict[tuple[str, str], tuple[bool, bool]]) -> Element:
    """요소의 클래스가 FactoryBean인지, AutoCloseable이나 Closeable을 직접 구현하는지 소스로 정할 수 있으면 표시한다.
    클래스마다 한 번만 읽는다."""
    cls = e.cls
    if not _FQN.fullmatch(cls or ""):
        return e
    if (module, cls) not in memo:
        memo[(module, cls)] = _class_flags(root, module_source(root, module), cls)
    factory, closeable = memo[(module, cls)]
    return replace(e, factory=factory, closeable=closeable) if factory or closeable else e


def module_source(root: Path, module: str) -> str:
    """모듈의 pom이 정한 main 소스 폴더를 프로젝트 기준 경로로 반환한다. 모듈 밖으로 나가는 값이면 빈 문자열이다.
    규칙은 ``sbmig.fwupgrade.modules.pom_source_dir`` 하나다."""
    try:
        sd = pom_source_dir(Path(root), _join(module, "pom.xml"))
    except Exception as e:  # noqa: BLE001 - pom을 읽지 못하면 그 모듈의 클래스는 찾지 못한 것으로 본다
        log.debug("beanjava: source folder of %r not read (%s)", module[:200], type(e).__name__)
        return ""
    return _norm(_join(module, sd)) or ""


def _class_flags(root: Path, src: str, cls: str) -> tuple[bool, bool]:
    """빈 클래스의 소스 선언을 읽어 (FactoryBean인지, 닫을 수 있는 클래스인지)를 반환한다. 답을 검사할 때 쓴다.
    소스를 찾지 못했거나 중첩 클래스면 둘 다 False다.
    다만 Spring의 ``…FactoryBean`` 클래스는 소스가 없어도 이름만으로 FactoryBean으로 본다.
    직접 상속하거나 구현한 것만 본다. 상위 클래스까지 따라가지 않는다."""
    simple = cls.rsplit(".", 1)[-1].rsplit("$", 1)[-1]
    factory = cls.startswith("org.springframework.") and simple.endswith("FactoryBean")
    closeable = False
    if "$" not in cls and src:
        data = fwport._read(root, _join(src, cls.replace(".", "/") + ".java"), MAX_JAVA_BYTES)
        if data is not None:
            head = class_header(oc.strip_java(oc._decode_java(data)[0]), simple)
            if head is not None:
                names = {n.rsplit(".", 1)[-1] for n in [*head[0].split(","), *head[1]] if n}
                factory = factory or bool(names & _FACTORY_TYPES)
                closeable = bool({n.rsplit(".", 1)[-1] for n in head[1]} & _CLOSEABLE_TYPES)
    return factory, closeable


def _free_name(base: str, seen: set[str], taken: Callable[[str], bool] = lambda _n: False) -> str:
    """폴더에 없는 클래스 이름을 정해 ``seen``에 넣고 반환한다. 이미 있으면 뒤에 번호를 붙인다."""
    n = 1
    while True:
        name = base if n == 1 else f"{base}{n}"
        if f"{name.lower()}.java" not in seen and not taken(name):
            seen.add(f"{name.lower()}.java")
            return name
        n += 1


def _target(root: Path, app: AppClass, xml_path: str, names: set[str], used: dict[str, set[str]]) -> Target:
    """XML 파일의 빈을 옮겨 담을 Java 설정 클래스의 이름과 경로를 정한다. 애플리케이션 클래스가 스캔하는 패키지에 둔다.
    폴더에 같은 이름의 파일이 있거나 기존 빈 이름과 겹치면 뒤에 번호를 붙인다.
    정한 이름은 ``used``에 넣는다. 다음 XML 파일이 같은 이름을 쓰지 않게 한다."""
    folder = app.scan_folder
    seen = used.setdefault(folder, set(_folder_names(root, folder)))
    stem = posixpath.basename(xml_path)
    stem = stem[:-4] if stem.lower().endswith(".xml") else stem
    name = _free_name(_camel(stem), seen, lambda x: decapitalize(x) in names)
    return Target(package=app.scan_package, class_name=name, java_path=_join(folder, f"{name}.java"))


# ---- 프로젝트 클래스의 시그니처 -------------------------------------------------------------


def signatures_for(root: Path, file: XmlFile, *, source_dirs: Sequence[str]) -> str:
    """맡기는 요소가 쓰는 프로젝트 클래스마다 패키지, import 줄, public 생성자와 setter 시그니처를 모아 반환한다.
    LLM이 없는 생성자나 setter를 지어내지 않도록 요청에 붙이는 글이다.
    소스를 찾지 못한 클래스는 빼고, 상한을 넘으면 자른다. 보여 줄 프로젝트 클래스가 없으면 빈 문자열이다.
    예외를 던지지 않는다. 읽다가 실패해도 빈 문자열이다."""
    try:
        return _signatures(Path(root), file, source_dirs)
    except Exception as e:  # noqa: BLE001
        log.debug("beanjava signatures failed (%s)", type(e).__name__)
        return ""


def _signatures(root: Path, file: XmlFile, source_dirs: Sequence[str]) -> str:
    """요소에 쓰인 클래스의 소스를 ``source_dirs``에서 찾아 클래스마다 시그니처 블록을 만든다.
    ``source_dirs``가 비어 있으면 모듈의 pom이 정한 소스 폴더를 쓴다.
    팩토리 메서드가 있으면 그 시그니처도 넣는다. 팩토리 메서드가 만드는 타입이 프로젝트 클래스면 그 클래스도 이어서 본다."""
    dirs = [d for d in (_norm(str(s).replace("\\", "/").strip("/")) for s in (source_dirs or ())) if d]
    if not dirs:
        own = module_source(root, file.module)
        dirs = [own] if own else []
    classes: list[str] = []
    factory_methods: dict[str, set[str]] = {}   # 클래스마다 시그니처를 보일 팩토리 메서드 이름
    by_name = {n: e for e in file.elements for n in e.names}
    for e in file.offered:
        for c in e.classes:
            if _FQN.fullmatch(c) and c not in classes:
                classes.append(c)
        for fb_name, cls, fm in e.factory_methods:
            if not _IDENT_RX.fullmatch(fm):
                continue
            fb = by_name.get(fb_name) if fb_name else None
            owner = fb.cls if fb is not None else ("" if fb_name else cls)
            if _FQN.fullmatch(owner or ""):
                factory_methods.setdefault(owner, set()).add(fm)
                if owner not in classes:
                    classes.append(owner)
    blocks: list[str] = []
    used = 0
    left = 0
    i = 0
    while i < len(classes):
        fqn = classes[i]
        i += 1
        if len(blocks) >= MAX_SIG_CLASSES:
            left += 1
            continue
        outer = fqn.split("$", 1)[0]
        key = fqn.rsplit(".", 1)[-1]
        rel_tail = outer.replace(".", "/") + ".java"
        found = None
        for d in dirs:
            rel = _join(d, rel_tail)
            data = fwport._read(root, rel, MAX_JAVA_BYTES)
            if data is not None:
                found = (rel, data)
                break
        if found is None:
            continue
        unit = oc.parse_unit(found[0], oc._decode_java(found[1])[0])
        members = fwport._declarations(unit.code).get(key, [])
        simple = key.rsplit("$", 1)[-1]
        lines = [f"### {found[0]}", f"package {unit.package};" if unit.package else "(no package)"]
        lines += [f"import {'static ' if st else ''}{n};" for st, n in unit.imports[:60]]
        head = class_header(unit.code, simple)
        if head is not None:
            lines.append(f"extends: {head[0] or '(none)'}; implements: {', '.join(head[1]) or '(none)'}")
        for m in members:
            if m.kind == "method" and m.public and not m.static and m.params == 0 and m.name in ("close", "shutdown"):
                lines.append(f"declares public {m.name}()")
        ctors = [m for m in members if m.kind == "ctor"]
        sigs: list[str] = []
        for name in sorted(factory_methods.get(fqn, ())):
            for line, ret in _method_lines(unit.code, name):
                sigs.append(line)
                # 팩토리 메서드가 만드는 타입이 프로젝트 클래스면 그 클래스의 사실도 보인다
                produced = _resolve_type(ret, unit)
                if produced and produced not in classes:
                    classes.append(produced)
        if not ctors:
            sigs.append(f"public {simple}()  (no constructor declared)")
        for m in ctors:
            if m.public:
                sigs.append(f"public {simple}({_params(m)})")
        for m in members:
            if fwport._is_setter(m):
                sigs.append(f"public void {m.name}({_params(m)})")
        if len(sigs) > MAX_SIG_LINES:
            sigs = sigs[:MAX_SIG_LINES] + [f"({len(sigs) - MAX_SIG_LINES} more signature(s) cut)"]
        text = "\n".join(lines + (sigs or ["(no public constructor or setter)"]))
        if used + len(text) > MAX_SIG_CHARS:
            left += 1
            continue
        used += len(text)
        blocks.append(text)
    if left:
        blocks.append(f"({left} more class(es) left out for size.)")
    return "\n\n".join(blocks)


_IDENT_RX = re.compile(r"[A-Za-z_$][\w$]*")
_METHOD_DECL = r"(?<![\w$.])((?:(?:public|protected|private|static|final|synchronized)\s+)*)" \
               r"([A-Za-z_$][\w$.]*(?:\s*<[^(){{}};]{{0,200}}?>)?(?:\s*\[\s*\])*)\s+{name}\s*\("


def _resolve_type(ret: str, unit: Any) -> str:
    """반환 타입 글을 전체 이름으로 바꿔 반환한다. 타입 인수와 배열은 뺀다. 기본 타입이나 모르는 꼴이면 빈 문자열이다.
    한 타입씩 가져온 임포트, 같은 패키지, 이미 전체 이름인 경우만 푼다."""
    base = re.sub(r"<.*$|\[.*$", "", ret).strip()
    if not _FQN.fullmatch(base) and not _IDENT_RX.fullmatch(base):
        return ""
    if base in ("void", "boolean", "byte", "char", "short", "int", "long", "float", "double", "var"):
        return ""
    if "." in base:
        return base
    for static, name in unit.imports:
        if not static and name.rsplit(".", 1)[-1] == base:
            return name
    return f"{unit.package}.{base}" if unit.package else ""


def _method_lines(code: str, name: str) -> list[tuple[str, str]]:
    """코드에서 이름이 ``name``인 메서드 선언의 (시그니처 줄, 반환 타입)을 반환한다. 팩토리 메서드에 쓴다."""
    out: list[tuple[str, str]] = []
    for m in re.finditer(_METHOD_DECL.format(name=re.escape(name)), code):
        n, var, names, end, ok, types = fwport._params(code, m.end() - 1)
        if not ok:
            continue
        after = code[end:end + 64].lstrip()
        if not (after[:1] in ("{", ";") or after.startswith("throws")):
            continue
        params = ", ".join(f"{' '.join((types[i] if i < len(types) else '').split())} {names[i]}".strip()
                           for i in range(min(n, len(names))))
        mods = " ".join(m.group(1).split())
        ret = " ".join(m.group(2).split())
        out.append((f"{mods + ' ' if mods else ''}{ret} {name}({params})  (factory method)", ret))
        if len(out) >= 8:
            break
    return out


def _params(m: Any) -> str:
    """메서드의 매개변수를 ``타입 이름, 타입 이름`` 꼴로 반환한다. 이름을 모르면 ``arg0``처럼 번호를 붙인다."""
    out = []
    for i in range(m.params):
        t = m.types[i] if i < len(m.types) else ""
        n = m.names[i] if i < len(m.names) else f"arg{i}"
        out.append(" ".join(" ".join(t.split()).split()) + (" " if t else "") + n)
    return ", ".join(out)
