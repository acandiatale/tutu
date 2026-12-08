"""Mode `convert` asks Maven once when the pom text does not refuse (docs/INTERFACES.md "v2.1z-dn"): the as-is
effective pom is captured into its own file and the intake then judges the analysis's own items (Maven's versions,
evidence inherited from a parent outside the tree, the jars of the tree). The text alone may refuse; a capture that
cannot be made leaves the text answer; the ordinary intake capture after a conversion stays the generated tree's."""
from __future__ import annotations

import json
from pathlib import Path

from sbmig.analyze import analyze_project

from .fakes import FakeBuildRunner, journal_events, ok_build
from .test_framework_floor_runs import (  # noqa: F401 - the module's fixture (pipeline) is used here
    FW,
    PROFILE,
    PROP,
    SVC,
    _unknown,
    _cfg,
    _events,
    _files,
    _prop_files,
    _with_jar,
    _ws,
    pipeline,
)
from .test_orchestrator import make_orch

FLOOR_FILE = "depmgmt-floor.json"


class Capture:
    """An injected effective-pom capture: the floor file gets `floor`, any other name an empty capture."""

    def __init__(self, floor: dict | None, raises: bool = False):
        self.floor = floor
        self.raises = raises
        self.calls: list[tuple[str, str]] = []

    def __call__(self, ws, cfg, name: str = "depmgmt.json"):
        self.calls.append((name, ws._git("log", "--format=%s").stdout.splitlines()[0]))
        if self.raises:
            raise RuntimeError("mvn exploded")
        data = self.floor if name == FLOOR_FILE else {}
        if data is None:
            return None
        p = ws.run_dir / "logs" / f"effective-{name}"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")
        return p


def _single(version: str | None) -> dict:
    return {"modules": ["com.example:shop"], "direct": {FW: version} if version else {"org.x:other": "1"},
            "managed": {}}


def _run(cfg, ws, capture, **kw):
    orch = make_orch(cfg, ws, analyzer=analyze_project, effective_capture=capture,
                     build=FakeBuildRunner(ws, fn=lambda w, c: ok_build()))
    return orch, orch.run(framework_mode="convert", **kw)


def test_a_profile_doubt_then_maven_says_below_refuses_before_the_conversion(cfg, tmp_path, pipeline):
    fake = pipeline()
    cap = Capture(_single("1.0.0"))
    ws = _ws(tmp_path, _prop_files(PROP + PROFILE, **SVC), "cap-below")
    orch, report = _run(_cfg(cfg), ws, cap)
    assert {"aborted", "framework-version-unsupported"} <= set(report.flags) and fake.calls == []
    assert [n for n, _ in cap.calls] == [FLOOR_FILE]
    ev = _events(ws, "framework_floor")
    assert [(e["checked"], e["result"], e.get("capture")) for e in ev] == [("intake", "below", True)]
    assert [e["ok"] for e in _events(ws, "effective_depmgmt_floor")] == [True]
    assert not (ws.run_dir / "convert" / "asis").exists() and not _events(ws, "framework_converted")
    # the pom reads ${fw.version}: the version is Maven's, and the sentence says so
    assert "(direct: pom.xml, resolved by Maven)" in orch.abort_reason


def test_maven_says_ok_converts_and_the_generated_trees_capture_is_its_own(cfg, tmp_path, pipeline):
    fake = pipeline()
    cap = Capture(_single("2.0.0"))
    ws = _ws(tmp_path, _prop_files(PROP + PROFILE, **SVC), "cap-ok")
    _, report = _run(_cfg(cfg), ws, cap)
    assert fake.calls and "framework-converted" in report.flags and "aborted" not in report.flags
    ev = _events(ws, "framework_floor")
    assert [(e["checked"], e["result"], e.get("capture")) for e in ev] == [("intake", "ok", True)]
    assert not _unknown(report)
    # the floor capture ran on the uploaded tree into its own file; the ordinary one ran on the generated tree
    names = [(n, head) for n, head in cap.calls]
    assert names[0] == (FLOOR_FILE, "sbmig: as-is snapshot")
    assert names[1][0] == "depmgmt.json" and names[1][1] != "sbmig: as-is snapshot"
    logs = ws.run_dir / "logs"
    assert json.loads((logs / "effective-depmgmt.json").read_text()) == {}
    assert json.loads((logs / f"effective-{FLOOR_FILE}").read_text())["direct"] == {FW: "2.0.0"}


