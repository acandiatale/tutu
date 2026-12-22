"""애플리케이션 컨텍스트 XML에서 Boot가 대신 등록하는 빈을 빼고, 남는 파일의 새 바이트를 만드는 모듈.
원본 바이트에서 해당 요소의 구간만 잘라 내거나 바꾼다.

Contract: docs/FW-UPGRADE.md sections 6 and 7; records in ``sbmig/fwupgrade/model.py``. Entry functions:
``read_context`` (one file), ``plan_context`` (every root context file plus what they import, resolved by the
caller), ``apply_spans``. ``read_xml_bytes`` is the wall for the caller that reads a file of the project.

The XML layer (``parse_xml``) is shared by ``datasource``, ``dispatcher``, ``xmlfix`` and ``xmlns``:
- the bytes are first parsed by lxml with entities, DTD loading and network off and without ``huge_tree``
  (libxml2's depth and amplification limits apply); a file lxml refuses is unreadable;
- then a linear scanner over the bytes records every element with its byte offsets (start tag, content, end tag)
  and every attribute with the offsets of its name and value. Both must agree on the number of elements, else the
  file is unreadable. Only ASCII-compatible encodings are accepted (UTF-8, EUC-KR, MS949 …): every byte the scanner
  looks for (``< > " ' = /`` and white space) is ASCII and never a trail byte of those encodings;
- values are decoded with the declared encoding; the five predefined entities and character references are
  expanded, any other entity reference makes the value "not plain" (never treated as a literal).
Nothing is re-serialised: edits are ``SpanEdit`` ranges on the original bytes.

Decisions (``plan_context``), in this order, over all files together:
1. placeholder configurers (6.2); 2. the datasource (6.3, ``datasource.decide``); 3. core beans (6.1);
4. a file whose last declaration was removed is deleted when every ``<import>`` of the set could be resolved; the
   imports that point at it are removed; 5. section 7 (``xmlfix.fix_spring_xml``) on every file that stays.
Only top-level declarations are touched: a declaration inside a nested ``<beans profile=…>`` counts (ids, the
datasource count) but is never removed, and an inner bean is never a declaration. A removed bean with extra names
(``name="a,b"``) leaves one ``<alias>`` per extra name. Removal takes the white space of the element's own line when
the element is alone on it; comments are always kept. An item's ``what`` holds names and counts only."""
from __future__ import annotations

import bisect
import codecs
import contextlib
import gc
import hashlib
import os
import posixpath
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from sbmig.fwconvert.datasource import WALL_WORDS, may_carry_credentials
from sbmig.fwupgrade.model import Bean, BeanProp, ContextFile, ContextPlan, Item, Prop, SpanEdit

BEANS_NS = "http://www.springframework.org/schema/beans"
P_NS = "http://www.springframework.org/schema/p"
C_NS = "http://www.springframework.org/schema/c"
DEFAULT_MAX_XML_KB = 4096
# 공개 기록에 값을 남기지 않는 속성 이름의 일부. 대소문자는 가리지 않는다
SECRET_WORDS = ("password", "passwd", "pwd", "secret", "credential", "token", "apikey", "privatekey")
# 해석기에 넘기기 전에 거르는 인코딩. 스캐너가 찾는 ASCII 바이트가 다른 뜻을 가질 수 있다
_WIDE_BOMS = (b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00")

_DECL_ENCODING = re.compile(rb"^\s*<\?xml[^>]{0,200}?encoding\s*=\s*[\"']([A-Za-z0-9._:-]{1,40})[\"']")
_NAME = re.compile(rb"[^\s/>]+")
_ATTR = re.compile(rb"\s+([^\s=/>\"']+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")
_TAG_END = re.compile(rb"\s*(/?)>")
_END_TAG = re.compile(rb"</([^\s>]+)\s*>")
_DOCTYPE_TOKEN = re.compile(rb"<!--|[\[\]\"'>]")
_ENTITY = re.compile(r"&(?:#([0-9]{1,7})|#x([0-9A-Fa-f]{1,6})|(lt|gt|amp|quot|apos));")
_PREDEFINED = {"lt": "<", "gt": ">", "amp": "&", "quot": '"', "apos": "'"}
_NAME_SPLIT = re.compile(r"[,;\s]+")
# 플레이스홀더 하나로만 된 값. 기본값이 있으면 둘째 묶음이다
_SINGLE_PLACEHOLDER = re.compile(r"^\$\{([^${}:]+)(?::([^${}]*))?\}$")
# 인증 정보 검사를 건너뛰어도 되는 값. @, %, =, 공백 같은 문자가 없다
_SIMPLE_VALUE = re.compile(r"^[A-Za-z0-9_.$#/:,-]*$")
# 같은 바이트를 여러 번 읽지 않도록 최근 결과를 둔다. 키는 바이트의 해시와 크기 제한이다
_PARSE_CACHE: dict[tuple[bytes, int], tuple[bytes, XmlDoc | None, str]] = {}
_PARSE_CACHE_SIZE = 8
_WALL_RX = re.compile("|".join(re.escape(w) for w in WALL_WORDS), re.IGNORECASE)
_SECRET_RX = re.compile("|".join(re.escape(w) for w in SECRET_WORDS), re.IGNORECASE)


@contextlib.contextmanager
def gc_paused():
    """객체를 많이 만드는 동안 순환 참조 수거를 멈춘다. 끝나면 원래 상태로 되돌린다.

    The scanner builds parent / child cycles that all stay alive; the cyclic collector would walk the whole growing
    heap again and again, which made a 2 MB file cost more than twice a 1 MB one. Nothing here creates garbage."""
    was = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was:
            gc.enable()


# 읽지 못한 파일의 이유 코드. ``UNREADABLE`` 항목과 ``problem``에 이 코드만 쓴다
UNREADABLE_REASONS = ("empty", "too-large", "encoding", "not-well-formed", "structure", "not-beans-root",
                      "not-regular-file", "cannot-read")


class _Bad(Exception):
    """스캐너가 구조를 이해하지 못했을 때 내부에서 쓰는 예외."""


# ---- XML 바이트 읽기 -------------------------------------------------------------------


@dataclass
class XmlAttr:
    """시작 태그의 속성 하나와 그 바이트 위치를 담는 클래스.
    ``plain``이 False면 값에 미리 정의되지 않은 엔티티 참조가 있다."""
    qname: str
    prefix: str
    local: str
    ns: str
    value: str
    plain: bool
    raw: bytes
    start: int          # 속성 이름의 시작
    name_end: int
    vstart: int         # 따옴표 안쪽 시작
    vend: int
    end: int            # 닫는 따옴표 다음


@dataclass
class XmlElement:
    """요소 하나와 그 바이트 위치를 담는 클래스. ``end``는 끝 태그 다음 위치다."""
    qname: str
    prefix: str
    local: str
    ns: str
    start: int
    tag_end: int
    close_start: int
    end: int
    self_closing: bool
    attrs: list[XmlAttr] = field(default_factory=list)
    children: list[XmlElement] = field(default_factory=list)
    parent: XmlElement | None = None
    nsmap: dict[str, str] = field(default_factory=dict)

    def attr(self, qname: str) -> XmlAttr | None:
        """이름이 ``qname``인 속성을 반환한다. 없으면 None이다."""
        for a in self.attrs:
            if a.qname == qname:
                return a
        return None

    def get(self, qname: str, default: str = "") -> str:
        """속성 값을 반환한다. 없으면 ``default``다."""
        a = self.attr(qname)
        return a.value if a is not None else default


@dataclass
class XmlDoc:
    """읽은 XML 파일 하나. 요소는 문서 순서대로 ``elements``에 있다."""
    data: bytes
    encoding: str
    root: XmlElement
    elements: list[XmlElement]
    # 같은 문서에서 이미 구한 선언 목록. 키는 경로와 비밀 속성 이름이다
    memo: dict = field(default_factory=dict, repr=False, compare=False)


def max_xml_bytes(rules) -> int:
    """규칙의 ``files.max_xml_kb``를 바이트로 바꿔 반환한다. 값이 없거나 잘못되면 기본값을 쓴다."""
    try:
        kb = int(rules.get("files.max_xml_kb", DEFAULT_MAX_XML_KB)) if rules is not None else DEFAULT_MAX_XML_KB
    except (TypeError, ValueError):
        kb = DEFAULT_MAX_XML_KB
    return max(1, kb) * 1024


def read_xml_bytes(path: Path, rules) -> tuple[bytes | None, str]:
    """프로젝트의 XML 파일을 읽어 (바이트, 문제)를 반환한다. 읽지 못하면 바이트가 None이고 문제에 이유 코드가 있다.
    링크, 이름 있는 파이프, 장치 파일은 열지 않는다. ``files.max_xml_kb``보다 큰 파일은 읽지 않는다.

    The file is opened with ``O_NOFOLLOW | O_NONBLOCK`` and checked again with ``fstat`` after opening; at most
    the cap plus one byte is read. Nothing raises for a bad file."""
    limit = max_xml_bytes(rules)
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None, "not-regular-file"
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(path, flags)
    except OSError:
        return None, "cannot-read"
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None, "not-regular-file"
        with os.fdopen(fd, "rb", closefd=True) as fh:
            fd = -1
            data = fh.read(limit + 1)
    except OSError:
        return None, "cannot-read"
    finally:
        if fd >= 0:
            os.close(fd)
    if len(data) > limit:
        return None, "too-large"
    return data, ""


def _encoding(data: bytes) -> tuple[str, str]:
    """BOM과 XML 선언을 보고 파일의 인코딩을 정해 (인코딩, 문제)를 반환한다. 선언이 없으면 ``utf-8``이다.
    뒤의 스캐너가 ``<``, ``"`` 같은 ASCII 바이트로 태그를 찾으므로 그 바이트가 그대로인 인코딩만 받는다.
    UTF-16처럼 맞지 않거나 모르는 인코딩이면 문제가 ``encoding``이다. 그 파일은 읽지 못한 것으로 본다."""
    if any(data.startswith(b) for b in _WIDE_BOMS) or b"\x00" in data[:4]:
        return "", "encoding"
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8", ""
    m = _DECL_ENCODING.match(data)
    if not m:
        return "utf-8", ""
    name = m.group(1).decode("ascii")
    try:
        enc = codecs.lookup(name).name
    except LookupError:
        enc = "cp949" if "949" in name else ""
    if not enc:
        return "", "encoding"
    if enc.replace("_", "-") in ("utf-16", "utf-32", "utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be"):
        return "", "encoding"
    if b"<".decode(enc, "replace") != "<" or "<\"'=/> \t\r\n".encode(enc, "replace") != b"<\"'=/> \t\r\n":
        return "", "encoding"
    return enc, ""


def _lxml_elements(data: bytes) -> tuple[int, str]:
    """lxml로 XML이 올바른지 확인하고 (요소 수, 문제)를 반환한다. 이 수가 스캐너가 센 수와 같아야 결과를 믿는다.
    올바르지 않으면 -1과 ``not-well-formed``다. 엔티티, DTD, 네트워크는 쓰지 않는다."""
    # collect_ids=False는 쓰지 않는다. 이 값을 주면 libxml2가 DOCTYPE의 외부 DTD를 읽으려다 실패한다
    parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True, dtd_validation=False,
                             huge_tree=False, remove_comments=False, remove_pis=False)
    try:
        root = etree.fromstring(data, parser)
    except (etree.XMLSyntaxError, ValueError):
        return -1, "not-well-formed"
    if root is None:
        return -1, "not-well-formed"
    return sum(1 for _ in root.iter(etree.Element)), ""


