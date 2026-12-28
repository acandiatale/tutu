"""Maven 프로젝트를 회사 표준 모듈 구조로 바꾸는 모듈. 디렉토리를 옮기고 pom을 다시 쓴다.

Company-layout restructuring (ARCHITECTURE §8).

The orchestrator calls ``Restructurer().apply(...)`` right after the OpenRewrite run; no LLM is used.
Parent coordinates come from config: the root gets ``artifacts.parent``, a boot module ``boot_parent``,
every other module ``comp_parent``. All checks run before any file moves; a problem raises
``RestructureError`` and ``apply`` returns ok=False. A second run gives the same result, and nothing
outside the project root is read or changed.

Module paths come from `layout.module_path(which, name)` (`{name}` = `layout.project_name` or the root
artifactId): by default `{name}-boot` / `{name}-back` / `{name}-front` directly under the root, or
`module/boot-jar` + `module/comp-jar` (no front) when configured so.

mode="layout"   non-MSA: root becomes an aggregator (parent = in-house parent, packaging pom, mandatory deps per
                `artifacts.mandatory_target`) with the back module (all as-is sources + deps), the boot module
                (Application, boot resources, spring-boot-maven-plugin repackage) and, when the as-is project
                has web resources, the front module (static files, JSPs; JSPs make the boot module an
                executable WAR: java -jar runs the embedded Tomcat, an external Tomcat works too). As-is
                multi-module projects are merged into the back module (default; an as-is module named like the
                boot module is kept, first-wins collisions) or wrapped (`wrap`).
mode="boot_pom" Spring Boot as-is: directories kept, poms only: root -> in-house parent, boot modules ->
                `boot_parent`, other modules -> `comp_parent`; a single-module Boot app is wrapped into
                `{name}-boot`.
mode="msa_pom"  MSA: pom-only edits (parent / mandatory / optional / BOM / java props) per service root; no moves.
                `params["library_roots"]` (pom paths or directories) and the library entries of `profile.services`
                (see `sbmig.analyze.is_library_root`) get parent swap + optional bumps + remove_when_present but no
                mandatory dependencies. Also used for pom-only projects (no sources, S3).
mode="optional_bump"
                only the optional-artifact bumps (aliases -> canonical rename, property indirection,
                `<artifactId>.version` convention) and `remove_when_present` on every project pom (or, with
                `params["target"]`, the poms below that directory plus their in-repo parents); no moves, no
                parent change. Idempotent: a later `layout` / `msa_pom` run finds nothing left to bump and
                reports nothing.

Optional artifact bumps and `remove_when_present` are applied to every project pom in all modes.

`layout`, `boot_pom`, `msa_pom`: right before the managed-version cleanup, every version-less `<dependencies>`
entry gets the version the as-is build resolved (`params["asis_effective"]`, the intake capture,
`_pin_asis_versions`); the cleanup then empties the pins the new parent chain manages (docs/INTERFACES.md
"v2.1l"). Right before that carry-over, the binary files under a filtered resource get their extensions into
maven-resources-plugin (maven-war-plugin for filtered `<webResources>`) `<nonFilteredFileExtensions>`
(`resources_filtering.py`).

Edge cases (docs/ERROR-HANDLING.md): system-scoped jars are copied next to the module that declares them (E7);
`<module>` entries outside the project root abort a `wrap` layout with ok=False before anything moves and are
skipped (note + follow-up) by `merge` (S5); nested `<modules>` / `<parent><relativePath>` are recomputed after
a wrap; WAR modules are wrapped unchanged (S7); an already restructured project is left alone apart from the
idempotent pom pass (S2).
"""
from __future__ import annotations

import fnmatch
import logging
import os
import posixpath
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from collections.abc import Callable, Iterable
from typing import Any, Literal, Optional

import jinja2
from lxml import etree

from sbmig.analyze.source_scanner import (
    DEFAULT_WEBAPP,
    WEB_STATIC_EXTENSIONS,
    clean_pom_dir,
    pom_build_dirs,
    pom_web_dirs,
    strip_comments,
)
from sbmig.core.config import Config
from sbmig.core.interfaces import RestructureResult
from sbmig.core.jstl import JAKARTA_JSTL, JSTL_SCOPE_ORDER, javax_era_jstl
from sbmig.core.models import GAV, CaseType, MergeConflict, PluginInfo, ProjectProfile
from sbmig.core.workspace import GitError, Workspace, is_build_output_path
from sbmig.plan.versions import compare_versions, version_lt

from .bundled_jars import (
    apply_bundled_jars,
    jar_name,
    plan_bundled_jars,
    repository_state_fn,
    unused_jar_followup,
)
from .file_accounting import BYPRODUCT_DIRS, SETTINGS_DIR, account, is_byproduct, snapshot
from .jsp_jakarta import rename_jsp_files
from .other_group import adopt_other_groups
from .legacy_apply import LegacyContextMixin
from .pom_editor import PomEditError, PomEditor, property_ref
from .servlet_scan import ScanPlan, annotated_classes, metadata_complete, not_scanned_followups, plan_scan
from .system_jars import bundled_jar_followup, copy_jar_to_module_lib, webinf_left_followup
from . import webinf_refs
from .web_resources import classes_sub, classpath_web_resources
from .webinf_refs import is_test_source
from .webxml_registrations import CLASS_NAME as WEB_XML_CLASS
from .webxml_registrations import RULES_FILE as WEB_XML_RULES
from .webxml_registrations import (ClassInfo, RegistrationFacts, load_skip_rules, plan_registrations,
                                   registration_record)

log = logging.getLogger("sbmig.restructure")
# as-is 빌드가 버전을 알려 주지 못해 저장소의 최신 버전을 넣은 의존성에 출처로 기록하는 값
REPO_PIN_SOURCE = "repository newest release (the as-is build did not resolve it)"
# 사내 부모 pom 체인이 Boot BOM을 import하지 않을 때 다는 플래그
# 보고서는 아래 접두어로 인수인계 첫 줄을 찾는다
PARENT_NO_BOOT_BOM_FLAG = "parent-chain-no-boot-bom"
# 대상 Boot BOM에서 고정한 버전 목록 노트의 접두어. `sbmig.report.handover`가 이 문구로 찾는다
BOOT_PIN_NOTE_PREFIX = "dependency versions pinned from the target Spring Boot BOM (not managed by the parent chain):"
# 합친 모듈 폴더에 남겨 둔 파일을 알리는 인수인계 줄의 앞부분과 플래그
LEFT_IN_PLACE_PREFIX = "files kept in "
LEFT_IN_PLACE_FLAG = "files-left-in-place"
PARENT_NO_BOOT_BOM_PREFIX = "사내 부모 체인("


def parent_no_boot_bom_followup(roots: str, target: str) -> str:
    """사내 부모 pom 체인이 Spring Boot BOM을 import하지 않을 때 인수인계 맨 앞에 넣을 문장을 만든다.
    보고서가 이 문장의 앞부분으로 찾는다. 그래서 문구를 바꾸면 안 된다.

    `sbmig.report.handover` finds it by `PARENT_NO_BOOT_BOM_PREFIX` (docs/INTERFACES.md "v2.1s")."""
    return (f"{PARENT_NO_BOOT_BOM_PREFIX}{roots})이 Spring Boot BOM 을 import 하지 않습니다 — `spring-boot.version` 속성만으로는 "
            "버전이 통일되지 않습니다. base-parent 의 dependencyManagement 에 `spring-boot-dependencies:${spring-boot.version}` "
            "(type pom, scope import) 를 넣거나, 그때까지 회사 설정에 `parent_manages_spring_boot: false` 를 두세요 (sbmig 이 "
            f"BOM 을 직접 import 합니다). 이 실행의 버전 고정은 Boot {target} BOM 을 따랐습니다.")

BOOT_GROUP = "org.springframework.boot"
BOOT_PLUGIN = (BOOT_GROUP, "spring-boot-maven-plugin")
WAR_PLUGIN = ("org.apache.maven.plugins", "maven-war-plugin")
COMPILER_PLUGIN = ("org.apache.maven.plugins", "maven-compiler-plugin")
JAR_PLUGIN = ("org.apache.maven.plugins", "maven-jar-plugin")
EAR_PLUGIN = ("org.apache.maven.plugins", "maven-ear-plugin")   # 생성하는 pom에는 복사하지 않는다
JAVA_PROPS = ("maven.compiler.source", "maven.compiler.target", "maven.compiler.release", "java.version")
# spring-boot-web-server-4.1.0.jar에서 확인한 이름
SERVLET_COMPONENT_SCAN_FQCN = "org.springframework.boot.web.server.servlet.context.ServletComponentScan"
FALLBACK_PACKAGE = "com.company.app"
BUILD_TO_COMP = ("sourceDirectory", "scriptSourceDirectory", "testSourceDirectory", "resources", "testResources",
                 "filters")
CLASSES_TARGET = "WEB-INF/classes"          # 이 아래로 가는 war webResources는 클래스패스 리소스다

PLACEHOLDER_BEGIN = "# --- sbmig externalized-config"
PLACEHOLDER_END = "# --- end sbmig externalized-config"
PLACEHOLDER_HEADER = (
    PLACEHOLDER_BEGIN + ": keys the code reads that no packaged resource defined.",
    "# --- Before the migration they came from the container (JNDI, web.xml context-param, -D, catalina.properties).",
    "# --- Values are placeholders: supply each one via environment (db.url → DB_URL), an external "
    "application.properties or -D.",
)
PLACEHOLDER_SOURCE_LABELS = {
    "value-annotation": "@Value", "configuration-properties": "@ConfigurationProperties",
    "environment": "Environment.getProperty", "system-property": "System.getProperty", "system-env": "System.getenv",
    "xml-placeholder": "XML placeholder", "context-param": "web.xml context-param", "jndi": "JNDI",
    "property-source": "@PropertySource", "profiles": "spring.profiles",
    "config-placeholder": "config placeholder",       # 패키징된 설정 파일 값 안의 `${K}`
}

WEB_LAYER_RE = re.compile(
    r"^\s*@(?:org\.springframework\.\S+\.)?(?:Controller|RestController|ControllerAdvice|RestControllerAdvice|"
    r"Configuration)\b", re.MULTILINE)
SERVLET_INIT_RE = re.compile(r"\bextends\s+(?:[\w.]+\.)?SpringBootServletInitializer\b")
PACKAGE_RE = re.compile(r"^\s*package\s+([\w.]+)\s*;", re.MULTILINE)
# merge에서 먼저 온 파일을 쓰지 않고 줄을 합집합으로 합치는 목록 파일
UNION_RE = re.compile(r"(?:^|/)META-INF/(?:services/[^/]+|spring\.factories|spring/[^/]+\.(?:imports|factories))$")
RESOURCE_SECTIONS = {"resources": ("resource", "src/main/resources"),
                     "testResources": ("testResource", "src/test/resources")}

# front 모듈과 JSP WAR
FRONT_ARTIFACT_SUFFIX = "-front"
WEBINF_STASH = "asis-webinf"            # JSP가 아닌 WEB-INF 설정 파일을 boot 모듈 리소스 아래 이 폴더에 둔다
# 제외한 EAR 모듈의 파일을 boot 모듈 리소스의 `asis-ear/<모듈 폴더명>/<상대 경로>`에 보관한다. Boot는 읽지 않는다
EAR_STASH = "asis-ear"
# 접수 단계 aggregator가 프로젝트 이름을 artifactId로 쓰지 못했을 때 남기는 루트 pom 속성. `{name}`으로 쓴다
NAME_PROP = "sbmig.project-name"
MAIN_METHOD_RE = re.compile(r"\b(?:public\s+static|static\s+public)\s+(?:final\s+)?void\s+main\s*\(\s*"
                            r"(?:final\s+)?String\b")
BOOT_APP_RE = re.compile(r"@(?:org\.springframework\.boot\.autoconfigure\.)?SpringBootApplication\b")
APPLICATION_XML_WEB_RE = re.compile(
    r"<(?:\w+:)?web-uri>\s*([^<]+?)\s*</(?:\w+:)?web-uri>\s*<(?:\w+:)?context-root>\s*([^<]*?)\s*"
    r"</(?:\w+:)?context-root>")
JSP_EXTS = (".jsp", ".jspf", ".jspx")
# 이 확장자의 WEB-INF 파일은 설정 파일이다. boot 모듈의 보관 폴더로 보낸다
# 나머지는 front jar의 META-INF/resources/WEB-INF/ 아래 같은 경로에 둔다. 그래야 jsp:include로 계속 쓸 수 있다
WEBINF_CONFIG_EXTS = (".xml", ".properties", ".yml", ".yaml", ".conf", ".ini", ".cfg")
_XML_ROOT_RE = re.compile(r"<([A-Za-z_][\w.\-]*:)?([A-Za-z_][\w.\-]*)[\s/>]")


# 두 생성 클래스(forward 뒤 응답 유지, 프로젝트 서블릿의 *.jsp)의 판단과 소스는 framework upgrade와 함께 쓴다
from .tomcat_safeguards import (  # noqa: F401 - 예전 이름으로 가져오는 곳이 있다
    ASIS_CONTEXT_XML_PREFIX, JSP_MAPPING_BEAN, JSP_MAPPING_CLASS, JSP_PATTERNS, KEEP_OPEN_BEAN, KEEP_OPEN_CLASS,
    KEEP_OPEN_CONTEXT_XML, KEEP_OPEN_PREFIX, context_xml_generated_tail, free_class_name, jsp_mapping_followup,
    jsp_mapping_source, jsp_pattern_servlets, jsp_patterns, keep_open_followup, keep_open_needed, keep_open_source,
    listed_filters, other_server, server_block, digest,
)


MAX_NAMED_BYTES = 256 * 1024     # 라이브러리 설정 파일에서 /WEB-INF/ 경로를 찾으며 읽는 바이트 수
MAX_NAMED_PATHS = 200            # 파일 하나에서 모으는 경로 수
_NAMED_END = frozenset("\"'<>`,;=()[]{}|\\ \t\r\n")


def webinf_named_paths(path: Path) -> list[str]:
    """설정 파일에 적힌 ``/WEB-INF/…`` 값을 앞의 ``/`` 없이, 끝의 ``/`` 없이 반환한다. 앞부분만 읽고 한 번만 훑는다."""
    try:
        with open(path, "rb") as fp:
            text = fp.read(MAX_NAMED_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return []
    out: list[str] = []
    i = text.find("/WEB-INF/")
    while i >= 0 and len(out) < MAX_NAMED_PATHS:
        j = i + 1
        while j < len(text) and text[j] not in _NAMED_END and j - i < 512:
            j += 1
        value = posixpath.normpath(text[i + 1:j]).rstrip("/")
        if value.startswith("WEB-INF/") and ".." not in value.split("/") and value not in out:
            out.append(value)
        i = text.find("/WEB-INF/", j)
    return out


KEEP_ALL = "*"                   # kept_tops의 이 키는 WEB-INF/jsp 밖의 WEB-INF 경로 전체를 지킨다는 뜻이다


def kept_tops(named: dict[str, str]) -> dict[str, str]:
    """라이브러리 설정 파일이 가리키는 ``WEB-INF/…`` 경로에서 WEB-INF 바로 아래 폴더(또는 파일) 이름을 반환한다.
    값은 그 경로를 가리킨 설정 파일이다. ``WEB-INF/jsp``와 ``WEB-INF`` 자체는 넣지 않는다."""
    out: dict[str, str] = {}
    for value, lib in named.items():
        parts = value.split("/")
        if len(parts) < 2 or parts[0] != "WEB-INF" or not parts[1] or parts[1] == "jsp":
            continue
        out.setdefault(parts[1], lib)
    return out


def kept_top(tops: dict[str, str], web: str) -> str | None:
    """웹 경로의 자리를 지켜야 하면 그 값을, 옮겨도 되면 None을 반환한다.
    ``KEEP_ALL``이 있으면 ``WEB-INF/jsp`` 밖의 WEB-INF 경로(``/WEB-INF/`` 자체 포함)를 모두 지킨다.
    JSP 파일, view prefix, web.xml의 경로 모두 이 함수 하나로 판단한다. ``web``은 앞의 ``/``가 있어도 없어도 된다.

    Callers test ``is not None``. `Restructurer._webinf_keep` sets `{KEEP_ALL: ""}` for a front module with a
    reason to keep (docs/INTERFACES.md "v2.1z-dg"); a per-name dict still answers per top folder."""
    rest = web.lstrip("/")
    if not tops or not (rest == "WEB-INF" or rest.startswith("WEB-INF/")):
        return None
    top = rest[len("WEB-INF/"):].split("/", 1)[0] if rest != "WEB-INF" else ""
    if top == "jsp":
        return None
    if KEEP_ALL in tops:
        return tops[KEEP_ALL]
    return tops.get(top)


def library_webinf_xml(path: Path, sub: str) -> bool:
    """WEB-INF 아래 XML이 Spring 빈 파일이나 web.xml이 아니면 True를 반환한다. 라이브러리가 웹 경로로 읽는 설정이다.
    앞부분 64KB만 읽는다. 읽지 못하거나 루트 요소를 찾지 못하면 False를 반환한다.

    A library registered in web.xml (SiteMesh `/WEB-INF/decorators.xml`, UrlRewriteFilter `/WEB-INF/urlrewrite.xml`)
    reads its file through the ServletContext, so the file must stay at its web path in the front jar's
    `META-INF/resources`; Spring bean files (root `beans`) keep going to the boot stash only. Contract:
    `docs/INTERFACES.md` "v2.1z-dd"."""
    if not sub.lower().endswith(".xml") or posixpath.basename(sub).lower() == "web.xml":
        return False
    try:
        with open(path, "rb") as fp:
            head = fp.read(64 * 1024).decode("utf-8", errors="replace")
    except OSError:
        return False
    # 선언, 주석, DOCTYPE을 앞에서부터 건너뛴다. 닫는 표시를 못 찾으면 판단하지 않는다
    i, n = 0, len(head)
    while i < n:
        if head[i].isspace() or head[i] == "\ufeff":
            i += 1
            continue
        for start, end in (("<?", "?>"), ("<!--", "-->")):
            if head.startswith(start, i):
                j = head.find(end, i + len(start))
                if j < 0:
                    return False
                i = j + len(end)
                break
        else:
            if head.startswith("<!", i):
                k = head.find("[", i)
                close = head.find(">", i)
                if close < 0:
                    return False
                if 0 <= k < close:
                    j = head.find("]", k)
                    close = head.find(">", j) if j >= 0 else -1
                    if close < 0:
                        return False
                i = close + 1
                continue
            m = _XML_ROOT_RE.match(head, i)
            return bool(m) and m.group(2) != "beans"
    return False
WEB_RESOURCE_DIRS = ("static", "public", "templates")   # src/main/resources/<dir> 아래는 같은 경로로 front 모듈에 둔다
# Boot 앱은 classpath:/resources/와 /META-INF/resources/의 정적 파일도 서비스한다. 그래서 이 폴더도 front로 옮긴다
BOOT_WEB_RESOURCE_DIRS = ("static", "public", "resources", "META-INF/resources", "templates")
# 테스트 패키지에서 애플리케이션 클래스를 찾아 컨텍스트를 띄우는 테스트 어노테이션
BOOT_CONTEXT_TEST_RE = re.compile(
    r"@(?:SpringBootTest|WebMvcTest|WebFluxTest|DataJpaTest|DataJdbcTest|JdbcTest|JooqTest|JsonTest|RestClientTest|"
    r"GraphQlTest|DataMongoTest|DataRedisTest|DataR2dbcTest|DataCassandraTest|DataCouchbaseTest|DataElasticsearchTest|"
    r"DataLdapTest|DataNeo4jTest|WebServiceClientTest|WebServiceServerTest)\b")
EXPLICIT_SCAN_RE = re.compile(r"\bscanBasePackages\b|\bscanBasePackageClasses\b|@ComponentScan\b")
# 파일 경로로 웹 파일을 읽는 코드를 찾아서 알린다. 파일이 jar 안에 들어가면 이 코드는 동작하지 않는다
REAL_PATH_RE = re.compile(r"\.getRealPath\s*\(|\"src/main/webapp")
# 이름을 찾을 때 주석과 문자열 안의 단어는 쓰임으로 보지 않는다
JAVA_NOISE_RE = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"', re.DOTALL)
JSTL_URI_RE = re.compile(r"""<%@\s*taglib\b[^%]*\buri\s*=\s*["'](?:https?://java\.sun\.com/jsp/jstl/|"""
                         r"""https?://xmlns\.jcp\.org/jsp/jstl/|jakarta\.tags\.)""", re.IGNORECASE)
# 둘 다 spring-boot-dependencies-4.1.0.pom이 버전을 관리한다
# (jakarta-servlet-jsp-jstl.version 3.0.2, glassfish-jstl.version 3.0.1)
JSTL_DEPS = [GAV(group_id="jakarta.servlet.jsp.jstl", artifact_id="jakarta.servlet.jsp.jstl-api"),
             GAV(group_id="org.glassfish.web", artifact_id="jakarta.servlet.jsp.jstl")]
VIEW_RESOLVER = "InternalResourceViewResolver"

JAVA_KEYWORDS = {
    "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char", "class", "const", "continue",
    "default", "do", "double", "else", "enum", "extends", "final", "finally", "float", "for", "goto", "if",
    "implements", "import", "instanceof", "int", "interface", "long", "native", "new", "package", "private",
    "protected", "public", "return", "short", "static", "strictfp", "super", "switch", "synchronized", "this",
    "throw", "throws", "transient", "try", "void", "volatile", "while", "true", "false", "null", "var", "record",
    "yield", "sealed", "permits", "_",
}

_TEMPLATES = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(Path(__file__).parent / "templates")),
    autoescape=lambda name: bool(name and name.endswith(".xml.j2")),
    keep_trailing_newline=True,
    undefined=jinja2.StrictUndefined,
)


class RestructureError(Exception):
    """재구성을 중단할 때 던지는 예외 클래스. ``apply``가 잡아서 ok=False와 오류 메시지로 반환한다.
    루트 pom이 없거나, 프로젝트 밖 모듈을 감싸려 하거나, 옮길 곳에 이미 파일이 있으면 던진다.
    ``merge_collision: fail``에서 파일이 충돌할 때도 던진다."""


def render(template: str, **kw: Any) -> str:
    """``templates/``의 Jinja2 템플릿을 렌더링한다.
    템플릿 변수가 빠지면 바로 예외를 던진다."""
    return _TEMPLATES.get_template(template).render(**kw)


def sanitize_identifier(name: str, fallback: str = "x") -> str:
    """문자열을 sbmig가 생성하는 클래스의 이름으로 쓸 수 있는 Java 식별자로 바꾼다.
    쓸 수 없는 문자는 _로 바꾼다.
    숫자로 시작하면 앞에, 예약어면 뒤에 _를 붙인다."""
    out = re.sub(r"[^A-Za-z0-9_$]", "_", name or "")
    if not out:
        out = fallback
    if out[0].isdigit():
        out = "_" + out
    if out in JAVA_KEYWORDS:
        out = out + "_"
    return out


def sanitize_package(pkg: str | None) -> str | None:
    """패키지 이름의 각 부분을 Java 식별자로 정리한다.
    예를 들어 ``com.my-co.app``는 ``com.my_co.app``가 된다. 값이 비어 있으면 None을 반환한다."""
    if not pkg:
        return None
    parts = [sanitize_identifier(p) for p in pkg.strip().strip(".").split(".") if p]
    return ".".join(parts) or None


@dataclass
class _Ctx:
    """``apply`` 한 번의 작업 상태를 담는 클래스.
    바뀐 파일, 이동 기록, 모듈 경로, front 모듈과 WAR, JSP가 있는지를 들고 있다.
    파일 이동, 복사, 쓰기, 노트, 커밋은 모두 이 클래스를 거쳐 기록한다."""
    ws: Workspace
    profile: ProjectProfile
    cfg: Config
    result: RestructureResult
    params: dict[str, Any]
    commit_enabled: bool = True
    base: str = ""
    changed: set[str] = field(default_factory=set)
    moves: list[tuple[str, str]] = field(default_factory=list)
    # 모듈 이름의 `{name}`과 루트 pom 기준 모듈 경로
    name: str = ""
    boot_rel: str = ""
    comp_rel: str = ""
    front_rel: str | None = None
    front_made: bool = False            # 웹 리소스가 있어 front 모듈을 만들었다
    boot_war: bool = False              # front 모듈에 JSP가 있어 boot 모듈을 실행형 WAR로 만든다
    jstl: bool = False                  # JSTL taglib을 선언한 JSP가 있다
    jsp_moved: int = 0
    # WEB-INF 아래 JSP의 자리를 지킬지 정한 결과. kept_top이 읽는다. 지키면 {KEEP_ALL: ""}이다
    kept_tops: dict[str, str] = field(default_factory=dict)
    # 자리를 지키는 이유(webinf_refs.KeepReasons). 이유가 없으면 None
    kept_refs: Any = None
    web_xml_class: str | None = None    # 생성한 WebXmlRegistrations의 FQCN
    web_xml_summary: str | None = None
    # 접수 단계 aggregator가 만든 루트의 이름 변경
    root_aid_old: str | None = None     # `sbmig.project-name`으로 바꾸기 전 루트 artifactId
    rename_root: str | None = None      # merge 뒤 루트 artifactId
    # merge한 모듈이 자기 밖에서 참조하던 디렉토리(`${basedir}/../../STATIC`)의 새 comp 기준 경로
    relocated: dict[str, str] = field(default_factory=dict)
    war_overlays: list[tuple[str, GAV]] = field(default_factory=list)   # (as-is pom, 외부 <type>war</type> 의존성)
    overlay_conf: Any = None            # as-is maven-war-plugin의 <configuration><overlays> 요소
    overlay_carry: bool = False         # overlay를 boot WAR로 옮긴다
    module_mains: set[str] = field(default_factory=set)    # merge한 jar 모듈마다 보고한 main 클래스
    # 이번 패스에서 버전을 넣은 의존성. (pom, g:a)마다 (버전, versions_pinned 줄, 출처 'asis' | 'repository')다
    # 바로 뒤 _drop_managed_versions가 새 부모 체인이 관리하는 버전은 다시 비운다. 새 체인을 모르면 전부 되돌린다
    # asis_unknown: as-is 빌드도 저장소도 버전을 모르는 (pom, g:a). asis_keys: as-is 프로젝트가 선언한 g:a
    # asis_before: pom마다 (버전을 넣기 전 바이트, 그 전에 이미 바뀐 파일이었는지)
    asis_pins: dict[tuple[str, str], tuple[str, str, str]] = field(default_factory=dict)
    asis_unknown: list[tuple[str, str]] = field(default_factory=list)
    asis_keys: set[str] = field(default_factory=set)
    asis_before: dict[str, tuple[bytes, bool]] = field(default_factory=dict)
    # 처음 쓸 때 만드는 RepositoryLookup. 만들지 못했으면 None
    repo_lookup: Any = None
    repo_lookup_made: bool = False
    # 재구성마다 한 번 읽는 Boot BOM 정보와, 관리 버전을 어디서 정했는지 나타내는 출처
    # ("effective pom" | "Boot BOM facts" | "none")
    bom_facts: Any = None
    bom_facts_loaded: bool = False
    # 재구성마다 한 번 읽는 사내 부모 pom 체인 정보
    chain_facts: Any = None
    chain_facts_loaded: bool = False
    managed_source: str = ""
    # _drop_managed_versions가 pom마다 본 새 부모 체인의 관리 버전. 정보를 얻지 못했으면 None
    drop_managed_of: dict[str, dict[str, str]] | None = None
    # 그 관리 버전이 새 체인의 effective pom에서 왔으면 참, 부모 체인 정보로 대신 정했으면 거짓
    drop_managed_exact: bool = False
    # artifacts.parent_manages_spring_boot를 재구성마다 한 번 정한 값. auto면 체인 정보로 정한다
    manages_boot: bool | None = None
    # 접수 단계의 as-is effective pom 정보. 재구성마다 한 번 읽고, 쓸 수 없으면 None
    asis_data: Any = None
    asis_data_loaded: bool = False
    # 이번 실행이 클래스로 복사하게 한 소스 트리 폴더(comp 기준 폴더, WEB-INF/classes 아래 경로, includes, excludes).
    # 컨텍스트와 <import>를 찾을 때 클래스패스 루트로 쓴다
    classes_folders: list[tuple[str, str, list[str], list[str]]] = field(default_factory=list)
    # 이번 실행이 쓴 빌드 폴더 복사 단계(실행 id, WEB-INF/classes 아래 경로, includes, excludes)
    classes_copies: list[tuple[str, str, list[str], list[str]]] = field(default_factory=list)
    # 계획 끝에 기록한 기존 빌드 산출물 목록(logs/asis-artifacts.json). 아직 읽지 않았으면 None, 없으면 빈 dict
    asis_listing: dict[str, Any] | None = None
    # 레거시 Spring 설정 처리(legacy_apply.py)에서 쓰는 상태
    legacy_rules: Any = None
    props_written: dict[str, str] = field(default_factory=dict)
    web_model: Any = None
    web_model_loaded: bool = False
    web_xml_text: str | None = None
    lc_sources: dict[str, list[str]] | None = None
    legacy_copied_from: set[str] = field(default_factory=set)
    web_plan_done: bool = False         # 첫 web.xml에 plan_registrations를 실행했다
    web_plan_annotated: bool = False    # 그 결과 @WebServlet / @WebFilter 클래스를 @ServletComponentScan에 맡겼다
    # 생성한 Application의 @ServletComponentScan이 닿는 범위. Application을 만들지 않았으면 None
    servlet_scan: ScanPlan | None = None
    asis_final_name: str | None = None
    asis_war_name: str | None = None    # merge할 때 as-is WAR 모듈의 배포 이름
    lc_default_servlet_xml: list[str] = field(default_factory=list)   # <mvc:default-servlet-handler/>가 있는 복사본
    lc_glob_keys: set[str] = field(default_factory=set)   # 바꾼 location만 쓰던 플레이스홀더
    ear_roots: bool = False             # EAR context-root 후속 작업을 남겼으면 WAR용 문장은 남기지 않는다
    # webapp을 옮기고 남은 WEB-INF/lib, classes, META-INF 파일과 위치. 번들 jar를 연결한 뒤에 후속 작업으로 남긴다
    webinf_left: list[tuple[list[str], str]] = field(default_factory=list)
    bundled_done: set[str] = field(default_factory=set)    # 이번 재구성에서 이미 처리한 as-is jar 경로
    # 모듈이 하나인 Spring Boot 앱을 layout 방식으로 나누는 중이면 참이다. Boot 전용 배치를 더한다
    boot_split: bool = False
    # 파일을 어디로 보냈는지 기록한다. 재구성이 끝나면 사라진 파일마다 이 기록으로 사유를 따진다
    asis_files: set[str] | None = None                      # 재구성 전 프로젝트 파일. 읽지 못했으면 None
    moved_from: set[str] = field(default_factory=set)       # 옮긴 파일의 원래 경로
    merged_from: dict[str, str] = field(default_factory=dict)   # 내용을 다른 파일에 합치고 지운 파일 -> 그 파일
    collision_from: dict[str, str] = field(default_factory=dict)    # 병합 충돌에서 진 복사본 -> 실행 폴더의 보관 사본
    byproducts_removed: set[str] = field(default_factory=set)   # 없어진 모듈의 빌드, IDE 부산물이라 지운 파일
    left_in_place: list[str] = field(default_factory=list)  # 합친 모듈 폴더에 남겨 둔 파일
    start_commit: str | None = None                          # 이 단계를 시작할 때의 커밋. 모르면 None

    def p(self, *parts: str) -> str:
        """프로젝트 루트(``base``) 기준 경로를 워크스페이스 기준의 정규화된 경로로 바꾼다.
        프로젝트 루트 자체는 ``.``으로 나타낸다."""
        j = posixpath.normpath(posixpath.join(self.base, *parts)) if (self.base or parts) else "."
        return "." if j in ("", ".") else j

    def new_location(self, old: str) -> str:
        """as-is 경로에 있던 파일이 지금 어디에 있는지 반환한다.
        이동 기록을 순서대로 따라가므로 두 번 옮긴 파일은 마지막 위치가 나온다."""
        cur = old
        for o, n in self.moves:
            if cur == o or cur.startswith(o + "/"):
                cur = n + cur[len(o):]
        return cur

    def old_location(self, cur: str) -> str:
        """지금 경로에 있는 파일의 as-is 경로를 프로젝트 루트 기준으로 반환한다. 이동 기록을 거꾸로 따라간다."""
        for o, n in reversed(self.moves):
            if cur == n or cur.startswith(n + "/"):
                cur = o + cur[len(n):]
        if self.base and cur.startswith(self.base.rstrip("/") + "/"):
            cur = cur[len(self.base.rstrip("/")) + 1:]
        return cur

    def move(self, src: str, dst: str) -> int:
        """파일이나 디렉토리를 옮기고 이동을 기록한다. 대상 디렉토리가 이미 있으면 파일 단위로 합친다.
        같은 이름의 파일이 이미 있으면 덮어쓰지 않고 RestructureError를 던진다. 사람이 만든 파일을 잃지 않기 위해서다."""
        absrc = self.ws.abs(src)
        if not absrc.exists():
            return 0
        if self.ws.abs(dst).exists() and absrc.is_dir():
            # 이미 있는 디렉토리에는 파일 단위로 합치고 덮어쓰지 않는다
            n = 0
            for f in sorted(x for x in absrc.rglob("*") if x.is_file()):
                rel = f.relative_to(absrc).as_posix()
                target = f"{dst}/{rel}"
                if self.ws.exists(target):
                    raise RestructureError(f"cannot move {src}/{rel}: {target} already exists")
                n += self.move(f"{src}/{rel}", target)
            self.ws.delete(src)
            self.moves.append((src, dst))
            return n
        files = [absrc] if absrc.is_file() else [x for x in absrc.rglob("*") if x.is_file()]
        rels = [dst if absrc.is_file() else f"{dst}/{f.relative_to(absrc).as_posix()}" for f in files]
        if absrc.is_file():
            self.moved_from.add(self.ws.rel(absrc))
        else:
            self.moved_from.update(self.ws.rel(f) for f in files)
            self.moved_from.update(self.ws.rel(x) for x in absrc.rglob("*") if x.is_symlink())
        self.ws.move(src, dst)
        self.moves.append((src, dst))
        self.changed.update(rels)
        self.result.moved_files += len(rels)
        return len(rels)

    def copy(self, src: str, dst: str, *, counted: bool = True) -> int:
        """파일 하나를 바이트 그대로 복사한다.
        web root 안의 <resource> 파일을 classpath에 그대로 두고 front static에도 둘 때 쓴다.
        원본이 파일이 아니면 0을 반환한다. 대상이 이미 있으면 RestructureError를 던진다."""
        absrc, abdst = self.ws.abs(src), self.ws.abs(dst)
        if not absrc.is_file():
            return 0
        if abdst.exists():
            raise RestructureError(f"cannot copy {src}: {dst} already exists")
        abdst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(absrc, abdst)
        self.changed.add(dst)
        if counted:                                     # 같은 파일을 한 곳에 더 두는 복사는 이동으로 세지 않는다
            self.result.moved_files += 1
        return 1

    def write(self, rel: str, text: str, generated: bool = True) -> None:
        """파일을 쓰고 변경을 기록한다.
        ``generated``가 참이면 generated_files에도 넣는다.
        보고서와 구조 검토는 이 목록을 새로 만든 파일로 본다."""
        self.ws.write(rel, text)
        self.changed.add(rel)
        if generated and rel not in self.result.generated_files:
            self.result.generated_files.append(rel)

    def save(self, ed: PomEditor) -> bool:
        """pom 내용이 실제로 바뀐 경우에만 저장하고 변경을 기록한다."""
        if not ed.changed:
            return False
        ed.save()
        self.changed.add(self.ws.rel(ed.path))
        return True

    def note(self, text: str) -> None:
        """보고서에 남길 노트 한 줄을 추가한다. 같은 노트는 한 번만 남긴다."""
        if text not in self.result.notes:
            self.result.notes.append(text)

    def followup(self, text: str) -> None:
        """as-is 담당자가 해야 할 후속 작업 한 줄을 추가한다.
        보고서의 인수인계 섹션에 들어가고, 같은 내용은 한 번만 남긴다."""
        if text not in self.result.manual_followups:
            self.result.manual_followups.append(text)

    def webinf_left_line(self, left: list[str], where: str) -> None:
        """웹 루트를 옮긴 뒤 남은 파일의 인수인계 줄을 남긴다. 빌드 뒤에 파일을 지우면 줄을 고칠 수 있게 경로도 적어 둔다."""
        self.followup(webinf_left_followup(left, where))
        self.result.webinf_left.append((list(left), where))

    def commit(self, message: str) -> None:
        """중간 결과를 ``restructure: ...`` 메시지로 git 커밋한다.
        ``commit=False``면 커밋하지 않는다. git이 없거나 커밋이 실패해도 경고만 남기고 재구성은 계속한다."""
        if not self.commit_enabled:
            return
        try:
            self.ws.commit(message)
        except (GitError, OSError) as e:  # pragma: no cover - git missing / misconfigured
            log.warning("restructure commit skipped: %s", e)


# 버전(`4.2.7.RELEASE`, `3.0.0-M1`)이나 Java 수준(`1.8`, `17`)처럼 생긴 속성 값
VERSION_LIKE_RE = re.compile(r"^(?:\d{1,2}|\d+(?:\.\d+)+(?:[.-][A-Za-z0-9]+)*)$")


_SCAN_CHUNK = 1 << 20


def names_referenced_outside_poms(ws: Any, names: Iterable[str], poms: Iterable[str]) -> set[str]:
    """``names`` 중에서 ``poms`` 밖의 텍스트 파일이 ``${이름}``이나 ``@이름@``으로 참조하는 이름을 반환한다.
    Maven은 필터링되는 리소스와 assembly descriptor 안의 속성도 치환한다. 그래서 이런 속성은 지우면 안 된다.
    프로젝트 파일을 순회하지 못하면 모든 이름을 반환한다.

    Every text file counts, because which files a build filters is spread over resources, war, assembly and
    copy-resources settings (build output, `.git` and the intake's ignored folders excluded; a file with a NUL
    byte in its first 8 KiB is binary and skipped). Read in chunks, any size. An unreadable file is
    skipped."""
    want = sorted({n for n in names if n})
    if not want:
        return set()
    skip = {str(q).replace("\\", "/") for q in poms}
    alt = b"|".join(re.escape(n.encode("utf-8")) for n in want)
    pat = re.compile(rb"\$\{(" + alt + rb")\}|@(" + alt + rb")@")
    keep = max(len(n.encode("utf-8")) for n in want) + 3
    found: set[str] = set()
    try:
        for rel_dir, _dirs, files in ws.walk():
            for name in files:
                rel = f"{rel_dir}/{name}" if rel_dir else name
                if rel in skip:
                    continue
                try:
                    with open(ws.abs(rel), "rb") as fh:
                        tail, first = b"", True
                        while True:
                            chunk = fh.read(_SCAN_CHUNK)
                            if not chunk:
                                break
                            if first and b"\x00" in chunk[:8192]:
                                break                  # 바이너리 파일은 치환 대상이 아니다
                            first = False
                            buf = tail + chunk
                            for m in pat.finditer(buf):
                                found.add((m.group(1) or m.group(2)).decode("utf-8"))
                            tail = buf[-keep:]
                except OSError:
                    continue
                if len(found) == len(want):
                    return found
    except Exception as e:  # noqa: BLE001 - not knowing means keeping every name
        log.warning("reference scan outside the poms failed (%s: %s); every candidate property is kept",
                    type(e).__name__, e)
        return set(want)
    return found


def orphan_version_properties(eds: dict[str, "PomEditor"], skip: set[str], *,
                              outside: Optional[Callable[[list[str]], set[str]]] = None
                              ) -> list[tuple[str, str, str]]:
    """어느 pom도 ``${이름}``으로 참조하지 않는 버전 속성을 지운다. 값이 버전처럼 생긴 속성만 본다(``VERSION_LIKE_RE``).
    지운 (pom, 이름, 값) 목록을 반환한다. 저장은 호출하는 쪽이 한다.
    ``skip``에 있는 이름과 ``outside``가 pom 밖에서 참조된다고 알려 준 이름은 남긴다."""
    texts = {q: ed.to_string() for q, ed in eds.items()}
    cands: list[tuple[str, str, str]] = []
    for q, ed in eds.items():
        for name, value in list(ed.properties().items()):
            if name in skip or not VERSION_LIKE_RE.match((value or "").strip()):
                continue
            ref = f"${{{name}}}"
            if any(ref in t for t in texts.values()):
                continue
            cands.append((q, name, value))
    used = outside(sorted({n for _q, n, _v in cands})) if (outside is not None and cands) else set()
    out: list[tuple[str, str, str]] = []
    for q, name, value in cands:
        ed = eds[q]
        if name in used:
            continue
        ed.remove_property(name)
        ed.remove_if_empty(ed.child(ed.root, "properties"))
        out.append((q, name, (value or "").strip()))
    return out


# ====================================================================== 재구성과 빌드 뒤 버전 정리가 함께 쓰는 규칙
def protected_keys(cfg: Config) -> set[str]:
    """버전을 config가 정하는 g:a 집합을 반환한다.
    사내 부모, 역할 부모, 필수, 선택, remove_when_present 아티팩트다."""
    A = cfg.artifacts
    return ({A.parent.key} | {r.key for r in (A.boot_parent, A.comp_parent) if r is not None}
            | {s.key for s in A.mandatory} | set(cfg.optional_keys())
            | {k for k in A.remove_when_present if ":" in k})


def own_module_keys(eds: dict[str, PomEditor]) -> set[str]:
    """프로젝트 자신의 모듈 g:a 집합을 반환한다. ``${project.groupId}:a`` 표기도 넣는다."""
    own: set[str] = set()
    for ed in eds.values():
        a = ed.artifact_id()
        if a:
            own |= {f"{ed.effective_group_id()}:{a}", f"${{project.groupId}}:{a}"}
    return own


def resolve_version(ed: PomEditor, version: str, props: dict[str, str]) -> str | None:
    """리터럴 버전은 그대로, ``${prop}``는 pom 체인의 속성으로 풀어서 반환한다.
    중첩은 5단계까지 푼다. 풀지 못하면 None을 반환한다."""
    builtins = {"project.version": ed.effective_version() or "", "project.groupId": ed.effective_group_id() or "",
                "project.artifactId": ed.artifact_id() or ""}
    cur = version.strip()
    for _ in range(5):
        if "${" not in cur:
            break
        cur = re.sub(r"\$\{([^}]+)\}",
                     lambda mm: props.get(mm.group(1), builtins.get(mm.group(1)) or mm.group(0)), cur)
    return None if "${" in cur or not cur else cur


def pom_chain(ws: Any, pom: str) -> list[str]:
    """pom에서 프로젝트 안 부모를 따라 올라간 목록 [pom, 부모, ..., 최상위 조상]을 반환한다.
    빈 <relativePath/>, 대상 pom이 없을 때, 프로젝트 밖일 때, artifactId가 다를 때 멈춘다.
    순환을 막으려고 20단계까지만 본다."""
    out = [pom]
    cur = pom
    for _ in range(20):
        try:
            ed = PomEditor(ws.abs(cur))
        except PomEditError:
            break
        parent = ed.get_parent()
        rp = ed.parent_relative_path()
        if parent is None or rp == "":
            break
        target = posixpath.normpath(posixpath.join(posixpath.dirname(cur), rp or "../pom.xml"))
        if not target.endswith(".xml"):
            target = posixpath.join(target, "pom.xml")
        if target.startswith("..") or not ws.exists(target) or target in out:
            break
        try:
            ped = PomEditor(ws.abs(target))
        except PomEditError:
            break
        if ped.artifact_id() != parent.artifact_id:
            break
        out.append(target)
        cur = target
    return out


def chain_managed_for(chain: Any, ws: Any, ed: PomEditor | None, rel: str | None, *, own: bool) -> dict[str, str]:
    """이 pom이 실제로 상속하는 사내 부모의 관리 버전을 반환한다.
    부모별 정보가 없으면 합친 관리 버전을, 체인 정보가 없으면 빈 dict를 반환한다.
    ``own``이면 Boot BOM 추가분을 뺀다.

    The parent is the pom's own `<parent>`, else its top-most in-repo ancestor's
    (`ParentChainFacts.managed_for`)."""
    if chain is None or getattr(chain, "empty", True):
        return {}
    fn = getattr(chain, "managed_for", None)
    if not callable(fn) or not getattr(chain, "root_managed", None):
        return dict(getattr(chain, "own_managed" if own else "managed", None) or {})
    return dict(fn(chain_root_for(chain, ws, ed, rel), own=own))


def chain_root_for(chain: Any, ws: Any, ed: PomEditor | None, rel: str | None) -> str | None:
    """이 pom이 실제로 상속하는 사내 루트 부모의 g:a:v를 반환한다. 모르면 None을 반환한다.
    이 pom의 ``<parent>``를 먼저 보고, 없으면 프로젝트 안 최상위 조상의 ``<parent>``를 본다."""
    roots = {":".join(r.split(":")[:2]) for r in (getattr(chain, "roots", None) or [])}
    coords: list[str] = []
    par = ed.get_parent() if ed is not None else None
    if par is not None:
        coords.append(f"{par.group_id}:{par.artifact_id}:{par.version or ''}")
    if rel and ws.exists(rel):
        top = pom_chain(ws, rel)[-1]
        try:
            tpar = PomEditor(ws.abs(top)).get_parent()
            if tpar is not None:
                coords.append(f"{tpar.group_id}:{tpar.artifact_id}:{tpar.version or ''}")
        except PomEditError:
            pass
    return next((x for x in coords if ":".join(x.split(":")[:2]) in roots), None)


def _train_line(version: str) -> str:
    """Spring Cloud 트레인 버전의 줄(앞 두 자리)을 반환한다. 예를 들어 2025.1.5면 2025.1이다."""
    return ".".join(str(version or "").strip().split(".")[:2])


def manages_boot_from_facts(facts: Any) -> tuple[bool, str]:
    """``parent_manages_spring_boot: auto``의 값을 부모 체인 정보로 정해 (값, 이유)로 반환한다.
    체인을 읽지 못했으면 True다."""
    reach: bool | None = None
    if facts is not None and not getattr(facts, "empty", True):
        r = getattr(facts, "reaches_boot_bom", None)
        reach = bool(r) if r is not None else not getattr(facts, "boot_bom_added", False)
    value = True if reach is None else reach
    why = ("no parent chain facts — the pre-v2.1t default" if reach is None else
           "the parent chain reaches spring-boot-dependencies" if reach else
           "the parent chain does not import / inherit spring-boot-dependencies — sbmig imports it")
    return value, why


def override_name_sets(cfg: Config, chain: Any, manages_boot: Callable[[], bool]) -> tuple[set[str], set[str]]:
    """부모 체인 속성을 덮어쓰는 이름 두 집합(체인의 ``*.version`` 속성, ``layout.parent_property_names``)을 반환한다.
    Java 수준 속성은 뺀다. ``layout.drop_bom_property_overrides``가 꺼져 있으면 둘 다 빈 집합이다.

    `manages_boot` is called only when the chain carries the Boot BOM add-on (its caller may note the auto value)."""
    L = cfg.layout
    if not getattr(L, "drop_bom_property_overrides", True):
        return set(), set()
    parent_names = {str(n).strip() for n in (getattr(L, "parent_property_names", None) or []) if str(n).strip()}
    names = set(getattr(chain, "properties", None) or {}) if chain is not None else set()
    # 재구성이 Boot BOM을 직접 import하면 그 BOM의 속성은 덮어쓰기로 보지 않는다. 상속되는 속성이 아니다
    if chain is not None and getattr(chain, "boot_bom_added", False) and not manages_boot():
        boot_src = f"{BOOT_GROUP}:spring-boot-dependencies:"
        names = {n for n in names if not str((chain.property_sources or {}).get(n, "")).startswith(boot_src)}
    # 버전 속성만 남기고, 재구성이 관리하는 Java 수준 속성은 뺀다
    chain_names = {n for n in names if n.endswith(".version") and n not in JAVA_PROPS}
    return chain_names, parent_names


class Restructurer(LegacyContextMixin):
    """프로젝트를 회사 모듈 구조로 재구성하는 클래스. RestructurerLike를 구현한다.
    상태를 갖지 않고 ``apply``마다 작업 상태(``_Ctx``)를 새로 만든다.
    ``Restructurer(commit=False)``는 중간 git 커밋을 하지 않는다."""

    def __init__(self, commit: bool = True):
        self.commit_enabled = commit

    # ================================================================== entry point
    def apply(self, ws: Workspace, profile: ProjectProfile, cfg: Config, *,
              mode: Literal["layout", "msa_pom", "optional_bump", "boot_pom"] = "layout",
              params: dict[str, Any] | None = None) -> RestructureResult:
        """``mode``에 맞는 재구성을 실행하고 RestructureResult를 반환한다.
        RestructureError, PomEditError, OSError가 나도 예외를 던지지 않는다. ok=False와 오류 메시지를 반환한다.

        params (optional, from the PlanStep): starter, split_policy, multi_module_policy, merge_collision (layout);
        library_roots (msa_pom); target (optional_bump: restrict to the poms below this directory); from the
        orchestrator: effective_pom (the tree after the pom edits) and asis_effective (the as-is intake
        capture), zero-arg callables."""
        result = RestructureResult(ok=True)
        c = _Ctx(ws, profile, cfg, result, dict(params or {}), self.commit_enabled)
        start = self._start_point(ws)
        c.start_commit = start
        try:
            c.asis_files = snapshot(ws.root)
        except OSError as e:  # pragma: no cover - unreadable tree: the restructure itself fails on it
            log.warning("restructure: project files not listed before the step: %s", e)
        try:
            # 모듈이 하나인 Boot 앱은 boot_single_module이 split이면 감싸지 않고 layout 방식으로 나눈다
            if mode == "layout" and c.params.get("boot_single"):
                c.boot_split = True
            elif mode == "boot_pom" and self._boot_single_split(c):
                c.boot_split, mode = True, "layout"
            self._adopt_other_groups(c, mode)
            if mode == "layout":
                self._layout(c)
            elif mode == "msa_pom":
                self._msa(c)
            elif mode == "optional_bump":
                self._optional_bump(c)
            elif mode == "boot_pom":
                self._boot_pom(c)
            else:
                raise RestructureError(f"unknown restructure mode: {mode}")
        except (RestructureError, PomEditError, OSError) as e:
            log.error("restructure failed: %s", e)
            result.ok = False
            result.error = str(e)
        # pom을 다루는 모드가 성공했을 때만 as-is provided scope를 되살리고 소스 인코딩을 처리한다
        if result.ok and mode in ("layout", "boot_pom", "msa_pom"):
            self._lc_after_mode(c, mode)
        # OpenRewrite는 JSP를 읽지 못한다. 그래서 파일이 최종 위치로 간 뒤 JSP의 javax 이름을 jakarta로 바꾼다
        # 재구성이 실패했으면 프로젝트를 되돌리므로 JSP도 건드리지 않는다
        self._jsp_jakarta(c)
        if result.ok:
            self._account_files(c, start)
        try:
            result.parent_manages_spring_boot_effective = self._manages_boot(c)
        except Exception as e:  # noqa: BLE001 - bookkeeping only
            log.debug("parent_manages_spring_boot not resolved: %s", e)
        result.changed_files = sorted(c.changed)
        if not result.ok:
            return self._undo_failed(ws, start, result)
        return result

    def _adopt_other_groups(self, c: _Ctx, mode: str) -> None:
        """다른 groupId로 선언된 사내 아티팩트가 같은 라이브러리면 정식 좌표로 바꾼다(``other_group.py``).
        파일을 옮기기 전에 한다. 여기서 난 오류로 재구성이 실패하지는 않는다."""
        if mode == "optional_bump" and c.params.get("target"):
            return
        if mode in ("layout", "boot_pom"):             # 두 모드가 곧 같은 값으로 정한다
            c.base = posixpath.dirname(c.profile.root_pom.path if c.profile.root_pom else "pom.xml")
        try:
            adopt_other_groups(self, c, optional_only=mode == "optional_bump")
        except Exception as e:  # noqa: BLE001 - 확인하지 못하면 선언한 그대로 진행한다
            log.warning("in-house artifacts under another group id not checked: %s: %s", type(e).__name__, e)

    @staticmethod
    def _start_point(ws: Workspace) -> Optional[str]:
        """실패했을 때 되돌아갈 시작 커밋을 반환한다.
        커밋하지 않은 변경이 있거나 git이 없으면 None을 반환한다.

        A dirty tree gives None because resetting would also throw away changes that are not this step's."""
        try:
            return None if ws.is_dirty() else ws.head()
        except Exception:  # noqa: BLE001 - no git: nothing to reset to
            return None

    @staticmethod
    def _undo_failed(ws: Workspace, start: Optional[str], result: RestructureResult) -> RestructureResult:
        """실패한 단계가 파일을 옮기거나 커밋했으면 시작 커밋으로 되돌린다. 되돌렸다는 노트를 담은 결과를 반환한다.
        시작할 때 커밋하지 않은 변경이 있었거나 되돌리기가 실패하면 그대로 두고 노트만 남긴다.

        The orchestrator's Handover says "the tree keeps the as-is layout" after a failed restructure; this
        makes it true. The returned result lists nothing as changed."""
        if start is None:
            if result.changed_files:
                result.notes.append("restructure not undone: the tree had uncommitted changes before this step, "
                                    "so the partial changes of the failed step are still in it")
            return result
        try:
            if ws.head() == start and not ws.is_dirty():
                Restructurer._clear_outside_build(ws)
                return result
            ws.revert_to(start)
            # 트리가 시작 상태로 돌아갔을 때만 목록을 비운다. 되돌리지 못했으면 목록이 지금 트리를 설명한다
            Restructurer._clear_outside_build(ws)
        except Exception as e:  # noqa: BLE001 - say so instead of hiding the half-moved tree
            log.error("restructure: resetting the failed step to %s failed: %s", start[:12], e)
            result.notes.append(f"restructure not undone: resetting the tree to {start[:12]} failed ({e}); the "
                                "partial changes of the failed step are still in it")
            return result
        log.warning("restructure failed: the tree was reset to %s, the commit before this step", start[:12])
        return RestructureResult(ok=False, error=result.error,
                                 notes=[f"restructure undone: the tree was reset to {start[:12]}, the commit "
                                        "before this step, because the step failed"])

    def _account_files(self, c: _Ctx, start: str | None) -> None:
        """재구성이 프로젝트 파일을 이유 없이 없애지 않았는지 확인한다.
        원래 경로에 없는 파일을 옮김, 합침, 모듈 정리의 부산물로 나누고 요약을 저널에 남긴다.
        이유를 알 수 없이 없어진 파일은 시작 커밋에서 되살린다."""
        if c.asis_files is None:
            return
        try:
            after = snapshot(c.ws.root)
        except OSError as e:  # pragma: no cover - the tree was readable a moment ago
            log.warning("restructure: project files not listed after the step: %s", e)
            return
        acc = account(c.asis_files, after, moved_from=c.moved_from, where=c.new_location,
                      merged=c.merged_from, byproducts=c.byproducts_removed, collisions=c.collision_from)
        acc.left = list(c.left_in_place)
        if acc.unaccounted:
            log.error("restructure removed %d file(s) it does not account for: %s", len(acc.unaccounted),
                      ", ".join(acc.unaccounted[:10]))
            acc.put_back = self._put_back(c, start, acc.unaccounted)
        try:
            c.ws.journal(acc.journal())
        except (OSError, AttributeError) as e:  # pragma: no cover - journal unavailable
            log.debug("journal restructure_files skipped: %s", e)

    def _put_back(self, c: _Ctx, start: str | None, paths: list[str]) -> int:
        """사유 없이 사라진 파일을 시작 커밋에서 꺼내 원래 자리에 되돌리고 커밋한다. 되돌린 파일 수를 반환한다.
        시작 커밋이 없거나 그 자리가 다른 것으로 채워졌으면 되돌리지 못한 파일을 노트로 남긴다.

        A safety net behind every removal site: a file the restructure did not move, merge or list as a by-product is
        never lost. Git itself writes them back (`git checkout <start> -- <paths>`), so a symlink stays a symlink
        and the executable bit stays (the tree is committed before the step). A path git did not track at the start
        (an ignored file) cannot be put back and is named."""
        done: list[str] = []
        failed: list[str] = []
        todo: list[str] = []
        for rel in paths:
            target = c.ws.abs(rel)
            # 시작 커밋이 없거나, 그 자리가 다시 채워졌거나, 상위 경로가 파일이 되었으면 되돌리지 않는다
            if start is None or os.path.lexists(target) or any(
                    p.is_file() for p in target.parents if p != c.ws.root and c.ws.root in p.parents):
                failed.append(rel)
                continue
            try:
                tracked = c.ws._git("cat-file", "-e", f"{start}:{rel}", check=False).returncode == 0
            except (OSError, GitError):
                tracked = False
            (todo if tracked else failed).append(rel)
        for i in range(0, len(todo), 200):
            batch = todo[i:i + 200]
            try:
                c.ws._git("checkout", start or "", "--", *batch)
                done += batch
            except (OSError, GitError) as e:
                log.error("restructure: %d file(s) could not be put back: %s", len(batch), e)
                failed += batch
        if done:
            c.note(f"restructure put back {len(done)} file(s) it had removed without a reason: "
                   f"{', '.join(done[:5])}{' …' if len(done) > 5 else ''}")
            c.commit("restructure: files put back")
        if failed:
            c.note(f"restructure removed {len(failed)} file(s) without a reason and could not put them back: "
                   f"{', '.join(failed[:5])}{' …' if len(failed) > 5 else ''}")
        return len(done)

    @staticmethod
    def _clear_outside_build(ws: Workspace) -> None:
        """이관한 빌드 밖에 남겨 둔 파일 목록을 비운다. 재구성을 되돌리면 모든 파일이 다시 빌드 대상이기 때문이다."""
        if hasattr(ws, "set_outside_build"):
            ws.set_outside_build([])

    # ================================================================== JSP javax를 jakarta로
    def _jsp_jakarta(self, c: _Ctx) -> None:
        """JSP와 태그 파일의 코드 부분에서 javax EE 이름을 jakarta로 바꾸고 따로 커밋한다.
        ``layout.jsp_jakarta_rename``이 꺼져 있으면 바꾸지 않고, javax를 쓰는 JSP 수만 후속 작업으로 남긴다.
        재구성이 실패했으면 건너뛴다. 파일 하나가 실패해도 노트만 남기고 계속한다.

        Runs in every mode, after the mode's work put the files in place; fills `result.jsp_jakarta_*`."""
        res = c.result
        if not getattr(c.cfg.layout, "jsp_jakarta_rename", True):
            src = getattr(c.profile, "source", None)
            n = int(getattr(src, "jsp_javax_files", 0) or 0)
            if n:
                c.followup(f"JSP javax references not renamed (layout.jsp_jakarta_rename: false): {n} files")
            return
        if not res.ok:
            return
        try:
            out = rename_jsp_files(c.ws)
        except Exception as e:  # noqa: BLE001 - the rename is an add-on: a walk failure never fails the restructure
            log.warning("JSP javax → jakarta skipped: %s: %s", type(e).__name__, e)
            c.note(f"JSP javax → jakarta skipped: {type(e).__name__}: {e}")
            return
        if out.renamed:
            res.jsp_jakarta_files += out.files
            res.jsp_jakarta_refs += out.refs
            res.jsp_jakarta_renamed += [f"{rel}: {n}" for rel, n in out.renamed.items()]
            c.changed.update(out.renamed)
            c.note(f"JSP javax → jakarta: {out.files} files, {out.refs} references")
            log.info("JSP javax → jakarta: %d file(s), %d reference(s) of %d JSP / tag file(s)",
                     out.files, out.refs, out.scanned)
            c.commit("restructure: JSP javax -> jakarta")
        if out.failed:
            names = sorted(out.failed)
            c.note(f"JSP javax → jakarta: {len(names)} file(s) not renamed ({', '.join(names[:3])}"
                   f"{' …' if len(names) > 3 else ''}; see sbmig.log)")

    # ================================================================== layout
    def _layout(self, c: _Ctx) -> None:
        """``layout`` 모드에서 Boot가 아닌 프로젝트를 회사 모듈 구조로 바꾼다.
        이미 재구성된 프로젝트는 사내 부모 버전 맞춤과 pom 정리만 한다.

        Order: modules outside the project are checked first, then ``_single`` / ``_merge`` / ``_wrap``,
        then the root name, the externalized-config placeholders and the role parents, last the pass over
        every pom.
        """
        L = c.cfg.layout
        root_rel = c.profile.root_pom.path if c.profile.root_pom else "pom.xml"
        c.base = posixpath.dirname(root_rel)
        if not c.ws.exists(root_rel):
            raise RestructureError(f"root pom not found: {root_rel}")
        root = PomEditor(c.ws.abs(root_rel))
        self._resolve_names(c, root)
        comp_mod = c.comp_rel
        boot_mod = c.boot_rel
        mods = [m.strip().rstrip("/") for m in root.modules()]
        policy = c.params.get("multi_module_policy", L.multi_module_policy)
        norm_mods = [posixpath.normpath(m) for m in mods]
        # merge 방식은 boot와 comp(back) 모듈이 둘 다 루트 <modules>에 있어야 이미 재구성된 것으로 본다
        if policy == "merge":
            done = boot_mod in norm_mods and comp_mod in norm_mods
        else:
            done = boot_mod in norm_mods and (
                comp_mod in norm_mods or not L.module_dir.strip("/")
                or all(m.startswith(L.module_dir + "/") for m in norm_mods))
        if root.packaging() == "pom" and done:
            c.note("already restructured")
            self._record_modules(c, existing=True)
            parent = root.get_parent()
            if parent is None or parent.key != c.cfg.artifacts.parent.key:
                c.note(f"already restructured but {root_rel} does not inherit {c.cfg.artifacts.parent.key}; "
                       "parent left unchanged")
            else:
                want = c.cfg.artifacts.parent.version
                # 다른 사내 부모 버전으로 이미 옮긴 프로젝트는 구조는 두고 부모 버전만 설정값으로 맞춘다
                if want and parent.version != want:
                    root.set_parent(c.cfg.artifacts.parent.gav(), root.parent_relative_path())
                    c.save(root)
                    self._record_parent(c, root_rel, parent, c.cfg.artifacts.parent.gav())
                    c.note(f"in-house parent {parent.key} {parent.version or '?'} → {want} (artifacts.parent)")
            self._align_role_parents(c, report_modules=True)
            self._all_poms_pass(c, java_fix=False)
            self._non_filtered_extensions(c)
            self._pin_asis_versions(c)
            self._drop_managed_versions(c)
            self._processor_path_versions(c)
            self._cloud_trains(c)
            self._drop_bom_property_overrides(c)
            self._drop_orphan_version_properties(c)      # 이름 규칙으로 못 찾은 as-is 버전 속성
            self._wire_bundled_jars(c, layout=True)
            self._write_placeholders(c, f"{c.p(boot_mod)}/src/main/resources")
            self._placeholder_followup(c)
            c.commit("restructure: optional artifact versions / cleanup (already restructured)")
            return
        parent = root.get_parent()
        if parent is not None and parent.key == c.cfg.artifacts.parent.key:
            c.note(f"{root_rel} already inherits the in-house parent {parent.key}; splitting into the company layout")
        outside = []
        inside: list[str] = []
        for m in mods:
            tgt = posixpath.normpath(posixpath.join(c.base or ".", m))
            if m.startswith("/") or tgt == ".." or tgt.startswith("../"):
                outside.append(f"'{m}' → {tgt}")
                if policy == "merge":                  # merge는 그 모듈만 건너뛰고 나머지를 합친다
                    self._skip_outside(c, root_rel, m, tgt)
                    continue
            inside.append(m)
        # wrap은 프로젝트 밖 모듈을 옮길 수 없다. 반쯤 옮긴 상태가 남지 않게 아무것도 옮기기 전에 중단한다
        if outside and policy != "merge":
            msg = (f"module(s) declared in {root_rel} resolve outside the project root: {', '.join(outside)}; the "
                   "layout restructure cannot move them — nothing was changed (move the module into the project or "
                   "migrate it separately)")
            c.note(msg)
            raise RestructureError(msg)
        coords = self._root_coords(root, c.profile)
        if policy == "merge" or not mods:
            coords = self._project_name_coords(c, root, coords)
        if mods:
            if policy == "merge":
                self._merge(c, root, inside, coords)
            else:
                self._wrap(c, root, mods, coords)
        else:
            self._single(c, root, coords)
        self._repoint_renamed_root(c)
        # 외부 설정 플레이스홀더는 boot 모듈에 둔다. 런타임 설정(application.properties)은 boot jar가 읽는다
        self._write_placeholders(c, f"{c.p(c.boot_rel)}/src/main/resources")
        self._placeholder_followup(c)
        self._align_role_parents(c)
        if self._role(c) and c.result.parents_set:
            front = (f", {c.front_rel} {c.cfg.artifacts.comp_parent.key}"                    # type: ignore[union-attr]
                     if c.front_made and c.front_rel else "")
            where = ("mandatory dependencies in the root pom; BOM / java level / root management in each module pom"
                     if self._mandatory_in_root(c) else
                     "mandatory dependencies / BOM / java level / root management are in each module pom")
            c.note(f"role parents: {len(c.result.parents_set)} parent(s) set — root {c.cfg.artifacts.parent.key}, "
                   f"{c.boot_rel} {c.cfg.artifacts.boot_parent.key}, "                         # type: ignore[union-attr]
                   f"{c.comp_rel} {c.cfg.artifacts.comp_parent.key}{front} "                   # type: ignore[union-attr]
                   f"(the modules do not inherit the root pom; {where})")
        self._record_modules(c)
        self._dedupe_webinf_stash(c)
        self._large_media_note(c)
        self._web_content_left(c)
        self._all_poms_pass(c, java_fix=False)
        self._non_filtered_extensions(c)
        self._pin_asis_versions(c)
        self._drop_managed_versions(c)
        self._processor_path_versions(c)
        self._cloud_trains(c)
        self._drop_bom_property_overrides(c)
        self._drop_orphan_version_properties(c)      # 이름 규칙으로 못 찾은 as-is 버전 속성
        self._wire_bundled_jars(c, layout=True)
        c.commit("restructure: optional artifact versions / cleanup")

    # ------------------------------------------------------------------ 프로젝트 이름
    def _project_name_coords(self, c: _Ctx, root: PomEditor, coords: GAV) -> GAV:
        """merge 뒤 루트 artifactId를 루트 pom의 ``sbmig.project-name`` 속성 값으로 정하고, 그 좌표를 반환한다.
        속성이 없거나, 남길 boot 모듈의 artifactId가 이 이름이면 바꾸지 않는다.

        The intake aggregator took `<name>-aggregator` because a member (typically the EAR) had
        `<group>:<name>`; after the merge no reactor collision is left. The generated module artifactIds
        follow it (`<name>-back`, ...)."""
        name = (root.get_property(NAME_PROP) or "").strip()
        if not name or name == coords.artifact_id:
            return coords
        boot_name = c.cfg.layout.module_name("boot", c.name)
        root_rel = c.p("pom.xml")
        for pom in self._project_poms(c):
            if pom == root_rel or posixpath.basename(posixpath.dirname(pom)) != boot_name:
                continue
            try:
                ed = PomEditor(c.ws.abs(pom))
            except PomEditError:
                continue
            if ed.artifact_id() == name and (ed.effective_group_id() or coords.group_id) == coords.group_id:
                c.note(f"{NAME_PROP}={name} not applied to the root pom: the kept boot module {pom} has that "
                       "artifactId")
                return coords
        c.root_aid_old, c.rename_root = coords.artifact_id, name
        return GAV(group_id=coords.group_id, artifact_id=name, version=coords.version)

    def _repoint_renamed_root(self, c: _Ctx) -> None:
        """루트 이름을 바꾼 뒤 이전 루트 artifactId를 <parent>로 가리키던 pom을 새 이름으로 고친다.
        relativePath와 version은 그대로 둔다."""
        if not c.rename_root or not c.root_aid_old:
            return
        root_rel = c.p("pom.xml")
        try:
            group = PomEditor(c.ws.abs(root_rel)).effective_group_id()
        except PomEditError:
            return
        fixed: list[str] = []
        for pom in self._project_poms(c):
            if pom == root_rel:
                continue
            try:
                ed = PomEditor(c.ws.abs(pom))
            except PomEditError:
                continue
            parent = ed.get_parent()
            if parent is None or parent.artifact_id != c.root_aid_old or (parent.group_id or group) != group:
                continue
            ed.set_child_text(ed.child(ed.root, "parent"), "artifactId", c.rename_root)
            c.save(ed)
            fixed.append(pom)
        if fixed:
            c.note(f"<parent> of {', '.join(fixed)} re-pointed to the renamed root pom ({c.root_aid_old} → "
                   f"{c.rename_root})")

    # ------------------------------------------------------------------ pom이 참조하지 않는 웹 파일
    def _web_content_left(self, c: _Ctx) -> None:
        """어느 pom도 참조하지 않는 JSP(예: ``STATIC/index.jsp``)를 후속 작업으로 알린다.
        어디서 서비스되는지 모르기 때문에 이 JSP는 옮기지 않는다.
        최상위 디렉토리마다 후속 작업 하나와 플래그 ``web-content-left``를 남긴다."""
        src = c.profile.source
        mods = [c.p(m) for m in (c.comp_rel, c.boot_rel, c.front_rel) if m]
        left: dict[str, list[str]] = {}
        for p in self._lc_in_build(c, src.jsp_paths):       # 합친 모듈 폴더에 남긴 JSP는 남긴 파일 줄이 알린다
            if c.new_location(p) != p or not c.ws.exists(p):
                continue
            if any(p == m or p.startswith(m + "/") for m in mods):
                continue
            rel = p[len(c.base) + 1:] if c.base and p.startswith(c.base + "/") else p
            if rel.startswith("../"):
                continue
            left.setdefault(rel.split("/")[0] if "/" in rel else ".", []).append(p)
        if not left:
            return
        dest = c.front_rel or c.comp_rel
        for top, jsps in sorted(left.items()):
            if top == ".":
                where, others = "the project root", None
            else:
                where = f"{c.p(top)}/"
                base = c.ws.abs(c.p(top))
                names = set(jsps)
                others = sum(1 for f in base.rglob("*") if f.is_file() and ".git" not in f.parts
                             and not is_build_output_path(c.ws.rel(f), c.ws.root) and c.ws.rel(f) not in names)
            n = len(jsps)
            counts = f"{n} JSP{'s' if n != 1 else ''}" + (
                f", {others} other file{'s' if others != 1 else ''}" if others is not None else "")
            c.followup(f"web content not referenced by any pom left in place: {where} ({counts}) — serve it as "
                       f"before (web server) or move it into {dest}")
        if "web-content-left" not in c.result.flags:
            c.result.flags.append("web-content-left")

    def _dedupe_webinf_stash(self, c: _Ctx) -> None:
        """같은 XML 빈 설정 파일이 boot 모듈에 두 번 들어가면 실제로 import되는 복사본만 남긴다.
        ``legacy-config/``의 복사본(@ImportResource 대상)은 남기고, ``asis-webinf/``에 보관한 쪽을 지운다."""
        boot = getattr(c, "boot_rel", None)
        if not boot:
            return
        stash = c.ws.abs(f"{c.p(boot)}/src/main/resources/{WEBINF_STASH}")
        legacy = c.ws.abs(f"{c.p(boot)}/src/main/resources/legacy-config")
        if not stash.is_dir() or not legacy.is_dir():
            return
        removed: list[str] = []
        for f in sorted(x for x in stash.rglob("*.xml") if x.is_file()):
            # 복사본의 원본이거나 legacy-config의 같은 이름 파일과 바이트가 같을 때만 지운다. 다른 내용이면 남긴다
            if c.ws.rel(f) in c.legacy_copied_from or (legacy / f.name).is_file() and \
                    (legacy / f.name).read_bytes() == f.read_bytes() and \
                    "springframework.org/schema/beans" in f.read_text(encoding="utf-8", errors="replace"):
                c.merged_from[c.ws.rel(f)] = c.ws.rel(legacy / f.name)
                c.ws.delete(c.ws.rel(f))
                removed.append(f.name)
        if removed:
            self._prune_empty_dirs(c, c.ws.rel(stash))
            c.note(f"{len(removed)} XML bean config(s) kept once in {c.p(boot)}/src/main/resources/legacy-config/ "
                   f"(the {WEBINF_STASH}/ copies were dropped: {', '.join(removed[:4])})")

    @staticmethod
    def _root_coords(root: PomEditor, profile: ProjectProfile) -> GAV:
        """루트 pom의 groupId / artifactId / version을 구한다.
        비어 있으면 부모 값과 분석 결과로 채운다.
        groupId나 version을 정하지 못하면 RestructureError를 던진다."""
        g = root.effective_group_id() or (profile.root_pom.group_id if profile.root_pom else None)
        v = root.effective_version() or (profile.root_pom.version if profile.root_pom else None)
        a = root.artifact_id() or (profile.root_pom.artifact_id if profile.root_pom else None) or profile.name
        if not g or not v:
            raise RestructureError("root pom has no resolvable groupId/version")
        return GAV(group_id=g, artifact_id=a, version=v)

    # ------------------------------------------------------------------ single module
    def _single(self, c: _Ctx, root: PomEditor, coords: GAV) -> None:
        """단일 모듈 프로젝트를 회사 모듈 구조로 나눈다.
        front 모듈을 boot 모듈보다 먼저 만든다. front에 JSP가 있는지 알아야 boot를 WAR로 만들지 정할 수 있다.

        Order: sources to comp (back) -> front module -> WAR overlay plan -> comp pom -> boot module -> root
        as aggregator."""
        L = c.cfg.layout
        comp = c.p(c.comp_rel)
        boot = c.p(c.boot_rel)
        asis_packaging = root.packaging()
        asis_deps = root.dependencies()
        final_name = root.text_of(root.find("build"), "finalName") if root.find("build") is not None else None
        for d in self._source_roots(c, root):
            if c.ws.exists(c.p(d)):
                c.move(c.p(d), f"{comp}/{d}")
        for raw in self._climbing_dirs(root):
            c.note(f"directory {raw} of the root pom resolves outside the project root; not moved (nothing outside "
                   "the project is read or changed)")
        c.commit("restructure: move as-is sources to comp-jar")
        # front를 boot보다 먼저 처리한다. JSP를 옮겼는지에 따라 boot 모듈이 WAR인지 jar인지 정해진다
        # Boot 앱을 나누는데 front 모듈을 쓰지 않으면 웹 파일을 as-is와 같은 경로로 boot 모듈에 둔다
        if c.boot_split and not c.front_rel:
            self._boot_web_into_boot(c, comp, boot, asis_packaging)
        else:
            self._populate_front(c, comp, boot, coords, [root])
        self._plan_overlays(c, [root], set())
        self._write_comp_pom(c, [root], coords, comp, asis_packaging)
        moved_main, moved_tests = self._populate_boot(c, [comp], boot)
        if c.boot_split:
            moved_tests += self._boot_split_moves(c, comp, boot, moved_main)
        lib = GAV(group_id="${project.groupId}", artifact_id=coords.artifact_id + L.comp_artifact_suffix,
                  version="${project.version}")
        self._write_boot(c, coords, boot, [lib, *self._front_lib(c, coords)], asis_deps, moved_main, moved_tests,
                         final_name, [comp], root=root)
        self._rewrite_root(c, root, self._layout_modules(c), keep_deps=False, keep_build_plugins=False,
                           aggregator=self._role(c))
        self._packaging_followups(c, asis_packaging)
        if c.boot_split:
            self._boot_split_checks(c, comp, boot, moved_main)
        c.commit("restructure: comp-jar / boot-jar layout")

    # ------------------------------------------------------------------ 모듈이 하나인 Boot 앱 나누기
    def _boot_web_into_boot(self, c: _Ctx, comp: str, boot: str, asis_packaging: str) -> None:
        """front 모듈을 쓰지 않을 때 Boot 앱의 웹 파일을 as-is와 같은 경로로 boot 모듈에 옮긴다.
        web root에 JSP가 있고 ``jsp_boot_packaging: war``이거나, as-is가 WAR였으면 boot 모듈을 실행형 WAR로 만든다.

        Applies to `front_module: null` in a Boot split: the web root and Boot's static / template
        locations."""
        L = c.cfg.layout
        moved: list[str] = []
        for d in (DEFAULT_WEBAPP, *(f"src/main/resources/{x}" for x in BOOT_WEB_RESOURCE_DIRS)):
            src = f"{comp}/{d}"
            sabs = c.ws.abs(src)
            if not sabs.is_dir() or not any(f.is_file() for f in sabs.rglob("*")):
                continue
            c.move(src, f"{boot}/{d}")
            moved.append(d)
        if not moved:
            return
        webapp = c.ws.abs(f"{boot}/{DEFAULT_WEBAPP}")
        files = [f for f in webapp.rglob("*") if f.is_file()] if webapp.is_dir() else []
        jsps = [f for f in files if f.name.lower().endswith(JSP_EXTS)]
        c.jstl = c.jstl or any(JSTL_URI_RE.search(f.read_text(encoding="utf-8", errors="replace")) for f in jsps)
        if files and ((jsps and L.jsp_boot_packaging == "war") or asis_packaging == "war"):
            c.boot_war = True
        c.note(f"boot split: no front module (layout.front_module: null) — {', '.join(moved)} moved into {boot} at "
               "the as-is paths" + (" (executable WAR: the web root is served from it)" if c.boot_war else ""))

    def _java_dirs(self, c: _Ctx, module: str) -> list[str]:
        """모듈의 main Java 소스 폴더 목록을 워크스페이스 기준 경로로 반환한다. 첫 번째가 빌드가 컴파일하는 폴더다.
        모듈의 pom이나 프로젝트 안 부모 pom이 정한 ``<sourceDirectory>``를 따르고, 없으면 ``src/main/java``다.
        다른 폴더를 쓰는 모듈에 ``src/main/java``도 있으면 뒤에 붙인다. 합친 모듈에는 둘 다 있을 수 있다.

        A leading `${basedir}/` is stripped as in `_source_roots`, so the folder named here is the folder that
        moved; any other `${…}`, an absolute path or `..` counts as the default folder, the rule of
        `sbmig.fwupgrade.modules.source_dir`."""
        from sbmig.fwupgrade.modules import source_dir

        default = source_dir(None)
        sd = default
        pom = posixpath.normpath(posixpath.join(module, "pom.xml"))
        if c.ws.exists(pom):
            for p in pom_chain(c.ws, pom):
                try:
                    ed = PomEditor(c.ws.abs(p))
                except PomEditError:
                    break
                build = ed.find("build")
                raw = ed.text_of(build, "sourceDirectory") if build is not None else None
                if raw:
                    sd = clean_pom_dir(raw) or default
                    break
        out = [posixpath.normpath(posixpath.join(module, sd))]
        if sd != default and not default.startswith(sd + "/"):
            plain = posixpath.normpath(posixpath.join(module, default))
            if c.ws.abs(plain).is_dir():
                out.append(plain)
        return out

    def _java_files(self, c: _Ctx, module: str) -> list[Path]:
        """모듈의 main 소스 폴더에 있는 ``.java`` 파일을 폴더마다 이름순으로 반환한다."""
        return [f for d in self._java_dirs(c, module) if c.ws.abs(d).is_dir()
                for f in sorted(c.ws.abs(d).rglob("*.java"))]

    @staticmethod
    def _boot_rel_path(root: str, rel: str, text: str) -> str:
        """소스 폴더 ``root``의 파일을 boot 모듈의 ``src/main/java`` 아래 어디에 둘지 반환한다.
        ``src``처럼 기본 폴더보다 위를 소스 폴더로 쓰는 모듈은 경로 앞에 붙은 폴더를 떼고 패키지 경로만 남긴다."""
        if root.endswith(("src/main/java", "src/test/java")):
            return rel
        m = PACKAGE_RE.search(text)
        tail = (m.group(1).replace(".", "/") + "/" if m else "") + posixpath.basename(rel)
        return tail if rel.endswith("/" + tail) else rel

    def _class_taken(self, c: _Ctx, modules: list[str], pkg: str, cls: str) -> bool:
        """``modules`` 가운데 하나의 main 소스에 클래스 ``pkg.cls``가 이미 있으면 True를 반환한다."""
        tail = f"{pkg.replace('.', '/')}/{cls}.java"
        for d in modules:
            plain = f"{d}/src/main/java"
            if c.ws.exists(f"{plain}/{tail}"):
                return True
            dirs = [x for x in self._java_dirs(c, d) if x != plain]
            hit = self._locate_class(c, f"{pkg}.{cls}", dirs) if dirs else None
            if hit and posixpath.basename(hit) == f"{cls}.java":
                return True
        return False

    def _move_users(self, c: _Ctx, src_roots: list[str], dst_root: str, names: set[str],
                    extra: Optional[re.Pattern[str]] = None) -> list[str]:
        """``names`` 중 하나를 코드에서 쓰는 소스를 ``dst_root``로 옮긴다. 옮긴 클래스를 쓰는 소스도 이어서 옮긴다.
        옮긴 클래스의 FQCN 목록을 반환한다.
        주석과 문자열 안의 이름은 쓰임으로 보지 않는다.

        `extra` matches on the first pass only. The moved classes join `names` and the walk repeats until
        nothing more moves (a class left behind that names a moved one would not compile)."""
        moved: list[str] = []
        while True:
            found: list[tuple[str, str, Path]] = []
            for i, root in enumerate(src_roots):
                rabs = c.ws.abs(root)
                for f in sorted(rabs.rglob("*.java")) if rabs.is_dir() else []:
                    text = f.read_text(encoding="utf-8", errors="replace")
                    code = JAVA_NOISE_RE.sub("", text)
                    if (extra is not None and extra.search(code)) or any(
                            re.search(rf"\b{re.escape(n)}\b", code) for n in names):
                        rel = f.relative_to(rabs).as_posix()
                        dst = f"{dst_root}/{self._boot_rel_path(root, rel, text)}"
                        # 컴파일하지 않는 폴더에 남은 같은 클래스는 옮기지 않는다
                        if i and (c.ws.exists(dst) or any(d == dst for _, d, _ in found)):
                            continue
                        found.append((f"{root}/{rel}", dst, f))
            if not found:
                break
            for src, dst, f in found:
                m = PACKAGE_RE.search(f.read_text(encoding="utf-8", errors="replace"))
                c.move(src, dst)
                names.add(f.stem)
                moved.append(f"{m.group(1)}.{f.stem}" if m else f.stem)
            extra = None
        return moved

    def _boot_split_moves(self, c: _Ctx, comp: str, boot: str, moved_main: list[str]) -> list[str]:
        """Application 클래스를 쓰는 소스와 앱 컨텍스트가 필요한 테스트를 boot 모듈로 옮긴다.
        source 모듈은 boot 모듈에 의존할 수 없기 때문이다.
        여기서 옮긴 테스트의 FQCN 목록을 반환한다.

        Sources that name the application class get a hand-over line. A test moves when it needs the
        application context (`@SpringBootTest` and the slice annotations look the application class up from
        their package) or names a moved class; the Boot test resources go with it. The analyzer's
        `@SpringBootTest` classes were already moved by `_populate_boot`."""
        names = {f.rsplit(".", 1)[-1] for f in moved_main}
        if not names:
            return []
        users = self._move_users(c, self._java_dirs(c, comp), f"{boot}/src/main/java", set(names))
        if users:
            cls = ", ".join(sorted(names))
            c.followup(f"boot split: {len(users)} class(es) that use the application class {cls} moved with it to "
                       f"{c.boot_rel} ({', '.join(users[:5])}{' …' if len(users) > 5 else ''}) because "
                       f"{c.comp_rel} cannot depend on the boot module — check that they belong there")
        tests = self._move_users(c, [f"{comp}/src/test/java"], f"{boot}/src/test/java",
                                 names | {u.rsplit(".", 1)[-1] for u in users}, extra=BOOT_CONTEXT_TEST_RE)
        if tests:
            res = f"{comp}/src/test/resources"
            for f in self._boot_resource_files(c, res):
                dst = f"{boot}/src/test/resources/{f[len(res) + 1:]}"
                if not c.ws.exists(dst):
                    c.move(f, dst)
            c.note(f"boot split: {len(tests)} test(s) that need the application context moved to {c.boot_rel} "
                   f"({', '.join(tests[:5])}{' …' if len(tests) > 5 else ''})")
        return tests

    def _boot_split_checks(self, c: _Ctx, comp: str, boot: str, moved_main: list[str]) -> None:
        """나눈 뒤 사람이 확인해야 할 점을 인수인계로 남기고 요약 노트를 쓴다.
        - 애플리케이션 클래스 패키지 밖에 있는 source 모듈 패키지. 명시적인 스캔 설정이 있으면 건너뛴다
        - 웹 파일을 파일 경로(``getRealPath``, ``"src/main/webapp"``)로 읽는 소스. 이제 웹 파일은 jar 안에 있다"""
        for fqcn in moved_main:
            pkg = fqcn.rsplit(".", 1)[0] if "." in fqcn else ""
            app = self._locate_class(c, fqcn, [f"{boot}/src/main/java"])
            if not pkg or not app or EXPLICIT_SCAN_RE.search(JAVA_NOISE_RE.sub("", c.ws.read(app))):
                continue
            outside: set[str] = set()
            for f in self._java_files(c, comp):
                m = PACKAGE_RE.search(f.read_text(encoding="utf-8", errors="replace"))
                p = m.group(1) if m else ""
                if p != pkg and not p.startswith(pkg + "."):
                    outside.add(p or "(default package)")
            if outside:
                ps = sorted(outside)
                c.followup(f"boot split: the component scan of {pkg} (the package of {fqcn}) does not reach "
                           f"{len(ps)} package(s) of {c.comp_rel} ({', '.join(ps[:5])}{' …' if len(ps) > 5 else ''}) "
                           "— check how the application registered their beans before the split (it was the same "
                           "scan) and that it still does")
        web_moved = c.front_made or any(n.startswith("boot split: no front module") for n in c.result.notes)
        if web_moved:
            readers: list[str] = []
            for d in (comp, boot):
                for f in self._java_files(c, d):
                    if REAL_PATH_RE.search(f.read_text(encoding="utf-8", errors="replace")):
                        readers.append(c.ws.rel(f))
            if readers:
                where = c.front_rel or c.boot_rel
                c.followup(f"boot split: {len(readers)} source(s) read web files by a file path (getRealPath / "
                           f"src/main/webapp: {', '.join(readers[:3])}{' …' if len(readers) > 3 else ''}); the web "
                           f"files now come from the {where} jar, where no such path exists — read them as classpath "
                           "resources")
        mods = ", ".join(self._layout_modules(c))
        front = (f", static files / JSPs / templates in {c.front_rel}" if c.front_made else "")
        c.note(f"boot split: single-module Spring Boot app split into {mods} (layout.boot_single_module: split) — "
               f"the application class and the Boot configuration in {c.boot_rel}, every other source in "
               f"{c.comp_rel}{front}")

    def _source_roots(self, c: _Ctx, ed: PomEditor) -> list[str]:
        """옮길 최상위 소스 디렉토리 목록을 반환한다.
        ``src``, build의 source / resource 디렉토리, maven-war-plugin의 web root가 대상이다.
        ``${...}``가 들어간 경로, 프로젝트 밖 경로, 절대 경로, target, 회사 모듈 디렉토리는 뺀다."""
        roots = ["src"]
        build = ed.find("build")
        paths: list[str] = []
        if build is not None:
            for name in ("sourceDirectory", "testSourceDirectory", "scriptSourceDirectory"):
                t = ed.text_of(build, name)
                if t:
                    paths.append(t)
            for sec, item in (("resources", "resource"), ("testResources", "testResource")):
                for r in ed.children(ed.child(build, sec), item):
                    t = ed.text_of(r, "directory")
                    if t:
                        paths.append(t)
            # war 플러그인의 warSourceDirectory, webResources도 소스와 함께 옮긴다. front와 comp로는 _populate_front가 나눈다
            paths.extend(w.dir for w in pom_web_dirs(ed.to_string()))
            # WEB-INF/classes로 복사하던 webResources 폴더도 옮긴다. comp 모듈의 빌드가 복사한다
            paths.extend(it.directory for it in classpath_web_resources(ed) if not it.why and not it.in_build)
        for pth in paths:
            pth = re.sub(r"^\$\{(?:project\.)?basedir\}/?", "", pth).strip().strip("/")
            if not pth or "${" in pth or pth.startswith(("..", "/")) or ":" in pth:
                continue
            top = pth.split("/")[0]
            if top not in roots and top not in ("target", c.cfg.layout.module_dir, ".", *self._module_tops(c)):
                roots.append(top)
        return roots

    # ------------------------------------------------------------------ 멀티 모듈: wrap
    def _wrap(self, c: _Ctx, root: PomEditor, mods: list[str], coords: GAV) -> None:
        """``multi_module_policy: wrap``일 때 as-is 모듈은 그대로 두고, jar 모듈에 의존하는 boot 모듈을 하나 추가한다.
        ``layout.module_dir``가 있으면 모듈을 그 아래로 옮긴다. <modules>와 <parent><relativePath>는 다시 계산한다.
        WAR 모듈은 WAR로 두고 boot 모듈이 의존하지 않는다.
        루트의 의존성과 build 플러그인은 남긴다. 모듈이 상속하기 때문이다.

        WAR modules keep building as WARs (S7): no class is taken out of them. Nested `<modules>` and
        `<parent><relativePath>` of moved poms are recomputed (S5)."""
        L = c.cfg.layout
        md = L.module_dir.strip("/")
        boot = c.p(c.boot_rel)
        mapping: dict[str, str] = {}
        for m in mods:
            mn = posixpath.normpath(m)
            if mn.endswith(".xml"):
                mn = posixpath.dirname(mn) or "."
            # module_dir가 빈 값(기본값)이면 as-is 모듈을 제자리에 두고, 값이 있을 때만 그 아래로 옮긴다
            if not md or mn.startswith(md + "/") or not c.ws.exists(c.p(mn)):
                if not c.ws.exists(c.p(mn)):
                    c.note(f"module directory {m} not found; left as declared")
                mapping[m] = m
                continue
            new = f"{md}/{mn}"
            c.move(c.p(mn), c.p(new))
            mapping[m] = new
        old2new = {}
        for o, n in mapping.items():
            on = posixpath.normpath(o)
            on = (posixpath.dirname(on) or ".") if on.endswith(".xml") else on
            if c.p(on) != c.p(n):
                old2new[c.p(on)] = c.p(n)
        self._fix_child_parents(c, old2new)
        module_eds: dict[str, PomEditor] = {}
        war_modules: list[str] = []
        for o, new in mapping.items():
            pom = c.p(new, "pom.xml")
            if not c.ws.exists(pom):
                continue
            ed = PomEditor(c.ws.abs(pom))
            if ed.packaging() == "war":
                war_modules.append(new)
                c.followup(f"WAR module {new} kept as-is (still packaged as a WAR, not a dependency of "
                           f"{c.boot_rel}); embedded deployment needs conversion (move its web layer to a jar "
                           "module or convert it to the boot-jar)")
            # repackage는 boot 모듈에서만 한다. 다른 jar 모듈이 repackage되면 comp 의존성으로 쓸 수 없다
            elif ed.remove_plugin(*BOOT_PLUGIN):
                c.note(f"spring-boot-maven-plugin removed from {new} (repackage happens in {posixpath.basename(c.boot_rel)})")
            self._fix_java(c, ed, top=False)
            asis = posixpath.normpath(posixpath.join(c.base or ".", o))
            asis = (posixpath.dirname(asis) or ".") if asis.endswith(".xml") else asis
            self._relocate_module_system_deps(c, ed, "" if asis == "." else asis, c.p(new))
            c.save(ed)
            module_eds[new] = ed
        c.commit("restructure: wrap as-is modules under module/")

        jar_modules = [n for n, ed in module_eds.items() if ed.packaging() == "jar"]
        main_dirs: list[str] = []
        main_roots = {new: self._java_dirs(c, c.p(new)) for new in module_eds}
        for fqcn in c.profile.source.main_classes:
            f = self._locate_class(c, fqcn, [r for rs in main_roots.values() for r in rs])
            if f:
                for new, rs in main_roots.items():
                    if any(f.startswith(r + "/") for r in rs) and new not in main_dirs:
                        if new in war_modules:
                            c.note(f"@SpringBootApplication {fqcn} stays in WAR module {new}")
                        elif new in jar_modules:
                            main_dirs.append(new)
        if not main_dirs:
            main_dirs = list(jar_modules)
            c.note("no @SpringBootApplication class found in jar modules; boot-jar depends on all jar modules")
        lib_deps = []
        asis_deps = list(root.dependencies())
        for new in main_dirs:
            ed = module_eds[new]
            lib_deps.append(GAV(group_id=ed.group_id() or "${project.groupId}", artifact_id=ed.artifact_id() or new,
                                version=ed.version() or "${project.version}"))
            asis_deps += ed.dependencies()
        moved_main, moved_tests = self._populate_boot(c, [c.p(d) for d in main_dirs], boot)
        final_name = root.text_of(root.find("build"), "finalName") if root.find("build") is not None else None
        self._write_boot(c, coords, boot, lib_deps, asis_deps, moved_main, moved_tests, final_name,
                         [c.p(d) for d in main_dirs], root=root)
        new_modules = [mapping[m] for m in mods] + [c.boot_rel]
        self._rewrite_root(c, root, new_modules, keep_deps=True, keep_build_plugins=True)
        c.note("multi-module wrap: as-is root dependencies/build plugins kept (inherited by the wrapped modules)")
        c.commit("restructure: boot-jar added to wrapped multi-module project")

    def _fix_child_parents(self, c: _Ctx, old2new: dict[str, str]) -> None:
        """옮긴 디렉토리 아래 모든 pom의 <parent><relativePath>와 중첩 <modules>를 새 위치에 맞게 다시 계산한다.
        relativePath는 부모가 프로젝트 밖에 있거나 새 위치의 pom이 같은 부모일 때만 고친다."""
        if not old2new:
            return

        def map_path(p: str) -> str:
            for o, n in old2new.items():
                if p == o or p.startswith(o + "/"):
                    return n + p[len(o):]
            return p

        def unmap_path(p: str) -> str:
            for o, n in old2new.items():
                if p == n or p.startswith(n + "/"):
                    return o + p[len(n):]
            return p

        for pom_new in c.ws.pom_files():
            if not any(pom_new.startswith(n + "/") for n in old2new.values()) or "/src/" in pom_new:
                continue
            ed = PomEditor(c.ws.abs(pom_new))
            new_dir = posixpath.dirname(pom_new) or "."
            old_dir = posixpath.dirname(unmap_path(pom_new)) or "."
            # 중첩 <modules>(예: <module>../shared</module>)가 옮겨진 같은 모듈을 계속 가리키게 한다
            mods = ed.modules()
            if mods:
                fixed = []
                for m in mods:
                    old_t = posixpath.normpath(posixpath.join(old_dir, m))
                    new_t = posixpath.relpath(map_path(old_t), new_dir)
                    fixed.append(new_t if new_t != posixpath.normpath(m) else m)
                if fixed != mods:
                    ed.set_modules(fixed)
                    c.note(f"<modules> of {pom_new} recomputed: {', '.join(fixed)}")
            parent = ed.get_parent()
            rp = ed.parent_relative_path()
            if parent is not None and rp != "":
                current = rp or "../pom.xml"
                old_target = posixpath.normpath(posixpath.join(old_dir, current))
                if not old_target.endswith(".xml"):
                    old_target = posixpath.join(old_target, "pom.xml")
                new_target = map_path(old_target)
                outside = new_target == ".." or new_target.startswith("../")
                ok = False
                if outside:
                    ok = True
                    c.note(f"parent of {pom_new} lives outside the project ({old_target}); relativePath recomputed")
                elif c.ws.exists(new_target):
                    try:
                        ok = PomEditor(c.ws.abs(new_target)).artifact_id() == parent.artifact_id
                    except PomEditError:
                        ok = False
                if ok:
                    new_rp = posixpath.relpath(new_target, new_dir)
                    if new_rp != current:
                        ed.set_parent_relative_path(new_rp)
            c.save(ed)

    # ------------------------------------------------------------------ 멀티 모듈: merge
    @staticmethod
    def _module_dir(m: str) -> str:
        """<module> 값이 가리키는 모듈 디렉토리를 반환한다.
        ``x/pom.xml``이면 그 파일의 디렉토리를 반환한다."""
        mn = posixpath.normpath(m)
        return (posixpath.dirname(mn) or ".") if mn.endswith(".xml") else mn

    def _merge(self, c: _Ctx, root: PomEditor, mods: list[str], coords: GAV) -> None:
        """``multi_module_policy: merge``(기본값)일 때 모든 as-is 모듈과 루트 ``src/``를 comp(back) 모듈 하나로 합친다.
        디렉토리 이름이 boot 모듈 이름인 모듈은 boot 모듈로 남기고 pom만 고친다.
        - 같은 경로 파일이 겹치면 ``layout.merge_collision``을 따른다.
          first-wins는 ``<modules>`` 순서로 먼저 나온 파일을 남긴다. 내용이 다른 복사본은 ``<run dir>/merge-conflicts/``에 저장한다.
          fail은 RestructureError를 던진다
        - META-INF/services, spring.factories, *.imports는 충돌로 보지 않고 양쪽 줄을 합친다
        - 검사와 결정은 첫 이동 전에 모두 끝낸다

        `<packaging>pom</packaging>` sub-modules (BOM / nested aggregator) move nothing: their `<modules>` children
        are merged like any other module and their dependencyManagement / properties are folded into the root pom
        (first wins per g:a / key). Modules resolving outside the project root are skipped (note + follow-up).
        Identical colliding copies are dropped; the merge-conflict copies reach the fix prompt as read-only
        reference.

        An `ear` module merges no sources: its files (application-server descriptors) go to
        `<boot>/src/main/resources/asis-ear/<dir>/`, its dependencies on modules of this project are dropped,
        the others (its lib/ classpath) go to the comp module, `<webModule>` context roots become follow-ups
        (flag `ear-module-dropped`). A dependency on a module of this project is internal whatever its groupId
        spelling (module / parent groupIds, `${...}` or empty). Directories a module references outside itself
        but inside the project (`${basedir}/../../STATIC`) are folded in once and used from there
        (`_plan_outside_dirs`). Standalone `main` classes of merged jar modules get a follow-up per module."""
        L = c.cfg.layout
        comp = c.p(c.comp_rel)
        boot = c.p(c.boot_rel)
        boot_name = L.module_name("boot", c.name)
        collision = c.params.get("merge_collision", L.merge_collision)

        def load(label: str, mdir: str) -> PomEditor:
            pom = c.p(mdir, "pom.xml")
            if not c.ws.exists(pom):
                raise RestructureError(f"merge: module pom {pom} not found")
            ed = PomEditor(c.ws.abs(pom))
            if ed.packaging() != "pom" and ed.modules():
                raise RestructureError(f"merge policy does not support {ed.packaging()} module {label} declaring "
                                       "<modules>")
            return ed

        # 0. pom 패키징 모듈은 자식 모듈로 펼친다. 깊이 우선 선언 순서가 first-wins의 순서가 된다
        flat: list[tuple[str, str, PomEditor]] = []          # (label, module dir, editor)
        pom_mods: list[tuple[str, str, PomEditor]] = []
        order: list[tuple[str, str, PomEditor]] = []         # 두 종류 모두, 깊이 우선 선언 순서

        def visit(label: str, mdir: str, depth: int) -> None:
            if any(mdir == d for _, d, _ in order):
                return
            ed = load(label, mdir)
            entry = (label, mdir, ed)
            order.append(entry)
            if ed.packaging() != "pom":
                flat.append(entry)
                return
            pom_mods.append(entry)
            if depth > 10:
                raise RestructureError(f"merge: module nesting too deep at {label}")
            for sub in ed.modules():
                sub = sub.strip().rstrip("/")
                sdir = posixpath.normpath(posixpath.join(mdir, self._module_dir(sub)))
                if sub.startswith("/") or self._outside(c, sdir):
                    self._skip_outside(c, f"{label}/pom.xml", sub, c.p(sdir))
                    continue
                visit(sdir, sdir, depth + 1)

        for m in mods:
            visit(m, self._module_dir(m), 0)

        # 1. 디렉토리 이름이 boot 모듈 이름인 첫 모듈은 남긴다. 이미 *-boot로 나뉜 프로젝트를 다시 쪼개지 않기 위해서다
        # 같은 이름의 모듈이 또 있으면 comp로 합친다
        kept: tuple[str, str, PomEditor] | None = None
        for entry in flat:
            if posixpath.basename(entry[1]) != boot_name:
                continue
            if kept is None:
                kept = entry
            else:
                c.note(f"module {entry[0]} is also named {boot_name}; merged into {c.comp_rel} "
                       f"(only {kept[0]} is kept as the boot module)")
        merged_jar = [e for e in flat if e is not kept]
        kept_ed = kept[2] if kept is not None else None
        eds = [ed for _, _, ed in merged_jar]
        all_merged = [e for e in order if e is not kept]
        # EAR 모듈의 소스는 합치지 않는다(_drop_ear). Spring Boot는 EAR을 만들지 않는다
        ears = [e for e in merged_jar if e[2].packaging() == "ear"]
        merged_src = [e for e in merged_jar if e[2].packaging() != "ear"]
        module_dirs = {d.split("/")[0] for _, d, _ in [*flat, *pom_mods]}
        sources_of: list[tuple[str, str, list[str]]] = []    # (module dir, label, top-level source dirs)
        root_tops = [t for t in self._source_roots(c, root) if t == "src" or t not in module_dirs]
        if any(c.ws.exists(c.p(t)) for t in root_tops):
            sources_of.append((".", "<root>", root_tops))
        # 루트 <build>의 리소스 디렉토리는 모든 모듈이 상속한다. 그래서 모듈마다 그 디렉토리도 찾는다
        inherited = self._source_roots(c, root)
        for label, mdir, ed in merged_src:
            sources_of.append((mdir, label, list(dict.fromkeys([*self._source_roots(c, ed), *inherited]))))
        self._plan_outside_dirs(c, root, merged_src, sources_of, [*flat, *pom_mods])
        mains = [(label, found) for label, mdir, ed in merged_src if ed.packaging() == "jar"
                 for found in [self._module_mains(c, mdir, ed)] if found]
        c.module_mains.update(f for _, found in mains for f in found)

        # 2. 이동 계획과 충돌 결정을 먼저 끝낸다. fail 정책이면 아무것도 옮기기 전에 중단해야 한다
        plan: list[tuple[str, str]] = []
        seen: dict[str, tuple[str, str]] = {}           # comp 대상 경로 -> (label, as-is 원본)
        conflicts: dict[str, MergeConflict] = {}
        unions: dict[str, list[tuple[str, str]]] = {}   # 줄을 합치는 목록 파일의 comp 대상 경로 -> 원본들
        to_save: list[tuple[str, str]] = []             # (as-is 원본, 실행 폴더 기준 복사 위치)

        def saved_path(label: str, rel: str) -> str:
            return f"merge-conflicts/{'root' if label == '<root>' else label}/{rel}"

        for mdir, label, tops in sources_of:
            for top in tops:
                src_abs = c.ws.abs(c.p(mdir, top))
                if not src_abs.is_dir():
                    continue
                for f in sorted(x for x in src_abs.rglob("*") if x.is_file()):
                    rel = f"{top}/{f.relative_to(src_abs).as_posix()}"
                    dst = f"{comp}/{rel}"
                    src = c.p(mdir, rel)
                    if dst in seen:
                        first_label, first_src = seen[dst]
                        # META-INF/services, spring.factories, *.imports처럼 한 줄에 하나씩 등록하는 파일은 양쪽 줄을 합친다
                        # 한쪽만 남기면 다른 모듈의 등록이 사라진다
                        if UNION_RE.search(rel):
                            unions.setdefault(dst, [(first_label, first_src)]).append((label, src))
                            continue
                        if collision == "fail":
                            raise RestructureError(f"merge collision: {rel} exists in both {first_label} and {label}")
                        mc = conflicts.setdefault(dst, MergeConflict(path=rel, kept_from=first_label, identical=True))
                        mc.dropped_from.append(label)
                        # 내용이 다르면 버려지는 복사본을 merge-conflicts/에 저장한다. 사람과 수정 프롬프트가 참고한다
                        if c.ws.abs(first_src).read_bytes() != f.read_bytes():
                            mc.identical = False
                            mc.saved_copies.append(saved_path(label, rel))
                            to_save.append((src, saved_path(label, rel)))
                            c.collision_from[src] = saved_path(label, rel)
                        else:
                            c.merged_from[src] = dst
                        continue
                    seen[dst] = (label, src)
                    if src != dst:
                        plan.append((src, dst))
        union_texts: dict[str, str] = {}
        for dst, copies in unions.items():
            rel = dst[len(comp) + 1:]
            texts = [c.ws.abs(s_).read_bytes() for _, s_ in copies]
            mc = MergeConflict(path=rel, kept_from=copies[0][0], dropped_from=[lb for lb, _ in copies[1:]])
            c.merged_from.update((s_, dst) for _, s_ in copies[1:])
            if all(t_ == texts[0] for t_ in texts):
                mc.identical = True
            else:
                mc.union = True
                for lb, s_ in copies:
                    mc.saved_copies.append(saved_path(lb, rel))
                    to_save.append((s_, saved_path(lb, rel)))
                union_texts[dst] = self._union_registry(rel, [t_.decode("utf-8", "replace") for t_ in texts])
            conflicts[dst] = mc
        # pom 패키징 모듈의 src/는 합치지 않고 저장만 한다. Maven이 컴파일한 적 없는 코드라 합치면 컴파일 오류만 생긴다
        for _label, mdir, ed in pom_mods:
            if c.ws.abs(c.p(mdir, "src")).is_dir():
                c.followup(f"pom-packaging module {mdir} has a src/ directory Maven never compiled; not merged — "
                           f"left in place at {c.p(mdir, 'src')}/")
        for src, saved in to_save:
            target = c.ws.run_dir / saved
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(c.ws.abs(src), target)
        if conflicts:
            c.result.merge_conflicts.extend(conflicts.values())
            same = [mc.path for mc in conflicts.values() if mc.identical]
            union = [mc.path for mc in conflicts.values() if mc.union]
            diff = [mc.path for mc in conflicts.values() if not mc.identical and not mc.union]
            if same:
                c.note(f"{len(same)} identical duplicate file(s) dropped: {', '.join(same[:5])}"
                       f"{' …' if len(same) > 5 else ''}")
            if union:
                c.note(f"{len(union)} registry file(s) (META-INF/services, spring.factories, *.imports) merged as the "
                       f"union of every module's lines (originals saved under {c.ws.run_dir}/merge-conflicts/): "
                       f"{', '.join(union[:5])}{' …' if len(union) > 5 else ''}")
            if diff:
                c.followup(f"merge conflicts: {len(diff)} file(s) existed in more than one module with different "
                           "content; the copy from the first module in <modules> order was kept, the others are "
                           f"saved under {c.ws.run_dir}/merge-conflicts/ — review: {', '.join(diff[:5])}"
                           f"{' …' if len(diff) > 5 else ''}")

        # 3. 남길 boot 모듈을 boot 모듈 경로(c.boot_rel, 기본 {name}-boot)로 옮긴다
        kept_dir = kept[1] if kept is not None else None
        if kept is not None and kept_dir is not None and c.p(kept_dir) != boot:
            c.move(c.p(kept_dir), boot)
            self._fix_child_parents(c, {c.p(kept_dir): boot})
            kept_ed = PomEditor(c.ws.abs(f"{boot}/pom.xml"))

        # 4. 나머지 소스를 comp로 옮긴다
        for src, dst in plan:
            c.move(src, dst)
        for dst, text in union_texts.items():
            c.write(dst, text, generated=False)
        for mdir, _label, tops in sources_of:
            for top in tops:
                # 분석 결과의 as-is 경로(web.xml 등)를 new_location으로 찾을 수 있도록 디렉토리 이동도 기록한다
                c.moves.append((c.p(mdir, top), f"{comp}/{top}"))
        # 모듈 밖에 있다가 comp로 합친 디렉토리는 이제 비었다. 빈 디렉토리를 지운다
        for tgt, rel in c.relocated.items():
            if tgt == rel and c.ws.abs(c.p(tgt)).is_dir():
                self._prune_empty_dirs(c, c.p(tgt))
                if not c.ws.abs(c.p(tgt)).exists():
                    self._prune_empty_parents(c, c.p(tgt))
        merged_internal, internal = self._internal_keys(c, root, coords, [ed for _, _, ed in all_merged], kept_ed)
        ear_roots: list[tuple[str, str, str, bool]] = []    # (EAR label, 웹 모듈, context root, 명시 여부)
        for label, mdir, ed in ears:
            ear_roots += self._drop_ear(c, label, mdir, ed, boot, internal,
                                        [d for _, d, _ in order if d != mdir])
        packaging = "war" if any(ed.packaging() == "war" for ed in [*eds, *([kept_ed] if kept_ed else [])]) \
            else root.packaging()
        # as-is WAR 모듈의 배포 이름. finalName이 없으면 artifactId-version이다
        war_ed = next((ed for ed in [*eds, *([kept_ed] if kept_ed else [])] if ed.packaging() == "war"), None)
        if war_ed is not None:
            fn = war_ed.text_of(war_ed.find("build"), "finalName") if war_ed.find("build") is not None else None
            ver = war_ed.effective_version()
            c.asis_war_name = fn or (f"{war_ed.artifact_id()}-{ver}" if ver else war_ed.artifact_id())
        # front를 comp pom보다 먼저 처리한다. comp pom은 웹 리소스를 뺀 상태로 쓰고,
        # boot를 WAR로 만들지(JSP가 있는지)도 front에서 정해진다
        self._populate_front(c, comp, boot, coords, [root, *(ed for _, _, ed in all_merged)])
        self._plan_overlays(c, [root, *(ed for _, _, ed in all_merged if ed.packaging() != "ear"),
                                *([kept_ed] if kept_ed is not None else [])], internal)
        asis_deps = [d for d in root.dependencies() + [d for _, _, ed in all_merged for d in ed.dependencies()]
                     if d.key not in internal]
        self._write_comp_pom(c, [root, *(ed for _, _, ed in all_merged)], coords, comp, packaging, exclude=internal,
                             copy_props_from=eds)
        self._clear_merged_dirs(c, all_merged, comp, boot)
        # 합친 모듈의 main 클래스 중 소스가 comp에 들어온 것만 모듈별 후속 작업으로 알린다
        c.module_mains = {f for _, found in mains for f in found if self._java_file(c, f, [comp])}
        c.result.merged_modules = [label for label, _, ed in all_merged if ed.packaging() != "ear"]
        c.commit("restructure: merge as-is modules into comp-jar")

        # 5. boot 모듈 pom. 남긴 as-is 모듈이면 _keep_boot로 고치고, 아니면 _write_boot로 새로 만든다
        lib = GAV(group_id="${project.groupId}", artifact_id=coords.artifact_id + L.comp_artifact_suffix,
                  version="${project.version}")
        if kept_ed is not None and kept is not None and kept_dir is not None:
            parent = kept_ed.get_parent()
            # 역할 부모를 쓰지 않는데 남긴 boot 모듈의 부모가 합쳐져 사라진 pom 모듈이면 빌드가 실패한다
            # 그래서 루트 pom을 부모로 다시 지정한다
            if not self._role(c) and parent is not None and any(parent.artifact_id == ed.artifact_id()
                                                                 for _, _, ed in pom_mods):
                kept_ed.set_parent(GAV(group_id=coords.group_id, artifact_id=coords.artifact_id,
                                       version=coords.version), posixpath.relpath(c.p("pom.xml"), boot))
                c.note(f"kept boot module {kept[0]} inherited the merged pom module {parent.artifact_id}; parent "
                       f"re-pointed to the root pom {coords.artifact_id}")
            inherits_root = parent is not None and (
                parent.artifact_id in (coords.artifact_id, c.root_aid_old)
                or any(parent.artifact_id == ed.artifact_id() for _, _, ed in pom_mods))
            self._keep_boot(c, kept_ed, kept[0], kept_dir, boot, comp, coords, lib, merged_internal,
                            root=root if inherits_root else None)
            self._shadowed_boot_resources(c, comp, boot)
            # 남긴 boot 모듈에는 Application을 만들지 않는다. 남기거나 모듈 밖에 있는 main 클래스는 여기서 알린다
            self._main_class_followups(c, boot, [comp], kept_sentence=False)
        else:
            moved_main, moved_tests = self._populate_boot(c, [comp], boot)
            final_name = root.text_of(root.find("build"), "finalName") if root.find("build") is not None else None
            self._write_boot(c, coords, boot, [lib, *self._front_lib(c, coords)], asis_deps, moved_main,
                             moved_tests, final_name, [comp], root=root, exclude=merged_internal)
        role = self._role(c)
        comp_ed = PomEditor(c.ws.abs(f"{comp}/pom.xml")) if role else None
        self._fold_management(c, root, all_merged, merged_internal, target=comp_ed)
        if comp_ed is not None:
            c.save(comp_ed)
        self._rewrite_root(c, root, self._layout_modules(c), keep_deps=False, keep_build_plugins=False,
                           aggregator=role)
        c.ear_roots = bool(ear_roots)
        self._packaging_followups(c, packaging)
        self._ear_followups(c, ear_roots)
        kind = "WAR" if c.boot_war else "jar"
        for label, found in mains:
            found = [f for f in found if f in c.module_mains]
            if not found:
                continue
            c.followup(f"module {label} had main class{'es' if len(found) > 1 else ''} {', '.join(found)} (a standalone "
                       f"batch?): merged into {c.comp_rel} — run it from the boot {kind}'s classpath or keep it as its "
                       "own module")
        c.commit("restructure: comp-jar / boot-jar layout (merged)")

    def _clear_merged_dirs(self, c: _Ctx, all_merged: list[tuple[str, str, PomEditor]], comp: str,
                           boot: str) -> None:
        """합친 모듈 폴더에서 재구성이 사유를 댈 수 있는 파일만 지운다.
        - 모듈 pom은 comp pom에 합쳤으니 지운다
        - 모듈 폴더 바로 아래의 빌드, IDE 부산물은 지우고 기록한다
        - 나머지는 그 자리에 둔다. 어느 aggregator도 나열하지 않은 pom이 있는 하위 폴더도 통째로 남는다
        남긴 파일은 최상위 폴더마다 인수인계 한 줄과 플래그 ``files-left-in-place``로 알린다.

        A module folder that holds a generated module (comp / boot / front) loses only its pom, as before. Empty
        folders the moves left behind are pruned. Files left are recorded in `c.left_in_place` (the journal event
        `restructure_files` lists them); later steps skip the poms among them (`_project_poms`)."""
        keep_out = [x for x in (comp, boot, c.p(c.front_rel) if c.front_rel else None) if x]
        cleared: list[tuple[str, str, PomEditor]] = []
        # 같은 내용이 comp에 이미 있는 중복 파일과 줄을 합친 등록 파일은 지운다. 내용은 comp에 있다
        # 충돌에서 진 복사본도 지운다. 실행 폴더의 merge-conflicts/에 보관했고 후속 작업이 이름을 댄다
        for src_ in sorted({*c.merged_from, *c.collision_from}):
            if c.ws.abs(src_).is_file():
                c.ws.delete(src_)
        for label, mdir_, ed in all_merged:
            mdir = c.p(mdir_)
            if mdir == comp or not c.ws.abs(mdir).is_dir():
                continue
            pom = f"{mdir}/pom.xml"
            if c.ws.exists(pom):
                c.merged_from[pom] = f"{comp}/pom.xml"
                c.ws.delete(pom)
            if any(x == mdir or x.startswith(mdir + "/") or mdir in (".", "") for x in keep_out):
                # as-is 모듈 폴더 안에 회사 모듈이 생겼으면 pom만 지운다. 방금 합친 파일을 지우지 않기 위해서다
                if ed.packaging() != "ear":
                    c.note(f"merged module {label} into {c.comp_rel} (module pom removed; the folder holds the "
                           "generated modules)")
                continue
            for child in sorted(c.ws.abs(mdir).iterdir()):
                name = child.name
                is_dir = child.is_dir() and not child.is_symlink()
                if is_dir and name == SETTINGS_DIR:
                    # IDE 설정 폴더는 IDE가 쓰는 파일만 지운다. 다른 파일이 있으면 폴더와 함께 남는다
                    for f in sorted(child.iterdir()):
                        if (f.is_file() or f.is_symlink()) and is_byproduct(f"{SETTINGS_DIR}/{f.name}"):
                            c.byproducts_removed.add(c.ws.rel(f))
                            c.ws.delete(c.ws.rel(f))
                    continue
                if not (name in BYPRODUCT_DIRS if is_dir else is_byproduct(name)):
                    continue
                rel = c.ws.rel(child)
                if is_dir:
                    c.byproducts_removed.update(c.ws.rel(f) for f in child.rglob("*")
                                                if f.is_file() or f.is_symlink())
                else:
                    c.byproducts_removed.add(rel)
                c.ws.delete(rel)
            cleared.append((label, mdir, ed))
        for _label, mdir, _ed in sorted(cleared, key=lambda e: len(e[1]), reverse=True):
            self._prune_empty_dirs(c, mdir)
            if not c.ws.abs(mdir).exists():
                self._prune_empty_parents(c, mdir)
        left: list[str] = []
        for _label, mdir, _ed in cleared:
            base = c.ws.abs(mdir)
            if base.is_dir():
                left += [c.ws.rel(f) for f in base.rglob("*") if (f.is_file() or f.is_symlink())
                         and ".git" not in f.relative_to(base).parts]
        left = sorted(set(left))
        c.left_in_place = left
        c.result.left_in_place = list(left)
        # 이후 단계가 이 파일들을 애플리케이션이나 빌드의 일부로 보지 않게 작업 공간에 알린다
        if hasattr(c.ws, "set_outside_build"):
            c.ws.set_outside_build([*getattr(c.ws, "outside_build", ()), *left])
        for label, mdir, ed in cleared:
            if ed.packaging() == "ear":
                continue
            n = sum(1 for f in left if f.startswith(mdir + "/"))
            c.note(f"merged module {label} into {c.comp_rel} "
                   + (f"({n} file{'s' if n != 1 else ''} left in its folder)" if n else "(module directory removed)"))
        self._left_followups(c, left)

    def _left_followups(self, c: _Ctx, left: list[str]) -> None:
        """이관한 빌드에 넣지 않고 원래 폴더에 남겨 둔 파일을 담당 팀에 알린다. 최상위 폴더마다 인수인계 한 줄이다.
        자동 변환이 이미 고친 파일이 있으면 그 수도 쓴다. 남긴 파일이 없으면 아무것도 하지 않는다."""
        if not left:
            return
        by_top: dict[str, list[str]] = {}
        for f in left:
            rel = f[len(c.base) + 1:] if c.base and f.startswith(c.base + "/") else f
            by_top.setdefault(c.p(rel.split("/")[0]), []).append(f)

        def rank(f: str) -> tuple[int, str]:
            name = posixpath.basename(f)
            return (0 if name == "pom.xml" else 1 if name.endswith(".java") else 2, f)

        changed = self._changed_before_step(c, left)
        for top, files in sorted(by_top.items()):
            shown = ", ".join(sorted(files, key=rank)[:3])
            n = len(files)
            m = sum(1 for f in files if f in changed)
            c.followup(f"{LEFT_IN_PLACE_PREFIX}{top}, outside the migrated build: {n} file{'s' if n != 1 else ''}, "
                       f"e.g. {shown}{' …' if n > 3 else ''}"
                       + (f"; the automatic conversion had already changed {m} of them" if m else ""))
        if LEFT_IN_PLACE_FLAG not in c.result.flags:
            c.result.flags.append(LEFT_IN_PLACE_FLAG)

    @staticmethod
    def _changed_before_step(c: _Ctx, paths: list[str]) -> set[str]:
        """``paths`` 가운데 재구성 전에 접수와 자동 변환이 이미 고친 파일을 반환한다.
        첫 커밋(올린 그대로의 프로젝트)과 이 단계의 시작 커밋을 비교한다. 남겨 둔 파일도 올린 그대로는 아니라고 알릴 때 쓴다.
        그런 파일이 없거나, 시작 커밋을 모르거나, git이 실패하면 빈 집합이다.

        The commits between are the intake's and the recipe run's ("the automatic conversion")."""
        if not paths or not c.start_commit:
            return set()
        try:
            roots = c.ws._git("rev-list", "--max-parents=0", c.start_commit, check=False).stdout.split()
            if not roots:
                return set()
            out = c.ws._git("-c", "core.quotepath=off", "diff", "--name-only", "-z", "--no-renames", roots[-1],
                            c.start_commit, check=False).stdout
        except (GitError, OSError) as e:
            log.debug("restructure: changes before the step not read: %s", e)
            return set()
        return {x for x in (out or "").split("\0") if x} & set(paths)

    def _java_file(self, c: _Ctx, fqcn: str, dirs: list[str]) -> str | None:
        """FQCN의 소스 파일을 ``dirs`` 아래에서 찾아 워크스페이스 기준 경로를 반환한다. 없으면 None을 반환한다."""
        tail = fqcn.replace(".", "/") + ".java"
        name = posixpath.basename(tail)
        for d in dirs:
            base = c.ws.abs(d)
            if not base.is_dir():
                continue
            for f in sorted(base.rglob(name)):
                rel = c.ws.rel(f)
                if (rel == tail or rel.endswith("/" + tail)) and ".git" not in f.parts \
                        and not is_build_output_path(rel, c.ws.root):
                    return rel
        return None

    @staticmethod
    def _internal_keys(c: _Ctx, root: PomEditor, coords: GAV, merged: list[PomEditor],
                       kept: PomEditor | None) -> tuple[set[str], set[str]]:
        """합쳐진 모듈을 가리키는 g:a 키 집합 두 개(merged_internal, internal)를 반환한다.
        internal에는 남긴 boot 모듈도 들어간다.
        이 모듈들은 comp 안으로 들어왔으니 의존성에서 빼야 한다. 남겨 두면 저장소에서 찾다가 빌드가 실패한다.

        groupIds tried: the root's, `${project.groupId}`, every module's own and its parent's (a module
        without `<groupId>` inherits it). On top, every dependency of the root / module poms (managed or not)
        whose artifactId is a module artifactId and whose groupId is empty or a `${...}` expression."""
        eds = [*merged, *([kept] if kept is not None else [])]
        groups = {coords.group_id, "${project.groupId}"} | {ed.group_id() for ed in eds if ed.group_id()}
        for ed in eds:
            parent = ed.get_parent()
            if parent is not None and parent.group_id:
                groups.add(parent.group_id)
        merged_aids = {a for a in (ed.artifact_id() for ed in merged) if a}
        kept_aid = kept.artifact_id() if kept is not None else None
        merged_internal = {f"{g}:{a}" for g in groups for a in merged_aids}
        internal = merged_internal | ({f"{g}:{kept_aid}" for g in groups} if kept_aid else set())
        for ed in [root, *eds]:
            for managed in (False, True):
                for el in ed.dependency_elements(managed):
                    g = ed.gav_of(el)
                    # groupId가 빈 값이나 ${...}일 때만 artifactId로 확인한다. 리터럴 groupId는 위 groups로 이미 판단했다
                    if g.group_id and "${" not in g.group_id:
                        continue
                    if g.artifact_id in merged_aids:
                        merged_internal.add(g.key)
                        internal.add(g.key)
                    elif kept_aid and g.artifact_id == kept_aid:
                        internal.add(g.key)
        return merged_internal, internal

    # ------------------------------------------------------------------ EAR 모듈
    def _drop_ear(self, c: _Ctx, label: str, mdir: str, ed: PomEditor, boot: str, internal: set[str],
                  other_dirs: list[str]) -> list[tuple[str, str, str, bool]]:
        """EAR 모듈은 합치지 않고 정리한다. Spring Boot는 EAR을 만들지 않기 때문이다.
        - pom과 target을 뺀 파일(애플리케이션 서버 설정)은 참고용으로 ``<boot>/src/main/resources/asis-ear/<dir>/``에 둔다
        - 이 프로젝트 모듈에 대한 의존성과 외부 WAR 의존성은 버린다. 나머지 라이브러리는 comp 모듈이 가져간다
        웹 모듈의 context root 목록을 반환한다. ``_ear_followups``가 이 목록을 쓴다.

        The other dependencies reach the comp module through `_write_comp_pom` (the EAR's lib/ was the shared
        runtime classpath). Returned tuples: (label, web module, context root, explicit)."""
        roots = self._ear_context_roots(c, label, mdir, ed)
        name = posixpath.basename(mdir) or label.replace("/", "_")
        stash = f"{boot}/src/main/resources/{EAR_STASH}/{name}"
        if c.ws.exists(stash):
            stash = f"{boot}/src/main/resources/{EAR_STASH}/{mdir.replace('/', '_')}"
        base = c.ws.abs(c.p(mdir))
        # EAR 디렉토리 안의 다른 모듈은 보관 폴더로 옮기지 않는다. 그 모듈은 따로 합쳐진다
        nested = [d for d in other_dirs if d.startswith(mdir + "/") or mdir in (".", "")]
        moved: list[str] = []
        if base.is_dir():
            # pom이 있는 하위 폴더는 어느 aggregator도 나열하지 않은 모듈이다. 보관 폴더로 옮기지 않고 그대로 둔다
            own_poms = {posixpath.dirname(x.relative_to(base).as_posix()) for x in base.rglob("pom.xml")
                        if x.is_file() and x.parent != base}
            for f in sorted(x for x in base.rglob("*") if x.is_file()):
                rel = f.relative_to(base).as_posix()
                if any(rel.startswith(d + "/") for d in own_poms):
                    continue
                # pom은 comp pom에 합치고, 빌드와 IDE 부산물은 모듈 폴더를 정리할 때 지운다
                if rel == "pom.xml" or is_byproduct(rel):
                    continue
                if any(c.p(mdir, rel).startswith(c.p(d) + "/") for d in nested):
                    continue
                c.move(c.p(mdir, rel), f"{stash}/{rel}")
                moved.append(rel)
        deps = ed.dependencies()
        dropped = [g.key for g in deps if g.key in internal]
        drop = set(c.cfg.artifacts.remove_when_present) | {s.key for s in c.cfg.artifacts.mandatory}
        web_ext = [g for g in deps if g.key not in internal and (g.type or "") == "war"]
        libs = [g.key for g in deps if g.key not in internal and (g.type or "") != "war" and g.key not in drop]
        gav = f"{ed.effective_group_id() or '?'}:{ed.artifact_id() or '?'}"
        c.note(f"EAR module {label} ({gav}) dropped: Spring Boot builds no EAR — "
               + (f"{len(moved)} file(s) (application-server descriptors) kept for reference under {stash}/ (not read "
                  "by Spring Boot); " if moved else "no files besides its pom; ")
               + f"dependencies on modules of this project dropped ({', '.join(dropped) or 'none'}); "
               + (f"{len(libs)} library dependenc{'y' if len(libs) == 1 else 'ies'} (the EAR's shared lib/ classpath) "
                  f"moved to {c.comp_rel} ({', '.join(libs[:5])}{' …' if len(libs) > 5 else ''})" if libs
                  else "no library dependencies")
               + ("; maven-ear-plugin not carried" if ed.find_plugins(*EAR_PLUGIN, where="all") else "")
               + "; module directory removed")
        for g in web_ext:
            c.followup(f"EAR module {label} also packaged the web module {g.coordinates}, which is not part of this "
                       "project: not carried — deploy it separately (it is no dependency of any generated module)")
        try:
            c.ws.journal({"event": "ear_module_dropped", "module": label, "artifact": gav, "stash": stash,
                          "files": len(moved), "internal_dropped": dropped, "libraries": libs,
                          "context_roots": [{"web_module": w, "context_root": r} for _, w, r, _ in roots]})
        except (OSError, AttributeError) as e:  # pragma: no cover - journal unavailable
            log.debug("journal ear_module_dropped skipped: %s", e)
        if "ear-module-dropped" not in c.result.flags:
            c.result.flags.append("ear-module-dropped")
        return roots

    def _ear_context_roots(self, c: _Ctx, label: str, mdir: str,
                           ed: PomEditor) -> list[tuple[str, str, str, bool]]:
        """EAR의 웹 모듈마다 context root를 찾는다.
        maven-ear-plugin의 <webModule><contextRoot>, application.xml의 <web-uri> / <context-root> 순으로 본다.
        둘 다 없는 WAR 의존성은 maven-ear-plugin 기본값 ``/<artifactId>``를 쓰고 explicit=False로 둔다.

        Plugins are searched in build plugins, then pluginManagement; application.xml is
        src/main/application/META-INF/application.xml."""
        out: list[tuple[str, str, str, bool]] = []
        seen: set[str] = set()
        for p in ed.find_plugins(*EAR_PLUGIN, where="all"):
            for wm in ed.children(ed.child(ed.child(p, "configuration"), "modules"), "webModule"):
                aid = ed.text_of(wm, "artifactId") or "?"
                root_ = ed.text_of(wm, "contextRoot")
                if root_ is not None and aid not in seen:
                    seen.add(aid)
                    out.append((label, aid, root_ or "/", True))
        app = c.ws.abs(c.p(mdir, "src/main/application/META-INF/application.xml"))
        if app.is_file():
            for uri, root_ in APPLICATION_XML_WEB_RE.findall(app.read_text(encoding="utf-8", errors="replace")):
                aid = posixpath.splitext(posixpath.basename(uri.strip()))[0]
                matches = [g.artifact_id for g in ed.dependencies() if (g.type or "") == "war"
                           and aid.startswith(g.artifact_id)]
                aid = matches[0] if matches else aid
                if aid not in seen:
                    seen.add(aid)
                    out.append((label, aid, root_ or "/", True))
        for g in ed.dependencies():
            if (g.type or "") == "war" and g.artifact_id not in seen:
                seen.add(g.artifact_id)
                out.append((label, g.artifact_id, f"/{g.artifact_id}", False))
        return out

    def _ear_followups(self, c: _Ctx, roots: list[tuple[str, str, str, bool]]) -> None:
        """as-is URL이 바뀌지 않도록 context root마다 후속 작업을 남긴다.
        ``server.servlet.context-path``를 맞추라고 안내한다. boot가 WAR면 외부 Tomcat에 ``<root>.war``로 배포하는 방법도 알려 준다."""
        for label, web, root_, explicit in roots:
            cr = "/" + root_.strip().strip("/") if root_.strip().strip("/") else "/"
            how = "" if explicit else " (the maven-ear-plugin default)"
            if c.boot_war:
                war = cr.strip("/").replace("/", "#") or "ROOT"
                c.followup(f"EAR {label} deployed {web} at context root {cr}{how}: run {c.boot_rel} as an executable WAR "
                           f"(java -jar, embedded Tomcat) with server.servlet.context-path={cr}, or deploy it as {war}.war on an "
                           "external Tomcat")
            else:
                c.followup(f"EAR {label} deployed {web} at context root {cr}{how}: set "
                           f"server.servlet.context-path={cr} for {c.boot_rel} (embedded Tomcat) so the URLs stay the "
                           "same")

    def _strip_ear_plugin(self, c: _Ctx, ed: PomEditor) -> None:
        """생성한 pom에서 maven-ear-plugin을 지운다. EAR 모듈은 더 이상 없다."""
        if ed.find_plugins(*EAR_PLUGIN, where="all") and ed.remove_plugin(*EAR_PLUGIN):
            c.note(f"maven-ear-plugin dropped from {c.ws.rel(ed.path)} (the EAR module was not carried)")

    # ------------------------------------------------------------------ WAR overlay
    def _plan_overlays(self, c: _Ctx, sources: list[PomEditor], exclude: set[str]) -> None:
        """외부 ``<type>war</type>`` 의존성(maven-war-plugin overlay)을 어디로 옮길지 정한다.
        - boot가 WAR이거나 ``layout.jsp_boot_packaging: war``면 boot를 WAR로 만들고 overlay를 그쪽으로 옮긴다
        - 아니면 옮기지 않고 후속 작업으로 남긴다
        - overlay WAR를 사내 Nexus에 올리라는 후속 작업은 항상 남긴다

        jar modules never get these dependencies (`_write_comp_pom` skips them). The as-is `<overlays>`
        configuration goes with them (`_apply_overlays`, flag `war-overlay-moved`)."""
        drop = set(c.cfg.artifacts.remove_when_present) | set(exclude)
        seen: set[str] = set()
        managed = {s_.gav_of(el).key: s_.resolve(s_.gav_of(el).version) for s_ in reversed(sources)
                   for el in s_.dependency_elements(True) if s_.gav_of(el).version}
        for src in sources:
            for el in src.dependency_elements(False):
                g = src.gav_of(el)
                if (g.type or "") != "war" or g.key in drop or g.key in seen:
                    continue
                seen.add(g.key)
                v = src.resolve(g.version) if g.version else managed.get(g.key)
                if v and "${" not in v:
                    g = GAV(group_id=g.group_id, artifact_id=g.artifact_id, version=v, type=g.type,
                            classifier=g.classifier, scope=g.scope)
                c.war_overlays.append((c.ws.rel(src.path), g))
            if c.overlay_conf is None:
                for p in src.find_plugins(*WAR_PLUGIN, where="all"):
                    ov = src.child(src.child(p, "configuration"), "overlays")
                    if ov is not None:
                        c.overlay_conf = ov
                        break
        if not c.war_overlays:
            return
        # overlay는 웹 콘텐츠라 WAR에만 담을 수 있다. boot가 이미 WAR이거나 jsp_boot_packaging이 war면
        # overlay를 옮기고 boot를 WAR로 만든다. jsp_boot_packaging이 jar면 옮기지 않고 후속 작업만 남긴다
        c.overlay_carry = c.boot_war or c.cfg.layout.jsp_boot_packaging == "war"
        c.boot_war = c.boot_war or c.overlay_carry
        for pom, g in c.war_overlays:
            if c.overlay_carry:
                c.note(f"WAR overlay {g.coordinates} ({pom}) moved to {c.boot_rel} (an executable WAR — java -jar, an "
                       "external Tomcat works too: the overlay carries web content)"
                       + ("; maven-war-plugin <overlays> copied" if c.overlay_conf is not None else ""))
            else:
                c.followup(f"WAR overlay {g.coordinates} ({pom}) not carried: {c.boot_rel} is an executable jar "
                           f"(layout.jsp_boot_packaging: jar) — copy the overlay's web content into "
                           f"{c.front_rel or c.comp_rel} or set layout.jsp_boot_packaging: war")
            c.followup(f"WAR overlay {g.coordinates} must be resolvable from the configured repositories: install it "
                       "into the company Nexus (build.settings_file mirror) — it is not on Maven Central")
        if c.overlay_carry and "war-overlay-moved" not in c.result.flags:
            c.result.flags.append("war-overlay-moved")

    def _apply_overlays(self, c: _Ctx, ed: PomEditor) -> None:
        """boot WAR pom에 overlay 의존성(type war, scope 유지)과 as-is <overlays> 블록을 넣는다.
        maven-war-plugin을 새로 넣을 때 버전은 쓰지 않는다. 부모나 Maven 기본값을 따른다.

        `_strip_war_web_config` keeps `<overlays>`."""
        if not c.overlay_carry:
            return
        for _pom, g in c.war_overlays:
            if not ed.has_dependency(g.group_id, g.artifact_id):
                ed.add_dependency(GAV(group_id=g.group_id, artifact_id=g.artifact_id, version=g.version, type="war",
                                      classifier=g.classifier, scope=g.scope))
        if c.overlay_conf is None:
            return
        plugins = ed.find_plugins(*WAR_PLUGIN, where="build")
        if not plugins:
            ed.add_plugin(PluginInfo(group_id=WAR_PLUGIN[0], artifact_id=WAR_PLUGIN[1]))
            plugins = ed.find_plugins(*WAR_PLUGIN, where="build")
        p = plugins[0]
        conf = ed.child(p, "configuration")
        if conf is None:
            conf = ed._build_value(p, "configuration", None)
            p.remove(conf)
            ed._append(p, conf)
        if ed.child(conf, "overlays") is None:
            ed.copy_into(conf, c.overlay_conf)
            ed.reindent(p)

    # ------------------------------------------------------------------ 모듈 밖 디렉토리
    @staticmethod
    def _climbing_dirs(ed: PomEditor) -> list[str]:
        """pom이 자기 디렉토리 밖(``../``)으로 가리키는 디렉토리 목록을 반환한다.
        web root(warSourceDirectory, webResources), source 디렉토리, resources, testResources를 본다."""
        text = ed.to_string()
        out = [w.dir for w in pom_web_dirs(text, allow_parent=True)] + pom_build_dirs(text, allow_parent=True)
        out += [it.directory for it in classpath_web_resources(ed) if not it.why and not it.in_build]
        build = ed.find("build")
        if build is not None:
            d = clean_pom_dir(ed.text_of(build, "testSourceDirectory"), allow_parent=True)
            if d:
                out.append(d)
            for r in ed.children(ed.child(build, "testResources"), "testResource"):
                d = clean_pom_dir(ed.text_of(r, "directory"), allow_parent=True)
                if d:
                    out.append(d)
        return [d for d in dict.fromkeys(out) if d.startswith("../")]

    @staticmethod
    def _ed_dir(c: _Ctx, ed: PomEditor) -> str:
        """as-is pom이 있는 디렉토리를 프로젝트 루트(c.base) 기준 상대 경로로 반환한다."""
        d = posixpath.dirname(c.ws.rel(ed.path)) or "."
        if c.base:
            d = posixpath.relpath(d, c.base)
        return d

    def _comp_dir(self, c: _Ctx, ed: PomEditor, d: str | None) -> str | None:
        """모듈 기준 pom 디렉토리를 comp 모듈 기준 경로로 바꾼다.
        모듈 안 경로는 같은 상대 경로로 옮겨졌다. 그래서 그대로 반환한다.
        ``../`` 경로는 ``c.relocated``로 바꾼다. 옮기지 않은 경로면 None을 반환한다."""
        if not d or not d.startswith("../"):
            return d
        tgt = posixpath.normpath(posixpath.join(self._ed_dir(c, ed), d))
        for t in sorted(c.relocated, key=len, reverse=True):
            if tgt == t or tgt.startswith(t + "/"):
                return posixpath.normpath(c.relocated[t] + tgt[len(t):])
        return None

    def _plan_outside_dirs(self, c: _Ctx, root: PomEditor, merged_src: list[tuple[str, str, PomEditor]],
                           sources_of: list[tuple[str, str, list[str]]],
                           modules: list[tuple[str, str, PomEditor]]) -> None:
        """합쳐질 모듈이 자기 밖을 가리키는 디렉토리(``${basedir}/../../STATIC`` 등)를 옮길 계획을 세운다.
        프로젝트 안의 디렉토리만 comp 모듈의 같은 상대 경로로 한 번 옮긴다.
        - 옮긴 위치는 ``c.relocated``에 기록한다. front의 web root와 comp pom 경로를 고칠 때 쓴다
        - 다른 합쳐질 모듈 안에 있는 디렉토리는 그 모듈과 함께 옮긴다
        - 프로젝트 밖, 루트 자체, 합치지 않는 모듈과 겹치는 디렉토리는 옮기지 않고 노트만 남긴다"""
        comp = c.comp_rel
        owners = {d: label for label, d, _ in merged_src}
        others = [d for _, d, _ in modules if d not in owners]
        all_dirs = [d for _, d, _ in modules]
        root_entry = next((e for e in sources_of if e[1] == "<root>"), None)
        found: list[tuple[str, str, str]] = []
        for label, mdir, ed in [("<root>", ".", root), *merged_src]:
            for raw in self._climbing_dirs(ed):
                tgt = posixpath.normpath(posixpath.join(mdir, raw))
                where = "the root pom" if label == "<root>" else f"module {label}"
                if tgt in (".", ""):
                    c.note(f"directory {raw} of {where} is the project root itself; not moved")
                    continue
                if self._outside(c, tgt):
                    c.note(f"directory {raw} of {where} resolves outside the project root ({c.p(tgt)}); not moved "
                           "(nothing outside the project is read or changed)")
                    continue
                found.append((label, raw, tgt))
        for label, raw, tgt in sorted(found, key=lambda x: (len(x[2]), x[2])):
            if any(tgt == t or tgt.startswith(t + "/") for t in c.relocated):
                continue
            if any(d.startswith(tgt + "/") for d in all_dirs) or any(tgt == d or tgt.startswith(d + "/")
                                                                    for d in others):
                c.note(f"directory {raw} of module {label} ({c.p(tgt)}) holds or belongs to another module that is "
                       "not merged; not moved")
                continue
            owner = next((d for d in sorted(owners, key=len, reverse=True)
                          if d not in (".", "") and (tgt == d or tgt.startswith(d + "/"))), None)
            if owner is not None:
                rel = posixpath.relpath(tgt, owner)
                if rel == ".":
                    continue
                entry = next(e for e in sources_of if e[0] == owner)
                if rel.split("/")[0] not in entry[2]:
                    entry[2].append(rel.split("/")[0])
                c.relocated[tgt] = rel
                c.note(f"directory {raw} of module {label} lies in module {owners[owner]} ({c.p(tgt)}): used as "
                       f"{comp}/{rel}")
                continue
            if root_entry is not None and tgt.split("/")[0] in root_entry[2]:
                c.relocated[tgt] = tgt
                c.note(f"directory {raw} of module {label} ({c.p(tgt)}) moves with the root sources: used as "
                       f"{comp}/{tgt}")
                continue
            sources_of.append((".", label, [tgt]))
            c.relocated[tgt] = tgt
            c.note(f"directory {raw} of module {label} lies outside the module but inside the project ({c.p(tgt)}): "
                   f"moved to {comp}/{tgt} and used from there")

    def _module_mains(self, c: _Ctx, mdir: str, ed: PomEditor) -> list[str]:
        """모듈의 main 소스에서 ``main(String...)``이 있고 Boot 앱이 아닌 클래스의 FQCN 목록을 반환한다.
        합친 뒤에는 이런 클래스(배치 등)를 따로 실행하기 어렵다. 그래서 호출하는 쪽이 후속 작업으로 알린다."""
        roots = ["src/main/java"]
        build = ed.find("build")
        sd = clean_pom_dir(ed.text_of(build, "sourceDirectory")) if build is not None else None
        if sd:
            roots.insert(0, sd)
        out: list[str] = []
        for r in dict.fromkeys(roots):
            base = c.ws.abs(c.p(mdir, r))
            if not base.is_dir():
                continue
            for f in sorted(base.rglob("*.java")):
                text = strip_comments(f.read_text(encoding="utf-8", errors="replace"))
                if not MAIN_METHOD_RE.search(text) or BOOT_APP_RE.search(text):
                    continue
                m = PACKAGE_RE.search(text)
                fq = f"{m.group(1)}.{f.stem}" if m else f.stem
                if fq not in out:
                    out.append(fq)
        return out

    def _prune_empty_parents(self, c: _Ctx, rel: str) -> None:
        """합쳐서 없어진 모듈의 상위 폴더가 비었으면 함께 지운다. 결과에 빈 폴더가 남지 않게 한다.
        프로젝트 루트는 지우지 않고, 파일이 있는 폴더를 만나면 멈춘다."""
        cur = posixpath.dirname(rel)
        stop = c.base or ""
        while cur and cur not in (".", stop) and (not stop or cur.startswith(stop + "/")):
            d = c.ws.abs(cur)
            if not d.is_dir() or any(d.iterdir()):
                break
            d.rmdir()
            cur = posixpath.dirname(cur)

    @staticmethod
    def _outside(c: _Ctx, mdir: str) -> bool:
        """디렉토리가 프로젝트 루트 밖(``..``)에 있는지 확인한다."""
        tgt = c.p(mdir)
        return tgt == ".." or tgt.startswith("../")

    def _skip_outside(self, c: _Ctx, declared_in: str, module: str, target: str) -> None:
        """프로젝트 밖 모듈은 합치지 않고 노트와 후속 작업을 남긴다.
        그 모듈에 대한 의존성은 이제 저장소에서 받는다. 그래서 그 모듈을 따로 이관해 Nexus에 올리라고 알린다."""
        c.note(f"module '{module}' declared in {declared_in} resolves outside the project root ({target}); "
               "not merged (nothing outside the workspace is read or changed)")
        c.followup(f"module {module} ({declared_in}) lives outside the project root and was not merged into "
                   f"{c.comp_rel}: migrate it separately and install it into "
                   "Nexus, or move it into the project — dependencies on it now resolve from the repository")

    def _fold_management(self, c: _Ctx, root: PomEditor, merged: list[tuple[str, str, PomEditor]],
                         internal: set[str], target: PomEditor | None = None) -> None:
        """합쳐진 모듈들의 dependencyManagement 항목을 대상 pom 하나로 모은다.
        - 대상 pom에서 합쳐진 모듈을 가리키는 항목(내부 BOM import, 내부 모듈 버전)은 지운다
        - 각 모듈의 항목은 버전에 쓰인 ``${속성}``과 함께 옮긴다.
          g:a가 겹치면 대상 pom에 있던 것이 남고, 그다음은 먼저 나온 모듈의 것이 남는다
        - pom 패키징 모듈의 <properties>도 옮긴다
        대상은 루트 pom이다. 역할 부모를 쓰면 ``target``(comp pom)이 대상이다. 모듈이 루트를 상속하지 않기 때문이다."""
        drop = set(c.cfg.artifacts.remove_when_present)
        tgt = target if target is not None else root
        where = "the root pom" if target is None else c.ws.rel(target.path)
        removed = []
        for el in tgt.dependency_elements(True):
            g = tgt.gav_of(el)
            if g.key in internal:
                tgt.remove_node(el)
                removed.append(g.key)
        if removed:
            tgt.remove_if_empty(tgt.find("dependencyManagement/dependencies"))
            tgt.remove_if_empty(tgt.find("dependencyManagement"))
            c.note(f"{'root ' if target is None else where + ' '}dependencyManagement entries for merged modules "
                   f"removed: {', '.join(removed)}")
        for label, _mdir, ed in merged:
            folded: list[str] = []
            props: list[str] = []
            for el in ed.dependency_elements(True):
                g = ed.gav_of(el)
                if g.key in internal or g.key in drop or tgt.has_managed_dependency(g.group_id, g.artifact_id):
                    continue
                tgt.copy_into(tgt.ensure_path("dependencyManagement/dependencies"), el)
                folded.append(g.key)
                for prop in re.findall(r"\$\{([^}]+)\}", "".join(el.itertext())):
                    v = ed.get_property(prop)
                    if v is not None and not tgt.has_property(prop):
                        tgt.set_property(prop, v)
                        props.append(prop)
            if ed.packaging() == "pom":
                for k, v in ed.properties().items():
                    if not tgt.has_property(k) and k != NAME_PROP:
                        tgt.set_property(k, v)
                        props.append(k)
            if folded or props:
                c.note(f"module {label}: {len(folded)} dependencyManagement entr{'y' if len(folded) == 1 else 'ies'}"
                       f"{' (' + ', '.join(folded[:5]) + (' …' if len(folded) > 5 else '') + ')' if folded else ''}"
                       f" and {len(set(props))} propert{'y' if len(set(props)) == 1 else 'ies'} folded into {where} "
                       "(first wins)")

    def _shadowed_boot_resources(self, c: _Ctx, comp: str, boot: str) -> None:
        """남긴 boot 모듈에 같은 이름의 리소스가 있으면, 가려지는 comp 파일을 합치라는 후속 작업을 남긴다.
        실행 jar에서는 BOOT-INF/classes가 BOOT-INF/lib보다 먼저 읽힌다. Boot는 위치마다 파일 하나만 읽는다."""
        res = f"{comp}/src/main/resources"
        shadowed = [f[len(res) + 1:] for f in self._boot_resource_files(c, res)
                    if c.ws.exists(f"{boot}/src/main/resources/{f[len(res) + 1:]}")]
        if shadowed:
            c.followup(f"{', '.join(shadowed)} exist in both {boot} (kept) and {comp} (merged modules): the boot-jar "
                       "copy wins at runtime and the comp-jar settings are not read — merge them into the boot-jar "
                       "file")

    @staticmethod
    def _union_registry(rel: str, texts: list[str]) -> str:
        """한 줄에 하나씩 등록하는 파일 여러 개를 합친 내용을 반환한다.
        ``*.factories``는 키마다 쉼표로 구분된 값을 중복 없이 합친다. ``\\`` 줄 이음도 처리한다.
        그 밖의 파일(META-INF/services, *.imports)은 첫 파일의 줄을 그대로 둔다. 다른 파일에만 있는 줄을 뒤에 붙인다."""
        if rel.endswith(".factories"):
            merged: dict[str, list[str]] = {}
            for text in texts:
                logical: list[str] = []
                buf = ""
                for raw in text.splitlines():
                    line = raw.strip()
                    if not buf and (not line or line.startswith(("#", "!"))):
                        continue
                    if (len(line) - len(line.rstrip("\\"))) % 2 == 1:      # 끝의 역슬래시가 홀수면 다음 줄로 이어진다
                        buf += line[:-1]
                        continue
                    logical.append(buf + line)
                    buf = ""
                if buf:
                    logical.append(buf)
                for ln in logical:
                    m = re.match(r"\s*([^=:\s]+)\s*[=:]\s*(.*)$", ln)
                    if not m:
                        continue
                    vals = merged.setdefault(m.group(1), [])
                    for v in (x.strip() for x in m.group(2).split(",")):
                        if v and v not in vals:
                            vals.append(v)
            out = []
            for k, vals in merged.items():
                out.append(f"{k}=" + ",\\\n".join(vals))
            return "\n".join(out) + "\n"
        lines: list[str] = []
        seen: set[str] = set()
        for i, text in enumerate(texts):
            for raw in text.splitlines():
                key = raw.split("#", 1)[0].strip()
                if i == 0:
                    lines.append(raw.rstrip("\r"))
                    if key:
                        seen.add(key)
                elif key and key not in seen:
                    lines.append(key)
                    seen.add(key)
        return "\n".join(lines).rstrip("\n") + "\n"

    def _keep_boot(self, c: _Ctx, ed: PomEditor, declared: str, asis_dir: str, boot: str, comp: str, coords: GAV,
                   lib: GAV, merged_internal: set[str], root: PomEditor | None = None) -> None:
        """남긴 as-is boot 모듈의 pom을 고친다. 소스는 그대로 둔다.
        - 합쳐진 모듈에 대한 의존성을 comp(back) 의존성 하나로 바꾼다
        - front 의존성, test-jar, spring-boot-maven-plugin(repackage), WAR / jar 패키징, java 버전, system jar를 맞춘다
        - 역할 부모를 쓰면 부모를 ``artifacts.boot_parent``로 바꾸고 필수 사내 아티팩트, BOM, java 버전도 이 pom에 넣는다

        Role parents: the parent is replaced whatever it was (an older role parent, the root, a starter
        parent), `<relativePath/>`, explicit groupId / version (own or the root's); `root` (given when the
        as-is module inherited the root pom) supplies the properties / management it inherited before."""
        A = c.cfg.artifacts
        role = self._role(c)
        if role:
            old_parent = ed.get_parent()
            if not ed.group_id():
                ed.set_coordinate("groupId", coords.group_id)
            if not ed.version():
                ed.set_coordinate("version", coords.version)
            new_parent = A.boot_parent.gav()                                           # type: ignore[union-attr]
            if old_parent is None or old_parent.key != new_parent.key or old_parent.version != new_parent.version \
                    or ed.parent_relative_path() != "":
                ed.set_parent(new_parent, None)
            self._record_parent(c, c.ws.rel(ed.path), old_parent, new_parent)
        if ed.group_id() and ed.group_id() != coords.group_id:
            lib = GAV(group_id=coords.group_id, artifact_id=lib.artifact_id, version=lib.version)
        if ed.version() and ed.version() != coords.version:
            lib = GAV(group_id=lib.group_id, artifact_id=lib.artifact_id, version=coords.version)
        placed = ed.has_dependency(lib.group_id, lib.artifact_id)
        test_jar = False
        removed: list[str] = []
        for el in ed.dependency_elements(False):
            g = ed.gav_of(el)
            if g.key not in merged_internal:
                continue
            removed.append(g.key)
            # 합쳐진 모듈의 test-jar 의존성은 지우고, 아래에서 comp의 test-jar 의존성 하나로 다시 넣는다
            if g.type == "test-jar" or g.classifier == "tests":
                test_jar = True
                ed.remove_node(el)
            # 선언 순서를 유지하기 위해 첫 compile 의존성 자리를 comp(back) 의존성으로 바꾼다
            elif not placed and (g.scope or "compile") == "compile" and not g.classifier and not g.type:
                ed.set_child_text(el, "groupId", lib.group_id)
                ed.set_child_text(el, "artifactId", lib.artifact_id)
                ed.set_child_text(el, "version", lib.version)
                placed = True
            else:
                ed.remove_node(el)
        if not placed:
            ed._add_dep(lib, managed=False, if_absent=True, first=True)
        for fl in self._front_lib(c, coords):
            if not ed.has_dependency(fl.group_id, fl.artifact_id):
                ed.add_dependency(GAV(group_id=lib.group_id, artifact_id=fl.artifact_id, version=lib.version))
        if test_jar:
            ed.add_dependency(GAV(group_id=lib.group_id, artifact_id=lib.artifact_id, version=lib.version,
                                  type="test-jar", scope="test"))
            self._add_test_jar_goal(c, comp)
        if not ed.has_plugin(*BOOT_PLUGIN, where="build"):
            plugin_version = None if self._manages_boot(c) else self._boot_version_value(c, ed)
            ed.add_plugin(PluginInfo(group_id=BOOT_PLUGIN[0], artifact_id=BOOT_PLUGIN[1], version=plugin_version),
                          executions=[{"goals": ["repackage"]}])
            c.note(f"spring-boot-maven-plugin (repackage) added to {c.boot_rel}")
        else:
            self._fix_boot_plugin(c, ed)
        if c.boot_war:
            ed.set_packaging("war")
            for g in self._war_deps(c, {d.key for d in ed.dependencies()}):
                ed.add_dependency(g)
            self._apply_overlays(c, ed)
        # JSP도 overlay도 없으면 as-is WAR boot 모듈을 실행 jar로 바꾼다. 회사 규칙상 WAR는 JSP가 있을 때만 쓴다
        elif ed.packaging() == "war":
            ed.set_packaging("jar")
            for p in ed.find_plugins(*WAR_PLUGIN, where="build"):
                ed.remove_node(p)
        parent = ed.get_parent()
        if role:
            self._role_module(c, ed, root, exclude=merged_internal)
        elif parent is None or parent.artifact_id not in (coords.artifact_id, c.root_aid_old):
            c.note(f"kept boot module {declared} does not inherit the root pom "
                   f"({parent.key if parent else 'no parent'}); parent left unchanged")
        self._fix_java(c, ed, top=role)
        self._strip_ear_plugin(c, ed)
        ed.remove_if_empty(ed.find("properties"))
        asis = posixpath.normpath(posixpath.join(c.base or ".", asis_dir))
        self._relocate_module_system_deps(c, ed, "" if asis == "." else asis, boot)
        c.save(ed)
        kept_rel = c.boot_rel
        c.result.kept_boot_module = kept_rel
        # 남긴 boot 모듈은 자기 starter를 그대로 쓴다. 이름만 기록한다
        c.result.starter = c.result.starter or self._lc_asis_starters(c)
        c.result.web_evidence = c.result.web_evidence or self._lc_web_evidence(c)
        where = "" if posixpath.normpath(declared) == kept_rel else f" (moved from {declared})"
        c.note(f"as-is boot module {declared} kept as {kept_rel}{where}: sources untouched, dependencies on merged "
               f"modules ({', '.join(sorted(set(removed))) or 'none'}) replaced by {lib.artifact_id}")
        kept_main = [fqcn for fqcn in c.profile.source.main_classes
                     if self._locate_class(c, fqcn, self._java_dirs(c, boot))]
        if not kept_main:
            c.note(f"kept boot module {kept_rel} has no @SpringBootApplication class; none was generated")
        elif c.boot_war:
            self._initializer_followup(c, boot, kept_main)
        if c.jsp_moved:
            self._jsp_view_props(c, boot)
        self._web_followups(c)

    # ------------------------------------------------------------------ comp pom
    def _write_comp_pom(self, c: _Ctx, sources: list[PomEditor], coords: GAV, comp: str, asis_packaging: str,
                        exclude: set[str] | None = None, copy_props_from: list[PomEditor] | None = None) -> None:
        """comp(back) 모듈 pom을 생성한다.
        역할 부모를 쓰면 부모를 ``comp_parent``로 두고 좌표를 직접 쓴다. 아니면 루트 pom을 부모로 둔다.
        as-is pom의 의존성과 build 디렉토리 / 플러그인을 복사한다.
        필수 사내 아티팩트, remove_when_present 대상, 내부 모듈, war 타입 의존성, boot / war / ear 플러그인은 뺀다.
        여러 모듈을 합쳤으면 리소스 디렉토리를 모두 모은다(``_union_resources``). 모듈의 속성도 복사한다."""
        L = c.cfg.layout
        A = c.cfg.artifacts
        path = f"{comp}/pom.xml"
        role = self._role(c)
        if role:            # 사내 comp 부모를 쓴다. 루트에서 좌표를 물려받지 않으니 직접 쓴다
            parent = A.comp_parent.gav()                                               # type: ignore[union-attr]
            c.write(path, render("comp-pom.xml.j2", parent=parent, relative_path="", group_id=coords.group_id,
                                 version=coords.version, artifact_id=coords.artifact_id + L.comp_artifact_suffix,
                                 name=None))
            self._record_parent(c, path, None, parent)
        else:
            root_pom = c.p("pom.xml")
            rel_parent = posixpath.relpath(root_pom, comp)
            c.write(path, render("comp-pom.xml.j2", parent=coords, relative_path=rel_parent, group_id=None,
                                 version=None, artifact_id=coords.artifact_id + L.comp_artifact_suffix, name=None))
        ed = PomEditor(c.ws.abs(path))
        drop = set(A.remove_when_present) | {s.key for s in A.mandatory} | set(exclude or ())
        seen_deps: set[str] = set()
        seen_plugins: set[str] = set()
        for src in sources:
            asis_dir = posixpath.dirname(c.ws.rel(src.path))
            asis_dir = "" if asis_dir in ("", ".") else asis_dir
            for d in src.dependency_elements(False):
                g = src.gav_of(d)
                ident = f"{g.key}:{g.type or 'jar'}:{g.classifier or ''}"
                if g.key in drop or ident in seen_deps:
                    continue
                # war 타입 의존성은 jar 모듈에 쓸 수 없다. overlay는 _plan_overlays가 boot로 옮긴다
                if (g.type or "") == "war":
                    continue
                # 컨테이너 의존성은 comp에서 뺀다. boot 모듈이 정한다
                if asis_packaging == "war" and g.key == f"{BOOT_GROUP}:spring-boot-starter-tomcat" \
                        and g.scope == "provided":
                    c.note(f"provided spring-boot-starter-tomcat dropped from {comp} (declared provided in the boot "
                           "WAR)" if c.boot_war else "provided spring-boot-starter-tomcat dropped (WAR → executable jar)")
                    continue
                seen_deps.add(ident)
                new_el = ed.copy_into(ed.ensure_path("dependencies"), d)
                self._relocate_system_dep(c, ed, new_el, asis_dir, comp, src.properties())
            build = src.find("build")
            # EAR의 build 설정(maven-ear-plugin 등)은 가져오지 않는다. Boot jar에는 의미가 없다
            if build is None or src.packaging() == "ear":
                continue
            for name in BUILD_TO_COMP:
                if name in RESOURCE_SECTIONS and len(sources) > 1:
                    continue                           # 여러 모듈이면 아래 _union_resources가 합친다
                el = src.child(build, name)
                if el is not None and ed.find(f"build/{name}") is None:
                    self._remap_dirs(c, ed, ed.copy_into(ed.ensure_path("build"), el, ordered=True), src)
            for p in src.plugin_elements("build"):
                key = src.plugin_key(p)
                if key in (":".join(BOOT_PLUGIN), ":".join(WAR_PLUGIN), ":".join(EAR_PLUGIN)) or key in seen_plugins \
                        or key in drop:
                    continue
                seen_plugins.add(key)
                ed.copy_into(ed.ensure_path("build/plugins"), p)
        if len(sources) > 1:
            self._union_resources(c, ed, sources)
        root_props = sources[0].properties() if sources else {}
        if role and sources:
            self._role_module(c, ed, sources[0], exclude=set(exclude or ()), all_props=True)
        for src in copy_props_from or ():
            for k, v in src.properties().items():
                if k not in root_props and not ed.has_property(k) and k != NAME_PROP:
                    ed.set_property(k, v)
        self._fix_java(c, ed, top=role)
        self._carry_classpath_web_resources(c, ed, sources, comp)
        self._strip_war_web_config(c, ed)
        self._strip_ear_plugin(c, ed)
        ed.save()

    def _carry_classpath_web_resources(self, c: _Ctx, ed: PomEditor, sources: list[PomEditor], comp: str) -> None:
        """as-is war 플러그인이 WEB-INF/classes에 복사하던 폴더를 comp 모듈의 빌드가 같은 방식으로 복사하게 한다.
        - 필터링하지 않는 webResource마다 copy-resources 실행 하나를 적는다. ``<build><resources>``는 쓰지 않는다
        - 필터링하던 것, profile 안의 것, 경로를 풀지 못한 것, 폴더가 comp에 없는 것은 적지 않고 인수인계 한 줄을 남긴다
        - as-is pom마다 적은 내용을 인수인계 한 줄로 남긴다

        Directories are rebased like `_remap_dirs` (module-relative = comp-relative, `../` through
        `c.relocated`). Properties come from the pom chain and the intake's as-is effective pom
        (`_asis_capture`). docs/INTERFACES.md "v2.1z-cw"."""
        from sbmig.report.markdown import md_span

        from .web_resources import (
            add_copy_execution,
            classpath_web_resources,
            describe,
            holds_sources,
            profile_classes_web_resources,
            resources_plugin_conflict,
        )

        cap = self._asis_capture(c) or {}
        props = dict(cap.get("properties") or {}) if isinstance(cap, dict) else {}
        comp_mod = c.comp_rel or comp
        # 모듈의 소스 폴더. 합친 모듈의 src/main/java가 같은 폴더 아래 있으면 그것도 소스 폴더다
        src_dirs = [d for d in (ed.text_of(ed.find("build"), "sourceDirectory") if ed.find("build") is not None
                                else None, "src/main/java") if d and c.ws.abs(f"{comp}/{d}").is_dir()]
        lines: dict[str, list[str]] = {}
        # 기존 maven-resources-plugin의 플러그인 수준 설정은 새 실행에 합쳐진다. 그런 모듈은 복사 단계를 쓰지 않는다
        conflict = ""
        for pom_ed in (ed, *sources):
            keys = resources_plugin_conflict(pom_ed)
            if keys:
                conflict = (f"{md_span(c.ws.rel(pom_ed.path))} gives maven-resources-plugin a plugin-level "
                            f"configuration ({', '.join(md_span(k) for k in keys)}) that would apply to the copy "
                            "step too")
                break

        def left(raw: str, rel: str, target: str, why: str) -> None:
            where = CLASSES_TARGET + (f"/{target}" if target else "")
            c.followup(f"maven-war-plugin webResource {md_span(raw or '-')} of {md_span(rel)} (targetPath "
                       f"{md_span(where)}) was not carried to {md_span(comp_mod)}: {why} — copy it into the classes "
                       f"of {md_span(comp_mod)} by hand if the application reads those files from the classpath")

        for src in sources:
            if src.packaging() == "ear":
                continue
            rel = c.ws.rel(src.path)
            for pid, raw in profile_classes_web_resources(src):
                left(raw, rel, "", f"it is declared inside the profile {md_span(pid)}")
            for item in classpath_web_resources(src, props):
                item.pom = rel
                if not item.why and item.filtered:
                    item.why = ("the war plugin filtered it and its filters went with the war plugin's "
                                "configuration, so they have to be declared with it")
                if not item.why and not item.in_build:
                    d = self._comp_dir(c, src, item.directory)
                    if not d:
                        item.why = "the directory was not moved into the migrated build"
                    elif not c.ws.abs(f"{comp}/{d}").is_dir():
                        item.why = f"the directory is not in {md_span(comp_mod)} after the restructure"
                    else:
                        item.directory = d
                        # 소스 폴더를 품은 폴더면 Java 소스가 jar에 들어가지 않게 제외한다
                        item.java_excluded = holds_sources(d, src_dirs)
                directory = ("${project.build.directory}" + (f"/{item.directory}" if item.directory else "")
                             if item.in_build else item.directory)
                if not item.why and conflict:
                    item.why = conflict
                eid = ""
                if not item.why:
                    eid, item.why = add_copy_execution(ed, item, directory)
                if item.why:
                    left(item.raw, rel, item.target, item.why)
                    continue
                lines.setdefault(rel, []).append(describe(item, directory))
                if not item.in_build:
                    c.classes_folders.append((f"{comp}/{item.directory}", item.target, list(item.includes),
                                              [*item.excludes, *(["**/*.java"] if item.java_excluded else [])]))
                else:
                    c.classes_copies.append((eid, item.target, list(item.includes), list(item.excludes)))
        for rel, parts in lines.items():
            c.followup(f"maven-war-plugin webResources of {md_span(rel)} that went to {CLASSES_TARGET} are copied "
                       f"into the classes of {md_span(comp_mod)} by the build now: {'; '.join(parts)}")

    def _remap_dirs(self, c: _Ctx, ed: PomEditor, el: Any, src: PomEditor) -> None:
        """comp pom에 복사한 <build> 디렉토리 요소의 ``../`` 경로를 comp 안으로 옮긴 위치(``c.relocated``)로 고친다.
        소스 디렉토리, <resources> / <testResources>, <resource> 하나를 받을 수 있다."""
        name = PomEditor.local_name(el)
        if name in RESOURCE_SECTIONS:
            holders = [ed.child(r, "directory") for r in ed.children(el, RESOURCE_SECTIONS[name][0])]
        elif name in ("resource", "testResource"):
            holders = [ed.child(el, "directory")]
        else:
            holders = [el]
        for h in holders:
            if h is None or not (h.text or "").strip():
                continue
            d = clean_pom_dir(h.text, allow_parent=True)
            if not d or not d.startswith("../"):
                continue
            new = self._comp_dir(c, src, d)
            if new:
                old = h.text.strip()
                h.text = new
                c.note(f"{c.ws.rel(ed.path)}: <{PomEditor.local_name(h)}> {old} → {new} (the directory moved into "
                       f"{c.comp_rel})")

    def _union_resources(self, c: _Ctx, ed: PomEditor, sources: list[PomEditor]) -> None:
        """여러 모듈을 합친 comp pom의 <resources> / <testResources>를 쓴다.
        모든 모듈의 리소스 디렉토리를 모은다. 디렉토리와 targetPath가 같으면 먼저 나온 것만 남긴다.
        Maven 기본 디렉토리를 쓰던 jar 모듈이 있으면 기본 디렉토리도 넣는다.
        한 모듈의 ``src/main/config``가 다른 모듈의 ``src/main/resources``를 가리지 않게 하기 위해서다.

        sources[0] is the root pom (its `<build>` is inherited by every module). Directories are
        module-relative and the files moved with the same relative path."""
        for sec, (item, default) in RESOURCE_SECTIONS.items():
            def items_of(src: PomEditor, sec: str = sec, item: str = item) -> list[Any]:
                b = src.find("build")
                return src.children(src.child(b, sec), item) if b is not None else []
            root_items = items_of(sources[0])
            entries: list[tuple[PomEditor, Any]] = []
            seen: set[tuple[str, str]] = set()
            relies_default = False
            for i, src in enumerate(sources):
                own = items_of(src)
                # 모듈과 루트 모두 리소스 디렉토리를 선언하지 않았으면 Maven 기본값을 쓰던 것이다
                if i > 0 and not own and src.packaging() not in ("pom", "ear"):
                    relies_default = relies_default or not root_items
                for r in own:
                    raw = src.text_of(r, "directory") or default
                    d = re.sub(r"^\$\{(?:project\.)?basedir\}/?", "", raw).strip()
                    cd = clean_pom_dir(raw, allow_parent=True)
                    if cd and cd.startswith("../"):
                        d = self._comp_dir(c, src, cd) or d
                    key = (d.strip("/"), (src.text_of(r, "targetPath") or "").strip())
                    if key in seen:
                        continue
                    seen.add(key)
                    entries.append((src, r))
            if not entries:
                continue
            container = ed.ensure_path(f"build/{sec}")
            if relies_default and (default, "") not in seen:
                el = ed._build_value(container, item, {"directory": default})
                container.remove(el)
                ed._append(container, el)
                ed.reindent(el)
            for src, r in entries:
                self._remap_dirs(c, ed, ed.copy_into(container, r), src)
            dirs = [ed.text_of(x, "directory") or default for x in ed.children(container, item)]
            c.note(f"comp-jar <{sec}>: union of the merged modules' resource directories ({', '.join(dirs)})")

    # ------------------------------------------------------------------ system scope jar
    def _relocate_system_dep(self, c: _Ctx, ed: PomEditor, el: Any, asis_dir: str, module_dir: str,
                             props: dict[str, str] | None = None) -> None:
        """``system`` scope jar를 이 의존성을 선언한 모듈의 ``lib/``로 복사한다.
        systemPath는 ``${project.basedir}/lib/<name>``로 바꾼다. 모듈이 지금 위치에서 jar를 찾게 하기 위해서다.
        jar가 없거나 프로젝트 밖에 있으면 선언을 그대로 둔다. 어느 경우든 Nexus에 올리라는 후속 작업을 남긴다."""
        from sbmig.analyze import jdk_tools_jar
        from sbmig.analyze.edges import resolve_system_path

        g = ed.gav_of(el)
        raw = ed.text_of(el, "systemPath")
        if (g.scope or "") != "system" or not raw:
            return
        install = (f"mvn install:install-file -Dfile=<jar> -DgroupId={g.group_id} -DartifactId={g.artifact_id} "
                   f"-Dversion={g.version or '<version>'} -Dpackaging=jar")
        resolved, inside = resolve_system_path(raw, asis_dir, {**ed.properties(), **(props or {})}, c.ws.root)
        if not inside and jdk_tools_jar.enabled(c.cfg) and jdk_tools_jar.form_of(
                g.key, g.scope, resolved or raw, jdk_tools_jar.coordinates(c.cfg)):
            # 접수가 먼저 지우므로 재구성만 따로 실행할 때 온다. JDK 9부터 없는 파일이라 옮기지 않는다
            ed.remove_node(el)
            c.note(f"system-scoped dependency {g.key} in {module_dir}/pom.xml dropped: the JDK's own tools.jar")
            return
        if resolved is None or not inside:
            c.followup(f"system-scoped dependency {g.key} ({raw}) points outside the project or cannot be resolved; "
                       f"declaration kept — install the jar into Nexus ({install}) and use a normal dependency")
            return
        cur = c.new_location(resolved)
        name = posixpath.basename(resolved)
        if not c.ws.abs(cur).is_file():
            c.followup(f"system-scoped jar `{name}` ({g.key}, systemPath {raw}) is missing from the project; "
                       f"declaration kept — install it into Nexus ({install.replace('<jar>', name)}) and use a "
                       "normal dependency")
            return
        # 복사와 이름 충돌 처리는 번들 jar 연결과 같은 함수를 쓴다
        dst, name, copied = copy_jar_to_module_lib(c.ws, cur, module_dir, g.artifact_id)
        if copied:
            c.changed.add(dst)
            c.note(f"system-scoped jar {cur} copied to {dst} ({g.key})")
        new_path = f"${{project.basedir}}/lib/{name}"
        if raw.strip() != new_path:
            ed.set_child_text(el, "systemPath", new_path)
            c.note(f"systemPath of {g.key} in {module_dir}/pom.xml rewritten to {new_path}")
        c.followup(f"system-scoped jar `{name}` ({g.key}) should be installed into Nexus "
                   f"({install.replace('<jar>', dst)}) and declared as a normal dependency")

    def _relocate_module_system_deps(self, c: _Ctx, ed: PomEditor, asis_dir: str, module_dir: str) -> None:
        """pom 하나에 있는 모든 system scope 의존성(직접 선언과 관리 항목)에 ``_relocate_system_dep``를 적용한다."""
        for el in [*ed.dependency_elements(False), *ed.dependency_elements(True)]:
            self._relocate_system_dep(c, ed, el, asis_dir, module_dir)

    # ------------------------------------------------------------------ boot 모듈 내용
    def _populate_boot(self, c: _Ctx, src_dirs: list[str], boot: str) -> tuple[list[str], list[str]]:
        """boot 리소스(``layout.boot_resources_glob``), @SpringBootApplication 클래스, @SpringBootTest 테스트,
        SpringBootServletInitializer 하위 클래스를 boot 모듈로 옮긴다.
        옮긴 (main 클래스, 테스트) FQCN을 반환한다.
        ``split_policy: web-layer``면 웹 계층(@Controller / @Configuration 등)까지 옮긴다.
        기본값 ``minimal``이면 나머지는 모두 comp에 둔다."""
        L = c.cfg.layout
        src = c.profile.source
        split = c.params.get("split_policy", L.split_policy)
        boot_tests = list(src.spring_boot_test_classes)
        for sd in src_dirs:
            for kind in ("main", "test"):
                if kind == "test" and not boot_tests:
                    continue
                res = f"{sd}/src/{kind}/resources"
                for f in self._boot_resource_files(c, res):
                    dst = f"{boot}/src/{kind}/resources/{f[len(res) + 1:]}"
                    if c.ws.exists(dst):
                        c.note(f"boot resource {f} not moved: {dst} already exists")
                        continue
                    c.move(f, dst)
        moved_main: list[str] = []
        module_dirs = [self._java_dirs(c, sd) for sd in src_dirs]
        main_roots = [r for ds in module_dirs for r in ds]
        spare = {r for ds in module_dirs for r in ds[1:]}       # 빌드가 컴파일하지 않는데 남아 있는 src/main/java
        for fqcn in src.main_classes:
            f = self._locate_class(c, fqcn, main_roots)
            if not f:
                c.note(f"@SpringBootApplication class {fqcn} not found in {', '.join(main_roots)}")
                continue
            root = next(r for r in main_roots if f.startswith(r + "/"))
            dst = f"{boot}/src/main/java/{self._boot_rel_path(root, f[len(root) + 1:], c.ws.read(f))}"
            if root in spare and c.ws.exists(dst):
                continue
            c.move(f, dst)
            moved_main.append(fqcn)
        moved_tests: list[str] = []
        test_roots = [f"{sd}/src/test/java" for sd in src_dirs]
        for fqcn in boot_tests:
            f = self._locate_class(c, fqcn, test_roots)
            if not f:
                c.note(f"@SpringBootTest class {fqcn} not found")
                continue
            root = next(r for r in test_roots if f.startswith(r + "/"))
            c.move(f, f"{boot}/src/test/java/{f[len(root) + 1:]}")
            moved_tests.append(fqcn)
        if moved_tests:
            c.followup(f"@SpringBootTest tests moved to {c.boot_rel} ({len(moved_tests)}); test "
                       "helpers they reference from comp-jar's src/test are wired through a comp test-jar dependency "
                       "when detected, test resources outside the boot resource globs stay in comp-jar")
        for r in main_roots:
            rabs = c.ws.abs(r)
            if not rabs.exists():
                continue
            for f in sorted(rabs.rglob("*.java")):
                text = f.read_text(encoding="utf-8", errors="replace")
                is_init = bool(SERVLET_INIT_RE.search(text))
                # SpringBootServletInitializer 하위 클래스는 정책과 상관없이 옮긴다. 외부 Tomcat 배포의 진입점이다
                is_web = split == "web-layer" and bool(WEB_LAYER_RE.search(text))
                if is_init or is_web:
                    old = f.relative_to(rabs).as_posix()
                    rel = self._boot_rel_path(r, old, text)
                    if r in spare and c.ws.exists(f"{boot}/src/main/java/{rel}"):
                        continue                        # 컴파일하는 폴더의 같은 클래스를 이미 옮겼다
                    c.move(f"{r}/{old}", f"{boot}/src/main/java/{rel}")
                    if is_init:
                        c.note(f"SpringBootServletInitializer subclass {rel} moved to boot-jar")
        return moved_main, moved_tests

    def _boot_resource_files(self, c: _Ctx, res_dir: str) -> list[str]:
        """boot 모듈로 옮길 리소스 파일 목록을 반환한다.
        resources 루트와 ``config/`` 바로 아래에서 ``layout.boot_resources_glob``에 맞는 파일이다.
        application*.yml과 .properties, bootstrap*, logback*.xml, banner.txt 같은 파일이다."""
        out: list[str] = []
        for sub in ("", "config"):
            d = c.ws.abs(f"{res_dir}/{sub}" if sub else res_dir)
            if not d.is_dir():
                continue
            for f in sorted(d.iterdir()):
                if f.is_file() and any(fnmatch.fnmatch(f.name, g) for g in c.cfg.layout.boot_resources_glob):
                    out.append(f"{res_dir}/{sub + '/' if sub else ''}{f.name}")
        return out

    # ------------------------------------------------------------------ 외부 설정 플레이스홀더
    def _placeholder_entries(self, c: _Ctx, under: str | None = None, others: tuple[str, ...] = (),
                             service: tuple[str, ...] | None = None) -> list[tuple[str, str, str]]:
        """외부 설정 플레이스홀더 목록(boot 키, 값, 주석)을 키 순서로 만든다. 같은 키는 처음 찾은 것을 쓴다.
        대상은 분석에서 ``external``로 분류한 키다. 코드가 읽는데 패키징된 리소스에는 정의가 없는 키다.
        as-is에서는 JNDI, context-param, -D가 이 값을 넣어 주었다.

        MSA: `service` (the names a service root answers to: `ServiceInfo.name`, its directory, the directory's
        basename) selects by `PropertyFinding.service` when the inventory is per service (that service's
        findings + shared ones with `service is None`). With a project-wide inventory `under` keeps only
        findings with a reference below that directory, plus findings referenced below none of `others`
        (shared library code)."""
        X = c.cfg.externalized
        inv = getattr(c.profile, "properties", None)
        if inv is None:
            return []
        per_service = service is not None and (bool(inv.services) or any(f.service for f in inv.findings))
        out: dict[str, tuple[str, str]] = {}
        for f in inv.findings:
            if f.status != "external" or not f.boot_keys:
                continue
            refs = list(f.refs)
            # 프로필 location에만 쓰이던 키는 건너뛴다. 이제 legacy-config 복사본을 glob으로 읽는다
            if f.key in c.lc_glob_keys and refs and all(r.source == "xml-placeholder" and "${" + f.key in (r.raw or "")
                                                        for r in refs):
                continue
            # include_test_refs가 켜져 있으면(기본값) 테스트만 읽는 키도 넣는다. 테스트 컨텍스트가 뜨려면 값이 있어야 한다
            if not X.include_test_refs and refs and all(r.scope == "test" for r in refs):
                continue
            if per_service:
                if f.service is not None and f.service not in (service or ()):
                    continue
            elif under is not None:
                def below(r: Any, d: str) -> bool:
                    return d in ("", ".") or r.file == d or r.file.startswith(d.rstrip("/") + "/")
                if refs and not any(below(r, under) for r in refs) and \
                        any(below(r, o) for r in refs for o in others):
                    continue
            ref = refs[0] if refs else None
            value = X.sentinel
            # web.xml context-param은 as-is 값이 있다. 임시 값 대신 그 값을 그대로 쓴다
            if ref is not None and ref.source == "context-param" and ref.default not in (None, ""):
                value = str(ref.default)
            comment = "# from " + (self._ref_origin(ref) if ref is not None else f.key)
            if f.note:
                comment += f" ({f.note})"
            for k in f.boot_keys:
                k = k.strip()
                if k and k not in out:
                    out[k] = (value, " ".join(comment.split()))
        return [(k, v, cm) for k, (v, cm) in sorted(out.items())]

    @staticmethod
    def _ref_origin(ref: Any) -> str:
        """플레이스홀더 주석에 넣을 출처 표기(``@Value Foo.java:12``, ``JNDI jdbc/ds`` 등)를 만든다."""
        label = PLACEHOLDER_SOURCE_LABELS.get(ref.source, ref.source)
        if ref.source == "jndi":
            return f"{label} {ref.key}"
        where = ref.file + (f":{ref.line}" if ref.line else "")
        if ref.source == "context-param":
            return f"{label} {ref.key} {where}"
        return f"{label} {where}"

    def _write_placeholders(self, c: _Ctx, resources_dir: str, *, under: str | None = None,
                            others: tuple[str, ...] = (), service: tuple[str, ...] | None = None) -> list[str]:
        """``<resources_dir>/<placeholder_file>``(기본 application.properties)에 외부 설정 블록을 쓰고, 기록한 키를 반환한다.
        블록이 이미 있으면 그 부분만 바꾼다. 기능이 꺼져 있거나 쓸 키가 없으면 빈 목록을 반환한다.
        값은 임시 값(``__SET_ME__``)이다. 운영자가 환경 변수, 외부 파일, -D로 채운다.
        블록 밖의 내용과 줄 끝 문자는 바이트 그대로 둔다. 그래서 다시 실행해도 결과가 같다."""
        X = c.cfg.externalized
        if not X.enabled or not X.write_placeholders:
            return []
        entries = self._placeholder_entries(c, under, others, service)
        if not entries:
            return []
        rel = posixpath.normpath(f"{resources_dir}/{X.placeholder_file}")
        existed = c.ws.exists(rel)
        text = c.ws.read(rel) if existed else ""
        nl = "\r\n" if "\r\n" in text else "\n"
        lines = list(PLACEHOLDER_HEADER)
        # application.yml만 있던 프로젝트는 yml을 고치지 않고 properties를 새로 만든다. Boot는 둘 다 읽는다
        if not existed and X.placeholder_file == "application.properties" and \
                c.ws.exists(posixpath.join(resources_dir, "application.yml")):
            lines.append("# --- application.yml exists; placeholders go to application.properties (Boot loads both)")
        for k, v, cm in entries:
            lines += [cm, f"{k}={v}"]
        lines.append(PLACEHOLDER_END)
        block = nl.join(lines) + nl
        start = text.find(PLACEHOLDER_BEGIN)
        end = text.find(PLACEHOLDER_END, start) if start >= 0 else -1
        # 이전 실행의 블록이 있으면 그 부분만 바꾼다
        if start >= 0 and end >= 0:
            tail = end + len(PLACEHOLDER_END)
            if text.startswith("\r\n", tail):
                tail += 2
            elif text.startswith("\n", tail):
                tail += 1
            new = text[:start] + block + text[tail:]
        else:
            sep = "" if not text or text.endswith(("\n", "\r")) else nl
            new = (text + sep + nl + block) if text.strip() else block
        if new != text:
            c.write(rel, new, generated=not existed)
        keys = [k for k, _, _ in entries]
        if rel not in c.result.placeholder_files:
            c.result.placeholder_files.append(rel)
        for k in keys:
            if k not in c.result.placeholders_written:
                c.result.placeholders_written.append(k)
        c.note(f"{len(keys)} externalized-config placeholder(s) written to {rel}")
        return keys

    def _placeholder_followup(self, c: _Ctx) -> None:
        """플레이스홀더를 기록한 파일이 있으면 실행 전에 값을 채우라는 후속 작업 하나를 남긴다."""
        files = c.result.placeholder_files
        if not files:
            return
        n = len(c.result.placeholders_written)
        c.followup(f"{n} externalized key(s) have placeholder values ({c.cfg.externalized.sentinel}) in "
                   f"{', '.join(files)} — set them before running (see Handover 'Properties to set')")

    def _locate_class(self, c: _Ctx, fqcn: str, roots: list[str]) -> str | None:
        """FQCN의 소스 파일 경로를 반환한다. 찾지 못하면 None이다.
        먼저 패키지 경로대로 찾고, 없으면 같은 이름의 파일 중 package 선언이 맞는 것을 고른다.
        디렉토리 구조가 패키지와 다른 레거시 소스가 있기 때문이다."""
        parts = fqcn.split(".")
        for root in roots:
            for i in range(len(parts), 0, -1):       # 중첩 클래스는 바깥 클래스 파일에 있다
                cand = f"{root}/{'/'.join(parts[:i])}.java"
                if c.ws.exists(cand):
                    return cand
        simple = parts[-1]
        pkg = ".".join(parts[:-1])
        for root in roots:
            rabs = c.ws.abs(root)
            if not rabs.exists():
                continue
            for f in rabs.rglob(f"{simple}.java"):
                m = PACKAGE_RE.search(f.read_text(encoding="utf-8", errors="replace"))
                if (m.group(1) if m else "") == pkg:
                    return f"{root}/{f.relative_to(rabs).as_posix()}"
        return None

    def _write_boot(self, c: _Ctx, coords: GAV, boot: str, lib_deps: list[GAV], asis_deps: list[GAV],
                    moved_main: list[str], moved_tests: list[str], final_name: str | None,
                    comp_dirs: list[str], *, root: PomEditor | None = None,
                    exclude: set[str] | None = None) -> None:
        """boot 모듈의 pom과 내용을 생성한다.
        - pom에는 starter(``layout.starter_by_case``), boot WAR면 컨테이너 의존성, 옮긴 @SpringBootTest의 테스트 classpath,
          repackage 플러그인을 넣는다
        - 역할 부모를 쓰면 부모를 ``boot_parent``로 둔다. ``root``의 속성과 관리 항목, 필수 사내 아티팩트, BOM,
          java 버전도 이 pom에 넣는다
        - 이어서 Application 클래스(옮긴 @SpringBootApplication이 없을 때), JSP 뷰 설정, web.xml 등록
          클래스, web.xml 후속 작업을 처리한다

        Role parents: `<relativePath/>` and explicit groupId / version."""
        L = c.cfg.layout
        A = c.cfg.artifacts
        case = c.profile.case_type
        case_key = case.value if isinstance(case, CaseType) else str(case)
        deps = list(lib_deps)
        starter = c.params.get("starter") or L.starter_by_case.get(case_key, "spring-boot-starter")
        # auto(Boot as-is)는 as-is에 starter가 이미 있으면 더하지 않는다
        if starter == "auto":
            has_starter = any(d.group_id == BOOT_GROUP and d.artifact_id.startswith("spring-boot-starter")
                              and d.scope != "test" for d in asis_deps)
            starter = None if has_starter else "spring-boot-starter"
        # spring_legacy의 웹 starter는 웹을 쓰는 근거가 있을 때만 넣는다. CLI나 배치 프로그램에서 Tomcat이 뜨면 안 된다
        starter = self._lc_starter(c, starter, asis_deps)
        c.asis_final_name = final_name
        if starter:
            sg = GAV.parse(starter) if ":" in starter else GAV(group_id=BOOT_GROUP, artifact_id=starter)
            deps.append(GAV(group_id=sg.group_id, artifact_id=sg.artifact_id, version=sg.version))
        src = c.profile.source
        if c.boot_war:
            deps.extend(self._war_deps(c, {d.key for d in deps}))
        # jsp_boot_packaging이 jar면 jasper는 넣고 후속 작업으로 경고한다. 실행 jar는 JSP를 서비스하지 못한다
        elif c.jsp_moved:
            deps.append(GAV(group_id="org.apache.tomcat.embed", artifact_id="tomcat-embed-jasper"))
            deps.extend(JSTL_DEPS if c.jstl else [])
            c.note(f"tomcat-embed-jasper added to {c.boot_rel} for JSP support (layout.jsp_boot_packaging=jar)")
            c.followup(f"JSPs are in the front jar ({c.front_rel}/{c.cfg.layout.front_jsp_dir}) but {c.boot_rel} is an "
                       "executable jar: Spring Boot does not serve JSPs from an executable jar — set "
                       "layout.jsp_boot_packaging: war or replace the JSPs")
        elif src.jsp_count > 0 and (jsp_root := self._jsp_root(c, comp_dirs)) is not None:
            deps.append(GAV(group_id="org.apache.tomcat.embed", artifact_id="tomcat-embed-jasper"))
            c.note("tomcat-embed-jasper added to boot-jar for JSP support")
            c.followup(f"JSPs under {jsp_root} require tomcat-embed-jasper and may need relocation to "
                       "src/main/resources/META-INF/resources to be served from an executable jar")
        if moved_tests:
            # as-is의 test 의존성을 모두 가져온다. 옮긴 @SpringBootTest는 as-is 모듈과 같은 테스트 classpath가 필요하다
            have = {d.key for d in deps}
            test_deps = [d for d in asis_deps if d.scope == "test" and d.key not in have]
            if not any(d.artifact_id == "spring-boot-starter-test" for d in test_deps) \
                    and "org.springframework.boot:spring-boot-starter-test" not in have:
                test_deps.insert(0, GAV(group_id=BOOT_GROUP, artifact_id="spring-boot-starter-test", scope="test"))
            deps.extend(test_deps)
            # 테스트에서 컨텍스트를 띄우려면 runtime 의존성(내장 DB 드라이버 등)도 필요하다
            deps.extend(d for d in asis_deps if d.scope == "runtime" and d.key not in have
                        and d.key not in {t.key for t in test_deps})
            # 옮긴 테스트가 comp의 src/test 클래스를 쓰면 comp test-jar를 테스트 classpath에 넣는다
            for lib, comp_dir in zip(lib_deps, comp_dirs):
                refs = self._test_helper_refs(c, comp_dir, boot)
                if not refs:
                    continue
                deps.append(GAV(group_id=lib.group_id, artifact_id=lib.artifact_id, version=lib.version,
                                type="test-jar", scope="test"))
                self._add_test_jar_goal(c, comp_dir)
                c.note(f"moved @SpringBootTest classes use test classes of {comp_dir} ({', '.join(refs[:5])}"
                       f"{' …' if len(refs) > 5 else ''}) → {lib.artifact_id} test-jar dependency added to "
                       f"{posixpath.basename(c.boot_rel)} and maven-jar-plugin test-jar goal added to {comp_dir}")
        # @SpringBootApplication이 여럿이면 repackage의 main 클래스를 첫 번째 것으로 고정한다. 못 고르면 빌드가 실패한다
        main_class = moved_main[0] if len(moved_main) > 1 else None
        if main_class:
            c.note(f"several @SpringBootApplication classes; repackage mainClass set to {main_class}")
        role = self._role(c)
        if role:
            parent, rel_parent, gid, ver = A.boot_parent.gav(), "", coords.group_id, coords.version  # type: ignore
        else:
            parent, rel_parent, gid, ver = coords, posixpath.relpath(c.p("pom.xml"), boot), None, None
        # 부모가 Boot를 관리하지 않으면 플러그인 버전에 부모 체인의 ${spring-boot.version} 같은 속성을 쓴다
        # 그런 속성이 없으면 대상 버전을 쓴다
        chain_parent = A.boot_parent.gav() if role else A.parent.gav()          # type: ignore[union-attr]
        plugin_version = None if self._manages_boot(c) else self._boot_version_value(c, None, parent=chain_parent)
        c.write(f"{boot}/pom.xml", render(
            "boot-pom.xml.j2", parent=parent, relative_path=rel_parent, group_id=gid, version=ver,
            artifact_id=coords.artifact_id + L.boot_artifact_suffix, name=None, dependencies=deps,
            plugin_version=plugin_version, main_class=main_class, final_name=final_name,
            packaging="war" if c.boot_war else "jar"))
        # overlay를 역할 부모 처리보다 먼저 넣는다. 그래야 overlay 버전이 쓰는 속성도 루트에서 함께 복사된다
        if c.overlay_carry:
            ov_ed = PomEditor(c.ws.abs(f"{boot}/pom.xml"))
            self._apply_overlays(c, ov_ed)
            c.save(ov_ed)
        if role:
            self._record_parent(c, f"{boot}/pom.xml", None, parent)
            ed = PomEditor(c.ws.abs(f"{boot}/pom.xml"))
            self._role_module(c, ed, root, exclude=set(exclude or ()))
            self._fix_java(c, ed, top=True)
            c.save(ed)
        boot_ed = PomEditor(c.ws.abs(f"{boot}/pom.xml"))
        self._strip_war_web_config(c, boot_ed)
        self._strip_ear_plugin(c, boot_ed)
        c.save(boot_ed)
        if not moved_main:
            self._generate_application(c, boot, comp_dirs)
        else:
            self._main_class_followups(c, boot, comp_dirs, kept_sentence=False)
            if c.boot_war:
                self._initializer_followup(c, boot, moved_main)
        # Boot 앱을 나눌 때는 앱의 뷰 설정을 고치지 않는다. JSP의 웹 경로가 그대로다
        if c.jsp_moved and not c.boot_split:
            self._jsp_view_props(c, boot)
        self._web_xml_registrations(c, boot, comp_dirs, moved_main)
        self._web_followups(c)

    def _test_helper_refs(self, c: _Ctx, comp_dir: str, boot: str) -> list[str]:
        """comp의 src/test/java에 남은 테스트 클래스 중 boot 모듈로 옮긴 테스트가 참조하는 것의 이름을 반환한다.
        주석을 뺀 뒤 단어 단위로 비교한다.
        목록이 있으면 호출하는 쪽이 comp test-jar 의존성을 추가한다."""
        helpers_root = c.ws.abs(f"{comp_dir}/src/test/java")
        boot_tests = c.ws.abs(f"{boot}/src/test/java")
        if not helpers_root.is_dir() or not boot_tests.is_dir():
            return []
        moved = sorted(boot_tests.rglob("*.java"))
        names = sorted({f.stem for f in helpers_root.rglob("*.java")} - {f.stem for f in moved})
        if not names:
            return []
        text = "\n".join(f.read_text(encoding="utf-8", errors="replace") for f in moved)
        text = re.sub(r"//[^\n]*|/\*.*?\*/", "", text, flags=re.DOTALL)
        return [n for n in names if re.search(rf"\b{re.escape(n)}\b", text)]

    def _add_test_jar_goal(self, c: _Ctx, comp_dir: str) -> None:
        """boot 테스트가 comp의 테스트 클래스를 쓸 수 있게 comp pom의 maven-jar-plugin에 test-jar goal을 추가한다.
        플러그인이 없으면 플러그인을, 있으면 execution을 추가한다."""
        pom = f"{comp_dir}/pom.xml"
        if not c.ws.exists(pom):
            return
        ed = PomEditor(c.ws.abs(pom))
        existing = ed.find_plugins(*JAR_PLUGIN, where="build")
        if not existing:
            ed.add_plugin(PluginInfo(group_id=JAR_PLUGIN[0], artifact_id=JAR_PLUGIN[1]),
                          executions=[{"goals": ["test-jar"]}])
        else:
            p = existing[0]
            goals = [(g.text or "").strip() for g in p.iter()
                     if isinstance(g.tag, str) and PomEditor.local_name(g) == "goal"]
            if "test-jar" not in goals:
                ex = ed.child(p, "executions")
                if ex is None:
                    ex = ed._build_value(p, "executions", None)
                ed._build_value(ex, "execution", {"goals": ["test-jar"]})
                ed.reindent(p)
        c.save(ed)

    def _main_class_followups(self, c: _Ctx, boot: str, comp_dirs: list[str], *, kept_sentence: bool) -> None:
        """분석이 찾은 main 클래스마다 소스가 지금 있는 곳에 맞는 후속 작업을 남긴다.
        - comp에 들어온 클래스는 생성한 Application이 실행하지 않는다고 알린다(``kept_sentence``가 참일 때)
        - 합친 모듈 폴더에 남겨 둔 클래스와 모듈 밖에 있는 클래스는 이번 빌드에 들어가지 않는다고 알린다
        합친 모듈에서 comp로 들어온 클래스(``c.module_mains``)는 ``_merge``가 모듈마다 따로 알린다."""
        src = c.profile.source
        rest = [x for x in src.psvm_classes if x not in c.module_mains]     # module_mains는 _merge가 따로 알린다
        # 소스가 지금 어디 있는지로 문장을 고른다. comp에 들어온 클래스만 comp에 남겼다고 쓴다
        in_comp = [x for x in rest if self._java_file(c, x, comp_dirs)]
        if in_comp and kept_sentence:
            c.followup("existing main class(es) " + ", ".join(in_comp) + " kept in comp-jar; they are "
                       "not invoked by the generated Spring Boot Application")
        left = set(c.left_in_place)
        for x in rest:
            if x in in_comp:
                continue
            where = self._java_file(c, x, [c.p()])
            if where is None:
                continue
            if where in left:
                c.followup(f"main class {x} is kept at {where}, outside the migrated build: the migrated build does "
                           "not include it")
            elif not any(where.startswith(m + "/") for m in (boot, c.p(c.front_rel) if c.front_rel else boot)):
                c.followup(f"main class {x} is at {where}, outside the modules of the migrated build: the migrated "
                           "build does not include it")

    def _jsp_root(self, c: _Ctx, comp_dirs: list[str]) -> str | None:
        """JSP가 들어온 소스 모듈의 웹 폴더 이름을 반환한다. JSP가 한 개도 들어오지 않았으면 None을 반환한다.
        분석이 JSP 경로를 모르면 예전처럼 ``src/main/webapp``을 반환한다."""
        src = c.profile.source
        if not src.jsp_paths:
            return "src/main/webapp"
        roots: list[str] = []
        for p in src.jsp_paths:
            loc = c.new_location(p)
            for d in comp_dirs:
                if loc.startswith(d + "/") and c.ws.exists(loc):
                    rel = loc[len(d) + 1:]
                    roots.append("src/main/webapp" if rel.startswith("src/main/webapp/") else f"{d}/{rel.split('/')[0]}")
        if not roots:
            return None
        return "src/main/webapp" if "src/main/webapp" in roots else roots[0]

    def _generate_application(self, c: _Ctx, boot: str, comp_dirs: list[str]) -> None:
        """boot 모듈에 Application 클래스를 생성한다(``templates/Application.java.j2``).
        패키지는 분석에서 찾은 base package다. 모르면 ``com.company.app``을 쓰고 경고를 남긴다.
        - comp에 같은 FQCN이 있으면 이름 앞에 ``Boot``를 붙인다
        - servlet 케이스면 @ServletComponentScan을 붙인다. 이 패키지 밖에 ``@WebServlet`` 등이 붙은 클래스가 있으면
          그 패키지도 적는다(``servlet_scan.plan_scan``). boot WAR면 SpringBootServletInitializer를 상속한다
        - XML 빈 설정은 시작 XML(web.xml contextConfigLocation이 가리키는 것)만 ``legacy-config/``에 복사한다.
          @ImportResource로 가져온다(``legacy_apply._lc_xml_imports``)
        - 기존 main 클래스는 comp에 남기고 후속 작업으로 알린다"""
        L = c.cfg.layout
        src = c.profile.source
        pkg = sanitize_package(src.base_package)
        if not pkg:
            pkg = FALLBACK_PACKAGE
            c.note(f"base package unknown; Application generated in {FALLBACK_PACKAGE}")
            c.profile.warnings.append(f"restructure: base package unknown, used {FALLBACK_PACKAGE}")
        cls = sanitize_identifier(L.application_class_name, "Application")
        pkg_path = pkg.replace(".", "/")
        # comp에 같은 FQCN이 있으면 생성하는 클래스 이름을 바꾼다. 그대로 두면 boot jar와 comp jar에 같은 클래스가 생긴다
        if self._class_taken(c, comp_dirs, pkg, cls):
            cls = "Boot" + cls
            c.note(f"class {pkg}.{L.application_class_name} already exists in comp-jar; generated {cls}")
        servlet = self._servlet_scan(c)
        if servlet:
            # metadata-complete인 WAR는 서버가 어노테이션을 읽지 않았다. 그때는 스캔 범위를 넓히지 않는다
            self._lc_web_model(c)
            found = [] if metadata_complete(c.web_xml_text or "") else annotated_classes(
                f for d in dict.fromkeys([*comp_dirs, boot]) for f in self._java_files(c, d))
            c.servlet_scan = plan_scan(pkg, found)
            if c.servlet_scan.packages:
                c.note("@ServletComponentScan of the generated Application names the packages "
                       f"{', '.join(c.servlet_scan.packages)}: annotated servlets / filters / listeners lie outside {pkg}")
        imports: list[str] = []
        if L.import_xml_bean_configs and self._lc_in_build(c, src.xml_bean_configs):
            # 시작 XML만 바이트 그대로 복사하고(EUC-KR 선언 유지) 복사본만 고친다
            imports = self._lc_xml_imports(c, boot, comp_dirs)
        self._lc_project_sentences(c, boot, comp_dirs)
        text = render("Application.java.j2", package=pkg, class_name=cls, servlet_component_scan=servlet,
                      scan_packages=c.servlet_scan.packages if c.servlet_scan else [],
                      servlet_initializer=c.boot_war,
                      servlet_component_scan_fqcn=SERVLET_COMPONENT_SCAN_FQCN, import_resources=imports,
                      case_type=c.profile.case_type.value if isinstance(c.profile.case_type, CaseType)
                      else str(c.profile.case_type))
        c.write(f"{boot}/src/main/java/{pkg_path}/{cls}.java", text)
        self._main_class_followups(c, boot, comp_dirs, kept_sentence=True)

    def _web_followups(self, c: _Ctx) -> None:
        """web.xml마다 후속 작업 하나를 남긴다. 문구는 실제로 생성한 것에 맞춘다.
        - WebXmlRegistrations를 만들었으면 매핑을 확인하라고 안내한다
        - boot WAR면 web.xml이 참고용으로만 남는다고 쓴다. 실행 jar면 내장 Tomcat이 읽지 않는다고 쓴다
        - @ServletComponentScan 문구는 스캔에 맡긴 클래스가 있을 때만 붙인다.
          스캔은 web.xml을 읽지 않는다"""
        src = c.profile.source
        if c.servlet_scan is not None:
            for line in not_scanned_followups(c.servlet_scan, {r["cls"] for r in c.result.web_xml_registrations or []}):
                c.followup(line)
        scan_note = ("; its @WebServlet / @WebFilter / @WebListener classes are registered by @ServletComponentScan on "
                     "the generated Application" if self._servlet_scan(c) and c.web_plan_annotated else "")
        mode = c.cfg.layout.web_xml_registrations
        paths = self._lc_web_xml_paths(c) if src.web_xml_paths else (
            ["src/main/webapp/WEB-INF/web.xml"] if src.has_web_xml else [])
        for i, p in enumerate(paths):
            loc = c.new_location(p)
            where = ("is kept for reference only (not packaged as the WAR's WEB-INF/web.xml)" if c.boot_war
                     else "is not read by the embedded Tomcat")
            if c.web_xml_class and i == 0:
                c.followup(f"web.xml at {loc} {where}; its servlets / filters / listeners / error pages are "
                           f"registered by the generated {c.web_xml_class} — verify the mappings")
                if c.web_xml_summary:
                    c.followup(c.web_xml_summary)
                continue
            if i == 0 and c.web_plan_done:
                c.followup(f"web.xml at {loc} {where}; its declarations are provided by Spring Boot (DispatcherServlet, "
                           "CharacterEncodingFilter, ContextLoaderListener: the XML contexts are imported into one Boot "
                           f"context) or listed in the other follow-ups{scan_note}")
            else:
                c.followup(f"web.xml at {loc} {where} — register its servlets / filters / listeners as beans"
                           + (" (layout.web_xml_registrations: followup)" if mode != "generate" else "") + scan_note)

    # ------------------------------------------------------------------ web.xml을 WebXmlRegistrations로
    def _web_xml_registrations(self, c: _Ctx, boot: str, comp_dirs: list[str], moved_main: list[str]) -> None:
        """첫 web.xml의 servlet, filter, listener, error page 등록을 boot 모듈의 ``<pkg>.WebXmlRegistrations``로 옮긴다.
        ``layout.web_xml_registrations: generate``일 때만 한다.
        - session-timeout은 boot application.properties의 ``server.servlet.session.timeout``으로 옮긴다
        - 빈으로 등록할 수 없는 항목은 후속 작업으로 남긴다
        - 모두 Boot나 스캔이 처리하면 클래스를 만들지 않는다

        The plan comes from `sbmig.restructure.webxml_registrations.plan_registrations`."""
        from sbmig.analyze.webxml import parse_web_xml

        L = c.cfg.layout
        src = c.profile.source
        web_xmls = self._lc_web_xml_paths(c)
        if L.web_xml_registrations != "generate" or not web_xmls:
            if web_xmls:                               # followup 정책이어도 web.xml 안내 문장은 남긴다
                self._lc_web_xml_sentences(c, boot, web_xmls[0], None)
            return
        asis = web_xmls[0]
        loc = c.new_location(asis)
        if not c.ws.exists(loc):
            c.note(f"web.xml {asis} not found at {loc}; no WebXmlRegistrations generated")
            return
        model = parse_web_xml(c.ws.read(loc), asis)
        if not (model.servlets or model.filters or model.listeners or model.error_pages
                or model.session_timeout_minutes is not None):
            c.web_plan_done = True                     # 선언이 없으면 등록할 것도 없다
            self._lc_web_xml_sentences(c, boot, asis, None)
            return
        rules = load_skip_rules(c.cfg.resolve_path(WEB_XML_RULES))
        search = [d for d in [*comp_dirs, boot] if d]
        cache: dict[str, ClassInfo | None] = {}

        def lookup(fqcn: str) -> ClassInfo | None:
            if fqcn not in cache:
                cache[fqcn] = self._class_info(c, fqcn, search)
            return cache[fqcn]

        web_path = (lambda p: self._jsp_web_path(c, p)) if c.jsp_moved else (lambda p: p)
        # 등록 규칙의 requires 조건을 확인할 정보(분석기가 찾은 라이브러리, as-is pom의 g:a)와 스위치를 준비한다
        LC = self._lc_switches(c)
        poms = [*c.profile.poms, *([c.profile.root_pom] if c.profile.root_pom else [])]
        facts = RegistrationFacts(libraries={lib.name for lib in c.profile.libraries},
                                  artifacts={d.key for pi in poms for d in (pi.dependencies or [])},
                                  filter_properties=bool(LC.filter_properties),
                                  multipart_keys=dict(self._lc_rules(c).multipart_servlet_config))
        plan = plan_registrations(model, rules=rules, lookup=lookup, component_scan=self._servlet_scan(c),
                                  web_path=web_path, war=c.boot_war, facts=facts,
                                  scanned=c.servlet_scan.covers if c.servlet_scan else None)
        c.web_plan_done = True
        c.web_plan_annotated = bool(plan.annotated)
        for n in plan.notes:
            c.note(f"web.xml: {n}")
        for f in plan.followups:
            c.followup(f)
        if plan.properties:
            self._lc_write_props(c, boot, f"web.xml declarations Spring Boot replaces ({asis})",
                                 [(k, v, why) for k, v, why in plan.properties])
        self._lc_web_xml_sentences(c, boot, asis, plan)
        if plan.session_timeout is not None:
            self._session_timeout_prop(c, boot, plan.session_timeout, asis)
        if not plan.has_beans:
            if plan.skipped or plan.annotated:
                c.note(f"web.xml {asis}: every servlet / filter / listener is provided by Spring Boot or "
                       "@ServletComponentScan; no WebXmlRegistrations generated")
            return
        # Application과 같은 패키지에 만든다. 컴포넌트 스캔 범위 안에 있어야 이 @Configuration이 읽힌다
        pkg = sanitize_package(moved_main[0].rsplit(".", 1)[0]) if moved_main and "." in moved_main[0] else None
        pkg = pkg or sanitize_package(src.base_package) or FALLBACK_PACKAGE
        pkg_path = pkg.replace(".", "/")
        cls = WEB_XML_CLASS
        if self._class_taken(c, search, pkg, cls):
            cls = "Sbmig" + cls
        # 버전은 분석이 전환 전 파일에서 읽은 값만 쓴다. 지금 파일의 머리글은 레시피가 고쳐 쓴 것일 수 있다
        asis_spec = src.web_xml_spec if src.web_xml_spec and getattr(src, "web_xml_spec_path", None) == asis else None
        from datetime import date

        from .webxml_registrations import doc_text
        keep_open = self._keep_response_open(c, plan)
        text = render("WebXmlRegistrations.java.j2", package=pkg, class_name=cls, date=date.today().isoformat(),
                      web_xml_path=doc_text(asis), spec=doc_text(asis_spec or ""),
                      servlets=plan.servlets, filters=plan.filters, listeners=plan.listeners,
                      error_pages=plan.error_pages,
                      skipped=[{k: doc_text(v) for k, v in s.items()} for s in plan.skipped],
                      notes=[doc_text(n) for n in plan.notes])
        rel = f"{boot}/src/main/java/{pkg_path}/{cls}.java"
        c.write(rel, text)
        fqcn = f"{pkg}.{cls}"
        c.web_xml_class = fqcn
        # 만든 등록을 기록한다. 실행 끝에 결과 코드에 아직 살아 있는지 비교한다
        c.result.web_xml_file = rel
        c.result.web_xml_registrations = registration_record(plan)
        if keep_open:
            self._write_keep_open(c, boot, pkg, pkg_path, search, fqcn, [str(f.get("name", "")) for f in plan.filters])
        jsp_mapped = self._jsp_pattern_servlets(model, plan)
        if jsp_mapped:
            self._write_jsp_mapping(c, boot, pkg, pkg_path, search, fqcn, jsp_mapped)
        if "web-xml-registered" not in c.result.flags:
            c.result.flags.append("web-xml-registered")
        skipped = [f"{s['cls'].rsplit('.', 1)[-1]} ({s['reason']})" for s in plan.skipped]
        # jsp-file servlet은 요약에서 반복하지 않는다. 각자 후속 작업이 따로 있다
        c.web_xml_summary = (
            f"web.xml{f' ({asis_spec})' if asis_spec else ''} → {cls}: {len(plan.servlets)} servlet(s), "
            f"{len(plan.filters)} filter(s), {len(plan.listeners)} listener(s), {len(plan.error_pages)} error page(s)"
            + (f"; skipped: {', '.join(skipped)}" if skipped else ""))
        c.note(f"web.xml {asis} → {rel} ({len(plan.servlets)} servlet(s), {len(plan.filters)} filter(s), "
               f"{len(plan.listeners)} listener(s), {len(plan.error_pages)} error page(s))")
        try:
            c.ws.journal({"event": "web_xml_registrations", "path": asis, "spec": model.spec,
                          "servlets": len(plan.servlets), "filters": len(plan.filters),
                          "listeners": len(plan.listeners), "error_pages": len(plan.error_pages),
                          "skipped": [s["cls"] for s in plan.skipped],
                          "jsp_file_servlets": list(plan.jsp_file_servlets), "class": fqcn})
        except (OSError, AttributeError) as e:  # pragma: no cover - journal unavailable (tests without a run dir)
            log.debug("journal web_xml_registrations skipped: %s", e)

    def _write_keep_open(self, c: _Ctx, boot: str, pkg: str, pkg_path: str, search: list[str], registrations: str,
                         filters: list[str]) -> None:
        """forward 뒤 응답을 열어 두는 설정 클래스를 생성하고, WAR면 외부 Tomcat용 ``META-INF/context.xml``도 쓴다.
        이미 그 자리에 context.xml이 있으면 고치지 않고 안내 줄에서 속성을 더해 달라고 한다.

        The class is a separate `@Configuration` with `@ConditionalOnClass(name = …TomcatContextCustomizer)`: the
        condition is read from the class's metadata, so an external Tomcat (no `spring-boot-tomcat`, which an
        executable WAR holds only in `WEB-INF/lib-provided`) never loads it; the registration class holds no Tomcat
        type. A WAR gets `<boot>/src/main/webapp/META-INF/context.xml` (the WAR's root `META-INF/context.xml`).
        Contract: `docs/INTERFACES.md` "v2.1z-dd"."""
        from datetime import date

        def taken(name: str) -> bool:
            return self._class_taken(c, search, pkg, name)

        cls = free_class_name(KEEP_OPEN_CLASS, taken)  # 두 이름이 다 있으면 프로젝트 파일을 덮어쓰지 않는다
        rel = f"{boot}/src/main/java/{pkg_path}/{cls}.java" if cls else ""
        if cls:
            c.write(rel, keep_open_source(pkg, cls, filters, registrations, war=bool(c.boot_war),
                                          date=date.today().isoformat()))
            c.result.web_xml_safeguard = rel
            # 쓴 그대로의 바이트를 기록한다. 실행 끝에 이 값과 다르면 바뀐 것이다
            c.result.web_xml_safeguard_sha256 = digest(c.ws.abs(rel).read_bytes())
            self._safeguard_row(c, "keep-open", rel, KEEP_OPEN_BEAN)
        context = ""
        own_context = False
        if c.boot_war:
            context = f"{boot}/src/main/webapp/META-INF/context.xml"
            if c.ws.exists(context):
                own_context = True                      # 프로젝트의 context.xml은 고치지 않는다
            else:
                c.write(context, KEEP_OPEN_CONTEXT_XML)
                self._safeguard_row(c, "context-xml", context, "")
        names = listed_filters(filters)
        ext = f"; {context} sets the same for an external Tomcat 11" if context and not own_context else ""
        if cls:
            c.note(f"{rel} keeps the embedded Tomcat from finishing the response after a forward (web.xml filter(s) "
                   f"{names})" + ext)
        else:
            c.note(f"no class keeps the embedded Tomcat from finishing the response after a forward: {KEEP_OPEN_CLASS} "
                   f"and Sbmig{KEEP_OPEN_CLASS} are both taken in {pkg}" + ext)
        c.followup(keep_open_followup(filters, f"{pkg}.{cls}" if cls else "", war=bool(c.boot_war),
                                      own_context=context if own_context else "", package=pkg))
        if context and not own_context:
            # as-is의 META-INF/context.xml 안내가 있으면, 생성한 context.xml을 덮어쓰지 말라는 말을 그 줄에 더한다
            c.result.manual_followups[:] = [
                x + context_xml_generated_tail(context) if x.startswith(ASIS_CONTEXT_XML_PREFIX) else x
                for x in c.result.manual_followups]

    @staticmethod
    def _safeguard_row(c: _Ctx, kind: str, rel: str, bean: str) -> None:
        """방금 쓴 보완 파일 하나를 기록한다. 실행 끝에 이 파일이 쓴 그대로인지 바이트로 비교한다.

        Same row shape as `UpgradeInfo.safeguards` (docs/INTERFACES.md "v2.1z-di"); only files this run wrote."""
        c.result.safeguards.append({"kind": kind, "path": rel, "bean": bean,
                                    "sha256": digest(c.ws.abs(rel).read_bytes())})

    @staticmethod
    def _jsp_pattern_servlets(model: Any, plan: Any) -> list[tuple[str, list[str]]]:
        """생성 클래스가 등록하는 web.xml 서블릿 가운데 ``*.jsp`` / ``*.jspx``에 매핑된 것을 (이름, 패턴) 목록으로 반환한다.
        내장 Tomcat에서는 이 패턴을 일반 등록만으로 매핑할 수 없다. 목록이 있으면 매핑용 보완 클래스를 따로 만든다.

        Only servlets the generated class registers (`plan.servlets`, matched by the name literal); a servlet left
        to Spring Boot or to `@ServletComponentScan` is not one. Contract: docs/INTERFACES.md "v2.1z-dh"."""
        return jsp_pattern_servlets(model, plan.servlets)

    def _write_jsp_mapping(self, c: _Ctx, boot: str, pkg: str, pkg_path: str, search: list[str], registrations: str,
                           servlets: list[tuple[str, list[str]]]) -> None:
        """프로젝트 서블릿이 ``*.jsp``를 받도록 내장 Tomcat의 JSP 서블릿을 바꿀 수 있게 하는 설정 클래스를 만든다.
        내장 서버가 Tomcat이 아니거나 Spring Boot 4가 아니거나 두 클래스 이름이 다 쓰여 있으면 만들지 않고 안내한다.

        Spring Boot 4's `TomcatServletWebServerFactory.addJspServlet` maps `*.jsp` / `*.jspx` to its `jsp` wrapper
        without `setOverridable(true)`; Tomcat's `ApplicationServletRegistration.addMapping` then returns the pattern
        as a conflict and maps nothing, and `ServletRegistrationBean.configure` drops the returned set (measured with
        javap on spring-boot 4.1.0 / tomcat-embed-core 11.0.22). The generated `TomcatContextCustomizer` marks the
        wrapper overridable before the registrations run, as a plain Tomcat's global web.xml does. Guarded like
        `KeepResponseOpenAfterForward` (`@ConditionalOnClass(name = …)`). The bean method's name differs from the
        class's own bean name (same names fail with `BeanDefinitionOverrideException`). Contract:
        docs/INTERFACES.md "v2.1z-dh"."""
        from datetime import date

        names = [n for n, _ in servlets]
        pats = jsp_patterns(servlets)
        boot_v = str(self._run_boot(c) or "")
        # Boot 메이저를 먼저 본다. 4가 아니면 pom을 읽지 않는다
        why = server_block(boot_v, True) or server_block(boot_v, self._embedded_tomcat(c))
        cls = ""
        if not why:
            def taken(name: str) -> bool:
                return self._class_taken(c, search, pkg, name)
            cls = free_class_name(JSP_MAPPING_CLASS, taken)
            if not cls:
                why = f"the class names {JSP_MAPPING_CLASS} and Sbmig{JSP_MAPPING_CLASS} are both taken in {pkg}"
        if cls:
            rel = f"{boot}/src/main/java/{pkg_path}/{cls}.java"
            c.write(rel, jsp_mapping_source(pkg, cls, names, pats, registrations, date=date.today().isoformat()))
            self._safeguard_row(c, "jsp-mapping", rel, JSP_MAPPING_BEAN)
            c.note(f"{rel} lets the web.xml servlet(s) {', '.join(names)} take {', '.join(pats)} from the embedded "
                   "Tomcat's JSP servlet")
        c.followup(jsp_mapping_followup(names, pats, f"{pkg}.{cls}" if cls else "", why))
        try:
            c.ws.journal({"event": "jsp_pattern_servlet", "servlets": names, "patterns": pats,
                          "class": f"{pkg}.{cls}" if cls else None, "why": why or None})
        except (OSError, AttributeError) as e:  # pragma: no cover - journal unavailable (tests without a run dir)
            log.debug("journal jsp_pattern_servlet skipped: %s", e)

    def _keep_response_open(self, c: _Ctx, plan: Any) -> bool:
        """생성 클래스에 응답을 forward 뒤에도 열어 두는 빈을 넣을지 반환한다.
        web.xml 필터를 하나 이상 등록하고, 내장 서버가 Tomcat이고, 이번 실행의 Spring Boot 메이저가 4일 때만 넣는다.

        Tomcat 11 (`StandardContext.suspendWrappedResponseAfterForward`, true since 11; false in 10.1, unset in 9)
        finishes the real response when a forward returns, so a filter that writes after `chain.doFilter` (SiteMesh)
        sends an empty page. The bean type `org.springframework.boot.tomcat.TomcatContextCustomizer` is the Spring
        Boot 4 one (`spring-boot-tomcat`). Another server (`other_server`: the pom model declares Jetty / Undertow or
        excludes the Tomcat starter) or another Boot major: nothing. Contract: `docs/INTERFACES.md` "v2.1z-dd"."""
        if not plan.filters or server_block(str(self._run_boot(c) or ""), True):
            return False                                # pom은 필터가 있고 Boot 4일 때만 읽는다
        return keep_open_needed(plan.filters, str(self._run_boot(c) or ""), self._embedded_tomcat(c))

    @staticmethod
    def _embedded_tomcat(c: _Ctx) -> bool:
        """프로젝트 pom이 Maven이 읽는 대로 Jetty나 Undertow를 선언하거나 Tomcat starter를 빼면 False, 아니면 True를 반환한다.
        주석, 기본으로 켜지지 않는 프로필, dependencyManagement의 exclusion은 보지 않는다.

        Read from the pom model (`PomEditor`): the `<dependencies>` of the project and of profiles active by default,
        and their `<exclusions>`. An artifactId that still holds an unresolved `${…}` is not another server."""
        for rel in c.ws.pom_files():
            try:
                ed = PomEditor(c.ws.abs(rel))
            except Exception:  # noqa: BLE001 - 읽지 못한 pom은 판단에 쓰지 않는다
                continue
            if other_server(ed):
                return False
        return True

    def _class_info(self, c: _Ctx, fqcn: str, dirs: list[str]) -> ClassInfo | None:
        """web.xml에 있는 클래스의 프로젝트 소스를 ``dirs`` 아래에서 찾아 ClassInfo를 반환한다.
        target/ 아래는 보지 않는다. 프로젝트 소스가 없으면(라이브러리 클래스) None을 반환한다."""
        outer = fqcn.split("$", 1)[0]
        pkg, _, simple = outer.rpartition(".")
        for d in dirs:
            base = c.ws.abs(d)
            if not base.is_dir():
                continue
            for f in base.rglob(f"{simple}.java"):
                if is_build_output_path(c.ws.rel(f), c.ws.root):
                    continue
                text = f.read_text(encoding="utf-8", errors="replace")
                m = PACKAGE_RE.search(text)
                if (m.group(1) if m else "") != pkg:
                    continue
                return ClassInfo(path=c.ws.rel(f),
                                 annotated=bool(re.search(r"@(?:[\w.]+\.)?Web(?:Servlet|Filter|Listener)\b", text)),
                                 http_servlet="$" not in fqcn and bool(
                                     re.search(r"\bextends\s+(?:[\w.]+\.)?HttpServlet\b", text)))
        return None

    def _session_timeout_prop(self, c: _Ctx, boot: str, minutes: int, asis: str) -> None:
        """web.xml의 session-timeout(분)을 ``server.servlet.session.timeout=<n>m``으로 옮긴다.
        값은 boot 모듈의 application.properties에 쓴다. boot 리소스에 이미 설정돼 있으면 그대로 둔다."""
        res = f"{boot}/src/main/resources"
        key = "server.servlet.session.timeout"
        for f in self._boot_resource_files(c, res):
            if key in c.ws.read(f):
                c.note(f"{key} already configured in {f}; web.xml session-timeout {minutes} left unchanged")
                return
        self._append_props(c, f"{res}/application.properties",
                           [f"# sbmig: web.xml session-config ({asis})", f"{key}={minutes}m"])
        c.note(f"{key}={minutes}m written to {res}/application.properties (web.xml session-timeout)")

    def _append_props(self, c: _Ctx, rel: str, lines: list[str]) -> None:
        """properties 파일 끝에 줄을 덧붙인다.
        기존 줄 끝 문자를 따르고 기존 내용과는 빈 줄로 구분한다.
        새 파일이면 생성 파일로 기록한다."""
        existed = c.ws.exists(rel)
        text = c.ws.read(rel) if existed else ""
        nl = "\r\n" if "\r\n" in text else "\n"
        sep = "" if not text or text.endswith(("\n", "\r")) else nl
        c.write(rel, text + sep + (nl if text.strip() else "") + nl.join(lines) + nl, generated=not existed)

    def _packaging_followups(self, c: _Ctx, asis_packaging: str) -> None:
        """패키징에 관한 후속 작업을 남긴다.
        boot가 WAR인 이유(overlay, JSP), as-is WAR를 실행 jar로 바꾼 사실, 바뀌는 context path를 알린다."""
        if c.boot_war and not c.jsp_moved and c.overlay_carry:
            c.followup(f"boot module {c.boot_rel} packaged as an executable WAR (java -jar runs the embedded Tomcat; an external "
                       f"Tomcat works too): the WAR overlay(s) {', '.join(g.coordinates for _, g in c.war_overlays)} carry web content")
        elif c.boot_war:
            c.followup("boot module packaged as an executable WAR (java -jar runs the embedded Tomcat; an external Tomcat works "
                       f"too); JSPs are served from the front jar (META-INF/resources) — {c.boot_rel}, {c.front_rel}")
        elif asis_packaging == "war":
            c.followup(f"WAR packaging converted to executable jar ({c.boot_rel})")
        # as-is WAR가 배포되던 context path(/파일 이름)는 java -jar로 실행하면 /가 된다. 그래서 안내한다
        if asis_packaging == "war" and not c.ear_roots and self._lc_switches(c).handover_sentences:
            name = c.asis_war_name or c.asis_final_name or (
                f"{c.profile.root_pom.artifact_id}-{c.profile.root_pom.version}"
                if c.profile.root_pom and c.profile.root_pom.version else c.name)
            if "${" not in name:
                c.followup(f"the as-is WAR {name}.war was served under the context path /{name} on Tomcat (unless "
                           f"deployed as ROOT); java -jar serves it at / — set server.servlet.context-path=/{name} in "
                           f"{c.boot_rel}/src/main/resources/application.properties if the URLs must stay")

    # ------------------------------------------------------------------ 모듈 이름
    @staticmethod
    def _resolve_names(c: _Ctx, root: PomEditor | None) -> None:
        """모듈 이름에 쓸 ``{name}``과 모듈 경로를 정한다.
        ``layout.project_name``, 루트 pom 속성 ``sbmig.project-name``, 루트 artifactId 순으로 찾는다.
        모듈 경로는 ``layout.module_path``를 따른다.
        기본값은 루트 바로 아래 ``{name}-boot`` / ``{name}-back`` / ``{name}-front``다."""
        L = c.cfg.layout
        aid = (root.artifact_id() if root is not None else None) or \
            (c.profile.root_pom.artifact_id if c.profile.root_pom else None) or c.profile.name
        prop = ((root.get_property(NAME_PROP) or "").strip() if root is not None else "") or None
        c.name = L.project_name or prop or aid or "app"
        c.boot_rel = L.module_path("boot", c.name) or "boot"
        c.comp_rel = L.module_path("comp", c.name) or "back"
        c.front_rel = L.module_path("front", c.name)

    @staticmethod
    def _module_tops(c: _Ctx) -> list[str]:
        """회사 모듈 경로의 최상위 디렉토리 목록을 반환한다.
        소스 루트를 고를 때 이 디렉토리는 뺀다. 회사 모듈 디렉토리를 다시 옮기지 않기 위해서다."""
        return [p.split("/")[0] for p in (c.boot_rel, c.comp_rel, c.front_rel) if p]

    @staticmethod
    def _layout_modules(c: _Ctx) -> list[str]:
        """루트 <modules> 목록을 반환한다.
        순서는 back, front(있을 때), boot다. boot가 back과 front에 의존하기 때문이다."""
        return [c.comp_rel, *([c.front_rel] if c.front_made and c.front_rel else []), c.boot_rel]

    @staticmethod
    def _front_lib(c: _Ctx, coords: GAV) -> list[GAV]:
        """boot 모듈의 의존성에 넣을 front 모듈(``<root>-front``, 정적 파일과 JSP)의 좌표를 반환한다.
        front 모듈을 만들지 않았으면 빈 목록이다."""
        if not c.front_made:
            return []
        return [GAV(group_id="${project.groupId}", artifact_id=coords.artifact_id + FRONT_ARTIFACT_SUFFIX,
                    version="${project.version}")]

    @staticmethod
    def _mandatory_in_root(c: _Ctx) -> bool:
        """필수 사내 아티팩트를 루트 pom에 두면 True를 반환한다.
        ``artifacts.mandatory_target: root``(회사 기본값)면 참이다. 아니면 각 모듈 pom에 둔다."""
        return getattr(c.cfg.artifacts, "mandatory_target", "root") == "root"

    def _record_modules(self, c: _Ctx, existing: bool = False) -> None:
        """실제로 있는 boot / comp / front 모듈 경로와 boot 패키징(jar / war)을 결과에 기록한다.
        보고서와 구조 검토가 이 값을 쓴다.
        이미 재구성된 프로젝트면 front 파일 수도 센다."""
        r = c.result
        for attr, rel in (("boot_module", c.boot_rel), ("comp_module", c.comp_rel), ("front_module", c.front_rel)):
            if rel and c.ws.exists(f"{c.p(rel)}/pom.xml"):
                setattr(r, attr, c.p(rel))
        if r.boot_module:
            try:
                r.boot_packaging = PomEditor(c.ws.abs(f"{r.boot_module}/pom.xml")).packaging()
            except PomEditError:
                r.boot_packaging = None
        if existing and r.front_module:
            front = c.ws.abs(r.front_module)
            r.front_files = sum(1 for f in front.rglob("*") if f.is_file() and f.name != "pom.xml")

    # ------------------------------------------------------------------ front 모듈
    def _web_layout(self, c: _Ctx, eds: list[PomEditor]) -> tuple[list[tuple[str, str]], list[str]]:
        """as-is pom에서 (web root 목록, classpath 디렉토리 목록)을 구한다.
        - web root: 기본 ``src/main/webapp``, warSourceDirectory, <webResources> 디렉토리. (디렉토리, 웹 경로 접두사) 쌍이다
        - classpath: source / script source / <resources> 디렉토리
        ``../`` 디렉토리는 ``_comp_dir``로 바꾸고, 바꿀 수 없으면 뺀다.

        The web-path prefix is "" for warSourceDirectory and the `targetPath` for `<webResources>`. Sources
        were folded into the comp module at the same relative paths, so module-relative = comp-relative."""
        roots: list[tuple[str, str]] = [(DEFAULT_WEBAPP, "")]
        keep: list[str] = []
        for ed in eds:
            text = ed.to_string()
            for w in pom_web_dirs(text, allow_parent=True):
                d = self._comp_dir(c, ed, w.dir)
                # WEB-INF/classes로 복사하던 webResources는 웹 콘텐츠가 아니다. 없는 것처럼 정한다
                if classes_sub(w.target) is not None:
                    continue
                if d and all(d != x for x, _ in roots):
                    roots.append((d, w.target))
            for d in pom_build_dirs(text, allow_parent=True):
                d = self._comp_dir(c, ed, d)
                if d and d not in keep:
                    keep.append(d)
        return roots, keep

    def _library_named_paths(self, c: _Ctx, comp: str, roots: list[tuple[str, str]]) -> dict[str, str]:
        """웹 경로에 복사할 라이브러리 설정 파일이 가리키는 ``WEB-INF/…`` 경로와 그 파일의 as-is 경로를 반환한다.
        경로마다 처음 가리킨 파일을 쓴다. 없으면 빈 사전이다."""
        out: dict[str, str] = {}
        for wdir, target in roots:
            wabs = c.ws.abs(f"{comp}/{wdir}")
            if not wabs.is_dir():
                continue
            for f in sorted(x for x in wabs.rglob("*") if x.is_file() and x.suffix.lower() == ".xml"):
                rel = f.relative_to(wabs).as_posix()
                if is_build_output_path(c.ws.rel(f), c.ws.root):
                    continue
                web = posixpath.normpath(f"{target}/{rel}") if target else rel
                top, _, sub = web.partition("/")
                if top != "WEB-INF" or not sub or sub.startswith(("lib/", "classes/")) \
                        or not library_webinf_xml(f, sub):
                    continue
                for value in webinf_named_paths(f):
                    out.setdefault(value, c.old_location(c.ws.rel(f)))
        return out

    def _webinf_keep(self, c: _Ctx, comp: str, roots: list[tuple[str, str]]) -> None:
        """WEB-INF 아래 JSP를 옮기지 않아야 하는 이유를 찾아 ``c.kept_tops``와 ``c.kept_refs``를 정한다.
        이유가 하나라도 있으면 WEB-INF/jsp 밖의 JSP를 하나도 옮기지 않는다. 옮길 JSP가 없으면 아무것도 읽지 않는다.

        One decision per front module (every WAR module was merged into `comp` before): splitting what used to
        move together breaks a view prefix over several folders and relative includes between folders, so the
        answer is all or nothing (`KEEP_ALL` in `c.kept_tops`, read by `kept_top`). Reasons, each only when it
        names something that would move (a top folder holding a JSP at web path `WEB-INF/<top>/…` outside
        `WEB-INF/jsp`, or a JSP file directly under `WEB-INF`; folders are judged by WEB paths, so a `targetPath`
        root counts): a copied library configuration file names it; a string literal of a `.java` file of the
        upload outside Maven's test sources, an absolute path in a JSP / tag file or a `web.xml` param-value names it
        (a file the build does not compile also counts: wrongly taken evidence only keeps the layout, wrongly
        skipped evidence breaks pages);
        such a literal ends at `WEB-INF/` or is `/WEB-INF` (the path is built at run time). Paths under
        `WEB-INF/jsp`, `classes`, `lib` are no reasons. Contract: docs/INTERFACES.md "v2.1z-dg"."""
        c.kept_tops, c.kept_refs = {}, None
        tops: set[str] = set()
        files: set[str] = set()
        pages: list[tuple[str, Path]] = []
        web_xmls: list[tuple[str, Path]] = []
        for wdir, target in roots:
            wabs = c.ws.abs(f"{comp}/{wdir}")
            if not wabs.is_dir():
                continue
            for f in sorted(x for x in wabs.rglob("*") if x.is_file()):
                rel_ws = c.ws.rel(f)
                if is_build_output_path(rel_ws, c.ws.root):
                    continue
                rel = f.relative_to(wabs).as_posix()
                web = posixpath.normpath(f"{target}/{rel}") if target else rel
                parts = web.split("/")
                if web == "WEB-INF/web.xml":
                    web_xmls.append((c.old_location(rel_ws), f))
                if f.name.lower().endswith(webinf_refs.PAGE_EXT):
                    pages.append((c.old_location(rel_ws), f))
                if parts[0] != "WEB-INF" or len(parts) < 2 or not f.name.lower().endswith(JSP_EXTS) \
                        or parts[1] in webinf_refs.NOT_KEPT:
                    continue
                (tops if len(parts) >= 3 else files).add(parts[1])
        if not tops and not files:
            return
        moving = tops | files
        reasons = webinf_refs.KeepReasons()
        for value, lib in self._library_named_paths(c, comp, roots).items():
            parts = value.split("/")
            if len(parts) >= 2 and parts[1] in moving and lib not in reasons.libs:
                reasons.libs.append(lib)
        base = c.base.rstrip("/")
        # 테스트 소스가 아닌 java 파일은 모두 읽는다. 빌드가 컴파일하지 않는 파일이 근거가 되어도 JSP가 제자리에 남을 뿐이다
        java = [(c.old_location(r), c.ws.abs(r)) for r in c.ws.java_files()
                if not (base and not r.startswith(base + "/")) and not is_test_source(r)]
        refs = webinf_refs.scan(java, pages, web_xmls)
        for name, where in refs.tops.items():
            if name in moving:
                reasons.targets.append(f"/WEB-INF/{name}")
                reasons.files += [w for w in where if w not in reasons.files]
        reasons.runtime = list(refs.runtime)
        reasons.targets.sort()
        if refs.incomplete:
            c.note("the search for paths under /WEB-INF/ in the project's own code stopped at its size limit; "
                   "what it did not reach was not taken into account")
        if reasons.found:
            c.kept_tops = {KEEP_ALL: ""}
            c.kept_refs = reasons

    def _populate_front(self, c: _Ctx, comp: str, boot: str, coords: GAV,
                        eds: list[PomEditor] | None = None) -> None:
        """웹 리소스를 comp에서 front 모듈(``{name}-front``)로 옮긴다.
        웹 리소스가 없으면 front 모듈을 만들지 않는다.
        - WEB-INF 아래 JSP는 ``<front_jsp_dir>``로, 설정 파일은 boot의 ``asis-webinf/``로, 나머지는 front jar의
          ``META-INF/resources/WEB-INF/``로 옮긴다.
          lib/, classes/, web root의 META-INF/는 comp에 남긴다
        - WEB-INF 밖 JSP는 URL이 유지되도록 front jar의 ``META-INF/resources/`` 루트로 옮긴다
        - web root 안의 <resource> / sourceDirectory 파일은 comp에 남긴다.
          ``layout.front_copy_resource_dirs``면 front static에도 복사한다
        - 나머지는 ``<front_static_dir>/<웹 경로>``로 옮긴다. ``src/main/resources``의 static, public, templates는
          front의 같은 경로로 옮긴다
        대상 경로에 이미 파일이 있으면 옮기지 않고 후속 작업으로 남긴다.
        ``c.front_made`` / ``c.jsp_moved`` / ``c.jstl`` / ``c.boot_war``를 정하고 front pom을 쓴다.

        Web roots come from `_web_layout` (`eds` = the as-is poms). Inside a web root, per file, first match
        wins:
        (1) `WEB-INF/**` and `META-INF/**` (web path); (2) JSPs; (3) a file below a `<resource>` /
        `sourceDirectory` that lies inside the web root is classpath content whatever its extension (Excel,
        template XML, media); the copied `<resources>` entry keeps pointing at it, static-web-extension files
        kept this way get a follow-up when not copied; (4) everything else. A JSP under WEB-INF outside
        `WEB-INF/jsp` keeps its path under the JSP dir (`WEB-INF/views/a.jsp` -> `jsp/views/a.jsp`);
        `WEB-INF/tags/**` and `*.tld` keep their web path. In a Boot split (`c.boot_split`) JSPs keep their
        web path, since the app's view prefix already names it."""
        L = c.cfg.layout
        if not c.front_rel:
            return
        front = c.p(c.front_rel)
        static_dst = f"{front}/{L.front_static_dir.strip('/')}"
        jsp_dir = L.front_jsp_dir.strip("/")
        jsp_dst = f"{front}/{jsp_dir}"
        i = jsp_dir.find("META-INF/resources")
        # JSP 디렉토리 설정에서 META-INF/resources 위치를 뽑아낸다. Servlet 3에서는 jar의 이 폴더가 웹 루트처럼 서비스된다
        meta_dst = f"{front}/{jsp_dir[:i + len('META-INF/resources')]}" if i >= 0 else static_dst
        stash = f"{boot}/src/main/resources/{WEBINF_STASH}"
        plan: list[tuple[str, str, str, str]] = []      # (src, dst, 종류 static | jsp | webinf | copy, 웹 경로)
        left: list[str] = []
        kept_web: list[str] = []                        # classpath 리소스로 남긴 정적 웹 확장자 파일
        kept_res = 0
        copy_res = bool(getattr(L, "front_copy_resource_dirs", True))
        roots, keep = self._web_layout(c, list(eds or ()))
        web_dirs = [f"{comp}/{d}" for d, _ in roots]
        # 웹 경로에 복사할 라이브러리 설정 파일이 가리키는 /WEB-INF/ 경로. 그 아래 JSP는 옮기지 않는다
        # 라이브러리 설정 파일이나 프로젝트 코드가 WEB-INF 경로를 가리키면 WEB-INF 아래 JSP를 하나도 옮기지 않는다
        if c.boot_split and i >= 0:
            c.kept_tops, c.kept_refs = {}, None
        else:
            self._webinf_keep(c, comp, roots)
        kept_n = 0                                      # 자리를 지킨 WEB-INF 아래 JSP 수
        for wdir, target in roots:
            webapp = f"{comp}/{wdir}"
            wabs = c.ws.abs(webapp)
            if not wabs.is_dir():
                continue
            inner = [k for k in keep if k.startswith(wdir + "/")]
            for f in sorted(x for x in wabs.rglob("*") if x.is_file()):
                rel = f.relative_to(wabs).as_posix()
                if is_build_output_path(c.ws.rel(f), c.ws.root):
                    continue
                web = posixpath.normpath(f"{target}/{rel}") if target else rel
                top, _, sub = web.partition("/")
                src = f"{webapp}/{rel}"
                if top == "WEB-INF" and sub:
                    # Boot 앱을 나눌 때는 JSP의 웹 경로를 바꾸지 않는다. 앱의 spring.mvc.view.prefix가 그 경로를 쓴다
                    if sub.lower().endswith(JSP_EXTS) and c.boot_split and i >= 0:
                        plan.append((src, f"{meta_dst}/WEB-INF/{sub}", "jsp", web))
                    elif sub.lower().endswith(JSP_EXTS) and not sub.startswith("jsp/") \
                            and kept_top(c.kept_tops, web) is not None:
                        # 라이브러리 설정 파일이 이 경로를 가리킨다. 웹 경로를 바꾸지 않고 front jar의 같은 경로에 둔다
                        plan.append((src, f"{meta_dst}/WEB-INF/{sub}", "jsp", web))
                    elif sub.lower().endswith(JSP_EXTS):
                        under = sub.removeprefix("jsp/")
                        plan.append((src, f"{jsp_dst}/{under}", "jsp", web))
                    elif sub.startswith("tags/") or sub.lower().endswith(".tld"):
                        plan.append((src, f"{meta_dst}/WEB-INF/{sub}", "jsp", web))
                    # WEB-INF/lib의 jar와 classes는 옮기지 않는다. Maven 의존성이나 소스로 바꿔야 한다
                    elif sub.startswith(("lib/", "classes/")):
                        left.append(src)
                    # 설정이 아닌 WEB-INF 파일은 같은 웹 경로로 옮긴다. 그래야 include / forward 경로가 유지된다
                    # 설정 파일만 boot 보관 폴더로 보낸다
                    elif posixpath.splitext(sub)[1].lower() not in WEBINF_CONFIG_EXTS:
                        plan.append((src, f"{meta_dst}/WEB-INF/{sub}", "static", web))
                    else:
                        # Spring 빈 파일이 아닌 XML은 라이브러리가 웹 경로로 읽는다. 같은 웹 경로에도 복사해 둔다
                        if library_webinf_xml(wabs / rel, sub):
                            plan.append((src, f"{meta_dst}/WEB-INF/{sub}", "webpath", web))
                        plan.append((src, f"{stash}/{sub}", "webinf", web))
                elif top == "META-INF" and sub:
                    left.append(src)
                elif web.lower().endswith(JSP_EXTS):
                    plan.append((src, f"{meta_dst}/{web}", "jsp", web))
                # web root 안의 <resource> 디렉토리(예: STATIC/resources)는 확장자와 상관없이 comp에 남긴다
                # classpath로 읽는 코드가 있을 수 있다
                elif any(f"{wdir}/{rel}".startswith(k + "/") for k in inner):
                    kept_res += 1
                    if posixpath.splitext(rel)[1].lstrip(".").lower() in WEB_STATIC_EXTENSIONS:
                        kept_web.append(src)
                    # 페이지가 링크할 수도 있으므로 front static의 같은 웹 경로에도 복사한다
                    if copy_res:
                        plan.append((src, f"{static_dst}/{web}", "copy", web))
                else:
                    plan.append((src, f"{static_dst}/{web}", "static", web))
        res_dirs = BOOT_WEB_RESOURCE_DIRS if c.boot_split else WEB_RESOURCE_DIRS
        for d in res_dirs:
            rabs = c.ws.abs(f"{comp}/src/main/resources/{d}")
            if not rabs.is_dir():
                continue
            for f in sorted(x for x in rabs.rglob("*") if x.is_file()):
                rel = f.relative_to(rabs).as_posix()
                plan.append((f"{comp}/src/main/resources/{d}/{rel}", f"{front}/src/main/resources/{d}/{rel}",
                             "static", rel))
        # 옮길 웹 리소스가 없으면(WEB-INF 설정 파일만 있는 경우 포함) front 모듈을 만들지 않고 아무것도 옮기지 않는다
        if not any(k in ("static", "jsp", "copy") for _, _, k, _ in plan):
            return
        taken: set[str] = set()
        moved = {"static": 0, "jsp": 0, "webinf": 0, "copy": 0, "webpath": 0}
        jsp_files = 0                                  # 실제로 옮긴 JSP 수. 충돌로 남긴 것은 세지 않는다
        clash: list[str] = []
        jsp_relocated: list[str] = []
        for src, dst, kind, web in plan:
            # 대상 경로가 겹치거나 이미 파일이 있으면 덮어쓰지 않고 사람이 합치도록 후속 작업으로 남긴다
            if dst in taken or c.ws.exists(dst):
                clash.append(src)
                continue
            taken.add(dst)
            if kind == "jsp" and dst.startswith(jsp_dst + "/"):
                text = c.ws.abs(src).read_text(encoding="utf-8", errors="replace")
                c.jstl = c.jstl or bool(JSTL_URI_RE.search(text))
                web_old = "/" + web
                # WEB-INF/jsp 밖에 있던 JSP는 웹 경로가 바뀐다. include / forward 경로를 고치라는 후속 작업에 넣는다
                if not web_old.startswith("/WEB-INF/jsp/"):
                    jsp_relocated.append(web_old)
            elif kind == "jsp" and src.lower().endswith(JSP_EXTS):
                c.jstl = c.jstl or bool(JSTL_URI_RE.search(c.ws.abs(src).read_text(encoding="utf-8",
                                                                                    errors="replace")))
            if kind in ("copy", "webpath"):
                c.copy(src, dst, counted=kind == "copy")
            else:
                c.move(src, dst)
            moved[kind] += 1
            if kind == "jsp" and not dst.startswith(jsp_dst + "/") and web.lower().endswith(JSP_EXTS) \
                    and kept_top(c.kept_tops, web) is not None:
                kept_n += 1
            if kind == "jsp" and src.lower().endswith(JSP_EXTS):
                jsp_files += 1
        for d in (*web_dirs, *(f"{comp}/src/main/resources/{x}" for x in res_dirs)):
            self._prune_empty_dirs(c, d)
        c.front_made = True
        c.jsp_moved = jsp_files
        c.result.front_files = moved["static"] + moved["jsp"] + moved["copy"]
        # JSP가 있고 jsp_boot_packaging이 war면 boot 모듈을 실행형 WAR로 만든다. 실행 jar는 JSP를 서비스하지 못한다
        # WAR overlay 때문에 이미 참일 수도 있다
        c.boot_war = c.boot_war or (c.jsp_moved > 0 and L.jsp_boot_packaging == "war")
        self._write_front_pom(c, coords, front)
        custom = [d for d, _ in roots
                  if d != DEFAULT_WEBAPP and any(s_.startswith(f"{comp}/{d}/") for s_, _, _, _ in plan)]
        c.note(f"front module {front}: {moved['static']} static web file(s) → {L.front_static_dir}, "
               f"{moved['jsp'] - kept_n} JSP file(s) → {L.front_jsp_dir} (META-INF/resources of the front jar)"
               + (f", {kept_n} kept at their web path" if kept_n else "")
               + (f"; {moved['webinf']} other WEB-INF file(s) (web.xml, XML configs) → {stash}" if moved["webinf"]
                  else "")
               + (f"; {moved['copy']} file(s) of <resource> dir(s) inside the web root copied to {L.front_static_dir} "
                  f"at their web path (the classpath copies stay in {comp})" if moved["copy"] else "")
               + (f"; web root(s) from maven-war-plugin: {', '.join(custom)}" if custom else ""))
        if moved["webpath"]:
            copied = [w for s_, d_, k, w in plan if k == "webpath" and d_ in taken]
            listed = ", ".join(copied[:10]) + (f" and {len(copied) - 10} more" if len(copied) > 10 else "")
            c.note(f"{moved['webpath']} WEB-INF XML file(s) that are no Spring bean files (a library reads them from "
                   f"its web path) also copied to {meta_dst}/WEB-INF/: {listed}")
        if kept_n and c.kept_refs is not None:
            line = webinf_refs.keep_line(kept_n, front, c.kept_refs)
            c.note(line)
            c.followup(line)
        if kept_res:
            c.note(f"{kept_res} file(s) under a <resource> / source directory inside a web root stay in {comp} as "
                   "classpath resources (the copied <resources> entries still point at them)"
                   + (f"; served as before from the front jar's {L.front_static_dir} copy" if moved["copy"] else ""))
        if kept_web and not moved["copy"]:
            c.followup(f"{len(kept_web)} static web file(s) under a <resource> directory inside the web root stay "
                       f"classpath resources in {comp} ({', '.join(kept_web[:3])}"
                       f"{' …' if len(kept_web) > 3 else ''}); "
                       f"the as-is WAR also served them as web content — copy them into {static_dst} if pages link "
                       "them (layout.front_copy_resource_dirs: true does it)")
        if jsp_relocated:
            c.followup(f"{len(jsp_relocated)} JSP(s) outside /WEB-INF/jsp/ now live under /WEB-INF/jsp/ in "
                       f"{front} ({', '.join(jsp_relocated[:3])}{' …' if len(jsp_relocated) > 3 else ''}): update "
                       "jsp:include / forward paths and view-resolver prefixes that name the old location")
        # META-INF/context.xml은 Tomcat 설정이다. jar를 의존성으로 바꾸라는 안내 대신 따로 안내한다
        ctx_xml = [x for x in left if x.endswith("/META-INF/context.xml")]
        left = [x for x in left if x not in ctx_xml]
        for x in ctx_xml:
            c.followup(f"{ASIS_CONTEXT_XML_PREFIX}{x}) is Tomcat configuration and is not read by the embedded Tomcat "
                       "(java -jar) — its <Resource> / <Environment> entries are listed under 'Properties to set'")
        if left:
            where = ", ".join(sorted({d for d in web_dirs if any(x.startswith(d + "/") for x in left)}))
            # 번들 jar 연결이 켜져 있으면 후속 작업을 _wire_bundled_jars 뒤로 미룬다. 연결한 jar는 안내에서 뺀다
            # 이 시점에는 comp / boot pom이 아직 없어서 여기서 연결할 수 없다
            if self._bundled_wiring_on(c):
                c.webinf_left.append((left, where))
            else:
                c.webinf_left_line(left, where)
        if clash:
            c.followup(f"{len(clash)} web file(s) not moved to {front}: the target path was already taken "
                       f"({', '.join(clash[:3])}{' …' if len(clash) > 3 else ''}) — merge them by hand")

    # ------------------------------------------------------------------ 재구성 단계의 번들 jar 연결
    @staticmethod
    def _bundled_wiring_on(c: _Ctx) -> bool:
        """``layout.wire_bundled_jars``가 켜져 있고 분석에서 pom에 선언되지 않은 jar를 찾았으면 True를 반환한다."""
        return bool(getattr(c.cfg.layout, "wire_bundled_jars", True)) and bool(
            getattr(c.profile, "bundled_jars", None))

    def _repo_lookup(self, c: _Ctx) -> Any:
        """재구성 한 번 동안 공유하는 ``RepositoryLookup``을 반환한다. 만들지 못하면 None이다.
        ``_repository_release``도 같은 객체를 쓴다."""
        if not c.repo_lookup_made:
            c.repo_lookup_made = True
            try:
                from sbmig.build import repo_versions
                c.repo_lookup = repo_versions.RepositoryLookup(c.cfg)
            except Exception as e:  # noqa: BLE001 - no repository = every jar is "not there"
                log.debug("repository lookup unavailable: %s: %s", type(e).__name__, e)
                c.repo_lookup = None
        return c.repo_lookup

    def _target_managed_keys(self, c: _Ctx) -> set[str]:
        """새 부모 pom 체인과 대상 Boot BOM이 관리하는 g:a 집합을 반환한다."""
        keys: set[str] = set()
        for facts in (self._chain_facts(c), self._boot_bom_facts(c)):
            keys |= set(getattr(facts, "managed", None) or {}) if facts is not None else set()
        return keys

    def _bundled_boot_poms(self, c: _Ctx, module_pom: str, poms: list[str], layout_boot: str) -> list[str]:
        """``module_pom``의 jar를 함께 패키징할 boot pom 목록을 반환한다.
        후보는 spring-boot-maven-plugin이 있는 pom과 분석에서 찾은 boot 모듈이다.
        그중 그 모듈 자신이거나 그 모듈에 의존하는 pom을 고른다.
        맞는 것이 없으면 ``layout_boot``(생성한 boot pom)를 쓴다."""
        try:
            aid = PomEditor(c.ws.abs(module_pom)).artifact_id() or ""
        except PomEditError:
            aid = ""
        # 분석에서 찾은 boot 모듈도 후보에 넣는다. 역할 부모가 플러그인을 물려주면 pom에 플러그인 선언이 없을 수 있다
        boot_dirs = {(m.strip("/") + "/pom.xml") if m and m not in (".", "") else "pom.xml"
                     for m in (getattr(c.profile, "boot_modules", None) or [])}
        out: list[str] = []
        for p in poms:
            try:
                ed = PomEditor(c.ws.abs(p))
            except PomEditError:
                continue
            if not ed.has_plugin(*BOOT_PLUGIN, where="build") and p not in boot_dirs:
                continue
            if p == module_pom or (aid and any(d.artifact_id == aid for d in ed.dependencies())):
                out.append(p)
        if not out and layout_boot and c.ws.exists(layout_boot):
            out.append(layout_boot)
        return out

    def _wire_bundled_jars(self, c: _Ctx, *, layout: bool) -> None:
        """어느 pom도 선언하지 않은 프로젝트 안 jar(``profile.bundled_jars``)를 지금 jar가 있는 모듈의 pom에 연결한다.
        - 연결할지는 ``bundled_jars.plan_bundled_jars``가 정한다. pom 수정은 ``apply_bundled_jars``가 한다
        - layout 모드에서는 WEB-INF/lib jar와 루트 jar를 comp pom에 연결한다
        - 미뤄 둔 WEB-INF 후속 작업은 연결하지 못한 jar만 남긴다
        실패해도 재구성은 중단하지 않고 노트만 남긴다.

        Records `jars_wired` / `jars_skipped`, Handover lines (a warning mark for system scope, one line per
        unused jar) and notes for the untouched ones."""
        wired_now: set[str] = set()
        try:
            if self._bundled_wiring_on(c):
                wired_now = self._wire_bundled_jars_inner(c, layout=layout)
        except Exception as e:  # noqa: BLE001 - the wiring is an add-on: never a failed restructure
            log.warning("bundled jars not wired: %s: %s", type(e).__name__, e)
            c.note(f"bundled jars not wired: {type(e).__name__}: {e}")
        for left, where in c.webinf_left:
            rest = [x for x in left if x not in wired_now]
            if rest:
                c.webinf_left_line(rest, where)
        c.webinf_left = []

    def _wire_bundled_jars_inner(self, c: _Ctx, *, layout: bool) -> set[str]:
        """``_wire_bundled_jars``의 실제 처리를 하고, 연결한 jar의 현재 경로 집합을 반환한다."""
        from sbmig.analyze.pom_parser import owning_pom

        poms = self._project_poms(c)
        infos = [SimpleNamespace(path=p) for p in poms]
        comp_pom = f"{c.p(c.comp_rel)}/pom.xml" if layout and c.comp_rel else ""
        boot_pom = f"{c.p(c.boot_rel)}/pom.xml" if layout and c.boot_rel else ""
        front_dir = c.p(c.front_rel) if layout and c.front_rel and c.front_made else ""
        groups: dict[str, list[Any]] = {}
        current: dict[str, str] = {}
        skipped: list[dict[str, Any]] = []
        for jar in list(c.profile.bundled_jars or []):
            if jar.path in c.bundled_done:
                continue
            c.bundled_done.add(jar.path)
            cur = c.new_location(jar.path.replace("\\", "/"))
            if not c.ws.abs(cur).is_file():
                skipped.append({"path": jar.path, "why": f"skip: not found at {cur} after the restructure"})
                continue
            owner = owning_pom(cur, infos)
            pom = owner.path if owner is not None else ""
            try:
                aggregator = bool(pom) and PomEditor(c.ws.abs(pom)).packaging() == "pom"
            except PomEditError:
                aggregator = False
            if (not pom or aggregator) and comp_pom and c.ws.exists(comp_pom):
                pom = comp_pom                # layout에서는 back 모듈이 프로젝트의 모든 소스를 갖는다
            elif not pom or aggregator:
                skipped.append({"path": jar.path, "why": f"skip: {pom or 'no pom'} owning {cur} is an aggregator "
                                                        "(packaging pom) — declare the jar in the module that uses it"})
                continue
            current[jar.path] = cur
            groups.setdefault(pom, []).append(jar)
        if not groups and not skipped:
            return set()
        managed = self._target_managed_keys(c)
        # 저장소 조회 결과를 있음, 없음, 응답 없음 셋으로 받는다. 응답이 없던 jar는 system으로 연결하지 않는다
        has = repository_state_fn(self._repo_lookup(c))
        try:
            group = PomEditor(c.ws.abs(c.p("pom.xml"))).effective_group_id() or ""
        except (PomEditError, OSError):
            group = ""
        wired_paths: set[str] = set()
        by_verdict: dict[str, list[str]] = {}
        for pom, jars in groups.items():
            mdir = posixpath.dirname(pom)
            boots = self._bundled_boot_poms(c, pom, poms, boot_pom)
            try:
                roots = [posixpath.join(mdir, r) if mdir else r for r in self._source_roots(c, PomEditor(c.ws.abs(pom)))]
            except PomEditError:
                roots = [mdir]
            extra = [mdir or ".", *(posixpath.dirname(b) or "." for b in boots), *([front_dir] if front_dir else [])]
            plan = plan_bundled_jars(c.ws, c.cfg, jars, module_pom=pom, boot_poms=boots, managed_keys=managed,
                                     managed_known=bool(managed),      # 체인 정보가 없으면 좌표를 알아도 연결하지 않는다
                                     repository=has, source_roots=roots,
                                     extra_dirs=[d for d in dict.fromkeys(extra) if d],
                                     current=current)
            for w in apply_bundled_jars(c.ws, c.cfg, plan, project_group=group):
                c.changed.add(w.module_pom)
                c.changed.update(w.boot_poms)
                if w.copied_to:
                    c.changed.add(w.copied_to)
                line = bundled_jar_followup(w)
                c.followup(("⚠ " + line) if w.scope == "system" else line)
            for item in plan.items:
                if item.wired is not None:
                    wired_paths.add(item.current)
                    continue
                by_verdict.setdefault(item.verdict, []).append(jar_name(item.jar.path))
                if item.why.startswith("skip: repository unreadable"):
                    c.note(f"bundled jar {jar_name(item.jar.path)}: {item.why}")
                if item.verdict == "unused":
                    c.followup(unused_jar_followup(jar_name(item.jar.path)))
            c.result.jars_wired += plan.wired()
            c.result.jars_skipped += plan.skipped()
        c.result.jars_skipped += skipped
        n = len(wired_paths)
        if n:
            c.note(f"bundled jars: {n} wired at the restructure (no pom declared them; see the Handover)")
        for verdict, names in sorted(by_verdict.items()):
            if verdict == "unused":
                continue
            shown = ", ".join(names[:5]) + (" …" if len(names) > 5 else "")
            c.note(f"bundled jars not wired ({verdict}): {shown}")
        if skipped:
            c.note(f"bundled jars not wired: {len(skipped)} not placed in a module ("
                   + ", ".join(jar_name(x["path"]) for x in skipped[:5]) + (" …" if len(skipped) > 5 else "") + ")")
        log.info("bundled jars at the restructure: %d wired, %d not wired", n,
                 sum(len(v) for v in by_verdict.values()) + len(skipped))
        return wired_paths

    def _strip_war_web_config(self, c: _Ctx, ed: PomEditor) -> None:
        """생성하거나 다시 쓴 pom에서 maven-war-plugin의 warSourceDirectory / webResources를 지운다.
        web root는 front 모듈로 옮겨졌다. boot WAR에는 webapp 디렉토리가 없다.
        이 설정은 루트 pluginManagement를 거쳐 boot pom에도 들어간다. 그래서 생성한 pom마다 지운다."""
        removed: list[str] = []
        for p in ed.find_plugins(*WAR_PLUGIN, where="all"):
            conf = ed.child(p, "configuration")
            for name in ("warSourceDirectory", "webResources"):
                el = ed.child(conf, name)
                if el is not None:
                    ed.remove_node(el)
                    removed.append(name)
            ed.remove_if_empty(conf)
        if removed:
            c.note(f"maven-war-plugin {' / '.join(dict.fromkeys(removed))} dropped from {c.ws.rel(ed.path)} (the web "
                   "root moved to the front module; the boot WAR has no webapp directory)")

    def _large_media_note(self, c: _Ctx) -> None:
        """분석에서 찾은 큰 미디어 파일이 front / comp jar에 들어간다는 노트를 남기고, 파일 서버로 옮기기를 권한다."""
        src = c.profile.source
        media = self._lc_in_build(c, src.large_media_files)
        if not media:
            return
        mb = src.large_media_bytes / (1024 * 1024)
        c.note(f"{len(media)} large media file(s) ({mb:.0f} MB) are packaged into the front / comp "
               f"jar: consider moving them to a file server ({', '.join(media[:3])}"
               f"{' …' if len(media) > 3 else ''})")

    @staticmethod
    def _prune_empty_dirs(c: _Ctx, rel: str) -> None:
        """디렉토리 아래의 빈 디렉토리를 깊은 것부터 지운다. 그 디렉토리 자체가 비어도 지운다."""
        top = c.ws.abs(rel)
        if not top.is_dir():
            return
        for d in sorted((x for x in top.rglob("*") if x.is_dir()), key=lambda x: len(x.parts), reverse=True):
            if not any(d.iterdir()):
                d.rmdir()
        if not any(top.iterdir()):
            top.rmdir()

    def _write_front_pom(self, c: _Ctx, coords: GAV, front: str) -> None:
        """front 모듈 pom(``<root>-front``)을 생성한다.
        역할 부모를 쓰면 부모를 ``comp_parent``로 두고 좌표, 필수 사내 아티팩트, BOM, java 버전을 직접 넣는다.
        아니면 루트 pom을 부모로 둔다."""
        A = c.cfg.artifacts
        path = f"{front}/pom.xml"
        aid = coords.artifact_id + FRONT_ARTIFACT_SUFFIX
        if self._role(c):
            parent = A.comp_parent.gav()                                               # type: ignore[union-attr]
            c.write(path, render("front-pom.xml.j2", parent=parent, relative_path="", group_id=coords.group_id,
                                 version=coords.version, artifact_id=aid, name=None))
            self._record_parent(c, path, None, parent)
            ed = PomEditor(c.ws.abs(path))
            self._role_module(c, ed, None, exclude=set())
            self._fix_java(c, ed, top=True)
            self._strip_war_web_config(c, ed)
            self._strip_ear_plugin(c, ed)
            c.save(ed)
        else:
            c.write(path, render("front-pom.xml.j2", parent=coords,
                                 relative_path=posixpath.relpath(c.p("pom.xml"), front), group_id=None,
                                 version=None, artifact_id=aid, name=None))

    def _war_deps(self, c: _Ctx, have: set[str]) -> list[GAV]:
        """boot WAR에 넣을 컨테이너 의존성 목록을 반환한다.
        버전은 쓰지 않는다. Spring Boot 4.1 BOM이 관리한다.
        - spring-boot-starter-tomcat / tomcat-embed-jasper는 provided다.
          java -jar로 실행하면 WEB-INF/lib-provided에서 읽고, 외부 Tomcat에서는 그 Tomcat이 제공한다
        - @ServletComponentScan을 쓰면 spring-boot-web-server를 compile로 넣는다
        - JSP가 JSTL을 쓰면 JSTL을 넣는다"""
        out = [GAV(group_id=BOOT_GROUP, artifact_id="spring-boot-starter-tomcat", scope="provided"),
               GAV(group_id="org.apache.tomcat.embed", artifact_id="tomcat-embed-jasper", scope="provided")]
        if self._servlet_scan(c):
            # spring-boot-web-server는 compile로 넣는다. Boot 4.1은 이 jar를 Tomcat starter로만 가져온다
            # provided로 두면 WEB-INF/lib에서 빠진다(WAR 빌드로 확인한 사실)
            out.append(GAV(group_id=BOOT_GROUP, artifact_id="spring-boot-web-server"))
        if c.jstl:
            out += JSTL_DEPS
        out = [g for g in out if g.key not in have]
        if out:
            c.note(f"boot WAR container dependencies (provided: packaged in WEB-INF/lib-provided for java -jar, left to an external "
                   f"Tomcat otherwise): {', '.join(g.artifact_id + (' (provided)' if g.scope else '') for g in out)} added to {c.boot_rel}")
        return out

    @staticmethod
    def _servlet_scan(c: _Ctx) -> bool:
        """생성 Application에 @ServletComponentScan을 붙일지 정한다.
        ``add_servlet_component_scan``이 켜져 있고, servlet 케이스이거나 servlet / filter / listener 클래스가 있으면 참이다."""
        src = c.profile.source
        return c.cfg.layout.add_servlet_component_scan and (
            c.profile.case_type == CaseType.SERVLET_TOMCAT or bool(src.servlet_classes)
            or bool(src.filter_listener_classes))

    def _initializer_followup(self, c: _Ctx, boot: str, mains: list[str]) -> None:
        """boot가 WAR인데 SpringBootServletInitializer를 상속한 클래스가 없으면 후속 작업을 남긴다.
        그대로 외부 Tomcat에 배포하면 앱이 뜨지 않는다."""
        if any(SERVLET_INIT_RE.search(f.read_text(encoding="utf-8", errors="replace"))
               for f in self._java_files(c, boot)):
            return
        c.followup(f"{c.boot_rel} is a WAR but {', '.join(mains)} does not extend SpringBootServletInitializer — needed only "
                   "when the WAR is deployed to an external Tomcat (java -jar does not need it): extend it and override "
                   "configure(SpringApplicationBuilder)")

    def _view_resolver(self, c: _Ctx) -> tuple[str | None, str | None, str | None]:
        """as-is 설정에서 JSP 뷰의 prefix와 suffix를 찾는다. 처음 찾은 파일의 (prefix, suffix, 파일)을 반환한다.
        XML의 InternalResourceViewResolver 빈과 ``<mvc:jsp>``, Java의 ``registry.jsp(...)``와 setPrefix /
        setSuffix를 본다.
        찾지 못하면 (None, None, None)을 반환한다."""
        base = c.ws.abs(c.p("."))
        for f in sorted(base.rglob("*")):
            if (not f.is_file() or f.suffix not in (".xml", ".java") or ".git" in f.parts
                    or is_build_output_path(c.ws.rel(f), c.ws.root)):
                continue
            # boot 보관 폴더의 복사본은 참고용이라 Boot가 읽지 않는다. 실제로 쓰는 것은 legacy-config 복사본이다
            if f"/{WEBINF_STASH}/" in "/" + c.ws.rel(f) and c.ws.rel(f) in c.legacy_copied_from:
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
            if VIEW_RESOLVER not in text and "mvc:jsp" not in text and ".jsp(" not in text:
                continue
            rel = c.ws.rel(f)
            pre = suf = None
            if f.suffix == ".xml":
                m = re.search(r"<mvc:jsp\b([^>]*)>", text)
                if m:
                    pre = (re.search(r'prefix\s*=\s*"([^"]*)"', m.group(1)) or [None, None])[1]
                    suf = (re.search(r'suffix\s*=\s*"([^"]*)"', m.group(1)) or [None, None])[1]
                i = text.find(VIEW_RESOLVER)
                if pre is None and i >= 0:
                    end = text.find("</bean>", i)
                    chunk = text[i:end if end > 0 else i + 2000]
                    for name in ("prefix", "suffix"):
                        v = re.search(rf'name\s*=\s*"{name}"\s+value\s*=\s*"([^"]*)"', chunk) or                             re.search(rf'name\s*=\s*"{name}"\s*>\s*<value>\s*([^<]*?)\s*</value>', chunk) or                             re.search(rf'p:{name}\s*=\s*"([^"]*)"', chunk)
                        if v:
                            pre, suf = (v.group(1), suf) if name == "prefix" else (pre, v.group(1))
            else:
                m = re.search(rf'new\s+{VIEW_RESOLVER}\s*\(\s*"([^"]*)"\s*,\s*"([^"]*)"\s*\)', text) or                     re.search(r'\.jsp\(\s*"([^"]*)"\s*,\s*"([^"]*)"\s*\)', text)
                if m:
                    pre, suf = m.group(1), m.group(2)
                else:
                    p_ = re.search(r'\.setPrefix\(\s*"([^"]*)"\s*\)', text)
                    s_ = re.search(r'\.setSuffix\(\s*"([^"]*)"\s*\)', text)
                    pre, suf = (p_.group(1) if p_ else None), (s_.group(1) if s_ else None)
            if pre is not None or suf is not None:
                return pre, suf, rel
        return None, None, None

    def _jsp_web_path(self, c: _Ctx, web: str) -> str:
        """JSP의 as-is 웹 경로를 ``_populate_front``와 같은 규칙으로 옮긴 뒤의 웹 경로로 바꾼다.
        - ``/WEB-INF/jsp/...``는 jsp 디렉토리 아래 같은 경로가 된다
        - WEB-INF의 다른 곳은 jsp 디렉토리 아래 WEB-INF 뒤 경로가 된다
        - WEB-INF 밖은 그대로다"""
        if kept_top(c.kept_tops, web) is not None:
            return web                                  # 라이브러리 설정이 가리킨 WEB-INF 폴더 안이라 웹 경로가 그대로다
        jsp_dir = c.cfg.layout.front_jsp_dir.strip("/")
        i = jsp_dir.find("META-INF/resources")
        if i < 0:
            return web
        mount = "/" + jsp_dir[i + len("META-INF/resources"):].strip("/")
        if web == "/WEB-INF/jsp" or web.startswith("/WEB-INF/jsp/"):
            return mount + web[len("/WEB-INF/jsp"):]
        if web.startswith("/WEB-INF/"):
            return mount + "/" + web[len("/WEB-INF/"):]
        return web                                      # WEB-INF 밖은 META-INF/resources 루트의 같은 경로다

    def _jsp_view_props(self, c: _Ctx, boot: str) -> None:
        """as-is 뷰 리졸버의 prefix와 suffix를 옮긴 JSP 위치에 맞게 바꾼다.
        바꾼 값은 boot application.properties의 ``spring.mvc.view.prefix`` / ``spring.mvc.view.suffix``에 넣는다.
        - 이미 설정돼 있으면 그대로 둔다
        - 찾지 못하면 컨트롤러나 spring-webmvc가 있는 프로젝트에만 후속 작업을 남긴다
        - @EnableWebMvc가 Boot MVC 자동 설정을 끄면 인수인계로 남긴다. ``spring.mvc.view.*``가 무시되기 때문이다.
          ``layout.legacy_context.detect_enable_web_mvc``가 켜져 있으면 값도 쓰지 않는다
        - prefix가 바뀌면 Java 리졸버는 직접 고치라고 안내한다.
          XML 리졸버는 legacy-config 복사본에서 이미 고쳤다"""
        res = f"{boot}/src/main/resources"
        mvc = bool(c.profile.source.controllers) or c.profile.has_library("spring-webmvc")
        LC = self._lc_switches(c)
        mvc_off = self._lc_sources(c, [c.p(c.comp_rel)]).get("enable_web_mvc", []) if c.comp_rel else []
        mount = self._jsp_web_path(c, "/WEB-INF/jsp/")
        if mvc_off:
            self._lc_fact(c, "enable_web_mvc", list(mvc_off))
            c.followup(f"{', '.join(mvc_off)} carries @EnableWebMvc (or extends WebMvcConfigurationSupport): Spring "
                       "Boot's MVC auto-configuration is off, so spring.mvc.* "
                       + ("(no spring.mvc.view.* was written)" if LC.detect_enable_web_mvc else
                          "(the spring.mvc.view.* sbmig writes, layout.legacy_context.detect_enable_web_mvc: false)")
                       + ", the front module's classpath:/static files and the index.html welcome page are ignored — "
                       f"point its own view resolver / resource handlers at the moved locations (JSPs under {mount} in "
                       f"{c.front_rel}, static files at classpath:/static/), or remove @EnableWebMvc")
            if LC.detect_enable_web_mvc:
                return
        for f in self._boot_resource_files(c, res):
            if "spring.mvc.view.prefix" in c.ws.read(f) or re.search(r"(?ms)^\s*view:\s*$.*?prefix:", c.ws.read(f)):
                c.note(f"spring.mvc.view.* already configured in {f}; left unchanged")
                return
        pre, suf, where = self._view_resolver(c)
        if pre is None and suf is None:
            if mvc:
                c.followup(f"no InternalResourceViewResolver prefix / suffix found in the as-is configuration: set "
                           f"spring.mvc.view.prefix (JSPs are under {mount} in {c.front_rel}) and "
                           f"spring.mvc.view.suffix=.jsp in {res}/application.properties")
            return
        lines = [f"# sbmig: JSP views (as-is {VIEW_RESOLVER} in {where}; JSPs are served from {c.front_rel})"]
        if pre is not None:
            new_pre = self._jsp_web_path(c, pre)
            lines.append(f"spring.mvc.view.prefix={new_pre}")
            if new_pre != pre and where and where.endswith(".java"):
                c.followup(f"view prefix {pre} ({where}) maps to {new_pre} after the JSP move: change it in that class "
                           f"— an {VIEW_RESOLVER} bean replaces Spring Boot's own view resolver, so spring.mvc.view.prefix "
                           "does not apply to it")
            elif new_pre != pre:
                copied = any(x.endswith(f" {pre} → {new_pre}") for x in c.result.conversion_facts.get(
                    "view_prefix_rewritten", []) or [])
                if not copied:
                    c.followup(f"view prefix {pre} ({where}) maps to {new_pre} after the JSP move: "
                               f"spring.mvc.view.prefix is set to it — update the as-is {VIEW_RESOLVER} bean if it is "
                               "loaded (an XML / Java resolver bean replaces Spring Boot's own view resolver)")
        if suf is not None:
            lines.append(f"spring.mvc.view.suffix={suf}")
        rel = f"{res}/application.properties"
        self._append_props(c, rel, lines)
        c.note(f"spring.mvc.view.prefix / suffix written to {rel} (from {where})")

    # ------------------------------------------------------------------ root pom
    def _rewrite_root(self, c: _Ctx, root: PomEditor, modules: list[str], *, keep_deps: bool,
                      keep_build_plugins: bool, aggregator: bool = False) -> None:
        """루트 pom을 aggregator로 바꾼다.
        좌표를 명시하고, 부모를 ``artifacts.parent``로, packaging을 pom으로, <modules>를 회사 모듈로 바꾼다.
        그다음 의존성과 build를 정리한다. wrap 방식(``keep_deps`` / ``keep_build_plugins``)이면 둘 다 유지한다.
        - ``aggregator``(역할 부모)면 모듈 pom에 이미 복사한 관리 항목과 쓰지 않는 속성을 지운다.
          모듈이 루트를 상속하지 않기 때문이다. 필수 사내 아티팩트는 ``mandatory_target: root``일 때만 남긴다
        - 아니면 필수 사내 아티팩트, BOM, java 버전을 루트에 둔다"""
        A = c.cfg.artifacts
        g, v = root.effective_group_id(), root.effective_version()
        if not root.group_id() and g:
            root.set_coordinate("groupId", g)
        if not root.version() and v:
            root.set_coordinate("version", v)
        if not keep_build_plugins:          # 접수 단계 aggregator의 프로젝트 이름은 merge / single에서만 반영한다
            if c.rename_root and root.artifact_id() != c.rename_root:
                root.set_coordinate("artifactId", c.rename_root)
                c.note(f"root pom artifactId {c.root_aid_old} → {c.rename_root} ({NAME_PROP}: the member that had "
                       "this artifactId was merged / dropped, the reactor has no collision any more)")
            if root.has_property(NAME_PROP):
                root.remove_property(NAME_PROP)
                root.remove_if_empty(root.find("properties"))
        old_parent = root.get_parent()
        # 루트의 부모는 항상 사내 부모 pom(base-parent)이다. 빈 <relativePath/>를 써서 저장소(Nexus)에서 받는다
        root.set_parent(A.parent.gav(), None)
        self._record_parent(c, c.ws.rel(root.path), old_parent, A.parent.gav())
        root.set_packaging("pom")
        root.set_modules(modules)
        if not keep_deps:
            root.remove_all_dependencies()
        if aggregator:
            if self._mandatory_in_root(c):
                self._add_mandatory(c, root)
            self._remove_unwanted(c, root)
            root.remove_element("dependencyManagement")
            root.remove_element("build/pluginManagement")
            self._fix_java(c, root, top=False)
        else:
            self._add_mandatory(c, root)
            self._remove_unwanted(c, root)
            self._fix_java(c, root, top=True)
            self._boot_bom(c, root)
        if not keep_build_plugins:
            for name in BUILD_TO_COMP + ("finalName",):
                root.remove_element(f"build/{name}")
            root.remove_build_plugins_except([])
        else:
            root.remove_element("build/finalName")
            for p in root.find_plugins(*WAR_PLUGIN, where="build"):
                root.remove_node(p)
        root.remove_plugin(*BOOT_PLUGIN)
        if not keep_build_plugins:
            self._strip_ear_plugin(c, root)
        if c.front_made:
            self._strip_war_web_config(c, root)
        root.remove_if_empty(root.find("build/plugins"))
        root.remove_if_empty(root.find("build"))
        if aggregator:
            self._prune_root_properties(root)
        c.save(root)

    @staticmethod
    def _prune_root_properties(root: PomEditor) -> None:
        """aggregator 루트 pom에서 나머지 내용이 참조하지 않는 속성을 지운다.
        속성끼리의 참조도 따라간다. 속성은 이미 모듈 pom으로 복사됐고, 모듈은 더 이상 루트를 상속하지 않는다."""
        props = root.properties()
        if not props:
            return
        text = "".join("".join(el.itertext()) for el in root.children(root.root)
                       if PomEditor.local_name(el) != "properties")
        used: set[str] = set()
        todo = re.findall(r"\$\{([^}]+)\}", text)
        while todo:
            k = todo.pop()
            if k in used or k not in props:
                continue
            used.add(k)
            todo.extend(re.findall(r"\$\{([^}]+)\}", props[k] or ""))
        for k in props:
            if k not in used:
                root.remove_property(k)
        root.remove_if_empty(root.find("properties"))

    # ------------------------------------------------------------------ 역할 부모
    @staticmethod
    def _role(c: _Ctx) -> bool:
        """역할 부모 방식이면 True를 반환한다. boot_parent와 comp_parent가 둘 다 설정된 경우다.
        이때 모듈은 루트 대신 사내 부모 pom(boot-jar / comp-jar)을 직접 상속한다."""
        return bool(c.cfg.artifacts.role_parents)

    @staticmethod
    def _gav_str(g: GAV | None) -> str:
        """GAV를 ``g:a:v`` 문자열로 바꾼다. 값이 없으면 ``-``를 반환한다."""
        return "-" if g is None else f"{g.group_id}:{g.artifact_id}:{g.version or '?'}"

    def _record_parent(self, c: _Ctx, pom: str, old: GAV | None, new: GAV) -> None:
        """``RestructureResult.parents_set``에 부모 변경 한 줄(``pom: 이전 -> 새``)을 기록한다.
        부모가 바뀌지 않았으면 기록하지 않는다."""
        if old is not None and old.key == new.key and (old.version or None) == (new.version or None):
            return
        entry = f"{pom}: {self._gav_str(old)} → {self._gav_str(new)}"
        if entry not in c.result.parents_set:
            c.result.parents_set.append(entry)

    def _role_module(self, c: _Ctx, ed: PomEditor, root: PomEditor | None, *, exclude: set[str],
                     all_props: bool = False) -> None:
        """역할 부모를 상속하게 된 모듈 pom에 루트에서 물려받던 내용을 넣는다(``_inherit_root_content``).
        ``root``가 None이면 원래 루트를 상속하지 않던 모듈이다. 이 단계는 건너뛴다.
        이어서 필수 사내 아티팩트(``mandatory_target: modules``일 때만), remove_when_present, Spring Boot BOM을 처리한다.
        java 버전은 호출하는 쪽이 ``_fix_java(top=True)``로 맞춘다.

        `all_props`: copy every root property (the comp pom, which holds the root's dependencies)."""
        if root is not None:
            self._inherit_root_content(c, ed, root, exclude=exclude, all_props=all_props)
        if not self._mandatory_in_root(c):
            self._add_mandatory(c, ed)
        self._remove_unwanted(c, ed)
        self._boot_bom(c, ed)

    @staticmethod
    def _inherit_root_content(c: _Ctx, ed: PomEditor, root: PomEditor, *, exclude: set[str],
                              all_props: bool = False) -> None:
        """``root``에서 물려받던 관리 항목을 ``ed``로 복사한다. ``ed``에 이미 있는 것은 덮어쓰지 않는다.
        dependencyManagement(``exclude`` 제외), pluginManagement, repositories / pluginRepositories, 속성이 대상이다.
        ``all_props``면 속성을 모두 복사한다. 아니면 이 pom이 참조하는 속성과 project.* / maven.*만 복사한다."""
        for el in root.dependency_elements(True):
            g = root.gav_of(el)
            if g.key in exclude or ed.has_managed_dependency(g.group_id, g.artifact_id):
                continue
            ed.copy_into(ed.ensure_path("dependencyManagement/dependencies"), el)
        pm = root.find("build/pluginManagement")
        if pm is not None and ed.find("build/pluginManagement") is None:
            ed.copy_into(ed.ensure_path("build"), pm, ordered=True)
        for name in ("repositories", "pluginRepositories"):
            el = root.find(name)
            if el is not None and ed.find(name) is None:
                ed.copy_into(ed.root, el, ordered=True)
        props = root.properties()
        if all_props:
            wanted = list(props)
        else:
            text = "".join("".join(el.itertext()) for el in ed.children(ed.root))
            wanted = [k for k in props if k.startswith(("project.", "maven."))]
            todo = re.findall(r"\$\{([^}]+)\}", text)
            while todo:
                k = todo.pop()
                if k in props and k not in wanted:
                    wanted.append(k)
                    todo.extend(re.findall(r"\$\{([^}]+)\}", props[k] or ""))
        for k in props:
            if k in wanted and not ed.has_property(k) and k != NAME_PROP:
                ed.set_property(k, props[k])

    @staticmethod
    def _inherit_build(c: _Ctx, ed: PomEditor, anc: PomEditor, *, boot: bool) -> list[str]:
        """프로젝트 안의 부모 pom을 더 이상 상속하지 않게 되는 모듈에 그 부모의 의존성과 플러그인을 복사한다.
        <dependencies>와 <build><plugins>가 대상이고, 복사한 키 목록을 반환한다. Boot as-is, MSA 모드에서 쓴다.
        부모만 바꾸면 물려받던 의존성이 사라져 컴파일이 깨지기 때문이다.
        이미 선언된 것, <inherited>false</inherited> 플러그인, boot가 아닌 모듈의 spring-boot-maven-plugin은 뺀다."""
        copied: list[str] = []
        have = {f"{g.key}:{g.type or 'jar'}:{g.classifier or ''}" for g in ed.dependencies()}
        for d in anc.dependency_elements(False):
            g = anc.gav_of(d)
            ident = f"{g.key}:{g.type or 'jar'}:{g.classifier or ''}"
            if ident in have:
                continue
            have.add(ident)
            ed.copy_into(ed.ensure_path("dependencies"), d)
            copied.append(g.key)
        own = {ed.plugin_key(p) for p in ed.plugin_elements("build")}
        for p in anc.plugin_elements("build"):
            key = anc.plugin_key(p)
            if key in own or (anc.text_of(p, "inherited") or "").strip() == "false" \
                    or (key == ":".join(BOOT_PLUGIN) and not boot):
                continue
            own.add(key)
            ed.copy_into(ed.ensure_path("build/plugins"), p)
            copied.append(key)
        return copied

    def _role_for(self, c: _Ctx, pom: str, parent: GAV) -> Any:
        """as-is <parent>와 groupId:artifactId가 같은 역할 부모 설정(boot_parent / comp_parent)을 반환한다. 없으면 None이다.
        두 설정의 키가 같으면 boot 모듈 디렉토리인지로 정한다."""
        A = c.cfg.artifacts
        hits = [r for r in (A.boot_parent, A.comp_parent) if r is not None and r.key == parent.key]
        if not hits:
            return None
        if len(hits) == 1:
            return hits[0]
        boot_dir = c.p(c.boot_rel)
        return A.boot_parent if posixpath.dirname(pom) == boot_dir else A.comp_parent

    def _align_role_parents(self, c: _Ctx, *, report_modules: bool = False, skip: set[str] | None = None) -> None:
        """루트를 뺀 프로젝트 pom 중 <parent>가 boot_parent나 comp_parent의 groupId:artifactId인 것을 맞춘다.
        버전과 상관없이 설정된 GAV와 <relativePath/>로 바꾼다.
        ``report_modules``가 참이면(이미 재구성된 경우) 회사 모듈 pom이 다른 부모를 쓸 때 바꾸지 않고 노트만 남긴다."""
        A = c.cfg.artifacts
        if A.boot_parent is None and A.comp_parent is None:
            return
        root_rel = c.p("pom.xml")
        role_dirs = {c.p(c.boot_rel): A.boot_parent, c.p(c.comp_rel): A.comp_parent}
        if c.front_rel:
            role_dirs[c.p(c.front_rel)] = A.comp_parent
        for pom in self._project_poms(c):
            if pom == root_rel or pom in (skip or ()):
                continue
            try:
                ed = PomEditor(c.ws.abs(pom))
            except PomEditError:
                continue
            parent = ed.get_parent()
            if parent is None:
                continue
            spec = self._role_for(c, pom, parent)
            if spec is None:
                want = role_dirs.get(posixpath.dirname(pom))
                if report_modules and want is not None and parent.key != A.parent.key:
                    c.note(f"{pom} inherits {parent.key} (not the role parent {want.key}); parent left unchanged")
                continue
            new = spec.gav()
            if parent.version == new.version and ed.parent_relative_path() == "":
                continue
            if not ed.group_id() and parent.group_id:
                ed.set_coordinate("groupId", ed.effective_group_id())
            if not ed.version() and parent.version:
                ed.set_coordinate("version", parent.version)
            ed.set_parent(new, None)
            c.save(ed)
            if parent.version != new.version:
                self._record_parent(c, pom, parent, new)
                c.note(f"{pom}: role parent {parent.key} {parent.version or '?'} → {new.version}")

    @staticmethod
    def _mandatory_managed(spec) -> bool:
        """필수 사내 아티팩트가 BOM 형태(``scope: import``)면 True를 반환한다.
        BOM은 <dependencyManagement>에만 둔다. Maven은 <dependencies>의 import scope를 거부한다."""
        return (getattr(spec, "scope", None) or "").strip().lower() == "import"

    def _mandatory_align_existing(self, c: _Ctx, ed: PomEditor, spec, managed: bool, where: str) -> None:
        """이미 선언된 필수 사내 아티팩트의 버전을 설정에 맞춘다. 버전이 None이면 부모가 관리한다는 뜻이다.
        설정에 <type> / <scope>가 있으면 그것도 맞춘다.
        pom 패키징 아티팩트를 <type>pom</type> 없이 선언하면 없는 jar를 찾다가 빌드가 실패한다."""
        for e in ed.dependency_elements(managed):
            g = ed.gav_of(e)
            if g.key != spec.key:
                continue
            aligned: list[str] = []
            want = self._spec_version(c, spec, ed, "mandatory")
            if g.version != want:
                ed.set_ref_version(e, want)
                aligned.append("version")
            if spec.type and (g.type or "jar") != spec.type:
                ed.set_child_text(e, "type", spec.type)
                aligned.append(f"type={spec.type}")
            if spec.scope and (g.scope or "compile") != spec.scope:
                ed.set_child_text(e, "scope", spec.scope)
                aligned.append(f"scope={spec.scope}")
            if aligned:
                c.note(f"mandatory {spec.key} {where} {c.ws.rel(ed.path)}; {', '.join(aligned)} aligned")

    def _add_mandatory(self, c: _Ctx, ed: PomEditor) -> None:
        """필수 사내 아티팩트를 이 pom에 추가한다. BOM 형태면 dependencyManagement에 넣는다.
        이미 있으면 설정의 버전 / type / scope로 맞춘다. 새로 넣은 것은 결과의 mandatory_added에 기록한다."""
        for spec in c.cfg.artifacts.mandatory:
            managed = self._mandatory_managed(spec)
            gav = spec.gav().model_copy(update={"version": self._spec_version(c, spec, ed, "mandatory")})
            added = (ed.add_managed_dependency(gav, if_absent=True) if managed
                     else ed.add_dependency(gav, if_absent=True))
            if added:
                if spec.key not in c.result.mandatory_added:
                    c.result.mandatory_added.append(spec.key)
            else:
                self._mandatory_align_existing(c, ed, spec, managed, "already present in")

    def _align_mandatory(self, c: _Ctx, ed: PomEditor) -> None:
        """모듈 pom에 따로 남아 있는 필수 사내 아티팩트 선언을 설정의 버전 / type / scope로 맞춘다.
        ``mandatory_target: root``일 때 쓴다. 새로 추가하지는 않는다."""
        for spec in c.cfg.artifacts.mandatory:
            self._mandatory_align_existing(c, ed, spec, self._mandatory_managed(spec), "declared in")

    def _remove_unwanted(self, c: _Ctx, ed: PomEditor) -> None:
        """``artifacts.remove_when_present``에 있는 g:a를 의존성, 관리 의존성, 플러그인에서 지우고 노트를 남긴다."""
        for key in c.cfg.artifacts.remove_when_present:
            if ":" not in key:
                continue
            gid, aid = key.split(":", 1)
            hit = ed.remove_dependency(gid, aid)
            hit = ed.remove_managed_dependency(gid, aid) or hit
            hit = ed.remove_plugin(gid, aid) or hit
            if hit:
                c.note(f"removed {key} from {c.ws.rel(ed.path)} (remove_when_present)")

    def _boot_bom(self, c: _Ctx, ed: PomEditor) -> None:
        """이 pom의 Spring Boot BOM import를 정리한다. 이어서 Spring Cloud BOM을 처리한다(``_cloud_bom``).
        - 사내 부모가 Boot를 관리하면 as-is ``spring-boot-dependencies`` import를 지운다. 두 관리가 충돌하면 안 된다
        - 아니면 BOM을 dependencyManagement 맨 앞에 넣거나 기존 import의 버전을 고친다
        버전은 부모 체인이 정의한 ``${spring-boot.version}`` 같은 속성을 쓴다. 없으면 대상 버전 값을 쓴다.

        The property names come from `layout.bom_version_properties.spring_boot`; each import is recorded
        (`_record_bom_import`: row / note / journal `bom_imports`)."""
        bom_aid = "spring-boot-dependencies"
        key = f"{BOOT_GROUP}:{bom_aid}"
        rel = c.ws.rel(ed.path)
        # 사내 부모가 Boot 버전을 관리하면 as-is BOM import를 지운다. 두 관리가 충돌하면 안 된다
        if self._manages_boot(c):
            if ed.remove_managed_dependency(BOOT_GROUP, bom_aid):
                c.note(f"as-is {key} import removed from {rel} (the in-house parent manages Spring Boot)")
        else:
            value, prop, src = self._bom_version(c, ed, "spring_boot", c.cfg.target.spring_boot_version)
            changed = False
            if ed.has_managed_dependency(BOOT_GROUP, bom_aid):
                for e in ed.dependency_elements(True):
                    if ed.gav_of(e).key == key and ed.gav_of(e).version != value:
                        ed.set_ref_version(e, value)
                        changed = True
            else:
                ed.add_managed_dependency(GAV(group_id=BOOT_GROUP, artifact_id=bom_aid, version=value, type="pom",
                                              scope="import"), first=True)
                changed = True
            if changed:
                c.note(f"{key}:{value} BOM imported in {rel}")
                self._record_bom_import(c, rel, key, value, prop, src)
        self._cloud_bom(c, ed, rel)

    def _cloud_bom(self, c: _Ctx, ed: PomEditor, rel: str) -> None:
        """프로젝트가 Spring Cloud를 쓰면 이 pom의 ``spring-cloud-dependencies`` import를 목표 Boot에 맞춘다.
        - 이 pom이 import를 갖고 있으면 ``_held_cloud_bom``이 판단한다
        - 없고 부모 체인도 프로젝트도 관리하지 않으면 새로 import한다. 버전은 체인의 ``${spring-cloud.version}``
          같은 속성을 쓰고, 없으면 ``knowledge/config/spring_cloud_bom.yml``에서 목표 Boot에 맞는 트레인을 고른다
        - 트레인을 고를 수 없으면 후속 작업만 남긴다

        "Uses Spring Cloud" = the analyzer found library `spring-cloud`; "the chain manages" = its own managed
        entries hold an `org.springframework.cloud:*`. Property names: `layout.bom_version_properties.spring_cloud`.
        The run's Boot for the table is `TargetBoot.recipe_version` (the chain's when it manages Boot on the
        setting's major, else the setting). Contract: docs/INTERFACES.md "v2.1t", "v2.1z-cy"."""
        from sbmig.build.cloud_bom import CLOUD_BOM, CLOUD_GROUP, cloud_release_for

        libs = {getattr(lib, "name", "") for lib in (getattr(c.profile, "libraries", None) or [])}
        if "spring-cloud" not in libs:
            return
        key = f"{CLOUD_GROUP}:{CLOUD_BOM}"
        # 이 pom이 상속하는 부모 체인만 본다. 다른 역할 부모가 Spring Cloud를 관리해도 이 pom에는 오지 않는다
        own = self._parent_managed(c, ed, rel, own=True)
        chain_cloud = any(k.startswith(CLOUD_GROUP + ":") for k in own) or self._chain_imports_cloud(c, ed, rel)
        held = [e for e in ed.dependency_elements(True)
                if ed.gav_of(e).key == key and (ed.gav_of(e).scope or "") == "import"]
        if held:
            return                                            # 갖고 있는 import는 재구성 끝에 판단한다(_cloud_trains)
        if chain_cloud:
            return                                            # 부모 체인이 Spring Cloud를 관리한다
        if self._project_manages(c, key):
            return                                            # 프로젝트의 다른 pom이 관리한다
        value, prop, src = self._bom_version(c, ed, "spring_cloud", None)
        if value is None:
            boot = self._run_boot(c)
            value = cloud_release_for(c.cfg, boot)
            if value is None:
                c.followup(f"Spring Cloud is used but neither the parent chain nor the project manages "
                           f"{key}, and knowledge/config/spring_cloud_bom.yml pairs no train with Spring Boot "
                           f"{boot}: import the matching train in {rel}")
                return
        ed.add_managed_dependency(GAV(group_id=CLOUD_GROUP, artifact_id=CLOUD_BOM, version=value, type="pom",
                                      scope="import"), first=True)
        c.note(f"{key}:{value} BOM imported in {rel}")
        self._record_bom_import(c, rel, key, value, prop, src)

    def _chain_imports_cloud(self, c: _Ctx, ed: PomEditor, rel: str) -> bool:
        """이 pom의 사내 부모 체인이 Spring Cloud BOM을 import하면 True를 반환한다.
        ``spring-cloud-dependencies``는 다른 BOM을 import만 해서 관리 항목으로는 보이지 않는다."""
        from sbmig.build.cloud_bom import CLOUD_GROUP
        chain = self._chain_facts(c)
        if chain is None or getattr(chain, "empty", True):
            return False
        by_root = dict(getattr(chain, "root_imports", None) or {})
        if not by_root:
            return False
        root = chain_root_for(chain, c.ws, ed, rel) if getattr(chain, "root_managed", None) else None
        found = by_root.get(root, []) if root else []
        return any(str(i).startswith(CLOUD_GROUP + ":") for i in found)

    @staticmethod
    def _run_boot(c: _Ctx) -> str:
        """Spring Cloud 트레인을 고를 이번 실행의 Boot 버전을 반환한다.
        사내 부모 체인이 설정과 같은 메이저의 Boot를 관리하면 그 버전, 아니면 ``target.spring_boot_version``이다."""
        from sbmig.build.target_boot import target_boot
        return target_boot(c.cfg).recipe_version or c.cfg.target.spring_boot_version

    def _cloud_decider(self, c: _Ctx, ed: PomEditor, rel: str) -> dict[str, Any]:
        """이 pom의 Spring Cloud 트레인(릴리스 묶음 버전)을 누가 정하는지 판단해 dict로 반환한다.
        부모 체인이 정하면 프로젝트의 BOM import나 버전 속성이 그 값을 가리지 않게 정리해야 한다.
        - ``kind``: 부모 체인이 Spring Cloud를 관리하면 ``parent``, 체인이 버전 속성을 정의하면 ``property``, 아니면 빈 문자열
        - ``names``: 체인이 트레인을 읽는 속성 이름. 프로젝트 pom이 정의하면 체인 값을 가린다
        - ``parent``: 체인의 사내 부모 g:a:v, ``train``: 체인이 정하는 트레인(모르면 빈 문자열)

        `names` = the names of `layout.bom_version_properties.spring_cloud` the pom's chain defines, plus the
        property names the chain's own Cloud BOM import is written with (`ParentChainFacts.root_import_refs`)."""
        from sbmig.build.cloud_bom import CLOUD_GROUP
        own = self._parent_managed(c, ed, rel, own=True)
        chain_cloud = any(k.startswith(CLOUD_GROUP + ":") for k in own) or self._chain_imports_cloud(c, ed, rel)
        value, vprop, src = self._bom_version(c, ed, "spring_cloud", None)
        kind = "parent" if chain_cloud else ("property" if value is not None else "")
        out: dict[str, Any] = {"kind": kind, "names": set(), "parent": "", "train": "", "vprop": vprop,
                               "value": value, "src": src}
        if not kind:
            return out
        chain = self._chain_facts(c)
        root = chain_root_for(chain, c.ws, ed, rel) if getattr(chain, "root_managed", None) else None
        props = dict(getattr(chain, "properties", None) or {})
        defined = set((getattr(chain, "root_properties", None) or {}).get(root, []) if root else props)
        configured = list((getattr(c.cfg.layout, "bom_version_properties", None) or {}).get("spring_cloud", []) or [])
        names = {n for n in configured if n in defined}
        refs = (getattr(chain, "root_import_refs", None) or {}).get(root, {}) if root else {}
        for ga, ns in refs.items():
            if ga.startswith(CLOUD_GROUP + ":"):
                names |= set(ns)
        if vprop:
            names.add(vprop)
        out["names"] = names
        par = ed.get_parent()
        out["parent"] = root or (f"{par.group_id}:{par.artifact_id}:{par.version}" if par is not None
                                 else "the parent chain")
        train = ""
        for coord in (getattr(chain, "root_imports", None) or {}).get(root, []) if root else []:
            g, a, v = (coord.split(":") + ["", "", ""])[:3]
            if f"{g}:{a}" == "org.springframework.cloud:spring-cloud-dependencies":
                train = v
                break
        if not train:
            train = next((props[n] for n in sorted(names) if props.get(n)), "")
        out["train"] = train
        return out

    def _cloud_trains(self, c: _Ctx) -> None:
        """재구성이 끝난 뒤 프로젝트 pom 전체에서 Spring Cloud 트레인을 이번 실행의 Boot에 맞춘다.
        - 부모 체인이 트레인을 정하면, 체인이 트레인을 읽는 속성을 프로젝트 pom에서 모두 지운다
        - 지운 속성을 Spring Cloud가 아닌 좌표가 쓰고 있었으면 그 좌표에는 옛 값을 그대로 적는다
        - pom이 가진 Spring Cloud BOM import는 ``_held_cloud_bom``이 판단한다
        - profile 안의 import와 profile 안에서 지우지 못한 속성은 인수인계 줄로 알린다
        저장한 pom을 다시 읽어 남은 정의가 없을 때만 부모가 정한다고 쓴다.

        Runs in every mode right before `_drop_bom_property_overrides` (after the structural steps, so an import
        the merge folded into a module is judged too). Maven fills an INHERITED `${name}` of the parent's import
        from the child's own property, so one surviving project definition decides the train. Contract:
        docs/INTERFACES.md "v2.1z-cy"."""
        from sbmig.build.cloud_bom import CLOUD_BOM, CLOUD_GROUP
        libs = {getattr(lib, "name", "") for lib in (getattr(c.profile, "libraries", None) or [])}
        if "spring-cloud" not in libs:
            return
        key = f"{CLOUD_GROUP}:{CLOUD_BOM}"
        eds: dict[str, PomEditor] = {}
        for p in self._project_poms(c):
            try:
                eds[p] = PomEditor(c.ws.abs(p))
            except PomEditError:
                continue
        deciders = {p: self._cloud_decider(c, ed, p) for p, ed in eds.items()}
        # 속성을 지우기 전에 import가 가리키던 트레인을 읽어 둔다. 줄과 기록에 쓴다
        before: dict[str, str] = {}
        for p, ed in eds.items():
            for e in ed.dependency_elements(True):
                g = ed.gav_of(e)
                if g.key == key and (g.scope or "") == "import" and g.version:
                    before[p] = ed.resolve(g.version) or g.version
                    break
        # 지우기 전에 pom마다 그 pom에서 보이던 속성 값을 기록한다. 자기 정의, 없으면 가장 가까운 프로젝트 조상의 정의다
        names_all = sorted({n for d in deciders.values() if d["kind"] for n in d["names"]})
        lineage = {p: pom_chain(c.ws, p) for p in eds}
        in_effect: dict[str, dict[str, str]] = {}
        for p in eds:
            for n in names_all:
                owner = next((x for x in lineage[p] if x in eds and eds[x].has_property(n)), None)
                if owner is not None:
                    in_effect.setdefault(p, {})[n] = eds[owner].get_property(n) or ""
        # 부모가 정하는 트레인을 가리는 프로젝트 속성을 지운다. 참조가 남아 있어도 지운다
        removed: dict[str, list[tuple[str, str]]] = {}
        for p, ed in eds.items():
            d = deciders[p]
            if not d["kind"]:
                continue
            for name in sorted(d["names"]):
                if ed.has_property(name):
                    old = ed.get_property(name) or ""
                    ed.remove_property(name)
                    ed.remove_if_empty(ed.child(ed.root, "properties"))
                    removed.setdefault(p, []).append((name, old))
                    by = "the parent " + d["parent"] if d["kind"] == "parent" else \
                        f"the parent chain's {name} ({d['src'] or d['parent']})"
                    c.note(f"property {name}={old} removed from {p}: the Spring Cloud train comes from {by}")
                    self._journal_cloud(c, p, key, "property", d["train"] or "", name, removed=f"{name}={old}",
                                        defined_by=d["parent"])
        gone = sorted({n for items in removed.values() for n, _old in items})
        for p, ed in eds.items():
            for name in gone:
                if name in in_effect.get(p, {}):
                    self._keep_other_coordinates(c, ed, p, name, in_effect[p][name])
        for p, ed in eds.items():
            held = [e for e in ed.dependency_elements(True)
                    if ed.gav_of(e).key == key and (ed.gav_of(e).scope or "") == "import"]
            if held:
                self._held_cloud_bom(c, eds, ed, p, held, deciders[p], before.get(p, ""))
            self._profile_cloud_imports(c, ed, p, deciders[p])
        for p, ed in eds.items():
            self._name_left_references(c, ed, p, gone)
        for ed in eds.values():
            c.save(ed)
        self._cloud_leftovers(c, deciders, lineage)

    @staticmethod
    def _coordinate_elements(ed: PomEditor) -> list[Any]:
        """버전을 가질 수 있는 좌표 요소를 모두 반환한다. 의존성, 관리 항목, 플러그인, 플러그인의 의존성이다.
        최상위와 profile마다 build의 plugins와 pluginManagement까지 본다."""
        out: list[Any] = []
        for base in [ed.root, *ed.children(ed.child(ed.root, "profiles"), "profile")]:
            out += ed.children(ed.child(base, "dependencies"), "dependency")
            out += ed.children(ed.child(ed.child(base, "dependencyManagement"), "dependencies"), "dependency")
            build = ed.child(base, "build")
            for plugins in (ed.child(build, "plugins"), ed.child(ed.child(build, "pluginManagement"), "plugins")):
                for plugin in ed.children(plugins, "plugin"):
                    out.append(plugin)
                    out += ed.children(ed.child(plugin, "dependencies"), "dependency")
        return out

    def _keep_other_coordinates(self, c: _Ctx, ed: PomEditor, rel: str, name: str, old: str) -> None:
        """이 pom에서 지운 속성 ``name``을 Spring Cloud가 아닌 좌표가 버전으로 쓰면, 이 pom에서 보이던 값 ``old``를 그대로 적는다.
        속성을 참조하는 다른 속성은 그대로 둔다. 이제 부모의 트레인을 보여 준다."""
        ref = "${" + name + "}"
        for e in self._coordinate_elements(ed):
            g = ed.text_of(e, "groupId") or ""
            v = ed.text_of(e, "version") or ""
            if ref not in v or g.startswith("org.springframework.cloud"):
                continue
            a = ed.text_of(e, "artifactId") or "?"
            ed.set_ref_version(e, v.replace(ref, old))
            c.note(f"{g}:{a} in {rel}: version {v} written as {v.replace(ref, old)} (the property {name} was "
                   "removed so that the parent decides the Spring Cloud train)")

    def _name_left_references(self, c: _Ctx, ed: PomEditor, rel: str, gone: list[str]) -> None:
        """지운 속성을 Spring Cloud가 아닌 좌표의 버전이 아직 참조하면 노트로 알린다. 그 버전은 이제 부모의 값을 읽는다.

        Counts every `${name}` of the pom's text and subtracts the uses that are accounted for: property values
        (a property that references another is left on purpose) and the versions of `org.springframework.cloud`
        coordinates; whatever is left (an extension, a plugin configuration, an element the walk does not know)
        is named."""
        for name in gone:
            ref = "${" + name + "}"
            text = ed.to_string()
            total = text.count(ref)
            if not total:
                continue
            known = sum((v or "").count(ref) for v in ed.properties().values())
            for prof in ed.children(ed.child(ed.root, "profiles"), "profile"):
                for el in ed.children(ed.child(prof, "properties")):
                    known += (ed.text_of(el) or "").count(ref)
            for e in self._coordinate_elements(ed):
                if (ed.text_of(e, "groupId") or "").startswith("org.springframework.cloud"):
                    known += (ed.text_of(e, "version") or "").count(ref)
            if total > known:
                c.note(f"{rel} still references {ref} in {total - known} place(s) after the property {name} was "
                       "removed: those places now read the parent's value; check them")

    def _held_cloud_bom(self, c: _Ctx, eds: dict[str, PomEditor], ed: PomEditor, rel: str, held: list[Any],
                        d: dict[str, Any], before: str = "") -> None:
        """이 pom이 갖고 있는 Spring Cloud BOM import를 이번 실행의 Boot에 맞춘다. 순서대로 본다.
        - 부모 체인이 Spring Cloud를 관리하면 import를 지운다. 그 import만 쓰던 속성도 지운다
        - 체인이 버전 속성을 정의하면 버전을 ``${속성}``으로 바꾼다
        - 아니면 표의 트레인과 줄(앞 두 자리)이 다를 때만 표의 트레인으로 바꾼다. 같은 줄이면 낮추지 않는다
        표에 이번 Boot의 줄이 없으면 바꾸지 않고 인수인계 한 줄을 남긴다.

        Recipes (`UpgradeSpringCloud_2025_1`) write or raise this import before the restructure; Boot refuses a
        train made for another line at start-up, so a green build alone proves nothing here. Journal `bom_imports`
        with `action` (`removed` / `property` / `raised`); the property and raised edits also get a
        `RestructureResult.bom_imports` row. The hand-over line of a removal is written by `_cloud_leftovers`
        once the poms are saved and read again."""
        from sbmig.build.cloud_bom import CLOUD_BOM, CLOUD_GROUP, cloud_release_for
        key = f"{CLOUD_GROUP}:{CLOUD_BOM}"
        raw = (ed.gav_of(held[0]).version or "").strip()
        current = (ed.resolve(raw) if raw else "") or before
        if "${" in current and before:
            current = before                                  # 속성은 앞 단계에서 지웠다. 지우기 전 값을 쓴다
        prop = raw[2:-1] if re.fullmatch(r"\$\{[^}]+\}", raw) else None
        if d["kind"] == "parent":
            # 부모가 Spring Cloud 버전을 정한다. Boot와 같다
            ed.remove_managed_dependency(CLOUD_GROUP, CLOUD_BOM)
            gone = ""
            if prop and ed.has_property(prop) and not self._property_referenced(eds, prop):
                ed.remove_property(prop)
                gone = f"; property {prop} removed (only that import used it)"
            d.setdefault("removed_imports", []).append((rel, current or raw, gone))
            c.note(f"Spring Cloud BOM import {key}:{current or raw} removed from {rel}: the parent {d['parent']} "
                   f"manages Spring Cloud{gone}")
            self._journal_cloud(c, rel, key, "removed", current or raw, None, managed_by=d["parent"])
            return
        if d["kind"] == "property":
            value, vprop, src = d["value"], d["vprop"], d["src"]
            if raw == value:
                return
            for e in held:
                ed.set_ref_version(e, value)
            c.note(f"Spring Cloud BOM import in {rel}: version {raw} replaced by {value} (property of "
                   f"{src or 'the parent chain'})")
            self._record_bom_import(c, rel, key, value, vprop, src)
            return
        boot = self._run_boot(c)
        row = cloud_release_for(c.cfg, boot)
        if row is None:
            c.followup(f"the Spring Cloud train {current or raw} in {rel} was not made for Spring Boot {boot}, and "
                       "knowledge/config/spring_cloud_bom.yml knows no released train for it: check the Spring Cloud "
                       "compatibility before the first start")
            return
        if not current or "${" in current:
            c.note(f"Spring Cloud BOM import in {rel}: version {raw} could not be resolved; left as it is")
            return
        if _train_line(current) == _train_line(row):
            return                                            # 같은 줄이면 낮추지 않는다
        if prop and ed.has_property(prop) and self._property_cloud_only(eds, prop):
            ed.set_property(prop, row)
            where = f"property {prop}"
        else:
            for e in held:
                ed.set_ref_version(e, row)
            where = "the import" + (f"; property {prop} left as it is (another coordinate uses it, or another pom "
                                    "defines it)" if prop else "")
        c.note(f"Spring Cloud train in {rel} raised from {current} to {row} ({where}): the train for Spring Boot "
               f"{boot} in knowledge/config/spring_cloud_bom.yml")
        line = f"{rel}: {key} {row} (raised from {current}: the Spring Boot {boot} train)"
        if line not in c.result.bom_imports:
            c.result.bom_imports.append(line)
        self._journal_cloud(c, rel, key, "raised", row, prop, before=current)

    def _decided_train(self, c: _Ctx, d: dict[str, Any]) -> str:
        """이 pom이 써야 할 Spring Cloud 트레인을 반환한다. 부모 체인이 정하면 그 값이고, 아니면 목표 Boot에 맞는 값이다.
        ``d``는 ``_cloud_decider``의 결과다. 빈 문자열이면 맞는 트레인을 모른다는 뜻이다."""
        from sbmig.build.cloud_bom import cloud_release_for
        if d["kind"] == "parent":
            return d["train"] or ""
        if d["kind"] == "property":
            props = dict(getattr(self._chain_facts(c), "properties", None) or {})
            return props.get(d["vprop"] or "", "") or d["train"] or ""
        return cloud_release_for(c.cfg, self._run_boot(c)) or ""

    def _profile_cloud_imports(self, c: _Ctx, ed: PomEditor, rel: str, d: dict[str, Any]) -> None:
        """profile 안의 Spring Cloud BOM import는 고치지 않는다. 트레인 줄이 규칙과 다르면 인수인계 한 줄로 알린다."""
        from sbmig.build.cloud_bom import CLOUD_BOM, CLOUD_GROUP
        want = self._decided_train(c, d)
        for prof in ed.children(ed.child(ed.root, "profiles"), "profile"):
            pid = ed.text_of(prof, "id") or "?"
            dm = ed.child(prof, "dependencyManagement")
            for e in ed.children(ed.child(dm, "dependencies"), "dependency"):
                if ed.text_of(e, "groupId") != CLOUD_GROUP or ed.text_of(e, "artifactId") != CLOUD_BOM:
                    continue
                if (ed.text_of(e, "scope") or "") != "import":
                    continue
                raw = ed.text_of(e, "version") or ""
                have = ed.resolve(raw) or raw
                if want and _train_line(have) == _train_line(want):
                    continue
                c.followup(f"the Spring Cloud BOM import in profile {pid} of {rel} keeps the train {have}, while "
                           f"{want or 'no known train'} is the train for this run's Spring Boot there: the "
                           "migration does not edit profiles; align it before that profile is used")

    def _cloud_leftovers(self, c: _Ctx, deciders: dict[str, dict[str, Any]],
                         lineage: dict[str, list[str]] | None = None) -> None:
        """저장한 pom을 다시 읽어 부모가 정하는 트레인을 가리는 정의가 남았는지 본다.
        남은 정의는 그 pom 자신과, 프로젝트의 ``<parent>``로 그 pom을 상속하는 pom에만 영향을 준다.
        영향받는 정의가 없으면 import를 지운 pom마다 부모가 정한다는 줄을 쓴다. 있으면 그 정의를 알리는 줄을 쓴다.

        Leftovers are definitions in a `<profile>`'s `<properties>` (never edited) of a name the affected pom's own
        deciding chain reads its train through."""
        lineage = lineage or {p: pom_chain(c.ws, p) for p in deciders}
        defs: list[tuple[str, str, str]] = []                 # (정의한 pom, 이름, 표시 문구)
        for x in deciders:
            try:
                ed = PomEditor(c.ws.abs(x))
            except PomEditError:
                continue
            for n in sorted(ed.properties()):
                defs.append((x, n, f"{x}: {n}"))
            for prof in ed.children(ed.child(ed.root, "profiles"), "profile"):
                pid = ed.text_of(prof, "id") or "?"
                for el in ed.children(ed.child(prof, "properties")):
                    n = ed.local_name(el)
                    defs.append((x, n, f"{x}: {n} (profile {pid})"))

        def affecting(p: str) -> list[str]:
            d = deciders[p]
            if not d["kind"]:
                return []
            chain = lineage.get(p) or [p]
            return [label for x, n, label in defs if n in d["names"] and x in chain]

        for p, d in deciders.items():
            for rel, train, gone in d.get("removed_imports", []):
                still = affecting(p)
                if still:
                    c.followup(f"Spring Cloud BOM import org.springframework.cloud:spring-cloud-dependencies:{train} "
                               f"removed from {rel}, but the train of the parent {d['parent']} can still be "
                               f"overridden by {', '.join(still)}: remove that definition")
                else:
                    c.followup(f"Spring Cloud BOM import org.springframework.cloud:spring-cloud-dependencies:{train} "
                               f"removed from {rel}: the parent {d['parent']} manages Spring Cloud{gone}")
        by_parent: dict[str, list[str]] = {}
        for p, d in deciders.items():
            if d.get("removed_imports"):
                continue
            for label in affecting(p):
                if label not in by_parent.setdefault(d["parent"], []):
                    by_parent[d["parent"]].append(label)
        for parent, items in by_parent.items():
            c.followup(f"the Spring Cloud train of the parent {parent} can be overridden by {', '.join(items)}: "
                       "the migration does not edit profiles; remove that definition")

    @staticmethod
    def _journal_cloud(c: _Ctx, rel: str, key: str, action: str, version: str, prop: str | None,
                       **extra: str) -> None:
        """Spring Cloud BOM import를 고친 기록을 저널 ``bom_imports`` 한 줄로 남긴다."""
        try:
            c.ws.journal({"event": "bom_imports", "pom": rel, "bom": key, "version": version, "property": prop,
                          "action": action, **extra})
        except OSError as e:  # pragma: no cover - bookkeeping only
            log.debug("bom_imports journal skipped: %s", e)

    @staticmethod
    def _property_referenced(eds: dict[str, PomEditor], prop: str) -> bool:
        """프로젝트 pom 어디든 ``${prop}``을 참조하면 True를 반환한다. 메모리의 내용을 본다."""
        ref = "${" + prop + "}"
        return any(ref in ed.to_string() for ed in eds.values())

    @staticmethod
    def _property_cloud_only(eds: dict[str, PomEditor], prop: str) -> bool:
        """버전 속성 ``prop``을 Spring Cloud 좌표(``org.springframework.cloud``)의 버전에만 쓰면 True를 반환한다.
        True면 속성 값을 올려도 다른 라이브러리의 버전이 바뀌지 않는다. 어디에도 쓰지 않는 속성도 True다."""
        ref = "${" + prop + "}"
        for pe in eds.values():
            total = pe.to_string().count(ref)
            if not total:
                continue
            cloud = 0
            for managed in (True, False):
                for e in pe.dependency_elements(managed):
                    g = pe.gav_of(e)
                    if ref in (g.version or ""):
                        if not g.group_id.startswith("org.springframework.cloud"):
                            return False
                        cloud += (g.version or "").count(ref)
            if cloud != total:
                return False
        return True

    def _project_manages(self, c: _Ctx, key: str) -> bool:
        """프로젝트 pom 중 하나라도 ``<dependencyManagement>``에 이 g:a를 선언했으면 True를 반환한다.
        디스크의 pom을 읽는다."""
        g, _sep, a = key.partition(":")
        for p in self._project_poms(c):
            try:
                if PomEditor(c.ws.abs(p)).has_managed_dependency(g, a):
                    return True
            except PomEditError:
                continue
        return False

    def _record_bom_import(self, c: _Ctx, rel: str, key: str, value: str, prop: str | None, src: str | None) -> None:
        """재구성이 넣은 BOM import 한 건을 결과의 ``bom_imports``(pom-verify 행)와 저널 ``bom_imports``에 기록한다."""
        what = f"{key} {value} " + (f"(property of {src or 'the parent chain'})" if prop else
                                    "(no property in the parent chain)")
        line = f"{rel}: {what}"
        if line not in c.result.bom_imports:
            c.result.bom_imports.append(line)
        try:
            c.ws.journal({"event": "bom_imports", "pom": rel, "bom": key, "version": value, "property": prop,
                          "defined_by": src})
        except OSError as e:  # pragma: no cover - bookkeeping only
            log.debug("bom_imports journal skipped: %s", e)

    def _fix_java(self, c: _Ctx, ed: PomEditor, *, top: bool) -> None:
        """pom의 Java 버전 설정을 정리한다.
        - 사내 부모가 java 버전을 관리하면(``parent_manages_java_version``) java 속성과 compiler 플러그인의 source / target /
          release를 지운다
        - 아니면 source / target을 지운다. ``maven.compiler.release``는 ``top``이거나 이미 있을 때만 대상 버전으로 둔다
        - ``java.version``이 있으면 대상 버전으로 바꾼다. compiler 플러그인의 source / target은 release로 바꾼다"""
        target = c.cfg.target.java_version
        manages = c.cfg.artifacts.parent_manages_java_version
        props = ed.properties()
        if manages:
            for k in JAVA_PROPS:
                if k in props:
                    ed.remove_property(k)
        else:
            for k in ("maven.compiler.source", "maven.compiler.target"):
                if k in props:
                    ed.remove_property(k)
            # release는 외부 부모를 상속하는 pom(top)이나 이미 있던 pom에만 둔다. 루트를 상속하는 모듈은 물려받는다
            if top or "maven.compiler.release" in props:
                ed.set_property("maven.compiler.release", target)
            if "java.version" in props:
                ed.set_property("java.version", target)
        for p in ed.find_plugins(*COMPILER_PLUGIN, where="all"):
            conf = ed.child(p, "configuration")
            if conf is None:
                continue
            had = False
            for n in ("source", "target", "testSource", "testTarget"):
                el = ed.child(conf, n)
                if el is not None:
                    ed.remove_node(el)
                    had = True
            rel = ed.child(conf, "release")
            if manages:
                if rel is not None:
                    ed.remove_node(rel)
            elif rel is not None or had:
                ed.set_child_text(conf, "release", target)
            ed.remove_if_empty(conf)

    # ================================================================== 선택 아티팩트 버전 맞춤과 pom 정리
    def _project_poms(self, c: _Ctx) -> list[str]:
        """루트 pom을 먼저, 그다음 프로젝트의 나머지 pom을 모두 반환한다.
        src/ 아래 pom은 뺀다. 테스트 데이터다."""
        root_rel = c.p("pom.xml")
        left = set(c.left_in_place)                    # 합친 모듈 폴더에 남겨 둔 pom은 손대지 않는다
        poms = [p for p in c.ws.pom_files()
                if "/src/" not in f"/{p}" and (not c.base or p.startswith(c.base + "/")) and p != root_rel
                and p not in left]
        return ([root_rel] if c.ws.exists(root_rel) else []) + poms

    def _all_poms_pass(self, c: _Ctx, *, java_fix: bool, boot_plugin_fix: bool = False,
                       only: set[str] | None = None, jstl: bool = True) -> None:
        """모든 프로젝트 pom(또는 ``only``의 pom)에 아래 정리를 적용한다.
        - remove_when_present, 필요하면 java 버전과 boot 플러그인 버전 정리
        - javax 시절 JSTL 의존성을 같은 pom에서 Jakarta JSTL로 교체(``jstl``이 참일 때)
        - 조건이 맞는 선택 사내 아티팩트 추가와 선택 사내 아티팩트 버전 맞춤
        속성은 어느 pom에든 정의돼 있을 수 있다. 그래서 pom은 모두 읽는다.

        Every mode runs this before `_pin_asis_versions`, so an optional added here is a protected key
        there."""
        paths = self._project_poms(c)
        eds: dict[str, PomEditor] = {}
        for p in paths:
            try:
                eds[p] = PomEditor(c.ws.abs(p))
            except PomEditError as e:
                c.note(f"skipped unparsable pom {p}: {e}")
        for p, ed in eds.items():
            if only is not None and p not in only:
                continue
            self._remove_unwanted(c, ed)
            if java_fix:
                self._fix_java(c, ed, top=False)
            if boot_plugin_fix:
                self._fix_boot_plugin(c, ed)
        if jstl:
            self._drop_javax_jstl(c, eds, editable=only)
        # 조건 의존성이 있으면 선택 사내 아티팩트를 먼저 선언한다. 그래야 뒤의 버전 맞춤이 같이 다룬다
        self._apply_optional_triggers(c, eds, editable=only)
        self._bump_optionals(c, eds, editable=only)
        for ed in eds.values():
            c.save(ed)

    @staticmethod
    def _plain_dependencies(ed: PomEditor) -> list[Any]:
        """pom의 ``<dependencies>``에 있는 ``<dependency>`` 요소를 반환한다. ``<profiles>`` 안도 포함한다.
        ``<dependencyManagement>`` 항목은 넣지 않는다."""
        out: list[Any] = []
        for base in [ed.root, *ed.children(ed.child(ed.root, "profiles"), "profile")]:
            out += ed.children(ed.child(base, "dependencies"), "dependency")
        return out

    def _drop_javax_jstl(self, c: _Ctx, eds: dict[str, PomEditor], *, editable: set[str] | None = None) -> None:
        """pom마다 javax 시절 JSTL 의존성을 같은 pom 안에서 Jakarta JSTL 두 아티팩트로 바꾼다.
        그 pom의 부모 체인이 두 아티팩트의 버전을 모두 관리할 때만 바꾸고, 아니면 그대로 둔다.
        pom마다 인수인계 한 줄과 저널 ``jstl_superseded``를 남긴다.

        Both jars in one WAR break every JSTL page at request time (the javax jar wins the TLD of the
        `java.sun.com/jsp/jstl/core` URI and needs `javax.servlet.jsp.tagext.TagLibraryValidator`) while the build is
        green; a module whose own code calls the JSTL classes needs the Jakarta pair where the javax jar was. So the
        rule is local: no evidence from other poms. Per `<dependencies>` block (top level and each profile), every
        listed artifact (`sbmig.core.jstl.javax_era_jstl`, shared with the framework upgrade) is replaced at the place
        of the first one by `JAKARTA_JSTL` (no version, the widest scope of the removed entries, an artifact the block
        already declares is not written twice). Managed = `_jstl_managed`; not managed or unknown: the block is left
        and the line says so. `<dependencyManagement>` stays; poms of `_project_poms` only (never one kept outside the
        migrated build, `Workspace.is_outside_build`). A `${p}` version property a replaced entry used goes when no
        project pom references it any more (`_drop_unused_properties`). docs/INTERFACES.md "v2.1z-cx"."""
        superseded = javax_era_jstl()
        if not superseded:
            return
        from sbmig.report.markdown import md_span

        def key(ed: PomEditor, el: Any) -> str:
            g = ed.resolve(ed.text_of(el, "groupId") or "") or ""
            a = ed.resolve(ed.text_of(el, "artifactId") or "") or ""
            return f"{g.strip()}:{a.strip()}"

        props: list[tuple[str, str]] = []
        for rel, ed in eds.items():
            if (editable is not None and rel not in editable) or c.ws.is_outside_build(rel):
                continue
            blocks = [ed.child(base, "dependencies")
                      for base in [ed.root, *ed.children(ed.child(ed.root, "profiles"), "profile")]]
            hits = [(blk, [el for el in ed.children(blk, "dependency") if key(ed, el) in superseded])
                    for blk in blocks if blk is not None]
            hits = [(blk, els) for blk, els in hits if els]
            if not hits:
                continue
            found = list(dict.fromkeys(key(ed, el) for _, els in hits for el in els))
            replaced = self._jstl_managed(c, ed, rel)
            if replaced:
                for blk, els in hits:
                    scopes = [(ed.text_of(el, "scope") or "").strip() for el in els]
                    scope = min((x if x in JSTL_SCOPE_ORDER else "compile" for x in scopes),
                                key=lambda x: JSTL_SCOPE_ORDER[x])
                    have = {key(ed, el) for el in ed.children(blk, "dependency")}
                    ref = els[0]
                    for ga in JAKARTA_JSTL:
                        if ga in have:
                            continue
                        g, a = ga.split(":", 1)
                        new = etree.SubElement(blk, ed.q("dependency"))
                        blk.remove(new)
                        for name, val in (("groupId", g), ("artifactId", a),
                                          ("scope", None if scope == "compile" else scope)):
                            if val:
                                etree.SubElement(new, ed.q(name)).text = val
                        ed._insert_after(ref, new)
                        ed.reindent(new)
                        ref = new
                    for el in els:
                        ver = (ed.text_of(el, "version") or "").strip()
                        if (m := re.fullmatch(r"\$\{([^}]+)\}", ver)) is not None:
                            props.append((rel, m.group(1)))
                        ed.remove_node(el)
                c.followup(f"javax-era JSTL replaced in {md_span(rel)}: {', '.join(md_span(k) for k in found)} by "
                           f"{md_span(JAKARTA_JSTL[0])} and {md_span(JAKARTA_JSTL[1])}")
                log.info("javax-era JSTL replaced in %s: %s", rel, ", ".join(found))
            else:
                c.followup(f"javax-era JSTL left in {md_span(rel)}: {', '.join(md_span(k) for k in found)} (the parent "
                           "chain does not manage the version of the Jakarta JSTL: replace it by hand)")
                log.info("javax-era JSTL left in %s (Jakarta JSTL not managed): %s", rel, ", ".join(found))
            try:
                c.ws.journal({"event": "jstl_superseded", "pom": rel, "artifacts": found, "replaced": bool(replaced)})
            except (OSError, AttributeError) as e:  # pragma: no cover - journal unavailable
                log.debug("journal jstl_superseded skipped: %s", e)
        if props:
            self._drop_unused_properties(c, eds, props, why="only the removed javax-era JSTL used it")

    def _jstl_managed(self, c: _Ctx, ed: PomEditor, rel: str) -> bool:
        """이 pom이 상속하는 부모 체인이 Jakarta JSTL 두 아티팩트의 버전을 모두 관리하면 True를 반환한다.
        체인 정보가 없으면 False다.

        Source: the parent chain facts read from the repository (`ParentChainFacts.managed_for` of the pom's own
        role parent, Boot BOM add-on excluded, through `_parent_managed`), plus the Boot BOM for a pom that imports it
        or inherits such a pom in the tree when the parent does not manage Boot (`_bom_importers`), as in
        `_fallback_capture`. The effective-pom capture is not used: it runs after this pass."""
        managed = dict(self._parent_managed(c, ed, rel, own=True))
        if not all(ga in managed for ga in JAKARTA_JSTL) and not self._manages_boot(c) \
                and rel in self._bom_importers(c):
            boot = self._boot_bom_facts(c)
            managed.update(getattr(boot, "managed", None) or {})
        return all(ga in managed for ga in JAKARTA_JSTL)

    # ================================================================== optional_bump 모드
    def _optional_bump(self, c: _Ctx) -> None:
        """``optional_bump`` 모드에서 선택 사내 아티팩트 버전 맞춤과 remove_when_present 처리만 한다.
        파일 이동이나 부모 변경은 하지 않는다.
        ``params['target']``이 있으면 그 디렉토리 아래 pom과 그 pom이 상속하는 프로젝트 안 부모만 다룬다.
        지금 계획은 이 모드를 쓰지 않는다. 다른 모드 안에서 함께 맞춘다."""
        root_rel = c.profile.root_pom.path if c.profile.root_pom else "pom.xml"
        c.base = posixpath.dirname(root_rel) if c.ws.exists(root_rel) else ""
        target = c.params.get("target")
        only: set[str] | None = None
        if target and posixpath.normpath(str(target)) not in ("", "."):
            t = posixpath.normpath(str(target))
            if t.endswith(".xml"):
                t = posixpath.dirname(t)
            c.base = ""
            below = [p for p in self._project_poms(c) if p == f"{t}/pom.xml" or p.startswith(t + "/")]
            if not below:
                c.note(f"optional_bump: no pom below {t}; nothing to do")
                return
            only = set(below)
            for p in below:
                only.update(self._chain(c, p))
        before = len(c.result.optional_bumped)
        self._all_poms_pass(c, java_fix=False, only=only, jstl=False)
        n = len(c.result.optional_bumped) - before
        where = f" below {target}" if only is not None else ""
        c.note(f"optional_bump: {n} optional artifact version(s) bumped{where}" if n
               else f"optional_bump: nothing to bump{where}")
        c.commit("spring: optional artifact bumps" + (f" ({target})" if only is not None else ""))

    def _fix_boot_plugin(self, c: _Ctx, ed: PomEditor) -> None:
        """spring-boot-maven-plugin 버전을 정리한다.
        사내 부모가 Boot를 관리하면 버전을 지운다. 아니면 리터럴 버전을 대상 Boot 버전으로 바꾼다.
        ``${...}`` 참조는 그대로 둔다."""
        manages = self._manages_boot(c)
        want = None if manages else self._boot_version_value(c, ed)
        for p in ed.find_plugins(*BOOT_PLUGIN, where="all"):
            v = ed.text_of(p, "version")
            if manages and v:
                ed.set_child_text(p, "version", None)
            elif not manages and v and v != want and not property_ref(v):
                ed.set_child_text(p, "version", want)

    def _apply_optional_triggers(self, c: _Ctx, eds: dict[str, PomEditor],
                                 editable: set[str] | None = None) -> None:
        """``when_present`` 조건이 있는 선택 사내 아티팩트를 조건 의존성을 선언한 pom에 추가한다.
        ``_bump_optionals`` 바로 전에 실행한다. 다시 실행해도 결과가 같다.
        - 그 pom이나 프로젝트 안 조상 pom이 이미 선언했으면 넣지 않는다
        - dependencyManagement에만 있는 의존성은 조건으로 보지 않는다
        - 버전, scope, type은 설정을 따른다. scope가 없으면 처음 맞은 조건 의존성의 scope를 쓴다
        - ``replaces: true``면 맞은 조건 의존성과 더 이상 쓰지 않는 버전 속성을 지운다

        Triggers: `ArtifactSpec.triggered_by`; own modules and `${...}` coordinates never match; an inherited
        `system` / `import` scope is dropped. Fills `optional_added` / `optional_replaced`, one note (the
        Handover reads it), journal `optional_triggers`."""
        specs = [s for s in c.cfg.artifacts.optional if s.when_present]
        if not specs or not eds:
            return
        own = self._own_keys(eds)
        added: list[str] = []
        replaced: list[str] = []
        dropped_props: list[tuple[str, str]] = []           # 지운 조건 의존성이 쓰던 (pom, 속성)
        for p, ed in eds.items():
            if editable is not None and p not in editable:
                continue
            above: set[str] | None = None
            drop: list[Any] = []
            for spec in specs:
                hits: list[tuple[Any, GAV]] = []
                for el in ed.dependency_elements(False):
                    g = ed.gav_of(el)
                    if not g.group_id or not g.artifact_id or "${" in g.key or g.key in own:
                        continue
                    if el not in drop and spec.triggered_by(g.key):
                        hits.append((el, g))
                if not hits:
                    continue
                names = {spec.key, *spec.aliases}
                here = {g.key for g in ed.dependencies()}
                if above is None:
                    above = self._ancestor_dependency_keys(c, p, eds)
                # 이 pom이나 조상 pom에 이미 있으면 다시 넣지 않고 버전 맞춤(_bump_optionals)에 맡긴다
                if names & (here | above):
                    continue
                scope = spec.scope or (hits[0][1].scope if hits[0][1].scope not in ("system", "import") else None)
                ed.add_dependency(GAV(group_id=spec.group_id, artifact_id=spec.artifact_id, version=spec.version,
                                      scope=scope, type=spec.type))
                matched = list(dict.fromkeys(g.key for _el, g in hits))
                added.append(f"{spec.key} → {p} (for {', '.join(matched)})")
                if not spec.replaces:
                    continue
                for el, g in hits:
                    drop.append(el)
                    replaced.append(f"{g.key} removed from {p} → {spec.key}")
                    prop = property_ref(g.version)
                    if prop:
                        dropped_props.append((p, prop))
            for el in drop:
                ed.remove_node(el)
            if drop:
                ed.remove_if_empty(ed.child(ed.root, "dependencies"))
        self._drop_unused_properties(c, eds, dropped_props)
        if not added and not replaced:
            return
        res = c.result
        res.optional_added += [x for x in added if x not in res.optional_added]
        res.optional_replaced += [x for x in replaced if x not in res.optional_replaced]
        c.note("optional artifacts added for trigger dependencies: " + "; ".join(added)
               + (" — replaced: " + "; ".join(replaced) if replaced else ""))
        log.info("optional triggers: added %s%s", "; ".join(added),
                 f"; replaced {'; '.join(replaced)}" if replaced else "")
        try:
            c.ws.journal({"event": "optional_triggers", "added": added, "replaced": replaced})
        except OSError as e:  # pragma: no cover - the journal is bookkeeping, never a reason to fail
            log.debug("optional_triggers journal skipped: %s", e)

    def _ancestor_dependency_keys(self, c: _Ctx, pom: str, eds: dict[str, PomEditor]) -> set[str]:
        """프로젝트 안 조상 pom들의 ``<dependencies>``에 있는 g:a 집합을 반환한다. 자식이 물려받는 선언이다.
        ``eds``의 편집기를 먼저 쓴다. 이번 패스에서 바뀐 내용을 보기 위해서다."""
        out: set[str] = set()
        for q in self._chain(c, pom)[1:]:
            ed = eds.get(q)
            if ed is None:
                try:
                    ed = PomEditor(c.ws.abs(q))
                except PomEditError:
                    continue
            out |= {g.key for g in ed.dependencies()}
        return out

    @staticmethod
    def _referencing_poms(eds: dict[str, PomEditor], prop: str) -> list[str]:
        """``${prop}``를 아직 참조하는 프로젝트 pom 목록을 반환한다.
        의존성, 플러그인, 다른 속성 어디든 본다."""
        ref = f"${{{prop}}}"
        return [q for q, ed in eds.items() if ref in ed.to_string()]

    def _drop_unused_properties(self, c: _Ctx, eds: dict[str, PomEditor], props: list[tuple[str, str]],
                                why: str = "only the replaced trigger used it") -> None:
        """지운 의존성이 쓰던 버전 속성을 어느 프로젝트 pom도 참조하지 않으면, 정의한 pom에서 지운다.
        참조가 남아 있으면 그대로 둔다. ``why``는 노트에 붙이는 이유다."""
        for p, prop in dict.fromkeys(props):
            if self._referencing_poms(eds, prop):
                continue
            # 자기 pom, 프로젝트 안 조상 순으로 그 선언에서 보이는 정의만 본다. 형제 pom의 속성은 건드리지 않는다
            for q in self._chain(c, p):
                ed = eds.get(q)
                if ed is not None and ed.has_property(prop):
                    ed.remove_property(prop)
                    ed.remove_if_empty(ed.child(ed.root, "properties"))
                    c.note(f"property {prop} removed from {q} ({why})")
                    break

    def _bump_optionals(self, c: _Ctx, eds: dict[str, PomEditor], editable: set[str] | None = None) -> None:
        """이미 선언된 선택 사내 아티팩트의 버전을 설정에 맞춘다.
        전이 의존성으로만 들어오는 것은 추가하지 않는다.
        - 별칭으로 선언된 것은 정식 좌표로 바꾼다
        - 부모 체인에 버전 속성이 있으면 ``${속성}`` 참조로 바꾼다
        - 버전이 ``${prop}``면 그 속성을 정의한 pom에서, 리터럴이면 그 자리에서 바꾼다
        - 버전 없는 선언은 ``<artifactId>.version`` 같은 관례 속성이 있으면 그 속성을 바꾼다
        ``editable``은 고칠 pom 범위다(None이면 전부). 다시 실행해도 결과가 같다.

        Property owners may be any pom in `eds`. Declared references = dependencies, dependencyManagement,
        plugin dependencies, annotationProcessorPaths (S6)."""
        keys = c.cfg.optional_keys()
        if not keys or not eds:
            return
        targets = {p: ed for p, ed in eds.items() if editable is None or p in editable}
        for p, ed in targets.items():                  # 1. 별칭을 정식 좌표로
            for ref in ed.artifact_refs():
                spec = keys.get(ref.key)
                if spec and ref.key != spec.key:
                    ed.rename_ref(ref.element, spec.group_id, spec.artifact_id)
                    c.note(f"{ref.key} renamed to {spec.key} in {p}")
        managed = {r.key for ed in eds.values() for r in ed.artifact_refs() if r.section == "dependencyManagement"}
        done_props: set[tuple[str, str]] = set()

        def owner_of(prop: str, here: str) -> tuple[str, PomEditor] | None:
            # 모듈이 실제로 상속하는 pom에서만 찾는다
            # 형제 pom의 같은 이름 속성을 바꾸면 버전은 그대로인데 올린 것으로 보고된다
            for cand in self._chain(c, here):
                if cand in eds and eds[cand].has_property(prop):
                    return cand, eds[cand]
            return None

        # floor(기본값)는 as-is가 더 새 버전이면 내리지 않는다. pin은 설정 버전으로 정확히 맞춘다
        policy = getattr(c.cfg.artifacts, "optional_version_policy", "floor")

        def needs(cur: str | None, target: str) -> bool:
            """버전을 바꿔야 하면 True를 반환한다.
            pin은 다르면 바꾼다. floor는 버전을 모르거나 더 낮을 때만 바꾼다."""
            if cur == target:
                return False
            if policy != "floor" or cur is None or property_ref(cur):
                return True
            lt = version_lt(cur, target)
            if lt is None:                 # 비교할 수 없으면 설정 버전으로 맞춘다
                return True
            if not lt:
                c.note(f"{target}: kept newer as-is version {cur} (optional_version_policy=floor)")
            return lt

        def record(key: str, old: str | None, new: str) -> None:
            entry = f"{key} {old or 'managed'}→{new}"
            if entry not in c.result.optional_bumped:
                c.result.optional_bumped.append(entry)

        def to_property(p: str, ed: PomEditor, ref: Any, spec: Any, prop: str, src: str) -> None:
            """버전을 부모 체인의 버전 속성 참조(``${prop}``)로 바꾼다.
            부모에서 버전이 바뀌어도 따라가게 된다.
            프로젝트가 같은 이름의 속성을 정의했으면 지운다. 체인 값을 가리기 때문이다.
            floor 정책에서 리터럴이 더 새 버전이면 리터럴을 남긴다."""
            want = f"${{{prop}}}"
            old = ref.version
            for q in self._chain(c, p):
                q_ed = eds.get(q)
                if q_ed is not None and q_ed.has_property(prop):
                    q_ed.remove_property(prop)
                    q_ed.remove_if_empty(q_ed.child(q_ed.root, "properties"))
                    c.note(f"property {prop} removed from {q}: the parent chain defines it for {spec.key}")
            if old == want:
                return
            if ref.section == "dependencies" and old is None and ref.key in managed:
                return                                 # 프로젝트에서 관리하는 쪽에서 맞춘다
            if ref.section == "dependencyManagement" and old is None:
                return
            chain_value = (getattr(self._chain_facts(c), "company_properties", None) or {}).get(prop)
            if old and not property_ref(old) and policy == "floor" and chain_value and \
                    version_lt(chain_value, old) is True:
                c.note(f"{spec.key}: kept newer as-is version {old} over ${{{prop}}}={chain_value} "
                       "(optional_version_policy=floor)")
                return
            ed.set_ref_version(ref.element, want)
            record(spec.key, old, want)
            c.note(f"optional {spec.key}: version {want} (property of {src or 'the parent chain'})")

        for p, ed in targets.items():                  # 2. 버전
            for ref in ed.artifact_refs():
                spec = keys.get(ref.key)
                if not spec:
                    continue
                # 부모 체인의 속성(property_name, artifactId 이름 규칙 순)을 먼저 찾는다. 없으면 리터럴 버전을 쓴다
                hit = self._spec_property(c, spec, ed, p)
                if hit is not None:
                    to_property(p, ed, ref, spec, *hit)
                    continue
                if not spec.version:
                    continue
                old = ref.version
                prop = property_ref(old)
                if prop:
                    own = owner_of(prop, p)
                    if own is not None:
                        # 같은 속성을 여러 선언이 공유하면 한 번만 맞추고 한 번만 기록한다
                        if (own[0], prop) in done_props:
                            continue
                        done_props.add((own[0], prop))
                        cur = own[1].get_property(prop)
                        if needs(cur, spec.version):
                            own[1].set_property(prop, spec.version)
                            record(spec.key, cur, spec.version)
                        continue
                    ed.set_ref_version(ref.element, spec.version)
                    record(spec.key, old, spec.version)
                elif old:
                    own = owner_of(spec.property_name, p) if spec.property_name else None
                    if own is not None:
                        cur = own[1].get_property(spec.property_name or "")
                        if needs(cur, spec.version):
                            own[1].set_property(spec.property_name or "", spec.version)
                        ed.set_ref_version(ref.element, f"${{{spec.property_name}}}")
                        if old != spec.version or cur != spec.version:
                            record(spec.key, old, spec.version)
                    elif needs(old, spec.version):
                        ed.set_ref_version(ref.element, spec.version)
                        record(spec.key, old, spec.version)
                else:
                    # 프로젝트 안에서 관리되는 의존성은 dependencyManagement 쪽에서 맞춘다
                    if ref.section == "dependencies" and ref.key in managed:
                        continue
                    if ref.section == "dependencyManagement":
                        continue
                    # 부모가 버전을 관리하면 리터럴로 고정하지 않고 프로젝트에 있는 관례 속성을 바꾼다
                    conv = spec.property_name or f"{spec.artifact_id}.version"
                    own = owner_of(conv, p)
                    if own is not None:
                        if (own[0], conv) in done_props:
                            continue
                        done_props.add((own[0], conv))
                        cur = own[1].get_property(conv)
                        if needs(cur, spec.version):
                            own[1].set_property(conv, spec.version)
                            record(spec.key, cur, spec.version)
                        continue
                    ed.set_ref_version(ref.element, spec.version)
                    record(spec.key, None, spec.version)

    # ================================================================== as-is 버전 이어 쓰기
    @staticmethod
    def _protected_keys(c: _Ctx) -> set[str]:
        """버전을 config가 정하는 g:a 집합을 반환한다.
        사내 부모, 역할 부모, 필수, 선택, remove_when_present 아티팩트다.
        as-is 버전 이어 쓰기와 관리 버전 정리 모두 이 g:a는 건드리지 않는다."""
        return protected_keys(c.cfg)

    @staticmethod
    def _own_keys(eds: dict[str, PomEditor]) -> set[str]:
        """프로젝트 자신의 모듈 g:a 집합을 반환한다. ``${project.groupId}:a`` 표기도 넣는다.
        버전 처리에서 이 g:a를 뺄 때 쓴다. 모듈끼리의 버전은 reactor가 정한다."""
        return own_module_keys(eds)

    @staticmethod
    def _capture_module(by_module: dict[str, Any], ed: PomEditor) -> tuple[str | None, dict[str, Any] | None]:
        """as-is 캡처의 ``by_module``에서 이 pom의 (키, 값)을 찾는다.
        effective g:a로 먼저, 없으면 artifactId로 찾는다.
        재구성이 새로 만든 모듈(``{name}-back``)처럼 캡처에 없으면 (None, None)을 반환한다."""
        aid = ed.artifact_id() or ""
        key = f"{ed.effective_group_id()}:{aid}"
        mod = by_module.get(key)
        if isinstance(mod, dict):
            return key, mod
        for k, v in by_module.items():
            if aid and k.split(":")[-1] == aid and isinstance(v, dict):
                return k, v
        return None, None

    @staticmethod
    def _asis_parent(by_module: dict[str, Any], key: str | None, default: Any) -> str | None:
        """as-is 모듈이 관리 버전을 물려받은 부모(g:a:v)를 반환한다.
        프로젝트 안 부모를 따라 올라가 처음 만나는 외부 부모다.
        모르면 캡처 전체의 ``parent``를 쓴다."""
        par: str | None = None
        cur = key
        for _ in range(20):
            mod = by_module.get(cur) if cur else None
            p = mod.get("parent") if isinstance(mod, dict) else None
            if not p:
                break
            par = str(p)
            ga = ":".join(par.split(":")[:2])
            if ga not in by_module or ga == cur:
                break
            cur = ga
        return par or (str(default) if default else None)

    def _asis_version(self, data: dict[str, Any], mkey: str | None, mod: dict[str, Any] | None,
                      key: str) -> tuple[str, str] | None:
        """g:a의 as-is 버전을 (버전, 출처)로 반환한다. as-is 빌드가 정하지 못했으면 None이다.
        모듈의 direct, 모듈의 managed, 전체 managed, 전체 direct 순으로 본다.
        출처는 ``managed by <as-is 부모>`` 또는 ``declared``다.

        The merged `direct` comes last because it is first-wins and may hold another module's explicit
        version."""
        by_module: dict[str, Any] = data.get("by_module") or {}
        scopes: list[tuple[dict[str, str], dict[str, str], str | None]] = []
        if mod is not None:
            scopes.append((mod.get("direct") or {}, mod.get("managed") or {},
                           self._asis_parent(by_module, mkey, data.get("parent"))))
        scopes.append((data.get("direct") or {}, data.get("managed") or {},
                       str(data["parent"]) if data.get("parent") else None))
        for i, (direct, managed, parent) in enumerate(scopes):
            # 모듈 범위는 direct를 먼저, 마지막 전체 범위는 managed를 먼저 본다
            last = i == len(scopes) - 1
            v = (managed.get(key) or direct.get(key)) if last else (direct.get(key) or managed.get(key))
            if not v or "${" in str(v):
                continue
            v = str(v)
            src = (f"managed by {parent or 'the as-is dependencyManagement'}" if managed.get(key) == v
                   else "declared")
            return v, src
        return None

    def _dependency_step_version(self, data: dict[str, Any] | None, mkey: str | None, mod: dict[str, Any] | None,
                                 key: str, chain_own: set[str] | dict[str, str], boot_managed: dict[str, str],
                                 boot_source: str) -> tuple[str, str, str] | None:
        """의존성 버전 단계가 이 pom의 g:a에 넣을 버전을 (버전, 출처 문구, 종류)로 반환한다.
        새 부모 체인이 관리하지 않으면 대상 Boot BOM 버전을 쓴다. as-is가 더 새 버전이면 as-is 버전을 쓴다.
        종류는 'asis' 또는 'boot-bom'이다. 둘 다 모르면 None이다.
        저장소 단계는 호출하는 쪽이 한다.

        `chain_own` = what the pom's company parent manages itself; `data` None = no as-is capture."""
        found = self._asis_version(data, mkey, mod, key) if data is not None else None
        # 체인이 관리하는 의존성은 as-is 버전을 넣고 drop 단계가 다시 비운다
        bv = boot_managed.get(key) if key not in chain_own else None
        if bv:
            newer = found is not None and (compare_versions(found[0], bv) or 0) > 0
            if not newer:
                return bv, boot_source, "boot-bom"
        if found is None:
            return None
        return found[0], f"as-is {found[1]}", "asis"

    def _non_filtered_extensions(self, c: _Ctx) -> None:
        """필터링되는 리소스 아래 바이너리 파일의 확장자를 ``<nonFilteredFileExtensions>``에 넣는다.
        maven-resources-plugin에 넣고, webResources면 maven-war-plugin에도 넣는다.
        모듈 pom이 정해진 뒤에 호출한다.
        확장자 없는 바이너리는 후속 작업으로 남긴다. 실패해도 재구성은 중단하지 않는다.

        A binary file under `<filtering>true</filtering>` fails the copy with `MalformedInputException: Input
        length = 1`. Fills `result.non_filtered_extensions` ("<pom>: ext1, ext2 -> maven-resources-plugin[,
        maven-war-plugin]"), one note, journal `non_filtered_extensions` (docs/INTERFACES.md "v2.1m")."""
        from .resources_filtering import apply_non_filtered_extensions, binary_resource_plan

        try:
            plan = binary_resource_plan(c.ws, c.cfg, self._project_poms(c))
            changed = apply_non_filtered_extensions(c.ws, plan)
        except Exception as e:  # noqa: BLE001 - an add-on: the first build reports what is left
            log.warning("nonFilteredFileExtensions skipped: %s: %s", type(e).__name__, e)
            return
        lines = plan.lines(only=changed)
        c.changed.update(changed)
        for line in lines:
            if line not in c.result.non_filtered_extensions:
                c.result.non_filtered_extensions.append(line)
        for f in plan.followups:
            c.followup(f)
        if lines:
            c.note("nonFilteredFileExtensions written for binary files under filtered resources (filtering stays "
                   "on): " + "; ".join(lines))
            log.info("nonFilteredFileExtensions: %s", "; ".join(lines))
        if not changed and not plan.followups:
            return
        try:
            c.ws.journal({"event": "non_filtered_extensions",
                          "poms": {p: plan.extensions_by_pom.get(p, []) for p in changed},
                          "plugins": {p: plan.plugins_by_pom.get(p, []) for p in changed},
                          "followups": list(plan.followups)})
        except OSError as e:  # pragma: no cover - the journal is bookkeeping, never a reason to fail
            log.debug("non_filtered_extensions journal skipped: %s", e)

    def _pin_asis_versions(self, c: _Ctx) -> None:
        """새 부모로 바꾸면서 버전이 빠진 의존성에 as-is 빌드가 쓰던 버전을 넣는다.
        ``params['asis_effective']``는 접수 때 캡처한 as-is 정보를 반환하는 함수다. 캡처가 없으면 노트만 남긴다.
        - as-is도 모르면 저장소의 최신 릴리스를 넣는다.
          버전이 하나라도 비면 effective pom을 만들 수 없기 때문이다
        - 새 부모 체인이 관리하는 버전은 바로 뒤 ``_drop_managed_versions``가 다시 비운다
        - config가 정하는 아티팩트, 자기 모듈, system scope, jar가 아닌 type, classifier는 건드리지 않는다

        Resolution order: target Boot BOM / as-is (`_dependency_step_version`), then the repository
        (`_repository_release`). Also skipped: entries managed inside the project's pom chain and entries that
        have a version (`${...}` included); non-jar / classifier entries because the captures key g:a only. A
        version-less entry nobody resolves is "unknown" only when the as-is project declared it
        (`profile.poms`): a generated starter or a coordinate OpenRewrite renamed was left version-less for
        the new chain on purpose. Pins and unknowns stay on the context; `_drop_managed_versions` settles them
        (`_settle_asis_versions`). Contract: docs/INTERFACES.md "v2.1l"."""
        c.asis_pins, c.asis_unknown, c.asis_before = {}, [], {}
        data = self._asis_capture(c)
        if data is None:
            c.note("as-is version carry-over skipped: no as-is effective pom")
            return
        protected = self._protected_keys(c)
        by_module: dict[str, Any] = data.get("by_module") or {}
        eds: dict[str, PomEditor] = {}
        for p in self._project_poms(c):
            try:
                eds[p] = PomEditor(c.ws.abs(p))
            except PomEditError as e:
                c.note(f"as-is version carry-over: skipped unparsable pom {p}: {e}")
        own = self._own_keys(eds)
        # 대상 Boot BOM의 관리 버전
        boot = self._boot_bom_facts(c)
        boot_managed: dict[str, str] = dict(getattr(boot, "managed", None) or {}) if boot is not None else {}
        boot_source = f"Boot {getattr(boot, 'version', '') or '?'} BOM (not managed by the parent chain)"
        # 버전을 모른다는 판단은 as-is 프로젝트가 선언했던 의존성에만 한다
        # 재구성이 만든 starter나 OpenRewrite가 바꾼 좌표는 일부러 버전 없이 둔 것이다
        inventory = [*c.profile.poms, c.profile.root_pom] if c.profile.root_pom else list(c.profile.poms)
        asis_keys = {d.key for pi in inventory for d in (pi.dependencies or [])
                     if d.group_id and d.artifact_id}
        c.asis_keys = asis_keys
        for p, ed in eds.items():
            mkey, mod = self._capture_module(by_module, ed)
            # 부모 체인이 직접 관리하는 버전은 이 pom이 상속하는 사내 부모의 것만 본다
            chain_own = set(self._parent_managed(c, ed, p, own=True))
            # 프로젝트 pom 체인의 dependencyManagement가 관리하는 의존성은 그쪽에서 버전을 받는다
            local: set[str] = set()
            for q in self._chain(c, p):
                q_ed = eds.get(q)
                if q_ed is None:
                    try:
                        q_ed = PomEditor(c.ws.abs(q))
                    except PomEditError:
                        continue
                local |= {d.key for d in q_ed.managed_dependencies() if d.version}
            for el in ed.dependency_elements(False):
                g = ed.gav_of(el)
                if g.version or not g.group_id or not g.artifact_id or "${" in g.key:
                    continue
                if g.key in protected or g.key in own or (g.scope or "") == "system" or g.key in local:
                    continue
                if (g.type or "jar") != "jar" or g.classifier:
                    continue
                step = self._dependency_step_version(data, mkey, mod, g.key, chain_own, boot_managed, boot_source)
                found: tuple[str, str] | None = (step[0], step[1]) if step is not None else None
                kind = step[2] if step is not None else "asis"
                if found is None:
                    # 버전이 하나라도 비면 effective pom 캡처가 모델 검증에서 실패한다. 그러면 넣은 버전이 모두 되돌려진다
                    # 그래서 저장소 버전으로 채운다. 새 체인이 관리하면 drop 단계가 다시 비운다
                    rel = self._repository_release(c, g.group_id, g.artifact_id)
                    if rel is None:
                        if g.key in asis_keys and (p, g.key) not in c.asis_unknown:
                            c.asis_unknown.append((p, g.key))
                        continue
                    found, kind = (rel, REPO_PIN_SOURCE), "repository"
                v, how = found
                if p not in c.asis_before:
                    # 원래 내용을 기억해 둔다. 버전을 다시 비워 pom이 원래대로 돌아오면 바뀐 파일 목록에서 뺀다
                    c.asis_before[p] = (c.ws.abs(p).read_bytes(), p in c.changed)
                ed.set_ref_version(el, v)
                c.asis_pins[(p, g.key)] = (v, f"{g.key}: {v} ← {how} ({p})", kind)
        for ed in eds.values():
            c.save(ed)
        for _v, entry, _kind in c.asis_pins.values():
            if entry not in c.result.versions_pinned:
                c.result.versions_pinned.append(entry)

    @staticmethod
    def _asis_capture(c: _Ctx) -> dict[str, Any] | None:
        """접수 때 캡처한 as-is 정보(``params['asis_effective']()``)를 재구성마다 한 번만 읽어 반환한다.
        없거나 읽지 못했거나 비어 있으면 None을 반환한다.
        버전 이어 쓰기와, 레시피가 올린 버전인지 판단하는 쪽이 같은 값을 보게 하기 위해서다."""
        if c.asis_data_loaded:
            return c.asis_data
        c.asis_data_loaded = True
        fn = c.params.get("asis_effective")
        data: Any = None
        if callable(fn):
            try:
                data = fn()
            except Exception as e:  # noqa: BLE001 - a broken capture must never fail the restructure
                log.warning("as-is effective pom for the version carry-over failed: %s: %s",
                            type(e).__name__, e)
                data = None
        if not isinstance(data, dict) or not (data.get("direct") or data.get("managed") or data.get("by_module")):
            data = None
        c.asis_data = data
        return data

    def _repository_release(self, c: _Ctx, group_id: str, artifact_id: str) -> str | None:
        """저장소에서 g:a의 최신 정식 릴리스를 찾아 반환한다. 프리릴리스는 뺀다.
        찾지 못하거나 조회가 실패하면 None을 반환한다. 예외는 던지지 않는다.

        Repository order is `RepositoryLookup`'s (`build.repository_url`, settings mirrors, Central); the
        lookup is made once per restructure call, on first use."""
        try:
            if not c.repo_lookup_made:
                c.repo_lookup_made = True
                from sbmig.build import repo_versions
                c.repo_lookup = repo_versions.RepositoryLookup(c.cfg)
            if c.repo_lookup is None:
                return None
            from sbmig.build.repo_versions import newest_stable_release
            return newest_stable_release(c.repo_lookup, group_id, artifact_id)[0]
        except Exception as e:  # noqa: BLE001 - no repository answer = unknown, never a failed restructure
            log.debug("repository releases of %s:%s unavailable: %s: %s", group_id, artifact_id,
                      type(e).__name__, e)
            return None

    def _undo_asis_pins(self, c: _Ctx) -> list[tuple[str, str]]:
        """이번 패스가 넣은 as-is 버전 중 아직 그 값 그대로인 것을 지우고, 지운 (pom, g:a) 목록을 반환한다."""
        by_pom: dict[str, dict[str, str]] = {}
        for (p, k), (v, _e, kind) in c.asis_pins.items():
            if kind == "boot-bom":
                continue                     # 대상 Boot BOM의 버전은 되돌리지 않는다. 추측한 값이 아니다
            by_pom.setdefault(p, {})[k] = v
        undone: list[tuple[str, str]] = []
        for p, keys in by_pom.items():
            try:
                ed = PomEditor(c.ws.abs(p))
            except PomEditError:
                continue
            for el in ed.dependency_elements(False):
                g = ed.gav_of(el)
                if keys.get(g.key) is not None and g.version == keys[g.key]:
                    ed.remove_version(el)
                    if (p, g.key) not in undone:
                        undone.append((p, g.key))
            c.save(ed)
        return undone

    def _settle_asis_versions(self, c: _Ctx, managed_of: dict[str, dict[str, str]] | None,
                              unpinned: list[tuple[str, str, str]]) -> None:
        """as-is 버전 이어 쓰기를 마무리한다. ``_drop_managed_versions`` 끝에서 호출한다.
        - 새 체인이 다시 비운 버전(``unpinned``)은 결과에서 뺀다. 남은 것은 노트와 저널에 기록한다
        - 저장소에서 가져와 남긴 버전은 담당자가 확인하도록 후속 작업을 남긴다
        - 버전을 모르는데 새 체인도 관리하지 않는 의존성은 ``versions_unknown``과 후속 작업으로 남긴다
        - 새 체인의 effective pom이 없으면(``managed_of``가 None) 넣은 버전을 모두 되돌린다

        Why undo everything without `managed_of` (Maven unavailable or failed): whether the new chain manages
        a pin is unknown, and a kept pin could fix a Boot starter at the as-is Boot version; the build reports
        what is really missing and the fix loop fills it."""
        pins, unknown = c.asis_pins, list(c.asis_unknown)
        if not pins and not unknown:
            return
        undone: list[tuple[str, str]] = self._undo_asis_pins(c) if managed_of is None and pins else []
        removed = {(p, k) for p, k, _m in unpinned} | set(undone)
        for pk in removed:
            entry = pins[pk][1] if pk in pins else None
            if entry in c.result.versions_pinned:
                c.result.versions_pinned.remove(entry)  # type: ignore[arg-type]
        for p, (raw, was_changed) in c.asis_before.items():
            try:
                if not was_changed and c.ws.abs(p).read_bytes() == raw:
                    c.changed.discard(p)
            except OSError:
                pass
        kept_pk = [pk for pk in pins if pk not in removed]
        kept = [pins[pk][1] for pk in kept_pk]
        kept_asis = [pins[pk][1] for pk in kept_pk if pins[pk][2] == "asis"]
        kept_repo = [pk for pk in kept_pk if pins[pk][2] == "repository"]
        kept_boot = [pins[pk][1] for pk in kept_pk if pins[pk][2] == "boot-bom"]
        # 되돌린 저장소 버전이 as-is에서 선언했던 의존성이면 다시 버전을 모르는 의존성으로 분류한다
        for pk in undone:
            if pins[pk][2] == "repository" and pk[1] in c.asis_keys and pk not in unknown:
                unknown.append(pk)
        still: list[str] = []
        for p, k in unknown:
            if managed_of is not None and (managed_of.get(p) or {}).get(k):
                continue                                    # 새 체인이 관리하므로 비워 둔다
            item = f"{k} ({p})"
            still.append(item)
            if item not in c.result.versions_unknown:
                c.result.versions_unknown.append(item)
            c.followup(f"declare a version for {k} in {p} or manage it in the parent — the as-is build did "
                       "not resolve one")
        for p, k in kept_repo:
            c.followup(f"confirm {k} {pins[(p, k)][0]} in {p}: the as-is build did not resolve a version, so "
                       "sbmig took the newest release the repository has")
        unpinned_asis = [(p, k, m) for p, k, m in unpinned if pins.get((p, k), ("", "", "asis"))[2] == "asis"]

        def few(items: list[str]) -> str:
            uniq = list(dict.fromkeys(items))               # 여러 pom의 같은 g:a는 한 번만 쓴다
            return ", ".join(uniq[:5]) + (" …" if len(uniq) > 5 else "")
        if kept_asis:
            c.note(f"{len(kept_asis)} dependency version(s) carried over from the as-is build (not managed "
                   f"by the new parent chain): {few([e.split(': ')[0] for e in kept_asis])}")
        if kept_boot:
            # Boot BOM으로 고정한 버전은 전부 기록한다. 인수인계가 이 노트에서 찾는다
            listed = list(dict.fromkeys(e.split(" ← ")[0].replace(": ", " ", 1) for e in kept_boot))
            c.note(f"{BOOT_PIN_NOTE_PREFIX} {', '.join(listed)}")
        if kept_repo:
            named = [f"{k} {pins[(p, k)][0]}" for p, k in kept_repo]
            c.note(f"{len(kept_repo)} dependency version(s) taken from the repository (newest release; the "
                   f"as-is build did not resolve them): {few(named)}")
        if unpinned_asis:
            # 여기서는 as-is 버전만 알린다. 다시 비운 저장소 버전은 캡처를 위한 임시 값이었다
            c.note(f"{len(unpinned_asis)} as-is version(s) not carried over: managed by the new parent chain "
                   f"({few([f'{k} {m}' for _p, k, m in unpinned_asis])})")
        if undone:
            c.note(f"as-is version carry-over undone for {len(undone)} dependency(ies): no effective pom of "
                   "the new parent chain (and no Boot BOM facts) to tell which of them it manages — the build "
                   f"reports the missing ones ({few([k for _p, k in undone])})")
        if still:
            c.note(f"{len(still)} version-less dependency(ies) the as-is build did not resolve either: "
                   f"{few(still)}")
        try:
            c.ws.journal({"event": "versions_pinned", "pinned": kept, "unknown": still,
                          "from_repository": [pins[pk][1] for pk in kept_repo], "from_boot_bom": kept_boot,
                          "managed_by_new_chain": [f"{k} {m} ({p})" for p, k, m in unpinned],
                          "undone": [f"{k} ({p})" for p, k in undone]})
        except OSError as e:  # pragma: no cover - the journal is bookkeeping, never a reason to fail
            log.debug("versions_pinned journal skipped: %s", e)

    # ================================================================== 관리 버전 정리
    def _drop_managed_versions(self, c: _Ctx) -> None:
        """새 부모 체인이 관리하는 버전을 <dependencies>에서 지운다(``layout.drop_managed_versions``).
        - gte는 관리 버전이 같거나 더 새 버전일 때만 지운다. any는 항상 지우고, off는 지우지 않는다
        - 관리 버전은 ``params['effective_pom']``에서 얻는다. 없으면 사내 부모 체인 정보로 대신한다
        - 둘 다 없으면 정리를 건너뛰고 앞에서 넣은 as-is 버전을 되돌린다
        - config가 정하는 아티팩트, 자기 모듈, system scope, jar가 아닌 type / classifier, 플러그인은 건드리지 않는다

        `params["effective_pom"]` returns the effective dependency management of the tree as it is now (shape
        of `sbmig.build.effective.load_effective`) or None. The declaring module's `by_module` entry (g:a,
        then artifactId) wins over the merged `managed` map. Unknown comparison under gte -> keep;
        unresolvable `${...}` versions are kept; properties stay.

        The pins `_pin_asis_versions` wrote just before (`c.asis_pins`) are checked by the same rule (gte even
        when the mode is `off`; an unknown comparison empties the pin); a repository / Boot BOM pin is emptied
        whenever the new chain manages the artifact. An emptied pin is not an "explicit version dropped" (the
        as-is pom never declared it), and a pin kept because it is newer is a carried-over version. A newer
        explicit version that only a recipe raised (`_recipe_raised`) is dropped too. `_fallback_capture` =
        the in-house parent chain's facts read from its poms, plus the Boot BOM for poms importing it when no
        parent manages Boot; its pins are emptied, the others stay (no undo). Also runs
        `_drop_managed_management_entries`. Contract: docs/INTERFACES.md "v2.1l"."""
        mode = c.cfg.layout.drop_managed_versions
        pins = c.asis_pins
        c.drop_managed_of, c.drop_managed_exact = None, False
        exact = False
        # off여도 이번 패스가 넣은 버전은 확인해야 한다. 그래서 넣은 것이 없을 때만 캡처를 건너뛴다
        # 버전을 모르는 의존성만 남았으면 그 빈 버전 때문에 Maven 캡처는 어차피 실패한다
        if mode == "off" and not pins:
            self._settle_asis_versions(c, None, [])
            return
        fn = c.params.get("effective_pom")
        data: Any = None
        if callable(fn):
            try:
                data = fn()
            except Exception as e:  # noqa: BLE001 - a broken capture must never fail the restructure
                log.warning("effective pom for the managed-version cleanup failed: %s: %s", type(e).__name__, e)
                data = None
        per_pom: dict[str, dict[str, str]] | None = None
        if not isinstance(data, dict) or not (data.get("managed") or data.get("by_module")):
            # 캡처가 없으면 사내 부모 체인 정보를 쓴다. 그것도 없으면 정리를 건너뛰고 넣은 버전을 되돌린다
            fallback = self._fallback_capture(c)
            if fallback is None:
                if mode != "off":
                    c.note("managed-version cleanup skipped: no effective pom")
                c.managed_source = "none"
                self._settle_asis_versions(c, None, [])
                return
            data, per_pom, why = fallback
            c.managed_source = "parent chain facts"
            c.note(f"managed-version source: {why}; the effective pom of the new parent chain is unavailable")
        else:
            c.managed_source = "effective pom"
            exact = True
            c.note("managed-version source: effective pom of the new parent chain")
        protected = self._protected_keys(c)
        merged_managed: dict[str, str] = data.get("managed") or {}
        by_module: dict[str, Any] = data.get("by_module") or {}
        eds: dict[str, PomEditor] = {}
        for p in self._project_poms(c):
            try:
                eds[p] = PomEditor(c.ws.abs(p))
            except PomEditError as e:
                c.note(f"managed-version cleanup: skipped unparsable pom {p}: {e}")
        own = self._own_keys(eds)
        dropped: list[str] = []
        kept_newer: list[str] = []
        kept_pin_newer: list[str] = []
        unpinned: list[tuple[str, str, str]] = []
        managed_of: dict[str, dict[str, str]] = {}
        dropped_refs: list[tuple[str, str]] = []      # 지운 명시 버전이 참조하던 (pom, 속성)
        props_of: dict[str, dict[str, str]] = {}       # pom별 속성. dependencyManagement 정리에 쓴다
        recipe_dropped: list[str] = []                # 레시피가 올려서 관리 버전보다 새 버전이 된 것
        asis = self._asis_capture(c) if mode == "gte" else None
        for p, ed in eds.items():
            amkey, amod = self._capture_module(asis.get("by_module") or {}, ed) if asis else (None, None)
            aid = ed.artifact_id() or ""
            mod = by_module.get(f"{ed.effective_group_id()}:{aid}")
            if mod is None:
                mod = next((v for k, v in by_module.items() if aid and k.split(":")[-1] == aid), None)
            managed = (mod.get("managed") or {}) if isinstance(mod, dict) else merged_managed
            if per_pom is not None and p in per_pom:
                managed = per_pom[p]             # 이 pom은 Boot BOM을 import한다. 부모가 Boot를 관리하지 않는 경우다
            managed_of[p] = managed
            props: dict[str, str] = {}
            # 조상 pom의 속성부터 쌓고 자기 pom의 속성으로 마지막에 덮어쓴다. Maven 상속과 같은 우선순위다
            for q in reversed(self._chain(c, p)):
                q_ed = eds.get(q)
                if q_ed is None:
                    try:
                        q_ed = PomEditor(c.ws.abs(q))
                    except PomEditError:
                        continue
                props.update(q_ed.properties())
            props_of[p] = props
            for el in ed.dependency_elements(False):
                g = ed.gav_of(el)
                if not g.version or g.key in protected or g.key in own or (g.scope or "") == "system":
                    continue
                if (g.type or "jar") != "jar" or g.classifier:
                    continue
                pin = pins.get((p, g.key))
                is_pin = pin is not None and pin[0] == g.version
                if mode == "off" and not is_pin:
                    continue
                explicit = self._resolve_version(ed, g.version, props)
                m = managed.get(g.key)
                if explicit is None or not m:
                    continue
                if is_pin and pin is not None and pin[2] == "boot-bom" and c.managed_source != "effective pom":
                    continue    # 체인 정보로는 관리하지 않는다고 봤다. 이 판단은 실제 캡처만 바꿀 수 있다
                if is_pin and pin is not None and pin[2] in ("repository", "boot-bom"):
                    pass        # 새 체인이 관리하면 버전과 상관없이 비운다
                # gte에서는 관리 버전이 더 낮으면 지우지 않는다. 버전이 내려가 쓰던 API가 사라질 수 있다
                elif mode in ("gte", "off"):
                    cmp = compare_versions(m, explicit)
                    if cmp is None and not is_pin:
                        continue
                    if cmp is not None and cmp < 0:
                        # 관리 버전보다 새 명시 버전이라도, as-is 빌드에서 관리 버전 이하였거나 없었으면 지운다
                        # 담당자가 고정한 것이 아니라 레시피가 올린 버전이다
                        asis_v = self._recipe_raised(asis, amkey, amod, g.key, m) if not is_pin else False
                        if asis_v is not False:
                            ed.remove_version(el)
                            recipe_dropped.append(f"{g.key} {explicit} (as-is {asis_v or '-'}, managed {m}, {p})")
                            dropped_refs += [(p, name) for name in re.findall(r"\$\{([^}]+)\}", g.version)]
                            continue
                        # sbmig가 넣은 as-is 버전은 따로 보고한다. as-is pom에 명시된 버전이 아니다
                        kept_as = kept_pin_newer if is_pin else kept_newer
                        kept_as.append(f"{g.key} {explicit} (managed {m}, {p})")
                        continue
                ed.remove_version(el)
                if is_pin:
                    unpinned.append((p, g.key, m))
                else:
                    dropped.append(f"{g.key}: {explicit} → managed {m} ({p})")
                    dropped_refs += [(p, name) for name in re.findall(r"\$\{([^}]+)\}", g.version)]
        # 자기 <dependencyManagement> 항목은 import한 BOM보다 우선한다. 남기면 `spring-security-*` 4.2.7이 7.x를 덮는다
        # 그래서 체인이나 import한 BOM이 같거나 더 새 버전으로 관리하는 항목은 지운다
        if mode != "off":
            dropped_mgmt = self._drop_managed_management_entries(c, eds, props_of, protected, own, dropped_refs)
            if dropped_mgmt:
                c.result.managed_versions_dropped.extend(d for d in dropped_mgmt
                                                         if d not in c.result.managed_versions_dropped)
                c.note(f"{len(dropped_mgmt)} as-is dependencyManagement entr(ies) removed: the parent chain / the imported Boot "
                       f"BOM manages them at an equal or newer line and an own entry would win over the BOM: "
                       f"{', '.join(d.split(': ')[0] for d in dropped_mgmt[:5])}{' …' if len(dropped_mgmt) > 5 else ''}")
        # 지운 명시 버전만 쓰던 버전 속성(spring.version=5.3.31 등)도 지운다. 이제 쓰는 곳이 없다
        self._drop_dead_version_properties(c, eds, dropped_refs)
        for ed in eds.values():
            c.save(ed)
        c.result.managed_versions_dropped.extend(d for d in dropped if d not in c.result.managed_versions_dropped)
        c.result.recipe_versions_dropped.extend(d for d in recipe_dropped if d not in c.result.recipe_versions_dropped)
        for d in recipe_dropped:
            c.note(f"recipe-raised version dropped: {d}")
        if dropped:
            c.note(f"{len(dropped)} explicit dependency version(s) dropped: managed by the new parent chain "
                   f"(layout.drop_managed_versions={mode}): {', '.join(d.split(': ')[0] for d in dropped[:5])}"
                   f"{' …' if len(dropped) > 5 else ''}")
        if kept_newer:
            c.note(f"explicit version(s) newer than the parent-managed one kept: {', '.join(kept_newer[:5])}"
                   f"{' …' if len(kept_newer) > 5 else ''}")
        if kept_pin_newer:
            c.note("carried-over version newer than the parent-managed one kept: "
                   f"{', '.join(kept_pin_newer[:5])}{' …' if len(kept_pin_newer) > 5 else ''}")
        c.drop_managed_of, c.drop_managed_exact = managed_of, exact
        self._settle_asis_versions(c, managed_of, unpinned)

    # ================================================================== annotation processor paths
    def _processor_path_versions(self, c: _Ctx) -> None:
        """maven-compiler-plugin의 annotation processor path 중 버전이 없는 것에 버전을 넣는다.
        ``_drop_managed_versions`` 다음에 호출한다. 관리되는 g:a는 그대로 둔다.
        버전은 이 pom의 의존성, 의존성 단계가 넣을 버전, 다른 프로젝트 pom의 버전 하나 순으로 정한다.
        넣은 버전은 ``versions_pinned``에 기록한다. 정하지 못하면 노트 한 줄을 남긴다.

        maven-compiler-plugin resolves a version-less `<path>` only from dependency management (`Cannot find
        version for annotation processor path`). For each such path (build / plugin management / profiles /
        executions; protected and own-module keys and `${…}` coordinates skipped) the first that applies: (1)
        managed — the pom's or a project ancestor's `<dependencyManagement>` entry with a version, or the new
        chain's managed versions for THIS pom (what `_drop_managed_versions` saw: the effective pom's module,
        else the per-parent facts) → left; (2) this pom's dependency of the same g:a / classifier / type with
        a version → the same text; (3) what the dependency step writes (`_dependency_step_version`); (4) the
        other project poms' one literal version; (5) left + one note. The new chain's managed versions are
        keyed by g:a, so they make a plain jar path "managed" only; a path with a
        classifier or another type is managed only through an own-chain entry of the same classifier and type.
        Maybe managed: when those versions are not the effective pom's (`c.drop_managed_exact` false: parent chain
        facts, or nothing), a pom whose chain imports a BOM or carries a `<dependencyManagement>` in a profile gets
        nothing from steps 2 to 4 (that management is invisible here, and a written version would override it), one
        note per path; the Boot BOM import the facts already account for is not such a reason. Steps 3 and 4 need a
        plain jar path, and need the new chain's managed versions: without the effective pom and without parent
        chain facts it is unknown whether the chain manages the g:a, so only step 2 writes. Step 3 needs the as-is
        capture (the dependency step writes nothing without it). A version the dependency step took from the
        repository's newest release in this run (`c.asis_pins` kind `repository`) is named as such by step 2 and does
        not count as declared for step 4. Never the repository's newest release. Lines in `versions_pinned`, one
        summary note, journal `versions_pinned` with `section: annotationProcessorPaths`. Never fails the
        restructure."""
        eds: dict[str, PomEditor] = {}
        for p in self._project_poms(c):
            try:
                eds[p] = PomEditor(c.ws.abs(p))
            except PomEditError:
                continue
        protected = self._protected_keys(c)
        own = self._own_keys(eds)
        todo: list[tuple[str, Any, Any, str, str, str]] = []
        for p, ed in eds.items():
            for el, prof in ed.annotation_processor_paths():
                g, a = ed.text_of(el, "groupId") or "", ed.text_of(el, "artifactId") or ""
                if not g or not a or ed.text_of(el, "version") or "${" in g + a:
                    continue
                key = f"{g}:{a}"
                if key in protected or key in own:
                    continue
                todo.append((p, el, prof, key, ed.text_of(el, "classifier") or "", ed.text_of(el, "type") or "jar"))
        if not todo:
            return
        managed_of = c.drop_managed_of
        exact = managed_of is not None and c.drop_managed_exact
        if managed_of is None:
            # 관리 버전 정리가 캡처를 하지 않았거나 얻지 못했으면 사내 부모 체인 정보로 대신 판단한다
            fb = self._fallback_capture(c)
            if fb is not None:
                fb_data, per_pom, _why = fb
                merged: dict[str, str] = dict(fb_data.get("managed") or {})
                managed_of = {p: (per_pom[p] if per_pom is not None and p in per_pom else merged) for p in eds}
        def repo_guess(q: str, key: str, version: str | None) -> bool:
            # 의존성 단계가 이번 실행에서 저장소 최신 릴리스로 넣은 버전인지 확인한다
            pin = c.asis_pins.get((q, key))
            return pin is not None and pin[2] == "repository" and pin[0] == version

        # 대신 정한 관리 버전에 이미 들어 있는 Boot BOM import는 이유로 보지 않는다. 무엇을 관리하는지 알고 있다
        known_boot: set[str] = set()
        if not exact and not self._manages_boot(c):
            bf = self._boot_bom_facts(c)
            if bf is not None and not getattr(bf, "empty", True):
                known_boot = self._bom_importers(c)
        maybe_of: dict[str, str | None] = {}

        def maybe_managed(p: str) -> str | None:
            # effective pom 없이는 보이지 않는 관리(프로젝트 안 BOM import, 프로필의 dependencyManagement)를 찾는다
            if p in maybe_of:
                return maybe_of[p]
            why: str | None = None
            for q in self._chain(c, p):
                q_ed = eds.get(q)
                if q_ed is None:
                    try:
                        q_ed = PomEditor(c.ws.abs(q))
                    except PomEditError:
                        continue
                for d in q_ed.managed_dependencies():
                    if (d.scope or "") != "import":
                        continue
                    if d.key == f"{BOOT_GROUP}:spring-boot-dependencies" and p in known_boot:
                        continue
                    why = f"the BOM {d.key} imported in {q}"
                    break
                if why is None:
                    for pr in q_ed.children(q_ed.find("profiles"), "profile"):
                        if q_ed.children(q_ed.find_in(pr, "dependencyManagement/dependencies"), "dependency"):
                            why = (f"the <dependencyManagement> of profile {q_ed.text_of(pr, 'id') or '?'} "
                                   f"in {q}")
                            break
                if why is not None:
                    break
            maybe_of[p] = why
            return why

        # 4단계 후보는 이번 단계가 쓰기 전의 선언으로 정한다. 그래야 pom 순서에 따라 답이 바뀌지 않는다
        # 의존성 단계가 저장소에서 고른 버전은 선언된 버전이 아니므로 뺀다
        declared: dict[str, dict[str, set[str]]] = {}
        for q, q_ed in eds.items():
            refs = [q_ed.gav_of(e) for e in [*q_ed.dependency_elements(False), *q_ed.dependency_elements(True)]]
            for d in refs:
                if repo_guess(q, d.key, d.version):
                    continue
                if d.version and (d.type or "jar") == "jar" and not d.classifier and (d.scope or "") != "import":
                    declared.setdefault(d.key, {}).setdefault(q, set()).add(d.version)
            for el, _prof in q_ed.annotation_processor_paths():
                v = q_ed.text_of(el, "version")
                if v and (q_ed.text_of(el, "type") or "jar") == "jar" and not q_ed.text_of(el, "classifier"):
                    k = f"{q_ed.text_of(el, 'groupId') or ''}:{q_ed.text_of(el, 'artifactId') or ''}"
                    declared.setdefault(k, {}).setdefault(q, set()).add(v)
        data = self._asis_capture(c)
        by_module: dict[str, Any] = (data or {}).get("by_module") or {}
        boot = self._boot_bom_facts(c)
        boot_managed: dict[str, str] = dict(getattr(boot, "managed", None) or {}) if boot is not None else {}
        boot_source = f"Boot {getattr(boot, 'version', '') or '?'} BOM (not managed by the parent chain)"
        local_of: dict[str, set[tuple[str, str, str]]] = {}
        written: list[tuple[str, str, str, str]] = []
        unknown: list[str] = []
        for p, el, prof, key, cls, typ in todo:
            ed = eds[p]
            label = key + (f" (classifier {cls})" if cls else "") + (f" (type {typ})" if typ != "jar" else "")
            plain = not cls and typ == "jar"
            if p not in local_of:
                # 이 pom과 프로젝트 안 조상의 dependencyManagement 중 버전이 있는 항목이다
                local: set[tuple[str, str, str]] = set()
                for q in self._chain(c, p):
                    q_ed = eds.get(q)
                    if q_ed is None:
                        try:
                            q_ed = PomEditor(c.ws.abs(q))
                        except PomEditError:
                            continue
                    local |= {(d.key, d.classifier or "", d.type or "jar")
                              for d in q_ed.managed_dependencies() if d.version}
                local_of[p] = local
            local = set(local_of[p])
            if prof is not None:
                local |= {(d.key, d.classifier or "", d.type or "jar")
                          for d in (ed.gav_of(e) for e in ed.children(ed.find_in(prof, "dependencyManagement/dependencies"),
                                                                        "dependency")) if d.version}
            # 1단계: 관리되는 path는 그대로 둔다. Maven이 dependencyManagement에서 버전을 찾는다
            # 새 체인의 관리 버전은 g:a 기준이라 classifier나 다른 type이 없는 path에만 쓴다
            if (key, cls, typ) in local or (plain and managed_of is not None and (managed_of.get(p) or {}).get(key)):
                continue
            maybe = None if exact else maybe_managed(p)
            if maybe is not None:
                unknown.append(f"{label} ({p})")
                c.note(f"annotation processor path {label} in {p} left without a version: it may be managed by "
                       f"{maybe} (no effective pom of the new parent chain to tell)")
                continue
            # 2단계: 같은 pom에 있는 같은 의존성의 버전을 쓴다. processor와 라이브러리 버전이 같아진다
            dep_els = ed.children(ed.child(prof, "dependencies"), "dependency") if prof is not None else []
            dep_els += ed.dependency_elements(False)
            own_v = next((d.version for d in (ed.gav_of(e) for e in dep_els)
                          if d.key == key and d.version and (d.classifier or "") == cls and (d.type or "jar") == typ),
                         None)
            own_src = ("the pom's own dependency (repository newest release)" if repo_guess(p, key, own_v)
                       else "the pom's own dependency")
            found: tuple[str, str] | None = (own_v, own_src) if own_v else None
            why = ""
            if found is None and not plain:
                why = "the pom declares no dependency of the same classifier / type with a version"
            elif found is None and managed_of is None:
                why = ("the managed versions of the new parent chain are unknown (no effective pom, no parent chain "
                       "facts)")
            elif found is None:
                mkey, mod = self._capture_module(by_module, ed) if data is not None else (None, None)
                chain_own = set(self._parent_managed(c, ed, p, own=True))
                # as-is 캡처가 없으면 3단계도 건너뛴다. 의존성 단계가 아무것도 넣지 않는다
                step = (self._dependency_step_version(data, mkey, mod, key, chain_own, boot_managed, boot_source)
                        if data is not None else None)
                if step is not None:
                    found = (step[0], step[1])
                else:
                    others = {q: vs for q, vs in (declared.get(key) or {}).items() if q != p}
                    vals = sorted({v for vs in others.values() for v in vs})
                    lits = [v for v in vals if "${" not in v]
                    props = [v for v in vals if "${" in v]
                    if len(lits) > 1:
                        why = f"the project's other poms declare more than one version ({', '.join(lits)})"
                    elif props:
                        why = f"the project's other poms declare it only through a property ({', '.join(props)})"
                    elif lits:
                        found = (lits[0], f"the project's other poms ({', '.join(sorted(others))})")
                    else:
                        why = "no project pom, as-is build or Boot BOM names one; the build reports it"
            if found is None:
                unknown.append(f"{label} ({p})")
                c.note(f"annotation processor path {label} in {p} left without a version: {why}")
                continue
            v, src = found
            ed.set_ref_version(el, v)
            entry = f"{key}: {v} ← {src} (annotationProcessorPaths, {p})"
            written.append((p, key, v, entry))
            if entry not in c.result.versions_pinned:
                c.result.versions_pinned.append(entry)
        for ed in eds.values():
            c.save(ed)
        if written:
            named = [f"{k} {v} ({p})" for p, k, v, _e in written]
            c.note(f"{len(written)} annotation processor path version(s) written: "
                   + ", ".join(named[:5]) + (" …" if len(named) > 5 else ""))
        if not written and not unknown:
            return
        try:
            c.ws.journal({"event": "versions_pinned", "section": "annotationProcessorPaths",
                          "pinned": [e for _p, _k, _v, e in written], "unknown": unknown})
        except OSError as e:  # pragma: no cover - the journal is bookkeeping, never a reason to fail
            log.debug("processor path versions journal skipped: %s", e)

    # ================================================================== 부모 체인이 정하는 값과 속성 이름
    def _manages_boot(self, c: _Ctx) -> bool:
        """``artifacts.parent_manages_spring_boot``의 실제 적용 값을 재구성마다 한 번 정해 반환한다.
        true / false는 그대로 쓴다. auto면 부모 체인이 spring-boot-dependencies를 상속하거나 import할 때 true다.
        체인을 읽지 못하면 true를 반환한다. auto로 정했으면 노트를 남긴다.

        auto reads `ParentChainFacts.reaches_boot_bom`, else `not boot_bom_added`."""
        if c.manages_boot is None:
            v = c.cfg.artifacts.parent_manages_spring_boot
            if isinstance(v, bool):
                c.manages_boot = v
            else:
                c.manages_boot, why = manages_boot_from_facts(self._chain_facts(c))
                c.note(f"artifacts.parent_manages_spring_boot: auto → {str(c.manages_boot).lower()} ({why})")
        return bool(c.manages_boot)

    def _chain_names_for(self, c: _Ctx, ed: PomEditor | None, rel: str | None = None, *,
                         parent: GAV | None = None) -> dict[str, str]:
        """이 pom이 상속으로 볼 수 있는 부모 체인의 회사 속성을 {이름: 정의한 pom}으로 반환한다.
        이 pom이나 프로젝트 안 최상위 조상의 ``<parent>``가 가리키는 체인에서 회사 pom이 정의한 이름만 담는다.
        루트별 정보가 없으면 회사 속성 전체를 반환한다. 어느 루트인지 모르면 빈 dict다."""
        chain = self._chain_facts(c)
        if chain is None or getattr(chain, "empty", True):
            return {}
        # 회사 pom이 정의한 속성만 쓴다. Boot BOM(org.springframework.*)의 lombok.version 같은 속성은 참조하지 않는다
        sources: dict[str, str] = dict(getattr(chain, "company_property_sources", None) or {})
        by_root: dict[str, list[str]] = dict(getattr(chain, "root_properties", None) or {})
        if not by_root:
            return dict(sources)
        coords: list[str] = []
        par = parent if parent is not None else (ed.get_parent() if ed is not None else None)
        if par is not None and par.version:
            coords.append(f"{par.group_id}:{par.artifact_id}:{par.version}")
        if rel and c.ws.exists(rel):
            top = self._chain(c, rel)[-1]
            try:
                tpar = PomEditor(c.ws.abs(top)).get_parent()
                if tpar is not None and tpar.version:
                    coords.append(f"{tpar.group_id}:{tpar.artifact_id}:{tpar.version}")
            except PomEditError:
                pass
        root = next((x for x in coords if x in by_root), None)
        return {n: sources[n] for n in by_root.get(root, []) if n in sources} if root else {}

    def _bom_version(self, c: _Ctx, ed: PomEditor | None, family: str, literal: str | None, *,
                     parent: GAV | None = None) -> tuple[str | None, str | None, str | None]:
        """BOM import에 쓸 버전을 (값, 속성 이름, 정의한 pom)으로 반환한다.
        ``layout.bom_version_properties[family]`` 중 이 pom의 부모 체인이 정의한 첫 이름을 ``${이름}``으로 쓴다.
        없으면 (``literal``, None, None)을 반환한다."""
        names = self._chain_names_for(c, ed, c.ws.rel(ed.path) if ed is not None else None, parent=parent)
        for n in (getattr(c.cfg.layout, "bom_version_properties", None) or {}).get(family, []) or []:
            if n in names:
                return f"${{{n}}}", n, names[n] or None
        return literal, None, None

    def _boot_version_value(self, c: _Ctx, ed: PomEditor | None, *, parent: GAV | None = None) -> str:
        """부모가 Boot를 관리하지 않을 때 spring-boot-maven-plugin 등에 쓸 Boot 버전을 반환한다.
        부모 체인 속성이 있으면 그 참조를 쓴다. 없으면 대상 버전이다."""
        value, _prop, _src = self._bom_version(c, ed, "spring_boot", c.cfg.target.spring_boot_version, parent=parent)
        return value or c.cfg.target.spring_boot_version

    def _spec_property(self, c: _Ctx, spec: Any, ed: PomEditor, rel: str | None) -> tuple[str, str] | None:
        """사내 아티팩트(필수 / 선택) 버전에 쓸 부모 체인 속성을 (이름, 정의한 pom)으로 반환한다. 없으면 None이다.
        후보는 spec의 ``property_name``, ``<artifactId>.version``, ``<artifactId>-version``, ``<stem>.version``
        순이다.
        그중 이 pom의 체인이 정의한 첫 이름을 고른다. stem은 artifactId 끝의 -starter / -bom / -parent를 뗀 이름이다."""
        names = self._chain_names_for(c, ed, rel)
        if not names:
            return None
        return next(((n, names[n]) for n in self._spec_property_names(spec) if n in names), None)

    @staticmethod
    def _spec_property_names(spec: Any) -> list[str]:
        """사내 아티팩트의 버전을 담을 수 있는 부모 체인 속성 이름을 찾는 순서대로 반환한다."""
        a = spec.artifact_id
        stem = re.sub(r"-(?:starter|bom|parent)$", "", a)
        return list(dict.fromkeys([*([spec.property_name] if spec.property_name else []),
                                   f"{a}.version", f"{a}-version", f"{stem}.version"]))

    def _spec_version(self, c: _Ctx, spec: Any, ed: PomEditor, what: str) -> str | None:
        """사내 아티팩트에 쓸 버전을 반환한다.
        부모 체인 속성이 있으면 ``${속성}``을 반환하고 노트를 남긴다.
        없으면 spec의 버전을 반환한다. 그 값이 None이면 관리 버전을 따른다는 뜻이다."""
        rel = c.ws.rel(ed.path)
        hit = self._spec_property(c, spec, ed, rel)
        if hit is None:
            return spec.version
        prop, src = hit
        c.note(f"{what} {spec.key}: version ${{{prop}}} (property of {src or 'the parent chain'})")
        return f"${{{prop}}}"

    # ================================================================== Boot BOM 정보와 부모 체인 정보
    def _boot_bom_facts(self, c: _Ctx) -> Any:
        """``sbmig.build.boot_bom``에서 Boot BOM 정보를 재구성마다 한 번만 읽어 반환한다. 읽지 못하면 None이다.
        모듈 속성으로 호출한다. 그래서 테스트에서 가짜 구현으로 바꿀 수 있다(tests/conftest.py)."""
        if not c.bom_facts_loaded:
            c.bom_facts_loaded = True
            try:
                from sbmig.build import boot_bom
                c.bom_facts = boot_bom.load_boot_bom_facts(c.cfg)
            except Exception as e:  # noqa: BLE001 - facts are an aid, never a failed restructure
                log.debug("Boot BOM facts unavailable: %s: %s", type(e).__name__, e)
                c.bom_facts = None
        return c.bom_facts

    def _bom_importers(self, c: _Ctx) -> set[str]:
        """``spring-boot-dependencies``를 import하는 프로젝트 pom과 그 pom을 프로젝트 안에서 상속하는 pom 집합을 반환한다.
        부모가 Boot를 관리하지 않는 설정에서 재구성이 BOM을 넣은 곳이다."""
        importing: set[str] = set()
        poms = self._project_poms(c)
        for p in poms:
            try:
                ed = PomEditor(c.ws.abs(p))
            except PomEditError:
                continue
            if any(g.key == f"{BOOT_GROUP}:spring-boot-dependencies" and (g.scope or "") == "import"
                   for g in ed.managed_dependencies()):
                importing.add(p)
        return {p for p in poms if importing & set(self._chain(c, p))} if importing else set()

    def _chain_facts(self, c: _Ctx) -> Any:
        """사내 부모 체인 정보(``sbmig.build.parent_chain``)를 재구성마다 한 번만 읽어 반환한다. 읽지 못하면 None이다.
        읽으면 저널 ``parent_chain_facts``를 남기고 Boot BOM이 없는지 확인한다(``_warn_no_boot_bom``).
        모듈 속성으로 호출한다. 그래서 테스트에서 가짜 구현으로 바꿀 수 있다."""
        if not c.chain_facts_loaded:
            c.chain_facts_loaded = True
            try:
                from sbmig.build import parent_chain
                c.chain_facts = parent_chain.load_parent_chain_facts(c.cfg)
            except Exception as e:  # noqa: BLE001 - facts are an aid, never a failed restructure
                log.debug("parent chain facts unavailable: %s: %s", type(e).__name__, e)
                c.chain_facts = None
            f = c.chain_facts
            if f is not None:
                try:
                    c.ws.journal({"event": "parent_chain_facts", "roots": list(f.roots), "poms": f.poms,
                                  "managed": len(f.managed), "properties": len(f.properties),
                                  "boot_bom_added": bool(f.boot_bom_added), "unreadable": list(f.unreadable)})
                except (OSError, AttributeError) as e:  # pragma: no cover - bookkeeping only
                    log.debug("parent_chain_facts journal skipped: %s", e)
                self._warn_no_boot_bom(c, f)
        return c.chain_facts

    def _parent_managed(self, c: _Ctx, ed: PomEditor | None, rel: str | None, *, own: bool) -> dict[str, str]:
        """이 pom이 실제로 상속하는 사내 부모의 관리 버전을 반환한다.
        루트 pom은 base-parent, 모듈은 역할 부모의 것이다.
        부모별 정보가 없으면 합친 관리 버전을 반환한다.
        ``own``이면 Boot BOM 추가분을 뺀다.

        The parent is the pom's own `<parent>`, else its top-most in-repo ancestor's
        (`ParentChainFacts.managed_for`).
        Per-parent sets are missing on a test stand-in. Shared rule: `chain_managed_for`."""
        return chain_managed_for(self._chain_facts(c), c.ws, ed, rel, own=own)

    def _warn_no_boot_bom(self, c: _Ctx, facts: Any) -> None:
        """``parent_manages_spring_boot: true``인데 사내 부모 체인에 Boot BOM이 없으면(``boot_bom_added``) 알린다.
        플래그 ``parent-chain-no-boot-bom``, 노트, 저널 ``parent_chain_no_boot_bom``, 인수인계 첫 줄을 남긴다."""
        # 명시적으로 true일 때만 경고한다. auto는 체인을 보고 스스로 false가 되어 BOM을 직접 import한다
        if c.cfg.artifacts.parent_manages_spring_boot is not True or not getattr(facts, "boot_bom_added", False):
            return
        roots = ", ".join(getattr(facts, "roots", None) or []) or "-"
        target = c.cfg.target.spring_boot_version
        if PARENT_NO_BOOT_BOM_FLAG not in c.result.flags:
            c.result.flags.append(PARENT_NO_BOOT_BOM_FLAG)
        c.note(f"the in-house parent chain ({roots}) does not import the Spring Boot BOM although "
               f"artifacts.parent_manages_spring_boot is true — this run's pins followed the Boot {target} BOM")
        c.followup(parent_no_boot_bom_followup(roots, target))
        try:
            c.ws.journal({"event": "parent_chain_no_boot_bom", "roots": list(getattr(facts, "roots", None) or []),
                          "target": target})
        except OSError as e:  # pragma: no cover - bookkeeping only
            log.debug("parent_chain_no_boot_bom journal skipped: %s", e)

    def _fallback_capture(self, c: _Ctx) -> tuple[dict[str, Any], dict[str, dict[str, str]] | None, str] | None:
        """재구성 뒤 effective pom 캡처가 없을 때 대신 쓸 관리 버전을 만든다.
        사내 부모 체인 정보를 모든 pom에 적용한다. 부모가 Boot를 관리하지 않으면 BOM을 import하는 pom에 Boot BOM도 적용한다.
        겹치면 Maven처럼 체인 선언이 이긴다.
        ``(캡처 형태, pom별 관리 버전 | None, 출처 문구)``를 반환한다. 쓸 정보가 없으면 None이다."""
        chain = self._chain_facts(c)
        # 체인이 직접 관리하는 것만 쓴다. Boot BOM 추가분으로 명시 버전을 지우면 버전 없는 의존성이 남는다
        chain_managed: dict[str, str] = dict(chain.own_managed) if chain is not None and not chain.empty else {}
        per_pom: dict[str, dict[str, str]] | None = None
        # 부모별 관리 버전이 있으면 pom마다 실제로 상속하는 부모의 것을 쓴다. 다른 부모가 관리하는 버전을 지우지 않기 위해서다
        if chain_managed and getattr(chain, "root_managed", None):
            per_pom = {}
            for p in self._project_poms(c):
                try:
                    ed = PomEditor(c.ws.abs(p))
                except PomEditError:
                    continue
                per_pom[p] = self._parent_managed(c, ed, p, own=True)
        extra = ""
        if not self._manages_boot(c):
            importers = self._bom_importers(c)
            boot = self._boot_bom_facts(c) if importers else None
            if boot is not None and not getattr(boot, "empty", True):
                per_pom = dict(per_pom or {})
                per_pom.update({p: {**boot.managed, **per_pom.get(p, chain_managed)} for p in importers})
                extra = (f"Boot BOM {boot.version} ({len(boot.managed)} managed) for the {len(importers)} pom(s) "
                         "importing it")
        if not chain_managed and not per_pom:
            return None
        parts = []
        if chain_managed:
            parts.append(f"parent chain facts — {', '.join(chain.roots)} ({len(chain_managed)} managed artifacts"
                         + ("; + the Boot BOM" if chain.boot_bom_added else "") + ")")
        if extra:
            parts.append(extra)
        capture = {"managed": chain_managed, "direct": {}, "plugins": {}, "properties": {}, "parent": None,
                   "modules": [], "by_module": {}}
        return capture, per_pom, " + ".join(parts)

    def _override_name_sets(self, c: _Ctx) -> tuple[set[str], set[str]]:
        """``_drop_bom_property_overrides``가 다룰 속성 이름 두 집합을 반환한다.
        첫째는 사내 부모 체인이 정의한 ``*.version`` 속성, 둘째는 체인 정보 없이 쓰는 ``layout.parent_property_names``다.
        재구성이 직접 넣는 Java 수준 속성은 뺀다. 지우면 안 되는 속성이다.
        ``layout.drop_bom_property_overrides``가 꺼져 있으면 둘 다 빈 집합이다."""
        if not getattr(c.cfg.layout, "drop_bom_property_overrides", True):
            return set(), set()
        return override_name_sets(c.cfg, self._chain_facts(c), lambda: self._manages_boot(c))

    def _override_names(self, c: _Ctx) -> set[str]:
        """``_drop_bom_property_overrides``가 다룰 속성 이름 전체를 반환한다."""
        bom_names, parent_names = self._override_name_sets(c)
        return bom_names | parent_names

    def _drop_managed_management_entries(self, c: _Ctx, eds: dict[str, PomEditor], props_of: dict[str, dict[str, str]],
                                         protected: set[str], own: set[str],
                                         dropped_refs: list[tuple[str, str]]) -> list[str]:
        """프로젝트 pom의 ``<dependencyManagement>`` 항목 중 새 부모 체인이 같거나 더 새 버전으로 관리하는 것을 지운다.
        자기 항목은 import한 BOM보다 우선한다. 남기면 as-is 버전이 체인 버전을 덮어쓴다.
        - BOM import, 자기 모듈, 보호 대상, system, 풀 수 없는 ``${...}``, 관리 버전보다 새 버전은 그대로 둔다
        - 지운 항목이 참조하던 속성은 ``dropped_refs``에 넣는다
        지운 항목 목록을 반환한다. 실패해도 예외를 던지지 않고 경고 로그만 남긴다."""
        out: list[str] = []
        try:
            chain = self._chain_facts(c)
            if chain is None or getattr(chain, "empty", True):
                return out
            manages_boot = self._manages_boot(c)
            importers = self._bom_importers(c) if not manages_boot else set()
            boot = self._boot_bom_facts(c) if importers else None
            boot_managed: dict[str, str] = dict(getattr(boot, "managed", None) or {}) if boot is not None else {}
            for p, ed in eds.items():
                # pom마다 실제로 상속하는 사내 부모의 관리 버전과 비교한다
                base = self._parent_managed(c, ed, p, own=not manages_boot)
                facts_m = {**(boot_managed if p in importers else {}), **base}
                if not facts_m:
                    continue
                props = props_of.get(p, {})
                for el in list(ed.dependency_elements(True)):
                    g = ed.gav_of(el)
                    if (g.scope or "") in ("import", "system") or (g.type or "jar") == "pom":
                        continue
                    if not g.version or not g.key or g.key in protected or g.key in own:
                        continue
                    m = facts_m.get(g.key)
                    if not m:
                        continue
                    explicit = self._resolve_version(ed, g.version, props)
                    if explicit is None:
                        continue
                    cmp = compare_versions(m, explicit)
                    if cmp is None or cmp < 0:
                        continue                      # 비교할 수 없거나 더 새 버전이면 담당자가 고정한 것으로 보고 둔다
                    ed.remove_managed_dependency(g.group_id, g.artifact_id)
                    out.append(f"{g.key}: {explicit} → managed {m} ({p}, dependencyManagement)")
                    dropped_refs += [(p, name) for name in re.findall(r"\$\{([^}]+)\}", g.version)]
        except Exception as e:  # noqa: BLE001 - a cleanup never fails the restructure
            log.warning("dependencyManagement cleanup skipped: %s: %s", type(e).__name__, e)
        return out

    def _drop_dead_version_properties(self, c: _Ctx, eds: dict[str, PomEditor],
                                      refs: list[tuple[str, str]]) -> None:
        """지운 명시 버전이 참조하던 속성(``${spring.version}`` 등) 중 이제 아무도 참조하지 않는 것을 정의한 pom에서 지운다.
        남겨 두면 이전 버전 값이 사람과 구조 검토를 헷갈리게 한다.
        부모 체인 속성 이름은 ``_drop_bom_property_overrides``가 따로 처리한다. pom 밖에서 참조하는 속성은 남긴다.

        `refs` = (pom, name) of every `${name}` in a dropped version. Fills
        `result.version_properties_removed`
        ("<pom>: name=value"), one note."""
        if not refs:
            return
        skip = self._override_names(c)
        removed: list[str] = []
        cands = [(p, prop) for p, prop in dict.fromkeys(refs)
                 if prop not in skip and not self._referencing_poms(eds, prop)]
        # pom 밖(필터링되는 리소스, assembly descriptor)에서 참조하는 속성은 남긴다. Maven이 그 값을 치환한다
        used = names_referenced_outside_poms(c.ws, [prop for _p, prop in cands], eds.keys()) if cands else set()
        for p, prop in cands:
            if prop in used:
                continue
            for q in self._chain(c, p):
                ed = eds.get(q)
                if ed is not None and ed.has_property(prop):
                    value = ed.get_property(prop)
                    ed.remove_property(prop)
                    ed.remove_if_empty(ed.child(ed.root, "properties"))
                    removed.append(f"{q}: {prop}={value}")
                    break
        if not removed:
            return
        res = c.result
        res.version_properties_removed += [x for x in removed if x not in res.version_properties_removed]
        shown = ", ".join(x.split(": ", 1)[1] for x in removed[:6]) + (" …" if len(removed) > 6 else "")
        c.note(f"{len(removed)} version propert(ies) removed: no dependency references them after the "
               f"parent-managed versions were dropped: {shown}")
        log.info("version properties removed after the version drop: %s", "; ".join(removed))

    def _drop_orphan_version_properties(self, c: _Ctx) -> None:
        """값이 버전이나 Java 수준처럼 생겼는데 어느 프로젝트 pom도 참조하지 않는 속성을 이름과 상관없이 지운다.
        이름 규칙이 놓치는 표기(``java-version``, ``org.springSecurity-version``)를 잡기 위해서다.
        체인 속성 이름과 Java 속성(``JAVA_PROPS``)은 건너뛴다. 다른 단계가 처리한다.
        예외를 던지지 않는다.

        Fills `result.version_properties_removed`, one note."""
        # 부모 체인 정보를 읽었을 때만 실행한다. 체인을 모르면 체인이 어떤 이름을 쓰는지 알 수 없다
        if not getattr(c.cfg.layout, "drop_bom_property_overrides", True):
            return
        facts = self._chain_facts(c)
        if not (getattr(facts, "managed", None) or getattr(facts, "properties", None)):
            return
        try:
            eds: dict[str, PomEditor] = {}
            for p in self._project_poms(c):
                try:
                    eds[p] = PomEditor(c.ws.abs(p))
                except PomEditError:
                    continue
            # 체인이 ``${이름}``으로 참조하는 속성은 남긴다. 프로젝트 값이 체인에 반영된다
            chain_refs = set(getattr(facts, "referenced_properties", None) or ())
            skip = set(self._override_names(c)) | set(JAVA_PROPS) | set(getattr(facts, "properties", None) or {}) | chain_refs
            # 필터링되는 리소스나 assembly descriptor가 참조하는 속성은 남긴다. Maven이 그 값을 치환한다
            removed = orphan_version_properties(
                eds, skip, outside=lambda names: names_referenced_outside_poms(c.ws, names, eds.keys()))
            if not removed:
                return
            for q, _name, _value in removed:
                eds[q].save()
                c.changed.add(q)
            lines = [f"{q}: {n}={v}" for q, n, v in removed]
            res = c.result
            res.version_properties_removed += [x for x in lines if x not in res.version_properties_removed]
            shown = ", ".join(f"{n}={v}" for _q, n, v in removed[:6]) + (" …" if len(removed) > 6 else "")
            c.note(f"{len(removed)} orphan version propert(ies) removed: an as-is version / Java level that no pom "
                   f"references any more: {shown}")
            log.info("orphan version properties removed: %s", "; ".join(lines))
        except Exception as e:  # noqa: BLE001 - a cleanup must never fail the restructure
            log.warning("orphan version property cleanup skipped: %s: %s", type(e).__name__, e)

    def _drop_bom_property_overrides(self, c: _Ctx) -> None:
        """프로젝트 pom의 ``<properties>`` 중 사내 부모 체인이 정의한 버전 속성과 이름이 같은 것을 지운다.
        as-is 값(``spring-boot.version=2.5.15``)이 상속에서 부모 값을 이겨 이전 버전을 끌어오지 않게 하기 위해서다.
        - 체인이 Boot 부모를 상속하면 Boot BOM의 속성 이름도 대상이다
        - ``layout.parent_property_names``는 체인에 없어도 지울 이름이다
        - 어느 pom이 ``${이름}``을 아직 참조하면 그 속성은 두고 노트를 남긴다
        ``layout.drop_bom_property_overrides``로 이 단계를 끌 수 있다.

        Repeated until nothing changes (a removed property may have been the last reference of another). Fills
        `result.bom_properties_removed` ("<pom>: name=value") and `result.bom_property_sources` (name -> the
        chain pom defining it), one note per origin, journal `bom_property_overrides` (`source`: `parent
        chain` / `parent_property_names` / both)."""
        chain_names, parent_names = self._override_name_sets(c)
        names = chain_names | parent_names
        if not names:
            return
        chain = c.chain_facts
        defined_by: dict[str, str] = dict(getattr(chain, "property_sources", None) or {}) if chain is not None else {}
        eds: dict[str, PomEditor] = {}
        for p in self._project_poms(c):
            try:
                eds[p] = PomEditor(c.ws.abs(p))
            except PomEditError:
                continue
        removed: list[str] = []
        for _ in range(10):                                    # 속성 하나를 지우면 다른 속성의 참조가 사라질 수 있다
            progress = False
            for p, ed in eds.items():
                for name, value in list(ed.properties().items()):
                    if name not in names or self._referencing_poms(eds, name):
                        continue
                    ed.remove_property(name)
                    ed.remove_if_empty(ed.child(ed.root, "properties"))
                    removed.append(f"{p}: {name}={value}")
                    progress = True
            if not progress:
                break
        kept: list[str] = []
        for p, ed in eds.items():
            for name in ed.properties():
                if name in names:
                    refs = self._referencing_poms(eds, name)
                    kept.append(f"{p}: {name} (referenced by {', '.join(refs)})")
                    c.note(f"property {name} kept: still referenced by {', '.join(refs)}")
        for ed in eds.values():
            c.save(ed)
        res = c.result
        res.bom_properties_removed += [x for x in removed if x not in res.bom_properties_removed]

        def name_of(entry: str) -> str:
            return entry.split(": ", 1)[1].split("=", 1)[0].split(" ", 1)[0]
        for x in removed:
            if name_of(x) in chain_names and defined_by.get(name_of(x)):
                res.bom_property_sources[name_of(x)] = defined_by[name_of(x)]
        # 이름의 출처에 따라 문구를 나눈다
        # 설정 목록에도 있는 이름은 체인으로 분류한다. 체인 쪽 설명이 더 정확하다
        by_chain = [x for x in removed if name_of(x) in chain_names]
        by_parent = [x for x in removed if name_of(x) not in chain_names]

        def shown(items: list[str]) -> str:
            return ", ".join(x.split(": ", 1)[1] for x in items[:6]) + (" …" if len(items) > 6 else "")
        if by_chain:
            roots = ", ".join(getattr(chain, "roots", None) or []) or "-"
            c.note(f"{len(by_chain)} as-is version propert(ies) removed: they override the in-house parent chain's "
                   f"properties of the same name ({roots}): {shown(by_chain)}")
        if by_parent:
            c.note(f"{len(by_parent)} as-is propert(ies) removed: they override the in-house parent's properties of "
                   f"the same name (layout.parent_property_names): {shown(by_parent)}")
        if removed:
            log.info("parent property overrides removed: %s", "; ".join(removed))
        if not removed and not kept:
            return
        # 실제로 맞은 이름의 출처만 표시한다. 설정 목록이 있다고 항상 두 출처를 표시하지 않는다
        matched = {name_of(x) for x in removed + kept}
        source = " + ".join(x for x, on in (("parent chain", bool(matched & chain_names)),
                                             ("parent_property_names", bool(matched - chain_names))) if on)
        try:
            c.ws.journal({"event": "bom_property_overrides", "removed": removed, "kept": kept, "source": source})
        except OSError as e:  # pragma: no cover - the journal is bookkeeping, never a reason to fail
            log.debug("bom_property_overrides journal skipped: %s", e)

    def _recipe_raised(self, asis: dict[str, Any] | None, mkey: str | None, mod: dict[str, Any] | None, key: str,
                       managed: str) -> str | None | bool:
        """관리 버전보다 새 명시 버전이 레시피가 올린 것인지 판단한다.
        - as-is 버전이 관리 버전 이하이면 그 버전을, as-is에 없었으면 None을 반환한다.
          둘 다 지운다는 뜻이다
        - as-is도 관리 버전보다 새 버전이었거나(담당자가 고정한 버전), 캡처가 없거나, 비교할 수 없으면 False를 반환한다.
          남긴다는 뜻이다"""
        if asis is None:
            return False
        found = self._asis_version(asis, mkey, mod, key)
        if found is None:
            return None
        cmp = compare_versions(managed, found[0])
        return found[0] if cmp is not None and cmp >= 0 else False

    @staticmethod
    def _resolve_version(ed: PomEditor, version: str, props: dict[str, str]) -> str | None:
        """리터럴 버전은 그대로, ``${prop}``는 pom 체인의 속성으로 풀어서 반환한다.
        중첩은 5단계까지 푼다.
        풀지 못하면 None을 반환한다. 호출하는 쪽은 그 의존성을 그대로 둔다."""
        return resolve_version(ed, version, props)

    # ================================================================== Spring Boot as-is 프로젝트의 pom만 고치기
    def _boot_pom(self, c: _Ctx) -> None:
        """``boot_pom`` 모드에서 Spring Boot as-is 프로젝트의 디렉토리는 그대로 두고 pom만 바꾼다.
        - 루트는 ``artifacts.parent``, boot 모듈은 ``boot_parent``, 나머지 모듈은 ``comp_parent``를 부모로 둔다
        - 역할 부모를 쓰지 않으면 모듈은 계속 루트를 상속한다
        - 모듈이 없는 단일 Boot 앱은 ``layout.boot_single_module: wrap``일 때 ``{name}-boot``로 감싼다.
          split이면 ``apply``가 이 모드 대신 ``_layout``으로 나눈다
        다시 실행해도 결과가 같다.

        Boot modules = `profile.boot_modules`, else modules whose pom has spring-boot-maven-plugin or that
        hold a @SpringBootApplication class (`_boot_dirs`). Contract of the split: docs/INTERFACES.md
        "v2.1z-bf"."""
        root_rel = c.profile.root_pom.path if c.profile.root_pom else "pom.xml"
        c.base = posixpath.dirname(root_rel)
        if not c.ws.exists(root_rel):
            raise RestructureError(f"root pom not found: {root_rel}")
        root = PomEditor(c.ws.abs(root_rel))
        self._resolve_names(c, root)
        coords = self._root_coords(root, c.profile)
        before = set(c.changed)
        wrapped = False
        if not root.modules():
            if any(c.ws.exists(c.p(d)) for d in self._source_roots(c, root)):
                self._boot_wrap(c, root, coords)
                root = PomEditor(c.ws.abs(root_rel))
                wrapped = True
            else:
                c.note("boot_pom: the root pom has no modules and no sources; pom-only edits on the root")
        boot_dirs = [c.p(c.boot_rel)] if wrapped else self._boot_dirs(c, root)
        boots, comps = self._boot_in_place(c, root, coords, boot_dirs)
        for bd in boots:
            others = tuple(o for o in boots if o != bd)
            self._write_placeholders(c, f"{bd}/src/main/resources", under=bd if others else None, others=others)
        self._placeholder_followup(c)
        self._all_poms_pass(c, java_fix=True, boot_plugin_fix=True)
        self._non_filtered_extensions(c)
        self._pin_asis_versions(c)
        self._drop_managed_versions(c)
        self._processor_path_versions(c)
        self._cloud_trains(c)
        self._drop_bom_property_overrides(c)
        self._drop_orphan_version_properties(c)      # 이름 규칙으로 못 찾은 as-is 버전 속성
        self._wire_bundled_jars(c, layout=False)
        r = c.result
        if boots:
            r.boot_module = boots[0]
            try:
                r.boot_packaging = PomEditor(c.ws.abs(f"{boots[0]}/pom.xml")).packaging()
            except PomEditError:
                r.boot_packaging = None
        else:
            c.followup("boot_pom: no boot module found (no module pom with spring-boot-maven-plugin or a "
                       "@SpringBootApplication class) — every module got the comp parent")
        if len(comps) == 1:
            r.comp_module = comps[0]
        c.note(f"boot_pom: directories kept — boot module(s) {', '.join(boots) or '-'}"
               + (f", other module(s) {', '.join(comps)}" if comps else ""))
        if set(c.changed) == before and not wrapped:
            c.note("boot_pom: already in place (root and module parents already configured)")
        c.commit("restructure: boot_pom parents / mandatory / optional (directories kept)")

    def _boot_single_split(self, c: _Ctx) -> bool:
        """``boot_pom`` 모드에서 루트 pom이 곧 Boot 앱이고 ``layout.boot_single_module``이 split이면 True를 반환한다.
        루트에 <modules>가 없고 소스가 있으면 앱 자체로 본다.
        이때 ``apply``는 ``_layout``으로 나눈다."""
        if getattr(c.cfg.layout, "boot_single_module", "split") != "split":
            return False
        root_rel = c.profile.root_pom.path if c.profile.root_pom else "pom.xml"
        if not c.ws.exists(root_rel):
            return False
        try:
            root = PomEditor(c.ws.abs(root_rel))
        except PomEditError:
            return False
        if root.modules():
            return False
        c.base = posixpath.dirname(root_rel)
        self._resolve_names(c, root)
        return any(c.ws.exists(c.p(d)) for d in self._source_roots(c, root))

    def _boot_dirs(self, c: _Ctx, root: PomEditor) -> list[str]:
        """boot 모듈 디렉토리 목록을 반환한다.
        분석의 ``profile.boot_modules``를 쓴다. 없으면 spring-boot-maven-plugin이 <build><plugins>에 있거나
        src/main/java에 @SpringBootApplication이 있는 모듈을 찾는다."""
        if c.profile.boot_modules:
            return [c.p(posixpath.normpath(d.rstrip("/"))) for d in c.profile.boot_modules]
        out: list[str] = []
        root_rel = c.p("pom.xml")
        for pom in self._project_poms(c):
            if pom == root_rel:
                continue
            d = posixpath.dirname(pom) or "."
            try:
                ed = PomEditor(c.ws.abs(pom))
            except PomEditError:
                continue
            if ed.packaging() == "pom":
                continue
            if ed.has_plugin(*BOOT_PLUGIN, where="build") or any(
                    self._locate_class(c, fqcn, self._java_dirs(c, d)) for fqcn in c.profile.source.main_classes):
                out.append(d)
        if out:
            c.note(f"boot_pom: boot module(s) detected by pom / @SpringBootApplication: {', '.join(out)}")
        return out

    def _boot_wrap(self, c: _Ctx, root: PomEditor, coords: GAV) -> None:
        """모듈이 없는 단일 Boot 앱을 ``{name}-boot`` 모듈로 감싼다.
        - 소스 루트와 ``lib/``를 ``{name}-boot/``로 옮기고, as-is 루트 pom을 그 모듈의 pom으로 쓴다
        - 모듈 pom은 artifactId를 ``<root>-boot``로 바꾸고 groupId / version을 명시한다.
          패키징은 유지한다
        - 루트는 관리 항목(속성, dependencyManagement, pluginManagement, repositories)만 남긴 aggregator가 된다
        부모 지정은 이어서 ``_boot_in_place``가 한다.
        ``{name}-boot``가 이미 있으면 RestructureError를 던진다."""
        L = c.cfg.layout
        boot = c.p(c.boot_rel)
        if c.ws.exists(boot):
            raise RestructureError(f"boot_pom: {boot} already exists; cannot wrap the root module into it")
        root_rel = c.ws.rel(root.path)
        asis = c.ws.read(root_rel)
        for d in [*self._source_roots(c, root), "lib"]:
            if c.ws.exists(c.p(d)):
                c.move(c.p(d), f"{boot}/{d}")
        c.write(f"{boot}/pom.xml", asis)
        ed = PomEditor(c.ws.abs(f"{boot}/pom.xml"))
        for name in ("modules", "properties", "dependencyManagement", "repositories", "pluginRepositories",
                     "distributionManagement", "build/pluginManagement"):
            ed.remove_element(name)
        ed.set_parent(GAV(group_id=coords.group_id, artifact_id=coords.artifact_id, version=coords.version),
                      posixpath.relpath(c.p("pom.xml"), boot))
        ed.set_coordinate("groupId", coords.group_id)
        ed.set_coordinate("artifactId", coords.artifact_id + L.boot_artifact_suffix)
        ed.set_coordinate("version", coords.version)
        asis_dir = c.base or ""
        self._relocate_module_system_deps(c, ed, asis_dir, boot)
        ed.save()
        if not root.group_id():
            root.set_coordinate("groupId", coords.group_id)
        if not root.version():
            root.set_coordinate("version", coords.version)
        root.remove_all_dependencies()
        root.remove_element("profiles")
        build = root.find("build")
        if build is not None:
            for el in list(root.children(build)):
                if PomEditor.local_name(el) != "pluginManagement":
                    root.remove_node(el)
            root.remove_if_empty(build)
        root.set_packaging("pom")
        root.set_modules([c.boot_rel])
        c.save(root)
        c.note(f"boot_pom: single-module Spring Boot app wrapped into {c.boot_rel} (sources, dependencies, build and "
               "profiles moved; the root pom is the aggregator)")
        c.commit(f"restructure: wrap the Boot app into {c.boot_rel}")

    def _boot_in_place(self, c: _Ctx, root: PomEditor, coords: GAV,
                       boot_dirs: list[str]) -> tuple[list[str], list[str]]:
        """모든 모듈 pom과 루트의 부모, 좌표, 필수 사내 아티팩트, BOM, java 버전을 맞춘다(``_boot_pom`` 참고).
        프로젝트 안 부모 pom을 더 이상 상속하지 않게 되는 모듈에는 그 pom의 의존성, build 플러그인, 관리 항목을 복사한다.
        처리한 (boot 모듈 목록, 나머지 모듈 목록)을 반환한다."""
        A = c.cfg.artifacts
        role = self._role(c)
        root_rel = c.p("pom.xml")
        in_root = self._mandatory_in_root(c)
        boots: list[str] = []
        comps: list[str] = []
        cache: dict[str, PomEditor] = {}

        def load(p: str) -> PomEditor:
            if p not in cache:
                cache[p] = PomEditor(c.ws.abs(p))
            return cache[p]

        for pom in self._project_poms(c):
            if pom == root_rel:
                continue
            d = posixpath.dirname(pom) or "."
            try:
                ed = load(pom)
            except PomEditError as e:
                c.note(f"boot_pom: skipped unparsable pom {pom}: {e}")
                continue
            chain = self._chain(c, pom)
            is_boot = d in boot_dirs
            # 루트가 아닌 프로젝트 안 중간 pom을 상속하는 모듈은 건너뛴다. 그 중간 pom을 처리할 때 부모가 바뀐다
            if len(chain) > 1 and chain[1] != root_rel and not is_boot:
                continue
            if not role:
                if root_rel in chain:
                    (boots if is_boot else comps).append(d)
                    continue                 # 계속 루트를 상속하고 루트가 사내 부모를 받는다
                new, mandatory = A.parent.gav(), True     # 외부 부모나 부모 없는 독립 루트
            else:
                spec = A.boot_parent if is_boot else A.comp_parent
                new, mandatory = spec.gav(), not in_root                               # type: ignore[union-attr]
            old = ed.get_parent()
            if not ed.group_id():
                ed.set_coordinate("groupId", ed.effective_group_id() or coords.group_id)
            if not ed.version():
                ed.set_coordinate("version", ed.effective_version() or coords.version)
            copied: list[str] = []
            for anc in chain[1:]:
                aed = load(anc)
                copied += self._inherit_build(c, ed, aed, boot=is_boot)
                self._inherit_root_content(c, ed, aed, exclude=set())
            if copied:
                c.note(f"{pom}: {len(copied)} dependency / plugin declaration(s) inherited from "
                       f"{', '.join(chain[1:])} copied into the module ({', '.join(copied[:5])}"
                       f"{' …' if len(copied) > 5 else ''})")
            if old is None or old.key != new.key or old.version != new.version or ed.parent_relative_path() != "":
                ed.set_parent(new, None)
            self._record_parent(c, pom, old, new)
            if mandatory:
                self._add_mandatory(c, ed)
            else:
                self._align_mandatory(c, ed)      # 모듈에 남은 필수 아티팩트 선언은 설정 버전으로 맞춘다
            self._remove_unwanted(c, ed)
            self._boot_bom(c, ed)
            self._fix_java(c, ed, top=True)
            c.save(ed)
            (boots if is_boot else comps).append(d)
        # 루트는 사내 부모를 상속하는 aggregator가 된다
        old = root.get_parent()
        if not root.group_id() and root.effective_group_id():
            root.set_coordinate("groupId", root.effective_group_id())
        if not root.version() and root.effective_version():
            root.set_coordinate("version", root.effective_version())
        new = A.parent.gav()
        if old is None or old.key != new.key or old.version != new.version or root.parent_relative_path() != "":
            root.set_parent(new, None)
        self._record_parent(c, root_rel, old, new)
        if root.modules():
            root.set_packaging("pom")
        if role:
            # 역할 부모를 쓰면 루트에는 필수 사내 아티팩트(루트에 두는 설정일 때)만 남긴다. 모듈이 루트를 상속하지 않는다
            keep = {s.key for s in A.mandatory} if in_root else set()
            for el in root.dependency_elements(False):
                if root.gav_of(el).key not in keep:
                    root.remove_node(el)
            root.remove_if_empty(root.find("dependencies"))
            root.remove_element("dependencyManagement")
            root.remove_element("build/pluginManagement")
            root.remove_build_plugins_except([])
            if in_root:
                self._add_mandatory(c, root)
            self._remove_unwanted(c, root)
            self._fix_java(c, root, top=False)
            self._prune_root_properties(root)
        else:
            self._add_mandatory(c, root)
            self._remove_unwanted(c, root)
            self._fix_java(c, root, top=True)
            self._boot_bom(c, root)
        c.save(root)
        if role:
            c.note(f"boot_pom role parents: root {A.parent.key}, boot module(s) {A.boot_parent.key}, other "  # type: ignore[union-attr]
                   f"module(s) {A.comp_parent.key} (mandatory dependencies in "                              # type: ignore[union-attr]
                   f"{'the root pom' if in_root else 'each module pom'})")
        return boots, comps

    # ================================================================== MSA (pom만 수정)
    def _msa(self, c: _Ctx) -> None:
        """``msa_pom`` 모드에서 MSA 프로젝트의 디렉토리는 그대로 두고 서비스 루트마다 pom만 바꾼다.
        - 서비스 루트의 부모는 역할 부모를 쓰면 ``boot_parent``, 아니면 ``artifacts.parent``다
        - 공유 라이브러리 루트(``params['library_roots']``)는 ``comp_parent``를 쓰고 필수 사내 아티팩트를 넣지 않는다
        - 서비스가 프로젝트 안 pom을 상속하면 그 꼭대기 pom의 부모를 바꾼다
        - 역할 부모와 ``per-service-root``면 최상위 aggregator가 ``artifacts.parent``를 받는다.
          그 아래 루트에는 aggregator에서 물려받던 내용을 복사한다
        - 마지막으로 서비스마다 외부 설정 플레이스홀더를 쓴다"""
        L = c.cfg.layout
        A = c.cfg.artifacts
        root_rel = c.profile.root_pom.path if c.profile.root_pom else "pom.xml"
        from sbmig.analyze.classifier import is_library_root

        lib_entries = [s for s in c.profile.services if is_library_root(s, c.profile)]
        svc_entries = [s for s in c.profile.services if s not in lib_entries]
        lib_poms: list[str] = [s.root_pom for s in lib_entries]
        for x in c.params.get("library_roots") or []:
            x = posixpath.normpath(str(x))
            x = x if x.endswith(".xml") else posixpath.join(x, "pom.xml")
            if x not in lib_poms:
                lib_poms.append(x)
        if L.msa_parent_policy == "top-aggregator":
            targets = [root_rel]
            if lib_poms:
                c.note("top-aggregator policy: library roots " + ", ".join(lib_poms) + " only get optional bumps / "
                       "remove_when_present (the parent is set on the top aggregator only)")
            lib_poms = []
        else:
            targets = [s.root_pom for s in svc_entries] or \
                      ([] if lib_poms else [p.path for p in c.profile.poms if p.is_root]) or \
                      ([] if lib_poms else [root_rel])
        role = self._role(c)
        top_agg = L.msa_parent_policy == "top-aggregator"
        # 역할 부모와 per-service-root면 최상위 aggregator가 artifacts.parent를 받는다
        # 그 아래 루트는 자기 역할 부모를 받고, aggregator에서 물려받던 내용을 복사한다
        agg: str | None = None
        if role and not top_agg and c.ws.exists(root_rel) and root_rel not in targets and root_rel not in lib_poms:
            try:
                red = PomEditor(c.ws.abs(root_rel))
                if red.packaging() == "pom" and red.modules():
                    agg = root_rel
            except PomEditError:
                agg = None
        below_agg: set[str] = set()

        # 서비스 pom에서 프로젝트 안 부모를 따라 올라가 부모를 바꿀 pom을 고른다. aggregator 바로 아래에서 멈춘다
        def climb(t: str) -> str:
            chain = self._chain(c, t)
            if agg is not None and agg in chain and chain[0] != agg:
                top_ = chain[chain.index(agg) - 1]
                below_agg.add(top_)
                return top_
            return chain[-1]

        resolved: list[str] = []
        for t in targets:
            if not c.ws.exists(t):
                c.note(f"service pom {t} not found; skipped")
                continue
            top = climb(t)
            if top != t:
                c.note(f"{t} inherits from in-repo {top}; parent set on {top}")
            if top not in resolved:
                resolved.append(top)
        lib_resolved: list[str] = []
        for t in lib_poms:
            if not c.ws.exists(t):
                c.note(f"library root pom {t} not found; skipped")
                continue
            top = climb(t)
            if top != t:
                c.note(f"library {t} inherits from in-repo {top}; parent set on {top}")
            if top not in resolved and top not in lib_resolved:
                lib_resolved.append(top)
        if not resolved and not lib_resolved:
            raise RestructureError("msa_pom: no service poms found")
        # 역할 부모: 서비스는 boot_parent, 공유 라이브러리는 comp_parent, 최상위 aggregator는 artifacts.parent
        agg_ed = PomEditor(c.ws.abs(agg)) if agg is not None and below_agg else None
        svc_parent = A.boot_parent.gav() if role and not top_agg else A.parent.gav()   # type: ignore[union-attr]
        lib_parent = A.comp_parent.gav() if role else A.parent.gav()                    # type: ignore[union-attr]
        for t in lib_resolved:
            ed = PomEditor(c.ws.abs(t))
            old_parent = ed.get_parent()
            if old_parent is not None:
                if not ed.group_id() and old_parent.group_id:
                    ed.set_coordinate("groupId", old_parent.group_id)
                if not ed.version() and old_parent.version:
                    ed.set_coordinate("version", old_parent.version)
            if agg_ed is not None and t in below_agg:
                self._inherit_build(c, ed, agg_ed, boot=False)
                self._inherit_root_content(c, ed, agg_ed, exclude=set())
            ed.set_parent(lib_parent, None)
            self._record_parent(c, t, old_parent, lib_parent)
            self._fix_java(c, ed, top=True)
            self._boot_bom(c, ed)
            c.save(ed)
            c.note(f"msa_pom: patched library root {t} (parent only, no mandatory dependencies)")
        for t in resolved:
            ed = PomEditor(c.ws.abs(t))
            old_parent = ed.get_parent()
            if old_parent is not None:
                if not ed.group_id() and old_parent.group_id:
                    ed.set_coordinate("groupId", old_parent.group_id)
                if not ed.version() and old_parent.version:
                    ed.set_coordinate("version", old_parent.version)
            if agg_ed is not None and t in below_agg:
                self._inherit_build(c, ed, agg_ed, boot=True)
                self._inherit_root_content(c, ed, agg_ed, exclude=set())
            ed.set_parent(svc_parent, None)
            self._record_parent(c, t, old_parent, svc_parent)
            self._add_mandatory(c, ed)
            self._fix_java(c, ed, top=True)
            self._boot_bom(c, ed)
            c.save(ed)
            c.note(f"msa_pom: patched {t}")
        if agg is not None:
            self._msa_aggregator(c, agg)
        self._align_role_parents(c, skip=set(resolved) | set(lib_resolved) | ({agg} if agg else set()))
        if role:
            c.note(f"msa_pom role parents: service roots → {svc_parent.key}, library roots → {lib_parent.key}"
                   + (f", top aggregator → {A.parent.key}" if top_agg or agg is not None else "")
                   + ("; mandatory dependencies in the service roots and the top aggregator"
                      if agg is not None and self._mandatory_in_root(c) else ""))
        self._all_poms_pass(c, java_fix=True, boot_plugin_fix=True)
        self._non_filtered_extensions(c)
        self._pin_asis_versions(c)
        self._drop_managed_versions(c)
        self._processor_path_versions(c)
        self._cloud_trains(c)
        self._drop_bom_property_overrides(c)
        self._drop_orphan_version_properties(c)      # 이름 규칙으로 못 찾은 as-is 버전 속성
        self._wire_bundled_jars(c, layout=False)
        self._msa_placeholders(c, svc_entries)
        c.commit("restructure: msa pom-only parent/mandatory/optional")

    def _msa_aggregator(self, c: _Ctx, agg: str) -> None:
        """역할 부모를 쓸 때 MSA 최상위 aggregator의 부모를 ``artifacts.parent``로 바꾼다.
        좌표를 명시하고 <relativePath/>를 쓴다.
        ``mandatory_target: root``면 필수 사내 아티팩트도 여기에 넣는다."""
        A = c.cfg.artifacts
        ed = PomEditor(c.ws.abs(agg))
        old = ed.get_parent()
        if old is not None:
            if not ed.group_id() and old.group_id:
                ed.set_coordinate("groupId", old.group_id)
            if not ed.version() and old.version:
                ed.set_coordinate("version", old.version)
        new = A.parent.gav()
        if old is None or old.key != new.key or old.version != new.version or ed.parent_relative_path() != "":
            ed.set_parent(new, None)
        self._record_parent(c, agg, old, new)
        if self._mandatory_in_root(c):
            self._add_mandatory(c, ed)
        self._remove_unwanted(c, ed)
        self._fix_java(c, ed, top=False)
        c.save(ed)

    def _msa_placeholders(self, c: _Ctx, svc_entries: list[Any]) -> None:
        """서비스 루트의 src/main/resources에 그 서비스 코드가 읽는 키와 공유 코드만 읽는 키를 플레이스홀더로 넣는다.
        resources나 src/main/java가 있는 서비스만 대상이다.
        서비스별 목록(``PropertyFinding.service``)이 있으면 서비스 이름으로 키를 고른다. 없으면 참조 위치로 고른다."""
        dirs: list[str] = []
        names: dict[str, list[str]] = {}
        for s in svc_entries:
            d = posixpath.dirname(posixpath.normpath(s.root_pom))
            d = "" if d in ("", ".") else d
            if d not in dirs:
                dirs.append(d)
            ids = names.setdefault(d, [])
            for n in (s.name, d, posixpath.basename(d)):
                if n and n not in ids:
                    ids.append(n)
        for d in dirs:
            res = posixpath.join(d, "src/main/resources") if d else "src/main/resources"
            if not c.ws.abs(res).is_dir() and not any(c.ws.abs(x).is_dir() for x in self._java_dirs(c, d)):
                continue
            self._write_placeholders(c, res, under=d, others=tuple(o for o in dirs if o != d),
                                     service=tuple(names.get(d, ())))
        self._placeholder_followup(c)

    def _climb(self, c: _Ctx, pom: str) -> str:
        """프로젝트 안의 <parent> 링크를 따라 올라가 체인의 최상위 pom을 반환한다."""
        return self._chain(c, pom)[-1]

    def _chain(self, c: _Ctx, pom: str) -> list[str]:
        """pom에서 프로젝트 안 부모를 따라 올라간 목록 [pom, 부모, ..., 최상위 조상]을 반환한다.
        빈 <relativePath/>, 대상 pom이 없을 때, 프로젝트 밖일 때, artifactId가 다를 때 멈춘다.
        순환을 막으려고 20단계까지만 본다."""
        return pom_chain(c.ws, pom)
