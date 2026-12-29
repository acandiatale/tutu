"""The framework version floor judges what the upgrade is about to raise (docs/INTERFACES.md "v2.1z-gd"): when the
configured artifacts give no answer, the same artifact name under another group id is an item, and with no item at all
the declarations a planned upgrade raises are. An answer the configured artifacts already give never changes, a
version that cannot be read never refuses, and the journal's `source` says where an item came from."""
from __future__ import annotations

import json

import pytest

from sbmig.analyze import analyze_project
from sbmig.cli import run_exit_code
from sbmig.report.i18n import tr_line
from tests.fwupgrade.test_pipeline import write

from .fakes import FakeBuildRunner, ok_build
from .test_framework_floor_runs import NS, _unknown, pipeline  # noqa: F401 - the module's fixture is used here
from .test_intake_convert import MYBATIS
from .test_intake_upgrade import Lookup, _events, _orch, _ws, bom, cfg  # noqa: F401 - the module's fixtures
from .test_orchestrator import make_orch

OFFICIAL, TEAM = "com.example.fw", "com.example.team"
CORE, WEB = "example-fw-core", "example-fw-web"
KNOWN = Lookup({f"{g}:{a}": ["1.0", "6.0.0"] for g in (OFFICIAL, TEAM)
                for a in (CORE, WEB, "example-fw-parent")})


def _dep(g: str, a: str, version: str = "1.0", scope: str = "") -> str:
    return (f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId>"
            + (f"<version>{version}</version>" if version else "") + (f"<scope>{scope}</scope>" if scope else "")
            + "</dependency>")


def _pom(deps: str = "", extra: str = "", aid: str = "shop", packaging: str = "war") -> str:
    return (f"<project {NS}><modelVersion>4.0.0</modelVersion>{extra}<groupId>com.example</groupId>"
            f"<artifactId>{aid}</artifactId><version>1</version><packaging>{packaging}</packaging>"
            f"<dependencies>{deps}</dependencies></project>")


