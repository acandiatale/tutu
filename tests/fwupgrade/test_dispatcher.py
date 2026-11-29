"""Dispatcher XML (5.1): the mvc / json / restful shapes and what is carried."""
from __future__ import annotations

import pytest
from lxml import etree

from sbmig.fwupgrade.contextxml import read_context
from sbmig.fwupgrade.dispatcher import DISPATCHER_CARRIED_REASONS, carried_notes, ordered_ids, read_dispatcher
from sbmig.fwupgrade.rules import load_rules

RULES = load_rules("Example")
PATH = "src/main/webapp/WEB-INF/action-servlet.xml"
HEAD = (b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<beans xmlns="http://www.springframework.org/schema/beans"\n'
        b'       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n')
TAIL = b"</beans>\n"

MVC = (b'    <bean id="urlMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
       b'        <property name="mappings">\n'
       b'            <props><prop key="/*.mvc">simpleController</prop></props>\n'
       b'        </property>\n'
       b'    </bean>\n'
       b'    <bean id="simpleController" class="com.example.fw.web.ExampleSimpleController"/>\n'
       b'    <bean id="viewResolver" class="org.springframework.web.servlet.view.InternalResourceViewResolver">\n'
       b'        <property name="viewClass" value="org.springframework.web.servlet.view.JstlView"/>\n'
       b'        <property name="prefix" value="/WEB-INF/jsp/"/>\n'
       b'        <property name="suffix" value=".jsp"/>\n'
       b'    </bean>\n')
JSON = (b'    <bean id="jsonMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
        b'        <property name="urlMap"><map><entry key="/*.json" value-ref="jsonController"/></map></property>\n'
        b'    </bean>\n'
        b'    <bean id="jsonController" class="com.example.fw.web.ExampleJsonController">\n'
        b'        <property name="viewPage" value="jsonView"/>\n'
        b'    </bean>\n'
        b'    <bean class="org.springframework.web.servlet.view.BeanNameViewResolver"/>\n'
        b'    <bean id="jsonView" class="org.springframework.web.servlet.view.json.MappingJackson2JsonView"/>\n')


ORDER = b'<property name="order" value="10"/>'


def with_order(data: bytes, *ids: str) -> bytes:
    """Expected carried bytes: the order property right after each named mapping's start tag."""
    for bean_id in ids:
        at = data.index(f'<bean id="{bean_id}"'.encode())
        end = data.index(b">", at) + 1
        data = data[:end] + b"\n        " + ORDER + data[end:]
    return data


# the servlet patterns of the dispatchers in these tests (every mapping key below ends with one of them)
PATTERNS = ["*.mvc", "*.do", "*.json"]


def read(*parts: bytes, servlet: str = "action", patterns=PATTERNS):
    return read_dispatcher(HEAD + b"".join(parts) + TAIL, PATH, servlet, RULES, patterns=patterns)


def test_mvc_shape():
    d = read(MVC)
    assert d.shape == "mvc" and d.rest == b"" and d.rest_ids == [] and not d.restful
    assert [(p.key, p.value) for p in d.props] == [("example.web.mvc.url-pattern", "*.mvc"),
                                                   ("spring.mvc.view.prefix", "/WEB-INF/jsp/"),
                                                   ("spring.mvc.view.suffix", ".jsp")]


def test_json_shape():
    d = read(JSON, servlet="json")
    assert d.shape == "json" and d.rest == b""
    assert [(p.key, p.value) for p in d.props] == [("example.web.json.url-pattern", "*.json")]


def test_mappings_as_properties_text():
    mvc = MVC.replace(b'<props><prop key="/*.mvc">simpleController</prop></props>',
                      b"<value>/*.mvc=simpleController</value>")
    assert read(mvc).shape == "mvc"


def test_restful_controller():
    d = read(b'    <bean id="rest" class="com.example.fw.web.RestfulController"/>\n')
    assert d.restful and d.shape == "other" and d.rest == b""
    assert [(p.key, p.value) for p in d.props] == [("example.web.restful.enabled", "true")]


def test_u5_interceptor_and_second_controller_are_carried():
    extra = MVC.replace(b'<property name="mappings">',
                        b'<property name="interceptors"><list><ref bean="authInterceptor"/></list></property>\n'
                        b'        <property name="mappings">')
    extra = extra.replace(b'<props><prop key="/*.mvc">simpleController</prop></props>',
                          b'<props><prop key="/*.mvc">simpleController</prop>'
                          b'<prop key="/admin/*.do">adminController</prop></props>')
    beans = (b'    <bean id="authInterceptor" class="com.example.shop.web.AuthInterceptor"/>\n'
             b'    <bean id="adminController" class="com.example.shop.web.AdminController"/>\n')
    data = HEAD + extra + beans + TAIL
    d = read_dispatcher(data, PATH, "action", RULES, patterns=PATTERNS)
    assert d.shape == "other" and d.props == []
    assert d.rest_ids == ["urlMapping", "simpleController", "viewResolver", "authInterceptor", "adminController"]
    assert d.rest == with_order(data, "urlMapping")       # nothing removed; only the order of the mapping
    # the carried file reads as a context file, so the clash check of 5.1 can use its ids
    assert read_context(d.rest, "x.xml", RULES).ok


def test_mvc_recognised_and_the_rest_carried_with_fixes():
    others = (b'    <!-- admin pages -->\n'
              b'    <bean id="adminMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
              b'        <property name="interceptors"><list><ref local="authInterceptor"/></list></property>\n'
              b'        <property name="mappings"><props><prop key="/admin/*.do">adminController</prop></props>'
              b'</property>\n'
              b'    </bean>\n'
              b'    <bean id="authInterceptor" class="com.example.shop.web.AuthInterceptor"/>\n'
              b'    <bean id="adminController" class="com.example.shop.web.AdminController"/>\n')
    d = read(MVC, others)
    assert d.shape == "mvc"
    assert d.rest_ids == ["adminMapping", "authInterceptor", "adminController"]
    assert d.rest == with_order(
        HEAD + others.replace(b'<ref local="authInterceptor"/>', b'<ref bean="authInterceptor"/>') + TAIL, "adminMapping")
    assert ordered_ids(d, RULES, patterns=PATTERNS) == ["adminMapping"] and ordered_ids(d, RULES, whole=True, patterns=PATTERNS) == ["urlMapping",
                                                                                              "adminMapping"]
    etree.fromstring(d.rest)


