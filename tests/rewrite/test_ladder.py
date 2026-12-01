"""v2.1z-cr: the recipe-run ladder (forked → tolerant → skipped → nofork-stubs / nofork) decided from fake runs."""
from __future__ import annotations

import json
import logging
import os
import zipfile
from pathlib import Path

import pytest

import sbmig.rewrite.runner as runner_mod
from sbmig.build.mvn import ProcessResult
from sbmig.core.models import GAV, PomInfo, RecipeRef, RewriteResult
from sbmig.core.workspace import Workspace
from sbmig.rewrite import OpenRewriteRunner
from sbmig.rewrite.ladder import (TOLERATE_COMPILE, SkipRow, failed_goals, lifecycle_failure, load_skip_table,
                                  maven_version, merge_skip_rows, missing_from, parse_skip_row, place_stubs,
                                  plan_stubs, pom_as_written_ok, skip_defines, supports_repo_tail,
                                  unresolved_artifacts)

UP21 = "org.openrewrite.java.migrate.UpgradeToJava21"
FOE = "-Dmaven.compiler.failOnError=false"
OK_LOG = "[WARNING] Changes have been made to src/main/java/A.java by:\n[WARNING]     " + UP21 + "\n[INFO] BUILD SUCCESS\n"
COMPILE_LOG = ("[ERROR] Failed to execute goal org.apache.maven.plugins:maven-compiler-plugin:3.10.1:compile "
               "(default-compile) on project shop-web: Compilation failure\n[INFO] BUILD FAILURE\n")
TEST_COMPILE_LOG = ("[ERROR] Failed to execute goal org.apache.maven.plugins:maven-compiler-plugin:3.10.1:testCompile "
                    "(default-testCompile) on project shop-domain: Compilation failure\n[INFO] BUILD FAILURE\n")
FATAL_COMPILE_LOG = ("[ERROR] Failed to execute goal org.apache.maven.plugins:maven-compiler-plugin:3.10.1:compile "
                     "(default-compile) on project shop-domain: Fatal error compiling: error: release version 5 not "
                     "supported -> [Help 1]\n[INFO] BUILD FAILURE\n")
ANT_LOG = ("[ERROR] Failed to execute goal org.apache.maven.plugins:maven-antrun-plugin:1.7:run (assemble) on project "
           "shop-web: An Ant BuildException has occured: /w/DEV/public_html does not exist.\n[INFO] BUILD FAILURE\n")
ENFORCER_LOG = ("[ERROR] Failed to execute goal org.apache.maven.plugins:maven-enforcer-plugin:1.4.1:enforce (x) on "
                "project v: Some Enforcer rules have failed.\n[INFO] BUILD FAILURE\n")
FRONTEND_LOG = ("[ERROR] Failed to execute goal com.github.eirslett:frontend-maven-plugin:1.6:install-node-and-npm (x) "
                "on project v: Could not download Node.js\n[INFO] BUILD FAILURE\n")
UNKNOWN_PLUGIN_LOG = ("[ERROR] Failed to execute goal com.example.build:company-check-plugin:2.0:check (x) on project "
                      "v: check failed\n[INFO] BUILD FAILURE\n")
SIBLING_LOG = ("[ERROR] Failed to execute goal on project shop-web: Could not resolve dependencies for project "
               "com.example.shop:shop-web:jar:1.0-SNAPSHOT\n[ERROR] dependency: com.example.shop:shop-domain:jar:"
               "1.0-SNAPSHOT (compile)\n[ERROR] \tCould not find artifact com.example.shop:shop-domain:jar:1.0-SNAPSHOT"
               "\n[INFO] BUILD FAILURE\n")
PARENT_LOG = ("[ERROR] Non-resolvable parent POM for com.example:app:1.0: Could not find artifact "
              "com.example:base-parent:pom:3.0.0 and 'parent.relativePath' points at no local POM\n[INFO] BUILD FAILURE\n")
RECIPE_LOG = ("[ERROR] Failed to execute goal org.openrewrite.maven:rewrite-maven-plugin:6.46.1:run (default-cli) on "
              "project demo: Recipe validation error in x\n[INFO] BUILD FAILURE\n")

ROOT_POM = """<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>
  <groupId>com.example.shop</groupId><artifactId>shop-parent</artifactId><version>1.0-SNAPSHOT</version>
  <packaging>pom</packaging><modules><module>domain</module><module>web</module></modules></project>
"""
DOMAIN_POM = """<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>
  <parent><groupId>com.example.shop</groupId><artifactId>shop-parent</artifactId><version>1.0-SNAPSHOT</version></parent>
  <artifactId>shop-domain</artifactId></project>
"""
WEB_POM = """<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>
  <parent><groupId>com.example.shop</groupId><artifactId>shop-parent</artifactId><version>1.0-SNAPSHOT</version></parent>
  <artifactId>shop-web</artifactId>
  <dependencies>
    <dependency><groupId>com.example.shop</groupId><artifactId>shop-domain</artifactId><version>${project.version}</version></dependency>
  </dependencies></project>
"""


@pytest.fixture()
def ws(tmp_path) -> Workspace:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "pom.xml").write_text("<project/>\n")
    w = Workspace(root, tmp_path / "run", "t-run")
    w.git_init()
    return w


@pytest.fixture()
def reactor_ws(tmp_path) -> Workspace:
    root = tmp_path / "proj"
    for rel, text in (("pom.xml", ROOT_POM), ("domain/pom.xml", DOMAIN_POM), ("web/pom.xml", WEB_POM)):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    w = Workspace(root, tmp_path / "run", "t-run")
    w.git_init()
    return w


@pytest.fixture()
def script(monkeypatch):
    """Scripted run_logged: each call pops (exit_code, text) and records the command and its log name."""
    state: dict = {"runs": [], "calls": [], "on_run": None}

    def fake_run(cmd, *, cwd, env, log_path, timeout_s):
        code, text = state["runs"].pop(0)
        log_path.write_text(text, encoding="utf-8")
        state["calls"].append({"cmd": list(cmd), "log": log_path.name, "cwd": cwd})
        if state["on_run"]:
            state["on_run"](list(cmd))
        return ProcessResult(exit_code=code, text=text, duration_s=0.1)
    monkeypatch.setattr(runner_mod, "run_logged", fake_run)
    monkeypatch.setattr(runner_mod, "resolve_recipe_artifact_versions",
                        lambda cfg, env, artifacts, cache_path, work_dir: {a: "1.0" for a in artifacts})
    monkeypatch.setattr(runner_mod, "_MAVEN_VERSIONS", {})
    return state


def _goal(call) -> str:
    return next(c for c in call["cmd"] if c.startswith(runner_mod.PLUGIN_GA)).rsplit(":", 1)[-1]


def _rewrite_events(ws: Workspace) -> list[dict]:
    return [e for e in (json.loads(x) for x in ws.journal_path.read_text().splitlines()) if e["event"] == "rewrite"]


def _run(ws, cfg, **kw) -> RewriteResult:
    return OpenRewriteRunner(ws, cfg).run([RecipeRef(id=UP21)], **kw)


