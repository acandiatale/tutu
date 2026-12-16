"""Contract v2.1z-el rule 1: a remediation-only run on a tree without a top pom builds what the migration builds.

`Orchestrator._remediation_scope` asks `aggregator.plan_aggregator`: its modules are the build targets, the poms it
leaves out (`pom_only`, `excluded`) are never built, resolved or touched, go into the journal event
`remediation_build_targets` (`left_out`) and the state, and are named once in the remediation's Korean report and in
the English run report. A tree with a top pom is unchanged.

Real: the orchestrator's flow `remediation`, `chain.run_only`, the remediation intake, `ServerMaven` (target choice,
command, `dependency:tree` parsing), `build_inventory`, `plan_round`, `apply`. Fake: the IVAS scanner, the Maven
process (a runner that answers per working folder from the poms on disk), the version source."""
from __future__ import annotations

import re
import types
from pathlib import Path

import pytest

from sbmig.build.mvn import ProcessResult
from sbmig.core.config import BuildConfig, RemediationConfig
from sbmig.core.workspace import Workspace
from sbmig.remediations import apply as apply_mod
from sbmig.remediations import chain
from sbmig.remediations.inventory import build_inventory
from sbmig.remediations.maven import ServerMaven
from sbmig.remediations.models import RemediationState
from sbmig.remediations.planner import plan_round
from sbmig.remediations.report import left_out_line

from ..remediations.fakes import (FakeIntakeFns, FakeIvas, FakeScanner, FakeVersions, finding, make_cfg,
                                  make_components, scan_result)
from .fakes import FakeBuildRunner, journal_events
from .test_remediation_flow import IVAS_ENV, orch_for, rem_cfg, upload

LIB = ("    <dependency>\n      <groupId>example</groupId>\n      <artifactId>lib</artifactId>\n"
       "      <version>1.0</version>\n    </dependency>\n")


def pom(a, packaging="jar", parent=None, modules=(), deps="", group="com.example"):
    par = ""
    if parent:
        g, pa, v, rel = parent
        par = (f"  <parent>\n    <groupId>{g}</groupId>\n    <artifactId>{pa}</artifactId>\n    <version>{v}</version>\n"
               + ("    <relativePath/>\n" if rel == "" else "") + "  </parent>\n")
    mods = ("  <modules>\n" + "".join(f"    <module>{m}</module>\n" for m in modules) + "  </modules>\n") if modules else ""
    dep = f"  <dependencies>\n{deps}  </dependencies>\n" if deps else ""
    return (f"<project>\n  <modelVersion>4.0.0</modelVersion>\n{par}  <groupId>{group}</groupId>\n"
            f"  <artifactId>{a}</artifactId>\n  <version>1.0.0</version>\n  <packaging>{packaging}</packaging>\n"
            f"{mods}{dep}</project>\n")


BATCH = pom("batch", parent=("com.example.inhouse", "base-parent", "4.0.0", ""))
SVC = pom("{a}", deps=LIB, group="example")
TREES = {
    # (a) the company shape: DEV holds the application, APP/BATCH holds only its pom
    "a": {"DEV/pom.xml": pom("dev", deps=LIB), "DEV/src/main/java/App.java": "class App {}\n",
          "APP/BATCH/pom.xml": BATCH},
    # (b) DEV aggregates core and web, both inherit DEV; the same pom-only APP/BATCH
    "b": {"DEV/pom.xml": pom("dev", "pom", modules=("core", "web")),
          "DEV/core/pom.xml": pom("dev-core", parent=("com.example", "dev", "1.0.0", None), deps=LIB),
          "DEV/core/src/main/java/Core.java": "class Core {}\n",
          "DEV/web/pom.xml": pom("dev-web", "war", parent=("com.example", "dev", "1.0.0", None)),
          "DEV/web/src/main/java/Web.java": "class Web {}\n",
          "APP/BATCH/pom.xml": BATCH},
    # (e) a lone aggregator app listing ../core, an unlinked batch beside it
    "e": {"app/pom.xml": pom("app", "pom", modules=("../core",)), "core/pom.xml": SVC.replace("{a}", "core"),
          "batch/pom.xml": SVC.replace("{a}", "batch")},
    # (f) separate services, code in each (per-service targets, nothing left out)
    "f": {"svc-a/pom.xml": SVC.replace("{a}", "svc-a"), "svc-a/src/main/java/A.java": "class A {}\n",
          "svc-b/pom.xml": SVC.replace("{a}", "svc-b"), "svc-b/src/main/java/B.java": "class B {}\n"},
    # (g) two services, one of them only a pom
    "g": {"svc-a/pom.xml": SVC.replace("{a}", "svc-a"), "svc-a/src/main/java/A.java": "class A {}\n",
          "svc-b/pom.xml": SVC.replace("{a}", "svc-b")},
    # control: the same content as (a) with a pom at the top
    "c": {"pom.xml": pom("dev", deps=LIB), "src/main/java/App.java": "class App {}\n", "APP/BATCH/pom.xml": BATCH},
}
SCOPE = {"a": (["DEV"], ["APP/BATCH/pom.xml"]), "b": (["DEV"], ["APP/BATCH/pom.xml"]),
         "e": (["app"], ["batch/pom.xml"]), "f": (["svc-a", "svc-b"], []), "g": (["svc-a"], ["svc-b/pom.xml"]),
         "c": ([], [])}
