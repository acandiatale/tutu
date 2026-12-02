"""v2.1z-cs: the leftover detectors (`sbmig.analyze.leftovers`).

One small git repository per kind, what "finished" means per kind (the row disappears), the completeness of a
scan, and hostile input (a file over the size cap, a symbolic link, a binary file named .java, a broken rule,
quadratic shapes at the size cap)."""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from sbmig.analyze.leftovers import (actionable, find_leftovers, leftover_l2, load_rules, pom_entries, property_items,
                                     property_keys, scan_leftovers)

POM = """<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>{aid}</artifactId>
<version>1</version>
<dependencyManagement><dependencies>{mgmt}</dependencies></dependencyManagement>
<dependencies>{deps}</dependencies></project>
"""
FALLBACK = """package a;
import io.github.resilience4j.circuitbreaker.annotation.CircuitBreaker;
public class S {{
    @CircuitBreaker(name = "default", fallbackMethod = "fb")
    public String get(String id) {{ return id; }}
    public String fb({params}) {{ return "x"; }}
}}
"""
ASPECTJ = "org.springframework.boot:spring-boot-starter-aspectj"


def dep(ga: str, extra: str = "") -> str:
    g, a = ga.split(":")
    return f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId>{extra}</dependency>"


def write(root: Path, rel: str, text: str | bytes) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        p.write_bytes(text)
    else:
        p.write_text(text, encoding="utf-8")
    return p


def pom(root: Path, rel: str = "pom.xml", deps=(), mgmt=(), aid: str = "demo") -> None:
    write(root, rel, POM.format(aid=aid, deps="".join(deps), mgmt="".join(mgmt)))


def track(root: Path) -> None:
    """The detectors read what git tracks: make `root` a repository and stage everything (deletions included)."""
    if not (root / ".git").exists():
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)


def rows(root, cfg, libs=None):
    track(root)
    scan = scan_leftovers(root, cfg, libs)
    assert scan.complete, scan.why
    return [(r.library, r.kind, r.file, r.what) for r in scan.rows]


# ---------------------------------------------------------------------------------------------- per kind
def test_dependency_and_management_use_the_libraries_own_lists(tmp_path, cfg):
    pom(tmp_path, deps=[dep("com.netflix.hystrix:hystrix-core"), dep("io.swagger:swagger-annotations")],
        mgmt=[dep("org.springframework.cloud:spring-cloud-sleuth-zipkin", "<version>3.1.10</version>")])
    got = rows(tmp_path, cfg)
    assert ("hystrix", "dependency", "pom.xml", "com.netflix.hystrix:hystrix-core") in got
    assert ("sleuth", "management", "pom.xml", "org.springframework.cloud:spring-cloud-sleuth-zipkin") in got
    # the advisory's own artifact list (springfox: io.swagger:swagger-annotations) counts too
    assert ("springfox", "dependency", "pom.xml", "io.swagger:swagger-annotations") in got
    pom(tmp_path)
    assert rows(tmp_path, cfg) == []


def test_exclusions_and_comments_are_not_dependencies(tmp_path, cfg):
    ex = ("<exclusions><exclusion><groupId>io.springfox</groupId><artifactId>springfox-core</artifactId>"
          "</exclusion></exclusions>")
    pom(tmp_path, deps=[dep("com.example:lib", ex),
                        "<!-- <dependency><groupId>io.springfox</groupId><artifactId>x</artifactId></dependency> -->"])
    assert rows(tmp_path, cfg) == []


def test_eureka_is_never_a_leftover(tmp_path, cfg):
    pom(tmp_path, deps=[dep("org.springframework.cloud:spring-cloud-starter-netflix-eureka-client")])
    assert rows(tmp_path, cfg) == []


def test_import(tmp_path, cfg):
    pom(tmp_path)
    write(tmp_path, "src/main/java/A.java", "package a;\nimport springfox.documentation.service.ApiInfo;\n"
                                            "// import com.netflix.hystrix.HystrixCommand;\n"
                                            "/*\nimport com.netflix.hystrix.HystrixCommand;\n*/\nclass A {}\n")
    assert rows(tmp_path, cfg) == [("springfox", "import", "src/main/java/A.java", "springfox.documentation.")]
    write(tmp_path, "src/main/java/A.java", "package a;\nclass A {}\n")
    assert rows(tmp_path, cfg) == []


