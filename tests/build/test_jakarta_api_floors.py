"""A pom is Jakarta evidence only through an API version that carries the `jakarta.*` packages
(`knowledge/libraries/jakarta_api_floors.yml`, `sbmig.build.jakarta_api`, `repo_versions.pom_is_jakarta`).

`jakarta.servlet:jakarta.servlet-api` 4.0.x is the Jakarta EE 8 release with the `javax.servlet` packages: a library
whose pom declares it (the weblegacy Struts 1 fork 1.4.5, version from its parent's property) is a javax build. The
pom texts below are excerpts of the real poms of that fork (1.4.5 and 1.5.0-RC2) and of its parent. No network: a
dict-backed fetch."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from sbmig.build.jakarta_api import api_floors, api_verdict
from sbmig.build.jakarta_discovery import discover_jakarta_builds
from sbmig.build.repo_versions import RepositoryLookup, pom_is_jakarta
from sbmig.core.config import Config

CENTRAL = "https://repo.example/maven2/"

# io.github.weblegacy:struts-core 1.4.5 (excerpt of the published pom): versions come from the parent
CORE_145 = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <parent>
        <groupId>io.github.weblegacy</groupId>
        <artifactId>struts-parent</artifactId>
        <version>1.4.5</version>
    </parent>
    <artifactId>struts-core</artifactId>
    <dependencies>
        <dependency>
            <groupId>io.github.weblegacy</groupId>
            <artifactId>commons-chain-web-javax</artifactId>
        </dependency>
        <dependency>
            <groupId>jakarta.servlet</groupId>
            <artifactId>jakarta.servlet-api</artifactId>
        </dependency>
        <dependency>
            <groupId>jakarta.servlet.jsp</groupId>
            <artifactId>jakarta.servlet.jsp-api</artifactId>
        </dependency>
        <dependency>
            <groupId>jakarta.el</groupId>
            <artifactId>jakarta.el-api</artifactId>
        </dependency>
    </dependencies>
</project>"""


def _parent(version: str, servlet: str, jsp: str, el: str) -> str:
    """io.github.weblegacy:struts-parent (excerpt): the API versions are properties of its dependencyManagement."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <groupId>io.github.weblegacy</groupId>
    <artifactId>struts-parent</artifactId>
    <version>{version}</version>
    <packaging>pom</packaging>
    <properties>
        <servletVersion>{servlet}</servletVersion>
        <jspVersion>{jsp}</jspVersion>
        <elVersion>{el}</elVersion>
    </properties>
    <dependencyManagement>
        <dependencies>
            <dependency>
                <groupId>jakarta.servlet</groupId>
                <artifactId>jakarta.servlet-api</artifactId>
                <version>${{servletVersion}}</version>
                <scope>provided</scope>
            </dependency>
            <dependency>
                <groupId>jakarta.servlet.jsp</groupId>
                <artifactId>jakarta.servlet.jsp-api</artifactId>
                <version>${{jspVersion}}</version>
                <scope>provided</scope>
            </dependency>
            <dependency>
                <groupId>jakarta.el</groupId>
                <artifactId>jakarta.el-api</artifactId>
                <version>${{elVersion}}</version>
                <scope>provided</scope>
            </dependency>
        </dependencies>
    </dependencyManagement>
</project>"""


PARENT_145 = _parent("1.4.5", "4.0.4", "2.3.6", "3.0.3")
PARENT_RC2 = _parent("1.5.0-RC2", "5.0.0", "3.0.0", "4.0.0")
CORE_RC2 = CORE_145.replace("<version>1.4.5</version>", "<version>1.5.0-RC2</version>").replace(
    "commons-chain-web-javax", "commons-chain-web")


def _fetch(poms: dict[tuple[str, str, str], str]):
    return lambda g, a, v: poms.get((g, a, v))


PARENTS = _fetch({("io.github.weblegacy", "struts-parent", "1.4.5"): PARENT_145,
                  ("io.github.weblegacy", "struts-parent", "1.5.0-RC2"): PARENT_RC2})


