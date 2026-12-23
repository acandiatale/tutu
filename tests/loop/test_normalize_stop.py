"""v2.1z-fc: a module builds from folders outside itself and those files could not be moved into it. The run stops at
the end of planning (`normalize.on_failure: stop`, the default): one abort reason, no recipe, no restructure, no build,
no LLM call, no chained remediation. `continue` goes on with the layout as uploaded, and so does an ordinary run that keeps
the project's directories (Spring Boot as-is): its outside folders go on working. A step with nothing to move says
why in one log line and one journal line and never stops."""
from __future__ import annotations

import logging
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from sbmig.analyze import analyze_project
from sbmig.core.config import NormalizeConfig
from sbmig.core.models import LayoutNormalization, Phase, StepKind
from sbmig.loop import normalize_step
from sbmig.plan import build_plan
from sbmig.report.guide_ko import check_items, render_guide_ko
from sbmig.report.i18n import tr_line
from sbmig.report.markdown import FLAG_HELP, flag_help
from sbmig.restructure import normalize as nz

from .fakes import (FakeBuildRunner, FakeFixer, FakeRestructurer, FakeReviewer, FakeRewriteRunner, journal_events,
                    ok_build)
from .test_normalize_layout import Packager, _layout, _pom, _ws, _zip
from .test_orchestrator import make_orch

EXTRA = '\n              <jar destfile="${project.build.directory}/extra.jar" basedir="${DIR_DEV}/config"/>'
UNDONE_WHY = "the rebuilt artifacts lack 1 entry(ies) the original held (`extra.jar`)"
REFUSED_WHY = ("`DEV/src/com/example/bill/Codes.java` declares package `com.other`, but the artifact holds its class at "
               "`com/example/bill/Codes$In.class`")


class Parts:
    """The fakes of every step after the normalisation, to see that none of them was called."""

    def __init__(self, ws):
        self.build = FakeBuildRunner(ws, fn=lambda w, call: ok_build())
        self.rewrite = FakeRewriteRunner(ws)
        self.restructurer, self.reviewer, self.fixer = FakeRestructurer(), FakeReviewer(), FakeFixer()

    def called(self) -> list[int]:
        return [len(self.build.calls), len(self.rewrite.runs), len(self.restructurer.calls),
                len(self.reviewer.calls), len(self.fixer.script_calls)]


def _go(cfg, ws, packager=None, **kw):
    p = Parts(ws)
    orch = make_orch(cfg, ws, build=p.build, rewrite=p.rewrite, restructurer=p.restructurer, reviewer=p.reviewer,
                     fixer=p.fixer, asis_packager=packager or Packager(), analyzer=analyze_project, **kw)
    return orch, orch.run(), p


def _undone(cfg, tmp_path):
    cfg.normalize.keep_differences = 0
    return _ws(tmp_path, _layout(EXTRA))


def _refused(cfg, tmp_path):
    files = _layout()
    files["DEV/src/com/example/bill/Codes.java"] = "package com.other;\npublic class Codes { class In {} }\n"
    return _ws(tmp_path, files)


CASES = [("undone", _undone, UNDONE_WHY), ("refused", _refused, REFUSED_WHY)]


def _names(ws) -> list[str]:
    return [e["event"] for e in journal_events(ws)]


