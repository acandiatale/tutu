"""v2.1z-cs: the finishing composites of the end-of-life libraries (Hystrix, Sleuth, Springfox), run by the REAL
rewrite-maven-plugin with the recipe list the planner makes, on small projects that each live in their own git
repository (OpenRewrite changes nothing in a project that an enclosing repository ignores). Single module and reactor,
asserting on the poms, the sources and the setting files afterwards. Marked `integration` (real Maven, JDK 21,
network or a warm local repository).

Set SBMIG_EOL_IT_KEEP=<dir> to copy every converted tree there for reading."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from lxml import etree

import sbmig.rewrite.runner as runner_mod
from sbmig.build.repo_versions import RepositoryLookup as REAL_LOOKUP      # captured before the root conftest patches it
from sbmig.rewrite import recipe_versions
from sbmig.core.models import CaseType
from sbmig.core.workspace import Workspace
from sbmig.plan.planner import _Facts, transform_recipes
from sbmig.rewrite import OpenRewriteRunner

pytestmark = pytest.mark.integration

JDK21 = Path(os.environ.get("SBMIG_TEST_JAVA21_HOME",
                            "/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-21.0.1/Contents/Home"))
G = "com.example.eoltest"
NS = {"m": "http://maven.apache.org/POM/4.0.0"}
BOOT_PARENT = """<parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>
    <version>2.7.18</version><relativePath/></parent>"""
CLOUD_BOM = """<dependencyManagement><dependencies>
      <dependency><groupId>org.springframework.cloud</groupId><artifactId>spring-cloud-dependencies</artifactId>
        <version>2021.0.9</version><type>pom</type><scope>import</scope></dependency>
    </dependencies></dependencyManagement>"""


def _d(g: str, a: str, v: str = "", extra: str = "") -> str:
    return (f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId>"
            + (f"<version>{v}</version>" if v else "") + extra + "</dependency>")


HYSTRIX_DEP = _d("org.springframework.cloud", "spring-cloud-starter-netflix-hystrix", "2.2.10.RELEASE")
ZIPKIN_DEP = _d("org.springframework.cloud", "spring-cloud-sleuth-zipkin")
SPRINGFOX_DEP = _d("io.springfox", "springfox-boot-starter", "3.0.0")
WEB_DEP = _d("org.springframework.boot", "spring-boot-starter-web")

SERVICE = """package com.example.eol.api;
import com.netflix.hystrix.contrib.javanica.annotation.HystrixCommand;
import org.springframework.stereotype.Service;
@Service
public class LedgerService {
    @HystrixCommand(fallbackMethod = "ledgerFallback")
    public String ledger(String id) { return "ledger-" + id; }
    public String ledgerFallback(String id) { return "none"; }
}
"""
INVOICE_DTO = """package com.example.eol.api;
import io.swagger.annotations.ApiModel;
@ApiModel("An invoice")
public class InvoiceDto { public String id; }
"""
CONTROLLER = """package com.example.eol.web;
import io.swagger.annotations.Api;
import io.swagger.annotations.ApiOperation;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
@Api(tags = "invoices")
@RestController
public class InvoiceController {
    @ApiOperation("An invoice")
    @GetMapping("/invoice")
    public String invoice() { return "i"; }
}
"""
SWAGGER_CONFIG = """package com.example.eol.web;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import springfox.documentation.builders.PathSelectors;
import springfox.documentation.builders.RequestHandlerSelectors;
import springfox.documentation.spi.DocumentationType;
import springfox.documentation.spring.web.plugins.Docket;
@Configuration
public class SwaggerConfig {
    @Bean
    public Docket api() {
        return new Docket(DocumentationType.SWAGGER_2).select()
            .apis(RequestHandlerSelectors.basePackage("com.example.eol.web")).paths(PathSelectors.any()).build();
    }
}
"""
APP = """package com.example.eol.web;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
@SpringBootApplication
public class EolApplication { public static void main(String[] a) { SpringApplication.run(EolApplication.class, a); } }
"""
YML = """spring:
  application:
    name: eol
  sleuth:
    sampler:
      probability: 1.0
    web:
      skip-pattern: /health
  zipkin:
    base-url: http://zipkin.example.invalid:9411/
"""
PROPS = """spring.application.name=eol
spring.sleuth.sampler.probability=0.5
spring.sleuth.baggage.remote-fields=x-user
spring.zipkin.base-url=http://zipkin.example.invalid:9411
spring.zipkin.encoding=PROTO3
"""


def _pom(artifact: str, body: str, *, parent: str = BOOT_PARENT, packaging: str = "jar") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  {parent}
  <groupId>{G}</groupId><artifactId>{artifact}</artifactId><version>1.0-SNAPSHOT</version>
  <packaging>{packaging}</packaging>
  <properties><java.version>1.8</java.version></properties>
  {body}
</project>
"""


