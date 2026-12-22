"""The third value of `framework_mode`, `upgrade` (docs/FW-UPGRADE.md section 11, docs/INTERFACES.md "v2.1z-cn"), on the web side:
`GET /api/configs` says whether the server can upgrade (`framework.upgrade_available`) and reports the effective
default (`mode`: a default that is not available reads `reduced`); a chosen `upgrade` the configs cannot run is
refused with 400 and a Korean sentence before the body is read (and again by `start_file`); the value travels like
`convert` (Run, request.json, Job env, Worker command, status, listing); an upgraded run's status carries `upgrade`
(report.json, before it the journal event `framework_upgraded`). The page offers the options in the order
upgrade-or-reduced, then convert."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import sbmig.web
from sbmig.core.config import PACKAGE_ROOT, load_config
from sbmig.web import RunManager, contract, create_app, worker
from sbmig.web.contract import RUN_LABEL, RequestRecord
from sbmig.web.runs import (FRAMEWORK_MODE_UNKNOWN_KO, FRAMEWORK_UPGRADE_UNAVAILABLE_KO, FrameworkModeError,
                            check_framework_mode,
                            effective_default_mode, mode_unavailable, upgrade_available)

from .test_app import _sse, _zip_bytes, fake_body
from .test_jobmode_hardening import ZIP, Cluster, _mgr
from .test_worker_env_pin import MAIN_KB, SHARED, _rewrite_record, fake_child, pin, setup, worker_env  # noqa: F401
from .uploads import runs_url

PAGE = (Path(sbmig.web.__file__).parent / "static" / "index.html").read_text(encoding="utf-8")
SCRIPT = PAGE.split("<script>", 1)[1].split("</script>", 1)[0]
E2E = "artifacts.local-e2e.yml"
FW_YML = 'framework:\n  artifacts: ["example-fw-core"]\n'
CONFIGS = [E2E, "site.yml"]
CFG_Q = "configs=" + ",".join(CONFIGS)
# the upgrade is available only with upgrade.min_version (docs/FW-UPGRADE.md section 1); the stand-in's Boot line
# starts at 2.0.0
MIN = 'upgrade:\n  min_version: "2.0.0"\n'
FW_UP = FW_YML + MIN
NO_UPGRADE = 'upgrade:\n  enabled: false\n  min_version: "2.0.0"\n'
NO_CONVERT = "convert:\n  enabled: false\n"


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setenv("SBMIG_JOB_POLL_S", "0.05")
    monkeypatch.delenv(contract.MAX_PARALLEL_ENV, raising=False)
    for key in ("SBMIG_FRAMEWORK__ARTIFACTS", "SBMIG_FRAMEWORK__NAME", "SBMIG_FRAMEWORK__MODE", "SBMIG_FRAMEWORK",
                "SBMIG_CONVERT__ENABLED", "SBMIG_CONVERT", "SBMIG_UPGRADE__ENABLED", "SBMIG_UPGRADE",
                "SBMIG_UPGRADE__FIX_LOOP", contract.FRAMEWORK_MODE_ENV):
        monkeypatch.delenv(key, raising=False)


def _repo(root: Path, site: str = FW_UP) -> Path:
    repo = root / "repo"
    (repo / "config").mkdir(parents=True)
    shutil.copy(PACKAGE_ROOT / "config" / E2E, repo / "config" / E2E)
    (repo / "config" / "site.yml").write_text(site, encoding="utf-8")
    return repo


def _cfg(tmp_path: Path, site: str):
    repo = _repo(tmp_path / str(len(list(tmp_path.iterdir()))), site)
    return load_config(*[repo / "config" / c for c in CONFIGS], repo_root=repo)


def _fw(tmp_path: Path, site: str) -> dict:
    root = tmp_path / str(len(list(tmp_path.iterdir())))
    return TestClient(create_app(root / "out", _repo(root, site), default_configs=CONFIGS)).get(
        "/api/configs").json()["framework"]


def _client(tmp_path: Path, monkeypatch, site: str = FW_UP) -> TestClient:
    monkeypatch.setattr(RunManager, "_run_thread_body", fake_body)
    return TestClient(create_app(tmp_path / "out", _repo(tmp_path, site), default_configs=CONFIGS))


def _post(client: TestClient, query: str):
    return client.post(runs_url(query), content=_zip_bytes(), headers={"Content-Type": "application/zip"})


def _env(manifest: dict) -> dict[str, str]:
    return {e["name"]: e.get("value") for e in manifest["spec"]["template"]["spec"]["containers"][0]["env"]}


@pytest.fixture
def managers():
    made: list[RunManager] = []
    yield made
    for mgr in made:
        mgr.shutdown("test teardown")
        for run in list(mgr.runs.values()):
            run.done.wait(10)


# ---------------------------------------------------------------- availability
def test_upgrade_available_needs_the_switch_the_min_version_and_a_name(tmp_path: Path):
    assert upgrade_available(_cfg(tmp_path, FW_UP)) is True
    assert upgrade_available(_cfg(tmp_path, FW_YML)) is False      # the shipped default: no min_version
    assert upgrade_available(_cfg(tmp_path, FW_YML + 'upgrade:\n  min_version: "  "\n')) is False
    assert upgrade_available(_cfg(tmp_path, FW_YML + NO_UPGRADE)) is False
    # a glob names no artifact, so no display name: the engine cannot upgrade either
    assert upgrade_available(_cfg(tmp_path, 'framework:\n  artifacts: ["example-fw-*"]\n' + MIN)) is False
    assert upgrade_available(_cfg(tmp_path, "x: 1\n")) is False
    assert upgrade_available(object()) is False                    # a config of the wrong shape never raises


@pytest.mark.parametrize("site,upgrade,convert", [
    (FW_UP, True, True),
    (FW_UP + NO_CONVERT, True, False),
    (FW_YML + NO_UPGRADE, False, True),
    (FW_YML, False, True),                                          # no min_version: as before the feature
    (FW_YML + NO_UPGRADE + NO_CONVERT, False, False),
])
def test_configs_report_each_availability_combination(tmp_path: Path, site: str, upgrade: bool, convert: bool):
    fw = _fw(tmp_path, site)
    assert fw["configured"] is True and fw["name"] == "Example"
    assert fw["upgrade_available"] is upgrade and fw["convert_available"] is convert
    # default.yml's framework.mode is upgrade; a server that cannot upgrade reads reduced
    assert fw["mode"] == ("upgrade" if upgrade else "reduced")
    # default.yml's upgrade.fix_loop is true; it reads false while the upgrade is not available
    assert fw["upgrade_fix_loop"] is upgrade


def test_a_server_without_min_version_reads_as_before_the_feature(tmp_path: Path):
    """Compared with the configs answer before the upgrade existed: only the two new keys, both false."""
    fw = _fw(tmp_path, FW_YML)
    assert fw == {"configured": True, "name": "Example", "fix_loop": False, "remediation_always": fw["remediation_always"],
                  "convert_available": True, "mode": "reduced", "upgrade_available": False, "upgrade_fix_loop": False}
    # and a server whose default says upgrade without min_version: the effective default is reduced
    assert _fw(tmp_path, FW_YML + "  mode: upgrade\n")["mode"] == "reduced"


def test_configs_without_a_framework_offer_nothing(tmp_path: Path):
    fw = _fw(tmp_path, "x: 1\n")
    assert fw["configured"] is False and fw["upgrade_available"] is False and fw["convert_available"] is False
    assert fw["mode"] == "reduced"


@pytest.mark.parametrize("site,mode", [
    (FW_YML + "  mode: upgrade\n" + MIN, "upgrade"),
    (FW_YML + "  mode: upgrade\n", "reduced"),                     # no min_version
    (FW_YML + "  mode: upgrade\n" + NO_UPGRADE, "reduced"),         # unavailable default reads reduced
    ('framework:\n  artifacts: ["example-fw-*"]\n  mode: upgrade\n' + MIN, "reduced"),
    (FW_YML + "  mode: convert\n" + NO_CONVERT, "reduced"),
    (FW_YML + "  mode: convert\n" + NO_UPGRADE, "convert"),
    (FW_YML + "  mode: reduced\n", "reduced"),
])
def test_configs_report_the_effective_default(tmp_path: Path, site: str, mode: str):
    assert _fw(tmp_path, site)["mode"] == mode
    assert effective_default_mode(_cfg(tmp_path, site)) == mode


def test_upgrade_fix_loop_is_reported(tmp_path: Path):
    assert _fw(tmp_path, FW_YML + 'upgrade:\n  fix_loop: false\n  min_version: "2.0.0"\n')["upgrade_fix_loop"] is False


def test_check_framework_mode_knows_upgrade():
    assert check_framework_mode("upgrade") == "upgrade"
    assert check_framework_mode("upgrade", "remediation") == ""
    with pytest.raises(FrameworkModeError) as e:
        check_framework_mode("Upgrade")
    assert "reduced, convert, upgrade" in str(e.value)


def test_mode_unavailable_per_mode(tmp_path: Path):
    off = _cfg(tmp_path, FW_YML + NO_UPGRADE + NO_CONVERT)
    assert mode_unavailable("", off) is None and mode_unavailable("reduced", off) is None
    assert mode_unavailable("upgrade", off).message_ko == FRAMEWORK_UPGRADE_UNAVAILABLE_KO
    assert "전환" in mode_unavailable("convert", off).message_ko
    on = _cfg(tmp_path, FW_UP)
    assert mode_unavailable("upgrade", on) is None and mode_unavailable("convert", on) is None


# ---------------------------------------------------------------- refusal before the body
@pytest.mark.parametrize("site", [FW_YML, FW_YML + NO_UPGRADE, "x: 1\n", 'framework:\n  artifacts: ["example-fw-*"]\n' + MIN])
def test_an_unavailable_upgrade_is_refused_before_the_body(tmp_path: Path, monkeypatch, site: str):
    client = _client(tmp_path, monkeypatch, site)
    opened: list[int] = []
    real = RunManager.incoming_path
    monkeypatch.setattr(RunManager, "incoming_path", lambda self: opened.append(1) or real(self))
    r = _post(client, f"name=p.zip&{CFG_Q}&framework_mode=upgrade")
    assert r.status_code == 400 and r.json()["field"] == "framework_mode"
    assert "framework_mode=upgrade" in r.json()["error"]
    assert r.json()["message_ko"] == FRAMEWORK_UPGRADE_UNAVAILABLE_KO
    assert "업그레이드" in r.json()["message_ko"] and r.json()["message_ko"].endswith("골라 주세요.")
    # a requester never reads a config key
    assert not any(k in r.json()["message_ko"] for k in ("min_version", "enabled", "upgrade.", "yml"))
    assert opened == []                                            # no body byte was written anywhere
    assert client.get("/api/runs").json()["runs"] == []
    # the other values are still accepted there, and the remediation flow drops the value
    assert _post(client, f"name=p.zip&{CFG_Q}&framework_mode=reduced").status_code == 202
    assert _post(client, f"name=p.zip&{CFG_Q}&flow=remediation&framework_mode=upgrade").status_code == 202


def test_start_file_refuses_an_unavailable_upgrade_too(tmp_path: Path):
    mgr = RunManager(tmp_path / "out", _repo(tmp_path, FW_YML + NO_UPGRADE))
    with pytest.raises(FrameworkModeError) as e:
        mgr.start(_zip_bytes(), "p.zip", CONFIGS, framework_mode="upgrade")
    assert e.value.message_ko == FRAMEWORK_UPGRADE_UNAVAILABLE_KO
    assert not any((tmp_path / "out").glob("p-*"))


def test_upgrade_is_accepted_where_convert_is_off(tmp_path: Path, monkeypatch):
    client = _client(tmp_path, monkeypatch, FW_UP + NO_CONVERT)
    assert _post(client, f"name=p.zip&{CFG_Q}&framework_mode=upgrade").status_code == 202
    assert _post(client, f"name=p.zip&{CFG_Q}&framework_mode=convert").status_code == 400


# ---------------------------------------------------------------- in-process: stored, status, listing
def test_in_process_records_upgrade_in_status_and_listing(tmp_path: Path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    mgr = client.app.state.manager
    rid = _post(client, f"name=p.zip&{CFG_Q}&framework_mode=upgrade").json()["run_id"]
    _sse(client, rid)
    assert mgr.runs[rid].framework_mode == "upgrade"
    assert client.get(f"/api/runs/{rid}").json()["framework_mode"] == "upgrade"
    row = next(r for r in client.get("/api/runs").json()["runs"] if r["run_id"] == rid)
    assert row["framework_mode"] == "upgrade"
    assert json.loads((mgr.run_dir(rid) / "web-status.json").read_text(encoding="utf-8"))["framework_mode"] == "upgrade"
    mgr.runs.pop(rid)                                              # evicted: read back from the run folder
    assert mgr.status(rid)["framework_mode"] == "upgrade"


def test_in_process_passes_upgrade_to_the_engine(tmp_path: Path, monkeypatch):
    import sbmig.graph as graph_mod

    seen: list[dict] = []

    def fake_stream(orch, stop_after=None, **kw):
        seen.append(kw)
        yield "intake", {}
        yield "finalize", {}

    monkeypatch.setattr(graph_mod, "stream_graph", fake_stream)
    mgr = RunManager(tmp_path / "out", _repo(tmp_path))
    rid = mgr.start(_zip_bytes(), "p.zip", CONFIGS, framework_mode="upgrade")
    assert mgr.runs[rid].done.wait(15)
    assert seen == [{"framework_mode": "upgrade"}]


# ---------------------------------------------------------------- Job mode and the Worker
def test_job_mode_pins_upgrade_and_sets_the_job_env(tmp_path: Path, managers):
    out = tmp_path / "out"
    cluster = Cluster(out)
    managers.append(mgr := _mgr(tmp_path, _repo(tmp_path), cluster))
    a = mgr.start(ZIP, "a.zip", CONFIGS, framework_mode="upgrade")
    b = mgr.start(ZIP, "b.zip", CONFIGS, flow="remediation", framework_mode="upgrade")
    for rid in (a, b):
        assert mgr.runs[rid].done.wait(10)
    assert [RequestRecord.read(out / r).framework_mode for r in (a, b)] == ["upgrade", ""]
    envs = {m["metadata"]["labels"][RUN_LABEL]: _env(m) for m in cluster.created}
    assert envs[a][contract.FRAMEWORK_MODE_ENV] == "upgrade"
    assert contract.FRAMEWORK_MODE_ENV not in envs[b]
    assert mgr.status(a)["framework_mode"] == "upgrade" and "framework_mode" not in mgr.status(b)
    rows = {r["run_id"]: r for r in mgr.list_runs()}
    assert rows[a]["framework_mode"] == "upgrade"


def test_worker_command_carries_upgrade():
    base = ("py", "z.zip", ["c.yml"], Path("p.yml"), "/out", "rid", None, None)
    assert worker.build_command(*base, framework_mode="upgrade")[-2:] == ["--framework-mode", "upgrade"]
    cmd = worker.build_command(*base, flow="remediation", framework_mode="upgrade")
    assert "--framework-mode" not in cmd


def test_worker_record_check_accepts_upgrade():
    rec = RequestRecord(run_id="r", accepted_at="t", upload="u", configs=[], zip_sha256="x", config_digests={},
                        sbmig_version="v", mode="k8s-job", flow="full", framework_mode="upgrade")
    assert worker.record_value_problems(rec) == []


def test_worker_runs_upgrade(setup):
    _rewrite_record(setup, {"framework_mode": "upgrade"})
    pin(setup, {**SHARED, **MAIN_KB})
    calls: list = []
    assert worker.main(environ=worker_env(setup, SBMIG_FRAMEWORK_MODE="upgrade"), run_child=fake_child(0, calls)) == 0
    (cmd, _cwd, _env_), = calls
    assert cmd[cmd.index("--framework-mode") + 1] == "upgrade"


def test_worker_refuses_upgrade_that_request_json_does_not_carry(setup):
    _rewrite_record(setup, {"framework_mode": "reduced"})
    pin(setup, {**SHARED, **MAIN_KB})
    calls: list = []
    assert worker.main(environ=worker_env(setup, SBMIG_FRAMEWORK_MODE="upgrade"), run_child=fake_child(0, calls)) == 3
    assert not calls


# ---------------------------------------------------------------- status of an upgraded run
UPGRADE = {"upgraded": True, "framework": "Example", "from_version": "1.0.0", "to_version": "2.0.0",
           "boot_version": "4.1.0", "commit": "abc",
           "modules": [{"path": ".", "web": "false", "packaging": "pom"}, {"path": "shop-web", "web": "true",
                                                                           "packaging": "war"}],
           "counts": {"xml_imported": 2}, "items": [{"code": "XML_BEANS_KEPT", "file": "a.xml", "what": "x"}],
           "items_total": 5, "kept_xml": ["a.xml"], "removed": ["web.xml"], "errors": []}
SHOWN = {"state": "upgraded", "reason": "", "detail": "", "kind": "application", "dry_run": False, "interrupted": False,
         "after_recipes": False, "tree": "", "framework": "Example", "from_version": "1.0.0", "to_version": "2.0.0",
         "boot_version": "4.1.0", "modules": [".", "shop-web"], "items_total": 5}
PLANNED = {"event": "framework_upgrade_planned", "framework": "Example", "from_version": "1.0.0",
           "to_version": "2.0.0", "boot_version": "4.1.0", "source": "upgrade.version"}
FW = {"scope": "jdk-jakarta", "name": "Example", "fix_loop": True, "way": "upgrade"}
LIVE = {"event": "job_created", "job": "sbmig-x"}                   # no ts: a Job that still runs (`_journal_job`)
BUILD = {"command": "mvn", "ok": False, "exit_code": 1}


def _run_dir(tmp_path: Path, rid: str) -> Path:
    rd = tmp_path / "out" / rid
    rd.mkdir(parents=True)
    return rd


def _journal(rd: Path, *events: dict) -> None:
    with open(rd / "journal.jsonl", "a", encoding="utf-8") as fh:
        for ev in events:
            fh.write(json.dumps(ev) + "\n")


def _report(rd: Path, **data) -> None:
    (rd / "report.json").write_text(json.dumps({"success": True, "framework_mode": "upgrade", **data}),
                                    encoding="utf-8")


def _local(tmp_path: Path) -> RunManager:
    return RunManager(tmp_path / "out", _repo(tmp_path))


def test_status_of_an_upgraded_run_from_the_report(tmp_path: Path):
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "up")
    _report(rd, upgrade=UPGRADE, profile={"framework": FW}, final_build=BUILD)
    st = mgr.status("up")
    # the record's root module lost its web.xml, `shop-web` did not: one application, not the whole project
    assert st["upgrade"] == {**SHOWN, "ended": "", "built": True, "converted": False, "whole": False,
                             "applications": ["."]} and st["framework_mode"] == "upgrade"
    assert st["framework"]["scope"] == "jdk-jakarta"                  # still the reduced scope: no restructure
    assert "conversion" not in st


# the engine's current hand-over lines (`sbmig.loop.upgrade`) and the older wordings stored by earlier runs
_OLD_LINES = {
    "nothing to upgrade": [
        "framework upgrade found nothing to upgrade (the project is already on the framework's Spring Boot line and "
        "in Spring Boot style): the project was left as uploaded and migrated as with the way 'reduced'",
        "framework upgrade found nothing to upgrade (the project is already on the framework's Spring Boot line): "
        "the project was left as uploaded and migrated as with the way 'reduced'"],
    "nothing to change": [
        "framework upgrade found nothing to change for the framework's Spring Boot line: the project was left as the "
        "recipes made it and migrated as with the way 'reduced'"],
    "no root pom": [
        "framework upgrade was not applied: the project has no root pom.xml, so sbmig could not find the framework's "
        "declaration to raise; the run was done the way 'reduced' (JDK 21 and Jakarta only)",
        "framework upgrade could not look at the project: it has no root pom.xml, so sbmig cannot tell whether it "
        "uses the framework; the project was migrated as an ordinary project"],
    "not declared in a pom": [
        "framework upgrade was not applied: no pom of the project declares the framework (the analysis found it "
        "another way: a bundled jar, a parent pom outside the project or a transitive dependency), so there is no "
        "framework version to raise; the run was done the way 'reduced' (JDK 21 and Jakarta only)"],
    "recipes did not run": [
        "framework upgrade was not applied: the JDK 21 / Jakarta recipes did not run on the project, and the "
        "framework's Spring Boot line needs the project's sources on jakarta; the framework keeps its version and "
        "the run was done the way 'reduced'"],
}


def _skip_cases() -> list[tuple[str, str]]:
    from sbmig.loop import upgrade as up
    cases = [(up.skipped_line(code), code) for code in up.SKIP_REASONS if up.skipped_line(code)]
    # the step skips end with the recipes the run applied, or with "no recipes ran"
    for code in ("nothing to change", "recipes did not run"):
        cases.append((up.skipped_line(code, ["org.openrewrite.java.migrate.UpgradeToJava21",
                                             "org.openrewrite.java.spring.boot4.UpgradeSpringBoot_4_0"]), code))
        cases.append((up.skipped_line(code, []), code))
    cases += [(line, code) for code, lines in _OLD_LINES.items() for line in lines]
    return cases + [("", "")]


@pytest.mark.parametrize("line,code", _skip_cases())
def test_status_of_a_skipped_upgrade_from_the_report(tmp_path: Path, line: str, code: str):
    """The state of a skipped run is found from the hand-over line, in the current and in the older wordings."""
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "skip")
    _report(rd, upgrade={**UPGRADE, "upgraded": False}, manual_followups=[line] if line else [])
    st = mgr.status("skip")
    assert st["upgrade"]["state"] == "skipped" and st["upgrade"]["reason"] == code
    assert st["framework_mode"] == "upgrade"


@pytest.mark.parametrize("code", ["no root pom", "not declared in a pom", "recipes did not run"])
def test_status_of_a_skip_without_a_record_from_the_report(tmp_path: Path, code: str):
    from sbmig.loop import upgrade as up
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "norec")
    _report(rd, manual_followups=[up.skipped_line(code, [])])        # no report.upgrade for these skips
    assert mgr.status("norec")["upgrade"]["reason"] == code


@pytest.mark.parametrize("tail,tree,after", [
    ("the project was left as the recipes left it", "kept", True),
    ("the project was put back as the recipes left it", "restored", True),
    ("the files could not all be put back; the copies are in /x (a.xml)", "lost", False),
    ("the project was left as uploaded", "kept", False),
])
def test_status_of_a_stopped_upgrade_from_the_report(tmp_path: Path, tail: str, tree: str, after: bool):
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "stop")
    _report(rd, success=False, flags=["aborted:upgrade-failed"], profile={"framework": FW},
            manual_followups=[f"run aborted: framework upgrade failed: ValueError: x — {tail}"])
    u = mgr.status("stop")["upgrade"]
    assert (u["state"], u["tree"], u["after_recipes"], u["framework"]) == ("failed", tree, after, "Example")
    assert u["ended"] == "aborted"


def test_status_follows_the_journal_through_the_new_order(tmp_path: Path):
    """planned at intake (before `plan`), applied by the step after `plan`: the scan reads past `plan` until the
    step's event arrives, and the card never says "raised" before it."""
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "live")
    _journal(rd, LIVE, {"event": "intake"}, PLANNED,
             {"event": "framework_project", "scope": "jdk-jakarta", "name": "Example"})
    assert mgr.status("live")["state"] == "running"
    assert mgr.status("live")["upgrade"]["state"] == "planned"
    _journal(rd, {"event": "plan", "scope": "jdk-jakarta", "steps": []}, {"event": "phase_start", "phase": "transform"})
    u = mgr.status("live")["upgrade"]
    assert (u["state"], u["to_version"], u["boot_version"], u["ended"], u["built"]) == (
        "planned", "2.0.0", "4.1.0", None, None)
    _journal(rd, {"event": "framework_upgraded", "framework": "Example", "from_version": "1.0.0", "to_version": "2.0.0",
                  "boot_version": "4.1.0", "modules": ["shop-web", 7, {"path": ""}], "items_total": "many", "items": 3})
    # the journal event carries only a count of removed files: the kind is not known yet
    assert mgr.status("live")["upgrade"] == {**SHOWN, "kind": "", "modules": ["shop-web"], "items_total": 3,
                                             "ended": None, "built": None, "converted": None}
    _report(rd, success=False, upgrade=UPGRADE, final_build=BUILD,
            phases=[{"phase": "transform", "rewrite_results": [{"ok": True}]}])
    assert mgr.status("live")["upgrade"] == {**SHOWN, "ended": "", "built": True, "whole": False,  # the report fills
                                             "applications": ["."],                       # the details
                                             "converted": True}


