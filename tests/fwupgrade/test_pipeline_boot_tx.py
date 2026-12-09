"""Upgrade a classic project with several transaction managers, build it offline, START it and ask which manager
began the transaction of a `@Transactional` call (docs/FW-UPGRADE.md section 6.4).

The project: two H2 datasources, a manager per datasource (`LabelledTransactionManager`, a project class that
records its label when it begins a transaction), `ledgerService` with one `@Transactional` method and `txProbe`,
whose getter `getOutcome()` calls that method and returns `began=<labels>` or `fail=<exception>`. The started
context is read by `tests/fwupgrade/standin.py` (it calls the getters of the project's beans after the start), so
`out.value("txProbe", "outcome")` is what one call did. The classic pom declares the JDBC starter, so Spring Boot's
transaction auto-configuration is on the classpath as it is in a project that gets the starter.

Cases (i) to (vi) of the brief; (i) and (ii) are also upgraded with the decision switched off by a rules overlay
(`boot.tx_declared_excludes: null`) to pin the measured failure and the measured wrong manager.

Integration: skipped with a reason when Maven, a JDK 21, the stand-in or a Spring Boot 4.1.0 artifact is missing
from the local repository."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.fwupgrade.model import UpgradeOptions
from sbmig.fwupgrade.pipeline import check_result, upgradable_summary, upgrade_project
from sbmig.fwupgrade.rules import load_rules
from sbmig.loop.upgrade import apply_edits, build_facts
from tests.fwupgrade.standin import LOCAL_REPO, build, start
from tests.fwupgrade.test_pipeline import CORE, DECL, FW, MVC, servlet, web_xml, write
from tests.fwupgrade.test_pipeline_boot import LocalLookup, _cfg, core_match, real_bom, tools  # noqa: F401

pytestmark = pytest.mark.integration

AUTO = "org.springframework.boot.transaction.autoconfigure.TransactionAutoConfiguration"
NO_DS = ("org.springframework.boot.jdbc.autoconfigure.DataSourceAutoConfiguration,"
         "org.springframework.boot.jdbc.autoconfigure.DataSourceTransactionManagerAutoConfiguration")
CTX = "src/main/resources/applicationContext.xml"
PROPS = "src/main/resources/application.properties"
OFF = {"boot": {"tx_declared_excludes": None}}
PKG = "src/main/java/com/example/shop/tx"

POM = f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <groupId>com.example.shop</groupId>
    <artifactId>ledger-shop</artifactId>
    <version>1.0.0</version>
    <packaging>war</packaging>
    <properties>
        <example-fw.version>1.0.0</example-fw.version>
    </properties>
    <dependencies>
        <dependency>
            <groupId>{FW}</groupId>
            <artifactId>{CORE}</artifactId>
            <version>${{example-fw.version}}</version>
        </dependency>
        <dependency>
            <groupId>org.springframework</groupId>
            <artifactId>spring-webmvc</artifactId>
            <version>6.1.21</version>
        </dependency>
        <dependency>
            <groupId>org.springframework.boot</groupId>
            <artifactId>spring-boot-starter-jdbc</artifactId>
            <version>4.1.0</version>
        </dependency>
        <dependency>
            <groupId>com.h2database</groupId>
            <artifactId>h2</artifactId>
            <version>1.4.200</version>
            <scope>runtime</scope>
        </dependency>
    </dependencies>
</project>
"""

HEAD = ('<beans xmlns="http://www.springframework.org/schema/beans"\n'
        '       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\n'
        '       xmlns:tx="http://www.springframework.org/schema/tx"\n'
        '       xsi:schemaLocation="http://www.springframework.org/schema/beans '
        'https://www.springframework.org/schema/beans/spring-beans.xsd\n'
        '         http://www.springframework.org/schema/tx https://www.springframework.org/schema/tx/spring-tx.xsd">\n')

LABELLED = """package com.example.shop.tx;

import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import javax.sql.DataSource;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.TransactionDefinition;

public class LabelledTransactionManager extends DataSourceTransactionManager {
    static final List<String> BEGAN = new CopyOnWriteArrayList<>();
    private String label = "?";

    public LabelledTransactionManager(DataSource dataSource) {
        super(dataSource);
    }

    public void setLabel(String label) {
        this.label = label;
    }

    @Override
    protected void doBegin(Object transaction, TransactionDefinition definition) {
        BEGAN.add(label);
        super.doBegin(transaction, definition);
    }
}
"""

PLAIN = """package com.example.shop.tx;

import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.AbstractPlatformTransactionManager;
import org.springframework.transaction.support.DefaultTransactionStatus;

/** A manager without a datasource (the project of case (vi) has no DataSource bean at all). */
public class PlainLabelledTransactionManager extends AbstractPlatformTransactionManager {
    private String label = "?";

    public void setLabel(String label) {
        this.label = label;
    }

    @Override
    protected Object doGetTransaction() {
        return new Object();
    }

    @Override
    protected void doBegin(Object transaction, TransactionDefinition definition) {
        LabelledTransactionManager.BEGAN.add(label);
    }

    @Override
    protected void doCommit(DefaultTransactionStatus status) {
    }

    @Override
    protected void doRollback(DefaultTransactionStatus status) {
    }
}
"""

