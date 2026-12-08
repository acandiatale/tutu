"""The port step after the last passing build (docs/INTERFACES.md "v2.1z-dp" part 2): `run_port` with injected
fakes for `pipeline.recarry`, `sbmig.fwconvert.port` and `sbmig.port.ask`, a real git workspace and a scripted
build. No Maven, no LLM."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from sbmig.core.models import BuildError
from sbmig.core.workspace import Workspace
from sbmig.fwconvert import carry
from sbmig.fwconvert.carry import ContextCarry, LeftRow, OwnCarry
from sbmig.loop import convert as cv
from sbmig.loop.budget import LoopBudget
from sbmig.loop.port_step import PortDeps, PortOutcome, run_port

from .fakes import bad_build, compile_error, journal_events, ok_build

BOOT = "myShop-boot/src/main/java"


# ---------------------------------------------------------------- fakes


@dataclass
class Cand:
    name: str
    file: str
    source_root: str = "src"
    size: int = 100
    refs: tuple = ()
    framework_types: tuple = ("com.example.fw.Base",)
    beans: tuple = ()


def _result(carried: dict[str, str] | None = None, left: dict[str, str] | None = None):
    """A ConvertResult-like carry: `carried` FQN -> result path, `left` FQN -> why."""
    own = OwnCarry(module="myShop-boot", carried=dict(carried or {}))
    for name, why in (left or {}).items():
        row = LeftRow(carry.KIND_CLASS, name, why, file=name.replace(".", "/") + ".java",
                      ref="com.example.fw.Base" if why == "uses-framework" else "com.acme.F0")
        own.left[name] = row
        own.rows.append(row)
    return SimpleNamespace(own=own, context=ContextCarry(), framework_types=None, identity=None)


class FakeView:
    """Writes the answer's class text over the as-is file, keeps the as-is bytes, puts them back on `drop`."""

    def __init__(self, root, first):
        self.root, self.files = Path(root), {}
        self.paths: dict[str, list[str]] = {}
        self.orig: dict[str, bytes] = {}
        self.puts: list[str] = []
        self.drop_fail: set[str] = set()

    def put(self, cand, files):
        self.puts.append(cand.name)
        if any("BADPATH" in t for t in files.values()):
            return ["the class file must keep its package"]
        self.files[cand.name] = dict(files)
        p = self.root / cand.file
        if p.is_file():
            self.orig.setdefault(cand.file, p.read_bytes())
            p.write_text(next(iter(files.values())), encoding="utf-8")
        self.paths[cand.name] = [cand.file]
        return []

    def drop(self, name):
        if name in self.drop_fail:
            return [f"{name}: could not be put back"]
        self.files.pop(name, None)
        for rel in self.paths.pop(name, []):
            if rel in self.orig:
                (self.root / rel).write_bytes(self.orig.pop(rel))
        return []

    def original(self, rel):
        return self.orig.get(rel)

    def ported(self):
        return {n: list(self.paths.get(n, [])) for n in self.files}


class FakePort:
    """Stands in for `sbmig.fwconvert.port`."""

    def __init__(self, s: "Scenario"):
        self.s = s
        self.calls: list[str] = []
        self.waiting: list[tuple] = []
        self.View = self._view

    def _view(self, root, first):
        self.s.view = FakeView(root, first)
        return self.s.view

    def candidates(self, view, first):
        return list(self.s.cands)

    def still_uses(self, view, cand, first, waiting=()):
        self.calls.append(f"still_uses:{cand.name}")
        self.waiting.append((cand.name, tuple(waiting)))
        if self.s.raise_in == "still_uses":
            raise RuntimeError("boom")
        text = "".join(view.files.get(cand.name, {}).values())
        out = ["com.example.fw.Base"] if "fw." in text else []
        # "uses:<FQN>" stands for a reference to another class of the project
        for ref in re.findall(r"uses:([\w.]+)", text):
            if ref not in view.files and ref not in waiting:
                out.append(ref)
        return out

    def uses_split(self, names, first):
        fw = [n for n in names if n.startswith("com.example.fw.")]
        left = [n for n in names if n.startswith("com.acme.")]
        return fw, left, [n for n in names if n not in fw and n not in left]

    def bean_mismatch(self, view, cand):
        self.calls.append(f"bean_mismatch:{cand.name}")
        return ["property size"] if any("NOBEAN" in t for t in view.files.get(cand.name, {}).values()) else []

    def plan(self, view, first, now, ported):
        if self.s.plan_empty:
            return SimpleNamespace(classes=[], context=[], imports=[], left=[], result=now.result, empty=True,
                                   problems=list(self.s.plan_problems))
        classes = [SimpleNamespace(name=n, dest=f"{BOOT}/{n.replace('.', '/')}.java", how="ported",
                                   data=next(iter(view.files[n].values())), helpers=[], beans=[f"b{n[-2:]}"])
                   for n in sorted(ported)]
        for n in self.s.unlocked:
            if n in now.result.own.carried and n not in ported:
                classes.append(SimpleNamespace(name=n, dest=f"{BOOT}/{n.replace('.', '/')}.java", how="unchanged",
                                               data="class U {}\n", helpers=[], beans=[]))
        return SimpleNamespace(classes=classes, context=[], imports=[], left=[], result=now.result,
                               problems=list(self.s.plan_problems))

    def apply(self, tree, plan, *, baseline):
        self.calls.append("apply")
        if self.s.raise_in == "apply":
            raise RuntimeError("disk")
        written, skipped = [], []
        for c in plan.classes:
            if c.name in self.s.collide:
                skipped.append({"name": c.name, "why": "collision"})
                continue
            p = Path(tree) / c.dest
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(c.data, encoding="utf-8")
            written.append(c.dest)
        self.s.applied.append(list(written))
        return SimpleNamespace(written=written, skipped=skipped, beans=[b for c in plan.classes for b in c.beans],
                               context_files=[])

    def blame(self, plan, files):
        files = list(files)
        dests = {c.dest: c.name for c in plan.classes}
        names = sorted({dests[f] for f in files if f in dests})
        return names, bool(files) and all(f in dests for f in files)

    def final_result(self, plan, applied):
        if self.s.raise_in == "final_result":
            raise RuntimeError("final result")
        return plan.result

    def framework_jars(self, first):
        return []


