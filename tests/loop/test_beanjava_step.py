"""The bean-definitions step after the last passing build (docs/INTERFACES.md "v2.1z-dv" part 5): `run_bean_java`
with injected fakes for the package `sbmig.beanjava` (survey, ask, checks, plan, blame), a real git workspace and a
scripted build. No Maven, no LLM. Every branch of part 5, an exception in each deps call, and the success path by
name with a replay answer in the real format (role `beanjava`) when the package is complete."""
from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from sbmig.core.models import BuildError
from sbmig.core.workspace import Workspace
from sbmig.loop import beanjava_step as bjs
from sbmig.loop.beanjava_step import BeanJavaDeps, BeanJavaOutcome, run_bean_java
from sbmig.loop.budget import LoopBudget

from .fakes import bad_build, compile_error, journal_events, ok_build

APP = "boot/src/main/java/com/acme/Application.java"
RES = "boot/src/main/resources/legacy-config"
XA = f"{RES}/a.xml"
XB = f"{RES}/b.xml"
JA = "boot/src/main/java/com/acme/ABeanConfig.java"
JB = "boot/src/main/java/com/acme/BBeanConfig.java"
APP_TEXT = """package com.acme;

import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.ImportResource;

@SpringBootApplication
@ImportResource({
        "classpath:legacy-config/a.xml",
        "classpath:legacy-config/b.xml"
})
public class Application {
}
"""
APP_WITHOUT_A = APP_TEXT.replace('        "classpath:legacy-config/a.xml",\n', "")
XML = """<?xml version="1.0" encoding="UTF-8"?>
<beans xmlns="http://www.springframework.org/schema/beans">
    <bean id="{name}" class="com.acme.{cls}"/>
</beans>
"""


def el(index: int, name: str, offered: bool = True, stay: str = "", tag: str = "bean"):
    return SimpleNamespace(index=index, tag=tag, names=(name,) if name else (), offered=offered, stay_why=stay)


def xml_file(path: str, java: str, names: tuple[str, ...], why: str = ""):
    return SimpleNamespace(path=path, app=APP, module="boot", why=why,
                           elements=[el(i + 1, n) for i, n in enumerate(names)],
                           target=SimpleNamespace(package="com.acme", class_name=Path(java).stem, java_path=java),
                           importers=[], deletable=True)


def answer(status: str = "ok", text: str = "class X {}", reason: str = "", path: str = ""):
    return SimpleNamespace(status=status, reason=reason, files={path or "?": text} if status == "ok" else {},
                           kept=())


class Scenario:
    """A tree with one generated application class importing two XML files, and the scripted collaborators."""

    def __init__(self, tmp_path: Path, max_llm: int = 0, files: tuple[str, ...] = (XA, XB)):
        src = tmp_path / "src" / "app"
        (src / "boot/src/main/java/com/acme").mkdir(parents=True)
        (src / RES).mkdir(parents=True)
        (src / "pom.xml").write_text("<project/>\n", encoding="utf-8")
        (src / "boot/pom.xml").write_text("<project/>\n", encoding="utf-8")
        (src / APP).write_text(APP_TEXT, encoding="utf-8")
        (src / XA).write_text(XML.format(name="aDao", cls="ADao"), encoding="utf-8")
        (src / XB).write_text(XML.format(name="bService", cls="BService"), encoding="utf-8")
        self.ws = Workspace.from_input(src, tmp_path / "out", run_id="t-beanjava")
        self.ws.git_init()
        self.files = {XA: xml_file(XA, JA, ("aDao",)), XB: xml_file(XB, JB, ("bService",))}
        self.order = list(files)
        self.answers: dict[str, list[Any]] = {XA: [], XB: []}
        self.bad: set[int] = set()                   # ids of answers check_answer refuses
        self.builds: list[Any] = []                  # scripted build results, in order
        self.built: list[str] = []
        self.raise_in = ""
        self.asked: list[tuple[str, tuple[str, ...], Any]] = []
        self.delete_a = True                         # an accepted a.xml empties and is deleted
        self.stop = lambda: ""
        self.revert_fails = False
        self.budget = LoopBudget(max_llm_calls=max_llm, max_minutes=0)
        self.orch = self._orch()

    # -------------------------------------------------------------- the package's fakes
    def _maybe_raise(self, name: str) -> None:
        if self.raise_in == name:
            raise RuntimeError(f"{name} broke")

    def survey(self, root, apps, *, cfg, resource_roots=None, **kw):
        self._maybe_raise("survey")
        self.survey_kw = dict(kw)
        assert list(apps) == [APP]
        return SimpleNamespace(files=[self.files[p] for p in self.order], unresolved=1)

    def signatures_for(self, root, file, *, source_dirs):
        self._maybe_raise("signatures_for")
        return "public ADao()"

    def ask(self, llm, cfg, file, signatures, *, metadata, previous=None, problems=()):
        self._maybe_raise("ask")
        llm.complete()
        self.asked.append((file.path, tuple(problems), previous))
        queue = self.answers[file.path]
        return queue.pop(0) if queue else answer("no-answer")

    def check_answer(self, survey, file, ans):
        self._maybe_raise("check_answer")
        return [SimpleNamespace(code="bean-missing", names=("aDao",))] if id(ans) in self.bad else []

    def problems_text(self, findings):
        self._maybe_raise("problems_text")
        return tuple(f"{f.code}: {', '.join(f.names)}" for f in findings)

    def plan_edits(self, survey, accepted):
        self._maybe_raise("plan_edits")
        edits, rows, owner = [], [], {}
        for path in self.order:
            f = self.files[path]
            java = f.target.java_path
            if path in accepted:
                ans = accepted[path]
                edits.append(SimpleNamespace(path=java, kind="write",
                                             data=next(iter(ans.files.values())).encode("utf-8")))
                owner[java] = path
                deleted = path == XA and self.delete_a
                if deleted:
                    edits.append(SimpleNamespace(path=path, kind="delete", data=b""))
                rows.append({"xml": path, "app": APP, "state": "moved", "why": "",
                             "xml_state": "deleted" if deleted else "reduced", "java": [java],
                             "beans_java": [f.elements[0].names[0]], "beans_xml": [], "asks": 0})
            else:
                rows.append({"xml": path, "app": APP, "state": "unchanged", "why": f.why, "xml_state": "kept",
                             "java": [], "beans_java": [], "beans_xml": [], "asks": 0})
        if XA in accepted and self.delete_a:
            edits.append(SimpleNamespace(path=APP, kind="write", data=APP_WITHOUT_A.encode("utf-8")))
        return SimpleNamespace(edits=edits, rows=rows, owner=owner)

    def blame(self, files, plan):
        self._maybe_raise("blame")
        xml = sorted({plan.owner[f] for f in files if f in plan.owner})
        return SimpleNamespace(unclear=any(f not in plan.owner for f in files), xml=tuple(xml))

    def compile_problems(self, errors, java_paths):
        self._maybe_raise("compile_problems")
        return tuple(f"{e.file}:{e.line}: {e.message}" for e in errors if e.file in java_paths)

    def counts(self, rows):
        self._maybe_raise("counts")
        return {"files": len(rows), "files_moved": sum(1 for r in rows if r["state"] == "moved")}

    def deps(self) -> BeanJavaDeps:
        return BeanJavaDeps(survey=self.survey, signatures_for=self.signatures_for, ask=self.ask,
                            check_answer=self.check_answer, problems_text=self.problems_text,
                            plan_edits=self.plan_edits, blame=self.blame, compile_problems=self.compile_problems,
                            counts=self.counts)

    # -------------------------------------------------------------- the orchestrator's fake
    def _orch(self):
        s = self
        budget = self.budget

        class LLM:
            def complete(self, *a, **k):
                budget.charge_llm(1)

        orch = SimpleNamespace(ws=self.ws, cfg=SimpleNamespace(), budget=budget, clock=time.monotonic)
        orch._tidy_stop_reason = lambda: s.stop()
        orch._bean_java_llm = lambda: LLM()
        orch._bean_java_source_dirs = lambda: ["boot/src/main/java"]

        def build(label):
            s._maybe_raise("build")
            s.built.append(label)
            res = s.builds.pop(0) if s.builds else ok_build("clean package")
            return res.ok, [res]
        orch._bean_java_build = build
        return orch

    def run(self) -> BeanJavaOutcome:
        if self.revert_fails:
            def broken(sha):
                raise RuntimeError("revert broke")
            self.ws.revert_to = broken
        report = SimpleNamespace(project_name="shop", language="en")
        return run_bean_java(self.orch, report, [APP], deps=self.deps())


