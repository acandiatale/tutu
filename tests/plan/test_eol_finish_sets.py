"""v2.1z-cs: the finishing sets of the end-of-life libraries. Planned by the analyzer's library (`hystrix`, `sleuth`,
`springfox`), after the Boot / Framework sets in the ONE OpenRewrite run, one plan note each; `springfox_legacy`
only for a project that is not Spring Boot; `[]` switches a set off with a note; every id is catalogued."""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from sbmig.analyze import analyze_path
from sbmig.core.config import RecipeSetConfig
from sbmig.core.models import CaseType
from sbmig.plan import build_plan, transform_recipes
from sbmig.plan.catalog import config_recipe_sets, default_catalog
from sbmig.plan.planner import _Facts, _flatten, _reduced_buckets, v2_recipe_scope
from tests.analyze.helpers import dep, make_boot27, write

J21 = "org.openrewrite.java.migrate.UpgradeToJava21"
JAKARTA = "org.openrewrite.java.migrate.jakarta.JavaxMigrationToJakarta"
SERVLET10 = "org.openrewrite.java.migrate.jakarta.RemovalsServletJakarta10"
FW7 = "org.openrewrite.java.spring.framework.UpgradeSpringFramework_7_0"
BOOT4 = "org.openrewrite.java.spring.boot4.UpgradeSpringBoot_4_0"
PROPS41 = "org.openrewrite.java.spring.boot4.SpringBootProperties_4_1"
HYSTRIX = "com.company.migrate.HystrixToResilience4j"
AOP = "com.company.migrate.Resilience4jAspectjStarter"
SLEUTH = "com.company.migrate.SleuthToMicrometerTracing"
FOX2DOC = "com.company.migrate.SpringFoxToSpringDocCode"   # the upstream composite without its dependency step
DOC3 = "org.openrewrite.java.springdoc.UpgradeSpringDoc_3_0"
SPRINGDOC = "com.company.migrate.SpringdocStarter"
LOG = "com.company.migrate.StarterLoggingExclusion"
UI = "com.company.migrate.SpringfoxUiToSpringdoc"   # the in-place UI swap, before the Boot / Framework sets
REPO = Path(__file__).resolve().parents[2]


def _ids(case: CaseType, libs: set[str], cfg, notes: list[str] | None = None) -> list[str]:
    return [r.id for r in transform_recipes(_Facts(case, libs, {}), cfg, notes if notes is not None else [])]


def test_boot_project_gets_the_finishing_sets_after_the_boot_set(cfg) -> None:
    notes: list[str] = []
    ids = _ids(CaseType.SPRING_BOOT, {"hystrix", "sleuth", "springfox"}, cfg, notes)
    assert ids == [J21, HYSTRIX, UI, BOOT4, PROPS41, AOP, SLEUTH, SPRINGDOC, LOG]     # the umbrella runs SpringFoxToSpringDoc
    assert FOX2DOC not in ids
    boot = "the target Spring Boot version, none where the parent chain manages it"
    for lib, title, chain, version in (
            ("hystrix", "Resilience4j AOP starter", "Resilience4jAspectjStarter", boot),
            ("sleuth", "Sleuth → Micrometer Tracing", "SleuthToMicrometerTracing", boot),
            ("springfox", "Springfox → springdoc", "SpringdocStarter",
             "springdoc on the newest stable release sbmig resolves from the repository")):
        assert notes.count(f"transform: {lib} detected → {title} set {chain} after the Boot / Framework sets "
                           f"({version})") == 1, lib
    assert notes.count("transform: finishing sets planned → StarterLoggingExclusion last (the starters they add get "
                       "the spring-boot-starter-logging exclusion in a pom whose dependencies already exclude it)") == 1


def test_projects_that_are_not_boot_get_springfox_to_springdoc(cfg) -> None:
    assert _ids(CaseType.SPRING_LEGACY, {"springfox"}, cfg) == [J21, JAKARTA, UI, FW7, FOX2DOC, DOC3, SPRINGDOC, LOG]
    assert _ids(CaseType.SERVLET_TOMCAT, {"springfox", "sleuth"}, cfg) == [J21, JAKARTA, SERVLET10, UI, SLEUTH,
                                                                            FOX2DOC, DOC3, SPRINGDOC, LOG]
    assert _ids(CaseType.PURE_JAVA, {"springfox"}, cfg) == [J21, UI, FOX2DOC, DOC3, SPRINGDOC, LOG]


