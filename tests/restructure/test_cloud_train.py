"""A Spring Cloud BOM import that a project pom holds (as-is, or written by the recipes) is judged against the run's
Spring Boot: removed when the pom's parent chain manages Spring Cloud, `${property}` when the chain defines the
version property, else raised to the table's train when it is on another train line (never lowered within one line);
no train for the run's Boot: left, with a hand-over line. Offline: the chain loader is monkeypatched."""
from __future__ import annotations

from pathlib import Path

from sbmig.build import parent_chain
from sbmig.core.config import Config
from sbmig.core.models import LibraryUsage
from sbmig.restructure import PomEditor, Restructurer

from .helpers import HEAD, CaseType, dep, java, make_ws, profile
from .test_v21t_bom_imports import BACK, BASE, CLOUD_KEY, _chain, _events, _imports, ccfg  # noqa: F401

BOOT = "org.springframework.boot:spring-boot"


def _files(version: str, *, prop: bool = True, other_use: bool = False) -> dict[str, str]:
    """A Spring project whose root pom imports the Cloud BOM `version` (through `${spring-cloud.version}` or as a
    literal); `other_use`: a non-Cloud dependency uses the same property too."""
    ref = "${spring-cloud.version}" if prop else version
    props = f"    <properties>\n        <spring-cloud.version>{version}</spring-cloud.version>\n    </properties>\n" \
        if prop else ""
    imp = ("    <dependencyManagement>\n        <dependencies>\n"
           + dep("org.springframework.cloud", "spring-cloud-dependencies", ref,
                 extra="            <type>pom</type>\n            <scope>import</scope>\n")
           + "        </dependencies>\n    </dependencyManagement>\n")
    deps = dep("org.springframework", "spring-context", "6.1.14") + dep("org.springframework.cloud",
                                                                        "spring-cloud-starter-config")
    if other_use:
        deps += dep("com.acme.lib", "acme-util", "${spring-cloud.version}")
    pom = (HEAD + "    <groupId>com.acme</groupId>\n    <artifactId>shop</artifactId>\n    <version>1.0.0</version>\n"
           + props + imp + "    <dependencies>\n" + deps + "    </dependencies>\n</project>\n")
    return {"pom.xml": pom, "src/main/java/com/acme/shop/Main.java": java("com.acme.shop", "Main")}


def _go(tmp_path: Path, cfg: Config, monkeypatch, chain, files: dict[str, str], name: str):
    monkeypatch.setattr(parent_chain, "load_parent_chain_facts", lambda c: chain)
    ws = make_ws(tmp_path, files, name)
    prof = profile(ws, CaseType.SPRING_LEGACY, artifact_id="shop", version="1.0.0", base_package="com.acme.shop")
    prof.libraries = [LibraryUsage(name="spring-cloud")]
    res = Restructurer().apply(ws, prof, cfg, mode="layout")
    assert res.ok, res.error
    return ws, res


def _cloud_version(ws, pom: str = BACK) -> str | None:
    ed = PomEditor(ws.root / pom)
    raw = _imports(ws, pom).get(CLOUD_KEY)
    return ed.resolve(raw) if raw else None


def test_a_chain_that_manages_spring_cloud_removes_the_held_import(tmp_path: Path, ccfg: Config,
                                                                   monkeypatch) -> None:
    chain = _chain({}, reaches=True, managed={BOOT: "4.2.0", "org.springframework.cloud:spring-cloud-commons": "5.1.0"})
    ws, res = _go(tmp_path, ccfg, monkeypatch, chain, _files("2025.1.5"), "ct-removed")
    assert CLOUD_KEY not in _imports(ws, BACK)
    assert "spring-cloud.version" not in PomEditor(ws.root / BACK).properties()
    lines = [f for f in res.manual_followups if f.startswith("Spring Cloud BOM import ")]
    assert lines and lines[0].startswith(f"Spring Cloud BOM import {CLOUD_KEY}:2025.1.5 removed from {BACK}: the "
                                         "parent ") and "manages Spring Cloud" in lines[0]
    assert any(e.get("action") == "removed" for e in _events(ws, "bom_imports"))


def test_a_chain_property_replaces_the_held_version(tmp_path: Path, ccfg: Config, monkeypatch) -> None:
    chain = _chain({"spring-cloud.version": "2026.0.0"}, reaches=True, managed={BOOT: "4.2.0"})
    ws, res = _go(tmp_path, ccfg, monkeypatch, chain, _files("2025.1.5", prop=False), "ct-prop")
    assert _imports(ws, BACK)[CLOUD_KEY] == "${spring-cloud.version}"
    assert f"{BACK}: {CLOUD_KEY} ${{spring-cloud.version}} (property of {BASE})" in res.bom_imports


