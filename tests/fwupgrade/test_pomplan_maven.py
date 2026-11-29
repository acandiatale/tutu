"""Planned poms handed to real Maven, offline (docs/FW-UPGRADE.md section 4).

1. A small classic war on the framework: the upgraded pom must be a valid Maven model with the Spring Boot 4.1.0
   starter parent (``help:effective-pom``). Its framework artifact is at a target version installed nowhere, so the
   model is checked without resolving dependencies.
2. The same shape without a framework dependency (the core artifact sits only in a profile that is not active, so
   Maven never resolves it, while the content rule still sees a framework project): ``mvn -o -DskipTests package`` must build a war repackaged by the Boot plugin.

Version facts come from the real Boot BOM (``sbmig.build.boot_bom.load_boot_bom_facts``). Skipped with a reason when
Maven, a JDK 21 or the local repository lacks what is needed."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest
from lxml import etree

from sbmig.build import mvn as mvnmod
from sbmig.build.boot_bom import load_boot_bom_facts
from sbmig.core.config import load_config
from sbmig.fwupgrade.model import PomFacts
from sbmig.fwupgrade.modules import upgradable_summary
from sbmig.fwupgrade.pomplan import plan_poms
from sbmig.fwupgrade.rules import load_rules

pytestmark = pytest.mark.integration

BOOT = "4.1.0"
TARGET = "7.7.7"
G, CORE = "com.example.fw", "example-fw-core"
HELP = "org.apache.maven.plugins:maven-help-plugin:3.5.1"
DEFAULT_JDK21 = "/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-21.0.1/Contents/Home"
OFFLINE_WORDS = ("has not been downloaded", "offline mode", "Could not resolve", "Could not transfer",
                 "Non-resolvable", "Cannot access")
NS = {"m": "http://maven.apache.org/POM/4.0.0"}


def _jdk21() -> str | None:
    for home in (os.environ.get("JAVA21_HOME", ""), os.environ.get("SBMIG_TEST_JAVA21_HOME", ""), DEFAULT_JDK21):
        java = Path(home.strip()) / "bin" / "java" if home.strip() else None
        if java is None or not java.is_file():
            continue
        cp = subprocess.run([str(java), "-version"], capture_output=True, text=True, timeout=60, check=False)
        if re.search(r'version "21[."]', cp.stderr + cp.stdout):
            return home.strip()
    return None


@pytest.fixture(scope="module")
def env():
    if shutil.which("mvn") is None:
        pytest.skip("Maven (mvn) is not on PATH")
    jdk = _jdk21()
    if jdk is None:
        pytest.skip("no JDK 21 (set JAVA21_HOME)")
    cfg = load_config(overrides={"artifacts": {"parent": {"group_id": "g", "artifact_id": "a"}},
                                 "build": {"mvn": "mvn", "java_home": jdk}})
    ok, detail = mvnmod.maven_available(cfg)
    if not ok:
        pytest.skip(f"Maven does not start: {detail}")
    repo = mvnmod.local_repo_path(cfg)
    need = [f"org/springframework/boot/spring-boot-starter-parent/{BOOT}",
            f"org/springframework/boot/spring-boot-dependencies/{BOOT}",
            "org/apache/maven/plugins/maven-help-plugin/3.5.1"]
    missing = [n for n in need if not (repo / n).is_dir()]
    if missing:
        pytest.skip(f"the local repository {repo} lacks {', '.join(missing)}")
    if (repo / "com/example/fw/example-fw-core" / TARGET).exists():
        pytest.skip(f"{G}:{CORE}:{TARGET} exists in the local repository; the test needs a version installed nowhere")
    bom = load_boot_bom_facts(cfg, BOOT)
    if bom.empty:
        pytest.skip(f"Boot BOM {BOOT} facts unavailable: {'; '.join(bom.sources)}")
    return cfg, bom


def _facts(bom, **kw) -> PomFacts:
    return PomFacts(target_version=TARGET, boot_version=BOOT, java_version="21",
                    managed=lambda g, a: f"{g}:{a}" in bom.managed, bom_properties=set(bom.properties),
                    managed_versions=dict(bom.managed), bom_property_values=dict(bom.properties), **kw)


def _mvn(cfg, project: Path, args: list[str]) -> tuple[int, str, list[str]]:
    cmd = mvnmod.with_project_mvn(cfg, mvnmod.base_command(cfg) + ["-o", "-q", "-B", *args], project, top=project)
    cp = subprocess.run(cmd, cwd=str(project), check=False, env=mvnmod.mvn_env(cfg), capture_output=True,
                        timeout=600, stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    return cp.returncode, cp.stdout + cp.stderr, cmd


def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _classic(root: Path, *, framework_dep: bool) -> None:
    fw_dep = (f"<dependency><groupId>{G}</groupId><artifactId>{CORE}</artifactId>"
              "<version>${example-fw.version}</version></dependency>") if framework_dep else ""
    # the project built without the framework keeps the core only in an inactive profile: Maven never resolves it
    profile = "" if framework_dep else (
        f"<profiles><profile><id>fw</id><dependencies><dependency><groupId>{G}</groupId>"
        f"<artifactId>{CORE}</artifactId><version>${{example-fw.version}}</version></dependency>"
        "</dependencies></profile></profiles>")
    _write(root, "pom.xml", f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0"
         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         xsi:schemaLocation="http://maven.apache.org/POM/4.0.0 https://maven.apache.org/xsd/maven-4.0.0.xsd">
    <modelVersion>4.0.0</modelVersion>
    <!-- classic web application on the framework -->
    <groupId>com.example.shop</groupId>
    <artifactId>shop-web</artifactId>
    <version>1.0.0</version>
    <packaging>war</packaging>

    <properties>
        <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
        <example-fw.version>1.0.0</example-fw.version>
        <jackson.version>2.9.0</jackson.version>
        <spring.version>4.3.30.RELEASE</spring.version>
    </properties>

    <dependencyManagement>
        <dependencies>
            <dependency>
                <groupId>{G}</groupId>
                <artifactId>{CORE}</artifactId>
                <version>${{example-fw.version}}</version>
            </dependency>
        </dependencies>
    </dependencyManagement>

    <dependencies>
        {fw_dep}
        <dependency>
            <groupId>org.springframework</groupId>
            <artifactId>spring-webmvc</artifactId>
            <version>${{spring.version}}</version>
        </dependency>
        <dependency>
            <groupId>javax.servlet</groupId>
            <artifactId>jstl</artifactId>
            <version>1.2</version>
        </dependency>
        <dependency>
            <groupId>taglibs</groupId>
            <artifactId>standard</artifactId>
            <version>1.1.2</version>
        </dependency>
        <dependency>
            <groupId>com.fasterxml.jackson.core</groupId>
            <artifactId>jackson-databind</artifactId>
            <version>${{jackson.version}}</version>
        </dependency>
    </dependencies>

    <build>
        <plugins>
            <plugin>
                <groupId>org.apache.maven.plugins</groupId>
                <artifactId>maven-war-plugin</artifactId>
                <version>2.2</version>
            </plugin>
        </plugins>
    </build>
    {profile}
</project>
""")
    _write(root, "src/main/webapp/WEB-INF/web.xml", "<web-app/>\n")
    _write(root, "src/main/webapp/WEB-INF/jsp/list.jsp",
           '<%@ taglib prefix="c" uri="http://java.sun.com/jsp/jstl/core" %>\n<c:out value="ok"/>\n')
    _write(root, "src/main/java/com/example/shop/ShopApplication.java", """package com.example.shop;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
public class ShopApplication {
    public static void main(String[] args) {
        SpringApplication.run(ShopApplication.class, args);
    }
}
""")


