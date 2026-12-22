"""Tests for sbmig.fwupgrade.pomplan: rules P2 to P6 of docs/FW-UPGRADE.md section 4."""
from __future__ import annotations

from pathlib import Path

import pytest
from lxml import etree

from sbmig.fwupgrade.model import PomFacts
from sbmig.fwupgrade.modules import read_tree, upgradable_summary
from sbmig.fwupgrade.pomplan import core_published, plan_poms
from sbmig.fwupgrade.rules import load_rules
from sbmig.restructure.pom_editor import PomEditError, PomEditor
from tests.fwupgrade.test_modules import CORE, PARENT, G, classic, core_match, dep, pom, write

BOOT = "4.1.0"
TARGET = "2.0.0"
MANAGED = {"org.springframework:spring-webmvc", "com.fasterxml.jackson.core:jackson-databind",
           "jakarta.servlet.jsp.jstl:jakarta.servlet.jsp.jstl-api"}


@pytest.fixture
def rules():
    return load_rules("Example")


def facts(**kw) -> PomFacts:
    base = {"target_version": TARGET, "boot_version": BOOT, "java_version": "21",
                "managed": lambda g, a: f"{g}:{a}" in MANAGED,
                "bom_properties": {"jackson.version", "spring-framework.version"},
                "runtime_versions": {"org.jboss:jboss-vfs": "3.3.2.Final"}}
    base.update(kw)
    return PomFacts(**base)


def plan(root: Path, rules, f: PomFacts | None = None):
    s = upgradable_summary(root, rules, core_match)
    return s, plan_poms(root, s, rules, f or facts())


def parse(data: bytes):
    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
    return root


NS = {"m": "http://maven.apache.org/POM/4.0.0"}


def xp(data: bytes, path: str) -> list[str]:
    return [(e.text or "").strip() if isinstance(e, etree._Element) else str(e)
            for e in parse(data).xpath(path, namespaces=NS)]


def dep_version(data: bytes, artifact: str, managed: bool = False) -> list[str]:
    base = "m:dependencyManagement/m:dependencies" if managed else "m:dependencies"
    return xp(data, f"/m:project/{base}/m:dependency[m:artifactId='{artifact}']/m:version")


def test_classic_project(tmp_path, rules):
    classic(tmp_path)
    _s, p = plan(tmp_path, rules)
    assert sorted(p.files) == ["pom.xml", "shop-batch/pom.xml", "shop-web/pom.xml"]
    root, web, batch = p.files["pom.xml"], p.files["shop-web/pom.xml"], p.files["shop-batch/pom.xml"]
    # P2: the property in the root pom is changed once; the child keeps ${…}
    assert xp(root, "/m:project/m:properties/m:example-fw.version") == [TARGET]
    assert dep_version(web, CORE) == ["${example-fw.version}"]
    assert dep_version(batch, CORE) == [TARGET]
    # P3: the root without a parent gets the starter parent with an empty relativePath
    assert xp(root, "/m:project/m:parent/m:artifactId") == ["spring-boot-starter-parent"]
    assert xp(root, "/m:project/m:parent/m:version") == [BOOT]
    assert parse(root).find("m:parent/m:relativePath", NS) is not None
    assert xp(root, "/m:project/m:properties/m:java.version") == ["21"]
    # P5 / P6 on the web module
    arts = xp(web, "/m:project/m:dependencies/m:dependency/m:artifactId")
    for a in ("spring-boot-starter-web", "tomcat-embed-jasper", "jakarta.servlet.jsp.jstl-api",
              "jakarta.servlet.jsp.jstl", "jboss-vfs", "spring-boot-starter-tomcat"):
        assert a in arts, (a, arts)
    assert "spring-boot-starter-jdbc" not in arts
    assert xp(web, "/m:project/m:dependencies/m:dependency[m:artifactId='spring-boot-starter-tomcat']/m:scope") \
        == ["provided"]
    assert dep_version(web, "jboss-vfs") == ["3.3.2.Final"]
    assert dep_version(web, "spring-boot-starter-web") == []
    assert xp(web, "/m:project/m:packaging") == ["war"]
    plugin = "/m:project/m:build/m:plugins/m:plugin[m:artifactId='spring-boot-maven-plugin']"
    assert xp(web, plugin + "/m:artifactId") == ["spring-boot-maven-plugin"]
    assert xp(web, plugin + "/m:version") == []                  # the starter parent manages it
    assert xp(web, "/m:project/m:properties/m:failOnMissingWebXml") == ["false"]
    # U7 (module part): the batch module gets the version only and item NOT_WEB
    assert xp(batch, "/m:project/m:packaging") == []
    assert "spring-boot-starter-web" not in xp(batch, "//m:artifactId")
    assert [(i.code, i.file) for i in p.items if i.code == "NOT_WEB"] == [("NOT_WEB", "shop-batch/pom.xml")]
    assert p.counts["poms"] == 3 and p.counts["family_versions"] == 3


def test_no_change_when_not_upgradable(tmp_path, rules):
    # U10 / U11: nothing is planned
    write(tmp_path, "pom.xml", pom("plain", deps=dep("org.example", "lib", "1.0")))
    s, p = plan(tmp_path, rules)
    assert not s.framework and p.files == {} and p.items == []
    write(tmp_path, "pom.xml", pom("app", deps=dep(G, CORE, "2.0.0")))
    write(tmp_path, "src/main/java/A.java", "@SpringBootApplication class A {}")
    s, p = plan(tmp_path, rules)
    assert s.framework and not s.upgradable and p.files == {}


def test_core_without_release_touches_nothing(tmp_path, rules):
    # U9: the facts say "not published" for the core artifact
    classic(tmp_path)
    f = facts(published=lambda g, a: a != CORE)
    s = upgradable_summary(tmp_path, rules, core_match)
    assert not core_published(s, f)
    p = plan_poms(tmp_path, s, rules, f)
    assert p.files == {}
    assert [(i.code, i.what) for i in p.items] == [("REMOVED_MODULE", f"{G}:{CORE}")]


def test_family_artifact_without_release_keeps_its_version(tmp_path, rules):
    # U8; the property is shared with the unpublished member, so the core gets a literal and the property stays
    write(tmp_path, "pom.xml", pom("app", props="<fw.v>1.0.0</fw.v>",
                                   deps=dep(G, CORE, "${fw.v}") + dep(G, "example-fw-mongo", "${fw.v}")))
    _s, p = plan(tmp_path, rules, facts(published=lambda g, a: a != "example-fw-mongo"))
    out = p.files["pom.xml"]
    assert dep_version(out, CORE) == [TARGET]
    assert dep_version(out, "example-fw-mongo") == ["${fw.v}"]
    assert xp(out, "/m:project/m:properties/m:fw.v") == ["1.0.0"]
    assert [(i.code, i.what) for i in p.items if i.code == "REMOVED_MODULE"] == \
        [("REMOVED_MODULE", f"{G}:example-fw-mongo")]


def test_property_shared_with_a_non_family_artifact(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", props="<v>1.0.0</v>",
                                   deps=dep(G, CORE, "${v}") + dep("org.other", "other-lib", "${v}")))
    _, p = plan(tmp_path, rules)
    out = p.files["pom.xml"]
    assert dep_version(out, CORE) == [TARGET]
    assert dep_version(out, "other-lib") == ["${v}"]
    assert xp(out, "/m:project/m:properties/m:v") == ["1.0.0"]


def test_property_in_tree_parent_changed_there_once(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a", "b"],
                                   props="<example-fw.version>1.0.0</example-fw.version>"))
    for m in ("a", "b"):
        write(tmp_path, f"{m}/pom.xml", pom(m, parent=PARENT, deps=dep(G, CORE, "${example-fw.version}")))
    _, p = plan(tmp_path, rules)
    assert xp(p.files["pom.xml"], "/m:project/m:properties/m:example-fw.version") == [TARGET]
    for m in ("a", "b"):
        # nothing else changes in a and b: they are jar modules under the in-tree parent
        assert f"{m}/pom.xml" not in p.files
    assert p.counts["family_versions"] == 2


