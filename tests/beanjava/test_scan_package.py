"""The bean step writes its classes where the application class scans, not where that class sits."""
from __future__ import annotations

import pytest

from sbmig.beanjava import Answer, plan_edits, survey
from sbmig.beanjava.appclass import scanned_package
from tests.beanjava._project import APP, PKG, ROOT_PKG, app_text, beans, cfg, project

XML = beans('    <bean id="a" class="x.A"/>\n')
SCAN = '@SpringBootApplication(scanBasePackages = "com.example.shop.boot")'
JAVA = (f"package {PKG};\n\nimport org.springframework.context.annotation.Bean;\n"
        "import org.springframework.context.annotation.Configuration;\n\n@Configuration\npublic class CtxBeanConfig {\n"
        '    @Bean(name = "a")\n    public Object a() { return new Object(); }\n}\n')


def _survey(root):
    s = survey(root, [APP], cfg=cfg())
    return s, s.files[0]


@pytest.mark.parametrize("annotation,want", [
    ("@SpringBootApplication", "own.pkg"),
    ("@SpringBootApplication // (scanBasePackages = \"x\")", "own.pkg"),
    ('@SpringBootApplication(scanBasePackages = "a.b")', "a.b"),
    ('@SpringBootApplication(proxyBeanMethods = false, scanBasePackages="a.b", exclude = X.class)', "a.b"),
    ('@SpringBootApplication(scanBasePackages = {"a.b", "c.d"})', None),
    ("@SpringBootApplication(scanBasePackages = Names.ROOT)", None),
    ('@SpringBootApplication(scanBasePackages = "a." + "b")', None),
    ('@SpringBootApplication(scanBasePackages = "a.b", scanBasePackageClasses = X.class)', None),
    ("@SpringBootApplication(scanBasePackageClasses = X.class)", None),
    ('@SpringBootApplication(scanBasePackages = "../x")', None),
    ('@SpringBootApplication(scanBasePackages = "")', None),
])
def test_scanned_package(annotation, want):
    assert scanned_package(f"package own.pkg;\n{annotation}\npublic class X {{}}\n", "own.pkg") == want


@pytest.mark.parametrize("folder", ["src/main/java", "DEV/src"])
def test_the_target_is_in_the_scanned_package_under_the_same_source_root(tmp_path, folder):
    app = f"{folder}/com/example/shop/ShopApplication.java"
    root = project(tmp_path / "p", {"ctx.xml": XML}, app=app)
    s = survey(root, [app], cfg=cfg())
    a = s.apps[app]
    assert (a.package, a.scan_package, a.shape) == (ROOT_PKG, PKG, "template")
    f = s.files[0]
    assert f.target.package == PKG and f.target.java_path == f"{folder}/com/example/shop/boot/CtxBeanConfig.java"


def test_a_class_without_a_scan_attribute_keeps_its_own_package(tmp_path):
    root = project(tmp_path / "p", {"ctx.xml": XML})
    (root / APP).write_text(app_text(["classpath:ctx.xml"]).replace(SCAN, "@SpringBootApplication"), encoding="utf-8")
    _s, f = _survey(root)
    assert f.why == "" and f.target.package == ROOT_PKG
    assert f.target.java_path == "src/main/java/com/example/shop/CtxBeanConfig.java"


@pytest.mark.parametrize("change", [
    lambda t: t.replace("package com.example.shop;", "package com.example.other;"),       # path and package differ
    lambda t: t.replace(SCAN, "@SpringBootApplication(scanBasePackages = Names.ROOT)"),   # not one literal
])
def test_a_folder_that_cannot_be_derived_edits_nothing(tmp_path, change):
    root = project(tmp_path / "p", {"ctx.xml": beans('    <import resource="sub.xml"/>\n    <bean id="a" class="x.A"/>\n'),
                                    "sub.xml": beans('    <bean id="b" class="x.B"/>\n')}, ["classpath:ctx.xml"])
    before = (root / APP).read_text(encoding="utf-8")
    text = change(before)
    assert text != before
    (root / APP).write_text(text, encoding="utf-8")
    s = survey(root, [APP], cfg=cfg())
    assert s.apps[APP].shape == "" and len(s.files) == 2
    for f in s.files:
        assert (f.why, f.target.java_path) == ("nothing-offered", "")
    assert plan_edits(s, {}).edits == []


def test_a_file_an_underivable_class_also_imports_is_shared(tmp_path):
    other = "src/main/java/com/example/shop/OtherApplication.java"
    root = project(tmp_path / "p", {"ctx.xml": XML})
    (root / other).write_text(app_text(["classpath:ctx.xml"], cls="OtherApplication").replace(
        "package com.example.shop;", "package com.example.other;"), encoding="utf-8")
    s = survey(root, [APP, other], cfg=cfg())
    assert [(f.why, f.deletable) for f in s.files] == [("shared", False)]


def test_an_emptied_import_list_is_the_template_without_imports(tmp_path):
    root = project(tmp_path / "p", {"ctx.xml": XML})
    s, f = _survey(root)
    plan = plan_edits(s, {f.path: Answer(status="ok", files={f.target.java_path: JAVA})})
    data = {e.path: e.data for e in plan.edits}
    assert data[APP].decode() == app_text([])
    assert "ImportResource" not in app_text([]) and SCAN in app_text([])
