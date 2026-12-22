"""지원 종료 라이브러리(Hystrix, Sleuth, Springfox)를 보고서에서 어떻게 말할지 정하는 모듈.
이번 실행이 한 일과 최종 프로젝트에 남은 것으로 상태를 정하고, 할 일 문장은 이 실행에 맞는 부분만 남긴다.

Two jobs, both read from the record or the final tree, never from free text:

- `fit_followups(report, view, cfg)` runs once at finalize (from `handover.build_handover`, after
  `verify_advisories` and the completion step). It asks `sbmig.analyze.leftovers.scan_leftovers` for the final
  tree's leftover rows and reads the git-tracked sources and poms itself (markers, declared dependencies,
  written versions). Only when both scans are complete: the finding's `left` gets its rows (report-only
  `property` rows included; a row names a key, an artifact or a rule id, never a value), each follow-up keeps
  the `Part`s whose conditions hold (the shipped `followup` / `followup_ko` of
  `knowledge/libraries/advisories.yml` are exactly their parts joined), the Sleuth replacement names what a
  final pom declares (`FOUND_REPLACEMENTS`), a note `followup parts: …` records the choice and the lines
  `followups_for` had put in `report.manual_followups` are replaced. A scan that did not finish leaves the
  follow-up whole, `left` empty and the note `followup parts: not fitted (leftover scan incomplete: <why>)`, and so
  does a run whose final tree could not be looked at (no project tree, an error); a company follow-up text is kept
  as written. A finished fit always leaves a `followup parts: …` note.
- `advisory_state(report, finding)` gives the one state the table, the item and the completion section use:
  `replaced`, `finished`, `partly`, `not-finished`, `skipped`, `unconfirmed`, or `kept` (the wording of a report
  before v2.1z-cs). Setting keys are report-only and never make a library `partly`; `left` never changes an
  outcome. An old report whose Handover rows show part of the library replaced now reads `partly` (accepted as
  the truer sentence).

Contract: docs/INTERFACES.md "v2.1z-cs"."""
from __future__ import annotations

import fnmatch
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from sbmig.core.models import AdvisoryFinding, LibraryCompletion, LibraryLeftover, RunReport

log = logging.getLogger("sbmig.report")

# 이 모듈이 다루는 권고 id. 완료 단계의 라이브러리 id와 같다
LIBRARIES = ("hystrix", "sleuth", "springfox")
FIT_NOTE = "followup parts: "
INCOMPLETE_NOTE = FIT_NOTE + "not fitted (leftover scan incomplete: "
SCAN_FILES_MAX = 20000          # 최종 프로젝트에서 읽는 파일 수 상한
SCAN_BYTES_MAX = 1_000_000      # 이보다 큰 파일은 읽지 않는다


@dataclass(frozen=True)
class Part:
    """할 일 문장의 한 부분을 담는 클래스. ``when``이 비어 있으면 항상 넣고, 조건 중 하나라도 맞으면 넣는다.

    Conditions: `leftover:<kind>[:<what glob>]` (a final-tree leftover row of this library), `marker:<id>`
    (`MARKERS`, sources), `pomver:<artifactId glob>` (a final pom writes a `<version>` for it), `asis:<artifactId
    glob>`, `llm-fixed`. `unless` `confirmed:<artifactId glob>`: the restructure's own "confirm <g:a> <v> in <pom>"
    line already asks the owners for that version (`RESTRUCTURE_CONFIRM`), so the part would say it twice."""
    id: str
    en: str
    ko: str
    when: tuple[str, ...] = ()
    unless: tuple[str, ...] = ()     # 하나라도 맞으면 넣지 않는다. `confirmed:<artifactId glob>`


