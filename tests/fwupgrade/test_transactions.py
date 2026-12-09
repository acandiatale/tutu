"""docs/FW-UPGRADE.md section 6.4: the survey of transaction managers and `<tx:annotation-driven>` declarations in
the seen Spring XML files, and the decision per web module (`sbmig/fwupgrade/transactions.py`)."""
from __future__ import annotations

import time

import pytest

from sbmig.fwupgrade import transactions as tx
from sbmig.fwupgrade.rules import load_rules

AUTO = "org.springframework.boot.transaction.autoconfigure.TransactionAutoConfiguration"
DSTM = "org.springframework.jdbc.datasource.DataSourceTransactionManager"
HEAD = ('<?xml version="1.0" encoding="UTF-8"?>\n'
        '<beans xmlns="http://www.springframework.org/schema/beans"\n'
        '       xmlns:tx="http://www.springframework.org/schema/tx"\n'
        '       xmlns:mvc="http://www.springframework.org/schema/mvc"\n'
        '       xmlns:p="http://www.springframework.org/schema/p"\n'
        '       xmlns:c="http://www.springframework.org/schema/c">\n')


@pytest.fixture(scope="module")
def rules():
    return load_rules("Example")


def xml(*parts: str, head: str = HEAD) -> bytes:
    return (head + "".join(parts) + "</beans>\n").encode("utf-8")


def mgr(name: str, cls: str = DSTM, extra: str = "") -> str:
    return f'  <bean id="{name}" class="{cls}"{extra}><property name="dataSource" ref="ds"/></bean>\n'


def decl(name: str | None = None, local: str = "annotation-driven", prefix: str = "tx") -> str:
    attr = f' transaction-manager="{name}"' if name is not None else ""
    return f"  <{prefix}:{local}{attr}/>\n"


def run(rules, *files: bytes, paths: list[str] | None = None):
    names = paths or [f"ctx{i}.xml" for i in range(len(files))]
    sv = tx.survey(list(zip(names, files)), rules)
    return sv, tx.decide(sv, rules)


def names(sv) -> list[str]:
    return [m.name for m in sv.managers]


# ------------------------------------------------------------------------------------------------ decision
def test_two_managers_and_a_declaration_switch_the_auto_configuration_off(rules):
    sv, d = run(rules, xml(mgr("mainTx"), mgr("auditTx"), decl("mainTx")))
    assert names(sv) == ["mainTx", "auditTx"]
    assert d.reason == "declaration-kept" and d.excludes == [AUTO]
    assert d.what() == "declaration-kept: mainTx, auditTx" and d.file == "ctx0.xml"


def test_one_manager_with_a_declaration_is_nothing(rules):
    sv, d = run(rules, xml(mgr("mainTx"), decl("mainTx")))
    assert names(sv) == ["mainTx"] and d.reason == "" and d.excludes == []


def test_no_manager_is_nothing(rules):
    _sv, d = run(rules, xml('  <bean id="shopDao" class="com.example.ShopDao"/>\n'))
    assert d.reason == "" and d.managers == []


def test_two_managers_without_a_declaration_is_an_item_only(rules):
    sv, d = run(rules, xml(mgr("mainTx"), mgr("auditTx")))
    assert d.reason == "no-declaration" and d.excludes == [] and d.what() == "no-declaration: mainTx, auditTx"


def test_the_named_manager_as_the_only_primary_is_nothing(rules):
    _sv, d = run(rules, xml(mgr("mainTx", extra=' primary="true"'), mgr("auditTx"), decl("mainTx")))
    assert d.reason == ""


def test_the_other_manager_primary_still_switches_off(rules):
    _sv, d = run(rules, xml(mgr("mainTx"), mgr("auditTx", extra=' primary="true"'), decl("mainTx")))
    assert d.reason == "declaration-kept"


def test_two_primaries_still_switch_off(rules):
    _sv, d = run(rules, xml(mgr("mainTx", extra=' primary="true"'), mgr("auditTx", extra=' primary="true"'),
                            decl("mainTx")))
    assert d.reason == "declaration-kept"


def test_a_bare_declaration_names_transaction_manager(rules):
    sv, d = run(rules, xml(mgr("transactionManager"), mgr("auditTx"), decl()))
    assert sv.declarations == [("ctx0.xml", "transactionManager")]
    assert d.reason == "declaration-kept" and names(sv) == ["transactionManager", "auditTx"]


def test_declarations_that_name_different_managers_say_so(rules):
    _sv, d = run(rules, xml(mgr("mainTx"), mgr("auditTx"), decl("mainTx")), xml(decl("auditTx")))
    assert d.differ == ["mainTx", "auditTx"]
    assert d.what() == "declaration-kept: mainTx, auditTx; declarations-differ: mainTx, auditTx"


