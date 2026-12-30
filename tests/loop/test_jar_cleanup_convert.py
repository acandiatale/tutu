"""v2.1z-gf: a conversion run does not deliver the jar files it copied and no pom of the result names.

The REAL conversion through the real orchestrator (the tree of test_intake_convert_real plus jars of every kind). The
wiring of the jars the build needs is written by the fake recipe run; a fake Maven packages the boot module's WAR and
prints the dependency tree. In-place runs are `test_jar_cleanup_step.py`; here one test shows a jar of the same kind
stays there."""
from __future__ import annotations

import json
import re
import zipfile
from types import SimpleNamespace

import pytest

from sbmig.analyze import analyze_project
from sbmig.build import deptree
from sbmig.core.models import Phase
from sbmig.core.workspace import Workspace
from sbmig.loop import jar_cleanup_step as step
from sbmig.plan import build_plan
from sbmig.report.guide_ko import render_guide_ko
from sbmig.report.markdown import render_markdown
from tests.restructure.test_jar_cleanup import dep, jar_bytes, write

from .fakes import FakeBuildRunner, FakeRewriteRunner, bad_build, compile_error, journal_events, ok_build
from .test_intake_convert_real import TREE, _cfg
from .test_jar_cleanup_step import setup as in_place
from .test_jar_cleanup_step import snapshot
from .test_orchestrator import make_orch

BOOT = "shopApp-boot"
LIB = f"{BOOT}/lib/"
WAR = f"{BOOT}/target/shopApp.war"
USED, PLAIN, UNUSED, MANAGED = (f"org.example.pub:{a}" for a in ("pub-text", "pub-csv", "pub-idle", "pub-managed"))
UPLOAD = {"pub-text-1.0.jar": "WebContent/WEB-INF/lib/", "pub-csv-1.0.jar": "lib/", "pub-idle-1.0.jar": "lib/",
          "pub-managed-1.0.jar": "WebContent/WEB-INF/lib/", "example-seal.jar": "WebContent/WEB-INF/lib/"}
GONE = ["pub-csv-1.0.jar", "pub-idle-1.0.jar", "pub-managed-1.0.jar"]
SYSTEM = ("<dependency><groupId>com.example.app</groupId><artifactId>example-seal</artifactId><version>1</version>"
          "<scope>system</scope><systemPath>${project.basedir}/lib/example-seal.jar</systemPath></dependency>")


class Maven:
    """Packages the boot WAR: the resolved libraries, and with `packs` the files of `<boot>/lib` too."""

    def __init__(self, repo, fail=(), packs=False):
        self.repo, self.fail, self.packs, self.trees = repo, set(fail), packs, {}

    def deps(self, ws):
        text = (ws.root / BOOT / "pom.xml").read_text(encoding="utf-8")
        return re.findall(r"<groupId>(org\.example\.pub)</groupId>\s*<artifactId>([^<]+)</artifactId>\s*<version>([^<]+)<", text)

    def __call__(self, ws, call):
        label = call["label"]
        self.trees[label] = snapshot(ws)
        if label in self.fail:
            return bad_build(compile_error("pom.xml", msg="broken"))
        entries = {f"WEB-INF/lib/{a}-{v}.jar": (self.repo / f"org/example/pub/{a}/{v}/{a}-{v}.jar").read_bytes()
                   for _g, a, v in self.deps(ws)}
        if self.packs:
            entries |= {f"WEB-INF/files/{p.name}": p.read_bytes() for p in (ws.root / LIB).glob("pub-idle*.jar")}
        (ws.root / WAR).parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(ws.root / WAR, "w") as z:
            for k, data in sorted(entries.items()):
                z.writestr(k, data)
        return ok_build(call.get("goal") or "compile")

    def tree_status(self, ws, cfg, module=None, includes=(), *, standalone=False):
        lines = [f"com.example.shop:{BOOT}:war:1", *(f"+- {g}:{a}:jar:{v}:compile" for g, a, v in self.deps(ws))]
        return deptree.parse_tree("\n".join(lines)), None


