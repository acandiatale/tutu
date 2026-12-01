"""The version tidy's pom edits handed to real Maven (docs/INTERFACES.md "v2.1z-cq").

Small projects on `spring-boot-starter-parent:4.1.0` (configured as the company parent, so the parent chain facts
come from the real starter parent / Boot BOM poms of the local repository), offline. Each case: the tree builds
before the tidy, the capture is a real `help:effective-pom` of that tree, the plan is applied and the build decides
exactly as the engine does (all; then without `newer` + `unknown`; then without `older` too; else everything back).

(a) equal / older versions removed, the effective pom shows the managed versions; (b) a newer version the code does
not need: removed; (c) a newer version the code needs: the `newer` class is put back; (d) a `<dependencies>`
version and an own `<dependencyManagement>` entry for the same g:a; (e) multi-module, the parent pom manages a
library for its children; (f) Jackson 2 and Jackson 3 coordinates; (g) an older version the code needs: the
`older` class is put back, the `same` removals stay.

Skipped with a reason when Maven, a JDK 21 or a needed artifact of the local repository is missing."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from sbmig.build import boot_bom, parent_chain
from sbmig.build import mvn as mvnmod
from sbmig.build.boot_bom import load_boot_bom_facts as REAL_BOOT_FACTS
from sbmig.build.effective import AFTER_RESTRUCTURE_FILE, effective_pom_provider
from sbmig.build.parent_chain import load_parent_chain_facts as REAL_CHAIN_FACTS
from sbmig.core.config import load_config
from sbmig.restructure.pom_editor import PomEditor
from sbmig.restructure.version_tidy import apply_version_tidy, plan_version_tidy

from .helpers import HEAD, dep, make_ws

pytestmark = pytest.mark.integration

BOOT = "4.1.0"
DEFAULT_JDK21 = "/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-21.0.1/Contents/Home"
PARENT = ("    <parent>\n        <groupId>org.springframework.boot</groupId>\n"
          f"        <artifactId>spring-boot-starter-parent</artifactId>\n        <version>{BOOT}</version>\n"
          "        <relativePath/>\n    </parent>\n")
LANG = "org.apache.commons:commons-lang3"
GUAVA = "com.google.guava:guava"
J2 = "com.fasterxml.jackson.core:jackson-databind"
J3 = "tools.jackson.core:jackson-databind"
NEEDED = [f"org/springframework/boot/spring-boot-starter-parent/{BOOT}",
          f"org/springframework/boot/spring-boot-dependencies/{BOOT}",
          "org/apache/maven/plugins/maven-help-plugin/3.5.1",
          "org/apache/commons/commons-lang3/3.20.0", "org/apache/commons/commons-lang3/3.12.0",
          "com/google/guava/guava/19.0", "com/google/guava/guava/33.4.8-jre",
          "com/fasterxml/jackson/core/jackson-databind/2.13.5", "com/fasterxml/jackson/core/jackson-databind/2.21.4",
          "tools/jackson/core/jackson-databind/3.1.4", "tools/jackson/core/jackson-databind/3.1.7"]


def _jdk21() -> str | None:
    for home in (os.environ.get("JAVA21_HOME", ""), os.environ.get("SBMIG_TEST_JAVA21_HOME", ""), DEFAULT_JDK21):
        java = Path(home.strip()) / "bin" / "java" if home.strip() else None
        if java is None or not java.is_file():
            continue
        cp = subprocess.run([str(java), "-version"], capture_output=True, text=True, timeout=60, check=False)
        if re.search(r'version "21[."]', cp.stderr + cp.stdout):
            return home.strip()
    return None


@pytest.fixture(scope="module")
def base_cfg():
    if shutil.which("mvn") is None:
        pytest.skip("Maven (mvn) is not on PATH")
    jdk = _jdk21()
    if jdk is None:
        pytest.skip("no JDK 21 (set JAVA21_HOME)")
    cfg = load_config(overrides={
        "artifacts": {"parent": {"group_id": "org.springframework.boot", "artifact_id": "spring-boot-starter-parent",
                                 "version": BOOT}},
        "build": {"mvn": "mvn", "java_home": jdk, "offline": True}})
    ok, detail = mvnmod.maven_available(cfg)
    if not ok:
        pytest.skip(f"Maven does not start: {detail}")
    repo = mvnmod.local_repo_path(cfg)
    missing = [n for n in NEEDED if not (repo / n).is_dir()]
    if missing:
        pytest.skip(f"the local repository {repo} lacks {', '.join(missing)}")
    return cfg


@pytest.fixture()
def cfg(base_cfg, monkeypatch):
    # the suite's conftest hides the real facts; this test reads the real starter parent and Boot BOM
    monkeypatch.setattr(parent_chain, "load_parent_chain_facts", REAL_CHAIN_FACTS)
    monkeypatch.setattr(boot_bom, "load_boot_bom_facts", REAL_BOOT_FACTS)
    facts = REAL_CHAIN_FACTS(base_cfg)
    if facts.empty or LANG not in facts.managed:
        pytest.skip(f"parent chain facts of the starter parent unavailable: {'; '.join(facts.sources)}")
    return base_cfg


def _pom(aid: str, body: str, *, packaging: str = "jar", parent: str = PARENT) -> str:
    return (HEAD + parent + f"    <groupId>com.example</groupId>\n    <artifactId>{aid}</artifactId>\n"
            f"    <version>1.0.0</version>\n    <packaging>{packaging}</packaging>\n" + body + "</project>\n")


def _deps(*items: str) -> str:
    return "    <dependencies>\n" + "".join(items) + "    </dependencies>\n"


def _mgmt(*items: str) -> str:
    return "    <dependencyManagement>\n        <dependencies>\n" + "".join(items) \
        + "        </dependencies>\n    </dependencyManagement>\n"


def _java(cls: str, imports: str, body: str, pkg: str = "com.example.app") -> tuple[str, str]:
    return (f"src/main/java/{pkg.replace('.', '/')}/{cls}.java",
            f"package {pkg};\n\n{imports}\n\npublic class {cls} {{\n{body}\n}}\n")


def _build(cfg, ws) -> tuple[bool, str]:
    # `clean` matters: without it maven-compiler-plugin 3.15 keeps classes compiled against the old classpath
    cmd = mvnmod.with_project_mvn(cfg, mvnmod.base_command(cfg) + ["-q", "-B", "-Dmaven.test.skip=true", "clean", "package"],
                                  ws.root, top=ws.root)
    cp = subprocess.run(cmd, cwd=str(ws.root), check=False, env=mvnmod.mvn_env(cfg), capture_output=True,
                        timeout=600, stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    return cp.returncode == 0, (cp.stdout + cp.stderr)[-3000:]


def _capture(cfg, ws) -> dict:
    data = effective_pom_provider(ws, cfg, name=AFTER_RESTRUCTURE_FILE)()     # drops the previous capture first
    assert data is not None and data.get("by_module")
    return data


def _snapshot(ws) -> dict[str, bytes]:
    return {p: ws.abs(p).read_bytes() for p in ws.pom_files()}


def _restore(ws, snap: dict[str, bytes]) -> None:
    for p, raw in snap.items():
        ws.abs(p).write_bytes(raw)


def _run(cfg, files: dict[str, str], tmp_path: Path, name: str):
    """Build the tree, capture it, plan, and let the builds decide as the engine does.
    Returns (ws, plan, applied relations or None when everything was put back, the snapshot)."""
    ws = make_ws(tmp_path, files, name)
    ok, log = _build(cfg, ws)
    assert ok, f"the tree before the tidy must build:\n{log}"
    plan = plan_version_tidy(ws, cfg, _capture(cfg, ws), mode="any")
    assert not plan.skipped, plan.notes
    snap = _snapshot(ws)
    for rels in (("same", "older", "newer", "unknown"), ("same", "older"), ("same",)):
        _restore(ws, snap)
        apply_version_tidy(ws, plan, relations=rels)
        ok, log = _build(cfg, ws)
        if ok:
            return ws, plan, rels, snap
    _restore(ws, snap)
    return ws, plan, None, snap


def _deps_of(ws, pom: str = "pom.xml", managed: bool = False) -> dict[str, str | None]:
    ed = PomEditor(ws.abs(pom))
    return {ed.gav_of(e).key: ed.gav_of(e).version for e in ed.dependency_elements(managed)}


def _rel(plan) -> dict[tuple[str, str, str], str]:
    return {(r.pom, r.kind, r.key): r.relation for r in plan.rows}


def test_a_equal_and_older_versions_are_removed_and_the_managed_ones_resolve(cfg, tmp_path: Path):
    files = dict([_java("App", "import org.apache.commons.lang3.StringUtils;\nimport com.fasterxml.jackson.databind.ObjectMapper;",
                        "    public static String f() { return StringUtils.capitalize(new ObjectMapper().getClass().getName()); }")])
    files["pom.xml"] = _pom("app", _deps(dep("org.apache.commons", "commons-lang3", "3.20.0"),
                                          dep("com.fasterxml.jackson.core", "jackson-databind", "2.13.5")))
    ws, plan, rels, _snap = _run(cfg, files, tmp_path, "a")
    assert _rel(plan) == {("pom.xml", "dependency", LANG): "same", ("pom.xml", "dependency", J2): "older"}
    assert rels == ("same", "older", "newer", "unknown")
    assert _deps_of(ws) == {LANG: None, J2: None}
    direct = _capture(cfg, ws)["by_module"]["com.example:app"]["direct"]
    managed = {r.key: r.managed for r in plan.rows}
    assert direct[LANG] == managed[LANG] == "3.20.0"
    assert direct[J2] == managed[J2]                                     # Boot's Jackson 2 line


def test_b_a_newer_version_the_code_does_not_need_is_removed(cfg, tmp_path: Path):
    files = dict([_java("App", "import tools.jackson.databind.json.JsonMapper;",
                        "    public static Object f() { return JsonMapper.builder().build(); }")])
    files["pom.xml"] = _pom("app", _deps(dep("tools.jackson.core", "jackson-databind", "3.1.7")))
    ws, plan, rels, _snap = _run(cfg, files, tmp_path, "b")
    assert _rel(plan) == {("pom.xml", "dependency", J3): "newer"}
    assert rels == ("same", "older", "newer", "unknown")
    assert _deps_of(ws) == {J3: None}
    assert _capture(cfg, ws)["by_module"]["com.example:app"]["direct"][J3] == "3.1.4"


def _guava_project(own_managed: str, explicit: str, code: tuple[str, str]) -> dict[str, str]:
    """A root pom managing guava itself (nobody else does) and a module declaring another guava version."""
    root = _pom("root", "    <modules>\n        <module>lib</module>\n    </modules>\n"
                + _mgmt(dep("com.google.guava", "guava", own_managed)), packaging="pom")
    child_parent = ("    <parent>\n        <groupId>com.example</groupId>\n        <artifactId>root</artifactId>\n"
                    "        <version>1.0.0</version>\n    </parent>\n")
    child = _pom("lib", _deps(dep("com.google.guava", "guava", explicit),
                              dep("org.apache.commons", "commons-lang3", "3.20.0")), parent=child_parent)
    return {"pom.xml": root, "lib/pom.xml": child, f"lib/{code[0]}": code[1]}


def test_c_a_newer_version_the_code_needs_is_put_back(cfg, tmp_path: Path):
    code = _java("App", "import com.google.common.base.Strings;",
                 '    public static String f() { return Strings.lenientFormat("%s", 1); }')   # Guava 25+
    ws, plan, rels, snap = _run(cfg, _guava_project("19.0", "33.4.8-jre", code), tmp_path, "c")
    assert _rel(plan) == {("lib/pom.xml", "dependency", GUAVA): "newer", ("lib/pom.xml", "dependency", LANG): "same"}
    assert rels == ("same", "older")
    deps = _deps_of(ws, "lib/pom.xml")
    assert deps == {GUAVA: "33.4.8-jre", LANG: None}
    assert ws.abs("lib/pom.xml").read_bytes().count(b"<version>33.4.8-jre</version>") == 1
    assert ws.abs("pom.xml").read_bytes() == snap["pom.xml"]             # the project's own management stays


def test_g_an_older_version_the_code_needs_is_put_back_and_same_stays_removed(cfg, tmp_path: Path):
    code = _java("App", "import com.google.common.base.Objects;",
                 "    public String toString() { return Objects.toStringHelper(this).toString(); }")  # gone in 21
    ws, plan, rels, _snap = _run(cfg, _guava_project("33.4.8-jre", "19.0", code), tmp_path, "g")
    assert _rel(plan) == {("lib/pom.xml", "dependency", GUAVA): "older", ("lib/pom.xml", "dependency", LANG): "same"}
    assert rels == ("same",)
    assert _deps_of(ws, "lib/pom.xml") == {GUAVA: "19.0", LANG: None}
    assert ws.abs("lib/pom.xml").read_bytes().count(b"<version>19.0</version>") == 1


def test_d_dependency_version_and_own_management_entry_for_the_same_library(cfg, tmp_path: Path):
    files = dict([_java("App", "import org.apache.commons.lang3.StringUtils;",
                        '    public static String f() { return StringUtils.trim(" x "); }')])
    files["pom.xml"] = _pom("app", "    <properties>\n        <lang.version>3.12.0</lang.version>\n    </properties>\n"
                            + _mgmt(dep("org.apache.commons", "commons-lang3", "${lang.version}"))
                            + _deps(dep("org.apache.commons", "commons-lang3", "3.12.0")))
    ws, plan, rels, _snap = _run(cfg, files, tmp_path, "d")
    rows = {(r.kind, r.key): r for r in plan.rows}
    m, d = rows[("management", LANG)], rows[("dependency", LANG)]
    assert (m.version, m.managed, m.relation) == ("3.12.0", "3.20.0", "older")
    assert (d.managed, d.relation) == ("3.20.0", "older")                # its provider entry goes too (probe p11)
    assert rows[("property", "lang.version")].relation == "older"        # dead once the entry is gone
    assert rels == ("same", "older", "newer", "unknown")
    text = ws.abs("pom.xml").read_text()
    assert "dependencyManagement" not in text and "lang.version" not in text and "3.12.0" not in text
    assert _capture(cfg, ws)["by_module"]["com.example:app"]["direct"][LANG] == "3.20.0"


def test_e_multi_module_parent_manages_a_library_for_its_children(cfg, tmp_path: Path):
    code = _java("App", "import com.google.common.collect.ImmutableList;\nimport org.apache.commons.lang3.StringUtils;",
                 "    public static Object f() { return ImmutableList.of(StringUtils.EMPTY); }")
    files = _guava_project("33.4.8-jre", "33.4.8-jre", code)
    ws, plan, rels, _snap = _run(cfg, files, tmp_path, "e")
    assert _rel(plan) == {("lib/pom.xml", "dependency", GUAVA): "same", ("lib/pom.xml", "dependency", LANG): "same"}
    assert rels == ("same", "older", "newer", "unknown")
    assert _deps_of(ws, "lib/pom.xml") == {GUAVA: None, LANG: None}
    assert _deps_of(ws, managed=True) == {GUAVA: "33.4.8-jre"}           # the parent's own management stays
    direct = _capture(cfg, ws)["by_module"]["com.example:lib"]["direct"]
    assert (direct[GUAVA], direct[LANG]) == ("33.4.8-jre", "3.20.0")


def test_f_jackson_2_and_jackson_3_lose_their_versions(cfg, tmp_path: Path):
    files = dict([_java("App", "import com.fasterxml.jackson.databind.ObjectMapper;\nimport tools.jackson.databind.json.JsonMapper;",
                        "    public static Object[] f() { return new Object[] {new ObjectMapper(), JsonMapper.builder().build()}; }")])
    files["pom.xml"] = _pom("app", _deps(dep("com.fasterxml.jackson.core", "jackson-databind", "2.13.5"),
                                          dep("tools.jackson.core", "jackson-databind", "3.1.7")))
    ws, plan, rels, _snap = _run(cfg, files, tmp_path, "f")
    assert _rel(plan) == {("pom.xml", "dependency", J2): "older", ("pom.xml", "dependency", J3): "newer"}
    assert rels == ("same", "older", "newer", "unknown")
    assert _deps_of(ws) == {J2: None, J3: None}
    direct = _capture(cfg, ws)["by_module"]["com.example:app"]["direct"]
    assert direct[J3] == "3.1.4" and direct[J2].startswith("2.21.")


# ---------------------------------------------------------------------------------------------------- review probes
CHILD_PARENT = ("    <parent>\n        <groupId>com.example</groupId>\n        <artifactId>root</artifactId>\n"
                "        <version>1.0.0</version>\n    </parent>\n")


def _mvn(cfg, ws, *goals: str) -> tuple[int, str]:
    cmd = mvnmod.with_project_mvn(cfg, mvnmod.base_command(cfg) + ["-B", *goals], ws.root, top=ws.root)
    cp = subprocess.run(cmd, cwd=str(ws.root), check=False, env=mvnmod.mvn_env(cfg), capture_output=True,
                        timeout=600, stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    return cp.returncode, cp.stdout + cp.stderr


def _deplist(cfg, ws) -> list[str]:
    """`dependency:list` of every module: `<module dir>: g:a:type:version:scope` lines."""
    code, out = _mvn(cfg, ws, "-q", "dependency:list", "-DoutputFile=deps.txt", "-DappendOutput=true")
    assert code == 0, out[-2000:]
    lines = []
    for f in sorted(ws.root.rglob("deps.txt")):
        for ln in f.read_text().splitlines():
            ln = ln.strip()
            if ln and ":" in ln and not ln.startswith("The following"):
                lines.append(f"{f.parent.name}: {ln.split(' -- ')[0]}")
        f.unlink()
    return sorted(lines)


def _rows_hold(cfg, ws, plan) -> None:
    """After the tidy, Maven resolves what every dependency / management row says.
    A management row is checked through the capture's management map only when no other entry of the same g:a
    (a test-jar twin) exists: that map is keyed by g:a, first entry wins."""
    by = _capture(cfg, ws)["by_module"]
    for r in plan.rows:
        aid = PomEditor(ws.abs(r.pom)).artifact_id()
        if r.kind == "dependency":
            assert by[f"com.example:{aid}"]["direct"][r.key] == r.managed, r
        elif r.kind == "management" and not PomEditor(ws.abs(r.pom)).has_managed_dependency(*r.key.split(":")):
            assert by[f"com.example:{aid}"]["managed"].get(r.key) == r.managed, r


def _tidy_all(cfg, tmp_path: Path, files: dict[str, str], name: str):
    """Build, list, plan, apply everything, build again; returns (ws, plan, before, after)."""
    ws = make_ws(tmp_path, files, name)
    ok, log = _build(cfg, ws)
    assert ok, log
    before = _deplist(cfg, ws)
    plan = plan_version_tidy(ws, cfg, _capture(cfg, ws), mode="any")
    assert not plan.skipped, plan.notes
    apply_version_tidy(ws, plan)
    ok, log = _build(cfg, ws)
    assert ok, log
    return ws, plan, before, _deplist(cfg, ws)


def test_p1_management_entries_with_scope_or_exclusions_stay(cfg, tmp_path: Path):
    excl = ("            <exclusions>\n                <exclusion>\n"
            "                    <groupId>com.fasterxml.jackson.core</groupId>\n"
            "                    <artifactId>jackson-annotations</artifactId>\n                </exclusion>\n"
            "            </exclusions>\n")
    root = _pom("root", "    <modules>\n        <module>lib</module>\n    </modules>\n"
                + _mgmt(dep("org.apache.commons", "commons-lang3", "3.12.0", scope="provided"),
                        dep("com.fasterxml.jackson.core", "jackson-databind", "2.13.5", extra=excl)), packaging="pom")
    code = _java("App", "import org.apache.commons.lang3.StringUtils;", "    static String f() { return StringUtils.EMPTY; }")
    child = _pom("lib", _deps(dep("org.apache.commons", "commons-lang3"),
                              dep("com.fasterxml.jackson.core", "jackson-databind")), parent=CHILD_PARENT)
    _ws, plan, before, after = _tidy_all(cfg, tmp_path, {"pom.xml": root, "lib/pom.xml": child,
                                                        f"lib/{code[0]}": code[1]}, "p1")
    assert plan.empty
    assert sum("also carries" in n for n in plan.notes) == 2, plan.notes
    assert after == before
    assert any("commons-lang3:jar:3.12.0:provided" in ln for ln in after)
    assert not any("jackson-annotations" in ln for ln in after)


def test_p5_an_own_bom_import_leaves_the_own_entries(cfg, tmp_path: Path):
    imp = ("        <dependency>\n            <groupId>com.fasterxml.jackson</groupId>\n"
           "            <artifactId>jackson-bom</artifactId>\n            <version>2.13.5</version>\n"
           "            <type>pom</type>\n            <scope>import</scope>\n        </dependency>\n")
    body = _mgmt(imp, dep("com.fasterxml.jackson.core", "jackson-databind", "2.13.5")) + _deps(
        dep("com.fasterxml.jackson.core", "jackson-databind", "2.13.5"),
        dep("com.fasterxml.jackson.core", "jackson-core", "2.13.5"))
    code = _java("App", "", "    static int f() { return 1; }")
    ws, plan, before, after = _tidy_all(cfg, tmp_path, {"pom.xml": _pom("app", body), code[0]: code[1]}, "p5")
    assert {(r.kind, r.key, r.managed, r.relation) for r in plan.rows} == {
        ("dependency", J2, "2.13.5", "same"), ("dependency", "com.fasterxml.jackson.core:jackson-core", "2.13.5", "same")}
    assert any("jackson-databind" in n and "jackson-bom" in n for n in plan.notes), plan.notes
    assert after == before
    _rows_hold(cfg, ws, plan)


def test_p8_a_dependency_held_by_an_override_property_says_the_version_it_gets(cfg, tmp_path: Path):
    body = ("    <properties>\n        <h2.version>2.5.252</h2.version>\n    </properties>\n"
            + _deps(dep("com.h2database", "h2", "${h2.version}", scope="runtime")))
    code = _java("App", "", "    static int f() { return 1; }")
    ws, plan, _before, after = _tidy_all(cfg, tmp_path, {"pom.xml": _pom("app", body), code[0]: code[1]}, "p8")
    rows = {(r.kind, r.key): r for r in plan.rows}
    d, pr = rows[("dependency", "com.h2database:h2")], rows[("property", "h2.version")]
    assert (d.version, d.managed, d.relation) == ("2.5.252", "2.4.240", "newer")
    assert (pr.version, pr.managed, pr.relation) == ("2.5.252", "2.4.240", "newer")
    assert any("h2:jar:2.4.240:runtime" in ln for ln in after), after
    _rows_hold(cfg, ws, plan)


def test_p9_the_test_jar_twin_of_a_management_entry_stays(cfg, tmp_path: Path):
    tj = ("        <dependency>\n            <groupId>org.apache.commons</groupId>\n"
          "            <artifactId>commons-lang3</artifactId>\n            <version>3.12.0</version>\n"
          "            <type>test-jar</type>\n        </dependency>\n")
    body = _mgmt(tj, dep("org.apache.commons", "commons-lang3", "3.12.0")) + _deps(dep("org.apache.commons", "commons-lang3"))
    code = _java("App", "", "    static int f() { return 1; }")
    ws, plan, _before, after = _tidy_all(cfg, tmp_path, {"pom.xml": _pom("app", body), code[0]: code[1]}, "p9")
    assert [(r.kind, r.key, r.version, r.managed, r.relation) for r in plan.rows] == [
        ("management", LANG, "3.12.0", "3.20.0", "older")]
    ed = PomEditor(ws.abs("pom.xml"))
    assert [(g.type, g.version) for g in ed.managed_dependencies()] == [("test-jar", "3.12.0")]
    assert any("commons-lang3:jar:3.20.0:compile" in ln for ln in after), after
    _rows_hold(cfg, ws, plan)


def test_p3_a_dependency_named_by_a_processor_path_keeps_its_version(cfg, tmp_path: Path):
    body = _deps(dep("org.projectlombok", "lombok", "1.18.30", scope="provided")) + (
        "    <build>\n        <plugins>\n            <plugin>\n"
        "                <groupId>org.apache.maven.plugins</groupId>\n"
        "                <artifactId>maven-compiler-plugin</artifactId>\n                <configuration>\n"
        "                    <annotationProcessorPaths>\n                        <path>\n"
        "                            <groupId>org.projectlombok</groupId>\n"
        "                            <artifactId>lombok</artifactId>\n"
        "                            <version>1.18.30</version>\n                        </path>\n"
        "                    </annotationProcessorPaths>\n                </configuration>\n"
        "                <dependencies>\n" + dep("org.apache.commons", "commons-lang3", "3.12.0")
        + "                </dependencies>\n            </plugin>\n        </plugins>\n    </build>\n")
    code = _java("App", "", "    static int f() { return 1; }")
    _ws, plan, before, after = _tidy_all(cfg, tmp_path, {"pom.xml": _pom("app", body), code[0]: code[1]}, "p3")
    assert plan.empty
    assert any("lombok" in n and "plugin" in n for n in plan.notes), plan.notes
    assert after == before


def test_p4_profiles_duplicates_and_a_property_used_elsewhere(cfg, tmp_path: Path):
    body = ("    <description>uses ${shared.version}</description>\n"
            "    <properties>\n        <shared.version>3.20.0</shared.version>\n    </properties>\n"
            + _deps(dep("org.apache.commons", "commons-lang3", "${shared.version}"),
                    dep("com.fasterxml.jackson.core", "jackson-core", "2.13.5"),
                    dep("com.fasterxml.jackson.core", "jackson-core", "2.13.5"))
            + "    <profiles>\n        <profile>\n            <id>extra</id>\n            <dependencies>\n"
            + dep("com.fasterxml.jackson.core", "jackson-annotations", "2.13.5")
            + dep("org.apache.commons", "commons-lang3", "3.12.0")
            + "            </dependencies>\n        </profile>\n    </profiles>\n")
    code = _java("App", "", "    static int f() { return 1; }")
    ws, plan, _before, _after = _tidy_all(cfg, tmp_path, {"pom.xml": _pom("app", body), code[0]: code[1]}, "p4")
    assert {(r.kind, r.key, r.relation) for r in plan.rows} == {
        ("dependency", LANG, "same"), ("dependency", "com.fasterxml.jackson.core:jackson-core", "older")}
    assert len(plan.rows) == 3                                          # both jackson-core declarations
    text = ws.abs("pom.xml").read_text()
    profile = text.split("<profiles>", 1)[1]
    assert profile.count("<version>") == 2                              # the profile is untouched
    assert "<shared.version>3.20.0</shared.version>" in text             # still used by <description>
    code_, out = _mvn(cfg, ws, "-q", "-Pextra", "-Dmaven.test.skip=true", "clean", "package")
    assert code_ == 0, out[-2000:]
    _rows_hold(cfg, ws, plan)



def _resolved(lines: list[str], ga: str) -> list[str]:
    g, a = ga.split(":")
    return [ln.split(": ", 1)[1].split(":")[3] for ln in lines if f"{g}:{a}:" in ln]


def test_p11_a_dependency_and_its_own_entry_both_removed(cfg, tmp_path: Path):
    body = _mgmt(dep("org.apache.commons", "commons-lang3", "3.12.0")) + _deps(dep("org.apache.commons", "commons-lang3", "3.12.0"))
    code = _java("App", "import org.apache.commons.lang3.StringUtils;", '    static String f() { return StringUtils.trim(" x "); }')
    ws, plan, _before, after = _tidy_all(cfg, tmp_path, {"pom.xml": _pom("app", body), code[0]: code[1]}, "p11")
    assert {(r.kind, r.version, r.managed, r.relation) for r in plan.rows} == {
        ("management", "3.12.0", "3.20.0", "older"), ("dependency", "3.12.0", "3.20.0", "older")}
    assert _resolved(after, LANG) == ["3.20.0"]
    _rows_hold(cfg, ws, plan)


def test_p10_an_override_through_another_property(cfg, tmp_path: Path):
    body = ("    <properties>\n        <my.h2>2.5.252</my.h2>\n        <h2.version>${my.h2}</h2.version>\n"
            "    </properties>\n" + _deps(dep("com.h2database", "h2", "${h2.version}", scope="runtime")))
    code = _java("App", "", "    static int f() { return 1; }")
    ws, plan, before, after = _tidy_all(cfg, tmp_path, {"pom.xml": _pom("app", body), code[0]: code[1]}, "p10")
    assert {(r.kind, r.key, r.version, r.managed, r.relation) for r in plan.rows} == {
        ("dependency", "com.h2database:h2", "2.5.252", "2.4.240", "newer"),
        ("property", "h2.version", "2.5.252", "2.4.240", "newer"),
        ("property", "my.h2", "2.5.252", "", "newer")}
    assert _resolved(before, "com.h2database:h2") == ["2.5.252"]
    assert _resolved(after, "com.h2database:h2") == ["2.4.240"]
    assert "my.h2" not in ws.abs("pom.xml").read_text()
    _rows_hold(cfg, ws, plan)
