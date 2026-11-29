"""U15: hostile XML is refused or skipped within a time budget and never raises; files that are not regular files
are not opened."""
from __future__ import annotations

import os
import random
import time

import pytest

from sbmig.fwupgrade.contextxml import parse_xml, plan_context, read_context, read_xml_bytes
from sbmig.fwupgrade.dispatcher import carried_notes, read_dispatcher
from sbmig.fwupgrade.model import MergeFacts
from sbmig.fwupgrade.rules import load_rules
from sbmig.fwupgrade.xmlfix import fix_logback, fix_spring_xml
from sbmig.fwupgrade.xmlns import add_namespace, missing_namespace

RULES = load_rules("Example", {"xmlns": {"base": "http://www.example.invalid/examplefw"}})
MERGE = MergeFacts(root_classes=frozenset({"x.Y", "com.example.I"}), root_proxying=("config",),
                   mvc_view=("/WEB-INF/jsp/", ".jsp"), servlet_config_aware=lambda cls: cls.endswith("I"))
BEANS = b'<beans xmlns="http://www.springframework.org/schema/beans">'
TWO_MB = 2 * 1024 * 1024
BUDGET = 2.0

LAUGHS = (b'<?xml version="1.0"?>\n<!DOCTYPE beans [\n <!ENTITY a "aaaaaaaaaa">\n'
          + b"".join(f' <!ENTITY {chr(98 + i)} "{("&" + chr(97 + i) + ";") * 10}">\n'.encode() for i in range(9))
          + b']>\n' + BEANS + b'<bean id="x" class="a.B"><property name="p" value="&j;"/></bean>'
          + b'<bean id="y" class="a.B"><property name="p"><value>&j;</value></property></bean></beans>')
EXTERNAL = (b'<?xml version="1.0"?>\n<!DOCTYPE beans [<!ENTITY ext SYSTEM "file:///etc/passwd">]>\n' + BEANS
            + b'<bean id="x" class="a.B"><property name="p"><value>&ext;</value></property></bean></beans>')


