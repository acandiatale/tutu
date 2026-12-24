"""The elements that move by rule are exact because both trees START and hold the same beans (contract v2.1z-fj).

Each test writes an upgraded project on the framework stand-in, applies ``plan_edits`` to a copy, builds both with
Maven and starts both: the same bean names, classes and aliases, the aspects and overrides doing the same thing."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from sbmig.beanjava import plan_edits, survey
from tests.beanjava.test_integration_start import APP, PKG, _app_source, _apply, _write_app

pytestmark = pytest.mark.integration

SCHEMA = "http://www.springframework.org/schema/"
HEAD = (f'<?xml version="1.0" encoding="UTF-8"?>\n<beans xmlns="{SCHEMA}beans" '
        f'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:p="{SCHEMA}p" xmlns:context="{SCHEMA}context" '
        f'xmlns:aop="{SCHEMA}aop" xsi:schemaLocation="'
        + " ".join(f"{SCHEMA}{n} {SCHEMA}{n}/spring-{n}.xsd" for n in ("beans", "context", "aop")) + '">\n')
SRC = "src/main/java/com/example/shop"
CONFIG_CLASS = re.compile(r"^(?:\w+BeanConfig)$")


def _xml(body: str) -> str:
    return HEAD + body + "</beans>\n"


def _java(package: str, name: str, body: str = "", ann: str = "", kind: str = "class", ext: str = "") -> tuple[str, str]:
    where = "com.example.shop" + (f".{package}" if package else "")
    return (f"{SRC}/{package}/{name}.java".replace("//", "/"),
            f"package {where};\n{ann}\npublic {kind} {name} {ext} {{\n{body}\n}}\n")


def _both(tmp_path: Path, name: str, xml: dict[str, str], java: list[tuple[str, str]], extra: str = "", gone=None):
    """(plan, original started, result started); every file of ``gone`` (default: all) is deleted by the plan."""
    from tests.fwupgrade.standin import build, ensure_installed, start, write_war_project
    tools = ensure_installed()
    before = tmp_path / "before"
    # what every flow writes next to an imported XML
    write_war_project(before, artifact_id=f"beanjava-{name}", resources={k: _xml(v) for k, v in xml.items()},
                      app_properties={"spring.main.allow-bean-definition-overriding": "true"},
                      **({"extra_dependencies": extra} if extra else {}))
    _write_app(before, [f"classpath:{n}" for n in xml])
    for rel, text in java:
        (before / rel).parent.mkdir(parents=True, exist_ok=True)
        (before / rel).write_text(text, encoding="utf-8")
    after = tmp_path / "after"
    shutil.copytree(before, after)
    s = survey(after, [APP], cfg=None)
    plan = plan_edits(s, {})                                # no answer at all: only what moves by rule
    _apply(after, plan)
    names = list(xml) if gone is None else list(gone)
    for n in xml:
        assert (after / f"src/main/resources/{n}").exists() == (n not in names), n
    assert (after / APP).read_text(encoding="utf-8") == _app_source(
        [f"classpath:{n}" for n in xml if n not in names])
    old = start(build(before, tools=tools))
    assert old.ok, old.error + old.log
    new = start(build(after, tools=tools))
    assert new.ok, new.error + new.log
    return plan, old, new


def _plain(cls: str) -> str:
    return re.sub(r"\$\$Lambda.*", "$$Lambda", cls or "")


def _same_beans(old, new) -> None:
    """Equal names, classes and aliases; the result has only the generated configuration classes on top."""
    assert {n for n in set(new.beans) - set(old.beans) if not CONFIG_CLASS.match(n[0].upper() + n[1:])} == set()
    assert set(old.beans) <= set(new.beans), set(old.beans) - set(new.beans)
    for n, b in old.beans.items():
        assert _plain(new.cls(n)) == _plain(b["class"]), n
        assert sorted(new.beans[n].get("aliases") or []) == sorted(b.get("aliases") or []), n
        assert (new.beans[n].get("refs"), new.beans[n].get("values")) == (b.get("refs"), b.get("values")), n


def test_an_alias_of_a_bean_in_another_file_is_the_same_object(tmp_path):
    java = [
        _java("", "Pool", '    public String getName() { return "pool"; }'),
        _java("", "XmlUser", "    private Pool pool;\n    public void setPool(Pool pool) { this.pool = pool; }\n"
                             "    public Pool getPool() { return pool; }"),
        # found by the generated class's own scan of its package
        (f"{SRC}/boot/ByName.java", f"""package {PKG};