def test_nothing_without_the_libraries(cfg) -> None:
    notes: list[str] = []
    ids = _ids(CaseType.SPRING_BOOT, {"spring-cloud", "springdoc"}, cfg, notes)
    assert ids == [J21, BOOT4, PROPS41]                          # no finishing set, so no logging rule either
    assert not any("Micrometer" in n or "springdoc set" in n or "AOP starter" in n or "Logging" in n for n in notes)


def test_an_empty_set_is_noted_not_planned(cfg) -> None:
    cfg.openrewrite.recipes.sleuth_micrometer = []
    cfg.openrewrite.recipes.springfox_springdoc = []
    cfg.openrewrite.recipes.springfox_legacy = []
    notes: list[str] = []
    assert _ids(CaseType.SPRING_LEGACY, {"sleuth", "springfox"}, cfg, notes) == [J21, JAKARTA, FW7]
    assert ("transform: sleuth detected, the sleuth_micrometer set is empty → what the other recipes leave of it goes "
            "to the fix loop") in notes
    assert ("transform: springfox detected, the springfox_legacy / springfox_springdoc set is empty → what the other "
            "recipes leave of it goes to the fix loop") in notes


def test_boot_project_with_sleuth_zipkin_and_springfox_end_to_end_plan(tmp_path: Path, cfg) -> None:
    make_boot27(tmp_path)
    pom = tmp_path / "pom.xml"
    write(tmp_path, "pom.xml", pom.read_text(encoding="utf-8").replace(
        "</dependencies>", dep("org.springframework.cloud", "spring-cloud-starter-zipkin", "2.2.8.RELEASE")
        + dep("io.springfox", "springfox-boot-starter", "3.0.0") + "</dependencies>"))
    profile = analyze_path(tmp_path, cfg)
    assert profile.has_library("sleuth") and profile.has_library("springfox")      # spring-cloud-starter-zipkin
    plan = build_plan(profile, cfg)
    step = next(s for s in plan.steps if s.id == "transform.rewrite")
    assert [r.id for r in step.recipes] == [J21, UI, BOOT4, PROPS41, SLEUTH, SPRINGDOC, LOG]
    assert all(r.artifact is None for r in step.recipes if r.id.startswith("com.company."))
    assert step.title == ("OpenRewrite in one run: Java 21 + Springfox UI → springdoc + Spring Boot 4.1 + "
                          "Sleuth → Micrometer Tracing + "
                          "Springfox → springdoc + starter logging exclusions")


def test_msa_union_keeps_the_order(cfg) -> None:
    from sbmig.plan.planner import _case_buckets, _union
    parts = [_case_buckets(_Facts(CaseType.SPRING_BOOT, {"sleuth"}, {}), cfg, []),
             _case_buckets(_Facts(CaseType.SPRING_LEGACY, {"springfox", "hystrix"}, {}), cfg, [])]
    ids = _flatten(_union(parts))
    assert ids.index(BOOT4) < ids.index(AOP) < ids.index(SLEUTH) < ids.index(FOX2DOC) < ids.index(SPRINGDOC)
    assert ids.index(FW7) < ids.index(AOP)


LIBRARY_SETS = ["hystrix_resilience4j", "hystrix_aspectj", "sleuth_micrometer", "springfox_legacy",
                "springfox_springdoc", "starter_logging_exclusion"]


def test_reduced_run_leaves_every_library_set_out_even_when_listed(cfg) -> None:
    facts = _Facts(CaseType.SPRING_LEGACY, {"sleuth", "springfox", "hystrix"}, {})
    cfg.framework.recipe_sets = ["jdk21", *LIBRARY_SETS]
    notes: list[str] = []
    assert _flatten(_reduced_buckets(facts, cfg, notes)) == [J21]
    for name in LIBRARY_SETS:
        assert (f"{name} (a library-driven set: a framework run keeps end-of-life libraries advisory-only)"
                in notes[-1]), name


