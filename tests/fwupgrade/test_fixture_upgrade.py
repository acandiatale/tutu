"""The end-to-end fixtures `fw-upgrade-basic` and `fw-upgrade-reactor` still upgrade the way the scenarios say.

`sbmig.fwupgrade.pipeline` runs on a temp copy of each fixture with hand-filled facts (target 2.0.0, Spring Boot
4.1.0, a BOM that manages the Spring, H2, dbcp2 and servlet versions, a looked-up `jboss-vfs` version), the edits are
applied with `sbmig.loop.upgrade.apply_edits`, and the tree is checked against docs/FW-UPGRADE.md section 13: U1 for
the war, U3 / U5 / U7 for the reactor (its pool keeps its class), U13 and section 7 for both. In a run the step
`transform.framework_upgrade` sees the tree the recipes left; here the copy is the tree as uploaded, plus, where a
test says so, the one pom change the recipes make that the upgrade must undo (`spring.version` raised to 7.0.11).
Unit speed: no Maven, no JVM; the real runs are `scripts/e2e.py --only fw-upgrade-basic,fw-upgrade-reactor`, whose
expectations are the fixtures' expected.json."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml
from lxml import etree

from sbmig.fwupgrade.model import PomFacts, UpgradeOptions
from sbmig.fwupgrade.pipeline import check_result, upgradable_summary, upgrade_project
from sbmig.fwupgrade.rules import load_rules
from sbmig.loop.upgrade import apply_edits

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "fixtures" / "projects"
FIXTURE = FIXTURES / "fw-upgrade-basic"      # imported by other tests: the basic fixture's folder
CORE = "example-fw-core"
BOM = {"org.springframework:spring-webmvc": "7.0.8", "org.springframework:spring-jdbc": "7.0.8",
       "com.h2database:h2": "2.4.240", "org.apache.commons:commons-dbcp2": "2.14.0",
       "jakarta.servlet:jakarta.servlet-api": "6.1.0"}
BOM_PROPS = {"spring-framework.version": "7.0.8", "h2.version": "2.4.240"}
POM_NS = {"m": "http://maven.apache.org/POM/4.0.0"}
BEANS_NS = {"b": "http://www.springframework.org/schema/beans"}
RECIPE_SPRING = "7.0.11"            # what UpgradeSpringFramework_7_0 writes into spring.version (measured in the e2e run)
PASSWORD = "Stk-Lit-9Q2w7x"         # the reactor's literal password (U3)


def core_match(g: str, a: str) -> bool:
    return a == CORE


def overlay(name: str) -> dict:
    raw = yaml.safe_load((FIXTURES / name / "sbmig.e2e.yml").read_text(encoding="utf-8"))["upgrade"]
    return {"xmlns": {"base": raw["xmlns_base"]}, "upgrade": {"min_version": raw["min_version"]}}


def asis_poms(name: str) -> dict[str, bytes]:
    """The poms as uploaded: the fixture folder is the uploaded tree (the run fills this from the as-is snapshot)."""
    src = FIXTURES / name
    return {p.relative_to(src).as_posix(): p.read_bytes() for p in sorted(src.rglob("pom.xml"))}


def facts(name: str) -> PomFacts:
    return PomFacts(target_version="2.0.0", boot_version="4.1.0", java_version="21",
                    managed=lambda g, a: f"{g}:{a}" in BOM,
                    web_starter=("org.springframework.boot", "spring-boot-starter-webmvc"),
                    runtime_versions={"org.jboss:jboss-vfs": "3.3.2.Final"},
                    managed_versions=dict(BOM), bom_properties=set(BOM_PROPS), bom_property_values=dict(BOM_PROPS),
                    asis_poms=asis_poms(name))


def upgrade(name: str, dest: Path, *, spring: str = ""):
    root = dest / name
    shutil.copytree(FIXTURES / name, root, ignore=shutil.ignore_patterns("target", "replay", "expected.json",
                                                                       "sbmig.e2e.yml", "README.md"))
    if spring:                                        # the pom change the recipes make before the upgrade step
        for pom in root.rglob("pom.xml"):
            text = pom.read_text(encoding="utf-8")
            bom = "<artifactId>spring-framework-bom</artifactId>\n                <version>"
            text = text.replace("<spring.version>5.3.39</spring.version>", f"<spring.version>{spring}</spring.version>")
            pom.write_text(text.replace(bom + "5.3.39<", bom + spring + "<"), encoding="utf-8")
    asis = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    rules = load_rules("Example", overlay(name))
    summary = upgradable_summary(root, rules, core_match)
    assert summary.framework and summary.upgradable, summary.reason
    res = upgrade_project(root, rules, UpgradeOptions(framework="Example", core_match=core_match, facts=facts(name)))
    assert res.upgraded and res.errors == [], res.errors
    assert check_result(root, res) == []
    apply_edits(root, res.edits, dest / f"{name}-aside", dest / f"{name}-apply.json").finish()
    return root, res, asis, summary


def props(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k] = v
    return out


def deps(pom: Path, where: str = "m:dependencies/m:dependency") -> dict[str, tuple]:
    root = etree.parse(str(pom)).getroot()
    return {f"{d.findtext('m:groupId', namespaces=POM_NS)}:{d.findtext('m:artifactId', namespaces=POM_NS)}":
            (d.findtext("m:version", namespaces=POM_NS), d.findtext("m:scope", namespaces=POM_NS))
            for d in root.findall(where, POM_NS)}


def what(res, code: str) -> list[str]:
    return [i.what for i in res.items if i.code == code]


# ---------------------------------------------------------------------------------------------- fw-upgrade-basic
BASIC = "fw-upgrade-basic"
WEBAPP = "src/main/webapp/WEB-INF"
RES = "src/main/resources"


@pytest.fixture(scope="module")
def basic(tmp_path_factory):
    return upgrade(BASIC, tmp_path_factory.mktemp("fwu-basic"))


def test_basic_is_one_classic_web_module_on_the_classic_line(basic):
    _root, _res, _asis, summary = basic
    assert summary.current_version == "1.0.0" and summary.group_id == "com.example.fw"
    assert len(summary.modules) == 1
    m = summary.modules[0]
    assert m.webapp == "src/main/webapp" and m.web_xml == f"{WEBAPP}/web.xml"
    assert not m.has_parent and not m.boot_style and m.has_jsp and m.uses_jstl


def test_u1_no_web_xml_and_no_dispatcher_files(basic):
    root, res, asis, _s = basic
    for rel in ("web.xml", "action-servlet.xml", "json-servlet.xml"):
        assert f"{WEBAPP}/{rel}" in asis and not (root / WEBAPP / rel).exists(), rel
    assert sorted(res.removed) == [f"{WEBAPP}/{n}" for n in ("action-servlet.xml", "json-servlet.xml", "web.xml")]
    assert res.moved == []
    assert not list(root.rglob("*-servlet.xml"))                 # nothing carried: both shapes fully understood
    assert (root / WEBAPP / "jsp/order/list.jsp").read_bytes() == asis[f"{WEBAPP}/jsp/order/list.jsp"]
    assert (root / "src/main/webapp/css/shop.css").is_file()


def test_u1_the_context_keeps_the_dao_the_transaction_bean_and_an_alias(basic):
    root, res, _asis, _s = basic
    data = (root / RES / "applicationContext.xml").read_bytes()
    doc = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
    assert [b.get("id") for b in doc.findall("b:bean", BEANS_NS)] == ["shopDao", "transactionManager",
                                                                      "orderCodeFormatter"]
    assert [(a.get("name"), a.get("alias")) for a in doc.findall("b:alias", BEANS_NS)] == [("dataSource",
                                                                                              "shopDataSource")]
    text = data.decode("utf-8")
    assert '<ref bean="shopDataSource"/>' in text and "<ref local" not in text          # section 7
    # the datasource moved, so the query beans go too; the placeholder configurer reads only the standard file
    for gone in ('id="cacheManager"', 'id="serviceLoader"', 'id="serviceManager"', 'id="queryLoader"',
                 'id="queryManager"', "PlaceholderConfigurer", "BasicDataSource", "${db."):
        assert gone not in text, gone
    assert '<property name="queryManager" ref="queryManager"/>' in text        # the auto-configured bean's name
    codes = {i.code for i in res.items}
    assert codes == {"XML_BEANS_KEPT", "DATASOURCE_OPTIONS", "CONFIG_PATH", "WEB_FOLLOWUP"}
    # the standing item of every module made an application; no project class is an annotated controller.
    # web.xml registers the project's own filter: the Tomcat safeguard of the ordinary flow and its context.xml
    assert what(res, "WEB_FOLLOWUP") == ["single-dispatcher", "keep-open-written: requestLogFilter",
                                         "context-xml-written"]
    assert (root / "src/main/java/com/example/shop/boot/KeepResponseOpenAfterForward.java").is_file()
    assert (root / "src/main/webapp/META-INF/context.xml").is_file()
    assert sorted(what(res, "DATASOURCE_OPTIONS")) == ["min-idle-default: shopDataSource",
                                                       "not-carried: validationQuery"]
    assert what(res, "XML_BEANS_KEPT") == ["shopDao, transactionManager, orderCodeFormatter"]
    assert what(res, "CONFIG_PATH") == ["example.properties"]


def test_u1_the_properties_have_the_datasource_both_url_patterns_and_the_view(basic):
    root, _res, _asis, _s = basic
    p = props(root / RES / "application.properties")
    assert p["spring.datasource.driver-class-name"] == "${db.driver}"
    assert p["spring.datasource.url"] == "${db.url}"
    assert p["spring.datasource.username"] == "${db.username}"
    assert p["spring.datasource.password"] == "${db.password}"
    assert p["spring.datasource.hikari.maximum-pool-size"] == "20"
    assert p["example.web.mvc.url-pattern"] == "*.mvc" and p["example.web.json.url-pattern"] == "*.json"
    assert p["spring.mvc.view.prefix"] == "/WEB-INF/jsp/" and p["spring.mvc.view.suffix"] == ".jsp"
    assert p["spring.servlet.encoding.charset"] == "UTF-8"
    assert p["server.servlet.session.timeout"] == "30m"
    assert p["server.servlet.application-display-name"] == "order-web"
    assert p["spring.main.allow-bean-definition-overriding"] == "true"        # classic overriding semantics
    assert not any(k.endswith(".enabled") for k in p)           # both shapes present: nothing switched off
    assert "spring.autoconfigure.exclude" not in p              # a datasource exists


def test_basic_generated_classes_import_the_context_and_register_the_filter_and_listener(basic):
    root, _res, _asis, _s = basic
    boot = root / "src/main/java/com/example/shop/boot"
    app = (boot.parent / "OrderWebApplication.java").read_text(encoding="utf-8")
    assert '@SpringBootApplication(scanBasePackages = "com.example.shop.boot")' in app
    assert "@SpringBootApplication" in app and '"classpath:applicationContext.xml"' in app
    assert "extends SpringBootServletInitializer" in app and "com.example.fw" not in app
    reg = (boot / "WebXmlRegistrations.java").read_text(encoding="utf-8")
    assert "new com.example.shop.web.RequestLogFilter()" in reg and 'addUrlPatterns("*.mvc")' in reg
    assert "new com.example.shop.web.AppStartupListener()" in reg
    assert "new com.example.fw" not in reg                       # the framework's encoding filter is not registered


def test_basic_pom_is_on_the_boot_line(basic):
    root, res, _asis, _s = basic
    pom = etree.parse(str(root / "pom.xml")).getroot()
    parent = [pom.findtext(f"m:parent/m:{t}", namespaces=POM_NS) for t in ("groupId", "artifactId", "version")]
    assert parent == ["org.springframework.boot", "spring-boot-starter-parent", "4.1.0"]
    assert pom.findtext("m:packaging", namespaces=POM_NS) == "war"
    d = deps(root / "pom.xml")
    assert d["com.example.fw:example-fw-core"] == ("2.0.0", None)
    for ga in ("org.springframework:spring-webmvc", "org.springframework:spring-jdbc"):
        assert d[ga][0] is None, ga                                   # versions the Boot BOM manages
    assert d["com.h2database:h2"] == (None, "runtime")
    for ga in ("org.springframework.boot:spring-boot-starter-webmvc", "org.springframework.boot:spring-boot-starter-jdbc",
               "jakarta.servlet.jsp.jstl:jakarta.servlet.jsp.jstl-api", "org.glassfish.web:jakarta.servlet.jsp.jstl"):
        assert ga in d, ga
    assert d["org.apache.tomcat.embed:tomcat-embed-jasper"] == (None, "provided")
    assert d["org.springframework.boot:spring-boot-starter-tomcat"] == (None, "provided")
    assert d["org.jboss:jboss-vfs"] == ("3.3.2.Final", "runtime")
    assert "javax.servlet:jstl" not in d                         # superseded by the jakarta pair (JSP 500 otherwise)
    assert pom.find("m:properties/m:spring.version", POM_NS) is None   # referenced only by removed versions
    plugins = {p.findtext("m:artifactId", namespaces=POM_NS): p for p in pom.findall("m:build/m:plugins/m:plugin", POM_NS)}
    assert "spring-boot-maven-plugin" in plugins
    war = plugins["maven-war-plugin"]
    assert war.findtext("m:version", namespaces=POM_NS) is None
    assert war.findtext("m:configuration/m:failOnMissingWebXml", namespaces=POM_NS) == "false"
    assert res.counts["family_versions"] == 1 and res.counts["newer_pins_kept"] == 0


def test_u13_the_service_xml_and_the_sql_file_get_the_namespace_and_nothing_else(basic):
    root, _res, asis, _s = basic
    base = overlay(BASIC)["xmlns"]["base"]
    for rel, kind, tag in (("service/order-service.xml", "service", b"<service"),
                           ("query/order.example_sql", "query", b"<queryMap")):
        before, after = asis[f"{RES}/{rel}"], (root / RES / rel).read_bytes()
        assert after == before.replace(tag, tag + f' xmlns="{base}/{kind}"'.encode(), 1), rel
        assert etree.fromstring(after).nsmap[None] == f"{base}/{kind}"


def test_section_7_logback_levels_become_attributes(basic):
    root, _res, asis, _s = basic
    after = (root / RES / "logback.xml").read_text(encoding="utf-8")
    assert '<logger name="com.example.shop" level="DEBUG"/>' in after
    assert '<logger name="com.example.fw" level="INFO"/>' in after and "<level value" not in after
    assert after.count("\n") == asis[f"{RES}/logback.xml"].decode().count("\n") - 4


def test_basic_java_sources_and_the_jsp_are_left_to_the_recipes(basic):
    root, _res, asis, _s = basic
    for rel, data in asis.items():
        if rel.endswith((".java", ".jsp", ".css")):
            assert (root / rel).read_bytes() == data, rel


def test_basic_a_spring_version_raised_by_the_recipes_is_left_to_the_boot_bom(tmp_path):
    """The recipes wrote 7.0.11 into spring.version; the uploaded pom had 5.3.39, so it is no pin of the project's."""
    root, res, _asis, _s = upgrade(BASIC, tmp_path, spring=RECIPE_SPRING)
    d = deps(root / "pom.xml")
    assert d["org.springframework:spring-webmvc"][0] is None and d["org.springframework:spring-jdbc"][0] is None
    assert "<spring.version>" not in (root / "pom.xml").read_text(encoding="utf-8")
    assert res.counts["newer_pins_kept"] == 0