# ------------------------------------------------------------------------------------------------ decisions
def test_compiles_first_time_rung_forked_nothing_added(ws, cfg, script):
    script["runs"] = [(0, OK_LOG)]
    res = _run(ws, cfg)
    assert res.ok and res.rung == "forked" and res.tolerated == [] and res.tried == [] and res.forked
    assert len(script["calls"]) == 1 and FOE not in script["calls"][0]["cmd"]
    assert _rewrite_events(ws)[0]["rung"] == "forked"


def test_compile_failure_retries_with_compile_errors_tolerated(ws, cfg, script, caplog):
    script["runs"] = [(1, COMPILE_LOG), (0, OK_LOG)]
    with caplog.at_level(logging.INFO, logger="sbmig.rewrite"):
        res = _run(ws, cfg, label="spring")
    assert res.ok and res.rung == "tolerant" and res.forked
    assert res.tolerated == [TOLERATE_COMPILE]
    assert len(res.tried) == 1 and res.tried[0].startswith("forked: compile")
    assert _goal(script["calls"][1]) == "run" and FOE in script["calls"][1]["cmd"]
    assert script["calls"][1]["log"].endswith("rewrite-spring-tolerant.log")
    assert "rewrite: forked run failed in compile → retrying with compile errors tolerated" in caplog.text
    ev = _rewrite_events(ws)
    assert [e["rung"] for e in ev] == ["forked", "tolerant"] and ev[1]["tolerated"] == [TOLERATE_COMPILE]


def test_test_compile_failure_is_a_compiler_failure(ws, cfg, script, caplog):
    script["runs"] = [(1, TEST_COMPILE_LOG), (0, OK_LOG)]
    with caplog.at_level(logging.INFO, logger="sbmig.rewrite"):
        res = _run(ws, cfg)
    assert res.ok and res.rung == "tolerant"
    assert "failed in test-compile → retrying with compile errors tolerated" in caplog.text


def test_plugin_failure_retries_with_its_skip_property(ws, cfg, script, caplog):
    script["runs"] = [(1, ANT_LOG), (0, OK_LOG)]
    with caplog.at_level(logging.INFO, logger="sbmig.rewrite"):
        res = _run(ws, cfg)
    assert res.ok and res.rung == "skipped" and res.tolerated == ["maven.antrun.skip=true"]
    assert "-Dmaven.antrun.skip=true" in script["calls"][1]["cmd"] and FOE not in script["calls"][1]["cmd"]
    assert ("rewrite: forked run failed in maven-antrun-plugin:run (assemble) → retrying with maven-antrun-plugin "
            "skipped (maven.antrun.skip=true)") in caplog.text


def test_compile_then_plugin_keeps_the_tolerance(ws, cfg, script):
    script["runs"] = [(1, COMPILE_LOG), (1, ANT_LOG), (0, OK_LOG)]
    res = _run(ws, cfg)
    assert res.ok and res.rung == "skipped"
    assert res.tolerated == [TOLERATE_COMPILE, "maven.antrun.skip=true"]
    assert FOE in script["calls"][2]["cmd"] and "-Dmaven.antrun.skip=true" in script["calls"][2]["cmd"]
    assert [t.split(":")[0] for t in res.tried] == ["forked", "tolerant"]


def test_plugin_then_compile_adds_the_tolerance(ws, cfg, script):
    script["runs"] = [(1, ANT_LOG), (1, COMPILE_LOG), (0, OK_LOG)]
    res = _run(ws, cfg)
    assert res.ok and res.rung == "tolerant"
    assert res.tolerated == ["maven.antrun.skip=true", TOLERATE_COMPILE]


def test_same_plugin_failing_with_its_skip_property_goes_to_nofork(ws, cfg, script, caplog):
    script["runs"] = [(1, ANT_LOG), (1, ANT_LOG), (0, OK_LOG)]
    with caplog.at_level(logging.INFO, logger="sbmig.rewrite"):
        res = _run(ws, cfg)
    assert len(script["calls"]) == 3 and _goal(script["calls"][2]) == "runNoFork"
    assert res.ok and res.rung == "nofork" and not res.forked and res.tolerated == []
    assert [t.split(":")[0] for t in res.tried] == ["forked", "skipped"]
    assert "maven-antrun-plugin:run (assemble) still fails with its skip property → no more skipping" in caplog.text
    # the ladder's properties never reach the nofork run
    assert "-Dmaven.antrun.skip=true" not in script["calls"][2]["cmd"]


def test_compiler_failing_again_with_tolerance_goes_to_nofork(ws, cfg, script):
    script["runs"] = [(1, FATAL_COMPILE_LOG), (1, FATAL_COMPILE_LOG), (0, OK_LOG)]
    res = _run(ws, cfg)
    assert len(script["calls"]) == 3 and res.ok and res.rung == "nofork"
    assert [t.split(":")[0] for t in res.tried] == ["forked", "tolerant"]


def test_skip_retries_caps_the_number_of_plugins(ws, cfg, script, caplog):
    cfg.openrewrite.skip_retries = 1
    script["runs"] = [(1, ANT_LOG), (1, ENFORCER_LOG), (0, OK_LOG)]
    with caplog.at_level(logging.INFO, logger="sbmig.rewrite"):
        res = _run(ws, cfg)
    assert len(script["calls"]) == 3 and _goal(script["calls"][2]) == "runNoFork" and res.rung == "nofork"
    assert "1 plugin(s) already skipped (openrewrite.skip_retries) → no more skipping" in caplog.text


def test_default_cap_allows_three_plugins(ws, cfg, script):
    cfg.openrewrite.skip_properties = [{"plugin": "com.example.build:company-check-plugin", "property": "c.skip"}]
    script["runs"] = [(1, ANT_LOG), (1, ENFORCER_LOG), (1, FRONTEND_LOG), (1, UNKNOWN_PLUGIN_LOG), (0, OK_LOG)]
    res = _run(ws, cfg)
    assert [_goal(c) for c in script["calls"]] == ["run", "run", "run", "run", "runNoFork"]
    assert res.rung == "nofork" and [t.split(":")[0] for t in res.tried] == ["forked", "skipped", "skipped", "skipped"]
    assert script["calls"][3]["log"].endswith("-skipped3.log")


def test_skip_retries_zero_switches_rung_three_off(ws, cfg, script):
    cfg.openrewrite.skip_retries = 0
    script["runs"] = [(1, ANT_LOG), (0, OK_LOG)]
    res = _run(ws, cfg)
    assert [_goal(c) for c in script["calls"]] == ["run", "runNoFork"] and res.rung == "nofork"


def test_plugin_without_skip_property_goes_to_nofork(ws, cfg, script, caplog):
    script["runs"] = [(1, UNKNOWN_PLUGIN_LOG), (0, OK_LOG)]
    with caplog.at_level(logging.INFO, logger="sbmig.rewrite"):
        res = _run(ws, cfg)
    assert [_goal(c) for c in script["calls"]] == ["run", "runNoFork"] and res.ok
    assert "company-check-plugin:check (x) failed and has no skip property in the table" in caplog.text