def convert_run(cfg, tmp_path, monkeypatch, *, fail=(), packs=False, real=True, wire=True, stop_after=None, before=None,
                scan=True, **layout):
    repo = tmp_path / "repo"
    for ga in (USED, PLAIN):
        a = ga.split(":")[1]
        write(repo / f"org/example/pub/{a}/2.0/{a}-2.0.jar", jar_bytes(ga, "2.0"))
        write(repo / f"org/example/pub/{a}/2.0/_remote.repositories", f"{a}-2.0.jar>central=\n")
    src = tmp_path / "src/shop-app"
    for rel, text in TREE.items():
        write(src / rel, text)
    for name, folder in UPLOAD.items():
        ga = f"org.example.pub:{name.removesuffix('-1.0.jar')}"
        write(src / folder / name, jar_bytes(ga, props=name != "example-seal.jar"))
    c = _cfg(cfg)
    c.build.local_repo = str(repo)
    c.layout.final_version_tidy = "off"
    c.intake.bundled_jars = scan
    for k, v in layout.items():
        setattr(c.layout, k, v)
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-conv-jars")
    maven = Maven(repo, fail, packs)
    monkeypatch.setattr(deptree, "dependency_tree_status", maven.tree_status)

    def wiring(w, _recipes):
        p = w.root / BOOT / "pom.xml"
        text = p.read_text(encoding="utf-8")
        head, sep, tail = text.rpartition("</dependencies>")
        p.write_text(head + dep(USED) + dep(PLAIN) + SYSTEM + sep + tail, encoding="utf-8")
        return [f"{BOOT}/pom.xml"]
    orch = make_orch(c, ws, analyzer=analyze_project, planner=build_plan, build=FakeBuildRunner(ws, fn=maven),
                     rewrite=FakeRewriteRunner(ws, effect=wiring if wire else None))
    inner = step.run

    def as_real(o, report, stop):
        if before:
            before(o, report)
        o._real_maven = real
        try:
            inner(o, report, stop)
        finally:
            o._real_maven = False
    monkeypatch.setattr(step, "run", as_real)
    report = orch.run(stop_after=stop_after)
    assert "framework-converted" in report.flags, report.manual_followups
    return SimpleNamespace(orch=orch, ws=ws, maven=maven, report=report, rec=report.removed_jars)


def left(s) -> list[str]:
    folder = s.ws.root / LIB
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def labels(s) -> list[str]:
    return [x for x in s.maven.trees if x.startswith("jars")]


def why(s) -> dict[str, str]:
    return {k["path"].removeprefix(LIB): k["why"] for k in s.rec["kept"]}


def removed(s) -> dict[str, str]:
    return {r["path"].removeprefix(LIB): r.get("why", "") for r in s.rec["removed"]}


# ------------------------------------------------------------------------------------------------ W1, W2, W3
def test_only_the_jar_a_pom_names_is_delivered(cfg, tmp_path, monkeypatch):
    s = convert_run(cfg, tmp_path, monkeypatch)
    assert left(s) == ["example-seal.jar"] and why(s) == {"example-seal.jar": "system"}
    assert s.rec["state"] == "done"
    assert removed(s) == {"pub-text-1.0.jar": "", **dict.fromkeys(GONE, "copied-not-used")}
    idle = next(r for r in s.rec["removed"] if "idle" in r["path"])
    assert idle["upload_path"] == "lib/pub-idle-1.0.jar" and idle["version"] == "" and idle["artifacts"] == []
    assert json.loads((s.ws.run_dir / "logs/removed-jars.json").read_text()) == s.rec
    # the last build is one of the delivered tree, and the run's final build
    assert labels(s) == ["jars1"] and list(s.maven.trees)[-1] == "jars1"
    assert s.maven.trees["jars1"] == snapshot(s.ws) and not s.ws.is_dirty()
    assert s.report.success and s.orch._verify_results == [s.report.final_build]
    assert s.report.conversion.carried_jars == [LIB + "example-seal.jar"]
    en, ko = render_markdown(s.report, "en"), render_guide_ko(s.report)
    assert en.count(f"3 jar file(s) the conversion had copied into `{BOOT}/lib` removed") == 1
    assert "### 결과에서 쓰지 않아 지운 jar 파일" in ko and "- `lib/pub-idle-1.0.jar`" in ko
    assert "bundled jar `pub-idle-1.0.jar`" not in en


def test_an_empty_folder_is_not_left(cfg, tmp_path, monkeypatch):
    s = convert_run(cfg, tmp_path, monkeypatch, wire=False)
    assert len(removed(s)) == 5 and set(removed(s).values()) == {"copied-not-used"}
    assert not (s.ws.root / LIB).exists() and step.FLAG_REMOVED not in s.report.flags
    assert step.COPIED_COMMIT in s.ws._git("log", "--format=%s").stdout


def test_a_file_the_artifact_packages_goes_back_and_the_others_do_not(cfg, tmp_path, monkeypatch):
    s = convert_run(cfg, tmp_path, monkeypatch, packs=True)
    assert left(s) == ["example-seal.jar", "pub-idle-1.0.jar"] and why(s)["pub-idle-1.0.jar"] == "not-confirmed"
    assert labels(s) == ["jars1", "jars2"] and s.maven.trees["jars2"] == snapshot(s.ws) and s.report.success