import com.example.shop.Pool;
import org.springframework.beans.factory.BeanFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.stereotype.Component;
@Component
public class ByName {{
    private final Pool pool;
    private final BeanFactory factory;
    public ByName(@Qualifier("shopPool") Pool pool, BeanFactory factory) {{ this.pool = pool; this.factory = factory; }}
    public Pool getPool() {{ return pool; }}
    public boolean isSameObject() {{ return factory.getBean("shopPool") == factory.getBean("pool")
            && factory.getBean("secondName") == pool; }}
}}
"""),
    ]
    xml = {"alias.xml": '    <alias name="pool" alias="shopPool"/>\n    <alias name="pool" alias="secondName"/>\n',
           # these stay in the XML: nobody answered for them
           "beans.xml": '    <bean id="pool" class="com.example.shop.Pool"/>\n'
                        '    <bean id="xmlUser" class="com.example.shop.XmlUser" p:pool-ref="shopPool"/>\n'}
    plan, old, new = _both(tmp_path, "alias", xml, java, gone=["alias.xml"])
    _same_beans(old, new)
    assert plan.rows[0]["by_rule"] == ["alias", "alias"]
    for run in (old, new):
        assert run.value("byName", "sameObject") == "true"
        assert run.ref("byName", "pool") == run.ref("xmlUser", "pool") == "pool"
        assert sorted(run.beans["pool"]["aliases"]) == ["secondName", "shopPool"]


COMPONENT = "@org.springframework.stereotype.{}"


def test_the_scans_of_both_contexts_register_the_same_classes(tmp_path):
    java = [
        _java("svc", "OrderService", ann=COMPONENT.format("Service")),
        _java("svc", "Named", ann='@org.springframework.stereotype.Component("ownName")'),
        _java("svc", "SkipMeService", ann=COMPONENT.format("Service")),              # out by the regex filter
        _java("svc", "PlainMarked", ann="@com.example.shop.Marker"),                 # in by the annotation filter only
        _java("svc", "Nested", "    @org.springframework.stereotype.Component\n    public static class In {}"),
        _java("svc", "Scanned", "    @org.springframework.context.annotation.Bean\n"
                                "    public StringBuilder made() { return new StringBuilder(); }",
              ann="@org.springframework.context.annotation.Configuration"),
        _java("web", "OrderController", ann=COMPONENT.format("Controller")),
        _java("web", "WebHelper", ann=COMPONENT.format("Component")),                # the web scan takes controllers only
        _java("far", "FarDao", ann=COMPONENT.format("Repository")),
        _java("far", "FarOther", ann=COMPONENT.format("Repository")),                # out by the resource pattern
        _java("", "Marker", ann="@java.lang.annotation.Retention(java.lang.annotation.RetentionPolicy.RUNTIME)",
              kind="@interface"),
    ]
    xml = {
        "root.xml": '    <context:annotation-config/>\n'
                    '    <context:component-scan base-package="com.example.shop.svc, com.example.shop.web">\n'
                    '        <context:include-filter type="annotation" expression="com.example.shop.Marker"/>\n'
                    '        <context:exclude-filter type="annotation" '
                    'expression="org.springframework.stereotype.Controller"/>\n'
                    '        <context:exclude-filter type="assignable" expression="com.example.shop.web.WebHelper"/>\n'
                    '        <context:exclude-filter type="regex" expression="com\\.example\\..*\\.Skip.*"/>\n'
                    '    </context:component-scan>\n'
                    '    <context:component-scan base-package="com.example.shop.far" resource-pattern="**/*Dao.class"/>\n',
        "servlet.xml": '    <context:component-scan base-package="com.example.shop" use-default-filters="false">\n'
                       '        <context:include-filter type="annotation" '
                       'expression="org.springframework.stereotype.Controller"/>\n'
                       '    </context:component-scan>\n'}
    plan, old, new = _both(tmp_path, "scan", xml, java)
    _same_beans(old, new)
    want = {"orderService", "ownName", "plainMarked", "nested.In", "scanned", "made", "orderController", "farDao"}
    for run in (old, new):
        have = {n for n, b in run.beans.items() if b["class"].startswith("com.example.shop.") or n == "made"}
        assert want <= {n.rsplit("svc.", 1)[-1] for n in have} | have, sorted(have)
        assert not have & {"skipMeService", "webHelper", "farOther"}, sorted(have)
    assert [r["xml_state"] for r in plan.rows] == ["deleted", "deleted"]


def test_an_explicit_bean_wins_over_a_scanned_class_of_the_same_name(tmp_path):
    java = [
        _java("svc", "Clock", '    public String getKind() { return "scanned"; }', ann=COMPONENT.format("Component")),
        _java("", "FixedClock", '    public String getKind() { return "explicit"; }'),
        _java("", "JavaClock", '    public String getKind() { return "bean method"; }'),
        _java("svc", "Watch", '    public String getKind() { return "scanned"; }', ann=COMPONENT.format("Component")),
        (f"{SRC}/boot/OwnConfig.java", f"""package {PKG};