def test_a_held_property_the_chain_shadows_is_left_to_the_chain(tmp_path: Path, ccfg: Config, monkeypatch) -> None:
    chain = _chain({"spring-cloud.version": "2026.0.0"}, reaches=True, managed={BOOT: "4.2.0"})
    ws, _res = _go(tmp_path, ccfg, monkeypatch, chain, _files("2025.1.5"), "ct-shadow")
    assert _imports(ws, BACK)[CLOUD_KEY] == "${spring-cloud.version}"
    assert "spring-cloud.version" not in PomEditor(ws.root / BACK).properties()     # the chain's value counts


def test_the_table_raises_a_train_of_another_line_through_its_property(tmp_path: Path, ccfg: Config,
                                                                       monkeypatch) -> None:
    chain = _chain({}, reaches=True, managed={BOOT: "4.2.0"})
    ws, res = _go(tmp_path, ccfg, monkeypatch, chain, _files("2025.1.5"), "ct-raise")
    assert _imports(ws, BACK)[CLOUD_KEY] == "${spring-cloud.version}"
    assert PomEditor(ws.root / BACK).get_property("spring-cloud.version") == "2026.0.0"
    assert f"{BACK}: {CLOUD_KEY} 2026.0.0 (raised from 2025.1.5: the Spring Boot 4.2.0 train)" in res.bom_imports
    assert any(e.get("action") == "raised" and e.get("before") == "2025.1.5" for e in _events(ws, "bom_imports"))


def test_the_table_writes_a_literal(tmp_path: Path, ccfg: Config, monkeypatch) -> None:
    chain = _chain({}, reaches=True, managed={BOOT: "4.2.0"})
    ws, _res = _go(tmp_path, ccfg, monkeypatch, chain, _files("2025.1.5", prop=False), "ct-literal")
    assert _imports(ws, BACK)[CLOUD_KEY] == "2026.0.0"


def test_a_property_another_coordinate_uses_is_left(tmp_path: Path, ccfg: Config, monkeypatch) -> None:
    chain = _chain({}, reaches=True, managed={BOOT: "4.2.0"})
    ws, res = _go(tmp_path, ccfg, monkeypatch, chain, _files("2025.1.5", other_use=True), "ct-shared")
    assert _imports(ws, BACK)[CLOUD_KEY] == "2026.0.0"
    assert PomEditor(ws.root / BACK).get_property("spring-cloud.version") == "2025.1.5"
    assert any("property spring-cloud.version left as it is" in n for n in res.notes)


def test_the_same_train_line_is_never_lowered(tmp_path: Path, ccfg: Config, monkeypatch) -> None:
    ws, res = _go(tmp_path, ccfg, monkeypatch, _chain({}, reaches=True, managed={BOOT: "4.1.0"}),
                  _files("2025.1.5"), "ct-same")
    assert _cloud_version(ws) == "2025.1.5" and not any(CLOUD_KEY in b for b in res.bom_imports)


def test_no_train_for_the_run_boot_leaves_the_import_with_a_line(tmp_path: Path, ccfg: Config,
                                                                  monkeypatch) -> None:
    chain = _chain({}, reaches=True, managed={BOOT: "4.3.0"})
    ws, res = _go(tmp_path, ccfg, monkeypatch, chain, _files("2025.1.5"), "ct-norow")
    assert _cloud_version(ws) == "2025.1.5"
    assert (f"the Spring Cloud train 2025.1.5 in {BACK} was not made for Spring Boot 4.3.0, and "
            "knowledge/config/spring_cloud_bom.yml knows no released train for it: check the Spring Cloud "
            "compatibility before the first start") in res.manual_followups


def test_a_chain_on_another_major_keeps_the_setting_train(tmp_path: Path, ccfg: Config, monkeypatch) -> None:
    chain = _chain({}, reaches=True, managed={BOOT: "5.0.0"})
    ws, _res = _go(tmp_path, ccfg, monkeypatch, chain, _files("2025.1.5"), "ct-major")
    assert _cloud_version(ws) == "2025.1.5"                   # the 4.1 train line: unchanged


def test_a_chain_that_only_imports_the_cloud_bom_counts_as_managing(tmp_path: Path, ccfg: Config,
                                                                    monkeypatch) -> None:
    """`spring-cloud-dependencies` only imports other BOMs: read one level deep it manages nothing itself, so the
    chain's import of it is what says that the parent manages Spring Cloud."""
    chain = _chain({}, reaches=True, managed={BOOT: "4.2.0"})
    chain.root_managed = {r: {BOOT: "4.2.0"} for r in chain.roots}
    chain.root_imports = {r: ["org.springframework.boot:spring-boot-dependencies:4.2.0",
                              "org.springframework.cloud:spring-cloud-dependencies:2026.0.0"] for r in chain.roots}
    ws, res = _go(tmp_path, ccfg, monkeypatch, chain, _files("2025.1.5"), "ct-imports")
    assert CLOUD_KEY not in _imports(ws, BACK)
    assert any(f.startswith("Spring Cloud BOM import ") and "manages Spring Cloud" in f for f in res.manual_followups)


