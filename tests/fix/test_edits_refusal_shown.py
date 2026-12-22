"""An `<edits>` answer refused before running (`apply_errors` "edits rejected: …") shows its reason in the next
request's previous-attempts line, in the shape and cut of a script's `run: error — …` line; an attempt without such an
error renders as before."""
from __future__ import annotations

from sbmig.core.models import FixAttempt, Phase, ScriptRunResult
from sbmig.fix.context import summarize_script_attempt
from sbmig.script.api import MVN_WRITE_REFUSAL

MVN_REFUSED = f"edits refused: edit 1: path '.mvn/settings.nexus.xml' is under .mvn/: {MVN_WRITE_REFUSAL}"
GIT_REFUSED = "edits refused: edit 2: path '.git/config' is under .git/"


def _att(**kw) -> FixAttempt:
    base = {"id": "verify-1-1", "phase": Phase.VERIFY, "iteration": 1, "script_mode": "new", "outcome": "apply_failed",
            "analysis": "the cause."}
    return FixAttempt.model_construct(**{**base, **kw})


def test_a_refused_mvn_edit_shows_its_reason():
    text = summarize_script_attempt(_att(apply_errors=[f"edits rejected: {MVN_REFUSED}"]))
    assert text.splitlines() == [
        "- attempt verify-1-1 (iteration 1): script new → outcome: apply_failed",
        f"    run: rejected — {MVN_REFUSED[:300]}",
        "    analysis: the cause.",
    ]
    assert MVN_WRITE_REFUSAL in text


def test_a_refused_git_edit_shows_its_reason():
    text = summarize_script_attempt(_att(apply_errors=[f"edits rejected: {GIT_REFUSED}"]))
    assert f"    run: rejected — {GIT_REFUSED}" in text.splitlines()


def test_the_reason_is_cut_like_a_script_error():
    long = "edits refused: edit 1: " + "x" * 400
    [line] = [ln for ln in summarize_script_attempt(_att(apply_errors=[f"edits rejected: {long}"])).splitlines()
              if ln.startswith("    run:")]
    assert line == f"    run: rejected — {long[:300]}"


def test_attempts_without_a_refused_edit_render_as_before():
    plain = _att(apply_errors=["edits error: edit 1: text not found in a/B.java", "the edits changed no file"])
    assert summarize_script_attempt(plain).splitlines() == [
        "- attempt verify-1-1 (iteration 1): script new → outcome: apply_failed",
        "    analysis: the cause.",
    ]
    scripted = _att(script_version=2, script_result=ScriptRunResult(status="error", error="KeyError: 'x' (line 3)"),
                    apply_errors=["script error: KeyError: 'x' (line 3)"])
    assert summarize_script_attempt(scripted).splitlines() == [
        "- attempt verify-1-1 (iteration 1): script new v2 → outcome: apply_failed",
        "    run: error — KeyError: 'x' (line 3)",
        "    analysis: the cause.",
    ]
