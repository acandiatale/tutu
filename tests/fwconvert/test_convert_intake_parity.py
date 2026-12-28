"""v2.1z-fy: the conversion reads the as-is tree the way the shared intake steps read it (docs/INTERFACES.md
"v2.1z-fy"): stray module copies are not read (A), a rootless tree without an aggregator takes its name from the
planned one (B), compile roots written as text are source folders (C), and a file only the build copies into the
classes gets a row (D). A project with none of these comes out byte-identical."""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

from sbmig.core.models import Phase
from sbmig.core.workspace import Workspace
from sbmig.fwconvert import inventory, pipeline
from sbmig.fwconvert.carry import KIND_BUILD_COPY, left_line
from sbmig.fwconvert.model import ConvertOptions
from sbmig.fwconvert.owncarry import PomTree, carry_roots, parse_pom, read_poms, source_roots
from sbmig.fwconvert.pipeline import STRAY_LINE, convert_project, recarry
from sbmig.fwconvert.rules import load_rules
from sbmig.loop.convert import read_names
from sbmig.loop.orchestrator import Orchestrator
from sbmig.report import guide_ko
from sbmig.report import markdown as md
from sbmig.report.i18n import tr_line
from tests.loop.fakes import FakeBuildRunner, ok_build
from tests.loop.test_orchestrator import make_orch

REPO = Path(__file__).resolve().parents[2]
RULES = load_rules("Example", {"naming": {"package_root": "com.example.shop", "domains": [], "default_domain": ""}})