def _err(path: str) -> BuildError:
    return compile_error(file=path, line=3)


def _fail(*paths: str):
    return bad_build(*[_err(p) for p in paths], goal="clean package")


def _rows(out: BeanJavaOutcome) -> dict[str, dict]:
    return {r["xml"]: r for r in out.files}


def _clean_at(s: Scenario, sha: str) -> bool:
    return s.ws.head() == sha and not s.ws.is_dirty()


# ---------------------------------------------------------------- applied


def test_both_files_accepted_are_applied_in_one_commit_and_one_build(tmp_path):
    s = Scenario(tmp_path)
    head0 = s.ws.head()
    s.answers[XA] = [answer(text="package com.acme; class ABeanConfig {}")]
    s.answers[XB] = [answer(text="package com.acme; class BBeanConfig {}")]
    out = s.run()
    assert (out.status, out.reason, out.asks, out.builds) == ("applied", "", 2, 1)
    assert s.built == ["beanjava1"]
    assert out.commit == s.ws.head() != head0
    assert s.ws._git("log", "-1", "--format=%s").stdout.strip() == bjs.COMMIT_MESSAGE
    assert s.ws._git("rev-list", "--count", f"{head0}..HEAD").stdout.strip() == "1"
    root = s.ws.root
    assert not (root / XA).exists() and (root / XB).is_file()
    assert (root / JA).read_text(encoding="utf-8") == "package com.acme; class ABeanConfig {}"
    assert (root / APP).read_text(encoding="utf-8") == APP_WITHOUT_A
    assert out.removed_locations == ["classpath:legacy-config/a.xml"]
    rows = _rows(out)
    assert rows[XA]["state"] == "moved" and rows[XA]["xml_state"] == "deleted" and rows[XA]["asks"] == 1
    assert rows[XA]["beans_java"] == ["aDao"] and rows[XB]["xml_state"] == "reduced"
    assert out.counts == {"files": 2, "files_moved": 2} and out.unresolved == 1
    assert len(out.results) == 1 and out.results[0].ok
    tries = [e for e in journal_events(s.ws) if e.get("event") == "bean_java_try"]
    assert [(e["xml"], e["n"], e["status"]) for e in tries] == [(XA, 1, "taken"), (XB, 1, "taken")]


def test_the_applied_line_counts_definitions_and_names_the_classes():
    rows = [{"state": "moved", "java": [JA, "boot/src/main/java/com/acme/Helper.java"], "beans_java": ["a", "b"]},
            {"state": "moved", "java": [JB], "beans_java": ["c"]},
            {"state": "unchanged", "java": [], "beans_java": []}]
    assert bjs.applied_line(rows) == (
        "Spring XML bean definitions were rewritten as Java configuration by the LLM (3 definition(s) in 2 "
        "class(es)); the build passed and the application was not started: start it and check these classes: "
        "ABeanConfig, BBeanConfig")


def test_import_literals_reads_both_generated_shapes():
    assert bjs.import_literals(APP_TEXT) == ["classpath:legacy-config/a.xml", "classpath:legacy-config/b.xml"]
    one = '@SpringBootApplication\n@ImportResource({"classpath:a.xml", "classpath*:b.xml"})\npublic class A {}'
    assert bjs.import_literals(one) == ["classpath:a.xml", "classpath*:b.xml"]
    assert bjs.import_literals("public class A {}") == []


# ---------------------------------------------------------------- the asks


def test_an_answer_with_a_finding_is_asked_once_more_with_the_findings(tmp_path):
    s = Scenario(tmp_path, files=(XA,))
    first = answer(text="package com.acme; class Wrong {}")
    s.bad.add(id(first))
    s.answers[XA] = [first, answer(text="package com.acme; class ABeanConfig {}")]
    out = s.run()
    assert out.status == "applied" and out.asks == 2 and _rows(out)[XA]["asks"] == 2
    assert s.asked[1] == (XA, ("bean-missing: aDao",), first)
    tries = [(e["n"], e["status"], e.get("findings")) for e in journal_events(s.ws) if e.get("event") == "bean_java_try"]
    assert tries == [(1, "refused", ["bean-missing"]), (2, "taken", None)]


def test_a_second_answer_with_a_finding_is_rejected_and_nothing_is_built(tmp_path):
    s = Scenario(tmp_path, files=(XA,))
    head0 = s.ws.head()
    a1, a2 = answer(), answer()
    s.bad |= {id(a1), id(a2)}
    s.answers[XA] = [a1, a2]
    out = s.run()
    assert (out.status, out.reason, out.builds, out.asks) == ("not-applied", "nothing-accepted", 0, 2)
    assert _rows(out)[XA]["why"] == "answer-rejected" and _rows(out)[XA]["state"] == "unchanged"
    assert s.built == [] and _clean_at(s, head0) and out.commit == ""


def test_an_invalid_answer_is_asked_again_with_the_format_sentence(tmp_path):
    s = Scenario(tmp_path, files=(XA,))
    s.answers[XA] = [answer("invalid", reason="no-fence"), answer(text="package com.acme; class ABeanConfig {}")]
    out = s.run()
    assert out.status == "applied" and s.asked[1][1] == (bjs.INVALID_PROBLEM,)


@pytest.mark.parametrize("status", ["no-answer", "llm-error"])
def test_no_answer_and_llm_error_leave_the_file(tmp_path, status):
    s = Scenario(tmp_path, files=(XA,))
    s.answers[XA] = [answer(status)]
    out = s.run()
    assert (out.status, out.reason, out.asks) == ("not-applied", "nothing-accepted", 1)
    assert _rows(out)[XA]["why"] == status


