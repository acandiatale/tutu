"""v2.1z-fv part B: the restructure reads a module's main sources from the folder its pom names
(`<sourceDirectory>`), not only from `src/main/java`."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.analyze.analyzer import analyze_project
from sbmig.core.config import Config
from sbmig.restructure import Restructurer

from .helpers import HEAD, dep, java, make_ws
from .test_company_layout import ccfg  # noqa: F401

BOOT_PARENT = ("    <parent>\n        <groupId>org.springframework.boot</groupId>\n"
               "        <artifactId>spring-boot-starter-parent</artifactId>\n        <version>2.7.18</version>\n"
               "    </parent>\n")
APP = java("com.example.shop", "ShopApplication", "@SpringBootApplication(exclude = Object.class)",
           "    public static void main(String[] a) { SpringApplication.run(ShopApplication.class, a); }",
           "import org.springframework.boot.SpringApplication;\n"
           "import org.springframework.boot.autoconfigure.SpringBootApplication;\n")


def _pom(deps: str, sd: str | None, *, parent: str = "", packaging: str = "jar") -> str:
    build = f"    <build>\n        <sourceDirectory>{sd}</sourceDirectory>\n    </build>\n" if sd else ""
    return (HEAD + parent + "    <groupId>com.example</groupId>\n    <artifactId>shop</artifactId>\n"
            f"    <version>1.0.0</version>\n    <packaging>{packaging}</packaging>\n    <dependencies>\n{deps}"
            f"    </dependencies>\n{build}</project>\n")


def _run(tmp_path: Path, cfg: Config, files: dict[str, str], name: str, mode: str = "layout"):
    ws = make_ws(tmp_path, files, name)
    prof = analyze_project(ws, cfg)
    res = Restructurer().apply(ws, prof, cfg, mode=mode)
    assert res.ok, res.error
    return ws, res


def _java(ws) -> list[str]:
    return sorted(p.relative_to(ws.root).as_posix() for p in ws.root.rglob("*.java"))


def _boot_files(sd: str, declared: str | None) -> dict[str, str]:
    return {
        "pom.xml": _pom(dep("org.springframework.boot", "spring-boot-starter-web"), declared, parent=BOOT_PARENT),
        f"{sd}/com/example/shop/ShopApplication.java": APP,
        f"{sd}/com/example/shop/Starter.java": java("com.example.shop", "Starter", "",
                                                    "    Class<?> app = ShopApplication.class;"),
        f"{sd}/com/example/shop/WarEntry.java": java("com.example.shop", "WarEntry").replace(
            "class WarEntry", "class WarEntry extends SpringBootServletInitializer"),
        f"{sd}/com/example/shop/web/HomeController.java": java(
            "com.example.shop.web", "HomeController", "@org.springframework.stereotype.Controller",
            '    String p(javax.servlet.ServletContext c) { return c.getRealPath("/a"); }'),
        f"{sd}/org/other/Far.java": java("org.other", "Far"),
        "src/main/resources/application.properties": "server.port=81\n",
        "src/main/resources/static/a.css": "a{}\n",
    }


@pytest.mark.parametrize("folder, declared", [
    ("source", "source"), ("source", "${project.basedir}/source"), ("src", "src"), ("src/main/java", "src/main")])
def test_boot_app_keeps_its_own_start_class(tmp_path: Path, ccfg: Config, folder: str, declared: str) -> None:  # noqa: F811
    """The split moves the project's start class, its users and the WAR entry; no second Application is generated."""
    _, plain = _run(tmp_path / "a", ccfg, _boot_files("src/main/java", None), "plain", "boot_pom")
    ws, res = _run(tmp_path / "b", ccfg, _boot_files(folder, declared), "custom", "boot_pom")
    assert _java(ws) == sorted([
        f"shop-back/{folder}/com/example/shop/web/HomeController.java", f"shop-back/{folder}/org/other/Far.java",
        "shop-boot/src/main/java/com/example/shop/ShopApplication.java",
        "shop-boot/src/main/java/com/example/shop/Starter.java",
        "shop-boot/src/main/java/com/example/shop/WarEntry.java"])
    # the same hand-over lines as the default folder: the users, the packages out of the scan, the file paths
    assert [x.replace(f"/{folder}/", "/src/main/java/") for x in res.manual_followups] == plain.manual_followups
    assert any("does not reach 1 package(s)" in x and "org.other" in x for x in res.manual_followups)
    assert any("read web files by a file path" in x for x in res.manual_followups)
    assert not any("not found in" in n for n in res.notes)


def test_a_class_left_in_an_uncompiled_default_folder_does_not_stop_the_step(tmp_path: Path, ccfg: Config) -> None:  # noqa: F811
    """`src/main/java` beside the declared folder is read second; its copy of a moved class stays where it is."""
    files = _boot_files("source", "source")
    for name in ("ShopApplication", "Starter", "WarEntry"):
        files[f"src/main/java/com/example/shop/{name}.java"] = files[f"source/com/example/shop/{name}.java"] + "// old\n"
    ws, _ = _run(tmp_path, ccfg, files, "two", "boot_pom")
    for name in ("ShopApplication", "Starter", "WarEntry"):
        assert "// old" not in ws.read(f"shop-boot/src/main/java/com/example/shop/{name}.java")
        assert "// old" in ws.read(f"shop-back/src/main/java/com/example/shop/{name}.java")


