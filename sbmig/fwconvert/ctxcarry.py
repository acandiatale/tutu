"""사내 규정 전환에서 원본의 스프링 빈 설정 XML과 properties 파일을 결과 프로젝트로 옮기는 모듈.
옮길 수 없는 빈과 요소는 빼고 이유와 함께 행으로 남긴다.

Contract: docs/INTERFACES.md "v2.1z-do" (sections 3 and 4). Reads only ``src_root``; returns bytes to write, never
writes. The vocabulary (class families, web classes, kept elements, limits) is ``knowledge/fwconvert/context_beans.yml``.

Order of work (``carry_context``):
1. one bounded walk of the tree (``inventory.SKIP_DIRS``, test sources left out, no link followed): classpath roots
   (``src/main/resources``, ``WEB-INF/classes``, an Eclipse ``src`` without ``main``), webapp roots (the parent of a
   ``WEB-INF`` folder), every ``.xml`` / ``.properties`` file;
2. declared root locations from every ``WEB-INF/web.xml`` and every other ``web.xml`` whose root element is
   ``web-app`` (such a file has no webapp root; ``analyze.webxml.parse_web_xml``): the
   ``contextConfigLocation`` context-param, the listener default ``/WEB-INF/applicationContext.xml``, any other
   ``param-value`` that names an existing Spring bean file and is not a dispatcher's; with none, the datasource file,
   else a classpath-root or ``WEB-INF`` ``applicationContext.xml``. Dispatcher files (``webplan.dispatcher_servlets``)
   and what they import are web contexts;
3. the reached files are parsed by ``fwupgrade.contextxml.parse_xml`` (no DTD, no entity, byte offsets); a file with
   an ``mvc`` element or a view resolver / handler mapping / handler adapter bean is a web context; a multipart
   resolver alone is only a bean rule (a root context often holds one);
4. bean rules 1 to 6 over every top-level declaration (also inside nested ``<beans>``), inner beans included, then the
   cascade with a work list (linear): a name is removed only when every definition of it in the carried files is
   removed and no written alias or stand-in provides it;
5. span edits only: removed element spans (whole line when alone on it), aliases written in place of a replaced
   bean, rewritten ``resource`` / ``location`` / ``basename`` values of moved files;
6. properties files named by kept elements, carried byte for byte (no value ever stands in a row).
7. every other file under a classpath root, carried byte for byte or named by one ``resource`` row
   (``rescarry.carry_resources``, docs/INTERFACES.md "v2.1z-ec").

Lookup by declared path (docs/INTERFACES.md "v2.1z-dq", part 3): a root, dispatcher, import or properties location
the rules below do not resolve is looked up once more by ``_lookup_key`` (``classpath:`` path; a web location without
its leading ``WEB-INF/``, ``WEB-INF/classes/`` read as the classpath; a relative import beside the importer's place
after the move). Exactly one file of the tree ending with that path at a segment boundary, lying outside every
classpath and webapp folder, is taken (``_Tree.by_path``, one suffix index), carried to that path and named once in
``ContextCarry.skipped``; none, several, a pattern, a ``${…}`` or another scheme stay as before. A file the rules
resolve is never looked up, so a tree whose files lie where the rules find them gives the same result.

Locations follow Spring: an ``<import>`` without a prefix is relative to the importing file (a leading ``/`` is
ignored, ``StringUtils.applyRelativePath``); a ``web.xml`` location without a prefix is relative to the webapp root.
After the move everything is on the boot module's classpath, where a location without a prefix is looked up on the
classpath. Nothing raises: a bad file is a row, an internal failure is an ``errors`` entry."""
from __future__ import annotations

import fnmatch
import os
import posixpath
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from sbmig.analyze.pom_parser import pom_encoding
from sbmig.analyze.webxml import parse_web_xml
from sbmig.fwupgrade import contextxml as cx
from sbmig.fwupgrade import webplan
from sbmig.fwupgrade.model import SpanEdit

from .carry import (
    KIND_BEAN,
    KIND_CLASS,
    KIND_CONTEXT,
    KIND_ELEMENT,
    KIND_PROPERTY,
    CarriedBytes,
    ContextCarry,
    FrameworkTypes,
    LeftRow,
    OwnCarry,
)
from .datasource import DatasourceScan, may_carry_credentials
from .inventory import SKIP_DIRS, _walk

RULES_FILE = "knowledge/fwconvert/context_beans.yml"
CONTEXT_NS = cx.SCHEMA_BASE + "context"
JEE_NS = cx.SCHEMA_BASE + "jee"
JNDI_CLASS = "org.springframework.jndi.JndiObjectFactoryBean"
CONTEXT_PARAM = "contextConfigLocation"
LOADER_SUFFIX = "ContextLoaderListener"
DEFAULT_ROOT = "/WEB-INF/applicationContext.xml"
ROOT_NAME = "applicationContext.xml"
SNIFF_BYTES = 64 * 1024
WEB_XML_BYTES = 1024 * 1024
MAX_PATTERN = 512
NAME_CAP = 200
# 위치가 가리키는 파일이 없을 때 경로 끝으로 찾는다. 색인에 넣는 경로 끝의 최대 조각 수다
SUFFIX_DEPTH = 16
# WEB-INF 밖에서 읽는 web.xml의 최대 개수
MAX_LOOSE_WEB_XMLS = 50
# WEB-INF 밖에서 앞부분을 읽어 보는 web.xml의 최대 개수
MAX_LOOSE_SNIFFED = 200
WEB_XML = "web.xml"
TAKEN_LINE = "{file}: taken for {location} by its path; no classpath or web folder of the tree holds it"
BACKUP_WEB_XML_LINE = "{file}: a web.xml outside WEB-INF in a backup-like folder, not read"

# 이름 목록을 나누는 문자. Spring이 name, depends-on을 나누는 방식과 같다
_SPLIT = re.compile(r"[,;\s]+")
_LIST_SEP = re.compile(r"(\s*,\s*)")
_PLACEHOLDER = re.compile(r"\$\{[^${}]*\}")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")
# 이름 없는 속성 가운데 다른 빈의 이름을 가리키는 것
_REF_ATTRS = frozenset({"ref", "factory-bean", "key-ref", "value-ref", "properties-ref", "replacer"})
_NAME_REF_ELEMENTS = frozenset({"ref", "idref", "lookup-method"})
# 값으로 보지 않는 속성. 클래스, 부모 빈, 이름, 다른 빈을 가리키는 속성이다
_NOT_VALUES = _REF_ATTRS | {"class", "parent", "id", "name", "depends-on"}
# 클래스 이름으로 보는 값. 두 조각 이상이고 마지막 조각이 대문자로 시작한다
_TYPE_NAME = re.compile(r"^(?:[A-Za-z_$][\w$]*\.)+[A-Z][\w$]*$")
_STANDARD_KEPT = frozenset({"description", "import", "alias", "bean"})
# 스테레오타입 어노테이션이 함께 뜻하는 어노테이션. exclude-filter가 이 가운데 하나를 빼면 그 클래스도 빠진다
_STEREO_PARENTS = {
    "RestController": ("Controller", "Component"), "Controller": ("Component",), "Service": ("Component",),
    "Repository": ("Component",), "Configuration": ("Component",), "ControllerAdvice": ("Component",),
    "RestControllerAdvice": ("ControllerAdvice", "Component"),
}


# ---- 규칙 -------------------------------------------------------------------------------


def load_context_rules(path: str | Path | None = None) -> dict[str, Any]:
    """빈 설정 옮기기 표(``context_beans.yml``)를 읽어 반환한다. 어떤 빈을 빼고 어떤 요소를 남길지 정하는 표다.
    ``path``가 없으면 저장소에 들어 있는 기본 표를 읽는다.
    파일을 읽지 못하거나 표 형식이 아니면 빈 dict다. 그때 빈 설정 옮기기는 아무 파일도 옮기지 않고 오류로 남긴다."""
    if path is None:
        from sbmig.core.config import PACKAGE_ROOT
        path = PACKAGE_ROOT / RULES_FILE
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


@dataclass
class _Family:
    name: str
    stands_in: str
    alias: str
    classes: frozenset[str]
    prefixes: tuple[str, ...]

    def matches(self, cls: str) -> bool:
        """클래스가 이 묶음에 속하면 True를 반환한다. 클래스 이름이 표에 있거나 표의 접두어로 시작하면 속한다."""
        return cls in self.classes or any(cls.startswith(p) for p in self.prefixes if p)


class _Rules:
    """표의 값을 읽기 쉬운 모양으로 바꾼 클래스."""

    def __init__(self, data: dict[str, Any]) -> None:
        """표의 각 절을 읽어 속성으로 둔다. 형식이 맞지 않는 값은 비어 있는 것으로 보고, 한도는 기본값을 쓴다."""
        def strs(v: Any) -> list[str]:
            return [str(x) for x in v] if isinstance(v, (list, tuple)) else []

        def section(key: str) -> dict[str, Any]:
            v = data.get(key)
            return v if isinstance(v, dict) else {}

        self.families: list[_Family] = []
        for f in data.get("replaced") or []:
            if isinstance(f, dict):
                self.families.append(_Family(str(f.get("family") or ""), str(f.get("stands_in") or ""),
                                             str(f.get("alias") or ""), frozenset(strs(f.get("classes"))),
                                             tuple(strs(f.get("prefixes")))))
        web = section("web_layer")
        self.web_classes = frozenset(strs(web.get("classes")))
        self.web_prefixes = tuple(strs(web.get("prefixes")))
        self.web_suffixes = tuple(strs(web.get("suffixes")))
        self.file_suffixes = tuple(strs(web.get("file_suffixes")))
        self.kept: dict[str, frozenset[str]] = {str(k): frozenset(strs(v))
                                                for k, v in section("kept_elements").items()}
        self.web_namespaces = frozenset(strs(data.get("web_namespaces")))
        pb, mb = section("properties_beans"), section("message_beans")
        self.prop_classes = frozenset(strs(pb.get("classes")))
        self.prop_props = frozenset(strs(pb.get("props")) or ["location", "locations"])
        self.msg_classes = frozenset(strs(mb.get("classes")))
        self.msg_props = frozenset(strs(mb.get("props")) or ["basename", "basenames"])
        jndi = section("jndi")
        self.jndi_family = str(jndi.get("family") or "datasource")
        self.jndi_classes = frozenset(strs(jndi.get("classes")) or [JNDI_CLASS])
        self.jndi_types = frozenset(strs(jndi.get("expected_types")) or ["javax.sql.DataSource"])
        self.jndi_words = tuple(w.lower() for w in (strs(jndi.get("name_words")) or ["jdbc"]))
        lim = section("limits")

        def num(key: str, default: int) -> int:
            try:
                return max(1, int(lim.get(key, default)))
            except (TypeError, ValueError):
                return default

        self.max_xml_kb = num("max_xml_kb", cx.DEFAULT_MAX_XML_KB)
        self.max_properties = num("max_properties_kb", 1024) * 1024
        self.max_files = num("max_files", 2000)
        self.max_entries = num("max_walk_entries", 200_000)
        self.max_depth = num("max_parent_depth", 32)
        self.xml = {"files.max_xml_kb": self.max_xml_kb}
        self.max_resource = num("max_resource_kb", 8192) * 1024
        self.max_resources = num("max_resources", 5000)
        self.max_resources_bytes = num("max_resources_mb", 64) * 1024 * 1024
        self.max_resource_rows = num("max_resource_rows", 1000)
        res = section("resources")
        self.res_excluded = strs(res.get("excluded"))
        self.res_logging = strs(res.get("logging"))
        self.mapper_roots = frozenset(strs(res.get("mapper_roots")))
        self.mapper_words = tuple(w.lower() for w in strs(res.get("mapper_doctype_words")) if w)
        self.mapper_exts = tuple(e.lower() for e in strs(res.get("mapper_extensions")) if e)
        self.maven_names = tuple(strs(res.get("maven_excluded_names")))
        self.maven_folders = frozenset(strs(res.get("maven_excluded_folders")))

    def family(self, cls: str) -> _Family | None:
        """생성한 프로젝트가 대신 제공하는 빈의 클래스면 그 묶음을 반환한다. 이런 빈은 옮기지 않는다. 아니면 None이다."""
        return next((f for f in self.families if f.matches(cls)), None)

    def web(self, cls: str) -> bool:
        """화면 처리에 쓰는 웹 계층 클래스면 True를 반환한다. 이 클래스의 빈은 옮기지 않는다."""
        simple = cls.rsplit(".", 1)[-1]
        return (cls in self.web_classes or any(cls.startswith(p) for p in self.web_prefixes if p)
                or any(simple.endswith(s) for s in self.web_suffixes if s))

    def web_file_class(self, cls: str) -> bool:
        """이 클래스의 빈이 있으면 파일 전체를 웹 계층 설정으로 보는지 확인한다. True면 그 파일은 통째로 옮기지 않는다.
        ``web``보다 좁게 본다. 루트 설정에도 흔히 있는 빈 하나 때문에 파일을 버리지 않으려는 것이다."""
        simple = cls.rsplit(".", 1)[-1]
        return cls in self.web_classes or any(simple.endswith(s) for s in self.file_suffixes if s)

    def kept_element(self, el: cx.XmlElement) -> bool:
        """``<bean>``이 아닌 요소를 결과에 남겨도 되는지 표에서 확인한다. 표에 없는 요소는 빼고 행으로 남긴다."""
        names = self.kept.get(el.ns)
        return bool(names) and ("*" in names or el.local in names)


