"""A generator is proven by running what it generates (contract v2.1z-dv part 10).

An upgraded project on the framework stand-in (the upgrade's own generated application class importing two XML
files), a hand-written correct answer per file, ``plan_edits`` applied to a copy, both trees built with Maven and
STARTED: every bean of the original is present in the result with the same class and the same wiring.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from sbmig.beanjava import Answer, check_answer, plan_edits, survey
from sbmig.fwupgrade.skeleton import application_source

pytestmark = pytest.mark.integration

ROOT_PKG = "com.example.shop"
PKG = "com.example.shop.boot"
APP = "src/main/java/com/example/shop/ShopApplication.java"
OLD_APP = "src/main/java/com/example/shop/boot/ShopApplication.java"      # what write_war_project writes
NS = ('xmlns="http://www.springframework.org/schema/beans" '
      'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:p="http://www.springframework.org/schema/p" '
      'xmlns:util="http://www.springframework.org/schema/util" '
      'xmlns:context="http://www.springframework.org/schema/context" '
      'xsi:schemaLocation="http://www.springframework.org/schema/beans '
      'http://www.springframework.org/schema/beans/spring-beans.xsd '
      'http://www.springframework.org/schema/util http://www.springframework.org/schema/util/spring-util.xsd '
      'http://www.springframework.org/schema/context '
      'http://www.springframework.org/schema/context/spring-context.xsd"')

CONTEXT = f"""<?xml version="1.0" encoding="UTF-8"?>
<beans {NS}>

    <context:annotation-config/>

    <!-- The order service. -->
    <bean id="orderService" name="orders" class="com.example.shop.OrderService"
          p:dao-ref="orderDao" p:region="${{shop.region:KR}}"/>
    <alias name="orderService" alias="mainOrders"/>

    <!-- A FactoryBean: "sequence" is the Sequence it makes. -->
    <bean id="sequence" class="com.example.shop.SequenceFactoryBean" p:start="100"/>
    <bean id="inspector" class="com.example.shop.Inspector" p:factory-ref="&amp;sequence" p:sequence-ref="sequence"/>

    <util:list id="codes"><value>A</value><value>B</value></util:list>
</beans>
"""
DAO = f"""<?xml version="1.0" encoding="UTF-8"?>
<beans {NS}>
    <bean id="orderDao" class="com.example.shop.OrderDao" init-method="init" p:table="orders"/>
</beans>
"""
SOURCES = {
    "OrderDao": """package com.example.shop;
public class OrderDao {
    private String table;
    private boolean ready;
    public void setTable(String table) { this.table = table; }
    public String getTable() { return table; }
    public void init() { ready = true; }
    public String getReady() { return String.valueOf(ready); }
}
""",
    "OrderService": """package com.example.shop;
public class OrderService {
    private OrderDao dao;
    private String region;
    public void setDao(OrderDao dao) { this.dao = dao; }
    public OrderDao getDao() { return dao; }
    public void setRegion(String region) { this.region = region; }
    public String getRegion() { return region; }
}
""",
    "Sequence": """package com.example.shop;
public class Sequence {
    private final long start;
    public Sequence(long start) { this.start = start; }
    public String getStart() { return String.valueOf(start); }
}
""",
    "SequenceFactoryBean": """package com.example.shop;
import org.springframework.beans.factory.FactoryBean;
public class SequenceFactoryBean implements FactoryBean<Sequence> {
    private long start;
    public void setStart(long start) { this.start = start; }
    public Sequence getObject() { return new Sequence(start); }
    public Class<?> getObjectType() { return Sequence.class; }
}
""",
    "Inspector": """package com.example.shop;
public class Inspector {
    private Object factory;
    private Sequence sequence;
    public void setFactory(Object factory) { this.factory = factory; }
    public String getFactoryClass() { return factory.getClass().getSimpleName(); }
    public void setSequence(Sequence sequence) { this.sequence = sequence; }
    public Sequence getSequence() { return sequence; }
}
""",
}

CONTEXT_JAVA = f"""package {PKG};

import java.util.ArrayList;
import java.util.List;

import com.example.shop.OrderDao;
import com.example.shop.OrderService;
import com.example.shop.SequenceFactoryBean;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class ApplicationContextBeanConfig {{

    @Bean(name = {{"orderService", "orders", "mainOrders"}})
    public OrderService orderService(@Qualifier("orderDao") OrderDao dao, @Value("${{shop.region:KR}}") String region) {{
        OrderService service = new OrderService();
        service.setDao(dao);
        service.setRegion(region);
        return service;
    }}

    @Bean(name = "sequence")
    public SequenceFactoryBean sequence() {{
        SequenceFactoryBean factory = new SequenceFactoryBean();
        factory.setStart(100);
        return factory;
    }}

    @Bean(name = "codes")
    public List<String> codes() {{
        List<String> codes = new ArrayList<>();
        codes.add("A");
        codes.add("B");
        return codes;
    }}
}}
"""
DAO_JAVA = f"""package {PKG};