def test_a_build_that_fails_without_the_files_puts_everything_back(cfg, tmp_path, monkeypatch):
    s = convert_run(cfg, tmp_path, monkeypatch, fail=["jars1"])
    assert s.rec["state"] == "unconfirmed" and s.rec["removed"] == [] and left(s) == sorted(UPLOAD)
    assert labels(s) == ["jars1", "jars-base"] and s.maven.trees["jars-base"] == snapshot(s.ws)
    assert s.report.success and "the conversion had copied into" not in render_markdown(s.report, "en")


# ------------------------------------------------------------------------------------------------ W6: gates
def test_it_runs_when_the_libraries_of_the_build_cannot_be_read(cfg, tmp_path, monkeypatch):
    s = convert_run(cfg, tmp_path, monkeypatch, real=False)
    assert left(s) == ["example-seal.jar"] and s.rec["state"] == "done" and labels(s) == ["jars1"]
    assert set(removed(s).values()) == {"copied-not-used"} and len(removed(s)) == 4


def test_it_runs_when_the_analysis_listed_no_jar(cfg, tmp_path, monkeypatch):
    s = convert_run(cfg, tmp_path, monkeypatch, scan=False)
    assert not s.report.profile.bundled_jars
    assert left(s) == ["example-seal.jar"] and set(removed(s).values()) == {"copied-not-used"}


def test_it_runs_in_a_run_the_ordinary_part_leaves_out(cfg, tmp_path, monkeypatch):
    s = convert_run(cfg, tmp_path, monkeypatch, before=lambda o, r: monkeypatch.setattr(step, "not_for", lambda *a: True))
    assert left(s) == ["example-seal.jar"] and set(removed(s).values()) == {"copied-not-used"}


# ------------------------------------------------------------------------------------------------ W4, W5
@pytest.mark.parametrize("case", ["off", "stop-after", "build-failed", "aborted"])
def test_nothing_is_removed(cfg, tmp_path, monkeypatch, case):
    def before(o, _report):
        if case == "aborted":
            o.abort_reason = "stopped"
        if case == "build-failed":
            o._verify_results = [bad_build(compile_error("pom.xml", msg="broken"))]
    s = convert_run(cfg, tmp_path, monkeypatch, before=before, remove_bundled_jars=case != "off",
                    stop_after=Phase.VERIFY if case == "stop-after" else None)
    assert s.rec is None and left(s) == sorted(UPLOAD) and labels(s) == []
    assert [e for e in journal_events(s.ws) if e.get("event") == "bundled_jars_cleanup"] == []


def test_a_file_changed_after_the_copy_or_not_in_the_record_stays(cfg, tmp_path, monkeypatch):
    def before(o, _report):
        write(o.ws.root / LIB / "pub-idle-1.0.jar", jar_bytes(UNUSED, body="patched"))
        write(o.ws.root / LIB / "added.jar", jar_bytes(props=False))
        o.ws.commit("a later step")
    s = convert_run(cfg, tmp_path, monkeypatch, before=before)
    assert left(s) == ["added.jar", "example-seal.jar", "pub-idle-1.0.jar"]


@pytest.mark.parametrize("text", [None, "not json", '{"jars": []}', '{"jars": {"files": []}}'])
def test_without_a_readable_record_only_the_ordinary_rules_apply(cfg, tmp_path, monkeypatch, text):
    def before(o, _report):
        p = o.ws.run_dir / "convert/carry.json"
        p.unlink()
        if text is not None:
            p.write_text(text)
    s = convert_run(cfg, tmp_path, monkeypatch, before=before)
    assert removed(s) == {"pub-text-1.0.jar": ""} and left(s) == sorted(set(UPLOAD) - {"pub-text-1.0.jar"})


def test_an_in_place_run_never_reads_a_carry_record(cfg, tmp_path, monkeypatch):
    s = in_place(cfg, tmp_path, monkeypatch, left_out=["pub-csv"])
    kept = "src/main/webapp/WEB-INF/lib/pub-csv-1.0.jar"
    write(s.ws.run_dir / "convert/carry.json", json.dumps({"jars": {"files": {kept: kept}}}))
    report = s.orch.run()
    assert report.conversion is None and step.copied_files(s.orch, report, None) == {}
    assert [k["path"] for k in report.removed_jars["kept"]] == [kept] and (s.ws.root / kept).is_file()
    assert not any("why" in r for r in report.removed_jars["removed"])