import org.springframework.context.annotation.*;
@Configuration
public class OwnConfig {{ @Bean public com.example.shop.JavaClock other() {{ return new com.example.shop.JavaClock(); }} }}
"""),
    ]
    xml = {"scan.xml": '    <context:component-scan base-package="com.example.shop.svc"/>\n',
           "beans.xml": '    <bean id="clock" class="com.example.shop.FixedClock"/>\n'}
    _plan, old, new = _both(tmp_path, "override", xml, java, gone=["scan.xml"])
    _same_beans(old, new)
    for run in (old, new):
        assert run.value("clock", "kind") == "explicit" and run.value("watch", "kind") == "scanned"


ASPECTJ = ("        <dependency>\n            <groupId>org.springframework.boot</groupId>\n"
           "            <artifactId>spring-boot-starter-aspectj</artifactId>\n        </dependency>\n")


@pytest.mark.parametrize("attrs", ["", ' proxy-target-class="true" expose-proxy="true"'])
def test_an_aspect_advises_the_same_bean(tmp_path, attrs):
    java = [
        _java("svc", "Greeter", "    String greet();", kind="interface"),
        _java("svc", "GreeterImpl", '    public String greet() { return "hello"; }\n'
                                    '    public String getGreeting() { return greet(); }',
              ann=COMPONENT.format("Service"), ext="implements Greeter"),
        _java("svc", "Loud", '    @org.aspectj.lang.annotation.Around("execution(* com.example.shop.svc.*Impl.*(..))")\n'
                             "    public Object loud(org.aspectj.lang.ProceedingJoinPoint p) throws Throwable {\n"
                             '        return p.proceed() + "!";\n    }',
              ann="@org.aspectj.lang.annotation.Aspect\n" + COMPONENT.format("Component")),
        _java("svc", "Asker", "    private final Greeter greeter;\n"
                              "    public Asker(Greeter greeter) { this.greeter = greeter; }\n"
                              "    public String getAnswer() { return greeter.greet(); }\n"
                              "    public boolean isProxied() { return "
                              "org.springframework.aop.support.AopUtils.isAopProxy(greeter); }",
              ann=COMPONENT.format("Service")),
    ]
    xml = {"aop.xml": f'    <aop:aspectj-autoproxy{attrs}/>\n'
                      '    <context:component-scan base-package="com.example.shop.svc"/>\n'}
    plan, old, new = _both(tmp_path, "aspect", xml, java, extra=ASPECTJ)
    assert plan.rows[0]["by_rule"] == ["aop:aspectj-autoproxy", "context:component-scan"]
    _same_beans(old, new)
    for run in (old, new):
        assert run.value("asker", "answer") == "hello!" and run.value("asker", "proxied") == "true"
        assert "$$SpringCGLIB" in run.cls("greeterImpl")
