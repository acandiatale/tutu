r"""코드가 읽는 설정 값이 프로젝트 안에 정의돼 있는지 키마다 확인하는 모듈.
외장 Tomcat이 넣어 주던 값은 실행 jar에 없다. 빌드는 통과해도 실행하면 실패하는 경우를 찾는다.

An external-Tomcat app received values from catalina.properties, ``-D``, JNDI ``<Resource>``, web.xml
``<context-param>`` and ``file:`` property files. ``analyze_project`` calls :func:`scan_properties` when
``externalized.enabled``; the result ``profile.properties`` feeds the restructure and the handover report.
:func:`filtered_binary_resources` finds binary files under filtered resources. Regex-based: a broken or
oversized file becomes a note, never an exception.

Classification: `defined` (a packaged resource defines it), `defaulted` (every reference carries a code
default), `external` (nowhere). Container-only keys map to the Boot keys sbmig writes as sentinel placeholders
(the restructure does the writing). Rules (JNDI / context-param / system-property mapping, Boot defaults,
Korean guide lines) live in `knowledge/config/externalized.yml` (invariant 2).

Reference sources (`PropertyRef.source`):
  value-annotation         `${…}` in @Value and any other annotation argument (@Scheduled(cron="${x}"), …)
  configuration-properties @ConfigurationProperties("p") → key `p.*` (a prefix)
  environment              env.getProperty / getRequiredProperty / containsProperty on an Environment-typed receiver
  system-property          System.getProperty("k"[, "d"])                 (rules.system_property.skip skipped)
  system-env               System.getenv("K"), `${env.K}` in XML        (informational: no placeholder)
  xml-placeholder          `${…}` in Spring XML / web.xml / context.xml
  context-param            web.xml <context-param> (default = the as-is value)
  jndi                     java:comp/env/… literals, InitialContext lookups, jee:jndi-lookup, jndiName, context.xml
                           <Resource>/<Environment>, web.xml <resource-ref>/<env-entry> (normalized to java:comp/env/)
  property-source          `${…}` inside a @PropertySource / placeholder-configurer location
  config-placeholder       `${…}` inside the value of a packaged definition file (`spring.datasource.url=${DB_URL}` →
                           DB_URL is read at runtime; `${DB_URL:x}` in a value counts as a default → `defaulted`)
  profiles                 the string "spring.profiles.active" in Java
@ConditionalOnProperty / @ConditionalOnBooleanProperty(prefix=, name=|value=) are `value-annotation` reads of
`prefix.name`; an unset key is a valid state (the condition decides), so they carry a pseudo default (`defaulted`
unless defined), `boot_keys=[]` and a note — a written placeholder would flip the condition.

Per-service inventory (MSA): `scan_properties(..., services=[deployables])`. A service directory is
dirname(`ServiceInfo.root_pom`) ("" for a root service); every ref and definition file belongs to the deepest service
directory that contains it. Refs inside a service are matched against that service's definitions only (main + test as
in the project-wide mode) and get `PropertyFinding.service = <name>`; refs outside every service (shared code) are
matched against every definition in the project (defined when any service defines it) and get `service=None`. A key
read by two services yields one finding per service, so `findings` is unique on (`service`, `key`) and sorted by
(key, service). `PropertyInventory.services` lists the services scanned; `services=None` / `[]` = project-wide
(`service` stays None everywhere).

Notes: `bootstrap*.properties|yml` definitions count as defined, plus an inventory note when the poms lack
spring-cloud-starter-bootstrap. A UTF-8 BOM is stripped before parsing. `src/main/resources/config/*` counts as packaged.
Relaxed binding: lookup compares `norm_key` (my-key == myKey == MY_KEY); each spelling read stays its own finding.

Not detected (by design):
  - `\${x}` (Spring 6.2+ escape) is a literal; `$${x}` is recorded as `x` (Spring resolves the inner placeholder)
  - SpEL `#{systemProperties['x']}` / `#{environment['x']}` (only `${…}` inside SpEL is read)
  - non-literal keys: `System.getProperty(PREFIX + "x")`, `env.getProperty(KEY)` with a constant
  - `@Value` in Kotlin / Groovy / Scala sources (only *.java is scanned; the language edge finding covers them)
  - `@Value("${my.list}")` against a YAML list (only `my.list[0]` … are defined, as in Spring)
  - definitions outside `src/{main,test}/resources` (root, config/, META-INF/ and named classpath: locations)
"""
from __future__ import annotations

import bisect
import fnmatch
import logging
import posixpath
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

import yaml

from sbmig.core.models import PomInfo, PropertyFinding, PropertyInventory, PropertyRef, ServiceInfo
from sbmig.core.workspace import is_build_output_path

from .source_scanner import _COMMENT_RE, ScanResult

log = logging.getLogger("sbmig.analyze")

MAX_FILE_BYTES = 1_000_000
MAX_REFS_PER_KEY = 50            # 항목 하나에 남기는 참조 수. 인수인계에는 cfg.externalized.max_refs_per_key만큼 보인다
SKIP_PARTS = ("node_modules", ".git")   # Maven 빌드 출력은 따로 건너뛴다. `target` 패키지는 소스다
JNDI_PREFIX = "java:comp/env/"
_DEF_EXT = (".properties", ".yml", ".yaml")
_MAVEN_BUILTIN = re.compile(r"^(project|pom|maven|settings|env)\.|^basedir$")
_BUILTIN_SKIP = re.compile(r"^(random\.|project\.|pom\.)|^basedir$")
_KEY_OK = re.compile(r"^[A-Za-z0-9_.\-\[\]]+$")


# ---------------------------------------------------------------------------
# 규칙
# ---------------------------------------------------------------------------
@dataclass
class JndiRule:
    """JNDI 이름 규칙을 담는 클래스. ``match``(fnmatch)에 맞는 이름에 쓸 Boot 키와 안내 문구를 담는다."""
    match: str
    boot_keys: list[str] = field(default_factory=list)
    note: str = ""


@dataclass
class ContextParamRule:
    """web.xml context-param 하나의 규칙을 담는 클래스. 건너뛸지, 어떤 Boot 키로 옮길지, 안내 문구를 담는다."""
    skip: bool = False
    boot_keys: Optional[list[str]] = None
    note: str = ""


@dataclass
class ExternalizedRules:
    """``externalized.yml``에서 읽은 규칙 전체를 담는 클래스. 규칙 파일이 없거나 깨졌으면 메모를 함께 담는다."""
    jndi: list[JndiRule] = field(default_factory=list)
    context_param_default: str = "server.servlet.context-parameters.{name}"
    context_param_known: dict[str, ContextParamRule] = field(default_factory=dict)
    system_property_skip: list[str] = field(default_factory=list)
    boot_defaults: list[str] = field(default_factory=list)
    guide: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)      # 규칙 파일이 없거나 읽지 못했을 때의 메모


def _str_list(v: Any) -> list[str]:
    """속성 규칙 파일(YAML)의 값을 문자열 목록으로 바꾼다. 값 하나만 썼으면 한 개짜리 목록이 된다.
    값이 비어 있으면 빈 목록이다. 빈 목록의 뜻은 규칙마다 다르다."""
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v if x is not None]
    return [str(v)]


def load_rules(path: Path) -> ExternalizedRules:
    """``knowledge/config/externalized.yml``을 읽어 규칙을 반환한다.
    파일이 없거나 깨지면 빈 규칙과 메모를 반환한다. 예외는 던지지 않는다."""
    path = Path(path)
    if not path.is_file():
        return ExternalizedRules(notes=[f"externalized-config rules file not found: {path} (no mapping rules applied)"])
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict):
            raise ValueError("top level is not a mapping")
    except Exception as e:  # noqa: BLE001 - 규칙 파일 때문에 분석이 멈추면 안 된다
        return ExternalizedRules(notes=[f"externalized-config rules file unreadable: {path}: {e}"])
    rules = ExternalizedRules()
    for item in data.get("jndi") or []:
        if isinstance(item, dict) and item.get("match"):
            rules.jndi.append(JndiRule(match=str(item["match"]), boot_keys=_str_list(item.get("boot_keys")),
                                       note=str(item.get("note") or "")))
    cp = data.get("context_param") or {}
    if isinstance(cp, dict):
        if cp.get("default_boot_key"):
            rules.context_param_default = str(cp["default_boot_key"])
        for name, spec in (cp.get("known") or {}).items():
            spec = spec if isinstance(spec, dict) else {}
            rules.context_param_known[str(name)] = ContextParamRule(
                skip=bool(spec.get("skip", False)),
                boot_keys=_str_list(spec["boot_keys"]) if "boot_keys" in spec else None,
                note=str(spec.get("note") or ""))
    sp = data.get("system_property") or {}
    rules.system_property_skip = _str_list(sp.get("skip") if isinstance(sp, dict) else None)
    rules.boot_defaults = _str_list(data.get("boot_defaults"))
    rules.guide = _str_list(data.get("guide"))
    return rules


