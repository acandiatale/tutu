"""The Spring Cloud pass follows the project's own `<parent>` links: a version that read a removed property keeps the
value in effect in ITS pom; every place a version can sit (plugin dependencies, profile management and build) is
covered; a definition left in a profile is named only for the poms that inherit the pom holding it. Real chain facts:
made-up company parents in a private local repository, read by the real reader; the real analyzer and planner."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.analyze import analyze_path
from sbmig.build import parent_chain
from sbmig.build.parent_chain import load_parent_chain_facts as real_load    # imported before the tests' stand-in
from sbmig.core.config import ArtifactSpec, Config
from sbmig.core.workspace import Workspace
from sbmig.plan import build_plan
from sbmig.restructure import PomEditor, Restructurer

HEAD = '<?xml version="1.0" encoding="UTF-8"?>\n<project xmlns="http://maven.apache.org/POM/4.0.0">\n<modelVersion>4.0.0</modelVersion>\n'
SP = ("<parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>"
      "<version>4.0.10</version><relativePath/></parent>")


def _dep(g: str, a: str, v: str | None = None, extra: str = "") -> str:
    return (f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId>"
            + (f"<version>{v}</version>" if v else "") + extra + "</dependency>")


def _imp(g: str, a: str, v: str) -> str:
    return _dep(g, a, v, "<type>pom</type><scope>import</scope>")


def _put(repo: Path, a: str, body: str) -> None:
    d = repo / "com/example/corp" / a / "1.0"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{a}-1.0.pom").write_text(HEAD + f"<groupId>com.example.corp</groupId><artifactId>{a}</artifactId>"
                                    f"<version>1.0</version><packaging>pom</packaging>{body}</project>\n")


@pytest.fixture()
def corp(tmp_path: Path, cfg: Config, monkeypatch):
    """base imports the Boot BOM 4.2.0 and the Cloud BOM through `${spring-cloud.version}` (2026.0.0); boot and comp
    inherit base. `corp(same=True)` makes every role parent the base itself."""
    repo = tmp_path / "m2"
    boot = repo / "org/springframework/boot/spring-boot-dependencies/4.2.0"
    boot.mkdir(parents=True)
    (boot / "spring-boot-dependencies-4.2.0.pom").write_text(
        HEAD + "<groupId>org.springframework.boot</groupId><artifactId>spring-boot-dependencies</artifactId>"
        "<version>4.2.0</version><packaging>pom</packaging><dependencyManagement><dependencies>"
        + _dep("org.springframework.boot", "spring-boot", "4.2.0") + "</dependencies></dependencyManagement></project>\n")
    _put(repo, "bom-base", "<properties><spring-cloud.version>2026.0.0</spring-cloud.version></properties>"
         "<dependencyManagement><dependencies>" + _imp("org.springframework.boot", "spring-boot-dependencies", "4.2.0")
         + _imp("org.springframework.cloud", "spring-cloud-dependencies", "${spring-cloud.version}")
         + "</dependencies></dependencyManagement>")
    for role in ("boot", "comp"):
        _put(repo, f"bom-{role}", "")
        text = (repo / f"com/example/corp/bom-{role}/1.0/bom-{role}-1.0.pom").read_text()
        (repo / f"com/example/corp/bom-{role}/1.0/bom-{role}-1.0.pom").write_text(text.replace(
            "<groupId>com.example.corp</groupId>", "<parent><groupId>com.example.corp</groupId><artifactId>bom-base"
            "</artifactId><version>1.0</version></parent><groupId>com.example.corp</groupId>", 1))
    monkeypatch.setattr(parent_chain, "load_parent_chain_facts", real_load)
    parent_chain.clear_cache()

    def make(same: bool = False) -> Config:
        L = cfg.layout
        L.module_dir, L.boot_module, L.comp_module, L.front_module = "", "{name}-boot", "{name}-back", "{name}-front"
        L.boot_as_is, L.comp_artifact_suffix = "in-place", "-back"
        cfg.build.local_repo, cfg.build.offline = str(repo), True
        cfg.artifacts.parent_manages_spring_boot = "auto"
        spec = lambda a: ArtifactSpec(group_id="com.example.corp", artifact_id=a, version="1.0")   # noqa: E731
        cfg.artifacts.parent = spec("bom-base")
        cfg.artifacts.boot_parent = spec("bom-base" if same else "bom-boot")
        cfg.artifacts.comp_parent = spec("bom-base" if same else "bom-comp")
        return cfg
    yield make
    parent_chain.clear_cache()


def _run(tmp_path: Path, cfg: Config, files: dict[str, str], name: str):
    src = tmp_path / "src" / name
    for rel, text in files.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(text)
    ws = Workspace.from_input(src, tmp_path / "out", run_id=name)
    ws.git_init()
    prof = analyze_path(ws.root, cfg)
    follow, notes = [], []
    for s in [s for s in build_plan(prof, cfg).steps if s.id.startswith("restructure.") and s.id != "restructure.review"]:
        params = {"asis_effective": lambda: None, "effective_pom": lambda: None, **dict(s.params)}
        res = Restructurer().apply(ws, prof, cfg, mode=s.params.get("mode") or "layout", params=params)
        assert res.ok, res.error
        follow += res.manual_followups
        notes += res.notes
    return ws, follow, notes


def _versions(ws, pom: str) -> dict[str, str]:
    ed = PomEditor(ws.root / pom)
    out = {}
    for base in [ed.root, *ed.children(ed.child(ed.root, "profiles"), "profile")]:
        els = ed.children(ed.child(base, "dependencies"), "dependency")
        els += ed.children(ed.child(ed.child(base, "dependencyManagement"), "dependencies"), "dependency")
        for plugin in ed.children(ed.child(ed.child(base, "build"), "plugins"), "plugin"):
            els += [plugin, *ed.children(ed.child(plugin, "dependencies"), "dependency")]
        for e in els:
            out[ed.text_of(e, "artifactId")] = ed.text_of(e, "version")
    return out


def _legacy(props: str, extra_deps: str = "", dm_extra: str = "", build: str = "", profiles: str = "") -> dict[str, str]:
    pom = (HEAD + "<groupId>com.acme</groupId><artifactId>shop</artifactId><version>1.0.0</version>"
           f"<properties>{props}</properties><dependencyManagement><dependencies>"
           + _imp("org.springframework.cloud", "spring-cloud-dependencies", "${spring-cloud.version}") + dm_extra
           + "</dependencies></dependencyManagement><dependencies>" + _dep("org.springframework", "spring-context", "6.1.14")
           + _dep("org.springframework.cloud", "spring-cloud-starter-config") + extra_deps + "</dependencies>"
           + build + profiles + "</project>\n")
    return {"pom.xml": pom, "src/main/java/com/acme/shop/Main.java": "package com.acme.shop;\npublic class Main {}\n"}


def test_each_reference_keeps_the_value_of_its_own_pom(tmp_path: Path, corp) -> None:
    """Root 2025.1.5, service svc-b 2025.1.3 with a non-Cloud dependency on it: svc-b's dependency gets 2025.1.3."""
    cfg = corp()
    out = {"pom.xml": HEAD + "<groupId>com.acme</groupId><artifactId>shop</artifactId><version>1.0.0</version>"
           "<packaging>pom</packaging><properties><spring-cloud.version>2025.1.5</spring-cloud.version></properties>"
           "<modules><module>svc-a</module><module>svc-b</module></modules></project>\n"}
    for svc, ref, props, extra in (("svc-a", "2025.1.5", "", ""),
                                   ("svc-b", "${spring-cloud.version}",
                                    "<spring-cloud.version>2025.1.3</spring-cloud.version>",
                                    _dep("com.acme.lib", "acme-util", "${spring-cloud.version}"))):
        out[f"{svc}/pom.xml"] = (HEAD + SP + f"<groupId>com.acme</groupId><artifactId>{svc}</artifactId>"
                                 f"<version>1.0.0</version><properties>{props}</properties><dependencyManagement>"
                                 "<dependencies>" + _imp("org.springframework.cloud", "spring-cloud-dependencies", ref)
                                 + "</dependencies></dependencyManagement><dependencies>" + extra
                                 + _dep("org.springframework.boot", "spring-boot-starter-web")
                                 + _dep("org.springframework.cloud", "spring-cloud-starter-config") + "</dependencies>"
                                 "<build><plugins><plugin><groupId>org.springframework.boot</groupId><artifactId>"
                                 "spring-boot-maven-plugin</artifactId></plugin></plugins></build></project>\n")
        pkg = "com/acme/" + svc.replace("-", "")
        out[f"{svc}/src/main/java/{pkg}/App.java"] = (
            f"package {pkg.replace('/', '.')};\nimport org.springframework.boot.autoconfigure.SpringBootApplication;\n"
            "@SpringBootApplication\npublic class App { public static void main(String[] a) {} }\n")
    ws, _f, notes = _run(tmp_path, cfg, out, "msa-differ")
    assert _versions(ws, "svc-b/pom.xml")["acme-util"] == "2025.1.3"
    assert any(n.startswith("com.acme.lib:acme-util in svc-b/pom.xml: version ${spring-cloud.version} written as "
                            "2025.1.3") for n in notes)


