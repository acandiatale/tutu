"""생성할 Spring Boot 프로젝트의 뼈대를 만드는 모듈.
루트 pom, 네 모듈의 pom, 애플리케이션 클래스, Web MVC 설정 클래스, application.yml을 만든다.

Contract: docs/FW-CONVERT.md section 3.1 / 3.7 and docs/INTERFACES.md "v2.1z-cm".

Artifact names were checked against the real ``spring-boot-dependencies`` 4.1.0 pom (and the jars it names) in
``~/.m2``: the web starter is ``spring-boot-starter-webmvc`` (``spring-boot-starter-web`` still exists and is marked
deprecated in favour of it), ``spring-boot-starter-jdbc``, ``org.apache.tomcat.embed:tomcat-embed-jasper``,
``jakarta.servlet.jsp.jstl:jakarta.servlet.jsp.jstl-api`` + ``org.glassfish.web:jakarta.servlet.jsp.jstl``,
``spring-tx`` / ``spring-webmvc`` / ``spring-context`` through the imported ``spring-framework-bom``, ``slf4j-api``,
``jakarta.annotation-api``; ``SpringBootServletInitializer`` lives in ``org.springframework.boot.web.servlet.support``
(``spring-boot`` jar). The servlet encoding keys moved to ``spring.servlet.encoding.*`` in Boot 4 (the
``server.servlet.encoding.*`` names are deprecated with level ``error``). The MyBatis starter is not managed by Boot:
its version must come from ``ConvertOptions.versions``. ``jakarta.servlet.jsp.jstl-api`` 3.0.2 depends on
``jakarta.servlet-api`` at compile scope (``mvn dependency:tree``); the boot pom excludes it there, because the
embedded Tomcat (``tomcat-embed-core``) already carries the servlet API and a second copy in ``WEB-INF/lib`` would
duplicate its classes.

Versions: a dependency gets ``<version>`` only when ``options.versions`` has its ``g:a`` or the driver coordinate
carries one; everything else is managed by the Boot parent. ``check_options`` names what is missing (the Boot version,
the Java version, the MyBatis starter's version, an empty value for a key that is used); when it reports anything,
``generate_skeleton`` writes NO pom at all, so a pom with an empty ``<version>`` never exists.

Every resource handler gets a resolver that refuses ``.jsp`` paths: the handlers map top folders of the static
folder, which may hold JSPs, and a JSP must be rendered, never served as text.

Carried own code (docs/INTERFACES.md "v2.1z-do"): ``imports`` (``ContextCarry.imports``) become one
``@ImportResource({...})`` on the application class and ``spring.main.allow-bean-definition-overriding: true`` in
``application.yml``; ``libraries`` (``OwnCarry.deps``) are appended to the boot pom's dependencies as declared
(version only when known). Both empty = the skeleton of a run without the carry, byte for byte.

Edits of a generated text (docs/INTERFACES.md "v2.1z-dp"): ``import_resource_edit`` and ``overriding_edit`` take the
application class / ``application.yml`` as found in a tree and return the text ``generate_skeleton`` would produce with
another import list. They first prove the text is in the generated shape by regenerating it from what they parsed
(package, class name, the current locations; the datasource keys of the yml) and comparing byte for byte; any other
text (a reordered or hand-edited annotation, an added line, other line ends) is ``None``. Linear in the text."""
from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any
from xml.sax.saxutils import escape

from sbmig.fwconvert.javagen import java_string
from sbmig.fwconvert.model import ConvertOptions, DatasourceInfo, GeneratedFile, Layout
from sbmig.fwconvert.naming import x_name
from sbmig.fwconvert.rules import ConvertRules

