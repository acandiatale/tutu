"""The context and dispatcher decisions of docs/FW-UPGRADE.md sections 5.1 and 6, proved by starting the result with
the framework stand-in.

Each test plans the classic XML with ``plan_context`` / ``read_dispatcher``, writes the result into a small war
project on the stand-in's Boot line (``tests/fwupgrade/standin.py``), builds it offline and starts the context."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.fwupgrade.contextxml import plan_context, read_context
from sbmig.fwupgrade.dispatcher import carried_notes, ordered_ids, read_dispatcher
from sbmig.fwupgrade.rules import load_rules
from tests.fwupgrade.standin import build, ensure_installed, start, write_war_project

pytestmark = pytest.mark.integration

RULES = load_rules("Example")
FW = "com.example.fw"
CTX = "src/main/resources/applicationContext.xml"
H2 = {"db.driver": "org.h2.Driver", "db.url": "jdbc:h2:mem:shop;DB_CLOSE_DELAY=-1", "db.user": "sa",
      "db.password": ""}
DBCP2 = ("        <dependency>\n            <groupId>org.apache.commons</groupId>\n"
         "            <artifactId>commons-dbcp2</artifactId>\n        </dependency>\n")
HEAD = ('<?xml version="1.0" encoding="UTF-8"?>\n'
        '<beans xmlns="http://www.springframework.org/schema/beans"\n'
        '       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\n'
        '       xmlns:context="http://www.springframework.org/schema/context"\n'
        '       xsi:schemaLocation="http://www.springframework.org/schema/beans '
        'https://www.springframework.org/schema/beans/spring-beans.xsd '
        'http://www.springframework.org/schema/context '
        'https://www.springframework.org/schema/context/spring-context.xsd">\n')
CORE = (f'  <bean id="cacheManager" class="{FW}.cache.ExampleEhCacheManager"/>\n'
        f'  <bean id="serviceLoader" class="{FW}.service.ExampleServiceLoader"/>\n'
        f'  <bean id="serviceManager" class="{FW}.service.ExampleServiceManagerImpl">\n'
        '    <property name="cacheManager" ref="cacheManager"/>\n'
        '    <property name="serviceLoader" ref="serviceLoader"/>\n  </bean>\n')
QUERY = (f'  <bean id="queryLoader" class="{FW}.query.ExampleQueryLoader"/>\n'
         f'  <bean id="queryManager" class="{FW}.query.ExampleQueryManagerImpl">\n'
         '    <property name="cacheManager" ref="cacheManager"/>\n'
         '    <property name="queryLoader" ref="queryLoader"/>\n  </bean>\n')
DAO = (f'  <bean id="shopDao" class="{FW}.dao.ExampleJdbcDao">\n'
       '    <property name="dataSource" ref="shopDataSource"/>\n'
       '    <property name="queryManager" ref="queryManager"/>\n  </bean>\n'
       f'  <bean id="transactionManager" class="{FW}.tx.ExampleDataSourceTransactionManager">\n'
       '    <property name="dataSource" ref="shopDataSource"/>\n  </bean>\n')


def pool(bean_id: str = "shopDataSource") -> str:
    return (f'  <bean id="{bean_id}" class="org.apache.commons.dbcp2.BasicDataSource" destroy-method="close">\n'
            '    <property name="driverClassName" value="${db.driver}"/>\n'
            '    <property name="url" value="${db.url}"/>\n'
            '    <property name="username" value="${db.user}"/>\n'
            '    <property name="password" value="${db.password}"/>\n  </bean>\n')


def context(*parts: str) -> str:
    return HEAD + "".join(parts) + "</beans>\n"


@pytest.fixture(scope="module")
def tools():
    return ensure_installed()


def planned(xml: str):
    plan = plan_context([read_context(xml.encode(), CTX, RULES)], RULES)
    return plan, plan.files[CTX].decode()


def project(tmp_path: Path, plan, xml: str, *, extra: str = "", resources=None, java=None) -> Path:
    root = write_war_project(tmp_path / "p", context_xml=xml, jdbc=True, extra_dependencies=extra,
                             app_properties={p.key: p.value for p in plan.props}, resources=resources)
    for rel, text in (java or {}).items():
        target = root / "src/main/java" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def test_proxy_wrapped_pool_stays_and_the_context_starts(tools, tmp_path):
    proxy = ('  <bean id="shopDataSource" '
             'class="org.springframework.jdbc.datasource.TransactionAwareDataSourceProxy">\n'
             '    <property name="targetDataSource" ref="dataSourceTarget"/>\n  </bean>\n')
    plan, xml = planned(context(CORE, pool("dataSourceTarget"), proxy, QUERY, DAO))
    assert plan.datasource == "kept" and "dataSourceTarget" in xml and "<alias" not in xml
    out = start(build(project(tmp_path, plan, xml, extra=DBCP2), tools=tools), H2)
    assert out.ok, out.error
    assert out.beans["dataSourceTarget"]["class"] == "org.apache.commons.dbcp2.BasicDataSource"
    assert out.beans["shopDao"]["refs"]["queryManager"] == "queryManager"


def test_jndi_datasource_keeps_the_query_beans_and_the_context_starts(tools, tmp_path):
    jndi = ('  <bean id="shopDataSource" class="org.springframework.jndi.JndiObjectFactoryBean">\n'
            '    <property name="jndiName" value="java:comp/env/jdbc/shop"/>\n'
            '    <property name="lookupOnStartup" value="false"/>\n'
            '    <property name="proxyInterface" value="javax.sql.DataSource"/>\n  </bean>\n')
    plan, xml = planned(context(CORE, jndi, QUERY, DAO))
    assert plan.datasource == "kept" and 'id="queryManager"' in xml and 'id="queryLoader"' in xml
    assert 'id="cacheManager"' not in xml
    out = start(build(project(tmp_path, plan, xml), tools=tools), {})
    assert out.ok, out.error
    assert out.beans["queryManager"]["class"] == f"{FW}.query.ExampleQueryManagerImpl"


def test_child_of_a_core_bean_keeps_its_parent_and_the_context_starts(tools, tmp_path):
    child = ('  <bean id="batchServiceManager" parent="serviceManager">\n'
             '    <property name="preloading" value="true"/>\n  </bean>\n')
    plan, xml = planned(context(CORE, child, pool(), QUERY, DAO))
    assert plan.datasource == "moved" and 'id="serviceManager"' in xml
    out = start(build(project(tmp_path, plan, xml), tools=tools), H2)
    assert out.ok, out.error
    assert out.beans["batchServiceManager"]["values"]["preloading"] == "true"
    assert out.beans["serviceManager"]["class"] == f"{FW}.service.ExampleServiceManagerImpl"


NOTE = ("package com.example.shop;\n\npublic class Note {\n    private String text;\n"
        "    public void setText(String t) { text = t; }\n    public String getText() { return text; }\n}\n")


def test_lenient_placeholder_configurer_stays_and_an_unresolved_placeholder_does_not_stop_the_start(tools,
                                                                                                    tmp_path):
    ph = ('  <bean class="org.springframework.beans.factory.config.PropertyPlaceholderConfigurer">\n'
          '    <property name="location" value="file:${CONFIG_PATH}/example.properties"/>\n'
          '    <property name="ignoreUnresolvablePlaceholders" value="true"/>\n  </bean>\n')
    note = ('  <bean id="note" class="com.example.shop.Note">\n'
            '    <property name="text" value="${shop.optional.note}"/>\n  </bean>\n')
    plan, xml = planned(context(ph, CORE, pool(), QUERY, DAO, note))
    # kept, and on the class Spring Boot recognises: a legacy configurer next to Boot's own strict one fails
    assert "context.support.PropertySourcesPlaceholderConfigurer" in xml and plan.datasource == "moved"
    assert "ignoreUnresolvablePlaceholders" in xml
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "example.properties").write_text("x=1\n", encoding="utf-8")
    out = start(build(project(tmp_path, plan, xml, java={"com/example/shop/Note.java": NOTE}), tools=tools),
                {**H2, "CONFIG_PATH": str(cfg)})
    assert out.ok, out.error
    assert out.beans["note"]["values"]["text"] == "${shop.optional.note}"


def test_second_mapping_by_text_carries_the_dispatcher_whole_and_the_context_starts(tools, tmp_path):
    mvc = (HEAD
           + '  <bean id="urlMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
           + '    <property name="mappings"><props><prop key="/*.mvc">simpleController</prop></props></property>\n'
           + "  </bean>\n"
           + '  <bean id="legacyMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
           + '    <property name="mappings"><props><prop key="/legacy/old.do">simpleController</prop></props>'
           + "</property>\n  </bean>\n"
           + f'  <bean id="simpleController" class="{FW}.mvc.ExampleSimpleController"/>\n'
           + '  <bean id="viewResolver" class="org.springframework.web.servlet.view.InternalResourceViewResolver">\n'
           + '    <property name="prefix" value="/WEB-INF/jsp/"/>\n    <property name="suffix" value=".jsp"/>\n'
           + "  </bean>\n</beans>\n")
    d = read_dispatcher(mvc.encode(), "src/main/webapp/WEB-INF/action-servlet.xml", "action", RULES,
                        patterns=["*.mvc", "*.do"])
    assert d.shape == "other" and d.problem == "referenced-elsewhere" and d.rest == d.whole
    assert ordered_ids(d, RULES, patterns=["*.mvc", "*.do"]) == ["urlMapping", "legacyMapping"]
    assert b"ExampleSimpleController" in d.rest
    plan, xml = planned(context(CORE, pool(), QUERY, DAO, '  <import resource="classpath:action-servlet.xml"/>\n'))
    root = project(tmp_path, plan, xml, resources={"action-servlet.xml": d.rest.decode()})
    # the shape is not present any more, so the framework's own mapping is switched off (5.1)
    out = start(build(root, tools=tools), {**H2, "example.web.mvc.enabled": "false"})
    assert out.ok, out.error
    assert out.mappings["legacyMapping"] == {"/legacy/old.do": "simpleController"}
    assert out.mappings["urlMapping"] == {"/*.mvc": "simpleController"}


OLD = ("package com.example.shop.web;\n\n"
       "import jakarta.servlet.http.HttpServletRequest;\nimport jakarta.servlet.http.HttpServletResponse;\n"
       "import org.springframework.web.servlet.ModelAndView;\nimport org.springframework.web.servlet.mvc.Controller;\n\n"
       "public class OldController implements Controller {\n"
       "    @Override\n    public ModelAndView handleRequest(HttpServletRequest req, HttpServletResponse res)"
       " throws Exception {\n        res.setContentType(\"text/plain\");\n"
       "        res.getWriter().write(\"OLD\");\n        return null;\n    }\n}\n")
LEGACY = (HEAD
          + '  <bean id="legacyMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
          + '    <property name="mappings"><props><prop key="/legacy/old.do">oldController</prop></props>'
          + "</property>\n  </bean>\n"
          + '  <bean id="oldController" class="com.example.shop.web.OldController"/>\n</beans>\n')


@pytest.mark.parametrize("insert", [True, False], ids=["with-order", "without-order"])
def test_a_carried_mapping_answers_only_with_the_order_insert(tools, tmp_path, insert):
    d = read_dispatcher(LEGACY.encode(), "src/main/webapp/WEB-INF/legacy-servlet.xml", "legacy", RULES,
                        patterns=["*.do"])
    assert d.shape == "other" and ordered_ids(d, RULES, patterns=["*.do"]) == ["legacyMapping"]
    carried = d.rest.decode() if insert else LEGACY
    assert ('<property name="order" value="10"/>' in carried) is insert
    plan, xml = planned(context(CORE, pool(), QUERY, DAO, '  <import resource="classpath:legacy-servlet.xml"/>\n'))
    root = project(tmp_path, plan, xml, resources={"legacy-servlet.xml": carried},
                   java={"com/example/shop/web/OldController.java": OLD})
    out = start(build(root, tools=tools), {**H2, "example.web.mvc.enabled": "false",
                                           "example.web.json.enabled": "false"}, requests=["/legacy/old.do"])
    assert out.ok, out.error
    got = out.http["/legacy/old.do"]
    if insert:
        assert got["status"] == 200 and got["body"].startswith("OLD")
    else:
        assert got["status"] == 404


# ---- order after <description>, mappings in a profile, bare mvc elements (section 5.1) ----------------------------

MVC_BEANS_HEAD = HEAD.replace('xmlns:context=', 'xmlns:mvc="http://www.springframework.org/schema/mvc"\n'
                              '       xmlns:context=').replace(
    'https://www.springframework.org/schema/context/spring-context.xsd">',
    'https://www.springframework.org/schema/context/spring-context.xsd '
    'http://www.springframework.org/schema/mvc https://www.springframework.org/schema/mvc/spring-mvc.xsd">')
LEGACY_MAPPING = ('  <bean id="legacyMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
                  '{desc}    <property name="mappings"><props><prop key="/legacy/old.do">oldController</prop></props>'
                  '</property>\n  </bean>\n')
OLD_BEAN = '  <bean id="oldController" class="com.example.shop.web.OldController"/>\n'


def _serve(tools, tmp_path, dispatcher: str, props=None):
    d = read_dispatcher(dispatcher.encode(), "src/main/webapp/WEB-INF/legacy-servlet.xml", "legacy", RULES,
                        patterns=["*.do"])
    plan, xml = planned(context(CORE, pool(), QUERY, DAO, '  <import resource="classpath:legacy-servlet.xml"/>\n'))
    root = project(tmp_path, plan, xml, resources={"legacy-servlet.xml": d.rest.decode()},
                   java={"com/example/shop/web/OldController.java": OLD})
    out = start(build(root, tools=tools), {**H2, "example.web.mvc.enabled": "false",
                                           "example.web.json.enabled": "false", **(props or {})},
                requests=["/legacy/old.do"])
    return d, out


def test_order_after_a_description_keeps_the_file_valid_and_the_address_answers(tools, tmp_path):
    # an order property before <description> would make the XSD reject the bean
    disp = (HEAD + LEGACY_MAPPING.format(desc="    <description>URL map of the shop</description>\n") + OLD_BEAN
            + "</beans>\n")
    d, out = _serve(tools, tmp_path, disp)
    assert d.rest.index(b"</description>") < d.rest.index(b'name="order"')
    assert out.ok, out.error
    assert out.http["/legacy/old.do"]["status"] == 200


def test_mapping_in_a_profile_gets_an_order_and_answers(tools, tmp_path):
    # a mapping inside <beans profile="default"> without an order would answer 404
    disp = (HEAD + OLD_BEAN + '  <beans profile="default">\n'
            + LEGACY_MAPPING.format(desc="").replace("  <", "    <") + "  </beans>\n</beans>\n")
    d, out = _serve(tools, tmp_path, disp)
    assert out.ok, out.error
    assert out.http["/legacy/old.do"]["status"] == 200


@pytest.mark.parametrize("element", ["<mvc:annotation-driven/>", "<mvc:default-servlet-handler/>"])
def test_bare_mvc_element_is_removed_and_the_context_starts(tools, tmp_path, element):
    # Spring Boot defines the same infrastructure beans; kept, they would stop the start
    disp = MVC_BEANS_HEAD + f"  {element}\n" + LEGACY_MAPPING.format(desc="") + OLD_BEAN + "</beans>\n"
    d, out = _serve(tools, tmp_path, disp, {"spring.main.allow-bean-definition-overriding": "true"})
    assert element.encode() not in d.rest
    assert out.ok, out.error
    assert out.http["/legacy/old.do"]["status"] == 200


# ---- interceptor scope (an interceptor of one dispatcher must not run on another dispatcher's addresses) ----------

GATE = ("package com.example.shop.web;\n\n"
        "import jakarta.servlet.http.HttpServletRequest;\nimport jakarta.servlet.http.HttpServletResponse;\n"
        "import org.springframework.web.servlet.HandlerInterceptor;\n\n"
        "public class GateInterceptor implements HandlerInterceptor {\n"
        "    @Override\n    public boolean preHandle(HttpServletRequest req, HttpServletResponse res, Object h)"
        " throws Exception {\n        res.setContentType(\"text/plain\");\n"
        "        res.getWriter().write(\"GATE\");\n        return false;\n    }\n}\n")
REPORT = (MVC_BEANS_HEAD + "  <mvc:annotation-driven/>\n"
          + '  <mvc:interceptors>\n    <bean class="com.example.shop.web.GateInterceptor"/>\n  </mvc:interceptors>\n'
          + LEGACY_MAPPING.format(desc="") + OLD_BEAN + "</beans>\n")
STOCK = (HEAD + '  <bean id="stockMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
         '    <property name="mappings"><props><prop key="/stock/find.json">stockController</prop></props>'
         "</property>\n  </bean>\n"
         '  <bean id="stockController" class="com.example.shop.web.OldController"/>\n</beans>\n')


@pytest.mark.parametrize("patterns", [["*.do"], None], ids=["scoped", "patterns-unknown"])
def test_a_carried_interceptor_runs_only_on_its_dispatchers_addresses(tools, tmp_path, patterns):
    report = read_dispatcher(REPORT.encode(), "src/main/webapp/WEB-INF/report-servlet.xml", "report", RULES,
                             patterns=patterns)
    stock = read_dispatcher(STOCK.encode(), "src/main/webapp/WEB-INF/stock-servlet.xml", "stock", RULES,
                            patterns=["*.json"])
    notes = carried_notes(report, RULES, patterns=patterns)
    plan, xml = planned(context(CORE, pool(), QUERY, DAO, '  <import resource="classpath:report-servlet.xml"/>\n'
                                '  <import resource="classpath:stock-servlet.xml"/>\n'))
    root = project(tmp_path, plan, xml, resources={"report-servlet.xml": report.rest.decode(),
                                                   "stock-servlet.xml": stock.rest.decode()},
                   java={"com/example/shop/web/OldController.java": OLD,
                         "com/example/shop/web/GateInterceptor.java": GATE})
    out = start(build(root, tools=tools), {**H2, "example.web.mvc.enabled": "false",
                                           "example.web.json.enabled": "false",
                                           "spring.main.allow-bean-definition-overriding": "true"},
                requests=["/legacy/old.do", "/stock/find.json"])
    assert out.ok, out.error
    assert out.http["/legacy/old.do"]["body"].startswith("GATE")
    if patterns:
        assert notes == {"order-set": ["legacyMapping"], "mvc-removed": ["annotation-driven"],
                         "mvc-namespace": ["interceptors"], "interceptors-scoped": ["GateInterceptor"],
                         "addresses-may-open": ["annotation-driven"]}
        assert out.http["/stock/find.json"]["body"].startswith("OLD")
    else:
        # unknown patterns: nothing is wrapped, the interceptor now runs everywhere and the item says so
        assert notes["application-wide"] == ["GateInterceptor"]
        assert out.http["/stock/find.json"]["body"].startswith("GATE")


# ---- an order is set only where the mapping cannot take over other addresses (section 5.1) ------------------------

DO_MAPPING = ('  <bean id="doMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
              '{keys}  </bean>\n'
              '  <bean id="oldController" class="com.example.shop.web.OldController"/>\n')
CATCH_ALL = {
    "star": '    <property name="mappings"><props><prop key="/**">oldController</prop></props></property>\n',
    "default": ('    <property name="mappings"><props><prop key="/legacy/old.do">oldController</prop></props>'
                '</property>\n    <property name="defaultHandler" ref="oldController"/>\n'),
}


@pytest.mark.parametrize("variant", sorted(CATCH_ALL))
def test_a_catch_all_mapping_gets_no_order_and_does_not_answer_static_files(tools, tmp_path, variant):
    # with order 10 the carried '/**' (or defaultHandler) would answer /css/site.css and every
    # unknown address with the project's controller
    disp = HEAD + DO_MAPPING.format(keys=CATCH_ALL[variant]) + "</beans>\n"
    d = read_dispatcher(disp.encode(), "src/main/webapp/WEB-INF/shop-servlet.xml", "shop", RULES, patterns=["*.do"])
    notes = carried_notes(d, RULES, patterns=["*.do"])
    assert notes["order-not-set"] == ["doMapping"] and b'name="order"' not in d.rest
    plan, xml = planned(context(CORE, pool(), QUERY, DAO, '  <import resource="classpath:shop-servlet.xml"/>\n'))
    root = project(tmp_path, plan, xml, resources={"shop-servlet.xml": d.rest.decode(),
                                                   "static/css/site.css": "body{color:red}\n"},
                   java={"com/example/shop/web/OldController.java": OLD})
    out = start(build(root, tools=tools), {**H2, "example.web.mvc.enabled": "false",
                                           "example.web.json.enabled": "false"},
                requests=["/css/site.css", "/nothing-here", "/legacy/old.do"])
    assert out.ok, out.error
    assert out.http["/css/site.css"]["status"] == 200 and out.http["/css/site.css"]["body"].startswith("body{")
    assert out.http["/nothing-here"]["status"] == 404
    # the cost the item names: the mapping's own addresses do not answer until the owner narrows it
    assert not out.http["/legacy/old.do"]["body"].startswith("OLD")


GREET = ("package com.example.shop.web;\n\n"
         "public class Greeting {\n    private String text;\n"
         "    public void setText(String t) { text = t; }\n    public String getText() { return text; }\n}\n")


def test_two_strict_placeholder_configurers_stop_the_start_and_the_item_names_it(tools, tmp_path):
    # each configurer now also processes the other context's beans
    root_conf = ('  <bean class="org.springframework.context.support.PropertySourcesPlaceholderConfigurer">\n'
                 '    <property name="location" value="classpath:root.properties"/>\n  </bean>\n'
                 '  <bean id="rootThing" class="java.lang.String"><constructor-arg value="${root.name}"/></bean>\n')
    disp = (HEAD + '  <context:property-placeholder location="classpath:web.properties"/>\n'
            + DO_MAPPING.format(keys='    <property name="mappings"><props><prop key="/legacy/old.do">'
                                     'oldController</prop></props></property>\n')
            + '  <bean id="greeting" class="com.example.shop.web.Greeting"><property name="text" '
              'value="${web.greeting}"/></bean>\n</beans>\n')
    d = read_dispatcher(disp.encode(), "src/main/webapp/WEB-INF/shop-servlet.xml", "shop", RULES, patterns=["*.do"])
    notes = carried_notes(d, RULES, patterns=["*.do"])
    assert notes["placeholder-configurer"] == ["property-placeholder"] and notes["order-set"] == ["doMapping"]
    plan, xml = planned(context(root_conf, CORE, pool(), QUERY, DAO,
                                '  <import resource="classpath:shop-servlet.xml"/>\n'))
    root = project(tmp_path, plan, xml, resources={"shop-servlet.xml": d.rest.decode(),
                                                   "web.properties": "web.greeting=hi\n",
                                                   "root.properties": "root.name=root-ok\n"},
                   java={"com/example/shop/web/OldController.java": OLD,
                         "com/example/shop/web/Greeting.java": GREET})
    out = start(build(root, tools=tools), {**H2, "example.web.mvc.enabled": "false",
                                           "example.web.json.enabled": "false"})
    assert not out.ok and "Could not resolve placeholder" in out.error


# ---- an order is never inserted into a mapping other beans inherit from (section 5.1) -----------------------------

PARENT_STAR = (HEAD
               + '  <bean id="base" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping" '
               'abstract="true">\n    <property name="mappings"><props><prop key="/a.do">oldController</prop>'
               "</props></property>\n  </bean>\n"
               + '  <bean id="m" parent="base">\n    <property name="mappings"><props><prop key="/**">oldController'
               "</prop></props></property>\n  </bean>\n" + OLD_BEAN + "</beans>\n")


def test_an_inherited_order_does_not_let_a_child_take_over_static_files(tools, tmp_path):
    # an inherited order would let /css/site.css, /nothing-here and /secret answer with the controller
    d = read_dispatcher(PARENT_STAR.encode(), "src/main/webapp/WEB-INF/shop-servlet.xml", "shop", RULES,
                        patterns=["*.do"])
    assert carried_notes(d, RULES, patterns=["*.do"])["order-not-set"] == ["base", "m"]
    assert b'name="order"' not in d.rest
    plan, xml = planned(context(CORE, pool(), QUERY, DAO, '  <import resource="classpath:shop-servlet.xml"/>\n'))
    root = project(tmp_path, plan, xml, resources={"shop-servlet.xml": d.rest.decode(),
                                                   "static/css/site.css": "body{color:red}\n"},
                   java={"com/example/shop/web/OldController.java": OLD})
    out = start(build(root, tools=tools), {**H2, "example.web.mvc.enabled": "false",
                                           "example.web.json.enabled": "false"},
                requests=["/css/site.css", "/nothing-here", "/secret"])
    assert out.ok, out.error
    # as in the classic application: the file, 404, 404
    assert out.http["/css/site.css"]["status"] == 200 and out.http["/css/site.css"]["body"].startswith("body{")
    assert out.http["/nothing-here"]["status"] == 404 and out.http["/secret"]["status"] == 404


# ---- section 7 follows bean inheritance; a renamed configurer keeps its own file winning -----------------------

P_HEAD = HEAD.replace('xmlns:context=', 'xmlns:p="http://www.springframework.org/schema/p"\n       xmlns:context=')

@pytest.mark.parametrize("mode", ["", '    <property name="systemPropertiesModeName" '
                                      'value="SYSTEM_PROPERTIES_MODE_OVERRIDE"/>\n'], ids=["plain", "override"])
def test_a_renamed_placeholder_configurer_keeps_the_value_of_its_own_file(tools, tmp_path, mode):
    # PropertySourcesPlaceholderConfigurer asks the Environment first; HOME would replace the file's home
    conf = ('  <bean class="org.springframework.beans.factory.config.PropertyPlaceholderConfigurer">\n'
            '    <property name="location" value="classpath:app.properties"/>\n' + mode + "  </bean>\n")
    show = '  <bean id="show" class="com.example.shop.web.Greeting"><property name="text" value="${home}"/></bean>\n'
    plan, xml = planned(context(conf, CORE, pool(), QUERY, DAO, show))
    assert ('localOverride' in xml) is (not mode)
    # the kept legacy configurer (override variant) reads only its file and system properties, not the Environment
    app = "home=/srv/shop\n" + "".join(f"{k}={v}\n" for k, v in H2.items())
    # the configurer is not the standard one, so the pool stays in the XML and needs its library
    root = project(tmp_path, plan, xml, extra=DBCP2, resources={"app.properties": app},
                   java={"com/example/shop/web/Greeting.java": GREET})
    out = start(build(root, tools=tools), H2)
    assert out.ok, out.error
    # plain: the renamed bean with localOverride; override: the bean kept as written. Both read the file, as before
    assert out.beans["show"]["values"]["text"] == "/srv/shop"


def test_a_literal_key_of_the_default_mapped_dispatcher_answers(tools, tmp_path):
    # a dispatcher mapped to "/" received every request no other servlet took: a literal key was its own address
    disp = (HEAD + DO_MAPPING.format(keys='    <property name="mappings"><props><prop key="/home.do">oldController'
                                          '</prop></props></property>\n') + "</beans>\n")
    d = read_dispatcher(disp.encode(), "src/main/webapp/WEB-INF/root-servlet.xml", "root", RULES, patterns=["/"])
    assert carried_notes(d, RULES, patterns=["/"])["order-set"] == ["doMapping"]
    plan, xml = planned(context(CORE, pool(), QUERY, DAO, '  <import resource="classpath:root-servlet.xml"/>\n'))
    root = project(tmp_path, plan, xml, resources={"root-servlet.xml": d.rest.decode()},
                   java={"com/example/shop/web/OldController.java": OLD})
    out = start(build(root, tools=tools), {**H2, "example.web.mvc.enabled": "false",
                                           "example.web.json.enabled": "false"}, requests=["/home.do"])
    assert out.ok, out.error
    assert out.http["/home.do"]["status"] == 200 and out.http["/home.do"]["body"].startswith("OLD")


# ---- the pool class is never renamed; removals are decided with the whole tree in view (sections 6, 7) --------

from sbmig.fwupgrade.contextxml import TreeFacts, override_configurers, parent_refs  # noqa: E402

DBCP1 = ("        <dependency>\n            <groupId>commons-dbcp</groupId>\n"
         "            <artifactId>commons-dbcp</artifactId>\n            <version>1.4</version>\n        </dependency>\n")
C_HEAD = P_HEAD.replace('xmlns:context=', 'xmlns:c="http://www.springframework.org/schema/c"\n       xmlns:context=')
BASE_POOL = ('  <bean id="basePool" abstract="true" class="org.apache.commons.dbcp.BasicDataSource" destroy-method="close">\n'
             '    <property name="driverClassName" value="${db.driver}"/>\n    <property name="url" value="${db.url}"/>\n'
             '    <property name="maxActive" value="5"/>\n  </bean>\n')
OLD_POOL = ('  <bean id="shopDataSource" class="org.apache.commons.dbcp.BasicDataSource" destroy-method="close">\n'
            '    <property name="driverClassName" value="${db.driver}"/>\n    <property name="url" value="${db.url}"/>\n'
            '    <property name="username" value="${db.user}"/>\n    <property name="password" value="{pw}"/>\n'
            '    <property name="maxActive" value="5"/>\n  </bean>\n')
SAFE = ("package com.example.shop.db;\n"
        "public class SafeDataSource extends org.apache.commons.dbcp.BasicDataSource {\n}\n")
DAO_DS = f'  <bean id="shopDao" class="{FW}.dao.ExampleJdbcDao"><property name="dataSource" ref="shopDataSource"/></bean>\n'
OFF = {"example.web.mvc.enabled": "false", "example.web.json.enabled": "false"}


def _tree(*files, complete=True):
    return TreeFacts(parents_named=frozenset().union(*(parent_refs(f) for f in files)),
                     overrides=any(override_configurers(f, RULES) for f in files), complete=complete)


def _start_tree(tools, tmp_path, root_xml: str, carried: str | None = None, *, complete=True, java=None,
                resources=None):
    """Plan the root file with the tree's facts (root plus carried file), carry the dispatcher file, start."""
    root_cf = read_context(root_xml.encode(), CTX, RULES)
    carried_cf = read_context(carried.encode(), "src/main/webapp/WEB-INF/rep-servlet.xml", RULES) if carried else None
    others = [carried_cf] if carried_cf else []
    plan = plan_context([root_cf], RULES, complete=complete, other_files=others,
                        tree=_tree(root_cf, *others, complete=complete))
    res = dict(resources or {})
    if carried:
        d = read_dispatcher(carried.encode(), "src/main/webapp/WEB-INF/rep-servlet.xml", "rep", RULES,
                            patterns=["*.do"])
        assert b"dbcp2" not in d.rest
        res["rep-servlet.xml"] = d.rest.decode()
    text = plan.files[CTX].decode()
    assert "dbcp2" not in text
    root = project(tmp_path, plan, text, extra=DBCP1, resources=res,
                   java={"com/example/shop/web/OldController.java": OLD, **(java or {})})
    return plan, start(build(root, tools=tools), {**H2, **OFF})