# ---------------------------------------------------------------------------
# 보조 함수
# ---------------------------------------------------------------------------
def norm_key(key: str) -> str:
    """Spring 완화 바인딩처럼 비교할 수 있게 키를 정규화한다. 소문자로 바꾸고 ``-``, ``_``, ``.``를 없앤다.
    ``db.url``, ``DB_URL``, ``db-url``은 같은 값이 된다."""
    return re.sub(r"[-_.]", "", key.lower())


def _segments(key: str) -> list[str]:
    """키를 점 단위로 나눠 반환한다. ``@ConfigurationProperties`` 접두어와 비교할 때 쓴다."""
    return [re.sub(r"[-_]", "", s.lower()) for s in key.split(".") if s]


def _strip_java_comments(text: str) -> str:
    """Java 주석을 지운다. 줄 번호가 바뀌지 않게 주석 안의 줄바꿈은 남긴다.

    Same regex as source_scanner's `strip_comments`."""
    return _COMMENT_RE.sub(lambda m: m.group(1) or "\n" * m.group(0).count("\n"), text)


_XML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


def _strip_xml_comments(text: str) -> str:
    """XML 주석을 지운다. 줄 번호가 바뀌지 않도록 줄바꿈은 남긴다."""
    return _XML_COMMENT_RE.sub(lambda m: "\n" * m.group(0).count("\n"), text)


class _Lines:
    """텍스트 위치를 1부터 세는 줄 번호로 바꾸는 클래스."""
    def __init__(self, text: str):
        self.starts = [0] + [m.end() for m in re.finditer(r"\n", text)]

    def line(self, offset: int) -> int:
        return bisect.bisect_right(self.starts, offset)


# password, secret 같은 키의 값은 별표로 가린다. 보고서와 KB에 남는 원문에 비밀번호가 보이면 안 된다
_SECRET_RE = re.compile(r"(?i)((?:password|passwd|pwd|secret|credential)\w*\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|\S+)")


def _raw(text: str) -> str:
    """``PropertyRef.raw``에 넣을 원문을 만든다. 공백을 정리하고 비밀 값을 가린 뒤 200자까지만 남긴다."""
    s = re.sub(r"\s+", " ", text).strip()
    s = _SECRET_RE.sub(lambda m: m.group(1) + ('"***"' if m.group(2).startswith(('"', "'")) else "***"), s)
    return s[:200]


def _skipped(rel: str) -> bool:
    """node_modules, .git, 빌드 출력 아래 경로면 True를 반환한다.
    ``target``이라는 자바 패키지는 건너뛰지 않는다."""
    return any(p in SKIP_PARTS for p in rel.replace("\\", "/").split("/")) or is_build_output_path(rel)


def _is_test(rel: str) -> bool:
    """테스트 소스나 테스트 리소스 경로인지 확인한다."""
    return "src/test/" in rel or rel.startswith("test/")


def _unescape_java(s: str) -> str:
    return s.replace('\\"', '"').replace("\\\\", "\\")


def iter_placeholders(s: str, base: int = 0) -> Iterable[tuple[str, Optional[str], int]]:
    """``s`` 안의 ``${key[:default]}``마다 (키, 기본값, 위치)를 반환한다. 기본값 안에 든 것도 반환한다.
    역슬래시로 이스케이프한 ``${x}``는 뺀다. 괄호가 닫히지 않으면 거기서 멈춘다."""
    i = 0
    n = len(s)
    while True:
        i = s.find("${", i)
        if i < 0:
            return
        if i > 0 and s[i - 1] == "\\":            # Spring 6.2부터 `\${x}`는 플레이스홀더가 아니라 문자 그대로다
            i += 2
            continue
        depth, j = 1, i + 2
        while j < n and depth:
            if s.startswith("${", j):
                depth += 1
                j += 2
                continue
            if s[j] == "}":
                depth -= 1
            elif s[j] == "{":
                depth += 1
            j += 1
        if depth:
            return
        body = s[i + 2:j - 1]
        d, colon = 0, -1
        k = 0
        while k < len(body):
            if body.startswith("${", k):
                d += 1
                k += 2
                continue
            if body[k] == "}":
                d -= 1
            elif body[k] == ":" and d == 0:
                colon = k
                break
            k += 1
        key = (body if colon < 0 else body[:colon]).strip()
        default = None if colon < 0 else body[colon + 1:]
        yield key, default, base + i
        if default and "${" in default:
            yield from iter_placeholders(default, base + i + 2 + colon + 1)
        i = j


# ---------------------------------------------------------------------------
# 수집기
# ---------------------------------------------------------------------------
class _Collector:
    """스캔 중에 찾은 참조, 메모, ``file:`` 경로, classpath 위치, 프로필을 모아 두는 클래스."""

    def __init__(self, rules: ExternalizedRules, maven_props: set[str], filtered: list[str]):
        self.rules = rules
        self.maven_props = maven_props
        self.filtered = filtered
        self.refs: list[PropertyRef] = []
        self._seen: set[tuple] = set()
        self.notes: list[str] = list(rules.notes)
        self.file_locations: list[str] = []          # 외부에서 값을 받는 file:, ${…} 속성 파일 위치
        self.classpath_locations: list[str] = []     # @PropertySource나 플레이스홀더가 가리키는 classpath: 파일
        # `/WEB-INF/x.properties` 위치의 WEB-INF/ 뒷부분. 재구성이 이 파일을 boot 모듈로 옮겨서 그 키는 정의로 본다
        self.webinf_locations: list[str] = []
        self.profiles: set[str] = set()
        # 테스트 코드가 @SpringBootTest(properties=…), DynamicPropertyRegistry로 넣은 정의
        self.inline_defs: list[tuple[str, str]] = []
        self.container_props: dict[str, set[str]] = defaultdict(set)
        # `log.dir=${LOG_DIR}` 같은 자기 참조의 (정규화 키, 파일). 완화 바인딩으로 LOG_DIR이 log.dir로
        # 정의된 것처럼 보이지 않게 따로 기록한다
        self.self_defs: set[tuple[str, str]] = set()
        self.sys_skip = set(rules.system_property_skip)

    def in_filtered(self, rel: str) -> bool:
        """Maven 리소스 필터링(``<filtering>true``)이 걸린 폴더 아래 파일이면 True를 반환한다."""
        return any(rel == d or rel.startswith(d.rstrip("/") + "/") for d in self.filtered)

    def add(self, key: str, source: str, file: str, line: Optional[int], raw: str,
            default: Optional[str] = None) -> None:
        """참조 하나를 기록한다. 같은 참조는 한 번만 기록한다.
        키 형식이 맞지 않거나, 건너뛸 시스템 속성이거나, ``project.*`` 같은 내장 키면 버린다."""
        key = key.strip()
        if not key:
            return
        if source not in ("jndi", "context-param") and not _KEY_OK.match(key.rstrip("*")):
            return
        if source in ("xml-placeholder", "property-source", "config-placeholder", "value-annotation", "environment",
                      "system-property"):
            if key in self.sys_skip:
                self.container_props[key].add(file)
                return
            if _BUILTIN_SKIP.match(key):
                return
        sig = (key, source, file, line)
        if sig in self._seen:
            return
        self._seen.add(sig)
        self.refs.append(PropertyRef(key=key, source=source, file=file, line=line, default=default,  # type: ignore[arg-type]
                                     scope="test" if _is_test(file) else "main", raw=_raw(raw)))

    def placeholder(self, key: str, default: Optional[str], source: str, file: str, line: int, raw: str,
                    filtered: bool = False) -> None:
        """``${key}`` 하나를 기록한다. ``env.X``는 환경 변수 X로 기록한다.
        필터링되는 파일에 있는 pom 속성은 빌드 때 Maven이 치환해서 무시한다."""
        if filtered and (key in self.maven_props or _MAVEN_BUILTIN.match(key)):
            return
        if key.startswith("env."):
            self.add(key[4:], "system-env", file, line, raw)
            return
        self.add(key, source, file, line, raw, default)