# ---------------------------------------------------------------- a planned upgrade whose run ended before the step
def _planned_run(tmp_path: Path, rid: str, report: dict | None = None, web: dict | None = None,
                 extra: tuple = ()) -> dict:
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, rid)
    _journal(rd, {"event": "intake"}, PLANNED, {"event": "plan", "steps": []}, *extra)
    if report is not None:
        _report(rd, **report)
    if web is not None:
        (rd / "web-status.json").write_text(json.dumps({"flow": "full", "framework_mode": "upgrade", **web}),
                                            encoding="utf-8")
    return mgr.status(rid)["upgrade"]


def test_stop_after_before_the_step_is_not_applied(tmp_path: Path):
    """`--stop-after plan` with an upgrade planned and report.upgrade empty reads as not applied."""
    u = _planned_run(tmp_path, "sa", {"success": False, "flags": ["framework-project", "stopped-after-plan"],
                                      "profile": {"framework": FW}}, {"exit_code": 2})
    assert (u["state"], u["ended"], u["built"]) == ("not_applied", "stop_after", False)
    assert u["to_version"] == "2.0.0"


def test_user_stop_between_stages_is_not_applied(tmp_path: Path):
    u = _planned_run(tmp_path, "us", {"success": False, "flags": ["aborted"], "profile": {"framework": FW},
                                      "manual_followups": ["run aborted: stopped by user (stop.request)"]},
                     {"exit_code": 3, "stop_requested": True})
    assert (u["state"], u["ended"]) == ("not_applied", "user_stop")