def adversarial() -> dict[str, bytes]:
    n = TWO_MB
    return {
        "unclosed attribute": BEANS + b'<bean id="' + b"x" * n,
        "many open angles": BEANS + b"<" * n,
        "many start tags": BEANS + b"<a " * (n // 3),
        "deep nesting": BEANS + b"<bean>" * (n // 6),
        "deep closed nesting": BEANS + b"<a>" * 50_000 + b"</a>" * 50_000 + b"</beans>",
        "attribute spam": BEANS[:-1] + b' a="1"' * (n // 6) + b"/>",
        "long white space": BEANS + b"<bean" + b" " * n + b"/></beans>",
        "doctype brackets": b"<!DOCTYPE beans [" + b"[" * n + b">" + BEANS + b"</beans>",
        "comment opener spam": BEANS + b"<!--" * (n // 4),
        "cdata": BEANS + b"<![CDATA[" + b"]" * n,
        "quotes": BEANS + b'<bean a=' + b'"' * n,
        "valid but big": BEANS + b'<bean id="a" class="x.Y"/>\n' * (n // 28) + b"</beans>",
        "entity spam": BEANS + b"<bean id='&amp;" + b"&#65;" * (n // 5) + b"'/></beans>",
        "billion laughs": LAUGHS,
        # crafted well-formed files that used to be quadratic
        "rest controllers and ref local": fill(f'<bean class="{FW}.web.RestfulController"/>\n'
                                               '<bean class="x.Y"><property name="p"><ref local="z"/></property></bean>\n'),
        "mappings to one controller": fill(MAPPING, CTRL),
        "mappings to one controller with a view resolver": fill(MAPPING, CTRL + VIEW),
        "interceptors each with a ref local": fill(
            '<bean class="com.example.I"><property name="t"><ref local="target"/></property></bean>\n',
            '<bean id="target" class="java.lang.Object"/>\n<mvc:interceptors>\n', "</mvc:interceptors>\n"),
        "standard placeholders and ref local": fill(
            '<context:property-placeholder location="${CONFIG_PATH}/example.properties"/>\n'
            '<bean class="x.Y"><property name="p"><ref local="z"/></property></bean>\n'),
    }


FW = "com.example.fw"
CRAFT_HEAD = ('<?xml version="1.0" encoding="UTF-8"?>\n<beans xmlns="http://www.springframework.org/schema/beans" '
              'xmlns:context="http://www.springframework.org/schema/context" '
              'xmlns:mvc="http://www.springframework.org/schema/mvc">\n')
MAPPING = ('<bean class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">'
           '<property name="mappings" value="/*.mvc=c"/></bean>\n')
CTRL = f'<bean id="c" class="{FW}.mvc.ExampleSimpleController"/>\n'
VIEW = ('<bean class="org.springframework.web.servlet.view.InternalResourceViewResolver">'
        '<property name="prefix" value="/a/"/><property name="suffix" value=".jsp"/></bean>\n')


def fill(unit: str, extra_head: str = "", extra_tail: str = "") -> bytes:
    head = CRAFT_HEAD + extra_head
    n = (TWO_MB - len(head) - len(extra_tail)) // len(unit)
    return (head + unit * n + extra_tail + "</beans>\n").encode()


CALLS = {
    "read_context": lambda d: read_context(d, "a.xml", RULES),
    "plan_context": lambda d: plan_context([read_context(d, "a.xml", RULES)], RULES),
    "read_dispatcher": lambda d: read_dispatcher(d, "a.xml", "s", RULES, patterns=["*.do"]),
    "carried_notes": lambda d: carried_notes(read_dispatcher(d, "a.xml", "s", RULES, patterns=["*.do"]), RULES,
                                             patterns=["*.do"], merge=MERGE),
    "fix_spring_xml": lambda d: fix_spring_xml(d, RULES),
    "fix_logback": fix_logback,
    "missing_namespace": lambda d: missing_namespace(d, RULES),
    "add_namespace": lambda d: add_namespace(d, RULES),
}


@pytest.mark.parametrize("call", sorted(CALLS))
@pytest.mark.parametrize("name", sorted(adversarial()))
def test_adversarial_input_finishes_quickly_and_never_raises(name, call):
    # the budget is CPU time, so that other processes on a loaded machine do not decide the result; the wall
    # clock guard catches a hang (a blocking read never shows as CPU time)
    data = adversarial()[name]
    t0, c0 = time.perf_counter(), time.process_time()
    CALLS[call](data)
    cpu, wall = time.process_time() - c0, time.perf_counter() - t0
    assert cpu < BUDGET, f"{call} on {name}: {cpu:.2f}s CPU"
    assert wall < 3 * BUDGET, f"{call} on {name}: {wall:.2f}s wall"


def test_entities_are_never_expanded():
    for data in (LAUGHS, EXTERNAL):
        cf = read_context(data, "a.xml", RULES)
        for b in cf.beans:
            for p in b.props:
                assert len(p.value) < 100 and "root:" not in p.value
        plan = plan_context([cf], RULES)
        out = plan.files.get("a.xml", data)
        assert len(out) <= len(data) + 100 and b"root:" not in out


def test_too_big_is_not_parsed():
    small = load_rules("Example", {"files": {"max_xml_kb": 1}})
    data = BEANS + b'<bean id="a" class="x.Y"/>' * 100 + b"</beans>"
    cf = read_context(data, "a.xml", small)
    assert not cf.ok and cf.problem == "too-large"
    assert fix_spring_xml(data, small) == (data, 0)


@pytest.mark.parametrize("data", [
    "<beans/>".encode("utf-16"),
    b'<?xml version="1.0" encoding="UTF-16"?><beans/>',
    b'<?xml version="1.0" encoding="EBCDIC-NOPE"?><beans/>',
    b"",
    b"\x00\x00\x00",
    b"<beans/><beans/>",
    b"not xml at all",
])
def test_refused_encodings_and_shapes(data):
    cf = read_context(data, "a.xml", RULES)
    assert not cf.ok and cf.problem
    doc, problem = parse_xml(data, RULES)
    assert doc is None and problem


def test_random_mutations_never_raise():
    base = (b'<?xml version="1.0" encoding="UTF-8"?>\n' + BEANS[:-1]
            + b' xmlns:p="http://www.springframework.org/schema/p">\n'
            b'  <!-- c --><bean id="cacheManager" name="a,b" class="com.example.fw.cache.ExampleEhCacheManager"/>\n'
            b'  <bean id="ds" class="org.apache.commons.dbcp.BasicDataSource" p:url="${u}">'
            b'<property name="maxActive"><value><![CDATA[3]]></value></property></bean>\n'
            b'  <bean id="m" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">'
            b'<property name="mappings"><props><prop key="/*.mvc">c</prop></props></property></bean>\n'
            b'</beans>\n')
    rnd = random.Random(1234)
    alphabet = b'<>/="\'&;![]-? \n:abx'
    for _ in range(400):
        data = bytearray(base)
        for _ in range(rnd.randint(1, 6)):
            i = rnd.randrange(len(data))
            op = rnd.random()
            if op < 0.4:
                data[i] = rnd.choice(alphabet)
            elif op < 0.7:
                del data[i]
            else:
                data.insert(i, rnd.choice(alphabet))
        d = bytes(data)
        for call in CALLS.values():
            call(d)


# ---- files that are not regular files ------------------------------------------------------------------------


def test_symlink_fifo_and_directory_are_not_opened(tmp_path):
    real = tmp_path / "real.xml"
    real.write_bytes(b"<beans/>")
    link = tmp_path / "link.xml"
    link.symlink_to(real)
    fifo = tmp_path / "pipe.xml"
    os.mkfifo(fifo)
    t0 = time.perf_counter()
    for p in (link, fifo, tmp_path):
        data, problem = read_xml_bytes(p, RULES)
        assert data is None and problem == "not-regular-file"
    assert time.perf_counter() - t0 < BUDGET
    data, problem = read_xml_bytes(real, RULES)
    assert data == b"<beans/>" and problem == ""
    missing, problem = read_xml_bytes(tmp_path / "nope.xml", RULES)
    assert missing is None and problem == "cannot-read"


def test_file_above_the_cap_is_not_read(tmp_path):
    small = load_rules("Example", {"files": {"max_xml_kb": 1}})
    big = tmp_path / "big.xml"
    big.write_bytes(b"<beans>" + b" " * 2048 + b"</beans>")
    data, problem = read_xml_bytes(big, small)
    assert data is None and problem == "too-large"
