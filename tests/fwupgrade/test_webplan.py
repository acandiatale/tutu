"""webplan: web.xml plus already-read dispatcher files -> Boot properties, registration beans, carried files, items.

Covers U2 (only an mvc dispatcher -> json switched off), U6 (a custom filter and a listener keep their order) and
the web half of U1 (mvc + json dispatchers, no web.xml or dispatcher file left)."""
from __future__ import annotations

import time

import pytest

from sbmig.analyze.webxml import parse_web_xml
from sbmig.fwupgrade.model import DispatcherFile, Prop
from sbmig.fwupgrade.rules import load_rules
from sbmig.fwupgrade.webplan import dispatcher_servlets, plan_web, safe_value
from sbmig.restructure.webxml_registrations import ClassInfo

WEB_XML = "src/main/webapp/WEB-INF/web.xml"
NS = 'xmlns="https://jakarta.ee/xml/ns/jakartaee" version="6.0"'


@pytest.fixture(scope="module")
def rules():
    return load_rules("Example")


def web_xml(body: str) -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<web-app {NS}>\n{body}\n</web-app>\n'


def model(body: str):
    return parse_web_xml(web_xml(body), WEB_XML)


def servlet(name: str, pattern: str, location: str | None = None, cls="org.springframework.web.servlet.DispatcherServlet"):
    param = (f"<init-param><param-name>contextConfigLocation</param-name><param-value>{location}</param-value>"
             "</init-param>") if location is not None else ""
    return (f"<servlet><servlet-name>{name}</servlet-name><servlet-class>{cls}</servlet-class>{param}"
            f"<load-on-startup>1</load-on-startup></servlet>"
            f"<servlet-mapping><servlet-name>{name}</servlet-name><url-pattern>{pattern}</url-pattern>"
            "</servlet-mapping>")


def mvc_file(servlet_name="action", path="src/main/webapp/WEB-INF/action-servlet.xml", rest=b"", rest_ids=()):
    return DispatcherFile(servlet=servlet_name, path=path, data=b"<beans/>", shape="mvc",
                          props=[Prop("example.web.mvc.url-pattern", "*.mvc"),
                                 Prop("spring.mvc.view.prefix", "/WEB-INF/jsp/"),
                                 Prop("spring.mvc.view.suffix", ".jsp")],
                          rest=rest, rest_ids=list(rest_ids))


def json_file(servlet_name="json", path="src/main/webapp/WEB-INF/json-servlet.xml"):
    return DispatcherFile(servlet=servlet_name, path=path, data=b"<beans/>", shape="json",
                          props=[Prop("example.web.json.url-pattern", "*.json")])


def no_class(_fqcn):
    return None


def keys(plan) -> dict[str, str]:
    return {p.key: p.value for p in plan.props}


def codes(plan) -> list[str]:
    return [i.code for i in plan.items]


# ---- dispatcher_servlets ----------------------------------------------------------------------------------


def test_dispatcher_servlets_default_and_explicit_locations(rules):
    m = model(servlet("action", "*.mvc") + servlet("json", "*.json", "/WEB-INF/config/json.xml, /WEB-INF/extra.xml")
              + servlet("cp", "/cp/*", "classpath:cp-servlet.xml"))
    assert dispatcher_servlets(m, rules) == [
        ("action", "WEB-INF/action-servlet.xml"), ("json", "WEB-INF/config/json.xml"), ("json", "WEB-INF/extra.xml"),
        ("cp", "classpath:cp-servlet.xml")]


def test_dispatcher_servlets_refuses_paths_outside_the_root_and_config_classes(rules):
    m = model(servlet("up", "/up/*", "/../../etc/passwd.xml") + servlet("other", "/x/*", cls="com.example.shop.X")
              + "<servlet><servlet-name>java</servlet-name>"
                "<servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class>"
                "<init-param><param-name>contextClass</param-name><param-value>a.B</param-value></init-param>"
                "</servlet>"
              + servlet("ok", "/ok/*", "WEB-INF/a/../ok.xml"))
    assert dispatcher_servlets(m, rules) == [("ok", "WEB-INF/ok.xml")]


# ---- acceptance -------------------------------------------------------------------------------------------


def test_u1_web_half_mvc_and_json(rules):
    m = model(servlet("action", "*.mvc") + servlet("json", "*.json"))
    plan = plan_web(m, [mvc_file(), json_file()], rules, lookup=no_class, taken_ids=set())
    k = keys(plan)
    assert k["example.web.mvc.url-pattern"] == "*.mvc"
    assert k["example.web.json.url-pattern"] == "*.json"
    assert k["spring.mvc.view.prefix"] == "/WEB-INF/jsp/" and k["spring.mvc.view.suffix"] == ".jsp"
    assert "example.web.mvc.enabled" not in k and "example.web.json.enabled" not in k
    # no web.xml and no dispatcher file stays
    assert plan.removed == [WEB_XML, "src/main/webapp/WEB-INF/action-servlet.xml",
                            "src/main/webapp/WEB-INF/json-servlet.xml"]
    assert plan.carried == [] and plan.registrations is None
    # the framework maps *.mvc itself: no "Spring Boot maps its DispatcherServlet to /" sentence
    assert not any("DispatcherServlet" in i.what for i in plan.items)


def test_u2_only_mvc_switches_json_off(rules):
    m = model(servlet("action", "*.mvc"))
    plan = plan_web(m, [mvc_file()], rules, lookup=no_class, taken_ids=set())
    k = keys(plan)
    assert k["example.web.json.enabled"] == "false"
    assert "example.web.mvc.enabled" not in k
    assert k["example.web.mvc.url-pattern"] == "*.mvc"


def test_no_framework_dispatcher_switches_both_off(rules):
    plan = plan_web(model(""), [], rules, lookup=no_class, taken_ids=set())
    assert keys(plan) == {"example.web.json.enabled": "false", "example.web.mvc.enabled": "false"}
    assert plan.removed == [WEB_XML]


def test_u6_filter_and_listener_in_order(rules):
    body = ("<filter><filter-name>zeta</filter-name><filter-class>com.example.shop.web.ZetaFilter</filter-class>"
            "<init-param><param-name>mode</param-name><param-value>strict</param-value></init-param></filter>"
            "<filter><filter-name>alpha</filter-name><filter-class>com.example.shop.web.AlphaFilter</filter-class>"
            "</filter>"
            "<filter-mapping><filter-name>zeta</filter-name><url-pattern>/*</url-pattern></filter-mapping>"
            "<filter-mapping><filter-name>alpha</filter-name><url-pattern>*.mvc</url-pattern></filter-mapping>"
            "<listener><listener-class>com.example.shop.web.StartupListener</listener-class></listener>"
            + servlet("action", "*.mvc"))
    seen = []

    def lookup(fqcn):
        seen.append(fqcn)
        return ClassInfo(path=f"src/main/java/{fqcn.replace('.', '/')}.java")

    plan = plan_web(model(body), [mvc_file()], rules, lookup=lookup, taken_ids=set())
    reg = plan.registrations
    assert [f["cls"] for f in reg.filters] == ["com.example.shop.web.ZetaFilter", "com.example.shop.web.AlphaFilter"]
    assert [f["order"] for f in reg.filters] == [1, 2]
    assert [x["cls"] for x in reg.listeners] == ["com.example.shop.web.StartupListener"]
    assert plan.counts["registrations"] == 3
    assert "com.example.shop.web.ZetaFilter" in seen


# ---- framework rows of web.xml ------------------------------------------------------------------------------


def test_framework_filters_become_properties(rules):
    body = ("<filter><filter-name>enc</filter-name><filter-class>com.example.fw.web.ExampleCharacterEncodingFilter"
            "</filter-class><init-param><param-name>encoding</param-name><param-value>UTF-8</param-value>"
            "</init-param><init-param><param-name>forceEncoding</param-name><param-value>true</param-value>"
            "</init-param></filter>"
            "<filter><filter-name>lazy</filter-name><filter-class>com.example.fw.web.ExampleLazyTransactionReleaseFilter"
            "</filter-class></filter>"
            "<filter-mapping><filter-name>enc</filter-name><url-pattern>/*</url-pattern></filter-mapping>"
            "<filter-mapping><filter-name>lazy</filter-name><url-pattern>/*</url-pattern></filter-mapping>")
    plan = plan_web(model(body), [], rules, lookup=no_class, taken_ids=set())
    k = keys(plan)
    assert k["spring.servlet.encoding.charset"] == "UTF-8"
    assert k["spring.servlet.encoding.force"] == "true"
    assert k["example.web.filter.lazy-tx.enabled"] == "true"
    assert plan.registrations is None


def test_framework_servlet_init_params_map_by_letters_and_digits(rules):
    body = ("<servlet><servlet-name>recv</servlet-name><servlet-class>com.example.fw.ExampleHttpReceiverAdapter"
            "</servlet-class>"
            "<init-param><param-name>SC_SUCCESS</param-name><param-value>200</param-value></init-param>"
            "<init-param><param-name>tcLength</param-name><param-value>8</param-value></init-param>"
            "<init-param><param-name>vendorMode</param-name><param-value>x</param-value></init-param>"
            "<init-param><param-name>apiToken</param-name><param-value>s3cr3tvalue</param-value></init-param>"
            "</servlet><servlet-mapping><servlet-name>recv</servlet-name><url-pattern>/receiver</url-pattern>"
            "</servlet-mapping>"
            "<servlet><servlet-name>cc</servlet-name><servlet-class>com.example.fw.ExampleCacheClearServlet"
            "</servlet-class><init-param><param-name>success-code</param-name><param-value>OK</param-value>"
            "</init-param></servlet><servlet-mapping><servlet-name>cc</servlet-name><url-pattern>/cc.do"
            "</url-pattern></servlet-mapping>")
    plan = plan_web(model(body), [], rules, lookup=no_class, taken_ids=set())
    k = keys(plan)
    assert k["example.web.http-receiver.enabled"] == "true"
    assert k["example.web.http-receiver.url-pattern"] == "/receiver"
    assert k["example.web.http-receiver.sc-success"] == "200"
    assert k["example.web.http-receiver.tc-length"] == "8"
    assert k["example.web.cache-clear.enabled"] == "true"
    assert k["example.web.cache-clear.success-code"] == "OK"
    left = sorted(i.what for i in plan.items if i.code == "WEB_INIT_PARAM")
    # apiToken is listed under no-key only by reason: a secret-looking name is not written into an item
    assert left == ["no-key: recv.vendorMode"]
    assert plan.registrations is None
    # a secret's value is written nowhere
    assert "s3cr3tvalue" not in repr(plan)


def test_context_loader_listener_gives_context_locations(rules):
    body = ("<context-param><param-name>contextConfigLocation</param-name>"
            "<param-value>classpath:applicationContext.xml\n /WEB-INF/dao.xml</param-value></context-param>"
            "<listener><listener-class>org.springframework.web.context.ContextLoaderListener</listener-class>"
            "</listener>")
    plan = plan_web(model(body), [], rules, lookup=no_class, taken_ids=set())
    assert plan.context_locations == ["classpath:applicationContext.xml", "/WEB-INF/dao.xml"]
    assert plan.registrations is None