# ----------------------------------------------------------------------------------------------------- the stop
@pytest.mark.parametrize("engine", ["graph", "inline"])
@pytest.mark.parametrize("state,make,why", CASES, ids=[c[0] for c in CASES])
def test_a_move_that_did_not_happen_stops_the_run(cfg, tmp_path, monkeypatch, engine, state, make, why):
    from sbmig.remediations import chain
    chained: list[int] = []
    monkeypatch.setattr(chain, "run_after_migration", lambda *a, **k: chained.append(1))
    cfg.loop.engine = engine
    cfg.remediation.after_migration = True
    ws = make(cfg, tmp_path)
    orch, report, parts = _go(cfg, ws)
    rec = report.layout_normalization
    assert rec.state == state and rec.why == why and rec.module == "APP/WEB"
    reason = ("`APP/WEB` builds its artifact from folders outside the module, and those files could not be moved into "
              f"it: {why}")
    assert orch.abort_reason == reason == nz.stop_reason("APP/WEB", why)
    assert parts.called() == [0, 0, 0, 0, 0] and report.llm_usage.calls == 0 and chained == []
    assert report.success is False and "aborted" in report.flags and report.phases == []
    assert ("layout-not-normalized" in report.flags) is (state == "undone")
    # said once: the abort line, without the hand-over line that says the run goes on
    assert [m for m in report.manual_followups if why in m] == [f"run aborted: {reason}"]
    ev = _names(ws)
    assert ev.count(f"layout_normalize_{state}") == ev.count("abort") == 1
    assert ev.index(f"layout_normalize_{state}") < ev.index("abort") and "phase_start" not in ev
    ends = [e for e in journal_events(ws) if e["event"] == "graph_node_end"]
    if engine == "graph":        # the plan node ends as aborted, never as "stopped after the plan"
        assert ends[-1]["node"] == "plan" and ends[-1]["aborted"] == reason[:300] and not ends[-1]["stopped"]
    assert not ws.status_paths() and (ws.root / "DEV/src/com/example/bill/Codes.java").is_file()


@pytest.mark.parametrize("state,make,why", CASES, ids=[c[0] for c in CASES])
def test_continue_goes_on_with_the_layout_as_uploaded(cfg, tmp_path, state, make, why):
    cfg.normalize.on_failure = "continue"
    ws = make(cfg, tmp_path)
    orch, report, parts = _go(cfg, ws)
    line = (nz.undone_line if state == "undone" else nz.refused_line)("APP/WEB", why)
    assert report.layout_normalization.state == state and report.manual_followups.count(line) == 1
    assert orch.abort_reason is None and "aborted" not in report.flags and "abort" not in _names(ws)
    built, rewritten, restructured, reviewed, _fixed = parts.called()
    assert built and rewritten and restructured and reviewed
    if state == "undone":
        assert flag_help("layout-not-normalized", "en", report) == FLAG_HELP["layout-not-normalized"]


def test_a_normalised_run_does_not_stop(cfg, tmp_path):
    ws = _ws(tmp_path, _layout())
    orch, report, parts = _go(cfg, ws)
    assert report.layout_normalization.state == "normalized" and orch.abort_reason is None and parts.build.calls
    assert "layout_normalize_none" not in _names(ws)


def test_a_failure_before_a_module_is_known_does_not_stop(cfg, tmp_path, monkeypatch):
    """Whether any module builds from outside is not known then: an ordinary project must not be stopped for it."""
    monkeypatch.setattr(nz, "candidate_entries", lambda *a, **k: 1 / 0)
    ws = _ws(tmp_path, _layout())
    orch, report, parts = _go(cfg, ws)
    rec = report.layout_normalization
    assert (rec.state, rec.module, rec.why) == ("refused", "", "the plan could not be made (ZeroDivisionError)")
    assert orch.abort_reason is None and parts.build.calls and nz.refused_line("", rec.why) in report.manual_followups


def test_an_interrupt_is_no_stop(cfg, tmp_path):
    ws = _ws(tmp_path, _layout())

    class Interrupt(Packager):
        def __call__(self, tree, timeout_s, defines):
            if self.calls:
                raise KeyboardInterrupt("SIGTERM")
            return super().__call__(tree, timeout_s, defines)
    orch = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=lambda w, call: ok_build()), asis_packager=Interrupt(),
                     analyzer=analyze_project)
    with pytest.raises(KeyboardInterrupt):
        orch.run()
    assert "layout_normalize_undone" in _names(ws)
    assert not [e for e in journal_events(ws) if e["event"] == "abort" and "folders outside" in e["reason"]]


# ----------------------------------------------------------------------------------------------------- when it goes on
BOOT_PLUGIN = ("<plugin><groupId>org.springframework.boot</groupId><artifactId>spring-boot-maven-plugin</artifactId>"
               "</plugin>")
SHARED = "<resources><resource><directory>../conf</directory></resource></resources>"


