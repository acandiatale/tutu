"""Web roots of the tree (docs/INTERFACES.md "v2.1z-dq", part 3): only when no listed web root holds a file the copy
would copy, a folder with a WEB-INF child is a web root for the whole conversion, exact by its path; a tree whose web
root is listed converts as before."""
from __future__ import annotations

import dataclasses
import hashlib
import os
import shutil

import pytest
from test_chain import OVERLAY, _project

from sbmig.fwconvert import pipeline
from sbmig.fwconvert.frontcopy import DETECTED_KEY, copy_order, target_rel
from sbmig.fwconvert.model import ConvertOptions
from sbmig.fwconvert.pipeline import convert_project, listed_front, recarry, run_rules, web_roots
from sbmig.fwconvert.rules import load_rules
from sbmig.fwconvert.skeleton import MYBATIS_STARTER

RULES = load_rules("Example", OVERLAY)
OPTIONS = ConvertOptions(source_name="sample-shop-clean.zip", domain="d1", boot_version="4.1.0",
                         versions={MYBATIS_STARTER: "4.1.0"})
STATIC = "shopProject-boot/src/main/webapp/WEB-INF/static/shopProject"
TOP = "lands at the top of the static folder"


def _digest(root) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def _mkdirs(root, *rels):
    for rel in rels:
        (root / rel).mkdir(parents=True, exist_ok=True)
    return root


def _write(root, files: dict[str, str]):
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def _moved(tmp_path, to: str):
    """The chain project with its listed web root moved to ``to`` (no listed root left)."""
    src = tmp_path / "src"
    _project(src)
    (src / to).parent.mkdir(parents=True, exist_ok=True)
    (src / "WebContent").rename(src / to)
    return src


def _convert(src, tmp_path, tag: str = "out"):
    """Converts and checks that recarry's copy plan takes the targets the copy wrote."""
    out = tmp_path / tag
    res = convert_project(src, out, RULES, OPTIONS)
    assert res.converted
    rec = recarry(src, RULES, dataclasses.replace(OPTIONS, carry_own=True), scratch=tmp_path / f"{tag}-scratch")
    assert rec.errors == []
    front = {t for t in rec.taken if t.startswith(STATIC + "/")}
    assert front == {p.relative_to(out).as_posix() for p in (out / STATIC).rglob("*") if p.is_file()}
    return out, res


def _result(res):
    return (res.counts, res.errors, res.skipped, res.unexposed, [(q.component, q.reason) for q in res.queue])


# ---- 찾기 ----------------------------------------------------------------------------------


def test_web_roots_finds_folder_paths_holding_web_inf(tmp_path):
    _mkdirs(tmp_path, "WEB-INF", "DEV/public_html/WEB-INF", "x/Docs/web-inf", "y/docs/WEB-INF",
            "target/site/WEB-INF", "node_modules/m/WEB-INF", "z/plain")
    assert web_roots(tmp_path) == ["DEV/public_html", "x/Docs", "y/docs"]
    assert web_roots(tmp_path / "missing") == []


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symlinks")
def test_web_roots_does_not_follow_links(tmp_path):
    _mkdirs(tmp_path, "real/site/WEB-INF")
    os.symlink(tmp_path / "real/site", tmp_path / "linked")
    _mkdirs(tmp_path / "t", "a")
    os.symlink(tmp_path / "real/site/WEB-INF", tmp_path / "t/a/WEB-INF")
    assert web_roots(tmp_path) == ["real/site"]
    assert web_roots(tmp_path / "t") == []