# ------------------------------------------------------------------------- the parent decides through a property
def _parent_chain_with_property(import_cloud: bool):
    """A company chain that defines `spring-cloud.version=2026.0.0` and (optionally) imports the Cloud BOM through it."""
    chain = _chain({"spring-cloud.version": "2026.0.0"}, reaches=True, managed={BOOT: "4.2.0"})
    chain.root_managed = {r: {BOOT: "4.2.0"} for r in chain.roots}
    imports = ["org.springframework.boot:spring-boot-dependencies:4.2.0"]
    if import_cloud:
        imports.append("org.springframework.cloud:spring-cloud-dependencies:2026.0.0")
    chain.root_imports = {r: list(imports) for r in chain.roots}
    chain.root_import_refs = {r: ({"org.springframework.cloud:spring-cloud-dependencies": ["spring-cloud.version"]}
                                  if import_cloud else {}) for r in chain.roots}
    return chain


def _with(files: dict[str, str], *, props: str = "", profile: str = "") -> dict[str, str]:
    pom = files["pom.xml"]
    if props:
        pom = pom.replace("    </properties>\n", props + "    </properties>\n", 1)
    if profile:
        pom = pom.replace("</project>", profile + "</project>")
    return {**files, "pom.xml": pom}


def _defines(ws, name: str) -> list[str]:
    return [p.relative_to(ws.root).as_posix() for p in ws.root.rglob("pom.xml")
            if ".git" not in p.parts and f"<{name}>" in p.read_text(encoding="utf-8")]


def test_no_project_property_overrides_a_train_the_parent_reads_through_it(tmp_path: Path, ccfg: Config,
                                                                           monkeypatch) -> None:
    """Maven fills the parent's inherited `${spring-cloud.version}` from the child's own property: every project
    definition goes, even one another property still references; that property is left (it shows the parent's train)."""
    files = _with(_files("2025.1.5"), props="        <cloud.train.label>${spring-cloud.version}</cloud.train.label>\n")
    ws, res = _go(tmp_path, ccfg, monkeypatch, _parent_chain_with_property(True), files, "ct-parentprop")
    assert _defines(ws, "spring-cloud.version") == []
    assert CLOUD_KEY not in _imports(ws, BACK)
    assert "${spring-cloud.version}" in (ws.root / BACK).read_text(encoding="utf-8")       # cloud.train.label stays
    assert any(f.startswith(f"Spring Cloud BOM import {CLOUD_KEY}:2025.1.5 removed from {BACK}: the parent ")
               and f.endswith("manages Spring Cloud") for f in res.manual_followups)
    assert any(e.get("action") == "property" and e.get("removed") == "spring-cloud.version=2025.1.5"
               for e in _events(ws, "bom_imports"))


def test_a_definition_left_in_a_profile_is_named_instead_of_claimed(tmp_path: Path, ccfg: Config,
                                                                    monkeypatch) -> None:
    profile = ("    <profiles>\n        <profile>\n            <id>old-train</id>\n            <properties>\n"
               "                <spring-cloud.version>2025.1.3</spring-cloud.version>\n            </properties>\n"
               "        </profile>\n    </profiles>\n")
    ws, res = _go(tmp_path, ccfg, monkeypatch, _parent_chain_with_property(True), _with(_files("2025.1.5"),
                  profile=profile), "ct-profileprop")
    assert _defines(ws, "spring-cloud.version") == ["pom.xml"]          # only the profile's definition is left
    lines = [f for f in res.manual_followups if "pom.xml: spring-cloud.version (profile old-train)" in f]
    assert lines and BASE in lines[0]
    # the modules inherit their own role parents, not the root: their claim names those parents only
    claims = [f for f in res.manual_followups if f.endswith("manages Spring Cloud")]
    assert claims and not any(BASE in f for f in claims)


def test_a_coordinate_outside_spring_cloud_keeps_the_removed_value(tmp_path: Path, ccfg: Config,
                                                                   monkeypatch) -> None:
    ws, res = _go(tmp_path, ccfg, monkeypatch, _parent_chain_with_property(False),
                  _files("2025.1.5", other_use=True), "ct-keepother")
    back = PomEditor(ws.root / BACK)
    assert {g.key: g.version for g in back.dependencies()}["com.acme.lib:acme-util"] == "2025.1.5"
    assert _imports(ws, BACK)[CLOUD_KEY] == "${spring-cloud.version}" and _defines(ws, "spring-cloud.version") == []
    assert any(n.startswith(f"com.acme.lib:acme-util in {BACK}: version ${{spring-cloud.version}} written as 2025.1.5")
               for n in res.notes)


