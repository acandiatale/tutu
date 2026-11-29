"""Tests for sbmig.fwupgrade.modules: module discovery, the framework family and the section 3 decision."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from sbmig.fwupgrade.modules import (
    family_prefix,
    find_modules,
    has_boot_annotation,
    read_tree,
    upgradable_summary,
)
from sbmig.fwupgrade.rules import load_rules

G = "com.example.fw"
CORE = "example-fw-core"


def core_match(g: str, a: str) -> bool:
    return a == CORE


@pytest.fixture
def rules():
    return load_rules("Example")


def dep(g: str, a: str, v: str = "", extra: str = "") -> str:
    ver = f"<version>{v}</version>" if v else ""
    return f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId>{ver}{extra}</dependency>"


def pom(artifact: str, *, group: str = "com.example.shop", version: str = "1.0.0", packaging: str = "",
        parent: str = "", modules: list[str] | None = None, deps: str = "", managed: str = "", props: str = "",
        profiles: str = "", encoding: str = "UTF-8", comment: str = "") -> str:
    mods = "".join(f"<module>{m}</module>" for m in modules or [])
    return (f'<?xml version="1.0" encoding="{encoding}"?>\n'
            '<project xmlns="http://maven.apache.org/POM/4.0.0">\n'
            "  <modelVersion>4.0.0</modelVersion>\n"
            + (f"  <!-- {comment} -->\n" if comment else "")
            + (f"  {parent}\n" if parent else "")
            + f"  <groupId>{group}</groupId>\n  <artifactId>{artifact}</artifactId>\n  <version>{version}</version>\n"
            + (f"  <packaging>{packaging}</packaging>\n" if packaging else "")
            + (f"  <modules>{mods}</modules>\n" if mods else "")
            + (f"  <properties>{props}</properties>\n" if props else "")
            + (f"  <dependencyManagement><dependencies>{managed}</dependencies></dependencyManagement>\n"
               if managed else "")
            + (f"  <dependencies>{deps}</dependencies>\n" if deps else "")
            + (f"  <profiles>{profiles}</profiles>\n" if profiles else "")
            + "</project>\n")


def write(root: Path, rel: str, text: str, encoding: str = "utf-8") -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode(encoding))
    return p


PARENT = "<parent><groupId>com.example.shop</groupId><artifactId>shop</artifactId><version>1.0.0</version></parent>"


def classic(root: Path) -> None:
    """A two-module classic project: a war with web.xml and JSPs, a batch jar; the version lives in the root."""
    write(root, "pom.xml", pom("shop", packaging="pom", modules=["shop-web", "shop-batch"],
                               props="<example-fw.version>1.0.0</example-fw.version>",
                               managed=dep(G, "example-fw-web", "${example-fw.version}")))
    write(root, "shop-web/pom.xml", pom("shop-web", packaging="war", parent=PARENT,
                                        deps=dep(G, CORE, "${example-fw.version}") + dep(G, "example-fw-web")))
    write(root, "shop-web/src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    write(root, "shop-web/src/main/webapp/WEB-INF/jsp/list.jsp",
          '<%@ taglib prefix="c" uri="http://java.sun.com/jsp/jstl/core" %>\n<c:out value="x"/>')
    write(root, "shop-web/src/main/java/com/example/shop/web/OrderController.java",
          "package com.example.shop.web;\n\npublic class OrderController {}\n")
    write(root, "shop-batch/pom.xml", pom("shop-batch", parent=PARENT, deps=dep(G, CORE, "1.0.0")))
    write(root, "shop-batch/src/main/java/com/example/shop/batch/Job.java",
          "package com.example.shop.batch;\npublic class Job { public static void main(String[] a) {} }\n")


def test_family_prefix():
    assert family_prefix("example-fw-core") == "example-fw-"
    assert family_prefix("example_fw_core") == "example_fw_"
    assert family_prefix("examplefw") == "examplefw-"
    assert family_prefix("example-fw") == "example-fw-"
    assert family_prefix("") == ""


def test_classic_project_modules(tmp_path, rules):
    classic(tmp_path)
    mods = {m.dir: m for m in find_modules(tmp_path, rules, core_match)}
    assert list(mods) == [".", "shop-web", "shop-batch"]
    web, batch, root = mods["shop-web"], mods["shop-batch"], mods["."]
    assert web.web_xml == "shop-web/src/main/webapp/WEB-INF/web.xml" and web.webapp == "shop-web/src/main/webapp"
    assert web.packaging == "war" and web.has_jsp and web.uses_jstl and not web.boot_style
    assert web.parent == "pom.xml" and web.has_parent
    assert web.packages == {"com.example.shop.web"}
    assert batch.web_xml == "" and not batch.has_jsp and batch.packaging == "jar"
    assert root.parent == "" and not root.has_parent and root.packaging == "pom"
    core = next(d for d in web.family if d.artifact_id == CORE)
    assert (core.version, core.resolved, core.prop, core.prop_pom, core.managed) == \
        ("${example-fw.version}", "1.0.0", "example-fw.version", "pom.xml", False)
    fw_web = [d for d in web.family if d.artifact_id == "example-fw-web"]
    assert fw_web and fw_web[0].version == ""
    managed = next(d for d in root.family if d.artifact_id == "example-fw-web")
    assert managed.managed and managed.prop_pom == "pom.xml"
    assert [d.version for d in batch.family] == ["1.0.0"] and batch.family[0].prop == ""


def test_summary_of_a_classic_project(tmp_path, rules):
    classic(tmp_path)
    s = upgradable_summary(tmp_path, rules, core_match)
    assert s.framework and s.upgradable
    assert (s.group_id, s.core, s.current_version) == (G, CORE, "1.0.0")
    assert len(s.modules) == 3 and s.reason


def test_not_a_framework_project(tmp_path, rules):
    # U10: nothing of the family -> not a framework project
    write(tmp_path, "pom.xml", pom("plain", deps=dep("org.example", "lib", "1.0")))
    s = upgradable_summary(tmp_path, rules, core_match)
    assert not s.framework and not s.upgradable and "framework family" in s.reason
    assert [m.dir for m in s.modules] == ["."]


def test_no_root_pom(tmp_path, rules):
    write(tmp_path, "sub/pom.xml", pom("x", deps=dep(G, CORE, "1.0.0")))
    s = upgradable_summary(tmp_path, rules, core_match)
    assert not s.framework and s.modules == [] and "root pom" in s.reason


def boot_style(root: Path, version: str) -> None:
    write(root, "pom.xml", pom("app", deps=dep(G, CORE, version)))
    write(root, "src/main/java/com/example/shop/App.java",
          "package com.example.shop;\n\nimport org.springframework.boot.autoconfigure.SpringBootApplication;\n\n"
          "@SpringBootApplication\npublic class App {}\n")


def test_already_boot_style_is_not_upgradable(tmp_path, rules):
    # U11: Boot style, no web.xml, the target unknown -> nothing to upgrade
    boot_style(tmp_path, "2.0.0")
    s = upgradable_summary(tmp_path, rules, core_match)
    assert s.framework and not s.upgradable and "Boot style" in s.reason
    assert s.modules[0].boot_style


def test_boot_style_on_target_version_is_not_upgradable(tmp_path):
    boot_style(tmp_path, "2.0.0")
    r = load_rules("Example", {"upgrade": {"version": "2.0.0"}})
    s = upgradable_summary(tmp_path, r, core_match)
    assert s.framework and not s.upgradable and "not below 2.0.0" in s.reason


def test_boot_style_below_target_is_upgradable(tmp_path):
    boot_style(tmp_path, "2.0.0")
    r = load_rules("Example", {"upgrade": {"version": "2.1.0"}})
    assert upgradable_summary(tmp_path, r, core_match).upgradable


def test_boot_annotation_detection():
    assert has_boot_annotation(b"@SpringBootApplication\nclass A {}")
    assert has_boot_annotation(b"@org.springframework.boot.autoconfigure.SpringBootApplication(scanBasePackages=1)")
    assert has_boot_annotation(b"@SpringBootApplication")
    assert not has_boot_annotation(b"@MySpringBootApplication class A")
    assert not has_boot_annotation(b"@SpringBootApplicationX class A")
    assert not has_boot_annotation(b"SpringBootApplication.run(A.class)")


def test_unlisted_skipped_and_escaping_directories_are_not_modules(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a", "../outside", "target/gen", "/etc"],
                                   deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT))
    write(tmp_path, "unlisted/pom.xml", pom("unlisted", parent=PARENT, deps=dep(G, "example-fw-web", "1.0.0")))
    write(tmp_path, "target/gen/pom.xml", pom("gen", parent=PARENT))
    write(tmp_path.parent / "outside", "pom.xml", pom("outside"))
    tree = read_tree(tmp_path, rules)
    assert tree.modules == ["pom.xml", "a/pom.xml"]
    assert sum(1 for i in tree.problems if i.code == "UNREADABLE") == 3
    assert [m.dir for m in find_modules(tmp_path, rules, core_match)] == [".", "a"]


def test_profile_modules_and_profile_dependencies(tmp_path, rules):
    prof = ("<profile><id>extra</id><modules><module>p</module></modules>"
            f"<dependencies>{dep(G, 'example-fw-web', '1.0.0')}</dependencies></profile>")
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", deps=dep(G, CORE, "1.0.0"), profiles=prof))
    write(tmp_path, "p/pom.xml", pom("p", parent=PARENT))
    mods = find_modules(tmp_path, rules, core_match)
    assert [m.dir for m in mods] == [".", "p"]
    assert sorted(d.artifact_id for d in mods[0].family) == [CORE, "example-fw-web"]


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symlinks")
def test_symlinked_module_directory_is_not_followed(tmp_path, rules):
    real = tmp_path.parent / f"{tmp_path.name}-real"
    write(real, "pom.xml", pom("linked", parent=PARENT, deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["linked", "w"]))
    os.symlink(real, tmp_path / "linked")
    write(tmp_path, "w/pom.xml", pom("w", parent=PARENT))
    # a symlinked webapp root is not a web module either
    wreal = tmp_path.parent / f"{tmp_path.name}-webapp"
    write(wreal, "WEB-INF/web.xml", "<web-app/>")
    (tmp_path / "w/src/main").mkdir(parents=True)
    os.symlink(wreal, tmp_path / "w/src/main/webapp")
    mods = find_modules(tmp_path, rules, core_match)
    assert [m.dir for m in mods] == [".", "w"]
    assert mods[1].web_xml == ""
    assert not upgradable_summary(tmp_path, rules, core_match).framework


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs")
def test_fifo_pom_is_not_read(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["f"], deps=dep(G, CORE, "1.0.0")))
    (tmp_path / "f").mkdir()
    os.mkfifo(tmp_path / "f/pom.xml")
    t0 = time.monotonic()
    tree = read_tree(tmp_path, rules)
    assert time.monotonic() - t0 < 2
    assert tree.modules == ["pom.xml"]
    assert any(i.file == "f/pom.xml" and "regular" in i.what for i in tree.problems)


def test_hostile_poms_become_items(tmp_path):
    rules = load_rules("Example", {"files": {"max_xml_kb": 64}})
    bomb = ('<?xml version="1.0"?>\n<!DOCTYPE project [<!ENTITY a "aaaaaaaaaa">'
            + "".join(f'<!ENTITY a{i} "{"&a;" * 10 if i == 0 else f"&a{i - 1};" * 10}">' for i in range(8))
            + ']>\n<project><groupId>g</groupId><artifactId>bomb</artifactId><version>&a7;</version></project>')
    deep = "<project>" + "<x>" * 5000 + "</x>" * 5000 + "</project>"
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["bomb", "deep", "big", "bad", "missing"],
                                   deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "bomb/pom.xml", bomb)
    write(tmp_path, "deep/pom.xml", deep)
    write(tmp_path, "big/pom.xml", pom("big") + "<!--" + "x" * 70_000 + "-->")
    write(tmp_path, "bad/pom.xml", "<project><unclosed></project>")
    t0 = time.monotonic()
    tree = read_tree(tmp_path, rules)
    s = upgradable_summary(tmp_path, rules, core_match)
    assert time.monotonic() - t0 < 2
    assert s.framework
    files = {i.file for i in tree.problems if i.code == "UNREADABLE"}
    assert {"deep/pom.xml", "big/pom.xml", "bad/pom.xml", "missing/pom.xml"} <= files
    if "bomb/pom.xml" in tree.poms:                      # parsed without expanding the entities
        assert len(tree.poms["bomb/pom.xml"].version) < 100


def test_adversarial_sources_finish_quickly(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="war", deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    two_mb = 2 * 1024 * 1024
    write(tmp_path, "src/main/java/A.java", ("SpringBootApplication" + "a.b." * 60) * (two_mb // 260))
    write(tmp_path, "src/main/java/B.java", "package " + "a." * (two_mb // 2) + "\n")
    write(tmp_path, "src/main/webapp/x.jsp", "java.sun.com/jsp/jst" * (two_mb // 20))
    write(tmp_path, "pom2.xml", "${" * two_mb)
    t0 = time.monotonic()
    s = upgradable_summary(tmp_path, rules, core_match)
    assert time.monotonic() - t0 < 2
    m = s.modules[0]
    assert m.has_jsp and not m.uses_jstl and not m.boot_style


def test_property_resolution_with_pathological_value_is_bounded(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(G, CORE, "${v}"),
                                   props="<v>${w}</v><w>${v}</w>"))
    t0 = time.monotonic()
    s = upgradable_summary(tmp_path, rules, core_match)
    assert time.monotonic() - t0 < 2
    assert s.framework and s.modules[0].family[0].resolved == ""


def test_euc_kr_pom_is_read(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(G, CORE, "1.0.0"), encoding="EUC-KR", comment="주문 시스템"),
          encoding="euc-kr")
    s = upgradable_summary(tmp_path, rules, core_match)
    assert s.framework and s.current_version == "1.0.0"


def test_lowest_family_version_and_group_from_property(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", props="<fw.group>com.example.fw</fw.group>",
                                   deps=dep("${fw.group}", CORE, "1.2.0") + dep(G, "example-fw-web", "1.10.0")
                                   + dep("org.other", "example-fw-lookalike", "9.0")))
    s = upgradable_summary(tmp_path, rules, core_match)
    assert s.group_id == G and s.current_version == "1.2.0"           # Maven order: 1.2.0 < 1.10.0
    assert sorted(d.artifact_id for d in s.modules[0].family) == [CORE, "example-fw-web"]


def test_parent_outside_the_modules_is_read_as_a_parent(tmp_path, rules):
    # an aggregator lists only the child; the child's parent sits in a folder no <modules> names
    write(tmp_path, "pom.xml", pom("agg", packaging="pom", modules=["child"]))
    write(tmp_path, "parent/pom.xml", pom("shop-parent", packaging="pom",
                                          props="<example-fw.version>1.0.0</example-fw.version>"))
    par = ("<parent><groupId>com.example.shop</groupId><artifactId>shop-parent</artifactId>"
           "<version>1.0.0</version><relativePath>../parent/pom.xml</relativePath></parent>")
    write(tmp_path, "child/pom.xml", pom("child", parent=par, deps=dep(G, CORE, "${example-fw.version}")))
    tree = read_tree(tmp_path, rules)
    assert tree.modules == ["pom.xml", "child/pom.xml"]
    assert not tree.poms["parent/pom.xml"].module and tree.poms["child/pom.xml"].parent == "parent/pom.xml"
    m = find_modules(tmp_path, rules, core_match)[1]
    assert m.family[0].prop_pom == "parent/pom.xml" and m.family[0].resolved == "1.0.0"


def test_same_input_same_result(tmp_path, rules):
    classic(tmp_path)
    a = upgradable_summary(tmp_path, rules, core_match)
    b = upgradable_summary(tmp_path, rules, core_match)
    assert a == b


def test_u11_follows_a_real_upgrade_config_overlay(tmp_path):
    from sbmig.core.config import UpgradeConfig
    boot_style(tmp_path, "2.0.0")
    on_target = load_rules("Example", UpgradeConfig(version="2.0.0").overlay())
    assert not upgradable_summary(tmp_path, on_target, core_match).upgradable
    above = load_rules("Example", UpgradeConfig(version="2.1.0").overlay())
    assert upgradable_summary(tmp_path, above, core_match).upgradable
    # only the first version of the Boot line is known: the same rule with min_version
    by_min = load_rules("Example", UpgradeConfig(min_version="2.0.0.RELEASE").overlay())
    assert not upgradable_summary(tmp_path, by_min, core_match).upgradable


@pytest.mark.parametrize("source", [
    "// @SpringBootApplication\nclass A {}",
    "/* @SpringBootApplication */ class A {}",
    "/**\n * Use @SpringBootApplication here.\n */\nclass A {}",
    'class A { String s = "@SpringBootApplication"; }',
    'class A { String s = "say \\"hi\\" @SpringBootApplication"; }',
    "class A { String t = \"\"\"\n  @SpringBootApplication\n  \"\"\"; }",
    "class A { char c = '\"'; String s = \"@SpringBootApplication\"; }",
    "/* unclosed @x\n@SpringBootApplication class A {}",
])
def test_annotation_in_comments_and_literals_does_not_count(source):
    assert not has_boot_annotation(source.encode())


@pytest.mark.parametrize("source", [
    "/* comment */\n@SpringBootApplication\nclass A {}",
    "// a line comment\n@SpringBootApplication class A {}",
    'class X { String s = "a\\\\"; }\n@SpringBootApplication class A {}',
    "class X { char c = '\\''; }\n@SpringBootApplication class A {}",
    'class X { String s = "unterminated\n@SpringBootApplication class A {}',
    "int a = 1 / 2;\n@org.springframework.boot.autoconfigure.SpringBootApplication class A {}",
])
def test_annotation_in_code_counts(source):
    assert has_boot_annotation(source.encode())


@pytest.mark.parametrize("unit", ["/ ", '"\\"', "'\\'", "/*/", '"""\\"""', "\\\\\\\\\"", "@a.", "x\""])
def test_annotation_scan_is_linear_on_crafted_input(unit):
    two_mb = 2 * 1024 * 1024
    data = (unit * (two_mb // len(unit))).encode() + b"\n@SpringBootApplication class A {}"
    t0 = time.monotonic()
    has_boot_annotation(data)
    assert time.monotonic() - t0 < 2, unit


# --- framework detection, Boot style, item codes, timing (docs/FW-UPGRADE.md section 3) -------------------------
FW_PARENT = ("<parent><groupId>com.example.fw</groupId><artifactId>example-fw-parent</artifactId>"
             "<version>1.0.0</version><relativePath/></parent>")


def test_dependency_management_alone_is_not_a_framework_project(tmp_path, rules):
    # a company template that only manages the core is not a framework project
    write(tmp_path, "pom.xml", pom("plain-web", packaging="war", managed=dep(G, CORE, "1.0.0"),
                                   deps=dep("org.springframework", "spring-webmvc", "5.3.39")))
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    s = upgradable_summary(tmp_path, rules, core_match)
    assert not s.framework and not s.upgradable and "dependencyManagement" in s.reason


def test_profile_dependency_counts_as_use(tmp_path, rules):
    prof = f"<profile><id>p</id><dependencies>{dep(G, CORE, '1.0.0')}</dependencies></profile>"
    write(tmp_path, "pom.xml", pom("app", profiles=prof))
    assert upgradable_summary(tmp_path, rules, core_match).framework


def test_family_member_and_framework_parent_without_the_core(tmp_path):
    # example-fw-web declared, the core comes from the framework parent
    write(tmp_path, "pom.xml", pom("classic-shop", packaging="war", parent=FW_PARENT,
                                   deps=dep(G, "example-fw-web", "1.0.0")))
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    plain = load_rules("Example")
    assert not upgradable_summary(tmp_path, plain, core_match).framework     # nothing tells the family apart
    rules = load_rules("Example", {"upgrade": {"family_prefixes": ["example-fw-"]}})
    s = upgradable_summary(tmp_path, rules, core_match)
    assert s.framework and s.upgradable
    assert (s.group_id, s.core, s.current_version) == (G, CORE, "1.0.0")
    assert [d.artifact_id for d in s.modules[0].family] == ["example-fw-web"]


def test_framework_parent_alone_is_a_framework_project(tmp_path):
    write(tmp_path, "pom.xml", pom("classic-shop", packaging="war", parent=FW_PARENT))
    rules = load_rules("Example", {"upgrade": {"family_prefixes": ["example-fw-"]}})
    s = upgradable_summary(tmp_path, rules, core_match)
    assert s.framework and s.group_id == G and s.current_version == "1.0.0"


def test_boot_style_below_min_version_is_upgradable(tmp_path):
    # a Boot 2 application on the classic line of the framework
    sp = ("<parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>"
          "<version>2.7.18</version></parent>")
    write(tmp_path, "pom.xml", pom("app", parent=sp, deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "src/main/java/com/x/App.java", "@SpringBootApplication public class App {}")
    from sbmig.core.config import UpgradeConfig
    s = upgradable_summary(tmp_path, load_rules("Example", UpgradeConfig(min_version="2.0.0").overlay()), core_match)
    assert s.framework and s.upgradable and s.modules[0].boot_style
    on_line = load_rules("Example", UpgradeConfig(min_version="1.0.0").overlay())
    assert not upgradable_summary(tmp_path, on_line, core_match).upgradable
    pinned = load_rules("Example", UpgradeConfig(min_version="1.0.0", version="2.0.0").overlay())
    assert upgradable_summary(tmp_path, pinned, core_match).upgradable


def test_unreadable_items_use_reason_codes(tmp_path, rules):
    from sbmig.fwupgrade.modules import UNREADABLE_REASONS
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["missing", "bad", "../out", "big"],
                                   deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "bad/pom.xml", "<project><x></project>")
    write(tmp_path, "big/pom.xml", "<project>" + " " * (5 * 1024 * 1024) + "</project>")
    tree = read_tree(tmp_path, rules)
    reasons = [i.what.split(":", 1)[0] for i in tree.problems]
    assert sorted(reasons) == ["missing", "not-parsed", "outside-project", "too-large"]
    assert set(reasons) <= set(UNREADABLE_REASONS)


def _cpu(fn) -> float:
    t = time.process_time()
    fn()
    return time.process_time() - t


def test_tree_walk_is_linear_on_a_crafted_one_megabyte_pom(tmp_path, rules):
    # thousands of family dependencies sharing one property
    deps = "".join(f"<dependency><groupId>{G}</groupId><artifactId>{CORE}</artifactId>"
                   f"<classifier>c{i}</classifier><version>${{example-fw.version}}</version></dependency>\n"
                   for i in range(6000))
    write(tmp_path, "pom.xml", pom("shop", props="<example-fw.version>1.0.0</example-fw.version>", deps=deps))
    assert (tmp_path / "pom.xml").stat().st_size > 900_000
    assert _cpu(lambda: upgradable_summary(tmp_path, rules, core_match)) < 2


def test_tree_walk_with_many_module_entries_is_linear(tmp_path, rules):
    mods = [f"m{i}" for i in range(60_000)]
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=mods, deps=dep(G, CORE, "1.0.0")))
    assert (tmp_path / "pom.xml").stat().st_size > 900_000
    assert _cpu(lambda: read_tree(tmp_path, rules)) < 2


def test_property_expansion_bomb_is_bounded(tmp_path, rules):
    props = "<p0>x</p0>" + "".join(f"<p{i}>${{p{i - 1}}}${{p{i - 1}}}</p{i}>" for i in range(1, 30))
    write(tmp_path, "pom.xml", pom("shop", props=props, deps=dep(G, CORE, "${p29}")))
    t = _cpu(lambda: upgradable_summary(tmp_path, rules, core_match))
    assert t < 2


# --- module references, versions from an outside parent (docs/FW-UPGRADE.md sections 3, 4, 10) ------------------
def test_placeholder_module_in_an_inactive_profile_is_neither_followed_nor_an_item(tmp_path, rules):
    # an inactive profile's <module>${extra.module}</module> is not a module and not an item
    prof = "<profile><id>x</id><modules><module>${extra.module}</module></modules></profile>"
    write(tmp_path, "pom.xml", pom("shop", deps=dep(G, CORE, "1.0.0"), profiles=prof))
    tree = read_tree(tmp_path, rules)
    assert tree.problems == [] and tree.modules == ["pom.xml"]


def test_placeholder_module_that_maven_would_read_is_a_code_only_item(tmp_path, rules):
    prof = ("<profile><id>x</id><activation><activeByDefault>true</activeByDefault></activation>"
            "<modules><module>${extra.module}</module></modules></profile>")
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["${top.module}"], deps=dep(G, CORE, "1.0.0"),
                                   profiles=prof))
    tree = read_tree(tmp_path, rules)
    assert [(i.code, i.what) for i in tree.problems] == [("UNREADABLE", "placeholder"), ("UNREADABLE", "placeholder")]


def test_crafted_module_reference_never_reaches_an_item(tmp_path, rules):
    # a crafted reference such as "a; b; c: x" must not reach an item's text
    prof = "<profile><id>x</id><modules><module>../shared; empty; missing: \u200bzw</module></modules></profile>"
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["../ok-name"], deps=dep(G, CORE, "1.0.0"),
                                   profiles=prof))
    whats = [i.what for i in read_tree(tmp_path, rules).problems]
    assert whats == ["outside-project: ../ok-name", "outside-project"]


CORP_PARENT = ("<parent><groupId>com.example.corp</groupId><artifactId>corp-parent</artifactId>"
               "<version>3.0.0</version></parent>")
CORP_POM = """<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>
<groupId>com.example.corp</groupId><artifactId>corp-parent</artifactId><version>3.0.0</version><packaging>pom</packaging>
<properties><fw.v>1.0.0</fw.v></properties>
<dependencyManagement><dependencies><dependency><groupId>com.example.fw</groupId><artifactId>example-fw-core</artifactId>
<version>${fw.v}</version></dependency></dependencies></dependencyManagement></project>"""


def test_version_from_a_parent_outside_the_tree(tmp_path, rules):
    # the core is declared without a version, the outside parent manages it
    proj = tmp_path / "p"
    write(proj, "pom.xml", pom("shop", packaging="war", parent=CORP_PARENT, deps=dep(G, CORE)))
    write(proj, "src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    from sbmig.fwupgrade.modules import UNKNOWN_VERSION, unwritten_family
    s = upgradable_summary(proj, rules, core_match)
    assert s.framework and s.upgradable and s.current_version == UNKNOWN_VERSION
    repo = tmp_path / "repo"
    write(repo, "com/example/corp/corp-parent/3.0.0/corp-parent-3.0.0.pom", CORP_POM)
    with_repo = load_rules("Example", {"upgrade": {"local_repository": str(repo)}})
    assert upgradable_summary(proj, with_repo, core_match).current_version == "1.0.0"
    tree = read_tree(proj, rules)
    from sbmig.fwupgrade.modules import find_framework
    assert unwritten_family(tree, find_framework(tree, core_match, rules)) == [("pom.xml", G, CORE)]


def test_web_xml_and_boot_style_are_both_reported(tmp_path, rules):
    # a module with web.xml and an existing @SpringBootApplication class reports both facts
    write(tmp_path, "pom.xml", pom("web", packaging="war", deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    write(tmp_path, "src/main/java/com/x/App.java", "@SpringBootApplication public class App {}")
    m = find_modules(tmp_path, rules, core_match)[0]
    assert m.web_xml and m.boot_style


# --- web_app ------------------------------------------------------------------------------------------------------
def _jar(tmp_path, deps: str = "", managed: str = "", packaging: str = "", profiles: str = "") -> None:
    write(tmp_path, "pom.xml", pom("app", packaging=packaging, deps=dep(G, CORE, "1.0.0") + deps, managed=managed,
                                   profiles=profiles))


@pytest.mark.parametrize("g, a", [
    ("javax.servlet", "javax.servlet-api"), ("javax.servlet", "servlet-api"), ("jakarta.servlet", "jakarta.servlet-api"),
    ("org.springframework", "spring-webmvc"), ("org.springframework.boot", "spring-boot-starter-web"),
    ("org.springframework.boot", "spring-boot-starter-webmvc"), ("org.springframework.boot", "spring-boot-starter-tomcat"),
    ("org.apache.tomcat.embed", "tomcat-embed-core"), ("org.eclipse.jetty", "jetty-server"),
    ("io.undertow", "undertow-core"),
])
def test_web_app_signal_from_a_dependency(tmp_path, rules, g, a):
    _jar(tmp_path, deps=dep(g, a, "1"))
    assert find_modules(tmp_path, rules, core_match)[0].web_app


def test_web_app_signal_from_management_profile_and_parent(tmp_path, rules):
    _jar(tmp_path, managed=dep("org.springframework", "spring-webmvc", "1"))
    assert find_modules(tmp_path, rules, core_match)[0].web_app
    _jar(tmp_path, profiles="<profile><id>p</id><dependencies>" + dep("jakarta.servlet", "jakarta.servlet-api", "6")
                            + "</dependencies></profile>")
    assert find_modules(tmp_path, rules, core_match)[0].web_app
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a"],
                                   deps=dep("org.springframework.boot", "spring-boot-starter-web")))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=dep(G, CORE, "1.0.0")))
    assert find_modules(tmp_path, rules, core_match)[1].web_app


def test_not_a_web_app(tmp_path, rules):
    _jar(tmp_path, deps=dep("org.springframework", "spring-web", "6") + dep("org.springframework", "spring-jdbc", "6"))
    write(tmp_path, "src/main/java/com/x/Job.java", "@SpringBootApplication class Job {}")
    m = find_modules(tmp_path, rules, core_match)[0]
    assert m.boot_style and not m.web_app


@pytest.mark.parametrize("case", ["war", "webapp_folder", "jsp_in_resources", "web_xml"])
def test_doubt_cases_say_yes(tmp_path, rules, case):
    _jar(tmp_path, packaging="war" if case == "war" else "")
    if case == "webapp_folder":
        (tmp_path / "src/main/webapp").mkdir(parents=True)
    elif case == "jsp_in_resources":
        write(tmp_path, "src/main/resources/META-INF/resources/a.jsp", "<html/>")
    elif case == "web_xml":
        write(tmp_path, "src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    assert find_modules(tmp_path, rules, core_match)[0].web_app, case


def test_web_app_list_comes_from_the_rule_word(tmp_path):
    _jar(tmp_path, deps=dep("com.example.corp", "corp-web-starter", "1"))
    assert not find_modules(tmp_path, load_rules("Example"), core_match)[0].web_app
    rules = load_rules("Example", {"files": {"web_app_artifacts": ["com.example.corp:"]}})
    assert find_modules(tmp_path, rules, core_match)[0].web_app


# --- versions per module (docs/FW-UPGRADE.md section 3) ------------------------------------------------------------
BOOT_PARENT = ("<parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>"
               "<version>2.7.18</version></parent>")


def _boot_module(root: Path, mod: str, version: str, packaging: str = "jar") -> None:
    write(root, f"{mod}/pom.xml", pom(mod, packaging=packaging, parent=PARENT, deps=dep(G, CORE, version)))
    write(root, f"{mod}/src/main/java/com/example/{mod}/App.java", "@SpringBootApplication public class App {}")


def _min_rules():
    from sbmig.core.config import UpgradeConfig
    return load_rules("Example", UpgradeConfig(min_version="2.0.0").overlay())


def test_versions_are_per_module_and_from_is_the_lowest(tmp_path):
    # modules on 1.0.0, 2.0.0 and none: "from" is 1.0.0, not the tree's highest
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", parent=BOOT_PARENT, modules=["classic", "jarnew", "plain"]))
    write(tmp_path, "classic/pom.xml", pom("classic", packaging="war", parent=PARENT, deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "classic/src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    write(tmp_path, "jarnew/pom.xml", pom("jarnew", parent=PARENT, deps=dep(G, CORE, "2.0.0")))
    write(tmp_path, "plain/pom.xml", pom("plain", parent=PARENT))
    s = upgradable_summary(tmp_path, _min_rules(), core_match)
    assert s.upgradable and s.current_version == "1.0.0"
    assert {m.dir: m.family_version for m in s.modules} == {".": "", "classic": "1.0.0", "jarnew": "2.0.0",
                                                            "plain": ""}


def test_one_boot_style_module_below_the_target_makes_the_tree_upgradable(tmp_path):
    # no web.xml anywhere: one Boot-style module on 1.0.0, one on 2.0.0
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", parent=BOOT_PARENT, modules=["bootold", "bootnew"]))
    _boot_module(tmp_path, "bootold", "1.0.0")
    _boot_module(tmp_path, "bootnew", "2.0.0")
    s = upgradable_summary(tmp_path, _min_rules(), core_match)
    assert s.upgradable and s.current_version == "1.0.0"
    # both on the line: nothing to upgrade
    _boot_module(tmp_path, "bootold", "2.0.0")
    s = upgradable_summary(tmp_path, _min_rules(), core_match)
    assert not s.upgradable and s.current_version == "2.0.0"


def test_module_version_inherited_from_a_tree_parent(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a", "b"],
                                   props="<fwv>1.0.0</fwv>", managed=dep(G, CORE, "${fwv}")))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=dep(G, CORE)))
    write(tmp_path, "b/pom.xml", pom("b", parent=PARENT, deps=dep(G, CORE, "${fwv}")))
    mods = {m.dir: m.family_version for m in find_modules(tmp_path, rules, core_match)}
    assert mods == {".": "", "a": "1.0.0", "b": "1.0.0"}


def test_unknown_module_version(tmp_path, rules):
    from sbmig.fwupgrade.modules import UNKNOWN_VERSION
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a", "b"]))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=dep(G, CORE, "${nowhere}")))
    write(tmp_path, "b/pom.xml", pom("b", parent=PARENT, deps=dep(G, CORE, "1.0.0")))
    s = upgradable_summary(tmp_path, rules, core_match)
    assert {m.dir: m.family_version for m in s.modules}["a"] == UNKNOWN_VERSION
    assert s.current_version == "1.0.0"                           # the lowest KNOWN version
    write(tmp_path, "b/pom.xml", pom("b", parent=PARENT, deps=dep(G, CORE, "${nowhere}")))
    assert upgradable_summary(tmp_path, rules, core_match).current_version == UNKNOWN_VERSION


def test_version_defined_only_in_a_profile_property(tmp_path):
    # the version lives in a property of a profile only: the lowest value any profile gives is used
    prof = ("<profile><id>dflt</id><activation><activeByDefault>true</activeByDefault></activation>"
            "<properties><fwv>1.0.0</fwv></properties></profile>"
            "<profile><id>new</id><properties><fwv>2.0.0</fwv></properties></profile>")
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", parent=BOOT_PARENT, modules=["bootold"], profiles=prof))
    _boot_module(tmp_path, "bootold", "${fwv}")
    s = upgradable_summary(tmp_path, _min_rules(), core_match)
    assert s.upgradable and s.current_version == "1.0.0"
    assert s.modules[1].family_version == "1.0.0"


# --- Boot style annotations, own modules, management keys, where a version is resolved -----------------------------
def test_enable_auto_configuration_counts_as_boot_style(tmp_path):
    write(tmp_path, "pom.xml", pom("app", deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "src/main/java/com/x/App.java",
          "@SpringBootConfiguration\n@EnableAutoConfiguration\n@ComponentScan\npublic class App {}")
    m = find_modules(tmp_path, _min_rules(), core_match)[0]
    assert m.boot_style
    assert has_boot_annotation(b"@org.springframework.boot.autoconfigure.EnableAutoConfiguration class A {}")
    assert not has_boot_annotation(b"// @EnableAutoConfiguration\\nclass A {}")
    assert not has_boot_annotation(b"@EnableAutoConfiguration class A {}", ("SpringBootApplication",))


def test_the_projects_own_modules_are_never_family(tmp_path):
    # a module of the project in the framework's group with the family prefix
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", parent=BOOT_PARENT, modules=["example-fw-ext", "app"]))
    write(tmp_path, "example-fw-ext/pom.xml",
          pom("example-fw-ext", group=G, version="3.0.0", parent=PARENT, deps=dep(G, CORE, "1.0.0")))
    _boot_module(tmp_path, "app", "1.0.0")
    write(tmp_path, "app/pom.xml", pom("app", parent=PARENT, deps=dep(G, "example-fw-ext", "${project.version}")
                                       + dep(G, CORE, "1.0.0")))
    s = upgradable_summary(tmp_path, _min_rules(), core_match)
    mods = {m.dir: m for m in s.modules}
    assert s.current_version == "1.0.0"
    assert [d.artifact_id for d in mods["app"].family] == [CORE]
    assert mods["app"].family_version == "1.0.0"


def test_a_module_reaching_the_framework_only_through_a_sibling_has_no_version(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["example-fw-ext", "app"]))
    write(tmp_path, "example-fw-ext/pom.xml",
          pom("example-fw-ext", group=G, parent=PARENT, deps=dep(G, CORE, "1.0.0")))
    write(tmp_path, "app/pom.xml", pom("app", parent=PARENT, deps=dep(G, "example-fw-ext", "1.0.0")))
    mods = {m.dir: m.family_version for m in find_modules(tmp_path, rules, core_match)}
    assert mods["app"] == "" and mods["example-fw-ext"] == "1.0.0"


def test_management_entries_are_matched_with_type_and_classifier(tmp_path):
    # a test-jar entry at 2.0.0 before the plain entry at 1.0.0: the module runs 1.0.0
    managed = dep(G, CORE, "2.0.0", "<type>test-jar</type>") + dep(G, CORE, "1.0.0")
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", parent=BOOT_PARENT, modules=["app"], managed=managed))
    _boot_module(tmp_path, "app", "")
    write(tmp_path, "app/pom.xml", pom("app", parent=PARENT, deps=dep(G, CORE)))
    write(tmp_path, "app/src/main/java/com/example/app/App.java", "@SpringBootApplication public class App {}")
    s = upgradable_summary(tmp_path, _min_rules(), core_match)
    assert s.upgradable and s.modules[1].family_version == "1.0.0"


def test_a_managed_version_property_is_resolved_in_the_using_module(tmp_path):
    # the root manages the core at ${fwv}=2.0.0; the module overrides fwv=1.0.0: Maven gives 1.0.0
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", parent=BOOT_PARENT, modules=["app"],
                                   props="<fwv>2.0.0</fwv>", managed=dep(G, CORE, "${fwv}")))
    write(tmp_path, "app/pom.xml", pom("app", parent=PARENT, props="<fwv>1.0.0</fwv>", deps=dep(G, CORE)))
    write(tmp_path, "app/src/main/java/com/example/app/App.java", "@SpringBootApplication public class App {}")
    s = upgradable_summary(tmp_path, _min_rules(), core_match)
    assert s.upgradable and s.current_version == "1.0.0" and s.modules[1].family_version == "1.0.0"
