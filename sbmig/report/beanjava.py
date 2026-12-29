"""XML 빈 정의를 Java 설정 클래스로 옮긴 단계를 두 보고서에 쓰는 모듈.
영어 진단 절, 한국어 안내 절, 확인 항목, 다른 절에 붙이는 문장을 만든다.

Data: `RunReport.bean_java` (`sbmig.core.models.BeanJavaInfo`, docs/INTERFACES.md "v2.1z-dv" parts 6, 7). A
report whose `bean_java` is `None` gets nothing from this module, so the English golden files hold byte for byte.
The record is data from report.json: every name and path goes through `md_span` / `md_cell_span`, a field of the
wrong shape is skipped, a name is printed only when it is an XML name (a class only when it is a Java identifier)
and any other value is counted, never shown. An unknown code gets a neutral sentence. The codes are
`sbmig.beanjava.model` (STAY_REASONS, MODEL_KEPT, FILE_REASONS) and the step's reasons in
`sbmig.loop.beanjava_step`; this module keeps its own sentences keyed by the same strings and imports neither
(`tests/report/test_bean_java_report.py` checks that every code has a sentence). The step's one English hand-over
line (contract 9a) has its Korean pattern in `i18n.py`; the guide's check item is that translation.

What the three flows wrote before the step (the upgrade's `kept_xml` / `xml_files` / `items` and their
`XML_BEANS_KEPT` texts, the conversion's `context_imports`, the restructure's `@ImportResource` hand-over line) is
corrected in the record by the step itself (`Orchestrator._bean_java_flows`); the renderers read those fields as
they are and only add the sentences of this module."""
from __future__ import annotations

import re
from typing import Any, Optional

from .markdown import _count_en, _int, md_cell_span, md_span

TITLE_EN = "Bean definitions as Java configuration"
TITLE_KO = "XML 빈 설정을 Java 설정으로 옮겼습니다"          # 옮긴 실행의 소제목
TITLE_KO_NOT_MOVED = "XML 빈 설정"                         # 옮기지 않은 실행의 소제목
RECORD_FILE = "beanjava/record.json"                     # 실행 폴더 안의 전체 기록
ROWS_MAX = 60                                            # 영어 표에 보여 줄 최대 파일 수
BEANS_MAX = 60                                           # 남은 빈 목록에 보여 줄 최대 수
KO_ROWS_MAX = 30                                         # 한국어 표에 보여 줄 최대 파일 수
NAME_MAX = 200                                           # 이름 하나의 최대 글자 수
UNRESOLVED_SHOWN = 10                                    # 보고서마다 적는 풀지 못한 위치의 최대 수
FLAG_APPLIED = "bean-java-applied"
FLAG_UNCONFIRMED = "bean-java-unconfirmed"
STATUSES = ("applied", "not-applied", "skipped", "unconfirmed")

# 단계의 영어 한 줄(B가 쓴다). 한국어 번역은 i18n.py의 같은 모양 패턴이다
# 되돌리지 못한 실행의 영어 한 줄(B가 맨 앞에 넣는다). 한국어 안내서는 같은 내용을 맨 앞 확인 항목으로 쓴다
UNCONFIRMED_RE = re.compile(r"^bean definitions as Java configuration: the tree could not be put back to commit "
                            r"(?P<sha>[0-9a-f]+|\?) (?:after the step was taken back|when the step tried to take its "
                            r"changes back); no build confirmed the delivered tree: compare it with that commit$")
HANDOVER_RE = re.compile(r"^Spring XML bean definitions were rewritten as Java configuration by the LLM \((?P<n>\d+) "
                         r"definition\(s\) in (?P<m>\d+) class\(es\)\); the build passed and the application was not "
                         r"started: start it and check these classes: (?P<items>.+)$")