def test_upgrade_run_plans_no_library_set(cfg) -> None:
    from sbmig.plan.planner import _upgrade_buckets
    eol = _Facts(CaseType.SPRING_LEGACY, {"sleuth", "springfox", "hystrix", "spring-security"}, {})
    plain = _Facts(CaseType.SPRING_LEGACY, {"spring-security"}, {})
    notes: list[str] = []
    assert _flatten(_upgrade_buckets(eol, cfg, notes)) == _flatten(_upgrade_buckets(plain, cfg, []))
    assert ("transform: hystrix, sleuth, springfox detected → advisory only in a framework run (no library recipe: "
            "no restructure decides the versions a swap needs)") in notes
    cfg.upgrade.recipe_sets = ["jdk21", *LIBRARY_SETS]
    assert _flatten(_upgrade_buckets(eol, cfg, [])) == [J21]


def _framework_profile(root: Path, cfg, *, eol: bool, way: str):
    from sbmig.core.models import FrameworkEvidence, FrameworkUse
    from sbmig.plan.planner import upgrade_reason
    from tests.analyze.helpers import make_spring_legacy
    fw = "com.example.fw:example-fw-core"
    cfg.framework.artifacts = [fw]
    make_spring_legacy(root, security=False)
    if eol:
        pom = root / "pom.xml"
        write(root, "pom.xml", pom.read_text(encoding="utf-8").replace("<dependencies>", "<dependencies>" + "".join((
            dep("com.netflix.hystrix", "hystrix-javanica", "1.5.18"), dep("io.springfox", "springfox-swagger2", "2.9.2"),
            dep("org.springframework.cloud", "spring-cloud-starter-zipkin", "2.2.8.RELEASE"))), 1))
    profile = analyze_path(root, cfg)
    if eol:
        assert {"hystrix", "springfox", "sleuth"} <= {lib.name for lib in profile.libraries}
    reason = upgrade_reason("2.0.0", "4.1.0") if way else "framework artifact found → scope jdk-jakarta"
    profile.framework = FrameworkUse(
        patterns=[fw], evidence=[FrameworkEvidence(source="direct", artifact=fw, version="1.0.0", where="pom.xml")],
        scope="jdk-jakarta", reason=reason, way=way, fix_loop=True)
    return profile


def test_framework_runs_plan_the_same_recipes_with_and_without_the_libraries(tmp_path: Path, cfg) -> None:
    """Pinned: reduced and upgrade runs of a framework project that uses Hystrix, Sleuth and Springfox plan exactly
    what the same project without them plans."""
    for way in ("", "upgrade"):
        with_eol = build_plan(_framework_profile(tmp_path / f"eol{way}", cfg, eol=True, way=way), cfg)
        without = build_plan(_framework_profile(tmp_path / f"plain{way}", cfg, eol=False, way=way), cfg)
        assert with_eol.scope == "jdk-jakarta"
        ids = [r.id for st in with_eol.steps for r in st.recipes]
        assert ids == [r.id for st in without.steps for r in st.recipes], way
        assert not any(i.startswith("com.company.") or "springdoc" in i.lower() for i in ids), way


def test_sets_are_in_scope_config_and_catalog(cfg) -> None:
    for i in (AOP, SLEUTH, FOX2DOC, DOC3, SPRINGDOC):
        assert i in v2_recipe_scope(cfg) and i in v2_recipe_scope()
    sets = config_recipe_sets(cfg)
    assert sets["hystrix_aspectj"] == [AOP] and sets["sleuth_micrometer"] == [SLEUTH]
    assert sets["springfox_legacy"] == [FOX2DOC, DOC3] and sets["springfox_springdoc"] == [SPRINGDOC]
    # a Config() without the yml plans the same recipes
    rs, yml = RecipeSetConfig(), yaml.safe_load((REPO / "config/default.yml").read_text(encoding="utf-8"))
    for name in ("hystrix_aspectj", "sleuth_micrometer", "springfox_legacy", "springfox_springdoc"):
        assert getattr(rs, name) == yml["openrewrite"]["recipes"][name], name
    cat = default_catalog(cfg)
    for i in (AOP, SLEUTH, SPRINGDOC):
        e = cat.get(i)
        assert e is not None and e.file and (REPO / e.file).is_file() and e.artifact is None


