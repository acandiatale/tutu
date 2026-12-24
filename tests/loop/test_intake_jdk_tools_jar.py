"""v2.1z-fi: the intake removes a system-scope dependency on the JDK's own `tools.jar` before the first Maven call; the
copy that `build.asis_java_home` builds as uploaded gets it back in the portable form, no other build does."""
from __future__ import annotations

from pathlib import Path

from sbmig.analyze import analyze_project, jdk_tools_jar
from sbmig.core.models import Phase
from sbmig.report.result_line import attention_codes

from .fakes import FakeBuildRunner, journal_events
from .test_asis_jdk import JdkPackager, _jdk, _run
from .test_intake_build_extensions import _pom, _ws
from .test_orchestrator import files_build, make_orch
from .test_packaging_check import LAYOUT
from .test_packaging_check import _ws as pack_ws

DEP = ("    <dependency>\n      <groupId>jdk.tools</groupId>\n      <artifactId>jdk.tools</artifactId>\n"
       "      <version>1.7</version>\n      <scope>system</scope>\n"
       "      <systemPath>D:/dev/jdk1.7.0_80/lib/tools.jar</systemPath>\n    </dependency>\n")
DEPS = "  <dependencies>\n" + DEP + "  </dependencies>\n"
TREE = {"pom.xml": _pom("xxx-root", "pom", ("xxx-back",)), "xxx-back/pom.xml": _pom("xxx-back", extra=DEPS)}
FLAG = "jdk-tools-jar-removed"


def test_removed_before_the_first_maven_call_and_told_once(cfg, tmp_path):
    ws = _ws(tmp_path, TREE)
    seen: list[str] = []
    orch = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=files_build))
    orch._capture_effective = lambda report: seen.append(ws.read("xxx-back/pom.xml"))   # the first Maven call of a run
    report = orch.run(stop_after=Phase.INTAKE)
    assert seen == [TREE["xxx-back/pom.xml"].replace(DEP, "")]
    assert FLAG in report.flags and FLAG in attention_codes(flags=list(report.flags), exit_code=0)
    told = [f for f in report.manual_followups if "tools.jar" in f]
    assert len(told) == 1 and "`xxx-back/pom.xml` (jdk.tools:jdk.tools)" in told[0] and "Nexus" not in told[0]
    assert [{k: e[k] for k in ("poms", "removed")} for e in journal_events(ws) if e["event"] == "jdk_tools_jar"] == [
        {"poms": [{"pom": "xxx-back/pom.xml", "key": "jdk.tools:jdk.tools", "form": "fixed",
                   "in": "dependencies"}], "removed": 1}]
    assert "intake: the JDK's own tools.jar is no longer a dependency (1)" in ws._git("log", "--format=%s").stdout


def test_switch_off_and_a_project_without_it_leave_no_trace(cfg, tmp_path):
    off = cfg.model_copy(deep=True)
    off.intake.drop_jdk_tools_jar = False
    plain = {"pom.xml": _pom("xxx-root")}
    for n, (c, files) in enumerate(((off, TREE), (cfg, plain))):
        ws = _ws(tmp_path / str(n), files)
        report = make_orch(c, ws, build=FakeBuildRunner(ws, fn=files_build)).run(stop_after=Phase.INTAKE)
        assert FLAG not in report.flags and not any("tools.jar" in f for f in report.manual_followups)
        assert not [e for e in journal_events(ws) if e["event"] == "jdk_tools_jar"]
        assert all(ws.read(rel) == text for rel, text in files.items())


def test_a_failure_does_not_stop_the_run(cfg, tmp_path, monkeypatch):
    def boom(*_a):
        raise OSError("disk full")
    monkeypatch.setattr(jdk_tools_jar, "strip", boom)
    ws = _ws(tmp_path, TREE)
    report = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=files_build)).run(stop_after=Phase.INTAKE)
    assert FLAG not in report.flags and "aborted" not in report.flags


class PomPackager(JdkPackager):
    """Also keeps what the war's pom of each as-is copy said when Maven was called on it."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.poms: list[str] = []

    def __call__(self, tree: Path, timeout_s: float, defines: list[str], java_home: str | None = None):
        self.poms.append((tree / "DEV/pom.xml").read_text(encoding="utf-8"))
        return super().__call__(tree, timeout_s, defines, java_home)


def _asis(cfg, tmp_path, tools: bool, fail: bool = False) -> PomPackager:
    home = _jdk(tmp_path)
    if tools:
        (home / "lib").mkdir()
        (home / "lib/tools.jar").write_bytes(b"PK")
    cfg = cfg.model_copy(deep=True)
    cfg.build.asis_java_home = str(home)
    files = dict(LAYOUT)
    files["DEV/pom.xml"] = files["DEV/pom.xml"].replace("</project>", DEPS + "</project>")
    assert DEP in files["DEV/pom.xml"]
    ws = pack_ws(tmp_path, files)
    pk = PomPackager(fail_on=(str(home.absolute()),) if fail else ())
    _orch, report = _run(cfg, ws, pk)
    assert FLAG in report.flags and pk.homes[0] == str(home.absolute())
    assert not [p for p in Path(ws.root).rglob("pom.xml") if "tools.jar" in p.read_text(encoding="utf-8")]
    return pk


def test_the_asis_jdk_build_gets_it_back_in_the_portable_form(cfg, tmp_path):
    pk = _asis(cfg, tmp_path, tools=True)
    assert "<systemPath>${java.home}/../lib/tools.jar</systemPath>" in pk.poms[0] and "D:/" not in pk.poms[0]


def test_the_fallback_on_the_migration_jdk_and_a_jdk_without_the_file_do_not(cfg, tmp_path):
    pk = _asis(cfg, tmp_path / "a", tools=True, fail=True)
    assert pk.homes[1] is None and "tools.jar" in pk.poms[0] and not any("tools.jar" in p for p in pk.poms[1:])
    assert "tools.jar" not in _asis(cfg, tmp_path / "b", tools=False).poms[0]


def test_the_analysis_does_not_send_anybody_to_nexus(cfg, tmp_path):
    ws = _ws(tmp_path, TREE)
    assert not [w for w in analyze_project(ws, cfg).warnings if "tools" in w]
