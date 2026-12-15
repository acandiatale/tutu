"""v2.1z-eg: `sbmig analyze` shows the same usage case as a run when it shows the Ehcache 2 advisory (G10)."""
from pathlib import Path

from typer.testing import CliRunner

from sbmig.cli import app

REPO = Path(__file__).resolve().parents[2]
POM = """<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.example</groupId><artifactId>ledger</artifactId><version>1.0.0</version>
  <dependencies>
    <dependency><groupId>net.sf.ehcache</groupId><artifactId>ehcache</artifactId><version>2.10.9.2</version></dependency>
  </dependencies>
</project>
"""


def _analyze(tmp_path, java: str) -> str:
    proj = tmp_path / "proj"
    (proj / "src/main/java/a").mkdir(parents=True)
    (proj / "pom.xml").write_text(POM, encoding="utf-8")
    (proj / "src/main/java/a/A.java").write_text(java, encoding="utf-8")
    r = CliRunner().invoke(app, ["analyze", str(proj), "--config", str(REPO / "config" / "artifacts.local-e2e.yml")])
    assert r.exit_code == 0, r.output
    return r.output


def test_analyze_prints_the_case_after_the_advisory(tmp_path):
    out = _analyze(tmp_path, "package a;\nimport net.sf.ehcache.CacheManager;\nclass A { CacheManager m; }\n")
    lines = out.splitlines()
    i = next(n for n, x in enumerate(lines) if x.startswith("  advisory ehcache2"))
    assert lines[i + 1] == ("    case: direct (adapter: 0 Java, 0 XML; library: 1 Java, 0 XML; "
                            "Spring Boot evidence: 0 files)")


def test_analyze_declared(tmp_path):
    out = _analyze(tmp_path / "d", "package a;\nclass A {}\n")
    assert "    case: declared (" in out
