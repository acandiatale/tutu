"""port.plan, port.apply, port.blame, port.final_result and port.framework_jars (docs/INTERFACES.md "v2.1z-dp",
part 3): the plan is the difference between the first carry and the carry recomputed on the view, by content; apply
only creates classes and writes the context part as a whole or not at all; a failure half-way removes what it made."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from test_port_view import CLEAN_MASK, HELPER, MASK, REPORTER, snapshot
from test_recarry import REPO, RULES, framework_repo, options

from sbmig.fwconvert import port
from sbmig.fwconvert.pipeline import convert_project, recarry

PRINTER = "com.example.shop.support.ReportPrinter"
APP_CTX = "shopApp-boot/src/main/resources/applicationContext.xml"


class Setup:
    """A view, the result tree of a real conversion of it and the first carry."""

    def __init__(self, tmp_path: Path, edit=None) -> None:
        self.view = tmp_path / "view"
        shutil.copytree(REPO / "fixtures/projects/fw-convert-beans", self.view)
        if edit:
            edit(self.view)
        self.opts = options(framework_repo(tmp_path / "repo"))
        self.tree = tmp_path / "tree"
        convert_project(self.view, self.tree, RULES, self.opts)
        self.at_commit = snapshot(self.tree)
        self.first = recarry(self.view, RULES, self.opts, scratch=tmp_path / "s-first")
        assert self.first.errors == []
        self.v = port.View(self.view, self.first)
        self.cands = {c.name: c for c in port.candidates(self.view, self.first)}
        self.n = 0
        self.tmp = tmp_path

    def baseline(self, path: str) -> bytes | None:
        return self.at_commit.get(path)

    def port_mask(self, text: str = CLEAN_MASK) -> None:
        mask = self.cands[MASK]
        assert self.v.put(mask, {mask.path: text, "com/example/shop/support/MaskResult.java": HELPER}) == []

    def plan(self, withheld=None) -> port.PortPlan:
        self.n += 1
        now = recarry(self.view, RULES, self.opts, scratch=self.tmp / f"s-now{self.n}", withheld=withheld)
        assert now.errors == []
        return port.plan(self.v, self.first, now, self.v.ported())


def test_the_plan_of_one_ported_candidate(tmp_path):
    s = Setup(tmp_path)
    s.port_mask()
    p = s.plan()
    by = {c.name: c for c in p.classes}
    assert sorted(by) == [MASK, PRINTER]
    mask = by[MASK]
    assert (mask.how, mask.dest) == ("ported", "shopApp-boot/src/main/java/com/example/shop/support/MaskingService.java")
    assert mask.data == CLEAN_MASK.encode()
    assert mask.helpers == (("shopApp-boot/src/main/java/com/example/shop/support/MaskResult.java", HELPER.encode()),)
    assert mask.beans == ("maskingService",)
    printer = by[PRINTER]
    assert printer.how == "unchanged"
    assert printer.data == (s.view / "src/main/java/com/example/shop/support/ReportPrinter.java").read_bytes()
    assert [(f.dest, f.kind, f.beans) for f in p.context] == [(APP_CTX, "replace", ("maskingService",))]
    assert p.context[0].first == s.at_commit[APP_CTX]
    assert p.imports == p.first_imports
    assert p.left == [{"name": REPORTER, "why": "uses-framework", "note": "com.example.fw.core.FwResult"}]
    assert p.app_path.endswith("/ShopAppApplication.java") and p.yml_path.endswith("/application.yml")


def test_a_class_that_missed_the_recipe_run_gets_its_javax_names_renamed(tmp_path):
    def edit(view):
        f = view / "src/main/java/com/example/shop/support/ReportPrinter.java"
        text = f.read_text()
        f.write_text(text.replace("package com.example.shop.support;\n",
                                  "package com.example.shop.support;\n\nimport javax.servlet.http.HttpServletRequest;\n",
                                  1))
    s = Setup(tmp_path, edit)
    s.port_mask()
    printer = next(c for c in s.plan().classes if c.name == PRINTER)
    assert printer.how == "renamed"
    assert b"import jakarta.servlet.http.HttpServletRequest;" in printer.data and b"javax" not in printer.data


def test_an_unchanged_answer_is_not_ported_and_an_adapted_class_is_named(tmp_path):
    s = Setup(tmp_path)
    s.port_mask()
    target = port.class_target(s.view, s.first, PRINTER)
    text = (s.view / target.file).read_text() + "\n// adapted\n"
    assert s.v.put(target, {target.path: text}) == []
    printer = next(c for c in s.plan().classes if c.name == PRINTER)
    assert printer.how == "adapted"


def test_apply_writes_the_classes_and_the_context_file(tmp_path):
    s = Setup(tmp_path)
    s.port_mask()
    p = s.plan()
    done = port.apply(s.tree, p, baseline=s.baseline)
    assert done.skipped == [] and done.beans == ["maskingService"] and done.context_files == [APP_CTX]
    for c in p.classes:
        assert (s.tree / c.dest).read_bytes() == c.data
    assert (s.tree / APP_CTX).read_bytes() == p.context[0].data
    assert sorted(done.written) == sorted([c.dest for c in p.classes] + [h for c in p.classes for h, _ in c.helpers]
                                          + [APP_CTX])
    # only created or the one documented replace; nothing else in the tree changed
    after = snapshot(s.tree)
    assert {k for k in after if after.get(k) != s.at_commit.get(k)} == set(done.written)
    final = port.final_result(p, done)
    assert MASK in final.own.carried and not [r for r in final.context.rows if r.why == "not-restored"]


def test_a_context_file_changed_after_the_commit_is_not_rewritten_and_its_beans_are_named(tmp_path):
    s = Setup(tmp_path)
    s.port_mask()
    p = s.plan()
    changed = s.at_commit[APP_CTX] + b"<!-- edited by the fix loop -->\n"
    (s.tree / APP_CTX).write_bytes(changed)
    done = port.apply(s.tree, p, baseline=s.baseline)
    assert (s.tree / APP_CTX).read_bytes() == changed
    assert done.context_files == [] and done.beans == []
    assert done.skipped == [{"kind": "bean", "name": "maskingService", "why": "not-restored",
                             "cls": MASK, "file": "src/main/resources/applicationContext.xml", "dest": APP_CTX}]
    assert all((s.tree / c.dest).is_file() for c in p.classes)
    final = port.final_result(p, done)
    rows = [r for r in final.context.rows if r.why == "not-restored"]
    assert [(r.kind, r.name, r.cls) for r in rows] == [("bean", "maskingService", MASK)]
    assert final.context.counts == s.first.result.context.counts
    assert final.context.imports == s.first.result.context.imports


def test_a_class_path_that_exists_is_a_collision_and_the_context_waits(tmp_path):
    s = Setup(tmp_path)
    s.port_mask()
    p = s.plan()
    mask = next(c for c in p.classes if c.name == MASK)
    (s.tree / mask.dest).write_text("// someone else's file\n")
    done = port.apply(s.tree, p, baseline=s.baseline)
    assert {"kind": "class", "name": MASK, "why": "collision", "dest": mask.dest} in done.skipped
    assert (s.tree / mask.dest).read_text() == "// someone else's file\n"
    assert (s.tree / APP_CTX).read_bytes() == s.at_commit[APP_CTX]
    assert any(x["kind"] == "bean" and x["why"] == "not-restored" for x in done.skipped)
    final = port.final_result(p, done)
    assert MASK not in final.own.carried and final.own.left[MASK].why == "collision"


def test_apply_removes_what_it_created_when_a_write_fails(tmp_path, monkeypatch):
    s = Setup(tmp_path)
    s.port_mask()
    p = s.plan()
    real = port._Writes.replace

    def fail(self, rel, data, expect):
        raise OSError("disk full")
    monkeypatch.setattr(port._Writes, "replace", fail)
    with pytest.raises(port.PortApplyError):
        port.apply(s.tree, p, baseline=s.baseline)
    assert snapshot(s.tree) == s.at_commit
    monkeypatch.setattr(port._Writes, "replace", real)


def test_a_new_context_file_and_a_new_import_edit_the_application_class_and_the_yml(tmp_path):
    def edit(view):
        (view / "src/main/resources/context-mask.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<beans xmlns="http://www.springframework.org/schema/beans">\n'
            '  <bean id="secondMask" class="com.example.shop.support.MaskingService"/>\n</beans>\n')
        web = view / "WebContent/WEB-INF/web.xml"
        web.write_text(web.read_text().replace("classpath:applicationContext.xml",
                                               "classpath:applicationContext.xml\n      classpath:context-mask.xml"))
    s = Setup(tmp_path, edit)
    assert "classpath:context-mask.xml" not in s.first.result.context.imports
    s.port_mask()
    p = s.plan()
    new = [f for f in p.context if f.kind == "new"]
    assert [(f.dest, f.beans) for f in new] == [("shopApp-boot/src/main/resources/context-mask.xml", ("secondMask",))]
    assert "classpath:context-mask.xml" in p.imports
    done = port.apply(s.tree, p, baseline=s.baseline)
    app = (s.tree / p.app_path).read_text()
    assert "classpath:context-mask.xml" in app and p.app_path in done.written
    assert sorted(done.beans) == ["maskingService", "secondMask"]
    # the edited application class is exactly what the generator writes for the new list
    regen = recarry(s.view, RULES, s.opts, scratch=tmp_path / "s-regen")
    assert app == next(f.text for f in regen.skeleton if f.path == p.app_path)


def test_a_hand_edited_application_class_keeps_the_new_file_out(tmp_path):
    def edit(view):
        (view / "src/main/resources/context-mask.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<beans xmlns="http://www.springframework.org/schema/beans">\n'
            '  <bean id="secondMask" class="com.example.shop.support.MaskingService"/>\n</beans>\n')
        web = view / "WebContent/WEB-INF/web.xml"
        web.write_text(web.read_text().replace("classpath:applicationContext.xml",
                                               "classpath:applicationContext.xml\n      classpath:context-mask.xml"))
    s = Setup(tmp_path, edit)
    s.port_mask()
    p = s.plan()
    app = s.tree / p.app_path
    app.write_text(app.read_text().replace("@SpringBootApplication\n", "@SpringBootApplication\n@EnableCaching\n"))
    done = port.apply(s.tree, p, baseline=s.baseline)
    assert not (s.tree / "shopApp-boot/src/main/resources/context-mask.xml").exists()
    assert sorted(x["name"] for x in done.skipped if x["kind"] == "bean") == ["maskingService", "secondMask"]


def test_apply_never_writes_outside_the_boot_module():
    p = port.PortPlan(classes=[port.PlanClass("a.A", "other-module/src/main/java/a/A.java", "ported", b"x"),
                               port.PlanClass("b.B", "boot/../escape/B.java", "ported", b"x")],
                      boot_module="boot")
    done = port.apply(Path("/nonexistent-root-for-test"), p, baseline=lambda _p: None)
    assert [x["why"] for x in done.skipped] == ["collision", "collision"] and done.written == []


def test_blame_names_the_classes_of_the_error_files():
    p = port.PortPlan(classes=[port.PlanClass("a.A", "boot/src/main/java/a/A.java", "ported", b"",
                                              helpers=(("boot/src/main/java/a/AHelper.java", b""),)),
                               port.PlanClass("b.B", "boot/src/main/java/b/B.java", "unchanged", b"")],
                      boot_module="boot")
    assert port.blame(p, ["boot/src/main/java/a/AHelper.java", "/abs/run/boot/src/main/java/b/B.java"]) == \
        (["a.A", "b.B"], True)
    assert port.blame(p, ["boot/src/main/java/a/A.java", "boot/src/main/java/c/C.java"]) == (["a.A"], False)
    assert port.blame(p, []) == ([], False)


def test_framework_jars_are_existing_regular_files_only(tmp_path):
    s = Setup(tmp_path)
    jars = port.framework_jars(s.first)
    assert jars == [tmp_path / "repo/com/example/fw/example-fw-core/1.0.0/example-fw-core-1.0.0.jar"]
    s.first.result.framework_types.jar_files += [str(tmp_path / "missing.jar"), str(tmp_path)]
    link = tmp_path / "link.jar"
    link.symlink_to(jars[0])
    s.first.result.framework_types.jar_files.append(str(link))
    assert port.framework_jars(s.first) == jars


def test_framework_jars_add_the_classifier_jars_after_without_duplicates(tmp_path):
    s = Setup(tmp_path)
    jars = port.framework_jars(s.first)
    fw = s.first.result.framework_types
    variant = tmp_path / "repo/com/example/fw/example-fw-core/1.0.0/example-fw-core-1.0.0-RELEASE.jar"
    variant.write_bytes(b"PK\x05\x06" + b"\0" * 18)
    fw.classifier_jars = [str(variant), str(jars[0]), str(variant), str(tmp_path / "missing.jar")]
    assert port.framework_jars(s.first) == jars + [variant]
    # a path that stopped being a regular file is dropped
    variant.rename(variant.with_name("moved.jar"))
    variant.mkdir()
    assert port.framework_jars(s.first) == jars


# ---------------------------------------------------------------- own_names (v2.1z-dx part 4b, pb-step)
from types import SimpleNamespace  # noqa: E402


def _first(carried=None, left=None):
    return SimpleNamespace(result=SimpleNamespace(own=SimpleNamespace(carried=carried or {}, left=left or {})))


def test_own_names_unite_the_carried_and_the_left_classes_of_one_package():
    first = _first({"com.acme.web.A": "mod-a/src/main/java/com/acme/web/A.java",
                    "com.acme.web.B": "mod-b/src/main/java/com/acme/web/B.java",
                    "com.acme.other.C": "mod-a/src/main/java/com/acme/other/C.java"},
                   {"com.acme.web.D": object(), "com.acme.webx.E": object(), "com.acme.web.sub.F": object()})
    assert port.own_names(first, "com.acme.web") == ("A", "B", "D")
    assert port.own_names(first, "com.acme.other") == ("C",)
    assert port.own_names(first, "com.acme") == ()


def test_own_names_of_the_default_package():
    first = _first({"Main": "src/Main.java", "com.acme.A": "src/com/acme/A.java"})
    assert port.own_names(first, "") == ("Main",)
    assert port.own_names(first, "com.acme") == ("A",)


@pytest.mark.parametrize("first", [None, object(), SimpleNamespace(result=None),
                                   SimpleNamespace(result=SimpleNamespace(own=SimpleNamespace(carried=7, left="x")))])
def test_own_names_of_a_broken_first_are_empty(first):
    assert port.own_names(first, "com.acme") == ()


def test_own_names_are_capped(monkeypatch):
    monkeypatch.setattr(port, "OWN_NAMES_CAP", 3)
    first = _first({f"p.C{i}": "x" for i in range(10)})
    assert port.own_names(first, "p") == ("C0", "C1", "C2")


def test_own_names_on_a_real_first_carry(tmp_path):
    s = Setup(tmp_path)
    own = s.first.result.own
    names = set(own.carried) | set(own.left)
    pkg = sorted(names)[0].rpartition(".")[0]
    assert port.own_names(s.first, pkg) == tuple(sorted(n.rpartition(".")[2] for n in names
                                                        if n.rpartition(".")[0] == pkg))
