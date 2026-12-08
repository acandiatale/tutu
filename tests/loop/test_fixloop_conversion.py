"""v2.1z-do: what the fix loop is told about a converted run that carried the project's own code, and its guard.

A converted run is an ordinary full-scope run on a generated Spring Boot project. When the conversion carried the
source project's own classes / bean definition files (`ConversionInfo` with carry data), the prompt's "Scope of this
run" names the framework, the carried classes and files and the classes left because they use the framework, and an
attempt that declares a framework artifact, deletes a carried class or a carried bean definition file is rolled back
with a reason the next request shows. Every test drives the real loop (`BuildFixLoop.run`) with the fakes of
`tests/loop`; the prompt tests use the real `LLMFixer` with a recording fake client. A run that is not converted, or
converted without carry data, and a reduced framework run get the request text of a run without `conversion`."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from sbmig.core.models import ConversionInfo, FrameworkEvidence, FrameworkUse, Phase
from sbmig.core.workspace import Workspace
from sbmig.fix.client import FakeLLMClient
from sbmig.fix.context import SCOPE_FACTS_TITLE
from sbmig.fix.fixer import LLMFixer
from sbmig.loop import BuildFixLoop, LoopBudget
from sbmig.loop.fixloop import CONVERSION_GUARD_PREFIX, SCOPE_FACTS_MAX_CHARS
from sbmig.script.edits import apply_edits
from sbmig.triage import Triager

from .fakes import (
    FakeBuildRunner,
    FakeFixer,
    FakeKB,
    answer,
    bad_build,
    journal_events,
    make_profile,
    ok_build,
)

FW = "com.example.fw:example-fw-core"
MOD = "demo-boot"
JAVA = f"{MOD}/src/main/java"
RES = f"{MOD}/src/main/resources"
BROKEN = f"{JAVA}/com/example/shop/app/Broken.java"
CARRIED = f"{JAVA}/com/example/shop/util/Masker.java"
GENERATED = f"{JAVA}/com/example/shop/app/HomeController.java"
ROOT_XML = f"{RES}/applicationContext.xml"
SHOP_XML = f"{RES}/spring/context-shop.xml"
NS = ('xmlns="http://maven.apache.org/POM/4.0.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
      'xsi:schemaLocation="http://maven.apache.org/POM/4.0.0 http://maven.apache.org/xsd/maven-4.0.0.xsd"')
BEANS = '<beans xmlns="http://www.springframework.org/schema/beans">\n{body}</beans>\n'


def module_pom(deps: str = "") -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<project {NS}>\n  <modelVersion>4.0.0</modelVersion>\n'
            "  <groupId>com.example.shop</groupId>\n  <artifactId>demo-boot</artifactId>\n  <version>1.0.0</version>\n"
            f"  <dependencies>\n    <dependency>\n      <groupId>org.apache.commons</groupId>\n"
            f"      <artifactId>commons-lang3</artifactId>\n      <version>3.17.0</version>\n    </dependency>\n{deps}"
            "  </dependencies>\n</project>\n")


def dep(key: str, version: str = "1.2.0") -> str:
    g, a = key.split(":")
    return (f"    <dependency>\n      <groupId>{g}</groupId>\n      <artifactId>{a}</artifactId>\n"
            f"      <version>{version}</version>\n    </dependency>\n")


def files(pom: str | None = None) -> dict[str, str]:
    return {
        "pom.xml": (f'<?xml version="1.0" encoding="UTF-8"?>\n<project {NS}>\n  <modelVersion>4.0.0</modelVersion>\n'
                    "  <groupId>com.example.shop</groupId>\n  <artifactId>demo</artifactId>\n  <version>1.0.0</version>\n"
                    f"  <packaging>pom</packaging>\n  <modules>\n    <module>{MOD}</module>\n  </modules>\n</project>\n"),
        f"{MOD}/pom.xml": pom or module_pom(),
        BROKEN: "package com.example.shop.app;\n\nclass Broken { broken }\n",
        CARRIED: "package com.example.shop.util;\n\npublic class Masker {\n    public String mask(String s) { return s; }\n}\n",
        GENERATED: "package com.example.shop.app;\n\npublic class HomeController {}\n",
        ROOT_XML: BEANS.format(body='  <import resource="spring/context-shop.xml"/>\n'),
        SHOP_XML: BEANS.format(body='  <bean id="masker" class="com.example.shop.util.Masker"/>\n'),
    }


def make_ws(tmp_path: Path, tree: dict[str, str]) -> Workspace:
    src = tmp_path / "src" / "demo"
    for rel, text in tree.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    w = Workspace.from_input(src, tmp_path / "out", run_id="t-conv")
    w.git_init()
    return w


def build(ws, call):
    from sbmig.core.models import BuildError, ErrorKind
    if "broken" in ws.read(BROKEN):
        return bad_build(BuildError(kind=ErrorKind.COMPILE, message="cannot find symbol", file=BROKEN, line=3,
                                    module=MOD, signature=f"compile|x|{BROKEN}",
                                    signature_generic="compile|cannot_find_symbol|X"))
    return ok_build()


def left_rows(n: int) -> tuple[list[dict[str, str]], dict[str, int]]:
    rows = [{"kind": "class", "name": f"com.example.shop.legacy.Legacy{i}", "why": "uses-framework" if i % 2 else
             "refers-to-left", "cls": "", "file": "", "ref": ""} for i in range(min(n, 190))]
    rows.append({"kind": "library", "name": FW, "why": "framework", "cls": "", "file": "", "ref": ""})
    rows.append({"kind": "bean", "name": "okResult", "why": "framework-class", "cls": "", "file": "", "ref": ""})
    counts = {"class:uses-framework": n // 2, "class:refers-to-left": n - n // 2, "library:framework": 1,
              "bean:framework-class": 1}
    return rows, counts


def conversion(n_left: int = 3, *, carry: bool = True) -> ConversionInfo:
    if not carry:
        return ConversionInfo(converted=True, framework="Example", package="com.example.shop.app", modules=[MOD])
    rows, counts = left_rows(n_left)
    return ConversionInfo(converted=True, framework="Example", package="com.example.shop.app", modules=[MOD],
                          carried={"classes": 1, "libraries": 1, "context_files": 2, "beans": 1, "properties": 0},
                          context_imports=["classpath:applicationContext.xml"], own_module=MOD, own_left=rows,
                          own_left_total=len(rows), own_left_counts=counts)


def make_loop(cfg, ws, fixer, cv=None, *, reduced=False) -> BuildFixLoop:
    profile = make_profile()
    if reduced:
        profile.framework = FrameworkUse(patterns=[FW], evidence=[FrameworkEvidence(
            source="direct", artifact=FW, version="1.2.0", where=f"{MOD}/pom.xml")], scope="jdk-jakarta", reason="t")
    loop = BuildFixLoop(cfg, ws, FakeBuildRunner(ws, fn=build), Triager(cfg), fixer, FakeKB(), profile,
                        budget=LoopBudget.from_config(cfg), edit_applier=apply_edits)
    loop.conversion = cv
    return loop


def fw_cfg(cfg, patterns=(FW,)):
    c = cfg.model_copy(deep=True)
    c.framework.artifacts = list(patterns)
    return c


FIX = {"op": "replace", "path": BROKEN, "old": "{ broken }", "new": "{ }", "desc": "fix"}


def run(cfg, tmp_path, first: list[dict], cv=None, *, tree=None, reduced=False):
    """Two asks: the first answer carries `first` + the fix, the second only the fix."""
    ws = make_ws(tmp_path, tree or files())
    fixer = FakeFixer(scripts=[answer(edits=[*first, FIX]), answer(edits=[FIX])])
    loop = make_loop(cfg, ws, fixer, conversion() if cv is None else cv, reduced=reduced)
    pr = loop.run(Phase.VERIFY, "package", 4)
    return ws, fixer, pr


def rejected(pr) -> list[str]:
    return [e for a in pr.attempts for e in a.apply_errors if e.startswith(CONVERSION_GUARD_PREFIX)]


# ------------------------------------------------------------------------------------------------ the guard
def test_declaring_the_framework_artifact_is_rolled_back(cfg, tmp_path):
    add = {"op": "replace", "path": f"{MOD}/pom.xml", "old": "  </dependencies>", "new": dep(FW) + "  </dependencies>",
           "desc": "d"}
    ws, fixer, pr = run(fw_cfg(cfg), tmp_path, [add])
    first, second = pr.attempts
    assert first.outcome == "apply_failed" and not first.applied
    [why] = rejected(pr)
    assert f"declared the framework artifact {FW} in {MOD}/pom.xml" in why and "nothing of it was kept" in why
    assert "example-fw-core" not in ws.read(f"{MOD}/pom.xml")
    prev = fixer.contexts[1].previous_attempts
    assert any(any(e.startswith(CONVERSION_GUARD_PREFIX) for e in a.apply_errors) for a in prev)
    assert second.applied and second.outcome == "build_ok" and pr.ok
    assert any(e["event"] == "conversion_guard" for e in journal_events(ws))
    assert not any(e["event"] == "framework_guard" for e in journal_events(ws))


def test_the_record_alone_names_the_framework_artifact(cfg, tmp_path):
    """No `framework.artifacts` configured: the `library` row with `why = framework` is enough."""
    c = fw_cfg(cfg, patterns=())
    add = {"op": "pom", "path": f"{MOD}/pom.xml", "desc": "d",
           "pom": {"add_managed_dependency": {"group_id": "com.example.fw", "artifact_id": "example-fw-core",
                                              "version": "1.2.0"}}}
    _ws, _f, pr = run(c, tmp_path, [add])
    assert any(f"declared the framework artifact {FW}" in e for e in rejected(pr))


def test_an_unrelated_artifact_containing_the_pattern_text_is_kept(cfg, tmp_path):
    other = "com.acme:my-example-fw-core-tools"
    add = {"op": "replace", "path": f"{MOD}/pom.xml", "old": "  </dependencies>",
           "new": dep(other, "2.0") + "  </dependencies>", "desc": "d"}
    ws, _f, pr = run(fw_cfg(cfg, patterns=(FW, "example-fw-core")), tmp_path, [add])
    assert not rejected(pr) and pr.attempts[0].applied and pr.ok
    assert "my-example-fw-core-tools" in ws.read(f"{MOD}/pom.xml")


def test_editing_a_pom_that_already_held_the_framework_artifact_is_kept(cfg, tmp_path):
    tree = files(module_pom(dep(FW)))
    edit = {"op": "replace", "path": f"{MOD}/pom.xml", "old": "<version>3.17.0</version>",
            "new": "<version>3.18.0</version>", "desc": "d"}
    ws, _f, pr = run(fw_cfg(cfg), tmp_path, [edit], tree=tree)
    assert not rejected(pr) and pr.attempts[0].applied and "3.18.0" in ws.read(f"{MOD}/pom.xml")


def test_deleting_a_carried_class_is_rolled_back(cfg, tmp_path):
    ws, fixer, pr = run(cfg, tmp_path, [{"op": "delete", "path": CARRIED, "desc": "d"}])
    [why] = rejected(pr)
    assert f"deleted the carried class com.example.shop.util.Masker ({CARRIED})" in why
    assert ws.exists(CARRIED) and pr.attempts[1].applied and pr.ok
    assert any(any(e.startswith(CONVERSION_GUARD_PREFIX) for e in a.apply_errors)
               for a in fixer.contexts[1].previous_attempts)


def test_moving_a_carried_class_with_the_same_type_is_kept(cfg, tmp_path):
    to = "demo-boot/src/main/java/com/example/shop/util/moved/Masker.java"
    move = {"op": "move", "path": CARRIED, "to": to, "desc": "d"}
    ws, _f, pr = run(cfg, tmp_path, [move])
    assert not rejected(pr) and pr.attempts[0].applied and pr.ok
    assert ws.exists(to) and not ws.exists(CARRIED)


def test_moving_it_into_another_package_is_a_deletion(cfg, tmp_path):
    to = "demo-boot/src/main/java/com/example/shop/other/Masker.java"
    edits = [{"op": "delete", "path": CARRIED, "desc": "d"},
             {"op": "create", "path": to, "desc": "d",
              "content": "package com.example.shop.other;\n\npublic class Masker {}\n"}]
    _ws, _f, pr = run(cfg, tmp_path, edits)
    assert any("deleted the carried class com.example.shop.util.Masker" in e for e in rejected(pr))


def test_deleting_a_generated_class_is_not_judged(cfg, tmp_path):
    ws, _f, pr = run(cfg, tmp_path, [{"op": "delete", "path": GENERATED, "desc": "d"}])
    assert not rejected(pr) and pr.attempts[0].applied and not ws.exists(GENERATED)


def test_deleting_a_carried_bean_definition_file_is_rolled_back(cfg, tmp_path):
    ws, _f, pr = run(cfg, tmp_path, [{"op": "delete", "path": SHOP_XML, "desc": "d"}])
    [why] = rejected(pr)
    assert f"deleted or moved the carried bean definition file {SHOP_XML}" in why
    assert ws.exists(SHOP_XML) and pr.ok


def test_an_emptied_class_is_not_detected(cfg, tmp_path):
    """A net for mistakes, not a wall: emptying a carried class passes the guard (the facts tell the LLM not to)."""
    empty = {"op": "write", "path": CARRIED, "content": "package com.example.shop.util;\n\npublic class Masker {}\n",
             "desc": "d"}
    _ws, _f, pr = run(cfg, tmp_path, [empty])
    assert not rejected(pr) and pr.attempts[0].applied


@pytest.mark.parametrize("cv", [None, "no-carry"])
def test_the_guard_is_off_without_carry_data(cfg, tmp_path, cv):
    value = ConversionInfo() if cv is None else conversion(carry=False)
    loop_cv = None if cv is None else value
    ws = make_ws(tmp_path, files())
    fixer = FakeFixer(scripts=[answer(edits=[{"op": "delete", "path": CARRIED, "desc": "d"}, FIX])])
    loop = make_loop(fw_cfg(cfg), ws, fixer, loop_cv)
    pr = loop.run(Phase.VERIFY, "package", 3)
    assert pr.ok and pr.attempts[0].applied and not ws.exists(CARRIED)
    assert loop._scope_facts() == []


def test_the_guard_does_not_judge_a_reduced_run(cfg, tmp_path):
    """A reduced framework run keeps its own guard; the conversion record (never set there) changes nothing."""
    _ws, _f, pr = run(fw_cfg(cfg), tmp_path, [{"op": "delete", "path": CARRIED, "desc": "d"}], reduced=True)
    assert not rejected(pr) and pr.attempts[0].applied


# ------------------------------------------------------------------------------------------------ the prompt
def edits_answer(edits: list[dict]) -> str:
    return ("<analysis>a</analysis>\n<solution>s</solution>\n<no_script>project specific</no_script>\n"
            f"<edits>{json.dumps(edits)}</edits>\n")


def llm_run(cfg, tmp_path, answers: list[str], cv=None, *, reduced=False, tree=None):
    c = cfg.model_copy(deep=True)
    c.llm.record_dir = str(tmp_path / "rec")
    c.kb.dir = str(tmp_path / "kb")
    ws = make_ws(tmp_path, tree or files())
    client = FakeLLMClient(answers)
    loop = make_loop(c, ws, LLMFixer(c, client), cv, reduced=reduced)
    pr = loop.run(Phase.VERIFY, "package", 4)
    return ws, client, pr, loop


def user_texts(client) -> list[str]:
    return [m.content for call in client.calls for m in call["messages"] if m.role == "user"]


def request_text(client) -> str:
    return "\n".join(m.content for call in client.calls for m in call["messages"])


def test_the_request_holds_the_facts_and_the_next_one_the_reason(cfg, tmp_path):
    add = {"op": "replace", "path": f"{MOD}/pom.xml", "old": "  </dependencies>", "new": dep(FW) + "  </dependencies>",
           "desc": "d"}
    _ws, client, pr, loop = llm_run(fw_cfg(cfg), tmp_path, [edits_answer([add, FIX]), edits_answer([FIX])],
                                    conversion())
    assert pr.ok
    first, second = user_texts(client)
    assert SCOPE_FACTS_TITLE in first
    for line in loop._scope_facts():
        assert f"- {line}" in first
    assert "in-house framework Example" in first and FW in first
    assert "com.example.shop.legacy.Legacy0" in first and "answer <blocked> naming the class" in first
    assert "classpath:applicationContext.xml" in first and f"in module {MOD}" in first
    assert CONVERSION_GUARD_PREFIX not in first
    assert f"{CONVERSION_GUARD_PREFIX} the attempt declared the framework artifact {FW} in {MOD}/pom.xml" in second


def baseline_answers() -> list[str]:
    return [edits_answer([FIX])]


def test_an_ordinary_run_gets_the_request_of_today(cfg, tmp_path):
    """No conversion, and a conversion without carry data: byte-identical request text, no scope section."""
    _w, base, pr0, _l = llm_run(cfg, tmp_path / "a", baseline_answers(), None)
    _w, empty, pr1, _l = llm_run(cfg, tmp_path / "b", baseline_answers(), conversion(carry=False))
    assert pr0.ok and pr1.ok
    assert request_text(base) == request_text(empty)
    assert SCOPE_FACTS_TITLE not in request_text(base)


def test_a_reduced_run_gets_the_request_of_today(cfg, tmp_path):
    c = fw_cfg(cfg)
    _w, base, _p, l0 = llm_run(c, tmp_path / "a", baseline_answers(), None, reduced=True)
    _w, conv, _p, l1 = llm_run(c, tmp_path / "b", baseline_answers(), conversion(), reduced=True)
    assert request_text(base) == request_text(conv)
    assert "in-house framework Example" not in request_text(conv) and l1._scope_facts() == l0._scope_facts()


# ------------------------------------------------------------------------------------------------ the facts
def facts_for(cfg, tmp_path, n_left: int) -> list[str]:
    loop = make_loop(cfg, make_ws(tmp_path, files()), FakeFixer(), conversion(n_left))
    return loop._scope_facts()


@pytest.mark.parametrize("n", [3, 400])
def test_the_facts_stay_under_the_cap_and_cut_names_first(cfg, tmp_path, n):
    facts = facts_for(cfg, tmp_path, n)
    assert sum(len(f) + 3 for f in facts) <= SCOPE_FACTS_MAX_CHARS
    assert len(facts) == 4
    assert facts[0].startswith("generated by sbmig from a project on the in-house framework Example")
    assert facts[1].startswith(f"classes outside package com.example.shop.app in module {MOD}")
    assert "keep their public signatures" in facts[1] and "never empty or delete one" in facts[1]
    assert "never delete or move them, remove bean definitions" in facts[2]
    left = facts[3]
    assert left.startswith("source classes NOT carried over because they use the framework Example")
    assert left.endswith("code that needs one: answer <blocked> naming the class")
    if n == 3:
        assert all(f"com.example.shop.legacy.Legacy{i}" in left for i in range(3)) and "more" not in left
    else:
        assert "com.example.shop.legacy.Legacy0" in left
        shown = left.count("com.example.shop.legacy.Legacy")
        assert f"… {400 - shown} more" in left


def test_a_long_or_hostile_name_does_not_break_the_section(cfg, tmp_path):
    cv = conversion(3)
    cv.framework = "Ex`ample\nX"
    cv.own_left[0]["name"] = "com.example." + "a" * 500
    loop = make_loop(cfg, make_ws(tmp_path, files()), FakeFixer(), cv)
    facts = loop._scope_facts()
    assert sum(len(f) + 3 for f in facts) <= SCOPE_FACTS_MAX_CHARS
    assert all("\n" not in f and "`" not in f for f in facts)


# ------------------------------------------------------------------------------------------------ the completion loop
def completion_run(cfg, tmp_path, fixer, cv=None, *, max_llm=1):
    """A real orchestrator run whose verify build passes and whose Hystrix leftover goes to the completion loop.
    `cv` stands for the record the convert intake writes (`report.conversion`), set before the fix loop is made."""
    from sbmig.core.workspace import Workspace as _Ws

    from .test_library_completion import builds, hystrix_profile, project
    from .test_orchestrator import make_orch
    c = cfg.model_copy(deep=True)
    c.completion.max_llm_tries = max_llm
    c.framework.artifacts = [FW]
    c.llm.record_dir = str(tmp_path / "rec")
    c.kb.dir = str(tmp_path / "kb")
    ws = _Ws.from_input(project(tmp_path), tmp_path / "out", run_id="t-eol-conv")
    orch = make_orch(c, ws, profile=hystrix_profile(), build=builds(ws), fixer=fixer, kb=FakeKB())
    if cv is not None:
        handoff = orch._handoff_restructure

        def with_record():
            orch.report.conversion = cv
            return handoff()
        orch._handoff_restructure = with_record
    return orch, ws, orch.run()


def eol_conversion() -> ConversionInfo:
    """The completion fixture is one module at the root; its classes live in com.x, the generated package elsewhere."""
    cv = conversion(3)
    return cv.model_copy(update={"own_module": ".", "package": "com.example.gen", "context_imports": []})


EOL_SVC = "src/main/java/com/x/Svc.java"
EOL_FIX = f'p.replace({EOL_SVC!r}, "fb(String id)", "fb(String id, Throwable t)")'


def eol_events(ws, name):
    return [e for e in journal_events(ws) if e.get("event") == name]


def test_a_completion_try_deleting_a_carried_class_is_rolled_back(cfg, tmp_path):
    from .fakes import script
    _orch, ws, report = completion_run(cfg, tmp_path, FakeFixer(scripts=[script(f"p.delete({EOL_SVC!r})")]),
                                      eol_conversion())
    [rec] = report.library_completions
    assert (rec.state, rec.why) == ("not-finished", "apply-failed")
    assert ws.exists(EOL_SVC)
    [ev] = eol_events(ws, "conversion_guard")
    assert ev["reason"].startswith(CONVERSION_GUARD_PREFIX) and f"deleted the carried class com.x.Svc ({EOL_SVC})" in \
        ev["reason"]
    assert report.success is True


def test_a_completion_try_declaring_the_framework_artifact_is_rolled_back(cfg, tmp_path):
    from .fakes import script
    body = (f"p.replace('pom.xml', '</dependencies>', '<dependency><groupId>com.example.fw</groupId><artifactId>"
            f"example-fw-core</artifactId><version>1.2.0</version></dependency></dependencies>')\n{EOL_FIX}")
    _orch, ws, report = completion_run(cfg, tmp_path, FakeFixer(scripts=[script(body)]), eol_conversion())
    [rec] = report.library_completions
    assert (rec.state, rec.why) == ("not-finished", "apply-failed")
    assert "example-fw-core" not in ws.read("pom.xml") and "Throwable" not in ws.read(EOL_SVC)
    [ev] = eol_events(ws, "conversion_guard")
    assert f"declared the framework artifact {FW} in pom.xml" in ev["reason"]


def test_the_completion_prompt_holds_the_facts(cfg, tmp_path):
    from sbmig.fix.context import ContextPacker
    seen = {}

    def capture(w, cluster, ctx):
        seen["ctx"] = ctx
        seen["packed"] = ContextPacker(orch_cfg[0]).pack_script(w, cluster, ctx, ctx.profile_summary)
        from .test_library_completion import decline
        return decline()
    orch_cfg = [cfg]
    _orch, _ws, report = completion_run(cfg, tmp_path, FakeFixer(script_fn=capture), eol_conversion())
    assert report.library_completions and "ctx" in seen
    ctx = seen["ctx"]
    assert ctx.scope == "full" and ctx.scope_facts
    assert sum(len(f) + 3 for f in ctx.scope_facts) <= SCOPE_FACTS_MAX_CHARS
    sections = dict(seen["packed"].sections)
    assert sections[SCOPE_FACTS_TITLE] == "\n".join(f"- {x}" for x in ctx.scope_facts)
    assert "in-house framework Example" in sections[SCOPE_FACTS_TITLE]
    assert "classes outside package com.example.gen in module ." in sections[SCOPE_FACTS_TITLE]


def completion_requests(cfg, tmp_path, cv):
    answer_text = ("<analysis>a</analysis>\n<solution>s</solution>\n<script>\n"
                   f"def fix(p):\n    {EOL_FIX}\n</script>\n")
    client = FakeLLMClient([answer_text])
    c = cfg.model_copy(deep=True)
    c.llm.record_dir = str(tmp_path / "rec")
    _o, _w, report = completion_run(c, tmp_path, LLMFixer(c, client), cv)
    return report, request_text(client)


def test_a_completion_request_without_carry_data_is_the_request_of_today(cfg, tmp_path):
    r0, plain = completion_requests(cfg, tmp_path / "a", None)
    r1, empty = completion_requests(cfg, tmp_path / "b", conversion(carry=False))
    assert [x.state for x in r0.library_completions] == [x.state for x in r1.library_completions] == ["finished"]
    assert plain and plain == empty and SCOPE_FACTS_TITLE not in plain
    r2, conv = completion_requests(cfg, tmp_path / "c", eol_conversion())
    assert SCOPE_FACTS_TITLE in conv and [x.state for x in r2.library_completions] == ["finished"]


# ---- definitions inside a carried bean definition file ---------------------------------------------------
SHOP_BODY = ('  <bean id="masker" class="com.example.shop.util.Masker"/>\n'
             '  <bean id="dataSource" class="org.apache.commons.dbcp2.BasicDataSource"/>\n'
             '  <alias name="masker" alias="defaultMasker"/>\n')


def _defs_tree() -> dict[str, str]:
    tree = files()
    tree[SHOP_XML] = BEANS.format(body=SHOP_BODY)
    return tree


def _edit(old: str, new: str, path: str = SHOP_XML) -> dict:
    return {"op": "replace", "path": path, "old": old, "new": new, "desc": "d"}


@pytest.mark.parametrize("edit,why", [
    (_edit('  <bean id="dataSource" class="org.apache.commons.dbcp2.BasicDataSource"/>\n', ""),
     f"removed the bean definition dataSource from the carried bean definition file {SHOP_XML}"),
    (_edit('  <alias name="masker" alias="defaultMasker"/>\n', ""),
     f"removed the alias defaultMasker from the carried bean definition file {SHOP_XML}"),
    (_edit('id="masker"', 'id="maskerBean"'),
     f"removed the bean definition masker from the carried bean definition file {SHOP_XML}"),
    (_edit("</beans>", "<beans"), f"made the carried bean definition file {SHOP_XML} unreadable"),
])
def test_removing_a_definition_from_a_carried_file_is_rolled_back(cfg, tmp_path, edit, why):
    ws, _f, pr = run(cfg, tmp_path, [edit], tree=_defs_tree())
    [reason] = rejected(pr)
    assert why in reason
    assert ws.read(SHOP_XML) == BEANS.format(body=SHOP_BODY) and pr.ok


def test_moving_a_definition_to_another_carried_file_counts_as_removing_it(cfg, tmp_path):
    """The facts are compared per file, as the upgrade guard compares them."""
    bean = '  <bean id="dataSource" class="org.apache.commons.dbcp2.BasicDataSource"/>\n'
    moves = [_edit(bean, ""), _edit('  <import resource="spring/context-shop.xml"/>\n',
                                    '  <import resource="spring/context-shop.xml"/>\n' + bean, ROOT_XML)]
    _ws, _f, pr = run(cfg, tmp_path, moves, tree=_defs_tree())
    assert any("removed the bean definition dataSource" in r for r in rejected(pr))


def test_an_edit_that_keeps_every_definition_is_kept(cfg, tmp_path):
    keep = _edit('<bean id="masker" class="com.example.shop.util.Masker"/>',
                 '<bean id="masker" class="com.example.shop.util.Masker" lazy-init="true"/>')
    ws, _f, pr = run(cfg, tmp_path, [keep], tree=_defs_tree())
    assert not rejected(pr) and pr.attempts[0].applied and 'lazy-init="true"' in ws.read(SHOP_XML)
