"""v2.1z-fi: a system-scope dependency on the JDK's own `tools.jar`. `form_of` decides what counts, `strip` removes the
declarations from the poms byte for byte, `put_back` writes the portable form into the copy built as uploaded."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.analyze import jdk_tools_jar as jt
from sbmig.analyze.edges import system_dep_findings, system_dependencies
from sbmig.analyze.pom_parser import parse_poms
from sbmig.core.workspace import Workspace

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'
FIXED = "D:/dev/jdk1.7.0_80/lib/tools.jar"
COORDS = {"jdk.tools:jdk.tools", "com.sun:tools", "sun.jdk:tools"}


def dep(key: str = "jdk.tools:jdk.tools", path: str | None = FIXED, scope: str | None = "system",
        version: str | None = "1.7", extra: str = "") -> str:
    g, a = key.split(":")
    rows = [f"<groupId>{g}</groupId>", f"<artifactId>{a}</artifactId>"]
    rows += [f"<version>{version}</version>"] if version else []
    rows += [f"<scope>{scope}</scope>"] if scope else []
    rows += [f"<systemPath>{path}</systemPath>"] if path else []
    return "    <dependency>\n" + "".join(f"      {r}\n" for r in rows) + extra + "    </dependency>\n"


def deps(*items: str) -> str:
    return "  <dependencies>\n" + "".join(items) + "  </dependencies>\n"


def managed(*items: str) -> str:
    return "  <dependencyManagement>\n" + deps(*items) + "  </dependencyManagement>\n"


OTHER = dep("com.example:util", None, None, "1.0")


def pom(aid: str, body: str = "", parent: str = "", modules: tuple[str, ...] = (), packaging: str = "jar") -> str:
    up = (f"  <parent><groupId>com.example</groupId><artifactId>{parent}</artifactId><version>1</version></parent>\n"
          if parent else "")
    mods = "".join(f"<module>{m}</module>" for m in modules)
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<project {NS}>\n  <modelVersion>4.0.0</modelVersion>\n{up}'
            f"  <groupId>com.example</groupId>\n  <artifactId>{aid}</artifactId>\n  <version>1</version>\n"
            f"  <packaging>{packaging}</packaging>\n" + (f"  <modules>{mods}</modules>\n" if mods else "") + body
            + "</project>\n")


def tree(tmp_path: Path, files: dict[str, str | bytes]) -> Workspace:
    root = tmp_path / "proj"
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text if isinstance(text, bytes) else text.encode())
    return Workspace.from_input(root, tmp_path / "out", run_id="t-run")


def text(ws, rel: str = "pom.xml") -> str:
    return (Path(ws.root) / rel).read_bytes().decode()


# ------------------------------------------------------------------ what counts
@pytest.mark.parametrize("key, path, want", [
    ("jdk.tools:jdk.tools", "C:/x/tools.jar", "fixed"),              # the coordinates name the JDK
    ("com.sun:tools", "/opt/x/lib/tools.jar", "fixed"),
    ("sun.jdk:tools", "/opt/x/lib/TOOLS.JAR", "fixed"),
    ("com.example:t", "${java.home}/../lib/tools.jar", "portable"),  # java.home / JAVA_HOME
    ("com.example:t", "${env.JAVA_HOME}/lib/tools.jar", "portable"),
    ("com.example:t", "${JAVA_HOME}\\lib\\tools.jar", "portable"),
    ("com.example:t", "D:\\dev\\jdk1.7.0_80\\lib\\tools.jar", "fixed"),       # a folder name
    ("com.example:t", "/usr/lib/JRE8/lib/tools.jar", "fixed"),
    ("com.example:t", "/usr/lib/java-8/lib/tools.jar", "fixed"),
    ("com.example:t", "/opt/vendor/lib/tools.jar", ""),              # some other tools.jar
    ("com.example:t", "/opt/myjdk/lib/tools.jar", ""),               # `starts with`, not `contains`
    ("jdk.tools:jdk.tools", "/usr/lib/jdk8/lib/dt.jar", ""),
    ("jdk.tools:jdk.tools", "/usr/lib/jdk8/lib/my-tools.jar", ""),
    ("jdk.tools:jdk.tools", "${project.basedir}/lib/tools.jar", ""),  # into the project
    ("jdk.tools:jdk.tools", "${basedir}/jdk/tools.jar", ""),
    ("jdk.tools:jdk.tools", "${maven.multiModuleProjectDirectory}/jdk/tools.jar", ""),
    ("jdk.tools:jdk.tools", "${project.build.directory}/jdk/tools.jar", ""),
    ("jdk.tools:jdk.tools", "lib/jdk/tools.jar", ""),
    ("jdk.tools:jdk.tools", "../jdk/tools.jar", ""),
    ("jdk.tools:jdk.tools", None, ""),
])
def test_what_counts(key, path, want):
    assert jt.form_of(key, "system", path, COORDS) == want


def test_only_system_scope_counts():
    assert jt.form_of("jdk.tools:jdk.tools", "provided", FIXED, COORDS) == ""
    assert jt.form_of("jdk.tools:jdk.tools", None, FIXED, COORDS) == ""


# ------------------------------------------------------------------ strip
def test_only_the_element_goes(tmp_path, cfg):
    before = pom("a", deps(OTHER, "    <!-- the attach API -->\n", dep(), OTHER)).replace("\n", "\r\n")
    ws = tree(tmp_path, {"pom.xml": before})
    got = jt.strip(ws, cfg)
    assert [(r.pom, r.key, r.form) for r in got] == [("pom.xml", "jdk.tools:jdk.tools", "fixed")]
    assert text(ws) == before.replace(dep().replace("\n", "\r\n"), "")
    assert jt.journal(got) == {"event": "jdk_tools_jar", "removed": 1,
                               "poms": [{"pom": "pom.xml", "key": "jdk.tools:jdk.tools", "form": "fixed",
                                         "in": "dependencies"}]}
    assert "D:/" not in jt.followup(got) + jt.commit_message(got)


def test_a_ms949_pom_keeps_its_encoding(tmp_path, cfg):
    before = pom("a", "  <!-- 도구 -->\n" + deps(dep())).replace("UTF-8", "MS949").encode("cp949")
    ws = tree(tmp_path, {"pom.xml": before})
    assert len(jt.strip(ws, cfg)) == 1
    assert (Path(ws.root) / "pom.xml").read_bytes() == before.replace(dep().encode(), b"")


def test_an_element_that_shares_its_line(tmp_path, cfg):
    one = "".join(x.strip() for x in dep().splitlines())
    before = pom("a", f"<dependencies>{one}</dependencies>\n")
    ws = tree(tmp_path, {"pom.xml": before})
    assert len(jt.strip(ws, cfg)) == 1 and text(ws) == before.replace(one, "")


def test_path_and_coordinates_through_properties(tmp_path, cfg):
    props = "  <properties><tools.path>/usr/lib/jdk7/lib/tools.jar</tools.path><g>com.sun</g></properties>\n"
    ws = tree(tmp_path, {"pom.xml": pom("r", props, modules=("m",), packaging="pom"),
                         "m/pom.xml": pom("m", deps(dep("${g}:tools", "${tools.path}")), parent="r")})
    assert [(r.pom, r.key, r.form) for r in jt.strip(ws, cfg)] == [("m/pom.xml", "com.sun:tools", "fixed")]


def test_in_a_profile(tmp_path, cfg):
    prof = ("  <profiles>\n  <profile><id>none</id></profile>\n  <profile>\n  <id>dev</id>\n"
            "  <properties><jdk>D:/dev/jdk7</jdk></properties>\n" + deps(dep("com.sun:tools", "${jdk}/lib/tools.jar"))
            + "  </profile>\n  </profiles>\n")
    ws = tree(tmp_path, {"pom.xml": pom("a", prof)})
    got = jt.strip(ws, cfg)
    assert [(r.key, r.form, r.profile) for r in got] == [("com.sun:tools", "fixed", 1)] and "tools" not in text(ws)


def test_managed_entry_takes_the_scopeless_dependency_with_it(tmp_path, cfg):
    bare = dep(path=None, scope=None, version=None)
    ws = tree(tmp_path, {"pom.xml": pom("r", managed(dep(), OTHER), modules=("m", "n"), packaging="pom"),
                         "m/pom.xml": pom("m", deps(bare, OTHER), parent="r"),
                         "n/pom.xml": pom("n", deps(bare))})                     # not a child of r: not managed there
    got = jt.strip(ws, cfg)
    assert [(r.pom, r.managed) for r in got] == [("m/pom.xml", False), ("pom.xml", True)]
    assert "jdk.tools" in text(ws, "n/pom.xml") and "util" in text(ws, "m/pom.xml")


def test_a_nearer_management_entry_keeps_the_scopeless_dependency(tmp_path, cfg):
    bare = dep(path=None, scope=None, version=None)
    near = managed(dep(path=None, scope="provided"))
    ws = tree(tmp_path, {"pom.xml": pom("r", managed(dep()), modules=("m",), packaging="pom"),
                         "m/pom.xml": pom("m", near + deps(bare), parent="r")})
    assert [r.pom for r in jt.strip(ws, cfg)] == ["pom.xml"]
    assert text(ws, "m/pom.xml").count("jdk.tools</artifactId>") == 2


def test_a_bom_of_the_tree_counts_as_management(tmp_path, cfg):
    imp = managed("    <dependency><groupId>com.example</groupId><artifactId>bom</artifactId><version>1</version>"
                  "<type>pom</type><scope>import</scope></dependency>\n")
    ws = tree(tmp_path, {"pom.xml": pom("r", modules=("bom", "m"), packaging="pom"),
                         "bom/pom.xml": pom("bom", managed(dep()), packaging="pom"),
                         "m/pom.xml": pom("m", imp + deps(dep(path=None, scope=None, version=None)))})
    assert [r.pom for r in jt.strip(ws, cfg)] == ["bom/pom.xml", "m/pom.xml"]


@pytest.mark.parametrize("body", [
    deps(dep("com.example:t", "/opt/vendor/lib/tools.jar")),
    deps(dep(path="${project.basedir}/lib/tools.jar")),
    "  <properties><lib>${basedir}/jdk</lib></properties>\n" + deps(dep(path="${lib}/tools.jar")),
    "  <build><plugins><plugin><artifactId>maven-antrun-plugin</artifactId>\n"
    + deps(dep(path="${basedir}/jdk/tools.jar")) + "  </plugin></plugins></build>\n",
    "  <build><plugins><plugin><artifactId>x-plugin</artifactId><configuration>\n" + deps(dep())
    + "  </configuration></plugin></plugins></build>\n",
    "  <!--\n" + deps(dep()) + "  -->\n",
])
def test_not_touched(tmp_path, body, cfg):
    before = pom("a", body)
    ws = tree(tmp_path, {"pom.xml": before})
    assert jt.strip(ws, cfg) == [] and text(ws) == before


def test_an_absolute_path_into_the_project_is_the_projects_own(tmp_path, cfg):
    ws = tree(tmp_path, {"pom.xml": pom("a")})
    before = pom("a", deps(dep(path=f"{ws.root}/jdk/tools.jar")))
    (Path(ws.root) / "pom.xml").write_text(before, encoding="utf-8")
    assert jt.strip(ws, cfg) == [] and text(ws) == before


def test_switch_off_and_own_coordinates(tmp_path, cfg):
    before = pom("a", deps(dep("com.example:t", "/opt/x/tools.jar"), dep()))
    ws = tree(tmp_path, {"pom.xml": before})
    cfg = cfg.model_copy(deep=True)
    cfg.intake.drop_jdk_tools_jar = False
    assert jt.strip(ws, cfg) == [] and text(ws) == before
    cfg.intake.drop_jdk_tools_jar, cfg.intake.jdk_tools_jar_coordinates = True, ["com.example:t"]
    assert [r.key for r in jt.strip(ws, cfg)] == ["com.example:t", "jdk.tools:jdk.tools"]


def test_a_failed_write_puts_every_pom_back(tmp_path, monkeypatch, cfg):
    files = {"pom.xml": pom("r", deps(dep()), modules=("m",), packaging="pom"), "m/pom.xml": pom("m", deps(dep()))}
    ws = tree(tmp_path, files)
    real, calls = Path.write_bytes, []

    def write(self, data):
        calls.append(self)
        if len(calls) == 2:
            raise OSError("disk full")
        return real(self, data)
    monkeypatch.setattr(Path, "write_bytes", write)
    with pytest.raises(OSError):
        jt.strip(ws, cfg)
    assert {rel: text(ws, rel) for rel in files} == files


# ------------------------------------------------------------------ the dependencies of a plugin
def plugin(aid: str, body: str, before: str = "") -> str:
    """`before` puts the dependencies in front of the artifactId: the order of the elements is free."""
    return (f"  <plugin>\n{before}  <artifactId>{aid}</artifactId>\n{body}"
            "  <configuration><target><artifactId>no</artifactId></target></configuration>\n  </plugin>\n")


def build(plugins: str, managed_plugins: str = "") -> str:
    pm = f"  <pluginManagement><plugins>\n{managed_plugins}  </plugins></pluginManagement>\n" if managed_plugins else ""
    return f"  <build>\n{pm}  <plugins>\n{plugins}  </plugins>\n  </build>\n"


SUN = dep("com.sun:tools")
FOUR = build(plugin("other", deps(OTHER)) + plugin("maven-antrun-plugin", deps(SUN, OTHER))
             + plugin("maven-antrun-plugin", "", before=deps(SUN)), plugin("maven-antrun-plugin", deps(SUN)))


def test_in_the_four_places_of_a_plugin_and_back(tmp_path, cfg):
    prof = f"  <profiles><profile><id>p</id>\n{FOUR}  </profile></profiles>\n"
    before = pom("a", managed(dep(), OTHER) + deps(OTHER, dep(path=None, scope=None, version=None)) + FOUR + prof)
    ws = tree(tmp_path, {"pom.xml": before})
    got = jt.strip(ws, cfg)
    assert text(ws) == before.replace(SUN, "").replace(dep(), "").replace(dep(path=None, scope=None, version=None), "")
    assert sorted((r.managed, r.profile, r.plugin, r.nth) for r in got if r.plugin) == [
        (m, p, "maven-antrun-plugin", n) for m, p, n in ((False, -1, 0), (False, -1, 1), (False, 0, 0), (False, 0, 1),
                                                         (True, -1, 0), (True, 0, 0))]
    places = [p["in"] for p in jt.journal(got)["poms"]]
    assert {w: places.count(w) for w in places} == {"management": 1, "dependencies": 1, "plugin": 6}
    assert "`pom.xml` (jdk.tools:jdk.tools, com.sun:tools (plugin maven-antrun-plugin))" in jt.followup(got)

    def where(t: str) -> list[tuple]:
        s = jt._scan(t)
        return sorted((d.managed, d.profile, d.block, d.values["artifactId"], "systemPath" in d.values) for d in s.deps)
    assert jt.put_back(Path(ws.root), got) == 8 and where(text(ws)) == where(before)
    assert "D:/" not in text(ws) and text(ws).count(jt.PORTABLE_PATH) == 7


def test_a_managed_entry_says_nothing_about_a_plugins_dependency(tmp_path, cfg):
    bare = dep(path=None, scope=None)
    ws = tree(tmp_path, {"pom.xml": pom("a", managed(dep()) + build(plugin("x-plugin", deps(bare)))),
                         "b/pom.xml": pom("b", deps(dep("com.sun:tools", None, None, None))
                                          + build("", plugin("x-plugin", deps(SUN))))})
    assert [(r.pom, bool(r.plugin)) for r in jt.strip(ws, cfg)] == [("b/pom.xml", True), ("pom.xml", False)]
    assert bare in text(ws) and "tools" in text(ws, "b/pom.xml")


def test_put_back_finds_the_plugin_after_another_one_left_the_pom(tmp_path, cfg):
    gone = plugin("other", deps(OTHER))
    ws = tree(tmp_path, {"pom.xml": pom("a", build(gone + plugin("maven-antrun-plugin", deps(SUN))))})
    got = jt.strip(ws, cfg)
    (Path(ws.root) / "pom.xml").write_text(text(ws).replace(gone, ""), encoding="utf-8")
    assert jt.put_back(Path(ws.root), got) == 1 and jt.PORTABLE_PATH in text(ws)


# ------------------------------------------------------------------ put back
def test_put_back_writes_the_portable_form(tmp_path, cfg):
    prof = "  <profiles><profile><id>p</id>\n" + deps(dep("com.sun:tools")) + "  </profile></profiles>\n"
    before = pom("a", managed(dep()) + deps(OTHER, dep(path=None, scope=None, version=None)) + prof)
    ws = tree(tmp_path, {"pom.xml": before})
    got = jt.strip(ws, cfg)
    assert len(got) == 3 and jt.put_back(Path(ws.root), got) == 3
    now = {(d.managed, d.profile, d.values["artifactId"], d.values.get("systemPath")) for d in jt._scan(text(ws)).deps}
    assert now == {(True, -1, "jdk.tools", jt.PORTABLE_PATH), (False, -1, "util", None), (False, -1, "jdk.tools", None),
                   (False, 0, "tools", jt.PORTABLE_PATH)}
    assert "D:/" not in text(ws)


def test_put_back_skips_a_pom_that_is_gone(tmp_path):
    assert jt.put_back(tmp_path, [jt.Removed("x/pom.xml", "a:b", "fixed", element="<dependency/>")]) == 0


# ------------------------------------------------------------------ the analyzer's Nexus warning
def test_no_nexus_warning_for_the_jdks_jar(tmp_path, cfg):
    ws = tree(tmp_path, {"pom.xml": pom("a", deps(dep(), dep("com.vendor:crypto", "/opt/crypto.jar")))})
    found = system_dependencies(ws, parse_poms(ws)[0])
    lines, usage = system_dep_findings(found, cfg)
    assert len(lines) == 1 and "crypto" in lines[0] and usage is not None
    cfg = cfg.model_copy(deep=True)
    cfg.intake.drop_jdk_tools_jar = False
    assert system_dep_findings(found, cfg) == system_dep_findings(found) and len(system_dep_findings(found)[0]) == 2
