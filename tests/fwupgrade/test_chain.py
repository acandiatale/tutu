"""The real wave-1 functions run one after another through sbmig.fwupgrade.pipeline on three hand-made projects.

Each test applies the edits to the project (tmp_path) and checks a property that only the chain can break:
- a bean id one part removes while another part still refers to it (project A: a carried dispatcher file and a
  kept DAO refer to removed core beans and to the moved datasource);
- a dispatcher file carried under a name the context plan also writes (project B);
- a property written twice (project C: two parts give the same key, the project's own file has it too).
Common to all three: `check_result` is empty, every written XML parses, every `classpath:` import of the
application class exists, and a second upgrade of the result finds nothing to do."""
from __future__ import annotations

from pathlib import Path

import pytest
from lxml import etree

from sbmig.fwupgrade.model import EDIT_DELETE, UpgradeResult
from sbmig.fwupgrade.pipeline import check_result, upgradable_summary, upgrade_project
from sbmig.fwupgrade.rules import load_rules
from tests.fwupgrade.test_pipeline import (
    BEANS,
    CORE_BEANS,
    DECL,
    FW,
    LISTENER,
    MVC,
    QUERY_BEANS,
    TARGET,
    apply,
    classic,
    context,
    core_match,
    datasource,
    options,
    write,
)

# names the framework's Boot line and Spring Boot register by themselves (docs/FW-UPGRADE.md 2.1)
AUTO = {"cacheManager", "serviceLoader", "serviceManager", "queryLoader", "queryManager", "columnManager",
        "dataSource"}
P_NS = "http://www.springframework.org/schema/p"
B_NS = "http://www.springframework.org/schema/beans"
PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)


@pytest.fixture
def rules():
    return load_rules("Example", {"upgrade": {"version": TARGET}})


