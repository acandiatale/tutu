"""한국어 report.md를 만드는 모듈. 이관을 요청한 담당자에게 무엇을 바꿨고 무엇을 확인해야 하는지 알려 주는 안내서다.
영어 보고서를 줄마다 번역하지 않고 한국어 문장을 직접 쓴다.

Rendered when `report.language: ko`; `en` stays in markdown.py byte for byte (`tests/report/golden/`).
Never raises on missing optional data. Contract: INTERFACES "v2.1z-as".

Lines stored in English (hand-over steps, follow-ups, flag help) and the special sections' sentences go
through ``i18n``. Section order: title, Ant notice, head table, framework conversion, framework upgrade,
in-house framework, guide sentence, 전환 내용, 확인해 주세요, 코드 수정 내역, 해결하지 못한 오류, 진행하지 않은 항목, special sections, 참고.
An empty section is left out. A new section must be added to the English report (markdown.py) too."""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from sbmig.analyze import packaged
from sbmig.analyze.framework_libs import is_kept_line
from sbmig.analyze.pom_only import POM_ONLY_LINE_RE
from sbmig.core.models import AdvisoryFinding, LibraryCompletion, LibraryLeftover, RunReport, USAGE_TEXT_MAX, VersionChange

from .eol import (advisory_state, completion_for, deleted_keys, is_value_check, no_try, removed_not_replaced,
                  replacement_declared, replacement_in_tree, rows_left, scan_incomplete, settings_rows, to_replace,
                  touched, unavailable_artifact)
from .eol import REMOVED_NOT_REPLACED_RULES as REMOVED_RULES
from .eol import held_entries, unchecked_entries, why_pieces
from .errors import OPEN_STATUSES, entries_of, entry_text
from .handover import (
    HTTP_BLOCKED_PREFIX,
    PACKAGING_MISSING_PREFIX,
    REASON_BOOT,
    REASON_BOOT_BOM_PIN,
    REASON_CARRIED,
    REASON_MANDATORY,
    REASON_OPTIONAL,
    REASON_OTHER,
    REASON_PARENT,
    REASON_RECIPE,
    REASON_RECIPE_OR_UPGRADE,
    REASON_UPGRADE,
    REASON_UPGRADE_AND_OTHER,
    REASON_UPGRADE_AND_RECIPE,
    asis_jdk_other,
    is_jsp_jakarta_note,
    jsp_jakarta_counts,
    no_class_fact,
    packaged_kinds,
    packaged_missing_counts,
    packaging_missing,
    pom_synthesis_counts,
    tr_reason,
)
from . import beanjava as bean_java
from .removed_jars import (
    CLEANUP_PREFIX,
    SCOPE_DIFF_NOTE,
    not_put_back_item_ko,
    record as jar_cleanup,
    removed_jars_ko,
    unused_rows,
    scope_poms,
)
from .i18n import WEBXML_KIND_KO, code_span_parts, tr, tr_line
from .markdown import (
    ABORT_PREFIX,
    ANT_DETAIL_PREFIX,
    ANT_FLAG,
    JAVAX_JARS_TITLE,
    SECRET_TEMPLATE,
    UNREADABLE_PART,
    UPGRADE_GROUP_MAX,
    UPGRADE_ITEMS_FILE,
    _cell,
    _dt,
    _duration,
    _same_change,
    _same_version,
    _to_be,
    adf_lines,
    struts1_lines,
    blocked_rows,
    bundled_jars_lines,
    cost_lines,
    model_cell,
    flag_help,
    framework_lines,
    intake_notice_lines,
    conversion_stages,
    carry_class_state,
    carry_groups,
    carry_left_total,
    carry_recorded,
    carried_counts,
    md_cell_span,
    md_span,
    md_text,
    no_fix_loop,
    javax_api_lines,
    operator_check_lines,
    pom_correction_lines,
    pom_synthesis_lines,
    properties_lines,
    remediation_lines,
    result_label,
    review_summary,
    tidy_why_code,
    tidy_removed_keys,
    tidied_change,
    WEB_CHECK,
    WEB_SAFEGUARD,
    item_line,
    upgrade_groups,
    upgrade_end,
    upgrade_item_parts,
    MORE_KEY,
    NEAR_TEMPLATE,
    made_applications,
    module_made_application,
    row_flag,
    whole_project_made,
    upgrade_kind,
    version_kept,
    versions_differ,
    module_versions,
    version_unknown,
)
from .markdown import upgraded as md_upgraded
from .markdown import normalization_lines
from .markdown import layout_normalized
from .markdown import safeguards_written
from .markdown import NOT_SCANNED as CARRY_NOT_SCANNED
from .markdown import IN_RESULT_KEYS as CARRY_IN_RESULT, REGISTERED_TWICE as CARRY_REGISTERED_TWICE
from .markdown import WITHHELD_NAME as CARRY_WITHHELD
from .markdown import settings_carried, kept_placeholders
from .markdown import resource_paths
from .markdown import (PORT_ASSUMPTIONS_MAX, PORT_LIST_MAX, PORT_TEXT_MAX, not_restored_count, port_counts,
                       port_facts_unread, port_left_groups, port_members, port_recorded, port_rows,
                       port_shown_totals)
from .markdown import carried_class_kinds, fix_loop_ran, llm_text, port_ran
from .markdown import JNDI_STAND_IN as CARRY_JNDI_STAND_IN
from sbmig.loop.convert import FORCED_LINE
from .markdown import conversion_chosen_skipped, conversion_counts, names_top_pom, split_skipped
from .markdown import forced_controllers_left, forced_screen_counts, web_layer_left
from .markdown import DATASOURCE_STAND_INS as CARRY_DATASOURCE_STAND_INS
from sbmig.restructure.pom_charset import HANDOVER_PREFIX as POM_CHARSET_PREFIX
from sbmig.rewrite.failure import FLAG as REWRITE_FAILED, HANDOVER_PREFIX as REWRITE_FAILED_PREFIX

from .result_line import conversion_complete, conversion_only_failed
from .result_line import passed_build_veto, report_build_ok, report_result_line, run_scope
from .libversion import MAX_OUTCOMES_NAMED, Outcome, by_text, library_version, replacement_with_run_version, run_version
from .libversion import same_coordinates

LANG = "ko"
OPEN_ERRORS_MAX = 50                 # 해결하지 못한 오류 표의 최대 줄 수(나머지는 errors.md)
ADVISORY_DOCS_MAX = 3
ADVISORY_FILES_MAX = 5
ITEM_CHARS = 1500                    # 확인해 주세요 한 항목의 최대 길이
STOP_ITEM_LEAD = "**실행 중단**"     # 멈춘 실행의 사유 항목 머리. 멈춘 실행에서는 언제나 첫 항목이다
FIRST_ITEM_KO = "「확인해 주세요」의 첫 항목"   # 안내서 문장이 확인 항목의 첫 항목을 가리키는 말
ORDINAL_KO = {2: "두 번째", 3: "세 번째", 4: "네 번째"}
UP_REASON_BELOW_KO = "올리지 않은 이유는 아래 항목에 있습니다."   # 업그레이드하지 않은 실행의 안내가 이유를 가리키는 말
UP_REASON_FIRST_KO = "올리지 않은 이유는 「확인해 주세요」의 첫 항목에 있습니다."
# 완료 단계가 남은 부분을 바꾸지 않았거나 끝내지 못한 사유. 요청자에게 보여 줄 말이다
WHY_KO = {
    "disabled": "설정에서 이 단계를 꺼 두었습니다",
    "no-llm": "쓸 수 있는 LLM도, 저장해 둔 수정 스크립트도 없었습니다",
    "llm-budget": "이번 실행에 허용된 LLM 호출을 다 썼습니다",
    "max-llm-tries": "설정에서 LLM 요청 횟수를 0으로 두었습니다",
    "stopped": "실행을 멈추라는 요청이 있었습니다",
    "time-budget": "이번 실행에 허용된 시간이 다 되었습니다",
    "scan-incomplete": "남은 부분을 끝까지 찾지 못했습니다",
    "build-failed": "바꾼 뒤 빌드가 실패했습니다",
    "no-improvement": "바꿔 봐도 남은 부분이 줄지 않았습니다",
    "apply-failed": "수정을 적용하지 못했습니다",
    "ignored-file-changed": "자동 수정이 .gitignore가 숨기는 파일을 바꿨는데 그 파일을 되돌리지 못했습니다",
    "held-entry-removed": "자동 수정이 아직 버전을 정하는 `<dependencyManagement>` 항목을 지워서 그 변경을 되돌렸습니다",
}
UNCONFIRMED_LEAD = "빌드로 확인되지 않은 결과"
IGNORED_CHANGED_KO = ("빌드가 성공한 뒤 지원 종료 라이브러리의 남은 부분을 바꾸다가, 프로젝트의 .gitignore가 숨기는 파일이 "
                      "바뀌었는데 그 파일을 원래대로 되돌리지 못했습니다.")
# 값을 확인해야 하는 새 설정 키마다 확인할 내용
VALUE_HINTS_KO = {
    "management.tracing.export.zipkin.endpoint": "Zipkin 서버가 span을 받는 전체 주소(`…/api/v2/spans`)인지 확인해 주세요.",
    "management.zipkin.tracing.endpoint": "Zipkin 서버가 span을 받는 전체 주소(`…/api/v2/spans`)인지 확인해 주세요.",
    "management.tracing.export.enabled": "자동 변환이 `spring.sleuth.enabled`를 이 키로 옮겼습니다. 이 키를 false로 두면 trace를 "
                                         "내보내고 다른 서비스로 전파하는 것만 꺼지고, 추적 자체는 켜진 채로 남습니다. Spring "
                                         "Boot 4.1에는 추적 전체를 한 번에 끄는 키가 없으니, 예전처럼 추적을 완전히 끄려던 "
                                         "설정인지 확인해 주세요.",
    "management.tracing.propagation.type": "Sleuth 설정에서 옮겨 온 값입니다. 새 키는 `W3C`, `B3`(한 헤더), `B3_MULTI`(여러 "
                                           "헤더)를 받으니, 서비스들이 주고받는 헤더 방식과 맞는지 확인해 주세요.",
}
# 자동 변환이 옮기지 않은 옛 설정 키마다 담당 팀이 할 일. 새 키가 받는 값은 Spring Boot 4.1 jar의 enum에서 읽었다
SETTING_HINTS_KO = {
    "spring.zipkin.encoding": "새 키 `management.tracing.export.zipkin.encoding`은 `JSON`과 `PROTO3`만 받습니다(`THRIFT`는 "
                              "없습니다). 값이 그중 하나면 새 키로 옮기고, `THRIFT`였다면 Zipkin 서버가 받는 형식을 고른 뒤 "
                              "옮겨 주세요",
    "spring.sleuth.propagation.type": "새 키 `management.tracing.propagation.type`의 값은 `W3C`, `B3`(한 헤더), "
                                      "`B3_MULTI`(여러 헤더)입니다. 지금 시스템들이 주고받는 헤더 방식에 맞는 값을 골라 "
                                      "새 키에 적어 주세요",
}
LEFTOVERS_MAX = 8                    # 권고 항목의 남은 부분 줄에 쓰는 흔적 수. 넘치면 개수만 붙인다
# 완료 단계의 사용 규칙(knowledge/libraries/completion.yml)마다 남은 흔적을 설명하는 말
LEFTOVER_RULES_KO = {
    "hystrix.fallback-throwable": "fallback 메서드에 마지막 `Throwable` 파라미터가 없습니다(Resilience4j가 찾지 못합니다)",
    "hystrix.aspect-starter": "Resilience4j 애너테이션을 쓰지만 모듈에 `spring-boot-starter-aspectj`가 없습니다(애너테이션이 동작하지 않습니다)",
    "sleuth.tracing-bridge": "추적 설정은 있지만 추적을 켜는 의존성이 없습니다. "
                             "`org.springframework.boot:spring-boot-starter-zipkin` 또는 "
                             "`org.springframework.boot:spring-boot-micrometer-tracing-brave`를 넣기 전까지는 추적하지 않습니다",
    "springfox.springdoc-ui-missing": "Springfox는 지웠지만 지금은 API 문서를 제공하는 라이브러리가 없습니다. springdoc 스타터"
                                      "(`org.springdoc:springdoc-openapi-starter-webmvc-ui`, WebFlux 모듈은 "
                                      "`springdoc-openapi-starter-webflux-ui`)를 넣어 주세요",
    "springfox.springdoc-dependency": "springdoc 클래스(`org.springdoc`)를 쓰지만 모듈에 springdoc 의존성이 없습니다",
    "springfox.openapi-annotations-dependency": "OpenAPI 3 애너테이션(`io.swagger.v3.oas`)을 쓰지만 모듈에 springdoc 의존성도 "
                                                "`io.swagger.core.v3:swagger-annotations`도 없습니다",
}

# 버전 변경 줄의 이유 코드(handover.REASON_*)를 비고 칸의 문장으로 바꾼다
REASON_KO = {
    REASON_CARRIED: "새 부모 pom에 버전이 없어 기존 버전을 유지",
    REASON_PARENT: "부모 pom 교체",
    REASON_OPTIONAL: "사내 선택 아티팩트 버전 맞춤",
    REASON_MANDATORY: "사내 필수",
    REASON_BOOT_BOM_PIN: "새 부모 pom에 버전이 없어 Spring Boot BOM의 버전을 지정",
    REASON_BOOT: "Spring Boot 4 전환",
    REASON_OTHER: "OpenRewrite 레시피 또는 빌드 오류 수정",
    REASON_RECIPE: "OpenRewrite 레시피",
    REASON_UPGRADE: "프레임워크 업그레이드",
    REASON_UPGRADE_AND_OTHER: "프레임워크 업그레이드와 OpenRewrite 레시피 또는 빌드 오류 수정",
    REASON_UPGRADE_AND_RECIPE: "프레임워크 업그레이드와 OpenRewrite 레시피",
    REASON_RECIPE_OR_UPGRADE: "OpenRewrite 레시피 또는 프레임워크 업그레이드(위의 업그레이드 절 참고)",
}
_TRIGGER_RE = re.compile(r"^optional \(trigger: (?P<m>.*)\)$")
KIND_KO = {"dependency": "의존성", "plugin": "플러그인", "bom": "BOM", "property": "프로퍼티", "parent": "부모 pom"}

# 계획 단계 id를 실행 정보에 쓸 이름으로 바꾼다(MSA 서비스 접미어 @svc는 떼고 찾는다)
STEP_KO = {
    "transform.rewrite": "OpenRewrite 변환",
    "transform.compile": "변환 뒤 컴파일 확인",
    "transform.jsp_jakarta": "JSP javax → jakarta 변환",
    "transform.framework_upgrade": "프레임워크 업그레이드",
    "restructure.apply": "구조 재구성",
    "restructure.msa_pom": "서비스별 pom 정리",
    "restructure.pom_only": "pom 정리",
    "restructure.boot_pom": "Spring Boot 프로젝트 pom 정리",
    "restructure.review": "구조 점검",
    "verify.build": "최종 빌드",
}
# OpenRewrite 레시피 id의 마지막 이름을 사람이 읽는 말로 바꾼다
_RECIPE_WORDS = (
    (re.compile(r"^UpgradeToJava(\d+)$"), lambda m: f"Java {m.group(1)}"),
    (re.compile(r"^JavaxMigrationToJakarta$"), lambda m: "javax → jakarta"),
    (re.compile(r"^UpgradeSpringFramework_(\d+)_\d+$"), lambda m: f"Spring Framework {m.group(1)}"),
    (re.compile(r"^UpgradeSpringSecurity_(\d+)_\d+$"), lambda m: f"Spring Security {m.group(1)}"),
    (re.compile(r"^UpgradeSpringBoot_(\d+)_\d+$"), lambda m: f"Spring Boot {m.group(1)}"),
    (re.compile(r"^SpringBootProperties_(\d+)_(\d+)$"), lambda m: f"Spring Boot {m.group(1)}.{m.group(2)} 설정 키"),
    (re.compile(r"^SpringBatch\d+To(\d+)Migration$"), lambda m: f"Spring Batch {m.group(1)}"),
)
_RESTRUCTURE_INTO_RE = re.compile(r"^restructure into (?P<mods>.+?) with ")

# 인수인계 할 일 목록의 영어 줄 가운데 안내서가 다른 곳에서 이미 보여 주거나 한국어로 새로 쓰는 줄
_BLOCKED_PTR = re.compile(r"^(\d+) cluster\(s\) blocked — see Blocked$")
_UNRESOLVED_PTR = re.compile(r"^(\d+) unresolved error\(s\) — see Error list$")
# 수정 루프 없이 빌드가 실패한 프레임워크 프로젝트의 인수인계 줄(sbmig.analyze.framework.no_fix_loop_followup)
# 프레임워크를 업그레이드한 실행의 줄은 앞에 upgraded가 붙고 upgrade.fix_loop를 든다
_NO_FIX_PTR = re.compile(r"^(?:upgraded )?framework project: build errors are not fixed automatically "
                         r"\((?:framework|upgrade)\.fix_loop: false\) — (\d+) error\(s\) remain (?:after |in the build)")
NO_FIX_TITLE = "변환 뒤 남은 빌드 오류"
NO_FIX_TITLE_UNCONVERTED = "남은 빌드 오류"     # 자동 변환이 실행되지 않은 실행의 같은 절


def _no_fix_title(r: RunReport) -> str:
    """수정 루프 없이 남은 빌드 오류 절의 제목을 반환한다. 자동 변환이 실행되지 않았으면 「변환 뒤」를 쓰지 않는다."""
    from .markdown import conversion_ran
    return NO_FIX_TITLE if conversion_ran(r) else NO_FIX_TITLE_UNCONVERTED
_JAVAX_PTR = re.compile(r"^(\d+) javax API jar\(s\) still on the classpath — see that section$")
_OPERATOR_PTR = re.compile(r"^operator checks: (\d+) major upgrade\(s\) — see \"Operator checks\" above$")
_CAP_LINE = re.compile(r"^… and \d+ more — see Manual follow-ups / Blocked / Error list$")
_REVIEW_MORE = re.compile(r"^… and (\d+) more structure review issue\(s\) — see Structure review$")
_CARRIED_LINE = re.compile(r"^(?P<key>\S+) pinned at \S+ — the new parent/Boot BOM no longer manages it: confirm the "
                           r"version or replace$")
_CARRIED_SUMMARY = re.compile(r"^\d+ dependencies are pinned at their as-is versions because the new parent / ")

OUTPUT_KO = (("zip", "결과 ZIP"), ("diff", "전체 변경"), ("errors_md", "오류별 상세 기록"), ("errors", "오류별 상세 기록"),
             ("logs", "로그"), ("journal", "실행 기록"), ("report_json", "보고서 데이터"), ("plan", "계획"),
             ("profile", "분석 결과"), ("effective_depmgmt", "변경 전 dependencyManagement"),
             ("project_dir", "변환한 프로젝트"))


# ------------------------------------------------------------------------------------------------------ 보조 함수
def _code(text: object) -> str:
    """식별자 하나를 백틱으로 감싼다. 값 안의 백틱은 지운다."""
    return f"`{str(text).replace('`', '')}`"


def _norm(text: object) -> str:
    return " ".join(str(text or "").split()).lower()


def _aborted(r: RunReport) -> bool:
    """실행이 중간에 멈췄으면 True를 반환한다."""
    flags = list(r.flags or [])
    return "aborted" in flags or any(f.startswith("aborted:") for f in flags) \
        or any(str(m).startswith(ABORT_PREFIX) for m in r.manual_followups or [])


def _build_failed(r: RunReport) -> bool:
    """중단되지 않은 실행인데 최종 빌드가 통과하지 못했으면 True를 반환한다.
    보고서에 ``build_passed``가 있으면 그 값을 따른다. 없는 예전 보고서는 최종 빌드 결과를 본다.

    `build_passed` is the fact the `build=` token reads, so the guide never calls a build failed that the
    token calls ok. Contract: docs/INTERFACES.md "v2.1z-cp"."""
    if _aborted(r) or r.success:
        return False
    if isinstance(r.build_passed, bool):
        return not r.build_passed
    return r.final_build is None or not r.final_build.ok


def _converted_not_built(r: RunReport) -> bool:
    """사내 프레임워크 실행이 변환은 마쳤지만 최종 빌드가 통과하지 않았으면 True를 반환한다.
    이런 실행은 결과 칸과 안내 문장에서 변환 완료로 쓴다.

    `conversion_complete` plus not `success` and not `_aborted` (which also reads the abort hand-over line).
    Contract: docs/INTERFACES.md "v2.1z-ck"."""
    return not r.success and not _aborted(r) and conversion_complete(r)


def _converted_what(r: RunReport) -> str:
    """프레임워크 실행에서 한 변환을 가리킬 말을 반환한다. 업그레이드한 실행이면 업그레이드도 넣는다."""
    return "프레임워크 업그레이드와 JDK 21, Jakarta 변환" if upgraded(r) else "JDK 21과 Jakarta 변환"


def _ant_refused(r: RunReport) -> bool:
    return bool(intake_notice_lines(r, LANG))


def _fw_who(r: RunReport) -> str:
    """보고서에서 프레임워크 프로젝트를 가리킬 말을 만든다. 이름이 없으면 "사내 프레임워크 프로젝트"를 반환한다."""
    name = str(getattr(getattr(getattr(r, "profile", None), "framework", None), "name", "") or "").strip()
    return f"{name} 프레임워크 프로젝트" if name else "사내 프레임워크 프로젝트"


def _rel(path: str, r: RunReport) -> str:
    """실행 디렉토리 아래 경로를 상대 경로로 바꾼다."""
    p = str(path or "").replace("\\", "/")
    base = str((r.outputs or {}).get("run_dir") or "").replace("\\", "/").rstrip("/")
    if base and p.startswith(base + "/"):
        return p[len(base) + 1:]
    return p


def _promote(lines: list[str]) -> list[str]:
    """특수 절의 첫 ``###`` 제목을 ``##``로 올린다. 안내서에서는 독립된 절이기 때문이다."""
    out = list(lines)
    for i, ln in enumerate(out):
        if ln.startswith("### "):
            out[i] = "## " + ln[4:]
            break
        if ln.strip():
            break
    return out


def _fence(text: str) -> str:
    """diff를 감쌀 펜스를 고른다. 본문에 백틱 세 개 이상이 있으면 그보다 하나 긴 펜스를 쓴다."""
    longest = max((len(m.group(0)) for m in re.finditer(r"`{3,}", text or "")), default=0)
    return "`" * max(3, longest + 1)


# ------------------------------------------------------------------------------------------------------- 머리 표
def _to_be_ko(r: RunReport) -> Optional[str]:
    """머리 표의 전환 후 칸을 만든다. 인수인계 데이터가 없으면 None을 반환한다."""
    if _to_be(r) is None:
        return None
    h = r.handover
    parts = []
    if h.java_after:
        parts.append(f"Java {h.java_after}")
    if h.spring_boot_after:
        parts.append(f"Spring Boot {h.spring_boot_after}")
    if h.parent_after:
        parts.append(f"부모 pom {_parents(h.parent_after)}")
    return ", ".join(parts)


def _parents(value: Optional[str]) -> str:
    """``g:a:v, g:a:v`` 형태의 부모 pom 값을 좌표마다 백틱으로 감싼다."""
    items = [x.strip() for x in str(value or "").split(",") if x.strip()]
    return ", ".join(_code(_cell(x, 200)) for x in items) or "없음"


def head_lines(r: RunReport) -> list[str]:
    """제목 아래 머리 표를 만든다. 결과, SBMIG-RESULT, 전환 후, 실행 ID, 시작 / 종료, 플래그 순이다."""
    if _aborted(r) and r.final_build is None:
        result = "❌ 실행 중단 (빌드까지 진행하지 못했습니다)"
    elif _aborted(r):
        # 빌드를 한 뒤에 멈춘 실행은 멈췄다는 사실과 마지막 빌드 결과를 함께 쓴다
        result = f"❌ 실행 중단 ({_last_build_ko(r)})"
    elif _converted_not_built(r) or passed_build_veto(r):
        # 결과 칸에 이미 빌드 이야기가 괄호로 들어 있다. 최종 빌드 괄호는 덧붙이지 않는다
        result = result_label(r, LANG)
    else:
        result = f"{result_label(r, LANG)} (최종 `mvn clean package`)"
    L = ["| | |", "|---|---|", f"| **결과** | {result} |",
         f"| SBMIG-RESULT | `{report_result_line(r)}` |"]
    to_be = _to_be_ko(r)
    if to_be:
        L.append(f"| 전환 후 | {to_be} |")
    L.append(f"| 실행 ID | `{r.run_id}` |")
    L.append(f"| 시작 / 종료 | {_dt(r.started_at)} / {_dt(r.finished_at)} ({_duration(r, LANG)}) |")
    if r.flags:
        L.append(f"| 플래그 | {', '.join(_code(f) for f in r.flags)} |")
    L.append("")
    return L


def _last_build_ko(r: RunReport) -> str:
    """중단된 실행의 제목과 첫 문단에 넣을, 마지막 빌드가 통과했는지를 말하는 문장을 만든다.
    빈 문자열이면 최종 빌드 기록이 없는 실행이다.

    Only for an aborted run, whose head (「실행 중단」) and lead (「끝까지 진행하지 못했습니다」) already say that the
    run stopped; `build=FAIL` of such a run comes from the stop, so the sentence names the last build itself."""
    if r.final_build is None:
        return ""
    # 중단된 실행의 머리와 첫 문장에서만 쓴다. 둘 다 이미 실행이 멈췄다고 말하므로 빌드 자체의 결과만 쓴다
    return "마지막 빌드는 통과했습니다" if r.final_build.ok else "마지막 빌드는 통과하지 않았습니다"


def purpose_lines(r: RunReport) -> list[str]:
    """머리 표 아래 안내 문장을 만든다. 빌드가 실패했으면 그 사실과 먼저 볼 절을 앞에 쓴다."""
    if _aborted(r):
        last = (f" {_last_build_ko(r)}." if r.final_build is not None else "")
        if r.final_build is not None and r.final_build.log_path:
            last += " 마지막 빌드 로그는 「참고」에 있습니다."
        return ["이번 실행은 끝까지 진행하지 못했습니다. 멈춘 이유와 다시 실행하기 전에 확인하실 사항을 아래에 적었습니다."
                + last, ""]
    L: list[str] = []
    if conversion_only_failed(r):
        # 변환만 하는 실행은 변환이 전부다. 그래서 빌드 결과와 상관없이 변환 실패를 먼저 쓰고 끝낸다
        built = report_build_ok(r)
        head = ("빌드는 통과했지만 JDK 21과 Jakarta 자동 변환이 실패해 아무것도 변환되지 않았습니다. 그래서 이번 실행은 "
                "성공이 아닙니다." if built else
                "JDK 21과 Jakarta 자동 변환이 실패해 아무것도 변환되지 않았고, 변환하지 않은 코드로 실행한 빌드도 "
                "통과하지 않았습니다.")
        L += [f"{head} 결과 파일의 코드는 변환 전과 같습니다. 실패 원인은 「확인해 주세요」의 첫 항목에 적었습니다. "
              "원인을 해결한 뒤 다시 실행해 주세요.", ""]
        return L + ["이 문서는 마이그레이션을 요청하신 담당자께 드리는 안내입니다. 무엇을 바꿨는지, 전환 후 무엇을 확인하셔야 "
                    "하는지 순서대로 적었습니다.", ""]
    if REWRITE_FAILED in (r.flags or []):
        L += ["자동 변환(OpenRewrite)이 실패해 Java 21, Jakarta, Spring 버전 변환 레시피가 적용되지 않았습니다. 그 뒤의 구조 "
              "정리와 빌드 오류 수정은 진행했지만, 레시피가 바꿨어야 할 코드는 바뀌지 않았을 수 있습니다. 실패 원인은 "
              "「확인해 주세요」의 첫 항목에 적었습니다.", ""]
    if r.final_build is None and ("dry-run" in (r.flags or []) or any(str(f).startswith("stopped-after-")
                                                                      for f in r.flags or [])):
        # 빌드가 없었던 실행이다. 남은 오류나 빌드 로그를 말하지 않고 어디서 멈췄는지만 쓴다
        head = ("이번 실행은 dry run이라 무엇을 할지만 정하고 프로젝트를 바꾸거나 빌드하지 않았습니다."
                if "dry-run" in (r.flags or []) else "이번 실행은 설정에 따라 빌드 전 단계에서 멈췄습니다. 빌드는 하지 않았습니다.")
        return L + [head, "", "이 문서는 마이그레이션을 요청하신 담당자께 드리는 안내입니다. 무엇을 바꿨는지, 전환 후 무엇을 "
                              "확인하셔야 하는지 순서대로 적었습니다.", ""]
    if _converted_not_built(r):
        # 프레임워크 프로젝트는 변환이 이번 작업의 전부다. 그래서 변환을 마쳤다는 말을 먼저 쓰고 빌드 이야기를 잇는다
        head = (f"프레임워크 업그레이드와 JDK 21, Jakarta 변환을 마쳤습니다. {_fw_who(r)}는 여기까지가 이번 작업의 "
                "범위입니다." if upgraded(r) else
                f"JDK 21과 Jakarta 변환을 마쳤습니다. {_fw_who(r)}는 변환까지가 이번 작업의 범위입니다.")
        if no_fix_loop(r):
            rest = (f"남은 오류를 아래 「{_no_fix_title(r)}」에 정리했습니다." if open_errors(r)
                    else "「참고」의 마지막 빌드 로그를 봐 주세요.")
            L += [f"{head} 변환 뒤 빌드는 통과하지 않았고 빌드 오류는 자동으로 고치지 않았습니다. {rest} 프로젝트 "
                  "담당자와 프레임워크 담당자가 고쳐 주셔야 합니다.", ""]
            return L + ["이 문서는 마이그레이션을 요청하신 담당자께 드리는 안내입니다. 무엇을 바꿨는지, 전환 후 무엇을 확인하셔야 "
                        "하는지 순서대로 적었습니다.", ""]
        tried = any(pr.attempts for pr in r.phases or [])
        build = ("빌드 오류를 자동으로 고쳐 보았지만 최종 빌드는 아직 통과하지 않습니다." if tried
                 else "변환 뒤 빌드는 아직 통과하지 않습니다.")
        L += [f"{head} {build} {_where_first(r)} 남은 오류는 프로젝트 담당자와 프레임워크 담당자가 고쳐 주셔야 합니다.", ""]
        return L + ["이 문서는 마이그레이션을 요청하신 담당자께 드리는 안내입니다. 무엇을 어떻게 바꿨는지, 전환 후 무엇을 "
                    "확인하셔야 하는지 순서대로 적었습니다.", ""]
    if _build_failed(r) and no_fix_loop(r):
        # 고치려고 한 것이 없다. 그래서 남은 오류를 정리했다는 것과 고칠 사람만 쓴다
        from .markdown import conversion_ran
        rest = (f"남은 오류를 아래 「{_no_fix_title(r)}」에 정리했습니다." if open_errors(r)
                else "「참고」의 마지막 빌드 로그를 봐 주세요.")
        # 자동 변환이 실행되지 않았으면 변환 뒤라고 쓰지 않고 빌드만 말한다
        lead = (f"{_converted_what(r)} 뒤 빌드가 통과하지 않았습니다." if conversion_ran(r) else
                "빌드가 통과하지 않았습니다. 이번 실행에서는 자동 변환이 실행되지 않았습니다.")
        L += [f"{lead} {_fw_who(r)}라 빌드 오류는 자동으로 고치지 않았고, "
              f"{rest} 프로젝트 담당자와 프레임워크 담당자가 고쳐 주셔야 합니다.", ""]
        return L + ["이 문서는 마이그레이션을 요청하신 담당자께 드리는 안내입니다. 무엇을 바꿨는지, 전환 후 무엇을 확인하셔야 "
                    "하는지 순서대로 적었습니다.", ""]
    if _build_failed(r):
        L += [f"최종 빌드가 아직 통과하지 않습니다. {_where_first(r)}", ""]
    return L + ["이 문서는 마이그레이션을 요청하신 담당자께 드리는 안내입니다. 무엇을 어떻게 바꿨는지, 전환 후 무엇을 "
                "확인하셔야 하는지 순서대로 적었습니다.", ""]


def _where_first(r: RunReport) -> str:
    """빌드가 실패한 실행에서 먼저 볼 절을 가리키는 문장을 만든다. 가리킬 절이 없으면 마지막 빌드 로그를 가리킨다."""
    where = [x for x, has in (("「해결하지 못한 오류」", bool(open_errors(r))), ("「진행하지 않은 항목」", bool(r.blocked)))
             if has]
    if not where:
        return "「참고」의 마지막 빌드 로그를 먼저 봐 주세요."
    obj = "을" if where[-1].endswith("항목」") else "를"
    return f"아래 {'와 '.join(where)}{obj} 먼저 봐 주세요."


# ------------------------------------------------------------------------------------------------- 사내 규정 전환
CONVERT_CHECK_TITLE = "직접 확인해 주세요"     # 전환 절 안의 확인 항목 소제목
CONVERT_GROUP_MAX = 20                        # 확인 항목 묶음마다 보여 줄 최대 항목 수
CONVERT_LIST_MAX = 20                         # 노출하지 않은 주소, 읽지 않은 파일, 남은 오류의 최대 줄 수
CONVERT_QUEUE_FILE = "convert/queue.json"     # 실행 폴더 안의 전체 확인 항목 파일

# 전환 결과의 개수 키와 표에 쓸 이름. 이 순서대로 보여 준다
PLACED_TITLE_KO = "둘 곳을 짐작해 정한 파일"   # markdown.PLACED_TITLE의 한국어 제목
CONVERT_COUNTS_KO = (("services", "서비스"), ("mappers", "SQL 묶음(mapper)"), ("statements", "SQL 문"),
                     ("java_files", "생성한 Java 파일"), ("jsp", "화면(JSP)"), ("static", "정적 파일"),
                     ("js_rewritten", "주소를 바꾼 스크립트"), ("pages", "새로 만든 화면 컨트롤러"))
DB_VENDOR_KO = {"oracle": "Oracle", "mysql": "MySQL", "mariadb": "MariaDB", "postgresql": "PostgreSQL",
                "sqlserver": "SQL Server", "tibero": "Tibero", "h2": "H2"}
