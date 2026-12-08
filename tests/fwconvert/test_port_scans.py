"""Every scan over a Java source text is linear in its length (docs/INTERFACES.md "v2.1z-dp", part 3): the carry's
own reading (strip_java, parse_unit, the reference scan, the stereotype and bean-name scans) and the port's checks
(declarations, framework names in strings, the javax rename), on hostile text of 1, 2 and 4 MB. 4 MB may cost at
most about six times 1 MB, and each size stays under a bound a slow machine meets."""
from __future__ import annotations

import time

import pytest

from sbmig.fwconvert import owncarry as oc
from sbmig.fwconvert import port
from sbmig.fwconvert.carry import FrameworkTypes

MB = 1024 * 1024
FW = FrameworkTypes(packages=frozenset({"com.example.fw.core"}))
TYPES = {"com.example.desk.support.CounterStore"}
PKGS = {"com.example.desk.support"}
BY_PKG = {"com.example.desk.support": {"CounterStore": "com.example.desk.support.CounterStore"}}
HEAD = "package com.example.desk.support;\nclass X {\n"
CASES = {
    "endless-dotted-name": lambda n: HEAD + "Object o = " + "a." * (n // 2) + "B;\n}",
    "dotted-import": lambda n: "package p;\nimport " + "a." * (n // 2) + "B;\nclass X {}",
    "many-40-segment-names": lambda n: HEAD + ("x = " + ".".join(["a"] * 39) + ".B;\n") * (n // 84) + "}",
    "dots-between-comments": lambda n: HEAD + "Object o = a" + " /*c*/ . a" * (n // 10) + ";\n}",
    "import-with-spaces": lambda n: "package p;\nimport a" + " . a" * (n // 4) + "\nclass X {}",
    "deep-generics": lambda n: HEAD + "List" + "<" * n + "\n}",
    "only-dots": lambda n: "." * n,
    "only-dollars": lambda n: "$" * n,
    "only-quotes": lambda n: '"' * n,
    "unclosed-comment": lambda n: HEAD + "/*" + "x" * n,
    "unclosed-text-block": lambda n: HEAD + 'String s = """\n' + "x" * n,
    "member-heads": lambda n: HEAD + "f() " * (n // 4) + "}",
    "generic-member-prefixes": lambda n: HEAD + ("<" * 200 + ">" * 200 + " T f();\n") * (n // 408) + "}",
    "string-names": lambda n: HEAD + '"com.example.fw.core.FwStrings" + ' * (n // 34) + "}",
}
BOUND = 60.0                            # seconds for one 4 MB case on a slow machine (measured here: under 3 s)


def scan(text: str) -> float:
    t = time.perf_counter()
    unit = oc.parse_unit("com/example/desk/support/X.java", text)
    oc._references(unit, TYPES, PKGS, BY_PKG, FW, collect=40)
    oc.stereotype_of(unit)
    oc.bean_names(unit)
    port._declarations(unit.code)
    port._framework_strings(text, FW)
    port.rename_javax(text)
    return time.perf_counter() - t


@pytest.mark.parametrize("case", sorted(CASES))
def test_every_source_scan_grows_linearly(case):
    make = CASES[case]
    times = {n: scan(make(n * MB)) for n in (1, 2, 4)}
    assert times[4] < BOUND, times
    # a small floor keeps timer noise on fast cases out of the ratio
    assert times[4] <= 6 * max(times[1], 0.05), times


def test_the_reference_scan_result_on_ordinary_names_is_unchanged():
    unit = oc.parse_unit("com/example/desk/support/X.java", HEAD + "com.example.fw.core.FwStrings s;\n"
                         "com.example.desk.support.CounterStore c; java.util.List<String> l;\n}")
    refs = oc._references(unit, TYPES, PKGS, BY_PKG, FW, collect=40)
    assert refs.fw == "com.example.fw.core.FwStrings" and refs.own == ["com.example.desk.support.CounterStore"]


def test_a_name_longer_than_any_package_is_judged_by_its_head():
    long = "com.example.fw.core.FwStrings." + "a." * 100 + "b"
    unit = oc.parse_unit("com/example/desk/support/X.java", HEAD + f"Object o = {long};\n}}")
    assert oc._references(unit, TYPES, PKGS, BY_PKG, FW).fw == "com.example.fw.core.FwStrings"
    assert oc._head("a.b.c", 2) == "a.b" and oc._head("a.b", 5) == "a.b"