def test_a_capture_that_fails_leaves_the_text_answer(cfg, tmp_path, pipeline):
    pipeline()
    for name, cap in (("cap-raise", Capture(None, raises=True)), ("cap-none", Capture(None))):
        ws = _ws(tmp_path, _prop_files(PROP + PROFILE, **SVC), name)
        _, report = _run(_cfg(cfg), ws, cap)
        assert "aborted" not in report.flags and len(_unknown(report)) == 1, name
        ev = _events(ws, "framework_floor")
        assert [(e["result"], "capture" in e) for e in ev] == [("unknown", False)], name


def test_a_text_refusal_never_asks_maven(cfg, tmp_path, pipeline):
    pipeline()
    cap = Capture(_single("2.0.0"))
    ws = _ws(tmp_path, _files("1.0.0", **SVC), "text-below")
    _, report = _run(_cfg(cfg), ws, cap)
    assert "framework-version-unsupported" in report.flags and cap.calls == []
    assert not _events(ws, "effective_depmgmt_floor") and "capture" not in _events(ws, "framework_floor")[0]


def test_a_dry_run_never_asks_maven(cfg, tmp_path, pipeline):
    pipeline()
    cap = Capture(_single("1.0.0"))
    ws = _ws(tmp_path, _prop_files(PROP + PROFILE, **SVC), "dry")
    _run(_cfg(cfg), ws, cap, dry_run=True)
    assert all(n != FLOOR_FILE for n, _ in cap.calls) and not _events(ws, "effective_depmgmt_floor")


def test_an_inherited_framework_is_refused_through_the_capture(cfg, tmp_path, pipeline):
    """Nothing declared: the text finds nothing; Maven shows the core 1.0.0 inherited from a parent outside the tree."""
    pipeline()
    files = _files("1.0.0", **SVC)
    files["pom.xml"] = files["pom.xml"].replace("example-fw-core", "other-lib")
    ws = _ws(tmp_path, files, "parent-only")
    cap = Capture({"modules": ["com.example:shop"], "direct": {FW: "1.0.0", "com.example.fw:other-lib": "1.0.0"},
                   "managed": {}, "parent": "com.example.fw:example-fw-parent:1.0.0"})
    _, report = _run(_cfg(cfg), ws, cap)
    assert "framework-version-unsupported" in report.flags
    assert "com.example.fw:example-fw-core 1.0.0 (parent of pom.xml)" in report.manual_followups[0]


def test_a_jar_of_the_tree_is_read_through_the_capture(cfg, tmp_path, pipeline):
    pipeline()
    files = _files("1.0.0", **SVC)
    files["pom.xml"] = files["pom.xml"].replace("example-fw-core", "other-lib")
    ws = _with_jar(tmp_path, files, "jar-only-convert")
    _, report = _run(_cfg(cfg), ws, Capture(_single(None)))
    assert "framework-version-unsupported" in report.flags
    ev = _events(ws, "framework_floor")[0]
    assert ev["capture"] is True and ev["items"][0]["source"] == "bundled"


def test_the_floor_empty_never_asks_maven(cfg, tmp_path, pipeline):
    pipeline()
    cap = Capture(_single("1.0.0"))
    ws = _ws(tmp_path, _prop_files(PROP + PROFILE, **SVC), "empty")
    _run(_cfg(cfg, floor=""), ws, cap)
    assert all(n != FLOOR_FILE for n, _ in cap.calls)
    assert not _events(ws, "framework_floor") and not _events(ws, "effective_depmgmt_floor")
    assert journal_events(ws)
    assert not Path(ws.run_dir / "logs" / f"effective-{FLOOR_FILE}").exists()


def test_a_literal_version_maven_confirms_reads_as_declared(cfg, tmp_path, pipeline):
    """The text cannot refuse (a profile also declares the artifact); Maven gives the literal 1.0.0 the pom shows: the
    place reads as declared, without "resolved by Maven"."""
    pipeline()
    profile = ("<profiles><profile><id>x</id><dependencies><dependency><groupId>com.example.fw</groupId>"
               "<artifactId>example-fw-core</artifactId><version>2.0.0</version></dependency></dependencies>"
               "</profile></profiles>")
    files = _files("1.0.0", **SVC)
    files["pom.xml"] = files["pom.xml"].replace("</project>", profile + "</project>")
    ws = _ws(tmp_path, files, "literal")
    orch, report = _run(_cfg(cfg), ws, Capture(_single("1.0.0")))
    assert "framework-version-unsupported" in report.flags
    assert "(direct: pom.xml); " in orch.abort_reason and "resolved by Maven" not in report.manual_followups[0]