# -------------------------------------------------------------------------------------------- fw-upgrade-reactor
REACTOR = "fw-upgrade-reactor"
WEB = "stock-web"
WRES = f"{WEB}/src/main/resources"
WWEB = f"{WEB}/src/main/webapp/WEB-INF"


@pytest.fixture(scope="module")
def reactor(tmp_path_factory):
    return upgrade(REACTOR, tmp_path_factory.mktemp("fwu-reactor"))


def test_reactor_modules_and_the_u7_jar_module(reactor):
    root, res, asis, summary = reactor
    assert {m.dir: bool(m.web_xml) for m in summary.modules} == {".": False, "stock-core": False, WEB: True}
    assert what(res, "NOT_WEB") == ["stock-core"]
    # the jar module's framework version rises through the root's example-fw.version: it is changed, though its own
    # pom is not edited
    rows = {m["path"]: m for m in res.modules}
    assert {p: rows[p]["changed"] for p in rows} == {".": "true", "stock-core": "true", WEB: "true"}
    assert rows["stock-core"]["from_version"] == "1.0.0" and rows[WEB]["from_version"] == "1.0.0"
    assert (root / "stock-core/pom.xml").read_bytes() == asis["stock-core/pom.xml"]      # managed in the root
    pom = etree.parse(str(root / "pom.xml")).getroot()
    assert pom.findtext("m:parent/m:artifactId", namespaces=POM_NS) == "spring-boot-starter-parent"
    assert pom.findtext("m:properties/m:example-fw.version", namespaces=POM_NS) == "2.0.0"
    assert pom.find("m:properties/m:spring.version", POM_NS) is None
    managed = deps(root / "pom.xml", "m:dependencyManagement/m:dependencies/m:dependency")
    assert managed == {"com.example.fw:example-fw-core": ("${example-fw.version}", None),
                       "com.example.stock:stock-core": ("${project.version}", None)}