def test_an_abort_in_the_recipes_is_not_applied(tmp_path: Path):
    u = _planned_run(tmp_path, "ab", {"success": False, "flags": ["aborted", "aborted:recipe-missing"],
                                      "profile": {"framework": FW},
                                      "manual_followups": ["run aborted: recipe id not found: x"]}, {"exit_code": 3})
    assert (u["state"], u["ended"], u["built"]) == ("not_applied", "aborted", False)


def test_a_process_that_died_is_not_applied(tmp_path: Path):
    """No report, no status file, no live Job: the folder's state is unknown and the run is over."""
    u = _planned_run(tmp_path, "died")
    assert (u["state"], u["ended"], u["built"]) == ("not_applied", "interrupted", False)


def test_a_planned_upgrade_without_journal_events_reads_from_the_report(tmp_path: Path):
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "nojournal")
    _report(rd, success=False, flags=["stopped-after-analyze"], profile={"framework": FW})
    u = mgr.status("nojournal")["upgrade"]
    assert (u["state"], u["ended"]) == ("not_applied", "stop_after")


def test_an_applied_upgrade_whose_run_ended_before_the_build(tmp_path: Path):
    """Applied, then `--stop-after transform`: no final build, `built` is false."""
    up_ev = {"event": "framework_upgraded", "framework": "Example", "from_version": "1.0.0", "to_version": "2.0.0",
             "boot_version": "4.1.0", "items_total": 4}
    u = _planned_run(tmp_path, "satr", {"success": False, "flags": ["framework-upgraded", "stopped-after-transform"],
                                        "upgrade": {**UPGRADE, "items_total": 4}, "profile": {"framework": FW}},
                     {"exit_code": 2}, extra=(up_ev,))
    assert (u["state"], u["ended"], u["built"], u["items_total"]) == ("upgraded", "stop_after", False, 4)