@dataclass
class Req:
    name: str
    path: str
    source: str
    mode: str = "port"
    framework: str = ""
    framework_types: tuple = ()
    signatures: str = ""
    beans: tuple = ()
    mapping: str = ""
    context: tuple = ()
    target: dict = field(default_factory=dict)
    language: str = "en"
    previous: tuple = ()
    problems: tuple = ()


@dataclass
class PFile:
    path: str
    text: str


def ans(status="ported", text="package com.acme;\nclass X {}\n", path=None, **kw):
    return SimpleNamespace(status=status, files={path or "x": text} if status == "ported" else {},
                           assumptions=kw.get("assumptions", ["it assumes"]), registration=kw.get("registration", ""),
                           reason=kw.get("reason", ""))


class FakeAsk:
    PortRequest = Req
    PortFile = PFile
    REASON_MASKED = "masked-source"

    def __init__(self, s: "Scenario"):
        self.s = s
        self.requests: list[Req] = []

    def ask(self, llm, cfg, request, *, metadata):
        assert metadata["step"] == "convert.port" and metadata["phase"] == "verify"
        self.requests.append(request)
        queue = self.s.answers.get(request.name) or []
        answer = queue.pop(0) if queue else ans("no-answer")
        if answer.status != "not-sent":
            llm.complete()                   # the budgeted client charges the call
        return answer


class ChargingLLM:
    def __init__(self, budget):
        self.budget = budget

    def complete(self, *a, **k):
        self.budget.charge_llm(1)


class Scenario:
    """A converted tree, its as-is view, the stored carry record and the scripted collaborators."""

    def __init__(self, tmp_path: Path, cfg, names=("com.acme.F0",), max_llm: int = 0, ignore: str = ""):
        src = tmp_path / "src" / "app"
        (src / BOOT / "com/acme").mkdir(parents=True)
        (src / "pom.xml").write_text("<project/>\n", encoding="utf-8")
        (src / BOOT / "com/acme/A.java").write_text("package com.acme;\nclass A {}\n", encoding="utf-8")
        self.ws = Workspace.from_input(src, tmp_path / "out", run_id="t-port")
        self.ws.git_init()
        if ignore:
            with (self.ws.root / ".git" / "info" / "exclude").open("a", encoding="utf-8") as fh:
                fh.write(f"\n{ignore}\n")
        self.view_root = self.ws.run_dir / "convert" / "asis"
        for n in names:
            p = self.view_root / "src" / (n.replace(".", "/") + ".java")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"package com.acme;\nclass {n.rsplit('.', 1)[1]} extends com.example.fw.Base {{}}\n",
                         encoding="utf-8")
        self.cands = [Cand(n, "src/" + n.replace(".", "/") + ".java") for n in names]
        self.first = _result({"com.acme.A": f"{BOOT}/com/acme/A.java"}, {n: "uses-framework" for n in names})
        (self.ws.run_dir / "convert" / cv.CARRY_FILE).write_text(
            json.dumps(cv.carry_record(self.first, cfg), ensure_ascii=False, indent=2), encoding="utf-8")
        self.cfg = cfg
        self.answers: dict[str, list] = {}
        self.unlocked: list[str] = []
        self.refuse: set[str] = set()          # classes the recomputed carry does not carry
        self.collide: set[str] = set()
        self.raise_in = ""
        self.recarry_errors: list[str] = []
        self.first_errors: list[str] = []
        self.view: Any = None
        self.applied: list[list[str]] = []
        self.recarries: list[dict] = []
        self.plan_problems: list[str] = []
        self.plan_empty = False
        self.row_why: dict[str, str] = {}      # why of a refused class in the recomputed carry
        self.row_ref: dict[str, str] = {}      # ref of a refused class in the recomputed carry
        self.on_recarry = None
        self.builds: list[Any] = []            # scripted results of _port_build, in order
        self.stop = lambda: ""
        self.port = FakePort(self)
        self.ask = FakeAsk(self)
        self.orch = self._orch(max_llm)

    def recarry(self, view, rules, options, *, scratch, withheld=None):
        self.recarries.append(dict(withheld or {}))
        if self.on_recarry is not None:
            self.on_recarry(len(self.recarries))
        if len(self.recarries) == 1:
            return SimpleNamespace(result=self.first, skeleton=[], boot_module="myShop-boot",
                                   errors=list(self.first_errors))
        ported = set(self.view.files) if self.view is not None else set()
        carried = {"com.acme.A": f"{BOOT}/com/acme/A.java"}
        left = {}
        for n in ported | set(self.unlocked):
            if n in self.refuse or n in (withheld or {}):
                left[n] = self.row_why.get(n, "refers-to-left") if n in self.refuse \
                    else (withheld or {}).get(n, "uses-framework")
            else:
                carried[n] = f"{BOOT}/{n.replace('.', '/')}.java"
        scratch.mkdir(parents=True)           # the real recarry makes its scratch folder and removes it
        scratch.rmdir()
        res = _result(carried, left)
        for n, ref in self.row_ref.items():
            if n in res.own.left:
                row = res.own.left[n]
                res.own.left[n] = LeftRow(row.kind, row.name, row.why, file=row.file, ref=ref)
        return SimpleNamespace(result=res, skeleton=[], boot_module="myShop-boot",
                               errors=list(self.recarry_errors))

    def deps(self) -> PortDeps:
        return PortDeps(recarry=self.recarry, port=self.port, ask=self.ask, signatures=lambda *a, **k: "")

    def _orch(self, max_llm: int):
        s = self
        budget = LoopBudget(max_llm_calls=max_llm, max_minutes=0)
        orch = SimpleNamespace(ws=self.ws, cfg=self.cfg, budget=budget, clock=time.monotonic,
                               _convert_view=self.view_root, _convert_rules=SimpleNamespace(),
                               _convert_options=SimpleNamespace(java_version="21", boot_version="4.1.0"),
                               removed=0, built=[])
        orch._tidy_stop_reason = lambda: s.stop()
        orch._framework_name = lambda: "Example"
        orch._port_llm = lambda: ChargingLLM(budget)

        def build(label):
            orch.built.append(label)
            res = s.builds.pop(0) if s.builds else ok_build("clean package")
            return res.ok, [res]

        def remove():
            orch.removed += 1
        orch._port_build = build
        orch._remove_port_view = remove
        return orch

    def run(self, report=None) -> PortOutcome:
        report = report or SimpleNamespace(project_name="shop", language="en",
                                           conversion=SimpleNamespace(commit=self.ws.head()))
        return run_port(self.orch, report, deps=self.deps())


