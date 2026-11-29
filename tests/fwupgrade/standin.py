"""Build a small project against the framework stand-in's Boot line (example-fw 2.0.0) and start its Spring context.

Import: ``from tests.fwupgrade.standin import ensure_installed, build_and_start, write_war_project``.

Typical use in an integration test::

    tools = ensure_installed()                 # pytest.skip(reason) when Maven, JDK 21 or an artifact is missing
    write_war_project(tmp_path / "p", context_xml=XML, jdbc=True)
    res = build_and_start(tmp_path / "p", {"example.cache.type": "jcs"}, tools=tools)
    assert res.ok, res.error
    assert res.cls("cacheManager").endswith(".ExampleJCSCacheManager")
    assert res.ref("shopDao", "queryManager") == "queryManager"

What happens:

1. ``build(project_dir)`` runs ``mvn -o -q -B -Dmaven.test.skip=true package dependency:build-classpath`` with
   ``JAVA_HOME`` = a JDK 21 (offline: nothing is downloaded). A failure that is a missing artifact in offline mode
   is a ``pytest.skip``; any other failure raises ``StandinError`` with the end of the Maven output. For a reactor
   pass ``module="<dir of the war module>"`` (relative to ``project_dir``).
2. ``start(built, properties)`` compiles a small probe class (``StandinProbe``, source in this file) into
   ``<module>/target/sbmig-standin-probe/`` and runs it in a child JVM:
   ``SpringApplication(<app class>).run("--k=v", ...)`` with ``server.port=0`` / ``server.address=127.0.0.1``
   (a random local port, closed again when the context closes). ``properties`` become command-line arguments, so
   they win over ``application.properties``. The application class is the one class under ``target/classes``
   annotated ``@SpringBootApplication`` (or ``app_class=``). Bounded by ``timeout`` (default 180 s; the child's
   whole process group is killed).
3. The probe writes JSON, returned as a ``StartResult``:
   - ``beans``: ``{name: {"class": fqcn, "aliases": [...], "refs": {getter: bean name}, "values": {getter: text}}}``
     for every bean definition and singleton. ``refs`` / ``values`` are filled only for beans whose class is in a
     package starting with ``com.example.`` (the stand-in and the test projects): every public no-argument getter
     is called; a result that IS another bean (identity) gives its canonical bean name (so a ref through an alias
     shows the target's name), a scalar gives its text, ``None`` is left out.
   - ``mappings``: ``{handler-mapping bean: {url pattern: handler bean name or class}}`` for every bean with a
     public ``getHandlerMap()`` (SimpleUrlHandlerMapping and friends).
   - ``env``: ``{key: value or None}`` for ``DEFAULT_ENV_KEYS``, the keys of ``properties`` and ``env_keys``.
   - ``http``: ``{path: {"status": int, "body": first 200 chars}}`` for each path of ``requests=`` (GET against
     the random port before the context closes; ``status`` -1 = no answer).
   - ``ok`` / ``error`` (exception chain of a failed start) and ``log`` (end of the child's output).

``build_and_start(project_dir, properties, **kw)`` = ``start(build(project_dir, ...), properties, ...)``; build
once and call ``start`` several times when only the properties differ.

``write_war_project(dir, ...)`` writes a minimal war project: parent ``spring-boot-starter-parent`` 4.1.0,
``example-fw-core`` 2.0.0, the webmvc starter, Tomcat ``provided``, optionally the JDBC starter + H2, an application
class ``com.example.shop.boot.ShopApplication`` (``@ImportResource("classpath:applicationContext.xml")`` when
``context_xml`` is given, ``extends SpringBootServletInitializer``), extra resource files and
``application.properties``.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

BOOT_VERSION = "4.1.0"
STANDIN_GROUP = "com.example.fw"
STANDIN_VERSION = "2.0.0"
STANDIN_ARTIFACTS = ("example-fw-core", "example-fw-web", "example-fw-parent")
DEFAULT_JDK21 = "/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-21.0.1/Contents/Home"
LOCAL_REPO = Path.home() / ".m2" / "repository"
APP_MARKER = b"Lorg/springframework/boot/autoconfigure/SpringBootApplication;"
CLASSPATH_FILE = "target/sbmig-standin.classpath"
# Maven's words for "needed offline, not in the local repository".
OFFLINE_WORDS = ("has not been downloaded from it before", "in offline mode", "Cannot access")

# The keys of FW-UPGRADE section 2.1 that a result always reports (None when not set).
DEFAULT_ENV_KEYS = (
    "example.cache.type", "example.service.loader", "example.service.root-path", "example.service.extra-files",
    "example.service.preloading", "example.query.root-path", "example.query.extra-files",
    "example.web.mvc.enabled", "example.web.mvc.url-pattern", "example.web.json.enabled",
    "example.web.json.url-pattern", "example.web.filter.lazy-tx.enabled", "spring.mvc.view.prefix",
    "spring.mvc.view.suffix",
)

# Artifacts (group path, artifact, version) the helper needs in the local repository besides the stand-in.
REQUIRED = (
    ("org/springframework/boot", "spring-boot-starter-parent", BOOT_VERSION, "pom"),
    ("org/springframework/boot", "spring-boot-dependencies", BOOT_VERSION, "pom"),
    ("org/springframework/boot", "spring-boot-starter-webmvc", BOOT_VERSION, "jar"),
    ("org/springframework/boot", "spring-boot-starter-tomcat", BOOT_VERSION, "jar"),
    ("org/springframework/boot", "spring-boot-starter-jdbc", BOOT_VERSION, "jar"),
    ("org/springframework/boot", "spring-boot-maven-plugin", BOOT_VERSION, "jar"),
    ("org/springframework/boot", "spring-boot-autoconfigure", BOOT_VERSION, "jar"),
)


class StandinError(RuntimeError):
    """A build or a start that failed for a reason other than a missing tool or artifact."""


@dataclass
class Toolchain:
    """Maven, a JDK 21 and the local repository the helper uses."""
    mvn: str
    java_home: str
    local_repo: Path = LOCAL_REPO

    @property
    def java(self) -> str:
        return str(Path(self.java_home) / "bin" / "java")

    @property
    def javac(self) -> str:
        return str(Path(self.java_home) / "bin" / "javac")


@dataclass
class Built:
    """A project built by ``build``: where its classes are and its full Maven classpath."""
    project_dir: Path
    module_dir: Path
    classes_dir: Path
    classpath: list[str]
    tools: Toolchain


@dataclass
class StartResult:
    """What the probe saw in the started context. See the module docstring for the fields."""
    ok: bool
    beans: dict[str, dict[str, Any]] = field(default_factory=dict)
    mappings: dict[str, dict[str, str]] = field(default_factory=dict)
    env: dict[str, str | None] = field(default_factory=dict)
    http: dict[str, dict[str, Any]] = field(default_factory=dict)
    error: str = ""
    log: str = ""
    app_class: str = ""

    def cls(self, bean: str) -> str:
        """The class of ``bean`` ("" when there is no such bean)."""
        return str(self.beans.get(bean, {}).get("class", ""))

    def ref(self, bean: str, getter: str) -> str:
        """The bean name that ``bean``'s getter returns ("" when none)."""
        return str(self.beans.get(bean, {}).get("refs", {}).get(getter, ""))

    def value(self, bean: str, getter: str) -> str:
        """The text of ``bean``'s scalar getter ("" when none)."""
        return str(self.beans.get(bean, {}).get("values", {}).get(getter, ""))

    def names_of(self, simple_class: str) -> list[str]:
        """The bean names whose class has this simple name."""
        return sorted(n for n, b in self.beans.items() if str(b.get("class", "")).rsplit(".", 1)[-1] == simple_class)