def _dep_pom(g: str, a: str, version: str = "", props: str = "") -> str:
    ver = f"<version>{version}</version>" if version else ""
    return (f'<project xmlns="http://maven.apache.org/POM/4.0.0"><groupId>com.example</groupId>'
            f"<artifactId>lib</artifactId><version>1.0</version><properties>{props}</properties><dependencies>"
            f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId>{ver}</dependency>"
            f"</dependencies></project>")


# ---------------------------------------------------------------------------------------------------------------------
# the table
# ---------------------------------------------------------------------------------------------------------------------
def test_table_has_the_ee9_boundary_of_the_common_apis():
    floors = api_floors()
    assert floors["jakarta.servlet:jakarta.servlet-api"] == (5, 0, 0)
    assert floors["jakarta.servlet.jsp:jakarta.servlet.jsp-api"] == (3, 0, 0)
    assert floors["jakarta.el:jakarta.el-api"] == (4, 0, 0)
    assert floors["jakarta.persistence:jakarta.persistence-api"] == (3, 0, 0)
    assert floors["jakarta.annotation:jakarta.annotation-api"] == (2, 0, 0)
    assert floors["jakarta.security.jacc:jakarta.security.jacc-api"] is None       # no jakarta release there
    assert len(floors) >= 35


@pytest.mark.parametrize("ga,version,expected", [
    ("jakarta.servlet:jakarta.servlet-api", "4.0.4", False),                      # Jakarta EE 8: javax.servlet
    ("jakarta.servlet:jakarta.servlet-api", "5.0.0", True),                       # Jakarta EE 9: jakarta.servlet
    ("jakarta.servlet:jakarta.servlet-api", "6.1.0", True),
    ("jakarta.servlet:jakarta.servlet-api", "5.0.0-M1", True),                    # a milestone of the jakarta major
    ("jakarta.xml.bind:jakarta.xml.bind-api", "2.3.3", False),
    ("jakarta.xml.bind:jakarta.xml.bind-api", "3.0.1", True),
    ("jakarta.platform:jakarta.jakartaee-api", "8.0.0", False),
    ("jakarta.platform:jakarta.jakartaee-api", "9.1.0", True),
    ("jakarta.security.jacc:jakarta.security.jacc-api", "1.6.1", False),
    ("jakarta.servlet:jakarta.servlet-api", "${servlet.version}", None),          # unresolved: no evidence
    ("jakarta.servlet:jakarta.servlet-api", "[4.0,6)", None),                     # a range: no evidence
    ("jakarta.servlet:jakarta.servlet-api", "", None),
    ("com.example:not-in-table", "1.0", None),
])
def test_api_verdict(ga, version, expected):
    assert api_verdict(ga, version) is expected


# ---------------------------------------------------------------------------------------------------------------------
# pom_is_jakarta on real pom shapes
# ---------------------------------------------------------------------------------------------------------------------
def test_ee8_api_from_the_parent_is_javax_evidence():
    assert pom_is_jakarta(CORE_145, PARENTS) is False


def test_ee9_api_from_the_parent_is_jakarta_evidence():
    assert pom_is_jakarta(CORE_RC2, PARENTS) is True


def test_parent_not_readable_is_no_evidence():
    assert pom_is_jakarta(CORE_145) is None
    assert pom_is_jakarta(CORE_145, _fetch({})) is None


def test_literal_and_property_versions_decide():
    assert pom_is_jakarta(_dep_pom("jakarta.servlet", "jakarta.servlet-api", "4.0.4")) is False
    assert pom_is_jakarta(_dep_pom("jakarta.servlet", "jakarta.servlet-api", "6.0.0")) is True
    prop = "<servlet.version>4.0.2</servlet.version>"
    assert pom_is_jakarta(_dep_pom("jakarta.servlet", "jakarta.servlet-api", "${servlet.version}", prop)) is False
    prop = "<servlet.version>5.0.0</servlet.version>"
    assert pom_is_jakarta(_dep_pom("jakarta.servlet", "jakarta.servlet-api", "${servlet.version}", prop)) is True
    # a property nobody defines: no evidence either way
    assert pom_is_jakarta(_dep_pom("jakarta.servlet", "jakarta.servlet-api", "${servlet.version}")) is None


