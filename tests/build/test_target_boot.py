"""The run's target Spring Boot version: the version the configured parent chain manages when it manages Boot, else
`target.spring_boot_version`; read from parent poms in a private local repository (the real chain reader), plus the
places that use it (recipe versions, the report's "after" value, the fix and review prompt targets, the Spring
Cloud train lookup), the two mismatches it reports, and the once-per-run answer. The plan's part:
tests/plan/test_target_boot_plan.py; the orchestrator's: tests/loop/test_target_boot_journal.py."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.build import parent_chain
from sbmig.build.cloud_bom import cloud_release_for
from sbmig.build.parent_chain import (
    load_parent_chain_facts as real_load,  # imported before the tests' stand-in
)
from sbmig.build.target_boot import begin_run, end_run, from_facts, target_boot
from sbmig.core.config import ArtifactSpec, Config

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'
BASE = "com.example.corp:base-parent:4.0.0"
BOOTJ = "com.example.corp:boot-jar:4.0.0"
COMPJ = "com.example.corp:comp-jar:4.0.0"
SENTENCE = f"target Spring Boot 4.2.0 from the parent chain {BASE}; target.spring_boot_version says 4.1.0"


def _dep(g: str, a: str, v: str, *, imp: bool = False) -> str:
    extra = "<type>pom</type><scope>import</scope>" if imp else ""
    return f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId><version>{v}</version>{extra}</dependency>"


def _pom(coord: str, *, parent: str = "", props: dict[str, str] | None = None, deps: list[str] | None = None) -> str:
    g, a, v = coord.split(":")
    par = ""
    if parent:
        pg, pa, pv = parent.split(":")
        par = f"<parent><groupId>{pg}</groupId><artifactId>{pa}</artifactId><version>{pv}</version></parent>"
    p = "".join(f"<{k}>{val}</{k}>" for k, val in (props or {}).items())
    return (f"<project {NS}><modelVersion>4.0.0</modelVersion>{par}<groupId>{g}</groupId><artifactId>{a}</artifactId>"
            f"<version>{v}</version><packaging>pom</packaging><properties>{p}</properties>"
            f"<dependencyManagement><dependencies>{''.join(deps or [])}</dependencies></dependencyManagement>"
            "</project>\n")


def _write(repo: Path, coord: str, text: str) -> None:
    g, a, v = coord.split(":")
    d = repo.joinpath(*g.split("."), a, v)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{a}-{v}.pom").write_text(text, encoding="utf-8")


def _boot_bom(repo: Path, boot: str, framework: str) -> None:
    """A Boot BOM stand-in: spring-boot and spring-core managed (no import BOMs)."""
    coord = f"org.springframework.boot:spring-boot-dependencies:{boot}"
    _write(repo, coord, _pom(coord, deps=[_dep("org.springframework.boot", "spring-boot", boot),
                                          _dep("org.springframework", "spring-core", framework)]))


def _corp(repo: Path, coord: str, boot: str | None, *, via_property: bool = False) -> None:
    """A company parent that imports the Boot BOM `boot` (literal, or through `${spring-boot.version}`)."""
    props = {"spring-boot.version": boot} if via_property and boot else {}
    deps = [_dep("org.springframework.boot", "spring-boot-dependencies",
                 "${spring-boot.version}" if via_property else boot, imp=True)] if boot else []
    _write(repo, coord, _pom(coord, props=props, deps=deps))


def _spec(coord: str) -> ArtifactSpec:
    g, a, v = coord.split(":")
    return ArtifactSpec(group_id=g, artifact_id=a, version=v)


@pytest.fixture()
def repo(tmp_path: Path, cfg: Config, monkeypatch) -> Path:
    """A private local repository with Boot BOM stand-ins 4.1.0 / 4.2.0 / 5.0.0; the real chain reader."""
    r = tmp_path / "m2"
    _boot_bom(r, "4.1.0", "7.0.8")
    _boot_bom(r, "4.2.0", "7.1.0")
    _boot_bom(r, "5.0.0", "8.0.0")
    cfg.build.local_repo = str(r)
    cfg.artifacts.parent = _spec(BASE)
    cfg.artifacts.boot_parent = None
    cfg.artifacts.comp_parent = None
    cfg.artifacts.parent_manages_spring_boot = "auto"
    parent_chain.clear_cache()
    monkeypatch.setattr(parent_chain, "load_parent_chain_facts", real_load)
    yield r
    parent_chain.clear_cache()


# ------------------------------------------------------------------------------------------------ the answer
def test_a_chain_managing_boot_answers_with_its_version(repo: Path, cfg: Config) -> None:
    _corp(repo, BASE, "4.2.0")
    assert cfg.target.spring_boot_version == "4.1.0"
    tb = target_boot(cfg)
    assert (tb.version, tb.source, tb.root, tb.setting, tb.line, tb.framework) == \
        ("4.2.0", "chain", BASE, "4.1.0", "4.2", "7.1.0")
    assert tb.differs and not tb.major_mismatch and tb.recipe_version == "4.2.0"
    assert tb.sentence() == SENTENCE and tb.disagreement == "" and tb.ignored_chain == ""


def test_a_chain_through_a_version_property(repo: Path, cfg: Config) -> None:
    _corp(repo, BASE, "4.2.0", via_property=True)
    assert target_boot(cfg).version == "4.2.0"


def test_a_chain_at_the_setting_version_does_not_differ(repo: Path, cfg: Config) -> None:
    _corp(repo, BASE, "4.1.0")
    tb = target_boot(cfg)
    assert tb.version == "4.1.0" and tb.source == "chain" and not tb.differs
    assert tb.framework_text("7.0.x") == "7.0.x"               # the prompts keep the setting's Framework text


def test_a_chain_without_boot_or_unreadable_gives_the_setting(repo: Path, cfg: Config) -> None:
    _corp(repo, BASE, None)
    assert (target_boot(cfg).version, target_boot(cfg).source) == ("4.1.0", "setting")
    cfg.artifacts.parent = _spec("com.example.corp:missing:1.0")     # nothing in the repository
    parent_chain.clear_cache()
    tb = target_boot(cfg)
    assert (tb.version, tb.source, tb.root) == ("4.1.0", "setting", "") and not tb.differs


def test_role_parents_that_disagree_let_the_boot_parent_count(repo: Path, cfg: Config) -> None:
    _corp(repo, BASE, "4.1.0")
    _corp(repo, BOOTJ, "4.2.0")
    _corp(repo, COMPJ, "4.1.0")
    cfg.artifacts.boot_parent, cfg.artifacts.comp_parent = _spec(BOOTJ), _spec(COMPJ)
    tb = target_boot(cfg)
    assert (tb.version, tb.root, tb.framework) == ("4.2.0", BOOTJ, "7.1.0")
    assert tb.disagreement == (f"the role parents manage different Spring Boot versions: artifacts.boot_parent {BOOTJ} "
                               f"manages 4.2.0, artifacts.parent {BASE} manages 4.1.0, artifacts.comp_parent {COMPJ} "
                               "manages 4.1.0; the artifacts.boot_parent version 4.2.0 counts")


def test_a_boot_parent_without_boot_falls_to_the_next_role_parent(repo: Path, cfg: Config) -> None:
    _corp(repo, BASE, "4.2.0")
    _corp(repo, BOOTJ, None)
    cfg.artifacts.boot_parent = _spec(BOOTJ)
    tb = target_boot(cfg)
    assert (tb.version, tb.root, tb.disagreement) == ("4.2.0", BASE, "")


def test_another_major_is_reported_and_the_recipes_keep_the_setting(repo: Path, cfg: Config) -> None:
    _corp(repo, BASE, "5.0.0")
    tb = target_boot(cfg)
    assert tb.version == "5.0.0" and tb.major_mismatch and tb.recipe_version == "4.1.0"
    assert tb.major_sentence() == (
        f"the parent chain manages Spring Boot 5.0.0 ({BASE}) while the recipes of this sbmig migrate to Spring Boot 4: "
        "the result mixes the two; raise the parent to Spring Boot 4 (or update sbmig) before the result is used")
    assert cloud_release_for(cfg, tb.recipe_version) == "2025.1.4"      # the lookup does not follow such a chain


def test_explicit_false_keeps_the_setting_and_names_the_chain(repo: Path, cfg: Config) -> None:
    _corp(repo, BASE, "4.2.0")
    cfg.artifacts.parent_manages_spring_boot = False
    tb = target_boot(cfg)
    assert (tb.version, tb.source, tb.ignored_chain, tb.ignored_root) == ("4.1.0", "setting", "4.2.0", BASE)
    assert not tb.differs and tb.ignored_sentence() == (
        f"artifacts.parent_manages_spring_boot is false while the parent chain {BASE} manages Spring Boot 4.2.0: the "
        "result mixes Spring Boot 4.2.0 from the parent with the Spring Boot 4.1.0 BOM sbmig imports; set it to auto "
        "(or true) or raise target.spring_boot_version to the parent's version")
    _corp(repo, BASE, "4.1.0")
    parent_chain.clear_cache()
    assert target_boot(cfg).ignored_chain == ""                # same version: nothing to say


def test_from_facts_never_raises_and_property_references_are_not_versions(cfg: Config) -> None:
    bad = SimpleNamespace(empty=False, reaches_boot_bom=True, managed_for=lambda *a, **k: 1 / 0)
    assert from_facts(cfg, bad).source == "setting"
    ref = parent_chain.ParentChainFacts(roots=[], managed={"org.springframework.boot:spring-boot": "${v}"},
                                        reaches_boot_bom=True, sources=["x"], poms=1)
    assert from_facts(cfg, ref).source == "setting"
    assert target_boot(None).version == ""


def test_the_answer_is_computed_once_per_run(cfg: Config, monkeypatch) -> None:
    calls: list[int] = []

    def counted(c):
        calls.append(1)
        return parent_chain.ParentChainFacts(sources=["unreadable"])
    monkeypatch.setattr(parent_chain, "load_parent_chain_facts", counted)
    target_boot(cfg)
    target_boot(cfg)
    assert len(calls) == 2                                     # outside a run: every call reads
    token = begin_run()
    try:
        for _ in range(5):
            target_boot(cfg)
    finally:
        end_run(token)
    assert len(calls) == 3                                     # inside a run: once
    token = begin_run()
    try:
        target_boot(cfg)
    finally:
        end_run(token)
    assert len(calls) == 4                                     # the next run asks again


# ------------------------------------------------------------------------------------------------ the uses
def test_recipe_versions_take_the_chain_version(repo: Path, cfg: Config) -> None:
    from sbmig.rewrite import recipe_versions
    _corp(repo, BASE, "4.2.0")
    ids = ["com.company.migrate.Resilience4jAspectjStarter", "com.company.migrate.SleuthToMicrometerTracing"]
    got = recipe_versions.resolve(ids, cfg, boot=target_boot(cfg))
    assert {k: v.value for k, v in got.values.items()} == {"boot-aspectj": "4.2.0", "boot-zipkin": "4.2.0",
                                                           "boot-tracing-brave": "4.2.0"}
    assert {v.value for v in recipe_versions.resolve(ids, cfg).values.values()} == {"4.1.0"}


def test_recipe_versions_keep_the_setting_for_another_major(repo: Path, cfg: Config) -> None:
    from sbmig.rewrite import recipe_versions
    _corp(repo, BASE, "5.0.0")
    got = recipe_versions.resolve(["com.company.migrate.Resilience4jAspectjStarter"], cfg, boot=target_boot(cfg))
    assert {v.value for v in got.values.values()} == {"4.1.0"}


def test_report_after_value_follows_the_chain_when_no_pom_holds_one(repo: Path, cfg: Config) -> None:
    from sbmig.report.handover import _versions
    _corp(repo, BASE, "4.2.0")
    prof = SimpleNamespace(java_version="1.8", spring_boot_version="2.7.18")
    assert _versions(prof, [], cfg)["spring_boot_after"] == "4.2.0"
    assert _versions(prof, [], cfg, reduced=True)["spring_boot_after"] is None     # framework run: unchanged


def test_prompt_targets_name_the_chain_versions(repo: Path, cfg: Config) -> None:
    from sbmig.fix.context import target_text
    from sbmig.review.inputs import project_lines
    _corp(repo, BASE, "4.2.0")
    assert target_text(cfg) == f"JDK {cfg.target.java_version}, Spring Boot 4.2.0"
    assert target_text(None) == f"JDK {cfg.target.java_version}, Spring Boot 4.1.0"
    assert project_lines(None, cfg, "shop")[1] == \
        f"- target: JDK {cfg.target.java_version}, Spring Boot 4.2.0, Spring Framework 7.1.0"


def test_prompt_framework_text_stays_the_setting_when_boot_agrees(repo: Path, cfg: Config) -> None:
    from sbmig.review.inputs import project_lines
    _corp(repo, BASE, "4.1.0")
    assert project_lines(None, cfg, "shop")[1] == \
        f"- target: JDK {cfg.target.java_version}, Spring Boot 4.1.0, Spring Framework {cfg.target.spring_framework_version}"


def test_spring_cloud_has_a_train_for_boot_42(cfg: Config) -> None:
    assert cloud_release_for(cfg, "4.2.0") == "2026.0.0"
    assert cloud_release_for(cfg, "4.1.0") == "2025.1.4"
    assert cloud_release_for(cfg) == "2025.1.4"                # no version passed: the setting