def _docs(name: str) -> list[dict]:
    return [d for d in yaml.safe_load_all((REPO / "knowledge/recipes/base" / name).read_text(encoding="utf-8")) if d]


def test_springdoc_version_is_resolved_raised_and_annotation_modules_are_conditional() -> None:
    """One version for single modules and reactors: AddDependency resolves the newest release, and the starter the
    upstream recipe wrote is raised to it; nothing strips a version."""
    docs = {d["name"]: d for d in _docs("springdoc-starter.yml")}
    steps = docs["com.company.migrate.SpringdocStarter"]["recipeList"]
    assert steps[:4] == ["com.company.migrate.SpringdocWebfluxStarter", "com.company.migrate.SpringdocWebmvcStarter",
                         "com.company.migrate.SpringdocWebmvcStarterBesideWebflux",
                         "com.company.migrate.SpringdocWebmvcStarterBesideWebfluxOldName"]
    ups = [x["org.openrewrite.maven.UpgradeDependencyVersion"] for x in steps
           if isinstance(x, dict) and "org.openrewrite.maven.UpgradeDependencyVersion" in x]
    assert [(u["artifactId"], u["newVersion"]) for u in ups] == [
        ("springdoc-openapi-starter-webmvc-ui", "@sbmig.version:springdoc-webmvc@"),
        ("springdoc-openapi-starter-webflux-ui", "@sbmig.version:springdoc-webflux@")]
    assert "RemoveXmlTag" not in str(steps)
    for name in ("com.company.migrate.SpringdocStarterForAnnotations",
                 "com.company.migrate.SpringdocWebfluxStarterForAnnotations"):
        nested = docs[name]
        assert nested["preconditions"] == [{"org.openrewrite.maven.search.DoesNotIncludeDependency": {
            "groupId": "io.swagger.core.v3", "artifactId": "swagger-annotations*", "onlyDirect": True}}]
        using = [x["org.openrewrite.maven.AddDependency"]["onlyIfUsing"] for x in nested["recipeList"]]
        assert using == ["io.swagger.annotations..*", "io.swagger.v3.oas.annotations..*"]


def test_the_web_branches_read_the_resolved_model_on_both_sides() -> None:
    docs = {d["name"]: d for d in _docs("springdoc-starter.yml")}
    flux = docs["com.company.migrate.SpringdocWebfluxStarter"]["preconditions"]
    assert flux[0] == {"org.openrewrite.maven.search.DependencyInsight": {
        "groupIdPattern": "org.springframework.boot", "artifactIdPattern": "spring-boot-starter-webflux",
        "scope": "compile"}}
    assert [p["org.openrewrite.maven.search.DoesNotIncludeDependency"] for p in flux[1:]] == [
        {"groupId": "org.springframework.boot", "artifactId": a, "scope": "compile"}
        for a in ("spring-boot-starter-webmvc", "spring-boot-starter-web")]
    assert docs["com.company.migrate.SpringdocWebmvcStarter"]["preconditions"] == [
        {"org.openrewrite.maven.search.DoesNotIncludeDependency": {
            "groupId": "org.springframework.boot", "artifactId": "spring-boot-starter-webflux", "scope": "compile"}}]
    for name, servlet in (("com.company.migrate.SpringdocWebmvcStarterBesideWebflux", "spring-boot-starter-webmvc"),
                          ("com.company.migrate.SpringdocWebmvcStarterBesideWebfluxOldName", "spring-boot-starter-web")):
        assert [p["org.openrewrite.maven.search.DependencyInsight"]["artifactIdPattern"]
                for p in docs[name]["preconditions"]] == ["spring-boot-starter-webflux", servlet]
    assert "FindTags" not in str({k: v for k, v in docs.items() if k != "com.company.migrate.SpringdocStarter"})