def _legacy_files(sd: str, declared: str | None) -> dict[str, str]:
    deps = (dep("org.springframework", "spring-webmvc", "5.3.39")
            + dep("javax.servlet", "javax.servlet-api", "3.1.0", "provided"))
    web = ('<web-app xmlns="http://xmlns.jcp.org/xml/ns/javaee" version="3.1"><filter><filter-name>deco</filter-name>'
           "<filter-class>com.example.shop.web.DecoFilter</filter-class></filter><filter-mapping>"
           "<filter-name>deco</filter-name><url-pattern>*.do</url-pattern></filter-mapping></web-app>")
    return {
        "pom.xml": _pom(deps, declared, packaging="war"),
        f"{sd}/com/example/shop/Application.java": java("com.example.shop", "Application"),
        f"{sd}/com/example/shop/WebXmlRegistrations.java": java("com.example.shop", "WebXmlRegistrations"),
        f"{sd}/com/example/shop/KeepResponseOpenAfterForward.java": java("com.example.shop",
                                                                          "KeepResponseOpenAfterForward"),
        f"{sd}/com/example/shop/WebConfig.java": java("com.example.shop", "WebConfig", "@EnableWebMvc"),
        f"{sd}/com/example/shop/Init.java": java("com.example.shop", "Init").replace(
            "class Init", "class Init implements WebApplicationInitializer"),
        f"{sd}/com/example/shop/web/DecoFilter.java": java("com.example.shop.web", "DecoFilter").replace(
            "class DecoFilter", "class DecoFilter implements javax.servlet.Filter"),
        "src/main/webapp/WEB-INF/web.xml": web,
        "src/main/webapp/index.html": "<html/>\n",
    }


@pytest.mark.parametrize("folder, declared", [("source", "source"), ("src/main/java", "src/main")])
def test_legacy_project_same_lines_and_no_class_twice(tmp_path: Path, ccfg: Config, folder: str, declared: str) -> None:  # noqa: F811
    _, plain = _run(tmp_path / "a", ccfg, _legacy_files("src/main/java", None), "plain")
    ws, res = _run(tmp_path / "b", ccfg, _legacy_files(folder, declared), "custom")
    assert [x.replace(f"/{folder}/", "/src/main/java/") for x in res.manual_followups] == plain.manual_followups
    assert any(x.startswith("com.example.shop.Init is a WebApplicationInitializer") for x in res.manual_followups)
    assert res.conversion_facts["enable_web_mvc"] == ["com.example.shop.WebConfig"]
    boot = [p for p in _java(ws) if p.startswith("shop-boot/")]
    assert boot == ["shop-boot/src/main/java/com/example/shop/BootApplication.java",
                    "shop-boot/src/main/java/com/example/shop/SbmigKeepResponseOpenAfterForward.java",
                    "shop-boot/src/main/java/com/example/shop/SbmigWebXmlRegistrations.java"]


def test_source_folder_inherited_from_the_project_parent(tmp_path: Path, ccfg: Config) -> None:  # noqa: F811
    """`_java_dirs` follows the poms of the project as Maven does, and an unusable value is the default folder."""
    from sbmig.core.interfaces import RestructureResult
    from sbmig.restructure.restructurer import _Ctx

    child = (HEAD + "    <parent>\n        <groupId>com.example</groupId>\n        <artifactId>shop</artifactId>\n"
             "        <version>1.0.0</version>\n    </parent>\n    <artifactId>{a}</artifactId>\n{b}</project>\n")
    own = "    <build>\n        <sourceDirectory>{}</sourceDirectory>\n    </build>\n"
    ws = make_ws(tmp_path, {
        "pom.xml": _pom("", "source", packaging="pom"), "a/pom.xml": child.format(a="a", b=""),
        "b/pom.xml": child.format(a="b", b=own.format("java")), "c/pom.xml": child.format(a="c", b=own.format("${x}/j")),
        "d/pom.xml": child.format(a="d", b=own.format("../out")), "b/src/main/java/A.java": "class A {}\n"}, "inh")
    c = _Ctx(ws, analyze_project(ws, ccfg), ccfg, RestructureResult(ok=True), {})
    dirs = Restructurer(commit=False)._java_dirs
    assert dirs(c, "a") == ["a/source"] and dirs(c, "b") == ["b/java", "b/src/main/java"]
    assert dirs(c, "c") == ["c/src/main/java"] and dirs(c, "d") == ["d/src/main/java"]
    assert dirs(c, "") == ["source"] and dirs(c, "none") == ["none/src/main/java"]