import com.example.shop.OrderDao;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class ShopDaoBeanConfig {{

    @Bean(name = "orderDao", initMethod = "init")
    public OrderDao orderDao() {{
        OrderDao dao = new OrderDao();
        dao.setTable("orders");
        return dao;
    }}
}}
"""


def _app_source(imports: list[str]) -> str:
    return application_source(ROOT_PKG, "ShopApplication", imports, war=True, scan_package=PKG)


def _write_app(root: Path, imports: list[str]) -> None:
    """The upgrade's application class in the root package, in place of the one ``write_war_project`` wrote."""
    (root / OLD_APP).unlink()
    (root / APP).write_text(_app_source(imports), encoding="utf-8")


def _write_project(root: Path) -> None:
    from tests.fwupgrade.standin import write_war_project
    write_war_project(root, artifact_id="beanjava-shop", context_xml=CONTEXT, resources={"shop-dao.xml": DAO})
    _write_app(root, ["classpath:applicationContext.xml", "classpath:shop-dao.xml"])
    for name, src in SOURCES.items():
        p = root / "src/main/java/com/example/shop" / f"{name}.java"
        p.write_text(src, encoding="utf-8")


def _same(cls: str) -> str:
    # a lambda's runtime class name differs from run to run
    return re.sub(r"\$\$Lambda.*", "$$Lambda", cls or "")


def _apply(root: Path, plan) -> None:
    for e in plan.edits:
        p = root / e.path
        if e.kind == "delete":
            p.unlink()
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(e.data)


def test_a_planned_result_starts_with_every_bean_of_the_original(tmp_path):
    from tests.fwupgrade.standin import build, ensure_installed, start
    tools = ensure_installed()
    before = tmp_path / "before"
    _write_project(before)
    after = tmp_path / "after"
    shutil.copytree(before, after)

    s = survey(after, [APP], cfg=None)
    ctx, dao = s.files
    assert [e.stay_why for e in ctx.elements] == ["namespace-element", "", "", "", "factory-reference", ""]
    assert (ctx.target.class_name, dao.target.class_name) == ("ApplicationContextBeanConfig", "ShopDaoBeanConfig")
    answers = {ctx.path: Answer(status="ok", files={ctx.target.java_path: CONTEXT_JAVA}),
               dao.path: Answer(status="ok", files={dao.target.java_path: DAO_JAVA})}
    for f in (ctx, dao):
        assert check_answer(s, f, answers[f.path]) == []
    plan = plan_edits(s, answers)
    _apply(after, plan)
    assert not (after / dao.path).exists()
    kept = (after / ctx.path).read_text(encoding="utf-8")
    assert "inspector" in kept and "orderService" not in kept and "context:annotation-config" not in kept
    assert (after / APP).read_text(encoding="utf-8") == _app_source(["classpath:applicationContext.xml"])

    old = start(build(before, tools=tools))
    assert old.ok, old.error + old.log
    new = start(build(after, tools=tools))
    assert new.ok, new.error + new.log

    for n in ["orderService", "sequence", "inspector", "codes", "orderDao"]:
        assert old.cls(n), (n, sorted(old.beans))
    for n, b in old.beans.items():
        assert _same(new.cls(n)) == _same(b["class"]), (n, b["class"], new.cls(n))
        assert sorted(new.beans[n].get("aliases") or []) == sorted(b.get("aliases") or []), n
    assert sorted(new.beans["orderService"]["aliases"]) == ["mainOrders", "orders"]
    assert new.cls("sequence") == old.cls("sequence") == "com.example.shop.Sequence"
    assert new.value("orderDao", "table") == "orders" and new.value("orderDao", "ready") == "true"
    assert new.ref("orderService", "dao") == "orderDao"
    assert new.value("orderService", "region") == "KR"
    assert new.value("inspector", "factoryClass") == old.value("inspector", "factoryClass") == \
        "SequenceFactoryBean"
    assert new.ref("inspector", "sequence") == old.ref("inspector", "sequence")


SERVICES = f"""<?xml version="1.0" encoding="UTF-8"?>
<beans {NS}>
    <bean id="orderService" name="orders" class="com.example.shop.OrderService"
          p:dao-ref="orderDao" p:region="${{shop.region:KR}}"/>
    <alias name="orderService" alias="mainOrders"/>
    <util:list id="codes"><value>A</value><value>B</value></util:list>
</beans>
"""
ROOT = f"""<?xml version="1.0" encoding="UTF-8"?>
<beans {NS}>
    <import resource="services.xml"/>
    <import resource="shop-dao.xml"/>
</beans>
"""