MYBATIS_STARTER = "org.mybatis.spring.boot:mybatis-spring-boot-starter"
BOOT_PARENT = "org.springframework.boot:spring-boot-starter-parent"
WEB_STARTER = "org.springframework.boot:spring-boot-starter-webmvc"
JDBC_STARTER = "org.springframework.boot:spring-boot-starter-jdbc"
JASPER = "org.apache.tomcat.embed:tomcat-embed-jasper"
JSTL_API = "jakarta.servlet.jsp.jstl:jakarta.servlet.jsp.jstl-api"
JSTL_IMPL = "org.glassfish.web:jakarta.servlet.jsp.jstl"
SPRING_CONTEXT = "org.springframework:spring-context"
SPRING_WEBMVC = "org.springframework:spring-webmvc"
SPRING_TX = "org.springframework:spring-tx"
SLF4J = "org.slf4j:slf4j-api"
ANNOTATION_API = "jakarta.annotation:jakarta.annotation-api"
BOOT_PLUGIN = "org.springframework.boot:spring-boot-maven-plugin"
# JSTL API가 compile 범위로 끌어오는 서블릿 API. 내장 Tomcat에 이미 있으므로 WAR에 넣지 않는다
SERVLET_API = "jakarta.servlet:jakarta.servlet-api"
PASSWORD_PLACEHOLDER = "${SPRING_DATASOURCE_PASSWORD:}"
MAPPER_LOCATIONS = "classpath:mybatis/mapper/*.xml"
CONFIG_CLASS = "WebMvcConfig"

_COORD = re.compile(r"^[A-Za-z0-9_.\-]+:[A-Za-z0-9_.\-]+(?::[A-Za-z0-9_.\-+]+)?$")
_POM_HEAD = ('<?xml version="1.0" encoding="UTF-8"?>\n'
             '<project xmlns="http://maven.apache.org/POM/4.0.0" '
             'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\n'
             '         xsi:schemaLocation="http://maven.apache.org/POM/4.0.0 '
             'https://maven.apache.org/xsd/maven-4.0.0.xsd">\n'
             '    <modelVersion>4.0.0</modelVersion>\n')


def application_class(layout: Layout) -> str:
    """애플리케이션 클래스의 이름을 반환한다. 프로젝트 이름 뒤에 ``Application``을 붙인다."""
    return f"{x_name(layout.identity.project_name) or 'App'}Application"


def group_id(layout: Layout, options: ConvertOptions) -> str:
    """생성하는 pom의 groupId를 반환한다. 옵션에 없으면 기본 패키지에서 마지막 조각을 뗀 값이다."""
    if options.group_id.strip():
        return options.group_id.strip()
    pkg = layout.pkg
    return pkg.rsplit(".", 1)[0] if "." in pkg else pkg


def driver_coordinate(options: ConvertOptions, datasource: DatasourceInfo) -> tuple[str, str]:
    """생성할 pom에 넣을 JDBC 드라이버의 좌표를 설정에서 찾아 ``(g:a, 버전)``으로 반환한다.
    데이터소스를 찾지 못했거나, 벤더의 좌표가 설정에 없거나, 좌표 형식이 틀리면 빈 문자열 둘이다.
    그때는 pom에 드라이버를 넣지 않는다. 버전만 비어 있으면 설정의 버전을 쓰고, 그것도 없으면 Boot 부모가 정한 버전을 쓴다."""
    if not datasource.configured or not datasource.vendor:
        return "", ""
    coord = str(options.jdbc_drivers.get(datasource.vendor) or "").strip()
    if not _COORD.match(coord):
        return "", ""
    parts = coord.split(":")
    return f"{parts[0]}:{parts[1]}", (parts[2] if len(parts) == 3 else "")


