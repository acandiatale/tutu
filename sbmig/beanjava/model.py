"""XML 빈 정의를 Java 설정으로 옮기는 단계의 기록 클래스와 이유 코드를 모은 모듈.
값은 담지 않고 경로, 이름, 바이트 위치만 담는다.

Contract: docs/INTERFACES.md "v2.1z-dv" parts 2, 3, 4, 6 and 9. The step (``sbmig/loop/beanjava_step.py``) reads
only the public fields named in part 9; the fields after them are the package's own working data (original bytes,
spans) that ``plan_edits`` needs to stay pure.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

# 파일을 LLM에 묻지 않은 이유. 앞의 일곱 개는 조사가, 뒤의 것은 단계가 정한다
SURVEY_FILE_REASONS = ("unreadable", "too-large", "over-limit", "shared", "root-defaults", "not-checked-for-secrets",
                       "nothing-offered")
FILE_REASONS = SURVEY_FILE_REASONS + ("no-answer", "llm-error", "answer-rejected", "build-blamed", "rolled-back",
                                      "model-kept")
# 최상위 요소가 규칙으로 XML에 남는 이유. kept-by-run은 앞 단계가 XML에 남겼다고 알린 빈이다
STAY_REASONS = ("kept-by-run", "alias-target-stays", "namespace-element", "no-name", "nested-beans", "parent-child",
                "factory-reference", "namespace-inside", "method-injection", "autowire", "masked-value", "name-defined-twice")
# 모델이 남기겠다고 한 요소의 이유
MODEL_KEPT = "model-kept"
# 답 검사의 결과 코드
FINDING_CODES = ("format", "unknown-keep", "path-taken", "bean-missing", "bean-extra", "class-missing",
                 "placeholder-lost", "attribute-lost", "destroy-lost", "adds-behaviour", "mask-token", "factory-call")
# 답의 상태
ANSWER_STATUSES = ("ok", "invalid", "no-answer", "llm-error", "not-sent")
# 행 목록을 센 값의 키
COUNT_KEYS = ("files", "files_moved", "files_unchanged", "xml_deleted", "xml_reduced", "java_files", "beans_java",
              "beans_xml", "beans_model_kept", "elements_rule")


@dataclass(frozen=True)
class Target:
    """XML 파일 하나를 옮겨 쓸 Java 설정 클래스의 패키지, 이름, 경로를 담는 클래스."""
    package: str = ""
    class_name: str = ""
    java_path: str = ""

    @property
    def folder(self) -> str:
        """클래스 파일이 들어갈 폴더를 반환한다. LLM이 쓴 파일은 모두 이 폴더 안에 있어야 한다.
        경로가 정해지지 않았거나 경로에 폴더가 없으면 빈 문자열이다."""
        return self.java_path.rsplit("/", 1)[0] if "/" in self.java_path else ""


@dataclass(frozen=True)
class TaskForm:
    """``task:scheduled`` 하나가 말하는 작업을 담는 클래스.

    ``kind``: "cron", "fixed-delay" or "fixed-rate". ``ref`` / ``method``: the bean and its method. ``cron``: the
    expression of a cron task. ``interval`` / ``initial``: milliseconds of the two other kinds."""
    kind: str
    ref: str
    method: str
    cron: str = ""
    interval: int = 0
    initial: int = 0


@dataclass(frozen=True)
class RuleForm:
    """LLM 없이 규칙으로 옮기는 XML 요소 하나의 Java 형태를 담는 클래스. 만드는 곳은 ``sbmig/beanjava/elements.py``다.

    ``kind``: the element's local name. ``line``: the annotation line of a component scan. ``pair``: an alias's target
    and alias. ``flags``: the annotation attributes an ``aspectj-autoproxy`` sets to true.
    ``scheduler``: the id of a ``task:scheduler``, or the scheduler a ``task:scheduled-tasks`` names ("" = none).
    ``pool``: the scheduler's pool size (0 = not written). ``tasks``: the jobs in the order of the file."""
    kind: str
    line: str = ""
    pair: tuple[str, str] = ("", "")
    flags: tuple[str, ...] = ()
    scheduler: str = ""
    pool: int = 0
    tasks: tuple[TaskForm, ...] = ()