def test_reactor_web_pom_gets_the_boot_parts_and_keeps_the_pool_library(reactor):
    root, _res, _asis, _s = reactor
    d = deps(root / WEB / "pom.xml")
    assert "org.apache.commons:commons-dbcp2" not in d                            # the pool class is not renamed
    assert d["commons-dbcp:commons-dbcp"] == ("1.4", None)                       # the kept class's library stays
    assert "org.springframework.boot:spring-boot-starter-jdbc" not in d           # the datasource stayed in the XML
    for ga in ("org.springframework.boot:spring-boot-starter-webmvc", "org.springframework.boot:spring-boot-starter-tomcat",
               "org.apache.tomcat.embed:tomcat-embed-jasper"):
        assert ga in d, ga
    assert d["com.h2database:h2"] == (None, "runtime")


def test_u3_the_datasource_with_a_literal_password_stays_and_is_fixed(reactor):
    root, res, asis, _s = reactor
    dao = (root / WRES / "stock-dao.xml").read_text(encoding="utf-8")
    before = asis[f"{WRES}/stock-dao.xml"].decode("utf-8")
    # the pool keeps its class and its property names (the class library stays declared: commons-dbcp 1.4);
    # the only section 7 fix in this file is <ref local> -> <ref bean>
    want = before.replace('<ref local="stockDataSource"/>', '<ref bean="stockDataSource"/>')
    assert dao == want
    # every condition that keeps the pool is named: the kept project configurer, the literal password and the
    # context pattern that reaches the jar module (the context cannot be seen completely from this module)
    assert what(res, "DATASOURCE_KEPT") == [("placeholder-configurer-kept: stockDataSource; "
                                             "password-literal: stockDataSource; context-not-complete: stockDataSource")]
    for e in res.edits:
        for rel in (e.path, e.dest):
            if rel and rel != f"{WRES}/stock-dao.xml" and (root / rel).is_file():
                assert PASSWORD.encode() not in (root / rel).read_bytes(), rel
    assert PASSWORD not in repr([res.items, res.counts, res.errors, res.kept_xml, res.reason])
    assert "spring.datasource" not in (root / WRES / "application.properties").read_text(encoding="utf-8")


