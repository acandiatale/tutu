"""Hostile input for every scanner of sbmig/fwconvert/port.py and the two skeleton edits (docs/INTERFACES.md
"v2.1z-dp", part 3): a 4 MB line, 100,000 nested or unclosed tokens, a path with "..", a symbolic link to a file
outside, a folder where a file is expected and invalid UTF-8. Each case ends inside a time bound, raises nothing and
reads nothing outside its root."""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest
from test_port_view import CLEAN_MASK, HELPER, MASK, snapshot
from test_recarry import REPO, RULES, framework_repo, options

from sbmig.fwconvert import port
from sbmig.fwconvert.inventory import MAX_JAVA_BYTES
from sbmig.fwconvert.pipeline import recarry
from sbmig.fwconvert.skeleton import import_resource_edit, overriding_edit

BOUND = 10.0                            # seconds; every case here takes well under one second when linear
BIG = MAX_JAVA_BYTES - 4096             # one line just under the source cap


def timed(fn, *args, **kw):
    t = time.monotonic()
    out = fn(*args, **kw)
    assert time.monotonic() - t < BOUND
    return out


def setup(tmp_path: Path):
    view = tmp_path / "view"
    shutil.copytree(REPO / "fixtures/projects/fw-convert-beans", view)
    first = recarry(view, RULES, options(framework_repo(tmp_path / "repo")), scratch=tmp_path / "s")
    assert first.errors == []
    v = port.View(view, first)
    cands = {c.name: c for c in port.candidates(view, first)}
    return view, first, v, cands


