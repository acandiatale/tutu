"""The hand-over item `TX_MANAGERS` of the framework upgrade (docs/FW-UPGRADE.md section 6.4) in both reports: every
reason code of `sbmig.fwupgrade.transactions.TX_REASONS` has words in both tables, the Korean ones read as workplace
Korean, and an item lands in its own group with the manager names as code spans."""
from __future__ import annotations

import re

import pytest

from sbmig.fwupgrade.transactions import ITEM_CODE, TX_REASONS
from sbmig.report import render_markdown
from sbmig.report.guide_ko import UPGRADE_GROUPS_KO, UPGRADE_REASONS_KO, _upgrade_item_ko
from sbmig.report.markdown import UPGRADE_GROUPS_EN, UPGRADE_REASONS_EN, upgrade_item

from .test_framework_upgrade_report import EN_TITLE, KO_TITLE, info, report, section
from .test_report_i18n import _wording_problems

FILE = "src/main/resources/applicationContext.xml"


def test_every_transaction_reason_has_words_in_both_languages():
    assert set(TX_REASONS) <= set(UPGRADE_REASONS_KO) and set(TX_REASONS) <= set(UPGRADE_REASONS_EN)
    assert ITEM_CODE in {k for k, _, _ in UPGRADE_GROUPS_KO} and ITEM_CODE in {k for k, _, _ in UPGRADE_GROUPS_EN}


@pytest.mark.parametrize("code", TX_REASONS)
def test_transaction_reasons_read_as_korean_and_name_the_managers(code):
    assert not _wording_problems(UPGRADE_REASONS_KO[code])
    line = _upgrade_item_ko({"code": ITEM_CODE, "file": FILE, "what": f"{code}: mainTx, auditTx"}, ITEM_CODE)
    assert re.search(r"[가-힣]", line) and code not in line and "`mainTx, auditTx`" in line, line
    en = upgrade_item({"code": ITEM_CODE, "file": FILE, "what": f"{code}: mainTx, auditTx"})
    assert code not in en and "`mainTx, auditTx`" in en, en


def test_the_kept_declaration_names_the_property_and_the_replaced_one_names_the_class():
    kept = _upgrade_item_ko({"code": ITEM_CODE, "file": FILE, "what": "declaration-kept: a, b"}, ITEM_CODE)
    assert "`spring.autoconfigure.exclude`" in kept and "껐습니다" in kept
    replaced = upgrade_item({"code": ITEM_CODE, "file": FILE, "what": "declaration-replaced: a, b"})
    assert "`TransactionAutoConfiguration`" in replaced and "`spring.autoconfigure.exclude`" in replaced


def test_an_item_lands_in_its_group_in_both_reports():
    items = [{"code": ITEM_CODE, "file": FILE,
              "what": "declaration-kept: mainTx, auditTx; declarations-differ: mainTx, auditTx"}]
    r = report(up=info(items=items, items_total=1))
    ko = section(render_markdown(r, "ko"), KO_TITLE)
    title = next(t for k, t, _ in UPGRADE_GROUPS_KO if k == ITEM_CODE)
    assert f"**{title} (1건)**" in ko and "먼저 읽힌 선언만 적용되니" in ko and "declaration" not in ko
    en = section(render_markdown(r, "en"), EN_TITLE)
    assert f"- `{ITEM_CODE}` " in en and "only the declaration read first applies" in en