def test_property_keys_are_report_only(tmp_path, cfg):
    pom(tmp_path)
    write(tmp_path, "src/main/resources/application.properties", "spring.zipkin.base-url=http://z:9411\n# spring.sleuth.x=1\n")
    write(tmp_path, "src/main/resources/application-dev.yml",
          "spring:\n  sleuth:\n    sampler:\n      rate: 10\n  application:\n    name: x\n")
    got = rows(tmp_path, cfg, ["sleuth"])
    assert got == [("sleuth", "property", "src/main/resources/application-dev.yml", "spring.sleuth.sampler.rate"),
                   ("sleuth", "property", "src/main/resources/application.properties", "spring.zipkin.base-url")]
    assert actionable(find_leftovers(tmp_path, cfg, ["sleuth"])) == []
    assert leftover_l2("sleuth", find_leftovers(tmp_path, cfg, ["sleuth"])) == "eol|sleuth|"


def test_zipkin_endpoint_value_is_a_property_row(tmp_path, cfg):
    pom(tmp_path, deps=[dep("org.springframework.boot:spring-boot-starter-zipkin")])
    write(tmp_path, "src/main/resources/application.yml",
          "management:\n  tracing:\n    export:\n      zipkin:\n        endpoint: http://zipkin.example.invalid:9411/zipkin\n"
          "cloud:\n  aws:\n    s3:\n      endpoint: https://s3.example.invalid\n")
    write(tmp_path, "src/main/resources/application-prod.properties",
          "management.tracing.export.zipkin.endpoint=${ZIPKIN_URL:http://zipkin:9411}\n")
    write(tmp_path, "src/main/resources/application-dev.properties",
          "management.tracing.export.zipkin.endpoint=${ZIPKIN_URL:http\\://zipkin\\:9411/api/v2/spans}\n")
    # a placeholder is a value to check like any value that does not visibly end in /api/v2/spans
    assert rows(tmp_path, cfg, ["sleuth"]) == [
        ("sleuth", "property", "src/main/resources/application-prod.properties",
         "management.tracing.export.zipkin.endpoint"),
        ("sleuth", "property", "src/main/resources/application.yml", "management.tracing.export.zipkin.endpoint")]
    (tmp_path / "src/main/resources/application-prod.properties").unlink()
    write(tmp_path, "src/main/resources/application.yml",
          "management:\n  tracing:\n    export:\n      zipkin:\n        endpoint: http://z:9411/api/v2/spans\n")
    assert rows(tmp_path, cfg, ["sleuth"]) == []


def test_yaml_flattening():
    text = ("a:\n  b: 1\n  c:\n    d: |\n      e: not a key\n    f: x\n  list:\n    - one\n---\ng.h: 2\n'q.r': 3\n")
    assert property_keys("application.yml", text) == ["a.b", "a.c.d", "a.c.f", "a.list", "g.h", "q.r"]
    assert property_items("application.properties", "a.b = c\nx:y\n") == [("a.b", "c"), ("x", "y")]


def test_pom_entries_shapes():
    text = POM.format(aid="x", deps=dep("a:b"), mgmt=dep("c:d"))
    assert pom_entries(text) == [("c:d", "management"), ("a:b", "dependency")]
    plugin = ("<project><build><plugins><plugin><artifactId>p</artifactId><dependencies>" + dep("e:f")
              + "</dependencies></plugin></plugins></build></project>")
    assert pom_entries(plugin) == [("e:f", "dependency")]


# ---------------------------------------------------------------------------------------------- usage rules
@pytest.mark.parametrize("params,left", [
    ("String id", True),
    ("String id, Throwable t", False),
    ("String id, RuntimeException e", False),
    ("@PathVariable(\"id\") String id, CallNotPermittedException e", False),
])
def test_fallback_throwable(tmp_path, cfg, params, left):
    pom(tmp_path, deps=[dep(ASPECTJ)])
    write(tmp_path, "src/main/java/a/S.java", FALLBACK.format(params=params))
    got = rows(tmp_path, cfg, ["hystrix"])
    assert (("hystrix", "usage", "src/main/java/a/S.java", "hystrix.fallback-throwable") in got) is left


