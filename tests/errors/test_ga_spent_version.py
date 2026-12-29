"""A spent stored version (no run on record helped, at least one did not) is never picked by the case store, and the
KB search line says why nothing is usable. The rule only reads: nothing on disk changes."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.errors import CaseStore, case_id_for
from sbmig.errors.cases import FAILURE_RESULTS, OUT_OF_SCOPE, SUCCESS_RESULTS, has_helped, is_spent

L2 = "compile|cannot_find_symbol|org.example.Spent"
CID = case_id_for(L2)


def code(n: int) -> str:
    return f"def fix(p):\n    p.log('v{n}')\n"


@pytest.fixture()
def store(tmp_path: Path, cfg) -> CaseStore:
    return CaseStore(tmp_path / "kb", cfg)


def add(store: CaseStore, *results: str, scope: str = "", run_scope: str | None = None) -> int:
    """Store one more version and credit it once per result, each from a run of its own."""
    v = len(store.scripts(CID)) + 1
    store.add_script(CID, L2, code(v), run_id="maker", project="maker", scope=scope)
    for i, r in enumerate(results):
        store.credit(CID, v, r, project="maker", run_id=f"r{v}-{i}", round=1, n=1,
                     scope=scope if run_scope is None else run_scope)
    return v


def run(result: str, scope: str = "") -> SimpleNamespace:
    return SimpleNamespace(result=result, scope=scope)


@pytest.mark.parametrize("meta,spent", [
    (SimpleNamespace(), False),                                                        # no field at all
    (SimpleNamespace(successes=0, failures=0, runs=[]), False),
    (SimpleNamespace(successes=0, failures=2, runs=[]), True),                         # written before runs[] existed
    (SimpleNamespace(successes=1, failures=9), False),
    (SimpleNamespace(status="proven", successes=0, failures=3), False),
    (SimpleNamespace(successes=None, failures=None, runs=None), False),
    (SimpleNamespace(successes=0, failures=0, runs=[run("partial")]), False),
    (SimpleNamespace(successes=0, failures=0, runs=[run(OUT_OF_SCOPE, "jdk-jakarta")]), True),
    (SimpleNamespace(successes=0, failures=3, runs=[run("improved", "jdk-jakarta")]), False),
])
def test_the_rule(meta, spent):
    assert is_spent(meta) is spent


def test_every_result_name_counts_on_its_side():
    for r in FAILURE_RESULTS | {OUT_OF_SCOPE}:
        assert is_spent(SimpleNamespace(runs=[run(r)])) and not has_helped(SimpleNamespace(runs=[run(r)]))
    for r in SUCCESS_RESULTS:
        assert has_helped(SimpleNamespace(runs=[run(r)])) and not is_spent(SimpleNamespace(runs=[run(r)], failures=1))


def test_an_older_version_that_helped_wins_over_a_newer_one_that_only_failed(store):
    add(store, "improved")
    add(store, "no_change", "regressed")
    assert [(s.successes, s.failures) for s in store.scripts(CID)] == [(1, 0), (0, 2)]
    assert store.best(CID)[0].version == 1 and store.latest(CID)[0].version == 1
    assert store.describe(CID).startswith("저장된 스크립트 v1 (")


def test_only_spent_versions_pick_nothing_and_the_file_stays_as_it_is(store):
    add(store, "no_change")
    add(store, "regressed", "apply_failed")
    path = store.cases_dir / CID / "case.json"
    before = path.read_bytes()
    assert store.best(CID) is None and store.best(CID, "jdk-jakarta") is None and store.latest(CID) is None
    assert store.describe(CID) == "케이스는 있으나 쓸 스크립트 없음 (v1 unverified 0/1, v2 unverified 0/2)"
    assert path.read_bytes() == before


def test_a_version_with_nothing_on_record_gets_its_try(store):
    add(store, "improved")
    add(store)
    assert store.best(CID)[0].version == 2 and store.latest(CID)[0].version == 2


def test_a_failure_recorded_only_under_another_scope_counts_and_is_named(store):
    add(store, "no_change", scope="full", run_scope="jdk-jakarta")
    s = store.scripts(CID)[0]
    assert (s.successes, s.failures, len(s.runs)) == (0, 0, 1)
    assert store.best(CID) is None and store.best(CID, "jdk-jakarta") is None
    assert store.describe(CID) == "케이스는 있으나 쓸 스크립트 없음 (v1 unverified 0/0, v1 다른 범위에서 실패 1)"


def test_a_success_under_another_scope_keeps_the_version(store):
    add(store, "improved", scope="full", run_scope="jdk-jakarta")
    store.credit(CID, 1, "no_change", project="maker", run_id="own", round=1, n=1, scope="full")
    s = store.scripts(CID)[0]
    assert (s.successes, s.failures) == (0, 1) and store.best(CID)[0].version == 1


def test_a_retired_only_case_reads_as_before(store):
    add(store)
    store.retire(CID, 1)
    assert store.describe(CID) == "케이스는 있으나 쓸 스크립트 없음 (v1 retired 0/0)"
