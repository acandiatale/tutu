"""v2.1z-eb: `sbmig analyze` on a framework project applies the same cut as a run (no general Ehcache 2 notice)."""
from pathlib import Path

from typer.testing import CliRunner

from sbmig.cli import app

REPO = Path(__file__).resolve().parents[2]
POM = """<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.example</groupId><artifactId>ledger</artifactId><version>1.0.0</version>
  <dependencies>
    <dependency><groupId>com.example.fw</groupId><artifactId>example-fw-core</artifactId><version>1.0.0</version></dependency>
    <dependency><groupId>net.sf.ehcache</groupId><artifactId>ehcache</artifactId><version>2.10.9.2</version></dependency>
    <dependency><groupId>commons-dbcp</groupId><artifactId>commons-dbcp</artifactId><version>1.4</version></dependency>
  </dependencies>
</project>
"""


def _analyze(tmp_path, extra: str) -> str:
    proj = tmp_path / "proj"
    (proj / "src/main/java/a").mkdir(parents=True)
    (proj / "pom.xml").write_text(POM, encoding="utf-8")
    (proj / "src/main/java/a/A.java").write_text("package a;\nclass A {}\n", encoding="utf-8")
    cfg = tmp_path / "fw.yml"
    cfg.write_text("framework:\n  artifacts: [example-fw-core]\n" + extra, encoding="utf-8")
    r = CliRunner().invoke(app, ["analyze", str(proj), "--config", str(REPO / "config" / "artifacts.local-e2e.yml"),
                                 "--config", str(cfg)])
    assert r.exit_code == 0, r.output
    return r.output


def test_analyze_drops_the_kept_advisory_of_a_framework_project(tmp_path):
    out = _analyze(tmp_path, "")
    assert "advisory commons-dbcp1" in out and "advisory ehcache2" not in out
    off = _analyze(tmp_path / "off", "  runs_on: []\n")
    assert "advisory ehcache2" in off


def test_analyze_keeps_the_notice_when_the_configured_way_is_the_conversion(tmp_path):
    """A conversion run keeps the general notice (its result holds no framework), so the command says the same."""
    conv = _analyze(tmp_path, "  name: Example\n  mode: convert\nconvert:\n  enabled: true\n")
    assert "advisory ehcache2" in conv
    # the conversion configured but not usable on this server: the run falls back to the reduced way, the cut applies
    off = _analyze(tmp_path / "off", "  name: Example\n  mode: convert\nconvert:\n  enabled: false\n")
    assert "advisory ehcache2" not in off
    up = _analyze(tmp_path / "up", "  name: Example\n  mode: upgrade\n")
    assert "advisory ehcache2" not in up
