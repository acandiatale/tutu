"""v2.1z-fu: which declared libraries the conversion takes for the framework (sbmig/fwconvert/family.py,
docs/INTERFACES.md "v2.1z-fu"): the group id counts only when it is the official one, under any other group id the name
decides, and a library that is only named like the framework is compared with the framework's jars."""
from __future__ import annotations

import hashlib
import io
import os
import zipfile
from pathlib import Path

import pytest

from sbmig.fwconvert import family
from sbmig.fwconvert.model import ConvertOptions, JarReads
from sbmig.fwconvert.owncarry import carry_own
from sbmig.fwconvert.pipeline import convert_project
from sbmig.fwconvert.rules import load_rules

REPO = Path(__file__).resolve().parents[2]
RULES = load_rules("Example", {"naming": {"package_root": "com.example.shop", "domains": [], "default_domain": ""}})
OFFICIAL, TEAM = "com.example.fw", "com.example.team"
CORE = (OFFICIAL, "example-fw-core", "2.0.0")
OLD = (TEAM, "example-fw", "1.0")
J = "src/main/java/com/example/shop/"
CORE_CLASSES = ["com/example/fw/core/Result", "com/example/fw/core/Paging", "com/example/fw/web/Handler"]


def core_only(_g: str, a: str) -> bool:
    return a == "example-fw-core"