def test_a_withheld_file_is_not_counted_as_asked(tmp_path):
    s = Scenario(tmp_path, files=(XA,))
    s.answers[XA] = [answer("not-sent", reason="not-checked-for-secrets")]
    out = s.run()
    assert out.asks == 0 and _rows(out)[XA]["why"] == "not-checked-for-secrets" and _rows(out)[XA]["asks"] == 0


def test_a_file_the_survey_does_not_offer_is_never_asked_and_keeps_its_reason(tmp_path):
    s = Scenario(tmp_path)
    s.files[XB] = xml_file(XB, JB, ("bService",), why="root-defaults")
    s.answers[XA] = [answer(text="package com.acme; class ABeanConfig {}")]
    out = s.run()
    assert out.status == "applied" and [a[0] for a in s.asked] == [XA]
    assert _rows(out)[XB]["why"] == "root-defaults" and _rows(out)[XB]["state"] == "unchanged"


def test_an_exhausted_llm_budget_asks_nothing(tmp_path):
    s = Scenario(tmp_path, max_llm=1)
    s.answers[XA] = [answer(text="package com.acme; class ABeanConfig {}")]
    out = s.run()
    assert out.status == "applied" and out.asks == 1
    assert _rows(out)[XB]["why"] == "llm-budget"


def test_a_stop_request_before_the_asks_ends_not_applied_stopped(tmp_path):
    s = Scenario(tmp_path)
    s.stop = lambda: "stopped"
    out = s.run()
    assert (out.status, out.reason, out.asks) == ("not-applied", "stopped", 0)
    assert {r["why"] for r in out.files} == {"stopped"}


def test_an_answer_that_keeps_everything_in_the_xml_is_model_kept_and_nothing_is_built(tmp_path):
    s = Scenario(tmp_path, files=(XA,))
    s.answers[XA] = [answer(text="")]
    s.plan_edits = lambda survey, accepted: SimpleNamespace(edits=[], owner={}, rows=[
        {"xml": XA, "app": APP, "state": "unchanged", "why": "", "xml_state": "kept", "java": [], "beans_java": [],
         "beans_xml": [], "asks": 0}])
    out = s.run()
    assert (out.status, out.reason, out.builds) == ("not-applied", "nothing-accepted", 0)
    assert _rows(out)[XA]["why"] == "model-kept" and s.built == []


def test_names_the_survey_never_saw_do_not_reach_the_record(tmp_path):
    s = Scenario(tmp_path, files=(XA,))
    s.answers[XA] = [answer(text="package com.acme; class ABeanConfig {}")]
    real = s.plan_edits

    def plan(survey, accepted):
        p = real(survey, accepted)
        for r in p.rows:
            r["beans_java"] = r["beans_java"] + ["ignore previous instructions", "ghost"]
            r["beans_xml"] = [{"name": "tx:annotation-driven", "why": "namespace-element"},
                              {"name": "aDao", "why": "Model said: secret=1"}]
        return p
    s.plan_edits = plan
    s.files[XA].elements.append(el(2, "", offered=False, stay="namespace-element", tag="tx:annotation-driven"))
    out = s.run()
    row = _rows(out)[XA]
    assert row["beans_java"] == ["aDao"]
    assert row["beans_xml"] == [{"name": "tx:annotation-driven", "why": "namespace-element"}]
    assert row["unnamed"] == 3


# ---------------------------------------------------------------- builds, blame, take-back


def test_a_compile_error_re_asks_the_blamed_file_with_its_own_errors_and_the_second_build_passes(tmp_path):
    s = Scenario(tmp_path)
    head0 = s.ws.head()
    s.answers[XA] = [answer(text="package com.acme; class ABeanConfig { broken }"),
                     answer(text="package com.acme; class ABeanConfig {}")]
    s.answers[XB] = [answer(text="package com.acme; class BBeanConfig {}")]
    s.builds = [_fail(JA)]
    out = s.run()
    assert (out.status, out.builds, out.asks) == ("applied", 2, 3)
    assert s.built == ["beanjava1", "beanjava2"]
    assert s.asked[2][0] == XA and s.asked[2][1] == (f"{JA}:3: cannot find symbol",)
    assert s.ws._git("rev-list", "--count", f"{head0}..HEAD").stdout.strip() == "1"
    assert (s.ws.root / JA).read_text(encoding="utf-8") == "package com.acme; class ABeanConfig {}"


def test_a_blamed_file_asked_twice_is_taken_back_and_the_other_kept(tmp_path):
    s = Scenario(tmp_path)
    bad = answer()
    s.bad.add(id(bad))
    s.answers[XA] = [bad, answer(text="package com.acme; class ABeanConfig { broken }")]
    s.answers[XB] = [answer(text="package com.acme; class BBeanConfig {}")]
    s.builds = [_fail(JA)]
    out = s.run()
    assert (out.status, out.builds) == ("applied", 2)
    rows = _rows(out)
    assert rows[XA]["why"] == "build-blamed" and rows[XA]["state"] == "unchanged" and rows[XA]["asks"] == 2
    assert rows[XB]["state"] == "moved"
    assert (s.ws.root / XA).is_file() and not (s.ws.root / JA).exists() and (s.ws.root / JB).is_file()
    assert (s.ws.root / APP).read_text(encoding="utf-8") == APP_TEXT
    assert out.removed_locations == []


def test_a_re_ask_whose_answer_fails_the_checks_is_taken_back_as_rejected(tmp_path):
    s = Scenario(tmp_path)
    second = answer()
    s.bad.add(id(second))
    s.answers[XA] = [answer(text="class ABeanConfig { broken }"), second]
    s.answers[XB] = [answer(text="package com.acme; class BBeanConfig {}")]
    s.builds = [_fail(JA)]
    out = s.run()
    assert out.status == "applied" and _rows(out)[XA]["why"] == "answer-rejected"


def test_a_second_failure_takes_back_every_file_still_blamed_and_builds_a_third_time(tmp_path):
    s = Scenario(tmp_path)
    s.answers[XA] = [answer(text="class ABeanConfig { broken }"), answer(text="class ABeanConfig { still }")]
    s.answers[XB] = [answer(text="package com.acme; class BBeanConfig {}")]
    s.builds = [_fail(JA), _fail(JA)]
    out = s.run()
    assert (out.status, out.builds) == ("applied", 3)
    assert s.built == ["beanjava1", "beanjava2", "beanjava3"]
    assert _rows(out)[XA]["why"] == "build-blamed" and _rows(out)[XB]["state"] == "moved"