# ---------------------------------------------------------------------------
# Java
# ---------------------------------------------------------------------------
_JAVA_HINTS = ("${", "getProperty", "containsProperty", "getenv", "java:", "ConfigurationProperties",
               "PropertySource", "lookup", "spring.profiles", "Profile", "getDataSource", "ConditionalOn")
_CONDITIONAL = ("ConditionalOnProperty", "ConditionalOnBooleanProperty")
COND_RAW = "@ConditionalOn"          # @ConditionalOnProperty 참조의 PropertyRef.raw 접두어. _classify가 본다
_STR = r'"((?:\\.|[^"\\\n])*)"'
_STR_RE = re.compile(_STR)
_ANNOT_START_RE = re.compile(r"@([\w.]+)\s*\(")
_CONFPROPS_RE = re.compile(r"@(?:[\w.]+\.)?ConfigurationProperties\s*\(\s*(?:(?:prefix|value)\s*=\s*)?" + _STR)
_ENV_CALL_RE = re.compile(r"(?:\b(\w+)|getEnvironment\s*\(\s*\))\s*\.\s*(getProperty|getRequiredProperty|containsProperty)"
                          r"\s*\(\s*" + _STR + r"\s*((?:,(?:[^()]|\([^()]*\))*)?)\)")
_ENV_DECL_RE = re.compile(r"\b(?:Environment|ConfigurableEnvironment|PropertyResolver|ConfigurablePropertyResolver|"
                          r"StandardEnvironment)\s+(\w+)\s*[;=,)]")
_GETENV_RE = re.compile(r"\bSystem\s*\.\s*getenv\s*\(\s*" + _STR + r"\s*\)")
_JNDI_LIT_RE = re.compile(r'"(java:comp/env/[\w./-]+)"')
_LOOKUP_RE = re.compile(r"\.\s*(?:lookup|getDataSource)\s*\(\s*" + _STR + r"\s*\)")
_PROFILE_ANNOT_RE = re.compile(r"@(?:Profile|ActiveProfiles)\s*\(([^)]*)\)")


def _balanced(src: str, open_idx: int) -> int:
    """``open_idx``의 ``(``와 짝인 ``)`` 바로 뒤 위치를 반환한다.
    문자열 안의 괄호는 무시한다. 짝이 없으면 len(src)를 반환한다."""
    depth, i, n = 0, open_idx, len(src)
    while i < n:
        c = src[i]
        if c == '"':
            m = _STR_RE.match(src, i)
            i = m.end() if m else i + 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _split_args(s: str) -> list[str]:
    """어노테이션이나 메서드 인자 문자열을 최상위 쉼표로 나눈다. 괄호, 중괄호, 문자열 안의 쉼표는 무시한다."""
    out, depth, cur, i = [], 0, "", 0
    while i < len(s):
        c = s[i]
        if c == '"':
            m = _STR_RE.match(s, i)
            if m:
                cur += m.group(0)
                i = m.end()
                continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += c
        i += 1
    if cur.strip():
        out.append(cur.strip())
    return out


def _lit_or_expr(arg: str) -> str:
    """인자가 문자열 리터럴이면 그 값을, 아니면 식을 그대로 반환한다."""
    m = re.fullmatch(_STR, arg.strip())
    return _unescape_java(m.group(1)) if m else arg.strip()


def _location(col: _Collector, loc: str, file: str, line: int, raw: str, source: str) -> None:
    """속성 파일 위치 하나를 기록한다.
    위치 안의 ``${…}``는 참조로 기록한다. ``classpath:``면 정의 파일 후보로, ``file:``이면 외부 경로로 기록한다."""
    loc = loc.strip()
    if not loc:
        return
    for key, default, _ in iter_placeholders(loc):
        col.placeholder(key, default, source, file, line, raw)
    if loc.startswith(("classpath:", "classpath*:")):
        # 프로필이나 환경 이름 자리의 `${…}`를 `*`로 바꿔, 맞는 패키지 파일을 모두 정의로 본다
        col.classpath_locations.append(profile_glob(loc.split(":", 1)[1].lstrip("/")))
    elif _webinf_sub(loc) is not None:
        col.webinf_locations.append(_webinf_sub(loc) or "")
    elif loc.startswith("file:") or "${" in loc:
        col.file_locations.append(f"{file}:{line}: {loc}")


def profile_glob(path: str) -> str:
    """위치 안의 ``${…}``를 ``*``로 바꾼다.
    ``config/${env}/app.properties``는 ``config/*/app.properties``가 된다."""
    return re.sub(r"\$\{[^}]*\}", "*", path)


def _webinf_sub(loc: str) -> Optional[str]:
    """``/WEB-INF/x`` 또는 ``WEB-INF/x`` 위치에서 ``x``를 반환한다. 그런 위치가 아니면 None을 반환한다."""
    m = re.match(r"^/?WEB-INF/(.+)$", loc.strip())
    return profile_glob(m.group(1)) if m else None


def scan_java(col: _Collector, rel: str, text: str) -> None:
    """자바 파일 하나에서 설정을 읽는 곳을 모은다.
    어노테이션 인자의 ``${…}``, @PropertySource, @ConfigurationProperties를 본다.
    Environment.getProperty, System.getProperty / getenv, JNDI 이름, 프로필도 본다.
    테스트 코드가 직접 넣은 속성은 정의로 센다."""
    # 힌트 문자열이 하나도 없는 파일은 정규식 검사를 건너뛴다. 파일이 수천 개인 프로젝트도 빨리 끝난다
    if not any(h in text for h in _JAVA_HINTS):
        return
    src = _strip_java_comments(text)
    lines = _Lines(src)
    # 어노테이션: 인자의 ${…}, @PropertySource 위치, @ConfigurationProperties 접두어
    for m in _ANNOT_START_RE.finditer(src):
        name = m.group(1).rsplit(".", 1)[-1]
        end = _balanced(src, m.end() - 1)
        body = src[m.end():end - 1]
        ln = lines.line(m.start())
        if name in ("SpringBootTest", "TestPropertySource"):
            # 인라인 `properties = {"k=v"}`는 테스트가 읽는 정의다. 위치 인자는 테스트 전용 파일이라 보지 않는다
            for s in _STR_RE.finditer(body):
                lit = _unescape_java(s.group(1))
                km = re.match(r"\s*([\w.\-\[\]]+)\s*[=:]", lit)
                if km and not lit.startswith(("classpath", "file:")):
                    col.inline_defs.append((km.group(1), rel))
            continue
        if name in _CONDITIONAL:
            _conditional(col, rel, ln, body, src[m.start():end])
            continue
        if name in ("PropertySource", "PropertySources"):
            for s in _STR_RE.finditer(body):
                _location(col, _unescape_java(s.group(1)), rel, lines.line(m.end() + s.start()), src[m.start():end],
                          "property-source")
            continue
        if "${" not in body:
            continue
        for s in _STR_RE.finditer(body):
            lit = _unescape_java(s.group(1))
            for key, default, _ in iter_placeholders(lit):
                col.placeholder(key, default, "value-annotation", rel, lines.line(m.end() + s.start()),
                                src[m.start():end])
    for m in _CONFPROPS_RE.finditer(src):
        prefix = _unescape_java(m.group(1)).strip()
        if prefix:
            col.add(prefix + ".*", "configuration-properties", rel, lines.line(m.start()), m.group(0))
    env_vars = set(_ENV_DECL_RE.findall(src))
    for m in _ENV_CALL_RE.finditer(src):
        recv, key, rest = m.group(1), _unescape_java(m.group(3)), m.group(4)
        args = [a for a in _split_args(rest.lstrip(",")) if a]
        args = [a for a in args if not a.endswith(".class")]
        default = _lit_or_expr(args[0]) if args and m.group(2) == "getProperty" else None
        ln = lines.line(m.start())
        if recv == "System":
            col.add(key, "system-property", rel, ln, m.group(0), default)
        # Environment 타입 변수이거나 이름에 env가 들어간 변수의 호출만 센다
        # Properties.getProperty 같은 다른 객체의 호출은 설정 참조가 아니다
        elif recv is None or recv in env_vars or "env" in recv.lower():
            col.add(key, "environment", rel, ln, m.group(0), default)
        if key == "spring.profiles.active":
            col.add(key, "profiles", rel, ln, m.group(0))
    for m in _GETENV_RE.finditer(src):
        col.add(_unescape_java(m.group(1)), "system-env", rel, lines.line(m.start()), m.group(0))
    for m in _JNDI_LIT_RE.finditer(src):
        col.add(m.group(1), "jndi", rel, lines.line(m.start()), _line_text(src, lines, m.start()))
    if "InitialContext" in src or "javax.naming" in src or "JndiDataSourceLookup" in src or "JndiTemplate" in src:
        for m in _LOOKUP_RE.finditer(src):
            name = _unescape_java(m.group(1)).strip()
            if not name or name.rstrip("/") in ("java:comp/env", "java:comp") or "${" in name:
                continue
            col.add(name if name.startswith("java:") else JNDI_PREFIX + name.lstrip("/"), "jndi", rel,
                    lines.line(m.start()), m.group(0))
    for m in re.finditer(r'"spring\.profiles\.active"(?:\s*,\s*' + _STR + ')?', src):
        col.add("spring.profiles.active", "profiles", rel, lines.line(m.start()), _line_text(src, lines, m.start()))
        if m.group(1):
            col.profiles.update(_profile_names(m.group(1)))
    if "DynamicPropertyRegistry" in src:
        for m in re.finditer(r"\.\s*add\s*\(\s*" + _STR, src):
            col.inline_defs.append((_unescape_java(m.group(1)), rel))
    for m in _PROFILE_ANNOT_RE.finditer(src):
        for s in _STR_RE.finditer(m.group(1)):
            for p in re.split(r"[\s,&|()!]+", s.group(1)):
                if p:
                    col.profiles.add(p)


