"""A leftover scan that did not finish says nothing about removed settings.

`eol.deleted_keys` compares the as-is setting keys with the leftovers of the final tree. When the final scan did not
finish the leftovers are empty because nothing is known, not because the keys are gone, so no key may be called
removed. Both documents say that the scan did not finish instead. The same holds when the advisory was never compared
with the final tree at all (an error, or no project tree).

Removed keys are named only for a finding whose fit left its note, which a finished fit always does."""
from __future__ import annotations

import subprocess
import sys
import types
from datetime import datetime, timezone

import pytest

from sbmig.core.models import (AdvisoryFinding, AdvisoryUsage, CaseType, LibraryCompletion, LibraryLeftover,
                               RunReport)
from sbmig.report import eol, render_markdown
from sbmig.report.guide_ko import advisory_item
from sbmig.report.i18n import tr
from sbmig.report.markdown import _in_eol_section

KEY = "spring.sleuth.trace-id128"
REMOVED_KO = "자동 변환이 지운 설정"
REMOVED_EN = "setting keys the conversion removed"
UNFINISHED_EN = ("the leftover scan of the final tree did not finish: nothing is said about what is left, and the "
                 "advisory's whole follow-up is printed")
UNFINISHED_KO = "최종 프로젝트를 끝까지 확인하지 못했습니다."


def _says_unfinished_and_nothing_removed(r: RunReport, f: AdvisoryFinding) -> None:
    ko, en = render_markdown(r, language="ko"), render_markdown(r, language="en")
    assert ko.count(UNFINISHED_KO) == 1 and en.count(UNFINISHED_EN) == 1
    assert f"   - {tr('ko', UNFINISHED_EN)}." in ko               # the two documents say the same thing
    assert REMOVED_KO not in ko and REMOVED_EN not in en
    assert KEY not in ko and KEY not in en
    assert eol.deleted_keys(f) == []


def _finding(**kw) -> AdvisoryFinding:
    base = dict(advisory_id="sleuth", library="sleuth", status="eol", title="Sleuth is end of life",
                title_ko="Sleuth는 지원이 끝났습니다", outcome="replaced", asis_keys=[KEY],
                followup=eol.joined("sleuth"), followup_ko=eol.joined("sleuth", "ko"))
    base.update(kw)
    return AdvisoryFinding(**base)


def _report(f: AdvisoryFinding, *completions: LibraryCompletion) -> RunReport:
    return RunReport(run_id="r1", project_name="billing", case_type=CaseType.SPRING_BOOT, success=True,
                     started_at=datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc), build_passed=True, advisories=[f],
                     library_completions=list(completions))