def _err(path: str) -> BuildError:
    return compile_error(file=path, line=3)


def _fail(*paths: str):
    return bad_build(*[_err(p) for p in paths], goal="clean package")


def _left(out: PortOutcome) -> dict[str, str]:
    return {r["name"]: r["why"] for r in out.left}


def _tries(ws) -> list[dict]:
    return [e for e in journal_events(ws) if e.get("event") == "convert_port_try"]


F0, F1, F2 = "com.acme.F0", "com.acme.F1", "com.acme.F2"
F0_DEST = f"{BOOT}/com/acme/F0.java"


@pytest.fixture()
def pcfg(cfg):
    c = cfg.model_copy(deep=True)
    c.convert.port = True
    c.convert.carry_own = True
    return c


# ---------------------------------------------------------------- skips at the start


def test_a_dirty_tree_is_skipped_before_anything_is_asked(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    (s.ws.root / "stray.txt").write_text("x", encoding="utf-8")
    out = s.run()
    assert (out.status, out.reason) == ("skipped", "tree-dirty") and not s.ask.requests and s.orch.removed


def test_a_view_that_differs_from_the_stored_carry_is_skipped(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.first.own.carried["com.acme.B"] = f"{BOOT}/com/acme/B.java"
    out = s.run()
    assert (out.status, out.reason) == ("skipped", "view-differs") and not s.ask.requests


def test_the_port_key_of_the_stored_record_is_ignored_in_the_comparison(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    path = s.ws.run_dir / "convert" / cv.CARRY_FILE
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["port"] = {"status": "skipped"}
    path.write_text(json.dumps(rec), encoding="utf-8")
    s.answers[F0] = [ans()]
    assert s.run().status == "applied"


def test_a_carried_class_missing_from_the_tree_is_layout_changed(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    (s.ws.root / BOOT / "com/acme/A.java").unlink()
    s.ws.commit("gone")
    out = s.run()
    assert (out.status, out.reason) == ("skipped", "layout-changed") and not s.ask.requests


def test_a_first_recarry_with_errors_is_skipped(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.first_errors = ["recarry: ValueError"]
    out = s.run()
    assert (out.status, out.reason) == ("skipped", "recarry-failed")


def test_no_llm_client_is_skipped(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)

    def no_client():
        raise RuntimeError("no key")
    s.orch._port_llm = no_client
    out = s.run()
    assert (out.status, out.reason) == ("skipped", "no-llm") and s.orch.removed == 1


# ---------------------------------------------------------------- asking


def test_a_passing_first_build_applies_one_commit_with_exactly_the_written_paths(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.unlocked = ["com.acme.U"]
    s.answers[F0] = [ans(assumptions=["the session is open"], registration="an interceptor")]
    head0 = s.ws.head()
    out = s.run()
    assert out.status == "applied" and out.reason == "" and out.commit and out.commit != head0
    assert out.head0 == head0 and s.orch.built == ["port1"] and out.results and out.results[-1].ok
    files = s.ws._git("show", "--name-only", "--format=", out.commit).stdout.split()
    assert sorted(files) == sorted(s.applied[-1]) == sorted([F0_DEST, f"{BOOT}/com/acme/U.java"])
    assert s.ws._git("log", "-1", "--format=%s").stdout.strip() == cv.PORT_COMMIT and not s.ws.is_dirty()
    rows = {r["name"]: r for r in out.ported}
    assert rows[F0]["how"] == "ported" and rows[F0]["assumptions"] == ["the session is open"]
    assert rows[F0]["registration"] == "an interceptor" and rows["com.acme.U"]["how"] == "unchanged"
    assert out.counts["ported"] == 1 and out.counts["unlocked"] == 1 and out.counts["builds"] == 1
    assert out.counts["llm_calls"] == 1 and out.counts["asked"] == 1 and out.counts["candidates"] == 1
    assert out.final_result is not None and out.module == "myShop-boot" and s.orch.removed == 1
    req = s.ask.requests[0]
    assert req.path == "com/acme/F0.java" and req.mode == "port" and req.framework == "Example"
    assert req.target == {"java": "21", "boot": "4.1.0"} and "extends com.example.fw.Base" in req.source
    [t] = _tries(s.ws)
    assert t == {**t, "name": F0, "n": 1, "mode": "port", "status": "taken", "why": ""}
    assert out.counts["helpers"] == 0 and out.counts["renamed"] == 0 and out.counts["adapted"] == 0


def test_the_answer_checks_run_in_order_and_stop_at_the_first_failure(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(F0, F1, F2))
    s.answers = {F0: [ans("invalid", reason="two class files"), ans(text="BADPATH")],
                 F1: [ans(text="uses fw.Base"), ans(text="NOBEAN")],
                 F2: [ans(text="NOBEAN"), ans(text="class F2 {}")]}
    out = s.run()
    # F0: the format check fails, then the placement: neither reaches still_uses
    assert "still_uses:" + F0 not in s.port.calls and s.view.puts.count(F0) == 1
    assert _left(out)[F0] == "invalid-answer"
    # F1: still uses the framework, then a missing bean member: bean_mismatch only after still_uses passed
    assert _left(out)[F1] == "bean-mismatch"
    assert s.port.calls.index("still_uses:" + F1) < s.port.calls.index("bean_mismatch:" + F1)
    # F2: the second ask carries the problem and the previous files, and is taken
    second = [r for r in s.ask.requests if r.name == F2][1]
    assert second.problems == ("property size",) and second.previous == (PFile("x", "NOBEAN"),)
    assert out.status == "applied" and [r["name"] for r in out.ported] == [F2]
    assert [(t["name"], t["n"], t["status"], t["why"]) for t in _tries(s.ws)] == [
        (F0, 1, "invalid", "invalid-answer"), (F0, 2, "refused", "invalid-answer"),
        (F1, 1, "refused", "still-uses-framework"), (F1, 2, "refused", "bean-mismatch"),
        (F2, 1, "refused", "bean-mismatch"), (F2, 2, "taken", "")]


def test_a_class_is_asked_at_most_twice(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.answers[F0] = [ans("invalid"), ans("invalid"), ans()]
    out = s.run()
    assert len(s.ask.requests) == 2 and out.status == "nothing" and _left(out) == {F0: "invalid-answer"}
    assert s.orch.built == [] and out.counts["llm_calls"] == 2


def test_blocked_and_no_answer_end_the_class_without_a_second_ask(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(F0, F1))
    s.answers = {F0: [ans("blocked", reason="needs the framework's\nsession")], F1: [ans("llm-error")]}
    out = s.run()
    assert len(s.ask.requests) == 2 and out.status == "nothing"
    assert {r["name"]: (r["why"], r["note"]) for r in out.left} == {
        F0: ("blocked", "needs the framework's\nsession"), F1: ("no-answer", "")}


def test_a_class_that_refers_to_a_class_not_ported_is_not_asked(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(F0, F1))
    s.cands[1].refs = (F0,)
    s.answers = {F0: [ans("blocked", reason="r")]}
    out = s.run()
    assert [r.name for r in s.ask.requests] == [F0]
    assert {r["name"]: (r["why"], r["note"]) for r in out.left}[F1] == ("needs-left-class", F0)


def test_the_class_cap_and_the_size_cap_leave_classes_unasked(tmp_path, pcfg):
    pcfg.convert.port_max_classes = 1
    pcfg.convert.port_max_source_kb = 1
    s = Scenario(tmp_path, pcfg, names=(F0, F1))
    s.cands[0].size = 2048
    out = s.run()
    assert _left(out) == {F0: "not-asked-size", F1: "not-asked-cap"} and not s.ask.requests


def test_an_undecodable_source_is_not_asked(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    (s.view_root / s.cands[0].file).write_bytes(b"\xff\xfe\x80\x81\xc3")
    assert _left(s.run()) == {F0: "not-asked-unreadable"} and not s.ask.requests


def test_a_stop_reason_leaves_this_and_every_later_class_unasked(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(F0, F1, F2))
    calls = {"n": 0}

    def stop():
        calls["n"] += 1
        return "time-budget" if calls["n"] > 2 else ""
    s.stop = stop
    s.answers = {F0: [ans()]}
    out = s.run()
    assert _left(out)[F1] == "not-asked-time" and _left(out)[F2] == "not-asked-time"
    # F0 was taken before the budget ran out: the build is not started, the step is rolled back
    assert (out.status, out.reason) == ("rolled-back", "time-budget") and s.orch.built == []
    assert _left(out)[F0] == "rolled-back"


def test_an_exhausted_llm_budget_leaves_the_rest_unasked(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(F0, F1), max_llm=1)
    s.answers = {F0: [ans("blocked", reason="r")]}
    out = s.run()
    assert len(s.ask.requests) == 1 and _left(out)[F1] == "not-asked-budget"


# ---------------------------------------------------------------- recompute, builds, roll back


def test_a_ported_class_the_recomputed_carry_does_not_carry_is_dropped_without_a_build(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.refuse = {F0}
    s.answers[F0] = [ans()]
    out = s.run()
    assert out.status == "nothing" and _left(out) == {F0: "needs-left-class"} and s.orch.built == []


def test_a_failing_build_with_a_clear_blame_asks_again_with_the_errors(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.answers[F0] = [ans(text="first"), ans(text="second")]
    s.builds = [_fail(F0_DEST)]
    head0 = s.ws.head()
    out = s.run()
    assert out.status == "applied" and s.orch.built == ["port1", "port2"]
    second = s.ask.requests[1]
    assert second.mode == "port" and F0_DEST in second.problems[0] and "cannot find symbol" in second.problems[0]
    assert (s.ws.root / F0_DEST).read_text(encoding="utf-8") == "second"
    assert s.ws._git("rev-list", "--count", f"{head0}..HEAD").stdout.strip() == "1"     # the first try is gone


def test_a_failing_build_without_a_clear_blame_rolls_back_and_runs_the_base_build(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.answers[F0] = [ans()]
    s.builds = [_fail("pom.xml")]
    head0 = s.ws.head()
    out = s.run()
    assert (out.status, out.reason) == ("rolled-back", "build-unclear") and s.orch.built == ["port1", "port-base"]
    assert s.ws.head() == head0 and not s.ws.is_dirty() and not (s.ws.root / F0_DEST).exists()
    assert _left(out) == {F0: "rolled-back"} and out.ported == [] and out.commit == ""


def test_three_failing_builds_roll_back(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(F0, F1))
    f1_dest = f"{BOOT}/com/acme/F1.java"
    s.answers = {F0: [ans(), ans()], F1: [ans()]}
    s.builds = [_fail(F0_DEST), _fail(F0_DEST), _fail(f1_dest)]
    out = s.run()
    assert (out.status, out.reason) == ("rolled-back", "build-failed")
    assert s.orch.built == ["port1", "port2", "port3", "port-base"] and out.counts["builds"] == 3
    assert _left(out)[F0] == "build-failed" and _left(out)[F1] == "rolled-back"


def test_a_collision_withholds_the_class_and_recomputes_without_a_build(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(F0, F1))
    s.answers = {F0: [ans()], F1: [ans()]}
    s.collide = {F0}
    out = s.run()
    assert out.status == "applied" and _left(out)[F0] == "collision" and s.orch.built == ["port1"]
    assert s.recarries[-1] == {F0: "collision"} and [r["name"] for r in out.ported] == [F1]


def test_a_stop_request_before_the_build_rolls_back(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.answers[F0] = [ans()]
    seen = {"n": 0}

    def stop():
        seen["n"] += 1
        return "stopped" if seen["n"] >= 3 else ""      # two checks come before the ask
    s.stop = stop
    head0 = s.ws.head()
    out = s.run()
    assert (out.status, out.reason) == ("rolled-back", "stopped") and s.orch.built == []
    assert s.ws.head() == head0 and not s.ws.is_dirty()


@pytest.mark.parametrize("where", ["apply", "still_uses"])
def test_an_exception_inside_rolls_back_and_is_never_raised(tmp_path, pcfg, where):
    s = Scenario(tmp_path, pcfg)
    s.answers[F0] = [ans()]
    s.raise_in = where
    head0 = s.ws.head()
    out = s.run()
    assert (out.status, out.reason) == ("rolled-back", "apply-failed") and s.ws.head() == head0
    assert not s.ws.is_dirty() and s.orch.removed == 1


def test_a_failing_recompute_rolls_back(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.answers[F0] = [ans()]
    s.recarry_errors = ["boom"]
    out = s.run()
    assert (out.status, out.reason) == ("rolled-back", "recarry-failed")


def test_a_roll_back_that_cannot_be_completed_is_unconfirmed(tmp_path, pcfg, monkeypatch):
    s = Scenario(tmp_path, pcfg)
    s.answers[F0] = [ans()]
    s.builds = [_fail("pom.xml")]
    monkeypatch.setattr(s.ws, "revert_to", lambda sha: None)
    out = s.run()
    assert (out.status, out.reason) == ("unconfirmed", "rollback-failed") and out.head0
    assert s.orch.built == ["port1"]                    # no confirming build on an unknown tree
    assert s.orch.removed == 1


def test_a_keyboard_interrupt_is_rolled_back_and_raised_again(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.answers[F0] = [ans()]

    def build(label):
        raise KeyboardInterrupt
    s.orch._port_build = build
    head0 = s.ws.head()
    with pytest.raises(KeyboardInterrupt):
        s.run()
    assert s.ws.head() == head0 and not s.ws.is_dirty() and s.orch.removed == 1


def test_the_llm_text_never_reaches_the_journal(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(F0, F1))
    s.answers = {F0: [ans(assumptions=["SECRET-ASSUMPTION"], registration="SECRET-REG")],
                 F1: [ans("blocked", reason="SECRET-REASON")]}
    s.run()
    text = s.ws.journal_path.read_text(encoding="utf-8")
    assert "SECRET" not in text


def test_a_blamed_class_that_only_became_carriable_is_asked_in_mode_adapt(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    u = "com.acme.U"
    (s.view_root / "src/com/acme/U.java").write_text("package com.acme;\nclass U {}\n", encoding="utf-8")
    s.port.class_target = lambda view, first, name: Cand(name, "src/com/acme/U.java", framework_types=())
    s.unlocked = [u]
    s.answers = {F0: [ans()], u: [ans(text="class U { fixed }")]}
    s.builds = [_fail(f"{BOOT}/com/acme/U.java")]
    out = s.run()
    assert out.status == "applied" and s.orch.built == ["port1", "port2"]
    adapt = [r for r in s.ask.requests if r.name == u][0]
    assert adapt.mode == "adapt" and adapt.signatures == "" and "cannot find symbol" in adapt.problems[0]


def test_a_blamed_class_without_a_source_to_adapt_is_withheld_as_port_failed(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    u = "com.acme.U"
    s.unlocked = [u]
    s.answers = {F0: [ans()]}
    s.builds = [_fail(f"{BOOT}/com/acme/U.java")]
    out = s.run()
    assert out.status == "applied" and _left(out)[u] == "build-failed"
    assert s.recarries[-1] == {u: "port-failed"} and [r["name"] for r in out.ported] == [F0]


def test_a_not_sent_answer_is_not_asked_and_not_counted(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.answers[F0] = [ans("not-sent"), ans()]
    out = s.run()
    assert _left(out) == {F0: "not-asked-unreadable"} and len(s.ask.requests) == 1
    assert out.counts["asked"] == 0 and out.counts["llm_calls"] == 0 and s.orch.budget.llm_calls == 0


# ---------------------------------------------------------------- fixes after the first review


def test_the_re_ask_after_a_failed_build_sends_the_as_is_source_and_the_answer_as_previous(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.answers[F0] = [ans(text="package com.acme;\nclass F0 { v1 }\n"), ans(text="class F0 { v2 }")]
    s.builds = [_fail(F0_DEST)]
    out = s.run()
    assert out.status == "applied"
    first, second = s.ask.requests
    assert first.previous == () and "extends com.example.fw.Base" in first.source
    assert second.mode == "port" and "extends com.example.fw.Base" in second.source and "v1" not in second.source
    assert second.previous == (PFile("com/acme/F0.java", "package com.acme;\nclass F0 { v1 }\n"),)
    assert F0_DEST in second.problems[0] and "cannot find symbol" in second.problems[0]


def test_a_view_that_cannot_be_put_back_ends_through_the_roll_back(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(F0, F1))
    s.answers = {F0: [ans(text="uses fw.Base")], F1: [ans()]}
    s.port._view_hook = None
    real = s.port._view

    def view(root, first):
        v = real(root, first)
        v.drop_fail = {F0}
        return v
    s.port.View = view
    out = s.run()
    assert (out.status, out.reason) == ("rolled-back", "apply-failed") and s.orch.built == []
    assert [r.name for r in s.ask.requests] == [F0]          # nothing goes on after a half view


@pytest.mark.parametrize("empty", [False, True])
def test_a_plan_with_problems_rolls_back_before_apply(tmp_path, pcfg, empty):
    s = Scenario(tmp_path, pcfg)
    s.answers[F0] = [ans()]
    s.plan_problems = ["com.acme.A: no longer carried at myShop-boot/src/main/java/com/acme/A.java"]
    s.plan_empty = empty
    out = s.run()
    assert (out.status, out.reason) == ("rolled-back", "recarry-failed") and "apply" not in s.port.calls


@pytest.mark.parametrize("row_why, why, note", [
    ("refers-to-left", "needs-left-class", "com.acme.F0"), ("collision", "collision", "com.acme.F0"),
    ("duplicate", "invalid-answer", "duplicate")])
def test_the_recompute_labels_a_dropped_class_by_its_row(tmp_path, pcfg, row_why, why, note):
    s = Scenario(tmp_path, pcfg)
    s.refuse = {F0}
    s.row_why = {F0: row_why}
    s.answers[F0] = [ans()]
    out = s.run()
    assert out.status == "nothing" and out.left == [{"name": F0, "why": why, "note": note}]


@pytest.mark.parametrize("data, expected", [({"annotation_mapping": "@Service -> @Component"},
                                              "@Service -> @Component"), ({"annotation_mapping": {"a": 1}}, ""),
                                             ({}, "")])
def test_the_guide_mapping_is_read_from_the_rules_data(tmp_path, pcfg, data, expected):
    s = Scenario(tmp_path, pcfg)
    s.orch._convert_rules = SimpleNamespace(name="Example", data=data)
    s.answers[F0] = [ans()]
    s.run()
    assert s.ask.requests[0].mapping == expected


def test_every_left_why_and_reason_of_the_step_is_declared(tmp_path, pcfg):
    from sbmig.loop import port_step
    assert set(port_step.REASONS) >= {"stopped", "time-budget"}
    s = Scenario(tmp_path, pcfg, names=(F0, F1))
    s.answers = {F0: [ans("blocked", reason="r")], F1: [ans()]}
    s.builds = [_fail("pom.xml")]
    out = s.run()
    assert out.reason in port_step.REASONS and {r["why"] for r in out.left} <= set(port_step.LEFT_WHYS)


# ---------------------------------------------------------------- a real workspace and ignored paths

FB = "com.acme.build.F0"
FB_DEST = f"{BOOT}/com/acme/build/F0.java"


def test_a_collision_leaves_the_tree_clean_at_head0_also_under_an_ignored_path(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(FB, F1), ignore="build/")
    s.answers = {FB: [ans()], F1: [ans()]}
    s.collide = {F1}
    head0 = s.ws.head()
    seen = {}

    def hook(n):
        if n == 3:                          # the recompute right after the collision
            seen.update(file=(s.ws.root / FB_DEST).exists(), head=s.ws.head() == head0, dirty=s.ws.is_dirty())
            s.raise_in = "apply"            # end the step there: the roll-back path
    s.on_recarry = hook
    out = s.run()
    assert seen == {"file": False, "head": True, "dirty": False}
    assert (out.status, out.reason) == ("rolled-back", "apply-failed") and not (s.ws.root / FB_DEST).exists()


def test_an_exception_between_apply_and_the_commit_leaves_no_ignored_file(tmp_path, pcfg, monkeypatch):
    s = Scenario(tmp_path, pcfg, names=(FB,), ignore="build/")
    s.answers = {FB: [ans()]}

    def commit(*a, **k):
        raise RuntimeError("no commit")
    monkeypatch.setattr(s.ws, "commit", commit)
    out = s.run()
    assert (out.status, out.reason) == ("rolled-back", "commit-failed")
    assert s.applied and not any((s.ws.root / w).exists() for w in s.applied[-1])


def test_a_roll_back_after_the_commit_leaves_no_ignored_file(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(FB,), ignore="build/")
    s.answers = {FB: [ans()]}
    s.builds = [_fail("pom.xml")]
    head0 = s.ws.head()
    out = s.run()
    assert (out.status, out.reason) == ("rolled-back", "build-unclear") and s.ws.head() == head0
    assert not any((s.ws.root / w).exists() for w in s.applied[-1]) and not s.ws.is_dirty()


def test_a_file_that_existed_before_apply_is_never_removed(tmp_path, pcfg):
    from sbmig.loop.port_step import _Step
    s = Scenario(tmp_path, pcfg, names=(FB,), ignore="build/")
    kept = s.ws.root / FB_DEST
    kept.parent.mkdir(parents=True)
    kept.write_text("a file of the project\n", encoding="utf-8")
    step = _Step(s.orch, SimpleNamespace(conversion=SimpleNamespace(commit="")), s.deps(), PortOutcome())
    plan = SimpleNamespace(classes=[SimpleNamespace(dest=FB_DEST, helpers=[])], context=[], app_path="",
                           yml_path="")
    assert step._existing(plan) == {FB_DEST}


def test_the_baseline_is_the_bytes_at_the_conversion_commit(tmp_path, pcfg):
    from sbmig.loop.port_step import _Step
    s = Scenario(tmp_path, pcfg)
    sha = s.ws.head()
    (s.ws.root / "pom.xml").write_text("<project>changed</project>\n", encoding="utf-8")
    s.ws.commit("later")
    step = _Step(s.orch, SimpleNamespace(conversion=SimpleNamespace(commit=sha)), s.deps(), PortOutcome())
    assert step._baseline("pom.xml") == b"<project/>\n" and step._baseline("nothing/here.xml") is None


def test_the_try_journal_says_what_the_step_did_and_the_counts_split_the_brought_in_classes(tmp_path, pcfg):
    from sbmig.loop import port_step
    s = Scenario(tmp_path, pcfg, names=(F0, F1, F2))
    s.unlocked = ["com.acme.U"]
    s.answers = {F0: [ans("blocked", reason="r")], F1: [ans("llm-error")], F2: [ans("invalid"), ans()]}
    out = s.run()
    rows = [(t["name"], t["status"], t["why"]) for t in _tries(s.ws)]
    assert rows == [(F0, "blocked", "blocked"), (F1, "llm-error", "no-answer"), (F2, "invalid", "invalid-answer"),
                    (F2, "taken", "")]
    assert {r[1] for r in rows} <= set(port_step.TRY_STATUSES)
    assert out.status == "applied" and out.counts["unlocked"] == 1 and out.counts["renamed"] == 0
    assert set(out.counts) == set(cv.PORT_COUNT_KEYS)


# ---------------------------------------------------------------- review findings


def test_candidates_that_refer_to_each_other_are_both_ported(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(F0, F1))
    s.answers = {F0: [ans(text=f"class F0 {{ uses:{F1} }}")], F1: [ans(text=f"class F1 {{ uses:{F0} }}")]}
    out = s.run()
    assert out.status == "applied" and sorted(r["name"] for r in out.ported) == [F0, F1]
    assert len(s.ask.requests) == 2 and s.port.waiting[0] == (F0, (F1,)) and s.port.waiting[1] == (F1, ())


def test_a_candidate_whose_partner_is_blocked_ends_needs_left_class(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(F0, F1))
    s.answers = {F0: [ans(text=f"class F0 {{ uses:{F1} }}")], F1: [ans("blocked", reason="r")]}
    s.refuse, s.row_why, s.row_ref = {F0}, {F0: "refers-to-left"}, {F0: F1}
    out = s.run()
    assert out.status == "nothing" and {r["name"]: (r["why"], r["note"]) for r in out.left} == {
        F0: ("needs-left-class", F1), F1: ("blocked", "r")}
    assert len(s.ask.requests) == 2


def test_after_a_failed_build_nothing_waits(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(F0, F1))
    s.answers = {F0: [ans(), ans(text="class F0 { v2 }")], F1: [ans()]}
    s.builds = [_fail(F0_DEST)]
    out = s.run()
    assert out.status == "applied" and s.port.waiting[-1] == (F0, ())


def test_the_second_ask_says_what_to_change(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(F0,))
    s.answers = {F0: [ans(text="uses fw.Base and uses:com.acme.Gone"), ans()]}
    s.run()
    problems = s.ask.requests[1].problems[0]
    assert "still refers to the framework type com.example.fw.Base: remove the use" in problems
    assert ("refers to the class com.acme.Gone, which is not part of the result and will not be: remove the "
            "reference, or answer blocked when the class makes no sense without it") in problems
    assert problems.strip() != "com.example.fw.Base"


@pytest.mark.parametrize("reason, why", [("masked-source", "not-asked-masked"), ("unreadable", "not-asked-unreadable")])
def test_a_masked_source_is_named_as_such(tmp_path, pcfg, reason, why):
    s = Scenario(tmp_path, pcfg)
    s.answers[F0] = [ans("not-sent", reason=reason)]
    out = s.run()
    assert _left(out) == {F0: why} and out.counts["llm_calls"] == 0 and out.counts["asked"] == 0


def test_a_roll_back_after_the_last_build_leaves_no_trace_of_an_applied_port(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(F0, F1))
    s.answers = {F0: [ans()], F1: [ans()]}
    s.raise_in = "final_result"
    out = s.run()
    assert (out.status, out.reason) == ("rolled-back", "apply-failed")
    assert out.commit == "" and out.ported == [] and out.results == [] and out.final_result is None
    for k in ("ported", "unlocked", "beans", "context_files", "helpers", "renamed", "adapted"):
        assert out.counts[k] == 0, k


def test_finish_clears_the_applied_fields_for_any_other_status(tmp_path, pcfg):
    from sbmig.loop.port_step import _Step
    s = Scenario(tmp_path, pcfg)
    out = PortOutcome(commit="abc", ported=[{"name": F0}], results=[ok_build()], final_result=object())
    step = _Step(s.orch, SimpleNamespace(conversion=SimpleNamespace(commit="")), s.deps(), out)
    step._finish("rolled-back", "build-failed")
    assert (out.commit, out.ported, out.results, out.final_result) == ("", [], [], None)


@pytest.mark.parametrize("stop", ["stopped", "time-budget"])
def test_a_stop_before_the_first_ask_is_the_reason_of_nothing(tmp_path, pcfg, stop):
    s = Scenario(tmp_path, pcfg)
    s.stop = lambda: stop
    out = s.run()
    assert (out.status, out.reason) == ("nothing", stop) and not s.ask.requests


def test_an_exception_inside_the_port_build_is_build_failed(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.answers[F0] = [ans()]

    def build(label):
        if label == "port-base":
            return True, [ok_build()]
        raise RuntimeError("mvn died")
    s.orch._port_build = build
    out = s.run()
    assert (out.status, out.reason) == ("rolled-back", "build-failed")


def test_a_build_error_without_a_file_is_not_blamed_on_a_class(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.answers[F0] = [ans(), ans()]
    s.builds = [bad_build(compile_error(file=F0_DEST), compile_error(file=None, msg="plugin failed"),
                          goal="clean package")]
    out = s.run()
    assert (out.status, out.reason) == ("rolled-back", "build-unclear") and len(s.ask.requests) == 1
    assert s.orch.built == ["port1", "port-base"]


@pytest.mark.parametrize("case", ["applied", "exception", "kept"])
def test_the_empty_port_folder_is_removed_at_the_end(tmp_path, pcfg, case):
    s = Scenario(tmp_path, pcfg)
    s.answers[F0] = [ans()]
    folder = s.ws.run_dir / "convert" / "port"
    if case == "exception":
        s.raise_in = "apply"
    if case == "kept":
        folder.mkdir(parents=True)
        (folder / "keep.txt").write_text("x", encoding="utf-8")
    s.run()
    assert folder.exists() == (case == "kept") and (s.ws.run_dir / "convert").is_dir()


# ---------------------------------------------------------------- source path, roll-back reasons, applied line


def test_a_rewritten_class_row_holds_its_as_is_path_and_a_brought_in_class_the_plan_source(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.unlocked = ["com.acme.U"]
    s.answers[F0] = [ans()]
    real = s.port.plan

    def plan(view, first, now, ported):
        p = real(view, first, now, ported)
        for c in p.classes:
            if c.name == "com.acme.U":
                c.source = "src/com/acme/U.java"
        return p
    s.port.plan = plan
    out = s.run()
    rows = {r["name"]: r for r in out.ported}
    assert rows[F0]["source"] == "src/com/acme/F0.java" and rows["com.acme.U"]["source"] == "src/com/acme/U.java"
    info = cv.ConversionInfo(converted=True)
    cv.apply_port(info, out)
    assert [r["source"] for r in info.ported] == ["src/com/acme/F0.java", "src/com/acme/U.java"]
    assert [r["source"] for r in cv.port_record(out)["ported"]] == ["src/com/acme/F0.java", "src/com/acme/U.java"]


def test_a_brought_in_class_without_a_known_source_has_an_empty_one(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.unlocked = ["com.acme.U"]
    s.answers[F0] = [ans()]
    out = s.run()
    assert {r["name"]: r["source"] for r in out.ported}["com.acme.U"] == ""


@pytest.mark.parametrize("value", ["/srv/app/src/F0.java", "src/../../etc/x.java", "src\\com\\F0.java",
                                   "C:/work/F0.java", "src//F0.java", None])
def test_a_hostile_source_is_written_empty(value):
    assert cv.port_source(value) == ""
    info = cv.ConversionInfo(converted=True)
    cv.apply_port(info, PortOutcome(status="applied", ported=[{"name": F0, "source": value}]))
    assert info.ported[0]["source"] == ""


def test_a_plain_relative_source_is_kept():
    assert cv.port_source("src/main/java/com/acme/F0.java") == "src/main/java/com/acme/F0.java"


def test_a_third_failed_build_with_a_clear_blame_is_build_failed_and_not_clear_wins(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg, names=(F0, F1))
    f1 = f"{BOOT}/com/acme/F1.java"
    s.answers = {F0: [ans(), ans()], F1: [ans()]}
    s.builds = [_fail(F0_DEST), _fail(F0_DEST), _fail(f1, "pom.xml")]
    out = s.run()
    assert (out.status, out.reason) == ("rolled-back", "build-unclear") and out.counts["builds"] == 3


def test_a_roll_back_lists_a_class_that_came_in_without_a_rewrite(tmp_path, pcfg):
    s = Scenario(tmp_path, pcfg)
    s.unlocked = ["com.acme.U"]
    s.answers[F0] = [ans()]
    s.builds = [_fail("pom.xml")]
    out = s.run()
    assert (out.status, out.reason) == ("rolled-back", "build-unclear")
    assert _left(out) == {F0: "rolled-back", "com.acme.U": "rolled-back"}


def test_the_applied_line_leaves_out_zero_more_classes():
    alone = cv.port_applied_line(PortOutcome(counts={"ported": 2, "unlocked": 0}), "deskApp-boot")
    assert alone == cv.PORT_APPLIED_ALONE_LINE.format(n=2, module="deskApp-boot") and "0 more" not in alone
    assert alone == ('framework conversion: 2 class(es) that used the framework were rewritten by the LLM and brought '
                     'into deskApp-boot; the application was not started: check each class listed under "Classes '
                     'rewritten from the framework"')
    more = cv.port_applied_line(PortOutcome(counts={"ported": 2, "unlocked": 1}), "deskApp-boot")
    assert more == cv.PORT_APPLIED_LINE.format(n=2, m=1, module="deskApp-boot")
