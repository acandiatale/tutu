"""서식, 주석, 줄 끝, 인코딩을 그대로 두고 pom.xml을 고치는 모듈.

lxml based, implements ``PomEditorLike``; also used by sbmig/build/depchanges.py.
* Parsed keeping comments, CDATA and whitespace. Prolog (declaration, comments / doctype before the root) and
  epilog are kept byte for byte; the original root start tag is restored (lxml normalises the line breaks
  between its attributes).
* Indent unit detected from the file (default 4 spaces, tabs supported); top-level sections follow
  ``PROJECT_ORDER`` and the other ``*_ORDER`` lists.
* Every ``@_mutator`` returns True iff the serialised document changed (a repeated call returns False).
* Works with and without the default POM namespace.

Used by the restructure's pom edits, the fix-script API's ``p.pom(path)`` and the pom change comparison.
Usage: ``PomEditor(path)``, then query or edit methods, then ``save()``.
"""
from __future__ import annotations

import copy
import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from lxml import etree

from sbmig.analyze.pom_parser import pom_encoding, xml_codec, xml_without_declaration
from sbmig.core.models import GAV, PluginInfo

log = logging.getLogger("sbmig.restructure.pom")

POM_NS = "http://maven.apache.org/POM/4.0.0"
DEFAULT_PLUGIN_GROUP = "org.apache.maven.plugins"

PROJECT_ORDER = [
    "modelVersion", "parent", "groupId", "artifactId", "version", "packaging", "name", "description", "url",
    "inceptionYear", "organization", "licenses", "developers", "contributors", "mailingLists", "prerequisites",
    "modules", "scm", "issueManagement", "ciManagement", "distributionManagement", "properties",
    "dependencyManagement", "dependencies", "repositories", "pluginRepositories", "build", "reporting", "profiles",
]
PARENT_ORDER = ["groupId", "artifactId", "version", "relativePath"]
DEP_ORDER = ["groupId", "artifactId", "version", "type", "classifier", "scope", "systemPath", "exclusions", "optional"]
PLUGIN_ORDER = ["groupId", "artifactId", "version", "extensions", "executions", "dependencies", "goals",
                "inherited", "configuration"]
BUILD_ORDER = ["sourceDirectory", "scriptSourceDirectory", "testSourceDirectory", "outputDirectory",
               "testOutputDirectory", "extensions", "defaultGoal", "resources", "testResources", "directory",
               "finalName", "filters", "pluginManagement", "plugins"]
COORD_ORDER = ["groupId", "artifactId", "version"]

_ORDERS: dict[str, list[str]] = {
    "project": PROJECT_ORDER, "parent": PARENT_ORDER, "dependency": DEP_ORDER, "plugin": PLUGIN_ORDER,
    "build": BUILD_ORDER, "path": COORD_ORDER, "dependencyManagement": ["dependencies"],
    "pluginManagement": ["plugins"],
}

_PROLOG_RE = re.compile(r"\A(?:\s+|<\?.*?\?>|<!--.*?-->|<!DOCTYPE[^>\[]*(?:\[.*?\])?\s*>)*", re.DOTALL)
_START_TAG_RE = re.compile(r"<([^\s/>]+)(?:\s+[^\s=/>]+\s*=\s*(?:\"[^\"]*\"|'[^']*'))*\s*(/?)>", re.DOTALL)
_ENC_RE = re.compile(rb"^\s*<\?xml[^>]*encoding\s*=\s*[\"']([A-Za-z0-9._-]+)[\"']")
_PROP_REF_RE = re.compile(r"^\$\{([^}]+)\}$")

T = TypeVar("T")


class PomEditError(Exception):
    """pom을 읽을 수 없을 때 던지는 예외 클래스.
    읽기나 디코딩 실패, 잘못된 XML, 루트가 ``<project>``가 아닌 경우다. 재구성은 이 예외를 잡아 ok=False로 보고한다.
    """


@dataclass
class ArtifactRef:
    """pom 안에서 groupId, artifactId, version을 가진 요소 하나를 담는 클래스.
    선택 사내 아티팩트의 버전을 올릴 때 이 목록을 순회한다.
    """
    section: str                 # dependencies | dependencyManagement | plugin-dependency | annotationProcessorPath
    element: Any                 # lxml element
    group_id: str
    artifact_id: str
    version: str | None

    @property
    def key(self) -> str:
        """버전 없이 비교할 때 쓰는 ``groupId:artifactId`` 키를 반환한다."""
        return f"{self.group_id}:{self.artifact_id}"


def property_ref(value: str | None) -> str | None:
    """값 전체가 ``${이름}`` 하나면 그 속성 이름을 반환한다.
    그 밖의 값은 None을 반환한다. ``1.0-${x}``처럼 섞인 값도 None이다.
    """
    if not value:
        return None
    m = _PROP_REF_RE.match(value.strip())
    return m.group(1) if m else None


def _is_el(node: Any) -> bool:
    return isinstance(node.tag, str)


def _local(node: Any) -> str:
    return etree.QName(node).localname if _is_el(node) else ""


def _mutator(fn: Callable[..., Any]) -> Callable[..., bool]:
    """수정 메서드에 붙이는 데코레이터. 문서가 실제로 바뀌었을 때만 True를 반환하게 한다.
    호출하는 쪽은 이 값을 보고 바뀐 경우에만 메모를 남긴다.

    Compares the serialised root before and after the call."""
    def wrapper(self: PomEditor, *args: Any, **kwargs: Any) -> bool:
        before = etree.tostring(self._root)
        fn(self, *args, **kwargs)
        return etree.tostring(self._root) != before
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


