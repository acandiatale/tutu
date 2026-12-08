"""pipeline.recarry computes exactly what convert_project computes for the carry on the same tree
(docs/INTERFACES.md "v2.1z-dp", part 3): the carried classes and their bytes, the left rows and their counts, the
context files, the imports, the libraries and every skeleton file. It writes only under its scratch folder, which it
creates and removes, and the withheld classes are left before the refers-to-left closure."""
from __future__ import annotations

import io
import os
import zipfile
from collections import Counter
from pathlib import Path

import pytest

from sbmig.fwconvert import pipeline
from sbmig.fwconvert.carry import count_key
from sbmig.fwconvert.model import ConvertOptions
from sbmig.fwconvert.pipeline import convert_project, recarry
from sbmig.fwconvert.rules import load_rules

REPO = Path(__file__).resolve().parents[2]
RULES = load_rules("Example", {"naming": {"package_root": "com.example.shop", "domains": [], "default_domain": ""}})
FIXTURES = ("fw-convert-basic", "fw-convert-beans")


def _fw(g: str, a: str) -> bool:
    return a == "example-fw-core"


def framework_repo(root: Path) -> Path:
    """A local repository holding a stand-in example-fw-core 1.0.0 jar, so that framework types go by package."""
    jar = root / "com/example/fw/example-fw-core/1.0.0/example-fw-core-1.0.0.jar"
    jar.parent.mkdir(parents=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name in ("com/example/fw/core/FwResult.class", "com/example/fw/core/FwStrings.class",
                     "com/example/fw/activity/ExampleMyBatisSearch.class"):
            z.writestr(name, b"\xca\xfe\xba\xbe")
    jar.write_bytes(buf.getvalue())
    return root


def options(repo: Path, **kw) -> ConvertOptions:
    base = {"source_name": "shop-app", "override": "shopApp", "group_id": "com.example.shop", "boot_version": "4.1.0",
            "versions": {"org.mybatis.spring.boot:mybatis-spring-boot-starter": "3.0.4"},
            "jdbc_drivers": {"h2": "com.h2database:h2"}, "carry_own": True, "framework_match": _fw,
            "local_repo": str(repo)}
    base.update(kw)
    return ConvertOptions(**base)


def _files_of(own_or_ctx) -> dict[str, bytes]:
    out = {}
    for f in own_or_ctx.files:
        data = getattr(f, "data", None)
        out[f.path] = bytes(data) if isinstance(data, (bytes, bytearray)) else f.text.encode("utf-8")
    return out


def _tree(root: Path) -> dict[str, bytes]:
    out = {}
    for cur, _dirs, files in os.walk(root):
        for f in files:
            p = Path(cur) / f
            out[p.relative_to(root).as_posix()] = p.read_bytes()
    return out


@pytest.mark.parametrize("by_package", [False, True])
@pytest.mark.parametrize("name", FIXTURES)
def test_recarry_equals_the_carry_of_a_real_conversion(tmp_path, name, by_package):
    src = REPO / "fixtures/projects" / name
    repo = framework_repo(tmp_path / "repo") if by_package else tmp_path / "no-repo"
    opts = options(repo)
    out = tmp_path / "out"
    real = convert_project(src, out, RULES, opts)
    before = _tree(src)
    rec = recarry(src, RULES, opts, scratch=tmp_path / "scratch")
    assert rec.errors == []
    assert not (tmp_path / "scratch").exists()
    assert _tree(src) == before
    got, want = rec.result, real
    assert got.identity == want.identity
    assert got.framework_types.packages == want.framework_types.packages
    assert got.framework_types.by_name == want.framework_types.by_name == (not by_package)
    assert got.own.carried == want.own.carried
    assert got.own.left == want.own.left
    assert got.own.rows == want.own.rows
    assert got.own.stereotyped == want.own.stereotyped
    assert got.own.left_beans == want.own.left_beans
    assert got.own.jars == want.own.jars
    assert got.own.deps == want.own.deps and got.own.libraries == want.own.libraries
    assert _files_of(got.own) == _files_of(want.own)
    assert _files_of(got.context) == _files_of(want.context)
    assert got.context.rows == want.context.rows
    assert got.context.counts == want.context.counts
    assert got.context.imports == want.context.imports
    assert got.context.datasource_kept == want.context.datasource_kept
    assert Counter(count_key(r) for r in got.own.rows + got.context.rows) == \
        Counter(count_key(r) for r in want.own.rows + want.context.rows)
    # every carried file and every skeleton file is in the real output with the same bytes
    tree = _tree(out)
    for path, data in {**_files_of(got.own), **_files_of(got.context)}.items():
        assert tree[path] == data, path
    assert {f.path: f.text.encode("utf-8") for f in rec.skeleton} == \
        {f.path: tree[f.path] for f in rec.skeleton}
    assert rec.boot_module == want.identity.modules.boot
    # taken = what the real conversion wrote before the carry (generated files, page controllers, copied files)
    carried = set(_files_of(want.own)) | set(_files_of(want.context))
    assert rec.taken == {p for p in tree if p not in carried}


def test_the_beans_fixture_has_something_to_port(tmp_path):
    rec = recarry(REPO / "fixtures/projects/fw-convert-beans", RULES, options(framework_repo(tmp_path / "repo")),
                  scratch=tmp_path / "s")
    rows = {r.name: r.why for r in rec.result.own.rows}
    assert rows["com.example.shop.support.MaskingService"] == "uses-framework"
    assert rows["com.example.shop.support.ReportPrinter"] == "refers-to-left"
    assert rec.result.framework_types.jar_files == [
        str(tmp_path / "repo/com/example/fw/example-fw-core/1.0.0/example-fw-core-1.0.0.jar")]


def test_withheld_leaves_the_class_before_the_closure_and_its_beans_follow(tmp_path):
    src = REPO / "fixtures/projects/fw-convert-beans"
    opts = options(framework_repo(tmp_path / "repo"))
    plain = recarry(src, RULES, opts, scratch=tmp_path / "a")
    held = recarry(src, RULES, opts, scratch=tmp_path / "b",
                   withheld={"com.example.shop.support.MoneyFormatter": "port-failed",
                             "com.example.shop.support.Unknown": "port-failed"})
    assert plain.errors == held.errors == []
    name = "com.example.shop.support.MoneyFormatter"
    assert name in plain.result.own.carried and name not in held.result.own.carried
    row = held.result.own.left[name]
    assert (row.why, row.file) == ("port-failed", "src/main/java/com/example/shop/support/MoneyFormatter.java")
    # the closure follows: a class that refers to it is left too, with refers-to-left
    users = {n for n, r in held.result.own.left.items() if r.why == "refers-to-left" and r.ref == name}
    assert users == {n for n in plain.result.own.carried if n not in held.result.own.carried} - {name}
    # and the context carry follows: the bean that holds it as an inner bean belongs to a class that is left now
    calc = "com.example.shop.support.OrderCalculator"
    assert held.result.own.left[calc].ref == name
    beans = [(r.name, r.why) for r in held.result.context.rows if r.cls == calc]
    assert beans == [("orderCalculator", "class-left")]
    assert not [r for r in plain.result.context.rows if r.cls == calc]


def test_an_unknown_why_becomes_port_failed_and_an_empty_withheld_changes_nothing(tmp_path):
    src = REPO / "fixtures/projects/fw-convert-beans"
    opts = options(tmp_path / "none")
    a = recarry(src, RULES, opts, scratch=tmp_path / "a", withheld={})
    b = recarry(src, RULES, opts, scratch=tmp_path / "b", withheld=None)
    c = recarry(src, RULES, opts, scratch=tmp_path / "c",
                withheld={"com.example.shop.util.PriceUtil": "something-else"})
    assert a.result.own.rows == b.result.own.rows and _files_of(a.result.context) == _files_of(b.result.context)
    assert c.result.own.left["com.example.shop.util.PriceUtil"].why == "port-failed"


def test_a_scratch_folder_that_exists_is_refused_and_left_alone(tmp_path):
    scratch = tmp_path / "s"
    scratch.mkdir()
    (scratch / "keep.txt").write_text("x")
    rec = recarry(REPO / "fixtures/projects/fw-convert-beans", RULES, options(tmp_path / "none"), scratch=scratch)
    assert rec.errors == ["recarry: the scratch folder exists already"] and rec.result.own is None
    assert (scratch / "keep.txt").read_text() == "x"


def test_a_switched_off_carry_or_a_plain_tree_is_an_error_and_the_scratch_is_gone(tmp_path):
    src = REPO / "fixtures/projects/fw-convert-beans"
    off = recarry(src, RULES, options(tmp_path / "none", carry_own=False), scratch=tmp_path / "a")
    plain_tree = tmp_path / "plain"
    (plain_tree / "src/main/java/a").mkdir(parents=True)
    (plain_tree / "src/main/java/a/A.java").write_text("package a; class A {}")
    plain = recarry(plain_tree, RULES, options(tmp_path / "none"), scratch=tmp_path / "b")
    assert off.errors and off.result.own is None
    assert plain.errors == ["recarry: nothing to convert in the tree"]
    assert not (tmp_path / "a").exists() and not (tmp_path / "b").exists()


def test_recarry_never_raises_and_removes_its_scratch(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("bug")
    monkeypatch.setattr(pipeline, "_stages", boom)
    rec = recarry(REPO / "fixtures/projects/fw-convert-beans", RULES, options(tmp_path / "none"),
                  scratch=tmp_path / "s")
    assert rec.errors == ["recarry: stopped (RuntimeError: bug)"] and rec.result.own is None
    assert not (tmp_path / "s").exists()


def test_a_raising_carry_is_a_recarry_error(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("bug")
    monkeypatch.setattr("sbmig.fwconvert.owncarry.carry_own", boom)
    rec = recarry(REPO / "fixtures/projects/fw-convert-beans", RULES, options(tmp_path / "none"),
                  scratch=tmp_path / "s")
    assert rec.errors == ["carry: own classes were not carried (RuntimeError: bug)"] and rec.result.own is None