def test_reactor_context_keeps_the_project_configurer_and_the_query_beans(reactor):
    root, res, _asis, _s = reactor
    text = (root / WRES / "applicationContext.xml").read_text(encoding="utf-8")
    assert '<bean class="org.springframework.context.support.PropertySourcesPlaceholderConfigurer">' in text
    assert 'value="classpath:stock.properties"' in text and "ignoreUnresolvablePlaceholders" in text
    assert 'id="queryLoader"' in text and 'id="queryManager"' in text              # the datasource stayed
    for gone in ('id="cacheManager"', 'id="serviceLoader"', 'id="serviceManager"'):
        assert gone not in text, gone
    assert '<import resource="classpath:stock-dao.xml"/>' in text
    # the renamed configurer keeps the old class's precedence: its own file wins over the Environment (measured on
    # the started war: stockRule.prefix stays STK- with --stock.code.prefix=CMD- and STOCK_CODE_PREFIX=ENV-)
    assert '<property name="localOverride" value="true"/>' in text
    assert what(res, "PLACEHOLDER_KEPT") == [("other-location: PropertySourcesPlaceholderConfigurer; "
                                              "local-override-set: PropertySourcesPlaceholderConfigurer")]
    assert sorted(what(res, "CORE_BEAN_KEPT")) == ["context-not-complete: queryLoader",
                                                   "context-not-complete: queryManager"]