# ---------------------------------------------------------------- new engine events and fields
@pytest.mark.parametrize("event,expect", [
    ({"event": "framework_upgrade_skipped", "reason": "not declared in a pom", "framework": "Example"},
     {"state": "skipped", "reason": "not declared in a pom", "detail": ""}),
    ({"event": "framework_upgrade_skipped", "reason": "recipes did not run", "detail": "time budget exhausted"},
     {"state": "skipped", "reason": "recipes did not run", "detail": "time_budget"}),
    ({"event": "framework_upgrade_skipped", "reason": "recipes did not run", "detail": "the recipes failed"},
     {"state": "skipped", "reason": "recipes did not run", "detail": "failed"}),
    ({"event": "framework_upgrade_skipped", "reason": "dry_run", "framework": "Example"},
     {"state": "skipped", "reason": "dry_run"}),
    ({"event": "framework_upgrade_failed", "reason": "x", "tree": "restored", "after_recipes": True,
      "interrupted": True}, {"state": "failed", "interrupted": True, "tree": "restored"}),
])
def test_new_step_events(tmp_path: Path, event: dict, expect: dict):
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "ev")
    _journal(rd, LIVE, PLANNED, {"event": "plan", "steps": []}, event)
    u = mgr.status("ev")["upgrade"]
    assert {k: u[k] for k in expect} == expect


def test_planned_in_a_dry_run_and_an_unknown_from_version(tmp_path: Path):
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "dry")
    _journal(rd, LIVE, {**PLANNED, "dry_run": True, "from_version": "unknown"})
    u = mgr.status("dry")["upgrade"]
    assert u["dry_run"] is True and u["from_version"] == ""         # "unknown" is never shown as a version


def test_hostile_characters_are_stripped(tmp_path: Path):
    """Format and control characters (bidi overrides, zero-width) never reach the page."""
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "bidi")
    evil = {**UPGRADE, "framework": "Ex‮elpma​\x07", "to_version": "2.0‍.0⁦",
            "from_version": "1.0 .0", "modules": ["web‮-gnp", "​"]}
    _report(rd, upgrade=evil)
    u = mgr.status("bidi")["upgrade"]
    assert (u["framework"], u["to_version"], u["from_version"], u["modules"]) == (
        "Exelpma", "2.0.0", "1.0.0", ["web-gnp"])


def test_runs_without_an_upgrade_have_no_upgrade_key(tmp_path: Path):
    mgr = _local(tmp_path)
    plain = _run_dir(tmp_path, "plain")
    _journal(plain, {"event": "plan", "steps": []})
    assert "upgrade" not in mgr.status("plain")
    reduced = _run_dir(tmp_path, "redu")
    (reduced / "report.json").write_text(json.dumps({"success": False, "framework_mode": "reduced",
                                                     "profile": {"framework": {**FW, "way": ""}}}), encoding="utf-8")
    assert "upgrade" not in mgr.status("redu")
    # a remediation-only run never carries it
    rem = _run_dir(tmp_path, "rem")
    _journal(rem, PLANNED)
    (rem / "web-status.json").write_text(json.dumps({"flow": "remediation", "exit_code": 0}), encoding="utf-8")
    assert "upgrade" not in mgr.status("rem")