class PomEditor:
    """pom.xml 하나를 그 자리에서 고치는 클래스.
    ``PomEditor(path)``가 파일을 읽고 ``save()``가 다시 쓴다. ``text=``를 주면 문자열에서 만든다.
    """

    def __init__(self, path: str | Path, text: str | None = None):
        """편집기를 만든다. ``text``가 없으면 ``path``의 파일을 읽고, 있으면 주어진 문자열을 쓴다.
        읽지 못하면 PomEditError를 던진다."""
        self.path = Path(path)
        if text is not None:
            # 파일에서 읽을 때와 같은 방식으로 파싱하도록 선언된 encoding으로 바이트를 다시 만든다
            m = _ENC_RE.match(text.encode("ascii", "replace"))
            # x-windows-949, MS949 같은 Java 이름도 파이썬 코덱 이름으로 바꾼다
            declared = (xml_codec(m.group(1).decode()) if m else None) or "utf-8"
            try:
                raw = text.encode(declared)
            except (UnicodeEncodeError, LookupError):
                # 문자 참조로 바꾸면 주석과 CDATA 내용이 바뀐다. 그래서 UTF-8로 인코딩한다
                raw = text.encode("utf-8")
        else:
            try:
                raw = self.path.read_bytes()
            except OSError as e:
                raise PomEditError(f"cannot read {self.path}: {e}") from e
        self._load(raw)

    @classmethod
    def from_string(cls, text: str, path: str | Path = "pom.xml") -> PomEditor:
        """문자열 pom으로 편집기를 만든다. 파일에 쓰기 전에 검사하거나 비교할 때 쓴다.
        ``path``는 저장 위치와 메시지에만 쓰인다."""
        return cls(path, text=text)

    # ------------------------------------------------------------------ 읽기 / 직렬화
    def _load(self, raw: bytes) -> None:
        """바이트를 읽어 lxml 문서로 만든다.
        BOM, 선언된 encoding, 줄 끝, 루트 앞뒤 텍스트, 루트 시작 태그는 기억해 두었다가 저장할 때 그대로 쓴다."""
        # Windows 편집기로 저장한 pom을 그대로 두려고 BOM을 떼어 두었다가 저장할 때 다시 붙인다
        self._bom = raw.startswith(b"\xef\xbb\xbf")
        if self._bom:
            raw = raw[3:]
        m = _ENC_RE.match(raw)
        self.encoding = m.group(1).decode() if m else "utf-8"       # pom에 선언된 이름 그대로
        # 선언과 실제 바이트가 다른 pom이 있어서 선언 이름으로 바로 디코딩하지 않는다
        # 분석과 같은 방법(`pom_encoding`)으로 읽는다. EUC-KR이나 UTF-8로 선언했지만 실제로는 cp949인 pom도 읽힌다
        # 저장할 때는 선언한 계열의 코덱(`xml_codec`)을 쓰고, 안 되면 읽은 코덱을 쓴다. BOM이 있으면 UTF-8이다
        codec = pom_encoding(raw)
        try:
            text = raw.decode(codec)
        except (LookupError, UnicodeDecodeError) as e:
            raise PomEditError(f"{self.path}: cannot decode as {codec} (declared {self.encoding}): {e}") from e
        self.codec = "utf-8" if self._bom else (xml_codec(m.group(1).decode()) if m else None) or codec
        self._read_codec = "utf-8" if codec == "utf-8-sig" else codec
        # diff가 파일 전체로 번지지 않도록 CRLF는 안에서 LF로 다루고 저장할 때 되돌린다
        self.newline = "\r\n" if "\r\n" in text else "\n"
        text = text.replace("\r\n", "\n")
        # 공백, 주석, CDATA를 모두 유지한다. DOCTYPE으로 외부 파일이나 네트워크를 읽지 않게 막는다
        parser = etree.XMLParser(remove_blank_text=False, strip_cdata=False, resolve_entities=False,
                                 remove_comments=False, remove_pis=False, huge_tree=True, no_network=True)
        try:
            # 선언을 떼고 파싱해서 lxml이 모르는 encoding 이름이어도 읽힌다. 선언 줄은 앞부분 텍스트로 남는다
            root = etree.fromstring(xml_without_declaration(text).encode("utf-8"), parser)
        except etree.XMLSyntaxError as e:
            raise PomEditError(f"{self.path}: malformed XML: {e}") from e
        if root is None or _local(root) != "project":
            raise PomEditError(f"{self.path}: root element is not <project>")
        self._root = root
        self._ns = etree.QName(root).namespace
        # lxml은 루트 시작 태그 안의 줄바꿈을 정규화한다. 원래 문자열을 보관했다가 to_string에서 되돌린다
        pm = _PROLOG_RE.match(text)
        pos = pm.end() if pm else 0
        sm = _START_TAG_RE.match(text, pos)
        self._prolog = text[:pos]
        self._start_tag = sm.group(0) if sm else None
        self._self_closing = bool(sm and sm.group(2))
        if sm and not self._self_closing:
            close = text.rfind(f"</{sm.group(1)}")
            end = text.find(">", close)
            self._epilog = text[end + 1:] if close >= 0 and end >= 0 else "\n"
        else:
            self._epilog = text[sm.end():] if sm else "\n"
        self.indent_unit = self._detect_indent()
        self._original = self.to_string()

    def _detect_indent(self) -> str:
        """파일의 들여쓰기 단위(탭 또는 공백 n개)를 반환한다. 찾지 못하면 공백 4개를 반환한다.

        Taken from the whitespace before the first child of <project>, deeper levels as fallback."""
        candidates: list[str] = []
        for node in self._root.iter():
            if not _is_el(node) or len(node) == 0:
                continue
            ws = node.text or ""
            if "\n" in ws and not ws.strip():
                depth = self._depth(node) + 1
                ind = ws.rsplit("\n", 1)[1]
                if ind and depth:
                    if ind.startswith("\t"):
                        return "\t"
                    if len(ind) % depth == 0:
                        candidates.append(" " * (len(ind) // depth))
            if len(candidates) >= 3:
                break
        return candidates[0] if candidates else "    "

    def to_string(self) -> str:
        """현재 문서를 원래 줄 끝 문자로 직렬화해 반환한다.
        보관해 둔 앞부분, 원래 루트 시작 태그, 본문, 뒷부분을 잇는다."""
        body = etree.tostring(self._root, encoding="unicode", with_tail=False)
        if self._start_tag and not self._self_closing:
            gt = body.find(">")
            if gt > 0 and not body[:gt + 1].endswith("/>"):
                body = self._start_tag + body[gt + 1:]
        out = self._prolog + body + self._epilog
        if self.newline != "\n":
            out = out.replace("\n", self.newline)
        return out

    def save(self, path: str | Path | None = None) -> None:
        """문서를 원래 인코딩과 BOM으로 저장한다. 선언 줄은 그대로 둔다.
        ``path``를 주면 그 위치에 쓴다. 원래 파일에 쓴 경우에만 ``changed``의 기준을 갱신한다."""
        target = Path(path) if path else self.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.to_bytes())
        if path is None or target == self.path:
            self._original = self.to_string()

    def to_bytes(self) -> bytes:
        """현재 문서를 저장할 때와 같은 바이트로 반환한다. 원래 인코딩과 BOM을 그대로 쓴다. 파일은 쓰지 않는다."""
        return (b"\xef\xbb\xbf" if self._bom else b"") + self._encoded(self.to_string())

    def _encoded(self, text: str) -> bytes:
        """저장할 바이트를 만든다. 선언된 인코딩이 내용을 담지 못하면 읽을 때 쓴 인코딩으로 만든다.

        Order: the declared family (``self.codec``); else the codec read with (a pom declaring ISO-8859-1 that
        holds UTF-8 Korean stays UTF-8); character references only when neither can hold the text (they change
        the text of comments and CDATA)."""
        try:
            return text.encode(self.codec)
        except (UnicodeEncodeError, LookupError):
            pass
        try:
            return text.encode(self._read_codec)
        except (UnicodeEncodeError, LookupError):
            return text.encode(self.codec, "xmlcharrefreplace")

    @property
    def changed(self) -> bool:
        """읽은 뒤나 마지막 저장 뒤에 문서가 바뀌었는지 반환한다."""
        return self.to_string() != self._original

    def clone_to(self, path: str | Path) -> PomEditor:
        """현재 내용을 ``path``에 쓰고, 새로 쓴 파일의 편집기를 반환한다."""
        self.save(path)
        return PomEditor(path)

    # ------------------------------------------------------------------ 저수준 도우미
    @property
    def root(self) -> Any:
        """lxml 루트 요소(``<project>``)를 반환한다."""
        return self._root

    @property
    def namespace(self) -> str | None:
        """루트의 XML 네임스페이스를 반환한다. 네임스페이스가 없으면 None이다."""
        return self._ns

    def q(self, name: str) -> str:
        """로컬 이름에 이 문서의 네임스페이스를 붙인 태그 이름을 반환한다. 새 요소를 만들 때 쓴다."""
        return f"{{{self._ns}}}{name}" if self._ns else name

    def _depth(self, el: Any) -> int:
        d = 0
        p = el.getparent()
        while p is not None:
            d += 1
            p = p.getparent()
        return d

    def _ind(self, depth: int) -> str:
        return "\n" + self.indent_unit * depth

    @staticmethod
    def child(el: Any, name: str) -> Any:
        """``el``의 자식 중 로컬 이름이 ``name``인 첫 요소를 반환한다.
        없거나 ``el``이 None이면 None을 반환한다."""
        if el is None:
            return None
        for c in el:
            if _is_el(c) and _local(c) == name:
                return c
        return None

    @staticmethod
    def children(el: Any, name: str | None = None) -> list[Any]:
        """``el``의 자식 요소 목록을 반환한다. 주석 노드는 빼고, ``name``을 주면 그 이름만 반환한다."""
        if el is None:
            return []
        return [c for c in el if _is_el(c) and (name is None or _local(c) == name)]

    @staticmethod
    def text_of(el: Any, name: str | None = None) -> str | None:
        """요소(``name``을 주면 그 자식)의 텍스트를 앞뒤 공백을 빼고 반환한다.
        요소가 없으면 None을 반환한다."""
        target = PomEditor.child(el, name) if name else el
        if target is None:
            return None
        return (target.text or "").strip()

    @staticmethod
    def local_name(el: Any) -> str:
        """요소의 태그 이름에서 네임스페이스를 떼고 반환한다."""
        return _local(el)

    def find(self, path: str) -> Any:
        """``build/pluginManagement/plugins`` 같은 경로로 ``<project>`` 아래 요소를 찾아 반환한다.
        없으면 None을 반환한다."""
        el = self._root
        for part in [p for p in path.split("/") if p]:
            el = self.child(el, part)
            if el is None:
                return None
        return el

    def ensure_path(self, path: str) -> Any:
        """``find``처럼 경로의 요소를 반환한다. 없는 요소는 Maven 관례 순서 위치에 만든다."""
        el = self._root
        for part in [p for p in path.split("/") if p]:
            nxt = self.child(el, part)
            if nxt is None:
                nxt = self._insert_ordered(el, part)
            el = nxt
        return el

    def _order_for(self, parent: Any) -> list[str]:
        return _ORDERS.get(_local(parent), [])

    def _sep_like(self, ref: Any, depth: int) -> str:
        """``ref`` 뒤에 새 요소를 넣을 때 쓸 줄바꿈과 들여쓰기를 반환한다.
        빈 줄로 섹션을 나눈 파일이면 그 모양을 따른다."""
        tail = ref.tail or ""
        n = tail.count("\n") if not tail.strip() else 1
        n = max(1, min(2, n))
        # 마지막 자식의 tail은 닫는 태그의 들여쓰기다. 그래서 앞 형제 사이의 간격을 따른다
        if ref.getnext() is None:
            prev = ref.getprevious()
            pt = (prev.tail or "") if prev is not None else ""
            n = max(1, min(2, pt.count("\n"))) if prev is not None and not pt.strip() else 1
        return "\n" * n + self.indent_unit * depth

    def _insert_after(self, ref: Any, new: Any) -> None:
        """떼어 낸 ``new``를 ``ref`` 바로 뒤에 넣고 공백을 ``ref``에 맞춘다.
        ``ref``가 마지막 자식이면 닫는 태그의 들여쓰기를 넘겨받는다."""
        parent = ref.getparent()
        depth = self._depth(ref)
        sep = self._sep_like(ref, depth)
        if ref.getnext() is None:
            new.tail = ref.tail if ref.tail is not None and not ref.tail.strip() else self._ind(depth - 1)
        else:
            new.tail = ref.tail
        ref.tail = sep
        parent.insert(parent.index(ref) + 1, new)

    def _insert_first(self, parent: Any, new: Any) -> None:
        """``new``를 ``parent``의 첫 자식으로 넣고 앞뒤 공백을 들여쓰기에 맞춘다."""
        depth = self._depth(parent) + 1
        if len(parent) == 0:
            new.tail = self._ind(depth - 1)
        else:
            t = parent.text or ""
            new.tail = t if not t.strip() and "\n" in t else self._ind(depth)
        parent.text = self._ind(depth)
        parent.insert(0, new)

    def _append(self, parent: Any, new: Any) -> None:
        nodes = list(parent)
        if nodes:
            self._insert_after(nodes[-1], new)
        else:
            self._insert_first(parent, new)

    def _position_new(self, parent: Any, el: Any, order: list[str] | None = None) -> None:
        """새 요소를 ``order``의 관례 순서에 맞는 위치로 옮긴다.
        순서상 앞서는 형제 중 마지막 것 뒤에 둔다. 순서에 없는 이름은 맨 뒤에 둔다.

        `el` may be freshly created with SubElement or detached; whitespace is fixed."""
        if el.getparent() is parent:
            parent.remove(el)
        order = order if order is not None else self._order_for(parent)
        name = _local(el)
        if name not in order:
            self._append(parent, el)
            return
        idx = order.index(name)
        ref = None
        for c in parent:
            if _is_el(c) and _local(c) in order and order.index(_local(c)) <= idx:
                ref = c
        if ref is not None:
            self._insert_after(ref, el)
        elif len(parent) == 0:
            self._append(parent, el)
        else:
            self._insert_first(parent, el)

    def _insert_ordered(self, parent: Any, name: str, text: str | None = None) -> Any:
        el = etree.SubElement(parent, self.q(name))
        if text is not None:
            el.text = text
        self._position_new(parent, el)
        return el

    def _append_new(self, parent: Any, name: str) -> Any:
        el = etree.SubElement(parent, self.q(name))
        parent.remove(el)
        self._append(parent, el)
        return el

    def reindent(self, el: Any) -> None:
        """새로 만들거나 다른 pom에서 복사한 요소 안의 공백을 이 파일의 들여쓰기로 맞춘다."""
        depth = self._depth(el)
        kids = list(el)
        if not kids:
            return
        if el.text is None or not el.text.strip():
            el.text = self._ind(depth + 1)
        for i, c in enumerate(kids):
            last = i == len(kids) - 1
            if c.tail is None or not c.tail.strip():
                blank = c.tail is not None and c.tail.count("\n") >= 2 and not last
                c.tail = ("\n" if blank else "") + self._ind(depth if last else depth + 1)
            if _is_el(c):
                self.reindent(c)

    def remove_node(self, el: Any) -> None:
        """요소나 주석을 지운다. 빈 줄이나 어긋난 닫는 태그가 남지 않게 주변 공백도 정리한다."""
        parent = el.getparent()
        if parent is None:
            return
        prev = el.getprevious()
        if el.getnext() is None:
            if prev is not None:
                prev.tail = el.tail
            else:
                parent.text = el.tail if (el.tail or "").strip() == "" else parent.text
        parent.remove(el)
        if len(parent) == 0 and parent.text is not None and not parent.text.strip():
            parent.text = None

    def _remove_if_empty(self, el: Any) -> None:
        if el is not None and el.getparent() is not None and not self.children(el) and not (el.text or "").strip() \
                and not any(not _is_el(c) for c in el):
            self.remove_node(el)

    def _set_child_text(self, parent: Any, name: str, value: str | None) -> None:
        """텍스트 자식 ``name``의 값을 설정한다. None이면 지우고, 없으면 관례 순서 위치에 추가한다.
        값이 이미 같으면 손대지 않는다. 그래야 수정 메서드가 변경 없음을 정확히 반환한다."""
        c = self.child(parent, name)
        if value is None:
            if c is not None:
                self.remove_node(c)
            return
        if c is None:
            self._insert_ordered(parent, name, value)
        elif (c.text or "").strip() != value or len(c):
            for k in list(c):
                c.remove(k)
            c.text = value

    def set_child_text(self, parent: Any, name: str, value: str | None) -> None:
        """임의 요소의 텍스트 자식 ``name``을 설정한다. None이면 지우고, 없으면 관례 순서 위치에 추가한다."""
        self._set_child_text(parent, name, value)

    def remove_if_empty(self, el: Any) -> None:
        """자식, 텍스트, 주석이 모두 없는 요소를 지운다. 빈 ``<dependencies/>``가 남지 않게 할 때 쓴다."""
        self._remove_if_empty(el)

    def _build_value(self, parent: Any, name: str, value: Any) -> Any:
        """``parent`` 끝에 ``<name>`` 요소를 만들고 값을 채운다. 순서 위치는 맞추지 않는다."""
        el = etree.SubElement(parent, self.q(name))
        self._fill(el, name, value)
        return el

    def _fill(self, el: Any, name: str, value: Any) -> None:
        """파이썬 값을 하위 요소로 만든다.
        bool은 true/false, dict는 자식 요소, list는 단수형 이름의 반복 요소가 된다. ``goals``의 항목은 ``goal``이다."""
        if value is None:
            return
        if isinstance(value, bool):
            el.text = "true" if value else "false"
        elif isinstance(value, dict):
            for k, v in value.items():
                self._build_value(el, str(k), v)
        elif isinstance(value, (list, tuple)):
            item_name = _singular(name)
            for item in value:
                if isinstance(item, dict) and len(item) == 1:
                    (k, v), = item.items()
                    self._build_value(el, str(k), v)
                else:
                    self._build_value(el, item_name, item)
        else:
            el.text = str(value)

    def copy_into(self, parent: Any, src: Any, *, ordered: bool = False) -> Any:
        """요소나 주석 ``src``를 깊은 복사해 ``parent``의 마지막 자식으로 넣고 들여쓰기를 맞춘다.
        ``ordered``면 관례 순서 위치에 넣는다. 다른 pom이나 다른 네임스페이스의 요소도 된다."""
        new = self._copy_node(parent, src)
        if ordered and _is_el(new):
            self._position_new(parent, new)
        else:
            parent.remove(new)
            self._append(parent, new)
        if _is_el(new):
            self.reindent(new)
        return new

    def _copy_node(self, parent: Any, src: Any) -> Any:
        """다른 pom의 요소를 하위 요소까지 이 pom에 복사한다. 네임스페이스는 이 문서의 것으로 바꾼다.
        두 pom의 네임스페이스 선언이 달라도 복사한 요소에 불필요한 ``xmlns``가 붙지 않는다."""
        if not _is_el(src):
            node = copy.copy(src)
            node.tail = None
            parent.append(node)
            return node
        el = etree.SubElement(parent, self.q(_local(src)))
        for k, v in src.attrib.items():
            el.set(k, v)
        el.text = src.text
        for c in src:
            n = self._copy_node(el, c)
            n.tail = c.tail
        return el

    # ------------------------------------------------------------------ 좌표
    def artifact_id(self) -> str | None:
        """이 pom 자신의 artifactId를 반환한다. 부모의 것은 보지 않는다."""
        return self.text_of(self._root, "artifactId")

    def group_id(self) -> str | None:
        """이 pom에 직접 선언된 groupId를 반환한다. 부모에서 상속받으면 None을 반환한다."""
        return self.text_of(self._root, "groupId")

    def version(self) -> str | None:
        """이 pom에 직접 선언된 version을 반환한다. 부모에서 상속받으면 None을 반환한다."""
        return self.text_of(self._root, "version")

    def effective_group_id(self) -> str | None:
        """groupId를 반환한다. 직접 선언이 없으면 ``<parent>``의 groupId를 반환한다."""
        g = self.group_id()
        p = self.get_parent()
        return g or (p.group_id if p else None)

    def effective_version(self) -> str | None:
        """version을 반환한다. 직접 선언이 없으면 ``<parent>``의 version을 반환한다."""
        v = self.version()
        p = self.get_parent()
        return v or (p.version if p else None)

    @_mutator
    def set_coordinate(self, name: str, value: str | None) -> None:
        """이 pom 자신의 groupId, artifactId, version, name, description 중 하나를 설정한다. None이면 지운다."""
        self._set_child_text(self._root, name, value)

    def packaging(self) -> str:
        """<packaging> 값을 반환한다. 없으면 Maven 기본값인 jar를 반환한다."""
        return self.text_of(self._root, "packaging") or "jar"

    # ------------------------------------------------------------------ 부모 pom
    def get_parent(self) -> GAV | None:
        """<parent>의 GAV를 반환한다. 없으면 None을 반환한다."""
        p = self.child(self._root, "parent")
        if p is None:
            return None
        return GAV(group_id=self.text_of(p, "groupId") or "", artifact_id=self.text_of(p, "artifactId") or "",
                   version=self.text_of(p, "version") or None)

    def parent_relative_path(self) -> str | None:
        """``<parent><relativePath>`` 값을 반환한다.
        요소가 없으면 None을 반환한다. Maven 기본값 ``../pom.xml``이 적용되는 경우다.
        빈 ``<relativePath/>``면 빈 문자열을 반환한다. 저장소에서만 찾는 경우다."""
        p = self.child(self._root, "parent")
        return self.text_of(p, "relativePath") if p is not None else None

    @_mutator
    def set_parent(self, gav: GAV, relative_path: str | None = None) -> None:
        """``<parent>``를 ``gav``로 설정한다. 없으면 새로 만든다.
        ``relative_path``가 None이나 빈 문자열이면 빈 ``<relativePath/>``를 쓴다.
        사내 부모 pom은 Nexus에서 받는다. 그래서 Maven이 ``../pom.xml``을 먼저 찾지 않게 한다."""
        p = self.child(self._root, "parent")
        if p is None:
            p = self._insert_ordered(self._root, "parent")
        self._set_child_text(p, "groupId", gav.group_id)
        self._set_child_text(p, "artifactId", gav.artifact_id)
        self._set_child_text(p, "version", gav.version)
        rp = self.child(p, "relativePath")
        if relative_path is None or relative_path == "":
            if rp is None:
                self._insert_ordered(p, "relativePath")
            elif (rp.text or "").strip() or len(rp):
                for k in list(rp):
                    rp.remove(k)
                rp.text = None
        else:
            self._set_child_text(p, "relativePath", relative_path)

    @_mutator
    def set_parent_relative_path(self, relative_path: str | None) -> None:
        """기존 ``<parent>``의 ``<relativePath>``만 바꾼다. 부모가 없으면 아무것도 하지 않는다.
        빈 문자열이면 빈 ``<relativePath/>``를 쓰고, None이면 요소를 지운다."""
        p = self.child(self._root, "parent")
        if p is None:
            return
        if relative_path is None:
            self._set_child_text(p, "relativePath", None)
        elif relative_path == "":
            rp = self.child(p, "relativePath")
            if rp is None:
                self._insert_ordered(p, "relativePath")
            elif (rp.text or "").strip():
                rp.text = None
        else:
            self._set_child_text(p, "relativePath", relative_path)

    @_mutator
    def set_parent_version(self, version: str) -> None:
        """기존 ``<parent>``의 ``<version>``만 바꾼다. 부모가 없으면 아무것도 하지 않는다."""
        p = self.child(self._root, "parent")
        if p is None:
            return
        self._set_child_text(p, "version", version)

    @_mutator
    def remove_parent(self) -> None:
        """<parent>를 지운다."""
        p = self.child(self._root, "parent")
        if p is not None:
            self.remove_node(p)

    @_mutator
    def set_packaging(self, packaging: str) -> None:
        """``<packaging>``을 설정한다. jar는 Maven 기본값이라 요소가 없던 pom에는 추가하지 않는다."""
        cur = self.child(self._root, "packaging")
        if cur is None and packaging == "jar":
            return
        self._set_child_text(self._root, "packaging", packaging)

    # ------------------------------------------------------------------ 모듈
    def modules(self) -> list[str]:
        """<modules>의 <module> 값 목록을 선언 순서대로 반환한다."""
        return [(m.text or "").strip() for m in self.children(self.child(self._root, "modules"), "module")]

    @_mutator
    def set_modules(self, modules: list[str]) -> None:
        """루트 pom의 ``<modules>``를 재구성한 모듈 목록으로 바꾼다. 빈 목록이면 ``<modules>``를 지운다.
        이미 같은 목록이면 pom을 건드리지 않는다."""
        if self.modules() == list(modules):
            return
        mods = self.child(self._root, "modules")
        if not modules:
            if mods is not None:
                self.remove_node(mods)
            return
        if mods is None:
            mods = self._insert_ordered(self._root, "modules")
        for c in list(mods):
            mods.remove(c)
        mods.text = None
        for m in modules:
            el = self._append_new(mods, "module")
            el.text = m

    @_mutator
    def add_module(self, module: str) -> None:
        """<module> 하나를 끝에 추가한다. 이미 있으면 그대로 둔다."""
        if module in self.modules():
            return
        mods = self.child(self._root, "modules")
        if mods is None:
            mods = self._insert_ordered(self._root, "modules")
        self._append_new(mods, "module").text = module

    # ------------------------------------------------------------------ 속성
    def properties(self) -> dict[str, str]:
        """<properties>를 {이름: 값} dict로 반환한다."""
        return {_local(c): (c.text or "").strip() for c in self.children(self.child(self._root, "properties"))}

    def get_property(self, key: str) -> str | None:
        """속성 값 하나를 반환한다. 없으면 None을 반환한다."""
        return self.properties().get(key)

    def has_property(self, key: str) -> bool:
        """이 pom의 <properties>에 속성이 있는지 반환한다. 부모의 속성은 보지 않는다."""
        return key in self.properties()

    @_mutator
    def set_property(self, key: str, value: str) -> None:
        """속성을 설정한다. 이미 있으면 값만 바꾸고, 없으면 <properties> 끝에 추가한다."""
        props = self.child(self._root, "properties")
        if props is None:
            props = self._insert_ordered(self._root, "properties")
        for c in self.children(props):
            if _local(c) == key:
                if (c.text or "").strip() != value:
                    c.text = value
                return
        self._append_new(props, key).text = value

    @_mutator
    def remove_property(self, key: str) -> None:
        """``<properties>``에서 ``key`` 속성을 지운다."""
        props = self.child(self._root, "properties")
        for c in self.children(props):
            if _local(c) == key:
                self.remove_node(c)

    def resolve(self, value: str | None) -> str | None:
        """``${prop}``을 이 pom의 속성과 ``project.version`` 등으로 한 단계만 치환한다.
        치환하지 못한 참조는 그대로 둔다."""
        if value is None:
            return None
        props = self.properties()
        builtins = {"project.version": self.effective_version() or "",
                    "project.groupId": self.effective_group_id() or "",
                    "project.artifactId": self.artifact_id() or ""}
        def repl(m: re.Match[str]) -> str:
            k = m.group(1)
            return props.get(k, builtins.get(k, m.group(0)))
        return re.sub(r"\$\{([^}]+)\}", repl, value)

    # ------------------------------------------------------------------ 의존성
    def _deps_container(self, managed: bool, create: bool = False) -> Any:
        """``<dependencies>``나 ``<dependencyManagement><dependencies>`` 요소를 반환한다.
        ``create``면 없을 때 관례 위치에 만든다."""
        if managed:
            dm = self.find("dependencyManagement/dependencies")
            if dm is None and create:
                dm = self.ensure_path("dependencyManagement/dependencies")
            return dm
        d = self.child(self._root, "dependencies")
        if d is None and create:
            d = self._insert_ordered(self._root, "dependencies")
        return d

    def dependency_elements(self, managed: bool = False) -> list[Any]:
        """``<dependency>`` 요소 목록을 반환한다. ``managed``면 dependencyManagement 쪽을 본다."""
        return self.children(self._deps_container(managed), "dependency")

    def _gav_of(self, el: Any) -> GAV:
        opt = (self.text_of(el, "optional") or "").lower() == "true"
        return GAV(group_id=self.text_of(el, "groupId") or "", artifact_id=self.text_of(el, "artifactId") or "",
                   version=self.text_of(el, "version") or None, scope=self.text_of(el, "scope") or None,
                   type=self.text_of(el, "type") or None, classifier=self.text_of(el, "classifier") or None,
                   optional=opt)

    def gav_of(self, el: Any) -> GAV:
        """``<dependency>`` 요소에서 scope, type, classifier, optional까지 담은 GAV를 만든다."""
        return self._gav_of(el)

    def _find_deps(self, group_id: str, artifact_id: str, managed: bool) -> list[Any]:
        return [e for e in self.dependency_elements(managed)
                if self.text_of(e, "groupId") == group_id and self.text_of(e, "artifactId") == artifact_id]

    def dependencies(self) -> list[GAV]:
        """``<dependencies>``에 직접 선언된 의존성의 GAV 목록을 반환한다."""
        return [self._gav_of(e) for e in self.dependency_elements(False)]

    def managed_dependencies(self) -> list[GAV]:
        """dependencyManagement의 GAV 목록을 반환한다. BOM import도 들어 있다."""
        return [self._gav_of(e) for e in self.dependency_elements(True)]

    def has_dependency(self, group_id: str, artifact_id: str) -> bool:
        """직접 의존성에 이 g:a가 있는지 반환한다."""
        return bool(self._find_deps(group_id, artifact_id, False))

    def has_managed_dependency(self, group_id: str, artifact_id: str) -> bool:
        """dependencyManagement에 이 g:a가 있는지 반환한다."""
        return bool(self._find_deps(group_id, artifact_id, True))

    def _write_dep(self, el: Any, gav: GAV) -> None:
        """기존 ``<dependency>`` 요소에 GAV를 덮어쓴다. 값이 있는 항목만 쓰고 없는 항목은 지우지 않는다."""
        self._set_child_text(el, "groupId", gav.group_id)
        self._set_child_text(el, "artifactId", gav.artifact_id)
        if gav.version:
            self._set_child_text(el, "version", gav.version)
        if gav.type:
            self._set_child_text(el, "type", gav.type)
        if gav.classifier:
            self._set_child_text(el, "classifier", gav.classifier)
        if gav.scope:
            self._set_child_text(el, "scope", gav.scope)
        if gav.optional:
            self._set_child_text(el, "optional", "true")

    def _add_dep(self, gav: GAV, managed: bool, if_absent: bool, first: bool = False) -> None:
        """의존성을 추가한다.
        이미 있으면 ``if_absent``일 때 그대로 두고, 아니면 그 선언을 ``gav``로 덮어쓴다.
        ``first``면 맨 앞에 넣는다. BOM import를 다른 관리 항목보다 앞에 둘 때 쓴다."""
        existing = self._find_deps(gav.group_id, gav.artifact_id, managed)
        if existing:
            if if_absent:
                return
            self._write_dep(existing[0], gav)
            return
        cont = self._deps_container(managed, create=True)
        el = etree.SubElement(cont, self.q("dependency"))
        cont.remove(el)
        if first and self.children(cont):
            first_el = self.children(cont)[0]
            prev = first_el.getprevious()
            if prev is None:
                self._insert_first(cont, el)
            else:
                self._insert_after(prev, el)
        else:
            self._append(cont, el)
        for name, val in (("groupId", gav.group_id), ("artifactId", gav.artifact_id), ("version", gav.version),
                          ("type", gav.type), ("classifier", gav.classifier), ("scope", gav.scope),
                          ("optional", "true" if gav.optional else None)):
            if val:
                etree.SubElement(el, self.q(name)).text = val
        self.reindent(el)

    @_mutator
    def add_dependency(self, gav: GAV, if_absent: bool = True) -> None:
        """직접 의존성을 추가한다. 기본으로는 이미 있으면 그대로 둔다."""
        self._add_dep(gav, managed=False, if_absent=if_absent)

    @_mutator
    def add_managed_dependency(self, gav: GAV, if_absent: bool = True, first: bool = False) -> None:
        """dependencyManagement에 의존성을 추가한다. ``first``면 맨 위에 넣는다.
        BOM import는 ``GAV(type='pom', scope='import')``로 넘긴다.
        여러 BOM이 같은 g:a를 관리하면 먼저 선언된 BOM이 이긴다. 그래서 순서가 중요하다."""
        self._add_dep(gav, managed=True, if_absent=if_absent, first=first)

    @_mutator
    def remove_dependency(self, group_id: str, artifact_id: str) -> None:
        """직접 의존성에서 이 g:a를 모두 지운다. 비게 된 ``<dependencies>``도 지운다."""
        cont = self._deps_container(False)
        for e in self._find_deps(group_id, artifact_id, False):
            self.remove_node(e)
        self._remove_if_empty(cont)

    @_mutator
    def remove_all_dependencies(self) -> None:
        """``<dependencies>``를 통째로 지운다. 루트 pom을 aggregator로 만들 때 쓴다."""
        cont = self._deps_container(False)
        if cont is not None:
            self.remove_node(cont)

    @_mutator
    def remove_managed_dependency(self, group_id: str, artifact_id: str) -> None:
        """dependencyManagement에서 이 g:a를 지운다. 비게 된 상위 요소도 지운다."""
        cont = self._deps_container(True)
        for e in self._find_deps(group_id, artifact_id, True):
            self.remove_node(e)
        self._remove_if_empty(cont)
        dm = self.child(self._root, "dependencyManagement")
        self._remove_if_empty(dm)

    def _set_version_el(self, el: Any, version: str | None) -> None:
        """의존성 같은 요소의 버전을 설정한다.
        버전이 이 pom에 정의된 ``${prop}``을 가리키면 속성 값을 고친다. 같은 속성을 쓰는 선언도 함께 바뀐다."""
        cur = self.text_of(el, "version")
        if version is None:
            self._set_child_text(el, "version", None)
            return
        prop = property_ref(cur)
        if prop and self.has_property(prop):
            self.set_property(prop, version)
            return
        self._set_child_text(el, "version", version)

    @_mutator
    def set_dependency_version(self, group_id: str, artifact_id: str, version: str | None) -> None:
        """직접 의존성과 관리 의존성에서 이 g:a의 버전을 바꾼다.
        None이면 직접 의존성의 ``<version>``과 이 pom의 관리 항목을 지운다. 그러면 부모가 버전을 정한다."""
        for e in self._find_deps(group_id, artifact_id, False):
            self._set_version_el(e, version)
        if version is None:
            for e in self._find_deps(group_id, artifact_id, True):
                self.remove_node(e)
            self._remove_if_empty(self._deps_container(True))
            self._remove_if_empty(self.child(self._root, "dependencyManagement"))
        else:
            for e in self._find_deps(group_id, artifact_id, True):
                self._set_version_el(e, version)

    @_mutator
    def replace_dependency(self, old_group: str, old_artifact: str, new: GAV) -> None:
        """g:a를 그 자리에서 새 좌표로 바꾼다.
        직접 의존성과 관리 의존성을 모두 바꾸고, scope와 exclusions는 유지한다.
        새 좌표가 이미 선언돼 있으면 기존 선언만 지운다.

        version / scope / type / classifier of `new` are written only when set."""
        for managed in (False, True):
            olds = self._find_deps(old_group, old_artifact, managed)
            if not olds:
                continue
            if (old_group, old_artifact) != (new.group_id, new.artifact_id) and \
                    self._find_deps(new.group_id, new.artifact_id, managed):
                # 새 좌표가 이미 선언돼 있으면 기존 선언을 지운다. 이름만 바꾸면 같은 g:a가 두 번 선언된다
                for e in olds:
                    self.remove_node(e)
                continue
            for e in olds:
                self._set_child_text(e, "groupId", new.group_id)
                self._set_child_text(e, "artifactId", new.artifact_id)
                if new.version:
                    self._set_child_text(e, "version", new.version)
                if new.scope:
                    self._set_child_text(e, "scope", new.scope)
                if new.type:
                    self._set_child_text(e, "type", new.type)
                if new.classifier:
                    self._set_child_text(e, "classifier", new.classifier)

    # ------------------------------------------------------------------ 아티팩트 참조
    def artifact_refs(self) -> list[ArtifactRef]:
        """GAV를 가진 모든 요소를 반환한다.
        의존성, 관리 의존성, 플러그인 의존성, annotationProcessorPaths를 본다.
        선택 사내 아티팩트는 어디에 선언돼 있든 버전을 올려야 하기 때문이다."""
        out: list[ArtifactRef] = []

        def add(section: str, el: Any) -> None:
            out.append(ArtifactRef(section, el, self.text_of(el, "groupId") or "",
                                   self.text_of(el, "artifactId") or "", self.text_of(el, "version") or None))

        for e in self.dependency_elements(False):
            add("dependencies", e)
        for e in self.dependency_elements(True):
            add("dependencyManagement", e)
        for p in self.plugin_elements("all"):
            for d in self.children(self.child(p, "dependencies"), "dependency"):
                add("plugin-dependency", d)
            for path in self.children(self.find_in(p, "configuration/annotationProcessorPaths")):
                add("annotationProcessorPath", path)
        return out

    def annotation_processor_paths(self) -> list[tuple[Any, Any]]:
        """maven-compiler-plugin의 ``<annotationProcessorPaths>`` 항목을 모두 반환한다.
        각 항목은 (요소, 프로필 요소) 쌍이다. 프로필 밖이면 프로필 요소는 None이다.

        Looks at `<build>` and each `<profile>`'s `<build>`, plugins and plugin management, the plugin's
        own and each execution's `<configuration>`. Other plugins' configurations are not processor paths."""
        out: list[tuple[Any, Any]] = []
        scopes = [(self._root, None)] + [(p, p) for p in self.children(self.child(self._root, "profiles"), "profile")]
        for base, prof in scopes:
            build = self.child(base, "build")
            for plugins in (self.child(build, "plugins"), self.find_in(build, "pluginManagement/plugins")
                            if build is not None else None):
                for pl in self.children(plugins, "plugin"):
                    if self.plugin_key(pl) != f"{DEFAULT_PLUGIN_GROUP}:maven-compiler-plugin":
                        continue
                    confs = [self.child(pl, "configuration")]
                    confs += [self.child(ex, "configuration")
                              for ex in self.children(self.child(pl, "executions"), "execution")]
                    for conf in confs:
                        for el in self.children(self.child(conf, "annotationProcessorPaths")):
                            out.append((el, prof))
        return out

    def find_in(self, el: Any, path: str) -> Any:
        """임의 요소 ``el`` 아래에서 슬래시 경로의 요소를 찾는다. 없으면 None을 반환한다."""
        for part in [p for p in path.split("/") if p]:
            el = self.child(el, part)
            if el is None:
                return None
        return el

    @_mutator
    def set_ref_version(self, el: Any, version: str | None) -> None:
        """의존성 같은 요소에 버전 문자열을 그대로 쓴다. None이면 ``<version>``을 지운다.
        속성 참조는 따라가지 않는다."""
        self._set_child_text(el, "version", version)

    @_mutator
    def remove_version(self, el: Any) -> None:
        """의존성 같은 요소의 ``<version>``만 지운다. 그러면 부모 체인이나 dependencyManagement가 버전을 정한다.
        그 버전이 가리키던 속성은 그대로 둔다."""
        self._set_child_text(el, "version", None)

    @_mutator
    def rename_ref(self, el: Any, group_id: str, artifact_id: str) -> None:
        """의존성 같은 요소의 groupId와 artifactId를 바꾼다. 별칭 좌표를 정식 좌표로 바꿀 때 쓴다."""
        self._set_child_text(el, "groupId", group_id)
        self._set_child_text(el, "artifactId", artifact_id)

    # ------------------------------------------------------------------ 플러그인
    def plugin_elements(self, where: str = "build") -> list[Any]:
        """``<plugin>`` 요소 목록을 반환한다.
        ``where``가 ``build``면 ``<build><plugins>``, ``management``면 pluginManagement를 본다. ``all``이면 둘 다 본다."""
        out: list[Any] = []
        if where in ("build", "all"):
            out += self.children(self.find("build/plugins"), "plugin")
        if where in ("management", "all"):
            out += self.children(self.find("build/pluginManagement/plugins"), "plugin")
        return out

    def plugin_key(self, el: Any) -> str:
        """플러그인의 ``groupId:artifactId``를 반환한다.
        groupId가 없으면 Maven 기본값 org.apache.maven.plugins를 쓴다."""
        return f"{self.text_of(el, 'groupId') or DEFAULT_PLUGIN_GROUP}:{self.text_of(el, 'artifactId') or ''}"

    def _find_plugins(self, group_id: str, artifact_id: str, where: str) -> list[Any]:
        key = f"{group_id or DEFAULT_PLUGIN_GROUP}:{artifact_id}"
        return [p for p in self.plugin_elements(where) if self.plugin_key(p) == key]

    def find_plugins(self, group_id: str, artifact_id: str, where: str = "all") -> list[Any]:
        """이 g:a의 플러그인 요소 목록을 반환한다. 기본으로는 build와 pluginManagement를 모두 본다."""
        return self._find_plugins(group_id, artifact_id, where)

    def _plugin_info(self, el: Any) -> PluginInfo:
        conf = self.child(el, "configuration")
        return PluginInfo(group_id=self.text_of(el, "groupId") or DEFAULT_PLUGIN_GROUP,
                          artifact_id=self.text_of(el, "artifactId") or "",
                          version=self.text_of(el, "version") or None,
                          configuration=_to_value(conf) if conf is not None and len(conf) else {})

    def plugins(self) -> list[PluginInfo]:
        """``<build><plugins>``의 PluginInfo 목록을 반환한다. configuration은 dict로 담는다."""
        return [self._plugin_info(p) for p in self.plugin_elements("build")]

    def managed_plugins(self) -> list[PluginInfo]:
        """pluginManagement의 PluginInfo 목록을 반환한다."""
        return [self._plugin_info(p) for p in self.plugin_elements("management")]

    def has_plugin(self, group_id: str, artifact_id: str, where: str = "build") -> bool:
        """이 g:a 플러그인이 있는지 반환한다. 기본으로는 ``<build><plugins>``만 본다."""
        return bool(self._find_plugins(group_id, artifact_id, where))

    @_mutator
    def add_plugin(self, plugin: PluginInfo, if_absent: bool = True,
                   executions: list[dict[str, Any]] | None = None) -> None:
        """``<build><plugins>``에 플러그인을 추가한다.
        이미 있으면 ``if_absent``일 때 그대로 두고, 아니면 버전과 configuration을 바꾼다.
        설정이 같으면 손대지 않는다. 그래서 두 번 호출해도 문서가 바뀌지 않는다.

        `configuration` dict becomes nested elements; `executions` e.g. [{"goals": ["repackage"]}] becomes
        <executions><execution><goals><goal>repackage</goal>…"""
        existing = self._find_plugins(plugin.group_id, plugin.artifact_id, "build")
        if existing:
            if if_absent:
                return
            el = existing[0]
            if plugin.version:
                self._set_child_text(el, "version", plugin.version)
            if plugin.configuration:
                old = self.child(el, "configuration")
                # 같은 호출을 다시 해도 문서가 바뀌지 않게 설정이 같으면 그대로 둔다
                if old is None or _to_value(old) != _stringify(plugin.configuration):
                    if old is not None:
                        self.remove_node(old)
                    conf = self._build_value(el, "configuration", plugin.configuration)
                    self._position_new(el, conf)
                    self.reindent(conf)
            return
        plugins = self.ensure_path("build/plugins")
        el = etree.SubElement(plugins, self.q("plugin"))
        plugins.remove(el)
        self._append(plugins, el)
        etree.SubElement(el, self.q("groupId")).text = plugin.group_id or DEFAULT_PLUGIN_GROUP
        etree.SubElement(el, self.q("artifactId")).text = plugin.artifact_id
        if plugin.version:
            etree.SubElement(el, self.q("version")).text = plugin.version
        if executions:
            ex = etree.SubElement(el, self.q("executions"))
            for e in executions:
                self._build_value(ex, "execution", e)
        if plugin.configuration:
            self._build_value(el, "configuration", plugin.configuration)
        self.reindent(el)

    @_mutator
    def set_plugin_version(self, group_id: str, artifact_id: str, version: str) -> None:
        """build와 pluginManagement에서 이 플러그인의 버전을 바꾼다.
        버전이 이 pom의 ``${prop}``이면 속성 값을 바꾼다."""
        for p in self._find_plugins(group_id, artifact_id, "all"):
            self._set_version_el(p, version)

    @_mutator
    def remove_plugin(self, group_id: str, artifact_id: str) -> None:
        """build와 pluginManagement에서 이 플러그인을 지운다. 비게 된 상위 요소도 지운다."""
        for p in self._find_plugins(group_id, artifact_id, "all"):
            parent = p.getparent()
            self.remove_node(p)
            self._remove_if_empty(parent)
        self._remove_if_empty(self.find("build/pluginManagement"))
        self._remove_if_empty(self.child(self._root, "build"))

    @_mutator
    def remove_build_plugins_except(self, keys: Iterable[str]) -> None:
        """``<build><plugins>``에서 ``keys``에 없는 플러그인을 모두 지운다. pluginManagement는 그대로 둔다."""
        keep = set(keys)
        for p in self.plugin_elements("build"):
            if self.plugin_key(p) not in keep:
                self.remove_node(p)
        plugins = self.find("build/plugins")
        self._remove_if_empty(plugins)
        self._remove_if_empty(self.child(self._root, "build"))

    @_mutator
    def remove_element(self, path: str) -> None:
        """``build/finalName`` 같은 경로의 요소를 지운다. 그 때문에 비게 된 부모 요소도 지운다."""
        el = self.find(path)
        if el is not None:
            parent = el.getparent()
            self.remove_node(el)
            if parent is not self._root:
                self._remove_if_empty(parent)


# ---------------------------------------------------------------------- 모듈 도우미
def _singular(name: str) -> str:
    """목록 요소 이름의 단수형을 반환한다. ``goals``는 ``goal``, ``dependencies``는 ``dependency``다.
    복수형이 아니면 ``item``을 반환한다."""
    if name.endswith("ies"):
        return name[:-3] + "y"
    if name.endswith(("ses", "xes")):
        return name[:-2]
    if name.endswith("s") and len(name) > 1:
        return name[:-1]
    return "item"


def _to_value(el: Any) -> Any:
    """요소를 파이썬 값(텍스트, dict, list)으로 바꾼다.
    같은 이름의 자식만 반복되면 list가 된다. ``add_plugin``이 기존 configuration과 비교할 때 쓴다."""
    kids = [c for c in el if _is_el(c)]
    if not kids:
        return (el.text or "").strip()
    names = [_local(c) for c in kids]
    if len(names) > 1 and len(set(names)) == 1:          # <goals><goal>a</goal><goal>b</goal></goals>
        return [_to_value(c) for c in kids]
    out: dict[str, Any] = {}
    for c in kids:
        k = _local(c)
        v = _to_value(c)
        # 다른 이름과 섞여 반복되는 이름은 list로 모은다
        if k in out:
            out[k] = (out[k] if isinstance(out[k], list) else [out[k]]) + [v]
        else:
            out[k] = v
    return out


def _stringify(value: Any) -> Any:
    """설정 dict의 값을 XML 텍스트 형태로 바꾼다. bool은 true/false가 된다.
    ``_to_value`` 결과와 같은 모양으로 비교하기 위해서다."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, dict):
        return {str(k): _stringify(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_stringify(v) for v in value]
    return "" if value is None else str(value)
