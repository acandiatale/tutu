"""Borders of the framework port: what one part writes must be what another part reads.

The hand-over lines are built in `sbmig.loop.convert`, translated by `sbmig.report.i18n` and matched again by the
Korean guide; the reason codes are produced by the step and the orchestrator's gate and explained by both reports.
Each side has its own tests on its own literals; these tests tie the sides to each other.
"""
from __future__ import annotations

import dataclasses
import inspect
import json

import pytest

from sbmig.fwconvert import carry, port
from sbmig.loop import convert as cv
from sbmig.loop import orchestrator as orch_mod
from sbmig.loop import port_step
from sbmig.port import ask
from sbmig.report import changes, codediff, guide_ko, i18n, markdown

SHA = "0a1b2c3d4e5f60718293a4b5c6d7e8f901234567"


class _Outcome:
    def __init__(self, **counts: int) -> None:
        self.counts = counts


def _hangul(text: str) -> bool:
    return any("가" <= ch <= "힣" for ch in text)


def test_unconfirmed_line_is_matched_by_the_korean_guide_with_its_commit():
    line = cv.port_unconfirmed_line(SHA)
    m = guide_ko._PORT_UNCONFIRMED_LINE.match(line)
    assert m is not None
    assert m.group("sha") == SHA[:12]


@pytest.mark.parametrize("line", [
    cv.port_unconfirmed_line(SHA),
    cv.port_applied_line(_Outcome(ported=3, unlocked=2), "shopApp-boot"),
    cv.port_applied_line(_Outcome(ported=1, unlocked=0), "deskApp-boot"),
    cv.port_applied_line(_Outcome(ported=1, unlocked=0), ""),
])
def test_both_hand_over_lines_have_a_korean_form(line: str):
    ko = i18n.tr_line("ko", line)
    assert ko != line
    assert _hangul(ko)
    assert "framework conversion" not in ko


def test_applied_line_keeps_its_numbers_and_module_in_korean():
    ko = i18n.tr_line("ko", cv.port_applied_line(_Outcome(ported=3, unlocked=2), "shopApp-boot"))
    assert "3개" in ko and "2개" in ko and "shopApp-boot" in ko


def test_flag_names_are_one_value_everywhere():
    assert cv.FLAG_PORT_UNCONFIRMED == orch_mod.FLAG_PORT_UNCONFIRMED == "convert-port-unconfirmed"
    for flag in (cv.FLAG_PORT_UNCONFIRMED, cv.FLAG_PORTED):
        assert flag in markdown.FLAG_HELP


def test_every_code_the_step_can_leave_is_explained_by_both_reports():
    whys = set(port_step.LEFT_WHYS)
    assert whys, "the step declares the codes it can leave a class with"
    assert whys <= set(markdown.PORT_LEFT_WHY_EN)
    assert whys <= set(guide_ko.PORT_LEFT_WHY_KO)


def test_every_reason_of_a_step_that_did_not_apply_is_explained_by_both_reports():
    reasons = set(port_step.REASONS) | (set(orch_mod.PORT_GATE_REASONS) - set(orch_mod.PORT_NO_TRACE))
    assert reasons
    assert reasons <= set(markdown.PORT_REASON_EN)
    assert reasons <= set(guide_ko.PORT_REASON_KO)


def test_every_way_a_class_comes_in_is_worded():
    hows = set(port_step.HOWS)
    assert hows == set(markdown.PORT_HOW_EN)
    assert hows - {"ported"} <= set(guide_ko.PORT_HOW_KO)


def test_count_keys_of_the_record_are_the_keys_the_reports_read():
    assert set(cv.PORT_COUNT_KEYS) == {"candidates", "asked", "ported", "unlocked", "left", "builds", "llm_calls",
                                       "beans", "context_files", "helpers", "renamed", "adapted"}


def test_record_incomplete_line_has_a_korean_form_with_its_commit():
    line = cv.port_record_incomplete_line(SHA)
    ko = i18n.tr_line("ko", line)
    assert ko != line and _hangul(ko)
    assert SHA[:12] in ko and SHA[:13] not in ko


def test_a_masked_source_is_one_code_from_the_ask_to_the_reports():
    # the ask refuses with this reason, the step turns it into the left code, both reports explain the code
    assert ask.REASON_MASKED == "masked-source"
    assert "not-asked-masked" in port_step.LEFT_WHYS


def test_the_step_calls_the_checks_with_the_names_the_core_gives():
    assert "waiting" in inspect.signature(port.still_uses).parameters
    assert callable(port.uses_split)
    assert "source" in {f.name for f in dataclasses.fields(port.PlanClass)}
    assert {"constructor_names", "lookup_methods", "cls"} <= {f.name for f in dataclasses.fields(port.BeanFact)}


def test_every_row_the_carry_can_write_is_explained_by_both_reports():
    keys = {f"{kind}:{why}" for kind, whys in carry.WHY.items() for why in whys}
    assert keys <= set(markdown.CARRY_WHY_EN)
    assert keys <= set(guide_ko.CARRY_WHY_KO)


def test_a_class_that_is_in_the_result_is_never_counted_as_left():
    assert set(carry.IN_RESULT) == {"class:not-scanned", "class:registered-twice"}
    assert set(markdown.IN_RESULT_KEYS) == set(carry.IN_RESULT)
    counts = {"class:not-scanned": 1, "class:registered-twice": 2, "class:uses-framework": 2}
    assert carry.left_count(5, counts) == 2


def test_a_rewritten_class_row_has_the_keys_the_reports_read():
    row = cv._port_row({"name": "com.example.A", "file": "app-boot/src/main/java/com/example/A.java",
                        "source": "src/main/java/com/example/A.java", "how": "ported"})
    assert set(row) == {"name", "file", "source", "how", "helpers", "assumptions", "registration", "beans"}
    assert changes.port_sources([row]) == {row["file"]: row["source"]}


@pytest.mark.parametrize("bad", ["/etc/passwd", "../x/A.java", "a/../../A.java", "a\\b.java", "C:/x/A.java", ""])
def test_a_source_outside_the_upload_is_empty_on_both_sides(bad: str):
    assert cv.port_source(bad) == ""
    assert changes.port_source(bad) == ""


class _Applied:
    status = "applied"
    reason = ""
    commit = SHA
    counts = {"ported": 1}
    left: list = []
    ported = [{"name": "com.example.A", "file": "app-boot/src/main/java/com/example/A.java",
               "source": "src/main/java/com/example/A.java", "how": "ported"},
              {"name": "com.example.AHelp", "file": "app-boot/src/main/java/com/example/AHelp.java", "how": "ported"}]


class _Tree:
    def __init__(self, run_dir, first):
        self.run_dir = run_dir
        self._first = first

    def first_commit(self):
        return "first"

    def tree_entries(self, sha):
        assert sha == "first"
        return self._first


def test_the_record_the_step_writes_is_the_record_the_code_change_view_reads(tmp_path):
    path = tmp_path.joinpath(*codediff.PORT_RECORD)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"port": cv.port_record(_Applied())}), encoding="utf-8")
    dest, helper = (row["file"] for row in _Applied.ported)
    final = {dest: ("100644", "f" * 40), helper: ("100644", "e" * 40)}
    first = {"src/main/java/com/example/A.java": ("100644", "a" * 40)}
    got = codediff._port_origins(_Tree(tmp_path, first), final, {})
    assert got == {dest: ("src/main/java/com/example/A.java", "100644", "a" * 40)}