def test_the_primary_rule_needs_every_declaration_to_name_the_primary(rules):
    _sv, d = run(rules, xml(mgr("mainTx", extra=' primary="true"'), mgr("auditTx"), decl("mainTx")),
                 xml(decl("auditTx")))
    assert d.reason == "declaration-kept" and d.differ == ["mainTx", "auditTx"]


def test_switched_off_rules_name_the_replaced_declaration():
    off = load_rules("Example", {"boot": {"tx_declared_excludes": None}})
    _sv, d = run(off, xml(mgr("mainTx"), mgr("auditTx"), decl("mainTx")))
    assert d.reason == "declaration-replaced" and d.excludes == []
    assert d.what() == "declaration-replaced: mainTx, auditTx"


def test_an_empty_list_in_the_rules_is_switched_off(rules):
    data = dict(rules.data)
    data["boot"] = {**data["boot"], "tx_declared_excludes": []}
    empty = type(rules)(rules.name, data)
    assert tx.tx_excludes(empty) == []
    _sv, d = run(empty, xml(mgr("mainTx"), mgr("auditTx"), decl("mainTx")))
    assert d.reason == "declaration-replaced"


def test_the_shipped_rules_name_the_auto_configuration_by_its_full_name(rules):
    assert tx.tx_excludes(rules) == [AUTO]


# ------------------------------------------------------------------------------------------------ survey
def test_alias_and_name_attribute_are_one_manager(rules):
    sv, d = run(rules, xml(f'  <bean id="txA" name="txB,txC" class="{DSTM}"/>\n',
                           '  <alias name="txA" alias="txD"/>\n  <alias name="txD" alias="txE"/>\n',
                           '  <bean id="dao" class="com.example.Dao"><property name="transactionManager" ref="txB"/>'
                           '</bean>\n', decl("txE")))
    assert names(sv) == ["txA"] and d.reason == ""
    assert sv.declarations == [("ctx0.xml", "txA")]


def test_the_atomikos_shape_counts_one_manager(rules):
    sv, d = run(rules, xml(
        '  <bean id="atomikosTransactionManager" class="com.atomikos.icatch.jta.UserTransactionManager"'
        ' init-method="init" destroy-method="close"/>\n'
        '  <bean id="atomikosUserTransaction" class="com.atomikos.icatch.jta.UserTransactionImp"/>\n'
        '  <bean id="transactionManager" class="org.springframework.transaction.jta.JtaTransactionManager">\n'
        '    <property name="transactionManager" ref="atomikosTransactionManager"/>\n'
        '    <property name="userTransaction"><ref bean="atomikosUserTransaction"/></property>\n'
        '  </bean>\n', decl()))
    assert names(sv) == ["transactionManager"] and d.reason == ""


def test_jta_provider_objects_given_by_constructor_or_c_namespace_are_not_managers(rules):
    sv, _d = run(rules, xml(
        '  <bean id="serverTm" class="com.vendor.ServerTransactionManager"/>\n'
        '  <bean id="otherTm" class="com.vendor.OtherTransactionManager"/>\n'
        '  <bean id="transactionManager" class="org.springframework.transaction.jta.JtaTransactionManager">\n'
        '    <constructor-arg ref="serverTm"/>\n  </bean>\n'
        '  <bean id="jta2" class="org.springframework.transaction.jta.WebLogicJtaTransactionManager"'
        ' c:transactionManager-ref="otherTm"/>\n'))
    assert names(sv) == ["transactionManager", "jta2"]


def test_a_manager_named_only_by_tx_advice_counts(rules):
    sv, d = run(rules, xml(mgr("mainTx"), '  <bean id="auditTx" class="com.example.AuditTx"/>\n',
                           '  <tx:advice id="auditAdvice" transaction-manager="auditTx">'
                           '<tx:attributes><tx:method name="*"/></tx:attributes></tx:advice>\n', decl("mainTx")))
    assert names(sv) == ["mainTx", "auditTx"] and d.reason == "declaration-kept"


def test_a_manager_named_only_by_a_property_or_p_reference_counts(rules):
    sv, _d = run(rules, xml(
        '  <bean id="a" class="com.example.A"/>\n  <bean id="b" class="com.example.B"/>\n'
        '  <bean id="ti" class="org.springframework.transaction.interceptor.TransactionInterceptor">'
        '<property name="transactionManager" ref="a"/></bean>\n'
        '  <bean id="ti2" class="org.springframework.transaction.interceptor.TransactionInterceptor"'
        ' p:transactionManager-ref="b"/>\n'))
    assert names(sv) == ["a", "b"]


def test_a_manager_defined_elsewhere_counts(rules):
    sv, d = run(rules, xml(mgr("mainTx"), decl("remoteTx")))
    assert names(sv) == ["mainTx", "remoteTx"]
    assert [m.path for m in sv.managers] == ["ctx0.xml", ""]
    assert d.reason == "declaration-kept"


