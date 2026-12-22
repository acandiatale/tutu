"""The fix prompt of an upgraded framework run (the framework raised to its Spring Boot line at intake, then the reduced
scope `jdk-jakarta`): "Scope of this run", the project line's target, the system prompt and the verify prompt say what
is true for such a run and name the two versions. A reduced run that was not upgraded, and a full run, get the texts
byte for byte as before (hashes and literals of the texts before this change)."""
from __future__ import annotations

import hashlib

import pytest

from sbmig.core.models import FrameworkEvidence, Phase
from sbmig.fix import ContextPacker, FakeLLMClient, LLMFixer
from sbmig.fix.context import (
    SCOPE_FACTS_TITLE,
    TARGET_MARK,
    plain_version,
    scope_target_text,
    target_text,
    upgrade_of,
    upgrade_scope_head,
)
from sbmig.fix.fixer import load_script_prompts
from tests.analyze.test_framework_upgrade_followup import COORDS, UPGRADED_SUGGESTION
from tests.loop.fakes import FakeBuildRunner, FakeFixer, bad_build, compile_error
from tests.loop.test_asis_parent import FOREIGN, parent_error, pom, set_root
from tests.loop.test_blocked_flow import make_loop as blocked_loop
from tests.loop.test_fixloop_framework import FW, FW_V, fw_cfg, fw_pom, fw_profile, reduce
from tests.loop.test_v21l_versions import _ws, make_loop, pom_build

from .test_fix_script_context import big_java, case, errs_for, sctx

F = "app/src/main/java/a/D0.java"
# sha256 of the system prompts before upgraded runs got their own text (TargetConfig defaults, no extra imports);
# re-pinned when the helper API rules sentence gained the `.mvn/` write refusal
FULL_SYSTEM_SHA256 = "272de4e79505b0b36549e449c017f0e89a2bde00af100ab9f282b6dc4727b7a2"
REDUCED_SYSTEM_SHA256 = "ff8ff92f55365a70615ff98fb32f8b960f56a035793329aec14e952c99d0a2fb"
OLD_TARGET = "JDK 21 and jakarta.* only (framework project: its own Spring / Spring Boot line is kept)"
# the "Scope of this run" lines of a reduced run that is not upgraded, as they were
OLD_HEAD = ("this run: Java 21 and javax.* to jakarta.* only; the parents, the module layout and the Spring / Spring Boot "
            "line are the project's own, sbmig did not restructure anything")
OLD_MAY = ("a fix may: move project code and JSPs to jakarta.*, add jakarta API dependencies, use the jakarta build of a "
           "library still on javax.* (rule 14)")
OLD_MUST_NOT = ("a fix must not: add Spring Boot or the company parents / artifacts, change any <parent>, move modules or "
                "sources")
OLD_BLOCKED = ("a framework artifact still on javax.* (or a library arriving only through one): answer <blocked> naming "
               "it, its owner must provide a jakarta build")
UP = ("2.0.0", "4.1.0")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _up_facts(java="21") -> list[str]:
    return [upgrade_scope_head(*UP, java), "a fix may: x", "a fix must not: y"]


# ---------------------------------------------------------------- unchanged for every run that is not upgraded
def test_full_and_reduced_system_prompts_are_byte_identical():
    load_script_prompts.cache_clear()
    assert _sha(load_script_prompts("v1")[0]) == FULL_SYSTEM_SHA256
    assert _sha(load_script_prompts("v1", (), None, "", "jdk-jakarta", "21")[0]) == REDUCED_SYSTEM_SHA256
    assert _sha(load_script_prompts("v1", (), None, "", "jdk-jakarta", "21", None)[0]) == REDUCED_SYSTEM_SHA256
    # an upgrade passed with the full scope changes nothing
    assert _sha(load_script_prompts("v1", (), None, "", "full", "", UP)[0]) == FULL_SYSTEM_SHA256


def test_the_target_text_is_unchanged_without_the_upgrade(cfg):
    assert scope_target_text() == OLD_TARGET and scope_target_text(cfg) == OLD_TARGET.replace(
        "21", str(cfg.target.java_version), 1)
    assert scope_target_text(cfg, None) == scope_target_text(cfg)


def test_a_reduced_run_that_is_not_upgraded_gets_its_scope_facts_unchanged(cfg, tmp_path):
    loop = reduce(make_loop(fw_cfg(cfg), _ws(tmp_path, {"pom.xml": fw_pom()}), FakeFixer(), pom_build()))
    facts = loop._scope_facts()
    assert facts[0] == OLD_HEAD.replace("Java 21", f"Java {cfg.target.java_version}")
    assert facts[-3:] == [OLD_MAY, OLD_MUST_NOT, OLD_BLOCKED]
    assert upgrade_of(sctx(scope="jdk-jakarta", scope_facts=facts)) is None
    # the upgrade record alone (a run whose profile is not marked) changes nothing
    loop.upgrade = type("U", (), {"to_version": "2.0.0", "boot_version": "4.1.0"})()
    assert loop._scope_facts() == facts


def test_the_fixer_sends_the_old_prompts_to_a_run_that_is_not_upgraded(cfg, ws, put):
    put(F, big_java("D0", n=20))
    client = FakeLLMClient()
    fx = LLMFixer(cfg, client)
    facts = [OLD_HEAD, OLD_MAY, OLD_MUST_NOT, OLD_BLOCKED]
    fx.propose_script(ws, case(errs_for(F, [5])), sctx(scope="jdk-jakarta", scope_facts=facts))
    assert client.calls[0]["messages"][0].content == fx.script_prompts("jdk-jakarta")[0]
    assert _sha(fx.script_prompts("jdk-jakarta")[0]) == _sha(load_script_prompts(
        cfg.llm.prompt_version, tuple(cfg.script.extra_allowed_imports), cfg.script.timeout_seconds, target_text(cfg),
        "jdk-jakarta", str(cfg.target.java_version))[0])


# ---------------------------------------------------------------- the upgraded texts
def test_upgrade_of_reads_the_versions_from_the_scope_head():
    assert upgrade_of(sctx(scope="jdk-jakarta", scope_facts=_up_facts())) == UP
    assert upgrade_of(sctx(scope="full", scope_facts=_up_facts())) is None
    assert upgrade_of(sctx(scope="jdk-jakarta")) is None and upgrade_of(None) is None
    # unknown or odd versions become "?", never text of the project
    head = upgrade_scope_head("", "4.1 ; drop", "21")
    assert head.startswith("this run: Java 21 and javax.* to jakarta.* by the recipes, then the framework raised to "
                           "version ? on Spring Boot ? and ")
    assert upgrade_of(sctx(scope="jdk-jakarta", scope_facts=[head])) == ("?", "?")
    assert plain_version("2.0.0-RC1+b7") == "2.0.0-RC1+b7" and plain_version("a b") == "?" and plain_version(None) == "?"


def test_the_upgraded_target_text_names_the_versions(cfg):
    t = scope_target_text(cfg, UP)
    assert t == (f"JDK {cfg.target.java_version} and jakarta.* on Spring Boot 4.1.0 (framework project: the framework "
                 "was upgraded to 2.0.0 on its Spring Boot line)")
    assert "kept" not in t and "only" not in t


def test_the_upgraded_system_prompt(cfg):
    text, _ = load_script_prompts("v1", (), None, "", "jdk-jakarta", "21", UP)
    flat = " ".join(text.split())
    assert "{{" not in text and "{%" not in text
    assert ("after the recipes, the run raised the framework to version 2.0.0 on Spring Boot 4.1.0 and made the project "
            "a Spring Boot application that imports its XML bean definitions with `@ImportResource`") in flat
    assert "intake" not in flat
    assert ("never move modules, never bring `web.xml` back, never change the `@ImportResource` list (commenting it out "
            "included), never delete or move the XML files it imports, remove bean definitions from them or change "
            "the `resource` of their `<import>` elements, never replace the XML bean definitions imported with "
            "`@ImportResource` by Java configuration, never downgrade Java or Spring Boot.") in flat
    assert "on the Spring Boot 4.1.0 line the upgrade set" in flat
    assert "Dependencies change as in any Spring Boot project" in flat
    assert "`parent chain: manages g:a at v` (the parent chain after the upgrade)" in flat
    for old in ("sbmig did NOT restructure the project", "its Spring / Spring Boot line are its own",
                "never add Spring Boot", "no Spring Boot upgrade", "(the project's own parent)", "and nothing else"):
        assert old not in flat, old
    # what every reduced run shares stays
    for common in ("Never change any `<parent>`", "EXCEPT the framework artifact itself", "ONE script fixes every error",
                   "Never change a dependency's MAJOR version", "## Output format (mandatory)"):
        assert common in flat, common


def test_the_fixer_sends_the_upgraded_prompts(cfg, ws, put):
    put(F, big_java("D0", n=20))
    client = FakeLLMClient()
    fx = LLMFixer(cfg, client)
    summary = "case=spring_boot java=1.8" + TARGET_MARK + target_text(cfg)
    fx.propose_script(ws, case(errs_for(F, [5])), sctx(scope="jdk-jakarta", scope_facts=_up_facts(),
                                                       profile_summary=summary))
    system, user = (m.content for m in client.calls[0]["messages"][:2])
    assert system == fx.script_prompts("jdk-jakarta", UP)[0] and "version 2.0.0 on Spring Boot 4.1.0" in " ".join(system.split())
    assert system != fx.script_prompts("jdk-jakarta")[0]
    assert f"## {SCOPE_FACTS_TITLE}\n- {_up_facts()[0]}" in user
    assert TARGET_MARK + scope_target_text(cfg, UP) in user and OLD_TARGET not in user