def check_options(options: ConvertOptions, datasource: DatasourceInfo) -> list[str]:
    """pom을 만들 수 없게 하는 옵션 문제를 한 줄씩 반환한다. 문제가 없으면 빈 목록이다.
    Boot 버전, Java 버전, MyBatis 스타터 버전이 비어 있거나, 쓰는 의존성의 버전 값이 빈 경우다.
    드라이버 좌표의 모양이 틀린 것도 여기에 넣는다. 그 경우 pom은 만들되 드라이버는 넣지 않는다."""
    errors: list[str] = []
    if not str(options.boot_version or "").strip():
        errors.append("skeleton: the Spring Boot version (ConvertOptions.boot_version) is empty, no pom written")
    if not str(options.java_version or "").strip():
        errors.append("skeleton: the Java version (ConvertOptions.java_version) is empty, no pom written")
    if not str(options.versions.get(MYBATIS_STARTER) or "").strip():
        errors.append(f"skeleton: no version for {MYBATIS_STARTER} in ConvertOptions.versions "
                      "(Spring Boot does not manage it), no pom written")
    for ga in sorted(_used_keys()):
        if ga != MYBATIS_STARTER and ga in options.versions and not str(options.versions[ga] or "").strip():
            errors.append(f"skeleton: the version of {ga} in ConvertOptions.versions is empty, no pom written")
    if datasource.configured and datasource.vendor:
        coord = str(options.jdbc_drivers.get(datasource.vendor) or "").strip()
        if coord and not _COORD.match(coord):
            errors.append(f"skeleton: the JDBC driver coordinate of {datasource.vendor} is not g:a or g:a:v "
                          f"({coord!r}), no driver dependency written")
    return errors


def _pom_blocking(errors: list[str]) -> bool:
    """옵션 오류 가운데 pom을 만들 수 없는 것이 있으면 True를 반환한다. True면 pom 파일을 생성하지 않는다."""
    return any("no pom written" in e for e in errors)


def _used_keys() -> set[str]:
    """생성한 pom이 쓰는 아티팩트의 ``g:a``를 반환한다. 설정에 이 아티팩트의 버전이 빈 값으로 있는지 확인할 때 쓴다."""
    return {MYBATIS_STARTER, WEB_STARTER, JDBC_STARTER, JASPER, JSTL_API, JSTL_IMPL, SPRING_CONTEXT, SPRING_WEBMVC,
            SPRING_TX, SLF4J, ANNOTATION_API, BOOT_PLUGIN}


# ---- pom ----------------------------------------------------------------------------


def _x(text: str) -> str:
    """pom에 넣을 값을 XML에 맞게 이스케이프한다."""
    return escape(str(text))


def _dep(ga: str, options: ConvertOptions, *, version: str = "", scope: str = "",
         exclude: tuple[str, ...] = ()) -> list[str]:
    """생성할 프로젝트가 쓰는 라이브러리의 ``<dependency>`` 줄을 만든다.
    버전은 인자나 설정에 있을 때만 쓴다. 없으면 Boot 부모가 정한 버전을 쓴다."""
    g, a = ga.split(":", 1)
    v = version or str(options.versions.get(ga) or "").strip()
    lines = ["        <dependency>", f"            <groupId>{_x(g)}</groupId>",
             f"            <artifactId>{_x(a)}</artifactId>"]
    if v:
        lines.append(f"            <version>{_x(v)}</version>")
    if scope:
        lines.append(f"            <scope>{_x(scope)}</scope>")
    if exclude:
        lines.append("            <exclusions>")
        for ex in exclude:
            eg, ea = ex.split(":", 1)
            lines += ["                <exclusion>", f"                    <groupId>{_x(eg)}</groupId>",
                      f"                    <artifactId>{_x(ea)}</artifactId>", "                </exclusion>"]
        lines.append("            </exclusions>")
    lines.append("        </dependency>")
    return lines


def _module_dep(gid: str, artifact: str) -> list[str]:
    """생성한 다른 모듈을 참조하는 ``<dependency>`` 줄을 만든다."""
    return ["        <dependency>", f"            <groupId>{_x(gid)}</groupId>",
            f"            <artifactId>{_x(artifact)}</artifactId>",
            "            <version>${project.version}</version>", "        </dependency>"]


