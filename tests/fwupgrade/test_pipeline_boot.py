"""Upgrade a small classic project on the stand-in framework 1.0.0, apply the edits, build it offline and start it.

Scenarios of docs/FW-UPGRADE.md section 13: U1 end to end (the pipeline with the real facts of
`sbmig.loop.upgrade.build_facts`: the target version from the local repository, the Spring Boot 4.1.0 BOM read by
`sbmig.build.boot_bom`), U3 (a literal password stays in its bean and reaches no file the upgrade wrote) and U4 (a
core bean with an extra property is kept and wins over the auto-configuration). The edits are written by
`sbmig.loop.upgrade.apply_edits`, the build and the start are `tests/fwupgrade/standin.py`.

Integration: skipped with a reason when Maven, a JDK 21, the stand-in 2.0.0 (`fixtures/libs/install.sh`) or a
Spring Boot 4.1.0 artifact is missing from the local repository. `org.jboss:jboss-vfs` (the runtime dependency of
the rules) gets no version from `upgrade.versions`: when the local repository holds it the newest local release is
added, else the pipeline names it in item `RUNTIME_DEPENDENCY` instead of adding it; the build stays offline. The web starter is the one
`layout.starter_by_case` gives (`spring-boot-starter-webmvc`, present locally)."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.build import boot_bom
from sbmig.build.boot_bom import (
    load_boot_bom_facts as REAL_BOM_FACTS,  # imported before the root conftest stubs it
)
from sbmig.core.config import load_config
from sbmig.fwupgrade.model import UpgradeOptions
from sbmig.fwupgrade.pipeline import check_result, upgradable_summary, upgrade_project
from sbmig.fwupgrade.rules import load_rules
from sbmig.loop.upgrade import apply_edits, build_facts
from tests.fwupgrade.standin import LOCAL_REPO, build, ensure_installed, start
from tests.fwupgrade.test_pipeline import (
    BEANS,
    CORE,
    CORE_BEANS,
    DAO_BEANS,
    DECL,
    FW,
    JSON,
    MVC,
    PASSWORD,
    QUERY_BEANS,
    context,
    datasource,
    servlet,
    web_xml,
    write,
)

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]
H2 = {"db.driver": "org.h2.Driver", "db.url": "jdbc:h2:mem:upgraded;DB_CLOSE_DELAY=-1", "db.user": "sa",
      "db.password": ""}


def core_match(g: str, a: str) -> bool:
    return a == CORE


def classic_pom() -> str:
    """The as-is pom of a classic war on the stand-in 1.0.0, with two versions the Boot BOM manages."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <groupId>com.example.shop</groupId>
    <artifactId>classic-shop</artifactId>
    <version>1.0.0</version>
    <packaging>war</packaging>
    <properties>
        <example-fw.version>1.0.0</example-fw.version>
    </properties>
    <dependencies>
        <dependency>
            <groupId>{FW}</groupId>
            <artifactId>{CORE}</artifactId>
            <version>${{example-fw.version}}</version>
        </dependency>
        <dependency>
            <groupId>org.springframework</groupId>
            <artifactId>spring-webmvc</artifactId>
            <version>6.1.21</version>
        </dependency>
        <dependency>
            <groupId>com.h2database</groupId>
            <artifactId>h2</artifactId>
            <version>1.4.200</version>
            <scope>runtime</scope>
        </dependency>
    </dependencies>
