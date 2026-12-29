"""The step with elements that move by rule (docs/INTERFACES.md "v2.1z-fj"): the real package `sbmig.beanjava`, a
scripted LLM answer and a scripted build. No Maven, no LLM."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from sbmig.beanjava.model import Answer
from sbmig.loop import beanjava_step as bjs
from sbmig.loop.beanjava_step import run_bean_java

from .test_beanjava_step import APP, APP_TEXT, RES, XA, XB, Scenario, _clean_at, _err, _fail, _rows

HEAD = """<?xml version="1.0" encoding="UTF-8"?>
<beans xmlns="http://www.springframework.org/schema/beans" xmlns:aop="http://www.springframework.org/schema/aop"
       xmlns:context="http://www.springframework.org/schema/context">
"""
SCAN = '    <context:component-scan base-package="com.acme.secretpkg"/>\n'
ALIAS = '    <alias name="bService" alias="service"/>\n'
JAVA = "boot/src/main/java/com/acme/"
GOOD = """package com.acme;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class {cls} {{

    @Bean(name = "{bean}")
    public {type} {bean}() {{
        return new {type}();
    }}
}}
"""


class Rules(Scenario):
    """The real package with the LLM's answers scripted per file."""

    def __init__(self, tmp_path: Path, a: str, b: str):
        super().__init__(tmp_path)
        for rel, body in ((XA, a), (XB, b)):
            (self.ws.root / rel).write_text(HEAD + body + "</beans>\n", encoding="utf-8")
        for name in ("ADao", "BService"):
            (self.ws.root / JAVA / f"{name}.java").write_text(
                f"package com.acme;\n\npublic class {name} {{\n    public {name}() {{}}\n}}\n", encoding="utf-8")
        self.ws.commit("the tree of the test")
        self.head0 = self.ws.head()

    def deps(self):
        return replace(bjs.load_deps(), ask=self.ask)

    def run(self):
        from types import SimpleNamespace
        return run_bean_java(self.orch, SimpleNamespace(project_name="shop", language="en"), [APP], deps=self.deps())

    def text(self, rel: str) -> str:
        return (self.ws.root / rel).read_text(encoding="utf-8")


def good(cls: str, bean: str, typ: str) -> Answer:
    return Answer(status="ok", files={f"{JAVA}{cls}.java": GOOD.format(cls=cls, bean=bean, type=typ)})


A_BEAN = '    <bean id="aDao" class="com.acme.ADao"/>\n'
B_STAYS = '    <bean id="bService" class="com.acme.BService" parent="x"/>\n'


def test_a_run_with_nothing_to_ask_moves_the_rule_elements_and_deletes_the_file(tmp_path):
    s = Rules(tmp_path, ALIAS + SCAN, B_STAYS)
    out = s.run()
    assert (out.status, out.reason, out.asks, out.builds) == ("applied", "", 0, 1) and s.asked == []
    row = _rows(out)[XA]
    assert (row["state"], row["why"], row["xml_state"], row["asks"]) == ("moved", "", "deleted", 0)
    assert row["beans_java"] == [] and row["by_rule"] == ["alias", "context:component-scan"]
    assert row["java"] == [JAVA + "ABeanConfig.java", JAVA + "ABeanConfigAliases.java"]
    assert out.counts["elements_rule"] == 2 and out.counts["beans_java"] == 0
    assert not (s.ws.root / XA).exists() and "a.xml" not in s.text(APP)
    assert out.removed_locations == ["classpath:legacy-config/a.xml"]
    assert 'registerAlias("bService", "service")' in s.text(row["java"][1])
    assert "secretpkg" not in str(out.files)
    assert _rows(out)[XB]["state"] == "unchanged" and s.text(XB) == HEAD + B_STAYS + "</beans>\n"
    line = bjs.applied_line(out.files)
    assert line == ("Spring XML elements were moved to Java configuration by rule, without the LLM: component-scan 1, "
                    "alias 1 (classes: ABeanConfig); the build passed and the application was not started: start it "
                    "and check: the classes the component scan finds, the beans used by an alias")


JOBS = ('    <task:scheduled-tasks xmlns:task="http://www.springframework.org/schema/task" scheduler="jobs">\n'
        '        <task:scheduled ref="aDao" method="doWork" cron="0 0 1 * * *"/>\n    </task:scheduled-tasks>\n'
        '    <task:scheduler xmlns:task="http://www.springframework.org/schema/task" id="jobs" pool-size="3"/>\n')