def test_other_jakarta_names_and_javax_groups_count_as_before():
    assert pom_is_jakarta(_dep_pom("com.example", "grid-jakarta", "1.0")) is True
    # a dotted `jakarta.<api>` name the table does not know is no evidence either way, under any group
    assert pom_is_jakarta(_dep_pom("jakarta.data", "jakarta.data-api", "1.0.0")) is None
    assert pom_is_jakarta(_dep_pom("com.example", "jakarta.something", "2.0.0")) is None
    assert pom_is_jakarta(_dep_pom("com.example", "something-jakarta", "2.0.0")) is True         # hyphen forms stay
    assert pom_is_jakarta(_dep_pom("javax.servlet", "javax.servlet-api", "3.1.0")) is False
    assert pom_is_jakarta(_dep_pom("javax.cache", "cache-api", "1.1.1")) is None


def test_a_bom_import_resolves_the_managed_version():
    lib = ('<project xmlns="http://maven.apache.org/POM/4.0.0"><groupId>com.example</groupId><artifactId>lib</artifactId>'
           "<version>2.0</version><properties><boot.version>3.5.0</boot.version></properties>"
           "<dependencyManagement><dependencies><dependency><groupId>org.example</groupId><artifactId>bom</artifactId>"
           "<version>${boot.version}</version><type>pom</type><scope>import</scope></dependency></dependencies>"
           "</dependencyManagement><dependencies><dependency><groupId>jakarta.servlet</groupId>"
           "<artifactId>jakarta.servlet-api</artifactId></dependency></dependencies></project>")
    bom = ('<project xmlns="http://maven.apache.org/POM/4.0.0"><groupId>org.example</groupId><artifactId>bom</artifactId>'
           "<version>3.5.0</version><properties><jakarta-servlet.version>6.0.0</jakarta-servlet.version></properties>"
           "<dependencyManagement><dependencies><dependency><groupId>jakarta.servlet</groupId>"
           "<artifactId>jakarta.servlet-api</artifactId><version>${jakarta-servlet.version}</version></dependency>"
           "</dependencies></dependencyManagement></project>")
    assert pom_is_jakarta(lib, _fetch({("org.example", "bom", "3.5.0"): bom})) is True
    assert pom_is_jakarta(lib, _fetch({})) is None


def test_the_api_artifact_itself_is_judged_by_its_version():
    def own(v: str) -> str:
        return ('<project xmlns="http://maven.apache.org/POM/4.0.0"><groupId>jakarta.servlet</groupId>'
                f"<artifactId>jakarta.servlet-api</artifactId><version>{v}</version></project>")
    assert pom_is_jakarta(own("4.0.4")) is False
    assert pom_is_jakarta(own("5.0.0")) is True


# ---------------------------------------------------------------------------------------------------------------------
# the lookup: no javax-era release is called a Jakarta build
# ---------------------------------------------------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _hermetic(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("MAVEN_HOME", raising=False)
    monkeypatch.delenv("M2_HOME", raising=False)
    monkeypatch.setattr("sbmig.build.repo_versions.global_settings_file", lambda *_a, **_k: None)