def _plan(root: Path, facts: PomFacts):
    rules = load_rules("Example")
    summary = upgradable_summary(root, rules, lambda g, a: a == CORE)
    assert summary.framework and summary.upgradable, summary.reason
    plan = plan_poms(root, summary, rules, facts)
    for rel, data in plan.files.items():
        (root / rel).write_bytes(data)
    return plan


def test_upgraded_pom_is_a_valid_maven_model(tmp_path, env):
    cfg, bom = env
    _classic(tmp_path, framework_dep=True)
    plan = _plan(tmp_path, _facts(bom, runtime_versions={"org.jboss:jboss-vfs": "3.3.2.Final"}))
    assert list(plan.files) == ["pom.xml"]
    out = tmp_path / "effective.xml"
    code, text, cmd = _mvn(cfg, tmp_path, [f"{HELP}:effective-pom", f"-Doutput={out}"])
    print(f"\n$ {' '.join(cmd)} -> exit {code}")
    if code != 0 and any(w in text for w in OFFLINE_WORDS):
        pytest.skip(f"Maven offline lacks something: {text[-1500:]}")
    assert code == 0, text[-6000:]
    eff = etree.parse(str(out), etree.XMLParser(resolve_entities=False, no_network=True)).getroot()

    def one(path: str) -> str:
        found = eff.xpath(path, namespaces=NS)
        assert found, path
        return (found[0].text or "").strip()

    dep = "/m:project/m:dependencies/m:dependency[m:artifactId='{}']/m:version"
    assert one(dep.format(CORE)) == TARGET
    assert one(dep.format("spring-webmvc")) == bom.managed["org.springframework:spring-webmvc"]
    assert one(dep.format("jackson-databind")) == bom.managed["com.fasterxml.jackson.core:jackson-databind"]
    assert one("/m:project/m:packaging") == "war"
    assert one("/m:project/m:parent/m:version") == BOOT
    assert one("/m:project/m:properties/m:java.version") == "21"
    plugin = "/m:project/m:build/m:plugins/m:plugin[m:artifactId='{}']"
    assert one(plugin.format("spring-boot-maven-plugin") + "/m:version") == BOOT
    war = plugin.format("maven-war-plugin")
    assert one(war + "/m:configuration/m:failOnMissingWebXml") == "false"
    assert one(war + "/m:version") != "2.2"
    tomcat = "/m:project/m:dependencies/m:dependency[m:artifactId='spring-boot-starter-tomcat']/m:scope"
    assert one(tomcat) == "provided"
    # the javax JSTL jars are gone, the jakarta pair is there; the orphaned spring.version is gone
    groups = [(d.findtext("m:groupId", namespaces=NS), d.findtext("m:artifactId", namespaces=NS))
              for d in eff.xpath("/m:project/m:dependencies/m:dependency", namespaces=NS)]
    assert ("javax.servlet", "jstl") not in groups and ("taglibs", "standard") not in groups, groups
    assert ("jakarta.servlet.jsp.jstl", "jakarta.servlet.jsp.jstl-api") in groups
    assert ("org.glassfish.web", "jakarta.servlet.jsp.jstl") in groups
    assert not eff.xpath("/m:project/m:properties/m:spring.version", namespaces=NS)