# DB 연결 정보를 찾지 못한 이유(DatasourceInfo.reason)를 문장으로 바꾼다
DB_MISSING_KO = {
    "not_found": "원본 설정 파일에서 DB 연결 정보를 찾지 못했습니다.",
    "jndi": "원본은 서버에 등록한 JNDI 이름으로 DB에 연결합니다. 그 이름은 `application.yml`로 옮길 수 없습니다.",
    "unknown_vendor": "DB 주소와 드라이버 이름으로는 어떤 DB인지 알 수 없었습니다.",
    "unresolved": "DB 주소에 프로젝트의 properties 파일에 없는 값(`${…}`)이 남아 있습니다.",
}
# 확인 항목 묶음. (키, 제목, 무슨 뜻이고 무엇을 하면 되는지 한 문장). 이 순서대로 보여 준다
CONVERT_GROUPS = (
    ("DATASOURCE", "DB 연결 설정",
     "원본 설정에서 DB 연결 정보를 읽지 못해 `application.yml`에 DB 연결 설정을 넣지 않았으니, 애플리케이션을 시작하기 "
     "전에 `spring.datasource` 값을 직접 넣어 주세요."),
    ("DATASOURCE_PASSWORD", "DB 비밀번호",
     "원본 설정 파일에 적혀 있던 DB 비밀번호는 결과에 옮기지 않았으니, 실행 환경에서 `SPRING_DATASOURCE_PASSWORD` 환경 "
     "변수로 넣어 주세요."),
    ("DATASOURCE_DRIVER", "JDBC 드라이버",
     "이 DB의 JDBC 드라이버 좌표가 전환 설정(`convert.jdbc_drivers`)에 없어 드라이버 의존성을 넣지 않았으니, boot 모듈의 "
     "pom.xml에 드라이버를 추가해 주세요."),
    ("STUB_SPRING_LOGIC", "빈 구현으로 남긴 서비스",
     "router는 있지만 SQL 문으로 이어지는 기능이 하나도 없어 모든 메서드를 빈 구현(호출하면 오류가 납니다)으로 만들었으니, "
     "원본 서비스의 동작을 보고 직접 구현해 주세요."),
    ("java_only", "Java 코드로만 동작하는 기능",
     "DB를 쓰지 않고 Java 코드로만 동작하는 activity라 옮기지 못하고 빈 구현으로 남겼으니, 원본 클래스의 코드를 보고 직접 "
     "옮겨 주세요."),
    ("2b", "SQL 문을 알 수 없는 DB 기능",
     "원본 클래스가 DB를 쓰지만 어떤 SQL 문을 실행하는지 알 수 없어 빈 구현으로 남겼으니, 원본 클래스를 보고 실행할 SQL 문을 "
     "직접 연결해 주세요."),
    ("3", "원본 클래스를 확인하지 못한 기능",
     "activity의 클래스 소스를 프로젝트에서 찾지 못했거나 여러 SQL 묶음을 써서 하나로 정할 수 없어 빈 구현으로 남겼으니, "
     "원본 클래스를 확인하고 직접 구현해 주세요."),
    ("AMBIGUOUS_SQL_KEY", "어느 SQL 문인지 정할 수 없는 기능",
     "이 기능의 SQL 키(sql-key)를 SQL 파일 둘 이상이 정의하고 있어 SQL 문을 연결하지 않았으니(호출하면 오류가 납니다), "
     "어느 SQL 문을 쓸지 정해 직접 연결해 주세요."),
    ("NO_SQL_KEY", "SQL 키가 없는 DB 기능",
     "프레임워크의 DB activity인데 실행할 SQL 문을 적어 두지 않아 SQL 문을 연결하지 않았으니(호출하면 오류가 납니다), 원본 "
     "서비스 정의를 보고 SQL 문을 직접 연결해 주세요."),
    ("UNKNOWN_SQL_KEY", "SQL 문을 찾지 못한 기능",
     "이 기능의 SQL 키(sql-key)에 해당하는 SQL 문이 어느 SQL 파일과 mapper에도 없어 SQL 문을 연결하지 않았으니(호출하면 "
     "오류가 납니다), SQL 키가 맞는지 확인하고 SQL 문을 직접 연결해 주세요."),
    ("external", "외부 시스템 호출",
     "외부 시스템을 호출하는 activity라 옮기지 않고 빈 구현으로 남겼으니, 호출 방식을 정해 직접 구현해 주세요."),
    ("CUSTOM_ACTIVITY", "프로젝트에서 만든 activity 클래스",
     "프로젝트가 직접 만든 activity 클래스를 SQL 문 호출 하나로 바꿨으니, 원래 클래스에 있던 파라미터 처리, 반복, 검증이 "
     "빠지지 않았는지 확인해 주세요."),
    ("BEAN_DIALECT", "전환하지 않은 서비스 XML",
     "bean 형식으로 쓴 서비스 XML은 자동으로 전환하지 않았으니, 이 서비스의 기능을 직접 옮겨 주세요."),
    ("ENDPOINT_DUPLICATE", "주소가 겹쳐 만들지 않은 기능",
     "같은 컨트롤러에 같은 주소와 HTTP 메서드가 이미 있어 이 기능에는 주소를 만들지 않았으니, 화면에서 이 기능을 쓰는지 "
     "확인하고 필요하면 주소를 직접 추가해 주세요."),
    ("ENDPOINT_VERB", "지원하지 않는 HTTP 메서드",
     "GET, POST, PUT, PATCH, DELETE가 아닌 HTTP 메서드라 주소를 만들지 않았으니, 원본에서 어떻게 호출했는지 확인하고 주소를 "
     "직접 추가해 주세요."),
    ("AJAX_NO_CONTROLLER", "받는 컨트롤러가 없는 화면 호출",
     "화면의 ajax 호출 주소는 바꿨지만 그 주소를 받는 컨트롤러가 없으니(서비스를 전환하지 않았거나, router가 없거나, "
     "대소문자가 다릅니다), 호출하는 서비스 이름을 확인해 주세요."),
    ("AJAX_UNMATCHED", "주소를 바꾸지 못한 스크립트",
     "화면 스크립트의 ajax 호출을 새 주소로 바꾸지 못해 파일을 원래대로 두었으니, 이 파일의 호출 주소를 `/api/<서비스>/<기능>` "
     "형식으로 직접 바꿔 주세요."),
    ("JSP_PATH", "경로를 고치지 못한 JSP",
     "JSP가 가리키는 파일 가운데 복사하지 않은 파일이 있어 그 경로는 바꾸지 못했으니, 그 파일이 필요한지 확인하고 경로를 "
     "고쳐 주세요."),
    ("FRONTEND_MISSING", "복사되지 않은 화면 파일",
     "원본에 있던 화면 파일(JSP, JS, CSS)이 결과 프로젝트에 없으니, 복사되지 않은 이유를 확인하고 필요하면 직접 넣어 주세요."),
    ("risk", "직접 검토가 필요한 클래스",
     "리플렉션, 스레드, 배치 처리처럼 자동 전환이 다루지 않는 코드를 쓰는 클래스이니, 이 기능을 결과 프로젝트에서 어떻게 "
     "옮길지 정해 주세요."),
    ("MAVEN_BUILD", "생성한 프로젝트의 빌드 오류",
     "생성한 프로젝트를 빌드하다 오류가 났으니, 빌드 로그에서 원인을 확인해 주세요."),
    ("other", "그 밖의 확인 항목",
     "위 종류에 들지 않는 항목이니, 항목마다 적힌 내용을 보고 확인해 주세요."),
)
_KNOWN_TAGS = {k for k, _, _ in CONVERT_GROUPS} - {"external", "risk", "other"}
# 원본의 Bean 설정 파일이나 properties 파일을 옮긴 실행의 DB 비밀번호 묶음 문장. 옮긴 파일에 비밀번호가 남아 있을 수 있다
# application.yml에 DB 연결을 넣지 못해 원본의 데이터 소스 정의를 그대로 옮긴 실행의 DB 연결 묶음 문장
DATASOURCE_KEPT_KO = ("원본 설정에서 DB 연결 정보를 읽지 못해 `application.yml`에 DB 연결 설정을 넣지 않았습니다. 대신 원본의 "
                      "데이터 소스 정의를 그대로 옮겼으니, 위 DB 연결 문단을 보고 그 정의가 쓰는 값을 넣어 주세요.")
# 옮긴 데이터 소스 정의가 `${…}`로 받는 값에 임시 값을 넣은 실행의 문장. 임시 값이 서버 파일보다 먼저 적용된다
KEPT_PLACEHOLDERS_KO = ("이 정의가 `${…}`로 받는 값 가운데 프로젝트 파일에 없는 값은 `application.properties`에 임시 값 "
                        "`__SET_ME__`로 들어 있습니다. 키는 아래 「실행 전에 설정할 프로퍼티」에 있습니다. 이 임시 값은 서버에 둔 "
                        "properties 파일보다 먼저 적용되므로 서버 파일만으로는 DB에 연결되지 않습니다. 실제 값을 환경 변수나 "
                        "`-D` 옵션으로 넣거나, 서버 파일의 값을 쓰려면 `application.properties`에서 그 줄을 지워 주세요.")
# 원본 라이브러리를 옮긴 실행에서 DB 연결 설정이 없을 때의 두 경우
DB_TWO_CASES_KO = ("DB 연결 설정이 없으면 애플리케이션은 시작하지 않습니다. 다만 옮긴 라이브러리에 내장 DB(H2, HSQLDB, "
                   "Derby)가 있으면 빈 내장 DB로 시작하고, 첫 조회에서 오류가 납니다. 어느 쪽이든 `spring.datasource` "
                   "값을 직접 넣어 주세요.")
# 데이터 소스 Bean을 대신한 행이 있을 때. 프로젝트의 데이터 소스 클래스로 만든 Bean이 남으면 시작이 멈춘다
OWN_DATASOURCE_KO = ("옮긴 Bean 설정 파일에 프로젝트가 직접 만든 데이터 소스 클래스(예: 여러 DB 가운데 하나를 고르는 라우팅 "
                     "데이터 소스)로 만든 Bean이 남아 있으면, Spring Boot는 `spring.datasource`로 데이터 소스를 만들지 "
                     "않습니다. 그러면 `dataSource` Bean이 없다는 오류로 시작이 멈춥니다. 이때는 그 Bean이 감싸던 데이터 "
                     "소스를 프로젝트에 직접 정의하거나, 하나만 감쌌다면 감싸는 Bean을 지워 주세요.")
# 대신 쓰는 설정이 spring.datasource인 행. 서버의 JNDI에서 데이터 소스를 찾던 Bean이다
JNDI_REPLACED_KO = ("이 가운데 대신 쓰는 설정이 `spring.datasource`인 Bean은 서버의 JNDI에서 데이터 소스를 찾던 정의입니다. "
                    "결과 프로젝트가 실행되는 내장 Tomcat에는 JNDI가 없어 옮기지 않았습니다. 위 DB 연결 문단대로 "
                    "`spring.datasource` 값을 넣어 주세요. JNDI가 있는 서버에서 실행한다면 `spring.datasource.jndi-name`에 "
                    "원래 JNDI 이름을 넣으면 됩니다.")
DATASOURCE_PASSWORD_CARRIED_KO = ("DB 비밀번호는 `application.yml`에 넣지 않았으니, 실행 환경에서 "
                                  "`SPRING_DATASOURCE_PASSWORD` 환경 변수로 넣어 주세요.")
_TAG_RE = re.compile(r"^\[(?P<tag>[^\]\s]+)\]")
_DUPLICATE_ERROR_RE = re.compile(r": claimed by | differ only in case: ")
_UNEXPOSED_RE = re.compile(r"^(?P<addr>.+?)\s+\((?P<who>[^()]+)\)$")


def conversion_group(reason: str) -> tuple[str, str]:
    """확인 항목의 이유 문장으로 묶음 키를 정해 (키, 외부 호출 분류 이름)을 반환한다.
    대괄호 꼬리표가 알려진 것이 아니면 외부 호출로 본다. 어느 모양에도 맞지 않으면 ``other``다."""
    text = str(reason or "").strip()
    m = _TAG_RE.match(text)
    if m:
        tag = m.group("tag")
        return (tag, "") if tag in _KNOWN_TAGS else ("external", tag)
    if text.startswith("risk_score>="):
        return "risk", ""
    for key in ("FRONTEND_MISSING", "MAVEN_BUILD"):
        if text.startswith(key):
            return key, ""
    return "other", ""


def converted(r: RunReport) -> bool:
    """사내 프레임워크 프로젝트를 새로 만든 Spring Boot 프로젝트로 전환한 실행이면 True를 반환한다.
    안내서가 이때만 전환 절을 넣는다."""
    c = getattr(r, "conversion", None)
    return c is not None and bool(getattr(c, "converted", False))


def _conv_title(r: RunReport) -> str:
    """전환 절의 제목을 만든다. 「확인해 주세요」의 항목도 이 제목으로 절을 가리킨다. 프레임워크 이름을 모르면 이름 없이 쓴다."""
    name = md_text(r.conversion.framework, 80) if str(r.conversion.framework or "").strip() else ""
    who = f"{name} 프레임워크 프로젝트" if name else "사내 프레임워크 프로젝트"
    return f"{who}를 사내 규정으로 전환했습니다"


def _more(n: int) -> str:
    return f"- 외 {n}건"


def _db_lines(ds: str, files_carried: bool = False, kept: Optional[dict] = None,
              placeholders: bool = False, libs_carried: bool = False) -> list[str]:
    """DB 연결 정보를 찾았는지와 할 일을 한 문단으로 만든다.
    원본의 Bean 설정 파일이나 properties 파일을 옮겼으면 비밀번호가 그 파일에 남아 있을 수 있어 문장이 달라진다.
    ``application.yml``에 넣지 못해 원본의 데이터 소스 정의를 그대로 옮겼으면(``kept``) 그 정의로 연결한다고 쓴다."""
    ds = str(ds or "").strip()
    kept = kept if isinstance(kept, dict) else {}
    if kept and not ds.startswith("configured:"):
        return [_kept_db_line(ds, kept, placeholders), ""]
    if not ds:
        return []
    if ds.startswith("configured:"):
        vendor = ds.split(":", 1)[1]
        name = DB_VENDOR_KO.get(vendor.lower()) or md_text(vendor or "DB", 40)
        if files_carried:
            return [f"**DB 연결**: 원본 설정에서 {name} 연결 정보를 찾아 `application.yml`에 넣었습니다. 비밀번호는 "
                    "`application.yml`에 넣지 않았으니 실행 환경에서 `SPRING_DATASOURCE_PASSWORD` 환경 변수로 넣어 "
                    "주세요.", ""]
        return [f"**DB 연결**: 원본 설정에서 {name} 연결 정보를 찾아 `application.yml`에 넣었습니다. 비밀번호는 옮기지 "
                "않았으니 실행 환경에서 `SPRING_DATASOURCE_PASSWORD` 환경 변수로 넣어 주세요.", ""]
    why = DB_MISSING_KO.get(ds, f"DB 연결 정보를 쓸 수 없었습니다({md_span(ds, 60)}).")
    if libs_carried:
        # 옮긴 라이브러리에 내장 DB가 있으면 빈 내장 DB로 시작할 수 있다. 두 경우를 함께 쓴다
        return [f"**DB 연결**: {why} 그래서 `application.yml`에 DB 연결 설정을 넣지 않았습니다. {DB_TWO_CASES_KO}", ""]
    return [f"**DB 연결**: {why} 그래서 `application.yml`에 DB 연결 설정을 넣지 않았습니다. 애플리케이션은 DB 연결 설정이 "
            "있어야 시작하므로 `spring.datasource` 값을 직접 넣어 주세요.", ""]


def _kept_db_line(ds: str, kept: dict, placeholders: bool = False) -> str:
    """원본의 데이터 소스 정의를 그대로 옮긴 실행의 DB 연결 문단을 만든다. 이름과 파일만 쓴다."""
    why = DB_MISSING_KO.get(ds, f"DB 연결 정보를 쓸 수 없었습니다({md_span(ds, 60)}).") if ds else ""
    name, file = str(kept.get("name") or "").strip(), str(kept.get("file") or "").strip()
    what = ", ".join(x for x in ((f"이름 {md_span(name, 200)}" if name else ""),
                                  (f"원본 {md_span(file, 200)}" if file else "")) if x)
    lead = (why + " 그래서 ") if why else ""
    return (f"**DB 연결**: {lead}`application.yml`에 DB 연결 설정을 넣지 않았습니다. 대신 원본의 데이터 소스 정의를 그대로 "
            f"옮겼습니다{f'({what})' if what else ''}. 애플리케이션은 이 정의로 DB에 연결합니다. 이 정의가 있는 동안에는 "
            "`spring.datasource` 아래에 넣은 값을 쓰지 않습니다. "
            + (KEPT_PLACEHOLDERS_KO if placeholders else "이 정의가 쓰는 값은 애플리케이션을 실행하는 곳에 있어야 합니다."))


def _queue_item(q: dict) -> str:
    """전환 뒤 사람이 확인할 항목 하나를 목록 한 줄로 만든다. 항목 이름을 쓰고, 이름과 다르면 원본 파일 경로를 덧붙인다."""
    comp = str(q.get("component", "") or "").strip()
    src = str(q.get("source_path", "") or "").strip()
    head = md_span(comp, 200) if comp else "(이름 없음)"
    return f"- {head}" + (f" — {md_span(src, 300)}" if src and src != comp else "")


def conversion_check_lines(r: RunReport) -> list[str]:
    """전환 절의 「직접 확인해 주세요」를 만든다. 확인 항목이 없으면 빈 목록을 반환한다.
    항목은 이유의 종류별로 묶고, 묶음마다 뜻과 할 일을 한 문장으로 쓴 뒤 항목을 최대 20개까지 보여 준다."""
    c = r.conversion
    queue = [q for q in (c.queue or []) if isinstance(q, dict)]
    if not queue:
        return []
    total = max(int(c.queue_total or 0), len(queue))
    L = [f"### {CONVERT_CHECK_TITLE}", ""]
    lead = (f"전환하면서 사람이 확인해야 할 곳이 {total}건 있습니다. 종류별로 묶었고, 항목마다 이름과 원본 파일을 적었습니다."
            f" 전체 목록과 원본 발췌는 실행 폴더의 {_code(CONVERT_QUEUE_FILE)}에 있습니다(운영 담당자에게 요청해 주세요).")
    if total > len(queue):
        lead += f" 보고서에는 앞의 {len(queue)}건만 담았습니다."
    L += [lead, ""]
    groups: dict[str, list[dict]] = {}
    for q in queue:
        key, tag = conversion_group(q.get("reason", ""))
        groups.setdefault(f"external:{tag}" if key == "external" else key, []).append(q)
    for key, title, sentence in CONVERT_GROUPS:
        names = [k for k in groups if k == key or (key == "external" and k.startswith("external:"))]
        for k in sorted(names):
            items = groups[k]
            head = f"{title}: {md_span(k.split(':', 1)[1], 80)}" if key == "external" else title
            if key == "DATASOURCE_PASSWORD" and settings_carried(r):
                sentence = DATASOURCE_PASSWORD_CARRIED_KO
            if key == "DATASOURCE" and (getattr(c, "datasource_kept", None) or {}):
                sentence = DATASOURCE_KEPT_KO
            L += [f"**{head} ({len(items)}건)**", "", sentence, ""]
            for q in items[:CONVERT_GROUP_MAX]:
                line = _queue_item(q)
                if key == "other":
                    line += f": {md_text(q.get('reason', ''), 300)}"
                L.append(line)
            if len(items) > CONVERT_GROUP_MAX:
                L.append(_more(len(items) - CONVERT_GROUP_MAX))
            L.append("")
    return L


def _unexposed_line(text: str) -> str:
    """전환이 노출하지 않은 주소의 기록 한 줄을 "주소 (담당 기능)" 모양으로 바꾼다. 모양이 다르면 원문을 그대로 쓴다."""
    m = _UNEXPOSED_RE.match(" ".join(str(text).split()))
    if m:
        return f"- {md_span(m.group('addr'), 200)} ({md_span(m.group('who'), 200)})"
    return f"- {md_span(text, 300)}"


NO_ADDRESS_PREFIX = "no address: "          # 주소를 받지 못한 서비스 메서드 줄의 머리(resources.unexposed_endpoints)
NO_ADDRESS_MAX = 30                           # 주소가 없는 서비스 기능의 최대 줄 수
_NO_ADDRESS_RE = re.compile(r"^no address: (?P<who>\S+)\s+\((?P<why>.+)\)$")
# 주소가 없는 이유를 문장으로 바꾼다. 맞는 것이 없으면 원문을 그대로 쓴다
_NO_ADDRESS_WHY = (
    (re.compile(r"^statement in another mapper: (?P<s>.+)$"),
     lambda m: f"다른 SQL 묶음의 SQL 문을 씁니다({md_span(m.group('s'), 200)})"),
    (re.compile(r"^no statement$"), lambda m: "연결된 SQL 문이 없습니다"),
    (re.compile(r"^list-of-values statement$"), lambda m: "코드 목록(LOV)용 SQL 문입니다"),
    (re.compile(r"^not database-backed(?::.*)?$"), lambda m: "DB를 쓰지 않는 기능입니다"),
    (re.compile(r"^no transition$"), lambda m: "router의 어떤 주소도 이 기능을 가리키지 않습니다"),
)


def no_address(text: object) -> bool:
    """기록 한 줄이 주소가 아니라, 주소를 받지 못한 서비스 메서드를 말하는 줄이면 True를 반환한다.
    같은 기록에 섞여 있는 두 종류를 보고서에서 다른 소제목으로 나눌 때 쓴다."""
    return str(text or "").strip().startswith(NO_ADDRESS_PREFIX)


def _no_address_line(text: str) -> str:
    """주소를 받지 못한 서비스 메서드 하나를 "메서드: 이유" 한 줄로 만든다. 아는 이유는 한국어 문장으로 바꾼다.
    모르는 이유나 모양이 다른 줄은 원문을 그대로 쓴다."""
    m = _NO_ADDRESS_RE.match(" ".join(str(text).split()))
    if not m:
        return f"- {md_span(text, 300)}"
    why = m.group("why").strip()
    for rx, fn in _NO_ADDRESS_WHY:
        hit = rx.match(why)
        if hit:
            why = fn(hit)
            break
    else:
        why = md_text(why, 300)
    return f"- {md_span(m.group('who'), 200)}: {why}"


def _plain_list(title: str, sentence: str, rows: list[str], render: Any = None,
                limit: int = CONVERT_LIST_MAX) -> list[str]:
    """전환 절에 넣을 소제목, 설명 문장, 목록을 한 묶음으로 만든다. ``limit``을 넘는 행은 개수만 쓴다.
    행이 없으면 빈 목록이고 소제목도 넣지 않는다."""
    if not rows:
        return []
    L = [f"### {title}", "", sentence, ""]
    for x in rows[:limit]:
        L.append(render(x) if render else f"- {md_text(x, 400)}")
    if len(rows) > limit:
        L.append(_more(len(rows) - limit))
    return L + [""]


# 전환 뒤 단계의 이름(markdown.CONVERSION_STAGES의 키 순서)
STAGES_KO = {"rewrite": "자동 변환(OpenRewrite)", "restructure": "구조 정리(사내 부모 pom과 필수 아티팩트 적용)",
             "review": "구조 검토", "build": "빌드와 빌드 오류 수정"}


PORT_STAGE_KO = "프레임워크를 쓰던 클래스를 LLM으로 다시 작성하는 단계"


def stage_names_ko(r: RunReport) -> dict[str, str]:
    """전환 뒤 단계의 한국어 이름을 순서대로 반환한다. 빌드 오류 수정을 시도하지 않은 실행은 빌드 단계를 「빌드」라고만 쓴다."""
    names = dict(STAGES_KO)
    if not fix_loop_ran(r):
        names["build"] = "빌드"
    if port_ran(r):
        names["port"] = PORT_STAGE_KO
    return names


def _after_sentence(r: RunReport) -> str:
    """전환 뒤에 실제로 실행한 단계를 한두 문장으로 만든다.
    최종 빌드까지 갔으면 모든 단계를, 중간에 끝났으면 실행한 단계와 하지 않은 단계를, 아무것도 안 했으면 그렇다고 쓴다."""
    ran, complete = conversion_stages(r)
    names = stage_names_ko(r)
    if complete:
        done = ", ".join(names[k] for k in names if k in ran)
        if r.final_build is not None and not r.final_build.ok:
            # 최종 빌드가 실패했다. 한 단계만 쓰고 결과는 머리 표에 맡긴다
            return f"만든 프로젝트는 이어서 {done}{_object(done)} 진행했습니다. 그 결과는 맨 위 표의 결과 칸을 봐 주세요."
        return f"만든 프로젝트는 이어서 다른 Spring Boot 프로젝트와 같은 순서로 처리했습니다. 순서는 {done}입니다."
    why = "끝난 이유는 맨 위 표의 결과 칸을 봐 주세요."
    if not ran:
        return (f"만든 프로젝트는 그 뒤 단계({', '.join(STAGES_KO.values())})를 하나도 진행하지 못하고 실행이 "
                f"끝났습니다. {why}")
    done = ", ".join(names[k] for k in names if k in ran)
    # 하지 않은 단계는 원래 이름으로 쓴다. 빌드 오류 수정도 하지 않은 일이다
    left = [STAGES_KO[k] for k in STAGES_KO if k not in ran]
    if not left:
        return f"만든 프로젝트는 이어서 {done}까지 진행했지만 실행이 중간에 끝났습니다. {why}"
    rest = ", ".join(left)
    return f"만든 프로젝트는 이어서 {done}까지 진행했고, {rest}{_topic(rest)} 하지 않은 채 실행이 끝났습니다. {why}"


def _object(word: str) -> str:
    """앞말의 받침에 맞는 목적격 조사(을 / 를)를 반환한다."""
    return "을" if _topic(word) == "은" else "를"


def _topic(word: str) -> str:
    """앞말의 받침에 맞는 보조사(은 / 는)를 반환한다."""
    ch = word.rstrip()[-1:] or "가"
    if "가" <= ch <= "힣":
        return "은" if (ord(ch) - 0xAC00) % 28 else "는"
    return "는"


WEBXML_LEFT_TITLE = "옮기지 않은 web.xml 설정"
# 원본 web.xml 행의 note 문장(sbmig.fwconvert.webxml_left)을 한국어로 옮긴 것
WEBXML_NOTES_KO = {
    "Spring Boot starts its own; the settings this declaration names were not read from web.xml":
        "Spring Boot가 같은 것을 직접 시작합니다. 이 선언에 적힌 설정은 web.xml에서 읽지 않았습니다.",
    "the file is larger than the reader takes": "파일이 너무 커서 읽지 않았습니다.",
    "the file could not be read": "파일을 읽지 못했습니다.",
    "no <web-app> element could be read in the file": "파일에서 web.xml 내용을 읽지 못했습니다.",
    "the file is not well-formed: it was read leniently and its rows may be incomplete":
        "파일 형식이 올바르지 않아 읽을 수 있는 부분만 읽었습니다. 이 파일의 목록은 빠진 것이 있을 수 있습니다.",
    "the search for web.xml files did not finish: whether the source declared anything is unknown":
        "web.xml 파일을 끝까지 찾지 못했습니다. 원본에 선언된 것이 있는지 알 수 없습니다.",
}
WEBXML_LOGIN_HEAD = "login-config "          # security 행 note의 머리(webxml_left.LOGIN_NOTE)


def _web_xml_name_ko(row: dict) -> str:
    """옮기지 않은 web.xml 선언 표에서 이름 칸을 만든다. 선언 종류마다 이름이 뜻하는 것이 달라서 따로 풀어 쓴다.
    예를 들어 세션 만료는 분, 오류 페이지는 오류 코드나 예외 이름, 보안 제약은 건수와 로그인 방식을 쓴다.
    초기화 파라미터는 이름만 쓴다. 값은 기록에도 없다."""
    kind = str(row.get("kind", "") or "")
    name = str(row.get("name", "") or "")
    note = str(row.get("note", "") or "")
    if kind == "unreadable":
        return _cell(WEBXML_NOTES_KO.get(note, note), 300)
    if kind == "session-timeout":
        return f"{_cell(name, 20)}분" if name else "-"
    if kind == "error-page":
        if name.isdigit():
            return f"오류 코드 {name}"
        return f"예외 {md_cell_span(name, 200)}" if name else "기본 오류 페이지"
    if kind == "security":
        parts = [f"보안 제약 {_cell(name or '0', 20)}건"]
        if note.startswith(WEBXML_LOGIN_HEAD):
            parts.append(f"로그인 방식 {md_cell_span(note[len(WEBXML_LOGIN_HEAD):], 40)}")
        return ", ".join(parts)
    if kind == "mime-mapping":
        return f"확장자 {md_cell_span(name, 40)}, 형식 {md_cell_span(row.get('mapping'), 120)}"
    cell = md_cell_span(name, 200) if name else "-"
    if row.get("params"):
        cell += f" (설정 이름: {md_cell_span(row.get('params'), 300)})"
    return cell


def _web_xml_row_ko(row: dict) -> str:
    """원본 web.xml에 있었지만 전환이 옮기지 않은 선언 하나를 표의 한 줄로 만든다.
    칸은 종류, 이름, 클래스, 주소, 원본 위치다. 담당자는 이 표를 보고 필요한 것을 새 프로젝트에 등록한다."""
    kind = str(row.get("kind", "") or "")
    cls = md_cell_span(row.get("cls"), 200) if row.get("cls") else "-"
    note = str(row.get("note", "") or "")
    if note and kind != "unreadable" and not note.startswith(WEBXML_LOGIN_HEAD):
        cls += f" ({_cell(WEBXML_NOTES_KO.get(note, note), 200)})"
    mapping = "-" if kind == "mime-mapping" or not row.get("mapping") else md_cell_span(row.get("mapping"), 300)
    where = md_cell_span(row.get("file"), 200) if row.get("file") else "-"
    if row.get("source"):
        where += f", 클래스 원본 {md_cell_span(row.get('source'), 200)}"
    return f"| {WEBXML_KIND_KO.get(kind, _cell(kind, 40))} | {_web_xml_name_ko(row)} | {cls} | {mapping} | {where} |"


def _webxml_own_class_ko(r: RunReport) -> str:
    """web.xml 표에 나온 프로젝트 자체 클래스를 담당자가 어떻게 해야 하는지 안내하는 문장을 만든다.
    자체 클래스를 옮기는 기능이 실행되었으면 옮긴 클래스는 등록만, 못 옮긴 클래스는 가져와서 고치라고 안내한다.
    그 기록이 없는 실행이면 모두 원본에서 가져오라고 안내한다."""
    if not carry_recorded(r):
        return ("원본 위치에 클래스 원본 파일이 적힌 클래스는 이 프로젝트에서 만든 클래스여서 결과 프로젝트에 없습니다. 원본 "
                "프로젝트에서 가져온 뒤, 결과 프로젝트는 Jakarta 기준이므로 클래스 안의 `javax.servlet` 이름을 "
                "`jakarta.servlet` 이름으로 바꿔 주세요.")
    return ("원본 위치에 클래스 원본 파일이 적힌 클래스는 이 프로젝트에서 만든 클래스입니다. 「옮기지 않은 원본 코드와 설정」에 "
            "없는 클래스는 결과 프로젝트에 옮겼지만 등록하지는 않았으니 앞에서 말한 등록 클래스로 등록해 주세요. 그 목록에 있는 클래스는 "
            "결과 프로젝트에 없으니 원본 프로젝트에서 가져온 뒤 클래스 안의 `javax.servlet` 이름을 `jakarta.servlet` 이름으로 "
            "바꿔 주세요.")


def web_xml_left_lines(r: RunReport) -> list[str]:
    """원본 web.xml에 선언되어 있었지만 전환 결과에 없는 것을 「옮기지 않은 web.xml 설정」으로 만든다.
    행이 없으면 빈 목록을 반환한다. 설정 값은 쓰지 않는다.

    Data: `ConversionInfo.web_xml` / `web_xml_total` (`sbmig.fwconvert.webxml_left`). The English twin is
    `markdown.web_xml_left_lines`. Contract: docs/INTERFACES.md "v2.1z-dm"."""
    c = getattr(r, "conversion", None)
    rows = [x for x in (getattr(c, "web_xml", None) or []) if isinstance(x, dict)] if c is not None else []
    if not rows:
        return []
    total = max(int(getattr(c, "web_xml_total", 0) or 0), len(rows))
    lead = ("만든 프로젝트에는 web.xml이 없습니다. 아래 표는 원본 프로젝트의 web.xml에 선언되어 있었지만 결과 프로젝트에는 "
            "없는 것입니다. 이 설정은 옮기지도, 새로 만들지도 않았습니다. 빌드는 이 설정 없이도 통과하므로 차이는 "
            "애플리케이션을 실행할 때에만 드러납니다. 설정 값은 적지 않았으니 원본 파일에서 확인해 주세요.")
    if total > len(rows):
        lead += (f" 전체 {total}건 가운데 필터, 서블릿, 리스너를 먼저 담아 {len(rows)}건만 보여 드립니다. 나머지는 원본 "
                 "web.xml에서 확인해 주세요.")
    L = [f"### {WEBXML_LEFT_TITLE}", "", lead, "", "| 종류 | 이름 | 클래스 | 적용 주소 | 원본 위치 |",
         "|---|---|---|---|---|"]
    L += [_web_xml_row_ko(x) for x in rows]
    kinds = ", ".join(v for k, v in WEBXML_KIND_KO.items() if k != "unreadable")
    L += ["", f"표의 주소와 경로는 원본 프로젝트 기준입니다. 전환하면서 화면 파일의 위치가 바뀌었으므로, 오류 페이지처럼 경로를 "
          "적는 설정은 결과 프로젝트의 경로로 바꿔 지정해 주세요. 이 표에는 web.xml의 선언 가운데 다음 종류만 담았습니다: "
          f"{kinds}. 그 밖의 선언은 읽지 않았으니 원본 web.xml에서 확인해 주세요.", "",
          "필요한 것은 Spring Boot 애플리케이션에 직접 등록해 주세요. 등록에 쓰는 클래스는 필터 `FilterRegistrationBean`, "
          "서블릿 `ServletRegistrationBean`, 리스너 `ServletListenerRegistrationBean`, 오류 페이지 `ErrorPageRegistrar`입니다. "
          "세션 만료 시간은 애플리케이션 설정 파일에 지정합니다. " + _webxml_own_class_ko(r), ""]
    return L


