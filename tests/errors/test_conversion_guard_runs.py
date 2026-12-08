"""v2.1z-do: a stored script the converted run's guard rolled back is recorded like a framework-guard roll-back.

The converted run is a full-scope run. Its roll-back is `out_of_scope` with scope `full`, both when the loop credits
it (`CaseStore.credit`) and when the case is rebuilt from `errors.jsonl` (`record_run` + `recount`): a failure of a
full-scope version (same scope), and only a run record for a version of another scope (counters, status and
`last_failure` untouched). The prefix is one constant shared by the KB, the prompt and the loop."""
from __future__ import annotations

import pytest

from sbmig.core.models import CaseScript, ErrorEntry, ErrorKind, FixTry
from sbmig.errors import CaseStore, case_id_for
from sbmig.errors.cases import CONVERSION_GUARD_NOTE, GUARD_NOTE, OUT_OF_SCOPE
from sbmig.fix.context import CONVERSION_GUARD_PREFIX as PROMPT_PREFIX
from sbmig.loop.fixloop import CONVERSION_GUARD_INCOMPLETE, CONVERSION_GUARD_PREFIX, CONVERSION_GUARD_RULE

L2 = "compile|cannot_find_symbol|Masker"
C = case_id_for(L2)
FULL = "def fix(p):\n    # FULL: a full-scope fix\n    pass\n"
REDUCED = "def fix(p):\n    # REDUCED: a jdk-jakarta fix\n    pass\n"
WHY = (f"{CONVERSION_GUARD_PREFIX} the attempt deleted the carried class com.example.shop.util.Masker "
       f"(demo-boot/src/main/java/com/example/shop/util/Masker.java) — nothing of it was kept. {CONVERSION_GUARD_RULE}")


@pytest.fixture()
def store(tmp_path, cfg) -> CaseStore:
    return CaseStore(tmp_path / "kb", cfg)


def by_version(store: CaseStore, v: int) -> CaseScript:
    return next(s for s in store.find(C).scripts if s.version == v)


def rollback_line(run_id: str, version: int, note: str = WHY) -> ErrorEntry:
    return ErrorEntry(id=f"e-{run_id}", run_id=run_id, project="conv", case_id=C, l2=L2, kind=ErrorKind.COMPILE,
                      file="A.java", line=1, message="cannot find symbol", seen="compile", status="unresolved",
                      tries=[FixTry(n=1, round=1, source="kb-script", script_version=version, applied="script",
                                    result="apply_failed", note=note)])


def test_one_prefix_for_the_kb_the_prompt_and_the_loop():
    assert CONVERSION_GUARD_NOTE == PROMPT_PREFIX == CONVERSION_GUARD_PREFIX == "converted project:"
    assert CONVERSION_GUARD_INCOMPLETE.startswith(CONVERSION_GUARD_NOTE) and GUARD_NOTE not in WHY


def test_a_rebuilt_rollback_of_an_other_scope_version_is_out_of_scope_and_full(store):
    v1 = store.add_script(C, L2, FULL, run_id="F1", project="a", scope="full").version
    v2 = store.add_script(C, L2, REDUCED, run_id="R1", project="fw", scope="jdk-jakarta").version
    # the credit of C9 was lost; its errors.jsonl line still shows the conversion guard's roll-back of v2
    store.record_run([rollback_line("C9", v2)])
    store.recount()
    red = by_version(store, v2)
    assert [(r.run_id, r.result, r.scope) for r in red.runs] == [("C9", OUT_OF_SCOPE, "full")]
    assert (red.failures, red.last_failure, red.last_result) == (0, "", "")
    assert by_version(store, v1).runs == []


def test_a_rebuilt_rollback_of_a_full_scope_version_is_its_failure(store):
    v1 = store.add_script(C, L2, FULL, run_id="F1", project="a", scope="full").version
    store.record_run([rollback_line("C9", v1)])
    store.recount()
    s = by_version(store, v1)
    assert [(r.run_id, r.result, r.scope) for r in s.runs] == [("C9", "apply_failed", "full")]
    # a rebuild fills runs and last_failure; it never changes the counters (as for every rebuilt run)
    assert s.failures == 0 and s.last_failure.startswith(CONVERSION_GUARD_NOTE)


def test_the_loop_credit_of_a_full_scope_version_is_its_failure(store):
    v1 = store.add_script(C, L2, FULL, run_id="F1", project="a", scope="full").version
    s = store.credit(C, v1, OUT_OF_SCOPE, project="conv", run_id="C9", round=1, n=1, reason=WHY, scope="full")
    assert (s.failures, s.last_result, s.runs[-1].result) == (1, "apply_failed", "apply_failed")
    assert s.last_failure.startswith(CONVERSION_GUARD_NOTE)


def test_the_loop_credit_and_the_rebuild_agree(store, tmp_path, cfg):
    """`credit` from the loop (result out_of_scope, scope full) leaves what the rebuild of the same line leaves."""
    v2 = store.add_script(C, L2, REDUCED, run_id="R1", project="fw", scope="jdk-jakarta").version
    s = store.credit(C, v2, OUT_OF_SCOPE, project="conv", run_id="C9", round=1, n=1, reason=WHY, scope="full")
    live = [(r.run_id, r.result, r.scope) for r in s.runs]
    other = CaseStore(tmp_path / "kb2", cfg)
    w2 = other.add_script(C, L2, REDUCED, run_id="R1", project="fw", scope="jdk-jakarta").version
    other.record_run([rollback_line("C9", w2)])
    other.recount()
    rebuilt = next(x for x in other.find(C).scripts if x.version == w2)
    assert live == [(r.run_id, r.result, r.scope) for r in rebuilt.runs] == [("C9", OUT_OF_SCOPE, "full")]
    assert (s.failures, rebuilt.failures) == (0, 0)


def test_a_framework_guard_rollback_is_rebuilt_as_before(store):
    v1 = store.add_script(C, L2, FULL, run_id="F1", project="a", scope="full").version
    store.record_run([rollback_line("R9", v1, "framework project: the attempt changed the <parent> of pom.xml — "
                                              "nothing of it was kept")])
    store.recount()
    assert [(r.result, r.scope) for r in by_version(store, v1).runs] == [(OUT_OF_SCOPE, "jdk-jakarta")]