def test_detection_is_a_fallback(tmp_path):
    # a listed root with a page: the rules are the ones received
    _write(tmp_path, {"src/main/webapp/index.jsp": "<p/>", "docs/demo/WEB-INF/web.xml": "<web-app/>"})
    assert listed_front(tmp_path, RULES) and run_rules(tmp_path, RULES, OPTIONS) is RULES
    # a listed root that holds only web.xml and a static file inside WEB-INF: detection is on, by path
    other = _write(tmp_path / "o", {"APP/WEB/src/main/webapp/WEB-INF/web.xml": "<web-app/>",
                                    "APP/WEB/src/main/webapp/WEB-INF/x.css": "a{}",
                                    "DEV/public_html/WEB-INF/jsp/a.jsp": "<p/>",
                                    "DEV/webapp_old/WEB-INF/b.jsp": "<p/>"})
    assert not listed_front(other, RULES)
    derived = run_rules(other, RULES, OPTIONS)
    # a folder named like a listed root is a listed root already and is not added
    assert derived.strs(DETECTED_KEY) == ["DEV/public_html", "DEV/webapp_old"]
    assert derived.strs("files.webapp_roots") == RULES.strs("files.webapp_roots") == ["WebContent", "webapp"]
    assert derived.name == RULES.name and derived.get("naming") == RULES.get("naming")


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symlinks")
def test_the_fallback_check_does_not_follow_links(tmp_path):
    _write(tmp_path / "elsewhere", {"index.jsp": "<p/>"})
    _mkdirs(tmp_path / "t", "src/main/webapp")
    os.symlink(tmp_path / "elsewhere/index.jsp", tmp_path / "t/src/main/webapp/index.jsp")
    assert not listed_front(tmp_path / "t", RULES)


# ---- 적힌 웹 루트가 있으면 그대로 --------------------------------------------------------------


def _backup(root, base: str) -> None:
    _write(root, {f"{base}/WEB-INF/jsp/shop/item-list.jsp": "<html>OLD-BACKUP items</html>\n",
                  f"{base}/WEB-INF/jsp/shop/retired.jsp": "<html>OLD-BACKUP retired</html>\n",
                  f"{base}/css/shop.css": "/* OLD-BACKUP */\n"})


def _no_detection(monkeypatch, src, out):
    with monkeypatch.context() as m:
        m.setattr(pipeline, "web_roots", lambda root: [])
        return convert_project(src, out, RULES, OPTIONS)


def test_a_backup_web_root_beside_a_listed_one_changes_nothing(tmp_path, monkeypatch):
    src = tmp_path / "src"
    _project(src)
    _backup(src, "ARCHIVE/WebContent_old")
    res = convert_project(src, tmp_path / "on", RULES, OPTIONS)
    off = _no_detection(monkeypatch, src, tmp_path / "off")
    assert _digest(tmp_path / "on") == _digest(tmp_path / "off") and _result(res) == _result(off)
    # the result of before: the backup files land at the top by file name
    assert f"ARCHIVE/WebContent_old/css/shop.css: {TOP}; no resource handler serves it" in res.skipped
    assert (tmp_path / "on" / STATIC / "shop/item-list.jsp").read_text() == "<html><body>items</body></html>\n"


@pytest.mark.parametrize("extra", [
    {"docs/demo/WEB-INF/web.xml": "<web-app/>\n", "WebContent/demo/inc.jsp": "<p>inc</p>\n",
     "WebContent/demo/demo.css": "body{}\n",
     "WebContent/WEB-INF/jsp/shop/demo-page.jsp": '<%@ include file="/demo/inc.jsp" %>\n'},
    {"src/main/resources/META-INF/resources/WEB-INF/jsp/shop/extra.jsp": "<p>extra</p>\n"}],
    ids=["v8-extra-webinf", "v9-servlet3"])
def test_reviewer_variants_with_a_listed_root_convert_as_before(tmp_path, monkeypatch, extra):
    src = _write(tmp_path / "src", extra)
    _project(src)
    res = convert_project(src, tmp_path / "on", RULES, OPTIONS)
    off = _no_detection(monkeypatch, src, tmp_path / "off")
    assert _digest(tmp_path / "on") == _digest(tmp_path / "off") and _result(res) == _result(off)


# ---- 찾아낸 웹 루트는 경로로 ----------------------------------------------------------------