@dataclass(frozen=True)
class Element:
    """XML 파일의 최상위 요소 하나를 담는 클래스. 모델에 맡기는지와 남는 이유를 함께 둔다.

    ``index`` is the 1-based number shown to the model (``<import>`` and ``<description>`` are never listed).
    ``names``: id and each name of ``name`` for a ``<bean>``, the ``alias`` of an ``<alias>``, the id of a ``util:``
    element. ``start`` / ``end``: byte offsets of the element in the original bytes. ``cls``: the ``class`` attribute
    (decoded) or "". ``placeholders``: every ``${…}`` / ``#{…}`` text inside the element. ``target``: the ``name`` an
    ``<alias>`` points to. ``classes``: every ``class`` attribute inside the element, its own first (inner beans).
    ``factory``: the element's class is known to be a FactoryBean (a Spring class ``org.springframework.…FactoryBean``
    or a project source under the main source folder the module's pom names, ``survey.module_source``, whose
    declaration extends / implements ``FactoryBean``, ``SmartFactoryBean`` or ``AbstractFactoryBean``
    directly).
    ``attrs``: the element's own ``scope``, ``lazy-init``,
    ``primary``, ``depends-on``, ``init-method``, ``destroy-method``, ``factory-method``, ``factory-bean`` (decoded).
    ``closeable``: the class's own source declares it ``implements AutoCloseable`` or ``Closeable`` directly.
    ``factory_methods``: ``(factory-bean, class, factory-method)`` of the element and of every inner bean that names
    a ``factory-method``, for the signatures block. ``rule``: the Java form when the element moves by rule; it stays
    ``offered=False`` with its stay reason, which is what the model is shown."""
    index: int
    tag: str
    names: tuple[str, ...]
    offered: bool
    stay_why: str
    start: int = 0
    end: int = 0
    cls: str = ""
    placeholders: tuple[str, ...] = ()
    target: str = ""
    classes: tuple[str, ...] = ()
    factory: bool = False
    attrs: tuple[tuple[str, str], ...] = ()
    closeable: bool = False
    factory_methods: tuple[tuple[str, str, str], ...] = ()
    rule: RuleForm | None = None

    @property
    def key(self) -> str:
        """``<keep-xml>``와 기록에 쓰는 이름을 반환한다. 이름이 없으면 태그다."""
        return self.names[0] if self.names else self.tag


@dataclass(frozen=True)
class Importer:
    """XML 파일을 가져오는 곳 하나를 담는 클래스. 애플리케이션 클래스이거나 다른 XML 파일의 ``<import>``다.

    ``kind``: "app" or "xml". ``location``: the literal as written. ``editable``: the literal can be removed where it
    is written (the application class has its generated shape; an ``<import>`` element always can). ``start`` /
    ``end``: byte span of the ``<import>`` element in the importing XML file. ``target``: in ``XmlFile.imports``, the
    file the ``<import>`` resolved to ("" = unresolved)."""
    kind: str
    path: str
    location: str
    editable: bool
    start: int = 0
    end: int = 0
    target: str = ""


@dataclass(frozen=True)
class AppClass:
    """이 실행이 만든 애플리케이션 클래스 하나를 담는 클래스. 원래 글과 가져오는 위치를 둔다.

    ``shape``: "convert" (one line, ``sbmig/fwconvert/skeleton.py``), "template" (the upgrade's and the restructure's
    multi-line list) or "" (not a generated shape: nothing is edited). ``locations``: the literals in order.
    ``unresolved``: how many of them (or of the ``<import>`` locations below them) were not resolved.
    ``scan_package`` / ``scan_folder``: the package the class scans and that package's folder under the source root
    the class is in; the new configuration classes go there. ``placed`` false: the folder could not be derived, the
    shape is "" and no file of the class is offered."""
    path: str
    module: str
    package: str
    text: str
    shape: str
    locations: tuple[str, ...] = ()
    unresolved: int = 0
    scan_package: str = ""
    scan_folder: str = ""
    placed: bool = True


@dataclass
class XmlFile:
    """조사한 XML 파일 하나를 담는 클래스. ``why``가 비어 있으면 LLM에 물을 수 있다.
    ``aliases_class``는 규칙으로 옮기는 별칭을 등록할 클래스 이름이다. 그런 별칭이 없으면 비어 있다.
    ``scheduling_class``는 규칙으로 옮기는 스케줄러와 예약 작업을 담을 클래스 이름이다. 옮길 것이 없으면 비어 있다."""
    path: str
    app: str
    module: str
    why: str = ""
    elements: list[Element] = field(default_factory=list)
    target: Target = field(default_factory=Target)
    importers: list[Importer] = field(default_factory=list)
    deletable: bool = False
    data: bytes = b""
    encoding: str = ""
    masked: str = ""
    imports: list[Importer] = field(default_factory=list)
    aliases_class: str = ""
    scheduling_class: str = ""

    @property
    def by_rule(self) -> list[Element]:
        """LLM 없이 규칙으로 옮길 수 있는 요소를 반환한다. 빈 목록이면 그런 요소가 없다."""
        return [e for e in self.elements if e.rule is not None]

    @property
    def aliases_path(self) -> str:
        """별칭을 등록하는 클래스 파일의 경로를 반환한다. 그런 클래스가 없으면 빈 문자열이다."""
        return self._beside(self.aliases_class)

    @property
    def scheduling_path(self) -> str:
        """스케줄러와 예약 작업을 담는 클래스 파일의 경로를 반환한다. 그런 클래스가 없으면 빈 문자열이다."""
        return self._beside(self.scheduling_class)

    def _beside(self, name: str) -> str:
        """설정 클래스와 같은 폴더에 둘 클래스 파일의 경로를 반환한다. 이름이 비어 있으면 빈 문자열이다."""
        folder = self.target.folder
        return f"{folder}/{name}.java" if name and folder else f"{name}.java" if name else ""

    @property
    def offered(self) -> list[Element]:
        """LLM에 옮겨 달라고 맡기는 요소만 골라 반환한다. 나머지는 규칙에 따라 XML에 남는다.
        빈 목록이면 맡길 것이 없으므로 이 파일은 LLM에 보내지 않는다."""
        return [e for e in self.elements if e.offered]