def _boot_reactor(shared: tuple[str, ...]) -> dict[str, str]:
    """Two Spring Boot applications; the modules in `shared` take `conf/app.properties` from outside themselves."""
    root = _pom("shop", "pom", "  <parent><groupId>org.springframework.boot</groupId><artifactId>"
                               "spring-boot-starter-parent</artifactId><version>2.7.18</version></parent>\n"
                               "  <modules><module>shop-boot</module><module>shop-admin</module></modules>\n")
    files = {"pom.xml": root, ".gitignore": "target/\n", "conf/app.properties": "a=1"}
    for m in ("shop-boot", "shop-admin"):
        files[f"{m}/pom.xml"] = _pom(m, "jar", f"  <build>{SHARED if m in shared else ''}<plugins>{BOOT_PLUGIN}"
                                               "</plugins></build>\n")
        name = m.replace("shop-", "").capitalize()
        files[f"{m}/src/main/java/com/example/{name}.java"] = (
            "package com.example;\nimport org.springframework.boot.autoconfigure.SpringBootApplication;\n"
            f"@SpringBootApplication\npublic class {name} {{ }}\n")
    return files


class BootPackager(Packager):
    """The as-is build of the reactor: each application packs its class and the outside file its pom names."""

    def __call__(self, tree, timeout_s, defines):
        self.calls.append("boot")
        for m in ("shop-boot", "shop-admin"):
            name = m.replace("shop-", "").capitalize()
            held = {f"BOOT-INF/classes/com/example/{name}.class": name.encode()}
            if "../conf" in (tree / m / "pom.xml").read_text(encoding="utf-8"):
                held["BOOT-INF/classes/app.properties"] = (tree / "conf/app.properties").read_bytes()
            out = tree / m / "target"
            (out / "classes/com/example").mkdir(parents=True, exist_ok=True)
            (out / f"classes/com/example/{name}.class").write_bytes(name.encode())
            (out / f"{m}-1.0.jar").write_bytes(_zip(held))
        return True, "", ""


def test_two_applications_share_a_file_and_the_run_goes_on_with_it(cfg, tmp_path):
    """The file is moved into neither application; a Boot run keeps the directories, so both go on reading it."""
    ws = _ws(tmp_path, _boot_reactor(("shop-boot", "shop-admin")))
    orch, report, parts = _go(cfg, ws, BootPackager(), planner=build_plan)
    rec = report.layout_normalization
    assert rec.state == "refused" and rec.why.startswith("two modules build from folders outside themselves")
    assert orch.abort_reason is None and "aborted" not in report.flags and parts.called()[0] and parts.called()[2]
    assert report.manual_followups.count(nz.refused_line(rec.module, rec.why)) == 1
    assert (ws.root / "conf/app.properties").is_file() and "layout_normalize_refused" in _names(ws)


def test_an_undone_move_goes_on_when_the_directories_are_kept(cfg, tmp_path):
    ws = _ws(tmp_path, _boot_reactor(("shop-admin",)))         # the rebuilt jar lacks the file: the fake reads ../conf
    cfg.normalize.keep_differences = 0
    orch, report, parts = _go(cfg, ws, BootPackager(), planner=build_plan)
    rec = report.layout_normalization
    assert (rec.state, rec.module) == ("undone", "shop-admin"), rec
    assert orch.abort_reason is None and parts.called()[0] and "layout-not-normalized" in report.flags
    assert report.manual_followups.count(nz.undone_line("shop-admin", rec.why)) == 1
    assert flag_help("layout-not-normalized", "en", report) == FLAG_HELP["layout-not-normalized"]


def _step(kind, phase):
    return SimpleNamespace(kind=kind, phase=phase)


IN_PLACE = _step(StepKind.MSA_POM, Phase.RESTRUCTURE)
LAYOUT = _step(StepKind.RESTRUCTURE, Phase.RESTRUCTURE)
JSP = _step(StepKind.RESTRUCTURE, Phase.TRANSFORM)             # the JSP conversion has the same kind and moves nothing