def test_version_is_never_lowered(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", deps=dep(G, CORE, "3.1.0") + dep(G, "example-fw-web", "1.0.0")))
    _, p = plan(tmp_path, rules)
    out = p.files["pom.xml"]
    assert dep_version(out, CORE) == ["3.1.0"] and dep_version(out, "example-fw-web") == [TARGET]


def test_dependency_management_and_profiles(tmp_path, rules):
    prof = ("<profile><id>p</id><dependencies>" + dep(G, "example-fw-batch", "1.0.0") + "</dependencies>"
            "<dependencyManagement><dependencies>" + dep(G, "example-fw-mongo", "1.0.0")
            + "</dependencies></dependencyManagement></profile>")
    write(tmp_path, "pom.xml", pom("app", managed=dep(G, CORE, "1.0.0"), deps=dep(G, CORE), profiles=prof))
    _, p = plan(tmp_path, rules)
    out = p.files["pom.xml"]
    assert dep_version(out, CORE, managed=True) == [TARGET]
    assert xp(out, "//m:profile/m:dependencies/m:dependency/m:version") == [TARGET]
    assert xp(out, "//m:profile/m:dependencyManagement/m:dependencies/m:dependency/m:version") == [TARGET]


def test_family_parent_outside_the_tree_is_raised(tmp_path, rules):
    par = ("<parent><groupId>com.example.fw</groupId><artifactId>example-fw-parent</artifactId>"
           "<version>1.0.0</version></parent>")
    write(tmp_path, "pom.xml", pom("app", parent=par, deps=dep(G, CORE, "1.0.0")))
    _, p = plan(tmp_path, rules)
    out = p.files["pom.xml"]
    assert xp(out, "/m:project/m:parent/m:artifactId") == ["example-fw-parent"]
    assert xp(out, "/m:project/m:parent/m:version") == [TARGET]
    # a root with a parent: the Boot BOM is imported first, the compiler gets release + parameters
    first = parse(out).find("m:dependencyManagement/m:dependencies/m:dependency", NS)
    assert first.findtext("m:artifactId", namespaces=NS) == "spring-boot-dependencies"
    assert (first.findtext("m:version", namespaces=NS), first.findtext("m:type", namespaces=NS),
            first.findtext("m:scope", namespaces=NS)) == (BOOT, "pom", "import")
    assert xp(out, "/m:project/m:properties/m:maven.compiler.release") == ["21"]
    assert xp(out, "/m:project/m:properties/m:maven.compiler.parameters") == ["true"]


WAR_PLUGINS = """<build><pluginManagement><plugins>
      <plugin><artifactId>maven-war-plugin</artifactId><version>2.2</version></plugin>
      <plugin><artifactId>maven-compiler-plugin</artifactId><version>3.8.1</version>
        <configuration><source>1.8</source><target>1.8</target></configuration></plugin>
    </plugins></pluginManagement></build>"""


def test_kept_parent_boot_plugin_war_plugin_and_compiler(tmp_path, rules):
    company = "<parent><groupId>com.example.corp</groupId><artifactId>corp-parent</artifactId><version>3</version></parent>"
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", parent=company, modules=["web"],
                                   deps=dep(G, CORE, "1.0.0")).replace("</project>", WAR_PLUGINS + "</project>"))
    write(tmp_path, "web/pom.xml", pom("web", packaging="jar", parent=PARENT))
    write(tmp_path, "web/WebContent/WEB-INF/web.xml", "<web-app/>")
    _, p = plan(tmp_path, rules)
    root, web = p.files["pom.xml"], p.files["web/pom.xml"]
    assert xp(root, "/m:project/m:parent/m:artifactId") == ["corp-parent"]
    pm = "/m:project/m:build/m:pluginManagement/m:plugins/m:plugin"
    assert xp(root, pm + "[m:artifactId='maven-compiler-plugin']/m:configuration/m:release") == ["21"]
    assert xp(root, pm + "[m:artifactId='maven-compiler-plugin']/m:configuration/m:parameters") == ["true"]
    assert xp(root, pm + "[m:artifactId='maven-compiler-plugin']/m:configuration/m:source") == ["1.8"]
    # not under the starter parent: the war plugin keeps its version and gets failOnMissingWebXml=false
    assert xp(root, pm + "[m:artifactId='maven-war-plugin']/m:version") == ["2.2"]
    assert xp(root, pm + "[m:artifactId='maven-war-plugin']/m:configuration/m:failOnMissingWebXml") == ["false"]
    assert xp(web, "/m:project/m:properties/m:failOnMissingWebXml") == []
    # P6: jar -> war; the Boot plugin carries the Boot version and the repackage goal
    assert xp(web, "/m:project/m:packaging") == ["war"]
    plugin = "/m:project/m:build/m:plugins/m:plugin[m:artifactId='spring-boot-maven-plugin']"
    assert xp(web, plugin + "/m:version") == [BOOT]
    assert xp(web, plugin + "/m:executions/m:execution/m:goals/m:goal") == ["repackage"]
    # no JSP -> no Jasper, no JSTL
    assert "tomcat-embed-jasper" not in xp(web, "//m:artifactId")


def test_war_plugin_version_removed_under_starter_parent(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("web", packaging="war", deps=dep(G, CORE, "1.0.0"))
          .replace("</project>", WAR_PLUGINS + "</project>"))
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    _, p = plan(tmp_path, rules)
    out = p.files["pom.xml"]
    pm = "/m:project/m:build/m:pluginManagement/m:plugins/m:plugin[m:artifactId='maven-war-plugin']"
    assert xp(out, pm + "/m:version") == []
    assert xp(out, pm + "/m:configuration/m:failOnMissingWebXml") == ["false"]


def test_boot_managed_versions_are_removed(tmp_path, rules):
    managed = (dep("org.springframework", "spring-webmvc", "4.3.0.RELEASE")
               + dep("com.fasterxml.jackson.core", "jackson-databind", "2.9.0",
                     "<exclusions><exclusion><groupId>x</groupId><artifactId>y</artifactId></exclusion></exclusions>"))
    deps = (dep(G, CORE, "1.0.0") + dep("org.springframework", "spring-webmvc", "${spring-framework.version}")
            + dep("com.fasterxml.jackson.core", "jackson-databind", "${jackson.version}")
            + dep("org.other", "unmanaged", "1.0") + dep("jakarta.servlet.jsp.jstl", "jakarta.servlet.jsp.jstl-api",
                                                         "3.0.0", "<classifier>x</classifier>"))
    write(tmp_path, "pom.xml", pom("app", managed=managed, deps=deps,
                                   props="<spring-framework.version>4.3.0.RELEASE</spring-framework.version>"
                                         "<jackson.version>2.9.0</jackson.version><other.version>1</other.version>"))
    _, p = plan(tmp_path, rules)
    out = p.files["pom.xml"]
    assert dep_version(out, "spring-webmvc") == [] and dep_version(out, "jackson-databind") == []
    assert dep_version(out, "unmanaged") == ["1.0"]
    assert dep_version(out, "jakarta.servlet.jsp.jstl-api") == ["3.0.0"]       # classifier: kept
    # a plain managed entry is removed; one with exclusions keeps its version
    assert xp(out, "//m:dependencyManagement/m:dependencies/m:dependency/m:artifactId") == ["jackson-databind"]
    assert dep_version(out, "jackson-databind", managed=True) == ["2.9.0"]
    # neither override is referenced any more -> both are removed
    props = [etree.QName(e).localname for e in parse(out).find("m:properties", NS)]
    assert "spring-framework.version" not in props and "jackson.version" not in props
    assert "other.version" in props
    assert p.counts["managed_versions"] == 5


def test_bom_property_still_referenced_is_kept(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", deps=dep(G, CORE, "1.0.0") + dep("org.other", "x", "${jackson.version}"),
                                   props="<jackson.version>2.9.0</jackson.version>"))
    _, p = plan(tmp_path, rules)
    assert xp(p.files["pom.xml"], "/m:project/m:properties/m:jackson.version") == ["2.9.0"]


