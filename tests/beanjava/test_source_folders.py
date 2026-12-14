"""The bean step looks for the project's own classes in the folder each module's pom names as its main source
folder (`build/sourceDirectory`, else `src/main/java`), through the one rule `sbmig.fwupgrade.modules.source_dir`
(contract v2.1z-ea part 2), and records the locations it could not resolve."""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.beanjava import signatures_for, survey
from sbmig.beanjava.survey import MAX_UNRESOLVED_NAMES, module_source
from sbmig.fwupgrade.modules import TreePom, parse_pom_bytes, pom_source_dir, source_dir
from tests.beanjava._project import app_text, beans, cfg, element

MOD = "DEV"
SRC_APP = "DEV/src/com/example/shop/boot/ShopApplication.java"
XML = "DEV/src/main/resources/ctx.xml"
BODY = ('    <bean id="cache" class="com.example.shop.Cache"/>\n'
        '    <bean id="seq" class="com.example.shop.SeqFactory"/>\n'
        '    <bean id="dao" class="com.example.shop.LedgerDao"><property name="name" value="x"/></bean>\n')
CLASSES = {
    "com/example/shop/Cache.java": "package com.example.shop;\npublic class Cache implements AutoCloseable {\n"
                                   "  public void close() {}\n}\n",
    "com/example/shop/SeqFactory.java": "package com.example.shop;\nimport org.springframework.beans.factory."
                                        "FactoryBean;\npublic class SeqFactory implements FactoryBean<Long> {\n"
                                        "  public Long getObject() { return 1L; }\n"
                                        "  public Class<?> getObjectType() { return Long.class; }\n}\n",
    "com/example/shop/LedgerDao.java": "package com.example.shop;\npublic class LedgerDao {\n"
                                       "  public LedgerDao() {}\n  public void setName(String name) {}\n}\n",
}


def pom(source_directory: str | None) -> str:
    build = f"<build><sourceDirectory>{source_directory}</sourceDirectory></build>" if source_directory is not None \
        else ""
    return f"<project><modelVersion>4.0.0</modelVersion><artifactId>dev</artifactId>{build}</project>\n"


def write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def layout(root: Path, source_directory: str | None, class_folder: str, app_folder: str = "src") -> Path:
    """A module `DEV` whose pom names ``source_directory``; the classes under ``DEV/<class_folder>``, the
    application class under ``DEV/<app_folder>`` and the XML under `DEV/src/main/resources` (where the survey
    looks for it, unchanged)."""
    write(root, f"{MOD}/pom.xml", pom(source_directory))
    write(root, f"{MOD}/{app_folder}/com/example/shop/boot/ShopApplication.java", app_text(["classpath:ctx.xml"]))
    write(root, XML, beans(BODY))
    for rel, text in CLASSES.items():
        write(root, f"{MOD}/{class_folder}/{rel}", text)
    return root


def the_file(root: Path, app: str = SRC_APP):
    s = survey(root, [app], cfg=cfg())
    assert [f.path for f in s.files] == [XML]
    return s, s.files[0]


# ---- the one rule --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value,expected", [
    (None, "src/main/java"), ("src", "src"), ("src/", "src"), ("/src/", "src/main/java"), ("src/java", "src/java"),
    ("..", "src/main/java"), ("../DEV/src", "src/main/java"), ("src/../../x", "src/main/java"),
    ("/abs/src", "src/main/java"), ("src\\java", "src/main/java"), ("${src.dir}", "src/main/java"),
    ("${project.basedir}/src", "src/main/java"),
])
def test_the_one_rule_of_a_module_source_folder(tmp_path, value, expected):
    el = parse_pom_bytes(pom(value).encode())
    assert source_dir(TreePom(path="pom.xml", dir="", root=el)) == expected
    assert source_dir(None) == "src/main/java"
    write(tmp_path, "m/pom.xml", pom(value))
    assert pom_source_dir(tmp_path, "m/pom.xml") == expected


def test_an_unreadable_or_missing_pom_gives_the_default_folder(tmp_path):
    assert pom_source_dir(tmp_path, "none/pom.xml") == "src/main/java"
    write(tmp_path, "bad/pom.xml", "<project><build><sourceDirectory>src")
    assert pom_source_dir(tmp_path, "bad/pom.xml") == "src/main/java"
    write(tmp_path, "real/pom.xml", pom("src"))
    os.symlink(tmp_path / "real", tmp_path / "linked")
    assert pom_source_dir(tmp_path, "linked/pom.xml") == "src/main/java"     # a pom reached through a link


# ---- a module whose pom sets sourceDirectory -------------------------------------------------------------------------

def test_classes_under_the_pom_named_source_folder_are_found(tmp_path):
    root = layout(tmp_path / "p", "src", "src")
    assert module_source(root, MOD) == "DEV/src"
    _s, f = the_file(root)
    assert element(f, "cache").closeable and not element(f, "cache").factory
    assert element(f, "seq").factory
    assert not element(f, "dao").closeable and not element(f, "dao").factory
    # the fallback of the signatures (no folders given) is the module's own pom-named folder
    sig = signatures_for(root, f, source_dirs=[])
    assert "### DEV/src/com/example/shop/LedgerDao.java" in sig
    assert "public void setName(String name)" in sig
    assert "extends: (none); implements: AutoCloseable" in sig
    # and the folders the orchestrator gives
    assert signatures_for(root, f, source_dirs=["DEV/src"]) == sig