@pytest.mark.parametrize("steps,flags,reduced,chosen,stops", [
    ([IN_PLACE], [], False, False, False),
    ([JSP, IN_PLACE], ["sources-outside-reactor"], False, False, False),
    ([IN_PLACE], ["hollow-reactor"], False, False, True),
    ([IN_PLACE], ["framework-project"], False, False, True),
    ([IN_PLACE], [], True, False, True),
    ([IN_PLACE], [], False, True, True),                       # the person said it is a framework project
    ([JSP, LAYOUT], [], False, False, True),
    ([JSP], [], False, False, True),                           # no restructure step found: not known, so it stops
    ([], [], False, False, True),
])
@pytest.mark.parametrize("state", ["undone", "refused"])
def test_which_runs_stop(cfg, state, steps, flags, reduced, chosen, stops):
    aborted: list[str] = []
    orch = SimpleNamespace(cfg=cfg, _normalization=LayoutNormalization(state=state, module="M", why="w"),
                           plan=SimpleNamespace(steps=steps), reduced_scope=reduced, _framework_mode="reduced",
                           _framework_mode_chosen=chosen, _abort=lambda report, why: aborted.append(why))
    line = nz.undone_line("M", "w") if state == "undone" else nz.refused_line("M", "w")
    report = SimpleNamespace(manual_followups=[line], flags=flags)
    assert normalize_step.stop_run(orch, report) == (nz.stop_reason("M", "w") if stops else "")
    assert bool(aborted) is stops and report.manual_followups == ([] if stops else [line])


# ----------------------------------------------------------------------------------------------------- nothing to move
class OwnFolders(Packager):
    """The as-is build of a module with its own sources only."""

    def __call__(self, tree, timeout_s, defines):
        self.calls.append("own")
        tgt = tree / "WEB/target"
        tgt.mkdir(parents=True, exist_ok=True)
        (tgt / "own.war").write_bytes(_zip({"index.jsp": (tree / "WEB/src/main/webapp/index.jsp").read_bytes()}))
        return True, "", ""


def test_no_entry_from_outside_leaves_one_log_line_and_one_journal_line(cfg, tmp_path, caplog):
    cfg.packaging_check.mode = "always"
    ws = _ws(tmp_path, {"pom.xml": _pom("own-all", "pom", "  <modules><module>WEB</module></modules>\n"),
                        "WEB/pom.xml": _pom("own", "war", "  <build><finalName>own</finalName></build>\n"),
                        "WEB/src/main/webapp/index.jsp": "<html>own</html>"})
    with caplog.at_level(logging.INFO, logger="sbmig.loop.normalize"):
        orch, report, parts = _go(cfg, ws, OwnFolders())
    assert [(r.levelno, r.getMessage()) for r in caplog.records if r.name == "sbmig.loop.normalize"] == [
        (logging.INFO, "normalize: the as-is artifacts hold no file from outside a module; nothing to move")]
    ev = [e for e in journal_events(ws) if e["event"].startswith("layout_normalize")]
    assert [(e["event"], e["why"]) for e in ev] == [("layout_normalize_none", "no-outside-entry")]
    assert report.layout_normalization is None and orch.abort_reason is None and parts.build.calls
    assert not [m for m in report.manual_followups if "layout" in m]