def _strings(arg: str) -> list[str]:
    """인자 안의 모든 자바 문자열 리터럴 값을 반환한다."""
    return [_unescape_java(x.group(1)) for x in _STR_RE.finditer(arg)]


def _conditional(col: _Collector, rel: str, line: int, body: str, raw: str) -> None:
    """@ConditionalOnProperty의 ``prefix.name``마다 참조를 하나씩 기록한다.
    키가 없는 것도 정상 상태라서 기본값이 있는 참조로 기록한다.
    값을 넣으면 조건이 뒤집히므로 플레이스홀더는 만들지 않는다.

    Attributes read: prefix=, name=|value=, matchIfMissing= (only for the pseudo-default text).
    The pseudo default makes the key `defaulted` unless defined."""
    prefix, names, if_missing = "", [], False
    for arg in _split_args(body):
        attr, eq, val = arg.partition("=")
        if eq and re.fullmatch(r"\s*\w+\s*", attr):
            attr = attr.strip()
        else:
            attr, val = "value", arg
        if attr == "prefix":
            prefix = next(iter(_strings(val)), "").strip()
        elif attr in ("name", "value"):
            names += [n.strip() for n in _strings(val) if n.strip()]
        elif attr == "matchIfMissing":
            if_missing = val.strip() == "true"
    default = "(unset: condition matches, matchIfMissing)" if if_missing else "(unset: condition does not match)"
    for n in names:
        key = f"{prefix.rstrip('.')}.{n}" if prefix else n
        col.add(key, "value-annotation", rel, line, raw, default)


def _line_text(src: str, lines: _Lines, off: int) -> str:
    """위치 ``off``가 있는 줄 전체를 반환한다."""
    ln = lines.line(off)
    start = lines.starts[ln - 1]
    end = src.find("\n", start)
    return src[start:end if end >= 0 else len(src)]


# ---------------------------------------------------------------------------
# XML
# ---------------------------------------------------------------------------
_CTX_PARAM_RE = re.compile(r"<context-param\b[^>]*>(.*?)</context-param>", re.S)
_PARAM_NAME_RE = re.compile(r"<param-name>\s*(.*?)\s*</param-name>", re.S)
_PARAM_VALUE_RE = re.compile(r"<param-value>\s*(.*?)\s*</param-value>", re.S)
_JEE_LOOKUP_RE = re.compile(r"<jee:jndi-lookup\b[^>]*?\bjndi-name\s*=\s*\"([^\"]+)\"", re.S)
_JNDI_PROP_RE = re.compile(r"<property\b[^>]*?\bname\s*=\s*\"jndiName\"[^>]*?\bvalue\s*=\s*\"([^\"]+)\"", re.S)
_JNDI_PROP_TEXT_RE = re.compile(r"<property\b[^>]*?\bname\s*=\s*\"jndiName\"[^>]*>\s*<value>\s*([^<]+?)\s*</value>", re.S)
_TC_TAG_RE = re.compile(r"<(Resource|Environment|ResourceLink)\b([^>]*)>", re.S)
_ATTR_RE = re.compile(r"([\w:.-]+)\s*=\s*\"([^\"]*)\"")
_RES_REF_RE = re.compile(r"<(?:resource-ref|resource-env-ref)\b[^>]*>.*?<(?:res-ref-name|resource-env-ref-name)>\s*"
                         r"([^<]+?)\s*</", re.S)
_ENV_ENTRY_RE = re.compile(r"<env-entry\b[^>]*>(.*?)</env-entry>", re.S)
_JNDI_XML_LIT_RE = re.compile(r"(java:comp/env/[\w./-]+)")
_PLACEHOLDER_CFG = ("property-placeholder", "PlaceholderConfigurer", "PropertiesFactoryBean", "util:properties",
                    "property-override")
_LOCATION_RE = re.compile(r"((?:classpath\*?|file):[^\s\"'<>,;]+\.(?:properties|ya?ml))(?![\w.])")
_WEBINF_LOC_RE = re.compile(r"(?<![\w:/.\-])(/?WEB-INF/[^\s\"'<>,;]+\.(?:properties|ya?ml))(?![\w.])")


def _jndi_name(name: str) -> str:
    """JNDI 이름이 ``java:``로 시작하지 않으면 ``java:comp/env/``를 붙여 반환한다."""
    name = name.strip()
    return name if name.startswith("java:") else JNDI_PREFIX + name.lstrip("/")


def scan_xml(col: _Collector, rel: str, text: str, *, web_xml: bool = False, context_xml: bool = False) -> None:
    """XML 파일 하나에서 설정을 읽는 곳을 모은다.
    모든 ``${…}``와 Spring의 JNDI 조회를 본다.
    web.xml이면 context-param, resource-ref, env-entry도 본다.
    context.xml이면 ``<Resource>``, ``<Environment>``도 본다."""
    src = _strip_xml_comments(text)
    lines = _Lines(src)
    filtered = col.in_filtered(rel)
    for key, default, off in iter_placeholders(src):
        col.placeholder(key, default, "xml-placeholder", rel, lines.line(off), _line_text(src, lines, off),
                        filtered=filtered)
    if web_xml:
        for m in _CTX_PARAM_RE.finditer(src):
            nm, vm = _PARAM_NAME_RE.search(m.group(1)), _PARAM_VALUE_RE.search(m.group(1))
            if nm and nm.group(1).strip():
                value = re.sub(r"\s+", " ", vm.group(1)).strip() if vm else None
                col.add(nm.group(1).strip(), "context-param", rel, lines.line(m.start()),
                        f"<context-param> {nm.group(1).strip()}", value)
        for m in _RES_REF_RE.finditer(src):
            col.add(_jndi_name(m.group(1)), "jndi", rel, lines.line(m.start()), m.group(0)[:200])
        for m in _ENV_ENTRY_RE.finditer(src):
            n = re.search(r"<env-entry-name>\s*([^<]+?)\s*</", m.group(1))
            v = re.search(r"<env-entry-value>\s*([^<]*?)\s*</", m.group(1))
            if n:
                col.add(_jndi_name(n.group(1)), "jndi", rel, lines.line(m.start()), m.group(0),
                        v.group(1) if v else None)
    if context_xml:
        for m in _TC_TAG_RE.finditer(src):
            attrs = dict(_ATTR_RE.findall(m.group(2)))
            name = attrs.get("name")
            if not name:
                continue
            default = attrs.get("value") if m.group(1) == "Environment" else attrs.get("url")
            col.add(_jndi_name(name), "jndi", rel, lines.line(m.start()), m.group(0), default)
    for rx in (_JEE_LOOKUP_RE, _JNDI_PROP_RE, _JNDI_PROP_TEXT_RE):
        for m in rx.finditer(src):
            if "${" not in m.group(1):
                col.add(_jndi_name(m.group(1)), "jndi", rel, lines.line(m.start()), m.group(0))
    for m in _JNDI_XML_LIT_RE.finditer(src):
        col.add(m.group(1), "jndi", rel, lines.line(m.start()), _line_text(src, lines, m.start()))
    if any(h in src for h in _PLACEHOLDER_CFG):
        for m in _LOCATION_RE.finditer(src):
            loc = m.group(1)
            ln = lines.line(m.start())
            if loc.startswith("classpath"):
                # `${…}` 자리를 `*`로 바꿔 패키지된 프로필 파일을 모두 정의로 본다
                col.classpath_locations.append(profile_glob(loc.split(":", 1)[1].lstrip("/")))
            else:
                col.file_locations.append(f"{rel}:{ln}: {loc}")
        # `/WEB-INF/config/app.properties` 같은 서블릿 컨텍스트 위치는 웹 앱과 함께 패키지된다
        for m in _WEBINF_LOC_RE.finditer(src):
            sub = _webinf_sub(m.group(1))
            if sub and sub not in col.webinf_locations:
                col.webinf_locations.append(sub)
        # file: 접두어 없이 ${catalina.base}/conf/x.properties처럼 쓴 외부 위치
        for m in re.finditer(r"\"(\$\{[^}]+\}[^\"]*\.(?:properties|ya?ml))\"", src):
            col.file_locations.append(f"{rel}:{lines.line(m.start())}: {m.group(1)}")