def _decode_value(raw: bytes, enc: str) -> tuple[str, bool]:
    """속성 값의 바이트를 XML 규칙대로 읽는다. 탭과 줄바꿈은 공백이 된다.
    (글, 값을 다 알 수 있는지)를 반환한다. 풀 수 없는 엔티티가 있으면 두 번째 값이 False다."""
    text = raw.decode(enc, "replace")
    if b"\t" in raw or b"\n" in raw or b"\r" in raw:
        text = text.replace("\t", " ").replace("\n", " ").replace("\r", " ")
    return _expand_entities(text)


def _expand_entities(text: str) -> tuple[str, bool]:
    """``&lt;``나 ``&#44;`` 같은 참조를 문자로 바꿔 (글, 값을 다 알 수 있는지)를 반환한다.
    둘째 값이 False면 DTD에서 정의한 엔티티처럼 풀 수 없는 참조가 남아 있다. 그런 값은 설정으로 옮기지 않는다."""
    if "&" not in text:
        return text, True
    plain = True

    def sub(m: re.Match[str]) -> str:
        nonlocal plain
        try:
            if m.group(1):
                return chr(int(m.group(1)))
            if m.group(2):
                return chr(int(m.group(2), 16))
        except (ValueError, OverflowError):
            plain = False
            return m.group(0)
        return _PREDEFINED[m.group(3)]

    out = _ENTITY.sub(sub, text)
    # 미리 정의된 것 말고 다른 엔티티 참조가 남아 있으면 그대로의 값이 아니다
    if "&" in _ENTITY.sub("", text):
        plain = False
    return out, plain


def _skip_doctype(data: bytes, i: int) -> int:
    """``i``에서 시작하는 ``<!DOCTYPE …>``을 건너뛰고 그다음 위치를 반환한다.
    안쪽의 ``[…]``, 따옴표, 주석에 든 ``>``는 끝으로 보지 않는다. 끝을 찾지 못하면 ``_Bad``를 던진다."""
    depth, pos = 0, i + 2
    while True:
        m = _DOCTYPE_TOKEN.search(data, pos)
        if not m:
            raise _Bad("doctype")
        tok = m.group(0)
        if tok == b"<!--":
            j = data.find(b"-->", m.end())
            if j < 0:
                raise _Bad("comment")
            pos = j + 3
        elif tok in (b'"', b"'"):
            j = data.find(tok, m.end())
            if j < 0:
                raise _Bad("quote")
            pos = j + 1
        elif tok == b"[":
            depth += 1
            pos = m.end()
        elif tok == b"]":
            depth -= 1
            pos = m.end()
        else:
            if depth <= 0:
                return m.end()
            pos = m.end()


def _split_qname(qname: str) -> tuple[str, str]:
    """``접두사:이름``을 둘로 나눈다. 접두사가 없으면 첫 값이 빈 문자열이다."""
    pre, sep, local = qname.partition(":")
    return (pre, local) if sep else ("", qname)


def _scan(data: bytes, enc: str) -> list[XmlElement]:
    """XML 바이트를 처음부터 한 번 읽어 모든 요소를 문서 순서대로 반환한다. 첫 요소가 루트다.
    요소와 속성마다 바이트 위치를 남긴다. 그래야 원본에서 그 구간만 잘라 내거나 바꾸고 나머지를 그대로 둘 수 있다.
    태그의 짝이 맞지 않거나 루트가 둘인 것처럼 구조를 읽을 수 없으면 ``_Bad``를 던진다."""
    elements: list[XmlElement] = []
    stack: list[XmlElement] = []
    pos, n = 0, len(data)
    while pos < n:
        i = data.find(b"<", pos)
        if i < 0:
            break
        if data.startswith(b"<!--", i):
            j = data.find(b"-->", i + 4)
            if j < 0:
                raise _Bad("comment")
            pos = j + 3
            continue
        if data.startswith(b"<![CDATA[", i):
            j = data.find(b"]]>", i + 9)
            if j < 0:
                raise _Bad("cdata")
            pos = j + 3
            continue
        if data.startswith(b"<?", i):
            j = data.find(b"?>", i + 2)
            if j < 0:
                raise _Bad("pi")
            pos = j + 2
            continue
        if data.startswith(b"<!", i):
            pos = _skip_doctype(data, i)
            continue
        if data.startswith(b"</", i):
            m = _END_TAG.match(data, i)
            if not m or not stack:
                raise _Bad("end tag")
            el = stack.pop()
            if m.group(1).decode(enc, "replace") != el.qname:
                raise _Bad("end tag")
            el.close_start, el.end = i, m.end()
            pos = m.end()
            continue
        m = _NAME.match(data, i + 1)
        if not m:
            raise _Bad("start tag")
        qname = m.group(0).decode(enc, "replace")
        p = m.end()
        raw_attrs = []
        while True:
            am = _ATTR.match(data, p)
            if not am:
                break
            g = 2 if am.group(2) is not None else 3
            raw_attrs.append((am.group(1).decode(enc, "replace"), am.start(1), am.end(1), am.group(g),
                              am.start(g), am.end(g), am.end()))
            p = am.end()
        em = _TAG_END.match(data, p)
        if not em:
            raise _Bad("start tag")
        parent = stack[-1] if stack else None
        nsmap = dict(parent.nsmap) if parent else {"xml": "http://www.w3.org/XML/1998/namespace"}
        for an, *_rest in raw_attrs:
            if an == "xmlns" or an.startswith("xmlns:"):
                value, _plain = _decode_value(_rest[2], enc)
                nsmap["" if an == "xmlns" else an[6:]] = value
        prefix, local = _split_qname(qname)
        el = XmlElement(qname=qname, prefix=prefix, local=local, ns=nsmap.get(prefix, ""), start=i,
                        tag_end=em.end(), close_start=em.end(), end=em.end(), self_closing=bool(em.group(1)),
                        parent=parent, nsmap=nsmap)
        for an, s, ne, raw, vs, ve, e in raw_attrs:
            value, plain = _decode_value(raw, enc)
            ap, al = _split_qname(an)
            ans = "" if not ap or an.startswith("xmlns") else nsmap.get(ap, "")
            el.attrs.append(XmlAttr(qname=an, prefix=ap, local=al, ns=ans, value=value, plain=plain, raw=raw,
                                    start=s, name_end=ne, vstart=vs, vend=ve, end=e))
        if parent is not None:
            parent.children.append(el)
        elif elements:
            raise _Bad("second root")
        elements.append(el)
        if not el.self_closing:
            stack.append(el)
        pos = em.end()
    if stack or not elements:
        raise _Bad("unclosed")
    return elements


def parse_xml(data: bytes, rules=None) -> tuple[XmlDoc | None, str]:
    """XML 바이트를 읽어 (문서, 문제)를 반환한다. 읽지 못하면 문서가 None이고 문제에 이유 코드가 있다.
    ``files.max_xml_kb``보다 큰 바이트는 읽지 않는다. 엔티티를 풀지 않고 DTD와 네트워크도 쓰지 않는다."""
    if not data:
        return None, "empty"
    limit = max_xml_bytes(rules)
    if len(data) > limit:
        return None, "too-large"
    key = (hashlib.sha256(data).digest(), limit)
    hit = _PARSE_CACHE.get(key)
    if hit is not None and hit[0] == data:
        return hit[1], hit[2]
    doc, problem = _parse(data)
    if len(_PARSE_CACHE) >= _PARSE_CACHE_SIZE:
        _PARSE_CACHE.pop(next(iter(_PARSE_CACHE)))
    _PARSE_CACHE[key] = (data, doc, problem)
    return doc, problem


def _parse(data: bytes) -> tuple[XmlDoc | None, str]:
    """캐시 없이 XML을 읽는다. lxml로 올바른 XML인지 확인한 뒤 스캐너로 위치를 구한다.
    두 결과의 요소 수가 다르면 스캐너가 구조를 잘못 읽은 것이므로 ``structure`` 문제로 반환한다."""
    enc, problem = _encoding(data)
    if problem:
        return None, problem
    count, problem = _lxml_elements(data)
    if problem:
        return None, problem
    try:
        with gc_paused():
            elements = _scan(data, enc)
    except _Bad:
        return None, "structure"
    if len(elements) != count:
        return None, "structure"
    return XmlDoc(data=data, encoding=enc, root=elements[0], elements=elements), ""


def element_text(doc: XmlDoc, el: XmlElement) -> tuple[str, bool]:
    """요소 안의 글자를 반환한다. CDATA는 그대로 쓰고 주석은 뺀다.
    자식 요소가 있거나 미리 정의되지 않은 엔티티가 있으면 둘째 값이 False다."""
    if el.self_closing:
        return "", True
    if el.children:
        return "", False
    data, enc = doc.data, doc.encoding
    pos, end = el.tag_end, el.close_start
    parts: list[str] = []
    plain = True
    while pos < end:
        i = data.find(b"<", pos, end)
        chunk_end = end if i < 0 else i
        if chunk_end > pos:
            text, ok = _expand_entities(data[pos:chunk_end].decode(enc, "replace"))
            parts.append(text)
            plain = plain and ok
        if i < 0:
            break
        if data.startswith(b"<![CDATA[", i):
            j = data.find(b"]]>", i + 9, end)
            parts.append(data[i + 9:j].decode(enc, "replace"))
            pos = j + 3
        elif data.startswith(b"<!--", i):
            pos = data.find(b"-->", i + 4, end) + 3
        elif data.startswith(b"<?", i):
            pos = data.find(b"?>", i + 2, end) + 2
        else:
            return "", False
    return "".join(parts), plain


def apply_spans(data: bytes, edits: list[SpanEdit]) -> bytes:
    """``edits``의 구간을 바꾼 새 바이트를 반환한다. 나머지 바이트는 그대로다.
    구간이 겹치거나 범위를 벗어나면 ``ValueError``를 던진다. 호출하는 쪽의 잘못이다."""
    out: list[bytes] = []
    pos = 0
    for e in sorted(edits, key=lambda x: (x.start, x.end)):
        if e.start < pos or e.end < e.start or e.end > len(data):
            raise ValueError(f"span edits overlap or leave the data: [{e.start}, {e.end})")
        out.append(data[pos:e.start])
        out.append(e.data)
        pos = e.end
    out.append(data[pos:])
    return b"".join(out)


