"""v2.1z-cs: after the last build passed, the leftovers of an end-of-life library are finished through the fix loop's
own machinery (`Orchestrator._library_completion`, `sbmig.loop.completion.CompletionLoop`).

Every scenario drives the REAL orchestrator (both engines where the engine matters) with the fake Maven / script
runner of tests/loop/fakes.py and a fake LLM that returns a scripted answer. The detectors are the real ones of
knowledge/libraries/completion.yml. Pinned: each state, the reuse of a stored script without an LLM call, the
roll-back after a try that breaks the build, the order of the steps, an MSA plan, and that a completion is never
a verdict (no error entry, no unresolved / open count, the run stays a success)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from sbmig.analyze.leftovers import find_leftovers, leftover_l2
from sbmig.cli import run_exit_code
from sbmig.core.models import CaseType, LibraryUsage, LLMUsage, Phase, ScriptProposal
from sbmig.core.workspace import Workspace
from sbmig.loop.completion import COMPLETION_SCOPE, completion_case_id
from sbmig.report.result_line import report_result_line

from .fakes import (
    FakeBuildRunner,
    FakeFixer,
    FakeKB,
    bad_build,
    compile_error,
    journal_events,
    make_profile,
    ok_build,
    script,
    v2_msa_plan,
)
from .test_orchestrator import make_orch
from .test_orchestrator_framework import direct_use, fw_profile, reduced_plan

ENGINES = ["graph", "inline"]
SVC = "src/main/java/com/x/Svc.java"
BROKE = "completion broke the build"
POM = ("<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>demo</artifactId>"
       "<version>1</version><dependencies><dependency><groupId>org.springframework.boot</groupId>"
       "<artifactId>spring-boot-starter-aspectj</artifactId></dependency></dependencies></project>\n")
JAVA = """package com.x;
import io.github.resilience4j.circuitbreaker.annotation.CircuitBreaker;
public class {cls} {{
    @CircuitBreaker(name = "default", fallbackMethod = "fb")
    public String get(String id) {{ return id; }}
    public String fb(String id) {{ return "fallback"; }}
}}
"""
FIX_ONE = 'p.replace({path!r}, "fb(String id)", "fb(String id, Throwable t)")'


def project(tmp_path: Path, classes=("Svc",), root: str = "") -> Path:
    src = tmp_path / "src" / "demo"
    base = src / root if root else src
    for cls in classes:
        p = base / f"src/main/java/com/x/{cls}.java"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(JAVA.format(cls=cls))
    (base / "pom.xml").write_text(POM)
    if root:
        (src / "pom.xml").write_text("<project><artifactId>agg</artifactId><modules><module>" + root
                                     + "</module></modules></project>\n")
    return src


def hystrix_profile(case=CaseType.SPRING_BOOT):
    p = make_profile(case)
    p.libraries = [LibraryUsage(name="hystrix", version="1.5.18", evidence=["pom:com.netflix.hystrix:hystrix-core"])]
    return p


def builds(ws):
    """The fake Maven: any file containing BROKEN fails the build (compile error in that file)."""
    def fn(w, call):
        bad = [f for f in w.glob("*.java") if "BROKEN" in w.read(f)]
        return bad_build(*[compile_error(f, msg=BROKE) for f in bad]) if bad else ok_build()
    return FakeBuildRunner(ws, fn=fn)


def answer(body: str, analysis="the fallback lacks a Throwable", calls=1) -> ScriptProposal:
    return script(body, analysis=analysis, calls=calls)


def decline(reason="the fallback already takes the exception through a varargs parameter") -> ScriptProposal:
    return ScriptProposal(code="", analysis="nothing to change here", blocked_reason=f"nothing to change: {reason}",
                          model="fake-model", llm_usage=LLMUsage(model="fake-model", calls=1))


def setup(cfg, tmp_path, *, engine="graph", classes=("Svc",), fixer=None, kb=None, max_llm=2, profile=None,
          plan=None, clock=None, build=None, enabled=True, root=""):
    c = cfg.model_copy(deep=True)
    c.loop.engine = engine
    c.completion.max_llm_tries = max_llm
    c.completion.enabled = enabled
    ws = Workspace.from_input(project(tmp_path, classes, root), tmp_path / "out", run_id="t-eol")
    kw = {"clock": clock} if clock is not None else {}
    orch = make_orch(c, ws, profile=profile or hystrix_profile(), plan=plan, build=build or builds(ws),
                     fixer=fixer or FakeFixer(), kb=kb or FakeKB(), **kw)
    return orch, ws


def events(ws, name):
    return [e for e in journal_events(ws) if e.get("event") == name]


def subjects(ws):
    return ws._git("log", "--reverse", "--format=%s").stdout.splitlines()


def verify_head(ws):
    """The commit the verify build saw (the last commit before any completion commit)."""
    log = ws._git("log", "--format=%H %s").stdout.splitlines()
    return next(h.split()[0] for h in log if " fix(" not in h)


def assert_never_a_verdict(report, ws, kb):
    assert report.success is True and report.build_passed is True and run_exit_code(report) == 0
    line = report_result_line(report)
    assert " exit=0 build=ok unresolved=0 blocked=0" in line
    assert report.unresolved == [] and report.blocked == []
    assert not any(BROKE in (e.message or "") for e in report.error_entries)
    assert sum(len(pr.attempts) for pr in report.phases) == 0
    assert not any(BROKE in json.dumps(getattr(e, "model_dump", lambda: e)(), default=str)
                   for batch in kb.recorded for e in batch)
    errs = ws.run_dir / "errors.jsonl"
    assert not errs.exists() or BROKE not in errs.read_text(encoding="utf-8")
    assert not events(ws, "verify_loop_start")
    stored = json.loads((ws.run_dir / "report.json").read_text(encoding="utf-8"))
    assert stored["success"] is True


# ---------------------------------------------------------------------------------------------- the states
@pytest.mark.parametrize("engine", ENGINES)
def test_finished_by_a_new_script(cfg, tmp_path, engine):
    fixer = FakeFixer(scripts=[answer(FIX_ONE.format(path=SVC))])
    kb = FakeKB()
    orch, ws = setup(cfg, tmp_path, engine=engine, fixer=fixer, kb=kb)
    report = orch.run()
    [rec] = report.library_completions
    rows = [(r.kind, r.file, r.what) for r in rec.before]
    assert rows == [("usage", SVC, "hystrix.fallback-throwable")]
    l2 = "eol|hystrix|usage:hystrix.fallback-throwable"
    cid = completion_case_id("hystrix", l2)
    assert cid.startswith("eol-hystrix-")
    assert (rec.state, rec.why, rec.tries, rec.after) == ("finished", "", 1, [])
    assert rec.by == [f"script:{cid}:v1"]
    assert "fb(String id, Throwable t)" in (ws.root / SVC).read_text()
    assert f"fix(script:{cid}:v1 new): {cid}" in subjects(ws)
    # the stored version carries the completion L2 and the run's credit
    store = kb.cases
    assert store.added[0][0] == cid and store.added[0][2]["l2"] == l2
    assert store.credits == [(cid, 1, "build_ok", store.credits[0][3])]
    # the prompt: the leftovers as the case's errors, the lead and the note section as guidance
    cluster, ctx = fixer.script_calls[0]
    assert cluster.case_id == cid and [e.file for e in cluster.errors] == [SVC]
    assert "hystrix.fallback-throwable" in cluster.errors[0].message and cluster.errors[0].line == 4
    lead = "\n".join(ctx.advisory_hints)
    assert "COMPLETION TASK" in lead and "nothing to change" in lead
    assert "usage `hystrix.fallback-throwable`" in lead          # the note section `completion: hystrix`
    # journal and record; the completion build is one round of the final builds
    [ev] = events(ws, "library_completion")
    assert ev["state"] == "finished" and ev["library"] == "hystrix" and ev["before"] == 1 and ev["after"] == 0
    assert [e["label"] for e in events(ws, "library_completion_build")] == ["eol1"]
    assert report.llm_usage.calls >= 1 and " llm=1 " in report_result_line(report)
    assert orch._verify_results[-1].ok and report.final_build.ok
    stored = json.loads((ws.run_dir / "report.json").read_text(encoding="utf-8"))
    assert stored["library_completions"][0]["state"] == "finished"
    assert_never_a_verdict(report, ws, kb)
    # the advisory follows the final tree: nothing left -> replaced
    hy = next(f for f in report.advisories if f.advisory_id == "hystrix")
    assert hy.outcome == "replaced"


def test_partly(cfg, tmp_path):
    other = "src/main/java/com/x/Other.java"
    fixer = FakeFixer(scripts=[answer(FIX_ONE.format(path=SVC))])
    orch, ws = setup(cfg, tmp_path, classes=("Svc", "Other"), fixer=fixer, max_llm=1)
    report = orch.run()
    [rec] = report.library_completions
    assert rec.state == "partly" and len(rec.before) == 2 and rec.tries == 1
    assert [(r.file, r.what) for r in rec.after] == [(other, "hystrix.fallback-throwable")]
    assert report.success is True
    hy = next(f for f in report.advisories if f.advisory_id == "hystrix")
    assert hy.outcome == "still-present" and any(n.startswith("completion: leftovers remain") for n in hy.notes)


@pytest.mark.parametrize("engine", ENGINES)
def test_not_finished_rolls_back_a_try_that_breaks_the_build(cfg, tmp_path, engine):
    fixer = FakeFixer(scripts=[answer(f'p.write({SVC!r}, "class Svc {{ BROKEN }}")')])
    kb = FakeKB()
    orch, ws = setup(cfg, tmp_path, engine=engine, fixer=fixer, kb=kb, max_llm=1)
    report = orch.run()
    [rec] = report.library_completions
    assert (rec.state, rec.why, rec.tries, rec.by) == ("not-finished", "build-failed", 1, [])
    assert rec.after == rec.before
    # the tree is the tree of the last passed build, the delivered build is the verify build
    assert "Throwable" not in (ws.root / SVC).read_text() and "BROKEN" not in (ws.root / SVC).read_text()
    assert not ws.is_dirty()
    assert ws._git("diff", "--stat", verify_head(ws), "HEAD").stdout.strip() == ""
    assert [e["ok"] for e in events(ws, "library_completion_build")] == [False]
    assert kb.cases.credits[0][2] == "regressed"
    assert_never_a_verdict(report, ws, kb)


def test_nothing_to_change_is_a_result(cfg, tmp_path):
    fixer = FakeFixer(scripts=[decline()])
    orch, ws = setup(cfg, tmp_path, fixer=fixer)
    report = orch.run()
    [rec] = report.library_completions
    assert rec.state == "not-finished" and rec.why.startswith("nothing-to-change: ")
    assert "varargs" in rec.why and rec.tries == 1 and len(fixer.script_calls) == 1   # not asked again
    assert report.success is True and report.blocked == []


def test_no_improvement_tries_up_to_the_cap(cfg, tmp_path):
    noop = answer('p.write("src/main/java/com/x/Note.java", "class Note {}")')
    fixer = FakeFixer(scripts=[noop, answer('p.write("src/main/java/com/x/Note2.java", "class Note2 {}")')])
    orch, ws = setup(cfg, tmp_path, fixer=fixer, max_llm=2)
    report = orch.run()
    [rec] = report.library_completions
    assert (rec.state, rec.why, rec.tries) == ("not-finished", "no-improvement", 2)
    assert [ctx.script_mode for _, ctx in fixer.script_calls] == ["new", "augment"]
    assert not (ws.root / "src/main/java/com/x/Note.java").exists()


# ---------------------------------------------------------------------------------------------- skipped
def test_skipped_disabled(cfg, tmp_path):
    fixer = FakeFixer()
    orch, ws = setup(cfg, tmp_path, fixer=fixer, enabled=False)
    report = orch.run()
    [rec] = report.library_completions
    assert (rec.state, rec.why, rec.tries) == ("skipped", "disabled", 0) and len(rec.after) == 1
    assert fixer.script_calls == [] and not events(ws, "library_completion_build")


def test_skipped_without_llm_and_stored_script(cfg, tmp_path):
    class NoScripts:                                      # a tier-2 fixer without propose_script
        pass
    orch, ws = setup(cfg, tmp_path, fixer=NoScripts())
    report = orch.run()
    [rec] = report.library_completions
    assert (rec.state, rec.why) == ("skipped", "no-llm") and report.success is True


def test_skipped_on_a_stop_request(cfg, tmp_path):
    fixer = FakeFixer()
    orch, ws = setup(cfg, tmp_path, fixer=fixer)
    orig = orch.build_runner.fn

    def stop_at_verify(w, call):
        if call["label"].startswith("verify"):
            w.stop_request_path.write_text("stop")
        return orig(w, call)
    orch.build_runner.fn = stop_at_verify
    report = orch.run()
    [rec] = report.library_completions
    assert (rec.state, rec.why) == ("skipped", "stopped") and fixer.script_calls == []
    assert report.success is True


def test_skipped_on_the_time_budget(cfg, tmp_path):
    now = [0.0]
    fixer = FakeFixer()
    orch, ws = setup(cfg, tmp_path, fixer=fixer, clock=lambda: now[0])
    orig = orch.build_runner.fn

    def late(w, call):
        if call["label"].startswith("verify"):
            now[0] = 10 ** 9
        return orig(w, call)
    orch.build_runner.fn = late
    report = orch.run()
    [rec] = report.library_completions
    assert (rec.state, rec.why) == ("skipped", "time-budget") and fixer.script_calls == []


def test_stop_request_after_the_try_puts_it_back(cfg, tmp_path):
    def fix_then_stop(w, cluster, ctx):
        w.stop_request_path.write_text("stop")
        return answer(FIX_ONE.format(path=SVC))
    orch, ws = setup(cfg, tmp_path, fixer=FakeFixer(script_fn=fix_then_stop))
    report = orch.run()
    [rec] = report.library_completions
    assert (rec.state, rec.why) == ("not-finished", "stopped")
    assert "Throwable" not in (ws.root / SVC).read_text() and not events(ws, "library_completion_build")


# ---------------------------------------------------------------------------------------------- reuse
def test_a_stored_script_is_reused_without_an_llm_call(cfg, tmp_path):
    kb = FakeKB()
    l2 = "eol|hystrix|usage:hystrix.fallback-throwable"
    cid = completion_case_id("hystrix", l2)
    code = "# sbmig-fix\ndef fix(p):\n    for f in p.files('**/*.java'):\n" \
           "        p.replace(f, 'fb(String id)', 'fb(String id, Throwable t)')\n"
    kb.cases.seed(cid, code)

    class NoAsk(FakeFixer):
        def propose_script(self, ws, cluster, ctx):
            raise AssertionError("the LLM must not be asked")
    orch, ws = setup(cfg, tmp_path, fixer=NoAsk(), kb=kb)
    report = orch.run()
    [rec] = report.library_completions
    assert (rec.state, rec.tries, rec.by) == ("finished", 0, [f"script:{cid}:v1"])
    assert kb.cases.credits[-1][:3] == (cid, 1, "build_ok")
    assert f"fix(script:{cid}:v1 reuse): {cid}" in subjects(ws)
    assert " llm=0 " in report_result_line(report)


def test_real_kb_round_trip_second_project_reuses(cfg, tmp_path):
    """Run 1 stores the LLM's completion script in a file KB; run 2 on another project reuses it, no LLM call;
    a build error never sees the completion case (FileKnowledgeBase.match)."""
    from sbmig.core.models import ErrorCluster, ErrorKind
    from sbmig.errors.cases import CaseStore
    from sbmig.kb.store import FileKnowledgeBase

    c = cfg.model_copy(deep=True)
    c.kb.dir = str(tmp_path / "kb")
    kb1 = FileKnowledgeBase(c)
    fixer = FakeFixer(scripts=[answer("for f in p.files('**/*.java'):\n"
                                      "    p.replace(f, 'fb(String id)', 'fb(String id, Throwable t)')")])
    orch, ws = setup(c, tmp_path / "one", fixer=fixer, kb=kb1)
    r1 = orch.run()
    assert r1.library_completions[0].state == "finished"
    cid = completion_case_id("hystrix", "eol|hystrix|usage:hystrix.fallback-throwable")
    store = CaseStore(tmp_path / "kb", c)
    [s] = store.scripts(cid)
    assert s.scope == COMPLETION_SCOPE and store.find(cid).l2 == "eol|hystrix|usage:hystrix.fallback-throwable"

    class NoAsk(FakeFixer):
        def propose_script(self, ws, cluster, ctx):
            raise AssertionError("the LLM must not be asked")
    other = hystrix_profile()
    other.name = "another-project"
    orch2, ws2 = setup(c, tmp_path / "two", classes=("Other",), fixer=NoAsk(), kb=FileKnowledgeBase(c),
                       profile=other)
    r2 = orch2.run()
    rec = r2.library_completions[0]
    assert (rec.state, rec.tries, rec.by) == ("finished", 0, [f"script:{cid}:v1"])
    s2 = CaseStore(tmp_path / "kb", c).scripts(cid)[0]
    assert s2.status == "proven" and s2.successes == 2
    # a build-error cluster that somehow carried the completion id gets no hit from it
    cl = ErrorCluster(id="x", kind=ErrorKind.COMPILE, errors=[], case_id=cid)
    assert FileKnowledgeBase(c).match(cl).case_hits == []


# ---------------------------------------------------------------------------------------------- order and scope
def test_order_after_verify_before_tidy_and_root_removal(cfg, tmp_path, monkeypatch):
    calls: list[str] = []
    fixer = FakeFixer(scripts=[answer(FIX_ONE.format(path=SVC))])
    orch, ws = setup(cfg, tmp_path, fixer=fixer)
    real = orch._library_completion

    def spy(name, fn=None):
        def inner(*a, **kw):
            calls.append(name)
            return fn(*a, **kw) if fn else None
        return inner
    monkeypatch.setattr(orch, "_library_completion", spy("completion", real))
    monkeypatch.setattr(orch, "_version_tidy", spy("tidy"))
    monkeypatch.setattr(orch, "_remove_generated_root", spy("root"))
    orig = orch.build_runner.fn

    def note(w, call):
        calls.append(call["label"])
        return orig(w, call)
    orch.build_runner.fn = note
    orch.run()
    first = calls.index("completion")
    assert "verify" in calls[:first]
    assert calls[first:first + 3] == ["completion", "eol1", "tidy"] and calls[first + 3] == "root"


@pytest.mark.parametrize("how", ["dry-run", "stop-after", "failed", "reduced"])
def test_not_run(cfg, tmp_path, how):
    fixer = FakeFixer()
    kw = {}
    if how == "failed":
        def always_bad(w, call):
            return bad_build(compile_error(SVC, msg="still broken"))
        kw["build"] = None
    if how == "reduced":
        kw.update(plan=reduced_plan(jsp=False), profile=fw_profile(direct_use()))
    orch, ws = setup(cfg, tmp_path, fixer=fixer, **kw)
    if how == "failed":
        orch.build_runner.fn = always_bad
        orch.cfg.loop.phases["verify"].max_iterations = 1
    if how == "reduced":
        orch.cfg.framework.artifacts = ["example-fw-core"]
    run_kw = {"dry_run": True} if how == "dry-run" else {"stop_after": Phase.VERIFY} if how == "stop-after" else \
        {"framework_mode": "reduced"} if how == "reduced" else {}
    report = orch.run(**run_kw)
    assert report.library_completions == []
    assert not events(ws, "library_completion_build")
    assert all(not str(ctx.case_id or "").startswith("eol-") for _, ctx in fixer.script_calls)
    if how == "stop-after":
        [ev] = events(ws, "library_completion")
        assert ev["ran"] is False and ev["why"] == "stop_after=verify"
    if how == "failed":
        assert report.success is False


def test_no_leftover_no_record(cfg, tmp_path):
    fixer = FakeFixer()
    orch, ws = setup(cfg, tmp_path, fixer=fixer)
    (ws.root / SVC).write_text(JAVA.format(cls="Svc").replace("fb(String id)", "fb(String id, Throwable t)"))
    ws.commit("fixture: finished already")
    report = orch.run()
    assert report.library_completions == [] and fixer.script_calls == []


def test_library_not_found_by_the_analyzer_is_not_touched(cfg, tmp_path):
    fixer = FakeFixer()
    orch, ws = setup(cfg, tmp_path, fixer=fixer, profile=make_profile())
    report = orch.run()
    assert report.library_completions == [] and fixer.script_calls == []


def test_msa_rebuilds_every_service(cfg, tmp_path):
    src = tmp_path / "src" / "demo"
    for svc in ("svc-a", "svc-b"):
        p = src / svc / "src/main/java/com/x/Svc.java"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(JAVA.format(cls="Svc"))
        (src / svc / "pom.xml").write_text(POM)
    c = cfg.model_copy(deep=True)
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-msa")
    fixer = FakeFixer(scripts=[answer("for f in p.files('**/*.java'):\n"
                                      "    p.replace(f, 'fb(String id)', 'fb(String id, Throwable t)')")])
    orch = make_orch(c, ws, plan=v2_msa_plan(), profile=hystrix_profile(CaseType.MSA), build=builds(ws),
                     fixer=fixer, kb=FakeKB())
    report = orch.run()
    [rec] = report.library_completions
    assert rec.state == "finished" and {r.file for r in rec.before} == {
        "svc-a/src/main/java/com/x/Svc.java", "svc-b/src/main/java/com/x/Svc.java"}
    assert [e["target"] for e in events(ws, "library_completion_build")] == ["svc-a", "svc-b"]
    assert [r.ok for r in orch._verify_results] == [True, True] and report.success is True


def test_detectors_agree_with_the_record(cfg, tmp_path):
    fixer = FakeFixer(scripts=[decline()])
    orch, ws = setup(cfg, tmp_path, fixer=fixer)
    report = orch.run()
    rec = report.library_completions[0]
    now = find_leftovers(ws, orch.cfg, ["hystrix"])
    assert [(r.kind, r.file, r.what) for r in now] == [(r.kind, r.file, r.what) for r in rec.after]
    assert leftover_l2("hystrix", now) == "eol|hystrix|usage:hystrix.fallback-throwable"


def test_the_packed_prompt_carries_leftovers_files_note_and_pom(cfg, tmp_path):
    """The prompt the real packer builds from the completion case: the leftover lines, the source with its line,
    the module pom for a pom-side rule, the lead with the note section, the library's migration note."""
    from sbmig.fix.context import ContextPacker

    seen = {}

    def capture(w, cluster, ctx):
        seen["packed"] = ContextPacker(orch.cfg).pack_script(w, cluster, ctx, ctx.profile_summary)
        return decline()
    orch, ws = setup(cfg, tmp_path, fixer=FakeFixer(script_fn=capture))
    (ws.root / "pom.xml").write_text(POM.replace("spring-boot-starter-aspectj", "spring-boot-starter-web"))
    ws.commit("fixture: no AOP starter")
    report = orch.run()
    assert report.library_completions, (report.success, report.flags, [p.ok for p in report.phases])
    packed = seen["packed"]
    titles = [t for t, _ in packed.sections]
    text = packed.text if hasattr(packed, "text") else "\n".join(b for _, b in packed.sections)
    assert any(t.startswith("Errors of this case") for t in titles)
    assert "hystrix.aspect-starter" in text and "hystrix.fallback-throwable" in text
    assert SVC in packed.files_included
    assert any(t.startswith("POM (pom.xml)") for t in titles)
    assert "COMPLETION TASK" in text and "spring-boot-starter-aspectj" in text
    assert any("Spring Cloud Netflix" in t for t in titles)            # knowledge/notes/spring-cloud.md
    assert "case: eol-hystrix-" in text