def test_the_packer_header_names_the_upgrade(cfg, ws, put):
    put(F, big_java("D0", n=20))
    summary = "case=spring_boot java=1.8" + TARGET_MARK + target_text(cfg)
    packed = ContextPacker(cfg).pack_script(ws, case(errs_for(F, [5])), sctx(
        scope="jdk-jakarta", scope_facts=_up_facts(), profile_summary=summary))
    header = dict(packed.sections)["Case"]
    assert scope_target_text(cfg, UP) in header and "its own Spring / Spring Boot line is kept" not in header


def test_the_verify_prompt_names_the_upgrade(cfg):
    from .test_v21d_verify import cluster, ctx
    fx = LLMFixer(cfg, FakeLLMClient())
    summary = "case=spring_boot java=1.8" + TARGET_MARK + target_text(cfg)
    up = fx.build_verify_messages(cluster(), ctx(profile_summary=summary, scope="jdk-jakarta",
                                                 scope_facts=_up_facts()), [], "")
    assert f"migrated automatically to {scope_target_text(cfg, UP)}." in up[0].content
    assert scope_target_text(cfg, UP) in up[1].content
    red = fx.build_verify_messages(cluster(), ctx(profile_summary=summary, scope="jdk-jakarta"), [], "")
    assert f"migrated automatically to {scope_target_text(cfg)}." in red[0].content


# ---------------------------------------------------------------- the fix loop's facts of an upgraded run
def _info(to="2.0.0", boot="4.1.0", upgraded=True):
    from sbmig.core.models import UpgradeInfo
    return UpgradeInfo(upgraded=upgraded, framework="Example", from_version="1.0.0", to_version=to, boot_version=boot)


def _upgraded(loop, to="2.0.0", boot="4.1.0", *evidence):
    """A loop of an upgraded run after `transform.framework_upgrade`: the profile is the analysis of the uploaded
    tree (the framework at 1.0.0), `loop.upgrade` is `report.upgrade` (set by `Orchestrator._upgrade_refresh`)."""
    reduce(loop, *(evidence or [FrameworkEvidence(source="direct", artifact=FW, version="1.0.0", where="pom.xml")]))
    loop.profile.framework.way = "upgrade"
    loop.upgrade = _info(to, boot)
    return loop


def test_the_scope_facts_of_an_upgraded_run(cfg, tmp_path):
    loop = _upgraded(make_loop(fw_cfg(cfg), _ws(tmp_path, {"pom.xml": fw_pom()}), FakeFixer(), pom_build()))
    facts = loop._scope_facts()
    java = cfg.target.java_version
    assert facts[0] == upgrade_scope_head("2.0.0", "4.1.0", java)
    assert facts[0] == (f"this run: Java {java} and javax.* to jakarta.* by the recipes, then the framework raised to "
                        "version 2.0.0 on Spring Boot 4.1.0 and the project made a Spring Boot application that imports "
                        "its XML bean definitions with @ImportResource")
    # the evidence is the analysis of the uploaded tree (1.0.0); the version to keep is the upgraded one
    assert f"framework artifact {FW} 2.0.0 (direct: pom.xml) — never change its version, never remove or replace it" \
        in facts
    assert "1.0.0" not in " ".join(facts)
    may, must_not = facts[-3], facts[-2]
    assert may == ("a fix may: change project sources and JSPs, and change dependencies as in any Spring Boot project "
                   "(versions by rule 14)")
    assert must_not == ("a fix must not: change the framework's version, change any <parent>, move modules, bring "
                        "web.xml back, change the @ImportResource list, delete or move the imported XML files, remove "
                        "bean definitions from them, change the resource of their <import> elements, replace the XML "
                        "bean definitions imported with @ImportResource by Java configuration")
    assert "add Spring Boot" not in " ".join(facts) and "sbmig did not restructure" not in " ".join(facts)
    from sbmig.loop.fixloop import SCOPE_FACTS_MAX_CHARS
    assert sum(len(f) + 3 for f in facts) <= SCOPE_FACTS_MAX_CHARS
    assert upgrade_of(sctx(scope="jdk-jakarta", scope_facts=facts)) == ("2.0.0", "4.1.0")


def test_unknown_versions_read_as_question_marks(cfg, tmp_path):
    loop = _upgraded(make_loop(fw_cfg(cfg), _ws(tmp_path, {"pom.xml": fw_pom()}), FakeFixer(), pom_build()), "", "")
    assert "then the framework raised to version ? on Spring Boot ? and " in loop._scope_facts()[0]


def test_the_fix_context_of_an_upgraded_run_reaches_the_fixer(cfg, tmp_path):
    from tests.loop.fakes import answer
    from tests.loop.test_v21l_versions import FOO
    ws = _ws(tmp_path, {"pom.xml": fw_pom(), FOO: "class Foo { broken }\n"})
    fixer = FakeFixer(scripts=[answer(edits=[{"op": "write", "path": FOO, "content": "class Foo { ok }\n"}])])
    loop = _upgraded(make_loop(fw_cfg(cfg), ws, fixer, pom_build(broken_file=FOO)))
    assert loop.run(Phase.VERIFY, "package", 3).ok
    [ctx] = fixer.contexts
    assert ctx.scope == "jdk-jakarta" and upgrade_of(ctx) == ("2.0.0", "4.1.0")


def test_the_parent_abort_of_an_upgraded_run(cfg, ws):
    set_root(ws, pom(FOREIGN.rsplit(":", 1)[0], "9.9"))
    g = FOREIGN.rsplit(":", 1)[0]
    fixer = FakeFixer(fn=lambda *a: pytest.fail("the LLM must not be asked"),
                      script_fn=lambda *a, **k: pytest.fail("the LLM must not be asked"))
    build = FakeBuildRunner(ws, fn=lambda w, c: bad_build(parent_error(g, "9.9")))
    profile = fw_profile()
    profile.framework.way = "upgrade"
    loop = blocked_loop(fw_cfg(cfg), ws, profile, build=build, fixer=fixer)
    loop.upgrade = _info()
    pr = loop.run(Phase.VERIFY, "package", 4)
    assert loop.aborted.startswith(f"Maven cannot resolve the parent pom {FOREIGN}; an upgraded framework project keeps "
                                   "the parent pom the upgrade left (the Spring Boot parent it set, or the project's own "
                                   "parent it kept), so the repository must serve it (settings: ")
    assert pr.blocked[0].suggestion == UPGRADED_SUGGESTION.replace(COORDS, FOREIGN)
    from sbmig.report.i18n import tr_line
    assert "업그레이드가 정한 부모 pom" in tr_line("ko", loop.aborted)
    assert "업그레이드가 정한 부모 pom" in tr_line("ko", pr.blocked[0].suggestion)


# ---------------------------------------------------------------- the orchestrator hands the upgrade to the loop
@pytest.fixture()
def up_cfg(cfg, tmp_path):
    c = cfg.model_copy(deep=True)
    c.framework.artifacts = ["example-fw-core"]
    c.framework.mode = "upgrade"
    c.build.local_repo = str(tmp_path / "m2")
    c.upgrade.versions = {"org.jboss:jboss-vfs": "3.3.2.Final"}
    c.upgrade.min_version = "2.0.0"           # the stand-in's Spring Boot line starts here (docs/FW-UPGRADE.md section 1)
    v = c.loop.phases.get("verify")
    if v is not None:
        v.max_iterations = 1
    return c


@pytest.fixture()
def boot_bom(monkeypatch):
    from sbmig.build import boot_bom
    facts = boot_bom.BootBomFacts(version="4.1.0", managed={"org.springframework:spring-webmvc": "7.0.1"},
                                  properties={"spring-framework.version": "7.0.1"}, sources=["fake"])
    monkeypatch.setattr(boot_bom, "load_boot_bom_facts", lambda cfg, version=None: facts)


def _upgraded_run(up_cfg, tmp_path, fix_loop: bool):
    from sbmig.plan import build_plan
    from tests.loop.test_intake_upgrade import APP, TARGET, _fw_profile, _orch
    from tests.fwupgrade.test_pipeline import classic
    from tests.loop.test_intake_upgrade import _ws as up_ws
    up_cfg.upgrade.fix_loop = fix_loop
    src = tmp_path / "src" / "shop-app"
    classic(src)                     # no ignored files: the upgrade refuses to change what the snapshot cannot hold
    ws = up_ws(tmp_path, src)
    fixer = FakeFixer()

    def build(w, c):
        if (c.get("label") or "").startswith("verify") or c.get("goal") == "clean package":
            return bad_build(compile_error(APP), goal=c.get("goal") or "package")
        from tests.loop.fakes import ok_build
        return ok_build(c.get("goal") or "compile")
    orch = _orch(up_cfg, ws, profile=_fw_profile(), planner=lambda p, c, k: build_plan(p, c, k),
                 build=FakeBuildRunner(ws, fn=build), fixer=fixer)
    report = orch.run()
    assert report.upgrade is not None and report.upgrade.upgraded and report.upgrade.to_version == TARGET
    return orch, report, fixer


@pytest.mark.usefixtures("boot_bom")
def test_an_upgraded_run_hands_its_versions_to_the_fix_prompt(up_cfg, tmp_path):
    orch, report, fixer = _upgraded_run(up_cfg, tmp_path, fix_loop=True)
    # set at the step by Orchestrator._upgrade_refresh, after the recipes and before the verify build
    assert orch.loop.upgrade is report.upgrade
    steps = [s.id for s in orch.plan.steps]
    assert steps.index("transform.framework_upgrade") < steps.index("verify.build")
    assert fixer.contexts, "the fix loop never asked the fixer"
    u = report.upgrade
    assert upgrade_of(fixer.contexts[0]) == (plain_version(u.to_version), plain_version(u.boot_version))
    assert fixer.contexts[0].scope_facts[0] == upgrade_scope_head(u.to_version, u.boot_version,
                                                                  up_cfg.target.java_version)