def test_runtime_dependency_without_version_and_jdbc_starter(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("web", packaging="war", deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    write(tmp_path, "src/main/webapp/index.jsp", "<html/>")
    _, p = plan(tmp_path, rules, facts(runtime_versions={}, datasource_moved={"."}))
    out = p.files["pom.xml"]
    arts = xp(out, "/m:project/m:dependencies/m:dependency/m:artifactId")
    assert "jboss-vfs" not in arts and "spring-boot-starter-jdbc" in arts
    assert "tomcat-embed-jasper" in arts and "jakarta.servlet.jsp.jstl-api" not in arts      # JSP without JSTL
    assert [(i.code, i.what) for i in p.items if i.code == "RUNTIME_DEPENDENCY"] == \
        [("RUNTIME_DEPENDENCY", "org.jboss:jboss-vfs")]


def test_existing_tomcat_dependency_becomes_provided(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("web", packaging="war", deps=dep(G, CORE, "1.0.0")
                                   + dep("org.springframework.boot", "spring-boot-starter-tomcat")))
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    _, p = plan(tmp_path, rules)
    out = p.files["pom.xml"]
    sel = "/m:project/m:dependencies/m:dependency[m:artifactId='spring-boot-starter-tomcat']"
    assert xp(out, sel + "/m:scope") == ["provided"] and len(xp(out, sel + "/m:artifactId")) == 1


def test_existing_starter_parent_is_raised_not_lowered(tmp_path, rules):
    sp = ("<parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>"
          "<version>{}</version></parent>")
    write(tmp_path, "pom.xml", pom("app", parent=sp.format("2.7.18"), deps=dep(G, CORE, "1.0.0")))
    _, p = plan(tmp_path, rules)
    assert xp(p.files["pom.xml"], "/m:project/m:parent/m:version") == [BOOT]
    write(tmp_path, "pom.xml", pom("app", parent=sp.format("9.0.0"), deps=dep(G, CORE, "1.0.0")))
    _, p = plan(tmp_path, rules)
    assert xp(p.files["pom.xml"], "/m:project/m:parent/m:version") == ["9.0.0"]


def test_euc_kr_pom_keeps_its_encoding(tmp_path, rules):
    text = pom("app", deps=dep(G, CORE, "1.0.0"), encoding="EUC-KR", comment="주문 관리 시스템")
    write(tmp_path, "pom.xml", text, encoding="euc-kr")
    _, p = plan(tmp_path, rules)
    out = p.files["pom.xml"]
    assert out.startswith(b'<?xml version="1.0" encoding="EUC-KR"?>')
    decoded = out.decode("euc-kr")
    assert "<!-- 주문 관리 시스템 -->" in decoded
    assert dep_version(out.decode("euc-kr").split("?>", 1)[1].encode("utf-8"), CORE) == [TARGET]


def test_formatting_outside_the_edits_is_kept(tmp_path, rules):
    text = pom("app", deps=dep(G, CORE, "1.0.0"), comment="keep me").replace("\n", "\r\n")
    write(tmp_path, "pom.xml", text)
    _, p = plan(tmp_path, rules)
    out = p.files["pom.xml"].decode("utf-8")
    assert "<!-- keep me -->\r\n" in out and "\n" not in out.replace("\r\n", "")
    assert out.startswith('<?xml version="1.0" encoding="UTF-8"?>\r\n<project xmlns="http://maven.apache.org/POM/4.0.0">')


def test_unreadable_pom_becomes_an_item(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["ok", "bad"], deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "ok/pom.xml", pom("ok", parent=PARENT))
    write(tmp_path, "bad/pom.xml", "<project><x></project>")
    _, p = plan(tmp_path, rules)
    assert "bad/pom.xml" not in p.files
    assert any(i.code == "UNREADABLE" and i.file == "bad/pom.xml" for i in p.items)


def test_every_planned_pom_parses_and_the_plan_is_deterministic(tmp_path, rules):
    classic(tmp_path)
    before = {q: (tmp_path / q).read_bytes() for q in ("pom.xml", "shop-web/pom.xml", "shop-batch/pom.xml")}
    _, a = plan(tmp_path, rules)
    _, b = plan(tmp_path, rules)
    assert a.files == b.files and a.items == b.items and a.counts == b.counts
    for data in a.files.values():
        assert parse(data) is not None
    # nothing is written
    assert {q: (tmp_path / q).read_bytes() for q in before} == before


def test_only_facts_web_starter_is_used(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("web", packaging="war", deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    _, p = plan(tmp_path, rules, facts(web_starter=("org.springframework.boot", "spring-boot-starter-webmvc")))
    arts = xp(p.files["pom.xml"], "/m:project/m:dependencies/m:dependency/m:artifactId")
    assert "spring-boot-starter-webmvc" in arts and "spring-boot-starter-web" not in arts


@pytest.mark.parametrize("asis, expected", [
    ("3.0.0", "3.0.0"),                  # above the target: kept
    ("2.0.0.RELEASE", "2.0.0.RELEASE"),  # equal to the target in Maven order: kept
    ("2.1.0-SNAPSHOT", "2.1.0-SNAPSHOT"),  # a snapshot of a newer line: kept
    ("2.0.1.RC1", "2.0.1.RC1"),          # a pre-release above the target: kept
    ("1.5.0.RELEASE", TARGET),           # the old line with a qualifier: raised
    ("2.0.0-SNAPSHOT", TARGET),          # the target's own snapshot is below its release: raised
])
def test_version_in_a_shared_family_property_is_never_lowered(tmp_path, rules, asis, expected):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a"], props=f"<fw.v>{asis}</fw.v>",
                                   managed=dep(G, "example-fw-web", "${fw.v}")))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=dep(G, CORE, "${fw.v}")
                                     + dep(G, "example-fw-batch", "${fw.v}") + dep(G, "example-fw-web")))
    _, p = plan(tmp_path, rules)
    root = p.files["pom.xml"]
    assert xp(root, "/m:project/m:properties/m:fw.v") == [expected]
    if "a/pom.xml" in p.files:
        a = p.files["a/pom.xml"]
        assert dep_version(a, CORE) == ["${fw.v}"] and dep_version(a, "example-fw-batch") == ["${fw.v}"]
    assert p.counts["family_versions"] == (3 if expected == TARGET else 0)


JAVAX_JSTL = dep("javax.servlet", "jstl", "${jstl.version}") + dep("taglibs", "standard", "1.1.2")