def test_an_answer_without_blocked_is_not_nothing_to_change(cfg, tmp_path):
    """Only an explicit <blocked>nothing to change …</blocked> is that result; an analysis-only answer (the replay's
    'no fix', a confused model) is an unusable answer and the ladder goes on to the next ask."""
    vague = ScriptProposal(code="", analysis="no fix", model="fake-model", llm_usage=LLMUsage(model="fake-model", calls=1))
    fixer = FakeFixer(scripts=[vague, answer(FIX_ONE.format(path=SVC))])
    orch, ws = setup(cfg, tmp_path, fixer=fixer, max_llm=2)
    report = orch.run()
    [rec] = report.library_completions
    assert (rec.state, rec.tries) == ("finished", 2)


# ---------------------------------------------------------------------------------------------------- the decisions
def fresh(tmp_path, files: dict[str, str], *, name="demo") -> Path:
    src = tmp_path / "src" / name
    for rel, text in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return src


def test_a_try_that_edits_a_settings_file_is_rejected_and_the_file_is_kept(cfg, tmp_path):
    """Setting files are never edited by a completion, also one the project's ignore rules hide."""
    import zipfile
    local = "src/main/resources/application-local.yml"
    original = "hystrix:\n  command: {}\nspring:\n  datasource:\n    password: local-only\n"
    src = fresh(tmp_path, {SVC: JAVA.format(cls="Svc"), "pom.xml": POM, ".gitignore": "application-local.yml\n",
                           local: original})
    body = f"p.write({local!r}, 'resilience4j: {{}}\\n')\n" + FIX_ONE.format(path=SVC)
    c = cfg.model_copy(deep=True)
    c.completion.max_llm_tries = 1
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-set")
    orch = make_orch(c, ws, profile=hystrix_profile(), build=builds(ws), fixer=FakeFixer(scripts=[answer(body)]),
                     kb=FakeKB())
    report = orch.run()
    [rec] = report.library_completions
    assert (rec.state, rec.why) == ("not-finished", "apply-failed")
    assert (ws.root / local).read_text() == original
    assert "Throwable" not in (ws.root / SVC).read_text()
    [ev] = events(ws, "edit_guard")
    assert local in ev["reason"] and "never edits setting files" in ev["reason"]
    names = zipfile.ZipFile(report.outputs["zip"]).namelist()
    assert any(n.endswith(local) for n in names)
    assert report.success is True