def test_fallback_overload_with_throwable_counts(tmp_path, cfg):
    pom(tmp_path, deps=[dep(ASPECTJ)])
    text = FALLBACK.format(params="String id").replace(
        "}\n}", "}\n    public String fb(String id, Throwable t) { return null; }\n}")
    write(tmp_path, "src/main/java/a/S.java", text)
    assert rows(tmp_path, cfg, ["hystrix"]) == []


def test_fallback_declared_in_another_class_is_not_flagged(tmp_path, cfg):
    """Only what an edit in the listed file can clear: a fallback inherited from a parent class is not flagged."""
    pom(tmp_path, deps=[dep(ASPECTJ)])
    write(tmp_path, "src/main/java/a/Base.java",
          "package a;\npublic abstract class Base {\n  protected String fb(String id, Throwable t) { return \"f\"; }\n}\n")
    write(tmp_path, "src/main/java/a/S.java",
          "package a;\nimport io.github.resilience4j.circuitbreaker.annotation.CircuitBreaker;\n"
          "public class S extends Base {\n  @CircuitBreaker(name=\"a\", fallbackMethod = \"fb\")\n"
          "  public String get(String id) { return fb(id, null); }\n}\n")
    assert rows(tmp_path, cfg, ["hystrix"]) == []


def test_aspect_starter_points_at_the_module_pom(tmp_path, cfg):
    pom(tmp_path, aid="root")
    pom(tmp_path, "api/pom.xml", aid="api")
    write(tmp_path, "api/src/main/java/a/S.java", FALLBACK.format(params="String id, Throwable t"))
    assert rows(tmp_path, cfg, ["hystrix"]) == [("hystrix", "usage", "api/pom.xml", "hystrix.aspect-starter")]
    pom(tmp_path, "api/pom.xml", aid="api", deps=[dep(ASPECTJ)])
    assert rows(tmp_path, cfg, ["hystrix"]) == []


@pytest.mark.parametrize("shape", ["comment", "management-only", "exclusion"])
def test_aspect_starter_needs_a_real_dependency(tmp_path, cfg, shape):
    text = {
        "comment": POM.format(aid="x", mgmt="", deps="<!-- " + dep(ASPECTJ) + " -->"),
        "management-only": POM.format(aid="x", deps="", mgmt=dep(ASPECTJ, "<version>4.1.0</version>")),
        "exclusion": POM.format(aid="x", mgmt="", deps=dep("a:b", "<exclusions><exclusion><groupId>org.aspectj"
                                                                  "</groupId><artifactId>aspectjweaver</artifactId>"
                                                                  "</exclusion></exclusions>")),
    }[shape]
    write(tmp_path, "pom.xml", text)
    write(tmp_path, "src/main/java/a/S.java", FALLBACK.format(params="String id, Throwable t"))
    assert ("hystrix", "usage", "pom.xml", "hystrix.aspect-starter") in rows(tmp_path, cfg, ["hystrix"])


def test_openapi_annotations_need_springdoc_or_the_annotations_artifact(tmp_path, cfg):
    pom(tmp_path, aid="root")
    pom(tmp_path, "web/pom.xml", aid="web")
    write(tmp_path, "web/src/main/java/W.java", "import io.swagger.v3.oas.annotations.Operation;\nclass W {}\n")
    assert rows(tmp_path, cfg, ["springfox"]) == [("springfox", "usage", "web/pom.xml",
                                                   "springfox.openapi-annotations-dependency")]
    pom(tmp_path, "web/pom.xml", aid="web", deps=[dep("io.swagger.core.v3:swagger-annotations-jakarta")])
    assert rows(tmp_path, cfg, ["springfox"]) == []
    pom(tmp_path, "web/pom.xml", aid="web", deps=[dep("org.springdoc:springdoc-openapi-starter-webmvc-ui")])
    assert rows(tmp_path, cfg, ["springfox"]) == []


