"""The generated application class, registrations class and application.properties on a real Spring Boot 4.1.0.

A small classic project (web.xml with an mvc dispatcher, two filters, a listener, a framework filter and a
session timeout; a root context XML; a carried dispatcher file) is planned with ``plan_web``, the files are
generated with ``skeleton``, compiled with ``javac`` against the Boot 4.1.0 classpath that ``mvn -o
dependency:build-classpath`` resolves from the local repository, and started in a child JVM with an embedded Tomcat
on a random port. The child prints what it sees; the test asserts on that.

``no_datasource_props`` evidence: with ``spring-jdbc`` but without the JDBC starter the context starts with no
``DataSource`` whether or not the exclusion is written (so it is harmless); with the JDBC starter and no URL the
context fails unless the exclusion is written (so the Boot 4.1 class names are the right ones).

Skipped with a reason when no JDK 21, no Maven or no Boot 4.1.0 in the local repository is found."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from sbmig.analyze.webxml import parse_web_xml
from sbmig.fwupgrade.model import DispatcherFile, Prop
from sbmig.fwupgrade.rules import load_rules
from sbmig.fwupgrade.skeleton import (
    application_names,
    application_source,
    merge_properties,
    no_datasource_props,
    registrations_source,
    root_package,
)
from sbmig.fwupgrade.webplan import plan_web
from sbmig.restructure.webxml_registrations import ClassInfo

pytestmark = pytest.mark.integration

BOOT = "4.1.0"
M2 = Path.home() / ".m2" / "repository"
BEANS = ('<beans xmlns="http://www.springframework.org/schema/beans" '
         'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
         'xsi:schemaLocation="http://www.springframework.org/schema/beans '
         'https://www.springframework.org/schema/beans/spring-beans.xsd">\n')

WEB_XML = """<?xml version="1.0" encoding="UTF-8"?>
<web-app xmlns="https://jakarta.ee/xml/ns/jakartaee" version="6.0">
  <context-param><param-name>spring.profiles.active</param-name><param-value>dev</param-value></context-param>
  <context-param><param-name>appMode</param-name><param-value>prod</param-value></context-param>
  <context-param><param-name>shop.region</param-name><param-value>north</param-value></context-param>
  <context-param><param-name>my_param</param-name><param-value>v-underscore</param-value></context-param>
  <context-param><param-name>myParam</param-name><param-value>v-upper</param-value></context-param>
  <filter><filter-name>zeta</filter-name><filter-class>com.example.shop.web.ZetaFilter</filter-class></filter>
  <filter><filter-name>lazy</filter-name>
    <filter-class>com.example.fw.web.ExampleLazyTransactionReleaseFilter</filter-class></filter>
  <filter><filter-name>alpha</filter-name><filter-class>com.example.shop.web.AlphaFilter</filter-class>
    <init-param><param-name>tag</param-name><param-value>A</param-value></init-param>
    <init-param><param-name>password</param-name><param-value>PLANTED_VALUE_77</param-value></init-param></filter>
  <filter-mapping><filter-name>zeta</filter-name><url-pattern>/*</url-pattern></filter-mapping>
  <filter-mapping><filter-name>lazy</filter-name><url-pattern>/*</url-pattern></filter-mapping>
  <filter-mapping><filter-name>alpha</filter-name><url-pattern>/*</url-pattern></filter-mapping>
  <filter><filter-name>mark</filter-name><filter-class>com.example.shop.web.MarkFilter</filter-class></filter>
  <filter-mapping><filter-name>mark</filter-name><servlet-name>action</servlet-name></filter-mapping>
  <listener><listener-class>com.example.shop.web.StartupListener</listener-class></listener>
  <servlet><servlet-name>action</servlet-name>
    <servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class>
    <load-on-startup>1</load-on-startup></servlet>
  <servlet-mapping><servlet-name>action</servlet-name><url-pattern>*.mvc</url-pattern></servlet-mapping>
  <servlet><servlet-name>json</servlet-name>
    <servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class></servlet>
  <servlet-mapping><servlet-name>json</servlet-name><url-pattern>*.json</url-pattern></servlet-mapping>
  <servlet><servlet-name>echo</servlet-name><servlet-class>com.example.shop.web.EchoServlet</servlet-class></servlet>
  <servlet-mapping><servlet-name>echo</servlet-name><url-pattern>/echo/*</url-pattern></servlet-mapping>
  <session-config><session-timeout>20</session-timeout>
    <cookie-config><name>SHOPSID</name><http-only>true</http-only></cookie-config></session-config>
</web-app>
"""

SOURCES = {
    "com/example/shop/service/GreetingService.java": """package com.example.shop.service;
public class GreetingService {
    private String greeting;
    public void setGreeting(String greeting) { this.greeting = greeting; }
    public String getGreeting() { return greeting; }
}
""",
    "com/example/shop/service/StrayComponent.java": """package com.example.shop.service;
@org.springframework.stereotype.Component
public class StrayComponent {
}
""",
    "com/example/shop/web/Trace.java": """package com.example.shop.web;
public final class Trace {
    public static final java.util.List<String> CALLS = new java.util.concurrent.CopyOnWriteArrayList<>();
    public static volatile boolean started;
    public static volatile String secret;
    private Trace() { }
}
""",
    "com/example/shop/web/ZetaFilter.java": """package com.example.shop.web;
public class ZetaFilter implements jakarta.servlet.Filter {
    @Override
    public void doFilter(jakarta.servlet.ServletRequest req, jakarta.servlet.ServletResponse res,
                         jakarta.servlet.FilterChain chain) throws java.io.IOException, jakarta.servlet.ServletException {
        Trace.CALLS.add("zeta");
        chain.doFilter(req, res);
    }
}
""",
    "com/example/shop/web/AlphaFilter.java": """package com.example.shop.web;
public class AlphaFilter implements jakarta.servlet.Filter {
    private String tag = "?";
    @Override
    public void init(jakarta.servlet.FilterConfig config) {
        tag = config.getInitParameter("tag");
        Trace.secret = config.getInitParameter("password");
    }
    @Override
    public void doFilter(jakarta.servlet.ServletRequest req, jakarta.servlet.ServletResponse res,
                         jakarta.servlet.FilterChain chain) throws java.io.IOException, jakarta.servlet.ServletException {
        Trace.CALLS.add("alpha:" + tag);
        chain.doFilter(req, res);
    }
}
""",
    "com/example/shop/web/MarkFilter.java": """package com.example.shop.web;
public class MarkFilter implements jakarta.servlet.Filter {
    @Override
    public void doFilter(jakarta.servlet.ServletRequest req, jakarta.servlet.ServletResponse res,
                         jakarta.servlet.FilterChain chain) throws java.io.IOException, jakarta.servlet.ServletException {
        Trace.CALLS.add("mark:" + ((jakarta.servlet.http.HttpServletRequest) req).getRequestURI());
        chain.doFilter(req, res);
    }
}
""",
    "com/example/shop/web/TagFilter.java": """package com.example.shop.web;
public class TagFilter implements jakarta.servlet.Filter {
    private String tag;
    @Override
    public void init(jakarta.servlet.FilterConfig config) { tag = config.getInitParameter("tag"); }
    @Override
    public void doFilter(jakarta.servlet.ServletRequest req, jakarta.servlet.ServletResponse res,
                         jakarta.servlet.FilterChain chain) throws java.io.IOException, jakarta.servlet.ServletException {
        Trace.CALLS.add(tag + ":" + ((jakarta.servlet.http.HttpServletRequest) req).getRequestURI());
        chain.doFilter(req, res);
    }
}
""",
    "com/example/shop/web/ExampleLazyTransactionReleaseFilter.java": """package com.example.shop.web;
public class ExampleLazyTransactionReleaseFilter implements jakarta.servlet.Filter {
    @Override
    public void doFilter(jakarta.servlet.ServletRequest req, jakarta.servlet.ServletResponse res,
                         jakarta.servlet.FilterChain chain) throws java.io.IOException, jakarta.servlet.ServletException {
        Trace.CALLS.add("own-filter:" + ((jakarta.servlet.http.HttpServletRequest) req).getRequestURI());
        chain.doFilter(req, res);
    }
}
""",
    "com/example/shop/web/StartupListener.java": """package com.example.shop.web;
public class StartupListener implements jakarta.servlet.ServletContextListener {
    @Override
    public void contextInitialized(jakarta.servlet.ServletContextEvent e) { Trace.started = true; }
}
""",
    "com/example/shop/web/EchoServlet.java": """package com.example.shop.web;
public class EchoServlet extends jakarta.servlet.http.HttpServlet {
    @Override
    protected void doGet(jakarta.servlet.http.HttpServletRequest req, jakarta.servlet.http.HttpServletResponse res)
            throws java.io.IOException {
        req.getSession(true);
        res.getWriter().write("mode=" + getServletContext().getInitParameter("appMode")
                + " region=" + getServletContext().getInitParameter("shop.region")
                + " under=" + getServletContext().getInitParameter("my_param")
                + " upper=" + getServletContext().getInitParameter("myParam"));
    }
}
""",
    "com/example/shop/web/ListController.java": """package com.example.shop.web;
public class ListController implements org.springframework.web.servlet.mvc.Controller {
    @Override
    public org.springframework.web.servlet.ModelAndView handleRequest(jakarta.servlet.http.HttpServletRequest req,
            jakarta.servlet.http.HttpServletResponse res) throws Exception {
        res.getWriter().write(req.getAttribute("tagged") != null ? "list+tag" : "list");
        return null;
    }
}
""",
    "com/example/shop/web/TagInterceptor.java": """package com.example.shop.web;
public class TagInterceptor implements org.springframework.web.servlet.HandlerInterceptor {
    @Override
    public boolean preHandle(jakarta.servlet.http.HttpServletRequest req, jakarta.servlet.http.HttpServletResponse res,
                             Object handler) {
        req.setAttribute("tagged", Boolean.TRUE);
        return true;
    }
}
""",
    "com/example/shop/web/AuthInterceptor.java": """package com.example.shop.web;
public class AuthInterceptor implements org.springframework.web.servlet.HandlerInterceptor {
}
""",
    "probe/Probe.java": """package probe;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import javax.sql.DataSource;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.context.ConfigurableApplicationContext;

public class Probe {
    public static void main(String[] args) throws Exception {
        Class<?> app = Class.forName(args[0]);
        String[] rest = java.util.Arrays.copyOfRange(args, 1, args.length);
        ConfigurableApplicationContext ctx;
        try {
            ctx = new SpringApplicationBuilder(app).properties("server.port=0", "logging.level.root=WARN").run(rest);
        } catch (Throwable t) {
            Throwable root = t;
            while (root.getCause() != null) root = root.getCause();
            System.out.println("FAIL\\t" + t.getClass().getSimpleName() + "\\t" + t.getMessage() + " | " + root.getMessage());
            System.exit(3);
            return;
        }
        out("super", app.getSuperclass().getName());
        out("devOnly", String.valueOf(ctx.containsBean("devOnly")));
        out("greeting", ctx.containsBean("greetingService")
                ? ((com.example.shop.service.GreetingService) ctx.getBean("greetingService")).getGreeting() : "-");
        out("authInterceptor", String.valueOf(ctx.containsBean("authInterceptor")));
        out("stray", String.valueOf(ctx.getBeanNamesForType(com.example.shop.service.StrayComponent.class).length));
        out("datasources", String.valueOf(ctx.getBeanNamesForType(DataSource.class).length));
        for (String key : new String[] {"example.web.mvc.url-pattern", "example.web.json.enabled",
                "spring.mvc.view.prefix", "example.web.filter.lazy-tx.enabled", "server.servlet.session.timeout",
                "shop.greeting", "spring.autoconfigure.exclude"}) {
            out("env:" + key, String.valueOf(ctx.getEnvironment().getProperty(key)));
        }
        java.util.Properties file = new java.util.Properties();
        try (var in = Probe.class.getResourceAsStream("/application.properties")) {
            file.load(in);
        }
        for (String key : new String[] {"shop.path", "shop.lead", "shop.marks", "shop.u"}) {
            out("file:" + key, "[" + file.getProperty(key) + "]");
            out("env:" + key, "[" + ctx.getEnvironment().getProperty(key) + "]");
        }
        out("listener", String.valueOf(com.example.shop.web.Trace.started));
        out("secret", String.valueOf(com.example.shop.web.Trace.secret));
        String port = ctx.getEnvironment().getProperty("local.server.port");
        boolean first = true;
        for (String path : System.getProperty("probe.requests", "/x.mvc").split(",")) {
            HttpResponse<String> r = HttpClient.newHttpClient().send(
                    HttpRequest.newBuilder(URI.create("http://localhost:" + port + path)).build(),
                    HttpResponse.BodyHandlers.ofString());
            String body = r.body().replace('\\t', ' ').replace('\\n', ' ');
            System.out.println("H\t" + path + "\t" + r.statusCode() + "\t" + body.substring(0, Math.min(80, body.length()))
                    + "\t" + r.headers().firstValue("Set-Cookie").orElse(""));
            if (first) {
                out("filters", String.join(",", com.example.shop.web.Trace.CALLS));
                first = false;
            }
        }
        out("calls", String.join(",", com.example.shop.web.Trace.CALLS));
        ctx.close();
    }

    static void out(String k, String v) {
        System.out.println("P\\t" + k + "\\t" + v);
    }
}
""",
}


# values other modules may hand over: they must come back unchanged from java.util.Properties
TRICKY = [Prop("shop.path", "C:\\data\\x\\"), Prop("shop.lead", "  two spaces"),
          Prop("shop.marks", "#a=b:c!d"), Prop("shop.u", "caf\u00e9 \\u0041")]


# ---- environment -----------------------------------------------------------------------------------------


def _java_home() -> Path | None:
    homes = [os.environ.get("JAVA21_HOME", ""), os.environ.get("SBMIG_TEST_JAVA21_HOME", "")]
    javac = shutil.which("javac")
    if javac:
        homes.append(str(Path(javac).resolve().parent.parent))
    for h in homes:
        h = h.strip()
        if not h or not (Path(h) / "bin" / "javac").is_file():
            continue
        cp = subprocess.run([str(Path(h) / "bin" / "java"), "-version"], capture_output=True, text=True,
                            timeout=60, check=False)
        if re.search(r'version "21[."]', cp.stderr + cp.stdout):
            return Path(h)
    return None


def _pom(path: Path, jdbc_starter: bool) -> None:
    extra = ("<dependency><groupId>org.springframework.boot</groupId>"
             "<artifactId>spring-boot-starter-jdbc</artifactId></dependency>") if jdbc_starter else ""
    path.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>
    <version>{BOOT}</version><relativePath/></parent>
  <groupId>com.example.probe</groupId><artifactId>probe</artifactId><version>1</version>
  <dependencies>
    <dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-webmvc</artifactId></dependency>
    <dependency><groupId>org.springframework</groupId><artifactId>spring-jdbc</artifactId></dependency>
    {extra}
  </dependencies>
</project>
""", encoding="utf-8")


def _classpath(work: Path, jdbc_starter: bool) -> str:
    d = work / ("cp-jdbc" if jdbc_starter else "cp-plain")
    d.mkdir()
    _pom(d / "pom.xml", jdbc_starter)
    out = d / "cp.txt"
    cp = subprocess.run([shutil.which("mvn") or "mvn", "-o", "-q", "-f", str(d / "pom.xml"),
                         "dependency:build-classpath", f"-Dmdep.outputFile={out}"],
                        capture_output=True, text=True, timeout=300, check=False)
    if cp.returncode != 0 or not out.is_file():
        pytest.skip("the local repository cannot resolve Spring Boot 4.1.0 offline: "
                    + (cp.stdout + cp.stderr).strip()[-300:])
    return out.read_text(encoding="utf-8").strip()


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    home = _java_home()
    if home is None:
        pytest.skip("no JDK 21 (JAVA21_HOME or javac on PATH)")
    if not shutil.which("mvn"):
        pytest.skip("no mvn on PATH")
    for a in ("spring-boot-starter-webmvc", "spring-boot-starter-jdbc"):
        if not (M2 / "org/springframework/boot" / a / BOOT / f"{a}-{BOOT}.pom").is_file():
            pytest.skip(f"the local repository has no org.springframework.boot:{a}:{BOOT}")
    work = tmp_path_factory.mktemp("skeleton-spring")
    return {"home": home, "work": work, "plain": _classpath(work, False), "jdbc": _classpath(work, True)}


# ---- the generated project ----------------------------------------------------------------------------------

PLANTED = "PLANTED_VALUE_77"
SECRET_KEY = "web.init.alphaFilter.password"
PROJECT = {"com.example.shop.web.TagFilter", "com.example.shop.web.ExampleLazyTransactionReleaseFilter", "com.example.shop.web.ZetaFilter", "com.example.shop.web.AlphaFilter", "com.example.shop.web.MarkFilter",
           "com.example.shop.web.StartupListener", "com.example.shop.web.EchoServlet"}
ROOT_CONTEXT = (BEANS + '  <bean id="greetingService" class="com.example.shop.service.GreetingService">\n'
                '    <property name="greeting" value="${shop.greeting}"/>\n  </bean>\n'
                '  <beans profile="dev">\n'
                '    <bean id="devOnly" class="com.example.shop.service.GreetingService"/>\n  </beans>\n</beans>\n')
PREFIX_WEB_XML = """<?xml version="1.0" encoding="UTF-8"?>
<web-app xmlns="https://jakarta.ee/xml/ns/jakartaee" version="6.0">
  <servlet><servlet-name>app</servlet-name>
    <servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class></servlet>
  <servlet-mapping><servlet-name>app</servlet-name><url-pattern>/app/*</url-pattern></servlet-mapping>
</web-app>
"""
# the order matters on Boot: without it the mapping (LOWEST_PRECEDENCE) loses to Boot's resource mapping /**
# (LOWEST_PRECEDENCE - 1) and /app/list.do answers 404 (measured)
PREFIX_DISPATCHER = ('<beans xmlns="http://www.springframework.org/schema/beans" '
                     'xmlns:mvc="http://www.springframework.org/schema/mvc" '
                     'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                     'xsi:schemaLocation="http://www.springframework.org/schema/beans '
                     'https://www.springframework.org/schema/beans/spring-beans.xsd '
                     'http://www.springframework.org/schema/mvc '
                     'https://www.springframework.org/schema/mvc/spring-mvc.xsd">\n'
                     + '  <mvc:interceptors><bean class="com.example.shop.web.TagInterceptor"/></mvc:interceptors>\n'
                     + '  <bean class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
                     + '    <property name="order" value="0"/>\n'
                     + '    <property name="mappings"><props><prop key="/list.do">listController</prop></props>'
                     + '</property>\n  </bean>\n'
                     + '  <bean id="listController" class="com.example.shop.web.ListController"/>\n</beans>\n')


def _generate(env, name: str, web_xml: str, dispatchers: list[DispatcherFile], extra: list[Prop],
              own_classes: frozenset = frozenset()) -> dict:
    """Plan, generate, write and compile one variant of the classic project under ``work/<name>``."""
    rules = load_rules("Example")
    work: Path = env["work"] / name
    model = parse_web_xml(web_xml, "src/main/webapp/WEB-INF/web.xml")
    plan = plan_web(model, dispatchers, rules, lookup=lambda f: ClassInfo(path=f) if f in PROJECT else None,
                    taken_ids={"greetingService", "devOnly"}, data=web_xml.encode("utf-8"),
                    own_classes=own_classes)
    pkg, cls = application_names("com.example.shop", "shop-web", {"com.example.shop.service",
                                                                  "com.example.shop.web"}, rules)
    imports = ["classpath:applicationContext.xml"] + [f"classpath:{Path(p).name}" for p, _ in plan.carried]
    src, res, classes, gen = work / "src", work / "res", work / "classes", work / "gen"
    for rel, text in SOURCES.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(text, encoding="utf-8")
    pdir = gen / pkg.replace(".", "/")
    pdir.mkdir(parents=True)
    app_pkg = root_package("com.example.shop", {"com.example.shop.service", "com.example.shop.web"})
    (gen / app_pkg.replace(".", "/") / f"{cls}.java").write_text(
        application_source(app_pkg, cls, imports, war=True, scan_package=pkg), encoding="utf-8")
    reg = registrations_source(pkg, plan)
    if reg:
        (pdir / "WebXmlRegistrations.java").write_text(reg, encoding="utf-8")
    res.mkdir()
    (res / "applicationContext.xml").write_text(ROOT_CONTEXT, encoding="utf-8")
    for p, data in plan.carried:
        (res / Path(p).name).write_bytes(data)
    existing = "# 기존 설정\nshop.greeting = hello\n".encode()
    props = merge_properties(existing, plan.props + no_datasource_props(rules) + extra)
    (res / "application.properties").write_bytes(props)
    files = sorted(str(p) for p in [*src.rglob("*.java"), *gen.rglob("*.java")])
    cp = subprocess.run([str(env["home"] / "bin" / "javac"), "-encoding", "UTF-8", "--release", "21", "-d",
                         str(classes), "-cp", env["jdbc"], *files], capture_output=True, text=True, timeout=300,
                        check=False)
    assert cp.returncode == 0, cp.stdout + cp.stderr
    return {"fqcn": f"{app_pkg}.{cls}", "classes": classes, "res": res, "gen": gen, "plan": plan, "props": props}


@pytest.fixture(scope="module")
def built(env):
    carried = (BEANS + '  <bean id="authInterceptor" class="com.example.shop.web.AuthInterceptor"/>\n'
               "</beans>\n").encode("utf-8")
    mvc = DispatcherFile(servlet="action", path="src/main/webapp/WEB-INF/action-servlet.xml", data=b"<beans/>",
                         shape="mvc", props=[Prop("example.web.mvc.url-pattern", "*.mvc"),
                                             Prop("spring.mvc.view.prefix", "/WEB-INF/jsp/"),
                                             Prop("spring.mvc.view.suffix", ".jsp")],
                         rest=carried, rest_ids=["authInterceptor"])
    return _generate(env, "classic", WEB_XML, [mvc], TRICKY)


@pytest.fixture(scope="module")
def prefixed(env):
    from sbmig.fwupgrade.dispatcher import read_dispatcher
    from sbmig.fwupgrade.webplan import boot_patterns
    rules = load_rules("Example")
    pats = boot_patterns(parse_web_xml(PREFIX_WEB_XML, "web.xml"), rules)["app"]
    d = read_dispatcher(PREFIX_DISPATCHER.encode(), "src/main/webapp/WEB-INF/app-servlet.xml", "app", rules,
                        patterns=pats)
    return _generate(env, "prefixed", PREFIX_WEB_XML, [d], [])


def _run(env, built, which: str, *args: str, requests: str = "/x.mvc",
         secret: str | None = PLANTED, cwd: Path | None = None) -> tuple[int, dict[str, str], str]:
    cp = os.pathsep.join([str(built["classes"]), str(built["res"]), env[which]])
    extra = [f"--{SECRET_KEY}={secret}"] if secret is not None else []
    p = subprocess.run([str(env["home"] / "bin" / "java"), f"-Dprobe.requests={requests}", "-cp", cp,
                        "probe.Probe", built["fqcn"], *extra, *args],
                       capture_output=True, text=True, timeout=180, check=False, cwd=cwd)
    seen = {}
    for line in p.stdout.splitlines():
        parts = line.split("\t")
        if parts[0] == "P" and len(parts) == 3:
            seen[parts[1]] = parts[2]
        elif parts[0] == "H" and len(parts) == 5:
            seen[f"http:{parts[1]}"] = parts[2]
            seen[f"body:{parts[1]}"] = parts[3]
            seen[f"cookie:{parts[1]}"] = parts[4]
        elif parts[0] == "FAIL":
            seen["FAIL"] = "\t".join(parts[1:])
    return p.returncode, seen, p.stdout[-2000:] + p.stderr[-2000:]


def test_context_starts_with_generated_files(env, built):
    code, seen, log = _run(env, built, "plain")
    assert code == 0, log
    assert seen["super"] == "org.springframework.boot.web.servlet.support.SpringBootServletInitializer"
    # the beans of the imported XML files exist, the placeholder came from application.properties
    assert seen["greeting"] == "hello"
    assert seen["authInterceptor"] == "true"
    # the application package scans nothing of the project
    assert seen["stray"] == "0"
    # filters in web.xml order, the init-param reached the filter, the listener ran
    assert seen["filters"] == "zeta,alpha:A,mark:/x.mvc", log
    assert seen["listener"] == "true"
    assert seen["env:example.web.mvc.url-pattern"] == "*.mvc"
    assert seen["env:example.web.json.enabled"] == "false"
    assert seen["env:spring.mvc.view.prefix"] == "/WEB-INF/jsp/"
    assert seen["env:example.web.filter.lazy-tx.enabled"] == "true"
    assert seen["env:server.servlet.session.timeout"] == "20m"
    assert seen["datasources"] == "0"


def test_context_params_profile_and_cookie_survive(env, built):
    code, seen, log = _run(env, built, "plain", requests="/x.mvc,/echo/a")
    assert code == 0, log
    # spring.profiles.active from a context-param activates the profile bean of the imported XML
    assert seen["devOnly"] == "true", log
    # other context-params reach the servlet context, a dotted name included
    assert seen["http:/echo/a"] == "200", log
    # names that differ only by case or _ stay two parameters (bracket keys, no relaxed binding)
    assert seen["body:/echo/a"] == "mode=prod region=north under=v-underscore upper=v-upper", log
    # the session cookie keeps its web.xml name
    assert seen["cookie:/echo/a"].startswith("SHOPSID="), log
    assert "HttpOnly" in seen["cookie:/echo/a"], log


def test_secret_init_param_comes_from_a_property_only(env, built):
    code, seen, log = _run(env, built, "plain")
    assert code == 0, log
    assert seen["secret"] == PLANTED
    # the value is in no generated file
    for f in [*built["gen"].rglob("*"), *built["res"].rglob("*")]:
        if f.is_file():
            assert PLANTED.encode() not in f.read_bytes(), f
    item = [i.what for i in built["plan"].items if i.code == "WEB_INIT_PARAM"]
    assert f"secret-from-property: alphaFilter, password, {SECRET_KEY}" in item
    # without the property the application refuses to start and names the key
    code, seen, log = _run(env, built, "plain", secret=None)
    assert code == 3, log
    assert SECRET_KEY in seen.get("FAIL", ""), log


def test_prefix_mapped_dispatcher_keeps_its_addresses(env, prefixed):
    pairs = [(p.key, p.value) for p in prefixed["plan"].props]
    assert ("spring.mvc.servlet.path", "/app") in pairs
    assert ("server.servlet.register-default-servlet", "true") in pairs
    # the embedded Tomcat's document root is src/main/webapp under the working directory, as in a project run
    webroot = env["work"] / "prefixed" / "run"
    css = webroot / "src/main/webapp/css/site.css"
    css.parent.mkdir(parents=True, exist_ok=True)
    css.write_text("body { color: red }\n", encoding="utf-8")
    code, seen, log = _run(env, prefixed, "plain", requests="/app/list.do,/list.do,/css/site.css", secret=None,
                           cwd=webroot)
    assert code == 0, log
    # the carried interceptor runs for the dispatcher's address inside the servlet path
    assert seen["http:/app/list.do"] == "200" and seen["body:/app/list.do"] == "list+tag", log
    assert seen["http:/list.do"] == "404", log
    [item] = [i.what for i in prefixed["plan"].items if i.code == "DISPATCHER_CARRIED"]
    assert "interceptors-scoped: TagInterceptor" in item and "application-wide" not in item
    # the static file answers at its classic address
    assert seen["http:/css/site.css"] == "200" and seen["body:/css/site.css"].startswith("body"), log
    # evidence: without the default servlet the file moves under the servlet path
    code, seen, log = _run(env, prefixed, "plain", "--server.servlet.register-default-servlet=false",
                           requests="/css/site.css", secret=None, cwd=webroot)
    assert code == 0 and seen["http:/css/site.css"] == "404", log


def test_no_datasource_exclusion_is_harmless_without_the_jdbc_starter(env, built):
    code, seen, log = _run(env, built, "plain", "--spring.autoconfigure.exclude=")
    assert code == 0, log
    assert seen["datasources"] == "0"


def test_no_datasource_exclusion_is_needed_with_the_jdbc_starter(env, built):
    code, seen, log = _run(env, built, "jdbc", "--spring.autoconfigure.exclude=")
    assert code == 3, log
    assert "DataSource" in seen.get("FAIL", ""), log
    code, seen, log = _run(env, built, "jdbc")
    assert code == 0, log
    assert seen["datasources"] == "0"
    assert "org.springframework.boot.jdbc.autoconfigure.DataSourceAutoConfiguration" in \
        seen["env:spring.autoconfigure.exclude"]


def test_written_values_read_back_with_java_properties(env, built):
    code, seen, log = _run(env, built, "plain")
    assert code == 0, log
    for p in TRICKY:
        assert seen[f"file:{p.key}"] == f"[{p.value}]", log
        assert seen[f"env:{p.key}"] == f"[{p.value}]", log


def test_filter_mapped_by_dispatcher_name_runs_for_its_addresses_only(env, built):
    """web.xml maps the filter to <servlet-name>action</servlet-name> (*.mvc); Boot has no servlet of that name, so
    the registration carries action's url-pattern: a *.mvc request is marked, a *.json one is not."""
    code, seen, log = _run(env, built, "plain", requests="/x.mvc,/y.json")
    assert code == 0, log
    calls = seen["calls"].split(",")
    assert "mark:/x.mvc" in calls, log
    assert "mark:/y.json" not in calls and "alpha:A" in calls[calls.index("mark:/x.mvc") + 1:], log


def _tag(name: str) -> str:
    return (f"  <filter><filter-name>{name}</filter-name><filter-class>com.example.shop.web.TagFilter</filter-class>"
            f"<init-param><param-name>tag</param-name><param-value>{name}</param-value></init-param></filter>\n")


# 'action' on / and 'shop' on *.do; filter a by servlet name to action (-> Spring Boot's dispatcherServlet),
# m by servlet name to shop (-> *.do, ordered after the url-pattern filters), u by url-pattern /*, t with two
# mappings of different dispatcher types (/a/* REQUEST, /b/* FORWARD) in front of the echo servlet.
FILTERS_WEB_XML = ("""<?xml version="1.0" encoding="UTF-8"?>
<web-app xmlns="https://jakarta.ee/xml/ns/jakartaee" version="6.0">
""" + _tag("a") + _tag("m") + _tag("u") + _tag("t") + """
  <filter-mapping><filter-name>a</filter-name><servlet-name>action</servlet-name></filter-mapping>
  <filter-mapping><filter-name>m</filter-name><servlet-name>shop</servlet-name></filter-mapping>
  <filter-mapping><filter-name>u</filter-name><url-pattern>/*</url-pattern></filter-mapping>
  <filter-mapping><filter-name>t</filter-name><url-pattern>/a/*</url-pattern></filter-mapping>
  <filter-mapping><filter-name>t</filter-name><url-pattern>/b/*</url-pattern><dispatcher>FORWARD</dispatcher>
  </filter-mapping>
  <servlet><servlet-name>action</servlet-name>
    <servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class></servlet>
  <servlet-mapping><servlet-name>action</servlet-name><url-pattern>/</url-pattern></servlet-mapping>
  <servlet><servlet-name>shop</servlet-name>
    <servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class></servlet>
  <servlet-mapping><servlet-name>shop</servlet-name><url-pattern>*.do</url-pattern></servlet-mapping>
  <servlet><servlet-name>echo</servlet-name><servlet-class>com.example.shop.web.EchoServlet</servlet-class></servlet>
  <servlet-mapping><servlet-name>echo</servlet-name><url-pattern>/a/*</url-pattern>
    <url-pattern>/b/*</url-pattern></servlet-mapping>
</web-app>
""")


@pytest.fixture(scope="module")
def filtered(env):
    return _generate(env, "filters", FILTERS_WEB_XML, [], [])


def _chain(seen: dict, uri: str) -> list[str]:
    return [c.split(":", 1)[0] for c in seen["calls"].split(",") if c.endswith(":" + uri)]


def test_filters_by_servlet_name_types_and_order_on_boot(env, filtered):
    whats = [i.what for i in filtered["plan"].items]
    # m: its copied *.do also matches the echo servlet's /a/* and /b/* addresses
    assert "filter-scope-wider: a, m" in whats and "filter-dispatcher-types: t" in whats
    code, seen, log = _run(env, filtered, "plain", requests="/hello,/hello.do,/a/x,/b/x", secret=None)
    assert code == 0, log
    # rule 2: a filter on the dispatcher of / runs on its addresses (classic: u, a)
    assert _chain(seen, "/hello") == ["u", "a"], log
    # rule 4: the remapped m runs after the url-pattern filter u, as the classic container ran them (u, m);
    # a also runs here now: the merged dispatchers share Spring Boot's one servlet (item filter-scope-wider)
    assert _chain(seen, "/hello.do") == ["u", "m", "a"], log
    # rule 3: the REQUEST mapping /a/* is kept (classic: u, t); /b/x now runs t as well (union of the types)
    assert _chain(seen, "/a/x") == ["u", "t"], log
    assert _chain(seen, "/b/x") == ["u", "t"], log


# web.xml order a, c, d, b: a by /e/* AND by servlet name to the *.do dispatcher, c by name to echo (/e/*),
# d by name to the dispatcher only, b by /*. The classic container ran: /hello.do b, a, d; /e/x a, b, c;
# /e/hello.do a, b, c (the servlet on /e/* serves it).
ORDER4_WEB_XML = ("""<?xml version="1.0" encoding="UTF-8"?>
<web-app xmlns="https://jakarta.ee/xml/ns/jakartaee" version="6.0">
""" + _tag("a") + _tag("c") + _tag("d") + _tag("b") + """
  <filter-mapping><filter-name>a</filter-name><url-pattern>/e/*</url-pattern></filter-mapping>
  <filter-mapping><filter-name>a</filter-name><servlet-name>action</servlet-name></filter-mapping>
  <filter-mapping><filter-name>c</filter-name><servlet-name>echo</servlet-name></filter-mapping>
  <filter-mapping><filter-name>d</filter-name><servlet-name>action</servlet-name></filter-mapping>
  <filter-mapping><filter-name>b</filter-name><url-pattern>/*</url-pattern></filter-mapping>
  <servlet><servlet-name>action</servlet-name>
    <servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class></servlet>
  <servlet-mapping><servlet-name>action</servlet-name><url-pattern>*.do</url-pattern></servlet-mapping>
  <servlet><servlet-name>echo</servlet-name><servlet-class>com.example.shop.web.EchoServlet</servlet-class></servlet>
  <servlet-mapping><servlet-name>echo</servlet-name><url-pattern>/e/*</url-pattern></servlet-mapping>
</web-app>
""")


@pytest.fixture(scope="module")
def order4(env):
    return _generate(env, "order4", ORDER4_WEB_XML, [], [])


def test_filter_with_both_mapping_kinds_on_boot(env, order4):
    whats = [i.what for i in order4["plan"].items]
    assert "filter-order-differs: a, b" in whats and "filter-scope-wider: a, d" in whats
    code, seen, log = _run(env, order4, "plain", requests="/hello.do,/e/x,/e/hello.do", secret=None)
    assert code == 0, log
    # a keeps its place: for the dispatcher's address it now runs before b (classic: b, a, d), as the item says
    assert _chain(seen, "/hello.do") == ["a", "b", "d"], log
    # the echo servlet's own address is unchanged
    assert _chain(seen, "/e/x") == ["a", "b", "c"], log
    # the copied *.do also matches /e/hello.do: d runs there now (classic: a, b, c), as filter-scope-wider says
    assert _chain(seen, "/e/hello.do") == ["a", "b", "d", "c"], log


# the dispatcher on /*, filter f by servlet name to it, the echo servlet on /e/* and /status. The classic
# container ran f on the dispatcher's requests only (/hello.do), not on /e/x or /status.
SLASHSTAR_WEB_XML = ("""<?xml version="1.0" encoding="UTF-8"?>
<web-app xmlns="https://jakarta.ee/xml/ns/jakartaee" version="6.0">
""" + _tag("f") + """
  <filter-mapping><filter-name>f</filter-name><servlet-name>action</servlet-name></filter-mapping>
  <servlet><servlet-name>action</servlet-name>
    <servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class></servlet>
  <servlet-mapping><servlet-name>action</servlet-name><url-pattern>/*</url-pattern></servlet-mapping>
  <servlet><servlet-name>echo</servlet-name><servlet-class>com.example.shop.web.EchoServlet</servlet-class></servlet>
  <servlet-mapping><servlet-name>echo</servlet-name><url-pattern>/e/*</url-pattern>
    <url-pattern>/status</url-pattern></servlet-mapping>
</web-app>
""")


@pytest.fixture(scope="module")
def slashstar(env):
    return _generate(env, "slashstar", SLASHSTAR_WEB_XML, [], [])


def test_filter_on_a_slash_star_dispatcher_stays_on_the_dispatcher(env, slashstar):
    [f] = slashstar["plan"].registrations.filters
    assert f["servlet_names"] == ['"dispatcherServlet"'] and f["patterns"] == []
    code, seen, log = _run(env, slashstar, "plain", requests="/hello.do,/e/x,/status", secret=None)
    assert code == 0, log
    assert _chain(seen, "/hello.do") == ["f"], log
    assert _chain(seen, "/e/x") == [] and _chain(seen, "/status") == [], log


# a project filter whose simple name is the framework's lazy-transaction filter, mapped to /show
OWN_LAZY_WEB_XML = """<?xml version="1.0" encoding="UTF-8"?>
<web-app xmlns="https://jakarta.ee/xml/ns/jakartaee" version="6.0">
  <filter><filter-name>lazy</filter-name>
    <filter-class>com.example.shop.web.ExampleLazyTransactionReleaseFilter</filter-class></filter>
  <filter-mapping><filter-name>lazy</filter-name><url-pattern>/show</url-pattern></filter-mapping>
</web-app>
"""


@pytest.fixture(scope="module")
def ownlazy(env):
    return _generate(env, "ownlazy", OWN_LAZY_WEB_XML, [], [],
                     own_classes=frozenset({"com.example.shop.web.ExampleLazyTransactionReleaseFilter"}))


def test_a_project_filter_named_like_the_frameworks_still_runs(env, ownlazy):
    assert not any(p.key.startswith("example.web.filter.lazy-tx") for p in ownlazy["plan"].props)
    code, seen, log = _run(env, ownlazy, "plain", requests="/show", secret=None)
    assert code == 0, log
    # the classic container ran the project's own filter on /show
    assert "own-filter:/show" in seen["calls"].split(","), log