def test_session_timeout_and_followups(rules):
    body = ("<session-config><session-timeout>20</session-timeout></session-config>"
            "<welcome-file-list><welcome-file>index.jsp</welcome-file></welcome-file-list>"
            "<security-constraint><web-resource-collection><url-pattern>/a</url-pattern>"
            "</web-resource-collection></security-constraint>")
    plan = plan_web(model(body), [], rules, lookup=no_class, taken_ids=set())
    assert keys(plan)["server.servlet.session.timeout"] == "20m"
    follow = [i.what for i in plan.items if i.code == "WEB_FOLLOWUP"]
    assert "welcome-file: index.jsp" in follow
    assert "security-constraint" in follow
    # the timeout was carried: no item names it
    assert not any("session" in w for w in follow)


def test_secret_looking_value_is_not_written(rules):
    body = ("<filter><filter-name>enc</filter-name><filter-class>com.example.fw.ExampleCharacterEncodingFilter"
            "</filter-class><init-param><param-name>encoding</param-name>"
            "<param-value>jdbc:x://u:pw@host</param-value></init-param></filter>"
            "<filter-mapping><filter-name>enc</filter-name><url-pattern>/*</url-pattern></filter-mapping>")
    plan = plan_web(model(body), [], rules, lookup=no_class, taken_ids=set())
    assert "spring.servlet.encoding.charset" not in keys(plan)
    assert "pw@host" not in repr(plan)
    assert "WEB_INIT_PARAM" in codes(plan)


@pytest.mark.parametrize("name,value,ok", [
    ("url-pattern", "*.mvc", True), ("encoding", "UTF-8", True), ("x", "${app.value:1}", True),
    ("password", "${db.pw}", False), ("x", "a\nb=c", False), ("x", "user:pass@host", False),
    ("secretKey", "abc", False), ("x", "y" * 5000, False)])
def test_safe_value(name, value, ok):
    assert safe_value(name, value) is ok


# ---- carried dispatcher files ------------------------------------------------------------------------------


def test_u5_web_side_carried_file_is_imported_and_listed(rules):
    rest = b'<beans><bean id="authInterceptor" class="com.example.shop.web.Auth"/></beans>'
    m = model(servlet("action", "*.mvc"))
    plan = plan_web(m, [mvc_file(rest=rest, rest_ids=["authInterceptor", "orderController"])], rules,
                    lookup=no_class, taken_ids={"dataSource"})
    assert plan.carried == [("src/main/resources/action-servlet.xml", rest)]
    item = next(i for i in plan.items if i.code == "DISPATCHER_CARRIED")
    assert "authInterceptor" in item.what and "orderController" in item.what
    assert "src/main/webapp/WEB-INF/action-servlet.xml" in plan.removed
    assert plan.counts["dispatcher_carried"] == 1


def test_clashing_ids_are_not_carried_and_the_file_stays(rules):
    rest = b'<beans><bean id="dataSource" class="x.Y"/></beans>'
    other = DispatcherFile(servlet="admin", path="src/main/webapp/WEB-INF/admin-servlet.xml", data=rest,
                           shape="other", rest=rest, rest_ids=["dataSource"])
    plan = plan_web(model(servlet("admin", "/admin/*")), [other], rules, lookup=no_class, taken_ids={"dataSource"})
    assert plan.carried == []
    assert "DISPATCHER_NOT_CARRIED" in codes(plan)
    assert other.path not in plan.removed
    assert ("DISPATCHER_NOT_CARRIED", other.path, "id-clash: dataSource") in \
        [(i.code, i.file, i.what) for i in plan.items]
    # the only dispatcher on one path prefix keeps its addresses
    assert keys(plan)["spring.mvc.servlet.path"] == "/admin"


def test_two_carried_files_clash_with_each_other(rules):
    a = DispatcherFile(servlet="a", path="w/a.xml", shape="other", rest=b"<beans>a</beans>", rest_ids=["x"])
    b = DispatcherFile(servlet="b", path="w/b.xml", shape="other", rest=b"<beans>b</beans>", rest_ids=["x"])
    plan = plan_web(model(servlet("a", "/a/*") + servlet("b", "/b/*")), [b, a], rules, lookup=no_class,
                    taken_ids=set())
    assert [c[0] for c in plan.carried] == ["src/main/resources/a-servlet.xml"]
    assert "DISPATCHER_NOT_CARRIED" in codes(plan)


def test_second_dispatcher_of_a_taken_shape_is_carried_whole(rules):
    second = mvc_file("admin", "src/main/webapp/WEB-INF/admin-servlet.xml")
    second.data = b"<beans><bean id='m2' class='org.apache.commons.dbcp.BasicDataSource'/></beans>"
    second.whole = b"<beans><bean id='m2' class='org.apache.commons.dbcp2.BasicDataSource'/></beans>"
    second.whole_ids = ["m2", "adminController"]
    second.rest, second.rest_ids = b"", []
    second.props = [Prop("example.web.mvc.url-pattern", "*.adm")]
    plan = plan_web(model(servlet("action", "*.mvc") + servlet("admin", "*.adm")), [mvc_file(), second], rules,
                    lookup=no_class, taken_ids=set())
    assert keys(plan)["example.web.mvc.url-pattern"] == "*.mvc"
    assert plan.carried == [("src/main/resources/admin-servlet.xml", second.whole)]
    assert "WEB_FOLLOWUP" in codes(plan)
    carried = next(i for i in plan.items if i.code == "DISPATCHER_CARRIED")
    assert "adminController" in carried.what


def test_second_dispatcher_of_a_taken_shape_is_clash_checked_with_whole_ids(rules):
    second = mvc_file("admin", "src/main/webapp/WEB-INF/admin-servlet.xml")
    second.whole, second.whole_ids = b"<beans>w</beans>", ["urlMapping"]
    plan = plan_web(model(servlet("action", "*.mvc") + servlet("admin", "*.adm")), [mvc_file(), second], rules,
                    lookup=no_class, taken_ids={"urlMapping"})
    assert plan.carried == []
    assert "DISPATCHER_NOT_CARRIED" in codes(plan)
    assert second.path not in plan.removed


def test_missing_and_unreadable_files_stay(rules):
    missing = DispatcherFile(servlet="action", path="w/action-servlet.xml", shape="missing")
    bad = DispatcherFile(servlet="json", path="w/json-servlet.xml", shape="unreadable", problem="not well-formed")
    plan = plan_web(model(servlet("action", "*.mvc") + servlet("json", "*.json")), [missing, bad], rules,
                    lookup=no_class, taken_ids=set())
    assert plan.removed == [WEB_XML]
    assert {"UNREADABLE", "WEB_FOLLOWUP"} <= set(codes(plan))
    assert keys(plan)["example.web.mvc.enabled"] == "false"


def test_hostile_servlet_name_gives_a_safe_file_name(rules):
    d = DispatcherFile(servlet="../../x y", path="w/x.xml", shape="other", rest=b"<beans/>", rest_ids=["q"])
    plan = plan_web(model(""), [d], rules, lookup=no_class, taken_ids=set())
    assert plan.carried[0][0] == "src/main/resources/_.._x_y-servlet.xml"


def test_same_input_same_plan(rules):
    m = model(servlet("action", "*.mvc") + "<listener><listener-class>a.B</listener-class></listener>")
    p1 = plan_web(m, [mvc_file()], rules, lookup=no_class, taken_ids={"b", "a"})
    p2 = plan_web(m, [mvc_file()], rules, lookup=no_class, taken_ids={"a", "b"})
    assert repr(p1) == repr(p2)


def test_broken_model_does_not_raise(rules):
    m = parse_web_xml("<web-app><servlet>", WEB_XML)
    plan = plan_web(m, [], rules, lookup=no_class, taken_ids=set())
    assert plan.removed == [WEB_XML]


def test_large_web_xml_is_planned_quickly(rules):
    body = "".join(f"<filter><filter-name>f{i}</filter-name><filter-class>com.example.shop.F{i}</filter-class>"
                   f"</filter><filter-mapping><filter-name>f{i}</filter-name><url-pattern>/{i}/*</url-pattern>"
                   "</filter-mapping>" for i in range(2000))
    m = model(body)
    t = time.monotonic()
    plan = plan_web(m, [], rules, lookup=no_class, taken_ids=set())
    assert time.monotonic() - t < 2.0
    assert len(plan.registrations.filters) == 2000


# ---- nothing web.xml declares disappears; secrets; prefix mappings; item format ---------------------------


def run_web(rules, body: str, dispatchers=(), *, taken=(), lookup=no_class, raw: bytes | None = None):
    text = web_xml(body)
    return plan_web(parse_web_xml(text, WEB_XML), list(dispatchers), rules, lookup=lookup, taken_ids=set(taken),
                    data=raw if raw is not None else text.encode("utf-8"))


def whats(plan, code=None) -> list[str]:
    return [i.what for i in plan.items if code is None or i.code == code]


def reason_of(what: str) -> str:
    return what.split(":", 1)[0]


RICH = """  <display-name>shop</display-name>
  <context-param><param-name>appMode</param-name><param-value>prod</param-value></context-param>
  <context-param><param-name>spring.profiles.active</param-name><param-value>dev</param-value></context-param>
  <context-param><param-name>shop.region</param-name><param-value>north</param-value></context-param>
  <session-config><session-timeout>45</session-timeout>
    <cookie-config><http-only>true</http-only><secure>true</secure><name>SHOPSID</name><max-age>600</max-age>
    <comment>x</comment></cookie-config>
    <tracking-mode>COOKIE</tracking-mode><tracking-mode>URL</tracking-mode></session-config>
  <welcome-file-list><welcome-file>index.jsp</welcome-file></welcome-file-list>
  <mime-mapping><extension>foo</extension><mime-type>application/x-foo</mime-type></mime-mapping>
  <error-page><error-code>404</error-code><location>/WEB-INF/jsp/list.jsp</location></error-page>
  <env-entry><env-entry-name>shopName</env-entry-name><env-entry-type>java.lang.String</env-entry-type>
    <env-entry-value>main</env-entry-value></env-entry>
  <distributable/>
"""


def test_rich_web_xml_reaches_properties_or_items(rules):
    plan = run_web(rules, RICH + servlet("action", "*.mvc"), [mvc_file()])
    k = keys(plan)
    assert k["spring.profiles.active"] == "dev"
    assert k["server.servlet.context-parameters.[appMode]"] == "prod"
    assert k["server.servlet.context-parameters.[shop.region]"] == "north"
    assert k["server.servlet.application-display-name"] == "shop"
    assert k["server.servlet.session.timeout"] == "45m"
    assert k["server.servlet.session.cookie.name"] == "SHOPSID"
    assert k["server.servlet.session.cookie.http-only"] == "true"
    assert k["server.servlet.session.cookie.secure"] == "true"
    assert k["server.servlet.session.cookie.max-age"] == "600s"
    assert k["server.servlet.session.tracking-modes"] == "cookie,url"
    w = whats(plan)
    for expected in ("welcome-file: index.jsp", "mime-mapping: foo", "env-entry: shopName", "distributable",
                     "session-config: cookie-config.comment"):
        assert expected in w, w
    assert plan.registrations is not None and len(plan.registrations.error_pages) == 1
    assert not any("session-timeout" in x for x in w)


