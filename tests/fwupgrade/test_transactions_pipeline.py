"""docs/FW-UPGRADE.md section 6.4 through the pipeline (no Maven): the property line and the item `TX_MANAGERS` a
web module gets, the one `spring.autoconfigure.exclude` key shared with the "no datasource" exclusion, a key the
project already sets, a carried dispatcher file as a seen file, a Boot-style module left alone, and fewer than two
managers giving exactly the edits of an upgrade without this rule."""
from __future__ import annotations

import pytest

from sbmig.fwupgrade import transactions
from sbmig.fwupgrade.rules import load_rules
from tests.fwupgrade.test_pipeline import (
    CORE_BEANS,
    DAO_BEANS,
    DECL,
    FW,
    MVC,
    QUERY_BEANS,
    classic,
    datasource,
    props_of,
    run,
    servlet,
    web_xml,
    write,
)

AUTO = "org.springframework.boot.transaction.autoconfigure.TransactionAutoConfiguration"
NO_DS = ("org.springframework.boot.jdbc.autoconfigure.DataSourceAutoConfiguration,"
         "org.springframework.boot.jdbc.autoconfigure.DataSourceTransactionManagerAutoConfiguration")
CTX = "src/main/resources/applicationContext.xml"
PROPS = "src/main/resources/application.properties"
TX_BEANS = ('<beans xmlns="http://www.springframework.org/schema/beans" '
            'xmlns:tx="http://www.springframework.org/schema/tx">\n')
AUDIT = ('  <bean id="auditTx" class="org.springframework.jdbc.datasource.DataSourceTransactionManager">\n'
         '    <property name="dataSource" ref="shopDataSource"/>\n  </bean>\n')


@pytest.fixture
def rules():
    return load_rules("Example")


def ctx(*parts: str) -> str:
    return DECL + TX_BEANS + "".join(parts) + "</beans>\n"


def shop(root, *parts: str, **kw):
    classic(root, json=False, **kw)
    write(root, CTX, ctx(*parts))
    return root


def tx_items(res) -> list[str]:
    return [i.what for i in res.items if i.code == "TX_MANAGERS"]


def test_two_managers_and_a_declaration_write_the_exclusion_and_one_item(tmp_path, rules):
    root = shop(tmp_path, CORE_BEANS, datasource(), QUERY_BEANS, DAO_BEANS, AUDIT,
                '  <tx:annotation-driven transaction-manager="transactionManager"/>\n')
    res = run(root, rules)
    assert res.errors == []
    assert props_of(res)["spring.autoconfigure.exclude"] == AUTO
    assert tx_items(res) == ["declaration-kept: transactionManager, auditTx"]
    item = next(i for i in res.items if i.code == "TX_MANAGERS")
    assert item.file == CTX
    text = next(e.data for e in res.edits if e.path == PROPS).decode("utf-8")
    assert "# 트랜잭션 관리자가 여럿이라 XML의 tx:annotation-driven 선언을 쓰도록 트랜잭션 자동 설정을 끈다\n" in text
    # the XML is not edited for this: the declaration and both managers are where they were
    xml = next(e.data for e in res.edits if CTX in (e.path, e.dest)).decode("utf-8")
    assert '<tx:annotation-driven transaction-manager="transactionManager"/>' in xml and 'id="auditTx"' in xml
    assert "primary" not in xml


def test_the_switched_off_rule_writes_no_line_and_names_the_replaced_declaration(tmp_path):
    root = shop(tmp_path, CORE_BEANS, datasource(), QUERY_BEANS, DAO_BEANS, AUDIT,
                "  <tx:annotation-driven/>\n")
    res = run(root, load_rules("Example", {"boot": {"tx_declared_excludes": None}}))
    assert "spring.autoconfigure.exclude" not in props_of(res)
    assert tx_items(res) == ["declaration-replaced: transactionManager, auditTx"]


def test_two_managers_without_a_declaration_get_the_item_only(tmp_path, rules):
    root = shop(tmp_path, CORE_BEANS, datasource(), QUERY_BEANS, DAO_BEANS, AUDIT)
    res = run(root, rules)
    assert "spring.autoconfigure.exclude" not in props_of(res)
    assert tx_items(res) == ["no-declaration: transactionManager, auditTx"]