# XML에 남은 빈의 이유(계약 2절의 stay reasons와 model-kept). 영어 진단 보고서의 말이다
STAY_WHY_EN = {
    "alias-target-stays": "an alias whose target bean stays in the XML: it stays with that bean",
    "kept-by-run": "an earlier step of this run kept it in the XML and says so in its own section: never offered",
    "namespace-element": "an element of another namespace (context:, tx:, aop:, mvc:, …): never offered",
    "no-name": "a bean without id and name: never offered",
    "nested-beans": "a nested <beans>: never offered",
    "parent-child": "an abstract or parent / child definition: never offered",
    "factory-reference": "it refers to a FactoryBean itself (a reference or value starting with &): never offered, "
                         "the rewrite builds and behaves differently",
    "namespace-inside": "it holds an element or attribute of another namespace: never offered",
    "method-injection": "lookup-method / replaced-method: never offered",
    "autowire": "an autowire mode other than no / default: never offered",
    "masked-value": "it holds a value the prompt mask withholds (a literal secret): never offered",
    "name-defined-twice": "one of its names is defined by another element of the surveyed files: never offered",
    "model-kept": "offered; the LLM kept it in the XML",
    "no-answer": "offered; the LLM gave no usable answer for this file",
    "llm-error": "offered; the LLM call for this file failed",
    "answer-rejected": "offered; the LLM's answer for this file did not pass the checks",
}
# 같은 이유의 한국어 문장. 요청 담당자가 읽는다
STAY_WHY_KO = {
    "alias-target-stays": "가리키는 빈이 XML에 남아 있어서 이 별칭(alias)도 함께 XML에 둡니다.",
    "kept-by-run": "앞 단계에서 일부러 XML에 남긴 빈이라 옮기지 않았습니다. 까닭은 그 단계의 안내에 있습니다.",
    "namespace-element": "네임스페이스 요소는 옮기지 않고 XML에 둡니다.",
    "no-name": "이름이 없는 빈은 옮기지 않고 XML에 둡니다.",
    "nested-beans": "안쪽에 다시 묶인 빈 묶음은 옮기지 않고 XML에 둡니다.",
    "parent-child": "부모 정의와 자식 정의는 옮기지 않고 XML에 둡니다.",
    "factory-reference": ("FactoryBean 자체를 가리키는 참조가 있는 빈은 옮기지 않고 XML에 둡니다. Java로 옮기면 빌드는 "
                          "통과해도 동작이 달라질 수 있기 때문입니다."),
    "namespace-inside": "안에 다른 네임스페이스의 설정이 들어 있는 빈은 옮기지 않고 XML에 둡니다.",
    "method-injection": "메서드 주입 설정(lookup-method, replaced-method)이 있는 빈은 옮기지 않고 XML에 둡니다.",
    "autowire": "자동 연결(autowire) 설정이 있는 빈은 옮기지 않고 XML에 둡니다.",
    "masked-value": "비밀번호처럼 LLM에 보내지 않는 값이 들어 있는 빈은 옮기지 않고 XML에 둡니다.",
    "name-defined-twice": "같은 이름을 다른 정의에서도 쓰고 있어 옮기지 않고 XML에 둡니다.",
    "model-kept": "LLM이 Java로 옮기지 않는 편이 낫다고 판단해 XML에 남겼습니다.",
    "no-answer": "LLM에서 쓸 수 있는 답을 받지 못해 XML에 남겼습니다.",
    "llm-error": "LLM을 부르는 중에 오류가 나서 XML에 남겼습니다.",
    "answer-rejected": "LLM의 답이 확인 기준에 맞지 않아 XML에 남겼습니다.",
}
# 규칙으로 옮긴 XML 요소의 이름마다 Java 형태와 기동할 때 확인할 것. 이름은 접두사를 뺀 것이다
RULE_FORM_EN = {
    "component-scan": "as `@ComponentScan`",
    "aspectj-autoproxy": "as `@EnableAspectJAutoProxy`",
    "alias": "as a small class that registers the alias",
    "annotation-config": "not needed in Java, Spring Boot already does what it switched on",
    "scheduled-tasks": "as a `@Bean` that registers the same jobs at the same times",
    "scheduler": "as a `ThreadPoolTaskScheduler` bean with the same name and pool size",
}
RULE_FORM_KO = {
    "component-scan": "`@ComponentScan`으로 옮겼습니다.",
    "aspectj-autoproxy": "`@EnableAspectJAutoProxy`로 옮겼습니다.",
    "alias": "별칭을 등록하는 작은 클래스로 옮겼습니다.",
    "annotation-config": "Spring Boot가 이미 하는 일이라 지웠습니다.",
    "scheduled-tasks": "같은 작업을 같은 시각에 실행하도록 등록하는 `@Bean`으로 옮겼습니다.",
    "scheduler": "이름과 풀 크기가 같은 `ThreadPoolTaskScheduler` 빈으로 옮겼습니다.",
}
RULE_CHECK_EN = {
    "component-scan": "that the classes the component scan finds are there", "aspectj-autoproxy": "that the aspects run",
    "alias": "that the beans used by an alias are found",
    "annotation-config": "that the beans wired by annotations are complete",
    "scheduled-tasks": "that the scheduled jobs run at their times", "scheduler": "that the scheduler's pool is as before",
}
RULE_CHECK_KO = {
    "component-scan": "컴포넌트 스캔으로 찾는 클래스가 모두 등록되는지", "aspectj-autoproxy": "애스펙트(aspect)가 전처럼 동작하는지",
    "alias": "별칭으로 쓰는 빈을 찾는지", "annotation-config": "어노테이션으로 주입하는 빈이 연결되는지",
    "scheduled-tasks": "예약 작업이 정해진 시각에 실행되는지", "scheduler": "스케줄러의 풀 크기가 전과 같은지",
}
STAY_WHY_EN_UNKNOWN = "kept in the XML"
STAY_WHY_KO_UNKNOWN = "이 빈은 XML에 그대로 둡니다."

# 파일을 그대로 둔 이유(계약 2절의 not-asked 이유와 6절의 이유)
FILE_WHY_EN = {
    "unreadable": "not well-formed, not a beans root, or not decodable",
    "too-large": "larger than the size limit",
    "over-limit": "over the number of files asked per run",
    "shared": "imported by more than one application class",
    "root-defaults": "the root element sets file-wide defaults or a profile",
    "not-checked-for-secrets": "the prompt mask could not check it",
    "nothing-offered": "no element could be offered",
    "no-answer": "the LLM gave no usable answer",
    "llm-error": "the LLM call failed",
    "answer-rejected": "the LLM's answer for this file did not pass the checks, so the file was left as it was",
    "build-blamed": "the build failed on its generated class, so the file was taken back",
    "rolled-back": "the whole step was taken back",
    "rollback-failed": "the step could not take its changes back: the state of this file is not known",
    "model-kept": "the LLM kept every offered element in the XML",
    "stopped": "a stop request came before anything of this file was applied",
    "time-budget": "the run's time budget ran out before anything of this file was applied",
    "llm-budget": "the run's LLM budget was used up before it was asked",
}
FILE_WHY_KO = {
    "unreadable": "XML 형식이 올바르지 않거나 글자를 읽을 수 없어 그대로 두었습니다.",
    "too-large": "파일이 커서 LLM에 맡기지 않고 그대로 두었습니다.",
    "over-limit": "한 번 실행에 맡기는 파일 수를 넘어서 그대로 두었습니다.",
    "shared": "애플리케이션 클래스 여러 개가 함께 불러오는 파일이라 그대로 두었습니다.",
    "root-defaults": "파일 전체에 적용되는 기본 설정이나 프로파일이 있어 그대로 두었습니다.",
    "not-checked-for-secrets": "LLM에 보내도 되는 내용인지 확인하지 못해 그대로 두었습니다.",
    "nothing-offered": "Java로 옮길 수 있는 빈 정의가 없어 그대로 두었습니다.",
    "no-answer": "LLM에서 쓸 수 있는 답을 받지 못해 그대로 두었습니다.",
    "llm-error": "LLM을 부르는 중에 오류가 나서 그대로 두었습니다.",
    "answer-rejected": "이 파일에 대한 LLM의 답이 확인 기준에 맞지 않아 그대로 두었습니다.",
    "build-blamed": "옮긴 코드로는 빌드가 통과하지 않아 되돌리고 그대로 두었습니다.",
    "rolled-back": "이 단계에서 바꾼 것을 모두 되돌려서 그대로 두었습니다.",
    "rollback-failed": "바꾼 것을 되돌리지 못해서 이 파일이 지금 어떤 상태인지 알 수 없습니다.",
    "model-kept": "LLM이 이 파일의 빈을 모두 XML에 두는 편이 낫다고 판단해 그대로 두었습니다.",
    "stopped": "실행을 멈추라는 요청이 있어서 이 파일은 옮기지 않고 그대로 두었습니다.",
    "time-budget": "실행 시간 한도에 다다라서 이 파일은 옮기지 않고 그대로 두었습니다.",
    "llm-budget": "이번 실행에 쓸 수 있는 LLM 호출을 다 써서 그대로 두었습니다.",
}
FILE_WHY_EN_UNKNOWN = "left as it was"
FILE_WHY_KO_UNKNOWN = "그대로 두었습니다."

