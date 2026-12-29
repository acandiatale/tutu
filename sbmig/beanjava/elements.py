"""정확히 같은 Java 형태가 있는 XML 요소를 가려내고, LLM 없이 그 Java 글을 만드는 모듈.
파일을 읽지 않고 받은 요소와 글만 쓴다.

Contract: docs/INTERFACES.md "v2.1z-fj" and "v2.1z-gc". The set: ``context:annotation-config`` (no Java: the Boot
context has the processors), ``context:component-scan``, ``aop:aspectj-autoproxy``, ``task:scheduler``,
``task:scheduled-tasks`` and an ``<alias>`` whose target no staying element of the same file defines. Anything not
listed (an attribute, a child, a placeholder, a class whose literal may not compile) means "stays in the XML":
``rule_form`` returns None. Facts of Spring behind the forms:
- ``@ComponentScan`` is repeatable, ``@EnableAspectJAutoProxy`` is not: several ``aspectj-autoproxy`` elements of a file
  become one annotation with every flag any of them sets (both forms only ever force a flag to true);
- the XML reader calls ``registerAlias`` with the attribute values untrimmed, so a padded value stays;
- ``SchedulerBeanDefinitionParser`` (spring-context 7.0.8): a ``ThreadPoolTaskScheduler`` named by ``id``, role
  infrastructure, ``poolSize`` only when ``pool-size`` is written; its thread names come from the bean name;
- ``ScheduledTasksBeanDefinitionParser``: one ``ContextLifecycleScheduledTaskRegistrar`` under a generated name, never
  lazy, with ``taskScheduler`` = the bean named by ``scheduler`` and a list per kind. ``cron`` is a ``CronTask``, both
  interval kinds are an ``IntervalTask`` (initial delay 0 when not written), each around a ``ScheduledMethodRunnable``
  of the bean ``ref`` and ``method``. It refuses a missing ``ref`` / ``method``, no kind at all, and ``initial-delay``
  beside ``cron`` or ``trigger``. It registers each runnable and task as an unnamed bean too; the Java form does not.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from typing import Any

from sbmig.beanjava.model import RuleForm, Target, TaskForm
from sbmig.fwconvert import owncarry as oc
from sbmig.fwupgrade import contextxml as cx
from sbmig.restructure.webxml_registrations import java_string

CONTEXT_NS = "http://www.springframework.org/schema/context"
AOP_NS = "http://www.springframework.org/schema/aop"
TASK_NS = "http://www.springframework.org/schema/task"
ANNOTATION_CONFIG = "annotation-config"
COMPONENT_SCAN = "component-scan"
AUTOPROXY = "aspectj-autoproxy"
ALIAS = "alias"
SCHEDULER = "scheduler"
SCHEDULED_TASKS = "scheduled-tasks"
# 따로 만드는 스케줄링 클래스에 들어가는 요소
SCHEDULING = frozenset({SCHEDULER, SCHEDULED_TASKS})
MAX_FILTERS = 200
MAX_TASKS = 200

_PKG = "org.springframework.context.annotation."
# 소스를 보지 않아도 클래스 리터럴이 컴파일되는 Spring 패키지
_SPRING_CLASS = re.compile(r"org\.springframework\.(?:stereotype|web\.bind\.annotation|context\.annotation)\.[A-Z]\w*")
_CLASS = re.compile(r"(?:[A-Za-z_]\w*\.)+[A-Za-z_]\w*(?:\$[A-Za-z_]\w*)*")
_SCAN_ATTRS = frozenset({"base-package", "use-default-filters", "annotation-config", "resource-pattern", "scoped-proxy",
                         "name-generator", "scope-resolver"})
_PROXY_MODES = {"no": "", "interfaces": "INTERFACES", "targetClass": "TARGET_CLASS"}
_CLASS_FILTERS = {"annotation": "ANNOTATION", "assignable": "ASSIGNABLE_TYPE", "custom": "CUSTOM"}
_PATTERN_FILTERS = {"regex": "REGEX", "aspectj": "ASPECTJ"}
_AUTOPROXY_FLAGS = {"proxy-target-class": "proxyTargetClass", "expose-proxy": "exposeProxy"}
_TASK_KINDS = ("cron", "fixed-delay", "fixed-rate")
# Java의 long에 늘 들어가는 자릿수까지만 옮긴다
_MILLIS = re.compile(r"[0-9]{1,18}")
_MAX_INT = 2**31 - 1
_CONFIGURATION_LINE = re.compile(r"^@(?:org\.springframework\.context\.annotation\.)?Configuration\b", re.M)
_FILE_NAME = re.compile(r"[A-Za-z0-9_.\-]{1,120}")


def _attrs(el: Any) -> dict[str, str] | None:
    """요소의 속성을 이름에서 값으로 반환한다. 네임스페이스 선언은 뺀다.
    접두사가 있는 속성, 풀 수 없는 엔티티, 제어 문자, 앞뒤 공백이 있으면 None이다. 그런 요소는 XML에 남긴다."""
    out: dict[str, str] = {}
    for a in el.attrs:
        if a.qname == "xmlns" or a.qname.startswith("xmlns:"):
            continue
        if a.prefix or not a.plain:
            return None
        if a.local != "base-package" and (a.value != a.value.strip() or any(ord(c) < 0x20 for c in a.value)):
            return None
        out[a.local] = a.value
    return out


def _literal(value: str) -> bool:
    """비어 있지 않고 플레이스홀더나 SpEL이 없는 값이면 True를 반환한다."""
    return bool(value) and "${" not in value and "#{" not in value


def _class_literal(name: str, is_class: Callable[[str], bool]) -> str:
    """클래스 이름을 Java 클래스 리터럴로 바꾼다. 컴파일된다고 볼 수 없는 이름이면 빈 문자열이다."""
    if _SPRING_CLASS.fullmatch(name) or (_CLASS.fullmatch(name) and is_class(name)):
        return name.replace("$", ".") + ".class"
    return ""


def _filter(el: Any, is_class: Callable[[str], bool]) -> str:
    """``include-filter``나 ``exclude-filter`` 하나를 ``@ComponentScan.Filter``로 바꾼다. 바꿀 수 없으면 빈 문자열이다."""
    at = _attrs(el)
    if at is None or set(at) != {"type", "expression"} or el.children:
        return ""
    kind, expr = at["type"], at["expression"]
    if kind in _CLASS_FILTERS:
        cls = _class_literal(expr, is_class)
        body = f"type = {_PKG}FilterType.{_CLASS_FILTERS[kind]}, classes = {cls}" if cls else ""
    elif kind in _PATTERN_FILTERS and expr and "${" not in expr:
        body = f"type = {_PKG}FilterType.{_PATTERN_FILTERS[kind]}, pattern = {java_string(expr)}"
    else:
        body = ""
    return f"@{_PKG}ComponentScan.Filter({body})" if body else ""


def _braces(items: Sequence[str]) -> str:
    return items[0] if len(items) == 1 else "{" + ", ".join(items) + "}"


def _component_scan(el: Any, is_class: Callable[[str], bool]) -> RuleForm | None:
    """``context:component-scan``을 같은 뜻의 ``@ComponentScan`` 한 줄로 바꾼다. 하나라도 옮길 수 없으면 None이다."""
    at = _attrs(el)
    if at is None or not set(at) <= _SCAN_ATTRS or len(el.children) > MAX_FILTERS:
        return None
    base = at.get("base-package", "")
    packages = [p for p in re.split(r"[,; \t\r\n]+", base) if p]
    # 패키지가 없는 @ComponentScan은 자기 패키지를 스캔한다. XML과 뜻이 달라 옮기지 않는다
    if not _literal(base) or not packages or any(ord(c) < 0x20 for p in packages for c in p):
        return None
    parts = ["basePackages = " + _braces([java_string(p) for p in packages])]
    defaults = at.get("use-default-filters", "true")
    if defaults not in ("true", "false"):
        return None
    if defaults == "false":
        parts.append("useDefaultFilters = false")
    if "resource-pattern" in at:
        if not _literal(at["resource-pattern"]):
            return None
        parts.append("resourcePattern = " + java_string(at["resource-pattern"]))
    if "scoped-proxy" in at:
        # Spring은 scoped-proxy와 scope-resolver를 함께 쓴 요소를 거절한다
        if at["scoped-proxy"] not in _PROXY_MODES or "scope-resolver" in at:
            return None
        mode = _PROXY_MODES[at["scoped-proxy"]]
        if mode:
            parts.append(f"scopedProxy = {_PKG}ScopedProxyMode.{mode}")
    for attr, name in (("name-generator", "nameGenerator"), ("scope-resolver", "scopeResolver")):
        if attr in at:
            cls = _class_literal(at[attr], is_class)
            if not cls:
                return None
            parts.append(f"{name} = {cls}")
    filters: dict[str, list[str]] = {"include-filter": [], "exclude-filter": []}
    for ch in el.children:
        text = _filter(ch, is_class) if ch.ns == CONTEXT_NS and ch.local in filters else ""
        if not text:
            return None
        filters[ch.local].append(text)
    for local, name in (("include-filter", "includeFilters"), ("exclude-filter", "excludeFilters")):
        if filters[local]:
            parts.append(f"{name} = " + _braces(filters[local]))
    return RuleForm(COMPONENT_SCAN, line=f"@{_PKG}ComponentScan({', '.join(parts)})")


def _scheduler(el: Any, twice: Collection[str]) -> RuleForm | None:
    """``task:scheduler``의 이름과 풀 크기를 읽는다. 같은 이름을 다른 정의에서도 쓰면 None이다.
    XML에 남은 정의가 Java 정의를 덮어쓰므로, 둘 중 하나만 옮기면 쓰이는 스케줄러가 바뀔 수 있다."""
    at = _attrs(el)
    if at is None or el.children or not {"id"} <= set(at) <= {"id", "pool-size"} or not _literal(at["id"]) \
            or at["id"] in twice:
        return None
    pool = 0
    if "pool-size" in at:
        pool = int(at["pool-size"]) if _MILLIS.fullmatch(at["pool-size"]) else 0
        if not 0 < pool <= _MAX_INT:
            return None
    return RuleForm(SCHEDULER, scheduler=at["id"], pool=pool)


def _task(el: Any) -> TaskForm | None:
    """``task:scheduled`` 하나를 읽는다. 시각을 정하는 속성이 하나가 아니거나 옮길 수 없는 값이 있으면 None이다."""
    at = _attrs(el)
    if el.ns != TASK_NS or el.local != "scheduled" or at is None or el.children \
            or not {"ref", "method"} <= set(at) <= {"ref", "method", "initial-delay", *_TASK_KINDS} \
            or not all(_literal(v) for v in at.values()):
        return None
    kinds = [k for k in _TASK_KINDS if k in at]
    if len(kinds) != 1:
        return None
    if kinds[0] == "cron":
        return None if "initial-delay" in at else TaskForm("cron", at["ref"], at["method"], cron=at["cron"])
    interval, initial = at[kinds[0]], at.get("initial-delay", "0")
    if not _MILLIS.fullmatch(interval) or not _MILLIS.fullmatch(initial):
        return None
    return TaskForm(kinds[0], at["ref"], at["method"], interval=int(interval), initial=int(initial))


def _scheduled_tasks(el: Any) -> RuleForm | None:
    """``task:scheduled-tasks``의 작업을 모두 읽는다. 하나라도 옮길 수 없으면 요소 전체가 XML에 남는다."""
    at = _attrs(el)
    if at is None or not set(at) <= {"scheduler"} or not all(_literal(v) for v in at.values()) \
            or not 0 < len(el.children) <= MAX_TASKS:
        return None
    tasks = [_task(ch) for ch in el.children]
    if any(t is None for t in tasks):
        return None
    return RuleForm(SCHEDULED_TASKS, scheduler=at.get("scheduler", ""), tasks=tuple(t for t in tasks if t is not None))


def rule_form(el: Any, *, beans_ns: str, stay_why: str, defined: frozenset[str] | set[str],
              is_class: Callable[[str], bool], twice: Collection[str] = ()) -> RuleForm | None:
    """최상위 요소 하나를 규칙으로 옮길 수 있으면 그 Java 형태를, 아니면 None을 반환한다.

    ``stay_why``: today's stay reason (only ``namespace-element`` and ``alias-target-stays`` can move). ``defined``:
    every name an element of the same file defines and keeps in the XML. ``is_class``: whether a class literal of a
    project class compiles. ``twice``: the names the application's XML files define more than once."""
    if stay_why == "alias-target-stays" and el.ns == beans_ns and el.local == "alias":
        at = _attrs(el)
        if at is None or set(at) != {"name", "alias"} or el.children or not all(_literal(v) for v in at.values()):
            return None
        return None if at["name"] in defined else RuleForm(ALIAS, pair=(at["name"], at["alias"]))
    if stay_why != "namespace-element":
        return None
    if el.ns == CONTEXT_NS and el.local == ANNOTATION_CONFIG:
        return RuleForm(ANNOTATION_CONFIG) if _attrs(el) == {} and not el.children else None
    if el.ns == CONTEXT_NS and el.local == COMPONENT_SCAN:
        return _component_scan(el, is_class)
    if el.ns == AOP_NS and el.local == AUTOPROXY:
        at = _attrs(el)
        if at is None or el.children or not set(at) <= set(_AUTOPROXY_FLAGS) or \
                any(v not in ("true", "false") for v in at.values()):
            return None
        return RuleForm(AUTOPROXY, flags=tuple(_AUTOPROXY_FLAGS[k] for k in _AUTOPROXY_FLAGS if at.get(k) == "true"))
    if el.ns == TASK_NS and el.local == SCHEDULER:
        return _scheduler(el, twice)
    if el.ns == TASK_NS and el.local == SCHEDULED_TASKS:
        return _scheduled_tasks(el)
    return None