# ---- 빈 선언 읽기 ----------------------------------------------------------------------


def single_placeholder(value: str) -> tuple[str, str | None] | None:
    """값이 ``${key}`` 또는 ``${key:default}`` 하나로만 되어 있으면 (키, 기본값)을 반환한다. 아니면 None이다."""
    m = _SINGLE_PLACEHOLDER.match(value.strip())
    if not m:
        return None
    return m.group(1).strip(), m.group(2)


def is_literal(value: str) -> bool:
    """플레이스홀더(``${…}``)와 SpEL 식(``#{…}``)이 없는 값이면 True를 반환한다.
    True면 실행하지 않아도 값을 알 수 있다. 그래서 그 값을 보고 판단해도 된다."""
    return "${" not in value and "#{" not in value


def _secret_extra(rules) -> tuple[str, ...]:
    """규칙이 비밀 값이라고 더 정한 속성 이름을 소문자로 반환한다. 기본 단어는 ``SECRET_WORDS``다."""
    return tuple(s.lower() for s in (rules.strs("datasource.secret_props") if rules is not None else []))


def _secret_name(name: str, extra: tuple[str, ...]) -> bool:
    """비밀 값을 담는 속성으로 보이는 이름이면 True를 반환한다. 비밀 단어가 들어 있거나 규칙이 정한 이름이다."""
    return bool(_SECRET_RX.search(name)) or (bool(extra) and name.lower() in extra)


@dataclass
class PropRec:
    """빈 속성 하나의 내부 기록. 값은 이 모듈과 datasource 모듈 안에서만 쓴다.

    ``kind``: value | ref | other. ``plain`` = the value is a plain literal string (no custom entity).
    ``name_attr`` is the attribute that carries the property's name (``name="…"`` of ``<property>``, or the ``p:``
    attribute itself) so that a rename edits exactly those bytes."""
    name: str
    kind: str
    value: str = ""
    plain: bool = True
    element: XmlElement | None = None
    name_attr: XmlAttr | None = None
    p_attr: bool = False


@dataclass
class Decl:
    """컨텍스트 XML의 최상위 선언 하나의 내부 기록. 공개 기록은 ``bean``이다."""
    path: str
    el: XmlElement
    bean: Bean
    props: list[PropRec] = field(default_factory=list)
    extras: list[str] = field(default_factory=list)     # property, constructor-arg, description 밖의 자식 요소
    defines: list[str] = field(default_factory=list)    # 이 선언이 정의하는 이름(id, name, alias)

    @property
    def profile(self) -> bool:
        """중첩된 ``<beans>`` 안의 선언이면 True를 반환한다. ``profile`` 속성이 있는지는 보지 않는다.
        실행할 때 켜질지 알 수 없는 선언으로 보고 지우지 않는다."""
        return self.bean.nested


def beans_root(doc: XmlDoc) -> bool:
    """루트 요소가 Spring의 ``<beans>``이면 True를 반환한다. DTD 꼴의 이름공간 없는 ``<beans>``도 된다."""
    return doc.root.local == "beans" and doc.root.ns in (BEANS_NS, "")


def in_beans_ns(el: XmlElement, root: XmlElement) -> bool:
    """요소가 루트 ``<beans>``와 같은 이름공간에 있으면 True를 반환한다. ``<bean>`` 같은 Spring 기본 요소라는 뜻이다.
    접두사가 아니라 이름공간으로 비교하므로 접두사를 붙여 쓴 파일도 맞게 읽는다."""
    return el.ns == root.ns


def _props_of(doc: XmlDoc, el: XmlElement) -> tuple[list[PropRec], int, list[str]]:
    """``<bean>`` 하나의 내용을 읽어 (속성 목록, 생성자 인수 수, 그 밖의 자식 요소 이름)을 반환한다.
    ``<property>``와 ``p:이름`` 속성을 같은 목록에 담는다. ``c:`` 속성은 생성자 인수로 센다.
    그 밖의 자식 요소가 있으면 빈의 동작을 다 알 수 없다. 그런 빈은 지우거나 옮기지 않고 남긴다."""
    props: list[PropRec] = []
    ctor = 0
    extras: list[str] = []
    root_ns = doc.root.ns
    for ch in el.children:
        if ch.ns != root_ns:
            extras.append(ch.local)
            continue
        if ch.local == "property":
            props.append(_property(doc, ch))
        elif ch.local == "constructor-arg":
            ctor += 1
        elif ch.local != "description":
            extras.append(ch.local)
    for a in el.attrs:
        if a.ns == P_NS:
            if a.local.endswith("-ref"):
                props.append(PropRec(a.local[:-4], "ref", a.value, a.plain, None, a, True))
            else:
                props.append(PropRec(a.local, "value", a.value, a.plain, None, a, True))
        elif a.ns == C_NS:
            ctor += 1
    return props, ctor, extras


def _property(doc: XmlDoc, ch: XmlElement) -> PropRec:
    """``<property>`` 하나를 읽는다. 속성으로 쓴 값과 ``<value>``, ``<ref>`` 자식으로 쓴 값을 같은 기록으로 만든다.
    list, map, 중첩 빈처럼 값 하나가 아닌 것은 ``kind``가 ``other``이고 값은 비어 있다."""
    name_attr = ch.attr("name")
    name = name_attr.value if name_attr is not None else ""
    if ch.attr("value") is not None:
        a = ch.attr("value")
        return PropRec(name, "value", a.value, a.plain, ch, name_attr)
    if ch.attr("ref") is not None:
        a = ch.attr("ref")
        return PropRec(name, "ref", a.value, a.plain, ch, name_attr)
    kids = [k for k in ch.children if k.local != "description"]
    if len(kids) == 1 and kids[0].ns == doc.root.ns:
        k = kids[0]
        if k.local == "value" and not k.children:
            text, plain = element_text(doc, k)
            return PropRec(name, "value", text, plain, ch, name_attr)
        if k.local == "ref":
            target = k.get("bean") or k.get("local") or k.get("parent")
            return PropRec(name, "ref", target, True, ch, name_attr)
    return PropRec(name, "other", "", True, ch, name_attr)


def shareable(name: str, value: str, rules) -> bool:
    """값을 공개 기록에 남겨도 되면 True를 반환한다.
    비밀 값일 수 있는 이름이면 기본값 없는 플레이스홀더만 된다. 인증 정보가 섞였을 수 있는 값은 안 된다."""
    return _shareable(name, value, _secret_extra(rules))


def _shareable(name: str, value: str, extra: tuple[str, ...]) -> bool:
    """``shareable``의 본체다. 속성마다 규칙을 다시 읽지 않도록 비밀 속성 이름(``extra``)을 미리 받는다."""
    if _secret_name(name, extra):
        ph = single_placeholder(value)
        return ph is not None and not (ph[1] or "")
    # 흔한 꼴의 값은 비싼 검사를 건너뛴다. 비밀번호를 뜻하는 말이 있으면 검사한다
    if _SIMPLE_VALUE.match(value) and not _WALL_RX.search(value):
        return True
    return not may_carry_credentials(value)


def _public_props(props: list[PropRec], extra: tuple[str, ...]) -> list[BeanProp]:
    """내부 속성 기록을 모듈 밖으로 내보낼 기록으로 바꾼다. 비밀 값일 수 있는 값은 이름만 남기고 뺀다."""
    out: list[BeanProp] = []
    for p in props:
        kind, value = p.kind, p.value
        # 남겨도 되는 값만 기록에 둔다. 아니면 값 없이 other로 남긴다
        if kind == "value" and not (p.plain and _shareable(p.name, value, extra)):
            kind, value = "other", ""
        out.append(BeanProp(name=p.name, kind=kind, value=value if kind != "other" else ""))
    return out


def split_names(value: str) -> list[str]:
    """이름이 여러 개 들어갈 수 있는 속성(``name``, ``depends-on``)을 Spring처럼 쉼표, 세미콜론, 공백으로 나눈다."""
    return [x for x in _NAME_SPLIT.split(value or "") if x]


def declarations(doc: XmlDoc, path: str, rules) -> list[Decl]:
    """``<beans>`` 바로 아래 선언과 중첩된 ``<beans profile>`` 안의 선언을 문서 순서대로 반환한다.
    중첩된 ``<beans>`` 안의 선언은 ``bean.nested``가 True다. 빈 안의 빈은 선언이 아니다."""
    extra = _secret_extra(rules)
    hit = doc.memo.get(("decls", path, extra))
    if hit is not None:
        return list(hit)
    with gc_paused():
        out = _declarations(doc, path, extra)
    doc.memo[("decls", path, extra)] = tuple(out)
    return out


def _declarations(doc: XmlDoc, path: str, extra: tuple[str, ...]) -> list[Decl]:
    """캐시 없이 선언 목록을 만든다. ``<description>``은 빼고, 중첩된 ``<beans>``는 그 안의 선언으로 펼친다."""
    out: list[Decl] = []
    root = doc.root
    todo: list[tuple[XmlElement, bool]] = [(c, False) for c in root.children]
    i = 0
    while i < len(todo):
        el, profile = todo[i]
        i += 1
        if el.ns == root.ns and el.local == "description":
            continue
        if el.ns == root.ns and el.local == "beans":
            # 중첩된 beans는 그 자리의 순서를 지키도록 바로 뒤에 펼친다
            todo[i:i] = [(c, True) for c in el.children]
            continue
        out.append(_decl(doc, path, el, profile, extra))
    return out


def _decl(doc: XmlDoc, path: str, el: XmlElement, profile: bool, extra: tuple[str, ...]) -> Decl:
    """최상위 요소 하나를 선언 기록으로 만든다. 이 선언이 정의하는 이름(id, name, 별칭)을 ``defines``에 모은다.
    ``<bean>``이면 클래스와 속성도 읽는다. ``<bean>``에 id가 없으면 첫 이름을 id로 본다.
    ``bean``은 모듈 밖으로 나가는 기록이라 비밀 값일 수 있는 값을 빼고 담는다."""
    attrs = {a.qname: a.value for a in el.attrs if not a.qname.startswith("xmlns")}
    bean = Bean(element=el.local, start=el.start, end=el.end,
                attrs={k: v for k, v in attrs.items() if _shareable(k, v, extra)})
    bean.nested = profile
    d = Decl(path=path, el=el, bean=bean)
    if el.local == "bean" and el.ns == doc.root.ns:
        names = split_names(el.get("name"))
        bean.id = el.get("id") or (names[0] if names else "")
        bean.names = [x for x in names if x != bean.id]
        bean.cls = el.get("class").strip()
        bean.simple = bean.cls.rsplit(".", 1)[-1]
        d.props, bean.ctor_args, d.extras = _props_of(doc, el)
        bean.props = _public_props(d.props, extra)
        d.defines = [x for x in [bean.id, *bean.names] if x]
    elif el.local == "alias" and el.ns == doc.root.ns:
        bean.id = el.get("alias")
        d.defines = [bean.id] if bean.id else []
    else:
        bean.id = el.get("id")
        d.defines = [bean.id] if bean.id else []
    return d