def _module_pom(layout: Layout, options: ConvertOptions, artifact: str, packaging: str, deps: list[str],
                build: list[str] | None = None) -> str:
    """모듈 하나의 pom 본문을 만든다. 부모는 생성한 루트 pom이다."""
    gid = group_id(layout, options)
    lines = [_POM_HEAD.rstrip("\n"),
             "    <parent>", f"        <groupId>{_x(gid)}</groupId>",
             f"        <artifactId>{_x(layout.identity.project_name)}</artifactId>",
             f"        <version>{_x(options.version)}</version>", "    </parent>",
             f"    <artifactId>{_x(artifact)}</artifactId>", f"    <packaging>{packaging}</packaging>"]
    if deps:
        lines += ["    <dependencies>", *deps, "    </dependencies>"]
    if build:
        lines += build
    lines.append("</project>")
    return "\n".join(lines) + "\n"


def _root_pom(layout: Layout, options: ConvertOptions) -> str:
    """루트 pom 본문을 만든다. Boot 부모를 상속하고, 자바 버전과 네 모듈의 목록을 담는다."""
    g, a = BOOT_PARENT.split(":")
    m = layout.identity.modules
    lines = [_POM_HEAD.rstrip("\n"),
             "    <parent>", f"        <groupId>{g}</groupId>", f"        <artifactId>{a}</artifactId>",
             f"        <version>{_x(options.boot_version.strip())}</version>", "        <relativePath/>",
             "    </parent>",
             f"    <groupId>{_x(group_id(layout, options))}</groupId>",
             f"    <artifactId>{_x(layout.identity.project_name)}</artifactId>",
             f"    <version>{_x(options.version)}</version>", "    <packaging>pom</packaging>",
             "    <properties>", f"        <java.version>{_x(options.java_version.strip())}</java.version>",
             "    </properties>",
             "    <modules>",
             *(f"        <module>{_x(name)}</module>" for name in (m.domain, m.store, m.service, m.boot)),
             "    </modules>", "</project>"]
    return "\n".join(lines) + "\n"


def _carried_dep(dep: Any) -> list[str]:
    """원본에서 옮긴 라이브러리의 ``<dependency>`` 줄을 만든다. scope, classifier, exclusion까지 옮긴 정보대로 쓴다."""
    lines = ["        <dependency>", f"            <groupId>{_x(dep.group_id)}</groupId>",
             f"            <artifactId>{_x(dep.artifact_id)}</artifactId>"]
    if dep.version:
        lines.append(f"            <version>{_x(dep.version)}</version>")
    if dep.type:
        lines.append(f"            <type>{_x(dep.type)}</type>")
    if dep.classifier:
        lines.append(f"            <classifier>{_x(dep.classifier)}</classifier>")
    if dep.scope:
        lines.append(f"            <scope>{_x(dep.scope)}</scope>")
    if dep.optional:
        lines.append("            <optional>true</optional>")
    if dep.exclusions:
        lines.append("            <exclusions>")
        for ex in dep.exclusions:
            eg, _, ea = str(ex).partition(":")
            lines += ["                <exclusion>", f"                    <groupId>{_x(eg)}</groupId>",
                      f"                    <artifactId>{_x(ea)}</artifactId>", "                </exclusion>"]
        lines.append("            </exclusions>")
    lines.append("        </dependency>")
    return lines