def name_counts(doc: Any) -> Counter[str]:
    """XML 파일의 요소가 정의하는 이름마다 정의한 요소 수를 센다. 다른 네임스페이스 요소의 id와 안쪽 요소의 이름도 센다."""
    out: Counter[str] = Counter()
    for el in doc.elements:
        names = {el.get("id").strip()}
        if el.ns == doc.root.ns and el.local == "bean":
            names.update(cx.split_names(el.get("name")))
        elif el.ns == doc.root.ns and el.local == "alias":
            names.add(el.get("alias").strip())
        out.update(names - {""})
    return out


def is_public_class(text: str, name: str) -> bool:
    """Java 소스에 ``name``(``a.B`` 또는 ``a.B$C``) 타입이 public으로 있으면 True를 반환한다.
    안쪽 타입은 바깥 타입까지 모두 public이어야 한다. 아니면 다른 패키지에서 클래스 리터럴로 쓸 수 없다."""
    code = oc.strip_java(text)
    package, _, simple = name.rpartition(".")
    m = re.search(r"\bpackage\s+([\w$.\s]+?)\s*;", code)
    if m is None or re.sub(r"\s+", "", m.group(1)) != package:
        return False
    for part in simple.split("$"):
        d = re.search(r"(?<![\w$.])(?:class|interface|enum|record)\s+" + re.escape(part) + r"(?![\w$])", code)
        if d is None or not re.search(r"\bpublic\b", re.split(r"[;{}]", code[:d.start()])[-1]):
            return False
    return True