PARTS: dict[str, tuple[Part, ...]] = {
    "hystrix": (
        Part("names",
             "Review the circuit breakers at runtime: configure them by name (instance \"default\" unless a "
             "commandKey existed: resilience4j.circuitbreaker.instances.<name> or configs.default).",
             "실행 환경에서 서킷 브레이커 동작을 확인해 주세요. 서킷 브레이커는 이름별로 설정합니다(commandKey가 없었다면 "
             "인스턴스 이름은 `default`입니다: `resilience4j.circuitbreaker.instances.<name>` 또는 `configs.default`)."),
        Part("timeouts",
             "Move the hystrix.command.* timeouts to resilience4j.timelimiter.*.",
             "`hystrix.command.*`의 타임아웃은 `resilience4j.timelimiter.*`로 옮겨 주세요.",
             ("leftover:property",)),
        Part("fallback-throwable",
             "Give every fallback method a trailing Throwable parameter (Resilience4j does not find fallbacks "
             "without it).",
             "fallback 메서드에는 마지막 파라미터로 `Throwable`을 추가해야 합니다(없으면 Resilience4j가 fallback을 찾지 "
             "못합니다).",
             ("leftover:usage:hystrix.fallback-throwable",)),
        Part("aspect-starter",
             "Add spring-boot-starter-aspectj so the @CircuitBreaker aspect runs.",
             "`@CircuitBreaker`가 동작하려면 `spring-boot-starter-aspectj`를 의존성에 추가해 주세요.",
             ("leftover:usage:hystrix.aspect-starter",)),
        Part("isolation",
             "Thread-pool isolation, groupKey / threadPoolKey, commandProperties and ignoreExceptions are gone (a "
             "Resilience4j bulkhead replaces isolation where it mattered): re-test the failure paths.",
             "스레드 풀 격리, groupKey / threadPoolKey, commandProperties, ignoreExceptions는 더 이상 없으므로(격리가 "
             "필요했다면 Resilience4j bulkhead를 씁니다) 실패 상황을 다시 테스트해 주세요."),
        Part("ported",
             "Review the classes the fix loop ported (they carry a MIGRATION-TODO comment).",
             "자동 수정 단계에서 옮긴 클래스에는 `MIGRATION-TODO` 주석이 있으니 검토해 주세요.",
             ("marker:migration-todo", "llm-fixed")),
        Part("dashboard",
             "Dashboards and Turbine streams are not migrated: move them to Micrometer / Actuator metrics.",
             "대시보드와 Turbine은 옮기지 않았으므로 Micrometer / Actuator 지표로 직접 옮겨 주세요.",
             ("asis:*hystrix-dashboard*", "asis:*turbine*")),
    ),
    "sleuth": (
        Part("tracing-version",
             "Remove the explicit micrometer-tracing version a pom still declares (the Boot BOM manages it).",
             "pom에 micrometer-tracing 버전이 직접 적혀 있으면 지워 주세요(버전은 Spring Boot BOM이 정합니다).",
             ("pomver:micrometer-tracing*",)),
        Part("zipkin-endpoint",
             "Check the value of management.tracing.export.zipkin.endpoint: it is the full span endpoint (for "
             "example http://zipkin:9411/api/v2/spans), not the base URL that spring.zipkin.base-url held.",
             "`management.tracing.export.zipkin.endpoint` 값을 확인해 주세요. 이 키에는 기본 주소가 아니라 span을 받는 "
             "전체 주소(예: `http://zipkin:9411/api/v2/spans`)를 씁니다. 예전 `spring.zipkin.base-url`에는 기본 주소만 "
             "있었습니다.",
             ("leftover:property:management.*",)),
        Part("tracing-check",
             "Check management.tracing.sampling.probability, the exporter (zipkin / otlp) and the traceId / spanId "
             "in the log pattern.",
             "`management.tracing.sampling.probability`, exporter 설정(zipkin / otlp), 로그 패턴의 traceId / spanId를 "
             "확인해 주세요."),
    ),
    "springfox": (
        Part("grouped-openapi",
             "Review the GroupedOpenApi beans the conversion generated.",
             "자동 변환으로 만든 `GroupedOpenApi` 빈을 확인해 주세요.",
             ("marker:grouped-openapi",)),
        Part("docket-todo",
             "Review the TODO comments the recipe left on Docket code it could not convert.",
             "레시피가 바꾸지 못한 `Docket` 설정에 남긴 TODO 주석을 확인해 주세요.",
             ("marker:docket-todo",)),
        Part("swagger-ui",
             "Check that /swagger-ui/index.html and /v3/api-docs open (springdoc.* properties replace springfox.*).",
             "`/swagger-ui/index.html`과 `/v3/api-docs`가 열리는지 확인해 주세요. 설정은 `springfox.*` 대신 `springdoc.*` "
             "속성을 씁니다."),
    ),
}

# 최종 프로젝트의 소스에서 찾는 표시. (id, 정규식). 모두 고정 문자열이라 파일 길이에 비례해 끝난다
MARKERS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("grouped-openapi", re.compile(r"\bGroupedOpenApi\b")),
    # SpringFoxToSpringDoc이 바꾸지 못한 Docket과 Springfox JSON 코드에 다는 주석이다
    ("docket-todo", re.compile(r"TODO: (?:The transformation of Docket to OpenAPI|"
                               r"springfox\.documentation\.spring\.web\.json types)")),
    ("migration-todo", re.compile(r"MIGRATION-TODO")),
)

# Spring Boot 프로젝트에서 업스트림 Sleuth 레시피(rewrite-spring의 spring-cloud-2022.yml)가 지우는 키.
# (키, 영어 설명, 한국어 설명). 대신하는 것은 Spring Boot 4.1 jar의 설정 메타데이터와 BraveAutoConfiguration에서 읽었다
DELETED_KEYS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "sleuth": (
        ("spring.sleuth.sampler.rate",
         "management.tracing.sampling.probability (default 0.1) is the only sampler setting now; a rate limit (traces "
         "per second) has no equivalent key",
         "이제 샘플링 설정은 `management.tracing.sampling.probability`(기본값 0.1) 하나뿐이고, 초당 개수로 제한하는 설정은 "
         "대신할 키가 없습니다"),
        ("spring.sleuth.supports-join",
         "its counterpart is management.brave.tracing.span-joining-supported (default false; needs B3 propagation and "
         "a backend that supports it)",
         "대신하는 키는 `management.brave.tracing.span-joining-supported`입니다(기본값 false, B3 전파 방식과 이를 지원하는 "
         "추적 서버가 필요합니다)"),
        ("spring.sleuth.trace-id128",
         "Spring Boot's Brave set-up always uses 128-bit trace ids, so there is nothing to set",
         "Spring Boot의 Brave 설정은 항상 128비트 trace id를 쓰므로 따로 설정할 것이 없습니다"),
    ),
}

# 자동 변환이 옮기지 않는 옛 키. 보고서가 키마다 담당 팀이 할 일을 붙인다(guide_ko.SETTING_HINTS_KO, markdown의 영어 문장)
UNMOVED_KEYS: dict[str, tuple[str, ...]] = {
    "sleuth": ("spring.zipkin.encoding", "spring.sleuth.propagation.type"),
}

# 업스트림 레시피가 새 키로 옮기지만 뜻이 같지 않아 값을 확인할 키. 새 키의 행은 검출기가 만든다(값을 확인할 설정)
CHECKED_KEYS: dict[str, tuple[str, ...]] = {
    "sleuth": ("spring.sleuth.enabled",),
}