def _jar(*classes: str, props: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for c in classes:
            z.writestr(c + ".class", b"\xca\xfe\xba\xbe")
        if props:
            z.writestr("META-INF/maven/x/y/pom.properties", props)
    return buf.getvalue()


def _dep(g: str, a: str, v: str = "", extra: str = "") -> str:
    return (f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId>"
            + (f"<version>{v}</version>" if v else "") + extra + "</dependency>")


class Case:
    """A source project, a local repository, and a repository lookup that records what it is asked."""

    def __init__(self, root: Path):
        self.src, self.repo = root / "src", root / "repo"
        self.repo.mkdir(parents=True)
        self.remote: dict[tuple[str, str, str], bytes] = {}
        self.asked: list[tuple[str, str, str]] = []

    def project(self, *deps: str, **classes: str) -> Case:
        """Each class imports the type given for it."""
        (self.src / J).mkdir(parents=True)
        (self.src / "pom.xml").write_text(
            "<project><modelVersion>4.0.0</modelVersion><groupId>com.example.shop</groupId><artifactId>shop-app"
            f"</artifactId><version>1</version><dependencies>{''.join(deps)}</dependencies></project>", encoding="utf-8")
        for name, used in classes.items():
            (self.src / J / f"{name}.java").write_text(
                f"package com.example.shop;\nimport {used};\npublic class {name} {{}}\n", encoding="utf-8")
        return self

    def install(self, gav: tuple[str, str, str], data: bytes, pom_deps: str = "") -> None:
        g, a, v = gav
        d = self.repo.joinpath(*g.split("."), a, v)
        d.mkdir(parents=True)
        (d / f"{a}-{v}.jar").write_bytes(data)
        if pom_deps:
            (d / f"{a}-{v}.pom").write_text(
                f"<project><modelVersion>4.0.0</modelVersion><groupId>{g}</groupId><artifactId>{a}</artifactId>"
                f"<version>{v}</version><dependencies>{pom_deps}</dependencies></project>", encoding="utf-8")

    def lookup(self, g: str, a: str, v: str) -> bytes | None:
        self.asked.append((g, a, v))
        return self.remote.get((g, a, v))

    def carry(self, match=core_only, official: str = OFFICIAL, **kw):
        kw.setdefault("jar_bytes", self.lookup)
        own, fw = carry_own(self.src, boot_module="shop-boot", match=match, local_repo=self.repo,
                            framework_group=official, **kw)
        self.own, self.fw = own, fw
        self.rows = {r.name: (r.why, r.ref) for r in own.rows}
        self.doubts = [s for s in own.skipped if "not confirmed" in s]
        return self


@pytest.fixture
def case(tmp_path) -> Case:
    return Case(tmp_path)


# ---- the group id -----------------------------------------------------------------------


@pytest.mark.parametrize("official", [OFFICIAL, ""])
def test_the_core_under_a_teams_group_id_does_not_take_the_teams_libraries_along(case, official):
    case.install((TEAM, "example-fw-core", "1.0"), _jar(*CORE_CLASSES))
    case.install((TEAM, "team-util", "3"), _jar("com/example/team/util/Text"))
    case.project(_dep(TEAM, "example-fw-core", "1.0"), _dep(TEAM, "team-util", "3"),
                 UsesTeam="com.example.team.util.Text", UsesFw="com.example.fw.core.Result")
    case.carry(official=official)
    assert case.own.libraries == [f"{TEAM}:team-util"]
    assert case.rows == {f"{TEAM}:example-fw-core": ("framework", ""),
                         "com.example.shop.UsesFw": ("uses-framework", "com.example.fw.core.Result")}
    assert set(case.own.carried) == {"com.example.shop.UsesTeam"}
    assert case.fw.packages == {"com.example.fw.core", "com.example.fw.web"} and case.doubts == []


def test_every_library_of_the_official_group_id_is_the_framework(case):
    case.install(CORE, _jar(*CORE_CLASSES))
    case.install((OFFICIAL, "common-text", "2"), _jar("com/example/text/T"))
    case.project(_dep(*CORE), _dep(OFFICIAL, "common-text", "2"), Uses="com.example.text.T").carry()
    assert case.own.libraries == [] and case.rows["com.example.shop.Uses"][0] == "uses-framework"
    assert case.rows[f"{OFFICIAL}:common-text"] == ("framework", "")


def test_without_the_setting_no_group_id_is_official(case):
    case.project(_dep(*CORE), _dep(OFFICIAL, "example-fw-web", "2"), _dep(OFFICIAL, "common-text", "2"))
    case.carry(official="")
    assert case.own.libraries == [f"{OFFICIAL}:common-text"]
    assert set(case.rows) == {f"{OFFICIAL}:example-fw-core", f"{OFFICIAL}:example-fw-web"}


def test_a_family_name_under_a_teams_group_id_is_the_framework(case):
    web = (TEAM, "example-fw-web", "1.0")
    case.install(CORE, _jar(*CORE_CLASSES))
    case.install(web, _jar("com/example/fw/extra/Grid"))
    case.project(_dep(*CORE), _dep(*web), Uses="com.example.fw.extra.Grid").carry()
    assert case.own.libraries == [] and case.rows[f"{TEAM}:example-fw-web"] == ("framework", "")
    assert case.rows["com.example.shop.Uses"][0] == "uses-framework"


def test_a_configured_family_prefix_counts_without_a_core(case):
    case.project(_dep(TEAM, "example-fw-web", "1"), _dep(TEAM, "team-util", "1")).carry(family_prefixes=("example-fw-",))
    assert case.own.libraries == [f"{TEAM}:team-util"]


def test_the_frameworks_own_pom_brings_family_names_not_the_whole_group(case):
    core = (TEAM, "example-fw-core", "1.0")
    case.install(core, _jar(*CORE_CLASSES), _dep(TEAM, "team-util", "3") + _dep(TEAM, "example-fw-web", "1.0"))
    case.install((TEAM, "team-util", "3"), _jar("com/example/team/util/Text"))
    case.install((TEAM, "example-fw-web", "1.0"), _jar("com/example/fw/extra/Grid"))
    case.project(_dep(*core), Uses="com.example.team.util.Text").carry()
    assert "com.example.fw.extra" in case.fw.packages and "com.example.team.util" not in case.fw.packages
    assert "com.example.shop.Uses" in case.own.carried


def test_a_bundled_jar_of_the_team_beside_the_teams_framework_is_copied(case):
    case.project(_dep(TEAM, "example-fw-core", "1.0"))
    (case.src / "lib").mkdir()
    for a in ("team-util", "example-fw-web"):
        (case.src / "lib" / f"{a}-x.jar").write_bytes(_jar(f"com/example/{a[:4]}/T", props=f"groupId={TEAM}\nartifactId={a}\n"))
    case.carry()
    assert set(case.own.jars) == {"lib/team-util-x.jar"}
    assert case.rows["lib/example-fw-web-x.jar"][0] == "framework"


# ---- an old build -----------------------------------------------------------------------


@pytest.mark.parametrize("official", [OFFICIAL, ""])
@pytest.mark.parametrize("where", ["local", "remote"])
def test_an_old_build_is_handled_as_the_framework(case, official, where):
    old = _jar(*CORE_CLASSES[:2], "com/example/fw/old/Gone")
    case.install(CORE, _jar(*CORE_CLASSES))
    if where == "local":
        case.install(OLD, old)
    else:
        case.remote[OLD] = old
    case.project(_dep(*CORE), _dep(*OLD), Uses="com.example.fw.old.Gone").carry(official=official)
    assert case.own.libraries == [] and case.doubts == []
    assert case.rows[f"{TEAM}:example-fw"] == ("framework", f"old build of {OFFICIAL}:example-fw-core")
    assert "com.example.fw.old" in case.fw.packages
    assert case.rows["com.example.shop.Uses"][0] == "uses-framework"


def test_an_old_build_given_as_a_file_of_the_project(case):
    case.install(CORE, _jar(*CORE_CLASSES))
    case.project(_dep(*CORE), _dep(*OLD, extra="<scope>system</scope><systemPath>${project.basedir}/lib/fw.jar</systemPath>"),
                 Uses="com.example.fw.old.Gone")
    (case.src / "lib").mkdir()
    (case.src / "lib/fw.jar").write_bytes(_jar(*CORE_CLASSES, "com/example/fw/old/Gone"))
    case.carry()
    assert case.rows == {"com.example.shop.Uses": ("uses-framework", "com.example.fw.old.Gone"),
                         f"{OFFICIAL}:example-fw-core": ("framework", ""),
                         f"{TEAM}:example-fw": ("framework", f"old build of {OFFICIAL}:example-fw-core")}
    assert case.own.jars == {} and case.own.libraries == []


@pytest.mark.parametrize("shared, taken", [(1, False), (2, True)])
def test_half_of_the_classes_is_the_limit(case, shared, taken):
    own = ["com/example/team/A", "com/example/team/B", "com/example/team/C"][:4 - shared]
    case.install(CORE, _jar(*CORE_CLASSES))
    case.install(OLD, _jar(*CORE_CLASSES[:shared], *own))
    case.project(_dep(*CORE), _dep(*OLD), Uses="com.example.team.A").carry()
    assert (case.own.libraries == []) is taken and case.doubts == []
    assert ("com.example.shop.Uses" in case.own.carried) is not taken


@pytest.mark.parametrize("broken", ["absent", "not a zip", "raises"])
def test_an_unreadable_jar_is_carried_and_named_once(case, broken):
    def boom(*_):
        raise OSError("down")
    case.install(CORE, _jar(*CORE_CLASSES))
    if broken == "not a zip":
        case.install(OLD, b"hello")
    case.project(_dep(*CORE), _dep(*OLD)).carry(**({"jar_bytes": boom} if broken == "raises" else {}))
    assert case.own.libraries == [f"{TEAM}:example-fw"]
    line = (f"framework library: {TEAM}:example-fw: looks like the framework, not confirmed "
            "(its jar could not be read); carried as it is")
    assert case.doubts == [line]


def test_an_unreadable_framework_jar_proves_nothing(case):
    case.install(OLD, _jar(*CORE_CLASSES))
    case.project(_dep(*CORE), _dep(*OLD)).carry()
    assert case.own.libraries == [f"{TEAM}:example-fw"]
    assert len(case.doubts) == 1 and f"the jar of {OFFICIAL}:example-fw-core could not be read" in case.doubts[0]


def test_the_projects_own_module_is_never_an_old_build(case):
    case.install(CORE, _jar(*CORE_CLASSES))
    case.project(_dep(*CORE), _dep("com.example.shop", "example-fw", "1"))
    (case.src / "m").mkdir()
    (case.src / "m/pom.xml").write_text("<project><modelVersion>4.0.0</modelVersion><groupId>com.example.shop</groupId>"
                                        "<artifactId>example-fw</artifactId><version>1</version></project>")
    case.carry()
    assert case.asked == [] and case.doubts == [] and "com.example.shop:example-fw" not in case.rows


def test_reads_are_bounded_and_kept_for_the_next_carry(case, monkeypatch):
    case.install(CORE, _jar(*CORE_CLASSES))
    many = [(TEAM, f"example-fw_{i:02d}", "1") for i in range(30)]
    case.remote = dict.fromkeys(many, _jar(*CORE_CLASSES))
    case.project(_dep(*CORE), *(_dep(*x) for x in many))
    fam_reads = JarReads()
    case.carry(jar_reads=fam_reads)
    assert len(fam_reads.classes) == family.MAX_JARS == 20
    first, libs = len(case.doubts), list(case.own.libraries)
    assert first == len(libs) == 30 - 19
    monkeypatch.setattr("sbmig.build.fwindex.jar_classes", lambda *_: pytest.fail("a jar was read again"))
    case.carry(jar_reads=fam_reads)
    assert case.own.libraries == libs
    late = JarReads(seconds=family.MAX_SECONDS)
    case.carry(jar_reads=late)
    assert late.classes == {} and len(case.own.libraries) == 30


# ---- the whole conversion ----------------------------------------------------------------


def _digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(Path(c) / f for c, _d, fs in os.walk(root) for f in fs):
        h.update(p.relative_to(root).as_posix().encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


# the tree that the code before v2.1z-fu generated for this fixture with these options
PLAIN_TREE = "4df163209c04ea16a6ae0b87e588a499f286d799c0e77eb3b03c463c58d64182"


def _options(**kw) -> ConvertOptions:
    return ConvertOptions(source_name="shop-app", override="shopApp", group_id="com.example.shop", boot_version="4.1.0",
                          versions={"org.mybatis.spring.boot:mybatis-spring-boot-starter": "3.0.4"},
                          jdbc_drivers={"h2": "com.h2database:h2"}, carry_own=True, framework_match=core_only, **kw)


def test_a_project_without_such_libraries_converts_as_before_and_no_jar_is_compared(tmp_path, monkeypatch):
    monkeypatch.setattr("sbmig.build.fwindex.jar_classes", lambda *_: pytest.fail("a jar was compared"))
    asked = []
    opts = _options(framework_group=OFFICIAL, family_prefixes=("example-fw-",), local_repo=str(tmp_path / "none"),
                    jar_bytes=lambda *k: asked.append(k))
    res = convert_project(REPO / "fixtures/projects/fw-convert-beans", tmp_path / "out", RULES, opts)
    assert res.errors == [] and _digest(tmp_path / "out") == PLAIN_TREE
    assert len(asked) == 1 and opts.jar_reads == JarReads()             # the framework types ask for the core, as before


def test_the_options_reach_the_generated_pom(case, tmp_path):
    case.install(CORE, _jar(*CORE_CLASSES))
    case.install(OLD, _jar(*CORE_CLASSES))
    case.project(_dep(*CORE), _dep(*OLD), _dep(OFFICIAL, "common-text", "2"), _dep(TEAM, "team-util", "3"),
                 Uses="com.example.team.util.Text")
    res = convert_project(case.src, tmp_path / "out", RULES,
                          _options(framework_group=OFFICIAL, local_repo=str(case.repo), force=True))
    pom = (tmp_path / "out/shopApp-boot/pom.xml").read_text(encoding="utf-8")
    assert res.converted and "team-util" in pom
    assert "example-fw" not in pom and "common-text" not in pom