</project>
"""


def write_classic(root: Path, *, ds: str | None = None, core: str = CORE_BEANS) -> Path:
    write(root, "pom.xml", classic_pom())
    write(root, "src/main/webapp/WEB-INF/web.xml", web_xml(servlet("action", "*.mvc") + servlet("json", "*.json")))
    write(root, "src/main/webapp/WEB-INF/action-servlet.xml", MVC)
    write(root, "src/main/webapp/WEB-INF/json-servlet.xml", JSON)
    write(root, "src/main/webapp/WEB-INF/jsp/list.jsp", "<html><body>orders</body></html>\n")
    write(root, "src/main/resources/applicationContext.xml",
          context(core, ds if ds is not None else datasource(), QUERY_BEANS, DAO_BEANS))
    write(root, "src/main/resources/service/order-service.xml", "<service/>\n")
    write(root, "src/main/java/com/example/shop/web/OrderService.java",
          "package com.example.shop.web;\n\npublic class OrderService {\n    public String name() {\n"
          "        return \"orders\";\n    }\n}\n")
    return root


@pytest.fixture(scope="module")
def tools():
    return ensure_installed()


@pytest.fixture(autouse=True)
def real_bom(monkeypatch):
    """The real Boot BOM reader (the root conftest replaces it by a stub that knows nothing)."""
    monkeypatch.setattr(boot_bom, "load_boot_bom_facts", REAL_BOM_FACTS)


def _cfg(tmp_path: Path):
    cfg = load_config(REPO_ROOT / "config" / "artifacts.local-e2e.yml", repo_root=REPO_ROOT)
    cfg.framework.artifacts = [CORE]
    cfg.build.local_repo = str(LOCAL_REPO)
    cfg.upgrade.versions = {"org.jboss:jboss-vfs": ""}
    return cfg


class LocalLookup:
    """Lists the versions of an artifact that the local repository holds (the stand-in is installed locally only;
    the run's RepositoryLookup reads the local repository too, the test suite replaces it by an offline stub)."""

    def versions(self, g: str, a: str) -> list[str]:
        from sbmig.build.repo_versions import parse_version
        d = LOCAL_REPO.joinpath(*g.split("."), a)
        found = [v.name for v in d.iterdir() if (v / f"{a}-{v.name}.pom").is_file()] if d.is_dir() else []
        return sorted(found, key=parse_version)


def upgrade(root: Path, tmp_path: Path):
    """The intake's sequence without the orchestrator: facts, pipeline, border check, apply."""
    cfg = _cfg(tmp_path)
    rules = load_rules("Example", cfg.upgrade.overlay())
    summary = upgradable_summary(root, rules, core_match)
    assert summary.upgradable, summary.reason
    facts = build_facts(cfg, LocalLookup(), summary, rules, LOCAL_REPO)
    if facts.problem:
        pytest.skip(f"the upgrade facts are not available here: {facts.problem}")
    if facts.bom_managed == 0:
        pytest.skip("the Spring Boot 4.1.0 BOM could not be read from the local repository")
    assert facts.target == "2.0.0" and facts.pom.web_starter[1] == "spring-boot-starter-webmvc"
    res = upgrade_project(root, rules, UpgradeOptions(framework="Example", core_match=core_match, facts=facts.pom))
    assert res.upgraded and res.errors == [], res.errors
    assert check_result(root, res) == []
    ap = apply_edits(root, res.edits, tmp_path / "aside", tmp_path / "apply.json")
    ap.finish()
    return res


def test_classic_war_builds_and_starts(tools, tmp_path):
    root = write_classic(tmp_path / "shop")
    res = upgrade(root, tmp_path)
    assert res.counts["managed_versions"] >= 2                  # spring-webmvc and h2 versions left to the BOM
    vfs = LocalLookup().versions("org.jboss", "jboss-vfs")
    if vfs:                                                     # in the local repository: added with its version
        assert f"<version>{vfs[-1]}</version>" in (root / "pom.xml").read_text()
    else:                                                       # nowhere: named, not added
        assert any(i.code == "RUNTIME_DEPENDENCY" and "jboss-vfs" in i.what for i in res.items)
    assert not (root / "src/main/webapp/WEB-INF/web.xml").exists()
    assert not (root / "src/main/webapp/WEB-INF/action-servlet.xml").exists()
    assert not (root / "src/main/webapp/WEB-INF/json-servlet.xml").exists()
    ctx = (root / "src/main/resources/applicationContext.xml").read_text()
    assert '<alias name="dataSource" alias="shopDataSource"/>' in ctx and "shopDao" in ctx
    props = (root / "src/main/resources/application.properties").read_text()
    for line in ("spring.datasource.url=${db.url}", "example.web.mvc.url-pattern=*.mvc",
                 "example.web.json.url-pattern=*.json", "spring.mvc.view.prefix=/WEB-INF/jsp/"):
        assert line in props
    built = build(root, tools=tools)
    assert list((root / "target").glob("*.war")), "no war after the build"
    out = start(built, H2)
    assert out.ok, f"{out.error}\n{out.log[-4000:]}"
    assert out.app_class == "com.example.shop.boot.ClassicShopApplication"
    assert out.cls("cacheManager") == f"{FW}.cache.ExampleEhCacheManager"
    assert out.cls("serviceManager") == f"{FW}.service.ExampleServiceManagerImpl"
    assert out.cls("queryManager") == f"{FW}.query.ExampleQueryManagerImpl"      # a DataSource exists
    assert out.ref("shopDao", "dataSource") == "dataSource" and out.ref("shopDao", "queryManager") == "queryManager"
    assert out.cls("transactionManager") == f"{FW}.tx.ExampleDataSourceTransactionManager"
    assert out.env["example.web.mvc.url-pattern"] == "*.mvc" and out.env["example.web.json.url-pattern"] == "*.json"
    assert out.env["spring.mvc.view.prefix"] == "/WEB-INF/jsp/"
    patterns = {p for m in out.mappings.values() for p in m}
    assert any(p.endswith("*.mvc") for p in patterns) and any(p.endswith("*.json") for p in patterns)


def test_a_kept_core_bean_wins_and_the_context_starts(tools, tmp_path):
    core = CORE_BEANS.replace(
        f'<bean id="cacheManager" class="{FW}.cache.ExampleEhCacheManager"/>',
        f'<bean id="cacheManager" class="{FW}.cache.ExampleJCSCacheManager">\n'
        '    <property name="configLocation" value="cache/shop.ccf"/>\n  </bean>')
    root = write_classic(tmp_path / "shop", core=core)
    res = upgrade(root, tmp_path)
    assert any(i.code == "CORE_BEAN_KEPT" and "cacheManager" in i.what for i in res.items)
    out = start(build(root, tools=tools), H2)
    assert out.ok, f"{out.error}\n{out.log[-4000:]}"
    assert out.cls("cacheManager") == f"{FW}.cache.ExampleJCSCacheManager"
    assert out.value("cacheManager", "configLocation") == "cache/shop.ccf"
    assert out.ref("serviceManager", "cacheManager") == "cacheManager"


def test_a_placeholder_location_is_resolved_by_boot(tools, tmp_path):
    """`classpath:conf/${app.env}/extra-context.xml` in contextConfigLocation
    is imported as written; Spring Boot resolves the placeholder and the bean of that file exists."""
    from tests.fwupgrade.test_pipeline import LISTENER
    root = write_classic(tmp_path / "shop")
    loc = "classpath:applicationContext.xml classpath:conf/${app.env}/extra-context.xml"
    write(root, "src/main/webapp/WEB-INF/web.xml",
          web_xml(LISTENER.format(loc=loc) + servlet("action", "*.mvc") + servlet("json", "*.json")))
    write(root, "src/main/resources/conf/prod/extra-context.xml",
          context('  <bean id="extraService" class="com.example.shop.web.OrderService"/>\n'))
    res = upgrade(root, tmp_path)
    assert any(i.what == "placeholder-location: contextConfigLocation" for i in res.items)
    out = start(build(root, tools=tools), {**H2, "app.env": "prod"})
    assert out.ok, f"{out.error}\n{out.log[-4000:]}"
    assert out.cls("extraService") == "com.example.shop.web.OrderService"
    assert out.cls("serviceManager") == f"{FW}.service.ExampleServiceManagerImpl"


def test_an_own_spring_bom_import_gives_way_to_the_boot_bom(tools, tmp_path, monkeypatch):
    """An own BOM import at pipeline level (docs/FW-UPGRADE.md section 4, P4): the pom imports `spring-framework-bom` 6.1.21 in
    its own management and declares `spring-webmvc` without a version. With `PomFacts.bom_imports` filled by
    `build_facts` the exact rule applies (not the group-id estimate): the import goes, every Spring Framework jar
    on the built classpath has the Boot BOM's version, and the application starts."""
    from sbmig.fwupgrade import pomplan
    root = write_classic(tmp_path / "shop")
    pom_text = classic_pom().replace(
        "<artifactId>spring-webmvc</artifactId>\n            <version>6.1.21</version>",
        "<artifactId>spring-webmvc</artifactId>").replace(
        "    <dependencies>\n        <dependency>\n            <groupId>com.example.fw",
        "    <dependencyManagement>\n        <dependencies>\n            <dependency>\n"
        "                <groupId>org.springframework</groupId>\n"
        "                <artifactId>spring-framework-bom</artifactId>\n"
        "                <version>6.1.21</version>\n                <type>pom</type>\n"
        "                <scope>import</scope>\n            </dependency>\n        </dependencies>\n"
        "    </dependencyManagement>\n    <dependencies>\n        <dependency>\n            <groupId>com.example.fw", 1)
    assert "spring-framework-bom" in pom_text and "<version>6.1.21</version>\n        </dependency>" not in pom_text
    write(root, "pom.xml", pom_text)
    cfg = _cfg(tmp_path)
    rules = load_rules("Example", cfg.upgrade.overlay())
    facts = build_facts(cfg, LocalLookup(), upgradable_summary(root, rules, core_match), rules, LOCAL_REPO)
    if facts.problem or facts.bom_managed == 0:
        pytest.skip(f"the upgrade facts are not available here: {facts.problem or 'no Boot BOM'}")
    spring = (facts.pom.bom_imports or {}).get("org.springframework:spring-framework-bom")
    assert spring, "bom_imports was not filled: the estimate would decide"
    estimate = []
    real_covered = pomplan._covered_bom

    def covered(c, g, a):
        estimate.append(getattr(c.facts, "bom_imports", None) is None)
        return real_covered(c, g, a)
    monkeypatch.setattr(pomplan, "_covered_bom", covered)
    res = upgrade_project(root, rules, UpgradeOptions(framework="Example", core_match=core_match, facts=facts.pom))
    assert res.upgraded and res.errors == [] and check_result(root, res) == []
    assert estimate == [False]                                    # the exact rule, through bom_imports
    apply_edits(root, res.edits, tmp_path / "aside", tmp_path / "apply.json").finish()
    assert "spring-framework-bom" not in (root / "pom.xml").read_text()
    built = build(root, tools=tools)
    jars = sorted({p.rsplit("/", 1)[-1] for p in built.classpath
                   if "/org/springframework/spring-" in p.replace("\\", "/") and "boot" not in p})
    assert jars and all(j.endswith(f"-{spring}.jar") for j in jars), jars
    out = start(built, H2)
    assert out.ok, f"{out.error}\n{out.log[-4000:]}"


def test_a_boot_style_module_on_the_boot_line_keeps_answering_its_mvc_pages(tools, tmp_path):
    """A Spring Boot application already on the framework's Boot line meets a newer release: the pipeline writes
    no switch-off (both shapes are on by default there, docs/FW-UPGRADE.md section 5.1), and the started
    application still maps its `*.mvc` addresses to the framework's controller. Only 2.0.0 of the stand-in exists locally, so the pipeline plans 2.0.1 and
    the pom is set back to 2.0.0 for the build: what is checked is the module's own configuration."""
    from tests.fwupgrade.standin import write_war_project
    root = write_war_project(tmp_path / "boot", app_properties={"example.web.mvc.url-pattern": "*.mvc"})
    cfg = _cfg(tmp_path)
    rules = load_rules("Example", {**cfg.upgrade.overlay(), "upgrade": {**cfg.upgrade.overlay().get("upgrade", {}),
                                                                       "version": "2.0.1"}})
    summary = upgradable_summary(root, rules, core_match)
    assert summary.upgradable, summary.reason
    facts = build_facts(cfg, LocalLookup(), summary, rules, LOCAL_REPO)
    if facts.pom is None or facts.bom_managed == 0:
        pytest.skip(f"the upgrade facts are not available here: {facts.problem or 'no Boot BOM'}")
    import dataclasses
    pf = dataclasses.replace(facts.pom, target_version="2.0.1", published=lambda g, a: True)
    res = upgrade_project(root, rules, UpgradeOptions(framework="Example", core_match=core_match, facts=pf))
    assert res.errors == [] and check_result(root, res) == []
    assert not any((i.what or "").startswith("shape-may-open") for i in res.items)
    apply_edits(root, res.edits, tmp_path / "aside", tmp_path / "apply.json").finish()
    props_text = (root / "src/main/resources/application.properties").read_text()
    assert "example.web.mvc.enabled=false" not in props_text and "example.web.json.enabled=false" not in props_text
    pom_path = root / "pom.xml"
    pom_path.write_text(pom_path.read_text().replace("<version>2.0.1</version>", "<version>2.0.0</version>"))
    out = start(build(root, tools=tools), {})
    assert out.ok, f"{out.error}\n{out.log[-4000:]}"
    # the framework's handler mapping still maps the module's *.mvc addresses to its controller
    mvc = {p: h for p, h in out.mappings.get("exampleHandlerMapping", {}).items() if p.endswith("*.mvc")}
    assert mvc and set(mvc.values()) == {"exampleSimpleController"}, out.mappings


DBCP1 = ('        <dependency>\n            <groupId>commons-dbcp</groupId>\n            <artifactId>commons-dbcp</artifactId>\n'
         '            <version>1.4</version>\n        </dependency>\n')
OLD_POOL = "org.apache.commons.dbcp.BasicDataSource"
HELLO_JAVA = """package com.example.shop.web;
import jakarta.servlet.http.*;
import org.springframework.web.servlet.ModelAndView;
public class HelloController implements org.springframework.web.servlet.mvc.Controller {
    public ModelAndView handleRequest(HttpServletRequest q, HttpServletResponse r) throws Exception {
        r.setContentType("text/plain"); r.getWriter().write("hello"); return null;
    }
}
"""
REP = (DECL + BEANS
       + '  <bean id="urlMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
       + '    <property name="mappings"><props><prop key="/hello.do">helloController</prop></props></property>\n'
       + "  </bean>\n  <bean id=\"helloController\" class=\"com.example.shop.web.HelloController\"/>\n</beans>\n")
SHOP_DAO = f'  <bean id="shopDao" class="{FW}.dao.ExampleJdbcDao"><property name="dataSource" ref="shopDataSource"/></bean>\n'


def _with_dbcp1(pom_text: str) -> str:
    return pom_text.replace("    </dependencies>", DBCP1 + "    </dependencies>", 1)


def test_a_pool_family_across_two_modules_is_left_alone_and_starts(tools, tmp_path):
    """A jar module holds the abstract pool parent, the war's context imports it and defines the child: the pool
    class is never renamed (docs/FW-UPGRADE.md section 7), so the family keeps its classes and properties and the
    application starts."""
    root = tmp_path / "xmod"
    write(root, "pom.xml", '<?xml version="1.0"?>\n<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0'
          "</modelVersion><groupId>com.example.shop</groupId><artifactId>shop-parent</artifactId><version>1.0.0"
          "</version><packaging>pom</packaging><modules><module>common</module><module>web</module></modules>"
          "</project>\n")
    write(root, "common/pom.xml", '<?xml version="1.0"?>\n<project xmlns="http://maven.apache.org/POM/4.0.0">'
          "<modelVersion>4.0.0</modelVersion><parent><groupId>com.example.shop</groupId><artifactId>shop-parent"
          "</artifactId><version>1.0.0</version></parent><artifactId>shop-common</artifactId><packaging>jar"
          f"</packaging><dependencies><dependency><groupId>{FW}</groupId><artifactId>{CORE}</artifactId>"
          "<version>1.0.0</version></dependency><dependency><groupId>commons-dbcp</groupId><artifactId>commons-dbcp"
          "</artifactId><version>1.4</version></dependency></dependencies></project>\n")
    write(root, "common/src/main/resources/common-ds.xml", DECL + BEANS
          + f'  <bean id="basePool" abstract="true" class="{OLD_POOL}" destroy-method="close">\n'
          + '    <property name="driverClassName" value="${db.driver}"/>\n'
          + '    <property name="url" value="${db.url}"/>\n    <property name="maxActive" value="5"/>\n  </bean>\n'
          + "</beans>\n")
    wpom = classic_pom().replace("<modelVersion>4.0.0</modelVersion>",
                                 "<modelVersion>4.0.0</modelVersion>\n    <parent><groupId>com.example.shop</groupId>"
                                 "<artifactId>shop-parent</artifactId><version>1.0.0</version></parent>", 1)
    wpom = wpom.replace("<groupId>com.example.shop</groupId>\n    <artifactId>classic-shop</artifactId>\n"
                        "    <version>1.0.0</version>", "<artifactId>shop-web</artifactId>", 1)
    wpom = wpom.replace("    </dependencies>", "        <dependency><groupId>com.example.shop</groupId>"
                        "<artifactId>shop-common</artifactId><version>1.0.0</version></dependency>\n"
                        "    </dependencies>", 1)
    write(root, "web/pom.xml", wpom)
    write(root, "web/src/main/webapp/WEB-INF/web.xml", web_xml(servlet("action", "*.mvc")))
    write(root, "web/src/main/webapp/WEB-INF/action-servlet.xml", MVC)
    write(root, "web/src/main/resources/applicationContext.xml", DECL + BEANS
          + '  <import resource="classpath:common-ds.xml"/>\n' + CORE_BEANS
          + '  <bean id="shopDataSource" parent="basePool">\n    <property name="maxActive" value="9"/>\n  </bean>\n'
          + SHOP_DAO + "</beans>\n")
    res = upgrade(root, tmp_path)
    assert OLD_POOL in (root / "common/src/main/resources/common-ds.xml").read_text()
    ctx = (root / "web/src/main/resources/applicationContext.xml").read_text()
    assert 'name="maxActive" value="9"' in ctx
    out = start(build(root, module="web", tools=tools), H2)
    assert out.ok, f"{out.error}\n{out.log[-4000:]}"
    assert out.cls("shopDataSource") == OLD_POOL


POOL_MAX = '    <property name="maxActive" value="5"/>\n'
CTX_NS = (DECL + '<beans xmlns="http://www.springframework.org/schema/beans" '
          'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
          'xsi:schemaLocation="http://www.springframework.org/schema/beans '
          'https://www.springframework.org/schema/beans/spring-beans.xsd">\n')
POOL_CHILD = CTX_NS + '  <bean id="reportDs" parent="shopDataSource">\n    <property name="maxActive" value="3"/>\n  </bean>\n</beans>\n'


def test_a_carried_file_that_reads_the_pool_keeps_its_old_class_and_starts(tools, tmp_path):
    """A carried dispatcher file reads the kept pool through `MethodInvokingFactoryBean` (`getMaxActive`): the
    pool keeps its old class, its library is declared, the application starts and the carried address answers."""
    root = tmp_path / "invoke"
    write(root, "pom.xml", _with_dbcp1(classic_pom()))
    write(root, "src/main/webapp/WEB-INF/web.xml", web_xml(servlet("action", "*.mvc") + servlet("rep", "*.do")))
    write(root, "src/main/webapp/WEB-INF/action-servlet.xml", MVC)
    write(root, "src/main/webapp/WEB-INF/rep-servlet.xml", REP.replace("</beans>",
          '  <bean id="poolMax" class="org.springframework.beans.factory.config.MethodInvokingFactoryBean">\n'
          '    <property name="targetObject" ref="shopDataSource"/><property name="targetMethod" value="getMaxActive"/>\n'
          "  </bean>\n</beans>"))
    write(root, "src/main/java/com/example/shop/web/HelloController.java", HELLO_JAVA)
    write(root, "src/main/resources/applicationContext.xml", DECL + BEANS + CORE_BEANS
          + datasource(extra=POOL_MAX) + SHOP_DAO + "</beans>\n")
    upgrade(root, tmp_path)
    assert OLD_POOL in (root / "src/main/resources/applicationContext.xml").read_text()
    assert "commons-dbcp2" not in (root / "pom.xml").read_text()
    out = start(build(root, tools=tools), H2, requests=["/hello.do"])
    assert out.ok, f"{out.error}\n{out.log[-4000:]}"
    assert out.cls("shopDataSource") == OLD_POOL and out.http["/hello.do"]["status"] == 200, out.http


def test_a_child_in_a_resource_folder_the_pom_adds_keeps_the_pool_and_starts(tools, tmp_path):
    """The child bean (`parent=shopDataSource`, `maxActive`) lives in `src/main/config`, a resource folder the pom
    adds; the datasource is kept (a literal password). Nothing is renamed and the application starts."""
    root = tmp_path / "resdir"
    pom_text = _with_dbcp1(classic_pom()).replace("</project>", "    <build><resources><resource><directory>"
                                                  "src/main/resources</directory></resource><resource><directory>"
                                                  "src/main/config</directory></resource></resources></build>\n"
                                                  "</project>", 1)
    write(root, "pom.xml", pom_text)
    write(root, "src/main/webapp/WEB-INF/web.xml", web_xml(servlet("action", "*.mvc")))
    write(root, "src/main/webapp/WEB-INF/action-servlet.xml", MVC)
    write(root, "src/main/config/pool-child.xml", POOL_CHILD)
    write(root, "src/main/resources/applicationContext.xml", DECL + BEANS + '  <import resource="classpath:pool-child.xml"/>\n'
          + CORE_BEANS + datasource(password="pw", extra=POOL_MAX) + SHOP_DAO + "</beans>\n")
    upgrade(root, tmp_path)
    assert OLD_POOL in (root / "src/main/resources/applicationContext.xml").read_text()
    assert 'name="maxActive"' in (root / "src/main/config/pool-child.xml").read_text()
    out = start(build(root, tools=tools), H2)
    assert out.ok, f"{out.error}\n{out.log[-4000:]}"
    assert out.cls("reportDs") == OLD_POOL


def test_an_undeclared_old_pool_library_is_added_and_the_application_starts(tools, tmp_path):
    """The XML uses the old pool class but no pom declares `commons-dbcp` (the old framework brought it): the pom
    plan adds the library with a looked-up version (docs/FW-UPGRADE.md section 7, P7) and the application starts."""
    root = tmp_path / "undeclared"
    write(root, "pom.xml", classic_pom())
    write(root, "src/main/webapp/WEB-INF/web.xml", web_xml(servlet("action", "*.mvc")))
    write(root, "src/main/webapp/WEB-INF/action-servlet.xml", MVC)
    write(root, "src/main/resources/applicationContext.xml", DECL + BEANS + CORE_BEANS
          + datasource(password="pw", extra=POOL_MAX) + SHOP_DAO + "</beans>\n")
    res = upgrade(root, tmp_path)
    pom_after = (root / "pom.xml").read_text()
    if "<artifactId>commons-dbcp</artifactId>" not in pom_after:
        assert any(i.code == "RUNTIME_DEPENDENCY" and "commons-dbcp:commons-dbcp" in i.what for i in res.items)
        pytest.skip("commons-dbcp has no release in the local repository here")
    assert "<version>" in pom_after.split("<artifactId>commons-dbcp</artifactId>", 1)[1].split("</dependency>", 1)[0]
    out = start(build(root, tools=tools), H2)
    assert out.ok, f"{out.error}\n{out.log[-4000:]}"
    assert out.cls("shopDataSource") == OLD_POOL


def test_a_datasource_named_by_spel_in_a_carried_file_stays_and_starts(tools, tmp_path):
    """`#{shopDataSource.url}` in a carried dispatcher file keeps the datasource in the XML (a Hikari pool has no
    `url`), and the application starts (docs/FW-UPGRADE.md section 6.3)."""
    root = tmp_path / "ds6"
    write(root, "pom.xml", _with_dbcp1(classic_pom()))
    write(root, "src/main/webapp/WEB-INF/web.xml", web_xml(servlet("action", "*.mvc") + servlet("rep", "*.do")))
    write(root, "src/main/webapp/WEB-INF/action-servlet.xml", MVC)
    write(root, "src/main/webapp/WEB-INF/rep-servlet.xml", REP.replace("</beans>",
          '  <bean id="dbInfo" class="java.lang.StringBuilder"><constructor-arg value="#{shopDataSource.url}"/>'
          "</bean>\n</beans>"))
    write(root, "src/main/java/com/example/shop/web/HelloController.java", HELLO_JAVA)
    write(root, "src/main/resources/applicationContext.xml", DECL + BEANS + CORE_BEANS
          + datasource(extra='    <property name="maxActive" value="5"/>\n') + SHOP_DAO + "</beans>\n")
    upgrade(root, tmp_path)
    assert 'id="shopDataSource"' in (root / "src/main/resources/applicationContext.xml").read_text()
    out = start(build(root, tools=tools), H2, requests=["/hello.do"])
    assert out.ok, f"{out.error}\n{out.log[-4000:]}"
    assert out.http["/hello.do"]["status"] == 200, out.http


def test_the_literal_password_is_in_no_file_the_upgrade_wrote(tools, tmp_path):
    root = write_classic(tmp_path / "shop", ds=datasource(password=PASSWORD))
    res = upgrade(root, tmp_path)
    assert any(i.code == "DATASOURCE_KEPT" for i in res.items)
    own = "src/main/resources/applicationContext.xml"
    for e in res.edits:
        for rel in (e.path, e.dest):
            if rel and rel != own and (root / rel).is_file():
                assert PASSWORD.encode() not in (root / rel).read_bytes(), rel
    assert PASSWORD not in repr([res.items, res.counts, res.errors, res.kept_xml, res.reason])
    build(root, tools=tools)
    for f in (root / "target").rglob("*"):
        if f.is_file() and f.suffix in (".properties", ".class", ".java"):
            assert PASSWORD.encode() not in f.read_bytes(), f


# A reactor project `ra`: a war with the
# framework 1.0.0, javax sources (a filter and a listener), WEB-INF context files and an import of a jar module.
RA = {
    ".gitignore": """local/
""",
    "local/notes.txt": """owner notes
""",
    "pom.xml": """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <groupId>com.example.shop</groupId>
    <artifactId>shop-parent</artifactId>
    <version>1.0.0</version>
    <packaging>pom</packaging>
    <modules>
        <module>shop-core</module>
        <module>shop-web</module>
    </modules>
    <properties>
        <maven.compiler.source>1.8</maven.compiler.source>
        <maven.compiler.target>1.8</maven.compiler.target>
        <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
        <spring.version>5.3.39</spring.version>
        <fw.version>1.0.0</fw.version>
    </properties>
    <dependencyManagement>
        <dependencies>
            <dependency>
                <groupId>com.example.fw</groupId>
                <artifactId>example-fw-core</artifactId>
                <version>${fw.version}</version>
            </dependency>
            <dependency>
                <groupId>com.example.shop</groupId>
                <artifactId>shop-core</artifactId>
                <version>${project.version}</version>
            </dependency>
        </dependencies>
    </dependencyManagement>
</project>
""",
    "shop-core/pom.xml": """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <parent>
        <groupId>com.example.shop</groupId>
        <artifactId>shop-parent</artifactId>
        <version>1.0.0</version>
    </parent>
    <artifactId>shop-core</artifactId>
    <packaging>jar</packaging>
    <dependencies>
        <dependency>
            <groupId>com.example.fw</groupId>
            <artifactId>example-fw-core</artifactId>
        </dependency>
        <dependency>
            <groupId>org.springframework</groupId>
            <artifactId>spring-context</artifactId>
            <version>${spring.version}</version>
        </dependency>
    </dependencies>
</project>
""",
    "shop-core/src/main/java/com/example/shop/core/PriceRule.java": """package com.example.shop.core;

import com.example.fw.core.FwStrings;

public class PriceRule {
    private String currency = "KRW";
    public String label(String v) { return currency + FwStrings.defaultIfBlank(v, "0"); }
    public void setCurrency(String c) { this.currency = c; }
    public String getCurrency() { return currency; }
}
""",
    "shop-core/src/main/resources/core-context.xml": """<?xml version="1.0" encoding="UTF-8"?>
<beans xmlns="http://www.springframework.org/schema/beans"
       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
       xsi:schemaLocation="http://www.springframework.org/schema/beans http://www.springframework.org/schema/beans/spring-beans-3.0.xsd">
    <bean id="priceRule" class="com.example.shop.core.PriceRule">
        <property name="currency" value="USD"/>
    </bean>
    <bean id="priceHolder" class="java.util.ArrayList">
        <constructor-arg><list><ref local="priceRule"/></list></constructor-arg>
    </bean>
</beans>
""",
    "shop-web/pom.xml": """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <parent>
        <groupId>com.example.shop</groupId>
        <artifactId>shop-parent</artifactId>
        <version>1.0.0</version>
    </parent>
    <artifactId>shop-web</artifactId>
    <packaging>war</packaging>
    <dependencies>
        <dependency>
            <groupId>com.example.shop</groupId>
            <artifactId>shop-core</artifactId>
        </dependency>
        <dependency>
            <groupId>com.example.fw</groupId>
            <artifactId>example-fw-core</artifactId>
        </dependency>
        <dependency>
            <groupId>org.springframework</groupId>
            <artifactId>spring-webmvc</artifactId>
            <version>${spring.version}</version>
        </dependency>
        <dependency>
            <groupId>org.springframework</groupId>
            <artifactId>spring-jdbc</artifactId>
            <version>${spring.version}</version>
        </dependency>
        <dependency>
            <groupId>javax.servlet</groupId>
            <artifactId>javax.servlet-api</artifactId>
            <version>3.1.0</version>
            <scope>provided</scope>
        </dependency>
        <dependency>
            <groupId>javax.servlet</groupId>
            <artifactId>jstl</artifactId>
            <version>1.2</version>
        </dependency>
        <dependency>
            <groupId>commons-dbcp</groupId>
            <artifactId>commons-dbcp</artifactId>
            <version>1.4</version>
        </dependency>
        <dependency>
            <groupId>com.h2database</groupId>
            <artifactId>h2</artifactId>
            <version>1.4.200</version>
            <scope>runtime</scope>
        </dependency>
    </dependencies>
    <build>
        <finalName>shop-web</finalName>
        <plugins>
            <plugin>
                <groupId>org.apache.maven.plugins</groupId>
                <artifactId>maven-war-plugin</artifactId>
                <version>2.6</version>
            </plugin>
        </plugins>
    </build>
</project>
""",
    "shop-web/src/main/java/com/example/shop/web/AppStartupListener.java": """package com.example.shop.web;

import javax.servlet.ServletContextEvent;
import javax.servlet.ServletContextListener;

/** Records in the servlet context that the application started. */
public class AppStartupListener implements ServletContextListener {

    public static final String STARTED = "orderWeb.started";

    @Override
    public void contextInitialized(ServletContextEvent event) {
        event.getServletContext().setAttribute(STARTED, Boolean.TRUE);
    }

    @Override
    public void contextDestroyed(ServletContextEvent event) {
        event.getServletContext().removeAttribute(STARTED);
    }
}
""",
    "shop-web/src/main/java/com/example/shop/web/RequestLogFilter.java": """package com.example.shop.web;

import java.io.IOException;

import javax.servlet.Filter;
import javax.servlet.FilterChain;
import javax.servlet.FilterConfig;
import javax.servlet.ServletException;
import javax.servlet.ServletRequest;
import javax.servlet.ServletResponse;
import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

/** Marks every page answer so that a request shows which filter chain served it. */
public class RequestLogFilter implements Filter {

    public static final String HEADER = "X-Order-Web";

    @Override
    public void init(FilterConfig filterConfig) throws ServletException {
    }

    @Override
    public void doFilter(ServletRequest request, ServletResponse response, FilterChain chain)
            throws IOException, ServletException {
        if (request instanceof HttpServletRequest && response instanceof HttpServletResponse) {
            ((HttpServletResponse) response).setHeader(HEADER, ((HttpServletRequest) request).getServletPath());
        }
        chain.doFilter(request, response);
    }

    @Override
    public void destroy() {
    }
}
""",
    "shop-web/src/main/resources/query/order.example_sql": """<?xml version="1.0" encoding="UTF-8"?>
<queryMap name="order">
    <query id="findOrders"><![CDATA[
        SELECT ORDER_NO, ITEM_NAME, AMOUNT FROM SHOP_ORDER WHERE STATUS = #status#
    ]]></query>
</queryMap>
""",
    "shop-web/src/main/resources/service/order-service.xml": """<?xml version="1.0" encoding="UTF-8"?>
<service name="order">
    <transaction id="SH1A10">
        <activity name="findOrders" class="query" key="order.findOrders"/>
    </transaction>
</service>
""",
    "shop-web/src/main/webapp/WEB-INF/action-servlet.xml": """<?xml version="1.0" encoding="UTF-8"?>
<beans xmlns="http://www.springframework.org/schema/beans"
       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
       xsi:schemaLocation="http://www.springframework.org/schema/beans http://www.springframework.org/schema/beans/spring-beans-3.0.xsd">

    <bean id="urlMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">
        <property name="mappings">
            <props>
                <prop key="/*.mvc">simpleController</prop>
            </props>
        </property>
    </bean>

    <bean id="simpleController" class="com.example.fw.mvc.ExampleSimpleController"/>

    <bean id="viewResolver" class="org.springframework.web.servlet.view.InternalResourceViewResolver">
        <property name="viewClass" value="org.springframework.web.servlet.view.JstlView"/>
        <property name="prefix" value="/WEB-INF/jsp/"/>
        <property name="suffix" value=".jsp"/>
    </bean>
</beans>
""",
    "shop-web/src/main/webapp/WEB-INF/config/dao-context.xml": """<?xml version="1.0" encoding="UTF-8"?>
<beans xmlns="http://www.springframework.org/schema/beans"
       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
       xsi:schemaLocation="http://www.springframework.org/schema/beans http://www.springframework.org/schema/beans/spring-beans-3.0.xsd">

    <!-- Data access and transactions. -->
    <bean id="shopDao" class="com.example.fw.dao.ExampleJdbcDao">
        <property name="dataSource" ref="shopDataSource"/>
        <property name="queryManager" ref="queryManager"/>
    </bean>
    <bean id="transactionManager" class="com.example.fw.tx.ExampleDataSourceTransactionManager">
        <property name="dataSource">
            <ref local="shopDataSource"/>
        </property>
    </bean>
</beans>
""",
    "shop-web/src/main/webapp/WEB-INF/config/root-context.xml": """<?xml version="1.0" encoding="UTF-8"?>
<beans xmlns="http://www.springframework.org/schema/beans"
       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
       xsi:schemaLocation="http://www.springframework.org/schema/beans http://www.springframework.org/schema/beans/spring-beans-3.0.xsd">

    <!-- Settings of the framework: db.* come from example.properties in the configuration folder. -->
    <bean class="org.springframework.beans.factory.config.PropertyPlaceholderConfigurer">
        <property name="location" value="file:${CONFIG_PATH}/example.properties"/>
    </bean>

    <!-- Framework core beans (default settings). -->
    <bean id="cacheManager" class="com.example.fw.cache.ExampleEhCacheManager"/>
    <bean id="serviceLoader" class="com.example.fw.service.ExampleServiceLoader"/>
    <bean id="serviceManager" class="com.example.fw.service.ExampleServiceManagerImpl">
        <property name="cacheManager" ref="cacheManager"/>
        <property name="serviceLoader" ref="serviceLoader"/>
    </bean>
    <bean id="queryLoader" class="com.example.fw.query.ExampleQueryLoader"/>
    <bean id="queryManager" class="com.example.fw.query.ExampleQueryManagerImpl">
        <property name="cacheManager" ref="cacheManager"/>
        <property name="queryLoader" ref="queryLoader"/>
    </bean>

    <!-- Connection pool. -->
    <bean id="shopDataSource" class="org.apache.commons.dbcp.BasicDataSource" destroy-method="close">
        <property name="driverClassName" value="${db.driver}"/>
        <property name="url" value="${db.url}"/>
        <property name="username" value="${db.username}"/>
        <property name="password" value="${db.password}"/>
        <property name="maxActive" value="20"/>
        <property name="validationQuery" value="SELECT 1"/>
    </bean>


    <import resource="dao-context.xml"/>
    <import resource="classpath:core-context.xml"/>
    <!-- The project's own bean. -->
    <bean id="orderCodeFormatter" class="java.lang.StringBuilder">
        <constructor-arg value="ORD-"/>
    </bean>
</beans>
""",
    "shop-web/src/main/webapp/WEB-INF/json-servlet.xml": """<?xml version="1.0" encoding="UTF-8"?>
<beans xmlns="http://www.springframework.org/schema/beans"
       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
       xsi:schemaLocation="http://www.springframework.org/schema/beans http://www.springframework.org/schema/beans/spring-beans-3.0.xsd">

    <bean id="jsonMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">
        <property name="mappings">
            <props>
                <prop key="/*.json">jsonController</prop>
            </props>
        </property>
    </bean>

    <bean id="jsonController" class="com.example.fw.mvc.ExampleJsonController"/>

    <bean id="beanNameViewResolver" class="org.springframework.web.servlet.view.BeanNameViewResolver"/>

    <bean id="jsonView" class="org.springframework.web.servlet.view.json.MappingJackson2JsonView"/>
</beans>
""",
    "shop-web/src/main/webapp/WEB-INF/jsp/order/list.jsp": """<%@ page contentType="text/html; charset=UTF-8" pageEncoding="UTF-8" %>
<%@ taglib prefix="c" uri="http://java.sun.com/jsp/jstl/core" %>
<!DOCTYPE html>
<html>
<head>
    <title>Orders</title>
    <link rel="stylesheet" href="<c:url value='/css/shop.css'/>">
</head>
<body>
<h1>Orders</h1>
<c:set var="title" value="order list page"/>
<p class="title"><c:out value="${title}"/></p>
</body>
</html>
""",
    "shop-web/src/main/webapp/WEB-INF/web.xml": """<?xml version="1.0" encoding="UTF-8"?>
<web-app xmlns="http://xmlns.jcp.org/xml/ns/javaee"
         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         xsi:schemaLocation="http://xmlns.jcp.org/xml/ns/javaee http://xmlns.jcp.org/xml/ns/javaee/web-app_3_1.xsd"
         version="3.1">

    <display-name>shop-web</display-name>
    <context-param>
        <param-name>contextConfigLocation</param-name>
        <param-value>/WEB-INF/config/root-context.xml</param-value>
    </context-param>
    <listener>
        <listener-class>org.springframework.web.context.ContextLoaderListener</listener-class>
    </listener>

    <!-- The framework's encoding filter. -->
    <filter>
        <filter-name>encodingFilter</filter-name>
        <filter-class>com.example.fw.web.ExampleCharacterEncodingFilter</filter-class>
        <init-param>
            <param-name>encoding</param-name>
            <param-value>UTF-8</param-value>
        </init-param>
    </filter>
    <filter-mapping>
        <filter-name>encodingFilter</filter-name>
        <url-pattern>/*</url-pattern>
    </filter-mapping>

    <!-- The project's own filter. -->
    <filter>
        <filter-name>requestLogFilter</filter-name>
        <filter-class>com.example.shop.web.RequestLogFilter</filter-class>
    </filter>
    <filter-mapping>
        <filter-name>requestLogFilter</filter-name>
        <url-pattern>*.mvc</url-pattern>
    </filter-mapping>

    <listener>
        <listener-class>com.example.shop.web.AppStartupListener</listener-class>
    </listener>

    <!-- Pages: /WEB-INF/action-servlet.xml (the default context file of the servlet "action"). -->
    <servlet>
        <servlet-name>action</servlet-name>
        <servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class>
        <load-on-startup>1</load-on-startup>
    </servlet>
    <servlet-mapping>
        <servlet-name>action</servlet-name>
        <url-pattern>*.mvc</url-pattern>
    </servlet-mapping>

    <!-- JSON calls. -->
    <servlet>
        <servlet-name>json</servlet-name>
        <servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class>
        <init-param>
            <param-name>contextConfigLocation</param-name>
            <param-value>/WEB-INF/json-servlet.xml</param-value>
        </init-param>
        <load-on-startup>2</load-on-startup>
    </servlet>
    <servlet-mapping>
        <servlet-name>json</servlet-name>
        <url-pattern>*.json</url-pattern>
    </servlet-mapping>

    <session-config>
        <session-timeout>30</session-timeout>
    </session-config>
</web-app>
""",
}


# ---------------------------------------------------------------- a whole run of the reactor `ra`


def _sbmig_run(project: Path, out: Path, run_id: str, extra_yml: Path, tools) -> tuple[int, str]:
    """`sbmig run` in a child process (the test suite's stubs of the repository lookup and the Boot BOM do not
    reach it), with the stand-in's JDK 21 for Maven."""
    import os
    import subprocess
    import sys
    env = dict(os.environ, JAVA21_HOME=tools.java_home)
    cmd = [sys.executable, "-c", "from sbmig.cli import app; app()", "run", str(project), "--config",
           str(REPO_ROOT / "config" / "artifacts.local-e2e.yml"), "--config", str(extra_yml), "--out", str(out),
           "--run-id", run_id]
    cp = subprocess.run(cmd, cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=900, check=False)
    return cp.returncode, cp.stdout + cp.stderr


def test_ra_reactor_with_a_javax_filter_runs_builds_and_starts(tools, tmp_path):
    """The recipes run on the tree as uploaded and the upgrade after them: exit 0, the war builds and starts, the filter and
    the listener are registered, the mvc page (a JSTL JSP) and the json call answer 200."""
    src = tmp_path / "ra"
    for rel, text in RA.items():
        write(src, rel, text)
    yml = tmp_path / "run.yml"
    yml.write_text("framework:\n  artifacts: [\"example-fw-core\"]\n  mode: upgrade\n"
                   "upgrade:\n  min_version: \"2.0.0\"\n  xmlns_base: \"http://www.example.invalid/examplefw\"\n"
                   "  fix_loop: false\nllm:\n  provider: fake\n"
                   f"kb:\n  dir: {tmp_path / 'kb'}\n", encoding="utf-8")
    code, out = _sbmig_run(src, tmp_path / "runs", "ra", yml, tools)
    line = next((ln for ln in out.splitlines() if ln.startswith("SBMIG-RESULT")), "")
    if "has not been downloaded" in out or "in offline mode" in out:
        pytest.skip(f"the local repository lacks what the run needs: {line}")
    assert code == 0 and " build=ok " in line and "rewrite-failed" not in line, out[-4000:]
    run_dir = tmp_path / "runs" / "ra"
    project = run_dir / "project"
    import subprocess
    subjects = subprocess.run(["git", "-C", str(project), "log", "--reverse", "--format=%s"], capture_output=True,
                              text=True, check=True).stdout.splitlines()
    assert subjects[0] == "sbmig: as-is snapshot" and subjects[-1] == "upgrade: framework on Spring Boot"
    assert subjects.index("rewrite: transform.rewrite") < subjects.index("upgrade: framework on Spring Boot")
    report = __import__("json").loads((run_dir / "report.json").read_text(encoding="utf-8"))
    assert report["upgrade"]["upgraded"] is True and report["upgrade"]["to_version"] == "2.0.0"
    assert report["upgrade"]["moved"] and not any("WEB-INF/config" in r for r in report["upgrade"]["removed"])
    filt = (project / "shop-web/src/main/java/com/example/shop/web/RequestLogFilter.java").read_text()
    assert "import jakarta.servlet.Filter;" in filt                       # the recipes did their part first
    out_start = start(build(project, module="shop-web", tools=tools),
                      {"db.driver": "org.h2.Driver", "db.url": "jdbc:h2:mem:ra;DB_CLOSE_DELAY=-1",
                       "db.username": "sa", "db.password": ""},
                      requests=["/order/list.mvc", "/order/find.json"])
    assert out_start.ok, f"{out_start.error}\n{out_start.log[-4000:]}"
    assert out_start.names_of("FilterRegistrationBean") == ["requestLogFilter"]
    assert out_start.names_of("ServletListenerRegistrationBean") == ["appStartupListener"]
    assert out_start.http["/order/list.mvc"]["status"] == 200 and "Orders" in out_start.http["/order/list.mvc"]["body"]
    assert out_start.http["/order/find.json"]["status"] == 200
    assert out_start.ref("shopDao", "dataSource") == "dataSource"
    assert out_start.cls("priceHolder") == "java.util.ArrayList"           # the jar module's context still imported


SPRING_BEANS = ('<?xml version="1.0" encoding="UTF-8"?>\n<beans xmlns="http://www.springframework.org/schema/beans"\n'
                '       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\n'
                '       xsi:schemaLocation="http://www.springframework.org/schema/beans '
                'http://www.springframework.org/schema/beans/spring-beans.xsd">\n')
MVC_BEANS = ('<?xml version="1.0" encoding="UTF-8"?>\n<beans xmlns="http://www.springframework.org/schema/beans"\n'
             '       xmlns:mvc="http://www.springframework.org/schema/mvc"\n'
             '       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\n'
             '       xsi:schemaLocation="http://www.springframework.org/schema/beans '
             'http://www.springframework.org/schema/beans/spring-beans.xsd '
             'http://www.springframework.org/schema/mvc http://www.springframework.org/schema/mvc/spring-mvc.xsd">\n')


def test_ra_with_a_pattern_across_modules_a_diamond_and_mvc_elements_starts(tools, tmp_path):
    """Patterns as written, classic overriding and unreadable files on a whole run (section 6): `classpath*:spring/context-*.xml` reaching a jar module's context file
    (imported as written), two root files importing one common file (classic overriding kept), and a carried
    dispatcher file with `<mvc:annotation-driven/>` (removed; Spring Boot does that job)."""
    src = tmp_path / "ra"
    files = dict(RA)
    web = files["shop-web/src/main/webapp/WEB-INF/web.xml"].replace(
        "<param-value>/WEB-INF/config/root-context.xml</param-value>",
        "<param-value>/WEB-INF/config/root-context.xml classpath*:spring/context-*.xml</param-value>")
    files["shop-web/src/main/webapp/WEB-INF/web.xml"] = web
    files["shop-core/src/main/resources/spring/context-core.xml"] = (
        SPRING_BEANS + '    <bean id="coreSpringBean" class="java.util.ArrayList"/>\n</beans>\n')
    files["shop-web/src/main/resources/spring/context-web.xml"] = (
        SPRING_BEANS + '    <import resource="classpath:spring/common.xml"/>\n'
        '    <bean id="webSpringBean" class="java.lang.StringBuilder"/>\n</beans>\n')
    files["shop-web/src/main/resources/spring/common.xml"] = (
        SPRING_BEANS + '    <bean id="commonBean" class="java.util.HashMap"/>\n</beans>\n')
    files["shop-web/src/main/webapp/WEB-INF/config/root-context.xml"] = files[
        "shop-web/src/main/webapp/WEB-INF/config/root-context.xml"].replace(
        '<import resource="dao-context.xml"/>',
        '<import resource="dao-context.xml"/>\n    <import resource="classpath:spring/common.xml"/>')
    json_xml = files["shop-web/src/main/webapp/WEB-INF/json-servlet.xml"]
    head = json_xml[:json_xml.index("<bean ")].rsplit("<beans", 1)[0]
    body = json_xml[json_xml.index("<bean "):]
    files["shop-web/src/main/webapp/WEB-INF/json-servlet.xml"] = (
        MVC_BEANS.replace('<?xml version="1.0" encoding="UTF-8"?>\n', head) + "    <mvc:annotation-driven/>\n"
        + '    <bean id="jsonHelper" class="java.util.LinkedList"/>\n    ' + body)
    for rel, text in files.items():
        write(src, rel, text)
    yml = tmp_path / "run.yml"
    yml.write_text("framework:\n  artifacts: [\"example-fw-core\"]\n  mode: upgrade\n"
                   "upgrade:\n  min_version: \"2.0.0\"\n  fix_loop: false\nllm:\n  provider: fake\n"
                   f"kb:\n  dir: {tmp_path / 'kb'}\n", encoding="utf-8")
    code, out = _sbmig_run(src, tmp_path / "runs", "ra3", yml, tools)
    line = next((ln for ln in out.splitlines() if ln.startswith("SBMIG-RESULT")), "")
    if "has not been downloaded" in out or "in offline mode" in out:
        pytest.skip(f"the local repository lacks what the run needs: {line}")
    assert code == 0 and " build=ok " in line, out[-4000:]
    project = tmp_path / "runs" / "ra3" / "project"
    app = next(project.rglob("ShopWebApplication.java")).read_text()
    assert '"classpath*:spring/context-*.xml"' in app and "context-web.xml" not in app
    props = (project / "shop-web/src/main/resources/application.properties").read_text()
    assert "spring.main.allow-bean-definition-overriding=true" in props
    out_start = start(build(project, module="shop-web", tools=tools),
                      {"db.driver": "org.h2.Driver", "db.url": "jdbc:h2:mem:ra3;DB_CLOSE_DELAY=-1",
                       "db.username": "sa", "db.password": ""},
                      requests=["/order/list.mvc", "/order/find.json"])
    assert out_start.ok, f"{out_start.error}\n{out_start.log[-4000:]}"
    for bean in ("coreSpringBean", "webSpringBean", "commonBean", "jsonHelper", "priceHolder"):
        assert out_start.cls(bean), bean
    assert out_start.http["/order/list.mvc"]["status"] == 200
    assert out_start.http["/order/find.json"]["status"] == 200