def _jstl_project(root: Path, jsp: str) -> None:
    write(root, "pom.xml", pom("shop", packaging="pom", modules=["web"], props="<jstl.version>1.2</jstl.version>",
                               managed=dep("javax.servlet", "jstl", "${jstl.version}"), deps=dep(G, CORE, "1.0.0"),
                               profiles="<profile><id>p</id><dependencies>" + dep("jstl", "jstl", "1.2")
                                        + "</dependencies></profile>"))
    write(root, "web/pom.xml", pom("web", packaging="war", parent=PARENT,
                                   deps=dep("javax.servlet", "jstl") + dep("taglibs", "standard", "1.1.2")))
    write(root, "web/src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    write(root, "web/src/main/webapp/WEB-INF/jsp/a.jsp", jsp)


def test_javax_jstl_is_removed_with_the_jakarta_pair(tmp_path, rules):
    _jstl_project(tmp_path, '<%@ taglib prefix="c" uri="http://java.sun.com/jsp/jstl/core" %>')
    _, p = plan(tmp_path, rules)
    root, web = p.files["pom.xml"], p.files["web/pom.xml"]
    arts = xp(web, "/m:project/m:dependencies/m:dependency/m:artifactId")
    assert "jakarta.servlet.jsp.jstl-api" in arts and "jakarta.servlet.jsp.jstl" in arts
    assert "jstl" not in arts and "standard" not in arts
    # the in-tree parent: management entry, profile dependency and the now orphaned version property are gone
    assert "jstl" not in xp(root, "//m:artifactId")
    assert parse(root).find("m:dependencyManagement", NS) is None
    assert xp(root, "/m:project/m:properties/m:jstl.version") == []
    assert all(i.code != "WEB_FOLLOWUP" for i in p.items)


def test_javax_jstl_is_kept_when_the_jsps_use_no_jstl(tmp_path, rules):
    _jstl_project(tmp_path, "<html/>")
    _, p = plan(tmp_path, rules)
    web = p.files["web/pom.xml"]
    arts = xp(web, "/m:project/m:dependencies/m:dependency/m:artifactId")
    assert "jstl" in arts and "standard" in arts and "jakarta.servlet.jsp.jstl-api" not in arts
    assert xp(p.files.get("pom.xml", (tmp_path / "pom.xml").read_bytes()),
              "/m:project/m:properties/m:jstl.version") == ["1.2"]


def test_superseded_jstl_list_comes_from_the_rule_word(tmp_path):
    rules = load_rules("Example", {"boot": {"jstl_superseded": ["taglibs:standard"]}})
    _jstl_project(tmp_path, '<%@ taglib prefix="c" uri="http://java.sun.com/jsp/jstl/core" %>')
    _, p = plan(tmp_path, rules)
    arts = xp(p.files["web/pom.xml"], "/m:project/m:dependencies/m:dependency/m:artifactId")
    # the overlay extends the default list (lists are merged), so both kinds go; a custom entry is honoured too
    assert "standard" not in arts


SPRING = (dep("org.springframework", "spring-webmvc", "${spring.version}")
          + dep("org.springframework", "spring-jdbc", "${spring.version}"))
BOOT_MANAGED = MANAGED | {"org.springframework:spring-jdbc"}


def _orphan_project(root: Path, extra_deps: str = "", props: str = "", build: str = "") -> None:
    text = pom("app", deps=dep(G, CORE, "1.0.0") + SPRING + extra_deps,
               props="<spring.version>5.3.39</spring.version>" + props)
    write(root, "pom.xml", text.replace("</project>", build + "</project>"))


def _props_of(p, root: Path) -> list[str]:
    data = p.files.get("pom.xml") or (root / "pom.xml").read_bytes()
    el = parse(data).find("m:properties", NS)
    return [etree.QName(e).localname for e in el] if el is not None else []


def test_orphaned_version_property_is_removed(tmp_path, rules):
    _orphan_project(tmp_path, props="<unused.version>1.0</unused.version>")
    write(tmp_path, "README.md", "built with ${spring.version}\n")   # not a filtering input
    _, p = plan(tmp_path, rules, facts(managed=lambda g, a: f"{g}:{a}" in BOOT_MANAGED))
    props = _props_of(p, tmp_path)
    assert "spring.version" not in props
    assert "unused.version" in props                 # never referenced by a removed version: not ours to judge


@pytest.mark.parametrize("case", ["other_dep", "plugin_conf", "filtered_resource", "declared_dir", "not_version"])
def test_orphan_candidate_is_kept_when_something_else_may_use_it(tmp_path, rules, case):
    extra, props, build = "", "", ""
    if case == "other_dep":
        extra = dep("org.other", "lib", "${spring.version}")
    elif case == "plugin_conf":
        build = ("<build><plugins><plugin><artifactId>maven-antrun-plugin</artifactId><configuration>"
                 "<target>${spring.version}</target></configuration></plugin></plugins></build>")
    elif case == "filtered_resource":
        write(tmp_path, "src/main/resources/app.properties", "spring=@spring.version@\n")
    elif case == "declared_dir":
        build = "<build><resources><resource><directory>conf</directory></resource></resources></build>"
        write(tmp_path, "conf/version.txt", "${spring.version}")
    _orphan_project(tmp_path, extra, props, build)
    if case == "not_version":
        text = (tmp_path / "pom.xml").read_text().replace("5.3.39", "latest-and-greatest")
        (tmp_path / "pom.xml").write_text(text)
    _, p = plan(tmp_path, rules, facts(managed=lambda g, a: f"{g}:{a}" in BOOT_MANAGED))
    assert "spring.version" in _props_of(p, tmp_path), case


def test_unresolvable_declared_directory_scans_the_whole_module(tmp_path, rules):
    build = "<build><resources><resource><directory>${outside.dir}</directory></resource></resources></build>"
    _orphan_project(tmp_path, build=build)
    write(tmp_path, "notes.txt", "${spring.version}")
    _, p = plan(tmp_path, rules, facts(managed=lambda g, a: f"{g}:{a}" in BOOT_MANAGED))
    assert "spring.version" in _props_of(p, tmp_path)


# --- pool library, kept parents, pins, filtering, timing (docs/FW-UPGRADE.md section 4) -------------------------
import time

BOM_VERSIONS = {"org.springframework:spring-webmvc": "7.0.5", "org.postgresql:postgresql": "42.7.11",
                "com.fasterxml.jackson.core:jackson-databind": "2.20.0", "org.apache.commons:commons-dbcp2": "2.13.0"}


def facts_bom(**kw) -> PomFacts:
    base = {"managed": lambda g, a: f"{g}:{a}" in BOM_VERSIONS, "managed_versions": dict(BOM_VERSIONS),
                "bom_properties": {"jackson.version", "logback.version"},
                "bom_property_values": {"jackson.version": "2.20.0", "logback.version": "1.5.34"}}
    base.update(kw)
    return facts(**base)


def _kept(f: PomFacts, libs: dict) -> PomFacts:
    f.kept_libraries = libs                          # field asked for in the report
    return f


def test_library_of_a_kept_class_is_added_when_the_chain_does_not_declare_it(tmp_path, rules):
    # a kept XML bean uses org.apache.commons.dbcp.BasicDataSource and nothing declares commons-dbcp
    write(tmp_path, "pom.xml", pom("web", packaging="war", deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    libs = {".": {"commons-dbcp:commons-dbcp", "org.apache.commons:commons-dbcp2"}}
    f = _kept(facts_bom(runtime_versions={"commons-dbcp:commons-dbcp": "1.4"}), libs)
    _, p = plan(tmp_path, rules, f)
    out = p.files["pom.xml"]
    assert dep_version(out, "commons-dbcp") == ["1.4"]                     # not managed: the facts' version
    assert "commons-dbcp2" in xp(out, "//m:artifactId") and dep_version(out, "commons-dbcp2") == []   # managed
    # no version known: not added, item instead
    _, p = plan(tmp_path, rules, _kept(facts_bom(runtime_versions={}), libs))
    assert "commons-dbcp" not in xp(p.files["pom.xml"], "/m:project/m:dependencies/m:dependency/m:artifactId")
    assert ("RUNTIME_DEPENDENCY", "commons-dbcp:commons-dbcp") in [(i.code, i.what) for i in p.items]
    # nothing asked: nothing added
    _, p = plan(tmp_path, rules, facts_bom())
    assert "commons-dbcp2" not in xp(p.files["pom.xml"], "//m:artifactId")


def test_declared_library_of_a_kept_class_is_left_alone(tmp_path, rules):
    # declared in the tree parent's profile: counts; its version 1.4 stays
    prof = "<profile><id>p</id><dependencies>" + dep("commons-dbcp", "commons-dbcp", "1.4") + "</dependencies></profile>"
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["web"], profiles=prof, deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "web/pom.xml", pom("web", packaging="war", parent=PARENT))
    write(tmp_path, "web/src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    f = _kept(facts_bom(runtime_versions={"commons-dbcp:commons-dbcp": "1.4"}), {"web": {"commons-dbcp:commons-dbcp"}})
    _, p = plan(tmp_path, rules, f)
    assert "commons-dbcp" not in xp(p.files["web/pom.xml"], "//m:artifactId")
    assert xp(p.files.get("pom.xml", (tmp_path / "pom.xml").read_bytes()), "//m:profile//m:version") == ["1.4"]


def test_a_management_entry_alone_does_not_declare_a_kept_library(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("web", packaging="war", deps=dep(G, CORE, "1.0.0"),
                                   managed=dep("commons-dbcp", "commons-dbcp", "1.4")))
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    f = _kept(facts_bom(runtime_versions={"commons-dbcp:commons-dbcp": "1.4"}), {".": {"commons-dbcp:commons-dbcp"}})
    _, p = plan(tmp_path, rules, f)
    assert dep_version(p.files["pom.xml"], "commons-dbcp") == ["1.4"]


CORP = ("<parent><groupId>com.example.corp</groupId><artifactId>corp-parent</artifactId><version>1</version>"
        "<relativePath>../corp-parent/pom.xml</relativePath></parent>")


def test_kept_parent_gets_bom_versions_instead_of_removal(tmp_path, rules):
    # the outside parent manages spring-webmvc 5.3.39
    write(tmp_path, "pom.xml", pom("web", parent=CORP, props="<jackson.version>2.9.0</jackson.version>",
                                   deps=dep(G, CORE, "1.0.0") + dep("org.springframework", "spring-webmvc", "5.3.39")
                                   + dep("com.fasterxml.jackson.core", "jackson-databind", "${jackson.version}")))
    _, p = plan(tmp_path, rules, facts_bom())
    out = p.files["pom.xml"]
    assert dep_version(out, "spring-webmvc") == ["7.0.5"]
    assert dep_version(out, "jackson-databind") == ["2.20.0"]
    assert xp(out, "/m:project/m:properties/m:jackson.version") == ["2.9.0"]   # overrides left alone
    assert [(i.code, i.file, i.what) for i in p.items if i.code == "PARENT_KEPT"] == \
        [("PARENT_KEPT", "pom.xml", "com.example.corp:corp-parent")]


def test_newer_pins_stay(tmp_path, rules):
    # pins above the BOM stay
    write(tmp_path, "pom.xml", pom("web", props="<logback.version>1.5.99</logback.version>"
                                               "<jackson.version>2.9.0</jackson.version>",
                                   deps=dep(G, CORE, "1.0.0") + dep("org.postgresql", "postgresql", "42.7.99")
                                   + dep("org.springframework", "spring-webmvc", "5.3.39")))
    _, p = plan(tmp_path, rules, facts_bom())
    out = p.files["pom.xml"]
    assert dep_version(out, "postgresql") == ["42.7.99"]
    assert dep_version(out, "spring-webmvc") == []
    props = xp(out, "/m:project/m:properties/*")
    assert "1.5.99" in props and "2.9.0" not in props
    assert p.counts["newer_pins_kept"] == 2
    assert not [i for i in p.items if i.code not in ("NOT_WEB",)]


def test_child_override_of_the_framework_parent_property_is_raised(tmp_path):
    # a child overriding the framework parent's version property
    rules = load_rules("Example", {"upgrade": {"family_prefixes": ["example-fw-"]}})
    par = ("<parent><groupId>com.example.fw</groupId><artifactId>example-fw-parent</artifactId>"
           "<version>1.0.0</version><relativePath/></parent>")
    write(tmp_path, "pom.xml", pom("classic-shop", packaging="war", parent=par,
                                   props="<example-fw.version>1.0.0</example-fw.version><other.version>1.0.0"
                                         "</other.version>",
                                   deps=dep(G, CORE, "1.0.0") + dep(G, "example-fw-web")))
    _, p = plan(tmp_path, rules)
    out = p.files["pom.xml"]
    assert xp(out, "/m:project/m:parent/m:version") == [TARGET]
    assert dep_version(out, CORE) == [TARGET]
    assert xp(out, "/m:project/m:properties/m:example-fw.version") == [TARGET]
    assert xp(out, "/m:project/m:properties/m:other.version") == ["1.0.0"]


FILTERING = ("<build><resources><resource><directory>src/main/resources</directory><filtering>true</filtering>"
             "</resource></resources></build>")


def test_filtering_gets_the_default_delimiters_back_under_a_new_starter_parent(tmp_path, rules):
    # the starter parent filters with @...@ only
    write(tmp_path, "pom.xml", pom("web", deps=dep(G, CORE, "1.0.0")).replace("</project>", FILTERING + "</project>"))
    _, p = plan(tmp_path, rules)
    out = p.files["pom.xml"]
    sel = "/m:project/m:build/m:plugins/m:plugin[m:artifactId='maven-resources-plugin']"
    assert xp(out, sel + "/m:configuration/m:useDefaultDelimiters") == ["true"]
    assert xp(out, sel + "/m:version") == []


def test_filtering_left_alone_without_filtering_or_under_a_kept_parent(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("web", deps=dep(G, CORE, "1.0.0")))
    _, p = plan(tmp_path, rules)
    assert "maven-resources-plugin" not in xp(p.files["pom.xml"], "//m:artifactId")
    write(tmp_path, "pom.xml", pom("web", parent=CORP, deps=dep(G, CORE, "1.0.0"))
          .replace("</project>", FILTERING + "</project>"))
    _, p = plan(tmp_path, rules)
    assert "maven-resources-plugin" not in xp(p.files["pom.xml"], "//m:artifactId")


def test_explicit_use_default_delimiters_is_kept(tmp_path, rules):
    build = ("<build><resources><resource><directory>src/main/resources</directory><filtering>true</filtering>"
             "</resource></resources><plugins><plugin><artifactId>maven-resources-plugin</artifactId>"
             "<configuration><useDefaultDelimiters>false</useDefaultDelimiters></configuration></plugin>"
             "</plugins></build>")
    write(tmp_path, "pom.xml", pom("web", deps=dep(G, CORE, "1.0.0")).replace("</project>", build + "</project>"))
    _, p = plan(tmp_path, rules)
    assert xp(p.files["pom.xml"], "//m:useDefaultDelimiters") == ["false"]


def test_boot_style_module_is_not_a_not_web_case(tmp_path):
    from sbmig.core.config import UpgradeConfig
    rules = load_rules("Example", UpgradeConfig(min_version="2.0.0").overlay())
    sp = ("<parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>"
          "<version>2.7.18</version></parent>")
    write(tmp_path, "pom.xml", pom("app", parent=sp, deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "src/main/java/com/x/App.java", "@SpringBootApplication public class App {}")
    s, p = plan(tmp_path, rules)
    assert s.upgradable
    out = p.files["pom.xml"]
    assert xp(out, "/m:project/m:parent/m:version") == [BOOT] and dep_version(out, CORE) == [TARGET]
    assert not [i for i in p.items if i.code == "NOT_WEB"]
    assert "spring-boot-starter-web" not in xp(out, "//m:artifactId")


def test_dependency_management_alone_is_not_planned(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("plain", managed=dep(G, CORE, "1.0.0"),
                                   deps=dep("org.springframework", "spring-webmvc", "5.3.39")))
    s, p = plan(tmp_path, rules)
    assert not s.framework and p.files == {}


def test_plan_is_linear_on_a_pom_with_thousands_of_shared_property_versions(tmp_path, rules):
    # 6,000 family dependencies sharing one property in a 1 MB pom
    deps = "".join(f"<dependency><groupId>{G}</groupId><artifactId>{CORE}</artifactId>"
                   f"<classifier>c{i}</classifier><version>${{example-fw.version}}</version></dependency>\n"
                   for i in range(6000))
    write(tmp_path, "pom.xml", pom("shop", props="<example-fw.version>1.0.0</example-fw.version>", deps=deps))
    assert (tmp_path / "pom.xml").stat().st_size > 900_000
    t = time.process_time()
    _s, p = plan(tmp_path, rules)
    assert time.process_time() - t < 2
    assert xp(p.files["pom.xml"], "/m:project/m:properties/m:example-fw.version") == [TARGET]
    assert p.counts["family_versions"] == 6000


def test_plan_is_linear_with_many_literal_versions_and_properties(tmp_path, rules):
    deps = "".join(f"<dependency><groupId>{G}</groupId><artifactId>{CORE}</artifactId>"
                   f"<classifier>c{i}</classifier><version>1.0.0</version></dependency>\n" for i in range(4000))
    deps += "".join(f"<dependency><groupId>org.springframework</groupId><artifactId>spring-webmvc</artifactId>"
                    f"<classifier>x{i}</classifier><version>${{p{i}}}</version></dependency>\n" for i in range(1))
    props = "".join(f"<p{i}>1.0.{i}</p{i}>" for i in range(8000)) + "<jackson.version>2.9.0</jackson.version>"
    write(tmp_path, "pom.xml", pom("shop", props=props, deps=deps))
    assert (tmp_path / "pom.xml").stat().st_size > 500_000
    t = time.process_time()
    _, p = plan(tmp_path, rules, facts_bom())
    assert time.process_time() - t < 2
    assert p.counts["family_versions"] == 4000


def test_items_use_codes(tmp_path, rules):
    from sbmig.fwupgrade.pomplan import UNREADABLE_REASONS
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["bad"], deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "bad/pom.xml", "<project><x></project>")
    _, p = plan(tmp_path, rules)
    assert [i.what for i in p.items if i.code == "UNREADABLE"] == ["not-parsed"]
    assert "not-parsed" in UNREADABLE_REASONS


JDBC_BOM = {**BOM_VERSIONS, "org.springframework:spring-jdbc": "7.0.5"}


def _web(root: Path, deps: str = "") -> None:
    write(root, "pom.xml", pom("web", packaging="war", deps=dep(G, CORE, "1.0.0") + deps))
    write(root, "src/main/webapp/WEB-INF/web.xml", "<web-app/>")


def _jdbc(p) -> list[str]:
    return xp(p.files["pom.xml"], "/m:project/m:dependencies/m:dependency/m:artifactId")


def test_kept_datasource_gets_spring_jdbc(tmp_path, rules):
    _web(tmp_path)
    managed = lambda g, a: f"{g}:{a}" in JDBC_BOM
    _, p = plan(tmp_path, rules, facts_bom(datasource_kept={"."}, managed=managed))
    arts = _jdbc(p)
    assert "spring-jdbc" in arts and "spring-boot-starter-jdbc" not in arts
    assert dep_version(p.files["pom.xml"], "spring-jdbc") == []
    # not managed by the BOM: not added, item instead
    _, p = plan(tmp_path, rules, facts_bom(datasource_kept={"."}, managed=lambda g, a: False))
    assert "spring-jdbc" not in _jdbc(p)
    assert ("RUNTIME_DEPENDENCY", "org.springframework:spring-jdbc") in [(i.code, i.what) for i in p.items]
    # no kept datasource: nothing
    _, p = plan(tmp_path, rules, facts_bom(managed=managed))
    assert "spring-jdbc" not in _jdbc(p)


def test_spring_jdbc_not_added_when_declared(tmp_path, rules):
    _web(tmp_path, dep("org.springframework", "spring-jdbc", "5.3.39"))
    _, p = plan(tmp_path, rules, facts_bom(datasource_kept={"."}, managed=lambda g, a: f"{g}:{a}" in JDBC_BOM))
    assert _jdbc(p).count("spring-jdbc") == 1


def test_spring_jdbc_not_added_when_the_datasource_moved(tmp_path, rules):
    _web(tmp_path)
    f = facts_bom(datasource_kept={"."}, datasource_moved={"."}, managed=lambda g, a: f"{g}:{a}" in JDBC_BOM)
    _, p = plan(tmp_path, rules, f)
    arts = _jdbc(p)
    assert "spring-boot-starter-jdbc" in arts and "spring-jdbc" not in arts


# --- pins the recipes wrote are not the project's pins ---------------------------------------------------------
SPRING_BOM = {**BOM_VERSIONS, "org.springframework:spring-webmvc": "7.0.8", "org.springframework:spring-jdbc": "7.0.8"}


def _spring_project(root: Path, version: str) -> bytes:
    text = pom("web", props=f"<spring.version>{version}</spring.version>",
               deps=dep(G, CORE, "1.0.0") + dep("org.springframework", "spring-webmvc", "${spring.version}")
               + dep("org.springframework", "spring-jdbc", "${spring.version}")
               + dep("org.postgresql", "postgresql", "42.7.99"))
    write(root, "pom.xml", text)
    return text.encode("utf-8")


def _facts_spring(asis):
    return facts_bom(managed=lambda g, a: f"{g}:{a}" in SPRING_BOM, managed_versions=dict(SPRING_BOM),
                     asis_poms=asis)


def test_a_version_the_recipes_wrote_is_not_a_pin(tmp_path, rules):
    # the fixture shape: uploaded 5.3.39, the Spring recipe wrote 7.0.11 before the upgrade
    uploaded = _spring_project(tmp_path, "5.3.39")
    _spring_project(tmp_path, "7.0.11")
    _, p = plan(tmp_path, rules, _facts_spring({"pom.xml": uploaded}))
    out = p.files["pom.xml"]
    assert dep_version(out, "spring-webmvc") == [] and dep_version(out, "spring-jdbc") == []
    assert xp(out, "/m:project/m:properties/m:spring.version") == []          # orphaned, removed
    # the project's own pin, in the uploaded pom with the same value, stays
    assert dep_version(out, "postgresql") == ["42.7.99"]
    assert p.counts["newer_pins_kept"] == 1


def test_a_pin_the_project_wrote_stays(tmp_path, rules):
    uploaded = _spring_project(tmp_path, "7.0.11")
    _, p = plan(tmp_path, rules, _facts_spring({"pom.xml": uploaded}))
    out = p.files["pom.xml"]
    assert dep_version(out, "spring-webmvc") == ["${spring.version}"]
    assert xp(out, "/m:project/m:properties/m:spring.version") == ["7.0.11"]
    assert p.counts["newer_pins_kept"] == 3


def test_a_pom_without_an_uploaded_counterpart_keeps_no_pin(tmp_path, rules):
    _spring_project(tmp_path, "7.0.11")
    _, p = plan(tmp_path, rules, _facts_spring({}))
    out = p.files["pom.xml"]
    assert dep_version(out, "spring-webmvc") == [] and dep_version(out, "postgresql") == []
    assert p.counts["newer_pins_kept"] == 0


def test_without_uploaded_poms_the_current_pom_counts_as_uploaded(tmp_path, rules):
    _spring_project(tmp_path, "7.0.11")
    _, p = plan(tmp_path, rules, _facts_spring(None))
    assert p.counts["newer_pins_kept"] == 3


def test_bom_property_override_written_by_the_recipes_is_removed(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("web", props="<logback.version>1.5.30</logback.version>",
                                   deps=dep(G, CORE, "1.0.0")))
    uploaded = (tmp_path / "pom.xml").read_bytes()
    write(tmp_path, "pom.xml", pom("web", props="<logback.version>1.5.99</logback.version>",
                                   deps=dep(G, CORE, "1.0.0")))
    _, p = plan(tmp_path, rules, facts_bom(asis_poms={"pom.xml": uploaded}))
    assert xp(p.files["pom.xml"], "/m:project/m:properties/m:logback.version") == []
    _, p = plan(tmp_path, rules, facts_bom(asis_poms={"pom.xml": (tmp_path / "pom.xml").read_bytes()}))
    assert xp(p.files["pom.xml"], "/m:project/m:properties/m:logback.version") == ["1.5.99"]


def test_family_lowering_rule_reads_the_uploaded_value(tmp_path, rules):
    # a family artifact sharing a property a recipe raised: decided on the uploaded value, so it is raised
    text = pom("web", props="<v>1.0.0</v>", deps=dep(G, CORE, "${v}"))
    write(tmp_path, "pom.xml", text)
    uploaded = text.encode()
    write(tmp_path, "pom.xml", text.replace("<v>1.0.0</v>", "<v>9.0.0</v>"))
    _, p = plan(tmp_path, rules, facts_bom(asis_poms={"pom.xml": uploaded}))
    assert xp(p.files["pom.xml"], "/m:project/m:properties/m:v") == [TARGET]


# --- versions from an outside parent, names in items (docs/FW-UPGRADE.md sections 4, 10) ------------------------
CORP_PARENT = ("<parent><groupId>com.example.corp</groupId><artifactId>corp-parent</artifactId>"
               "<version>3.0.0</version></parent>")


def test_family_version_from_an_outside_parent_is_written_in_the_topmost_pom(tmp_path, rules):
    # a version-less family dependency managed by an outside parent must reach the target
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", parent=CORP_PARENT, modules=["a", "b"]))
    for m in ("a", "b"):
        write(tmp_path, f"{m}/pom.xml", pom(m, parent=PARENT, deps=dep(G, CORE) + dep(G, "example-fw-web")))
    _, p = plan(tmp_path, rules)
    root = p.files["pom.xml"]
    assert dep_version(root, CORE, managed=True) == [TARGET]
    assert dep_version(root, "example-fw-web", managed=True) == [TARGET]
    assert "a/pom.xml" not in p.files or dep_version(p.files["a/pom.xml"], CORE) == []
    assert ("PARENT_KEPT", "com.example.corp:corp-parent") in [(i.code, i.what) for i in p.items]


def test_family_version_managed_inside_the_tree_is_not_written_twice(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", parent=CORP_PARENT, modules=["a"],
                                   managed=dep(G, CORE, "1.0.0")))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=dep(G, CORE)))
    _, p = plan(tmp_path, rules)
    assert dep_version(p.files["pom.xml"], CORE, managed=True) == [TARGET]