# 단계의 이유(계약 1절의 gate, 5절의 결과, sbmig/loop/beanjava_step.py가 정하는 곳의 뜻). 영어는 상태 뒤에 붙는 설명이다
REASON_EN = {
    "build-not-passed": "the run's final build did not pass, so nothing was asked",
    "no-llm": "no LLM could be used (none configured, the run's LLM budget used up, the LLM marked unavailable for "
              "this run, or the LLM client could not be built)",
    "nothing-accepted": "no answer was accepted (or the accepted answers kept every element in the XML), so nothing "
                        "was applied and nothing was built",
    "build-unclear": "a build error named no file or a file the step did not write, so everything was taken back",
    "build-failed": "no build with the rewritten classes passed (the third build failed, a build could not be run, or "
                    "every file was taken back after a failed build), so everything was taken back",
    "stopped": "a stop request or an interruption came during the step; anything applied was taken back",
    "time-budget": "the run's time budget ran out during the step; anything applied was taken back",
    "apply-failed": "writing or deleting the planned files failed, a planned path was refused, or the step raised an "
                    "unexpected error, so everything was taken back",
    "commit-failed": "the step's commit failed or left uncommitted changes, so everything was taken back",
    "rollback-failed": "taking one file back between builds failed, so the whole step was taken back",
    "tree-dirty": "the result tree had no commit or held uncommitted changes when the step started, so it did not "
                  "start",
    "nothing-to-ask": "no XML file was sent to the LLM (each file's reason is in the table below), so nothing was "
                      "built",
    "no-module": "the agent's bean-java package (`sbmig.beanjava`) could not be loaded: an installation problem of "
                 "sbmig, not of the project",
}
# 한국어 이유는 뒤에 「옮기지 않았습니다」가 오도록 「~해서」의 뜻으로 끝낸다. 요청 담당자가 할 일이 아닌 내부 사정은 넣지 않는다
REASON_KO = {
    "build-not-passed": "최종 빌드가 통과하지 않아서",
    "nothing-to-ask": "불러오는 XML 파일에 Java 설정으로 옮길 수 있는 빈 정의가 없어서",
    "no-llm": "이번 실행에서는 LLM을 쓸 수 없어서",
    "nothing-accepted": "LLM의 답 가운데 그대로 쓸 수 있는 것이 없어서",
    "build-unclear": "옮긴 코드로 빌드했을 때 난 오류가 어느 파일 때문인지 가릴 수 없어서",
    "build-failed": "옮긴 코드로 한 빌드가 통과하지 않아서",
    "stopped": "실행을 멈추라는 요청이 있어서",
    "time-budget": "실행 시간 한도에 다다라서",
    "apply-failed": "옮긴 내용을 프로젝트에 반영하는 중에 문제가 생겨서",
    "commit-failed": "바꾼 내용을 저장하는 중에 문제가 생겨서",
    "rollback-failed": "빌드 사이에 파일을 되돌리는 중에 문제가 생겨서",
}
# 에이전트 쪽 사정이라 요청 담당자에게는 까닭을 적지 않는 이유. 할 일이 없다는 말을 붙인다
INTERNAL_REASONS = ("tree-dirty", "no-module")
# 요청 담당자가 할 일이 없다고 덧붙이는 이유. 내부 사정과 옮길 것이 없던 실행이다
NOTHING_TO_DO = INTERNAL_REASONS + ("nothing-to-ask",)
# 보고서에 이름으로 적는 값의 모양. 그 밖의 값은 개수로만 센다
_XML_NAME = re.compile(r"^[^\W\d][\w.:\-]{0,199}$")
_JAVA_NAME = re.compile(r"^[^\W\d][\w$]{0,199}$")
XML_STATE_EN = {"deleted": "deleted", "reduced": "reduced", "kept": "kept", "unknown": "unknown"}
XML_STATE_KO = {"deleted": "파일 삭제", "reduced": "일부 남음", "kept": "그대로"}


# ---------------------------------------------------------------------------------------------------- 기록 읽기
def info_of(r: Any) -> Any:
    """보고서의 단계 기록을 반환한다. 기록이 없으면 None이다."""
    return getattr(r, "bean_java", None)


def status_of(r: Any) -> str:
    """XML 빈을 Java 설정으로 옮기는 단계가 어떻게 끝났는지를 상태 이름으로 반환한다.
    - ``applied``: 옮긴 코드로 빌드가 통과해서 결과에 남겼다
    - ``not-applied``, ``skipped``: 결과에 남은 변경이 없거나 단계를 실행하지 않았다
    - ``unconfirmed``: 바꾼 것을 되돌리지 못해서 결과를 빌드로 확인하지 못했다
    빈 문자열이면 이 단계의 기록이 없거나 기록에 상태가 없는 실행이다."""
    bj = info_of(r)
    return str(getattr(bj, "status", "") or "").strip() if bj is not None else ""


def _text(v: object) -> str:
    return " ".join(str(v if v is not None else "").split())


def _names_or_count(v: object) -> tuple[list[str], int]:
    """이름 목록이거나 개수인 값을 (이름 목록, 개수)로 만든다. 개수만 있으면 이름 목록이 비어 있다."""
    if isinstance(v, bool):
        return [], 0
    if isinstance(v, int):
        return [], max(v, 0)
    if isinstance(v, str) and v.strip().isdigit():
        return [], int(v.strip())
    if isinstance(v, dict) and "count" in v:
        return [], _int(v.get("count"))
    if isinstance(v, (list, tuple)):
        items = [_text(x) for x in v if isinstance(x, (str, int)) and not isinstance(x, bool) and _text(x)]
        return [x for x in items if xml_name(x)], len(items)
    return [], 0


def xml_name(value: object) -> bool:
    """보고서에 이름으로 적어도 되는 값이면 True를 반환한다. XML 이름의 모양만 된다."""
    return isinstance(value, str) and bool(_XML_NAME.match(value))


def _staying(v: object) -> tuple[list[tuple[str, str]], int]:
    """기록에서 한 파일의 XML에 남은 빈을 읽어 ((이름, 이유) 목록, 개수)로 정리한다.
    보고서에 쓸 수 없는 모양의 이름은 목록에서 빼고 개수로만 센다. 그래서 개수가 목록보다 클 수 있다.
    기록에 개수만 있으면 목록은 비어 있다."""
    if not isinstance(v, (list, tuple)):
        names, n = _names_or_count(v)
        return [(x, "") for x in names], n
    out: list[tuple[str, str]] = []
    total = 0
    for x in v:
        name, why = (x.get("name"), _text(x.get("why"))) if isinstance(x, dict) else (x, "")
        if not _text(name):
            continue
        total += 1
        if xml_name(_text(name)):
            out.append((_text(name), why))
    return out, total