def test_reactor_both_items_name_the_kept_configurer_by_its_class_after_the_rename(reactor):
    _root, res, _asis, _s = reactor
    assert what(res, "XML_BEANS_KEPT")[0] == "PropertySourcesPlaceholderConfigurer, queryLoader, queryManager, stockRule"

def test_u5_the_report_dispatcher_is_carried_with_an_order_and_imported(reactor):
    root, res, asis, _s = reactor
    for rel in ("web.xml", "action-servlet.xml", "json-servlet.xml", "report-servlet.xml"):
        assert not (root / WWEB / rel).exists(), rel
    # the carried file is a move (to src/main/resources), the three others are gone
    assert sorted(res.removed) == [f"{WWEB}/{n}" for n in ("action-servlet.xml", "json-servlet.xml", "web.xml")]
    assert res.moved == [f"{WRES}/report-servlet.xml"]
    assert res.counts["files_removed"] == 3
    carried = (root / WRES / "report-servlet.xml").read_text(encoding="utf-8")
    before = asis[f"{WWEB}/report-servlet.xml"].decode("utf-8")
    anchor = '<bean id="reportMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">'
    # the bare <mvc:annotation-driven/> goes with its line (Spring Boot configures MVC); the plain interceptor entry
    # is wrapped into <mvc:interceptor> with the report dispatcher's url-pattern, so it keeps the dispatcher's scope
    want = before.replace(anchor, anchor + '\n        <property name="order" value="10"/>')
    want = want.replace("    <mvc:annotation-driven/>\n\n", "")
    want = want.replace('        <bean class="com.example.stock.web.StockAuditInterceptor"/>\n',
                        '        <mvc:interceptor>\n            <mvc:mapping path="/**/*.do"/>\n'
                        '            <bean class="com.example.stock.web.StockAuditInterceptor"/>\n'
                        '        </mvc:interceptor>\n')
    assert carried == want
    assert "\n\n\n" not in carried
    assert what(res, "DISPATCHER_CARRIED") == [("reportMapping, stockReportController; order-set: reportMapping; "
                                                "mvc-removed: annotation-driven; mvc-namespace: interceptors; "
                                                "interceptors-scoped: StockAuditInterceptor; "
                                                "addresses-may-open: annotation-driven")]
    assert res.kept_xml == ["classpath:applicationContext.xml", "classpath*:context/stock-*.xml",
                            "classpath:context/profile/stock-${stock.profile}.xml", "classpath:report-servlet.xml"]
    assert res.counts["dispatcher_carried"] == 1 and res.counts["mapping_orders"] == 1
    app = (root / WEB / "src/main/java/com/example/stock/StockWebApplication.java").read_text(encoding="utf-8")
    assert app.index('"classpath:applicationContext.xml"') < app.index('"classpath*:context/stock-*.xml"') \
        < app.index('"classpath:context/profile/stock-${stock.profile}.xml"') < app.index('"classpath:report-servlet.xml"')
    p = props(root / WRES / "application.properties")
    assert p["example.web.mvc.url-pattern"] == "*.mvc" and p["example.web.json.url-pattern"] == "*.json"
    assert sorted(what(res, "WEB_FOLLOWUP")) == sorted(["pattern-as-written: classpath*:context/stock-*.xml",
                                                        "placeholder-location: contextConfigLocation",
                                                        "single-dispatcher", "dispatcher-extension: report, *.do",
                                                        "keep-open-written: auditFilter, mvcTraceFilter",
                                                        "context-xml-written"])
    reg = (root / WEB / "src/main/java/com/example/stock/boot/WebXmlRegistrations.java").read_text(encoding="utf-8")
    assert "new com.example.stock.web.AuditFilter()" in reg and "new com.example.stock.web.StockStartupListener()" in reg