def test_upgraded_war_builds_with_the_boot_plugin(tmp_path, env):
    cfg, bom = env
    _classic(tmp_path, framework_dep=False)
    plan = _plan(tmp_path, _facts(bom))
    assert [(i.code, i.what) for i in plan.items] == [("RUNTIME_DEPENDENCY", "org.jboss:jboss-vfs")]
    code, text, cmd = _mvn(cfg, tmp_path, ["-DskipTests", "package"])
    print(f"\n$ {' '.join(cmd)} -> exit {code}")
    if code != 0 and any(w in text for w in OFFLINE_WORDS):
        pytest.skip(f"Maven offline lacks a dependency of the Boot {BOOT} web starter: {text[-1500:]}")
    assert code == 0, text[-6000:]
    war = tmp_path / "target" / "shop-web-1.0.0.war"
    assert war.is_file(), sorted(p.name for p in (tmp_path / "target").iterdir())
    with zipfile.ZipFile(war) as zf:
        names = zf.namelist()
        manifest = zf.read("META-INF/MANIFEST.MF").decode("utf-8", "replace")
    assert "Main-Class: org.springframework.boot.loader.launch.WarLauncher" in manifest, manifest
    assert "Start-Class: com.example.shop.ShopApplication" in manifest
    libs = [n.rsplit("/", 1)[-1] for n in names if n.startswith("WEB-INF/lib/")]
    provided = [n.rsplit("/", 1)[-1] for n in names if n.startswith("WEB-INF/lib-provided/")]
    assert any(x.startswith("spring-webmvc-7.") for x in libs), libs
    assert any(x.startswith("jakarta.servlet.jsp.jstl-") for x in libs), libs
    assert not any(x.startswith(("jstl-", "standard-")) for x in libs), libs
    assert any(x.startswith("tomcat-embed-jasper-") for x in provided), provided
    assert "WEB-INF/jsp/list.jsp" in names