def _tree(tmp_path, pom: str, **more: str):
    src = tmp_path / "src/shop"
    write(src, "pom.xml", pom)
    write(src, "src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    write(src, "src/main/java/com/example/A.java", "package com.example;\nclass A {}\n")
    for rel, text in more.items():
        write(src, rel, text)
    return _ws(tmp_path, src)


def _set(cfg, pattern: str = f"{OFFICIAL}:example-fw-*", floor: str = "4", mode: str = "upgrade"):
    c = cfg.model_copy(deep=True)
    c.framework.artifacts = [pattern]
    c.framework.name = "Example"
    c.framework.min_supported_version = floor
    c.framework.mode = mode
    c.upgrade.min_version = "6.0.0"
    c.convert.versions = {MYBATIS: "3.0.5"}
    return c


def _run(cfg, ws, capture=None, **kw):
    if capture is not None:
        kw["effective_capture"] = capture
    orch = _orch(cfg, ws, KNOWN, analyzer=analyze_project, **kw)
    return orch, orch.run()


def _capture_of(direct: dict[str, str]):
    """An effective-pom capture of the one module `com.example:shop` with the versions Maven gives."""
    data = {"modules": ["com.example:shop"], "direct": direct, "managed": {},
            "by_module": {"com.example:shop": {"direct": direct, "managed": {}}}}

    def capture(ws, cfg, name: str = "depmgmt.json"):
        p = ws.run_dir / "logs" / f"effective-{name}"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")
        return p
    return capture


def _items(ws) -> list[tuple]:
    ev = _events(ws, "framework_floor")
    assert len(ev) == 1
    return [(i["artifact"], i["version"], i["source"], i["where"]) for i in ev[0]["items"]]


def _result(ws) -> str:
    return _events(ws, "framework_floor")[0]["result"]


def _assert_refused(orch, report, ws, artifact: str) -> None:
    assert _events(ws, "framework_upgrade_planned")[0]["from_version"] == "1.0"        # what the upgrade would raise
    assert _result(ws) == "below" and run_exit_code(report) == 3
    assert {"aborted", "framework-version-unsupported"} <= set(report.flags)
    assert "framework-project" not in report.flags and not _events(ws, "plan")
    assert orch.abort_reason == (
        f"the project uses {artifact} 1.0 (direct: pom.xml), an artifact of the Example framework; Example framework "
        f"projects are supported from version 4 — raise the framework to 4 or later and submit again "
        f"(framework.min_supported_version)")
    ko = tr_line("ko", orch.abort_reason)
    assert f"`{artifact}` 1.0, 직접 선언: pom.xml" in ko and "min_supported_version" not in ko
    first = report.manual_followups[0]
    assert f"{artifact} 1.0 (direct: pom.xml)" in first and "직접 선언" in tr_line("ko", first)


# ------------------------------------------------------------------ W1: the same artifact, another group id
def test_the_configured_artifact_under_another_group_id_is_refused(cfg, tmp_path):
    ws = _tree(tmp_path, _pom(_dep(TEAM, CORE)))
    orch, report = _run(_set(cfg), ws)
    _assert_refused(orch, report, ws, f"{TEAM}:{CORE}")
    assert _items(ws) == [(f"{TEAM}:{CORE}", "1.0", "direct-other-group", "pom.xml")]


def test_the_capture_decides_the_version_of_another_group_id(cfg, tmp_path):
    ws = _tree(tmp_path, _pom(_dep(TEAM, CORE, "1.0")))
    _, report = _run(_set(cfg), ws, _capture_of({f"{TEAM}:{CORE}": "5.0"}))
    assert _result(ws) == "ok" and "aborted" not in report.flags and not _unknown(report)
    assert _items(ws) == [(f"{TEAM}:{CORE}", "5.0", "direct-other-group", "pom.xml")]


@pytest.mark.parametrize("version,extra", [
    ("${fw.v}", ""),                                                                    # defined nowhere
    ("${fw.v}", "<properties><fw.v>1.0</fw.v></properties><profiles><profile><id>p</id><properties><fw.v>5.0</fw.v>"
                "</properties></profile></profiles>"),                                   # a profile can change it
])
def test_an_unreadable_version_under_another_group_id_is_never_refused(cfg, tmp_path, version, extra):
    ws = _tree(tmp_path, _pom(_dep(TEAM, CORE, version), extra))
    _, report = _run(_set(cfg), ws)
    assert _result(ws) == "unknown" and "aborted" not in report.flags
    assert len(_unknown(report)) == 1 and f"{TEAM}:{CORE} ${{fw.v}} (direct: pom.xml" in _unknown(report)[0]


def test_a_test_scope_or_an_artifact_the_tree_builds_is_no_item(cfg, tmp_path):
    ws = _tree(tmp_path / "t", _pom(_dep(TEAM, CORE, scope="test")))
    _run(_set(cfg, mode="reduced"), ws)
    assert (_result(ws), _items(ws)) == ("not-found", [])
    root = (f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>{TEAM}</groupId><artifactId>root</artifactId>"
            f"<version>1.0</version><packaging>pom</packaging><modules><module>core</module><module>web</module></modules>"
            "</project>")
    core = (f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>{TEAM}</groupId><artifactId>{CORE}</artifactId>"
            "<version>1.0</version></project>")
    ws = _tree(tmp_path / "o", root, **{"core/pom.xml": core, "web/pom.xml": _pom(_dep(TEAM, CORE), aid="web")})
    _run(_set(cfg, mode="reduced"), ws)
    assert (_result(ws), _items(ws)) == ("not-found", [])


def test_a_pattern_whose_artifact_is_only_a_star_names_no_other_group(cfg, tmp_path):
    ws = _tree(tmp_path, _pom(_dep("org.other", "anything", "1.0")))
    _, report = _run(_set(cfg, pattern=f"{OFFICIAL}:*", mode="reduced"), ws)
    assert (_result(ws), _items(ws)) == ("not-found", []) and "aborted" not in report.flags


def test_an_answer_of_the_configured_artifacts_never_changes(cfg, tmp_path):
    """A supported configured artifact beside the same name at 1.0 under another group id passes as before."""
    ws = _tree(tmp_path, _pom(_dep(OFFICIAL, CORE, "5.0") + _dep(TEAM, WEB, "1.0")))
    _, report = _run(_set(cfg), ws)
    assert _result(ws) == "ok" and "framework-version-unsupported" not in report.flags
    assert _items(ws) == [(f"{OFFICIAL}:{CORE}", "5.0", "direct", "pom.xml")]


def test_the_setting_empty_reads_nothing_wider(cfg, tmp_path, monkeypatch):
    from sbmig.analyze import framework_floor as ff

    def never(*a, **k):
        raise AssertionError("read with the setting empty")
    monkeypatch.setattr(ff, "other_group_items", never)
    monkeypatch.setattr(ff, "upgrade_family_items", never)
    ws = _tree(tmp_path, _pom(_dep(TEAM, CORE)))
    _, report = _run(_set(cfg, floor=""), ws)
    assert not _events(ws, "framework_floor") and "aborted" not in report.flags


def test_a_wider_reading_that_fails_never_refuses(cfg, tmp_path, monkeypatch):
    from sbmig.analyze import framework_floor as ff

    def broken(*a, **k):
        raise RuntimeError("unreadable")
    monkeypatch.setattr(ff, "other_group_items", broken)
    ws = _tree(tmp_path, _pom(_dep(TEAM, CORE)))
    _, report = _run(_set(cfg), ws)
    assert (_result(ws), _items(ws)) == ("unknown", []) and "aborted" not in report.flags


@pytest.mark.parametrize("maven,result", [(None, "below"), ("5.0", "ok")])
def test_convert_judges_another_group_id_at_intake(cfg, tmp_path, pipeline, maven, result):  # noqa: F811
    fake = pipeline()
    ws = _tree(tmp_path, _pom(_dep(TEAM, CORE)))
    kw = {"effective_capture": _capture_of({f"{TEAM}:{CORE}": maven})} if maven else {}
    orch = make_orch(_set(cfg, mode="convert"), ws, analyzer=analyze_project,
                     build=FakeBuildRunner(ws, fn=lambda w, c: ok_build()), **kw)
    report = orch.run()
    ev = _events(ws, "framework_floor")
    assert [(e["checked"], e["result"], e.get("capture", False)) for e in ev] == [("intake", result, bool(maven))]
    assert _items(ws) == [(f"{TEAM}:{CORE}", maven or "1.0", "direct-other-group", "pom.xml")]
    assert ("framework-version-unsupported" in report.flags) is (result == "below")
    assert bool(fake.calls) is (result == "ok")


# ------------------------------------------------------------------ W2: what the upgrade raises
def test_a_family_artifact_no_pattern_names_is_refused_when_the_upgrade_would_raise_it(cfg, tmp_path):
    ws = _tree(tmp_path, _pom(_dep(TEAM, WEB)))
    orch, report = _run(_set(cfg, pattern=f"{OFFICIAL}:{CORE}"), ws)
    _assert_refused(orch, report, ws, f"{TEAM}:{WEB}")
    assert _items(ws) == [(f"{TEAM}:{WEB}", "1.0", "upgrade-family", "pom.xml")]


def test_the_family_is_not_judged_without_a_planned_upgrade(cfg, tmp_path):
    ws = _tree(tmp_path, _pom(_dep(TEAM, WEB)))
    _, report = _run(_set(cfg, pattern=f"{OFFICIAL}:{CORE}", mode="reduced"), ws)
    assert (_result(ws), _items(ws)) == ("not-found", []) and "aborted" not in report.flags


def test_a_family_member_beside_a_configured_item_is_not_judged(cfg, tmp_path):
    """Also when the configured artifact cannot be read: the family is a fallback for no item at all."""
    for name, version, result in (("ok", "5.0", "ok"), ("unread", "${fw.v}", "unknown")):
        ws = _tree(tmp_path / name, _pom(_dep(OFFICIAL, CORE, version) + _dep(OFFICIAL, WEB, "1.0")))
        _, report = _run(_set(cfg, pattern=f"{OFFICIAL}:{CORE}"), ws)
        assert _result(ws) == result and "aborted" not in report.flags, name
        assert [i[0] for i in _items(ws)] == [f"{OFFICIAL}:{CORE}"], name


def test_a_family_declaration_only_a_profile_holds_is_unreadable(cfg, tmp_path):
    prof = f"<profiles><profile><id>p</id><dependencies>{_dep(TEAM, WEB)}</dependencies></profile></profiles>"
    ws = _tree(tmp_path, _pom("", prof))
    _, report = _run(_set(cfg, pattern=f"{OFFICIAL}:{CORE}"), ws)
    assert _result(ws) == "unknown" and "aborted" not in report.flags
    assert f"a <profile> declares or manages {TEAM}:{WEB}" in _unknown(report)[0]


def test_a_family_parent_outside_the_tree_is_judged(cfg, tmp_path):
    parent = (f"<parent><groupId>{TEAM}</groupId><artifactId>example-fw-parent</artifactId><version>1.0</version>"
              "<relativePath/></parent>")
    ws = _tree(tmp_path, _pom("", parent))
    orch, report = _run(_set(cfg, pattern=f"{OFFICIAL}:{CORE}"), ws)
    assert _result(ws) == "below" and "framework-version-unsupported" in report.flags
    assert _items(ws) == [(f"{TEAM}:example-fw-parent", "1.0", "upgrade-family-parent", "pom.xml")]
    assert "(parent of pom.xml)" in orch.abort_reason
    assert "`pom.xml`의 부모 pom" in tr_line("ko", orch.abort_reason)


# ------------------------------------------------------------------ two declarations whose version Maven gives
def test_two_declarations_without_a_version_are_judged_with_the_capture(cfg, tmp_path, caplog):
    """The check gave up with a TypeError at the second declaration, and the project below the floor went on."""
    managed = (f"<dependencyManagement><dependencies>{_dep(OFFICIAL, CORE)}{_dep(OFFICIAL, WEB)}</dependencies>"
               "</dependencyManagement>")
    ws = _tree(tmp_path, _pom(_dep(OFFICIAL, CORE, "") + _dep(OFFICIAL, WEB, ""), managed))
    _, report = _run(_set(cfg), ws, _capture_of({f"{OFFICIAL}:{CORE}": "1.0", f"{OFFICIAL}:{WEB}": "1.0"}))
    assert _result(ws) == "below" and "framework-version-unsupported" in report.flags
    assert [i[0] for i in _items(ws)] == [f"{OFFICIAL}:{CORE}", f"{OFFICIAL}:{WEB}"]
    assert not [r for r in caplog.records if "framework floor at analysis skipped" in r.getMessage()]