def test_reactor_a_spring_version_raised_by_the_recipes_is_left_to_the_boot_bom(tmp_path):
    root, res, _asis, _s = upgrade(REACTOR, tmp_path, spring=RECIPE_SPRING)
    assert "<spring.version>" not in (root / "pom.xml").read_text(encoding="utf-8")
    assert res.counts["newer_pins_kept"] == 0


def test_reactor_a_context_pattern_is_imported_as_written_and_its_matches_stay(reactor):
    """web.xml's classpath*:context/stock-*.xml matches a file of the war module and one of the jar module: the
    pattern is imported as written (so the jar module's file is found at start), both files stay byte-identical
    where the pattern finds them, and neither is imported a second time by name."""
    root, res, asis, _s = reactor
    for rel in ("stock-core/src/main/resources/context/stock-core-context.xml",
                f"{WRES}/context/stock-web-context.xml"):
        assert (root / rel).read_bytes() == asis[rel], rel
    assert not [x for x in res.kept_xml if "stock-web-context" in x or "stock-core-context" in x]
    assert "pattern-as-written: classpath*:context/stock-*.xml" in what(res, "WEB_FOLLOWUP")
    assert props(root / WRES / "application.properties")["spring.main.allow-bean-definition-overriding"] == "true"


def test_reactor_a_file_imported_by_two_root_files_stays_once_and_unchanged(reactor):
    """applicationContext.xml and context/stock-web-context.xml both import stock-common.xml (a diamond): the file is
    kept as it is; the start needs the classic overriding semantics (measured: without them Spring Boot 4.1 refuses
    the second registration of stockUnits)."""
    root, res, asis, _s = reactor
    assert (root / WRES / "stock-common.xml").read_bytes() == asis[f"{WRES}/stock-common.xml"]
    assert '<import resource="classpath:stock-common.xml"/>' in (root / WRES / "applicationContext.xml").read_text()
    assert what(res, "XML_BEANS_KEPT").count("stockUnits") == 1