SERVICE = """package com.example.shop.tx;

import org.springframework.transaction.annotation.Transactional;

public class LedgerService {
    @Transactional
    public void work() {
    }
}
"""

PROBE = """package com.example.shop.tx;

public class TxProbe {
    private LedgerService service;

    public void setService(LedgerService service) {
        this.service = service;
    }

    /** One @Transactional call: the labels of the managers that began a transaction, or the failure. */
    public String getOutcome() {
        LabelledTransactionManager.BEGAN.clear();
        try {
            service.work();
            return "began=" + String.join(",", LabelledTransactionManager.BEGAN);
        } catch (RuntimeException e) {
            return "fail=" + e.getClass().getSimpleName();
        }
    }
}
"""


def datasource(i: int) -> str:
    return (f'  <bean id="ds{i}" class="org.springframework.jdbc.datasource.DriverManagerDataSource">\n'
            f'    <property name="driverClassName" value="org.h2.Driver"/>\n'
            f'    <property name="url" value="jdbc:h2:mem:ledger{i};DB_CLOSE_DELAY=-1"/>\n'
            '    <property name="username" value="sa"/>\n  </bean>\n')


def manager(name: str, label: str, i: int, primary: bool = False, plain: bool = False) -> str:
    prim = ' primary="true"' if primary else ""
    if plain:
        return (f'  <bean id="{name}" class="com.example.shop.tx.PlainLabelledTransactionManager"{prim}>\n'
                f'    <property name="label" value="{label}"/>\n  </bean>\n')
    return (f'  <bean id="{name}" class="com.example.shop.tx.LabelledTransactionManager"{prim}>\n'
            f'    <constructor-arg ref="ds{i}"/>\n    <property name="label" value="{label}"/>\n  </bean>\n')


SERVICE_BEANS = ('  <bean id="ledgerService" class="com.example.shop.tx.LedgerService"/>\n'
                 '  <bean id="txProbe" class="com.example.shop.tx.TxProbe">\n'
                 '    <property name="service" ref="ledgerService"/>\n  </bean>\n')
DECLARE = '  <tx:annotation-driven transaction-manager="mainTx"/>\n'


def write_ledger(root: Path, *parts: str) -> Path:
    write(root, "pom.xml", POM)
    write(root, "src/main/webapp/WEB-INF/web.xml", web_xml(servlet("action", "*.mvc")))
    write(root, "src/main/webapp/WEB-INF/action-servlet.xml", MVC)
    write(root, CTX, DECL + HEAD + "".join(parts) + SERVICE_BEANS + "</beans>\n")
    for name, text in (("LabelledTransactionManager", LABELLED), ("PlainLabelledTransactionManager", PLAIN),
                       ("LedgerService", SERVICE), ("TxProbe", PROBE)):
        write(root, f"{PKG}/{name}.java", text)
    return root


def upgrade(root: Path, tmp_path: Path, overlay: dict | None = None):
    """The intake's sequence (facts, pipeline, border check, apply) with an optional rules overlay."""
    cfg = _cfg(tmp_path)
    rules = load_rules("Example", {**cfg.upgrade.overlay(), **(overlay or {})})
    summary = upgradable_summary(root, rules, core_match)
    assert summary.upgradable, summary.reason
    facts = build_facts(cfg, LocalLookup(), summary, rules, LOCAL_REPO)
    if facts.problem or facts.bom_managed == 0:
        pytest.skip(f"the upgrade facts are not available here: {facts.problem or 'no Boot BOM'}")
    res = upgrade_project(root, rules, UpgradeOptions(framework="Example", core_match=core_match, facts=facts.pom))
    assert res.upgraded and res.errors == [], res.errors
    assert check_result(root, res, rules) == []
    apply_edits(root, res.edits, tmp_path / "aside", tmp_path / "apply.json").finish()
    return res


def tx_items(res) -> list[str]:
    return [i.what for i in res.items if i.code == "TX_MANAGERS"]


def exclude(root: Path) -> str | None:
    for line in (root / PROPS).read_text(encoding="utf-8").splitlines():
        if line.startswith("spring.autoconfigure.exclude="):
            return line.split("=", 1)[1]
    return None


def outcome(root: Path, tools) -> str:
    out = start(build(root, tools=tools), {})
    assert out.ok, f"{out.error}\n{out.log[-4000:]}"
    return out.value("txProbe", "outcome")


