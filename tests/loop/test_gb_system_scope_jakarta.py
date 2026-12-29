"""A javax-era library a pom reads from a jar file (`<scope>system</scope>` + `<systemPath>`): the zero-LLM swap
`sbmig-jakarta` makes it a dependency on the repository's Jakarta build, the file stays in the tree and is named in the
hand-over, and the LLM is told that the version of such a declaration is only a label
(docs/INTERFACES.md "v2.1z-gb")."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from sbmig.build import parse_maven_log
from sbmig.build.jakarta_discovery import JakartaBuild
from sbmig.core.models import GAV, ErrorCluster, JarCoordinate, Phase
from sbmig.core.workspace import Workspace
from sbmig.loop import jakarta_place
from sbmig.loop.fixloop import SBMIG_JAKARTA_SOURCE
from sbmig.report.i18n import tr_line
from sbmig.restructure.pom_editor import PomEditor
from sbmig.restructure.system_jars import bundled_jar_followup, wire_bundled_jar

from .fakes import FakeFixer, bad_build, journal_events, make_profile, ok_build
from .test_jakarta_place import dep, pom
from .test_library_wildcard import NEW, FortyCopies
from .test_v21z_jakarta import FOO, HDR, OWNER, SERVLET, X1_BLOCK, jar_with, make_loop, subjects

LIB = "src/main/webapp/WEB-INF/lib"
JAR = f"{LIB}/ex-sso-client-1.0.0.jar"
OLD = "com.example.local:ex-sso-client"
CLS = "com.example.sso.SsoClient"


class InTree:
    """The real locator's answer for a jar inside the project: the file, and no coordinates."""

    def owner_fqcn(self, e):
        return CLS

    def type_mismatch(self, e):
        return None, None

    def locate_class(self, ws, cfg, fqcn, module=None):
        return SimpleNamespace(artifact=None, jar=str(ws.abs(JAR)), in_project=True, fqcn=fqcn)

    def locate_type_owner(self, ws, cfg, error, module=None):
        return self.locate_class(ws, cfg, CLS)


class Lookup(FortyCopies):
    """The Jakarta build is under another group id and holds the class the project uses."""

    def jar_bytes(self, g, a, v, classifier=None, *, max_bytes=0):
        return jar_with(CLS) if g == "com.example.sso" else None


class Nothing(Lookup):
    """No Jakarta build anywhere."""

    def versions(self, g, a):
        return ["1.0.0"] if f"{g}:{a}" == OLD else []

    def _fetch(self, url, credentials=None, base=None):
        return None


def system(path: str = "${project.basedir}/" + JAR, version: str = "1.0.0") -> str:
    return dep(OLD, version, f"<scope>system</scope><systemPath>{path}</systemPath>")


def workspace(tmp_path, root: str, **more: str) -> Workspace:
    src = tmp_path / "src" / "demo"
    servlet = SERVLET.replace(OWNER, CLS).replace("GridExporter", "SsoClient")
    for name, data in {"pom.xml": root, FOO: servlet, **more}.items():
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_text(data, encoding="utf-8")
    (src / JAR).parent.mkdir(parents=True, exist_ok=True)
    (src / JAR).write_bytes(jar_with(CLS))
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-run")
    ws.git_init()
    return ws


def build(fixed=lambda text: "com.example.sso<" in text and "systemPath" not in text):
    """Maven reads the file as long as a `systemPath` is there, whatever the version says."""
    def fn(ws, call):
        if fixed(ws.read("pom.xml")):
            return ok_build()
        return bad_build(*parse_maven_log(HDR + X1_BLOCK.format(root=ws.root) + "[INFO] BUILD FAILURE\n", ws.root))
    return fn


def run(cfg, ws, *, fixed=None, lookup=None, profile=None, rounds: int = 4):
    fixer = FakeFixer()
    loop = make_loop(cfg, ws, build(fixed) if fixed else build(), fixer, locator=InTree(), lookup=lookup or Lookup(),
                     profile=profile)
    return loop, fixer, loop.run(Phase.VERIFY, "package", rounds)


def wired(cfg, ws, **coords):
    """The declaration `sbmig-bundled` / the restructure writes for a jar no pom declared."""
    jar = JarCoordinate(path=JAR, provides=[CLS.rsplit(".", 1)[0]], **coords)
    wire_bundled_jar(ws, cfg, module_pom="pom.xml", jar=jar, repository_has=False)
    ws._git("add", "-A")
    ws._git("commit", "-qm", "wire")
    prof = make_profile()
    prof.bundled_jars = [jar]
    return prof