def test_a_child_with_its_own_subclass_keeps_the_old_pool_and_starts(tools, tmp_path):
    xml = (C_HEAD + CORE + BASE_POOL + '  <bean id="shopDataSource" class="com.example.shop.db.SafeDataSource" '
           'parent="basePool">\n    <property name="username" value="${db.user}"/>\n  </bean>\n' + DAO_DS + "</beans>\n")
    _plan, out = _start_tree(tools, tmp_path, xml, java={"com/example/shop/db/SafeDataSource.java": SAFE})
    assert out.ok, out.error
    assert out.beans["shopDataSource"]["class"] == "com.example.shop.db.SafeDataSource"


@pytest.mark.parametrize("complete", [True, False], ids=["carried", "pattern"])
def test_a_carried_child_of_a_root_pool_keeps_the_old_pool_and_starts(tools, tmp_path, complete):
    xml = (C_HEAD + CORE + BASE_POOL + '  <bean id="shopDataSource" parent="basePool"/>\n' + DAO_DS
           + '  <import resource="classpath:rep-servlet.xml"/>\n</beans>\n')
    carried = (P_HEAD + '  <bean id="reportDs" parent="basePool">\n    <property name="maxActive" value="3"/>\n'
               "  </bean>\n" + DO_MAPPING.format(keys='    <property name="mappings"><props><prop key="/legacy/old.do">'
                                                     'oldController</prop></props></property>\n') + "</beans>\n")
    _plan, out = _start_tree(tools, tmp_path, xml, carried, complete=complete)
    assert out.ok, out.error
    assert out.beans["reportDs"]["class"] == "org.apache.commons.dbcp.BasicDataSource"