EN_LINE = "- Left out as the migration leaves them out (no pom.xml at the project top): "


@pytest.fixture()
def ivas_env(monkeypatch):
    for k, v in IVAS_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("LLM_API_KEY", raising=False)


def _t_version(texts):
    for text in texts:
        m = re.search(r"<dependencyManagement>.*?<artifactId>t</artifactId>\s*<version>([^<]+)</version>", text, re.S)
        if m:
            return m.group(1)
    return "1.0"


class Runner:
    """Answers `dependency:tree` from the poms on disk (lib's literal version; t pinned by a dependencyManagement
    entry in the module's pom or the nearest in-tree parent folder's pom, else 1.0); `package` succeeds unless the
    working folder's pom inherits base-parent and `parent_missing` is set (the repository lacks the company parent)."""

    def __init__(self, parent_missing=False):
        self.calls: list[Path] = []
        self.parent_missing = parent_missing

    def _module_tree(self, d: Path) -> str:
        text = (d / "pom.xml").read_text(encoding="utf-8")
        a = re.search(r"</parent>\s*<groupId>[^<]+</groupId>\s*<artifactId>([^<]+)", text) or \
            re.search(r"<groupId>[^<]+</groupId>\s*<artifactId>([^<]+)", text)
        pk = re.search(r"<packaging>([^<]+)", text).group(1)
        lines = [f"com.example:{a.group(1)}:{pk}:1.0.0"]
        lm = re.search(r"<artifactId>lib</artifactId>\s*<version>([^<]+)</version>", text)
        if lm:
            texts = [text] + [(p / "pom.xml").read_text(encoding="utf-8") for p in d.parents
                              if (p / "pom.xml").is_file()][:1]
            lines += [f"+- example:lib:jar:{lm.group(1)}:compile", f"|  \\- example:t:jar:{_t_version(texts)}:compile"]
        out = "\n".join(lines) + "\n"
        for m in re.findall(r"<module>([^<]+)</module>", text):
            out += self._module_tree(d / m)
        return out

    def __call__(self, cmd, *, cwd, env, log_path, timeout_s):
        cwd = Path(cwd)
        self.calls.append(cwd)
        outf = next((a.split("=", 1)[1] for a in cmd if a.startswith("-DoutputFile=")), None)
        text = (cwd / "pom.xml").read_text(encoding="utf-8") if (cwd / "pom.xml").is_file() else ""
        if self.parent_missing and "base-parent" in text:
            return ProcessResult(exit_code=1, duration_s=0.1, text=(
                "[ERROR] Non-resolvable parent POM for com.example:batch:1.0.0: Could not find artifact "
                "com.example.inhouse:base-parent:pom:4.0.0 in nexus (https://nexus.invalid/group/)\n[INFO] BUILD FAILURE\n"))
        if outf is not None:
            Path(outf).write_text(self._module_tree(cwd), encoding="utf-8")
            return ProcessResult(exit_code=0, text="", duration_s=0.1)
        return ProcessResult(exit_code=0, text="[INFO] BUILD SUCCESS\n", duration_s=0.1)


class ReadyMaven(ServerMaven):
    def readiness(self):
        return []

    def allowed_hosts(self):
        return ["nexus.invalid"]


def maven_cfg(tmp_path):
    settings = tmp_path / "settings.xml"
    settings.write_text("<settings><mirrors><mirror><id>nexus</id><url>https://nexus.invalid/group/</url>"
                        "<mirrorOf>*</mirrorOf></mirror></mirrors></settings>", encoding="utf-8")
    jdk = tmp_path / "jdk"
    jdk.mkdir(exist_ok=True)
    (jdk / "release").write_text('JAVA_VERSION="21.0.2"\n', encoding="utf-8")
    return types.SimpleNamespace(build=BuildConfig(mvn="/opt/maven/bin/mvn", settings_file=str(settings),
                                                   java_home=str(jdk), local_repo=str(tmp_path / "m2")),
                                 remediation=RemediationConfig())