def test_an_import_inside_a_profile_is_named_not_edited(tmp_path: Path, ccfg: Config, monkeypatch) -> None:
    imp = dep("org.springframework.cloud", "spring-cloud-dependencies", "2025.1.5",
              extra="            <type>pom</type>\n            <scope>import</scope>\n")
    profile = ("    <profiles>\n        <profile>\n            <id>cloud</id>\n            <dependencyManagement>\n"
               "                <dependencies>\n" + imp + "                </dependencies>\n"
               "            </dependencyManagement>\n        </profile>\n    </profiles>\n")
    chain = _chain({}, reaches=True, managed={BOOT: "4.2.0"})
    ws, res = _go(tmp_path, ccfg, monkeypatch, chain, _with(_files("2025.1.5", prop=False), profile=profile),
                  "ct-profileimp")
    lines = [f for f in res.manual_followups if f.startswith("the Spring Cloud BOM import in profile cloud of ")]
    assert lines and "keeps the train 2025.1.5, while 2026.0.0 is the train" in lines[0]
    assert "2025.1.5" in "".join(p.read_text(encoding="utf-8") for p in ws.root.rglob("pom.xml")
                                 if ".git" not in p.parts)                 # the profile itself is not edited


def test_an_import_the_merge_folds_into_a_module_is_judged(tmp_path: Path, cfg: Config, monkeypatch) -> None:
    """The older local layout merges a Boot reactor: shop-api's Cloud import lands in module/comp-jar after the
    structural steps; it is judged there (the root's property is copied with it)."""
    from sbmig.analyze import analyze_path
    from sbmig.core.workspace import Workspace
    from sbmig.plan import build_plan
    from tests.analyze.helpers import write

    from .test_company_layout import _roles
    cfg = _roles(cfg)                                   # the older layout with role parents, as the merge sees it
    monkeypatch.setattr(parent_chain, "load_parent_chain_facts",
                        lambda c: _chain({}, reaches=True, managed={BOOT: "4.2.0"}))
    head = HEAD
    sp = ("<parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>"
          "<version>4.0.10</version><relativePath/></parent>")
    rp = "<parent><groupId>com.acme</groupId><artifactId>shop</artifactId><version>1.0.0</version></parent>"
    imp = dep("org.springframework.cloud", "spring-cloud-dependencies", "${spring-cloud.version}",
              extra="<type>pom</type><scope>import</scope>")
    src = tmp_path / "src-merge"
    write(src, "pom.xml", head + sp + "<groupId>com.acme</groupId><artifactId>shop</artifactId><version>1.0.0</version>"
          "<packaging>pom</packaging><modules><module>shop-api</module><module>shop-core</module></modules>"
          "<properties><spring-cloud.version>2025.1.5</spring-cloud.version></properties></project>\n")
    write(src, "shop-api/pom.xml", head + rp + "<artifactId>shop-api</artifactId><dependencyManagement><dependencies>"
          + imp + "</dependencies></dependencyManagement><dependencies>"
          + dep("org.springframework.boot", "spring-boot-starter-web")
          + dep("org.springframework.cloud", "spring-cloud-starter-config")
          + dep("com.acme", "shop-core", "1.0.0") + "</dependencies><build><plugins><plugin><groupId>"
          "org.springframework.boot</groupId><artifactId>spring-boot-maven-plugin</artifactId></plugin></plugins>"
          "</build></project>\n")
    write(src, "shop-core/pom.xml", head + rp + "<artifactId>shop-core</artifactId><dependencies>"
          + dep("org.springframework.cloud", "spring-cloud-commons") + "</dependencies></project>\n")
    write(src, "shop-api/src/main/java/com/acme/api/App.java",
          "package com.acme.api;\nimport org.springframework.boot.autoconfigure.SpringBootApplication;\n"
          "@SpringBootApplication\npublic class App { public static void main(String[] a) {} }\n")
    write(src, "shop-core/src/main/java/com/acme/core/Lib.java", "package com.acme.core;\npublic class Lib {}\n")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-merge")
    ws.git_init()
    prof = analyze_path(ws.root, cfg)
    plan = build_plan(prof, cfg)
    for s in [s for s in plan.steps if s.id.startswith("restructure.") and s.id != "restructure.review"]:
        params = {"asis_effective": lambda: None, "effective_pom": lambda: None, **dict(s.params)}
        res = Restructurer().apply(ws, prof, cfg, mode=s.params.get("mode") or "layout", params=params)
        assert res.ok, res.error
    comp = "module/comp-jar/pom.xml"
    assert _cloud_version(ws, comp) == "2026.0.0"
    assert any(e.get("pom") == comp and e.get("action") == "raised" for e in _events(ws, "bom_imports"))
