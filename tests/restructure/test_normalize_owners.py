"""Whose file is it: the normalisation moves a file only for the one module that packages it, a library module's outside
files go to the library, and a kept move never lacks a file the application is wired from."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.restructure import normalize as nz


def _e(module: str, source: str, path: str = "app.properties", kind: str = "resource", **more) -> dict:
    return {"kind": kind, "path": path, "module": module, "source": source, "artifact": f"{module}.jar", **more}


def _files(root: Path, *rels: str) -> None:
    for rel in rels:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(rel, encoding="utf-8")


def test_a_file_two_modules_package_is_moved_into_neither(tmp_path):
    _files(tmp_path, "conf/app.properties")
    listing = {"entries": [_e("admin", "conf/app.properties"), _e("web", "conf/app.properties")]}
    with pytest.raises(nz.Refused, match=r"two modules build from folders outside themselves \(`admin`, `web`\)"):
        nz.plan_normalization(tmp_path, listing, {"admin", "web"})


def test_a_file_the_root_module_packages_too_is_not_moved(tmp_path):
    _files(tmp_path, "conf/app.properties")
    listing = {"entries": [_e("admin", "conf/app.properties"), _e("", "conf/app.properties")]}
    with pytest.raises(nz.Refused, match="is also packaged by"):
        nz.plan_normalization(tmp_path, listing, {"admin"})


def test_two_modules_with_a_file_of_their_own_at_one_path_are_two_modules(tmp_path):
    _files(tmp_path, "conf/a/app.properties", "conf/w/app.properties")
    listing = {"entries": [_e("admin", "conf/a/app.properties"), _e("web", "conf/w/app.properties")]}
    with pytest.raises(nz.Refused, match="two modules"):
        nz.plan_normalization(tmp_path, listing, {"admin", "web"})


def test_a_librarys_outside_file_goes_to_the_library(tmp_path):
    _files(tmp_path, "conf/core.properties")
    listing = {"entries": [_e("core", "conf/core.properties", "core.properties", outer="app",
                              artifact="app-1.0.jar!BOOT-INF/lib/core-1.0.jar")]}
    plan = nz.plan_normalization(tmp_path, listing, {"app", "core"})
    assert (plan.module, plan.artifact) == ("core", "core-1.0.jar")
    assert [(m.op, m.target) for m in plan.moves] == [("move", "core/src/main/resources/core.properties")]


# ------------------------------------------------------------------------------------------------ the wiring
def _web_xml(**more) -> dict:
    return {"entries": [_e("W", "DEV/web.xml", "WEB-INF/web.xml", "descriptor", **more)]}


def _d(path: str, kind: str = "resource", what: str = "lost") -> dict[str, str]:
    return {"what": what, "kind": kind, "path": path, "module": "W"}


NAMES = ["WEB-INF/mvc-servlet.xml", "applicationContext.xml", "spring/*-ctx.xml", "log4j.properties"]


@pytest.mark.parametrize("diff,wired", [
    (_d("a/B.class", "class"), True),
    (_d("WEB-INF/web.xml", "descriptor", "changed"), True),
    (_d("META-INF/application.xml", "page"), True),
    (_d("META-INF/persistence.xml"), True),
    (_d("applicationContext.xml"), True),
    (_d("applicationContext.xml", what="changed"), True),
    (_d("WEB-INF/mvc-servlet.xml", "page"), True),
    (_d("spring/db-ctx.xml"), True),
    (_d("spring/deep/db-ctx.xml"), False),
    (_d("log4j.properties"), True),
    (_d("app.properties", what="changed"), False),
    (_d("logo.png", "page"), False),
    (_d("extra.jar", "deliverable"), False),
])
def test_what_the_application_is_wired_from(diff, wired):
    check = nz.wiring_check(_web_xml(names=NAMES))
    assert check(diff) is wired
    assert nz.few_differences([diff], {diff["kind"]: {"asis": 100}}, 0.1, check) is not wired


def test_an_unread_web_xml_protects_every_xml_file():
    check = nz.wiring_check(_web_xml())
    assert check(_d("any.xml")) and check(_d("WEB-INF/x.xml", "page")) and not check(_d("app.properties"))
    assert not nz.wiring_check({"entries": []})(_d("any.xml"))                    # no web.xml at all