@pytest.mark.usefixtures("boot_bom")
def test_an_upgraded_run_without_the_fix_loop_names_upgrade_fix_loop(up_cfg, tmp_path):
    from sbmig.analyze.framework import no_fix_loop_followup
    orch, report, fixer = _upgraded_run(up_cfg, tmp_path, fix_loop=False)
    assert not fixer.contexts
    assert no_fix_loop_followup(len(report.unresolved), True) in report.manual_followups
    assert not any("framework.fix_loop" in f for f in report.manual_followups)
    from sbmig.analyze.framework import framework_followup, is_planned_upgrade_line, upgrade_outcome_line
    # the planned line of the analysis is settled when the report is written
    assert framework_followup(orch.profile.framework) not in report.manual_followups
    assert not any(is_planned_upgrade_line(f) for f in report.manual_followups)
    assert upgrade_outcome_line(orch.profile.framework, True) in report.manual_followups
    assert not any("Jakarta만 적용" in f or "프레임워크 버전은 그대로" in f for f in report.manual_followups)
    notes = " ".join(report.phases[-1].notes)
    assert "upgrade.fix_loop: false" in notes
    from sbmig.analyze.framework import NO_FIX_LOOP_NOTE, UPGRADE_NO_FIX_LOOP_NOTE
    entries = (orch.ws.run_dir / "errors.jsonl").read_text(encoding="utf-8")
    assert UPGRADE_NO_FIX_LOOP_NOTE in entries and NO_FIX_LOOP_NOTE not in entries


# ---------------------------------------------------------------- planned but not applied: nothing changes
@pytest.mark.parametrize("upgrade", [None, "skipped"], ids=["before-the-step", "nothing-to-change"])
def test_a_planned_upgrade_that_is_not_applied_keeps_the_reduced_texts(cfg, tmp_path, upgrade):
    plain = reduce(make_loop(fw_cfg(cfg), _ws(tmp_path / "a", {"pom.xml": fw_pom()}), FakeFixer(), pom_build()))
    loop = reduce(make_loop(fw_cfg(cfg), _ws(tmp_path / "b", {"pom.xml": fw_pom()}), FakeFixer(), pom_build()))
    loop.profile.framework.way = "upgrade"
    loop.upgrade = None if upgrade is None else _info(upgraded=False)
    assert loop._upgrade_versions() is None
    assert loop._scope_facts() == plain._scope_facts()
    assert loop._framework_versions(FW) == plain._framework_versions(FW) == {FW_V}


# ---------------------------------------------------------------- the guard: which version a family artifact may take
def _added_framework(cfg, tmp_path, version: str, upgraded: bool):
    from types import SimpleNamespace

    from tests.loop.test_v21l_versions import IO, _pom
    ws = _ws(tmp_path, {"pom.xml": _pom([(IO, "2.11.0")])})
    loop = make_loop(fw_cfg(cfg), ws, FakeFixer(), pom_build())
    if upgraded:
        _upgraded(loop)
    else:
        reduce(loop, FrameworkEvidence(source="direct", artifact=FW, version="1.0.0", where="pom.xml"))
    pre = ws.head()
    ws.write("pom.xml", _pom([(FW, version), (IO, "2.11.0")]))
    return loop._framework_guard(SimpleNamespace(id="a1", source="llm"), pre, ["pom.xml"])


def test_an_upgraded_run_lets_an_attempt_add_the_framework_at_the_upgraded_version_only(cfg, tmp_path):
    assert _added_framework(cfg, tmp_path / "new", "2.0.0", True) == ""
    why = _added_framework(cfg, tmp_path / "old", "1.0.0", True)
    assert f"added the framework artifact {FW} at version 1.0.0" in why
    assert _upgraded(make_loop(fw_cfg(cfg), _ws(tmp_path / "v", {"pom.xml": fw_pom()}), FakeFixer(),
                               pom_build()))._framework_versions(FW) == {"2.0.0"}


def test_a_run_that_is_not_upgraded_keeps_the_analysed_version(cfg, tmp_path):
    assert _added_framework(cfg, tmp_path / "old", "1.0.0", False) == ""
    assert f"added the framework artifact {FW} at version 2.0.0" in _added_framework(cfg, tmp_path / "new", "2.0.0",
                                                                                      False)


# ---------------------------------------------------------------- the KB scope of an applied upgrade
def _kb_run(cfg, tmp_path, store, way: str, upgrade=None, answers=()):
    from sbmig.loop import BuildFixLoop, LoopBudget
    from sbmig.triage import Triager
    from tests.loop.fakes import FakeKB, FakeScriptRunner, make_profile
    from tests.loop.test_v21l_versions import FOO, PomApplier
    ws = _ws(tmp_path, {"pom.xml": fw_pom(), FOO: "class Foo { broken }\n"})
    c = fw_cfg(cfg)
    loop = BuildFixLoop(c, ws, FakeBuildRunner(ws, fn=pom_build(broken_file=FOO)), Triager(c),
                        FakeFixer(scripts=list(answers)), FakeKB(cases=store), make_profile(),
                        budget=LoopBudget.from_config(c), edit_applier=PomApplier(), script_runner=FakeScriptRunner())
    reduce(loop)
    loop.profile.framework.way = way
    loop.upgrade = upgrade
    return ws, loop


def _fix_code():
    from tests.loop.test_v21l_versions import FOO
    return f"def fix(p):\n    p.write({FOO!r}, 'class Foo {{ ok }}\\n')\n"


@pytest.mark.parametrize("way, upgrade, scope", [
    ("", None, "jdk-jakarta"),                         # a plain reduced run
    ("upgrade", None, "jdk-jakarta"),                  # planned, before the step
    ("upgrade", "skipped", "jdk-jakarta"),             # the step had nothing to change
    ("upgrade", "applied", "fw-upgrade"),
], ids=["reduced", "planned", "skipped", "applied"])
def test_the_run_scope_the_loop_stores_and_asks(cfg, tmp_path, way, upgrade, scope):
    from sbmig.errors import CaseStore
    from sbmig.loop.fixloop import SCOPE_UPGRADED
    info = {None: None, "skipped": _info(upgraded=False), "applied": _info()}[upgrade]
    _, loop = _kb_run(cfg, tmp_path, CaseStore(tmp_path / "kb", None), way, info)
    assert loop._run_scope() == scope and loop.cases.run_scope() == scope
    assert SCOPE_UPGRADED == "fw-upgrade"


def _stored_case(cfg, tmp_path, applied: bool) -> dict:
    import json

    from sbmig.errors import CaseStore
    from tests.loop.fakes import answer
    store = CaseStore(tmp_path / "kb", None)
    _, loop = _kb_run(cfg, tmp_path / "p", store, "upgrade" if applied else "", _info() if applied else None,
                       answers=[answer(code=_fix_code())])
    assert loop.run(Phase.VERIFY, "package", 3).ok
    [d] = [p for p in (tmp_path / "kb" / "cases").iterdir() if p.is_dir()]
    return json.loads((d / "case.json").read_text(encoding="utf-8"))


def _scrub(rec: dict) -> dict:
    """Drops what differs between two runs by construction (times), keeps everything else."""
    import copy
    rec = copy.deepcopy(rec)
    for s in rec.get("scripts", []):
        for k in ("created", "at", "updated"):
            s.pop(k, None)
        for r in s.get("runs", []):
            r.pop("at", None)
    for k in ("first_seen", "last_seen", "updated", "created", "updated_at", "created_at"):
        rec.pop(k, None)
    for s in rec.get("scripts", []):
        for k in [k for k in s if k.endswith("_at")]:
            s.pop(k)
        for r in s.get("runs", []):
            for k in [k for k in r if k.endswith("_at")]:
                r.pop(k)
    return rec


def test_an_applied_upgrade_stores_its_own_scope_and_nothing_else_changes(cfg, tmp_path):
    plain = _stored_case(cfg, tmp_path / "plain", applied=False)
    up = _stored_case(cfg, tmp_path / "up", applied=True)
    assert [s["scope"] for s in plain["scripts"]] == ["jdk-jakarta"]
    assert [s["scope"] for s in up["scripts"]] == ["fw-upgrade"]
    assert [r["scope"] for r in up["scripts"][0]["runs"]] == ["fw-upgrade"] * len(up["scripts"][0]["runs"])
    # the same record apart from the scope values: same case id, L2, script file, counts, results
    assert up["solution_scope"] == "fw-upgrade" and plain["solution_scope"] == "jdk-jakarta"
    swapped = _scrub(up)
    swapped["solution_scope"] = "jdk-jakarta"
    for s in swapped["scripts"]:
        s["scope"] = "jdk-jakarta"
        for r in s.get("runs", []):
            r["scope"] = "jdk-jakarta"
    assert swapped == _scrub(plain)