def _jar(ref: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("org/apache/struts/action/Action.class", b"\xca\xfe\xba\xbe" + ref)
    return buf.getvalue()


def _lookup(tmp_path: Path, files: dict[str, str], jars: dict[str, bytes]) -> RepositoryLookup:
    cfg = Config.model_validate({"artifacts": {"parent": {"group_id": "g", "artifact_id": "a"}},
                                 "build": {"repository_url": CENTRAL, "local_repo": str(tmp_path / "m2")}})
    return RepositoryLookup(cfg, fetch=lambda url, c, t: files.get(url),
                            fetch_bytes=lambda url, c, t, m: jars.get(url))


def _weblegacy_files() -> dict[str, str]:
    base = f"{CENTRAL}io/github/weblegacy/struts-core/"
    parent = f"{CENTRAL}io/github/weblegacy/struts-parent/"
    meta = "".join(f"<version>{v}</version>" for v in ("1.3.11", "1.4.0", "1.4.5", "1.5.0-RC2"))
    return {base + "maven-metadata.xml": f"<metadata><versioning><versions>{meta}</versions></versioning></metadata>",
            base + "1.4.5/struts-core-1.4.5.pom": CORE_145,
            base + "1.4.0/struts-core-1.4.0.pom": CORE_145.replace("1.4.5", "1.4.0"),
            parent + "1.4.5/struts-parent-1.4.5.pom": PARENT_145,
            parent + "1.4.0/struts-parent-1.4.0.pom": PARENT_145.replace("1.4.5", "1.4.0")}


def test_weblegacy_145_is_not_a_jakarta_build(tmp_path):
    files = _weblegacy_files()
    jar = f"{CENTRAL}io/github/weblegacy/struts-core/1.4.5/struts-core-1.4.5.jar"
    look = _lookup(tmp_path, files, {jar: _jar(b"javax/servlet/http/HttpServletRequest")})
    d = discover_jakarta_builds(look, "io.github.weblegacy", "struts-core", "1.3.11", cfg=look.cfg)
    assert d.best() is None
    b145 = next(b for b in d.builds if b.version == "1.4.5")
    assert not b145.verified and b145.how == "pom declares javax.*"


def test_unresolved_api_version_leaves_the_decision_to_the_jar_scan(tmp_path):
    files = _weblegacy_files()
    # the parent is not in the repository: the pom gives no evidence, the jar's classes decide
    files = {k: v for k, v in files.items() if "struts-parent" not in k}
    jar = f"{CENTRAL}io/github/weblegacy/struts-core/1.4.5/struts-core-1.4.5.jar"
    look = _lookup(tmp_path, files, {jar: _jar(b"jakarta/servlet/http/HttpServletRequest")})
    d = discover_jakarta_builds(look, "io.github.weblegacy", "struts-core", "1.3.11", cfg=look.cfg)
    best = d.best()
    assert best is not None and best.version == "1.4.5" and best.how == "jar scan ✓"


def test_an_ee8_platform_bom_import_is_javax_evidence_and_resolves_the_api_version():
    lib = ('<project xmlns="http://maven.apache.org/POM/4.0.0"><groupId>com.example</groupId><artifactId>lib</artifactId>'
           "<version>1.0</version><dependencyManagement><dependencies><dependency><groupId>jakarta.platform</groupId>"
           "<artifactId>jakarta.jakartaee-bom</artifactId><version>{v}</version><type>pom</type><scope>import</scope>"
           "</dependency></dependencies></dependencyManagement><dependencies><dependency><groupId>jakarta.servlet"
           "</groupId><artifactId>jakarta.servlet-api</artifactId></dependency></dependencies></project>")
    # the shape of the real BOM: versions are properties of its parent jakartaee-api-parent
    bom = ('<project xmlns="http://maven.apache.org/POM/4.0.0"><parent><groupId>jakarta.platform</groupId>'
           "<artifactId>jakartaee-api-parent</artifactId><version>{v}</version></parent>"
           "<artifactId>jakarta.jakartaee-bom</artifactId><dependencyManagement><dependencies><dependency>"
           "<groupId>jakarta.servlet</groupId><artifactId>jakarta.servlet-api</artifactId>"
           "<version>${{jakarta.servlet-api.version}}</version></dependency></dependencies></dependencyManagement>"
           "</project>")
    parent = ('<project xmlns="http://maven.apache.org/POM/4.0.0"><groupId>jakarta.platform</groupId>'
              "<artifactId>jakartaee-api-parent</artifactId><version>{v}</version><properties>"
              "<jakarta.servlet-api.version>{s}</jakarta.servlet-api.version></properties></project>")
    poms = {("jakarta.platform", "jakarta.jakartaee-bom", "8.0.0"): bom.format(v="8.0.0"),
            ("jakarta.platform", "jakartaee-api-parent", "8.0.0"): parent.format(v="8.0.0", s="4.0.3"),
            ("jakarta.platform", "jakarta.jakartaee-bom", "9.0.0"): bom.format(v="9.0.0"),
            ("jakarta.platform", "jakartaee-api-parent", "9.0.0"): parent.format(v="9.0.0", s="5.0.0")}
    assert pom_is_jakarta(lib.format(v="8.0.0"), _fetch(poms)) is False
    assert pom_is_jakarta(lib.format(v="8.0.0")) is False                       # the import entry alone
    assert pom_is_jakarta(lib.format(v="9.0.0"), _fetch(poms)) is True


@pytest.mark.parametrize("ga,below,at", [
    ("jakarta.enterprise.concurrent:jakarta.enterprise.concurrent-api", "1.1.2", "2.0.0"),
    ("org.glassfish.web:jakarta.servlet.jsp", "2.3.6", "3.0.0"),
])
def test_rows_added_for_coordinates_the_name_rule_answered_wrongly(ga, below, at):
    g, a = ga.split(":")
    assert pom_is_jakarta(_dep_pom(g, a, below)) is False
    assert pom_is_jakarta(_dep_pom(g, a, at)) is True


def test_extra_pom_reads_of_one_lookup_are_bounded():
    from sbmig.build.repo_versions import BoundedPomFetch

    class Look:
        def __init__(self):
            self._poms, self.asked = {}, []

        def pom_text(self, g, a, v):
            self.asked.append((g, a, v))
            self._poms[(g, a, v)] = PARENT_145
            return PARENT_145

    look = Look()
    fetch = BoundedPomFetch(look, 2)
    assert fetch("g", "p", "1") == PARENT_145 and fetch("g", "p", "1") == PARENT_145       # a cached pom is free
    assert fetch("g", "p", "2") == PARENT_145
    assert fetch("g", "p", "3") is None                                                   # over the bound: no evidence
    assert look.asked == [("g", "p", "1"), ("g", "p", "2")] and fetch.used == 2


def test_hk2_repackaged_inject_is_javax_evidence():
    # Jersey 2.x poms declare hk2's jakarta.inject 2.6.1, whose classes are in javax.inject
    assert pom_is_jakarta(_dep_pom("org.glassfish.hk2.external", "jakarta.inject", "2.6.1")) is False
    jersey2 = _dep_pom("org.glassfish.hk2.external", "jakarta.inject", "2.6.1").replace(
        "</dependencies>", "<dependency><groupId>jakarta.ws.rs</groupId><artifactId>jakarta.ws.rs-api</artifactId>"
        "<version>2.1.6</version></dependency></dependencies>")
    assert pom_is_jakarta(jersey2) is False


def _pom(g, a, v, body="", parent=None):
    p = (f"<parent><groupId>{parent[0]}</groupId><artifactId>{parent[1]}</artifactId><version>{parent[2]}</version>"
         "</parent>") if parent else ""
    return f"<project><modelVersion>4.0.0</modelVersion>{p}<groupId>{g}</groupId><artifactId>{a}</artifactId>" \
           f"<version>{v}</version>{body}</project>"


def _dm(g, a, v, extra=""):
    return (f"<dependencyManagement><dependencies><dependency><groupId>{g}</groupId><artifactId>{a}</artifactId>"
            f"<version>{v}</version>{extra}</dependency></dependencies></dependencyManagement>")


def test_a_parent_chain_the_bound_cut_resolves_nothing_even_with_the_bom_cached():
    from sbmig.build.repo_versions import BoundedPomFetch
    # the parent's parent manages servlet-api 4.0.4 (Maven: an inherited entry wins), the child imports a BOM with 5.0.0
    p2 = _pom("x", "p2", "1", _dm("jakarta.servlet", "jakarta.servlet-api", "4.0.4"))
    p1 = _pom("x", "p1", "1", "", ("x", "p2", "1"))
    bom = _pom("x", "bom", "1", _dm("jakarta.servlet", "jakarta.servlet-api", "5.0.0"))
    child = _pom("x", "lib", "1", _dm("x", "bom", "1", "<type>pom</type><scope>import</scope>")
                 + "<dependencies><dependency><groupId>jakarta.servlet</groupId><artifactId>jakarta.servlet-api"
                   "</artifactId></dependency></dependencies>", ("x", "p1", "1"))
    store = {("x", "p1", "1"): p1, ("x", "p2", "1"): p2, ("x", "bom", "1"): bom}

    class Look:
        def __init__(self, cached):
            self._poms = dict(cached)

        def pom_text(self, g, a, v):
            self._poms[(g, a, v)] = store.get((g, a, v))
            return self._poms[(g, a, v)]

    assert pom_is_jakarta(child, lambda g, a, v: store.get((g, a, v))) is False
    assert pom_is_jakarta(child, BoundedPomFetch(Look({("x", "bom", "1"): bom}), 1)) is None
    assert pom_is_jakarta(child, BoundedPomFetch(Look({}), 1)) is None