def test_a_plan_without_a_move_means_every_file_is_already_inside(tmp_path):
    for rel in ("DEV/a.jsp", "WEB/src/main/webapp/a.jsp"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("same", encoding="utf-8")
    listing = {"entries": [{"kind": "page", "path": "a.jsp", "module": "WEB", "source": "DEV/a.jsp", "artifact": "w.war"}]}
    assert nz.candidate_entries(listing, {"WEB"}) and nz.plan_normalization(tmp_path, listing, {"WEB"}) is None
    (tmp_path / "WEB/src/main/webapp/a.jsp").write_text("other", encoding="utf-8")
    assert nz.plan_normalization(tmp_path, listing, {"WEB"}).replaced == ["WEB/src/main/webapp/a.jsp"]


def test_nothing_to_move_goes_on_and_says_so(cfg, tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(nz, "plan_normalization", lambda *a, **k: None)
    ws = _ws(tmp_path, _layout())
    with caplog.at_level(logging.INFO, logger="sbmig.loop.normalize"):
        orch, report, parts = _go(cfg, ws)
    assert ("normalize: every file APP/WEB takes from outside itself is already in the module; nothing to move"
            in caplog.messages)
    ev = [e for e in journal_events(ws) if e["event"].startswith("layout_normalize")]
    assert [(e["event"], e["why"]) for e in ev] == [("layout_normalize_none", "nothing-to-move")]
    assert report.layout_normalization is None and orch.abort_reason is None and parts.build.calls


@pytest.mark.parametrize("mode", ["off", "auto"])
def test_a_step_that_is_not_wanted_stays_silent(cfg, tmp_path, mode):
    cfg.normalize.mode = mode
    if mode == "auto":
        cfg.packaging_check.mode = "off"             # no listing
    ws = _undone(cfg, tmp_path)
    orch, report, parts = _go(cfg, ws)
    assert not [e for e in _names(ws) if e.startswith("layout_normalize")]
    assert report.layout_normalization is None and orch.abort_reason is None and parts.build.calls


# ----------------------------------------------------------------------------------------------------- the setting
def test_the_setting(cfg):
    assert NormalizeConfig().on_failure == "stop" == cfg.normalize.on_failure
    with pytest.raises(ValidationError):
        NormalizeConfig(on_failure="ignore")
    text = (Path(normalize_step.__file__).parents[2] / "config/default.yml").read_text(encoding="utf-8")
    assert "  on_failure: stop" in text.split("\nnormalize:\n", 1)[1].split("\n\n", 1)[0].splitlines()


# ----------------------------------------------------------------------------------------------------- what a reader sees
def test_the_korean_guide_says_the_reason_once_and_first(cfg, tmp_path):
    ws = _undone(cfg, tmp_path)
    _orch, report, _parts = _go(cfg, ws)
    items = check_items(report)
    assert items[0] == ("**실행 중단** — `APP/WEB` 모듈은 모듈 밖 폴더의 파일로 산출물을 만드는데, 그 파일을 모듈 안으로 "
                        "옮기지 못해 이관을 진행하지 않았습니다: 다시 만든 산출물에 원래 있던 항목 1개가 없습니다(`extra.jar`).")
    # the page's rail cuts at the first "다." before a space (`abortKoFirstSentence`): that part must say the run stopped
    said = items[0].split(" — ", 1)[1]
    cut = re.match(r"^.*?다\.(?=\s|$)", said, re.S)
    assert "이관을 진행하지 않았습니다" in (cut.group(0) if cut else said)
    text = render_guide_ko(report)
    assert text.count("`extra.jar`") == 1 and "이관은 올린 구조 그대로 진행했습니다" not in text
    assert "on_failure" not in text and "normalize." not in text
    en = (Path(ws.run_dir) / "report.md").read_text(encoding="utf-8")
    assert "goes on with the layout as uploaded" not in en and "went on with the layout as uploaded" not in en


def test_the_flag_help_of_a_stopped_run_does_not_say_it_went_on(cfg, tmp_path):
    ws = _undone(cfg, tmp_path)
    _orch, report, _parts = _go(cfg, ws)
    en, ko = (flag_help("layout-not-normalized", lang, report) for lang in ("en", "ko"))
    assert "the run stopped there, before the migration" in en and ko != en
    assert "이관은 진행하지 않고 멈췄습니다" in ko and "그대로 진행했습니다" not in ko


def test_a_run_stopped_later_keeps_the_help_of_a_run_that_went_on(cfg, tmp_path):
    cfg.normalize.on_failure = "continue"
    ws = _undone(cfg, tmp_path)
    _orch, report, _parts = _go(cfg, ws)
    report.flags.append("aborted")
    report.manual_followups.append("run aborted: internal error: KeyError: 'x'")
    assert flag_help("layout-not-normalized", "en", report) == FLAG_HELP["layout-not-normalized"]


def test_the_web_status_translates_the_reason():
    from sbmig.web.runs import _abort_reason_ko
    ko = _abort_reason_ko(nz.stop_reason("APP/WEB", "no time was left to rebuild the as-is artifact"))
    assert ko == tr_line("ko", nz.stop_reason("APP/WEB", "no time was left to rebuild the as-is artifact"))
    assert ko.startswith("`APP/WEB` 모듈은 모듈 밖 폴더의 파일로 산출물을 만드는데, 그 파일을 모듈 안으로 옮기지 못해 ")


@pytest.mark.parametrize("state", ["normalized", ""])
def test_stop_run_ignores_other_states(cfg, state):
    orch = SimpleNamespace(cfg=cfg, _normalization=LayoutNormalization(state=state, module="M") if state else None)
    assert normalize_step.stop_run(orch, SimpleNamespace(manual_followups=[])) == ""