def rows_of(r: Any) -> list[dict[str, Any]]:
    """기록의 파일 행을 정리해 반환한다. xml 경로가 없는 행과 모양이 맞지 않는 행은 뺀다."""
    bj = info_of(r)
    out: list[dict[str, Any]] = []
    for x in (getattr(bj, "files", None) or []) if bj is not None else []:
        if not isinstance(x, dict) or not _text(x.get("xml")):
            continue
        java = x.get("java")
        java = [_text(j) for j in (java if isinstance(java, (list, tuple)) else [java] if java else []) if _text(j)]
        moved, moved_n = _names_or_count(x.get("beans_java"))
        stay, stay_n = _staying(x.get("beans_xml"))
        out.append({"xml": _text(x.get("xml")), "app": _text(x.get("app")), "state": _text(x.get("state")),
                    "why": _text(x.get("why")), "xml_state": _text(x.get("xml_state")), "java": java,
                    "moved": moved, "moved_n": moved_n, "stay": stay, "stay_n": stay_n,
                    "by_rule": _rule_tags(x.get("by_rule")),
                    "unnamed": _int(x.get("unnamed")), "asks": _int(x.get("asks"))})
    return out


def _rule_tags(v: object) -> list[str]:
    """규칙으로 옮긴 요소의 태그 가운데 이 모듈이 아는 요소만 반환한다."""
    return [t for t in (v if isinstance(v, list) else []) if xml_name(t) and t.rsplit(":", 1)[-1] in RULE_FORM_EN]


def rule_kinds(r: Any) -> list[str]:
    """이 실행이 규칙으로 옮긴 요소의 이름을 한 번씩 반환한다. 접두사는 뺀다. 옮긴 것이 없으면 빈 목록이다."""
    tags = {t.rsplit(":", 1)[-1] for x in moved_rows(r) for t in x["by_rule"]}
    return [k for k in RULE_FORM_EN if k in tags]


def _rule_rows(r: Any) -> list[tuple[dict[str, Any], str, int]]:
    """규칙으로 옮긴 요소를 (파일 행, 태그, 개수)로 반환한다. 한 파일의 같은 태그는 한 번만 나온다."""
    return [(x, t, x["by_rule"].count(t)) for x in moved_rows(r) for t in dict.fromkeys(x["by_rule"])]


def moved_rows(r: Any) -> list[dict[str, Any]]:
    """빈이나 규칙 요소를 Java로 옮긴 XML 파일의 행만 반환한다. 보고서가 옮긴 개수와 클래스 이름을 이 행에서 읽는다.
    단계가 결과에 적용되지 않았거나 옮긴 파일이 없으면 빈 목록이다. 이때 보고서는 옮긴 것이 있다고 말하지 않는다."""
    if status_of(r) != "applied":
        return []
    return [x for x in rows_of(r) if x["state"] == "moved" and (x["java"] or x["by_rule"])]


def class_name(java_path: str) -> str:
    """기록에 있는 Java 파일 경로에서 보고서에 쓸 클래스 이름을 꺼낸다.
    Java 이름으로 쓸 수 없는 값이면 빈 문자열을 반환하고, 보고서는 그 이름을 쓰지 않는다."""
    base = java_path.replace("\\", "/").rsplit("/", 1)[-1]
    base = base[:-5] if base.endswith(".java") else base
    return base if _JAVA_NAME.match(base) else ""


def moved_totals(r: Any) -> tuple[int, int, list[str]]:
    """(옮긴 빈 정의 수, 만든 설정 클래스 수, 설정 클래스 이름 목록)을 반환한다. 파일마다 첫 Java 파일이 설정 클래스다.
    LLM이 옮긴 빈만 센다. 규칙 요소만 옮긴 파일은 넣지 않는다."""
    rows = [x for x in moved_rows(r) if x["java"] and (x["moved_n"] or not x["by_rule"])]
    names = [c for c in (class_name(x["java"][0]) for x in rows) if c]
    return sum(x["moved_n"] for x in rows), len(rows), names


def deleted_xml(r: Any, path: object) -> bool:
    """옮긴 실행이 지운 XML 파일의 경로이면 True를 반환한다. 옮긴 실행이 아니거나 경로가 비어 있으면 False다."""
    p = _text(path).replace("\\", "/").strip("/")
    if not p or status_of(r) != "applied":
        return False
    # 불러오기만 하던 파일(unchanged)도 불러오던 파일이 모두 지워지면 지운다
    return any(x["xml_state"] == "deleted" and x["xml"].replace("\\", "/").strip("/") == p for x in rows_of(r))


# 지운 파일을 가리키는 업그레이드 확인 항목의 자리. 그 항목은 원래 정의를 말하므로 원래 파일이라고 쓴다
GONE_PLACE_EN = "{path} (the original file, deleted after its beans moved to Java configuration)"
GONE_PLACE_KO = "{path}(빈을 Java 설정으로 옮기면서 지운 원래 파일)"


def gone_line(place: str, line: str) -> str:
    """항목 줄 앞에 지운 원래 파일의 자리를 붙인다. 부분이 많아 머리 줄이 비어 있는 항목은 머리 줄을 그 자리로 바꾼다."""
    if line in ("", "-", "`-`"):
        return place
    if line.startswith("-\n"):
        return place + ":" + line[1:]
    return f"{place}: {line}"


def gone_item(r: Any, it: Any) -> tuple[Any, str]:
    """업그레이드 확인 항목이 지운 XML 파일을 가리키면 (파일을 뺀 항목, 그 파일 경로)를 반환한다.
    아니면 (받은 항목, 빈 문자열)을 반환한다. 렌더러는 경로를 원래 파일이라는 말과 함께 쓴다."""
    if not isinstance(it, dict) or not deleted_xml(r, it.get("file")):
        return it, ""
    return {**it, "file": ""}, _text(it.get("file"))


# ------------------------------------------------------------------------------------- 다른 절에 붙이는 문장
def upgrade_tail_en(r: Any) -> str:
    """영어 보고서의 프레임워크 업그레이드 절에서 첫 문단 끝에 붙일 문장을 만든다.
    업그레이드가 불러오게 한 XML 빈을 뒤 단계가 Java로 옮겼다고 알린다. 이 문장이 없으면 두 절의 내용이 어긋나 보인다.
    옮긴 빈이 없으면 빈 문자열이고 문단은 그대로다."""
    n, _, _ = moved_totals(r)
    if not n:
        return ""
    return (f" After the build passed, the LLM moved {_count_en(n, 'bean definition')} of the imported XML to Java "
            f"configuration classes (see \"{TITLE_EN}\").")


