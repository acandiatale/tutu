"""``FileKnowledgeBase.match``: the last solution of a case is no hint while its newest stored version that is not
retired has only failed, because that text describes the failed fix. Every other case keeps its hint."""
from __future__ import annotations

from sbmig.core.models import ErrorCluster
from sbmig.errors import case_id_for
from sbmig.kb import FileKnowledgeBase

from .helpers import CASE, L2, entry, make_cluster, make_error

OTHER_L2 = "compile|cannot_find_symbol|Other"
OTHER = case_id_for(OTHER_L2)


def add(kb: FileKnowledgeBase, n: int, *results: str, case: str = CASE, l2: str = L2) -> None:
    kb.cases.add_script(case, l2, f"def fix(p):\n    p.log('v{n}')\n", run_id="maker", project="maker",
                        solution=f"solution {n}")
    for i, r in enumerate(results):
        kb.cases.credit(case, n, r, project="maker", run_id=f"r{n}-{i}", round=1, n=1)


def both() -> ErrorCluster:
    """One cluster with an error of each case."""
    c = make_cluster()
    return c.model_copy(update={"errors": [*c.errors, make_error(l2=OTHER_L2, file="B.java")]})


def test_a_spent_newest_version_gives_no_hint_and_the_other_case_keeps_its_own(kb: FileKnowledgeBase):
    add(kb, 1, "no_change")
    add(kb, 1, "improved", case=OTHER, l2=OTHER_L2)
    before = (kb.cases.cases_dir / CASE / "case.json").read_bytes()
    m = kb.match(both(), None, None)
    [hint] = m.hints
    assert hint.startswith(f"case {OTHER} (") and hint.endswith("last solution — solution 1")
    assert [(h.case_id, h.hints) for h in m.case_hits] == [(OTHER, [hint])]
    assert (kb.cases.cases_dir / CASE / "case.json").read_bytes() == before


def test_an_older_version_that_helped_is_picked_without_a_hint(kb: FileKnowledgeBase):
    add(kb, 1, "improved", case=OTHER, l2=OTHER_L2)
    add(kb, 1, "improved")
    add(kb, 2, "no_change")
    c = both()
    m = kb.match(c.model_copy(update={"case_id": OTHER, "errors": c.errors[::-1]}), None, None)
    hits = {h.case_id: h for h in m.case_hits}
    assert hits[CASE].action.script_version == 1 and hits[CASE].hints == []       # not the other case's hint either
    assert hits[OTHER].hints == m.hints and len(m.hints) == 1


def test_a_newest_version_that_helped_or_has_not_run_keeps_the_hint(kb: FileKnowledgeBase):
    add(kb, 1, "improved")
    m = kb.match(make_cluster(), None, None)
    assert m.hints[0].endswith("last solution — solution 1") and m.case_hits[0].hints == m.hints
    add(kb, 2)
    m = kb.match(make_cluster(), None, None)
    assert m.hints[0].endswith("last solution — solution 2") and m.case_hits[0].hints == m.hints


def test_a_retired_version_is_not_the_newest_one(kb: FileKnowledgeBase):
    add(kb, 1, "no_change")
    add(kb, 2)
    kb.cases.retire(CASE, 2)
    assert kb.match(make_cluster(), None, None).hints == []
    kb.cases.retire(CASE, 1)                                    # no version left that is not retired: as before
    assert len(kb.match(make_cluster(), None, None).hints) == 1


def test_a_case_without_a_script_keeps_the_hint(kb: FileKnowledgeBase):
    kb.record_run([entry("e1")])
    m = kb.match(make_cluster(), None, None)
    assert m.case_hits == [] and len(m.hints) == 1 and "use a SecurityFilterChain bean" in m.hints[0]