def test_context_params_become_keys_and_env_entries_items(rules):
    body = ("<context-param><param-name>spring.profiles.active</param-name><param-value>prod</param-value>"
            "</context-param><context-param><param-name>appMode</param-name><param-value>batch-off</param-value>"
            "</context-param><env-entry><env-entry-name>shopName</env-entry-name>"
            "<env-entry-type>java.lang.String</env-entry-type><env-entry-value>main</env-entry-value></env-entry>")
    plan = run_web(rules, body + servlet("action", "*.mvc"), [mvc_file()])
    assert keys(plan)["spring.profiles.active"] == "prod"
    assert keys(plan)["server.servlet.context-parameters.[appMode]"] == "batch-off"
    assert "env-entry: shopName" in whats(plan)


def test_dispatcher_init_params(rules):
    params = ("<init-param><param-name>throwExceptionIfNoHandlerFound</param-name><param-value>true</param-value>"
              "</init-param><init-param><param-name>dispatchOptionsRequest</param-name><param-value>true"
              "</param-value></init-param>")
    body = servlet("action", "*.mvc").replace("<load-on-startup>", params + "<load-on-startup>", 1)
    plan = run_web(rules, body, [mvc_file()])
    assert keys(plan)["spring.mvc.dispatch-options-request"] == "true"
    assert "dispatcher-init-param: action.throwExceptionIfNoHandlerFound" in whats(plan, "WEB_INIT_PARAM")


def test_dispatcher_namespace_names_the_default_file(rules):
    body = servlet("action", "*.mvc").replace(
        "<load-on-startup>", "<init-param><param-name>namespace</param-name><param-value>web-ctx</param-value>"
        "</init-param><load-on-startup>", 1)
    assert dispatcher_servlets(model(body), rules) == [("action", "WEB-INF/web-ctx.xml")]


def test_single_prefix_dispatcher_keeps_its_addresses(rules):
    plan = run_web(rules, servlet("action", "/app/*"), [mvc_file()])
    assert keys(plan)["spring.mvc.servlet.path"] == "/app"
    assert not any(reason_of(w).startswith("dispatcher-") for w in whats(plan))


def test_prefix_with_a_second_dispatcher_is_an_item(rules):
    plan = run_web(rules, servlet("action", "/app/*") + servlet("json", "*.json"), [mvc_file(), json_file()])
    assert "spring.mvc.servlet.path" not in keys(plan)
    assert "dispatcher-prefix: action, /app/*" in whats(plan)
    # the recognised json shape on an extension needs nothing
    assert not any("json" in w for w in whats(plan) if w.startswith("dispatcher-"))


def test_other_dispatcher_on_an_extension_or_path_is_an_item(rules):
    other = DispatcherFile(servlet="admin", path="w/admin-servlet.xml", shape="other", rest=b"<beans>a</beans>",
                           rest_ids=["adminController"])
    plan = run_web(rules, servlet("admin", "*.do") + servlet("x", "/exact", "/WEB-INF/x.xml"), [other])
    assert "dispatcher-extension: admin, *.do" in whats(plan)
    assert "dispatcher-path: x, /exact" in whats(plan)


def test_dispatcher_config_class_is_an_item(rules):
    body = ("<servlet><servlet-name>java</servlet-name>"
            "<servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class>"
            "<init-param><param-name>contextClass</param-name><param-value>a.B</param-value></init-param>"
            "</servlet>")
    assert "dispatcher-config-class: java" in whats(run_web(rules, body))


S = "Hunter2Secret"
SECRET_WEB = (
    f'<filter><filter-name>pw</filter-name><filter-class>com.example.shop.web.TagA</filter-class>'
    f'<init-param><param-name>password</param-name><param-value>{S}</param-value></init-param>'
    f'<init-param><param-name>apiKey</param-name><param-value>{S}</param-value></init-param>'
    f'<init-param><param-name>mode</param-name><param-value>x://u:{S}@h</param-value></init-param>'
    f'<init-param><param-name>tag</param-name><param-value>plain</param-value></init-param></filter>'
    '<filter-mapping><filter-name>pw</filter-name><url-pattern>/*</url-pattern></filter-mapping>'
    f'<filter><filter-name>bad</filter-name><filter-class>password={S}</filter-class></filter>'
    '<filter-mapping><filter-name>bad</filter-name><url-pattern>/*</url-pattern></filter-mapping>'
    f'<listener><listener-class>token={S}</listener-class></listener>'
    f'<welcome-file-list><welcome-file>login.jsp?password={S}</welcome-file></welcome-file-list>'
    f'<error-page><error-code>599</error-code><location>/err.jsp?token={S}</location></error-page>'
    f'<error-page><error-code>404</error-code><location>/e.jsp?token={S}</location></error-page>'
    f'<mime-mapping><extension>foo</extension><mime-type>x/{S}</mime-type></mime-mapping>'
    f'<servlet><servlet-name>recv</servlet-name><servlet-class>com.example.fw.ExampleHttpReceiverAdapter'
    f'</servlet-class><init-param><param-name>scSuccess</param-name>'
    f'<param-value>jdbc:oracle:thin:scott/{S}@h:1521:x</param-value></init-param></servlet>'
    f'<servlet-mapping><servlet-name>recv</servlet-name><url-pattern>/recv/{S}/*</url-pattern></servlet-mapping>'
    f'<servlet><servlet-name>plain</servlet-name><servlet-class>com.example.shop.web.Echo</servlet-class>'
    f'<init-param><param-name>secret</param-name><param-value>{S}</param-value></init-param></servlet>'
    '<servlet-mapping><servlet-name>plain</servlet-name><url-pattern>/plain</url-pattern></servlet-mapping>'
    f'<context-param><param-name>contextConfigLocation</param-name>'
    f'<param-value>classpath:applicationContext.xml http://u:{S}@h/x.xml</param-value></context-param>'
    f'<context-param><param-name>dbPassword</param-name><param-value>{S}</param-value></context-param>'
    f'<context-param><param-name>shop.url</param-name><param-value>http://u:{S}@h/</param-value></context-param>'
    f'<env-entry><env-entry-name>{S}</env-entry-name><env-entry-value>{S}</env-entry-value></env-entry>'
    f'<session-config><cookie-config><name>{S}</name></cookie-config></session-config>'
    '<listener><listener-class>org.springframework.web.context.ContextLoaderListener</listener-class></listener>'
)


def test_secrets_reach_no_property_item_or_generated_java(rules):
    from sbmig.fwupgrade.skeleton import merge_properties, registrations_source
    plan = run_web(rules, SECRET_WEB + servlet("action", "*.mvc"), [mvc_file()])
    java = registrations_source("com.example.shop.boot", plan)
    props = merge_properties(None, plan.props)
    assert java and S not in java
    assert S.encode() not in props
    assert S not in repr(plan.items) and S not in repr(plan.context_locations) and S not in repr(plan.counts)
    assert plan.context_locations == ["classpath:applicationContext.xml"]
    # the withheld init-params are read from the Environment; the plain one stays a literal
    assert 'env.getRequiredProperty("web.init.pwFilter.password")' in java
    assert 'env.getRequiredProperty("web.init.pwFilter.apiKey")' in java
    assert 'env.getRequiredProperty("web.init.pwFilter.mode")' in java
    assert 'env.getRequiredProperty("web.init.plainServlet.secret")' in java
    assert 'bean.addInitParameter("tag", "plain");' in java
    assert "import org.springframework.core.env.Environment;" in java
    assert [w for w in whats(plan, "WEB_INIT_PARAM") if w.startswith("secret-from-property")] == [
        "secret-from-property: plainServlet, secret, web.init.plainServlet.secret",
        "secret-from-property: pwFilter, password, web.init.pwFilter.password",
        "secret-from-property: pwFilter, apiKey, web.init.pwFilter.apiKey",
        "secret-from-property: pwFilter, mode, web.init.pwFilter.mode"]
    assert "error-page-location: 404" in whats(plan)


def test_items_use_reason_codes_only(rules):
    from sbmig.fwupgrade.webplan import WEB_REASONS
    plan = run_web(rules, RICH + SECRET_WEB + servlet("action", "/app/*") + servlet("json", "*.json")
                   + "<security-role><role-name>admin</role-name></security-role>",
                   [mvc_file(), json_file(), DispatcherFile(servlet="json", path="w/x.xml", shape="missing")],
                   taken={"q"})
    for i in plan.items:
        if i.code in ("WEB_FOLLOWUP", "WEB_INIT_PARAM", "DISPATCHER_NOT_CARRIED"):
            assert reason_of(i.what) in WEB_REASONS, i
            assert " " not in i.what.split(": ", 1)[-1].replace(", ", ","), i


