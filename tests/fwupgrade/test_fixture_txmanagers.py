"""The end-to-end fixture `fw-upgrade-txmanagers` (docs/FW-UPGRADE.md section 6.4, scenario U53) still upgrades the way
its expected.json says: two transaction managers and a `<tx:annotation-driven>` that names one of them give the line
`spring.autoconfigure.exclude=<the transaction auto-configuration>` and one item `TX_MANAGERS`; the XML is not
edited for it. Unit speed (the helpers of `test_fixture_upgrade.py`); the real run is
`scripts/e2e.py --only fw-upgrade-txmanagers`."""
from __future__ import annotations

import json

import pytest

from tests.fwupgrade.test_fixture_upgrade import FIXTURES, props, upgrade, what

NAME = "fw-upgrade-txmanagers"
AUTO = "org.springframework.boot.transaction.autoconfigure.TransactionAutoConfiguration"
CTX = "src/main/resources/applicationContext.xml"


@pytest.fixture(scope="module")
def txm(tmp_path_factory):
    return upgrade(NAME, tmp_path_factory.mktemp("fwu-tx"))


def test_the_exclusion_line_and_one_item(txm):
    root, res, _asis, _s = txm
    assert props(root / "src/main/resources/application.properties")["spring.autoconfigure.exclude"] == AUTO
    assert what(res, "TX_MANAGERS") == ["declaration-kept: transactionManager, auditTransactionManager"]
    assert next(i.file for i in res.items if i.code == "TX_MANAGERS") == CTX


def test_the_datasource_moves_and_the_xml_keeps_both_managers_and_the_declaration(txm):
    root, res, asis, _s = txm
    xml = (root / CTX).read_text(encoding="utf-8")
    assert '<tx:annotation-driven transaction-manager="transactionManager"/>' in xml
    assert 'id="auditTransactionManager"' in xml and 'id="transactionManager"' in xml and "primary" not in xml
    assert "BasicDataSource" not in xml                           # the pool moved to spring.datasource.*
    assert what(res, "DATASOURCE_KEPT") == []


def test_expected_json_names_the_line_and_the_item():
    exp = json.loads((FIXTURES / NAME / "expected.json").read_text(encoding="utf-8"))["expect"]
    texts = json.dumps(exp["post_checks"])
    assert f"spring.autoconfigure.exclude={AUTO}" in texts and "TX_MANAGERS" in texts