class _NoRules:
    """``webplan.dispatcher_servlets``에 넘기는 빈 규칙. 기본 DispatcherServlet 클래스만 쓴다."""

    def strs(self, path: str) -> list[str]:
        """어떤 설정을 조회해도 빈 목록을 반환한다. 추가로 설정한 클래스가 없다는 뜻이다."""
        return []


# ---- 프로젝트 순회 -------------------------------------------------------------------------


class _Tree:
    """원본 프로젝트의 파일 목록과 classpath, webapp 위치를 담는 클래스."""

    def __init__(self, root: Path, rules: _Rules, errors: list[str], *, ds_root: str = "",
                 sniff_loose: bool = True, backup_words: Any = None) -> None:
        """원본 폴더를 한 번 순회해 파일 목록을 만들고, 그 목록으로 classpath 폴더, webapp 폴더, ``web.xml``을 찾는다.
        테스트 소스와 링크는 넣지 않는다. 순회 한도를 넘거나 읽지 못한 것은 ``errors``에 덧붙인다.
        ``ds_root``는 데이터소스를 찾은 파일이다. ``WEB-INF`` 밖의 ``web.xml``을 읽어야 하는지 정할 때 함께 본다.
        ``sniff_loose``가 False면 그런 ``web.xml``을 찾지 않는다."""
        self.root = root
        self.backup_words = backup_words
        # 다른 web.xml이 있어서 읽지 않은 백업 폴더의 web.xml
        self.backup_web_xmls: list[str] = []
        self.files: list[str] = []
        # 일반 파일이 아닌 보통의 web.xml. 읽지 않지만 web.xml이 있다는 판단에는 센다
        self.irregular_web_xmls: list[str] = []
        # classpath 폴더에 있을 수 있는 그 밖의 항목과 그 상태(regular, link, irregular). 그 밖의 파일 옮기기가 쓴다
        self.others: list[tuple[str, str]] = []
        walk_errors: list[str] = []
        pruned: list[Path] = []
        seen = 0
        for path, is_link_dir in _walk(root, walk_errors, pruned):
            seen += 1
            if seen > rules.max_entries:
                errors.append(f"the walk of the source tree stopped after {rules.max_entries} entries; files past "
                              "that point were not looked at")
                break
            rel = path.relative_to(root).as_posix()
            if is_link_dir:
                if _maybe_classpath(rel) and not _test_path(rel):
                    self.others.append((rel, "link"))
                continue
            if _test_path(rel):
                continue
            if not rel.lower().endswith((".xml", ".properties")):
                if _maybe_classpath(rel):
                    self.others.append((rel, _entry_state(path)))
                continue
            try:
                regular = stat.S_ISREG(os.lstat(path).st_mode)
            except OSError:
                regular = False
            if not regular:
                if _standard_web_xml(rel):
                    self.irregular_web_xmls.append(rel)
                if _maybe_classpath(rel):
                    self.others.append((rel, _entry_state(path)))
                continue
            self.files.append(rel)
        self.files.sort()
        # 이름 때문에 들어가지 않은 폴더(inventory.SKIP_DIRS). 그 밖의 파일 옮기기가 classpath 폴더 안의 것을 행으로 남긴다
        self.pruned = sorted(p.relative_to(root).as_posix() for p in pruned)
        self.fileset = frozenset(self.files)
        errors += walk_errors
        dirs = {posixpath.dirname(f) for f in self.files}
        parents: set[str] = set()
        for d in dirs:
            while d:
                parents.add(d)
                d = posixpath.dirname(d)
        roots = []
        for d in parents:
            base = posixpath.basename(d)
            if d == "src/main/resources" or d.endswith(("/src/main/resources", "WEB-INF/classes")):
                roots.append(d)
            elif base == "src" and d + "/main" not in parents:
                # Eclipse 꼴 프로젝트의 src 폴더다. 그 안의 설정 파일도 classpath에 있다
                roots.append(d)
        # 긴 경로부터 본다. WEB-INF/classes는 webapp보다 먼저 classpath로 본다
        self.cp_roots = sorted(roots, key=lambda r: (-len(r), r))
        self.webapps = sorted({d[:-len("WEB-INF")].rstrip("/") for d in parents
                               if d == "WEB-INF" or d.endswith("/WEB-INF")}, key=lambda r: (-len(r), r))
        self.by_cp: dict[str, list[str]] = {}
        self.by_web: dict[tuple[str, str], str] = {}
        for f in self.files:
            cp = self.cp_of(f)
            if cp is not None:
                self.by_cp.setdefault(cp, []).append(f)
            w = self.web_of(f)
            if w is not None:
                self.by_web[w] = f
        self.web_xmls = [f for f in self.files if _standard_web_xml(f)]
        # WEB-INF 밖의 web.xml은 보통의 web.xml도 루트 컨텍스트도 없을 때만 읽는다. 그 파일에는 webapp 루트가 없다
        self.loose_allowed = (reads_loose_web_xmls(self.web_xmls + self.irregular_web_xmls, self.path)
                              and not self.conventional_root(ds_root))
        self.loose_web_xmls = self._loose_web_xmls(errors) if self.loose_allowed and sniff_loose else []
        self.web_xmls += self.loose_web_xmls
        self._suffixes: dict[str, list[str]] | None = None

    def _loose_web_xmls(self, errors: list[str]) -> list[str]:
        """``WEB-INF`` 밖에 있는 ``web.xml`` 가운데 루트 요소가 ``web-app``인 파일을 찾는다.
        보통 위치의 ``web.xml``이 없는 프로젝트에서도 어떤 빈 설정을 쓰는지 알아내려고 읽는다.
        다른 ``web.xml``이 있으면 백업 폴더의 것은 빼고 ``backup_web_xmls``에 둔다.
        개수 한도를 넘거나 읽지 못한 파일은 ``errors``에 남긴다."""
        found: list[str] = []
        sniffed = 0
        named = [f for f in self.files if posixpath.basename(f) == WEB_XML and not _standard_web_xml(f)]
        # 백업 폴더가 아닌 곳의 파일을 먼저 본다. 살펴볼 수의 한도가 백업 복사본에 걸린다
        unread: list[str] = []
        capped = False
        for f in backup_first_last(named, self.backup_words):
            if sniffed >= MAX_LOOSE_SNIFFED:
                capped = True
                break
            sniffed += 1
            head = _read_capped(self.path(f), SNIFF_BYTES, head=True)
            if head is None:
                unread.append(f)
                continue
            if root_name(head) == "web-app":
                found.append(f)
        # 오류는 경로 순서로 남긴다. 백업 폴더가 없는 트리는 규칙 전과 같은 순서다
        errors += [f"{f}: could not be read; the contexts it declares were not looked at" for f in sorted(unread)]
        if capped:
            errors.append(f"more than {MAX_LOOSE_SNIFFED} files named web.xml lie outside WEB-INF; only the first "
                          f"{MAX_LOOSE_SNIFFED} were looked at")
        # 백업 폴더의 web.xml은 다른 web.xml이 있으면 읽지 않는다. 50개로 자르기 전에 고른다
        found, self.backup_web_xmls = backup_web_xmls(found, self.backup_words, self.path)
        if len(found) > MAX_LOOSE_WEB_XMLS:
            errors.append(f"more than {MAX_LOOSE_WEB_XMLS} web.xml files lie outside WEB-INF; the rest was not read")
            found = found[:MAX_LOOSE_WEB_XMLS]
        return found

    def conventional_root(self, ds_root: str = "") -> bool:
        """WEB-INF 밖의 web.xml 없이도 루트 컨텍스트를 찾을 수 있으면 True를 반환한다.
        classpath, webapp 폴더 안에서 이름이 루트 컨텍스트나 DB 설정 파일 같은 Spring 빈 설정 파일이 있으면 그렇다.

        The fallback of ``_Carry._fallback_roots`` takes the datasource step's file (named like
        ``files.db_config_names``: ``applicationContext.xml``, ``*-context.xml``, ``*datasource*.xml``) or an
        ``applicationContext.xml`` at a classpath root / ``WEB-INF``; only a file in a classpath or webapp folder can
        be carried. This check is a superset that needs no datasource scan, so the carry and ``webxml_left`` can make
        the same decision; the carry also passes its datasource file (``ds_root``), so a company name pattern the
        defaults miss still keeps the earlier result in the carry. Reads only file heads (``SNIFF_BYTES``)."""
        names = ("applicationcontext.xml", "*-context.xml", "*datasource*.xml")
        for f in self.files:
            if not f.lower().endswith(".xml") or not self.held(f):
                continue
            base = posixpath.basename(f).lower()
            if f != ds_root and not any(fnmatch.fnmatchcase(base, g) for g in names):
                continue
            head = _read_capped(self.path(f), SNIFF_BYTES, head=True)
            if head is not None and _sniff_beans(head):
                return True
        return False

    def held(self, rel: str) -> bool:
        """classpath 폴더나 webapp 폴더 안의 파일이면 True를 반환한다."""
        return self.cp_of(rel) is not None or self.web_of(rel) is not None

    def by_path(self, key: str) -> str | None:
        """경로가 ``key``로 끝나는 파일이 트리에 하나뿐이고 classpath, webapp 폴더 밖에 있으면 그 파일을 반환한다.
        없거나 여럿이면 None을 반환한다. 색인은 처음 부를 때 한 번 만든다.

        The index maps every trailing path of up to ``SUFFIX_DEPTH`` segments to at most two files (one is enough
        to tell "several"), so one lookup costs the length of the key whatever the size of the tree."""
        if not key or key.count("/") >= SUFFIX_DEPTH:
            return None
        if self._suffixes is None:
            idx: dict[str, list[str]] = {}
            for f in self.files:
                parts = f.split("/")
                for k in range(1, min(len(parts), SUFFIX_DEPTH) + 1):
                    hits = idx.setdefault("/".join(parts[-k:]), [])
                    if len(hits) < 2:
                        hits.append(f)
            self._suffixes = idx
        hits = self._suffixes.get(key, [])
        if len(hits) != 1 or self.held(hits[0]):
            return None
        return hits[0]

    def cp_of(self, rel: str) -> str | None:
        """classpath 폴더 안의 파일이면 classpath 기준 경로를 반환한다. 그 밖의 파일이면 None이다."""
        for r in self.cp_roots:
            if rel.startswith(r + "/"):
                return rel[len(r) + 1:]
        return None

    def web_of(self, rel: str) -> tuple[str, str] | None:
        """webapp 폴더 안의 파일이면 (webapp 폴더, 그 폴더 기준 경로)를 반환한다. 그 밖의 파일이면 None이다."""
        for w in self.webapps:
            if not w:
                return "", rel
            if rel.startswith(w + "/"):
                return w, rel[len(w) + 1:]
        return None

    def path(self, rel: str) -> Path:
        return self.root.joinpath(*rel.split("/"))


def _test_path(rel: str) -> bool:
    """테스트 소스 폴더의 파일이면 True를 반환한다. 테스트는 옮기지 않으므로 목록에서 뺀다."""
    return rel.startswith("src/test/") or "/src/test/" in rel


def _maybe_classpath(rel: str) -> bool:
    """경로가 classpath 폴더 안에 있을 수 있으면 True를 반환한다. 세 모양 모두 src나 classes 조각을 가진다."""
    parts = rel.split("/")[:-1]
    return "src" in parts or "classes" in parts


def _entry_state(path: Path) -> str:
    """항목의 상태를 반환한다. 일반 파일은 regular, 링크는 link, 그 밖이나 알 수 없으면 irregular다."""
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        return "irregular"
    if stat.S_ISLNK(mode):
        return "link"
    return "regular" if stat.S_ISREG(mode) else "irregular"


def _standard_web_xml(rel: str) -> bool:
    """서블릿 규약의 위치인 ``WEB-INF/web.xml``이면 True를 반환한다."""
    return rel == "WEB-INF/web.xml" or rel.endswith("/WEB-INF/web.xml")


# 보통의 web.xml이 선언으로 치는 web-app의 자식 요소
WEB_XML_DECLARATIONS = frozenset({"servlet", "filter", "listener", "context-param"})
# 선언이 있는지 열어 보는 보통의 web.xml의 최대 개수. 넘으면 선언이 있다고 본다
MAX_REGULAR_CHECKED = 200


def _regular_web_xml(rel: str) -> bool:
    """규약 위치의 ``web.xml``이고, 테스트 소스나 순회하지 않는 폴더(``SKIP_DIRS``)의 파일이 아니면 True를 반환한다."""
    return _standard_web_xml(rel) and not _test_path(rel) and not SKIP_DIRS.intersection(rel.split("/"))