def test_reuse_ranks_by_the_applied_scope(cfg, tmp_path):
    """A version of a plain reduced run and one of an upgraded run: each kind of run reuses its own first."""
    from sbmig.errors import CaseStore, case_id_for
    from tests.loop.test_v21l_versions import FOO
    l2 = "compile|cannot_find_symbol|X"
    case_id = case_id_for(l2)
    store = CaseStore(tmp_path / "kb", None)
    red = f"def fix(p):\n    p.write({FOO!r}, 'class Foo {{ ok }}\\n')\n    p.log('reduced')\n"
    upg = f"def fix(p):\n    p.write({FOO!r}, 'class Foo {{ ok }}\\n')\n    p.log('upgraded')\n"
    v_red = store.add_script(case_id, l2, red, run_id="R1", project="a", scope="jdk-jakarta").version
    store.credit(case_id, v_red, "improved", project="b", run_id="R2", round=1, n=1, scope="jdk-jakarta")
    v_up = store.add_script(case_id, l2, upg, run_id="U1", project="c", scope="fw-upgrade").version
    store.credit(case_id, v_up, "improved", project="d", run_id="U2", round=1, n=1, scope="fw-upgrade")
    # the reduced version is credited again so it is the proven one with more successes in every ranking but scope
    ws, loop = _kb_run(cfg, tmp_path / "u", store, "upgrade", _info())
    pr = loop.run(Phase.VERIFY, "package", 3)
    assert pr.ok and (pr.attempts[0].script_mode, pr.attempts[0].script_version) == ("reuse", v_up)
    _, loop = _kb_run(cfg, tmp_path / "r", store, "")
    pr = loop.run(Phase.VERIFY, "package", 3)
    assert pr.ok and (pr.attempts[0].script_mode, pr.attempts[0].script_version) == ("reuse", v_red)
    # the store's own order agrees, and the plain scopes are as before
    assert store.best(case_id, "fw-upgrade")[0].version == v_up
    assert store.best(case_id, "jdk-jakarta")[0].version == v_red


# ---------------------------------------------------------------- KB: rebuilt rollbacks and the hint labels
KB_L2 = "compile|package_not_found|javax.servlet.http"
GUARD_PLAIN = "framework project: the attempt changed the <parent> of pom.xml — nothing of it was kept"


def _kb_cfg(cfg, tmp_path):
    return cfg.model_copy(update={"kb": cfg.kb.model_copy(update={"dir": str(tmp_path / "kb")})})


def _kb_cluster():
    from sbmig.core.models import BuildError, ErrorCluster, ErrorKind
    from sbmig.errors import case_id_for
    err = BuildError(kind=ErrorKind.COMPILE, message="package javax.servlet.http does not exist", file="A.java",
                     line=1, signature=KB_L2 + "|L1", signature_generic=KB_L2)
    return ErrorCluster(id="c", kind=ErrorKind.COMPILE, errors=[err], case_id=case_id_for(KB_L2),
                        signatures=[KB_L2 + "|L1"])


def _rollback_entry(run_id: str, version: int, note: str):
    from sbmig.core.models import ErrorEntry, ErrorKind, FixTry
    from sbmig.errors import case_id_for
    return ErrorEntry(id=f"e-{run_id}", run_id=run_id, project=f"p-{run_id}", case_id=case_id_for(KB_L2), l2=KB_L2,
                      kind=ErrorKind.COMPILE, file="A.java", line=1, message="package javax.servlet.http does not exist",
                      seen="compile", status="unresolved",
                      tries=[FixTry(n=1, round=1, source="kb-script", script_version=version, applied="script",
                                    result="apply_failed", note=note)])


def _rebuilt(tmp_path, entries, extra=None):
    from sbmig.errors import CaseStore, case_id_for
    store = CaseStore(tmp_path / "kb", None)
    c = case_id_for(KB_L2)
    v1 = store.add_script(c, KB_L2, "def fix(p):\n    pass\n", run_id="F1", project="a", scope="full").version
    if extra:
        extra(store, c)
    store.record_run(entries)
    store.recount()
    s = next(x for x in store.find(c).scripts if x.version == v1)
    return store, c, [(r.run_id, r.result, r.scope) for r in s.runs]


def test_a_rebuilt_rollback_of_an_upgraded_run_is_not_labelled_reduced(tmp_path):
    from sbmig.errors.cases import OUT_OF_SCOPE, UPGRADED_GUARD_NOTE
    # the guard sentence of an applied upgrade carries the mark at its head
    note = GUARD_PLAIN.replace("framework project:", UPGRADED_GUARD_NOTE, 1)
    _s, _c, runs = _rebuilt(tmp_path / "a", [_rollback_entry("U9", 1, note)])
    assert runs == [("U9", OUT_OF_SCOPE, "fw-upgrade")]
    # no mark in the note, but the case's own records name the run as an upgraded one
    def known(store, c):
        v = store.add_script(c, KB_L2, "def fix(p):\n    p.log('u')\n", run_id="U8", project="u", scope="fw-upgrade")
        store.credit(c, v.version, "improved", project="u", run_id="U8", round=1, n=2, scope="fw-upgrade")
    _s, _c, runs = _rebuilt(tmp_path / "b", [_rollback_entry("U8", 1, GUARD_PLAIN)], known)
    assert runs == [("U8", OUT_OF_SCOPE, "fw-upgrade")]
    # a plain reduced run keeps today's value
    _s, _c, runs = _rebuilt(tmp_path / "c", [_rollback_entry("R9", 1, GUARD_PLAIN)])
    assert runs == [("R9", OUT_OF_SCOPE, "jdk-jakarta")]


def test_rebuilt_records_of_runs_that_are_not_upgraded_are_byte_identical(tmp_path, monkeypatch):
    """The same rebuild with today's rule (every rebuilt rollback `jdk-jakarta`) and with the new one."""
    from sbmig.errors import CaseStore
    from sbmig.errors.cases import SCOPE_REDUCED

    def known(store, c):
        v = store.add_script(c, KB_L2, "def fix(p):\n    p.log('r')\n", run_id="R1", project="r", scope="jdk-jakarta")
        store.credit(c, v.version, "improved", project="r", run_id="R1", round=1, n=2, scope="jdk-jakarta")
    entries = [_rollback_entry("R9", 1, GUARD_PLAIN), _rollback_entry("R1", 1, GUARD_PLAIN),
               _rollback_entry("F7", 1, "framework project: " + "x" * 700)]
    store, c, _ = _rebuilt(tmp_path / "new", entries, known)
    new = (store.cases_dir / c / "case.json").read_text(encoding="utf-8")
    monkeypatch.setattr(CaseStore, "_rollback_scope", staticmethod(lambda run_id, t, upgraded: SCOPE_REDUCED))
    store, c, _ = _rebuilt(tmp_path / "old", entries, known)
    old = (store.cases_dir / c / "case.json").read_text(encoding="utf-8")
    import re
    stamp = re.compile(r'"(?:[a-z_]*_at|at|created|updated)": "[^"]*"')
    assert stamp.sub("", new) == stamp.sub("", old)


def test_the_guard_sentence_of_an_upgraded_run_carries_the_mark(cfg, tmp_path):
    from types import SimpleNamespace

    from sbmig.errors.cases import UPGRADED_GUARD_NOTE
    from sbmig.loop.fixloop import FRAMEWORK_GUARD_INCOMPLETE, FRAMEWORK_GUARD_PREFIX
    plain = reduce(make_loop(fw_cfg(cfg), _ws(tmp_path / "p", {"pom.xml": fw_pom()}), FakeFixer(), pom_build()))
    up = _upgraded(make_loop(fw_cfg(cfg), _ws(tmp_path / "u", {"pom.xml": fw_pom()}), FakeFixer(), pom_build()))
    for loop in (plain, up):
        pre = loop.ws.head()
        loop.ws.write("pom.xml", fw_pom(parent="com.example.fw:example-fw-parent:9.9"))
        loop._why = loop._framework_guard(SimpleNamespace(id="a1", source="llm"), pre, ["pom.xml"])
    assert plain._why.startswith(FRAMEWORK_GUARD_PREFIX + " the attempt changed the <parent>")
    assert UPGRADED_GUARD_NOTE not in plain._why
    assert up._why.startswith(UPGRADED_GUARD_NOTE + " the attempt changed the <parent>")
    assert up._why.replace(UPGRADED_GUARD_NOTE, FRAMEWORK_GUARD_PREFIX, 1) == plain._why
    assert plain._guard_sentence(FRAMEWORK_GUARD_INCOMPLETE) == FRAMEWORK_GUARD_INCOMPLETE
    assert up._guard_sentence(FRAMEWORK_GUARD_INCOMPLETE).startswith(UPGRADED_GUARD_NOTE)


class _Prof:
    def __init__(self, reduced: bool):
        self.reduced_scope = reduced


def _kb_with(cfg, tmp_path, scope: str, solution: str):
    from sbmig.errors import case_id_for
    from sbmig.kb import FileKnowledgeBase
    kb = FileKnowledgeBase(_kb_cfg(cfg, tmp_path))
    kb.cases.add_script(case_id_for(KB_L2), KB_L2, "def fix(p):\n    pass\n", run_id="X1", project="a",
                        solution=solution, scope=scope)
    return kb


def test_hint_labels_between_reduced_and_upgraded_runs(cfg, tmp_path):
    from sbmig.kb.store import SOURCE_LABELS
    assert SOURCE_LABELS["fw-upgrade"] == "fw-upgrade (framework-upgraded)"
    # a solution of a reduced run, shown in an upgraded run
    kb = _kb_with(cfg, tmp_path / "r", "jdk-jakarta", "explicit servlet-api 6 version")
    hint = kb.match(_kb_cluster(), None, _Prof(True), scope="fw-upgrade").hints[0]
    assert "last solution [from a jdk-jakarta (reduced-scope) run] — explicit servlet-api 6 version" in hint
    # the reduced run itself: no label, as before
    assert "[from" not in kb.match(_kb_cluster(), None, _Prof(True)).hints[0]
    # the reverse: a solution of an upgraded run, shown in a reduced run and in a full run
    kb = _kb_with(cfg, tmp_path / "u", "fw-upgrade", "starter instead of the servlet api")
    assert "last solution [from a fw-upgrade (framework-upgraded) run] — starter" in \
        kb.match(_kb_cluster(), None, _Prof(True)).hints[0]
    assert "[from a fw-upgrade (framework-upgraded) run]" in kb.match(_kb_cluster(), None, _Prof(False)).hints[0]
    assert "[from" not in kb.match(_kb_cluster(), None, _Prof(True), scope="fw-upgrade").hints[0]