def test_unsafe_names_never_reach_an_item(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(G, CORE, "1.0.0") + dep(G, "example-fw-x;evil: y", "1.0.0")))
    _, p = plan(tmp_path, rules, facts(published=lambda g, a: a == CORE))
    removed = [i.what for i in p.items if i.code == "REMOVED_MODULE"]
    assert removed == [""]


def test_version_less_bom_artifact_under_a_kept_parent_gets_the_bom_version(tmp_path, rules):
    # corp-parent manages spring-webmvc 6.1.21, the project declares it without a version
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", parent=CORP_PARENT, modules=["a"],
                                   deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=dep("org.springframework", "spring-webmvc")
                                     + dep("org.other", "unmanaged")))
    _, p = plan(tmp_path, rules, facts_bom())
    root = p.files["pom.xml"]
    assert dep_version(root, "spring-webmvc", managed=True) == ["7.0.5"]
    assert dep_version(root, "unmanaged", managed=True) == []
    # under the starter parent nothing is added
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a"], deps=dep(G, CORE, "1.0.0")))
    _, p = plan(tmp_path, rules, facts_bom())
    assert dep_version(p.files["pom.xml"], "spring-webmvc", managed=True) == []


# --- own imports of a BOM the Boot BOM covers (docs/FW-UPGRADE.md section 4, P4) --------------------------------
FW_BOM = ("<dependency><groupId>org.springframework</groupId><artifactId>spring-framework-bom</artifactId>"
          "<version>{v}</version><type>pom</type><scope>import</scope></dependency>")
