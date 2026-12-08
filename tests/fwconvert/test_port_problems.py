"""port.plan never fails silently (docs/INTERFACES.md "v2.1z-dp", part 3): an internal failure, a new class without
text, a class or context file of the first carry that the recompute no longer writes at the same path, and a missing
class result are lines in PortPlan.problems; apply refuses such a plan and writes nothing."""
from __future__ import annotations

import copy

import pytest
from test_port_plan import APP_CTX, Setup
from test_port_view import MASK, snapshot
from test_recarry import RULES

from sbmig.fwconvert import port
from sbmig.fwconvert.pipeline import recarry

PRICE = "com.example.shop.util.PriceUtil"


def recompute(s: Setup, name: str = "now"):
    now = recarry(s.view, RULES, s.opts, scratch=s.tmp / f"s-{name}")
    assert now.errors == []
    return now


def altered(now, *, carried=None, drop_file=None, drop_ctx=None, own_none=False):
    """A copy of a recarry whose carry was changed by the test (the original stays as it was)."""
    out = copy.copy(now)
    out.result = copy.copy(now.result)
    own = copy.copy(now.result.own)
    own.carried = dict(carried if carried is not None else own.carried)
    own.files = [f for f in own.files if f.path != drop_file]
    out.result.own = None if own_none else own
    ctx = copy.copy(now.result.context)
    ctx.files = [f for f in ctx.files if f.path != drop_ctx]
    out.result.context = ctx
    return out


def test_a_clean_plan_has_no_problems(tmp_path):
    s = Setup(tmp_path)
    s.port_mask()
    assert s.plan().problems == []


def test_an_internal_failure_is_a_problem_not_an_empty_plan(tmp_path, monkeypatch):
    s = Setup(tmp_path)
    s.port_mask()
    now = recompute(s)

    def boom(*a, **k):
        raise ValueError("bug")
    monkeypatch.setattr(port, "_plan", boom)
    p = port.plan(s.v, s.first, now, s.v.ported())
    assert p.problems == ["the plan could not be computed (ValueError)"] and p.empty


def test_a_new_class_without_text_is_a_problem(tmp_path):
    s = Setup(tmp_path)
    s.port_mask()
    now = recompute(s)
    dest = now.result.own.carried[MASK]
    p = port.plan(s.v, s.first, altered(now, drop_file=dest), s.v.ported())
    assert p.problems == [f"{MASK}: carried at {dest} but the recomputed carry holds no text for it"]


def test_a_first_carried_class_that_is_gone_or_moved_is_a_problem(tmp_path):
    s = Setup(tmp_path)
    s.port_mask()
    now = recompute(s)
    dest = s.first.result.own.carried[PRICE]
    gone = {k: v for k, v in now.result.own.carried.items() if k != PRICE}
    p = port.plan(s.v, s.first, altered(now, carried=gone), s.v.ported())
    assert p.problems == [f"{PRICE}: carried by the first carry at {dest}, not carried any more"]
    moved = {**now.result.own.carried, PRICE: "shopApp-boot/src/main/java/elsewhere/PriceUtil.java"}
    p = port.plan(s.v, s.first, altered(now, carried=moved), s.v.ported())
    assert p.problems == [f"{PRICE}: carried by the first carry at {dest}, "
                          "now at shopApp-boot/src/main/java/elsewhere/PriceUtil.java"]


def test_a_class_whose_file_left_the_view_is_a_problem(tmp_path):
    s = Setup(tmp_path)
    s.port_mask()
    # the file goes out of the view by a rename into the scratch folder (nothing is deleted)
    src = s.view / "src/main/java/com/example/shop/util/PriceUtil.java"
    src.rename(tmp_path / "PriceUtil.java.away")
    now = recompute(s)
    p = port.plan(s.v, s.first, now, s.v.ported())
    assert any(line.startswith(f"{PRICE}: carried by the first carry at ") for line in p.problems)


def test_a_first_context_file_the_recompute_does_not_write_is_a_problem(tmp_path):
    s = Setup(tmp_path)
    s.port_mask()
    now = recompute(s)
    p = port.plan(s.v, s.first, altered(now, drop_ctx=APP_CTX), s.v.ported())
    assert p.problems == [f"{APP_CTX}: written by the first carry, not by the recomputed carry"]


def test_a_missing_class_result_is_a_problem(tmp_path):
    s = Setup(tmp_path)
    now = recompute(s)
    p = port.plan(s.v, s.first, altered(now, own_none=True), s.v.ported())
    assert p.problems == ["the recomputed carry has no class result"]


def test_problems_are_capped():
    lines = [f"line {i} " + "x" * 400 for i in range(25)]
    out = port._capped(lines)
    assert len(out) == 21 and out[-1] == "(5 more)" and all(len(x) <= 300 for x in out[:20])


def test_apply_refuses_a_plan_with_problems_and_writes_nothing(tmp_path):
    s = Setup(tmp_path)
    s.port_mask()
    now = recompute(s)
    p = port.plan(s.v, s.first, altered(now, drop_ctx=APP_CTX), s.v.ported())
    assert p.problems and p.classes
    with pytest.raises(port.PortApplyError):
        port.apply(s.tree, p, baseline=s.baseline)
    assert snapshot(s.tree) == s.at_commit
