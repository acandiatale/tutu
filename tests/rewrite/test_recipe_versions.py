"""v2.1z-cs: every version a composite of this repository writes is resolved by sbmig before the recipe run.
Placeholders are declared per catalog entry; `target-boot` = the target Spring Boot version, `repository-release` =
the newest STABLE release (the restructure's rule); an unresolved version leaves the set out with a fixed plan note,
and the runner substitutes the values when it writes the run's rewrite.yml."""
from __future__ import annotations

import pytest

from sbmig.core.models import CaseType, RecipeRef
from sbmig.core.workspace import Workspace
from sbmig.plan.planner import _Facts, transform_recipes
from sbmig.rewrite import OpenRewriteRunner, recipe_versions

SPRINGDOC = "com.company.migrate.SpringdocStarter"
FOX_CODE = "com.company.migrate.SpringFoxToSpringDocCode"
HYSTRIX = "com.company.migrate.HystrixToResilience4j"
AOP = "com.company.migrate.Resilience4jAspectjStarter"
SLEUTH = "com.company.migrate.SleuthToMicrometerTracing"
LOG = "com.company.migrate.StarterLoggingExclusion"


def _repo(monkeypatch, table: dict, error: str = ""):
    class Lookup:
        def __init__(self, cfg=None, **_kw):
            pass

        def versions(self, g, a):
            return list(table.get((g, a), []))

        def _lookup(self, g, a):
            # RepositoryLookup's wording: a miss is "maven-metadata.xml not found at …", no answer is anything else
            miss = f"maven-metadata.xml not found at https://repo.example.invalid/{g}/{a}"
            return (self.versions(g, a), "test", "" if table.get((g, a)) else (error or miss))

    monkeypatch.setattr("sbmig.build.repo_versions.RepositoryLookup", Lookup)


FULL = {("org.springdoc", "springdoc-openapi-starter-webmvc-ui"): ["3.0.3", "3.2.1", "4.0.0-RC1", "9.9.0-M1"],
        ("org.springdoc", "springdoc-openapi-starter-webflux-ui"): ["3.2.1", "3.3.0-SNAPSHOT"],
        ("org.springframework.cloud", "spring-cloud-starter-circuitbreaker-resilience4j"): ["5.0.3"]}


def test_target_boot_and_newest_stable_release(monkeypatch, cfg) -> None:
    _repo(monkeypatch, FULL)
    cfg.target.spring_boot_version = "4.1.0"
    res = recipe_versions.resolve([SPRINGDOC, AOP, SLEUTH, HYSTRIX], cfg)
    got = {k: (v.value, v.source) for k, v in res.values.items()}
    assert got == {"springdoc-webmvc": ("3.2.1", "repository-release"),           # never the RC or the milestone
                   "springdoc-webflux": ("3.2.1", "repository-release"),          # never the snapshot
                   "boot-aspectj": ("4.1.0", "target-boot"), "boot-zipkin": ("4.1.0", "target-boot"),
                   "boot-tracing-brave": ("4.1.0", "target-boot"),
                   "resilience4j-starter": ("5.0.3", "repository-release")}
    assert res.values["springdoc-webmvc"].describe() == (
        "@sbmig.version:springdoc-webmvc@ = 3.2.1 (repository-release: newest stable release in the repository of "
        "org.springdoc:springdoc-openapi-starter-webmvc-ui)")


def test_not_found_and_no_answer(monkeypatch, cfg) -> None:
    _repo(monkeypatch, {("org.springdoc", "springdoc-openapi-starter-webmvc-ui"): ["4.0.0-RC1"]})
    res = recipe_versions.resolve([SPRINGDOC], cfg)
    assert {v.placeholder: v.why for v in res.missing} == {"springdoc-webmvc": "not found in the repository",
                                                           "springdoc-webflux": "not found in the repository"}
    _repo(monkeypatch, {}, error="remote repositories unreadable: https://repo.example.invalid/ HTTP 503")
    res = recipe_versions.resolve([SPRINGDOC], cfg)
    assert {v.why for v in res.missing} == {"not found (the repository did not answer)"}


def test_substitute_replaces_every_token() -> None:
    res = recipe_versions.Resolution(values={"a": recipe_versions.ResolvedVersion("a", "g", "x", "target-boot", "1.2.3")})
    assert recipe_versions.substitute('version: "@sbmig.version:a@"', res) == 'version: "1.2.3"'
    assert recipe_versions.unresolved_tokens("x @sbmig.version:b@ y") == ["b"]


