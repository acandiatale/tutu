"""`task:scheduler` and `task:scheduled-tasks` move to Java by rule (contract v2.1z-gc): the generated class, every
shape that stays in the XML, names, and the files around it."""
from __future__ import annotations

import pytest

from sbmig.beanjava import Answer, check_answer, plan_edits, survey
from tests.beanjava._project import APP, PKG, beans, cfg, project, xml_path
from tests.beanjava.test_plan import edits, ok

TASK = 'xmlns:task="http://www.springframework.org/schema/task"'
JOB = '<task:scheduled ref="job-1" method="doWork" {}/>'
CRON = JOB.format('cron="0 0 1 * * *"')


def tasks(children: str, attrs: str = "") -> str:
    return f"<task:scheduled-tasks{attrs}>{children}</task:scheduled-tasks>"


def files_of(tmp_path, xmls: dict[str, str], **kw):
    root = project(tmp_path / "p", {k: beans(f"    {v}\n", TASK) for k, v in xmls.items()}, **kw)
    return survey(root, [APP], cfg=cfg())


def one(tmp_path, element: str):
    s = files_of(tmp_path, {"ctx.xml": element})
    return s, s.files[0]


def source(tmp_path, element: str) -> str:
    s, f = one(tmp_path, element)
    plan = plan_edits(s, {})
    e = edits(plan)
    # only the scheduling class: the file needs no other configuration class
    assert set(e) == {f.scheduling_path, f.path, APP} and e[f.path][0] == "delete"
    assert plan.rule_only == {f.scheduling_path} and plan.rows[0]["java"] == [f.scheduling_path]
    return e[f.scheduling_path][1].decode()


WHOLE = """package com.example.shop.boot;

import java.time.Duration;
import java.util.List;
import org.springframework.beans.factory.config.BeanDefinition;
import org.springframework.beans.factory.config.ConfigurableBeanFactory;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Lazy;
import org.springframework.context.annotation.Role;
import org.springframework.scheduling.TaskScheduler;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;
import org.springframework.scheduling.config.ContextLifecycleScheduledTaskRegistrar;
import org.springframework.scheduling.config.CronTask;
import org.springframework.scheduling.config.IntervalTask;
import org.springframework.scheduling.support.ScheduledMethodRunnable;

/** Holds the schedulers and the scheduled jobs the Spring XML file {@code ctx.xml} declared. */
@Configuration(proxyBeanMethods = false)
public class CtxBeanConfigScheduling {

    @Bean("jobs")
    @Role(BeanDefinition.ROLE_INFRASTRUCTURE)
    public ThreadPoolTaskScheduler scheduler1() {
        ThreadPoolTaskScheduler scheduler = new ThreadPoolTaskScheduler();
        scheduler.setPoolSize(5);
        return scheduler;
    }

    private static final String TASKS_1 = "com.example.shop.boot.CtxBeanConfigScheduling#tasks1";

    @Bean(TASKS_1)
    @Lazy(false)
    public ContextLifecycleScheduledTaskRegistrar tasks1(ConfigurableBeanFactory factory)
            throws NoSuchMethodException {
        ContextLifecycleScheduledTaskRegistrar registrar = new ContextLifecycleScheduledTaskRegistrar();
        registrar.setTaskScheduler((TaskScheduler) bean(factory, TASKS_1, "jobs"));
        registrar.setCronTasksList(List.of(
                new CronTask(new ScheduledMethodRunnable(bean(factory, TASKS_1, "job-1"), "doWork"),
                        "0 0 1 * * *"),
                new CronTask(new ScheduledMethodRunnable(bean(factory, TASKS_1, "job-2"), "doMore"),
                        "0 30 2 ? * MON-FRI")));
        registrar.setFixedDelayTasksList(List.of(
                new IntervalTask(new ScheduledMethodRunnable(bean(factory, TASKS_1, "job-1"), "doWork"),
                        Duration.ofMillis(5000L), Duration.ofMillis(0L))));
        return registrar;
    }

    /** The bean a reference of the XML names; the jobs stop before it is destroyed. */
    private static Object bean(ConfigurableBeanFactory factory, String user, String name) {
        Object bean = factory.getBean(name);
        factory.registerDependentBean(name, user);
        return bean;
    }
}
"""


def test_the_whole_class(tmp_path):
    text = source(tmp_path, tasks(CRON + JOB.format('fixed-delay="5000"')
                                  + '<task:scheduled ref="job-2" method="doMore" cron="0 30 2 ? * MON-FRI"/>',
                                  ' scheduler="jobs"') + '<task:scheduler id="jobs" pool-size="5"/>')
    assert text == WHOLE


def test_a_scheduler_alone_and_without_a_pool_size(tmp_path):
    text = source(tmp_path, '<task:scheduler id="my-jobs"/>')
    assert '@Bean("my-jobs")' in text and "setPoolSize" not in text and "Duration" not in text and "TASKS" not in text