# ---------------------------------------------------------------------------
# 정의 파일
# ---------------------------------------------------------------------------
def parse_properties(text: str) -> list[tuple[str, str, int]]:
    """.properties 텍스트를 읽어 (키, 값, 줄 번호) 목록을 반환한다. 역슬래시로 이어 쓴 값은 한 줄로 합치고, 주석 줄은 건너뛴다.

    Separators `=`, `:` or whitespace; `\\` continuations; `#` / `!` comments."""
    out: list[tuple[str, str, int]] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        start = i
        line = lines[i].lstrip()
        i += 1
        if not line or line[0] in "#!":
            continue
        while _odd_backslashes(line) and i < len(lines):
            line = line[:-1] + lines[i].lstrip()
            i += 1
        k, j = [], 0
        while j < len(line):
            c = line[j]
            if c == "\\" and j + 1 < len(line):
                k.append(line[j + 1])
                j += 2
                continue
            if c in "=: \t\f":
                break
            k.append(c)
            j += 1
        rest = line[j:].lstrip(" \t\f")
        if rest[:1] in ("=", ":"):
            rest = rest[1:].lstrip(" \t\f")
        key = "".join(k)
        if key:
            out.append((key, rest, start + 1))
    return out


def _odd_backslashes(s: str) -> bool:
    """줄 끝 역슬래시가 홀수 개면 다음 줄로 이어지는 줄이다. 그때 True를 반환한다."""
    n = len(s) - len(s.rstrip("\\"))
    return n % 2 == 1


def _flatten(obj: Any, prefix: str, out: dict[str, Any]) -> None:
    """YAML 문서를 Spring 방식의 평면 키로 바꾼다. 중첩은 ``a.b``, 목록은 ``a[0]``이 된다.
    빈 딕셔너리와 빈 목록도 키로 남긴다."""
    if isinstance(obj, dict):
        if prefix and not obj:
            out[prefix] = ""
        for k, v in obj.items():
            _flatten(v, f"{prefix}.{k}" if prefix else str(k), out)
    elif isinstance(obj, list):
        if prefix and not obj:
            out[prefix] = ""
        for idx, v in enumerate(obj):
            _flatten(v, f"{prefix}[{idx}]", out)
    elif prefix:
        out[prefix] = obj


def _profile_names(v: Any) -> list[str]:
    """프로필 값(목록, 쉼표 문자열, ``a & !b`` 같은 식)에서 프로필 이름을 꺼낸다."""
    if v is None:
        return []
    items = v if isinstance(v, list) else str(v).split(",")
    out = []
    for it in items:
        for p in re.split(r"[\s,&|()!]+", str(it)):
            if p:
                out.append(p)
    return out


@dataclass
class _Definitions:
    """정의된 키를 main과 test로 나눠 색인하는 클래스."""
    main: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))     # 정규화 키별 파일 목록
    test: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    main_segs: list[tuple[list[str], str]] = field(default_factory=list)
    test_segs: list[tuple[list[str], str]] = field(default_factory=list)
    packaged: list[str] = field(default_factory=list)
    log: list[tuple[str, str, bool]] = field(default_factory=list)    # 추가한 순서대로 (키, 파일, test 리소스인지)

    def add(self, key: str, file: str, test: bool) -> None:
        """정의 하나를 추가한다. MSA 서비스별 색인을 다시 만들 수 있게 ``log``에도 남긴다."""
        self.log.append((key, file, test))
        d, segs = (self.test, self.test_segs) if test else (self.main, self.main_segs)
        files = d[norm_key(key)]
        if file not in files:
            files.append(file)
        segs.append((_segments(key), file))

    def lookup(self, key: str, include_test: bool) -> list[str]:
        """키를 정의한 파일 목록을 반환한다.
        ``p.*`` 접두어는 그 아래 키가 하나라도 있으면 정의된 것으로 본다.
        ``include_test``가 True면 test 리소스도 본다."""
        if key.endswith(".*"):
            want = _segments(key[:-2])
            pools = [self.main_segs] + ([self.test_segs] if include_test else [])
            files: list[str] = []
            for pool in pools:
                for segs, f in pool:
                    if len(segs) > len(want) and [s.split("[")[0] for s in segs[:len(want)]] == want \
                            and f not in files:
                        files.append(f)
            return files
        nk = norm_key(key)
        files = list(self.main.get(nk, []))
        if include_test:
            files += [f for f in self.test.get(nk, []) if f not in files]
        return files


def _definition_files(ws: Any, col: _Collector) -> tuple[list[str], list[str]]:
    """정의 파일을 (main, test)로 나눠 모은다.
    resources 바로 아래와 그 안의 ``config/``, ``META-INF/`` 바로 아래 파일을 본다.
    Java나 XML이 ``classpath:``로 지정한 파일도 본다.
    그렇게 지정된 WEB-INF 속성 파일도 main 정의로 본다.
    지정했는데 패키지에 없는 파일은 메모로 남긴다."""
    main: list[str] = []
    test: list[str] = []
    all_res: list[str] = []
    for ext in ("*.properties", "*.yml", "*.yaml"):
        for rel in ws.glob(ext):
            rel = rel.replace("\\", "/")
            if not _skipped(rel) and ("src/main/resources/" in rel or "src/test/resources/" in rel):
                all_res.append(rel)
    located = set(col.classpath_locations)
    # 위치로 지정된 WEB-INF 속성 파일은 웹 앱과 함께 패키지된다. 그 키는 정의로 보고 `__SET_ME__`로 채우지 않는다
    if col.webinf_locations:
        for ext in ("*.properties", "*.yml", "*.yaml"):
            for rel in ws.glob(ext):
                rel = rel.replace("\\", "/")
                i = ("/" + rel).find("/WEB-INF/")
                if i < 0 or _skipped(rel) or "/src/test/" in "/" + rel:
                    continue
                sub = ("/" + rel)[i + len("/WEB-INF/"):]
                if any(fnmatch.fnmatchcase(sub, w) for w in col.webinf_locations) and rel not in main:
                    main.append(rel)
    for rel in sorted(set(all_res)):
        root = "src/test/resources/" if "src/test/resources/" in rel else "src/main/resources/"
        sub = rel.split(root, 1)[1]
        top = "/" not in sub or sub.startswith(("config/", "META-INF/")) and sub.count("/") == 1
        is_located = sub in located or any(fnmatch.fnmatchcase(sub, loc) for loc in located if "*" in loc)
        if top or is_located:
            (test if root.startswith("src/test") else main).append(rel)
    for loc in sorted(located):
        if not any(r.endswith("resources/" + loc) for r in all_res) and "*" not in loc:
            col.notes.append(f"property file classpath:{loc} is named by the configuration but not packaged "
                             "(it came from the container classpath, e.g. tomcat/lib or shared.loader)")
    return main, test