@pytest.fixture
def fit(tmp_path, monkeypatch):
    """Runs `eol.fit_followups` on a small tracked tree with a stand-in leftover scan."""
    (tmp_path / "A.java").write_text("class A {}\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)

    def run(r: RunReport, *, complete: bool, why: str = "", rows=()) -> bool:
        mod = types.ModuleType("sbmig.analyze.leftovers")
        mod.scan_leftovers = lambda *a, **kw: types.SimpleNamespace(rows=list(rows), complete=complete, why=why)
        monkeypatch.setitem(sys.modules, "sbmig.analyze.leftovers", mod)
        return eol.fit_followups(r, types.SimpleNamespace(root=tmp_path))
    return run


def test_an_unfinished_scan_calls_no_setting_removed(fit):
    f = _finding()
    r = _report(f)
    assert not fit(r, complete=False, why="max-files")
    assert f.left == [] and eol.scan_incomplete(r, f)
    assert REMOVED_KO not in advisory_item(f, report=r)
    assert REMOVED_KO not in advisory_item(f)                    # the item is also rendered without a report
    assert REMOVED_KO not in render_markdown(r, language="ko")
    assert eol.deleted_keys(f) == []


@pytest.mark.parametrize("keys", [[KEY], []])
def test_an_unfinished_scan_is_said_in_both_languages_without_a_completion_record(fit, keys):
    f = _finding(asis_keys=keys)
    r = _report(f)
    fit(r, complete=False, why="max-files")
    assert _in_eol_section(r, f)
    _says_unfinished_and_nothing_removed(r, f)
    en = render_markdown(r, language="en")
    assert f"- **sleuth**: replaced\n  - {UNFINISHED_EN}\n" in en
    assert "After the build passed, sbmig looked for" not in en   # no completion step ran


def test_an_unfinished_scan_with_a_completion_record_still_says_so_in_english(fit):
    f = _finding()
    r = _report(f, LibraryCompletion(library="sleuth", state="skipped", why="scan-incomplete"))
    fit(r, complete=False, why="max-files")
    assert _in_eol_section(r, f)                                  # listed for its record
    en = render_markdown(r, language="en")
    assert "the leftover scan of the final tree did not finish" in en and REMOVED_EN not in en
    _says_unfinished_and_nothing_removed(r, f)


def test_a_completion_record_of_an_unfinished_scan_never_stands_beside_a_removed_setting(fit):
    """The final scan finished, the completion step's own scan did not: the English section says "did not finish" and
    stops, so the Korean item may not name removed settings either."""
    f = _finding()
    r = _report(f, LibraryCompletion(library="sleuth", state="skipped", why="scan-incomplete"))
    assert fit(r, complete=True)
    ko = render_markdown(r, language="ko")
    assert UNFINISHED_KO in ko and REMOVED_KO not in ko


def test_the_sub_line_does_not_promise_a_follow_up_that_is_not_shown(fit):
    f = _finding(usage=AdvisoryUsage(case="declared", text="declared only", text_ko="선언만 되어 있습니다."))
    fit(_report(f), complete=False, why="max-files")
    item = advisory_item(f)
    assert UNFINISHED_KO in item and "할 일" not in item.split(UNFINISHED_KO)[1]


@pytest.mark.parametrize("broken", ["no-view", "no-root", "error"])
def test_an_advisory_never_compared_with_the_final_tree_says_so(fit, monkeypatch, broken):
    f = _finding()
    r = _report(f)
    if broken == "error":
        monkeypatch.setattr(eol, "select_parts", lambda *a: 1 / 0)
        assert not fit(r, complete=True)
    else:
        assert not eol.fit_followups(r, None if broken == "no-view" else types.SimpleNamespace(root=None))
    _says_unfinished_and_nothing_removed(r, f)
    before = f.model_copy(deep=True)
    assert not eol.fit_followups(r, None) and f == before         # a second call changes nothing


def test_an_error_does_not_take_back_an_advisory_that_was_already_fitted(fit, monkeypatch):
    done, broken = _finding(), _finding(advisory_id="hystrix", library="hystrix", asis_keys=[],
                                        followup=eol.joined("hystrix"))
    r = _report(done)
    r.advisories.append(broken)
    real = eol.select_parts
    monkeypatch.setattr(eol, "select_parts", lambda rep, f, facts: real(rep, f, facts) if f is done else 1 / 0)
    assert not fit(r, complete=True)
    assert not eol.scan_incomplete(r, done) and [k for k, _en, _ko in eol.deleted_keys(done)] == [KEY]
    assert eol.scan_incomplete(r, broken)


def test_a_finding_with_no_note_names_no_removed_setting_and_claims_no_scan():
    """The run stopped before the final comparison (or the report is an old one): there is nothing to say."""
    f = _finding()
    r = _report(f)
    ko = render_markdown(r, language="ko")
    assert eol.deleted_keys(f) == [] and REMOVED_KO not in ko and UNFINISHED_KO not in ko


@pytest.mark.parametrize("aid", eol.LIBRARIES)
@pytest.mark.parametrize("followup", [None, "Ask the platform team."])
def test_a_finished_fit_always_leaves_its_note(fit, aid, followup):
    f = _finding(advisory_id=aid, library=aid, followup=followup or eol.joined(aid))
    r = _report(f)
    assert fit(r, complete=True)
    assert eol.fitted(f) and not eol.scan_incomplete(r, f)


def test_a_finished_scan_names_the_removed_setting_as_before(fit):
    f = _finding()
    r = _report(f)
    assert fit(r, complete=True)
    assert [k for k, _en, _ko in eol.deleted_keys(f)] == [KEY]
    assert f"- {REMOVED_KO}: `{KEY}`. " in advisory_item(f, report=r)
    assert _in_eol_section(r, f)
    assert REMOVED_EN in render_markdown(r, language="en")


def test_a_finished_scan_that_still_finds_the_setting_does_not_call_it_removed(fit):
    f = _finding()
    r = _report(f)
    assert fit(r, complete=True, rows=[LibraryLeftover(library="sleuth", kind="property", file="a.yml", what=KEY)])
    assert eol.deleted_keys(f) == []
    assert REMOVED_KO not in advisory_item(f, report=r)


@pytest.mark.parametrize("complete", [True, False])
def test_without_as_is_keys_nothing_is_called_removed(fit, complete):
    f = _finding(asis_keys=[])
    r = _report(f)
    fit(r, complete=complete)
    assert eol.deleted_keys(f) == []
    assert REMOVED_KO not in advisory_item(f, report=r)