def test_upgrade_values_are_capped(tmp_path: Path):
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "big")
    big = {**UPGRADE, "to_version": "9" * 500, "modules": [f"m{i}" for i in range(50)]}
    (rd / "report.json").write_text(json.dumps({"success": True, "upgrade": big}), encoding="utf-8")
    st = mgr.status("big")["upgrade"]
    assert len(st["to_version"]) == 60 and len(st["modules"]) == 20


# ---------------------------------------------------------------- refusal sentences follow the page
def test_convert_refusal_names_the_option_the_page_shows(tmp_path: Path):
    from sbmig.web.runs import FRAMEWORK_MODE_UNAVAILABLE_KO, FRAMEWORK_MODE_UNAVAILABLE_UPGRADE_KO
    no_upgrade = _cfg(tmp_path, FW_YML + NO_CONVERT)                  # the page shows 「JDK 21, Jakarta만 적용」
    assert mode_unavailable("convert", no_upgrade).message_ko == FRAMEWORK_MODE_UNAVAILABLE_KO
    assert FRAMEWORK_MODE_UNAVAILABLE_KO == ("이 서버는 사내 규정으로 전환하도록 설정되어 있지 않습니다. "
                                             "JDK 21, Jakarta만 적용하는 방법을 골라 주세요.")      # as before the feature
    with_upgrade = _cfg(tmp_path, FW_UP + NO_CONVERT)                 # the page shows 「프레임워크 업그레이드」
    assert mode_unavailable("convert", with_upgrade).message_ko == FRAMEWORK_MODE_UNAVAILABLE_UPGRADE_KO
    assert "프레임워크 업그레이드" in FRAMEWORK_MODE_UNAVAILABLE_UPGRADE_KO


def test_unknown_value_lists_what_the_server_accepts(tmp_path: Path, monkeypatch):
    """A server without `upgrade.min_version` answers an unknown value exactly as before
    the feature (`reduced, convert`); a chosen `upgrade` there still gets the "not available" refusal."""
    client = _client(tmp_path, monkeypatch, FW_YML)
    r = _post(client, f"name=p.zip&{CFG_Q}&framework_mode=fast")
    assert r.status_code == 400
    assert r.json() == {"error": "unknown framework_mode 'fast' — use one of: reduced, convert",
                        "message_ko": FRAMEWORK_MODE_UNKNOWN_KO, "field": "framework_mode"}       # HEAD's answer
    up = _post(client, f"name=p.zip&{CFG_Q}&framework_mode=upgrade")
    assert up.status_code == 400 and up.json()["message_ko"] == FRAMEWORK_UPGRADE_UNAVAILABLE_KO
    # start_file (other callers) lists the same
    mgr = RunManager(tmp_path / "o2", _repo(tmp_path / "r2", FW_YML))
    with pytest.raises(FrameworkModeError) as e:
        mgr.start(_zip_bytes(), "p.zip", CONFIGS, framework_mode="fast")
    assert str(e.value).endswith("use one of: reduced, convert")


def test_unknown_value_lists_upgrade_where_it_is_available(tmp_path: Path, monkeypatch):
    client = _client(tmp_path, monkeypatch, FW_UP)
    assert _post(client, f"name=p.zip&{CFG_Q}&framework_mode=fast").json()["error"].endswith(
        "use one of: reduced, convert, upgrade")
    mgr = RunManager(tmp_path / "o2", _repo(tmp_path / "r2", FW_UP))
    with pytest.raises(FrameworkModeError) as e:
        mgr.start(_zip_bytes(), "p.zip", CONFIGS, framework_mode="fast")
    assert str(e.value).endswith("use one of: reduced, convert, upgrade")


@pytest.mark.parametrize("removed,kind", [(["src/main/webapp/WEB-INF/web.xml", "a/x-servlet.xml"], "application"),
                                          ([], "versions"), (["a/x-servlet.xml"], "versions")])
def test_kind_of_an_applied_upgrade_from_the_report(tmp_path: Path, removed: list, kind: str):
    """`upgrade.kind` comes from the report's record (docs/FW-UPGRADE.md section 11)."""
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "kind")
    _report(rd, upgrade={**UPGRADE, "removed": removed}, final_build=BUILD)
    assert mgr.status("kind")["upgrade"]["kind"] == kind


def test_converted_says_whether_the_run_reached_the_conversion(tmp_path: Path):
    """Skipped for no root pom, then aborted at analysis: no rewrite result, so `converted` is false."""
    from sbmig.loop import upgrade as up
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "noroot")
    _journal(rd, {"event": "framework_upgrade_skipped", "reason": "no root pom", "framework": "Example"},)
    _report(rd, success=False, flags=["framework-project", "no-root-pom", "aborted"],
            upgrade={"upgraded": False, "framework": "Example"}, manual_followups=[
                "run aborted: no root pom.xml", up.NO_ROOT_POM_LINE], phases=[])
    u = mgr.status("noroot")["upgrade"]
    assert (u["state"], u["reason"], u["ended"], u["converted"], u["built"]) == (
        "skipped", "no root pom", "aborted", False, False)


# ---------------------------------------------------------------- the page
def test_page_offers_three_options_in_order():
    pick = PAGE.split('<fieldset class="flowpick" id="fwpick" hidden>', 1)[1].split("</fieldset>", 1)[0]
    assert (pick.index('id="fwmode-upgrade"') < pick.index('id="fwmode-reduced"')
            < pick.index('id="fwmode-convert"'))
    assert '<label class="flowopt" for="fwmode-upgrade" hidden>' in pick
    assert '<input type="radio" name="framework_mode" id="fwmode-upgrade" value="upgrade">' in pick
    assert "프레임워크 업그레이드" in pick
    assert "프레임워크를 Spring Boot를 지원하는 버전으로 올리고 빌드 오류를 고칩니다." in pick


def test_page_choice_rules_for_upgrade():
    assert "const FW_REDUCED = 'reduced', FW_CONVERT = 'convert', FW_UPGRADE = 'upgrade';" in SCRIPT
    shown = SCRIPT.split("function fwShown() {", 1)[1].split("\n  }\n", 1)[0]
    assert "const out = [fwUpgradeOn() ? FW_UPGRADE : FW_REDUCED];" in shown and "if (fwConvertOn()) out.push(FW_CONVERT);" in shown
    sync = SCRIPT.split("function syncFwMode() {", 1)[1].split("\n  }\n", 1)[0]
    assert "opt.hidden = !shown.includes(r.value);" in sync
    upload = SCRIPT.split("function setUploadFramework(f) {", 1)[1].split("\n  }\n", 1)[0]
    assert "if (mode === FW_UPGRADE) {" in upload and "사내 부모 pom은 적용하지 않습니다." in upload


def test_page_wiring_of_the_upgrade_state():
    assert "if (st.upgrade && typeof st.upgrade === 'object') setUpgrade(st.upgrade);" in SCRIPT
    assert "setFwEnd(st);" in SCRIPT
    assert "if (Object.hasOwn(UP_EVENTS, name)) {" in SCRIPT
    assert "setConversion(null); setUpgrade(null); fwEnd = null;" in SCRIPT
    for fn in ("setUpgrade", "upText", "upVersions", "upEndedBefore", "setFwEnd", "fwShown", "fwDefault",
               "chosenFwMode"):
        body = SCRIPT.split(f"function {fn}(", 1)[1].split("\n  }\n", 1)[0]
        assert "innerHTML" not in body and "insertAdjacentHTML" not in body, fn
    # "as uploaded" is 업로드한 그대로 in this feature's texts (docs/FW-UPGRADE.md section 11)
    block = SCRIPT.split("// 프레임워크 업그레이드를 고른 실행의 상태다", 1)[1].split("function setFwEnd(", 1)[0]
    assert "올린 그대로" not in block and "업로드한 그대로" in block