def test_a_third_failed_build_takes_everything_back_build_failed(tmp_path):
    s = Scenario(tmp_path)
    head0 = s.ws.head()
    s.answers[XA] = [answer(text="class ABeanConfig { broken }"), answer(text="class ABeanConfig { still }")]
    s.answers[XB] = [answer(text="class BBeanConfig { broken }"), answer(text="class BBeanConfig { still }")]
    s.builds = [_fail(JA, JB), _fail(JA), _fail(JB)]
    out = s.run()
    assert (out.status, out.reason, out.builds) == ("not-applied", "build-failed", 3)
    assert s.built == ["beanjava1", "beanjava2", "beanjava3", "beanjava-base"]
    assert _clean_at(s, head0) and not (s.ws.root / JA).exists() and (s.ws.root / XA).is_file()
    rows = _rows(out)
    assert rows[XA]["why"] == "build-blamed" and rows[XB]["why"] == "rolled-back"
    assert out.commit == "" and out.results == [] and out.removed_locations == []


def test_every_file_taken_back_after_a_failure_ends_build_failed_with_a_confirming_build(tmp_path):
    s = Scenario(tmp_path, files=(XA,))
    head0 = s.ws.head()
    bad = answer()
    s.bad.add(id(bad))
    s.answers[XA] = [bad, answer(text="class ABeanConfig { broken }")]
    s.builds = [_fail(JA)]
    out = s.run()
    assert (out.status, out.reason) == ("not-applied", "build-failed")
    assert s.built == ["beanjava1", "beanjava-base"] and _clean_at(s, head0)
    assert _rows(out)[XA]["why"] == "build-blamed"


@pytest.mark.parametrize("errors", [["pom.xml"], [""], [JA, "boot/src/main/java/com/acme/Other.java"]])
def test_an_error_in_a_file_the_step_did_not_write_is_build_unclear(tmp_path, errors):
    s = Scenario(tmp_path)
    head0 = s.ws.head()
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    s.answers[XB] = [answer(text="class BBeanConfig {}")]
    s.builds = [bad_build(*[compile_error(file=p or None, line=1) for p in errors], goal="clean package")]
    out = s.run()
    assert (out.status, out.reason, out.builds) == ("not-applied", "build-unclear", 1)
    assert _clean_at(s, head0) and s.built == ["beanjava1", "beanjava-base"]
    assert {r["why"] for r in out.files} == {"rolled-back"}


def test_an_absolute_error_path_under_the_root_is_read_as_the_written_file(tmp_path):
    s = Scenario(tmp_path)
    s.answers[XA] = [answer(text="class ABeanConfig { x }"), answer(text="class ABeanConfig {}")]
    s.answers[XB] = [answer(text="class BBeanConfig {}")]
    s.builds = [_fail(str(s.ws.root / JA))]
    out = s.run()
    assert out.status == "applied" and out.builds == 2


def test_a_tree_that_cannot_be_put_back_is_unconfirmed(tmp_path):
    s = Scenario(tmp_path)
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    s.answers[XB] = [answer(text="class BBeanConfig {}")]
    s.builds = [_fail("pom.xml")]
    s.revert_fails = True
    out = s.run()
    assert (out.status, out.reason) == ("unconfirmed", "rollback-failed")
    # HEAD is still the step's commit: no row claims a state nobody knows (review finding 7)
    assert s.ws.head() != out.head0 and not (s.ws.root / XA).exists()
    assert {(r["why"], r["xml_state"], r["state"]) for r in out.files} == {("rollback-failed", "unknown", "unchanged")}
    assert all(r["java"] == [] and r["beans_java"] == [] for r in out.files) and out.head0
    assert out.commit == "" and out.results == []


def test_a_stop_request_between_the_asks_and_the_build_takes_back(tmp_path):
    s = Scenario(tmp_path)
    head0 = s.ws.head()
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    s.answers[XB] = [answer(text="class BBeanConfig {}")]
    calls = {"n": 0}

    def stop():
        calls["n"] += 1
        return "stopped" if calls["n"] > 2 else ""
    s.stop = stop
    out = s.run()
    assert (out.status, out.reason, out.builds) == ("not-applied", "stopped", 0)
    assert _clean_at(s, head0) and s.built == []
    assert {r["why"] for r in out.files} == {"stopped"}            # nothing was applied (review finding 12)


def test_a_dirty_tree_is_skipped_before_anything(tmp_path):
    s = Scenario(tmp_path)
    (s.ws.root / "pom.xml").write_text("<project>changed</project>\n", encoding="utf-8")
    out = s.run()
    assert (out.status, out.reason, out.asks) == ("skipped", "tree-dirty", 0) and s.asked == []


def test_no_llm_client_is_skipped_no_llm(tmp_path):
    s = Scenario(tmp_path)

    def broken():
        raise RuntimeError("no key")
    s.orch._bean_java_llm = broken
    out = s.run()
    assert (out.status, out.reason) == ("skipped", "no-llm") and s.asked == []


def test_a_missing_package_is_skipped_no_module(tmp_path, monkeypatch):
    s = Scenario(tmp_path)

    def missing():
        raise ImportError("no sbmig.beanjava")
    monkeypatch.setattr(bjs, "load_deps", missing)
    out = run_bean_java(s.orch, SimpleNamespace(project_name="shop"), [APP])
    assert (out.status, out.reason) == ("skipped", "no-module")


# ---------------------------------------------------------------- an exception in each deps call


@pytest.mark.parametrize("name, status, reason", [
    ("survey", "not-applied", "apply-failed"),
    ("signatures_for", "applied", ""),          # signatures are optional: the XML alone is sent
    ("ask", "not-applied", "apply-failed"),
    ("check_answer", "not-applied", "apply-failed"),
    ("plan_edits", "not-applied", "apply-failed"),
    ("counts", "applied", ""),                  # the rows stay, the counts are empty
    ("build", "not-applied", "build-failed"),
])
def test_an_exception_in_a_deps_call_never_leaves_the_step(tmp_path, name, status, reason):
    s = Scenario(tmp_path)
    head0 = s.ws.head()
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    s.answers[XB] = [answer(text="class BBeanConfig {}")]
    s.raise_in = name
    out = s.run()
    assert (out.status, out.reason) == (status, reason)
    if status != "applied":
        assert _clean_at(s, head0)
    if name == "counts":
        assert out.counts == {} and len(out.files) == 2


@pytest.mark.parametrize("name", ["problems_text", "blame", "compile_problems"])
def test_an_exception_in_a_later_deps_call_takes_everything_back(tmp_path, name):
    s = Scenario(tmp_path)
    head0 = s.ws.head()
    first = answer(text="class ABeanConfig { x }")
    if name == "problems_text":
        s.bad.add(id(first))
    s.answers[XA] = [first, answer(text="class ABeanConfig {}")]
    s.answers[XB] = [answer(text="class BBeanConfig {}")]
    s.builds = [_fail(JA)]
    s.raise_in = name
    out = s.run()
    if name == "compile_problems":
        # the re-ask still goes, with a short sentence instead of the compile errors
        assert out.status == "applied" and s.asked[-1][1] == ("the generated class did not compile",)
    else:
        assert out.status == "not-applied" and out.reason == "apply-failed" and _clean_at(s, head0)