# ---- Java 글 만들기 -----------------------------------------------------------------------------------------


def annotation_lines(forms: Sequence[RuleForm], aliases_class: str) -> list[str]:
    """설정 클래스의 ``@Configuration`` 줄 위에 둘 어노테이션 줄을 파일에 쓰인 순서로 반환한다.
    별칭은 등록 클래스를 가져오는 한 줄로, 여러 ``aspectj-autoproxy``는 한 줄로 모은다."""
    out: list[str] = []
    proxies = [f for f in forms if f.kind == AUTOPROXY]
    done: set[str] = set()
    for f in forms:
        if f.kind == COMPONENT_SCAN:
            out.append(f.line)
        elif f.kind in (ALIAS, AUTOPROXY) and f.kind not in done:
            done.add(f.kind)
            if f.kind == ALIAS:
                out.append(f"@{_PKG}Import({aliases_class}.class)")
                continue
            flags = [x for x in _AUTOPROXY_FLAGS.values() if any(x in p.flags for p in proxies)]
            out.append(f"@{_PKG}EnableAspectJAutoProxy" + (f"({', '.join(x + ' = true' for x in flags)})" if flags else ""))
    return out


def insert_lines(text: str, class_name: str, lines: Sequence[str]) -> tuple[str, int] | None:
    """LLM이 쓴 설정 클래스의 ``@Configuration`` 줄 바로 위에 ``lines``를 넣는다. (고친 글, 넣은 줄 앞의 줄 수)를 반환한다.
    클래스 선언 앞에 줄 처음에서 시작하는 ``@Configuration``이 하나만 있지 않으면 None이다.

    Counted twice, in the text as written and with comments and literals removed, so that an annotation inside a
    comment is never taken for the real one."""
    decl = re.compile(r"\bclass\s+" + re.escape(class_name) + r"\b")
    code = oc.strip_java(text)
    end = decl.search(code)
    real = [m for m in _CONFIGURATION_LINE.finditer(code) if end is not None and m.start() < end.start()]
    found = list(_CONFIGURATION_LINE.finditer(text))
    if len(real) != 1 or len(found) != 1:
        return None
    at = found[0].start()
    return text[:at] + "".join(ln + "\n" for ln in lines) + text[at:], text.count("\n", 0, at)