def test_company_row_adds_a_plugin_and_replaces_table_rows(ws, cfg, script):
    cfg.openrewrite.skip_properties = [{"plugin": "com.example.build:company-check-plugin", "property": "c.skip"},
                                       {"plugin": "maven-antrun-plugin", "property": "ant.off=yes"}]
    script["runs"] = [(1, UNKNOWN_PLUGIN_LOG), (1, ANT_LOG), (0, OK_LOG)]
    res = _run(ws, cfg)
    assert res.ok and res.tolerated == ["c.skip=true", "ant.off=yes"]
    assert "-Dmaven.antrun.skip=true" not in script["calls"][2]["cmd"] and "-Dant.off=yes" in script["calls"][2]["cmd"]


def test_frontend_gets_both_of_its_properties(ws, cfg, script):
    script["runs"] = [(1, FRONTEND_LOG), (0, OK_LOG)]
    res = _run(ws, cfg)
    assert res.tolerated == ["skip.installnodenpm=true", "skip.npm=true"]


@pytest.mark.parametrize("text", [PARENT_LOG, SIBLING_LOG, RECIPE_LOG])
def test_failure_outside_a_plugin_execution_is_not_retried(ws, cfg, script, text):
    script["runs"] = [(1, text), (1, text)]          # a missing parent gets today's one -U retry, nothing more
    res = _run(ws, cfg)
    assert all(_goal(c) == "run" for c in script["calls"]) and FOE not in script["calls"][-1]["cmd"]
    assert not res.ok and res.rung == "forked" and res.tried == []


def test_missing_parent_error_text_is_kept_for_the_parent_alignment(ws, cfg, script):
    script["runs"] = [(1, PARENT_LOG), (1, PARENT_LOG)]
    res = _run(ws, cfg)
    assert "com.example:base-parent:pom:3.0.0" in (res.error or "") or "Non-resolvable parent" in (res.error or "")


def test_all_rungs_failed_error_is_the_last_rungs_only(ws, cfg, script):
    script["runs"] = [(1, COMPILE_LOG), (1, COMPILE_LOG), (1, SIBLING_LOG)]
    res = _run(ws, cfg)
    assert not res.ok and res.rung == "nofork" and not res.forked
    assert "shop-domain" in res.error and "tried" not in res.error
    assert [t.split(":")[0] for t in res.tried] == ["forked", "tolerant"]


def test_caller_runnofork_is_one_run(ws, cfg, script):
    script["runs"] = [(1, COMPILE_LOG)]
    res = _run(ws, cfg, fork=False)
    assert len(script["calls"]) == 1 and res.rung == "nofork" and res.tried == []


def test_ladder_off_is_todays_behaviour(ws, cfg, script):
    cfg.openrewrite.ladder = False
    script["runs"] = [(1, COMPILE_LOG), (0, OK_LOG)]
    res = _run(ws, cfg)
    assert [_goal(c) for c in script["calls"]] == ["run", "runNoFork"]
    assert res.ok and res.rung == "nofork" and len(res.tried) == 1 and FOE not in script["calls"][1]["cmd"]


def test_ladder_off_plugin_failure_is_not_retried(ws, cfg, script):
    cfg.openrewrite.ladder = False
    script["runs"] = [(1, ANT_LOG)]
    res = _run(ws, cfg)
    assert len(script["calls"]) == 1 and res.rung == "forked"


def test_extra_args_reach_every_rung(ws, cfg, script):
    script["runs"] = [(1, COMPILE_LOG), (1, ANT_LOG), (1, ANT_LOG), (0, OK_LOG)]
    res = _run(ws, cfg, extra_args=["-pl", "order-service", "-am"])
    assert res.ok
    for c in script["calls"]:
        i = c["cmd"].index("-pl")
        assert c["cmd"][i + 1:i + 3] == ["order-service", "-am"]


def test_dry_run_goes_through_the_ladder(ws, cfg, script):
    script["runs"] = [(1, COMPILE_LOG), (0, "[INFO] BUILD SUCCESS\n")]
    res = _run(ws, cfg, dry_run=True)
    assert res.ok and res.rung == "tolerant" and _goal(script["calls"][1]) == "dryRun"


def test_old_result_without_rung_still_loads():
    old = {"ok": True, "recipes": [UP21], "changed_files": ["a"], "forked": True}
    res = RewriteResult.model_validate(old)
    assert res.rung == "" and res.tolerated == [] and res.tried == [] and res.forked


# ------------------------------------------------------------------------------------------------ nofork-stubs
def test_nofork_stubs_places_sibling_in_a_private_repository(reactor_ws, cfg, script, caplog):
    cfg.build.local_repo = str(reactor_ws.run_dir.parent / "shared-repo")
    Path(cfg.build.local_repo).mkdir()
    runner_mod._MAVEN_VERSIONS[str(cfg.build.mvn)] = "Apache Maven 3.9.10 (x); Java version: 21"
    repo = reactor_ws.run_dir / runner_mod.PRIVATE_REPO_DIR
    seen: dict = {}

    def on_run(cmd):
        jar = repo / "com/example/shop/shop-domain/1.0-SNAPSHOT/shop-domain-1.0-SNAPSHOT.jar"
        seen.setdefault("jar", []).append(jar.is_file())
        seen.setdefault("poms", []).append(sorted(p.name for p in repo.rglob("*.pom")) if repo.exists() else [])
    script["on_run"] = on_run
    script["runs"] = [(1, COMPILE_LOG), (1, COMPILE_LOG), (1, SIBLING_LOG), (0, OK_LOG)]
    with caplog.at_level(logging.INFO, logger="sbmig.rewrite"):
        res = OpenRewriteRunner(reactor_ws, cfg).run([RecipeRef(id=UP21)])
    assert res.ok and res.rung == "nofork-stubs" and not res.forked
    assert [t.split(":")[0] for t in res.tried] == ["forked", "tolerant", "nofork"]
    # 4a: plain runNoFork exactly as before the ladder
    plain = script["calls"][2]["cmd"]
    assert _goal(script["calls"][2]) == "runNoFork" and not any("rewrite-repo" in a or ".tail=" in a for a in plain)
    cmd = script["calls"][3]["cmd"]
    assert _goal(script["calls"][3]) == "runNoFork"
    assert [a for a in cmd if a.startswith("-Dmaven.repo.local=")] == [f"-Dmaven.repo.local={repo}"]
    assert f"-Dmaven.repo.local.tail={Path(cfg.build.local_repo).absolute()}" in cmd
    assert res.tolerated == ["maven.repo.local=<run>/rewrite-repo", "maven.repo.local.tail=<local repository>"]
    assert seen["jar"] == [False, False, False, True]
    assert seen["poms"][3] == ["shop-domain-1.0-SNAPSHOT.pom", "shop-parent-1.0-SNAPSHOT.pom"]
    assert not repo.exists()                                   # removed after the run
    assert not (Path(cfg.build.local_repo) / "com").exists()   # the shared repository is never written
    ev = _rewrite_events(reactor_ws)[-1]
    assert ev["rung"] == "nofork-stubs" and ev["private_repo"] == str(repo)
    assert ev["tail"] == str(Path(cfg.build.local_repo).absolute())
    assert ev["stubs"][0].startswith("com.example.shop:shop-domain:1.0-SNAPSHOT [pom, shop-domain-1.0-SNAPSHOT.jar")
    assert _retry_lines(caplog)[-2:] == [
        "rewrite: tolerant run failed → retrying with runNoFork",
        "rewrite: nofork run failed on the project's own module(s) com.example.shop:shop-domain → retrying with "
        "runNoFork with 1 of the project's own modules staged (1 without classes)"]
    import subprocess
    status = subprocess.run(["git", "status", "--porcelain"], cwd=reactor_ws.root, capture_output=True, text=True)
    assert status.stdout.strip() == ""                       # nothing left in the project tree