def web_xml_declares(path: Path) -> bool | None:
    """web.xml 하나가 서블릿, 필터, 리스너, context-param 가운데 하나라도 선언하는지 반환한다.
    선언이 있으면 True, 없으면 False다. 읽지 못하거나, 크기 한도를 넘거나, 해석하지 못하거나, 루트가 web-app이
    아니면 모르는 것이므로 None이다.

    Read with ``cx.read_xml_bytes`` (regular files only, no link, ``WEB_XML_BYTES`` cap) and parsed with
    ``cx.parse_xml`` (no DTD, no entity, no network, linear). Only direct children of ``web-app`` are looked at,
    by local name in any namespace. Nothing raises."""
    try:
        rules = {"files.max_xml_kb": WEB_XML_BYTES // 1024}
        data, _problem = cx.read_xml_bytes(path, rules)
        if data is None:
            return None
        doc, _problem = cx.parse_xml(data, rules)
        if doc is None or doc.root.local != "web-app":
            return None
        return any(el.local in WEB_XML_DECLARATIONS for el in doc.root.children)
    except Exception:  # noqa: BLE001 - 모르는 것으로 본다
        return None


def regular_declares(path: Path) -> bool:
    """보통의 web.xml 하나가 서블릿, 필터, 리스너, context-param 가운데 하나라도 선언하면 True를 반환한다.
    모르는 파일(``web_xml_declares``가 None)도 True다."""
    return web_xml_declares(path) is not False


def backup_first_last(paths: list[str], words: Any = None) -> list[str]:
    """백업 폴더가 아닌 곳의 web.xml을 먼저, 백업 폴더의 web.xml을 나중에 놓은 목록을 반환한다. 이름만 본다.
    살펴볼 파일 수의 한도가 백업 복사본에 걸리도록 하는 순서다. 판단하지 못하면 받은 순서 그대로다."""
    try:
        from .naming import backup_like
        flags = [backup_like(posixpath.dirname(p), words) for p in paths]
    except Exception:  # noqa: BLE001 - 판단하지 못하면 받은 순서 그대로 본다
        return list(paths)
    return [p for p, f in zip(paths, flags) if not f] + [p for p, f in zip(paths, flags) if f]


def backup_web_xmls(candidates: list[str], words: Any = None, locate: Any = None) -> tuple[list[str], list[str]]:
    """``WEB-INF`` 밖의 web.xml 가운데 읽지 않을 백업 폴더의 파일을 고른다. (읽을 파일, 읽지 않을 파일)을 반환한다.
    백업 폴더가 아닌 곳의 파일 가운데 선언이 있는 파일이 하나라도 있을 때만 백업 폴더의 파일을 읽지 않는다.
    그 밖에는 모두 읽는다. 읽을 파일은 경로 순서다. 빈 설정 옮기기와 web.xml 선언 목록이 같은 판단을 쓴다.

    Backup-like = ``naming.backup_like`` on the file's folder with ``words`` (None = the built-in list), the rule
    of the Java sources (docs/INTERFACES.md "v2.1z-dq", part 3, "Among the loose files a backup loses, to a file
    that declares something"). Declaring = ``web_xml_declares(locate(path)) is True``; an unknown file does not
    count. It is asked only when both kinds are present, at most once per non-backup candidate. Without ``locate``,
    or on any failure, every candidate is kept, as without the rule. Nothing raises."""
    ordered = sorted(candidates)
    try:
        from .naming import backup_like
        backup = [c for c in ordered if backup_like(posixpath.dirname(c), words)]
        if not backup or len(backup) == len(ordered) or locate is None:
            return ordered, []
        dropped = set(backup)
        if not any(web_xml_declares(Path(locate(c))) is True for c in ordered if c not in dropped):
            return ordered, []
    except Exception:  # noqa: BLE001 - 판단하지 못하면 규칙 전과 같이 모두 읽는다
        return ordered, []
    return [c for c in ordered if c not in dropped], backup


def loose_web_xmls_allowed(root: Path) -> bool:
    """트리에서 ``WEB-INF`` 밖의 web.xml을 읽을지 정한다. 빈 설정 옮기기와 같은 판단이다.
    선언이 있는 보통의 web.xml이 없고, 그 파일 없이 찾을 루트 컨텍스트도 없을 때만 True다. 예외를 던지지 않는다.

    The same ``_Tree`` code as the carry (file-system walk, ``SKIP_DIRS``, test sources out), without the
    carry's datasource file and without sniffing loose files. ``webxml_left.collect`` uses it, also when the
    carry is switched off."""
    try:
        table = _complete_rules(None)
        rules = _Rules(table or {})
        return _Tree(Path(root), rules, [], sniff_loose=False).loose_allowed
    except Exception:  # noqa: BLE001 - 모르면 읽지 않는다
        return False


def reads_loose_web_xmls(paths: Any, locate: Any) -> bool:
    """``WEB-INF`` 밖의 web.xml을 읽을지 정한다. 선언이 있는 보통의 ``WEB-INF/web.xml``이 하나도 없을 때만 True다.
    ``locate``는 경로를 파일 위치로 바꾼다. 빈 설정 옮기기와 web.xml 선언 목록이 같은 판단을 쓴다.

    A loose ``web.xml`` is a fallback (docs/INTERFACES.md "v2.1z-dq", part 3): beside a regular one that declares
    something it may be a backup copy, and reading it would add a context to an application whose own ``web.xml``
    is known. Regular = ``…/WEB-INF/web.xml`` outside test sources and outside every ``inventory.SKIP_DIRS``
    folder. A regular file counts when ``regular_declares`` says so (unknown counts); a stub (display name, welcome
    files only) does not, which is the company shape where antrun copies the real file in. Past
    ``MAX_REGULAR_CHECKED`` regular files the answer is False (unknown counts). Each caller passes the list it read
    before loose files existed, so a tree with a counting regular file gives the earlier result."""
    checked = 0
    for rel in paths:
        rel = str(rel).replace("\\", "/")
        if not _regular_web_xml(rel):
            continue
        if checked >= MAX_REGULAR_CHECKED:
            return False
        checked += 1
        try:
            where = locate(rel)
        except Exception:  # noqa: BLE001 - 찾지 못하면 선언이 있는 것으로 본다
            return False
        if regular_declares(Path(where)):
            return False
    return True


def _read_capped(path: Path, limit: int, head: bool = False) -> bytes | None:
    """링크와 일반 파일이 아닌 것은 열지 않고 한도까지만 읽는다. 넘거나 읽지 못하면 None이다.
    ``head``가 True면 넘어도 앞부분을 반환한다."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            return None
        with os.fdopen(fd, "rb") as fh:
            data = fh.read(limit + 1)
    except OSError:
        return None
    if len(data) > limit:
        return data[:limit] if head else None
    return data


def _prolog_end(data: bytes) -> tuple[int, bytes] | None:
    """XML 선언, 주석, DOCTYPE을 건너뛴 위치와 DOCTYPE을 반환한다. 끝나지 않은 것이 있으면 None이다. 선형으로 본다."""
    i, n, doctype = 0, len(data), b""
    while i < n:
        while i < n and data[i:i + 1] in b" \t\r\n":
            i += 1
        if data.startswith(b"<?", i):
            j = data.find(b"?>", i)
            if j < 0:
                return None
            i = j + 2
        elif data.startswith(b"<!--", i):
            j = data.find(b"-->", i)
            if j < 0:
                return None
            i = j + 3
        elif data.startswith(b"<!", i):
            close = data.find(b">", i)
            bracket = data.find(b"[", i)
            end = data.find(b"]>", bracket) + 2 if 0 <= bracket < close else close + 1
            if end <= i:
                return None
            doctype = data[i:end]
            i = end
        else:
            break
    return i, doctype


def root_name(head: bytes) -> str:
    """파일 앞부분만 보고 루트 요소의 이름(접두사 뺀 이름)을 반환한다.
    ``web.xml``이나 매퍼 XML이 맞는지, 파일을 모두 파싱하기 전에 가려내는 데 쓴다.
    XML이 아니거나 앞부분에 루트 요소가 없으면 빈 문자열이다. 호출하는 쪽은 찾던 파일이 아닌 것으로 본다.

    Linear in the head; no parse, no DTD, no entity. Used to pick ``web.xml`` files outside ``WEB-INF``."""
    data = head[3:] if head.startswith(b"\xef\xbb\xbf") else head
    pos = _prolog_end(data)
    if pos is None:
        return ""
    m = re.match(rb"<(?:[A-Za-z_][\w.\-]*:)?([A-Za-z_][\w.\-]*)[\s>/]", data[pos[0]:pos[0] + 4096])
    return m.group(1).decode("ascii", "replace") if m else ""


def _sniff_beans(head: bytes) -> bool:
    """앞부분만 보고 루트 요소가 Spring의 ``<beans>``이면 True를 반환한다. 선형으로 본다."""
    data = head[3:] if head.startswith(b"\xef\xbb\xbf") else head
    pos = _prolog_end(data)
    if pos is None:
        return False
    i, doctype = pos
    m = re.match(rb"<([A-Za-z_][\w.\-]*:)?beans[\s>/]", data[i:i + 4096])
    if not m:
        return False
    end = data.find(b">", i)
    if end < 0:
        return False
    tag = data[i:end]
    prefix = (m.group(1) or b"")[:-1]
    want = rb"xmlns" + (b":" + re.escape(prefix) if prefix else b"") + rb"\s*=\s*[\"']([^\"']*)[\"']"
    ns = re.search(want, tag)
    if ns:
        return ns.group(1).decode("ascii", "replace") == cx.BEANS_NS
    return b"spring" in doctype.lower()


# ---- 읽은 파일과 선언 ----------------------------------------------------------------------


@dataclass
class _Import:
    decl: _Decl
    written: str
    targets: list[str] = field(default_factory=list)
    state: str = "ok"                   # ok, pattern, placeholder, unresolved


@dataclass
class _File:
    rel: str
    doc: cx.XmlDoc | None = None
    problem: str = ""
    web: str = ""                       # servlet: 서블릿이 선언한 파일, content: 내용이 웹 계층인 파일
    root: bool = False                  # 루트 위치에서 닿은 파일
    order: int = 0
    imports: list[_Import] = field(default_factory=list)
    decls: list[_Decl] = field(default_factory=list)
    out: str = ""                       # 출력 루트 기준 경로
    cp: str = ""                        # 옮긴 뒤의 classpath 경로
    carried: bool = False
    index: dict[int, int] = field(default_factory=dict)


@dataclass
class _Decl:
    file: _File
    el: cx.XmlElement
    kind: str                           # bean, alias, import, kept, removed
    names: list[str] = field(default_factory=list)
    cls: str = ""
    keep: bool = True
    why: str = ""
    ref: str = ""
    row_kind: str = KIND_BEAN
    refs: list[str] = field(default_factory=list)
    parents: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)     # 이 빈 대신 쓰는 빈의 별칭으로 남길 이름
    stand_in: str = ""                                   # 별칭이 가리킬 이름

    @property
    def label(self) -> str:
        """행에 쓸 이름을 반환한다. 빈 이름이 없으면 클래스 이름을, 클래스도 없으면 요소 이름을 쓴다."""
        return self.names[0] if self.names else (self.cls or self.el.qname)


def _bean_names(el: cx.XmlElement) -> list[str]:
    """``<bean>``의 이름을 모두 반환한다. ``id``가 먼저고 ``name``의 이름이 뒤따른다. 이름 없는 빈이면 빈 목록이다."""
    names = cx.split_names(el.get("name"))
    first = el.get("id").strip()
    out = [first] if first else []
    return out + [n for n in names if n not in out]


def _top_elements(doc: cx.XmlDoc) -> list[cx.XmlElement]:
    """``<beans>`` 바로 아래 요소와 중첩된 ``<beans>`` 안의 요소를 문서 순서대로 반환한다."""
    root, out = doc.root, []
    todo = list(reversed(root.children))
    while todo:
        el = todo.pop()
        if el.ns == root.ns and el.local == "beans":
            todo += list(reversed(el.children))
            continue
        out.append(el)
    return out


def _descendants(el: cx.XmlElement):
    """요소 자신과 그 안의 모든 요소를 문서 순서대로 낸다."""
    todo = [el]
    while todo:
        cur = todo.pop()
        yield cur
        todo += reversed(cur.children)


def _clean(value: str) -> str:
    """빈 이름을 가리키는 속성 값을 정리한다. 값이 비었으면 빈 문자열이다.
    플레이스홀더나 SpEL이 든 값도 이름을 알 수 없으므로 빈 문자열이다."""
    v = value.strip()
    return "" if not v or "${" in v or "#{" in v else v


def _refs_of(el: cx.XmlElement) -> tuple[list[str], list[str]]:
    """요소와 그 안의 모든 요소가 가리키는 빈 이름을 (참조, 부모 빈) 목록으로 반환한다.
    플레이스홀더와 SpEL 값은 뺀다. 부모 빈은 빈 정의를 물려받으므로 따로 반환한다."""
    out: list[str] = []
    parents: list[str] = []
    for cur in _descendants(el):
        for a in cur.attrs:
            if a.ns in (cx.P_NS, cx.C_NS):
                if a.local.endswith("-ref") and _clean(a.value):
                    out.append(_clean(a.value))
                continue
            if a.prefix:
                continue
            if a.local == "parent" and _clean(a.value):
                (out if cur.local == "ref" else parents).append(_clean(a.value))
            elif a.local == "depends-on":
                out += [n for n in (_clean(x) for x in _SPLIT.split(a.value)) if n]
            elif a.local in _REF_ATTRS or (a.local in ("bean", "local") and cur.local in _NAME_REF_ELEMENTS):
                v = _clean(a.value)
                if v:
                    out.append(v)
    return out, parents


# ---- 위치 찾기 ---------------------------------------------------------------------------


def _ant(pattern: str) -> re.Pattern[str] | None:
    """스프링이 위치에 쓰는 Ant 형식 패턴(``**/``, ``*``, ``?``)을 정규식으로 바꾼다.
    너무 길거나 ``*``가 많은 패턴은 None이다. 검색이 느려지는 것을 막으려는 것이고, 그 위치는 찾지 못한 것으로 처리한다."""
    if len(pattern) > MAX_PATTERN or pattern.count("*") > 16:
        return None
    out, i, n = [], 0, len(pattern)
    while i < n:
        if pattern.startswith("**/", i):
            out.append("(?:[^/]*/)*")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def _norm(path: str) -> str | None:
    """경로를 정리해서 반환한다. 비었거나 위로 벗어나면 None이다."""
    p = posixpath.normpath(path) if path else ""
    if not p or p in (".", "..") or p.startswith(("../", "/")):
        return None
    return p


def _split_prefix(loc: str) -> tuple[str, str]:
    """스프링 위치를 (접두사, 나머지)로 나눈다. ``classpath:``와 ``classpath*:``만 접두사로 떼어 낸다.
    ``file:``이나 ``http:``처럼 프로젝트 밖을 가리키는 위치는 접두사가 ``other``다. 접두사가 없으면 빈 문자열이다."""
    for pre in ("classpath*:", "classpath:"):
        if loc.startswith(pre):
            return pre, loc[len(pre):]
    if _SCHEME.match(loc) and not re.match(r"^[A-Za-z]:[\\/]", loc):
        return "other", loc
    return "", loc


def _lookup_key(loc: str, web: bool) -> str | None:
    """찾지 못한 위치를 경로 끝으로 찾을 때 쓸 경로를 반환한다. 패턴, 플레이스홀더, 다른 스킴이면 None이다.
    classpath 위치는 그 경로다. 웹 위치(``web``)는 앞의 ``WEB-INF/``를 떼고, ``WEB-INF/classes/``는 classpath로 본다.

    The key is also the classpath path the file is carried to, so the location still names it after the move."""
    loc = loc.strip()
    if not loc or "${" in loc or "*" in loc or "?" in loc:
        return None
    pre, rest = _split_prefix(loc)
    if pre == "other":
        return None
    p = _norm(rest.lstrip("/"))
    if p is None:
        return None
    if not pre and web:
        for head in ("WEB-INF/classes/", "WEB-INF/"):
            if p.startswith(head):
                p = p[len(head):]
                break
    return p or None


class _Resolver:
    """위치 문자열을 Spring과 같은 규칙으로 프로젝트의 파일에 맞춘다."""

    def __init__(self, tree: _Tree) -> None:
        self.tree = tree

    def _cp(self, path: str) -> list[str]:
        """classpath 경로나 패턴에 맞는 원본 파일을 모두 찾는다.
        맞는 파일이 없거나 쓸 수 없는 경로면 빈 목록이다.
        ``web.xml``, ``<import>``, properties의 위치였으면 경로 끝으로 한 번 더 찾는다. 그래도 없으면 찾지 못했다는 행을 남긴다."""
        p = _norm(path.lstrip("/"))
        if p is None:
            return []
        if "*" in p or "?" in p:
            rx = _ant(p)
            return sorted(f for cp, fs in self.tree.by_cp.items() if rx and rx.match(cp) for f in fs)
        return list(self.tree.by_cp.get(p, []))

    def _web(self, webapp: str | None, path: str) -> list[str]:
        """webapp 폴더 기준 경로나 패턴에 맞는 원본 파일을 찾는다.
        맞는 파일이 없거나 쓸 수 없는 경로면 빈 목록이다."""
        p = _norm(path.lstrip("/"))
        if p is None:
            return []
        if "*" in p or "?" in p:
            rx = _ant(p)
            return sorted(f for (w, wp), f in self.tree.by_web.items() if w == webapp and rx and rx.match(wp))
        hit = self.tree.by_web.get((webapp, p))
        return [hit] if hit else []

    def from_web(self, loc: str, webapp: str | None) -> tuple[list[str], str]:
        """web.xml에 쓰인 위치를 파일로 찾는다. 접두사가 없으면 webapp 루트 기준이다.
        ``webapp``이 None이면 webapp 루트가 없는 web.xml이고 접두사 없는 위치는 찾지 못한다."""
        loc = loc.strip()
        if not loc or "${" in loc:
            return [], "placeholder" if loc else "unresolved"
        pre, rest = _split_prefix(loc)
        if pre == "other":
            return [], "unresolved"
        hits = self._cp(rest) if pre else self._web(webapp, rest)
        return hits, ("ok" if hits else "unresolved")

    def from_file(self, loc: str, importer: str) -> tuple[list[str], str]:
        """``<import resource>``를 파일로 찾는다. 접두사가 없으면 가져오는 파일의 폴더 기준이다."""
        loc = loc.strip()
        if not loc or "${" in loc:
            return [], "placeholder" if loc else "unresolved"
        pre, rest = _split_prefix(loc)
        if pre == "other":
            return [], "unresolved"
        if pre:
            hits = self._cp(rest)
            return hits, ("ok" if hits else "unresolved")
        tail = rest.lstrip("/")
        cp = self.tree.cp_of(importer)
        if cp is not None:
            joined = _norm(posixpath.join(posixpath.dirname(cp), tail))
            hits = self._cp(joined) if joined else []
        else:
            w = self.tree.web_of(importer)
            if w is not None:
                joined = _norm(posixpath.join(posixpath.dirname(w[1]), tail))
                hits = self._web(w[0], joined) if joined else []
            else:
                joined = _norm(posixpath.join(posixpath.dirname(importer), tail))
                hits = [joined] if joined and joined in self.tree.fileset else []
        return hits, ("ok" if hits else "unresolved")

    def resource(self, loc: str) -> list[str]:
        """properties 위치를 파일로 찾는다. 접두사가 없으면 webapp에서 먼저 찾고 다음에 classpath에서 찾는다.
        ``${…}``는 아무 이름으로 보고 맞는 파일을 모두 반환한다."""
        loc = _PLACEHOLDER.sub("*", loc.strip())
        if not loc or "${" in loc:
            return []
        pre, rest = _split_prefix(loc)
        if pre == "other":
            return []
        if pre:
            return self._cp(rest)
        for w in self.tree.webapps:
            hits = self._web(w, rest)
            if hits:
                return hits
        return self._cp(rest)


# ---- 진입점 ---------------------------------------------------------------------------


def carry_context(src_root: Path, own: OwnCarry, fw: FrameworkTypes, datasource: DatasourceScan, *,
                  boot_module: str, taken: frozenset[str] = frozenset(),
                  rules: dict[str, Any] | None = None, app_package: str | None = None,
                  backup_words: Any = None, accounted: Any = ()) -> ContextCarry:
    """원본 트리의 빈 설정 파일과 그 파일이 가리키는 properties 파일을 옮길 내용으로 만든다.
    ``own``은 옮긴 클래스와 옮기지 않은 클래스다. ``taken``은 결과 프로젝트에 이미 있는 경로다.
    파일 경로는 출력 루트 기준이고 ``boot_module`` 아래다. 옮길 것이 없으면 빈 결과를 반환한다.
    예외를 던지지 않는다. 내부에서 실패하면 ``errors``에 남긴 빈 결과를 반환한다.
    표(``rules``)가 dict가 아니거나 표의 항목이 빠져 있으면 빠진 항목은 기본 표에서 읽는다.
    기본 표도 읽지 못하면 아무것도 옮기지 않고 ``errors``에 남긴다.
    ``app_package``는 생성한 애플리케이션 클래스의 패키지다. 그 아래 클래스는 그 애플리케이션의 스캔이 등록한다.
    None이면 모르는 것으로 보고 그 스캔을 세지 않는다.
    ``backup_words``는 백업 폴더로 볼 낱말 목록이다. None이면 기본 목록이다.
    ``accounted``는 전환의 다른 부분이 읽은 원본 파일의 경로다. classpath 폴더의 그 밖의 파일로 옮기지 않는다."""
    try:
        table = _complete_rules(rules)
        if table is None:
            reason = f"the context carry table {RULES_FILE} could not be read; no bean definition file was carried"
            return ContextCarry(errors=[reason])
        with cx.gc_paused():
            return _Carry(Path(src_root), own, fw, datasource, boot_module, taken, _Rules(table),
                          app_package=app_package, backup_words=backup_words, accounted=accounted).run()
    except Exception as e:  # noqa: BLE001 - 프로젝트 파일 때문에 전환 전체를 멈추지 않는다
        return ContextCarry(errors=[f"context carry stopped: {e.__class__.__name__}"])


# 그 밖의 파일 표(resources)의 항목. 빠진 항목은 기본 표에서 읽는다
RESOURCE_KEYS = ("excluded", "logging", "mapper_roots", "mapper_doctype_words", "mapper_extensions",
                 "maven_excluded_names", "maven_excluded_folders")
REQUIRED_KEYS = ("replaced", "web_layer", "kept_elements", "web_namespaces", "properties_beans", "message_beans",
                 "jndi", "limits", "resources")


def _complete_rules(rules: Any) -> dict[str, Any] | None:
    """받은 표에 빠진 항목을 기본 표로 채워 반환한다. 필요한데 기본 표를 읽지 못하면 None이다.

    A table without ``kept_elements`` would remove every placeholder and scan element, so a missing key is never
    read as "empty": it comes from the shipped file."""
    given = rules if isinstance(rules, dict) else {}
    res = given.get("resources")
    if all(k in given for k in REQUIRED_KEYS) and isinstance(res, dict) and all(k in res for k in RESOURCE_KEYS):
        return given
    default = load_context_rules()
    if not all(k in default for k in REQUIRED_KEYS):
        return None
    out = {**default, **{k: v for k, v in given.items() if k in REQUIRED_KEYS}}
    # 그 밖의 파일 표에 빠진 항목은 기본 표의 값을 쓴다. 적어 둔 항목은 빈 목록이어도 그대로 쓴다
    shipped = default.get("resources") if isinstance(default.get("resources"), dict) else {}
    mine = out.get("resources") if isinstance(out.get("resources"), dict) else {}
    out["resources"] = {**shipped, **mine}
    return out


class _Carry:
    """빈 설정 옮기기 한 번의 상태를 담는 클래스."""

    def __init__(self, root: Path, own: OwnCarry, fw: FrameworkTypes, ds: DatasourceScan, boot: str,
                 taken: frozenset[str], rules: _Rules, app_package: str | None = None,
                 backup_words: Any = None, accounted: Any = ()) -> None:
        """원본 폴더를 순회해 두고 옮기기에 쓸 상태를 준비한다. 인자는 ``carry_context``가 받은 값 그대로다.
        ``taken``은 다른 생성 단계가 이미 쓰기로 한 출력 경로다. 이 경로에는 옮기지 않는다."""
        self.root, self.own, self.fw, self.ds, self.rules = root, own, fw, ds, rules
        self.accounted = frozenset(str(a) for a in (accounted or ()))
        # 루트에서 닿지 않은 Spring 빈 설정 파일. not-declared 행을 남긴 파일이다
        self.unreached_beans: set[str] = set()
        # properties 옮기기가 다룬 원본 파일. 옮겼거나 행을 남긴 파일이다
        self.prop_seen: set[str] = set()
        self.app_package = app_package
        self.res_dir = posixpath.join(boot.strip("/"), "src/main/resources") if boot.strip("/") else "src/main/resources"
        self.used: set[str] = set(taken)
        self.result = ContextCarry()
        self.rows = self.result.rows
        self.tree = _Tree(root, rules, self.result.errors, ds_root=ds.bean_file or ds.info.source,
                          backup_words=backup_words)
        self.resolve = _Resolver(self.tree)
        self.files: dict[str, _File] = {}
        self.order = 0
        self.root_order: list[str] = []
        self.kept_datasource: _Decl | None = None
        # 경로 끝으로 찾은 파일과 옮겨 갈 classpath 경로
        self.placed: dict[str, str] = {}
        # 경로 끝으로 찾은 파일과 그 파일을 가리킨 위치. 결과에 옮긴 파일만 skipped 줄을 남긴다
        self.taken: list[tuple[str, str]] = []

    # ---- 행 -------------------------------------------------------------------------------

    def row(self, kind: str, name: str, why: str, *, cls: str = "", file: str = "", ref: str = "") -> None:
        """옮기지 않은 것 하나를 이유와 함께 결과에 남긴다. 보고서가 이 행으로 직접 확인할 목록을 만든다.
        인증 정보로 보이는 이름은 남기지 않고 정해진 문구로 바꾼다."""
        self.rows.append(LeftRow(kind=kind, name=_shown(name), why=why, cls=cls[:NAME_CAP], file=file,
                                 ref=_shown(ref)))

    # ---- 경로 끝으로 찾기 ---------------------------------------------------------------------

    def take(self, rel: str, key: str, location: str) -> None:
        """classpath, webapp 폴더 밖의 파일을 ``key`` 위치로 옮기기로 기록한다. ``place``가 이 기록으로 출력 경로를 정한다.
        ``location``은 설정에 쓰인 위치다. 어떤 위치 때문에 옮겼는지 보고서에 남긴다."""
        if rel in self.placed:
            return
        self.placed[rel] = key
        self.taken.append((rel, location))

    def _taken_lines(self) -> None:
        """경로 끝으로 찾아 결과에 옮긴 파일마다 skipped 줄을 한 번 남긴다. 옮기지 않은 파일은 줄을 남기지 않는다.

        A file found by its path and then not carried (a dispatcher file, a collision, a dropped empty file) keeps
        only its row; the row's ``file`` is its path in the tree."""
        written = set(self.result.sources.values())
        self.result.skipped = [BACKUP_WEB_XML_LINE.format(file=_shown(rel)) for rel in self.tree.backup_web_xmls]
        self.result.skipped += [TAKEN_LINE.format(file=_shown(rel), location=_shown(loc))
                               for rel, loc in self.taken if rel in written]

    def by_path(self, location: str, key: str | None) -> list[str]:
        """보통 방법으로 찾지 못한 위치를 경로 끝부분으로 한 번 더 찾는다.
        경로가 ``key``로 끝나는 파일이 하나뿐이면 그 파일을 옮기기로 기록하고 목록으로 반환한다.
        ``key``가 없거나, 그런 파일이 없거나 여럿이면 빈 목록이다. 이 방법으로도 위치를 찾지 못한 것이다."""
        if not key:
            return []
        rel = self.tree.by_path(key)
        if rel is None:
            return []
        self.take(rel, key, location)
        return [rel]

    def from_web(self, loc: str, webapp: str | None) -> list[str]:
        """web.xml의 위치를 찾는다. 기존 규칙으로 못 찾으면 경로 끝으로 한 번 더 찾는다."""
        hits, state = self.resolve.from_web(loc, webapp)
        if hits or state != "unresolved":
            return hits
        return self.by_path(loc, _lookup_key(loc, web=True))

    # ---- 파일 읽기 -------------------------------------------------------------------------

    def read(self, rel: str) -> _File:
        """빈 설정 XML 하나를 읽어 파싱한다. 같은 파일은 한 번만 읽는다.
        읽지 못했거나 루트가 ``<beans>``가 아니면 ``problem``에 이유가 있고 ``doc``은 None이다.
        웹 계층 요소나 빈이 있는 파일은 ``web``에 표시한다. 이 파일은 옮기지 않는다."""
        f = self.files.get(rel)
        if f is not None:
            return f
        self.order += 1
        f = self.files[rel] = _File(rel=rel, order=self.order)
        data, problem = cx.read_xml_bytes(self.tree.path(rel), self.rules.xml)
        if data is None:
            f.problem = problem
            return f
        doc, problem = cx.parse_xml(data, self.rules.xml)
        if doc is None:
            f.problem = problem
            return f
        if not cx.beans_root(doc):
            f.problem = "not-beans-root"
            return f
        f.doc = doc
        f.index = {id(el): i for i, el in enumerate(doc.elements)}
        if any(el.ns in self.rules.web_namespaces for el in doc.elements):
            f.web = "content"
        else:
            for el in _top_elements(doc):
                if el.local == "bean" and el.ns == doc.root.ns and self.rules.web_file_class(el.get("class").strip()):
                    f.web = "content"
                    break
        return f

    # ---- 루트 위치 -------------------------------------------------------------------------

    def _web_models(self) -> list[tuple[str, str | None, Any]]:
        """찾아 둔 ``web.xml``을 모두 읽어 (파일, webapp 폴더, 파싱 결과)로 반환한다. 어떤 빈 설정을 쓰는지 여기서 알아낸다.
        ``WEB-INF`` 밖의 ``web.xml``은 webapp 폴더가 None이다. 읽지 못한 파일은 오류로 남기고 건너뛴다."""
        out = []
        for rel in self.tree.web_xmls:
            data = _read_capped(self.tree.path(rel), WEB_XML_BYTES)
            if data is None:
                self.result.errors.append(f"{rel}: could not be read; the contexts it declares were not looked at")
                continue
            try:
                text = data.decode(pom_encoding(data), "replace")
            except LookupError:
                text = data.decode("utf-8", "replace")
            webapp = rel[:-len("WEB-INF/web.xml")].rstrip("/") if _standard_web_xml(rel) else None
            out.append((rel, webapp, parse_web_xml(text, rel)))
        return out

    def _spring_file(self, rel: str) -> bool:
        """스프링 빈 설정 XML이면 True를 반환한다. 이름이 아니라 루트 요소를 보고 판단한다."""
        if not rel.lower().endswith(".xml"):
            return False
        # 앞부분만 읽어 본다. 큰 파일도 앞부분으로 판단한다
        data = _read_capped(self.tree.path(rel), SNIFF_BYTES, head=True)
        return data is not None and _sniff_beans(data)

    def roots(self) -> tuple[list[tuple[str, str, str]], list[tuple[str, str]]]:
        """루트 위치에서 찾은 파일과 dispatcher가 선언한 파일을 반환한다. 찾지 못한 위치는 행으로 남긴다.
        첫 목록은 (파일, 쓰인 위치, 선언한 파일)이다."""
        found: list[tuple[str, str, str]] = []
        web_files: list[tuple[str, str]] = []
        declared = False
        norules = _NoRules()
        for rel, webapp, model in self._web_models():
            dispatchers = webplan.dispatcher_servlets(model, norules)
            dispatcher_names = {name for name, _loc in dispatchers}
            for _servlet, loc in dispatchers:
                hits = self.from_web(loc, webapp)
                web_files += [(h, rel) for h in hits]
            locs: list[str] = []
            if CONTEXT_PARAM in model.context_params:
                locs = [x for x in _SPLIT.split(model.context_params[CONTEXT_PARAM]) if x]
            elif any(str(cls).strip().endswith(LOADER_SUFFIX) for cls in model.listeners):
                locs = [DEFAULT_ROOT]
            # 다른 param-value가 Spring 빈 설정 파일을 가리키면 그 파일도 루트로 본다
            others: list[str] = []
            for key, value in model.context_params.items():
                if key != CONTEXT_PARAM:
                    others += [x for x in _SPLIT.split(value or "")]
            for s in model.servlets:
                if s.name not in dispatcher_names:
                    others += [x for v in s.init_params.values() for x in _SPLIT.split(v or "")]
            for flt in model.filters:
                others += [x for v in flt.init_params.values() for x in _SPLIT.split(v or "")]
            for loc in locs:
                declared = True
                hits = self.from_web(loc, webapp)
                if not hits:
                    self.row(KIND_CONTEXT, loc, "unresolved", file=rel)
                found += [(h, loc, rel) for h in hits]
            for token in others:
                if not token.lower().endswith(".xml") or "${" in token:
                    continue
                hits, _state = self.resolve.from_web(token, webapp)
                hits = [h for h in hits if self._spring_file(h) and h not in {w for w, _ in web_files}]
                if hits:
                    declared = True
                    found += [(h, token, rel) for h in hits]
        if not declared:
            found += self._fallback_roots()
        return found, web_files

    def _fallback_roots(self) -> list[tuple[str, str, str]]:
        """``web.xml``이 루트 빈 설정을 선언하지 않았을 때 대신 쓸 파일을 찾는다. ``roots``와 같은 형식으로 반환한다.
        데이터소스를 찾은 설정 파일이 먼저다. 없으면 기본 위치의 ``applicationContext.xml``을 쓴다.
        둘 다 없으면 빈 목록이다."""
        ds = self.ds.bean_file or self.ds.info.source
        if ds and ds in self.tree.fileset and ds.lower().endswith(".xml") and self._spring_file(ds):
            return [(ds, ds, "")]
        out = []
        for rel in self.tree.files:
            cp, w = self.tree.cp_of(rel), self.tree.web_of(rel)
            named = cp == ROOT_NAME or (w is not None and w[1] == "WEB-INF/" + ROOT_NAME)
            if named and self._spring_file(rel):
                out.append((rel, rel, ""))
        return out

    # ---- 따라가기 --------------------------------------------------------------------------

    def follow(self, starts: list[str], web: bool) -> None:
        """파일과 그 파일이 가져오는 파일을 모두 읽는다. ``web``이면 서블릿 컨텍스트로 표시한다."""
        todo = list(starts)
        seen: set[str] = set()
        while todo:
            rel = todo.pop(0)
            if rel in seen:
                continue
            seen.add(rel)
            if len(self.files) >= self.rules.max_files and rel not in self.files:
                self.result.errors.append(f"more than {self.rules.max_files} bean definition files are reached; "
                                          "the rest was not read")
                break
            f = self.read(rel)
            if web:
                if f.root:
                    continue
                f.web = "servlet"
            else:
                f.root = True
            if f.doc is None:
                continue
            if not f.decls:
                self.declare(f)
            for imp in f.imports:
                todo += [t for t in imp.targets if t not in seen]

    def declare(self, f: _File) -> None:
        """파일의 최상위 요소를 선언으로 만든다. ``<import>``는 가리키는 파일도 찾는다."""
        doc = f.doc
        assert doc is not None
        rns = doc.root.ns
        for el in _top_elements(doc):
            if el.ns == rns and el.local in _STANDARD_KEPT:
                if el.local == "bean":
                    d = _Decl(f, el, "bean", names=_bean_names(el), cls=el.get("class").strip())
                elif el.local == "alias":
                    alias = el.get("alias").strip()
                    d = _Decl(f, el, "alias", names=[alias] if alias else [])
                    target = _clean(el.get("name"))
                    d.refs = [target] if target else []
                elif el.local == "import":
                    d = _Decl(f, el, "import", row_kind=KIND_CONTEXT)
                    written = el.get("resource")
                    hits, state = self._import_hits(written, f.rel)
                    if state == "ok" and ("*" in written or "?" in written):
                        state = "pattern"
                    f.imports.append(_Import(d, written, hits, state))
                else:
                    d = _Decl(f, el, "kept")
            elif el.ns == JEE_NS and el.local == "jndi-lookup":
                d = _Decl(f, el, "bean", names=[el.get("id").strip()] if el.get("id").strip() else [],
                          cls=JNDI_CLASS)
            elif self.rules.kept_element(el):
                d = _Decl(f, el, "kept", names=[el.get("id").strip()] if el.get("id").strip() else [])
            else:
                d = _Decl(f, el, "removed", names=[el.get("id").strip()] if el.get("id").strip() else [],
                          keep=False, why="not-carried", row_kind=KIND_ELEMENT)
            if d.kind in ("bean", "kept"):
                d.refs, d.parents = _refs_of(el)
            f.decls.append(d)

    def _import_hits(self, written: str, importer: str) -> tuple[list[str], str]:
        """``<import resource>``를 찾는다. 기존 규칙으로 못 찾으면 옮긴 뒤의 위치를 경로 끝으로 한 번 더 찾는다.

        After the move every carried file is on the boot module's classpath, so a relative import names the path
        beside the importer's classpath path. An importer that was itself taken by its path keeps its relative
        imports exact: a file the tree-relative rule finds outside every root is carried beside it."""
        hits, state = self.resolve.from_file(written, importer)
        pre, rest = _split_prefix(written.strip())
        base = self._placed_dir(importer)
        if hits:
            if not pre and importer in self.placed:
                key = _norm(posixpath.join(base or "", rest.strip().lstrip("/")))
                for h in hits:
                    if key and not self.tree.held(h):
                        self.take(h, key, written)
            return hits, state
        if state != "unresolved":
            return hits, state
        if pre:
            key = _lookup_key(written, web=False)
        elif base is None:
            return hits, state
        else:
            key = None if ("*" in rest or "?" in rest) else _norm(posixpath.join(base, rest.strip().lstrip("/")))
        found = self.by_path(written, key)
        return found, ("ok" if found else state)

    def _placed_dir(self, rel: str) -> str | None:
        """파일이 옮겨 갈 classpath 경로의 폴더를 반환한다. 옮겨 갈 곳을 모르면 None이다."""
        if rel in self.placed:
            return posixpath.dirname(self.placed[rel])
        cp = self.tree.cp_of(rel)
        if cp is not None:
            return posixpath.dirname(cp)
        w = self.tree.web_of(rel)
        if w is not None:
            return posixpath.dirname(w[1].removeprefix("WEB-INF/"))
        return None

    # ---- 배치 -----------------------------------------------------------------------------

    def place(self, rel: str, allow_prefix: bool) -> tuple[str, str, str]:
        """원본 파일이 옮겨 갈 곳을 정해 (출력 경로, 새 classpath 경로, 빈 문자열)로 반환한다. 정한 경로는 다시 쓰지 않는다.
        ``WEB-INF`` 아래 파일은 ``WEB-INF/``를 뗀 classpath 경로로 옮긴다.
        webapp 폴더의 파일은 같은 경로가 이미 있으면 ``allow_prefix``가 True일 때만 이름 앞에 ``webinf-``를 붙여 옮긴다.
        classpath 폴더의 파일은 같은 경로가 이미 있으면 옮기지 않는다.
        옮길 수 없으면 경로 둘은 빈 문자열이고 세 번째 값이 이유다. 호출하는 쪽이 그 이유로 행을 남긴다."""
        key = self.placed.get(rel)
        if key is not None:
            # 경로 끝으로 찾은 파일은 위치가 가리키는 곳으로 옮긴다
            out = posixpath.join(self.res_dir, key)
            if out in self.used:
                return "", "", "collision"
            self.used.add(out)
            return out, key, ""
        cp = self.tree.cp_of(rel)
        if cp is not None:
            out = posixpath.join(self.res_dir, cp)
            if out in self.used:
                return "", "", "collision"
            self.used.add(out)
            return out, cp, ""
        w = self.tree.web_of(rel)
        if w is None:
            return "", "", "unresolved"
        under = w[1].removeprefix("WEB-INF/")
        d, name = posixpath.split(under)
        cand, i = under, 1
        while posixpath.join(self.res_dir, cand) in self.used:
            if not allow_prefix:
                return "", "", "collision"
            prefix = "webinf-" if i == 1 else f"webinf{i}-"
            cand = posixpath.join(d, prefix + name) if d else prefix + name
            i += 1
        out = posixpath.join(self.res_dir, cand)
        self.used.add(out)
        return out, cand, ""

    # ---- 실행 -----------------------------------------------------------------------------

    def run(self) -> ContextCarry:
        """빈 설정 옮기기 전체를 순서대로 실행하고 결과를 반환한다. 파일은 쓰지 않는다. 쓸 내용만 결과에 담는다.
        1. ``web.xml``이 선언한 루트 파일에서 시작해 import를 따라간다
        2. 파일마다 옮길 곳을 정한다. 읽지 못한 파일과 웹 계층 파일은 행으로 남긴다
        3. 옮길 수 없는 빈과 그 빈을 쓰는 빈을 뺀다
        4. 빈 설정, properties, classpath의 그 밖의 파일을 결과에 담는다"""
        found, web_files = self.roots()
        starts: list[str] = []
        for rel, _loc, _by in found:
            if rel not in starts:
                starts.append(rel)
        self.follow(starts, web=False)
        self.follow([w for w, _ in web_files], web=True)
        reached = sorted(self.files.values(), key=lambda f: f.order)
        for f in reached:
            if f.doc is None:
                self.row(KIND_CONTEXT, f.rel, "unreadable", file=f.rel)
            elif f.web:
                self.row(KIND_CONTEXT, f.rel, "web-layer", file=f.rel)
            else:
                out, cp, why = self.place(f.rel, allow_prefix=True)
                if why:
                    self.row(KIND_CONTEXT, f.rel, why, file=f.rel)
                else:
                    f.out, f.cp, f.carried = out, cp, True
        carried = [f for f in reached if f.carried]
        self._not_declared()
        if carried:
            decls = [d for f in carried for d in f.decls]
            self._imports(carried)
            self._bean_rules(decls)
            self._cascade(decls)
            self._decl_rows(decls)
            kept = self.kept_datasource
            if kept is not None and kept.keep:
                self.result.datasource_kept = {"name": kept.names[0] if kept.names else "", "file": kept.file.rel}
            carried = self._drop_empty(carried)
            prop_edits = self._properties(carried, [d for f in carried for d in f.decls])
            self._outputs(carried, prop_edits)
            self.result.imports = [f"classpath:{f.cp}" for f in self._tops(carried)]
            self._not_scanned(carried)
        else:
            self._not_scanned([])
        # 빈 설정 파일과 properties 파일 뒤에 classpath 폴더의 그 밖의 파일을 옮긴다
        from .rescarry import carry_resources
        carry_resources(self)
        self._taken_lines()
        c = self.result.counts
        c.setdefault("context_files", len(carried))
        c["beans"] = sum(1 for f in carried for d in f.decls if d.kind == "bean" and d.keep
                         and d.el.local == "bean")
        c.setdefault("properties", 0)
        c.setdefault("aliases", 0)
        return self.result

    # ---- 가져오기 --------------------------------------------------------------------------

    def _imports(self, carried: list[_File]) -> None:
        """옮긴 파일의 ``<import>``를 정리한다. 가리키는 파일을 옮기지 않으면 그 요소를 뺀다."""
        for f in carried:
            for imp in f.imports:
                d = imp.decl
                if imp.state in ("placeholder", "unresolved"):
                    d.keep, d.why = False, "unresolved"
                    self.row(KIND_CONTEXT, imp.written, "unresolved", file=f.rel)
                    continue
                if imp.state == "pattern":
                    continue
                if not any(self.files[t].carried for t in imp.targets if t in self.files):
                    # 가리키는 파일에는 이미 행이 있다. 요소만 뺀다
                    d.keep, d.why, d.row_kind = False, "", ""

    def _has_content(self, f: _File) -> bool:
        """옮긴 뒤에도 하는 일이 있는 선언이 파일에 남아 있으면 True를 반환한다.
        남은 빈, 남긴 별칭, 남은 이름공간 요소와 ``<alias>``, 옮기는 파일을 가져오는 ``<import>``가 그렇다."""
        for d in f.decls:
            # 대신 쓰는 빈의 별칭은 다른 파일의 참조를 풀어 준다
            if d.aliases:
                return True
            if not d.keep or (d.kind == "kept" and d.el.local == "description"):
                continue
            if d.kind == "import":
                imp = next((i for i in f.imports if i.decl is d), None)
                if imp is None or not any(self.files[t].carried for t in imp.targets if t in self.files):
                    continue
            return True
        return False

    def _drop_empty(self, carried: list[_File]) -> list[_File]:
        """남는 선언도 남긴 별칭도 없는 파일은 옮기지 않고, 그 파일을 가져오던 ``<import>``도 뺀다.
        더 바뀌지 않을 때까지 반복한다. 빠진 빈마다 이미 행이 있으므로 파일에는 행을 남기지 않는다."""
        changed = True
        while changed:
            changed = False
            for f in carried:
                if not f.carried or self._has_content(f):
                    continue
                f.carried = False
                self.used.discard(f.out)
                changed = True
            for f in carried:
                for imp in f.imports:
                    d = imp.decl
                    if d.keep and imp.state == "ok" and not any(
                            self.files[t].carried for t in imp.targets if t in self.files):
                        d.keep, d.why, d.row_kind = False, "", ""
                        changed = True
        return [f for f in carried if f.carried]

    def _tops(self, carried: list[_File]) -> list[_File]:
        """애플리케이션 클래스가 불러올 파일을 반환한다. 옮긴 다른 파일이 가져오지 않는 루트 파일이다."""
        edges: dict[str, list[str]] = {}
        imported: set[str] = set()
        for f in carried:
            for imp in f.imports:
                if not imp.decl.keep:
                    continue
                for t in imp.targets:
                    tf = self.files.get(t)
                    if tf is not None and tf.carried:
                        edges.setdefault(f.rel, []).append(t)
                        imported.add(t)
        tops = [f for f in carried if f.rel not in imported]
        reach: set[str] = set()

        def visit(start: str) -> None:
            todo = [start]
            while todo:
                cur = todo.pop()
                if cur in reach:
                    continue
                reach.add(cur)
                todo += edges.get(cur, [])

        for f in tops:
            visit(f.rel)
        # 서로 가져오는 파일만 남은 고리는 처음 읽은 파일을 불러온다
        for f in carried:
            if f.rel not in reach:
                tops.append(f)
                visit(f.rel)
        return tops

    # ---- 빈 규칙 ---------------------------------------------------------------------------

    def _class_of(self, el: cx.XmlElement, by_name: dict[str, cx.XmlElement]) -> str:
        """빈의 클래스를 반환한다. ``class``가 없으면 ``parent`` 빈을 따라 올라가며 찾는다.
        찾지 못하면 빈 문자열이다. 클래스를 모르는 빈에는 클래스 규칙을 적용하지 않는다."""
        cur, depth = el, 0
        while cur is not None and depth < self.rules.max_depth:
            cls = cur.get("class").strip()
            if cls:
                return cls
            parent = _clean(cur.get("parent"))
            cur = by_name.get(parent) if parent else None
            depth += 1
        return ""

    def _class_rule(self, cls: str) -> tuple[str, str, _Family | None] | None:
        """빈의 클래스만 보고 빼야 하는 빈인지 정한다. 빼야 하면 (이유, 이유가 가리키는 이름, 묶음)을 반환한다.
        - ``replaced``: 생성한 프로젝트가 대신 제공한다. 이때만 묶음이 있다
        - ``web-layer``: 웹 계층 클래스다
        - ``class-left``: 원본 프로젝트의 클래스인데 옮기지 못했다
        - ``framework-class``: 결과에 없는 프레임워크의 클래스다
        None이면 클래스에서 뺄 이유를 찾지 못한 것이다. 클래스를 모르는 빈도 None이다."""
        if not cls:
            return None
        family = self.rules.family(cls)
        if family is not None:
            return "replaced", family.stands_in, family
        if self.rules.web(cls):
            return "web-layer", cls, None
        outer = cls.split("$", 1)[0]
        if self.own.is_own(outer):
            return ("class-left", outer, None) if self.own.left_row(outer) is not None else None
        if self.fw.owns(cls):
            return "framework-class", cls, None
        return None

    def _is_chosen(self, d: _Decl, el: cx.XmlElement) -> bool:
        """데이터소스 단계가 고른 선언이면 True를 반환한다. application.yml에 옮겼는지는 따지지 않는다."""
        ds = self.ds
        if not ds.bean_file or d.file.rel != ds.bean_file:
            return False
        if ds.bean_ordinal >= 0:
            return d.file.index.get(id(el), -1) == ds.bean_ordinal
        return bool(ds.bean_id) and ds.bean_id in _bean_names(el)

    def _bean_rules(self, decls: list[_Decl]) -> None:
        """옮길 파일의 빈마다 남길지 뺄지 정해 ``keep``, ``why``, ``ref``에 적용한다.
        빈의 클래스, 안쪽 빈의 클래스, 속성 값에 든 클래스 이름을 차례로 본다. 데이터소스는 따로 먼저 정한다.
        생성한 프로젝트가 대신 제공하는 빈은 뺀다. 대신할 빈의 이름이 규칙에 있으면 같은 묶음의 첫 빈 이름을 별칭으로 남긴다.
        그 이름을 쓰는 다른 빈이 깨지지 않게 한다."""
        by_name: dict[str, cx.XmlElement] = {}
        for d in decls:
            if d.kind == "bean":
                for n in d.names:
                    by_name.setdefault(n, d.el)
        for d in decls:
            if d.kind == "bean" and d.el.local == "bean":
                d.cls = self._class_of(d.el, by_name)
        ds_family = next((f for f in self.rules.families if f.name == self.rules.jndi_family), None)
        done = self._datasource_rule(decls, ds_family)
        first_of: set[str] = set()
        for d in decls:
            if d.kind != "bean" or id(d) in done or d.cls in self.rules.jndi_classes:
                continue
            hit = self._class_rule(d.cls)
            if hit is not None and hit[2] is ds_family and ds_family is not None:
                # 데이터소스 묶음은 위에서 정했다. 여기 오는 것은 남길 선언이다
                continue
            if hit is not None:
                d.keep, d.why, d.ref = False, hit[0], hit[1]
                family = hit[2]
                if family is not None and family.alias:
                    d.stand_in = family.alias
                    if family.name not in first_of:
                        first_of.add(family.name)
                        d.aliases = [n for n in d.names if n != family.alias]
                continue
            # 안쪽 빈이 빠지면 바깥 빈도 함께 뺀다. 안쪽 데이터소스는 빈으로 등록되지 않으므로 그대로 둔다
            for inner in _descendants(d.el):
                if inner is d.el or inner.local != "bean" or inner.ns != d.el.ns:
                    continue
                ihit = self._class_rule(self._class_of(inner, by_name))
                if ihit is not None and not (ds_family is not None and ihit[2] is ds_family):
                    d.keep, d.why, d.ref = False, ihit[0], ihit[1]
                    break
            if d.keep and d.el.local == "bean":
                vhit = self._value_rule(d)
                if vhit is not None:
                    d.keep, d.why, d.ref = False, vhit[0], vhit[1]

    def _value_rule(self, d: _Decl) -> tuple[str, str] | None:
        """빈 정의 안의 값이 결과에 없는 클래스를 가리키면 (이유, 그 클래스)를 반환한다. 없으면 None이다.
        옮기지 않은 클래스는 ``class-left``, 프레임워크 타입은 ``framework-class``다. 문서 순서로 처음 찾은 것을 쓴다.

        Values: attributes without a prefix other than ``class``, ``parent`` and the reference attributes, ``p:`` /
        ``c:`` attributes that are not ``-ref``, and the text of ``<value>``, ``<prop>`` and ``<entry>``, inner beans
        included. A value with a placeholder or SpEL is skipped; the rest is split like a name list, and the value is
        judged only when every token is a whole qualified type name whose last segment starts with an upper-case
        letter (a package name such as a ``basePackage`` value is no type, a sentence that mentions a type is no
        value naming it). A family or web class named by a value is no hit."""
        doc = d.file.doc
        assert doc is not None
        for cur in _descendants(d.el):
            values: list[str] = []
            for a in cur.attrs:
                if a.qname.startswith("xmlns"):
                    continue
                if a.ns in (cx.P_NS, cx.C_NS):
                    if not a.local.endswith("-ref"):
                        values.append(a.value)
                    continue
                if a.prefix or a.local in _NOT_VALUES or (a.local in ("bean", "local")
                                                          and cur.local in _NAME_REF_ELEMENTS):
                    continue
                values.append(a.value)
            if cur.local in ("value", "prop", "entry") and not cur.children:
                text, plain = cx.element_text(doc, cur)
                if plain:
                    values.append(text)
            for value in values:
                if "${" in value or "#{" in value:
                    continue
                # 모든 조각이 클래스 이름인 값만 본다. 다른 단어가 섞인 글은 클래스를 가리키는 값이 아니다
                tokens = [t for t in _SPLIT.split(value) if t]
                if not tokens or not all(_TYPE_NAME.match(t) for t in tokens):
                    continue
                for token in tokens:
                    hit = self._type_hit(token)
                    if hit is not None:
                        return hit
        return None

    def _type_hit(self, token: str) -> tuple[str, str] | None:
        """속성 값에 든 클래스 이름이 결과에 없는 클래스를 가리키면 (이유, 클래스 이름)을 반환한다. 그 빈은 빼야 한다.
        옮기지 못한 원본 클래스는 ``class-left``, 프레임워크 클래스는 ``framework-class``다.
        그 밖의 값은 None이고, 이 값 때문에 빈을 빼지는 않는다."""
        if not _TYPE_NAME.match(token):
            return None
        head = token
        while "." in head:
            outer = head.split("$", 1)[0]
            if self.own.is_own(outer):
                return ("class-left", outer) if self.own.left_row(outer) is not None else None
            head = head.rsplit(".", 1)[0]
        if self.rules.family(token) is not None or self.rules.web(token):
            return None
        return ("framework-class", token) if self.fw.owns(token) else None

    def _datasource_rule(self, decls: list[_Decl], ds_family: _Family | None) -> set[int]:
        """결과에 데이터소스가 정확히 하나 남도록 데이터소스 선언을 정하고, 정한 선언의 id 집합을 반환한다.
        application.yml에 DB 연결이 있으면 데이터소스 단계가 고른 선언을 빼고 별칭을 남긴다.
        없으면 프로젝트가 연결하는 선언 하나를 그대로 두고 ``datasource_kept``에 남긴다.
        그 선언이 JNDI 조회면 남기지 않고 ``spring.datasource`` 설정으로 대신한다고 기록한다.
        나머지 데이터소스 선언은 ``other-datasource``로 뺀다.

        Spring Boot creates its own datasource, and the beans that depend on a single datasource (transaction
        manager, JdbcTemplate, MyBatis session factory), only when exactly one ``DataSource`` bean exists; a second
        definition beside the one of application.yml would switch that off. So a definition is ``replaced`` only
        when application.yml holds the replacement (``info.configured``, ``ref`` = ``application.yml``). Without it the
        primary is the definition the datasource step chose (a JNDI lookup only with evidence, ``_jndi_datasource``),
        else the first datasource-family definition in file order. A primary that is not a JNDI lookup stays as
        written and is recorded in ``datasource_kept``. A JNDI primary cannot work on the embedded Tomcat, so it is
        removed like the configured case with ``ref`` = ``spring.datasource`` (what the requester fills) and nothing
        is recorded. Every other one is ``other-datasource`` with no related name and no alias. Inner
        beans are never registered as beans, so an inner datasource is not counted here."""
        as_datasource = self._datasource_uses(decls)
        jndi = self.rules.jndi_classes

        def is_datasource(d: _Decl) -> bool:
            if d.cls in jndi:
                return ds_family is not None and self._jndi_datasource(d, as_datasource)
            if self._is_chosen(d, d.el):
                return True
            return ds_family is not None and ds_family.matches(d.cls)

        found = [d for d in decls if d.kind == "bean" and is_datasource(d)]
        chosen = next((d for d in found if self._is_chosen(d, d.el)), None)
        configured = self.ds.info.configured
        primary = chosen if configured else (chosen or (found[0] if found else None))
        # JNDI 조회는 내장 Tomcat에서 동작하지 않는다. 남기지 않고 spring.datasource 설정으로 대신한다
        if configured:
            replaced_by = "application.yml"
        elif primary is not None and primary.cls in jndi:
            replaced_by = "spring.datasource"
        else:
            replaced_by = ""
        for d in found:
            if d is primary and replaced_by:
                d.keep, d.why, d.ref = False, "replaced", replaced_by
                d.stand_in = "dataSource"
                d.aliases = [n for n in d.names if n != d.stand_in]
            elif d is primary:
                self.kept_datasource = d
            else:
                d.keep, d.why, d.ref = False, "other-datasource", ""
                if replaced_by:
                    # 대신 쓰는 데이터소스가 dataSource라는 이름으로 등록된다
                    d.stand_in = "dataSource"
        return {id(d) for d in found}

    def _datasource_uses(self, decls: list[_Decl]) -> set[str]:
        """데이터소스로 쓰이는 빈 이름을 반환한다.
        ``dataSource``라는 속성이나 생성자 인수로 넘기는 이름과 대신 쓰는 빈 묶음의 빈이 가리키는 이름이다."""
        out: set[str] = set()
        for d in decls:
            if d.kind not in ("bean", "kept"):
                continue
            if d.cls and d.cls not in self.rules.jndi_classes and self.rules.family(d.cls) is not None:
                out.update(d.refs)
            for el in _descendants(d.el):
                for a in el.attrs:
                    if a.ns in (cx.P_NS, cx.C_NS) and a.local == "dataSource-ref" and _clean(a.value):
                        out.add(_clean(a.value))
                if el.local in ("property", "constructor-arg") and el.get("name") == "dataSource":
                    ref = _clean(el.get("ref"))
                    for ch in el.children:
                        if ch.local == "ref":
                            ref = ref or _clean(ch.get("bean") or ch.get("local"))
                    if ref:
                        out.add(ref)
        return out

    def _jndi_datasource(self, d: _Decl, as_datasource: set[str]) -> bool:
        """JNDI 조회 빈이 데이터소스라는 근거가 있으면 True를 반환한다.
        기대 타입이 ``javax.sql.DataSource``이거나, JNDI 이름에 ``jdbc``가 있거나, 데이터소스로 넘겨지는 경우다."""
        el = d.el
        values: dict[str, str] = {a.local: a.value.strip() for a in el.attrs if not a.prefix}
        for p in el.children:
            if p.local == "property" and p.get("name"):
                v = p.get("value")
                if not v:
                    v = next((cx.element_text(d.file.doc, ch)[0] for ch in p.children if ch.local == "value"), "")
                values[p.get("name")] = v.strip()
        for key in ("expected-type", "expectedType", "proxy-interface", "proxyInterface"):
            if values.get(key) in self.rules.jndi_types:
                return True
        name = (values.get("jndi-name") or values.get("jndiName") or "").lower()
        if any(w in name for w in self.rules.jndi_words):
            return True
        return any(n in as_datasource for n in d.names)

    # ---- 연쇄 제거 -------------------------------------------------------------------------

    def _cascade(self, decls: list[_Decl]) -> None:
        """빠진 빈을 가리키는 선언을 더 바뀌지 않을 때까지 뺀다. 작업 목록으로 한 번씩만 본다."""
        kept: dict[str, int] = {}
        total: dict[str, int] = {}
        referrers: dict[str, list[_Decl]] = {}
        heirs: dict[str, list[_Decl]] = {}
        provided: set[str] = set()
        for d in decls:
            for n in d.names:
                total[n] = total.get(n, 0) + 1
                if d.keep:
                    kept[n] = kept.get(n, 0) + 1
            for r in d.refs:
                referrers.setdefault(r, []).append(d)
            for r in d.parents:
                heirs.setdefault(r, []).append(d)
            if not d.keep and d.stand_in:
                # 생성한 프로젝트가 같은 이름의 빈을 제공한다
                provided.add(d.stand_in)
                provided.update(d.aliases)
        todo = [n for n in total if kept.get(n, 0) == 0]
        # 어느 정의도 선언하지 않은 이름을 옮기지 않은 클래스가 어노테이션으로 등록했다면 그 이름도 없어진 것이다
        # 대신 쓰는 빈의 이름(transactionManager 등)은 Spring Boot가 직접 등록하므로 옮기지 않은 클래스의 이름으로 보지 않는다
        boot_names = {f.alias for f in self.rules.families if f.alias}
        todo += [n for n in sorted(set(referrers) | set(heirs))
                 if n not in total and n not in provided and n not in boot_names and n in self.own.left_beans]
        while todo:
            name = todo.pop()
            # 부모 빈 정의가 없어지면 대신 쓰는 빈이 있어도 물려받을 정의가 없다
            users = list(heirs.get(name, ()))
            if name not in provided:
                users += referrers.get(name, ())
            for d in users:
                if not d.keep:
                    continue
                d.keep, d.why, d.ref = False, "refers-to-left", name
                for n in d.names:
                    kept[n] -= 1
                    if kept[n] == 0:
                        todo.append(n)

    def _decl_rows(self, decls: list[_Decl]) -> None:
        """빼기로 한 빈과 요소마다 행을 남기고, 별칭으로 남긴 이름의 수를 센다."""
        for d in decls:
            if d.keep or not d.row_kind or d.why == "unresolved":
                continue
            file = d.file.rel
            if d.row_kind == KIND_ELEMENT:
                self.row(KIND_ELEMENT, d.el.qname, "not-carried", file=file)
            else:
                self.row(KIND_BEAN, d.label, d.why, cls=d.cls, file=file, ref=d.ref)
            if d.aliases:
                self.result.counts["aliases"] = self.result.counts.get("aliases", 0) + len(d.aliases)

    # ---- properties -----------------------------------------------------------------------

    def _properties(self, carried: list[_File], decls: list[_Decl]) -> dict[str, list[SpanEdit]]:
        """남는 빈과 요소가 가리키는 properties 파일을 옮긴다. 값은 바이트 그대로 옮기고 어떤 행에도 쓰지 않는다.
        옮긴 뒤 위치가 달라진 파일은 XML의 값도 고쳐야 한다. 그 편집을 XML 파일별로 모아 반환한다.
        못 옮긴 파일은 행이나 오류로 남긴다."""
        edits: dict[str, list[SpanEdit]] = {}
        moved: dict[str, str] = {}              # 원본 파일과 새 classpath 경로
        carried_props: list[str] = []

        def carry(rel: str, allow_prefix: bool) -> str:
            if rel in moved:
                return moved[rel]
            self.prop_seen.add(rel)
            out, cp, why = self.place(rel, allow_prefix)
            if why:
                self.row(KIND_PROPERTY, rel, why, file=rel)
                moved[rel] = ""
                return ""
            moved[rel] = cp
            data = _read_capped(self.tree.path(rel), self.rules.max_properties)
            if data is None:
                self.used.discard(out)
                self.result.errors.append(f"{rel}: larger than {self.rules.max_properties} bytes or unreadable; "
                                          "not carried")
                moved[rel] = ""
                return ""
            # 프로젝트의 파일이므로 바이트를 그대로 옮긴다. 값은 어떤 행에도 쓰지 않는다
            self.result.files.append(CarriedBytes(path=out, text=data.decode("latin-1"), data=data))
            self.result.sources[out] = rel
            carried_props.append(rel)
            return cp

        for src in self._prop_sources(decls):
            f, doc = src.file, src.file.doc
            assert doc is not None
            tokens = _LIST_SEP.split(src.value)
            changed = False
            for i in range(0, len(tokens), 2):
                tok = tokens[i].strip()
                if not tok:
                    continue
                new = self._prop_token(tok, src, carry)
                if new is not None and new != tok:
                    tokens[i] = tokens[i].replace(tok, new)
                    changed = True
            if not changed:
                continue
            value = "".join(tokens)
            if src.attr is not None:
                edits.setdefault(f.rel, []).append(SpanEdit(src.attr.vstart, src.attr.vend,
                                                            cx.xml_attr_bytes(value, doc.encoding)))
            elif src.el is not None:
                esc = value.replace("&", "&amp;").replace("<", "&lt;").encode(doc.encoding, "xmlcharrefreplace")
                edits.setdefault(f.rel, []).append(SpanEdit(src.el.tag_end, src.el.close_start, esc))
        self.result.counts["properties"] = len(carried_props)
        return edits

    def _prop_token(self, tok: str, src: _PropSource, carry) -> str | None:
        """위치 하나를 옮기고 새 위치를 반환한다. 고칠 필요가 없으면 None이다."""
        if src.bundle:
            return self._bundle_token(tok, src, carry)
        hits = [h for h in self.resolve.resource(tok) if h.lower().endswith(".properties")]
        if not hits:
            # properties 위치만 경로 끝으로 찾는다. 다른 파일을 properties로 옮기지 않는다
            key = _lookup_key(tok, web=True) if tok.lower().endswith(".properties") else None
            hits = self.by_path(tok, key)
        if not hits:
            if not src.ignore_missing:
                self.row(KIND_PROPERTY, tok, "file-missing", file=src.file.rel)
            return None
        pre, rest = _split_prefix(tok)
        if "${" in tok:
            cps = [carry(h, allow_prefix=False) for h in hits]
            path = rest.lstrip("/")
            # 플레이스홀더가 든 webapp 위치는 WEB-INF를 뗀 classpath 위치로 바꾼다
            if (not pre and all(cps) and path.startswith("WEB-INF/")
                    and all(self.tree.cp_of(h) is None for h in hits)):
                return "classpath:" + path[len("WEB-INF/"):]
            return None
        cps = [carry(h, allow_prefix=len(hits) == 1) for h in hits]
        if len(hits) != 1 or not cps[0]:
            return None
        after = _norm(rest.lstrip("/")) if pre in ("", "classpath:", "classpath*:") else None
        return None if after == cps[0] else f"classpath:{cps[0]}"

    def _bundle_token(self, tok: str, src: _PropSource, carry) -> str | None:
        """메시지 번들 이름 하나에 딸린 properties 파일을 모두 옮긴다. ``messages_ko.properties`` 같은 언어별 파일도 포함한다.
        webapp 폴더에서 classpath로 옮긴 번들이면 XML에 쓸 새 이름을 반환한다.
        이름을 고칠 필요가 없거나 고칠 수 없으면 None이다. 파일이 없으면 행을 남긴다."""
        pre, rest = _split_prefix(tok)
        if pre == "other" or "${" in tok:
            return None
        base = rest.lstrip("/")
        if src.bundle == "rb" and "/" not in base:
            base = base.replace(".", "/")
        rx = re.compile(re.escape(base) + r"(?:_[^/]*)?\.properties\Z")
        hits: list[str] = []
        web = False
        if not pre and src.bundle == "rr":
            for w in self.tree.webapps:
                hits = sorted(f for (wa, wp), f in self.tree.by_web.items() if wa == w and rx.match(wp))
                if hits:
                    web = self.tree.cp_of(hits[0]) is None
                    break
        if not hits:
            hits = sorted(f for cp, fs in self.tree.by_cp.items() if rx.match(cp) for f in fs)
        if not hits:
            self.row(KIND_PROPERTY, tok, "file-missing", file=src.file.rel)
            return None
        cps = [carry(h, allow_prefix=False) for h in hits]
        if not web or not all(cps):
            return None
        return "classpath:" + base.removeprefix("WEB-INF/")

    def _prop_sources(self, decls: list[_Decl]) -> list[_PropSource]:
        """남는 선언에서 properties 파일의 위치가 쓰인 곳을 모은다. ``_properties``가 이 위치의 파일을 옮긴다.
        ``context:property-placeholder`` 같은 요소, 프로퍼티 로더 빈, 메시지 번들 빈을 본다.
        엔티티나 CDATA가 있어 그대로 고칠 수 없는 값은 넣지 않는다."""
        out: list[_PropSource] = []
        for d in decls:
            if not d.keep or d.kind not in ("bean", "kept"):
                continue
            el, f = d.el, d.file
            if el.ns in (CONTEXT_NS, cx.SCHEMA_BASE + "util") and el.local in ("property-placeholder", "properties",
                                                                                "property-override"):
                a = el.attr("location")
                if a is not None and a.plain:
                    out.append(_PropSource(f, a.value, attr=a,
                                           ignore_missing=_truthy(el.get("ignore-resource-not-found"))))
                continue
            for bean in _descendants(el):
                if bean.local != "bean" or bean.ns != f.doc.root.ns:
                    continue
                cls = bean.get("class").strip()
                bundle = ""
                if cls in self.rules.msg_classes:
                    bundle, names = ("rb" if cls.endswith(".ResourceBundleMessageSource") else "rr"), self.rules.msg_props
                elif cls in self.rules.prop_classes:
                    names = self.rules.prop_props
                else:
                    continue
                ignore = any(p.local == "property" and p.get("name") == "ignoreResourceNotFound"
                             and _truthy(p.get("value")) for p in bean.children)
                for p in bean.children:
                    if p.local != "property" or p.get("name") not in names:
                        continue
                    a = p.attr("value")
                    if a is not None:
                        if a.plain:
                            out.append(_PropSource(f, a.value, attr=a, bundle=bundle, ignore_missing=ignore))
                        continue
                    for v in _descendants(p):
                        if v.local == "value" and not v.children:
                            text, plain = cx.element_text(f.doc, v)
                            if plain and b"<![CDATA[" not in f.doc.data[v.tag_end:v.close_start]:
                                out.append(_PropSource(f, text.strip(), el=v, bundle=bundle, ignore_missing=ignore))
        return out

    # ---- 출력 -----------------------------------------------------------------------------

    def _outputs(self, carried: list[_File], prop_edits: dict[str, list[SpanEdit]]) -> None:
        """옮길 빈 설정 XML의 최종 내용을 만들어 결과에 담는다. 바꾸는 부분 말고는 원본 바이트를 그대로 둔다.
        뺀 빈은 지우거나 별칭으로 바꾸고, import 위치와 properties 위치는 옮긴 뒤의 위치로 고친다."""
        for f in carried:
            doc = f.doc
            assert doc is not None
            removed: list[tuple[int, int]] = []
            edits: list[SpanEdit] = []
            for d in f.decls:
                if d.keep:
                    continue
                if d.aliases:
                    pairs = [(cx.xml_attr_bytes(d.stand_in, doc.encoding), cx.xml_attr_bytes(n, doc.encoding))
                             for n in d.aliases]
                    edits.append(SpanEdit(d.el.start, d.el.end, cx.alias_bytes(doc.root, doc.data, d.el.start, pairs)))
                    removed.append((d.el.start, d.el.end))
                else:
                    s, e = cx.removal_span(doc.data, d.el.start, d.el.end)
                    edits.append(SpanEdit(s, e, b""))
                    removed.append((s, e))
            inside = cx.SpanIndex(removed)
            for imp in f.imports:
                if imp.decl.keep and imp.state == "ok":
                    new = self._import_value(f, imp)
                    a = imp.decl.el.attr("resource")
                    if new is not None and a is not None:
                        edits.append(SpanEdit(a.vstart, a.vend, cx.xml_attr_bytes(new, doc.encoding)))
            edits += [e for e in prop_edits.get(f.rel, []) if not inside.inside(e.start)]
            data = cx.apply_spans(doc.data, edits)
            self.result.files.append(CarriedBytes(path=f.out, text=data.decode(doc.encoding, "replace"), data=data))
            self.result.sources[f.out] = f.rel
        self.result.counts["context_files"] = len(carried)

    def _import_value(self, f: _File, imp: _Import) -> str | None:
        """파일을 옮긴 뒤 ``<import>``에 써야 할 새 ``classpath:`` 위치를 반환한다.
        쓰여 있는 위치가 옮긴 뒤에도 맞거나 가리키는 파일을 옮기지 않았으면 None이다. 그때는 고치지 않는다."""
        target = next((self.files[t] for t in imp.targets if t in self.files and self.files[t].carried), None)
        if target is None:
            return None
        pre, rest = _split_prefix(imp.written.strip())
        if pre:
            after = _norm(rest.lstrip("/"))
        else:
            after = _norm(posixpath.join(posixpath.dirname(f.cp), rest.lstrip("/")))
        return None if after == target.cp else f"classpath:{target.cp}"

    # ---- 선언되지 않은 파일과 스캔되지 않는 클래스 -----------------------------------------------

    def _not_declared(self) -> None:
        """어떤 ``web.xml``이나 import도 가리키지 않아 옮기지 않은 빈 설정 XML을 행으로 남긴다. 담당자가 필요한지 확인한다."""
        for rel in self.tree.files:
            if rel in self.files or not rel.lower().endswith(".xml") or rel in self.tree.web_xmls:
                continue
            if self._spring_file(rel):
                self.unreached_beans.add(rel)
                self.row(KIND_CONTEXT, rel, "not-declared", file=rel)

    def _not_scanned(self, carried: list[_File]) -> None:
        """옮긴 클래스 가운데 빈 등록이 어긋나는 것을 행으로 남긴다. ``@Service`` 같은 어노테이션이 붙은 클래스만 본다.
        - ``not-scanned``: 옮긴 컴포넌트 스캔도, 생성한 애플리케이션의 스캔도, XML 정의도 등록하지 않는다
        - ``registered-twice``: 생성한 애플리케이션의 스캔과 옮긴 XML이 다른 이름으로 두 번 등록한다"""
        scans: list[tuple[list[re.Pattern[str]], list[str]]] = []
        for f in carried:
            for d in f.decls:
                el = d.el
                if not d.keep or el.ns != CONTEXT_NS or el.local != "component-scan":
                    continue
                if el.get("use-default-filters").strip().lower() == "false":
                    continue
                pats = [p for p in (_package_rx(b) for b in _SPLIT.split(el.get("base-package")) if b) if p]
                excluded = [ch.get("expression").strip().rsplit(".", 1)[-1] for ch in el.children
                            if ch.local == "exclude-filter" and ch.get("type", "annotation") == "annotation"]
                scans.append((pats, excluded))
        for fqn, annotation in sorted(self.own.stereotyped.items()):
            pkg = fqn.rsplit(".", 1)[0] if "." in fqn else ""
            simple = annotation.lstrip("@").rsplit(".", 1)[-1]
            kinds = {simple, *_STEREO_PARENTS.get(simple, ())}
            covered = any(any(p.match(pkg) for p in pats) and not kinds & set(excluded) for pats, excluded in scans)
            app = self.app_package
            # 생성한 애플리케이션 클래스의 패키지 아래는 그 애플리케이션의 스캔이 등록한다
            by_app = bool(app) and (pkg == app or pkg.startswith(app + "."))
            if not covered and not by_app:
                # 남긴 빈 정의가 이 클래스를 정의하면 XML로 등록되는 빈이다
                if not self._definitions(carried, fqn):
                    self.row(KIND_CLASS, fqn, "not-scanned", file=self.own.carried.get(fqn, ""), ref=annotation)
            elif by_app and not covered:
                names = self._defined_elsewhere(carried, fqn)
                if names:
                    self.row(KIND_CLASS, fqn, "registered-twice", file=self.own.carried.get(fqn, ""),
                             ref=", ".join(names))

    def _definitions(self, carried: list[_File], fqn: str) -> list[_Decl]:
        """옮긴 파일에 남긴 빈 정의 가운데 클래스가 ``fqn``이고 abstract가 아닌 것을 반환한다.
        profile이 붙은 ``<beans>`` 안의 정의도 센다. factory-bean이 있는 정의는 그 class로 빈을 만들지 않으므로 세지 않는다."""
        out: list[_Decl] = []
        for f in carried:
            for d in f.decls:
                if (d.keep and d.kind == "bean" and d.el.local == "bean" and d.el.get("class").strip() == fqn
                        and d.el.get("abstract").strip().lower() != "true" and not d.el.get("factory-bean").strip()):
                    out.append(d)
        return out

    def _defined_elsewhere(self, carried: list[_File], fqn: str) -> list[str]:
        """남긴 빈 정의 가운데 클래스가 ``fqn``이고 스캔이 주는 이름과 다른 이름으로 정의한 것의 이름을 반환한다.
        스캔과 같은 이름으로 정의한 것은 같은 빈이므로 세지 않는다. abstract 정의는 빈을 만들지 않으므로 세지 않는다.
        스캔이 주는 이름을 모르면 빈 목록이다."""
        scan = self.own.scan_names.get(fqn, "")
        if not scan:
            return []
        names: set[str] = set()
        for d in self._definitions(carried, fqn):
            if scan not in d.names:
                names.update(d.names or [d.label])
        return sorted(n[:NAME_CAP] for n in names)


@dataclass
class _PropSource:
    file: _File
    value: str
    attr: cx.XmlAttr | None = None
    el: cx.XmlElement | None = None
    bundle: str = ""                    # rb: ResourceBundleMessageSource, rr: Reloadable…
    ignore_missing: bool = False


def _truthy(value: str) -> bool:
    return (value or "").strip().lower() == "true"


def _package_rx(base: str) -> re.Pattern[str] | None:
    """component-scan의 base-package 하나를 패키지 이름에 맞추는 정규식으로 바꾼다. 플레이스홀더는 None이다."""
    b = base.strip().rstrip(".")
    if not b or "${" in b or len(b) > MAX_PATTERN:
        return None
    out, i = [], 0
    while i < len(b):
        if b.startswith("**", i):
            out.append(".*")
            i += 2
        elif b[i] == "*":
            out.append("[^.]*")
            i += 1
        else:
            out.append(re.escape(b[i]))
            i += 1
    return re.compile("".join(out) + r"(?:\..*)?\Z")


def _shown(name: str) -> str:
    """행에 쓸 이름을 반환한다. 인증 정보로 보이는 것이 있으면 이름 대신 정해진 문구를 쓴다."""
    n = (name or "").strip()
    if not n:
        return ""
    if ("@" in n and ":" in n) or _credential_url(n):
        return "(name withheld)"
    return n[:NAME_CAP]


def _credential_url(value: str) -> bool:
    """사용자 이름이나 비밀번호가 들어 있을 수 있는 주소면 True를 반환한다. 이런 값은 행에 남기지 않는다."""
    v = value.strip()
    if not _SCHEME.match(v) or not ("//" in v or v.lower().startswith("jdbc:")):
        return False
    return may_carry_credentials(v)