def test_the_old_literal_folder_is_not_looked_at_when_the_pom_names_another(tmp_path):
    root = layout(tmp_path / "p", "src", "src/main/java")
    _s, f = the_file(root)
    assert not element(f, "cache").closeable and not element(f, "seq").factory
    assert signatures_for(root, f, source_dirs=[]) == ""


# ---- the default layout, as before ---------------------------------------------------------------------------------

def test_the_default_layout_finds_its_classes_as_before(tmp_path):
    root = layout(tmp_path / "p", None, "src/main/java", app_folder="src/main/java")
    app = "DEV/src/main/java/com/example/shop/boot/ShopApplication.java"
    assert module_source(root, MOD) == "DEV/src/main/java"
    _s, f = the_file(root, app)
    assert element(f, "cache").closeable and element(f, "seq").factory
    sig = signatures_for(root, f, source_dirs=[])
    assert "### DEV/src/main/java/com/example/shop/LedgerDao.java" in sig


def test_a_module_at_the_root_without_a_pom_reads_the_default_folder(tmp_path):
    root = tmp_path / "p"
    assert module_source(root, "") == "src/main/java"


# ---- hostile values -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value", ["..", "../DEV/src", "/abs", "src\\x", "${src.dir}"])
def test_a_hostile_source_directory_falls_back_to_the_default_folder(tmp_path, value):
    root = layout(tmp_path / "p", value, "src/main/java")
    assert module_source(root, MOD) == "DEV/src/main/java"
    _s, f = the_file(root)
    assert element(f, "cache").closeable
    assert "### DEV/src/main/java/com/example/shop/Cache.java" in signatures_for(root, f, source_dirs=[])


@pytest.mark.parametrize("value", ["x" * 5000, "/".join(["a" * 200] * 30)])
def test_a_very_long_source_directory_is_skipped_without_an_error(tmp_path, value):
    root = layout(tmp_path / "p", value, "src/main/java")
    _s, f = the_file(root)
    assert not element(f, "cache").closeable and not element(f, "seq").factory
    assert signatures_for(root, f, source_dirs=[]) == ""


def test_a_source_folder_that_is_a_link_is_not_read(tmp_path):
    outside = tmp_path / "outside"
    for rel, text in CLASSES.items():
        write(outside, rel, text)
    root = layout(tmp_path / "p", "lnk", "unused")
    os.symlink(outside, root / MOD / "lnk")
    _s, f = the_file(root)
    assert not element(f, "cache").closeable and not element(f, "seq").factory
    assert signatures_for(root, f, source_dirs=[]) == ""
    assert signatures_for(root, f, source_dirs=["DEV/lnk"]) == ""


# ---- unresolved locations are recorded by name --------------------------------------------------------------------

def test_unresolved_locations_are_recorded_as_written_once_each(tmp_path):
    root = tmp_path / "p"
    write(root, f"{MOD}/pom.xml", pom("src"))
    write(root, SRC_APP, app_text(["classpath:ctx.xml", "classpath:context-extra.xml", "classpath*:x-*.xml"]))
    write(root, XML, beans('    <import resource="missing.xml"/>\n    <import resource="file:/abs.xml"/>\n'
                           '    <import resource="missing.xml"/>\n' + BODY))
    write(root, "DEV/src/context-extra.xml", beans(BODY))            # beside the sources: not a resource root here
    s = survey(root, [SRC_APP], cfg=cfg())
    assert s.unresolved == 5
    # in the order met: the first location's file is followed (its imports) before the next location
    assert s.unresolved_locations == ["missing.xml", "file:/abs.xml", "classpath:context-extra.xml",
                                      "classpath*:x-*.xml"]


def test_the_recorded_names_are_capped(tmp_path):
    root = tmp_path / "p"
    write(root, f"{MOD}/pom.xml", pom(None))
    app = "DEV/src/main/java/com/example/shop/boot/ShopApplication.java"
    write(root, app, app_text([f"classpath:gone-{i}.xml" for i in range(MAX_UNRESOLVED_NAMES + 7)]))
    s = survey(root, [app], cfg=cfg())
    assert s.unresolved == MAX_UNRESOLVED_NAMES + 7
    assert len(s.unresolved_locations) == MAX_UNRESOLVED_NAMES
    assert s.unresolved_locations[0] == "classpath:gone-0.xml"


def test_survey_failure_still_returns_an_empty_record():
    s = survey(SimpleNamespace(), ["x.java"], cfg=cfg())
    assert s.unresolved_locations == [] and s.unresolved == 0


def test_one_missing_location_imported_by_two_files_is_one_name_failing_twice(tmp_path):
    root = tmp_path / "p"
    write(root, f"{MOD}/pom.xml", pom("src"))
    write(root, SRC_APP, app_text(["classpath:ctx.xml", "classpath:other.xml"]))
    write(root, XML, beans('    <import resource="classpath:gone.xml"/>\n' + BODY))
    write(root, "DEV/src/main/resources/other.xml", beans('    <import resource="classpath:gone.xml"/>\n'))
    s = survey(root, [SRC_APP], cfg=cfg())
    assert s.unresolved == 2
    assert s.unresolved_locations == ["classpath:gone.xml"] and s.unresolved_times == {"classpath:gone.xml": 2}