def test_fixed_rate_with_an_initial_delay_and_no_scheduler(tmp_path):
    text = source(tmp_path, tasks(JOB.format('fixed-rate="60000" initial-delay="010"')))
    assert "setFixedRateTasksList" in text and "Duration.ofMillis(60000L), Duration.ofMillis(10L)" in text
    assert "setTaskScheduler" not in text and "import org.springframework.scheduling.TaskScheduler;" not in text


def test_two_lists_are_two_beans(tmp_path):
    text = source(tmp_path, tasks(CRON) + tasks(CRON))
    assert 'Scheduling#tasks1"' in text and 'Scheduling#tasks2"' in text and text.count("Object bean(") == 1


@pytest.mark.parametrize("element", [
    # the scheduler
    '<task:scheduler pool-size="5"/>',
    '<task:scheduler id=""/>',
    '<task:scheduler id=" jobs"/>',
    '<task:scheduler id="${jobs}"/>',
    '<task:scheduler id="#{jobs}"/>',
    '<task:scheduler id="jobs" pool-size="${pool}"/>',
    '<task:scheduler id="jobs" pool-size="#{5}"/>',
    '<task:scheduler id="jobs" pool-size=""/>',
    '<task:scheduler id="jobs" pool-size=" 5"/>',
    '<task:scheduler id="jobs" pool-size="0"/>',
    '<task:scheduler id="jobs" pool-size="-1"/>',
    '<task:scheduler id="jobs" pool-size="0x5"/>',
    '<task:scheduler id="jobs" pool-size="1-5"/>',
    '<task:scheduler id="jobs" pool-size="\uff15"/>',
    '<task:scheduler id="jobs" pool-size="2147483648"/>',
    '<task:scheduler id="jobs" brand-new="x"/>',
    '<task:scheduler id="jobs" p:x="x"/>',
    '<task:scheduler id="jobs"><description/></task:scheduler>',
    # the list
    tasks(""),
    "<task:scheduled-tasks/>",
    tasks(CRON, ' scheduler=""'),
    tasks(CRON, ' scheduler="jobs "'),
    tasks(CRON, ' scheduler="${jobs}"'),
    tasks(CRON, ' id="x"'),
    tasks(CRON + "<task:other/>"),
    tasks(CRON + "<description/>"),
    tasks('<bean class="x.A"/>'),
    # the job
    tasks(JOB.format("")),
    tasks('<task:scheduled method="doWork" cron="0 0 1 * * *"/>'),
    tasks('<task:scheduled ref="job-1" cron="0 0 1 * * *"/>'),
    tasks('<task:scheduled ref="" method="doWork" cron="0 0 1 * * *"/>'),
    tasks('<task:scheduled ref="job-1" method="" cron="0 0 1 * * *"/>'),
    tasks('<task:scheduled ref="${job}" method="doWork" cron="0 0 1 * * *"/>'),
    tasks('<task:scheduled ref="job-1" method="#{m}" cron="0 0 1 * * *"/>'),
    tasks('<task:scheduled ref="job-1 " method="doWork" cron="0 0 1 * * *"/>'),
    tasks(JOB.format('cron="${cron}"')),
    tasks(JOB.format('cron="#{cron}"')),
    tasks(JOB.format('cron=""')),
    tasks(JOB.format('cron=" 0 0 1 * * *"')),
    tasks(JOB.format('cron="0 0 1 * * *" fixed-delay="5"')),
    tasks(JOB.format('fixed-rate="5" fixed-delay="5"')),
    tasks(JOB.format('cron="0 0 1 * * *" initial-delay="5"')),
    tasks(JOB.format('trigger="t"')),
    tasks(JOB.format('trigger="t" cron="0 0 1 * * *"')),
    tasks(JOB.format('fixed-delay="PT5S"')),
    tasks(JOB.format('fixed-delay="-5"')),
    tasks(JOB.format('fixed-delay="${d}"')),
    tasks(JOB.format('fixed-delay="9999999999999999999"')),
    tasks(JOB.format('fixed-delay="5" initial-delay=""')),
    tasks(JOB.format('fixed-delay="5" initial-delay="x"')),
    tasks(JOB.format('fixed-delay="5" brand-new="x"')),
    tasks(CRON + JOB.format('trigger="t"')),                                  # one job stays: the whole list stays
    tasks('<task:scheduled ref="job-1" method="doWork" cron="0 0 1 * * *"><description/></task:scheduled>'),
    # the rest of the namespace, and a nested profile
    '<task:executor id="e" pool-size="5"/>',
    "<task:annotation-driven/>",
    CRON,
    f'<beans profile="dev">{tasks(CRON)}<task:scheduler id="jobs"/></beans>',
])
def test_anything_else_stays_in_the_xml(tmp_path, element):
    s, f = one(tmp_path, element)
    assert f.by_rule == [] and f.scheduling_class == "" and f.elements[0].stay_why
    assert plan_edits(s, {}).edits == []