def read_context(data: bytes, path: str, rules) -> ContextFile:
    """컨텍스트 XML 파일 하나를 읽는다. 최상위 선언과 ``<import>``의 ``resource``를 담아 반환한다.
    읽지 못하거나 루트가 ``<beans>``가 아니면 ``ok``가 False이고 ``problem``에 이유 코드가 있다."""
    doc, problem = parse_xml(data, rules)
    if doc is None:
        return ContextFile(path=path, data=data, ok=False, problem=problem)
    if not beans_root(doc):
        return ContextFile(path=path, data=data, ok=False, problem="not-beans-root")
    decls = declarations(doc, path, rules)
    imports = [d.el.get("resource") for d in decls if d.bean.element == "import" and d.el.ns == doc.root.ns]
    return ContextFile(path=path, data=data, beans=[d.bean for d in decls], imports=imports)


# ---- 지우는 구간 ------------------------------------------------------------------------


def line_ending(data: bytes) -> bytes:
    """파일이 쓰는 줄바꿈을 반환한다. CRLF가 있으면 CRLF다."""
    return b"\r\n" if b"\r\n" in data else b"\n"


def removal_span(data: bytes, start: int, end: int) -> tuple[int, int]:
    """요소를 지울 구간을 반환한다. 요소가 혼자 있는 줄이면 그 줄의 들여쓰기와 줄바꿈까지 지운다.
    지운 줄의 위아래가 모두 빈 줄이면 아래 빈 줄도 지운다. 빈 줄이 두 줄 겹치지 않게 한다."""
    line_start = data.rfind(b"\n", 0, start) + 1
    if data[line_start:start].strip(b" \t") != b"":
        return start, end
    k = _line_end(data, end)
    if k < 0:
        return start, end
    if line_start > 0 and _blank_before(data, line_start):
        after = _line_end(data, k)
        if after > k and data[k:after].strip(b" \t\r\n") == b"":
            k = after
    return line_start, k


def _line_end(data: bytes, pos: int) -> int:
    """``pos`` 뒤가 공백과 줄바꿈뿐이면 그 줄바꿈 다음 위치를 반환한다. 다른 내용이 있으면 -1이다."""
    k = pos
    while k < len(data) and data[k:k + 1] in (b" ", b"\t"):
        k += 1
    if data.startswith(b"\r\n", k):
        return k + 2
    if data.startswith(b"\n", k):
        return k + 1
    return k if k == len(data) else -1


def _blank_before(data: bytes, line_start: int) -> bool:
    """``line_start``에서 시작하는 줄의 바로 앞 줄이 빈 줄이면 True를 반환한다."""
    prev_start = data.rfind(b"\n", 0, line_start - 1) + 1
    return data[prev_start:line_start].strip(b" \t\r\n") == b"" and prev_start < line_start


def indentation(data: bytes, start: int) -> bytes:
    """요소가 있는 줄의 들여쓰기 바이트를 반환한다. 앞에 다른 내용이 있으면 빈 바이트다."""
    line_start = data.rfind(b"\n", 0, start) + 1
    pre = data[line_start:start]
    return pre if pre.strip(b" \t") == b"" else b""


def alias_bytes(root: XmlElement, data: bytes, at: int, pairs: list[tuple[bytes, bytes]]) -> bytes:
    """``<alias name=… alias=…/>`` 요소들의 바이트를 반환한다. ``<beans>``의 접두사를 그대로 쓴다.
    ``pairs``는 이미 이스케이프된 (대상 이름, 별칭) 바이트다."""
    tag = (root.prefix + ":alias") if root.prefix else "alias"
    sep = line_ending(data) + indentation(data, at)
    return sep.join(b'<' + tag.encode("ascii") + b' name="' + n + b'" alias="' + a + b'"/>' for n, a in pairs)


def xml_attr_bytes(value: str, enc: str) -> bytes:
    """값을 XML 속성에 넣을 수 있게 이스케이프해서 그 파일 인코딩의 바이트로 반환한다. 원본 바이트에 끼워 넣을 때 쓴다.
    그 인코딩으로 쓸 수 없는 문자는 ``&#…;`` 참조로 바꾼다. 큰따옴표로 감싸는 값을 기준으로 한다."""
    esc = value.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")
    return esc.encode(enc, "xmlcharrefreplace")


# ---- 이름과 구간 -------------------------------------------------------------------------

# 항목에 쓸 수 있는 이름. 이보다 길거나 다른 문자가 있으면 항목에 쓰지 않는다
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_.$/-]{1,64}$")
# 이름으로 보는 문자. 이름은 이 문자들이 이어진 단어 전체가 같을 때만 쓰인 것으로 본다
_NAME_TOKEN = re.compile(r"[\w.$/-]+")
_NAME_ONLY = re.compile(r"^[\w.$/-]+$")
# SpEL 식과 그 안의 단어. 식 안에서는 점에서 단어를 나눈다
_SPEL = re.compile(r"#\{[^}]*\}")
_SPEL_WORD = re.compile(r"[\w$-]+")
# 단어 문자가 아닌 문자가 든 이름은 하나씩 찾는다. 이보다 많으면 모두 쓰인 것으로 본다
_MAX_ODD_NAMES = 32


def safe_names(names) -> list[str]:
    """항목에 써도 되는 이름만 골라 반환한다. 이름 문자로만 되어 있고 64자 이하인 이름이다."""
    return [n for n in names if n and _SAFE_NAME.match(n)]


def item_what(reason: str, names=()) -> str:
    """항목의 ``what``을 ``<reason>: <names>`` 꼴로 만든다. 쓸 이름이 없으면 ``<reason>``만 반환한다.
    ``reason``이 비어 있으면 이름만 쉼표로 이어 반환한다."""
    ns = safe_names(names)
    if not reason:
        return ", ".join(ns)
    return f"{reason}: {', '.join(ns)}" if ns else reason


def merge_spans(spans) -> list[tuple[int, int]]:
    """구간들을 정렬하고 겹치거나 맞닿은 것을 하나로 합쳐 반환한다.
    ``apply_spans``는 겹친 구간을 받지 않는다. 구간이 겹칠 수 있으면 먼저 이 함수로 합친다."""
    out: list[tuple[int, int]] = []
    for s, e in sorted(spans):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


class SpanIndex:
    """어떤 위치가 구간들 가운데 하나 안에 있는지 빠르게 확인하는 클래스.
    지울 구간 안에 있는 고침을 버릴 때 쓴다. 구간이 많아도 이진 탐색으로 찾는다."""

    def __init__(self, spans) -> None:
        self._spans = merge_spans(spans)
        self._starts = [s for s, _ in self._spans]

    def inside(self, pos: int) -> bool:
        """``pos``가 어느 구간 안에 있으면 True를 반환한다."""
        i = bisect.bisect_right(self._starts, pos) - 1
        return i >= 0 and pos < self._spans[i][1]


def _strip_comments(data: bytes) -> bytes:
    """주석을 공백 하나로 바꾼 바이트를 반환한다. CDATA 안의 ``<!--``는 주석이 아니다."""
    out: list[bytes] = []
    pos, n = 0, len(data)
    while pos < n:
        c = data.find(b"<!--", pos)
        d = data.find(b"<![CDATA[", pos)
        if c < 0 and d < 0:
            break
        if d >= 0 and (c < 0 or d < c):
            e = data.find(b"]]>", d + 9)
            e = n if e < 0 else e + 3
            out.append(data[pos:e])
            pos = e
            continue
        e = data.find(b"-->", c + 4)
        out.append(data[pos:c])
        out.append(b" ")
        pos = n if e < 0 else e + 3
    out.append(data[pos:])
    return b"".join(out)


def names_outside(doc: XmlDoc, spans, names) -> set[str]:
    """``names`` 가운데 파일에서 ``spans`` 밖 어딘가에 나오는 이름을 반환한다.
    속성 값과 요소 글은 세고 주석은 세지 않는다. 이름은 이름 문자로 된 단어 전체가 같을 때만 맞는다.

    Linear: the bytes outside the spans are joined, comments dropped, decoded once (entities expanded) and split
    into words of ``_NAME_TOKEN`` (letters, digits, ``_ . $ / -``): ``${shopDataSource.url}`` and
    ``urlMapping.title`` do not name ``shopDataSource`` / ``urlMapping``. Inside a SpEL expression ``#{…}`` the
    dot is property access, so ``#{shopDataSource.url}`` names ``shopDataSource``. A name that holds another character is
    searched as a substring, at most ``_MAX_ODD_NAMES`` of them (above that all count as found)."""
    wanted = [n for n in names if n]
    if not wanted:
        return set()
    data = doc.data
    parts: list[bytes] = []
    pos = 0
    for s, e in merge_spans(spans):
        parts.append(data[pos:s])
        pos = max(pos, e)
    parts.append(data[pos:])
    text, _plain = _expand_entities(_strip_comments(b" ".join(parts)).decode(doc.encoding, "replace"))
    tokens = set(_NAME_TOKEN.findall(text))
    # SpEL 식 안의 점은 속성을 읽는 것이다. #{ds.url}의 ds는 빈 이름이다
    for expr in _SPEL.findall(text):
        tokens.update(_SPEL_WORD.findall(expr))
    odd = [n for n in wanted if not _NAME_ONLY.match(n)]
    found: set[str] = set(odd) if len(odd) > _MAX_ODD_NAMES else {n for n in odd if n in text}
    found.update(n for n in wanted if n in tokens)
    return found


# ---- 계획 -------------------------------------------------------------------------------

# 기본 빈을 남긴 이유 코드. 항목은 ``<reason>: <빈 id>[, <속성이나 요소 이름>]`` 꼴이다
CORE_KEPT_REASONS = ("attribute", "constructor-arg", "child-element", "property", "property-twice", "other-class",
                     "other-id", "inside-profile", "parent-of-bean", "datasource-not-moved", "context-not-complete",
                     "property-override")
# 플레이스홀더 설정을 남긴 이유 코드. 항목은 ``<reason>: <빈 id나 클래스 이름>`` 꼴이다
PLACEHOLDER_REASONS = ("lenient", "other-location", "several-locations", "other-property", "attribute",
                       "constructor-arg", "child-element", "inside-profile", "legacy-class", "local-override-set",
                       "project-configurer")