def _local(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def _xml_graph(root: Path, res: UpgradeResult, module: str = ".") -> tuple[set[str], list[tuple[str, str]]]:
    """Load every XML the application class imports (and what those import) from the upgraded tree; return the
    names they define and the (file, name) pairs they refer to."""
    res_root = root / ("src/main/resources" if module == "." else f"{module}/src/main/resources")
    todo = [loc.split(":", 1)[1].lstrip("/") for loc in res.kept_xml]
    seen: set[str] = set()
    defined: set[str] = set()
    refs: list[tuple[str, str]] = []
    while todo:
        rel = todo.pop(0)
        if rel in seen:
            continue
        seen.add(rel)
        path = res_root / rel
        assert path.is_file(), f"imported file missing after the upgrade: {rel}"
        doc = etree.fromstring(path.read_bytes(), PARSER)
        for el in doc.iter():
            name = _local(el)
            if not name or etree.QName(el).namespace not in (B_NS, None):
                continue
            if name == "bean":
                defined.update(x for x in [el.get("id"), *(el.get("name") or "").replace(";", ",").split(",")]
                               if x and x.strip())
                for k, v in el.attrib.items():
                    q = etree.QName(k)
                    if q.namespace == P_NS and q.localname.endswith("-ref"):
                        refs.append((rel, v))
            elif name == "alias":
                defined.add(el.get("alias"))
                refs.append((rel, el.get("name")))
            elif name == "property" and el.get("ref"):
                refs.append((rel, el.get("ref")))
            elif name == "ref":
                refs.append((rel, el.get("bean") or el.get("local") or ""))
            elif name == "import":
                r = el.get("resource") or ""
                if r.startswith("classpath:"):
                    todo.append(r.split(":", 1)[1].lstrip("/"))
                else:
                    todo.append(str(Path(rel).parent / r) if str(Path(rel).parent) != "." else r)
    return defined, refs


def _common(root: Path, rules, res: UpgradeResult) -> None:
    assert res.upgraded and res.errors == [], res.errors
    assert check_result(root, res) == []
    paths = [e.path for e in res.edits] + [e.dest for e in res.edits if e.dest]
    assert len(paths) == len(set(paths))
    for e in res.edits:
        if e.kind != EDIT_DELETE and e.path.endswith(".xml"):
            etree.fromstring(e.data, PARSER)
    apply(root, res)
    again = upgradable_summary(root, rules, core_match)
    assert again.framework and not again.upgradable, again.reason


# ---------------------------------------------------------------- A: removed ids still referred to


def test_a_removed_bean_id_stays_reachable(tmp_path, rules):
    classic(tmp_path)
    # a dispatcher file the upgrade carries refers to removed core beans and to the moved datasource
    write(tmp_path, "src/main/webapp/WEB-INF/action-servlet.xml", MVC.replace("</beans>", (
        '  <bean id="adminController" class="com.example.shop.web.AdminController">\n'
        '    <property name="serviceManager" ref="serviceManager"/>\n'
        '    <property name="dataSource"><ref bean="shopDataSource"/></property>\n'
        "  </bean>\n</beans>")))
    res = upgrade_project(tmp_path, rules, options())
    carried = [i for i in res.items if i.code == "DISPATCHER_CARRIED"]
    assert carried and "adminController" in carried[0].what
    _common(tmp_path, rules, res)
    defined, refs = _xml_graph(tmp_path, res)
    dangling = [(f, n) for f, n in refs if n not in defined and n not in AUTO]
    assert dangling == []
    assert ("action-servlet.xml", "serviceManager") in refs and "serviceManager" not in defined


# ---------------------------------------------------------------- B: one name, two writers


def test_b_carried_file_and_context_file_of_the_same_name(tmp_path, rules):
    classic(tmp_path, web_body=LISTENER.format(loc="classpath:action-servlet.xml"))
    # a root context file named like the dispatcher file the upgrade carries; it loses a core bean, so it is written
    write(tmp_path, "src/main/resources/action-servlet.xml",
          context(f'  <bean id="cacheManager" class="{FW}.cache.ExampleEhCacheManager"/>\n',
                  '  <bean id="orderService" class="com.example.shop.web.OrderService"/>\n'))
    write(tmp_path, "src/main/webapp/WEB-INF/action-servlet.xml", MVC.replace(
        "</beans>", '  <bean id="authInterceptor" class="com.example.shop.web.AuthInterceptor"/>\n</beans>'))
    res = upgrade_project(tmp_path, rules, options())
    carried = next(i for i in res.items if i.code == "DISPATCHER_CARRIED")
    assert carried.file != "src/main/resources/action-servlet.xml"
    _common(tmp_path, rules, res)
    ctx = (tmp_path / "src/main/resources/action-servlet.xml").read_text()
    assert "orderService" in ctx and "authInterceptor" not in ctx and "cacheManager" not in ctx
    assert "authInterceptor" in (tmp_path / carried.file).read_text()
    defined, refs = _xml_graph(tmp_path, res)
    assert {"orderService", "authInterceptor", "shopDao"} <= defined
    assert [(f, n) for f, n in refs if n not in defined and n not in AUTO] == []


# ---------------------------------------------------------------- C: a property written twice


def test_c_each_key_is_written_once(tmp_path, rules):
    core = CORE_BEANS.replace('<property name="serviceLoader" ref="serviceLoader"/>',
                              '<property name="serviceLoader" ref="serviceLoader"/>\n'
                              '    <property name="preloading" value="true"/>')
    session = "  <session-config><session-timeout>30</session-timeout></session-config>\n"
    classic(tmp_path, core=core, web_body=session + LISTENER.format(loc="classpath:extra-context.xml"))
    # a second context file sets the same core setting through its own serviceManager (kept: extra property)
    write(tmp_path, "src/main/resources/extra-context.xml", context(
        '  <bean id="orderService" class="com.example.shop.web.OrderService"/>\n'))
    own = b"# owners\nserver.servlet.session.timeout=45m\nexample.web.mvc.url-pattern=*.mvc\n"
    write(tmp_path, "src/main/resources/application.properties", own)
    res = upgrade_project(tmp_path, rules, options())
    _common(tmp_path, rules, res)
    text = (tmp_path / "src/main/resources/application.properties").read_bytes()
    assert text.startswith(own)
    keys = [ln.split("=", 1)[0] for ln in text.decode().splitlines() if ln and not ln.startswith("#") and "=" in ln]
    assert len(keys) == len(set(keys)), keys
    assert "example.service.preloading" in keys and "spring.datasource.url" in keys
    assert any(i.code == "WEB_FOLLOWUP" and "server.servlet.session.timeout" in i.what for i in res.items)


def test_two_web_modules_get_their_own_files(tmp_path, rules):
    """Both modules have the same file names; nothing of one lands in the other."""
    parent = "<parent><groupId>com.example.shop</groupId><artifactId>shop</artifactId><version>1.0.0</version></parent>"
    from tests.fwupgrade.test_pipeline import pom
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", version="",
                                   modules="<module>front</module><module>admin</module>"))
    classic(tmp_path / "front", pom_text=pom("front", parent=parent))
    classic(tmp_path / "admin", pom_text=pom("admin", parent=parent), json=False)
    res = upgrade_project(tmp_path, rules, options())
    assert res.upgraded and check_result(tmp_path, res) == []
    paths = {e.path for e in res.edits}
    assert "front/src/main/java/com/example/shop/FrontApplication.java" in paths
    assert "admin/src/main/java/com/example/shop/AdminApplication.java" in paths
    # one root package, but each application scans its own generated package
    scans = [e.data.decode().split('scanBasePackages = "', 1)[1].split('"', 1)[0] for e in res.edits
             if e.path.endswith("Application.java")]
    assert sorted(scans) == ["com.example.shop.boot", "com.example.shop.boot2"]
    apply(tmp_path, res)
    admin = (tmp_path / "admin/src/main/resources/application.properties").read_text()
    front = (tmp_path / "front/src/main/resources/application.properties").read_text()
    assert "example.web.json.enabled=false" in admin and "example.web.json.enabled" not in front
    for m in ("front", "admin"):
        defined, refs = _xml_graph(tmp_path, res, m)
        assert [(f, n) for f, n in refs if n not in defined and n not in AUTO] == []


def test_the_datasource_alias_and_a_core_bean_ref_in_one_file(tmp_path, rules):
    """The DAO refers to the datasource by its old id and to removed core beans by p: attributes."""
    dao = (f'  <bean id="shopDao" class="{FW}.dao.ExampleJdbcDao" p:dataSource-ref="shopDataSource" '
           'p:queryManager-ref="queryManager"/>\n')
    classic(tmp_path)
    xml = (DECL + BEANS.replace(">\n", ' xmlns:p="http://www.springframework.org/schema/p">\n')
           + CORE_BEANS + datasource() + QUERY_BEANS + dao + "</beans>\n")
    write(tmp_path, "src/main/resources/applicationContext.xml", xml)
    res = upgrade_project(tmp_path, rules, options())
    _common(tmp_path, rules, res)
    defined, refs = _xml_graph(tmp_path, res)
    assert ("applicationContext.xml", "shopDataSource") in refs and "shopDataSource" in defined
    assert [(f, n) for f, n in refs if n not in defined and n not in AUTO] == []