TWO = (datasource(1), datasource(2), manager("mainTx", "main", 1), manager("auditTx", "audit", 2))
OTHER_PRIMARY = (datasource(1), datasource(2), manager("mainTx", "main", 1),
                 manager("auditTx", "audit", 2, primary=True))


def test_i_two_managers_none_primary_the_named_one_runs(tools, tmp_path):
    root = write_ledger(tmp_path / "p", *TWO, DECLARE)
    res = upgrade(root, tmp_path)
    assert tx_items(res) == ["declaration-kept: mainTx, auditTx"] and exclude(root) == AUTO
    assert outcome(root, tools) == "began=main"


def test_i_switched_off_every_call_fails_as_measured(tools, tmp_path):
    root = write_ledger(tmp_path / "p", *TWO, DECLARE)
    res = upgrade(root, tmp_path, OFF)
    assert tx_items(res) == ["declaration-replaced: mainTx, auditTx"] and exclude(root) is None
    assert outcome(root, tools) == "fail=NoUniqueBeanDefinitionException"


def test_ii_the_other_one_primary_the_named_one_runs(tools, tmp_path):
    root = write_ledger(tmp_path / "p", *OTHER_PRIMARY, DECLARE)
    res = upgrade(root, tmp_path)
    assert tx_items(res) == ["declaration-kept: mainTx, auditTx"] and exclude(root) == AUTO
    assert outcome(root, tools) == "began=main"


def test_ii_switched_off_the_primary_one_runs_silently_as_measured(tools, tmp_path):
    root = write_ledger(tmp_path / "p", *OTHER_PRIMARY, DECLARE)
    res = upgrade(root, tmp_path, OFF)
    assert tx_items(res) == ["declaration-replaced: mainTx, auditTx"] and exclude(root) is None
    assert outcome(root, tools) == "began=audit"


def test_iii_the_named_one_primary_nothing_is_written_and_it_runs(tools, tmp_path):
    root = write_ledger(tmp_path / "p", datasource(1), datasource(2), manager("mainTx", "main", 1, primary=True),
                        manager("auditTx", "audit", 2), DECLARE)
    res = upgrade(root, tmp_path)
    assert tx_items(res) == [] and exclude(root) is None
    assert outcome(root, tools) == "began=main"


def test_iv_one_manager_with_a_declaration_nothing_is_written(tools, tmp_path):
    root = write_ledger(tmp_path / "p", datasource(1), manager("mainTx", "main", 1), DECLARE)
    res = upgrade(root, tmp_path)
    assert tx_items(res) == [] and exclude(root) is None
    assert outcome(root, tools) == "began=main"


def test_v_two_managers_without_a_declaration_item_only_and_the_application_starts(tools, tmp_path):
    root = write_ledger(tmp_path / "p", *TWO)
    res = upgrade(root, tmp_path)
    assert tx_items(res) == ["no-declaration: mainTx, auditTx"] and exclude(root) is None
    # the classic application ignored the annotation; now it applies and finds no single manager (the item says so)
    assert outcome(root, tools) == "fail=NoUniqueBeanDefinitionException"


def test_vi_no_datasource_one_key_with_both_lists_and_it_starts(tools, tmp_path):
    root = write_ledger(tmp_path / "p", manager("mainTx", "main", 0, plain=True),
                        manager("auditTx", "audit", 0, plain=True), DECLARE)
    res = upgrade(root, tmp_path)
    assert tx_items(res) == ["declaration-kept: mainTx, auditTx"]
    text = (root / PROPS).read_text(encoding="utf-8")
    assert text.count("spring.autoconfigure.exclude=") == 1 and exclude(root) == f"{NO_DS},{AUTO}"
    assert outcome(root, tools) == "began=main"


STARTER = ("<groupId>org.springframework.boot</groupId>\n            <artifactId>spring-boot-starter-jdbc</artifactId>\n"
           "            <version>4.1.0</version>")
PLAIN_JDBC = ("<groupId>org.springframework</groupId>\n            <artifactId>spring-jdbc</artifactId>\n"
              "            <version>6.1.21</version>")


def test_vii_without_the_jdbc_starter_the_declaration_is_in_force_also_when_switched_off(tools, tmp_path, monkeypatch):
    """Spring Boot's transaction auto-configuration comes with spring-boot-jdbc. A project whose datasources stay in
    the XML gets spring-jdbc only: nothing replaces the declaration, so the named manager runs without the line."""
    plain = POM.replace(STARTER, PLAIN_JDBC)
    assert plain != POM
    monkeypatch.setitem(globals(), "POM", plain)
    root = write_ledger(tmp_path / "p", *OTHER_PRIMARY, DECLARE)
    res = upgrade(root, tmp_path, OFF)
    assert tx_items(res) == ["declaration-replaced: mainTx, auditTx"] and exclude(root) is None
    assert "spring-boot-starter-jdbc" not in (root / "pom.xml").read_text(encoding="utf-8")
    assert outcome(root, tools) == "began=main"