# ---- 원본 코드를 옮긴 결과 --------------------------------------------------------------------------
CARRIED_TITLE_KO = "원본에서 옮긴 코드와 설정"
LEFT_TITLE_KO = "옮기지 않은 원본 코드와 설정"
CARRY_LIBRARIES_MAX_KO = 30                  # 옮긴 라이브러리를 이름으로 보여 줄 최대 개수
# 이유 묶음 키마다 (제목, 무슨 뜻이고 무엇을 하면 되는지, 행의 ref 칸 이름). 모르는 키는 코드를 그대로 쓴다
CARRY_WHY_KO: dict[str, tuple[str, str, str]] = {
    "class:uses-framework": (
        "옛 프레임워크를 쓰는 클래스",
        "옛 프레임워크의 클래스를 쓰고 있어 결과 프로젝트에서는 컴파일되지 않습니다. 그래서 옮기지 않았습니다. 이 클래스가 "
        "하던 일이 필요하면 프레임워크 없이 다시 작성해 주세요.", "쓰는 프레임워크 클래스"),
    "class:refers-to-left": (
        "옮기지 않은 클래스를 쓰는 클래스",
        "옮기지 않은 다른 클래스를 쓰고 있어 함께 남겼습니다. 쓰는 클래스를 먼저 옮기면 이 클래스도 옮길 수 있습니다.",
        "쓰는 클래스"),
    "class:duplicate": (
        "패키지와 이름이 겹치는 클래스",
        "같은 패키지에 같은 이름의 클래스가 원본에 둘 이상 있어 하나만 옮겼습니다. 옮긴 파일은 관련 이름에 적었습니다. "
        "여기 적힌 파일이 맞는 쪽이면 결과 프로젝트의 파일을 바꿔 주세요.", "관련 이름"),
    "class:collision": (
        "전환이 만든 파일과 경로가 겹친 클래스",
        "전환이 만든 파일이 같은 경로에 있어 그 파일을 남기고 원본 클래스는 옮기지 않았습니다. 두 파일을 비교해 필요한 "
        "내용을 합쳐 주세요.", "관련 이름"),
    "class:unreadable": (
        "읽지 못한 클래스 파일",
        "파일을 읽을 수 없거나 패키지와 클래스 이름을 찾지 못해 옮기지 않았습니다. 원본 파일을 직접 확인해 주세요.",
        "관련 이름"),
    "class:converted": (
        "전환이 서비스로 바꾼 activity 클래스",
        "서비스 XML이 쓰는 activity 클래스라 전환이 만든 서비스 코드로 바꿨습니다. 전환 안내의 확인 항목을 봐 주세요.",
        "관련 이름"),
    "class:not-scanned": (
        "옮겼지만 Bean으로 등록되지 않는 클래스",
        "결과 프로젝트에 옮겼지만 애플리케이션이 이 패키지를 찾아보지 않아 Bean으로 등록되지 않습니다. 필요한 클래스는 직접 "
        "등록해 주세요. 원본 화면 주소를 받는 컨트롤러는 새로 만든 컨트롤러와 주소가 겹칠 수 있으니 확인한 뒤 등록해 주세요.",
        "어노테이션"),
    "class:registered-twice": (
        "Bean이 두 번 등록되는 클래스",
        "결과 프로젝트에 옮긴 클래스입니다. 새로 만든 애플리케이션이 이 클래스를 어노테이션을 보고 Bean으로 등록하고, 옮긴 "
        "Bean 설정 파일도 같은 클래스를 다른 이름으로 정의합니다. 그래서 같은 클래스의 Bean이 둘이 되고, 이 클래스를 타입으로 "
        "주입받는 곳이 있으면 애플리케이션이 시작하지 않을 수 있습니다. 설정 파일의 그 정의가 프로필(`<beans profile>`) "
        "안에 있으면 그 프로필을 켰을 때에만 둘이 됩니다. 클래스에서 어노테이션을 지우거나 설정 파일에서 그 "
        "Bean 정의를 지워, 둘 가운데 하나만 남겨 주세요.", "설정 파일의 Bean 이름"),
    "class:port-failed": (
        "옮길 수 있게 됐지만 빌드를 통과하지 못한 클래스",
        "다른 클래스를 LLM이 다시 작성하면서 옮길 수 있게 된 클래스입니다. 결과 프로젝트에 넣고 빌드했더니 컴파일 오류가 "
        "나서 뺐습니다. 필요하면 원본을 보고 직접 고쳐 넣어 주세요.", "관련 이름"),
    "bean:replaced": (
        "결과 프로젝트가 대신 만드는 Bean",
        "데이터 소스, 트랜잭션 관리자, MyBatis 설정처럼 결과 프로젝트가 직접 만드는 Bean입니다. 둘이 되면 안 되므로 "
        "복사본에서 뺐습니다. 원본 정의에 있던 옵션 가운데 새 설정에 없는 것이 있는지 확인해 주세요.", "대신 쓰는 설정"),
    "bean:other-datasource": (
        "두 번째 데이터 소스 Bean",
        "결과 프로젝트는 데이터 소스를 하나만 둡니다. 데이터 소스가 둘이면 Spring Boot가 데이터 소스 하나를 전제로 만드는 "
        "트랜잭션 관리자와 MyBatis 설정을 만들지 않으므로 복사본에서 뺐습니다. 두 번째 DB 연결이 필요하면 원본 정의를 보고 "
        "직접 설정해 주세요.", "관련 이름"),
    "bean:web-layer": (
        "화면 처리용 Bean",
        "뷰 리졸버, 핸들러 매핑처럼 화면 요청을 처리하는 Bean입니다. Spring Boot와 새로 만든 화면 설정이 이 일을 하므로 "
        "옮기지 않았습니다. 같은 동작이 필요하면 새 설정에 직접 넣어 주세요.", "관련 이름"),
    "bean:framework-class": (
        "옛 프레임워크 클래스가 필요한 Bean",
        "옛 프레임워크의 클래스로 만들었거나 속성 값으로 그 클래스를 지정한 Bean입니다. 결과 프로젝트에는 그 클래스가 "
        "없어서 뺐습니다. 하던 일이 필요하면 다른 방법으로 다시 만들어 주세요.", "관련 이름"),
    "bean:class-left": (
        "옮기지 않은 클래스가 필요한 Bean",
        "Bean의 클래스나 속성 값으로 지정한 클래스를 옮기지 않아서 Bean 정의도 뺐습니다. 그 클래스를 옮기면 이 Bean 정의도 "
        "다시 넣어 주세요.", "클래스"),
    "bean:refers-to-left": (
        "결과에 없는 Bean을 참조하는 Bean",
        "복사본에서 뺀 Bean을 참조하거나, 옮기지 않은 클래스가 어노테이션으로 등록하던 것으로 보이는 Bean을 참조하고 있어 "
        "함께 뺐습니다. 참조하는 Bean을 되살리거나 결과 프로젝트에 같은 이름의 Bean이 있으면 이 Bean도 다시 넣을 수 "
        "있습니다.", "참조하는 Bean"),
    "bean:not-restored": (
        "클래스는 넣었지만 다시 넣지 못한 Bean 정의",
        "Bean의 클래스는 이제 결과 프로젝트에 있습니다. 그런데 이 Bean을 정의하던 설정 파일이 전환 뒤에 바뀌어서, 바뀐 "
        "내용을 덮어쓰지 않도록 정의를 다시 넣지 않았습니다. 원본 설정 파일을 보고 이 Bean 정의를 직접 넣어 주세요.",
        "클래스"),
    "element:not-carried": (
        "옮기지 않은 설정 요소",
        "트랜잭션, AOP, 스케줄 같은 설정 요소는 복사본에서 뺐습니다. 같은 기능이 필요하면 Spring Boot 방식으로 다시 설정해 "
        "주세요.", "관련 이름"),
    "context:web-layer": (
        "화면 처리용 Bean 설정 파일",
        "서블릿이 읽던 파일이거나 화면 처리 설정만 담은 파일이라 옮기지 않았습니다. 그대로 불러오면 화면 요청을 새 컨트롤러 "
        "대신 이 설정이 처리할 수 있습니다. 파일에 적힌 클래스 가운데 옮길 수 있는 것은 클래스로 옮겼습니다.", "관련 이름"),
    "context:not-declared": (
        "어디서도 불러오지 않는 Bean 설정 파일",
        "web.xml이나 다른 설정 파일이 불러오지 않는 파일이라 옮기지 않았습니다. 코드에서 직접 읽던 파일이면 직접 옮겨 "
        "주세요.", "관련 이름"),
    "context:unresolved": (
        "찾지 못한 설정 위치",
        "원본에 적힌 위치가 가리키는 파일이 없거나, 실행할 때 값이 정해지는 위치라서 불러오지 않았습니다. 그 위치의 파일이 "
        "필요하면 직접 옮기고 불러오도록 설정해 주세요.", "관련 이름"),
    "context:unreadable": (
        "읽지 못한 Bean 설정 파일",
        "XML 형식이 올바르지 않거나 파일이 너무 커서 읽지 못해 옮기지 않았습니다. 원본 파일을 확인해 주세요.", "관련 이름"),
    "context:collision": (
        "전환이 만든 파일과 경로가 겹친 Bean 설정 파일",
        "전환이 만든 파일이 같은 경로에 있어 원본 파일은 옮기지 않았습니다. 두 파일을 비교해 필요한 내용을 합쳐 주세요.",
        "관련 이름"),
    "library:framework": ("옛 프레임워크 라이브러리", "옛 프레임워크의 라이브러리라 넣지 않았습니다.", "관련 이름"),
    "library:container": (
        "서버가 제공하는 API",
        "서블릿, JSP 같은 API는 내장 Tomcat과 Spring Boot가 제공하므로 넣지 않았습니다.", "관련 이름"),
    "library:test": ("테스트용 라이브러리", "테스트 범위의 의존성이라 넣지 않았습니다. 테스트를 옮길 때 함께 넣어 주세요.",
                     "관련 이름"),
    "library:system": (
        "파일 경로로 지정한 라이브러리",
        "pom에서 파일 경로로 지정한 의존성(system 범위)이라 넣지 않았습니다. 사내 저장소에 올린 뒤 일반 의존성으로 넣어 "
        "주세요.", "관련 이름"),
    "library:collision": (
        "결과의 lib 폴더에서 이름이 겹친 jar",
        "프로젝트에 들어 있던 jar를 결과 프로젝트의 lib 폴더로 옮기다가 같은 이름의 파일이 이미 있어 옮기지 않았습니다. 두 "
        "jar가 같은 라이브러리인지 확인하고, 다르면 이름을 바꿔 넣어 주세요.", "이름이 겹친 파일"),
    "library:unreadable": ("읽지 못한 pom이나 jar", "pom이나 프로젝트 안의 jar를 읽지 못해 결과에 넣지 못했습니다. 원본 파일을 "
                           "확인해 주세요.",
                           "관련 이름"),
    "property:file-missing": (
        "찾지 못한 properties 파일",
        "Bean 설정 파일이 읽는 properties 파일이 원본에 없습니다. 실행 환경에서 따로 주던 파일이면 결과 프로젝트에도 같은 "
        "방법으로 넣어 주세요.", "관련 이름"),
    "property:collision": (
        "전환이 만든 파일과 경로가 겹친 properties 파일",
        "전환이 만든 파일이 같은 경로에 있어 원본 파일은 옮기지 않았습니다. 두 파일을 비교해 필요한 키를 합쳐 주세요.",
        "관련 이름"),
    "resource:excluded": (
        "결과에 옮기지 않기로 정해 둔 이름의 파일",
        "Spring Boot가 생성한 설정과 함께 읽거나, 클래스를 등록하거나, 웹 화면으로 그대로 내보내는 이름이라서 옮기지 "
        "않았습니다. 필요한 내용이 있으면 결과 프로젝트의 설정에 직접 옮겨 주세요.", "맞은 규칙"),
    "resource:collision": (
        "결과에서 경로가 겹친 클래스패스 파일",
        "결과 프로젝트의 같은 클래스패스 경로에 이미 다른 파일이나 폴더가 있어서 옮기지 않았습니다(전환이 만든 파일, 먼저 "
        "옮긴 파일이나 클래스, 다른 클래스패스 폴더에 있던 내용이 다른 파일). 이 파일이 놓일 경로의 폴더가 결과에서는 파일인 경우도 "
        "같습니다. 두 파일을 비교해 필요한 내용을 합쳐 주세요.", "남긴 파일"),
    "resource:too-large": (
        "너무 커서 옮기지 않은 클래스패스 파일",
        "파일 하나의 크기 한도를 넘어서 옮기지 않았습니다. 필요한 파일이면 결과 프로젝트의 같은 경로에 직접 넣어 주세요.",
        "관련 이름"),
    "resource:limit": (
        "개수나 전체 크기 한도 때문에 옮기지 않은 클래스패스 파일",
        "옮기는 파일의 개수나 전체 크기가 한도를 채워서 나머지는 옮기지 않았습니다. 필요한 파일은 결과 프로젝트의 같은 경로에 "
        "직접 넣어 주세요.", "관련 이름"),
    "resource:unreadable": (
        "읽지 못한 클래스패스 파일",
        "링크이거나 일반 파일이 아니거나 읽을 수 없어서 옮기지 않았습니다. 원본 파일을 확인해 주세요.", "관련 이름"),
    "resource:backup": (
        "읽지 않은 백업 폴더의 클래스패스 폴더",
        "프로젝트의 클래스패스 폴더가 따로 있어서 백업 폴더로 보이는 곳의 클래스패스 폴더는 읽지 않았습니다. 그 안의 파일이 "
        "필요하면 결과 프로젝트의 같은 경로에 직접 넣어 주세요.", "들어 있는 파일 수"),
    "resource:mapper": (
        "변환하지도 옮기지도 않은 SQL mapper 파일",
        "어느 변환기도 읽지 않은 SQL mapper 파일이나 그 설정 파일이라서 변환하지도 옮기지도 않았습니다. 이 파일을 읽는 "
        "클래스가 있으면 결과 프로젝트에 직접 넣어 주세요.", "관련 이름"),
    "resource:datasource-copy": (
        "DB 접속 설정 파일로 보이는 파일",
        "DB 접속 설정을 가져온 파일과 내용이 같거나, 비밀번호를 가져온 키를 적어 두었거나, 다른 폴더에서 그 파일과 같은 "
        "클래스패스 경로에 있어서 옮기지 않았습니다. 비밀번호가 결과에 복사되지 않게 하려는 것입니다. 필요한 파일이면 값을 "
        "확인한 뒤 결과 프로젝트에 직접 넣어 주세요.", "관련 이름"),
    "resource:skipped-folder": (
        "이름 때문에 읽지 않은 폴더",
        "빌드 결과물이나 도구가 쓰는 폴더와 이름이 같아서, 클래스패스 폴더 안에 있어도 읽지 않았습니다. 그 안의 파일이 "
        "필요하면 결과 프로젝트의 같은 경로에 직접 넣어 주세요.", "관련 이름"),
    "build-copy:not-on-classpath": (
        "빌드할 때만 클래스패스로 복사되던 파일",
        "원본 프로젝트의 pom.xml 설정이 빌드 중에 클래스 폴더로 복사하던 파일입니다. 클래스패스 폴더가 아닌 곳에 있어서 옮기지 "
        "않았고, 결과 프로젝트의 클래스패스에는 없습니다. 필요한 파일이면 결과 프로젝트의 `src/main/resources` 아래 같은 경로에 "
        "직접 넣어 주세요.", "복사하던 pom"),
}
# 옮긴 그 밖의 클래스패스 파일을 이름으로 보여 줄 최대 개수
CARRY_RESOURCES_MAX_KO = 30
def _carry_row_ko(key: str, row: dict[str, str]) -> str:
    """옮기지 않은 행 하나를 목록 한 줄로 만든다. 이름만 쓰고 값은 쓰지 않는다."""
    parts = []
    if row.get("cls"):
        parts.append(f"클래스 {md_span(row['cls'], 200)}")
    if row.get("file") and row["file"] != row.get("name"):
        # 옮겼지만 등록되지 않는 클래스의 파일은 결과 프로젝트의 경로다. 나머지는 원본의 경로다
        where = "결과 파일" if key in CARRY_IN_RESULT else "원본"
        parts.append(f"{where} {md_span(row['file'], 200)}")
    if row.get("ref") and row["ref"] not in (row.get("cls"), row.get("name")):
        label = CARRY_WHY_KO.get(key, ("", "", "관련 이름"))[2]
        if str(row["ref"]).startswith("old build of "):
            # 다른 이름으로 올린 프레임워크의 옛 빌드라서 옮기지 않은 라이브러리다(sbmig/fwconvert/family.py)
            parts.append(f"{md_span(str(row['ref'])[len('old build of '):], 200)}의 옛 빌드")
        else:
            parts.append(f"{label} {md_span(row['ref'], 200)}")
    if row.get("name") == CARRY_WITHHELD:
        # 인증 정보가 있을 수 있어 이름을 쓰지 않은 행이다. 경로처럼 보이지 않게 코드 구간으로 쓰지 않는다
        head = "(인증 정보가 들어 있을 수 있어 이름을 적지 않았습니다)"
    else:
        head = md_span(row.get("name"), 200) if row.get("name") else "(이름 없음)"
    return f"- {head}" + (f" ({', '.join(parts)})" if parts else "")


def _carry_group_ko(key: str, n: int, rows: list[dict[str, str]], port_tried: bool = False) -> list[str]:
    """전환이 옮겼거나 옮기지 않은 원본 파일을 같은 이유끼리 묶은 한 묶음을 쓴다. 이유의 제목, 설명, 할 일, 파일 목록이다.
    ``n``은 전체 건수이고 ``rows``는 보여 줄 행이다. 모자란 만큼은 개수로 쓴다.
    ``port_tried``가 True면 LLM이 다시 작성해 봤지만 넣지 못했다는 말을 덧붙인다. 모르는 이유 코드는 코드 그대로 보여 준다."""
    known = CARRY_WHY_KO.get(key)
    if known:
        L = [f"**{known[0]} ({n}건)**", "", known[1], ""]
        if key == "class:uses-framework" and port_tried:
            # 옮겨 쓰기를 거친 뒤에도 남은 클래스다. 손으로 다시 작성하라는 말 앞에 그 사실을 둔다
            tried = (" 빌드가 성공한 뒤 LLM으로 다시 작성하는 단계를 실행했지만 이 클래스들은 결과에 넣지 못했습니다. 클래스마다 "
                     f"까닭은 「{PORT_TITLE_KO}」에 있습니다.")
            head, sep, tail = L[-2].partition(" 이 클래스가 하던 일이")
            L[-2] = head + tried + sep + tail
        if key == "bean:replaced" and any(x.get("ref") == CARRY_JNDI_STAND_IN for x in rows):
            L[-2] += " " + JNDI_REPLACED_KO
        if key == "bean:replaced" and any(x.get("ref") in CARRY_DATASOURCE_STAND_INS for x in rows):
            L[-2] += " " + OWN_DATASOURCE_KO
    else:
        # 모르는 이유 코드는 코드를 그대로 보여 준다
        kind, _, why = key.partition(":")
        code = (kind or "-") + ":" + (why or "-")
        L = [f"**분류 {md_span(code, 80)} ({n}건)**", ""]
    L += [_carry_row_ko(key, x) for x in rows]
    if n > len(rows):
        L.append(_more(n - len(rows)))
    return L + [""]


# 옮겨 쓰기를 반영한 실행에서 결과에 둔 원본 클래스의 종류 이름(markdown.carried_class_kinds의 키)
CLASS_KIND_KO = {"written": "그대로 옮긴 클래스", "ported": "LLM이 다시 작성한 클래스",
                 "renamed": "javax 이름만 바꿔 넣은 클래스", "adapted": "넣은 뒤 LLM이 고친 클래스",
                 "helpers": "LLM이 새로 만든 파일"}


def class_kinds_ko(kinds: list[tuple[str, int]]) -> str:
    """종류별 개수를 한국어 목록 한 줄로 만든다."""
    return ", ".join(f"{CLASS_KIND_KO[k]} {v}개" for k, v in kinds)


def _own_classes_ko(r: RunReport) -> str:
    """전환 절 첫 문단에 넣을, 원본 프로젝트의 Java 클래스를 몇 개 옮기고 몇 개 남겼는지 말하는 문장을 만든다.
    자세한 목록이 있는 아래 소제목도 함께 가리킨다. 옮기는 기능의 기록이 없는 실행이면 옮기지 않았다고 쓴다."""
    if not carry_recorded(r):
        return "원본의 Java 클래스(유틸, 엔티티 등)는 옮기지 않았습니다."
    carried, left = carry_class_state(r)
    kinds = carried_class_kinds(r)
    if kinds is not None and carried:
        # 옮겨 쓰기를 반영했으면 결과에 둔 클래스를 종류별로 나눠 말한다
        where = f"「{CARRIED_TITLE_KO}」, " + (f"「{LEFT_TITLE_KO}」, " if left else "") + f"「{PORT_TITLE_KO}」"
        return (f"결과 프로젝트에 둔 Java 클래스는 {carried}개입니다. {class_kinds_ko(kinds)}입니다. "
                + (f"원본 프로젝트가 직접 만든 클래스 가운데 결과에 넣지 못한 것은 {left}개입니다. " if left else "")
                + f"아래 {where}에 적었습니다.")
    if carried and left:
        return (f"원본 프로젝트가 직접 만든 Java 클래스 가운데 {carried}개는 그대로 옮겼고 {left}개는 옮기지 않았습니다. "
                f"아래 「{CARRIED_TITLE_KO}」과 「{LEFT_TITLE_KO}」에 적었습니다.")
    if carried:
        return (f"원본 프로젝트가 직접 만든 Java 클래스(유틸, 엔티티 등) {carried}개는 그대로 옮겼습니다. 아래 "
                f"「{CARRIED_TITLE_KO}」에 적었습니다.")
    if left:
        return (f"원본 프로젝트가 직접 만든 Java 클래스 {left}개는 모두 옮기지 못했습니다. 이유는 아래 "
                f"「{LEFT_TITLE_KO}」에 적었습니다.")
    return "원본 프로젝트에는 옮길 Java 클래스가 없었습니다."


def _forced_screens_ko(screens: int, scripts: int) -> str:
    """프레임워크의 서비스 정의가 없는 프로젝트를 전환했을 때, 화면 파일을 어떻게 했는지 말하는 문장을 만든다.
    고친 스크립트가 있을 때만 ajax 주소를 고쳤다고 쓴다. 화면 파일이 없으면 빈 문자열이고 문단에서 빠진다."""
    if not screens:
        return ""
    if scripts:
        return (f"화면 파일(JSP, JS, CSS, 이미지)은 복사했고, 스크립트 {scripts}개에 있는 ajax 호출 주소를 새 구조에 맞게 "
                "고쳤습니다.")
    return "화면 파일(JSP, JS, CSS, 이미지)은 복사했습니다."


def _forced_controllers_ko(r: RunReport) -> str:
    """서비스 정의 없이 전환한 실행에서 등록되지 않는 컨트롤러가 있으면 그 사실과 확인할 곳을 반환한다. 없으면 빈 문자열이다.
    반환하는 문장은 공백으로 끝난다."""
    n = forced_controllers_left(r)
    if not n:
        return ""
    out = (f"프로젝트가 직접 만든 컨트롤러 {n}개는 결과 프로젝트에 옮겼지만 아직 Bean으로 등록되지 않습니다. 그래서 이 "
           "컨트롤러가 받던 주소는 지금 결과에서 응답하지 않습니다. ")
    if web_layer_left(r):
        return (out + "컨트롤러를 찾던 설정이 화면 처리용 Bean 설정 파일에 있었고, 그 파일은 옮기지 않았기 때문입니다. "
                f"아래 「{CARRY_WHY_KO['class:not-scanned'][0]}」와 「{LEFT_TITLE_KO}」의 화면 처리용 Bean 설정 파일을 "
                "확인해 주세요. ")
    return out + f"아래 「{CARRY_WHY_KO['class:not-scanned'][0]}」를 확인해 주세요. "


def _lead_classes_ko(r: RunReport) -> str:
    """전환 절 첫 문단에서 결과의 Java 클래스가 어디서 왔는지 말하는 문장을 만든다. 새로 만든 것과 원본에서 옮긴 것이다."""
    # 옮긴 기록이 없는 보고서는 원본의 클래스를 옮기지 않았다고 쓴다
    if not carry_recorded(r):
        return ("서비스, 저장소, 컨트롤러 클래스는 서비스 XML과 SQL 파일에서 새로 만들었고, 원본의 Java 클래스(유틸, 엔티티 "
                "등)는 옮기지 않았습니다.")
    return "서비스, 저장소, 컨트롤러 클래스는 서비스 XML과 SQL 파일에서 새로 만들었습니다. " + _own_classes_ko(r)


def carry_lines(r: RunReport) -> list[str]:
    """전환이 원본에서 옮긴 것과 옮기지 않은 것을 소제목 두 개로 만든다. 기록이 없으면 빈 목록을 반환한다.
    값은 쓰지 않고 이름만 쓴다. 옮기지 않은 것은 이유별로 묶는다.

    Data and grouping: `markdown.carry_groups` (uncapped counts, capped rows). The English twin is
    `markdown.carry_lines`. A requester's guide names no setting and no server path. Contract: docs/INTERFACES.md
    "v2.1z-do"."""
    if not carry_recorded(r):
        return []
    c = r.conversion
    n = carried_counts(r)
    module = f"모듈({md_span(c.own_module, 200)})" if str(c.own_module or "").strip() else "boot 모듈"
    groups = carry_groups(r)
    scanned = [g for g in groups if g[0] in CARRY_IN_RESULT]
    left = [g for g in groups if g[0] not in CARRY_IN_RESULT]
    L: list[str] = []
    if any(n.values()) or scanned:
        kinds = carried_class_kinds(r)
        if kinds is None:
            L += [f"### {CARRIED_TITLE_KO}", "",
                  "원본 프로젝트가 직접 만든 클래스와 설정 가운데 옛 프레임워크와 얽히지 않은 것을 결과 프로젝트에 옮겼습니다. "
                  "옮길 때 클래스의 내용은 바꾸지 않았습니다.", ""]
        else:
            # 옮겨 쓰기를 반영했으면 바꾸지 않았다는 말은 그대로 옮긴 클래스에만 한다
            L += [f"### {CARRIED_TITLE_KO}", "",
                  "원본 프로젝트가 직접 만든 클래스와 설정 가운데 옛 프레임워크와 얽히지 않은 것을 결과 프로젝트에 옮겼고, "
                  "그대로 옮긴 클래스는 내용을 바꾸지 않았습니다. 빌드가 성공한 뒤 LLM이 다시 작성하거나 함께 넣은 클래스도 "
                  f"있습니다. 그 클래스들은 「{PORT_TITLE_KO}」에 따로 적었습니다.", ""]
        if n["classes"] and kinds is not None:
            L.append(f"- Java 클래스 {n['classes']}개({class_kinds_ko(kinds)}): {module}의 `src/main/java` 아래에 "
                     "패키지에 맞춰 두었습니다.")
        elif n["classes"]:
            L.append(f"- Java 클래스 {n['classes']}개: {module}의 `src/main/java` 아래에 원래 패키지 그대로 두었습니다.")
        libs = [str(x) for x in (c.carried_libraries or []) if str(x).strip()]
        if n["libraries"] or libs:
            line = f"- 라이브러리 {max(n['libraries'], len(libs))}개: 원본 pom에 선언된 의존성을 {module}의 pom에 넣었습니다."
            if libs:
                shown = ", ".join(md_span(x, 200) for x in libs[:CARRY_LIBRARIES_MAX_KO])
                more = f" 외 {len(libs) - CARRY_LIBRARIES_MAX_KO}개" if len(libs) > CARRY_LIBRARIES_MAX_KO else ""
                line += f" 넣은 의존성: {shown}{more}"
            L.append(line)
        imports = [str(x) for x in (c.context_imports or []) if str(x).strip()]
        if n["context_files"] or imports:
            line = (f"- Spring Bean 설정 파일 {n['context_files']}개(Bean {n['beans']}개): {module}의 클래스패스로 "
                    "옮겼습니다." + bean_java.carried_tail_ko(r, "아래"))
            if imports:
                line += (" 애플리케이션 클래스가 `@ImportResource`로 다음 위치를 불러옵니다: "
                         + ", ".join(md_span(x, 300) for x in imports) + ". 기존 XML 설정처럼 같은 이름의 Bean은 나중 "
                         "정의가 앞의 정의를 덮어쓰도록 해 두었습니다.")
            L.append(line)
        if n["aliases"]:
            L.append(f"- 뺀 Bean의 이름을 계속 쓸 수 있도록 별칭(alias) {n['aliases']}개를 넣었습니다.")
        if n["properties"]:
            L.append(f"- properties 파일 {n['properties']}개: Bean 설정 파일이 읽는 파일을 같은 클래스패스로 옮겼습니다.")
        res_files, res_logging = resource_paths(r)
        if n["resources"]:
            line = (f"- 그 밖의 클래스패스 파일 {n['resources']}개: Bean 설정 파일이 이름을 적지 않은, 프로젝트의 클래스패스 "
                    f"폴더에 있던 파일을 {module}의 같은 클래스패스 경로에 그대로 옮겼습니다.")
            if res_files:
                shown = ", ".join(md_span(x, 200) for x in res_files[:CARRY_RESOURCES_MAX_KO])
                rest = n["resources"] - min(len(res_files), CARRY_RESOURCES_MAX_KO)
                line += f" 옮긴 파일: {shown}" + (f" 외 {rest}개." if rest > 0 else ".")
            L.append(line)
        jars = [str(x) for x in (getattr(c, "carried_jars", None) or []) if str(x).strip()]
        if n["jars"] or jars:
            line = (f"- 프로젝트 안 jar {max(n['jars'], len(jars))}개: 어떤 pom에도 선언되지 않고 프로젝트 폴더에 들어 있던 "
                    f"jar를 {module}의 `lib` 폴더에 그대로 복사했습니다.")
            if jars:
                shown = ", ".join(md_span(x, 200) for x in jars[:CARRY_LIBRARIES_MAX_KO])
                more = f" 외 {len(jars) - CARRY_LIBRARIES_MAX_KO}개" if len(jars) > CARRY_LIBRARIES_MAX_KO else ""
                line += f" 복사한 jar: {shown}{more}."
            rest = "최종 빌드 뒤에 지웠습니다" if unused_rows(r) else "연결하지 않은 채 그 폴더에 둡니다"
            line += (f" 빌드에는 결과 프로젝트의 클래스가 쓰는 jar만 연결하고, 나머지는 {rest}. 연결한 "
                     "jar가 있으면 「확인해 주세요」의 「프로젝트에 포함된 jar」 항목에 적혀 있습니다.")
            L.append(line)
        L.append("")
        if res_logging:
            L += ["로그 설정 파일(" + ", ".join(md_span(x, 200) for x in res_logging) + ")도 적힌 그대로 옮겼습니다. 이 "
                  "파일이 가리키는 클래스나 경로(결과 프로젝트에 없는 라이브러리의 클래스, 예전 서버의 폴더 등)는 결과에 없을 수 "
                  "있으니, 처음 시작할 때 로그가 어디에 남는지 확인해 주세요.", ""]
        if n["resources"]:
            L += ["옮긴 Bean 설정 파일, properties 파일, 그 밖의 클래스패스 파일에 적힌 값은 비밀번호까지 올린 파일 그대로 "
                  "결과에 들어 있습니다. 결과 프로젝트도 올린 프로젝트와 같은 방법으로 다뤄 주세요.", ""]
        elif settings_carried(r):
            L += ["옮긴 Bean 설정 파일과 properties 파일에 적힌 값은 비밀번호까지 올린 파일 그대로 결과에 들어 있습니다. 결과 "
                  "프로젝트도 올린 프로젝트와 같은 방법으로 다뤄 주세요.", ""]
        if n["classes"]:
            L += ["옮긴 클래스가 클래스패스 폴더가 아닌 다른 폴더나 서버의 경로에서 읽는 파일은 옮기지 않았고 어느 목록에도 "
                  "없습니다. 그런 파일은 원본 프로젝트에 있습니다.", ""]
        for g in scanned:
            group = _carry_group_ko(*g)
            if g[0] == "class:not-scanned" and getattr(c, "forced", False) and len(group) > 2:
                # 서비스 정의로 만든 컨트롤러가 없는 실행이다. 겹칠 수 있는 것은 새로 만든 화면 컨트롤러뿐이다
                head, _, _ = group[2].partition(" 원본 화면 주소를 받는 컨트롤러는")
                pages = int(conversion_counts(r).get("pages", 0) or 0)
                group[2] = head + (" JSP 화면을 보여 주려고 새로 만든 화면 컨트롤러가 있으니, 그 컨트롤러와 같은 주소를 "
                                   "받는지 확인한 뒤 등록해 주세요." if pages > 0 else "")
            L += group
        L += ["**애플리케이션은 시작해 보지 않았습니다.** 옮긴 클래스와 Bean 설정이 실제로 동작하는지는 애플리케이션을 "
              "시작해야 알 수 있습니다. "
              + ("시작하기 전에 위의 Bean이 두 번 등록되는 클래스부터 정리해 주세요. "
                 if any(g[0] == CARRY_REGISTERED_TWICE for g in scanned) else "")
              + ("시작할 때 Bean을 만들지 못하면 보통 넷 가운데 하나입니다. 결과 프로젝트에 없는 라이브러리, 새 버전에서 "
                 "없어진 클래스, 원래 서버에서 받던 값(JNDI, 시스템 속성, 프로젝트 밖의 파일), 아래 목록의 Bean을 "
                 "`@Autowired`, `@Qualifier`, `@Resource`로 주입받는 옮긴 클래스입니다. " if left else
                 "시작할 때 Bean을 만들지 못하면 보통 셋 가운데 하나입니다. 결과 프로젝트에 없는 라이브러리, 새 버전에서 "
                 "없어진 클래스, 원래 서버에서 받던 값(JNDI, 시스템 속성, 프로젝트 밖의 파일)입니다. ")
              + ("오류 메시지에 나온 Bean과 클래스 이름으로 아래 목록을 먼저 찾아 보고, 없으면 원본 pom과 원본 설정 파일을 "
                 "확인해 주세요." if left else "오류 메시지에 나온 Bean과 클래스 이름으로 원본 pom과 원본 설정 파일을 확인해 "
                 "주세요."), ""]
    if left:
        total = carry_left_total(r)
        shown = sum(len(rows) for _, _, rows in left)
        lead = (f"원본에 있었지만 결과 프로젝트에 넣지 않은 것이 {total}건 있습니다. 이유별로 묶었고, 값은 적지 않고 이름만 "
                "적었습니다.")
        if shown < total:
            lead += f" 보고서에는 {shown}건만 이름을 적고 나머지는 개수만 적었습니다. 전체 목록은 운영 담당자에게 요청해 주세요."
        L += [f"### {LEFT_TITLE_KO}", "", lead, ""]
        for g in left:
            L += _carry_group_ko(*g, port_tried=port_ran(r))
    return L


# ---- 프레임워크를 쓰던 클래스를 옮겨 쓴 결과 ---------------------------------------------------------
PORT_TITLE_KO = "프레임워크를 쓰던 클래스를 옮겨 쓴 결과"
PORT_CHECK_KO = "동작 확인 필요"              # 결과에 새로 들어온 클래스 목록의 이름
# 옮겨 쓰지 못한 이유마다 (제목, 무슨 뜻이고 무엇을 하면 되는지). 모르는 이유는 코드를 그대로 쓴다
PORT_LEFT_WHY_KO: dict[str, tuple[str, str]] = {
    "rolled-back": ("다시 작성했지만 결과에 남기지 않은 클래스",
                    "이 단계에서 LLM이 다시 작성했거나 그와 함께 넣으려던 클래스입니다. 단계를 되돌렸거나 결과에 넣기 전에 "
                    "단계가 끝나서 결과에 남기지 않았습니다. 까닭은 위 문단에 적었습니다."),
    "blocked": ("LLM이 옮겨 쓸 수 없다고 답한 클래스",
                "프레임워크 없이는 같은 동작을 지킬 수 없다고 LLM이 판단했습니다. 클래스마다 LLM이 밝힌 이유를 적었습니다."),
    "no-answer": ("LLM의 답을 받지 못한 클래스",
                  "LLM이 쓸 수 있는 답을 주지 않았습니다. 다시 신청하면 옮겨 쓸 수도 있습니다."),
    "invalid-answer": ("LLM의 답을 쓸 수 없었던 클래스",
                       "LLM의 답이 정해진 형식에 맞지 않았거나, 만들면 안 되는 위치에 파일을 만들려고 했습니다. 다시 물어도 "
                       "마찬가지여서 넣지 않았습니다."),
    "still-uses-framework": ("다시 작성해도 프레임워크를 쓰는 클래스",
                             "LLM이 다시 작성한 코드에도 옛 프레임워크의 클래스나 결과에 없는 클래스가 남아 있어 넣지 "
                             "않았습니다."),
    "bean-mismatch": ("Bean 설정과 맞지 않게 된 클래스",
                      "다시 작성한 클래스에 Bean 설정 파일이 쓰는 속성, 생성자, 메서드나 원본에 있던 public setter가 빠져 "
                      "있어 넣지 않았습니다."),
    "needs-left-class": ("옮겨 쓰지 못한 클래스를 쓰는 클래스",
                         "이 클래스가 쓰는 다른 클래스를 옮겨 쓰지 못해 함께 남겼습니다. 그 클래스를 먼저 옮기면 이 클래스도 "
                         "옮길 수 있습니다."),
    "build-failed": ("빌드를 통과하지 못한 클래스",
                     "다시 작성한 코드를 넣고 빌드했더니 컴파일 오류가 나서 뺐습니다."),
    "collision": ("같은 경로에 이미 파일이 있는 클래스",
                  "결과 프로젝트의 같은 경로에 이미 다른 파일이 있어 넣지 않았습니다. 두 파일을 비교해 주세요."),
    "not-asked-cap": ("한 번에 맡길 수 있는 수를 넘은 클래스",
                      "한 번 실행에 LLM에 맡기는 클래스 수에 한도가 있어 묻지 않았습니다."),
    "not-asked-size": ("파일이 커서 맡기지 않은 클래스", "원본 파일이 너무 커서 LLM에 맡기지 않았습니다."),
    "not-asked-unreadable": ("읽지 못해 맡기지 않은 클래스", "원본 파일의 글자를 읽지 못해 LLM에 맡기지 않았습니다."),
    "not-asked-masked": ("보내면 안 되는 값이 있어 맡기지 않은 클래스",
                         "원본 소스에 LLM에 보내지 않는 값(주소 안에 든 비밀번호 같은 값)이 있어 이 클래스는 LLM에 보내지 "
                         "않았습니다. 그 값을 빼고 다시 작성하면 그 값이 아무 표시 없이 사라지기 때문입니다. "
                         "클래스를 직접 다시 작성하고, 그 값은 소스에서 빼서 애플리케이션 설정이나 비밀 값 저장소로 옮겨 "
                         "주세요."),
    "not-asked-budget": ("LLM 호출 한도로 맡기지 않은 클래스",
                         "이번 실행에 쓸 수 있는 LLM 호출을 모두 써서 묻지 않았습니다."),
    "not-asked-time": ("시간이 모자라 맡기지 않은 클래스",
                       "실행 시간 한도에 가까워졌거나 실행을 멈추라는 요청이 있어 묻지 않았습니다."),
}
# 하지 않았거나 되돌린 까닭. 뒤에 「~했습니다」가 오도록 「~해서」로 끝낸다
PORT_REASON_KO = {
    "no-llm": "이번 실행에서는 LLM을 쓸 수 없어서",
    "no-view": "다시 작성하는 데 필요한 원본 사본이 남아 있지 않아서",
    "view-differs": "원본을 다시 읽은 결과가 전환할 때와 달라서",
    "layout-changed": "전환 뒤 단계에서 옮긴 파일의 위치가 바뀌어서",
    "tree-dirty": "결과 프로젝트에 저장되지 않은 변경이 있어서",
    "recarry-failed": "원본을 다시 읽다가 오류가 나서",
    "build-not-passed": "최종 빌드가 성공하지 않아서",
    "stopped": "실행이 중간에 멈춰서",
    "time-budget": "실행 시간 한도에 가까워져서",
    "build-failed": "다시 작성한 클래스를 넣은 빌드가 세 번째에도 통과하지 못했거나 빌드를 실행할 수 없어서",
    "build-unclear": "다시 작성한 클래스를 넣은 빌드에서 오류가 났는데 그 오류가 어느 클래스 때문인지 가릴 수 없어서",
    "apply-failed": "결과 프로젝트에 파일을 넣다가 오류가 나서",
    "commit-failed": "바꾼 내용을 저장하다가 오류가 나서",
    "rollback-failed": "바꾼 내용을 되돌리다가 오류가 나서",
}
# 다시 작성하지 않고 넣은 방법
PORT_HOW_KO = {
    "unchanged": "원본 그대로 옮겼습니다.",
    "renamed": "원본에서 javax 이름만 jakarta 이름으로 바꿨습니다.",
    "adapted": ("결과에 넣은 뒤 컴파일 오류가 나서 LLM이 컴파일되도록 고쳤습니다. LLM이 손댄 클래스이니 동작도 확인해 "
                "주세요."),
}
_PORT_UNCONFIRMED_LINE = re.compile(r"^framework conversion: the tree could not be put back to commit "
                                    r"(?P<sha>[0-9a-f]+) after the LLM rewrite")


# 프레임워크 jar에서 아무것도 읽지 못한 실행에 붙이는 한 줄
PORT_FACTS_UNREAD_KO = ("- 프레임워크 jar를 읽지 못해 프레임워크 클래스의 시그니처와 내용을 LLM에 보여 주지 못했습니다. LLM은 "
                        "원본 소스만 보고 옮겨 썼습니다. 다시 작성한 클래스가 있다면 프레임워크가 해 주던 일을 추측으로 "
                        "옮겼을 수 있으니 원본과 꼭 비교해 주세요.")


def _port_names_ko(values: list[str]) -> str:
    shown = ", ".join(md_span(x, 200) for x in values[:PORT_LIST_MAX])
    return shown + (f" 외 {len(values) - PORT_LIST_MAX}개" if len(values) > PORT_LIST_MAX else "")