def _child(artifact: str, deps: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent><groupId>{G}</groupId><artifactId>eol-parent</artifactId><version>1.0-SNAPSHOT</version></parent>
  <artifactId>{artifact}</artifactId>
  <dependencies>{deps}</dependencies>
</project>
"""


def _run_planned(ws: Workspace, cfg, case: CaseType, libs: set[str], extra_args=()):
    """Runs what the planner plans for (case, libs), with the versions the plan carries (as the orchestrator does)."""
    from sbmig.plan.planner import _VERSIONS_KEY, _case_buckets, _flatten
    from sbmig.plan.planner import recipe_ref
    buckets = _case_buckets(_Facts(case, set(libs), {}), cfg, [])
    recipes = [recipe_ref(i, cfg) for i in _flatten(buckets)]
    return OpenRewriteRunner(ws, cfg).run(recipes, extra_args=list(extra_args),
                                          recipe_versions=dict(buckets.get(_VERSIONS_KEY) or {}))


@pytest.fixture()
def real(tmp_path, cfg, monkeypatch, request):
    from sbmig.build import maven_available
    if not JDK21.exists():
        pytest.skip("JDK 21 not available")
    ok, msg = maven_available(cfg)
    if not ok:
        pytest.skip(f"mvn not available: {msg}")
    cfg.build.java_home = str(JDK21)
    cfg.openrewrite.timeout_minutes = 10
    monkeypatch.setattr(runner_mod, "_MAVEN_VERSIONS", {})
    # the composites' versions are resolved by sbmig from the real repository (the root conftest answers "offline")
    monkeypatch.setattr("sbmig.build.repo_versions.RepositoryLookup", REAL_LOOKUP)

    def make(files: dict[str, str], case: CaseType, libs: set[str], extra_args=()) -> tuple[Workspace, object]:
        src = tmp_path / "src"
        for rel, text in files.items():
            (src / rel).parent.mkdir(parents=True, exist_ok=True)
            (src / rel).write_text(text, encoding="utf-8")
        ws = Workspace.from_input(src, tmp_path / "out", run_id="it-eol")
        ws.git_init()
        res = _run_planned(ws, cfg, case, libs, extra_args)
        keep = os.environ.get("SBMIG_EOL_IT_KEEP")
        if keep:
            dst = Path(keep) / request.node.name
            shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(ws.root, dst, ignore=shutil.ignore_patterns(".git", "target"))
            if res.log_path and Path(res.log_path).is_file():
                shutil.copy(res.log_path, dst / "rewrite.log")
        return ws, res
    return make


# ------------------------------------------------------------------------------------------------ pom helpers
def _tree(ws: Workspace, rel: str):
    return etree.fromstring(ws.read(rel).encode("utf-8"))


def _deps(ws: Workspace, rel: str, managed: bool = False) -> dict[str, str | None]:
    """g:a -> version text (None when the entry has no version) of <dependencies> or <dependencyManagement>."""
    path = "m:dependencyManagement/m:dependencies/m:dependency" if managed else "m:dependencies/m:dependency"
    out: dict[str, str | None] = {}
    for d in _tree(ws, rel).findall(path, NS):
        ga = f"{d.findtext('m:groupId', namespaces=NS)}:{d.findtext('m:artifactId', namespaces=NS)}"
        out[ga] = d.findtext("m:version", namespaces=NS)
    return out


def _all_poms(ws: Workspace) -> list[str]:
    return sorted(str(p.relative_to(ws.root)) for p in ws.root.rglob("pom.xml") if "target" not in p.parts)


def _target_line(version) -> bool:
    """A Boot artifact a composite added: no version, or exactly the target Spring Boot version."""
    from sbmig.core.config import TargetConfig
    return version is None or version == TargetConfig().spring_boot_version


def _released(version: str | None) -> bool:
    return bool(version) and re.fullmatch(r"\d+(\.\d+)+", version) is not None


def _no_eol_entries(ws: Workspace) -> None:
    """No old-library dependency is DECLARED any more. <dependencyManagement> entries are left to the completion step
    (the composites never change management: a per-service run cannot see every pom an entry serves)."""
    for rel in _all_poms(ws):
        for managed in (False,):
            for ga in _deps(ws, rel, managed):
                assert not re.match(r"org\.springframework\.cloud:spring-cloud-(sleuth-.*|starter-sleuth|starter-zipkin)$",
                                    ga), (rel, managed, ga)
                assert not ga.startswith("io.springfox:"), (rel, managed, ga)
                assert "hystrix" not in ga, (rel, managed, ga)


BOOT_LIBS = {"hystrix", "sleuth", "springfox"}
AOP = "org.springframework.boot:spring-boot-starter-aspectj"
ZIPKIN = "org.springframework.boot:spring-boot-starter-zipkin"
SPRINGDOC = "org.springdoc:springdoc-openapi-starter-webmvc-ui"
R4J = "org.springframework.cloud:spring-cloud-starter-circuitbreaker-resilience4j"


# ------------------------------------------------------------------------------------------------ Boot
def test_boot_single_module_all_three(real):
    files = {"pom.xml": _pom("eol-app", f"{CLOUD_BOM}<dependencies>{WEB_DEP}{HYSTRIX_DEP}{ZIPKIN_DEP}{SPRINGFOX_DEP}"
                                        "</dependencies>"),
             "src/main/java/com/example/eol/api/LedgerService.java": SERVICE,
             "src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
             "src/main/java/com/example/eol/web/SwaggerConfig.java": SWAGGER_CONFIG,
             "src/main/java/com/example/eol/web/EolApplication.java": APP,
             "src/main/resources/application.yml": YML}
    ws, res = real(files, CaseType.SPRING_BOOT, BOOT_LIBS)
    assert res.ok, res.error
    deps = _deps(ws, "pom.xml")
    # AddDependency writes the exact target version under the umbrella's 4.0.x parent; RemoveRedundantDependencyVersions
    # removes it again because the parent chain manages the starter
    assert deps.get(AOP, "missing") is None
    assert deps.get(ZIPKIN, "missing") is None
    assert deps.get(R4J, "missing") is None
    assert _released(deps.get(SPRINGDOC))             # added with the repository's newest release
    assert "io.zipkin.reporter2:zipkin-reporter-brave" not in deps
    assert "<exclusions>" not in ws.read("pom.xml")              # no exclusion in a project that had none
    _no_eol_entries(ws)
    svc = ws.read("src/main/java/com/example/eol/api/LedgerService.java")
    assert '@CircuitBreaker(name = "default", fallbackMethod = "ledgerFallback")' in svc
    yml = ws.read("src/main/resources/application.yml")
    assert "sleuth:" in yml and "skip-pattern: /health" in yml   # an unmapped key stays (named by the report)
    assert "zipkin.example.invalid:9411/api/v2/spans" in yml
    assert "base-url" not in yml
    assert "probability: 1.0" in yml and "sampling:" in yml


def test_boot_reactor_all_three(real):
    root = _pom("eol-parent", f"<modules><module>api</module><module>web</module></modules>{CLOUD_BOM}",
                packaging="pom")
    api = _child("eol-api", f"{HYSTRIX_DEP}{_d('io.springfox', 'springfox-boot-starter', '3.0.0')}")
    web = _child("eol-web", f"{_d(G, 'eol-api', '${project.version}')}{WEB_DEP}{ZIPKIN_DEP}{SPRINGFOX_DEP}")
    files = {"pom.xml": root, "api/pom.xml": api, "web/pom.xml": web,
             "api/src/main/java/com/example/eol/api/LedgerService.java": SERVICE,
             "api/src/main/java/com/example/eol/api/InvoiceDto.java": INVOICE_DTO,
             "web/src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
             "web/src/main/java/com/example/eol/web/SwaggerConfig.java": SWAGGER_CONFIG,
             "web/src/main/java/com/example/eol/web/EolApplication.java": APP,
             "web/src/main/resources/application.properties": PROPS}
    ws, res = real(files, CaseType.SPRING_BOOT, BOOT_LIBS)
    assert res.ok, res.error
    api_deps, web_deps, root_deps = _deps(ws, "api/pom.xml"), _deps(ws, "web/pom.xml"), _deps(ws, "pom.xml")
    assert api_deps.get(AOP, "missing") is None and AOP not in web_deps and AOP not in root_deps
    assert web_deps.get(ZIPKIN, "missing") is None and ZIPKIN not in api_deps and ZIPKIN not in root_deps
    assert _released(web_deps.get(SPRINGDOC))
    assert _released(api_deps.get(SPRINGDOC))         # @ApiModel in api, no annotations artifact of its own
    assert SPRINGDOC not in root_deps
    _no_eol_entries(ws)
    props = ws.read("web/src/main/resources/application.properties")
    assert "management.tracing.export.zipkin.endpoint=http://zipkin.example.invalid:9411/api/v2/spans" in props
    assert "spring.zipkin.encoding=PROTO3" in props          # not moved: Boot 4's encoding has no THRIFT
    assert "management.tracing.sampling.probability=0.5" in props
    assert "management.tracing.baggage.remote-fields=x-user" in props
    assert "spring.sleuth" not in props and "spring.zipkin.base-url" not in props


# ------------------------------------------------------------------------------------------------ not Spring Boot
LEGACY_PARENT = ""
SPRING_MVC = _d("org.springframework", "spring-webmvc", "5.3.39")
SWAGGER2 = _d("io.springfox", "springfox-swagger2", "2.9.2")


def test_legacy_reactor_springfox_and_sleuth(real):
    root = _pom("eol-parent", "<modules><module>api</module><module>web</module></modules>"
                f"<dependencyManagement><dependencies>{_d('io.springfox', 'springfox-swagger2', '2.9.2')}"
                "</dependencies></dependencyManagement>", parent=LEGACY_PARENT, packaging="pom")
    api = _child("eol-api", _d("io.swagger", "swagger-annotations", "1.5.20"))
    web = _child("eol-web", f"{_d(G, 'eol-api', '${project.version}')}{SPRING_MVC}{SWAGGER2}"
                            f"{_d('org.springframework.cloud', 'spring-cloud-starter-zipkin', '2.2.8.RELEASE')}")
    files = {"pom.xml": root, "api/pom.xml": api, "web/pom.xml": web,
             "api/src/main/java/com/example/eol/api/InvoiceDto.java": INVOICE_DTO,
             "web/src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
             "web/src/main/java/com/example/eol/web/SwaggerConfig.java": SWAGGER_CONFIG,
             "web/src/main/resources/application.properties": PROPS}
    ws, res = real(files, CaseType.SPRING_LEGACY, {"springfox", "sleuth"})
    assert res.ok, res.error
    web_deps, api_deps = _deps(ws, "web/pom.xml"), _deps(ws, "api/pom.xml")
    assert _released(web_deps.get(SPRINGDOC))
    # api declared io.swagger:swagger-annotations only: the upstream recipe swaps it for the v3 artifact, which the
    # module keeps, and it gets no starter
    assert SPRINGDOC not in api_deps and any(ga.startswith("io.swagger.core.v3:swagger-annotations") for ga in api_deps)
    assert not any(ga.startswith("org.springdoc:springdoc-openapi-") and ga != SPRINGDOC for ga in web_deps)
    # not Spring Boot yet when the recipes run: nothing manages the starter, so it takes the repository's newest release
    # (the restructure's managed-version rules and the final tidy decide later)
    assert _released(web_deps.get(ZIPKIN))
    _no_eol_entries(ws)
    ctl = ws.read("web/src/main/java/com/example/eol/web/InvoiceController.java")
    assert "io.swagger.v3.oas.annotations" in ctl and "io.swagger.annotations" not in ctl
    props = ws.read("web/src/main/resources/application.properties")
    assert "management.tracing.export.zipkin.endpoint=http://zipkin.example.invalid:9411/api/v2/spans" in props
    assert "management.tracing.sampling.probability=0.5" in props


def test_legacy_single_module_springfox_leaves_no_springdoc_1x(real):
    """Not Spring Boot, one module: the upstream recipe adds springdoc-openapi-ui 1.5.x; only the 3.x starter stays."""
    pom = _pom("eol-app", f"<dependencies>{SPRING_MVC}{SWAGGER2}</dependencies>", parent=LEGACY_PARENT, packaging="war")
    files = {"pom.xml": pom, "src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
             "src/main/java/com/example/eol/web/SwaggerConfig.java": SWAGGER_CONFIG}
    ws, res = real(files, CaseType.SPRING_LEGACY, {"springfox"})
    assert res.ok, res.error
    deps = _deps(ws, "pom.xml")
    assert _released(deps.get(SPRINGDOC))
    assert [ga for ga in deps if ga.startswith("org.springdoc:")] == [SPRINGDOC]
    _no_eol_entries(ws)


# ------------------------------------------------------------------------------------------------ the endpoint value
def test_endpoint_value_with_a_path_or_placeholder_is_kept(real):
    props = ("spring.zipkin.base-url=http://zipkin.example.invalid:9411/zipkin/\n"
             "spring.zipkin.api-path=api/v2/spans\n")
    yml = "spring:\n  zipkin:\n    base-url: ${ZIPKIN_URL}\n"
    files = {"pom.xml": _pom("eol-app", f"{CLOUD_BOM}<dependencies>{WEB_DEP}{ZIPKIN_DEP}</dependencies>"),
             "src/main/java/com/example/eol/web/EolApplication.java": APP,
             "src/main/resources/application.properties": props,
             "src/main/resources/application-dev.yml": yml}
    ws, res = real(files, CaseType.SPRING_BOOT, {"sleuth"})
    assert res.ok, res.error
    p = ws.read("src/main/resources/application.properties")
    assert "management.tracing.export.zipkin.endpoint=http://zipkin.example.invalid:9411/zipkin/\n" in p
    assert "spring.zipkin.api-path=api/v2/spans" in p           # unmapped: stays, named by the report
    y = ws.read("src/main/resources/application-dev.yml")
    assert "${ZIPKIN_URL}" in y and "/api/v2/spans" not in y and "base-url" not in y


# ------------------------------------------------------------------------------------------------ Log4j2 projects
EXCL = ("<exclusions><exclusion><groupId>org.springframework.boot</groupId>"
        "<artifactId>spring-boot-starter-logging</artifactId></exclusion></exclusions>")
B = "org.springframework.boot"


def _excludes_logging(ws: Workspace, rel: str, ga: str) -> bool:
    g, a = ga.split(":")
    for d in _tree(ws, rel).findall("m:dependencies/m:dependency", NS):
        if d.findtext("m:groupId", namespaces=NS) == g and d.findtext("m:artifactId", namespaces=NS) == a:
            return any(e.findtext("m:artifactId", namespaces=NS) == "spring-boot-starter-logging"
                       for e in d.findall("m:exclusions/m:exclusion", NS))
    raise AssertionError(f"{ga} not declared in {rel}")


def _fill_springdoc(ws: Workspace, *rels: str) -> None:
    """Stands in for the restructure's version rule (the repository's newest release) before Maven reads the pom:
    the composite leaves springdoc version-less. Takes the newest version the shared local repository holds."""
    base = Path.home() / ".m2/repository/org/springdoc/springdoc-openapi-starter-webmvc-ui"
    found = sorted((d.name for d in base.iterdir() if d.is_dir() and re.fullmatch(r"\d+(\.\d+)+", d.name)),
                   key=lambda v: tuple(int(x) for x in v.split("."))) if base.is_dir() else []
    if not found:
        pytest.skip("no springdoc release in the local repository")
    for rel in rels or ("pom.xml",):
        text = ws.read(rel)
        new = re.sub(r"(<artifactId>springdoc-openapi-starter-webmvc-ui</artifactId>)(?!\s*<version>)",
                     rf"\1<version>{found[-1]}</version>", text, count=1)
        (ws.root / rel).write_text(new, encoding="utf-8")


def _dependency_tree(ws: Workspace, cfg) -> str:
    out = ws.root / "target-tree.txt"
    env = dict(os.environ, JAVA_HOME=str(JDK21))
    p = subprocess.run([str(cfg.build.mvn), "-q", "-B", "dependency:tree", f"-DoutputFile={out}"], cwd=ws.root,
                       env=env, capture_output=True, text=True, timeout=900)
    assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-2000:]
    return out.read_text(encoding="utf-8")


def _move_first(ws: Workspace, gas: tuple[str, ...], *, drop_exclusion: str = "") -> None:
    """Moves the given dependencies to the top of <dependencies> (Maven keeps the first path it meets)."""
    text = ws.read("pom.xml")
    head, body = text[:text.index("</dependencyManagement>")], text[text.index("</dependencyManagement>"):]
    first = body.index("<dependency>")
    for ga in gas:
        g, a = ga.split(":")
        m = re.search(r"<dependency>\s*<groupId>" + re.escape(g) + r"</groupId>\s*<artifactId>" + re.escape(a)
                      + r"</artifactId>.*?</dependency>", body, re.S)
        assert m, ga
        block = m.group(0)
        if a == drop_exclusion:
            block = re.sub(r"\s*<exclusions>.*?</exclusions>", "", block, flags=re.S)
        body = body.replace(m.group(0), "")
        body = body[:first] + block + body[first:]
    (ws.root / "pom.xml").write_text(head + body, encoding="utf-8")


LOG4J2_DEPS = (_d(B, "spring-boot-starter-web", extra=EXCL) + _d(B, "spring-boot-starter-quartz", extra=EXCL)
               + _d(B, "spring-boot-starter-log4j2") + HYSTRIX_DEP + ZIPKIN_DEP + SPRINGFOX_DEP)
LOG4J2_FILES = {"pom.xml": _pom("eol-log4j2", f"{CLOUD_BOM}<dependencies>{LOG4J2_DEPS}</dependencies>"),
                "src/main/java/com/example/eol/api/LedgerService.java": SERVICE,
                "src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
                "src/main/java/com/example/eol/web/EolApplication.java": APP}
ADDED = (AOP, ZIPKIN, SPRINGDOC)


def test_log4j2_project_keeps_logback_out_of_the_added_starters(real, cfg):
    ws, res = real(dict(LOG4J2_FILES), CaseType.SPRING_BOOT, {"hystrix", "sleuth", "springfox"})
    assert res.ok, res.error
    assert all(_excludes_logging(ws, "pom.xml", ga) for ga in ADDED)
    # the Boot umbrella's rename keeps the starter's own exclusion
    assert _excludes_logging(ws, "pom.xml", "org.springframework.boot:spring-boot-starter-webmvc")
    # the added starters first in the list (Maven keeps the first path to spring-boot-starter): still no Logback
    _fill_springdoc(ws)
    _move_first(ws, ADDED)
    tree = _dependency_tree(ws, cfg)
    assert tree.index("spring-boot-starter-aspectj") < tree.index("spring-boot-starter-webmvc")
    assert "logback-classic" not in tree and "log4j-to-slf4j" not in tree and "spring-boot-starter-logging" not in tree
    assert "log4j-core" in tree
    keep = os.environ.get("SBMIG_EOL_IT_KEEP")
    if keep:
        (Path(keep) / "log4j2-tree-after.txt").write_text(tree, encoding="utf-8")


def test_log4j2_springdoc_path_wins_only_when_it_is_the_nearest(real, cfg):
    """Maven keeps the NEAREST path to spring-boot-starter: depth 2 under any Boot starter, depth 4 under springdoc
    (webmvc-ui -> webmvc-api -> common -> spring-boot-starter). So springdoc brings Logback only in a pom where it is
    the only route; there the shared rule's exclusion is what keeps Logback out."""
    # (1) beside excluded Boot starters: without its exclusion springdoc still brings nothing (the nearer path wins)
    ws, res = real(dict(LOG4J2_FILES), CaseType.SPRING_BOOT, {"hystrix", "sleuth", "springfox"})
    assert res.ok, res.error
    _fill_springdoc(ws)
    _move_first(ws, (SPRINGDOC,), drop_exclusion="springdoc-openapi-starter-webmvc-ui")
    tree = _dependency_tree(ws, cfg)
    assert "logback-classic" not in tree