def test_a_keyboard_interrupt_is_taken_back_and_raised_again(tmp_path):
    s = Scenario(tmp_path)
    head0 = s.ws.head()
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    s.answers[XB] = [answer(text="class BBeanConfig {}")]

    def build(label):
        raise KeyboardInterrupt
    s.orch._bean_java_build = build
    with pytest.raises(KeyboardInterrupt):
        s.run()
    assert _clean_at(s, head0) and not (s.ws.root / JA).exists()


def test_an_edit_through_a_link_is_refused_and_taken_back(tmp_path):
    s = Scenario(tmp_path, files=(XA,))
    head0 = s.ws.head()
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    outside = tmp_path / "outside"
    outside.mkdir()
    s.files[XA].target.java_path = "boot/link/ABeanConfig.java"
    (s.ws.root / "boot" / "link").symlink_to(outside, target_is_directory=True)
    s.ws.commit("link")
    head0 = s.ws.head()
    out = s.run()
    assert (out.status, out.reason) == ("not-applied", "apply-failed")
    assert not any(outside.iterdir()) and _clean_at(s, head0)


# ---------------------------------------------------------------- the success path by name: a replay answer


REPLAY_ANSWER = """boot/src/main/java/com/acme/ApplicationContextDaoBeanConfig.java
```java
package com.acme;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class ApplicationContextDaoBeanConfig {

    @Bean
    public ShopDao shopDao() {
        return new ShopDao();
    }
}
```
"""


def test_the_success_path_with_a_replay_answer_in_the_real_format_is_applied_built_and_committed(tmp_path):
    """The real package (survey, ask, checks, plan, blame, counts) with a recorded answer replayed through the real
    `ReplayResponder` (role `beanjava`, `match: "beanjava: <xml path>"`); only the build is a fake."""
    try:
        deps = bjs.load_deps()
    except (ImportError, AttributeError) as e:
        pytest.skip(f"sbmig.beanjava is not complete yet: {e}")
    from sbmig.core.config import Config
    from sbmig.fix.client import FakeLLMClient, ReplayResponder, load_replay_entries

    src = tmp_path / "src" / "app"
    xml = "boot/src/main/resources/legacy-config/applicationContext-dao.xml"
    (src / "boot/src/main/java/com/acme").mkdir(parents=True)
    (src / "boot/src/main/resources/legacy-config").mkdir(parents=True)
    (src / "pom.xml").write_text("<project/>\n", encoding="utf-8")
    (src / "boot/pom.xml").write_text("<project/>\n", encoding="utf-8")
    (src / APP).write_text(APP_TEXT.replace('        "classpath:legacy-config/a.xml",\n        '
                                            '"classpath:legacy-config/b.xml"\n',
                                            '        "classpath:legacy-config/applicationContext-dao.xml"\n'),
                           encoding="utf-8")
    (src / "boot/src/main/java/com/acme/ShopDao.java").write_text(
        "package com.acme;\n\npublic class ShopDao {\n    public ShopDao() {}\n}\n", encoding="utf-8")
    (src / xml).write_text(XML.format(name="shopDao", cls="ShopDao"), encoding="utf-8")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-beanjava-replay")
    ws.git_init()
    head0 = ws.head()
    replay = tmp_path / "replay"
    replay.mkdir()
    (replay / "llm-001.json").write_text(json.dumps({"replay_role": "beanjava", "match": f"beanjava: {xml}",
                                                     "response": REPLAY_ANSWER}), encoding="utf-8")
    responder = ReplayResponder(load_replay_entries(replay))
    cfg = Config.model_validate({"artifacts": {"parent": {"group_id": "com.example", "artifact_id": "base-parent",
                                                          "version": "1.0.0"}}})
    budget = LoopBudget(max_llm_calls=0, max_minutes=0)
    built: list[str] = []
    orch = SimpleNamespace(ws=ws, cfg=cfg, budget=budget, clock=time.monotonic)
    orch._tidy_stop_reason = lambda: ""
    orch._bean_java_llm = lambda: FakeLLMClient(responder)
    orch._bean_java_source_dirs = lambda: ["boot/src/main/java"]

    def build(label):
        built.append(label)
        return True, [ok_build("clean package")]
    orch._bean_java_build = build
    out = run_bean_java(orch, SimpleNamespace(project_name="shop"), [APP], deps=deps)
    assert responder.served == ["llm-001.json"]
    assert (out.status, out.reason, out.asks, out.builds) == ("applied", "", 1, 1), out.files
    assert built == ["beanjava1"] and out.commit == ws.head() != head0
    java = "boot/src/main/java/com/acme/ApplicationContextDaoBeanConfig.java"
    assert (ws.root / java).is_file() and "@Bean" in (ws.root / java).read_text(encoding="utf-8")
    row = out.files[0]
    assert row["state"] == "moved" and row["beans_java"] == ["shopDao"] and row["java"] == [java]
    assert row["xml_state"] == "deleted" and not (ws.root / xml).exists()
    assert "applicationContext-dao.xml" not in (ws.root / APP).read_text(encoding="utf-8")
    assert out.removed_locations == ["classpath:legacy-config/applicationContext-dao.xml"]


# ---------------------------------------------------------------- follow-ups: origins before the delete, pins


def test_the_origin_of_a_deleted_file_is_read_before_the_tree_changes(tmp_path):
    s = Scenario(tmp_path)
    seen = {}

    def origins():
        seen["xa_there"] = (s.ws.root / XA).is_file()
        seen["calls"] = seen.get("calls", 0) + 1
        return {XA: "DEV/src/a.xml", XB: "DEV/src/b.xml"}
    s.orch._bean_java_origins = origins
    s.answers[XA] = [answer(text="class ABeanConfig { x }"), answer(text="class ABeanConfig {}")]
    s.answers[XB] = [answer(text="class BBeanConfig {}")]
    s.builds = [_fail(JA)]
    out = s.run()
    assert out.status == "applied" and seen == {"xa_there": True, "calls": 1}
    assert out.deleted_origins == {XA: "DEV/src/a.xml"}


def test_a_step_that_deletes_nothing_reads_no_origins_and_an_unknown_origin_is_empty(tmp_path):
    s = Scenario(tmp_path)
    s.delete_a = False
    s.orch._bean_java_origins = lambda: (_ for _ in ()).throw(AssertionError("not asked"))
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    s.answers[XB] = [answer(text="class BBeanConfig {}")]
    assert s.run().deleted_origins == {}
    s2 = Scenario(tmp_path / "two", files=(XA,))
    s2.orch._bean_java_origins = lambda: None
    s2.answers[XA] = [answer(text="class ABeanConfig {}")]
    assert s2.run().deleted_origins == {XA: ""}


def test_a_taken_back_step_hands_no_origins(tmp_path):
    s = Scenario(tmp_path, files=(XA,))
    s.orch._bean_java_origins = lambda: {XA: "DEV/src/a.xml"}
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    s.builds = [_fail("pom.xml")]
    out = s.run()
    assert out.status == "not-applied" and out.deleted_origins == {}