@pytest.mark.parametrize("name", ["public_html", "Web", "DEV/public_html"])
def test_a_moved_web_root_converts_to_the_same_bytes(tmp_path, name):
    base = tmp_path / "base"
    _project(base)
    r1 = convert_project(base, tmp_path / "o1", RULES, OPTIONS)
    other = tmp_path / "other"
    other.mkdir()
    src = _moved(other, name)
    _out, r2 = _convert(src, other, "o2")
    assert r1.converted and r2.converted
    assert _digest(tmp_path / "o1") == _digest(other / "o2") and _result(r1) == _result(r2)


def test_without_web_inf_pages_land_at_the_top_and_with_it_they_do_not(tmp_path):
    src = _moved(tmp_path, "public_html")
    shutil.rmtree(src / "public_html/WEB-INF")
    (src / "public_html/css").rename(src / "public_html/style")
    res = convert_project(src, tmp_path / "o1", RULES, OPTIONS)
    assert any(TOP in s for s in res.skipped)
    (src / "public_html/WEB-INF").mkdir()
    _out, res = _convert(src, tmp_path, "o2")
    assert not any(TOP in s for s in res.skipped)


def test_a_same_named_folder_elsewhere_is_not_a_root(tmp_path):
    src = _moved(tmp_path, "DEV/public_html")
    _write(src, {"docs/public_html/readme.css": "x{}\n"})
    out, res = _convert(src, tmp_path)
    assert (out / STATIC / "readme.css").is_file() and (out / STATIC / "css/shop.css").is_file()
    assert f"docs/public_html/readme.css: {TOP}; no resource handler serves it" in res.skipped


def test_a_detected_name_inside_another_root_is_not_a_root(tmp_path):
    src = _moved(tmp_path, "DEV/public_html")
    _write(src, {"x/demo/WEB-INF/web.xml": "<web-app/>\n", "DEV/public_html/demo/inc.jsp": "<p>inc</p>\n",
                 "DEV/public_html/WEB-INF/jsp/shop/demo-page.jsp": '<%@ include file="/demo/inc.jsp" %>\n'})
    out, res = _convert(src, tmp_path)
    assert (out / STATIC / "demo/inc.jsp").is_file()
    page = (out / STATIC / "shop/demo-page.jsp").read_text()
    assert page == '<%@ include file="/WEB-INF/static/shopProject/demo/inc.jsp" %>\n'
    assert not [q for q in res.queue if "/demo/inc.jsp" in q.reason]


def test_a_nested_web_inf_is_content_of_the_outer_root(tmp_path):
    src = _moved(tmp_path, "DEV/public_html")
    _write(src, {"DEV/public_html/admin/WEB-INF/web.xml": "<web-app/>\n",
                 "DEV/public_html/admin/WEB-INF/jsp/shop/item-list.jsp": "<p>admin items</p>\n",
                 "DEV/public_html/admin/WEB-INF/admin.css": "a{}\n",
                 "DEV/public_html/admin/index.jsp": "<p>admin</p>\n",
                 "DEV/public_html/admin/style/admin.css": "s{}\n"})
    assert run_rules(src, RULES, OPTIONS).strs(DETECTED_KEY) == ["DEV/public_html"]
    out, res = _convert(src, tmp_path)
    # the outermost root decides: the inner folder's files keep their paths under it
    for rel in ("admin/index.jsp", "admin/style/admin.css", "admin/WEB-INF/jsp/shop/item-list.jsp",
                "shop/item-list.jsp", "css/shop.css"):
        assert (out / STATIC / rel).is_file(), rel
    assert (out / STATIC / "shop/item-list.jsp").read_text() == "<html><body>items</body></html>\n"
    assert not [e for e in res.errors if "same target" in e]
    # a static file inside any WEB-INF is still refused
    assert not (out / STATIC / "admin/WEB-INF/admin.css").exists()
    assert "DEV/public_html/admin/WEB-INF/admin.css: a static file inside WEB-INF, not copied (refused on purpose)" \
        in res.skipped