def _effective(cfg, root: Path):
    out = root / "effective.xml"
    code, text, cmd = _mvn(cfg, root, [f"{HELP}:effective-pom", f"-Doutput={out}"])
    print(f"\n$ {' '.join(cmd)} -> exit {code}")
    if code != 0 and any(w in text for w in OFFLINE_WORDS):
        pytest.skip(f"Maven offline lacks something: {text[-1500:]}")
    assert code == 0, text[-6000:]
    return etree.parse(str(out), etree.XMLParser(resolve_entities=False, no_network=True)).getroot()


def _small(root: Path, head: str = "", props: str = "", deps: str = "", build: str = "") -> None:
    _write(root, "pom.xml", f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    {head}
    <groupId>com.example.shop</groupId>
    <artifactId>shop-lib</artifactId>
    <version>1.0.0</version>
    <properties>{props}</properties>
    <dependencies>
        <dependency><groupId>{G}</groupId><artifactId>{CORE}</artifactId><version>1.0.0</version></dependency>
        {deps}
    </dependencies>
    {build}
</project>
""")


def _versions(eff, artifact: str, managed: bool = False) -> list[str]:
    base = "/m:project/m:dependencyManagement/m:dependencies" if managed else "/m:project/m:dependencies"
    return [(e.text or "").strip() for e in
            eff.xpath(f"{base}/m:dependency[m:artifactId='{artifact}']/m:version", namespaces=NS)]


def test_outside_parent_keeps_its_management_but_loses_to_bom_versions(tmp_path, env):
    # corp-parent outside the tree manages spring-webmvc 5.3.39
    cfg, bom = env
    _write(tmp_path, "corp-parent/pom.xml", """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>
  <groupId>com.example.corp</groupId><artifactId>corp-parent</artifactId><version>1</version><packaging>pom</packaging>
  <dependencyManagement><dependencies>
    <dependency><groupId>org.springframework</groupId><artifactId>spring-webmvc</artifactId><version>5.3.39</version>
    </dependency></dependencies></dependencyManagement>
</project>
""")
    root = tmp_path / "p"
    _small(root, head="<parent><groupId>com.example.corp</groupId><artifactId>corp-parent</artifactId>"
                      "<version>1</version><relativePath>../corp-parent/pom.xml</relativePath></parent>",
           deps="<dependency><groupId>org.springframework</groupId><artifactId>spring-webmvc</artifactId>"
                "<version>6.1.21</version></dependency>")
    plan = _plan(root, _facts(bom))
    assert ("PARENT_KEPT", "com.example.corp:corp-parent") in [(i.code, i.what) for i in plan.items]
    eff = _effective(cfg, root)
    assert _versions(eff, "spring-webmvc") == [bom.managed["org.springframework:spring-webmvc"]]


def test_pins_newer_than_the_bom_survive(tmp_path, env):
    # pins above the BOM stay
    cfg, bom = env
    _small(tmp_path, props="<logback.version>1.5.99</logback.version>",
           deps="<dependency><groupId>org.postgresql</groupId><artifactId>postgresql</artifactId>"
                "<version>42.7.99</version></dependency>")
    plan = _plan(tmp_path, _facts(bom))
    assert plan.counts["newer_pins_kept"] == 2
    eff = _effective(cfg, tmp_path)
    assert _versions(eff, "postgresql") == ["42.7.99"]
    assert _versions(eff, "logback-classic", managed=True) == ["1.5.99"]


def test_resource_filtering_still_replaces_dollar_tokens(tmp_path, env):
    # the starter parent filters with @...@ only
    cfg, bom = env
    _small(tmp_path, build="<build><resources><resource><directory>src/main/resources</directory>"
                           "<filtering>true</filtering></resource></resources></build>")
    _write(tmp_path, "src/main/resources/app-info.properties",
           "app.version=${project.version}\napp.name=@project.artifactId@\n")
    _plan(tmp_path, _facts(bom))
    code, text, cmd = _mvn(cfg, tmp_path, ["process-resources"])
    print(f"\n$ {' '.join(cmd)} -> exit {code}")
    if code != 0 and any(w in text for w in OFFLINE_WORDS):
        pytest.skip(f"Maven offline lacks maven-resources-plugin of Boot {BOOT}: {text[-1500:]}")
    assert code == 0, text[-6000:]
    out = (tmp_path / "target/classes/app-info.properties").read_text(encoding="utf-8")
    assert out == "app.version=1.0.0\napp.name=shop-lib\n", out


def test_family_version_managed_by_an_outside_parent_reaches_the_target(tmp_path, env):
    # the core declared without a version, the outside parent manages 1.0.0
    cfg, bom = env
    _write(tmp_path, "corp-parent/pom.xml", f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>
  <groupId>com.example.corp</groupId><artifactId>corp-parent</artifactId><version>3.0.0</version><packaging>pom</packaging>
  <dependencyManagement><dependencies>
    <dependency><groupId>{G}</groupId><artifactId>{CORE}</artifactId><version>1.0.0</version></dependency>
  </dependencies></dependencyManagement>
</project>
""")
    root = tmp_path / "p"
    _write(root, "pom.xml", f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <parent><groupId>com.example.corp</groupId><artifactId>corp-parent</artifactId><version>3.0.0</version>
        <relativePath>../corp-parent/pom.xml</relativePath></parent>
    <groupId>com.example.shop</groupId>
    <artifactId>shop-lib</artifactId>
    <version>1.0.0</version>
    <dependencies>
        <dependency><groupId>{G}</groupId><artifactId>{CORE}</artifactId></dependency>
    </dependencies>
</project>
""")
    eff_before = _effective(cfg, root)
    assert _versions(eff_before, CORE) == ["1.0.0"]
    _plan(root, _facts(bom))
    eff = _effective(cfg, root)
    assert _versions(eff, CORE) == [TARGET]


def test_own_spring_framework_bom_import_gives_way_to_the_boot_bom(tmp_path, env):
    # the project imports spring-framework-bom 6.1.21 itself
    from sbmig.fwupgrade.pomplan import boot_bom_imports
    cfg, bom = env
    imports = boot_bom_imports(cfg, BOOT)
    if "org.springframework:spring-framework-bom" not in imports:
        pytest.skip(f"the Boot BOM {BOOT} pom does not list spring-framework-bom as an import here: {imports}")
    _small(tmp_path, deps="<dependency><groupId>org.springframework</groupId><artifactId>spring-webmvc</artifactId>"
                          "</dependency>")
    text = (tmp_path / "pom.xml").read_text(encoding="utf-8").replace("<dependencies>", """<dependencyManagement>
        <dependencies>
            <dependency>
                <groupId>org.springframework</groupId>
                <artifactId>spring-framework-bom</artifactId>
                <version>6.1.21</version>
                <type>pom</type>
                <scope>import</scope>
            </dependency>
        </dependencies>
    </dependencyManagement>
    <dependencies>""", 1)
    (tmp_path / "pom.xml").write_text(text, encoding="utf-8")
    facts = _facts(bom)
    facts.bom_imports = imports
    _plan(tmp_path, facts)
    eff = _effective(cfg, tmp_path)
    spring = {(d.findtext("m:artifactId", namespaces=NS), d.findtext("m:version", namespaces=NS))
              for d in eff.xpath("/m:project/m:dependencyManagement/m:dependencies/m:dependency"
                                 "[m:groupId='org.springframework']", namespaces=NS)}
    versions = {v for a, v in spring if a.startswith("spring-") and a != "spring-framework-bom"}
    assert versions == {imports["org.springframework:spring-framework-bom"]}, sorted(spring)
    assert _versions(eff, "spring-webmvc") == [imports["org.springframework:spring-framework-bom"]]


def test_own_old_boot_bom_import_gives_way_to_the_starter_parent(tmp_path, env):
    # an own import of spring-boot-dependencies 2.7.18 would win over the starter parent's management
    cfg, bom = env
    if not (mvnmod.local_repo_path(cfg) / "org/springframework/boot/spring-boot-dependencies/2.7.18").is_dir():
        pytest.skip("spring-boot-dependencies 2.7.18 is not in the local repository")
    _small(tmp_path, deps="<dependency><groupId>org.springframework.boot</groupId>"
                          "<artifactId>spring-boot-starter-web</artifactId></dependency>")
    text = (tmp_path / "pom.xml").read_text(encoding="utf-8").replace("<dependencies>", """<dependencyManagement>
        <dependencies>
            <dependency>
                <groupId>org.springframework.boot</groupId>
                <artifactId>spring-boot-dependencies</artifactId>
                <version>2.7.18</version>
                <type>pom</type>
                <scope>import</scope>
            </dependency>
        </dependencies>
    </dependencyManagement>
    <dependencies>""", 1)
    (tmp_path / "pom.xml").write_text(text, encoding="utf-8")
    assert _versions(_effective(cfg, tmp_path), "spring-boot-starter-web") == ["2.7.18"]
    _plan(tmp_path, _facts(bom))
    eff = _effective(cfg, tmp_path)
    boot = {(d.findtext("m:artifactId", namespaces=NS), d.findtext("m:version", namespaces=NS))
            for d in eff.xpath("/m:project/m:dependencyManagement/m:dependencies/m:dependency"
                               "[m:groupId='org.springframework.boot']", namespaces=NS)}
    assert {v for _a, v in boot} == {BOOT}, sorted(boot)[:10]
    assert _versions(eff, "spring-boot-starter-web") == [BOOT]


def test_child_override_of_a_managed_version_reaches_the_target(tmp_path, env):
    # the root manages the core at ${fwv}=2.0.0, the module overrides fwv=1.0.0: Maven resolves 1.0.0 in the module
    cfg, bom = env
    _write(tmp_path, "pom.xml", f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <groupId>com.example.shop</groupId>
    <artifactId>shop</artifactId>
    <version>1.0.0</version>
    <packaging>pom</packaging>
    <modules><module>app</module></modules>
    <properties><fwv>2.0.0</fwv></properties>
    <dependencyManagement><dependencies>
        <dependency><groupId>{G}</groupId><artifactId>{CORE}</artifactId><version>${{fwv}}</version></dependency>
    </dependencies></dependencyManagement>
</project>
""")
    _write(tmp_path, "app/pom.xml", f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <parent><groupId>com.example.shop</groupId><artifactId>shop</artifactId><version>1.0.0</version></parent>
    <artifactId>app</artifactId>
    <properties><fwv>1.0.0</fwv></properties>
    <dependencies>
        <dependency><groupId>{G}</groupId><artifactId>{CORE}</artifactId></dependency>
    </dependencies>
</project>
""")
    assert _versions(_effective(cfg, tmp_path / "app"), CORE) == ["1.0.0"]
    _plan(tmp_path, _facts(bom))
    assert _versions(_effective(cfg, tmp_path / "app"), CORE) == [TARGET]


def test_library_of_a_kept_class_is_resolved_after_the_plan(tmp_path, env):
    # the kept XML needs commons-dbcp, the pom does not declare it: the plan adds it and Maven resolves it
    cfg, bom = env
    if not (mvnmod.local_repo_path(cfg) / "commons-dbcp/commons-dbcp/1.4").is_dir():
        pytest.skip("commons-dbcp 1.4 is not in the local repository")
    # the core sits in an inactive profile only, so that Maven resolves nothing installed nowhere
    _write(tmp_path, "pom.xml", f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <groupId>com.example.shop</groupId>
    <artifactId>shop-lib</artifactId>
    <version>1.0.0</version>
    <profiles><profile><id>fw</id><dependencies>
        <dependency><groupId>{G}</groupId><artifactId>{CORE}</artifactId><version>1.0.0</version></dependency>
    </dependencies></profile></profiles>
</project>
""")
    facts = _facts(bom, runtime_versions={"commons-dbcp:commons-dbcp": "1.4"})
    facts.kept_libraries = {".": {"commons-dbcp:commons-dbcp"}}
    _plan(tmp_path, facts)
    eff = _effective(cfg, tmp_path)
    assert _versions(eff, "commons-dbcp") == ["1.4"]
    out = tmp_path / "deps.txt"
    code, text, _cmd = _mvn(cfg, tmp_path, ["org.apache.maven.plugins:maven-dependency-plugin:3.8.1:list",
                                           f"-DoutputFile={out}",
                                           "-DexcludeTransitive=true"])
    if code != 0 and any(w in text for w in OFFLINE_WORDS):
        pytest.skip(f"Maven offline lacks something: {text[-1500:]}")
    assert code == 0, text[-4000:]
    assert "commons-dbcp:commons-dbcp:jar:1.4" in out.read_text(encoding="utf-8")