def test_a_manager_inside_a_profile_counts(rules):
    sv, d = run(rules, xml(mgr("mainTx"), '  <beans profile="audit">\n', mgr("auditTx"), "  </beans>\n",
                           decl("mainTx")))
    assert names(sv) == ["mainTx", "auditTx"] and d.reason == "declaration-kept"


def test_inner_and_abstract_beans_are_not_managers(rules):
    sv, d = run(rules, xml(mgr("mainTx"), f'  <bean id="base" class="{DSTM}" abstract="true"/>\n',
                           '  <bean id="holder" class="com.example.Holder"><property name="inner">'
                           f'<bean id="innerTx" class="{DSTM}"/></property></bean>\n', decl("mainTx")))
    assert names(sv) == ["mainTx"] and d.reason == ""


def test_mvc_annotation_driven_is_not_a_declaration(rules):
    sv, d = run(rules, xml(mgr("mainTx"), mgr("auditTx"), decl(prefix="mvc")))
    assert sv.declarations == [] and d.reason == "no-declaration"


def test_tx_is_decided_by_the_namespace_not_the_prefix(rules):
    head = HEAD.replace('xmlns:tx="http://www.springframework.org/schema/tx"',
                        'xmlns:t="http://www.springframework.org/schema/tx" xmlns:tx="urn:example:other"')
    sv, d = run(rules, xml(mgr("mainTx"), mgr("auditTx"), decl("auditTx", prefix="tx"), decl("mainTx", prefix="t"),
                           head=head))
    assert sv.declarations == [("ctx0.xml", "mainTx")] and d.differ == []


def test_tx_jta_transaction_manager_element_defines_transaction_manager(rules):
    sv, _d = run(rules, xml("  <tx:jta-transaction-manager/>\n", mgr("auditTx"), decl()))
    assert names(sv) == ["transactionManager", "auditTx"]


def test_a_placeholder_name_is_not_followed(rules):
    sv, d = run(rules, xml(mgr("mainTx"), decl("${tx.name}")))
    assert names(sv) == ["mainTx"] and sv.declarations == [("ctx0.xml", "")] and d.reason == ""


def test_a_later_definition_of_the_same_name_wins(rules):
    sv, _d = run(rules, xml(mgr("mainTx"), mgr("auditTx")), xml('  <bean id="auditTx" class="com.example.Dao"/>\n'))
    assert names(sv) == ["mainTx"]


def test_an_unreadable_file_is_not_seen_and_the_rest_decides(rules):
    sv, d = run(rules, b"<beans><bean id='x'", xml(mgr("mainTx"), mgr("auditTx"), decl("mainTx")),
                paths=["broken.xml", "ok.xml"])
    assert sv.unread == ["broken.xml"] and d.reason == "declaration-kept" and d.file == "ok.xml"


def test_a_file_that_is_not_a_beans_file_is_not_seen(rules):
    sv, _d = run(rules, b'<?xml version="1.0"?>\n<web-app><tx/></web-app>\n')
    assert sv.unread == ["ctx0.xml"] and sv.managers == []


def test_entities_are_refused_and_unsafe_names_stay_out_of_the_item(rules):
    bomb = (b'<?xml version="1.0"?>\n<!DOCTYPE beans [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;">]>\n'
            b'<beans xmlns="http://www.springframework.org/schema/beans"><bean id="&b;" class="x.TransactionManager"/>'
            b"</beans>\n")
    odd = xml(mgr("main tx&#x20;"), f'  <bean name="a=b" class="{DSTM}"/>\n', mgr("auditTx"), decl("auditTx"))
    sv, d = run(rules, bomb, odd)
    # the entity is never expanded: the id stays the raw reference, a manager whose name is not written
    assert sv.unread == [] and len(sv.managers) == 4
    assert d.reason == "declaration-kept" and d.what() == "declaration-kept: auditTx"
    assert "=" not in d.what() and " tx" not in d.what()


def test_many_beans_are_surveyed_in_linear_time(rules):
    body = "".join(f'  <bean id="b{i}" class="com.example.Dao{i}"><property name="transactionManager" ref="tm"/>'
                   f'</bean>\n' for i in range(20000))
    data = xml(mgr("tm"), body, decl("tm"))
    assert len(data) < 4096 * 1024
    t0 = time.monotonic()
    sv, d = run(rules, data)
    assert time.monotonic() - t0 < 20
    assert names(sv) == ["tm"] and d.reason == ""


def test_the_item_text_has_the_form_of_section_10(rules):
    import re
    _sv, d = run(rules, xml(mgr("mainTx"), mgr("auditTx"), decl("mainTx")), xml(decl("auditTx")))
    for part in d.what().split("; "):
        head, _sep, rest = part.partition(": ")
        assert head in tx.TX_REASONS and re.fullmatch(r"[\w.$/-]+(, [\w.$/-]+)*", rest)
