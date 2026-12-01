"""The version tidy after the last passed build (docs/INTERFACES.md "v2.1z-cq"): the plan and its application.

The capture is built by hand in the shape of `sbmig.build.effective.load_effective`; the parent chain facts are a
monkeypatched `ParentChainFacts`. Real Maven checks the generated edits in `test_version_tidy_maven.py`."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.build import parent_chain
from sbmig.core.config import Config, load_config
from sbmig.restructure.pom_editor import PomEditor
from sbmig.restructure.version_tidy import (
    ALL_RELATIONS,
    apply_version_tidy,
    plan_version_tidy,
    relation_of,
)

from .helpers import HEAD, dep, make_ws

PARENT = "com.example:base-parent:4.0.0"
PARENT_XML = ("    <parent>\n        <groupId>com.example</groupId>\n        <artifactId>base-parent</artifactId>\n"
              "        <version>4.0.0</version>\n        <relativePath/>\n    </parent>\n")
CHAIN_MANAGED = {"org.example:lib-a": "2.0.0", "org.example:lib-b": "2.0.0", "org.example:lib-c": "2.0.0",
                 "org.example:lib-d": "2.0.0", "org.example:lib-m": "2.0.0", "org.example:lib-x": "2.0.0"}


@pytest.fixture()
def tcfg() -> Config:
    return load_config(overrides={"artifacts": {"parent": {"group_id": "com.example", "artifact_id": "base-parent",
                                                           "version": "4.0.0"},
                                                "mandatory": [{"group_id": "com.example", "artifact_id": "must",
                                                               "version": "4.0.0"}]}})


@pytest.fixture()
def chain(monkeypatch):
    facts = parent_chain.ParentChainFacts(
        roots=[PARENT], managed=dict(CHAIN_MANAGED), root_managed={PARENT: dict(CHAIN_MANAGED)},
        properties={"lib-x.version": "2.0.0", "other.version": "5.0"}, reaches_boot_bom=True)
    monkeypatch.setattr(parent_chain, "load_parent_chain_facts", lambda cfg: facts)
    return facts


def _pom(body: str, *, aid: str = "app", parent: str = PARENT_XML) -> str:
    return (HEAD + parent + f"    <groupId>com.acme</groupId>\n    <artifactId>{aid}</artifactId>\n"
            "    <version>1.0.0</version>\n" + body + "</project>\n")


def _deps(*items: str) -> str:
    return "    <dependencies>\n" + "".join(items) + "    </dependencies>\n"


def _capture(**modules: dict[str, str]) -> dict:
    by = {f"com.acme:{aid}": {"managed": dict(m), "direct": {}, "parent": None} for aid, m in modules.items()}
    merged: dict[str, str] = {}
    for m in modules.values():
        for k, v in m.items():
            merged.setdefault(k, v)
    return {"managed": merged, "direct": {}, "plugins": {}, "properties": {}, "parent": None,
            "modules": list(by), "by_module": by}


def _versions(ws, pom: str = "pom.xml", managed: bool = False) -> dict[str, str | None]:
    ed = PomEditor(ws.abs(pom))
    return {ed.gav_of(e).key: ed.gav_of(e).version for e in ed.dependency_elements(managed)}


def _rows(plan) -> dict[tuple[str, str], str]:
    return {(r.kind, r.key): r.relation for r in plan.rows}


# ---------------------------------------------------------------------------------------------------- relations
def test_relation_of_classifies_the_written_version_against_the_managed_one():
    assert relation_of("2.0.0", "2.0.0") == "same"
    assert relation_of("2.0", "2.0.0") == "same"
    assert relation_of("2.0.0", "1.9.0") == "older"
    assert relation_of("2.0.0", "2.1.0") == "newer"
    assert relation_of("2.0.0", "weird-x") == "unknown"
    assert relation_of("", "1.0") == "unknown"


def test_dependencies_are_classed_same_older_newer_unknown(tmp_path: Path, tcfg, chain):
    pom = _pom(_deps(dep("org.example", "lib-a", "2.0.0"), dep("org.example", "lib-b", "1.0.0"),
                     dep("org.example", "lib-c", "3.0.0"), dep("org.example", "lib-d", "custom-build"),
                     dep("org.example", "unmanaged", "1.0")))
    ws = make_ws(tmp_path, {"pom.xml": pom})
    plan = plan_version_tidy(ws, tcfg, _capture(app=CHAIN_MANAGED), mode="any")
    assert not plan.skipped and not plan.empty
    assert _rows(plan) == {("dependency", "org.example:lib-a"): "same", ("dependency", "org.example:lib-b"): "older",
                           ("dependency", "org.example:lib-c"): "newer",
                           ("dependency", "org.example:lib-d"): "unknown"}
    row = next(r for r in plan.rows if r.key == "org.example:lib-b")
    assert (row.pom, row.version, row.managed) == ("pom.xml", "1.0.0", "2.0.0")
    assert apply_version_tidy(ws, plan) == ["pom.xml"]
    v = _versions(ws)
    assert v["org.example:unmanaged"] == "1.0"                           # nobody manages it
    assert all(v[k] is None for k in ("org.example:lib-a", "org.example:lib-b", "org.example:lib-c",
                                      "org.example:lib-d"))


def test_mode_gte_plans_only_same_and_older(tmp_path: Path, tcfg, chain):
    pom = _pom(_deps(dep("org.example", "lib-a", "2.0.0"), dep("org.example", "lib-b", "1.0.0"),
                     dep("org.example", "lib-c", "3.0.0"), dep("org.example", "lib-d", "custom-build")))
    ws = make_ws(tmp_path, {"pom.xml": pom})
    plan = plan_version_tidy(ws, tcfg, _capture(app=CHAIN_MANAGED), mode="gte")
    assert set(_rows(plan).values()) == {"same", "older"}


def test_every_subset_of_classes_is_exact_and_classes_do_not_disturb_each_other(tmp_path: Path, tcfg, chain):
    pom = _pom("    <!-- keep me -->\n" + _deps(
        dep("org.example", "lib-a", "2.0.0"), "        <!-- between -->\n", dep("org.example", "lib-b", "1.0.0"),
        dep("org.example", "lib-c", "3.0.0"), dep("org.example", "lib-d", "custom-build")))
    ws = make_ws(tmp_path, {"pom.xml": pom})
    original = ws.abs("pom.xml").read_bytes()
    plan = plan_version_tidy(ws, tcfg, _capture(app=CHAIN_MANAGED), mode="any")
    apply_version_tidy(ws, plan)
    full = ws.abs("pom.xml").read_bytes()
    assert b"<!-- keep me -->" in full and b"<!-- between -->" in full
    assert apply_version_tidy(ws, plan) == []                           # a second application changes nothing
    for subset in [("same", "older"), ("same",), ()]:
        ws.abs("pom.xml").write_bytes(original)
        apply_version_tidy(ws, plan, relations=subset)
        v = _versions(ws)
        assert (v["org.example:lib-a"] is None) == ("same" in subset)
        assert (v["org.example:lib-b"] is None) == ("older" in subset)
        assert v["org.example:lib-c"] == "3.0.0" and v["org.example:lib-d"] == "custom-build"
    assert ws.abs("pom.xml").read_bytes() == original                    # () = nothing applied
    # applying the missing classes on top of a subset gives the full result
    apply_version_tidy(ws, plan, relations=("same",))
    apply_version_tidy(ws, plan, relations=("older", "newer", "unknown"))
    assert ws.abs("pom.xml").read_bytes() == full


def test_untouchable_dependencies_stay(tmp_path: Path, tcfg, chain):
    managed = {**CHAIN_MANAGED, "com.example:must": "4.0.0", "com.acme:other": "1.0.0"}
    pom = _pom(_deps(
        dep("com.example", "must", "3.0.0"),                                   # protected (mandatory)
        dep("com.acme", "other", "0.9.0"),                                     # a module of the reactor
        dep("org.example", "lib-a", "1.0.0", scope="system", extra="<systemPath>/x.jar</systemPath>\n"),
        dep("org.example", "lib-b", "1.0.0", extra="            <classifier>tests</classifier>\n"),
        dep("org.example", "lib-c", "1.0.0", extra="            <type>zip</type>\n"),
        dep("org.example", "lib-d", "${undefined.version}")))
    other = _pom("", aid="other")
    ws = make_ws(tmp_path, {"pom.xml": pom, "other/pom.xml": other})
    plan = plan_version_tidy(ws, tcfg, _capture(app=managed, other=managed), mode="any")
    assert plan.empty, plan.rows


def test_versions_inside_profiles_are_left(tmp_path: Path, tcfg, chain):
    """T9: no build of the run activates a profile it does not use, so nothing in <profiles> is edited."""
    body = ("    <profiles>\n        <profile>\n            <id>extra</id>\n"
            "            <properties>\n                <p.version>1.0.0</p.version>\n            </properties>\n"
            "            <dependencies>\n" + dep("org.example", "lib-b", "1.0.0")
            + "            </dependencies>\n        </profile>\n    </profiles>\n")
    ws = make_ws(tmp_path, {"pom.xml": _pom(_deps(dep("org.example", "lib-b", "1.0.0")) + body)})
    plan = plan_version_tidy(ws, tcfg, _capture(app=CHAIN_MANAGED), mode="any")
    assert [(r.kind, r.key, r.relation) for r in plan.rows] == [("dependency", "org.example:lib-b", "older")]
    apply_version_tidy(ws, plan)
    profile = ws.abs("pom.xml").read_text().split("<profiles>", 1)[1]
    assert "<version>1.0.0</version>" in profile and "<p.version>1.0.0</p.version>" in profile


# ---------------------------------------------------------------------------------------------------- management
def test_own_management_entry_shadowing_the_chain_goes_and_the_dependency_it_governs_follows(
        tmp_path: Path, tcfg, chain):
    """A dependency row's managed value is the capture's own value while the project's management stays (T2);
    when the entry that provides it has a planned row, the dependency takes that row's value and the higher class
    (probe p11)."""
    root = _pom("    <packaging>pom</packaging>\n    <modules>\n        <module>child</module>\n    </modules>\n"
                "    <dependencyManagement>\n        <dependencies>\n"
                + dep("org.example", "lib-m", "1.5.0")                   # older than the chain's 2.0.0
                + dep("org.example", "own-lib", "3.3.3")                 # nobody else manages it: stays
                + "        </dependencies>\n    </dependencyManagement>\n", aid="root")
    child_parent = ("    <parent>\n        <groupId>com.acme</groupId>\n        <artifactId>root</artifactId>\n"
                    "        <version>1.0.0</version>\n    </parent>\n")
    child = _pom(_deps(dep("org.example", "lib-m", "1.5.0"), dep("org.example", "own-lib", "3.0.0")),
                 aid="child", parent=child_parent)
    ws = make_ws(tmp_path, {"pom.xml": root, "child/pom.xml": child})
    eff = {**CHAIN_MANAGED, "org.example:lib-m": "1.5.0", "org.example:own-lib": "3.3.3"}  # own entries win
    plan = plan_version_tidy(ws, tcfg, _capture(root=eff, child=eff), mode="any")
    rows = {(r.pom, r.kind, r.key): r for r in plan.rows}
    m = rows[("pom.xml", "management", "org.example:lib-m")]
    assert (m.version, m.managed, m.relation) == ("1.5.0", "2.0.0", "older")
    d = rows[("child/pom.xml", "dependency", "org.example:lib-m")]
    assert (d.managed, d.relation) == ("2.0.0", "older")
    o = rows[("child/pom.xml", "dependency", "org.example:own-lib")]
    assert (o.managed, o.relation) == ("3.3.3", "older")
    assert ("pom.xml", "management", "org.example:own-lib") not in rows
    original = {q: ws.abs(q).read_bytes() for q in ("pom.xml", "child/pom.xml")}
    assert apply_version_tidy(ws, plan, relations=("same",)) == []      # the pair moves together
    assert {q: ws.abs(q).read_bytes() for q in original} == original
    apply_version_tidy(ws, plan)
    assert "org.example:lib-m" not in _versions(ws, managed=True)
    assert _versions(ws, managed=True)["org.example:own-lib"] == "3.3.3"
    assert _versions(ws, "child/pom.xml") == {"org.example:lib-m": None, "org.example:own-lib": None}


def test_management_entry_with_unknown_underneath_stays_with_a_note(tmp_path: Path, tcfg, chain):
    body = ("    <dependencyManagement>\n        <dependencies>\n"
            + dep("org.cloud", "cloud-dependencies", "2025.1.0", scope="import", extra="<type>pom</type>\n")
            + dep("org.cloud", "cloud-lib", "1.0.0")
            + "        </dependencies>\n    </dependencyManagement>\n")
    ws = make_ws(tmp_path, {"pom.xml": _pom(body)})
    plan = plan_version_tidy(ws, tcfg, _capture(app={"org.cloud:cloud-lib": "1.0.0"}), mode="any")
    assert plan.empty
    assert any("cloud-lib" in n and "org.cloud:cloud-dependencies" in n for n in plan.notes), plan.notes


def test_any_import_in_the_chain_leaves_every_own_management_entry(tmp_path: Path, tcfg, chain):
    """T2 (probe p5): the project's own BOM import can beat the inherited management, so the version under an own
    entry is unknown; the Boot BOM import of a project whose parent does not manage Boot included."""
    child_parent = ("    <parent>\n        <groupId>com.acme</groupId>\n        <artifactId>root</artifactId>\n"
                    "        <version>1.0.0</version>\n    </parent>\n")
    root = _pom("    <packaging>pom</packaging>\n    <modules>\n        <module>child</module>\n    </modules>\n"
                "    <dependencyManagement>\n        <dependencies>\n"
                + dep("org.springframework.boot", "spring-boot-dependencies", "4.1.0", scope="import",
                      extra="<type>pom</type>\n")
                + "        </dependencies>\n    </dependencyManagement>\n", aid="root")
    child = _pom("    <dependencyManagement>\n        <dependencies>\n" + dep("org.example", "lib-m", "1.0.0")
                 + "        </dependencies>\n    </dependencyManagement>\n" + _deps(dep("org.example", "lib-m", "1.0.0")),
                 aid="child", parent=child_parent)
    ws = make_ws(tmp_path, {"pom.xml": root, "child/pom.xml": child})
    eff = {**CHAIN_MANAGED, "org.example:lib-m": "1.0.0"}
    plan = plan_version_tidy(ws, tcfg, _capture(root=eff, child=eff), mode="any")
    assert [(r.kind, r.key, r.managed, r.relation) for r in plan.rows] == [
        ("dependency", "org.example:lib-m", "1.0.0", "same")]               # the capture's own value
    assert any("lib-m" in n and "spring-boot-dependencies" in n for n in plan.notes), plan.notes


def test_without_chain_facts_no_management_entry_is_removed(tmp_path: Path, tcfg):
    body = ("    <dependencyManagement>\n        <dependencies>\n" + dep("org.example", "lib-m", "1.0.0")
            + "        </dependencies>\n    </dependencyManagement>\n" + _deps(dep("org.example", "lib-m", "1.0.0")))
    ws = make_ws(tmp_path, {"pom.xml": _pom(body)})
    plan = plan_version_tidy(ws, tcfg, _capture(app={"org.example:lib-m": "1.0.0"}), mode="any")
    # the dependency version equals what the own entry gives: it goes; the entry stays (shadowed value unknown)
    assert _rows(plan) == {("dependency", "org.example:lib-m"): "same"}
    assert any("no parent chain facts" in n for n in plan.notes)


def test_dependency_whose_own_provider_disagrees_with_the_capture_is_left(tmp_path: Path, tcfg, chain):
    body = ("    <dependencyManagement>\n        <dependencies>\n" + dep("org.example", "own-lib", "1.0.0")
            + "        </dependencies>\n    </dependencyManagement>\n" + _deps(dep("org.example", "own-lib", "1.0.0")))
    ws = make_ws(tmp_path, {"pom.xml": _pom(body)})
    plan = plan_version_tidy(ws, tcfg, _capture(app={"org.example:own-lib": "9.9.9"}), mode="any")
    assert plan.empty
    assert any("own-lib" in n for n in plan.notes)


# ---------------------------------------------------------------------------------------------------- properties
def test_dead_property_goes_with_the_highest_class_of_its_references(tmp_path: Path, tcfg, chain):
    body = ("    <properties>\n        <old.version>1.0.0</old.version>\n        <new.version>3.0.0</new.version>\n"
            "        <shared.version>1.0.0</shared.version>\n    </properties>\n"
            + _deps(dep("org.example", "lib-b", "${old.version}"), dep("org.example", "lib-c", "${new.version}"),
                    dep("org.example", "lib-a", "${shared.version}"), dep("org.example", "lib-m", "${shared.version}")))
    ws = make_ws(tmp_path, {"pom.xml": _pom(body)})
    eff = {**CHAIN_MANAGED, "org.example:lib-a": "1.0.0"}                # lib-a: same, lib-m: older
    plan = plan_version_tidy(ws, tcfg, _capture(app=eff), mode="any")
    rows = _rows(plan)
    assert rows[("property", "old.version")] == "older"
    assert rows[("property", "new.version")] == "newer"
    assert rows[("property", "shared.version")] == "older"              # dead only once lib-m (older) is gone too
    original = ws.abs("pom.xml").read_bytes()
    apply_version_tidy(ws, plan, relations=("same",))
    props = PomEditor(ws.abs("pom.xml")).properties()
    assert set(props) == {"old.version", "new.version", "shared.version"}
    ws.abs("pom.xml").write_bytes(original)
    apply_version_tidy(ws, plan)
    assert "<properties>" not in ws.abs("pom.xml").read_text()          # the emptied block goes too


def test_chain_property_override_and_orphans(tmp_path: Path, tcfg, chain):
    body = ("    <properties>\n        <lib-x.version>1.0.0</lib-x.version>\n"
            "        <other.version>6.0</other.version>\n        <java.version>21</java.version>\n"
            "        <forgotten.version>4.2.7.RELEASE</forgotten.version>\n"
            "        <filtered.version>1.2.3</filtered.version>\n        <app.name>shop</app.name>\n"
            "    </properties>\n")
    files = {"pom.xml": _pom(body), "src/main/resources/application.properties": "v=${filtered.version}\n"}
    ws = make_ws(tmp_path, files)
    plan = plan_version_tidy(ws, tcfg, _capture(app=CHAIN_MANAGED), mode="any")
    rows = {r.key: r for r in plan.rows}
    assert (rows["lib-x.version"].relation, rows["lib-x.version"].managed) == ("older", "2.0.0")
    assert rows["other.version"].relation == "newer"                     # overrides the chain's 5.0 with 6.0
    assert rows["forgotten.version"].relation == "same"                  # orphan: nothing refers to it
    assert {"java.version", "filtered.version", "app.name"}.isdisjoint(rows)
    assert any("filtered.version" in n and "outside the poms" in n for n in plan.notes)


def test_referenced_override_is_kept_with_a_note(tmp_path: Path, tcfg, chain):
    body = ("    <properties>\n        <lib-x.version>1.0.0</lib-x.version>\n    </properties>\n"
            "    <build>\n        <finalName>app-${lib-x.version}</finalName>\n    </build>\n")
    ws = make_ws(tmp_path, {"pom.xml": _pom(body)})
    plan = plan_version_tidy(ws, tcfg, _capture(app=CHAIN_MANAGED), mode="any")
    assert plan.empty
    assert any("lib-x.version kept" in n for n in plan.notes)


# ---------------------------------------------------------------------------------------------------- skips
def test_skips_never_raise(tmp_path: Path, tcfg, chain):
    ws = make_ws(tmp_path, {"pom.xml": _pom(_deps(dep("org.example", "lib-b", "1.0.0"))),
                            "broken/pom.xml": "<project><unclosed></project>"})
    assert plan_version_tidy(ws, tcfg, None, mode="any").skipped == "no-capture"
    assert plan_version_tidy(ws, tcfg, {"managed": {"a:b": "1"}, "by_module": {}}, mode="any").skipped == "no-capture"
    assert plan_version_tidy(ws, tcfg, _capture(app=CHAIN_MANAGED), mode="off").skipped == "mode-off"
    plan = plan_version_tidy(ws, tcfg, _capture(app=CHAIN_MANAGED), mode="any")
    assert not plan.skipped and len(plan.rows) == 1
    assert any("broken/pom.xml" in n for n in plan.notes)


def test_a_pom_missing_from_the_capture_is_left(tmp_path: Path, tcfg, chain):
    ws = make_ws(tmp_path, {"pom.xml": _pom(_deps(dep("org.example", "lib-b", "1.0.0")))})
    plan = plan_version_tidy(ws, tcfg, _capture(somethingelse=CHAIN_MANAGED), mode="any")
    assert plan.empty
    assert any("not in the effective pom" in n for n in plan.notes)


def test_unexpected_failure_is_a_skip(tmp_path: Path, tcfg, chain, monkeypatch):
    ws = make_ws(tmp_path, {"pom.xml": _pom(_deps(dep("org.example", "lib-b", "1.0.0")))})
    import sbmig.restructure.version_tidy as vt

    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(vt, "pom_chain", boom)
    plan = plan_version_tidy(ws, tcfg, _capture(app=CHAIN_MANAGED), mode="any")
    assert plan.skipped == "error" and plan.empty


def test_rows_of_selects_by_relation(tmp_path: Path, tcfg, chain):
    ws = make_ws(tmp_path, {"pom.xml": _pom(_deps(dep("org.example", "lib-a", "2.0.0"),
                                                  dep("org.example", "lib-c", "3.0.0")))})
    plan = plan_version_tidy(ws, tcfg, _capture(app=CHAIN_MANAGED), mode="any")
    assert [r.key for r in plan.rows_of(("newer", "unknown"))] == ["org.example:lib-c"]
    assert len(plan.rows_of(ALL_RELATIONS)) == 2


# ---------------------------------------------------------------------------------------------------- MSA captures
def test_a_service_whose_capture_failed_is_left_whole(tmp_path: Path, tcfg, chain):
    """MSA: one capture per service, merged by_module only (top-level managed empty on purpose)."""
    body = ("    <properties>\n        <lib-x.version>1.0.0</lib-x.version>\n"
            "        <forgotten.version>1.2.3</forgotten.version>\n        <old.version>1.0.0</old.version>\n"
            "    </properties>\n"
            "    <dependencyManagement>\n        <dependencies>\n" + dep("org.example", "lib-m", "1.0.0")
            + "        </dependencies>\n    </dependencyManagement>\n"
            + _deps(dep("org.example", "lib-b", "${old.version}")))
    ws = make_ws(tmp_path, {"order/pom.xml": _pom(body, aid="order"), "pay/pom.xml": _pom(body, aid="pay")})
    eff = {**CHAIN_MANAGED, "org.example:lib-m": "1.0.0"}
    merged = {"managed": {}, "direct": {}, "plugins": {}, "properties": {}, "parent": None,
              "modules": ["com.acme:order"], "by_module": _capture(order=eff)["by_module"]}
    plan = plan_version_tidy(ws, tcfg, merged, mode="any")
    assert {r.pom for r in plan.rows} == {"order/pom.xml"}
    assert {(r.kind, r.key) for r in plan.rows} == {
        ("management", "org.example:lib-m"), ("dependency", "org.example:lib-b"), ("property", "lib-x.version"),
        ("property", "forgotten.version")}
    # `${old.version}` is still written in the untouched service: like the restructure, any reference keeps it
    assert any(n.startswith("pay/pom.xml: not in the effective pom") for n in plan.notes)


def test_poms_with_the_same_coordinates_are_left(tmp_path: Path, tcfg, chain):
    pom = _pom(_deps(dep("org.example", "lib-b", "1.0.0")), aid="common")
    ws = make_ws(tmp_path, {"a/pom.xml": pom, "b/pom.xml": pom})
    plan = plan_version_tidy(ws, tcfg, _capture(common=CHAIN_MANAGED), mode="any")
    assert plan.empty
    assert sum("same coordinates" in n for n in plan.notes) == 2


# ---------------------------------------------------------------------------------------------------- review T1 to T9
def _mgmt_body(*entries: str) -> str:
    return "    <dependencyManagement>\n        <dependencies>\n" + "".join(entries) \
        + "        </dependencies>\n    </dependencyManagement>\n"


@pytest.mark.parametrize("extra", [
    "            <scope>provided</scope>\n",
    "            <optional>true</optional>\n",
    ("            <exclusions>\n                <exclusion>\n                    <groupId>x</groupId>\n"
     "                    <artifactId>y</artifactId>\n                </exclusion>\n            </exclusions>\n"),
])
def test_t1_a_management_entry_with_more_than_coordinates_stays(tmp_path: Path, tcfg, chain, extra):
    ws = make_ws(tmp_path, {"pom.xml": _pom(_mgmt_body(dep("org.example", "lib-m", "1.0.0", extra=extra)))})
    plan = plan_version_tidy(ws, tcfg, _capture(app={**CHAIN_MANAGED, "org.example:lib-m": "1.0.0"}), mode="any")
    assert plan.empty
    assert any("lib-m" in n and "also carries" in n for n in plan.notes), plan.notes


def test_t4_the_edit_removes_the_plain_entry_not_its_test_jar_twin(tmp_path: Path, tcfg, chain):
    """Probe p9: a test-jar entry of the same g:a comes first."""
    twin = dep("org.example", "lib-m", "1.0.0", extra="            <type>test-jar</type>\n")
    ws = make_ws(tmp_path, {"pom.xml": _pom(_mgmt_body(twin, dep("org.example", "lib-m", "1.0.0")))})
    plan = plan_version_tidy(ws, tcfg, _capture(app={**CHAIN_MANAGED, "org.example:lib-m": "1.0.0"}), mode="any")
    assert [(r.kind, r.key) for r in plan.rows] == [("management", "org.example:lib-m")]
    apply_version_tidy(ws, plan)
    ed = PomEditor(ws.abs("pom.xml"))
    left = [ed.gav_of(e) for e in ed.dependency_elements(True)]
    assert [(g.key, g.type, g.version) for g in left] == [("org.example:lib-m", "test-jar", "1.0.0")]


def test_t3_a_dependency_held_by_an_override_property_takes_the_chain_value_and_its_class(
        tmp_path: Path, tcfg, chain):
    """Probe p8: `${lib-x.version}` overrides the chain's 2.0.0 with 2.5.0 and the capture says 2.5.0; once the
    property goes, Maven resolves the chain's 2.0.0, so the dependency row says newer, like the property row."""
    body = ("    <properties>\n        <lib-x.version>2.5.0</lib-x.version>\n    </properties>\n"
            + _deps(dep("org.example", "lib-x", "${lib-x.version}")))
    ws = make_ws(tmp_path, {"pom.xml": _pom(body)})
    plan = plan_version_tidy(ws, tcfg, _capture(app={**CHAIN_MANAGED, "org.example:lib-x": "2.5.0"}), mode="any")
    rows = {(r.kind, r.key): r for r in plan.rows}
    d, pr = rows[("dependency", "org.example:lib-x")], rows[("property", "lib-x.version")]
    assert (d.version, d.managed, d.relation) == ("2.5.0", "2.0.0", "newer")
    assert (pr.version, pr.managed, pr.relation) == ("2.5.0", "2.0.0", "newer")
    original = ws.abs("pom.xml").read_bytes()
    apply_version_tidy(ws, plan, relations=("same", "older"))
    assert ws.abs("pom.xml").read_bytes() == original                    # the pair goes back together
    # gte keeps the override (newer), so the version written through it stays what Maven resolves: `same`
    gte = plan_version_tidy(ws, tcfg, _capture(app={**CHAIN_MANAGED, "org.example:lib-x": "2.5.0"}), mode="gte")
    assert [(r.kind, r.managed, r.relation) for r in gte.rows] == [("dependency", "2.5.0", "same")]