def test_grandchildren_and_inner_children_keep_the_old_pool_and_start(tools, tmp_path):
    xml = (C_HEAD + CORE + BASE_POOL
           + '  <bean id="middle" abstract="true" parent="basePool"><property name="maxActive" value="4"/></bean>\n'
           + '  <bean id="shopDataSource" parent="middle" p:maxWait="5000"/>\n'
           + f'  <bean id="holder" class="{FW}.dao.ExampleJdbcDao"><property name="dataSource">'
           + '<bean parent="basePool" p:maxActive="2"/></property></bean>\n' + DAO_DS + "</beans>\n")
    _plan, out = _start_tree(tools, tmp_path, xml)
    assert out.ok, out.error


def test_a_carried_pool_keeps_the_old_class_and_starts_with_the_old_library(tools, tmp_path):
    carried = (HEAD + '  <bean id="reportDs" class="org.apache.commons.dbcp.BasicDataSource" destroy-method="close">\n'
               '    <property name="driverClassName" value="org.h2.Driver"/>\n'
               '    <property name="url" value="jdbc:h2:mem:rep"/>\n    <property name="maxActive" value="2"/>\n'
               "  </bean>\n</beans>\n")
    xml = context(CORE, '  <import resource="classpath:rep-servlet.xml"/>\n')
    _plan, out = _start_tree(tools, tmp_path, xml, carried)
    assert out.ok, out.error
    assert out.beans["reportDs"]["class"] == "org.apache.commons.dbcp.BasicDataSource"