def upgrade_tail_ko(r: Any) -> str:
    """한국어 안내서의 프레임워크 업그레이드 절에서 첫 문단 끝에 붙일 문장을 만든다.
    불러오던 XML 빈을 뒤 단계가 Java 설정으로 옮겼다고 알리고 자세한 절을 가리킨다.
    옮긴 빈이 없으면 빈 문자열이고 문단은 그대로다."""
    n, _, _ = moved_totals(r)
    if not n:
        return ""
    return (f" 빌드가 통과한 뒤에는 불러오던 XML의 빈 정의 {n}개를 Java 설정 클래스로 옮겼습니다. 자세한 내용은 아래 "
            f"「{TITLE_KO}」에 있습니다.")


# 앞 단계가 남긴 영어 메모 가운데 XML을 불러온다고 말하는 것. 옮긴 뒤에는 그 뒤에 일어난 일을 덧붙인다
_IMPORT_NOTES = (re.compile(r"XML bean config\(s\) copied to .* and imported"),
                 re.compile(r"^restructure: \d+ XML bean config\(s\) "))


def note_text(r: Any, note: str) -> str:
    """진단용 메모 한 줄을 반환한다. XML을 불러온다고 말하는 메모이고 옮긴 빈이 있으면 그 뒤의 일을 덧붙인다."""
    if not any(rx.search(str(note)) for rx in _IMPORT_NOTES):
        return note
    if not moved_totals(r)[0]:
        # 빈은 옮기지 않고 규칙 요소만 옮긴 실행이다
        return (f"{note} (after the build passed, elements of these files were moved to Java configuration; "
                f"see \"{TITLE_EN}\")") if rule_kinds(r) else note
    return (f"{note} (after the build passed, bean definitions of these files were moved to Java configuration; "
            f"see \"{TITLE_EN}\")")


def carried_tail_ko(r: Any, where: str) -> str:
    """전환이 옮긴 Bean 설정 파일을 말하는 한국어 문장 뒤에 붙일 말을 반환한다. 옮긴 것이 없으면 빈 문자열이다.
    ``where``는 이 단계의 절이 그 문장의 위인지 아래인지다."""
    if not moved_totals(r)[0]:
        return ""
    return (f" 옮긴 Bean 설정 파일의 빈 정의 일부는 빌드가 통과한 뒤 Java 설정으로 다시 옮겼습니다. 자세한 내용은 "
            f"{where} 「{TITLE_KO}」에 있습니다.")


def carried_tail_en(r: Any) -> str:
    """영어 보고서의 전환 절에서, 원본에서 가져온 빈 설정 파일을 나열한 줄 끝에 붙일 말을 만든다.
    가져온 뒤에 그 빈을 다시 Java 설정으로 옮겼다고 알린다.
    옮긴 빈이 없으면 빈 문자열이고 줄은 그대로다."""
    if not moved_totals(r)[0]:
        return ""
    return f" when carried; their bean definitions were then moved to Java configuration (see \"{TITLE_EN}\")"


def count_label_en(r: Any, key: str, label: str) -> str:
    """업그레이드 개수의 영어 이름을 반환한다. 옮긴 빈이 있으면 XML에 남긴 빈 수는 옮기기 전에 센 것이라고 밝힌다."""
    if key == "beans_kept" and moved_totals(r)[0]:
        return f"{label} (counted before the move to Java configuration)"
    return label


def count_label_ko(r: Any, key: str, label: str) -> str:
    """업그레이드 개수의 한국어 이름을 반환한다. 옮긴 빈이 있으면 XML에 남긴 빈 수는 옮기기 전에 센 것이라고 밝힌다."""
    if key == "beans_kept" and moved_totals(r)[0]:
        return f"{label}(Java 설정으로 옮기기 전)"
    return label


def kept_group_tail_en(r: Any) -> str:
    """영어 보고서의 업그레이드 절에서 「XML에 남긴 빈」 묶음을 설명하는 문장 끝에 붙일 문장을 만든다.
    업그레이드가 남겼다고 쓴 빈의 일부가 뒤 단계에서 Java로 옮겨졌다고 바로잡는다.
    옮긴 빈이 없으면 빈 문자열이고 묶음 문장은 그대로 맞다."""
    if not moved_totals(r)[0]:
        return ""
    return (f" Part of these beans was then moved to Java configuration: \"{TITLE_EN}\" lists what stays in each "
            "file.")


def kept_group_tail_ko(r: Any) -> str:
    """한국어 안내서의 업그레이드 절에서 「XML에 남긴 빈」 묶음을 설명하는 문장 끝에 붙일 문장을 만든다.
    남겼다고 쓴 빈의 일부가 뒤 단계에서 Java 설정으로 옮겨졌다고 바로잡는다.
    옮긴 빈이 없으면 빈 문자열이고 묶음 문장은 그대로 맞다."""
    if not moved_totals(r)[0]:
        return ""
    return f" 이 가운데 일부는 이어서 Java 설정으로 옮겼습니다. 파일마다 남은 빈은 「{TITLE_KO}」에 있습니다."


# ---------------------------------------------------------------------------------------------- 영어 진단 절
def _stay_en(why: str) -> str:
    """빈이 XML에 남은 이유 코드를 영어 설명으로 바꾼다. 모르는 코드는 코드 그대로 보여 준다."""
    return STAY_WHY_EN.get(why) or (f"reason {md_span(why, 60)}" if why else STAY_WHY_EN_UNKNOWN)


def _file_why_en(why: str) -> str:
    """XML 파일을 그대로 둔 이유 코드를 영어 설명으로 바꾼다. 모르는 코드는 코드 그대로, 이유가 없으면 "-"로 보여 준다."""
    return FILE_WHY_EN.get(why) or (f"reason {md_span(why, 60)}" if why else "-")


def _cell_names(paths: list[str], limit: int = 4) -> str:
    """영어 표의 칸 하나에 넣을 클래스 이름을 ``limit``개까지 잇는다. 나머지는 개수만 쓰고, 이름이 없으면 "-"를 넣는다."""
    names = [c for c in (class_name(x) for x in paths) if c]
    shown = ", ".join(md_cell_span(x, NAME_MAX) for x in names[:limit])
    return (shown + (f" (+{len(names) - limit})" if len(names) > limit else "")) if names else "-"


