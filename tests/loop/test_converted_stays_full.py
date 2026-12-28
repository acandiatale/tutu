"""A run whose project was converted into a generated Spring Boot project stays a full migration, whatever the framework
check after the conversion finds (docs/INTERFACES.md "v2.1z-ft").

The conversion pipeline is the fake of `test_intake_convert`; the planner is the real one; the `dependency:tree`
answer is supplied in place of `transitive_evidence`. No Maven, no network."""
from __future__ import annotations

import json
import logging
import types

import pytest

from sbmig.analyze import framework as fw
from sbmig.analyze.framework_libs import framework_run
from sbmig.core.models import FrameworkEvidence, FrameworkUse, Phase, RunReport, utcnow
from sbmig.loop.convert import FLAG_CONVERTED, still_reached_followup
from sbmig.plan.planner import build_plan
from sbmig.report.i18n import tr_line
from sbmig.report.markdown import framework_lines, render_markdown
from sbmig.report.result_line import report_result_line, run_scope
from sbmig.web.runs import _framework_from_report

from .fakes import FakeRestructurer, FakeReviewer, make_profile
from .test_intake_convert import _events, _generated_profile, _orch, _ws, cfg, pipeline  # noqa: F401 - fixtures

FW = "com.example.fw:example-fw-core"
LIB = "com.example.team:team-lib:1.0.0"
OWN = "com.acme.shop:myShop-domain"
LINE = (f"framework conversion: the generated project still reaches the in-house framework: `{LIB}` brings `{FW} 1.2.0` "
        "— the run stayed a full migration; the owners must replace or upgrade the named library with a version that "
        "does not depend on the framework")
LINE_KO = (f"사내 규정으로 전환한 프로젝트에 사내 프레임워크가 아직 남아 있습니다. `{LIB}` 라이브러리가 `{FW} 1.2.0` 아티팩트를 "
           "가져옵니다. 이관은 범위를 줄이지 않고 전체 이관으로 진행했습니다. 담당 팀에서 위 라이브러리를 프레임워크에 의존하지 "
           "않는 버전으로 올리거나 다른 라이브러리로 바꿔 주세요.")


def transitive(*via: str) -> FrameworkEvidence:
    return FrameworkEvidence(source="transitive", artifact=FW, version="1.2.0", where="myShop-boot/pom.xml",
                             via=[*via, f"{FW}:1.2.0"])


def direct() -> FrameworkEvidence:
    return FrameworkEvidence(source="direct", artifact=FW, version="1.2.0", where="myShop-boot/pom.xml")


@pytest.fixture()
def tree(monkeypatch):
    """Supplies the answer of `dependency:tree`; counts how often it was asked."""
    def install(evidence=(), why=None):
        asked: list[int] = []

        def answer(ws, cfg, profile):
            asked.append(1)
            return list(evidence), why
        monkeypatch.setattr(fw, "transitive_evidence", answer)
        return asked
    return install


def _run(cfg, ws, pipeline, *, found=(), convert=True, engine_mode="convert"):
    """A whole run up to the report with the real planner. `found` = what the analyzer itself finds."""
    pipeline()

    def analyzer(w, c):
        p = _generated_profile(w, c) if convert else make_profile()
        p.framework = fw.decide_scope(FrameworkUse(patterns=["example-fw-core"], evidence=list(found)), c)
        return p
    restructurer, reviewer = FakeRestructurer(), FakeReviewer()
    orch = _orch(cfg, ws, restructurer=restructurer, reviewer=reviewer, analyzer=analyzer,
                 planner=lambda p, c, k, **kw: build_plan(p, c, k, **kw))
    # the build runner is a fake, so the run itself would not ask the dependency tree
    check = orch._check_framework

    def with_tree(self, report, profile):
        self._real_maven = True
        try:
            return check(report, profile)
        finally:
            self._real_maven = False
    orch._check_framework = types.MethodType(with_tree, orch)
    report = orch.run(framework_mode=engine_mode)
    return orch, report, restructurer, reviewer


def _assert_full(orch, report, restructurer, reviewer, ws):
    assert FLAG_CONVERTED in report.flags and "aborted" not in report.flags
    assert report.plan.scope == "full" and not orch.reduced_scope and not orch.no_fix_loop
    ids = [s.id for s in report.plan.steps]
    # the plan is the one the same project gets when no framework is configured at all
    plain = build_plan(report.profile.model_copy(update={"framework": None}), orch.cfg, None)
    assert ids == [s.id for s in plain.steps] and "verify.build" in ids and "transform.jsp_jakarta" not in ids
    assert any(s.phase == Phase.RESTRUCTURE for s in report.plan.steps) and "restructure.review" in ids
    assert restructurer.calls and reviewer.calls
    # nothing a person reads calls it a reduced run
    assert not report.profile.reduced_scope and run_scope(report) is None
    assert "scope=" not in report_result_line(report)
    assert "framework-project" not in report.flags and framework_lines(report, "ko") == []
    assert not any("JDK 21과 Jakarta만" in x or "프레임워크 프로젝트입니다" in x for x in report.manual_followups)
    assert _framework_from_report(json.loads((ws.run_dir / "report.json").read_text())) is None
    assert json.loads((ws.run_dir / "profile.json").read_text())["framework"]["scope"] == "full"
    [ev] = _events(ws, "framework_project")
    assert ev["scope"] == "full" and ev["way"] == "convert"
    assert not framework_run(report.profile)