def test_page_title_of_a_failed_build_names_the_upgrade():
    """The report says 프레임워크 업그레이드, JDK 21, Jakarta 변환 완료; the page title says the same."""
    assert ("const UP_DONE_TITLE = '프레임워크 업그레이드, JDK 21, Jakarta 변환을 마쳤습니다. "
            "변환 뒤 빌드는 통과하지 않았습니다';") in SCRIPT
    describe = SCRIPT.split("function describe(st) {", 1)[1].split("\n  }\n", 1)[0]
    assert "(upgraded ? UP_DONE_TITLE : CONV_DONE_TITLE)" in describe
    assert "st.upgrade.state === 'upgraded'" in describe


# ---------------------------------------------------------------- the card's sentences, run in node
_CARD = SCRIPT[SCRIPT.index("  // 프레임워크 업그레이드를 고른 실행의 상태다"):]
_CARD = _CARD[:_CARD.index("\n  }\n", _CARD.index("function setFwEnd(")) + 4]
assert "function setFwAbort(" in _CARD
_STUBS = """
let fwCfg = {upgrade_fix_loop: true}; let fwRemAlways = false; const FW_REM_ALWAYS = 'REM';
let fwReduced = true; let fwInfo = {name: 'Example', fixLoop: FIX};
function fwCfgName() { return 'Example'; } function fwBody() { return 'REDUCED-BODY'; } function renderFramework() {}
"""


def _card(*steps: tuple, fix: bool = True) -> list[str]:
    """Feed status / journal values to the page's own functions and return the card [head, body]."""
    calls = []
    fn = {"up": "setUpgrade", "end": "setFwEnd", "abort": "setFwAbort"}
    for kind, val in steps:
        calls.append(f"{fn[kind]}({json.dumps(val)});")
    code = (_STUBS.replace("FIX", "true" if fix else "false") + _CARD + "\n" + "\n".join(calls)
            + "\nconsole.log(JSON.stringify(upText(fwUp, fwInfo).slice(0, 2)));")
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30, check=True).stdout
    return json.loads(out)


_needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
_V = {"framework": "Example", "from_version": "1.0.0", "to_version": "2.0.0", "boot_version": "4.1.0"}


@_needs_node
def test_card_while_planned_and_once_the_run_ended_before_the_step():
    head, body = _card(("up", {**_V, "state": "planned"}))
    assert head == "Example 프레임워크를 Spring Boot를 지원하는 버전으로 올립니다." and "올렸" not in body
    for ended, part in (("stop_after", "지정한 단계까지만 실행해서 업그레이드 단계까지 가지 않았습니다."),
                        ("user_stop", "업그레이드 단계 전에 실행을 중단했습니다."),
                        ("aborted", "업그레이드 단계 전에 실행이 멈췄습니다. 멈춘 이유는 보고서에 있습니다."),
                        ("interrupted", "업그레이드 단계 전에 실행이 끊겼습니다.")):
        head, body = _card(("up", {**_V, "state": "not_applied", "ended": ended, "built": False}),
                           ("end", {"state": "finished", "success": False}))
        assert head == "Example 프레임워크는 올리지 않았습니다." and part in body, ended
        assert "프레임워크 버전은 그대로입니다." in body
        assert not any(w in head + body for w in ("올립니다", "수정합니다", "빌드 오류"))
    # a page that saw only the journal's planned event and then the finished status says the same
    head, _ = _card(("up", {**_V, "state": "planned"}), ("end", {"state": "finished", "success": False}))
    assert head == "Example 프레임워크는 올리지 않았습니다."


@_needs_node
def test_card_after_an_applied_upgrade():
    head, body = _card(("up", {**_V, "state": "upgraded", "items_total": 4}))
    assert head == "Example 프레임워크를 Spring Boot를 지원하는 버전으로 올렸습니다."
    # ended before the build: no build sentence, only the check items
    head, body = _card(("up", {**_V, "state": "upgraded", "items_total": 4, "ended": "stop_after", "built": False}),
                       ("end", {"state": "finished", "success": False}))
    assert "지정한 단계까지만 실행해서 빌드까지 가지 않았습니다." in body and "직접 확인할 항목 4건은 보고서에 있습니다." in body
    assert "빌드 오류" not in body and "통과" not in body
    # built and failed: the remaining errors and the check items are two sentences
    head, body = _card(("up", {**_V, "state": "upgraded", "items_total": 4, "ended": "", "built": True}),
                       ("end", {"state": "finished", "success": False}))
    assert "빌드는 통과하지 않았고, 남은 빌드 오류는 보고서에 있습니다. 직접 확인할 항목 4건은 보고서에 있습니다." in body
    assert "오류와 직접 확인할 항목" not in body
    # the build passed but the run is not a success (for example a hollow reactor): the box does not say the build failed
    head, body = _card(("up", {**_V, "state": "upgraded", "items_total": 4, "ended": "", "built": True}),
                       ("end", {"state": "finished", "success": False, "build_passed": True}))
    assert "빌드가 통과했습니다. 직접 확인할 항목 4건은 보고서에 있습니다." in body
    assert "통과하지 않았" not in body and "남은 빌드 오류" not in body
    head, body = _card(("up", {**_V, "state": "upgraded", "ended": "", "built": True}),
                       ("end", {"state": "finished", "success": True}))
    assert "빌드가 통과했습니다." in body and "수정합니다" not in body


@_needs_node
def test_card_when_the_version_stays_or_is_unknown():
    head, body = _card(("up", {**_V, "state": "upgraded", "from_version": "2.0.0", "kind": "application",
                               "whole": True, "applications": ["."]}))
    assert head == "Example 프레임워크 버전은 그대로 두고, 프로젝트를 Spring Boot 애플리케이션으로 바꿨습니다."
    assert "프레임워크 버전은 그대로이고, 적용한 Spring Boot 버전은 4.1.0입니다." in body and "2.0.0" not in body
    # a project whose upgrade changed versions and poms only (kind `versions`)
    head, body = _card(("up", {**_V, "state": "upgraded", "from_version": "2.0.0", "kind": "versions"}))
    assert head == "Example 프레임워크 버전은 그대로 두고, pom과 설정 파일을 Spring Boot에 맞게 고쳤습니다."
    assert "프로젝트 구조는 바꾸지 않았습니다." in body and "애플리케이션" not in head + body
    # the kind is not known (journal only): a neutral sentence
    head, body = _card(("up", {**_V, "state": "upgraded", "from_version": "2.0.0"}))
    assert head == "Example 프레임워크 버전은 그대로 두고, 프로젝트를 Spring Boot에 맞게 고쳤습니다."
    assert "애플리케이션" not in head + body
    head, body = _card(("up", {**_V, "state": "upgraded", "from_version": "unknown"}))
    assert head == "Example 프레임워크를 Spring Boot를 지원하는 버전으로 올렸습니다." and "unknown" not in body