def _unknown_row(x: dict[str, Any]) -> bool:
    """되돌리지 못한 실행에서 상태를 알 수 없는 파일의 행이면 True를 반환한다."""
    return x["xml_state"] == "unknown" or x["why"] == "rollback-failed"


def _row_why_en(x: dict[str, Any]) -> str:
    """표의 why 칸을 만든다. 불러오기만 하던 파일이 줄었거나 지워졌으면 그 사실을 쓴다."""
    if _unknown_row(x):
        return FILE_WHY_EN["rollback-failed"]
    if x["state"] != "moved" and x["xml_state"] in IMPORT_EDIT_EN:
        return IMPORT_EDIT_EN[x["xml_state"]]
    return _file_why_en(x["why"])


def _moved_cells(x: dict[str, Any]) -> str:
    """표의 옮긴 빈과 남은 빈 칸을 만든다. 옮기지 않은 파일은 빈을 세지 않으므로 두 칸 모두 비워 둔다.

    The record fills `beans_java` / `beans_xml` only for moved rows; the row's `why` explains an unchanged file."""
    return f"{x['moved_n']} | {x['stay_n']}" if x["state"] == "moved" else "- | -"


def lines_en(r: Any) -> list[str]:
    """영어 보고서에서 XML 빈을 Java 설정으로 옮긴 단계의 절을 만든다.
    적용했는지와 이유, 개수, XML 파일별 결과 표, XML에 남은 빈과 그 이유를 차례로 쓴다.
    이 단계의 기록이 없는 실행이면 빈 목록을 반환하고 보고서에서 절이 빠진다.

    Status and reason, counts, one row per file (xml, state, xml_state, java, beans moved / staying, why), then the
    staying beans with their reasons. Contract: docs/INTERFACES.md "v2.1z-dv" part 7."""
    bj = info_of(r)
    if bj is None:
        return []
    status = status_of(r)
    code = _text(getattr(bj, "reason", ""))
    rows = rows_of(r)
    asks, builds = _int(getattr(bj, "asks", 0)), _int(getattr(bj, "builds", 0))
    L = [f"## {TITLE_EN}", ""]
    if status == "applied":
        n, m, _ = moved_totals(r)
        sha = _text(getattr(bj, "commit", ""))
        what = (f"the LLM rewrote {_count_en(n, 'bean definition')} of the imported Spring XML as "
                f"{_count_en(m, 'Java configuration class', 'Java configuration classes')}")
        if not m and rule_kinds(r):
            what = "elements of the imported Spring XML were moved to Java configuration by rule, without the LLM"
        L += [f"Status `applied`: {what}; the build passed on this "
              f"tree ({_count_en(builds, 'build')}, {_count_en(asks, 'LLM call')}"
              + (f", commit {md_span(sha[:12], 60)}" if sha else "") + ").", "",
              "**The application was not started.** A passing build shows that the classes compile, not that every "
              "bean is created as before: start the application and check the classes listed below.", ""]
        kinds = rule_kinds(r)
        if kinds:
            L += ["Moved by rule, without the LLM:", ""]
            L += [f"- `<{t}>`" + (f" ({k})" if k > 1 else "") + f" of {md_span(x['xml'], NAME_MAX)}: "
                  f"{RULE_FORM_EN[t.rsplit(':', 1)[-1]]}" for x, t, k in _rule_rows(r)[:BEANS_MAX]]
            if len(_rule_rows(r)) > BEANS_MAX:
                L.append(f"- (+{len(_rule_rows(r)) - BEANS_MAX} more, in `{RECORD_FILE}`)")
            L += ["", "When you start it, also check " + "; ".join(RULE_CHECK_EN[k] for k in kinds) + ".", ""]
    else:
        what = {"skipped": "the step did not run",
                "not-applied": "nothing of the step is in the result",
                "unconfirmed": "the step tried to take its changes back and could not put the tree back to the commit "
                               "it started from: the delivered tree may still hold part of them and no build "
                               f"confirmed it (flag `{FLAG_UNCONFIRMED}`, see Manual follow-ups)"}.get(status)
        head = f"Status {md_span(status or '-', 40)}" + (f", reason {md_span(code, 60)}" if code else "")
        text = head + ": " + (what or "status not known to this report")
        # 되돌리지 못한 실행의 rollback-failed는 위 문장이 이미 말한다
        if REASON_EN.get(code) and not (status == "unconfirmed" and code == "rollback-failed"):
            why = REASON_EN[code]
            if status == "unconfirmed":
                # 되돌리지 못한 실행에서는 까닭만 쓴다. 되돌렸다는 뒷부분은 맞지 않는다
                why = re.split(r", so (?:everything|the whole step) was taken back|; anything applied was taken back",
                               why)[0]
            text += f"; {why}"
        if status in ("skipped", "not-applied"):
            text += "; the XML files are imported as before"
        L += [text + f" ({_count_en(builds, 'build')}, {_count_en(asks, 'LLM call')}).", ""]
    counts = getattr(bj, "counts", None)
    shown = [(str(k), _int(v)) for k, v in counts.items() if _int(v)] if isinstance(counts, dict) else []
    if shown:
        L += ["Counts: " + ", ".join(f"{md_span(k, 40)} {v}" for k, v in shown), ""]
    unresolved = _int(getattr(bj, "unresolved", 0))
    if unresolved:
        names, rest = unresolved_shown(bj)
        named = ""
        if names:
            named = " Locations: " + ", ".join(md_span(x, NAME_MAX) for x in names) + \
                (f" and {rest} more" if rest else "") + "."
        L += [f"{_count_en(unresolved, 'location')} (a pattern, a placeholder, a location that is not "
              "written as a plain string, or a file that is not in the folders the step reads) could not be "
              "resolved: not opened, not edited." + named, ""]
    if rows:
        L += ["| XML file | state | XML file now | Java | beans moved | beans staying | why |",
              "|---|---|---|---|---|---|---|"]
        for x in rows[:ROWS_MAX]:
            # 되돌리지 못한 파일은 옮겼는지도 지금 어떤지도 알 수 없다. 기록의 말 대신 unknown으로 쓴다
            unknown = status == "unconfirmed" and (_unknown_row(x) or x["why"] == "rolled-back")
            state = "unknown" if unknown else (x["state"] or "-")
            xml_state = "unknown" if unknown else XML_STATE_EN.get(x["xml_state"], x["xml_state"] or "-")
            L.append(f"| {md_cell_span(x['xml'], NAME_MAX)} | {md_cell_span(state, 20)} | "
                     f"{md_cell_span(xml_state, 20)} | "
                     f"{_cell_names(x['java'])} | {_moved_cells(x)} | "
                     f"{(FILE_WHY_EN['rollback-failed'] if unknown else _row_why_en(x)).replace('|', chr(92) + '|')} |")
        L.append("")
        if len(rows) > ROWS_MAX:
            L += [f"Showing {ROWS_MAX} of {len(rows)} files; the full list is `{RECORD_FILE}` in the run directory.",
                  ""]
    if status == "applied":
        staying = [(x, name, why) for x in rows if x["state"] == "moved" for name, why in x["stay"]]
        counted = sum(x["stay_n"] - len(x["stay"]) for x in rows if x["state"] == "moved")
        if staying or counted:
            L += [f"Beans staying in the XML of the files above ({len(staying) + counted}):", ""]
            for x, name, why in staying[:BEANS_MAX]:
                L.append(f"- {md_span(name, NAME_MAX)} in {md_span(x['xml'], NAME_MAX)}: {_stay_en(why)}")
            if len(staying) > BEANS_MAX:
                L.append(f"- (+{len(staying) - BEANS_MAX} more, in `{RECORD_FILE}`)")
            if counted:
                L.append(f"- {counted} more without names in the record")
            L.append("")
    unnamed = sum(x["unnamed"] for x in rows)
    if unnamed:
        L += [f"{_count_en(unnamed, 'bean name')} the survey did not see {'was' if unnamed == 1 else 'were'} left out of "
              "the record (counted only).", ""]
    return L