def test_settings_files_never_reach_the_prompt(cfg, tmp_path):
    from sbmig.fix.context import ContextPacker
    seen = {}

    def capture(w, cluster, ctx):
        seen["p"] = ContextPacker(orch.cfg).pack_script(w, cluster, ctx, ctx.profile_summary)
        return decline("test")
    yml = ("management:\n  tracing:\n    sampling:\n      probability: 1.0\nspring:\n  datasource:\n"
           "    password: S3cr3t-DB-Pass\n  zipkin:\n    base-url: http://zipkin:9411/\njwt:\n  secret-key: S3cr3t-JWT\n")
    src = fresh(tmp_path, {SVC: "package com.x;\npublic class Svc {}\n", "pom.xml": POM,
                           "src/main/resources/application.yml": yml})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-sec")
    prof = make_profile()
    prof.libraries = [LibraryUsage(name="sleuth", version="3.1.10", evidence=["pom:x"])]
    orch = make_orch(cfg.model_copy(deep=True), ws, profile=prof, build=builds(ws),
                     fixer=FakeFixer(script_fn=capture), kb=FakeKB())
    report = orch.run()
    [rec] = report.library_completions
    assert [(r.kind, r.file, r.what) for r in rec.before] == [("usage", "pom.xml", "sleuth.tracing-bridge")]
    text = "\n".join(b for _, b in seen["p"].sections)
    assert "S3cr3t" not in text and "application.yml" not in text
    assert all(not f.endswith(".yml") for f in seen["p"].files_included)


def test_only_report_only_leftovers_make_no_record(cfg, tmp_path):
    src = fresh(tmp_path, {SVC: "package com.x;\npublic class Svc {}\n",
                           "pom.xml": POM.replace("spring-boot-starter-aspectj", "spring-boot-starter-zipkin"),
                           "src/main/resources/application.properties": "spring.zipkin.base-url=http://z:9411/\n"
                           "management.tracing.export.zipkin.endpoint=http://z:9411/zipkin\n"})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-prop")
    prof = make_profile()
    prof.libraries = [LibraryUsage(name="sleuth", version="3.1.10", evidence=["pom:x"])]
    fixer = FakeFixer()
    report = make_orch(cfg.model_copy(deep=True), ws, profile=prof, build=builds(ws), fixer=fixer, kb=FakeKB()).run()
    assert report.library_completions == [] and fixer.script_calls == []
    sl = next(f for f in report.advisories if f.advisory_id == "sleuth")
    assert sl.outcome == "replaced"                     # setting keys never turn it into still-present


def test_a_rebuild_that_raises_is_a_failed_build(cfg, tmp_path):
    fixer = FakeFixer(scripts=[answer(FIX_ONE.format(path=SVC))])
    orch, ws = setup(cfg, tmp_path, fixer=fixer, max_llm=1)
    orig = orch.build_runner.fn

    def boom(w, call):
        if call["label"].startswith("eol"):
            raise RuntimeError("maven process vanished")
        return orig(w, call)
    orch.build_runner.fn = boom
    report = orch.run()
    [rec] = report.library_completions
    assert (rec.state, rec.why) == ("not-finished", "build-failed")
    assert "Throwable" not in (ws.root / SVC).read_text() and not ws.is_dirty()
    assert report.success is True


def test_max_llm_tries_zero_is_named(cfg, tmp_path):
    fixer = FakeFixer(scripts=[answer(FIX_ONE.format(path=SVC))])
    orch, ws = setup(cfg, tmp_path, fixer=fixer, max_llm=0)
    report = orch.run()
    [rec] = report.library_completions
    assert (rec.state, rec.why, rec.tries) == ("skipped", "max-llm-tries", 0) and fixer.script_calls == []


