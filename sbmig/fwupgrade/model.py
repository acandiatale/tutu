"""프레임워크 업그레이드 모듈들이 주고받는 데이터 클래스를 모아 둔 파일.

Contract: docs/FW-UPGRADE.md. This file is the border between the modules of the package; each module's entry
functions are named in the class docstrings below ("made by" / "read by"). Common rules for every module:

- **Bytes in, bytes out.** A file is read as bytes and edited as bytes (the XML files of a project are not always
  UTF-8). A new file is UTF-8.
- **No writes.** Modules return content (``Edit``, ``dict[path, bytes]``); only the caller of the pipeline touches
  the tree.
- **Never raise on bad input.** A file that cannot be parsed is left alone and reported (``ok=False`` /
  item ``UNREADABLE``). XML is parsed without DTD loading, entity resolution or network; a file above
  ``files.max_xml_kb`` is not parsed.
- **Files are read through** ``contextxml.read_xml_bytes`` (regular files only, size cap). The entry functions
  take bytes, so the caller is the one who applies that wall.
- **Paths** are relative to the project root, posix style.
- **An item's ``what`` never holds a line or a value of the project** — only names (bean ids, property names,
  class simple names, file paths) and counts. Its form is ``<reason>``, ``<reason>: <names>`` or just names,
  where ``<reason>`` is a lower-case ASCII code from a tuple the producing module exports (``*_REASONS``). No
  English phrase: the reports turn a code into a sentence. A name taken from a project file is written only when
  it consists of name characters (letters, digits, ``_ . $ / -``) and is short; anything else is left out."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

# 10절의 확인 항목 코드
ITEM_CODES = (
    "XML_BEANS_KEPT", "CORE_BEAN_KEPT", "PLACEHOLDER_KEPT", "DATASOURCE_KEPT", "DATASOURCE_OPTIONS",
    "DISPATCHER_CARRIED", "DISPATCHER_NOT_CARRIED", "WEB_INIT_PARAM", "WEB_FOLLOWUP", "REMOVED_MODULE",
    "RUNTIME_DEPENDENCY", "XMLNS", "CONFIG_PATH", "NOT_WEB", "MONGO_OPTIONAL", "UNREADABLE", "PARENT_KEPT",
    "BOM_PIN_KEPT", "TX_MANAGERS", "CLASSIFIER_REMOVED", "CLASSIFIER_KEPT", "GROUP_CHANGED",
)

# UpgradeResult.counts와 보고서의 개수 표가 쓰는 키
COUNT_KEYS = (
    "poms", "family_versions", "managed_versions", "context_files", "beans_removed", "beans_kept",
    "dispatcher_files", "dispatcher_carried", "registrations", "properties", "xml_fixes", "namespaces",
    "logback_fixes", "files_written", "files_removed", "newer_pins_kept", "mapping_orders",
    "classifiers_removed", "classifiers_kept", "groups_changed",
)

# 콜론이 없는 부분이 이유 코드가 아니라 이름인 항목. 보고서는 이 항목들의 그런 부분을 코드로 읽지 않는다
# (빈 이름이 missing, encoding 같은 낱말이어도 이유로 바뀌지 않게 한다)
ITEM_NAMES_FIRST = (
    "XML_BEANS_KEPT", "DISPATCHER_CARRIED", "CONFIG_PATH", "REMOVED_MODULE", "RUNTIME_DEPENDENCY",
    "MONGO_OPTIONAL", "PARENT_KEPT", "NOT_WEB", "BOM_PIN_KEPT", "CLASSIFIER_REMOVED", "GROUP_CHANGED",
)

EDIT_WRITE = "write"
EDIT_DELETE = "delete"
EDIT_MOVE = "move"


@dataclass
class Item:
    """사람이 확인할 항목 하나. ``code``는 ITEM_CODES 가운데 하나다."""
    code: str
    file: str = ""
    what: str = ""


@dataclass
class Edit:
    """트리에 가할 변경 하나. ``write``는 ``data``로 파일 전체를 쓴다. ``move``는 ``path``를 ``dest``로 옮긴다.

    A ``move`` with non-empty ``data`` writes ``data`` at ``dest`` (the moved file with its edits) and removes
    ``path``. At most one edit per ``path``."""
    kind: str
    path: str
    data: bytes = b""
    dest: str = ""


@dataclass
class Prop:
    """application.properties에 쓸 항목 하나. ``comment``는 그 줄 위에 붙이는 한 줄 설명이다."""
    key: str
    value: str
    comment: str = ""


@dataclass
class SpanEdit:
    """원본 바이트의 ``[start, end)`` 구간을 ``data``로 바꾸는 편집 하나. 구간은 서로 겹치지 않는다."""
    start: int
    end: int
    data: bytes = b""


# ---------------------------------------------------------------------------
# 애플리케이션 컨텍스트 XML (contextxml.py, datasource.py, xmlfix.py, xmlns.py)
# ---------------------------------------------------------------------------
@dataclass
class BeanProp:
    """빈의 ``<property>`` 하나. ``kind``는 value, ref, other(중첩 빈, list, map 등) 가운데 하나다."""
    name: str
    kind: str
    value: str = ""


@dataclass
class Bean:
    """컨텍스트 XML의 최상위 선언 하나. ``<bean>``이거나 네임스페이스 요소(``property-placeholder`` 등)다.

    `start` / `end` are byte offsets of the whole element in the file (start tag to the end of its end tag).
    `cls` is the `class` attribute as written, `simple` its last segment. `element` is the local name
    (`bean`, `property-placeholder`, `jndi-lookup`, `alias`, `import`, …). `nested` = declared inside a nested
    `<beans>` (a profile): such a declaration counts for ids but is never removed. A value that may hold a
    secret is not kept in `props` (kind `other`, empty value)."""
    element: str
    id: str = ""
    names: list[str] = field(default_factory=list)
    cls: str = ""
    simple: str = ""
    start: int = 0
    end: int = 0
    attrs: dict[str, str] = field(default_factory=dict)
    props: list[BeanProp] = field(default_factory=list)
    ctor_args: int = 0
    nested: bool = False


@dataclass
class ContextFile:
    """컨텍스트 XML 파일 하나를 읽은 결과. Made by ``contextxml.read_context(data, path, rules)``.

    `imports` are the `resource` values of `<import>` as written. `ok=False`: `problem` says why in a few words
    and `beans` is empty."""
    path: str
    data: bytes = b""
    beans: list[Bean] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    ok: bool = True
    problem: str = ""


@dataclass
class ContextPlan:
    """루트 컨텍스트 파일들의 편집 계획. Made by ``contextxml.plan_context(files, rules)`` (sections 6 and 7).

    `files` holds the new content of every file that stays (also unchanged ones); `deleted` the files that have
    no declaration left. `datasource` is `moved` | `kept` | `none`. `bean_ids` are the ids and names the kept
    files define (the dispatcher clash check of 5.1 reads them)."""
    files: dict[str, bytes] = field(default_factory=dict)
    deleted: list[str] = field(default_factory=list)
    props: list[Prop] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    datasource: str = "none"
    bean_ids: set[str] = field(default_factory=set)
    counts: dict[str, int] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# web.xml, dispatcher XML, 생성 파일 (dispatcher.py, webplan.py, skeleton.py)
# ---------------------------------------------------------------------------
@dataclass
class DispatcherFile:
    """DispatcherServlet 하나의 컨텍스트 파일을 읽은 결과. Made by
    ``dispatcher.read_dispatcher(data, path, servlet, rules)`` (section 5.1).

    `shape` is `mvc` | `json` | `other` | `missing` (no such file: `data` empty) | `unreadable`. `props` are the
    keys the recognised beans give. `rest` is the file without the recognised beans, already with the fixes of
    section 7, and empty when nothing but the `<beans>` shell is left; `rest_ids` the ids and names it defines.
    `whole` is the complete file with the fixes of section 7 and `whole_ids` every id and name it defines: a
    second dispatcher of a shape already taken is carried as `whole` (5.1). Both are empty for `missing` and
    `unreadable`. `problem` is the near-miss code of a file that almost matched a shape (`DISPATCHER_REASONS`)
    and `problem_ids` the ids of the beans that code is about (empty when no bean can be named)."""
    servlet: str
    path: str
    data: bytes = b""
    shape: str = "other"
    props: list[Prop] = field(default_factory=list)
    restful: bool = False
    rest: bytes = b""
    rest_ids: list[str] = field(default_factory=list)
    whole: bytes = b""
    whole_ids: list[str] = field(default_factory=list)
    problem: str = ""
    problem_ids: list[str] = field(default_factory=list)   # 모양을 알아보지 못하게 한 빈의 id(안전한 이름만)


@dataclass
class MergeFacts:
    """옮기는 dispatcher 파일이 합쳐질 애플리케이션 쪽의 사실. 합치면서 달라질 수 있는 것을 찾는 데 쓴다.

    A carried dispatcher file used to be a context of its own and becomes part of the one application context
    (docs/FW-UPGRADE.md 5.1). `dispatcher.carried_notes(..., merge=)` reads these to name the hazards; `None`
    fields mean "not known", and a hazard that needs an unknown fact is not reported.
    - `root_classes`: full class names of the beans in the kept root context files.
    - `root_proxying`: proxying elements found in kept root context files (safe names, e.g. `aspectj-autoproxy`).
    - `mvc_view`: `(prefix, suffix)` written for the converted mvc shape; None when the shape was not converted.
    - `servlet_config_aware`: class name -> True when the project class implements `ServletConfigAware`."""
    root_classes: frozenset = frozenset()
    root_proxying: tuple = ()
    mvc_view: Optional[tuple] = None
    servlet_config_aware: Optional[Callable[[str], bool]] = None


@dataclass
class WebPlan:
    """웹 모듈 하나의 web.xml 편집 계획. Made by ``webplan.plan_web(...)`` (section 5).

    `registrations` is the `RegistrationPlan` of `sbmig.restructure.webxml_registrations` (None when nothing is
    left to register). `carried` are `(path under the module, content)` of dispatcher files that are imported;
    `context_locations` the entries of `contextConfigLocation` as written; `removed` the files to remove (the
    `web.xml`, every dispatcher file that was read)."""
    props: list[Prop] = field(default_factory=list)
    registrations: Any = None
    carried: list[tuple[str, bytes]] = field(default_factory=list)
    context_locations: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 모듈 찾기와 pom (modules.py, pomplan.py)
# ---------------------------------------------------------------------------
@dataclass
class FamilyDep:
    """pom이 선언한 프레임워크 계열 의존성 하나. ``version``은 쓰인 그대로이고 ``resolved``는 속성을 푼 값이다.

    `managed` = declared under `dependencyManagement`. `prop` = the property name when `version` is `${name}`
    and a pom of the project defines it; `prop_pom` = that pom."""
    group_id: str
    artifact_id: str
    version: str = ""
    resolved: str = ""
    pom: str = ""
    managed: bool = False
    prop: str = ""
    prop_pom: str = ""


@dataclass
class Module:
    """Maven 모듈 하나. Made by ``modules.find_modules(root, rules, core_match)`` (section 3).

    `dir` is `.` for the root. `parent` is the pom of the module's parent **inside the tree** (else empty).
    `webapp` / `web_xml` are empty for a module that is not a web module. `boot_style` = a class annotated
    `@SpringBootApplication` in its main sources. `packages` = the packages of its main Java sources.
    `web_app` = the module's pom chain declares a servlet API, Spring MVC, a Spring Boot web starter or an
    embedded servlet container: a Boot-style module that is a web application gets the shape switch-offs."""
    pom: str
    dir: str = "."
    group_id: str = ""
    artifact_id: str = ""
    packaging: str = "jar"
    parent: str = ""
    has_parent: bool = False
    webapp: str = ""
    web_xml: str = ""
    boot_style: bool = False
    web_app: bool = False
    has_jsp: bool = False
    uses_jstl: bool = False
    family: list[FamilyDep] = field(default_factory=list)
    packages: set[str] = field(default_factory=set)
    # 업그레이드 전 이 모듈 자신의 프레임워크 버전(자기 pom의 계열 의존성 가운데 가장 낮은 것).
    # 모듈이 계열을 직접 선언하지 않으면 빈 문자열, 읽지 못했으면 modules.UNKNOWN_VERSION이다
    family_version: str = ""


@dataclass
class Summary:
    """트리를 건드리기 전에 내는 판정. Made by ``modules.upgradable_summary(root, rules, core_match)``.

    `framework` = some pom declares the core artifact or a family member; `upgradable` = there is something to
    upgrade (section 3). `reason` is one English sentence. `group_id` / `core` are the framework's group id and
    core artifact id as found in the project; `current_version` the LOWEST resolved family version found (the
    version the upgrade raises from: a tree with one module below the target is upgradable)."""
    framework: bool = False
    upgradable: bool = False
    reason: str = ""
    group_id: str = ""
    core: str = ""
    current_version: str = ""
    modules: list[Module] = field(default_factory=list)
    # 설정한 공식 groupId(upgrade.group_id)가 선언된 groupId와 다를 때 그 값. 같거나 설정이 없으면 빈 문자열이다
    official_group_id: str = ""

    def release_group(self) -> str:
        """대상 버전의 릴리스를 찾을 groupId를 반환한다. 공식 groupId가 다르면 그 값이고, 아니면 선언된 groupId다."""
        return self.official_group_id or self.group_id


@dataclass
class PomFacts:
    """pom 규칙이 저장소와 Boot BOM에서 알아야 하는 사실. 파이프라인이 채운다.

    `published(group_id, artifact_id)` says whether the artifact has a release at `target_version`.
    `managed(group_id, artifact_id)` says whether the Boot BOM manages it; `bom_properties` are the BOM's
    version property names. `runtime_versions` maps `g:a` of `boot.runtime_dependencies` to a version, empty
    when none was found. `web_starter` is `(group_id, artifact_id)` of the Spring MVC starter. `datasource_moved`
    holds the `dir` of every web module whose datasource moved to `spring.datasource.*`."""
    target_version: str
    boot_version: str
    java_version: str = "21"
    published: Callable[[str, str], bool] = lambda g, a: True
    managed: Callable[[str, str], bool] = lambda g, a: False
    bom_properties: set[str] = field(default_factory=set)
    runtime_versions: dict[str, str] = field(default_factory=dict)
    web_starter: tuple[str, str] = ("org.springframework.boot", "spring-boot-starter-web")
    datasource_moved: set[str] = field(default_factory=set)
    # datasource가 XML에 남은 웹 모듈의 dir. 그 모듈 pom에 boot.jdbc_library를 넣는다
    datasource_kept: set[str] = field(default_factory=set)
    # Boot BOM이 관리하는 버전(g:a -> 버전). 프로젝트 밖의 부모를 그대로 둘 때 명시 버전을 이 값으로 맞춘다
    # BOM보다 높게 고정한 버전을 알아보는 데에도 쓴다
    managed_versions: dict[str, str] = field(default_factory=dict)
    # Boot BOM의 버전 속성 값(속성 이름 -> 버전). 프로젝트가 더 높게 덮어쓴 속성은 지우지 않는다
    bom_property_values: dict[str, str] = field(default_factory=dict)
    # 업로드한 그대로의 pom(경로 -> 바이트). 업그레이드는 레시피 뒤에 돌므로, BOM보다 높은 버전이
    # 프로젝트가 올린 것인지 이번 실행의 레시피가 쓴 것인지 여기서 가린다. None이면 지금 pom을 올라온 것으로 본다
    asis_poms: Optional[dict[str, bytes]] = None
    # 남는 XML이 쓰는 클래스의 라이브러리(모듈 dir -> g:a 모음, boot.kept_class_libraries).
    # 그 모듈의 pom에 선언돼 있지 않으면 넣는다. BOM이 관리하지 않는 것의 버전은 runtime_versions에 있다
    kept_libraries: dict[str, set[str]] = field(default_factory=dict)
    # Boot BOM이 직접 가져오는 BOM과 그 버전(g:a -> 버전). 프로젝트가 같은 BOM을 따로 가져오면 명시 버전처럼 정리한다
    # None이면 모른다는 뜻이고, 그때는 Boot BOM이 관리하는 그룹으로 추정한다
    bom_imports: Optional[dict[str, str]] = None
    # jar 파일 하나가 있는지 묻는 함수(g, a, 버전, classifier). found, absent, unreadable 가운데 하나를 돌려준다
    # None이면 묻지 않는다. 그때 계열 의존성의 classifier는 그대로 두고 확인 항목으로 알린다
    jar_state: Callable[[str, str, str, str | None], str] | None = None
    # jar 하나의 최상위 클래스 전체 이름을 읽는 함수(g, a, 버전). 읽지 못한 jar는 None을 돌려준다
    # 함수가 없으면 다른 groupId의 옛 빌드를 공식 아티팩트로 바꾸지 않는다
    jar_classes: Optional[Callable[[str, str, str], Optional[frozenset[str]]]] = None
    # 공식 groupId에 대상 버전 jar가 있는 계열 아티팩트 이름. 옛 빌드의 클래스를 이 jar들에서 찾는다
    family_names: tuple[str, ...] = ()


@dataclass
class PomPlan:
    """pom 편집 계획. Made by ``pomplan.plan_poms(root, summary, rules, facts)`` (section 4).
    ``files``는 바뀐 pom만 담는다."""
    files: dict[str, bytes] = field(default_factory=dict)
    items: list[Item] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 파이프라인 (pipeline.py)
# ---------------------------------------------------------------------------
@dataclass
class UpgradeOptions:
    """파이프라인에 넘기는 실행 값. 접수 단계가 설정과 저장소 조회로 채운다.

    `core_match(group_id, artifact_id)` is `framework.artifacts` (`FrameworkConfig.matches_key` on `g:a`).
    `facts` carries the target version and what the repository says (`PomFacts`). `generated_root` is the root
    pom intake generated for a tree without one, when the run will remove it again before anything is delivered
    (docs/INTERFACES.md "v2.1z-co"): the pipeline reads it to find the modules and otherwise leaves it out."""
    framework: str
    core_match: Callable[[str, str], bool]
    facts: Optional[PomFacts] = None
    # 접수가 이번 실행에서 만든 임시 루트 pom의 경로. 없으면 빈 문자열이다. 이 pom은 고치지도 보고하지도 않는다
    generated_root: str = ""


@dataclass
class UpgradeResult:
    """업그레이드 한 번의 결과. Made by ``pipeline.upgrade_project(root, rules, options)``; it writes nothing.

    `upgraded=False`: `edits` is empty and `reason` says why. `kept_xml` are the `classpath:` locations the
    application classes import; `removed` the files the edits remove; `modules` rows are
    `{path, web, packaging}` as in `UpgradeInfo`."""
    upgraded: bool = False
    reason: str = ""
    framework: str = ""
    from_version: str = ""
    to_version: str = ""
    boot_version: str = ""
    edits: list[Edit] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    modules: list[dict[str, str]] = field(default_factory=list)
    kept_xml: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)      # 옮긴 파일의 새 경로. removed에는 넣지 않는다
    # 읽고 남겨 둔 Spring XML 파일의 업그레이드 뒤 경로(모든 모듈, 정렬). 패턴으로 닿은 파일과 옮긴 파일도 넣는다
    xml_files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    # 등록 클래스마다 {file, registrations}와 만든 보완 파일 {kind, path, bean}. 실행 끝에 살아 있는지 비교한다
    web_xml: list[dict[str, Any]] = field(default_factory=list)
    safeguards: list[dict[str, str]] = field(default_factory=list)
    # 만든 애플리케이션 클래스의 경로마다 그 클래스 모듈의 리소스 폴더(프로젝트 기준). check_result가 가져오는 위치를 여기서 찾는다
    app_resource_roots: dict[str, list[str]] = field(default_factory=dict)