# 보고서가 따로 설명하는 as-is 키 전체. 분석 단계가 asis_keys를 자를 때 이 키를 먼저 남긴다
ADVISED_ASIS_KEYS: dict[str, tuple[str, ...]] = {
    lib: tuple(dict.fromkeys([k for k, _en, _ko in DELETED_KEYS.get(lib, ())] + list(UNMOVED_KEYS.get(lib, ()))
                             + list(CHECKED_KEYS.get(lib, ()))))
    for lib in dict.fromkeys(list(DELETED_KEYS) + list(UNMOVED_KEYS) + list(CHECKED_KEYS))
}

# 재구성이 저장소의 최신 버전을 넣고 담당 팀에 확인을 부탁하는 후속 조치 줄(Restructurer._finish_asis_pins)
RESTRUCTURE_CONFIRM = re.compile(r"^confirm (?P<ga>[\w.-]+:[\w.-]+) \S+ in .+: the as-is build did not resolve a "
                                 r"version, so sbmig took the newest release")

# 자동 변환이 버전을 직접 적는, Spring Boot BOM이 정하지 않는 아티팩트. 담당 팀에 버전 확인을 한 번 부탁한다
CONFIRM_VERSIONS: dict[str, tuple[str, ...]] = {
    "springfox": ("org.springdoc:springdoc-openapi-starter-*", "io.swagger.core.v3:swagger-annotations-jakarta"),
}
CONFIRM_PREFIX = "confirm the versions the conversion wrote (not managed by the Spring Boot BOM): "

# 최종 pom에 이 의존성이 있으면 보고서가 그것을 교체한 라이브러리로 쓴다. (라이브러리, g:a, 영어 버전 문구, 한국어 문장)
FOUND_REPLACEMENTS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "sleuth": (
        ("org.springframework.boot:spring-boot-starter-zipkin",
         "it brings the tracing module spring-boot-micrometer-tracing-brave",
         "`org.springframework.boot:spring-boot-starter-zipkin`(추적 모듈 `spring-boot-micrometer-tracing-brave`를 함께 "
         "가져옵니다)"),
        ("org.springframework.boot:spring-boot-micrometer-tracing-brave", "the Spring Boot tracing module", ""),
    ),
}


def joined(library: str, lang: str = "en") -> str:
    """권고 하나의 모든 부분을 이어 붙인 할 일 문장을 반환한다. advisories.yml의 문장과 같아야 한다."""
    return " ".join((p.ko if lang == "ko" else p.en) for p in PARTS.get(library, ()))


def _norm(text: Any) -> str:
    return " ".join(str(text or "").split())


# ------------------------------------------------------------------------------------------------ 최종 프로젝트 읽기
@dataclass
class TreeFacts:
    """최종 프로젝트에서 읽은 사실을 담는 클래스. 할 일 부분과 교체한 라이브러리를 고를 때 쓴다.

    `complete` is False when the scan could not read every candidate (no git, a cap, an error): the caller
    then fits nothing."""
    markers: set[str] = field(default_factory=set)
    deps: set[str] = field(default_factory=set)            # <dependencies>에 선언된 g:a
    versioned: set[str] = field(default_factory=set)       # <version>이 적힌 g:a(관리 항목 포함)
    leftovers: list[LibraryLeftover] = field(default_factory=list)
    complete: bool = True
    why: str = ""


def _strip_comments(text: str) -> str:
    """XML 주석을 지운 텍스트를 반환한다. 닫히지 않은 주석은 끝까지 지운다. 한 번 훑고 끝난다."""
    out, i = [], 0
    while True:
        j = text.find("<!--", i)
        if j < 0:
            out.append(text[i:])
            return "".join(out)
        out.append(text[i:j])
        k = text.find("-->", j + 4)
        if k < 0:
            return "".join(out)
        i = k + 3


def _tag(body: str, name: str) -> str:
    """pom 조각에서 첫 번째 ``<name>`` 태그의 값을 꺼낸다. 태그가 없거나 닫히지 않았으면 빈 문자열이다."""
    a = body.find(f"<{name}>")
    if a < 0:
        return ""
    b = body.find(f"</{name}>", a)
    return body[a + len(name) + 2:b].strip() if b >= 0 else ""


def pom_dependencies(text: str) -> list[tuple[str, str, bool]]:
    """pom의 의존성마다 (g:a, 적힌 버전, 관리 항목인지)를 반환한다. 버전이 없으면 빈 문자열이다.
    주석과 exclusions 안은 보지 않는다. 문자열 찾기만 쓰므로 파일 길이에 비례해 끝난다."""
    t = _strip_comments(text)
    spans, i = [], 0
    while True:
        a = t.find("<dependencyManagement>", i)
        if a < 0:
            break
        b = t.find("</dependencyManagement>", a)
        spans.append((a, b if b >= 0 else len(t)))
        if b < 0:
            break
        i = b
    out, i = [], 0
    while True:
        a = t.find("<dependency>", i)
        if a < 0:
            return out
        b = t.find("</dependency>", a)
        if b < 0:
            return out
        body = t[a:b]
        x = body.find("<exclusions>")
        if x >= 0:
            y = body.find("</exclusions>", x)
            body = body[:x] + (body[y:] if y >= 0 else "")
        g, art = _tag(body, "groupId"), _tag(body, "artifactId")
        if g and art:
            out.append((f"{g}:{art}", _tag(body, "version"), any(s <= a < e for s, e in spans)))
        i = b + 1


def _tracked(root: Path) -> Optional[list[str]]:
    """git이 관리하는 파일 목록을 반환한다. git을 쓸 수 없으면 None을 반환한다."""
    import subprocess
    try:
        cp = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if cp.returncode != 0:
        return None
    return [x for x in cp.stdout.decode("utf-8", "replace").split("\0") if x]