def test_converted_with_a_library_that_brings_the_framework(cfg, tmp_path, pipeline, tree, caplog):  # noqa: F811
    asked = tree([transitive(LIB)])
    ws = _ws(tmp_path)
    with caplog.at_level(logging.INFO, logger="sbmig.loop"):
        orch, report, restructurer, reviewer = _run(cfg, ws, pipeline)
    assert asked
    _assert_full(orch, report, restructurer, reviewer, ws)
    assert report.manual_followups.count(LINE) == 1
    assert LINE in render_markdown(report, language="en")
    assert LINE_KO in render_markdown(report, language="ko")
    kept = [r for r in caplog.records if "전체 이관 유지" in r.getMessage()]
    assert len(kept) == 1 and kept[0].levelno == logging.INFO and LIB in kept[0].getMessage()


def test_converted_with_direct_evidence(cfg, tmp_path, pipeline, tree):  # noqa: F811
    asked = tree()
    ws = _ws(tmp_path)
    orch, report, restructurer, reviewer = _run(cfg, ws, pipeline, found=[direct()])
    assert not asked
    _assert_full(orch, report, restructurer, reviewer, ws)
    [line] = [x for x in report.manual_followups if "still reaches" in x]
    assert f"`{FW} 1.2.0` is declared in `myShop-boot/pom.xml`" in line and "named library" not in line
    assert tr_line("ko", line).endswith("담당 팀에서 위에 적힌 위치의 프레임워크를 제거해 주세요.")


@pytest.mark.parametrize("scope,setting", [("full", "apply"), ("jdk-jakarta", "note")])
def test_converted_says_the_same_whatever_the_settings(cfg, tmp_path, pipeline, tree, scope, setting):  # noqa: F811
    cfg.framework.scope, cfg.framework.transitive = scope, setting
    tree([transitive(LIB)])
    _, report, *_ = _run(cfg, _ws(tmp_path), pipeline)
    assert report.plan.scope == "full" and LINE in report.manual_followups


def test_converted_and_clean_or_unreadable_adds_no_line(cfg, tmp_path, pipeline, tree):  # noqa: F811
    tree(why="mvn dependency:tree failed (exit 1)")
    ws = _ws(tmp_path)
    _, report, *_ = _run(cfg, ws, pipeline)
    assert report.plan.scope == "full" and not any("still reaches" in x for x in report.manual_followups)
    [ev] = _events(ws, "framework_check")
    assert ev["found"] is False and ev["unchecked"] == ["transitive: mvn dependency:tree failed (exit 1)"]


def test_converted_never_says_it_must_not_be_migrated_in_full(cfg, tmp_path, pipeline):  # noqa: F811
    ws = _ws(tmp_path)
    orch = _orch(cfg, ws)
    orch.report = report = RunReport(run_id="t", project_name="demo", case_type=make_profile().case_type,
                                     started_at=utcnow(), flags=[FLAG_CONVERTED])
    prof = make_profile()
    prof.framework = FrameworkUse(patterns=["x"], unchecked=["parent: no", "transitive: no"])
    assert orch._check_framework(report, prof) is False
    assert report.flags == [FLAG_CONVERTED] and report.manual_followups == []


def test_not_converted_transitive_is_reduced_as_before(cfg, tmp_path, pipeline, tree):  # noqa: F811
    tree([transitive(LIB)])
    ws = _ws(tmp_path)
    orch, report, restructurer, reviewer = _run(cfg, ws, pipeline, convert=False, engine_mode="reduced")
    assert FLAG_CONVERTED not in report.flags and "framework-project" in report.flags
    assert report.plan.scope == "jdk-jakarta" and orch.reduced_scope and orch.no_fix_loop
    assert restructurer.calls == [] and reviewer.calls == []
    assert "scope=jdk-jakarta" in report_result_line(report)
    assert report.manual_followups[0] == fw.framework_followup(report.profile.framework)
    assert not any("still reaches" in x for x in report.manual_followups)
    [ev] = _events(ws, "framework_project")
    assert ev["scope"] == "jdk-jakarta" and "way" not in ev


# ---------------------------------------------------------------- the sentence
def test_line_never_names_a_module_of_the_project_as_the_library():
    use = FrameworkUse(evidence=[transitive(f"{OWN}:1.0.0", LIB), transitive(LIB)])
    assert still_reached_followup(use, [OWN]) == LINE                    # the same library once
    use = FrameworkUse(evidence=[transitive(f"{OWN}:1.0.0")])
    line = still_reached_followup(use, [OWN])
    assert f"is declared in `{OWN}:1.0.0`" in line and "named library" not in line
    assert still_reached_followup(FrameworkUse()) == ""


def test_every_form_has_korean():
    ev = [transitive(LIB), direct(),
          FrameworkEvidence(source="parent", artifact=FW, where="pom.xml", parent="com.example.team:team-parent:2"),
          FrameworkEvidence(source="bundled", artifact="example-fw-core-1.2.0.jar", where="lib/example-fw-core-1.2.0.jar"),
          *(transitive(f"com.example.team:lib{i}:1") for i in range(3))]
    line = still_reached_followup(FrameworkUse(evidence=ev))
    assert "; and 2 more — " in line
    ko = tr_line("ko", line)
    for word in ("brings", "declared", "inherited", "lies in", "more", "owners"):
        assert word not in ko, ko
    assert "이런 항목이 2건 더 있습니다." in ko and "바꿔 주세요." in ko and "제거해 주세요." in ko
    assert tr_line("en", line) == line