def _poms(layout: Layout, options: ConvertOptions, datasource: DatasourceInfo,
          libraries: Sequence[Any] = (), database: bool = True) -> list[GeneratedFile]:
    """루트와 네 모듈의 pom 파일을 만든다. 실행할 수 있는 war를 만드는 것은 boot 모듈이다.
    원본에서 옮긴 라이브러리(``libraries``)와 JDBC 드라이버는 boot 모듈에 넣는다.
    ``database``가 False면 JDBC와 MyBatis 스타터를 넣지 않는다."""
    m = layout.identity.modules
    gid = group_id(layout, options)
    files = [GeneratedFile("pom.xml", _root_pom(layout, options))]
    files.append(GeneratedFile(f"{m.domain}/pom.xml", _module_pom(
        layout, options, m.domain, "jar", _dep(ANNOTATION_API, options))))
    files.append(GeneratedFile(f"{m.store}/pom.xml", _module_pom(
        layout, options, m.store, "jar",
        _module_dep(gid, m.domain) + (_dep(MYBATIS_STARTER, options) if database else [])
        + _dep(SPRING_CONTEXT, options))))
    files.append(GeneratedFile(f"{m.service}/pom.xml", _module_pom(
        layout, options, m.service, "jar",
        _module_dep(gid, m.domain) + _dep(SPRING_WEBMVC, options) + _dep(SPRING_TX, options)
        + _dep(SLF4J, options))))
    deps = (_module_dep(gid, m.service) + _module_dep(gid, m.store) + _module_dep(gid, m.domain)
            + _dep(WEB_STARTER, options)
            + ((_dep(JDBC_STARTER, options) + _dep(MYBATIS_STARTER, options)) if database else [])
            + _dep(JASPER, options) + _dep(JSTL_API, options, exclude=(SERVLET_API,)) + _dep(JSTL_IMPL, options))
    driver, driver_version = driver_coordinate(options, datasource)
    if driver:
        deps += _dep(driver, options, version=driver_version, scope="runtime")
    for lib in libraries:
        deps += _carried_dep(lib)
    pg, pa = BOOT_PLUGIN.split(":")
    plugin_version = str(options.versions.get(BOOT_PLUGIN) or "").strip()
    build = ["    <build>", f"        <finalName>{_x(layout.identity.project_name)}</finalName>",
             "        <plugins>", "            <plugin>", f"                <groupId>{pg}</groupId>",
             f"                <artifactId>{pa}</artifactId>"]
    if plugin_version:
        build.append(f"                <version>{_x(plugin_version)}</version>")
    build += ["            </plugin>", "        </plugins>", "    </build>"]
    files.append(GeneratedFile(f"{m.boot}/pom.xml", _module_pom(layout, options, m.boot, "war", deps, build)))
    return files


# ---- 자바 클래스 ------------------------------------------------------------------------


def _application(layout: Layout, imports: Sequence[str] = ()) -> GeneratedFile:
    """생성할 프로젝트의 애플리케이션 클래스 파일을 만든다."""
    name = application_class(layout)
    return GeneratedFile(layout.java_path(layout.pkg, name), _application_text(layout.pkg, name, imports))


def _application_text(pkg: str, name: str, imports: Sequence[str] = ()) -> str:
    """애플리케이션 클래스의 소스를 만든다. ``java -jar``로도, 외부 Tomcat에 배포해도 시작되는 클래스다.
    ``imports``는 옮긴 빈 설정 XML의 위치다. 있으면 ``@ImportResource``로 읽게 한다."""
    head = ["import org.springframework.boot.SpringApplication;",
            "import org.springframework.boot.autoconfigure.SpringBootApplication;",
            "import org.springframework.boot.builder.SpringApplicationBuilder;",
            "import org.springframework.boot.web.servlet.support.SpringBootServletInitializer;"]
    notes = ["@SpringBootApplication"]
    if imports:
        head.append("import org.springframework.context.annotation.ImportResource;")
        notes.append("@ImportResource({" + ", ".join(java_string(str(i)) for i in imports) + "})")
    return "\n".join([
        f"package {pkg};",
        "",
        *head,
        "",
        *notes,
        f"public class {name} extends SpringBootServletInitializer {{",
        "",
        "    @Override",
        "    protected SpringApplicationBuilder configure(SpringApplicationBuilder builder) {",
        f"        return builder.sources({name}.class);",
        "    }",
        "",
        "    public static void main(String[] args) {",
        f"        SpringApplication.run({name}.class, args);",
        "    }",
        "}",
    ]) + "\n"