def scan_tree(root: Path) -> TreeFacts:
    """최종 프로젝트에서 git이 관리하는 소스와 pom을 읽어 표시와 의존성을 찾는다.
    다 읽지 못하면 ``complete``가 False다. 예외를 던지지 않는다."""
    facts = TreeFacts()
    files = _tracked(root)
    if files is None:
        facts.complete, facts.why = False, "not-git"
        return facts
    cands = [f for f in files if f.endswith((".java", ".kt")) or f.rsplit("/", 1)[-1] == "pom.xml"]
    if len(cands) > SCAN_FILES_MAX:
        facts.complete, facts.why = False, "max-files"
        return facts
    try:
        for rel in cands:
            p = root / rel
            try:
                if not p.is_file() or p.is_symlink() or p.stat().st_size > SCAN_BYTES_MAX:
                    continue
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if rel.endswith("pom.xml"):
                for ga, ver, mgmt in pom_dependencies(text):
                    if not mgmt:
                        facts.deps.add(ga)
                    if ver:
                        facts.versioned.add(ga)
                continue
            for mid, rx in MARKERS:
                if mid not in facts.markers and rx.search(text):
                    facts.markers.add(mid)
    except Exception as e:  # noqa: BLE001 - 다 읽지 못했으면 아무것도 맞추지 않는다
        facts.complete, facts.why = False, f"error: {type(e).__name__}"
    return facts


def _scan_leftovers(view: Any, cfg: Any, asis_keys: Optional[dict[str, list[str]]] = None,
                    asis_artifacts: Optional[dict[str, list[str]]] = None) -> tuple[list[LibraryLeftover], bool, str]:
    """완료 단계의 검출기로 남은 흔적을 찾는다. (흔적, 다 찾았는지, 이유)를 반환한다."""
    try:
        from sbmig.analyze.leftovers import scan_leftovers
    except Exception as e:  # noqa: BLE001
        return [], False, f"detectors unavailable: {type(e).__name__}"
    try:
        scan = scan_leftovers(view, cfg, libraries=LIBRARIES, asis_keys=asis_keys or {},
                              asis_artifacts=asis_artifacts or {})
        return list(scan.rows or []), bool(scan.complete), str(scan.why or "")
    except Exception as e:  # noqa: BLE001 - 검출기는 예외를 던지지 않지만 혹시 몰라 막는다
        return [], False, f"error: {type(e).__name__}"


# ------------------------------------------------------------------------------------------------ 할 일 부분 고르기
def _asis_artifacts(report: RunReport, f: AdvisoryFinding) -> set[str]:
    """변환 전 프로젝트의 pom과 권고에 나온 artifactId를 모은다. 할 일 문장이 원래 쓰던 라이브러리에 맞는지 볼 때 쓴다."""
    arts = {a.split(":")[1] if ":" in a else a for a in f.artifacts}
    poms = getattr(getattr(report, "profile", None), "poms", None) or []
    for p in poms:
        for g in list(p.dependencies or []) + list(p.dependency_management or []):
            arts.add(g.artifact_id)
    return arts


def confirmed_by_restructure(report: Optional[RunReport]) -> set[str]:
    """재구성이 담당자에게 이미 버전 확인을 부탁한 의존성의 ``g:a``를 후속 작업 줄에서 찾아 반환한다.
    같은 의존성의 버전을 두 번 확인해 달라고 쓰지 않으려고 호출한다."""
    out = set()
    for line in getattr(report, "manual_followups", None) or []:
        m = RESTRUCTURE_CONFIRM.match(str(line))
        if m:
            out.add(m.group("ga"))
    return out


def part_applies(part: Part, library: str, facts: TreeFacts, asis: set[str], llm_fixed: bool,
                 confirmed: frozenset[str] = frozenset()) -> bool:
    """할 일 부분 하나가 이 실행에 해당하면 True를 반환한다. 조건이 없으면 항상 해당한다.
    ``unless`` 조건이 맞으면(재구성이 같은 것을 이미 부탁했으면) 해당하지 않는다."""
    for cond in part.unless:
        kind, _, arg = cond.partition(":")
        if kind == "confirmed" and any(fnmatch.fnmatchcase(ga.split(":", 1)[-1], arg) for ga in confirmed):
            return False
    if not part.when:
        return True
    rows = [x for x in facts.leftovers if x.library == library]
    for cond in part.when:
        kind, _, arg = cond.partition(":")
        if kind == "leftover":
            k, _, what = arg.partition(":")
            if any(x.kind == k and (not what or fnmatch.fnmatchcase(x.what, what)) for x in rows):
                return True
        elif kind == "marker" and arg in facts.markers:
            return True
        elif kind == "pomver" and any(fnmatch.fnmatchcase(ga.split(":", 1)[-1], arg) for ga in facts.versioned):
            return True
        elif kind == "asis" and any(fnmatch.fnmatchcase(a, arg) for a in asis):
            return True
        elif kind == "llm-fixed" and llm_fixed:
            return True
    return False


def select_parts(report: RunReport, f: AdvisoryFinding, facts: TreeFacts) -> tuple[list[Part], list[Part]]:
    """권고 하나의 할 일 문장을 부분별로 보고 (이 프로젝트에 해당하는 것, 해당하지 않는 것)으로 나눈다.
    권고 문장은 여러 경우를 한꺼번에 담고 있다. 최종 프로젝트와 상관없는 부분을 담당자에게 시키지 않으려고 나눈다.
    나눈 문장이 없는 권고면 둘 다 빈 목록이다."""
    asis = _asis_artifacts(report, f)
    llm_fixed = bool(f.llm_fixed_files)
    confirmed = frozenset(confirmed_by_restructure(report))
    keep, drop = [], []
    for p in PARTS.get(f.advisory_id, ()):
        (keep if part_applies(p, f.advisory_id, facts, asis, llm_fixed, confirmed) else drop).append(p)
    return keep, drop