def test_webflux_module_gets_the_webflux_starter_and_a_webmvc_one_is_changed() -> None:
    docs = {d["name"]: d for d in _docs("springdoc-starter.yml")}
    change = docs["com.company.migrate.SpringdocWebfluxStarter"]["recipeList"][0][
        "org.openrewrite.maven.ChangeDependencyGroupIdAndArtifactId"]
    assert (change["oldArtifactId"], change["newArtifactId"], change["newVersion"]) == (
        "springdoc-openapi-starter-webmvc-ui", "springdoc-openapi-starter-webflux-ui", "@sbmig.version:springdoc-webflux@")


def test_one_shared_logging_rule_follows_the_resolved_binding_or_a_declared_exclusion() -> None:
    docs = {d["name"]: d for d in _docs("starter-logging-exclusion.yml")}
    main = docs["com.company.migrate.StarterLoggingExclusion"]
    assert main["recipeList"] == ["com.company.migrate.StarterLoggingExclusionLog4j",
                                  "com.company.migrate.StarterLoggingExclusionDeclared"]
    assert docs["com.company.migrate.StarterLoggingExclusionLog4j"]["preconditions"] == [
        {"org.openrewrite.maven.search.DependencyInsight": {"groupIdPattern": "org.apache.logging.log4j",
                                                             "artifactIdPattern": "log4j-slf4j*-impl",
                                                             "scope": "runtime"}}]
    for name in ("com.company.migrate.StarterLoggingExclusionLog4j", "com.company.migrate.StarterLoggingExclusionDeclared"):
        parents = [x["org.openrewrite.xml.AddOrUpdateChildTag"]["parentXPath"] for x in docs[name]["recipeList"]]
        assert [p.split("'")[1] for p in parents] == ["spring-boot-starter-aspectj", "spring-boot-starter-zipkin",
                                                      "springdoc-openapi-starter-webmvc-ui",
                                                      "springdoc-openapi-starter-webflux-ui"], name
    for other in ("resilience4j-aspectj-starter.yml", "sleuth-to-micrometer-tracing.yml", "springdoc-starter.yml"):
        assert "spring-boot-starter-logging" not in str(_docs(other)), other


def test_no_composite_strips_a_version_or_lets_openrewrite_pick_one() -> None:
    """Every pom stays loadable for the next recipe run, and every version a composite writes is one sbmig resolved
    (a declared placeholder): no `latest.release`, no selector, no raw step on a <version>."""
    from sbmig.plan.catalog import PLACEHOLDER_RE
    for f in ("hystrix-to-resilience4j.yml", "resilience4j-aspectj-starter.yml", "sleuth-to-micrometer-tracing.yml",
              "springdoc-starter.yml", "starter-logging-exclusion.yml", "springfox-to-springdoc-code.yml"):
        text = (REPO / "knowledge/recipes/base" / f).read_text(encoding="utf-8")
        assert "RemoveXmlTag" not in text and "latest.release" not in text and ".x\"" not in text, f
        for m in re.finditer(r"<version>([^<]*)</version>", text):        # a version an edit writes is a placeholder
            assert PLACEHOLDER_RE.fullmatch(m.group(1)), (f, m.group(1))
        for d in _docs(f):
            for step in d.get("recipeList") or []:
                if not isinstance(step, dict):
                    continue
                (rid, opts), = step.items()
                for k in ("version", "newVersion"):
                    if opts and k in opts:
                        assert PLACEHOLDER_RE.fullmatch(str(opts[k])), (f, rid, opts[k])
                if rid == "org.openrewrite.maven.ChangeDependencyGroupIdAndArtifactId":
                    assert opts.get("overrideManagedVersion") is False, (f, opts)