def _clean_tops(static_top: list[str]) -> list[str]:
    """정적 파일의 최상위 폴더 이름 가운데 주소 매핑에 쓸 수 있는 것만 정렬해서 반환한다."""
    tops: set[str] = set()
    for t in static_top:
        s = str(t or "").strip().strip("/")
        # 폴더 이름 하나만 받는다. 경로를 벗어나는 이름과 와일드카드는 쓰지 않는다
        if s and "/" not in s and "\\" not in s and s not in (".", "..") and "*" not in s and "{" not in s:
            tops.add(s)
    return sorted(tops)


def _web_config(layout: Layout, static_top: list[str]) -> GeneratedFile:
    """Web MVC 설정 클래스를 만든다. JSP 뷰의 위치와 정적 파일 폴더의 주소를 정한다.
    화면 파일은 ``WEB-INF`` 아래에 있어 주소로 바로 열리지 않는다. 정적 파일 폴더만 골라 연다.
    그 폴더에 섞여 있는 JSP는 소스가 내려가지 않게 막는다. 정적 폴더가 없으면 JSP 뷰만 설정한다."""
    pkg = f"{layout.pkg}.config"
    base = f"/WEB-INF/static/{layout.identity.project_name}/"
    tops = _clean_tops(static_top)
    imports = ["import org.springframework.context.annotation.Configuration;"]
    if tops:
        imports += ["import org.springframework.core.io.Resource;",
                    "import org.springframework.web.servlet.config.annotation.ResourceHandlerRegistry;"]
    imports += ["import org.springframework.web.servlet.config.annotation.ViewResolverRegistry;",
                "import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;"]
    if tops:
        imports.append("import org.springframework.web.servlet.resource.PathResourceResolver;")
        imports = ["import java.io.IOException;", "import java.util.Locale;", ""] + imports
    body = [
        f"package {pkg};",
        "",
        *imports,
        "",
        "@Configuration",
        f"public class {CONFIG_CLASS} implements WebMvcConfigurer {{",
        "",
        "    @Override",
        "    public void configureViewResolvers(ViewResolverRegistry registry) {",
        f"        registry.jsp({java_string(base)}, \".jsp\");",
        "    }",
    ]
    if tops:
        body += ["", "    @Override", "    public void addResourceHandlers(ResourceHandlerRegistry registry) {"]
        for top in tops:
            body += [f"        registry.addResourceHandler({java_string('/' + top + '/**')})",
                     f"                .addResourceLocations({java_string(base + top + '/')})",
                     "                .resourceChain(false)",
                     "                .addResolver(new NoJspResourceResolver());"]
        body += ["    }", "",
                 "    // 정적 파일 폴더에 JSP가 섞여 있어도 JSP 소스를 그대로 내려 주지 않는다",
                 "    private static final class NoJspResourceResolver extends PathResourceResolver {",
                 "",
                 "        @Override",
                 "        protected Resource getResource(String resourcePath, Resource location) throws IOException {",
                 "            if (resourcePath.toLowerCase(Locale.ROOT).contains(\".jsp\")) {",
                 "                return null;",
                 "            }",
                 "            return super.getResource(resourcePath, location);",
                 "        }",
                 "    }"]
    body.append("}")
    return GeneratedFile(layout.java_path(pkg, CONFIG_CLASS), "\n".join(body) + "\n")


# ---- application.yml --------------------------------------------------------------------


def _yaml_str(text: str) -> str:
    """값을 YAML의 큰따옴표 문자열로 만든다. JSON 문자열은 YAML에서도 그대로 읽힌다."""
    return json.dumps(str(text), ensure_ascii=False)


