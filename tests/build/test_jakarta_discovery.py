"""v2.1z-e jakarta build discovery (sbmig.build.jakarta_discovery): the verified jakarta builds of a javax-era library
in the repository — the same coordinates' higher line (`2.0.5-jakarta`, verified by its version qualifier or a jar scan
when the pom is silent), the library table's `jakarta_key`, Nexus search by stem, sibling-name probes (`grid8-jakarta`,
`com.example.grid9:grid9`); bounded, cached, never raising. No network: a dict-backed fetch."""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Optional

import pytest

from sbmig.build import jakarta_discovery
from sbmig.build.jakarta_discovery import (
    DEFAULT_MAX_JAR_SCANS,
    NEXUS_LOOKUP_BUDGET_S,
    NEXUS_MAX_PAIRS,
    NEXUS_PAGES,
    JakartaBuild,
    JakartaDiscovery,
    digit_variants,
    discover_jakarta_builds,
    probe_report,
    qualifier_is_jakarta,
    scan_jar,
    sibling_names,
    stem,
)
from sbmig.build.repo_versions import RepositoryLookup
from sbmig.core.config import Config
from sbmig.core.jakarta_libraries import JakartaLibrary

NEXUS = "https://nexus.example/repository/maven-public/"
API = "https://nexus.example/service/rest/v1/search"


