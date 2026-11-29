"""Section 8 / U13: the framework's own XML files get their default namespace."""
from __future__ import annotations

from lxml import etree

from sbmig.fwupgrade.rules import load_rules
from sbmig.fwupgrade.xmlns import add_namespace, missing_namespace

BASE = "http://www.example.invalid/examplefw"
RULES = load_rules("Example", {"xmlns": {"base": BASE + "/"}})
NO_BASE = load_rules("Example")

SERVICE = ('<?xml version="1.0" encoding="EUC-KR"?>\r\n'
           "<!-- 주문 서비스 -->\r\n"
           '<service   id="order"\r\n  version="1">\r\n'
           '  <activity name="find" class="com.example.shop.Find"><![CDATA[ a < b ]]></activity>\r\n'
           "  <note>&amp; 한글</note>\r\n"
           "</service>\r\n").encode("euc-kr")
QUERY = b'<?xml version="1.0" encoding="UTF-8"?>\n<queryMap><query id="q">select 1</query></queryMap>\n'


def test_u13_service_gets_the_namespace_and_nothing_else_changes():
    out, kind = add_namespace(SERVICE, RULES)
    assert kind == "service"
    insert = f' xmlns="{BASE}/service"'.encode()
    at = SERVICE.index(b"<service") + len(b"<service")
    assert out == SERVICE[:at] + insert + SERVICE[at:]
    root = etree.fromstring(out)
    assert root.tag == "{" + BASE + "/service}service"
    assert root[0].tag == "{" + BASE + "/service}activity"


def test_query_file():
    out, kind = add_namespace(QUERY, RULES)
    assert kind == "query" and b'<queryMap xmlns="' + BASE.encode() + b'/query">' in out


def test_missing_namespace_kinds():
    assert missing_namespace(SERVICE, RULES) == "service"
    assert missing_namespace(QUERY, NO_BASE) == "query"
    assert missing_namespace(b'<service xmlns="urn:x"/>', RULES) == ""
    assert missing_namespace(b'<service xmlns=""/>', RULES) == ""
    assert missing_namespace(b'<s:service xmlns:s="urn:x"/>', RULES) == ""
    assert missing_namespace(b"<beans/>", RULES) == ""
    assert missing_namespace(b"<service>", RULES) == ""


def test_nothing_to_do_returns_the_same_bytes():
    assert add_namespace(SERVICE, NO_BASE) == (SERVICE, "")
    ns = b'<service xmlns="urn:x"/>'
    assert add_namespace(ns, RULES) == (ns, "")
    assert add_namespace(b"<service", RULES) == (b"<service", "")


def test_a_base_that_is_not_a_uri_counts_as_empty():
    for bad in ('urn:a&"b', "not a uri", "http://x/<y>"):
        rules = load_rules("Example", {"xmlns": {"base": bad}})
        assert add_namespace(b"<service/>", rules) == (b"<service/>", "")


def test_doctype_or_no_namespace_schema_gets_no_namespace():
    from sbmig.fwupgrade.xmlns import XMLNS_REASONS, namespace_skip
    dtd = b'<?xml version="1.0"?>\n<!DOCTYPE service SYSTEM "service.dtd">\n<service id="a"/>\n'
    xsd = (b'<service xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
           b'xsi:noNamespaceSchemaLocation="service.xsd"/>')
    assert add_namespace(dtd, RULES) == (dtd, "") and namespace_skip(dtd, RULES) == "doctype"
    assert add_namespace(xsd, RULES) == (xsd, "") and namespace_skip(xsd, RULES) == "no-namespace-schema"
    assert missing_namespace(dtd, RULES) == "service"            # still a file without a namespace
    assert namespace_skip(SERVICE, RULES) == "" and namespace_skip(b"<beans/>", RULES) == ""
    assert {"doctype", "no-namespace-schema"} == set(XMLNS_REASONS)