def test_springdoc_1x_does_not_satisfy_the_springdoc_rules(tmp_path, cfg):
    """The Boot umbrella can leave springdoc-openapi-ui 1.x when the 2.x/3.x starter could not be resolved: that
    artifact does not run on Boot 4 and does not count."""
    pom(tmp_path, deps=[dep("org.springdoc:springdoc-openapi-ui")])
    write(tmp_path, "src/main/java/C.java", "import io.swagger.v3.oas.annotations.Operation;\nclass C {}\n")
    assert rows(tmp_path, cfg, ["springfox"]) == [("springfox", "usage", "pom.xml",
                                                   "springfox.openapi-annotations-dependency")]


def test_springdoc_types_need_springdoc(tmp_path, cfg):
    pom(tmp_path, deps=[dep("io.swagger.core.v3:swagger-annotations-jakarta")])
    write(tmp_path, "src/main/java/C.java", "import org.springdoc.core.models.GroupedOpenApi;\nclass C {}\n")
    assert rows(tmp_path, cfg, ["springfox"]) == [("springfox", "usage", "pom.xml", "springfox.springdoc-dependency")]


def test_tracing_bridge_points_at_a_pom(tmp_path, cfg):
    pom(tmp_path, deps=[dep("io.micrometer:micrometer-tracing-bridge-brave")])
    write(tmp_path, "src/main/resources/application.properties", "management.tracing.sampling.probability=1.0\n")
    assert rows(tmp_path, cfg, ["sleuth"]) == [("sleuth", "usage", "pom.xml", "sleuth.tracing-bridge")]
    pom(tmp_path, deps=[dep("org.springframework.boot:spring-boot-starter-zipkin")])
    assert rows(tmp_path, cfg, ["sleuth"]) == []


BOOT_ZIPKIN = "org.springframework.boot:spring-boot-starter-zipkin"
BRIDGE = "io.micrometer:micrometer-tracing-bridge-brave"


def test_a_bridge_without_a_boot_tracing_module_is_a_leftover_without_any_setting(tmp_path, cfg):
    """Plain Sleuth ends with only the bridge: on Boot 4 nothing traces. Each module is judged by its own pom chain:
    a Zipkin starter in a sibling module does not count."""
    pom(tmp_path, aid="root")
    pom(tmp_path, "plain/pom.xml", aid="plain", deps=[dep(BRIDGE)])
    pom(tmp_path, "otel/pom.xml", aid="otel", deps=[dep(BRIDGE), dep("io.opentelemetry:opentelemetry-exporter-otlp")])
    pom(tmp_path, "zk/pom.xml", aid="zk", deps=[dep(BOOT_ZIPKIN)])
    write(tmp_path, "zk/src/main/resources/application.yml", "management:\n  tracing:\n    sampling:\n"
                                                             "      probability: 1.0\n")
    assert rows(tmp_path, cfg, ["sleuth"]) == [("sleuth", "usage", "otel/pom.xml", "sleuth.tracing-bridge"),
                                               ("sleuth", "usage", "plain/pom.xml", "sleuth.tracing-bridge")]
    pom(tmp_path, "plain/pom.xml", aid="plain",
        deps=[dep("org.springframework.boot:spring-boot-micrometer-tracing-brave")])
    pom(tmp_path, "otel/pom.xml", aid="otel", deps=[dep("io.micrometer:micrometer-tracing-bridge-otel"),
                                                     dep("org.springframework.boot:spring-boot-starter-opentelemetry")])
    assert rows(tmp_path, cfg, ["sleuth"]) == []


def test_a_bridge_answered_by_the_parent_pom(tmp_path, cfg):
    pom(tmp_path, aid="root", deps=[dep("org.springframework.boot:spring-boot-micrometer-tracing-brave")])
    pom(tmp_path, "svc/pom.xml", aid="svc", deps=[dep(BRIDGE)])
    assert rows(tmp_path, cfg, ["sleuth"]) == []


