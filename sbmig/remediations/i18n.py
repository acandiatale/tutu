"""취약점 조치 결과의 코드와 영어 문장을 보고서와 화면에 보여 줄 한국어로 바꾸는 모듈.

Korean presentation for the remediation: labels for the codes and pattern rules that turn the English sentences the
remediation code produces into Korean. Stored data keeps its English text and codes (the contract); `ko_text` returns a
sentence no rule knows unchanged, `ko_display` (the report) shows such a piece as "원문: `…`"; identifiers (g:a, versions,
modules, paths, proposal ids) are kept verbatim.

Called by `report.build_report_md` (report.md) and by the service's run status (`message_ko`,
`status_ko`). The Korean is 합니다체, one fact per sentence, in the words a Korean development team uses; pom,
BOM, classifier, dependencyManagement, property, scope and jar stay English (glossary:
`agent-doc/12-remediation-report.md`). A pom line number is written as "41행". Maven output is never
translated. A sentence joined by "; " or " | " is translated piece by piece, unless one rule matches a run
that spans "; ".
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------- 코드별 한국어 이름
ORIGIN_KO: dict[str, str] = {
    "transitive": "간접 의존성", "direct_literal": "직접 의존성 (pom에 버전 표기)",
    "direct_property": "직접 의존성 (property로 버전 지정)", "own_management": "프로젝트의 dependencyManagement",
    "parent_managed": "부모 pom에서 버전 지정", "bom_managed": "BOM에서 버전 지정", "plugin": "빌드 플러그인",
    "vendored": "프로젝트에 포함된 jar 파일", "unmapped": "자동으로 수정할 위치를 정하지 못함", "proposal": "적용하지 못한 제안",
}
# 묶음의 모든 행이 같은 출처일 때, 출처 칸을 빼고 표 위에 한 번만 쓰는 문장
ORIGIN_ALL_KO: dict[str, str] = {
    "transitive": "아래 항목은 모두 간접 의존성입니다.",
    "direct_literal": "아래 항목은 모두 pom에 버전을 적은 직접 의존성입니다.",
    "direct_property": "아래 항목은 모두 property로 버전을 지정한 직접 의존성입니다.",
    "own_management": "아래 항목은 모두 프로젝트의 dependencyManagement에서 버전을 지정합니다.",
    "parent_managed": "아래 항목은 모두 부모 pom에서 버전을 지정합니다.",
    "bom_managed": "아래 항목은 모두 BOM에서 버전을 지정합니다.",
    "plugin": "아래 항목은 모두 빌드 플러그인입니다.",
    "vendored": "아래 항목은 모두 프로젝트에 포함된 jar 파일입니다.",
    "unmapped": "아래 항목은 모두 의존성 트리에서 찾지 못한 라이브러리입니다.",
    "proposal": "아래 항목은 모두 적용하지 못한 제안입니다.",
}
KIND_KO: dict[str, str] = {
    "direct_version": "pom의 버전 표기 수정", "property_version": "property 값 수정",
    "own_management_version": "dependencyManagement의 버전 수정", "managed_override": "dependencyManagement에 버전 지정 추가",
    "parent_version": "부모 pom 버전 변경", "bom_version": "BOM 버전 변경",
}
RISK_KO: dict[str, str] = {
    "major": "메이저 버전 변경", "parent": "부모 pom 변경", "bom": "BOM 변경", "managed_override": "dependencyManagement 항목 추가",
    "no_hint": "패치 버전 정보 없이 최신 버전으로 올림", "partial": "일부 취약점만 해결하는 버전",
}
DECISION_KO: dict[str, str] = {"auto": "자동 적용", "ineffective": "효과가 없어 다시 뺌",
                               "taken_back": "빌드가 실패해 되돌림", "strands_artifact": "다른 라이브러리 때문에 되돌림",
                               "strands_artifact_skipped": "앞 라운드에서 되돌려 다시 올리지 않음"}
# 사유 코드(models.R_*와 chain_budget)의 짧은 한국어 이름.
# 표, 묶음 제목, 화면 표시에 쓰며 자세한 설명은 report._REASON_KO에 있다
REASON_KO: dict[str, str] = {
    "baseline_build_failed": "조치 전 빌드 실패", "candidate_build_failed": "수정본 빌드 실패", "scan_incomplete": "검사 미완료",
    "upload_uncertain": "업로드 결과 확인 불가", "zip_hash_mismatch": "검사한 파일 불일치",
    "text_only_violation": "버전 표기 외 변경 감지", "resolution_mismatch": "적용 결과가 계획과 다름",
    "execution_boundary_refused": "빌드 설정 점검에서 중단", "not_ready": "실행 환경 미비",
    "residual_findings": "남은 취약점", "manual_review": "직접 확인 필요",
    "no_candidate_version": "올릴 수 있는 버전 없음", "rounds_exhausted": "반복 횟수 한도 도달", "stop_requested": "중지 요청",
    "internal_error": "내부 오류", "policy_denied": "정책상 허용되지 않음", "unknown_provenance": "버전을 지정한 곳을 찾지 못함",
    "stale_location": "pom이 그 사이 변경됨", "inventory_incomplete": "의존성 목록을 다 읽지 못함",
    "inhouse_artifact": "사내 라이브러리 (담당자 요청)", "chain_budget": "제한 시간 초과",
}
# 사내 그룹(remediation.inhouse_groups)의 한국어 이름. 보고서의 사내 아티팩트 묶음 제목에 붙인다
INHOUSE_GROUP_KO: dict[str, str] = {
    "mandatory": "필수 사내 라이브러리", "optional": "선택 사내 라이브러리", "parents": "회사 부모 pom",
    "framework": "사내 프레임워크",
}
# graph.fill_counts가 만드는 집계 키의 한국어 이름. 이 순서로 보여 주고 모르는 키는 이름 그대로 뒤에 붙인다
COUNT_KO: dict[str, str] = {
    "baseline_findings": "조치 전 취약점", "baseline_ignored": "조치 전 제외", "fixed": "조치한 취약점",
    "final_findings": "조치 후 남은 취약점", "final_ignored": "조치 후 제외", "rounds": "라운드", "proposals": "제안",
    "proposals_applied": "적용한 제안",
    "residual": "조치하지 못한 항목", "residual_inhouse": "사내 라이브러리 항목",
    "baseline_file_findings": "조치 전 프로젝트 파일 취약점 (따로 적음)",
    "final_file_findings": "조치 후 프로젝트 파일 취약점 (따로 적음)",
    "file_lists_unread": "프로젝트 파일 목록을 읽지 못한 검사",
    "baseline_libraries": "조치 전 라이브러리", "changed_libraries": "버전을 바꾼 라이브러리",
    "fixed_libraries": "조치 완료 라이브러리", "raised_libraries": "버전을 올렸지만 취약점이 남은 라이브러리",
    "inhouse_libraries": "사내 라이브러리 담당자 요청 라이브러리", "manual_libraries": "직접 확인 필요 라이브러리",
    "other_libraries": "그 밖에 남은 라이브러리", "final_libraries": "조치 후 남은 라이브러리",
}
FINDING_KIND_KO: dict[str, str] = {
    "library": "라이브러리", "file_component": "파일 컴포넌트", "file_component_potential": "파일 컴포넌트(추정)",
    "sw": "소프트웨어(지원하지 않음)",
}
# IVAS 검사가 끝나지 않은 사유 코드(ivas._Collector.bad)의 한국어 이름
SCAN_REASON_KO: dict[str, str] = {
    "analysis_failed": "IVAS 분석 실패", "analysis_timeout": "분석 대기 시간 초과", "duplicate_result": "같은 결과가 두 번 옴",
    "http_error": "IVAS 응답 오류", "id_mismatch": "분석 ID 불일치", "page_missing": "결과 페이지 누락",
    "stop_requested": "중지 요청", "summary_mismatch": "요약과 상세 결과의 개수가 다름", "total_mismatch": "전체 개수가 바뀜",
    "unsupported_sw": "지원하지 않는 SW 취약점", "zip_hash_mismatch": "분석한 파일 불일치",
    "file_components_unread": "프로젝트 파일 쪽 결과를 다 읽지 못함",
}
# 상세 목록을 읽지 않는 IVAS 요약 범주(ivas.UNHANDLED_CATEGORIES)의 한국어 이름. 보고서는 뒤에 원래 키를 괄호로 붙인다
UNHANDLED_CATEGORY_KO: dict[str, str] = {
    "codeSnippets": "코드 스니펫", "file": "파일 범주", "functionComponents": "함수 컴포넌트",
    "ospkgComponents": "OS 패키지 컴포넌트", "binaryComponents": "바이너리 컴포넌트",
}
# 빌드 설정 점검(intake.check_boundary) 코드의 한국어 이름
BOUNDARY_KO: dict[str, str] = {
    "symlink": "심볼릭 링크", "settings_in_project": "프로젝트 안의 settings.xml", "project_maven_config": ".mvn 설정 파일",
    "maven_extensions": "Maven extension 설정", "maven_wrapper": "Maven wrapper", "foreign_repository": "승인되지 않은 저장소",
    "foreign_plugin_repository": "승인되지 않은 플러그인 저장소", "unparsable_pom": "읽을 수 없는 pom",
}


# 위험도 표시. (키, 표시, 이름)을 빨강, 주황, 노랑 순으로 둔다.
# Markdown에는 색이 없다. 편집기 미리보기에서도 보이는 이모지를 쓴다
SEVERITY_LEVELS: tuple[tuple[str, str, str], ...] = (("red", "🔴", "심각"), ("orange", "🟠", "높음"), ("yellow", "🟡", "보통"))
SEVERITY_NONE_KO = "낮음·점수 없음"


def severity_thresholds(value: Any = None) -> tuple[float, float, float]:
    """빨강, 주황, 노랑 위험도의 하한 점수를 반환한다. None이면 ``RemediationConfig`` 기본값을 쓴다.
    순서가 뒤집혀 있어도 큰 값부터 정렬해서 쓴다. 숫자로 읽을 수 없거나 세 개가 아니면 기본값을 쓴다."""
    from sbmig.core.config import RemediationConfig
    d = RemediationConfig()
    default = (float(d.severity_red), float(d.severity_orange), float(d.severity_yellow))
    if value is None:
        return default
    try:
        vals = sorted((float(x) for x in list(value)[:3]), reverse=True)
    except (TypeError, ValueError):
        return default
    if len(vals) != 3:
        return default
    return vals[0], vals[1], vals[2]


def severity_of(score: float | None, thresholds: tuple[float, float, float]) -> tuple[str, str, str]:
    """점수를 (수준 키, 표시, 이름)으로 바꾼다.
    점수가 경계값 이상이면 그 수준을 반환한다. 노랑 경계보다 낮거나 점수가 없으면 ``("none", "", "")``이다."""
    if score is not None:
        try:
            sc = round(float(score), 1)      # 보고서에 보이는 소수 한 자리로 정한다. 8.96은 9.0이라 빨강이다
        except (TypeError, ValueError):
            sc = None
        if sc is not None:
            for (key, mark, name), bound in zip(SEVERITY_LEVELS, thresholds):
                if sc >= bound:
                    return key, mark, name
    return "none", "", ""


def label(table: dict[str, str], code: Any) -> str:
    """보고서에 쓸 한국어 이름을 표에서 찾아 반환한다. 위험, 수정 방식, 사유 같은 코드를 사람이 읽을 말로 바꿀 때 쓴다.
    표에 없는 코드는 그대로 보여 주고, None이면 빈 문자열을 반환한다."""
    s = "" if code is None else str(code)
    return table.get(s, s)


def evidence_ko(evidence: str) -> str:
    """제안 근거 문자열을 한국어로 바꾼다.
    "policy:pins"는 서버 정책에 지정한 버전, "repository:<호스트>"는 저장소 <호스트>로 표시한다."""
    s = str(evidence or "")
    if s == "policy:pins":
        return "서버 정책에 지정한 버전"
    if s.startswith("policy:"):
        return "서버 정책 " + s[len("policy:"):]
    if s.startswith("repository:"):
        return "저장소 " + s[len("repository:"):]
    return s


def loc_ko(loc: str) -> str:
    """"app/pom.xml:41"을 "app/pom.xml 41행"으로 바꾼다. 줄 번호가 없으면 그대로 둔다."""
    m = re.fullmatch(r"(?P<p>.+):(?P<n>\d+)", str(loc or ""))
    return f"{m['p']} {m['n']}행" if m else str(loc or "")


# ---------------------------------------------------------------------------- 값 변환 도우미
def _none(x: str | None) -> str:
    """도구가 값이 없을 때 쓰는 영어 단어(nothing, none 등)를 "없음"으로 바꾼다."""
    x = (x or "").strip()
    return "없음" if x in ("", "nothing", "none", "absent", "no version") else x


_MORE = re.compile(r" \(\+(\d+) more\)")


def _vlist(x: str | None) -> str:
    """버전 목록에 붙은 영어 표시만 한국어로 바꾸고 버전은 그대로 둔다. 표시는 "(+N more)"나 제외 사유 같은 것이다.
    조치하지 못한 이유를 번역하는 문장 규칙이 영어 문장 속의 버전 목록을 옮길 때 쓴다."""
    s = _none(x)
    s = _MORE.sub(r" 외 \1개", s)
    s = s.replace(" (deny_versions)", " (서버 정책에서 금지)").replace(" (prerelease)", " (시험판)")
    s = s.replace(" (date-stamped)", " (날짜로 번호를 매긴 옛 빌드)")
    s = s.replace("(< patched hint ", "(패치 버전 미만: ")
    return s


_KW = {"parent": "부모 pom", "BOM": "BOM", "transitive dependency": "간접 의존성",
       "managed version": "버전이 지정된 의존성"}


def _kw(x: str | None) -> str:
    return _KW.get(x or "", x or "")


def _origin(x: str | None) -> str:
    return label(ORIGIN_KO, x)


def _places(x: str) -> str:
    """루트 pom의 관리 항목 위치 목록("top level, profile dev")을 한국어로 바꾼다."""
    return ", ".join("최상위" if p.strip() == "top level" else re.sub(r"^profile (.+)$", r"\1 프로필", p.strip())
                     for p in x.split(", "))


def _what(x: str) -> str:
    """"parent g:a:v, BOM g:a:v"를 "부모 pom g:a:v, BOM g:a:v"로 바꾼다."""
    return re.sub(r"(^|, )parent ", r"\1부모 pom ", x)


def _desc(x: str) -> str:
    """인벤토리의 출처 설명 "<origin>[ by <관리자>][ via <경로>]"를 한국어로 바꾼다."""
    m = re.fullmatch(r"(?P<o>[a-z_]+)(?: by (?P<by>.+?))?(?: via (?P<via>.+))?", x or "")
    if not m:
        return x
    out = _origin(m["o"])
    if m["by"]:
        out += f", 버전 지정: {m['by']}"
    if m["via"]:
        out += f", 의존 경로: {m['via']}"
    return out


def _left(x: str) -> str:
    s = x.replace("target/ build output", "target/ 빌드 결과물")
    return s.replace("ignored folders ", "접수할 때 제외한 폴더 ")


def _where(x: str) -> str:
    x = (x or "").strip()
    if x == "(at the project root)":
        return "(프로젝트 루트)"
    m = re.fullmatch(r"\(build targets: (.+)\)", x)
    return f"(빌드 대상: {m[1]})" if m else x


def _inc(x: str | None) -> str:
    return " Maven 의존성 분석은 완전하지 않습니다." if x else ""


_POM_WHY: tuple[tuple[re.Pattern, Callable[[re.Match], str]], ...] = (
    (re.compile(r"not well-formed XML \(line (?P<n>\d+)\)(?:: .*)?"), lambda m: f"XML 문법 오류(줄 {m['n']})"),
    (re.compile(r"not well-formed XML(?:: .*)?"), lambda m: "XML 문법 오류"),
    (re.compile(r"cannot be opened \(permission denied\)"), lambda m: "파일을 열 수 없습니다(권한)"),
    (re.compile(r"cannot be opened \(missing\)"), lambda m: "파일이 없습니다"),
    (re.compile(r"cannot be opened \(a folder, not a file\)"), lambda m: "파일이 아니라 폴더입니다"),
    (re.compile(r"cannot be opened \((?P<w>.+)\)"), lambda m: f"파일을 열 수 없습니다({m['w']})"),
    (re.compile(r"character encoding unknown(?: \(.*\))?"), lambda m: "글자 인코딩을 알 수 없습니다"),
)


def pom_why_ko(reason: str) -> str | None:
    """pom을 읽지 못한 이유(apply.PomReadError, xml_reason)를 한국어로 반환한다. 모르는 문장이면 None을 반환한다."""
    for rx, ko in _POM_WHY:
        m = rx.fullmatch((reason or "").strip())
        if m:
            return ko(m)
    return None


def _unreadable(e: str, head: str) -> str:
    """"cannot read <경로>: <이유>"를 "<head>. <경로>: <이유>."로 바꾼다. 모르는 이유면 원문을 괄호에 넣는다."""
    m = re.fullmatch(r"cannot read (?P<p>\S+): (?P<w>.+)", e)
    why = pom_why_ko(m["w"]) if m else pom_why_ko(e)
    if m and why:
        return f"{head}. {m['p']}: {why}."
    return f"{head}. {why}." if why else f"{head}({e})."


def _raw(x: str | None) -> str:
    """번역하지 않는 내부 문장(도구 내부 오류, Maven 메시지)을 원문 표시로 감싼다."""
    s = re.sub(r"\s+", " ", str(x or "")).replace("`", "'").strip()
    if len(s) > 500:
        s = s[:500] + "…"
    return f"원문: `{s}`"


def _build_why(x: str | None) -> str:
    """두 빌드를 비교하지 못한 이유(``maven.compare_with_baseline``의 why)를 한국어로 바꾼다.
    모르는 문장은 원문으로 둔다."""
    s = str(x or "")
    m = re.fullmatch(r"the candidate build stopped in module (\S+), the baseline build in (\S+)", s)
    if m:
        return f"버전을 바꾼 뒤에는 {m.group(1)} 모듈에서, 조치 전에는 {m.group(2)} 모듈에서 빌드가 멈췄습니다."
    m = re.fullmatch(r"the candidate build failed in another build target \((\S+)\) than the baseline build \((\S+)\)", s)
    if m:
        return f"빌드가 멈춘 대상이 다릅니다(조치 전 {m.group(2)}, 버전을 바꾼 뒤 {m.group(1)})."
    m = re.fullmatch(r"the (baseline|candidate) build (timed out|left no log to compare)", s)
    if m:
        who = "조치 전 빌드" if m.group(1) == "baseline" else "버전을 바꾼 뒤의 빌드"
        return f"{who}가 " + ("시간 안에 끝나지 않았습니다." if m.group(2) == "timed out" else "비교할 로그를 남기지 않았습니다.")
    return _raw(s)


_STATE_KO = {"QUEUED": "대기 중", "RUNNING": "진행 중",
             "AWAITING_CONFIRMATION": "업로드 확인 필요", "STOPPED": "중지됨", "INTERRUPTED": "중단됨"}


def _state(x: str) -> str:
    """상태 코드를 한국어 이름으로 바꾼다. 모르는 코드는 그대로 둔다."""
    return _STATE_KO.get(x, x)


def _scan_reasons(x: str) -> str:
    """검사 미완료 사유 코드 목록("page_missing, total_mismatch")을 한국어로 바꾼다.
    모르는 코드는 그대로 둔다."""
    return ", ".join(label(SCAN_REASON_KO, c.strip()) for c in (x or "").split(",") if c.strip())


# ---------------------------------------------------------------------------- 번역 규칙
# 변수 부분이 "; "를 포함하지 않게 한다. ``.+``를 쓰면 뒤에 이어 붙은 다른 문장까지 잡힌다
_A = r"(?:(?!; ).)+?"


@dataclass(frozen=True)
class _Group:
    """조치하지 못한 항목의 설명 묶음 하나를 담는 클래스.
    짧은 제목, 행마다 반복하지 않고 한 번만 쓰는 한국어 설명, 메모 칸이 필요한지(행마다 내용이 다를 때)를 담는다."""
    title: str
    text: str
    memo: bool = True


@dataclass(frozen=True)
class _Rule:
    key: str
    rx: re.Pattern[str]
    ko: Callable[[dict[str, str]], str]
    group: str = ""


def _cause_ko(c: str) -> str:
    """더 새 릴리스가 있는데도 고르지 않은 까닭을 한국어로 바꾼다. 입력은 계획 단계의 ``_not_eligible``이 만든 영어 구절이다.
    아는 구절이 아니면 원문을 그대로 반환한다."""
    m = re.fullmatch(r"of another flavour \((?P<a>[^ ]+) instead of (?P<b>[^ )]+)\)", c)
    if m:
        return f"형식이 다름, 지금은 {m['b']}, 새 릴리스는 {m['a']}".replace("none", "한정어 없음")
    m = re.fullmatch(r"on another major \((?P<m>\S+)\)", c)
    if m:
        return f"다른 메이저 버전 {m['m']}"
    return {"denied by the policy": "서버 정책에서 금지한 버전", "date-stamped": "날짜로 번호를 매긴 버전",
            "not comparable with the date-stamped current version": "지금 버전이 날짜 번호라 비교할 수 없음",
            "a pre-release by its version text": "버전 표기로 보아 정식 릴리스가 아님",
            "on another version line": "다른 버전 라인"}.get(c, c)


GROUPS: dict[str, _Group] = {
    "not_auto_origin": _Group("자동 수정 대상이 아님",
                              "이 항목은 자동으로 수정하지 않습니다. 담당 팀에서 직접 확인해 주세요.", False),
    "policy_deny": _Group("서버 정책에서 변경 금지", "서버 정책에서 변경을 금지한 라이브러리라 자동으로 수정하지 않습니다.", False),
    "unknown_origin": _Group("버전 지정 위치를 알 수 없음", "버전을 어디서 지정하는지 알 수 없어 자동으로 수정하지 않습니다.", False),
    "no_location": _Group("버전을 지정한 곳을 찾지 못함", "프로젝트 pom에서 버전을 지정한 곳을 찾지 못했습니다.", False),
    "not_plain": _Group("일반 버전 형식이 아님",
                        "pom의 버전 표기나 Maven이 사용하는 버전이 일반 버전 형식이 아니어서(식, 범위 등) 자동으로 "
                        "수정하지 않습니다."),
    "stale": _Group("pom이 그 사이 변경됨",
                    "계획을 세운 뒤 pom이 변경되어 버전 표기를 다시 찾지 못했습니다. 다시 실행하면 새로 계획합니다."),
    "pin_unusable": _Group("서버 정책에 지정한 버전을 쓸 수 없음", "서버 정책에 지정한 버전을 사용할 수 없습니다."),
    "no_hint": _Group("패치 버전 정보 없음",
                      "IVAS가 패치 버전을 알려 주지 않았고 서버 정책에 지정한 버전도 없어, 올릴 버전을 정하지 못했습니다.",
                      False),
    "hint_not_plain": _Group("패치 버전이 일반 버전 형식이 아님",
                             "IVAS가 알려 준 패치 버전이 일반 버전 형식이 아니어서(범위 등) 자동으로 고르지 않았습니다."),
    "only_major": _Group("메이저 버전 변경만 가능",
                         "패치된 버전이 다음 메이저 버전에만 있고, 서버 정책이 메이저 버전 변경을 허용하지 않습니다."),
    "major_not_hinted": _Group("다른 메이저 버전에만 있는 패치",
                               "조건을 만족하는 버전이 다른 메이저 버전에만 있습니다. 메이저 버전은 IVAS가 알려 준 패치 버전이 "
                               "그 메이저 버전일 때만 올립니다. 올릴 버전은 담당 팀에서 정해 주세요."),
    "dated_current": _Group("날짜로 번호를 매긴 옛 버전",
                            "현재 버전이 날짜로 번호를 매긴 옛 빌드(예: 20030203.000550)라 패치 버전과 비교할 수 없습니다. "
                            "올릴 버전은 담당 팀에서 정해 주세요."),
    "meets_hint": _Group("이미 패치 버전 이상인데 보고됨",
                         "현재 버전이 IVAS가 알려 준 패치 버전 조건을 이미 만족하는데도 IVAS가 취약점으로 보고합니다. 버전을 "
                         "더 올리지 않았습니다. IVAS 담당 팀에 검사 결과 확인을 요청해 주세요."),
    "shared_property": _Group("여러 라이브러리가 함께 쓰는 버전 property",
                              "버전 property 하나를 여러 라이브러리가 함께 씁니다. 조치할 버전이 그중 일부 라이브러리에는 "
                              "저장소에 없어 property를 바꾸지 않았습니다. 라이브러리마다 버전을 따로 지정하거나, 모두에 있는 "
                              "버전을 담당 팀에서 정해 주세요."),
    "profile_only": _Group("꺼진 프로필에만 있는 선언",
                           "기본으로 켜지지 않는 프로필 안에만 버전 선언이 있어, 그 값을 고쳐도 실제 버전이 바뀐다는 보장이 "
                           "없습니다. 어느 프로필로 빌드하는지 확인한 뒤 담당 팀에서 버전을 올려 주세요."),
    "declared_twice": _Group("같은 의존성을 두 번 선언",
                             "pom의 dependencies 한 곳에 같은 의존성이 두 번 이상 선언되어 있어 자동으로 수정하지 않았습니다. "
                             "중복된 선언 하나를 지운 뒤 버전을 올려 주세요."),
    "no_repo_version": _Group("저장소에 올릴 수 있는 버전 없음", "승인된 저장소에 패치 버전 조건을 만족하는 버전이 없습니다."),
    "no_hint_shared": _Group("여러 라이브러리가 함께 쓰는 버전 property (패치 버전 정보 없음)",
                             "IVAS가 패치 버전을 알려 주지 않았고, 버전을 정하는 property를 다른 라이브러리도 씁니다."),
    "no_hint_broke": _Group("가장 새 릴리스에서 빌드 실패",
                            "패치 버전 정보 없이 올린 가장 새 릴리스에서 빌드가 실패해 원래 버전으로 되돌렸습니다."),
    "no_approved_host": _Group("승인된 저장소 없음", "버전을 확인할 승인된 저장소가 없습니다.", False),
    "no_hint_newest": _Group("패치 버전 정보도 새 버전도 없음",
                             "IVAS가 패치 버전을 알려 주지 않았고, 저장소에 지금보다 새 릴리스도 없습니다.", False),
    "no_evidence": _Group("저장소에서 버전 확인 실패", "올릴 버전은 정했지만 승인된 저장소에서 그 버전을 확인하지 못했습니다."),
    "parent_pin_no_text": _Group("서버 정책의 부모 pom·BOM 버전을 적용할 곳 없음",
                                 "서버 정책이 부모 pom 또는 BOM의 버전을 지정했지만, 프로젝트 pom에 그 버전 표기가 없습니다."),
    "parent_deny": _Group("부모 pom·BOM 변경 금지", "버전을 지정하는 부모 pom 또는 BOM을 서버 정책에서 변경 금지했습니다."),
    "root_entry_exists": _Group("pom에 버전 지정이 이미 있음",
                                "버전을 지정할 pom.xml의 dependencyManagement에 이 라이브러리 항목이 이미 있어 새로 추가하지 "
                                "않습니다."),
    "variant": _Group("classifier가 붙은 의존성",
                      "classifier는 같은 버전의 jar를 용도별로 구분하는 이름입니다(예: jakarta). 아래 항목은 jar가 아닌 "
                      "형식이거나 classifier가 붙어 있어 버전을 지정하는 방식으로 조치하지 못했습니다."),
    "root_unreadable": _Group("루트 pom을 읽을 수 없음",
                              "루트 pom.xml을 읽을 수 없어 dependencyManagement에 버전 지정을 추가하지 못했습니다.", False),
    "target_unreadable": _Group("빌드 대상의 pom을 읽을 수 없음",
                                "빌드 대상의 최상위 pom.xml을 읽을 수 없어 dependencyManagement에 버전 지정을 추가하지 "
                                "못했습니다."),
    "no_target_known": _Group("버전 지정을 추가할 pom을 정하지 못함",
                              "프로젝트 최상위에 pom.xml이 없고 빌드 대상도 알 수 없어 dependencyManagement에 버전 지정을 "
                              "추가하지 못했습니다. 다시 실행해 주세요.", False),
    "not_inheriting_target": _Group("모듈 pom에 직접 지정해야 하는 버전",
                                    "이 모듈들은 버전 지정을 넣을 빌드 대상의 pom.xml에서 설정을 물려받지 않습니다. 그 "
                                    "pom.xml에 버전을 지정해도 이 모듈들에는 적용되지 않습니다. 모듈 pom에 버전 지정을 "
                                    "제안하는 설정이 꺼져 있어 제안하지 않았습니다. 해당 모듈의 pom.xml에서 "
                                    "dependencyManagement에 조치된 버전을 추가하거나, 이 라이브러리를 가져오는 의존성의 "
                                    "버전을 올려 주세요."),
    "strands_artifact": _Group("올리면 다른 라이브러리를 찾을 수 없는 버전",
                               "이 버전으로 올리면 빌드에 다른 라이브러리의 같은 버전이 필요한데, 그 버전이 저장소에 "
                               "없습니다. 버전을 원래대로 되돌렸습니다. 그 라이브러리가 아직 필요한지 담당 팀에서 확인한 "
                               "뒤 버전을 올려 주세요."),
    "strands_managed": _Group("올리면 다른 라이브러리의 버전이 정해지지 않는 버전",
                              "이 버전으로 올리면 다른 라이브러리의 버전을 정해 주는 곳이 없어집니다. 버전을 원래대로 "
                              "되돌렸습니다. 그 라이브러리의 버전을 직접 지정할지 담당 팀에서 확인한 뒤 버전을 올려 "
                              "주세요."),
    "cannot_place": _Group("버전 지정을 추가할 위치를 정하지 못함",
                           "dependencyManagement에 버전 지정을 추가할 위치를 정하지 못했습니다."),
    "not_inheriting_root": _Group("모듈 pom에 직접 지정해야 하는 버전",
                                  "이 모듈들은 프로젝트 최상위 pom.xml이 아니라 회사 부모 pom에서 설정을 물려받습니다. "
                                  "최상위 pom.xml에 버전을 지정해도 이 모듈들에는 적용되지 않습니다. 모듈 pom에 버전 지정을 "
                                  "제안하는 설정이 꺼져 있어 제안하지 않았습니다. 해당 모듈의 pom.xml에서 "
                                  "dependencyManagement에 조치된 버전을 추가하거나, 이 라이브러리를 가져오는 의존성의 버전을 "
                                  "올려 주세요.", False),
    "declared_wins": _Group("모듈 pom에서 버전을 직접 지정",
                            "모듈 pom에서 버전을 직접 지정하고 있어, dependencyManagement의 버전 지정으로는 바뀌지 않습니다."),
    "override_no_effect": _Group("버전 지정을 넣어도 바뀌지 않는 버전",
                                 "버전 지정을 넣었지만 실제 버전이 바뀌지 않아 다시 뺐습니다. 의존성 선언에 버전이 직접 적혀 "
                                 "있으면(이 pom이나 부모 pom) 버전 지정보다 그 값이 우선합니다. 아래 들어온 경로에서 그 선언을 "
                                 "찾아 버전을 직접 올려 주세요.", False),
    "inventory_incomplete": _Group("의존성 목록을 다 읽지 못함",
                                   "의존성 목록을 다 읽지 못해 조치 계획을 세우지 않았습니다.", False),
    "inhouse_self": _Group("사내 라이브러리",
                           "사내 라이브러리 자체의 취약점입니다. 조치된 버전은 그 라이브러리 담당자가 배포해야 합니다.", False),
    "inhouse_via": _Group("사내 라이브러리가 가져오는 의존성",
                          "사내 라이브러리나 회사 부모 pom을 통해 가져오는 의존성입니다. 버전은 그 담당자만 변경할 수 있습니다.",
                          False),
    "not_applied": _Group("적용하지 못한 제안", "제안을 적용하지 못했습니다. 그 사이 파일이 변경되었을 수 있습니다."),
    "external_manager": _Group("프로젝트 밖에서 버전 지정", "프로젝트 밖의 부모 pom 이나 BOM에서 버전을 지정합니다."),
    "ambiguous": _Group("버전 지정 위치가 분명하지 않음", "어느 부모 pom 또는 BOM에서 버전을 지정하는지 분명하지 않습니다."),
    "no_manager": _Group("버전 선언도 지정하는 곳도 없음",
                         "프로젝트에 버전 선언이 없고, 버전을 지정하는 부모 pom 이나 BOM도 없습니다.", False),
    "text_not_located": _Group("버전 표기를 한 줄로 찾지 못함", "pom에서 버전 표기를 한 줄로 찾지 못했습니다."),
    "declared_vs_resolved": _Group("선언한 버전과 실제 버전이 다름",
                                   "pom에 선언한 버전과 Maven이 실제로 사용하는 버전이 다릅니다."),
    "external_property": _Group("버전 property가 프로젝트 밖에 있음", "버전 property가 프로젝트 pom 밖에서 정의되어 있습니다."),
    "builtin_expr": _Group("Maven 기본 property·식으로 지정한 버전",
                           "버전이 Maven 기본 property 나 식으로 지정되어 자동으로 수정하지 않습니다."),
    "also_resolved": _Group("다른 모듈은 다른 경로로 사용", "다른 모듈에서도 같은 버전을 다른 경로로 가져옵니다."),
    "pom_unreadable": _Group("모듈 pom을 읽을 수 없음", "모듈의 pom을 읽을 수 없습니다."),
    "vendored": _Group("프로젝트에 포함된 jar 파일",
                       "프로젝트에 직접 포함된 파일(jar, js 등)이라 자동으로 수정하지 않습니다. 담당 팀에서 파일을 교체해 "
                       "주세요.", False),
    "kind_unsupported": _Group("자동 조치 대상이 아닌 검사 결과", "자동 조치에서 다루지 않는 종류의 검사 결과입니다."),
    "ident_not_ga": _Group("Maven 좌표가 아닌 식별자", "IVAS 식별자를 Maven 좌표(groupId:artifactId)로 읽을 수 없습니다."),
    "plugin": _Group("빌드 플러그인",
                     "빌드 플러그인이나 플러그인의 의존성이라 자동으로 수정하지 않습니다. 담당 팀에서 플러그인 버전을 올려 "
                     "주세요."),
    "ivas_vs_maven": _Group("IVAS 버전과 Maven 버전이 다름",
                            "IVAS가 보고한 버전을 Maven이 실제로 사용하는 버전과 연결하지 못했습니다."),
}


def _folders(x: str, more: str | None) -> str:
    # "a/target, b/target"를 코드 표기로 감싸고, 쓰지 않은 폴더 수는 "외 N곳"으로 붙인다
    out = ", ".join(f"`{f.strip()}`" for f in x.split(", ") if f.strip())
    return out + (f" 외 {more}곳" if more else "")


def _unhandled_items(x: str) -> str:
    """"codeSnippets 1, binaryComponents 2"를 "코드 스니펫(codeSnippets) 1건, 바이너리 컴포넌트(binaryComponents) 2건"으로 바꾼다.
    이름을 모르는 범주는 키만 쓴다."""
    out = []
    for part in x.split(", "):
        cat, _sp, n = part.strip().rpartition(" ")
        if not cat or not n.isdigit():
            out.append(part)
            continue
        name = UNHANDLED_CATEGORY_KO.get(cat)
        out.append(f"{name}({cat}) {n}건" if name else f"{cat} {n}건")
    return ", ".join(out)


def _r(key: str, pattern: str, ko: Callable[[dict[str, str]], str], group: str = "") -> _Rule:
    return _Rule(key, re.compile(pattern.replace("{A}", _A)), ko, group)


_VARIANT_PAREN = re.compile(r"type/classifier variant \((?P<v>[^()]*)\)")
_VARIANT_IN = re.compile(r"type/classifier variant in (?P<m>.+)")


def _variant_parts(why: str) -> tuple[list[str], list[str]]:
    """변종 사유 조각들을 (변종 정보 목록, 그 밖의 조각 원문 목록)으로 나눈다.
    변종 정보는 "jar/tests"나 "<모듈> 모듈" 같은 형태다."""
    facts, others = [], []
    for piece in (why or "").split("; "):
        m = _VARIANT_PAREN.fullmatch(piece)
        n = _VARIANT_IN.fullmatch(piece)
        if m:
            facts.append(m["v"])
        elif n:
            facts.append(f"{n['m']} 모듈")
        elif piece:
            others.append(piece)
    return facts, others


def _variant_sentence(kw: str, ga: str, why: str) -> str:
    """버전 지정을 막은 변종 사유를 한 문장으로 만든다.
    변종 정보는 괄호에 넣고, 그 밖의 사유 조각은 번역해서 뒤에 문장으로 붙인다."""
    facts, others = _variant_parts(why)
    head = f"{_kw(kw)} {ga}의 형식이 jar가 아니거나 classifier가 붙어 있습니다"
    head += f"({', '.join(facts)})." if facts else "."
    return " ".join([head, *(ko_display(o) for o in others), "dependencyManagement의 버전 지정으로는 조치할 수 없습니다."])


def _vkey(key: str) -> str:
    """관리 키의 "<type>/<classifier>"를 "형식 X, classifier Y"로 바꾼다. 일반 jar 형식은 쓰지 않는다."""
    typ, _sep, cls = (key or "").strip().partition("/")
    words = ([f"형식 {typ}"] if typ and typ != "jar" else []) + ([f"classifier {cls}"] if cls else [])
    return ", ".join(words) or key


def _what_ko(x: str) -> str:
    """"type X and classifier Y"를 "형식 X, classifier Y"로 바꾼다."""
    return re.sub(r"(^|, )type ", r"\1형식 ", (x or "").replace(" and ", ", "))


_PLACE = "dependencyManagement에 버전 지정을 추가할 위치를 정하지 못했습니다."


def _pomk(x: str | None) -> str:
    """planner가 쓰는 pom 이름("the root pom.xml" 또는 모듈 pom 경로)을 한국어 표시로 바꾼다."""
    return "루트 pom.xml" if x in (None, "", "the root pom.xml") else x


def _why(x: str | None) -> str:
    """안쪽 문장(이유)을 번역해서 앞 문장 뒤에 붙일 " 이유: …" 문자열을 만든다.
    규칙에 없는 조각은 " 원문: `…`"으로 붙인다."""
    ko, raw = split_known(x or "")
    out = (" 이유: " + " ".join(ko)) if ko else ""
    if raw:
        out += " " + _raw("; ".join(raw))
    return out


# 빌드 오류 자동 수정이 실패한 이유(fixer.FixResult.reason)의 규칙.
# 항목은 (정규식, 괄호 안에 넣을 짧은 한국어, 원문을 붙일 그룹 이름)이다. 앞의 것부터 맞춰 본다.
# 그래서 "error: confirming build failed"가 "error: …"보다 앞에 있어야 한다
_FIX_REASONS: tuple[tuple[re.Pattern[str], Callable[[dict[str, str]], str], str], ...] = (
    (re.compile(r"not fixed: (?P<n>\d+) error\(s\) left"), lambda g: f"남은 오류 {g['n']}건", ""),
    (re.compile(r"llm unavailable"), lambda g: "LLM을 사용할 수 없음", ""),
    (re.compile(r"llm unavailable: (?P<e>.+)"), lambda g: "LLM을 사용할 수 없음", "e"),     # 이전 결과의 형태
    (re.compile(r"stop requested"), lambda g: "중지 요청", ""),
    (re.compile(r"time budget used up"), lambda g: "제한 시간 초과", ""),
    # fixer.check_paths가 쓰는 세 문장은 경로만 남기고 한국어로 쓴다. 그 밖의 거절 사유는 원문을 붙인다
    (re.compile(r"rejected: pom\.xml must not be edited: (?P<p>.+)"), lambda g: f"고칠 수 없는 파일: {g['p']}", ""),
    (re.compile(r"rejected: (?P<p>.+) must not be edited"), lambda g: f"고칠 수 없는 파일: {g['p']}", ""),
    (re.compile(r"rejected: (?P<p>.+) must not be deleted"), lambda g: f"지울 수 없는 파일: {g['p']}", ""),
    (re.compile(r"rejected: (?P<p>.+) must not be created"), lambda g: f"새로 만들 수 없는 파일: {g['p']}", ""),
    (re.compile(r"rejected: (?P<p>.+) is not a file of the uploaded project"),
     lambda g: f"올린 프로젝트에 없는 파일: {g['p']}", ""),
    (re.compile(r"rejected: (?P<e>.+)"), lambda g: "허용하지 않는 파일 변경이 들어 있음", "e"),
    (re.compile(r"error: confirming build failed"), lambda g: "고친 뒤 다시 한 빌드가 실패함", ""),
    (re.compile(r"discarded: the candidate was remade"), lambda g: "수정본을 다시 만들어 이전 수정은 버림", ""),
    (re.compile(r"discarded: the stored fix is not usable"), lambda g: "저장해 둔 수정을 쓸 수 없어 버림", ""),
    # 패치 버전 정보 없이 고른 버전을 둔 채 실행한 루프가 빌드를 통과시키지 못해 그 버전을 되돌린 경우다
    (re.compile(r"versions chosen without a patched version were taken back"),
     lambda g: "패치 버전 정보 없이 고른 버전을 되돌림", ""),
    # 수정 루프 도중에 실행이 끝난 경우다. LLM 호출 수를 알 수 없는 형태는 보고서가 따로 알린다
    (re.compile(r"interrupted: the run ended during the loop(?: \(usage unknown\))?"),
     lambda g: "실행이 수정 도중에 끝남", ""),
    (re.compile(r"error: (?P<e>.+)"), lambda g: "내부 오류", "e"),
)


def fix_reason_ko(reason: str | None) -> tuple[str, str]:
    """빌드 오류 자동 수정이 실패한 이유를 (괄호 안에 넣을 짧은 한국어, 원문 표시)로 바꾼다.
    원문 표시는 번역하지 않는 부분이 있을 때만 채운다. 모르는 이유면 ("", 원문 표시)를 반환한다.

    Rules are tried in `_FIX_REASONS` order (first full match wins)."""
    s = str(reason or "").strip()
    for rx, ko, raw in _FIX_REASONS:
        m = rx.fullmatch(s)
        if m:
            g = {k: (v if v is not None else "") for k, v in m.groupdict().items()}
            return ko(g), (_raw(g[raw]) if raw and g.get(raw) else "")
    return "", (_raw(s) if s else "")


def fix_failed_ko(reason: str | None) -> str:
    """빌드 오류 자동 수정을 시도했지만 고치지 못했을 때 보여 줄 문장을 만든다.
    보고서와 상태 메시지가 같은 문장을 쓴다."""
    ko, raw = fix_reason_ko(reason)
    head = f"빌드 오류 자동 수정을 시도했지만 고치지 못했습니다({ko})." if ko else "빌드 오류 자동 수정을 시도했지만 고치지 못했습니다."
    return head + " 시도한 소스 수정은 결과에 넣지 않았습니다." + (f" {raw}" if raw else "")


def fix_no_attempt_ko(reason: str | None) -> str:
    """수정 루프는 시작했지만 소스 수정을 한 번도 시도하지 못했을 때 보여 줄 문장을 만든다.
    시도한 수정이 있었다고 쓰지 않는다.

    Used when `FixResult.attempts == 0` (LLM unavailable, an error while copying, out of time before the first
    attempt)."""
    ko, raw = fix_reason_ko(reason)
    why = ko or raw or "이유 모름"
    return f"빌드 오류 자동 수정을 하지 못했습니다({why})." + (f" {raw}" if ko and raw else "")


# 빌드 오류 자동 수정을 시작하지 않은 이유(fixer.FixResult.reason). attempted가 false일 때 쓴다
_NOT_STARTED_REASONS: dict[str, str] = {"stop requested": "중지 요청", "time budget used up": "남은 시간 부족"}


def fix_not_started_reason_ko(reason: str | None) -> str:
    """수정 루프를 시작하지 않은 이유를 괄호 안에 넣을 짧은 한국어로 바꾼다. 모르는 이유는 원문 표시를 반환한다.

    For `FixResult.attempted == False`."""
    s = str(reason or "").strip()
    if s in _NOT_STARTED_REASONS:
        return _NOT_STARTED_REASONS[s]
    ko, raw = fix_reason_ko(s)
    return ko or raw or "이유 모름"


def fix_not_started_ko(reason: str | None) -> str:
    """빌드 오류 자동 수정을 시작하지 않았을 때 보여 줄 문장을 만든다. 소스를 되돌렸다고 쓰지 않는다."""
    return f"빌드 오류 자동 수정은 시작하지 않았습니다({fix_not_started_reason_ko(reason)})."


def _strands_head(g: dict[str, str]) -> str:
    """되돌린 버전 문장의 앞부분을 만든다. 부모 pom이나 BOM을 올렸으면 그 이름을 쓴다."""
    if g.get("via"):
        return (f"이 라이브러리의 버전을 정하는 {g['via']}의 버전을 {g['t']} 버전으로 올릴 수 없습니다. "
                "그렇게 올리면 ")
    return f"{g['t']} 버전으로는 올릴 수 없습니다. 그 버전으로 올리면 "


def _strands_tail(g: dict[str, str]) -> str:
    """되돌린 버전 문장의 끝부분을 만든다. 함께 되돌린 라이브러리와 다시 올리지 않는다는 말을 붙인다."""
    return (" 버전을 원래대로 되돌렸습니다."
            + (f" 함께 올렸던 {g['o']}도 원래 버전으로 되돌렸습니다." if g.get("o") else "")
            + (" 이 실행에서는 다시 올리지 않습니다." if g.get("again") else ""))


# 같은 문장에 규칙 두 개가 맞으면 앞의 것을 쓴다. 그래서 순서가 중요하다.
# 예: root_unreadable이 cannot_place보다 앞에 있어야 한다
RULES: list[_Rule] = [
    # ---- planner: 조치하지 못한 항목 설명
    _r("not_changed_auto", r"(?P<origin>[a-z_]+): not changed automatically",
       lambda g: f"{_origin(g['origin'])} 항목은 자동으로 수정하지 않습니다.", "not_auto_origin"),
    _r("policy_deny", r"(?P<ga>\S+) matches policy\.deny",
       lambda g: f"{g['ga']} 라이브러리는 서버 정책에서 변경을 금지했습니다.", "policy_deny"),
    _r("unknown_origin", r"unknown origin '(?P<origin>[^']*)'",
       lambda g: f"출처 코드('{g['origin']}')를 알 수 없어 자동으로 수정하지 않습니다.", "unknown_origin"),
    _r("no_location", r"no version location in the project poms",
       lambda g: "프로젝트 pom에서 버전을 지정한 곳을 찾지 못했습니다.", "no_location"),
    _r("not_plain_text", r"(?P<loc>\S+:\d+) version text '(?P<t>{A})' is not a plain version",
       lambda g: f"{loc_ko(g['loc'])}의 버전 표기('{g['t']}')는 일반 버전 형식이 아닙니다.", "not_plain"),
    _r("parent_not_plain", r"(?P<loc>\S+:\d+) (?P<kw>parent|BOM) version '(?P<t>{A})' is not plain",
       lambda g: f"{loc_ko(g['loc'])}의 {_kw(g['kw'])} 버전('{g['t']}')은 일반 버전 형식이 아닙니다.", "not_plain"),
    _r("resolved_not_plain", r"resolved version '(?P<v>{A})' is not a plain version",
       lambda g: f"Maven이 사용하는 버전('{g['v']}')은 일반 버전 형식이 아닙니다.", "not_plain"),
    _r("stale_gone", r"(?P<loc>\S+:\d+) no longer exists or cannot be read",
       lambda g: f"{loc_ko(g['loc'])} 위치가 없거나 읽을 수 없습니다. 계획을 세운 뒤 파일이 변경된 것으로 보입니다.", "stale"),
    _r("stale_count", r"(?P<loc>\S+:\d+) contains '(?P<t>{A})' (?P<n>\d+) time\(s\), expected exactly once \(file changed\?\)",
       lambda g: (f"{loc_ko(g['loc'])}에 '{g['t']}' 표기가 {g['n']}번 있습니다. 한 번만 있어야 합니다. 계획을 세운 뒤 파일이 "
                  "변경된 것으로 보입니다."), "stale"),
    _r("different_texts", r"(?P<loc>\S+:\d+): inventory names different version texts for one line",
       lambda g: f"{loc_ko(g['loc'])}의 버전 표기를 의존성 목록에서 서로 다르게 읽었습니다.", "stale"),
    _r("pin_not_newer", r"policy pin (?P<pin>\S+) is not newer than the current (?P<cur>\S+)",
       lambda g: f"서버 정책에 지정한 {g['pin']} 버전이 현재 버전({g['cur']})보다 높지 않습니다.", "pin_unusable"),
    _r("pin_denied", r"policy pin (?P<pin>\S+) is also listed in policy\.deny_versions",
       lambda g: f"서버 정책에 지정한 {g['pin']} 버전이 금지 버전 목록에도 있습니다.", "pin_unusable"),
    _r("pin_major", r"policy pin (?P<pin>\S+) is a major change and policy\.allow_major is false",
       lambda g: (f"서버 정책에 지정한 {g['pin']} 버전은 메이저 버전 변경입니다. 서버 정책이 메이저 버전 변경을 허용하지 "
                  "않습니다."), "pin_unusable"),
    _r("pin_for_not_newer", r"policy pin (?P<pin>\S+) for (?P<mga>\S+) is not newer than (?P<cur>\S+)",
       lambda g: f"서버 정책에 지정한 {g['mga']} 버전({g['pin']})이 현재 버전({g['cur']})보다 높지 않습니다.", "pin_unusable"),
    _r("pin_for_major", r"policy pin (?P<pin>\S+) for (?P<mga>\S+) is a major change and policy\.allow_major is false",
       lambda g: (f"서버 정책에 지정한 {g['mga']} 버전({g['pin']})은 메이저 버전 변경입니다. 서버 정책이 메이저 버전 변경을 "
                  "허용하지 않습니다."), "pin_unusable"),
    _r("pin_below_hint", r"policy pin (?P<pin>\S+) is below the IVAS patched hint (?P<hint>.+)",
       lambda g: f"서버 정책에 지정한 버전({g['pin']})이 IVAS가 알려 준 패치 버전({g['hint']})보다 낮습니다."),
    _r("no_hint", r"no patched version known \(IVAS gave none\) and no policy pin",
       lambda g: "IVAS가 패치 버전을 알려 주지 않았고, 서버 정책에 지정한 버전도 없습니다.", "no_hint"),
    _r("hint_not_plain", r"IVAS patched version hint\(s\) (?P<h>.+) are not plain versions; not chosen automatically",
       lambda g: f"IVAS가 알려 준 패치 버전({g['h']})이 일반 버전 형식이 아니어서 자동으로 고르지 않았습니다.",
       "hint_not_plain"),
    _r("only_major", r"only major upgrades are available \((?P<vs>.+)\) and policy\.allow_major is false",
       lambda g: (f"메이저 버전 변경({_vlist(g['vs'])})만 가능합니다. 서버 정책이 메이저 버전 변경을 허용하지 않습니다."),
       "only_major"),
    _r("major_not_hinted",
       r"only other major versions are available \((?P<vs>.+)\) and no IVAS patched hint names that major "
       r"\(hint (?P<h>.+)\)",
       lambda g: (f"조건을 만족하는 버전이 다른 메이저 버전({_vlist(g['vs'])})에만 있습니다. IVAS가 알려 준 패치 버전"
                  f"({g['h']})은 그 메이저 버전이 아니어서 자동으로 올리지 않았습니다."), "major_not_hinted"),
    _r("dated_current",
       r"the current version (?P<cur>\S+) is date-stamped and cannot be compared with the IVAS patched hint (?P<h>.+); "
       r"not chosen automatically",
       lambda g: (f"현재 {g['cur']} 버전은 날짜로 번호를 매긴 옛 빌드라 IVAS가 알려 준 패치 버전({g['h']})과 비교할 수 "
                  "없습니다. 자동으로 고르지 않았습니다."), "dated_current"),
    _r("meets_hint",
       r"IVAS still reports (?P<cur>\S+) although it meets the patched hint (?P<h>.+): ask the IVAS team to check the "
       r"finding",
       lambda g: (f"현재 {g['cur']} 버전은 IVAS가 알려 준 패치 버전({g['h']}) 조건을 이미 만족하는데도 IVAS가 취약점으로 "
                  "보고합니다."), "meets_hint"),
    _r("shared_property",
       r"version property \$\{(?P<p>[^}]*)\} \((?P<pom>\S+)\) also sets the version of (?P<others>{A}); (?P<t>\S+) is not "
       r"in the repository for (?P<miss>.+): the property is not changed automatically",
       lambda g: (f"{g['pom']}의 버전 property ${{{g['p']}}}에서 {g['others']}의 버전도 함께 지정합니다. 저장소에 "
                  f"{g['miss']}의 {g['t']} 버전이 없어 property를 자동으로 바꾸지 않았습니다."), "shared_property"),
    # 올린 버전 때문에 다른 라이브러리를 찾을 수 없어 되돌린 경우다(graph가 씀). 함께 되돌린 라이브러리가 있으면 끝에 붙는다
    # 부모 pom이나 BOM을 올린 경우는 "of {via}"가 붙고, 한국어는 그 부모 pom이나 BOM의 버전이라고 쓴다
    _r("strands_artifact",
       r"version (?P<t>\S+)(?: of (?P<via>\S+))? cannot be used: with it the build asks for (?P<x>\S+):(?P=t), which "
       r"Maven could not find(?: \(the newest release of (?P=x) the repository lists is (?P<m>\S+)\))?; the change was "
       r"put back(?: together with (?P<o>.+?))?(?P<again>; not proposed again in this run)?",
       lambda g: (_strands_head(g) + f"빌드에 {g['x']}의 {g['t']} 버전이 필요한데 "
                  "Maven이 찾지 못했습니다" + (f"(저장소에 있는 가장 새 버전: {g['m']})." if g.get("m") else ".")
                  + _strands_tail(g)), "strands_artifact"),
    _r("strands_managed",
       r"version (?P<t>\S+)(?: of (?P<via>\S+))? cannot be used: with it nothing manages the version of (?P<x>\S+) any "
       r"more; the change was put back(?: together with (?P<o>.+?))?(?P<again>; not proposed again in this run)?",
       lambda g: (_strands_head(g) + f"{g['x']}의 버전을 정해 주는 곳이 없어집니다." + _strands_tail(g)),
       "strands_managed"),
    _r("repo_listed",
       r"repository listed (?P<listed>.+?); excluded: (?P<excl>.+?); needed > (?P<cur>\S+) and ≥ patched hint (?P<hint>.+?)"
       r"(?:; the hinted (?P<miss>.+?) (?:is|are) not in the repository"
       r"(?: \(the newest release there is (?P<newest>\S+)\))?"
       r"|; the hinted (?P<unc>.+?) could not be confirmed: (?P<u>.+?) could not be read)?"
       r"(?:; the hinted (?P<lim>.+?) could not be confirmed: the check limit of this run was reached)?",
       lambda g: (f"저장소에 있는 버전: {_vlist(g['listed'])}. 제외한 버전: {_vlist(g['excl'])}. 필요한 버전: {g['cur']} 보다 "
                  f"높고 패치 버전 {g['hint']} 이상."
                  + (f" IVAS가 알려 준 버전 중 {g['miss']} 버전은 저장소에 없습니다"
                     + (f"(저장소에 있는 가장 새 버전: {g['newest']})." if g.get("newest") else ".")
                     if g.get("miss") else "")
                  + (f" IVAS가 알려 준 버전 중 {g['unc']} 버전은 읽지 못한 저장소({g['u']})가 있어 있는지 확인하지 "
                     "못했습니다." if g.get("unc") else "")
                  + (f" IVAS가 알려 준 버전 중 {g['lim']} 버전은 이번 실행의 확인 횟수를 넘어 저장소에 있는지 확인하지 "
                     "못했습니다." if g.get("lim") else "")), "no_repo_version"),
    _r("no_approved_host",
       r"no approved repository host in the repository set \((?P<h>.+)\): the versions could not be checked",
       lambda g: (f"조회한 저장소({g['h']}) 가운데 승인된 호스트가 하나도 없어 버전을 확인하지 못했습니다."),
       "no_approved_host"),
    _r("no_hint_not_eligible",
       r"(?:no patched version known \(IVAS gave none\)|the IVAS patched hint (?P<h>.+?) is not a plain version) and "
       r"no newer release of the repository is eligible: the newest, (?P<t>\S+), is (?P<c>.+)",
       lambda g: ((f"IVAS가 알려 준 패치 버전({g['h']})이 버전 형식이 아니고," if g.get("h")
                   else "IVAS가 패치 버전을 알려 주지 않았고,")
                  + f" 저장소의 더 새 릴리스 가운데 고를 수 있는 것이 없었습니다(가장 새 것 {g['t']}: {_cause_ko(g['c'])})."),
       "no_hint_newest"),
    _r("no_hint_proposed",
       r"(?:no patched version known \(IVAS gave none\)|the IVAS patched hint (?P<h>.+?) is not a plain version): "
       r"the newest release (?P<t>\S+) (?:of the (?P<line>\S+) line|overall) is proposed; the rescan shows whether it "
       r"fixes the finding",
       lambda g: ((f"IVAS가 알려 준 패치 버전({g['h']})이 버전 형식이 아니어서" if g.get("h")
                   else "IVAS가 패치 버전을 알려 주지 않아")
                  + (f" 지금 쓰는 {g['line']} 버전 중 저장소에 있는 가장 새 릴리스({g['t']})로 올렸습니다." if g.get("line")
                     else f" 저장소에 있는 가장 새 릴리스({g['t']})로 올렸습니다.")
                  + " 이 버전에서 취약점이 해결되었는지는 재검사 결과로 확인합니다.")),
    _r("no_hint_nothing_newer",
       r"(?:no patched version known \(IVAS gave none\)|the IVAS patched hint (?P<h>.+?) is not a plain version) and "
       r"the repository has nothing newer than (?P<cur>\S+)(?: on the (?P<line>\S+) line)?"
       r"(?: \((?P<u>.+) could not be read\))?",
       lambda g: ((f"IVAS가 알려 준 패치 버전({g['h']})이 버전 형식이 아니고," if g.get("h")
                   else "IVAS가 패치 버전을 알려 주지 않았고,")
                  + f" 저장소에 지금 버전({g['cur']})보다 새 "
                  + (f"{g['line']} 릴리스가 없습니다." if g.get("line") else "릴리스가 없습니다.")
                  + (f" 읽지 못한 저장소가 있습니다({g['u']})." if g.get("u") else "")), "no_hint_newest"),
    _r("partial_target",
       r"no repository version meets every IVAS patched hint \((?P<all>.+?)\); (?P<t>\S+) meets the most: not met "
       r"(?P<left>.+?)(?: \((?P<ids>[^()]+)\))?; the rescan decides what is left",
       lambda g: (f"IVAS가 알려 준 패치 버전({g['all']})을 모두 만족하는 버전이 저장소에 없어, 가장 많은 취약점을 해결하는 "
                  f"버전({g['t']})으로 올렸습니다. 만족하지 못한 패치 버전: {g['left']}"
                  + (f"({g['ids']})" if g.get("ids") else "") + ". 남는 취약점은 재검사 결과로 확인합니다.")),
    _r("unknown_hints",
       r"finding\(s\) (?P<ids>{A}) name no plain patched version \((?P<h>.+?)\): (?P<t>\S+) is not known to fix them; "
       r"the rescan decides",
       lambda g: (f"패치 버전을 버전으로 읽을 수 없는 취약점({g['ids']})은 이 버전({g['t']})으로 해결되는지 알 수 없습니다. "
                  "재검사 결과로 확인합니다.")),
    _r("no_hint_shared",
       r"no patched version known \(IVAS gave none\) and the version property \$\{(?P<p>[^}]*)\} \((?P<pom>\S+)\) also "
       r"sets the version of (?P<others>.+): a version chosen without a patched version does not change a shared "
       r"property",
       lambda g: (f"IVAS가 패치 버전을 알려 주지 않았고, {g['pom']}의 버전 property(${{{g['p']}}})는 다른 라이브러리"
                  f"({g['others']})의 버전도 정합니다. 패치 버전 정보 없이 고른 버전으로는 이 property를 바꾸지 "
                  "않습니다."), "no_hint_shared"),
    _r("no_hint_taken_back_group",
       r"no patched version known \(IVAS gave none\); the newest release (?P<t>\S+) was put back together with "
       r"(?P<o>.+?) after the candidate build failed(?P<tried> after an automatic source fix did not make it pass)?"
       r"(?:: (?P<err>.+?))?(?P<again>; not proposed again in this run)?",
       lambda g: (f"IVAS가 패치 버전을 알려 주지 않아 저장소의 가장 새 릴리스로 올렸지만(버전 {g['t']}), 패치 버전 정보 없이 "
                  f"올린 다른 라이브러리({g['o']})와 함께 수정본 빌드가 실패해 모두 원래 버전으로 되돌렸습니다."
                  + (" 소스를 자동으로 고쳐 보았지만 빌드가 통과하지 않았습니다." if g.get("tried") else "")
                  + (f" 첫 오류: `{g['err']}`." if g.get("err") else "")
                  + (" 이 실행에서는 다시 올리지 않습니다." if g.get("again") else "")), "no_hint_broke"),
    _r("no_hint_taken_back",
       r"no patched version known \(IVAS gave none\); the newest release (?P<t>\S+) broke the candidate build and was "
       r"put back(?P<tried> after an automatic source fix did not make it pass)?(?:: (?P<err>.+?))?"
       r"(?P<again>; not proposed again in this run)?",
       lambda g: (f"IVAS가 패치 버전을 알려 주지 않아 저장소의 가장 새 릴리스로 올려 보았지만, 그 버전({g['t']})에서는 "
                  "수정본 빌드가 실패해 원래 버전으로 되돌렸습니다."
                  + (" 소스를 자동으로 고쳐 보았지만 빌드가 통과하지 않았습니다." if g.get("tried") else "")
                  + (f" 첫 오류: `{g['err']}`." if g.get("err") else "")
                  + (" 이 실행에서는 다시 올리지 않습니다." if g.get("again") else "")), "no_hint_broke"),
    _r("no_evidence", r"the repository gave no evidence for (?P<t>\S+)",
       lambda g: f"승인된 저장소에서 {g['t']} 버전을 확인하지 못했습니다.", "no_evidence"),
    _r("parent_pin_no_text",
       r"policy pins the (?P<kw>parent|BOM) (?P<mga>\S+) at (?P<pin>\S+), but its version text is not in the project poms",
       lambda g: (f"서버 정책이 {_kw(g['kw'])} {g['mga']}의 버전을 {g['pin']} 버전으로 지정했지만, 프로젝트 pom에 그 버전 "
                  "표기가 없습니다."), "parent_pin_no_text"),
    _r("parent_denied", r"the (?P<kw>parent|BOM) (?P<mga>\S+) matches policy\.deny",
       lambda g: f"서버 정책에서 {_kw(g['kw'])} {g['mga']}의 변경을 금지했습니다.", "parent_deny"),
    _r("root_entries_many",
       r"(?P<pom>the root pom\.xml|\S+) already has <dependencyManagement> entries for (?P<ga>\S+) \((?P<places>{A})\); "
       r"a second entry is never added",
       lambda g: (f"{_pomk(g['pom'])}의 dependencyManagement에 {g['ga']} 항목이 이미 여러 곳에 있습니다"
                  f"({_places(g['places'])}). 항목을 더 추가하지 않습니다."), "root_entry_exists"),
    _r("root_entry_mismatch",
       r"(?P<pom>the root pom\.xml|\S+) already has a <dependencyManagement> entry for (?P<ga>\S+) whose version \((?P<v>{A})\) "
       r"is not the resolved (?P<res>\S+) as plain text; a second entry is never added",
       lambda g: (f"{_pomk(g['pom'])}의 dependencyManagement에 {g['ga']} 항목이 이미 있습니다. 그 버전({_none(g['v'])})은 Maven이 "
                  f"사용하는 버전({g['res']})과 같은 일반 버전 표기가 아닙니다. 항목을 더 추가하지 않습니다."),
       "root_entry_exists"),
    _r("variant",
       r"(?P<kw>transitive dependency|managed version) (?P<ga>\S+) resolves as a non-jar type or with a classifier "
       r"\((?P<why>.+)\); a plain override entry would not govern it",
       lambda g: _variant_sentence(g["kw"], g["ga"], g["why"]), "variant"),
    _r("variant_key_not_plain",
       r"(?P<kw>transitive dependency|managed version) (?P<ga>\S+) resolves as (?P<key>.+), which cannot be written as "
       r"plain override coordinates",
       lambda g: (f"{_kw(g['kw'])} {g['ga']}의 형식이나 classifier({_vkey(g['key'])})는 dependencyManagement 항목에 그대로 "
                  "적을 수 있는 값이 아닙니다. 버전 지정으로는 조치할 수 없습니다."), "variant"),
    _r("override_key_not_plain",
       r"cannot place an override entry safely: (?:(?P<loc>\S+:\d+): )?override type / classifier "
       r"(?P<t>'[^']*'|\"[^\"]*\") / (?P<c>'[^']*'|\"[^\"]*\") is not plain coordinate text",
       lambda g: ((f"{loc_ko(g['loc'])}에 넣을 " if g.get("loc") else "")
                  + f"dependencyManagement 항목의 형식({g['t']})이나 classifier({g['c']})가 그대로 적을 수 있는 값이 "
                  "아니어서 버전 지정을 추가하지 않았습니다."), "cannot_place"),
    _r("override_dtd",
       r"cannot place an override entry safely: (?P<pom>the root pom|\S+) declares a DTD / entities; not edited",
       lambda g: (f"{'루트 pom.xml' if g['pom'] == 'the root pom' else g['pom']} 파일에 DTD나 엔티티 선언이 있어 수정하지 "
                  "않았습니다. dependencyManagement에 버전 지정을 추가하지 못했습니다."), "cannot_place"),
    _r("override_twice", r"cannot place an override entry safely: (?P<p>\S+): two override entries for (?P<k>\S+)",
       lambda g: f"{g['p']}에 {g['k']} 항목을 두 번 추가하게 되어 버전 지정을 추가하지 않았습니다.", "cannot_place"),
    _r("override_exists",
       r"cannot place an override entry safely: (?P<p>\S+): already has a <dependencyManagement> entry for (?P<k>\S+); "
       r"a second entry is never added",
       lambda g: f"{g['p']}의 dependencyManagement에 {g['k']} 항목이 이미 있어 더 추가하지 않았습니다.", "cannot_place"),
    _r("module_pom_unreadable_override",
       r"cannot place an override entry safely: the pom\.xml of module (?P<m>\S+) is not readable",
       lambda g: f"{g['m']} 모듈의 pom.xml을 읽을 수 없어 dependencyManagement에 버전 지정을 추가하지 못했습니다.",
       "cannot_place"),
    _r("place_not_project", r"cannot place an override entry safely: (?P<pom>\S+): the root element is not <project>",
       lambda g: f"{_PLACE} {g['pom']} 파일의 최상위 요소가 project가 아닙니다.", "cannot_place"),
    _r("place_two_sections",
       r"cannot place an override entry safely: (?P<pom>\S+): more than one <dependencyManagement> section",
       lambda g: f"{_PLACE} {g['pom']} 파일에 dependencyManagement 절이 둘 이상 있습니다.", "cannot_place"),
    _r("place_dependencies_count",
       r"cannot place an override entry safely: (?P<pom>\S+): <dependencyManagement> does not hold exactly one "
       r"<dependencies> section",
       lambda g: f"{_PLACE} {g['pom']} 파일의 dependencyManagement 안에 dependencies 절이 하나가 아닙니다.", "cannot_place"),
    _r("place_close_dependencies",
       r"cannot place an override entry safely: (?P<loc>\S+:\d+): the closing </dependencies> of <dependencyManagement> "
       r"is not on its own line",
       lambda g: f"{_PLACE} {loc_ko(g['loc'])}: dependencyManagement의 dependencies 닫는 태그가 한 줄에 따로 있지 않습니다.",
       "cannot_place"),
    _r("place_tag_line", r"cannot place an override entry safely: (?P<loc>\S+:\d+): <(?P<t>[\w.-]+)> does not start its own line",
       lambda g: f"{_PLACE} {loc_ko(g['loc'])}: {g['t']} 태그가 줄의 처음에서 시작하지 않습니다.", "cannot_place"),
    _r("place_close_project",
       r"cannot place an override entry safely: (?P<loc>\S+:\d+): the closing </project> is not on its own line",
       lambda g: f"{_PLACE} {loc_ko(g['loc'])}: project 닫는 태그가 한 줄에 따로 있지 않습니다.", "cannot_place"),
    _r("root_unreadable", r"cannot place an override entry safely: the root pom\.xml is not readable",
       lambda g: "루트 pom.xml을 읽을 수 없어 dependencyManagement에 버전 지정을 추가하지 못했습니다.", "root_unreadable"),
    # 최상위 pom이 없는 프로젝트에서 빌드 대상의 최상위 pom을 읽을 수 없는 경우다
    _r("target_unreadable", r"cannot place an override entry safely: the pom\.xml of build target (?P<t>\S+) is not readable",
       lambda g: f"빌드 대상 {g['t']}의 pom.xml을 읽을 수 없어 dependencyManagement에 버전 지정을 추가하지 못했습니다.",
       "target_unreadable"),
    _r("no_target_known",
       r"cannot place an override entry safely: the project has no pom\.xml at its top and its build targets are not known",
       lambda g: ("프로젝트 최상위에 pom.xml이 없고 빌드 대상도 알 수 없어 dependencyManagement에 버전 지정을 추가하지 "
                  "못했습니다."), "no_target_known"),
    # 내부 오류(apply.EditError)는 도구 내부 문장이라서 원문으로 둔다
    _r("cannot_place", r"cannot place an override entry safely: (?P<e>.+)",
       lambda g: f"dependencyManagement에 버전 지정을 추가할 위치를 정하지 못했습니다. {_raw(g['e'])}", "cannot_place"),
    _r("not_inheriting_root",
       r"module\(s\) (?P<mods>{A}) do not inherit from the root pom\.xml: an override entry there would not reach them",
       lambda g: (f"{g['mods']} 모듈은 프로젝트 최상위 pom.xml이 아니라 회사 부모 pom에서 설정을 물려받습니다. 최상위 "
                  "pom.xml에 버전을 지정해도 이 모듈에는 적용되지 않으므로, 모듈의 pom.xml에 조치된 버전을 지정해야 "
                  "합니다."), "not_inheriting_root"),
    # 최상위 pom이 없는 프로젝트에서는 빌드 대상의 최상위 pom 경로가 들어간다
    _r("not_inheriting_target",
       r"module\(s\) (?P<mods>{A}) do not inherit from (?P<pom>\S*pom\.xml): an override entry there would not reach them",
       lambda g: (f"{g['mods']} 모듈은 {g['pom']} 파일에서 설정을 물려받지 않습니다. 그 파일에 버전을 지정해도 이 모듈에는 "
                  "적용되지 않으므로, 모듈의 pom.xml에 조치된 버전을 지정해야 합니다."), "not_inheriting_target"),
    _r("declared_wins",
       r"(?P<ga>\S+) is declared with a version in (?P<places>{A}): a declared version wins over <dependencyManagement>, "
       r"so an override entry would not change it",
       lambda g: (f"{g['places']}에서 {g['ga']}의 버전을 직접 지정합니다. 직접 지정한 버전이 dependencyManagement보다 "
                  "우선하므로, dependencyManagement의 버전 지정으로는 바뀌지 않습니다."), "declared_wins"),
    _r("override_no_effect",
       r"the override entr(?:y|ies) in (?P<poms>{A}) did not change the resolved version of (?P<ga>\S+) \((?P<v>\S+) stays\): "
       r"a dependency declared with a version, here or in a parent, wins over <dependencyManagement>; "
       r"the entr(?:y was|ies were) removed again",
       lambda g: (f"{g['poms']}에 {g['ga']}의 버전 지정을 넣었지만 실제 버전이 바뀌지 않아({g['v']} 그대로) 다시 뺐습니다. "
                  "의존성 선언에 버전이 직접 적혀 있으면(이 pom이나 부모 pom) 버전 지정보다 그 값이 우선합니다. 그 선언의 "
                  "버전을 직접 올려야 합니다."), "override_no_effect"),
    _r("override_no_effect_earlier",
       r"the override entry for (?P<ga>\S+) → (?P<v>\S+) in (?P<pom>\S+) had no effect in an earlier round of this run; "
       r"not proposed again",
       lambda g: (f"{g['pom']}에 넣은 {g['ga']}의 {g['v']} 버전 지정은 이 실행의 앞 라운드에서 효과가 없었으므로 다시 제안하지 "
                  "않습니다."), "override_no_effect"),
    _r("inventory_incomplete_plan", r"inventory incomplete: nothing planned \((?P<n>.*)\)",
       lambda g: "의존성 목록을 다 읽지 못해 조치 계획을 세우지 않았습니다." + _why(g["n"])),
    _r("inventory_incomplete", r"inventory incomplete",
       lambda g: "의존성 목록을 다 읽지 못했습니다.", "inventory_incomplete"),
    _r("inventory_incomplete_msg", r"inventory incomplete: (?P<n>.+)",
       lambda g: "의존성 목록을 다 읽지 못했습니다." + _why(g["n"])),
    _r("inhouse_self", r"(?P<ga>\S+) is an in-house artifact: its owner publishes the fixed version",
       lambda g: f"{g['ga']} 라이브러리는 사내 라이브러리입니다. 조치된 버전은 그 라이브러리 담당자가 배포해야 합니다.", "inhouse_self"),
    _r("inhouse_via", r"brought in by the in-house artifact\(s\) (?P<gas>{A}): only their owner can change it",
       lambda g: f"사내 라이브러리({g['gas']})에서 가져오는 의존성입니다. 버전은 그 라이브러리 담당자만 변경할 수 있습니다.",
       "inhouse_via"),
    # 내부 이유(apply.EditError)는 도구 내부 문장이라서 원문으로 둔다
    _r("not_applied", r"proposal (?P<pid>\S+) not applied: (?P<why>.+)",
       lambda g: f"제안({g['pid']})을 적용하지 못했습니다. {_raw(g['why'])}", "not_applied"),
    # ---- planner: 제안 메모
    _r("prop_governs", r"property \$\{(?P<p>[^}]*)\} may govern other artifacts",
       lambda g: f"property ${{{g['p']}}}에서 다른 라이브러리의 버전도 지정할 수 있습니다."),
    _r("also_resolved_edit",
       r"also resolved in (?P<mods>{A}) through another origin; this edit may not govern them — "
       r"whatever stays at (?P<cur>\S+) is planned in the next round",
       lambda g: (f"{g['mods']} 모듈은 같은 라이브러리를 다른 경로로 가져옵니다. 이 모듈들에 {g['cur']} 버전이 남아 있으면 다음 "
                  "라운드에서 다시 조치합니다.")),
    _r("raises_parent",
       r"raises the (?P<kw>parent|BOM) (?P<mga>\S+) (?P<cur>\S+) → (?P<pin>\S+) \(server pin\) for (?P<gav>\S+); "
       r"the versions it manages may change too",
       lambda g: (f"{g['gav']} 취약점을 조치하려고 {_kw(g['kw'])} {g['mga']}의 버전을 {g['cur']}에서 {g['pin']} 버전으로 올립니다(서버 정책에 "
                  f"지정한 버전). 이 {_kw(g['kw'])}에서 버전을 지정하는 다른 라이브러리도 함께 바뀔 수 있습니다.")),
    _r("uses_existing", r"uses the existing <dependencyManagement> entry of (?P<pom>the root pom\.xml|\S+)",
       lambda g: f"{_pomk(g['pom'])}의 dependencyManagement에 이미 있는 항목의 버전을 수정합니다."),
    _r("override_transitive",
       r"adds a <dependencyManagement> entry (?P<gav>\S+) to (?P<pom>the root pom\.xml|\S+): pins the transitive dependency brought "
       r"by (?P<chain>{A}) \((?P<a>\S+) → (?P<b>\S+)\)",
       lambda g: (f"{_pomk(g['pom'])}의 dependencyManagement에 {g['gav']} 항목을 추가해 간접 의존성의 버전을 지정합니다"
                  f"({g['a']} → {g['b']}). 의존 경로: "
                  f"{'다른 의존성' if g['chain'] == 'another dependency' else g['chain']}.")),
    _r("override_managed",
       r"adds a <dependencyManagement> entry (?P<gav>\S+) to (?P<pom>the root pom\.xml|\S+): overrides the version managed by "
       r"(?P<mgr>{A}) \((?P<a>\S+) → (?P<b>\S+)\)",
       lambda g: (f"{_pomk(g['pom'])}의 dependencyManagement에 {g['gav']} 항목을 추가해, "
                  f"{'프로젝트 밖의 부모 pom 또는 BOM' if g['mgr'] == 'a parent / BOM outside the project' else g['mgr']}"
                  f"에서 지정한 버전 대신 사용합니다({g['a']} → {g['b']}).")),
    _r("override_warning",
       r"later upgrades of the parent / BOM / direct dependency will NOT move this version any more — "
       r"the owners must remove the override when the parent / BOM / direct dependency catches up",
       lambda g: ("이 항목을 추가하면 나중에 부모 pom, BOM, 직접 의존성의 버전을 올려도 이 버전은 바뀌지 않습니다. 부모 pom, "
                  "BOM, 직접 의존성이 이 버전 이상으로 올라가면 담당자가 이 항목을 삭제해야 합니다.")),
    _r("variant_note",
       r"the entry names (?P<what>{A}) like the resolved dependency: an entry without it would not govern that dependency",
       lambda g: (f"추가하는 항목에 해석된 의존성과 같은 값을 적습니다({_what_ko(g['what'])}). 이 값이 없는 항목은 그 "
                  "의존성에 적용되지 않습니다.")),
    _r("merge_covers", r"one (?P<w>override entry|edit) also covers (?P<others>{A}) \((?:same artifact|same version line)\)",
       lambda g: (f"추가하는 항목 하나로 {g['others']}도 함께 조치합니다(같은 라이브러리)." if g["w"] == "override entry"
                  else f"한 번의 수정으로 {g['others']}도 함께 조치합니다(같은 버전 표기).")),
    _r("merge_target", r"target (?P<v>\S+) chosen for (?P<ga>\S+) \(highest of the merged targets\)",
       lambda g: f"{g['ga']}의 목표 버전은 함께 조치하는 대상 가운데 가장 높은 {g['v']}입니다."),
    # ---- inventory: 사유
    _r("managed_by_direct", r"managed by (?P<f>\S+), which the project poms do not declare directly",
       lambda g: f"{g['f']}에서 버전을 지정합니다. 프로젝트 pom에는 직접 선언되어 있지 않습니다.", "external_manager"),
    _r("managed_by", r"managed by (?P<f>\S+)",
       lambda g: f"{g['f']}에서 버전을 지정합니다.", "external_manager"),
    _r("ambiguous", r"ambiguous provenance: version may come from (?P<w>{A})",
       lambda g: f"버전을 어디서 지정하는지 분명하지 않습니다. 후보: {_what(g['w'])}", "ambiguous"),
    _r("no_manager", r"no version declared in the project and no parent / BOM to manage it",
       lambda g: "프로젝트에 버전 선언이 없고, 버전을 지정하는 부모 pom 이나 BOM도 없습니다.", "no_manager"),
    _r("text_not_located", r"version text of (?P<ga>\S+) in (?P<pom>\S+) could not be located on one line",
       lambda g: f"{g['pom']}에서 {g['ga']}의 버전 표기를 한 줄로 찾지 못했습니다.", "text_not_located"),
    _r("declares_vs", r"(?P<pom>\S+) declares (?P<ga>\S+) (?P<v>\S+), Maven resolves (?P<res>\S+)",
       lambda g: f"{g['pom']}에는 {g['ga']}의 버전이 {g['v']} 버전으로 선언되어 있지만, Maven은 {g['res']} 버전을 사용합니다.",
       "declared_vs_resolved"),
    _r("prop_not_located", r"property (?P<p>\S+) in (?P<pom>\S+) could not be located on one line",
       lambda g: f"{g['pom']}에서 property {g['p']}의 위치를 한 줄로 찾지 못했습니다.", "text_not_located"),
    _r("prop_value_vs", r"property (?P<p>\S+) in (?P<pom>\S+) is (?P<v>\S+), Maven resolves (?P<res>\S+)",
       lambda g: f"{g['pom']}의 property {g['p']}에는 {g['v']} 값이 들어 있지만, Maven은 {g['res']} 버전을 사용합니다.",
       "declared_vs_resolved"),
    _r("prop_not_defined", r"version property (?P<n>{A}) is not defined in the project poms",
       lambda g: f"버전 property {g['n']}의 정의가 프로젝트 pom에 없습니다.", "external_property"),
    _r("builtin", r"version of (?P<ga>\S+) comes from the built-in property (?P<n>{A})",
       lambda g: f"{g['ga']}의 버전은 Maven 기본 property {g['n']}에서 정해집니다.", "builtin_expr"),
    _r("expression", r"version of (?P<ga>\S+) is the expression (?P<e>.+); manual review",
       lambda g: f"{g['ga']}의 버전은 식으로 지정되어 있습니다(식: {g['e']}). 직접 확인이 필요합니다.", "builtin_expr"),
    _r("also_resolved_inv", r"also resolved in (?P<mods>{A}) \((?P<d>[a-z_]+(?: by {A})?(?: via {A})?)\)",
       lambda g: f"{g['mods']} 모듈에서도 같은 버전을 사용합니다({_desc(g['d'])}).", "also_resolved"),
    _r("variant_paren", r"type/classifier variant \((?P<v>{A})\)",
       lambda g: f"jar가 아닌 형식이거나 classifier가 붙은 의존성으로도 사용됩니다({g['v']}).", "variant"),
    _r("variant_in", r"type/classifier variant in (?P<mods>{A})",
       lambda g: f"{g['mods']} 모듈에서는 jar가 아닌 형식이거나 classifier가 붙은 의존성으로 사용됩니다.", "variant"),
    _r("profile_only",
       r"(?P<ga>\S+) is declared in (?P<pom>\S+) only inside profile\(s\) (?P<ids>{A}), which are not active by default; "
       r"not changed automatically",
       lambda g: (f"{g['pom']}에서 {g['ga']}의 선언이 기본으로 켜지지 않는 프로필({g['ids']})에만 있습니다. Maven이 이 "
                  "선언을 쓰는지 알 수 없어 자동으로 수정하지 않습니다."), "profile_only"),
    _r("declared_twice",
       r"(?P<ga>\S+) is declared (?P<n>\d+) times in one <dependencies> block of (?P<pom>\S+); not changed automatically",
       lambda g: (f"{g['pom']}의 dependencies 한 곳에 {g['ga']} 선언이 {g['n']}번 있습니다. Maven은 그중 하나만 쓰므로 "
                  "자동으로 수정하지 않습니다."), "declared_twice"),
    _r("module_pom_unreadable", r"module (?P<m>\S+): pom not readable \((?P<e>{A})\)",
       lambda g: _unreadable(g["e"], f"{g['m']} 모듈의 pom을 읽을 수 없습니다"), "pom_unreadable"),
    _r("vendored_dep", r"file in the tree \(not a Maven dependency\); not changed automatically",
       lambda g: "프로젝트에 포함된 파일입니다(Maven 의존성이 아님). 자동으로 수정하지 않습니다.", "vendored"),
    _r("vendored_unresolved", r"file in the tree \(not resolved by Maven\); not changed automatically",
       lambda g: "프로젝트에 포함된 파일입니다(Maven이 사용하지 않음). 자동으로 수정하지 않습니다.", "vendored"),
    _r("file_component", r"file component in the tree; not changed automatically",
       lambda g: "프로젝트에 포함된 파일 컴포넌트입니다. 자동으로 수정하지 않습니다.", "vendored"),
    _r("kind_unsupported", r"finding kind (?P<k>{A}) is not supported by the remediation",
       lambda g: f"{g['k']} 종류의 검사 결과는 자동 조치 대상이 아닙니다.", "kind_unsupported"),
    _r("ident_not_ga", r"identifier '(?P<i>.*)' is not group:artifact",
       lambda g: f"식별자('{g['i']}')는 Maven 좌표(groupId:artifactId) 형식이 아닙니다.", "ident_not_ga"),
    _r("plugin",
       r"build plugin or plugin dependency(?: \(declared (?P<v>{A})\))?; plugin versions are declared, not resolved; "
       r"not changed automatically",
       lambda g: ("빌드 플러그인 또는 플러그인의 의존성입니다" + (f"(선언된 버전 {g['v']})" if g.get("v") else "")
                  + ". 플러그인 버전은 pom에 선언된 값만 확인할 수 있어 자동으로 수정하지 않습니다."), "plugin"),
    _r("ivas_not_resolved",
       r"IVAS reports (?P<ga>\S+) (?P<v>.+?), Maven does not resolve (?P<ga2>\S+) in any module"
       r"(?P<inc> \(resolution incomplete\))?",
       lambda g: (f"IVAS는 {g['ga']} {_none(g['v'])} 버전을 보고했지만, 어느 모듈에서도 Maven이 {g['ga2']} 라이브러리를 사용하지 "
                  "않습니다." + _inc(g.get("inc"))), "ivas_vs_maven"),
    _r("ivas_no_version",
       r"IVAS reports (?P<ga>\S+) without a version(?:; Maven resolves (?P<seen>{A}))?(?P<inc> \(resolution incomplete\))?",
       lambda g: (f"IVAS가 {g['ga']} 라이브러리를 버전 없이 보고했습니다."
                  + (f" Maven이 사용하는 버전: {g['seen']}." if g.get("seen") else "") + _inc(g.get("inc"))),
       "ivas_vs_maven"),
    _r("ivas_vs_maven", r"IVAS reports (?P<v>{A}), Maven resolves (?P<seen>{A})(?P<inc> \(resolution incomplete\))?",
       lambda g: f"IVAS는 {g['v']} 버전을 보고했지만, Maven은 {g['seen']} 버전을 사용합니다." + _inc(g.get("inc")),
       "ivas_vs_maven"),
    _r("cannot_read", r"cannot read (?P<p>\S+): (?P<e>{A})",
       lambda g: (f"{g['p']} 파일을 읽을 수 없습니다. {pom_why_ko(g['e'])}." if pom_why_ko(g["e"])
                  else f"{g['p']} 파일을 읽을 수 없습니다({g['e']}).")),
    _r("cannot_parse", r"cannot parse (?P<p>\S+): (?P<e>.+)",
       lambda g: f"{g['p']} 파일을 분석할 수 없습니다. {_raw(g['e'])}"),
    _r("target_no_pom", r"build target (?P<t>\S+): no pom\.xml", lambda g: f"빌드 대상 {g['t']}에 pom.xml이 없습니다."),
    _r("module_other_pom", r"(?P<pom>\S+): module '(?P<m>.*)' names a pom file other than pom\.xml — not read",
       lambda g: f"{g['pom']}의 모듈('{g['m']}')이 pom.xml이 아닌 파일을 가리켜 읽지 않았습니다."),
    _r("module_outside", r"(?P<pom>\S+): module '(?P<m>.*)' points outside the project — not read",
       lambda g: f"{g['pom']}의 모듈('{g['m']}')이 프로젝트 밖을 가리켜 읽지 않았습니다."),
    _r("module_no_pom", r"(?P<pom>\S+): module '(?P<m>.*)' has no pom\.xml",
       lambda g: f"{g['pom']}의 모듈 '{g['m']}'에 pom.xml이 없습니다."),
    _r("maven_incomplete_note", r"Maven resolution is incomplete", lambda g: "Maven 의존성 분석이 완전하지 않습니다."),
    # ---- maven: 의존성 분석 메모
    _r("no_root_pom", r"no readable root pom\.xml", lambda g: "읽을 수 있는 루트 pom.xml이 없습니다."),
    _r("no_target_pom", r"no readable pom\.xml in the build targets",
       lambda g: "빌드 대상에 읽을 수 있는 pom.xml이 없습니다."),
    _r("deptree_not_run", r"dependency:tree not run: (?P<e>.+)",
       lambda g: "dependency:tree를 실행하지 않았습니다." + _why(g["e"])),
    _r("deptree_failed", r"dependency:tree failed(?: for build target (?P<t>\S+))? \(see (?P<log>\S+)\)",
       lambda g: ((f"빌드 대상 {g['t']}의 " if g.get("t") else "") + "dependency:tree 실행에 실패했습니다. "
                  f"로그: {g['log']}")),
    _r("deptree_unreadable", r"dependency:tree output unreadable: (?P<e>\S+)",
       lambda g: f"dependency:tree 결과 파일을 읽을 수 없습니다({g['e']})."),
    _r("module_no_tree", r"module (?P<d>\S+) \((?P<ga>[^()\s]+)\): no dependency tree",
       lambda g: f"{g['d']} 모듈({g['ga']})의 의존성 트리가 없습니다."),
    _r("plugins_declared", r"plugin versions are declared in the poms, not resolved",
       lambda g: "플러그인 버전은 pom에 선언된 값만 확인합니다."),
    # ---- maven: 실행 환경 점검(readiness)
    _r("ready_mvnw", r"build\.mvn points at a Maven wrapper \(mvnw\); the server Maven installation is required",
       lambda g: "서버 설정의 Maven 실행 파일이 Maven wrapper(mvnw)로 되어 있습니다. 서버에 설치된 Maven을 지정해야 합니다."),
    _r("ready_mvnw_refused", r"build\.mvn points at a Maven wrapper \(mvnw\); refused",
       lambda g: "서버 설정의 Maven 실행 파일이 Maven wrapper(mvnw)로 되어 있어 실행하지 않았습니다."),
    _r("ready_no_maven", r"Maven not available \((?P<e>.*)\)",
       lambda g: f"서버에서 Maven을 실행할 수 없습니다. {_raw(g['e'])}"),
    _r("ready_no_jdk",
       r"JDK (?P<n>\d+) not found \(build\.java_home / JAVA_HOME has no release file and Maven did not report a Java "
       r"version\)",
       lambda g: f"서버에서 JDK {g['n']} 버전을 찾지 못했습니다. 서버 설정의 JAVA_HOME을 확인해야 합니다."),
    _r("ready_jdk_wrong", r"JDK (?P<n>\d+) required, found Java (?P<m>\S+)",
       lambda g: f"JDK {g['n']} 버전이 필요하지만 서버의 Java 버전은 {g['m']}입니다."),
    # ---- 조치만 하는 실행의 JDK(graph.BOTH_JDKS_FAILED, graph.JDK_GONE)
    _r("baseline_both_jdks", r"the baseline build failed on both JDKs \(Java (?P<a>\d+), then Java (?P<s>\d+)\)",
       lambda g: f"조치 전 빌드가 JDK(버전 {g['a']})와 JDK(버전 {g['s']}) 모두에서 실패했습니다."),
    _r("baseline_jdk_timeout",
       r"the baseline build with Java (?P<m>\d+) did not finish within (?P<n>[\d.]+) minutes?",
       lambda g: f"JDK(버전 {g['m']})로 한 조치 전 빌드가 제한 시간 {g['n']}분 안에 끝나지 않았습니다."),
    _r("baseline_jdk_failed_then_timeout",
       r"the baseline build failed on Java (?P<a>\d+), and the build on Java (?P<s>\d+) did not finish within "
       r"(?P<n>[\d.]+) minutes?",
       lambda g: (f"JDK(버전 {g['a']})로 한 조치 전 빌드는 실패했고, JDK(버전 {g['s']})로 다시 한 빌드는 제한 시간 "
                  f"{g['n']}분 안에 끝나지 않았습니다.")),
    _r("jdk_gone",
       r"the JDK this run builds with \(Java (?P<m>\d+)\) can no longer be used; the run does not go on with another "
       r"JDK \(the baseline and the candidates must be built with the same JDK\)",
       lambda g: (f"이 작업을 시작할 때 쓴 JDK(버전 {g['m']})를 서버에서 더 이상 쓸 수 없습니다. 조치 전 빌드와 "
                  "수정본은 같은 JDK로 빌드해야 해서 다른 JDK로 이어서 진행하지 않았습니다.")),
    _r("jdk_record_bad",
       r"the JDK this run builds with cannot be read from its saved state; the run does not go on with another JDK "
       r"\(the baseline and the candidates must be built with the same JDK\)",
       lambda g: ("이 작업이 빌드에 쓰던 JDK를 저장된 기록에서 읽을 수 없습니다. 조치 전 빌드와 수정본은 같은 JDK로 "
                  "빌드해야 해서 다른 JDK로 이어서 진행하지 않았습니다.")),
    _r("ready_unsafe_args",
       r"build\.extra_args contains argument\(s\) the remediation never passes to Maven: (?P<a>.+?) \(insecure TLS / "
       r"settings / pom overrides\) — the migration's builds use them, so the remediation would not build like the "
       r"migration; remove them from build\.extra_args \(put the repository certificate into the JDK trust store "
       r"instead\)",
       lambda g: (f"서버 설정의 Maven 추가 인자에 조치에서 사용하지 않는 인자가 있습니다: {g['a']}. 이 상태로는 이관 빌드와 "
                  "같은 조건으로 빌드할 수 없습니다. 서버 설정에서 이 인자를 제거하고, 저장소 인증서는 JDK 신뢰 저장소에 "
                  "등록해야 합니다.")),
    _r("ready_settings_unset", r"server settings\.xml not configured \(build\.settings_file\)",
       lambda g: "서버의 settings.xml이 설정되어 있지 않습니다."),
    _r("ready_settings_missing", r"server settings\.xml not found \((?P<p>.+)\)",
       lambda g: f"서버의 settings.xml을 찾을 수 없습니다({g['p']})."),
    _r("ready_settings_unreadable", r"server settings\.xml cannot be read \((?P<p>.+)\)",
       lambda g: f"서버의 settings.xml을 읽을 수 없습니다({g['p']})."),
    _r("ready_no_hosts",
       r"no approved repository host \(remediation\.allowed_repository_hosts is empty and the server settings\.xml "
       r"declares no mirror / repository\)",
       lambda g: ("승인된 저장소가 없습니다. 서버 설정에 승인 저장소가 없고, 서버의 settings.xml에도 mirror 나 "
                  "repository가 없습니다.")),
    _r("components_unbuilt", r"remediation components cannot be built \((?P<e>[^()]*)\)",
       lambda g: f"조치 구성 요소를 준비하지 못했습니다({g['e']})."),
    # ---- intake: 빌드 설정 점검 설명
    _r("boundary_symlink", r"symbolic link in the project", lambda g: "프로젝트 안의 심볼릭 링크입니다."),
    # 읽을 수 없는 pom: 실행 메시지(코드: 경로: 이유)와 점검 결과의 이유
    _r("boundary_refused_pom", r"unparsable_pom: (?P<p>[^\s:]+)(?:: (?P<e>{A}))?",
       lambda g: f"pom 파일을 읽을 수 없습니다. {g['p']}" + (f": {pom_why_ko(g['e']) or g['e']}." if g["e"] else ".")),
    # 빌드가 읽지 않아 막지 않은 pom(intake.UNREAD_POM_NOTE). 읽지 못한 이유 뒤에 붙는다
    _r("boundary_unread_pom",
       r"not read by the build: no build root reaches it as a module or as a parent, so it is ignored and left as it is",
       lambda g: ("빌드가 읽지 않는 pom입니다. 빌드 대상에서 모듈이나 부모로 닿지 않아 점검에서 빼고 파일은 그대로 "
                  "두었습니다.")),
    _r("pom_xml_syntax", r"(?P<w>not well-formed XML(?: \(line \d+\))?(?:: {A})?)", lambda g: f"{pom_why_ko(g['w'])}."),
    _r("pom_cannot_open", r"(?P<w>cannot be opened \([^;]+\))", lambda g: f"{pom_why_ko(g['w'])}."),
    _r("pom_encoding_unknown", r"(?P<w>character encoding unknown(?: \({A}\))?)", lambda g: f"{pom_why_ko(g['w'])}."),
    _r("boundary_settings", r"the server's settings\.xml is the only one used",
       lambda g: "프로젝트에 들어 있는 Maven 설정 파일은 사용하지 않고 서버의 설정으로 빌드했습니다."),
    _r("boundary_project_settings_ignored",
       r"names its own Maven settings \((?P<o>.+)\), not used: every build used the server's settings",
       lambda g: f"프로젝트에 들어 있는 Maven 설정({g['o']})은 사용하지 않고 서버의 설정으로 빌드했습니다."),
    _r("boundary_project_settings_used",
       r"names its own Maven settings \((?P<o>.+)\), read by Maven as its global settings together with the server's",
       lambda g: f"프로젝트에 들어 있는 Maven 설정({g['o']})을 Maven이 서버의 설정과 함께 전역 설정으로 읽었습니다."),
    _r("boundary_project_offline", r"also turns on offline mode \((?P<o>.+)\): Maven downloads nothing",
       lambda g: f"같은 파일에 오프라인 모드({g['o']})가 켜져 있어 Maven이 아무것도 내려받지 않습니다."),
    _r("boundary_mvn_carried",
       r"not used: the build did not read the project's \.mvn folder; carried over to the command line: (?P<o>.+)",
       lambda g: f"프로젝트의 .mvn 폴더는 빌드에 사용하지 않았습니다. 이 파일의 {g['o']} 옵션은 명령줄로 넘겨 빌드에 반영했습니다."),
    _r("boundary_mvn_not_used", r"not used: the build did not read the project's \.mvn folder",
       lambda g: "프로젝트의 .mvn 폴더는 빌드에 사용하지 않았습니다."),
    _r("boundary_wrapper", r"the server's Maven is used; the wrapper is never run",
       lambda g: "서버의 Maven을 사용하며 wrapper는 실행하지 않습니다."),
    _r("boundary_host", r"host (?P<h>\S+) not approved: (?P<u>\S+)",
       lambda g: f"승인되지 않은 저장소 호스트입니다: {g['h']} ({g['u']})"),
    _r("boundary_unresolved", r"unresolved property in url (?P<u>\S+)",
       lambda g: f"저장소 URL의 property를 해석하지 못했습니다: {g['u']}"),
    _r("boundary_non_https", r"non-https \((?P<s>[^()]*)\)",
       lambda g: f"https가 아닙니다({'프로토콜 없음' if g['s'] == 'no scheme' else g['s']})."),
    _r("boundary_no_url", r"no url", lambda g: "URL이 없습니다."),
    _r("boundary_bad_url", r"unparsable url", lambda g: "URL을 해석할 수 없습니다."),
    _r("boundary_repo_id", r"id=(?P<i>\S+)", lambda g: f"저장소 id {g['i']}."),
    # ---- apply.verify_resolution: 검증 메모
    _r("res_incomplete", r"resolution (?P<w>after|before) the change is incomplete: (?P<n>.+)",
       lambda g: f"변경 {'후' if g['w'] == 'after' else '전'} Maven 의존성 분석이 완전하지 않습니다." + _why(g["n"])),
    _r("still_resolves", r"(?P<ga>\S+) still resolves at (?P<v>\S+) \((?P<pid>[^()\s]+)\)",
       lambda g: f"{g['ga']}의 버전은 아직 {g['v']}입니다({g['pid']})."),
    _r("module_missing", r"module (?P<m>\S+) is missing from the resolution after the change \((?P<pid>[^()\s]+)\)",
       lambda g: f"변경 후 의존성 분석 결과에 {g['m']} 모듈이 없습니다({g['pid']})."),
    _r("resolves_at", r"(?P<ga>\S+) in module (?P<m>\S+) resolves at (?P<got>{A}), planned (?P<to>\S+) \((?P<pid>[^()\s]+)\)",
       lambda g: ((f"{g['m']} 모듈에서 {g['ga']} 라이브러리를 찾을 수 없습니다." if _none(g["got"]) == "없음"
                   else f"{g['m']} 모듈의 {g['ga']} 버전은 {g['got']}입니다.")
                  + f" 계획한 버전은 {g['to']} 입니다({g['pid']}).")),
    _r("info_outside_entry",
       r"info: (?P<ga>\S+) in module (?P<m>\S+) still resolves at (?P<v>\S+) — outside the modules the inserted entry in "
       r"(?P<pom>\S+) governs \((?P<pid>[^()\s]+)\); left for the next round",
       lambda g: (f"참고: {g['m']} 모듈의 {g['ga']} 버전은 아직 {g['v']}입니다. {g['pom']}에 넣은 버전 지정이 적용되지 않는 "
                  f"모듈이므로 다음 라운드에서 조치합니다({g['pid']}).")),
    _r("ineffective_not_removed",
       r"the ineffective override entr\(ies\) (?P<ids>{A}) were not removed and rebuilt: a stop was requested or the time "
       r"budget is used up",
       lambda g: (f"효과가 없는 버전 지정({g['ids']})을 빼고 다시 빌드하지 못했습니다. 중지 요청을 받았거나 쓸 수 있는 시간을 "
                  "다 썼습니다.")),
    _r("after_removing_ineffective", r"after removing the ineffective override entr\(ies\) (?P<ids>{A})",
       lambda g: f"효과가 없는 버전 지정({g['ids']})을 뺀 뒤에도 그렇습니다."),
    _r("rebuild_without_failed", r"the candidate without (?P<ids>.+?) could not be rebuilt: (?P<e>.+)",
       lambda g: f"효과가 없는 버전 지정({g['ids']})을 뺀 수정본을 만들지 못했습니다. {_raw(g['e'])}"),
    _r("info_not_governed",
       r"info: (?P<ga>\S+) in module (?P<m>\S+) still resolves at (?P<v>\S+) — not governed by the edited version text "
       r"\((?P<pid>[^()\s]+)\); left for the next round",
       lambda g: (f"참고: {g['m']} 모듈의 {g['ga']} 버전은 아직 {g['v']}입니다. 이번 수정이 적용되지 않는 모듈이므로 다음 "
                  f"라운드에서 조치합니다({g['pid']}).")),
    _r("changed",
       r"(?P<info>info: )?(?P<ga>\S+) in module (?P<m>\S+) changed (?P<was>{A}) → (?P<now>{A})"
       r"(?P<tail> \(transitive\)| \(moved with a property / parent / BOM change\)| without a proposal covering it)",
       lambda g: (("참고: " if g.get("info") else "")
                  + f"{g['m']} 모듈의 {g['ga']} 버전이 바뀌었습니다({_none(g['was'])} → {_none(g['now'])}"
                  + {" (transitive)": ", 간접 의존성).",
                     " (moved with a property / parent / BOM change)": ", property·부모 pom·BOM 변경에 따름).",
                     " without a proposal covering it": "). 이 변경에 해당하는 제안이 없습니다."}[g["tail"]])),
    _r("info_packages",
       r"info: (?P<art>\S+) still packages (?P<e>\S+) \((?P<w>{A})\) — its module is not governed by (?P<pid>\S+)",
       lambda g: f"참고: {g['art']}에 아직 {g['e']}({g['w']})가 들어 있습니다. 이 모듈은 {g['pid']}의 적용 범위가 아닙니다."),
    _r("packages", r"(?P<art>\S+) still packages (?P<e>\S+) \((?P<w>{A}), (?P<pid>[^,()\s]+)\)",
       lambda g: f"{g['art']}에 아직 {g['e']}({g['w']})가 들어 있습니다({g['pid']})."),
    # ---- apply.verify_text_only: 버전 표기만 바꿨는지 검사
    _r("edited_not_listed", r"edited file (?P<p>\S+) is not in the original file list",
       lambda g: f"수정한 파일({g['p']})이 원본 파일 목록에 없습니다."),
    _r("missing_original", r"(?P<p>\S+): missing in the original tree", lambda g: f"{g['p']}: 원본에 없는 파일입니다."),
    _r("missing_candidate", r"(?P<p>\S+): missing in the candidate", lambda g: f"{g['p']}: 수정본에 없는 파일입니다."),
    _r("unreadable", r"(?P<p>\S+): unreadable \((?P<e>\w+)\)", lambda g: f"{g['p']}: 읽을 수 없습니다({g['e']})."),
    _r("changed_unplanned", r"(?P<p>\S+): changed but no planned edit names it",
       lambda g: f"{g['p']}: 계획에 없는 파일이 변경되었습니다."),
    _r("edits_not_apply", r"(?P<p>\S+): planned edits do not apply to the original \((?P<e>.+)\)",
       lambda g: f"{g['p']}: 계획한 수정을 원본에 적용할 수 없습니다. {_raw(g['e'])}"),
    _r("differs_more",
       r"(?P<p>\S+): differs from the original by more than the planned version replacements(?P<o> and override entries)?",
       lambda g: (f"{g['p']}: 계획한 버전 표기 수정{'과 dependencyManagement 항목 추가' if g.get('o') else ''} 외에 원본과 "
                  "다른 부분이 있습니다.")),
    _r("override_not_one", r"(?P<p>\S+): the planned override entries are not in one top-level <dependencyManagement>",
       lambda g: f"{g['p']}: 계획한 dependencyManagement 항목이 최상위 dependencyManagement 한 곳에 모여 있지 않습니다."),
    _r("override_presence", r"(?P<p>\S+): <dependencyManagement> presence before / after does not match the planned override",
       lambda g: f"{g['p']}: 변경 전후의 dependencyManagement 유무가 계획과 맞지 않습니다."),
    _r("override_count",
       r"(?P<p>\S+): expected exactly one inserted <dependency> (?P<k>\S+), found (?P<n>\d+)",
       lambda g: f"{g['p']}: 추가한 {g['k']} 항목이 정확히 하나여야 하는데 {g['n']}개 있습니다."),
    _r("override_shape",
       r"(?P<p>\S+): inserted <dependency> (?P<k>\S+) is not exactly groupId / artifactId / version (?P<v>\S+)"
       r"(?: / type (?P<t>\S+))?(?: / classifier (?P<c>\S+))?",
       lambda g: (f"{g['p']}: 추가한 {g['k']} 항목의 내용이 계획(groupId, artifactId, version {g['v']}"
                  + (f", type {g['t']}" if g.get("t") else "") + (f", classifier {g['c']}" if g.get("c") else "")
                  + ")과 다릅니다.")),
    _r("override_extra",
       r"(?P<p>\S+): the inserted <dependencyManagement> holds more than the planned override entries",
       lambda g: f"{g['p']}: 추가한 dependencyManagement에 계획한 항목 외의 내용이 있습니다."),
    _r("structure_unparsable", r"(?P<p>\S+): XML could not be parsed for the structure check \((?P<e>\w+)\)",
       lambda g: f"{g['p']}: 구조를 비교하려고 XML을 읽었지만 읽지 못했습니다({g['e']})."),
    _r("structure_changed", r"(?P<p>\S+): XML element structure changed",
       lambda g: f"{g['p']}: XML 요소의 구조가 원본과 다릅니다."),
    _r("structure_text_between", r"(?P<p>\S+): text between elements changed after <(?P<t>[^<>\s]+)>",
       lambda g: f"{g['p']}: {g['t']} 요소 뒤의 요소 사이 내용이 원본과 다릅니다."),
    _r("structure_text_of",
       r"(?P<p>\S+): text of <(?P<t>[^<>\s]+)> changed \(only <version> / property values may change\)",
       lambda g: f"{g['p']}: {g['t']} 요소의 값이 원본과 다릅니다. 버전 표기와 property 값만 바꿀 수 있습니다."),
    _r("outside_differs", r"a file outside the project folder differs from the accepted tree",
       lambda g: "프로젝트 폴더 밖의 파일이 작업 사본과 다릅니다."),
    # ---- graph / chain / service: 상태 메시지
    _r("upload_unknown",
       r"the upload of scan '(?P<l>[^']+)' was sent but its result is unknown; check IVAS and confirm before resuming",
       lambda g: (f"검사 '{g['l']}'의 파일을 IVAS에 올렸지만 접수 여부를 확인하지 못했습니다. IVAS에서 확인한 뒤 확인 "
                  "결과를 선택해 주세요.")),
    _r("upload_unknown_e", r"the upload of scan '(?P<l>[^']+)' has an unknown result: (?P<e>.+)",
       lambda g: f"검사 '{g['l']}'의 IVAS 업로드 결과를 확인하지 못했습니다. {_raw(g['e'])}"),
    _r("stop_scan",
       r"stop requested during scan '(?P<l>[^']+)'; the remote IVAS analysis keeps running and resume continues "
       r"polling it without uploading again",
       lambda g: (f"검사 '{g['l']}' 중에 중지 요청을 받았습니다. IVAS 분석은 계속 진행됩니다. 이어서 진행하면 파일을 다시 "
                  "올리지 않고 같은 분석 결과를 조회합니다.")),
    _r("stop_before_scan", r"stop requested before scan '(?P<l>[^']+)' uploaded anything",
       lambda g: f"검사 '{g['l']}'의 파일을 올리기 전에 중지 요청을 받았습니다."),
    _r("stop_baseline", r"stop requested during the baseline build", lambda g: "조치 전 빌드 중에 중지 요청을 받았습니다."),
    _r("stop_round", r"stop requested during the round (?P<r>\d+) candidate build",
       lambda g: f"라운드 {g['r']} 수정본 빌드 중에 중지 요청을 받았습니다."),
    _r("stop_round_fix", r"stop requested during the round (?P<r>\d+) build fix",
       lambda g: f"라운드 {g['r']}의 빌드 오류 자동 수정 중에 중지 요청을 받았습니다."),
    _r("stop_node", r"stop requested before node (?P<n>\S+)",
       lambda g: f"'{g['n']}' 단계를 시작하기 전에 중지 요청을 받았습니다."),
    _r("zip_changed_intake", r"the original ZIP no longer has the sha256 recorded at intake",
       lambda g: "원본 ZIP의 sha256이 접수할 때 기록한 값과 다릅니다."),
    _r("ivas_bytes_differ", r"IVAS analysed bytes whose sha256 differs from the original ZIP",
       lambda g: "IVAS가 분석한 파일의 sha256이 원본 ZIP과 다릅니다."),
    _r("ivas_scanned_orig", r"IVAS scanned a ZIP whose sha256 differs from the original",
       lambda g: "IVAS가 검사한 ZIP의 sha256이 원본 ZIP과 다릅니다."),
    _r("ivas_scanned_delivery", r"IVAS scanned a ZIP whose sha256 differs from the delivery ZIP",
       lambda g: "IVAS가 검사한 ZIP의 sha256이 결과 ZIP과 다릅니다."),
    # 업로드에서 빌드 산출물을 빼고 만든 검사용 ZIP(original/scan-source.zip)을 올린 경우
    _r("ivas_bytes_differ_source", r"IVAS analysed bytes whose sha256 differs from the scan source ZIP",
       lambda g: "IVAS가 분석한 파일의 sha256이 검사용 ZIP과 다릅니다."),
    _r("ivas_scanned_source", r"IVAS scanned a ZIP whose sha256 differs from the scan source ZIP",
       lambda g: "IVAS가 검사한 ZIP의 sha256이 검사용 ZIP과 다릅니다."),
    _r("scan_source_changed",
       r"the scan source ZIP \(original/scan-source\.zip\) could not be made again with the sha256 recorded in the state",
       lambda g: "검사용 ZIP(original/scan-source.zip)을 처음 검사한 것과 같은 바이트로 다시 만들 수 없습니다."),
    _r("delivery_not_written",
       r"the result ZIP of round (?P<r>\d+) could not be written \((?P<t>[A-Za-z_][\w.]*): (?P<e>.*)\); "
       r"(?:delivery/result\.zip is still the result ZIP of round (?P<k>\d+)"
       r"|(?P<none>no result ZIP exists; the original is preserved as original/source\.zip))",
       lambda g: (f"라운드 {g['r']}의 결과 ZIP을 쓰지 못했습니다({g['t']})."
                  + (" 결과 ZIP은 없고, 원본은 original/source.zip에 그대로 보관합니다." if g.get("none") else
                     " 결과 ZIP은 바꾼 것이 없는 이전 결과 그대로입니다." if g.get("k") == "0" else
                     f" 결과 ZIP은 라운드 {g.get('k')}의 결과 그대로입니다.")
                  + (f" {_raw(g['e'])}" if g.get("e") else ""))),
    _r("delivery_record_not_written",
       r"delivery/result\.zip is now the result ZIP of round (?P<r>\d+), but (?P<what>.+?) could not be written "
       r"\((?P<t>[A-Za-z_][\w.]*): (?P<e>.*)\); the record is completed the next time this run is opened",
       lambda g: (("결과 ZIP은 이제 바꾼 것이 없는 결과입니다." if g["r"] == "0" else
                   f"결과 ZIP은 이제 라운드 {g['r']}의 결과입니다.")
                  + f" 다만 기록 파일({g['what'].replace(' and ', ', ')})을 쓰지 못했습니다({g['t']}). 이 실행을 다음에 열 때 "
                  "기록을 마저 맞춥니다." + (f" {_raw(g['e'])}" if g.get("e") else ""))),
    _r("scan_incomplete", r"(?P<w>baseline|final) scan incomplete: (?P<r>.+)",
       lambda g: f"{'조치 전' if g['w'] == 'baseline' else '조치 후'} 검사가 끝나지 않았습니다(사유: {_scan_reasons(g['r'])})."),
    _r("maven_incomplete", r"Maven resolution incomplete: (?P<n>.*)",
       lambda g: "Maven 의존성 분석이 완전하지 않습니다." + _why(g["n"])),
    _r("scan_missing", r"the scan this round plans from is missing or incomplete",
       lambda g: "이번 라운드의 계획에 쓸 검사 결과가 없거나 검사가 끝나지 않았습니다."),
    _r("claim_held", r"another process is already working on this run(?:: (?:pid (?P<pid>\S+) on host (?P<host>\S+) "
       r"since (?P<since>\S+)(?: \(attempt (?P<a>[^()]+)\))?|an unknown process))?",
       lambda g: "다른 프로세스가 이미 이 실행을 진행하고 있습니다"
                 + (f"(pid {g['pid']}, 호스트 {g['host']}, 시작 {g['since']}"
                    + (f", 시도 {g['a']}" if g.get("a") else "") + ")" if g.get("pid") else "") + "."),
    _r("candidate_not_vouched", r"the round (?P<r>\d+) candidate was not delivered: the files on disk are not the complete "
       r"change set this state records",
       lambda g: f"라운드 {g['r']}의 수정본은 상태에 기록된 변경을 모두 담은 트리라는 표시가 없어 결과 ZIP으로 내보내지 "
                 "않았습니다."),
    _r("candidate_not_restored",
       r"the round (?P<r>\d+) candidate could not be put back to its expected state after the build \((?P<n>\d+) "
       r"path\(s\), first: (?P<p>.+?): (?P<t>[A-Za-z_][\w.]*)\); nothing of this round was delivered",
       lambda g: f"라운드 {g['r']}의 수정본을 빌드 뒤 원래 상태로 되돌리지 못해 이 라운드의 결과는 전달하지 "
                 f"않았습니다({g['n']}개 경로, 첫 번째: {g['p']})."),
    _r("failed_included",
       r"delivery/result\.zip contains the round (?P<r>\d+) change set whose candidate build FAILED "
       r"\(proposals: (?P<ids>.*?); build log (?P<log>\S+)\); it was not rescanned; the original is preserved as "
       r"original/source\.zip(?:; the verified delivery of an earlier round is kept as (?P<kept>\S+)"
       r"|; the scanned delivery of an earlier round \(its build was not confirmed\) is kept as (?P<scanned>\S+))?",
       lambda g: (f"결과 ZIP에는 수정본 빌드에 실패한 라운드 {g['r']}의 변경이 들어 있습니다(제안 "
                  f"{g['ids']}, 빌드 로그 {g['log']}). 이 ZIP은 재검사하지 않았습니다. 원본은 original/source.zip에 "
                  "그대로 보관합니다."
                  + (f" 이전 라운드에서 검증한 결과 ZIP은 {g['kept']}에 있습니다." if g.get("kept") else "")
                  + (f" 이전 라운드에서 재검사한 결과 ZIP(빌드로는 확인하지 못함)은 {g['scanned']}에 있습니다."
                     if g.get("scanned") else ""))),
    _r("discarded",
       r"round (?P<r>\d+) candidate discarded; delivery/result\.zip is the verified state of round (?P<k>\d+), "
       r"without the failed change",
       lambda g: (f"라운드 {g['r']}의 수정본은 버렸습니다. 결과 ZIP은 라운드 {g['k']}에서 검증한 "
                  "상태이며, 실패한 변경은 들어 있지 않습니다.")),
    _r("delivery_missing", r"the delivery ZIP is missing", lambda g: "결과 ZIP이 없습니다."),
    _r("delivery_changed", r"the delivery ZIP changed after it was frozen",
       lambda g: "결과 ZIP이 확정된 뒤에 변경되었습니다."),
    _r("chain_budget",
       r"the chained remediation used its time budget of (?P<m>[\d.]+) minute\(s\) in this pod; resume continues from "
       r"the stopped node(?P<poll> \(the remote IVAS analysis keeps running and is polled again without a new upload\))?",
       lambda g: (f"이관에 이어 실행한 조치가 쓸 수 있는 시간({g['m']}분)을 다 썼습니다. 이어서 진행하면 "
                  "멈춘 단계부터 다시 시작합니다."
                  + (" IVAS 분석은 계속 진행되며, 파일을 다시 올리지 않고 같은 분석 결과를 조회합니다."
                     if g.get("poll") else ""))),
    _r("baseline_differs",
       r"the migration's final build passed on this same tree, but the remediation's baseline build failed(?P<where>.*?) "
       r"with the same Maven command base, settings\.xml and local repository \(only IVAS_\* / LLM_\* variables are "
       r"removed from its environment\) — compare remediation/baseline/build\.log with the migration's final build log "
       r"\(logs/\*-build-verify\*\.log\); the remediation builds a copy \(remediation/baseline/tree\) without (?P<left>.+)",
       lambda g: (f"이관의 최종 빌드는 같은 소스로 성공했지만, 조치 전 빌드는 실패했습니다{_where(g['where'])}. Maven 명령, "
                  "settings.xml, 로컬 저장소는 같고, 환경 변수에서 IVAS_*, LLM_* 만 제외했습니다. "
                  "remediation/baseline/build.log 파일과 이관의 최종 빌드 로그(logs/*-build-verify*.log)를 비교해 주세요. "
                  f"조치는 다음을 제외한 사본(remediation/baseline/tree)에서 빌드합니다: {_left(g['left'])}.")),
    _r("baseline_tolerated",
       r"the project did not build before the remediation either(?: \((?P<n>\d+) error\(s\) in baseline/build\.log\))?; "
       r"(?:(?P<none>no version was changed(?:, so there was nothing for a build to confirm)?)"
       r"|(?P<built>the changed versions were built and scanned again)|the changed "
       r"versions were scanned again, but no build confirmed them: the candidate build stopped at the same errors as "
       r"the baseline build \((?P<c>\d+) error\(s\), none new\))",
       lambda g: ("이 프로젝트는 조치 전에도 빌드되지 않았지만, 바꾼 라이브러리 버전이 없어 빌드로 확인할 것은 없습니다."
                  if g.get("none") else
                  "이 프로젝트는 조치 전에도 빌드되지 않았습니다"
                  + (f"(빌드 오류 {g['n']}건)." if g.get("n") else ".")
                  + (" 라이브러리 버전을 바꾸고 빌드한 뒤 다시 검사했습니다." if g.get("built") else
                     " 라이브러리 버전을 바꾸고 다시 검사했지만, 바꾼 버전은 빌드로 확인하지 못했습니다. 버전을 바꾼 뒤에도 "
                     f"빌드는 조치 전과 같은 오류에서 멈췄습니다(오류 {g['c']}건, 새로 생긴 오류 없음)."))),
    _r("candidate_new_errors",
       r"the candidate build failed with (?P<n>\d+) error\(s\) the baseline build did not have: (?P<list>.+)",
       lambda g: (f"버전을 바꾼 뒤 조치 전 빌드에는 없던 오류가 {g['n']}건 생겼습니다. {_raw(g['list'])}")),
    _r("candidate_differs",
       r"the candidate build failed differently from the baseline build: (?P<why>.+)",
       lambda g: f"버전을 바꾼 뒤의 빌드가 조치 전 빌드와 다르게 실패했습니다. {_build_why(g['why'])}"),
    _r("restarted",
       r"the server restarted while this remediation was (?P<s>\S+); nothing is re-sent automatically — check the state "
       r"and resume it explicitly",
       lambda g: (f"조치가 {_state(g['s'])} 상태일 때 서버가 다시 시작되었습니다. 자동으로 다시 실행하지 않습니다. 상태를 확인한 뒤 "
                  "직접 이어서 진행해 주세요.")),
    _r("shutdown",
       r"the server shut down while this remediation was running; nothing is re-sent automatically — resume it explicitly",
       lambda g: "조치를 실행하는 중에 서버가 종료되었습니다. 자동으로 다시 실행하지 않습니다. 직접 이어서 진행해 주세요."),
    _r("stale_run",
       r"the migration run has ended while this remediation was (?P<s>\S+) \(its build pod is gone\); nothing is re-sent "
       r"automatically",
       lambda g: f"이관 실행이 끝나면서 조치가 {_state(g['s'])} 상태로 남았습니다. 자동으로 다시 실행하지 않습니다."),
    # ---- graph: 수정본 빌드가 실패한 뒤 빌드 오류 자동 수정이 고치지 못한 이유(상태 메시지 뒤에 " | "로 붙는다)
    _r("auto_fix_left", r"automatic build fix: (?P<r>not fixed: \d+ error\(s\) left)", lambda g: fix_failed_ko(g["r"])),
    _r("auto_fix_llm", r"automatic build fix: (?P<r>llm unavailable(?:: .+)?)", lambda g: fix_failed_ko(g["r"])),
    _r("auto_fix_stop", r"automatic build fix: (?P<r>stop requested)", lambda g: fix_failed_ko(g["r"])),
    _r("auto_fix_time", r"automatic build fix: (?P<r>time budget used up)", lambda g: fix_failed_ko(g["r"])),
    _r("auto_fix_rejected", r"automatic build fix: (?P<r>rejected: .+)", lambda g: fix_failed_ko(g["r"])),
    _r("auto_fix_confirm", r"automatic build fix: (?P<r>error: confirming build failed)", lambda g: fix_failed_ko(g["r"])),
    _r("auto_fix_discarded", r"automatic build fix: (?P<r>discarded: the candidate was remade)",
       lambda g: fix_failed_ko(g["r"])),
    _r("auto_fix_unusable", r"automatic build fix: (?P<r>discarded: the stored fix is not usable)",
       lambda g: fix_failed_ko(g["r"])),
    _r("auto_fix_interrupted",
       r"automatic build fix: (?P<r>interrupted: the run ended during the loop(?: \(usage unknown\))?)",
       lambda g: fix_failed_ko(g["r"])),
    _r("auto_fix_error", r"automatic build fix: (?P<r>error: .+)", lambda g: fix_failed_ko(g["r"])),
    _r("auto_fix_other", r"automatic build fix: (?P<r>.+)", lambda g: fix_failed_ko(g["r"])),
    # 루프는 시작했지만 시도가 하나도 없을 때(attempts가 0) 붙는 문장이다
    _r("auto_fix_no_attempt", r"automatic build fix made no attempt: (?P<r>.+)", lambda g: fix_no_attempt_ko(g["r"])),
    # 수정 루프를 시작하지 않았을 때(attempted가 false) 붙는 문장이다
    _r("auto_fix_not_started_stop", r"automatic build fix not started: (?P<r>stop requested)",
       lambda g: fix_not_started_ko(g["r"])),
    _r("auto_fix_not_started_time", r"automatic build fix not started: (?P<r>time budget used up)",
       lambda g: fix_not_started_ko(g["r"])),
    _r("auto_fix_not_started", r"automatic build fix not started: (?P<r>.+)", lambda g: fix_not_started_ko(g["r"])),
    # ---- intake: 업로드한 ZIP에서 뺀 빌드 산출물
    _r("build_output_left_out",
       r"build output left out: (?P<n>\d+) file\(s\) under (?P<f>{A})(?: \+(?P<k>\d+) more)?",
       lambda g: (f"업로드한 ZIP의 빌드 산출물 {g['n']}개({_folders(g['f'], g['k'])})는 검사와 결과 ZIP에서 "
                  "제외했습니다. 원본 ZIP에는 그대로 있습니다.")),
    # ---- report: 상세 목록을 읽지 않는 요약 범주의 항목
    _r("unhandled_categories",
       r"IVAS also reports items in categories this tool neither reads nor changes: (?P<items>.+)\. They are not in "
       r"the lists of this report; check them in IVAS\.",
       lambda g: (f"IVAS 검사 결과에는 이 도구가 다루지 않는 범주의 항목도 있습니다: {_unhandled_items(g['items'])}. "
                  "이 보고서의 목록에는 없으니 IVAS 화면에서 확인해 주세요.")),
    _r("cannot_start", r"cannot start: (?P<e>.+)", lambda g: f"조치를 시작하지 못했습니다. {_raw(g['e'])}"),
    _r("report_not_written", r"report not written: (?P<e>.+)",
       lambda g: f"조치 결과 보고서를 쓰지 못했습니다. {_raw(g['e'])}"),
]


# 테스트와 보고서 점검에 쓴다.
# 규칙마다 영어 원문에서 변수가 없는 고정 구절을 뽑는다. 번역되지 않은 원문이 보고서에 남았는지 찾을 때 쓴다
def _literal_runs(pattern: str) -> list[str]:
    """정규식의 맨 바깥 단계에서 이어진 문자(LITERAL) 덩어리들을 목록으로 반환한다."""
    try:
        from re import _parser as sre_parse  # type: ignore[attr-defined]
    except ImportError:  # pragma: no cover - Python < 3.11
        import sre_parse  # type: ignore[no-redef]
    runs, cur = [], ""
    for op, arg in sre_parse.parse(pattern):
        if str(op) == "LITERAL":
            cur += chr(arg)
        else:
            if cur:
                runs.append(cur)
            cur = ""
    if cur:
        runs.append(cur)
    return runs


KEY_PHRASES: dict[str, str] = {}
for _rule in RULES:
    _best = max(_literal_runs(_rule.rx.pattern), key=len, default="").strip()
    if len(_best) >= 16:
        KEY_PHRASES[_rule.key] = _best


def _match(text: str) -> tuple[_Rule, str] | None:
    for rule in RULES:
        m = rule.rx.fullmatch(text)
        if m:
            g = {k: (v if v is not None else "") for k, v in m.groupdict().items()}
            return rule, rule.ko(g)
    return None


def _pieces(text: str) -> list[tuple[str, _Rule | None, str]]:
    """문장을 "; "로 나누고, 조각들을 가장 긴 것부터 규칙에 맞춘다.
    (원문 조각, 맞은 규칙 또는 None, 한국어 또는 원문) 목록을 반환한다."""
    parts = text.split("; ")
    out: list[tuple[str, _Rule | None, str]] = []
    i = 0
    while i < len(parts):
        for j in range(len(parts), i, -1):
            cand = "; ".join(parts[i:j])
            got = _match(cand)
            if got is not None:
                out.append((cand, got[0], got[1]))
                i = j
                break
        else:
            out.append((parts[i], None, parts[i]))
            i += 1
    return out


def _join(pieces: list[tuple[str, _Rule | None, str]]) -> str:
    s = ""
    prev: tuple[str, _Rule | None, str] | None = None
    for p in pieces:
        if prev is None:
            s = p[2]
        else:
            # 번역한 문장 사이는 공백으로, 원문이 남은 곳은 원래 구분자로 잇는다
            s += (" " if prev[1] is not None and p[1] is not None else "; ") + p[2]
        prev = p
    return s


def ko_text(text: Any) -> Any:
    """조치 코드가 만든 영어 문장을 한국어로 바꾼다.
    " | "와 "; "로 이어진 문장은 조각마다 바꾸고 규칙에 없는 조각은 그대로 둔다.
    문자열이 아니거나 빈 값이면 그대로 반환한다.

    Within a " | " part, `_pieces` tries the longest "; "-joined run first, so a rule that spans "; " wins."""
    if not isinstance(text, str) or not text:
        return text
    return " | ".join(_join(_pieces(part)) for part in text.split(" | "))


def ko_display(text: Any) -> str:
    """보고서에 보여 줄 한국어 문장을 만든다.
    ``ko_text``처럼 조각마다 바꾸고, 규칙에 없는 조각은 "원문: `…`"으로 감싸서 뒤에 붙인다.
    빈 값이면 빈 문자열을 반환한다.

    All unknown pieces are joined into ONE "원문: `…`" at the end (cut to 500 characters by `_raw`)."""
    ko, raw = split_known(text)
    out = " ".join(ko)
    if raw:
        out = (out + " " if out else "") + _raw("; ".join(raw))
    return out


def split_known(text: Any) -> tuple[list[str], list[str]]:
    """문장을 " | "와 "; "로 나눈다. (규칙에 있는 조각의 한국어 목록, 규칙에 없는 조각의 원문 목록)을 반환한다."""
    ko: list[str] = []
    raw: list[str] = []
    if not isinstance(text, str):
        return ko, raw
    for part in text.split(" | "):
        for cand, rule, k in _pieces(part):
            if rule is not None:
                ko.append(k)
            elif cand.strip():
                raw.append(cand.strip())
    return ko, raw


def rule_keys(text: Any) -> list[str]:
    """문장의 각 조각에 맞은 규칙 키를 순서대로 반환한다. 규칙에 없는 조각은 뺀다."""
    if not isinstance(text, str) or not text:
        return []
    return [r.key for part in text.split(" | ") for _c, r, _k in _pieces(part) if r is not None]


@dataclass(frozen=True)
class IvasMismatch:
    """IVAS가 보고한 버전을 Maven 빌드에서 찾지 못했다는 문장 하나를 읽은 결과를 담는 클래스.
    ``kind``는 version(다른 버전), no_version(버전 없이 보고), absent(Maven이 쓰지 않음) 가운데 하나다."""
    kind: str
    reported: str
    resolved: tuple[str, ...]
    incomplete: bool


# ivas_vs_maven 묶음의 규칙 키별 종류
_MISMATCH_KINDS = {"ivas_vs_maven": "version", "ivas_no_version": "no_version", "ivas_not_resolved": "absent"}


def ivas_mismatch(detail: Any) -> IvasMismatch | None:
    """설명이 ivas_vs_maven 묶음의 문장 하나뿐이면 그 내용을 반환한다. 다른 문장이 섞였거나 모르는 문장이면 None이다.

    Uses the same `_pieces` / rule patterns as the translation: the whole text must be ONE piece matched by one of
    the three rules (sentence B holds "; " itself, so `_pieces` is what keeps it whole)."""
    if not isinstance(detail, str) or not detail or " | " in detail:
        return None
    pieces = _pieces(detail)
    if len(pieces) != 1 or pieces[0][1] is None or pieces[0][1].key not in _MISMATCH_KINDS:
        return None
    rule = pieces[0][1]
    m = rule.rx.fullmatch(detail)
    if m is None:
        return None
    g = {k: (v or "") for k, v in m.groupdict().items()}
    kind = _MISMATCH_KINDS[rule.key]
    seen = tuple(v.strip() for v in g.get("seen", "").split(", ") if v.strip())
    reported = "" if kind == "no_version" else g.get("v", "").strip()
    if any(re.search(r"\s", v) for v in (reported, *seen)):
        # 버전에는 공백이 없다. 규칙 패턴이 뒤에 붙은 다른 말까지 잡은 경우라 읽지 않는다
        return None
    return IvasMismatch(kind=kind, reported=reported, resolved=seen, incomplete=bool(g.get("inc")))


def detail_group(text: str) -> tuple[str, str]:
    """조치하지 못한 항목의 설명 한 줄을 (묶음 키, 묶음 설명)으로 바꾼다.
    모든 조각이 묶음이 있는 규칙에 맞으면 키는 묶음 이름을 "+"로 이은 것이다. 설명은 ``GROUPS``의 문장이다.
    하나라도 모르는 조각이 있으면 원문이 키가 되고 설명은 ``ko_display(원문)``이다."""
    text = str(text or "")
    if not text:
        return "", ""
    pieces = _pieces(text)
    if all(r is not None and r.group for _c, r, _k in pieces):
        keys = list(dict.fromkeys(r.group for _c, r, _k in pieces if r is not None))
        return "+".join(keys), " ".join(GROUPS[k].text for k in keys)
    return text, ko_display(text)


def group_meta(key: str) -> tuple[str, bool]:
    """묶음 키의 (짧은 제목, 메모 칸이 필요한지)를 반환한다.
    ``GROUPS``에 없는 이름이 하나라도 섞인 키면 ("", False)를 반환한다."""
    keys = [k for k in (key or "").split("+") if k in GROUPS]
    if not keys or len(keys) != len((key or "").split("+")):
        return "", False
    return " · ".join(GROUPS[k].title for k in keys), any(GROUPS[k].memo for k in keys)


def variant_label(detail: str) -> str:
    """설명에 들어 있는 jar가 아닌 형식이나 classifier 표시를 꺼낸다. 예: "linux-x86_64", "test-jar, tests".
    없으면 빈 문자열을 반환한다. 보고서는 이 값을 좌표 옆에 쓴다."""
    found: list[str] = []
    text = str(detail or "")
    keys = re.findall(r"type/classifier variant \(([^()]*)\)", text)
    keys += re.findall(r"resolves as (.+?), which cannot be written as plain override coordinates", text)
    for v in keys:
        for one in v.split(","):
            typ, _sep, cls = one.strip().partition("/")
            if typ in ("", "jar") and not cls:
                continue                     # 일반 jar("jar/")는 변종이 아니므로 표시하지 않는다
            text = cls if typ == "jar" and cls else (f"{typ}, {cls}" if cls else typ)
            if text and text not in found:
                found.append(text)
    return ", ".join(found)


def row_memo(detail: str) -> str:
    """표의 내용 칸에 쓸 한국어 설명을 만든다.
    변종 정보는 ``variant_label``로 좌표 옆에 따로 쓰므로 빼고 나머지 조각만 남긴다."""
    text = str(detail or "")
    if not text:
        return ""
    out: list[str] = []
    raw: list[str] = []
    for part in text.split(" | "):
        for cand, rule, k in _pieces(part):
            if rule is None:
                if cand.strip():
                    raw.append(cand.strip())
            elif rule.key == "variant":
                m = rule.rx.fullmatch(cand)
                others = _variant_parts(m["why"])[1] if m else []
                out += [ko_display(o) for o in others]
            elif rule.key not in ("variant_paren", "variant_in", "variant_key_not_plain"):
                out.append(k)
    s = " ".join(x for x in out if x)
    if raw:
        s = (s + " " if s else "") + _raw("; ".join(raw))
    return s


def inhouse_gas(detail: str) -> list[str]:
    """사내 아티팩트 설명 문장에서 g:a 목록을 읽어 반환한다. 사내 아티팩트 설명이 아니면 빈 목록을 반환한다.
    ``Residual.inhouse`` 필드가 없는 이전 상태 파일을 읽을 때 쓴다."""
    for _c, r, _k in _pieces(str(detail or "")):
        if r is None:
            continue
        m = r.rx.fullmatch(_c)
        if r.key == "inhouse_self" and m:
            return [m["ga"]]
        if r.key == "inhouse_via" and m:
            return [x.strip() for x in m["gas"].split(",") if x.strip()]
    return []


__all__ = ["SEVERITY_LEVELS", "SEVERITY_NONE_KO", "severity_of", "severity_thresholds", "BOUNDARY_KO", "COUNT_KO",
           "DECISION_KO", "FINDING_KIND_KO", "GROUPS", "INHOUSE_GROUP_KO", "KEY_PHRASES", "KIND_KO", "ORIGIN_ALL_KO", "ORIGIN_KO", "REASON_KO",
           "RISK_KO", "RULES", "SCAN_REASON_KO", "detail_group", "evidence_ko", "fix_failed_ko", "fix_no_attempt_ko", "fix_not_started_ko",
           "fix_not_started_reason_ko", "fix_reason_ko", "group_meta", "inhouse_gas", "ko_display",
           "ko_text", "label", "loc_ko", "row_memo", "rule_keys", "split_known", "variant_label"]