EXECUTOR = '    <task:executor xmlns:task="http://www.springframework.org/schema/task" id="e"/>\n'


def test_scheduled_jobs_beside_a_moved_bean_go_and_the_file_with_them(tmp_path):
    s = Rules(tmp_path, A_BEAN + JOBS, B_STAYS)
    s.answers[XA] = [good("ABeanConfig", "aDao", "ADao")]
    out = s.run()
    assert (out.status, out.asks, out.builds) == ("applied", 1, 1)
    row = _rows(out)[XA]
    assert (row["xml_state"], row["beans_java"], row["by_rule"]) == \
        ("deleted", ["aDao"], ["task:scheduled-tasks", "task:scheduler"])
    assert row["java"] == [JAVA + "ABeanConfig.java", JAVA + "ABeanConfigScheduling.java"]
    assert out.counts["elements_rule"] == 2 and out.counts["xml_deleted"] == 1
    assert not (s.ws.root / XA).exists() and "a.xml" not in s.text(APP)
    assert s.text(row["java"][0]) == GOOD.format(cls="ABeanConfig", bean="aDao", type="ADao")
    assert '"0 0 1 * * *"' in s.text(row["java"][1]) and "doWork" not in str(out.files)
    assert bjs.applied_line(out.files).endswith(
        "check these classes: ABeanConfig; also moved by rule, without the LLM: scheduled-tasks 1, scheduler 1 "
        "(classes: ABeanConfig, ABeanConfigScheduling); check at start: the scheduled jobs run at their times, "
        "the pool of the scheduler")


def test_a_staying_task_element_keeps_the_file_and_the_import(tmp_path):
    s = Rules(tmp_path, JOBS + EXECUTOR, B_STAYS)
    app = s.text(APP)
    out = s.run()
    row = _rows(out)[XA]
    assert (out.status, row["xml_state"], row["java"]) == ("applied", "reduced", [JAVA + "ABeanConfigScheduling.java"])
    assert s.text(XA) == HEAD + EXECUTOR + "</beans>\n" and s.text(APP) == app and "a.xml" in app


def test_a_blamed_scheduling_class_beside_an_answer_is_not_asked_again(tmp_path):
    s = Rules(tmp_path, A_BEAN + JOBS, SCAN)
    s.answers[XA] = [good("ABeanConfig", "aDao", "ADao"), good("ABeanConfig", "aDao", "ADao")]
    s.builds = [_fail(JAVA + "ABeanConfigScheduling.java")]
    out = s.run()
    rows = _rows(out)
    assert out.asks == 1 and (rows[XA]["state"], rows[XA]["why"]) == ("unchanged", "build-blamed")
    assert s.text(XA) == HEAD + A_BEAN + JOBS + "</beans>\n" and rows[XB]["state"] == "moved"
    assert not (s.ws.root / JAVA / "ABeanConfigScheduling.java").exists()


def test_without_a_rule_element_the_run_still_ends_nothing_to_ask(tmp_path):
    s = Rules(tmp_path, '    <context:property-placeholder location="classpath:a.properties"/>\n', B_STAYS)
    out = s.run()
    assert (out.status, out.reason, out.builds) == ("not-applied", "nothing-to-ask", 0) and _clean_at(s, s.head0)


def test_an_accepted_answer_gets_the_lines_and_the_hand_over_names_both(tmp_path):
    s = Rules(tmp_path, A_BEAN + SCAN, B_STAYS)
    s.answers[XA] = [good("ABeanConfig", "aDao", "ADao")]
    out = s.run()
    assert (out.status, out.asks, out.builds) == ("applied", 1, 1)
    row = _rows(out)[XA]
    assert row["beans_java"] == ["aDao"] and row["by_rule"] == ["context:component-scan"]
    assert '"com.acme.secretpkg")\n@Configuration\npublic class ABeanConfig {' in s.text(row["java"][0])
    assert bjs.applied_line(out.files).endswith(
        "start it and check these classes: ABeanConfig; also moved by rule, without the LLM: component-scan 1 "
        "(classes: ABeanConfig); check at start: the classes the component scan finds")