# every top-level element of the servlet 6.0 schema (plus taglib of 2.3)
ALL_ELEMENTS = """
  <module-name>shop</module-name><description>d</description><display-name>Shop</display-name>
  <icon><small-icon>a.png</small-icon></icon><distributable/>
  <context-param><param-name>appMode</param-name><param-value>prod</param-value></context-param>
  <filter><filter-name>f</filter-name><filter-class>com.example.shop.F</filter-class></filter>
  <filter-mapping><filter-name>f</filter-name><url-pattern>/*</url-pattern></filter-mapping>
  <listener><listener-class>com.example.shop.L</listener-class></listener>
  <servlet><servlet-name>s</servlet-name><servlet-class>com.example.shop.S</servlet-class></servlet>
  <servlet-mapping><servlet-name>s</servlet-name><url-pattern>/s</url-pattern></servlet-mapping>
  <session-config><session-timeout>5</session-timeout></session-config>
  <mime-mapping><extension>foo</extension><mime-type>x/y</mime-type></mime-mapping>
  <welcome-file-list><welcome-file>index.jsp</welcome-file></welcome-file-list>
  <error-page><error-code>500</error-code><location>/e.jsp</location></error-page>
  <jsp-config><jsp-property-group><url-pattern>*.jsp</url-pattern></jsp-property-group></jsp-config>
  <taglib><taglib-uri>t</taglib-uri><taglib-location>/t.tld</taglib-location></taglib>
  <security-constraint><web-resource-collection><url-pattern>/a</url-pattern></web-resource-collection>
  </security-constraint>
  <login-config><auth-method>BASIC</auth-method></login-config>
  <security-role><role-name>admin</role-name></security-role>
  <deny-uncovered-http-methods/>
  <env-entry><env-entry-name>shopName</env-entry-name><env-entry-value>x</env-entry-value></env-entry>
  <ejb-ref><ejb-ref-name>ejb/a</ejb-ref-name></ejb-ref>
  <ejb-local-ref><ejb-ref-name>ejb/b</ejb-ref-name></ejb-local-ref>
  <service-ref><service-ref-name>svc/a</service-ref-name></service-ref>
  <resource-ref><res-ref-name>jdbc/main</res-ref-name></resource-ref>
  <resource-env-ref><resource-env-ref-name>jms/q</resource-env-ref-name></resource-env-ref>
  <message-destination-ref><message-destination-ref-name>md/a</message-destination-ref-name>
  </message-destination-ref>
  <persistence-context-ref><persistence-context-ref-name>pc/a</persistence-context-ref-name>
  </persistence-context-ref>
  <persistence-unit-ref><persistence-unit-ref-name>pu/a</persistence-unit-ref-name></persistence-unit-ref>
  <post-construct><lifecycle-callback-method>init</lifecycle-callback-method></post-construct>
  <pre-destroy><lifecycle-callback-method>stop</lifecycle-callback-method></pre-destroy>
  <data-source><name>java:app/ds</name><class-name>x.Y</class-name></data-source>
  <jms-connection-factory><name>java:app/cf</name></jms-connection-factory>
  <jms-destination><name>java:app/q</name></jms-destination>
  <mail-session><name>java:app/mail</name></mail-session>
  <connection-factory><name>java:app/c</name></connection-factory>
  <administered-object><name>java:app/o</name></administered-object>
  <message-destination><message-destination-name>md</message-destination-name></message-destination>
  <locale-encoding-mapping-list><locale-encoding-mapping><locale>ko</locale><encoding>EUC-KR</encoding>
  </locale-encoding-mapping></locale-encoding-mapping-list>
  <absolute-ordering><name>a</name></absolute-ordering>
  <default-context-path>/shop</default-context-path>
  <request-character-encoding>UTF-8</request-character-encoding>
  <response-character-encoding>UTF-8</response-character-encoding>
  <unknownThing>z</unknownThing>
"""


def test_every_top_level_element_has_a_destination(rules):
    from lxml import etree

    from sbmig.fwupgrade.webplan import ELEMENT_HANDLING
    body = ALL_ELEMENTS + servlet("action", "*.mvc")
    plan = run_web(rules, body, [mvc_file()],
                   lookup=lambda f: ClassInfo(path=f) if f.startswith("com.example.shop.") else None)
    root = etree.fromstring(web_xml(body).encode())
    kinds = [etree.QName(el).localname for el in root if isinstance(el.tag, str)]
    reasons = [reason_of(w) for w in whats(plan)]
    reg = plan.registrations
    k = keys(plan)
    where = {}
    for kind in dict.fromkeys(kinds):
        dest = ELEMENT_HANDLING.get(kind, "item")
        if kind == "unknownThing":
            assert "unknown-element" in reasons
            where[kind] = "item unknown-element"
        elif dest == "item":
            expected = {"welcome-file-list": "welcome-file"}.get(kind, kind)
            assert expected in reasons, (kind, reasons)
            where[kind] = f"item {expected}"
        elif dest == "registration":
            assert reg is not None
            found = {"filter": reg.filters, "filter-mapping": reg.filters, "listener": reg.listeners,
                     "error-page": reg.error_pages}.get(kind)
            # the DispatcherServlet is Boot's own; the project servlet is registered
            assert found if found is not None else reg.servlets, kind
            where[kind] = "registration"
        elif dest == "property":
            key = {"context-param": "server.servlet.context-parameters.[appMode]",
                   "session-config": "server.servlet.session.timeout",
                   "display-name": "server.servlet.application-display-name",
                   "default-context-path": "server.servlet.context-path"}[kind]
            assert key in k, kind
            where[kind] = f"property {key}"
        else:
            assert dest == "ignored" and kind in ("description", "icon")
            where[kind] = "ignored (no effect at run time)"
    assert set(where) == set(dict.fromkeys(kinds))
    assert "not-scanned" not in reasons


def test_without_raw_bytes_the_gap_is_named(rules):
    plan = plan_web(model(RICH), [], rules, lookup=no_class, taken_ids=set())
    assert "not-scanned" in whats(plan)


def test_raw_pass_refuses_entities_and_large_files(rules):
    evil = (b'<?xml version="1.0"?><!DOCTYPE web-app [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
            b'<web-app><env-entry><env-entry-name>&x;</env-entry-name></env-entry></web-app>')
    plan = plan_web(model(""), [], rules, lookup=no_class, taken_ids=set(), data=evil)
    assert "root:" not in repr(plan.items)
    big = b"<web-app>" + b"<x/>" * (1100 * 1024) + b"</web-app>"
    t = time.monotonic()
    plan = plan_web(model(""), [], rules, lookup=no_class, taken_ids=set(), data=big)
    assert time.monotonic() - t < 2.0
    assert "too-large" in whats(plan)
    deep = b"<web-app>" + b"<a>" * 100000 + b"</a>" * 100000 + b"</web-app>"
    plan = plan_web(model(""), [], rules, lookup=no_class, taken_ids=set(), data=deep)
    assert any(w.startswith(("unknown-element", "unparsed")) for w in whats(plan))


# ---- DISPATCHER_CARRIED: order-set and near-miss codes ----------------------------------------------------

NEAR_MVC = ('<beans xmlns="http://www.springframework.org/schema/beans">\n'
            '  <bean id="urlMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
            '    <property name="mappings"><props><prop key="/*.mvc">simpleController</prop></props></property>\n'
            '  </bean>\n'
            '  <bean id="simpleController" class="com.example.fw.mvc.ExampleSimpleController"/>\n'
            '  <bean id="viewResolver" class="org.springframework.web.servlet.view.InternalResourceViewResolver">\n'
            '    <property name="prefix" value="/WEB-INF/jsp/"/><property name="suffix" value=".jsp"/>\n'
            '    <property name="viewClass" value="com.example.shop.web.ShopView"/>\n  </bean>\n</beans>\n')


def test_carried_item_names_ids_order_set_and_near_miss(rules):
    from sbmig.fwupgrade.dispatcher import DISPATCHER_CARRIED_REASONS, DISPATCHER_REASONS, read_dispatcher
    from sbmig.fwupgrade.webplan import ITEM_SEPARATOR
    d = read_dispatcher(NEAR_MVC.encode(), "src/main/webapp/WEB-INF/action-servlet.xml", "action", rules,
                        patterns=["*.mvc"])
    assert d.shape == "other" and d.problem == "view-class"
    plan = run_web(rules, servlet("action", "*.mvc"), [d])
    [item] = [i for i in plan.items if i.code == "DISPATCHER_CARRIED"]
    # the carried view resolver now serves every address of the one Boot dispatcher
    assert item.what == ("urlMapping, simpleController, viewResolver; order-set: urlMapping; "
                         "application-wide: viewResolver; view-class: viewResolver")
    parts = item.what.split(ITEM_SEPARATOR)
    assert [p.split(":", 1)[0] for p in parts[1:3]] == ["order-set", "application-wide"]
    assert all(p.split(":", 1)[0] in DISPATCHER_CARRIED_REASONS for p in parts[1:3])
    assert parts[3].split(":", 1)[0] in DISPATCHER_REASONS
    assert plan.counts["mapping_orders"] == 1
    assert b'name="order"' in plan.carried[0][1]


def test_second_shape_counts_orders_of_the_whole_file(rules):
    from sbmig.fwupgrade.dispatcher import read_dispatcher
    plain = NEAR_MVC.replace('    <property name="viewClass" value="com.example.shop.web.ShopView"/>\n', "")
    first = read_dispatcher(plain.encode(), "w/action-servlet.xml", "action", rules, patterns=["*.mvc"])
    adm = plain.replace("/*.mvc", "/*.adm")
    second = read_dispatcher(adm.encode(), "w/admin-servlet.xml", "admin", rules, patterns=["*.adm"])
    assert first.shape == second.shape == "mvc"
    plan = run_web(rules, servlet("action", "*.mvc") + servlet("admin", "*.adm"), [first, second])
    [item] = [i for i in plan.items if i.code == "DISPATCHER_CARRIED"]
    assert item.file == "src/main/resources/admin-servlet.xml"
    assert "order-set: urlMapping" in item.what and plan.counts["mapping_orders"] == 1


def test_mapping_beyond_its_addresses_gets_no_order(rules):
    """A key outside the dispatcher's own extension would answer other addresses with an order: order-not-set."""
    from sbmig.fwupgrade.dispatcher import read_dispatcher
    plain = NEAR_MVC.replace('    <property name="viewClass" value="com.example.shop.web.ShopView"/>\n', "")
    first = read_dispatcher(plain.encode(), "w/action-servlet.xml", "action", rules, patterns=["*.mvc"])
    second = read_dispatcher(plain.encode(), "w/admin-servlet.xml", "admin", rules, patterns=["*.adm"])
    plan = run_web(rules, servlet("action", "*.mvc") + servlet("admin", "*.adm"), [first, second])
    [item] = [i for i in plan.items if i.code == "DISPATCHER_CARRIED"]
    assert "order-not-set: urlMapping" in item.what and plan.counts["mapping_orders"] == 0


def test_no_order_needed_counts_zero(rules):
    assert run_web(rules, servlet("action", "*.mvc"), [mvc_file()]).counts["mapping_orders"] == 0


# ---- secret names, context-param keys, default servlet, reason groups ------------------------------------

SECRET_NAMES = ["password", "db-password", "secret", "token", "apikey", "api_key", "api-key", "x-api-key",
                 "access-key", "accessKey", "private-key", "passphrase", "pass", "pw", "jdbc.pass", "client-secret",
                 "credentials", "encryptKey", "encrypt-key", "aes.key", "signingKey", "hmac-key", "license-key",
                 "mail.smtp.pass"]
OTHER_SPELLINGS = ["API_KEY", "Api.Key", "X_API_KEY", "accessKeyId", "PRIVATE.KEY", "PW", "p_w", "Pw",
                   "signing_key", "HmacKey", "encrypt.key", "authHeader", "ClientCert", "salt_value", "user-pin"]


@pytest.mark.parametrize("name", SECRET_NAMES + OTHER_SPELLINGS)
def test_secret_names_are_withheld_in_any_spelling(rules, name):
    from sbmig.fwupgrade.skeleton import merge_properties, registrations_source
    value = "AKx9f2LmQ7"
    body = (f"<context-param><param-name>{name}</param-name><param-value>{value}</param-value></context-param>"
            f"<servlet><servlet-name>echo</servlet-name><servlet-class>com.example.shop.Echo</servlet-class>"
            f"<init-param><param-name>{name}</param-name><param-value>{value}</param-value></init-param></servlet>"
            "<servlet-mapping><servlet-name>echo</servlet-name><url-pattern>/echo</url-pattern></servlet-mapping>"
            f"<session-config><cookie-config><name>{value}</name></cookie-config></session-config>"
            + servlet("action", "*.mvc").replace("<load-on-startup>", f"<init-param><param-name>{name}</param-name>"
                                                 f"<param-value>{value}</param-value></init-param><load-on-startup>", 1))
    plan = run_web(rules, body, [mvc_file()])
    java = registrations_source("com.example.shop.boot", plan)
    assert value not in java, name
    # the cookie name is a plain value and stays; nothing else may carry the token
    written = merge_properties(None, [p for p in plan.props if "cookie" not in p.key])
    assert value.encode() not in written, name
    assert value not in repr(plan.items)
    assert "env.getRequiredProperty(" in java