def components(tmp_path, runner, final=None, extra=(), only=None):
    maven = ReadyMaven(maven_cfg(tmp_path), runner, maven_probe=lambda c: (True, "Java version: 21.0.2"))
    first = list(only) if only is not None else [finding("example:lib", "1.0", "CVE-2026-0001"),
                                                 finding("example:t", "1.0", "CVE-2026-0002"), *extra]
    scan = FakeScanner({"baseline": [scan_result(*first)],
                        **({"final-r1": [final], "final-r2": [final], "final-r3": [final]} if final else {})})
    return make_components(ivas=FakeIvas(), scan=scan, maven=maven, intake=FakeIntakeFns(),
                           versions=FakeVersions({"example:lib": ["1.0", "1.1"], "example:t": ["1.0", "1.1"]}),
                           inventory=build_inventory, plan=plan_round, apply=apply_mod)


def run(cfg, tmp_path, files, *, language="ko", parent_missing=False, name="app.zip", final=None, extra=(),
        only=None):
    runner = Runner(parent_missing)
    c = rem_cfg(cfg)
    c.report.language = language
    ws = Workspace.from_input(upload(tmp_path, files, name=name), tmp_path / "out", run_id="t-rem")
    orch = orch_for(c, ws, components(tmp_path, runner, final, extra, only), build=FakeBuildRunner(ws))
    report = orch.run(flow="remediation")
    return ws, report, chain.load_state(ws.run_dir), runner


def targets_event(ws):
    return [e for e in journal_events(ws) if e["event"] == "remediation_build_targets"]


# ------------------------------------------------------------------------------------------------ the targets
@pytest.mark.parametrize("tree", sorted(SCOPE))
def test_the_targets_are_the_migrations_answer(cfg, tmp_path, tree):
    ws = Workspace.from_input(upload(tmp_path, TREES[tree]), tmp_path / "out", run_id="t-scope")
    orch = orch_for(rem_cfg(cfg), ws, make_components())
    assert orch._remediation_scope() == SCOPE[tree]
    assert orch._remediation_targets() == SCOPE[tree][0]


def test_an_error_while_asking_keeps_todays_rule(cfg, tmp_path, monkeypatch):
    from sbmig.analyze import aggregator

    def boom(ws):
        raise RuntimeError("no plan")
    monkeypatch.setattr(aggregator, "plan_aggregator", boom)
    ws = Workspace.from_input(upload(tmp_path, TREES["a"]), tmp_path / "out", run_id="t-err")
    orch = orch_for(rem_cfg(cfg), ws, make_components())
    assert orch._remediation_scope() == (["DEV", "APP/BATCH"], [])        # every pom no <modules> lists


# ------------------------------------------------------------------------------------------------ whole runs
@pytest.mark.parametrize("tree", ["a", "b"])
def test_a_rootless_tree_is_remediated_without_its_pom_only_folder(cfg, tmp_path, ivas_env, tree):
    ws, report, st, runner = run(cfg, tmp_path, TREES[tree])
    assert st.status == "SUCCEEDED", (st.status, st.reason, st.message, [(x.ga, x.detail) for x in st.residuals])
    assert st.build_targets == ["DEV"] and st.left_out == ["APP/BATCH/pom.xml"]
    assert targets_event(ws) == [{**targets_event(ws)[0], "targets": ["DEV"], "left_out": ["APP/BATCH/pom.xml"]}]
    assert runner.calls and all("BATCH" not in c.parts for c in runner.calls)       # never passed to Maven
    dev = (ws.run_dir / "remediation" / "accepted" / "DEV" / "pom.xml").read_text(encoding="utf-8")
    assert "<artifactId>t</artifactId>" in dev and "<dependencyManagement>" in dev
    batch = ws.run_dir / "remediation" / "accepted" / "APP" / "BATCH" / "pom.xml"
    assert batch.read_text(encoding="utf-8") == BATCH                                # never touched
    md = (ws.run_dir / "remediation" / "report.md").read_text(encoding="utf-8")
    assert md.count("APP/BATCH/pom.xml") == 1
    line = left_out_line(st)
    assert f"- {line}" in md.split("## 변경하지 않은 것", 1)[1]
    assert line.endswith("파일은 그대로 두었습니다: `APP/BATCH/pom.xml`")
    assert "루트 pom.xml을 읽을 수 없어" not in md