def test_both_shapes_in_one_file_recognises_mvc_and_carries_json_as_written():
    # MappingJackson2JsonView still exists on the target line: the carried json beans keep it
    d = read(MVC, JSON)
    assert d.shape == "mvc"
    assert b"jsonController" in d.rest and b"MappingJackson2JsonView" in d.rest


def test_controller_referred_to_by_a_carried_bean_is_not_recognised():
    ref = b'    <bean id="audit" class="com.example.shop.web.Audit"><property name="c" ref="simpleController"/></bean>\n'
    d = read(MVC, ref)
    assert d.shape == "other" and b"ExampleSimpleController" in d.rest


def test_view_resolver_with_an_unknown_property_is_not_recognised():
    mvc = MVC.replace(b'<property name="suffix" value=".jsp"/>',
                      b'<property name="suffix" value=".jsp"/>\n        <property name="exposeContextBeansAsAttributes" '
                      b'value="true"/>')
    assert read(mvc).shape == "other"


def test_unsafe_view_value_is_not_recognised():
    assert read(MVC.replace(b'value="/WEB-INF/jsp/"', b'value="${view.prefix}"')).shape == "other"


def test_missing_and_unreadable():
    assert read_dispatcher(b"", PATH, "action", RULES, patterns=PATTERNS).shape == "missing"
    bad = read_dispatcher(b"<beans><bean></beans>", PATH, "action", RULES, patterns=PATTERNS)
    assert bad.shape == "unreadable" and bad.problem and bad.rest == b""
    other_root = read_dispatcher(b"<web-app/>", PATH, "action", RULES, patterns=PATTERNS)
    assert other_root.shape == "unreadable"


def test_profile_beans_are_carried():
    prof = b'    <beans profile="dev">\n' + MVC.replace(b"    <", b"        <") + b"    </beans>\n"
    d = read(prof)
    assert d.shape == "other" and "simpleController" in d.rest_ids


# ---- whole file ---------------------------------------------------------------------------------------------------


def test_mvc_whole_keeps_the_recognised_beans_with_section_7_fixes():
    json_view = b'    <bean id="v" class="org.springframework.web.servlet.view.json.MappingJacksonJsonView"/>\n'
    prof = (b'    <beans profile="dev">\n'
            b'        <bean id="devBean" name="devAlias" class="com.example.shop.Dev"/>\n'
            b'    </beans>\n')
    mvc = MVC.replace(b'<bean id="simpleController" class', b'<bean id="simpleController" name="ctl" class')
    data = HEAD + mvc + json_view + prof + TAIL
    d = read_dispatcher(data, PATH, "action", RULES, patterns=PATTERNS)
    assert d.shape == "mvc"
    fixed = data.replace(b"view.json.MappingJacksonJsonView", b"view.json.JacksonJsonView")
    assert d.whole == with_order(fixed, "urlMapping")
    etree.fromstring(d.whole)
    assert b"ExampleSimpleController" in d.whole and b"ExampleSimpleController" not in d.rest
    assert len(d.rest) < len(d.whole)
    assert d.whole_ids == ["urlMapping", "simpleController", "ctl", "viewResolver", "v", "devBean", "devAlias"]
    assert d.rest_ids == ["v", "devBean", "devAlias"]


def test_whole_when_everything_is_recognised():
    d = read(MVC)
    assert d.rest == b"" and d.whole == with_order(HEAD + MVC + TAIL, "urlMapping")
    assert d.whole_ids == ["urlMapping", "simpleController", "viewResolver"]


def test_whole_is_empty_for_missing_and_unreadable():
    for data in (b"", b"<beans><bean></beans>"):
        d = read_dispatcher(data, PATH, "action", RULES, patterns=PATTERNS)
        assert d.whole == b"" and d.whole_ids == []


def test_alias_to_a_recognised_controller_keeps_the_shape_off():
    alias = b'    <alias name="simpleController" alias="ctl"/>\n'
    d = read(MVC, alias)
    assert d.shape == "other" and d.whole == d.rest and "ctl" in d.whole_ids


# ---- names used anywhere else, view resolver rules (docs/FW-UPGRADE.md section 5.1) -------------------------------

from sbmig.fwupgrade.dispatcher import DISPATCHER_REASONS

LEGACY = (b'    <bean id="legacyMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
          b'        <property name="mappings"><props><prop key="/legacy/old.do">simpleController</prop></props>'
          b'</property>\n    </bean>\n')


def test_second_mapping_naming_the_controller_in_text_keeps_the_file_whole():
    data = HEAD + MVC + LEGACY + TAIL
    d = read_dispatcher(data, PATH, "action", RULES, patterns=PATTERNS)
    assert d.shape == "other" and d.props == [] and d.problem == "referenced-elsewhere"
    assert d.rest == d.whole == with_order(data, "urlMapping", "legacyMapping")


@pytest.mark.parametrize("elsewhere", [
    b'    <bean id="x" class="com.example.shop.X"><property name="names"><value>a,viewResolver</value></property>'
    b"</bean>\n",
    b'    <bean id="x" class="com.example.shop.X"><property name="spel" value="#{urlMapping}"/></bean>\n',
    b'    <bean id="x" class="com.example.shop.X"><property name="c"><idref bean="simpleController"/></property>'
    b"</bean>\n",
    b'    <bean id="x" class="com.example.shop.X"><property name="t"><value><![CDATA[simpleController]]></value>'
    b"</property></bean>\n",
])
def test_any_other_occurrence_of_a_recognised_name_keeps_the_shape_off(elsewhere):
    d = read(MVC, elsewhere)
    assert d.shape == "other" and d.problem == "referenced-elsewhere"


@pytest.mark.parametrize("prop,shape,problem", [
    (b'<property name="viewClass" value="org.springframework.web.servlet.view.JstlView"/>', "mvc", ""),
    (b'<property name="viewClass" value="org.springframework.web.servlet.view.InternalResourceView"/>', "mvc", ""),
    (b'<property name="order" value="2"/>', "mvc", ""),
    (b'<property name="viewClass" value="com.example.shop.web.ShopView"/>', "other", "view-class"),
    (b'<property name="contentType" value="text/html;charset=EUC-KR"/>', "other", "view-property"),
])
def test_view_resolver_properties(prop, shape, problem):
    mvc = MVC.replace(b'<property name="viewClass" value="org.springframework.web.servlet.view.JstlView"/>', prop)
    d = read(mvc)
    assert (d.shape, d.problem) == (shape, problem)


