"""The port step asks both framework readers with the type names behind an import as written (docs/INTERFACES.md
"v2.1z-dx" part 4b): `PortDeps.types` is called once per class with the class source, the run's jars and the
step's cache; `_signatures` and `_members` both receive its result. Without a resolver, without a jar or when it
raises, the names go to the readers as given. Fakes only."""
from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

from sbmig.loop import port_step
from sbmig.loop.port_step import PortDeps

from .test_port_step import F0, ans, pcfg  # noqa: F401 - pcfg is a fixture
from .test_port_step import Scenario
from .test_port_step_members import Members, ReqM
from .test_port_step_unread import Javap

F1 = "com.acme.F1"
AS_WRITTEN = ("com.example.fw.util.FwParamUtil.PARAM_DELIMS", "com.example.fw.util.*")
RESOLVED = ("com.example.fw.util.FwParamUtil", "com.example.fw.util.FwText")


class Resolver:
    """A scripted `resolve_types`: records every call, answers `answer` (or raises `error`)."""

    def __init__(self, answer=RESOLVED, error: Exception | None = None):
        self.answer, self.error = answer, error
        self.calls: list[dict] = []

    def __call__(self, jars, types, source="", **kw):
        self.calls.append({"jars": list(jars), "types": list(types), "source": source, **kw})
        if self.error is not None:
            raise self.error
        return self.answer


def _scenario(tmp_path, cfg, *, resolver=None, jars=("fw.jar",), names=(F0,), types=AS_WRITTEN, with_types=True):
    s = Scenario(tmp_path, cfg, names=names)
    s.ask.PortRequest = ReqM
    for c in s.cands:
        c.framework_types = types
    s.port.framework_jars = lambda first: [Path(j) for j in jars]
    s.sig_calls = []
    s.members = Members()

    def signatures(java_home, jar_list, type_list):
        s.sig_calls.append(list(type_list))
        return "sig"
    extra = {"types": resolver} if with_types else {}
    s.deps = lambda: PortDeps(recarry=s.recarry, port=s.port, ask=s.ask, signatures=signatures, members=s.members,
                              javap=Javap(True), **extra)
    for n in names:
        s.answers[n] = [ans()]
    return s


def test_both_readers_receive_the_resolved_names(tmp_path, pcfg):
    r = Resolver()
    s = _scenario(tmp_path, pcfg, resolver=r)
    s.run()
    assert s.sig_calls == [list(RESOLVED)]
    [m] = s.members.calls
    assert m["types"] == list(RESOLVED)
    # the question still names the imports as written
    assert s.ask.requests[0].framework_types == AS_WRITTEN


def test_the_resolver_is_called_once_per_class_with_the_source_jars_and_the_run_cache(tmp_path, pcfg):
    r = Resolver()
    s = _scenario(tmp_path, pcfg, resolver=r, names=(F0, F1))
    s.answers[F0] = [ans("invalid", reason="bad"), ans()]          # two asks of F0
    s.run()
    assert [c["types"] for c in r.calls] == [list(AS_WRITTEN), list(AS_WRITTEN)]
    assert len(s.ask.requests) == 3
    for c in r.calls:
        assert c["jars"] == [Path("fw.jar")] and "extends com.example.fw.Base" in c["source"]
    assert r.calls[0]["cache"] is r.calls[1]["cache"] is s.members.calls[0]["cache"]


def test_a_raising_resolver_gives_the_names_as_given(tmp_path, pcfg, caplog):
    s = _scenario(tmp_path, pcfg, resolver=Resolver(error=RuntimeError("boom")))
    with caplog.at_level(logging.INFO, logger="sbmig.loop.port_step"):
        out = s.run()
    assert out.status == "applied"
    assert s.sig_calls == [list(AS_WRITTEN)] and s.members.calls[0]["types"] == list(AS_WRITTEN)


def test_an_empty_answer_gives_the_names_as_given(tmp_path, pcfg):
    s = _scenario(tmp_path, pcfg, resolver=Resolver(answer=()))
    s.run()
    assert s.sig_calls == [list(AS_WRITTEN)]