def fitted(f: AdvisoryFinding) -> bool:
    """이 권고를 이미 이 실행에 맞춰 봤으면 True를 반환한다. 맞추지 못한 경우도 기록이 남는다."""
    return any(str(n).startswith(FIT_NOTE) for n in f.notes or [])


def _scan_unfinished_note(f: AdvisoryFinding) -> bool:
    """최종 프로젝트를 끝까지 검사하지 못했다는 메모(``_not_fitted``가 남긴다)가 이 권고에 있으면 True를 반환한다."""
    return any(str(n).startswith(INCOMPLETE_NOTE) for n in f.notes or [])


def scan_incomplete(report: Optional[RunReport], f: AdvisoryFinding) -> bool:
    """마무리 단계의 흔적 검사가 끝나지 않았으면 True를 반환한다. 이때 보고서는 남은 것에 대해 아무것도 말하지 않는다."""
    if _scan_unfinished_note(f):
        return True
    c = completion_for(report, f) if report is not None else None
    return c is not None and c.why == "scan-incomplete"


def fit_followups(report: RunReport, view: Any, cfg: Any = None) -> bool:
    """세 권고를 최종 프로젝트에 맞춘다. 할 일 문장은 해당하는 부분만 남기고, 남은 흔적을 ``left``에 적는다.
    수동 후속 작업의 같은 줄도 바꾼다. 바꿨으면 True를 반환한다. 다시 호출해도 바뀌지 않고 예외를 던지지 않는다.
    도중에 오류가 나면 아직 맞추지 못한 권고에 검사를 끝내지 못했다는 메모를 남긴다. 보고서가 그 사실을 알린다."""
    try:
        return _fit(report, view, cfg)
    except Exception as e:  # noqa: BLE001 - 문장을 맞추지 못해도 보고서는 그대로 만든다
        log.warning("eol: follow-ups not fitted: %s", type(e).__name__)
        return _not_fitted(_to_fit(report), f"error: {type(e).__name__}")


def _to_fit(report: RunReport) -> list[AdvisoryFinding]:
    """아직 최종 프로젝트에 맞춰 보지 않은 지원 종료 라이브러리 권고를 반환한다."""
    return [f for f in report.advisories or [] if f.advisory_id in PARTS and not fitted(f)]


def _not_fitted(findings: list[AdvisoryFinding], why: str) -> bool:
    """최종 프로젝트를 끝까지 검사하지 못했다는 메모를 권고마다 남기고 False를 반환한다.
    이 메모가 있으면 보고서는 남은 흔적에 대해 아무 말도 하지 않는다. 할 일 문장은 고치지 않고 그대로 둔다."""
    for f in findings:
        f.left = []
        f.notes.append(f"{INCOMPLETE_NOTE}{why or 'unknown'})")
    return False


def _found_replacement(f: AdvisoryFinding, facts: TreeFacts) -> None:
    """최종 pom에서 찾은 대체 라이브러리로 권고의 대체 라이브러리 문장을 바꾼다. 회사가 바꾼 문장은 그대로 둔다."""
    rows = FOUND_REPLACEMENTS.get(f.advisory_id)
    if not rows or (f.replacement or "") != rows[-1][0]:
        return
    for ga, version_en, text_ko in rows:
        if ga in facts.deps:
            f.replacement, f.replacement_version, f.replacement_ko = ga, version_en, text_ko
            return


def _fit(report: RunReport, view: Any, cfg: Any) -> bool:
    """``fit_followups``의 본체다. 최종 프로젝트를 검사해서 지원이 끝난 라이브러리 권고를 실제 상태에 맞게 고친다.
    - 남은 흔적을 권고에 기록하고, 할 일 문장에서 이 프로젝트에 해당하지 않는 부분을 뺀다
    - 후속 작업 목록에서 같은 문장을 바꾸고, 최종 pom에 없는 대체 라이브러리를 적용했다고 한 줄은 지운다
    고칠 권고가 없거나, 최종 프로젝트를 볼 수 없거나, 끝까지 검사하지 못하면 False를 반환한다."""
    findings = _to_fit(report)
    if not findings:
        return False
    if view is None or getattr(view, "root", None) is None:
        return _not_fitted(findings, "no project tree")
    rows, complete, why = _scan_leftovers(view, cfg, {f.advisory_id: list(f.asis_keys or []) for f in findings},
                                          {f.advisory_id: list(f.artifacts or []) for f in findings})
    if not complete:
        return _not_fitted(findings, why)
    facts = scan_tree(Path(view.root))
    if not facts.complete:
        return _not_fitted(findings, facts.why)
    facts.leftovers = rows
    from sbmig.advisory import followups_for
    old = list(followups_for(report.advisories) or [])
    for f in findings:
        f.left = [x for x in rows if x.library == f.advisory_id]
        _found_replacement(f, facts)
        if _norm(f.followup) != _norm(joined(f.advisory_id)):
            f.notes.append(FIT_NOTE + "kept as written (not the shipped text)")
            continue                                      # 회사가 바꾼 문장은 그대로 둔다
        keep, drop = select_parts(report, f, facts)
        f.followup = " ".join(p.en for p in keep)
        if _norm(f.followup_ko) == _norm(joined(f.advisory_id, "ko")):
            f.followup_ko = " ".join(p.ko for p in keep)
        note = FIT_NOTE + (", ".join(p.id for p in keep) or "-")
        if drop:
            note += " (left out, not in the final tree: " + ", ".join(p.id for p in drop) + ")"
        f.notes.append(note)
    new = list(followups_for(report.advisories) or [])
    if len(new) == len(old):
        swap = {a: b for a, b in zip(old, new) if a != b}
        report.manual_followups = list(dict.fromkeys(swap.get(m, m) for m in report.manual_followups))
    # 대체 라이브러리를 최종 pom이 선언하지 않으면 "applied by the migration" 줄은 거짓이다. 지운다
    for f in findings:
        ga = _replacement_ga(f)
        if f.outcome == "replaced" and ga and ga not in facts.deps:
            head = f"{f.library} → {f.replacement or 'replacement'} applied by the migration"
            report.manual_followups = [m for m in report.manual_followups if not str(m).startswith(head)]
    return True