def test_dispatcher_problem_codes_come_from_the_tuple():
    near_misses = [
        (MVC, LEGACY),
        (MVC.replace(b'value="/WEB-INF/jsp/"', b'value="${p}"'),),
        (MVC.replace(b'<prop key="/*.mvc">simpleController</prop>',
                     b'<prop key="/*.mvc">simpleController</prop><prop key="/*.do">simpleController</prop>'),),
        (JSON.replace(b'<bean class="org.springframework.web.servlet.view.BeanNameViewResolver"/>\n', b""),),
    ]
    problems = [read(*parts).problem for parts in near_misses]
    assert problems == ["referenced-elsewhere", "view-value", "several-mappings", "no-json-view"]
    assert set(problems) <= set(DISPATCHER_REASONS)


# ---- order of carried handler mappings ----------------------------------------------------------------------------


def test_self_closing_mapping_becomes_an_open_close_pair_and_an_existing_order_is_kept():
    body = (b'    <bean id="a" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping"'
            b' p:mappings="/x.do=/x.do"/>\n'
            b'    <bean id="b" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping" p:order="3"/>\n'
            b'    <bean id="c" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
            b'        <property name="order" value="1"/>\n    </bean>\n'
            b'    <bean id="/x.do" class="com.example.shop.web.X"/>\n')
    head = HEAD.replace(b'xmlns:xsi=', b'xmlns:p="http://www.springframework.org/schema/p"\n       xmlns:xsi=')
    data = head + body + TAIL
    d = read_dispatcher(data, PATH, "action", RULES, patterns=PATTERNS)
    expected = data.replace(
        b'p:mappings="/x.do=/x.do"/>',
        b'p:mappings="/x.do=/x.do">\n        ' + ORDER + b"\n    </bean>")
    assert d.rest == d.whole == expected
    etree.fromstring(d.rest)
    assert ordered_ids(d, RULES, patterns=PATTERNS) == ["a"] and "order-set" in DISPATCHER_CARRIED_REASONS


def test_order_insert_uses_the_beans_prefix_and_line_ends():
    data = (b'<b:beans xmlns:b="http://www.springframework.org/schema/beans">\r\n'
            b'\t<b:bean id="m" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\r\n'
            b'\t\t<b:property name="mappings" value="/a.do=x"/>\r\n\t</b:bean>\r\n'
            b'\t<b:bean id="x" class="com.example.shop.web.X"/>\r\n</b:beans>\r\n')
    d = read_dispatcher(data, PATH, "action", RULES, patterns=PATTERNS)
    assert d.rest == data.replace(b'SimpleUrlHandlerMapping">\r\n',
                                  b'SimpleUrlHandlerMapping">\r\n\t\t<b:property name="order" value="10"/>\r\n')



@pytest.mark.parametrize("elsewhere", [
    b"    <!-- simpleController handles every page -->\n",
    b"    <!-- viewResolver: JSP views -->\n",
    b'    <bean id="msg" class="java.lang.String"><constructor-arg value="urlMapping.title"/></bean>\n',
    b'    <bean id="msg" class="java.lang.String"><constructor-arg value="${simpleController.x}"/></bean>\n',
    b'    <bean id="msg" class="java.lang.String"><constructor-arg value="mySimpleController"/></bean>\n',
])
def test_comments_and_longer_words_do_not_count(elsewhere):
    # a comment or a longer word containing a recognised name does not refuse the shape
    d = read(MVC, elsewhere)
    assert d.shape == "mvc" and d.problem == ""



# ---- order placement, profiles, mvc elements (section 5.1) --------------------------------------------------------

MAPPING_DESC = (b'    <bean id="urlMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
                b"        <description>URL map of the shop</description>\n"
                b'        <meta key="owner" value="shop"/>\n'
                b'        <property name="mappings"><props><prop key="/hello.do">hello</prop></props></property>\n'
                b"    </bean>\n"
                b'    <bean id="hello" class="com.example.shop.web.Hello"/>\n')


def test_order_goes_after_description_and_meta():
    d = read(MAPPING_DESC)
    assert d.rest == HEAD + MAPPING_DESC.replace(
        b'<meta key="owner" value="shop"/>\n',
        b'<meta key="owner" value="shop"/>\n        ' + ORDER + b"\n") + TAIL


def test_order_after_a_description_that_is_the_only_child():
    body = (b'    <bean id="m" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping"'
            b' p:mappings="/a.do=x">\n'
            b"        <description>x</description>\n    </bean>\n")
    head = HEAD.replace(b'xmlns:xsi=', b'xmlns:p="http://www.springframework.org/schema/p"\n       xmlns:xsi=')
    d = read_dispatcher(head + body + TAIL, PATH, "action", RULES, patterns=PATTERNS)
    assert d.rest == head + body.replace(b"</description>", b"</description>\n        " + ORDER) + TAIL


def test_mapping_inside_a_profile_gets_an_order_too():
    prof = (b'    <bean id="hello" class="com.example.shop.web.Hello"/>\n'
            b'    <beans profile="default">\n'
            b'        <bean id="urlMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
            b'            <property name="mappings"><props><prop key="/hello.do">hello</prop></props></property>\n'
            b"        </bean>\n    </beans>\n")
    d = read(prof)
    assert ORDER in d.rest and ORDER in d.whole
    assert carried_notes(d, RULES, patterns=PATTERNS) == {"order-set": ["urlMapping"]}
    assert d.rest.index(ORDER) > d.rest.index(b'<bean id="urlMapping"')


MVC_HEAD = HEAD.replace(b'xmlns:xsi=', b'xmlns:mvc="http://www.springframework.org/schema/mvc"\n       xmlns:xsi=')


@pytest.mark.parametrize("element", [b"<mvc:annotation-driven/>", b"<mvc:default-servlet-handler/>",
                                     b"<mvc:annotation-driven></mvc:annotation-driven>"])
def test_bare_removable_mvc_element_is_removed_from_the_carried_bytes(element):
    data = MVC_HEAD + b"    " + element + b"\n" + MAPPING_DESC + TAIL
    d = read_dispatcher(data, PATH, "action", RULES, patterns=PATTERNS)
    assert element not in d.rest and element not in d.whole
    etree.fromstring(d.rest)
    local = element[5:].split(b"/")[0].split(b">")[0].decode()
    notes = carried_notes(d, RULES, patterns=PATTERNS)
    assert notes["order-set"] == ["urlMapping"] and notes["mvc-removed"] == [local]
    # the element is gone from the carried bytes, but it was there: annotated controllers may now answer
    assert notes.get("addresses-may-open") == (["annotation-driven"] if local == "annotation-driven" else None)
    assert carried_notes(d, RULES, whole=True, patterns=PATTERNS)["mvc-removed"] == [local]