# --------------------------------------------------------------------------------------------- 한국어 안내 절
def _short_path(path: str, same_name: bool) -> str:
    """경로를 표에 보일 모양으로 줄인다. 이름이 같은 파일이 둘 이상이면 경로 전체를 쓴다."""
    p = path.replace("\\", "/")
    if same_name or "/" not in p:
        return p
    return "…/" + p.rsplit("/", 1)[-1]


def _stay_ko(why: str) -> str:
    """빈이 XML에 남은 이유 코드를 한국어 문장으로 바꾼다. 모르는 코드면 이유 없이 XML에 둔다고만 말하는 문장이다."""
    return STAY_WHY_KO.get(why) or STAY_WHY_KO_UNKNOWN


def not_moved_line_ko(r: Any) -> str:
    """옮기지 않은 실행(skipped, not-applied)의 한 줄을 반환한다. 실패라고 쓰지 않는다."""
    code = _text(getattr(info_of(r), "reason", ""))
    why = REASON_KO.get(code)
    head = (f"{why} XML 빈 설정은 Java 설정으로 옮기지 않았습니다." if why
            else "이번 실행에서는 XML 빈 설정을 Java 설정으로 옮기지 않았습니다.")
    if code == "nothing-to-ask":
        # 가장 흔한 조용한 경우라 이유를 앞에 두지 않고 사실만 쓴다
        head = "불러오는 XML 파일에서 Java 설정으로 옮길 수 있는 빈 정의를 찾지 못했습니다."
    tail = " 따로 하실 일은 없습니다." if code in NOTHING_TO_DO else ""
    return head + " XML 파일은 전처럼 애플리케이션 클래스에서 불러옵니다." + tail


# 빈을 옮기지 않았지만 지운 파일을 불러오던 줄이 빠진 파일(불러오기만 하던 파일)
IMPORT_EDIT_EN = {
    "reduced": "no element could be offered; its `<import>` of a deleted file was cut",
    "deleted": "only imported other files; deleted with the files it imported",
}
IMPORT_EDIT_KO = {
    "reduced": "다른 XML 파일을 불러오는 파일입니다. 이 파일의 빈은 옮기지 않았고, 지운 파일을 불러오던 줄만 뺐습니다.",
    "deleted": "다른 XML 파일을 불러오기만 하던 파일입니다. 불러오던 파일이 모두 없어져서 이 파일도 지웠습니다.",
}


UNCONFIRMED_LINE_KO = ("XML 빈 설정을 Java 설정으로 옮겼다가 되돌리려 했지만 되돌리지 못했습니다. 넘겨드린 결과에 옮긴 "
                       "내용 일부가 남아 있을 수 있고, 어느 빌드로도 확인되지 않았습니다. 「확인해 주세요」의 첫 항목을 "
                       "봐 주세요.")