@_needs_node
@pytest.mark.parametrize("src,head,part", [
    ({"state": "skipped", "reason": "not declared in a pom"}, "Example 프레임워크는 올리지 않았습니다.",
     "프로젝트의 pom이 프레임워크를 직접 선언하지 않아 올릴 버전이 없습니다."),
    ({"state": "skipped", "reason": "no root pom"}, "Example 프레임워크는 올리지 않았습니다.",
     "루트 pom.xml이 없어 프레임워크 선언을 찾지 못했습니다."),
    ({"state": "skipped", "reason": "recipes did not run", "detail": "time_budget"},
     "Example 프레임워크는 올리지 않았습니다.", "실행 시간 한도에 걸려 진행되지 않았습니다."),
    ({"state": "skipped", "reason": "recipes did not run", "detail": "failed"},
     "Example 프레임워크는 올리지 않았습니다.", "자동 변환(OpenRewrite)이 실패했습니다."),
    ({"state": "skipped", "reason": "dry_run"}, "Example 프레임워크는 올리지 않았습니다.",
     "시험 실행(dry run)이라 프로젝트를 바꾸지 않았습니다."),
    ({"state": "planned", "dry_run": True}, "Example 프레임워크는 올리지 않습니다.",
     "시험 실행(dry run)이라 프로젝트를 바꾸지 않습니다."),
    ({"state": "failed", "interrupted": True, "tree": "restored", "after_recipes": True},
     "Example 프레임워크를 올리는 도중에 실행이 중단되었습니다.", "자동 변환(OpenRewrite)을 마친 상태로 남아 있습니다."),
    ({"state": "failed", "tree": "kept"}, "Example 프레임워크를 올리지 못해 실행을 멈췄습니다.",
     "프로젝트는 업로드한 그대로입니다."),
])
def test_card_of_each_skip_and_stop(src: dict, head: str, part: str):
    got_head, body = _card(("up", {**_V, **src}))
    assert got_head == head and part in body
    assert got_head != body                                           # no sentence twice


@_needs_node
def test_card_of_a_raised_upgrade_by_kind():
    _, body = _card(("up", {**_V, "state": "upgraded", "kind": "versions", "ended": "", "built": True}),
                    ("end", {"state": "finished", "success": True}))
    # XML and properties can have been written too, so never "pom only"
    assert "pom과 설정 파일을 맞췄고 프로젝트 구조는 바꾸지 않았습니다." in body and "애플리케이션" not in body
    assert "pom만" not in body
    _, body = _card(("up", {**_V, "state": "upgraded", "kind": "application", "whole": True, "applications": ["."],
                            "ended": "", "built": True}),
                    ("end", {"state": "finished", "success": True}))
    assert "프로젝트를 Spring Boot 애플리케이션으로 바꿨습니다." in body


@_needs_node
def test_card_of_a_skip_says_applied_only_after_the_conversion():
    """「JDK 21, Jakarta만 적용했습니다.」 only for a run that reached the conversion."""
    skip = {**_V, "state": "skipped", "reason": "no root pom"}
    _, body = _card(("up", skip))                                     # still running
    assert "JDK 21, Jakarta만 적용하는 방법으로 진행합니다." in body and "적용했습니다" not in body
    _, body = _card(("up", {**skip, "ended": "aborted", "built": False, "converted": False}),
                    ("end", {"state": "finished", "success": False}))
    assert ("JDK 21, Jakarta만 적용하는 방법으로 진행했습니다. 자동 변환 전에 실행이 멈췄습니다. "
            "멈춘 이유는 보고서에 있습니다.") in body and "적용했습니다" not in body
    _, body = _card(("up", {**skip, "ended": "interrupted", "built": False, "converted": None}),
                    ("end", {"state": "finished", "success": False}))
    assert "진행했습니다. 실행이 끊겼습니다." in body and "적용했습니다" not in body
    _, body = _card(("up", {**skip, "ended": "", "built": True, "converted": True}),
                    ("end", {"state": "finished", "success": True}))
    assert "JDK 21, Jakarta만 적용했습니다." in body


# ---------------------------------------------------------------- a stop the requester acts on (section 11)
IGNORED = ("framework upgrade failed: the upgrade would change existing files that the project's git ignore rules "
           "hide and the as-is snapshot does not hold, so a later roll-back could not restore them: "
           "src/main/resources/applicationContext.xml, src/main/webapp/WEB-INF/web.xml; take these paths out of the "
           "ignore rules (.gitignore or .git/info/exclude) or leave the files out of the upload — the project was "
           "left as the recipes left it")


def test_status_of_the_ignore_rule_stop_carries_the_korean_reason(tmp_path: Path):
    """The ignore-rule stop: the status has the stop and its Korean reason, complete."""
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "ignored")
    _journal(rd, PLANNED, {"event": "plan", "steps": []},
             {"event": "framework_upgrade_failed", "reason": IGNORED, "tree": "kept", "after_recipes": True})
    _report(rd, success=False, flags=["framework-project", "aborted:upgrade-failed", "aborted"],
            profile={"framework": FW}, manual_followups=[f"run aborted: {IGNORED}"])
    st = mgr.status("ignored")
    assert st["upgrade"]["state"] == "failed"
    ko = st["abort_reason_ko"]
    assert "src/main/resources/applicationContext.xml" in ko and "src/main/webapp/WEB-INF/web.xml" in ko


def test_status_of_a_run_the_upgrade_could_not_serve(tmp_path: Path):
    """`aborted:upgrade-unavailable`: the journal event, else the report's flag."""
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "unav")
    _journal(rd, {"event": "framework_upgrade_unavailable",
                  "reason": "framework upgrade is not available: upgrade.min_version is empty"})
    assert mgr.status("unav")["upgrade"]["state"] == "unavailable"
    rd2 = _run_dir(tmp_path, "unav2")
    _report(rd2, success=False, flags=["aborted:upgrade-unavailable", "aborted"],
            manual_followups=["run aborted: framework upgrade is not available: x"])
    assert mgr.status("unav2")["upgrade"]["state"] == "unavailable"


_KO = ("프레임워크 업그레이드는 파일을 쓰기 전에 멈췄습니다. 업그레이드가 고쳐야 할 기존 파일이 프로젝트의 git 무시 규칙"
       "(.gitignore, .git/info/exclude)에 가려져 있습니다(src/main/resources/applicationContext.xml, "
       "src/main/webapp/WEB-INF/web.xml). 이 경로를 무시 규칙에서 빼고 다시 올려 주세요.")


@_needs_node
def test_card_of_a_stopped_upgrade_shows_the_korean_reason_in_full():
    failed = {**_V, "state": "failed", "tree": "kept", "after_recipes": True, "ended": "aborted", "built": False}
    head, body = _card(("up", failed), ("end", {"state": "finished", "success": False}), ("abort", {"abort_reason_ko": _KO}))
    assert head == "Example 프레임워크를 올리지 못해 실행을 멈췄습니다." and body == _KO
    assert "보고서에 있습니다" not in body                             # no pointer when the reason is on the page
    # no Korean reason: the pointer to the report stays
    _, body = _card(("up", failed), ("end", {"state": "finished", "success": False}), ("abort", {}))
    assert body.endswith("이유는 보고서에 있습니다.")
    head, body = _card(("up", {"state": "unavailable", "framework": "Example"}), ("abort", {"abort_reason_ko": "사유"}))
    assert head == "Example 프레임워크 업그레이드를 진행할 수 없어 실행을 멈췄습니다." and body == "사유"


def test_page_wraps_the_reason_as_text():
    assert ".fwnote .fwbody.why { white-space: pre-wrap; word-break: keep-all; overflow-wrap: anywhere; }" in PAGE
    render = SCRIPT.split("function renderFramework() {", 1)[1].split("\n  }\n", 1)[0]
    assert "$(id + '-body').classList.toggle('why', !!(up && up[2]));" in render
    assert "setFwAbort(st);" in SCRIPT and "fwAbort = '';" in SCRIPT
    body = SCRIPT.split("function setFwAbort(", 1)[1].split("\n  }\n", 1)[0]
    assert "innerHTML" not in body and "insertAdjacentHTML" not in body