# ------------------------------------------------------------------------------------------------ 상태
def completion_for(report: Optional[RunReport], f: AdvisoryFinding) -> Optional[LibraryCompletion]:
    """이 권고의 라이브러리를 끝까지 교체하려 한 기록을 반환한다. 없으면 None을 반환한다."""
    for c in getattr(report, "library_completions", None) or []:
        if c.library in (f.advisory_id, f.library):
            return c
    return None


def touched(report: Optional[RunReport], f: AdvisoryFinding) -> bool:
    """이번 실행이 이 권고의 아티팩트를 지우거나 대체품을 넣었으면 True를 반환한다. 인수인계의 추가, 삭제 줄에서 읽는다."""
    h = getattr(report, "handover", None)
    if h is None:
        return False
    tag = f"(advisory:{f.advisory_id})"
    return any(str(x).endswith(tag) for x in list(h.added or []) + list(h.removed or []))


def _replacement_ga(f: AdvisoryFinding) -> str:
    """권고의 대체 라이브러리를 ``g:a``로 반환한다. pom에 선언되어 있는지 찾을 때 쓴다.
    대체 라이브러리가 없거나 좌표가 아니라 설명 문장이면 빈 문자열이고, pom에서 찾아볼 수 없다."""
    rep = (f.replacement or "").strip()
    if not rep or " " in rep or rep.count(":") not in (1, 2):
        return ""
    return ":".join(rep.split(":")[:2])


def replacement_declared(report: Optional[RunReport], f: AdvisoryFinding) -> Optional[bool]:
    """대체 라이브러리를 최종 pom이 선언하는지 반환한다. 인수인계의 추가 줄과 버전 변경 줄에서 읽는다.
    인수인계가 없거나 대체 라이브러리가 좌표가 아니면 None이다(모름).

    The one rule for "applied": the hand-over's applied line, the Korean 교체한 라이브러리 and the table's
    "replaced during the run" say so only when this is True (or None for a report without a Handover)."""
    ga = _replacement_ga(f)
    h = getattr(report, "handover", None)
    if h is None or not ga:
        return None
    for x in h.added or []:
        # 추가 줄은 "g:a:v", "bom g:a:v", "parent g:a:v" 모양이다. BOM을 가져온 것도 선언한 것이다
        coord = re.sub(r"^(?:bom|parent) ", "", str(x)).split(" ")[0]
        if coord == ga or coord.startswith(ga + ":"):
            return True
    if any(getattr(c, "key", "") == ga and (getattr(c, "kind", "") == "dependency"
                                             or getattr(c, "kind", "") == "bom" and getattr(c, "after", None))
           for c in h.changes or []):
        return True
    # 권고 라이브러리 자신이 대체 좌표이고 최종 트리에 그대로 선언되어 있다(버전만 올라간 BOM 등)
    if ga in {":".join(str(a).split(":")[:2]) for a in f.artifacts or []} \
            and any(str(n).startswith("verify: still declared at ") for n in f.notes or []):
        return True
    return False


def replacement_in_tree(report: Optional[RunReport], f: AdvisoryFinding) -> bool:
    """대체 라이브러리가 최종 pom에 선언되어 있으면 True를 반환한다. 보고서가 이미 넣은 것을 또 넣으라고 하지 않게 한다.
    선언되었는지 알 수 없는 경우도 False다."""
    return replacement_declared(report, f) is True


def not_applied(report: Optional[RunReport], f: AdvisoryFinding) -> bool:
    """이전 라이브러리는 없어졌는데 최종 pom에 대체 라이브러리가 없으면 True를 반환한다.
    이때 보고서는 교체했다고 쓰지 않는다. 대체 라이브러리가 있는지 알 수 없으면 False다."""
    return f.outcome == "replaced" and replacement_declared(report, f) is False


def is_value_check(x: LibraryLeftover) -> bool:
    """값을 확인해야 하는 설정 키면 True를 반환한다. 나머지 설정 키는 더 이상 읽지 않는 옛 키다."""
    return x.kind == "property" and x.what.startswith("management.")


def rows_left(report: Optional[RunReport], f: AdvisoryFinding) -> list[LibraryLeftover]:
    """이 라이브러리의 남은 흔적을 반환한다. 최종 프로젝트에서 찾은 ``left``가 먼저고, 없으면 완료 단계의 기록이다.
    흔적 검사가 끝나지 않았으면 빈 목록이다."""
    if scan_incomplete(report, f):
        return []
    if f.left:
        return list(f.left)
    c = completion_for(report, f)
    if c is None:
        return []
    return list(c.after or (c.before if c.state in ("not-finished", "skipped", "unconfirmed") else []))


def to_replace(rows: list[LibraryLeftover]) -> list[LibraryLeftover]:
    """최종 프로젝트에 남은 라이브러리 흔적 가운데 아직 교체해야 하는 것(의존성, 코드)만 반환한다.
    설정 키는 남아 있어도 교체가 덜 된 것으로 보지 않아서 뺀다.
    빈 목록이어도 교체가 끝났다는 뜻은 아니다. 흔적 검사가 끝나지 않은 경우도 빈 목록이다. 교체 상태는 ``advisory_state``로 본다."""
    return [x for x in rows if x.kind != "property"]


def settings_rows(rows: list[LibraryLeftover]) -> list[LibraryLeftover]:
    """남은 흔적 가운데 이 라이브러리의 설정 키만 반환한다. 자동으로 바꾸지 않고 보고서에 확인할 항목으로 보여 준다."""
    return [x for x in rows if x.kind == "property"]