# XML_BEANS_KEPT 항목에 이름 다음으로 붙는 이유 코드
XML_BEANS_KEPT_REASONS = ("json-view-replaced", "json-view-kept")
# 한 항목에 여러 부분을 이을 때 쓰는 구분자. webplan.ITEM_SEPARATOR와 같은 값이다. 그 모듈은 가져오지 않는다
ITEM_SEPARATOR = "; "
# 남긴 이전 방식 설정 클래스를 바꿀 클래스. 이전 클래스가 남으면 Boot가 엄격한 설정을 하나 더 만든다
DEFAULT_LEGACY_PLACEHOLDERS = {
    "org.springframework.beans.factory.config.PropertyPlaceholderConfigurer":
        "org.springframework.context.support.PropertySourcesPlaceholderConfigurer"}
# Spring의 클래스로 보는 패키지. 이름만 같은 프로젝트 클래스를 Spring 것으로 보지 않는다
SPRING_PACKAGE = "org.springframework."
# 규칙에 needs_datasource가 없을 때 DataSource 빈이 있어야 Boot가 등록하는 기본 빈
DEFAULT_DATASOURCE_BOUND = ("queryLoader", "queryManager")


class CachedRules:
    """규칙 조회 결과를 한 번만 계산해 두는 래퍼. 큰 파일에서 같은 규칙을 수없이 읽을 때 쓴다.

    Returned values are shared between calls: callers must not modify them."""

    def __init__(self, rules) -> None:
        self._rules = rules
        self.name = str(getattr(rules, "name", "") or "")
        self._memo: dict[tuple[str, str], object] = {}

    def get(self, path: str, default=None):
        """규칙의 값을 반환한다. 없으면 ``default``다."""
        key = ("get", path)
        if key not in self._memo:
            self._memo[key] = self._rules.get(path, None)
        v = self._memo[key]
        return default if v is None else v

    def strs(self, path: str) -> list[str]:
        """규칙 파일의 값을 문자열 목록으로 반환한다. 규칙에 그 키가 없으면 빈 목록이다.
        기본값이 필요한 곳은 호출하는 쪽에서 ``or``로 정한다. 받은 목록은 함께 쓰므로 고치면 안 된다."""
        key = ("strs", path)
        if key not in self._memo:
            self._memo[key] = self._rules.strs(path)
        return self._memo[key]  # type: ignore[return-value]

    def text(self, path: str, default: str = "") -> str:
        """규칙의 값을 문자열로 반환한다. 없으면 ``default``다."""
        v = self.get(path, None)
        return default if v is None else str(v)


def cached(rules):
    """규칙을 ``CachedRules``로 감싸서 반환한다. 이미 감싼 것이면 그대로 반환한다."""
    return rules if isinstance(rules, CachedRules) or rules is None else CachedRules(rules)


@dataclass
class _FileState:
    cf: ContextFile
    doc: XmlDoc | None
    decls: list[Decl]
    edits: list[SpanEdit] = field(default_factory=list)
    removed: int = 0
    added: int = 0
    added_names: list[str] = field(default_factory=list)
    extra_fixes: list[SpanEdit] = field(default_factory=list)   # 남긴 빈에 하는 고침(7절 밖)


def _other_attrs(d: Decl, allowed: set[str]) -> list[str]:
    """``allowed``에 없는 속성 이름을 반환한다. ``p:``, ``c:``, ``xmlns``는 따로 다루므로 뺀다.
    하나라도 있으면 뜻을 모르는 설정이 있다는 뜻이라 그 빈을 지우지 않는다."""
    return [a.qname for a in d.el.attrs
            if a.ns not in (P_NS, C_NS) and not a.qname.startswith("xmlns") and a.qname not in allowed]


def _core_decision(d: Decl, spec: dict, rules, datasource_moved: bool,
                   ds_reason: str = "datasource-not-moved") -> tuple[str, list[str], list[Prop]]:
    """사내 프레임워크의 기본 빈 하나를 XML에서 지워도 되는지 판단한다. Boot가 같은 빈을 대신 등록하기 때문이다.
    (남긴 이유 코드, 이유에 붙일 이름, ``application.properties``로 옮길 설정)을 반환한다.
    이유 코드가 빈 문자열이면 지워도 된다. 이유 코드가 있으면 빈을 남기고 확인 항목에 그 이유를 쓴다.
    모르는 속성이나 자식 요소가 하나라도 있으면 남긴다. 지우면 그 설정이 사라지기 때문이다."""
    ignored = set(rules.strs("core_beans.ignored_attrs") or ["lazy-init", "id", "name", "class"])
    defaults = rules.get("core_beans.default_attrs", {}) or {}
    # 기본값 그대로인 속성은 없는 것으로 본다
    other = [a for a in _other_attrs(d, ignored)
             if d.el.get(a).strip() not in [str(v) for v in (defaults.get(a) or [])]]
    if other:
        return "attribute", sorted(other), []
    if d.bean.ctor_args:
        return "constructor-arg", [], []
    if d.extras:
        return "child-element", sorted(set(d.extras)), []
    ref_props = [str(x) for x in spec.get("ref_props") or []]
    value_props = {str(k): str(v) for k, v in (spec.get("value_props") or {}).items()}
    settings: list[Prop] = []
    seen: set[str] = set()
    for p in d.props:
        if p.name in seen:
            return "property-twice", [p.name], []
        seen.add(p.name)
        if p.name in ref_props and p.kind == "ref" and p.value.strip() == p.name:
            continue
        if p.name in value_props and p.kind == "value" and p.plain:
            v = p.value.strip()
            ph = single_placeholder(v)
            if v.lower() == "false":
                continue
            if v.lower() == "true":
                settings.append(Prop(value_props[p.name], "true"))
                continue
            if ph is not None and (ph[1] is None or ph[1].strip().lower() in ("true", "false", "")):
                settings.append(Prop(value_props[p.name], "${" + ph[0] + (":" + ph[1] if ph[1] is not None else "")
                                     + "}"))
                continue
        return "property", [p.name], []
    # Boot 쪽 조회 빈은 DataSource 빈의 타입을 볼 수 있을 때만 생긴다. 옮긴 경우에만 지운다
    needs = spec.get("needs_datasource", d.bean.id in DEFAULT_DATASOURCE_BOUND)
    if needs and not datasource_moved:
        return ds_reason, [], []
    for cls, kv in (spec.get("settings") or {}).items():
        if d.bean.simple == cls and isinstance(kv, (list, tuple)) and len(kv) == 2:
            settings.insert(0, Prop(str(kv[0]), str(kv[1])))
    return "", [], settings


def _placeholder_location_ok(value: str, rules) -> bool:
    """플레이스홀더 설정이 읽는 위치가 표준 위치(``${CONFIG_PATH}`` 바로 아래의 프레임워크 설정 파일)면 True를 반환한다."""
    fname = rules.text("files.properties_file")
    var = rules.text("files.config_path_var", "CONFIG_PATH")
    v = value.strip().removeprefix("file:")
    prefix = "${" + var + "}"
    if not v.startswith(prefix) or not fname:
        return False
    return v[len(prefix):] in (fname, "/" + fname)


def _lenient_attr(attr: str, lenient: list[str]) -> bool:
    """풀지 못한 플레이스홀더를 무시하게 하는 속성(``ignore-unresolvable`` 등)이면 True를 반환한다.
    하이픈을 뺀 이름이 규칙에 있는 빈 속성 이름의 앞부분이면 같은 설정으로 본다."""
    flat = attr.replace("-", "").lower()
    return bool(flat) and any(x.lower().startswith(flat) for x in lenient)


def _truthy(value: str) -> bool:
    """값이 ``false``가 아니면 True를 반환한다. 값을 알 수 없는 플레이스홀더도 켜질 수 있으므로 True로 본다."""
    return value.strip().lower() != "false"


def _placeholder_decision(doc: XmlDoc, d: Decl, rules, own: frozenset = frozenset()) -> tuple[str, bool] | None:
    """플레이스홀더 설정 빈이면 (남긴 이유 코드, 표준 위치 여부)를 반환한다. 그런 빈이 아니면 None이다.
    지울 수 있으면 이유 코드가 빈 문자열이다.

    "Standard" = its only location is ``{fw}.properties`` under ``${CONFIG_PATH}`` and it sets nothing else that
    matters; a kept standard configurer (lenient, inside a profile) does not block the datasource move."""
    ns_el = rules.text("placeholder.namespace_element", "property-placeholder")
    loc_props = set(rules.strs("placeholder.location_props") or ["location", "locations"])
    ignored = set(rules.strs("placeholder.ignored_props"))
    lenient = rules.strs("placeholder.lenient_props")
    is_lenient = False
    locations: list[str] = []
    kind = placeholder_kind(d, rules, own)
    if kind == "project":
        # 이름만 같은 프로젝트 클래스다. 값을 바꿔 읽는 설정일 수 있어 지우지도 바꾸지도 않는다
        return "project-configurer", False
    if kind == "known":
        if d.bean.ctor_args:
            return "constructor-arg", False
        if d.extras:
            return "child-element", False
        if _other_attrs(d, {"id", "name", "class", "lazy-init"}):
            return "attribute", False
        for p in d.props:
            if p.name in lenient:
                if p.kind != "value" or not p.plain or _truthy(p.value):
                    is_lenient = True
                continue
            if p.name in ignored:
                continue
            if p.name not in loc_props:
                return "other-property", False
            if p.kind == "value" and p.plain:
                locations += [x for x in re.split(r"[,\s]+", p.value) if x]
            elif p.kind == "other" and p.element is not None:
                vals = _list_values(doc, p.element)
                if vals is None:
                    return "other-property", False
                locations += vals
            else:
                return "other-property", False
    elif d.bean.element == ns_el and d.el.ns == CONTEXT_NS:
        allowed = {"location", "id", "ignore-resource-not-found", "order", "file-encoding"}
        if d.el.children:
            return "child-element", False
        for a in d.el.attrs:
            if a.qname.startswith("xmlns"):
                continue
            if _lenient_attr(a.qname, lenient):
                is_lenient = is_lenient or not a.plain or _truthy(a.value)
            elif a.qname not in allowed:
                return "attribute", False
        locations = [x for x in re.split(r"[,\s]+", d.el.get("location")) if x]
    else:
        return None
    if len(locations) != 1:
        return "several-locations", False
    if not _placeholder_location_ok(locations[0], rules):
        return "other-location", False
    if d.profile:
        return "inside-profile", True
    if is_lenient:
        return "lenient", True
    return "", True