def _port_row_ko(row: dict) -> list[str]:
    """새로 들어온 클래스 하나를 목록으로 만든다. LLM이 쓴 문장은 이스케이프해서 그대로 보이게 한다."""
    L = [f"- {md_span(row['name'], 200)}"]
    if row["file"]:
        L.append(f"  - 결과 파일: {md_span(row['file'], 200)}")
    if row["how"] != "ported":
        L.append("  - 넣은 방법: " + (PORT_HOW_KO.get(row["how"]) or f"분류 {md_span(row['how'] or '-', 40)}"))
    if row["helpers"]:
        L.append(f"  - 함께 만든 파일: {_port_names_ko(row['helpers'])}")
    if row["beans"]:
        L.append(f"  - 다시 넣은 Bean: {_port_names_ko(row['beans'])}")
    if row["registration"]:
        L.append("  - **직접 등록 필요**: 옛 프레임워크가 직접 호출하던 클래스입니다. 다시 작성했지만 아무 곳에도 등록하지 "
                 "않았으니, 이 일이 필요하면 직접 등록해 주세요. LLM의 설명: " + llm_text(row["registration"], PORT_TEXT_MAX))
    if row["assumptions"]:
        L.append("  - LLM이 밝힌 가정:")
        L += [f"    - {llm_text(a, PORT_TEXT_MAX)}" for a in row["assumptions"][:PORT_ASSUMPTIONS_MAX]]
        if len(row["assumptions"]) > PORT_ASSUMPTIONS_MAX:
            L.append(f"    - 외 {len(row['assumptions']) - PORT_ASSUMPTIONS_MAX}개")
    elif row["how"] == "ported":
        L.append("  - LLM이 밝힌 가정: 없음")
    if row.get("members_not_shown"):
        L.append("  - 내용을 LLM에 보여 주지 못한 프레임워크 멤버: " + port_members(row["members_not_shown"], " 외 {n}개")
                 + ". 이 부분은 추측으로 옮겼을 수 있습니다. 원본과 꼭 비교해 주세요.")
    return L


# 되돌리지 못한 실행(unconfirmed)의 rolled-back 묶음. 클래스가 넘겨드린 파일에 남아 있을 수 있다
ROLLED_BACK_UNCONFIRMED_KO = (
    "결과에서 빼려고 한 클래스",
    "이 단계에서 LLM이 다시 작성했거나 그와 함께 넣으려던 클래스입니다. 결과에서 빼려고 했지만 프로젝트를 되돌리지 "
    "못해서, 넘겨드린 파일에 남아 있을 수 있습니다. 위 문단을 먼저 확인해 주세요.")


def _port_left_ko(why: str, rows: list[dict], status: str = "") -> list[str]:
    """LLM이 다시 작성하지 못해 결과에 넣지 않은 클래스를 같은 이유끼리 묶은 한 묶음을 쓴다.
    이유의 제목과 설명 뒤에 클래스를 한 줄씩 쓴다. 먼저 옮겨야 하는 클래스나 LLM이 밝힌 이유가 있으면 덧붙인다.
    모르는 이유 코드는 코드 그대로 보여 준다."""
    known = PORT_LEFT_WHY_KO.get(why)
    if why == "rolled-back" and status == "unconfirmed":
        known = ROLLED_BACK_UNCONFIRMED_KO
    L = ([f"**{known[0]} ({len(rows)}개)**", "", known[1], ""] if known
         else [f"**분류 {md_span(why or '-', 60)} ({len(rows)}개)**", ""])
    for x in rows:
        line = f"- {md_span(x['name'], 200)}"
        if x["note"] and why == "needs-left-class":
            line += f" (먼저 옮겨야 하는 클래스: {md_span(x['note'], 200)})"
        elif x["note"]:
            line += (" (LLM이 밝힌 이유: " if why == "blocked" else " (참고: ") + llm_text(x["note"], PORT_TEXT_MAX) + ")"
        L.append(line)
    return L + [""]


def port_lines(r: RunReport) -> list[str]:
    """프레임워크를 쓰던 클래스를 LLM으로 옮겨 쓴 결과를 소제목 하나로 만든다. 기록이 없으면 빈 목록을 반환한다.
    반영했으면 새로 들어온 클래스마다 동작을 확인할 것을, 아니면 무슨 일이 있었는지를 한 문단으로 적는다.

    Data: `markdown.port_counts` (sentences), `port_rows` / `port_left_groups` (lists). A rolled-back or skipped
    rewrite is never worded as a failure of the run. The English twin is `markdown.port_lines`. Contract:
    docs/INTERFACES.md "v2.1z-dp" part 5."""
    if not port_recorded(r):
        return []
    c = r.conversion
    status = str(c.port_status).strip()
    code = str(c.port_reason or "").strip()
    n = port_counts(r)
    rows = port_rows(r)
    shown, total, left_shown, left_total = port_shown_totals(r)
    without = ("사내 규정 전환은 끝났고, 결과 프로젝트는 옛 프레임워크를 쓰던 클래스를 뺀 전환 결과 그대로입니다. 빠진 "
               f"클래스는 「{LEFT_TITLE_KO}」에도 있습니다. 하던 일이 필요하면 프레임워크 없이 직접 작성해 주세요.")
    why = PORT_REASON_KO.get(code) or (f"까닭({md_span(code, 60)}) 때문에" if code else "")
    L = [f"### {PORT_TITLE_KO}", ""]
    if port_facts_unread(r):
        # 이유 코드는 기록과 로그에만 남긴다. 신청자에게는 같은 문장 하나로 알린다
        L += [PORT_FACTS_UNREAD_KO, ""]
    if status == "applied":
        lead = (f"옛 프레임워크를 써서 결과 프로젝트에 넣지 못했던 클래스 {n['candidates']}개 가운데 {n['ported']}개를 "
                "LLM이 프레임워크 없이 다시 작성해 넣었습니다.")
        if n["unlocked"]:
            lead += f" 이와 함께 옮길 수 있게 된 클래스 {n['unlocked']}개도 넣었습니다."
        if n["beans"]:
            lead += f" 이 클래스들의 Bean 정의 {n['beans']}개도 다시 넣었습니다."
        lead += " 이렇게 넣은 상태로 최종 빌드가 성공했습니다."
        L += [lead, "",
              "**애플리케이션은 시작해 보지 않았습니다.** 빌드가 성공했다는 것은 컴파일이 된다는 뜻이고, 원래와 똑같이 "
              f"동작한다는 뜻은 아닙니다. 아래 목록의 클래스는 모두 동작을 확인해 주세요. 클래스마다 적은 LLM의 가정은 "
              "LLM이 스스로 적은 내용이고 sbmig가 확인한 사실이 아닙니다. 옛 프레임워크가 해 주던 일을 어떻게 "
              "가정했는지 원본과 비교해 봐 주세요.", "", f"**{PORT_CHECK_KO}**", ""]
        ported = [x for x in rows if x["how"] == "ported"]
        brought = [x for x in rows if x["how"] != "ported"]
        if ported:
            L += ["LLM이 다시 작성한 클래스입니다.", ""]
            for x in ported:
                L += _port_row_ko(x)
            L.append("")
        if brought:
            L += ["옛 프레임워크를 직접 쓰지는 않았지만, 결과에 없던 클래스를 쓰고 있어서 함께 남았던 클래스입니다. 위 "
                  "클래스를 결과에 넣으면서 이 클래스들도 넣을 수 있게 되었습니다.", ""]
            for x in brought:
                L += _port_row_ko(x)
            L.append("")
        if total > shown:
            L += [f"이번에 결과에 넣은 클래스 {total}개 가운데 {shown}개만 적었습니다. 전체 목록은 운영 담당자에게 요청해 주세요.",
                  ""]
        if not_restored_count(r):
            L += [f"Bean 정의 {not_restored_count(r)}개는 클래스는 결과에 들어왔지만, 정의하던 설정 파일이 전환 뒤에 바뀌어 "
                  f"다시 넣지 않았습니다. 「{LEFT_TITLE_KO}」에서 이 Bean 정의를 확인하고 직접 "
                  "넣어 주세요.", ""]
    elif status == "unconfirmed":
        m = next((m for m in (_PORT_UNCONFIRMED_LINE.match(str(x)) for x in r.manual_followups or []) if m), None)
        text = ("LLM이 다시 작성한 클래스를 되돌리는 중에, 프로젝트를 다시 작성하기 전 상태로 되돌리지 못했습니다. 그래서 "
                "결과는 어느 빌드로도 확인되지 않았고, 이번 실행은 성공이 아닙니다.")
        text += (f" 다시 작성하기 전의 프로젝트는 커밋 {md_span(m.group('sha'), 60)}에 있습니다. 결과를 쓰기 전에 그 커밋과 "
                 "비교해 주세요." if m else " 결과를 쓰기 전에 빌드해 확인해 주세요.")
        text += (" 옮긴 코드와 옮기지 않은 코드를 적은 다른 절은 다시 작성하기 전의 프로젝트를 기준으로 합니다. 하지만 결과 "
                 "파일에는 LLM이 다시 작성한 클래스가 남아 있을 수 있습니다.")
        L += [text, ""]
    elif status == "rolled-back":
        L += [((why + " ") if why else "") + "LLM이 다시 작성한 클래스는 결과에 남기지 않았습니다. " + without, ""]
    elif status == "nothing" and why and not n["asked"]:
        # 멈추라는 요청이나 시간 한도로 한 클래스도 묻지 못했다
        L += [f"옛 프레임워크를 쓰던 클래스를 LLM으로 다시 작성하려 했지만, {why} 한 클래스도 LLM에 맡기지 못했습니다. "
              + without, ""]
    elif status == "nothing" and why:
        L += [f"옛 프레임워크를 쓰던 클래스를 LLM으로 다시 작성하려 했습니다. LLM에 클래스 {n['asked']}개를 맡겼지만 결과에 "
              f"넣을 수 있게 다시 작성된 클래스가 없었고, {why} 나머지 클래스는 맡기지 못했습니다. " + without, ""]
    elif status == "nothing":
        asked = (f"LLM에 클래스 {n['asked']}개를 맡겼지만 " if n["asked"] else "")
        L += [f"옛 프레임워크를 쓰던 클래스를 LLM으로 다시 작성하려 했습니다. {asked}결과에 넣을 수 있게 다시 작성된 클래스가 "
              "없었습니다. " + without, ""]
    elif status == "skipped":
        L += [((why + " ") if why else "") + "옛 프레임워크를 쓰던 클래스를 LLM으로 다시 작성하지 않았습니다. " + without, ""]
    else:
        L += [f"옛 프레임워크를 쓰던 클래스를 LLM으로 다시 작성하는 단계의 결과는 {md_span(status, 40)}입니다. " + without, ""]
    groups = port_left_groups(r)
    if groups:
        lead = (f"되돌리려던 클래스와 옮겨 쓰지 못한 클래스는 {left_total}개입니다. 이유별로 묶었습니다."
                if status == "unconfirmed" else
                f"옮겨 쓰지 못해 결과 프로젝트에 넣지 않은 클래스는 {left_total}개입니다. 이유별로 묶었습니다.")
        if left_total > left_shown:
            lead += f" 보고서에는 {left_shown}개만 적었습니다. 전체 목록은 운영 담당자에게 요청해 주세요."
        L += [lead, ""]
        for g in groups:
            L += _port_left_ko(*g, status=status)
    return L


TWICE_LEAD_KO = "Bean이 두 번 등록되는 클래스"


def registered_twice_item(r: RunReport) -> Optional[str]:
    """옮긴 클래스 가운데 Bean이 두 번 등록되는 것이 있으면 확인 항목을 만든다. 없으면 None을 반환한다."""
    if not carry_recorded(r):
        return None
    n = sum(k for key, k, _ in carry_groups(r) if key == CARRY_REGISTERED_TWICE)
    if not n:
        return None
    return (f"**{TWICE_LEAD_KO} {n}건** — 결과 프로젝트에 옮긴 클래스 가운데 Bean이 두 번 등록되어 애플리케이션이 "
            f"시작하지 않을 수 있는 클래스가 있습니다. 시작하기 전에 위 「{CARRIED_TITLE_KO}」에서 클래스마다 어노테이션과 "
            "Bean 정의 가운데 하나를 지워 주세요.")


def port_unconfirmed_item(r: RunReport) -> Optional[str]:
    """옮겨 쓴 클래스를 되돌린 뒤 프로젝트를 되돌리지 못한 실행의 확인 항목을 만든다. 그런 실행이 아니면 None을 반환한다."""
    c = getattr(r, "conversion", None)
    if "convert-port-unconfirmed" not in (r.flags or []) and \
            str(getattr(c, "port_status", "") or "").strip() != "unconfirmed":
        return None
    m = next((m for m in (_PORT_UNCONFIRMED_LINE.match(str(x)) for x in r.manual_followups or []) if m), None)
    where = (f" 다시 작성하기 전의 프로젝트는 커밋 {_code(m.group('sha'))}에 있습니다. 결과를 쓰기 전에 그 커밋과 비교하거나, "
             "결과를 빌드해 확인해 주세요." if m else " 결과를 쓰기 전에 빌드해 확인해 주세요.")
    return (f"**{UNCONFIRMED_LEAD}** — 최종 빌드가 성공한 뒤 옛 프레임워크를 쓰던 클래스를 LLM으로 다시 작성했다가 "
            "되돌렸는데, 프로젝트를 다시 작성하기 전 상태로 되돌리지 못했습니다. 그래서 결과는 어느 빌드로도 확인되지 "
            "않았고, 이번 실행은 성공이 아닙니다." + where)


def framework_conversion_lines(r: RunReport) -> list[str]:
    """사내 규정으로 전환한 실행의 절을 만든다. 전환하지 않은 실행이면 빈 목록을 반환한다.
    머리 표 바로 아래에 둔다. 만든 프로젝트, 개수 표, 그 뒤에 한 일, DB 연결, 확인 항목을 담는다.

    Data: `RunReport.conversion` (`sbmig/loop/convert.py conversion_info`). The English twin is
    `markdown.framework_conversion_lines`. `converted=False` gives no section (the hand-over line says so)."""
    if not converted(r):
        return []
    c = r.conversion
    name = md_text(c.framework, 80) if str(c.framework or "").strip() else ""
    fw = f"{name} 프레임워크" if name else "사내 프레임워크"
    L = [f"## {_conv_title(r)}", ""]
    if getattr(c, "forced", False):
        # 서비스 XML과 SQL 파일이 없는 프로젝트다. 서비스 정의로 만든 것이 없다고 먼저 쓴다
        screens, scripts = forced_screen_counts(r)
        L += [(f"{fw}로 만든 프로젝트를 사내 규정의 Spring Boot 프로젝트로 새로 만들었습니다. 결과 프로젝트에는 {fw}가 "
               f"남아 있지 않습니다. 이 프로젝트에는 {fw}의 서비스 XML도 SQL 파일도 없어서 서비스 정의로 만든 코드는 "
               "없습니다. 대신 프로젝트의 클래스, 라이브러리, Bean 설정" + (", 화면 파일" if screens else "")
               + "을 옮겨 Spring Boot 프로젝트로 만들었습니다. " + (_own_classes_ko(r) + " " if carry_recorded(r) else "")
               + _forced_controllers_ko(r) + _forced_screens_ko(screens, scripts)).rstrip(), ""]
    else:
        L += [f"{fw}로 만든 프로젝트를 사내 규정의 Spring Boot 프로젝트로 새로 만들었습니다. 결과 프로젝트에는 {fw}가 "
              "남아 있지 않습니다. " + _lead_classes_ko(r) + " 화면 파일(JSP, JS, CSS, 이미지)은 복사하고, 그 안의 ajax 호출 "
              "주소와 JSP 경로를 새 구조에 맞게 고쳤습니다.", ""]
    top = names_top_pom(c)
    if top:
        # 루트 pom이 없는 프로젝트다. 이름을 가져온 최상위 pom을 쓴다
        L += [f"패키지와 프로젝트 이름은 {md_span(top, 200)}에서 가져왔습니다.", ""]
    pom_only = [str(p) for p in getattr(c, "pom_only", None) or [] if str(p)]
    if pom_only:
        # 이름을 고를 때 뺀 pom이다. 같은 사실을 「참고」에도 쓰지만 여기서는 전환 결과의 일부로 쓴다
        # pom마다 한 줄씩 쓴다. 여러 경로를 이으면 문장이 pom 하나를 말하는 꼴이 된다. 줄이 한 문단으로 붙지 않게 목록으로 쓴다
        L += [f"- {md_span(p, 200)}: 이 pom이 있는 폴더에는 pom 파일만 있어 빌드할 것이 없으므로 이번 실행에서 뺐습니다. "
              "만든 프로젝트에는 들어 있지 않습니다." for p in pom_only] + [""]
    facts = []
    if c.project:
        facts.append(f"- 프로젝트 이름: {md_span(c.project, 200)}")
    if c.package:
        facts.append(f"- 기본 패키지: {md_span(c.package, 200)}")
    if c.modules:
        facts.append(f"- 모듈: {', '.join(md_span(m, 200) for m in c.modules)}")
    if facts:
        L += facts + [""]
    counts = conversion_counts(r)
    rows = [(label, counts[k]) for k, label in CONVERT_COUNTS_KO if k in counts]
    if rows:
        L += ["| 전환한 것 | 개수 |", "|---|---|"] + [f"| {label} | {n} |" for label, n in rows] + [""]
    after = _after_sentence(r) + " 이 문서의 나머지 내용은 모두 만든 프로젝트에 대한 것입니다."
    if r.code_changes:
        after += " 「코드 수정 내역」에는 전환으로 만든 파일이 아니라 그 뒤에 바뀐 내용만 있습니다."
    L += [after, ""]
    L += _db_lines(c.datasource, settings_carried(r), getattr(c, "datasource_kept", None) or {}, kept_placeholders(r),
                   carried_counts(r)["libraries"] > 0)
    L += carry_lines(r)
    L += port_lines(r)
    L += web_xml_left_lines(r)
    L += conversion_check_lines(r)
    L += _plain_list("노출하지 않은 주소",
                     "화면에서 부르지 않는 기능이라 주소를 만들지 않은 것들입니다. 화면에서 404 오류가 나면 이 목록을 먼저 봐 "
                     "주세요.", [u for u in (c.unexposed or []) if not no_address(u)], _unexposed_line)
    L += _plain_list("주소가 없는 서비스 기능",
                     "생성한 서비스 클래스에는 있지만 화면에서 부를 주소가 없는 기능입니다. 화면에서 이 기능이 필요하면 그 "
                     "서비스의 컨트롤러에 주소를 직접 추가해 주세요.", [u for u in (c.unexposed or []) if no_address(u)],
                     _no_address_line, NO_ADDRESS_MAX)
    placed, not_read = split_skipped(c.skipped)
    L += _plain_list(PLACED_TITLE_KO, "Maven 설정이나 웹 폴더로는 결과에 둘 곳이 정해지지 않아, 패키지 선언이나 파일 경로, "
                     "파일 이름을 보고 둘 곳을 정한 파일입니다. 줄마다 어떻게 두었는지 적었으니, 결과 프로젝트에서 알맞은 "
                     "곳에 들어갔는지 확인해 주세요.", placed, lambda x: f"- {md_text(tr_line(LANG, x), 400)}")
    # 한국어 문장이 있는 줄은 옮겨 쓰고, 없는 줄만 원문 그대로 둔다
    said = [tr_line(LANG, x) for x in not_read]
    raw = sum(1 for x, k in zip(not_read, said) if k == str(x))
    lead = "전환하면서 읽지 않았거나 결과에 넣지 않은 파일입니다."
    if raw == len(said):
        lead += " 이유는 원문 그대로 적었습니다."
    elif raw:
        lead += " 한국어로 옮기지 못한 이유는 원문 그대로 적었습니다."
    L += _plain_list("읽지 않은 파일", lead, said)
    # 주소 중복은 「확인해 주세요」에 한국어 항목으로 이미 있다
    errors = [e for e in (c.errors or []) if not _DUPLICATE_ERROR_RE.search(str(e))]
    L += _plain_list("전환 중 남은 오류", "전환하면서 처리하지 못한 오류입니다. 원문 그대로 적었습니다.", errors)
    return L


