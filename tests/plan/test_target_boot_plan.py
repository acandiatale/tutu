"""The plan of a run whose configured parent chain manages a Spring Boot version other than
`target.spring_boot_version` (parent poms in a private local repository, the real chain reader): the transform step's
title names what the recipes do; the recipe versions follow the chain on the recipes' major and keep the setting on
another major; the plan notes say the target, the major mismatch and the `false` mismatch; a chain at the setting's
version leaves the plan byte-identical."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from sbmig.analyze import analyze_path
from sbmig.build import parent_chain
from sbmig.build.parent_chain import (
    load_parent_chain_facts as real_load,  # imported before the tests' stand-in
)
from sbmig.core.config import ArtifactSpec, Config
from sbmig.plan import build_plan
from tests.analyze.helpers import dep, make_boot27, write

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'
BASE = "com.example.corp:base-parent:4.0.0"
SENTENCE = f"target Spring Boot 4.2.0 from the parent chain {BASE}; target.spring_boot_version says 4.1.0"
TITLE = ("OpenRewrite in one run: Java 21 + Hystrix → Resilience4j + Spring Boot 4.1 + Resilience4j AOP starter + "
         "starter logging exclusions")


def _write(repo: Path, coord: str, deps: str) -> None:
    g, a, v = coord.split(":")
    d = repo.joinpath(*g.split("."), a, v)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{a}-{v}.pom").write_text(
        f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>{g}</groupId><artifactId>{a}</artifactId>"
        f"<version>{v}</version><packaging>pom</packaging><dependencyManagement><dependencies>{deps}</dependencies>"
        "</dependencyManagement></project>\n", encoding="utf-8")


def _d(g: str, a: str, v: str, imp: bool = False) -> str:
    extra = "<type>pom</type><scope>import</scope>" if imp else ""
    return f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId><version>{v}</version>{extra}</dependency>"


@pytest.fixture()
def chain(tmp_path: Path, cfg: Config, monkeypatch):
    """`chain(<boot>)` writes base-parent importing a Boot BOM stand-in at that version; the real reader reads it."""
    repo = tmp_path / "m2"
    cfg.build.local_repo = str(repo)
    cfg.artifacts.parent = ArtifactSpec(group_id="com.example.corp", artifact_id="base-parent", version="4.0.0")
    cfg.artifacts.boot_parent = None
    cfg.artifacts.comp_parent = None
    cfg.artifacts.parent_manages_spring_boot = "auto"
    monkeypatch.setattr(parent_chain, "load_parent_chain_facts", real_load)

    def make(boot: str) -> None:
        bom = f"org.springframework.boot:spring-boot-dependencies:{boot}"
        _write(repo, bom, _d("org.springframework.boot", "spring-boot", boot) + _d("org.springframework",
                                                                                  "spring-core", "7.1.0"))
        _write(repo, BASE, _d("org.springframework.boot", "spring-boot-dependencies", boot, imp=True))
        parent_chain.clear_cache()
    yield make
    parent_chain.clear_cache()


def _hystrix_project(root: Path) -> Path:
    make_boot27(root)
    pom = root / "pom.xml"
    write(root, "pom.xml", pom.read_text(encoding="utf-8").replace(
        "</dependencies>", dep("org.springframework.cloud", "spring-cloud-starter-netflix-hystrix", "2.2.10.RELEASE")
        + "</dependencies>"))
    return root


def _transform(plan):
    return next(s for s in plan.steps if s.id == "transform.rewrite")


def test_chain_42_target_note_recipe_versions_and_the_recipe_title(tmp_path: Path, cfg: Config, chain) -> None:
    chain("4.2.0")
    plan = build_plan(analyze_path(_hystrix_project(tmp_path), cfg), cfg)
    tr = _transform(plan)
    assert tr.title == TITLE                                   # the title names what the recipes do
    assert tr.params["recipe_versions"]["boot-aspectj"]["value"] == "4.2.0"
    assert plan.notes.count(SENTENCE) == 1
    assert not any(n.startswith("the parent chain manages Spring Boot ") for n in plan.notes)


def test_chain_on_another_major_is_a_note_and_the_recipes_keep_the_setting(tmp_path: Path, cfg: Config,
                                                                           chain) -> None:
    chain("5.0.0")
    plan = build_plan(analyze_path(_hystrix_project(tmp_path), cfg), cfg)
    assert _transform(plan).params["recipe_versions"]["boot-aspectj"]["value"] == "4.1.0"
    assert _transform(plan).title == TITLE
    major = [n for n in plan.notes if n.startswith("the parent chain manages Spring Boot 5.0.0 ")]
    assert len(major) == 1 and "migrate to Spring Boot 4: the result mixes the two" in major[0]


def test_explicit_false_with_another_chain_version_is_a_note(tmp_path: Path, cfg: Config, chain) -> None:
    chain("4.2.0")
    cfg.artifacts.parent_manages_spring_boot = False
    plan = build_plan(analyze_path(make_boot27(tmp_path), cfg), cfg)
    assert [n for n in plan.notes if n.startswith("artifacts.parent_manages_spring_boot is false while")] == [
        f"artifacts.parent_manages_spring_boot is false while the parent chain {BASE} manages Spring Boot 4.2.0: the "
        "result mixes Spring Boot 4.2.0 from the parent with the Spring Boot 4.1.0 BOM sbmig imports; set it to auto "
        "(or true) or raise target.spring_boot_version to the parent's version"]
    assert SENTENCE not in plan.notes


def test_plan_with_the_chain_at_the_setting_is_unchanged(tmp_path: Path, cfg: Config, chain, monkeypatch) -> None:
    profile = analyze_path(_hystrix_project(tmp_path), cfg)
    monkeypatch.setattr(parent_chain, "load_parent_chain_facts",
                        lambda c: parent_chain.ParentChainFacts(sources=["tests: no parent chain facts"]))
    before = build_plan(profile, cfg)                          # no chain facts at all
    monkeypatch.setattr(parent_chain, "load_parent_chain_facts", real_load)
    chain("4.1.0")
    after = build_plan(profile, cfg)

    def strip(p):
        return json.loads(p.model_dump_json(exclude={"created_at"}))
    assert strip(after) == strip(before)
    assert _transform(after).title == TITLE