def test_hints_of_runs_that_are_not_upgraded_are_unchanged(cfg, tmp_path):
    kb = _kb_with(cfg, tmp_path, "full", "import jakarta.servlet")
    for prof in (_Prof(True), _Prof(False), None):
        a = kb.match(_kb_cluster(), None, prof)
        b = kb.match(_kb_cluster(), None, prof, scope=None)
        assert a.model_dump() == b.model_dump()


def test_the_loop_passes_the_scope_only_for_an_applied_upgrade(cfg, tmp_path):
    from sbmig.errors import CaseStore
    from sbmig.kb import FileKnowledgeBase

    class Spy(FileKnowledgeBase):
        def __init__(self, c):
            super().__init__(c)
            self.calls: list[dict] = []

        def match(self, cluster, ws=None, profile=None, **kw):
            self.calls.append(dict(kw))
            return super().match(cluster, ws, profile, **kw)

    for way, info, want in (("", None, {}), ("upgrade", None, {}), ("upgrade", "applied", {"scope": "fw-upgrade"})):
        _, loop = _kb_run(cfg, tmp_path / f"{way}-{info}", CaseStore(tmp_path / "kb0", None), way,
                          _info() if info else None)
        loop.kb = Spy(_kb_cfg(cfg, tmp_path / f"kb-{way}-{info}"))
        loop._kb_match(_kb_cluster())
        assert loop.kb.calls == [want], (way, info)


# ---------------------------------------------------------------- the guard protects what the upgrade made
APP_JAVA = "src/main/java/com/example/shop/boot/OrderWebApplication.java"
CTX_XML = "src/main/resources/applicationContext.xml"
WEB_XML = "src/main/webapp/WEB-INF/web.xml"
PROPS = "src/main/resources/application.properties"
APP_TEXT = ("package com.example.shop.boot;\n\nimport org.springframework.boot.autoconfigure.SpringBootApplication;\n"
            "import org.springframework.context.annotation.ImportResource;\n\n@SpringBootApplication\n"
            "@ImportResource({\"classpath:applicationContext.xml\"})\npublic class OrderWebApplication {\n}\n")


def _fixed_foo() -> str:
    from tests.loop.test_v21l_versions import FOO
    return f"    p.write({FOO!r}, 'class Foo {{ ok }}\\n')\n"


# four fix attempts on an upgraded tree: delete the imported XML, add a dependency, add a property, fix the code and
# strip @ImportResource
A2_DELXML = f"def fix(p):\n    if p.exists({CTX_XML!r}):\n        p.delete({CTX_XML!r})\n"
A3_DEP = ("def fix(p):\n    t = p.read('pom.xml')\n    if 'commons-lang3' not in t:\n"
          "        p.write('pom.xml', t.replace('<dependencies>', '<dependencies><dependency><groupId>org.apache.commons"
          "</groupId><artifactId>commons-lang3</artifactId><version>3.14.0</version></dependency>', 1))\n")
PROPS_ONLY = (f"def fix(p):\n    t = p.read({PROPS!r})\n    if 'probe.added' not in t:\n"
              f"        p.write({PROPS!r}, t + 'probe.added=1\\n')\n")
A1B_NOIMPORT_FIX = ("import re\n\ndef fix(p):\n" + _fixed_foo() +
                    f"    t = p.read({APP_JAVA!r})\n"
                    f"    p.write({APP_JAVA!r}, re.sub(r'@ImportResource\\(\\{{[^}}]*\\}}\\)\\n', '', t))\n")
WEBXML_BACK = "def fix(p):\n" + _fixed_foo() + f"    p.write({WEB_XML!r}, '<web-app/>\\n')\n"
LEGIT = ("def fix(p):\n" + _fixed_foo() + f"    t = p.read({APP_JAVA!r})\n    if 'NAME' not in t:\n"
         f"        p.replace({APP_JAVA!r}, 'public class OrderWebApplication {{\\n', "
         "'public class OrderWebApplication {\\n    static final String NAME = \"order\";\\n')\n")


def _app_info():
    from sbmig.core.models import UpgradeInfo
    return UpgradeInfo(upgraded=True, framework="Example", from_version="1.0.0", to_version="2.0.0",
                       boot_version="4.1.0", modules=[{"path": ".", "web": "true", "packaging": "war"}],
                       kept_xml=["classpath:applicationContext.xml"], removed=[WEB_XML])


def _guard_loop(cfg, tmp_path, store, codes, *, upgraded=True):
    from sbmig.loop import BuildFixLoop, LoopBudget
    from sbmig.triage import Triager
    from tests.loop.fakes import FakeKB, FakeScriptRunner, answer, make_profile
    from tests.loop.test_v21l_versions import FOO, PomApplier
    ws = _ws(tmp_path, {"pom.xml": fw_pom(version="2.0.0"), FOO: "class Foo { broken }\n", APP_JAVA: APP_TEXT,
                        CTX_XML: "<beans/>\n", PROPS: "own.key=1\n"})
    c = fw_cfg(cfg)
    loop = BuildFixLoop(c, ws, FakeBuildRunner(ws, fn=pom_build(broken_file=FOO)), Triager(c),
                        FakeFixer(scripts=[answer(code=x) for x in codes]), FakeKB(cases=store), make_profile(),
                        budget=LoopBudget.from_config(c), edit_applier=PomApplier(), script_runner=FakeScriptRunner())
    reduce(loop, FrameworkEvidence(source="direct", artifact=FW, version="1.0.0", where="pom.xml"))
    if upgraded:
        loop.profile.framework.way = "upgrade"
        loop.upgrade = _app_info()
    return ws, loop


def _versions(store):
    from sbmig.errors import case_id_for
    case = store.find(case_id_for("compile|cannot_find_symbol|X"))
    return {s.version: s for s in (case.scripts if case else [])}


def test_attempts_that_undo_the_upgrade_are_rolled_back_and_retired(cfg, tmp_path):
    from sbmig.errors import CaseStore
    from sbmig.loop.fixloop import UPGRADE_GUARD_MARK
    store = CaseStore(tmp_path / "kb", None)
    ws, loop = _guard_loop(cfg, tmp_path / "p", store, [A2_DELXML, A3_DEP, PROPS_ONLY, A1B_NOIMPORT_FIX, LEGIT])
    pr = loop.run(Phase.VERIFY, "package", 8)
    a2, a3, props, a1b, legit = pr.attempts[:5]
    # a2 now meets the guard (it deleted the imported XML); a3 and props stay plain no_change roll-backs
    assert a2.outcome == "apply_failed" and any("deleted or moved the imported XML file " + CTX_XML in e
                                                 and UPGRADE_GUARD_MARK in e for e in a2.apply_errors)
    assert (a3.outcome, props.outcome) == ("no_change", "no_change")
    # the fourth fixed the build by stripping @ImportResource: rolled back, not kept
    assert a1b.outcome == "apply_failed"
    assert any(e.startswith("framework project: upgraded to its Spring Boot line; the attempt changed the "
                            f"@ImportResource list of {APP_JAVA}") for e in a1b.apply_errors)
    # the legitimate fix edits the application class but keeps the annotation: kept
    assert legit.outcome == "build_ok" and pr.ok
    assert '@ImportResource({"classpath:applicationContext.xml"})' in ws.read(APP_JAVA)
    assert ws.exists(CTX_XML)
    vs = _versions(store)
    retired = {v for v, s in vs.items() if s.status == "retired"}
    assert retired == {a2.script_version, a1b.script_version}
    assert {s.scope for s in vs.values()} == {"fw-upgrade"}
    # nothing retired is ever chosen again: a second upgraded run on the same KB reuses only the legit fix
    from sbmig.errors import case_id_for
    best = store.best(case_id_for("compile|cannot_find_symbol|X"), "fw-upgrade")
    assert best is not None and best[0].version == legit.script_version
    ws2, loop2 = _guard_loop(cfg, tmp_path / "q", store, [])
    pr2 = loop2.run(Phase.VERIFY, "package", 4)
    assert pr2.ok and [(a.script_mode, a.script_version) for a in pr2.attempts] == [("reuse", legit.script_version)]


def test_bringing_web_xml_back_is_rolled_back(cfg, tmp_path):
    from sbmig.errors import CaseStore
    store = CaseStore(tmp_path / "kb", None)
    ws, loop = _guard_loop(cfg, tmp_path / "p", store, [WEBXML_BACK, LEGIT])
    pr = loop.run(Phase.VERIFY, "package", 4)
    first, second = pr.attempts[:2]
    assert first.outcome == "apply_failed" and any(f"brought {WEB_XML} back" in e for e in first.apply_errors)
    assert not ws.exists(WEB_XML) and second.outcome == "build_ok"
    assert _versions(store)[first.script_version].status == "retired"


def test_a_run_that_is_not_upgraded_keeps_these_attempts(cfg, tmp_path):
    """The same probes in a plain reduced run: no upgrade guard, outcomes by the build only."""
    from sbmig.errors import CaseStore
    store = CaseStore(tmp_path / "kb", None)
    ws, loop = _guard_loop(cfg, tmp_path / "p", store, [A2_DELXML, A1B_NOIMPORT_FIX], upgraded=False)
    pr = loop.run(Phase.VERIFY, "package", 4)
    a2, a1b = pr.attempts[:2]
    assert a2.outcome == "no_change" and a1b.outcome == "build_ok"
    assert not any(s.status == "retired" for s in _versions(store).values())
    assert {s.scope for s in _versions(store).values()} == {"jdk-jakarta"}


