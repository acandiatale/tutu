"""The fix ladder with spent stored versions: they are not run again, and a failed reuse of a version that has never
helped is not the base of an augment. A KB without such a version gives the ladder it always gave."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.errors import CaseStore, case_id_for
from sbmig.loop.entries import CaseScripts
from sbmig.triage import cluster_cases, plan_script_step
from sbmig.triage.scripts import stored_best, stored_next

from .test_v2_cases import L2, err, meta, script_att

CID = case_id_for(L2)


def code(n: int) -> str:
    return f"def fix(p):\n    p.log('v{n}')\n"


@pytest.fixture()
def store(tmp_path: Path, cfg) -> CaseStore:
    return CaseStore(tmp_path / "kb", cfg)


@pytest.fixture()
def cluster():
    [c] = cluster_cases([err()], None)
    assert c.case_id == CID
    return c


def add(store: CaseStore, *results: str) -> int:
    v = len(store.scripts(CID)) + 1
    store.add_script(CID, L2, code(v), run_id="maker", project="maker")
    for i, r in enumerate(results):
        store.credit(CID, v, r, project="maker", run_id=f"r{v}-{i}", round=1, n=1)
    return v


def ran(store: CaseStore, c, mode: str, v: int, outcome: str):
    """One attempt of this run, credited to the KB the way the loop does it."""
    store.credit(CID, v, outcome, project="now", run_id="now", round=v, n=v)
    return script_att(mode, v, outcome, c.id, code=code(v))


def test_the_pick_skips_a_spent_version(store, cluster, cfg):
    add(store, "improved")
    add(store, "no_change", "no_change")
    for scope in (None, "full", "jdk-jakarta"):
        assert stored_best(store, CID, scope)[0].version == 1
        assert stored_next(store, CID, (), scope)[0].version == 1
    assert stored_next(store, CID, (1,)) is None
    step = plan_script_step(cluster, [], store, cfg)
    assert (step.mode, step.version) == ("reuse", 1)


def test_a_store_whose_own_best_does_not_know_the_rule(store):
    old = meta(1)
    spent = meta(2, successes=0, status="unverified").model_copy(update={"failures": 2})
    fake = SimpleNamespace(best=lambda cid: (spent, code(2)), code=lambda cid, v: code(v),
                           find=lambda cid: SimpleNamespace(scripts=[old, spent]))
    assert stored_best(fake, CID)[0].version == 1
    fake.find = lambda cid: SimpleNamespace(scripts=[spent])
    assert stored_best(fake, CID) is None


@pytest.mark.parametrize("reuse", [True, False])
def test_only_spent_versions_ask_for_a_new_fix(store, cluster, cfg, reuse):
    cfg.script.reuse = reuse
    add(store, "no_change")
    add(store, "regressed", "no_change")
    step = plan_script_step(cluster, [], CaseScripts(store), cfg)
    assert (step.mode, step.version, step.code, step.base_attempt) == ("new", 0, "", None)
    assert step.kb_line == ("KB 탐색: 케이스는 있으나 쓸 스크립트 없음 (v1 unverified 0/1, v2 unverified 0/2) → "
                            "LLM 에 새 수정 요청")


def test_reuse_off_extends_the_older_version_that_helped(store, cluster, cfg):
    cfg.script.reuse = False
    add(store, "improved")
    add(store, "no_change")
    step = plan_script_step(cluster, [], store, cfg)
    assert (step.mode, step.version) == ("augment", 1)


@pytest.mark.parametrize("outcome", ["no_change", "regressed", "reverted", "apply_failed", "inconclusive"])
def test_a_failed_reuse_that_never_helped_is_not_extended(store, cluster, cfg, outcome):
    add(store)
    first = plan_script_step(cluster, [], store, cfg)
    assert (first.mode, first.version) == ("reuse", 1)
    step = plan_script_step(cluster, [ran(store, cluster, "reuse", 1, outcome)], store, cfg)
    assert (step.mode, step.base_attempt, step.version, step.code) == ("new", None, 0, "")
    assert step.why == (f"new fix for case {CID} (request 1/20: stored v1 failed here and has never resolved the "
                        "case, so it is not extended)")
    assert step.kb_line == (f"KB 탐색: {store.describe(CID)} — 이번 실행에서 v1 실패 → 저장본 v1은 해결한 적이 없어 "
                            "보강하지 않음 → LLM 에 새 수정 요청 (1/20)")


def test_a_failed_reuse_that_never_helped_does_not_pull_in_an_older_version(store, cluster, cfg):
    """`script.reuse_versions` 1: the older version is neither run nor called "script.reuse is off"."""
    add(store, "improved")
    add(store)
    step = plan_script_step(cluster, [ran(store, cluster, "reuse", 2, "no_change")], store, cfg)
    assert step.mode == "new" and "stored v2 failed here" in step.why


def test_the_next_stored_version_keeps_its_own_words(store, cluster, cfg):
    cfg.script.reuse_versions = 2
    add(store, "improved")
    add(store)
    step = plan_script_step(cluster, [ran(store, cluster, "reuse", 2, "no_change")], store, cfg)
    assert (step.mode, step.version) == ("reuse", 1)
    assert "after v2 failed in this run (stored version 2/2)" in step.why
    assert "→ 다음 저장본 저장된 스크립트 v1 (" in step.kb_line


def test_an_llm_attempt_of_this_run_stays_the_base(store, cluster, cfg):
    add(store)
    tried = [ran(store, cluster, "reuse", 1, "no_change")]
    add(store)
    tried.append(ran(store, cluster, "new", 2, "no_change"))
    step = plan_script_step(cluster, tried, store, cfg)
    assert step.mode == "augment" and step.base_attempt is tried[1]


def test_a_failed_llm_script_does_not_send_the_ladder_back_to_an_older_version(store, cluster, cfg):
    """v1 was stored by this run and never run; v2 ran and failed. The ladder goes on with v2, as it always did."""
    add(store)
    add(store)
    tried = [ran(store, cluster, "new", 2, "no_change")]
    step = plan_script_step(cluster, tried, store, cfg)
    assert step.mode == "augment" and step.base_attempt is tried[0]


def test_a_version_that_cannot_be_looked_up_counts_as_having_helped(cluster, cfg):
    fake = SimpleNamespace(best=lambda cid: (meta(1), code(1)))
    a = script_att("reuse", 1, "no_change", cluster.id, code=code(1))
    step = plan_script_step(cluster, [a], fake, cfg)
    assert step.mode == "augment" and step.base_attempt is a


def test_a_kb_without_a_spent_version_keeps_every_step_and_line(store, cluster, cfg):
    add(store, "improved")
    s = store.scripts(CID)[0]
    text = f"저장된 스크립트 v1 ({s.status}, 성공 1 / 실패 0, 프로젝트 {len(s.projects)})"
    step = plan_script_step(cluster, [], store, cfg)
    assert (step.mode, step.version, step.kb_line) == ("reuse", 1, f"KB 탐색: {text} → 실행")
    a = ran(store, cluster, "reuse", 1, "no_change")
    step = plan_script_step(cluster, [a], store, cfg)
    assert step.mode == "augment" and step.base_attempt is a
    assert step.why == f"augment 1/20 (augment 1/15) of case {CID}: extend this run's v1 (reuse, no_change)"
    assert step.kb_line == (f"KB 탐색: {text.replace('실패 0', '실패 1')} — 이번 실행에서 v1 실패 → "
                            "LLM 보강 요청 (1/20, 보강 1/15, v1 기준)")


def test_a_proven_version_that_also_failed_is_run(store, cluster, cfg):
    add(store)
    for i, r in enumerate(["improved", "improved", "improved", "no_change"]):
        store.credit(CID, 1, r, project=f"p{i}", run_id=f"x{i}", round=1, n=1)
    s = store.scripts(CID)[0]
    assert (s.status, s.successes, s.failures) == ("proven", 3, 1)
    assert plan_script_step(cluster, [], store, cfg).mode == "reuse"