@pytest.mark.parametrize("element,local", [
    (b'<mvc:annotation-driven conversion-service="cs"/>', "annotation-driven"),
    (b"<mvc:annotation-driven><mvc:message-converters/></mvc:annotation-driven>", "annotation-driven"),
    (b'<mvc:resources mapping="/res/**" location="/res/"/>', "resources"),
    (b'<mvc:interceptors><bean class="com.example.shop.web.I"/></mvc:interceptors>', "interceptors"),
])
def test_other_mvc_elements_stay_and_are_named(element, local):
    # patterns unknown: the interceptor is not wrapped, so the element stays byte for byte
    data = MVC_HEAD + b"    " + element + b"\n" + MAPPING_DESC + TAIL
    d = read_dispatcher(data, PATH, "action", RULES)
    assert element in d.rest and element in d.whole
    assert carried_notes(d, RULES)["mvc-namespace"] == [local]
    assert {"mvc-removed", "mvc-namespace"} <= set(DISPATCHER_CARRIED_REASONS)


# ---- interceptor scope and declarations that now apply application-wide -------------------------------------------

INTERCEPTORS = (b"    <mvc:interceptors>\n"
                b'        <bean id="audit" class="com.example.shop.web.AuditInterceptor"><property name="d">'
                b'<ref local="hello"/></property></bean>\n'
                b'        <ref bean="loginCheck"/>\n'
                b"        <mvc:interceptor>\n"
                b'            <mvc:mapping path="/admin/**"/>\n'
                b'            <bean class="com.example.shop.web.AdminInterceptor"/>\n'
                b"        </mvc:interceptor>\n"
                b"    </mvc:interceptors>\n"
                b'    <bean id="loginCheck" class="com.example.shop.web.LoginInterceptor"/>\n')


def wrapped(paths: list[str], body: bytes, indent: bytes = b"        ") -> bytes:
    maps = b"".join(indent + b"    " + f'<mvc:mapping path="{p}"/>'.encode() + b"\n" for p in paths)
    return b"<mvc:interceptor>\n" + maps + indent + b"    " + body + b"\n" + indent + b"</mvc:interceptor>"


@pytest.mark.parametrize("patterns,paths", [(["*.do"], ["/**/*.do"]), (["/app/*"], ["/app/**"]),
                                            (["*.do", "/report/*"], ["/**/*.do", "/report/**"])])
def test_interceptors_for_all_requests_are_scoped_to_the_servlet_patterns(patterns, paths):
    data = MVC_HEAD + INTERCEPTORS + MAPPING_DESC + TAIL
    d = read_dispatcher(data, PATH, "report", RULES, patterns=patterns)
    audit = (b'<bean id="audit" class="com.example.shop.web.AuditInterceptor"><property name="d">'
             b'<ref local="hello"/></property></bean>')
    expected = data.replace(audit, wrapped(paths, audit.replace(b"<ref local=", b"<ref bean="))).replace(
        b'<ref bean="loginCheck"/>', wrapped(paths, b'<ref bean="loginCheck"/>'))
    rest = d.rest.replace(b"\n        " + ORDER, b"")          # the mapping's order insert is tested elsewhere
    assert rest == expected
    etree.fromstring(d.rest)
    notes = carried_notes(d, RULES, patterns=patterns)
    assert notes["interceptors-scoped"] == ["audit", "loginCheck"]
    assert notes["application-wide"] == ["AdminInterceptor"]
    assert {"interceptors-scoped", "application-wide"} <= set(DISPATCHER_CARRIED_REASONS)


@pytest.mark.parametrize("patterns", [None, ["/"], ["/exact.do"], ["*.do", "/"]])
def test_interceptors_are_not_wrapped_when_the_patterns_do_not_allow_it(patterns):
    data = MVC_HEAD + INTERCEPTORS + MAPPING_DESC + TAIL
    d = read_dispatcher(data, PATH, "report", RULES, patterns=patterns)
    assert b"<mvc:interceptor>\n                <mvc:mapping" not in d.rest
    assert d.rest.count(b"<mvc:interceptor>") == 1
    assert carried_notes(d, RULES, patterns=patterns)["application-wide"] == ["audit", "loginCheck",
                                                                              "AdminInterceptor"]


def test_resolvers_and_view_elements_are_named_application_wide():
    body = (b'    <bean id="errors" class="org.springframework.web.servlet.handler.SimpleMappingExceptionResolver"/>\n'
            b'    <bean class="org.springframework.web.servlet.i18n.SessionLocaleResolver"/>\n'
            b'    <bean id="multipartResolver" class="org.springframework.web.multipart.support.'
            b'StandardServletMultipartResolver"/>\n'
            b'    <bean id="adapter" class="org.springframework.web.servlet.mvc.SimpleControllerHandlerAdapter"/>\n'
            b'    <mvc:view-controller path="/" view-name="home"/>\n'
            b'    <mvc:resources mapping="/r/**" location="/r/"/>\n')
    d = read_dispatcher(MVC_HEAD + body + TAIL, PATH, "report", RULES, patterns=PATTERNS)
    assert carried_notes(d, RULES, patterns=PATTERNS)["application-wide"] == ["errors", "SessionLocaleResolver", "multipartResolver",
                                                          "adapter", "view-controller", "resources"]


def test_a_recognised_view_resolver_is_not_named_in_rest_but_in_whole():
    d = read(MVC)
    assert "application-wide" not in carried_notes(d, RULES, patterns=PATTERNS)
    assert carried_notes(d, RULES, whole=True, patterns=PATTERNS)["application-wide"] == ["viewResolver"]


def test_removed_mvc_element_leaves_no_doubled_blank_line():
    data = (MVC_HEAD + b'    <bean id="hello" class="com.example.shop.web.Hello"/>\n\n'
            b"    <mvc:annotation-driven/>\n\n" + b'    <bean id="x" class="com.example.shop.web.X"/>\n' + TAIL)
    d = read_dispatcher(data, PATH, "report", RULES, patterns=PATTERNS)
    assert b"\n\n\n" not in d.rest and d.rest == data.replace(b"    <mvc:annotation-driven/>\n\n", b"")


# ---- order only where it cannot take over other addresses (section 5.1) -------------------------------------------

from sbmig.fwupgrade.model import MergeFacts  # noqa: E402