def test_a_spel_reference_in_another_file_keeps_the_datasource_and_the_context_starts(tools, tmp_path):
    carried = (HEAD + '  <bean id="dbInfo" class="java.lang.StringBuilder"><constructor-arg value="#{shopDataSource.url}"/>'
               "</bean>\n</beans>\n")
    xml = (P_HEAD + CORE + OLD_POOL.replace("{pw}", "${db.password}") + QUERY + DAO
           + '  <import resource="classpath:rep-servlet.xml"/>\n</beans>\n')
    plan, out = _start_tree(tools, tmp_path, xml, carried)
    assert plan.datasource == "kept" and out.ok, out.error


def test_a_factory_bean_reading_the_pool_keeps_it_and_the_context_starts(tools, tmp_path):
    invoke = (HEAD + '  <bean id="poolMax" class="org.springframework.beans.factory.config.MethodInvokingFactoryBean">\n'
              '    <property name="targetObject" ref="shopDataSource"/><property name="targetMethod" value="getMaxActive"/>\n'
              "  </bean>\n</beans>\n")
    xml = (P_HEAD + CORE + OLD_POOL.replace("{pw}", "${db.password}") + QUERY + DAO
           + '  <import resource="classpath:rep-servlet.xml"/>\n</beans>\n')
    plan, out = _start_tree(tools, tmp_path, xml, invoke)
    assert plan.datasource == "kept" and out.ok, out.error