CLOUD_BOM = ("<dependency><groupId>org.springframework.cloud</groupId><artifactId>spring-cloud-dependencies</artifactId>"
             "<version>2020.0.6</version><type>pom</type><scope>import</scope></dependency>")
BOOT_IMPORTS = {"org.springframework:spring-framework-bom": "7.0.5"}


def facts_imports(imports=BOOT_IMPORTS, **kw) -> PomFacts:
    f = facts_bom(**kw)
    f.bom_imports = None if imports is None else dict(imports)   # field asked for in the report
    return f


def _bom_project(root: Path, managed: str, parent: str = "", props: str = "", profiles: str = "") -> None:
    write(root, "pom.xml", pom("web", parent=parent, managed=managed, props=props, profiles=profiles,
                               deps=dep(G, CORE, "1.0.0") + dep("org.springframework", "spring-webmvc")))


def _imports(data: bytes) -> list[tuple[str, str]]:
    root = parse(data)
    return [(d.findtext("m:artifactId", namespaces=NS), d.findtext("m:version", namespaces=NS))
            for d in root.iter("{http://maven.apache.org/POM/4.0.0}dependency")
            if d.findtext("m:scope", namespaces=NS) == "import"]


def test_own_spring_framework_bom_import_is_removed_under_the_starter_parent(tmp_path, rules):
    # an own spring-framework-bom 6.1 import would keep Spring 6.1 under Spring Boot 4.1
    _bom_project(tmp_path, FW_BOM.format(v="6.1.21") + CLOUD_BOM)
    _, p = plan(tmp_path, rules, facts_imports())
    out = p.files["pom.xml"]
    assert _imports(out) == [("spring-cloud-dependencies", "2020.0.6")]      # not covered by the Boot BOM: kept
    assert dep_version(out, "spring-webmvc") == []
    assert p.counts["managed_versions"] == 1 and p.counts["newer_pins_kept"] == 0