def test_with_no_datasource_the_exclusion_is_one_key_holding_both_lists(tmp_path, rules):
    managers = ('  <bean id="mainTx" class="com.example.shop.tx.LabelledTransactionManager"/>\n'
                '  <bean id="auditTx" class="com.example.shop.tx.LabelledTransactionManager"/>\n'
                '  <tx:annotation-driven transaction-manager="mainTx"/>\n')
    root = shop(tmp_path, CORE_BEANS, managers)
    res = run(root, rules)
    text = next(e.data for e in res.edits if e.path == PROPS).decode("utf-8")
    assert text.count("spring.autoconfigure.exclude=") == 1
    assert props_of(res)["spring.autoconfigure.exclude"] == f"{NO_DS},{AUTO}"
    assert "# DataSource 빈이 없어서 datasource 자동 설정을 끄고, 트랜잭션 관리자가 여럿이라" in text
    assert "# DataSource 빈이 없어서 datasource 자동 설정을 끈다\n" not in text
    assert tx_items(res) == ["declaration-kept: mainTx, auditTx"]


def test_a_key_the_project_already_sets_is_left_and_the_declaration_is_called_replaced(tmp_path, rules):
    root = shop(tmp_path, CORE_BEANS, datasource(), QUERY_BEANS, DAO_BEANS, AUDIT, "  <tx:annotation-driven/>\n")
    write(root, PROPS, "spring.autoconfigure.exclude=com.example.Other\n")
    res = run(root, rules)
    assert props_of(res)["spring.autoconfigure.exclude"] == "com.example.Other"
    assert tx_items(res) == ["declaration-replaced: transactionManager, auditTx"]


def test_a_key_the_project_already_sets_with_our_class_keeps_the_declaration(tmp_path, rules):
    root = shop(tmp_path, CORE_BEANS, datasource(), QUERY_BEANS, DAO_BEANS, AUDIT, "  <tx:annotation-driven/>\n")
    write(root, PROPS, f"spring.autoconfigure.exclude=com.example.Other, {AUTO}\n")
    res = run(root, rules)
    assert props_of(res)["spring.autoconfigure.exclude"] == f"com.example.Other, {AUTO}"
    assert tx_items(res) == ["declaration-kept: transactionManager, auditTx"]
    assert not any(i.code == "WEB_FOLLOWUP" and "already-set" in i.what for i in res.items)


def test_a_carried_dispatcher_file_is_seen(tmp_path, rules):
    carried = MVC.replace("</beans>\n", f'  <bean id="localeInterceptor" class="{FW}.mvc.ExampleSimpleController"/>\n'
                                        '  <bean id="auditTx" class="com.example.shop.tx.AuditTransactionManager"/>\n'
                                        "</beans>\n")
    root = shop(tmp_path, CORE_BEANS, datasource(), QUERY_BEANS, DAO_BEANS, "  <tx:annotation-driven/>\n")
    write(root, "src/main/webapp/WEB-INF/web.xml", web_xml(servlet("action", "*.mvc") + servlet("admin", "*.adm")))
    write(root, "src/main/webapp/WEB-INF/admin-servlet.xml", carried)
    res = run(root, rules)
    assert any(i.code == "DISPATCHER_CARRIED" for i in res.items)
    assert tx_items(res) == ["declaration-kept: transactionManager, auditTx"]


def test_a_boot_style_module_is_not_looked_at(tmp_path, rules):
    root = shop(tmp_path, CORE_BEANS, datasource(), QUERY_BEANS, DAO_BEANS, AUDIT, "  <tx:annotation-driven/>\n")
    write(root, "src/main/java/com/example/shop/ShopApp.java",
          "package com.example.shop;\n\n@org.springframework.boot.autoconfigure.SpringBootApplication\n"
          "public class ShopApp {}\n")
    res = run(root, rules)
    assert tx_items(res) == []
    assert not any(e.path == PROPS for e in res.edits)


@pytest.mark.parametrize("parts", [
    (CORE_BEANS, datasource(), QUERY_BEANS, DAO_BEANS, '  <tx:annotation-driven/>\n'),
    (CORE_BEANS, datasource(), QUERY_BEANS, DAO_BEANS),
    (CORE_BEANS, datasource(), QUERY_BEANS, DAO_BEANS,
     AUDIT.replace('id="auditTx"', 'id="auditTx" primary="true"').replace("auditTx", "transactionManager2"),
     '  <tx:annotation-driven transaction-manager="transactionManager2"/>\n'),
], ids=["one-manager-declared", "one-manager", "named-primary"])
def test_nothing_to_do_gives_the_edits_of_an_upgrade_without_the_rule(tmp_path, rules, monkeypatch, parts):
    a = run(shop(tmp_path / "a", *parts), rules)
    monkeypatch.setattr(transactions, "decide", lambda sv, r: transactions.TxDecision())
    b = run(shop(tmp_path / "b", *parts), rules)
    assert tx_items(a) == [] and a.errors == []
    assert [(e.kind, e.path, e.dest, e.data) for e in a.edits] == [(e.kind, e.path, e.dest, e.data) for e in b.edits]
    assert [(i.code, i.file, i.what) for i in a.items] == [(i.code, i.file, i.what) for i in b.items]