@pytest.mark.parametrize("name", ["appMode", "region", "url-pattern", "encoding", "mode"])
def test_plain_names_pass_the_wall(name):
    assert safe_value(name, "plain")


def test_secret_words_come_from_the_rules(rules):
    from sbmig.fwupgrade.webplan import secret_name
    r = load_rules("Example", {"web": {"secret_words": ["zebra"]}})
    body = ("<context-param><param-name>myZebraValue</param-name><param-value>x</param-value></context-param>"
            + servlet("action", "*.mvc"))
    plan = run_web(r, body, [mvc_file()])
    assert not any("Zebra" in p.key for p in plan.props)
    # outside plan_web the shipped words apply
    assert not secret_name("myZebraValue") and secret_name("api-key")


def test_context_params_differing_by_case_or_underscore_stay_apart(rules):
    body = ("<context-param><param-name>my_param</param-name><param-value>a</param-value></context-param>"
            "<context-param><param-name>myParam</param-name><param-value>b</param-value></context-param>"
            "<context-param><param-name>app.mode</param-name><param-value>c</param-value></context-param>")
    k = keys(run_web(rules, body))
    assert k["server.servlet.context-parameters.[my_param]"] == "a"
    assert k["server.servlet.context-parameters.[myParam]"] == "b"
    assert k["server.servlet.context-parameters.[app.mode]"] == "c"


def test_prefix_dispatcher_registers_the_default_servlet(rules):
    k = keys(run_web(rules, servlet("action", "/app/*"), [mvc_file()]))
    assert k["spring.mvc.servlet.path"] == "/app"
    assert k["server.servlet.register-default-servlet"] == "true"
    assert "server.servlet.register-default-servlet" not in keys(run_web(rules, servlet("action", "*.mvc"),
                                                                         [mvc_file()]))


def test_default_servlet_handler_in_a_dispatcher_file_registers_the_default_servlet(rules):
    data = (b'<beans xmlns="http://www.springframework.org/schema/beans" '
            b'xmlns:mvc="http://www.springframework.org/schema/mvc"><mvc:default-servlet-handler/>'
            b'<bean id="x" class="a.B"/></beans>')
    d = DispatcherFile(servlet="admin", path="w/admin-servlet.xml", shape="other", data=data,
                       rest=b"<beans><bean id='x' class='a.B'/></beans>", rest_ids=["x"])
    assert keys(run_web(rules, servlet("admin", "*.do"), [d]))["server.servlet.register-default-servlet"] == "true"


def test_unsafe_error_pages_at_the_size_cap_are_linear(rules):
    n = 40000
    body = "".join(f"<error-page><error-code>404</error-code><location>/e{i}@x.jsp</location></error-page>"
                   for i in range(n))
    text = web_xml(servlet("action", "*.mvc") + body)
    assert len(text) > 3_000_000
    m = parse_web_xml(text, WEB_XML)
    t = time.monotonic()
    plan = plan_web(m, [mvc_file()], rules, lookup=no_class, taken_ids=set(), data=text.encode())
    assert time.monotonic() - t < 2.0
    assert plan.registrations is None and "error-page-location" in [reason_of(w) for w in whats(plan)]


def test_reason_classification_is_complete():
    from sbmig.fwupgrade.webplan import CHECK_REASONS, NOT_CONVERTED_REASONS, WEB_REASONS
    assert set(NOT_CONVERTED_REASONS) | set(CHECK_REASONS) == set(WEB_REASONS)
    assert not set(NOT_CONVERTED_REASONS) & set(CHECK_REASONS)
    for code in ("dispatcher-multipart", "session-config", "dispatcher-config-class", "dispatcher-file-missing",
                 "not-scanned", "parse-warning", "boot-setting-needed"):
        assert code in NOT_CONVERTED_REASONS


def test_shape_switch_offs(rules):
    from sbmig.fwupgrade.webplan import shape_switch_offs
    assert [(p.key, p.value) for p in shape_switch_offs(rules, set())] == [
        ("example.web.mvc.enabled", "false"), ("example.web.json.enabled", "false")]
    assert [p.key for p in shape_switch_offs(rules, {"mvc"})] == ["example.web.json.enabled"]
    assert shape_switch_offs(rules, {"mvc", "json"}) == []


MVC_ELEMENTS = ('<beans xmlns="http://www.springframework.org/schema/beans" '
                'xmlns:mvc="http://www.springframework.org/schema/mvc">\n'
                '  <mvc:annotation-driven/>\n  <mvc:default-servlet-handler/>\n'
                '  <mvc:interceptors><bean class="com.example.shop.web.Auth"/></mvc:interceptors>\n'
                '  <bean id="urlMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
                '    <property name="mappings"><props><prop key="/a.do">aController</prop></props></property>\n'
                '  </bean>\n  <bean id="aController" class="com.example.shop.web.A"/>\n</beans>\n')


def test_carried_item_has_all_carried_notes_in_order(rules):
    from sbmig.fwupgrade.dispatcher import carried_notes, read_dispatcher
    d = read_dispatcher(MVC_ELEMENTS.encode(), "w/admin-servlet.xml", "admin", rules, patterns=["*.do"])
    notes = carried_notes(d, rules, patterns=["*.do"])
    assert notes["mvc-removed"] and notes["mvc-namespace"] and notes["order-set"]
    plan = run_web(rules, servlet("admin", "*.do"), [d])
    [item] = [i for i in plan.items if i.code == "DISPATCHER_CARRIED"]
    parts = item.what.split("; ")
    # the plain interceptor bean is scoped to the servlet's addresses (/**/*.do)
    # addresses-may-open: the removed annotation-driven lets Spring Boot serve annotated controllers too
    assert [p.split(":", 1)[0] for p in parts[1:]] == ["order-set", "mvc-removed", "mvc-namespace",
                                                      "interceptors-scoped", "addresses-may-open"]
    assert "default-servlet-handler" in parts[2] and "interceptors" in parts[3] and "Auth" in parts[4]
    assert b'path="/**/*.do"' in plan.carried[0][1]
    # the removed default-servlet-handler keeps unmatched requests on the container's default servlet
    assert keys(plan)["server.servlet.register-default-servlet"] == "true"


def test_kept_mvc_namespace_alone_writes_nothing(rules):
    from sbmig.fwupgrade.dispatcher import read_dispatcher
    text = MVC_ELEMENTS.replace("  <mvc:default-servlet-handler/>\n", "")
    d = read_dispatcher(text.encode(), "w/admin-servlet.xml", "admin", rules)
    plan = run_web(rules, servlet("admin", "*.do"), [d])
    [item] = [i for i in plan.items if i.code == "DISPATCHER_CARRIED"]
    assert "mvc-namespace: interceptors" in item.what
    assert "server.servlet.register-default-servlet" not in keys(plan)


def test_boot_patterns(rules):
    from sbmig.fwupgrade.webplan import boot_patterns, servlet_path
    one = model(servlet("app", "/app/*") + "<servlet><servlet-name>e</servlet-name><servlet-class>a.E</servlet-class>"
                "</servlet><servlet-mapping><servlet-name>e</servlet-name><url-pattern>/e</url-pattern>"
                "</servlet-mapping>")
    assert servlet_path(one, rules) == "/app"
    assert boot_patterns(one, rules) == {"app": ["/*"], "e": ["/e"]}
    two = model(servlet("app", "/app/*") + servlet("json", "*.json"))
    assert servlet_path(two, rules) == ""
    assert boot_patterns(two, rules) == {"app": ["/app/*"], "json": ["*.json"]}


def test_single_prefix_dispatcher_interceptors_cover_every_request(rules):
    """With spring.mvc.servlet.path set, every request the Boot DispatcherServlet gets is that dispatcher's:
    the interceptor is mapped to /** (inside the servlet path) and nothing is application-wide."""
    from sbmig.fwupgrade.dispatcher import read_dispatcher
    from sbmig.fwupgrade.webplan import boot_patterns
    m = model(servlet("admin", "/admin/*"))
    pats = boot_patterns(m, rules)["admin"]
    d = read_dispatcher(MVC_ELEMENTS.encode(), "w/admin-servlet.xml", "admin", rules, patterns=pats)
    plan = run_web(rules, servlet("admin", "/admin/*"), [d])
    [item] = [i for i in plan.items if i.code == "DISPATCHER_CARRIED"]
    assert "interceptors-scoped: Auth" in item.what
    assert "application-wide" not in item.what
    assert b'path="/**"' in plan.carried[0][1] and b"/admin/**" not in plan.carried[0][1]
    assert keys(plan)["spring.mvc.servlet.path"] == "/admin"


# ---- carried items, merge facts, filters mapped by servlet name --------------------------------------------


def test_every_names_first_item_has_no_bare_reason(rules):
    """In an item of model.ITEM_NAMES_FIRST a part without a colon is read as names: only the first part may be."""
    from sbmig.fwupgrade.dispatcher import read_dispatcher
    from sbmig.fwupgrade.model import ITEM_NAMES_FIRST
    near = read_dispatcher(NEAR_MVC.encode(), "w/action-servlet.xml", "action", rules, patterns=["*.mvc"])
    elems = read_dispatcher(MVC_ELEMENTS.encode(), "w/admin-servlet.xml", "admin", rules, patterns=["*.do"])
    plans = [run_web(rules, servlet("action", "*.mvc") + servlet("admin", "*.do") + RICH + SECRET_WEB,
                     [near, elems], taken={"q"}),
             run_web(rules, ALL_ELEMENTS + servlet("action", "/app/*"), [near])]
    seen = 0
    for plan in plans:
        for i in plan.items:
            if i.code in ITEM_NAMES_FIRST:
                seen += 1
                for part in i.what.split("; ")[1:]:
                    assert ": " in part, (i.code, i.what)
    assert seen >= 2


FILTER_BY_NAME = (
    "<filter><filter-name>mark</filter-name><filter-class>com.example.shop.web.MarkFilter</filter-class></filter>"
    "<filter-mapping><filter-name>mark</filter-name><servlet-name>action</servlet-name>"
    "<url-pattern>/extra/*</url-pattern><dispatcher>REQUEST</dispatcher><dispatcher>FORWARD</dispatcher>"
    "</filter-mapping>")