def test_own_bom_import_in_a_property_profile_and_parent(tmp_path, rules):
    prof = ("<profile><id>p</id><dependencyManagement><dependencies>" + FW_BOM.format(v="6.0.0")
            + "</dependencies></dependencyManagement></profile>")
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a"], props="<spring-bom.v>6.1.21</spring-bom.v>",
                                   managed=FW_BOM.format(v="${spring-bom.v}"), profiles=prof))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=dep(G, CORE, "1.0.0")))
    _, p = plan(tmp_path, rules, facts_imports())
    root = p.files["pom.xml"]
    assert _imports(root) == []
    assert xp(root, "/m:project/m:properties/m:spring-bom.v") == []           # only the entry used it


def test_own_bom_import_above_boot_is_a_pin_only_when_uploaded(tmp_path, rules):
    _bom_project(tmp_path, FW_BOM.format(v="7.9.9"))
    uploaded = (tmp_path / "pom.xml").read_bytes()
    _, p = plan(tmp_path, rules, facts_imports(asis_poms={"pom.xml": uploaded}))
    assert _imports(p.files["pom.xml"]) == [("spring-framework-bom", "7.9.9")]
    assert p.counts["newer_pins_kept"] == 1
    # the uploaded pom had 6.1.21; 7.9.9 was written by this run's recipes: not a pin
    _bom_project(tmp_path, FW_BOM.format(v="6.1.21"))
    asis = (tmp_path / "pom.xml").read_bytes()
    _bom_project(tmp_path, FW_BOM.format(v="7.9.9"))
    _, p = plan(tmp_path, rules, facts_imports(asis_poms={"pom.xml": asis}))
    assert _imports(p.files["pom.xml"]) == [] and p.counts["newer_pins_kept"] == 0


def test_own_bom_import_under_a_kept_parent_gets_the_boot_version(tmp_path, rules):
    _bom_project(tmp_path, FW_BOM.format(v="6.1.21"), parent=CORP_PARENT)
    _, p = plan(tmp_path, rules, facts_imports())
    assert ("spring-framework-bom", "7.0.5") in _imports(p.files["pom.xml"])
    assert ("PARENT_KEPT", "com.example.corp:corp-parent") in [(i.code, i.what) for i in p.items]


def test_bom_cover_falls_back_to_the_managed_group_without_bom_imports(tmp_path, rules):
    _bom_project(tmp_path, FW_BOM.format(v="6.1.21") + CLOUD_BOM)
    _, p = plan(tmp_path, rules, facts_imports(imports=None))
    assert _imports(p.files["pom.xml"]) == [("spring-cloud-dependencies", "2020.0.6")]


def test_plain_management_entry_under_a_kept_parent_gets_the_bom_version(tmp_path, rules):
    # the plain (non-import) case of rule 1; the starter-parent case is test_boot_managed_versions_are_removed
    _bom_project(tmp_path, dep("org.springframework", "spring-webmvc", "5.3.39"), parent=CORP_PARENT)
    _, p = plan(tmp_path, rules, facts_imports())
    assert dep_version(p.files["pom.xml"], "spring-webmvc", managed=True) == ["7.0.5"]


BOOT_DEPS = ("<dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-dependencies</artifactId>"
             "<version>{v}</version><type>pom</type><scope>import</scope></dependency>")


def _boot_deps_items(p) -> list[tuple[str, str]]:
    return [(i.code, i.what) for i in p.items if i.what == "org.springframework.boot:spring-boot-dependencies"]


def test_own_boot_bom_import_is_removed_under_an_added_starter_parent(tmp_path, rules):
    # an old Boot line imported by the project would win over the new starter parent's management
    _bom_project(tmp_path, BOOT_DEPS.format(v="2.7.18"))
    _, p = plan(tmp_path, rules, facts_imports())
    out = p.files["pom.xml"]
    assert xp(out, "/m:project/m:parent/m:artifactId") == ["spring-boot-starter-parent"]
    assert _imports(out) == [] and _boot_deps_items(p) == []


def test_own_boot_bom_import_is_removed_under_an_existing_starter_parent(tmp_path, rules):
    sp = ("<parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>"
          "<version>2.7.18</version></parent>")
    _bom_project(tmp_path, BOOT_DEPS.format(v="2.7.18"), parent=sp)
    _, p = plan(tmp_path, rules, facts_imports())
    out = p.files["pom.xml"]
    assert xp(out, "/m:project/m:parent/m:version") == [BOOT] and _imports(out) == []


def test_own_boot_bom_import_in_a_tree_parent_and_a_profile_is_removed(tmp_path, rules):
    prof = ("<profile><id>p</id><dependencyManagement><dependencies>" + BOOT_DEPS.format(v="2.5.0")
            + "</dependencies></dependencyManagement></profile>")
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a"], props="<sb.v>2.7.18</sb.v>",
                                   managed=BOOT_DEPS.format(v="${sb.v}"), profiles=prof))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=dep(G, CORE, "1.0.0")))
    _, p = plan(tmp_path, rules, facts_imports())
    root = p.files["pom.xml"]
    assert _imports(root) == [] and xp(root, "/m:project/m:properties/m:sb.v") == []