# ------------------------------------------------------------------------------------------------ 프레임워크 업그레이드
UPGRADE_LIST_MAX = 20                         # 불러오는 XML, 없앤 파일, 남은 오류의 최대 줄 수
# 업그레이드 결과의 개수 키(sbmig.fwupgrade.model.COUNT_KEYS)와 표에 쓸 이름. 이 순서대로 보여 준다
UPGRADE_COUNTS_KO = (
    ("poms", "바꾼 pom"), ("family_versions", "올린 프레임워크 버전"),
    ("managed_versions", "Spring Boot BOM에 맡긴 버전"), ("context_files", "애플리케이션 컨텍스트 XML 파일"),
    ("beans_removed", "프레임워크가 직접 등록하게 되어 없앤 Bean"), ("beans_kept", "XML에 남긴 Bean"),
    ("dispatcher_files", "dispatcher 설정 파일"), ("dispatcher_carried", "옮겨서 불러오는 dispatcher 설정 파일"),
    ("registrations", "등록한 필터, 서블릿, 리스너"), ("properties", "`application.properties`에 쓴 설정"),
    ("xml_fixes", "남긴 XML에서 고친 곳"), ("namespaces", "네임스페이스를 넣은 파일"),
    ("logback_fixes", "logback 설정에서 고친 곳"), ("files_written", "새로 쓰거나 고친 파일"),
    ("files_removed", "없앤 파일"), ("newer_pins_kept", "Spring Boot BOM보다 높게 지정해 그대로 둔 버전"),
    ("mapping_orders", "순서(order)를 정해 준 주소 매핑 Bean"),
    ("classifiers_removed", "지운 프레임워크 jar 구분자(classifier)"),
    ("classifiers_kept", "확인이 필요해 그대로 둔 프레임워크 jar 구분자(classifier)"),
    ("groups_changed", "공식 groupId로 바꾼 프레임워크 선언"),
)
# 확인 항목 묶음. (코드, 제목, 무슨 뜻이고 무엇을 하면 되는지 한 문장). 이 순서대로 보여 준다
UPGRADE_GROUPS_KO = (
    ("CONFIG_PATH", "실행 환경의 설정 경로와 라이선스",
     "애플리케이션을 실행할 때 프레임워크 설정 파일이 있는 폴더(`-DCONFIG_PATH`)를 지정해야 하고 그 폴더에 라이선스 파일이 "
     "있어야 하니(라이선스 파일이 없으면 교육용으로 동작합니다), 실행하는 모든 환경에 두 가지를 준비해 주세요."),
    ("REMOVED_MODULE", "새 버전이 없는 프레임워크 모듈",
     "Spring Boot를 지원하는 버전으로는 나오지 않은 프레임워크 모듈이라 버전을 그대로 두었으니, 대신 쓸 모듈을 프레임워크 "
     "담당자에게 문의해 주세요."),
    ("PARENT_KEPT", "그대로 둔 프로젝트 밖의 부모 pom",
     "프로젝트 밖의 부모 pom을 Spring Boot 부모로 바꾸지 않고 Spring Boot BOM만 가져오게 했으니, 그 부모 pom이 예전 "
     "Spring이나 라이브러리 버전을 정하고 있지 않은지 부모 pom 담당자와 확인해 주세요."),
    ("BOM_PIN_KEPT", "그대로 둔 Spring Boot BOM 버전",
     "프로젝트가 Spring Boot BOM을 대상 버전보다 높은 버전으로 직접 가져오고 있어 그대로 두었습니다. 이제 부모 pom은 대상 "
     "버전이니, 이 높은 버전이 의도한 것인지 확인해 주세요."),
    ("CLASSIFIER_KEPT", "확인이 필요한 프레임워크 jar 구분자(classifier)",
     "새 버전에서도 `<classifier>` 요소를 그대로 둔 프레임워크 의존성입니다. 빌드가 찾을 jar 파일을 저장소에서 찾지 "
     "못했거나 있는지 확인하지 못했습니다(이유는 항목마다 적었습니다). 그 파일이 있는지 확인하고, 없으면 "
     "`<classifier>` 요소를 지우거나 파일을 저장소에 올려 주세요."),
    ("CLASSIFIER_REMOVED", "지운 프레임워크 jar 구분자(classifier)",
     "새 버전을 구분자 없는 jar로 받도록 아래 프레임워크 의존성의 `<classifier>` 요소를 지웠습니다. 따로 적지 않은 줄은 "
     "저장소에 확인한 것입니다(구분자가 붙은 jar는 어느 저장소에도 없고 붙지 않은 jar는 있습니다). 프로젝트에 필요한 jar가 "
     "구분자 없는 jar인지 확인해 주세요."),
    ("GROUP_CHANGED", "프레임워크 공식 groupId로 바꾼 의존성",
     "이 프로젝트는 프레임워크를 다른 groupId로 선언하고 있었습니다. 새 버전은 프레임워크의 공식 groupId로 배포되어, "
     "버전을 올리면서 아래 선언의 `<groupId>`도 함께 바꿨습니다. 예전 groupId의 jar가 자체 수정본이었다면 그 수정 내용은 "
     "새 버전에 없으니 담당자와 확인해 주세요."),
    ("DATASOURCE_KEPT", "XML에 그대로 둔 DB 연결",
     "DB 연결 Bean을 `spring.datasource` 설정으로 옮기지 못해 XML에 그대로 두었으니, 항목마다 적은 이유를 보고 DB 연결이 "
     "예전처럼 되는지 확인해 주세요."),
    ("DATASOURCE_OPTIONS", "확인할 DB 연결 옵션",
     "DB 연결은 `spring.datasource` 설정으로 옮겼지만 여기 적은 옵션은 옮기지 않았거나 연결 풀의 기본값으로 바뀌었으니, "
     "필요한 값은 `spring.datasource.hikari` 설정으로 직접 넣어 주세요."),
    ("TX_MANAGERS", "XML에 여러 개 있는 트랜잭션 관리자",
     "XML에 트랜잭션 관리자가 여러 개 있으면 Spring Boot의 트랜잭션 자동 설정이 XML의 `<tx:annotation-driven>` 선언을 "
     "대신할 수 있으니, 항목마다 적은 내용을 보고 `@Transactional` 메서드가 예전과 같은 관리자로 실행되는지 확인해 주세요."),
    ("XML_BEANS_KEPT", "XML 설정 파일에 남겨 둔 Bean",
     "XML 설정 파일에 그대로 남겨 두고 애플리케이션 클래스에서 불러오는 Bean이니, 예전처럼 동작하는지 확인해 주세요."),
    ("CORE_BEAN_KEPT", "XML에 남긴 프레임워크 기본 Bean",
     "프레임워크가 직접 등록하는 Bean이지만 XML 정의를 남겼습니다. 남긴 이유는 항목마다 적었습니다. 이 Bean에는 "
     "`application.properties`의 프레임워크 설정이 적용되지 않으니, 남긴 정의가 아직 필요한지 확인해 주세요."),
    ("PLACEHOLDER_KEPT", "남겨 둔 설정값 치환 Bean",
     "프레임워크 설정 파일 하나만 읽는 기본 모양이 아니어서 남겨 둔 `${…}` 값 치환 Bean이니, 항목마다 적은 이유를 보고 "
     "읽는 파일이 실행 환경에 있는지 확인해 주세요."),
    ("DISPATCHER_CARRIED", "옮겨서 불러오는 dispatcher 설정",
     "Spring Boot 설정으로 바꿀 수 없는 Bean(인터셉터, 다른 컨트롤러 등)이 있어 dispatcher 설정 파일을 "
     "`src/main/resources`로 옮겨 불러옵니다. 예전에는 이 dispatcher의 Bean을 따로 관리했지만, 이제 애플리케이션의 다른 "
     "Bean과 한곳에서 관리합니다. 그래서 항목에 적은 내용 말고도 동작이 달라질 수 있으니, 애플리케이션을 시작해 이 "
     "dispatcher가 받던 주소를 하나씩 열어 확인해 주세요."),
    ("DISPATCHER_NOT_CARRIED", "불러오지 않은 dispatcher 설정",
     "이 dispatcher 설정 파일은 불러오지 않았으니, 항목마다 적은 이유를 보고 필요하면 겹치는 Bean을 정리한 뒤 "
     "애플리케이션 클래스에서 불러오도록 해 주세요."),
    ("WEB_INIT_PARAM", "옮기지 않은 서블릿 초기 설정값",
     "`web.xml`의 초기 설정값(init-param) 가운데 그대로 옮기지 않은 것입니다. 항목에 적은 대로 값을 넣어 주세요. 비밀 "
     "값은 넣지 않으면 애플리케이션이 시작하지 않습니다."),
    ("WEB_FOLLOWUP", "`web.xml`에서 옮기지 않은 선언",
     "`web.xml`에 선언되어 있었지만 Spring Boot 설정이나 등록으로 옮기지 않은 것이니, 이 기능이 아직 필요한지 확인하고 "
     "필요하면 Spring Boot 설정이나 컨테이너 설정으로 직접 옮겨 주세요."),
    (WEB_SAFEGUARD, "바뀌었거나 지워진 Tomcat 보완 파일",
     "애플리케이션이 예전처럼 화면을 내도록 sbmig가 새로 만든 파일인데 실행이 끝날 때 바뀌었거나 지워져 있었으니, "
     "업그레이드가 만든 그대로 되돌려 주세요."),
    (WEB_CHECK, "`web.xml`과 dispatcher에서 확인할 설정",
     "업그레이드하면서 달라졌거나 그대로 둔 설정이니, 항목마다 적은 이유를 보고 예전처럼 동작하는지 확인해 주세요."),
    ("RUNTIME_DEPENDENCY", "추가하지 못한 실행용 라이브러리",
     "실행할 때 필요한 라이브러리(남긴 XML 설정이 쓰는 클래스의 라이브러리 포함)인데 저장소에서 버전을 찾지 못해 추가하지 "
     "않았으니, pom.xml에 직접 추가해 주세요."),
    ("NOT_WEB", "웹 애플리케이션이 아닌 모듈",
     "`web.xml`이 없는 모듈이라 Spring Boot 애플리케이션으로 바꾸지 않고 실행 방식을 그대로 두었습니다. 이 모듈을 "
     "실행하는 방법(배치, 직접 만든 `main` 등)이 새 버전에서도 동작하는지 확인해 주세요."),
    ("MONGO_OPTIONAL", "MongoDB 조회 결과의 형식",
     "새 버전에서는 프레임워크의 MongoDB 조회 activity가 결과를 `Optional`로 돌려주고 이 차이는 빌드로 드러나지 않으니, "
     "그 결과를 쓰는 코드를 확인해 주세요."),
    ("XMLNS", "네임스페이스를 넣지 않은 프레임워크 파일",
     "서비스 XML과 SQL 파일 가운데 네임스페이스를 넣지 않은 파일이니(회사 설정 `upgrade.xmlns_base`가 비어 있거나 파일에 "
     "DOCTYPE이나 스키마 선언이 있습니다), 운영 담당자에게 설정을 요청하거나 파일을 직접 고쳐 주세요."),
    ("UNREADABLE", "읽지 못한 파일",
     "읽지 못했거나 살펴보지 않아 손대지 않은 파일이니, 항목마다 적은 이유를 보고 업그레이드에 필요한 설정이 들어 있는지 "
     "직접 확인해 주세요."),
    ("(other)", "그 밖의 확인 항목", "위 종류에 들지 않는 항목이니, 항목마다 적힌 내용을 보고 확인해 주세요."),
)
# 확인 항목의 사유 코드(sbmig/fwupgrade의 *_REASONS)를 사람이 읽는 말로 바꾼다. 영어는 markdown.UPGRADE_REASONS_EN이다
UPGRADE_REASONS_KO: dict[str, str] = {
    MORE_KEY: "외 {n}개",
    # 그대로 둔 계열 의존성의 구분자(pomplan.CLASSIFIER_REASONS)
    "not-checked": ("저장소에 있는지 확인하지 못한 파일(저장소가 요청을 거절했거나 응답하지 않았거나, 조회하지 "
                    "않았거나, 확인 개수 상한을 넘은 경우)"),
    "no-plain-jar": "새 버전에서 찾지 못한 파일(구분자가 붙지 않은 jar도 없는 경우)",
    "unresolved": "구분자에 프로젝트에서 값을 찾지 못한 속성이 있는 의존성",
    # 저장소에 묻지 않고 지운 계열 의존성의 구분자(pomplan.CLASSIFIER_REMOVED_REASONS)
    "configured": "운영 설정에 따라 저장소에 확인하지 않고 지웠습니다",
    # 공식 groupId로 옮긴 선언(pomplan.GROUP_REASONS)
    "merged": "바꾼 뒤 같은 선언이 둘이 되어 다른 쪽을 포함하는 선언 하나만 남긴 선언",
    "duplicate": "바꾼 뒤 같은 선언이 둘인데 scope, optional, exclusion이 서로 달라 둘 다 두었습니다. 하나를 지워 주세요",
    "replaced": "예전 jar의 클래스가 새 프레임워크 jar에 들어 있어 그 아티팩트로 바꾼 선언(예전, 새 이름 순서)",
    NEAR_TEMPLATE: "Spring Boot 설정으로 바꾸지 못한 이유: {why}({names}). 설정 파일을 그대로 옮겨 불러옵니다.",
    "near:several-mappings": "주소 매핑 Bean이 여럿",
    "near:mapping-property": "주소 매핑 Bean에 옮길 수 없는 속성이 있음",
    "near:controller-property": "컨트롤러 Bean에 옮길 수 없는 속성이 있음",
    "near:pattern-value": "설정에 쓸 수 없는 주소 패턴이 있음",
    "near:no-view-resolver": "뷰 설정(ViewResolver)이 없음",
    "near:several-view-resolvers": "뷰 설정(ViewResolver)이 여럿",
    "near:view-property": "뷰 설정에 옮길 수 없는 속성이 있음",
    "near:view-class": "옮길 수 없는 종류의 뷰 설정",
    "near:view-value": "설정에 쓸 수 없는 뷰 경로가 있음",
    "near:no-json-view": "JSON 뷰 Bean이 없음",
    "near:referenced-elsewhere": "다른 Bean이 이 Bean을 참조하고 있음",
    "name:component-scan": "컴포넌트 스캔",
    "name:address-named-beans": "이름이 주소인 Bean",
    UNREADABLE_PART: "내용은 파일에서 확인해 주세요",
    SECRET_TEMPLATE: "비밀 값이라 소스에 쓰지 않았습니다. {key}에 값이 없으면 애플리케이션이 시작하지 않으니 실행 환경에서 "
                     "넣어 주세요({bean}의 {param})",
    # web.xml과 dispatcher
    "dispatcher-file-missing": "dispatcher 설정 파일이 없음",
    "second-dispatcher": "같은 모양의 두 번째 dispatcher(설정 파일을 그대로 옮겨 불러옴)",
    "id-clash": "이미 불러오는 파일과 같은 id의 Bean",
    "dispatcher-init-param": "dispatcher의 초기 설정값(init-param)",
    "dispatcher-config-class": "dispatcher의 설정 클래스(contextClass)",
    "dispatcher-multipart": "dispatcher의 파일 업로드 설정(multipart-config)",
    "dispatcher-prefix": "경로 접두어가 붙은 dispatcher 주소(spring.mvc.servlet.path로 옮길 값)",
    "dispatcher-extension": "이 dispatcher는 프레임워크가 받는 모양이 아니어서 설정 파일을 그대로 옮겨 불러옵니다. 이 "
                            "dispatcher의 확장자로 오는 요청이 예전처럼 처리되는지 확인해 주세요",
    "filter-scope-wider": "`/`의 dispatcher에 서블릿 이름으로 걸려 있던 필터를 Spring Boot의 dispatcher에 걸었습니다. 그 "
                          "dispatcher는 이제 다른 dispatcher의 주소도 받으므로 이 필터가 더 많은 요청에서 실행됩니다. 그 "
                          "요청에서도 필터가 맞게 동작하는지 확인해 주세요",
    "filter-dispatcher-types": "이 필터는 매핑마다 dispatcher 종류(REQUEST, FORWARD 등)가 달라서 모든 종류를 합쳐 하나로 "
                               "등록했습니다. 예전보다 더 많은 요청에서 실행될 수 있으니 확인해 주세요",
    "welcome-file-not-served": "컨테이너가 폴더 주소에서 열어 주던 시작 페이지 파일이지만 Spring Boot는 열어 주지 않습니다. "
                               "이제 `/`나 그 폴더 주소에서 이 파일이 열리지 않으니, 필요하면 redirect나 컨트롤러를 추가해 "
                               "주세요",
    "welcome-files-not-listed": "Spring Boot가 열어 주지 않는 시작 페이지 파일이 더 있지만 모두 적지 못했습니다. 웹앱 폴더에서 "
                                "index.html이 아닌 시작 페이지 파일을 찾아 확인해 주세요",
    "dispatcher-path": "다른 경로에 매핑된 dispatcher 주소",
    "no-key": "대응하는 Spring Boot 설정이 없음",
    "unsafe-value": "설정 파일에 그대로 쓸 수 없는 값",
    "secret-from-property": "비밀 값이라 옮기지 않은 설정",
    "extra-url-pattern": "두 번째 이후의 주소 패턴(첫 패턴만 옮김)",
    "context-location-refused": "읽을 수 없는 contextConfigLocation 위치",
    "context-location-unused": "ContextLoaderListener가 없어 쓰이지 않는 contextConfigLocation",
    "not-registered": "등록하지 않은 선언",
    "boot-setting-needed": "Spring Boot 설정이 필요한 선언",
    "jsp-file-servlet": "JSP 파일을 가리키는 서블릿",
    "invalid-class": "Java 클래스 이름으로 쓸 수 없는 값",
    "filter-on-replaced-servlet": "등록하지 않았거나, 걸려 있던 서블릿을 Spring Boot가 대신해서 대상을 잃은 필터",
    "error-page-status": "만들지 못한 오류 페이지(상태 코드)",
    "error-page-exception": "만들지 못한 오류 페이지(예외 클래스)",
    "error-page-location": "만들지 못한 오류 페이지(위치)",
    "session-no-expiry": "만료 없는 세션 시간(옮기지 않음)",
    "session-config": "옮기지 않은 세션 설정",
    "welcome-file": "시작 페이지 목록(Spring Boot는 정적 index.html만 보여 줌)",
    "mime-mapping": "MIME 매핑",
    "security-constraint": "보안 제약(security-constraint)",
    "login-config": "로그인 설정(login-config)",
    "security-role": "보안 역할(security-role)",
    "deny-uncovered-http-methods": "지정하지 않은 HTTP 메서드를 거부하는 설정",
    "distributable": "세션 복제 설정(distributable)",
    "resource-ref": "JNDI 자원 참조(resource-ref)",
    "resource-env-ref": "JNDI 환경 자원 참조(resource-env-ref)",
    "env-entry": "JNDI 환경 값(env-entry)",
    "ejb-ref": "EJB 참조(ejb-ref)",
    "ejb-local-ref": "EJB 로컬 참조(ejb-local-ref)",
    "service-ref": "웹 서비스 참조(service-ref)",
    "message-destination-ref": "메시지 대상 참조(message-destination-ref)",
    "message-destination": "메시지 대상(message-destination)",
    "persistence-context-ref": "JPA 컨텍스트 참조(persistence-context-ref)",
    "persistence-unit-ref": "JPA 단위 참조(persistence-unit-ref)",
    "data-source": "web.xml의 DataSource 선언(data-source)",
    "jms-connection-factory": "JMS 연결 팩토리(jms-connection-factory)",
    "jms-destination": "JMS 대상(jms-destination)",
    "mail-session": "메일 세션(mail-session)",
    "connection-factory": "연결 팩토리(connection-factory)",
    "administered-object": "관리 객체(administered-object)",
    "post-construct": "초기화 메서드 선언(post-construct)",
    "pre-destroy": "종료 메서드 선언(pre-destroy)",
    "jsp-config": "JSP 설정(jsp-config)",
    "taglib": "태그 라이브러리 선언(taglib)",
    "locale-encoding-mapping-list": "로케일별 문자 인코딩(locale-encoding-mapping-list)",
    "request-character-encoding": "요청 문자 인코딩",
    "response-character-encoding": "응답 문자 인코딩",
    "absolute-ordering": "web fragment 순서(absolute-ordering)",
    "module-name": "모듈 이름(module-name)",
    "unknown-element": "알 수 없는 web.xml 요소",
    "parse-warning": "web.xml에서 이해하지 못한 부분",
    "not-scanned": "나머지 요소를 확인하지 못한 web.xml",
    "too-large": "너무 큰 파일",
    "unparsed": "읽지 못한 파일",
    # dispatcher 파일
    "several-mappings": "주소 매핑 Bean이 여럿이라 Spring Boot 설정으로 바꾸지 않은 매핑",
    "mapping-property": "Spring Boot 설정으로 옮길 수 없는 속성이 있는 주소 매핑 Bean",
    "controller-property": "Spring Boot 설정으로 옮길 수 없는 속성이 있는 컨트롤러 Bean",
    "pattern-value": "Spring Boot 설정에 쓸 수 없는 주소 패턴이 있는 매핑",
    "no-view-resolver": "뷰 설정(ViewResolver)이 없는 dispatcher",
    "several-view-resolvers": "뷰 설정(ViewResolver)이 여럿이라 Spring Boot 설정으로 바꾸지 않은 뷰 설정",
    "view-property": "Spring Boot 설정으로 옮길 수 없는 속성이 있는 뷰 설정",
    "view-class": "Spring Boot 설정으로 옮길 수 없는 종류의 뷰 설정",
    "view-value": "Spring Boot 설정에 쓸 수 없는 뷰 경로가 있는 뷰 설정",
    "no-json-view": "JSON 뷰 Bean이 없는 dispatcher",
    "referenced-elsewhere": "다른 Bean이 참조해서 Spring Boot 설정으로 바꾸지 않은 Bean",
    "order-set": "순서(order)를 정해 준 주소 매핑 Bean",
    "interceptors-scoped": "dispatcher가 받던 주소에만 걸리도록 묶은 인터셉터",
    "application-wide": "예전에는 이 dispatcher의 주소에만 적용되던 Bean이나 설정이 이제 애플리케이션의 모든 주소와 Bean에 "
                        "적용됩니다. 다른 주소에서도 맞게 동작하는지 확인해 주세요",
    "single-dispatcher": "예전에는 dispatcher마다 자기 url-pattern의 요청만 받았습니다. 이제는 `/`의 dispatcher 하나가 모든 "
                         "요청을 받으므로, 웹앱 폴더와 classpath의 정적 파일, Bean으로 등록된 모든 어노테이션 컨트롤러, "
                         "`WEB-INF` 밖의 JSP가 예전 패턴과 상관없이 자기 주소에서 열립니다. 열리면 안 되는 주소가 열리지 "
                         "않는지 확인해 주세요",
    "root-files-open": "이 dispatcher는 `/`나 `/*`에 걸려 모든 요청을 받았기 때문에 예전에는 웹앱 폴더의 파일(`/*`이면 "
                       "`WEB-INF` 밖의 JSP도)이 열리지 않았습니다. 이제는 그 파일이 열리니, 열리면 안 되는 파일이 없는지 "
                       "확인해 주세요",
    "annotated-controllers": "프로젝트에 `@Controller`나 `@RestController`가 붙은 클래스가 있습니다. 이 가운데 Bean으로 "
                             "등록되는 것은 이제 자기 매핑 주소에서 응답하니, 예전에는 없던 주소가 새로 열리지 않았는지 "
                             "확인해 주세요",
    "annotated-controllers-unchecked": "소스가 너무 많아 `@Controller`나 `@RestController`가 붙은 클래스가 있는지 확인하지 "
                                       "못했습니다. 그런 클래스가 Bean으로 등록되면 이제 자기 매핑 주소에서 응답하니, 예전에는 "
                                       "없던 주소가 새로 열리지 않았는지 확인해 주세요",
    "json-view-replaced": "Jackson 1의 JSON 뷰 클래스는 새 버전에 없어서 지금의 JSON 뷰로 바꿨습니다. 날짜 형식처럼 내보내는 "
                          "JSON이 달라질 수 있으니 응답을 확인해 주세요",
    "json-view-kept": "속성을 정한 Jackson 1의 JSON 뷰라 그대로 두었습니다. 이 클래스는 새 버전에 없어서 이 Bean을 직접 바꾸기 "
                      "전에는 애플리케이션이 시작하지 않으니, 지금의 JSON 뷰로 바꿔 주세요",
    "project-configurer": "프로젝트 클래스로 만든 `${…}` 값 치환 Bean이라 그대로 두었습니다. Spring Boot가 자기 값 치환 Bean을 "
                          "따로 등록할 수 있으니, 애플리케이션이 시작하는지 확인해 주세요",
    "property-override": "프로젝트에 PropertyOverrideConfigurer가 있어 이 Bean을 XML에 그대로 두었습니다. 그 설정은 Bean "
                         "이름으로 속성 값을 바꾸므로, 이 Bean의 값이 예전과 같은지 확인해 주세요",
    "filter-order-differs": "url-pattern 매핑과 서블릿 이름 매핑이 모두 있는 필터라 순서는 그대로 두었습니다. 다만 서블릿 "
                            "이름으로만 걸리던 요청에서는 예전에 뒤에 실행되던 필터보다 먼저 실행됩니다. 순서가 중요한 "
                            "곳에서 확인해 주세요",
    "filter-without-mapping": "filter-mapping이 하나도 없는 필터라 등록하지 않았습니다. 예전에도 어떤 요청에서도 실행되지 "
                              "않았지만, 이제는 init도 실행되지 않으니 init에 기대는 코드가 있으면 확인해 주세요",
    "local-override-set": "`${…}` 값 치환 Bean의 클래스를 지금 클래스로 바꾸고 `localOverride`를 true로 정했습니다. 그래서 "
                          "예전처럼 이 Bean이 읽는 파일의 값이 시스템 속성과 환경 변수보다 먼저 쓰입니다",
    "shape-may-open": "새 프레임워크 버전은 프레임워크의 `*.mvc`, `*.json` 주소를 기본으로 받습니다. 이 애플리케이션이 그 "
                      "주소를 받지 않아야 한다면 설정에 다음 줄을 넣어 꺼 주세요: {keys}",
    "context-not-complete": "컨텍스트 파일을 모두 볼 수 없어서 그대로 둠",
    "mvc-removed": "Spring Boot가 같은 일을 하므로 지운 mvc: 설정",
    "order-not-set": "주소 패턴이 이 dispatcher가 받던 주소 밖까지 걸려 있어 순서(order)를 정하지 않았습니다. 이대로는 이 "
                     "매핑의 주소가 응답하지 않으니, 패턴을 dispatcher의 주소로 좁히고 order를 정해 주세요",
    "view-resolver-conflict": "옮긴 JSP 뷰 설정이 Spring Boot의 뷰 설정과 겹칩니다. 프레임워크 화면을 찾으려고 적은 "
                              "`spring.mvc.view.prefix`와 `spring.mvc.view.suffix`는 적용되지 않고 이 설정으로 화면을 "
                              "찾으니, 프레임워크 화면이 예전처럼 열리는지 확인해 주세요",
    "placeholder-configurer": "옮긴 `${…}` 값 치환 설정이 이제 애플리케이션 전체의 Bean에 적용됩니다. 다른 설정 파일의 키를 "
                              "찾지 못하면 시작하지 않으니, 애플리케이션을 시작해 확인해 주세요",
    "same-class-in-root": "루트 컨텍스트에도 같은 클래스의 Bean이 있어 타입으로 주입받던 곳이 Bean을 둘 찾게 됩니다. 시작이 "
                          "멈추면 주입받는 쪽에 Bean 이름을 정해 주세요",
    "addresses-may-open": "예전 dispatcher는 선언한 매핑만 받았지만 Spring Boot는 어노테이션 컨트롤러와 이름이 주소인 Bean도 "
                          "받습니다. 예전에는 없던 주소가 새로 열리지 않았는지 확인해 주세요",
    "root-proxying-applies": "루트 컨텍스트의 프록시 설정(AOP, 트랜잭션)이 이제 옮긴 Bean에도 적용됩니다. 그 Bean의 동작을 "
                             "확인해 주세요",
    "servlet-config-aware": "ServletConfigAware를 구현한 Bean이라 예전 서블릿의 설정을 더는 받지 않습니다. 그 설정에 기대던 "
                            "코드를 확인해 주세요",
    "placeholder-location": "`${…}` 형태가 든 컨텍스트 위치라 쓰인 그대로 불러옵니다. 실행 환경에서 그 값을 정해 주세요",
    "mvc-namespace": "남겨 둔 mvc: 설정(Spring Boot의 MVC 설정과 함께 동작)",
    # 읽지 못한 XML
    "empty": "빈 파일",
    "encoding": "알 수 없는 글자 인코딩",
    "not-well-formed": "XML 형식 오류",
    "structure": "이해하지 못한 XML 구조",
    "not-beans-root": "Spring 설정 파일이 아님",
    "not-regular-file": "일반 파일이 아님",
    "cannot-read": "읽을 수 없는 파일",
    # 웹 애플리케이션이 아닌 EAR 모듈
    "ear-packaging": "이 EAR에 들어가는 WAR가 Spring Boot 애플리케이션으로 바뀌었습니다(Jakarta Servlet 6). EAR를 배포하는 "
                     "서버가 이 버전을 지원하는지, `application.xml`의 버전을 올려야 하는지 확인해 주세요.",
    # 남긴 기본 Bean과 설정값 치환 Bean
    "attribute": "기본 모양에 없는 XML 속성이 있음",
    "constructor-arg": "생성자 인수가 있음",
    "child-element": "기본 모양에 없는 하위 요소가 있음",
    "property": "다른 설정 값(property)이 있음",
    "property-twice": "같은 설정 값(property)이 두 번 있음",
    "other-class": "다른 클래스",
    "other-id": "다른 id",
    "inside-profile": "profile 안의 선언",
    "parent-of-bean": "다른 Bean의 부모로 쓰이는 Bean",
    "datasource-not-moved": "DB 연결을 설정 파일로 옮기지 않아 함께 남긴 Bean",
    "lenient": "없는 값을 무시하는 설정",
    "other-location": "프레임워크 설정 파일이 아닌 파일을 읽음",
    "several-locations": "여러 파일을 읽음",
    "other-property": "다른 설정 값(property)이 있음",
    "legacy-class": "예전 방식 클래스(PropertySourcesPlaceholderConfigurer로 바꿈)",
    # 데이터소스
    "unreadable-file": "읽을 수 없는 파일",
    "placeholder-configurer-kept": "남겨 둔 설정값 치환 Bean이 있음",
    "bean-attributes": "옮길 수 없는 Bean 속성",
    "constructor-arguments": "생성자 인수가 있음",
    "child-elements": "옮길 수 없는 하위 요소",
    "no-id": "Bean id가 없음",
    "name-taken": "같은 이름을 다른 Bean이 씀",
    "password-form": "비밀번호를 값이나 `${…}` 형태가 아닌 방식으로 지정",
    "password-literal": "비밀번호가 값으로 적혀 있음",
    "no-url": "DB 주소가 없음",
    "url-credentials": "DB 주소에 계정 정보가 포함될 수 있음",
    "value-form": "값의 형태를 옮길 수 없음",
    "jndi-lookup": "JNDI 조회",
    "not-dbcp": "dbcp가 아닌 연결 풀",
    "not-only-datasource": "DB 연결 Bean이 둘 이상",
    "referenced-otherwise": "다른 곳에서 이름으로 참조하는 Bean",
    "not-carried": "옮기지 않은 옵션",
    "pool-size-default": "최대 연결 수를 기본값으로 둠",
    "pool-unlimited": "최대 연결 수 제한이 없음",
    "min-idle-default": "최소 유휴 연결 수를 기본값으로 둠",
    # 트랜잭션 관리자(transactions.TX_REASONS)
    "declaration-kept": "`<tx:annotation-driven>` 선언이 가리키는 관리자를 예전처럼 쓰도록 Spring Boot의 트랜잭션 자동 "
                        "설정을 껐습니다(`application.properties`의 `spring.autoconfigure.exclude`). `@Transactional` "
                        "메서드가 예전과 같은 관리자로 실행되는지 확인해 주세요",
    "declaration-replaced": "Spring Boot의 트랜잭션 자동 설정을 끄지 못했습니다. 결과물에 Spring Boot의 JDBC 스타터나 "
                            "JPA가 있으면 `<tx:annotation-driven>` 선언 대신 Spring Boot의 설정이 적용되어, "
                            "`@Transactional` 메서드를 호출할 때 오류가 나거나 `primary` 속성을 지정한 관리자가 쓰입니다. "
                            "`spring.autoconfigure.exclude` 설정에 Spring Boot의 트랜잭션 자동 설정 "
                            "클래스(`TransactionAutoConfiguration`)를 추가해 주세요",
    "declarations-differ": "`<tx:annotation-driven>` 선언이 서로 다른 관리자를 가리킵니다. 업그레이드한 애플리케이션은 "
                           "컨텍스트가 하나라서 먼저 읽힌 선언만 적용되니, 어느 선언이 적용되는지 확인해 주세요",
    "no-declaration": "`<tx:annotation-driven>` 선언이 없습니다. 결과물에 Spring Boot의 JDBC 스타터나 JPA가 있으면 "
                      "예전에는 적용되지 않던 `@Transactional` 어노테이션이 적용되는데, 관리자를 하나로 정하지 못하면 "
                      "호출할 때 오류가 납니다. `@Transactional` 어노테이션을 쓰는 코드가 있으면 관리자 이름을 지정해 "
                      "주세요",
    # pom과 모듈
    "missing": "파일이 없음",
    "symbolic-link": "심볼릭 링크",
    "not-regular": "일반 파일이 아님",
    "not-parsed": "해석하지 못한 파일",
    "outside-project": "프로젝트 밖에 있음",
    "placeholder": "속성으로 이름을 정한 모듈(따라가지 않음)",
    "placeholder-default": "기본값이 붙은 `${…}` 형태(옮기지 않음)",
    # 네임스페이스
    "doctype": "DOCTYPE 선언이 있는 파일",
    "no-namespace-schema": "네임스페이스 없는 스키마를 쓰는 파일",
    # 파이프라인
    "not-resolved": "모듈 안에서 찾지 못한 위치",
    "outside-module": "모듈 밖의 classpath 위치",
    "two-values": "두 곳에서 다른 값을 준 설정(처음 값을 씀)",
    "already-set": "프로젝트가 이미 다른 값으로 정한 설정",
    "kept-as-context": "컨텍스트 파일로 남긴 dispatcher 설정 파일",
    "yaml-overridden": "같은 폴더의 application.yml(같은 설정은 생성한 properties가 이김)",
    "entry-limit": "항목이 너무 많아 보지 않은 나머지 파일",
    "pattern-as-written": "쓰인 그대로 불러오는 classpath 패턴",
    "imported-as-written": "읽지 못해 고치지 않고 그대로 불러오는 컨텍스트 파일",
    "boot-app-present": "이 모듈은 이미 Spring Boot 애플리케이션이라 Spring Boot가 `web.xml`을 읽지 않습니다. 애플리케이션이 "
                        "실행될 때 `web.xml`의 필터, 서블릿, 주소는 없으니 Spring Boot 설정으로 직접 옮겨 주세요",
    # 내장 Tomcat 보완 클래스
    "keep-open-written": "Tomcat 11은 forward가 끝나면 응답을 마칩니다. 그래서 다음 처리가 끝난 뒤에 내용을 쓰는 필터(화면을 "
                         "꾸미는 필터 등)가 있으면 `java -jar`로 실행할 때 빈 화면이 나갑니다. 새로 만든 이 클래스가 예전 "
                         "서버처럼 응답을 열어 둡니다. 이 필터가 내용을 쓰는 화면이 제대로 나오는지 확인해 주세요",
    "keep-open-names-taken": "forward 뒤에도 응답을 열어 두는 클래스를 만들지 못했습니다. 애플리케이션 패키지에 "
                             "`KeepResponseOpenAfterForward`, `SbmigKeepResponseOpenAfterForward` 파일이 모두 있습니다. "
                             "Tomcat 11은 forward가 끝나면 응답을 마치므로, 다음 처리가 끝난 뒤에 내용을 쓰는 필터가 있으면 "
                             "빈 화면이 나갑니다. `setSuspendWrappedResponseAfterForward(false)`를 호출하는 "
                             "`TomcatContextCustomizer` Bean을 직접 추가해 주세요",
    "context-xml-written": "외부 Tomcat 11에서 실행할 때 쓰도록 새로 만든 파일입니다. `java -jar`에서 새 클래스가 하는 것처럼 "
                           "forward 뒤에도 응답을 열어 둡니다. 서버가 애플리케이션의 `context.xml`을 읽지 않게 설정되어 "
                           "있으면 같은 설정을 서버 쪽 설정에 넣어 주세요",
    "context-xml-written-alone": "외부 Tomcat 11에서 실행할 때 쓰도록 새로 만든 파일입니다. forward 뒤에도 응답을 열어 "
                                 "둡니다. `java -jar`에서 같은 일을 할 클래스는 이름이 이미 쓰여 있어 만들지 "
                                 "못했습니다. 등록 클래스에 붙은 항목을 봐 주세요",
    "context-xml-class-changed": "외부 Tomcat 11에서 실행할 때 쓰도록 새로 만든 파일입니다. forward 뒤에도 응답을 열어 "
                                 "둡니다. `java -jar`에서 같은 일을 하는 클래스는 업그레이드가 만든 뒤에 바뀌었거나 "
                                 "지워졌습니다. 그 클래스에 대한 항목을 봐 주세요",
    "keep-open-removed": "forward 뒤에도 응답을 열어 두도록 새로 만든 클래스가 업그레이드가 만든 뒤에 바뀌었거나 "
                         "지워졌습니다. 이대로면 `java -jar`로 실행할 때 다음 처리가 끝난 뒤에 내용을 쓰는 필터의 "
                         "화면이 빈 화면으로 나갈 수 있습니다. 업그레이드가 만든 그대로 클래스를 되돌려 주세요",
    "jsp-mapping-removed": "프로젝트 서블릿이 JSP 주소를 받게 하도록 새로 만든 클래스가 업그레이드가 만든 뒤에 "
                           "바뀌었거나 지워졌습니다. 이대로면 `java -jar`로 실행할 때 `*.jsp`, `*.jspx` 주소에 "
                           "프로젝트 서블릿이 호출되지 않을 수 있습니다. 업그레이드가 만든 그대로 클래스를 되돌려 주세요",
    "context-xml-removed": "새로 만든 `context.xml`이 업그레이드가 만든 뒤에 바뀌었거나 지워졌습니다. 이대로면 "
                           "외부 Tomcat 11에서 다음 처리가 끝난 뒤에 내용을 쓰는 필터의 화면이 빈 화면으로 나갈 수 "
                           "있습니다. 업그레이드가 만든 그대로 파일을 되돌려 주세요",
    "context-xml-extend": "프로젝트에 이미 있던 `context.xml`이라 고치지 않았습니다. `<Context>`에 "
                          "`suspendWrappedResponseAfterForward=\"false\"`를 추가해 주세요. 없으면 외부 Tomcat 11에서 다음 "
                          "처리가 끝난 뒤에 내용을 쓰는 필터의 화면이 빈 화면으로 나갑니다",
    "jsp-mapping-written": "Spring Boot의 내장 Tomcat은 `*.jsp`, `*.jspx` 주소를 자기 JSP 서블릿에 먼저 연결하고, 같은 주소에 "
                           "연결한 프로젝트 서블릿은 알림 없이 무시합니다. 새로 만든 이 클래스가 `java -jar`에서도 예전 "
                           "서버처럼 프로젝트 서블릿이 그 주소를 받게 합니다. 그 주소로 오는 화면은 forward를 포함해 "
                           "내장 JSP 엔진이 처리하지 않습니다. 예전 서버에서도 같았습니다. 괄호 안의 서블릿과 주소 패턴이 "
                           "제대로 응답하는지 확인해 주세요",
    "jsp-mapping-names-taken": "Spring Boot의 내장 Tomcat은 `*.jsp`, `*.jspx` 주소를 자기 JSP 서블릿에 먼저 연결하고, 프로젝트 "
                               "서블릿의 연결은 알림 없이 무시합니다. 프로젝트 서블릿이 그 주소를 받게 하는 클래스는 만들지 "
                               "못했습니다. 애플리케이션 패키지에 `JspServletMappingForProject`, "
                               "`SbmigJspServletMappingForProject` 파일이 모두 있습니다. 내장 `jsp` 서블릿을 바꿀 수 있게 "
                               "표시하는 `TomcatContextCustomizer` Bean(`setOverridable(true)`)을 직접 추가하거나 외부 "
                               "Tomcat에서 실행해 주세요. 괄호 안은 서블릿과 주소 패턴입니다",
    "jsp-mapping-not-tomcat": "내장 서버가 Tomcat이 아니라서 프로젝트 서블릿이 JSP 주소를 받게 하는 클래스는 만들지 않았습니다. "
                              "`java -jar`로 실행했을 때 그 주소에 서버의 JSP 처리가 아니라 프로젝트 서블릿이 응답하는지 "
                              "확인해 주세요. 괄호 안은 서블릿과 주소 패턴입니다",
    "jsp-mapping-not-boot-4": "결과가 Spring Boot 4가 아니라서 프로젝트 서블릿이 JSP 주소를 받게 하는 클래스는 만들지 "
                              "않았습니다. `java -jar`로 실행했을 때 그 주소에 서버의 JSP 서블릿이 아니라 프로젝트 서블릿이 "
                              "응답하는지 확인해 주세요. 괄호 안은 서블릿과 주소 패턴입니다",
}
# 영어 낱말 네 개 이상이 이어지면 이름이 아니라 문장으로 본다
_ENGLISH_RUN = re.compile(r"[A-Za-z][A-Za-z'-]*(?:[\s,;:()]+[A-Za-z][A-Za-z'-]*){3}")


def upgraded(r: RunReport) -> bool:
    """사내 프레임워크를 Spring Boot를 지원하는 버전으로 올린 실행이면 True를 반환한다.
    안내서가 이때만 업그레이드 절을 넣고, 한 일을 설명하는 문장에도 업그레이드를 넣는다."""
    return md_upgraded(r)


def _upgrade_fw(r: RunReport) -> str:
    name = md_text(r.upgrade.framework, 80) if str(r.upgrade.framework or "").strip() else ""
    return f"{name} 프레임워크" if name else "사내 프레임워크"


def _upgrade_title(r: RunReport) -> str:
    return f"{_upgrade_fw(r)}를 업그레이드했습니다"


# 사유 없이 이름만 담은 항목에 붙일 말(항목 코드별)
UPGRADE_NAMES_KO = {
    "XML_BEANS_KEPT": "남긴 Bean", "CORE_BEAN_KEPT": "남긴 Bean", "PLACEHOLDER_KEPT": "남긴 Bean",
    "DATASOURCE_KEPT": "DB 연결 Bean", "DATASOURCE_OPTIONS": "DB 연결 Bean", "DISPATCHER_CARRIED": "옮긴 Bean",
    "DISPATCHER_NOT_CARRIED": "겹치는 Bean", "WEB_INIT_PARAM": "이름", "WEB_FOLLOWUP": "이름", "REMOVED_MODULE": "모듈",
    "PARENT_KEPT": "부모 pom", "BOM_PIN_KEPT": "BOM", "RUNTIME_DEPENDENCY": "라이브러리", "XMLNS": "파일", "CONFIG_PATH": "설정 파일",
    "NOT_WEB": "모듈", "MONGO_OPTIONAL": "조회 activity", "UNREADABLE": "내용", "TX_MANAGERS": "트랜잭션 관리자",
    "CLASSIFIER_REMOVED": "아티팩트와 구분자", "CLASSIFIER_KEPT": "파일",
    "GROUP_CHANGED": "예전 선언",
}
XMLNS_KINDS_KO = {"service": "서비스 XML 파일", "query": "SQL 파일"}


def _upgrade_item_ko(it: dict, code: str, fw: str = "") -> str:
    """확인 항목 한 줄을 만든다. 사유 코드는 한국어로 바꾸고 이름은 코드 구간으로 둔다.
    예전 보고서의 영어 문장은 인수인계 줄과 같은 번역을 쓴다."""
    what = " ".join(str(it.get("what", "") or "").split())
    if _ENGLISH_RUN.search(what) and not any(c for c, _ in upgrade_item_parts(what, UPGRADE_REASONS_KO, code)
                                               if c != UNREADABLE_PART):
        ko = tr_line(LANG, what)
        if ko != what:
            f = str(it.get("file", "") or "").strip()
            head = f"{md_span(f, 200)}: " if f else ""
            tag = f"{md_span(it.get('code', ''), 40)} " if code == "(other)" else ""
            return f"- {tag}{head}{md_text(ko, 800)}"
    return "- " + item_line(it, UPGRADE_REASONS_KO, UPGRADE_NAMES_KO, XMLNS_KINDS_KO, text=lambda t, _n=0: t,
                            with_code=code == "(other)", fw=fw)


def module_how_ko(u: Any, m: dict) -> str:
    """모듈 표의 「처리」 칸을 만든다. 바꾸지 않은 모듈과 Spring Boot 방식 모듈은 그 사실대로 쓴다."""
    if row_flag(m, "changed") is False:
        return "바꾼 것 없음"
    if module_made_application(u, m):
        return "Spring Boot 애플리케이션으로 바꿈"
    if row_flag(m, "boot_style") is True:
        return "Spring Boot 방식 모듈(프레임워크 버전만 올림)"
    if row_flag(m, "changed") is True and row_flag(m, "edited") is False:
        # 모듈 안의 파일은 그대로이고 부모 pom을 고친 것만 이 모듈에 적용된다. edited가 없는 예전 기록은 예전 말을 쓴다
        return "파일은 그대로이고 부모 pom의 변경이 적용됨"
    return "버전과 XML 설정에서 필요한 부분만 고침"


# 업그레이드 절 첫 문단에서 새로 만든 보완 클래스를 부르는 말(markdown.SAFEGUARD_FILES_EN과 같은 키)
SAFEGUARD_FILES_KO = {"keep-open-written": "forward 뒤에도 응답을 열어 두는 클래스",
                      "jsp-mapping-written": "프로젝트 서블릿이 JSP 주소를 받게 하는 클래스"}


def _upgrade_paragraph(u: Any, fw: str, normalized: bool = False) -> str:
    """업그레이드 절의 첫 문단을 만든다. 업그레이드 기록이 말하는 일만 쓴다(``markdown.upgrade_kind``).
    ``normalized``면 모듈 밖 폴더의 파일을 모듈로 옮긴 실행이라 구조를 바꾸지 않았다고 쓰지 않는다."""
    kept = version_kept(u)
    counts = dict(u.counts or {})
    # 첫 문장은 프레임워크 버전, 다음 문장은 프로젝트에 한 일이다. 주어를 문장 안에서 바꾸지 않는다
    first = (f"{fw}는 이미 Spring Boot를 지원하는 버전이라 버전은 그대로 두었습니다. 자동 변환(OpenRewrite) 다음 단계에서"
             if kept else f"자동 변환(OpenRewrite) 다음 단계에서 {fw}를 Spring Boot를 지원하는 버전으로 올렸습니다. 이어서")
    if upgrade_kind(u) == "application":
        what = "`web.xml`과 dispatcher 설정은" if int(counts.get("dispatcher_files") or 0) else "`web.xml`은"
        made = made_applications(u)
        who = ("프로젝트를" if whole_project_made(u) else f"웹 모듈({md_span(', '.join(made), 200)})을")
        generated = "".join(f", {SAFEGUARD_FILES_KO[c]}" for c in safeguards_written(u))
        keep = "" if normalized else "프로젝트 구조는 그대로 둔 채 "
        text = (f"{first} {keep}{who} Spring Boot 애플리케이션으로 바꿨습니다. {what} Spring Boot "
                f"설정(`application.properties`, 새로 만든 애플리케이션 클래스{generated})으로 옮겼습니다.")
        if u.kept_xml:
            text += " 애플리케이션 컨텍스트 XML은 그대로 두고 애플리케이션 클래스에서 불러옵니다."
    else:
        fixes = int(counts.get("xml_fixes") or 0) + int(counts.get("logback_fixes") or 0)
        what = "pom과 XML 설정을" if fixes else "pom을"
        text = (f"{first} {what} 그 버전에 맞췄습니다. 모듈 밖 폴더의 파일을 모듈로 옮긴 것 말고는 프로젝트 구조를 바꾸지 "
                "않았습니다." if normalized else f"{first} {what} 그 버전에 맞췄고, 프로젝트 구조는 바꾸지 않았습니다.")
    return text + " 사내 부모 pom과 필수 아티팩트는 적용하지 않았습니다."


def _upgrade_after(r: RunReport) -> str:
    """업그레이드 뒤에 실행한 단계를 한 문장으로 만든다. 빌드를 했으면 결과는 머리 표에 맡긴다."""
    if r.final_build is not None and r.final_build.ok:
        return "업그레이드한 프로젝트는 이어서 빌드했습니다."
    if r.final_build is not None:
        return "업그레이드한 프로젝트는 이어서 빌드했습니다. 그 결과는 맨 위 표의 결과 칸을 봐 주세요."
    if _aborted(r):
        return "업그레이드한 뒤 빌드 전에 실행이 끝났습니다. 멈춘 이유는 「확인해 주세요」에 있습니다."
    return "업그레이드한 뒤 빌드 전에 실행이 끝났습니다."


def upgrade_check_lines(r: RunReport) -> list[str]:
    """업그레이드 절의 「직접 확인해 주세요」를 만든다. 확인 항목이 없으면 빈 목록을 반환한다.
    항목은 코드별로 묶고, 묶음마다 뜻과 할 일을 한 문장으로 쓴 뒤 항목을 최대 20개까지 보여 준다."""
    u = r.upgrade
    groups = upgrade_groups(u)
    if not groups:
        return []
    listed = sum(len(v) for v in groups.values())
    total = max(int(u.items_total or 0), listed)
    lead = (f"업그레이드하면서 사람이 확인해야 할 곳이 {total}건 있습니다. 종류별로 묶었고, 항목마다 파일과 이름을 "
            f"적었습니다. 전체 목록은 실행 폴더의 {_code(UPGRADE_ITEMS_FILE)}에 있습니다(운영 담당자에게 요청해 주세요).")
    if total > listed:
        lead += f" 보고서에는 앞의 {listed}건만 담았습니다."
    L = [f"### {CONVERT_CHECK_TITLE}", "", lead, ""]
    for code, title, sentence in UPGRADE_GROUPS_KO:
        items = groups.get(code)
        if not items:
            continue
        tail = bean_java.kept_group_tail_ko(r) if code == "XML_BEANS_KEPT" else ""
        L += [f"**{title} ({len(items)}건)**", "", sentence + tail, ""]
        for it in items[:UPGRADE_GROUP_MAX]:
            # 옮긴 단계가 지운 파일을 가리키는 항목은 원래 파일이라고 밝힌다. 그 밖의 항목은 그대로다
            shown, gone = bean_java.gone_item(r, it)
            line = _upgrade_item_ko(shown, code, str(u.framework or ""))
            if gone:
                line = "- " + bean_java.gone_line(bean_java.GONE_PLACE_KO.format(path=md_span(gone, 200)), line[2:])
            L.append(line)
        if len(items) > UPGRADE_GROUP_MAX:
            L.append(_more(len(items) - UPGRADE_GROUP_MAX))
        L.append("")
    return L


def framework_upgrade_lines(r: RunReport) -> list[str]:
    """사내 프레임워크를 업그레이드한 실행의 절을 만든다. 업그레이드하지 않은 실행이면 빈 목록을 반환한다.
    머리 표 바로 아래, 사내 프레임워크 절 앞에 둔다. 버전, 모듈, 개수 표, 불러오는 XML, 확인 항목을 담는다.

    Data: `RunReport.upgrade` (`sbmig.core.models.UpgradeInfo`). The English twin is
    `markdown.framework_upgrade_lines`. `upgraded=False` gives no section (the run continued as a reduced one and
    the framework block says so). Contract: docs/FW-UPGRADE.md sections 10, 11."""
    if not upgraded(r):
        return []
    u = r.upgrade
    fw = _upgrade_fw(r)
    L = [f"## {_upgrade_title(r)}", ""]
    L += [_upgrade_paragraph(u, fw, layout_normalized(r)) + bean_java.upgrade_tail_ko(r), ""]
    facts = []
    if u.to_version and version_kept(u):
        facts.append(f"- 프레임워크 버전: {md_span(u.to_version, 60)}(바뀌지 않았습니다)")
    elif u.to_version and version_unknown(u):
        facts.append(f"- 프레임워크 버전: {md_span(u.to_version, 60)}(올리기 전 버전은 읽지 못했습니다)")
    elif u.to_version and versions_differ(u):
        facts.append(f"- 프레임워크 버전: {md_span(u.from_version, 60)} → {md_span(u.to_version, 60)}"
                     "(모듈마다 올리기 전 버전이 달라 가장 낮은 버전을 적었습니다. 모듈별 버전은 아래 표에 있습니다)")
    elif u.to_version and u.from_version == u.to_version:
        # 모듈별 버전이 없는 예전 기록: 일부 모듈만 이 버전보다 아래였다
        facts.append(f"- 프레임워크 버전: {md_span(u.to_version, 60)}(일부 모듈의 버전을 이 버전으로 올렸습니다)")
    elif u.to_version:
        facts.append(f"- 프레임워크 버전: {md_span(u.from_version, 60)} → {md_span(u.to_version, 60)}")
    if u.boot_version:
        facts.append(f"- Spring Boot 버전: {md_span(u.boot_version, 60)}")
    if facts:
        L += facts + [""]
    mods = [m for m in (u.modules or []) if isinstance(m, dict)]
    if mods:
        own = module_versions(u) if versions_differ(u) else {}
        L += (["| 모듈 | 처리 | 패키징 | 올리기 전 버전 |", "|---|---|---|---|"] if own else
              ["| 모듈 | 처리 | 패키징 |", "|---|---|---|"])
        for m in mods[:UPGRADE_LIST_MAX]:
            web = str(m.get("web", "")).lower() == "true"
            how = module_how_ko(u, m)
            pk = str(m.get("packaging", "") or "").strip()
            # 표 칸 안에서는 코드 구간의 | 도 칸을 나눈다. 그래서 이스케이프한다
            path = md_span(m.get("path", "") or ".", 200).replace("|", "\\|")
            pack = md_span(pk, 20).replace("|", "\\|") if pk else "-"
            if own:
                ver = own.get(str(m.get("path") or "."), "")
                L.append(f"| {path} | {how} | {pack} | {md_span(ver, 40).replace('|', chr(92) + '|') if ver else '-'} |")
            else:
                L.append(f"| {path} | {how} | {pack} |")
        if len(mods) > UPGRADE_LIST_MAX:
            L += ["", f"그 밖에 모듈 {len(mods) - UPGRADE_LIST_MAX}개가 더 있습니다."]
        L.append("")
    counts = dict(u.counts or {})
    # 0인 줄은 빼고 보여 준다. 하지 않은 일을 하나씩 세면 읽기만 어렵다
    rows = [(bean_java.count_label_ko(r, k, label), counts[k]) for k, label in UPGRADE_COUNTS_KO
            if int(counts.get(k) or 0)]
    if rows:
        L += ["| 업그레이드한 것 | 개수 |", "|---|---|"] + [f"| {label} | {int(n)} |" for label, n in rows] + [""]
    L += [_upgrade_after(r), ""]
    L += _plain_list("애플리케이션 클래스가 불러오는 XML 설정 파일",
                     "애플리케이션 클래스가 `@ImportResource`로 불러오는 파일입니다. 이 파일에 남은 Bean은 예전처럼 XML로 "
                     "정의됩니다.", list(u.kept_xml or []), lambda x: f"- {md_span(x, 300)}", UPGRADE_LIST_MAX)
    L += _plain_list("옮긴 파일", "리소스 폴더로 옮긴 설정 파일의 새 경로입니다.", list(u.moved or []),
                     lambda x: f"- {md_span(x, 300)}", UPGRADE_LIST_MAX)
    L += _plain_list("없앤 파일", "Spring Boot 설정으로 옮겨서 더는 필요 없는 파일입니다.", list(u.removed or []),
                     lambda x: f"- {md_span(x, 300)}", UPGRADE_LIST_MAX)
    L += upgrade_check_lines(r)
    L += _plain_list("업그레이드 중 남은 오류", "업그레이드하면서 처리하지 못한 오류입니다. 원문 그대로 적었습니다.",
                     [e for e in (u.errors or []) if str(e).strip()], None, UPGRADE_LIST_MAX)
    return L