def test_every_place_a_version_can_sit_is_covered(tmp_path: Path, corp) -> None:
    cfg = corp()
    build = ("<build><plugins><plugin><groupId>com.acme</groupId><artifactId>acme-maven-plugin</artifactId>"
             "<version>${spring-cloud.version}</version><dependencies>"
             + _dep("com.acme.lib", "acme-plugin-dep", "${spring-cloud.version}") + "</dependencies></plugin></plugins>"
             "</build>")
    profiles = ("<profiles><profile><id>extra</id><dependencyManagement><dependencies>"
                + _dep("com.acme.lib", "acme-prof-managed", "${spring-cloud.version}")
                + "</dependencies></dependencyManagement><build><plugins><plugin><groupId>com.acme</groupId>"
                "<artifactId>acme-prof-plugin</artifactId><version>${spring-cloud.version}</version><dependencies>"
                + _dep("com.acme.lib", "acme-prof-plugin-dep", "${spring-cloud.version}")
                + "</dependencies></plugin></plugins></build></profile></profiles>")
    files = _legacy("<spring-cloud.version>2025.1.5</spring-cloud.version>",
                    extra_deps=_dep("com.acme.lib", "acme-util", "${spring-cloud.version}"),
                    dm_extra=_dep("com.acme.lib", "acme-managed", "${spring-cloud.version}"), build=build,
                    profiles=profiles)
    ws, _f, notes = _run(tmp_path, cfg, files, "everywhere")
    every = {}
    for p in ws.root.rglob("pom.xml"):
        if ".git" not in p.parts:
            every.update({k: v for k, v in _versions(ws, p.relative_to(ws.root).as_posix()).items()
                          if k and k.startswith("acme-")})
    assert every and set(every.values()) == {"2025.1.5"}, every
    assert not any("${spring-cloud.version}" in (p.read_text() if p.name == "pom.xml" else "")
                   for p in ws.root.rglob("pom.xml") if ".git" not in p.parts)


