"""The framework version floor (`framework.min_supported_version`, docs/INTERFACES.md "v2.1z-dn"): the rule for
"below" and the judge over the evidence of one moment (the lowest readable version decides, transitive only with
`framework.transitive: apply`, unknown, the capture wins over the parser, the intake reading of the build's poms)."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from sbmig.analyze import framework_floor as ff
from sbmig.core.models import GAV, FrameworkEvidence, FrameworkUse, PomInfo
from sbmig.core.workspace import Workspace

FW = "com.example.fw:example-fw-core"


# ------------------------------------------------------------------------------------------------ below
@pytest.mark.parametrize("version,floor,expected", [
    ("3.9.9", "4", True), ("3.9.9-RELEASE", "4", True), ("4", "4", False), ("4.0", "4", False),
    ("4.0.0-SNAPSHOT", "4", False), ("4.0.0-RC1", "4", False), ("10.1", "4", False), ("4.0.0.RELEASE", "4", False),
    ("4.1.9", "4.2", True), ("4", "4.2", True), ("4.2.0-SNAPSHOT", "4.2", False), ("4.2", "4.2", False),
    ("4.10", "4.9", False), ("1.0.0", "2", True), ("2.0.0", "2", False), (" 3.0 ", "4", True),
])
def test_below_table(version, floor, expected):
    assert ff.below(version, floor) is expected


@pytest.mark.parametrize("version", [
    "", "   ", None, "v3", "RELEASE", "LATEST", "${fw.version}", "3.${minor}", "[3.0,4.0)", "(,4.0]", "3,4",
    "1234567890.0", "1" + ".1" * 40, "x" * 10_000, 4, "-3.0",
])
def test_below_cannot_tell(version):
    assert ff.below(version, "4") is None


def test_below_with_a_floor_it_cannot_read():
    assert ff.below("3.0", "") is None and ff.below("3.0", "v4") is None


def test_below_is_linear_on_hostile_input():
    start = time.perf_counter()
    for text in ("9." * 500_000, "9" * 1_000_000, "1.1.1.1.1.1.1.1-" * 50_000, "[" + "1," * 300_000):
        assert ff.below(text, "4") is None
    assert time.perf_counter() - start < 1.0


def test_below_does_not_use_maven_ordering():
    # the repository ordering puts 4.0.0-SNAPSHOT before 4 (Maven's qualifier order): the company means the line
    from sbmig.build.repo_versions import parse_version
    assert parse_version("4.0.0-SNAPSHOT") < parse_version("4")
    assert ff.below("4.0.0-SNAPSHOT", "4") is False


# ------------------------------------------------------------------------------------------------ judge
def _item(version, source="direct", where="pom.xml", artifact=FW):
    return ff.FloorItem(artifact=artifact, version=version, source=source, where=where)


def test_the_lowest_readable_version_decides():
    res = ff.judge([_item("2.0.0", where="a/pom.xml"), _item("1.0.0", where="b/pom.xml"), _item("${v}")], "2",
                   "analysis")
    assert res.result == "below" and res.lowest == "1.0.0"
    assert [i.where for i in res.below_items] == ["b/pom.xml"]
    assert res.lowest_item.where == "b/pom.xml"


def test_ok_unknown_and_not_found():
    assert ff.judge([_item("2.0.0"), _item("10.0")], "2", "analysis").result == "ok"
    unknown = ff.judge([_item("${v}"), _item(None), _item("LATEST")], "2", "analysis")
    assert unknown.result == "unknown" and unknown.lowest is None
    assert ff.judge([], "2", "intake").result == "not-found"


def test_lowest_compares_numbers_not_text():
    res = ff.judge([_item("10.0"), _item("9.1")], "2", "analysis")
    assert res.lowest == "9.1" and res.result == "ok"


def test_the_journal_event_caps_the_items_at_twenty():
    res = ff.judge([_item("1.0.0", where=f"m{i}/pom.xml") for i in range(25)], "2", "analysis")
    ev = res.journal()
    assert ev["event"] == "framework_floor" and ev["result"] == "below" and ev["checked"] == "analysis"
    assert ev["floor"] == "2" and ev["lowest"] == "1.0.0" and len(ev["items"]) == 20
    assert ev["items"][0] == {"artifact": FW, "version": "1.0.0", "source": "direct", "where": "m0/pom.xml"}


def test_the_refusal_line_lists_five_and_counts_the_rest():
    res = ff.judge([_item("1.0.0", where=f"m{i}/pom.xml") for i in range(8)], "2", "analysis")
    line = ff.refusal_followup(res, "Example")
    assert line.startswith(ff.FLOOR_PREFIX) and line.count("(direct: ") == 5 and line.endswith(" and 3 more")
    assert line.startswith("framework version not supported: Example framework below version 2 found at: ")
    assert "m5/pom.xml" not in line
    reason = ff.abort_reason(res, "")
    assert reason.startswith("the project uses the in-house framework 1.0.0 (direct: m0/pom.xml); in-house framework ")
    assert reason.endswith("(framework.min_supported_version)")


# ------------------------------------------------------------------------------------------------ analysis items
class Fw:
    def __init__(self, transitive="apply"):
        self.transitive = transitive


class Cfg:
    def __init__(self, transitive="apply"):
        self.framework = Fw(transitive)


def _use(*evidence):
    return FrameworkUse(patterns=["example-fw-core"], evidence=list(evidence))


def _pom(path, aid, deps=(), group="com.example"):
    return PomInfo(path=path, group_id=group, artifact_id=aid, version="1.0",
                   dependencies=[GAV.parse(d) for d in deps])


def test_transitive_only_with_apply():
    use = _use(FrameworkEvidence(source="transitive", artifact=FW, version="1.0.0", where="pom.xml", via=["x:y:1"]))
    assert ff.analysis_items(use, Cfg("apply"), [], None)[0].version == "1.0.0"
    assert ff.analysis_items(use, Cfg("note"), [], None) == []
    assert ff.judge(ff.analysis_items(use, Cfg("note"), [], None), "2", "analysis").result == "not-found"


def test_every_other_source_always_applies():
    use = _use(FrameworkEvidence(source="direct", artifact=FW, version="2.0.0", where="pom.xml"),
               FrameworkEvidence(source="parent", artifact=FW, version="1.0.0", where="web/pom.xml",
                                 parent="com.example.fw:example-fw-parent:1.0.0"),
               FrameworkEvidence(source="bundled", artifact="example-fw-core-1.0.0.jar", version=None,
                                 where="WebContent/WEB-INF/lib/example-fw-core-1.0.0.jar"))
    items = ff.analysis_items(use, Cfg("off"), [], None)
    assert [i.source for i in items] == ["direct", "parent", "bundled"]
    assert ff.judge(items, "2", "analysis").result == "below"


def test_the_capture_wins_over_the_parser():
    poms = [_pom("pom.xml", "shop"), _pom("web/pom.xml", "shop-web")]
    use = _use(FrameworkEvidence(source="direct", artifact=FW, version="2.0.0", where="web/pom.xml"),
               FrameworkEvidence(source="direct", artifact=FW, version="${fw.version}", where="pom.xml"))
    capture = {"modules": ["com.example:shop", "com.example:shop-web"],
               "by_module": {"com.example:shop-web": {"direct": {FW: "1.0.0"}},
                             "com.example:shop": {"direct": {FW: "3.0.0"}}}}
    items = ff.analysis_items(use, Cfg(), poms, capture)
    assert [(i.where, i.version) for i in items] == [("web/pom.xml", "1.0.0"), ("pom.xml", "3.0.0")]
    res = ff.judge(items, "2", "analysis")
    assert res.result == "below" and res.lowest == "1.0.0"
    # without the capture the parser's reading stands
    items = ff.analysis_items(use, Cfg(), poms, None)
    assert [i.version for i in items] == ["2.0.0", "${fw.version}"]
    assert ff.judge(items, "2", "analysis").result == "unknown"          # one item could not be read


def test_a_single_module_capture():
    poms = [_pom("pom.xml", "shop")]
    use = _use(FrameworkEvidence(source="direct", artifact=FW, version="${fw.version}", where="pom.xml"))
    capture = {"modules": ["com.example:shop"], "direct": {FW: "1.0.0"}}
    assert ff.analysis_items(use, Cfg(), poms, capture)[0].version == "1.0.0"
    other = {"modules": ["com.example:other"], "direct": {FW: "1.0.0"}}
    assert ff.analysis_items(use, Cfg(), poms, other)[0].version == "${fw.version}"


def test_an_artifact_the_tree_builds_is_never_judged():
    poms = [_pom("pom.xml", "example-fw-core", group="com.example.fw")]
    use = _use(FrameworkEvidence(source="direct", artifact=FW, version="1.0.0", where="app/pom.xml"))
    assert ff.analysis_items(use, Cfg(), poms, None) == []


# ------------------------------------------------------------------------------------------------ intake items
NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def _xml(aid, deps="", modules="", parent="", version="1.0"):
    dep = "".join(f"<dependency><groupId>com.example.fw</groupId><artifactId>example-fw-core</artifactId>"
                  f"<version>{v}</version></dependency>" for v in deps.split(",") if v)
    mods = "".join(f"<module>{m}</module>" for m in modules.split(",") if m)
    return (f"<project {NS}><modelVersion>4.0.0</modelVersion>{parent}<groupId>com.example</groupId>"
            f"<artifactId>{aid}</artifactId><version>{version}</version>"
            f"{'<packaging>pom</packaging><modules>' + mods + '</modules>' if mods else ''}"
            f"<dependencies>{dep}</dependencies></project>")


def _tree(tmp_path: Path, files: dict[str, str]) -> Workspace:
    src = tmp_path / "src" / "proj"
    for rel, text in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return Workspace.from_input(src, tmp_path / "out", run_id="t")


def _cfg(cfg):
    c = cfg.model_copy(deep=True)
    c.framework.artifacts = ["example-fw-core"]
    return c


def test_intake_judges_the_root_reactor_only(cfg, tmp_path):
    ws = _tree(tmp_path, {"pom.xml": _xml("shop", modules="web"), "web/pom.xml": _xml("shop-web", deps="2.0.0"),
                          "old/pom.xml": _xml("old-copy", deps="1.0.0")})
    items, how = ff.intake_items(ws, _cfg(cfg))
    assert how == "root" and [(i.where, i.version) for i in items] == [("web/pom.xml", "2.0.0")]


def test_intake_without_a_root_pom_follows_the_aggregator_plan(cfg, tmp_path):
    ws = _tree(tmp_path, {"APP/pom.xml": _xml("app", modules="WEB"), "APP/WEB/pom.xml": _xml("web", deps="1.0.0"),
                          "TOOLS/pom.xml": _xml("tools", deps="0.9")})
    items, how = ff.intake_items(ws, _cfg(cfg))
    assert how == "aggregator" and [i.where for i in items] == ["APP/WEB/pom.xml"]
    assert ff.judge(items, "2", "intake").result == "below"
    assert not (ws.root / "pom.xml").exists()                       # nothing written


def test_intake_without_any_plan_reads_every_pom(cfg, tmp_path):
    ws = _tree(tmp_path, {"a/pom.xml": _xml("a", deps="1.0.0"), "b/pom.xml": _xml("b", deps="2.0.0")})
    items, how = ff.intake_items(ws, _cfg(cfg))
    assert how == "all" and sorted(i.where for i in items) == ["a/pom.xml", "b/pom.xml"]


def test_intake_reads_direct_declarations_only_and_skips_stray_copies(cfg, tmp_path):
    """A `<parent>` that is itself a framework artifact is no item: the analysis has no such evidence either."""
    parent = ("<parent><groupId>com.example.fw</groupId><artifactId>example-fw-core</artifactId>"
              "<version>1.5.0</version></parent>")
    ws = _tree(tmp_path, {"pom.xml": _xml("shop", modules="boot", deps="2.0.0"),
                          "boot/pom.xml": _xml("shop-boot", parent=parent),
                          "boot/bin/pom.xml": _xml("shop-boot", deps="1.0.0"),
                          "boot/bin/.project": "<projectDescription/>"})
    items, _ = ff.intake_items(ws, _cfg(cfg))
    assert [(i.source, i.where, i.version) for i in items] == [("direct", "pom.xml", "2.0.0")]
    assert ff.judge(items, "2", "intake").result == "ok"


def test_intake_reads_properties_the_parser_resolves_and_leaves_the_rest_unknown(cfg, tmp_path):
    pom = _xml("shop", deps="${fw.version}").replace("<dependencies>", "<properties><fw.version>1.0.0</fw.version>"
                                                                       "</properties><dependencies>")
    ws = _tree(tmp_path, {"pom.xml": pom})
    assert ff.judge(ff.intake_items(ws, _cfg(cfg))[0], "2", "intake").result == "below"
    ws2 = _tree(tmp_path / "b", {"pom.xml": _xml("shop", deps="${fw.version}")})
    assert ff.judge(ff.intake_items(ws2, _cfg(cfg))[0], "2", "intake").result == "unknown"


# ------------------------------------------------------------------------------------------------ the bundled jar decides last
def test_a_bundled_jar_decides_only_when_maven_knows_no_framework_item():
    pom, jar = _item("2.0.0"), _item("1.0.0", source="bundled", where="WEB-INF/lib/example-fw-core-1.0.0.jar")
    res = ff.judge([pom, jar], "2", "analysis")
    assert res.result == "ok" and res.lowest == "2.0.0" and res.items == [pom, jar]
    # a Maven item whose version cannot be read (a range, LATEST): unknown, the stale jar does not decide
    for unreadable in ("${v}", "[1.0,3.0)", "LATEST"):
        res = ff.judge([_item(unreadable), jar], "2", "analysis")
        assert res.result == "unknown" and res.below_items == [], unreadable
    res = ff.judge([jar], "2", "analysis")
    assert res.result == "below" and res.below_items == [jar]
    assert "1.0.0 that no pom declares (WEB-INF/lib/example-fw-core-1.0.0.jar)" in ff.abort_reason(res, "Example")
    assert ff.judge([_item("1.0.0", source="parent"), _item("3.0", source="bundled")], "2", "x").result == "below"


def test_analysis_takes_direct_items_only_from_the_build():
    poms = [_pom("pom.xml", "shop"), _pom("web/pom.xml", "shop-web"), _pom("legacy/pom.xml", "legacy-app")]
    use = _use(FrameworkEvidence(source="direct", artifact=FW, version="2.0.0", where="web/pom.xml"),
               FrameworkEvidence(source="direct", artifact=FW, version="1.0.0", where="legacy/pom.xml"),
               FrameworkEvidence(source="direct", artifact=FW, version="1.5.0", where="com.example:shop-batch"))
    items = ff.analysis_items(use, Cfg(), poms, None, build=["pom.xml", "web/pom.xml"])
    assert [i.where for i in items] == ["web/pom.xml", "com.example:shop-batch"]
    assert len(ff.analysis_items(use, Cfg(), poms, None)) == 3


# ------------------------------------------------------------------------------------------------ versions the pom text cannot tell
def _profiles(*profiles: str) -> str:
    return "<profiles>" + "".join(profiles) + "</profiles>"


def _profile(props: str = "", deps: str = "", pid: str = "p") -> str:
    return (f"<profile><id>{pid}</id><activation><activeByDefault>true</activeByDefault></activation>"
            f"<properties>{props}</properties><dependencies>{deps}</dependencies></profile>")


def _prop_pom(aid: str, version_text: str, props: str, profiles: str = "", parent: str = "",
              scope: str = "") -> str:
    sc = f"<scope>{scope}</scope>" if scope else ""
    return (f"<project {NS}><modelVersion>4.0.0</modelVersion>{parent}<groupId>com.example</groupId>"
            f"<artifactId>{aid}</artifactId><version>1.0</version><properties>{props}</properties>"
            "<dependencies><dependency><groupId>com.example.fw</groupId><artifactId>example-fw-core</artifactId>"
            f"<version>{version_text}</version>{sc}</dependency></dependencies>{profiles}</project>")


FW_PROP = "<fw.version>1.0.0</fw.version>"
FW_PROP_2 = "<fw.version>2.0.0</fw.version>"


def _judged(cfg, tmp_path, files, name="t"):
    ws = _tree(tmp_path / name, files)
    items, _ = ff.intake_items(ws, _cfg(cfg))
    return items, ff.judge(items, "2", "intake")


def test_a_profile_that_sets_the_property_makes_the_version_unreadable(cfg, tmp_path):
    items, res = _judged(cfg, tmp_path, {"pom.xml": _prop_pom("shop", "${fw.version}", FW_PROP,
                                                              _profiles(_profile(FW_PROP_2)))})
    assert res.result == "unknown" and items[0].version == "1.0.0"
    assert items[0].why == "a <profile> sets ${fw.version}" and res.journal()["items"][0]["why"] == items[0].why


def test_through_another_property_and_in_a_parent_pom(cfg, tmp_path):
    parent = "<parent><groupId>com.example</groupId><artifactId>shop</artifactId><version>1.0</version></parent>"
    root = (f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>shop</artifactId>"
            f"<version>1.0</version><packaging>pom</packaging><modules><module>web</module></modules>"
            f"<properties><line>1.0.0</line></properties>{_profiles(_profile('<line>2.0.0</line>'))}</project>")
    items, res = _judged(cfg, tmp_path, {"pom.xml": root,
                                         "web/pom.xml": _prop_pom("web", "${fw.version}", "<fw.version>${line}"
                                                                  "</fw.version>", parent=parent)})
    assert res.result == "unknown" and items[0].why == "a <profile> sets ${line}"


def test_a_profile_that_declares_the_artifact_makes_even_a_literal_unreadable(cfg, tmp_path):
    dep = ("<dependency><groupId>com.example.fw</groupId><artifactId>example-fw-core</artifactId>"
           "<version>2.0.0</version></dependency>")
    items, res = _judged(cfg, tmp_path, {"pom.xml": _prop_pom("shop", "1.0.0", "", _profiles(_profile(deps=dep)))})
    assert res.result == "unknown" and "declares or manages" in items[0].why


def test_maven_config_that_sets_the_property(cfg, tmp_path):
    items, res = _judged(cfg, tmp_path, {"pom.xml": _prop_pom("shop", "${fw.version}", FW_PROP),
                                         ".mvn/maven.config": "-Dfw.version=2.0.0\n"})
    assert res.result == "unknown" and items[0].why == ".mvn/maven.config sets ${fw.version}"


def test_what_does_not_touch_the_version_keeps_it_readable(cfg, tmp_path):
    other_dep = ("<dependency><groupId>org.x</groupId><artifactId>other</artifactId><version>1</version></dependency>")
    cases = {
        "plain-prop": {"pom.xml": _prop_pom("shop", "${fw.version}", FW_PROP)},
        "other-profile": {"pom.xml": _prop_pom("shop", "${fw.version}", FW_PROP,
                                               _profiles(_profile("<other.version>3</other.version>", other_dep)))},
        "other-config": {"pom.xml": _prop_pom("shop", "${fw.version}", FW_PROP),
                         ".mvn/maven.config": "-Dother.version=3 -DskipTests\n"},
        "literal-with-profile": {"pom.xml": _prop_pom("shop", "1.0.0", "", _profiles(_profile(FW_PROP_2)))},
    }
    for name, files in cases.items():
        items, res = _judged(cfg, tmp_path, files, name)
        assert res.result == "below" and not items[0].why, name


def test_a_test_scoped_declaration_is_no_item(cfg, tmp_path):
    items, res = _judged(cfg, tmp_path, {"pom.xml": _prop_pom("shop", "1.0.0", "", scope="test")})
    assert items == [] and res.result == "not-found"
    root = (f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>shop</artifactId>"
            "<version>1.0</version><packaging>pom</packaging><modules><module>a</module><module>b</module></modules>"
            "</project>")
    items, res = _judged(cfg, tmp_path, {"pom.xml": root, "a/pom.xml": _prop_pom("a", "1.0.0", "", scope="test"),
                                         "b/pom.xml": _prop_pom("b", "2.0.0", "")}, "two")
    assert [i.where for i in items] == ["b/pom.xml"] and res.result == "ok"
    # the analysis leaves it out too
    facts = ff.text_facts(_tree(tmp_path / "an", {"pom.xml": _prop_pom("shop", "1.0.0", "", scope="test")}),
                          _cfg(cfg))
    use = _use(FrameworkEvidence(source="direct", artifact=FW, version="1.0.0", where="pom.xml"))
    assert ff.analysis_items(use, Cfg(), [_pom("pom.xml", "shop")], None, facts=facts) == []


def test_the_capture_beats_a_doubt_at_analysis(cfg, tmp_path):
    ws = _tree(tmp_path, {"pom.xml": _prop_pom("shop", "${fw.version}", FW_PROP, _profiles(_profile(FW_PROP_2)))})
    facts = ff.text_facts(ws, _cfg(cfg))
    use = _use(FrameworkEvidence(source="direct", artifact=FW, version="1.0.0", where="pom.xml"))
    poms = [_pom("pom.xml", "shop")]
    assert ff.analysis_items(use, Cfg(), poms, None, facts=facts)[0].why
    capture = {"modules": ["com.example:shop"], "direct": {FW: "2.0.0"}}
    item = ff.analysis_items(use, Cfg(), poms, capture, facts=facts)[0]
    assert item.version == "2.0.0" and not item.why


# ------------------------------------------------------------------------------------------------ a jar and its module
def _jar(version="1.0.0", module="web/pom.xml", where="web/src/main/webapp/WEB-INF/lib/example-fw-core-1.0.0.jar"):
    return ff.FloorItem(artifact=FW, version=version, source="bundled", where=where, module=module)


def test_a_jar_is_set_aside_only_by_a_maven_item_of_its_own_module():
    same = _item("2.0.0", where="web/pom.xml")
    same.module = "web/pom.xml"
    assert ff.judge([same, _jar()], "2", "analysis").result == "ok"
    other = _item("2.0.0", where="lib/pom.xml")
    other.module = "lib/pom.xml"
    res = ff.judge([other, _jar()], "2", "analysis")
    assert res.result == "below" and [i.source for i in res.below_items] == ["bundled"]
    assert "(web/src/main/webapp/WEB-INF/lib/example-fw-core-1.0.0.jar); " in ff.abort_reason(res, "Example")
    assert "(bundled: web/src/main/webapp/WEB-INF/lib/example-fw-core-1.0.0.jar)" in ff.refusal_followup(res, "Example")
    # a jar whose module is unknown or an aggregator stays set aside beside any Maven item
    assert ff.judge([other, _jar(module="")], "2", "analysis").result == "ok"
    assert ff.judge([_jar(module="")], "2", "analysis").result == "below"
    # a range beside a stale jar of the same module stays unknown
    rng = _item("[1.0,3.0)", where="web/pom.xml")
    rng.module = "web/pom.xml"
    assert ff.judge([rng, _jar()], "2", "analysis").result == "unknown"


def test_the_module_of_an_item():
    poms = [PomInfo(path="pom.xml", group_id="com.example", artifact_id="shop", packaging="pom"),
            PomInfo(path="web/pom.xml", group_id="com.example", artifact_id="shop-web", packaging="war"),
            PomInfo(path="lib/pom.xml", group_id="com.example", artifact_id="shop-lib", packaging="jar")]
    use = _use(FrameworkEvidence(source="direct", artifact=FW, version="2.0.0", where="lib/pom.xml"),
               FrameworkEvidence(source="bundled", artifact=FW, version="1.0.0",
                                 where="web/src/main/webapp/WEB-INF/lib/example-fw-core-1.0.0.jar"),
               FrameworkEvidence(source="bundled", artifact=FW, version="1.0.0", where="tools/example-fw-core.jar"),
               FrameworkEvidence(source="transitive", artifact=FW, version="2.0.0", where="com.example:x",
                                 via=["a:b:1"]))
    items = ff.analysis_items(use, Cfg(), poms, None, build=["pom.xml", "web/pom.xml", "lib/pom.xml"])
    assert [i.module for i in items] == ["lib/pom.xml", "web/pom.xml", "", ""]


def test_ok_only_when_every_deciding_item_was_read():
    a, b = _item("2.0.0", where="a/pom.xml"), _item("${v}", where="b/pom.xml")
    assert ff.judge([a, b], "2", "analysis").result == "unknown"
    assert ff.judge([_item("1.0.0", where="a/pom.xml"), b], "2", "analysis").result == "below"
    doubted = ff.FloorItem(artifact=FW, version="2.0.0", source="direct", where="b/pom.xml", why="a <profile> sets x")
    assert ff.judge([a, doubted], "2", "analysis").result == "unknown"


def test_a_test_scope_from_the_management_entry(cfg, tmp_path):
    managed = ("<dependencyManagement><dependencies><dependency><groupId>com.example.fw</groupId>"
               "<artifactId>example-fw-core</artifactId><version>1.0.0</version><scope>test</scope></dependency>"
               "</dependencies></dependencyManagement>")
    pom = (f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>shop"
           f"</artifactId><version>1.0</version>{managed}<dependencies><dependency><groupId>com.example.fw</groupId>"
           "<artifactId>example-fw-core</artifactId></dependency></dependencies></project>")
    items, res = _judged(cfg, tmp_path, {"pom.xml": pom})
    assert items == [] and res.result == "not-found"
    compile_pom = pom.replace("<artifactId>example-fw-core</artifactId></dependency></dependencies></project>",
                              "<artifactId>example-fw-core</artifactId><scope>compile</scope></dependency>"
                              "</dependencies></project>")
    items, res = _judged(cfg, tmp_path, {"pom.xml": compile_pom}, "own-scope")
    assert res.result == "below"


def test_only_the_maven_config_the_build_reads_counts(cfg, tmp_path):
    root = (f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>shop</artifactId>"
            "<version>1.0</version><packaging>pom</packaging><modules><module>web</module></modules></project>")
    files = {"pom.xml": root, "web/pom.xml": _prop_pom("web", "${fw.version}", FW_PROP),
             "web/.mvn/maven.config": "-Dfw.version=2.0.0\n"}
    items, res = _judged(cfg, tmp_path, files)
    assert res.result == "below" and not items[0].why                      # Maven at the root never reads web/.mvn
    items, res = _judged(cfg, tmp_path, {**files, ".mvn/maven.config": "-Dfw.version=2.0.0\n"}, "root-mvn")
    assert res.result == "unknown" and items[0].why == ".mvn/maven.config sets ${fw.version}"


def test_a_parent_item_names_the_pom_that_inherits(cfg):
    from sbmig.report.i18n import tr_line
    item = ff.FloorItem(artifact=FW, version="1.0.0", source="parent", where="pom.xml")
    assert item.text() == f"{FW} 1.0.0 (parent of pom.xml)"
    res = ff.judge([item], "2", "analysis")
    assert "(parent of pom.xml)" in ff.abort_reason(res, "Example")
    line = ff.refusal_followup(res, "Example")
    assert tr_line("ko", line).endswith(f"{FW} 1.0.0 (`pom.xml`의 부모 pom)")
    assert "(parent of pom.xml)" in ff.log_line(res, "Example")