def _read(ws: Any, rel: str, col: _Collector) -> Optional[str]:
    """파일을 읽어 텍스트를 반환한다. 1 MB를 넘거나 읽지 못하면 메모를 남기고 None을 반환한다."""
    try:
        size = ws.abs(rel).stat().st_size if hasattr(ws, "abs") else 0
        if size > MAX_FILE_BYTES:
            col.notes.append(f"skipped {rel}: larger than 1 MB")
            return None
        text = ws.read(rel)
        return text.removeprefix("\ufeff")      # UTF-8 BOM이 첫 키에 붙지 않게 지운다
    except Exception as e:  # noqa: BLE001
        col.notes.append(f"skipped {rel}: unreadable ({e.__class__.__name__})")
        return None


def _scan_definitions(ws: Any, col: _Collector, files: list[str], test: bool, defs: _Definitions) -> None:
    """정의 파일을 읽어 키를 색인에 넣고 프로필 이름을 모은다.
    값 안의 ``${…}``는 ``config-placeholder`` 참조로 기록한다."""
    for rel in files:
        text = _read(ws, rel, col)
        if text is None:
            continue
        base = posixpath.basename(rel)
        m = re.match(r"(?:application|bootstrap)-([\w.-]+)\.(?:properties|ya?ml)$", base)
        if m and not test:
            col.profiles.add(m.group(1))
        filtered = col.in_filtered(rel)
        entries: list[tuple[str, Any, Optional[int]]] = []
        if rel.endswith(".properties"):
            entries = [(k, v, ln) for k, v, ln in parse_properties(text)]
        else:
            try:
                docs = list(yaml.safe_load_all(text))
            except Exception as e:  # noqa: BLE001
                col.notes.append(f"skipped {rel}: unparsable YAML ({str(e).splitlines()[0][:120]})")
                continue
            for doc in docs:
                if doc is None:
                    continue
                if not isinstance(doc, dict):
                    continue
                flat: dict[str, Any] = {}
                _flatten(doc, "", flat)
                for pk in ("spring.config.activate.on-profile", "spring.profiles"):
                    if pk in flat and not test:
                        col.profiles.update(_profile_names(flat[pk]))
                    for k in [k for k in flat if k.startswith(pk + "[")]:
                        if not test:
                            col.profiles.update(_profile_names(flat[k]))
                entries += [(k, v, None) for k, v in flat.items()]
        if not test:
            defs.packaged.append(rel)
        tlines = None
        for key, value, ln in entries:
            defs.add(key, rel, test)
            if key == "spring.profiles.active" or key.startswith("spring.profiles.active["):
                if not test:
                    col.profiles.update(_profile_names(value))
            if isinstance(value, str) and "${" in value:
                for pk, pd, _ in iter_placeholders(value):
                    if norm_key(pk) == norm_key(key):
                        col.self_defs.add((norm_key(key), rel))
                    if ln is None:
                        tlines = tlines or _Lines(text)
                        idx = text.find("${" + pk)
                        line = tlines.line(idx) if idx >= 0 else None
                    else:
                        line = ln
                    col.placeholder(pk, pd, "config-placeholder", rel, line or 0, f"{key}={value}",
                                    filtered=filtered)


# ---------------------------------------------------------------------------
# Maven 리소스 필터링
# ---------------------------------------------------------------------------
_RESOURCES_RE = re.compile(r"<build\b.*?<resources>(.*?)</resources>", re.S)
_RESOURCE_RE = re.compile(r"<resource>(.*?)</resource>", re.S)


def filtered_resource_dirs(ws: Any, poms: list[PomInfo], col: Optional[_Collector] = None) -> list[str]:
    """``<build><resources>`` 중 ``<filtering>true``인 폴더 목록을 반환한다.
    그 안에 있는 pom 속성은 빌드 때 Maven이 치환한다. 그래서 외부 설정 참조로 보지 않는다."""
    out: list[str] = []
    for p in poms:
        try:
            text = _strip_xml_comments(ws.read(p.path))
        except Exception:  # noqa: BLE001
            continue
        base = posixpath.dirname(p.path.replace("\\", "/"))
        m = _RESOURCES_RE.search(re.sub(r"<pluginManagement>.*?</pluginManagement>|<plugins>.*?</plugins>", "",
                                        text, flags=re.S))
        if not m:
            continue
        for r in _RESOURCE_RE.finditer(m.group(1)):
            if not re.search(r"<filtering>\s*true\s*</filtering>", r.group(1)):
                continue
            d = re.search(r"<directory>\s*([^<]+?)\s*</directory>", r.group(1))
            directory = d.group(1) if d else "src/main/resources"
            directory = re.sub(r"^\$\{(?:project\.)?basedir\}/?", "", directory).strip("/")
            rel = posixpath.normpath(posixpath.join(base, directory)) if base else posixpath.normpath(directory)
            if rel not in out:
                out.append(rel)
    return sorted(out)


# ---------------------------------------------------------------------------
# 필터링되는 리소스 아래의 바이너리 파일
# ---------------------------------------------------------------------------
# 플러그인은 jpg, jpeg, gif, bmp, png만 필터링 없이 복사한다. 나머지 바이너리는 텍스트로 읽혀서 빌드가 깨진다
# maven-resources-plugin >= 3.2 fails the copy with `MalformedInputException: Input length = 1`;
# 2.x silently corrupts the file (broken webfonts). The restructure writes these as
# `<nonFilteredFileExtension>` entries (sbmig/restructure/resources_filtering.py);
# the structure review gets the same list.
BINARY_RESOURCE_EXTENSIONS: tuple[str, ...] = (
    "eot", "ttf", "otf", "woff", "woff2",                                   # 웹폰트
    "ico", "webp", "tif", "tiff", "psd",                                    # 플러그인 기본 목록에 없는 이미지
    "pdf", "hwp", "hwpx", "xls", "xlsx", "doc", "docx", "ppt", "pptx",      # 문서, 보고서 템플릿
    "zip", "jar", "gz", "tgz", "7z", "rar", "tar",                          # 압축 파일
    "jks", "p12", "pfx", "keystore", "cer", "crt", "der",                   # 키스토어, 인증서
    "mp3", "mp4", "wav", "ogg", "swf",                                      # 미디어
    "class", "ser", "dat", "bin", "db", "sqlite", "mdb",                    # 바이너리 데이터
)
MAX_BINARY_RESOURCES = 200
# 내용과 상관없이 텍스트로 보는 확장자. cp949 .properties도 필터링해야 하는 텍스트다
TEXT_RESOURCE_EXTENSIONS = frozenset({
    "properties", "xml", "yml", "yaml", "json", "txt", "text", "html", "htm", "xhtml", "jsp", "jspf", "jspx", "tag",
    "tld", "js", "mjs", "ts", "css", "scss", "sass", "less", "map", "svg", "sql", "ddl", "md", "csv", "tsv", "vm",
    "ftl", "ftlh", "mustache", "hbs", "xsd", "dtd", "wsdl", "xsl", "xslt", "jrxml", "conf", "cfg", "ini", "sh", "bat",
    "cmd", "groovy", "java", "kt", "py", "factories", "imports", "mf", "log", "lst", "tpl", "rtf", "ics", "vcf",
})
SNIFF_BYTES = 8192