def test_plain_nofork_that_works_stages_nothing(reactor_ws, cfg, script, monkeypatch):
    def boom(self):
        raise AssertionError("no Maven version needed when plain runNoFork works")
    monkeypatch.setattr(OpenRewriteRunner, "_maven_supports_tail", boom)
    script["runs"] = [(1, COMPILE_LOG), (1, COMPILE_LOG), (0, OK_LOG)]
    res = OpenRewriteRunner(reactor_ws, cfg).run([RecipeRef(id=UP21)])
    assert res.ok and res.rung == "nofork" and len(script["calls"]) == 3


def test_plain_nofork_failing_elsewhere_stages_nothing(reactor_ws, cfg, script):
    runner_mod._MAVEN_VERSIONS[str(cfg.build.mvn)] = "Apache Maven 3.9.10"
    other = SIBLING_LOG.replace("com.example.shop:shop-domain", "org.other:lib")
    script["runs"] = [(1, COMPILE_LOG), (1, COMPILE_LOG), (1, other)]
    res = OpenRewriteRunner(reactor_ws, cfg).run([RecipeRef(id=UP21)])
    assert not res.ok and res.rung == "nofork" and len(script["calls"]) == 3


def test_module_held_by_the_local_repository_is_never_staged(reactor_ws, cfg, script):
    local = reactor_ws.run_dir.parent / "shared-repo"
    d = local / "com/example/shop/shop-domain/1.0-SNAPSHOT"
    d.mkdir(parents=True)
    (d / "shop-domain-1.0-SNAPSHOT.jar").write_bytes(b"real")
    cfg.build.local_repo = str(local)
    runner_mod._MAVEN_VERSIONS[str(cfg.build.mvn)] = "Apache Maven 3.9.10"
    script["runs"] = [(1, COMPILE_LOG), (1, COMPILE_LOG), (1, SIBLING_LOG)]
    res = OpenRewriteRunner(reactor_ws, cfg).run([RecipeRef(id=UP21)])
    assert len(script["calls"]) == 3 and res.rung == "nofork"       # nothing to stage: 4a's result stands


def test_nofork_stubs_removed_even_when_the_run_fails(reactor_ws, cfg, script):
    runner_mod._MAVEN_VERSIONS[str(cfg.build.mvn)] = "Apache Maven 3.9.9 (x)"
    script["runs"] = [(1, COMPILE_LOG), (1, COMPILE_LOG), (1, SIBLING_LOG), (1, SIBLING_LOG)]
    res = OpenRewriteRunner(reactor_ws, cfg).run([RecipeRef(id=UP21)])
    assert not res.ok and res.rung == "nofork-stubs" and "shop-domain" in res.error
    assert not (reactor_ws.run_dir / runner_mod.PRIVATE_REPO_DIR).exists()


def test_leftover_private_repository_is_removed_when_the_runner_starts(ws, cfg, script):
    left = ws.run_dir / runner_mod.PRIVATE_REPO_DIR / "x"
    left.mkdir(parents=True)
    script["runs"] = [(0, OK_LOG)]
    _run(ws, cfg)
    assert not (ws.run_dir / runner_mod.PRIVATE_REPO_DIR).exists()


def test_old_maven_runs_nofork_as_today_and_says_so(reactor_ws, cfg, script, caplog):
    runner_mod._MAVEN_VERSIONS[str(cfg.build.mvn)] = "Apache Maven 3.8.7; Java version: 21"
    script["runs"] = [(1, COMPILE_LOG), (1, COMPILE_LOG), (1, SIBLING_LOG)]
    with caplog.at_level(logging.INFO, logger="sbmig.rewrite"):
        res = OpenRewriteRunner(reactor_ws, cfg).run([RecipeRef(id=UP21)])
    assert not res.ok and res.rung == "nofork" and len(script["calls"]) == 3
    assert not any(a.startswith("-Dmaven.repo.local.tail") for a in script["calls"][2]["cmd"])
    assert "Apache Maven 3.8.7 has no maven.repo.local.tail (Maven 3.9 or newer)" in caplog.text


def test_single_module_needs_no_maven_version(ws, cfg, script, monkeypatch):
    def boom(self):
        raise AssertionError("mvn -v asked for a project without reactor siblings")
    monkeypatch.setattr(OpenRewriteRunner, "_maven_supports_tail", boom)
    script["runs"] = [(1, COMPILE_LOG), (1, COMPILE_LOG), (1, SIBLING_LOG)]
    assert _run(ws, cfg).rung == "nofork"


def test_tail_is_the_repository_of_the_command(reactor_ws, cfg, script, tmp_path):
    runner_mod._MAVEN_VERSIONS[str(cfg.build.mvn)] = "Apache Maven 3.9.10"
    m2 = tmp_path / "data-m2"
    m2.mkdir()
    cfg.build.local_repo = None
    cfg.build.extra_args = [*cfg.build.extra_args, f"-Dmaven.repo.local={m2}"]
    script["runs"] = [(1, COMPILE_LOG), (1, COMPILE_LOG), (1, SIBLING_LOG), (0, OK_LOG)]
    OpenRewriteRunner(reactor_ws, cfg).run([RecipeRef(id=UP21)])
    cmd = script["calls"][3]["cmd"]
    assert f"-Dmaven.repo.local.tail={m2}" in cmd
    assert len([a for a in cmd if a.startswith("-Dmaven.repo.local=")]) == 1