def test_unresolved_springdoc_leaves_both_springfox_sets_out(monkeypatch, cfg) -> None:
    _repo(monkeypatch, {k: v for k, v in FULL.items() if k[0] != "org.springdoc"})
    notes: list[str] = []
    ids = [r.id for r in transform_recipes(_Facts(CaseType.SPRING_LEGACY, {"springfox"}, {}), cfg, notes)]
    assert SPRINGDOC not in ids and FOX_CODE not in ids and LOG not in ids    # nothing half-converted by our sets
    assert "com.company.migrate.SpringfoxUiToSpringdoc" not in ids
    left = [n for n in notes if " left out: " in n]
    assert left == [
        "transform: recipe set springfox_ui left out: "
        "org.springdoc:springdoc-openapi-starter-webmvc-ui not found in the repository",
        "transform: recipe set springfox_ui left out: "
        "org.springdoc:springdoc-openapi-starter-webflux-ui not found in the repository",
        "transform: recipe set springfox_legacy / springfox_springdoc left out: "
        "org.springdoc:springdoc-openapi-starter-webmvc-ui not found in the repository",
        "transform: recipe set springfox_legacy / springfox_springdoc left out: "
        "org.springdoc:springdoc-openapi-starter-webflux-ui not found in the repository"]


def test_unresolved_resilience4j_leaves_both_hystrix_sets_out_and_others_stay(monkeypatch, cfg) -> None:
    _repo(monkeypatch, {k: v for k, v in FULL.items() if k[1] != "spring-cloud-starter-circuitbreaker-resilience4j"})
    notes: list[str] = []
    ids = [r.id for r in transform_recipes(_Facts(CaseType.SPRING_BOOT, {"hystrix", "sleuth"}, {}), cfg, notes)]
    assert HYSTRIX not in ids and AOP not in ids and SLEUTH in ids and LOG in ids
    assert ("transform: recipe set hystrix_resilience4j left out: "
            "org.springframework.cloud:spring-cloud-starter-circuitbreaker-resilience4j not found in the repository"
            in notes)
    assert any(n.startswith("transform: recipe set hystrix_aspectj left out with the org.springframework.cloud:"
                            "spring-cloud-starter-circuitbreaker-resilience4j set") for n in notes)
    assert any(n.startswith("transform: recipe versions: @sbmig.version:boot-zipkin@ = ") for n in notes)


def test_the_runner_writes_the_values_the_plan_holds(monkeypatch, cfg, tmp_path) -> None:
    _repo(monkeypatch, {})                       # the runner asks nothing: an empty repository changes nothing here
    root = tmp_path / "proj"
    root.mkdir()
    (root / "pom.xml").write_text("<project/>\n")
    ws = Workspace(root, tmp_path / "run", "t-run")
    runner = OpenRewriteRunner(ws, cfg)
    plan_values = {"springdoc-webmvc": {"value": "3.2.1", "source": "repository-release", "groupId": "org.springdoc",
                                        "artifactId": "springdoc-openapi-starter-webmvc-ui"},
                   "springdoc-webflux": {"value": "3.2.1", "source": "repository-release", "groupId": "org.springdoc",
                                         "artifactId": "springdoc-openapi-starter-webflux-ui"},
                   "boot-aspectj": {"value": cfg.target.spring_boot_version, "source": "target-boot",
                                    "groupId": "org.springframework.boot", "artifactId": "spring-boot-starter-aspectj"}}
    runner._recipe_versions = recipe_versions.from_params(plan_values)
    _path, text = runner.compose([RecipeRef(id=SPRINGDOC), RecipeRef(id=AOP)])
    assert "@sbmig.version:" not in text and '"3.2.1"' in text and f'"{cfg.target.spring_boot_version}"' in text
    assert any(v.startswith("@sbmig.version:springdoc-webmvc@ = 3.2.1") for v in runner.last_versions)


def test_the_runner_never_hands_a_recipe_without_plan_values_to_the_plugin(monkeypatch, cfg, tmp_path) -> None:
    _repo(monkeypatch, FULL)                     # a repository that would answer: the runner still asks nothing
    root = tmp_path / "proj"
    root.mkdir()
    ws = Workspace(root, tmp_path / "run", "t-run")
    runner = OpenRewriteRunner(ws, cfg)
    runner._recipe_versions = recipe_versions.from_params(
        {"boot-aspectj": {"value": "4.1.0", "source": "target-boot", "groupId": "org.springframework.boot",
                          "artifactId": "spring-boot-starter-aspectj"}})
    keep, left = runner._resolvable([RecipeRef(id=SPRINGDOC), RecipeRef(id=AOP)])
    assert [r.id for r in keep] == [AOP]
    assert left and left[0].startswith(f"{SPRINGDOC}: org.springdoc:springdoc-openapi-starter-webmvc-ui "
                                       "(placeholder springdoc-webmvc) has no version in the plan")