def test_the_redundant_version_step_names_exactly_the_added_artifacts() -> None:
    """After the adding steps, RemoveRedundantDependencyVersions (onlyIfManagedVersionIs ANY) removes the exact target
    version where the parent chain manages the artifact; it names only the artifacts the composites add."""
    want = {"resilience4j-aspectj-starter.yml": {("org.springframework.boot", "spring-boot-starter-aspectj"),
                                                 ("org.springframework.cloud",
                                                  "spring-cloud-starter-circuitbreaker-resilience4j")},
            "sleuth-to-micrometer-tracing.yml": {("org.springframework.boot", "spring-boot-micrometer-tracing-brave"),
                                                 ("org.springframework.boot", "spring-boot-starter-zipkin")}}
    for f, pairs in want.items():
        steps = [x for d in _docs(f) for x in d.get("recipeList") or []]
        got = {(o["groupPattern"], o["artifactPattern"]) for x in steps if isinstance(x, dict)
               for rid, o in x.items() if rid == "org.openrewrite.maven.RemoveRedundantDependencyVersions"}
        opts = [o for x in steps if isinstance(x, dict) for rid, o in x.items()
                if rid == "org.openrewrite.maven.RemoveRedundantDependencyVersions"]
        assert got == pairs and all(o["onlyIfManagedVersionIs"] == "ANY" and "*" not in o["artifactPattern"]
                                    for o in opts), f


def test_no_composite_changes_dependency_management() -> None:
    """v2.1z-cs: a management entry is shared by poms a per-service run cannot see; the swaps act on declared
    dependencies only and no step removes a management entry (the completion step cleans stale ones at the end)."""
    for f in ("hystrix-to-resilience4j.yml", "resilience4j-aspectj-starter.yml", "sleuth-to-micrometer-tracing.yml",
              "springdoc-starter.yml", "springfox-ui-to-springdoc.yml", "springfox-to-springdoc-code.yml"):
        for d in _docs(f):
            for step in d.get("recipeList") or []:
                if not isinstance(step, dict):
                    continue
                (rid, opts), = step.items()
                assert rid not in ("org.openrewrite.maven.RemoveManagedDependency",
                                   "org.openrewrite.maven.ChangeManagedDependencyGroupIdAndArtifactId"), (f, rid)
                if rid == "org.openrewrite.maven.ChangeDependencyGroupIdAndArtifactId":
                    assert opts.get("changeManagedDependency") is False, (f, opts)


def test_the_second_ui_artifact_is_dropped_not_swapped_twice() -> None:
    docs = {d["name"]: d for d in _docs("springfox-ui-to-springdoc.yml")}
    for kind in ("Webflux", "Webmvc"):
        steps = docs[f"com.company.migrate.SpringfoxUiToSpringdoc{kind}"]["recipeList"]
        assert steps == [f"com.company.migrate.SpringfoxBootStarterTo{kind}",
                         f"com.company.migrate.SpringfoxUiToSpringdoc{kind}Duplicate",
                         f"com.company.migrate.SpringfoxSwaggerUiTo{kind}"]

def test_no_recipe_file_sets_a_project_property() -> None:
    """A property lives where other poms read it (a shared root under per-service runs): no composite of ours sets,
    adds, renames or removes one."""
    forbidden = ("org.openrewrite.maven.ChangePropertyValue", "org.openrewrite.maven.AddProperty",
                 "org.openrewrite.maven.RenamePropertyKey", "org.openrewrite.maven.RemoveProperty",
                 "org.openrewrite.maven.RemoveUnusedProperties", "org.openrewrite.maven.RemoveRedundantProperties")
    for f in sorted((REPO / "knowledge/recipes/base").glob("*.yml")):
        text = f.read_text(encoding="utf-8")
        assert not any(rid in text for rid in forbidden), f.name


def _entry(g: str, a: str) -> str:
    """The predicate of one declared entry: that groupId and artifactId, no classifier, the default jar type."""
    return f"[groupId='{g}'][artifactId='{a}'][not(classifier)][not(type) or type='jar']"