PHEAD = HEAD.replace(b'xmlns:xsi=', b'xmlns:p="http://www.springframework.org/schema/p"\n'
                     b'       xmlns:context="http://www.springframework.org/schema/context"\n'
                     b'       xmlns:aop="http://www.springframework.org/schema/aop"\n'
                     b'       xmlns:mvc="http://www.springframework.org/schema/mvc"\n       xmlns:xsi=')


def mapping(keys_xml: bytes, extra: bytes = b"") -> bytes:
    return (b'    <bean id="doMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
            + keys_xml + extra + b"    </bean>\n"
            + b'    <bean id="hello" class="com.example.shop.web.Hello"/>\n')


def props_keys(*keys: str) -> bytes:
    inner = "".join(f'<prop key="{k}">hello</prop>' for k in keys)
    return f'        <property name="mappings"><props>{inner}</props></property>\n'.encode()


def carried(body: bytes, patterns, merge=None):
    d = read_dispatcher(PHEAD + body + TAIL, PATH, "shop", RULES, patterns=patterns)
    return d, carried_notes(d, RULES, patterns=patterns, merge=merge)


@pytest.mark.parametrize("keys,patterns", [
    (["/hello.do"], ["*.do"]), (["/a/*.do"], ["*.do"]), (["/**/*.do"], ["*.do"]),
    (["/a.do", "/b.json"], ["*.do", "*.json"]), (["/**"], ["/*"]), (["/*", "/x"], ["/*"]),
])
def test_order_is_set_when_every_key_stays_inside_the_dispatchers_addresses(keys, patterns):
    d, notes = carried(mapping(props_keys(*keys)), patterns)
    assert ORDER in d.rest and notes.get("order-set") == ["doMapping"] and "order-not-set" not in notes


@pytest.mark.parametrize("body,patterns", [
    (mapping(props_keys("/**")), ["*.do"]),                                  # a catch-all key
    (mapping(props_keys("/*")), ["*.do"]),
    (mapping(props_keys("/hello.do", "/about")), ["*.do"]),                  # a key without the extension
    (mapping(props_keys("/hello.do"), b'        <property name="defaultHandler" ref="hello"/>\n'), ["*.do"]),
    (mapping(props_keys("/hello.do"), b'        <property name="rootHandler" ref="hello"/>\n'), ["*.do"]),
    (mapping(props_keys("/hello.do")), None),                               # patterns unknown
    (mapping(props_keys("/hello.do")), ["/app/*"]),                         # prefix-mapped, not the single one
    (mapping(props_keys("/hello.do")), ["/app/*", "*.do"]),
    (mapping(props_keys("${shop.path}")), ["*.do"]),                        # not literal text
    (mapping(b'        <property name="mappings" ref="shopMappings"/>\n'), ["*.do"]),   # a form we cannot read
])
def test_order_is_not_set_when_the_mapping_could_take_over_other_addresses(body, patterns):
    d, notes = carried(body, patterns)
    assert ORDER not in d.rest and notes["order-not-set"] == ["doMapping"] and "order-set" not in notes


def test_order_condition_reads_maps_and_text():
    url_map = b'        <property name="urlMap"><map><entry key="/a.do" value-ref="hello"/></map></property>\n'
    assert carried(mapping(url_map), ["*.do"])[1].get("order-set") == ["doMapping"]
    text = b'        <property name="mappings"><value>\n/a.do=hello\n/b.do=hello\n</value></property>\n'
    assert carried(mapping(text), ["*.do"])[1].get("order-set") == ["doMapping"]
    bad = b'        <property name="mappings"><value>\n/a.do=hello\n/=hello\n</value></property>\n'
    assert carried(mapping(bad), ["*.do"])[1].get("order-not-set") == ["doMapping"]


# ---- hazards of merging a carried file (section 5.1) --------------------------------------------------------------

ADMIN_VIEW = (b'    <bean id="adminViewResolver" class="org.springframework.web.servlet.view.InternalResourceViewResolver">\n'
              b'        <property name="prefix" value="/WEB-INF/admin/"/>\n'
              b'        <property name="suffix" value=".jsp"/>\n    </bean>\n')


def test_view_resolver_conflict_needs_the_written_mvc_view():
    body = mapping(props_keys("/page.do")) + ADMIN_VIEW
    assert "view-resolver-conflict" not in carried(body, ["*.do"])[1]
    notes = carried(body, ["*.do"], MergeFacts(mvc_view=("/WEB-INF/jsp/", ".jsp")))[1]
    assert notes["view-resolver-conflict"] == ["adminViewResolver"]
    same = carried(body, ["*.do"], MergeFacts(mvc_view=("/WEB-INF/admin/", ".jsp")))[1]
    assert "view-resolver-conflict" not in same
    placeholder = ADMIN_VIEW.replace(b'value="/WEB-INF/admin/"', b'value="${view.prefix}"')
    notes = carried(mapping(props_keys("/p.do")) + placeholder, ["*.do"],
                    MergeFacts(mvc_view=("${view.prefix}", ".jsp")))[1]
    assert notes["view-resolver-conflict"] == ["adminViewResolver"]       # not literally the same


@pytest.mark.parametrize("conf,name", [
    (b'    <context:property-placeholder location="classpath:web.properties"/>\n', "property-placeholder"),
    (b'    <bean id="webProps" class="org.springframework.context.support.PropertySourcesPlaceholderConfigurer">'
     b'<property name="location" value="classpath:web.properties"/></bean>\n', "webProps"),
])
def test_a_placeholder_configurer_is_named(conf, name):
    assert carried(conf + mapping(props_keys("/h.do")), ["*.do"])[1]["placeholder-configurer"] == [name]


def test_carried_legacy_configurer_is_renamed_and_never_removed():
    conf = (b'    <bean class="org.springframework.beans.factory.config.PropertyPlaceholderConfigurer">\n'
            b'        <property name="location" value="classpath:web.properties"/>\n    </bean>\n')
    d, notes = carried(conf + mapping(props_keys("/h.do")), ["*.do"])
    new = b"org.springframework.context.support.PropertySourcesPlaceholderConfigurer"
    assert new in d.rest and new in d.whole and b"beans.factory.config.PropertyPlaceholderConfigurer" not in d.rest
    assert notes["placeholder-configurer"] == ["PropertyPlaceholderConfigurer"]
    # a standard-location configurer is a root-file rule (6.2): in a carried file it stays
    std = (b'    <context:property-placeholder location="${CONFIG_PATH}/example.properties"/>\n'
           + mapping(props_keys("/h.do")))
    d, _ = carried(std, ["*.do"])
    assert b"property-placeholder" in d.rest