def test_filter_on_a_dispatcher_name_gets_its_url_patterns(rules):
    from sbmig.fwupgrade.skeleton import registrations_source
    plan = run_web(rules, FILTER_BY_NAME + servlet("action", "*.mvc") + servlet("json", "*.json"),
                   [mvc_file(), json_file()], lookup=lambda f: ClassInfo(path=f))
    [f] = plan.registrations.filters
    assert f["patterns"] == ['"/extra/*"', '"*.mvc"'] and f["servlet_names"] == []
    assert f["dispatchers"] == ["jakarta.servlet.DispatcherType.REQUEST", "jakarta.servlet.DispatcherType.FORWARD"]
    java = registrations_source("a.boot", plan)
    assert 'bean.addUrlPatterns("/extra/*", "*.mvc");' in java and "addServletNames" not in java
    assert not any(w.startswith("filter-on-replaced-servlet") for w in whats(plan))


def test_filter_on_a_prefix_dispatcher_uses_the_web_xml_pattern(rules):
    body = FILTER_BY_NAME.replace("<url-pattern>/extra/*</url-pattern>", "") + servlet("action", "/app/*")
    plan = run_web(rules, body, [mvc_file()], lookup=lambda f: ClassInfo(path=f))
    assert plan.registrations.filters[0]["patterns"] == ['"/app/*"']


def test_filter_on_a_registered_servlet_keeps_the_name(rules):
    body = (FILTER_BY_NAME.replace("action", "echo")
            + "<servlet><servlet-name>echo</servlet-name><servlet-class>com.example.shop.Echo</servlet-class>"
              "</servlet><servlet-mapping><servlet-name>echo</servlet-name><url-pattern>/echo</url-pattern>"
              "</servlet-mapping>")
    plan = run_web(rules, body, lookup=lambda f: ClassInfo(path=f))
    f = next(x for x in plan.registrations.filters if x["name_lit"] == '"mark"')
    assert f["servlet_names"] == ['"echo"'] and f["patterns"] == ['"/extra/*"']


def test_filter_on_an_unmapped_dispatcher_is_not_registered(rules):
    from sbmig.fwupgrade.webplan import NOT_CONVERTED_REASONS
    body = (FILTER_BY_NAME.replace("<url-pattern>/extra/*</url-pattern>", "")
            + "<servlet><servlet-name>action</servlet-name>"
              "<servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class></servlet>")
    plan = run_web(rules, body, lookup=lambda f: ClassInfo(path=f))
    # registered without a pattern the filter would run for every address
    assert plan.registrations is None or not plan.registrations.filters
    assert "filter-on-replaced-servlet: mark" in whats(plan)
    assert "filter-on-replaced-servlet" in NOT_CONVERTED_REASONS


def test_merge_facts_reach_carried_notes(rules, monkeypatch):
    import sbmig.fwupgrade.dispatcher as disp
    from sbmig.fwupgrade.model import MergeFacts
    seen = {}
    real = disp.carried_notes

    def spy(d, r, *, whole=False, patterns=None, merge=None):
        seen["merge"] = merge
        return real(d, r, whole=whole, patterns=patterns)
    monkeypatch.setattr(disp, "carried_notes", spy)
    sources = {
        "com.example.shop.web.Base": b"package com.example.shop.web;\nimport org.springframework.web.context."
                                     b"ServletConfigAware;\npublic abstract class Base implements ServletConfigAware {}",
        "com.example.shop.web.Child": b"package com.example.shop.web;\npublic class Child extends Base {}",
        "com.example.shop.web.Plain": b"package com.example.shop.web;\npublic class Plain {}",
    }
    rest = b'<beans><bean id="c" class="com.example.shop.web.Child"/></beans>'
    other = DispatcherFile(servlet="admin", path="w/admin-servlet.xml", shape="other", data=rest, rest=rest,
                           rest_ids=["c"])
    given = MergeFacts(root_classes=frozenset({"x.Y"}), root_proxying=("aspectj-autoproxy",))
    text = web_xml(servlet("action", "*.mvc") + servlet("admin", "*.do"))
    plan_web(parse_web_xml(text, WEB_XML), [mvc_file(), other], rules, lookup=no_class, taken_ids=set(),
             data=text.encode(), merge=given, source=sources.get)
    m = seen["merge"]
    assert m.root_classes == given.root_classes and m.root_proxying == given.root_proxying
    assert m.mvc_view == ("/WEB-INF/jsp/", ".jsp")
    assert m.servlet_config_aware("com.example.shop.web.Child") is True
    assert m.servlet_config_aware("com.example.shop.web.Plain") is False
    assert m.servlet_config_aware("com.example.other.Unknown") is False
    assert given.mvc_view is None        # the caller's record is not changed


def test_servlet_config_aware_scan_is_bounded():
    from sbmig.fwupgrade.webplan import servlet_config_aware_from
    data = b"package a;\n" + b"\n" * 2_000_000 + b"class " * 300_000 + b"class X extends X {}"
    aware = servlet_config_aware_from({"a.X": data}.get)
    t = time.monotonic()
    assert aware("a.X") is False
    assert time.monotonic() - t < 2.0



def test_near_miss_without_a_bean_names_the_servlet(rules):
    """no-view-resolver has no bean to name: the part falls back to the servlet name."""
    from sbmig.fwupgrade.dispatcher import read_dispatcher
    text = NEAR_MVC.split('  <bean id="viewResolver"', 1)[0] + "</beans>\n"
    d = read_dispatcher(text.encode(), "w/action-servlet.xml", "action", rules, patterns=["*.mvc"])
    assert d.shape == "other" and d.problem == "no-view-resolver" and not d.problem_ids
    plan = run_web(rules, servlet("action", "*.mvc"), [d])
    [item] = [i for i in plan.items if i.code == "DISPATCHER_CARRIED"]
    assert item.what.split("; ")[-1] == "no-view-resolver: action"


# ---- filters on /, dispatcher types, chain order, welcome files ---------------------------------------------


def tag_filter(name: str) -> str:
    return (f"<filter><filter-name>{name}</filter-name><filter-class>com.example.shop.web.TagFilter</filter-class>"
            f"<init-param><param-name>tag</param-name><param-value>{name.upper()}</param-value></init-param></filter>")


def project(_f):
    return ClassInfo(path="x.java")


def regs(plan):
    return {f["name_lit"].strip('"'): f for f in plan.registrations.filters}


def test_filter_on_a_root_dispatcher_goes_to_boots_dispatcher_by_name(rules):
    body = (tag_filter("a") + "<filter-mapping><filter-name>a</filter-name><servlet-name>action</servlet-name>"
            "</filter-mapping>" + servlet("action", "/"))
    plan = run_web(rules, body, [mvc_file()], lookup=project)
    a = regs(plan)["a"]
    assert a["patterns"] == [] and a["servlet_names"] == ['"dispatcherServlet"']
    assert not any(w.startswith("filter-scope-wider") for w in whats(plan))


def test_root_dispatcher_with_more_patterns_needs_only_the_name(rules):
    body = (tag_filter("a") + "<filter-mapping><filter-name>a</filter-name><servlet-name>action</servlet-name>"
            "</filter-mapping>" + servlet("action", "/").replace(
                "<url-pattern>/</url-pattern>", "<url-pattern>/</url-pattern><url-pattern>*.mvc</url-pattern>"))
    a = regs(run_web(rules, body, [mvc_file()], lookup=project))["a"]
    assert a["patterns"] == [] and a["servlet_names"] == ['"dispatcherServlet"']


def test_root_dispatcher_with_other_dispatchers_widens_the_filter(rules):
    body = (tag_filter("a") + "<filter-mapping><filter-name>a</filter-name><servlet-name>action</servlet-name>"
            "</filter-mapping>" + servlet("action", "/") + servlet("json", "*.json"))
    plan = run_web(rules, body, [mvc_file(), json_file()], lookup=project)
    assert "filter-scope-wider: a" in whats(plan)
    from sbmig.fwupgrade.webplan import CHECK_REASONS
    assert {"filter-scope-wider", "filter-dispatcher-types"} <= set(CHECK_REASONS)


TYPES = (tag_filter("a")
         + "<filter-mapping><filter-name>a</filter-name><url-pattern>/a/*</url-pattern></filter-mapping>"
         + "<filter-mapping><filter-name>a</filter-name><url-pattern>/b/*</url-pattern>"
           "<dispatcher>FORWARD</dispatcher></filter-mapping>")


def test_mappings_with_different_dispatcher_types_get_the_union(rules):
    plan = run_web(rules, TYPES + servlet("action", "*.mvc"), [mvc_file()], lookup=project)
    a = regs(plan)["a"]
    assert a["patterns"] == ['"/a/*"', '"/b/*"']
    assert a["dispatchers"] == ["jakarta.servlet.DispatcherType.REQUEST", "jakarta.servlet.DispatcherType.FORWARD"]
    assert "filter-dispatcher-types: a" in whats(plan)


def test_agreeing_mappings_are_untouched(rules):
    from sbmig.fwupgrade.skeleton import registrations_source
    same = TYPES.replace("<url-pattern>/a/*</url-pattern></filter-mapping>",
                         "<url-pattern>/a/*</url-pattern><dispatcher>FORWARD</dispatcher></filter-mapping>")
    with_raw = run_web(rules, same + servlet("action", "*.mvc"), [mvc_file()], lookup=project)
    text = web_xml(same + servlet("action", "*.mvc"))
    without = plan_web(parse_web_xml(text, WEB_XML), [mvc_file()], rules, lookup=project, taken_ids=set())
    assert registrations_source("a.boot", with_raw) == registrations_source("a.boot", without)
    assert not any(w.startswith("filter-dispatcher-types") for w in whats(with_raw))


def test_without_raw_bytes_mixed_types_cannot_be_seen(rules):
    text = web_xml(TYPES + servlet("action", "*.mvc"))
    plan = plan_web(parse_web_xml(text, WEB_XML), [mvc_file()], rules, lookup=project, taken_ids=set())
    # the shared parser's merge stays as it is; the item says the file was not scanned
    assert regs(plan)["a"]["dispatchers"] == ["jakarta.servlet.DispatcherType.FORWARD"]
    assert "not-scanned" in whats(plan)


def _orders(plan):
    return [(f["name_lit"].strip('"'), f["order"]) for f in sorted(plan.registrations.filters,
                                                                  key=lambda f: f["order"])]


def test_remapped_filter_runs_after_url_pattern_filters(rules):
    mix = (tag_filter("a") + tag_filter("b")
           + "<filter-mapping><filter-name>a</filter-name><servlet-name>action</servlet-name></filter-mapping>"
           + "<filter-mapping><filter-name>b</filter-name><url-pattern>/*</url-pattern></filter-mapping>")
    plan = run_web(rules, mix + servlet("action", "*.do"), [], lookup=project)
    assert _orders(plan) == [("b", 1), ("a", 2)]