def advisory_state(report: Optional[RunReport], f: AdvisoryFinding) -> str:
    """지원이 끝난 라이브러리를 이번 실행이 어디까지 교체했는지를 상태 이름 하나로 정한다.
    보고서의 표, 확인 항목, 교체 결과 절이 모두 이 값을 읽는다. 그래서 같은 라이브러리를 서로 다르게 말하지 않는다.
    - ``replaced``: 교체했고 남은 흔적을 찾지 못했다. 흔적 검사가 끝나지 않아 남은 것을 모르는 경우도 들어간다
    - ``finished``: 빌드 통과 뒤의 마무리 단계가 나머지 교체를 끝냈다
    - ``partly``, ``not-finished``, ``skipped``: 교체를 다 했다고 볼 수 없다
    - ``unconfirmed``: 마무리하다 바꾼 것을 되돌리지 못했다
    - ``kept``: 이번 실행이 바꾼 기록이 없다

    `replaced`, `finished` (replaced; the completion step did the rest), `partly`, `not-finished`, `skipped`,
    `unconfirmed` (a completion try could not be put back), `kept` (nothing says the run changed it: the
    wording of a report before v2.1z-cs). Setting keys never make a library `partly` (D1); a record that
    disagrees with the final check gives way to the check, so the table, the item and the completion section
    read the same state. A scan that did not finish ignores the record and the rows (D3)."""
    c = None if scan_incomplete(report, f) else completion_for(report, f)
    if c is not None and c.state == "unconfirmed":
        return "unconfirmed"
    left = to_replace(rows_left(report, f))
    if f.outcome == "replaced" and not left:
        return "finished" if c is not None and c.state == "finished" else "replaced"
    if f.outcome in ("replaced", "still-present"):
        if c is not None and c.state in ("partly", "not-finished", "skipped"):
            return c.state
        if c is not None or left or touched(report, f):
            return "partly"
    return "kept"


def leftovers_shown(report: Optional[RunReport], f: AdvisoryFinding) -> list[LibraryLeftover]:
    """보고서가 파일별로 보여 줄, 교체할 흔적을 반환한다."""
    return to_replace(rows_left(report, f))


def _key_norm(key: str) -> str:
    # 느슨한 바인딩 철자(supportsJoin, supports_join, SUPPORTS-JOIN)를 같은 키로 본다
    return re.sub(r"[-_]", "", str(key or "")).lower()


def deleted_keys(f: AdvisoryFinding) -> list[tuple[str, str, str]]:
    """자동 변환이 지운 설정 키를 (키, 영어 설명, 한국어 설명)으로 반환한다. 담당자가 사라진 설정을 알 수 있게 보고서에 쓴다.
    변환 전 프로젝트에 있었고 최종 프로젝트의 흔적 기록(``left``)에는 없는 키만 넣는다.
    빈 목록이면 지운 키가 없거나, 비교하지 못한 것이다. 변환 전 키 목록(``asis_keys``)이 없거나, 최종 프로젝트를 검사한
    적이 없거나, 검사를 끝내지 못했으면 비교하지 않는다. 이때 보고서는 지운 설정에 대해 아무 말도 하지 않는다."""
    if not fitted(f) or _scan_unfinished_note(f):
        return []                       # left가 빈 것은 키가 없어서가 아니라 검사하지 못해서다
    asis = {_key_norm(k) for k in getattr(f, "asis_keys", None) or []}
    if not asis:
        return []
    now = {_key_norm(x.what) for x in f.left or [] if x.kind == "property"}
    return [row for row in DELETED_KEYS.get(f.advisory_id, ()) if _key_norm(row[0]) in asis
            and _key_norm(row[0]) not in now]


