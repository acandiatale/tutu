"""v2.1z-ed rule 4, the page: a remediation that did not start (`not_started: true` on its node event) is a step 「하지 않음」,
never a finished one; 「마무리」 stays finished; the step is never the current step. A remediation that ran is finished. A past
run is drawn from the server's own node events (the journal read by `RunManager.events`), so the picture is the same.

The page's own functions are cut out of the page and run under node (`test_agent_page.py`)."""
from __future__ import annotations

from pathlib import Path

from .test_agent_page import _run, needs_node
from .test_v21zed_remediation_not_run import REFUSED_OLD, _past_run

REFUSAL = "example refusal: the project cannot be taken"
REFUSED = [{"node": "intake", "update": {"phase": "intake", "aborted": REFUSAL}},
           {"node": "finalize", "update": {"phase": None}},
           {"node": "remediation", "update": {"phase": None, "not_started": True}}]
RAN = [{"node": "intake", "update": {"phase": "intake"}}, {"node": "finalize", "update": {"phase": None}}]
NOT_RUN = {"finalize": "done", "remediation": "skipped", "current": []}
SKIP = {"event": "remediation_skipped", "reason": "not_ready"}


def _steps(tmp_path: Path, events: list[dict], flow: str = "full") -> dict:
    """The state of the two steps after `events` (a node event has `node` at its top, a journal line has `event`)."""
    return _run(tmp_path, """const r = newRail(data.flow);
      for (const e of data.events) { if (e.event) railJournal(r, e); else railNode(r, e); }
      const at = (n) => (r.steps.find((s) => s.node === n) || {}).state;
      return { finalize: at('finalize'), remediation: at('remediation'),
               current: r.steps.filter((s) => s.state === 'current').map((s) => s.node) };""", {"flow": flow, "events": events})


@needs_node
def test_refused_run_draws_the_remediation_as_not_done(tmp_path):
    assert _steps(tmp_path, REFUSED) == NOT_RUN


@needs_node
def test_a_run_whose_remediation_ran_is_drawn_as_done(tmp_path):
    ran = [*RAN, {"node": "remediation", "update": {"phase": None, "remediation": {"status": "SUCCEEDED", "reason": ""}}}]
    assert _steps(tmp_path, ran)["remediation"] == "done"


@needs_node
def test_a_stopped_remediation_flow_node_keeps_its_stop_mark(tmp_path):
    """An aborted remediation node (the remediation-only flow's stop) keeps its stop mark even with the field."""
    ev = [{"node": "intake", "update": {"phase": "intake"}},
          {"node": "remediation", "update": {"phase": None, "aborted": "stopped by user (stop.request)", "not_started": True}}]
    assert _steps(tmp_path, ev, "remediation")["remediation"] == "stopped"


@needs_node
def test_a_skipped_remediation_node_is_drawn_as_not_done(tmp_path):
    """The scan settings are missing: the node ran, the remediation did not (`status: skipped`, no `not_started`)."""
    node = {"node": "remediation", "update": {"phase": None, "remediation": {"status": "skipped", "reason": "not_ready"}}}
    assert _steps(tmp_path, [*RAN, node]) == NOT_RUN


@needs_node
def test_the_skip_line_of_the_journal_draws_it_before_and_after_the_node(tmp_path):
    """A pod's run or a past run: the node event tells nothing, the journal line does. The other flow keeps its refusal mark."""
    node = {"node": "remediation", "update": {"phase": None}}
    assert _steps(tmp_path, [*RAN, SKIP, node]) == NOT_RUN and _steps(tmp_path, [*RAN, node, SKIP]) == NOT_RUN
    assert _steps(tmp_path, [RAN[0], SKIP], "remediation")["remediation"] != "skipped"


@needs_node
def test_past_run_rebuilt_from_the_journal_draws_the_same_picture(tmp_path):
    """The node events the server builds from a stored journal (here one written before the field existed)."""
    assert _steps(tmp_path, _past_run(tmp_path, REFUSED_OLD)) == NOT_RUN