@pytest.mark.parametrize("ans,why", [(Answer(status="no-answer"), "no-answer"),
                                     (Answer(status="llm-error"), "llm-error"),
                                     (Answer(status="ok", kept=("aDao",)), "model-kept")])
def test_a_file_without_an_applied_answer_still_moves_its_rule_elements(tmp_path, ans, why):
    s = Rules(tmp_path, A_BEAN + SCAN, B_STAYS)
    s.answers[XA] = [ans]
    out = s.run()
    row = _rows(out)[XA]
    assert out.status == "applied" and (row["state"], row["xml_state"]) == ("moved", "reduced")
    assert row["beans_xml"] == [{"name": "aDao", "why": why}] and row["beans_java"] == []
    assert s.text(XA) == HEAD + A_BEAN + "</beans>\n" and "ABeanConfig" in s.text(row["java"][0])


def test_a_file_the_budget_left_unasked_stays_byte_for_byte(tmp_path):
    s = Rules(tmp_path, A_BEAN + SCAN, '    <bean id="bService" class="com.acme.BService"/>\n' + SCAN)
    s.budget.max_llm_calls = 1
    s.answers[XA] = [good("ABeanConfig", "aDao", "ADao")]
    out = s.run()
    assert out.status == "applied" and _rows(out)[XB]["why"] == "llm-budget"
    assert SCAN in s.text(XB) and _rows(out)[XB]["by_rule"] == []


def test_a_blamed_rule_only_file_is_taken_back_and_the_other_stays(tmp_path):
    s = Rules(tmp_path, SCAN, '    <context:component-scan base-package="com.acme.other"/>\n')
    s.builds = [_fail(JAVA + "ABeanConfig.java")]
    out = s.run()
    rows = _rows(out)
    assert (out.status, out.builds, out.asks) == ("applied", 2, 0)
    assert (rows[XA]["state"], rows[XA]["why"], rows[XA]["by_rule"]) == ("unchanged", "build-blamed", [])
    assert SCAN in s.text(XA) and not (s.ws.root / JAVA / "ABeanConfig.java").exists()
    assert rows[XB]["state"] == "moved" and not (s.ws.root / XB).exists() and "a.xml" in s.text(APP)


def test_a_blamed_answer_takes_its_rule_elements_back_with_it(tmp_path):
    s = Rules(tmp_path, A_BEAN + SCAN, SCAN)
    s.answers[XA] = [good("ABeanConfig", "aDao", "ADao")]           # asked again after the build: no answer
    s.builds = [_fail(JAVA + "ABeanConfig.java")]
    out = s.run()
    rows = _rows(out)
    assert out.status == "applied" and (rows[XA]["state"], rows[XA]["why"]) == ("unchanged", "no-answer")
    assert s.text(XA) == HEAD + A_BEAN + SCAN + "</beans>\n" and rows[XB]["state"] == "moved"


def test_an_error_in_an_inserted_line_is_not_asked_again_and_others_carry_the_answers_own_line(tmp_path):
    for line, asks in ((6, 1), (10, 2)):                            # line 6 is the inserted @ComponentScan
        s = Rules(tmp_path / str(line), A_BEAN + SCAN, B_STAYS)
        s.answers[XA] = [good("ABeanConfig", "aDao", "ADao"), good("ABeanConfig", "aDao", "ADao")]
        err = _err(JAVA + "ABeanConfig.java")
        err.line = line
        bad = _fail(JAVA + "ABeanConfig.java")
        bad.errors = [err]
        s.builds = [bad]
        out = s.run()
        assert out.asks == asks
        if asks == 1:
            assert (out.status, out.reason) == ("not-applied", "build-failed") and _clean_at(s, s.head0)
            assert _rows(out)[XA]["why"] == "build-blamed"
        else:
            assert out.status == "applied" and s.asked[1][1][0].startswith(f"{JAVA}ABeanConfig.java:9:")


def test_a_failed_run_puts_everything_back(tmp_path):
    s = Rules(tmp_path, ALIAS + SCAN, B_STAYS)
    s.builds = [_fail("pom.xml")]
    out = s.run()
    assert (out.status, out.reason) == ("not-applied", "build-unclear") and _clean_at(s, s.head0)
    row = _rows(out)[XA]
    assert (row["state"], row["why"], row["xml_state"], row["by_rule"]) == ("unchanged", "rolled-back", "kept", [])
    assert s.text(APP) == APP_TEXT and RES in XA


