"""A fix-loop attempt that writes the project's `.mvn/` folder (a company run kept editing `.mvn/settings.nexus.xml`,
which no build of sbmig reads) fails with the helper API's reason, leaves the folder byte-identical, and the next ask
sees why (a script's run error, or the refused edits' reason). Real `sbmig.script.ScriptRunner` (child process, real
helper `p`) and real `apply_edits`."""
from __future__ import annotations

from sbmig.core.models import Phase
from sbmig.fix.context import summarize_script_attempt
from sbmig.loop import BuildFixLoop, LoopBudget
from sbmig.script import ScriptRunner
from sbmig.script.api import MVN_WRITE_REFUSAL
from sbmig.triage import Triager

from .fakes import FakeBuildRunner, FakeFixer, FakeKB, answer, script, write_script
from .test_v21l_versions import FOO, _pom, _profile, _ws, pom_build

SETTINGS = ".mvn/settings.nexus.xml"
SETTINGS_TEXT = "<settings><mirrors><mirror><url>https://nexus.example.invalid/repo</url></mirror></mirrors></settings>\n"


def _loop(cfg, ws, fixer) -> BuildFixLoop:
    return BuildFixLoop(cfg, ws, FakeBuildRunner(ws, fn=pom_build(broken_file=FOO)), Triager(cfg), fixer, FakeKB(),
                        _profile(), budget=LoopBudget.from_config(cfg), script_runner=ScriptRunner(cfg))


def test_a_script_writing_mvn_settings_fails_with_the_reason_and_the_next_ask_sees_it(cfg, tmp_path):
    ws = _ws(tmp_path, {"pom.xml": _pom([]), FOO: "class Foo { broken }\n", SETTINGS: SETTINGS_TEXT})
    before = ws.abs(SETTINGS).read_bytes()
    bad = script(f"p.replace({SETTINGS!r}, 'nexus.example.invalid', 'other.example.invalid')\n"
                 f"p.write({FOO!r}, 'class Foo {{ ok }}\\n')")
    good = write_script({FOO: "class Foo { ok }\n"})
    fixer = FakeFixer(scripts=[bad, good])
    pr = _loop(cfg, ws, fixer).run(Phase.VERIFY, "package", 4)
    assert pr.ok
    a1, a2 = pr.attempts
    assert a1.outcome == "apply_failed" and not a1.applied and a1.commit is None
    assert a1.script_result is not None and a1.script_result.status == "error"
    assert MVN_WRITE_REFUSAL in a1.script_result.error and "PathRefused" in a1.script_result.error
    assert any(MVN_WRITE_REFUSAL in e for e in a1.apply_errors)
    assert ws.abs(SETTINGS).read_bytes() == before
    # the next ask carries the refusal: the previous-attempts section shows the run's error line
    [prev] = [a for a in fixer.contexts[1].previous_attempts if a.id == a1.id]
    shown = summarize_script_attempt(prev)
    assert "PathRefused" in shown and MVN_WRITE_REFUSAL in shown
    assert a2.applied and a2.outcome == "build_ok"
    assert ws.abs(SETTINGS).read_bytes() == before


def test_edits_writing_mvn_settings_are_refused_and_nothing_changes(cfg, tmp_path):
    ws = _ws(tmp_path, {"pom.xml": _pom([]), FOO: "class Foo { broken }\n", SETTINGS: SETTINGS_TEXT})
    before = ws.abs(SETTINGS).read_bytes()
    a1 = answer(edits=[{"op": "write", "path": SETTINGS, "content": "<settings/>\n"},
                       {"op": "write", "path": FOO, "content": "class Foo { ok }\n"}])
    a2 = answer(edits=[{"op": "write", "path": FOO, "content": "class Foo { ok }\n"}])
    fixer = FakeFixer(scripts=[a1, a2])
    pr = _loop(cfg, ws, fixer).run(Phase.VERIFY, "package", 4)
    assert pr.ok
    first, second = pr.attempts
    assert first.outcome == "apply_failed" and not first.applied
    assert any("is under .mvn/" in e and MVN_WRITE_REFUSAL in e for e in first.apply_errors)
    assert "ok" not in ws.read(FOO) or second.applied          # the first attempt kept nothing
    assert second.applied and ws.abs(SETTINGS).read_bytes() == before
    # the next ask carries the refusal: the previous-attempts line shows it like a script's run error
    [prev] = [a for a in fixer.contexts[1].previous_attempts if a.id == first.id]
    shown = summarize_script_attempt(prev)
    assert "    run: rejected — edits refused: edit 1: path '.mvn/settings.nexus.xml' is under .mvn/" in shown
    assert MVN_WRITE_REFUSAL in shown