def _application_yml(datasource: DatasourceInfo, overriding: bool = False) -> str:
    """application.yml 본문을 만든다. 인코딩, 데이터소스, MyBatis 설정을 담는다.
    데이터소스를 찾지 못했으면 그 부분을 쓰지 않는다. 비밀번호는 원본 값 대신 플레이스홀더를 쓴다.
    ``overriding``은 옮긴 빈 설정 XML이 있을 때 True이고, 같은 이름의 빈을 뒤의 정의로 덮어쓰게 한다."""
    lines = ["spring:", "  servlet:", "    encoding:", "      charset: UTF-8", "      enabled: true",
             "      force: true"]
    if overriding:
        # 옮긴 빈 설정 XML은 뒤의 정의가 앞의 정의를 덮어쓰는 것을 전제로 한다
        lines += ["  main:", "    allow-bean-definition-overriding: true"]
    if datasource.configured and datasource.url:
        lines += ["  datasource:", f"    url: {_yaml_str(datasource.url)}"]
        if datasource.driver_class:
            lines.append(f"    driver-class-name: {_yaml_str(datasource.driver_class)}")
        if datasource.username:
            lines.append(f"    username: {_yaml_str(datasource.username)}")
        lines.append(f"    password: {_yaml_str(PASSWORD_PLACEHOLDER)}")
    lines += ["mybatis:", f"  mapper-locations: {_yaml_str(MAPPER_LOCATIONS)}", "  configuration:",
              "    map-underscore-to-camel-case: true"]
    return "\n".join(lines) + "\n"


# ---- 진입점 -------------------------------------------------------------------------------


def generate_skeleton(layout: Layout, options: ConvertOptions, datasource: DatasourceInfo, rules: ConvertRules,
                      static_top: list[str], *, imports: Sequence[str] = (),
                      libraries: Sequence[Any] = (), database: bool = True) -> list[GeneratedFile]:
    """루트 pom, 네 모듈의 pom, 애플리케이션 클래스, Web MVC 설정, ``application.yml``을 만들어 반환한다.
    ``check_options``가 pom을 막는 문제를 찾으면 pom은 하나도 만들지 않는다.
    ``static_top``은 정적 파일의 최상위 폴더 이름들이다. 폴더마다 리소스 핸들러를 하나씩 만든다.
    ``imports``가 있으면 애플리케이션 클래스가 그 빈 설정 파일을 불러오고 빈 덮어쓰기를 켠다.
    ``libraries``는 원본에서 옮긴 의존성이다. boot 모듈 pom 끝에 선언된 그대로 넣는다.
    ``database``가 False면 JDBC 스타터와 MyBatis 스타터를 넣지 않는다. 연결할 데이터베이스가 없는 프로젝트다.

    ``database=False`` is the forced conversion without any mapper and without a configured datasource
    (docs/INTERFACES.md "v2.1z-dq"): with the JDBC starter on the classpath and no URL, Boot's datasource
    auto-configuration stops the application at start (measured: "Failed to configure a DataSource"), and the MyBatis
    starter brings the JDBC starter with it. ``application.yml`` is unchanged."""
    files: list[GeneratedFile] = []
    if not _pom_blocking(check_options(options, datasource)):
        files += _poms(layout, options, datasource, libraries, database)
    files.append(_application(layout, imports))
    files.append(_web_config(layout, static_top))
    files.append(GeneratedFile(f"{layout.identity.modules.boot}/src/main/resources/application.yml",
                               _application_yml(datasource, bool(imports))))
    return sorted(files, key=lambda f: f.path)


# ---- 생성한 글 고치기 ---------------------------------------------------------------------

_PACKAGE_LINE = re.compile(r"package ([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*);")
_CLASS_LINE = re.compile(r"public class ([A-Za-z_$][\w$]*) extends SpringBootServletInitializer \{")
# 생성한 @ImportResource 줄의 모양. 자바 문자열 리터럴을 쉼표와 공백 하나로 잇는다
_LITERAL = r'"(?:[^"\\\r\n]|\\(?:[\\"nrt]|[0-7]{3}|u[0-9a-fA-F]{4}))*"'
_ANNOTATION_LINE = re.compile(r"@ImportResource\(\{(" + _LITERAL + r"(?:, " + _LITERAL + r")*)\}\)")
_LITERAL_RX = re.compile(_LITERAL)
_ESCAPES = {"\\\\": "\\", '\\"': '"', "\\n": "\n", "\\r": "\r", "\\t": "\t"}