def options(**kw) -> ConvertOptions:
    base = dict(source_name="shop-app", override="shopApp", group_id="com.example.shop", boot_version="4.1.0",
                versions={"org.mybatis.spring.boot:mybatis-spring-boot-starter": "3.0.4"},
                jdbc_drivers={"h2": "com.h2database:h2"}, carry_own=True,
                framework_match=lambda _g, a: a == "example-fw-core", local_repo="/nonexistent/repo",
                jar_bytes=lambda *_a: None)
    return ConvertOptions(**{**base, **kw})


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(x for x in root.rglob("*") if x.is_file()):
        h.update(p.relative_to(root).as_posix().encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


def pom(artifact: str, body: str = "", group: str = "com.example.shop") -> str:
    return ("<project><modelVersion>4.0.0</modelVersion>" + (f"<groupId>{group}</groupId>" if group else "")
            + f"<artifactId>{artifact}</artifactId><version>1.0</version>{body}</project>\n")


def java(name: str, text: str, pkg: str = "com.example.shop") -> str:
    return f'package {pkg};\npublic class {name} {{ String v = "{text}"; }}\n'


def copy_rows(result) -> list[tuple[str, str, str]]:
    return [(r.file, r.name, r.ref) for r in result.context.rows if r.kind == KIND_BUILD_COPY]


# ---- a project with none of the shapes ------------------------------------------------------


@pytest.mark.parametrize("name,expected", [
    ("fw-convert-beans", "4df163209c04ea16a6ae0b87e588a499f286d799c0e77eb3b03c463c58d64182"),
    ("fw-convert-basic", "ae609edf5e1b23eab709c9dbebfe81f955a8e75bc81005687c291fb193341db2"),
    ("fw-convert-port", "d45c2384aaa5d15c2f66de2648b6a8a20df1c4869b55050adfb4a9880238e829"),
])
def test_a_plain_project_is_byte_identical(tmp_path, name, expected):
    src = tmp_path / "src"
    shutil.copytree(REPO / "fixtures" / "projects" / name, src, ignore=shutil.ignore_patterns("bin", "target"))
    result = convert_project(src, tmp_path / "out", RULES, options())
    assert result.converted and digest(tmp_path / "out") == expected
    assert not any("a copy of a module" in s for s in result.skipped)


# ---- A. stray module copies -----------------------------------------------------------------

WEB = "APP/WEB"
STRAY = "APP/WEB/bin"


def stray_tree(root: Path, copy: bool = True) -> Path:
    web_pom = pom("shop-web", "<packaging>war</packaging>")
    files = {
        "APP/pom.xml": pom("shop-app", "<packaging>pom</packaging><modules><module>WEB</module></modules>"),
        f"{WEB}/pom.xml": web_pom,
        f"{WEB}/src/main/java/com/example/shop/Order.java": java("Order", "live"),
        f"{WEB}/src/main/resources/messages.txt": "live\n",
        f"{WEB}/src/main/webapp/index.jsp": "live\n",
        f"{WEB}/src/main/webapp/WEB-INF/web.xml": "<web-app/>\n",
    }
    if copy:
        files.update({
            f"{STRAY}/pom.xml": web_pom,
            f"{STRAY}/src/main/java/com/example/shop/Order.java": java("Order", "old"),
            f"{STRAY}/src/main/java/com/example/shop/Gone.java": java("Gone", "old"),
            f"{STRAY}/src/main/resources/messages.txt": "old\n",
            f"{STRAY}/src/main/webapp/index.jsp": "old\n",
            f"{STRAY}/src/main/webapp/WEB-INF/web.xml": "<web-app/>\n",
            f"{STRAY}/svc/old-service.xml": "<service id='x'><activity/></service>\n",
        })
    return write(root, files)


def test_the_live_module_wins_over_its_copy(tmp_path):
    src = stray_tree(tmp_path / "src")
    result = convert_project(src, tmp_path / "out", RULES, options(force=True, ignored_dirs=(STRAY,)))
    texts = {p.name: p.read_text(encoding="utf-8") for p in (tmp_path / "out").rglob("*") if p.is_file()}
    assert '"live"' in texts["Order.java"] and "Gone.java" not in texts
    assert texts["messages.txt"] == "live\n" and texts["index.jsp"] == "live\n"
    assert [s for s in result.skipped if STRAY in s] == [STRAY_LINE.format(folder=STRAY)]
    rows = list(result.own.rows) + list(result.context.rows)
    assert not [r for r in rows if STRAY in f"{r.file} {r.name} {r.ref}"]
    assert not [e for e in result.errors if STRAY in e]


def test_a_tree_with_a_copy_converts_as_the_tree_without_it(tmp_path):
    with_copy, without = stray_tree(tmp_path / "a"), stray_tree(tmp_path / "b", copy=False)
    convert_project(with_copy, tmp_path / "out-a", RULES, options(force=True, ignored_dirs=(STRAY,)))
    convert_project(without, tmp_path / "out-b", RULES, options(force=True))
    assert digest(tmp_path / "out-a") == digest(tmp_path / "out-b")


def test_recarry_and_the_checks_skip_the_same_folders(tmp_path):
    src = stray_tree(tmp_path / "src")
    opts = options(force=True, ignored_dirs=(STRAY,))
    first = convert_project(src, tmp_path / "out", RULES, opts)
    again = recarry(src, RULES, opts, scratch=tmp_path / "scratch")
    assert not again.errors and again.result.own.carried == first.own.carried
    assert pipeline.convertible_summary(src, RULES)[1] == 1
    assert pipeline.convertible_summary(src, RULES, (STRAY,)) == (False, 0)
    bare = write(tmp_path / "bare", {"pom.xml": pom("a"), "bin/src/main/java/A.java": "class A {}\n",
                                     "bin/pom.xml": pom("a")})
    write(bare, {"bin/pom.xml": pom("a", "<build><sourceDirectory>src/main/java</sourceDirectory></build>")})
    assert not pipeline.nothing_to_carry(bare, RULES) and pipeline.nothing_to_carry(bare, RULES, ("bin",))


def test_every_walk_goes_through_the_shared_one():
    folder = REPO / "sbmig" / "fwconvert"
    users = {p.name for p in folder.glob("*.py") if "in os.walk(" in p.read_text(encoding="utf-8")}
    assert users == {"inventory.py"}


def test_ignoring_ends_with_its_block_and_joins_an_outer_one(tmp_path):
    write(tmp_path, {"a/x.txt": "", "b/x.txt": "", "c/a/x.txt": ""})

    def seen() -> list[str]:
        return sorted(Path(cur).relative_to(tmp_path).as_posix() for cur, _d, files in inventory.tree_walk(tmp_path)
                      if files)
    with inventory.ignoring(tmp_path, ["a"]):
        with inventory.ignoring(tmp_path, ["b/"]):
            assert seen() == ["c/a"]
        assert seen() == ["b", "c/a"]
    with inventory.ignoring(tmp_path, [""]):
        assert seen() == ["a", "b", "c/a"]
    assert seen() == ["a", "b", "c/a"]


def orch_of(cfg, tmp_path: Path, src: Path) -> Orchestrator:
    return Orchestrator(cfg, Workspace.from_input(src, tmp_path / "runs", run_id="t-fy"))


def test_the_run_finds_the_folders_the_intake_would_prune(cfg, tmp_path):
    src = stray_tree(tmp_path / "src")
    write(src, {f"{WEB}/lib/a.jar": "x", f"{STRAY}/lib/a.jar": "x"})
    orch = orch_of(cfg, tmp_path, src)
    assert orch._stray_dirs() == (STRAY,) and orch._stray_keyword() == {"ignored_dirs": (STRAY,)}
    assert orch._convert_bundled_jars() == (f"{WEB}/lib/a.jar",)
    assert not orch.ws.ignored_dirs                      # the generated tree is read without this set


def test_a_folder_holding_another_module_stays_visible(cfg, tmp_path):
    src = stray_tree(tmp_path / "src")
    write(src, {f"{STRAY}/other/pom.xml": pom("shop-other")})
    orch = orch_of(cfg, tmp_path, src)
    assert orch._stray_dirs() == () and orch._stray_keyword() == {}


def run_intake(cfg, tmp_path: Path, src: Path):
    """The intake of a run that chose the conversion, with the real pipeline and no network."""
    c = cfg.model_copy(deep=True)
    c.framework.artifacts, c.framework.mode = ["example-fw-core"], "convert"
    c.convert.versions = {"org.mybatis.spring.boot:mybatis-spring-boot-starter": "3.0.5"}
    ws = Workspace.from_input(src, tmp_path / "runs", run_id="t-fy-run")
    orch = make_orch(c, ws, build=FakeBuildRunner(ws, fn=lambda w, k: ok_build(k.get("goal") or "compile")))
    orch._convert_version_lookup = lambda: None
    return ws, orch.run(stop_after=Phase.INTAKE, framework_mode="convert")


def test_a_real_run_leaves_the_copy_out(cfg, tmp_path):
    ws, report = run_intake(cfg, tmp_path, stray_tree(tmp_path / "src"))
    assert not any(f.startswith("aborted") for f in report.flags), report.flags
    assert STRAY_LINE.format(folder=STRAY) in report.conversion.skipped
    [order] = ws.root.rglob("Order.java")
    assert '"live"' in order.read_text(encoding="utf-8") and not list(ws.root.rglob("Gone.java"))


def test_the_skipped_line_reads_in_korean():
    ko = tr_line("ko", STRAY_LINE.format(folder=STRAY))
    assert ko == (f"{STRAY}: 이 프로젝트의 모듈을 복사해 둔 폴더라 읽지 않았습니다. 폴더 안의 pom.xml 좌표가 원래 모듈과 "
                  "같습니다.")


# ---- B. a rootless tree with no aggregator ---------------------------------------------------


def two_tops(root: Path) -> Path:
    dep = ("<dependencies><dependency><groupId>com.example.shop</groupId><artifactId>shop-common</artifactId>"
           "<version>1.0</version></dependency></dependencies>")
    return write(root, {
        "APP/WEB/pom.xml": pom("shop-web", "<packaging>war</packaging>" + dep),
        "APP/WEB/src/main/java/com/example/shop/web/Page.java": java("Page", "x", "com.example.shop.web"),
        "APP/COMMON/pom.xml": pom("shop-common"),
        "APP/COMMON/src/main/java/com/example/shop/Order.java": java("Order", "x")})


def parent_only(root: Path) -> Path:
    parent = ("<parent><groupId>com.example.shop</groupId><artifactId>shop-app</artifactId><version>1.0</version>"
              "</parent>")
    return write(root, {
        "APP/pom.xml": pom("shop-app", "<packaging>pom</packaging>"),
        "APP/WEB/pom.xml": pom("shop-web", parent + "<packaging>war</packaging>", group=""),
        "APP/WEB/src/main/java/com/example/shop/web/Page.java": java("Page", "x", "com.example.shop.web"),
        "APP/BATCH/pom.xml": pom("shop-batch", parent, group=""),
        "APP/BATCH/src/main/java/com/example/shop/Order.java": java("Order", "x")})


@pytest.mark.parametrize("make", [two_tops, parent_only])
def test_a_rootless_tree_takes_its_names_from_the_planned_aggregator(cfg, tmp_path, make):
    src = make(tmp_path / "src")
    before = digest(src)
    ws, report = run_intake(cfg, tmp_path, src)
    assert not any(f.startswith("aborted") for f in report.flags), report.flags
    assert report.conversion.names_from.startswith("top poms ")
    assert report.conversion.package.startswith("com.example.shop")
    assert list(ws.root.rglob("Page.java")) and list(ws.root.rglob("Order.java"))
    assert digest(src) == before


def view(tmp_path: Path, src: Path) -> Workspace:
    return Workspace.from_input(src, tmp_path / "runs", run_id="t-fy-names")


def test_the_plan_is_read_only_when_nothing_else_names_the_project(tmp_path):
    ws = view(tmp_path, two_tops(tmp_path / "src"))
    names, problem, source = read_names(ws)
    assert names is None and "2 separate top poms" in problem and source == ""
    names, problem, source = read_names(ws, planned=True)
    assert (names.group_id, names.artifact_id, problem) == ("com.example.shop", "shop-web", "")
    assert sorted(source.removeprefix("top poms ").split(", ")) == ["APP/COMMON/pom.xml", "APP/WEB/pom.xml"]
    assert not (ws.root / "pom.xml").exists()
    assert "the top poms `APP/" in md._names_from_en(source)


def test_a_tree_the_plan_refuses_is_refused_as_before(cfg, tmp_path):
    src = write(tmp_path / "src", {"A/pom.xml": pom("a"), "A/src/main/java/A.java": "class A {}\n",
                                   "B/pom.xml": pom("b", group="com.example.other"),
                                   "B/src/main/java/B.java": "class B {}\n"})
    ws = view(tmp_path, src)
    assert read_names(ws, planned=True) == read_names(ws)
    _ws, report = run_intake(cfg, tmp_path, src)
    assert "aborted:convert-unavailable" in report.flags


# ---- C. compile roots written as text --------------------------------------------------------


def roots_of(root: Path, conf: str, props: str = "") -> list[str]:
    body = (f"<packaging>war</packaging><properties>{props}</properties><build><plugins><plugin>"
            "<artifactId>maven-compiler-plugin</artifactId><executions><execution><id>dev</id><phase>compile</phase>"
            f"<configuration><compileSourceRoots>{conf}</compileSourceRoots></configuration></execution></executions>"
            "</plugin></plugins></build>")
    write(root, {"APP/WEB/pom.xml": pom("shop-web", body)})
    return source_roots(PomTree(read_poms(root)))


@pytest.mark.parametrize("conf,props,expected", [
    ("${basedir}/../../DEV/src", "", ["DEV/src"]),
    ("\n  ${basedir}/../../DEV/src,\n  ${basedir}/gen\n", "", ["DEV/src", "APP/WEB/gen"]),
    ("../../DEV/src\n../../DEV/more", "", ["DEV/src", "DEV/more"]),
    ("<!-- the workspace -->../../DEV/src", "", ["DEV/src"]),
    ("${dirs}", "<dirs>../../DEV/src,../../DEV/more</dirs>", ["DEV/src", "DEV/more"]),
    ("${unknown}/x,../../DEV/src", "", ["DEV/src"]),
    ("../../../outside", "", []),
    ("<compileSourceRoot>../../DEV/a,b</compileSourceRoot>", "", ["DEV/a,b"]),
])
def test_compile_roots_as_text(tmp_path, conf, props, expected):
    assert roots_of(tmp_path, conf, props) == ["APP/WEB/src/main/java", *expected]


def test_text_roots_agree_with_the_restructure(tmp_path):
    from sbmig.restructure.normalize import compiled_source_roots
    roots_of(tmp_path, "${basedir}/../../DEV/src, ${basedir}/gen")
    mine = source_roots(PomTree(read_poms(tmp_path)))
    assert set(compiled_source_roots(tmp_path, "APP/WEB")) == set(mine)


def test_the_child_form_is_read_as_before():
    p = parse_pom(pom("a", "<build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId><configuration>"
                           "<compileSourceRoots><r>x</r></compileSourceRoots></configuration></plugin></plugins>"
                           "</build>").encode(), "pom.xml")
    assert p.compile_roots == ["x"] and p.compile_texts == []


def test_sources_of_a_text_root_are_carried_beside_a_module_with_its_own(tmp_path):
    roots_of(tmp_path / "src", "${basedir}/../../DEV/src")
    src = write(tmp_path / "src", {"DEV/src/com/example/shop/Order.java": java("Order", "x"),
                                   "APP/WEB/src/main/java/com/example/shop/Own.java": java("Own", "x")})
    assert carry_roots(src) == ["APP/WEB/src/main/java", "DEV/src"]
    result = convert_project(src, tmp_path / "out", RULES, options(force=True))
    assert set(result.own.carried) == {"com.example.shop.Order", "com.example.shop.Own"}


# ---- D. files the build copies into the classes -----------------------------------------------


def test_the_fixture_names_the_logback_file(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(REPO / "fixtures" / "projects" / "fw-upgrade-outside-sources", src,
                    ignore=shutil.ignore_patterns("bin", "target"))
    result = convert_project(src, tmp_path / "out", RULES, options(force=True))
    assert copy_rows(result) == [("DEV/config/logback.xml", "logback.xml", "APP/WEB/pom.xml")]
    assert result.context.left_counts["build-copy:not-on-classpath"] == 1


def plugin(aid: str, goal: str, conf: str, phase: str = "package") -> str:
    return (f"<plugin><artifactId>{aid}</artifactId><executions><execution><phase>{phase}</phase><goals><goal>{goal}"
            f"</goal></goals><configuration>{conf}</configuration></execution></executions></plugin>")


def copies(tmp_path: Path, build: str, files: dict[str, str] | None = None) -> list[tuple[str, str]]:
    write(tmp_path / "src", {"pom.xml": pom("shop-app", f"<build>{build}</build>"),
                             "src/main/java/com/example/shop/Order.java": java("Order", "x"),
                             **(files or {"conf/a.txt": "secret-value\n", "conf/sub/b.dat": "x"})})
    result = convert_project(tmp_path / "src", tmp_path / "out", RULES, options(force=True))
    assert "secret-value" not in str(result.context.rows)
    return [(f, n) for f, n, _ref in copy_rows(result)]


ANT = "maven-antrun-plugin"
CLASSES = "${project.build.directory}/x/WEB-INF/classes"


@pytest.mark.parametrize("build,expected", [
    ("<resources><resource><directory>conf</directory><targetPath>in</targetPath></resource></resources>",
     [("conf/a.txt", "in/a.txt"), ("conf/sub/b.dat", "in/sub/b.dat")]),
    ("<resources><resource><directory>conf</directory><includes><include>*.txt</include></includes></resource>"
     "</resources>", [("conf/a.txt", "a.txt")]),
    ("<plugins>" + plugin("maven-resources-plugin", "copy-resources", "<outputDirectory>${project.build."
                          "outputDirectory}</outputDirectory><resources><resource><directory>conf/sub</directory>"
                          "</resource></resources>") + "</plugins>", [("conf/sub/b.dat", "b.dat")]),
    ("<plugins>" + plugin(ANT, "run", f'<target><property name="to" value="{CLASSES}"/><copy todir="${{to}}/k" '
                          'file="conf/a.txt"/><copy file="conf/sub/b.dat" tofile="${to}/c.dat"/></target>')
     + "</plugins>", [("conf/a.txt", "k/a.txt"), ("conf/sub/b.dat", "c.dat")]),
    ("<plugins>" + plugin(ANT, "run", f'<tasks><copy todir="{CLASSES}" flatten="true"><fileset dir="conf" '
                          'excludes="*.txt"/></copy></tasks>') + "</plugins>", [("conf/sub/b.dat", "b.dat")]),
    ("<plugins><plugin><artifactId>maven-war-plugin</artifactId><configuration><webResources><resource><directory>"
     "conf</directory><targetPath>WEB-INF/classes</targetPath></resource></webResources></configuration></plugin>"
     "</plugins>", [("conf/a.txt", "a.txt"), ("conf/sub/b.dat", "sub/b.dat")]),
    # not into the classes, switched off, not resolvable, outside the project
    ("<plugins>" + plugin(ANT, "run", '<target><copy todir="${project.build.directory}/x"><fileset dir="conf"/></copy>'
                          "</target>") + "</plugins>", []),
    ("<plugins>" + plugin(ANT, "run", f'<target><copy todir="{CLASSES}"><fileset dir="conf"/></copy></target>',
                          "none") + "</plugins>", []),
    ("<plugins>" + plugin(ANT, "run", f'<target><copy todir="{CLASSES}"><fileset dir="${{x}}"/></copy><copy '
                          f'todir="{CLASSES}"><fileset dir="../.."/></copy></target>') + "</plugins>", []),
])
def test_the_copies_a_pom_makes(tmp_path, build, expected):
    assert copies(tmp_path, build) == expected


def test_a_file_another_part_handles_gets_no_row(tmp_path):
    build = ("<resources><resource><directory>src/main/java</directory></resource><resource><directory>"
             "src/main/resources</directory></resource><resource><directory>conf</directory></resource></resources>")
    rows = copies(tmp_path, build, {"src/main/resources/m.txt": "x", "src/main/java/com/example/shop/q.txt": "x",
                                    "conf/.svn/entries": "x", "conf/old.class": "x"})
    assert rows == [("src/main/java/com/example/shop/q.txt", "com/example/shop/q.txt")]


def test_the_rows_are_capped_and_counted(tmp_path):
    from sbmig.fwconvert.ctxcarry import load_context_rules
    cap = load_context_rules()["limits"]["max_resource_rows"]
    n = cap + 3
    write(tmp_path / "src", {f"conf/f{i}.txt": "x" for i in range(n)})
    assert len(copies(tmp_path, "<resources><resource><directory>conf</directory></resource></resources>",
                      {"conf/f0.txt": "x"})) == cap


def test_the_reason_reads_in_both_reports():
    key = "build-copy:not-on-classpath"
    assert key in md.CARRY_WHY_EN and guide_ko.CARRY_WHY_KO[key][2] == "복사하던 pom"
    assert "빌드가 복사하던 파일 2건" in tr_line("ko", left_line(2, {key: 2}))