def test_log4j2_springdoc_as_the_only_route_needs_the_exclusion(real, cfg):
    log4j2 = _d(B, "spring-boot-starter-log4j2", extra=EXCL)      # the pom's one logging exclusion
    files = {"pom.xml": _pom("eol-docs", f"{CLOUD_BOM}<dependencies>{log4j2}{SPRINGFOX_DEP}</dependencies>"),
             "src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER}
    ws, res = real(files, CaseType.SPRING_BOOT, {"springfox"})
    assert res.ok, res.error
    assert _excludes_logging(ws, "pom.xml", SPRINGDOC)
    _fill_springdoc(ws)
    after = _dependency_tree(ws, cfg)
    assert "logback-classic" not in after and "log4j-core" in after
    # the same pom without the exclusion on springdoc: Logback comes back through it
    _move_first(ws, (SPRINGDOC,), drop_exclusion="springdoc-openapi-starter-webmvc-ui")
    before = _dependency_tree(ws, cfg)
    assert "logback-classic" in before and "log4j-to-slf4j" in before
    keep = os.environ.get("SBMIG_EOL_IT_KEEP")
    if keep:
        (Path(keep) / "springdoc-only-route-before.txt").write_text(before, encoding="utf-8")
        (Path(keep) / "springdoc-only-route-after.txt").write_text(after, encoding="utf-8")


def test_project_without_logging_exclusions_gets_none(real):
    files = {"pom.xml": _pom("eol-plain", f"{CLOUD_BOM}<dependencies>{WEB_DEP}{HYSTRIX_DEP}{ZIPKIN_DEP}{SPRINGFOX_DEP}"
                                          "</dependencies>"),
             "src/main/java/com/example/eol/api/LedgerService.java": SERVICE,
             "src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
             "src/main/java/com/example/eol/web/EolApplication.java": APP}
    ws, res = real(files, CaseType.SPRING_BOOT, {"hystrix", "sleuth", "springfox"})
    assert res.ok, res.error
    assert "<exclusions>" not in ws.read("pom.xml")
    assert not any(_excludes_logging(ws, "pom.xml", ga) for ga in ADDED)


# ------------------------------------------------------------------------------------------------ DTO-only modules
def _compile(ws: Workspace, cfg) -> subprocess.CompletedProcess:
    env = dict(os.environ, JAVA_HOME=str(JDK21))
    return subprocess.run([str(cfg.build.mvn), "-q", "-B", "-DskipTests", "compile"], cwd=ws.root, env=env,
                          capture_output=True, text=True, timeout=900)


@pytest.mark.parametrize("shape,dto_dep", [
    ("a", _d("io.swagger", "swagger-annotations", "1.5.20")),
    ("b", _d("io.springfox", "springfox-swagger2", "2.9.2")),
])
def test_dto_only_module_beside_a_web_module(real, cfg, shape, dto_dep):
    root = _pom("eol-parent", f"<modules><module>api</module><module>web</module></modules>{CLOUD_BOM}",
                packaging="pom")
    files = {"pom.xml": root, "api/pom.xml": _child("eol-api", dto_dep),
             "web/pom.xml": _child("eol-web", f"{_d(G, 'eol-api', '${project.version}')}{WEB_DEP}{SPRINGFOX_DEP}"),
             "api/src/main/java/com/example/eol/api/InvoiceDto.java": INVOICE_DTO,
             "web/src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
             "web/src/main/java/com/example/eol/web/SwaggerConfig.java": SWAGGER_CONFIG,
             "web/src/main/java/com/example/eol/web/EolApplication.java": APP}
    ws, res = real(files, CaseType.SPRING_BOOT, {"springfox"})
    assert res.ok, res.error
    api = _deps(ws, "api/pom.xml")
    keep = os.environ.get("SBMIG_EOL_IT_KEEP")
    if keep:
        (Path(keep) / f"dto-shape-{shape}-api-deps.txt").write_text(repr(api), encoding="utf-8")
    assert _released(_deps(ws, "web/pom.xml").get(SPRINGDOC))
    if shape == "a":
        assert SPRINGDOC not in api
        assert [ga for ga in api if ga.startswith("io.swagger")] == ["io.swagger.core.v3:swagger-annotations-jakarta"]
    else:
        assert _released(api.get(SPRINGDOC)) and not any(ga.startswith("io.springfox") for ga in api)
    _fill_springdoc(ws, "web/pom.xml", *(("api/pom.xml",) if shape == "b" else ()))
    built = _compile(ws, cfg)
    assert built.returncode == 0, built.stdout[-3000:] + built.stderr[-2000:]


# ------------------------------------------------------------------------------------------------ WebFlux modules
WEBFLUX_DEP = _d(B, "spring-boot-starter-webflux")
SPRINGDOC_FLUX = "org.springdoc:springdoc-openapi-starter-webflux-ui"
FLUX_CONTROLLER = """package com.example.eol.web;
import io.swagger.annotations.Api;
import io.swagger.annotations.ApiOperation;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;
@Api(tags = "invoices")
@RestController
public class InvoiceController {
    @ApiOperation("An invoice")
    @GetMapping("/invoice")
    public Mono<String> invoice() { return Mono.just("i"); }
}
"""


def _fill(ws: Workspace, art: str, *rels: str) -> None:
    """Like _fill_springdoc for any springdoc starter (the restructure's rule in a full run)."""
    base = Path.home() / ".m2/repository/org/springdoc/springdoc-openapi-starter-webmvc-ui"
    found = sorted((d.name for d in base.iterdir() if d.is_dir() and re.fullmatch(r"\d+(\.\d+)+", d.name)),
                   key=lambda v: tuple(int(x) for x in v.split("."))) if base.is_dir() else []
    if not found:
        pytest.skip("no springdoc release in the local repository")
    for rel in rels:
        text = ws.read(rel)
        new = re.sub(rf"(<artifactId>{art}</artifactId>)(?!\s*<version>)", rf"\1<version>{found[-1]}</version>",
                     text, count=1)
        (ws.root / rel).write_text(new, encoding="utf-8")


def _starts_reactive(ws: Workspace, cfg, module: str = "", main: str = "com.example.eol.web.EolApplication") -> str:
    """Compiles, then starts the application class for up to 90 s; returns the start-up log."""
    env = dict(os.environ, JAVA_HOME=str(JDK21))
    mvn = str(cfg.build.mvn)
    root = ws.root
    build = subprocess.run([mvn, "-q", "-B", "-DskipTests", "install"], cwd=root, env=env, capture_output=True,
                           text=True, timeout=900)
    assert build.returncode == 0, build.stdout[-3000:] + build.stderr[-2000:]
    mod = root / module if module else root
    cp_file = mod / "target" / "cp.txt"
    cp = subprocess.run([mvn, "-q", "-B", "dependency:build-classpath", f"-Dmdep.outputFile={cp_file}"], cwd=mod,
                        env=env, capture_output=True, text=True, timeout=600)
    assert cp.returncode == 0, cp.stdout[-2000:]
    classpath = f"{mod / 'target' / 'classes'}{os.pathsep}{cp_file.read_text().strip()}"
    proc = subprocess.Popen([str(JDK21 / "bin" / "java"), "-cp", classpath, main,
                             "--server.port=0", "--spring.main.banner-mode=off"], cwd=mod,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out: list[str] = []
    try:
        import time
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                break
            out.append(line)
            if "APPLICATION FAILED TO START" in line:
                break
            if "Started " in line and "Application in" in line:
                port = re.search(r"(?:Netty|Tomcat) started on port (\d+)", "".join(out))
                if port:
                    import urllib.error
                    import urllib.request
                    try:
                        with urllib.request.urlopen(f"http://localhost:{port.group(1)}/v3/api-docs", timeout=20) as r:
                            out.append(f"API-DOCS {r.status} {r.read(200)!r}\n")
                    except urllib.error.HTTPError as e:
                        out.append(f"API-DOCS {e.code}\n")
                break
    finally:
        proc.kill()
        proc.wait(timeout=30)
    return "".join(out)


def _flux_files(prefix: str = "") -> dict[str, str]:
    p = f"{prefix}/" if prefix else ""
    return {f"{p}src/main/java/com/example/eol/web/InvoiceController.java": FLUX_CONTROLLER,
            f"{p}src/main/java/com/example/eol/web/SwaggerConfig.java": SWAGGER_CONFIG,
            f"{p}src/main/java/com/example/eol/web/EolApplication.java": APP}


def test_webflux_single_module_gets_the_webflux_starter(real, cfg):
    files = {"pom.xml": _pom("eol-flux", f"<dependencies>{WEBFLUX_DEP}{SPRINGFOX_DEP}</dependencies>"),
             **_flux_files()}
    ws, res = real(files, CaseType.SPRING_BOOT, {"springfox"})
    assert res.ok, res.error
    deps = _deps(ws, "pom.xml")
    keep = os.environ.get("SBMIG_EOL_IT_KEEP")
    if keep:
        (Path(keep) / "webflux-single-deps.txt").write_text(repr(deps), encoding="utf-8")
    assert _released(deps.get(SPRINGDOC_FLUX))
    assert SPRINGDOC not in deps and not any("springdoc-openapi-ui" in ga for ga in deps)
    _fill(ws, "springdoc-openapi-starter-webflux-ui", "pom.xml")
    tree = _dependency_tree(ws, cfg)
    assert "spring-webmvc" not in tree and "spring-boot-webmvc" not in tree and "spring-webflux" in tree
    log = _starts_reactive(ws, cfg)
    if keep:
        (Path(keep) / "webflux-single-tree.txt").write_text(tree, encoding="utf-8")
        (Path(keep) / "webflux-single-start.txt").write_text(log, encoding="utf-8")
    assert "Netty started on port" in log and "Started EolApplication" in log, log[-3000:]
    assert "API-DOCS 200" in log, log[-3000:]


def test_webflux_module_beside_a_servlet_module(real, cfg):
    root = _pom("eol-parent", "<modules><module>flux</module><module>web</module><module>both</module></modules>",
                packaging="pom")
    files = {"pom.xml": root,
             "both/pom.xml": _child("eol-both", f"{WEBFLUX_DEP}{WEB_DEP}{SPRINGFOX_DEP}"),
             "both/src/main/java/com/example/eol/both/InvoiceController.java":
                 CONTROLLER.replace("com.example.eol.web", "com.example.eol.both"),
             "flux/pom.xml": _child("eol-flux", f"{WEBFLUX_DEP}{SPRINGFOX_DEP}"),
             "web/pom.xml": _child("eol-web", f"{WEB_DEP}{SPRINGFOX_DEP}"),
             **_flux_files("flux"),
             # one Docket in the whole reactor: upstream MigrateDocketBeanToGroupedOpenApiBean converts only when the
             # run finds exactly one (two are left with a TODO comment for the fix loop)
             "web/src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
             "web/src/main/java/com/example/eol/web/EolApplication.java": APP}
    ws, res = real(files, CaseType.SPRING_BOOT, {"springfox"})
    assert res.ok, res.error
    flux, web = _deps(ws, "flux/pom.xml"), _deps(ws, "web/pom.xml")
    keep = os.environ.get("SBMIG_EOL_IT_KEEP")
    if keep:
        (Path(keep) / "webflux-reactor-deps.txt").write_text(f"flux={flux!r}\nweb={web!r}\nboth={_deps(ws, 'both/pom.xml')!r}",
                                                              encoding="utf-8")
    assert _released(flux.get(SPRINGDOC_FLUX)) and SPRINGDOC not in flux
    assert _released(web.get(SPRINGDOC)) and SPRINGDOC_FLUX not in web
    both = _deps(ws, "both/pom.xml")                   # both web starters: a servlet application
    assert _released(both.get(SPRINGDOC)) and SPRINGDOC_FLUX not in both
    _fill(ws, "springdoc-openapi-starter-webflux-ui", "flux/pom.xml")
    _fill(ws, "springdoc-openapi-starter-webmvc-ui", "web/pom.xml", "both/pom.xml")
    log = _starts_reactive(ws, cfg, "flux")
    if keep:
        (Path(keep) / "webflux-reactor-start.txt").write_text(log, encoding="utf-8")
    assert "Netty started on port" in log and "Started EolApplication" in log, log[-3000:]
    assert "API-DOCS 200" in log, log[-3000:]



# ------------------------------------------------------------------------------------------------ every pom loads
def _all_poms_load(ws: Workspace, cfg) -> None:
    """Maven's model check over the whole reactor (what the next recipe run reads first)."""
    env = dict(os.environ, JAVA_HOME=str(JDK21))
    p = subprocess.run([str(cfg.build.mvn), "-q", "-B", "validate"], cwd=ws.root, env=env, capture_output=True,
                       text=True, timeout=600)
    assert p.returncode == 0, p.stdout[-3000:] + p.stderr[-1000:]


def _newest_local(art: str) -> str:
    base = Path.home() / ".m2/repository/org/springdoc" / art
    return sorted((d.name for d in base.iterdir() if d.is_dir() and re.fullmatch(r"\d+(\.\d+)+", d.name)),
                  key=lambda v: tuple(int(x) for x in v.split(".")))[-1]


def test_msa_runs_once_per_service_and_every_pom_loads_between_them(real, cfg):
    """An MSA plan runs the recipes once per service from the root (-pl <svc> -am): the poms the first run leaves
    must load in the second and third run."""
    root = _pom("shop", "<modules><module>common</module><module>order</module><module>user</module></modules>",
                parent=LEGACY_PARENT, packaging="pom")
    common = _pom("shop-common", f"<dependencies>{SWAGGER2}</dependencies>", parent=LEGACY_PARENT)
    order = _pom("order", f"<dependencies>{_d(G, 'shop-common', '1.0-SNAPSHOT')}{WEB_DEP}{SPRINGFOX_DEP}"
                          f"{HYSTRIX_DEP}</dependencies>{CLOUD_BOM}")
    user = _pom("user", f"<dependencies>{_d(G, 'shop-common', '1.0-SNAPSHOT')}{WEB_DEP}{ZIPKIN_DEP}</dependencies>"
                        f"{CLOUD_BOM}")
    files = {"pom.xml": root, "common/pom.xml": common, "order/pom.xml": order, "user/pom.xml": user,
             "common/src/main/java/com/example/eol/api/InvoiceDto.java": INVOICE_DTO,
             "order/src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
             "order/src/main/java/com/example/eol/api/LedgerService.java": SERVICE,
             "order/src/main/java/com/example/eol/web/EolApplication.java": APP,
             "user/src/main/java/com/example/eol/web/EolApplication.java": APP}
    ws, res = real(files, CaseType.SPRING_LEGACY, {"springfox"}, extra_args=["-pl", "common", "-am"])
    assert res.ok, res.error
    _all_poms_load(ws, cfg)
    # the poms outside the selection are left alone by every model step (no version removed or added there)
    assert ws.read("order/pom.xml") == order and ws.read("user/pom.xml") == user
    for svc, libs in (("order", {"springfox", "hystrix"}), ("user", {"sleuth"})):
        r = _run_planned(ws, cfg, CaseType.SPRING_BOOT, libs, ["-pl", svc, "-am"])
        assert r.ok, (svc, r.error)
        _all_poms_load(ws, cfg)
    assert _released(_deps(ws, "order/pom.xml").get(SPRINGDOC))
    assert _deps(ws, "order/pom.xml").get(AOP, "missing") is None
    assert _deps(ws, "user/pom.xml").get(ZIPKIN, "missing") is None


def test_running_the_recipes_twice_keeps_every_pom_loadable(real, cfg):
    files = {"pom.xml": _pom("eol-app", f"{CLOUD_BOM}<dependencies>{WEB_DEP}{HYSTRIX_DEP}{ZIPKIN_DEP}{SPRINGFOX_DEP}"
                                        "</dependencies>"),
             "src/main/java/com/example/eol/api/LedgerService.java": SERVICE,
             "src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
             "src/main/java/com/example/eol/web/EolApplication.java": APP}
    ws, res = real(files, CaseType.SPRING_BOOT, BOOT_LIBS)
    assert res.ok, res.error
    _all_poms_load(ws, cfg)
    ws.commit("first run")
    again = _run_planned(ws, cfg, CaseType.SPRING_BOOT, BOOT_LIBS)
    assert again.ok, again.error
    _all_poms_load(ws, cfg)
    deps = _deps(ws, "pom.xml")
    assert deps[SPRINGDOC] == _newest_local("springdoc-openapi-starter-webmvc-ui")   # single module: the newest too


def test_hystrix_in_management_with_a_property_and_in_a_profile(real, cfg):
    root = _pom("eol-parent", "<modules><module>app</module><module>prof</module></modules>"
                "<dependencyManagement><dependencies>"
                "<dependency><groupId>org.springframework.cloud</groupId><artifactId>spring-cloud-dependencies</artifactId>"
                "<version>2021.0.9</version><type>pom</type><scope>import</scope></dependency>"
                + _d("org.springframework.cloud", "spring-cloud-starter-netflix-hystrix", "${hystrix.version}")
                + "</dependencies></dependencyManagement>", packaging="pom").replace(
        "<properties><java.version>1.8</java.version></properties>",
        "<properties><java.version>1.8</java.version><hystrix.version>2.2.10.RELEASE</hystrix.version></properties>")
    app = _child("eol-app", f"{WEB_DEP}{_d('org.springframework.cloud', 'spring-cloud-starter-netflix-hystrix')}")
    prof = _child("eol-prof", WEB_DEP).replace("</project>", "<profiles><profile><id>cb</id><activation>"
        "<activeByDefault>true</activeByDefault></activation><dependencies>" + HYSTRIX_DEP
        + "</dependencies></profile></profiles></project>")
    files = {"pom.xml": root, "app/pom.xml": app, "prof/pom.xml": prof,
             "app/src/main/java/com/example/eol/api/LedgerService.java": SERVICE,
             "prof/src/main/java/com/example/eol/api/LedgerService.java": SERVICE}
    ws, res = real(files, CaseType.SPRING_BOOT, {"hystrix"})
    assert res.ok, res.error
    _all_poms_load(ws, cfg)
    for rel in ("pom.xml", "app/pom.xml", "prof/pom.xml"):
        text = ws.read(rel)
        declared = re.sub(r"<dependencyManagement>.*?</dependencyManagement>", "", text, flags=re.S)
        assert "spring-cloud-starter-netflix-hystrix" not in declared, rel     # management: the completion step's
        for m in re.finditer(r"<artifactId>spring-cloud-starter-circuitbreaker-resilience4j</artifactId>\s*"
                             r"(?:<version>([^<]*)</version>)?", text):
            assert m.group(1) in (None,) or not m.group(1).startswith(("2.2.", "${hystrix")), (rel, m.group(1))
    keep = os.environ.get("SBMIG_EOL_IT_KEEP")
    if keep:
        (Path(keep) / "hystrix-profile-prof-pom.xml").write_text(ws.read("prof/pom.xml"), encoding="utf-8")


# ------------------------------------------------------------------------------------------------ plain Sleuth
TRACE_IDS = """package com.example.eol.web;
import io.micrometer.tracing.Tracer;
import org.springframework.stereotype.Component;
@Component
public class TraceIds {
    private final Tracer tracer;
    public TraceIds(Tracer tracer) { this.tracer = tracer; }
}
"""
SLEUTH_TRACER = """package com.example.eol.web;
import org.springframework.cloud.sleuth.Tracer;
import org.springframework.stereotype.Component;
@Component
public class TraceIds {
    private final Tracer tracer;
    public TraceIds(Tracer tracer) { this.tracer = tracer; }
}
"""


def test_plain_sleuth_gets_its_tracing_module_and_starts_with_a_tracer(real, cfg):
    sleuth = _d("org.springframework.cloud", "spring-cloud-starter-sleuth")
    root = _pom("eol-parent", f"<modules><module>plain</module></modules>{CLOUD_BOM}", packaging="pom")
    files = {"pom.xml": root, "plain/pom.xml": _child("eol-plain", f"{WEB_DEP}{sleuth}"),
             "plain/src/main/java/com/example/eol/web/TraceIds.java": SLEUTH_TRACER,
             "plain/src/main/java/com/example/eol/web/EolApplication.java": APP}
    ws, res = real(files, CaseType.SPRING_BOOT, {"sleuth"})
    assert res.ok, res.error
    deps = _deps(ws, "plain/pom.xml")
    keep = os.environ.get("SBMIG_EOL_IT_KEEP")
    if keep:
        (Path(keep) / "plain-sleuth-deps.txt").write_text(repr(deps), encoding="utf-8")
    assert "io.micrometer:micrometer-tracing-bridge-brave" in deps
    assert deps.get("org.springframework.boot:spring-boot-micrometer-tracing-brave", "missing") is None
    log = _starts_reactive(ws, cfg, "plain")
    if keep:
        (Path(keep) / "plain-sleuth-start.txt").write_text(log, encoding="utf-8")
    assert "Started EolApplication" in log and "io.micrometer.tracing.Tracer" not in log, log[-3000:]


# ------------------------------------------------------------------------------------------------ R3 logging shapes
def _tree_of(ws: Workspace, cfg, module: str) -> str:
    out = ws.root / module / "tree.txt"
    env = dict(os.environ, JAVA_HOME=str(JDK21))
    p = subprocess.run([str(cfg.build.mvn), "-q", "-B", "dependency:tree", f"-DoutputFile={out}", "-pl", module,
                        "-am"], cwd=ws.root, env=env, capture_output=True, text=True, timeout=900)
    assert p.returncode == 0, p.stdout[-2000:]
    return out.read_text(encoding="utf-8")


def test_logging_exclusion_follows_the_resolved_log4j_binding(real, cfg):
    log4j = _d(B, "spring-boot-starter-log4j2")
    logb = ("<exclusions><exclusion><groupId>ch.qos.logback</groupId><artifactId>logback-classic</artifactId>"
            "</exclusion></exclusions>")
    wild = "<exclusions><exclusion><groupId>*</groupId><artifactId>*</artifactId></exclusion></exclusions>"
    root = _pom("eol-parent", f"<modules><module>inherit</module><module>wild</module><module>logback</module>"
                f"<module>keep</module></modules>{CLOUD_BOM}<dependencies>{_d(B, 'spring-boot-starter-json')}</dependencies>",
                packaging="pom")
    files = {"pom.xml": root,
             # (1) the binding and the exclusion come from a parent of the module
             "inherit/pom.xml": _child("eol-inherit-parent", "", ).replace("<artifactId>eol-inherit-parent</artifactId>",
                 "<artifactId>eol-inherit-parent</artifactId><packaging>pom</packaging><modules><module>svc</module></modules>"
                 ).replace("<dependencies></dependencies>", f"<dependencies>{_d(B, 'spring-boot-starter', extra=EXCL)}{log4j}"
                 "</dependencies>"),
             "inherit/svc/pom.xml": _child("eol-inherit", HYSTRIX_DEP).replace(
                 "<artifactId>eol-parent</artifactId>", "<artifactId>eol-inherit-parent</artifactId>"),
             # (2) a wildcard exclusion and (3) an exclusion of logback-classic, each beside the Log4j2 starter
             "wild/pom.xml": _child("eol-wild", f"{_d(B, 'spring-boot-starter', extra=wild)}{log4j}{HYSTRIX_DEP}"),
             "logback/pom.xml": _child("eol-logback", f"{_d(B, 'spring-boot-starter', extra=logb)}{log4j}{HYSTRIX_DEP}"),
             # (4) a project that keeps Logback: nothing is added
             "keep/pom.xml": _child("eol-keep", HYSTRIX_DEP)}
    for m, pkg in (("inherit/svc", "a"), ("wild", "b"), ("logback", "c"), ("keep", "d")):
        files[f"{m}/src/main/java/com/example/{pkg}/LedgerService.java"] = SERVICE.replace(
            "package com.example.eol.api;", f"package com.example.{pkg};")
    ws, res = real(files, CaseType.SPRING_BOOT, {"hystrix"})
    assert res.ok, res.error
    keep = os.environ.get("SBMIG_EOL_IT_KEEP")
    for m in ("inherit/svc", "wild", "logback"):
        assert _excludes_logging(ws, f"{m}/pom.xml", AOP), m
        tree = _tree_of(ws, cfg, m)
        if keep:
            (Path(keep) / f"logging-{m.replace('/', '-')}-tree.txt").write_text(tree, encoding="utf-8")
        assert "logback-classic" not in tree and "log4j-slf4j2-impl" in tree, m
    assert not _excludes_logging(ws, "keep/pom.xml", AOP)
    assert "logback-classic" in _tree_of(ws, cfg, "keep")


# ------------------------------------------------------------------------------------------------ R5 / R6 / R7
def test_legacy_reactor_module_without_swagger_gets_no_springdoc(real, cfg):
    root = _pom("eol-parent", "<modules><module>mvc</module><module>plain</module></modules>",
                parent=LEGACY_PARENT, packaging="pom")
    files = {"pom.xml": root,
             "mvc/pom.xml": _child("eol-mvc", f"{SPRING_MVC}{SWAGGER2}"),
             "plain/pom.xml": _child("eol-plain", f"{SPRING_MVC}{SWAGGER2}"),
             "mvc/src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
             "mvc/src/main/java/com/example/eol/web/SwaggerConfig.java": SWAGGER_CONFIG,
             "plain/src/main/java/com/example/eol/plain/Plain.java":
                 "package com.example.eol.plain;\npublic class Plain { public String x() { return \"x\"; } }\n"}
    ws, res = real(files, CaseType.SPRING_LEGACY, {"springfox"})
    assert res.ok, res.error
    assert _released(_deps(ws, "mvc/pom.xml").get(SPRINGDOC))
    for rel in ("pom.xml", "plain/pom.xml"):
        assert not any(ga.startswith(("org.springdoc:", "io.springfox:")) for ga in _deps(ws, rel)), rel
        assert not any(ga.startswith("org.springdoc:") for ga in _deps(ws, rel, managed=True)), rel


def test_the_web_branches_are_exhaustive_and_exclusive(real, cfg):
    """own / inherited / none x WebFlux / servlet / both / neither: exactly one springdoc starter where one is needed."""
    flux, mvc = WEBFLUX_DEP, WEB_DEP
    shapes = {"o-flux": flux, "o-mvc": mvc, "o-both": flux + mvc, "o-none": ""}
    inherited = {"i-flux": flux, "i-mvc": mvc, "i-both": flux + mvc}
    modules = list(shapes) + [f"p-{k}" for k in inherited]
    root = _pom("eol-parent", "<modules>" + "".join(f"<module>{m}</module>" for m in modules) + "</modules>",
                packaging="pom")
    files = {"pom.xml": root}
    for m, deps in shapes.items():
        files[f"{m}/pom.xml"] = _child(f"eol-{m}", f"{deps}{SPRINGFOX_DEP}")
        files[f"{m}/src/main/java/com/example/{m.replace('-', '')}/Dto.java"] = INVOICE_DTO.replace(
            "package com.example.eol.api;", f"package com.example.{m.replace('-', '')};")
    for k, deps in inherited.items():
        files[f"p-{k}/pom.xml"] = _child(f"eol-p-{k}", deps).replace(
            "<artifactId>eol-p-" + k + "</artifactId>",
            f"<artifactId>eol-p-{k}</artifactId><packaging>pom</packaging><modules><module>{k}</module></modules>")
        files[f"p-{k}/{k}/pom.xml"] = _child(f"eol-{k}", SPRINGFOX_DEP).replace(
            "<artifactId>eol-parent</artifactId>", f"<artifactId>eol-p-{k}</artifactId>")
        files[f"p-{k}/{k}/src/main/java/com/example/{k.replace('-', '')}/Dto.java"] = INVOICE_DTO.replace(
            "package com.example.eol.api;", f"package com.example.{k.replace('-', '')};")
    ws, res = real(files, CaseType.SPRING_BOOT, {"springfox"})
    assert res.ok, res.error
    expect = {"o-flux": SPRINGDOC_FLUX, "o-mvc": SPRINGDOC, "o-both": SPRINGDOC, "o-none": SPRINGDOC,
              "p-i-flux/i-flux": SPRINGDOC_FLUX, "p-i-mvc/i-mvc": SPRINGDOC, "p-i-both/i-both": SPRINGDOC}
    got = {m: sorted(ga for ga in _deps(ws, f"{m}/pom.xml") if ga.startswith("org.springdoc:")) for m in expect}
    keep = os.environ.get("SBMIG_EOL_IT_KEEP")
    if keep:
        (Path(keep) / "web-branches.txt").write_text(repr(got), encoding="utf-8")
    assert got == {m: [ga] for m, ga in expect.items()}


def test_only_keys_with_a_certain_match_move(real):
    props = ("spring.zipkin.base-url=http://zipkin.example.invalid:9411\nspring.zipkin.encoding=THRIFT\n"
             "spring.sleuth.enabled=false\nspring.sleuth.propagation.type=B3\n"
             "spring.sleuth.sampler.probability=0.2\nspring.zipkin.connect-timeout=5000\n")
    zipkin = _d("org.springframework.cloud", "spring-cloud-starter-zipkin", "2.2.8.RELEASE")
    files = {"pom.xml": _pom("eol-app", f"<dependencies>{SPRING_MVC}{zipkin}</dependencies>", parent=LEGACY_PARENT),
             "src/main/resources/application.properties": props}
    ws, res = real(files, CaseType.SPRING_LEGACY, {"sleuth"})
    assert res.ok, res.error
    p = ws.read("src/main/resources/application.properties")
    assert "management.tracing.export.zipkin.endpoint=http://zipkin.example.invalid:9411/api/v2/spans" in p
    assert "management.tracing.sampling.probability=0.2" in p
    assert "management.tracing.export.zipkin.connect-timeout=5000" in p
    assert "spring.zipkin.encoding=THRIFT" in p and "zipkin.encoding" not in p.replace("spring.zipkin.encoding", "")
    assert "spring.sleuth.propagation.type=B3" in p and "spring.sleuth.enabled=false" in p



# ------------------------------------------------------------------------------------------------ resolved versions
def _with_prereleases(monkeypatch):
    """The real repository plus a newer release candidate / milestone of every artifact (what a Nexus that proxies
    milestone repositories lists): sbmig must still pick the stable release."""
    class Lookup(REAL_LOOKUP):
        def versions(self, group_id, artifact_id):
            return list(super().versions(group_id, artifact_id)) + ["9.9.0-M1", "9.9.1-RC1", "9.9.2-SNAPSHOT"]
    monkeypatch.setattr("sbmig.build.repo_versions.RepositoryLookup", Lookup)


def _all_versions(ws: Workspace) -> list[tuple[str, str, str]]:
    out = []
    for rel in _all_poms(ws):
        for managed in (False, True):
            out += [(rel, ga, v) for ga, v in _deps(ws, rel, managed).items() if v]
    return out


def test_a_newer_pre_release_in_the_repository_is_never_written(real, cfg, monkeypatch):
    _with_prereleases(monkeypatch)
    files = {"pom.xml": _pom("eol-app", f"{CLOUD_BOM}<dependencies>{WEB_DEP}{HYSTRIX_DEP}{ZIPKIN_DEP}{SPRINGFOX_DEP}"
                                        "</dependencies>"),
             "src/main/java/com/example/eol/api/LedgerService.java": SERVICE,
             "src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
             "src/main/java/com/example/eol/web/EolApplication.java": APP}
    ws, res = real(files, CaseType.SPRING_BOOT, BOOT_LIBS)
    assert res.ok, res.error
    for rel, ga, v in _all_versions(ws):
        assert not re.search(r"(?i)(-M\d|-RC\d|SNAPSHOT|^9\.9)", v), (rel, ga, v)
    assert _deps(ws, "pom.xml")[SPRINGDOC] == _newest_local("springdoc-openapi-starter-webmvc-ui")
    ev = [json.loads(line) for line in (ws.run_dir / "journal.jsonl").read_text().splitlines()
          if '"event": "rewrite"' in line][-1]
    assert any(v.startswith("@sbmig.version:springdoc-webmvc@ = ") and "repository-release" in v for v in ev["versions"])


def test_a_project_that_is_not_boot_gets_boot_starters_on_the_target_line(real, cfg):
    zipkin = _d("org.springframework.cloud", "spring-cloud-starter-zipkin", "2.2.8.RELEASE")
    files = {"pom.xml": _pom("eol-app", f"<dependencies>{SPRING_MVC}{zipkin}</dependencies>", parent=LEGACY_PARENT),
             "src/main/resources/application.properties": "spring.zipkin.base-url=http://zipkin:9411\n"}
    ws, res = real(files, CaseType.SPRING_LEGACY, {"sleuth"})
    assert res.ok, res.error
    assert _deps(ws, "pom.xml")[ZIPKIN] == cfg.target.spring_boot_version
    for _rel, ga, v in _all_versions(ws):
        if ga.startswith("org.springframework.boot:"):
            assert v == cfg.target.spring_boot_version, (ga, v)


def test_a_repository_without_springdoc_leaves_the_springfox_sets_out(real, cfg, monkeypatch):
    """No stable springdoc: our Springfox sets are not planned (plan note); in a Spring Boot project the Boot
    umbrella still runs its own SpringFoxToSpringDoc, and what it leaves is recorded here for the completion step."""
    class NoSpringdoc(REAL_LOOKUP):
        def versions(self, group_id, artifact_id):
            return [] if group_id == "org.springdoc" else list(super().versions(group_id, artifact_id))
    monkeypatch.setattr("sbmig.build.repo_versions.RepositoryLookup", NoSpringdoc)
    notes: list[str] = []
    planned = [r.id for r in transform_recipes(_Facts(CaseType.SPRING_BOOT, {"springfox"}, {}), cfg, notes)]
    assert "com.company.migrate.SpringdocStarter" not in planned
    assert any(" left out: org.springdoc:springdoc-openapi-starter-webmvc-ui not found" in n for n in notes)
    files = {"pom.xml": _pom("eol-app", f"<dependencies>{WEB_DEP}{SPRINGFOX_DEP}</dependencies>"),
             "src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
             "src/main/java/com/example/eol/web/EolApplication.java": APP}
    ws, res = real(files, CaseType.SPRING_BOOT, {"springfox"})
    assert res.ok, res.error
    assert "com.company.migrate.SpringdocStarter" not in res.recipes
    deps = _deps(ws, "pom.xml")
    keep = os.environ.get("SBMIG_EOL_IT_KEEP")
    if keep:
        (Path(keep) / "no-springdoc-boot-deps.txt").write_text(repr(deps), encoding="utf-8")
    # the umbrella (from Maven Central here) removes springfox and adds its own springdoc line
    assert not any(ga.startswith("io.springfox:") for ga in deps)


def test_a_project_that_is_not_boot_keeps_the_added_starter_on_the_target_version(real, cfg):
    """Nothing manages spring-boot-starter-aspectj in a project that is not Spring Boot yet: the redundant-version
    step leaves the exact target version alone (the pom stays loadable)."""
    javanica = _d("com.netflix.hystrix", "hystrix-javanica", "1.5.18")
    files = {"pom.xml": _pom("eol-app", f"<dependencies>{SPRING_MVC}{javanica}</dependencies>", parent=LEGACY_PARENT),
             "src/main/java/com/example/eol/api/LedgerService.java": SERVICE}
    ws, res = real(files, CaseType.SPRING_LEGACY, {"hystrix"})
    assert res.ok, res.error
    assert _deps(ws, "pom.xml")[AOP] == cfg.target.spring_boot_version
    _all_poms_load(ws, cfg)



# ------------------------------------------------------------------------------------------------ Springfox UI
PLAIN_CONTROLLER = """package com.example.eol.ui;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
@RestController
public class PingController {
    @GetMapping("/ping")
    public String ping() { return "pong"; }
}
"""


def test_a_module_with_the_springfox_ui_but_no_swagger_source_keeps_documentation(real, cfg):
    """springfox-boot-starter documents every controller without one annotation: in a reactor the module keeps
    springdoc (swapped in place before the upstream recipes), and the upstream source conversion of a module that
    uses the annotations still runs after the swap."""
    root = _pom("eol-parent", "<modules><module>ui</module><module>api</module><module>flux</module></modules>",
                packaging="pom")
    files = {"pom.xml": root,
             "ui/pom.xml": _child("eol-ui", f"{WEB_DEP}{SPRINGFOX_DEP}"),
             "api/pom.xml": _child("eol-api", f"{WEB_DEP}{SPRINGFOX_DEP}"),
             "flux/pom.xml": _child("eol-flux", f"{WEBFLUX_DEP}{SPRINGFOX_DEP}"),
             "ui/src/main/java/com/example/eol/ui/PingController.java": PLAIN_CONTROLLER,
             "api/src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
             "flux/src/main/java/com/example/eol/ui/PingController.java": PLAIN_CONTROLLER}
    ws, res = real(files, CaseType.SPRING_BOOT, {"springfox"})
    assert res.ok, res.error
    assert _released(_deps(ws, "ui/pom.xml").get(SPRINGDOC)), _deps(ws, "ui/pom.xml")
    assert _released(_deps(ws, "flux/pom.xml").get(SPRINGDOC_FLUX)), _deps(ws, "flux/pom.xml")
    assert _released(_deps(ws, "api/pom.xml").get(SPRINGDOC))
    for rel in ("ui/pom.xml", "api/pom.xml", "flux/pom.xml"):
        deps = _deps(ws, rel)
        assert not any(ga.startswith("io.springfox:") for ga in deps), rel
        assert sum(ga.startswith("org.springdoc:") for ga in deps) == 1, (rel, deps)
    ctl = ws.read("api/src/main/java/com/example/eol/web/InvoiceController.java")
    assert "io.swagger.v3.oas.annotations" in ctl and "io.swagger.annotations" not in ctl


def test_a_project_that_is_not_boot_swaps_the_swagger_ui_and_converts_its_sources(real, cfg):
    ui = _d("io.springfox", "springfox-swagger-ui", "2.9.2")
    files = {"pom.xml": _pom("eol-app", f"<dependencies>{SPRING_MVC}{SWAGGER2}{ui}</dependencies>",
                             parent=LEGACY_PARENT, packaging="war"),
             "src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
             "src/main/java/com/example/eol/web/SwaggerConfig.java": SWAGGER_CONFIG}
    ws, res = real(files, CaseType.SPRING_LEGACY, {"springfox"})
    assert res.ok, res.error
    deps = _deps(ws, "pom.xml")
    assert [ga for ga in deps if ga.startswith(("org.springdoc:", "io.springfox:"))] == [SPRINGDOC]
    ctl = ws.read("src/main/java/com/example/eol/web/InvoiceController.java")
    assert "io.swagger.v3.oas.annotations" in ctl and "io.swagger.annotations" not in ctl


# ------------------------------------------------------------------------------------------------ root-managed Springfox
def _ui_reactor_files() -> dict[str, str]:
    fox = _d("io.springfox", "springfox-boot-starter", "3.0.0")
    root = _pom("eol-parent", "<modules><module>web</module><module>flux</module><module>both</module>"
                "<module>ui</module><module>mgmt</module><module>lib</module></modules>"
                "<dependencyManagement><dependencies>"
                "<dependency><groupId>org.springframework.cloud</groupId><artifactId>spring-cloud-dependencies</artifactId>"
                "<version>2021.0.9</version><type>pom</type><scope>import</scope></dependency>"
                + fox + "</dependencies></dependencyManagement>", packaging="pom")
    hello = PLAIN_CONTROLLER
    return {"pom.xml": root,
            "web/pom.xml": _child("eol-web", f"{_d(G, 'eol-lib', '${project.version}')}{WEB_DEP}{fox}"),
            "flux/pom.xml": _child("eol-flux", f"{WEBFLUX_DEP}{fox}"),
            "both/pom.xml": _child("eol-both", f"{WEB_DEP}{fox}"),
            "ui/pom.xml": _child("eol-ui", WEB_DEP + _d("io.springfox", "springfox-swagger2", "3.0.0")
                                 + _d("io.springfox", "springfox-swagger-ui", "3.0.0") + fox),
            "mgmt/pom.xml": _child("eol-mgmt", WEB_DEP + _d("io.springfox", "springfox-boot-starter")),   # root manages it
            "lib/pom.xml": _child("eol-lib", ""),
            "lib/src/main/java/com/example/eol/lib/Plain.java":
                "package com.example.eol.lib;\npublic class Plain { public String x() { return \"x\"; } }\n",
            "web/src/main/java/com/example/eol/ui/PingController.java": hello,
            "flux/src/main/java/com/example/eol/ui/PingController.java": hello,
            "both/src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
            "ui/src/main/java/com/example/eol/ui/PingController.java": hello,
            "mgmt/src/main/java/com/example/eol/ui/PingController.java": hello}


UI_EXPECT = {"web": SPRINGDOC, "flux": SPRINGDOC_FLUX, "both": SPRINGDOC, "ui": SPRINGDOC, "mgmt": SPRINGDOC, "lib": None}


def _assert_one_starter_each(ws: Workspace) -> None:
    for m, ga in UI_EXPECT.items():
        deps = _deps(ws, f"{m}/pom.xml")
        docs = [g for g in deps if g.startswith("org.springdoc:")]
        assert docs == ([ga] if ga else []), (m, deps)
        assert not any(g.startswith("io.springfox:") for g in deps), (m, deps)
        if ga:
            assert _released(deps[ga]), (m, deps)      # nothing manages springdoc: each entry loads on its own


def test_root_managed_springfox_in_one_run_and_twice(real, cfg):
    ws, res = real(_ui_reactor_files(), CaseType.SPRING_BOOT, {"springfox"})
    assert res.ok, res.error
    _all_poms_load(ws, cfg)
    _assert_one_starter_each(ws)
    # the root's management entry of the old artifact stays (the completion step removes stale ones at the end)
    assert "io.springfox:springfox-boot-starter" in _deps(ws, "pom.xml", managed=True)
    ws.commit("first run")
    again = _run_planned(ws, cfg, CaseType.SPRING_BOOT, {"springfox"})
    assert again.ok, again.error
    _all_poms_load(ws, cfg)
    assert not ws.is_dirty(), "a second recipe run changed the converted tree"


def test_root_managed_springfox_per_service_runs(real, cfg):
    """One recipe run per module from the root (-pl <m> -am): every pom loads between the runs."""
    ws, res = real(_ui_reactor_files(), CaseType.SPRING_BOOT, {"springfox"}, extra_args=["-pl", "web", "-am"])
    assert res.ok, res.error
    _all_poms_load(ws, cfg)
    for m in ("flux", "both", "ui", "mgmt"):
        r = _run_planned(ws, cfg, CaseType.SPRING_BOOT, {"springfox"}, ["-pl", m, "-am"])
        assert r.ok, (m, r.error)
        _all_poms_load(ws, cfg)
    _assert_one_starter_each(ws)


# ------------------------------------------------------------------------------------------------ property versions
def _prop_of(text: str, name: str):
    m = re.search(rf"<{re.escape(name)}>([^<]*)</{re.escape(name)}>", text)
    return m.group(1) if m else None


def _with_props(pom: str, props: str) -> str:
    return pom.replace("<properties><java.version>1.8</java.version></properties>",
                       f"<properties><java.version>1.8</java.version>{props}</properties>")


FOX_PROP = _d("io.springfox", "springfox-boot-starter", "${springfox.version}")
HX_PROP = _d("org.springframework.cloud", "spring-cloud-starter-netflix-hystrix", "${hystrix.version}")


def test_a_property_version_becomes_a_literal_and_the_property_keeps_its_value(real, cfg):
    pom = _with_props(_pom("eol-app", f"<dependencies>{WEB_DEP}{FOX_PROP}</dependencies>"),
                      "<springfox.version>3.0.0</springfox.version>")
    files = {"pom.xml": pom, "src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER}
    ws, res = real(files, CaseType.SPRING_BOOT, {"springfox"})
    assert res.ok, res.error
    text = ws.read("pom.xml")
    assert _prop_of(text, "springfox.version") == "3.0.0"
    assert _deps(ws, "pom.xml")[SPRINGDOC] == _newest_local("springdoc-openapi-starter-webmvc-ui")


def _prop_reactor(prop_xml: str, dep: str) -> dict[str, str]:
    root = _with_props(_pom("eol-parent", "<modules><module>s1</module><module>s2</module></modules>",
                            packaging="pom"), prop_xml)
    return {"pom.xml": root, "s1/pom.xml": _child("eol-s1", f"{WEB_DEP}{dep}"),
            "s2/pom.xml": _child("eol-s2", f"{WEB_DEP}{dep}"),
            "s1/src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
            "s2/src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER,
            "s1/src/main/java/com/example/eol/api/LedgerService.java": SERVICE,
            "s2/src/main/java/com/example/eol/api/LedgerService.java": SERVICE}


def _resolves(ws: Workspace, cfg, module: str) -> None:
    env = dict(os.environ, JAVA_HOME=str(JDK21))
    p = subprocess.run([str(cfg.build.mvn), "-q", "-B", "-pl", module, "dependency:resolve"], cwd=ws.root, env=env,
                       capture_output=True, text=True, timeout=900)
    assert p.returncode == 0, p.stdout[-2000:]


@pytest.mark.parametrize("per_service", [False, True])
def test_a_root_property_is_not_changed_while_a_service_still_reads_it(real, cfg, per_service):
    files = _prop_reactor("<springfox.version>3.0.0</springfox.version>", FOX_PROP)
    if not per_service:
        ws, res = real(files, CaseType.SPRING_BOOT, {"springfox"})
        assert res.ok, res.error
    else:
        ws, res = real(files, CaseType.SPRING_BOOT, {"springfox"}, extra_args=["-pl", "s1", "-am"])
        assert res.ok, res.error
        assert _prop_of(ws.read("pom.xml"), "springfox.version") == "3.0.0"
        assert "springfox-boot-starter" in ws.read("s2/pom.xml")            # s2 not converted yet, still loads
        _all_poms_load(ws, cfg)
        _resolves(ws, cfg, "s2")
        r = _run_planned(ws, cfg, CaseType.SPRING_BOOT, {"springfox"}, ["-pl", "s2", "-am"])
        assert r.ok, r.error
    _all_poms_load(ws, cfg)
    assert _prop_of(ws.read("pom.xml"), "springfox.version") == "3.0.0"
    for m in ("s1", "s2"):
        deps = _deps(ws, f"{m}/pom.xml")
        assert [g for g in deps if g.startswith("org.springdoc:")] == [SPRINGDOC], (m, deps)
        assert re.fullmatch(r"\d+(\.\d+)+", deps[SPRINGDOC] or ""), (m, deps)      # a literal, not ${…}
    ws.commit("converted")
    again = _run_planned(ws, cfg, CaseType.SPRING_BOOT, {"springfox"})
    assert again.ok, again.error
    assert not ws.is_dirty(), "a second recipe run changed the converted tree"


def test_a_root_hystrix_property_per_service(real, cfg):
    files = _prop_reactor("<hystrix.version>2.2.10.RELEASE</hystrix.version>", HX_PROP)
    ws, res = real(files, CaseType.SPRING_BOOT, {"hystrix"}, extra_args=["-pl", "s1", "-am"])
    assert res.ok, res.error
    assert _prop_of(ws.read("pom.xml"), "hystrix.version") == "2.2.10.RELEASE"
    _all_poms_load(ws, cfg)
    _resolves(ws, cfg, "s2")
    r = _run_planned(ws, cfg, CaseType.SPRING_BOOT, {"hystrix"}, ["-pl", "s2", "-am"])
    assert r.ok, r.error
    _all_poms_load(ws, cfg)
    assert _prop_of(ws.read("pom.xml"), "hystrix.version") == "2.2.10.RELEASE"
    for m in ("s1", "s2"):
        text = ws.read(f"{m}/pom.xml")
        assert "spring-cloud-starter-netflix-hystrix" not in text and "${hystrix.version}" not in text, m
        assert R4J in _deps(ws, f"{m}/pom.xml"), m


# ------------------------------------------------------------------------------------------------ entry matching
def _entries(ws: Workspace, rel: str) -> list[tuple[str, str | None, str | None, str | None]]:
    """(g:a, version, classifier, type) of every declared entry, duplicates kept."""
    out = []
    for d in _tree(ws, rel).findall("m:dependencies/m:dependency", NS):
        out.append((f"{d.findtext('m:groupId', namespaces=NS)}:{d.findtext('m:artifactId', namespaces=NS)}",
                    d.findtext("m:version", namespaces=NS), d.findtext("m:classifier", namespaces=NS),
                    d.findtext("m:type", namespaces=NS)))
    return out


UI_SOURCES = _d("io.springfox", "springfox-swagger-ui", "3.0.0", "<classifier>sources</classifier>")


@pytest.mark.parametrize("beside", ["", "boot-starter"])
def test_an_entry_with_a_classifier_is_not_swapped(real, cfg, beside):
    """The plain UI entry becomes the springdoc starter; the same artifact with a classifier is never turned into a
    springdoc entry with that classifier, also where the starter swap drops the plain UI entry."""
    deps = WEB_DEP + (SPRINGFOX_DEP if beside else "") + _d("io.springfox", "springfox-swagger-ui", "3.0.0") \
        + UI_SOURCES
    files = {"pom.xml": _pom("eol-app", f"<dependencies>{deps}</dependencies>"),
             "src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER}
    ws, res = real(files, CaseType.SPRING_BOOT, {"springfox"})
    assert res.ok, res.error
    _all_poms_load(ws, cfg)
    got = _entries(ws, "pom.xml")
    docs = [e for e in got if e[0].startswith("org.springdoc:")]
    assert [(ga, c, t) for ga, _v, c, t in docs] == [(SPRINGDOC, None, None)], got
    assert docs[0][1] == _newest_local("springdoc-openapi-starter-webmvc-ui"), got
    # what is left of the classifier entry is the as-is artifact (the upstream recipe may remove it), never springdoc
    assert all(e == ("io.springfox:springfox-swagger-ui", "3.0.0", "sources", None)
               for e in got if e[2] is not None), got


def test_an_entry_of_another_group_with_the_same_artifact_id_is_left_alone(real, cfg):
    """io.springfox:springfox-boot-starter becomes the springdoc starter; org.example:springfox-boot-starter (a
    pom-type module of the reactor) keeps its groupId, artifactId, version and type, and its own pom is untouched."""
    third = _pom("springfox-boot-starter", "", packaging="pom").replace(
        f"<groupId>{G}</groupId><artifactId>springfox-boot-starter</artifactId>",
        "<groupId>org.example</groupId><artifactId>springfox-boot-starter</artifactId>")
    root = _pom("eol-parent", "<modules><module>third</module><module>app</module></modules>", packaging="pom")
    other = _d("org.example", "springfox-boot-starter", "1.0-SNAPSHOT", "<type>pom</type>")
    files = {"pom.xml": root, "third/pom.xml": third,
             "app/pom.xml": _child("eol-app", f"{WEB_DEP}{SPRINGFOX_DEP}{other}"),
             "app/src/main/java/com/example/eol/web/InvoiceController.java": CONTROLLER}
    ws, res = real(files, CaseType.SPRING_BOOT, {"springfox"})
    assert res.ok, res.error
    _all_poms_load(ws, cfg)
    third_now = ws.read("third/pom.xml")                # the Boot upgrade raises its parent; nothing else of ours
    assert "<groupId>org.example</groupId><artifactId>springfox-boot-starter</artifactId>" in third_now
    assert "springdoc" not in third_now and "<packaging>pom</packaging>" in third_now
    got = _entries(ws, "app/pom.xml")
    assert [e[0] for e in got if e[0].startswith("org.springdoc:")] == [SPRINGDOC], got
    assert ("org.example:springfox-boot-starter", "1.0-SNAPSHOT", None, "pom") in got, got
    assert not any(e[0].startswith("io.springfox:") for e in got), got