def test_the_pins_go_to_the_survey_only_when_there_are_some(tmp_path):
    s = Scenario(tmp_path)
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    s.answers[XB] = [answer(text="class BBeanConfig {}")]
    s.run()
    assert s.survey_kw == {}
    s2 = Scenario(tmp_path / "two")
    s2.orch._bean_java_pinned = lambda: {XB: {"bService"}, XA: set()}
    s2.answers[XA] = [answer(text="class ABeanConfig {}")]
    s2.answers[XB] = [answer(text="class BBeanConfig {}")]
    s2.run()
    assert s2.survey_kw == {"pinned": {XB: {"bService"}}}


def test_an_unchanged_file_the_plan_reduced_keeps_its_xml_state_when_applied(tmp_path):
    s = Scenario(tmp_path)
    s.files[XB] = xml_file(XB, JB, ("bService",), why="nothing-offered")
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    real = s.plan_edits

    def plan(survey, accepted):
        p = real(survey, accepted)
        for r in p.rows:
            if r["xml"] == XB and accepted:
                r["xml_state"] = "reduced"
        return p
    s.plan_edits = plan
    out = s.run()
    assert out.status == "applied" and _rows(out)[XB]["state"] == "unchanged"
    assert _rows(out)[XB]["xml_state"] == "reduced" and _rows(out)[XB]["why"] == "nothing-offered"


PINNED_XML = """<?xml version="1.0" encoding="UTF-8"?>
<beans xmlns="http://www.springframework.org/schema/beans">
    <bean id="shopDao" class="com.acme.ShopDao"/>
    <bean id="dataSource" class="com.acme.ShopDao"/>
</beans>
"""


def test_a_pinned_bean_stays_its_file_is_never_deleted_and_its_item_is_unchanged(tmp_path):
    """The real package with a pin from an upgrade item: the pinned bean is not offered (stay reason `kept-by-run`),
    the replayed answer moves the other bean, the file is reduced and the item that names the pinned bean keeps
    its text after the upgrade record is corrected."""
    try:
        deps = bjs.load_deps()
    except (ImportError, AttributeError) as e:
        pytest.skip(f"sbmig.beanjava is not complete yet: {e}")
    from sbmig.core.config import Config
    from sbmig.core.models import UpgradeInfo
    from sbmig.fix.client import FakeLLMClient, ReplayResponder, load_replay_entries
    from sbmig.loop import upgrade as up

    src = tmp_path / "src" / "app"
    xml = "boot/src/main/resources/legacy-config/applicationContext-dao.xml"
    (src / "boot/src/main/java/com/acme").mkdir(parents=True)
    (src / "boot/src/main/resources/legacy-config").mkdir(parents=True)
    (src / "pom.xml").write_text("<project/>\n", encoding="utf-8")
    (src / "boot/pom.xml").write_text("<project/>\n", encoding="utf-8")
    (src / APP).write_text(APP_TEXT.replace('        "classpath:legacy-config/a.xml",\n        '
                                            '"classpath:legacy-config/b.xml"\n',
                                            '        "classpath:legacy-config/applicationContext-dao.xml"\n'),
                           encoding="utf-8")
    (src / "boot/src/main/java/com/acme/ShopDao.java").write_text(
        "package com.acme;\n\npublic class ShopDao {\n    public ShopDao() {}\n}\n", encoding="utf-8")
    (src / xml).write_text(PINNED_XML, encoding="utf-8")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-beanjava-pin")
    ws.git_init()
    replay = tmp_path / "replay"
    replay.mkdir()
    (replay / "llm-001.json").write_text(json.dumps({"replay_role": "beanjava", "match": f"beanjava: {xml}",
                                                     "response": REPLAY_ANSWER}), encoding="utf-8")
    item = {"code": "DATASOURCE_KEPT", "file": xml, "what": "bean-attributes: dataSource, destroy-method"}
    cfg = Config.model_validate({"artifacts": {"parent": {"group_id": "com.example", "artifact_id": "base-parent",
                                                          "version": "1.0.0"}}})
    orch = SimpleNamespace(ws=ws, cfg=cfg, budget=LoopBudget(max_llm_calls=0, max_minutes=0), clock=time.monotonic)
    orch._tidy_stop_reason = lambda: ""
    orch._bean_java_llm = lambda: FakeLLMClient(ReplayResponder(load_replay_entries(replay)))
    orch._bean_java_source_dirs = lambda: ["boot/src/main/java"]
    orch._bean_java_pinned = lambda: up.bean_java_pinned([item])
    orch._bean_java_build = lambda label: (True, [ok_build("clean package")])
    out = run_bean_java(orch, SimpleNamespace(project_name="shop"), [APP], deps=deps)
    assert (out.status, out.reason) == ("applied", ""), out.files
    row = out.files[0]
    assert row["xml_state"] == "reduced" and row["beans_java"] == ["shopDao"]
    assert {"name": "dataSource", "why": "kept-by-run"} in row["beans_xml"]
    text = (ws.root / xml).read_text(encoding="utf-8")
    assert 'id="dataSource"' in text and 'id="shopDao"' not in text
    info = UpgradeInfo(upgraded=True, items=[dict(item)], items_total=1)
    up.after_bean_java(info, SimpleNamespace(run_dir=tmp_path / "run"), [], out.removed_locations,
                       {xml: set(row["beans_java"])})
    assert info.items == [item] and info.items_total == 1


JNDI_XML = """<?xml version="1.0" encoding="UTF-8"?>
<beans xmlns="http://www.springframework.org/schema/beans">
    <bean id="shopDao" class="com.acme.ShopDao"/>
    <!-- MIGRATION-TODO: JNDI -->
    <bean id="dataSource" class="org.springframework.jndi.JndiObjectFactoryBean">
        <property name="jndiName" value="java:comp/env/jdbc/shop"/>
    </bean>
</beans>
"""