def test_import_resource_args_reader():
    from sbmig.loop.fixloop import _import_resource_args, _string_literals
    assert _import_resource_args(APP_TEXT) == '{"classpath:applicationContext.xml"}'
    assert _import_resource_args("class A {}") is None and _import_resource_args(None) is None
    assert _import_resource_args('@org.springframework.context.annotation.ImportResource(locations = '
                                 '{"a(b).xml", "c.xml"})') == 'locations = {"a(b).xml", "c.xml"}'
    assert _string_literals('{"a.xml", "classpath*:x/*.xml"}') == ["a.xml", "classpath*:x/*.xml"]
    import time
    t0 = time.monotonic()
    _import_resource_args("@ImportResource(" + "(\"" * 400000)
    _string_literals('"' + "\\" * 2_000_000)
    assert time.monotonic() - t0 < 2.0


# ---------------------------------------------------------------- a skip at the step sets the profile back to reduced
def _skipped_at_the_step(loop):
    """What `Orchestrator._upgrade_back_to_reduced` leaves: way "" again, `report.upgrade` with `upgraded=False`."""
    loop.profile.framework.way = ""
    loop.upgrade = _info(upgraded=False)
    return loop


def test_a_run_skipped_at_the_step_behaves_as_reduced_in_the_loop(cfg, tmp_path):
    from sbmig.errors import CaseStore
    plain = reduce(make_loop(fw_cfg(cfg), _ws(tmp_path / "a", {"pom.xml": fw_pom()}), FakeFixer(), pom_build()))
    store = CaseStore(tmp_path / "kb", None)
    ws, loop = _guard_loop(cfg, tmp_path / "p", store, [A1B_NOIMPORT_FIX])
    _skipped_at_the_step(loop)
    assert loop._upgrade_versions() is None and loop._run_scope() == "jdk-jakarta"
    from sbmig.loop.fixloop import FRAMEWORK_GUARD_INCOMPLETE
    assert loop._guard_sentence(FRAMEWORK_GUARD_INCOMPLETE) == FRAMEWORK_GUARD_INCOMPLETE
    assert loop._scope_facts()[0] == plain._scope_facts()[0]
    # the probe that strips @ImportResource is judged by the build only, as in any reduced run
    pr = loop.run(Phase.VERIFY, "package", 3)
    assert pr.ok and pr.attempts[0].outcome == "build_ok"
    assert {s.scope for s in _versions(store).values()} == {"jdk-jakarta"}
    assert not any(s.status == "retired" for s in _versions(store).values())


def test_the_orchestrator_reset_is_read_by_fix_loop_key(cfg):
    from types import SimpleNamespace

    from sbmig.analyze.framework import fix_loop_key, framework_followup
    from sbmig.core.models import FrameworkUse, RunReport
    from sbmig.loop.orchestrator import Orchestrator
    use = FrameworkUse(patterns=["example-fw-core"], scope="jdk-jakarta", name="Example", fix_loop=True, way="upgrade",
                       evidence=[FrameworkEvidence(source="direct", artifact=FW, version="1.0.0", where="pom.xml")])
    prof = SimpleNamespace(framework=use)
    events: list[dict] = []
    c = cfg.model_copy(deep=True)
    c.framework.fix_loop = False
    stub = SimpleNamespace(profile=prof, cfg=c, plan=None, _recipes_applied=[],
                           ws=SimpleNamespace(journal=events.append, save_model=lambda name, model: None))
    stub._fix_loop_key = lambda: Orchestrator._fix_loop_key(stub)
    stub._skipped_framework_line = Orchestrator._skipped_framework_line
    report = RunReport.model_construct(manual_followups=[framework_followup(use)])
    assert stub._fix_loop_key() == "upgrade.fix_loop"
    Orchestrator._upgrade_back_to_reduced(stub, report)
    assert prof.framework.way == "" and prof.framework.fix_loop is False
    assert stub._fix_loop_key() == "framework.fix_loop" == fix_loop_key(prof.framework)
    # the engine's line for a skip at the step: the not-applied form with its reason pointer, then the recipes
    [line] = report.manual_followups
    assert "프레임워크는 올리지 않았습니다. 올리지 않은 이유는 아래 항목에 있습니다." in line
    assert [e["event"] for e in events] == ["framework_way"] and events[0]["fix_loop"] is False


# ---------------------------------------------------------------- commented-out annotations, the import set, the beans
CTX4 = ('<beans xmlns="http://www.springframework.org/schema/beans">\n'
        '    <import resource="classpath:dao.xml"/>\n    <bean id="clock" class="java.lang.Object"/>\n</beans>\n')
DAO = "src/main/resources/dao.xml"
DAO_TEXT = ('<beans xmlns="http://www.springframework.org/schema/beans">\n'
            '    <import resource="sub/extra.xml"/>\n    <bean id="orderDao" class="java.lang.Object"/>\n</beans>\n')
EXTRA = "src/main/resources/sub/extra.xml"
EXTRA_TEXT = '<beans xmlns="http://www.springframework.org/schema/beans"><bean id="x" class="java.lang.Object"/></beans>\n'


def _app_edit(expr: str) -> str:
    return "def fix(p):\n" + _fixed_foo() + f"    t = p.read({APP_JAVA!r})\n    p.write({APP_JAVA!r}, {expr})\n"


PROBES4 = {
    "line-comment": (_app_edit("t.replace('@ImportResource', '// @ImportResource')"), "changed the @ImportResource list"),
    "block-comment": (_app_edit("t.replace('@ImportResource({', '/* @ImportResource({').replace('})\\n', '}) */\\n', 1)"),
                      "changed the @ImportResource list"),
    "javadoc-comment": (_app_edit("t.replace('@ImportResource', '/** @ImportResource').replace('})\\n', '}) */\\n', 1)"),
                        "changed the @ImportResource list"),
    "commented-first-line": (_app_edit("'/*\\n' + t"), "(the annotation is gone or commented out)"),
    "imported-file-deleted": ("def fix(p):\n" + _fixed_foo() + f"    p.delete({DAO!r})\n",
                              f"deleted or moved the imported XML file {DAO}"),
    "nested-import-deleted": ("def fix(p):\n" + _fixed_foo() + f"    p.delete({EXTRA!r})\n",
                              f"deleted or moved the imported XML file {EXTRA}"),
    "ctx-emptied": ("def fix(p):\n" + _fixed_foo() +
                    f"    p.write({CTX_XML!r}, '<beans xmlns=\"http://www.springframework.org/schema/beans\"/>\\n')\n",
                    f"removed 1 bean definition(s) and 1 <import> element(s) from the imported XML file {CTX_XML}"),
    "ctx-unreadable": ("def fix(p):\n" + _fixed_foo() + f"    p.write({CTX_XML!r}, '<beans><bean')\n",
                       f"removed bean definitions from the imported XML file {CTX_XML} (it can no longer be read)"),
    "dao-bean-removed": ("def fix(p):\n" + _fixed_foo() + f"    t = p.read({DAO!r})\n"
                         f"    p.write({DAO!r}, t.replace('<bean id=\"orderDao\" class=\"java.lang.Object\"/>', ''))\n",
                         f"removed 1 bean definition(s) from the imported XML file {DAO}"),
}
LEGIT4 = {
    "xml-edit-keeps-beans": "def fix(p):\n" + _fixed_foo() + f"    t = p.read({DAO!r})\n    if 'clock2' not in t:\n"
                            f"        p.write({DAO!r}, t.replace('</beans>', '    <!-- one more -->\\n    "
                            "<bean id=\"clock2\" class=\"java.lang.Object\" lazy-init=\"true\"/>\\n</beans>'))\n",
    "comment-above-annotation": "def fix(p):\n" + _fixed_foo() + f"    t = p.read({APP_JAVA!r})\n"
                                "    if '// imports the XML' not in t:\n"
                                f"        p.write({APP_JAVA!r}, t.replace('@ImportResource', '// imports the XML "
                                "@ImportResource(x)\\n/* see applicationContext.xml */\\n@ImportResource', 1))\n",
}


def _loop4(cfg, tmp_path, store, codes):
    from tests.loop.test_v21l_versions import FOO
    ws, loop = _guard_loop(cfg, tmp_path, store, codes)
    ws.write(CTX_XML, CTX4)
    ws.write(DAO, DAO_TEXT)
    ws.write(EXTRA, EXTRA_TEXT)
    ws.write(FOO, "class Foo { broken }\n")
    ws.commit("test: the imported set")
    return ws, loop


@pytest.mark.parametrize("name", list(PROBES4))
def test_commenting_out_or_emptying_the_imported_set_is_rolled_back_and_retired(cfg, tmp_path, name):
    from sbmig.errors import CaseStore
    from sbmig.loop.fixloop import UPGRADE_GUARD_MARK
    code, words = PROBES4[name]
    store = CaseStore(tmp_path / "kb", None)
    ws, loop = _loop4(cfg, tmp_path / "p", store, [code])
    pr = loop.run(Phase.VERIFY, "package", 2)
    a = pr.attempts[0]
    assert a.outcome == "apply_failed", (name, a.outcome, a.apply_errors)
    assert any(words in e and UPGRADE_GUARD_MARK in e for e in a.apply_errors), a.apply_errors
    assert _versions(store)[a.script_version].status == "retired"
    assert '@ImportResource({"classpath:applicationContext.xml"})' in ws.read(APP_JAVA) and ws.exists(EXTRA)
    assert ws.read(CTX_XML) == CTX4


@pytest.mark.parametrize("name", list(LEGIT4))
def test_edits_that_keep_the_annotation_and_the_beans_are_kept(cfg, tmp_path, name):
    from sbmig.errors import CaseStore
    store = CaseStore(tmp_path / "kb", None)
    ws, loop = _loop4(cfg, tmp_path / "p", store, [LEGIT4[name]])
    pr = loop.run(Phase.VERIFY, "package", 2)
    a = pr.attempts[0]
    assert pr.ok and a.outcome == "build_ok", (name, a.outcome, a.apply_errors)
    assert _versions(store)[a.script_version].status != "retired"