def test_reactor_a_filter_mapped_by_servlet_name_gets_that_dispatchers_url_patterns(reactor):
    """web.xml maps mvcTraceFilter by <servlet-name>action</servlet-name>; the action dispatcher served *.mvc, so the
    registration maps the filter to *.mvc (measured on the started war: the header is on /stock/list.mvc only)."""
    root, _res, _asis, _s = reactor
    reg = (root / WEB / "src/main/java/com/example/stock/boot/WebXmlRegistrations.java").read_text(encoding="utf-8")
    block = reg[reg.index("new com.example.stock.web.MvcTraceFilter()"):]
    block = block[:block.index("return bean;")]
    assert 'bean.addUrlPatterns("*.mvc");' in block and "addServletNames" not in block


def test_reactor_a_placeholder_location_is_imported_as_written(reactor):
    """classpath:context/profile/stock-${stock.profile}.xml is imported as written (the value comes at start, as the
    classic -Dstock.profile did); the profile file stays byte-identical; the item names the parameter, not a value."""
    root, res, asis, _s = reactor
    rel = f"{WRES}/context/profile/stock-local.xml"
    assert (root / rel).read_bytes() == asis[rel]
    assert "stockProfile" in what(res, "XML_BEANS_KEPT")              # read inside the module, nothing to fix
    assert sorted(res.xml_files) == sorted([
        "stock-core/src/main/resources/context/stock-core-context.xml", f"{WRES}/applicationContext.xml",
        rel, f"{WRES}/context/stock-web-context.xml", f"{WRES}/report-servlet.xml", f"{WRES}/stock-common.xml",
        f"{WRES}/stock-dao.xml"])
    assert "placeholder-location: contextConfigLocation" in what(res, "WEB_FOLLOWUP")
    assert not any("local" in w for w in what(res, "WEB_FOLLOWUP"))