def test_without_a_resolver_nothing_changes(tmp_path, pcfg):
    s = _scenario(tmp_path, pcfg, with_types=False)
    s.run()
    assert s.sig_calls == [list(AS_WRITTEN)] and s.members.calls[0]["types"] == list(AS_WRITTEN)


def test_without_a_jar_the_resolver_is_not_called(tmp_path, pcfg):
    r = Resolver()
    s = _scenario(tmp_path, pcfg, resolver=r, jars=())
    out = s.run()
    assert r.calls == [] and out.facts_unread == "no-jar"


def test_class_names_alone_reach_the_readers_as_today(tmp_path, pcfg):
    names = ("com.example.fw.Base",)
    r = Resolver(answer=names)                   # the real resolver answers a class name with itself
    s = _scenario(tmp_path, pcfg, resolver=r, types=names)
    s.run()
    assert s.sig_calls == [list(names)] and s.members.calls[0]["types"] == list(names)


def test_the_unread_note_and_the_log_lines_keep_the_names_as_given(tmp_path, pcfg, caplog):
    s = _scenario(tmp_path, pcfg, resolver=Resolver())
    with caplog.at_level(logging.INFO, logger="sbmig.loop.port_step"):
        out = s.run()
    lines = [x.getMessage() for x in caplog.records if x.getMessage().startswith("framework port: framework jars")]
    assert lines == ["framework port: framework jars on disk=1 javap=found"] and out.facts_unread == ""


def test_the_adapt_mode_calls_no_resolver(tmp_path, pcfg):
    r = Resolver()
    s = _scenario(tmp_path, pcfg, resolver=r)
    step = port_step._Step(s.orch, SimpleNamespace(language="en"), s.deps(), port_step.PortOutcome())
    step.first = s.first
    step.view = SimpleNamespace(ported=lambda: {})
    step._request(s.cands[0], "adapt", "class F0 {}", None, ())
    assert r.calls == [] and s.sig_calls == [] and s.members.calls == []
    step._request(s.cands[0], "port", "class F0 {}", None, ())
    assert len(r.calls) == 1 and r.calls[0]["source"] == "class F0 {}"


def test_load_deps_takes_resolve_types_when_the_module_has_it():
    import sbmig.port.members as members
    deps = port_step.load_deps()
    assert deps.types is getattr(members, "resolve_types", None)


# ---------------------------------------------------------------- own= : the class's own package


def test_the_resolver_receives_the_names_beside_the_as_is_file(tmp_path, pcfg):
    r = Resolver()
    s = _scenario(tmp_path, pcfg, resolver=r, names=(F0, F1))
    folder = s.view_root / "src/com/acme"
    (folder / "FwParamUtil.java").write_text("package com.acme;\nclass FwParamUtil {}\n", encoding="utf-8")
    (folder / "notes.txt").write_text("x", encoding="utf-8")
    (folder / "sub").mkdir()
    (folder / "sub" / "Deep.java").write_text("package com.acme.sub;\n", encoding="utf-8")
    s.run()
    assert [c["own"] for c in r.calls] == [("F0", "F1", "FwParamUtil")] * 2


def test_a_helper_file_an_answer_added_is_not_an_own_name(tmp_path, pcfg):
    r = Resolver()
    s = _scenario(tmp_path, pcfg, resolver=r)
    step = port_step._Step(s.orch, SimpleNamespace(language="en"), s.deps(), port_step.PortOutcome())
    (s.view_root / "src/com/acme/F0Support.java").write_text("package com.acme;\n", encoding="utf-8")
    step.view = SimpleNamespace(ported=lambda: {F0: ["src/com/acme/F0.java", "src/com/acme/F0Support.java"]})
    assert step._own_names(s.cands[0]) == ("F0",)


def test_a_resolver_without_the_keyword_is_called_without_it(tmp_path, pcfg):
    calls = []

    def no_own(jars, types, source="", *, timeout_s=5.0, cache=None):
        calls.append((list(types), source, cache))
        return RESOLVED
    s = _scenario(tmp_path, pcfg, resolver=no_own)
    s.run()
    assert len(calls) == 1 and isinstance(calls[0][2], dict) and s.sig_calls == [list(RESOLVED)]