def test_skip_lines_are_recognised_by_the_engines_reader():
    """`sbmig.loop.upgrade.skip_reason_of` is the one reader of a skip line: the two step-skip endings and the
    stored older forms (also the two that once needed a phrase search here)."""
    from sbmig.loop import upgrade as up
    from sbmig.web.runs import _skip_reason_from_followups
    tails = [up.skipped_line("nothing to change", ["x.UpgradeToJava21"]), up.skipped_line("recipes did not run", [])]
    assert [_skip_reason_from_followups([t], up) for t in tails] == ["nothing to change", "recipes did not run"]
    older = [_OLD_LINES["nothing to upgrade"][1], _OLD_LINES["no root pom"][1]]
    assert [_skip_reason_from_followups([t], up) for t in older] == ["nothing to upgrade", "no root pom"]
    assert _skip_reason_from_followups(["framework project: something else"], up) == ""


@_needs_node
def test_card_of_a_step_skip_never_says_only_jdk_and_jakarta():
    """A Boot-parent project gets the Spring Boot 4 recipes before the step finds nothing to change: the card says
    the conversion was applied and the version kept."""
    skip = {**_V, "state": "skipped", "reason": "nothing to change"}
    _, body = _card(("up", skip))
    assert "자동 변환(OpenRewrite)은 적용했고, 프레임워크 버전은 그대로 둔 채 진행합니다." in body
    _, body = _card(("up", {**skip, "ended": "", "built": True, "converted": True}),
                    ("end", {"state": "finished", "success": True}))
    assert "자동 변환(OpenRewrite)은 적용했고, 프레임워크 버전은 그대로 두었습니다." in body
    assert "JDK 21, Jakarta만" not in body


# ---------------------------------------------------------------- the page follows the same facts as the reports
def test_a_dry_run_result_is_not_a_conversion(tmp_path: Path):
    """`converted` follows `sbmig.report.markdown.conversion_ran`: a dry-run OpenRewrite result does not count."""
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "dry")
    _journal(rd, {"event": "framework_upgrade_skipped", "reason": "not declared in a pom", "framework": "Example"},
             {"event": "plan", "steps": []})
    _report(rd, success=False, flags=["dry-run", "framework-project"],
            phases=[{"phase": "transform", "rewrite_results": [{"ok": True, "dry_run": True, "recipes": ["x"]}]}])
    u = mgr.status("dry")["upgrade"]
    assert (u["state"], u["converted"], u["dry_run"]) == ("skipped", False, True)
    # one real result that succeeded is a conversion; a failed one among them is not
    rd2 = _run_dir(tmp_path, "real")
    _journal(rd2, {"event": "framework_upgrade_skipped", "reason": "not declared in a pom"}, {"event": "plan"})
    _report(rd2, phases=[{"phase": "transform", "rewrite_results": [{"ok": True}]}])
    assert mgr.status("real")["upgrade"]["converted"] is True
    rd3 = _run_dir(tmp_path, "mixed")
    _journal(rd3, {"event": "framework_upgrade_skipped", "reason": "not declared in a pom"}, {"event": "plan"})
    _report(rd3, phases=[{"phase": "transform", "rewrite_results": [{"ok": True}, {"ok": False}]}])
    assert mgr.status("mixed")["upgrade"]["converted"] is False


@pytest.mark.parametrize("modules,removed,whole,apps", [
    ([{"path": "."}], ["src/main/webapp/WEB-INF/web.xml"], True, ["."]),
    ([{"path": "."}, {"path": "stock-web"}, {"path": "stock-core"}],
     ["stock-web/src/main/webapp/WEB-INF/web.xml"], False, ["stock-web"]),
    ([{"path": "."}, {"path": "a-web‮"}, {"path": "b-web"}],
     ["a-web‮/src/main/webapp/WEB-INF/web.xml", "b-web/src/main/webapp/WEB-INF/web.xml"], False,
     ["a-web", "b-web"]),
])
def test_whole_and_applications_come_from_the_report_record(tmp_path: Path, modules, removed, whole, apps):
    """`upgrade.whole` / `upgrade.applications` follow `markdown.whole_project_made` / `made_applications`; module
    paths are cleaned like every other name."""
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "apps")
    _report(rd, upgrade={**UPGRADE, "modules": modules, "removed": removed}, final_build=BUILD)
    u = mgr.status("apps")["upgrade"]
    assert (u["whole"], u["applications"]) == (whole, apps)


def test_without_a_record_there_is_no_whole_field(tmp_path: Path):
    mgr = _local(tmp_path)
    rd = _run_dir(tmp_path, "live")
    _journal(rd, LIVE, PLANNED, {"event": "plan", "steps": []},
             {"event": "framework_upgraded", "framework": "Example", "to_version": "2.0.0", "removed": 2})
    u = mgr.status("live")["upgrade"]
    assert "whole" not in u and "applications" not in u


@_needs_node
@pytest.mark.parametrize("extra,head,what", [
    ({"whole": True, "applications": ["."]}, "Example 프레임워크 버전은 그대로 두고, 프로젝트를 Spring Boot 애플리케이션으로 바꿨습니다.", ""),
    ({"whole": False, "applications": ["stock-web"]},
     "Example 프레임워크 버전은 그대로 두고, 웹 모듈(stock-web)을 Spring Boot 애플리케이션으로 바꿨습니다.", ""),
    ({"whole": False, "applications": ["a", "b", "c"]},
     "Example 프레임워크 버전은 그대로 두고, 웹 모듈 3개를 Spring Boot 애플리케이션으로 바꿨습니다.", ""),
    ({}, "Example 프레임워크 버전은 그대로 두고, 프로젝트를 Spring Boot에 맞게 고쳤습니다.", ""),
])
def test_card_names_what_became_an_application(extra, head, what):
    """In a reactor the card names the web module(s), as the reports do; no record = the neutral sentence."""
    got, body = _card(("up", {**_V, "state": "upgraded", "from_version": "2.0.0", "kind": "application", **extra}))
    assert got == head
    # a raised version: the body says it
    _, body = _card(("up", {**_V, "state": "upgraded", "kind": "application", **extra}))
    if extra.get("whole") is False and len(extra["applications"]) == 1:
        assert "웹 모듈(stock-web)을 Spring Boot 애플리케이션으로 바꿨습니다." in body and "프로젝트를" not in body
    if not extra:
        assert "애플리케이션" not in body


@_needs_node
def test_card_of_a_dry_run_never_says_applied():
    skip = {**_V, "state": "skipped", "reason": "not declared in a pom", "ended": "", "built": False,
            "converted": False, "dry_run": True}
    _, body = _card(("up", skip), ("end", {"state": "finished", "success": False}))
    assert "JDK 21, Jakarta만 적용하는 방법으로 진행했고, 시험 실행(dry run)이라 프로젝트는 바꾸지 않았습니다." in body
    assert "적용했습니다" not in body


@_needs_node
def test_the_rail_note_uses_the_first_sentence_of_the_korean_reason():
    code = (_STUBS.replace("FIX", "true") + _CARD + "\n"
            + f"setUpgrade({json.dumps({**_V, 'state': 'failed', 'tree': 'kept', 'after_recipes': True})});\n"
            + f"setFwAbort({json.dumps({'abort_reason_ko': _KO})});\n"
            + "const fwConv = null; console.log(JSON.stringify(abortKoFirstSentence()));")
    code = code.replace("let fwReduced = true;", "let fwConv = null; let fwReduced = true;").replace(
        "const fwConv = null; ", "")
    out = json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30,
                                    check=True).stdout)
    assert out == "프레임워크 업그레이드는 파일을 쓰기 전에 멈췄습니다."
    text = SCRIPT.split("function abortNoteText() {", 1)[1].split("\n  }\n", 1)[0]
    assert "const ko = abortKoFirstSentence();" in text and "${ko || abortRaw}" in text
    assert "refreshAbortNote();" in SCRIPT.split("function renderFramework() {", 1)[1].split("\n  }\n", 1)[0]