def placeholder_kind(d: Decl, rules, own: frozenset = frozenset()) -> str:
    """빈이 6.2절의 플레이스홀더 설정이면 ``known``, 이름만 같은 프로젝트 클래스면 ``project``, 아니면 빈 문자열이다.
    Spring의 클래스는 전체 이름(``placeholder.spring_classes``)으로, 프레임워크의 클래스는 단순 이름으로 알아본다.
    프로젝트가 소스나 클래스 파일을 가진 클래스(``own``)는 이름이 같아도 프레임워크 것으로 보지 않는다."""
    if d.bean.element != "bean" or not d.bean.cls:
        return ""
    spring = set(rules.strs("placeholder.spring_classes"))
    framework = set(rules.strs("placeholder.framework_classes"))
    if d.bean.cls in spring or (d.bean.simple in framework and d.bean.cls not in own):
        return "known"
    if d.bean.simple in framework:
        return "project"
    if d.bean.simple in {c.rsplit(".", 1)[-1] for c in spring}:
        return "project"
    return ""


def _legacy_placeholders(rules) -> dict[str, str]:
    """이전 방식 플레이스홀더 설정 클래스에서 새 클래스로 가는 표를 반환한다. 규칙에 표가 없으면 기본 표를 쓴다."""
    v = rules.get("placeholder.legacy_classes", None)
    return {str(k): str(x) for k, x in v.items()} if isinstance(v, dict) else dict(DEFAULT_LEGACY_PLACEHOLDERS)


def legacy_class_edit(doc: XmlDoc, d: Decl, rules) -> SpanEdit | None:
    """남긴 이전 방식 플레이스홀더 설정의 클래스를 새 클래스로 바꾸는 편집을 반환한다.
    새 클래스에 없는 속성이나 생성자 인수가 있으면 None이다.

    Measured with the stand-in: a kept ``PropertyPlaceholderConfigurer`` next to Boot's own strict
    ``PropertySourcesPlaceholderConfigurer`` stops the start on a ``${…}`` it was told to ignore; a kept
    ``PropertySourcesPlaceholderConfigurer`` makes Boot's one back off."""
    new = _legacy_placeholders(rules).get(d.bean.cls)
    if not new or d.bean.element != "bean" or d.bean.ctor_args or d.extras:
        return None
    allowed = set(rules.strs("placeholder.location_props") or ["location", "locations"])
    allowed |= set(rules.strs("placeholder.ignored_props")) | set(rules.strs("placeholder.lenient_props"))
    if any(p.name not in allowed for p in d.props):
        return None
    ca = d.el.attr("class")
    if ca is None:
        return None
    return SpanEdit(ca.vstart, ca.vend, new.encode(doc.encoding))


LOCAL_OVERRIDE_PROPS = ("localOverride", "systemPropertiesMode", "systemPropertiesModeName")


def local_override_edit(doc: XmlDoc, d: Decl) -> SpanEdit | None:
    """이름을 바꾼 설정 빈에 ``<property name="localOverride" value="true"/>``를 넣는 편집을 반환한다.
    빈이 ``localOverride``나 ``systemPropertiesMode``를 직접 정하면 None이다.

    ``PropertyPlaceholderConfigurer`` lets its own file win by default; ``PropertySourcesPlaceholderConfigurer``
    asks the Environment first (an environment variable would replace the file's value): ``localOverride=true``
    keeps the file winning. The element form is always used, after the leading ``description`` / ``meta``
    children, indented like the bean's first child (else one level deeper); a self-closing bean becomes an open /
    close pair."""
    if any(p.name in LOCAL_OVERRIDE_PROPS for p in d.props):
        return None
    el, data, enc, root = d.el, doc.data, doc.encoding, doc.root
    nl = line_ending(data)
    tag = ((root.prefix + ":") if root.prefix else "") + "property"
    prop = f'<{tag} name="localOverride" value="true"/>'.encode(enc)
    indent = indentation(data, el.start)
    first = el.children[0] if el.children else None
    child = indentation(data, first.start) if first is not None else b""
    if not child:
        child = indent + (b"\t" if indent.startswith(b"\t") else b"    ")
    if el.self_closing:
        slash = data.rfind(b"/", el.start, el.tag_end)
        close = b"</" + el.qname.encode(enc) + b">"
        return SpanEdit(slash, el.tag_end, b">" + nl + child + prop + nl + indent + close)
    lead = []
    for c in el.children:
        if c.ns != root.ns or c.local not in ("description", "meta"):
            break
        lead.append(c)
    at = lead[-1].end if lead else el.tag_end
    return SpanEdit(at, at, nl + child + prop)


def legacy_edits(doc: XmlDoc, d: Decl, rules) -> tuple[list[SpanEdit], bool]:
    """이전 방식 설정 빈의 클래스를 바꾸고 ``localOverride``를 넣는 편집을 반환한다. 둘째 값은 ``localOverride``를 넣었는지다.
    클래스를 바꾸지 못하는 빈이면 빈 목록이다."""
    cls = legacy_class_edit(doc, d, rules)
    if cls is None:
        return [], False
    lo = local_override_edit(doc, d)
    return ([cls, lo] if lo is not None else [cls]), lo is not None


def _list_values(doc: XmlDoc, prop_el: XmlElement) -> list[str] | None:
    """``<property>`` 안의 ``<list>``, ``<array>``, ``<set>``에 든 ``<value>`` 값들을 반환한다.
    플레이스홀더 설정이 읽는 파일 위치가 여러 개일 때 쓴다.
    그런 목록 하나로 쓰지 않았거나, 값이 아닌 항목이 섞여 있거나, 풀 수 없는 엔티티가 있으면 None이다. 그런 설정 빈은 지우지 않는다."""
    kids = [k for k in prop_el.children if k.local != "description"]
    if len(kids) != 1 or kids[0].local not in ("list", "array", "set"):
        return None
    out: list[str] = []
    for v in kids[0].children:
        if v.local != "value":
            return None
        text, plain = element_text(doc, v)
        if not plain:
            return None
        out.append(text.strip())
    return out


def _import_targets(importer: str, resource: str, paths: list[str]) -> list[str] | None:
    """``<import resource>``가 가리키는 파일을 ``paths``에서 찾아 반환한다. 판단할 수 없는 꼴이면 None이다."""
    r = resource.strip()
    if not r or "*" in r or "${" in r or "?" in r:
        return None
    classpath = False
    for pre in ("classpath*:", "classpath:"):
        if r.startswith(pre):
            r, classpath = r[len(pre):], True
            break
    if r.startswith("file:"):
        return None
    if classpath or r.startswith("/"):
        tail = r.lstrip("/")
        return [p for p in paths if p == tail or p.endswith("/" + tail)]
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(importer), r))
    return [p for p in paths if p == joined]


def _refers(el: XmlElement, names: set[str]) -> bool:
    """``<constructor-arg>``나 ``<property>``가 ``names``에 있는 빈을 가리키면 True를 반환한다.
    ``ref`` 속성과 자식 ``<ref>`` 하나로 쓴 것만 본다."""
    ref = el.get("ref").strip()
    kids = [k for k in el.children if k.local != "description"]
    if not ref and len(kids) == 1 and kids[0].local == "ref" and not kids[0].children:
        ref = (kids[0].get("bean") or kids[0].get("local")).strip()
    return bool(ref) and ref in names


def _plain_user(el: XmlElement, rules) -> bool:
    """``JdbcTemplate``처럼 데이터소스를 그냥 받아 쓰는 Spring 클래스의 빈이면 True를 반환한다.
    이런 빈은 데이터소스를 설정 파일로 옮겨도 별칭으로 찾아 그대로 동작한다. 목록은 규칙의 ``datasource.plain_users``다."""
    cls = el.get("class").strip()
    return cls.startswith(SPRING_PACKAGE) and cls.rsplit(".", 1)[-1] in set(rules.strs("datasource.plain_users"))


def _framework_class(el: XmlElement, rules, own: frozenset = frozenset()) -> bool:
    """프레임워크 클래스(단순 이름이 프레임워크 이름으로 시작하고 Spring 패키지가 아닌 것)의 빈이면 True다.
    프로젝트가 소스나 클래스 파일을 가진 클래스는 이름이 그렇게 시작해도 프레임워크 것이 아니다."""
    cls = el.get("class").strip()
    fw = getattr(rules, "name", "") or ""
    return (bool(fw) and cls not in own and not cls.startswith(SPRING_PACKAGE)
            and cls.rsplit(".", 1)[-1].startswith(fw))


def _named_in_other_files(other_files: list[ContextFile] | None, d: Decl, rules) -> bool:
    """루트가 아닌 다른 XML 파일에 데이터소스의 이름이 나오면 True를 반환한다. 어느 꼴이든 나오기만 하면 된다.
    읽지 못한 파일이 있으면 이름이 그 안에 있을 수 있으므로 True다."""
    names = set(d.defines)
    for cf in other_files or []:
        doc, _problem = parse_xml(cf.data, rules) if cf.ok and cf.data else (None, "")
        if doc is None or names_outside(doc, [], names):
            return True
    return False


def _datasource_refs_elsewhere(states: list[_FileState], owner: _FileState, d: Decl, bean_name: str,
                               rules, own: frozenset = frozenset()) -> bool:
    """데이터소스 빈의 이름이 ``dataSource`` 속성 참조가 아닌 곳에 나오면 True를 반환한다.
    빈 자신의 요소, ``<property name="dataSource" ref=…>``, ``p:dataSource-ref``는 빼고 모든 파일을 찾는다.
    ``datasource.plain_users`` 클래스 빈의 생성자 인수와 속성 참조도 뺀다."""
    names = set(d.defines)
    for st in states:
        if st.doc is None:
            continue
        doc = st.doc
        spans: list[tuple[int, int]] = [(d.el.start, d.el.end)] if st is owner else []
        for el in doc.elements:
            if el.ns != doc.root.ns:
                continue
            # JdbcTemplate 같은 빈은 생성자 인수나 속성으로 받아도 별칭으로 찾으므로 문제가 없다
            if el.local == "bean" and _plain_user(el, rules):
                for ch in el.children:
                    if ch.ns == doc.root.ns and ch.local in ("constructor-arg", "property") and _refers(ch, names):
                        spans.append((ch.start, ch.end))
                for a in el.attrs:
                    if a.ns in (P_NS, C_NS) and a.local.endswith("-ref") and a.value.strip() in names:
                        spans.append((a.start, a.end))
            # dataSource 속성 참조도 받는 빈이 Spring의 사용자이거나 프레임워크 클래스일 때만 뺀다.
            # 프로젝트 클래스의 setter 타입은 XML로 알 수 없다
            if el.local == "property" and el.get("name") == bean_name and el.parent is not None and (
                    _plain_user(el.parent, rules) or _framework_class(el.parent, rules, own)):
                ref = el.get("ref")
                kids = [k for k in el.children if k.local != "description"]
                if not ref and len(kids) == 1 and kids[0].local == "ref" and not kids[0].children:
                    ref = kids[0].get("bean") or kids[0].get("local")
                    if len(kids[0].attrs) != 1:
                        ref = ""
                if ref and ref.strip() in names:
                    spans.append((el.start, el.end))
            for a in el.attrs:
                if (a.ns == P_NS and a.local == bean_name + "-ref" and a.value.strip() in names
                        and (_plain_user(el, rules) or _framework_class(el, rules, own))):
                    spans.append((a.start, a.end))
        if names_outside(doc, spans, names):
            return True
    return False