def _file_words(xml_path: str) -> str:
    """Javadoc에 쓸 XML 파일 이름을 반환한다. 이름에 다른 글자가 있으면 이름 없이 쓴다."""
    name = xml_path.rsplit("/", 1)[-1]
    return f"file {{@code {name}}}" if _FILE_NAME.fullmatch(name) else "file"


def config_class(target: Target, xml_path: str, lines: Sequence[str]) -> str:
    """LLM 답이 없는 XML 파일의 설정 클래스 글을 만든다. 본문은 비어 있고 어노테이션만 있다."""
    head = f"package {target.package};\n\n" if target.package else ""
    return (f"{head}import org.springframework.context.annotation.Configuration;\n\n"
            f"/** Holds what the Spring XML {_file_words(xml_path)} declared beside its beans. */\n"
            + "".join(ln + "\n" for ln in lines)
            + f"@Configuration\npublic class {target.class_name} {{\n}}\n")


def aliases_source(package: str, class_name: str, xml_path: str, pairs: Sequence[tuple[str, str]]) -> str:
    """별칭을 등록하는 클래스 글을 만든다. XML을 읽을 때와 같은 호출을 빈 정의를 읽는 동안 한다."""
    head = f"package {package};\n\n" if package else ""
    calls = "".join(f"        registry.registerAlias({java_string(t)}, {java_string(a)});\n" for t, a in pairs)
    return (f"{head}import org.springframework.beans.factory.support.BeanDefinitionRegistry;\n"
            "import org.springframework.context.annotation.ImportBeanDefinitionRegistrar;\n"
            "import org.springframework.core.type.AnnotationMetadata;\n\n"
            f"/** Registers the aliases the Spring XML {_file_words(xml_path)} declared. */\n"
            f"class {class_name} implements ImportBeanDefinitionRegistrar {{\n\n"
            "    @Override\n"
            "    public void registerBeanDefinitions(AnnotationMetadata metadata, BeanDefinitionRegistry registry) {\n"
            f"{calls}    }}\n}}\n")


