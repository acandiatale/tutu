"""프레임워크의 서비스 XML과 SQL 파일에 기본 이름공간이 없으면 루트 요소에 넣는 모듈.
루트 시작 태그에 속성 하나를 끼워 넣을 뿐 나머지 바이트는 그대로 둔다.

Contract: docs/FW-UPGRADE.md section 8. The base is ``xmlns.base`` of the rules (the company value
``upgrade.xmlns_base`` arrives through the overlay); the word after it comes from ``xmlns.kinds`` (root element
name: word). Which files are looked at (the service suffix, the SQL extension) is the caller's choice: these
functions judge the bytes only. A root element with a prefix, or with any ``xmlns="…"`` (even an empty one), has a
namespace decision already and is left alone. A base that is not a URI (scheme, then no white space, quote,
``<``, ``>``, ``&`` or backslash) counts as empty: libxml2 refuses such a namespace. A trailing ``/`` is dropped.

A file that needs a namespace but declares its grammar otherwise (a DOCTYPE, or ``noNamespaceSchemaLocation`` on the
root) is not changed: a namespace would contradict that grammar. ``namespace_skip`` gives the code
(``XMLNS_REASONS``) so that the caller counts it in the ``XMLNS`` item."""
from __future__ import annotations

import re

from sbmig.fwupgrade.contextxml import parse_xml, xml_attr_bytes

# 이름공간을 넣지 않은 이유 코드
XMLNS_REASONS = ("doctype", "no-namespace-schema")
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
# 이름공간으로 쓸 수 있는 URI. 회사 값이 잘못되면 넣지 않는다
_URI = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:[^\s\"'<>&\\{}|^`]+$")


def _kinds(rules) -> dict[str, str]:
    """이름공간이 필요한 루트 요소와 이름공간 끝에 붙일 단어의 짝을 규칙에서 읽는다. 규칙에 없으면 기본 짝을 쓴다."""
    kinds = rules.get("xmlns.kinds", {}) if rules is not None else {}
    return {str(k): str(v) for k, v in (kinds or {}).items()} or {"service": "service", "queryMap": "query"}


def missing_namespace(data: bytes, rules) -> str:
    """사내 프레임워크의 서비스 XML이나 SQL XML인데 기본 이름공간이 없으면 그 종류를 반환한다.
    종류는 이름공간 주소의 끝에 붙일 단어다. 규칙이 다르게 정하지 않으면 ``service``나 ``query``다.
    빈 문자열이면 할 일이 없다. 이름공간이 이미 있거나, 다른 파일이거나, 읽지 못한 파일이다."""
    doc, _problem = parse_xml(data, rules)
    if doc is None:
        return ""
    root = doc.root
    if root.prefix or root.attr("xmlns") is not None:
        return ""
    return _kinds(rules).get(root.local, "")


def namespace_skip(data: bytes, rules) -> str:
    """이름공간이 필요한 파일인데 넣지 않는 이유 코드를 반환한다. 넣어도 되거나 필요 없으면 빈 문자열이다.
    DOCTYPE이 있으면 ``doctype``, 루트에 ``noNamespaceSchemaLocation``이 있으면 ``no-namespace-schema``다."""
    if not missing_namespace(data, rules):
        return ""
    doc, _problem = parse_xml(data, rules)
    assert doc is not None
    if b"<!DOCTYPE" in data[:doc.root.start]:
        return "doctype"
    if any(a.local == "noNamespaceSchemaLocation" and a.ns == XSI_NS for a in doc.root.attrs):
        return "no-namespace-schema"
    return ""


def add_namespace(data: bytes, rules) -> tuple[bytes, str]:
    """기본 이름공간이 없는 프레임워크 파일의 루트 요소에 ``xmlns="<base>/<종류>"``를 넣는다.
    (새 바이트, 종류)를 반환한다. 할 일이 없거나 ``xmlns.base``가 비어 있으면 원래 바이트와 빈 문자열이다.
    ``xmlns.base``가 URI 꼴이 아니어도 비어 있는 것으로 본다.
    ``namespace_skip``이 이유를 주는 파일도 그대로 반환한다."""
    base = (rules.text("xmlns.base") if rules is not None else "").strip().rstrip("/")
    if not base or not _URI.match(base):
        return data, ""
    kind = missing_namespace(data, rules)
    if not kind or namespace_skip(data, rules):
        return data, ""
    doc, _problem = parse_xml(data, rules)
    assert doc is not None
    root = doc.root
    # 루트 요소 이름 바로 뒤에 넣는다. 다른 속성의 순서와 공백은 그대로다
    at = root.start + 1 + len(root.qname.encode(doc.encoding))
    insert = b' xmlns="' + xml_attr_bytes(f"{base}/{kind}", doc.encoding) + b'"'
    return data[:at] + insert + data[at:], kind