@dataclass(frozen=True)
class TreeFacts:
    """프로젝트 전체의 Spring XML을 한 번 보고 모은 사실을 담는 클래스. 지우거나 옮기는 판단에 쓴다.

    ``parents_named``: every name used as ``parent`` in any kept Spring XML file of the tree, plus every ``<alias>``
    target (``parent_refs``); ``overrides``: some file has a property-override configurer
    (``override_configurers``); ``complete``: every Spring XML file of the tree could be read; ``own_classes``: the
    full bean class names for which the tree holds a source or class file. Such a class is the project's and is
    never taken for a framework class by its simple name."""
    parents_named: frozenset = frozenset()
    overrides: bool = False
    complete: bool = True
    own_classes: frozenset = frozenset()


def plan_context(files: list[ContextFile], rules, *, complete: bool = True,
                 other_files: list[ContextFile] | None = None, tree: TreeFacts | None = None) -> ContextPlan:
    """루트 컨텍스트 파일들과 그 파일들이 가져오는 파일을 함께 보고 편집 계획을 만든다.
    ``complete``가 False면 보지 못한 파일이 있다는 뜻이다. 그때는 데이터소스를 옮기지 않는다.
    Boot가 대신 등록하는 빈, 표준 위치만 읽는 플레이스홀더 설정, 옮길 수 있는 데이터소스를 지운다.
    남는 파일에는 7절의 고침을 적용한다. 읽지 못한 파일은 그대로 두고 확인 항목을 남긴다.

    Removal needs complete evidence; otherwise the definition stays and an item names it:
    - a core bean that a declaration anywhere names as ``parent`` stays (``parent-of-bean``);
    - ``queryLoader`` / ``queryManager`` (``needs_datasource``) are removed only when the datasource moved;
    - a placeholder configurer that sets a ``placeholder.lenient_props`` property stays (``lenient``); a kept
      configurer on the standard location does not block the datasource move, any other kept one does;
    - the datasource moves only when every occurrence of its names outside its own element is a ``dataSource``
      property reference (``datasource.decide``, reason ``referenced-otherwise``);
    - ``complete=False`` (the caller cannot see every file of the context, e.g. a location pattern that reaches
      other modules): the datasource does not move and the query beans stay, reason ``context-not-complete``; no
      ``UNREADABLE`` item is made for that (``unreadable-file`` means a file that really could not be read)."""
    with gc_paused():
        return _plan_context(files, cached(rules), complete, other_files, tree)


def _plan_context(files: list[ContextFile], rules, complete: bool = True,
                  other_files: list[ContextFile] | None = None, tree: TreeFacts | None = None) -> ContextPlan:
    """``plan_context``의 본체다. 앞 단계의 결과가 다음 단계의 조건이 되므로 순서를 바꾸면 안 된다.
    1. 표준 위치만 읽는 플레이스홀더 설정을 지운다
    2. 데이터소스를 설정으로 옮길 수 있는지 정한다. 남긴 플레이스홀더 설정이 있으면 옮기지 못할 수 있다
    3. Boot가 대신 등록하는 기본 빈을 지운다. 일부는 데이터소스를 옮겼을 때만 지운다
    4. 비게 된 파일과 그 파일을 가져오는 ``<import>``를 지운다
    5. 남는 파일에 고침을 적용하고, 남긴 빈을 확인 항목으로 알린다"""
    from sbmig.fwupgrade import datasource as dsmod
    from sbmig.fwupgrade.xmlfix import fix_plan

    plan = ContextPlan()
    # 프로젝트가 만드는 클래스. 이름이 프레임워크 것처럼 생겨도 프레임워크 클래스로 보지 않는다
    own = tree.own_classes if tree is not None else frozenset()
    states: list[_FileState] = []
    unreadable = False
    for cf in sorted(files, key=lambda f: f.path):
        doc, problem = parse_xml(cf.data, rules) if cf.ok else (None, cf.problem)
        if doc is not None and not beans_root(doc):
            doc, problem = None, "not-beans-root"
        if doc is None:
            unreadable = True
            plan.items.append(Item("UNREADABLE", cf.path, problem if problem in UNREADABLE_REASONS else "structure"))
            states.append(_FileState(cf, None, []))
            continue
        states.append(_FileState(cf, doc, declarations(doc, cf.path, rules)))

    all_decls = [(st, d) for st in states for d in st.decls]
    handled: set[int] = set()

    def remove(st: _FileState, d: Decl, aliases: list[tuple[bytes, bytes]]) -> None:
        assert st.doc is not None
        if aliases:
            st.edits.append(SpanEdit(d.el.start, d.el.end, alias_bytes(st.doc.root, st.doc.data, d.el.start, aliases)))
            st.added += len(aliases)
        else:
            s, e = removal_span(st.doc.data, d.el.start, d.el.end)
            st.edits.append(SpanEdit(s, e, b""))
        st.removed += 1
        handled.add(id(d))

    # 6.2 플레이스홀더 설정
    blocking_placeholder = False
    placeholders: set[int] = set()
    for st, d in all_decls:
        assert st.doc is not None
        res = _placeholder_decision(st.doc, d, rules, own)
        if res is None:
            continue
        placeholders.add(id(d))
        reason, standard = res
        if not reason:
            remove(st, d, _extra_aliases(st, d))
            continue
        blocking_placeholder = blocking_placeholder or not standard
        legacy, override_set = legacy_edits(st.doc, d, rules)
        simple = d.bean.simple
        if legacy:
            st.extra_fixes += legacy
            # 항목에는 편집한 뒤 파일에 남는 클래스 이름을 쓴다
            simple = legacy[0].data.decode(st.doc.encoding, "replace").rsplit(".", 1)[-1]
        elif d.bean.cls in _legacy_placeholders(rules):
            reason = "legacy-class"
        name = [d.bean.id or simple or d.bean.element]
        what = item_what(reason, name)
        if override_set:
            # 이름을 바꾼 설정 빈이 예전처럼 자기 파일 값을 쓰게 했다
            what += ITEM_SEPARATOR + item_what("local-override-set", name)
        plan.items.append(Item("PLACEHOLDER_KEPT", st.cf.path, what))

    # 6.3 데이터소스
    bean_name = rules.text("datasource.bean_name", "dataSource")
    taken = {n for st, d in all_decls if id(d) not in handled for n in d.defines}
    cands = []
    for st, d in all_decls:
        assert st.doc is not None
        if id(d) in handled or id(d) in placeholders:
            continue
        c = dsmod.candidate(st.doc, d, rules)
        if c is not None:
            cands.append((st, d, c))
    movable = [x for x in cands if x[2].kind == "movable"]
    if len(cands) == 1 and len(movable) == 1:
        st, d, c = movable[0]
        c.referenced_otherwise = (_datasource_refs_elsewhere(states, st, d, bean_name, rules, own)
                                  or _named_in_other_files(other_files, d, rules)
                                  or bool(tree is not None and set(d.defines) & tree.parents_named))
    # 프로젝트 어디선가 빈 이름으로 속성을 덮어쓸 수 있으면 지우지도 옮기지도 않는다
    overrides = (tree is not None and tree.overrides) or any(
        st.doc is not None and _has_override(st.doc, rules) for st in states)
    tree_complete = tree is None or tree.complete
    complete = complete and tree_complete
    decision = dsmod.decide([c for _, _, c in cands], complete=complete, nonstandard_placeholder=blocking_placeholder,
                            unreadable=unreadable, taken=taken, rules=rules, overrides=overrides)
    plan.datasource = decision.state
    plan.items += decision.items
    if decision.moved is not None:
        for st, d, c in cands:
            if c is decision.moved:
                assert st.doc is not None
                enc = st.doc.encoding
                pairs = [(xml_attr_bytes(bean_name, enc), xml_attr_bytes(n, enc))
                         for n in d.defines if n != bean_name]
                remove(st, d, pairs)
                st.added_names += [n for n in d.defines if n != bean_name]
    datasource_moved = decision.moved is not None and not unreadable and complete
    query_reason = "datasource-not-moved" if complete else "context-not-complete"

    # 6.1 기본 빈. 다른 선언이 parent로 쓰는 빈은 정의가 있어야 하므로 남긴다
    parents = {el.get("parent").strip() for st in states if st.doc is not None for el in st.doc.elements
               if el.local == "bean" and el.attr("parent") is not None}
    if tree is not None:
        parents |= set(tree.parents_named)
    core = rules.get("core_beans", {}) or {}
    settings: list[Prop] = []
    for st, d in all_decls:
        assert st.doc is not None
        if id(d) in handled or d.bean.element != "bean" or d.el.ns != st.doc.root.ns:
            continue
        spec_id = d.bean.id if d.bean.id in core and isinstance(core.get(d.bean.id), dict) else ""
        by_class = [k for k, v in core.items() if isinstance(v, dict) and d.bean.simple in (v.get("classes") or [])]
        if not spec_id and not by_class:
            continue

        def kept(reason: str, detail=()) -> None:
            plan.items.append(Item("CORE_BEAN_KEPT", st.cf.path,  # noqa: B023
                                   item_what(reason, [d.bean.id or d.bean.simple, *detail])))  # noqa: B023

        if not spec_id:
            kept("other-id", [by_class[0]])
            continue
        spec = core[spec_id]
        # 이름만 프레임워크 것처럼 생긴 프로젝트 클래스는 기본 빈이 아니다
        if d.bean.simple not in (spec.get("classes") or []) or d.bean.cls in own:
            kept("other-class", [d.bean.simple])
            continue
        if d.profile:
            kept("inside-profile")
            continue
        if parents & set(d.defines):
            kept("parent-of-bean")
            continue
        if overrides:
            kept("property-override")
            continue
        if not tree_complete:
            kept("context-not-complete")
            continue
        reason, detail, props = _core_decision(d, spec, rules, datasource_moved, query_reason)
        if reason:
            kept(reason, detail)
            continue
        remove(st, d, _extra_aliases(st, d))
        st.added_names += [n for n in d.defines if n != d.bean.id]
        settings += props

    # 마지막 선언이 빠진 파일은 지운다. 그 파일을 가져오는 import도 함께 지운다
    paths = [st.cf.path for st in states]
    unresolved = False
    import_map: list[tuple[_FileState, Decl, list[str]]] = []
    for st, d in all_decls:
        if d.bean.element == "import" and st.doc is not None and d.el.ns == st.doc.root.ns:
            targets = _import_targets(st.cf.path, d.el.get("resource"), paths)
            if targets is None:
                unresolved = True
            else:
                import_map.append((st, d, targets))
    deleted: set[str] = set()
    if not unresolved:
        for st in states:
            if st.doc is not None and st.removed and len(st.decls) - st.removed + st.added <= 0:
                deleted.add(st.cf.path)
        for st, d, targets in import_map:
            if st.cf.path in deleted or id(d) in handled:
                continue
            if targets and all(t in deleted for t in targets):
                remove(st, d, [])

    fixes = 0
    beans_kept = 0
    for st in states:
        path = st.cf.path
        if path in deleted:
            plan.deleted.append(path)
            continue
        if st.doc is None:
            plan.files[path] = st.cf.data
            continue
        # 7절의 고침은 원본에서 구한다. 지우거나 바꾸는 구간 안의 고침은 버린다
        cut = SpanIndex((e.start, e.end) for e in st.edits)
        planned_fix, notes = fix_plan(st.doc, rules)
        fix = [f for f in planned_fix if not cut.inside(f.start)] + st.extra_fixes
        fixes += len(fix)
        plan.files[path] = apply_spans(st.doc.data, st.edits + fix)
        kept_beans = [d for d in st.decls if id(d) not in handled and d.bean.element == "bean"]
        beans_kept += len(kept_beans)
        for d in st.decls:
            if id(d) not in handled:
                plan.bean_ids.update(d.defines)
        plan.bean_ids.update(st.added_names)
        if kept_beans:
            # id가 없는 빈은 편집한 뒤 파일에 남는 클래스 이름으로 부른다
            new_class = {f.start: f.data for f in fix}
            ids = safe_names(d.bean.id or _simple_after(d, new_class, st.doc.encoding) for d in kept_beans)
            what = ", ".join(ids[:20]) + (f", +{len(ids) - 20}" if len(ids) > 20 else "")
            # 바꾼 JSON 뷰와 바꾸지 못한 JSON 뷰를 이유로 붙인다
            parts = [what] + [item_what(code, notes[code]) for code in XML_BEANS_KEPT_REASONS if notes.get(code)]
            what = ITEM_SEPARATOR.join(x for x in parts if x)
            plan.items.append(Item("XML_BEANS_KEPT", path, what))

    plan.props = _dedupe(decision.props + settings)
    plan.counts = {
        "context_files": len(states),
        "beans_removed": sum(st.removed for st in states),
        "beans_kept": beans_kept,
        "properties": len(plan.props),
        "xml_fixes": fixes,
    }
    if settings:
        settings[0].comment = settings[0].comment or "애플리케이션 컨텍스트 XML에서 지운 기본 빈의 설정"
    return plan