def moved(loop) -> list[str]:
    return [f for f in loop.followups if "is no longer on the build path" in f]


def test_an_as_uploaded_declaration_becomes_a_repository_dependency(cfg, tmp_path):
    ws = workspace(tmp_path, pom(deps=system()))
    before = ws.abs(JAR).read_bytes()
    loop, fixer, pr = run(cfg, ws)
    assert pr.ok and fixer.script_calls == []
    [a] = pr.attempts
    assert a.source == SBMIG_JAKARTA_SOURCE and any("the file stays in the tree" in n for n in a.notes)
    text = ws.read("pom.xml")
    assert dep(NEW, "2.0.0") in text and "system" not in text
    assert ws.abs(JAR).read_bytes() == before                      # the file is never deleted or moved
    [line] = moved(loop)
    assert f"`{JAR}`" in line and f"`{NEW}:2.0.0`" in line and "remove the file" in line
    [jt] = [e for e in journal_events(ws) if e["event"] == "jakarta_try"]
    assert jt["plan"][0]["system_path"] == JAR and jt["plan"][0]["from"] == OLD
    assert tr_line("ko", line) != line and "지워 주세요" in tr_line("ko", line)


@pytest.mark.parametrize("coords", [
    {}, {"group_id": "com.example.sys", "artifact_id": "ex-sso-client", "version": "1.0.0", "source": "name_table"}])
def test_the_declaration_sbmig_wired_is_replaced_and_not_wired_again(cfg, tmp_path, coords):
    ws = workspace(tmp_path, pom())
    prof = wired(cfg, ws, **coords)
    copy = "lib/ex-sso-client-1.0.0.jar"
    assert "systemPath" in ws.read("pom.xml") and ws.exists(copy)
    loop, _fixer, pr = run(cfg, ws, profile=prof)
    assert pr.ok and [a.source for a in pr.attempts] == [SBMIG_JAKARTA_SOURCE]
    text = ws.read("pom.xml")
    assert "<version>2.0.0</version>" in text and "system" not in text      # the comment sbmig wrote is gone too
    assert ws.exists(copy) and ws.exists(JAR)
    [line] = moved(loop)
    assert f"`{copy}`, `{JAR}`" in line                             # both files: the original folder may be packaged
    assert loop._bundled_wireable() == []
    [fact] = [x for x in loop._system_jar_facts(None, []) if "do NOT re-add" in x]
    assert copy in fact and f"{NEW}:2.0.0" in fact


def test_a_declaration_with_other_coordinates_is_found_by_the_file_it_reads(cfg, tmp_path):
    """The library is known by the jar's own coordinates; the pom declares the same file under placeholder ones."""
    ws = workspace(tmp_path, pom(deps=system(), props="<libs>src/main/webapp/WEB-INF/lib</libs>").replace(
        "/src/main/webapp/WEB-INF/lib/", "/${libs}/"))
    prof = make_profile()
    prof.bundled_jars = [JarCoordinate(path=JAR, group_id="com.example.sys", artifact_id="ex-sso-client", version="1.0.0")]
    loop = make_loop(cfg, ws, build(), locator=InTree(), lookup=Lookup(), profile=prof)
    lib = GAV.parse("com.example.sys:ex-sso-client:1.0.0")
    assert jakarta_place.declared_as(loop, lib, loop._declared_dependencies()) == {"pom.xml": OLD}
    # another file with the same name, or a jar that is not this library, is no match
    ws.abs(JAR).write_bytes(jar_with("com.example.other.Thing"))
    prof.bundled_jars[0].path, prof.bundled_jars[0].sha1 = f"other/{JAR}", "0" * 40
    assert jakarta_place.declared_as(loop, lib, loop._declared_dependencies()) == {}
    assert jakarta_place.declared_as(loop, GAV.parse("com.example.sys:else:1"), loop._declared_dependencies()) == {}


def test_a_swap_that_does_not_help_is_rolled_back_and_leaves_no_line(cfg, tmp_path):
    ws = workspace(tmp_path, pom(deps=system()))
    before = ws.read("pom.xml")
    loop, fixer, pr = run(cfg, ws, fixed=lambda t: False)
    assert not pr.ok and pr.attempts[0].source == SBMIG_JAKARTA_SOURCE
    assert ws.read("pom.xml") == before and ws.exists(JAR)
    assert moved(loop) == [] and loop._system_swapped() == []
    # the LLM is told that the version is only a label, once the swap is undone
    hints = fixer.script_calls[0][1].library_hints
    [fact] = [h for h in hints if "with system scope" in h]
    assert fact.startswith(f"{OLD} is declared in `pom.xml`") and f"`{JAR}`" in fact
    assert "a version edit there or in a parent pom changes nothing" in fact and "remove <scope>system</scope>" in fact
    assert "\n" not in fact and not any("do NOT re-add the old jar as a system" in h for h in hints)