def test_an_import_only_root_goes_with_the_files_it_imports_and_the_result_starts(tmp_path):
    from tests.fwupgrade.standin import build, ensure_installed, start, write_war_project
    tools = ensure_installed()
    before = tmp_path / "before"
    write_war_project(before, artifact_id="beanjava-root",
                      resources={"root.xml": ROOT, "services.xml": SERVICES, "shop-dao.xml": DAO})
    _write_app(before, ["classpath:root.xml"])
    for name, src in SOURCES.items():
        (before / "src/main/java/com/example/shop" / f"{name}.java").write_text(src, encoding="utf-8")
    after = tmp_path / "after"
    shutil.copytree(before, after)

    s = survey(after, [APP], cfg=None)
    root, services, dao = s.files
    assert root.why == "nothing-offered" and services.why == dao.why == ""
    services_java = (CONTEXT_JAVA.replace("ApplicationContextBeanConfig", services.target.class_name)
                     .replace("import com.example.shop.SequenceFactoryBean;\n", "")
                     .replace('''    @Bean(name = "sequence")
    public SequenceFactoryBean sequence() {
        SequenceFactoryBean factory = new SequenceFactoryBean();
        factory.setStart(100);
        return factory;
    }

''', ""))
    answers = {services.path: Answer(status="ok", files={services.target.java_path: services_java}),
               dao.path: Answer(status="ok", files={dao.target.java_path: DAO_JAVA})}
    for f in (services, dao):
        assert check_answer(s, f, answers[f.path]) == []
    plan = plan_edits(s, answers)
    _apply(after, plan)
    assert not any((after / f.path).exists() for f in (root, services, dao))
    assert (after / APP).read_text(encoding="utf-8") == _app_source([])

    old = start(build(before, tools=tools))
    assert old.ok, old.error + old.log
    new = start(build(after, tools=tools))
    assert new.ok, new.error + new.log
    for n in ["orderService", "codes", "orderDao"]:
        assert old.cls(n), (n, sorted(old.beans))
    for n, b in old.beans.items():
        assert _same(new.cls(n)) == _same(b["class"]), (n, b["class"], new.cls(n))
        assert sorted(new.beans[n].get("aliases") or []) == sorted(b.get("aliases") or []), n
    assert new.ref("orderService", "dao") == "orderDao" and new.value("orderDao", "ready") == "true"


# ---- what Spring calls at shutdown (the facts rule 2 of the system prompt rests on) -------------------------------

LIFE_SOURCES = {
    "Named": """package com.example.shop;
public abstract class Named {
    protected String name;
    public void setName(String name) { this.name = name; }
    protected void mark(String how) { System.out.println("BJ-DESTROY:" + name + ":" + how); }
}
""",
    "Ac": """package com.example.shop;
public class Ac extends Named implements AutoCloseable {
    public void close() { mark("close"); }
}
""",
    "Cl": """package com.example.shop;
public class Cl extends Named implements java.io.Closeable {
    public void close() { mark("close"); }
}
""",
    "Pc": """package com.example.shop;
public class Pc extends Named {
    public void close() { mark("close"); }
}
""",
    "Ps": """package com.example.shop;
public class Ps extends Named {
    public void shutdown() { mark("shutdown"); }
}
""",
    "Stopper": """package com.example.shop;
public class Stopper extends Named {
    public void stop() { mark("stop"); }
    public void close() { mark("close"); }
}
""",
}
LIFE_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<beans {NS}>
    <bean id="acXml" class="com.example.shop.Ac" p:name="acXml"/>
    <bean id="clXml" class="com.example.shop.Cl" p:name="clXml"/>
    <bean id="pcXml" class="com.example.shop.Pc" p:name="pcXml"/>
    <bean id="psXml" class="com.example.shop.Ps" p:name="psXml"/>
    <bean id="stopXml" class="com.example.shop.Stopper" destroy-method="stop" p:name="stopXml"/>
</beans>
"""
LIFE_JAVA = f"""package {PKG};