def test_t3_an_older_override_makes_its_dependency_older(tmp_path: Path, tcfg, chain):
    body = ("    <properties>\n        <lib-x.version>1.0.0</lib-x.version>\n    </properties>\n"
            + _deps(dep("org.example", "lib-x", "${lib-x.version}")))
    ws = make_ws(tmp_path, {"pom.xml": _pom(body)})
    plan = plan_version_tidy(ws, tcfg, _capture(app={**CHAIN_MANAGED, "org.example:lib-x": "1.0.0"}), mode="any")
    assert {(r.kind, r.managed, r.relation) for r in plan.rows} == {("dependency", "2.0.0", "older"),
                                                                      ("property", "2.0.0", "older")}


def test_t9_a_dependency_a_plugin_names_with_a_version_is_left(tmp_path: Path, tcfg, chain):
    """Probe p3: the processor path keeps its version, so the dependency keeps its own."""
    build = ("    <build>\n        <plugins>\n            <plugin>\n"
             "                <groupId>org.apache.maven.plugins</groupId>\n"
             "                <artifactId>maven-compiler-plugin</artifactId>\n                <configuration>\n"
             "                    <annotationProcessorPaths>\n                        <path>\n"
             "                            <groupId>org.example</groupId>\n"
             "                            <artifactId>lib-b</artifactId>\n"
             "                            <version>1.0.0</version>\n                        </path>\n"
             "                    </annotationProcessorPaths>\n                </configuration>\n"
             "                <dependencies>\n" + dep("org.example", "lib-c", "1.0.0")
             + "                </dependencies>\n            </plugin>\n        </plugins>\n    </build>\n")
    body = _deps(dep("org.example", "lib-b", "1.0.0"), dep("org.example", "lib-c", "1.0.0"),
                 dep("org.example", "lib-a", "1.0.0")) + build
    ws = make_ws(tmp_path, {"pom.xml": _pom(body)})
    plan = plan_version_tidy(ws, tcfg, _capture(app=CHAIN_MANAGED), mode="any")
    assert [r.key for r in plan.rows] == ["org.example:lib-a"]
    assert sum("a plugin of the same pom names it" in n for n in plan.notes) == 2
    apply_version_tidy(ws, plan)
    assert ws.abs("pom.xml").read_text().count("<version>1.0.0</version>") == 5   # project, plugin x2, lib-b, lib-c