def test_siblings_and_string_prefixes_stay_separate_roots(tmp_path):
    _mkdirs(tmp_path, "DEV/a/WEB-INF", "DEV/b/WEB-INF", "DEV/public_html/WEB-INF", "DEV/public_html2/WEB-INF",
            "DEV/public_html/x/y/WEB-INF")
    assert run_rules(tmp_path, RULES, OPTIONS).strs(DETECTED_KEY) == [
        "DEV/a", "DEV/b", "DEV/public_html", "DEV/public_html2"]


def test_servlet3_resources_without_a_listed_root(tmp_path):
    src = tmp_path / "src"
    _project(src)
    shutil.rmtree(src / "WebContent")
    _write(src, {"src/main/resources/META-INF/resources/WEB-INF/jsp/shop/extra.jsp": "<p>extra</p>\n",
                 "src/main/resources/css/x.css": "x{}\n"})
    derived = run_rules(src, RULES, OPTIONS)
    assert derived.strs(DETECTED_KEY) == ["src/main/resources/META-INF/resources"]
    assert target_rel("src/main/resources/css/x.css", derived) == "x.css"
    out, res = _convert(src, tmp_path)
    assert (out / STATIC / "shop/extra.jsp").is_file() and (out / STATIC / "x.css").is_file()
    assert f"src/main/resources/css/x.css: {TOP}; no resource handler serves it" in res.skipped


def test_between_two_detected_roots_the_fuller_one_wins(tmp_path):
    src = _moved(tmp_path, "DEV/public_html")
    _backup(src, "DEV/backup/public_html")          # fewer files, sorts first
    out, res = _convert(src, tmp_path)
    assert (out / STATIC / "shop/item-list.jsp").read_text() == "<html><body>items</body></html>\n"
    assert (out / STATIC / "css/shop.css").read_text() == "body { margin: 0 }\n"
    holders = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file() and b"OLD-BACKUP" in p.read_bytes()}
    assert holders == {f"{STATIC}/shop/retired.jsp"}
    assert sorted(e.split(":", 1)[0] for e in res.errors if "same target" in e) == [
        "DEV/backup/public_html/WEB-INF/jsp/shop/item-list.jsp", "DEV/backup/public_html/css/shop.css"]


def test_copy_order(tmp_path):
    names = ["b/x.css", "WebContent/a.css", "a/WebContent/z.css"]
    assert copy_order(names, RULES) == names
    derived = run_rules(_mkdirs(tmp_path, "p/site/WEB-INF", "q/site/WEB-INF"), RULES, OPTIONS)
    assert copy_order(["p/site/a.css", "q/site/a.css", "q/site/b.css", "r/site/c.css", "loose.css"], derived) == \
        ["r/site/c.css", "loose.css", "q/site/a.css", "q/site/b.css", "p/site/a.css"]


@pytest.mark.parametrize("fixture", ["company-outside-sources", "fw-convert-outside"])
def test_the_outside_fixtures_keep_detection(fixture):
    root = pipeline.Path(__file__).resolve().parents[2] / "fixtures/projects" / fixture
    assert not listed_front(root, RULES)
    assert run_rules(root, RULES, OPTIONS).strs(DETECTED_KEY) == ["DEV/public_html"]


def test_a_bigger_backup_named_detected_root_loses(tmp_path):
    src = _moved(tmp_path, "DEV/public_html")
    shutil.copytree(src / "DEV/public_html", src / "DEV/public_html_bak")
    for p in (src / "DEV/public_html_bak").rglob("*"):
        if p.is_file() and p.suffix in (".jsp", ".css", ".js"):
            p.write_text("OLD-BACKUP\n", encoding="utf-8")
    _write(src, {f"DEV/public_html_bak/extra{i}.css": "OLD-BACKUP\n" for i in range(5)})
    out, res = _convert(src, tmp_path)
    assert (out / STATIC / "shop/item-list.jsp").read_text() == "<html><body>items</body></html>\n"
    assert (out / STATIC / "css/shop.css").read_text() == "body { margin: 0 }\n"
    losers = {e.split(":", 1)[0] for e in res.errors if "same target" in e}
    assert losers and all(x.startswith("DEV/public_html_bak/") for x in losers)