def test_tracing_settings_need_the_module_own_boot_module(tmp_path, cfg):
    pom(tmp_path, aid="root")
    pom(tmp_path, "a/pom.xml", aid="a")
    pom(tmp_path, "b/pom.xml", aid="b", deps=[dep(BOOT_ZIPKIN)])
    write(tmp_path, "a/src/main/resources/application.properties", "management.tracing.sampling.probability=1\n")
    assert rows(tmp_path, cfg, ["sleuth"]) == [("sleuth", "usage", "a/pom.xml", "sleuth.tracing-bridge")]


def test_l2_is_kinds_and_rule_ids_only(tmp_path, cfg):
    pom(tmp_path, deps=[dep("io.springfox:springfox-boot-starter")])
    write(tmp_path, "x/B.java", "import springfox.documentation.spring.web.plugins.Docket;\nclass B {}\n")
    write(tmp_path, "y/C.java", "import io.swagger.v3.oas.annotations.tags.Tag;\nclass C {}\n")
    write(tmp_path, "src/main/resources/application.yml", "springfox:\n  documentation:\n    enabled: true\n")
    track(tmp_path)
    got = find_leftovers(tmp_path, cfg, ["springfox"])
    assert leftover_l2("springfox", got) == \
        "eol|springfox|dependency,import,usage:springfox.openapi-annotations-dependency"


# ---------------------------------------------------------------------------------------------- what is read
def test_only_tracked_files_are_read(tmp_path, cfg):
    pom(tmp_path)
    write(tmp_path, ".gitignore", "application-local.yml\nscratch/\n")
    write(tmp_path, "src/main/resources/application-local.yml", "hystrix:\n  command: {}\n")
    write(tmp_path, "scratch/Old.java", "import com.netflix.hystrix.HystrixCommand;\n")
    assert rows(tmp_path, cfg) == []
    write(tmp_path, "src/main/java/New.java", "import com.netflix.hystrix.HystrixCommand;\n")
    track(tmp_path)
    subprocess.run(["git", "rm", "-q", "--cached", "src/main/java/New.java"], cwd=tmp_path, check=True)
    assert scan_leftovers(tmp_path, cfg).rows == []                         # untracked: not read either


def test_the_file_cap_counts_candidates_only(tmp_path, cfg):
    c = cfg.model_copy(deep=True)
    c.completion.max_files = 3
    pom(tmp_path)
    for i in range(40):
        write(tmp_path, f"static/i{i}.gif", b"GIF89a")
    write(tmp_path, "src/A.java", "class A {}\n")
    track(tmp_path)
    assert scan_leftovers(tmp_path, c).complete
    for i in range(4):
        write(tmp_path, f"src/B{i}.java", "class B {}\n")
    track(tmp_path)
    scan = scan_leftovers(tmp_path, c)
    assert (scan.complete, scan.why, scan.rows) == (False, "max-files", [])


def test_not_a_repository_is_incomplete(tmp_path, cfg):
    pom(tmp_path, deps=[dep("com.netflix.hystrix:hystrix-core")])
    scan = scan_leftovers(tmp_path, cfg)
    assert (scan.complete, scan.why) == (False, "not-git")
    assert find_leftovers(tmp_path, cfg) == []


# ---------------------------------------------------------------------------------------------- hostile input
CAP = 8192 * 1024                                         # completion.max_file_kb (default) in bytes
# The time one scan of a file at the cap may take. Alone the slowest shape takes about 1.5 s; the bound leaves room
# for a loaded machine (parallel workers, Maven runs beside the tests). The quadratic shapes these tests guard took
# minutes at a fraction of this size, so the bound still tells linear from quadratic.
BOUND_S = 20.0


def test_a_generated_source_of_several_mib_is_read(tmp_path, cfg):
    """Generated sources of a few MiB are normal in company projects: they are read, not a reason to stop."""
    pom(tmp_path)
    body = "package a;\nimport com.netflix.hystrix.HystrixCommand;\nclass Gen {\n" + "    int f;\n" * 600_000 + "}\n"
    assert 3 * 1024 * 1024 < len(body) < CAP
    write(tmp_path, "src/main/java/a/Gen.java", body)
    assert rows(tmp_path, cfg) == [("hystrix", "import", "src/main/java/a/Gen.java", "com.netflix.hystrix.")]