def _simple_after(d: Decl, new_class: dict[int, bytes], enc: str) -> str:
    """편집한 뒤 파일에 남는 클래스의 단순 이름을 반환한다. id가 없는 빈을 항목에서 이 이름으로 가리킨다.
    ``new_class``는 고친 위치에서 새 글로 가는 표다. 클래스를 바꾸지 않은 빈은 원래 이름이다."""
    ca = d.el.attr("class")
    if ca is not None and ca.vstart in new_class:
        return new_class[ca.vstart].decode(enc, "replace").strip().rsplit(".", 1)[-1]
    return d.bean.simple


def _extra_aliases(st: _FileState, d: Decl) -> list[tuple[bytes, bytes]]:
    """지우는 빈이 id 말고 다른 이름도 가졌으면 그 이름마다 남길 (id, 다른 이름) 별칭 쌍을 반환한다.
    Boot가 등록하는 빈에는 id 이름만 있다. 별칭이 없으면 다른 이름으로 찾던 곳이 빈을 찾지 못한다.
    빈 목록이면 별칭이 필요 없다."""
    assert st.doc is not None
    if not d.bean.names or not d.bean.id:
        return []
    enc = st.doc.encoding
    return [(xml_attr_bytes(d.bean.id, enc), xml_attr_bytes(n, enc)) for n in d.bean.names]


def _dedupe(props: list[Prop]) -> list[Prop]:
    """같은 키의 설정이 여러 번 나오면 처음 것만 남긴다."""
    seen: set[str] = set()
    out: list[Prop] = []
    for p in props:
        if p.key in seen:
            continue
        seen.add(p.key)
        out.append(p)
    return out


# ---- 파이프라인용 도우미 ----------------------------------------------------------------------

SCHEMA_BASE = "http://www.springframework.org/schema/"


def parent_refs(file: ContextFile) -> frozenset[str]:
    """파일에서 ``parent``로 쓰인 이름과 ``<alias>``가 가리키는 빈 이름을 반환한다. 빈 안의 빈도 본다.
    읽지 못한 파일이면 빈 집합이다. 그런 파일이 있으면 범위를 만드는 쪽이 ``complete``를 False로 한다.

    An ``<alias name="x" alias="y"/>`` adds ``x``: a bean that has an alias counts as possibly inherited from
    (``parent="y"`` would name it), so it is never renamed with property renames."""
    from sbmig.fwupgrade.xmlfix import parent_refs_of
    doc = _context_doc(file)
    return frozenset(parent_refs_of(doc)) if doc is not None else frozenset()


def bean_classes(file: ContextFile) -> frozenset[str]:
    """컨텍스트 파일의 최상위 빈의 전체 클래스 이름을 반환한다. profile 안의 빈도 최상위로 본다.
    속성이나 생성자 인수 안의 빈은 넣지 않는다. 타입으로 주입받을 후보가 아니기 때문이다.
    읽지 못한 파일이면 빈 집합이다.

    The pipeline fills ``MergeFacts.root_classes`` with it (``same-class-in-root``); ``all_bean_classes`` includes
    inner beans for a caller that needs every class."""
    doc = _context_doc(file)
    if doc is None:
        return frozenset()
    return frozenset(d.bean.cls for d in declarations(doc, file.path, None)
                     if d.bean.element == "bean" and d.el.ns == doc.root.ns and d.bean.cls)


def _has_override(doc: XmlDoc, rules) -> bool:
    """문서에 빈 이름으로 속성을 덮어쓰는 설정이 있으면 True를 반환한다. 그러면 XML만 보고는 빈의 값을 알 수 없다."""
    classes = set(rules.strs("placeholder.override_classes"))
    element = rules.text("placeholder.override_element", "property-override")
    return any((el.local == "bean" and el.ns == doc.root.ns and el.get("class").strip() in classes)
               or (el.ns == CONTEXT_NS and el.local == element) for el in doc.elements)


def override_configurers(file: ContextFile, rules) -> bool:
    """파일에 빈 이름으로 속성을 덮어쓰는 설정(``PropertyOverrideConfigurer``, ``<context:property-override>``)이
    있으면 True를 반환한다. 읽지 못한 파일이면 False다. 그런 파일은 범위를 만드는 쪽이 완전하지 않다고 본다."""
    doc = _context_doc(file)
    return doc is not None and _has_override(doc, cached(rules))


def kept_classes(file: ContextFile) -> frozenset[str]:
    """남는 파일의 모든 빈의 전체 클래스 이름을 반환한다. 빈 안의 빈과 profile 안의 빈도 넣는다.
    pom 계획이 그 라이브러리가 클래스패스에 남는지 확인하는 데 쓴다. 읽지 못한 파일이면 빈 집합이다."""
    return all_bean_classes(file)


def all_bean_classes(file: ContextFile) -> frozenset[str]:
    """컨텍스트 파일의 모든 빈의 전체 클래스 이름을 반환한다. 빈 안의 빈과 profile 안의 빈도 넣는다."""
    doc = _context_doc(file)
    if doc is None:
        return frozenset()
    return frozenset(el.get("class").strip() for el in doc.elements
                     if el.ns == doc.root.ns and el.local == "bean" and el.get("class").strip())


def _context_doc(file: ContextFile) -> XmlDoc | None:
    """컨텍스트 파일의 XML 문서를 반환한다. 읽지 못했거나 내용이 비었거나 루트가 ``<beans>``가 아니면 None이다.
    None이면 호출하는 쪽은 그 파일에서 찾은 것이 없다는 결과를 낸다."""
    if not file.ok or not file.data:
        return None
    doc, _problem = parse_xml(file.data)
    return doc if doc is not None and beans_root(doc) else None


CONTEXT_NS = SCHEMA_BASE + "context"


def scan_elements(file: ContextFile, rules) -> tuple[str, ...]:
    """컨텍스트 파일에 있는 ``dispatcher.scan_elements`` 요소의 이름을 한 번씩 반환한다. 읽지 못한 파일이면 빈 튜플이다.
    접두사가 아니라 ``context`` 이름공간으로 맞춘다."""
    doc = _context_doc(file)
    if doc is None:
        return ()
    words = set(rules.strs("dispatcher.scan_elements") if rules is not None else []) or {"component-scan"}
    return tuple(dict.fromkeys(el.local for el in doc.elements if el.ns == CONTEXT_NS and el.local in words))


def proxying_namespaces(rules) -> dict[str, set[str]]:
    """빈을 프록시로 감싸게 하는 XML 요소(``aop:config``, ``tx:annotation-driven`` 등)를 이름공간 URI별로 반환한다.
    목록은 규칙의 ``dispatcher.proxying_elements``다. 규칙에 없으면 aop와 tx의 기본 목록을 쓴다."""
    words = rules.get("dispatcher.proxying_elements", None) if rules is not None else None
    if not isinstance(words, dict):
        words = {"aop": ["aspectj-autoproxy", "config"], "tx": ["annotation-driven"]}
    return {SCHEMA_BASE + str(k): {str(x) for x in (v or [])} for k, v in words.items()}


def proxying_elements_in(doc: XmlDoc, rules) -> tuple[str, ...]:
    """읽은 문서에서 프록시를 만드는 요소의 이름을 문서 순서대로 한 번씩 반환한다. 접두사가 아니라 이름공간으로 맞춘다."""
    spaces = proxying_namespaces(rules)
    return tuple(dict.fromkeys(el.local for el in doc.elements if el.local in spaces.get(el.ns, ())))


def proxying_elements(file: ContextFile, rules) -> tuple[str, ...]:
    """컨텍스트 파일에서 빈을 프록시로 감싸게 하는 요소의 이름을 찾아 반환한다.
    서블릿 컨텍스트를 루트 컨텍스트에 합치면 이런 요소가 상대 쪽 빈에도 적용된다. 그 차이를 알리는 데 쓴다.
    그런 요소가 없거나 파일을 읽지 못하면 빈 튜플이다.

    Matched by namespace URI (``http://www.springframework.org/schema/<key>``), never by prefix."""
    if not file.ok or not file.data:
        return ()
    doc, _problem = parse_xml(file.data, rules)
    if doc is None or not beans_root(doc):
        return ()
    return proxying_elements_in(doc, rules)