_SCHEDULING_IMPORTS = (
    ("Duration", "java.time.Duration"), ("List", "java.util.List"),
    ("BeanDefinition", "org.springframework.beans.factory.config.BeanDefinition"),
    ("ConfigurableBeanFactory", "org.springframework.beans.factory.config.ConfigurableBeanFactory"),
    ("Bean", _PKG + "Bean"), ("Configuration", _PKG + "Configuration"), ("Lazy", _PKG + "Lazy"), ("Role", _PKG + "Role"),
    ("TaskScheduler", "org.springframework.scheduling.TaskScheduler"),
    ("ThreadPoolTaskScheduler", "org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler"),
    ("ContextLifecycleScheduledTaskRegistrar",
     "org.springframework.scheduling.config.ContextLifecycleScheduledTaskRegistrar"),
    ("CronTask", "org.springframework.scheduling.config.CronTask"),
    ("IntervalTask", "org.springframework.scheduling.config.IntervalTask"),
    ("ScheduledMethodRunnable", "org.springframework.scheduling.support.ScheduledMethodRunnable"),
)
_TASK_SETTERS = {"cron": "setCronTasksList", "fixed-delay": "setFixedDelayTasksList", "fixed-rate": "setFixedRateTasksList"}
# XML의 참조와 같은 일을 한다. 이름으로 빈을 찾고, 종료할 때 작업을 먼저 멈추도록 의존 관계를 남긴다
_BEAN_METHOD = """
    /** The bean a reference of the XML names; the jobs stop before it is destroyed. */
    private static Object bean(ConfigurableBeanFactory factory, String user, String name) {
        Object bean = factory.getBean(name);
        factory.registerDependentBean(name, user);
        return bean;
    }
"""


