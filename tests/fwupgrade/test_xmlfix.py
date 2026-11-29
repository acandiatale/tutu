"""Section 7 fixes in kept Spring XML and the logback ``<level>`` fix."""
from __future__ import annotations

import pytest
from lxml import etree

from sbmig.fwupgrade.rules import load_rules
from sbmig.fwupgrade.xmlfix import fix_logback, fix_spring_xml

RULES = load_rules("Example")
HEAD = (b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<beans xmlns="http://www.springframework.org/schema/beans"\n'
        b'       xmlns:p="http://www.springframework.org/schema/p"\n'
        b'       xmlns:mongo="http://www.springframework.org/schema/data/mongo">\n')
TAIL = b"</beans>\n"


def fix(body: bytes) -> tuple[bytes, int]:
    out, n = fix_spring_xml(HEAD + body + TAIL, RULES)
    etree.fromstring(out)
    return out[len(HEAD):-len(TAIL)], n


@pytest.mark.parametrize("old,new", [
    ("org.springframework.web.servlet.view.json.MappingJacksonJsonView",
     "org.springframework.web.servlet.view.json.JacksonJsonView"),
    ("org.springframework.scheduling.quartz.CronTriggerBean",
     "org.springframework.scheduling.quartz.CronTriggerFactoryBean"),
    ("org.springframework.scheduling.quartz.SimpleTriggerBean",
     "org.springframework.scheduling.quartz.SimpleTriggerFactoryBean"),
    ("org.springframework.scheduling.quartz.JobDetailBean",
     "org.springframework.scheduling.quartz.JobDetailFactoryBean"),
])
def test_class_renames(old, new):
    out, n = fix(f'  <bean id="x" class="{old}"/>\n'.encode())
    assert out == f'  <bean id="x" class="{new}"/>\n'.encode() and n == 1


def test_simple_name_alone_is_not_renamed():
    body = b'  <bean id="x" class="com.example.shop.MappingJackson2JsonView"/>\n'
    assert fix(body) == (body, 0)


def test_ref_local_and_idref_local():
    out, n = fix(b'  <bean id="a" class="x.A"><property name="b"><ref local="b"/></property>'
                 b'<property name="c"><idref local="c"/></property></bean>\n')
    assert out == (b'  <bean id="a" class="x.A"><property name="b"><ref bean="b"/></property>'
                   b'<property name="c"><idref bean="c"/></property></bean>\n')
    assert n == 2


def test_mongo_db_factory_attribute():
    out, n = fix(b'  <mongo:db-factory id="f" dbname="shop" mongo-ref="mongo"/>\n')
    assert out == b'  <mongo:db-factory id="f" dbname="shop" mongo-client-ref="mongo"/>\n' and n == 1


def test_fix_is_idempotent_and_leaves_other_bytes():
    body = (b'  <!-- keep &amp; this -->\n'
            b'  <bean   class="org.springframework.scheduling.quartz.CronTriggerBean"  id="t" ><![CDATA[]]></bean>\r\n')
    once, n1 = fix(body)
    assert once == body.replace(b"CronTriggerBean", b"CronTriggerFactoryBean") and n1 == 1
    twice, n2 = fix(once)
    assert twice == once and n2 == 0


def test_unreadable_or_foreign_files_are_returned_unchanged():
    assert fix_spring_xml(b"<beans><bean>", RULES) == (b"<beans><bean>", 0)
    other = b'<web-app><bean class="org.springframework.scheduling.quartz.CronTriggerBean"/></web-app>'
    assert fix_spring_xml(other, RULES) == (other, 0)


# ---- logback --------------------------------------------------------------------------------------------------


def test_logback_level_child_becomes_attribute():
    data = (b'<?xml version="1.0" encoding="UTF-8"?>\n<configuration>\n'
            b'  <logger name="com.example.shop" additivity="false">\n'
            b'    <level value="DEBUG"/>\n'
            b'  </logger>\n'
            b'  <logger name="org.x"><level value="INFO"/><appender-ref ref="A"/></logger>\n'
            b'  <logger name="org.y">\n    <!-- why -->\n    <level value="WARN"/>\n  </logger>\n'
            b'  <root><level value="INFO"/></root>\n'
            b'</configuration>\n')
    out, n = fix_logback(data)
    assert n == 1
    assert out == data.replace(b'<logger name="com.example.shop" additivity="false">\n'
                               b'    <level value="DEBUG"/>\n  </logger>',
                               b'<logger name="com.example.shop" additivity="false" level="DEBUG"/>')
    etree.fromstring(out)


def test_logback_unreadable_is_unchanged():
    assert fix_logback(b"<configuration>") == (b"<configuration>", 0)





@pytest.mark.parametrize("cls", ["org.apache.commons.dbcp.BasicDataSource",
                                 "org.springframework.web.servlet.view.json.MappingJackson2JsonView"])
def test_classes_that_still_exist_are_never_renamed(cls):
    # the old pool and the Jackson 2 view work on the target line: their libraries stay on the classpath instead
    body = (f'  <bean id="x" class="{cls}" p:maxActive="3"><property name="maxWait" value="1"/></bean>\n'
            f'  <bean id="y" parent="x"><property name="maxActive" value="2"/></bean>\n').encode()
    assert fix(body) == (body, 0)


def test_a_jackson1_view_is_replaced_only_when_it_sets_nothing_and_both_outcomes_are_named():
    from sbmig.fwupgrade.xmlfix import FIX_NOTE_REASONS, fix_spring_xml_report
    old = b"org.springframework.web.servlet.view.json.MappingJacksonJsonView"
    body = (b'  <bean id="bare" class="' + old + b'"/>\n'
            b'  <bean id="pretty" class="' + old + b'"><property name="prettyPrint" value="true"/></bean>\n'
            b'  <bean id="v:1" class="' + old + b'" p:prettyPrint="true"/>\n'
            b'  <bean id="ctor" class="' + old + b'"><constructor-arg value="x"/></bean>\n')
    out, n, notes = fix_spring_xml_report(HEAD + body + TAIL, RULES)
    assert n == 1 and out.count(b"view.json.JacksonJsonView") == 1
    # a bean whose id is not a safe name keeps its reason through an empty entry
    assert notes == {"json-view-replaced": ["bare"], "json-view-kept": ["pretty", "ctor", ""]}
    assert set(notes) <= set(FIX_NOTE_REASONS)