def test_the_fact_is_there_without_a_verified_build(cfg, tmp_path):
    ws = workspace(tmp_path, pom(deps=system()))
    loop, fixer, pr = run(cfg, ws, lookup=Nothing())
    assert not pr.ok and not any(a.source == SBMIG_JAKARTA_SOURCE for a in pr.attempts)
    assert any("Maven reads the file" in h for h in fixer.script_calls[0][1].library_hints)


def test_a_normal_declaration_gets_no_fact_and_no_line(cfg, tmp_path):
    ws = workspace(tmp_path, pom(deps=dep(OLD, "1.0.0", "<scope>provided</scope>")))
    loop, _fixer, pr = run(cfg, ws)
    assert pr.ok and moved(loop) == []
    assert dep(NEW, "2.0.0", "<scope>provided</scope>") in ws.read("pom.xml")      # the scope is kept as before
    [jt] = [e for e in journal_events(ws) if e["event"] == "jakarta_try"]
    assert "system_path" not in jt["plan"][0]


def test_the_same_coordinates_with_a_label_that_already_names_the_build(cfg, tmp_path):
    """An edit of the version alone left the file on the build path: the declaration is still planned."""
    ws = workspace(tmp_path, pom(deps=dep(OLD, "2.0.0", "<classifier>old</classifier><scope>system</scope>"
                                                       f"<systemPath>${{basedir}}/{JAR}</systemPath>")))
    loop = make_loop(cfg, ws, build(), locator=InTree(), lookup=Lookup())
    b = JakartaBuild(*OLD.split(":"), "2.0.0", source="same", verified=True, how="test")
    item = jakarta_place.plan_item(loop, "pom.xml", GAV.parse(f"{OLD}:2.0.0"), b, SimpleNamespace(builds=[b]))
    assert item is not None and item["system"].path == JAR
    assert jakarta_place.apply_item(loop, item) == ["pom.xml"]
    assert dep(OLD, "2.0.0") in ws.read("pom.xml")


def test_a_configured_in_house_artifact_is_not_swapped(cfg, tmp_path):
    ws = workspace(tmp_path, pom(deps=system()))
    loop = make_loop(cfg, ws, build(), locator=InTree(), lookup=Lookup())
    loop._protected_version_keys = lambda: {OLD}
    pr = loop.run(Phase.VERIFY, "package", 2)
    assert not any(a.source == SBMIG_JAKARTA_SOURCE for a in pr.attempts)
    [fact] = [f for f in loop._system_jar_facts(loop_case(loop), [GAV.parse(f"{OLD}:1.0.0")]) if "system scope" in f]
    assert "changes nothing" in fact and "to use a build from the repository" not in fact


def loop_case(loop):
    """The javax case of the last build."""
    errors = loop.last_build.errors
    return ErrorCluster(id="c", kind=errors[0].kind, errors=errors)


def test_two_modules_reading_one_file_are_both_changed(cfg, tmp_path):
    up = system("${project.basedir}/../" + JAR)
    ws = workspace(tmp_path, pom(deps=system(), more="<packaging>pom</packaging><modules><module>boot</module></modules>"),
                   **{"boot/pom.xml": pom("boot", parent="demo", deps=up)})
    loop, _fixer, pr = run(cfg, ws)
    assert pr.ok and len(moved(loop)) == 2
    for p in ("pom.xml", "boot/pom.xml"):
        assert [(g.key, g.version, g.scope) for g in PomEditor(ws.abs(p)).dependencies()] == [(NEW, "2.0.0", None)]
    assert any(s.startswith(f"fix({SBMIG_JAKARTA_SOURCE})") for s in subjects(ws))


# ---------------------------------------------------------------------------------------------------------------------
# a declaration whose coordinates say nothing about the class: found by the class inside the file
# ---------------------------------------------------------------------------------------------------------------------
FAR = dep("com.example.vendor9:zz", "1", "<scope>system</scope><systemPath>${project.basedir}/" + JAR + "</systemPath>")


OTHER = "net.vendorfoo.Klass"