def upgrade_pointer(r: RunReport) -> Optional[str]:
    """업그레이드 절에 확인 항목이 있으면 「확인해 주세요」 앞쪽에 둘 안내를 반환한다. 없으면 None을 반환한다."""
    if not upgraded(r):
        return None
    listed = sum(len(v) for v in upgrade_groups(r.upgrade).values())
    total = max(int(r.upgrade.items_total or 0), listed)
    if not total:
        return None
    return (f"**프레임워크 업그레이드에서 확인할 곳 {total}건** — 위 「{_upgrade_title(r)}」 절의 「{CONVERT_CHECK_TITLE}」를 "
            "먼저 봐 주세요.")


def _before_word(r: RunReport) -> str:
    """버전 표의 변경 전 칸 제목을 반환한다. 전환한 실행이면 생성한 프로젝트의 값이라고 쓴다."""
    return "생성한 프로젝트" if converted(r) else "변경 전"


def conversion_pointer(r: RunReport) -> Optional[str]:
    """전환 절에 확인 항목이 있으면 「확인해 주세요」 첫 항목으로 쓸 안내를 반환한다. 없으면 None을 반환한다."""
    if not converted(r):
        return None
    total = max(int(r.conversion.queue_total or 0), len(r.conversion.queue or []))
    if not total:
        return None
    return (f"**사내 규정 전환에서 확인할 곳 {total}건** — 위 「{_conv_title(r)}」 절의 「{CONVERT_CHECK_TITLE}」를 먼저 "
            "봐 주세요.")


# ------------------------------------------------------------------------------------------------------ 전환 내용
def _reason_ko(reason: str) -> str:
    """버전 변경 줄의 이유 코드를 비고 문장으로 바꾼다. 모르는 코드는 기존 번역을 쓴다."""
    reason = str(reason or "")
    if not reason:
        return "-"
    if reason in REASON_KO:
        return REASON_KO[reason]
    if reason.startswith("advisory:"):
        return f"{_code(reason.split(':', 1)[1])} 교체 권고"
    m = _TRIGGER_RE.match(reason)
    if m:
        return f"사내 선택 아티팩트로 대체({', '.join(_code(x.strip()) for x in m.group('m').split(','))})"
    return tr_reason(LANG, reason)


def _before_cell(c: VersionChange) -> str:
    if c.before_source == "managed":
        return f"{c.before} (부모 pom에서 지정)" if c.before else "부모 pom에서 지정"
    if c.before_source == "absent" and not c.before:
        return "없음"
    return c.before or "-"


def _after_cell(c: VersionChange) -> str:
    if c.after_source == "removed":
        return "삭제"
    if c.after_source == "managed" and not c.after:
        return "부모 pom에서 지정"
    if (c.carried_over or c.boot_bom_pin) and c.after:
        return f"{c.after} (pom에 직접 지정)"
    if c.after_source == "managed":
        return f"{c.after} (부모 pom에서 지정)"
    return c.after or "-"


def _dep_item(item: str) -> Optional[str]:
    """추가 / 제거 목록의 한 항목(``g:a[:v] (tag)``)을 백틱과 한국어 설명으로 바꾼다. 부모 pom은 위 표에 있어서 뺀다."""
    s = str(item or "").strip()
    if not s or s.startswith("parent "):
        return None
    prefix = ""
    if s.startswith("bom "):
        prefix, s = "BOM ", s[4:]
    m = re.match(r"^(?P<coord>\S+)(?: \((?P<tag>.+)\))?$", s)
    if not m:
        return prefix + _code(s)
    tag = m.group("tag")
    return prefix + _code(m.group("coord")) + (f" ({_reason_ko(tag)})" if tag else "")


def conversion_lines(r: RunReport) -> list[str]:
    """``## 전환 내용``을 만든다. Java, Spring Boot, 부모 pom 표와 의존성 버전 표, 추가 / 제거한 의존성을 담는다.
    인수인계 데이터가 없거나 바뀐 것이 없으면 빈 목록을 반환한다."""
    h = r.handover
    jars = removed_jars_ko(r)
    tidy = version_tidy_ko(r) + jars
    if h is None:
        return ["## 전환 내용", ""] + tidy if tidy else []
    tops = []
    for label, b, a, empty in (("Java", h.java_before, h.java_after, "없음"),
                               ("Spring Boot", h.spring_boot_before, h.spring_boot_after, "사용하지 않음"),
                               ("부모 pom", h.parent_before, h.parent_after, "없음")):
        if not (b or a) or _same_version(b, a):
            continue
        if label == "부모 pom":
            tops.append((label, _parents(b) if b else empty, _parents(a) if a else empty))
        else:
            tops.append((label, _cell(b, 60) if b else empty, _cell(a, 60) if a else empty))
    changes = [c for c in h.changes if c.kind != "parent" and not _same_change(c)]
    tidied = tidy_removed_keys(r)
    tidy = version_tidy_ko(r, with_table=bool(changes)) + jars
    added = [x for x in (_dep_item(i) for i in h.added) if x]
    removed = [x for x in (_dep_item(i) for i in h.removed) if x]
    if not (tops or changes or added or removed):
        return ["## 전환 내용", ""] + tidy if tidy else []
    L = ["## 전환 내용", ""]
    if tops:
        # 전환한 실행의 변경 전 값은 생성한 프로젝트의 값이다
        L += [f"| 항목 | {_before_word(r)} | 변경 후 |", "|---|---|---|"]
        L += [f"| {label} | {b} | {a} |" for label, b, a in tops]
        L.append("")
    if changes:
        L += ["### 의존성 버전", "", f"| 항목 | {_before_word(r)} | 변경 후 | 비고 |", "|---|---|---|---|"]
        for c in changes:
            warn = "⚠ " if c.carried_over or c.boot_bom_pin else ""
            L.append(f"| {warn}{KIND_KO.get(c.kind, c.kind)} {_code(_cell(c.key, 120))} | {_cell(_before_cell(c), 120)} | "
                     f"{_cell(_after_cell(c), 120)} | "
                     f"{TIDY_TITLE if tidied_change(c, tidied) else _cell(_reason_ko(c.reason), 200)} |")
        L.append("")
        cells = " ".join(_before_cell(c) + " " + _after_cell(c) for c in changes)
        if "부모 pom에서 지정" in cells:
            L += ["\"부모 pom에서 지정\"은 pom에 버전을 적지 않고 부모 pom이나 BOM이 정한 버전을 쓴다는 뜻입니다.", ""]
        carried = [c for c in changes if c.carried_over]
        pinned = [c for c in changes if c.boot_bom_pin and not c.carried_over]
        if carried:
            lead = f"⚠ 표시한 의존성 {len(carried)}개는" if not pinned else f"⚠ 표시한 의존성 중 {len(carried)}개는"
            L += [f"{lead} 새 부모 pom과 Spring Boot BOM에 버전이 없습니다. 빌드가 되도록 기존에 쓰던 버전을 pom에 직접 "
                  "적어 두었으며, Spring Boot 4에서 동작하는지는 확인이 필요합니다.", ""]
        if pinned:
            lead = f"⚠ 표시한 의존성 {len(pinned)}개는" if not carried else f"나머지 {len(pinned)}개는"
            L += [f"{lead} 새 부모 pom에 버전이 없어 Spring Boot BOM의 버전을 pom에 직접 적었습니다. 기존 버전과 다르므로 "
                  "동작을 확인해 주세요.", ""]
    elif tops:
        L += ["의존성 버전은 바뀌지 않았습니다.", ""]
    if added:
        L.append(f"- 추가한 의존성: {', '.join(added)}")
    if removed:
        L.append(f"- 제거한 의존성: {', '.join(removed)}")
    if added or removed:
        L.append("")
    return L + tidy


# ------------------------------------------------------------------------------------------- 빌드 뒤 버전 정리
TIDY_TITLE = "빌드 뒤 버전 표기 정리"   # 전환 내용의 하위 절 제목이자 의존성 버전 표의 비고
TIDY_LIST_MAX = 8                    # 지운 버전 표기 표의 최대 줄 수(나머지는 changes.patch)
TIDY_ITEM_MAX = 10                   # 확인해 주세요 항목에 적는 의존성의 최대 개수
# 읽는 사람이 알아야 하는 정리하지 않은 이유. 설정을 끈 경우, 중지 요청, 내부 오류는 쓰지 않는다
TIDY_NOT_DONE_KO = {
    "time-budget": "실행 시간이 다 되어, 부모 pom과 Spring Boot가 버전을 관리하는 의존성의 버전 표기는 정리하지 않았습니다.",
    "no-capture": "부모 pom과 Spring Boot가 관리하는 버전 목록을 읽지 못해, pom에 적힌 버전 표기는 정리하지 않았습니다.",
}
TIDY_SAME_KO = "pom의 버전은 최종 빌드가 성공했을 때와 같습니다."


def _tidy(r: RunReport) -> Any:
    return getattr(r, "version_tidy", None)


def _tidy_item(x: Any) -> str:
    """버전 정리 행의 항목 칸을 만든다. 프로퍼티는 이름 앞에 프로퍼티라고 쓴다."""
    key = _code(_cell(x.key, 160))
    return f"프로퍼티 {key}" if x.kind == "property" else key


def _tidy_place(x: Any) -> str:
    """버전 정리 행이 pom의 어디에 있었는지 쓴다. pom을 여는 사람이 찾을 수 있게 절 이름을 붙인다."""
    pom = _code(_cell(x.pom or "pom.xml", 200))
    if x.kind == "management":
        return f"{pom}의 `<dependencyManagement>`"
    if x.kind == "property":
        return f"{pom}의 `<properties>`"
    return pom


def _tidy_now(x: Any) -> str:
    """버전 표기를 지운 뒤 쓰는 버전을 쓴다. 관리 버전을 모르면 부모 pom이 정한다고 쓴다."""
    if x.kind == "property" and x.managed:
        return f"{_cell(x.managed, 60)} (부모 pom의 값, 이 프로퍼티를 쓰는 의존성 모두)"
    if x.managed:
        return _cell(x.managed, 60)
    return "지움" if x.kind == "property" else "부모 pom에서 지정"


def _tidy_above(x: Any) -> bool:
    """적혀 있던 버전이 관리 버전보다 높거나 비교할 수 없는 행이면 True를 반환한다. 지우면 버전이 낮아질 수 있다."""
    return x.relation not in ("same", "older")


def _tidy_lowered(x: Any) -> bool:
    """지워서 라이브러리 버전이 낮아졌을 수 있는 행이면 True를 반환한다.
    쓰는 곳이 없어 지운 프로퍼티는 관리 값이 없으므로 표시하지 않는다."""
    if x.kind == "property" and not x.managed:
        return False
    return _tidy_above(x)


def _tidy_sub(x: Any) -> str:
    """확인해 주세요 항목의 하위 줄 하나를 만든다. 적힌 버전, 관리 버전, 위치 순이다."""
    managed = f", 관리 버전 {_cell(x.managed, 60)}" if x.managed else ""
    return f"{_tidy_item(x)}: pom에 적힌 버전 {_cell(x.version or '-', 60)}{managed} ({_tidy_place(x)})"


def _tidy_subs(rows: list[Any]) -> str:
    """버전 정리의 확인 항목 아래에 붙일, 담당자가 볼 버전 표기 목록을 만든다. ``TIDY_ITEM_MAX``를 넘으면 나머지는 개수만 쓴다."""
    parts = [_tidy_sub(x) for x in rows[:TIDY_ITEM_MAX]]
    if len(rows) > TIDY_ITEM_MAX:
        parts.append(f"외 {len(rows) - TIDY_ITEM_MAX}개")
    return _subs(parts)


def version_tidy_ko(r: RunReport, with_table: bool = False) -> list[str]:
    """``## 전환 내용`` 끝에 붙일 버전 정리 줄을 만든다. 지운 버전 표기의 개수와 짧은 표다.
    정리하지 않았으면 읽는 사람에게 필요한 경우에만 한 문장을 쓴다. 쓸 것이 없으면 빈 목록을 반환한다."""
    t = _tidy(r)
    if t is None:
        return []
    why = tidy_why_code(t.why)
    if t.state in ("skipped", "reverted") and why in TIDY_NOT_DONE_KO:
        return [f"{TIDY_NOT_DONE_KO[why]} {TIDY_SAME_KO}", ""]
    rows = list(t.removed or []) if t.state in ("applied", "partial") else []
    if not rows:
        return []
    deps = list(dict.fromkeys(x.key for x in rows if x.kind != "property"))
    props = list(dict.fromkeys(x.key for x in rows if x.kind == "property"))
    if deps:
        lead = (f"최종 빌드가 성공한 뒤, 부모 pom과 Spring Boot가 버전을 관리하는 의존성 {len(deps)}개에서 pom의 버전 "
                "표기를 지웠습니다.")
        if props:
            lead += f" 부모 pom의 값과 겹치거나 쓰는 곳이 없는 버전 프로퍼티 {len(props)}개도 지웠습니다."
    else:
        lead = (f"최종 빌드가 성공한 뒤, 부모 pom의 값과 겹치거나 쓰는 곳이 없는 버전 프로퍼티 {len(props)}개를 "
                "pom에서 지웠습니다.")
    lead += " 지운 뒤 다시 빌드해 성공을 확인했습니다. 이제 부모 pom이나 BOM이 정한 버전을 씁니다."
    L = [f"### {TIDY_TITLE}", "", lead, ""]
    if with_table:
        # 위 표는 원래 프로젝트와 결과를, 이 표는 최종 빌드 때와 결과를 비교한다
        L += ["아래 표의 적혀 있던 버전은 최종 빌드가 성공했을 때 pom에 적혀 있던 버전입니다. 위 \"의존성 버전\" 표의 "
              "변경 전 값은 원래 프로젝트의 버전이라 서로 다를 수 있습니다.", ""]
    L += ["| 항목 | pom에 적혀 있던 버전 | 이제 쓰는 버전 | 위치 |", "|---|---|---|---|"]
    for x in rows[:TIDY_LIST_MAX]:
        warn = "⚠ " if _tidy_lowered(x) else ""
        L.append(f"| {warn}{_tidy_item(x)} | {_cell(x.version or '-', 60)} | {_tidy_now(x)} | {_tidy_place(x)} |")
    L.append("")
    if len(rows) > TIDY_LIST_MAX:
        L += [f"나머지 {len(rows) - TIDY_LIST_MAX}개는 `changes.patch`에서 볼 수 있습니다.", ""]
    if getattr(t, "measured", "") == "planned":
        # 정리 뒤 Maven에서 다시 읽지 못했다. 표의 이제 쓰는 버전은 예상한 값이다
        L += ["표의 이제 쓰는 버전은 정리할 때 예상한 버전입니다. 정리한 뒤 Maven에서 다시 읽어 확인하지는 못했습니다.", ""]
    above = [x for x in rows if _tidy_lowered(x)]
    if above:
        how = ("관리 버전보다 높았습니다. 버전이 낮아졌지만" if all(x.relation == "newer" for x in above)
               else "관리 버전보다 높거나 서로 비교할 수 없는 버전이었습니다. 관리 버전으로 바뀌었지만")
        props = ("표시한 프로퍼티는 그 프로퍼티를 쓰는 의존성 모두의 버전을 바꿉니다. "
                 if any(x.kind == "property" for x in above) else "")
        L += [f"⚠ 표시한 {len(above)}개는 pom에 적혀 있던 버전이 {how} 빌드는 성공했습니다. {props}동작이 바뀌지 "
              "않는지 확인해 주세요.", ""]
    return L


TIDY_DIFF_NOTE = "최종 빌드가 성공한 뒤 버전 표기를 정리하면서 지운 줄도 이 diff에 있습니다(위 「전환 내용」)."


def tidied_poms(r: RunReport) -> set[str]:
    """버전 정리로 실제로 줄이 지워진 pom 경로를 반환한다. 코드 수정 내역의 diff에 그 사실을 적는 데 쓴다."""
    t = _tidy(r)
    if t is None or t.state not in ("applied", "partial"):
        return set()
    return {x.pom for x in t.removed or [] if x.pom}


def tidy_one_by_one_ko(which: str) -> str:
    """되살린 버전 표기를 하나씩 지워 볼 때의 안내를 만든다. ``which``는 다른 모듈이 필요로 할 수 있는 버전이다."""
    return ("목록의 버전 표기는 한꺼번에 되살렸습니다. 그래서 일부는 하나씩 지워도 빌드가 성공할 수 있습니다. 다만 하나를 "
            "지운 뒤에는 그 라이브러리를 쓰는 기능을 실행해서도 확인해 주세요. 프로젝트의 다른 모듈이 " + which +
            " 버전을 필요로 할 수 있고, 그런 차이는 빌드가 성공해도 실행할 때에야 드러날 수 있습니다.")


def _tidy_check(head: str, text: str, rows: list[Any], which: str) -> str:
    """버전 정리의 확인 항목 하나를 만든다. 둘 이상이면 하나씩 지울 때의 안내를 덧붙인다."""
    tail = f" {tidy_one_by_one_ko(which)}" if len(rows) > 1 else ""
    return f"**{head}** — {text}{tail}" + _tidy_subs(rows)


# 오케스트레이터가 pom을 되돌리지 못했을 때 남기는 후속 조치 줄. 안내서는 이 줄 대신 아래 항목을 쓴다
_TIDY_UNCONFIRMED_LINE = re.compile(r"^version tidy: .+ could not be put back after a failed rebuild, .*"
                                    r"take (?:it|them) from commit (?P<sha>[0-9a-f]+) ")


# 지원 종료 라이브러리 마무리가 파일을 되돌리지 못했을 때 남기는 후속 조치 줄. 안내서는 이 줄 대신 아래 항목을 쓴다
_EOL_UNCONFIRMED_LINE = re.compile(r"^end-of-life library completion: (?P<files>.+?) could not be put back after a "
                                   r"failed try, .*take (?:it|them) from commit (?P<sha>[0-9a-f]+) ")
_EOL_IGNORED_LINE = re.compile(r"^end-of-life library completion: (?P<files>.+?) could not be put back after a failed "
                               r"try: the project's ignore rules hide (?:it|them) and sbmig keeps no copy")


def completion_unconfirmed_item(r: RunReport) -> Optional[str]:
    """지원 종료 라이브러리의 남은 부분을 바꾸다 실패한 뒤 파일을 되돌리지 못한 실행의 확인 항목을 만든다.
    그런 실행이 아니면 None을 반환한다. 결과가 어느 빌드로도 확인되지 않았다는 것과 되돌리지 못한 파일을 적는다."""
    flagged = "library-completion-unconfirmed" in (r.flags or [])
    if not flagged and not any(c.state == "unconfirmed" for c in r.library_completions or []):
        return None
    ign = next((m for m in (_EOL_IGNORED_LINE.match(str(ln)) for ln in r.manual_followups or []) if m), None)
    m = next((m for m in (_EOL_UNCONFIRMED_LINE.match(str(ln)) for ln in r.manual_followups or []) if m), None)
    src = ign or m
    files = [] if src is None or src.group("files") == "the project" else [x.strip() for x in src.group("files").split(",")]
    if ign is not None:
        where = (" 이 파일에는 자동 수정이 쓴 내용이 남아 있습니다. sbmig가 크기나 개수 제한 때문에 복사본을 두지 않은 "
                 "파일이라 되돌릴 수 없었습니다. 결과를 쓰기 전에 처음 올린 프로젝트의 파일과 비교해 주세요.")
    elif m is not None:
        where = (f" 마지막으로 성공한 빌드의 프로젝트는 커밋 {_code(m.group('sha'))}에 있습니다. 결과를 쓰기 전에 아래 파일을 그 "
                 "커밋에서 가져오거나, 결과를 빌드해 확인해 주세요.")
    else:
        where = " 결과를 쓰기 전에 빌드해 확인해 주세요."
    subs = [_code(_cell(x, 200)) for x in files[:TIDY_ITEM_MAX]]
    if len(files) > TIDY_ITEM_MAX:
        subs.append(f"외 {len(files) - TIDY_ITEM_MAX}개")
    ignored = ign is not None or any(c.state == "unconfirmed" and c.why == "ignored-file-changed"
                                     for c in r.library_completions or [])
    happened = (IGNORED_CHANGED_KO if ignored else "최종 빌드가 성공한 뒤 지원 종료 라이브러리의 남은 부분을 바꾸고 다시 "
                "빌드했는데 실패했습니다. 그런데 바꾼 파일을 원래대로 되돌리지 못했습니다.")
    return (f"**{UNCONFIRMED_LEAD}** — {happened} 그래서 결과는 어느 빌드로도 확인되지 않았고, 이번 실행은 성공이 "
            "아닙니다." + where + _subs(subs))


def version_tidy_unconfirmed_item(r: RunReport) -> Optional[str]:
    """정리한 뒤의 빌드가 실패했는데 pom을 되돌리지 못한 실행의 확인 항목을 만든다. 그런 실행이 아니면 None을 반환한다.
    결과가 어느 빌드로도 확인되지 않았다는 것과 되돌리지 못한 pom을 적는다."""
    t = _tidy(r)
    if t is None or t.state != "unconfirmed":
        return None
    by_pom: dict[str, list[str]] = {}
    for x in t.removed or []:
        by_pom.setdefault(x.pom or "pom.xml", []).append(_tidy_item(x))
    sha = next((m.group("sha") for m in (_TIDY_UNCONFIRMED_LINE.match(str(ln)) for ln in r.manual_followups or [])
                if m), "")
    where = (f" 마지막으로 성공한 빌드의 pom은 커밋 {_code(sha)}에 있습니다. 결과를 쓰기 전에 이 pom을 그 커밋에서 "
             "가져오거나, 결과를 빌드해 확인해 주세요." if sha else " 결과를 쓰기 전에 빌드해 확인해 주세요.")
    subs = [f"{_code(_cell(pom, 200))}: " + ", ".join(keys[:TIDY_ITEM_MAX])
            + (f" 외 {len(keys) - TIDY_ITEM_MAX}개" if len(keys) > TIDY_ITEM_MAX else "")
            for pom, keys in by_pom.items()]
    return ("**빌드로 확인되지 않은 결과** — 최종 빌드가 성공한 뒤 버전 표기를 정리하고 다시 빌드했는데 실패했습니다. "
            "그런데 아래 pom은 버전 표기를 원래대로 되돌리지 못했습니다. 그래서 결과는 어느 빌드로도 확인되지 "
            "않았습니다." + where + _subs(subs))


def version_tidy_check_items(r: RunReport) -> list[str]:
    """버전 표기를 되살렸을 때 ``## 확인해 주세요``에 넣을 항목을 만든다. 되살린 것이 없으면 빈 목록을 반환한다.
    관리 버전보다 높은 버전과 낮은 버전은 할 일이 달라서 항목을 나눈다."""
    t = _tidy(r)
    if t is None or not t.kept:
        return []
    kept = list(t.kept)
    if t.state == "partial":
        out = []
        above = [x for x in kept if _tidy_above(x)]
        below = [x for x in kept if not _tidy_above(x)]
        if above:
            out.append(_tidy_check(
                "관리 버전보다 높은 버전을 유지한 의존성",
                "부모 pom이나 Spring Boot가 정한 버전으로는 빌드가 성공하지 않아, 아래 의존성은 pom에 적힌 버전을 그대로 "
                "두었습니다. 코드가 관리 버전으로도 동작할 수 있는지 확인하고, 관리 버전으로 옮길지는 담당 팀에서 판단해 "
                "주세요.", above, "더 높은"))
        if below:
            out.append(_tidy_check(
                "관리 버전보다 낮은 버전을 유지한 의존성",
                "부모 pom이나 Spring Boot가 정한 버전으로 올리면 빌드가 성공하지 않아, 아래 의존성은 pom에 적힌 낮은 "
                "버전을 그대로 두었습니다. 대부분 빌드 오류를 고치면서 일부러 적은 버전이고, 코드가 아직 예전 API를 "
                "쓴다는 뜻입니다. 코드를 새 API로 옮긴 뒤에 이 버전 표기를 지울 수 있습니다.", below, "더 낮은"))
        return out
    if t.state == "reverted" and tidy_why_code(t.why) == "build-failed":
        return [_tidy_check(
            "pom에 적힌 버전을 그대로 둔 의존성",
            "최종 빌드가 성공한 뒤 부모 pom과 Spring Boot가 관리하는 버전 표기를 pom에서 지워 보았지만, 지운 상태로는 "
            "빌드가 성공하지 않았습니다. 그래서 아래 버전 표기를 모두 원래대로 두었습니다. 관리 버전으로 옮길지는 담당 "
            "팀에서 판단해 주세요.", kept, "pom에 적힌")]
    return []


# ------------------------------------------------------------------------------------------ 결과물에 빠진 파일
PACKAGED_LEAD = "결과물에 빠진 파일"            # 산출물 비교 항목의 머리
PACKAGED_UNKNOWN_LEAD = "결과물 비교"           # 비교하지 못했을 때 항목의 머리
PACKAGED_KIND_KO = {"resource": "설정과 리소스 파일", "page": "웹 파일(JSP, 정적 파일, `WEB-INF` 아래 파일)",
                    "descriptor": "`web.xml`", "class": "컴파일된 클래스", "deliverable": "함께 만들던 다른 산출물"}
PACKAGED_GROUPS_MAX = 8                       # 하위 줄로 적는 폴더와 종류 묶음의 최대 수
PACKAGED_EXAMPLES_MAX = 3                     # 묶음마다 적는 예시 파일 수
PACKAGED_ARTIFACTS_MAX = 3                    # 첫 문장에 적는 산출물 이름 수
# 비교하지 못한 이유 문장의 머리마다 (한국어 문장, 뒤에 붙은 내용의 이름, 뒤가 비었을 때 쓸 말).
# 뒤에 붙은 Maven 줄이나 오류는 그대로 보여 준다
PACKAGED_UNKNOWN_KO = {
    packaged.UNKNOWN_ASIS_BUILD: ("원래 프로젝트를 빌드해 산출물을 만들지 못했습니다.", "Maven이 남긴 오류 줄:", ""),
    packaged.UNKNOWN_ASIS_READ: ("원래 빌드의 산출물을 읽지 못했습니다.", "읽을 때 난 오류:", ""),
    packaged.UNKNOWN_NO_TIME: ("실행 시간이 모자라 원래 프로젝트를 빌드하지 않았습니다.", "", ""),
    packaged.UNKNOWN_TRIAL_BUILD: ("빌드 폴더의 산출물은 마지막으로 성공한 빌드 뒤에 실행한 시험 빌드가 만든 것이라, "
                                  "결과 프로젝트의 산출물로 비교할 수 없었습니다.", "그 빌드:",
                                  "프로젝트 전체 빌드"),
    packaged.UNKNOWN_RESULT_READ: ("결과 산출물을 읽지 못했습니다.", "읽을 때 난 오류:", ""),
    packaged.UNKNOWN_EMPTY: ("원래 빌드의 산출물에 비교할 파일이 하나도 없었습니다.", "", ""),
    # 이 두 머리의 문장은 classes_ko가 따로 만든다(JDK, 첫 오류, 모듈을 넣는다)
    packaged.UNKNOWN_CLASSES: ("클래스는 비교하지 않았습니다. 원래 빌드가 소스를 컴파일하지 못했습니다.", "", ""),
    packaged.UNKNOWN_ELSEWHERE: ("일부 모듈의 클래스는 비교하지 않았습니다. 원래 빌드는 컴파일했지만 산출물에 넣지 않았습니다.",
                                 "", ""),
    # 뒤에는 읽지 못한 항목의 개수만 붙는다
    packaged.UNKNOWN_PARTIAL: ("읽은 파일은 모두 결과물에 들어 있고, 읽지 못한 파일은 비교에 들어 있지 않습니다.",
                               "읽지 못한 파일은 {n}개입니다", ""),
}


def _artifact_names(paths: list[str]) -> str:
    """산출물 경로 목록을 파일 이름만 백틱으로 감싸 쉼표로 잇는다. 넘치면 외 N개를 붙인다."""
    names = list(dict.fromkeys(str(p).replace("\\", "/").rsplit("/", 1)[-1] for p in paths if p))
    out = ", ".join(md_span(n, 120) for n in names[:PACKAGED_ARTIFACTS_MAX])
    return out + (f" 외 {len(names) - PACKAGED_ARTIFACTS_MAX}개" if len(names) > PACKAGED_ARTIFACTS_MAX else "")


def _packaged_folder(module: str) -> str:
    """항목을 만든 원래 모듈 폴더를 쓴다. 최상위 모듈이면 그렇게 쓴다."""
    m = str(module or "").strip().strip("/")
    return f"{md_span(m, 160)} 폴더" if m and m != "." else "프로젝트 최상위 폴더"


def _packaged_example(key: str, rows: list) -> str:
    """예시 하나를 쓴다. 프로젝트 파일이 있으면 그 경로를, 산출물 안 이름이 다르거나 여럿이면 그 이름도 함께 쓴다."""
    if key.startswith("\0"):
        return md_span(rows[0].path, 200)
    names = list(dict.fromkeys(x.path for x in rows))
    text = md_span(key, 200)
    if len(names) > 1 or names[0].rsplit("/", 1)[-1] != key.rsplit("/", 1)[-1]:
        text += "(산출물 안 이름 " + ", ".join(md_span(n, 200) for n in names[:PACKAGED_EXAMPLES_MAX]) + \
            (f" 외 {len(names) - PACKAGED_EXAMPLES_MAX}개" if len(names) > PACKAGED_EXAMPLES_MAX else "") + ")"
    return text


def packaging_missing_item(r: RunReport) -> Optional[str]:
    """원래 빌드가 산출물에 넣던 파일이 결과 산출물에 없을 때 ``## 확인해 주세요`` 첫 항목을 만든다.
    그런 기록이 아니면 None을 반환한다. 종류별 개수, 원래 폴더별 예시, 시작하지 않을 수 있다는 점을 쓴다.

    Sentences only from `RunReport.packaging`; the run's verdict is never worded here (the check is not a
    verdict). "빌드는 성공했지만" only when `build_passed` is True. Contract: docs/INTERFACES.md "v2.1z-cv"."""
    pc = packaging_missing(r)
    if pc is None:
        return None
    counts = packaged_missing_counts(pc)
    rows = list(pc.missing or [])
    total = sum(counts.values()) or len(rows)
    asis = f"({_artifact_names(pc.asis_artifacts)})" if pc.asis_artifacts else ""
    result = f"({_artifact_names(pc.result_artifacts)})" if pc.result_artifacts else ""
    lead = f"원래 빌드가 만든 산출물{asis}에 들어 있던 파일 {total}개가 이관한 결과물{result}에는 들어 있지 않습니다."
    if counts:
        kinds = ", ".join(f"{PACKAGED_KIND_KO.get(k, md_span(k, 40))} {n}개" for k, n in counts.items())
        lead += f" 종류별로 {kinds}입니다."
    built = "빌드는 성공했지만, " if getattr(r, "build_passed", None) is True else ""
    lead += (f" {built}이 파일이 없으면 애플리케이션이 시작하지 않거나 일부 화면과 기능이 동작하지 않을 수 있습니다. "
             "아래 원래 폴더와 예시를 보고, 필요한 파일이 결과물에 들어가도록 옮겨 주세요.")
    groups: dict[tuple[str, str], list] = {}
    for k in packaged_kinds(pc):
        for x in rows:
            if x.kind == k:
                groups.setdefault((str(x.module or ""), k), []).append(x)
    subs = []
    for (module, k), xs in list(groups.items())[:PACKAGED_GROUPS_MAX]:
        # 원래 빌드가 한 파일을 여러 이름으로 넣었으면 그 프로젝트 파일을 한 번만 쓰고 산출물 안 이름을 함께 적는다
        units: dict[str, list] = {}
        for x in xs:
            units.setdefault(x.source or f"\0{x.path}", []).append(x)
        picked = list(units.items())[:PACKAGED_EXAMPLES_MAX]
        ex = ", ".join(_packaged_example(key, ys) for key, ys in picked)
        left = len(xs) - sum(len(ys) for _, ys in picked)
        more = f" 외 {left}개" if left > 0 else ""
        subs.append(f"{_packaged_folder(module)}의 {PACKAGED_KIND_KO.get(k, md_span(k, 40))}: {ex}{more}")
    shown = sum(len(xs) for xs in list(groups.values())[:PACKAGED_GROUPS_MAX])
    if len(rows) > shown:
        subs.append(f"여기 적지 않은 {len(rows) - shown}개는 `report.json`의 `packaging`에서 볼 수 있습니다.")
    if total > len(rows):
        subs.append(f"이 밖에 결과물에 없는 파일이 {total - len(rows)}개 더 있습니다(파일 이름은 기록하지 않았습니다).")
    unread = sum(int(c.get("uncompared", 0) or 0) for c in (pc.counts or {}).values() if isinstance(c, dict))
    if unread > 0:
        subs.append(f"파일 {unread}개는 크기나 시간 상한 때문에 읽지 못해 비교하지 못했습니다.")
    subs += [x for x in (adjustment_ko(a) for a in getattr(pc, "asis_adjustments", None) or []) if x]
    cls = classes_ko(pc)
    if cls:
        subs.append(cls)
    jdk = asis_jdk_ko(pc)
    if jdk:
        subs.append(jdk)
    return f"**{PACKAGED_LEAD}** — {lead}" + _subs(subs)


def asis_jdk_ko(pc: Any) -> str:
    """원래 프로젝트의 빌드 결과와 이관 결과를 비교한 절에, 원래 빌드에 쓴 JDK가 달랐다고 알리는 문장을 만든다.
    원래 빌드에 다른 JDK를 썼다는 기록이 없으면 빈 문자열이고, 비교 절에 JDK 이야기를 넣지 않는다."""
    other = asis_jdk_other(pc)
    if other is None:
        return ""
    major, mig = other
    # 요청자는 서버 설정을 바꿀 수 없다. 설정 이름은 쓰지 않는다
    head = f"비교용 원래 빌드는 JDK(버전 {major})로 실행했습니다."
    return head + (f" 이관 빌드는 JDK(버전 {mig})로 실행했습니다." if mig is not None else "")


def classes_ko(pc: Any) -> str:
    """원래 빌드가 컴파일하지 못해 클래스를 비교하지 않았으면 그 사실을 문장으로 만든다. 아니면 빈 문자열을 반환한다.
    설정한 JDK도 컴파일하지 못했으면 두 JDK를 적고 첫 오류는 그 JDK의 것을 쓴다. 서버 설정 이름은 쓰지 않는다."""
    why = str(getattr(pc, "why", "") or "")
    nc = no_class_fact(why)
    if nc is not None:
        # 출력 폴더에 class 파일이 없다. 오류 문장이 아니라 그 사실을 쓴다
        jdks = [j.strip() for j in nc["jdk"].split(",")]
        on = (f"JDK(버전 {jdks[0]}), JDK(버전 {jdks[1]}) 모두에서" if len(jdks) == 2 else f"JDK(버전 {jdks[0]})에서")
        mod = f"모듈({md_span(nc['module'], 160)})의" if nc["module"] else "프로젝트 최상위 폴더의"
        more = f" 다른 모듈 {nc['more']}개도 같습니다." if nc["more"] else ""
        return (f"클래스는 비교하지 않았습니다. 원래 빌드가 {on} {mod} Java 소스 {nc['sources']}개로 class 파일을 "
                f"하나도 만들지 못했습니다.{more} 그래서 원래 산출물에 클래스가 빠져 있을 수 있습니다.")
    el = packaged.classes_elsewhere(why)
    if el is not None:
        mod = f"모듈({md_span(el['module'], 160)})의" if el["module"] else "프로젝트 최상위 폴더의"
        more = f" 다른 모듈 {el['more']}개도 같습니다." if el["more"] else ""
        return (f"{mod} 클래스는 비교하지 않았습니다. 원래 빌드는 이 클래스를 컴파일했지만 원래 산출물에는 넣지 "
                f"않았습니다(따로 붙인 jar처럼 다른 곳에 넣었습니다).{more}")
    found = packaged.classes_uncompared(why)
    if found is None:
        return ""
    jdk, err = found
    jdks = [j.strip() for j in jdk.split(",")]
    if len(jdks) == 2:
        first = f"(JDK(버전 {jdks[0]})의 첫 오류: {md_span(err, 220)})" if err else ""
        where = f"JDK(버전 {jdks[0]}), JDK(버전 {jdks[1]}) 모두에서"
    else:
        first = f"(첫 오류: {md_span(err, 220)})" if err else ""
        where = f"JDK(버전 {jdk})에서"
    return (f"클래스는 비교하지 않았습니다. 원래 빌드가 {where} 소스를 컴파일하지 못했습니다{first}. "
            "그래서 원래 산출물에 클래스가 빠져 있을 수 있습니다.")


