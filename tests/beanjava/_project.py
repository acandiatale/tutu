"""Helpers that write a small project with a generated application class and Spring XML files."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from sbmig.fwconvert.skeleton import _application_text
from sbmig.fwupgrade.skeleton import application_source
from sbmig.restructure.restructurer import render

# the application class sits in ROOT_PKG; the upgrade's one scans PKG, the package of the generated classes
ROOT_PKG = "com.example.shop"
PKG = "com.example.shop.boot"
APP = "src/main/java/com/example/shop/ShopApplication.java"
RES = "src/main/resources"
NS = ('xmlns="http://www.springframework.org/schema/beans"\n'
      '       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\n'
      '       xmlns:p="http://www.springframework.org/schema/p"\n'
      '       xmlns:c="http://www.springframework.org/schema/c"\n'
      '       xmlns:util="http://www.springframework.org/schema/util"\n'
      '       xmlns:context="http://www.springframework.org/schema/context"\n'
      '       xmlns:tx="http://www.springframework.org/schema/tx"\n'
      '       xsi:schemaLocation="http://www.springframework.org/schema/beans '
      'http://www.springframework.org/schema/beans/spring-beans.xsd"')


def beans(body: str, root_attrs: str = "") -> str:
    """A beans document with the usual namespaces around ``body``."""
    extra = f" {root_attrs}" if root_attrs else ""
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<beans {NS}{extra}>\n{body}</beans>\n'


def app_text(imports: list[str], shape: str = "upgrade", cls: str = "ShopApplication") -> str:
    if shape == "upgrade":
        return application_source(ROOT_PKG, cls, list(imports), war=True, scan_package=PKG)
    if shape == "restructure":
        return render("Application.java.j2", package=ROOT_PKG, class_name=cls, servlet_component_scan=False,
                      servlet_initializer=True, servlet_component_scan_fqcn="", import_resources=list(imports),
                      case_type="spring_legacy")
    if shape == "convert":
        return _application_text(ROOT_PKG, cls, list(imports))
    raise ValueError(shape)


def project(root: Path, xmls: dict[str, str | bytes], imports: list[str] | None = None, *, shape: str = "upgrade",
            java: dict[str, str] | None = None, app: str = APP) -> Path:
    """Write pom.xml, the application class importing ``imports`` and the XML files (paths under RES)."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "pom.xml").write_text("<project/>\n", encoding="utf-8")
    if imports is None:
        imports = [f"classpath:{p}" for p in xmls]
    a = root / app
    a.parent.mkdir(parents=True, exist_ok=True)
    a.write_text(app_text(imports, shape, Path(app).stem), encoding="utf-8")
    for rel, text in xmls.items():
        f = root / RES / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            f.write_bytes(text)
        else:
            f.write_text(text, encoding="utf-8")
    for rel, text in (java or {}).items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    return root


def cfg(max_files: int = 40, max_xml_kb: int = 64) -> SimpleNamespace:
    return SimpleNamespace(beanjava=SimpleNamespace(enabled=True, max_files=max_files, max_xml_kb=max_xml_kb),
                           llm=SimpleNamespace(model="m", max_output_tokens=1000, temperature=0.0))


def xml_path(name: str) -> str:
    return f"{RES}/{name}"


def element(f, name: str):
    """The element of file ``f`` with this name (or tag)."""
    for e in f.elements:
        if name in e.names or e.tag == name:
            return e
    raise KeyError(name)