def _unquote(literal: str) -> str:
    """자바 문자열 리터럴의 따옴표와 이스케이프를 풀어 원래 문자열을 반환한다.
    생성한 애플리케이션 클래스에서 지금 읽는 설정 XML의 위치를 다시 읽을 때 쓴다."""
    body = literal[1:-1]
    out: list[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        nxt = body[i + 1]
        if nxt == "u":
            out.append(chr(int(body[i + 2:i + 6], 16)))
            i += 6
        elif nxt in "01234567":
            out.append(chr(int(body[i + 1:i + 4], 8)))
            i += 4
        else:
            out.append(_ESCAPES["\\" + nxt])
            i += 2
    return "".join(out)


def import_resource_edit(source: str, imports: Sequence[str]) -> str | None:
    """생성한 애플리케이션 클래스의 ``@ImportResource`` 목록을 ``imports``로 바꾼 글을 반환한다.
    글이 생성한 모양과 한 글자라도 다르면 None을 반환한다. ``imports``가 비어 있으면 어노테이션을 뺀다.

    The text must be exactly what ``generate_skeleton`` writes for its package, class name and current list (parsed
    from the text and regenerated for the comparison)."""
    try:
        text = str(source)
        if len(text) > 1_000_000:
            return None
        lines = text.split("\n")
        pkg = _PACKAGE_LINE.fullmatch(lines[0]) if lines else None
        cls = next((m for m in (_CLASS_LINE.fullmatch(ln) for ln in lines) if m), None)
        if pkg is None or cls is None:
            return None
        current: list[str] = []
        for ln in lines:
            m = _ANNOTATION_LINE.fullmatch(ln)
            if m:
                current = [_unquote(lit) for lit in _LITERAL_RX.findall(m.group(1))]
                break
        if _application_text(pkg.group(1), cls.group(1), current) != text:
            return None
        return _application_text(pkg.group(1), cls.group(1), [str(i) for i in imports])
    except Exception:  # noqa: BLE001 - 모양을 알 수 없는 글은 고치지 않는다
        return None


_YML_HEAD = ["spring:", "  servlet:", "    encoding:", "      charset: UTF-8", "      enabled: true", "      force: true"]
_YML_KEYS = (("url", "url"), ("driver-class-name", "driver_class"), ("username", "username"))


def overriding_edit(yml: str) -> str | None:
    """생성한 ``application.yml``에 빈 덮어쓰기 허용 설정을 넣은 글을 반환한다. 이미 있으면 같은 글을 반환한다.
    글이 생성한 모양과 한 글자라도 다르면 None을 반환한다.

    The datasource keys are parsed back (JSON strings) and the whole text regenerated with ``_application_yml``
    for the comparison, with and without the overriding key."""
    try:
        text = str(yml)
        if len(text) > 1_000_000:
            return None
        lines = text.split("\n")
        if lines[:6] != _YML_HEAD:
            return None
        ds = DatasourceInfo()
        if "  datasource:" in lines:
            at = lines.index("  datasource:")
            values: dict[str, str] = {}
            for ln in lines[at + 1:]:
                if not ln.startswith("    ") or ln.startswith("     "):
                    break
                key, sep, raw = ln[4:].partition(": ")
                if not sep:
                    return None
                value = json.loads(raw)
                if not isinstance(value, str):
                    return None
                values[key] = value
            if not values.get("url"):
                return None
            ds = DatasourceInfo(configured=True, url=values["url"], driver_class=values.get("driver-class-name", ""),
                                username=values.get("username", ""))
        for overriding in (False, True):
            if _application_yml(ds, overriding) == text:
                return _application_yml(ds, True)
        return None
    except Exception:  # noqa: BLE001 - 모양을 알 수 없는 글은 고치지 않는다
        return None
