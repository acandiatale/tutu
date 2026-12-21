"""v2.1z-en part 2: the IVAS project name is a template (`remediation.ivas_project_name`, default
`{project}-{date}`): the entered project, one stamp per remediation, the earlier name as `{prefix}-{id}-{label}`."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from sbmig.core.config import PACKAGE_ROOT, RemediationConfig, load_config
from sbmig.remediations import graph
from sbmig.remediations import planner as planner_mod
from sbmig.remediations.ivas import PROJECT_NAME_MAX, name_project, name_stamp, project_name
from sbmig.remediations.models import RemediationState, RunPaths, read_json
from sbmig.web.contract import RequestRecord

from .test_integration import APP, LIB_VERSIONS, LIB_VULN, assert_succeeded_delivery, start, war_pom

WEB_ID = "myproj-20261221-153012-a1b2c3"
OLD = "{prefix}-{id}-{label}"


def local_epoch(text: str) -> float:
    return time.mktime(time.strptime(text, "%Y%m%d-%H%M%S"))


def build(template: str = "{project}-{date}", *, project="myproj", rid=WEB_ID, label="baseline", created=0.0,
          prefix="sbmig") -> str:
    return project_name(template, project=project, remediation_id=rid, label=label, created=created, prefix=prefix)


def request(run_dir, run_id=WEB_ID, project: str | None = "myproj", flow="remediation"):
    RequestRecord(run_id=run_id, accepted_at="2026-12-21T15:30:12Z", upload="myproj.zip", configs=[],
                  zip_sha256="0" * 64, config_digests={}, sbmig_version="test", mode="k8s-job", flow=flow,
                  project=project).write(run_dir)


def holder(tmp_path, rid: str, name: str = "source.zip", created: float = 0.0, **rem):
    paths = RunPaths(tmp_path / rid / "remediation")
    state = RemediationState(id=rid, name=name, created=created)
    return SimpleNamespace(state=state, paths=paths, rcfg=RemediationConfig(**rem))


# ---------------------------------------------------------------------------- the builder
def test_the_default_is_the_entered_project_and_the_date():
    assert build() == "myproj-20261221"
    assert build(label="final-r1") == "myproj-20261221"                    # one name for the baseline and the rescans


def test_the_earlier_template_gives_the_earlier_name_byte_for_byte():
    assert build(OLD, rid="rem-1") == "sbmig-rem-1-baseline"
    assert build(OLD, rid=WEB_ID, label="final-r2") == f"sbmig-{WEB_ID}-final-r2"
    assert build(OLD, rid="r1", prefix="x") == "x-r1-baseline"


def test_every_placeholder():
    assert build("{project}-{date}-{time}-{label}", label="final-r1") == "myproj-20261221-153012-final-r1"
    assert build("{prefix}.{id}_{date}") == f"sbmig.{WEB_ID}_20261221"


def test_the_stamp_is_the_run_id_or_the_creation_time():
    assert name_stamp(WEB_ID, 0.0) == ("20261221", "153012")
    created = local_epoch("20261130-235959")
    assert name_stamp("rem-1", created) == ("20261130", "235959")
    assert build(rid="rem-1", created=created) == "myproj-20261130"


def test_the_project_fallbacks():
    assert name_project("myproj", "x.zip", WEB_ID) == "myproj"
    assert name_project(None, "My Project v2.ZIP", "rem-1") == "My-Project-v2"
    assert name_project(None, "", "rem-1") == "rem-1"
    assert name_project("", "///", "rem 1") == "rem-1"


def test_values_never_bring_other_characters_and_the_name_is_cut():
    # a value only has its other characters replaced; nothing is stripped from it
    name = build(project="a b/c{date}", rid="rem-1")
    assert name.startswith("a-b-c-date--") and len(name) == len("a-b-c-date--") + 8 and "{" not in name
    long = build(project="p" * 120)
    assert len(long) == PROJECT_NAME_MAX and long == "p" * PROJECT_NAME_MAX
    cut = build("{project}-{date}", project="q" * 99)                      # the cut lands on the dash
    assert cut == "q" * 99 and not cut.endswith(("-", "_", "."))
    assert build("{id}.", rid="rem-1") == "rem-1"


@pytest.mark.parametrize("template", ["", "{date}", "{time}-{label}", "{project} {date}", "{project}/x", "{foo}-{id}",
                                      "{Project}", "{project", "프로젝트-{id}", "{project}-{date}\n"])
def test_a_wrong_template_is_refused_at_load(template):
    with pytest.raises(ValidationError, match="remediation.ivas_project_name"):
        RemediationConfig(ivas_project_name=template)


def test_the_setting_from_the_environment_is_text(monkeypatch):
    from sbmig.core import config as config_mod
    for key in [k for k in config_mod.os.environ if k.startswith("SBMIG_") and "__" in k]:
        monkeypatch.delenv(key)
    yml = PACKAGE_ROOT / "config" / "artifacts.local-e2e.yml"
    assert load_config(yml).remediation.ivas_project_name == "{project}-{date}"
    for value, want in (("{project}-{date}-{time}-{label}", "{project}-{date}-{time}-{label}"),
                        ('"{prefix}-{id}-{label}"', OLD), ("{id}", "{id}")):
        monkeypatch.setenv("SBMIG_REMEDIATION__IVAS_PROJECT_NAME", value)
        assert load_config(yml).remediation.ivas_project_name == want
    monkeypatch.setenv("SBMIG_REMEDIATION__IVAS_PROJECT_NAME", "{project} {date}")
    with pytest.raises(ValidationError, match="remediation.ivas_project_name"):
        load_config(yml)


def test_the_setting_is_not_in_the_policy_hash():
    def cfg(t: str):
        return SimpleNamespace(remediation=RemediationConfig(ivas_project_name=t), artifacts=None)
    assert planner_mod.policy_hash(cfg("{project}-{date}")) == planner_mod.policy_hash(cfg(OLD))


# ---------------------------------------------------------------------------- the graph's one rule
def test_the_graph_reads_the_entered_project_like_the_report_title(tmp_path):
    h = holder(tmp_path, WEB_ID)
    request(h.paths.root.parent, project="Order_Admin-2")
    assert graph.ivas_project_name(h, "baseline") == "Order_Admin-2-20261221"
    # no entered project in an older request.json: the front of the web run id
    h2 = holder(tmp_path / "older", WEB_ID)
    request(h2.paths.root.parent, project=None)
    assert graph.ivas_project_name(h2, "final-r1") == "myproj-20261221"


def test_without_web_traces_the_name_and_then_the_id(tmp_path):
    created = local_epoch("20261221-235959")
    h = holder(tmp_path, "rem-20261221-x", name="shop-api.zip", created=created)
    assert graph.ivas_project_name(h, "baseline") == "shop-api-20261221"
    h = holder(tmp_path, "rem-7", name="", created=created)
    assert graph.ivas_project_name(h, "baseline") == "rem-7-20261221"
    h = holder(tmp_path, "rem-7", created=created, ivas_project_name=OLD)
    assert graph.ivas_project_name(h, "final-r1") == "sbmig-rem-7-final-r1"


def test_another_pod_on_another_day_builds_the_same_name(tmp_path, monkeypatch):
    created = local_epoch("20261221-235959")
    first = graph.ivas_project_name(holder(tmp_path, "rem-7", name="shop.zip", created=created), "baseline")
    monkeypatch.setattr(time, "time", lambda: created + 86400 * 3)            # a resume three days later
    again = graph.ivas_project_name(holder(tmp_path, "rem-7", name="shop.zip", created=created), "final-r1")
    assert first == again == "shop-20261221"


# ---------------------------------------------------------------------------- whole runs on the fake IVAS
@pytest.mark.parametrize("flow", ["remediation", "full"])
def test_a_web_run_uploads_under_the_entered_project_and_its_date(tmp_path, flow):
    env = start(tmp_path, {"pom.xml": war_pom(), **APP}, vulns=LIB_VULN, versions=LIB_VERSIONS, run_id=WEB_ID)
    request(env.paths.root.parent, flow=flow)
    out = env.run()
    assert_succeeded_delivery(env, out)
    assert env.ivas.names == ["myproj-20261221", "myproj-20261221"]
    assert read_json(env.paths.scan("baseline"))["receipt"]["project_name"] == "myproj-20261221"


def test_the_earlier_template_in_a_whole_run(tmp_path):
    env = start(tmp_path, {"pom.xml": war_pom(), **APP}, vulns=LIB_VULN, versions=LIB_VERSIONS,
                ivas_project_name=OLD)
    out = env.run()
    assert_succeeded_delivery(env, out)
    assert env.ivas.names == ["sbmig-rem-1-baseline", "sbmig-rem-1-final-r1"]


def test_a_stored_receipt_keeps_its_name_and_the_next_upload_uses_the_new_template(tmp_path):
    """A run stopped after the baseline upload under the earlier template resumes by ids (nothing uploaded again,
    the receipt keeps its name) and uploads its rescan under the template it now finds."""
    env = start(tmp_path, {"pom.xml": war_pom(), **APP}, vulns=LIB_VULN, versions=LIB_VERSIONS,
                ivas_project_name=OLD)
    env.state.created = local_epoch("20261221-120000")

    def stop_once(aid: str, k: int) -> None:
        if aid == "anl-1" and k == 1:
            env.rec.stop_flag = True
    env.ivas.on_status = stop_once
    out = env.run()
    assert out.status == "STOPPED" and "baseline" in out.pending_receipt, (out.status, out.reason)
    assert out.pending_receipt["baseline"]["project_name"] == "sbmig-rem-1-baseline"
    env.rec.stop_flag = False
    env.cfg.remediation = env.cfg.remediation.model_copy(update={"ivas_project_name": "{project}-{date}"})
    env.state = graph.run_remediation(out, env.paths, env.cfg, env.comps, save=env.rec.save,
                                      journal=env.rec.journal, stop=env.rec.stop)
    assert_succeeded_delivery(env, env.state)
    assert env.ivas.names == ["sbmig-rem-1-baseline", "app-20261221"]
    assert read_json(env.paths.scan("baseline"))["receipt"]["project_name"] == "sbmig-rem-1-baseline"


def test_a_refused_upload_stays_what_it_is(tmp_path):
    """IVAS refusing a name (e.g. 409 "name already exists") is a clear 4xx: nothing is re-sent, the run ends
    INCOMPLETE scan_incomplete, and the scan's note carries IVAS's answer for the operator."""
    from .test_integration import Resp
    env = start(tmp_path, {"pom.xml": war_pom(), **APP}, vulns=LIB_VULN, versions=LIB_VERSIONS)
    real = env.ivas.request

    def refuse(method, url, **kw):
        if method == "POST" and url.endswith("/projects/SELF/sourcecode"):
            kw["data"].read()
            env.ivas.calls.append((method, "/projects/SELF/sourcecode"))
            return Resp(409, {"message": "project name already exists"})
        return real(method, url, **kw)
    env.ivas.request = refuse
    out = env.run()
    assert (out.status, out.reason) == ("INCOMPLETE", "scan_incomplete"), (out.status, out.reason, out.message)
    assert out.message == "baseline scan incomplete: http_error"
    assert env.ivas.calls.count(("POST", "/projects/SELF/sourcecode")) == 1
    scan = read_json(env.paths.scan("baseline"))
    assert scan["incomplete_reasons"] == ["http_error"] and scan["receipt"] is None
    note = next(n for n in scan["notes"] if "upload failed" in n)
    assert note == ('upload failed before IVAS accepted it (upload_rejected): IVAS upload rejected: HTTP 409: '
                    '{"message": "project name already exists"}')


# ---------------------------------------------------------------------------- values as entered, and names every run shares
def test_entered_projects_that_differ_at_the_end_stay_different():
    names = [build(project=p) for p in ("abc", "abc_", "abc-")]
    assert names == ["abc-20261221", "abc_-20261221", "abc--20261221"]
    thirty = "a" * 29 + "_"                                     # runs.PROJECT_RE allows 30 characters ending in _
    assert build(project=thirty) == thirty + "-20261221"
    assert build("{project}", project="abc_") == "abc"          # only the RENDERED name loses a trailing _ - .
    assert build(OLD, rid="rem-1") == "sbmig-rem-1-baseline"
    assert build(OLD, rid=WEB_ID, label="final-r1") == f"sbmig-{WEB_ID}-final-r1"


def test_a_value_without_a_letter_or_digit_counts_as_no_name():
    assert name_project("_-_", "", "rem-1") == "rem-1"
    assert name_project(None, ".zip", "rem-1") == "rem-1"


def test_the_shared_default_names_count_as_no_name(tmp_path):
    from sbmig.remediations.chain import SOURCE_NAME
    from sbmig.remediations.service import DEFAULT_UPLOAD_NAME
    created = local_epoch("20261221-101010")
    cli = "run-20261221-153012-0f9a"
    assert graph.ivas_project_name(holder(tmp_path, cli, name=SOURCE_NAME), "baseline") == f"{cli}-20261221"
    other = "run-20261221-160000-1b2c"
    assert graph.ivas_project_name(holder(tmp_path, other, name=SOURCE_NAME), "baseline") == f"{other}-20261221"
    a = graph.ivas_project_name(holder(tmp_path, "r20261221-101010-abc123", name=DEFAULT_UPLOAD_NAME,
                                       created=created), "baseline")
    b = graph.ivas_project_name(holder(tmp_path, "r20261221-101010-def456", name=DEFAULT_UPLOAD_NAME,
                                       created=created), "baseline")
    assert (a, b) == ("r20261221-101010-abc123-20261221", "r20261221-101010-def456-20261221")
    # a name of its own still wins over the id
    assert graph.ivas_project_name(holder(tmp_path, "r1", name="shop.zip", created=created), "baseline") == \
        "shop-20261221"


def test_a_web_run_with_an_older_request_json_uses_the_front_of_its_id(tmp_path):
    h = holder(tmp_path, WEB_ID)
    request(h.paths.root.parent, project=None)
    assert graph.ivas_project_name(h, "baseline") == "myproj-20261221"


def test_a_whole_run_chained_without_web_traces_names_by_the_id(tmp_path):
    from sbmig.remediations.chain import SOURCE_NAME
    names = []
    for rid in ("run-20261221-153012-0f9a", "run-20261221-160000-1b2c"):
        env = start(tmp_path / rid, {"pom.xml": war_pom(), **APP}, vulns=LIB_VULN, versions=LIB_VERSIONS, run_id=rid)
        env.state.name = SOURCE_NAME
        out = env.run()
        assert_succeeded_delivery(env, out)
        names.append(env.ivas.names)
    assert names == [["run-20261221-153012-0f9a-20261221"] * 2, ["run-20261221-160000-1b2c-20261221"] * 2]