def _tracked_poms(root: Path) -> Optional[list[tuple[str, str]]]:
    """최종 프로젝트에서 git이 추적하는 pom.xml을 모두 읽어 (상대 경로, 내용) 목록으로 반환한다.
    담당자에게 버전 확인을 부탁할 의존성을 찾을 때 쓴다. 링크, 너무 큰 파일, 읽지 못한 파일은 건너뛴다.
    None이면 파일 목록을 얻지 못한 것이다. 이때는 확인을 부탁하는 줄을 쓰지 않는다."""
    files = _tracked(root)
    if files is None:
        return None
    out = []
    for rel in files:
        if rel.rsplit("/", 1)[-1] != "pom.xml":
            continue
        p = root / rel
        try:
            if p.is_file() and not p.is_symlink() and p.stat().st_size <= SCAN_BYTES_MAX:
                out.append((rel, p.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    return out


_PROPERTY_REF = re.compile(r"^\$\{([\w.\-]+)\}$")


def _shown_version(version: str, text: str, poms: list[tuple[str, str]]) -> str:
    """버전이 속성 참조(${이름})면 그 값을 찾아 `<값> (property <이름>)`으로, 아니면 그대로 반환한다.
    같은 pom을 먼저 보고 없으면 프로젝트의 다른 pom(부모 쪽)을 본다. 값을 못 찾으면 참조를 그대로 쓴다.

    A reader is asked to confirm a number, never `${springfox.version}`. The lookup is by name over the tree's own
    poms (the pom itself first): a property defined outside the tree (an in-house parent) keeps the reference."""
    m = _PROPERTY_REF.match(version or "")
    if not m:
        return version
    name = m.group(1)
    pat = re.compile(rf"<{re.escape(name)}>\s*([^<\s][^<]*?)\s*</{re.escape(name)}>")
    for body in [text] + [t for _r, t in poms if t is not text]:
        props = re.search(r"<properties>(.*?)</properties>", _strip_comments(body), re.S)
        hit = pat.search(props.group(1)) if props else None
        if hit and not _PROPERTY_REF.match(hit.group(1)):
            return f"{hit.group(1)} (property {name})"
    return version


def version_confirm_line(report: RunReport, view: Any) -> Optional[str]:
    """자동 변환이 직접 적은 버전(springdoc, Swagger 애너테이션)의 확인을 부탁하는 인수인계 줄을 한 줄 만든다.
    재구성의 확인 줄이 이미 부탁한 아티팩트는 뺀다. 부탁할 것이 없거나 최종 프로젝트를 다 읽지 못했으면 None을 반환한다.

    The line goes into `HandoverSummary.from_here` only (not `manual_followups`), so the English report asks
    once and the Korean guide translates it (`i18n` rule on `CONFIRM_PREFIX`)."""
    try:
        globs = [g for f in report.advisories or [] if f.advisory_id in CONFIRM_VERSIONS
                 and fitted(f) and not scan_incomplete(report, f) for g in CONFIRM_VERSIONS[f.advisory_id]]
        if not globs or view is None or getattr(view, "root", None) is None:
            return None
        poms = _tracked_poms(Path(view.root))
        if poms is None:
            return None
        asked = confirmed_by_restructure(report)
        items = []
        for rel, text in poms:
            for ga, version, _mgmt in pom_dependencies(text):
                if version and ga not in asked and any(fnmatch.fnmatchcase(ga, g) for g in globs):
                    items.append(f"{ga} {_shown_version(version, text, poms)} in {rel}")
        items = list(dict.fromkeys(items))
        return CONFIRM_PREFIX + ", ".join(items) if items else None
    except Exception as e:  # noqa: BLE001 - 한 줄 때문에 인수인계가 실패하지 않게 한다
        log.debug("eol: version confirm line skipped: %s", type(e).__name__)
        return None


# 이 사유로 끝난 기록은 고쳐 보지도 않은 것이다. 보고서는 실패한 시도처럼 쓰지 않는다
NO_TRY_WHYS = ("disabled", "no-llm", "llm-budget", "max-llm-tries", "scan-incomplete", "artifact-unavailable")


HELD_PREFIX = "held-management:"
UNCHECKED_PREFIX = "unchecked-management:"


def why_pieces(c: Optional[LibraryCompletion]) -> list[str]:
    """라이브러리 교체를 끝내지 못한 사유를 조각으로 나눠 반환한다. 첫 조각이 보고서가 말할 주된 이유다.
    일부러 남긴 관리 항목을 기록한 조각(`held-management: …`, `unchecked-management: …`)은 실패 이유가 아니므로 뺀다."""
    return [p.strip() for p in str(getattr(c, "why", "") or "").split("; ")
            if p.strip() and not p.strip().startswith((HELD_PREFIX, UNCHECKED_PREFIX))]


def unchecked_entries(c: Optional[LibraryCompletion]) -> set[str]:
    """의존성 트리를 끝까지 읽지 못해 남긴 `<dependencyManagement>` 항목의 g:a를 반환한다.
    무엇이 이 라이브러리를 가져오는지 모르므로 sbmig가 지우지 않았다."""
    out = set()
    for p in str(getattr(c, "why", "") or "").split("; "):
        p = p.strip()
        if p.startswith(UNCHECKED_PREFIX) and p[len(UNCHECKED_PREFIX):].strip():
            out.add(p[len(UNCHECKED_PREFIX):].strip())
    return out


def held_entries(c: Optional[LibraryCompletion]) -> dict[str, str]:
    """일부러 남긴 `<dependencyManagement>` 항목을 {g:a: 그것을 가져오는 의존성}으로 반환한다.
    선언하는 pom은 없지만 다른 의존성으로 들어와 버전을 정하는 항목이라 sbmig가 지우지 않았다."""
    out: dict[str, str] = {}
    for p in str(getattr(c, "why", "") or "").split("; "):
        p = p.strip()
        if p.startswith(HELD_PREFIX):
            ga, _, via = p[len(HELD_PREFIX):].strip().partition(" via ")
            if ga.strip():
                out[ga.strip()] = via.strip()
    return out


def no_try(c: Optional[LibraryCompletion]) -> bool:
    """완료 단계가 남은 부분을 고쳐 보지 않고 끝났으면 True를 반환한다. skipped는 언제나 그렇다."""
    if c is None:
        return False
    first = (why_pieces(c) or [""])[0]
    return c.state == "skipped" or first.split(":", 1)[0].strip() in NO_TRY_WHYS


def unavailable_artifact(c: Optional[LibraryCompletion]) -> str:
    """대체 라이브러리가 저장소에 없어서 교체하지 못했으면 그 라이브러리의 ``g:a``를 반환한다.
    보고서가 저장소에 무엇이 없는지 이름으로 알려 줄 때 쓴다. 주된 이유가 다르거나 기록이 없으면 빈 문자열이다."""
    w = (why_pieces(c) or [""])[0]
    return w.partition(":")[2].strip() if w.startswith("artifact-unavailable") else ""


# 옛 라이브러리는 지웠지만 대신할 라이브러리가 최종 pom에 없다는 흔적(완료 단계의 규칙 id)
REMOVED_NOT_REPLACED_RULES = ("springfox.springdoc-ui-missing",)


def removed_not_replaced(report: Optional[RunReport], f: AdvisoryFinding) -> bool:
    """옛 라이브러리는 없어졌는데 대신할 라이브러리를 최종 pom이 선언하지 않으면 True를 반환한다.
    완료 단계의 흔적 행이나 인수인계 기록에서 읽는다."""
    if not_applied(report, f):
        return True
    return any(x.kind == "usage" and x.what in REMOVED_NOT_REPLACED_RULES for x in rows_left(report, f))