def test_the_english_run_report_names_the_left_out_pom_once(cfg, tmp_path, ivas_env):
    ws, report, st, _ = run(cfg, tmp_path, TREES["a"], language="en")
    text = (ws.run_dir / "report.md").read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines() if "APP/BATCH/pom.xml" in ln]
    assert lines == [EN_LINE + "`APP/BATCH/pom.xml` (not built, their dependencies not resolved, the files left as "
                               "they are)"]
    assert report.remediation["left_out"] == ["APP/BATCH/pom.xml"]


def test_a_pom_only_folder_whose_parent_the_repository_lacks_no_longer_fails_the_baseline(cfg, tmp_path, ivas_env):
    ws, _report, st, runner = run(cfg, tmp_path, TREES["a"], parent_missing=True)
    assert st.reason != "baseline_build_failed" and st.status == "SUCCEEDED", (st.status, st.reason, st.message)
    assert all("BATCH" not in c.parts for c in runner.calls)


def test_a_wrapped_zip_gives_the_left_out_pom_the_same_prefix(cfg, tmp_path, ivas_env):
    ws, _report, st, _ = run(cfg, tmp_path, {f"proj/{k}": v for k, v in TREES["a"].items()})
    assert st.build_targets == ["proj/DEV"] and st.left_out == ["proj/APP/BATCH/pom.xml"]


@pytest.mark.parametrize("language", ["en", "ko"])
def test_a_tree_with_a_top_pom_says_nothing_new(cfg, tmp_path, ivas_env, language):
    ws, report, st, _ = run(cfg, tmp_path, TREES["c"], language=language)
    assert st.build_targets == [] and st.left_out == []
    assert targets_event(ws) == []
    assert "left_out" not in st.to_dict() and "left_out" not in report.remediation
    for f in (ws.run_dir / "report.md", ws.run_dir / "remediation" / "report.md"):
        text = f.read_text(encoding="utf-8")
        assert "Left out as the migration" not in text and "이관할 때와 같은 규칙" not in text


def test_separate_services_keep_their_targets_and_name_nothing(cfg, tmp_path, ivas_env):
    ws, _report, st, _ = run(cfg, tmp_path, TREES["f"])
    assert st.build_targets == ["svc-a", "svc-b"] and st.left_out == []
    assert targets_event(ws) == [{**targets_event(ws)[0], "targets": ["svc-a", "svc-b"]}]
    assert "left_out" not in targets_event(ws)[0]


# ------------------------------------------------------------------------------------------------ state and resume
def test_the_left_out_poms_survive_a_resume_and_an_older_state_has_none():
    st = RemediationState(id="r", name="n", left_out=["APP/BATCH/pom.xml"])
    again = RemediationState.from_dict(st.to_dict())
    assert again.left_out == ["APP/BATCH/pom.xml"] and left_out_line(again) == left_out_line(st)
    old = st.to_dict()
    old.pop("left_out")
    assert RemediationState.from_dict(old).left_out == [] and left_out_line(RemediationState.from_dict(old)) == ""
    assert "left_out" not in RemediationState(id="r", name="n").to_dict()


# ------------------------------------------------------------------------------------------------ after a migration
def test_after_a_reduced_migration_whose_generated_root_was_removed(tmp_path, ivas_env):
    run_dir = tmp_path / "run"
    root = run_dir / "project"
    for k, v in TREES["a"].items():
        f = root / k
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(v, encoding="utf-8")
    runner = Runner()
    events: list[dict] = []
    st = chain.run_after_migration(run_dir, root, make_cfg(after_migration=True), run_id="run-1", journal=events.append,
                                   stop=lambda: False, components=components(tmp_path, runner), build_targets=["DEV"])
    assert st.status == "SUCCEEDED", (st.status, st.reason, st.message, [(x.ga, x.detail) for x in st.residuals])
    assert st.build_targets == ["DEV"] and st.left_out == []
    assert all("BATCH" not in c.parts for c in runner.calls)


# ------------------------------------------------------------------------------------------------ fix list 1, F4
BATCH_LIB = finding("example:lib", "1.0", "CVE-2026-0001")