def test_the_swaps_that_carry_a_version_edit_the_one_entry_under_a_model_precondition() -> None:
    """ChangeDependencyGroupIdAndArtifactId sets a property-valued version through the property; the swaps that write a
    version edit the entry (version, groupId, artifactId) instead, only where the pom's own model declares the old
    artifact."""
    for f, olds in (("springfox-ui-to-springdoc.yml", ("springfox-boot-starter", "springfox-swagger-ui")),
                    ("hystrix-to-resilience4j.yml", ("spring-cloud-starter-netflix-hystrix",
                                                     "spring-cloud-starter-hystrix"))):
        docs = _docs(f)
        assert not any("org.openrewrite.maven.ChangeDependencyGroupIdAndArtifactId" in x
                       for d in docs for x in d.get("recipeList") or [] if isinstance(x, dict)), f
        swaps = [d for d in docs if d.get("preconditions") and any(
            "org.openrewrite.maven.search.DependencyInsight" in p and p[
                "org.openrewrite.maven.search.DependencyInsight"].get("onlyDirect") for p in d["preconditions"])
                 and any("org.openrewrite.xml.ChangeTagValue" in x for x in d["recipeList"])]
        got = {p["org.openrewrite.maven.search.DependencyInsight"]["artifactIdPattern"] for d in swaps
               for p in d["preconditions"]}
        assert set(olds) <= got, (f, got)
        for d in swaps:
            steps = d["recipeList"]
            ins = d["preconditions"][0]["org.openrewrite.maven.search.DependencyInsight"]
            old_g, old_a = ins["groupIdPattern"], ins["artifactIdPattern"]
            values = {o["elementName"].rsplit("/", 1)[1]: o["newValue"] for x in steps
                      for rid, o in x.items() if rid == "org.openrewrite.xml.ChangeTagValue"}
            new_g, new_a = values["groupId"], values["artifactId"]
            assert steps[0]["org.openrewrite.xml.AddOrUpdateChildTag"]["replaceExisting"] is True
            # per place (<dependencies>, then a profile): the version and the artifactId on the entry of the old
            # groupId AND artifactId with no classifier and the jar type, then the groupId on that entry found by its
            # new artifactId; never <dependencyManagement>
            want = []
            for base in ("/project/dependencies", "/project/profiles/profile/dependencies"):
                old = f"{base}/dependency{_entry(old_g, old_a)}"
                want += [old, f"{old}/artifactId", f"{base}/dependency{_entry(old_g, new_a)}/groupId"]
            paths = [o.get("elementName") or o.get("parentXPath") for x in steps for o in x.values()]
            assert paths == want, (d["name"], paths)


def test_the_duplicate_drop_removes_only_the_plain_ui_entry_in_the_selection() -> None:
    """Where the pom already declares the springdoc starter, the plain io.springfox:springfox-swagger-ui entry is
    removed (under <dependencies> and in a profile); an entry with a classifier, of another type or of another groupId
    stays, and the drop holds only in a pom whose own model declares the UI artifact."""
    docs = {d["name"]: d for d in _docs("springfox-ui-to-springdoc.yml")}
    for kind in ("webflux", "webmvc"):
        d = docs[f"com.company.migrate.SpringfoxUiToSpringdoc{kind.capitalize()}Duplicate"]
        pre = d["preconditions"]
        assert pre[0]["org.openrewrite.maven.search.DependencyInsight"] == {
            "groupIdPattern": "io.springfox", "artifactIdPattern": "springfox-swagger-ui", "scope": "compile",
            "onlyDirect": True}
        assert pre[1]["org.openrewrite.xml.search.FindTags"]["xPath"] == (
            f"/project/dependencies/dependency{_entry('org.springdoc', f'springdoc-openapi-starter-{kind}-ui')}")
        assert d["recipeList"] == [
            {"org.openrewrite.xml.RemoveXmlTag": {"xPath": f"{base}/dependency"
                                                           f"{_entry('io.springfox', 'springfox-swagger-ui')}"}}
            for base in ("/project/dependencies", "/project/profiles/profile/dependencies")]
    # the only raw removal in the file is that whole entry, never a <version>
    text = (REPO / "knowledge/recipes/base/springfox-ui-to-springdoc.yml").read_text(encoding="utf-8")
    assert text.count("org.openrewrite.xml.RemoveXmlTag") == 4 and "/version\"" not in text