def test_three_filters_keep_the_servlet_spec_order(rules):
    body = (tag_filter("a") + tag_filter("b") + tag_filter("c") + tag_filter("d")
            + "<filter-mapping><filter-name>a</filter-name><servlet-name>action</servlet-name></filter-mapping>"
            + "<filter-mapping><filter-name>b</filter-name><url-pattern>/*</url-pattern></filter-mapping>"
            + "<filter-mapping><filter-name>c</filter-name><servlet-name>action</servlet-name>"
              "<url-pattern>/c/*</url-pattern></filter-mapping>"
            + "<filter-mapping><filter-name>d</filter-name><servlet-name>action</servlet-name></filter-mapping>")
    plan = run_web(rules, body + servlet("action", "*.do"), [], lookup=project)
    # b and c have url-patterns of their own (c keeps its place); a and d had only the servlet name
    assert _orders(plan) == [("b", 1), ("c", 2), ("a", 3), ("d", 4)]


def test_no_remap_leaves_the_order_alone(rules):
    body = (tag_filter("z") + tag_filter("y")
            + "<filter-mapping><filter-name>z</filter-name><url-pattern>/*</url-pattern></filter-mapping>"
            + "<filter-mapping><filter-name>y</filter-name><url-pattern>/y</url-pattern></filter-mapping>")
    assert _orders(run_web(rules, body, lookup=project)) == [("z", 1), ("y", 2)]


def test_welcome_files_boot_does_not_serve_are_named(rules):
    from sbmig.fwupgrade.webplan import NOT_CONVERTED_REASONS, welcome_names
    m = model(servlet("action", "*.mvc"))
    assert welcome_names(m, rules) == ["index.html", "index.htm", "index.jsp"]
    text = web_xml(servlet("action", "*.mvc"))
    plan = plan_web(m, [mvc_file()], rules, lookup=no_class, taken_ids=set(), data=text.encode(),
                    welcome=["index.html", "sub/index.html", "index.jsp", "a/b/index.htm"])
    # the root serves index.html first (as Spring Boot does): index.jsp beside it was never served
    assert "welcome-file-not-served: a/b/index.htm, sub/index.html" in whats(plan)
    assert "welcome-file-not-served" in NOT_CONVERTED_REASONS
    only_root = plan_web(m, [mvc_file()], rules, lookup=no_class, taken_ids=set(), data=text.encode(),
                         welcome=["index.html"])
    assert not any("welcome" in w for w in whats(only_root))


def test_welcome_walk_over_budget_says_there_may_be_more(rules):
    m = model(servlet("action", "*.mvc"))
    plan = plan_web(m, [mvc_file()], rules, lookup=no_class, taken_ids=set(),
                    welcome=["index.jsp"], welcome_truncated=True)
    assert "welcome-file-not-served: index.jsp" in whats(plan)
    assert "welcome-files-not-listed" in whats(plan)


def test_declared_welcome_list_and_servlet_entries(rules):
    from sbmig.fwupgrade.webplan import welcome_names
    body = ("<welcome-file-list><welcome-file>home.jsp</welcome-file><welcome-file>start.do</welcome-file>"
            "</welcome-file-list>")
    m = model(body + servlet("action", "*.mvc"))
    assert welcome_names(m, rules) == ["home.jsp", "start.do"]
    plan = plan_web(m, [mvc_file()], rules, lookup=no_class, taken_ids=set(), welcome=["home.jsp", "x/home.jsp"])
    w = whats(plan)
    assert "welcome-file-not-served: home.jsp, x/home.jsp" in w
    # start.do is no file: a welcome address the container sent to a servlet
    assert "welcome-file: start.do" in w


@pytest.mark.parametrize("case,expected", [("interface", True), ("wildcard", True), ("generic-super", True),
                                           ("none", False), ("cycle", False)])
def test_servlet_config_aware_follows_interfaces_and_wildcards(case, expected):
    from sbmig.fwupgrade.webplan import servlet_config_aware_from
    p = b"package com.example.shop.web;\n"
    sca = b"org.springframework.web.context.ServletConfigAware"
    srcs = {
        "interface": {"Bean1": p + b"public class Bean1 implements MyAware { }",
                      "MyAware": p + b"public interface MyAware extends java.io.Serializable, " + sca + b" { }"},
        "wildcard": {"Bean1": p + b"import org.springframework.web.context.*;\n"
                              b"public class Bean1 implements ServletConfigAware { }"},
        "generic-super": {"Bean1": p + b"public class Bean1 extends Base<String> { }",
                          "Base": p + b"import " + sca + b";\npublic abstract class Base<T> implements "
                                  b"ServletConfigAware { }"},
        "none": {"Bean1": p + b"public class Bean1 { }"},
        "cycle": {"Bean1": p + b"public class Bean1 extends Bean2 { }",
                  "Bean2": p + b"public class Bean2 extends Bean1 { }"},
    }[case]
    table = {f"com.example.shop.web.{k}": v for k, v in srcs.items()}
    assert servlet_config_aware_from(table.get)("com.example.shop.web.Bean1") is expected


@pytest.mark.parametrize("n", [7500, 14000])
def test_one_filter_naming_many_dispatchers_is_linear(rules, n):
    """One filter-mapping names n servlets, each a DispatcherServlet on /dN/*: planned in linear time."""
    names = "".join(f"<servlet-name>d{i}</servlet-name>" for i in range(n))
    servlets = "".join(
        f"<servlet><servlet-name>d{i}</servlet-name>"
        "<servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class></servlet>"
        f"<servlet-mapping><servlet-name>d{i}</servlet-name><url-pattern>/d{i}/*</url-pattern></servlet-mapping>"
        for i in range(n))
    text = web_xml(tag_filter("a") + f"<filter-mapping><filter-name>a</filter-name>{names}</filter-mapping>"
                   + servlets)
    assert len(text) > (2_000_000 if n == 7500 else 3_600_000)
    m = parse_web_xml(text, WEB_XML)
    t = time.monotonic()
    dispatcher_servlets(m, rules)
    plan = plan_web(m, [], rules, lookup=project, taken_ids=set(), data=text.encode())
    assert time.monotonic() - t < 6.0
    assert len(plan.registrations.filters[0]["patterns"]) == n



# ---- both kinds of mapping, overlapping copies, the served welcome file, filters without a mapping -------------


def fmap(name: str, *, url=(), sn=(), types=()) -> str:
    return ("<filter-mapping><filter-name>" + name + "</filter-name>"
            + "".join(f"<url-pattern>{u}</url-pattern>" for u in url)
            + "".join(f"<servlet-name>{n}</servlet-name>" for n in sn)
            + "".join(f"<dispatcher>{t}</dispatcher>" for t in types) + "</filter-mapping>")


ECHO_ON_E = ("<servlet><servlet-name>echo</servlet-name><servlet-class>com.example.shop.web.Echo</servlet-class>"
             "</servlet><servlet-mapping><servlet-name>echo</servlet-name><url-pattern>/e/*</url-pattern>"
             "</servlet-mapping>")
ORDER4 = (tag_filter("a") + tag_filter("c") + tag_filter("d") + tag_filter("b")
          + fmap("a", url=["/e/*"]) + fmap("a", sn=["action"]) + fmap("c", sn=["echo"]) + fmap("d", sn=["action"])
          + fmap("b", url=["/*"]) + servlet("action", "*.do") + ECHO_ON_E)


def test_filter_with_both_kinds_keeps_its_place_and_is_named(rules):
    from sbmig.fwupgrade.webplan import CHECK_REASONS
    plan = run_web(rules, ORDER4, lookup=project)
    # a keeps its place (both kinds), b has a url-pattern, d is moved after it, c stays mapped by name
    assert _orders(plan) == [("a", 1), ("b", 2), ("d", 3), ("c", 4)]
    assert "filter-order-differs: a, b" in whats(plan)
    assert "filter-order-differs" in CHECK_REASONS


def test_no_order_item_when_no_url_filter_follows(rules):
    body = (tag_filter("b") + tag_filter("a") + fmap("b", url=["/*"]) + fmap("a", url=["/e/*"], sn=["action"])
            + servlet("action", "*.do"))
    plan = run_web(rules, body, lookup=project)
    assert not any(w.startswith("filter-order-differs") for w in whats(plan))


def test_copied_extension_over_a_prefix_servlet_widens_the_filter(rules):
    plan = run_web(rules, ORDER4, lookup=project)
    w = [x for x in whats(plan) if x.startswith("filter-scope-wider")]
    # *.do copied from action also matches /e/hello.do, which echo on /e/* serves: a and d now run there
    assert w == ["filter-scope-wider: a, d"]


@pytest.mark.parametrize("copied,other,wider", [
    ("*.do", "/e/*", True), ("*.do", "/report.do", True), ("*.do", "/report.json", False),
    ("/app/*", "/app/admin/*", True), ("/app/*", "/app/login", True), ("/app/*", "/other/*", False),
    ("/app/*", "/application/*", False)])
def test_overlap_rules(rules, copied, other, wider):
    body = (tag_filter("f") + fmap("f", sn=["action"]) + servlet("action", copied)
            + "<servlet><servlet-name>s</servlet-name><servlet-class>com.example.shop.S</servlet-class></servlet>"
            + f"<servlet-mapping><servlet-name>s</servlet-name><url-pattern>{other}</url-pattern></servlet-mapping>"
            + servlet("json", "*.json"))
    plan = run_web(rules, body, lookup=project)
    assert ("filter-scope-wider: f" in whats(plan)) is wider


def test_only_the_served_welcome_file_is_judged(rules):
    m = model(servlet("action", "*.mvc"))
    both = plan_web(m, [mvc_file()], rules, lookup=no_class, taken_ids=set(), welcome=["index.html", "index.jsp"])
    assert not any("welcome" in w for w in whats(both))
    jsp_first = plan_web(model("<welcome-file-list><welcome-file>index.jsp</welcome-file>"
                               "<welcome-file>index.html</welcome-file></welcome-file-list>"
                               + servlet("action", "*.mvc")), [mvc_file()], rules, lookup=no_class,
                         taken_ids=set(), welcome=["index.html", "index.jsp"])
    assert "welcome-file-not-served: index.jsp" in whats(jsp_first)


def test_declared_start_page_beside_an_unlisted_index_html(rules):
    m = model("<welcome-file-list><welcome-file>start.html</welcome-file></welcome-file-list>"
              + servlet("action", "*.mvc"))
    plan = plan_web(m, [mvc_file()], rules, lookup=no_class, taken_ids=set(), welcome=["start.html"])
    assert "welcome-file-not-served: start.html" in whats(plan)


def test_filter_without_a_mapping_is_named_and_not_registered(rules):
    from sbmig.fwupgrade.webplan import NOT_CONVERTED_REASONS
    body = tag_filter("n") + tag_filter("b") + fmap("b", url=["/*"]) + servlet("action", "*.do")
    plan = run_web(rules, body, lookup=project)
    assert list(regs(plan)) == ["b"]
    assert "filter-without-mapping: n" in whats(plan)
    assert "filter-without-mapping" in NOT_CONVERTED_REASONS


ROOT_POOL = (b'<beans xmlns="http://www.springframework.org/schema/beans">\n'
             b'  <bean id="rootPool" abstract="true" class="org.apache.commons.dbcp.BasicDataSource">'
             b'<property name="driverClassName" value="${d}"/></bean>\n</beans>\n')