def test_a_spel_reference_in_the_root_file_keeps_the_pool_and_the_context_starts(tools, tmp_path):
    xml = (P_HEAD + CORE + OLD_POOL.replace("{pw}", "${db.password}") + QUERY + DAO
           + '  <bean id="poolInfo" class="java.lang.StringBuilder"><constructor-arg value="#{shopDataSource.maxActive}"/>'
           + "</bean>\n</beans>\n")
    plan, out = _start_tree(tools, tmp_path, xml)
    assert plan.datasource == "kept" and out.ok, out.error


def test_a_property_override_keeps_the_pool_as_written_and_the_context_starts(tools, tmp_path):
    xml = (P_HEAD + '  <context:property-override location="classpath:override.properties"/>\n' + CORE
           + OLD_POOL.replace("{pw}", "pw") + QUERY + DAO + "</beans>\n")
    plan, out = _start_tree(tools, tmp_path, xml, resources={"override.properties": "shopDataSource.maxActive=7\n"})
    assert plan.datasource == "kept" and 'name="maxActive"' in plan.files[CTX].decode()
    assert "property-override: serviceManager" in [i.what for i in plan.items if i.code == "CORE_BEAN_KEPT"]
    assert out.ok, out.error


FACTORY = ("package com.example.shop.db;\npublic class PoolFactory {\n"
           "    public org.apache.commons.dbcp.BasicDataSource create() { return new org.apache.commons.dbcp.BasicDataSource(); }\n}\n")