def test_same_class_in_root_and_servlet_config_aware():
    body = mapping(props_keys("/h.do")) + b'    <bean id="greeter" class="com.example.shop.svc.Greeter"/>\n'
    facts = MergeFacts(root_classes=frozenset({"com.example.shop.svc.Greeter"}),
                       servlet_config_aware=lambda cls: cls == "com.example.shop.web.Hello")
    notes = carried(body, ["*.do"], facts)[1]
    assert notes["same-class-in-root"] == ["greeter"] and notes["servlet-config-aware"] == ["hello"]
    bare = carried(body, ["*.do"], MergeFacts())[1]
    assert "same-class-in-root" not in bare and "servlet-config-aware" not in bare


@pytest.mark.parametrize("extra,names", [
    (b'    <context:component-scan base-package="com.example.shop.web"/>\n', ["component-scan"]),
    (b'    <bean name="/legacy.do" class="com.example.shop.web.Hello"/>\n', ["address-named-beans"]),
    (b'    <context:component-scan base-package="x"/>\n    <bean id="/old.do" class="com.example.shop.web.Hello"/>\n',
     ["component-scan", "address-named-beans"]),
])
def test_addresses_may_open(extra, names):
    # the dispatcher answered only its own patterns; now annotated controllers and address-named beans answer
    # at their own addresses, with or without a handler mapping and with or without mvc:annotation-driven
    assert carried(extra + mapping(props_keys("/h.do")), ["*.do"])[1]["addresses-may-open"] == names
    with_mvc = b"    <mvc:annotation-driven/>\n" + extra + mapping(props_keys("/h.do"))
    want = (["component-scan"] if "component-scan" in names else []) + ["annotation-driven"] + [
        n for n in names if n == "address-named-beans"]
    assert carried(with_mvc, ["*.do"])[1]["addresses-may-open"] == want
    no_mapping = extra + b'    <bean id="x" class="com.example.shop.X"/>\n'
    assert carried(no_mapping, ["*.do"])[1]["addresses-may-open"] == names
    # a dispatcher on / or /* had every address already, and unknown patterns say nothing
    for patterns in (["/"], ["/*"], None):
        assert "addresses-may-open" not in carried(extra + mapping(props_keys("/h.do")), patterns)[1]


def test_proxying_elements_are_application_wide_and_root_proxying_applies():
    body = b"    <aop:aspectj-autoproxy/>\n" + mapping(props_keys("/h.do"))
    assert "aspectj-autoproxy" in carried(body, ["*.do"])[1]["application-wide"]
    # matched by namespace, not by prefix: another prefix for the same namespace counts, a foreign one does not
    other = PHEAD.replace(b'xmlns:aop=', b'xmlns:a2="http://www.springframework.org/schema/aop" xmlns:aop2=')
    d = read_dispatcher(other + b"    <a2:config/>\n" + mapping(props_keys("/h.do")) + TAIL, PATH, "s", RULES,
                        patterns=["*.do"])
    assert carried_notes(d, RULES, patterns=["*.do"])["application-wide"] == ["config"]
    notes = carried(mapping(props_keys("/h.do")), ["*.do"], MergeFacts(root_proxying=("annotation-driven",)))[1]
    assert notes["root-proxying-applies"] == ["annotation-driven"]


def test_notes_follow_the_tuple_order_and_every_code_is_in_it():
    body = (b'    <context:property-placeholder location="classpath:w.properties"/>\n'
            + mapping(props_keys("/**")) + ADMIN_VIEW + b'    <bean name="/x.do" class="com.example.shop.web.Hello"/>\n')
    notes = carried(body, ["*.do"], MergeFacts(mvc_view=("/WEB-INF/jsp/", ".jsp")))[1]
    assert list(notes) == [c for c in DISPATCHER_CARRIED_REASONS if c in notes]
    assert set(notes) <= set(DISPATCHER_CARRIED_REASONS)
    assert DISPATCHER_CARRIED_REASONS == (
        "order-set", "order-not-set", "mvc-removed", "mvc-namespace", "interceptors-scoped", "application-wide",
        "view-resolver-conflict", "placeholder-configurer", "same-class-in-root", "addresses-may-open",
        "root-proxying-applies", "servlet-config-aware", "local-override-set", "json-view-replaced",
        "json-view-kept")


# ---- problem_ids: the beans a near-miss code is about -------------------------------------------------------------

JSON_VIEW = b'<bean id="jsonView" class="org.springframework.web.servlet.view.json.MappingJackson2JsonView"/>'


@pytest.mark.parametrize("parts,code,ids", [
    ((MVC.replace(b'<prop key="/*.mvc">simpleController</prop>',
                  b'<prop key="/*.mvc">simpleController</prop><prop key="/*.do">simpleController</prop>'),),
     "several-mappings", ["urlMapping"]),
    ((MVC.replace(b'<property name="mappings">', b'<property name="alwaysUseFullPath" value="true"/>\n'
                  b'        <property name="mappings">'),), "mapping-property", ["urlMapping"]),
    ((MVC.replace(b'class="com.example.fw.web.ExampleSimpleController"/>',
                  b'class="com.example.fw.web.ExampleSimpleController"><property name="x" value="1"/></bean>'),),
     "controller-property", ["simpleController"]),
    ((MVC.replace(b'key="/*.mvc"', b'key="/*.mvc?x"'),), "pattern-value", ["urlMapping"]),
    ((MVC[:MVC.index(b"    <bean id=\"viewResolver\"")],), "no-view-resolver", []),
    ((MVC, MVC[MVC.index(b"    <bean id=\"viewResolver\""):].replace(b'id="viewResolver"', b'id="otherResolver"')),
     "several-view-resolvers", ["viewResolver", "otherResolver"]),
    ((MVC.replace(b'<property name="suffix" value=".jsp"/>', b'<property name="suffix" value=".jsp"/>\n'
                  b'        <property name="contentType" value="text/html"/>'),), "view-property", ["viewResolver"]),
    ((MVC.replace(b'value="org.springframework.web.servlet.view.JstlView"', b'value="com.example.shop.V"'),),
     "view-class", ["viewResolver"]),
    ((MVC.replace(b'value="/WEB-INF/jsp/"', b'value="${p}"'),), "view-value", ["viewResolver"]),
    ((MVC, LEGACY), "referenced-elsewhere", ["simpleController"]),
    ((JSON.replace(b'<bean class="org.springframework.web.servlet.view.BeanNameViewResolver"/>\n', b""),),
     "no-json-view", []),
    ((JSON.replace(JSON_VIEW, JSON_VIEW.replace(b"/>", b'><property name="prefixJson" value="true"/></bean>')),),
     "view-property", ["jsonView"]),
])
def test_problem_ids_name_the_beans_of_the_near_miss(parts, code, ids):
    d = read(*parts)
    assert (d.shape, d.problem, d.problem_ids) == ("other", code, ids)
    assert code in DISPATCHER_REASONS


