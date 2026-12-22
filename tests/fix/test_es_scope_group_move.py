"""v2.1z-es review R5: after the upgrade moved the framework declaration to the official group id (rule P2g,
`upgrade.group_id`), the fix loop's "Scope of this run" names the coordinate the pom now declares, not the one the
analysis found before the upgrade. A run without a move gets the same facts as before."""
from __future__ import annotations

from sbmig.core.models import FrameworkEvidence
from sbmig.loop.upgrade import declared_after_upgrade
from tests.fix.test_upgrade_scope_prompt import _info, _upgraded
from tests.loop.fakes import FakeFixer
from tests.loop.test_fixloop_framework import fw_cfg, fw_pom
from tests.loop.test_v21l_versions import _ws, make_loop, pom_build

SYS = "com.example.sys:example-fw-core"


def _info_moved(items):
    u = _info()
    u.items = items
    return u


def test_declared_after_upgrade_reads_the_group_changed_items():
    moved = _info_moved([{"code": "GROUP_CHANGED", "file": "APP/WEB/pom.xml", "what": SYS}])
    assert declared_after_upgrade(SYS, moved, "com.example.fw") == "com.example.fw:example-fw-core"
    for what in (f"merged: {SYS}", f"duplicate: {SYS}"):
        u = _info_moved([{"code": "GROUP_CHANGED", "file": "pom.xml", "what": what}])
        assert declared_after_upgrade(SYS, u, "com.example.fw") == "com.example.fw:example-fw-core"
    # no move recorded, another artifact moved, no official group, not applied, no record: unchanged
    assert declared_after_upgrade(SYS, _info(), "com.example.fw") == SYS
    other = _info_moved([{"code": "GROUP_CHANGED", "file": "pom.xml", "what": "com.example.sys:example-fw-web"}])
    assert declared_after_upgrade(SYS, other, "com.example.fw") == SYS
    assert declared_after_upgrade(SYS, moved, "") == SYS
    assert declared_after_upgrade(SYS, None, "com.example.fw") == SYS
    moved.upgraded = False
    assert declared_after_upgrade(SYS, moved, "com.example.fw") == SYS


def test_scope_fact_names_the_declared_coordinate_after_a_move(cfg, tmp_path):
    c = fw_cfg(cfg)
    c.upgrade.group_id = "com.example.fw"
    ev = FrameworkEvidence(source="direct", artifact=SYS, version="1.0.0", where="APP/WEB/pom.xml")
    loop = _upgraded(make_loop(c, _ws(tmp_path, {"pom.xml": fw_pom()}), FakeFixer(), pom_build()), "2.0.0", "4.1.0", ev)
    before = loop._scope_facts()
    assert f"framework artifact {SYS} 2.0.0 (direct: APP/WEB/pom.xml) — never change its version, never remove or " \
           "replace it" in before                                  # no move recorded: as before
    loop.upgrade.items = [{"code": "GROUP_CHANGED", "file": "APP/WEB/pom.xml", "what": SYS}]
    after = loop._scope_facts()
    assert ("framework artifact com.example.fw:example-fw-core 2.0.0 (direct: APP/WEB/pom.xml) — never change its "
            "version, never remove or replace it") in after
    assert "com.example.sys" not in " ".join(after)
    assert [x for x in after if not x.startswith("framework artifact")] == \
        [x for x in before if not x.startswith("framework artifact")]