def test_a_list_over_the_limit_stays(tmp_path):
    _s, f = one(tmp_path, tasks(CRON * 201))
    assert f.by_rule == []


def test_a_file_with_a_profile_is_untouched(tmp_path):
    root = project(tmp_path / "p", {"ctx.xml": beans(f"    {tasks(CRON)}\n", TASK + ' profile="dev"')})
    s = survey(root, [APP], cfg=cfg())
    assert s.files[0].why == "root-defaults" and plan_edits(s, {}).edits == []


def test_one_staying_element_keeps_the_file_and_its_import(tmp_path):
    s, f = one(tmp_path, tasks(CRON) + '\n    <task:executor id="e"/>')
    e = edits(plan_edits(s, {}))
    left = e[f.path][1].decode()
    assert set(e) == {f.path, f.scheduling_path} and "scheduled" not in left and '<task:executor id="e"/>' in left


@pytest.mark.parametrize("other", ['<bean id="jobs" class="x.A"/>', '<bean id="a" name="b,jobs" class="x.A"/>',
                                   '<alias name="x" alias="jobs"/>', '<task:executor id="jobs"/>',
                                   '<beans><bean id="jobs" class="x.A"/></beans>'])
def test_a_scheduler_whose_name_another_definition_has_stays(tmp_path, other):
    s = files_of(tmp_path, {"a.xml": '<task:scheduler id="jobs"/>', "b.xml": other})
    assert s.files[0].by_rule == []
    s = files_of(tmp_path / "same", {"a.xml": '<task:scheduler id="jobs"/>' + other})
    assert [e.tag for e in s.files[0].by_rule if e.tag != "alias"] == []


def test_an_alias_of_a_moved_scheduler_moves_with_it_and_of_a_staying_one_stays(tmp_path):
    alias = '<alias name="jobs" alias="other"/>'
    s, f = one(tmp_path, alias + '<task:scheduler id="jobs"/>')
    plan = plan_edits(s, {})
    assert plan.rows[0]["by_rule"] == ["alias", "task:scheduler"] and plan.rows[0]["xml_state"] == "deleted"
    assert plan.rows[0]["java"] == [f.target.java_path, f.aliases_path, f.scheduling_path]
    _s, f = one(tmp_path / "stays", alias + '<task:scheduler id="jobs" pool-size="${p}"/>')
    assert f.by_rule == []


def test_beside_an_accepted_answer_the_answers_text_is_not_touched(tmp_path):
    s, f = one(tmp_path, '<bean id="a" class="x.A"/>\n    ' + tasks(CRON))
    ans = ok(f)
    plan = plan_edits(s, {f.path: ans})
    e = edits(plan)
    assert e[f.target.java_path][1].decode() == ans.files[f.target.java_path] and plan.inserted == {}
    assert e[f.path][0] == "delete" and plan.rule_only == {f.scheduling_path}
    assert plan.rows[0]["beans_java"] == ["a"] and plan.rows[0]["by_rule"] == ["task:scheduled-tasks"]


def test_a_taken_class_name_gets_a_number_and_a_helper_may_not_use_it(tmp_path):
    s = files_of(tmp_path, {"ctx.xml": '<bean id="a" class="x.A"/>' + tasks(CRON)},
                 java={"src/main/java/com/example/shop/boot/CtxBeanConfigScheduling.java": "class X {}\n"})
    f = s.files[0]
    assert f.scheduling_class == "CtxBeanConfigScheduling2"
    helper = f"package {PKG};\nclass CtxBeanConfigScheduling2 {{}}\n"
    ans = Answer(status="ok", files={**ok(f).files, f.scheduling_path: helper})
    assert "path-taken" in [n for x in check_answer(s, f, ans) for n in x.names]
    plan = plan_edits(s, {f.path: ans})
    assert edits(plan)[f.scheduling_path][1].decode() == helper and plan.rows[0]["by_rule"] == []


def test_values_are_escaped_in_the_java_text(tmp_path):
    text = source(tmp_path, '<task:scheduler id="a&quot;b\\u0022"/>' + tasks(CRON, ' scheduler="\uc791\uc5c5"'))
    assert '@Bean("a\\"b\\\\u0022")' in text and '"\\uc791\\uc5c5"' in text.lower()


def test_a_pinned_scheduler_stays(tmp_path):
    root = project(tmp_path / "p", {"ctx.xml": beans('    <task:scheduler id="jobs"/>\n', TASK)})
    s = survey(root, [APP], cfg=cfg(), pinned={xml_path("ctx.xml"): ["jobs"]})
    assert s.files[0].by_rule == [] and s.files[0].elements[0].stay_why == "kept-by-run"