def test_the_class_in_the_file_maps_a_declaration_with_unrelated_coordinates(cfg, tmp_path, monkeypatch):
    """End to end: no word of the package is in the declared g:a; the jar holds the class, so the swap runs."""
    monkeypatch.setitem(globals(), "CLS", OTHER)
    ws = workspace(tmp_path, pom(deps=FAR.replace("<artifactId>zz<", "<artifactId>ex-sso-client<")))
    loop, fixer, pr = run(cfg, ws)
    assert pr.ok and fixer.script_calls == [] and pr.attempts[0].source == SBMIG_JAKARTA_SOURCE
    assert dep(NEW, "2.0.0") in ws.read("pom.xml") and len(moved(loop)) == 1
    [m] = [e for e in journal_events(ws) if e["event"] == "library_mapped"]
    assert m["how"] == f"system jar {JAR}" and m["owner_class"] == OTHER


def test_two_files_with_the_class_are_not_mapped_and_the_journal_says_so(cfg, tmp_path, monkeypatch):
    two = f"{LIB}/copy.jar"
    monkeypatch.setitem(globals(), "CLS", OTHER)
    ws = workspace(tmp_path, pom(deps=FAR + FAR.replace("zz<", "yy<").replace(JAR, two)))
    ws.abs(two).write_bytes(jar_with(OTHER, "net.vendorfoo.More"))
    loop, _fixer, pr = run(cfg, ws, rounds=2)
    assert not pr.ok and not any(a.source == SBMIG_JAKARTA_SOURCE for a in pr.attempts)
    um = [e for e in journal_events(ws) if e["event"] == "library_unmapped"]
    assert um and um[0]["system_jars"] == [JAR, two]


def test_only_files_inside_the_project_are_read_and_each_once(cfg, tmp_path, monkeypatch):
    outside = tmp_path / "outside.jar"
    outside.write_bytes(jar_with(OTHER))
    link = f"{LIB}/link.jar"
    deps = "".join(FAR.replace("zz<", f"{a}<").replace("${project.basedir}/" + JAR, p) for a, p in
                   [("aa", str(outside)), ("bb", "${project.basedir}/../../outside.jar"), ("cc", "${project.basedir}/" + link),
                    ("dd", "${project.basedir}/" + JAR)])
    ws = workspace(tmp_path, pom(deps=deps))
    ws.abs(link).symlink_to(outside)
    read: list[str] = []
    real = jakarta_place._jar_entries
    monkeypatch.setattr(jakarta_place, "_jar_entries", lambda root, rel: read.append(rel) or real(root, rel))
    loop = make_loop(cfg, ws, build(), locator=InTree(), lookup=Lookup())
    for _ in range(2):
        assert loop._system_library([OTHER], loop._declared_dependencies()) == (None, "", "", [])
    assert read == [link, JAR]                                      # the link is refused, the project's jar read once
    # over the size cap the other jar readers use: not opened
    monkeypatch.setattr("sbmig.build.class_provider.MAX_JAR_BYTES", 10)
    assert real(ws.root, JAR) is None


def test_a_case_the_names_already_map_reads_no_file(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(jakarta_place, "_jar_entries", lambda root, rel: pytest.fail("a jar was read"))
    ws = workspace(tmp_path, pom(deps=system()))
    _loop, _fixer, pr = run(cfg, ws)
    assert pr.ok
    [m] = [e for e in journal_events(ws) if e["event"] == "library_mapped"]
    assert m["how"] == "package tokens / local jar"


def test_the_publish_line_of_a_replaced_jar_goes_and_every_other_line_stays(cfg, tmp_path):
    ws = workspace(tmp_path, pom())
    jar = JarCoordinate(path=JAR, provides=[CLS.rsplit(".", 1)[0]])
    line = bundled_jar_followup(wire_bundled_jar(ws, cfg, module_pom="pom.xml", jar=jar, repository_has=False))
    ws._git("add", "-A")
    ws._git("commit", "-qm", "wire")
    assert "publish the jar to Nexus" in line
    others = [line.replace("ex-sso-client-1.0.0.jar", "else-1.0.jar"), line.replace("`pom.xml`", "`b/pom.xml`"), "x"]
    prof = make_profile()
    prof.bundled_jars = [jar]
    loop, _fixer, pr = run(cfg, ws, profile=prof, fixed=lambda t: False)
    assert not pr.ok and loop.without_replaced_wiring([line, *others]) == [line, *others]     # rolled back: still wired
    loop, _fixer, pr = run(cfg, ws, profile=prof)
    assert pr.ok and loop.without_replaced_wiring([line, *others, f"⚠ {line}"]) == others