def test_t7_the_pom_scan_says_whether_anything_can_be_planned(tmp_path: Path, tcfg):
    from sbmig.restructure.version_tidy import has_tidy_candidates
    nothing = _pom(_deps(dep("org.example", "lib-a"), dep("com.example", "must", "4.0.0"),
                         dep("org.example", "lib-b", "1.0", extra="            <classifier>x</classifier>\n"))
                   + _mgmt_body(dep("org.example", "lib-m", "1.0.0", scope="provided"),
                                dep("org.cloud", "bom", "1", scope="import", extra="<type>pom</type>\n"))
                   + "    <properties>\n        <java.version>21</java.version>\n"
                     "        <app.name>shop</app.name>\n    </properties>\n")
    ws = make_ws(tmp_path, {"pom.xml": nothing}, "nothing")
    assert has_tidy_candidates(ws, tcfg, mode="any") is False
    for body, name in [(_deps(dep("org.example", "lib-a", "1.0")), "dep"),
                       (_mgmt_body(dep("org.example", "lib-m", "1.0.0")), "mgmt"),
                       ("    <properties>\n        <x.version>abc</x.version>\n    </properties>\n", "prop"),
                       ("    <properties>\n        <x>1.2.3</x>\n    </properties>\n", "value")]:
        ws = make_ws(tmp_path, {"pom.xml": _pom(body)}, name)
        assert has_tidy_candidates(ws, tcfg, mode="any") is True, name
        assert has_tidy_candidates(ws, tcfg, mode="off") is False
    ws = make_ws(tmp_path, {"pom.xml": "<project><unclosed></project>"}, "broken")
    assert has_tidy_candidates(ws, tcfg, mode="any") is False                # nothing readable: nothing to tidy