@dataclass
class Survey:
    """조사 결과 전체를 담는 클래스. 파일은 찾은 순서대로 있다.

    ``names``: every bean name and alias the survey saw (for the target class name and for validating names in the
    record). ``taken``: per folder, the lower-case file names that exist there (a target is never written over
    one). ``unresolved_locations``: the locations behind ``unresolved`` as the application class or the
    ``<import>`` wrote them, each once, in the order met, at most 200, in memory only (the step records only
    plain names; a location that is not one literal has no text and is only counted).
    ``unresolved_times``: per kept text, how many failed imports it stands for (one location imported by two
    files is 2)."""
    files: list[XmlFile] = field(default_factory=list)
    unresolved: int = 0
    unresolved_locations: list[str] = field(default_factory=list)
    # 남긴 위치 글자마다 풀지 못한 횟수. 같은 위치를 두 파일이 불러오면 2다
    unresolved_times: dict[str, int] = field(default_factory=dict)
    apps: dict[str, AppClass] = field(default_factory=dict)
    names: frozenset[str] = frozenset()
    taken: dict[str, frozenset[str]] = field(default_factory=dict)

    def file(self, path: str) -> XmlFile | None:
        """경로의 파일을 반환한다. 없으면 None이다."""
        for f in self.files:
            if f.path == path:
                return f
        return None


@dataclass(frozen=True)
class Answer:
    """LLM 답을 읽은 결과를 담는 클래스. ``files``는 경로에서 Java 글로 가고 주 클래스 파일이 맨 앞이다.

    ``kept``: the names of the ``<keep-xml>`` tags in the order written. ``reason``: sbmig's short reason for a status
    other than ``ok`` (for ``invalid`` a sub-code of the ``format`` finding)."""
    status: str
    reason: str = ""
    files: Mapping[str, str] = field(default_factory=dict)
    kept: tuple[str, ...] = ()


@dataclass(frozen=True)
class Finding:
    """답 검사에서 나온 문제 하나. 코드와 이름만 담고 값은 담지 않는다."""
    code: str
    names: tuple[str, ...] = ()
    count: int = 0


@dataclass(frozen=True)
class Edit:
    """트리에 쓸 파일이나 지울 파일 하나를 담는 클래스. ``kind``는 write 또는 delete다."""
    path: str
    kind: str
    data: bytes = b""


@dataclass
class Plan:
    """받아들인 답으로 만든 편집 계획. 쓰고 지울 파일, 파일마다의 기록 행, 만든 Java 파일의 주인 XML을 담는다.

    ``inserted``: per Java file of an answer that got rule-made lines, (lines before them, how many). ``rule_only``: the
    Java files sbmig wrote itself."""
    edits: list[Edit] = field(default_factory=list)
    rows: list[dict] = field(default_factory=list)
    owner: dict[str, str] = field(default_factory=dict)
    inserted: dict[str, tuple[int, int]] = field(default_factory=dict)
    rule_only: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class Blame:
    """빌드 오류를 만든 XML 파일을 가린 결과. 단계가 쓰지 않은 파일을 가리키는 오류가 있으면 ``unclear``다."""
    unclear: bool
    xml: tuple[str, ...] = ()


def kept_elements(f: XmlFile, kept: tuple[str, ...] | list[str]) -> tuple[set[int], set[int]]:
    """``<keep-xml>`` 이름으로 모델이 남긴 요소 번호와, 대상이 남아서 함께 남는 별칭 번호를 반환한다.
    이름은 요소의 어느 이름이든 받는다."""
    by_name = {n: e for e in f.offered for n in e.names}
    model = {by_name[k].index for k in kept if k in by_name}
    stay_names = {n for e in f.offered if e.index in model for n in e.names}
    alias = {e.index for e in f.offered if e.target and e.target in stay_names and e.index not in model}
    return model, alias