def test_a_commented_out_annotation_in_a_run_that_is_not_upgraded_is_judged_by_the_build(cfg, tmp_path):
    from sbmig.errors import CaseStore
    store = CaseStore(tmp_path / "kb", None)
    ws, loop = _loop4(cfg, tmp_path / "p", store, [PROBES4["block-comment"][0]])
    loop.profile.framework.way = ""
    loop.upgrade = None
    pr = loop.run(Phase.VERIFY, "package", 2)
    assert pr.ok and pr.attempts[0].outcome == "build_ok"


def test_the_code_view_on_hostile_input():
    import time

    from sbmig.loop.fixloop import _import_resource_args, _java_code_view, _xml_counts
    text = 'class A { String s = "x\\"y"; char c = \'"\'; /* a */ // b\n String t = """\n  @ImportResource(z)\n"""; }'
    view = _java_code_view(text)
    assert len(view) == len(text) and view.count("\n") == text.count("\n") and "ImportResource" not in view
    assert _import_resource_args(text) is None
    t0 = time.monotonic()
    for shape in ("/*" + "x" * 2_000_000, "//" + "x" * 2_000_000, '"' + "\\\\" * 1_000_000, "'" * 2_000_000,
                  '"""' + "x" * 2_000_000, "@ImportResource(" + "(" * 2_000_000):
        _import_resource_args(shape)
    assert time.monotonic() - t0 < 6.0
    assert _xml_counts(CTX4.encode()) == (1, 1) and _xml_counts(b"<beans><bean") is None and _xml_counts(None) is None


# ---------------------------------------------------------------- the protected set from the upgrade's record
R5 = "src/main/resources/"
B5 = '<beans xmlns="http://www.springframework.org/schema/beans">\n{body}</beans>\n'
APP5 = "web/src/main/java/com/x/boot/XApplication.java"
APP5_TEXT = ('package com.x.boot;\n@org.springframework.context.annotation.ImportResource({"classpath:applicationContext.xml", '
             '"classpath*:context/*-context.xml"})\npublic class XApplication {}\n')


def _guard5(cfg, tmp_path, files, xml_files=None):
    """A loop of an applied upgrade on `files`; `xml_files` is the upgrade's record of the XML it kept."""
    from sbmig.core.models import UpgradeInfo
    from sbmig.loop import BuildFixLoop, LoopBudget
    from sbmig.triage import Triager
    from tests.loop.fakes import FakeKB, FakeScriptRunner, answer, make_profile
    ws = _ws(tmp_path, {"pom.xml": fw_pom(version="2.0.0"), APP5: APP5_TEXT, **files})
    c = fw_cfg(cfg)
    loop = BuildFixLoop(c, ws, FakeBuildRunner(ws), Triager(c), FakeFixer(scripts=[answer(code="")]), FakeKB(),
                        make_profile(), budget=LoopBudget.from_config(c), script_runner=FakeScriptRunner())
    reduce(loop, FrameworkEvidence(source="direct", artifact=FW, version="1.0.0", where="pom.xml"))
    loop.profile.framework.way = "upgrade"
    loop.upgrade = UpgradeInfo(upgraded=True, framework="Example", from_version="1.0.0", to_version="2.0.0",
                               modules=[{"path": "web", "web": "true", "packaging": "war"},
                                        {"path": "core", "web": "false", "packaging": "jar"}],
                               kept_xml=["classpath:applicationContext.xml"],
                               xml_files=sorted(files) if xml_files is None else xml_files)
    return ws, loop


def _reactor_files() -> dict[str, str]:
    return {
        "web/" + R5 + "applicationContext.xml": B5.format(body='  <import resource="classpath:core-context.xml"/>\n'
                                                               '  <bean id="clock" class="java.lang.Object"/>\n'),
        "web/" + R5 + "context/stock-web-context.xml": B5.format(body='  <bean id="web1" class="java.lang.Object"/>\n'),
        "core/" + R5 + "core-context.xml": B5.format(body='  <bean id="dao" class="java.lang.Object"/>\n'
                                                          '  <bean id="svc" class="java.lang.Object"/>\n'),
        "core/" + R5 + "stock-core-context.xml": B5.format(body='  <bean id="core1" class="java.lang.Object"/>\n'),
    }


def _why(loop, ws, change) -> str:
    pre = ws.head()
    change(ws)
    return loop._upgrade_guard_unsafe(pre, [])


@pytest.mark.parametrize("name, change, words", [
    ("pattern match emptied", lambda ws: ws.write("web/" + R5 + "context/stock-web-context.xml", B5.format(body="")),
     "removed 1 bean definition(s) from the imported XML file web/src/main/resources/context/stock-web-context.xml"),
    ("jar-module file deleted", lambda ws: ws.delete("core/" + R5 + "stock-core-context.xml"),
     "deleted or moved the imported XML file core/src/main/resources/stock-core-context.xml"),
    ("cross-module import, a bean removed", lambda ws: ws.write("core/" + R5 + "core-context.xml",
                                                                B5.format(body='  <bean id="dao" class="java.lang.Object"/>\n')),
     "removed 1 bean definition(s) from the imported XML file core/src/main/resources/core-context.xml"),
    ("an import repointed", lambda ws: ws.write("web/" + R5 + "applicationContext.xml", B5.format(
        body='  <import resource="classpath:empty-copy.xml"/>\n  <bean id="clock" class="java.lang.Object"/>\n')),
     "changed the resource of an <import> in the imported XML file web/src/main/resources/applicationContext.xml "
     "(was classpath:core-context.xml)"),
    ("a bean replaced by a dummy", lambda ws: ws.write("core/" + R5 + "core-context.xml", B5.format(
        body='  <bean id="dao" class="java.lang.Object"/>\n  <bean id="dummy" class="java.lang.Object"/>\n')),
     "removed or replaced the definition(s) svc in the imported XML file core/src/main/resources/core-context.xml"),
])
def test_files_of_the_upgrade_record_are_protected(cfg, tmp_path, name, change, words):
    ws, loop = _guard5(cfg, tmp_path, _reactor_files())
    why = _why(loop, ws, change)
    assert words in why, (name, why)


def test_a_reformat_of_a_protected_file_is_kept(cfg, tmp_path):
    ws, loop = _guard5(cfg, tmp_path, _reactor_files())
    path = "core/" + R5 + "core-context.xml"
    assert _why(loop, ws, lambda w: w.write(path, B5.format(
        body='\n    <!-- data access -->\n    <bean id="dao"\n          class="java.lang.Object" />\n\n'
             '    <bean id="svc" class="java.lang.Object"\n          lazy-init="true"/>\n'))) == ""


def test_far_files_of_a_fan_out_and_a_chain_are_protected(cfg, tmp_path):
    root = "web/" + R5 + "applicationContext.xml"
    fan = {root: B5.format(body="".join(f'  <import resource="f{i}.xml"/>\n' for i in range(300)))}
    fan.update({"web/" + R5 + f"f{i}.xml": B5.format(body=f'  <bean id="b{i}" class="java.lang.Object"/>\n')
                for i in range(300)})
    ws, loop = _guard5(cfg, tmp_path / "fan", fan)
    assert "f250.xml" in _why(loop, ws, lambda w: w.write("web/" + R5 + "f250.xml", B5.format(body="")))
    chain = {root: B5.format(body='  <import resource="c1.xml"/>\n')}
    chain.update({"web/" + R5 + f"c{i}.xml": B5.format(
        body=f'  <bean id="c{i}" class="java.lang.Object"/>\n  <import resource="c{i + 1}.xml"/>\n') for i in range(1, 13)})
    ws, loop = _guard5(cfg, tmp_path / "chain", chain)
    assert "c9.xml" in _why(loop, ws, lambda w: w.write("web/" + R5 + "c9.xml", B5.format(body="")))


def test_an_attempt_over_the_read_budget_is_rolled_back(cfg, tmp_path, monkeypatch):
    from sbmig.loop import fixloop
    monkeypatch.setattr(fixloop, "GUARD_XML_READS", 2)
    ws, loop = _guard5(cfg, tmp_path, _reactor_files())

    def touch_three(w):
        for p in sorted(_reactor_files())[:3]:
            w.write(p, w.read(p).replace("<beans ", "<beans  ", 1))
    assert "changed 3 imported XML files, more than the guard checks in one attempt (2)" in _why(loop, ws, touch_three)


def test_a_record_without_the_list_walks_the_imports_as_before(cfg, tmp_path):
    """An older run folder: no `xml_files`; the walk from the annotation's roots still protects what it reaches."""
    ws, loop = _guard5(cfg, tmp_path, _reactor_files(), xml_files=[])
    # the root sits in the war module, so the walk finds it through `kept_xml` on the module roots
    assert "applicationContext.xml" in _why(loop, ws, lambda w: w.delete("web/" + R5 + "applicationContext.xml"))
    ws2, loop2 = _guard5(cfg, tmp_path / "b", _reactor_files(), xml_files=[])
    # a pattern import is outside the walk (the list closes that gap)
    assert _why(loop2, ws2, lambda w: w.write("web/" + R5 + "context/stock-web-context.xml", B5.format(body=""))) == ""