def looks_binary(path: Any) -> bool:
    """확장자로 알 수 없는 리소스가 바이너리인지 내용을 보고 정한다.
    앞 8 KB에 NUL 바이트가 있거나, UTF-8로도 cp949로도 읽히지 않으면 바이너리다.
    읽지 못하면 False를 반환한다. 예외는 던지지 않는다.

    Needed for company formats such as `.dmdb` that no extension table lists."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(SNIFF_BYTES)
    except OSError:
        return False
    if b"\x00" in head:
        return True
    for enc in ("utf-8", "cp949"):
        try:
            head.decode(enc)
            return False
        except UnicodeDecodeError as e:
            if e.start >= len(head) - 4:          # 8 KB 경계에서 잘린 멀티바이트 문자
                return False
    return True


PLUGIN_UNFILTERED_DEFAULTS = frozenset({"jpg", "jpeg", "gif", "bmp", "png"})   # 플러그인이 원래 그대로 복사한다


def _binary_by_content(name: str) -> bool:
    """내용을 열어 봐야 하는 파일이면 True를 반환한다.
    텍스트 확장자도 아니고, 플러그인이 원래 그대로 복사하는 이미지도 아닌 파일이다."""
    ext = name.rsplit(".", 1)[1].lower() if "." in name else ""
    return ext not in TEXT_RESOURCE_EXTENSIONS and ext not in PLUGIN_UNFILTERED_DEFAULTS
_RESOURCE_SETS_RE = re.compile(r"<(resources|testResources|webResources)>(.*?)</\1>", re.S)
_ANY_RESOURCE_RE = re.compile(r"<(resource|testResource)>(.*?)</\1>", re.S)
_PATTERN_RE = re.compile(r"<(include|exclude)>\s*([^<]+?)\s*</\1>")


def _ant_re(pattern: str) -> "re.Pattern[str]":
    """Ant 경로 패턴을 리소스 기준 상대 경로용 정규식으로 바꾼다.
    ``*.properties``는 최상위 파일에만 맞는다. ``**/``가 붙으면 모든 깊이에 맞는다.
    ``/``로 끝나는 패턴은 ``/**``로 본다."""
    pat = pattern.strip().replace("\\", "/").lstrip("/")
    if pat.endswith("/"):
        pat += "**"
    out: list[str] = []
    i = 0
    while i < len(pat):
        if pat.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pat.startswith("**", i):
            out.append(".*")
            i += 2
        elif pat[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pat[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def _filtered_resource_specs(ws: Any, poms: list[PomInfo]) -> list[tuple[str, list, list]]:
    """``<filtering>true`` 리소스마다 (폴더, include 정규식, exclude 정규식)을 반환한다.
    war의 webResources, copy-resources 실행, profile 안의 리소스도 넣는다.
    profile이 켜졌을 때 빌드가 깨지는 것보다 확장자가 하나 더 들어가는 편이 낫다.

    Unlike `filtered_resource_dirs`, plugins blocks are NOT skipped here. Dirs are root-relative."""
    specs: list[tuple[str, list, list]] = []
    for p in poms:
        try:
            text = _strip_xml_comments(ws.read(p.path))
        except Exception:  # noqa: BLE001
            continue
        base = posixpath.dirname(p.path.replace("\\", "/"))
        for m in _RESOURCE_SETS_RE.finditer(text):
            kind = m.group(1)
            for r in _ANY_RESOURCE_RE.finditer(m.group(2)):
                body = r.group(2)
                if not re.search(r"<filtering>\s*true\s*</filtering>", body):
                    continue
                d = re.search(r"<directory>\s*([^<]+?)\s*</directory>", body)
                if d:
                    directory = d.group(1)
                elif kind == "webResources":
                    continue
                else:
                    directory = "src/test/resources" if kind == "testResources" else "src/main/resources"
                directory = re.sub(r"^\$\{(?:project\.)?basedir\}/?", "", directory.replace("\\", "/")).strip("/")
                if "${" in directory:
                    continue
                rel = posixpath.normpath(posixpath.join(base, directory)) if base else posixpath.normpath(directory)
                incl = [_ant_re(x) for k, x in _PATTERN_RE.findall(body) if k == "include"]
                excl = [_ant_re(x) for k, x in _PATTERN_RE.findall(body) if k == "exclude"]
                specs.append((rel.strip("/"), incl, excl))
    return specs


def filtered_binary_resources(ws: Any, poms: list[PomInfo],
                              extensions: Iterable[str] = BINARY_RESOURCE_EXTENSIONS, *,
                              limit: int | None = MAX_BINARY_RESOURCES) -> list[str]:
    """필터링되는 리소스 아래의 바이너리 파일을 정렬해서 반환한다. 예외를 던지지 않는다.
    바이너리 확장자이거나 :func:`looks_binary`가 True인 파일이 대상이다.
    ``limit``개까지만 반환한다. ``limit``이 None이면 전부 반환한다.

    includes / excludes of each resource are honoured. The restructure passes `limit=None` because it plans
    the extensions over the whole set; only the list kept for reporting is capped at MAX_BINARY_RESOURCES."""
    try:
        specs = _filtered_resource_specs(ws, poms)
        if not specs:
            return []
        exts = {e.lower().lstrip(".") for e in extensions}
        out: set[str] = set()
        for rel in ws.glob("*"):
            rel = rel.replace("\\", "/")
            name = posixpath.basename(rel)
            if _skipped(rel):
                continue
            known = "." in name and name.rsplit(".", 1)[1].lower() in exts
            if not known and not _binary_by_content(name):
                continue
            for d, incl, excl in specs:
                if d in ("", "."):
                    sub = rel
                elif rel.startswith(d + "/"):
                    sub = rel[len(d) + 1:]
                else:
                    continue
                if incl and not any(x.match(sub) for x in incl):
                    continue
                if any(x.match(sub) for x in excl):
                    continue
                if known or looks_binary(ws.abs(rel)):
                    out.add(rel)
                break
        return sorted(out) if limit is None else sorted(out)[:limit]
    except Exception:  # noqa: BLE001 - 이 검사 때문에 분석이 실패하면 안 된다
        log.exception("filtered binary resource scan failed")
        return []


# ---------------------------------------------------------------------------
# 분류
# ---------------------------------------------------------------------------
def _fmt(tpl: str, name: str, leaf: str) -> str:
    """규칙 문자열의 ``{name}``과 ``{leaf}``를 치환한다."""
    return tpl.replace("{name}", name).replace("{leaf}", leaf)


def _classify(key: str, refs: list[PropertyRef], defs: _Definitions, rules: ExternalizedRules,
              file_routes: bool, self_defs: frozenset[tuple[str, str]] | set[tuple[str, str]] = frozenset()
              ) -> PropertyFinding:
    """키 하나의 상태를 정한다. 값이 어디서 오는지, 재구성이 어떤 Boot 키로 플레이스홀더를 쓸지, 안내 문구도 정한다.
    패키지 안에 정의가 있으면 ``defined``다. 모든 참조에 코드 기본값이 있으면 ``defaulted``, 아니면 ``external``이다."""
    sources = {r.source for r in refs}
    test_only = all(r.scope == "test" for r in refs)
    boot_keys: list[str] = [key]
    supplied_by: Optional[str] = None
    note = ""
    boot_defaults = {norm_key(k) for k in rules.boot_defaults}
    if "jndi" in sources:
        supplied_by = "jndi"
        leaf = key.rstrip("/").rsplit("/", 1)[-1]
        rule = next((r for r in rules.jndi if fnmatch.fnmatchcase(key, r.match)), None)
        if rule:
            boot_keys = [_fmt(t, key, leaf) for t in rule.boot_keys]
            note = _fmt(rule.note, key, leaf)
        else:
            boot_keys = []
            note = f"JNDI {key}: no rule in externalized.yml matches — map it manually"
    elif "context-param" in sources:
        supplied_by = "context-param"
        known = rules.context_param_known.get(key)
        if known and known.skip:
            boot_keys = []
        elif known and known.boot_keys is not None:
            boot_keys = list(known.boot_keys)
        else:
            boot_keys = [_fmt(rules.context_param_default, key, key)] if rules.context_param_default else []
        note = known.note if known else "web.xml context-param (embedded Tomcat does not read web.xml)"
    elif key.endswith(".*"):
        boot_keys = []
        note = f"@ConfigurationProperties prefix {key[:-2]}: set the bound properties {key[:-2]}.<field>"
    elif sources == {"system-env"}:
        boot_keys = []
        note = "environment variable (System.getenv / ${env.*}): set it in the runtime environment"
    elif sources == {"system-property"}:
        supplied_by = "system-property"
        boot_keys = []          # System.getProperty는 application.properties를 읽지 않고 -D만 받는다
        note = "read via System.getProperty: pass -D" + key + "=… on the java command line"
    if norm_key(key) in boot_defaults:
        boot_keys = []
        note = "Boot default" + (f"; {note}" if note else "")
    if supplied_by is None and "xml-placeholder" in sources and any(
            r.file.endswith(("web.xml", "context.xml")) for r in refs if r.source == "xml-placeholder"):
        supplied_by = "system-property"
    if refs and all(r.raw.startswith(COND_RAW) for r in refs):
        boot_keys = []
        note = "read by @ConditionalOnProperty only: unset is a valid state (the condition decides), no placeholder"
    if supplied_by is None and file_routes and sources & {"value-annotation", "environment", "xml-placeholder",
                                                          "property-source", "config-placeholder"}:
        supplied_by = "property-source:file"

    nk = norm_key(key)
    # 자기 참조는 정의로 보지 않는다. 완화 바인딩으로는 ``log.dir=${LOG_DIR}``가 LOG_DIR을 정의한 것처럼 보인다
    defined_in = [f for f in defs.lookup(key, include_test=test_only) if (nk, f) not in self_defs]
    if not defined_in and boot_keys and boot_keys != [key]:
        per = [defs.lookup(b, include_test=test_only) for b in boot_keys]
        if all(per):
            defined_in = sorted({f for fs in per for f in fs})
    if defined_in:
        status = "defined"
    elif refs and all(r.default is not None and r.source not in ("context-param", "jndi") for r in refs):
        status = "defaulted"
    else:
        status = "external"
    return PropertyFinding(key=key, status=status, refs=refs, defined_in=defined_in,  # type: ignore[arg-type]
                           boot_keys=boot_keys, supplied_by=supplied_by, note=note)


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------
def _is_context_xml(rel: str) -> bool:
    """Tomcat의 ``META-INF/context.xml``인지 확인한다."""
    return rel.endswith("META-INF/context.xml")


def scan_properties(ws: Any, poms: list[PomInfo], scan: ScanResult, rules: ExternalizedRules,
                    cfg: Any = None, *, services: Optional[list[ServiceInfo]] = None) -> PropertyInventory:
    """코드가 읽는 설정 키 목록과 각 키의 상태를 만든다.
    ``services``를 주면 MSA 서비스별로 만들고, 없으면 프로젝트 전체로 만든다.
    예외를 던지지 않는다. 실패하면 ``notes``에 이유를 남긴 빈 목록을 반환한다."""
    try:
        return _scan_properties(ws, poms, scan, rules, cfg, services or [])
    except Exception as e:  # noqa: BLE001 - 특이한 프로젝트 때문에 분석이 멈추면 안 된다
        log.exception("externalized-config scan failed")
        return PropertyInventory(notes=list(rules.notes) + [f"externalized-config scan failed: {e!r}"])


def _service_dirs(services: list[ServiceInfo]) -> list[tuple[str, str]]:
    """서비스마다 (디렉토리, 이름)을 깊은 것부터 반환한다. 파일이 어느 서비스의 것인지 찾을 때 이 순서로 비교한다.
    깊은 것부터 봐야 서비스 안에 든 서비스의 파일이 바깥 서비스의 것이 되지 않는다.
    루트 서비스의 디렉토리는 빈 문자열이고 마지막에 온다."""
    out = [(posixpath.dirname(s.root_pom.replace("\\", "/")).strip("/"), s.name) for s in services]
    return sorted(out, key=lambda x: (-len(x[0]), x[0]))


def _owner(rel: str, dirs: list[tuple[str, str]]) -> Optional[str]:
    """``rel``이 속한 서비스를 반환한다. 가장 깊은 서비스가 우선한다.
    어느 서비스에도 속하지 않는 공유 코드면 None을 반환한다."""
    for d, name in dirs:
        if d == "" or rel == d or rel.startswith(d + "/"):
            return name
    return None


def _scan_properties(ws: Any, poms: list[PomInfo], scan: ScanResult, rules: ExternalizedRules,
                     cfg: Any, services: list[ServiceInfo]) -> PropertyInventory:
    """:func:`scan_properties`의 본체. 자바, XML, 정의 파일 순서로 읽고 키마다 상태를 정한다."""
    maven_props: set[str] = set()
    for p in poms:
        maven_props.update(p.properties)
    col = _Collector(rules, maven_props, filtered_resource_dirs(ws, poms))

    for j in scan.files:
        if _skipped(j.path):
            continue
        text = _read(ws, j.path, col)
        if text is not None:
            scan_java(col, j.path, text)

    xml_files: dict[str, tuple[bool, bool]] = {}
    for rel in scan.xml_bean_configs:
        xml_files[rel] = (False, False)
    for rel in scan.web_xml_paths:
        xml_files[rel] = (True, False)
    for rel in ws.glob("context.xml"):
        rel = rel.replace("\\", "/")
        if _is_context_xml(rel) and not _skipped(rel):
            xml_files[rel] = (False, True)
    for rel in ws.glob("*.xml"):
        rel = rel.replace("\\", "/")
        if rel in xml_files or _skipped(rel) or posixpath.basename(rel) == "pom.xml":
            continue
        if "src/main/resources/" in rel or "src/main/webapp/WEB-INF/" in rel:
            text = _read(ws, rel, col)
            # Spring XML만 본다. mybatis 매퍼, logback, ehcache는 ${…}를 자기 방식으로 치환한다
            if text is not None and "springframework.org/schema" in text:
                xml_files[rel] = (False, False)
    for rel in sorted(xml_files):
        if _skipped(rel):
            continue
        text = _read(ws, rel, col)
        if text is not None:
            web, ctx = xml_files[rel]
            scan_xml(col, rel, text, web_xml=web, context_xml=ctx)

    main_files, test_files = _definition_files(ws, col)
    defs = _Definitions()
    _scan_definitions(ws, col, main_files, False, defs)
    _scan_definitions(ws, col, test_files, True, defs)
    for key, rel in col.inline_defs:
        defs.add(key, rel, _is_test(rel))
    _bootstrap_note(col, main_files, poms)

    dirs = _service_dirs(services)
    # 서비스 안의 참조는 그 서비스의 정의로만 판단한다. 다른 서비스의 application.yml은 적용되지 않는다
    svc_defs: dict[Optional[str], _Definitions] = {None: defs}     # 공유 코드는 모든 서비스의 정의로 판단한다
    if dirs:
        for _, name in dirs:
            svc_defs[name] = _Definitions()
        for key, rel, test in defs.log:
            owner = _owner(rel, dirs)
            if owner is not None:
                svc_defs[owner].add(key, rel, test)

    by_key: dict[tuple[Optional[str], str], list[PropertyRef]] = defaultdict(list)
    for r in col.refs:
        by_key[(_owner(r.file, dirs) if dirs else None, r.key)].append(r)
        if r.source == "context-param" and r.key in ("spring.profiles.active", "spring.profiles.default") \
                and r.default:
            col.profiles.update(_profile_names(r.default))
    findings: list[PropertyFinding] = []
    truncated = 0
    for svc, key in sorted(by_key, key=lambda sk: (sk[1], sk[0] or "")):
        refs = sorted(by_key[(svc, key)], key=lambda r: (r.file, r.line or 0, r.source))
        if len(refs) > MAX_REFS_PER_KEY:
            truncated += 1
            refs = refs[:MAX_REFS_PER_KEY]
        f = _classify(key, refs, svc_defs[svc], rules, bool(col.file_locations), col.self_defs)
        f.service = svc
        findings.append(f)
    if truncated:
        col.notes.append(f"{truncated} key(s) had more than {MAX_REFS_PER_KEY} references; the list was truncated")
    if col.file_locations:
        shown = sorted(set(col.file_locations))
        col.notes.append("external property files (supply route property-source:file, not packaged): "
                         + "; ".join(shown[:10]) + (f" (+{len(shown) - 10} more)" if len(shown) > 10 else ""))
    if col.container_props:
        col.notes.append("container system properties referenced (no placeholder; embedded Tomcat does not set "
                         "them): " + ", ".join(f"{k} ({len(v)} file(s))" for k, v in sorted(col.container_props.items())))
    return PropertyInventory(findings=findings, packaged_files=sorted(set(defs.packaged)),
                             profiles=sorted(col.profiles), filtered_resources=col.filtered,
                             filtered_binary_files=filtered_binary_resources(ws, poms),
                             notes=_dedupe(col.notes), services=[s.name for s in services])


def _bootstrap_note(col: _Collector, main_files: list[str], poms: list[PomInfo]) -> None:
    """bootstrap.* 파일이 있는데 spring-cloud-starter-bootstrap 의존성이 없으면 메모를 남긴다.
    Boot 4는 이 의존성 없이는 bootstrap.* 파일을 읽지 않는다."""
    boot = [f for f in main_files if re.match(r"bootstrap(-[\w.-]+)?\.(properties|ya?ml)$", posixpath.basename(f))]
    if boot and not any(d.artifact_id == "spring-cloud-starter-bootstrap" for p in poms for d in p.dependencies):
        col.notes.append("bootstrap.* files define keys (counted as defined: " + ", ".join(boot[:5])
                         + "), but on Boot 4 bootstrap.* is read only by the Spring Cloud bootstrap context "
                         "(spring-cloud-starter-bootstrap, off by default since Spring Cloud 2020.0) — move the keys "
                         "to application.* or use spring.config.import")


def _dedupe(xs: list[str]) -> list[str]:
    """순서를 유지하면서 중복을 제거한다."""
    seen: set[str] = set()
    return [x for x in xs if not (x in seen or seen.add(x))]