def adjustment_ko(a: Any) -> str:
    """원래 빌드를 비교용으로 다시 실행하며 바꾼 점 하나를 한국어 문장으로 만든다. 모르는 종류면 빈 문자열을 반환한다.
    프로젝트의 pom은 바꾸지 않고 복사본에서만 바꿨다는 점을 쓴다."""
    if not isinstance(a, dict):
        return ""
    plugin = md_span(a.get("plugin") or "-", 160)
    version = str(a.get("version") or "").strip()
    if a.get("kind") == "unpinned":
        pinned = f"pom에 적힌 버전({md_span(version, 60)})" if version else "pom에 적힌 버전"
        return (f"원래 빌드의 {plugin} 플러그인은 {pinned}으로는 실행되지 않아, 비교할 때만 Maven 기본 버전으로 바꿔 "
                "실행했습니다. 프로젝트의 pom은 바꾸지 않았습니다.")
    if a.get("kind") == "skipped":
        return (f"원래 빌드의 {plugin} 플러그인은 실행되지 않아 건너뛰고 비교했습니다. 이 플러그인이 산출물에 넣던 "
                "파일은 비교에 들어 있지 않습니다.")
    return ""


def packaging_unknown_item(r: RunReport) -> Optional[str]:
    """원래 산출물과 결과 산출물을 비교하지 못했을 때 한 줄 항목을 만든다. 그런 기록이 아니면 None을 반환한다."""
    pc = getattr(r, "packaging", None)
    if pc is None or pc.state != "unknown":
        return None
    why = " ".join(str(pc.why or "").split())
    jdk = asis_jdk_ko(pc)
    cls = classes_ko(pc)
    if cls:
        # 클래스만 비교하지 않았다. 나머지는 비교했고 모두 들어 있다
        others = sum(int(c.get("asis", 0) or 0) for k, c in (pc.counts or {}).items() if k != "class"
                     and isinstance(c, dict))
        rest = ("클래스 말고 원래 빌드가 산출물에 넣던 파일은 모두 결과물에 들어 있습니다." if others else
                "원래 산출물에는 그 밖에 비교할 파일이 없었습니다.")
        return f"**{PACKAGED_UNKNOWN_LEAD}** — {cls} {rest}" + (f" {jdk}" if jdk else "")
    tail = f" 이유: {md_span(why, 300)}." if why else ""
    for head, (ko, label, empty) in PACKAGED_UNKNOWN_KO.items():
        if why.startswith(head.strip()):
            rest = why[len(head.strip()):].strip()
            what = md_span(rest, 300) if rest else empty
            if "{n}" in label:
                # 개수를 받는 머리는 숫자만 문장에 넣는다. 숫자가 아니면 문장만 쓴다
                tail = f" {ko}" + (f" {label.format(n=int(rest))}." if rest.isdigit() else "")
            else:
                tail = f" {ko}" + (f" {label} {what}." if what and label else f" {what}." if what else "")
            break
    tail += f" {jdk}" if jdk else ""
    if why.startswith(packaged.UNKNOWN_PARTIAL.strip()):
        # 일부만 읽은 경우는 읽은 부분을 비교했다. 아무것도 확인하지 않았다는 문장은 맞지 않는다
        return (f"**{PACKAGED_UNKNOWN_LEAD}** — 원래 빌드의 산출물 가운데 일부 파일을 크기나 시간 상한 안에서 읽지 "
                f"못해, 비교를 끝까지 하지 못했습니다.{tail}")
    return (f"**{PACKAGED_UNKNOWN_LEAD}** — 원래 빌드의 산출물과 이관한 결과물을 비교하지 못했습니다. 원래 빌드가 "
            f"산출물에 넣던 파일이 결과물에도 모두 들어 있는지는 확인하지 않았습니다.{tail}")


# ---------------------------------------------------------------------------------------------------- 확인해 주세요
def _replacement_text(f: AdvisoryFinding) -> str:
    """대체 라이브러리를 보여 줄 말을 만든다. 한국어 문장이 있으면 그것을 쓰고, 좌표면 백틱으로 감싼다."""
    if (f.replacement_ko or "").strip():
        return f.replacement_ko.strip()
    rep = (f.replacement or "").strip()
    if not rep:
        return ""
    txt = _code(rep) if " " not in rep else rep
    v = (f.replacement_version or "").strip()
    if v and v[0].isdigit():
        txt += f" {v}"
    return txt


def _sentence(text: str) -> str:
    """문장 끝에 마침표가 없으면 붙인다."""
    s = " ".join(str(text or "").split())
    return s if not s or s[-1] in ".!?。…" else s + "."


def _path_tail(path: str) -> str:
    """파일 경로에서 패키지 경로 뒷부분을 구한다. Java 소스 루트 뒤의 경로다. 소스 루트가 없으면 마지막 두 단계다."""
    p = str(path or "").replace("\\", "/").strip("/")
    for root in ("src/main/java/", "src/test/java/", "src/main/resources/", "src/test/resources/"):
        i = p.rfind(root)
        if i != -1:
            return p[i + len(root):]
    return "/".join(p.split("/")[-2:])


def current_path(path: str, changed: Iterable[str]) -> str:
    """LLM이 고친 파일의 경로를 지금 경로로 바꾼다.
    코드 수정 내역에 없는 경로이고 파일 이름과 패키지 경로 뒷부분이 같은 경로가 하나뿐이면 그 경로를 쓴다."""
    paths = [str(c) for c in changed]
    if path in paths:
        return path
    tail = _path_tail(path)
    hits = [c for c in paths if c == tail or c.endswith("/" + tail)] if tail else []
    return hits[0] if len(hits) == 1 else path


def _subs(parts: Iterable[str]) -> str:
    """항목 아래 하위 목록 줄을 만든다. 번호 들여쓰기는 ``check_lines``가 맞춘다."""
    return "".join(f"\n- {x}" for x in parts if x)


def _leftover_ko(x: LibraryLeftover) -> str:
    """지원이 끝난 라이브러리의 남은 흔적 하나를 담당자가 찾아갈 수 있게 파일과 함께 쓴다.
    흔적은 의존성, 관리 항목, import, 설정 키, 코드 사용 규칙이다."""
    file, what = _code(x.file or "?"), _code(x.what or "?")
    if x.kind == "dependency":
        return f"{file}의 의존성 {what}"
    if x.kind == "management":
        return f"{file}의 `<dependencyManagement>` 항목 {what}"
    if x.kind == "import":
        return f"{file}의 import {what}"
    if x.kind == "property":
        return f"{file}의 {what}"
    rule = LEFTOVER_RULES_KO.get(x.what or "")
    return f"{file}: {rule}" if rule else f"{file}: {what}"


def _rows_text(rows: list[LibraryLeftover]) -> str:
    """남은 흔적 여러 개를 한 줄로 잇는다. ``LEFTOVERS_MAX``를 넘으면 나머지는 개수만 쓴다."""
    shown = "; ".join(_leftover_ko(x) for x in rows[:LEFTOVERS_MAX])
    return shown + (f" 외 {len(rows) - LEFTOVERS_MAX}건" if len(rows) > LEFTOVERS_MAX else "")


def _leftovers_sub(rows: list[LibraryLeftover]) -> str:
    """남은 부분 하위 줄을 만든다. 많으면 앞의 몇 개만 쓰고 나머지 개수를 붙인다."""
    return f"남은 부분: {_rows_text(rows)}"


def _held_subs(rows: list[LibraryLeftover], held: dict[str, str]) -> list[str]:
    """일부러 남긴 관리 항목을 그것을 가져오는 의존성별로 하위 줄로 만든다. 지우라고 하지 않는다."""
    by_via: dict[str, list[LibraryLeftover]] = {}
    for x in rows:
        by_via.setdefault(held.get(x.what, ""), []).append(x)
    out = []
    for via, xs in by_via.items():
        who = f"의존성({_code(via)})" if via else "다른 의존성"
        out.append(f"버전을 정하는 관리 항목: {_rows_text(xs)}. 이 라이브러리를 선언하는 pom은 없지만 {who}이 여전히 "
                   f"가져오고, 이 항목이 그 버전을 정합니다. 교체를 마치려면 {who}을 바꾸거나 거기서 이 라이브러리를 "
                   "제외해 주세요. 항목만 지우면 실제로 쓰이는 버전이 바뀝니다.")
    return out


def _unchecked_sub(rows: list[LibraryLeftover]) -> list[str]:
    """의존성 트리를 끝까지 읽지 못해 남긴 관리 항목을 하위 줄 하나로 만든다. 지울 수 있는 조건을 함께 쓴다."""
    if not rows:
        return []
    return [f"확인하지 못한 관리 항목: {_rows_text(rows)}. 의존성 트리를 끝까지 읽지 못해서, 다른 라이브러리가 이 "
            "라이브러리를 가져오는지 알 수 없어 남겨 두었습니다. 가져오는 라이브러리가 없으면 이 항목은 지워도 됩니다. "
            "가져오는 라이브러리가 있으면 이 항목이 그 버전을 정하므로, 그 라이브러리를 먼저 바꾸거나 거기서 이 "
            "라이브러리를 제외해 주세요."]


def _settings_subs(rows: list[LibraryLeftover]) -> list[str]:
    """설정 파일에 남은 키를 하위 줄로 만든다. sbmig는 설정 파일을 고치지 않으므로 담당 팀이 확인할 일로만 쓴다."""
    hinted = [x for x in rows if x.what in SETTING_HINTS_KO]
    old = [x for x in rows if not is_value_check(x) and x.what not in SETTING_HINTS_KO]
    check = [x for x in rows if is_value_check(x)]
    out = [f"옮기지 않은 설정: {_leftover_ko(x)}. {SETTING_HINTS_KO[x.what]}." for x in hinted[:LEFTOVERS_MAX]]
    if old:
        out.append(f"설정 파일에 남은 옛 키: {_rows_text(old)}. 지금 버전에서는 읽지 않는 키입니다. "
                   "필요한 값이면 새 키로 옮기고, 아니면 지워 주세요.")
    for x in check[:LEFTOVERS_MAX]:
        out.append(f"값을 확인할 설정: {_leftover_ko(x)}. " + VALUE_HINTS_KO.get(x.what, "값이 맞는지 확인해 주세요."))
    return out


def _why_ko(why: str) -> str:
    """완료 단계의 사유를 한국어 구절로 바꾼다. 모르는 사유는 빈 문자열이다.
    이어진 사유는 일부러 남긴 관리 항목을 뺀 첫 사유를 쓴다."""
    w = next((p.strip() for p in str(why or "").split("; ")
              if p.strip() and not p.strip().startswith(("held-management:", "unchecked-management:"))), "")
    if w.startswith("error:"):
        return "내부 오류가 있었습니다"
    return WHY_KO.get(w, "")


def _partly_lead(state: str, did: bool, rows: list[LibraryLeftover], c: Optional[LibraryCompletion],
                 rep_there: bool, follow: str) -> str:
    """일부만 교체한 권고의 머리 문장을 만든다. 이번 전환이 한 일, 끝까지 바꾸려 한 결과, 담당 팀이 할 일 순이다."""
    gone = any(x.kind == "usage" and x.what in REMOVED_RULES for x in rows)
    did = did or bool(c is not None and c.by)
    out = ["이번 전환에서 옛 라이브러리는 지웠지만, 대신할 라이브러리는 아직 들어가지 않았습니다." if gone
           else "이번 전환에서 일부를 교체했지만 아직 남은 부분이 있습니다." if did
           else "이번 전환에서는 자동으로 바꾸지 않았습니다."]
    why = c.why if c is not None else ""
    missing = unavailable_artifact(c)
    if missing:
        out.append(f"빌드가 성공한 뒤 남은 부분은 자동으로 바꾸지 않았습니다. 대체할 라이브러리({_code(missing)})가 sbmig가 빌드에 "
                   "쓰는 저장소에 없기 때문입니다. 이 라이브러리를 저장소에 올려 달라고 요청한 뒤 마이그레이션을 다시 실행해 "
                   "주세요.")
    elif no_try(c):
        reason = _why_ko(why)
        out.append("빌드가 성공한 뒤 남은 부분은 자동으로 바꾸지 않았습니다" + (f"({reason})." if reason else "."))
    elif state == "not-finished":
        if (why_pieces(c) or [""])[0].startswith("nothing-to-change"):
            out.append("빌드가 성공한 뒤 남은 부분을 살펴봤지만 자동으로 고칠 곳을 찾지 못해서, 빌드가 성공한 상태 그대로 "
                       "두었습니다.")
        else:
            reason = _why_ko(why)
            out.append("빌드가 성공한 뒤 남은 부분도 바꾸려고 했지만 끝내지 못해서"
                       + (f"({reason})" if reason else "") + ", 빌드가 성공한 상태 그대로 두었습니다.")
    if missing:
        pass                                      # 저장소에 올린 뒤 다시 실행하라는 안내가 할 일이다
    elif rows:
        out.append("아래 「남은 부분」을 바꾸고 「할 일」을 확인해 주세요." if follow else "아래 「남은 부분」을 바꿔 주세요.")
    elif rep_there:
        out.append("아래 「대체할 라이브러리」로 바꾸고 「할 일」을 확인해 주세요." if follow
                   else "아래 「대체할 라이브러리」로 바꿔 주세요.")
    elif follow:
        out.append("아래 「할 일」을 확인해 주세요.")
    return " ".join(out)


def _run_applied_replacement(f: AdvisoryFinding, report: Optional[RunReport]) -> str:
    """권고가 말하는 버전 대신, 이번 실행이 결과물에 실제로 넣은 버전을 쓴 대체 라이브러리 문장을 만든다.
    이번 실행이 바꾼 버전이 없거나, 바꾼 좌표가 권고의 대체 좌표와 다르거나, 문장에 바꿀 버전이 없으면 빈 문자열이다.
    이때 보고서는 권고의 원래 문장을 쓴다."""
    if report is None:
        return ""
    rep = _replacement_text(f)
    with_run = replacement_with_run_version(rep, f, run_version(report, f))
    return with_run if with_run != rep else ""


def _outcome_ko(o: Outcome) -> str:
    """라이브러리 버전이 pom 하나에서 어떻게 되었는지를 짧은 말로 쓴다.
    모듈마다 결과가 다른 라이브러리를 pom별로 나열할 때 쓴다."""
    where = f"{_code(o.pom)}: " if o.pom else ""
    if o.state == "changed":
        return f"{where}결과물 버전 {_code(o.after)}"
    if o.state == "managed":
        return f"{where}버전 표기를 지우고 부모 pom이나 BOM이 정함" + (f"(빌드에서 쓴 버전 {_code(o.after)})" if o.after else "")
    if o.state == "gone":
        return f"{where}선언이 빠짐"
    return f"{where}기존 버전 유지"


def _version_lead_ko(f: AdvisoryFinding, report: Optional[RunReport]) -> str:
    """권고 라이브러리의 버전에 대해 이번 전환이 한 일을 결과물의 버전으로 쓴다.
    바뀌었으면 어느 버전에서 어느 버전으로, 무엇이 바꿨는지 쓴다. 부모 pom이나 BOM이 정하게 되었으면 그렇게 쓴다.
    pom마다 결과가 다르면 각 결과를 쓴다. 빠졌으면 빠졌다고 쓴다.
    최종 빌드가 실패했으면 바꾼 버전이 동작한다고 읽히지 않게 한 문장을 덧붙인다.

    `libversion.library_version` reads the versions table of the final poms; without a report (or a report
    without one) the sentence names the as-is version as before. docs/INTERFACES.md "v2.1z-db"."""
    v = (f.detected_version or "").strip()
    fact = library_version(report, f) if report is not None else None
    state = fact.state if fact is not None else "kept"
    who = by_text(fact.by, LANG) if fact is not None else ""
    step = f"이번 전환에서 {who} 단계에서" if who else "이번 전환에서"
    old = _code(fact.before or v or "-") if fact is not None else ""
    if state == "changed":
        lead = (f"{step} 버전을 바꿨습니다(기존 {old}, 결과물 {_code(fact.after)})." if who else
                f"이번 전환에서 버전이 바뀌었습니다(기존 {old}, 결과물 {_code(fact.after)}).")
    elif state == "managed":
        lead = (f"{step} pom에 적혀 있던 버전 표기(기존 {old})를 지웠습니다. 이제 부모 pom이나 가져온 BOM이 버전을 "
                "정합니다" + (f"(빌드에서 쓴 버전 {_code(fact.after)})." if fact.after else "."))
    elif state == "mixed":
        named = [_outcome_ko(o) for o in fact.outcomes[:MAX_OUTCOMES_NAMED]]
        more = len(fact.outcomes) - len(named)
        lead = (f"이번 전환의 결과는 모듈마다 다릅니다(기존 {old}). " + "; ".join(named)
                + (f"; 그 밖의 모듈 {more}개도 결과가 다릅니다." if more else "."))
    elif state == "gone":
        return "이번 전환에서 결과물의 pom에서 이 라이브러리 선언이 빠졌습니다."
    else:
        return (f"이번 전환에서는 자동으로 바꾸지 않고 기존 버전({v})을 그대로 두었습니다." if v
                else "이번 전환에서는 자동으로 바꾸지 않았습니다.")
    if not report_build_ok(report):
        # 버전을 말하지 않은 문장(부모나 BOM이 정함)에는 빌드 결과만 덧붙인다
        lead += (" 최종 빌드는 통과하지 않았습니다." if state == "managed" and not fact.after
                 else " 최종 빌드는 통과하지 않았으므로, 이 버전으로 동작하는지는 아직 확인되지 않았습니다.")
    return lead


def _version_moved(f: AdvisoryFinding, report: Optional[RunReport]) -> bool:
    """권고 라이브러리 자신이 대체 좌표이고 결과물에서 버전만 달라졌으면 True를 반환한다.
    그런 라이브러리는 지운 것도 교체한 것도 아니다. 버전이 어떻게 되었는지로 쓴다."""
    if report is None or not same_coordinates(f):
        return False
    fact = library_version(report, f)
    return fact is not None and fact.state in ("changed", "managed", "mixed")


USAGE_REP_KO = "권장하는 대체 라이브러리"          # 직접 쓰는 경우의 대체 라이브러리 이름표


def advisory_item(f: AdvisoryFinding, changed: Iterable[str] = (), report: Optional[RunReport] = None) -> str:
    """라이브러리 권고 하나를 확인해 주세요 항목으로 만든다.
    머리 줄은 권고 제목과 이번 전환에서 한 일이다. 하위 목록은 대체 라이브러리, 설명, 남은 부분, 설정 파일, 할 일,
    수정한 파일, 문서 순이다. 내용이 없는 하위 줄은 넣지 않는다.
    최종 프로젝트의 흔적 검사를 끝내지 못했으면 남은 부분과 설정 대신 검사를 끝내지 못했다는 줄을 넣는다.

    With `report`, what the run did comes from `eol.advisory_state` (the same state the English table and the
    completion section use); without it, from the outcome alone as before v2.1z-cs. A replacement that the
    Handover shows already added is never pointed at as something still to do. A usage record (v2.1z-eg) adds
    the sub 사용 현황 right after 설명; for `direct` and `declared` the follow-up is not shown as 할 일, `direct`
    names the replacement as a recommendation and `declared` does not name it."""
    title = " ".join((f.title_ko or f.title or f.library or f.advisory_id or "").split())
    lead = [f"**{_cell(_sentence(title), 300)}**"]
    summary = (f.summary_ko or "").strip() or (f.summary or "").strip()
    follow = (f.followup_ko or "").strip() or (f.followup or "").strip()
    usage = f.usage if f.usage is not None and (f.usage.text_ko or f.usage.text) else None
    if usage is not None and not usage.follow_shown:
        follow = ""                             # 직접 쓰거나 선언만 한 경우에는 권고의 할 일을 할 일로 보여 주지 않는다
    state = advisory_state(report, f) if report is not None else ("replaced" if f.outcome == "replaced" else "kept")
    left = rows_left(report, f) if report is not None else []
    held = held_entries(completion_for(report, f)) if report is not None else {}
    unchecked = unchecked_entries(completion_for(report, f)) if report is not None else set()
    held_rows = [x for x in to_replace(left) if x.kind == "management" and x.what in held]
    unchecked_rows = [x for x in to_replace(left) if x.kind == "management" and x.what in unchecked
                      and x not in held_rows]
    rows = [x for x in to_replace(left) if x not in held_rows and x not in unchecked_rows]
    in_tree = replacement_in_tree(report, f)
    if state == "unconfirmed":
        c = completion_for(report, f)
        happened = (IGNORED_CHANGED_KO if c is not None and c.why == "ignored-file-changed"
                    else "빌드가 성공한 뒤 남은 부분을 바꾸다 빌드가 실패했고, 바꾼 파일을 원래대로 되돌리지 못했습니다.")
        lead.append(f"{happened} 맨 앞 「{UNCONFIRMED_LEAD}」 항목을 먼저 봐 주세요.")
    elif state in ("partly", "not-finished", "skipped"):
        lead.append(_partly_lead(state, touched(report, f), rows, completion_for(report, f),
                                 bool(_replacement_text(f)) and not in_tree, follow))
    elif _version_moved(f, report):
        moved = _version_lead_ko(f, report)
        lead.append(moved + (" 아래 「할 일」을 확인해 주세요." if follow else ""))
    elif f.outcome == "replaced" and replacement_declared(report, f) is False:
        lead.append(f"이번 전환에서 옛 라이브러리는 지웠지만, 대신할 라이브러리({_code(f.replacement or '')})는 최종 pom에 없습니다. "
                    "아래 「대체할 라이브러리」를 넣고 「할 일」을 확인해 주세요.")
    elif f.outcome == "replaced":
        lead.append("이번 전환에서 교체했습니다. " + ("아래 「할 일」대로 동작을 확인해 주세요." if follow
                                                else "동작을 확인해 주세요."))
    else:
        kept = _version_lead_ko(f, report)
        if f.outcome != "still-present":
            kept = "전환 후에도 남아 있는지는 확인하지 못했습니다. " + kept
        rep_there = bool(_replacement_text(f)) and not _run_applied_replacement(f, report)
        if usage is not None and usage.case == "direct":
            kept += f" 교체할 때 쓸 라이브러리는 아래 「{USAGE_REP_KO}」에 있습니다." if rep_there else ""
        elif usage is not None and usage.case == "declared":
            pass
        elif rep_there and follow:
            kept += " 아래 「대체할 라이브러리」로 바꾸고 「할 일」을 확인해 주세요."
        elif rep_there:
            kept += " 아래 「대체할 라이브러리」로 바꿔 주세요."
        elif follow:
            kept += " 아래 「할 일」을 확인해 주세요."
        lead.append(kept)
    rep = _replacement_text(f)
    applied = _run_applied_replacement(f, report)
    if applied:
        rep = applied
    subs = []
    if applied:
        # 이번 실행이 권고의 대체 좌표를 이미 그 버전으로 바꿨다. 다시 바꾸라고 하지 않는다
        subs.append(f"이번 전환에서 적용한 버전: {_cell(rep, 300)}")
    elif rep and _version_moved(f, report):
        # 권고 라이브러리 자신의 버전을 권고하는 경우다. 교체한 라이브러리가 아니다
        subs.append(f"권고하는 버전: {_cell(rep, 300)}")
    elif rep and usage is not None and usage.case == "declared":
        pass                                    # 선언만 한 경우에는 바꿀 라이브러리를 보여 주지 않는다
    elif rep and usage is not None and usage.case == "direct":
        subs.append(f"{USAGE_REP_KO}: {_cell(rep, 300)}")
    elif rep:
        declared = replacement_declared(report, f) if report is not None else None
        done = in_tree or (declared is None and f.outcome == "replaced")
        subs.append(f"{'교체한' if done else '대체할'} 라이브러리: {_cell(rep, 300)}")
    if summary:
        subs.append(f"설명: {_cell(_sentence(summary), ITEM_CHARS)}")
    if usage is not None:
        subs.append(f"사용 현황: {_cell(usage.text_ko or usage.text, USAGE_TEXT_MAX)}")
    if rows:
        subs.append(_cell(_leftovers_sub(rows), ITEM_CHARS))
    subs += [_cell(x, ITEM_CHARS) for x in _held_subs(held_rows, held)]
    subs += [_cell(x, ITEM_CHARS) for x in _unchecked_sub(unchecked_rows)]
    subs += [_cell(x, ITEM_CHARS) for x in _settings_subs(settings_rows(left))]
    if scan_incomplete(report, f):
        # 영어 보고서의 지원 종료 라이브러리 절과 같은 말이다. 할 일을 보여 주지 않는 항목에서는 할 일 이야기를 뺀다
        subs.append("최종 프로젝트를 끝까지 확인하지 못했습니다."
                    + (" 그래서 권고의 할 일을 모두 보여 주며, 이 프로젝트에 해당하지 않는 내용도 있을 수 있습니다."
                       if follow else ""))
    else:
        subs += [_cell(f"자동 변환이 지운 설정: {_code(key)}. {ko}.", ITEM_CHARS) for key, _en, ko in deleted_keys(f)]
    if follow:
        subs.append(f"할 일: {_cell(_sentence(follow), ITEM_CHARS)}")
    changed = list(changed)
    files = list(dict.fromkeys(current_path(x, changed) for x in f.llm_fixed_files or []))
    if files:
        shown = ", ".join(_code(x) for x in files[:ADVISORY_FILES_MAX])
        more = f" 외 {len(files) - ADVISORY_FILES_MAX}개" if len(files) > ADVISORY_FILES_MAX else ""
        subs.append(f"수정한 파일: {shown}{more} (아래 「코드 수정 내역」)")
    if f.docs:
        subs.append("문서: " + ", ".join(f"[{i}]({d})" for i, d in enumerate(f.docs[:ADVISORY_DOCS_MAX], 1)))
    return _cell(" ".join(lead), ITEM_CHARS) + _subs(subs)


def _advisory_keys(findings: list[AdvisoryFinding]) -> set[str]:
    keys: set[str] = set()
    for f in findings:
        keys |= {":".join(a.split(":")[:2]) for a in f.artifacts}
        rep = (f.replacement or "").strip()
        if rep and " " not in rep and rep.count(":") in (1, 2):
            keys.add(":".join(rep.split(":")[:2]))
    return keys


def _from_advisory(line: str, findings: list[AdvisoryFinding], adv_followups: set[str], adv_keys: set[str]) -> bool:
    """인수인계 줄이 라이브러리 권고에서 나온 줄이면 True를 반환한다. 권고 항목이 이미 같은 내용을 말한다."""
    s = " ".join(str(line).split())
    if _norm(s) in adv_followups:
        return True
    for f in findings:
        if f.title and s.startswith(" ".join(f.title.split())):
            return True
        if f.library and (s.startswith(f"verify {f.library} → ") or s.startswith(f"verify {f.library}: removed ") or s.startswith(f"code rewritten by the LLM for {f.library}:")
                          or (s.startswith(f"{f.library} → ") and "applied by the migration" in s)):
            return True
    m = _CARRIED_LINE.match(s)
    return bool(m and ":".join(m.group("key").split(":")[:2]) in adv_keys)


def _adv_followups(findings: list[AdvisoryFinding]) -> set[str]:
    try:
        from sbmig.advisory import followups_for
        return {_norm(x) for x in (followups_for(findings) or [])}
    except Exception:  # pragma: no cover - 권고 패키지를 쓸 수 없어도 계속 진행한다
        return set()


def _pointer(line: str, r: RunReport) -> Optional[str]:
    """인수인계의 영어 줄 가운데 "몇 건이 있으니 어느 절을 보라"는 줄을 「확인해 주세요」의 한국어 항목으로 바꾼다.
    - 가리키는 절의 이름은 한국어 안내서의 제목으로 바꾼다
    - None이면 다른 절을 가리키는 줄이 아니다
    - 빈 문자열이면 목록이 잘렸다는 줄이라 안내서에 넣지 않는다"""
    if _CAP_LINE.match(line):
        return ""
    m = _BLOCKED_PTR.match(line)
    if m:
        return (f"**진행하지 않은 항목 {m.group(1)}건** — 프로젝트 안에서 해결할 수 없어 손대지 않았습니다. "
                "아래 「진행하지 않은 항목」을 봐 주세요.")
    m = _UNRESOLVED_PTR.match(line) or _NO_FIX_PTR.match(line)
    if m and no_fix_loop(r):
        title = _no_fix_title(r)
        return f"**{title} {m.group(1)}건** — 자동으로 고치지 않았습니다. 아래 「{title}」를 봐 주세요."
    if m and _UNRESOLVED_PTR.match(line):
        return f"**해결하지 못한 오류 {m.group(1)}건** — 최종 빌드에 남아 있습니다. 아래 「해결하지 못한 오류」를 봐 주세요."
    m = _JAVAX_PTR.match(line)
    if m:
        return (f"**javax API jar {m.group(1)}개** — 전환 뒤에도 클래스패스에 남아 있습니다. 아래 "
                f"「{tr(LANG, JAVAX_JARS_TITLE)}」를 봐 주세요.")
    m = _OPERATOR_PTR.match(line)
    if m and report_build_ok(r):
        return (f"**메이저 버전을 올린 변경 {m.group(1)}건** — 빌드는 되지만 동작이 바뀔 수 있습니다. 아래 「운영자 확인 "
                "필요」를 봐 주세요.")
    if m:
        # 최종 빌드가 통과하지 않은 실행에서는 빌드가 된다고 쓰지 않는다
        return (f"**메이저 버전을 올린 변경 {m.group(1)}건** — 버전은 바꿨지만 최종 빌드는 통과하지 않았습니다. 아래 "
                "「운영자 확인 필요」를 남은 오류와 함께 봐 주세요.")
    m = _REVIEW_MORE.match(line)
    if m:
        return (f"구조 점검에서 나온 문제가 {m.group(1)}건 더 있습니다. `migration-report.json`의 "
                "`structure_review`에서 볼 수 있습니다.")
    return None


def _carried_item(keys: list[str]) -> str:
    shown = ", ".join(_code(k) for k in keys[:10]) + (f" 외 {len(keys) - 10}개" if len(keys) > 10 else "")
    return (f"**기존 버전을 유지한 의존성** — {shown}. 새 부모 pom에 버전이 없어 기존 버전을 pom에 직접 적었습니다. "
            "Spring Boot 4에서 동작하는지 확인하고, 필요하면 버전을 올리거나 다른 라이브러리로 교체해 주세요.")


def _merge_item(lines: list[str]) -> str:
    return ("**모듈 병합에서 겹친 파일** — 같은 경로의 파일이 여러 모듈에 있어 `<modules>` 순서에서 첫 모듈의 파일을 "
            "남겼습니다. 나머지 파일은 실행 디렉토리에 따로 저장했습니다." + _subs(_cell(tr_line(LANG, x), 500) for x in lines))


_REVIEW_LINES = (("structure review warning — ", "구조 점검에서 나온 주의 사항"),)
CARRIED_LEAD_KO = "옮긴 원본 코드"            # 원본 코드를 옮긴 인계 줄의 머리
LEFT_LEAD_KO = "옮기지 않은 원본 코드"        # 원본 코드를 옮기지 않은 인계 줄의 머리
PORTED_LEAD_KO = "LLM이 다시 작성한 클래스"    # 프레임워크를 쓰던 클래스를 옮겨 쓴 인계 줄의 머리
# tr_line으로 옮기는 영어 줄 가운데 첫머리로 종류를 확실히 알 수 있는 줄에만 굵은 머리를 붙인다
UNCONVERTED_LEAD = "변환되지 않은 파일"       # OpenRewrite가 읽지 못해 변환되지 않은 파일 항목의 머리
JAVAX_JAR_LEAD = "Jakarta를 지원하지 않는 jar"
_LEADS = ((re.compile(r"^jar `[^`]+` does not support Jakarta: "), JAVAX_JAR_LEAD),
          (re.compile(r"^test sources (were neither compiled nor run|do not compile)"), "테스트"),
          (re.compile(r"^test fails at runtime"), "실행할 때 실패하는 테스트"),
          (re.compile(r"^\d+ externalized (setting|key)\(s\) "), "외부 설정 값"),
          (re.compile(r"^bundled jar `"), "프로젝트에 포함된 jar"),
          (re.compile(r"^JSP javax references remain"), "JSP에 남은 javax 이름"),
          (re.compile(r"^OpenRewrite could not read (\d+ source file|some source files)"), UNCONVERTED_LEAD),
          (re.compile(r"^structure review fix \(edits / script\) changed"), "구조 점검에서 고친 pom"),
          (re.compile(r"^structure review: critical issue not fixed — "), "구조 점검에서 고치지 못한 문제"),
          (re.compile("^" + re.escape(HTTP_BLOCKED_PREFIX)), "Maven 저장소 접근 차단"),
          (re.compile(r"^the LLM was unavailable during this run"), "LLM 호출 실패"),
          (re.compile("^" + re.escape(REWRITE_FAILED_PREFIX)), "자동 변환 실패"),
          (re.compile("^" + re.escape(POM_CHARSET_PREFIX)), "pom 글자 인코딩"),
          (re.compile(r"^framework conversion found nothing to convert "), "사내 규정 전환"),
          (re.compile(r"^framework conversion was chosen for this run but was not done "), "사내 규정 전환"),
          (re.compile(r"^framework conversion: the project has no service XML and no SQL file "), "사내 규정 전환"),
          (re.compile(r"^framework conversion: \d+ files look like framework files by name, "), "사내 규정 전환"),
          (re.compile(r"^framework conversion: duplicate request mappings "), "겹치는 주소"),
          (re.compile(r"^framework conversion: the generated project has no web\.xml; "), WEBXML_LEFT_TITLE),
          (re.compile(r"^own code carried over: "), CARRIED_LEAD_KO),
          (re.compile(r"^own code not carried over: "), LEFT_LEAD_KO),
          (re.compile(r"^framework conversion: \d+ class\(es\) that used the framework were rewritten "), PORTED_LEAD_KO))


def _review_item(line: str, r: RunReport) -> Optional[str]:
    """구조 점검의 주의 사항 줄을 한국어 항목으로 만든다.
    점검 결과에 같은 이슈가 있으면 저장된 문제와 힌트 전문을 쓴다. 주의 사항 줄이 아니면 None을 반환한다."""
    for prefix, lead in _REVIEW_LINES:
        if not line.startswith(prefix):
            continue
        rest = line[len(prefix):]
        where, _, tail = rest.partition(": ")
        problem, _, hint = tail.partition(" → ")
        rv = r.structure_review
        for i in (rv.issues if rv is not None else []):
            p = " ".join(str(i.problem or "").split())
            if (i.file or "(project)") == where and p and _norm(tail).startswith(_norm(p[:60]).rstrip("…")):
                problem, hint = p, " ".join(str(i.fix_hint or "").split())
                break
        text = " ".join(x for x in (_sentence(problem), _sentence(hint)) if x)
        head = f"**{lead}** — " + (f"{_code(where)}: " if where and where != "(project)" else "")
        return head + _cell(text, 800)
    return None


def _list_text(text: str, limit: int) -> str:
    """목록 항목의 글을 만든다. 표 칸처럼 ``|``를 이스케이프하되, 코드 스팬 안은 원래 글자를 둔다.
    코드 스팬 안의 백슬래시는 그대로 보이기 때문이다."""
    out = []
    for is_span, piece in code_span_parts(_cell(text, limit)):
        out.append(piece.replace("\\|", "|") if is_span else piece)
    return "".join(out)


def _lead_line(line: str, limit: int) -> str:
    """영어 줄을 ``tr_line``으로 옮긴다. 종류를 알 수 있는 줄이면 굵은 머리를 앞에 붙인다."""
    text = _list_text(tr_line(LANG, line), limit)
    for rx, lead in _LEADS:
        if rx.search(line):
            return f"**{lead}** — {text}"
    return text


FORCED_CONTROLLERS_LEAD_KO = "등록되지 않은 컨트롤러"   # 서비스 정의 없이 전환한 실행의 컨트롤러 항목 머리