def test_a_pool_made_by_a_factory_method_keeps_its_class_and_the_context_starts(tools, tmp_path):
    xml = (P_HEAD + CORE + '  <bean id="poolFactory" class="com.example.shop.db.PoolFactory"/>\n'
           '  <bean id="shopDataSource" class="org.apache.commons.dbcp.BasicDataSource" factory-bean="poolFactory"'
           ' factory-method="create" destroy-method="close">\n    <property name="driverClassName" value="org.h2.Driver"/>\n'
           '    <property name="maxActive" value="5"/>\n  </bean>\n' + QUERY + DAO + "</beans>\n")
    plan, out = _start_tree(tools, tmp_path, xml, java={"com/example/shop/db/PoolFactory.java": FACTORY})
    assert plan.datasource == "kept" and out.ok, out.error


PPH = ("package com.example.shop.cfg;\n"
       "public class PropertyPlaceholderConfigurer extends org.springframework.beans.factory.config.PropertyPlaceholderConfigurer {\n"
       "    @Override\n    protected String convertPropertyValue(String v) {\n"
       "        return v != null && v.startsWith(\"ENC(\") && v.endsWith(\")\") ? v.substring(4, v.length() - 1) : v;\n"
       "    }\n}\n")


def test_a_project_configurer_named_like_springs_is_kept_and_its_decoded_value_reaches_the_bean(tools, tmp_path):
    xml = (P_HEAD + '  <bean id="config" class="com.example.shop.cfg.PropertyPlaceholderConfigurer">\n'
           '    <property name="location" value="classpath:app.properties"/>\n  </bean>\n'
           '  <bean id="poolSize" class="com.example.shop.web.Greeting"><property name="text" value="${app.num}"/></bean>\n'
           + CORE + "</beans>\n")
    plan, out = _start_tree(tools, tmp_path, xml, resources={"app.properties": "app.num=ENC(42)\n"},
                            java={"com/example/shop/cfg/PropertyPlaceholderConfigurer.java": PPH,
                                  "com/example/shop/web/Greeting.java": GREET})
    assert "com.example.shop.cfg.PropertyPlaceholderConfigurer" in plan.files[CTX].decode()
    assert [i.what for i in plan.items if i.code == "PLACEHOLDER_KEPT"] == ["project-configurer: config"]
    assert out.ok, out.error
    assert out.beans["poolSize"]["values"]["text"] == "42"