def test_a_tail_that_does_not_exist_is_never_used(reactor_ws, cfg, script, tmp_path, monkeypatch):
    # a `<localRepository>` read out of a comment of the stock global settings.xml names a folder that does not exist
    import sbmig.build.mvn as mvn_mod
    import sbmig.build.pomless as pomless_mod
    real = tmp_path / "real-m2"
    real.mkdir()
    cfg.build.local_repo = None
    monkeypatch.setattr(pomless_mod, "maven_local_repo", lambda cfg: Path("/path/to/local/repo"))
    monkeypatch.setattr(mvn_mod, "local_repo_path", lambda cfg: real)
    runner_mod._MAVEN_VERSIONS[str(cfg.build.mvn)] = "Apache Maven 3.9.10"
    script["runs"] = [(1, COMPILE_LOG), (1, COMPILE_LOG), (1, SIBLING_LOG), (0, OK_LOG)]
    OpenRewriteRunner(reactor_ws, cfg).run([RecipeRef(id=UP21)])
    assert f"-Dmaven.repo.local.tail={real}" in script["calls"][3]["cmd"]
    monkeypatch.setattr(mvn_mod, "local_repo_path", lambda cfg: Path("/nowhere/either"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "no-home")
    script["runs"] = [(1, COMPILE_LOG), (1, COMPILE_LOG), (0, OK_LOG)]
    res = OpenRewriteRunner(reactor_ws, cfg).run([RecipeRef(id=UP21)])
    assert not any(a.startswith("-Dmaven.repo.local") for a in script["calls"][6]["cmd"])
    assert res.ok and res.tolerated == [] and res.rung == "nofork"


# ------------------------------------------------------------------------------------------------ pure helpers
def test_failed_goals_reads_coordinates_execution_and_project():
    text = ANT_LOG + ENFORCER_LOG + SIBLING_LOG + RECIPE_LOG
    goals = failed_goals(text)
    assert [(g.key, g.version, g.goal, g.execution, g.project) for g in goals] == [
        ("org.apache.maven.plugins:maven-antrun-plugin", "1.7", "run", "assemble", "shop-web"),
        ("org.apache.maven.plugins:maven-enforcer-plugin", "1.4.1", "enforce", "x", "v"),
        ("org.openrewrite.maven:rewrite-maven-plugin", "6.46.1", "run", "default-cli", "demo")]
    assert lifecycle_failure(RECIPE_LOG) is None
    assert lifecycle_failure(SIBLING_LOG) is None
    assert lifecycle_failure(COMPILE_LOG).is_compiler
    assert lifecycle_failure(TEST_COMPILE_LOG).is_compiler
    assert not lifecycle_failure(ANT_LOG).is_compiler


def test_failed_goal_of_a_goal_invoked_by_prefix():
    # measured: `mvn antrun:run@assemble` prints the full coordinates too
    line = ("[ERROR] Failed to execute goal org.apache.maven.plugins:maven-checkstyle-plugin:3.6.0:check (default-cli) "
            "on project shop-domain: You have 3 Checkstyle violations. -> [Help 1]")
    g = failed_goals(line)[0]
    assert g.artifact_id == "maven-checkstyle-plugin" and g.execution == "default-cli"


def test_skip_table_rows_are_valid_and_verified():
    path = Path(runner_mod.PACKAGE_ROOT) / "knowledge/rewrite/skip_properties.yml"
    rows = load_skip_table(path)
    by = {r.artifact_id: r.define for r in rows}
    assert by["maven-antrun-plugin"] == "maven.antrun.skip=true"
    assert by["maven-enforcer-plugin"] == "enforcer.skip=true"
    import yaml
    raw = yaml.safe_load(path.read_text())["plugins"]
    assert all(r.get("verified") for r in raw) and len(rows) == len(raw)


def test_skip_rows_parse_and_merge():
    assert parse_skip_row({"plugin": "a:b", "property": "x.skip"}) == SkipRow("a:b", "x.skip", "true")
    assert parse_skip_row({"plugin": "b", "property": "x.mode=off"}) == SkipRow("b", "x.mode", "off")
    assert parse_skip_row({"plugin": "a:b:c", "property": "x"}) is None
    assert parse_skip_row({"plugin": "a:b", "property": "x y"}) is None
    assert parse_skip_row({"plugin": "a:b"}) is None
    table = [SkipRow("org.codehaus.mojo:license-maven-plugin", "license.skipCheckLicense"),
             SkipRow("com.mycila:license-maven-plugin", "license.skip")]
    merged = merge_skip_rows(table, [{"plugin": "com.mycila:license-maven-plugin", "property": "own.skip"}])
    assert [r.define for r in merged] == ["own.skip=true", "license.skipCheckLicense=true"]
    g = failed_goals("[ERROR] Failed to execute goal com.mycila:license-maven-plugin:4.6:check (x) on project v: no")[0]
    assert skip_defines(g, table) == ["license.skip=true"]


def test_maven_version_and_tail_support():
    assert maven_version("Apache Maven 3.9.10 (5f51); Java version: 21") == (3, 9, 10)
    assert supports_repo_tail(maven_version("Apache Maven 3.9.0"))
    assert not supports_repo_tail(maven_version("Apache Maven 3.8.7"))
    assert not supports_repo_tail(maven_version("mvn not found"))


def _pom(path, g, a, v, *, packaging="jar", parent=None, deps=()):
    return PomInfo(path=path, group_id=g, artifact_id=a, version=v, packaging=packaging,
                   parent=GAV(group_id=parent[0], artifact_id=parent[1], version=parent[2]) if parent else None,
                   dependencies=[GAV(group_id=d[0], artifact_id=d[1], version=d[2], type=d[3] if len(d) > 3 else None,
                                     classifier=d[4] if len(d) > 4 else None) for d in deps])


def test_plan_stubs_picks_depended_modules_files_and_parent_poms():
    par = ("g", "parent", "1")
    poms = [_pom("pom.xml", "g", "parent", "1", packaging="pom"),
            _pom("a/pom.xml", "g", "a", "1", parent=par),
            _pom("b/pom.xml", "g", "b", "1", parent=par),
            _pom("c/pom.xml", "g", "c", "1", parent=par,
                 deps=[("g", "a", "1"), ("g", "a", "1", "test-jar"), ("g", "b", None, None, "api"),
                       ("org.x", "lib", "2")]),
            _pom("d/pom.xml", "g", "d", "${revision}", parent=par),
            _pom("e/pom.xml", "g", "e", "1", parent=par, deps=[("g", "d", "${revision}")])]
    stubs, notes = plan_stubs(poms)
    by = {s.artifact_id: s for s in stubs}
    assert set(by) == {"a", "b", "parent"}
    assert by["a"].files == {":jar", "tests:jar"} and by["b"].files == {"api:jar"}
    assert by["parent"].pom_only and not by["a"].pom_only and by["a"].parent_key == "g:parent"
    assert any("g:d:${revision}" in n for n in notes)
    assert any(n.startswith("more than 1 modules") for n in plan_stubs(poms, cap=1)[1])


def test_place_stubs_packs_classes_and_keeps_poms_readable(tmp_path):
    root = tmp_path / "proj"
    (root / "a/target/classes/x").mkdir(parents=True)
    (root / "a/target/classes/x/A.class").write_bytes(b"\xca\xfe")
    (root / "a/target/test-classes").mkdir(parents=True)
    (root / "a/target/test-classes/T.class").write_bytes(b"\xca\xfe")
    outside = tmp_path / "secret.txt"
    outside.write_text("no")
    os.symlink(outside, root / "a/target/classes/link.txt")
    (root / "pom.xml").write_text(ROOT_POM)
    (root / "a/pom.xml").write_text(DOMAIN_POM)
    (root / "r").mkdir()
    (root / "r/pom.xml").write_text(DOMAIN_POM.replace("<version>1.0-SNAPSHOT</version></parent>",
                                                       "<version>${revision}</version></parent>"))
    par = ("com.example.shop", "shop-parent", "1.0-SNAPSHOT")
    poms = [_pom("pom.xml", *par, packaging="pom"), _pom("a/pom.xml", "com.example.shop", "shop-domain",
                                                         "1.0-SNAPSHOT", parent=par),
            _pom("r/pom.xml", "com.example.shop", "rev", "1.0-SNAPSHOT", parent=par),
            _pom("w/pom.xml", "com.example.shop", "w", "1.0-SNAPSHOT", parent=par,
                 deps=[("com.example.shop", "shop-domain", "1.0-SNAPSHOT"),
                       ("com.example.shop", "shop-domain", "1.0-SNAPSHOT", "test-jar"),
                       ("com.example.shop", "rev", "1.0-SNAPSHOT")])]
    stubs, _ = plan_stubs(poms)
    repo = tmp_path / "run/rewrite-repo"
    placed = place_stubs(stubs, root, repo)
    d = repo / "com/example/shop/shop-domain/1.0-SNAPSHOT"
    with zipfile.ZipFile(d / "shop-domain-1.0-SNAPSHOT.jar") as z:
        assert "x/A.class" in z.namelist() and "link.txt" not in z.namelist()
    with zipfile.ZipFile(d / "shop-domain-1.0-SNAPSHOT-tests.jar") as z:
        assert "T.class" in z.namelist()
    assert (d / "shop-domain-1.0-SNAPSHOT.pom").is_file()
    assert (repo / "com/example/shop/shop-parent/1.0-SNAPSHOT/shop-parent-1.0-SNAPSHOT.pom").is_file()
    rev = repo / "com/example/shop/rev/1.0-SNAPSHOT"
    assert (rev / "rev-1.0-SNAPSHOT.jar").is_file() and not (rev / "rev-1.0-SNAPSHOT.pom").exists()
    assert any(p.startswith("com.example.shop:rev:1.0-SNAPSHOT [rev-1.0-SNAPSHOT.jar (empty)]") for p in placed)
    assert not pom_as_written_ok(root / "r/pom.xml") and pom_as_written_ok(root / "a/pom.xml")


def test_place_stubs_without_a_placeable_parent_leaves_the_pom_out(tmp_path):
    root = tmp_path / "proj"
    (root / "a").mkdir(parents=True)
    (root / "pom.xml").write_text(ROOT_POM.replace("<version>1.0-SNAPSHOT</version>", "<version>${revision}</version>"))
    (root / "a/pom.xml").write_text(DOMAIN_POM)
    par = ("com.example.shop", "shop-parent", "1.0-SNAPSHOT")
    poms = [_pom("pom.xml", *par, packaging="pom"),
            _pom("a/pom.xml", "com.example.shop", "shop-domain", "1.0-SNAPSHOT", parent=par),
            _pom("w/pom.xml", "com.example.shop", "w", "1.0-SNAPSHOT", parent=par,
                 deps=[("com.example.shop", "shop-domain", "1.0-SNAPSHOT")])]
    stubs, _ = plan_stubs(poms)
    repo = tmp_path / "repo"
    place_stubs(stubs, root, repo)
    assert sorted(p.name for p in repo.rglob("*") if p.is_file()) == ["shop-domain-1.0-SNAPSHOT.jar"]


def test_every_rung_gets_the_settings_copy(reactor_ws, cfg, script, monkeypatch, tmp_path):
    import contextlib
    from types import SimpleNamespace

    from sbmig.rewrite.settings_translate import PreparedSettings
    original = tmp_path / "settings.xml"
    original.write_text("<settings/>")
    copy = tmp_path / "copy.xml"
    copy.write_text("<settings/>")
    cfg.build.settings_file = str(original)
    monkeypatch.setattr("sbmig.build.mvn.maven_global_settings", lambda cfg: None)
    record = {"translated": True, "shadows": [], "skipped": [], "reason": None}

    @contextlib.contextmanager
    def fake_settings(cfg, root, defines):
        yield PreparedSettings(path=copy, translation=SimpleNamespace(needed=True, record=lambda: record))
    monkeypatch.setattr(runner_mod, "openrewrite_settings", fake_settings)
    runner_mod._MAVEN_VERSIONS[str(cfg.build.mvn)] = "Apache Maven 3.9.10"
    script["runs"] = [(1, COMPILE_LOG), (1, ANT_LOG), (1, ANT_LOG), (1, SIBLING_LOG), (0, OK_LOG)]
    res = OpenRewriteRunner(reactor_ws, cfg).run([RecipeRef(id=UP21)], extra_args=["-pl", "web", "-am"])
    assert res.ok and res.rung == "nofork-stubs"
    for c in script["calls"]:
        assert c["cmd"][c["cmd"].index("-s") + 1] == str(copy) and str(original.absolute()) not in c["cmd"]


def test_unresolved_artifacts_names_the_dependencies_not_the_project():
    text = SIBLING_LOG + ("[ERROR] Caused by: The following artifacts could not be resolved: "
                          "com.example.shop:shop-parent:pom:1.0-SNAPSHOT (absent)\n"
                          "[ERROR] Could not find artifact com.example.shop:shop-domain:jar:tests:1.0-SNAPSHOT\n")
    assert unresolved_artifacts(text) == ["com.example.shop:shop-domain", "com.example.shop:shop-parent"]
    assert unresolved_artifacts(COMPILE_LOG + ANT_LOG) == []


def test_missing_from_keeps_only_what_no_local_repository_holds(tmp_path):
    par = ("g", "parent", "1")
    poms = [_pom("pom.xml", "g", "parent", "1", packaging="pom"),
            _pom("a/pom.xml", "g", "a", "1", parent=par), _pom("b/pom.xml", "g", "b", "1", parent=par),
            _pom("c/pom.xml", "g", "c", "1", parent=par,
                 deps=[("g", "a", "1"), ("g", "b", "1"), ("g", "b", "1", "test-jar")])]
    r1, r2 = tmp_path / "head", tmp_path / "tail"
    (r1 / "g/a/1").mkdir(parents=True)
    (r1 / "g/a/1/a-1.jar").write_bytes(b"real")
    (r2 / "g/b/1").mkdir(parents=True)
    (r2 / "g/b/1/b-1.jar").write_bytes(b"real")
    (r2 / "g/parent/1").mkdir(parents=True)
    (r2 / "g/parent/1/parent-1.pom").write_text("<project/>")
    stubs, _ = plan_stubs(poms)
    left = {s.artifact_id: s for s in missing_from(stubs, [r1, r2])}
    assert "a" not in left                                           # the real jar is used, never hidden
    assert left["b"].held == {":jar"} and left["parent"].held == {"pom"}
    root = tmp_path / "proj"
    for rel, text in (("pom.xml", ROOT_POM), ("b/pom.xml", DOMAIN_POM)):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    repo = tmp_path / "priv"
    place_stubs(list(left.values()), root, repo)
    assert sorted(p.name for p in repo.rglob("*") if p.is_file()) == ["b-1-tests.jar", "b-1.pom"]


# ------------------------------------------------------------------------------------------------ integration
# Real Maven + the real rewrite-maven-plugin. Every project is its own git repository (a copy without `.git`
# under an enclosing repository that ignores it makes OpenRewrite change nothing). The group is unique so the
# test can check that the shared local repository never gets a reactor module.
JDK21 = Path(os.environ.get("SBMIG_TEST_JAVA21_HOME",
                            "/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-21.0.1/Contents/Home"))
IT_GROUP = "com.example.laddertest"
IT_RECIPES = [RecipeRef(id=UP21), RecipeRef(id="org.openrewrite.java.spring.boot4.UpgradeSpringBoot_4_0")]
IT_ROOT = f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>
    <version>2.7.18</version><relativePath/></parent>
  <groupId>{IT_GROUP}</groupId><artifactId>shop-parent</artifactId><version>1.0-SNAPSHOT</version>
  <packaging>pom</packaging>
  <properties><java.version>1.8</java.version></properties>
  <modules><module>domain</module><module>web</module></modules>
</project>
"""
IT_DOMAIN = f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent><groupId>{IT_GROUP}</groupId><artifactId>shop-parent</artifactId><version>1.0-SNAPSHOT</version></parent>
  <artifactId>shop-domain</artifactId>
  @BUILD@
</project>
"""
IT_WEB = f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent><groupId>{IT_GROUP}</groupId><artifactId>shop-parent</artifactId><version>1.0-SNAPSHOT</version></parent>
  <artifactId>shop-web</artifactId>
  <dependencies>
    <dependency><groupId>{IT_GROUP}</groupId><artifactId>shop-domain</artifactId><version>${{project.version}}</version></dependency>
    <dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-web</artifactId></dependency>
  </dependencies>
  @BUILD@
</project>
"""
IT_ORDER = "package com.example.shop.domain;\npublic class Order { public String id() { return \"o-1\"; } }\n"
IT_CONTROLLER = """package com.example.shop.web;
import javax.servlet.http.HttpServletRequest;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import com.example.shop.domain.Order;
@RestController
public class OrderController {
    @GetMapping("/order")
    public String order(HttpServletRequest req) {
        @BODY@
        return new Order().id() + req.getRequestURI();
    }
}
"""
REMOVED_API = "Object u = sun.misc.BASE64Encoder.class;   // removed after Java 8"
ANTRUN = """<build><plugins><plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-antrun-plugin</artifactId>
    <version>1.7</version><executions><execution><id>assemble</id><phase>initialize</phase><goals><goal>run</goal></goals>
      <configuration><target><copy todir="${project.build.directory}/web"><fileset dir="${basedir}/../../DEV/public_html"/></copy></target></configuration>
    </execution></executions></plugin></plugins></build>"""
SOURCE_15 = """<build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId>
    <configuration><source>1.5</source><target>1.5</target></configuration></plugin></plugins></build>"""
CONTROLLER = "web/src/main/java/com/example/shop/web/OrderController.java"


def _shared_local_repo() -> Path:
    return Path.home() / ".m2" / "repository"


@pytest.fixture()
def real(tmp_path, cfg, monkeypatch):
    from sbmig.build import maven_available
    if not JDK21.exists():
        pytest.skip("JDK 21 not available")
    ok, msg = maven_available(cfg)
    if not ok:
        pytest.skip(f"mvn not available: {msg}")
    cfg.build.java_home = str(JDK21)
    cfg.openrewrite.timeout_minutes = 8
    monkeypatch.setattr(runner_mod, "_MAVEN_VERSIONS", {})

    def make(*, domain_build="", web_build="", body=REMOVED_API, single=False) -> Workspace:
        src = tmp_path / "src"
        if single:
            files = {"pom.xml": IT_ROOT.replace("<packaging>pom</packaging>", "").replace(
                         "<modules><module>domain</module><module>web</module></modules>",
                         "<dependencies><dependency><groupId>org.springframework.boot</groupId>"
                         "<artifactId>spring-boot-starter-web</artifactId></dependency></dependencies>"),
                     "src/main/java/com/example/shop/web/OrderController.java":
                         IT_CONTROLLER.replace("@BODY@", body).replace("import com.example.shop.domain.Order;\n", "")
                         .replace("new Order().id()", "\"o\""),}
        else:
            files = {"pom.xml": IT_ROOT, "domain/pom.xml": IT_DOMAIN.replace("@BUILD@", domain_build),
                     "web/pom.xml": IT_WEB.replace("@BUILD@", web_build),
                     "domain/src/main/java/com/example/shop/domain/Order.java": IT_ORDER,
                     CONTROLLER: IT_CONTROLLER.replace("@BODY@", body)}
        for rel, text in files.items():
            (src / rel).parent.mkdir(parents=True, exist_ok=True)
            (src / rel).write_text(text)
        w = Workspace.from_input(src, tmp_path / "out", run_id="it-ladder")
        w.git_init()
        return w
    return make


def _assert_converted(ws: Workspace, res: RewriteResult, controller: str = CONTROLLER) -> None:
    assert res.ok, res.error
    text = ws.read(controller)
    assert "import jakarta.servlet.http.HttpServletRequest;" in text and "javax.servlet" not in text
    assert controller in res.changed_files and "pom.xml" in res.changed_files
    assert "<version>2.7.18</version>" not in ws.read("pom.xml")
    assert not (_shared_local_repo() / "com/example/laddertest").exists()
    assert not (ws.run_dir / runner_mod.PRIVATE_REPO_DIR).exists()


@pytest.mark.integration
def test_real_compile_error_in_one_module_runs_tolerant(real, cfg):
    ws = real()
    res = OpenRewriteRunner(ws, cfg).run(IT_RECIPES)
    assert res.rung == "tolerant" and res.tolerated == [TOLERATE_COMPILE] and res.forked
    _assert_converted(ws, res)


@pytest.mark.integration
def test_real_source_1_5_runs_tolerant(real, cfg):
    ws = real(domain_build=SOURCE_15, body="")
    res = OpenRewriteRunner(ws, cfg).run(IT_RECIPES)
    assert res.rung == "tolerant" and res.tried[0].startswith("forked: compile")
    _assert_converted(ws, res)
    assert "domain/pom.xml" in res.changed_files


@pytest.mark.integration
def test_real_failing_antrun_is_skipped(real, cfg):
    ws = real(web_build=ANTRUN, body="")
    res = OpenRewriteRunner(ws, cfg).run(IT_RECIPES)
    assert res.rung == "skipped" and res.tolerated == ["maven.antrun.skip=true"]
    _assert_converted(ws, res)


@pytest.mark.integration
def test_real_nofork_with_reactor_stubs(real, cfg):
    cfg.openrewrite.skip_retries = 0                 # antrun is not skipped: the ladder reaches runNoFork
    ws = real(web_build=ANTRUN, body="")
    res = OpenRewriteRunner(ws, cfg).run(IT_RECIPES)
    if not supports_repo_tail(maven_version(runner_mod._MAVEN_VERSIONS.get(str(cfg.build.mvn), ""))):
        pytest.skip("Maven older than 3.9: no maven.repo.local.tail")
    assert res.rung == "nofork-stubs" and not res.forked
    _assert_converted(ws, res)
    ev = _rewrite_events(ws)[-1]
    assert ev["stubs"] and ev["stubs"][0].startswith(f"{IT_GROUP}:shop-domain:1.0-SNAPSHOT")
    assert Path(ev["tail"]).is_dir()
    assert "Downloading from" not in Path(res.log_path).read_text()      # everything came from the tail


@pytest.mark.integration
def test_real_nofork_with_reactor_stubs_for_one_module(real, cfg):
    cfg.openrewrite.skip_retries = 0
    ws = real(web_build=ANTRUN, body="")
    res = OpenRewriteRunner(ws, cfg).run(IT_RECIPES, extra_args=["-pl", "web", "-am"])
    if res.rung == "nofork":
        pytest.skip("Maven older than 3.9: no maven.repo.local.tail")
    assert res.rung == "nofork-stubs"
    assert res.ok, res.error
    assert "import jakarta.servlet.http.HttpServletRequest;" in ws.read(CONTROLLER)
    assert not (_shared_local_repo() / "com/example/laddertest").exists()


@pytest.mark.integration
def test_real_single_module_that_does_not_compile_prefers_tolerant(real, cfg):
    ws = real(single=True)
    res = OpenRewriteRunner(ws, cfg).run(IT_RECIPES)
    assert res.rung == "tolerant" and res.forked
    _assert_converted(ws, res, controller="src/main/java/com/example/shop/web/OrderController.java")


@pytest.mark.integration
def test_real_single_module_that_does_not_compile_still_converts_without_the_ladder(real, cfg):
    cfg.openrewrite.ladder = False                   # today's runNoFork fallback still works for one module
    ws = real(single=True)
    res = OpenRewriteRunner(ws, cfg).run(IT_RECIPES)
    assert res.rung == "nofork" and not res.forked
    _assert_converted(ws, res, controller="src/main/java/com/example/shop/web/OrderController.java")


@pytest.mark.integration
def test_real_project_that_compiles_needs_rung_one_only(real, cfg):
    ws = real(body="")
    res = OpenRewriteRunner(ws, cfg).run(IT_RECIPES)
    assert res.rung == "forked" and res.tolerated == [] and res.tried == []
    _assert_converted(ws, res)
    assert [e["rung"] for e in _rewrite_events(ws)] == ["forked"]


def _retry_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "→ retrying with" in r.getMessage()]


def test_one_log_line_per_retry_with_the_ladder_off(ws, cfg, script, caplog):
    cfg.openrewrite.ladder = False
    script["runs"] = [(1, COMPILE_LOG), (0, OK_LOG)]
    with caplog.at_level(logging.INFO, logger="sbmig.rewrite"):
        _run(ws, cfg)
    assert _retry_lines(caplog) == ["rewrite: forked run failed in compile → retrying with runNoFork"]


def test_one_log_line_per_retry_with_the_ladder_on(ws, cfg, script, caplog):
    script["runs"] = [(1, COMPILE_LOG), (1, ANT_LOG), (1, ANT_LOG), (0, OK_LOG)]
    with caplog.at_level(logging.INFO, logger="sbmig.rewrite"):
        _run(ws, cfg)
    assert len(script["calls"]) == 4
    assert _retry_lines(caplog) == [
        "rewrite: forked run failed in compile → retrying with compile errors tolerated",
        "rewrite: tolerant run failed in maven-antrun-plugin:run (assemble) → retrying with maven-antrun-plugin "
        "skipped (maven.antrun.skip=true)",
        "rewrite: skipped run failed → retrying with runNoFork"]


# The reviewer's case: a release version whose module does not compile on JDK 21 (an old Lombok: `Fatal error
# compiling`, so the tolerant rung fails too) and whose REAL jar the run's local repository already holds. Plain
# runNoFork (4a) must use that jar with its classes; no stub may hide it.
REL_ORDER = """package com.example.shop.domain;
import java.util.ArrayList;
import java.util.List;
public class Order {
    public List<String> items() { List<String> l = new ArrayList<>(); l.add("a"); return l; }
    public String id() { return "o-1"; }
}
"""
REL_LOMBOK = ("<dependencies><dependency><groupId>org.projectlombok</groupId><artifactId>lombok</artifactId>"
              "<version>1.18.12</version><scope>provided</scope></dependency></dependencies>")
REL_BODY = "String first = new Order().items().get(0);"


def _released(real, tmp_path, cfg, *, with_jar: bool) -> Workspace:
    import subprocess
    ws = real(domain_build=REL_LOMBOK, body=REL_BODY)
    for rel in ("pom.xml", "domain/pom.xml", "web/pom.xml"):
        ws.write(rel, ws.read(rel).replace("1.0-SNAPSHOT", "1.0.0"))
    ws.write("domain/src/main/java/com/example/shop/domain/Order.java",
             REL_ORDER.replace("public class Order {", "@lombok.Getter public class Order { private String name;"))
    subprocess.run(["git", "commit", "-qam", "release"], cwd=ws.root, check=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t"})
    # the run's local repository: a private head holding (or not) the real jar, the shared repository as its tail
    head = tmp_path / "run-local-repo"
    head.mkdir()
    cfg.build.local_repo = str(head)
    cfg.build.extra_args = [*cfg.build.extra_args, f"-Dmaven.repo.local.tail={_shared_local_repo()}"]
    # sbmig's own BOM lookup reads only the local repository: give the versions BOM 3.37.0 manages
    cfg.openrewrite.recipe_artifact_versions = {"org.openrewrite.recipe:rewrite-migrate-java": "3.42.0",
                                                "org.openrewrite.recipe:rewrite-spring": "6.37.0"}
    if with_jar:
        src, out = tmp_path / "jarsrc/com/example/shop/domain", tmp_path / "jarout"
        src.mkdir(parents=True)
        (src / "Order.java").write_text(REL_ORDER)
        subprocess.run([str(JDK21 / "bin/javac"), "--release", "8", "-d", str(out), str(src / "Order.java")],
                       check=True, capture_output=True)
        d = head / "com/example/laddertest/shop-domain/1.0.0"
        d.mkdir(parents=True)
        with zipfile.ZipFile(d / "shop-domain-1.0.0.jar", "w") as z:
            z.write(out / "com/example/shop/domain/Order.class", "com/example/shop/domain/Order.class")
    return ws


def _needs_maven_39(cfg):
    from sbmig.build.mvn import maven_available
    if not supports_repo_tail(maven_version(maven_available(cfg)[1])):
        pytest.skip("Maven older than 3.9: no maven.repo.local.tail")


@pytest.mark.integration
def test_real_sibling_jar_in_the_local_repository_is_used_not_stubbed(real, cfg, tmp_path):
    _needs_maven_39(cfg)
    ws = _released(real, tmp_path, cfg, with_jar=True)
    res = OpenRewriteRunner(ws, cfg).run(IT_RECIPES)
    assert res.rung == "nofork" and [t.split(":")[0] for t in res.tried] == ["forked", "tolerant"]
    _assert_converted(ws, res)
    assert "new Order().items().getFirst()" in ws.read(CONTROLLER)      # the module's own types were available
    assert not any("private_repo" in e for e in _rewrite_events(ws))     # nothing staged


@pytest.mark.integration
def test_real_sibling_jar_absent_is_staged(real, cfg, tmp_path):
    _needs_maven_39(cfg)
    ws = _released(real, tmp_path, cfg, with_jar=False)
    res = OpenRewriteRunner(ws, cfg).run(IT_RECIPES)
    assert res.rung == "nofork-stubs" and [t.split(":")[0] for t in res.tried] == ["forked", "tolerant", "nofork"]
    _assert_converted(ws, res)
    ev = _rewrite_events(ws)[-1]
    assert ev["stubs"][0].startswith(f"{IT_GROUP}:shop-domain:1.0.0") and "(empty)" in ev["stubs"][0]
    # the stub lived only in the private folder: the run's local repository never got a shop-domain jar
    assert not (tmp_path / "run-local-repo/com/example/laddertest/shop-domain/1.0.0/shop-domain-1.0.0.jar").exists()