def lines_ko(r: Any) -> list[str]:
    """단계의 한국어 절을 만든다. 기록이 없으면 빈 목록을 반환한다.
    옮겼으면 표와 XML에 남은 빈을, 옮기지 않았으면 한 줄을 쓴다."""
    bj = info_of(r)
    if bj is None:
        return []
    status = status_of(r)
    if status != "applied":
        line = UNCONFIRMED_LINE_KO if status == "unconfirmed" else not_moved_line_ko(r)
        # 옮기지 않은 실행은 한 줄이 모든 XML을 말한다. 풀지 못한 위치도 전처럼 불러온다
        return [f"## {TITLE_KO_NOT_MOVED}", "", line, ""]
    n, m, _ = moved_totals(r)
    rows = moved_rows(r)
    kinds = rule_kinds(r)
    head = f"XML 파일에 있던 빈 정의 {n}개를 Java 설정 클래스 {m}개로 옮겼습니다."
    if not m and kinds:
        head = "XML 파일에 있던 설정 가운데 Java로 똑같이 쓸 수 있는 것을 LLM 없이 정해진 규칙대로 옮겼습니다."
    L = [f"## {TITLE_KO}", "",
         f"{head} 빌드는 통과했습니다. 애플리케이션을 "
         "띄워 보지는 않았으니 아래 「확인해 주세요」를 함께 봐 주세요.", ""]
    if rows:
        bases = [x["xml"].replace("\\", "/").rsplit("/", 1)[-1] for x in rows]
        L += ["| XML 파일 | Java 클래스 | 옮긴 빈 | XML에 남은 빈 |", "|---|---|---|---|"]
        for x, base in list(zip(rows, bases))[:KO_ROWS_MAX]:
            state = XML_STATE_KO.get(x["xml_state"])
            path = md_cell_span(_short_path(x["xml"], bases.count(base) > 1), NAME_MAX)
            classes = ", ".join(md_cell_span(c, NAME_MAX) for c in (class_name(j) for j in x["java"][:3]) if c) or "-"
            L.append(f"| {path}{f' ({state})' if state else ''} | {classes} | {x['moved_n']} | {x['stay_n']} |")
        L.append("")
        if len(rows) > KO_ROWS_MAX:
            L += [f"그 밖에 옮긴 XML 파일 {len(rows) - KO_ROWS_MAX}개가 더 있습니다.", ""]
    if kinds:
        ruled = _rule_rows(r)
        L += ["### LLM 없이 옮긴 XML 요소", "",
              "아래 요소는 Java로 쓰는 방법이 정해져 있어 LLM에 맡기지 않고 옮겼습니다.", ""]
        L += [f"- {md_span(x['xml'], NAME_MAX)}의 `<{t}>`{f' {k}개' if k > 1 else ''}: "
              f"{RULE_FORM_KO[t.rsplit(':', 1)[-1]]}" for x, t, k in ruled[:BEANS_MAX]]
        if len(ruled) > BEANS_MAX:
            L.append(f"- 그 밖에 {len(ruled) - BEANS_MAX}개가 더 있습니다.")
        L.append("")
    staying = [(name, why) for x in rows for name, why in x["stay"]]
    counted = sum(x["stay_n"] - len(x["stay"]) for x in rows)
    if staying or counted:
        L += ["### XML에 그대로 둔 빈", ""]
        L += [f"- {md_span(name, NAME_MAX)}: {_stay_ko(why)}" for name, why in staying[:BEANS_MAX]]
        if len(staying) > BEANS_MAX:
            L.append(f"- 그 밖에 {len(staying) - BEANS_MAX}개가 더 있습니다.")
        if counted:
            L.append(f"- 이름을 적지 않은 빈 {counted}개도 XML에 그대로 두었습니다.")
        L.append("")
    unnamed = sum(x["unnamed"] for x in rows)
    if unnamed:
        L += [f"이름을 확인하지 못해 위 표와 목록에 적지 않은 빈이 {unnamed}개 있습니다.", ""]
    edited = [x for x in rows_of(r) if x["state"] != "moved" and x["xml_state"] in IMPORT_EDIT_KO]
    if edited:
        L += ["### 함께 고친 XML 파일", ""]
        L += [f"- {md_span(x['xml'], NAME_MAX)}: {IMPORT_EDIT_KO[x['xml_state']]}" for x in edited[:KO_ROWS_MAX]]
        if len(edited) > KO_ROWS_MAX:
            L.append(f"- 그 밖에 {len(edited) - KO_ROWS_MAX}개가 더 있습니다.")
        L.append("")
    others = [x for x in rows_of(r) if x["state"] != "moved" and x["xml_state"] not in IMPORT_EDIT_KO]
    if others:
        L += ["### 그대로 둔 XML 파일", "",
              "아래 파일은 Java 설정으로 옮기지 않았고, 전처럼 애플리케이션 클래스에서 불러옵니다.", ""]
        L += [f"- {md_span(x['xml'], NAME_MAX)}: {FILE_WHY_KO.get(x['why']) or FILE_WHY_KO_UNKNOWN}"
              for x in others[:KO_ROWS_MAX]]
        if len(others) > KO_ROWS_MAX:
            L.append(f"- 그 밖에 {len(others) - KO_ROWS_MAX}개가 더 있습니다.")
        L.append("")
    return L + _unresolved_ko(bj)


def unresolved_shown(bj: Any) -> tuple[list[str], int]:
    """보고서에 적을 풀지 못한 위치와 적지 않은 나머지 개수를 반환한다. 위치는 10개까지다.
    나머지는 10개 밖의 기록된 이름 수와 이름에 들지 않은 위치 수(``unresolved_unnamed``)를 더한 값이다.

    The tail is never derived from ``unresolved``: one location imported by two files fails twice and has one
    name."""
    raw = getattr(bj, "unresolved_locations", None)
    recorded = [x for x in (_text(v) for v in (raw if isinstance(raw, list) else [])) if x]
    return recorded[:UNRESOLVED_SHOWN], max(0, len(recorded) - UNRESOLVED_SHOWN) + \
        max(0, _int(getattr(bj, "unresolved_unnamed", 0)))


def _unresolved_ko(bj: Any) -> list[str]:
    """한국어 안내서에 넣을 「찾지 못한 XML 위치」 소제목과 목록을 만든다.
    애플리케이션이 불러오는 XML 가운데 파일을 찾지 못해 열어 보지 못한 위치를 담당자가 직접 확인하게 한다.
    그런 위치가 없으면 빈 목록이고 소제목도 넣지 않는다."""
    unresolved = _int(getattr(bj, "unresolved", 0))
    if not unresolved:
        return []
    names, rest = unresolved_shown(bj)
    L = ["### 찾지 못한 XML 위치", "",
         (f"애플리케이션 클래스나 XML 파일이 불러오는 위치 가운데 {unresolved}개는 파일을 찾지 못해서 열어 보지 "
          "않았고 고치지도 않았습니다. 와일드카드나 속성 값(`${...}`)을 쓴 위치, 문자열로 직접 "
          "적지 않은 위치, XML을 찾는 폴더에 파일이 없는 위치가 여기에 해당합니다. "
          "이 위치에 있는 빈 정의는 Java 설정으로 옮기지 않았으니 예전처럼 동작하는지 확인해 주세요."), ""]
    if not names:
        # 적을 이름이 없으면 문단만 둔다
        return L
    L += [f"- {md_span(x, NAME_MAX)}" for x in names]
    if rest:
        L.append(f"- 그 밖에 {rest}개가 더 있습니다.")
    L.append("")
    return L


def unconfirmed_item_ko(r: Any) -> Optional[str]:
    """되돌리지 못한 실행의 「확인해 주세요」 항목을 반환한다. 그런 실행이 아니면 None을 반환한다.
    단계가 남긴 영어 줄에 시작 커밋이 있으면 그 커밋과 비교하라고 쓴다."""
    if status_of(r) != "unconfirmed" and FLAG_UNCONFIRMED not in (getattr(r, "flags", None) or []):
        return None
    m = next((m for m in (UNCONFIRMED_RE.match(str(x)) for x in getattr(r, "manual_followups", None) or []) if m),
             None)
    sha = m.group("sha") if m and m.group("sha") != "?" else ""
    where = (f" 옮기기 전의 프로젝트는 커밋 `{sha}`에 있습니다. 결과를 쓰기 전에 그 커밋과 비교하거나, 결과를 빌드해 "
             "확인해 주세요." if sha else " 결과를 쓰기 전에 빌드해 확인해 주세요.")
    return ("**빌드로 확인되지 않은 결과**: 빌드가 통과한 뒤 XML 빈 설정을 Java 설정으로 옮겼다가 되돌리려 했지만 "
            "되돌리지 못했습니다. 넘겨드린 결과에 옮긴 내용 일부가 남아 있을 수 있고, 어느 빌드로도 확인되지 않아 이번 "
            "실행은 성공이 아닙니다." + where)