def test_a_core_bean_used_as_parent_by_a_carried_file_is_kept_and_the_context_starts(tools, tmp_path):
    carried = (P_HEAD + '  <bean id="svcChild" parent="serviceManager"><property name="preloading" value="true"/></bean>\n'
               + DO_MAPPING.format(keys='    <property name="mappings"><props><prop key="/legacy/old.do">'
                                        'oldController</prop></props></property>\n') + "</beans>\n")
    xml = context(CORE, '  <import resource="classpath:rep-servlet.xml"/>\n')
    plan, out = _start_tree(tools, tmp_path, xml, carried)
    assert "parent-of-bean: serviceManager" in [i.what for i in plan.items if i.code == "CORE_BEAN_KEPT"]
    assert out.ok, out.error
    assert out.beans["svcChild"]["values"]["preloading"] == "true"


MONITOR = ("package com.example.shop.db;\n"
           "public class ExamplePoolMonitor {\n"
           "    private org.apache.commons.dbcp.BasicDataSource dataSource;\n"
           "    public void setDataSource(org.apache.commons.dbcp.BasicDataSource ds) { this.dataSource = ds; }\n"
           "    public int getMaxActive() { return dataSource.getMaxActive(); }\n}\n")


def test_an_own_class_named_with_the_frameworks_prefix_keeps_the_pool_and_the_context_starts(tools, tmp_path):
    # its setter is typed to the old pool class: a moved (Hikari) pool would not fit it
    pool_xml = OLD_POOL.replace("{pw}", "${db.password}")
    monitor = ('  <bean id="poolMonitor" class="com.example.shop.db.ExamplePoolMonitor">'
               '<property name="dataSource" ref="shopDataSource"/></bean>\n')
    xml = P_HEAD + CORE + pool_xml + QUERY + DAO + monitor + "</beans>\n"
    root_cf = read_context(xml.encode(), CTX, RULES)
    tree = TreeFacts(parents_named=parent_refs(root_cf), own_classes=frozenset({"com.example.shop.db.ExamplePoolMonitor"}))
    plan = plan_context([root_cf], RULES, tree=tree)
    assert plan.datasource == "kept"
    assert ["referenced-otherwise: shopDataSource"] == [i.what for i in plan.items if i.code == "DATASOURCE_KEPT"]
    assert pool_xml in plan.files[CTX].decode()                # the pool bean is byte-identical
    root = project(tmp_path, plan, plan.files[CTX].decode(), extra=DBCP1,
                   java={"com/example/shop/db/ExamplePoolMonitor.java": MONITOR})
    out = start(build(root, tools=tools), {**H2, **OFF})
    assert out.ok, out.error
    assert out.beans["poolMonitor"]["values"]["maxActive"] == "5"