def test_problem_ids_are_empty_without_a_problem_and_hold_only_safe_names():
    assert read(MVC).problem_ids == [] and read(b'    <bean id="x" class="com.example.X"/>\n').problem_ids == []
    weird = MVC.replace(b'id="viewResolver"', b'id="view resolver"').replace(
        b'value="/WEB-INF/jsp/"', b'value="${p}"')
    d = read(weird)
    assert d.problem == "view-value" and d.problem_ids == []


# ---- inheritance, BeanNameUrlHandlerMapping, view resolver equivalence (section 5.1) ------------------------------

SUHM = b"org.springframework.web.servlet.handler.SimpleUrlHandlerMapping"


@pytest.mark.parametrize("body,refused", [
    # an abstract parent with an order would hand it to a class-less child with the key '/**'
    (b'    <bean id="base" class="' + SUHM + b'" abstract="true">\n' + props_keys("/a.do") + b"    </bean>\n"
     b'    <bean id="m" parent="base">\n' + props_keys("/**") + b"    </bean>\n", ["base", "m"]),
    # the parent holds the keys, the child holds nothing
    (b'    <bean id="base" class="' + SUHM + b'" abstract="true">\n' + props_keys("/a.do")
     + b'    </bean>\n    <bean id="m" parent="base"/>\n', ["base", "m"]),
    # a parent that is not abstract but named as parent
    (b'    <bean id="base" class="' + SUHM + b'">\n' + props_keys("/a.do") + b"    </bean>\n"
     b'    <bean id="m" parent="base">\n' + props_keys("/b.do") + b"    </bean>\n", ["base", "m"]),
    # a child with its own class and a class-less parent
    (b'    <bean id="base" abstract="true"><property name="alwaysUseFullPath" value="true"/></bean>\n'
     b'    <bean id="m" class="' + SUHM + b'" parent="base">\n' + props_keys("/**") + b"    </bean>\n", ["m"]),
    # a parent chain of two links resolves the child's class
    (b'    <bean id="a" class="' + SUHM + b'" abstract="true"/>\n    <bean id="b" parent="a" abstract="true"/>\n'
     b'    <bean id="m" parent="b">\n' + props_keys("/a.do") + b"    </bean>\n", ["a", "b", "m"]),
])
def test_no_order_for_a_mapping_that_inherits_or_is_inherited(body, refused):
    d, notes = carried(body + b'    <bean id="hello" class="com.example.shop.web.Hello"/>\n', ["*.do"])
    assert ORDER not in d.rest and notes["order-not-set"] == refused and "order-set" not in notes


def test_a_parent_chain_that_cannot_be_resolved_is_not_named():
    body = (b'    <bean id="m" parent="elsewhere">\n' + props_keys("/a.do") + b"    </bean>\n"
            b'    <bean id="x" parent="y"/>\n    <bean id="y" parent="x"/>\n')       # unknown parent, a cycle
    d, notes = carried(body, ["*.do"])
    assert ORDER not in d.rest and "order-not-set" not in notes and "order-set" not in notes


def test_a_long_parent_chain_is_bounded():
    links = b"".join(f'    <bean id="p{i}" parent="p{i + 1}"/>\n'.encode() for i in range(40))
    body = links + b'    <bean id="p40" class="' + SUHM + b'" abstract="true"/>\n'
    d, notes = carried(body, ["*.do"])
    # within 16 links the class is found and the beans are named; beyond it they are not mappings we know
    assert notes["order-not-set"][-1] == "p40" and "p0" not in notes["order-not-set"]


@pytest.mark.parametrize("body", [
    b'    <bean id="m" class="org.springframework.web.servlet.handler.BeanNameUrlHandlerMapping"/>\n'
    b'    <bean name="/a.do" class="com.example.shop.web.Hello"/>\n',
    b'    <bean class="org.springframework.web.servlet.handler.BeanNameUrlHandlerMapping" p:order="2"/>\n',
])
def test_a_bean_name_mapping_is_never_ordered_nor_named(body):
    # its addresses answer through Spring Boot's own beanNameHandlerMapping
    d, notes = carried(body, ["*.do"])
    assert ORDER not in d.rest and "order-not-set" not in notes and "order-set" not in notes


IRVR = b"org.springframework.web.servlet.view.InternalResourceViewResolver"
UBVR = b"org.springframework.web.servlet.view.UrlBasedViewResolver"


def resolver(cls: bytes, props: bytes, attrs: bytes = b"") -> bytes:
    return b'    <bean id="vr" class="' + cls + b'"' + attrs + b">\n" + props + b"    </bean>\n"


PS = (b'        <property name="prefix" value="/WEB-INF/jsp/"/>\n'
      b'        <property name="suffix" value=".jsp"/>\n')


@pytest.mark.parametrize("vr,conflict", [
    (resolver(IRVR, PS), False),                                                        # equal prefix and suffix
    (resolver(IRVR, PS + b'        <property name="order" value="2"/>\n'), False),      # view_ignored_props
    (resolver(IRVR, PS + b'        <property name="viewClass" value="org.springframework.web.servlet.view.JstlView"/>'
                       b"\n"), False),
    (resolver(IRVR, b"", b' p:prefix="/WEB-INF/jsp/" p:suffix=".jsp"'), False),        # p: attributes, equal
    (resolver(IRVR, PS.replace(b"/WEB-INF/jsp/", b"/WEB-INF/other/")), True),          # another prefix
    (resolver(UBVR, PS.replace(b"/WEB-INF/jsp/", b"/WEB-INF/views/")
              + b'        <property name="viewClass" value="org.springframework.web.servlet.view.JstlView"/>\n'),
     True),                                                                             # a UrlBasedViewResolver with another prefix
    (resolver(UBVR, PS + b'        <property name="viewClass" value="org.springframework.web.servlet.view.JstlView"/>'
                       b"\n"), False),
    (resolver(IRVR, PS + b'        <property name="viewNames" value="admin/*"/>\n'), True),
    (resolver(IRVR, PS + b'        <property name="viewClass" value="com.example.shop.web.ShopView"/>\n'), True),
    (resolver(IRVR, PS, b' p:exposeContextBeansAsAttributes="true"'), True),           # a p: attribute counts
    (resolver(IRVR, PS + b'        <constructor-arg value="x"/>\n'), True),
])
def test_view_resolver_conflict_unless_it_behaves_like_the_written_view(vr, conflict):
    notes = carried(mapping(props_keys("/p.do")) + vr, ["*.do"], MergeFacts(mvc_view=("/WEB-INF/jsp/", ".jsp")))[1]
    assert (notes.get("view-resolver-conflict") == ["vr"]) is conflict