def _plan(profile_root, cfg, *, libs_deps):
    from sbmig.analyze import analyze_path
    from sbmig.plan import build_plan
    from tests.analyze.helpers import dep, make_boot27, write
    make_boot27(profile_root)
    pom = profile_root / "pom.xml"
    write(profile_root, "pom.xml", pom.read_text(encoding="utf-8").replace(
        "</dependencies>", "".join(dep(*d) for d in libs_deps) + "</dependencies>"))
    return build_plan(analyze_path(profile_root, cfg), cfg)


SPRINGFOX = ("io.springfox", "springfox-boot-starter", "3.0.0")


def test_a_failed_lookup_is_not_remembered_by_the_next_plan(monkeypatch, cfg, tmp_path) -> None:
    """Two projects planned in one process (a fleet, the in-process web server): the repository is down for the
    first and up for the second; the second plans the Springfox sets."""
    _repo(monkeypatch, {}, error="remote repositories unreadable: https://repo.example.invalid/ timed out")
    first = _plan(tmp_path / "p1", cfg, libs_deps=[SPRINGFOX])
    step = next(s for s in first.steps if s.id == "transform.rewrite")
    assert SPRINGDOC not in [r.id for r in step.recipes] and "recipe_versions" not in step.params
    assert any(n.endswith("springdoc-openapi-starter-webmvc-ui not found (the repository did not answer)")
               for n in first.notes)
    _repo(monkeypatch, FULL)
    second = _plan(tmp_path / "p2", cfg, libs_deps=[SPRINGFOX])
    step = next(s for s in second.steps if s.id == "transform.rewrite")
    assert SPRINGDOC in [r.id for r in step.recipes]
    assert step.params["recipe_versions"]["springdoc-webmvc"]["value"] == "3.2.1"


def test_the_values_survive_plan_json(monkeypatch, cfg, tmp_path) -> None:
    from sbmig.core.models import MigrationPlan
    _repo(monkeypatch, FULL)
    plan = _plan(tmp_path / "p", cfg, libs_deps=[SPRINGFOX])
    again = MigrationPlan.model_validate_json(plan.model_dump_json())     # written by one process, read by another
    step = next(s for s in again.steps if s.id == "transform.rewrite")
    res = recipe_versions.from_params(step.params["recipe_versions"])
    assert {k: v.value for k, v in res.values.items()} == {"springdoc-webmvc": "3.2.1", "springdoc-webflux": "3.2.1"}


def test_left_out_sets_have_only_the_left_out_note(monkeypatch, cfg, tmp_path) -> None:
    _repo(monkeypatch, {})
    plan = _plan(tmp_path / "p", cfg, libs_deps=[SPRINGFOX])
    assert not any("springfox detected → " in n for n in plan.notes)
    assert not any("finishing sets planned" in n for n in plan.notes)
    assert any(" left out: org.springdoc:springdoc-openapi-starter-webmvc-ui not found in the repository" in n
               for n in plan.notes)


def test_msa_steps_carry_the_values_of_their_sets(monkeypatch, cfg, tmp_path) -> None:
    from sbmig.analyze import analyze_path
    from sbmig.plan import build_plan
    from tests.analyze.helpers import dep, make_boot27, write
    _repo(monkeypatch, FULL)
    make_boot27(tmp_path / "orders")
    pom = tmp_path / "orders" / "pom.xml"
    write(tmp_path / "orders", "pom.xml", pom.read_text(encoding="utf-8").replace(
        "</dependencies>", dep(*SPRINGFOX) + "</dependencies>"))
    make_boot27(tmp_path / "shop", module="shop", artifact="shop")
    plan = build_plan(analyze_path(tmp_path, cfg), cfg)
    steps = [s for s in plan.steps if s.id.startswith("transform.rewrite")]
    with_fox = [s for s in steps if SPRINGDOC in [r.id for r in s.recipes]]
    assert with_fox and all(s.params["recipe_versions"]["springdoc-webmvc"]["value"] == "3.2.1" for s in with_fox)
    assert all("recipe_versions" not in s.params for s in steps if s not in with_fox)