def forced_controllers_item(r: RunReport) -> Optional[str]:
    """서비스 정의 없이 전환한 실행에서 등록되지 않는 컨트롤러가 있으면 「확인해 주세요」 항목을 만든다. 없으면 None을 반환한다."""
    n = forced_controllers_left(r)
    if not n:
        return None
    pages = int(conversion_counts(r).get("pages", 0) or 0)
    todo = ("새로 만든 화면 컨트롤러와 같은 주소를 받는지 확인한 뒤 Bean으로 등록해 주세요." if pages > 0
            else "필요한 컨트롤러를 Bean으로 등록해 주세요.")
    return (f"**{FORCED_CONTROLLERS_LEAD_KO}** — 프로젝트가 직접 만든 컨트롤러 {n}개는 결과 프로젝트에 옮겼지만 Bean으로 "
            f"등록되지 않아, 이 컨트롤러가 받던 주소는 지금 결과에서 응답하지 않습니다. {todo} 목록은 위 사내 규정 전환 "
            f"안내의 「{CARRY_WHY_KO['class:not-scanned'][0]}」에 있습니다.")


def _chosen_skip_in_head(r: RunReport, line: str) -> bool:
    """전환을 골랐는데 하지 않았다는 문장이 프레임워크 절 첫머리에 이미 있으면 True를 반환한다.
    True면 「확인해 주세요」에서 같은 문장을 되풀이하지 않는다."""
    head = f"**{tr_line(LANG, line)}**"
    return any(x == head for x in framework_lines(r, LANG))


def check_items(r: RunReport) -> list[str]:
    """``## 확인해 주세요``의 항목들을 만든다. 순서는 라이브러리 권고, 인수인계 할 일, 남은 후속 조치다.
    같은 내용은 한 번만 넣는다.
    최종 빌드가 실패했으면 해결하지 못한 오류와 진행하지 않은 항목을 맨 앞에 둔다.
    멈춘 실행은 멈춘 이유가 첫 항목이다."""
    items = _items_before_stop(r)
    # 멈춘 실행은 멈춘 이유를 언제나 첫 항목으로 둔다. 다른 항목은 그 뒤에 원래 순서대로 둔다
    if _aborted(r):
        stop = [x for x in items if x.startswith(STOP_ITEM_LEAD)]
        items = stop + [x for x in items if x not in stop]
    return items


def _first_item_shift(r: RunReport) -> int:
    """멈춘 이유를 앞으로 옮겨서 원래 첫 항목이 몇 칸 뒤로 갔는지 반환한다. 옮기지 않았으면 0이다.

    Every sentence of the guide that says 「확인해 주세요」의 첫 항목 was written for the order before the stop reason
    moved to the front (v2.1z-ed); render_guide_ko corrects them by this count."""
    if not _aborted(r):
        return 0
    items = _items_before_stop(r)
    if not items or items[0].startswith(STOP_ITEM_LEAD):
        return 0
    return sum(1 for x in items if x.startswith(STOP_ITEM_LEAD))


def _items_before_stop(r: RunReport) -> list[str]:
    """「확인해 주세요」의 항목을 모두 모으고 급한 것부터 순서를 정한다. ``check_items``가 이 결과로 최종 목록을 만든다.
    - 라이브러리 권고, 인수인계 줄, 후속 작업 줄에서 모으고 다른 절이나 항목이 이미 말한 내용은 뺀다
    - 결과를 빌드로 확인하지 못한 문제, 자동 변환 실패, 전환 뒤 확인할 일을 앞에 둔다
    멈춘 실행의 멈춘 이유는 아직 맨 앞이 아니다. 그 일은 호출하는 쪽이 한다."""
    findings = list(r.advisories or [])
    adv_fu = _adv_followups(findings)
    adv_keys = _advisory_keys(findings)
    changed = [c.path for c in r.code_changes or []]
    items: list[str] = [advisory_item(f, changed, r) for f in findings]
    # 프레임워크가 쓰는 라이브러리를 그대로 둔다는 줄은 권고 항목 바로 뒤에 둔다
    kept = [" ".join(str(x or "").split()) for x in r.manual_followups or [] if is_kept_line(x)]
    items += [_list_text(tr_line(LANG, x), ITEM_CHARS) for x in dict.fromkeys(kept)]
    first: dict[str, str] = {}                    # 빌드가 실패했을 때 앞에 둘 항목
    seen: list[str] = []
    ant = _ant_refused(r)

    def said(line: str) -> bool:
        n = _norm(line)
        for x in seen:
            short, long_ = (n, x) if len(n) <= len(x) else (x, n)
            if long_ == short or (long_.startswith(short) and not long_[len(short)].isalnum()):
                return True
        return False

    def add_pointer(line: str) -> None:
        ptr = _pointer(line, r)
        if not ptr:
            return
        if _UNRESOLVED_PTR.match(line) or _NO_FIX_PTR.match(line):
            first.setdefault("unresolved", ptr)
        elif _BLOCKED_PTR.match(line):
            first.setdefault("blocked", ptr)
        items.append(ptr)

    carried: list[str] = []
    h = r.handover
    lines = list(h.from_here) if h is not None else []
    lines += list(r.manual_followups or [])
    if h is None:
        if r.operator_checks:
            add_pointer(f"operator checks: {len(r.operator_checks)} major upgrade(s) — see \"Operator checks\" above")
        if r.blocked:
            add_pointer(f"{len(r.blocked)} cluster(s) blocked — see Blocked")
        left = sum(1 for e in entries_of(r) if e.status in OPEN_STATUSES) if entries_of(r) else len(r.unresolved)
        if left:
            add_pointer(f"{left} unresolved error(s) — see Error list")
    for raw in lines:
        line = " ".join(str(raw or "").split())
        if not line or said(line):
            continue
        seen.append(_norm(line))
        if ant and (line.startswith(ABORT_PREFIX) or line.startswith(ANT_DETAIL_PREFIX)):
            continue                              # 제목 아래 안내에 이미 있다
        if _from_advisory(line, findings, adv_fu, adv_keys) or line in kept:
            continue
        if POM_ONLY_LINE_RE.match(line):
            continue                              # 할 일이 아니라 알아 두실 사실이다. 「참고」의 첫머리에 쓴다
        m = _CARRIED_LINE.match(line)
        if m:
            carried.append(m.group("key"))
            continue
        if _CARRIED_SUMMARY.match(line):
            continue
        if _TIDY_UNCONFIRMED_LINE.match(line) and version_tidy_unconfirmed_item(r):
            continue                              # 맨 앞의 버전 정리 항목이 같은 내용을 말한다
        if (_EOL_UNCONFIRMED_LINE.match(line) or _EOL_IGNORED_LINE.match(line)) and completion_unconfirmed_item(r):
            continue                              # 맨 앞의 지원 종료 라이브러리 항목이 같은 내용을 말한다
        if _PORT_UNCONFIRMED_LINE.match(line) and port_unconfirmed_item(r):
            continue                              # 맨 앞의 옮겨 쓰기 항목이 같은 내용을 말한다
        if bean_java.UNCONFIRMED_RE.match(line) and bean_java.unconfirmed_item_ko(r):
            continue                              # 맨 앞의 XML 빈 설정 항목이 같은 내용을 말한다
        if line.startswith(PACKAGING_MISSING_PREFIX) and packaging_missing_item(r):
            continue                              # 맨 앞의 결과물에 빠진 파일 항목이 같은 내용을 말한다
        if line.startswith(CLEANUP_PREFIX) and jar_cleanup(r) is not None:
            continue                              # 「전환 내용」이나 맨 앞의 항목이 같은 내용을 말한다
        if line == conversion_chosen_skipped(r) and _chosen_skip_in_head(r, line):
            continue                              # 프레임워크 절의 첫 문장이 같은 내용을 말한다
        if line == FORCED_LINE and converted(r) and getattr(r.conversion, "forced", False):
            continue                              # 전환 절의 첫 문단이 같은 내용을 말한다
        if _pointer(line, r) is not None:
            add_pointer(line)
            continue
        if line.startswith(ABORT_PREFIX):
            items.append(f"{STOP_ITEM_LEAD} — {_cell(tr_line(LANG, line[len(ABORT_PREFIX):]), 800)}")
            continue
        review = _review_item(line, r)
        if review:
            items.append(review)
            continue
        items.append(_lead_line(line, 2000 if line.startswith(HTTP_BLOCKED_PREFIX) else 800))
    if carried:
        items.append(_carried_item(carried))
    items += version_tidy_check_items(r)
    if h is not None and h.merge_conflicts:
        items.append(_merge_item(list(h.merge_conflicts)))
    top: list[str] = []
    if _build_failed(r):
        top = [first[k] for k in ("unresolved", "blocked") if k in first]
        items = top + [x for x in items if x not in top]
    # 변환되지 않은 파일은 변환 결과에 걸린 일이다. 그래서 남은 오류 바로 뒤에 둔다
    unconverted = [x for x in items if x.startswith(f"**{UNCONVERTED_LEAD}**")]
    if unconverted:
        rest = [x for x in items if x not in unconverted]
        at = len([x for x in rest if x in top])
        items = rest[:at] + unconverted + rest[at:]
    # 남은 오류의 원인으로 찾은 jar는 남은 오류를 가리키는 항목 바로 뒤에 둔다
    javax_jars = [x for x in items if x.startswith(f"**{JAVAX_JAR_LEAD}**")]
    if javax_jars and top:
        rest = [x for x in items if x not in javax_jars]
        at = max(rest.index(x) for x in top) + 1
        items = rest[:at] + javax_jars + rest[at:]
    # 자동 변환 실패는 결과 전체에 걸린다. 그래서 언제나 첫 항목으로 둔다
    failed = [x for x in items if x.startswith("**자동 변환 실패**")]
    items = failed + [x for x in items if x not in failed]
    # 사내 규정 전환의 확인 항목은 결과 프로젝트 전체에 걸린다. 그래서 자동 변환 실패 바로 뒤, 맨 앞에 둔다
    # 생성한 컨트롤러의 주소 중복은 애플리케이션이 시작하지 않는 문제라 그 바로 뒤에 둔다
    conv = conversion_pointer(r) or upgrade_pointer(r)
    dups = [x for x in items if x.startswith("**겹치는 주소**")]
    # 옮기지 않은 web.xml 설정은 전환 항목 가운데 첫 항목이다. 빌드로는 드러나지 않기 때문이다
    webxml = [x for x in items if x.startswith(f"**{WEBXML_LEFT_TITLE}**")]
    # 원본 코드를 옮긴 항목과 옮기지 않은 항목은 web.xml 항목 바로 뒤에 둔다. 둘 다 시작할 때에만 드러난다
    carry = [x for x in items if x.startswith((f"**{LEFT_LEAD_KO}**", f"**{CARRIED_LEAD_KO}**", f"**{PORTED_LEAD_KO}**"))]
    carry.sort(key=lambda x: (not x.startswith(f"**{LEFT_LEAD_KO}**"), x.startswith(f"**{PORTED_LEAD_KO}**")))
    # 두 번 등록되는 클래스는 시작을 막을 수 있어 옮긴 코드 항목들 가운데 맨 앞에 둔다
    twice = registered_twice_item(r)
    # 서비스 정의 없이 전환한 실행에서 응답하지 않는 컨트롤러는 옮긴 코드의 일반 항목보다 앞에 둔다
    ctl = forced_controllers_item(r)
    webxml += ([twice] if twice else []) + ([ctl] if ctl else []) + carry
    if conv or dups or webxml:
        rest = [x for x in items[len(failed):] if x not in dups and x not in webxml]
        items = failed + webxml + ([conv] if conv else []) + dups + rest
    # 결과가 어느 빌드로도 확인되지 않았다는 항목은 결과 전체에 걸린다. 그래서 언제나 맨 앞에 둔다
    for unconfirmed in (bean_java.unconfirmed_item_ko(r), port_unconfirmed_item(r), completion_unconfirmed_item(r),
                        version_tidy_unconfirmed_item(r), not_put_back_item_ko(r)):
        if unconfirmed:
            items = [unconfirmed] + items
    # 산출물 비교는 맞지 않으면 첫 항목, 하지 못했으면 마지막 항목이다. 둘 다 판정은 바꾸지 않는다
    packaged = packaging_missing_item(r)
    if packaged:
        items = [packaged] + items
    unknown = packaging_unknown_item(r)
    if unknown:
        items.append(unknown)
    # 옮긴 원본 코드 항목의 Bean 설정 파일 수는 전환 때의 수다. 그 뒤 Java 설정으로 옮겼으면 그렇다고 덧붙인다
    tail = bean_java.carried_tail_ko(r, "위")
    if tail:
        items = [x + tail if x.startswith(f"**{CARRIED_LEAD_KO}**") else x for x in items]
    return [x for x in dict.fromkeys(items) if x]


def check_lines(r: RunReport) -> list[str]:
    """``## 확인해 주세요``를 만든다. 확인할 것이 없으면 그렇다고 한 문장을 쓴다.
    항목의 하위 목록은 번호 너비만큼 들여 써서 번호가 이어지게 한다."""
    items = check_items(r)
    L = ["## 확인해 주세요", ""]
    if not items:
        return L + ["따로 확인하실 사항은 없습니다.", ""]
    lead = ("다시 실행하기 전에 확인하실 사항입니다." if _aborted(r) else
            "전환 후 담당 팀에서 확인하실 사항입니다. 위에서부터 차례로 봐 주세요.")
    L += [lead, ""]
    for i, x in enumerate(items, 1):
        mark = f"{i}. "
        head, *subs = x.split("\n")
        L.append(mark + head)
        L += [" " * len(mark) + s for s in subs]
    L.append("")
    return L


# --------------------------------------------------------------------------------------------------- 코드 수정 내역
def recipe_words(recipes: Iterable[str]) -> list[str]:
    """OpenRewrite 레시피 id 목록을 사람이 읽는 말로 바꾼다. 같은 말은 한 번만 쓴다."""
    out: list[str] = []
    security: list[int] = []
    for rid in recipes:
        name = str(rid).rsplit(".", 1)[-1]
        word = None
        for rx, fn in _RECIPE_WORDS:
            m = rx.match(name)
            if m:
                if name.startswith("UpgradeSpringSecurity_"):
                    security.append(int(m.group(1)))
                    word = "Spring Security"
                else:
                    word = fn(m)
                break
        word = word or _code(name)
        if word not in out:
            out.append(word)
    if security:
        out = [f"Spring Security {max(security)}" if w == "Spring Security" else w for w in out]
    return out


def _restructure_line(r: RunReport) -> Optional[str]:
    """이번 실행이 프로젝트 구조를 어떻게 바꿨는지 말하는 한 문장을 만든다. 안내서가 한 일을 나열할 때 쓴다.
    모듈로 나눴으면 모듈 이름을, pom만 고쳤으면 디렉토리는 그대로라고 쓴다.
    재구성 단계가 실행되지 않았으면 None이고 이 줄을 넣지 않는다."""
    titles = {s.id: s.title for s in (r.plan.steps if r.plan else [])}
    executed = [sid for pr in r.phases or [] for sid in pr.step_ids]
    for sid in executed:
        base = sid.split("@", 1)[0]
        if base == "restructure.apply":
            m = _RESTRUCTURE_INTO_RE.match(titles.get(sid, "") or "")
            if m:
                mods = ", ".join(_code(x.strip()) for x in m.group("mods").split(",") if x.strip())
                return f"프로젝트를 {mods} 구조로 재구성하고 사내 부모 pom을 적용했습니다."
            return "프로젝트를 회사 표준 구조로 재구성했습니다."
        if base in ("restructure.msa_pom", "restructure.pom_only", "restructure.boot_pom"):
            return "디렉토리 구조는 그대로 두고 pom의 부모와 사내 필수 / 선택 아티팩트를 정리했습니다."
    return None


def auto_lines(r: RunReport) -> list[str]:
    """``### 자동 변환``의 줄을 만든다. pom 합성, OpenRewrite, 재구성, JSP 변환, sbmig가 고친 pom 순이다. 없으면 빈 목록이다."""
    out: list[str] = []
    ps = getattr(r, "pom_synthesis", None)
    if ps is not None and getattr(ps, "ok", False):
        n = pom_synthesis_counts(ps)
        out.append(f"- Ant 프로젝트여서 빌드 파일({_code(ps.build_file)})과 폴더 구조를 읽어 pom을 새로 만들었습니다"
                   f"({_code(ps.pom_path)}). jar {n['jars']}개 가운데 좌표를 찾지 못한 jar는 {n['unknown']}개입니다.")
    for pr in r.phases or []:
        for x in pr.rewrite_results:
            words = ", ".join(recipe_words(x.recipes))
            if not x.ok:
                out.append(f"- OpenRewrite 레시피({words})를 실행하지 못했습니다: {_cell(x.error or '-', 300)}")
            elif x.changed_files:
                out.append(f"- OpenRewrite 레시피로 파일 {len(x.changed_files)}개를 변환했습니다: {words}.")
            else:
                out.append(f"- OpenRewrite 레시피({words})를 실행했지만 바뀐 파일은 없습니다.")
    rs = _restructure_line(r)
    if rs:
        out.append(f"- {rs}")
    files, refs = jsp_jakarta_counts(r)
    if files:
        out.append(f"- JSP 파일 {files}개에서 javax 이름 {refs}곳을 jakarta로 바꿨습니다. OpenRewrite는 JSP를 읽지 않아 "
                   "sbmig가 따로 바꿨습니다.")
    if upgraded(r):
        out.append(f"- 이어서 {_upgrade_fw(r)}를 업그레이드했습니다. 바꾼 내용은 위의 업그레이드 절에 정리했습니다.")
    fixes = [ln for ln in pom_correction_lines(r, LANG) if ln.startswith("- ")]
    if fixes:
        out.append("- sbmig가 변환 단계에서 직접 고친 pom:")
        out += ["  " + ln for ln in fixes]
    return out


def _change_head(c: Any) -> str:
    """바뀐 파일 하나의 소제목을 만든다. 경로 뒤에 새 파일인지 삭제인지와 추가, 삭제 줄 수를 붙인다."""
    origin = str(getattr(c, "origin", "") or "")
    if origin:
        # 옮겨 쓴 클래스는 올린 프로젝트의 원본 파일과 비교했다
        return f"{_code(c.path)} (원본 파일({_code(origin)})과 비교, +{c.added} −{c.removed})"
    if c.status == "added":
        stat = f"새 파일, +{c.added}"
    elif c.status == "deleted":
        stat = f"삭제, −{c.removed}"
    else:
        stat = f"+{c.added} −{c.removed}"
    return f"{_code(c.path)} ({stat})"


def code_change_lines(r: RunReport) -> list[str]:
    """``## 코드 수정 내역``을 만든다. 자동 변환 요약과 직접 수정한 파일(diff 포함)을 담는다. 둘 다 없으면 빈 목록이다."""
    auto = auto_lines(r)
    changes = list(r.code_changes or [])
    total = max(int(r.code_changes_total or 0), len(changes))
    if not auto and not total:
        return []
    L = ["## 코드 수정 내역", ""]
    if auto:
        L += ["### 자동 변환", ""] + auto + [""]
        L += ["자동 변환으로 바뀐 내용은 양이 많아 여기에 싣지 않았습니다. 전체 변경은 `changes.patch`에서 볼 수 있습니다.", ""]
    if not total:
        return L
    # 빌드 뒤의 두 단계가 고친 pom마다 diff에 붙일 설명이다
    tidied = {p: [TIDY_DIFF_NOTE] for p in tidied_poms(r)}
    for p in scope_poms(r):
        tidied.setdefault(p, []).append(SCOPE_DIFF_NOTE)
    # 옮겨 쓰기 커밋의 파일은 따로 묶는다. 첫 목록의 개수는 나머지 파일만 센다
    ported = [c for c in changes if getattr(c, "by", "") == "port"]
    changes = [c for c in changes if getattr(c, "by", "") != "port"]
    total -= len(ported)
    if total > 0:
        lead = "자동 변환 뒤 빌드 오류와 구조 점검에서 나온 문제를 해결하려고 수정한 파일입니다."
        after = {n for c in changes for n in tidied.get(c.path, [])}
        if after:
            what = ("버전 표기를 정리하거나 `provided` 설정을 해제한" if len(after) > 1 else
                    "버전 표기를 정리한" if TIDY_DIFF_NOTE in after else "`provided` 설정을 해제한")
            lead = ("자동 변환 뒤 빌드 오류와 구조 점검에서 나온 문제를 해결하려고 수정한 파일과, 최종 빌드가 성공한 뒤 "
                    f"{what} pom입니다.")
        L += [f"### 직접 수정한 파일 — {total}개", "",
              f"{lead} 아래 diff는 자동 변환 직후와 최종 결과를 비교한 것입니다.", ""]
        L += _change_file_lines(changes, total, tidied)
    if ported:
        L += [f"### 프레임워크를 쓰던 클래스를 옮겨 쓴 파일 — {len(ported)}개", "",
              "빌드가 성공한 뒤 옛 프레임워크를 쓰던 클래스를 LLM으로 다시 작성하는 단계에서 결과에 넣은 파일입니다. LLM이 "
              "다시 작성하거나 함께 넣은 클래스, LLM이 새로 만든 파일, Bean 정의를 다시 넣은 설정 파일을 이 목록에 "
              "모았습니다. "
              f"클래스마다 확인할 것은 위 「{PORT_TITLE_KO}」에 적었습니다. "
              + ("원본 파일을 적은 클래스는 올린 프로젝트의 원본 파일과 비교했고, 나머지 diff는 자동 변환 직후와 최종 결과를 "
                 "비교한 것입니다." if any(getattr(c, "origin", "") for c in ported) else
                 "아래 diff는 자동 변환 직후와 최종 결과를 비교한 것입니다."), ""]
        L += _change_file_lines(ported, len(ported), tidied)
    return L


def _change_file_lines(changes: list, total: int, tidied: dict[str, list[str]]) -> list[str]:
    """수정한 파일 목록을 diff와 함께 만든다. diff가 없는 파일과 목록에 없는 파일은 표와 개수로 적는다.
    ``tidied``는 빌드 뒤에 고친 pom의 경로마다 diff에 붙일 설명이다."""
    L: list[str] = []
    with_diff = [c for c in changes if (c.diff or "").strip()]
    without = [c for c in changes if not (c.diff or "").strip()]
    for c in with_diff:
        L += [f"#### {_change_head(c)}", ""]
        notes = [" ".join(n.split()) for n in c.notes if str(n).strip()]
        notes += tidied.get(c.path, [])
        if notes:
            L += [f"- {n}" for n in notes] + [""]
        reasons = [" ".join(x.split()) for x in c.reasons if str(x).strip()]
        if reasons:
            L += ["수정 이유: " + " ".join(reasons), ""]
        body = c.diff.rstrip("\n")
        fence = _fence(body)
        L += [f"{fence}diff", body, fence, ""]
        if c.truncated:
            L += ["diff가 길어 앞부분만 실었습니다. 전체는 `changes.patch`에서 볼 수 있습니다.", ""]
    extra = total - len(changes)
    rest = len(without) + extra
    if rest:
        lead = "그 밖에 수정한 파일" if with_diff else "수정한 파일"
        L += [f"{lead} {rest}개는 diff를 싣지 않았습니다. `changes.patch`에서 볼 수 있습니다.", ""]
        if without:
            L += ["| 파일 | 변경 |", "|---|---|"]
            for c in without:
                stat = ("새 파일" if c.status == "added" else "삭제" if c.status == "deleted" else "") or ""
                if getattr(c, "origin", ""):
                    stat = f"원본 파일({_code(_cell(c.origin, 300))})과 비교"
                nums = f"+{c.added} −{c.removed}"
                L.append(f"| {_code(_cell(c.path, 300))} | {stat + ', ' if stat else ''}{nums} |")
            L.append("")
        if extra > 0 and without:
            L += [f"표에 없는 파일 {extra}개도 `changes.patch`에 있습니다.", ""]
    return L


# -------------------------------------------------------------------------------------------- 오류 / 진행하지 않은 항목
def open_errors(r: RunReport) -> list[tuple[str, str, str]]:
    """최종 빌드에 남은 오류를 (파일, 줄, 메시지)로 반환한다. 오류 목록이 없으면 마지막 빌드의 미해결 오류를 쓴다."""
    entries = entries_of(r)
    rows: list[tuple[str, str, str]] = []
    if entries:
        for e in entries:
            if getattr(e, "status", "") in OPEN_STATUSES:
                rows.append((e.file or e.module or "-", str(e.line) if e.line else "-", entry_text(e)))
    else:
        for e in r.unresolved or []:
            where = e.file or e.module or (e.artifact.coordinates if e.artifact else "-")
            rows.append((where, str(e.line) if e.line else "-", e.message))
    order: dict[str, int] = {}
    for f, _, _ in rows:
        order.setdefault(f, len(order))
    return sorted(rows, key=lambda x: order[x[0]])


def open_error_lines(r: RunReport) -> list[str]:
    """최종 빌드에 남은 오류를 파일별 표로 보여 주는 ``## 해결하지 못한 오류`` 절을 만든다.
    자동 수정을 하지 않는 프레임워크 실행이면 제목과 설명이 다르고, 누가 고쳐야 하는지를 쓴다.
    남은 오류가 없으면 빈 목록이고 절이 빠진다."""
    rows = open_errors(r)
    if not rows:
        return []
    log = ""
    if r.final_build is not None and r.final_build.log_path:
        log = f" 마지막 빌드 로그는 {_code(_rel(r.final_build.log_path, r))}입니다."
    if no_fix_loop(r):
        from .markdown import conversion_ran
        what = (f"{_converted_what(r)} 뒤 최종 빌드에 남아 있는 오류입니다." if conversion_ran(r) else
                "최종 빌드에 남아 있는 오류입니다. 이번 실행에서는 자동 변환이 실행되지 않았습니다.")
        L = [f"## {_no_fix_title(r)} — {len(rows)}건", "",
             f"{what} {_fw_who(r)}라 자동으로 고치지 않았으므로 프로젝트 "
             f"담당자와 프레임워크 담당자가 고쳐 주셔야 합니다. 파일별로 정리했습니다. 오류별 상세 기록은 `errors.md`에 "
             f"있습니다.{log}", ""]
    else:
        L = [f"## 해결하지 못한 오류 — {len(rows)}건", "",
             f"최종 빌드에 남아 있는 오류입니다. 파일별로 정리했습니다. 오류별 상세 기록은 `errors.md`에 있습니다.{log}", ""]
    L += ["| 파일 | 줄 | 오류 |", "|---|---|---|"]
    for f, line, msg in rows[:OPEN_ERRORS_MAX]:
        L.append(f"| {_code(_cell(f, 200)) if f != '-' else '-'} | {line} | {_cell(msg, 300)} |")
    if len(rows) > OPEN_ERRORS_MAX:
        L += ["", f"그 밖에 {len(rows) - OPEN_ERRORS_MAX}건은 `errors.md`에 있습니다."]
    L.append("")
    return L


def blocked_lines(r: RunReport) -> list[str]:
    """프로젝트 안에서 해결할 수 없어 손대지 않은 항목(차단)을 알리는 ``## 진행하지 않은 항목`` 절을 만든다.
    항목별 표 뒤에 관련 빌드 오류를 접어서 붙인다. 차단된 항목이 없으면 빈 목록이고 절이 빠진다."""
    if not r.blocked:
        return []
    # 멈춘 실행은 나머지 전환을 진행하지 않았으므로 그 문장을 쓰지 않는다
    rest = "" if _aborted(r) else " 나머지 전환은 그대로 진행했습니다."
    L = ["## 진행하지 않은 항목", "",
         f"프로젝트 안에서 해결할 수 없어 손대지 않은 항목이 {len(r.blocked)}건 있습니다. 라이브러리 담당자나 환경 쪽의 조치가 "
         f"필요합니다.{rest}", ""]
    L += blocked_rows(r.blocked, LANG)
    L.append("")
    for b in r.blocked:
        if not b.errors:
            continue
        L += [f"<details><summary><code>{b.id}</code> 관련 오류 {len(b.errors)}건</summary>", ""]
        for e in b.errors[:10]:
            loc = f"{e.file}:{e.line}" if e.file and e.line else (e.file or (e.artifact.coordinates if e.artifact
                                                                              else e.module or "-"))
            L.append(f"- `{_cell(loc, 200)}` {_cell(e.message, 300)}")
        L += ["", "</details>", ""]
    return L


def special_lines(r: RunReport, cfg: Any = None) -> list[str]:
    """조건에 맞는 실행에만 붙는 특수 절을 정해진 순서로 모은다.
    운영자 확인, pom 합성, ADF, Struts 1, 포함된 jar, javax API jar, 외부 설정 값, 취약점 조치 순이다."""
    L: list[str] = []
    L += _promote(operator_check_lines(r, LANG))
    L += _promote(normalization_lines(r, LANG))
    L += _promote(pom_synthesis_lines(r, LANG, cfg))
    L += adf_lines(r, LANG)
    L += struts1_lines(r, LANG)
    L += bundled_jars_lines(r, LANG)
    L += javax_api_lines(r, LANG, cfg)
    h = r.handover
    if h is not None and h.properties_to_set:
        L += _promote(properties_lines(h, r, LANG))
    L += remediation_lines(r, LANG)
    return L


# --------------------------------------------------------------------------------------------------------- 참고
def _review_ko(r: RunReport) -> Optional[str]:
    rv = r.structure_review
    if rv is None:
        return None
    if rv.verdict in ("skipped", "failed"):
        return review_summary(rv, LANG)
    if not rv.issues:
        return "문제 없음"
    crit = len(rv.critical)
    return f"심각 {crit}건, 주의 {len(rv.issues) - crit}건"


def _details(summary: str, body: list[str]) -> list[str]:
    return [f"<details><summary>{summary}</summary>", "", *body, "", "</details>", ""]


def pom_only_notes(r: RunReport) -> list[str]:
    """pom 파일만 있어 이번 실행에서 뺀 pom을 「참고」의 첫머리에 쓸 줄로 만든다. 없으면 빈 목록이다.
    할 일이 아니라 알아 두실 사실이라 「확인해 주세요」의 번호 항목에는 넣지 않는다.

    Source: the Handover lines `POM_ONLY_LINE` / `POM_ONLY_CONVERT_LINE` (v2.1z-ef, PM decision U2); one bullet per
    pom, in Handover order."""
    h = r.handover
    raw = [*(h.from_here if h is not None else []), *(r.manual_followups or [])]
    lines = [" ".join(str(x or "").split()) for x in raw]
    found = [x for x in dict.fromkeys(lines) if POM_ONLY_LINE_RE.match(x)]
    return [f"- {tr_line(LANG, x)}" for x in found] + ([""] if found else [])


def reference_lines(r: RunReport) -> list[str]:
    """``## 참고``를 만든다. 실행 정보, LLM 사용량과 비용, 산출물, 진단용 기록을 접힌 블록으로 담는다."""
    blocks: list[str] = []
    info = [f"- 프로젝트 유형: `{r.case_type.value}`"]
    p = r.profile
    if p is not None:
        parts = []
        if p.java_version:
            parts.append(f"Java {p.java_version}")
        if p.spring_boot_version:
            parts.append(f"Spring Boot {p.spring_boot_version}")
        if p.spring_version:
            parts.append(f"Spring {p.spring_version}")
        parts.append(f"pom {len(p.poms)}개")
        lead = "- 생성한 프로젝트(전환 뒤 분석): " if converted(r) else "- 전환 전: "
        info.append(lead + ", ".join(parts))
    other = asis_jdk_other(getattr(r, "packaging", None))
    if other is not None:
        info.append(f"- 비교용 원래 빌드의 JDK: 버전 {other[0]}"
                    + (f", 이관 빌드는 버전 {other[1]}" if other[1] is not None else ""))
    if run_scope(r) is not None and upgraded(r):
        info.append("- 범위: 프레임워크 업그레이드, JDK 21과 jakarta 적용(사내 프레임워크 프로젝트)")
    elif run_scope(r) is not None:
        info.append("- 범위: JDK 21과 jakarta만 적용(사내 프레임워크 프로젝트)")
    executed = [sid for pr in r.phases or [] for sid in pr.step_ids]
    if executed:
        names = list(dict.fromkeys(STEP_KO.get(s.split("@", 1)[0], f"`{s}`") for s in executed))
        if port_ran(r):
            names.append("프레임워크를 쓰던 클래스 다시 작성")
        info.append("- 실행 단계: " + " → ".join(names))
    recipes = list(dict.fromkeys(x for pr in r.phases or [] for rw in pr.rewrite_results for x in rw.recipes))
    if recipes:
        info.append("- OpenRewrite 레시피: " + ", ".join(_code(x) for x in recipes))
    rv = _review_ko(r)
    if rv:
        info.append(f"- 구조 점검: {_cell(rv, 300)}")
    for f in r.flags or []:
        h = flag_help(f, LANG, r)
        info.append(f"- 플래그 {_code(f)}" + (f": {h}" if h else ""))
    blocks = pom_only_notes(r) + blocks
    blocks += _details("실행 정보", info)
    cost = cost_lines(r, LANG)
    if cost:
        body = cost[1:] if cost[0].startswith("## ") else cost
        while body and not body[0].strip():
            body = body[1:]
        while body and not body[-1].strip():
            body = body[:-1]
        blocks += _details("LLM 사용량과 비용", body)
    elif r.llm_usage.calls:
        u = r.llm_usage
        blocks += _details("LLM 사용량과 비용", [f"- LLM 호출 {u.calls}회, 입력 토큰 {u.input_tokens:,}, 출력 토큰 "
                                                f"{u.output_tokens:,}" + (f" ({model_cell(u)})" if u.model else "")])
    o = r.outputs or {}
    seen: dict[str, list[str]] = {}
    for key, label in OUTPUT_KO:
        if o.get(key):
            path = _rel(o[key], r) + ("/" if key in ("logs", "project_dir") else "")
            seen.setdefault(label, []).append(_code(path))
    outs = [f"- {label}: {', '.join(v)}" for label, v in seen.items()]
    if r.final_build is not None and r.final_build.log_path:
        outs.append(f"- 마지막 빌드 로그: {_code(_rel(r.final_build.log_path, r))}")
    if outs:
        blocks += _details("산출물", outs)
    diag = [f"- plan: {_cell(bean_java.note_text(r, n), 400)}" for n in (r.plan.notes if r.plan else [])]
    diag += [f"- {pr.phase.value}: {_cell(bean_java.note_text(r, n), 400)}" for pr in r.phases or [] for n in pr.notes
             if not is_jsp_jakarta_note(n)]
    if r.handover is not None:
        diag += [f"- handover: {_cell(n, 400)}" for n in r.handover.notes]
    srv = r.structure_review
    if srv is not None:
        analysis = srv.analysis or (srv.answer.analysis if getattr(srv, "answer", None) is not None else "")
        if analysis:
            diag.append(f"- structure review: {_cell(analysis, 800)}")
    if diag:
        blocks += _details("진단용 기록", diag)
    return ["## 참고", ""] + blocks


# -------------------------------------------------------------------------------------------------------- 진입점
def render_guide_ko(report: RunReport, cfg: Any = None) -> str:
    """한국어 안내서 report.md 전체를 만든다. 선택 데이터가 없어도 예외를 던지지 않는다.

    `cfg` only feeds the javax / Ant sections."""
    r = report
    L = [f"# 마이그레이션 보고서 — {r.project_name}", ""]
    L += intake_notice_lines(r, LANG)
    L += head_lines(r)
    L += framework_conversion_lines(r)
    L += framework_upgrade_lines(r)
    L += framework_lines(r, LANG)
    L += purpose_lines(r)
    L += conversion_lines(r)
    L += bean_java.lines_ko(r)
    L += check_lines(r)
    L += code_change_lines(r)
    L += open_error_lines(r)
    L += blocked_lines(r)
    L += special_lines(r, cfg)
    L += reference_lines(r)
    text = "\n".join(L).rstrip() + "\n"
    # 멈춘 이유를 첫 항목으로 옮긴 실행이면 원래 첫 항목을 가리키던 문장이 옮긴 뒤의 자리를 가리키게 한다
    shift = _first_item_shift(r)
    if shift:
        text = text.replace(FIRST_ITEM_KO, f"「확인해 주세요」의 {ORDINAL_KO.get(shift + 1, f'{shift + 1}번째')} 항목")
    # 업그레이드를 멈춘 실행은 그 이유가 멈춘 이유 항목이고, 그 항목은 언제나 첫 항목이다. 아래 항목이 아니다
    if _upgrade_stopped(r):
        text = text.replace(UP_REASON_BELOW_KO, UP_REASON_FIRST_KO)
    return text


def _upgrade_stopped(r: RunReport) -> bool:
    """프레임워크 업그레이드가 실패했거나 진행할 수 없어서 멈춘 실행이면 True를 반환한다. 다른 이유로 멈춘 실행은 False다.
    이런 실행은 「확인해 주세요」의 첫 항목이 업그레이드 이야기다. 안내서가 그 항목을 가리키는 문장을 이때 맞게 고친다.

    Then `upgrade_end(r) == "reason"` comes from the stop line, which check_items puts first (v2.1z-ed W1)."""
    if not _aborted(r) or upgrade_end(r) != "reason":
        return False
    from sbmig.loop import upgrade as up
    heads = (ABORT_PREFIX + up.FAILED_PREFIX, ABORT_PREFIX + up.UNAVAILABLE_PREFIX)
    return any(str(x).startswith(heads) for x in r.manual_followups or [])