def test_reactor_the_web_modules_own_spring_bom_import_is_left_to_the_boot_bom(tmp_path):
    """stock-web imports spring-framework-bom 5.3.39 in its own dependencyManagement; the recipes raise it to
    7.0.11 before the upgrade. The Boot BOM imports that BOM itself, so the project's import goes (with the block
    it leaves empty) and every Spring Framework jar is the Boot BOM's version (measured in the war)."""
    root, res, _asis, _s = upgrade(REACTOR, tmp_path, spring=RECIPE_SPRING)
    web = root / WEB / "pom.xml"
    text = web.read_text(encoding="utf-8")
    assert "spring-framework-bom" not in text and "<dependencyManagement>" not in text
    assert res.counts["newer_pins_kept"] == 0


# ---------------------------------------------------------------------------------------------------------------
# fw-upgrade-decorated: fw-upgrade-basic plus a page decorator filter and a servlet on *.jsp (docs/INTERFACES.md
# "v2.1z-di"; the started result is checked by hand, README of the fixture)
DECORATED = "fw-upgrade-decorated"
BOOT_PKG = "src/main/java/com/example/shop/boot"


@pytest.fixture(scope="module")
def decorated(tmp_path_factory):
    return upgrade(DECORATED, tmp_path_factory.mktemp("fwu-decorated"))


def test_decorated_gets_both_safeguards_beside_the_registrations(decorated):
    root, res, _asis, _s = decorated
    reg = (root / BOOT_PKG / "WebXmlRegistrations.java").read_text(encoding="utf-8")
    assert "new com.example.shop.web.PageDecoratorFilter()" in reg and '"*.jsp"' in reg
    keep = (root / BOOT_PKG / "KeepResponseOpenAfterForward.java").read_text(encoding="utf-8")
    assert "{@code com.example.shop.boot.WebXmlRegistrations}" in keep and "requestLogFilter, pageDecorator" in keep
    jsp = (root / BOOT_PKG / "JspServletMappingForProject.java").read_text(encoding="utf-8")
    assert "lets the project's servlet jspFront take *.jsp" in jsp
    assert (root / "src/main/webapp/META-INF/context.xml").read_text(encoding="utf-8") == (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!-- Generated by sbmig: Tomcat 11 finishes the response after a forward; a filter that writes after the "
        "chain (a page decorator) would send an empty page. -->\n"
        '<Context suspendWrappedResponseAfterForward="false"/>\n')
    assert what(res, "WEB_FOLLOWUP") == ["single-dispatcher", "keep-open-written: requestLogFilter, pageDecorator",
                                         "context-xml-written", "jsp-mapping-written: jspFront, *.jsp"]
    assert res.counts["registrations"] == 4
