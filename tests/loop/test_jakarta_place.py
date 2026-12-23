"""Where the zero-LLM Jakarta swap writes the version: the dependency, the property, the project's own
`<dependencyManagement>` entry (edited, never removed), or a new direct declaration for a library that only comes in
through another one. What the prompt says about a managed javax version, and that a rolled-back swap leaves no record
(docs/INTERFACES.md "v2.1z-fd")."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.build import parse_maven_log
from sbmig.build.jakarta_discovery import JakartaBuild, JakartaDiscovery
from sbmig.core.models import GAV, Phase
from sbmig.core.workspace import Workspace
from sbmig.loop import jakarta_place
from sbmig.loop.fixloop import API_CHANGED_TAIL, SBMIG_JAKARTA_SOURCE, VersionResolver
from sbmig.restructure.pom_editor import PomEditor

from .fakes import FakeFixer, bad_build, journal_events, ok_build
from .test_v21z_jakarta import (
    FOO,
    GRID,
    HDR,
    NS,
    OWNER,
    SERVLET,
    X1_BLOCK,
    FakeLocator,
    VendorLookup,
    javax_build,
    make_loop,
)

OLD, NEW = "1.0.6", "2.0.5-jakarta"
G, A = GRID.split(":")


def dep(key: str, version: str = "", extra: str = "") -> str:
    g, a = key.split(":")
    return (f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId>"
            + (f"<version>{version}</version>" if version else "") + extra + "</dependency>")


def pom(artifact: str = "demo", *, deps: str = "", mgmt: str = "", props: str = "", parent: str = "", more: str = "") -> str:
    head = (f"<parent><groupId>com.x</groupId><artifactId>{parent}</artifactId><version>1.0.0</version></parent>"
            if parent else "<groupId>com.x</groupId>")
    return (f"<project {NS}><modelVersion>4.0.0</modelVersion>{head}<artifactId>{artifact}</artifactId>"
            + ("" if parent else "<version>1.0.0</version>") + more
            + (f"<properties>{props}</properties>" if props else "")
            + (f"<dependencyManagement><dependencies>{mgmt}</dependencies></dependencyManagement>" if mgmt else "")
            + (f"<dependencies>{deps}</dependencies>" if deps else "") + "</project>\n")


def workspace(tmp_path: Path, files: dict[str, str]) -> Workspace:
    src = tmp_path / "src" / "demo"
    for name, text in files.items():
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_text(text, encoding="utf-8")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-run")
    ws.git_init()
    return ws


def swap(cfg, tmp_path, root: str, *, fixed=None, lookup=None, resolver=None, rounds: int = 4, fixer=None):
    ws = workspace(tmp_path, {"pom.xml": root, FOO: SERVLET})
    loop = make_loop(cfg, ws, javax_build(fixed), fixer or FakeFixer(), locator=FakeLocator(), lookup=lookup or VendorLookup())
    loop._version_resolver = resolver or VersionResolver()
    return ws, loop, loop.run(Phase.VERIFY, "package", rounds)


def versions(ws: Workspace, path: str = "pom.xml") -> tuple[dict, dict]:
    ed = PomEditor(ws.abs(path))
    return ({g.key: g.version for g in ed.dependencies()}, {g.key: g.version for g in ed.managed_dependencies()})


def place(loop, pom_path: str, build: JakartaBuild | None = None) -> list[str]:
    b = build or JakartaBuild(G, A, NEW, verified=True, how="version qualifier")
    item = jakarta_place.plan_item(loop, pom_path, GAV.parse(f"{GRID}:{OLD}"), b, JakartaDiscovery(GRID, OLD, [b]))
    return jakarta_place.apply_item(loop, item) if item is not None else []


def loop_of(cfg, tmp_path, files: dict[str, str], *, resolver=None, lookup=None):
    ws = workspace(tmp_path, {FOO: SERVLET, **files})
    loop = make_loop(cfg, ws, javax_build(), FakeFixer(), locator=FakeLocator(), lookup=lookup or VendorLookup())
    loop._version_resolver = resolver or VersionResolver()
    return ws, loop


# ------------------------------------------------------------------ where the version is written
def test_a_management_entry_of_the_same_pom_is_raised_and_kept(cfg, tmp_path):
    after = VersionResolver(after={"managed": {GRID: OLD}})           # the effective pom shows the project's own entry
    ws, loop, pr = swap(cfg, tmp_path, pom(deps=dep(GRID), mgmt=dep(GRID, OLD)), resolver=after)
    assert pr.ok and [a.source for a in pr.attempts] == [SBMIG_JAKARTA_SOURCE] and loop.fixer.script_calls == []
    assert versions(ws) == ({GRID: None}, {GRID: NEW})


def test_a_management_entry_of_a_project_parent_is_raised_and_the_child_stays(cfg, tmp_path):
    child = pom("web", parent="demo", deps=dep(GRID))
    ws, loop = loop_of(cfg, tmp_path, {"pom.xml": pom(mgmt=dep(GRID, "${grid.version}"),
                                                      props=f"<grid.version>{OLD}</grid.version>"), "web/pom.xml": child})
    assert place(loop, "web/pom.xml") == []                           # its version is the parent's entry
    assert place(loop, "pom.xml") == ["pom.xml"]
    assert ws.read("web/pom.xml") == child
    assert PomEditor(ws.abs("pom.xml")).get_property("grid.version") == NEW and "${grid.version}" in ws.read("pom.xml")


def test_a_property_of_a_project_parent_is_raised_where_it_is_defined(cfg, tmp_path):
    ws, loop = loop_of(cfg, tmp_path, {"pom.xml": pom(props=f"<grid.version>{OLD}</grid.version>"),
                                       "web/pom.xml": pom("web", parent="demo", deps=dep(GRID, "${grid.version}"))})
    assert place(loop, "web/pom.xml") == ["web/pom.xml", "pom.xml"]
    assert versions(ws, "web/pom.xml")[0] == {GRID: "${grid.version}"}
    assert PomEditor(ws.abs("pom.xml")).get_property("grid.version") == NEW


class Family(VendorLookup):
    def __init__(self, both: bool):
        super().__init__()
        self.both = both

    def versions(self, g, a):
        return list(self.vers) if self.both and a == "grid8-core" else super().versions(g, a)


@pytest.mark.parametrize("both", [True, False])
def test_a_shared_property_is_raised_only_when_its_other_users_have_that_version(cfg, tmp_path, both):
    p = "${grid.version}"
    ws, loop = loop_of(cfg, tmp_path, {"pom.xml": pom(props=f"<grid.version>{OLD}</grid.version>",
                                                      deps=dep(GRID, p) + dep(f"{G}:grid8-core", p))}, lookup=Family(both))
    place(loop, "pom.xml")
    assert versions(ws)[0] == {GRID: p if both else NEW, f"{G}:grid8-core": p}
    assert PomEditor(ws.abs("pom.xml")).get_property("grid.version") == (NEW if both else OLD)


def test_a_property_that_is_not_only_a_dependency_version_is_not_changed(cfg, tmp_path):
    ws, loop = loop_of(cfg, tmp_path, {"pom.xml": pom(props=f"<rev>{OLD}</rev>", deps=dep(GRID, "${rev}"),
                                                      more="<name>demo ${rev}</name>")})
    place(loop, "pom.xml")
    assert versions(ws)[0] == {GRID: NEW} and PomEditor(ws.abs("pom.xml")).get_property("rev") == OLD


@pytest.mark.parametrize("own", ["", OLD])
def test_a_javax_version_managed_outside_the_project_gives_the_dependency_its_own_version(cfg, tmp_path, own):
    outside = VersionResolver(after={"managed": {GRID: "1.1.15"}})
    ws, loop, pr = swap(cfg, tmp_path, pom(deps=dep(GRID, own)), resolver=outside)
    assert pr.ok and versions(ws) == ({GRID: NEW}, {})


def test_other_coordinates_are_renamed_in_the_dependency_and_in_the_entry(cfg, tmp_path):
    ws, loop = loop_of(cfg, tmp_path, {"pom.xml": pom(deps=dep(GRID), mgmt=dep(GRID, OLD))})
    place(loop, "pom.xml", JakartaBuild("com.other", A, "3.0", verified=True, how="pom declares jakarta.*"))
    assert versions(ws) == ({f"com.other:{A}": None}, {f"com.other:{A}": "3.0"})


# ------------------------------------------------------------------ a library no project pom declares
def install(cfg, tmp_path: Path, key: str, version: str, deps: str = "") -> None:
    cfg.build.local_repo = str(tmp_path / "m2")
    g, a = key.split(":")
    d = (tmp_path / "m2").joinpath(*g.split("."), a, version)
    d.mkdir(parents=True)
    (d / f"{a}-{version}.pom").write_text(f"<project {NS}><groupId>{g}</groupId><artifactId>{a}</artifactId>"
                                          f"<version>{version}</version><dependencies>{deps}</dependencies></project>")


def test_a_library_that_comes_in_through_another_one_is_declared(cfg, tmp_path):
    install(cfg, tmp_path, "com.x:suite", "1.0", dep("com.x:middle", "1.0"))
    install(cfg, tmp_path, "com.x:middle", "1.0", dep(GRID, OLD))
    ws, loop, pr = swap(cfg, tmp_path, pom(deps=dep("com.x:suite", "1.0")))
    assert pr.ok and loop.fixer.script_calls == []
    assert versions(ws)[0] == {"com.x:suite": "1.0", GRID: NEW}
    [jt] = [e for e in journal_events(ws) if e["event"] == "jakarta_try"]
    assert jt["plan"][0]["added"] is True and jt["plan"][0]["through"] == ["com.x:suite"]
    line = f"sbmig added the declaration of {GRID}:{NEW} to pom.xml: no project pom declared {GRID}:{OLD}, it came in " \
           "through com.x:suite"
    assert line in pr.attempts[0].notes and loop._added_facts([GAV.parse(GRID)]) == [line]


def test_an_added_declaration_that_does_not_help_is_taken_back(cfg, tmp_path):
    root = pom(deps=dep("com.x:suite", "1.0"))
    ws, loop, pr = swap(cfg, tmp_path, root, fixed=lambda text: False)
    assert not pr.ok and pr.attempts[0].source == SBMIG_JAKARTA_SOURCE and ws.read("pom.xml") == root
    assert loop.jakarta_swaps == {} and loop._added_facts([GAV.parse(GRID)]) == []


def added(loop, build: JakartaBuild):
    loop.ws.write(FOO, SERVLET)
    c = loop._cluster(javax_build()(loop.ws, None).errors, None)[0]
    return jakarta_place.plan_added(loop, c, GAV.parse(f"{GRID}:{OLD}"), build, JakartaDiscovery(GRID, OLD, [build]))


def test_other_coordinates_are_declared_and_the_old_build_is_excluded(cfg, tmp_path):
    install(cfg, tmp_path, "com.x:suite", "1.0", dep(GRID, OLD))
    keep = "<exclusions><exclusion><groupId>a</groupId><artifactId>b</artifactId></exclusion></exclusions>"
    ws, loop = loop_of(cfg, tmp_path, {"pom.xml": pom(deps=dep("com.x:suite", "1.0", keep))})
    item, why = added(loop, JakartaBuild("com.other", A, "3.0", verified=True, how="pom declares jakarta.*"))
    assert why == "" and jakarta_place.apply_item(loop, item) == ["pom.xml"]
    assert versions(ws)[0] == {"com.x:suite": "1.0", f"com.other:{A}": "3.0"}
    ed = PomEditor(ws.abs("pom.xml"))
    ex = ed.child(ed.dependency_elements()[0], "exclusions")
    assert [ed.text_of(e, "artifactId") for e in ed.children(ex, "exclusion")] == ["b", A]


def test_a_second_module_gets_its_own_declaration_after_the_first_one(cfg, tmp_path):
    install(cfg, tmp_path, "com.x:suite", "1.0", dep(GRID, OLD))
    mod = {f"{m}/pom.xml": pom(m, parent="demo", deps=dep("com.x:suite", "1.0")) for m in ("a", "b")}
    ws = workspace(tmp_path, {"pom.xml": pom(more="<packaging>pom</packaging><modules><module>a</module><module>b</module>"
                                                  "</modules>"), **mod, f"a/{FOO}": SERVLET, f"b/{FOO}": SERVLET})

    def build(w, call):                                               # Maven stops at the first module that fails
        bad = next((m for m in ("a", "b") if NEW not in w.read(f"{m}/pom.xml")), None)
        if bad is None:
            return ok_build()
        return bad_build(*parse_maven_log(HDR + X1_BLOCK.format(root=f"{w.root}/{bad}") + "[INFO] BUILD FAILURE\n", w.root))

    loop = make_loop(cfg, ws, build, FakeFixer(), locator=FakeLocator(), lookup=VendorLookup())
    loop._version_resolver = VersionResolver()
    pr = loop.run(Phase.VERIFY, "package", 5)
    assert pr.ok and loop.fixer.script_calls == []
    assert [versions(ws, f"{m}/pom.xml")[0] for m in ("a", "b")] == [{"com.x:suite": "1.0", GRID: NEW}] * 2


def test_other_coordinates_are_not_declared_when_nobody_knows_what_brings_the_old_build(cfg, tmp_path):
    _ws, loop = loop_of(cfg, tmp_path, {"pom.xml": pom(deps=dep("com.x:suite", "1.0"))})
    cfg.build.local_repo = str(tmp_path / "empty")
    item, why = added(loop, JakartaBuild("com.other", A, "3.0", verified=True))
    assert item is None and "not known" in why


# ------------------------------------------------------------------ the prompt and the record
def test_the_prompt_names_the_jakarta_build_and_never_says_leave_the_managed_version(cfg, tmp_path):
    fixer = FakeFixer()
    ws, loop, pr = swap(cfg, tmp_path, pom(deps=dep(GRID), mgmt=dep(GRID, OLD)), fixed=lambda text: False, fixer=fixer,
                        resolver=VersionResolver(after={"managed": {GRID: OLD}}))
    hints = fixer.script_calls[0][1].library_hints
    assert any(f"manages {GRID} at {OLD}" in h for h in hints) and not any(API_CHANGED_TAIL in h for h in hints)
    assert any(NEW in h for h in hints)
    assert versions(ws) == ({GRID: None}, {GRID: OLD})                # rolled back, the entry as it was


def test_a_rolled_back_swap_leaves_no_record_and_the_first_version_of_a_class_stays(cfg, tmp_path):
    ws, loop, pr = swap(cfg, tmp_path, pom(deps=dep(GRID, OLD)), fixed=lambda text: False)
    assert pr.attempts[0].source == SBMIG_JAKARTA_SOURCE and versions(ws)[0] == {GRID: OLD}
    assert loop.jakarta_swaps == {}
    # a class first met while the swap was in place is recorded with the version before the swap
    loop._remember_line_class(OWNER, GAV.parse(f"{GRID}:{NEW}"), "declared dependency jar")
    loop._remember_line_class(OWNER, GAV.parse(f"{GRID}:9.9"), "declared dependency jar")
    assert loop.line_class_libraries[OWNER][0].version == OLD
    # the blocked row reads the classpath of the build that still had the swap
    assert loop._before_undone_swap(GAV.parse(f"{GRID}:{NEW}")).version == OLD
    assert loop._before_undone_swap(None) is None


def test_a_swap_that_stays_keeps_its_record(cfg, tmp_path):
    _ws, loop, pr = swap(cfg, tmp_path, pom(deps=dep(GRID, OLD)))
    assert pr.ok and loop.jakarta_swaps == {GRID: f"{GRID}:{NEW}"}
    assert loop._before_undone_swap(GAV.parse(f"{GRID}:{NEW}")).version == NEW