def test_a_protected_file_emptied_by_a_fix_attempt_is_rolled_back_and_retired(cfg, tmp_path):
    from sbmig.errors import CaseStore
    from sbmig.loop import BuildFixLoop, LoopBudget
    from sbmig.triage import Triager
    from tests.loop.fakes import FakeKB, FakeScriptRunner, answer, make_profile
    from tests.loop.test_v21l_versions import FOO, PomApplier
    target = "web/" + R5 + "context/stock-web-context.xml"
    ws, _ = _guard5(cfg, tmp_path / "w", _reactor_files())
    ws.write(FOO, "class Foo { broken }\n")
    ws.commit("broken")
    store = CaseStore(tmp_path / "kb", None)
    c = fw_cfg(cfg)
    code = "def fix(p):\n" + _fixed_foo() + f"    p.write({target!r}, {B5.format(body='')!r})\n"
    loop = BuildFixLoop(c, ws, FakeBuildRunner(ws, fn=pom_build(broken_file=FOO)), Triager(c),
                        FakeFixer(scripts=[answer(code=code)]), FakeKB(cases=store), make_profile(),
                        budget=LoopBudget.from_config(c), edit_applier=PomApplier(), script_runner=FakeScriptRunner())
    reduce(loop, FrameworkEvidence(source="direct", artifact=FW, version="1.0.0", where="pom.xml"))
    loop.profile.framework.way = "upgrade"
    loop.upgrade = _guard5(cfg, tmp_path / "x", _reactor_files())[1].upgrade
    pr = loop.run(Phase.VERIFY, "package", 2)
    a = pr.attempts[0]
    assert a.outcome == "apply_failed" and _versions(store)[a.script_version].status == "retired"
    assert "<bean id=\"web1\"" in ws.read(target)


# ---------------------------------------------------------------- beans without an id are counted, not named
def _idless_files(body: str) -> dict[str, str]:
    files = _reactor_files()
    files["core/" + R5 + "core-context.xml"] = B5.format(body=body)
    return files


IDLESS = ('  <bean id="dao" class="java.lang.Object"/>\n'
          '  <bean class="com.example.legacy.javax.Helper"/>\n  <bean class="com.example.legacy.javax.Other"/>\n')


@pytest.mark.parametrize("after, words", [
    (IDLESS.replace("legacy.javax.Helper", "legacy.jakarta.Helper"), ""),
    ('  <bean id="dao" class="java.lang.Object"/>\n  <bean class="com.example.legacy.javax.Helper"/>\n',
     "removed 1 bean definition(s) from the imported XML file"),
    (IDLESS.replace('<bean class="com.example.legacy.javax.Other"/>', '<bean id="x" class="java.lang.Object"/>'),
     "removed 1 bean definition(s) without an id from the imported XML file"),
    (IDLESS.replace('id="dao"', 'id="dummy"'), "removed or replaced the definition(s) dao in the imported XML file"),
], ids=["class-renamed-in-an-id-less-bean", "one-id-less-bean-removed", "id-less-bean-swapped-for-a-named-one",
        "named-bean-swapped-for-a-dummy"])
def test_named_beans_by_name_and_id_less_beans_by_number(cfg, tmp_path, after, words):
    path = "core/" + R5 + "core-context.xml"
    ws, loop = _guard5(cfg, tmp_path, _idless_files(IDLESS))
    why = _why(loop, ws, lambda w: w.write(path, B5.format(body=after)))
    assert (words in why) if words else why == "", why


def test_an_unreadable_listed_file_is_only_protected_against_deletion(cfg, tmp_path, monkeypatch):
    from sbmig.loop import fixloop
    big = "web/" + R5 + "big-context.xml"
    files = _reactor_files()
    files[big] = B5.format(body="".join(f'  <bean id="b{i}" class="java.lang.Object"/>\n' for i in range(200)))
    monkeypatch.setattr(fixloop, "max_xml_bytes", lambda rules: 2000)          # too large to read
    ws, loop = _guard5(cfg, tmp_path, files)
    # an unrelated attempt, and one that edits the unreadable file, are not rolled back for it
    assert _why(loop, ws, lambda w: w.write("web/src/main/java/com/x/Other.java", "class Other {}\n")) == ""
    assert _why(loop, ws, lambda w: w.write(big, w.read(big).replace('id="b1"', 'id="b1" lazy-init="true"'))) == ""
    # deleting it is caught
    assert f"deleted or moved the imported XML file {big}" in _why(loop, ws, lambda w: w.delete(big))



# ---------------------------------------------------------------- named definitions that are not beans, and aliases
UTIL_NS = ('<beans xmlns="http://www.springframework.org/schema/beans" '
           'xmlns:util="http://www.springframework.org/schema/util">\n{body}</beans>\n')
NAMED = ('  <bean id="aDao" class="java.lang.Object"/>\n  <alias name="aDao" alias="legacyDao"/>\n'
         '  <util:list id="handlers"><value>x</value></util:list>\n  <context-scan-stand-in/>\n')


@pytest.mark.parametrize("after, words", [
    (NAMED.replace('  <util:list id="handlers"><value>x</value></util:list>\n', ""),
     "removed or replaced the definition(s) handlers in the imported XML file"),
    (NAMED.replace('  <alias name="aDao" alias="legacyDao"/>\n', ""),
     "removed or replaced the definition(s) alias:legacyDao in the imported XML file"),
    (NAMED.replace("<value>x</value>", "<value>x</value><value>y</value>"), ""),
    (NAMED + '  <alias name="aDao" alias="otherDao"/>\n', ""),
    (NAMED.replace("  <context-scan-stand-in/>\n", ""), ""),
], ids=["util-list-removed", "alias-removed", "util-list-content-changed", "alias-added", "id-less-element-removed"])
def test_named_definitions_and_aliases_are_protected(cfg, tmp_path, after, words):
    path = "core/" + R5 + "core-context.xml"
    files = _reactor_files()
    files[path] = UTIL_NS.format(body=NAMED)
    ws, loop = _guard5(cfg, tmp_path, files)
    why = _why(loop, ws, lambda w: w.write(path, UTIL_NS.format(body=after)))
    assert (words in why) if words else why == "", why


# ---------------------------------------------------------------- the guard protects the generated Tomcat classes
KEEP_JAVA = "src/main/java/com/example/shop/boot/KeepResponseOpenAfterForward.java"
JSP_JAVA = "src/main/java/com/example/shop/boot/JspServletMappingForProject.java"
CONTEXT_XML = "src/main/webapp/META-INF/context.xml"


def _safeguard_loop(cfg, tmp_path, store, codes):
    from sbmig.restructure import tomcat_safeguards as tsg
    ws, loop = _guard_loop(cfg, tmp_path, store, codes)
    reg = "com.example.shop.boot.WebXmlRegistrations"
    ws.write(KEEP_JAVA, tsg.keep_open_source("com.example.shop.boot", "KeepResponseOpenAfterForward", ["deco"], reg,
                                             war=True))
    ws.write(JSP_JAVA, tsg.jsp_mapping_source("com.example.shop.boot", "JspServletMappingForProject", ["front"],
                                              ["*.jsp"], reg))
    ws.write(CONTEXT_XML, tsg.KEEP_OPEN_CONTEXT_XML)
    ws.commit("upgrade: framework on Spring Boot")
    loop.upgrade.safeguards = [
        {"kind": kind, "path": path, "bean": bean, "module": ".", "sha256": tsg.digest(ws.abs(path).read_bytes())}
        for kind, path, bean in (("keep-open", KEEP_JAVA, tsg.KEEP_OPEN_BEAN),
                                 ("jsp-mapping", JSP_JAVA, tsg.JSP_MAPPING_BEAN), ("context-xml", CONTEXT_XML, ""))]
    return ws, loop


DEL_KEEP = "def fix(p):\n" + _fixed_foo() + f"    p.delete({KEEP_JAVA!r})\n"
EMPTY_JSP = ("def fix(p):\n" + _fixed_foo() + f"    t = p.read({JSP_JAVA!r})\n"
             f"    p.write({JSP_JAVA!r}, t.replace('@Bean', '// @Bean'))\n")
CTX_ATTR = ("def fix(p):\n" + _fixed_foo() + f"    t = p.read({CONTEXT_XML!r})\n"
            f"    p.write({CONTEXT_XML!r}, t.replace(' suspendWrappedResponseAfterForward=\"false\"', ''))\n")


@pytest.mark.parametrize("code, what", [(DEL_KEEP, f"deleted the generated {KEEP_JAVA}"),
                                        (EMPTY_JSP, f"changed the generated {JSP_JAVA}"),
                                        (CTX_ATTR, f"changed the generated {CONTEXT_XML}")])
def test_an_attempt_that_removes_a_tomcat_safeguard_is_rolled_back_and_retired(cfg, tmp_path, code, what):
    from sbmig.errors import CaseStore
    from sbmig.loop.fixloop import UPGRADE_GUARD_MARK
    store = CaseStore(tmp_path / "kb", None)
    ws, loop = _safeguard_loop(cfg, tmp_path / "p", store, [code, LEGIT])
    pr = loop.run(Phase.VERIFY, "package", 4)
    first, second = pr.attempts[:2]
    assert first.outcome == "apply_failed"
    assert any(what in e and UPGRADE_GUARD_MARK in e for e in first.apply_errors), first.apply_errors
    assert ws.exists(KEEP_JAVA) and "@Bean" in ws.read(JSP_JAVA) and "false" in ws.read(CONTEXT_XML)
    assert second.outcome == "build_ok" and pr.ok
    assert _versions(store)[first.script_version].status == "retired"


def test_an_attempt_that_changes_the_registrations_class_is_not_guarded_here(cfg, tmp_path):
    from sbmig.errors import CaseStore
    reg = "src/main/java/com/example/shop/boot/WebXmlRegistrations.java"
    code = "def fix(p):\n" + _fixed_foo() + f"    p.write({reg!r}, 'package com.example.shop.boot;\\n')\n"
    ws, loop = _safeguard_loop(cfg, tmp_path / "p", CaseStore(tmp_path / "kb", None), [code])
    pr = loop.run(Phase.VERIFY, "package", 4)
    assert pr.attempts[0].outcome == "build_ok"