def test_a_missing_or_unreadable_folder_gives_no_names(tmp_path, pcfg):
    s = _scenario(tmp_path, pcfg, resolver=Resolver())
    step = port_step._Step(s.orch, SimpleNamespace(language="en"), s.deps(), port_step.PortOutcome())
    step.view = SimpleNamespace(ported=lambda: {})
    assert step._own_names(SimpleNamespace(name="x.Y", file="src/no/such/Y.java")) == ()
    (s.view_root / "src/link").symlink_to(s.view_root / "src/com/acme", target_is_directory=True)
    assert step._own_names(SimpleNamespace(name="x.Y", file="src/link/Y.java")) == ()
    (s.view_root / "src/file.java").write_text("x", encoding="utf-8")
    assert step._own_names(SimpleNamespace(name="x.Y", file="src/file.java/Y.java")) == ()


def test_the_own_names_are_capped(tmp_path, pcfg, monkeypatch):
    monkeypatch.setattr(port_step, "OWN_NAMES_CAP", 3)
    s = _scenario(tmp_path, pcfg, resolver=Resolver())
    for i in range(10):
        (s.view_root / f"src/com/acme/C{i}.java").write_text("package com.acme;\n", encoding="utf-8")
    step = port_step._Step(s.orch, SimpleNamespace(language="en"), s.deps(), port_step.PortOutcome())
    step.view = SimpleNamespace(ported=lambda: {})
    assert len(step._own_names(s.cands[0])) == 3


def test_the_adapt_mode_still_lists_nothing(tmp_path, pcfg, monkeypatch):
    seen = []
    monkeypatch.setattr(port_step._Step, "_own_names", lambda self, cand: seen.append(cand) or ())
    r = Resolver()
    s = _scenario(tmp_path, pcfg, resolver=r)
    step = port_step._Step(s.orch, SimpleNamespace(language="en"), s.deps(), port_step.PortOutcome())
    step.first = s.first
    step.view = SimpleNamespace(ported=lambda: {})
    step._request(s.cands[0], "adapt", "class F0 {}", None, ())
    assert r.calls == [] and seen == []


def test_a_class_of_the_package_known_only_to_the_carry_reaches_the_resolver(tmp_path, pcfg):
    r = Resolver()
    s = _scenario(tmp_path, pcfg, resolver=r)
    asked = []

    def own_names(first, package):
        asked.append((first, package))
        return ("Split", "F0")
    s.port.own_names = own_names
    s.run()
    [(first, package)] = asked
    assert first.result is s.first and package == "com.acme"      # the step's first carry, the class's package
    assert not (s.view_root / "src/com/acme/Split.java").exists()
    assert r.calls[0]["own"] == ("F0", "Split")


def test_a_port_module_without_own_names_changes_nothing(tmp_path, pcfg):
    r = Resolver()
    s = _scenario(tmp_path, pcfg, resolver=r)
    assert not hasattr(s.port, "own_names")
    s.run()
    assert r.calls[0]["own"] == ("F0",)


def test_a_raising_own_names_keeps_the_folder_listing(tmp_path, pcfg):
    r = Resolver()
    s = _scenario(tmp_path, pcfg, resolver=r)
    s.port.own_names = lambda first, package: (_ for _ in ()).throw(RuntimeError("carry"))
    s.run()
    assert r.calls[0]["own"] == ("F0",)


def test_a_missing_folder_keeps_the_carry_names(tmp_path, pcfg):
    s = _scenario(tmp_path, pcfg, resolver=Resolver())
    s.port.own_names = lambda first, package: ("Split",) if package == "no.such" else ()
    step = port_step._Step(s.orch, SimpleNamespace(language="en"), s.deps(), port_step.PortOutcome())
    step.view = SimpleNamespace(ported=lambda: {})
    assert step._own_names(SimpleNamespace(name="no.such.Y", file="src/no/such/Y.java")) == ("Split",)
