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
    ("org.springframework.web.servlet.view.json.MappingJackson2JsonView",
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


def test_dbcp_class_and_properties_including_p_attributes_and_inner_beans():
    body = (b'  <bean id="holder" class="com.example.shop.Holder">\n'
            b'    <property name="ds"><bean class="org.apache.commons.dbcp.BasicDataSource" p:maxWait="5"\n'
            b'        p:maxActive-ref="size"><property name="maxActive" value="3"/></bean></property>\n'
            b'  </bean>\n')
    out, n = fix(body)
    assert out == (b'  <bean id="holder" class="com.example.shop.Holder">\n'
                   b'    <property name="ds"><bean class="org.apache.commons.dbcp2.BasicDataSource" '
                   b'p:maxWaitMillis="5"\n        p:maxTotal-ref="size"><property name="maxTotal" value="3"/></bean>'
                   b'</property>\n  </bean>\n')
    assert n == 4


def test_property_rename_skipped_when_new_name_exists():
    body = (b'  <bean class="org.apache.commons.dbcp.BasicDataSource">\n'
            b'    <property name="maxActive" value="3"/><property name="maxTotal" value="4"/>\n  </bean>\n')
    out, n = fix(body)
    assert b'name="maxActive"' in out and n == 1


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


def test_a_not_renamed_bean_without_a_safe_name_keeps_its_reason():
    from sbmig.fwupgrade.contextxml import plan_context, read_context
    from sbmig.fwupgrade.dispatcher import carried_notes, read_dispatcher
    from sbmig.fwupgrade.xmlfix import fix_spring_xml_report
    xml = (b'<beans xmlns="http://www.springframework.org/schema/beans"><bean id="ds:orders" parent="elsewherePool">'
           b'<property name="maxActive" value="7"/></bean><bean id="ok" parent="p2"><property name="maxWait" value="1"/>'
           b"</bean></beans>")
    assert fix_spring_xml_report(xml, RULES)[1:] == (0, ["ok", ""])
    plan = plan_context([read_context(xml, "a.xml", RULES)], RULES)
    assert [i.what for i in plan.items if i.code == "XML_BEANS_KEPT"] == ["ok; xml-fix-not-applied: ok"]
    alone = xml.replace(b'<bean id="ok" parent="p2"><property name="maxWait" value="1"/></bean>', b"")
    plan = plan_context([read_context(alone, "a.xml", RULES)], RULES)
    assert [i.what for i in plan.items if i.code == "XML_BEANS_KEPT"] == ["xml-fix-not-applied"]
    d = read_dispatcher(alone, "a.xml", "s", RULES, patterns=["*.do"])
    assert carried_notes(d, RULES, patterns=["*.do"])["xml-fix-not-applied"] == [""]