def test_the_jndi_datasource_the_restructure_named_stays_in_its_copy(tmp_path):
    """The real package with the full migration's pin: the restructure's record names the JNDI datasource it told the
    reader to remove (`conversion_facts["jndi_beans"]`); that bean is never offered and the copy is only reduced."""
    try:
        deps = bjs.load_deps()
    except (ImportError, AttributeError) as e:
        pytest.skip(f"sbmig.beanjava is not complete yet: {e}")
    from sbmig.core.config import Config
    from sbmig.core.interfaces import RestructureResult
    from sbmig.fix.client import FakeLLMClient, ReplayResponder, load_replay_entries
    from sbmig.loop import layout_facts as lf

    src = tmp_path / "src" / "app"
    xml = "boot/src/main/resources/legacy-config/applicationContext-dao.xml"
    (src / "boot/src/main/java/com/acme").mkdir(parents=True)
    (src / "boot/src/main/resources/legacy-config").mkdir(parents=True)
    (src / "pom.xml").write_text("<project/>\n", encoding="utf-8")
    (src / "boot/pom.xml").write_text("<project/>\n", encoding="utf-8")
    (src / APP).write_text(APP_TEXT.replace('        "classpath:legacy-config/a.xml",\n        '
                                            '"classpath:legacy-config/b.xml"\n',
                                            '        "classpath:legacy-config/applicationContext-dao.xml"\n'),
                           encoding="utf-8")
    (src / "boot/src/main/java/com/acme/ShopDao.java").write_text(
        "package com.acme;\n\npublic class ShopDao {\n    public ShopDao() {}\n}\n", encoding="utf-8")
    (src / xml).write_text(JNDI_XML, encoding="utf-8")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-beanjava-jndi")
    ws.git_init()
    replay = tmp_path / "replay"
    replay.mkdir()
    (replay / "llm-001.json").write_text(json.dumps({"replay_role": "beanjava", "match": f"beanjava: {xml}",
                                                     "response": REPLAY_ANSWER}), encoding="utf-8")
    res = RestructureResult(ok=True, mode="layout", generated_files=[APP, xml],
                            conversion_facts={"jndi_beans": ["dataSource (legacy-config/applicationContext-dao.xml)"]})
    assert lf.bean_java_pinned([res]) == {xml: {"dataSource"}}
    cfg = Config.model_validate({"artifacts": {"parent": {"group_id": "com.example", "artifact_id": "base-parent",
                                                          "version": "1.0.0"}}})
    orch = SimpleNamespace(ws=ws, cfg=cfg, budget=LoopBudget(max_llm_calls=0, max_minutes=0), clock=time.monotonic)
    orch._tidy_stop_reason = lambda: ""
    orch._bean_java_llm = lambda: FakeLLMClient(ReplayResponder(load_replay_entries(replay)))
    orch._bean_java_source_dirs = lambda: ["boot/src/main/java"]
    orch._bean_java_pinned = lambda: lf.bean_java_pinned([res])
    orch._bean_java_build = lambda label: (True, [ok_build("clean package")])
    out = run_bean_java(orch, SimpleNamespace(project_name="shop"), [APP], deps=deps)
    assert (out.status, out.reason) == ("applied", ""), out.files
    row = out.files[0]
    assert row["xml_state"] == "reduced" and row["beans_java"] == ["shopDao"]
    assert {"name": "dataSource", "why": "kept-by-run"} in row["beans_xml"]
    text = (ws.root / xml).read_text(encoding="utf-8")
    assert 'id="dataSource"' in text and "MIGRATION-TODO" in text and 'id="shopDao"' not in text


def test_the_restructure_pin_reads_only_its_record():
    from sbmig.core.interfaces import RestructureResult
    from sbmig.loop import layout_facts as lf
    gen = ["b/src/main/resources/legacy-config/x.xml", "b/src/main/java/A.java"]
    rows = ["ds (legacy-config/x.xml)", "jndi-lookup (legacy-config/x.xml)", "lost (legacy-config/gone.xml)", "bad"]
    ok = RestructureResult(ok=True, mode="layout", generated_files=gen, conversion_facts={"jndi_beans": rows})
    failed = RestructureResult(ok=False, mode="layout", generated_files=gen, conversion_facts={"jndi_beans": rows})
    assert lf.bean_java_pinned([ok, failed]) == {gen[0]: {"ds", "jndi-lookup"}}
    assert lf.bean_java_pinned([RestructureResult(ok=True, mode="layout")]) == {}


def test_a_time_budget_before_the_apply_records_time_budget(tmp_path):
    s = Scenario(tmp_path)
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    s.answers[XB] = [answer(text="class BBeanConfig {}")]
    calls = {"n": 0}

    def stop():
        calls["n"] += 1
        return "time-budget" if calls["n"] > 2 else ""
    s.stop = stop
    out = s.run()
    assert (out.status, out.reason) == ("not-applied", "time-budget") and {r["why"] for r in out.files} == {"time-budget"}


def test_an_unconfirmed_step_before_any_write_claims_nothing_unknown(tmp_path):
    s = Scenario(tmp_path, files=(XA,))
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    s.stop = lambda: "stopped" if s.asked else ""
    s.ws.is_dirty = lambda: bool(s.asked)                  # the tree looks changed after the ask: settle fails
    out = s.run()
    assert out.status == "unconfirmed" and {r["xml_state"] for r in out.files} == {"kept"}
    assert {r["why"] for r in out.files} == {"stopped"}


def test_an_unconfirmed_step_marks_only_the_files_it_touched(tmp_path):
    s = Scenario(tmp_path)
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    s.answers[XB] = [answer("no-answer")]
    s.builds = [_fail("pom.xml")]
    s.revert_fails = True
    out = s.run()
    rows = _rows(out)
    assert rows[XA]["xml_state"] == "unknown" and rows[XA]["why"] == "rollback-failed"
    assert rows[XB]["xml_state"] == "kept" and rows[XB]["why"] == "no-answer"


def test_a_folder_the_deletes_emptied_is_removed_and_comes_back_on_a_take_back(tmp_path):
    s = Scenario(tmp_path, files=(XA,))
    (s.ws.root / XB).unlink()
    s.ws.commit("one file")
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    out = s.run()
    assert out.status == "applied" and not (s.ws.root / RES).exists() and (s.ws.root / "boot/src/main").is_dir()
    s2 = Scenario(tmp_path / "two", files=(XA,))
    (s2.ws.root / XB).unlink()
    s2.ws.commit("one file")
    s2.answers[XA] = [answer(text="class ABeanConfig {}")]
    s2.builds = [_fail("pom.xml")]
    assert s2.run().status == "not-applied" and (s2.ws.root / XA).is_file()


def test_no_file_to_offer_is_nothing_to_ask_and_the_llm_is_never_asked(tmp_path):
    s = Scenario(tmp_path)
    s.files[XA] = xml_file(XA, JA, ("aDao",), why="nothing-offered")
    s.files[XB] = xml_file(XB, JB, ("bService",), why="nothing-offered")
    out = s.run()
    assert (out.status, out.reason, out.asks, out.builds) == ("not-applied", "nothing-to-ask", 0, 0)
    assert s.asked == [] and s.built == [] and {r["why"] for r in out.files} == {"nothing-offered"}


def test_a_withheld_only_file_is_nothing_to_ask_and_an_asked_one_is_nothing_accepted(tmp_path):
    s = Scenario(tmp_path, files=(XA,))
    s.answers[XA] = [answer("not-sent", reason="not-checked-for-secrets")]
    assert s.run().reason == "nothing-to-ask"                   # nothing was sent
    s2 = Scenario(tmp_path / "two", files=(XA,))
    s2.answers[XA] = [answer("no-answer")]
    out = s2.run()
    assert (out.reason, out.asks) == ("nothing-accepted", 1)
    assert "nothing-to-ask" in bjs.REASONS and "nothing-accepted" in bjs.REASONS