def test_a_scan_that_does_not_finish_is_unknown(cfg, tmp_path):
    c = cfg.model_copy(deep=True)
    c.completion.max_files = 1
    files = {SVC: JAVA.format(cls="Svc"), "src/main/java/com/x/Other.java": "package com.x;\nclass Other {}\n",
             "pom.xml": POM}
    ws = Workspace.from_input(fresh(tmp_path, files), tmp_path / "out", run_id="t-many")
    fixer = FakeFixer()
    report = make_orch(c, ws, profile=hystrix_profile(), build=builds(ws), fixer=fixer, kb=FakeKB()).run()
    [rec] = report.library_completions
    assert (rec.state, rec.why, rec.before, rec.after) == ("skipped", "scan-incomplete", [], [])
    assert fixer.script_calls == []
    hy = next(f for f in report.advisories if f.advisory_id == "hystrix")
    assert not any(n.startswith("completion: leftovers remain") for n in hy.notes)


def test_finished_needs_the_advisory_to_agree(cfg, tmp_path):
    """The advisory's own artifact (io.swagger:swagger-annotations) is a leftover: adding springdoc beside it is
    not 'finished'."""
    pom = POM.replace("org.springframework.boot</groupId>\n", "").replace(
        "<dependencies>", "<dependencies><dependency><groupId>io.swagger</groupId><artifactId>swagger-annotations"
                          "</artifactId><version>1.6.14</version></dependency>")
    add = ('p.replace("pom.xml", "<dependencies>", "<dependencies><dependency><groupId>org.springdoc</groupId>'
           '<artifactId>springdoc-openapi-starter-webmvc-ui</artifactId></dependency>", 1)')
    src = fresh(tmp_path, {"src/main/java/com/x/Api.java": "package com.x;\nimport io.swagger.v3.oas.annotations."
                           "Operation;\npublic class Api {}\n", "pom.xml": pom})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-sf")
    prof = make_profile()
    prof.libraries = [LibraryUsage(name="springfox", version="3.0.0", evidence=["pom:io.springfox:springfox-boot-starter"])]
    report = make_orch(cfg.model_copy(deep=True), ws, profile=prof, build=builds(ws),
                       fixer=FakeFixer(scripts=[answer(add)]), kb=FakeKB()).run()
    [rec] = report.library_completions
    sf = next(f for f in report.advisories if f.advisory_id == "springfox")
    assert rec.state == "partly" and sf.outcome == "still-present"
    assert [(r.kind, r.what) for r in rec.after] == [("dependency", "io.swagger:swagger-annotations")]


def test_a_tree_that_cannot_be_put_back_is_unconfirmed(cfg, tmp_path, monkeypatch):
    fixer = FakeFixer(scripts=[answer(f'p.write({SVC!r}, "class Svc {{ BROKEN }}")')])
    orch, ws = setup(cfg, tmp_path, fixer=fixer, max_llm=1)
    real = ws.revert_to
    armed = {"on": False}
    orig = orch.build_runner.fn

    def fn(w, call):
        if call["label"].startswith("eol"):
            armed["on"] = True
        return orig(w, call)
    orch.build_runner.fn = fn

    def revert(sha):
        if armed["on"]:
            raise OSError("index.lock: File exists")
        return real(sha)
    monkeypatch.setattr(ws, "revert_to", revert)
    report = orch.run()
    [rec] = report.library_completions
    assert (rec.state, rec.why) == ("unconfirmed", "rollback-failed")
    assert "library-completion-unconfirmed" in report.flags
    assert report.success is False and report.build_passed is False and run_exit_code(report) == 2
    line = report_result_line(report)
    assert " build=FAIL " in line and "library-completion-unconfirmed" in line
    assert any(f.startswith("end-of-life library completion: ") and "take it from commit" in f
               and SVC in f for f in report.manual_followups)
    assert events(ws, "library_completion_unconfirmed")
    assert report.version_tidy is None


def test_the_runs_llm_allowance_is_checked_before_every_ask(cfg, tmp_path):
    calls = []

    def fn(w, cluster, ctx):
        calls.append(cluster.case_id)
        return ScriptProposal(code="", analysis="x", model="m", llm_usage=LLMUsage(model="m", calls=1))
    c = cfg.model_copy(deep=True)
    c.loop.max_llm_calls = 1
    files = {SVC: JAVA.format(cls="Svc"), "pom.xml": POM,
             "src/main/java/com/x/T.java": "package com.x;\nimport org.springframework.cloud.sleuth.Tracer;\nclass T {}\n"}
    ws = Workspace.from_input(fresh(tmp_path, files), tmp_path / "out", run_id="t-cap")
    prof = hystrix_profile()
    prof.libraries.append(LibraryUsage(name="sleuth", version="3.1.10", evidence=["pom:x"]))
    report = make_orch(c, ws, profile=prof, build=builds(ws), fixer=FakeFixer(script_fn=fn), kb=FakeKB()).run()
    assert len(calls) == 1
    recs = {r.library: (r.state, r.why, r.tries) for r in report.library_completions}
    assert recs == {"hystrix": ("not-finished", "apply-failed", 1), "sleuth": ("skipped", "llm-budget", 0)}
    assert "llm-budget-exhausted" not in report.flags
    assert " llm=1 " in report_result_line(report)


def test_the_analysis_records_the_asis_setting_keys(cfg, tmp_path):
    yml = "spring:\n  sleuth:\n    sampler:\n      rate: 10\n    supports-join: false\n"
    src = fresh(tmp_path, {SVC: "package com.x;\npublic class Svc {}\n", "pom.xml": POM,
                           "src/main/resources/application.yml": yml,
                           "src/main/resources/application-dev.properties": "spring.sleuth.trace-id128=true\n"})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-asis")
    prof = make_profile()
    prof.libraries = [LibraryUsage(name="sleuth", version="3.1.10", evidence=["pom:x"])]
    report = make_orch(cfg.model_copy(deep=True), ws, profile=prof, build=builds(ws), fixer=FakeFixer(),
                       kb=FakeKB()).run()
    sl = next(f for f in report.advisories if f.advisory_id == "sleuth")
    assert sl.asis_keys == ["spring.sleuth.sampler.rate", "spring.sleuth.supports-join", "spring.sleuth.trace-id128"]
    stored = json.loads((ws.run_dir / "report.json").read_text(encoding="utf-8"))
    assert next(a for a in stored["advisories"] if a["advisory_id"] == "sleuth")["asis_keys"] == sl.asis_keys


def test_an_oversize_file_is_named_in_the_journal(cfg, tmp_path):
    c = cfg.model_copy(deep=True)
    c.completion.max_file_kb = 1
    files = {SVC: JAVA.format(cls="Svc"), "pom.xml": POM,
             "src/main/java/com/x/Gen.java": "package com.x;\nclass Gen {\n" + "    int f;\n" * 400 + "}\n"}
    ws = Workspace.from_input(fresh(tmp_path, files), tmp_path / "out", run_id="t-big")
    report = make_orch(c, ws, profile=hystrix_profile(), build=builds(ws), fixer=FakeFixer(), kb=FakeKB()).run()
    assert [(r.state, r.why) for r in report.library_completions] == [("skipped", "scan-incomplete")]
    [ev] = events(ws, "library_completion_scan")
    assert (ev["why"], ev["file"]) == ("max-file-kb", "src/main/java/com/x/Gen.java")


def test_a_try_may_change_only_poms_and_sources(cfg, tmp_path):
    """Allow-list: a try that fixed the fallback and also rewrote another resource (Archaius' config.properties)
    is rejected as a whole."""
    conf = "src/main/resources/config.properties"
    src = fresh(tmp_path, {SVC: JAVA.format(cls="Svc"), "pom.xml": POM, conf: "hystrix.command.default.x=1\n"})
    body = FIX_ONE.format(path=SVC) + f"\np.write({conf!r}, 'resilience4j.x=1\\n')"
    c = cfg.model_copy(deep=True)
    c.completion.max_llm_tries = 1
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-allow")
    report = make_orch(c, ws, profile=hystrix_profile(), build=builds(ws), fixer=FakeFixer(scripts=[answer(body)]),
                       kb=FakeKB()).run()
    [rec] = report.library_completions
    assert (rec.state, rec.why) == ("not-finished", "apply-failed")
    assert (ws.root / conf).read_text() == "hystrix.command.default.x=1\n"
    assert "Throwable" not in (ws.root / SVC).read_text()
    [ev] = events(ws, "edit_guard")
    assert "changes only pom.xml and source files" in ev["reason"] and conf in ev["reason"]


def test_only_tracked_poms_and_sources_are_served(cfg, tmp_path, monkeypatch):
    import contextlib

    from sbmig.loop import completion
    seen = []

    def spy(fn):
        seen.append(fn)
        return contextlib.nullcontext()
    monkeypatch.setattr(completion, "_serve_only", spy)
    local = "src/main/resources/application-local.yml"
    src = fresh(tmp_path, {SVC: JAVA.format(cls="Svc"), "pom.xml": POM, ".gitignore": "application-local.yml\nIgn.java\n",
                           local: "spring:\n  datasource:\n    password: x\n",
                           "src/main/resources/application.properties": "a=b\n", "src/main/java/com/x/Ign.java": "x"})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-serve")
    make_orch(cfg.model_copy(deep=True), ws, profile=hystrix_profile(), build=builds(ws),
              fixer=FakeFixer(scripts=[decline("test")]), kb=FakeKB()).run()
    [ok] = seen
    assert ok(SVC) and ok("pom.xml") and ok(f"./{SVC}")
    assert not ok(local) and not ok("src/main/resources/application.properties")
    assert not ok("src/main/java/com/x/Ign.java") and not ok(".gitignore")