def test_a_stop_before_anything_was_written_leaves_the_tree(tmp_path):
    s = Rules(tmp_path, SCAN, B_STAYS)
    s.stop = lambda: "stopped"
    out = s.run()
    assert (out.status, out.reason, out.builds) == ("not-applied", "stopped", 0) and _clean_at(s, s.head0)
    assert _rows(out)[XA]["why"] == "stopped"


@pytest.mark.parametrize("origin,want", [("web/WEB-INF/a.xml", True), (XA, False), ("", False)])
def test_a_reduced_copy_is_accounted_when_its_original_lies_elsewhere(tmp_path, origin, want):
    """The packaging check finds a copied XML by its bytes; the shortened copy would read as a file that is missing."""
    s = Rules(tmp_path, SCAN + '    <context:property-placeholder location="classpath:a.properties"/>\n', B_STAYS)
    s.orch._bean_java_origins = lambda: {XA: origin} if origin else {}
    out = s.run()
    assert out.status == "applied" and _rows(out)[XA]["xml_state"] == "reduced"
    assert out.deleted_origins == ({XA: origin} if want else {})


# ---- the upgrade's own alias: the start class in the root package, the generated classes in the scanned one ---------

UP_APP = "boot/src/main/java/com/acme/ShopApplication.java"
UP_XML = "boot/src/main/resources/applicationContext.xml"
UP_ALIAS = '    <alias name="dataSource" alias="shopDataSource"/>\n'


@pytest.mark.parametrize("bean", [False, True], ids=["alias-only", "alias-beside-a-moved-bean"])
def test_the_alias_an_upgrade_wrote_goes_to_the_scanned_package_and_the_start_class_imports_nothing(tmp_path, bean):
    from types import SimpleNamespace

    from sbmig.fwupgrade.skeleton import application_source

    def app(imports: list[str]) -> str:
        return application_source("com.acme", "ShopApplication", imports, war=True, scan_package="com.acme.boot")

    s = Rules(tmp_path, "", "")
    root = s.ws.root
    for rel in (APP, XA, XB):
        (root / rel).unlink()
    (root / UP_APP).write_text(app(["classpath:applicationContext.xml"]), encoding="utf-8")
    (root / UP_XML).write_text(HEAD + (A_BEAN if bean else "") + UP_ALIAS + "</beans>\n", encoding="utf-8")
    s.ws.commit("an upgraded project")
    folder = JAVA + "boot/"
    config, aliases = folder + "ApplicationContextBeanConfig.java", folder + "ApplicationContextBeanConfigAliases.java"
    answer = GOOD.format(cls="ApplicationContextBeanConfig", bean="aDao", type="ADao").replace(
        "package com.acme;\n\n", "package com.acme.boot;\n\nimport com.acme.ADao;\n")
    s.answers[UP_XML] = [Answer(status="ok", files={config: answer})]
    out = run_bean_java(s.orch, SimpleNamespace(project_name="shop", language="en"), [UP_APP], deps=s.deps())

    assert (out.status, out.asks, out.builds) == ("applied", int(bean), 1), out.files
    assert not (root / UP_XML).exists() and out.removed_locations == ["classpath:applicationContext.xml"]
    assert (root / UP_APP).read_bytes() == app([]).encode("utf-8") and "@ImportResource" not in s.text(UP_APP)
    [row] = out.files
    assert (row["state"], row["xml_state"], row["by_rule"]) == ("moved", "deleted", ["alias"])
    assert row["java"] == [config, aliases] and row["beans_java"] == (["aDao"] if bean else [])
    assert (out.counts["xml_deleted"], out.counts["elements_rule"]) == (1, 1)
    assert sorted(p.name for p in (root / JAVA).glob("*.java")) == ["ADao.java", "BService.java", "ShopApplication.java"]
    for rel in (config, aliases):
        assert s.text(rel).startswith("package com.acme.boot;\n"), rel
    assert 'registry.registerAlias("dataSource", "shopDataSource");' in s.text(aliases)
    assert ("@org.springframework.context.annotation.Import(ApplicationContextBeanConfigAliases.class)\n@Configuration\n"
            "public class ApplicationContextBeanConfig {") in s.text(config)