import com.example.shop.*;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class LifeProbeConfig {{
    private static <T extends Named> T named(T t, String n) {{ t.setName(n); return t; }}

    @Bean public Ac acJava() {{ return named(new Ac(), "acJava"); }}
    @Bean(destroyMethod = "") public Ac acJavaOff() {{ return named(new Ac(), "acJavaOff"); }}
    @Bean public Cl clJava() {{ return named(new Cl(), "clJava"); }}
    @Bean public Pc pcJava() {{ return named(new Pc(), "pcJava"); }}
    @Bean(destroyMethod = "") public Pc pcJavaOff() {{ return named(new Pc(), "pcJavaOff"); }}
    @Bean public Ps psJava() {{ return named(new Ps(), "psJava"); }}
    @Bean(destroyMethod = "") public Ps psJavaOff() {{ return named(new Ps(), "psJavaOff"); }}
    @Bean(destroyMethod = "stop") public Stopper stopJava() {{ return named(new Stopper(), "stopJava"); }}
}}
"""


def _destroyed(log: str) -> set[str]:
    return {ln.split("BJ-DESTROY:", 1)[1].strip() for ln in log.splitlines() if "BJ-DESTROY:" in ln}


def test_what_spring_calls_at_shutdown_for_xml_and_bean_methods(tmp_path):
    from tests.fwupgrade.standin import build, ensure_installed, start, write_war_project
    tools = ensure_installed()
    root = tmp_path / "life"
    write_war_project(root, artifact_id="beanjava-life", context_xml=LIFE_XML)
    for name, src in LIFE_SOURCES.items():
        (root / "src/main/java/com/example/shop" / f"{name}.java").write_text(src, encoding="utf-8")
    (root / "src/main/java/com/example/shop/boot/LifeProbeConfig.java").write_text(LIFE_JAVA, encoding="utf-8")
    res = start(build(root, tools=tools))
    assert res.ok, res.error + res.log
    assert _destroyed(res.log) == {
        # XML without destroy-method: AutoCloseable / Closeable are closed, a plain close() / shutdown() is not
        "acXml:close", "clXml:close",
        # XML with destroy-method: that method only
        "stopXml:stop",
        # @Bean default: AutoCloseable closed, and a public close() / shutdown() is inferred
        "acJava:close", "clJava:close", "pcJava:close", "psJava:shutdown",
        # @Bean(destroyMethod = "stop")
        "stopJava:stop",
        # destroyMethod = "" switches every call off, AutoCloseable included: acJavaOff, pcJavaOff, psJavaOff
    }


LIFE_ANSWER = f"""package {PKG};

import com.example.shop.Ac;
import com.example.shop.Cl;
import com.example.shop.Pc;
import com.example.shop.Ps;
import com.example.shop.Stopper;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class ApplicationContextBeanConfig {{

    @Bean(name = "acXml")
    public Ac acXml() {{ Ac b = new Ac(); b.setName("acXml"); return b; }}

    @Bean(name = "clXml")
    public Cl clXml() {{ Cl b = new Cl(); b.setName("clXml"); return b; }}

    @Bean(name = "pcXml", destroyMethod = "")
    public Pc pcXml() {{ Pc b = new Pc(); b.setName("pcXml"); return b; }}

    @Bean(name = "psXml", destroyMethod = "")
    public Ps psXml() {{ Ps b = new Ps(); b.setName("psXml"); return b; }}

    @Bean(name = "stopXml", destroyMethod = "stop")
    public Stopper stopXml() {{ Stopper b = new Stopper(); b.setName("stopXml"); return b; }}
}}
"""


def test_the_shutdown_rule_of_the_prompt_keeps_the_shutdown_calls(tmp_path):
    from tests.fwupgrade.standin import build, ensure_installed, start, write_war_project
    tools = ensure_installed()
    before = tmp_path / "before"
    write_war_project(before, artifact_id="beanjava-shutdown", context_xml=LIFE_XML)
    for name, src in LIFE_SOURCES.items():
        (before / "src/main/java/com/example/shop" / f"{name}.java").write_text(src, encoding="utf-8")
    _write_app(before, ["classpath:applicationContext.xml"])
    after = tmp_path / "after"
    shutil.copytree(before, after)
    s = survey(after, [APP], cfg=None)
    f = s.files[0]
    assert [e.closeable for e in f.elements] == [True, True, False, False, False]
    good = Answer(status="ok", files={f.target.java_path: LIFE_ANSWER})
    assert check_answer(s, f, good) == []
    wrong = Answer(status="ok", files={f.target.java_path: LIFE_ANSWER.replace(
        '@Bean(name = "acXml")', '@Bean(name = "acXml", destroyMethod = "")')})
    assert [x.code for x in check_answer(s, f, wrong)] == ["destroy-lost"]
    _apply(after, plan_edits(s, {f.path: good}))
    old = start(build(before, tools=tools))
    assert old.ok, old.error + old.log
    new = start(build(after, tools=tools))
    assert new.ok, new.error + new.log
    assert _destroyed(old.log) == _destroyed(new.log) == {"acXml:close", "clXml:close", "stopXml:stop"}