CHILD_OF_ROOT = (b'<beans xmlns="http://www.springframework.org/schema/beans">\n'
                 b'  <bean id="webPool" parent="rootPool"><property name="maxActive" value="3"/></bean>\n'
                 b'  <bean id="m" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">'
                 b'<property name="mappings"><props><prop key="/h.do">c</prop></props></property></bean>\n'
                 b'  <bean id="c" class="com.example.shop.web.C"/>\n</beans>\n')


def test_a_pool_bean_in_a_carried_file_keeps_its_class(rules):
    """No class of the carried file is renamed: the pool keeps its class and its property names, no fix reason."""
    from sbmig.fwupgrade.dispatcher import DISPATCHER_CARRIED_REASONS, read_dispatcher
    data = CHILD_OF_ROOT.replace(b"  <bean id=\"m\"", b'  <bean id="ownPool" class="org.apache.commons.dbcp.'
                                 b'BasicDataSource"><property name="maxActive" value="5"/></bean>\n  <bean id="m"')
    d = read_dispatcher(data, "w/shop-servlet.xml", "shop", rules, patterns=["*.do"])
    text = web_xml(servlet("shop", "*.do"))
    plan = plan_web(parse_web_xml(text, WEB_XML), [d], rules, lookup=no_class, taken_ids=set(), data=text.encode())
    carried = plan.carried[0][1]
    assert b"org.apache.commons.dbcp.BasicDataSource" in carried and b"dbcp2" not in carried
    assert b'<property name="maxActive" value="5"/>' in carried and b"maxTotal" not in carried
    [item] = [i.what for i in plan.items if i.code == "DISPATCHER_CARRIED"]
    assert "xml-fix" not in item
    assert "xml-fix-not-applied" not in DISPATCHER_CARRIED_REASONS


# ---- order of every pair on the replaced dispatcher's requests; a dispatcher on /* ----------------------------


def test_name_filter_declared_before_a_both_kind_filter_is_named(rules):
    # classic /hello.do ran y, x (both matched by servlet name, web.xml order); x keeps its url place: x, y now
    body = (tag_filter("y") + tag_filter("x") + fmap("y", sn=["action"]) + fmap("x", url=["/e/*"], sn=["action"])
            + servlet("action", "*.do") + ECHO_ON_E)
    plan = run_web(rules, body, lookup=project)
    assert "filter-order-differs: y, x" in whats(plan)


def test_both_kind_filter_after_the_url_filter_keeps_the_order(rules):
    body = (tag_filter("b") + tag_filter("x") + fmap("b", url=["/*"]) + fmap("x", url=["/e/*"], sn=["action"])
            + servlet("action", "*.do") + ECHO_ON_E)
    plan = run_web(rules, body, lookup=project)
    assert not any(w.startswith("filter-order-differs") for w in whats(plan))


def test_only_the_filters_of_a_changed_pair_are_named(rules):
    # u1 before x (both kinds), u2 after; classic on the dispatcher: u1, u2, x; now u1, x, u2: x and u2 change
    body = (tag_filter("u1") + tag_filter("x") + tag_filter("u2")
            + fmap("u1", url=["/*"]) + fmap("x", url=["/e/*"], sn=["action"]) + fmap("u2", url=["/*"])
            + servlet("action", "*.do") + ECHO_ON_E)
    plan = run_web(rules, body, lookup=project)
    assert "filter-order-differs: x, u2" in whats(plan)


def test_order_comparison_is_fast_for_many_filters(rules):
    n = 6000
    body = "".join(tag_filter(f"u{i}") + fmap(f"u{i}", url=[f"/u{i}/*"]) for i in range(n))
    body += tag_filter("x") + fmap("x", url=["/e/*"], sn=["action"])
    body = tag_filter("x0") + fmap("x0", url=["/e/*"], sn=["action"]) + body
    text = web_xml(body + servlet("action", "*.do") + ECHO_ON_E)
    m = parse_web_xml(text, WEB_XML)
    t = time.monotonic()
    plan = plan_web(m, [], rules, lookup=project, taken_ids=set(), data=text.encode())
    assert time.monotonic() - t < 6.0
    assert any(w.startswith("filter-order-differs: x0") for w in whats(plan))


def test_dispatcher_on_slash_star_is_replaced_by_boots_dispatcher(rules):
    body = (tag_filter("f") + fmap("f", sn=["action"]) + servlet("action", "/*")
            + ECHO_ON_E.replace("<url-pattern>/e/*</url-pattern>",
                                "<url-pattern>/e/*</url-pattern><url-pattern>/status</url-pattern>"))
    plan = run_web(rules, body, lookup=project)
    f = regs(plan)["f"]
    assert f["patterns"] == [] and f["servlet_names"] == ['"dispatcherServlet"']
    assert not any(w.startswith("filter-scope-wider") for w in whats(plan))
    two = run_web(rules, body + servlet("json", "*.json"), lookup=project)
    assert "filter-scope-wider: f" in whats(two)



@pytest.mark.parametrize("pattern,named", [("/", True), ("/*", True), ("*.do", False), ("/app/*", False)])
def test_a_dispatcher_on_the_root_opens_the_webapp_files(rules, pattern, named):
    from sbmig.fwupgrade.webplan import CHECK_REASONS
    other = DispatcherFile(servlet="action", path="w/action-servlet.xml", shape="other",
                           rest=b"<beans><bean id='x' class='a.B'/></beans>", rest_ids=["x"])
    for shape_file in ([mvc_file()], [other]):
        plan = run_web(rules, servlet("action", pattern), shape_file)
        assert ("root-files-open: action" in whats(plan)) is named
    assert "root-files-open" in CHECK_REASONS


OWN_MVC = ('<beans xmlns="http://www.springframework.org/schema/beans">\n'
           '  <bean id="urlMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
           '    <property name="mappings"><props><prop key="/*.mvc">simpleController</prop></props></property>\n'
           '  </bean>\n'
           '  <bean id="simpleController" class="com.example.shop.web.ExampleSimpleController"/>\n'
           '  <bean id="viewResolver" class="org.springframework.web.servlet.view.InternalResourceViewResolver">\n'
           '    <property name="prefix" value="/WEB-INF/jsp/"/><property name="suffix" value=".jsp"/>\n'
           '  </bean>\n</beans>\n')


def test_a_controller_of_the_project_is_no_framework_shape(rules):
    """A controller whose class the tree holds is the project's own: the file is carried, its notes are a
    carried file's (the mapping and the view resolver are in them, not recognised away)."""
    from sbmig.fwupgrade.dispatcher import read_dispatcher
    own = frozenset({"com.example.shop.web.ExampleSimpleController"})
    d = read_dispatcher(OWN_MVC.encode(), "w/action-servlet.xml", "action", rules, patterns=["*.mvc"],
                        own_classes=own)
    assert d.shape == "other"
    text = web_xml(servlet("action", "*.mvc"))
    plan = plan_web(parse_web_xml(text, WEB_XML), [d], rules, lookup=no_class, taken_ids=set(),
                    data=text.encode(), own_classes=own)
    [item] = [i.what for i in plan.items if i.code == "DISPATCHER_CARRIED"]
    assert item.startswith("urlMapping, simpleController, viewResolver")
    assert "order-set: urlMapping" in item and "application-wide: viewResolver" in item
    assert "example.web.mvc.url-pattern" not in keys(plan)
    # without the set the same file is the framework's mvc shape and nothing is carried
    d = read_dispatcher(OWN_MVC.encode(), "w/action-servlet.xml", "action", rules, patterns=["*.mvc"])
    plan = plan_web(parse_web_xml(text, WEB_XML), [d], rules, lookup=no_class, taken_ids=set(), data=text.encode())
    assert d.shape == "mvc" and plan.carried == []
    assert keys(plan)["example.web.mvc.url-pattern"] == "*.mvc"


def test_own_classes_reach_the_carried_notes(rules, monkeypatch):
    import sbmig.fwupgrade.dispatcher as disp
    seen = {}
    real = disp.carried_notes

    def spy(d, r, **kw):
        seen.update(kw)
        return real(d, r, **kw)
    spy.__signature__ = __import__("inspect").signature(real)
    monkeypatch.setattr(disp, "carried_notes", spy)
    own = frozenset({"com.example.shop.web.ExampleSimpleController"})
    d = disp.read_dispatcher(OWN_MVC.encode(), "w/action-servlet.xml", "action", rules, patterns=["*.mvc"],
                             own_classes=own)
    run_web(rules, servlet("action", "*.mvc"), [d])
    assert "own_classes" not in seen               # empty default: called as before
    text = web_xml(servlet("action", "*.mvc"))
    plan_web(parse_web_xml(text, WEB_XML), [d], rules, lookup=no_class, taken_ids=set(), data=text.encode(),
             own_classes=own)
    assert seen["own_classes"] == own


OWN_LAZY = ("<filter><filter-name>lazy</filter-name>"
            "<filter-class>com.example.shop.web.ExampleLazyTransactionReleaseFilter</filter-class></filter>"
            "<filter-mapping><filter-name>lazy</filter-name><url-pattern>/show</url-pattern></filter-mapping>"
            "<servlet><servlet-name>recv</servlet-name>"
            "<servlet-class>com.example.shop.web.ExampleHttpReceiverAdapter</servlet-class></servlet>"
            "<servlet-mapping><servlet-name>recv</servlet-name><url-pattern>/recv</url-pattern></servlet-mapping>")
OWN_WEB_CLASSES = frozenset({"com.example.shop.web.ExampleLazyTransactionReleaseFilter",
                             "com.example.shop.web.ExampleHttpReceiverAdapter"})


def test_a_project_class_named_like_the_frameworks_keeps_its_registration(rules):
    from sbmig.fwupgrade.skeleton import registrations_source
    text = web_xml(OWN_LAZY + servlet("action", "*.mvc"))
    plan = plan_web(parse_web_xml(text, WEB_XML), [mvc_file()], rules, lookup=project, taken_ids=set(),
                    data=text.encode(), own_classes=OWN_WEB_CLASSES)
    k = keys(plan)
    assert not any(key.startswith(("example.web.filter.lazy-tx", "example.web.http-receiver")) for key in k)
    java = registrations_source("com.example.shop.boot", plan)
    assert "new com.example.shop.web.ExampleLazyTransactionReleaseFilter()" in java
    assert 'bean.addUrlPatterns("/show");' in java
    assert "new com.example.shop.web.ExampleHttpReceiverAdapter()" in java


def test_the_same_names_outside_the_tree_are_the_frameworks(rules):
    plan = run_web(rules, OWN_LAZY + servlet("action", "*.mvc"), [mvc_file()], lookup=no_class)
    k = keys(plan)
    assert k["example.web.filter.lazy-tx.enabled"] == "true"
    assert k["example.web.http-receiver.enabled"] == "true"
    assert plan.registrations is None