def test_a_file_over_the_size_cap_makes_the_scan_incomplete_and_is_named(tmp_path, cfg):
    pom(tmp_path)
    write(tmp_path, "src/Big.java", "class Big {\n" + ("// " + "x" * 97 + "\n") * (CAP // 100 + 10) + "}\n")
    track(tmp_path)
    t0 = time.monotonic()
    scan = scan_leftovers(tmp_path, cfg)
    assert time.monotonic() - t0 < BOUND_S
    assert (scan.complete, scan.why, scan.file, scan.rows) == (False, "max-file-kb", "src/Big.java", [])


def test_symlink_and_binary_are_not_read(tmp_path, cfg):
    outside = tmp_path / "outside"
    write(outside, "Secret.java", "import com.netflix.hystrix.HystrixCommand;\n")
    proj = tmp_path / "proj"
    pom(proj)
    os.symlink(outside / "Secret.java", proj / "Link.java")
    os.symlink(outside, proj / "linked-dir")
    write(proj, "Bin.java", b"\x00\x01import com.netflix.hystrix.HystrixCommand;\n")
    assert rows(proj, cfg) == []


def test_broken_rule_is_dropped(tmp_path, cfg):
    bad = write(tmp_path / "r", "rules.yml", "libraries:\n  hystrix:\n    usage:\n      - id: hystrix.bad\n"
                                             "        find: '('\n        expect_in: file\n")
    c = cfg.model_copy(deep=True)
    c.completion.extra_files = [str(bad)]
    r = load_rules(c)
    assert r["hystrix"].usage == []                       # later file wins by library id; the bad rule is dropped
    pom(tmp_path / "p")
    assert rows(tmp_path / "p", c, ["hystrix"]) == []


def test_never_raises(tmp_path, cfg):
    assert scan_leftovers(tmp_path / "missing", cfg).complete is False
    assert scan_leftovers(None, cfg).complete is False
    assert find_leftovers(None, cfg) == []


@pytest.mark.parametrize("unit", ["\n", "\n\n/*\n"])
def test_blank_line_runs_in_a_source_at_the_size_cap_are_linear(tmp_path, cfg, unit):
    pom(tmp_path)
    body = "package a;\n" + unit * ((CAP - 200) // len(unit)) + "class A {}\n"
    write(tmp_path, "src/main/java/a/A.java", body)
    track(tmp_path)
    t0 = time.monotonic()
    scan = scan_leftovers(tmp_path, cfg)
    assert time.monotonic() - t0 < BOUND_S, "the scan of one source file must be linear"
    assert scan.complete and scan.rows == []


@pytest.mark.parametrize("unit", ["<!--", "<dependencyManagement>", "<exclusions>", "<dependency>", "<a "])
def test_unclosed_openers_in_a_pom_at_the_size_cap_are_linear(tmp_path, cfg, unit):
    text = "<project>" + unit * ((CAP - 40) // len(unit)) + "</project>"
    t0 = time.monotonic()
    pom_entries(text)
    assert time.monotonic() - t0 < BOUND_S
    write(tmp_path, "pom.xml", text)
    track(tmp_path)
    t0 = time.monotonic()
    assert scan_leftovers(tmp_path, cfg).complete
    assert time.monotonic() - t0 < BOUND_S


# ---------------------------------------------------------------------------------------------- as-is setting keys
DELETED = ["spring.sleuth.sampler.rate", "spring.sleuth.supports-join", "spring.sleuth.trace-id128"]


@pytest.mark.parametrize("git", [True, False])
def test_asis_keys_from_yml_properties_and_a_profile_file(tmp_path, cfg, git):
    from sbmig.analyze.leftovers import asis_setting_keys
    pom(tmp_path)
    write(tmp_path, "src/main/resources/application.yml",
          "spring:\n  sleuth:\n    sampler:\n      rate: 10\n    supports-join: false\n  application:\n    name: x\n")
    write(tmp_path, "src/main/resources/application-prod.properties",
          "spring.sleuth.trace-id128=true\nspring.zipkin.base-url=http://z:9411\nhystrix.command.default.x=1\n")
    if git:
        track(tmp_path)
    keys, complete, why = asis_setting_keys(tmp_path, cfg, ["sleuth", "hystrix", "springfox"])
    assert complete and why == ""
    assert keys["sleuth"] == sorted(DELETED + ["spring.zipkin.base-url"])
    assert keys["hystrix"] == ["hystrix.command.default.x"] and "springfox" not in keys


def test_asis_keys_of_a_tree_without_settings(tmp_path, cfg):
    from sbmig.analyze.leftovers import asis_setting_keys
    pom(tmp_path)
    assert asis_setting_keys(tmp_path, cfg, ["sleuth"]) == ({}, True, "")


def test_asis_keys_of_a_big_settings_file_are_bounded(tmp_path, cfg):
    from sbmig.analyze.leftovers import ASIS_KEYS_MAX, asis_setting_keys
    pom(tmp_path)
    lines = "".join(f"spring.sleuth.k{i}=v\n" for i in range(60000))
    write(tmp_path, "application.properties", (lines * 8)[: CAP - 10])
    t0 = time.monotonic()
    keys, complete, _ = asis_setting_keys(tmp_path, cfg, ["sleuth"])
    assert time.monotonic() - t0 < BOUND_S
    assert complete and len(keys["sleuth"]) == ASIS_KEYS_MAX
    write(tmp_path, "application.properties", lines * 9)            # over the size cap: unknown, empty
    from sbmig.analyze.leftovers import asis_setting_scan
    assert asis_setting_scan(tmp_path, cfg, ["sleuth"]) == ({}, False, "max-file-kb", "application.properties")


def test_a_renamed_key_is_checked_only_when_the_asis_project_had_the_old_one(tmp_path, cfg):
    pom(tmp_path, deps=[dep("org.springframework.boot:spring-boot-starter-zipkin")])
    write(tmp_path, "src/main/resources/application.yml", "management:\n  tracing:\n    propagation:\n      type: B3\n")
    track(tmp_path)
    assert scan_leftovers(tmp_path, cfg, ["sleuth"]).rows == []
    asis = {"sleuth": ["spring.sleuth.propagation.type"]}
    got = [(r.kind, r.file, r.what) for r in scan_leftovers(tmp_path, cfg, ["sleuth"], asis_keys=asis).rows]
    assert got == [("property", "src/main/resources/application.yml", "management.tracing.propagation.type")]


def test_a_module_gets_tracing_through_a_sibling_module(tmp_path, cfg):
    """A boot module whose settings configure tracing and that depends on a sibling module declaring the bridge and
    the Boot tracing module is finished: the sibling's dependencies reach it."""
    pom(tmp_path, aid="root")
    pom(tmp_path, "comp/pom.xml", aid="comp", deps=[dep(BRIDGE), dep("org.springframework.boot:spring-boot-micrometer-tracing-brave")])
    pom(tmp_path, "boot/pom.xml", aid="boot", deps=[dep("com.example:comp")])
    write(tmp_path, "boot/src/main/resources/application.yml", "management:\n  tracing:\n    sampling:\n"
                                                               "      probability: 1.0\n")
    assert rows(tmp_path, cfg, ["sleuth"]) == []
    pom(tmp_path, "boot/pom.xml", aid="boot", deps=[dep("com.example:other")])
    assert rows(tmp_path, cfg, ["sleuth"]) == [("sleuth", "usage", "boot/pom.xml", "sleuth.tracing-bridge")]


def test_pom_info_reads_the_coordinates():
    from sbmig.analyze.leftovers import pom_info
    text = ("<project><parent><groupId>g.p</groupId><artifactId>par</artifactId></parent><artifactId>m</artifactId>"
            "<dependencies>" + dep("a:b") + "</dependencies></project>")
    assert pom_info(text) == ("g.p:m", [("a:b", "dependency")])


def test_advised_keys_survive_the_cap(tmp_path, cfg):
    """A hostile tree with many sleuth keys that sort before them cannot push the keys the report words out."""
    from sbmig.analyze.leftovers import ASIS_KEYS_MAX, asis_setting_keys
    from sbmig.report.eol import ADVISED_ASIS_KEYS
    pom(tmp_path)
    filler = "".join(f"spring.sleuth.a{i:04d}=v\n" for i in range(ASIS_KEYS_MAX + 50))
    write(tmp_path, "application.properties", filler + "spring.sleuth.trace-id128=true\nspring.zipkin.encoding=JSON\n"
                                               "spring.sleuth.propagation.type=B3\n")
    keys, complete, _ = asis_setting_keys(tmp_path, cfg, ["sleuth"])
    got = keys["sleuth"]
    assert complete and len(got) == ASIS_KEYS_MAX
    advised = set(ADVISED_ASIS_KEYS["sleuth"])
    assert got[:3] == sorted(k for k in ["spring.sleuth.trace-id128", "spring.zipkin.encoding",
                                         "spring.sleuth.propagation.type"] if k in advised)


def test_a_sibling_named_with_the_project_group_id_property(tmp_path, cfg):
    """The company layout writes the sibling as ${project.groupId}:<artifactId> (module/boot-jar -> module/comp-jar)."""
    write(tmp_path, "pom.xml", "<project><groupId>com.example</groupId><artifactId>order-api</artifactId>"
                               "<modules><module>module/boot-jar</module><module>module/comp-jar</module></modules>"
                               "</project>")
    write(tmp_path, "module/comp-jar/pom.xml",
          "<project><parent><groupId>com.example</groupId><artifactId>order-api</artifactId></parent>"
          "<artifactId>order-api-comp</artifactId><dependencies>" + dep(BRIDGE)
          + dep("org.springframework.boot:spring-boot-micrometer-tracing-brave") + "</dependencies></project>")
    write(tmp_path, "module/boot-jar/pom.xml",
          "<project><parent><groupId>com.example</groupId><artifactId>order-api</artifactId></parent>"
          "<artifactId>order-api-boot</artifactId><dependencies>"
          "<dependency><groupId>${project.groupId}</groupId><artifactId>order-api-comp</artifactId></dependency>"
          "</dependencies></project>")
    write(tmp_path, "module/boot-jar/src/main/resources/application.yml",
          "management:\n  tracing:\n    sampling:\n      probability: 1.0\n")
    assert rows(tmp_path, cfg, ["sleuth"]) == []


def test_the_moved_sleuth_switch_is_a_value_to_check_only_when_the_asis_project_had_it(tmp_path, cfg):
    pom(tmp_path, deps=[dep("org.springframework.boot:spring-boot-starter-zipkin")])
    write(tmp_path, "src/main/resources/application.properties", "management.tracing.export.enabled=false\n")
    track(tmp_path)
    assert scan_leftovers(tmp_path, cfg, ["sleuth"]).rows == []
    got = scan_leftovers(tmp_path, cfg, ["sleuth"], asis_keys={"sleuth": ["spring.sleuth.enabled"]}).rows
    assert [(r.kind, r.what) for r in got] == [("property", "management.tracing.export.enabled")]


def test_a_springfox_ui_artifact_with_no_springdoc_left_is_a_leftover_on_the_root_pom(tmp_path, cfg):
    """springfox-boot-starter documented every controller without Swagger code: when it is gone and no pom declares a
    springdoc starter, the documentation is gone."""
    pom(tmp_path, aid="root")
    pom(tmp_path, "web/pom.xml", aid="web", deps=[dep("org.springframework.boot:spring-boot-starter-webmvc")])
    track(tmp_path)
    asis = {"springfox": ["io.springfox:springfox-boot-starter"]}
    got = scan_leftovers(tmp_path, cfg, ["springfox"], asis_artifacts=asis).rows
    assert [(r.kind, r.file, r.what) for r in got] == [("usage", "pom.xml", "springfox.springdoc-ui-missing")]
    assert scan_leftovers(tmp_path, cfg, ["springfox"]).rows == []                      # no as-is facts: no row
    assert scan_leftovers(tmp_path, cfg, ["springfox"],
                          asis_artifacts={"springfox": ["io.springfox:springfox-swagger2"]}).rows == []
    pom(tmp_path, "web/pom.xml", aid="web", deps=[dep("org.springdoc:springdoc-openapi-starter-webmvc-ui")])
    track(tmp_path)
    assert scan_leftovers(tmp_path, cfg, ["springfox"], asis_artifacts=asis).rows == []