@pytest.mark.parametrize("language", ["en", "ko"])
def test_a_left_out_pom_that_declares_a_reported_library_is_named_in_its_block(cfg, tmp_path, ivas_env, language):
    # tree (e): the unlinked batch/ is left out but declares example:lib 1.0, which the rescan still reports
    ws, report, st, _ = run(cfg, tmp_path, TREES["e"], language=language, final=scan_result(BATCH_LIB))
    assert st.left_out == ["batch/pom.xml"]
    md = (ws.run_dir / "remediation" / "report.md").read_text(encoding="utf-8")
    sentence = ("- 참고: 빌드 대상에서 빠진 `batch/pom.xml` 파일에도 이 라이브러리가 선언되어 있습니다(버전 1.0). 이 실행은 그 "
                "파일을 바꾸지 않았습니다. 그 파일을 쓰고 있다면 버전을 직접 올려 주세요.")
    assert md.count(sentence) == 1, md
    lib_block = md.split("**`lib` 1.0", 1)[1].split("\n- **", 1)[0]
    assert sentence in lib_block
    assert report.remediation["left_out_declares"] == [{"pom": "batch/pom.xml", "ga": "example:lib", "version": "1.0"}]
    if language == "en":
        text = (ws.run_dir / "report.md").read_text(encoding="utf-8")
        assert ("- Reported libraries a left-out pom also declares (this run did not change those files; raise the "
                "version there if the file is used): `batch/pom.xml` example:lib 1.0") in text


def test_what_a_left_out_pom_declares_is_read_safely(tmp_path):
    from sbmig.remediations.models import RunPaths
    from sbmig.remediations.report import left_out_declarations
    paths = RunPaths(tmp_path / "run")
    acc = paths.accepted
    (acc / "a").mkdir(parents=True)
    (acc / "a" / "pom.xml").write_text(
        "<project xmlns=\"http://maven.apache.org/POM/4.0.0\"><modelVersion>4.0.0</modelVersion>"
        "<groupId>x</groupId><artifactId>a</artifactId><version>1</version>"
        "<dependencyManagement><dependencies><dependency><groupId>example</groupId><artifactId>lib</artifactId>"
        "<version>${lib.version}</version></dependency></dependencies></dependencyManagement>"
        "<build><plugins><plugin><artifactId>p</artifactId><dependencies><dependency><groupId>example</groupId>"
        "<artifactId>t</artifactId><version>9</version></dependency></dependencies></plugin></plugins></build>"
        "</project>", encoding="utf-8")
    (acc / "b").mkdir()
    (acc / "b" / "pom.xml").write_text("<project><groupId>example</groupId>", encoding="utf-8")    # not readable
    st = RemediationState(id="r", name="n", left_out=["a/pom.xml", "b/pom.xml", "c/pom.xml"])        # c is missing
    assert left_out_declarations(st, paths) == {"example:lib": [("a/pom.xml", "")]}                # no plugin deps
    assert left_out_declarations(RemediationState(id="r", name="n"), paths) == {}


# ------------------------------------------------------------------------------------------------ fix list 2, G4
def _facts(decl):
    return types.SimpleNamespace(left_decl=decl)


def test_a_literal_version_wins_within_one_pom(tmp_path):
    from sbmig.remediations.models import RunPaths
    from sbmig.remediations.report import left_out_declarations
    paths = RunPaths(tmp_path / "run")
    (paths.accepted / "b").mkdir(parents=True)
    (paths.accepted / "b" / "pom.xml").write_text(
        "<project><modelVersion>4.0.0</modelVersion><groupId>x</groupId><artifactId>b</artifactId><version>1</version>"
        "<dependencies><dependency><groupId>example</groupId><artifactId>lib</artifactId></dependency></dependencies>"
        "<dependencyManagement><dependencies><dependency><groupId>example</groupId><artifactId>lib</artifactId>"
        "<version>1.0</version></dependency></dependencies></dependencyManagement></project>", encoding="utf-8")
    st = RemediationState(id="r", name="n", left_out=["b/pom.xml"])
    assert left_out_declarations(st, paths) == {"example:lib": [("b/pom.xml", "1.0")]}


def test_a_left_out_pom_already_at_the_needed_version_gets_no_sentence():
    from sbmig.remediations.report import _left_decl_lines
    fx = _facts({"example:lib": [("a/pom.xml", "1.1"), ("b/pom.xml", "1.0"), ("c/pom.xml", "")]})
    lines = _left_decl_lines(fx, "example:lib", "1.1")
    assert len(lines) == 1 and "`b/pom.xml`(버전 1.0), `c/pom.xml` 파일에도" in lines[0] and "a/pom.xml" not in lines[0]
    assert _left_decl_lines(_facts({"example:lib": [("a/pom.xml", "1.10")]}), "example:lib", "1.9") == []   # not text
    assert len(_left_decl_lines(fx, "example:lib", "")) == 1 and "a/pom.xml" in _left_decl_lines(fx, "example:lib")[0]