# ---------------------------------------------------------------------------------------------------- tools
def _jdk21() -> str | None:
    for home in (os.environ.get("JAVA21_HOME", ""), os.environ.get("SBMIG_TEST_JAVA21_HOME", ""), DEFAULT_JDK21):
        home = home.strip()
        if not home or not (Path(home) / "bin" / "java").is_file() or not (Path(home) / "bin" / "javac").is_file():
            continue
        try:
            cp = subprocess.run([str(Path(home) / "bin" / "java"), "-version"], capture_output=True, text=True,
                                timeout=60, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if re.search(r'version "21[."]', cp.stderr + cp.stdout):
            return home
    return None


def missing(local_repo: Path = LOCAL_REPO) -> str:
    """Return why the helper cannot run here ("" when everything is present). Checks Maven, a JDK 21, the
    stand-in's 2.0.0 artifacts and the Spring Boot 4.1.0 artifacts the test projects use."""
    if shutil.which("mvn") is None:
        return "Maven (mvn) is not on PATH"
    if _jdk21() is None:
        return "no JDK 21 (set JAVA21_HOME)"
    for art in STANDIN_ARTIFACTS:
        d = local_repo / STANDIN_GROUP.replace(".", "/") / art / STANDIN_VERSION
        if not (d / f"{art}-{STANDIN_VERSION}.pom").is_file():
            return f"{STANDIN_GROUP}:{art}:{STANDIN_VERSION} is not in {local_repo} (run fixtures/libs/install.sh)"
    for group, art, version, ext in REQUIRED:
        if not (local_repo / group / art / version / f"{art}-{version}.{ext}").is_file():
            return f"{group.replace('/', '.')}:{art}:{version} is not in {local_repo} (needed offline)"
    return ""


def ensure_installed() -> Toolchain:
    """Return the toolchain, or ``pytest.skip`` with the reason of ``missing()``. Installs nothing."""
    reason = missing()
    if reason:
        pytest.skip(reason)
    return Toolchain(mvn=str(shutil.which("mvn")), java_home=str(_jdk21()))


def _run(cmd: list[str], *, cwd: Path, env: dict[str, str], timeout: int) -> tuple[int, str]:
    """Run a command in its own process group; kill the whole group on timeout (exit 124)."""
    proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        out, _ = proc.communicate()
        return 124, out.decode("utf-8", "replace") + f"\n[standin: killed after {timeout} s]"


def _env(tools: Toolchain) -> dict[str, str]:
    env = dict(os.environ)
    env["JAVA_HOME"] = tools.java_home
    env["PATH"] = f"{Path(tools.java_home) / 'bin'}{os.pathsep}{env.get('PATH', '')}"
    return env


# ---------------------------------------------------------------------------------------------------- build
def build(project_dir: Path, *, module: str | None = None, tools: Toolchain | None = None,
          timeout: int = 600) -> Built:
    """Build ``project_dir`` offline (``package`` + the classpath of the war module) and return a ``Built``."""
    tools = tools or ensure_installed()
    project_dir = Path(project_dir).resolve()
    module_dir = (project_dir / module).resolve() if module else project_dir
    cp_file = module_dir / CLASSPATH_FILE
    if cp_file.exists():
        cp_file.unlink()
    cmd = [tools.mvn, "-o", "-q", "-B", "-Dmaven.test.skip=true", "package", "dependency:build-classpath",
           f"-Dmdep.outputFile={CLASSPATH_FILE}"]
    if tools.local_repo != LOCAL_REPO:
        cmd.append(f"-Dmaven.repo.local={tools.local_repo}")
    code, out = _run(cmd, cwd=project_dir, env=_env(tools), timeout=timeout)
    if code != 0:
        if any(w in out for w in OFFLINE_WORDS):
            pytest.skip(f"the local repository lacks what the build needs offline: {out[-1500:]}")
        raise StandinError(f"mvn exit {code}:\n{out[-6000:]}")
    if not cp_file.is_file():
        raise StandinError(f"no classpath file at {cp_file} (module {module!r}?):\n{out[-3000:]}")
    classpath = [p for p in cp_file.read_text(encoding="utf-8").strip().split(os.pathsep) if p]
    classes = module_dir / "target" / "classes"
    if not classes.is_dir():
        raise StandinError(f"no {classes} after the build")
    return Built(project_dir, module_dir, classes, classpath, tools)


def find_app_class(classes_dir: Path) -> str:
    """Return the one class under ``classes_dir`` annotated ``@SpringBootApplication``; ``StandinError`` when there
    is none or more than one."""
    found = []
    for f in sorted(Path(classes_dir).rglob("*.class")):
        if APP_MARKER in f.read_bytes():
            found.append(".".join(f.relative_to(classes_dir).with_suffix("").parts))
    if len(found) != 1:
        raise StandinError(f"expected one @SpringBootApplication class under {classes_dir}, found {found}")
    return found[0]


# ---------------------------------------------------------------------------------------------------- start
def _probe_dir(built: Built) -> Path:
    out = built.module_dir / "target" / "sbmig-standin-probe"
    marker = out / "StandinProbe.class"
    if marker.is_file():
        return out
    out.mkdir(parents=True, exist_ok=True)
    src = out / "StandinProbe.java"
    src.write_text(PROBE_SOURCE, encoding="utf-8")
    cp = os.pathsep.join(built.classpath)
    code, text = _run([built.tools.javac, "--release", "21", "-nowarn", "-cp", cp, "-d", str(out), str(src)],
                      cwd=out, env=_env(built.tools), timeout=180)
    if code != 0:
        raise StandinError(f"javac of the probe failed:\n{text[-4000:]}")
    return out


def start(built: Built, properties: dict[str, Any] | None = None, *, env_keys: Iterable[str] = (),
          requests: Iterable[str] = (), app_class: str | None = None, timeout: int = 180) -> StartResult:
    """Start the built project's context in a child JVM with ``properties`` and return what the probe saw.
    A context that fails to start is ``ok=False`` with ``error``; it does not raise."""
    properties = {str(k): "" if v is None else str(v) for k, v in (properties or {}).items()}
    app = app_class or find_app_class(built.classes_dir)
    probe = _probe_dir(built)
    out_json = probe / "result.json"
    if out_json.exists():
        out_json.unlink()
    keys = list(dict.fromkeys([*DEFAULT_ENV_KEYS, *properties, *env_keys]))
    args = {"server.port": "0", "server.address": "127.0.0.1", "spring.main.banner-mode": "off", **properties}
    cp = os.pathsep.join([str(probe), str(built.classes_dir), *built.classpath])
    cmd = [built.tools.java, "-Djava.awt.headless=true", f"-Dstandin.envKeys={','.join(keys)}",
           f"-Dstandin.requests={','.join(requests)}", "-cp", cp, "StandinProbe", str(out_json), app,
           *[f"--{k}={v}" for k, v in args.items()]]
    code, log = _run(cmd, cwd=built.module_dir, env=_env(built.tools), timeout=timeout)
    if not out_json.is_file():
        return StartResult(ok=False, error=f"probe wrote no result (exit {code})", log=log[-8000:], app_class=app)
    data = json.loads(out_json.read_text(encoding="utf-8"))
    return StartResult(ok=bool(data.get("ok")), beans=data.get("beans") or {}, mappings=data.get("mappings") or {},
                       env=data.get("env") or {}, http=data.get("http") or {}, error=data.get("error") or "",
                       log=log[-8000:], app_class=app)


def build_and_start(project_dir: Path, properties: dict[str, Any] | None = None, *,
                    module: str | None = None, tools: Toolchain | None = None, **start_kw: Any) -> StartResult:
    """Build ``project_dir`` offline and start its context with ``properties`` (see ``build`` and ``start``)."""
    return start(build(project_dir, module=module, tools=tools), properties, **start_kw)


# ---------------------------------------------------------------------------------------------------- project
POM = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         xsi:schemaLocation="http://maven.apache.org/POM/4.0.0 https://maven.apache.org/xsd/maven-4.0.0.xsd">
    <modelVersion>4.0.0</modelVersion>
    <parent>
        <groupId>org.springframework.boot</groupId>
        <artifactId>spring-boot-starter-parent</artifactId>
        <version>{boot}</version>
        <relativePath/>
    </parent>
    <groupId>com.example.shop</groupId>
    <artifactId>{artifact}</artifactId>
    <version>1.0.0</version>
    <packaging>war</packaging>
    <properties>
        <java.version>21</java.version>
    </properties>
    <dependencies>
        <dependency>
            <groupId>{group}</groupId>
            <artifactId>example-fw-core</artifactId>
            <version>{standin}</version>
        </dependency>
        <dependency>
            <groupId>org.springframework.boot</groupId>
            <artifactId>spring-boot-starter-webmvc</artifactId>
        </dependency>
        <dependency>
            <groupId>org.springframework.boot</groupId>
            <artifactId>spring-boot-starter-tomcat</artifactId>
            <scope>provided</scope>
        </dependency>
{jdbc}{extra}    </dependencies>
    <build>
        <plugins>
            <plugin>
                <groupId>org.springframework.boot</groupId>
                <artifactId>spring-boot-maven-plugin</artifactId>
            </plugin>
        </plugins>
    </build>
</project>
"""

JDBC_DEPENDENCIES = """        <dependency>
            <groupId>org.springframework.boot</groupId>
            <artifactId>spring-boot-starter-jdbc</artifactId>
        </dependency>
        <dependency>
            <groupId>com.h2database</groupId>
            <artifactId>h2</artifactId>
            <scope>runtime</scope>
        </dependency>
"""

APPLICATION = """package com.example.shop.boot;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.boot.web.servlet.support.SpringBootServletInitializer;
{import_line}
@SpringBootApplication
{import_resource}public class ShopApplication extends SpringBootServletInitializer {{

    @Override
    protected SpringApplicationBuilder configure(SpringApplicationBuilder builder) {{
        return builder.sources(ShopApplication.class);
    }}

    public static void main(String[] args) {{
        SpringApplication.run(ShopApplication.class, args);
    }}
}}
"""


def write_war_project(project_dir: Path, *, artifact_id: str = "standin-shop", context_xml: str | None = None,
                      jdbc: bool = False, app_properties: dict[str, str] | None = None,
                      resources: dict[str, str] | None = None, extra_dependencies: str = "") -> Path:
    """Write a minimal war project on the stand-in into ``project_dir`` and return it.
    ``context_xml`` becomes ``src/main/resources/applicationContext.xml`` (imported by the application class);
    ``jdbc`` adds the JDBC starter and H2; ``resources`` maps paths under ``src/main/resources`` to text;
    ``extra_dependencies`` is pasted inside ``<dependencies>``."""
    root = Path(project_dir)
    (root / "src/main/java/com/example/shop/boot").mkdir(parents=True, exist_ok=True)
    (root / "src/main/resources").mkdir(parents=True, exist_ok=True)
    (root / "pom.xml").write_text(POM.format(boot=BOOT_VERSION, artifact=artifact_id, group=STANDIN_GROUP,
                                             standin=STANDIN_VERSION, jdbc=JDBC_DEPENDENCIES if jdbc else "",
                                             extra=extra_dependencies), encoding="utf-8")
    has_xml = context_xml is not None
    (root / "src/main/java/com/example/shop/boot/ShopApplication.java").write_text(APPLICATION.format(
        import_line="import org.springframework.context.annotation.ImportResource;\n" if has_xml else "",
        import_resource='@ImportResource("classpath:applicationContext.xml")\n' if has_xml else ""),
        encoding="utf-8")
    if has_xml:
        (root / "src/main/resources/applicationContext.xml").write_text(context_xml, encoding="utf-8")
    for rel, text in (resources or {}).items():
        target = root / "src/main/resources" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    lines = [f"{k}={v}" for k, v in (app_properties or {}).items()]
    (root / "src/main/resources/application.properties").write_text("".join(f"{x}\n" for x in lines),
                                                                     encoding="utf-8")
    return root


# ---------------------------------------------------------------------------------------------------- probe
PROBE_SOURCE = r"""
import java.io.InputStream;
import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.net.HttpURLConnection;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.IdentityHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;

import org.springframework.beans.factory.config.ConfigurableListableBeanFactory;
import org.springframework.boot.SpringApplication;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.core.env.Environment;

/** Starts a Spring Boot application, writes what its context holds as JSON, closes it. */
public class StandinProbe {

    public static void main(String[] args) throws Exception {
        Path out = Path.of(args[0]);
        String[] appArgs = new String[args.length - 2];
        System.arraycopy(args, 2, appArgs, 0, appArgs.length);
        StringBuilder json = new StringBuilder();
        int code = 0;
        ConfigurableApplicationContext ctx = null;
        try {
            Class<?> app = Class.forName(args[1]);
            ctx = new SpringApplication(app).run(appArgs);
            describe(ctx, json);
        } catch (Throwable t) {
            code = 1;
            json.setLength(0);
            StringBuilder err = new StringBuilder();
            for (Throwable c = t; c != null; c = c.getCause()) {
                err.append(c.getClass().getName()).append(": ").append(c.getMessage()).append("\n");
            }
            json.append("{\"ok\":false,\"error\":").append(q(err.toString())).append("}");
        } finally {
            if (ctx != null) {
                try {
                    ctx.close();
                } catch (Throwable ignored) {
                    // the result is written either way
                }
            }
        }
        Files.writeString(out, json.toString(), StandardCharsets.UTF_8);
        System.exit(code);
    }

    static void describe(ConfigurableApplicationContext ctx, StringBuilder json) {
        ConfigurableListableBeanFactory bf = ctx.getBeanFactory();
        Set<String> names = new TreeSet<>();
        for (String n : bf.getBeanDefinitionNames()) {
            names.add(n);
        }
        for (String n : bf.getSingletonNames()) {
            names.add(n);
        }
        Map<String, Object> instances = new TreeMap<>();
        IdentityHashMap<Object, String> byInstance = new IdentityHashMap<>();
        for (String n : names) {
            try {
                if (bf.containsBeanDefinition(n) && bf.getBeanDefinition(n).isAbstract()) {
                    continue;
                }
                Object b = ctx.getBean(n);
                instances.put(n, b);
                byInstance.putIfAbsent(b, n);
            } catch (Throwable ignored) {
                // a bean that cannot be fetched is left out
            }
        }
        json.append("{\"ok\":true,\"beans\":{");
        boolean first = true;
        for (Map.Entry<String, Object> e : instances.entrySet()) {
            Object b = e.getValue();
            if (!first) json.append(',');
            first = false;
            json.append(q(e.getKey())).append(":{\"class\":").append(q(b.getClass().getName()));
            json.append(",\"aliases\":[");
            String[] aliases = bf.getAliases(e.getKey());
            for (int i = 0; i < aliases.length; i++) {
                if (i > 0) json.append(',');
                json.append(q(aliases[i]));
            }
            json.append(']');
            if (b.getClass().getName().startsWith("com.example.")) {
                Map<String, String> refs = new TreeMap<>();
                Map<String, String> values = new TreeMap<>();
                for (Method m : b.getClass().getMethods()) {
                    String mn = m.getName();
                    if (m.getParameterCount() != 0 || Modifier.isStatic(m.getModifiers()) || mn.equals("getClass")
                            || !(mn.startsWith("get") && mn.length() > 3 || mn.startsWith("is") && mn.length() > 2)) {
                        continue;
                    }
                    String prop = mn.startsWith("get") ? mn.substring(3) : mn.substring(2);
                    prop = Character.toLowerCase(prop.charAt(0)) + prop.substring(1);
                    Object v;
                    try {
                        v = m.invoke(b);
                    } catch (Throwable t) {
                        continue;
                    }
                    if (v == null) continue;
                    if (v instanceof CharSequence || v instanceof Number || v instanceof Boolean || v instanceof Enum) {
                        values.put(prop, String.valueOf(v));
                    } else if (byInstance.containsKey(v)) {
                        refs.put(prop, byInstance.get(v));
                    }
                }
                json.append(",\"refs\":").append(obj(refs)).append(",\"values\":").append(obj(values));
            }
            json.append('}');
        }
        json.append("},\"mappings\":{");
        first = true;
        for (Map.Entry<String, Object> e : instances.entrySet()) {
            Map<?, ?> hm;
            try {
                Method m = e.getValue().getClass().getMethod("getHandlerMap");
                Object r = m.invoke(e.getValue());
                if (!(r instanceof Map)) continue;
                hm = (Map<?, ?>) r;
            } catch (Throwable t) {
                continue;
            }
            Map<String, String> urls = new TreeMap<>();
            for (Map.Entry<?, ?> u : hm.entrySet()) {
                Object h = u.getValue();
                String name = h instanceof String ? (String) h
                        : byInstance.containsKey(h) ? byInstance.get(h) : h.getClass().getName();
                urls.put(String.valueOf(u.getKey()), name);
            }
            if (!first) json.append(',');
            first = false;
            json.append(q(e.getKey())).append(':').append(obj(urls));
        }
        json.append("},\"env\":{");
        Environment env = ctx.getEnvironment();
        first = true;
        for (String k : new LinkedHashSet<>(List.of(System.getProperty("standin.envKeys", "").split(",")))) {
            if (k.isEmpty()) continue;
            if (!first) json.append(',');
            first = false;
            String v = env.getProperty(k);
            json.append(q(k)).append(':').append(v == null ? "null" : q(v));
        }
        json.append("},\"http\":{");
        String port = env.getProperty("local.server.port");
        first = true;
        for (String path : System.getProperty("standin.requests", "").split(",")) {
            if (path.isEmpty()) continue;
            if (!first) json.append(',');
            first = false;
            int status = -1;
            String body = "";
            if (port != null) {
                try {
                    HttpURLConnection c = (HttpURLConnection) URI.create("http://127.0.0.1:" + port + path)
                            .toURL().openConnection();
                    c.setConnectTimeout(5000);
                    c.setReadTimeout(10000);
                    status = c.getResponseCode();
                    InputStream in = status < 400 ? c.getInputStream() : c.getErrorStream();
                    if (in != null) {
                        byte[] data = in.readNBytes(200);
                        body = new String(data, StandardCharsets.UTF_8);
                        in.close();
                    }
                    c.disconnect();
                } catch (Throwable t) {
                    body = t.getClass().getName();
                }
            }
            json.append(q(path)).append(":{\"status\":").append(status).append(",\"body\":").append(q(body))
                    .append('}');
        }
        json.append("}}");
    }

    static String obj(Map<String, String> m) {
        StringBuilder sb = new StringBuilder("{");
        boolean first = true;
        for (Map.Entry<String, String> e : m.entrySet()) {
            if (!first) sb.append(',');
            first = false;
            sb.append(q(e.getKey())).append(':').append(q(e.getValue()));
        }
        return sb.append('}').toString();
    }

    static String q(String s) {
        StringBuilder sb = new StringBuilder("\"");
        for (char ch : s.toCharArray()) {
            switch (ch) {
                case '"' -> sb.append("\\\"");
                case '\\' -> sb.append("\\\\");
                case '\n' -> sb.append("\\n");
                case '\r' -> sb.append("\\r");
                case '\t' -> sb.append("\\t");
                default -> {
                    if (ch < 0x20) sb.append(String.format("\\u%04x", (int) ch));
                    else sb.append(ch);
                }
            }
        }
        return sb.append('"').toString();
    }
}
"""