def test_own_boot_bom_import_above_the_target_is_a_pin_with_an_item(tmp_path, rules):
    _bom_project(tmp_path, BOOT_DEPS.format(v="4.9.0"))
    uploaded = (tmp_path / "pom.xml").read_bytes()
    _, p = plan(tmp_path, rules, facts_imports(asis_poms={"pom.xml": uploaded}))
    assert _imports(p.files["pom.xml"]) == [("spring-boot-dependencies", "4.9.0")]
    assert p.counts["newer_pins_kept"] == 1 and len(_boot_deps_items(p)) == 1
    # the same value written by this run's recipes is not a pin
    _bom_project(tmp_path, BOOT_DEPS.format(v="2.7.18"))
    asis = (tmp_path / "pom.xml").read_bytes()
    _bom_project(tmp_path, BOOT_DEPS.format(v="4.9.0"))
    _, p = plan(tmp_path, rules, facts_imports(asis_poms={"pom.xml": asis}))
    assert _imports(p.files["pom.xml"]) == [] and _boot_deps_items(p) == []


def test_own_boot_bom_import_under_a_kept_parent_is_set_to_the_target(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", parent=CORP_PARENT, modules=["a"],
                                   deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, managed=BOOT_DEPS.format(v="2.7.18")))
    _, p = plan(tmp_path, rules, facts_imports())
    assert _imports(p.files["a/pom.xml"]) == [("spring-boot-dependencies", BOOT)]


def test_estimate_without_the_import_list_matches_equal_groups_only(tmp_path, rules):
    gax = ("<dependency><groupId>com.google.api</groupId><artifactId>gax-bom</artifactId><version>2.0.0</version>"
           "<type>pom</type><scope>import</scope></dependency>")
    _bom_project(tmp_path, gax + FW_BOM.format(v="6.1.21"))
    managed = {**BOM_VERSIONS, "com.google.api.grpc:proto-google-common-protos": "2.50.0"}
    _, p = plan(tmp_path, rules, facts_imports(imports=None, managed_versions=managed,
                                                managed=lambda g, a: f"{g}:{a}" in managed))
    # a sub-group of Spring Boot's does not make gax-bom covered; spring-framework-bom's group is managed itself
    assert _imports(p.files["pom.xml"]) == [("gax-bom", "2.0.0")]


# --- a version raised where Maven resolves it (docs/FW-UPGRADE.md section 4, P2) ----------------------------------
def test_child_override_of_a_managed_version_property_is_raised(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["app"], props="<fwv>2.0.0</fwv>",
                                   managed=dep(G, CORE, "${fwv}")))
    write(tmp_path, "app/pom.xml", pom("app", parent=PARENT, props="<fwv>1.0.0</fwv>", deps=dep(G, CORE)))
    _, p = plan(tmp_path, rules)
    assert xp(p.files["app/pom.xml"], "/m:project/m:properties/m:fwv") == [TARGET]
    assert xp(p.files.get("pom.xml", (tmp_path / "pom.xml").read_bytes()), "/m:project/m:properties/m:fwv") == [TARGET]


def test_child_override_of_an_inherited_dependency_version_is_raised(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["app"], props="<fwv>1.0.0</fwv>",
                                   deps=dep(G, CORE, "${fwv}")))
    write(tmp_path, "app/pom.xml", pom("app", parent=PARENT, props="<fwv>1.5.0</fwv>"))
    _, p = plan(tmp_path, rules)
    assert xp(p.files["app/pom.xml"], "/m:project/m:properties/m:fwv") == [TARGET]
    assert xp(p.files["pom.xml"], "/m:project/m:properties/m:fwv") == [TARGET]


def test_child_override_is_not_lowered_nor_raised_when_shared(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a", "b"], props="<fwv>1.0.0</fwv>",
                                   managed=dep(G, CORE, "${fwv}")))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, props="<fwv>3.0.0</fwv>", deps=dep(G, CORE)))
    write(tmp_path, "b/pom.xml", pom("b", parent=PARENT, props="<fwv>1.0.0</fwv>",
                                     deps=dep(G, CORE) + dep("org.other", "lib", "${fwv}")))
    _, p = plan(tmp_path, rules)
    assert "a/pom.xml" not in p.files or xp(p.files["a/pom.xml"], "/m:project/m:properties/m:fwv") == ["3.0.0"]
    assert "b/pom.xml" not in p.files or xp(p.files["b/pom.xml"], "/m:project/m:properties/m:fwv") == ["1.0.0"]


def test_the_projects_own_module_is_never_a_removed_family_module(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["example-fw-ext", "app"]))
    write(tmp_path, "example-fw-ext/pom.xml",
          pom("example-fw-ext", group=G, version="3.0.0", parent=PARENT, deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "app/pom.xml", pom("app", parent=PARENT, deps=dep(G, "example-fw-ext", "3.0.0")
                                       + dep(G, CORE, "1.0.0")))
    _, p = plan(tmp_path, rules, facts(published=lambda g, a: a == CORE))
    assert [i for i in p.items if i.code == "REMOVED_MODULE"] == []
    assert dep_version(p.files["app/pom.xml"], "example-fw-ext") == ["3.0.0"]


def _reader_only_pom(artifact: str) -> bytes:
    """A pom `read_tree` can read and the pom editor cannot: saved as UTF-8 with a BOM, declared UTF-16 (what some
    Windows tools write), with a comment in cp949. The reader goes by the BOM and replaces the bad bytes; the editor
    takes the BOM off first and then goes by the declaration."""
    text = pom(artifact, parent=PARENT, encoding="UTF-16", comment="NOTE")
    raw = text.encode("ascii").replace(b"NOTE", "\ubc30\uce58".encode("cp949"))
    return b"\xef\xbb\xbf" + raw + b"\n" * (len(raw) % 2)          # UTF-16 only decodes an even number of bytes


def test_every_pom_the_editor_cannot_parse_is_named(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a", "b"], deps=dep(G, CORE, "1.0.0")))
    for m in ("a", "b"):
        write(tmp_path, f"{m}/pom.xml", "").write_bytes(_reader_only_pom(m))
        with pytest.raises(PomEditError):
            PomEditor(tmp_path / m / "pom.xml")
    tree = read_tree(tmp_path, rules)
    assert set(tree.poms) == {"pom.xml", "a/pom.xml", "b/pom.xml"} and tree.problems == []
    _, p = plan(tmp_path, rules)
    assert [(i.file, i.what) for i in p.items if i.code == "UNREADABLE"] == \
        [("a/pom.xml", "not-parsed"), ("b/pom.xml", "not-parsed")]
    assert list(p.files) == ["pom.xml"]


def test_every_pom_the_tree_reader_cannot_parse_is_named(tmp_path, rules):
    # the ordinary malformed pom: named by read_tree, never twice
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a", "b"], deps=dep(G, CORE, "1.0.0")))
    for m in ("a", "b"):
        write(tmp_path, f"{m}/pom.xml", "<project><x></project>")
    _, p = plan(tmp_path, rules)
    assert [(i.file, i.what) for i in p.items if i.code == "UNREADABLE"] == \
        [("a/pom.xml", "not-parsed"), ("b/pom.xml", "not-parsed")]


@pytest.mark.parametrize("generated", ["", "pom.xml"])
def test_every_top_pom_that_keeps_the_same_outside_parent_is_named(tmp_path, rules, generated):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a", "b"]))
    for m in ("a", "b"):
        write(tmp_path, f"{m}/pom.xml", pom(m, parent=CORP, deps=dep(G, CORE, "1.0.0")))
    s = upgradable_summary(tmp_path, rules, core_match, generated)
    p = plan_poms(tmp_path, s, rules, facts_bom(), generated)
    assert [(i.file, i.what) for i in p.items if i.code == "PARENT_KEPT"] == \
        [("a/pom.xml", "com.example.corp:corp-parent"), ("b/pom.xml", "com.example.corp:corp-parent")]


def test_an_artifact_of_two_poms_stays_one_item(tmp_path, rules):
    # these items are about the artifact, not the pom: one notice is enough
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a", "b"], deps=dep(G, CORE, "1.0.0")))
    for m in ("a", "b"):
        write(tmp_path, f"{m}/pom.xml", pom(m, parent=PARENT, packaging="war", deps=dep(G, "example-fw-mongo", "1.0.0")))
        write(tmp_path, f"{m}/src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    _, p = plan(tmp_path, rules, facts(published=lambda g, a: a != "example-fw-mongo", runtime_versions={}))
    assert [(i.file, i.what) for i in p.items if i.code == "REMOVED_MODULE"] == \
        [("a/pom.xml", f"{G}:example-fw-mongo")]
    runtime = [i.what for i in p.items if i.code == "RUNTIME_DEPENDENCY"]
    assert runtime and len(runtime) == len(set(runtime))