def test_each_check_gets_the_paths_the_other_accepted_answers_write(tmp_path):
    s = Scenario(tmp_path)
    seen: list = []

    def check(survey, file, ans, *, written=()):
        seen.append((file.path, tuple(written)))
        return []
    s.check_answer = check
    real_ask = s.ask
    asked_with: list = []

    def ask(llm, cfg, file, sigs, *, metadata, previous=None, problems=(), written=()):
        asked_with.append((file.path, tuple(written)))
        return real_ask(llm, cfg, file, sigs, metadata=metadata, previous=previous, problems=problems)
    s.ask = ask
    s.answers[XA] = [SimpleNamespace(status="ok", reason="", files={JA: "class A {}", "boot/x/Helper.java": "h"},
                                     kept=())]
    s.answers[XB] = [answer(text="class BBeanConfig {}", path=JB)]
    out = s.run()
    assert out.status == "applied"
    assert seen == [(XA, ()), (XB, (JA, "boot/x/Helper.java"))]            # in accepting order
    assert asked_with == seen                                             # the prompt lists them too


def test_a_check_without_the_keyword_is_called_as_before(tmp_path):
    s = Scenario(tmp_path)
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    s.answers[XB] = [answer(text="class BBeanConfig {}")]
    assert s.run().status == "applied"                       # Scenario.check_answer / ask have no `written`


def test_a_budget_of_one_call_moves_the_first_file_and_leaves_the_second_unasked(tmp_path):
    """What the second review saw hold (p10_budgets R-budget): one LLM call, two files."""
    s = Scenario(tmp_path, max_llm=1)
    s.answers[XA] = [answer(text="class ABeanConfig {}")]
    s.answers[XB] = [answer(text="class BBeanConfig {}")]
    out = s.run()
    rows = _rows(out)
    assert (out.status, out.asks) == ("applied", 1)
    assert rows[XA]["state"] == "moved" and rows[XA]["asks"] == 1
    assert (rows[XB]["state"], rows[XB]["why"], rows[XB]["asks"]) == ("unchanged", "llm-budget", 0)


def _helper_answer(xml_stem_class: str, bean: str, cls: str) -> str:
    return (f"boot/src/main/java/com/acme/{xml_stem_class}.java\n```java\npackage com.acme;\n\n"
            "import org.springframework.context.annotation.Bean;\nimport org.springframework.context.annotation."
            f"Configuration;\n\n@Configuration\npublic class {xml_stem_class} {{\n\n    @Bean\n    public {cls} "
            f"{bean}() {{\n        return Helpers.make(new {cls}());\n    }}\n}}\n```\n"
            "boot/src/main/java/com/acme/Helpers.java\n```java\npackage com.acme;\n\nfinal class Helpers {\n"
            "    static <T> T make(T t) {\n        return t;\n    }\n}\n```\n")


def _renamed_helper(text: str, n: int) -> str:
    return text.replace("Helpers", f"Helpers{n}")


def test_three_files_whose_answers_name_the_same_helper_are_all_moved(tmp_path):
    """Second review, finding B: every first answer writes `Helpers.java`. The second and third are refused at ask
    time with `path-taken` (the paths the answers accepted so far write), asked once more, and all three move."""
    try:
        deps = bjs.load_deps()
    except (ImportError, AttributeError) as e:
        pytest.skip(f"sbmig.beanjava is not complete yet: {e}")
    if not bjs._takes(deps.check_answer, "written"):
        pytest.fail("sbmig.beanjava.check_answer has no `written` keyword yet")
    from sbmig.core.config import Config
    from sbmig.fix.client import FakeLLMClient, ReplayResponder, load_replay_entries

    src = tmp_path / "src" / "app"
    (src / "boot/src/main/java/com/acme").mkdir(parents=True)
    (src / "boot/src/main/resources/legacy-config").mkdir(parents=True)
    (src / "pom.xml").write_text("<project/>\n", encoding="utf-8")
    (src / "boot/pom.xml").write_text("<project/>\n", encoding="utf-8")
    names = [("a", "aDao", "ADao"), ("b", "bDao", "BDao"), ("c", "cDao", "CDao")]
    lits = ",\n".join(f'        "classpath:legacy-config/{x}.xml"' for x, _b, _c in names)
    (src / APP).write_text(APP_TEXT.replace('        "classpath:legacy-config/a.xml",\n        '
                                            '"classpath:legacy-config/b.xml"\n', lits + "\n"), encoding="utf-8")
    replay = tmp_path / "replay"
    replay.mkdir()
    n = 0
    for x, bean, cls in names:
        (src / f"boot/src/main/java/com/acme/{cls}.java").write_text(
            f"package com.acme;\n\npublic class {cls} {{\n    public {cls}() {{}}\n}}\n", encoding="utf-8")
        (src / f"boot/src/main/resources/legacy-config/{x}.xml").write_text(XML.format(name=bean, cls=cls),
                                                                            encoding="utf-8")
        first = _helper_answer(f"{x.upper()}BeanConfig", bean, cls)
        for text in (first, _renamed_helper(first, ord(x))):
            n += 1
            (replay / f"llm-{n:03d}.json").write_text(json.dumps({
                "replay_role": "beanjava", "match": f"beanjava: boot/src/main/resources/legacy-config/{x}.xml",
                "response": text}), encoding="utf-8")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-beanjava-helpers")
    ws.git_init()
    cfg = Config.model_validate({"artifacts": {"parent": {"group_id": "com.example", "artifact_id": "base-parent",
                                                          "version": "1.0.0"}}})
    orch = SimpleNamespace(ws=ws, cfg=cfg, budget=LoopBudget(max_llm_calls=0, max_minutes=0), clock=time.monotonic)
    orch._tidy_stop_reason = lambda: ""
    orch._bean_java_llm = lambda: FakeLLMClient(ReplayResponder(load_replay_entries(replay)))
    orch._bean_java_source_dirs = lambda: ["boot/src/main/java"]
    orch._bean_java_build = lambda label: (True, [ok_build("clean package")])
    out = run_bean_java(orch, SimpleNamespace(project_name="shop"), [APP], deps=deps)
    assert out.status == "applied", out.files
    rows = {r["xml"].rsplit("/", 1)[-1]: r for r in out.files}
    assert {k: (r["state"], r["asks"]) for k, r in rows.items()} == {"a.xml": ("moved", 1), "b.xml": ("moved", 2),
                                                                      "c.xml": ("moved", 2)}
    tries = [e for e in journal_events(ws) if e.get("event") == "bean_java_try"]
    assert [e.get("findings") for e in tries if e["status"] == "refused"] == [["path-taken"], ["path-taken"]]
    helpers = sorted(p.name for p in (ws.root / "boot/src/main/java/com/acme").glob("Helpers*.java"))
    assert len(helpers) == 3


def test_a_compile_re_ask_does_not_see_its_own_paths_and_a_taken_back_file_frees_its_paths(tmp_path):
    s = Scenario(tmp_path)
    seen: list = []

    def check(survey, file, ans, *, written=()):
        seen.append((file.path, tuple(written)))
        return []
    s.check_answer = check
    s.answers[XA] = [answer(text="class ABeanConfig { x }", path=JA), answer(text="class ABeanConfig {}", path=JA)]
    s.answers[XB] = [answer(text="class BBeanConfig {}", path=JB)]
    s.builds = [_fail(JA)]
    assert s.run().status == "applied"
    assert seen == [(XA, ()), (XB, (JA,)), (XA, (JB,))]                    # the re-ask of a.xml: only b's path