ONLY = ("    <dependency>\n      <groupId>example</groupId>\n      <artifactId>only</artifactId>\n"
        "      <version>1.7.30</version>\n    </dependency>\n")


@pytest.mark.parametrize("declared", ["1.7.30", "1.7.25"])
def test_the_ivas_location_step_yields_to_a_left_out_pom_that_declares_the_reported_version(cfg, tmp_path, ivas_env,
                                                                                           declared):
    files = dict(TREES["e"])
    files["batch/pom.xml"] = SVC.replace("{a}", "batch").replace("  </dependencies>",
                                                                 ONLY.replace("1.7.30", declared) + "  </dependencies>")
    only = finding("example:only", "1.7.30", "CVE-2026-0009")
    ws, _report, st, _ = run(cfg, tmp_path, files, final=scan_result(only), extra=(only,))
    md = (ws.run_dir / "remediation" / "report.md").read_text(encoding="utf-8")
    block = md.split("### `example:only` 1.7.30", 1)[1].split("\n### ", 1)[0].split("\n## ", 1)[0]
    assert "빌드 대상에서 빠진 `batch/pom.xml` 파일에도 이 라이브러리가 선언되어 있습니다" in block
    if declared == "1.7.30":
        # H3, kind absent: the two lines say what to do with the file
        assert ("- 필요한 조치: 빌드 대상에서 빠진 pom 파일이 이 라이브러리를 1.7.30 버전으로 선언하고 있습니다. 그 파일을 "
                "쓰는지 확인해야 합니다. Maven 빌드는 이 라이브러리를 사용하지 않습니다.") in block
        assert "- 해야 할 일: 아래 참고에 적힌 파일을 쓰고 있는지 확인해 주세요." in block
        assert "IVAS 담당자" not in block
    else:
        # a declared version that differs from the reported one: word for word as before fix list 2
        assert "- 필요한 조치: IVAS 담당자에게 이 라이브러리를 어느 파일에서 찾았는지 확인해야 합니다." in block
        assert "- 해야 할 일: IVAS 담당자에게 1.7.30 버전이 검출된 위치를 확인해 주세요." in block


T09 = ("    <dependency>\n      <groupId>example</groupId>\n      <artifactId>t</artifactId>\n"
       "      <version>0.9</version>\n    </dependency>\n")


@pytest.mark.parametrize("declared", ["0.9", "0.8"])
def test_the_version_kind_block_of_a_library_a_left_out_pom_declares(cfg, tmp_path, ivas_env, declared):
    # IVAS reports example:t 0.9 (from the left-out batch/pom.xml); Maven resolves t 1.0 in core
    files = dict(TREES["e"])
    files["batch/pom.xml"] = SVC.replace("{a}", "batch").replace("  </dependencies>",
                                                                 T09.replace("0.9", declared) + "  </dependencies>")
    t09 = finding("example:t", "0.9", "CVE-2026-0009")
    ws, _report, st, _ = run(cfg, tmp_path, files, final=scan_result(t09), only=[t09])
    md = (ws.run_dir / "remediation" / "report.md").read_text(encoding="utf-8")
    block = md.split("### `example:t` 0.9", 1)[1].split("\n### ", 1)[0].split("\n## ", 1)[0]
    if declared == "0.9":
        assert ("- 필요한 조치: 빌드 대상에서 빠진 pom 파일이 이 라이브러리를 0.9 버전으로 선언하고 있습니다. 그 파일을 "
                "쓰는지 확인해야 합니다. Maven 빌드가 사용하는 버전: 1.0.") in block
        assert ("- 해야 할 일: 아래 참고에 적힌 파일을 쓰고 있는지 확인해 주세요. 지금 사용하는 버전(1.0)에도 같은 취약점이 "
                "있는지는 IVAS 담당자에게 확인해 주세요.") in block
    else:
        assert "- 필요한 조치: IVAS 담당자에게 이 라이브러리를 어느 파일에서 0.9 버전으로 찾았는지 확인해야 합니다." in block
        assert ("- 해야 할 일: IVAS 담당자에게 0.9 버전이 검출된 위치를 확인해 주세요. 지금 사용하는 버전(1.0)에도 같은 "
                "취약점이 있는지 함께 확인해 주세요.") in block
