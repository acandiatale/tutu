"""A full migration replaces a javax-era JSTL declaration in the same pom by the Jakarta JSTL pair when that pom's
parent chain manages both versions, and leaves it with a line otherwise. Both JSTL jars in one WAR break every JSTL
page at request time; removing in one pom and adding in another left a service or a source module without JSTL."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from sbmig.build import parent_chain
from sbmig.core.config import Config
from sbmig.core.interfaces import RestructureResult
from sbmig.core.jstl import JAKARTA_JSTL, JSTL_FILE, javax_era_jstl
from sbmig.restructure import Restructurer
from sbmig.restructure.pom_editor import PomEditor
from sbmig.restructure.restructurer import _Ctx

from .helpers import all_, dep, dep_keys, make_ws, t
from .test_company_layout import (
    _boot_multi_files,
    _boot_multi_profile,
    _jsp_files,
    _jsp_profile,
    _pom,
    _roles,
)

API, IMPL = JAKARTA_JSTL


@pytest.fixture()
def ccfg(cfg: Config) -> Config:
    """The company layout with role parents, as in test_company_layout."""
    L = cfg.layout
    L.module_dir, L.boot_module, L.comp_module, L.front_module = "", "{name}-boot", "{name}-back", "{name}-front"
    L.boot_as_is = "in-place"
    L.comp_artifact_suffix = "-back"
    return _roles(cfg)


def _chain(monkeypatch, managed: dict[str, str]) -> None:
    facts = parent_chain.ParentChainFacts(roots=["com.company.platform:base-parent:4.0.0"], managed=managed,
                                          properties={}, sources=["t"], poms=1, reaches_boot_bom=True)
    monkeypatch.setattr(parent_chain, "load_parent_chain_facts", lambda cfg: facts)


@pytest.fixture()
def managed(monkeypatch) -> None:
    _chain(monkeypatch, {API: "3.0.2", IMPL: "3.0.1"})


PROFILE = ("    <profiles>\n        <profile>\n            <id>legacy</id>\n            <dependencies>\n"
           + dep("taglibs", "standard", "1.1.2").replace("        <", "                <")
           + "            </dependencies>\n        </profile>\n    </profiles>\n")
MANAGED = ("    <dependencyManagement>\n        <dependencies>\n"
           + dep("javax.servlet", "jstl", "1.2").replace("        <", "            <")
           + "        </dependencies>\n    </dependencyManagement>\n")


def _with_javax_jstl(files: dict[str, str], *, profile: bool = False) -> dict[str, str]:
    pom = files["pom.xml"].replace("    </dependencies>\n",
                                   dep("javax.servlet", "jstl", "${jstl.version}") + "    </dependencies>\n", 1)
    pom = pom.replace("    </properties>\n", "        <jstl.version>1.2</jstl.version>\n    </properties>\n", 1)
    if profile:
        pom = pom.replace("</project>", PROFILE + "</project>")
    return {**files, "pom.xml": pom}


def _events(ws) -> list[dict]:
    path = ws.run_dir / "journal.jsonl"
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    return [r for r in rows if r.get("event") == "jstl_superseded"]


def _scopes(el) -> dict[str, str | None]:
    return {f"{t(d, 'groupId')}:{t(d, 'artifactId')}": t(d, "scope") for d in all_(el, "dependencies/dependency")}


def replaced_line(pom: str, *arts: str) -> str:
    return (f"javax-era JSTL replaced in `{pom}`: {', '.join(f'`{a}`' for a in arts)} by `{API}` and `{IMPL}`")


def left_line(pom: str, *arts: str) -> str:
    return (f"javax-era JSTL left in `{pom}`: {', '.join(f'`{a}`' for a in arts)} (the parent chain does not "
            "manage the version of the Jakarta JSTL: replace it by hand)")


def test_the_list_is_one_file_read_by_both_ways() -> None:
    keys = javax_era_jstl()
    assert "javax.servlet:jstl" in keys and "taglibs:standard" in keys and len(keys) == 10
    assert API not in keys and IMPL not in keys
    rules = (JSTL_FILE.parents[1] / "fwupgrade" / "rules.yml").read_text(encoding="utf-8")
    assert "javax.servlet:jstl" not in rules                     # no second copy in the upgrade's rules
    from sbmig.fwupgrade import pomplan
    assert not hasattr(pomplan, "JSTL_SUPERSEDED")


def test_missing_list_file_gives_no_list(tmp_path: Path) -> None:
    assert javax_era_jstl(tmp_path / "absent.yml") == frozenset()


def test_layout_replaces_in_the_source_module_and_the_profile(tmp_path: Path, ccfg: Config, managed) -> None:
    ws = make_ws(tmp_path, _with_javax_jstl(_jsp_files(), profile=True), "jsp")
    res = Restructurer().apply(ws, _jsp_profile(ws), ccfg, mode="layout")
    assert res.ok, res.error
    back = _pom(ws, "shop-back/pom.xml")
    keys = dep_keys(back)
    assert "javax.servlet:jstl" not in keys and API in keys and IMPL in keys
    assert _scopes(back)[API] is None and _scopes(back)[IMPL] is None
    assert all(t(d, "version") is None for d in all_(back, "dependencies/dependency")
               if f"{t(d, 'groupId')}:{t(d, 'artifactId')}" in JAKARTA_JSTL)
    assert {API, IMPL} <= set(dep_keys(_pom(ws, "shop-boot/pom.xml")))          # JSTL_DEPS as before
    root = _pom(ws, "pom.xml")                                  # the as-is profiles stay in the root pom
    prof = [f"{t(d, 'groupId')}:{t(d, 'artifactId')}" for d in all_(root, "profiles/profile/dependencies/dependency")]
    assert prof == [API, IMPL]
    assert replaced_line("shop-back/pom.xml", "javax.servlet:jstl") in res.manual_followups
    assert replaced_line("pom.xml", "taglibs:standard") in res.manual_followups
    assert sorted((e["pom"], tuple(e["artifacts"]), e["replaced"]) for e in _events(ws)) == [
        ("pom.xml", ("taglibs:standard",), True), ("shop-back/pom.xml", ("javax.servlet:jstl",), True)]
    assert "jstl.version" not in (ws.root / "shop-back/pom.xml").read_text(encoding="utf-8")


def test_the_rule_is_local_no_jstl_page_needed(tmp_path: Path, ccfg: Config, managed) -> None:
    files = _with_javax_jstl(_jsp_files())
    files["src/main/webapp/WEB-INF/jsp/home.jsp"] = "<p>no taglib</p>\n"
    ws = make_ws(tmp_path, files, "jsp")
    res = Restructurer().apply(ws, _jsp_profile(ws), ccfg, mode="layout")
    assert res.ok, res.error
    assert API not in dep_keys(_pom(ws, "shop-boot/pom.xml"))     # no JSTL page: the boot module gets nothing
    assert {API, IMPL} <= set(dep_keys(_pom(ws, "shop-back/pom.xml")))
    assert replaced_line("shop-back/pom.xml", "javax.servlet:jstl") in res.manual_followups


def test_not_managed_leaves_the_declaration_and_says_so(tmp_path: Path, ccfg: Config, monkeypatch) -> None:
    _chain(monkeypatch, {API: "3.0.2"})                          # the implementation is not managed
    ws = make_ws(tmp_path, _with_javax_jstl(_jsp_files()), "jsp")
    res = Restructurer().apply(ws, _jsp_profile(ws), ccfg, mode="layout")
    assert res.ok, res.error
    back = dep_keys(_pom(ws, "shop-back/pom.xml"))
    assert "javax.servlet:jstl" in back and API not in back
    assert left_line("shop-back/pom.xml", "javax.servlet:jstl") in res.manual_followups
    assert [(e["pom"], e["replaced"]) for e in _events(ws)] == [("shop-back/pom.xml", False)]


def test_unknown_chain_leaves_it(tmp_path: Path, ccfg: Config) -> None:   # the autouse fixture: no facts
    ws = make_ws(tmp_path, _with_javax_jstl(_jsp_files()), "jsp")
    res = Restructurer().apply(ws, _jsp_profile(ws), ccfg, mode="layout")
    assert res.ok, res.error
    assert "javax.servlet:jstl" in dep_keys(_pom(ws, "shop-back/pom.xml"))
    assert left_line("shop-back/pom.xml", "javax.servlet:jstl") in res.manual_followups


def _boot_with(jakarta_in_boot: bool) -> dict[str, str]:
    files = _boot_multi_files()
    extra = dep("jakarta.servlet.jsp.jstl", "jakarta.servlet.jsp.jstl-api", "3.0.2") if jakarta_in_boot else ""
    files["shop-boot/pom.xml"] = files["shop-boot/pom.xml"].replace(
        "    </dependencies>\n", extra + "    </dependencies>\n", 1)
    files["shop-api/pom.xml"] = files["shop-api/pom.xml"].replace(
        "    </dependencies>\n", dep("org.apache.taglibs", "taglibs-standard-impl", "1.2.5", "provided")
        + dep("org.apache.taglibs", "taglibs-standard-spec", "1.2.5", "test") + "    </dependencies>\n", 1)
    return files


def test_boot_pom_mode_replaces_where_declared_and_never_names_another_pom(tmp_path: Path, ccfg: Config,
                                                                         managed) -> None:
    ws = make_ws(tmp_path, _boot_with(jakarta_in_boot=True), "boot-multi")
    res = Restructurer().apply(ws, _boot_multi_profile(ws), ccfg, mode="boot_pom")
    assert res.ok, res.error
    api = _pom(ws, "shop-api/pom.xml")
    assert _scopes(api)[API] == _scopes(api)[IMPL] == "provided"    # the widest of provided / test
    assert not any("taglibs" in k for k in dep_keys(api))
    lines = [f for f in res.manual_followups if "javax-era JSTL" in f]
    assert lines == [replaced_line("shop-api/pom.xml", "org.apache.taglibs:taglibs-standard-impl",
                                   "org.apache.taglibs:taglibs-standard-spec")]


def test_a_block_that_already_declares_one_jakarta_artifact_gets_only_the_other(tmp_path: Path, ccfg: Config,
                                                                               managed) -> None:
    files = _boot_multi_files()
    files["shop-api/pom.xml"] = files["shop-api/pom.xml"].replace(
        "    </dependencies>\n", dep("jakarta.servlet.jsp.jstl", "jakarta.servlet.jsp.jstl-api")
        + dep("javax.servlet", "jstl", "1.2") + "    </dependencies>\n", 1)
    ws = make_ws(tmp_path, files, "boot-multi")
    res = Restructurer().apply(ws, _boot_multi_profile(ws), ccfg, mode="boot_pom")
    assert res.ok, res.error
    keys = dep_keys(_pom(ws, "shop-api/pom.xml"))
    assert keys.count(API) == 1 and keys.count(IMPL) == 1 and "javax.servlet:jstl" not in keys


def _direct(ws, ccfg, poms: tuple[str, ...], **kw) -> tuple[dict[str, PomEditor], _Ctx]:
    c = _Ctx(ws, _boot_multi_profile(ws), ccfg, RestructureResult(ok=True), {}, False)
    eds = {p: PomEditor(ws.abs(p)) for p in poms}
    Restructurer(commit=False)._drop_javax_jstl(c, eds, **kw)
    return eds, c


def test_dependency_management_entries_stay(tmp_path: Path, ccfg: Config, managed) -> None:
    files = _boot_with(jakarta_in_boot=False)
    files["pom.xml"] = files["pom.xml"].replace(
        "        </dependencies>\n    </dependencyManagement>\n",
        dep("jstl", "jstl", "1.2").replace("        <", "            <")
        + "        </dependencies>\n    </dependencyManagement>\n", 1)
    ws = make_ws(tmp_path, files, "boot-multi")
    eds, _ = _direct(ws, ccfg, ("pom.xml", "shop-api/pom.xml"))
    assert "<artifactId>jstl</artifactId>" in eds["pom.xml"].to_string()   # management entry left alone
    assert "taglibs-standard-impl" not in eds["shop-api/pom.xml"].to_string()


@pytest.mark.parametrize("why", ["outside", "not-editable"])
def test_poms_outside_the_build_or_the_pass_are_not_touched(tmp_path: Path, ccfg: Config, managed, why: str) -> None:
    ws = make_ws(tmp_path, _boot_with(jakarta_in_boot=False), "boot-multi")
    if why == "outside":
        ws.set_outside_build(["shop-api/pom.xml"])
    editable = {"shop-boot/pom.xml"} if why == "not-editable" else None
    eds, c = _direct(ws, ccfg, ("shop-boot/pom.xml", "shop-api/pom.xml"), editable=editable)
    assert "taglibs-standard-impl" in eds["shop-api/pom.xml"].to_string()
    assert c.result.manual_followups == []