@pytest.fixture(autouse=True)
def _hermetic(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.delenv("MAVEN_HOME", raising=False)
    monkeypatch.delenv("M2_HOME", raising=False)
    monkeypatch.setattr("sbmig.build.repo_versions.global_settings_file", lambda *_a, **_k: None)


def _cfg(tmp_path: Path, **libraries) -> Config:
    return Config.model_validate({"artifacts": {"parent": {"group_id": "g", "artifact_id": "a"}},
                                  "build": {"repository_url": NEXUS, "local_repo": str(tmp_path / "m2")},
                                  "libraries": libraries})


def _metadata(*versions: str) -> str:
    vs = "".join(f"<version>{v}</version>" for v in versions)
    return f"<metadata><versioning><versions>{vs}</versions></versioning></metadata>"


def _pom(g: str, a: str, v: str, deps: str = "") -> str:
    return (f'<project xmlns="http://maven.apache.org/POM/4.0.0"><groupId>{g}</groupId><artifactId>{a}</artifactId>'
            f"<version>{v}</version><dependencies>{deps}</dependencies></project>")


JAVAX_DEP = "<dependency><groupId>javax.servlet</groupId><artifactId>javax.servlet-api</artifactId></dependency>"
JAKARTA_DEP = ("<dependency><groupId>jakarta.servlet</groupId><artifactId>jakarta.servlet-api</artifactId>"
               "<version>6.0.0</version></dependency>")


def _jar(*refs: bytes) -> bytes:
    """A jar with one class file whose bytes carry the given package references."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("com/example/grid/GridExporter.class", b"\xca\xfe\xba\xbe" + b"".join(refs))
        zf.writestr("META-INF/MANIFEST.MF", b"Manifest-Version: 1.0\n")
    return buf.getvalue()


class Fetch:
    def __init__(self, files: dict[str, str], jars: Optional[dict[str, bytes]] = None):
        self.files, self.jars = files, jars or {}
        self.urls: list[str] = []
        self.jar_urls: list[str] = []

    def text(self, url, credentials, timeout):
        self.urls.append(url)
        if url.startswith(API) and url not in self.files and any(u.startswith(API) for u in self.files):
            return json.dumps({"items": [], "continuationToken": None})        # a Nexus answers every search
        return self.files.get(url)

    def data(self, url, credentials, timeout, max_bytes):
        self.jar_urls.append(url)
        return self.jars.get(url)


def _lookup(tmp_path: Path, files: dict[str, str], jars: Optional[dict[str, bytes]] = None, **libraries):
    fetch = Fetch(files, jars)
    look = RepositoryLookup(_cfg(tmp_path, **libraries), fetch=fetch.text, fetch_bytes=fetch.data)
    return look, fetch


def _vendor_files() -> dict[str, str]:
    """The company shape: grid8 1.0.6 / 1.1.3 / 1.1.15 (javax, poms declare javax.servlet) and 2.0.5-jakarta (silent pom)."""
    base = f"{NEXUS}com/example/grid8/grid8/"
    files = {base + "maven-metadata.xml": _metadata("1.0.6", "1.1.3", "1.1.15", "2.0.5-jakarta")}
    for v in ("1.0.6", "1.1.3", "1.1.15"):
        files[f"{base}{v}/grid8-{v}.pom"] = _pom("com.example.grid8", "grid8", v, JAVAX_DEP)
    files[f"{base}2.0.5-jakarta/grid8-2.0.5-jakarta.pom"] = _pom("com.example.grid8", "grid8", "2.0.5-jakarta")
    return files


# ---------------------------------------------------------------------------------------------------------------------
# names and verification helpers
# ---------------------------------------------------------------------------------------------------------------------
def test_stems_digit_variants_and_sibling_names():
    assert stem("grid8") == "grid" and stem("vendor-ui9") == "vendor-ui" and stem("plain") == "plain" and stem("") == ""
    assert digit_variants("grid8") == ["grid9", "grid10"] and digit_variants("plain") == []
    names = sibling_names("com.example.grid8", "grid8", limit=12)
    assert names[0] == ("com.example.grid8", "grid8-jakarta")
    assert ("com.example.grid9", "grid9") in names and ("com.example.grid8", "grid9") in names
    assert ("com.example.grid9", "grid8") not in names                      # the group alone means nothing
    assert len(names) <= 12 and len(set(names)) == len(names)
    assert sibling_names("org.plain", "lib", limit=3) == [("org.plain", "lib-jakarta"), ("org.plain", "lib_jakarta"),
                                                           ("org.plain", "lib.jakarta")]


def test_version_qualifier_and_jar_scan():
    assert qualifier_is_jakarta("2.0.5-jakarta") and qualifier_is_jakarta("3.1.JAKARTA") and not qualifier_is_jakarta("2.0.5")
    assert scan_jar(_jar(b"jakarta/servlet/http/HttpServletRequest")) is True
    assert scan_jar(_jar(b"javax/servlet/http/HttpServletRequest")) is False
    assert scan_jar(_jar(b"javax/annotation/processing/Generated")) is None          # the JDK's, not EE
    assert scan_jar(_jar(b"com/example/Other")) is None and scan_jar(b"not a zip") is None
    assert scan_jar(_jar(b"jakarta/persistence/Entity", b"javax/annotation/processing/X")) is True


# ---------------------------------------------------------------------------------------------------------------------
# discovery
# ---------------------------------------------------------------------------------------------------------------------
def test_the_vendor_line_higher_major_with_a_jakarta_qualifier_is_verified_and_preferred(tmp_path):
    look, fetch = _lookup(tmp_path, _vendor_files())
    d = discover_jakarta_builds(look, "com.example.grid8", "grid8", "1.0.6", cfg=look.cfg)
    same = [b for b in d.builds if b.source == "same"]
    assert [b.version for b in same] == ["1.1.15", "1.1.3", "2.0.5-jakarta"]       # same major newest first, then higher
    best = d.best()
    assert best is not None and best.coordinates == "com.example.grid8:grid8:2.0.5-jakarta" and best.verified
    assert best.how == "version qualifier" and best.major_change and best.source == "same"
    assert not [b for b in same if b.version.startswith("1.1") and b.verified]       # javax poms stay unverified
    assert d.hint_lines()[0].startswith("repository also has com.example.grid8:grid8 2.0.5-jakarta (jakarta ✓ — version qualifier; "
                                        "found by same coordinates, a higher major)")
    assert "probed" in d.searched_text() and "grid8-jakarta" in d.searched_text()
    # cached per (g, a, current) on the lookup: the second call makes no new request
    n = len(fetch.urls)
    assert discover_jakarta_builds(look, "com.example.grid8", "grid8", "1.0.6", cfg=look.cfg) is d and len(fetch.urls) == n


def test_a_silent_pom_without_a_qualifier_is_verified_by_the_jar_scan_or_stays_unverified(tmp_path):
    base = f"{NEXUS}com/example/grid8/grid8/"
    files = {base + "maven-metadata.xml": _metadata("1.0.6", "2.0.0"),
             base + "1.0.6/grid8-1.0.6.pom": _pom("com.example.grid8", "grid8", "1.0.6", JAVAX_DEP),
             base + "2.0.0/grid8-2.0.0.pom": _pom("com.example.grid8", "grid8", "2.0.0")}
    jars = {base + "2.0.0/grid8-2.0.0.jar": _jar(b"jakarta/servlet/http/HttpServletResponse")}
    look, fetch = _lookup(tmp_path, files, jars)
    d = discover_jakarta_builds(look, "com.example.grid8", "grid8", "1.0.6", cfg=look.cfg)
    b = next(x for x in d.builds if x.version == "2.0.0")
    assert b.verified and b.how == "jar scan ✓" and fetch.jar_urls == [base + "2.0.0/grid8-2.0.0.jar"]
    # no jar → unverified, never the best
    look2, _f = _lookup(tmp_path, files)
    d2 = discover_jakarta_builds(look2, "com.example.grid8", "grid8", "1.0.6", cfg=look2.cfg)
    b2 = next(x for x in d2.builds if x.version == "2.0.0")
    assert not b2.verified and b2.how == "pom silent, jar inconclusive" and d2.best() is None
    assert any("not verified" in ln for ln in d2.hint_lines())
    # the scan budget: max_jar_scans 0 → not scanned
    look3, f3 = _lookup(tmp_path, files, jars, max_jar_scans=0)
    d3 = discover_jakarta_builds(look3, "com.example.grid8", "grid8", "1.0.6", cfg=look3.cfg)
    assert next(x for x in d3.builds if x.version == "2.0.0").how == "pom silent, jar not scanned" and f3.jar_urls == []


def test_sibling_probes_find_the_digit_variant_and_the_jakarta_artifact_id(tmp_path):
    base8 = f"{NEXUS}com/example/grid8/grid8/"
    base9 = f"{NEXUS}com/example/grid9/grid9/"
    files = {base8 + "maven-metadata.xml": _metadata("1.0.6"),
             base8 + "1.0.6/grid8-1.0.6.pom": _pom("com.example.grid8", "grid8", "1.0.6", JAVAX_DEP),
             base9 + "maven-metadata.xml": _metadata("1.0.0"),
             base9 + "1.0.0/grid9-1.0.0.pom": _pom("com.example.grid9", "grid9", "1.0.0", JAKARTA_DEP)}
    look, fetch = _lookup(tmp_path, files)
    d = discover_jakarta_builds(look, "com.example.grid8", "grid8", "1.0.6", cfg=look.cfg)
    best = d.best()
    assert best is not None and best.coordinates == "com.example.grid9:grid9:1.0.0" and best.source == "name-probe"
    assert best.how == "pom declares jakarta.*" and not best.major_change
    assert "com.example.grid9:grid9" in d.probed and len(d.probed) <= 12
    assert any(u.endswith("com/example/grid8/grid8-jakarta/maven-metadata.xml") for u in fetch.urls)
    # the `-jakarta` artifactId on the same group
    files_j = {base8 + "maven-metadata.xml": _metadata("1.0.6"),
               base8 + "1.0.6/grid8-1.0.6.pom": _pom("com.example.grid8", "grid8", "1.0.6", JAVAX_DEP),
               f"{NEXUS}com/example/grid8/grid8-jakarta/maven-metadata.xml": _metadata("1.2.0"),
               f"{NEXUS}com/example/grid8/grid8-jakarta/1.2.0/grid8-jakarta-1.2.0.pom":
                   _pom("com.example.grid8", "grid8-jakarta", "1.2.0")}
    look2, _f = _lookup(tmp_path, files_j)
    d2 = discover_jakarta_builds(look2, "com.example.grid8", "grid8", "1.0.6", cfg=look2.cfg)
    b = d2.best()
    assert b is not None and b.coordinates == "com.example.grid8:grid8-jakarta:1.2.0"
    assert b.how == "artifactId names jakarta"        # v2.1z-g: the vendor's own `-jakarta` artifactId verifies it
    # the probe bound
    look3, f3 = _lookup(tmp_path, files_j, max_jakarta_probes=1)
    d3 = discover_jakarta_builds(look3, "com.example.grid8", "grid8", "1.0.6", cfg=look3.cfg)
    assert d3.probed == ["grid8-jakarta"] and d3.best() is not None


def test_nexus_search_by_stem_with_pages(tmp_path):
    base8 = f"{NEXUS}com/example/grid8/grid8/"
    base_v = f"{NEXUS}com/vendor/vendor-grid-jakarta/"
    page1 = json.dumps({"items": [{"group": "com.vendor", "name": "vendor-grid-jakarta", "version": "3.0.0"},
                                  {"group": "org.other", "name": "gridlines", "version": "1"}],
                        "continuationToken": "t2"})
    page2 = json.dumps({"items": [{"group": "com.example.grid8", "name": "grid8", "version": "1.0.6"}],
                        "continuationToken": None})
    files = {base8 + "maven-metadata.xml": _metadata("1.0.6"),
             base8 + "1.0.6/grid8-1.0.6.pom": _pom("com.example.grid8", "grid8", "1.0.6", JAVAX_DEP),
             f"{API}?repository=maven-public&name=%2Agrid%2A": page1,
             f"{API}?repository=maven-public&name=%2Agrid%2A&continuationToken=t2": page2,
             base_v + "maven-metadata.xml": _metadata("3.0.0"),
             base_v + "3.0.0/vendor-grid-jakarta-3.0.0.pom": _pom("com.vendor", "vendor-grid-jakarta", "3.0.0", JAKARTA_DEP)}
    look, fetch = _lookup(tmp_path, files, max_jakarta_probes=0)
    d = discover_jakarta_builds(look, "com.example.grid8", "grid8", "1.0.6", cfg=look.cfg)
    found = [b for b in d.builds if b.source == "nexus-search"]
    assert [b.coordinates for b in found] == ["com.vendor:vendor-grid-jakarta:3.0.0", "org.other:gridlines:?"][:1] or \
        found[0].coordinates == "com.vendor:vendor-grid-jakarta:3.0.0"
    assert found[0].verified and d.best() is found[0]
    assert any("Nexus search name=grid8 / name=grid* / name=*grid* at" in x for x in d.searched)
    assert [u.split("&", 1)[1] for u in fetch.urls if u.startswith(API)] == [       # the leading wildcard last, both pages
        "name=grid8", "name=grid%2A", "name=%2Agrid%2A", "name=%2Agrid%2A&continuationToken=t2"]
    # nexus_search off → no API call
    look2, f2 = _lookup(tmp_path, files, nexus_search=False, max_jakarta_probes=0)
    discover_jakarta_builds(look2, "com.example.grid8", "grid8", "1.0.6", cfg=look2.cfg)
    assert not any(u.startswith(API) for u in f2.urls)


def test_the_table_jakarta_key_wins_and_a_classifier_entry_counts(tmp_path):
    base8 = f"{NEXUS}com/example/grid8/grid8/"
    base9 = f"{NEXUS}com/example/grid9/grid9/"
    files = {base8 + "maven-metadata.xml": _metadata("1.0.6"),
             base8 + "1.0.6/grid8-1.0.6.pom": _pom("com.example.grid8", "grid8", "1.0.6", JAVAX_DEP),
             base9 + "maven-metadata.xml": _metadata("1.0.0", "1.1.0-SNAPSHOT"),
             base9 + "1.0.0/grid9-1.0.0.pom": _pom("com.example.grid9", "grid9", "1.0.0")}
    entry = JakartaLibrary(key="com.example.grid8:grid8", jakarta_key="com.example.grid9:grid9", jakarta_since="1.0.0",
                           version="1.0.0", source="company")
    look, _f = _lookup(tmp_path, files, max_jakarta_probes=0, nexus_search=False)
    d = discover_jakarta_builds(look, "com.example.grid8", "grid8", "1.0.6", table_entry=entry, cfg=look.cfg)
    b = d.best()
    assert b is not None and b.source == "table" and b.coordinates == "com.example.grid9:grid9:1.0.0"
    assert b.verified and b.how == "library table (a person's entry)"
    assert "library table: com.example.grid9:grid9 1.0.0" in d.searched
    # the repository cannot be read: the table's own version, still applied
    look2, _f2 = _lookup(tmp_path, {}, max_jakarta_probes=0, nexus_search=False)
    d2 = discover_jakarta_builds(look2, "com.example.grid8", "grid8", "1.0.6", table_entry=entry, cfg=look2.cfg)
    assert d2.best() is not None and d2.best().version == "1.0.0" and "repository unreadable" in d2.searched[0]
    # a classifier jar of the same coordinates (Ehcache-style)
    ehc = JakartaLibrary(key="org.ehcache:ehcache", jakarta_since="3.10.0", version="3.10.8", classifier="jakarta")
    look3, _f3 = _lookup(tmp_path, {}, max_jakarta_probes=0, nexus_search=False)
    d3 = discover_jakarta_builds(look3, "org.ehcache", "ehcache", "3.9.0", table_entry=ehc, cfg=look3.cfg)
    assert d3.best() is not None and d3.best().classifier == "jakarta" and d3.best().source == "table"


def test_nothing_found_records_what_was_searched_and_never_raises(tmp_path):
    base8 = f"{NEXUS}com/example/grid8/grid8/"
    files = {base8 + "maven-metadata.xml": _metadata("1.0.6", "1.1.15"),
             base8 + "1.1.15/grid8-1.1.15.pom": _pom("com.example.grid8", "grid8", "1.1.15", JAVAX_DEP)}
    look, _f = _lookup(tmp_path, files)
    d = discover_jakarta_builds(look, "com.example.grid8", "grid8", "1.0.6", cfg=look.cfg)
    assert d.best() is None and d.verified == []
    txt = d.searched_text()
    assert "same coordinates: 1 release(s) newer than 1.0.6 checked, none jakarta" in txt
    assert "probed" in txt and "none found" in txt and "Nexus search" in txt
    assert d.hint_lines() == [f"no jakarta build of com.example.grid8:grid8 was found in the repository ({txt})"]
    # a lookup object that lacks everything: an empty discovery with an error, no exception
    class Broken:
        include_prerelease = False

        def candidates(self, key, current):
            raise RuntimeError("boom")

    d2 = discover_jakarta_builds(Broken(), "g", "a", "1", cfg=None)
    assert d2.builds == [] and d2.best() is None and "boom" in d2.error
    assert discover_jakarta_builds(None, "g", "a", "1").error == "no repository lookup"


def test_discovery_reports_unreadable_remote_repositories(tmp_path):
    def boom(url, credentials, timeout):
        raise TimeoutError("timed out")

    look = RepositoryLookup(_cfg(tmp_path), fetch=boom)
    d = discover_jakarta_builds(look, "com.example.grid8", "grid8", "1.0.6", cfg=look.cfg)
    assert d.best() is None
    assert any(x.startswith("remote repositories unreadable: ") and "timeout" in x for x in d.searched)
    assert "sibling search skipped" in d.searched_text()


def test_best_prefers_table_then_same_major_then_lowest_higher_major_then_siblings():
    d = JakartaDiscovery(key="g:a", current="1.0")
    d.builds = [JakartaBuild("g", "a", "3.0.0", source="same", verified=True, major_change=True),
                JakartaBuild("g", "a", "2.1.0", source="same", verified=True, major_change=True),
                JakartaBuild("g", "a", "2.0.0", source="same", verified=True, major_change=True),
                JakartaBuild("g", "a-jakarta", "1.0.0", source="name-probe", verified=True),
                JakartaBuild("g", "a", "9.9.9", source="same", verified=False, major_change=True)]
    assert d.best().version == "2.1.0"                                    # lowest higher major, newest of it
    d.builds.append(JakartaBuild("g", "a", "1.5.0", source="same", verified=True))
    assert d.best().version == "1.5.0"                                    # the same major beats a major change
    d.builds.append(JakartaBuild("g2", "a2", "7.0.0", source="table", verified=True))
    assert d.best().key == "g2:a2"                                        # the people's table first


def test_probe_report_lists_urls_outcomes_versions_and_verdicts(tmp_path):
    look, _f = _lookup(tmp_path, _vendor_files())
    lines = probe_report(look, "com.example.grid8", "grid8", "1.0.6", cfg=look.cfg)
    text = "\n".join(lines)
    assert lines[0] == "REPO-PROBE com.example.grid8:grid8 (current 1.0.6)"
    assert f"1. {NEXUS}  [build.repository_url (explicit: first); credentials: no]" in text
    assert f"build.repository_url: {NEXUS} (asked first, never mirrored, not subject to the HTTP blocker)" in text
    # 2026-11-05 (company PC: "repository_url 을 넣었는데 1 번이 Central"): the probe says when the lookup saw no explicit URL
    bare = _cfg(tmp_path); bare.build.repository_url = None
    text_bare = "\n".join(probe_report(RepositoryLookup(bare, fetch=lambda u, c, t: None), "g", "a", None, cfg=None))
    assert "build.repository_url: not set — the set below is the settings mirrors / repositories, the poms' <repositories> and " \
           "Central only (set it under build: in the company yml and run with -c <yml>)" in text_bare
    assert f"{NEXUS} → ok (4 release(s))" in text
    assert "versions: 1.0.6, 1.1.3, 1.1.15, 2.0.5-jakarta" in text
    assert "higher majors: 2.0.5-jakarta (jakarta ✓ — version qualifier)" in text
    assert lines[-1].startswith("REPO-PROBE ok com.example.grid8:grid8 versions=4 jakarta=com.example.grid8:grid8:2.0.5-jakarta")
    none = probe_report(RepositoryLookup(_cfg(tmp_path), fetch=lambda u, c, t: None), "g", "a", None, cfg=None)
    assert none[-1].startswith("REPO-PROBE none g:a versions=0 jakarta=-")
    # 2026-11-05 (company PC: "repo-probe shows no Nexus"): the probe names the user settings path it looked for and says
    # that the poms' <repositories> are not part of a probe without --project
    text = "\n".join(none)
    assert "settings looked for but not read: " in text and ".m2" in text and "(~/.m2/settings.xml): missing" in text
    assert "pom <repositories>: not included (no --project given; a run reads the project's poms)" in text
    with_project = probe_report(RepositoryLookup(_cfg(tmp_path), project_root=tmp_path, fetch=lambda u, c, t: None),
                                "g", "a", None, cfg=None)
    assert not any(ln.startswith("pom <repositories>: not included") for ln in with_project)


def test_the_switch_off_is_the_v21d_behaviour(tmp_path):
    """`libraries.discover_jakarta_builds: false`: nothing is verified or probed — not even the same coordinates' higher
    line — so the loop has nothing to apply and a decline stands; the record says why."""
    look, fetch = _lookup(tmp_path, _vendor_files(), discover_jakarta_builds=False)
    d = discover_jakarta_builds(look, "com.example.grid8", "grid8", "1.0.6", cfg=look.cfg)
    assert d.builds == [] and d.best() is None and d.hint_lines() == []
    assert d.searched == ["discovery off (libraries.discover_jakarta_builds: false)"] and d.probed == []
    assert fetch.urls == [] and fetch.jar_urls == []                        # no request at all


def test_artifact_id_naming_jakarta_verifies_the_build_by_itself():
    """v2.1z-g (company Nexus: `dext5-jakarta:21.1` beside `dext5:1.0.1`): the vendor's own `-jakarta` artifactId is the
    verification — no pom declaration, no jar scan needed (the pom is silent and the jar may be large)."""
    from types import SimpleNamespace

    from sbmig.build.jakarta_discovery import _Verifier, artifact_names_jakarta

    assert artifact_names_jakarta("dext5-jakarta") and artifact_names_jakarta("grid_jakarta") and artifact_names_jakarta("x.jakarta")
    assert not artifact_names_jakarta("dext5") and not artifact_names_jakarta("jakartax") and not artifact_names_jakarta("")

    class NoLookup:                      # must never be consulted for a name-verified artifact
        def pom_text(self, *a, **k):
            raise AssertionError("pom_text called")

    cfg = SimpleNamespace(libraries=SimpleNamespace(max_jar_scans=2, max_jar_scan_mb=20))
    ok, how = _Verifier(NoLookup(), cfg).verify("com.example.up", "dext5-jakarta", "21.1", None)
    assert ok and how == "artifactId names jakarta"


# ---------------------------------------------------------------------------------------------------------------------
# one artifactId under many group ids
# ---------------------------------------------------------------------------------------------------------------------
SSO = "ex-sso-client"


def _copies(n: int, jakarta_at: Optional[int] = None, jakarta_version: str = "2.0.0", pom_deps: str = JAVAX_DEP,
            per_page: int = 10) -> dict[str, str]:
    """A repository with `n` copies of ex-sso-client under `n` group ids at 1.0.0, served in search pages; the copy at
    position `jakarta_at` (1-based) is the Jakarta build under com.example.sso."""
    own = f"{NEXUS}com/example/sys/{SSO}/"
    files = {own + "maven-metadata.xml": _metadata("1.0.0"),
             own + f"1.0.0/{SSO}-1.0.0.pom": _pom("com.example.sys", SSO, "1.0.0", JAVAX_DEP)}
    items = []
    for i in range(1, n + 1):
        jk = i == jakarta_at
        g, v = ("com.example.sso", jakarta_version) if jk else (f"com.example.s{i}", "1.0.0")
        items.append({"group": g, "name": SSO, "version": v})
        base = f"{NEXUS}{g.replace('.', '/')}/{SSO}/"
        files[base + "maven-metadata.xml"] = _metadata(v)
        files[f"{base}{v}/{SSO}-{v}.pom"] = _pom(g, SSO, v, JAKARTA_DEP if jk else pom_deps)
    pages = [items[i:i + per_page] for i in range(0, len(items), per_page)] or [[]]
    for i, page in enumerate(pages):
        url = f"{API}?repository=maven-public&name=%2A{SSO}%2A" + (f"&continuationToken=t{i}" if i else "")
        files[url] = json.dumps({"items": page, "continuationToken": f"t{i + 1}" if i + 1 < len(pages) else None})
    return files


def _sso(look, **kw):
    return discover_jakarta_builds(look, "com.example.sys", SSO, "1.0.0", cfg=look.cfg, **kw)


def test_the_jakarta_copy_among_forty_group_ids_is_found_within_the_request_bound(tmp_path):
    look, fetch = _lookup(tmp_path, _copies(40, jakarta_at=31), max_jakarta_probes=0)
    d = _sso(look)
    best = d.best()
    assert best is not None and best.coordinates == f"com.example.sso:{SSO}:2.0.0"
    assert best.verified and best.how == "pom declares jakarta.*" and best.source == "nexus-search"
    assert [b for b in d.builds if b.source == "nexus-search"][0] is best            # the highest version is checked first
    # every copy is checked: one metadata and one pom each, plus the search pages and the declared library's own two
    searches = sum(u.startswith(API) for u in fetch.urls)
    assert len([b for b in d.builds if b.source == "nexus-search"]) == 40
    assert searches <= 2 * NEXUS_PAGES and len(fetch.urls) <= searches + 2 * 40 + 2 and fetch.jar_urls == []
    # the sentence is bounded, the record is not
    [s] = [x for x in d.searched if x.startswith("Nexus search")]
    assert s.count(f":{SSO}") == 8 and s.endswith("… (+32)") and f"com.example.sso:{SSO}, " in s
    assert len(d.found) == 40 and d.found[0] == f"com.example.sso:{SSO}"


def test_the_jakarta_copy_that_is_last_and_not_the_highest_version_is_found(tmp_path):
    files = _copies(40, jakarta_at=40, jakarta_version="0.9.0")                      # the 39 javax copies are at 1.0.0
    look, _f = _lookup(tmp_path, files, max_jakarta_probes=0)
    d = _sso(look)
    assert d.found[-1] == f"com.example.sso:{SSO}" and [b.coordinates for b in d.verified] == [f"com.example.sso:{SSO}:0.9.0"]
    assert d.best() is d.verified[0] and "copies" not in d.searched_text()


def test_the_safety_cap_bounds_the_requests_and_is_said(tmp_path):
    assert (NEXUS_PAGES, NEXUS_MAX_PAIRS, NEXUS_LOOKUP_BUDGET_S) == (20, 200, 60)
    look, fetch = _lookup(tmp_path, _copies(230, per_page=50), max_jakarta_probes=0)
    d = _sso(look)
    assert len([b for b in d.builds if b.source == "nexus-search"]) == NEXUS_MAX_PAIRS and len(d.found) == 230
    assert len(fetch.urls) <= 2 * NEXUS_PAGES + 2 * NEXUS_MAX_PAIRS + 2
    assert "… (+222) (checked 200 of 230 copies: at most 200 are checked)" in d.searched_text()


def test_the_lookups_stop_when_the_time_runs_out_and_the_record_says_so(tmp_path, monkeypatch):
    look, _f = _lookup(tmp_path, _copies(40, jakarta_at=40, jakarta_version="0.9.0"), max_jakarta_probes=0)
    now = [100.0]
    monkeypatch.setattr(jakarta_discovery, "_clock", lambda: now[0])
    real = look.versions

    def slow(g, a):
        now[0] += 10 if g != "com.example.sys" else 0                                # ten seconds per copy
        return real(g, a)

    monkeypatch.setattr(look, "versions", slow)
    d = _sso(look)
    assert len([b for b in d.builds if b.source == "nexus-search"]) == 6 and d.best() is None
    assert "… (+32) (checked 6 of 40 copies: the time for these lookups ran out after 60 s)" in d.searched_text()
    assert len(d.found) == 40                                                        # the journal still gets them all


def _silent_copies(n: int) -> dict[str, str]:
    """`n` copies with silent poms, their versions rising in search order, and first another name at 99.0."""
    files = _copies(0)
    pairs = [("com.example.other", f"{SSO}-admin", "99.0")] + [(f"com.example.s{i}", SSO, f"1.{i}") for i in range(1, n)]
    for g, a, v in pairs:
        base = f"{NEXUS}{g.replace('.', '/')}/{a}/"
        files[base + "maven-metadata.xml"] = _metadata(v)
        files[f"{base}{v}/{a}-{v}.pom"] = _pom(g, a, v)
    files[f"{API}?repository=maven-public&name=%2A{SSO}%2A"] = json.dumps(
        {"items": [{"group": g, "name": a, "version": v} for g, a, v in pairs]})
    return files


def test_twenty_of_twenty_one_silent_copies_are_scanned_in_the_order(tmp_path):
    # no setting at all: the module's default
    assert DEFAULT_MAX_JAR_SCANS == 20 and jakarta_discovery._Verifier(object(), None).scans_left == 20
    look, _f = _lookup(tmp_path, _silent_copies(21), max_jakarta_probes=0, max_jar_scans=DEFAULT_MAX_JAR_SCANS)
    found = [b for b in _sso(look).builds if b.source == "nexus-search"]
    assert [b.version for b in found] == [f"1.{i}" for i in range(20, 0, -1)] + ["99.0"]
    assert {b.how for b in found[:20]} == {"pom silent, jar inconclusive"}           # scanned (no jar is served)
    assert found[20].artifact == f"{SSO}-admin" and found[20].how == "pom silent, jar not scanned"


def test_the_time_budget_stops_jar_scans_as_well_as_lookups(tmp_path, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(jakarta_discovery, "_clock", lambda: now[0])

    def slow_scans(look, seconds: int) -> None:
        def jar_bytes(*_a, **_k):
            now[0] += seconds
            return None
        monkeypatch.setattr(look, "jar_bytes", jar_bytes)

    look, _f = _lookup(tmp_path, _silent_copies(21), max_jakarta_probes=0, max_jar_scans=20)
    slow_scans(look, 25)
    d = _sso(look)
    assert [b.how for b in d.builds if b.source == "nexus-search"] == ["pom silent, jar inconclusive"] * 3
    assert "(checked 3 of 21 copies: the time for these lookups ran out after 60 s)" in d.searched_text()
    # the same budget covers the scans of the same coordinates' newer releases, with no search at all
    base = f"{NEXUS}com/example/sys/{SSO}/"
    files = {base + "maven-metadata.xml": _metadata("1.0.0", "1.1.0", "1.2.0", "1.3.0")}
    for v in ("1.1.0", "1.2.0", "1.3.0"):
        files[f"{base}{v}/{SSO}-{v}.pom"] = _pom("com.example.sys", SSO, v)
    look2, _f2 = _lookup(tmp_path, files, max_jakarta_probes=0, max_jar_scans=20, nexus_search=False)
    slow_scans(look2, 40)
    d2 = _sso(look2)
    assert [b.how for b in d2.builds] == ["pom silent, jar inconclusive"] * 2 + ["pom silent, jar not scanned"]
    assert d2.searched[-1] == "1 jar(s) not scanned: the time for these lookups ran out after 60 s"


def test_the_search_stops_at_the_page_cap_when_the_token_never_ends(tmp_path):
    asked: list[str] = []

    def endless(url, credentials, timeout):
        asked.append(url)
        n = len(asked)
        if url.startswith(API):
            return json.dumps({"items": [{"group": f"g{n}", "name": SSO, "version": "1"}], "continuationToken": f"t{n}"})
        return _metadata("1.0.0") if url.endswith(f"com/example/sys/{SSO}/maven-metadata.xml") else None

    look = RepositoryLookup(_cfg(tmp_path, max_jakarta_probes=0), fetch=endless)
    _sso(look)
    assert sum(u.startswith(API) for u in asked) == 2 * NEXUS_PAGES                  # all queries together


def test_ties_keep_the_search_order_and_pairs_without_a_version_come_last(tmp_path):
    files = _copies(6, jakarta_at=4, jakarta_version="1.0.0")
    look, _f = _lookup(tmp_path, files, max_jakarta_probes=0)
    assert _sso(look).found == [f"{g}:{SSO}" for g in ("com.example.s1", "com.example.s2", "com.example.s3",
                                                       "com.example.sso", "com.example.s5", "com.example.s6")]
    url = f"{API}?repository=maven-public&name=%2A{SSO}%2A"
    files[url] = json.dumps({"items": [{"group": "g.none", "name": SSO}, {"group": "g.low", "name": SSO, "version": "1.9"},
                                       {"group": "g.two", "name": SSO, "version": "1.2"},
                                       {"group": "g.two", "name": SSO, "version": "1.10"},
                                       {"group": "g.two", "name": SSO, "version": "1.3"},
                                       {"group": "g" * 301, "name": SSO, "version": "99"}]})
    look2, _f2 = _lookup(tmp_path, files, max_jakarta_probes=0)
    assert _sso(look2).found == [f"g.two:{SSO}", f"g.low:{SSO}", f"g.none:{SSO}"]     # the highest version of each pair


def _with_other_names(names: list[str]) -> dict[str, str]:
    """One search page: the given other artifactIds at 9.0 first, the ex-sso-client copy at 2.0 last; all Jakarta builds."""
    files = _copies(0)
    pairs = [("com.example.other", n, "9.0") for n in names] + [("com.example.sso", SSO, "2.0")]
    for g, a, v in pairs:
        base = f"{NEXUS}{g.replace('.', '/')}/{a}/"
        files[base + "maven-metadata.xml"] = _metadata(v)
        files[f"{base}{v}/{a}-{v}.pom"] = _pom(g, a, v, JAKARTA_DEP)
    files[f"{API}?repository=maven-public&name=%2A{SSO}%2A"] = json.dumps(
        {"items": [{"group": g, "name": a, "version": v} for g, a, v in pairs]})
    return files


@pytest.mark.parametrize("names", [[f"{SSO}-admin"], [f"{SSO}-x{i}" for i in range(25)]], ids=["one", "twenty-five"])
def test_the_same_artifact_id_comes_before_other_names_with_higher_versions(tmp_path, names):
    look, _f = _lookup(tmp_path, _with_other_names(names), max_jakarta_probes=0)
    d = _sso(look)
    found = [b for b in d.builds if b.source == "nexus-search"]
    assert d.best().coordinates == f"com.example.sso:{SSO}:2.0" and found[0] is d.best()
    assert all(b.verified for b in found) and len(found) == min(len(names) + 1, NEXUS_MAX_PAIRS)
    assert d.found == [f"com.example.sso:{SSO}", *(f"com.example.other:{n}" for n in names)]


def test_unverified_candidates_in_the_prompt_are_capped_beside_a_verified_one(tmp_path):
    look, fetch = _lookup(tmp_path, _copies(15, jakarta_at=12, pom_deps=""), max_jakarta_probes=0,    # silent poms, no jars
                          max_jar_scans=2)
    d = _sso(look)
    lines = d.hint_lines()
    assert sum(ln.startswith("repository also lists com.") for ln in lines) == 8
    assert lines[-1] == ("repository also lists 6 more candidate(s) — not verified as a jakarta build, not applied "
                         "automatically")
    assert [ln for ln in lines if "repository also has" in ln and f"com.example.sso:{SSO} 2.0.0" in ln]
    # two jars, each asked at the Nexus and at Central: the jar-scan cap holds
    assert len({u.rsplit('/com/', 1)[1] for u in fetch.jar_urls}) == 2


def test_verified_candidates_in_the_prompt_are_capped_with_the_chosen_build_first():
    d = JakartaDiscovery(key=f"com.example.sys:{SSO}", current="1.0.0")
    d.builds = [JakartaBuild(f"com.example.s{i}", SSO, "2.0.0", source="nexus-search", verified=True) for i in range(11)]
    d.builds.append(JakartaBuild("com.example.sso", SSO, "2.0.0", source="table", verified=True))      # listed last
    lines = d.hint_lines()
    assert d.best().source == "table" and len(lines) == 9
    groups = ["com.example.sso", *(f"com.example.s{i}" for i in range(7))]
    assert [ln.split()[3] for ln in lines[:8]] == [f"{g}:{SSO}" for g in groups]
    assert lines[8] == f"repository also has 4 more verified jakarta build(s) of com.example.sys:{SSO}"


def test_a_declaration_at_the_table_coordinates_is_never_swapped_to_itself(tmp_path):
    entry = JakartaLibrary(key=f"com.example.sso:{SSO}", jakarta_key=f"com.example.sso:{SSO}", jakarta_since="2.0.0",
                           version="2.0.0", source="company")
    base = f"{NEXUS}com/example/sso/{SSO}/"
    files = {base + "maven-metadata.xml": _metadata("1.0.0", "1.1.0", "2.0.0", "2.1.0")}
    look, _f = _lookup(tmp_path, files, max_jakarta_probes=0, nexus_search=False, max_jar_scans=0)
    at = discover_jakarta_builds(look, "com.example.sso", SSO, "2.0.0", table_entry=entry, cfg=look.cfg)
    assert at.best() is None and at.builds == []
    assert at.searched == [f"library table: com.example.sso:{SSO} 2.0.0 (jakarta since 2.0.0)"]
    # below jakarta_since it is a javax build: raised at the same coordinates, the table says which releases are jakarta
    below = discover_jakarta_builds(look, "com.example.sso", SSO, "1.0.0", table_entry=entry, cfg=look.cfg)
    assert below.best().version == "2.1.0" and below.best().source == "same"
    assert not [b for b in below.verified if b.version == "1.1.0"]


# ---------------------------------------------------------------------------------------------------------------------
# a Nexus that refuses a pattern starting with a wildcard
# ---------------------------------------------------------------------------------------------------------------------
def _picky(tmp_path, answer: str, files: Optional[dict[str, str]] = None):
    """A repository whose search takes no leading wildcard: `answer` = "400", "500" or "empty"; the exact name works."""
    files = files if files is not None else _copies(40, jakarta_at=40)
    wild = f"{API}?repository=maven-public&name=%2A{SSO}%2A"
    own = {u.replace(f"name=%2A{SSO}%2A", f"name={SSO}"): x for u, x in files.items() if u.startswith(wild)}
    asked: list[str] = []

    def fetch(url, credentials, timeout):
        asked.append(url)
        if url.startswith(API) and "=%2A" in url:
            look._last_error = "" if answer == "empty" else f"HTTP {answer}"
            return json.dumps({"items": [], "continuationToken": None}) if answer == "empty" else None
        if url.startswith(API) and "%2A" in url:
            return json.dumps({"items": [], "continuationToken": None})
        return own.get(url) or (None if url.startswith(API) else files.get(url))

    look = RepositoryLookup(_cfg(tmp_path, max_jakarta_probes=0), fetch=fetch)
    return look, asked


@pytest.mark.parametrize("answer", ["400", "500", "empty"])
def test_the_exact_name_finds_every_copy_when_leading_wildcards_do_not_work(tmp_path, answer):
    look, asked = _picky(tmp_path, answer)
    d = _sso(look)
    assert d.best().coordinates == f"com.example.sso:{SSO}:2.0.0" and len(d.found) == 40
    queries = [u.split("&")[1] for u in asked if u.startswith(API)]
    assert list(dict.fromkeys(queries)) == [f"name={SSO}", f"name={SSO}%2A", f"name=%2A{SSO}%2A", "group=%2Asys%2A"]
    said = f"search pattern refused with HTTP 400: name=*{SSO}*, group=*sys*" in d.searched_text()
    assert said == (answer == "400") and not look._url_dead and look.versions("com.example.s1", SSO) == ["1.0.0"]


@pytest.mark.parametrize("answer", ["400", "500", "empty"])
def test_nothing_else_there_is_said_only_after_every_search_was_answered(tmp_path, answer):
    look, _asked = _picky(tmp_path, answer, {k: v for k, v in _copies(0).items() if not k.startswith(API)}
                          | {f"{API}?repository=maven-public&name=%2A{SSO}%2A": json.dumps({"items": []})})
    d = _sso(look)
    assert d.best() is None and d.found == []
    assert ("no other artifact with that stem" in d.searched_text()) == (answer == "empty")
    assert ("no other artifact in the answers" in d.searched_text()) == (answer != "empty")