def test_carried_renamed_configurer_gets_local_override_and_a_child_of_an_unseen_parent_is_named():
    conf = (b'    <bean class="org.springframework.beans.factory.config.PropertyPlaceholderConfigurer">\n'
            b'        <property name="location" value="classpath:web.properties"/>\n    </bean>\n'
            b'    <bean id="webPool" parent="rootPool"><property name="maxActive" value="3"/></bean>\n')
    d, notes = carried(conf + mapping(props_keys("/h.do")), ["*.do"])
    assert b'<property name="localOverride" value="true"/>' in d.rest
    assert notes["local-override-set"] == ["PropertySourcesPlaceholderConfigurer"]
    assert b'name="maxActive"' in d.rest and "xml-fix-not-applied" not in notes



@pytest.mark.parametrize("keys,patterns,set_", [
    (["/home.do"], ["/"], True),                     # a literal key of the default-mapped dispatcher
    (["/home.do", "/admin/list"], ["/", "*.do"], True),
    (["/**"], ["/"], False),
    (["/admin/*"], ["/"], False),
    (["/a?.do"], ["/"], False),
    (["/item/{id}"], ["/"], False),
])
def test_the_default_mapped_dispatcher_orders_only_literal_keys(keys, patterns, set_):
    d, notes = carried(mapping(props_keys(*keys)), patterns)
    assert (notes.get("order-set") == ["doMapping"]) is set_
    assert (notes.get("order-not-set") == ["doMapping"]) is (not set_)


def test_the_default_mapped_rule_keeps_the_other_conditions():
    body = mapping(props_keys("/home.do"), b'        <property name="defaultHandler" ref="hello"/>\n')
    assert carried(body, ["/"])[1]["order-not-set"] == ["doMapping"]


def test_the_recognised_json_shape_is_unaffected():
    d = read(JSON, servlet="json")
    assert d.shape == "json" and d.rest == b""



def test_a_carried_pool_keeps_the_old_class():
    pool = (b'    <bean id="reportDs" class="org.apache.commons.dbcp.BasicDataSource" destroy-method="close">'
            b'<property name="maxActive" value="2"/></bean>\n')
    data = PHEAD + pool + mapping(props_keys("/h.do")) + TAIL
    d = read_dispatcher(data, PATH, "rep", RULES, patterns=["*.do"])
    assert pool in d.rest and pool in d.whole


@pytest.mark.parametrize("view,code", [
    (b'    <bean id="jsonView" class="org.springframework.web.servlet.view.json.MappingJacksonJsonView"/>\n',
     "json-view-replaced"),
    (b'    <bean id="jsonView" class="org.springframework.web.servlet.view.json.MappingJacksonJsonView" '
     b'p:prettyPrint="true"/>\n', "json-view-kept"),
    (b'    <bean id="jsonView" class="org.springframework.web.servlet.view.json.MappingJacksonJsonView">'
     b'<constructor-arg value="x"/></bean>\n', "json-view-kept"),
    (b'    <bean id="jsonView" class="org.springframework.web.servlet.view.json.MappingJackson2JsonView">'
     b'<property name="prettyPrint" value="true"/></bean>\n', ""),
])
def test_a_carried_jackson1_view_is_replaced_only_when_it_sets_nothing(view, code):
    d = read_dispatcher(PHEAD + view + mapping(props_keys("/d.do")) + TAIL, PATH, "data", RULES, patterns=["*.do"])
    notes = carried_notes(d, RULES, patterns=["*.do"])
    assert (b"view.json.JacksonJsonView" in d.rest) is (code == "json-view-replaced")
    for c in ("json-view-replaced", "json-view-kept"):
        assert (notes.get(c) == ["jsonView"]) is (c == code)


def test_a_content_negotiating_resolver_is_always_a_conflict():
    cnvr = (b'    <bean id="cnvr" class="org.springframework.web.servlet.view.ContentNegotiatingViewResolver">'
            b'<property name="defaultViews"><list><bean class="org.springframework.web.servlet.view.json.'
            b'MappingJackson2JsonView"/></list></property></bean>\n')
    assert carried(cnvr + mapping(props_keys("/data.do")), ["*.do"])[1]["view-resolver-conflict"] == ["cnvr"]


@pytest.mark.parametrize("cls", [b"com.example.shop.web.SimpleUrlHandlerMapping",
                                 b"com.example.shop.web.InternalResourceViewResolver"])
def test_a_project_class_named_like_a_spring_class_is_not_recognised_or_edited(cls):
    if b"Mapping" in cls:
        body = MVC.replace(b"org.springframework.web.servlet.handler.SimpleUrlHandlerMapping", cls)
    else:
        body = MVC.replace(b"org.springframework.web.servlet.view.InternalResourceViewResolver", cls)
    d = read(body)
    assert d.shape == "other" and cls in d.rest
    if b"Mapping" in cls:
        assert b'name="order"' not in d.rest                # no order into a project class


def test_an_own_class_named_like_the_frameworks_controller_is_not_a_shape():
    own = frozenset({"com.example.fw.web.ExampleSimpleController"})
    d = read_dispatcher(HEAD + MVC + TAIL, PATH, "action", RULES, patterns=PATTERNS, own_classes=own)
    assert d.shape == "other" and d.props == [] and b"ExampleSimpleController" in d.rest
    assert "order-set" in carried_notes(d, RULES, patterns=PATTERNS, own_classes=own)
    assert read(MVC).shape == "mvc"                           # without the fact: the framework's controller


def test_an_own_class_named_like_the_rest_controller_is_carried():
    rest = b'    <bean id="rest" class="com.example.shop.web.RestfulController"/>\n'
    d = read_dispatcher(HEAD + rest + TAIL, PATH, "action", RULES, patterns=PATTERNS,
                        own_classes=frozenset({"com.example.shop.web.RestfulController"}))
    assert not d.restful and d.props == [] and rest in d.rest
