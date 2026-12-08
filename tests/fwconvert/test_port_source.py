"""PlanClass.source and the bean check of a factory-bean definition (docs/INTERFACES.md "v2.1z-dp", parts 3 and 5):
every class of a plan names its file in the uploaded tree, a helper has none; a definition with factory-bean asks the
candidate class for nothing, since another bean's method makes the object."""
from __future__ import annotations

from test_port_plan import PRINTER, Setup
from test_port_view import MASK

from sbmig.fwconvert import port


def test_every_plan_class_names_its_file_in_the_uploaded_tree(tmp_path):
    def edit(view):
        f = view / "src/main/java/com/example/shop/support/ReportPrinter.java"
        f.write_text(f.read_text().replace("package com.example.shop.support;\n",
                                           "package com.example.shop.support;\n\nimport javax.servlet.Filter;\n", 1))
    s = Setup(tmp_path, edit)
    s.port_mask()
    by = {c.name: c for c in s.plan().classes}
    assert (by[MASK].how, by[MASK].source) == ("ported", "src/main/java/com/example/shop/support/MaskingService.java")
    assert (by[PRINTER].how, by[PRINTER].source) == ("renamed",
                                                     "src/main/java/com/example/shop/support/ReportPrinter.java")
    assert "com.example.shop.support.MaskResult" not in by          # a helper is no plan class of its own


def test_an_unchanged_class_names_its_file_too(tmp_path):
    s = Setup(tmp_path)
    s.port_mask()
    printer = next(c for c in s.plan().classes if c.name == PRINTER)
    assert (printer.how, printer.source) == ("unchanged", "src/main/java/com/example/shop/support/ReportPrinter.java")


def test_a_factory_bean_definition_asks_the_class_for_nothing():
    code = port.oc.strip_java("package a;\nclass Made { Made(int a, int b) {} void build() {} }")
    decls = port._declarations(code)
    own = port.BeanFact("ctx.xml", "made", factory_method="build", constructor_args=1, cls="a.Made")
    assert port._findings(decls, "Made", own) == [("factory-method", "build")]
    other = port.BeanFact("ctx.xml", "made", factory_method="build", constructor_args=1, cls="a.Made",
                          factory_bean="madeFactory")
    assert port._findings(decls, "Made", other) == []
    assert other.as_dict()["factory_bean"] == "madeFactory"