def test_a_reference_the_walk_does_not_know_is_named(tmp_path: Path, corp) -> None:
    cfg = corp()
    build = ("<build><plugins><plugin><groupId>com.acme</groupId><artifactId>acme-maven-plugin</artifactId>"
             "<configuration><train>${spring-cloud.version}</train></configuration></plugin></plugins></build>")
    ws, _f, notes = _run(tmp_path, cfg, _legacy("<spring-cloud.version>2025.1.5</spring-cloud.version>", build=build),
                         "unknown-ref")
    assert any("still references ${spring-cloud.version} in 1 place(s)" in n for n in notes)


def test_a_profile_definition_is_named_only_for_poms_that_inherit_it(tmp_path: Path, corp) -> None:
    """Every role parent is the base and the modules' `<parent>` is the base, not the root: the root's profile
    cannot override the modules' train, so their claims stand and one line names the root's own train."""
    cfg = corp(same=True)
    files = _legacy("<spring-cloud.version>2025.1.5</spring-cloud.version>",
                    profiles="<profiles><profile><id>old</id><properties><spring-cloud.version>2025.1.3"
                             "</spring-cloud.version></properties></profile></profiles>")
    ws, follow, _n = _run(tmp_path, cfg, files, "profile-same")
    claims = [f for f in follow if f.endswith("manages Spring Cloud")]
    assert {f.split(" removed from ")[1].split(":")[0] for f in claims} == {"shop-back/pom.xml", "shop-boot/pom.xml"}
    assert not any("can still be overridden" in f for f in follow)
    assert [f for f in follow if f.startswith("the Spring Cloud train of the parent ")] == [
        "the Spring Cloud train of the parent com.example.corp:bom-base:1.0 can be overridden by pom.xml: "
        "spring-cloud.version (profile old): the migration does not edit profiles; remove that definition"]