def test_t7_a_failing_scan_answers_true(tmp_path: Path, tcfg, monkeypatch):
    import sbmig.restructure.version_tidy as vt
    ws = make_ws(tmp_path, {"pom.xml": _pom("")})
    monkeypatch.setattr(vt, "protected_keys", lambda cfg: (_ for _ in ()).throw(RuntimeError("boom")))
    assert vt.has_tidy_candidates(ws, tcfg, mode="any") is True



def test_p11_a_dependency_and_its_own_entry_in_one_pom(tmp_path: Path, tcfg, chain):
    body = (_mgmt_body(dep("org.example", "lib-m", "1.5.0")) + _deps(dep("org.example", "lib-m", "1.5.0")))
    ws = make_ws(tmp_path, {"pom.xml": _pom(body)})
    plan = plan_version_tidy(ws, tcfg, _capture(app={**CHAIN_MANAGED, "org.example:lib-m": "1.5.0"}), mode="any")
    assert {(r.kind, r.version, r.managed, r.relation) for r in plan.rows} == {
        ("management", "1.5.0", "2.0.0", "older"), ("dependency", "1.5.0", "2.0.0", "older")}


def test_p10_an_override_reached_through_another_property_is_resolved(tmp_path: Path, tcfg, chain):
    body = ("    <properties>\n        <my.x>2.5.0</my.x>\n        <lib-x.version>${my.x}</lib-x.version>\n"
            "    </properties>\n" + _deps(dep("org.example", "lib-x", "${lib-x.version}")))
    ws = make_ws(tmp_path, {"pom.xml": _pom(body)})
    plan = plan_version_tidy(ws, tcfg, _capture(app={**CHAIN_MANAGED, "org.example:lib-x": "2.5.0"}), mode="any")
    assert {(r.kind, r.key, r.version, r.managed, r.relation) for r in plan.rows} == {
        ("dependency", "org.example:lib-x", "2.5.0", "2.0.0", "newer"),
        ("property", "lib-x.version", "2.5.0", "2.0.0", "newer"),
        ("property", "my.x", "2.5.0", "", "newer")}                  # dead once lib-x.version is gone
    original = ws.abs("pom.xml").read_bytes()
    assert apply_version_tidy(ws, plan, relations=("same", "older")) == []
    apply_version_tidy(ws, plan)
    assert "<properties>" not in ws.abs("pom.xml").read_text()
    ws.abs("pom.xml").write_bytes(original)


def test_p10_an_override_whose_value_cannot_be_resolved_is_left(tmp_path: Path, tcfg, chain):
    body = ("    <properties>\n        <lib-x.version>${not.defined}</lib-x.version>\n    </properties>\n"
            + _deps(dep("org.example", "lib-y", "1.0")))
    ws = make_ws(tmp_path, {"pom.xml": _pom(body)})
    plan = plan_version_tidy(ws, tcfg, _capture(app=CHAIN_MANAGED), mode="any")
    assert plan.empty
    assert any("lib-x.version kept: its value ${not.defined} cannot be resolved" in n for n in plan.notes)