def _scheduler_method(n: int, form: RuleForm) -> str:
    """스케줄러 빈을 만드는 ``@Bean`` 메서드 글을 반환한다."""
    size = f"        scheduler.setPoolSize({form.pool});\n" if form.pool else ""
    return (f"\n    @Bean({java_string(form.scheduler)})\n    @Role(BeanDefinition.ROLE_INFRASTRUCTURE)\n"
            f"    public ThreadPoolTaskScheduler scheduler{n}() {{\n"
            "        ThreadPoolTaskScheduler scheduler = new ThreadPoolTaskScheduler();\n"
            f"{size}        return scheduler;\n    }}\n")


def _tasks_method(n: int, form: RuleForm, bean_name: str) -> str:
    """예약 작업을 등록하는 빈의 ``@Bean`` 메서드 글을 반환한다. 작업은 종류마다 XML에 쓰인 순서로 넣는다."""
    const = f"TASKS_{n}"
    body = ""
    if form.scheduler:
        body += f"        registrar.setTaskScheduler((TaskScheduler) bean(factory, {const}, {java_string(form.scheduler)}));\n"
    for kind, setter in _TASK_SETTERS.items():
        items = []
        for t in form.tasks:
            if t.kind != kind:
                continue
            run = f"new ScheduledMethodRunnable(bean(factory, {const}, {java_string(t.ref)}), {java_string(t.method)})"
            items.append(f"                new CronTask({run},\n                        {java_string(t.cron)})"
                         if kind == "cron" else
                         f"                new IntervalTask({run},\n                        "
                         f"Duration.ofMillis({t.interval}L), Duration.ofMillis({t.initial}L))")
        if items:
            body += f"        registrar.{setter}(List.of(\n" + ",\n".join(items) + "));\n"
    return (f"\n    private static final String {const} = {java_string(bean_name)};\n\n"
            f"    @Bean({const})\n    @Lazy(false)\n"
            f"    public ContextLifecycleScheduledTaskRegistrar tasks{n}(ConfigurableBeanFactory factory)\n"
            "            throws NoSuchMethodException {\n"
            "        ContextLifecycleScheduledTaskRegistrar registrar = new ContextLifecycleScheduledTaskRegistrar();\n"
            f"{body}        return registrar;\n    }}\n")


def scheduling_source(package: str, class_name: str, xml_path: str, forms: Sequence[RuleForm]) -> str:
    """스케줄러와 예약 작업을 담는 설정 클래스 글을 만든다. XML을 읽을 때와 같은 객체를 만든다.
    예약 작업을 등록하는 빈의 이름은 이 클래스의 전체 이름으로 시작한다. XML에는 그 빈의 이름이 없다."""
    schedulers = [f for f in forms if f.kind == SCHEDULER]
    jobs = [f for f in forms if f.kind == SCHEDULED_TASKS]
    full = f"{package}.{class_name}" if package else class_name
    body = "".join(_scheduler_method(n, f) for n, f in enumerate(schedulers, 1))
    body += "".join(_tasks_method(n, f, f"{full}#tasks{n}") for n, f in enumerate(jobs, 1))
    body += _BEAN_METHOD if jobs else ""
    used = oc.strip_java("@Configuration\n" + body)
    imports = [fq for name, fq in _SCHEDULING_IMPORTS if re.search(rf"\b{name}\b", used)]
    head = f"package {package};\n\n" if package else ""
    head += "".join(f"import {fq};\n" for fq in imports)
    return (f"{head}\n/** Holds the schedulers and the scheduled jobs the Spring XML {_file_words(xml_path)} declared. */\n"
            f"@Configuration(proxyBeanMethods = false)\npublic class {class_name} {{\n{body}}}\n")