@pytest.mark.parametrize("text", [
    "javax." + "a." * (BIG // 2),                                # one name of two million segments
    "javax.servlet.A " * (BIG // 16),                            # many names
    "(" * 100_000 + "javax.servlet.X" + ")" * 3,                 # nested and unclosed
    "javax" * (BIG // 5),                                        # no dot at all
    "\udcff" + "javax.servlet.Filter" * 1000,                    # a lone surrogate (invalid UTF-8 decoded)
], ids=["segments", "many", "nested", "nodot", "surrogate"])
def test_rename_javax_is_linear_on_hostile_text(text):
    out, n = timed(port.rename_javax, text)
    assert isinstance(out, str) and n >= 0


@pytest.mark.parametrize("code", [
    "class X { " + "X(" * 100_000 + " }",                        # unclosed constructor calls
    "class X extends " + "A" * BIG + " {",                       # a 4 MB extends clause without a body
    "class X { X(" + "<" * 100_000 + ") {} }",                   # unbalanced generics
    "class X { " + "void setA() {} " * (BIG // 16) + "}",
], ids=["unclosed", "extends", "generics", "big"])
def test_bean_needs_are_bounded(code):
    fact = port.BeanFact("a.xml", "x", properties=("a", "b.c", "d[0]", "e" * 10_000), constructor_args=3,
                         init_method="i", destroy_method="d", factory_method="")
    decls = timed(port._declarations, code)
    assert isinstance(timed(port._findings, decls, "X", fact), list)
    assert isinstance(timed(port._extends, code, "X"), str)


@pytest.mark.parametrize("source", [
    "package a;\n@ImportResource({" + '"x", ' * 150_000 + '"y"})\npublic class A extends SpringBootServletInitializer {',
    '"' * 100_000,
    "package a;\n" + "@ImportResource({\"" + "\\" * 900_000,
    "x" * (5 * 1024 * 1024),
    "\udcff",
], ids=["many", "quotes", "backslashes", "huge", "surrogate"])
def test_import_resource_edit_is_bounded_and_says_none(source):
    assert timed(import_resource_edit, source, ["classpath:a.xml"]) is None


@pytest.mark.parametrize("yml", [
    "spring:\n  servlet:\n    encoding:\n      charset: UTF-8\n      enabled: true\n      force: true\n"
    "  datasource:\n    url: \"" + "a" * 900_000,
    "spring:\n" * 100_000,
    "x" * (5 * 1024 * 1024),
    "spring:\n  servlet:\n    encoding:\n      charset: UTF-8\n      enabled: true\n      force: true\n"
    "  datasource:\n" + "    url: \"[\"\n" * 50_000,
], ids=["unclosed", "heads", "huge", "many"])
def test_overriding_edit_is_bounded_and_says_none(yml):
    assert timed(overriding_edit, yml) is None


@pytest.mark.parametrize("text", [
    "package com.example.shop.support;\npublic class MaskingService {" + "{" * 100_000,
    "package com.example.shop.support;\n/*" + "x" * BIG,
    "package com.example.shop.support;\npublic class MaskingService { String s = \"" + "\\\"" * (BIG // 4) + " }",
    "x" * (MAX_JAVA_BYTES + 1),
], ids=["braces", "comment", "escapes", "over-cap"])
def test_put_checks_a_hostile_answer_in_bounded_time(tmp_path, text):
    view, first, v, cands = setup(tmp_path)
    before = snapshot(view)
    mask = cands[MASK]
    problems = timed(v.put, mask, {mask.path: text})
    if problems:
        assert snapshot(view) == before
    else:
        assert isinstance(timed(port.still_uses, v, mask, first), list)
        assert isinstance(timed(port.bean_mismatch, v, mask), list)


def test_put_refuses_paths_that_leave_the_view_and_links_on_the_way(tmp_path):
    view, first, v, cands = setup(tmp_path)
    mask = cands[MASK]
    outside = tmp_path / "outside"
    outside.mkdir()
    (view / "src/main/java/com/example/shop/linked").symlink_to(outside, target_is_directory=True)
    helper = HELPER.replace("package com.example.shop.support;", "package com.example.shop.linked;")
    for path in ("../../escape/MaskResult.java", "com/example/shop/linked/MaskResult.java",
                 "com/example/shop/support/../support/MaskResult.java", "C:/x/MaskResult.java"):
        problems = v.put(mask, {mask.path: CLEAN_MASK, path: helper})
        assert problems, path
    assert list(outside.iterdir()) == [] and v.ported() == {}


def test_a_class_file_that_is_a_link_or_a_folder_is_refused_and_nothing_outside_is_read(tmp_path):
    view, first, v, cands = setup(tmp_path)
    mask = cands[MASK]
    secret = tmp_path / "secret.java"
    secret.write_text("package com.example.shop.support;\nimport com.example.fw.core.FwResult;\nclass Secret {}\n")
    target = view / mask.file
    target.unlink()
    target.symlink_to(secret)
    assert v.put(mask, {mask.path: CLEAN_MASK}) != []
    assert secret.read_text().startswith("package") and target.is_symlink()
    # the candidate list does not follow the link either: no framework type is read from the outside file
    again = {c.name: c for c in port.candidates(view, first)}
    assert again[MASK].framework_types == () and again[MASK].size == 0
    target.unlink()
    target.mkdir()
    assert v.put(mask, {mask.path: CLEAN_MASK}) != []
    assert isinstance(port.still_uses(v, mask, first), list)


def test_a_bean_file_that_is_a_link_outside_gives_no_facts(tmp_path):
    view, first, v, cands = setup(tmp_path)
    ctx = view / "src/main/resources/applicationContext.xml"
    outside = tmp_path / "ctx.xml"
    outside.write_bytes(ctx.read_bytes())
    ctx.unlink()
    ctx.symlink_to(outside)
    mask = next(c for c in port.candidates(view, first) if c.name == MASK)
    assert mask.beans == ()


def test_a_bean_file_with_100000_nested_elements_is_bounded(tmp_path):
    view, first, v, cands = setup(tmp_path)
    ctx = view / "src/main/resources/applicationContext.xml"
    body = ('<bean class="com.example.shop.support.MaskingService">' * 100_000)
    ctx.write_text('<?xml version="1.0"?>\n<beans xmlns="http://www.springframework.org/schema/beans">'
                   + body + "</beans>")
    cands2 = timed(port.candidates, view, first)
    assert MASK in {c.name for c in cands2}


def test_invalid_utf8_in_the_as_is_class_is_read_and_compared(tmp_path):
    view, first, v, cands = setup(tmp_path)
    mask = cands[MASK]
    raw = (view / mask.file).read_bytes().replace(b"/** C5", b"/** \xff\xfe\xc3 C5")
    (view / mask.file).write_bytes(raw)
    assert v.put(mask, {mask.path: CLEAN_MASK, "com/example/shop/support/MaskResult.java": HELPER}) == []
    assert port.bean_mismatch(v, mask) == []
    assert v.drop(MASK) == [] and (view / mask.file).read_bytes() == raw


def test_apply_refuses_a_dest_whose_folder_is_a_link_outside(tmp_path):
    tree = tmp_path / "tree"
    (tree / "boot/src/main/java").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (tree / "boot/src/main/java/a").symlink_to(outside, target_is_directory=True)
    p = port.PortPlan(classes=[port.PlanClass("a.A", "boot/src/main/java/a/A.java", "ported", b"class A {}")],
                      boot_module="boot")
    done = port.apply(tree, p, baseline=lambda _p: None)
    assert done.skipped == [{"kind": "class", "name": "a.A", "why": "collision", "dest": "boot/src/main/java/a/A.java"}]
    assert list(outside.iterdir()) == []


def test_a_folder_where_a_context_file_is_expected_keeps_the_context_out(tmp_path):
    tree = tmp_path / "tree"
    (tree / "boot/src/main/resources/ctx.xml").mkdir(parents=True)
    p = port.PortPlan(context=[port.PlanFile("boot/src/main/resources/ctx.xml", b"<beans/>", "replace", ("b",),
                                             b"<beans/>")],
                      restored=[port.RestoredBean("b", "a.A", "ctx.xml", "boot/src/main/resources/ctx.xml")],
                      boot_module="boot")
    done = port.apply(tree, p, baseline=lambda _p: b"<beans/>")
    assert done.context_files == [] and done.skipped[0]["why"] == "not-restored"
    assert (tree / "boot/src/main/resources/ctx.xml").is_dir()


def test_the_view_never_follows_a_link_when_it_drops_a_class(tmp_path):
    view, first, v, cands = setup(tmp_path)
    mask = cands[MASK]
    assert v.put(mask, {mask.path: CLEAN_MASK}) == []
    outside = tmp_path / "victim.java"
    outside.write_text("victim")
    os.unlink(view / mask.file)
    (view / mask.file).symlink_to(outside)
    assert v.drop(MASK) != []
    assert outside.read_text() == "victim"