def test_an_ignored_file_a_try_wrote_and_that_cannot_be_put_back_is_unconfirmed(cfg, tmp_path):
    """A try writes a git-ignored file larger than the shield keeps a copy of, then breaks the build: the file keeps
    the try's bytes, no build confirmed the tree. The hand-over line sends the owners to the original upload."""
    big = "src/main/java/com/x/Local.java"
    data = "package com.x; class Local {}\n" + "// pad\n" * (9 * 1024 * 1024 // 7)
    src = fresh(tmp_path, {SVC: JAVA.format(cls="Svc"), "pom.xml": POM, ".gitignore": "Local.java\n", big: data})
    body = f"p.write({big!r}, 'package com.x; class Local {{ int v; }}')\np.write({SVC!r}, 'class Svc {{ BROKEN }}')"
    c = cfg.model_copy(deep=True)
    c.completion.max_llm_tries = 1
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-big-ign")
    report = make_orch(c, ws, profile=hystrix_profile(), build=builds(ws), fixer=FakeFixer(scripts=[answer(body)]),
                       kb=FakeKB()).run()
    [rec] = report.library_completions
    assert (rec.state, rec.why) == ("unconfirmed", "ignored-file-changed")
    assert "library-completion-unconfirmed" in report.flags and report.success is False
    [line] = [f for f in report.manual_followups if f.startswith("end-of-life library completion: ")]
    assert big in line and "compare it with the original upload" in line and "commit" not in line


def test_a_build_that_rewrites_a_big_ignored_file_is_nobodys_concern(cfg, tmp_path):
    """Every build rewrites a 9 MiB git-ignored bundle; a try that is rolled back for no improvement leaves the run
    a success."""
    bundle = "src/main/resources/static/app.bundle.js"
    src = fresh(tmp_path, {SVC: JAVA.format(cls="Svc"), "pom.xml": POM, ".gitignore": "app.bundle.js\n",
                           bundle: "x" * (9 * 1024 * 1024)})
    c = cfg.model_copy(deep=True)
    c.completion.max_llm_tries = 1
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-bundle")
    n = {"i": 0}

    def regen(w, call):
        n["i"] += 1
        (w.root / bundle).write_text(f"// build {n['i']}\n" + "y" * (9 * 1024 * 1024))
        return ok_build()
    noop = answer('p.write("src/main/java/com/x/Note.java", "class Note {}")')
    report = make_orch(c, ws, profile=hystrix_profile(), build=FakeBuildRunner(ws, fn=regen),
                       fixer=FakeFixer(scripts=[noop]), kb=FakeKB()).run()
    [rec] = report.library_completions
    assert (rec.state, rec.why) == ("not-finished", "no-improvement")
    assert report.success is True and "library-completion-unconfirmed" not in report.flags
    assert not any(bundle in f for f in report.manual_followups if f.startswith("end-of-life library completion"))

def test_the_fixer_serves_only_tracked_poms_and_sources_during_a_try(cfg, tmp_path):
    """The real serve gate of the LLM fixer (`LLMFixer._may_serve` with `serve_only`) during a completion ask:
    a <need_files> for a settings file or an ignored file is answered as missing; outside the completion nothing
    is filtered."""
    from sbmig.fix.fixer import LLMFixer
    seen = {}

    def ask(w, cluster, ctx):
        gate = LLMFixer.__new__(LLMFixer)
        gate.serve_filter = None
        seen["during"] = {p: gate._may_serve(p) for p in (SVC, "pom.xml", "src/main/resources/application.yml",
                                                          "src/main/resources/application-local.yml")}
        return decline("test")
    local = "src/main/resources/application-local.yml"
    src = fresh(tmp_path, {SVC: JAVA.format(cls="Svc"), "pom.xml": POM, ".gitignore": "application-local.yml\n",
                           local: "x: 1\n", "src/main/resources/application.yml": "spring:\n  a: b\n"})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-gate")
    make_orch(cfg.model_copy(deep=True), ws, profile=hystrix_profile(), build=builds(ws),
              fixer=FakeFixer(script_fn=ask), kb=FakeKB()).run()
    assert seen["during"] == {SVC: True, "pom.xml": True, "src/main/resources/application.yml": False, local: False}
    gate = LLMFixer.__new__(LLMFixer)
    gate.serve_filter = None
    assert gate._may_serve("src/main/resources/application.yml") is True       # reset after the completion


def test_a_leftover_that_needs_an_artifact_the_repository_lacks_is_not_asked(cfg, tmp_path):
    """The plan left the springdoc set out (the repository has no springdoc); the umbrella converted the annotations
    anyway. No LLM ask can add an artifact the repository does not have: `not-finished`, the artifact named."""
    from .fakes import v2_plan
    plan = v2_plan()
    plan.notes.append("transform: recipe set springfox_legacy / springfox_springdoc left out: "
                      "org.springdoc:springdoc-openapi-starter-webmvc-ui not found in the repository")
    src = fresh(tmp_path, {"src/main/java/com/x/Api.java": "package com.x;\nimport io.swagger.v3.oas.annotations."
                           "Operation;\npublic class Api {}\n", "pom.xml": POM})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-noart")
    prof = make_profile()
    prof.libraries = [LibraryUsage(name="springfox", version="3.0.0", evidence=["pom:io.springfox:springfox-boot-starter"])]
    fixer = FakeFixer()
    report = make_orch(cfg.model_copy(deep=True), ws, plan=plan, profile=prof, build=builds(ws), fixer=fixer,
                       kb=FakeKB()).run()
    [rec] = report.library_completions
    assert (rec.state, rec.why, rec.tries) == (
        "not-finished", "artifact-unavailable: org.springdoc:springdoc-openapi-starter-webmvc-ui", 0)
    # the as-is springfox-boot-starter adds the documentation net; both rows need springdoc
    assert [(r.kind, r.file, r.what) for r in rec.after] == [("usage", "pom.xml", "springfox.openapi-annotations-dependency"),
                                                             ("usage", "pom.xml", "springfox.springdoc-ui-missing")]
    assert fixer.script_calls == [] and report.success is True
    sf = next(f for f in report.advisories if f.advisory_id == "springfox")
    assert sf.outcome == "still-present"


def springfox_profile(*evidence):
    p = make_profile()
    p.libraries = [LibraryUsage(name="springfox", version="3.0.0", evidence=list(evidence))]
    return p


def test_a_library_whose_recipe_set_was_left_out_is_not_asked(cfg, tmp_path):
    """The repository has no springdoc, the plan left the springfox sets out: nothing can replace Springfox, so no
    ask whatever the rows are (here a dependency and an import, which declare no `needs`)."""
    from .fakes import v2_plan
    plan = v2_plan()
    plan.notes.append("transform: recipe set springfox_legacy / springfox_springdoc left out: "
                      "org.springdoc:springdoc-openapi-starter-webmvc-ui not found in the repository")
    pom = POM.replace("<dependencies>", "<dependencies><dependency><groupId>io.springfox</groupId>"
                                        "<artifactId>springfox-swagger2</artifactId></dependency>")
    src = fresh(tmp_path, {"src/main/java/com/x/Cfg.java": "package com.x;\nimport springfox.documentation.spi."
                           "DocumentationType;\npublic class Cfg {}\n", "pom.xml": pom})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-setout")
    fixer = FakeFixer()
    report = make_orch(cfg.model_copy(deep=True), ws, plan=plan,
                       profile=springfox_profile("pom:io.springfox:springfox-swagger2:3.0.0"), build=builds(ws),
                       fixer=fixer, kb=FakeKB()).run()
    [rec] = report.library_completions
    assert (rec.state, rec.why, rec.tries) == (
        "not-finished", "artifact-unavailable: org.springdoc:springdoc-openapi-starter-webmvc-ui", 0)
    assert {r.kind for r in rec.after} == {"dependency", "import"} and fixer.script_calls == []
    assert report.success is True


def test_a_hystrix_set_left_out_does_not_silence_springfox(cfg, tmp_path):
    from .fakes import v2_plan
    plan = v2_plan()
    plan.notes.append("transform: recipe set hystrix_resilience4j left out: org.springframework.cloud:"
                      "spring-cloud-starter-circuitbreaker-resilience4j not found in the repository")
    src = fresh(tmp_path, {"src/main/java/com/x/Api.java": "package com.x;\nimport io.swagger.v3.oas.annotations."
                           "Operation;\npublic class Api {}\n", "pom.xml": POM})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-other")
    fixer = FakeFixer(scripts=[decline("test")])
    report = make_orch(cfg.model_copy(deep=True), ws, plan=plan, profile=springfox_profile("pom:x"), build=builds(ws),
                       fixer=fixer, kb=FakeKB()).run()
    [rec] = report.library_completions
    assert rec.why.startswith("nothing-to-change") and len(fixer.script_calls) == 1


@pytest.mark.parametrize("fixed", [True, False])
def test_the_springfox_ui_net(cfg, tmp_path, fixed):
    """As uploaded the project had springfox-boot-starter; the final tree has no springdoc starter: one leftover on
    the root pom, so the advisory cannot end `replaced`. A try that adds the starter finishes it."""
    add = ('p.replace("pom.xml", "<dependencies>", "<dependencies><dependency><groupId>org.springdoc</groupId>'
           '<artifactId>springdoc-openapi-starter-webmvc-ui</artifactId></dependency>", 1)')
    src = fresh(tmp_path, {SVC: "package com.x;\npublic class Svc {}\n", "pom.xml": POM})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-ui")
    fixer = FakeFixer(scripts=[answer(add) if fixed else decline("test")])
    report = make_orch(cfg.model_copy(deep=True), ws, profile=springfox_profile("pom:io.springfox:springfox-boot-starter:3.0.0"),
                       build=builds(ws), fixer=fixer, kb=FakeKB()).run()
    [rec] = report.library_completions
    assert [(r.kind, r.file, r.what) for r in rec.before] == [("usage", "pom.xml", "springfox.springdoc-ui-missing")]
    sf = next(f for f in report.advisories if f.advisory_id == "springfox")
    if fixed:
        assert rec.state == "finished" and sf.outcome == "replaced"
    else:
        assert rec.state == "not-finished" and sf.outcome == "still-present"


# ---------------------------------------------------------------------------------------------- stale management
ZIPKIN_PIN = ("<dependency><groupId>org.springframework.cloud</groupId><artifactId>spring-cloud-sleuth-zipkin</artifactId>"
              "<version>3.1.10</version></dependency>")
BOM = ("<dependency><groupId>org.springframework.cloud</groupId><artifactId>spring-cloud-sleuth-otel-dependencies"
       "</artifactId><version>1.1.2</version><type>pom</type><scope>import</scope></dependency>")


def mgmt_pom(aid: str, managed: str, deps: str = "", extra: str = "") -> str:
    return (f"<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>{aid}</artifactId>"
            f"<version>1</version>{extra}<dependencyManagement><dependencies>{managed}</dependencies>"
            f"</dependencyManagement><dependencies>{deps}</dependencies></project>\n")


def sleuth_profile(case=CaseType.SPRING_BOOT):
    p = make_profile(case)
    p.libraries = [LibraryUsage(name="sleuth", version="3.1.10", evidence=["pom:x"])]
    return p


ZK = "<dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-zipkin</artifactId></dependency>"
ZIPKIN = "org.springframework.cloud:spring-cloud-sleuth-zipkin"


def NOTHING_RESOLVES(candidates):
    """A dependency tree in which no candidate is resolved by any module."""
    return {}, ""


def test_stale_management_entries_go_without_an_ask(cfg, tmp_path):
    """The upstream-written spring-cloud-sleuth-zipkin pin in the root and the restructure's copies in the module
    poms: nothing declares the artifact, sbmig removes them itself, the run ends finished with 0 asks."""
    agg = mgmt_pom("root", ZIPKIN_PIN, extra="<properties><sleuth.version>3.1.10</sleuth.version></properties>"
                   "<modules><module>a</module><module>b</module></modules>").replace(
        "<artifactId>root</artifactId>", "<artifactId>root</artifactId><packaging>pom</packaging>")
    src = fresh(tmp_path, {"pom.xml": agg, "a/pom.xml": mgmt_pom("a", ZIPKIN_PIN, ZK),
                           "b/pom.xml": mgmt_pom("b", ZIPKIN_PIN, ZK),
                           "src/main/java/com/x/A.java": "package com.x;\nclass A {}\n"})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-stale")
    fixer = FakeFixer()
    report = make_orch(cfg.model_copy(deep=True), ws, profile=sleuth_profile(), build=builds(ws), fixer=fixer,
                       kb=FakeKB(), tree_reader=NOTHING_RESOLVES).run()
    [rec] = report.library_completions
    assert {(r.kind, r.file) for r in rec.before} >= {("management", "pom.xml"), ("management", "a/pom.xml"),
                                                       ("management", "b/pom.xml")}
    assert (rec.state, rec.by, rec.tries) == ("finished", ["sbmig:stale-management"], 0)
    for p in ("pom.xml", "a/pom.xml", "b/pom.xml"):
        assert "spring-cloud-sleuth-zipkin" not in (ws.root / p).read_text()
    root = (ws.root / "pom.xml").read_text()
    assert "<sleuth.version>3.1.10" in root                    # a property is never touched
    assert fixer.script_calls == [] and "fix(sbmig:stale-management): sleuth" in subjects(ws)
    assert not events(ws, "library_completion_start")              # the stale step finished it: no case started
    assert [e["label"] for e in events(ws, "library_completion_build")][0] == "eol0"
    assert report.success is True


def test_a_management_entry_still_declared_stays(cfg, tmp_path):
    src = fresh(tmp_path, {"pom.xml": mgmt_pom("root", ZIPKIN_PIN, ZK + ZIPKIN_PIN.replace("<version>3.1.10</version>", "")),
                           "src/main/java/com/x/A.java": "package com.x;\nclass A {}\n"})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-decl")
    report = make_orch(cfg.model_copy(deep=True), ws, profile=sleuth_profile(), build=builds(ws),
                       fixer=FakeFixer(scripts=[decline("test")]), kb=FakeKB()).run()
    [rec] = report.library_completions
    assert "sbmig:stale-management" not in rec.by and rec.state == "not-finished"
    assert (ws.root / "pom.xml").read_text().count("spring-cloud-sleuth-zipkin") == 2
    assert not events(ws, "library_completion_try") or all(e["source"] != "sbmig:stale-management"
                                                           for e in events(ws, "library_completion_try"))


def test_a_stale_removal_that_breaks_the_build_is_rolled_back(cfg, tmp_path):
    src = fresh(tmp_path, {"pom.xml": mgmt_pom("root", ZIPKIN_PIN, ZK),
                           "src/main/java/com/x/A.java": "package com.x;\nclass A {}\n"})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-stale-bad")

    def needs_pin(w, call):
        if "spring-cloud-sleuth-zipkin" not in w.read("pom.xml"):
            return bad_build(compile_error("pom.xml", msg=BROKE))
        return ok_build()
    report = make_orch(cfg.model_copy(deep=True), ws, profile=sleuth_profile(),
                       build=FakeBuildRunner(ws, fn=needs_pin), fixer=FakeFixer(scripts=[decline("test")]),
                       kb=FakeKB(), tree_reader=NOTHING_RESOLVES).run()
    [rec] = report.library_completions
    assert rec.state == "not-finished" and rec.why.endswith("stale-management: build-failed")
    assert "sbmig:stale-management" not in rec.by
    assert "spring-cloud-sleuth-zipkin" in (ws.root / "pom.xml").read_text() and not ws.is_dirty()
    assert_never_a_verdict(report, ws, FakeKB())


def test_stale_management_in_an_msa_plan(cfg, tmp_path):
    src = tmp_path / "src" / "demo"
    for svc in ("svc-a", "svc-b"):
        (src / svc / "src/main/java/com/x").mkdir(parents=True)
        (src / svc / "src/main/java/com/x/A.java").write_text("package com.x;\nclass A {}\n")
        (src / svc / "pom.xml").write_text(mgmt_pom(svc, ZIPKIN_PIN, ZK))
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-msa-stale")
    fixer = FakeFixer()
    asked = []
    report = make_orch(cfg.model_copy(deep=True), ws, plan=v2_msa_plan(), profile=sleuth_profile(CaseType.MSA),
                       build=builds(ws), fixer=fixer, kb=FakeKB(),
                       tree_reader=lambda c: asked.append(c) or ({}, "")).run()
    assert asked == [["org.springframework.cloud:spring-cloud-sleuth-zipkin"]]
    [rec] = report.library_completions
    assert rec.state == "finished" and rec.by == ["sbmig:stale-management"] and fixer.script_calls == []
    assert [(e["label"], e["target"]) for e in events(ws, "library_completion_build")] == [("eol0", "svc-a"),
                                                                                         ("eol0", "svc-b")]
    for svc in ("svc-a", "svc-b"):
        assert "spring-cloud-sleuth-zipkin" not in (ws.root / svc / "pom.xml").read_text()


def test_a_bom_import_is_never_removed_by_the_cleanup(cfg, tmp_path):
    src = fresh(tmp_path, {"pom.xml": mgmt_pom("root", BOM, ZK), "src/main/java/com/x/A.java": "package com.x;\nclass A {}\n"})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-bom")
    fixer = FakeFixer(scripts=[decline("test")])
    report = make_orch(cfg.model_copy(deep=True), ws, profile=sleuth_profile(), build=builds(ws), fixer=fixer,
                       kb=FakeKB()).run()
    [rec] = report.library_completions
    # no tree reader: the undeclared import entry is unchecked, so it is kept and not asked about either
    assert "sbmig:stale-management" not in rec.by and fixer.script_calls == []
    assert "spring-cloud-sleuth-otel-dependencies" in (ws.root / "pom.xml").read_text()
    assert rec.why == "unchecked-management: org.springframework.cloud:spring-cloud-sleuth-otel-dependencies"


VIA = "com.example:docs-starter:1.0 -> org.springframework.cloud:spring-cloud-sleuth-zipkin:3.1.10"


def test_an_undeclared_entry_that_still_resolves_is_held_and_not_asked(cfg, tmp_path):
    """No pom declares the artifact, but a third-party starter brings it: the entry pins the resolved version, so
    it is held: no removal, no ask when it is the only row, kept in `after`, the reason in `why`."""
    src = fresh(tmp_path, {"pom.xml": mgmt_pom("root", ZIPKIN_PIN, ZK), "src/main/java/com/x/A.java": "package com.x;\nclass A {}\n"})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-held")
    fixer = FakeFixer(scripts=[decline("test")])
    report = make_orch(cfg.model_copy(deep=True), ws, profile=sleuth_profile(), build=builds(ws), fixer=fixer,
                       kb=FakeKB(), tree_reader=lambda c: ({ZIPKIN: VIA}, "")).run()
    [rec] = report.library_completions
    assert fixer.script_calls == [] and rec.tries == 0
    assert rec.state == "not-finished" and "sbmig:stale-management" not in rec.by
    assert rec.why == f"held-management: {ZIPKIN} via com.example:docs-starter:1.0"
    assert [(r.kind, r.what) for r in rec.after] == [("management", ZIPKIN)]
    assert "spring-cloud-sleuth-zipkin" in (ws.root / "pom.xml").read_text()
    assert not any(x.startswith("fix(sbmig:stale-management)") for x in subjects(ws))
    [ev] = events(ws, "library_completion_stale")
    assert ev["held"] == {ZIPKIN: VIA} and ev["removed"] == []

def test_only_the_unresolved_entry_of_a_mix_goes(cfg, tmp_path):
    starter = ("<dependency><groupId>org.springframework.cloud</groupId><artifactId>spring-cloud-starter-sleuth"
               "</artifactId><version>3.1.10</version></dependency>")
    src = fresh(tmp_path, {"pom.xml": mgmt_pom("root", ZIPKIN_PIN + starter, ZK),
                           "src/main/java/com/x/A.java": "package com.x;\nclass A {}\n"})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-mix")
    report = make_orch(cfg.model_copy(deep=True), ws, profile=sleuth_profile(), build=builds(ws),
                       fixer=FakeFixer(scripts=[decline("test")]), kb=FakeKB(),
                       tree_reader=lambda c: ({ZIPKIN: VIA}, "")).run()
    [rec] = report.library_completions
    pom = (ws.root / "pom.xml").read_text()
    assert "spring-cloud-sleuth-zipkin" in pom and "spring-cloud-starter-sleuth" not in pom
    assert "sbmig:stale-management" in rec.by and rec.state == "partly"
    assert [(r.kind, r.what) for r in rec.after] == [("management", ZIPKIN)]


def test_an_unreadable_tree_removes_nothing(cfg, tmp_path):
    src = fresh(tmp_path, {"pom.xml": mgmt_pom("root", ZIPKIN_PIN, ZK), "src/main/java/com/x/A.java": "package com.x;\nclass A {}\n"})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-unread")
    fixer = FakeFixer(scripts=[decline("test")])
    report = make_orch(cfg.model_copy(deep=True), ws, profile=sleuth_profile(), build=builds(ws), fixer=fixer,
                       kb=FakeKB(), tree_reader=lambda c: (None, "dependency:tree failed for root (exit 1)")).run()
    [rec] = report.library_completions
    assert "spring-cloud-sleuth-zipkin" in (ws.root / "pom.xml").read_text()
    # the undeclared entry is unchecked: kept like a held one, never asked about, named in `why`
    assert "sbmig:stale-management" not in rec.by and fixer.script_calls == [] and rec.tries == 0
    assert (rec.state, rec.why) == ("not-finished", f"unchecked-management: {ZIPKIN}")
    assert [(r.kind, r.what) for r in rec.after] == [("management", ZIPKIN)]
    assert not events(ws, "library_completion_start")
    [ev] = events(ws, "library_completion_stale")
    assert ev["removed"] == [] and ev["unknown"].startswith("dependency:tree failed")
    assert ev["unchecked"] == [ZIPKIN]
    [tree] = events(ws, "library_completion_tree")
    assert tree["ok"] is False


def test_without_maven_or_a_reader_nothing_is_removed(cfg, tmp_path):
    src = fresh(tmp_path, {"pom.xml": mgmt_pom("root", ZIPKIN_PIN, ZK), "src/main/java/com/x/A.java": "package com.x;\nclass A {}\n"})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-nomvn")
    fixer = FakeFixer(scripts=[decline("test")])
    report = make_orch(cfg.model_copy(deep=True), ws, profile=sleuth_profile(), build=builds(ws),
                       fixer=fixer, kb=FakeKB()).run()
    assert "spring-cloud-sleuth-zipkin" in (ws.root / "pom.xml").read_text()
    [rec] = report.library_completions
    assert "sbmig:stale-management" not in rec.by and fixer.script_calls == []
    assert rec.why == f"unchecked-management: {ZIPKIN}"
    [ev] = events(ws, "library_completion_stale")
    assert ev["unknown"] == "no Maven in this run (custom build runner)"


UNREADABLE = (lambda c: (None, "dependency:tree printed nothing for c"))


def test_an_unchecked_entry_a_stored_script_deletes_is_rejected(cfg, tmp_path):
    """Unknown tree: a stored script that fixes the import AND deletes the undeclared pin is rejected whatever the
    build says; the pom is byte-identical afterwards and the script gets no success credit."""
    kb = FakeKB()
    cid = completion_case_id("sleuth", "eol|sleuth|import")
    code = ("# sbmig-fix\ndef fix(p):\n"
            f"    p.replace({SLEUTH_IMPORT!r}, 'import org.springframework.cloud.sleuth.Tracer;', 'import io.micrometer.tracing.Tracer;')\n"
            "    t = p.read('pom.xml')\n"
            f"    p.write('pom.xml', t.replace({ZIPKIN_PIN!r}, ''))\n")
    kb.cases.seed(cid, code, status="unverified", successes=0)
    files = {"pom.xml": mgmt_pom("root", ZIPKIN_PIN, ZK), "src/main/java/com/x/A.java": "package com.x;\nclass A {}\n",
             SLEUTH_IMPORT: "package com.x;\nimport org.springframework.cloud.sleuth.Tracer;\nclass T {}\n"}
    src = fresh(tmp_path, files)
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-unchecked-try")
    report = make_orch(cfg.model_copy(deep=True), ws, profile=sleuth_profile(), build=builds(ws),
                       fixer=FakeFixer(scripts=[decline("test")]), kb=kb, tree_reader=UNREADABLE).run()
    [rec] = report.library_completions
    assert (ws.root / "pom.xml").read_bytes() == (src / "pom.xml").read_bytes()
    assert "import org.springframework.cloud.sleuth.Tracer;" in (ws.root / SLEUTH_IMPORT).read_text()
    assert f"unchecked-management: {ZIPKIN}" in rec.why.split("; ")
    assert "held-entry-removed" in rec.why or rec.why.startswith("nothing-to-change")
    [tr] = [e for e in events(ws, "library_completion_try") if e.get("reason") == "held-entry-removed"]
    assert tr["held_removed"] == [ZIPKIN] and tr["source"] == "kb-script"
    credits = [c for c in kb.cases.credits if c[0] == cid]
    assert credits and all(c[2] not in ("build_ok", "improved") for c in credits)
    assert "sbmig:stale-management" not in rec.by and ZIPKIN in {r.what for r in rec.after}
    assert not ws.is_dirty()


def test_a_declared_row_beside_an_unchecked_entry_is_still_finished(cfg, tmp_path):
    """Unknown tree: the zipkin pin a pom still declares stays the LLM's (asked, removed with its declaration);
    the undeclared starter pin is unchecked and kept: state partly."""
    zk_dep = ZIPKIN_PIN.replace("<version>3.1.10</version>", "")
    body = f"t = p.read('pom.xml'); p.write('pom.xml', t.replace({ZIPKIN_PIN!r}, '').replace({zk_dep!r}, ''))"
    files = {"pom.xml": mgmt_pom("root", ZIPKIN_PIN + STARTER_ENTRY, ZK + zk_dep),
             "src/main/java/com/x/A.java": "package com.x;\nclass A {}\n"}
    ws = Workspace.from_input(fresh(tmp_path, files), tmp_path / "out", run_id="t-unchecked-mix")
    fixer = FakeFixer(scripts=[answer(body, analysis="drop zipkin")])
    report = make_orch(cfg.model_copy(deep=True), ws, profile=sleuth_profile(), build=builds(ws), fixer=fixer,
                       kb=FakeKB(), tree_reader=UNREADABLE).run()
    [rec] = report.library_completions
    pom = (ws.root / "pom.xml").read_text()
    assert len(fixer.script_calls) == 1 and rec.tries == 1
    assert "spring-cloud-sleuth-zipkin" not in pom and "spring-cloud-starter-sleuth" in pom
    starter = "org.springframework.cloud:spring-cloud-starter-sleuth"
    assert rec.state == "partly" and len(rec.by) == 1 and "sbmig:stale-management" not in rec.by
    assert rec.why == f"unchecked-management: {starter}"
    assert [(r.kind, r.what) for r in rec.after] == [("management", starter)]
    # the prompt: the unchecked entry is not a row to fix, the lead names it as an entry that must stay
    cluster, ctx = fixer.script_calls[0]
    assert all(starter not in e.message for e in cluster.errors)
    lead = "\n".join(ctx.advisory_hints)
    assert "MUST STAY" in lead and f"`{starter}` in pom.xml" in lead and "printed nothing for c" in lead


def test_a_module_only_a_profile_lists_must_be_printed(cfg, tmp_path, monkeypatch):
    """The expected modules include those of every profile, active or not: a profile module the tree does not
    print makes the tree unknown, and nothing is removed."""
    from sbmig.build import deptree
    from sbmig.build.deptree import TreeNode
    from sbmig.core.models import GAV

    def fake_status(ws, cfg, module=None, includes=(), *, standalone=False):
        return [TreeNode(gav=GAV(group_id="com.example", artifact_id=a, version="1"), root=True)
                for a in ("root", "a")], None
    monkeypatch.setattr(deptree, "dependency_tree_status", fake_status)
    root = mgmt_pom("root", ZIPKIN_PIN, extra="<packaging>pom</packaging><modules><module>a</module></modules>"
                    "<profiles><profile><id>extra</id><modules><module>c</module></modules></profile></profiles>")
    src = fresh(tmp_path, {"pom.xml": root, "a/pom.xml": mgmt_pom("a", "", ZK), "c/pom.xml": mgmt_pom("c", "", ZK)})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-profmod")
    orch = make_orch(cfg.model_copy(deep=True), ws, profile=sleuth_profile())
    orch.profile, orch._real_maven = sleuth_profile(), True
    found, why = orch._resolved_by_builds([ZIPKIN])
    assert found is None and why == "dependency:tree printed nothing for c"
    # printed as well: the tree is complete
    monkeypatch.setattr(deptree, "dependency_tree_status", lambda ws, cfg, module=None, includes=(), *, standalone=False: (
        [TreeNode(gav=GAV(group_id="com.example", artifact_id=a, version="1"), root=True) for a in ("root", "a", "c")],
        None))
    assert orch._resolved_by_builds([ZIPKIN]) == ({}, "")


def test_every_service_target_is_asked(cfg, tmp_path, monkeypatch):
    """The real reader asks one dependency tree per target of the planned final builds; a service the root does not
    list is asked from its own pom."""
    from sbmig.build import deptree
    from sbmig.build.deptree import TreeNode
    from sbmig.core.models import GAV
    calls = []

    def fake_status(ws, cfg, module=None, includes=(), *, standalone=False):
        calls.append((module, standalone, list(includes)))
        root = TreeNode(gav=GAV(group_id="com.example", artifact_id=f"rv-{module}" if module else "root", version="1"),
                        root=True)
        if module == "svc-b":
            starter = TreeNode(gav=GAV(group_id="com.example", artifact_id="docs-starter", version="1.0"), depth=1)
            starter.children.append(TreeNode(gav=GAV(group_id="org.springframework.cloud",
                                                     artifact_id="spring-cloud-sleuth-zipkin", version="3.1.10"), depth=2))
            root.children.append(starter)
        return [root], None
    monkeypatch.setattr(deptree, "dependency_tree_status", fake_status)
    ws = Workspace.from_input(fresh(tmp_path, {"svc-a/pom.xml": POM.replace("<artifactId>demo<", "<artifactId>rv-svc-a<"),
                                                "svc-b/pom.xml": POM.replace("<artifactId>demo<", "<artifactId>rv-svc-b<")}),
                              tmp_path / "out",
                              run_id="t-targets")
    orch = make_orch(cfg.model_copy(deep=True), ws, plan=v2_msa_plan(), profile=sleuth_profile(CaseType.MSA))
    orch.plan, orch.profile, orch._real_maven = v2_msa_plan(), sleuth_profile(CaseType.MSA), True
    found, why = orch._resolved_by_builds([ZIPKIN])
    assert why == "" and [(m, sa) for m, sa, _ in calls] == [("svc-a", True), ("svc-b", True)]
    assert calls[0][2] == []                                     # a full tree, matched here
    assert found == {ZIPKIN: "com.example:docs-starter:1.0 -> org.springframework.cloud:spring-cloud-sleuth-zipkin:3.1.10"}


STARTER_ENTRY = ("<dependency><groupId>org.springframework.cloud</groupId><artifactId>spring-cloud-starter-sleuth"
                 "</artifactId><version>3.1.10</version></dependency>")
SLEUTH_IMPORT = "src/main/java/com/x/T.java"


def held_setup(cfg, tmp_path, fixer, kb=None, *, extra_rows=True):
    files = {"pom.xml": mgmt_pom("root", ZIPKIN_PIN + STARTER_ENTRY, ZK), "src/main/java/com/x/A.java": "package com.x;\nclass A {}\n"}
    if extra_rows:
        files[SLEUTH_IMPORT] = "package com.x;\nimport org.springframework.cloud.sleuth.Tracer;\nclass T {}\n"
    ws = Workspace.from_input(fresh(tmp_path, files), tmp_path / "out", run_id="t-held2")
    orch = make_orch(cfg.model_copy(deep=True), ws, profile=sleuth_profile(), build=builds(ws), fixer=fixer,
                     kb=kb or FakeKB(),
                     # the starter entry is resolved by nothing, the zipkin pin is resolved through a starter
                     tree_reader=lambda c: ({ZIPKIN: VIA}, ""))
    return orch, ws


def test_a_try_that_removes_a_held_entry_is_rejected(cfg, tmp_path):
    """A stored script that 'fixes' the import AND deletes the held pin: rejected whatever the build says, rolled
    back to the identical pom, credited as a failure, never as a success."""
    kb = FakeKB()
    l2 = "eol|sleuth|import"
    cid = completion_case_id("sleuth", l2)
    code = ("# sbmig-fix\ndef fix(p):\n"
            f"    p.replace({SLEUTH_IMPORT!r}, 'import org.springframework.cloud.sleuth.Tracer;', 'import io.micrometer.tracing.Tracer;')\n"
            "    t = p.read('pom.xml')\n"
            f"    p.write('pom.xml', t.replace({ZIPKIN_PIN!r}, ''))\n")
    kb.cases.seed(cid, code, status="unverified", successes=0)
    orch, ws = held_setup(cfg, tmp_path, FakeFixer(scripts=[decline("test")]), kb)
    report = orch.run()
    [rec] = report.library_completions
    assert rec.by == ["sbmig:stale-management"]                 # the unresolved starter entry went
    pom = (ws.root / "pom.xml").read_text()
    assert ZIPKIN_PIN in pom and "spring-cloud-starter-sleuth" not in pom
    assert "import org.springframework.cloud.sleuth.Tracer;" in (ws.root / SLEUTH_IMPORT).read_text()
    assert "held-entry-removed" in rec.why or rec.why.startswith("nothing-to-change")
    [tr] = [e for e in events(ws, "library_completion_try") if e.get("reason") == "held-entry-removed"]
    assert tr["held_removed"] == [ZIPKIN] and tr["source"] == "kb-script"
    credits = [c for c in kb.cases.credits if c[0] == cid]
    assert credits and all(c[2] not in ("build_ok", "improved") for c in credits)
    assert f"held-management: {ZIPKIN} via com.example:docs-starter:1.0" in rec.why
    assert ZIPKIN in {r.what for r in rec.after}


def test_a_try_that_fixes_another_row_and_leaves_the_held_entry_is_kept(cfg, tmp_path):
    body = f"p.replace({SLEUTH_IMPORT!r}, 'import org.springframework.cloud.sleuth.Tracer;', 'import io.micrometer.tracing.Tracer;')"
    fixer = FakeFixer(scripts=[answer(body)])
    orch, ws = held_setup(cfg, tmp_path, fixer)
    report = orch.run()
    [rec] = report.library_completions
    assert rec.state == "partly" and rec.tries == 1
    assert rec.by == ["sbmig:stale-management", f"script:{completion_case_id('sleuth', 'eol|sleuth|import')}:v1"]
    assert rec.why == f"held-management: {ZIPKIN} via com.example:docs-starter:1.0"
    assert [(r.kind, r.what) for r in rec.after] == [("management", ZIPKIN)]
    # the prompt: the held entry is not a row to fix, the lead names it as an entry that must stay
    cluster, ctx = fixer.script_calls[0]
    assert all(ZIPKIN not in e.message for e in cluster.errors)
    lead = "\n".join(ctx.advisory_hints)
    assert "MUST STAY" in lead and f"`{ZIPKIN}` in pom.xml, arrives through {VIA}" in lead


def test_only_held_rows_left_means_no_ask(cfg, tmp_path):
    fixer = FakeFixer()
    orch, ws = held_setup(cfg, tmp_path, fixer, extra_rows=False)
    report = orch.run()
    [rec] = report.library_completions
    assert fixer.script_calls == [] and rec.tries == 0
    assert rec.state == "partly" and rec.by == ["sbmig:stale-management"]
    assert not events(ws, "library_completion_start")              # only held rows left: no case started
    assert rec.why == f"held-management: {ZIPKIN} via com.example:docs-starter:1.0"


def test_a_tree_missing_a_module_is_unknown(cfg, tmp_path, monkeypatch):
    """The real reader: one of two modules prints no root line (its pom sets its own outputFile or skip=true):
    nothing is removed and the reason is journalled; the flow is as before the step existed."""
    from sbmig.build import deptree
    from sbmig.build.deptree import TreeNode
    from sbmig.core.models import GAV
    from .fakes import v2_plan

    def fake_status(ws, cfg, module=None, includes=(), *, standalone=False):
        assert list(includes) == []                       # a full tree: only that prints every module's root
        return [TreeNode(gav=GAV(group_id="com.example", artifact_id="root", version="1"), root=True),
                TreeNode(gav=GAV(group_id="com.example", artifact_id="a", version="1"), root=True)], None
    monkeypatch.setattr(deptree, "dependency_tree_status", fake_status)
    root = mgmt_pom("root", ZIPKIN_PIN, extra="<modules><module>a</module><module>b</module></modules>").replace(
        "<artifactId>root</artifactId>", "<artifactId>root</artifactId><packaging>pom</packaging>")
    child = lambda aid: ("<project><modelVersion>4.0.0</modelVersion><parent><groupId>com.example</groupId>"  # noqa: E731
                         "<artifactId>root</artifactId><version>1</version></parent>"
                         f"<artifactId>{aid}</artifactId><dependencies>{ZK}</dependencies></project>\n")
    ws = Workspace.from_input(fresh(tmp_path, {"pom.xml": root, "a/pom.xml": child("a"), "b/pom.xml": child("b"),
                                                "src/main/java/com/x/A.java": "package com.x;\nclass A {}\n"}),
                              tmp_path / "out", run_id="t-missing")
    orch = make_orch(cfg.model_copy(deep=True), ws, plan=v2_plan(), profile=sleuth_profile())
    orch.plan, orch.profile, orch._real_maven = v2_plan(), sleuth_profile(), True
    found, why = orch._resolved_by_builds([ZIPKIN])
    assert found is None and why == "dependency:tree printed nothing for b"
    [ev] = events(ws, "library_completion_tree")
    assert ev["ok"] is False and ev["why"] == "dependency:tree printed nothing for b"


def test_a_tree_with_every_module_answers(cfg, tmp_path, monkeypatch):
    from sbmig.build import deptree
    from sbmig.build.deptree import TreeNode
    from sbmig.core.models import GAV
    from .fakes import v2_plan

    def fake_status(ws, cfg, module=None, includes=(), *, standalone=False):
        roots = [TreeNode(gav=GAV(group_id="com.example", artifact_id=a, version="1"), root=True) for a in ("root", "a", "b")]
        pin = TreeNode(gav=GAV(group_id="org.springframework.cloud", artifact_id="spring-cloud-sleuth-zipkin",
                               version="3.1.10"), depth=1)
        roots[2].children.append(pin)
        return roots, None
    monkeypatch.setattr(deptree, "dependency_tree_status", fake_status)
    root = mgmt_pom("root", ZIPKIN_PIN, extra="<modules><module>a</module><module>b</module></modules>")
    child = lambda aid: ("<project><modelVersion>4.0.0</modelVersion><parent><groupId>com.example</groupId>"  # noqa: E731
                         f"<artifactId>root</artifactId><version>1</version></parent><artifactId>{aid}</artifactId></project>\n")
    ws = Workspace.from_input(fresh(tmp_path, {"pom.xml": root, "a/pom.xml": child("a"), "b/pom.xml": child("b")}),
                              tmp_path / "out", run_id="t-every")
    orch = make_orch(cfg.model_copy(deep=True), ws, plan=v2_plan(), profile=sleuth_profile())
    orch.plan, orch.profile, orch._real_maven = v2_plan(), sleuth_profile(), True
    found, why = orch._resolved_by_builds([ZIPKIN])
    assert why == "" and found == {ZIPKIN: "org.springframework.cloud:spring-cloud-sleuth-zipkin:3.1.10 (declared directly)"}
