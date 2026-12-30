"""report.md의 영어 문장을 한국어로 바꾸는 모듈(``report.language: en | ko``).
번역 표와 번역 함수 ``tr``, ``tr_line``을 둔다.

`markdown.py` and `guide_ko.py` translate with `tr` and `tr_line` while they render report.md; report.json
stays English. The web page translates abort reasons with `tr_line` too. `tr` looks a translation up by its
English source text and returns the English when there is none. `tr_line` matches a whole stored English
line against the `PATTERNS` regular expressions. The keys are the English source: a changed English sentence
needs the same change in its key or pattern here, or it is printed in English. The Korean is written in 합니다체
for the requester; identifiers, paths, commands and captured values stay as they are. Maven / javac messages
and free text the LLM wrote are never translated.

No dependencies. `tr` fills `{name}` placeholders with `str.format`; `en` output never changes. Stored lines
(from-here items, follow-ups, blocked suggestions, abort reasons, handover notes) stay English in the data.
Wording contract: docs/INTERFACES.md "v2.1z-as".
"""
from __future__ import annotations

import re
from typing import Callable, Union

from sbmig.analyze.pom_only import POM_ONLY_LINE_RE

LANGUAGES = ("en", "ko")

# 영어 원문을 키로 한 한국어 번역 표. 키는 tr(...) 호출에 쓴 영어 문자열과 정확히 같아야 한다
STRINGS: dict[str, dict[str, str]] = {"ko": {
    # ---- 섹션 제목
    "Blocked — needs human / library action": "진행하지 않은 항목",
    "Handover — what we replaced, what is yours": "전환 내용과 확인할 사항",
    "Properties to set before running": "실행 전에 설정할 프로퍼티",
    "# Migration report — {name}": "# 마이그레이션 보고서 — {name}",
    "## Manual follow-ups": "## 확인해 주세요",
    "## Flags": "## 플래그",
    "## What we changed": "## 변경 내역",
    "## LLM usage and cost": "## LLM 사용량과 비용",
    "| LLM cost | {cost} (see \"LLM usage and cost\") |": "| LLM 비용 | {cost} (「LLM 사용량과 비용」 참고) |",
    "(+ unpriced: {models})": "(단가 없는 모델: {models})",
    "(token counts missing for some calls)": "(일부 호출은 토큰 수 없음)",
    "| Model | Calls | Input tokens | Output tokens | Price in / out (per 1M) | Cost |":
        "| 모델 | 호출 | 입력 토큰 | 출력 토큰 | 단가 입력 / 출력 (1M 토큰당) | 비용 |",
    "no price configured": "단가 미설정",
    "| (no per-model usage recorded) | {calls} | {inp:,} | {out:,} | - | - |":
        "| (모델별 사용량 기록 없음) | {calls} | {inp:,} | {out:,} | - | - |",
    "| **Total** | | | | | **{total}** |": "| **합계** | | | | | **{total}** |",
    "Prices: {note}.": "단가 기준: {note}.",
    "No price for {models} in `llm.pricing` — not included in the total.":
        "{models} 모델은 `llm.pricing`에 단가가 없어 합계에 넣지 않았습니다.",
    "Some calls came back without token counts (the gateway did not report `usage`); their cost is not included.":
        "일부 호출은 게이트웨이가 토큰 수(`usage`)를 알려 주지 않아 비용에 넣지 않았습니다.",
    "Cost = input tokens × input price + output tokens × output price, per 1M tokens, in {currency}; cached-input "
    "discounts are not visible to sbmig.":
        "비용은 입력 토큰 × 입력 단가 + 출력 토큰 × 출력 단가로 계산했습니다(1M 토큰 기준, {currency}). 캐시 입력 할인은 "
        "sbmig에서 알 수 없어 반영하지 않았습니다.",
    "## Notes": "## 메모",
    "## Outputs": "## 산출물",
    "### Versions replaced": "### 바꾼 버전",
    "### Libraries needing your attention": "### 확인이 필요한 라이브러리",
    "### From here on, your team": "### 담당 팀에서 확인할 사항",
    # ---- 운영자 확인. 메이저 업그레이드와 라이브러리 교체
    "### Operator checks ({n} major upgrades)": "### 운영자 확인 필요 (메이저 업그레이드 {n}건)",
    "The build passes, but these changes cross a major version line or replace a library: check the runtime "
    "behaviour (configuration, registrations, renamed packages) before you ship.":
        "빌드는 통과했지만 아래 변경은 메이저 버전을 올렸거나 라이브러리를 바꾼 것입니다. 배포하기 전에 실행 시 동작(설정, "
        "빈 등록, 바뀐 패키지 이름)을 확인해 주세요.",
    "These changes cross a major version line or replace a library, and the final build did not pass: check them "
    "together with the errors below, then the runtime behaviour (configuration, registrations, renamed packages) "
    "before you ship.":
        "아래 변경은 메이저 버전을 올렸거나 라이브러리를 바꾼 것이고, 최종 빌드는 통과하지 않았습니다. 남은 빌드 오류와 "
        "함께 확인한 뒤, 배포하기 전에 실행 시 동작(설정, 빈 등록, 바뀐 패키지 이름)을 확인해 주세요.",
    "case `{case}`": "수정 기록 `{case}`",
    "structure review": "구조 점검",
    "commit `{sha}`": "커밋 `{sha}`",
    " — approved ({src})": " — {src}에서 승인한 변경",
    "… {n} more (report.json)": "… 외 {n}건 (migration-report.json 참고)",
    "(no guide recorded)": "(남긴 안내 없음)",
    "guide source: LLM": "안내 작성: LLM",
    "guide source: sbmig (synthesized)": "안내 작성: sbmig 자동 생성",
    "⚠ major ({n}, see Operator checks)": "⚠ 메이저 버전 변경 {n}건 (「운영자 확인 필요」 참고)",
    # ---- 머리 표
    "✅ BUILD SUCCESS": "✅ 빌드 성공",
    "❌ NOT BUILDING": "❌ 빌드 실패",
    "| **Result** | {ok} (final `mvn clean package`) |": "| **결과** | {ok} (최종 `mvn clean package`) |",
    "| **Result** | {ok} |": "| **결과** | {ok} |",
    "| Case | `{case}` |": "| 프로젝트 유형 | `{case}` |",
    "| As-is | java {java}, spring boot {boot}, spring {spring}, {poms} pom(s) |":
        "| 전환 전 | Java {java}, Spring Boot {boot}, Spring {spring}, pom {poms}개 |",
    "| Run id | `{run_id}` |": "| 실행 ID | `{run_id}` |",
    "| Started / finished | {started} / {finished} ({duration}) |":
        "| 시작 / 종료 | {started} / {finished} ({duration}) |",
    "| LLM | {calls} call(s), {inp} in / {out} out tokens{model} |":
        "| LLM | 호출 {calls}회, 입력 토큰 {inp} / 출력 토큰 {out}{model} |",
    "| Flags | {flags} |": "| 플래그 | {flags} |",
    "| **Blocked** | {line} (see below) |": "| **진행하지 않은 항목** | {line} (아래 참고) |",
    "| **Error list** | {n} error(s): {counts} (see \"Error list\") |":
        "| **오류 목록** | {n}건: {counts} (`errors.md` 참고) |",
    "| **Error list** | {m} pom correction(s) by sbmig ({counts}); no build error (see \"Error list\") |":
        "| **오류 목록** | 빌드 오류 없음, sbmig가 고친 pom {m}건({counts}) (`errors.md` 참고) |",
    "| **Error list** | {n} error(s): {counts}; {m} pom correction(s) by sbmig (see \"Error list\") |":
        "| **오류 목록** | {n}건: {counts}, sbmig가 고친 pom {m}건 (`errors.md` 참고) |",
    "| To-be | {versions} |": "| 전환 후 | {versions} |",
    "{m}m {s}s": "{m}분 {s}초",
    "{secs}s": "{secs}초",
    # ---- 차단 항목
    "{n} item(s) — ": "{n}건 — ",
    " (class `{owner}`)": " (클래스 `{owner}`)",
    "class `{owner}`": "클래스 `{owner}`",
    "| reason | artifact / owner class | required → found | files | attempts | suggestion |":
        "| 구분 | 아티팩트 / 클래스 | 필요한 타입 → 실제 타입 | 파일 | 수정 횟수 | 조치 방법 |",
    "{n} cluster(s) were deliberately left unchanged because the fix is outside this project (a library, a "
    "repository, the environment) or the agent gave up on them. The rest of the migration continued.":
        "프로젝트 밖(라이브러리, 저장소, 실행 환경)을 고쳐야 하거나 자동 수정으로 해결하지 못한 항목 {n}건은 일부러 "
        "손대지 않았습니다. 나머지 전환은 그대로 진행했습니다.",
    "<details><summary><code>{id}</code> — {n} error(s)</summary>":
        "<details><summary><code>{id}</code> 관련 오류 {n}건</summary>",
    # ---- 해결하지 못한 오류
    "None. The final build passed.": "없습니다. 최종 빌드가 통과했습니다.",
    "None. No structured errors were captured; check the last build log.":
        "정리된 오류가 없습니다. 마지막 빌드 로그를 확인해 주세요.",
    "No error list was kept for this run; {n} error(s) were left after the last build, grouped by file:":
        "이번 실행에는 오류 목록이 없습니다. 마지막 빌드 뒤 남은 오류 {n}건을 파일별로 정리했습니다.",
    "module {module}": "모듈 {module}",
    "artifact {coords}": "아티팩트 {coords}",
    "(no file)": "(파일 없음)",
    " — symbol: `{symbol}`": " — 심볼: `{symbol}`",
    " — location: {location}": " — 위치: {location}",
    "Last build log: `{path}`": "마지막 빌드 로그: `{path}`",
    # ---- 구조 검토(sbmig.review)
    "Structure review": "구조 점검",
    "Vulnerability remediation": "취약점 조치",
    "Chained after the migration's BUILD SUCCESS (remediation.after_migration); it does not change the migration result "
    "above.": "마이그레이션 빌드가 성공한 뒤 이어서 실행했습니다. 위의 마이그레이션 결과에는 영향이 없습니다. 자세한 "
              "결과는 아래 remediation-report.md 파일에 있습니다.",
    "Chained after the migration although its final build failed (a framework project: remediation.after_failed_build); "
    "it does not change the migration result above.":
        "마이그레이션 빌드는 통과하지 않았지만, 프레임워크 프로젝트라 취약점 조치를 이어서 실행했습니다. 오픈소스 라이브러리 "
        "검사는 빌드와 따로 할 수 있습니다. 위의 마이그레이션 결과에는 영향이 없습니다. 자세한 결과는 아래 "
        "remediation-report.md 파일에 있습니다.",
    "Chained after the migration although it is not a success (its build passed; a framework project: "
    "remediation.after_failed_build); it does not change the migration result above.":
        "마이그레이션 빌드는 통과했지만 마이그레이션이 성공한 것은 아닙니다. 프레임워크 프로젝트라 취약점 조치를 이어서 "
        "실행했습니다. 오픈소스 라이브러리 검사는 빌드와 따로 할 수 있습니다. 위의 마이그레이션 결과에는 영향이 없습니다. "
        "자세한 결과는 아래 remediation-report.md 파일에 있습니다.",
    "Chained after the migration although its final build still failed after the automatic build fix (a framework "
    "project: remediation.after_failed_build); it does not change the migration result above.":
        "빌드 오류 자동 수정을 거쳤지만 마이그레이션 빌드는 통과하지 않았습니다. 프레임워크 프로젝트라 취약점 조치를 이어서 "
        "실행했습니다. 오픈소스 라이브러리 검사는 빌드와 따로 할 수 있습니다. 위의 마이그레이션 결과에는 영향이 없습니다. "
        "자세한 결과는 아래 remediation-report.md 파일에 있습니다.",
    "- The project did not build before the remediation either: the changed versions were scanned again, but no build "
    "confirmed them.":
        "- 조치 전에도 빌드가 되지 않아, 바꾼 버전을 다시 검사했지만 빌드로 확인하지는 못했습니다.",
    "- Remediated, but not confirmed by a build: the project did not build before the remediation either, and the "
    "changed versions were only scanned again.":
        "- 조치 전에도 빌드가 되지 않던 프로젝트라, 바꾼 버전은 IVAS 재검사로만 확인했습니다.",
    "- The project did not build before the remediation either; no version was changed, so there was nothing for a "
    "build to confirm.":
        "- 조치 전에도 빌드가 되지 않았지만, 바꾼 버전이 없어 빌드로 확인할 것은 없습니다.",
    "- The project did not build before the remediation either.": "- 조치 전에도 빌드가 되지 않던 프로젝트입니다.",
    "- Not run: `{reason}`": "- 실행하지 않았습니다: `{reason}`",
    "# Vulnerability remediation report — {name}": "# 취약점 조치 보고서 — {name}",
    "The migration was not run: only the vulnerability remediation was requested.":
        "마이그레이션은 실행하지 않았습니다. 취약점 조치만 요청하신 실행입니다.",
    "Full remediation report: `{path}`": "자세한 조치 결과는 `{path}`에 있습니다.",
    "**Not started:** {why}": "**시작하지 못했습니다.** {why}",
    "- Status: `{status}`{reason}": "- 상태 코드: `{status}`{reason}",
    "- Counts: {counts}": "- 집계: {counts}",
    "- In-house artifacts (exception possible, contact their owners): {n}":
        "- 사내 라이브러리에서 발생한 취약점: 라이브러리 {n}개. 담당자에게 예외 처리를 요청할 수 있습니다.",
    "- Files: {files}": "- 파일: {files}",
    "- File findings listed apart in the remediation report, not counted above: {n}":
        "- 프로젝트 파일에서 찾은 취약점 {n}건은 위 개수에 넣지 않고 조치 보고서에 따로 적었습니다.",
    "| Structure review | {summary} |": "| 구조 점검 | {summary} |",
    "After the restructure and before the first build, the LLM checked the poms, dependencies and module layout "
    "against the company rules. It fixes critical issues itself (committed, revertible) and leaves a script for the "
    "KB; warnings are only recorded.":
        "구조 재구성 뒤 첫 빌드 전에 LLM이 pom, 의존성, 모듈 구성을 회사 규칙에 맞춰 점검했습니다. 심각한 문제는 LLM이 "
        "직접 고쳐 커밋으로 남겼고(되돌릴 수 있습니다) KB에 쓸 스크립트도 남겼습니다. 경고는 기록만 했습니다.",
    "- solution: {solution}": "- 해결 방법: {solution}",
    "- direct edits in the answer: {n}": "- 답변에 담긴 직접 수정: {n}건",
    "- script for the KB: yes": "- KB용 스크립트: 있음",
    "- script for the KB: none — {reason}": "- KB용 스크립트: 없음 ({reason})",
    "- changed: {files}": "- 수정한 파일: {files}",
    "- verdict: `{verdict}` — {summary}": "- 판정: `{verdict}` — {summary}",
    "- model: `{model}`, {calls} LLM call(s)": "- 모델: `{model}`, LLM 호출 {calls}회",
    "| severity | file | problem | fix hint |": "| 심각도 | 파일 | 문제 | 수정 방법 |",
    "critical": "심각",
    "warning": "경고",
    "(project)": "(프로젝트 전체)",
    "… {n} more issue(s) — see `structure_review` in report.json":
        "… 외 {n}건 (migration-report.json의 `structure_review` 참고)",
    "Analysis: {analysis}": "분석: {analysis}",
    "skipped ({note})": "실행하지 않음 ({note})",
    "failed — no usable answer, the build went ahead ({note})":
        "실패: 쓸 수 있는 답을 받지 못해 점검 없이 빌드를 진행했습니다 ({note})",
    "ok — no issues": "문제 없음",
    "{c} critical, {w} warning(s)": "심각 {c}건, 경고 {w}건",
    "fix {status}, changes restored": "수정 결과 {status}, 변경은 되돌렸습니다",
    "fix {status}, {n} file(s) changed (commit `{commit}`)": "수정 결과 {status}, 파일 {n}개 수정 (커밋 `{commit}`)",
    "fix {status}, {n} file(s) changed": "수정 결과 {status}, 파일 {n}개 수정",
    "fix not applied": "수정은 적용하지 않았습니다",
    "no fix": "수정 없음",
    "- fix (edits / script): `{status}`, {n} file(s) changed{files}":
        "- 수정 결과: `{status}`, 수정한 파일 {n}개{files}",
    "- commit: `{commit}` (revert it to undo the review's changes)":
        "- 커밋: `{commit}` (구조 점검의 수정을 취소하려면 이 커밋을 revert해 주세요)",
    "- the fix's changes were restored: they are not in the result": "- 수정 내용은 되돌렸습니다. 결과물에는 들어 있지 않습니다.",
    "- fix error: {error}": "- 수정 오류: {error}",
    "- fix log: {lines}": "- 수정 로그: {lines}",
    "- fix (edits / script): not applied": "- 수정은 적용하지 않았습니다.",
    "- no fix for the critical issue(s): they are handed over":
        "- 심각한 문제를 고치지 못해 「확인해 주세요」에 넣었습니다.",
    "- note: {note}": "- 메모: {note}",
    # ---- 오류 목록과 케이스별 수정
    "Error list": "오류 목록",
    "Fixes by case": "오류 유형별 수정",
    "compile — `mvn compile` after OpenRewrite": "compile — OpenRewrite 뒤 `mvn compile`",
    "restructure — pom corrections, verified by the next build": "restructure — 구조 재구성에서 고친 pom, 다음 빌드로 확인",
    "transform — pom corrections by sbmig, verified by the next build": "transform — sbmig가 고친 pom, 다음 빌드로 확인",
    "review — structure review": "review — 구조 점검",
    "build — first `mvn clean package`, new errors only": "build — 첫 `mvn clean package`, 새로 나온 오류만",
    "{seen} — new errors of round {n}'s build": "{seen} — {n}번째 수정 뒤 빌드에서 새로 나온 오류",
    "{n} error(s) in this run, one line each (all of them with every try and diff: `errors.md` / `errors.jsonl` in "
    "the run directory): {counts}.":
        "이번 실행의 오류 {n}건을 한 줄씩 적었습니다(수정 내용과 diff까지 모두 실행 디렉터리의 `errors.md` / "
        "`errors.jsonl`에 있습니다): {counts}.",
    "| # | case | file:line | message | status | tries | resolved |":
        "| # | 오류 유형 | 파일:줄 | 메시지 | 상태 | 수정 기록 | 해결 |",
    "… {n} more in this group — see `errors.md`": "… 이 묶음에 {n}건 더 있습니다 (`errors.md` 참고)",
    "| case | errors | cause | solution | changes (files, +/−) | edits | script |":
        "| 오류 유형 | 오류 | 원인 | 해결 방법 | 변경 파일 (+/−) | 직접 수정 | 스크립트 |",
    "{resolved}/{n} resolved": "{resolved}/{n} 해결",
    "(no solution text) {reason}": "(해결 설명 없음) {reason}",
    "no script: {reason}": "스크립트 없음: {reason}",
    "… {n} more case(s) — see `errors.md`": "… 오류 유형 {n}개 더 있습니다 (`errors.md` 참고)",
    "Stored scripts live in the KB (`<kb>/cases/<case>/fix_vN.py`); every try with its diff is in `errors.md`, the "
    "whole change set in `changes.patch`.":
        "저장한 스크립트는 KB(`<kb>/cases/<case>/fix_vN.py`)에 있습니다. 수정할 때마다의 diff는 `errors.md`에, 전체 변경은 "
        "`changes.patch`에 있습니다.",
    # ---- 바꾼 내용
    "Plan steps executed:": "실행한 계획 단계:",
    "OpenRewrite runs:": "OpenRewrite 실행:",
    "| phase | recipes | changed files | ok |": "| 단계 | 레시피 | 변경 파일 | 성공 |",
    # 재구성이 JSP의 javax 이름을 jakarta로 바꾼 줄
    "JSP javax → jakarta: {files}, {refs}": "JSP javax → jakarta: {files}, {refs}",
    "{n} file": "파일 {n}개",
    "{n} files": "파일 {n}개",
    "{n} reference": "참조 {n}곳",
    "{n} references": "참조 {n}곳",
    " — renamed by the restructure in JSP / tag files (page imports, useBean, scriptlets); OpenRewrite does not parse "
    "JSPs":
        " — 구조 재구성에서 JSP / 태그 파일(page import, useBean, 스크립틀릿)의 이름을 바꿨습니다. OpenRewrite는 JSP를 "
        "읽지 않습니다.",
    # 접수에서 Ant 프로젝트의 pom을 합성한 줄. "What we changed"와 인수인계 블록에 쓴다
    "pom.xml synthesized from build.xml ({n} jars: {a} pom.properties, {b} table, {c} lookup, {d} unknown)":
        "build.xml로 pom.xml 생성 (jar {n}개: pom.properties {a}, 이름표 {b}, 저장소 조회 {c}, 미확인 {d})",
    "### Ant project: pom.xml synthesized": "### Ant 프로젝트의 pom.xml 생성",
    "The project had an Ant `{build}` and no pom.xml: sbmig wrote `{pom}` at intake from build.xml and the "
    "directories (commit `intake: pom.xml synthesized from build.xml`); build.xml itself is left as it was.":
        "Ant 빌드 파일 `{build}`만 있고 pom.xml이 없어서, sbmig가 접수 단계에서 build.xml과 폴더 구조를 읽어 `{pom}` "
        "파일을 만들었습니다(커밋 `intake: pom.xml synthesized from build.xml`). build.xml은 그대로 두었습니다.",
    "- pom: `{gav}` ({packaging}), Java {java}, encoding {enc}": "- pom: `{gav}` ({packaging}), Java {java}, 인코딩 {enc}",
    "- layout: sources {src}, web root {web}, resources {res}, lib {lib}":
        "- 구조: 소스 {src}, 웹 루트 {web}, 리소스 {res}, lib {lib}",
    "- jars: {n} — {a} pom.properties, {b} name table, {c} repository lookup, {d} unknown":
        "- jar {n}개: pom.properties {a}개, 이름표 {b}개, 저장소 조회 {c}개, 미확인 {d}개",
    "**{n} jar(s) without Maven coordinates** — declared with `system` scope (`<systemPath>`): the build passes, but "
    "system-scope jars are not packaged into the WAR / boot jar, so the application fails at runtime until each one "
    "is installed into Nexus and its pom entry is replaced by a normal dependency (drop `<scope>system</scope>` and "
    "`<systemPath>`):":
        "**Maven 좌표를 찾지 못한 jar {n}개** — `system` scope(`<systemPath>`)로 선언했습니다. 빌드는 통과하지만 "
        "system scope jar는 WAR / boot jar에 포함되지 않아 실행하면 실패합니다. 각 jar를 Nexus에 올리고 pom 항목을 일반 "
        "의존성으로 바꿔 주세요(`<scope>system</scope>`와 `<systemPath>` 삭제).",
    "**{n} jar(s) without Maven coordinates** — declared with `system` scope (`<systemPath>`): system-scope jars are "
    "not packaged into the WAR / boot jar, so the application fails at runtime until each one is installed into "
    "Nexus and its pom entry is replaced by a normal dependency (drop `<scope>system</scope>` and `<systemPath>`):":
        "**Maven 좌표를 찾지 못한 jar {n}개** — `system` scope(`<systemPath>`)로 선언했습니다. system scope jar는 "
        "WAR / boot jar에 포함되지 않아 실행하면 실패합니다. 각 jar를 Nexus에 올리고 pom 항목을 일반 의존성으로 바꿔 "
        "주세요(`<scope>system</scope>`와 `<systemPath>` 삭제).",
    "**{n} jar(s) without Maven coordinates** — not declared (`intake.unknown_jar: skip`): the build shows which "
    "ones the code needs; install each into Nexus and add it to the pom as a dependency:":
        "**Maven 좌표를 찾지 못한 jar {n}개** — pom에 선언하지 않았습니다(`intake.unknown_jar: skip`). 코드에 필요한 "
        "jar는 빌드 오류로 드러납니다. 각 jar를 Nexus에 올리고 pom에 의존성으로 추가해 주세요.",
    "(`-Dfile` paths are those of the as-is tree; publishing to Nexus is `mvn deploy:deploy-file` with the same "
    "coordinates plus `-Durl` / `-DrepositoryId`.)":
        "(`-Dfile` 경로는 변경 전 프로젝트 기준입니다. Nexus에 배포할 때는 같은 좌표로 `mvn deploy:deploy-file`을 "
        "실행하고 `-Durl` / `-DrepositoryId`를 붙여 주세요.)",
    "Left out (no coordinates and no source imports their packages): {jars} — add one back if the build or the "
    "runtime needs it.":
        "좌표도 없고 어느 소스도 패키지를 import하지 않아 뺀 jar: {jars}. 빌드나 실행에 필요하면 다시 추가해 주세요.",
    "build.xml steps not translated to Maven — check whether the build still needs them:":
        "Maven으로 옮기지 못한 build.xml 단계입니다. 빌드에 아직 필요한지 확인해 주세요.",
    "Synthesis warnings:": "pom 생성 경고:",
    "yes": "예",
    "no: {error}": "아니오: {error}",
    # ---- 메모
    "- plan: {note}": "- 계획: {note}",
    # ---- 인수인계
    "No version changes and no library advisories recorded for this run.":
        "이번 실행에서 바뀐 버전과 라이브러리 권고가 없습니다.",
    "- parent: {before} → {after}": "- 부모 pom: {before} → {after}",
    "- java: {before} → {after}": "- Java: {before} → {after}",
    "- spring boot: {before} → {after}": "- Spring Boot: {before} → {after}",
    "| what | before | after | why |": "| 항목 | 변경 전 | 변경 후 | 비고 |",
    "managed": "부모 pom에서 지정",
    " (managed)": " (부모 pom에서 지정)",
    "⚠ 1 dependency pinned at the as-is version: the new parent / Boot BOM no longer manages it.":
        "⚠ 의존성 1개는 새 부모 pom과 Spring Boot BOM에 버전이 없어 기존 버전을 pom에 직접 적었습니다.",
    "⚠ {n} dependencies pinned at the as-is version: the new parent / Boot BOM no longer manages them.":
        "⚠ 의존성 {n}개는 새 부모 pom과 Spring Boot BOM에 버전이 없어 기존 버전을 pom에 직접 적었습니다.",
    "Added: {items}": "추가: {items}",
    "Removed: {items}": "제거: {items}",
    "No dependency versions changed.": "의존성 버전은 바뀌지 않았습니다.",
    "_note: {note}_": "_참고: {note}_",
    "| library | as-is | status | what we did | outcome | what you do next | docs |":
        "| 라이브러리 | 변경 전 버전 | 상태 | 이번 실행에서 한 일 | 결과 | 확인할 일 | 문서 |",
    "✅ replaced": "✅ 교체",
    "⚠ still present": "⚠ 남아 있음",
    "replaced during the run": "실행 중에 교체",
    "built with the as-is version pinned": "기존 버전을 유지한 채 빌드",
    # 결과물의 버전이 기존 버전과 다를 때(markdown._kept_what_we_did). 최종 pom의 버전 표에서 읽는다
    "version changed from {before} to {after} by {who}": "{who} 단계에서 버전을 바꿈(기존 {before}, 결과물 {after})",
    "version changed from {before} to {after} during the run": "실행 중에 버전이 바뀜(기존 {before}, 결과물 {after})",
    "; the final build did not pass": ". 최종 빌드는 통과하지 않음",
    "removed from the final poms": "최종 pom에서 선언이 빠짐",
    "explicit version {before} removed; the parent / imported BOM decides it now":
        "버전 표기(기존 {before})를 지움. 이제 부모 pom이나 가져온 BOM이 버전을 정하는 상태",
    " (the build used {v})": "(빌드에서 쓴 버전 {v})",
    " — by {who}": ", {who} 단계에서",
    "the outcome differs by module (as-is {before}): ": "모듈마다 결과가 다름(기존 {before}): ",
    "; {n} more module(s) differ": "; 그 밖의 모듈 {n}개도 결과가 다름",
    "{pom}: {v}": "{pom}: {v}",
    "{pom}: managed by the parent / BOM": "{pom}: 부모 pom이나 BOM이 버전을 정하는 상태",
    "{pom}: removed": "{pom}: 선언이 빠짐",
    "{pom}: as-is version kept": "{pom}: 기존 버전 유지",
    "as-is version kept; the final build did not pass": "기존 버전 유지. 최종 빌드는 통과하지 않음",
    # 지원 종료 라이브러리를 빌드 뒤에 끝까지 바꾸려 한 기록(markdown.completion_lines, _what_we_did)
    "replaced during the run; finished after the build (see End-of-life libraries)":
        "실행 중에 교체했고 빌드 뒤에 나머지도 바꿈(아래 지원 종료 라이브러리 절)",
    "partly replaced during the run (see End-of-life libraries)": "실행 중에 일부만 교체(아래 지원 종료 라이브러리 절)",
    "partly replaced during the run": "실행 중에 일부만 교체",
    "partly replaced; finishing it after the build did not succeed (see End-of-life libraries)":
        "일부만 교체했고 빌드 뒤에 나머지를 바꾸지 못함(아래 지원 종료 라이브러리 절)",
    "partly replaced; not finished after the build (see End-of-life libraries)":
        "일부만 교체했고 빌드 뒤에 나머지를 바꾸지 않음(아래 지원 종료 라이브러리 절)",
    "dependencyManagement entry": "dependencyManagement 항목",
    "import": "import",
    "setting key": "설정 키",
    "usage rule": "사용 규칙",
    "{kind} `{what}` in `{file}`": "`{file}`의 {kind} `{what}`",
    "### End-of-life libraries: finishing the replacement": "### 지원 종료 라이브러리: 남은 부분 교체",
    "After the build passed, sbmig looked for what the recipes left of these libraries and tried to finish the "
    "replacement. The run's result does not depend on it, except when a try could not be put back (state "
    "`unconfirmed`).":
        "빌드가 성공한 뒤 레시피가 남긴 부분을 찾아 끝까지 바꾸려고 했습니다. 실행 결과는 이 단계와 상관없습니다. 다만 바꾼 "
        "파일을 되돌리지 못한 경우(상태 `unconfirmed`)는 예외입니다.",
    " (the record says {state}; the final check of the tree decides)": " (기록은 {state} 상태이지만 최종 프로젝트 검사 결과를 따릅니다)",
    "(check the value)": "(값을 확인해 주세요)",
    "(no longer read)": "(지금 버전에서는 읽지 않습니다)",
    "moved from spring.sleuth.enabled: false switches off exporting and propagating traces only, the tracer stays "
    "on; Spring Boot 4.1 has no key that switches all tracing off":
        "spring.sleuth.enabled에서 옮겨 왔습니다. false면 trace를 내보내고 전파하는 것만 꺼지고 추적 자체는 켜져 있습니다. "
        "Spring Boot 4.1에는 추적 전체를 끄는 키가 없습니다",
    "moved from the Sleuth setting: the new key takes W3C, B3 (single header) or B3_MULTI (multiple headers); check "
    "it matches what the services exchange":
        "Sleuth 설정에서 옮겨 온 값입니다. 새 키는 W3C, B3(한 헤더), B3_MULTI(여러 헤더)를 받으니 서비스들이 주고받는 방식과 "
        "맞는지 확인해 주세요",
    "setting keys the conversion removed (the as-is project had them):": "자동 변환이 지운 설정 키(as-is 프로젝트에 있던 키):",
    "not moved: management.tracing.export.zipkin.encoding takes JSON or PROTO3 only (no THRIFT); move the value if it "
    "is one of them, else choose a format the Zipkin server accepts":
        "옮기지 않았습니다. management.tracing.export.zipkin.encoding은 JSON과 PROTO3만 받습니다(THRIFT는 없습니다). 값이 그중 "
        "하나면 새 키로 옮기고, 아니면 Zipkin 서버가 받는 형식을 골라 주세요",
    "not moved: management.tracing.propagation.type takes W3C, B3 (single header) or B3_MULTI (multiple headers); "
    "choose the one the services exchange":
        "옮기지 않았습니다. management.tracing.propagation.type은 W3C, B3(한 헤더), B3_MULTI(여러 헤더)를 받습니다. 서비스들이 "
        "주고받는 방식에 맞는 값을 골라 주세요",
    "the end-of-life library completion could not put the project back after a try (a try whose build failed, or an "
    "ignored file a try changed): the delivered tree was not confirmed by any build — see \"End-of-life libraries\" "
    "and Manual follow-ups":
        "지원 종료 라이브러리의 남은 부분을 바꾼 뒤 프로젝트를 원래대로 되돌리지 못했습니다(바꾼 뒤 빌드가 실패했거나, "
        "자동 수정이 .gitignore가 숨기는 파일을 바꿨습니다). 결과는 어느 빌드로도 확인되지 않았습니다. 「확인해 주세요」의 "
        "첫 항목을 봐 주세요.",
    "nothing was tried: the replacement {ga} is not in the repository sbmig builds from; have it added there, then run "
    "the migration again":
        "고쳐 보지 않았습니다. 대체할 라이브러리({ga})가 sbmig가 빌드에 쓰는 저장소에 없습니다. 저장소에 올려 달라고 요청한 뒤 "
        "마이그레이션을 다시 실행해 주세요",
    "completion.max_llm_tries is 0": "completion.max_llm_tries가 0입니다",
    "internal error: {detail}": "내부 오류: {detail}",
    "no LLM available and no stored script": "쓸 수 있는 LLM도, 저장해 둔 수정 스크립트도 없었습니다",
    "no try left fewer leftovers": "바꿔 봐도 남은 흔적이 줄지 않았습니다",
    "partly replaced; a try after the build could not be put back, so no build confirmed the delivered tree (see "
    "End-of-life libraries)":
        "일부만 교체했고 빌드 뒤 바꾼 파일을 되돌리지 못해 결과가 빌드로 확인되지 않음(아래 지원 종료 라이브러리 절)",
    "replaced during the run (see End-of-life libraries)": "실행 중에 교체(아래 지원 종료 라이브러리 절)",
    "not replaced: the replacement {ga} is not in the repository sbmig builds from":
        "교체하지 않음: 대체 라이브러리({ga})가 sbmig가 빌드에 쓰는 저장소에 없음",
    "not replaced (see End-of-life libraries)": "교체하지 않음(아래 지원 종료 라이브러리 절)",
    "not replaced": "교체하지 않음",
    "a try removed a `<dependencyManagement>` entry that had to stay (it still pins a version Maven resolves, or the "
    "dependency tree could not be read completely), so it was rolled back":
        "남겨야 하는 `<dependencyManagement>` 항목(Maven이 가져오는 버전을 아직 정하고 있거나, 의존성 트리를 끝까지 읽지 못한 "
        "항목)을 지운 자동 수정이라 되돌렸습니다",
    "the `<dependencyManagement>` entry {ga} stays: no pom declares it, but the dependency tree could not be read "
    "completely, so sbmig could not tell whether something still brings the library; if nothing does, the entry can "
    "be removed by hand":
        "`<dependencyManagement>` 항목({ga})은 남겼습니다. 선언한 pom은 없지만 의존성 트리를 끝까지 읽지 못해, 다른 "
        "의존성이 아직 이 라이브러리를 가져오는지 sbmig가 확인하지 못했습니다. 가져오는 것이 없으면 이 항목은 직접 지워도 "
        "됩니다",
    "the `<dependencyManagement>` entry {ga} stays: no pom declares it, but it still arrives through {via} and pins "
    "the version Maven resolves; replace or exclude what brings it":
        "`<dependencyManagement>` 항목({ga})은 남겼습니다. 선언한 pom은 없지만 다른 의존성({via})이 아직 이 라이브러리를 함께 가져오고, 이 "
        "항목이 그 버전을 정합니다. 그 의존성을 바꾸거나 이 라이브러리를 제외해 주세요",
    "removing the unused `<dependencyManagement>` entries was undone ({reason})":
        "쓰이지 않는 `<dependencyManagement>` 항목을 지운 것을 되돌렸습니다({reason})",
    "(sbmig removed the old library's `<dependencyManagement>` entries that no pom declares and no build resolves "
    "any more; no LLM, confirmed by a build)":
        "(어느 pom도 선언하지 않고 어느 빌드도 가져오지 않는 옛 라이브러리의 `<dependencyManagement>` 항목을 sbmig가 "
        "직접 지웠습니다. LLM은 쓰지 않았고 빌드로 확인했습니다)",
    "removed during the run; the replacement is not declared in any final pom (see End-of-life libraries)":
        "실행 중에 지웠지만 대체 라이브러리가 최종 pom에 없음(아래 지원 종료 라이브러리 절)",
    "removed during the run; the replacement is not declared in any final pom":
        "실행 중에 지웠지만 대체 라이브러리가 최종 pom에 없음",
    "setting keys (report only; sbmig does not edit settings files):":
        "설정 키(보고만 합니다. sbmig는 설정 파일을 고치지 않습니다):",
    "switched off by the setting completion.enabled": "설정 completion.enabled로 꺼 두었습니다",
    "the LLM found nothing to change: {reason}": "LLM이 바꿀 곳을 찾지 못했습니다: {reason}",
    "the build failed after the try": "바꾼 뒤 빌드가 실패했습니다",
    "the leftover scan did not finish": "남은 흔적을 끝까지 찾지 못했습니다",
    "the leftover scan of the final tree did not finish: nothing is said about what is left, and the advisory's "
    "whole follow-up is printed":
        "최종 프로젝트를 끝까지 확인하지 못했습니다. 그래서 권고의 할 일을 모두 보여 주며, 이 프로젝트에 해당하지 않는 내용도 있을 수 "
        "있습니다",
    "the run's LLM allowance (loop.max_llm_calls) was used up": "이번 실행에 허용된 LLM 호출(loop.max_llm_calls)을 다 썼습니다",
    "the run's time budget ran out": "이번 실행에 허용된 시간이 다 되었습니다",
    "the try's change could not be applied": "수정을 적용하지 못했습니다",
    "a try changed a file the project's ignore rules hide and it could not be put back":
        "자동 수정이 .gitignore가 숨기는 파일을 바꿨는데 그 파일을 되돌리지 못했습니다",
    "**{library}**: {state}": "**{library}**: {state}",
    " ({why})": " ({why})",
    "; by {by}": "; 바꾼 방법 {by}",
    "; LLM tries: {n}": "; LLM 요청 {n}회",
    "before: {n} item(s)": "처음 찾은 흔적: {n}건",
    "left after the run:": "실행 뒤에도 남은 흔적:",
    "nothing of the library is left": "남은 것이 없습니다",
    "… and {n} more": "… 외 {n}건",
    "left after the run: the tree is as it was before the tries": "처음 찾은 흔적이 그대로 남아 있습니다",
    "**Merge conflicts** (multi-module merge: first module in `<modules>` order wins)":
        "**모듈 병합에서 겹친 파일** (`<modules>` 순서에서 첫 모듈의 파일을 남김)",
    "Nothing beyond the usual review — the migrated project builds with the versions above.":
        "평소 검토 외에 따로 확인할 사항은 없습니다. 전환한 프로젝트는 위 버전으로 빌드됩니다.",
    # 인수인계 버전 변경 이유(handover.py의 VersionChange.reason 상수)
    "carried over (no longer managed)": "새 부모 pom에 버전이 없어 기존 버전을 유지",
    "parent swap": "부모 pom 교체",
    "optional bump": "사내 선택 아티팩트 버전 맞춤",
    "optional (trigger: {matched})": "사내 선택 아티팩트 적용 (대상 의존성: {matched})",
    "pinned from the target Boot BOM (not managed by the parent chain)":
        "새 부모 pom에 버전이 없어 Spring Boot BOM의 버전을 지정",
    "mandatory": "사내 필수",
    "spring boot 4 upgrade": "Spring Boot 4 전환",
    "recipe / fix script": "OpenRewrite 레시피 또는 빌드 오류 수정",
    "recipe": "OpenRewrite 레시피",
    "parent": "부모 pom",
    "dependency": "의존성",
    "bom": "BOM",
    "plugin": "플러그인",
    "property": "프로퍼티",
    # 변환 전 산출물과 결과 산출물의 비교(markdown.packaging_lines)
    "## Packaged content": "## 산출물에 들어간 파일",
    "Everything the as-is build packaged is in the result's artifacts (state `ok`, mode {mode}, {a} as-is and {b} "
    "result artifact(s) compared).":
        "원래 빌드가 산출물에 넣던 파일이 모두 결과 산출물에 들어 있습니다(상태 `ok`, 방식 {mode}, 원래 산출물 {a}개와 "
        "결과 산출물 {b}개를 비교했습니다).",
    # 모듈 밖 폴더 정리가 다른 모듈이 묶는 폴더에 더는 넣지 않는 파일이 있는 실행(markdown.fed_elsewhere)
    "Every compared entry of the as-is artifacts is in the result's artifacts (state `ok`, mode {mode}, {a} as-is "
    "and {b} result artifact(s) compared).":
        "비교한 원래 산출물의 파일은 모두 결과 산출물에 들어 있습니다(상태 `ok`, 방식 {mode}, 원래 산출물 {a}개와 "
        "결과 산출물 {b}개를 비교했습니다).",
    "{n} file(s) the as-is build put into the folder that module {m} packages are not put there by the result's "
    "build (listed in \"Layout normalisation\"); this check does not compare that module's own entries, so they are "
    "not counted here.":
        "원래 빌드가 {m} 모듈이 산출물로 묶는 폴더에 넣던 파일 {n}개는 이관한 빌드가 그 폴더에 넣지 않습니다(「모듈 밖 폴더 "
        "정리」 절에 적었습니다). 이 점검은 그 모듈 산출물에 직접 든 파일은 비교하지 않으므로 여기에 세지 않았습니다.",
    "Not compared (state `skipped`, mode {mode}: {why}).":
        "비교하지 않았습니다(상태 `skipped`, 방식 {mode}: {why}).",
    "The as-is artifacts and the result's could not be compared ({why}); nothing is said about what the result "
    "packages. The verdict of the run is that of its builds.":
        "원래 산출물과 결과 산출물을 비교하지 못했습니다({why}). 결과 산출물에 무엇이 들어 있는지는 확인하지 "
        "않았습니다. 실행 결과는 빌드 결과를 따릅니다.",
    "The comparison is not complete ({why}): the entries that were not read are not covered by it. The verdict of the "
    "run is that of its builds.":
        "비교를 끝까지 하지 못했습니다({why}). 읽지 못한 항목은 비교에 들어 있지 않습니다. 실행 결과는 빌드 결과를 따릅니다.",
    "{n} file(s) the as-is build put into its artifacts are not in the result's artifacts (flag {flag}, mode {mode}). "
    "The application may build and still not start without them. The verdict of the run is that of its builds.":
        "원래 빌드가 산출물에 넣던 파일 {n}개가 결과 산출물에 들어 있지 않습니다(플래그 {flag}, 방식 {mode}). 빌드가 "
        "성공해도 이 파일이 없으면 애플리케이션이 시작하지 않을 수 있습니다. 실행 결과는 빌드 결과를 따릅니다.",
    "State {state}{why}.": "상태 {state}{why}.",
    "| kind | as-is | found | missing |": "| 종류 | 원래 산출물 | 결과에 있음 | 결과에 없음 |",
    "| kind | as-is | found | missing | not compared |": "| 종류 | 원래 산출물 | 결과에 있음 | 결과에 없음 | 비교하지 않음 |",
    "| kind | as-is | found | missing | moved to Java configuration |":
        "| 종류 | 원래 산출물 | 결과에 있음 | 결과에 없음 | Java 설정으로 옮김 |",
    "| kind | as-is | found | missing | moved to Java configuration | not compared |":
        "| 종류 | 원래 산출물 | 결과에 있음 | 결과에 없음 | Java 설정으로 옮김 | 비교하지 않음 |",
    "Compared because of: {list}": "비교한 근거: {list}",
    "As-is artifacts: {list}": "원래 산출물: {list}",
    "Result artifacts: {list}": "결과 산출물: {list}",
    "| kind | path | as-is artifact | as-is module | project file |":
        "| 종류 | 경로 | 원래 산출물 | 원래 모듈 | 프로젝트 파일 |",
    "{n} more missing file(s) not listed here (`report.json` holds up to `packaging_check.max_missing_listed`).":
        "결과 산출물에 없는 파일 {n}개는 여기 적지 않았습니다(`report.json`에는 `packaging_check.max_missing_listed`개까지 "
        "있습니다).",
    "The as-is build ran with {plugin} at Maven's default version instead of {version}.":
        "비교용 원래 빌드는 {plugin} 플러그인을 pom에 적힌 버전({version}) 대신 Maven 기본 버전으로 실행했습니다.",
    "the pinned one": "고정된 버전",
    "The as-is build ran with {plugin} skipped: what it packages is not in this comparison.":
        "비교용 원래 빌드는 {plugin} 플러그인을 건너뛰고 실행했습니다. 이 플러그인이 산출물에 넣던 파일은 비교에 들어 있지 "
        "않습니다.",
    "As-is build adjustment: {what}": "비교용 원래 빌드에서 바꾼 점: {what}",
    "The as-is build ran on JDK {n} (`build.asis_java_home`); the migration's builds run on JDK {m}.":
        "비교용 원래 빌드는 `build.asis_java_home`에 지정한 JDK(버전 {n})로 실행했습니다. 이관 빌드는 JDK(버전 {m})로 "
        "실행했습니다.",
    "The as-is build ran on JDK {n} (`build.asis_java_home`).":
        "비교용 원래 빌드는 `build.asis_java_home`에 지정한 JDK(버전 {n})로 실행했습니다.",
    " (first error: {e})": "(첫 오류: {e})",
    "The classes were not compared: the original build did not compile on JDK {n}{err}, so its artifacts may lack "
    "classes.":
        "클래스는 비교하지 않았습니다. 원래 빌드가 JDK(버전 {n})에서 소스를 컴파일하지 못했습니다{err}. 그래서 원래 "
        "산출물에 클래스가 빠져 있을 수 있습니다.",
    "A JDK the project was written for can be set in `build.asis_java_home`; the original is then built on it.":
        "프로젝트를 작성할 때 쓴 버전의 JDK를 `build.asis_java_home`에 지정하면 원래 빌드를 그 JDK로 실행합니다.",
    "Everything else the as-is build packaged is in the result's artifacts. The verdict of the run is that of its "
    "builds.":
        "클래스 말고 원래 빌드가 산출물에 넣던 파일은 모두 결과 산출물에 들어 있습니다. 실행 결과는 빌드 결과를 따릅니다.",
    "The as-is artifacts held nothing else to compare. The verdict of the run is that of its builds.":
        "원래 산출물에는 그 밖에 비교할 파일이 없었습니다. 실행 결과는 빌드 결과를 따릅니다.",
    "The as-is artifacts held nothing to compare, so nothing is said about what the result packages. The verdict of "
    "the run is that of its builds.":
        "원래 산출물에 비교할 파일이 하나도 없었습니다. 결과 산출물에 무엇이 들어 있어야 하는지는 확인하지 않았습니다. "
        "실행 결과는 빌드 결과를 따릅니다.",
    " (first error on JDK {j}: {e})": "(JDK(버전 {j})의 첫 오류: {e})",
    "on JDK {a} nor on JDK {b}": "JDK(버전 {a}), JDK(버전 {b}) 모두에서",
    "on JDK {n}": "JDK(버전 {n})에서",
    "module {m}": "모듈({m})",
    "the project root module": "프로젝트 최상위 폴더",
    "The classes were not compared: {m}: the original build produced no class file from its {k} Java source(s) {on}.":
        "클래스는 비교하지 않았습니다. 원래 빌드가 {on} {m}의 Java 소스 {k}개로 class 파일을 하나도 만들지 못했습니다.",
    "{n} more module(s) likewise.": "다른 모듈 {n}개도 같습니다.",
    "The classes of {m} were not compared: the original build compiled them, but the artifacts it packaged "
    "hold none of them (they are packaged elsewhere, for example in an attached jar).":
        "{m}의 클래스는 비교하지 않았습니다. 원래 빌드는 이 클래스를 컴파일했지만 원래 산출물에는 넣지 않았습니다"
        "(따로 붙인 jar처럼 다른 곳에 넣었습니다).",
    "The classes were not compared: the original build compiled neither on JDK {a} nor on JDK {b}{err}, so its "
    "artifacts may lack classes.":
        "클래스는 비교하지 않았습니다. 원래 빌드가 JDK(버전 {a}), JDK(버전 {b}) 모두에서 소스를 컴파일하지 못했습니다{err}. "
        "그래서 원래 산출물에 클래스가 빠져 있을 수 있습니다.",
    "`build.asis_java_home` is set but not usable (see the preflight WARNING in `sbmig.log`).":
        "`build.asis_java_home`은 설정되어 있지만 쓸 수 없습니다(`sbmig.log`의 사전 점검 WARNING을 봐 주세요).",
    "the build did not compile ({e})": "빌드가 소스를 컴파일하지 못했습니다({e})",
    "the build stopped in {p}": "빌드가 {p} 실행에서 멈췄습니다",
    "the build failed": "빌드가 실패했습니다",
    "`build.asis_java_home` (JDK {n}): {what}; the listing is from JDK {m}.":
        "`build.asis_java_home`(JDK(버전 {n})): {what}. 목록은 JDK(버전 {m})로 만들었습니다.",
    "Notes:": "참고:",
    "a Spring context file that web.xml declares is no file of the migrated project and the as-is artifacts did not "
    "tell which project file it is: it is not imported, and the application starts without it until it is provided — "
    "see the Handover; exit code and `build=` are unchanged":
        "web.xml이 선언한 Spring 설정 파일이 이관한 프로젝트에 없고, 원래 빌드 산출물로도 어느 프로젝트 파일인지 알 수 "
        "없었습니다. 이 파일은 가져오지 않았으므로 파일을 마련하기 전까지 애플리케이션은 이 설정 없이 시작합니다. 안내 "
        "항목을 확인해 주세요. 이 내용은 실행 결과를 바꾸지 않습니다.",
    "a class or `META-INF/context.xml` that sbmig generated so that the embedded or an external Tomcat 11 serves the "
    "pages as before is no longer as the run wrote it (changed or removed): pages may come back empty or a servlet may "
    "not be called — see the Handover line (in a framework upgrade, the upgrade's check items)":
        "내장 Tomcat이나 외부 Tomcat 11이 예전처럼 화면을 내도록 sbmig가 만든 클래스나 `META-INF/context.xml`이 실행 중에 "
        "바뀌었거나 지워졌습니다. 화면이 비어서 나가거나 서블릿이 호출되지 않을 수 있으니, 안내 항목(프레임워크 업그레이드에서는 "
        "업그레이드 확인 항목)을 봐 주세요.",
    "a filter, servlet or listener that web.xml declares is commented out in the generated WebXmlRegistrations: the "
    "delivered application does not register it — see the Handover line per registration":
        "web.xml이 선언한 필터, 서블릿, 리스너 가운데 생성한 WebXmlRegistrations에서 주석 처리된 것이 있습니다. 결과물 "
        "애플리케이션은 이 등록 없이 시작합니다. 등록마다 적은 안내 항목을 확인해 주세요.",
    "a module built its artifact from folders outside itself: sbmig moved those files into the module's standard "
    "Maven folders, removed from its pom what reached outside, rebuilt the as-is artifact from the new layout and found "
    "it the same, and migrated that tree — the owners' folders were reorganised, see the Handover":
        "한 모듈이 모듈 밖 폴더의 파일로 산출물을 만들고 있었습니다. sbmig가 그 파일들을 모듈의 표준 Maven 폴더로 옮기고 "
        "pom에서 모듈 밖을 가리키던 설정을 지웠습니다. 옮긴 구조로 원래 산출물을 다시 만들어 똑같음을 확인한 뒤 그 구조로 "
        "이관했습니다. 담당 팀의 폴더 구성이 바뀌었으니 안내 항목을 확인해 주세요.",
    "a module built its artifact from folders outside itself: sbmig moved those files into the module's standard "
    "Maven folders, removed from its pom what reached outside, and migrated that tree — the owners' folders were "
    "reorganised, see the Handover":
        "한 모듈이 모듈 밖 폴더의 파일로 산출물을 만들고 있었습니다. sbmig가 그 파일들을 모듈의 표준 Maven 폴더로 옮기고 "
        "pom에서 모듈 밖을 가리키던 설정을 지운 뒤 그 구조로 이관했습니다. 담당 팀의 폴더 구성이 바뀌었으니 안내 항목을 "
        "확인해 주세요.",
    "the as-is artifact rebuilt after the files were moved into the module is not the same as the original in a few "
    "entries; the files stayed moved and the run went on — the entries are named in the Handover, check them in the "
    "result":
        "파일을 모듈 안으로 옮긴 뒤 다시 만든 원래 산출물에 처음 것과 다른 항목이 조금 있습니다. 파일은 옮긴 채로 두고 "
        "이관했습니다. 다른 항목은 안내 항목에 적었으니 결과에 맞게 들어 있는지 확인해 주세요.",
    "a module builds its artifact from folders outside itself; moving those files into the module was tried and undone "
    "because the rebuilt as-is artifact was not the same (or could not be built): the run went on with the layout as "
    "uploaded — see the Handover":
        "한 모듈이 모듈 밖 폴더의 파일로 산출물을 만듭니다. 그 파일들을 모듈로 옮겨 보았지만, 옮긴 구조로 다시 만든 원래 "
        "산출물이 같지 않거나 만들 수 없어 모두 되돌렸습니다. 이관은 올린 구조 그대로 진행했습니다. 안내 항목을 확인해 주세요.",
    "a module builds its artifact from folders outside itself; moving those files into the module was tried and undone "
    "because the rebuilt as-is artifact was not the same (or could not be built): the run stopped there, before the "
    "migration — see the Handover":
        "한 모듈이 모듈 밖 폴더의 파일로 산출물을 만듭니다. 그 파일들을 모듈로 옮겨 보았지만, 옮긴 구조로 다시 만든 원래 "
        "산출물이 같지 않거나 만들 수 없어 모두 되돌렸습니다. 이관은 진행하지 않고 멈췄습니다. 안내 항목을 확인해 주세요.",
    "files the as-is build put into its artifacts (classes, classpath resources, web files, web.xml, other archives) "
    "are not in the result's artifacts: the application may build and still not start — see \"Packaged content\" and "
    "the Handover; exit code and `build=` are unchanged":
        "원래 빌드가 산출물에 넣던 파일(클래스, 클래스패스 리소스, 웹 파일, web.xml, 다른 산출물) 가운데 이관한 결과물에 "
        "들어 있지 않은 것이 있습니다. 빌드가 성공해도 애플리케이션이 시작하지 않을 수 있습니다. 이 비교는 실행 결과를 바꾸지 않습니다. "
        "「확인해 주세요」의 첫 항목을 봐 주세요.",
    # 빌드 뒤 버전 정리(markdown.version_tidy_lines)
    "## Version tidy": "## 빌드 뒤 버전 정리",
    "Explicit versions the parent chain manages, tidied after the final build passed: state {state}, mode {mode}, "
    "{n} extra build(s){commit}.":
        "최종 빌드가 성공한 뒤 부모 pom이 관리하는 버전 표기를 정리하는 단계입니다. 상태 {state}, 방식 {mode}, 추가 빌드 "
        "{n}번{commit}.",
    "Every planned version was removed and the rebuild passed.":
        "지우기로 한 버전 표기를 모두 지웠고, 다시 빌드해 성공을 확인했습니다.",
    "The rebuild failed with every planned version removed; the versions that were newer than the managed ones (or "
    "not comparable) were put back and the build passed without the others.":
        "모두 지운 상태로는 빌드가 성공하지 않았습니다. 관리 버전보다 높거나 비교할 수 없는 버전 표기를 되살렸고, "
        "나머지만 지운 상태로 빌드가 성공했습니다.",
    "The rebuild failed with every planned version removed and again with the newer and not comparable ones put back; "
    "the older ones were put back too and the build passed without the others.":
        "모두 지운 상태로도, 관리 버전보다 높거나 비교할 수 없는 버전 표기를 되살린 상태로도 빌드가 성공하지 "
        "않았습니다. 관리 버전보다 낮은 버전 표기까지 되살렸고, 나머지만 지운 상태로 빌드가 성공했습니다.",
    "Everything was put back ({why}); the delivered poms are those of the last passed build.":
        "모두 원래대로 되살렸습니다({why}). 결과의 pom은 마지막으로 성공한 빌드의 pom과 같습니다.",
    "Nothing to remove: no explicit version the parent chain manages was left.":
        "지울 버전 표기가 없습니다. 부모 pom이 관리하는 의존성에 버전이 적힌 곳이 남아 있지 않았습니다.",
    "Not tidied ({why}); the delivered poms are those of the last passed build.":
        "버전 표기를 정리하지 않았습니다({why}). 결과의 pom은 마지막으로 성공한 빌드의 pom과 같습니다.",
    "the managed versions could not be read (no effective-pom capture)": "부모 pom이 관리하는 버전 목록 없음",
    "the time budget was used up": "실행 시간 제한",
    "a stop was requested": "중지 요청",
    "the rebuild failed": "다시 한 빌드 실패",
    "an unexpected error": "예기치 않은 오류",
    "version tidy after the final build": "빌드 뒤 버전 표기 정리",
    "\"written\" is the version in the pom when the final build passed; the \"before\" column of \"Versions "
    "replaced\" shows the as-is version, so the two can differ.":
        "\"적혀 있던 버전\"은 최종 빌드가 성공했을 때 pom에 적혀 있던 버전입니다. \"바꾼 버전\"의 변경 전 값은 원래 "
        "프로젝트의 버전이라 서로 다를 수 있습니다.",
    "removed": "지움",
    "The managed versions of the removed rows are the planned ones: they were not read back from Maven after the "
    "tidy.": "지운 행의 관리 버전은 정리할 때 예상한 버전입니다. 정리한 뒤 Maven에서 다시 읽어 확인하지는 못했습니다.",
    "The managed versions of the removed rows were read back from Maven after the tidy; {n} row(s) differed from the "
    "plan and show the measured value.":
        "지운 행의 관리 버전은 정리한 뒤 Maven에서 다시 읽었습니다. 그중 {n}줄은 예상과 달라 다시 읽은 값을 보여 줍니다.",
    ", last tidy commit {sha}": ", 정리의 마지막 커밋 {sha}",
    "A tidy build failed and the poms could not be put back: the delivered poms were not confirmed by any build, so "
    "the run is not a success (flag `version-tidy-unconfirmed`). Build the result and check it before use.{why}":
        "정리한 뒤의 빌드가 실패했는데 pom을 원래대로 되돌리지 못했습니다. 결과의 pom은 어느 빌드로도 확인되지 않아 이번 "
        "실행은 성공이 아닙니다(플래그 `version-tidy-unconfirmed`). 결과를 빌드해 확인한 뒤에 써 주세요.{why}",
    "the version tidy after the final build could not put the poms back after a failed build: the delivered poms "
    "were not confirmed by any build — see \"Version tidy\"":
        "최종 빌드 뒤 버전 표기를 정리하다 빌드가 실패했는데 pom을 원래대로 되돌리지 못했습니다. 결과의 pom은 어느 "
        "빌드로도 확인되지 않았습니다. 「확인해 주세요」의 첫 항목을 봐 주세요.",
    "put back": "되살림",
    "dependencyManagement entry": "dependencyManagement 항목",
    "| pom | what | written | managed | relation | result |": "| pom | 항목 | 적혀 있던 버전 | 관리 버전 | 관계 | 결과 |",
    "{n} more row(s) in `report.json` (`version_tidy`).": "나머지 {n}줄은 `report.json`의 `version_tidy`에 있습니다.",
    "### pom corrections by sbmig": "### sbmig가 고친 pom",
    "sbmig changed these poms itself in the transform step.": "변환 단계에서 sbmig가 직접 고친 pom입니다.",
    "No build error in this run. {m} pom correction(s) by sbmig, verified by the build.":
        "이번 실행에는 빌드 오류가 없습니다. sbmig가 고친 pom {m}건을 빌드로 확인했습니다.",
    "No build error in this run. {m} pom correction(s) by sbmig, {k} of them not verified yet.":
        "이번 실행에는 빌드 오류가 없습니다. sbmig가 고친 pom은 {m}건이고 그중 {k}건은 아직 빌드로 확인하지 못했습니다.",
    "{n} build error(s) in this run, one line each (all of them with every try and diff: `errors.md` / `errors.jsonl` in "
    "the run directory): {counts}. Besides, {m} pom correction(s) by sbmig.":
        "이번 실행의 빌드 오류 {n}건을 한 줄씩 적었습니다(수정 내용과 diff까지 모두 실행 디렉터리의 `errors.md` / "
        "`errors.jsonl`에 있습니다): {counts}. 그 밖에 sbmig가 고친 pom {m}건이 있습니다.",
    "verified": "빌드로 확인",
    "not verified yet": "아직 확인 전",
    # 실행 전에 넣어야 하는 외부 설정
    "key": "키",
    "before migration": "변경 전 설정 위치",
    "referenced at": "참조 위치",
    "written as": "기록한 값",
    "set via": "설정 방법",
    "The code reads these settings but no packaged resource defines them (the external container supplied them "
    "before). Set each one before the first start.":
        "코드에서 읽는 설정인데 패키지에 포함된 리소스 어디에도 값이 없습니다(전에는 외부 컨테이너가 값을 넣어 "
        "주었습니다). 처음 기동하기 전에 각 값을 설정해 주세요.",
    "How to supply them:": "값을 넣는 방법:",
    "Packaged placeholders: {files} (grep `__SET_ME__`)": "임시 값을 넣어 둔 파일: {files} (`__SET_ME__`로 검색해 주세요)",
    # ---- 플래그 설명(markdown.py의 FLAG_HELP / FLAG_PREFIX_HELP 값)
    "`mvn -v` reported another Java version than `build.require_java_major`: set build.java_home / JAVA_HOME to a "
    "JDK 21 and run again":
        "`mvn -v`가 알려 준 Java 버전이 `build.require_java_major`와 다릅니다. build.java_home 또는 JAVA_HOME을 JDK 21로 "
        "맞추고 다시 실행해 주세요.",
    "the LLM is not configured (LLM_BASE_URL / LLM_API_KEY / LLM_MODEL in .env, or the gateway rejected the key / "
    "model): LLM fixes were skipped — check with `sbmig llm-probe`":
        "LLM 설정이 없거나 게이트웨이가 키 / 모델을 거부했습니다(.env의 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL). LLM "
        "수정은 건너뛰었습니다. `sbmig llm-probe`로 확인해 주세요.",
    "a fix raised a dependency across its major version or replaced a library (the build passes): the operator "
    "verifies the runtime behaviour — see \"Operator checks\" in the Handover":
        "빌드 오류를 고치면서 의존성의 메이저 버전을 올렸거나 라이브러리를 바꿨습니다(빌드는 통과). 실행 시 동작을 "
        "확인해 주세요. 「운영자 확인 필요」에 정리했습니다.",
    "a fix raised a dependency across its major version or replaced a library, and the final build did not pass: "
    "check it together with the remaining errors, then the runtime behaviour — see \"Operator checks\" in the "
    "Handover":
        "빌드 오류를 고치면서 의존성의 메이저 버전을 올렸거나 라이브러리를 바꿨지만 최종 빌드는 통과하지 않았습니다. 남은 "
        "오류와 함께 확인한 뒤 실행 시 동작을 확인해 주세요. 「운영자 확인 필요」에 정리했습니다.",
    "jars of the Ant project have no Maven coordinates (no pom.properties inside, not in jar_names.yml, not found by "
    "sha1 in the repository): declared with `system` scope (intake.unknown_jar) they are not packaged into the WAR — "
    "install them into Nexus and replace the pom entries (commands in the Handover)":
        "Ant 프로젝트의 jar 일부는 Maven 좌표를 찾지 못했습니다(jar 안에 pom.properties가 없고, jar_names.yml에도 없고, "
        "저장소 sha1 조회도 실패). `system` scope로 선언한 jar는(intake.unknown_jar) WAR에 포함되지 않습니다. Nexus에 "
        "올리고 pom 항목을 바꿔 주세요(명령은 「Ant 프로젝트의 pom.xml 생성」에 있습니다).",
    "the project had an Ant build.xml and no pom.xml: sbmig synthesized a pom.xml from build.xml and the directories "
    "at intake (intake.ant_to_maven) and migrated it as a Maven project — see \"Ant project: pom.xml synthesized\" "
    "in the Handover":
        "Ant build.xml만 있고 pom.xml이 없어서, sbmig가 접수 단계에서 build.xml과 폴더 구조로 pom.xml을 만들고"
        "(intake.ant_to_maven) Maven 프로젝트로 전환했습니다. 「Ant 프로젝트의 pom.xml 생성」에 정리했습니다.",
    "jars of the Ant project have no Maven coordinates (no pom.properties inside, not in jar_names.yml, not found by "
    "sha1 in the repository): declared with `system` scope (intake.unknown_jar) the build passes, but they are not "
    "packaged into the WAR — install them into Nexus and replace the pom entries (commands in the Handover)":
        "Ant 프로젝트의 jar 일부는 Maven 좌표를 찾지 못했습니다(jar 안에 pom.properties가 없고, jar_names.yml에도 없고, "
        "저장소 sha1 조회도 실패). `system` scope로 선언하면(intake.unknown_jar) 빌드는 통과하지만 WAR에 포함되지 "
        "않습니다. Nexus에 올리고 pom 항목을 바꿔 주세요(명령은 「Ant 프로젝트의 pom.xml 생성」에 있습니다).",
    "a module was listed twice in the reactor (e.g. by the root pom and as `../DEV` by a nested aggregator), which "
    "Maven refuses (\"is duplicated in the reactor\"): the nested aggregator's listing was removed at intake so the "
    "build runs — see Manual follow-ups":
        "한 모듈이 reactor에 두 번 포함되어 있었습니다(예: 루트 pom과 안쪽 집계 pom의 `../DEV`). Maven은 이런 reactor를 "
        "거부하므로(\"is duplicated in the reactor\") 빌드할 수 있도록 접수 단계에서 안쪽 집계 pom의 줄을 지웠습니다. "
        "「확인해 주세요」를 봐 주세요.",
    "the project has no pom.xml at its root and sbmig could not generate one (the top-level poms are not one "
    "application and not MSA services): the run stopped before any Maven call — add a root pom.xml or run sbmig on "
    "each application's directory":
        "프로젝트 루트에 pom.xml이 없고 sbmig가 만들 수도 없었습니다(최상위 pom들이 한 애플리케이션도, MSA 서비스도 "
        "아닙니다). Maven을 실행하기 전에 멈췄습니다. 루트 pom.xml을 추가하거나 애플리케이션 폴더마다 sbmig를 따로 "
        "실행해 주세요.",
    # 사내 부모의 기존 버전이 저장소에 없을 때의 플래그 설명. markdown.FLAG_HELP를 바꾸면 함께 바꾼다
    "the project's own version of the company parent was not in the repository: sbmig set the configured version in those "
    "poms (openrewrite.unresolvable_asis_parent: align) — the recipes ran on the target parent's classpath, not the as-is "
    "one (see the Handover)":
        "프로젝트가 쓰던 사내 부모 pom 버전이 저장소에 없어서 sbmig가 해당 pom들에 설정된 버전을 적었습니다"
        "(openrewrite.unresolvable_asis_parent: align). 레시피는 기존 부모가 아니라 새 부모 pom의 클래스패스로 "
        "실행했습니다. 「확인해 주세요」를 봐 주세요.",
    "OpenRewrite did not run because an as-is parent pom is not in the repository: no recipe changed the code, the "
    "restructure replaced the parent and the fix loop did the rest (see the Handover)":
        "기존 부모 pom이 저장소에 없어 OpenRewrite를 실행하지 못했습니다. 레시피로 바뀐 코드는 없고, 구조 재구성에서 "
        "부모 pom을 바꾼 뒤 나머지는 빌드 오류 수정 단계에서 처리했습니다. 「확인해 주세요」를 봐 주세요.",
    # 빈 reactor, reactor 밖 소스, stray-pom-ignored 플래그 설명. sbmig/report/markdown.py를 바꾸면 함께 바꾼다
    "a pom.xml with the same coordinates as a module that no pom lists (a stray copy in an IDE output / backup folder such as "
    "`boot/bin/pom.xml`): ignored at intake — not built, not migrated, not shown to the structure review; see Manual follow-ups":
        "어느 pom도 모듈로 나열하지 않는데 다른 모듈과 좌표가 같은 pom.xml이 있어 접수 단계에서 무시했습니다(IDE 출력이나 "
        "백업 폴더에 남은 복사본, 예: `boot/bin/pom.xml`). 빌드, 전환, 구조 점검에서 모두 제외했습니다. 「확인해 "
        "주세요」를 봐 주세요.",
    "the Maven reactor compiles no sources: the java / JSP files lie outside its modules' source and web roots and were "
    "not migrated (the as-is build only packaged files produced elsewhere) — the run is not a success; map the sources "
    "into the modules first (see the Handover's first line)":
        "Maven reactor가 컴파일하는 소스가 없습니다. java / JSP 파일이 모듈의 소스 루트와 웹 루트 밖에 있어 전환하지 "
        "않았습니다(기존 빌드는 다른 곳에서 만든 파일을 묶기만 했습니다). 이 실행은 성공이 아닙니다. 소스를 먼저 모듈로 "
        "옮겨 주세요(「확인해 주세요」의 첫 항목 참고).",
    "more java files lie outside the modules' source roots than inside them: they are neither built nor migrated — "
    "check whether they belong to the application":
        "모듈의 소스 루트 밖에 있는 java 파일이 안에 있는 파일보다 많습니다. 이 파일들은 빌드하지도 전환하지도 "
        "않았습니다. 애플리케이션에 속한 파일인지 확인해 주세요.",
    # JDK의 tools.jar 선언을 지운 실행의 플래그 설명. sbmig/report/markdown.py를 바꾸면 함께 바꾼다
    "the JDK's own `tools.jar` was declared as a system-scope dependency; JDK 9 and later have no such file, so the "
    "declaration was removed at intake — see Manual follow-ups":
        "JDK에 들어 있던 `tools.jar` 파일을 system scope 의존성으로 선언하고 있었습니다. JDK 9부터는 이 파일이 없어서 접수 "
        "단계에서 선언을 지웠습니다. 「확인해 주세요」를 봐 주세요.",
    # pom 인코딩을 맞춘 실행과 자동 변환이 실패한 실행의 플래그 설명, 결과 칸, 프레임워크 절 문장
    "a pom's XML declaration named another encoding than the one its Korean text was saved in (OpenRewrite cannot read "
    "such a pom): sbmig made it consistent before the automatic conversion, the Korean text unchanged — see Manual "
    "follow-ups":
        "pom 파일의 XML 선언에 적힌 인코딩과 한글이 실제로 저장된 인코딩이 달라(OpenRewrite가 읽지 못하는 pom입니다) 자동 "
        "변환 전에 둘을 맞췄습니다. 한글 내용은 바뀌지 않았습니다. 자세한 내용은 「확인해 주세요」에 있습니다.",
    "the automatic conversion (OpenRewrite) failed and its recipe sets were not applied — see the first line of Manual "
    "follow-ups":
        "자동 변환(OpenRewrite)이 실패해 변환이 적용되지 않았습니다. 원인은 「확인해 주세요」의 첫 항목에 있습니다.",
    "❌ NOT CONVERTED (the build passed)": "❌ 변환 실패 (빌드는 통과)",
    "✅ CONVERTED (the build does not pass)": "✅ JDK 21, Jakarta 변환 완료 (변환 뒤 빌드는 실패)",
    "❌ SOURCES NOT MIGRATED (the build passed)": "❌ 소스가 이관되지 않았습니다 (빌드는 통과했습니다)",
    "❌ RESTRUCTURE FAILED (the build passed)": "❌ 재구성에 실패했습니다 (빌드는 통과했습니다)",
    "**The JDK 21 and Jakarta conversion failed: nothing was converted** (the reason is the first line of Manual "
    "follow-ups).":
        "**JDK 21과 Jakarta 변환이 실패해 아무것도 변환되지 않았습니다.** 원인은 「확인해 주세요」의 첫 항목에 있습니다.",
    # 프로젝트에 포함된 jar의 bundled-jars 플래그 설명과 그 절. sbmig/report/markdown.py를 바꾸면 함께 바꾼다
    "a library's repository has its jar but no pom: the build used a minimal pom that sbmig wrote into the server's "
    "local Maven repository, so Maven does not know that library's own dependencies — see Manual follow-ups":
        "저장소에 jar만 있고 pom이 없는 라이브러리가 있어 빌드 서버의 Maven 로컬 저장소에 최소한의 pom을 만들어 두고 "
        "빌드했습니다. Maven은 이 라이브러리가 쓰는 다른 라이브러리를 알지 못합니다. 자세한 내용은 「확인해 주세요」에 "
        "있습니다.",
    "jars sit in the tree (e.g. WEB-INF/lib) that no pom declares — the as-is IDE build compiled against them, Maven does "
    "not: when a build error needs one, sbmig wires it into the module pom (`sbmig-bundled`: a normal dependency when the "
    "repository has its coordinates, else system scope + includeSystemScope) — see \"Bundled jars (declared by no pom)\" "
    "and the Handover":
        "어느 pom에도 선언되지 않은 jar가 프로젝트 안에 있습니다(예: WEB-INF/lib). 기존 IDE 빌드는 이 jar로 컴파일했지만 "
        "Maven은 이 jar를 알지 못합니다. 빌드 오류에 이 jar가 필요하면 sbmig가 모듈 pom에 추가합니다(`sbmig-bundled`: "
        "저장소에 좌표가 있으면 일반 의존성, 없으면 system scope와 includeSystemScope). 「프로젝트에 포함된 jar」와 "
        "「확인해 주세요」를 봐 주세요.",
    "jar files of the project were removed after the final build passed, because the build takes the same libraries from "
    "the repository; a rebuild confirmed the result — see \"Bundled jars (declared by no pom)\" and the Handover":
        "프로젝트 안의 jar 파일 가운데 이제 저장소에서 받아 쓰는 라이브러리의 파일은 최종 빌드가 성공한 뒤 지웠습니다. 지운 뒤 "
        "다시 빌드해 성공을 확인했습니다. 「전환 내용」과 「프로젝트에 포함된 jar」를 봐 주세요.",
    "jar files whose libraries the repository has were removed after the final build passed, but a rebuild did not "
    "confirm the result: everything was put back and no jar file was removed — see the Handover":
        "저장소에서 받을 수 있는 jar 파일을 최종 빌드가 성공한 뒤 지워 보았지만, 결과를 확인하지 못해 모두 되돌렸습니다. "
        "지운 jar 파일은 없습니다. 「전환 내용」을 봐 주세요.",
    "jar files whose libraries the repository has were removed after the final build passed, the result was not confirmed "
    "and some files could not be put back: no build confirmed the delivered result, so the run is not a success — see the "
    "Handover":
        "저장소에서 받을 수 있는 jar 파일을 최종 빌드가 성공한 뒤 지웠는데, 결과를 확인하지 못했고 일부 파일은 되돌리지 "
        "못했습니다. 결과는 어느 빌드로도 확인되지 않아 이번 실행은 성공이 아닙니다. 「확인해 주세요」를 봐 주세요.",
    "Bundled jars (declared by no pom)": "프로젝트에 포함된 jar",
    "A jar marked as removed is no longer in the result: after the final build passed, sbmig removed the files whose "
    "libraries the build takes from the repository, and a rebuild confirmed it.":
        "상태가 파일 지움인 jar는 결과 프로젝트에 없습니다. 같은 라이브러리를 저장소에서 받아 오므로 최종 빌드가 성공한 뒤 "
        "파일을 지웠고, 다시 빌드해 성공을 확인했습니다.",
    "A jar marked as removed is no longer in the result: sbmig removed the file after the final build passed, and a "
    "rebuild confirmed it. The status says why.":
        "상태가 파일 지움인 jar는 결과 프로젝트에 없습니다. 최종 빌드가 성공한 뒤 파일을 지웠고, 다시 빌드해 성공을 확인했습니다. 지운 "
        "이유는 상태 칸에 있습니다.",
    "removed, no pom of the result uses it": "파일 지움 (결과의 pom이 쓰지 않음)",
    "removed, now {lib} from the repository": "파일 지움 (저장소에서 받음: {lib})",
    "Jars in the tree that no pom declares: the as-is IDE build compiled against them, Maven does not. When a build error "
    "needs one, sbmig wires it into the module pom (`sbmig-bundled`, no LLM call).":
        "어느 pom에도 선언되지 않은 채 프로젝트 안에 있는 jar입니다. 기존 IDE 빌드는 이 jar로 컴파일했지만 Maven은 알지 "
        "못합니다. 빌드 오류에 이 jar가 필요하면 sbmig가 모듈 pom에 추가합니다(`sbmig-bundled`, LLM 호출 없음).",
    "| jar | coordinates | packages | used | wired | status |": "| jar | 좌표 | 패키지 수 | 사용 | 추가 방식 | 상태 |",
    "A jar whose coordinates the target parent chain manages (an old Spring jar, say) is superseded by the managed version "
    "and is never wired.":
        "새 부모 pom이 버전을 지정하는 jar(예: 예전 Spring jar)는 그 버전으로 대신하므로 pom에 추가하지 않습니다.",
    "superseded (the target chain manages it)": "추가 안 함 (새 부모 pom에서 지정)",
    "A jar whose coordinates the project's parent chain manages (an old Spring jar, say) is superseded by the managed "
    "version and is never wired.":
        "프로젝트의 부모 pom이 버전을 지정하는 jar(예: 예전 Spring jar)는 그 버전으로 대신하므로 pom에 추가하지 않습니다.",
    "superseded (the parent chain manages it)": "추가 안 함 (부모 pom에서 지정)",
    "coordinates known": "좌표 확인",
    "coordinates unknown": "좌표 미확인",
    "unknown": "미확인",
    # 포함된 jar 표의 추가 단계와 상태 단어, 설명 한 줄. sbmig/report/markdown.py를 바꾸면 함께 바꾼다
    "restructure": "구조 재구성",
    "loop": "빌드 오류 수정",
    "container API": "컨테이너 API",
    "unused": "참조 없음",
    "kept, the result packages it outside the library folder": "파일 유지 (라이브러리 폴더 밖에서도 사용)",
    "kept, not part of the packaged result": "파일 유지 (빌드 결과물에 들어가지 않는 파일)",
    "kept, no repository other machines can reach has it": "파일 유지 (저장소에 없는 유일한 사본)",
    "kept, the repositories could not be asked whether they have it": "파일 유지 (저장소 조회 실패)",
    "kept, part of a Maven repository folder inside the project": "파일 유지 (프로젝트 안의 Maven 저장소 폴더)",
    "The restructure wired every referenced jar before the first build (layout.wire_bundled_jars): known coordinates the "
    "repository has as a plain dependency, the others as system scope; container API copies, superseded and unreferenced "
    "jars are left out.":
        "구조 재구성에서 첫 빌드 전에 참조되는 jar를 모두 pom에 추가했습니다(layout.wire_bundled_jars). 저장소에 좌표가 "
        "있는 jar는 일반 의존성으로, 나머지는 system scope로 추가했습니다. 컨테이너 API 사본, 새 부모 pom이 버전을 지정하는 "
        "jar, 참조되지 않는 jar는 제외했습니다.",
    # Oracle ADF 프로젝트의 플래그 설명과 "ADF 규모" 절. ADF 프로젝트는 변환하지 않는다
    "an Oracle ADF (JDeveloper) project (two or more evidence families: BC4J XML, oracle.jbo / oracle.adf imports, ADF Model "
    "bindings, ADF Faces / task flows): conversion is not possible — ADF 프로젝트라 변환이 불가능합니다; the run stopped at "
    "analyze (intake.adf_policy: stop) — see \"ADF sizing\" and the Handover's first line":
        "Oracle ADF(JDeveloper) 프로젝트입니다(근거 두 종류 이상: BC4J XML, oracle.jbo / oracle.adf import, ADF Model "
        "바인딩, ADF Faces / 태스크 플로). ADF 프로젝트라 변환이 불가능합니다. 분석 단계에서 실행을 멈췄습니다"
        "(intake.adf_policy: stop). 「ADF 규모」와 「확인해 주세요」의 첫 항목을 봐 주세요.",
    "ADF evidence of one family only (not rejected): the conversion went on — check whether this is an ADF project (ADF 흔적: "
    "변환은 계속하되 확인 필요; see \"ADF sizing\")":
        "ADF 근거가 한 종류만 있어 이 검사에서는 멈추지 않았습니다. ADF 프로젝트인지 확인해 주세요. 「ADF 규모」에 정리했습니다.",
    "ADF sizing": "ADF 규모",
    "Verdict: **ADF project — conversion is not possible** ({n} evidence families: {fams}). ADF 프로젝트라 변환이 불가능합니다.":
        "판정: **ADF 프로젝트라 변환이 불가능합니다** (근거 {n}종류: {fams}).",
    "Verdict: **ADF traces only** (one evidence family: {fams}) — not rejected; the conversion went on, check whether this is "
    "an ADF project.":
        "판정: **ADF 흔적만 있습니다** (근거 한 종류: {fams}). 이 검사에서는 멈추지 않았으니 ADF 프로젝트인지 확인해 주세요.",
    "Oracle ADF (JDeveloper) evidence. An ADF project is not converted (business decision, 2026-11-02): two or more evidence "
    "families end a run with \"ADF 프로젝트라 변환이 불가능합니다\"; one family is only a trace. The numbers are census information.":
        "Oracle ADF(JDeveloper) 근거입니다. ADF 프로젝트는 변환하지 않습니다(현업 결정 2026-11-02). 근거가 두 종류 이상이면 "
        "\"ADF 프로젝트라 변환이 불가능합니다\"로 실행을 끝내고, 한 종류면 흔적으로만 봅니다. 숫자는 규모 파악용입니다.",
    "| Item | Count |": "| 항목 | 개수 |",
    "entities (BC4J) / tables": "엔티티(BC4J) / 테이블",
    "view objects": "뷰 오브젝트",
    "application modules": "애플리케이션 모듈",
    "page definitions (bindings)": "pageDef(바인딩)",
    "task flows / views": "태스크 플로 / 뷰",
    "ADF pages (jspx / jsff)": "ADF 페이지(jspx / jsff)",
    "java files / using oracle.adf, oracle.jbo, oracle.binding": "java 파일 / oracle.adf · oracle.jbo · oracle.binding 사용",
    "Tables: {tables}": "테이블: {tables}",
    " … and {n} more": " … 외 {n}개",
    "Evidence": "판정 근거",
    "hints (not evidence): {files}": "참고 파일(근거 아님): {files}",
    # Struts 1 프로젝트의 플래그 설명과 "Struts 1 규모" 절. Struts 1 프로젝트는 변환하지 않는다
    "the project uses Struts 1: its own code uses it, and web.xml / a struts-config file wires it or the build brings "
    "it; Struts 1 is built on javax.servlet only and has no Jakarta release. By default (intake.struts1_policy: stop) "
    "the run stops at intake before any Maven call — see \"Struts 1 sizing\" and the Struts 1 line of the Handover":
        "Struts 1을 쓰는 프로젝트입니다. 프로젝트 코드가 Struts 1을 쓰고, web.xml이나 struts-config 파일이 연결하거나 "
        "빌드가 가져옵니다. Struts 1은 javax.servlet으로만 만들어져 있고 Jakarta 버전이 없습니다. 기본 설정"
        "(intake.struts1_policy: stop)에서는 Maven을 호출하기 전에 접수 단계에서 실행을 멈춥니다. 「Struts 1 규모」와 "
        "「확인해 주세요」의 Struts 1 항목을 봐 주세요.",
    # 프로젝트 코드는 Struts 1을 쓰지 않지만 서블릿 등록과 action 매핑으로 Struts 1 프로젝트로 정한 경우
    "the project runs Struts 1: web.xml registers the Struts 1 servlet and the struts-config files it reads map actions "
    "to it, though no code of the project uses Struts 1; Struts 1 is built on javax.servlet only and has no Jakarta "
    "release. "
    "By default (intake.struts1_policy: stop) the run stops at intake before any Maven call — see \"Struts 1 sizing\" "
    "and the Struts 1 line of the Handover":
        "Struts 1로 동작하는 프로젝트입니다. 프로젝트 코드는 Struts 1을 쓰지 않지만, web.xml이 Struts 1 서블릿을 등록하고 "
        "그 서블릿이 읽는 struts-config 파일이 action을 매핑합니다. Struts 1은 javax.servlet으로만 만들어져 있고 Jakarta 버전이 없습니다. "
        "기본 설정(intake.struts1_policy: stop)에서는 Maven을 호출하기 전에 접수 단계에서 실행을 멈춥니다. "
        "「Struts 1 규모」와 「확인해 주세요」의 Struts 1 항목을 봐 주세요.",
    "the Struts 1 check could not read every part of the tree, and what it found does not make a Struts 1 project: the "
    "run went on — check whether the project uses Struts 1 (see \"Struts 1 sizing\")":
        "Struts 1 검사가 트리의 일부를 끝까지 읽지 못했고, 찾은 근거로는 Struts 1 프로젝트로 볼 수 없어 이 검사에서는 "
        "멈추지 않았습니다. 프로젝트가 Struts 1을 쓰는지 확인해 주세요. 「Struts 1 규모」에 정리했습니다.",
    "Struts 1 evidence that does not make a Struts 1 project (no code of the project uses it, or nothing wires or brings "
    "it): not refused, the conversion went on — check whether Struts 1 is still used (see \"Struts 1 sizing\")":
        "Struts 1 근거가 있지만 Struts 1 프로젝트로 보지 않았습니다. 프로젝트 코드가 쓰지 않거나, 연결하거나 가져오는 "
        "것이 없습니다. 이 검사에서는 멈추지 않았으니 Struts 1을 아직 쓰는지 확인해 주세요. 「Struts 1 규모」에 정리했습니다.",
    "Struts 1 sizing": "Struts 1 규모",
    # 지원하지 않는 프레임워크 버전으로 거절한 프로젝트의 플래그 설명
    "the project uses the in-house framework at a version below the lowest one the company supports "
    "(framework.min_supported_version): the run was refused before any conversion — see the framework line of the "
    "Handover":
        "회사가 지원하는 버전보다 낮은 사내 프레임워크를 쓰는 프로젝트입니다. 변환하기 전에 접수를 거절했습니다. "
        "「확인해 주세요」의 프레임워크 버전 항목을 봐 주세요.",
    "Verdict: **Struts 1 project — not converted** (web.xml registers {servlet}, {n} action mappings; no code of the "
    "project uses Struts 1).":
        "판정: **Struts 1 프로젝트라 변환하지 않았습니다** (web.xml이 등록한 서블릿 {servlet}, action 매핑 {n}개. "
        "프로젝트 코드는 Struts 1을 쓰지 않습니다).",
    "Verdict: **Struts 1 project** (web.xml registers {servlet}, {n} action mappings; no code of the project uses "
    "Struts 1) — intake.struts1_policy is continue, so this check did not stop the run.":
        "판정: **Struts 1 프로젝트입니다** (web.xml이 등록한 서블릿 {servlet}, action 매핑 {n}개. 프로젝트 코드는 "
        "Struts 1을 쓰지 않습니다). intake.struts1_policy: continue 설정이라 이 검사는 실행을 멈추지 않았습니다.",
    "Verdict: **Struts 1 project — not converted** (evidence: {fams}).":
        "판정: **Struts 1 프로젝트라 변환하지 않았습니다** (근거: {fams}).",
    "Verdict: **Struts 1 project** (evidence: {fams}) — intake.struts1_policy is continue, so this check did not stop "
    "the run.":
        "판정: **Struts 1 프로젝트입니다** (근거: {fams}). intake.struts1_policy: continue 설정이라 이 검사는 실행을 "
        "멈추지 않았습니다.",
    "Verdict: **the Struts 1 check did not finish** (not read: {parts}; evidence found so far: {fams}) — no Struts 1 "
    "verdict, the run went on.":
        "판정: **Struts 1 검사를 끝까지 하지 못했습니다** (읽지 못한 부분: {parts}; 지금까지 찾은 근거: {fams}). "
        "Struts 1 판정은 하지 않았고 이 검사에서는 멈추지 않았습니다.",
    "This is what was found before the check stopped. The part listed under \"not read\" could not be read, so this "
    "check gives no Struts 1 verdict and the run went on.":
        "아래는 검사가 멈추기 전까지 찾은 내용입니다. 읽지 못한 부분이 있어 이 검사는 Struts 1 여부를 판정하지 "
        "않았고, 이 검사에서는 멈추지 않았습니다.",
    "**not read**: {parts}; files: {files}": "**읽지 못한 부분**: {parts}. 파일: {files}",
    "**not read**: {parts}": "**읽지 못한 부분**: {parts}",
    "struts1-part:java": "java 소스",
    "struts1-part:jsp": "JSP와 태그 파일",
    "struts1-part:descriptors": "web.xml과 Struts 설정",
    "struts1-part:poms": "pom 파일",
    "struts1-part:jars": "jar 이름",
    "struts1-part:walk": "20만 번째 이후 파일",
    "Verdict: **Struts 1 traces only** (evidence: {fams}) — not refused; the conversion went on, check whether Struts 1 "
    "is still used.":
        "판정: **Struts 1 흔적만 있습니다** (근거: {fams}). Struts 1 프로젝트로 보지 않아 이 검사에서는 멈추지 않았습니다. Struts 1을 "
        "아직 쓰는지 확인해 주세요.",
    "Struts 1 is built on javax.servlet only and has no Jakarta release; moving to Spring MVC is a rewrite. The numbers "
    "below help the owners estimate it.":
        "Struts 1은 javax.servlet으로만 만들어져 있고 Jakarta 버전이 없습니다. Spring MVC로 옮기려면 화면 처리 부분을 새로 "
        "만들어야 합니다. 아래 숫자는 그 작업량을 가늠하는 자료입니다.",
    "This is what was found. It does not make a Struts 1 project (no code of the project uses it, or nothing wires or "
    "brings it), so the run went on.":
        "아래는 찾은 Struts 1 근거입니다. 프로젝트 코드가 쓰지 않거나 연결하거나 가져오는 것이 없어 Struts 1 프로젝트로 "
        "보지 않았고, 이 검사에서는 멈추지 않았습니다.",
    "test sources (not evidence)": "테스트 소스(근거 아님)",
    "action classes (extending Action)": "Action 상속 클래스",
    "form classes (extending ActionForm)": "ActionForm 상속 클래스",
    "action mappings / form beans in struts-config": "struts-config의 action 매핑 / form-bean",
    "struts-config files": "struts-config 파일",
    "JSP and tag files / using Struts tags": "JSP와 태그 파일 / Struts 태그 사용",
    "java files / using Struts 1": "java 파일 / Struts 1 사용",
    "Servlet registrations: {items}": "서블릿 등록: {items}",
    "Configuration files the registered Struts 1 servlet names that are not in the tree: {items}":
        "등록한 Struts 1 서블릿이 가리키지만 트리에 없는 설정 파일: {items}",
    "Brought by the build: {items}": "빌드가 가져오는 Struts 1: {items}",
    "struts1:code": "코드",
    "struts1:wiring": "설정 연결",
    "struts1:build": "빌드 의존성",
    # 사내 프레임워크 프로젝트 절(markdown.framework_lines)과 머리 표의 범위 줄
    "In-house framework project": "사내 프레임워크 프로젝트",
    "In-house framework": "사내 프레임워크",
    "{name} framework project": "{name} 프레임워크 프로젝트",
    "{name} framework": "{name} 프레임워크",
    "**{name} framework projects get JDK 21 and Jakarta only.**": "**{name} 프레임워크는 JDK 21, Jakarta만 적용합니다.**",
    "**In-house framework projects get JDK 21 and Jakarta only.**":
        "**사내 프레임워크 프로젝트는 JDK 21, Jakarta만 적용합니다.**",
    "| Scope | JDK 21 and jakarta only (in-house framework project) |":
        "| 범위 | JDK 21과 jakarta만 적용 (사내 프레임워크 프로젝트) |",
    # 프레임워크를 업그레이드한 실행(RunReport.upgrade)의 사내 프레임워크 절, 머리 표, 결과 칸
    "| Scope | framework upgrade, JDK 21 and jakarta (in-house framework project) |":
        "| 범위 | 프레임워크 업그레이드, JDK 21과 jakarta 적용 (사내 프레임워크 프로젝트) |",
    "**The {name} framework was upgraded to its Spring Boot line; JDK 21 and Jakarta were applied.**":
        "**{name} 프레임워크를 Spring Boot를 지원하는 버전으로 올리고 JDK 21, Jakarta를 적용했습니다.**",
    "**The in-house framework was upgraded to its Spring Boot line; JDK 21 and Jakarta were applied.**":
        "**사내 프레임워크를 Spring Boot를 지원하는 버전으로 올리고 JDK 21, Jakarta를 적용했습니다.**",
    "framework upgrade": "프레임워크 업그레이드",
    "**The {name} framework was raised to its Spring Boot line; the project's structure was not changed. JDK 21 and "
    "Jakarta were applied.**":
        "**{name} 프레임워크를 Spring Boot를 지원하는 버전으로 올렸습니다. 프로젝트 구조는 바꾸지 않았고 JDK 21, Jakarta를 "
        "적용했습니다.**",
    "**The in-house framework was raised to its Spring Boot line; the project's structure was not changed. JDK 21 "
    "and Jakarta were applied.**":
        "**사내 프레임워크를 Spring Boot를 지원하는 버전으로 올렸습니다. 프로젝트 구조는 바꾸지 않았고 JDK 21, Jakarta를 "
        "적용했습니다.**",
    "**The {name} framework was already on its Spring Boot line and kept its version; the project's structure was "
    "not changed. JDK 21 and Jakarta were applied.**":
        "**{name} 프레임워크는 이미 Spring Boot를 지원하는 버전이라 버전을 바꾸지 않았습니다. 프로젝트 구조도 바꾸지 않았고 "
        "JDK 21, Jakarta를 적용했습니다.**",
    "**The in-house framework was already on its Spring Boot line and kept its version; the project's structure was "
    "not changed. JDK 21 and Jakarta were applied.**":
        "**사내 프레임워크는 이미 Spring Boot를 지원하는 버전이라 버전을 바꾸지 않았습니다. 프로젝트 구조도 바꾸지 않았고 "
        "JDK 21, Jakarta를 적용했습니다.**",
    "{file} (before the upgrade)": "{file}(업그레이드 전 위치)",
    "A JNDI DataSource is not found in the embedded Tomcat: the upgrade kept the XML definition with the JNDI lookup "
    "(see \"Datasource left in the XML\" in the upgrade section); replace it with spring.datasource.url / username / "
    "password / driver-class-name.":
        "내장 Tomcat에서는 JNDI DataSource를 찾을 수 없습니다. 업그레이드는 JNDI 조회가 있는 XML 정의를 그대로 남겼으니"
        "(업그레이드 절의 XML에 그대로 둔 DB 연결 항목), 그 정의를 spring.datasource.url / username / password / "
        "driver-class-name 설정으로 바꿔 주세요.",
    "{file} (before the upgrade; now read from application.properties)":
        "{file}(업그레이드 전 위치, 이제 `application.properties`에서 읽음)",
    "A place marked \"before the upgrade\" is in a file the upgrade changed, so its line number is left out; where "
    "it says the key is now read from `application.properties`, the upgrade moved that definition there.":
        "(업그레이드 전 위치)라고 적은 곳은 업그레이드가 고친 파일이라 줄 번호를 뺐습니다. `application.properties`에서 "
        "읽는다고 적은 키는 업그레이드가 그 정의를 `application.properties`로 옮긴 것입니다.",
    "Done in this run: nothing yet (the run ended before the conversion).":
        "이번 실행에서 한 일: 아직 없습니다(변환 전에 실행이 끝났습니다).",
    "**The {name} framework upgrade was chosen but not applied: this run was a dry run.**":
        "**{name} 프레임워크 업그레이드를 골랐지만 이번 실행은 dry run이라 업그레이드하지 않았습니다.**",
    "**The in-house framework upgrade was chosen but not applied: this run was a dry run.**":
        "**사내 프레임워크 업그레이드를 골랐지만 이번 실행은 dry run이라 업그레이드하지 않았습니다.**",
    "**The {name} framework upgrade was chosen but not applied: the run ended before the upgrade step.**":
        "**{name} 프레임워크 업그레이드를 골랐지만 업그레이드 단계 전에 실행이 끝나 업그레이드하지 않았습니다.**",
    "**The in-house framework upgrade was chosen but not applied: the run ended before the upgrade step.**":
        "**사내 프레임워크 업그레이드를 골랐지만 업그레이드 단계 전에 실행이 끝나 업그레이드하지 않았습니다.**",
    "**The {name} framework was already on its Spring Boot line and kept its version; the project became a Spring "
    "Boot application and JDK 21 and Jakarta were applied.**":
        "**{name} 프레임워크는 이미 Spring Boot를 지원하는 버전이라 버전은 바꾸지 않고, 프로젝트를 Spring Boot "
        "애플리케이션으로 바꾸고 JDK 21, Jakarta를 적용했습니다.**",
    "**The in-house framework was already on its Spring Boot line and kept its version; the project became a Spring "
    "Boot application and JDK 21 and Jakarta were applied.**":
        "**사내 프레임워크는 이미 Spring Boot를 지원하는 버전이라 버전은 바꾸지 않고, 프로젝트를 Spring Boot "
        "애플리케이션으로 바꾸고 JDK 21, Jakarta를 적용했습니다.**",
    "**The {name} framework was already on its Spring Boot line and kept its version; its web modules became Spring "
    "Boot applications and JDK 21 and Jakarta were applied.**":
        "**{name} 프레임워크는 이미 Spring Boot를 지원하는 버전이라 버전은 바꾸지 않고, 웹 모듈을 Spring Boot "
        "애플리케이션으로 바꾸고 JDK 21, Jakarta를 적용했습니다.**",
    "**The in-house framework was already on its Spring Boot line and kept its version; its web modules became "
    "Spring Boot applications and JDK 21 and Jakarta were applied.**":
        "**사내 프레임워크는 이미 Spring Boot를 지원하는 버전이라 버전은 바꾸지 않고, 웹 모듈을 Spring Boot "
        "애플리케이션으로 바꾸고 JDK 21, Jakarta를 적용했습니다.**",
    "framework upgrade and recipe / fix script": "프레임워크 업그레이드와 OpenRewrite 레시피 또는 빌드 오류 수정",
    "framework upgrade and recipe": "프레임워크 업그레이드와 OpenRewrite 레시피",
    "recipe or framework upgrade (see \"Framework upgraded\")":
        "OpenRewrite 레시피 또는 프레임워크 업그레이드(위의 업그레이드 절 참고)",
    "The upgraded framework reads its own properties file from the configuration folder (`-DCONFIG_PATH`) at start: "
    "a value that file defines needs nothing more; set only the others.":
        "업그레이드한 프레임워크는 시작할 때 설정 폴더(`-DCONFIG_PATH`)의 프레임워크 설정 파일을 직접 읽습니다. 그 파일에 "
        "있는 값은 따로 넣지 않아도 되니, 나머지 값만 넣어 주세요.",
    "**The conversion to a generated Spring Boot project was chosen for this run but not done: the project was left "
    "as uploaded and got JDK 21 and Jakarta only (the reason is in Manual follow-ups).**":
        "**사내 규정으로 전환을 선택했지만 이번 실행에서는 전환하지 않았습니다. 올린 그대로 두고 JDK 21, Jakarta만 "
        "적용했습니다. 이유는 「확인해 주세요」에 있습니다.**",
    "**The {name} framework upgrade was chosen but not applied in this run (see Manual follow-ups).**":
        "**{name} 프레임워크 업그레이드를 골랐지만 이번 실행에서는 업그레이드하지 않았습니다. 이유는 「확인해 주세요」에 "
        "있습니다.**",
    "**The in-house framework upgrade was chosen but not applied in this run (see Manual follow-ups).**":
        "**사내 프레임워크 업그레이드를 골랐지만 이번 실행에서는 업그레이드하지 않았습니다. 이유는 「확인해 주세요」에 "
        "있습니다.**",
    "Not done: restructure, structure review, automatic build error fixes (upgrade.fix_loop: false). The parent pom "
    "and the framework version stay as they are.":
        "하지 않은 일: 구조 정리, 구조 검토, 빌드 오류 자동 수정(upgrade.fix_loop: false). 부모 pom과 프레임워크 버전은 "
        "그대로 둡니다.",
    "Not done: restructure, structure review. The company parent pom and mandatory artifacts are not applied.":
        "하지 않은 일: 구조 정리, 구조 검토. 사내 부모 pom과 필수 아티팩트는 적용하지 않았습니다.",
    "Not done: restructure, structure review, automatic build error fixes (upgrade.fix_loop: false). The company "
    "parent pom and mandatory artifacts are not applied.":
        "하지 않은 일: 구조 정리, 구조 검토, 빌드 오류 자동 수정(upgrade.fix_loop: false). 사내 부모 pom과 필수 "
        "아티팩트는 적용하지 않았습니다.",
    "✅ UPGRADED AND CONVERTED (the build does not pass)":
        "✅ 프레임워크 업그레이드, JDK 21, Jakarta 변환 완료 (변환 뒤 빌드는 실패)",
    "the in-house framework upgrade was applied after the recipes — what it changed is in \"Framework upgraded\" at "
    "the top of the report":
        "자동 변환(OpenRewrite) 다음 단계에서 사내 프레임워크 업그레이드를 적용했습니다. 바꾼 내용은 보고서 맨 위의 "
        "업그레이드 안내에 있습니다.",
    "{artifact}: declared directly in `{where}`": "{artifact}: `{where}`에 직접 선언",
    "{artifact}: inherited from the parent pom `{parent}` (module `{where}`)":
        "{artifact}: 부모 pom `{parent}`에서 상속(모듈 `{where}`)",
    "{artifact}: inherited from a parent pom (module `{where}`)": "{artifact}: 부모 pom에서 상속(모듈 `{where}`)",
    "{artifact}: jar in the tree (`{where}`)": "{artifact}: 프로젝트 안의 jar 파일(`{where}`)",
    "{artifact}: brought by another library, path `{via}` (module `{where}`)":
        "{artifact}: 다른 라이브러리의 의존성(경로 `{via}`, 모듈 `{where}`)",
    "{artifact}: brought by another library (module `{where}`)": "{artifact}: 다른 라이브러리의 의존성(모듈 `{where}`)",
    "JDK 21 and Jakarta conversion": "JDK 21과 Jakarta 변환",
    # 모듈 밖 폴더의 파일을 모듈로 옮긴 프레임워크 실행(markdown.layout_normalized)
    "layout normalisation": "모듈 밖 폴더 정리",
    "**The {name} framework was already on its Spring Boot line and kept its version; JDK 21 and Jakarta were "
    "applied.**":
        "**{name} 프레임워크는 이미 Spring Boot를 지원하는 버전이라 버전을 바꾸지 않았고, JDK 21, Jakarta를 적용했습니다.**",
    "**The in-house framework was already on its Spring Boot line and kept its version; JDK 21 and Jakarta were "
    "applied.**":
        "**사내 프레임워크는 이미 Spring Boot를 지원하는 버전이라 버전을 바꾸지 않았고, JDK 21, Jakarta를 적용했습니다.**",
    "one build": "빌드 1회",
    "build error fixes": "빌드 오류 수정",
    "vulnerability remediation": "취약점 조치",
    "Done in this run: {what}": "이번 실행에서 한 일: {what}",
    "Not done: restructure, structure review. The parent pom and the framework version stay as they are.":
        "하지 않은 일: 구조 정리, 구조 검토. 부모 pom과 프레임워크 버전은 그대로 둡니다.",
    "Not done: restructure, structure review, automatic build error fixes (framework.fix_loop: false). The parent pom "
    "and the framework version stay as they are.":
        "하지 않은 일: 구조 정리, 구조 검토, 빌드 오류 자동 수정. 부모 pom과 프레임워크 버전은 그대로 둡니다.",
    "The full migration ran because the configuration says so (framework.scope: full).":
        "설정(framework.scope: full)에 따라 전체 마이그레이션을 진행했습니다.",
    "The artifact arrives only through another library: the full migration ran because the configuration says so "
    "(framework.transitive: {setting}).":
        "다른 라이브러리의 의존성으로만 포함된 아티팩트여서 설정(framework.transitive: {setting})에 따라 전체 "
        "마이그레이션을 진행했습니다.",
    "Not checked: {where}": "확인하지 못한 곳: {where}",
    "the project uses an in-house framework artifact (framework.artifacts) — see the framework block at the top of "
    "the report for where it was found and what this run did":
        "사내 프레임워크 아티팩트(framework.artifacts)를 쓰는 프로젝트입니다. 어디에서 찾았는지와 이번 실행에서 한 일은 "
        "보고서 맨 위의 프레임워크 프로젝트 안내에 있습니다.",
    "the in-house framework project was converted at intake into a generated Spring Boot project — see "
    "\"Framework conversion\" at the top of the report":
        "사내 프레임워크 프로젝트를 접수 단계에서 사내 규정의 Spring Boot 프로젝트로 새로 만들었습니다. 자세한 내용은 보고서 "
        "맨 위의 전환 안내에 있습니다.",
    "the source web.xml declared filters, servlets, listeners or settings that the generated project does not have — "
    "see \"web.xml declarations not carried\" under \"Framework conversion\"":
        "원본 web.xml에 선언된 필터, 서블릿, 리스너나 설정 가운데 결과 프로젝트에 없는 것이 있습니다. 보고서 맨 위 전환 "
        "안내의 「옮기지 않은 web.xml 설정」에 목록이 있습니다.",
    "the conversion carried the project's own classes, libraries, Spring bean files or properties files into the "
    "generated project; start-up was not tried — see \"Own code carried over\" under \"Framework conversion\"":
        "사내 규정 전환에서 원본 프로젝트가 직접 만든 클래스, 라이브러리, Bean 설정 파일, properties 파일을 결과 프로젝트에 "
        "옮겼습니다. 애플리케이션은 시작해 보지 않았습니다. 보고서 맨 위 전환 안내의 「원본에서 옮긴 코드와 설정」에 내용이 "
        "있습니다.",
    "the project has no service XML and no SQL file of the framework: the conversion generated no code from service "
    "definitions and carried the project's classes, libraries, bean settings and pages — see \"Framework "
    "conversion\" at the top of the report":
        "이 프로젝트에는 프레임워크의 서비스 XML과 SQL 파일이 없어서, 서비스 정의로 코드를 만들지 않고 프로젝트의 클래스, "
        "라이브러리, Bean 설정, 화면 파일만 옮겨 전환했습니다. 자세한 내용은 보고서 맨 위의 전환 안내에 있습니다.",
    "some of the project's own classes, libraries, bean definitions or settings were not carried over — see "
    "\"Framework conversion\" for the list by reason":
        "원본 프로젝트가 직접 만든 클래스, 라이브러리, Bean 정의, 설정 가운데 결과 프로젝트에 옮기지 않은 것이 있습니다. "
        "보고서 맨 위 전환 안내에 이유별 목록이 있습니다.",
    "after the build passed, the LLM rewrote classes that used the framework and they came into the result with their "
    "beans; start-up was not tried — see \"Classes rewritten from the framework\" under \"Framework conversion\"":
        "빌드가 성공한 뒤 옛 프레임워크를 쓰던 클래스를 LLM이 다시 작성해, 그 클래스와 Bean 정의를 결과 프로젝트에 "
        "넣었습니다. 애플리케이션은 시작해 보지 않았습니다. 보고서 맨 위 전환 안내의 「프레임워크를 쓰던 클래스를 옮겨 쓴 "
        "결과」에서 클래스마다 동작을 확인해 주세요.",
    "the LLM rewrite of the framework classes was rolled back and the tree could not be put back to the commit before "
    "it: the delivered tree was not confirmed by any build — see Manual follow-ups":
        "LLM이 다시 작성한 클래스를 되돌렸지만 프로젝트를 다시 작성하기 전 상태로 되돌리지 못했습니다. 결과는 어느 "
        "빌드로도 확인되지 않았습니다. 「확인해 주세요」의 첫 항목을 봐 주세요.",
    "after the build passed, definitions of the imported Spring XML were moved to Java configuration classes, by the LLM "
    "or by a fixed rule; start-up was not tried — see \"Bean definitions as Java configuration\"":
        "빌드가 통과한 뒤 애플리케이션 클래스가 불러오던 XML의 설정을 LLM이나 정해진 규칙으로 Java 설정 클래스로 옮겼습니다. "
        "애플리케이션은 띄워 보지 않았습니다. 「XML 빈 설정을 Java 설정으로 옮겼습니다」와 「확인해 주세요」를 봐 주세요.",
    "the step that rewrote the XML bean definitions as Java configuration could not put the tree back to the commit "
    "before it: the delivered tree may hold part of the rewrite and was not confirmed by any build — see Manual "
    "follow-ups":
        "XML 빈 설정을 Java 설정으로 옮겼다가 되돌리려 했지만 되돌리지 못했습니다. 넘겨드린 결과에 옮긴 내용 일부가 "
        "남아 있을 수 있고, 어느 빌드로도 확인되지 않았습니다. 「확인해 주세요」의 첫 항목을 봐 주세요.",
    " — renamed by sbmig in JSP / tag files (page imports, useBean, scriptlets); OpenRewrite does not parse JSPs":
        " — sbmig가 JSP / 태그 파일(page import, useBean, 스크립틀릿)의 이름을 바꿨습니다. OpenRewrite는 JSP를 읽지 "
        "않습니다.",
    "artifacts.parent_manages_spring_boot is true but the in-house parent chain does not import the Spring Boot "
    "BOM: the versions it does not manage were pinned from the target Boot BOM — import spring-boot-dependencies in "
    "base-parent (see the Handover's first line)":
        "artifacts.parent_manages_spring_boot가 true인데 사내 부모 pom이 Spring Boot BOM을 import하지 않습니다. 부모 pom에 "
        "버전이 없는 의존성은 Spring Boot BOM의 버전을 pom에 직접 적었습니다. base-parent에서 spring-boot-dependencies를 "
        "import하도록 해 주세요(「확인해 주세요」의 첫 항목 참고).",
    "the run ended for an infrastructure reason (LLM gateway, Maven, JDK, repository / Nexus, disk), not because of "
    "the project: fix the environment and run it again (a fleet re-queues the project)":
        "프로젝트 문제가 아니라 실행 환경(LLM 게이트웨이, Maven, JDK, 저장소 / Nexus, 디스크) 문제로 실행이 "
        "끝났습니다. 환경을 고친 뒤 다시 실행해 주세요(fleet에서는 이 프로젝트를 다시 대기열에 넣습니다).",
    "the project had no pom.xml at its root but sibling poms that depend on each other (e.g. APP/BATCH, APP/WEB, APP/EAR) or one aggregator below the root (e.g. APP/pom.xml listing ../DEV): sbmig generated a root aggregator pom so they build in one reactor (layout.generate_aggregator); in a full migration the restructure then merges them into the company layout":
        "프로젝트 루트에 pom.xml이 없고, 서로 의존하는 pom들(예: APP/BATCH, APP/WEB, APP/EAR)이나 루트 아래 집계 pom "
        "하나(예: ../DEV를 나열한 APP/pom.xml)만 있어서 sbmig가 루트 집계 pom을 만들었습니다. 한 reactor로 함께 "
        "빌드합니다(layout.generate_aggregator). 전체 이관에서는 그 다음에 회사 표준 구조로 합칩니다.",
    "a top pom whose folder holds nothing but the pom was left out of this project without a root pom (nothing to build); the file is left as it is":
        "루트 pom이 없는 프로젝트에서 폴더에 pom 파일만 있는 최상위 pom은 빌드할 것이 없어 이번 실행에서 뺐습니다. "
        "파일은 그대로 두었습니다.",
    "an unreadable pom.xml that no pom lists as a module or names as its parent was left out of this run and named once; what it would build was neither converted nor built, and the file is left as it is":
        "XML로 읽을 수 없고 어느 pom도 모듈이나 부모로 가리키지 않는 pom.xml 파일은 이번 실행에서 빼고 한 번 알렸습니다. "
        "그 pom이 빌드하던 소스가 있다면 변환하거나 빌드하지 않았고, 파일은 그대로 두었습니다.",
    "sbmig set the <modules> of profiles aside for this run and could not put every one of them back: put the elements recorded in logs/profile-modules.json back before you build":
        "sbmig가 실행하는 동안 치워 둔 프로필의 모듈 목록을 모두 되돌리지 못했습니다. 빌드하기 전에 "
        "logs/profile-modules.json에 기록된 요소를 다시 넣어 주세요.",
    "the generated root pom was used only while the run worked and is not in the result; build from the top pom's folder as before":
        "sbmig가 만든 루트 pom은 실행하는 동안에만 썼고 결과에는 넣지 않았습니다. 빌드는 예전처럼 최상위 pom이 있는 "
        "폴더에서 하시면 됩니다.",
    "the input was an EAR pom whose modules are not in the directory (e.g. APP/EAR alone): run sbmig on the directory that contains every module":
        "올린 프로젝트가 EAR pom인데 EAR에 묶인 모듈이 폴더에 없습니다(예: APP/EAR만 올린 경우). 모든 모듈이 들어 있는 "
        "상위 폴더로 다시 실행해 주세요.",
    "an EAR module (application-server packaging) was dropped: its modules were merged and the boot module is deployed instead; descriptors are kept under asis-ear/ and the context root is a follow-up":
        "EAR 모듈(애플리케이션 서버용 패키징)을 없앴습니다. 모듈은 합치고 boot 모듈을 대신 배포합니다. 배포 디스크립터는 "
        "asis-ear/에 남겼으니 context root 설정은 직접 확인해 주세요.",
    "a WAR dependency (maven-war-plugin overlay) was moved from the jar modules to the boot WAR — the overlay WAR must be resolvable from your repositories":
        "WAR 의존성(maven-war-plugin overlay)을 jar 모듈에서 boot WAR로 옮겼습니다. overlay WAR는 설정된 저장소(사내 "
        "Nexus)에서 받을 수 있어야 합니다.",
    "files under the folder of a merged module that the restructure did not move were left in place — they are not part of the migrated build; see the Handover line per folder":
        "합친 모듈 폴더에서 재구성이 옮기지 않은 파일은 원래 위치에 그대로 두었습니다. 이관한 빌드에는 들어가지 않습니다. "
        "폴더마다 남긴 안내를 확인해 주세요.",
    "web content that no pom references (e.g. a STATIC/ folder with JSPs / downloads) was left in place — serve it as before or move it into the front module":
        "어떤 pom도 참조하지 않는 웹 콘텐츠(예: JSP와 다운로드 파일이 있는 STATIC/)는 그대로 두었습니다. 전처럼 웹 "
        "서버에서 제공하거나 front 모듈로 옮겨 주세요.",
    "OpenRewrite could not parse some source files (see the phase notes / rewrite log): recipes that need type "
    "information skipped them; what that leaves shows up in the build":
        "OpenRewrite가 일부 소스 파일을 읽지 못했습니다(단계 메모와 rewrite 로그 참고). 타입 정보가 필요한 레시피는 그 "
        "파일을 건너뛰었고, 그 때문에 생기는 오류는 빌드에서 드러납니다.",
    "web.xml servlets / filters / listeners / error pages were turned into a generated WebXmlRegistrations "
    "@Configuration in the boot module (web.xml itself is not read by Spring Boot) — verify the mappings in the "
    "Handover":
        "web.xml의 서블릿 / 필터 / 리스너 / 오류 페이지를 boot 모듈에 생성한 WebXmlRegistrations @Configuration으로 "
        "옮겼습니다(Spring Boot는 web.xml을 읽지 않습니다). 매핑이 맞는지 확인해 주세요.",
    "javax EE API jars are still on the resolved classpath after the migration (section \"javax API jars still on "
    "the classpath\"): the direct dependencies that drag them in are compiled against javax and need Jakarta builds":
        "전환 뒤에도 javax EE API jar가 클래스패스에 남아 있습니다(「클래스패스에 남은 javax API jar」 참고). 이 jar를 "
        "가져오는 직접 의존성이 javax 기준으로 컴파일되어 있어 Jakarta 빌드가 필요합니다.",
    # ---- classpath에 남은 javax API jar
    "javax API jars still on the classpath": "클래스패스에 남은 javax API jar",
    "| javax API jars | {n} |": "| javax API jar | {n}개 |",
    " ← declared in the pom": " ← pom에 직접 선언",
    "{n} javax EE API jar(s) are still on the resolved classpath after the migration (`mvn dependency:tree`). The "
    "library in \"via\" is compiled against javax: code that passes jakarta.* types to it does not compile, and it "
    "fails at runtime.":
        "전환 뒤에도 javax EE API jar {n}개가 클래스패스에 남아 있습니다(`mvn dependency:tree`). \"via\" 칸의 "
        "라이브러리는 javax 기준으로 컴파일되어 있어서, jakarta.* 타입을 넘기는 코드는 컴파일되지 않고 실행 중에도 "
        "실패합니다.",
    "| artifact | module | scope | via (direct dependency) | declared in pom | what to do |":
        "| 아티팩트 | 모듈 | scope | via (직접 의존성) | pom에 선언 | 할 일 |",
    "(root)": "(루트)",
    "no": "아니오",
    "raise to {version} (jakarta.* since {since})": "{version} 버전으로 업그레이드 ({since}부터 jakarta.*)",
    "coordinates changed: relocate to `{key}:{version}` (jakarta.* since {since})":
        "새 좌표 `{key}:{version}` 사용 ({since}부터 jakarta.*)",
    ", requires Java {java}": ", Java {java} 이상 필요",
    "in-house → Jakarta build": "사내 아티팩트: Jakarta 빌드 필요",
    "upgrade / replace": "업그레이드 또는 교체",
    "remove the declaration from the pom": "pom에서 선언 삭제",
    "every build ran with `-Dmaven.test.skip=true` (build.skip_test_compile): test sources were neither compiled nor "
    "run — the owning team compiles and fixes them":
        "모든 빌드를 `-Dmaven.test.skip=true`로 실행했습니다(build.skip_test_compile). 테스트 소스는 컴파일도 실행도 "
        "하지 않았으니 담당 팀이 컴파일하고 고쳐 주세요.",
    "main code builds, but test sources only compile with `-Dmaven.test.skip=true` (see follow-ups) — fix the "
    "tests before relying on CI":
        "메인 코드는 빌드되지만 테스트 소스는 `-Dmaven.test.skip=true`로 건너뛰어야 빌드됩니다(「확인해 주세요」 참고). "
        "CI에 맡기기 전에 테스트를 고쳐 주세요.",
    "main code compiles and packages, but some tests fail at runtime: the jar was built with `-DskipTests` "
    "(failing tests listed in follow-ups / unresolved)":
        "메인 코드는 컴파일과 패키징이 되지만 일부 테스트가 실행 중 실패합니다. jar는 `-DskipTests`로 빌드했습니다(실패한 "
        "테스트는 「확인해 주세요」와 「해결하지 못한 오류」에 있습니다).",
    "the run hit `loop.max_total_minutes`; remaining loops were skipped, verify still ran":
        "실행 시간이 `loop.max_total_minutes`에 도달했습니다. 남은 수정은 건너뛰고 최종 빌드는 실행했습니다.",
    "the run used all `loop.max_llm_calls`; remaining clusters were escalated":
        "LLM 호출 한도(`loop.max_llm_calls`)를 모두 썼습니다. 남은 오류는 「진행하지 않은 항목」으로 넘겼습니다.",
    "dry run: decisions were computed but nothing was applied": "dry run: 무엇을 할지 정하기만 하고 아무것도 적용하지 않았습니다.",
    "the run stopped early (see follow-ups for the reason)": "실행이 중간에 멈췄습니다(이유는 「확인해 주세요」에 있습니다).",
    "Maven was not runnable on this machine": "이 서버에서 Maven을 실행할 수 없었습니다.",
    "the LLM failed twice in a row (transport/config); the cases still needing a fix script are listed as blocked "
    "(llm_unavailable) — stored scripts and the final build still ran":
        "LLM 호출이 연속 두 번 실패했습니다(연결 또는 설정 문제). 아직 수정 스크립트가 필요한 오류는 「진행하지 않은 "
        "항목」(llm_unavailable)에 넣었습니다. 저장된 스크립트와 최종 빌드는 그대로 실행했습니다.",
    "the configured in-house parent POM (or a build extension it declares) is not resolvable — nothing can build until it is (see Blocked)":
        "설정한 사내 부모 pom(또는 부모 pom이 선언한 빌드 확장)을 저장소에서 받지 못했습니다. 받을 수 있을 때까지 아무것도 "
        "빌드할 수 없습니다(「진행하지 않은 항목」 참고).",
    "Maven (3.8.1+) refused an HTTP repository through its blocker mirror (maven-default-http-blocker): the project and "
    "sbmig are not the cause — fix the Maven settings (see the Handover's first line)":
        "Maven(3.8.1 이상)이 차단 미러(maven-default-http-blocker)로 HTTP 저장소를 막았습니다. 프로젝트나 sbmig 문제가 "
        "아닙니다. Maven settings를 고쳐 주세요(「확인해 주세요」의 첫 항목 참고).",
    "the run was stopped on purpose after this phase (--stop-after)":
        "--stop-after 옵션에 따라 이 단계 뒤에서 실행을 멈췄습니다.",
    "the run stopped early (see Blocked / follow-ups)":
        "실행이 중간에 멈췄습니다(「진행하지 않은 항목」과 「확인해 주세요」 참고).",
    # ---- inventory.md(`sbmig inventory`, sbmig/report/inventory.py)
    "# Webapp inventory — {name}": "# 웹앱 인벤토리 — {name}",
    "Read-only scan of a directory without a pom (scanned {at}). Nothing was changed.":
        "pom이 없는 폴더를 읽기만 하고 살펴봤습니다({at}). 아무것도 바꾸지 않았습니다.",
    "| Item | Value |": "| 항목 | 값 |",
    "| Root | `{root}` |": "| 루트 | `{root}` |",
    "| Webapp roots | {n} |": "| 웹앱 루트 | {n} |",
    "| JSP files | {n} |": "| JSP 파일 | {n} |",
    "| Source roots / .java files | {roots} / {files} |": "| 소스 루트 / .java 파일 | {roots} / {files} |",
    "| Jars known / unknown / ignored | {known} / {unknown} / {ignored} |":
        "| jar 좌표 확인 / 미확인 / 제외 | {known} / {unknown} / {ignored} |",
    "| Class files (Java level) | {n} ({java}) |": "| 클래스 파일 (Java 버전) | {n} ({java}) |",
    "| Duplicate classes | {n} |": "| 중복 클래스 | {n} |",
    "| Build files found | {files} |": "| 찾은 빌드 파일 | {files} |",
    "| Warnings | {n} |": "| 경고 | {n} |",
    "## Warnings": "## 경고",
    "## Webapp roots": "## 웹앱 루트",
    "No directory with a `WEB-INF` was found.": "`WEB-INF`가 있는 폴더를 찾지 못했습니다.",
    "| web.xml | {path} (Servlet {spec}) |": "| web.xml | {path} (Servlet {spec}) |",
    "| Servlets / filters / listeners / taglibs | {s} / {f} / {l} / {t} |":
        "| 서블릿 / 필터 / 리스너 / taglib | {s} / {f} / {l} / {t} |",
    "| Frameworks | {fw} |": "| 프레임워크 | {fw} |",
    "| JNDI resources | {names} |": "| JNDI 리소스 | {names} |",
    "| JSP files | {n} {sample} |": "| JSP 파일 | {n} {sample} |",
    "| Static files | {n} |": "| 정적 파일 | {n} |",
    "| Spring XML | {files} |": "| Spring XML | {files} |",
    "| WEB-INF/lib jars (ignored files) | {n} ({ignored}) |": "| WEB-INF/lib jar (제외한 파일) | {n} ({ignored}) |",
    "| WEB-INF/classes | {n} class file(s), Java {java} |": "| WEB-INF/classes | 클래스 파일 {n}개, Java {java} |",
    "| Classes without source | {n} {sample} |": "| 소스가 없는 클래스 | {n} {sample} |",
    "## Jars": "## jar 목록",
    "No jars under `WEB-INF/lib`.": "`WEB-INF/lib`에 jar가 없습니다.",
    "| Jar | Version | Coordinates guess | sha1 | Note |": "| jar | 버전 | 추정 좌표 | sha1 | 비고 |",
    "backup: Tomcat does not load it (left out of the pom)": "백업 파일: Tomcat이 읽지 않으므로 pom에서 제외",
    "unknown coordinates": "좌표 미확인",
    "Other files under `WEB-INF/lib` (ignored): {files}": "`WEB-INF/lib`의 그 밖의 파일 (제외): {files}",
    "## Source roots": "## 소스 루트",
    "No `.java` files were found.": "`.java` 파일을 찾지 못했습니다.",
    "| Source root | Files | Packages | Encoding | javax imports | Frameworks | JDK internals | Webapp |":
        "| 소스 루트 | 파일 | 패키지 | 인코딩 | javax import | 프레임워크 | JDK 내부 API | 웹앱 |",
    "{n} class(es) exist in more than one source root: {sample}": "여러 소스 루트에 같은 클래스가 {n}개 있습니다: {sample}",
    "## Maven module proposal": "## Maven 모듈 제안",
    "Nothing to propose (no webapp root and no sources).": "제안할 내용이 없습니다(웹앱 루트도 소스도 없습니다).",
    "A guess for the pom synthesis — change it if the split is wrong.":
        "pom 생성을 위해 추정한 모듈 구성입니다. 맞지 않으면 고쳐 주세요.",
    "| Module | Packaging | Webapp dir | Source dirs | Java | Jars known / unknown |":
        "| 모듈 | 패키징 | 웹앱 폴더 | 소스 폴더 | Java | jar 좌표 확인 / 미확인 |",
    "## What to do next": "## 다음에 할 일",
    "1. Check the coordinates of the unknown jars and add the company ones to "
    "`knowledge/libraries/jar_names.yml` (stem → groupId:artifactId), then re-run `sbmig inventory`.":
        "1. 좌표를 모르는 jar의 좌표를 확인하고, 사내 jar는 `knowledge/libraries/jar_names.yml`에 추가한 뒤"
        "(stem → groupId:artifactId) `sbmig inventory`를 다시 실행해 주세요.",
    "2. Confirm the module split above (one module per webapp root; shared sources need a common jar).":
        "2. 위 모듈 구성이 맞는지 확인해 주세요(웹앱 루트마다 모듈 하나, 공유 소스는 공통 jar가 필요합니다).",
    "3. Round 2: `sbmig synthesize-pom` will write the poms from `inventory.json` (not available yet).":
        "3. 다음 단계에서 `sbmig synthesize-pom`이 `inventory.json`으로 pom을 만들 예정입니다(아직 지원하지 않습니다).",
}}


# ---------------------------------------------------------------------------------------------------------------------
# 규칙이 함수로 문장을 만들 때 쓰는 도우미
# ---------------------------------------------------------------------------------------------------------------------
FRAMEWORK_OWNER_KO = ("프로젝트 안에서는 고칠 수 없습니다. 프레임워크 담당자가 jakarta 빌드를 제공해야 합니다. sbmig는 프레임워크 "
                      "버전을 그대로 둡니다.")
LEFT_ALONE_KO = "이 항목은 일부러 손대지 않았습니다."


def _where_ko(where: str) -> str:
    """``module `x``` / ``the root module`` / ``the pom of …`` 같은 위치 표현을 한국어로 바꾼다."""
    w = (where or "").strip()
    if w == "the root module":
        return "루트 모듈"
    m = re.match(r"^module `([^`]+)`$", w)
    if m:
        return f"모듈 `{m.group(1)}`"
    m = re.match(r"^the root `pom\.xml`$", w)
    if m:
        return "루트 `pom.xml`"
    m = re.match(r"^the pom of (.+)$", w)
    if m:
        return f"{_where_ko(m.group(1))}의 pom"
    return w


def _api_subject(m: "re.Match[str]") -> str:
    """외부 라이브러리 API 문구의 머리를 만든다. 라이브러리와 클래스, 아직 받는 javax 타입을 담는다."""
    a, o, t = m.group("a"), m.group("o"), m.group("t")
    who = f"`{a}` 라이브러리" + (f"(클래스 `{o}`)" if o else "")
    return f"{who}가 아직 `{t}` 타입을 받습니다" if t else f"{who}의 API가 이 코드와 맞지 않습니다"


def _mvn_holds_ko(text: str) -> str:
    """``.mvn`` 폴더에 든 것을 기록한 영어 목록에서 설명 단어만 한국어로 바꾼다. 옵션과 파일 이름은 그대로 둔다."""
    out = text
    for en, ko in (("other files: ", "그 밖의 파일: "), ("maven.config: empty", "maven.config: 비어 있음"),
                   ("extensions.xml: no extension", "extensions.xml: 확장 없음")):
        out = out.replace(en, ko)
    return re.sub(r"\(\+(\d+) more\)", r"(외 \1개)", out)


def _repos_ko(text: str) -> str:
    return "" if text.strip() == "the configured repositories" else f"(확인한 저장소: {text})"


def _no_root_why_ko(why: str) -> str:
    """루트 pom이 없는 이유(``aggregator.no_root_pom_reason``)를 한국어로 바꾼다."""
    if why == "layout.generate_aggregator is off":
        return "layout.generate_aggregator 설정이 꺼져 있습니다"
    m = re.match(r"^the top-level poms \((?P<l>.*)\) hold (?P<n>\d+) aggregator poms \((?P<a>.*)\) that are not linked to "
                 r"each other — independent applications, not separate deployable services \(MSA\)$", why)
    if m:
        return (f"최상위 pom({m.group('l')})에 서로 연결되지 않은 집계 pom {m.group('n')}개({m.group('a')})가 있습니다. "
                "서로 독립된 애플리케이션이고 MSA 서비스도 아닙니다")
    m = re.match(r"^the top-level poms \((?P<l>.*)\) do not form one application: they are not linked to each other "
                 r"\(no <module> or dependency between them\) and are not separate deployable services \(MSA\)$", why)
    if m:
        return (f"최상위 pom({m.group('l')})이 서로 연결되어 있지 않아(<module>이나 의존성이 없음) 한 애플리케이션이 "
                "아니고, MSA 서비스도 아닙니다")
    m = re.match(r"^no aggregator pom could be planned \(top-level poms: (?P<l>.*)\)$", why)
    if m:
        return f"집계 pom을 만들 수 없었습니다(최상위 pom: {m.group('l')})"
    return why


def _left_out_poms_ko(m: "re.Match[str]") -> str:
    """루트 pom이 묶지 않아 이관하지 않은 pom을 알리는 줄을 한국어로 바꾼다. 경로마다 백틱으로 감싼다."""
    poms = ", ".join(f"`{x.strip()}`" for x in m.group("poms").split(","))
    where = f"`{m.group('d')}/pom.xml`"
    if m.group("gen"):
        where += "이나 sbmig가 만든 루트 pom"
    return (f"{poms} 파일은 어느 pom에도 나열되어 있지 않고 여기에 의존하는 모듈도 없어서 이관하지 않았습니다. "
            f"애플리케이션에 필요한 pom이면 {where}의 `<modules>`에 추가한 뒤 마이그레이션을 다시 요청해 주세요.")


# 루트 집계 pom을 만든 이유(sbmig.analyze.aggregator의 reason). 예전 문장의 "and the restructure"도 받는다
_AGG_RUN = r" — a root aggregator pom listing (?P<list>.+?) lets Maven(?: and the restructure)? run from the project root"
_AGG_WHY_TOP = re.compile(r"^no pom\.xml at the project root; (?P<top>\S+) (?:aggregates the project \((?P<n>\d+) poms"
                          r"(?:, incl\. (?P<out>.+?) beside it)?\)|is the only top-level pom with something to build "
                          r"\((?P<po>.+?) (?:holds only its pom|hold only their pom)\)|is the only top-level pom)"
                          + _AGG_RUN + "$")
_AGG_WHY_ONE = re.compile(r"^no pom\.xml at the project root; (?P<agg>\S+) is the only aggregator pom \((?P<n>\d+) poms\)"
                          r"(?: and (?P<others>.+?) depend on it \((?P<edges>.+?)\))?" + _AGG_RUN +
                          r"(?:; joined through a <parent>: (?P<par>.+?))?"
                          r"(?:; not listed by it and not linked: (?P<ex>.+?) \(left out — add them to its <modules> if "
                          r"they belong to the application\))?$")
_AGG_WHY_SIB = re.compile(r"^no pom\.xml at the project root; (?P<n>\d+) poms (?:depend on each other|"
                          r"(?P<par>are linked by dependencies or a <parent>)) \((?P<edges>.+)\) and "
                          r"were built one by one — a root aggregator pom builds them in one reactor$")


def parent_pairs_ko(text: str) -> str:
    """``A/pom.xml (parent B/pom.xml), C/pom.xml`` 목록을 한국어로 바꾼다. 경로마다 백틱으로 감싼다."""
    out = []
    for item in text.split(", "):
        m = re.match(r"^(?P<pom>.+) \(parent (?P<par>.+)\)$", item)
        out.append(f"`{m.group('pom')}`(부모 `{m.group('par')}`)" if m else f"`{item}`")
    return ", ".join(out)


def _parent_linked_ko(m: "re.Match[str]") -> str:
    """부모 pom이 애플리케이션 안에 있어 함께 바꾸고 빌드한 pom을 알리는 줄을 한국어로 바꾼다."""
    more = f"과 그 밖의 {m.group('more')}개 pom은" if m.group("more") else "은"
    return (f"{parent_pairs_ko(m.group('poms'))} 파일{more} 어느 `<modules>`에도 없지만 부모 pom이 이 애플리케이션 안에 "
            "있어서 함께 바꾸고 빌드했습니다. 더 쓰지 않는 모듈이면 그 폴더를 지운 뒤 다시 요청해 주세요.")


def _unlisted_poms_ko(m: "re.Match[str]") -> str:
    """루트 pom.xml이 나열하지 않아 바꾸지도 빌드하지도 않은 pom을 알리는 줄을 한국어로 바꾼다."""
    more = f"과 그 밖의 {m.group('more')}개 pom은" if m.group("more") else "은"
    return (f"{parent_pairs_ko(m.group('poms'))} 파일{more} 루트 `pom.xml`의 `<modules>`로 이어져 있지 않아서 바꾸지 "
            "않았고 빌드하지도 않았습니다. 그 폴더의 소스도 받은 그대로입니다. "
            + ("부모 pom이 이번에 바뀐 pom은 지금 상태로는 빌드되지 않습니다. " if m.group("tail") else "")
            + "애플리케이션에 필요한 모듈이면 루트 `pom.xml`의 `<modules>`에 추가한 뒤 다시 요청해 주세요.")


def pom_only_ko(m: "re.Match[str]") -> str:
    """pom 파일만 있어 이번 실행에서 뺀 pom을 알리는 줄을 한국어로 바꾼다. 경로는 파일이라 폴더라고 부르지 않는다.
    XML로 읽지 못해 이번 실행에 들지 않는 pom의 줄도 여기서 바꾼다."""
    if m.group("unread") is not None:
        return (f"`{m.group('pom')}`: 이 pom 파일은 XML로 읽을 수 없고 어느 pom도 모듈이나 부모로 가리키지 않아 "
                "이번 실행에 넣지 않았습니다. 이 pom이 빌드하던 소스가 있다면 변환하거나 빌드하지 않았습니다. "
                "파일은 그대로 두었습니다.")
    out = (f"`{m.group('pom')}`: 이 pom이 있는 폴더에는 pom 파일만 있어 빌드할 것이 없으므로 이번 실행에서 뺐습니다. "
           "파일은 그대로 두었습니다.")
    return out + (" 만든 프로젝트에는 들어 있지 않습니다." if m.group("conv") else "")


def _spans(text: str, sep: str = ", ") -> str:
    """목록의 항목마다 백틱으로 감싸 쉼표로 잇는다."""
    return ", ".join(f"`{x.strip()}`" for x in text.split(sep) if x.strip())


# 프로필 안에서만 나열되어 루트 집계 pom에 덧붙인 모듈과 넣지 않은 pom(aggregator._add_profile_modules)
_AGG_PROFILES = re.compile(r"^(?P<base>.+?)(?:; listed only inside profiles: (?P<pl>.+?) — the root aggregator pom "
                           r"lists them too, and while sbmig runs those profile lists are set aside, so each module is "
                           r"built once whatever profile is active)?(?:; not listed: (?P<sk>.+))?$")
# 꼬리 문장의 pom 하나 몫. 프로필 id에 쉼표, 쌍반점, 괄호가 있어도 pom 경로(…pom.xml)를 기준으로 나눈다
_AGG_PIECE_SPLIT = re.compile(r"; (?=[^;()]*?pom\.xml \()")
_AGG_PROFILE_PIECE = re.compile(r"^(?P<pom>[^()]*?pom\.xml) \((?P<ids>.*)\): (?P<dirs>.+)$")
_AGG_SKIPPED_ITEM = re.compile(r"(?P<p>[^()]+?) \((?P<r>same coordinates as [^()]+?)\)(?:, |$)")
_SKIP_SAME = re.compile(r"^same coordinates as (?P<o>.+)$")


def _skip_reason_ko(reason: str) -> str:
    """루트 집계 pom에 넣지 않은 이유 하나를 한국어로 바꾼다. 모르는 모양이면 고정 문구만 바꾼다."""
    m = _SKIP_SAME.match(reason)
    if m:
        return f"`{m.group('o')}` 파일과 좌표가 같음"
    return reason.replace("same coordinates as ", "좌표가 같음: ")


def _skipped_items_ko(sk: str) -> str:
    """생성한 루트 pom에 넣지 않은 pom 목록을 한국어로 바꾼다. 목록은 ``<path> (<이유>)``를 쉼표로 이은 것이다.
    경로에 괄호가 있어 항목으로 나눌 수 없으면 목록 모양은 두고 이유 문구만 바꾼다."""
    items = list(_AGG_SKIPPED_ITEM.finditer(sk))
    if items and "".join(m.group(0) for m in items) == sk:
        return ", ".join(f"`{m.group('p')}`({_skip_reason_ko(m.group('r'))})" for m in items)
    return _skip_reason_ko(sk)                  # 경로가 괄호를 담아 나눌 수 없으면 값은 그대로 두고 문구만 바꾼다


def _agg_profiles_ko(pl: str | None, sk: str | None) -> str:
    """프로필로만 닿아 덧붙인 모듈과 넣지 않은 pom을 알리는 한국어 문장을 반환한다. 둘 다 없으면 빈 문자열이다.
    값 바로 뒤에는 받침에 따라 모양이 바뀌는 조사를 쓰지 않는다. 나눌 수 없는 값은 그대로 문장에 넣는다."""
    out = ""
    if pl:
        pieces = []
        for piece in _AGG_PIECE_SPLIT.split(pl):
            m = _AGG_PROFILE_PIECE.match(piece)
            if m is None:
                pieces = [pl]                   # id가 나눌 수 없는 모양이면 값 전체를 그대로 쓴다
                break
            pieces.append(f"`{m.group('pom')}`(프로필 {m.group('ids')}): {_spans(m.group('dirs'))}")
        out += (f" 프로필 안에서만 나열된 모듈도 루트 pom에 함께 넣었습니다: {'; '.join(pieces)}. 실행하는 동안 그 "
                "프로필의 모듈 목록은 치워 두어, 어떤 프로필이 켜져도 모듈이 한 번씩만 빌드됩니다.")
    if sk:
        out += f" 루트 pom에 넣지 않은 pom: {_skipped_items_ko(sk)}."
    return out


def _root_removed_profiles_ko(m: "re.Match[str]") -> str:
    """프로필 모듈도 나열했던 임시 루트 pom을 지운 뒤의 인수인계 줄을 한국어로 바꾼다."""
    return ("프로젝트 루트에 pom.xml이 없어 실행하는 동안에만 임시 루트 pom을 만들어 썼고 결과에는 넣지 않았습니다. "
            f"프로필 안에서만 나열된 모듈({_spans(m.group('mods'))})도 그 pom에 넣어 함께 빌드했고, 그동안 치워 둔 "
            f"프로필의 모듈 목록은 원래대로 되돌렸습니다. 빌드는 예전처럼 `{m.group('b')}`에서, 그 모듈을 나열한 "
            f"프로필({m.group('ids')}) 가운데 쓰시던 것을 지정해 하시면 됩니다.")


def _profile_twice_ko(m: "re.Match[str]") -> str:
    """결과의 루트 pom이 나열한 모듈을 다른 pom의 프로필도 나열한다는 인수인계 줄을 한국어로 바꾼다."""
    out = (f"루트 pom.xml이 나열한 모듈({_spans(m.group('mods'))})은 `{m.group('pom')}` 파일의 프로필({m.group('ids')})에도 "
           f"있습니다. 루트에서는 프로필 없이 빌드하거나, 예전처럼 `{m.group('m')}`에서 프로필을 지정해 빌드해 주세요. "
           "루트에서 그 프로필을 지정하면 같은 모듈이 두 번 나열되어 Maven이 멈춥니다.")
    if m.group("dids") is not None:
        out += (f" 프로필({m.group('dids')})은 기본으로 켜지므로 루트에서 프로필 없이 빌드해도 두 번 나열됩니다. 예전처럼 "
                f"`{m.group('dm')}`에서 빌드하거나 루트 pom.xml에서 그 모듈을 빼 주세요.")
    return out


def _profile_lists_moved_ko(m: "re.Match[str]") -> str:
    """생성한 루트 pom이 남아 프로필의 모듈 목록을 뺀 pom을 알리는 인수인계 줄을 한국어로 바꾼다."""
    out = (f"같은 모듈이 두 번 나열되면 Maven이 빌드를 멈추기 때문에 `{m.group('pom')}` 파일의 프로필({m.group('ids')})에서 "
           "모듈 목록을 뺐습니다.")
    if m.group("mods"):
        out += (f" 그 모듈({_spans(m.group('mods'))})은 이제 루트 pom.xml에서 직접 나열합니다. 빌드는 프로젝트 루트에서 "
                "하시면 됩니다.")
    out += f" `{m.group('m')}`에서 그 프로필로 빌드하면 이 모듈들은 함께 빌드되지 않습니다."
    if m.group("places"):
        out += (f" 이제 어느 pom도 나열하지 않는 모듈({_spans(m.group('places'))})이 있습니다. 빌드해야 하는 모듈은 루트 "
                "pom.xml에 추가해 주세요.")
    for t in _SAME_TAIL.finditer(m.group("tail") or ""):
        d, o, lister = t.group("d"), t.group("o"), t.group("l")
        where = "루트 pom.xml" if lister == "the root pom.xml" else f"`{lister}`"
        out += (f" `{d}` 모듈은 `{o}` 모듈과 좌표가 같아 한 빌드에는 둘 가운데 하나만 넣을 수 있습니다. 이번 실행은 "
                f"`{o}` 모듈만 빌드해서 확인했습니다. `{d}` 모듈은 빌드하지 않았으므로 이관 뒤에 빌드되는지는 확인하지 "
                f"못했습니다. 이제 `{d}` 모듈을 고르는 프로필은 없습니다. 나열하려면 {where} 파일에서 `{o}` 대신 넣어야 "
                "하며, 함께 나열하면 Maven이 멈춥니다.")
    return out


# 좌표가 같은 pom 때문에 빌드하지 못하게 된 모듈마다 이동 줄 끝에 붙는 문장(orchestrator.PROFILE_LISTS_MOVED_SAME)
_SAME_TAIL = re.compile(r"; (?P<d>[^;]+?) has the same coordinates as (?P<o>[^;]+?), and a build can hold only one of "
                        r"them: this run built and checked (?P=o) only; (?P=d) was not built, so nothing says that it "
                        r"builds after the migration; no profile chooses (?P=d) any more, and it can be listed only in "
                        r"place of (?P=o) in (?P<l>[^;]+?), never next to it(?=; |$)")


def _root_removed_early_ko(m: "re.Match[str]") -> str:
    """프로젝트를 바꾸기 전에 끝나 임시 루트 pom을 지우고 프로필 목록을 되돌린 실행의 접수 줄을 한국어로 바꾼다."""
    why = ("dry run은 아무것도 적용하지 않으므로" if m.group("why") == "a dry run applies nothing"
           else "실행이 프로젝트를 바꾸기 전에 끝났으므로")
    out = (f"프로젝트 루트에 pom.xml이 없어 sbmig가 최상위 pom({_spans(m.group('mods'))})을 나열하는 임시 루트 pom을 "
           f"만들고 프로필의 모듈 목록을 치워 두었습니다. {why} 루트 pom을 지웠")
    if m.group("tail"):
        return out + "고 그 목록도 원래대로 되돌렸습니다."
    return out + "습니다."


def _profile_skipped_ko(m: "re.Match[str]") -> str:
    """생성한 루트 pom에 넣지 않아 빌드하지 않은 pom을 알리는 인수인계 줄을 한국어로 바꾼다."""
    poms, whys = m.group("poms").split(", "), m.group("why").split("; ")
    if len(poms) == len(whys):                  # pom마다 그 이유를 붙인다
        why = "; ".join(f"`{p}`: {_skip_reason_ko(w)}" for p, w in zip(poms, whys))
    else:
        why = "; ".join(_skip_reason_ko(w) for w in whys)
    return (f"루트 pom에 넣지 않은 pom이 있습니다({_spans(m.group('poms'))}). {why}. 이 pom은 이번 실행에서 빌드하지 "
            "않았습니다.")


def _not_set_aside_why_ko(why: str) -> str:
    """실행하는 동안 프로필의 모듈 목록을 잠시 치워 두려 했지만 그러지 못한 이유를 한국어로 바꾼다.
    모르는 모양의 이유는 영어 그대로 반환한다."""
    m = re.match(r"^(?P<pom>.+?): the module entry (?P<t>.+) of profile (?P<id>.*) cannot be followed$", why)
    if m:
        return f"`{m.group('pom')}` 파일의 프로필 {m.group('id')}에 있는 모듈 항목(`{m.group('t')}`)은 따라갈 수 없음"
    m = re.match(r"^(?P<pom>.+?): the profile's <modules> element cannot be set aside safely$", why)
    if m:
        return f"`{m.group('pom')}` 파일의 프로필 모듈 목록을 안전하게 치울 수 없음"
    return why


def _aggregator_why_ko(why: str) -> str:
    """루트 집계 pom을 만든 이유를 한국어 문장으로 반환한다. 모르는 모양이면 빈 문자열을 반환한다.
    프로필 안에서만 나열된 모듈을 덧붙인 꼬리 문장이 있으면 앞 문장을 옮긴 뒤 이어 붙인다."""
    m = _AGG_PROFILES.match(why)
    if m and (m.group("pl") or m.group("sk")):
        head = _aggregator_why_base_ko(m.group("base"))
        tail = _agg_profiles_ko(m.group("pl"), m.group("sk"))
        return f"{head}{tail}" if head and tail else ""
    return _aggregator_why_base_ko(why)


def _aggregator_why_base_ko(why: str) -> str:
    """루트 pom이 없는 프로젝트에 왜 그렇게 루트 pom을 만들었는지 설명하는 영어 이유를 한국어로 바꾼다.
    프로필에 관한 뒷문장은 :func:`_aggregator_why_ko`가 따로 붙인다.
    빈 문자열이면 아는 모양의 이유가 아니라서 번역하지 못한 것이다."""
    run = "Maven을 프로젝트 루트에서 실행할 수 있게 했습니다."
    m = _AGG_WHY_TOP.match(why)
    if m:
        if m.group("n"):
            beside = f", 옆에 있는 {_spans(m.group('out'))} 포함" if m.group("out") else ""
            head = f"프로젝트 전체를 묶는 pom은 `{m.group('top')}`입니다(pom {m.group('n')}개{beside})."
        elif m.group("po"):
            # pom 파일만 있어 뺀 최상위 pom이 있다. 값 바로 뒤에는 받침에 따라 모양이 바뀌는 조사를 쓰지 않는다
            head = (f"빌드할 것이 있는 최상위 pom은 `{m.group('top')}` 하나입니다({_spans(m.group('po'))}: 이 pom이 있는 "
                    "폴더에는 pom 파일만 있습니다).")
        else:
            head = f"최상위 pom은 `{m.group('top')}` 하나입니다."
        return f"프로젝트 루트에 pom.xml이 없고 {head} 루트 집계 pom에 {_spans(m.group('list'))} 모듈을 나열해 {run}"
    m = _AGG_WHY_ONE.match(why)
    if m:
        out = f"프로젝트 루트에 pom.xml이 없고 집계 pom은 `{m.group('agg')}` 하나입니다(pom {m.group('n')}개)."
        if m.group("others"):
            out += (f" {_spans(m.group('others'))} 모듈이 이 pom에 의존합니다(의존 관계: "
                    f"{_spans(m.group('edges'), '; ')}).")
        out += f" 루트 집계 pom에 {_spans(m.group('list'))} 모듈을 나열해 {run}"
        if m.group("par"):
            out += (f" {parent_pairs_ko(m.group('par'))} 파일은 다른 pom이 나열하지 않지만 `<parent>`로 이어져 있어 함께 "
                    "넣었습니다.")
        if m.group("ex"):
            out += (f" 이 pom이 나열하지 않았고 연결되지도 않은 pom({_spans(m.group('ex'))})은 넣지 않았습니다. "
                    "애플리케이션에 필요한 pom이면 `<modules>`에 추가해 주세요.")
        return out
    m = _AGG_WHY_SIB.match(why)
    if m and m.group("par"):
        return (f"프로젝트 루트에 pom.xml이 없고 의존성이나 `<parent>`로 이어진 pom {m.group('n')}개(연결 관계: "
                f"{_spans(m.group('edges'), '; ')})를 하나씩 따로 빌드하고 있었습니다. 루트 집계 pom으로 이 pom들을 한 "
                "reactor로 함께 빌드합니다.")
    if m:
        return (f"프로젝트 루트에 pom.xml이 없고 서로 의존하는 pom {m.group('n')}개(의존 관계: "
                f"{_spans(m.group('edges'), '; ')})를 하나씩 따로 빌드하고 있었습니다. 루트 집계 pom으로 이 pom들을 한 "
                "reactor로 함께 빌드합니다.")
    return ""


def _aggregator_ko(m: "re.Match[str]") -> str:
    why = _aggregator_why_ko(m.group("why"))
    out = (f"집계 pom이 없어 sbmig가 {m.group('p')} 파일을 만들었습니다({m.group('a')}, 모듈 {m.group('m')}). "
           + (f"{why}" if why else f"이유: {m.group('why')}."))
    if m.group("tail"):                          # 프로필 목록을 치우는 계획은 이 맺음 문장을 쓰지 않는다
        out += " 각 모듈의 기존 빌드 설정은 그대로 두었습니다."
    if m.group("ex"):
        out += f" 서로 연결되지 않아 제외한 pom: {m.group('ex')}."
    return out


# report.json에 영어로 저장된 줄을 한국어로 바꾸는 패턴. 인수인계 할 일, 후속 조치, 차단 항목의 조치 문구, 중단 사유가 있다.
# 줄 전체로 맞춘다. 영어 문장을 바꾸면 패턴도 함께 바꿔야 한다. 맞지 않으면 영어 그대로 출력된다
# LLM이 쓴 문장, 지식 YAML의 권고 문장, 설정 값처럼 모르는 줄은 그대로 둔다
# pom 인코딩 수정 한 건의 영어 표현(sbmig.restructure.pom_charset.PomCharsetFix._what)
_POM_CHARSET = (r"(?:declared (?P<d>\S+)|no declaration), saved as (?P<a>\S+): "
                r"(?:declaration set to (?P<t>\S+)|saved again as UTF-8)$")


def _pom_charset_ko(m: "re.Match[str]") -> str:
    said = f"선언은 {m.group('d')}" if m.group("d") else "선언 없음"
    done = f"선언을 {m.group('t')} 값으로 변경" if m.group("t") else "파일을 UTF-8로 다시 저장"
    return f"{said}, 실제 저장은 {m.group('a')}, {done}"


def _pom_charset_item_ko(item: str) -> str:
    # "`pom.xml` (declared UTF-8, saved as EUC-KR: declaration set to EUC-KR)" 한 건을 한국어로 바꾼다
    m = re.match(r"^(?P<pom>`[^`]+`) \((?P<rest>[^()]+)\)$", item)
    if not m:
        return item
    inner = re.match(_POM_CHARSET, m.group("rest"))
    return f"{m.group('pom')}({_pom_charset_ko(inner)})" if inner else item


# 자동 변환을 실행한 방식의 이름(sbmig.loop.orchestrator.REWRITE_RUNG_WORDS의 값)을 요청자가 읽을 말로 바꾼다
REWRITE_RUNG_KO: dict[str, str] = {
    "the forked run": "일반 실행",
    "compile errors tolerated": "컴파일 오류를 넘기고 실행",
    "a failing plugin skipped": "실패한 플러그인을 건너뛰고 실행",
    "runNoFork": "컴파일 없이 실행",
    "runNoFork with the project's own modules staged": "프로젝트의 모듈을 임시 저장소에 넣고 컴파일 없이 실행",
}


def _rewrite_tried_ko(tried: str | None) -> str:
    """자동 변환(OpenRewrite)이 실패했다는 줄에 붙일, 어떤 방법들로 실행해 봤는지를 말하는 문장을 만든다.
    영어 줄에 방법 목록이 없으면 빈 문자열이고 이 문장은 빠진다.

    Unknown names stay as written. The words are the contract of `REWRITE_RUNG_WORDS`; a test holds both in step."""
    if not tried:
        return ""
    names = [REWRITE_RUNG_KO.get(x.strip(), x.strip()) for x in tried.split(", ") if x.strip()]
    return "다음 방법으로 실행해 보았습니다: " + ", ".join(names) + ". " if names else ""


_DUP_CLAIMED = re.compile(r"^(?P<addr>.+?): claimed by (?P<who>.+)$")
_DUP_CASE = re.compile(r"^(?P<addrs>.+?) differ only in case: (?P<who>.+)$")
_DUP_MORE = re.compile(r"^\(\+(?P<n>\d+) more\)$")


# 옮기지 않은 web.xml 선언의 종류(sbmig.fwconvert.webxml_left.KINDS)를 보고서에 쓰는 이름
WEBXML_KIND_KO = {"filter": "필터", "servlet": "서블릿", "listener": "리스너", "error-page": "오류 페이지",
                  "session-timeout": "세션 만료 시간", "welcome-file": "시작 페이지", "context-param": "컨텍스트 설정",
                  "security": "보안 설정", "resource-ref": "자원 참조", "mime-mapping": "파일 형식(MIME)",
                  "unreadable": "읽지 못한 파일"}


# 옮기지 않은 행의 종류(sbmig.fwconvert.carry.KINDS)를 보고서에 쓰는 이름
CARRY_KIND_KO = {"class": "클래스", "bean": "Bean 정의", "element": "설정 요소", "context": "Bean 설정 파일",
                 "library": "라이브러리", "property": "properties 항목",
                 "resource": "클래스패스 파일", "build-copy": "빌드가 복사하던 파일"}


def _carry_kinds_ko(kinds: str) -> str:
    """``3 class, 2 bean`` 꼴의 종류별 개수를 한국어 목록으로 바꾼다. 모르는 종류는 코드를 그대로 쓴다."""
    out = []
    for part in kinds.split(","):
        n, _, kind = part.strip().partition(" ")
        if n.isdigit():
            out.append(f"{CARRY_KIND_KO.get(kind, kind)} {n}건")
        elif part.strip():
            out.append(part.strip())
    return ", ".join(out)


def _webxml_kinds_ko(kinds: str) -> str:
    """``filter 2, servlet 1`` 모양의 종류별 개수를 ``필터 2건, 서블릿 1건``으로 바꾼다. 모르는 종류는 그대로 둔다."""
    out = []
    for part in kinds.split(","):
        word, _, n = part.strip().rpartition(" ")
        if not word or not n.isdigit():
            out.append(part.strip())
            continue
        out.append(f"{WEBXML_KIND_KO.get(word, word)} {n}건")
    return ", ".join(x for x in out if x)


# 전환을 고르고도 하지 않은 이유(sbmig/loop/convert.py _CHOSEN_WHY와 같은 문장)의 한국어
_NO_FW_FILES_KO = "이 프로젝트에는 사내 프레임워크의 서비스 XML도 SQL 파일도 없고,"
CHOSEN_WHY_KO = {
    "no service XML and no SQL file of the framework, and converting such a project is switched off":
        f"{_NO_FW_FILES_KO} 이 서버는 그런 프로젝트를 전환하지 않도록 설정되어 있습니다.",
    "no service XML and no SQL file of the framework, and carrying the project's own code is switched off":
        f"{_NO_FW_FILES_KO} 이 서버는 프로젝트의 코드를 옮기지 않도록 설정되어 있습니다.",
    "no service XML and no SQL file of the framework, and no Java source or page to carry":
        f"{_NO_FW_FILES_KO} 옮길 자바 소스와 화면 파일도 없습니다.",
}
_CHOSEN_UNREADABLE = re.compile(r"^(?P<n>\d+) files look like framework files by name but none could be read as one, "
                                r"and converting such a project is switched off$")


def _chosen_why_ko(why: str) -> str:
    """전환을 고르고도 하지 않은 이유를 한국어 문장으로 바꾼다. 모르는 이유는 원문 그대로 괄호에 넣는다."""
    m = _CHOSEN_UNREADABLE.match(why)
    if m:
        return (f"이름으로는 프레임워크 파일로 보이는 파일이 {m.group('n')}개 있지만 하나도 읽지 못했고, 이 서버는 그런 "
                "프로젝트를 전환하지 않도록 설정되어 있습니다.")
    return CHOSEN_WHY_KO.get(why, f"이유: {why}.")


# 전환한 프로젝트에 남은 프레임워크 항목(sbmig/loop/convert.py still_reached_followup)
_STILL_REACHED_KO = (
    (re.compile(r"^`(?P<lib>[^`]+)` brings `(?P<fw>[^`]+)`$"), r"`\g<lib>` 라이브러리가 `\g<fw>` 아티팩트를 가져옵니다"),
    (re.compile(r"^`(?P<fw>[^`]+)` is declared in `(?P<w>[^`]+)`$"), r"`\g<w>`에 `\g<fw>` 아티팩트가 선언되어 있습니다"),
    (re.compile(r"^`(?P<fw>[^`]+)` is inherited from the parent pom `(?P<w>[^`]+)`$"),
     r"부모 pom `\g<w>`에서 `\g<fw>` 아티팩트를 상속합니다"),
    (re.compile(r"^`(?P<fw>[^`]+)` lies in the project as `(?P<w>[^`]+)`$"),
     r"프로젝트 안에 `\g<fw>` 아티팩트가 `\g<w>` 파일로 있습니다"),
    (re.compile(r"^and (?P<n>\d+) more$"), r"이런 항목이 \g<n>건 더 있습니다"))


def _still_reached_ko(m: re.Match[str]) -> str:
    """전환한 프로젝트에 프레임워크가 남아 있다는 인계 줄을 한국어로 만든다. 할 일은 영어 줄에 있는 것만 쓴다."""
    items = []
    for item in re.split(r"; (?=`|and \d+ more$)", m.group("items")):
        hit = next(((rx, ko) for rx, ko in _STILL_REACHED_KO if rx.match(item)), None)
        items.append(hit[0].sub(hit[1], item) if hit else item)
    text = ("사내 규정으로 전환한 프로젝트에 사내 프레임워크가 아직 남아 있습니다. " + ". ".join(items)
            + ". 이관은 범위를 줄이지 않고 전체 이관으로 진행했습니다.")
    if m.group(2):
        text += " 담당 팀에서 위 라이브러리를 프레임워크에 의존하지 않는 버전으로 올리거나 다른 라이브러리로 바꿔 주세요."
    if m.group(3):
        text += " 담당 팀에서 위에 적힌 위치의 프레임워크를 제거해 주세요."
    return text


def _bean_rule_ko(m: re.Match[str]) -> str:
    """XML 요소를 규칙으로 옮긴 단계의 인계 줄을 한국어 확인 항목으로 만든다. 옮긴 빈이 함께 있으면 그 문장 뒤에 붙인다."""
    from .beanjava import RULE_CHECK_KO, RULE_FORM_KO
    kinds = [k for k in RULE_FORM_KO if re.search(rf"(?:^|, ){k} \d+", m.group("elements"))]
    tags = {"component-scan": "context:component-scan", "aspectj-autoproxy": "aop:aspectj-autoproxy",
            "annotation-config": "context:annotation-config", "scheduled-tasks": "task:scheduled-tasks",
            "scheduler": "task:scheduler"}
    told = {x.strip() for x in (m.groupdict().get("items") or "").split(",")}
    names = ", ".join(f"`{x.strip().replace('`', '')}`" for x in (m.group("made") or "").split(",")
                      if x.strip() and x.strip() not in told)
    shown = ", ".join(f"`<{tags.get(k, k)}>`" for k in kinds)
    where = f" 옮긴 클래스: {names}" if names else ""
    checks = ", ".join(RULE_CHECK_KO[k] for k in kinds)
    if "items" in m.groupdict():
        return (f"{_bean_java_ko(m)}. LLM 없이 정해진 규칙대로 옮긴 XML 요소도 있습니다({shown}). 띄운 뒤에 {checks}도 "
                f"확인해 주세요.{where}")
    return (f"XML 파일에 있던 요소({shown})를 LLM 없이 정해진 규칙대로 Java 설정으로 옮겼습니다. 빌드는 통과했지만 "
            f"애플리케이션을 띄워 보지는 않았습니다. 띄워서 {checks} 확인해 주세요.{where}")


def _bean_java_ko(m: re.Match[str]) -> str:
    """XML 빈 정의를 Java 설정으로 옮긴 단계의 인계 줄을 한국어 확인 항목으로 만든다. 클래스 이름은 코드 구간으로 쓴다."""
    names = ", ".join(f"`{x.strip().replace('`', '')}`" for x in m.group("items").split(",") if x.strip())
    return ("XML 파일에 있던 빈 정의 " + m.group("n") + "개를 LLM이 Java 설정 클래스 " + m.group("m") + "개로 옮겼습니다. "
            "빌드는 통과했지만 애플리케이션을 띄워 보지는 않았습니다. 띄워서 빈이 모두 만들어지는지, 주요 기능이 전과 "
            "같은지 확인해 주세요. 옮긴 클래스: " + names)


def _duplicates_ko(tail: str) -> str:
    """주소 중복 목록(``duplicate_followup``의 뒷부분)을 한국어 목록 문장으로 바꾼다. 모르는 모양은 그대로 둔다."""
    out: list[str] = []
    for part in [p.strip() for p in str(tail).split("; ") if p.strip()]:
        m = _DUP_MORE.match(part)
        if m:
            out.append(f"외 {m.group('n')}건")
            continue
        m = _DUP_CLAIMED.match(part)
        if m:
            who = ", ".join(f"`{w.strip()}`" for w in m.group("who").split(" and "))
            out.append(f"`{m.group('addr')}`({who})")
            continue
        m = _DUP_CASE.match(part)
        if m:
            addrs = ", ".join(f"`{a.strip()}`" for a in m.group("addrs").split(" and "))
            out.append(f"대소문자만 다른 {addrs}({m.group('who')})")
            continue
        out.append(part)
    return "겹치는 주소: " + "; ".join(out) + "."


_W = r"(?:still takes `(?P<t>[^`]+)`|exposes an API this code no longer matches)"
_OWNER = r"(?: \(class `(?P<o>[^`]+)`\))?"

# 업그레이드 실패 사유의 끝 문장(sbmig/loop/upgrade.py failed_tail)을 한국어로 바꾼다. 복사본이 남은 경우는 따로 패턴이 있다
_UPGRADE_TAIL_KO = {
    "the project was left as uploaded": "프로젝트는 업로드한 그대로입니다.",
    "the project was put back as uploaded": "바꾸던 파일은 업로드한 상태로 모두 되돌렸습니다.",
    "the project was left as the recipes left it": "프로젝트는 자동 변환(OpenRewrite)을 마친 상태 그대로입니다.",
    "the project was put back as the recipes left it": "바꾸던 파일은 자동 변환(OpenRewrite)을 마친 상태로 모두 "
                                                       "되돌렸습니다.",
}


def _more_ko(n: str | None) -> str:
    """업그레이드가 멈춘 이유 뒤에, 보여 주지 않은 문제가 몇 건 더 있는지 알리는 문장을 만든다.
    영어 줄에 더 있다는 건수(``n``)가 없으면 빈 문자열을 반환한다."""
    return f" 그 밖에 문제가 {n}건 더 있습니다." if n else ""


_FIX_XML_KO = "이 파일을 올바른 XML로 고친 뒤 다시 업로드해 주세요."


def _recipes_tail_ko(tail: str) -> str:
    """건너뛴 줄 끝의 레시피 문장을 한국어로 바꾼다. 적용한 레시피가 없으면 변환하지 않았다고 쓴다."""
    head = "; this run applied the recipes "
    if not tail:
        return ""
    if tail.startswith(head):
        names = tail[len(head):]
        m = re.fullmatch(r"(?P<names>.+), \+(?P<n>\d+)", names)
        names = f"{m.group('names')} 외 {m.group('n')}개" if m else names
        return f" 이번 실행에서 적용한 자동 변환 레시피: {names}."
    return " 이번 실행에서는 자동 변환(OpenRewrite)이 실행되지 않았거나 실패해 JDK 21, Jakarta 변환도 하지 않았습니다."


def _hidden_what_ko(what: str) -> str:
    """무시 규칙(.gitignore)에 가려져 멈춘 이유가 된 파일의 목록을 한국어로 바꾼다.
    영어 목록은 ``a, b and 3 more`` 또는 ``4 files`` 모양이다."""
    m = re.fullmatch(r"(?P<n>\d+) files?", what)
    if m:
        return f"파일 {m.group('n')}개"
    m = re.fullmatch(r"(?P<names>.+) and (?P<n>\d+) more", what)
    return f"{m.group('names')} 외 {m.group('n')}개" if m else what


def _upgrade_reason_ko(code: str) -> str:
    """업그레이드 확인 항목의 사유 코드를 한국어 말로 바꾼다. 모르는 코드는 그대로 반환한다."""
    from .guide_ko import UPGRADE_REASONS_KO
    return UPGRADE_REASONS_KO.get(code, code)


def _left_in_place_ko(m: re.Match[str]) -> str:
    """합친 모듈 폴더에 그대로 둔 파일의 줄을 한국어로 만든다. 자동 변환이 바꾼 파일 수가 있으면 덧붙인다."""
    out = (f"{m.group('top')} 폴더에 있던 파일 {m.group('n')}개는 이관한 빌드 밖에 원래 위치 그대로 두었습니다"
           f"(예: {m.group('l')}).")
    if m.group("m"):
        out += f" 이 중 {m.group('m')}개는 자동 변환이 이미 바꾼 파일입니다."
    return out + " 필요한 파일이면 모듈로 옮겨 주세요."


def _asis_context_xml_ko(m: re.Match[str]) -> str:
    """as-is META-INF/context.xml 안내 줄을 한국어로 만든다. 생성한 context.xml이 있으면 그 이야기를 덧붙인다."""
    out = (f"META-INF/context.xml 파일({m.group('x')})은 Tomcat 설정이라 내장 Tomcat(java -jar)이 읽지 않습니다. 이 파일의 "
           "<Resource> / <Environment> 항목은 「실행 전에 설정할 프로퍼티」에 적었습니다.")
    if m.group("g"):
        out += (f" boot 모듈의 web root에는 sbmig가 생성한 context.xml 파일({m.group('g')})이 있습니다. 프로젝트의 "
                "context.xml을 이 파일 대신 넣을 때는 <Context>에 suspendWrappedResponseAfterForward=\"false\" 속성을 "
                "그대로 남겨 주세요.")
    return out


_JSP_MAP_WHY = {"the result is not on Spring Boot 4": "결과가 Spring Boot 4가 아닙니다",
                "the embedded server is not Tomcat": "내장 서버가 Tomcat이 아닙니다"}


def _jsp_mapping_missing_ko(m: re.Match) -> str:
    """프로젝트 서블릿이 *.jsp 요청을 받게 하는 클래스를 추가하지 못했다는 인수인계 줄을 한국어로 바꾼다.
    내장 서버에서는 JSP 서블릿이 먼저 받으므로, 담당자가 할 수 있는 두 가지 방법도 함께 쓴다."""
    why = _JSP_MAP_WHY.get(m["why"])
    if why is None:
        t = re.match(r"^the class names (\S+) and (\S+) are both taken in (\S+)$", m["why"])
        why = f"패키지(`{t[3]}`)에 같은 이름의 클래스(`{t[1]}`, `{t[2]}`)가 이미 있습니다" if t else m["why"]
    return (f"web.xml이 프로젝트 서블릿({m['names']})을 {m['pats']} 패턴에 매핑하지만, 이 패턴을 내장 서버의 JSP 서블릿에서 "
            f"넘겨받게 하는 클래스를 추가하지 못했습니다({why}). java -jar로 실행하면 프로젝트의 매핑은 무시되고 JSP 서블릿이 "
            "이 주소에 답합니다. 내장 JSP 서블릿을 바꿀 수 있게 하거나(Tomcat: 컨텍스트의 `jsp` wrapper에 "
            "`setOverridable(true)`) WAR를 외부 Tomcat에 배포해 주세요.")


_KEEP_LIB = re.compile(r"^the library configuration files? (?P<l>`[^`]+`(?:, `[^`]+`)*)(?: and (?P<k>\d+) more)? "
                       r"names? a path there$")
_KEEP_OWN = re.compile(r"^the project's own code points into (?P<t>`[^`]+`(?:, `[^`]+`)*)(?: and (?P<tk>\d+) more)? "
                       r"\((?P<l>`[^`]+`(?:, `[^`]+`)*)(?: and (?P<k>\d+) more)?\)$")
_KEEP_RUN = re.compile(r"^the project's code builds a path under /WEB-INF/ at run time "
                       r"\((?P<l>`[^`]+`(?:, `[^`]+`)*)(?: and (?P<k>\d+) more)?\)$")


def _keep_list_ko(names: str, more: str | None) -> str:
    """백틱으로 묶은 경로 목록에 나머지 개수를 붙인 한국어 목록을 반환한다."""
    return names + (f" 외 {more}개" if more else "")


def _webinf_keep_ko(m: re.Match) -> str:
    """WEB-INF 아래 JSP의 자리를 지킨 줄을 한국어로 반환한다. 이유를 하나도 읽지 못하면 영어 줄을 그대로 반환한다."""
    out: list[str] = []
    for part in m["rest"].split("; the "):
        part = part if part.startswith("the ") else "the " + part
        lm, om, rm = _KEEP_LIB.match(part), _KEEP_OWN.match(part), _KEEP_RUN.match(part)
        if lm:
            out.append(f"라이브러리 설정 파일({_keep_list_ko(lm['l'], lm['k'])})이 그 아래 경로를 가리킵니다.")
        elif om:
            out.append(f"프로젝트 코드가 {_keep_list_ko(om['t'], om['tk'])} 경로를 직접 가리킵니다"
                       f"({_keep_list_ko(om['l'], om['k'])}).")
        elif rm:
            out.append(f"프로젝트 코드가 실행 중에 /WEB-INF/ 아래 경로를 만듭니다({_keep_list_ko(rm['l'], rm['k'])}).")
        else:
            return m.group(0)
    return (f"WEB-INF 아래 JSP {m['n']}개는 {m['front']} 모듈에서도 원래 웹 경로에 그대로 두었고 /WEB-INF/jsp/ 아래로 "
            "옮기지 않았습니다. " + " ".join(out) + " sbmig는 코드와 설정 파일에 적힌 경로를 고치지 않으므로, 옮기면 "
            "이 경로가 가리키는 JSP가 없어집니다.")


def _keep_open_ko(m: re.Match[str]) -> str:
    """forward 뒤 응답을 열어 두게 했다는 줄을 한국어로 만든다. WAR일 때만 외부 Tomcat 이야기를 한다."""
    filters = (m.group("f") or m.group("f2")).replace(" and ", ", 그 밖 ").replace(" more", "개")
    out = (f"web.xml이 등록한 필터({filters})는 응답을 다음 단계로 넘긴 뒤에 화면을 쓸 수 있습니다. Tomcat 11은 forward가 "
           "끝나면 응답을 닫아서 이런 필터가 빈 화면을 보냅니다.")
    if m.group("cls"):
        out = out[:-len("보냅니다.")] + (f"보내므로, 생성한 설정 클래스(`{m.group('cls')}`)가 내장 Tomcat이 forward 뒤에도 "
                                        "응답을 닫지 않게 합니다.")
    else:
        out += (f" 패키지 {m.group('pkg')}에 KeepResponseOpenAfterForward와 SbmigKeepResponseOpenAfterForward 클래스가 "
                "이미 있어서 이 설정 클래스를 생성하지 않았습니다. @ConditionalOnClass(name = \"org.springframework.boot."
                "tomcat.TomcatContextCustomizer\") 아래에 context -> context.setSuspendWrappedResponseAfterForward(false)"
                " 람다를 반환하는 TomcatContextCustomizer @Bean을 직접 넣어 주세요.")
    if not m.group("ext"):
        return out
    if m.group("own"):
        out += (f" 외부 Tomcat 11에 배포할 때는 애플리케이션의 context.xml(`{m.group('own')}`)의 <Context>에 "
                "suspendWrappedResponseAfterForward=\"false\"를 더해 주세요.")
    else:
        out += (" 외부 Tomcat 11에 배포하면 WAR의 META-INF/context.xml이 같은 설정(suspendWrappedResponseAfterForward="
                "\"false\")을 합니다.")
    return out + (" Host가 deployXML=\"false\"이면 이 파일을 읽지 않으니 서버의 context 설정에 직접 넣어 주세요.")


# web.xml 선언 종류의 한국어 이름과, 괄호 뒤에 붙는 조사
_WEBXML_KIND_KO = {"filter": ("필터", "는"), "servlet": ("서블릿", "은"), "listener": ("리스너", "는")}


def _webxml_disabled_ko(m: re.Match[str]) -> str:
    """결과에서 확인하지 못한 web.xml 등록의 인수인계 줄을 한국어로 만든다. 이유와 할 일은 아는 만큼만 쓴다."""
    noun, top = _WEBXML_KIND_KO.get(m.group("kind"), ("선언", "은"))
    if m.group("bm"):
        how = "이 등록을 setEnabled(false)로 꺼 두었습니다" if m.group("what").startswith("disables") \
            else "등록 대신 null을 반환합니다"
        out = (f"web.xml {noun}(`{m.group('name')}`, `{m.group('cls')}`){top} 결과물에 등록되지 않았습니다. "
               f"생성 클래스(`{m.group('path2')}`)의 빈 메서드(`{m.group('bm')}`)가 {how}.")
    else:
        out = (f"web.xml {noun}(`{m.group('name')}`, `{m.group('cls')}`){top} 결과물에 등록되지 않았습니다. "
               f"생성 클래스(`{m.group('path')}`)의 @Bean 메서드에 이 등록이 더는 없습니다.")
    if m.group("again"):
        return out + " web.xml에 선언되어 있던 대로 다시 등록해 주세요."
    if m.group("unknown"):
        return out + (" 이 클래스를 제공하는 라이브러리를 알아내지 못했습니다. 그 라이브러리의 Jakarta 빌드를 구해 선언한 뒤 "
                      "등록을 되살려 주세요.")
    out += f" 라이브러리(`{m.group('lib')}`)의"
    out += " Jakarta 빌드를 sbmig가 조회한 저장소에서 찾지 못했습니다." if m.group("none") else " Jakarta 빌드가 필요합니다."
    if m.group("since"):
        return out + f" 첫 Jakarta 버전(`{m.group('since')}`)을 저장소에 올리고 선언한 뒤 등록을 되살려 주세요."
    return out + " 이 라이브러리의 Jakarta 빌드나 대체 라이브러리를 구해 선언한 뒤 등록을 되살려 주세요."


# 생성 클래스를 확인하지 못한 이유. 앞에 「생성 클래스(`경로`)」가 온다
_WEBXML_WHY_KO = {"is not in the result": "가 결과물에 없습니다", "could not be read": "를 읽을 수 없었습니다"}
# 주어 조사. 괄호 앞 명사에 맞춘다
_WEBXML_SUBJECT_KO = {"filter": "가", "servlet": "이", "listener": "가"}


def _webxml_unconfirmed_ko(m: re.Match[str]) -> str:
    """web.xml의 서블릿, 필터 같은 선언이 결과물에도 등록되는지 확인하지 못했다는 인수인계 줄을 한국어로 바꾼다.
    확인하지 못한 이유는 셋이다. 등록하는 빈 메서드에 조건이 있거나, 그 메서드가 없어졌거나, 생성한 클래스를 확인할 수 없다."""
    noun, top = _WEBXML_KIND_KO.get(m.group("kind"), ("선언", "은"))
    if m.group("cbean"):
        return (f"web.xml {noun}(`{m.group('name')}`, `{m.group('cls')}`){top} 결과물에 등록되어 있는지 sbmig가 확인하지 "
                f"못했습니다. 이 등록을 하는 빈 메서드(`{m.group('cbean')}`)에 조건 애너테이션(`@{m.group('ann')}`)이 있어 "
                "설정에 따라 등록 여부가 달라집니다. 애플리케이션이 이 등록을 하는지 확인해 주세요.")
    if m.group("bean"):
        return (f"web.xml {noun}(`{m.group('name')}`, `{m.group('cls')}`){top} 결과물에 등록되어 있는지 sbmig가 확인하지 "
                f"못했습니다. 이 등록을 하던 빈 메서드(`{m.group('bean')}`)가 없고, 클래스는 @Bean 메서드가 아닌 곳에서 "
                "만들어집니다. 애플리케이션이 이 등록을 하는지 확인해 주세요.")
    return (f"web.xml {noun}(`{m.group('name')}`, `{m.group('cls')}`){top} 결과물에 등록되어 있는지 sbmig가 확인하지 "
            f"못했습니다. 생성 클래스(`{m.group('path')}`){_WEBXML_WHY_KO.get(m.group('why'), '를 확인할 수 없었습니다')}. "
            "애플리케이션이 이 등록을 하는지 확인해 주세요.")


def _webxml_cannot_run_ko(m: re.Match[str]) -> str:
    """결과물에 등록되어 있지만 실행하면 실패하는 web.xml 선언의 인수인계 줄을 한국어로 바꾼다.
    애플리케이션을 시작하기 전에 라이브러리를 바꾸거나 등록을 빼야 한다고 알린다."""
    noun, top = _WEBXML_KIND_KO.get(m.group("kind"), ("선언", "은"))
    lib = f"(`{m.group('lib')}`)" if m.group("lib") else ""
    return (f"web.xml {noun}(`{m.group('name')}`, `{m.group('cls')}`){top} 결과물에 등록되어 있지만 실행되지 않습니다. 이 "
            f"클래스를 제공하는 라이브러리{lib}의 빌드는 javax.servlet용입니다. 애플리케이션을 시작하기 전에 Jakarta 빌드나 대체 "
            "라이브러리를 구해 선언하거나, 이 등록을 빼 주세요.")


def _webxml_changed_ko(m: re.Match[str]) -> str:
    """web.xml에 등록된 클래스가 들어 있는 라이브러리의 버전을 이번 실행이 바꿨다는 인수인계 줄을 한국어로 바꾼다.
    담당자에게 새 버전에서도 설정과 화면이 동작하는지 확인을 부탁한다. 메이저 버전이 바뀌었으면 그것도 알린다."""
    noun, _top = _WEBXML_KIND_KO.get(m.group("kind"), ("선언", "은"))
    subj = _WEBXML_SUBJECT_KO.get(m.group("kind"), "이")
    out = (f"web.xml {noun}(`{m.group('name')}`, `{m.group('cls')}`){subj} 쓰는 라이브러리의 버전을 이번 전환에서 "
           f"바꿨습니다(`{m.group('old')}` → `{m.group('new')}`).")
    if m.group("major"):
        out += " 메이저 버전이 바뀌었으니 운영자 확인이 필요합니다."
    return out + " 새 버전에서 이 라이브러리의 설정과 화면이 그대로 동작하는지 확인해 주세요."


_CTX_WHY_KO = {
    "no listing of the as-is artifacts": "원래 빌드 산출물 목록이 없습니다",
    "the as-is artifacts do not hold it": "원래 빌드 산출물에도 그 위치에 파일이 없습니다",
    "the as-is artifacts do not name the project file it came from": "원래 빌드 산출물로는 어느 프로젝트 파일에서 왔는지 알 수 없습니다",
    "the location holds a placeholder": "위치에 값을 알 수 없는 속성이 있습니다",
    "the location names no file": "위치가 파일 이름을 가리키지 않습니다",
}
_CTX_WHY_SRC = re.compile(r"^its source (?P<s>`[^`]+`|\S+) is (?P<w>no project file|kept outside the migrated build|"
                          r"no file of the migrated build)$")


def _ctx_role_ko(m: re.Match[str]) -> str:
    """web.xml이 선언한 Spring 컨텍스트가 어느 것인지 쓴다. 서블릿 이름이 있으면 그 서블릿의 것이고, 없으면 루트다."""
    return f"서블릿 {m.group('n')}" if m.group("n") else "루트"


def _ctx_why_ko(why: str) -> str:
    """컨텍스트 파일을 가져올 수 없었던 이유를 한국어로 바꾼다. 모르는 이유는 영어 그대로 반환한다."""
    if why in _CTX_WHY_KO:
        return _CTX_WHY_KO[why]
    m = _CTX_WHY_SRC.match(why)
    if m:
        tail = {"no project file": "프로젝트 파일이 아닙니다", "kept outside the migrated build": "이관한 빌드 밖에 남아 있습니다",
                "no file of the migrated build": "이관한 빌드에 없습니다"}[m.group("w")]
        return f"원래 파일({m.group('s')})이 {tail}"
    return why


def _ctx_head_ko(m: re.Match[str]) -> str:
    """``_ctx_…_ko`` 함수들이 만드는 문장의 공통 앞부분이다. web.xml이 선언한 Spring 컨텍스트 파일의 위치를 말한다.
    뒷부분은 그 파일을 결과 프로젝트에 가져왔는지, 못 가져왔으면 왜인지에 따라 함수마다 다르다."""
    return f"web.xml이 {_ctx_role_ko(m)} 컨텍스트로 선언한 위치({m.group('loc')})는"


def _ctx_built_ko(m: re.Match[str]) -> str:
    """빌드가 만들던 컨텍스트 파일을 원래 파일의 복사본으로 가져왔다는 줄을 한국어로 만든다."""
    return (f"{_ctx_head_ko(m)} 원래 빌드가 만들던 파일입니다. 원래 WAR에는 그 위치에 {m.group('src')} 파일이 들어 "
            f"있었으므로 그 복사본을 가져오도록 했습니다(가져온 위치 {m.group('cp')}).")


def _ctx_pattern_ko(m: re.Match[str]) -> str:
    """패턴 위치를 적힌 그대로 가져왔다는 줄을 한국어로 만든다."""
    return (f"{_ctx_head_ko(m)} 패턴이라 적힌 그대로({m.group('imp')}) 가져오도록 했습니다. Spring Boot는 클래스패스에서 "
            "맞는 파일을 읽고, 맞는 파일이 없으면 아무것도 읽지 않습니다.")


def _ctx_copied_ko(m: re.Match[str]) -> str:
    """이번 실행의 복사 단계가 넣는 파일을 적힌 그대로 가져왔다는 줄을 한국어로 만든다."""
    return (f"{_ctx_head_ko(m)} 이번 변환에서 추가한 복사 단계 {m.group('eid')}에서 클래스 폴더에 넣는 파일이라 "
            f"적힌 그대로({m.group('imp')}) 가져오도록 했습니다.")


def _ctx_classpath_ko(m: re.Match[str]) -> str:
    """결과물에 있는지 확인하지 못한 클래스패스 위치의 줄을 한국어로 만든다."""
    return (f"{_ctx_head_ko(m)} 프로젝트 안에 없고, 결과물이 이 파일을 제공하는지 sbmig가 확인하지 못했습니다(라이브러리 "
            "jar가 제공할 수도 있습니다). 가져오지 않았으니 제공하는 곳이 있다면 import를 직접 추가해 주세요.")


def _ctx_outside_ko(m: re.Match[str]) -> str:
    """애플리케이션 밖 위치의 줄을 한국어로 만든다."""
    return f"{_ctx_head_ko(m)} 애플리케이션 밖의 위치를 가리켜서 가져오지 않았습니다."


def _ctx_placeholder_ko(m: re.Match[str]) -> str:
    """web.xml이 정의하지 않는 값에 따라 정해지는 위치의 줄을 한국어로 만든다."""
    return (f"{_ctx_head_ko(m)} 값 {m.group('key')}에 따라 정해지는데, web.xml에 그 값이 정의돼 있지 않아 가져오지 "
            "않았습니다.")


def _ctx_import_ko(m: re.Match[str]) -> str:
    """안의 상대 import가 풀리지 않아 가져오지 않은 컨텍스트의 줄을 한국어로 만든다."""
    return (f"{_ctx_head_ko(m)} 원래 WAR에 {m.group('src')} 파일로 들어 있었지만, 그 안의 <import resource="
            f"{m.group('r')}>가 가리키는 파일이 결과물에 있는지 sbmig가 확인하지 못해 가져오지 않았습니다.")


def _ctx_root_import_ko(m: re.Match[str]) -> str:
    """클래스로 복사되는 프로젝트 파일이지만 안의 import를 확인하지 못한 컨텍스트의 줄을 한국어로 만든다."""
    return (f"{_ctx_head_ko(m)} 클래스 폴더로 복사되는 프로젝트 파일({m.group('f')})이지만, 그 안의 <import resource="
            f"{m.group('r')}>가 가리키는 파일이 결과물에 있는지 sbmig가 확인하지 못해 가져오지 않았습니다.")


def _ctx_root_limit_ko(m: re.Match[str]) -> str:
    """클래스로 복사되는 프로젝트 파일이지만 import를 끝까지 따라가지 못한 컨텍스트의 줄을 한국어로 만든다."""
    return (f"{_ctx_head_ko(m)} 클래스 폴더로 복사되는 프로젝트 파일({m.group('f')})이지만, 그 안의 import를 모두 "
            f"따라가지 못해서(파일 {m.group('lim')}개 초과) 가져오지 않았습니다.")


def _ctx_limit_ko(m: re.Match[str]) -> str:
    """import를 끝까지 따라가지 못해 가져오지 않은 컨텍스트의 줄을 한국어로 만든다."""
    return (f"{_ctx_head_ko(m)} 원래 WAR에 {m.group('src')} 파일로 들어 있었지만, 그 안의 import를 모두 따라가지 "
            f"못해서(파일 {m.group('lim')}개 초과) 가져오지 않았습니다.")


def _ctx_unplaced_ko(m: re.Match[str]) -> str:
    """같은 이름의 프로젝트 파일은 있지만 결과물의 그 위치에 들어가는지 확인하지 못한 줄을 한국어로 만든다."""
    return (f"{_ctx_head_ko(m)} 프로젝트 파일({m.group('f')})과 이름이 맞지만, 결과물의 그 위치에 들어가는지 "
            "sbmig가 확인하지 못해 가져오지 않았습니다. 빌드가 그 위치에 넣는다면 import를 직접 추가해 주세요.")


def _ctx_unusable_ko(m: re.Match[str]) -> str:
    """파일 이름으로 쓸 수 없는 위치의 줄을 한국어로 만든다."""
    return (f"{_ctx_head_ko(m)} 가져올 수 없는 위치라({_ctx_why_ko(m.group('why'))}) 가져오지 않았습니다. web.xml의 "
            "위치를 확인해 주세요.")


def _ctx_missing_ko(m: re.Match[str]) -> str:
    """web.xml이 선언했지만 찾지 못한 컨텍스트 파일의 줄을 한국어로 만든다."""
    return (f"{_ctx_head_ko(m)} 이관한 프로젝트에 없는 파일입니다({_ctx_why_ko(m.group('why'))}). 가져오지 않았으므로 "
            "이 파일을 마련하기 전까지 애플리케이션은 이 설정 없이 시작합니다.")


def _web_resource_part_ko(part: str) -> str:
    """클래스 폴더로 복사하는 웹 리소스 폴더 하나의 설명을 한국어로 바꾼다. 복사 단계, 대상 폴더, 포함과 제외 패턴이 들어 있다.
    모르는 모양이면 영어 그대로 반환한다."""
    m = re.match(r"^(?P<d>`[^`]*`) \((?P<b>.+)\)$", part)
    if not m:
        return part
    bits = []
    for b in m.group("b").split("; "):
        if b.startswith("copy-resources at "):
            bits.append(b[len("copy-resources at "):] + " 단계에서 복사")
        elif b.startswith("into "):
            bits.append(b[len("into "):] + " 아래로")
        elif b.startswith("includes "):
            bits.append("포함 " + b[len("includes "):])
        elif b.startswith("excludes "):
            bits.append("제외 " + b[len("excludes "):])
        elif b.startswith("Java sources excluded "):
            bits.append("Java 소스 제외 " + b[len("Java sources excluded "):])
        else:
            bits.append(b)
    return f"{m.group('d')}({', '.join(bits)})"


_WEB_RES_WHY_KO = {
    "no <directory>": "<directory>가 없습니다",
    "the directory holds a property that is not resolved": "경로에 값을 알 수 없는 속성이 있습니다",
    "the directory leaves the build directory": "경로가 빌드 폴더 밖을 가리킵니다",
    "the directory is absolute or not a project folder": "경로가 절대 경로이거나 프로젝트 폴더가 아닙니다",
    "the directory was not moved into the migrated build": "폴더가 이관한 빌드로 옮겨지지 않았습니다",
    "the war plugin filtered it and its filters went with the war plugin's configuration, so they have to be "
    "declared with it":
        "war 플러그인이 필터링하던 폴더인데 필터 설정이 war 플러그인 설정과 함께 없어져서, 필터도 함께 선언해야 합니다",
    "the module's maven-resources-plugin entry is not its last plugin, so a copy at prepare-package could run "
    "before the step that makes the file":
        "모듈의 maven-resources-plugin이 마지막 플러그인이 아니라서, prepare-package 단계 복사가 파일을 만드는 단계보다 "
        "먼저 실행될 수 있습니다",
}


def _web_resource_left_ko(m: re.Match[str]) -> str:
    """원래 war 플러그인이 클래스 폴더에 넣던 폴더를 새 빌드가 복사하게 하지 못했다는 인수인계 줄을 한국어로 바꾼다.
    이유와 함께, 애플리케이션이 그 파일을 읽는다면 담당자가 직접 복사되게 해 달라고 쓴다."""
    why = m.group("why")
    nm = re.match(r"^the directory is not in (?P<x>`[^`]+`) after the restructure$", why)
    pm = re.match(r"^it is declared inside the profile (?P<x>`[^`]+`)$", why)
    cm = re.match(r"^(?P<p>`[^`]+`) gives maven-resources-plugin a plugin-level configuration \((?P<k>.+)\) that "
                  r"would apply to the copy step too$", why)
    why_ko = _WEB_RES_WHY_KO.get(why) or (f"재구성 뒤 {nm.group('x')} 모듈에 그 폴더가 없습니다" if nm else
                                          f"{pm.group('x')} profile 안에 선언돼 있습니다" if pm else
                                          f"모듈 pom({cm.group('p')})이 maven-resources-plugin에 플러그인 수준 설정"
                                          f"({cm.group('k')})을 두고 있어 복사 단계에도 적용됩니다"
                                          if cm else why)
    return (f"{m.group('pom')}의 maven-war-plugin webResource {m.group('d')}(대상 경로 {m.group('tp')})는 "
            f"{m.group('m')} 모듈의 빌드가 복사하게 하지 못했습니다({why_ko}). 애플리케이션이 이 파일을 클래스패스에서 "
            f"읽는다면 {m.group('m')} 모듈의 클래스에 직접 복사되게 해 주세요.")


def _import_resource_ko(m: re.Match[str]) -> str:
    """@ImportResource로 XML 빈 설정을 가져왔다는 줄을 한국어로 만든다."""
    line = m.group(0)
    return (f"XML 빈 설정을 @ImportResource로 가져왔습니다({m.group('l')})."
            + (" web.xml이 선언한 컨텍스트입니다." if " — the contexts web.xml declared" in line else "")
            + (f" 이 파일들이 <import>로 읽는 파일 {m.group('n')}개도 옆에 복사했습니다." if m.group("n") else "")
            + " Spring Boot 자동 설정과 겹치는 빈이 없는지 확인해 주세요.")


_BEAN_RULES_KO = "Spring Boot는 기존 Spring 컨텍스트가 허용하던 같은 이름의 빈과 순환 참조를 기본으로 거부합니다."


def _bean_rules_set_ko(m: re.Match[str]) -> str:
    """같은 이름의 빈과 순환 참조를 허용하는 설정을 sbmig가 적었다는 줄을 한국어로 만든다."""
    return (f"{_BEAN_RULES_KO} 합친 컨텍스트가 전처럼 시작되도록 sbmig가 {m.group('f')}에 다음 설정을 넣었습니다: "
            f"{', '.join(m.group('items').split(' and '))}."
            + (f" 가져온 XML 사이에 id가 같은 빈: {m.group('d')}." if m.group("d") else "")
            + " 문제를 정리한 뒤에는 이 설정 줄을 지워 주세요.")


def _bean_rules_off_ko(m: re.Match[str]) -> str:
    """같은 이름의 빈과 순환 참조 설정을 적지 않은 경우의 줄을 한국어로 만든다."""
    return (f"{_BEAN_RULES_KO[:-1]}(layout.legacy_context.allow_bean_overriding / allow_circular_references: false). "
            "애플리케이션이 시작되지 않으면 spring.main.allow-bean-definition-overriding / allow-circular-references를 "
            "설정해 주세요." + (f" 가져온 XML 사이에 id가 같은 빈: {m.group('d')}." if m.group("d") else ""))


def _dispatcher_ko(m: re.Match[str]) -> str:
    """web.xml의 DispatcherServlet이 /가 아닌 주소에 매핑되어 있었다는 인수인계 줄을 한국어로 바꾼다.
    Spring Boot는 /에 매핑하므로, 확장자(``*.do`` 같은)나 경로 앞부분을 쓰던 요청 매핑에서 고칠 것을 알려 준다."""
    out = (f"web.xml의 DispatcherServlet({m.group('n')})은 {m.group('p')}에 매핑되어 있었습니다. Spring Boot의 "
           "DispatcherServlet은 /에 매핑되어 이 요청도 그대로 받습니다.")
    if m.group("e"):
        e = m.group("e")
        out += (f" {e} 확장자로 끝나는 요청 매핑은 그대로 동작합니다. {e} 확장자 없이 적은 매핑은 접미사 패턴 매칭으로 "
                f"동작하던 것인데 Spring 6부터 이 기능이 없어졌으니 매핑에 {e} 확장자를 붙여 주세요. spring.mvc.servlet.path에는 경로 앞부분만 "
                "설정할 수 있고 접미사는 설정할 수 없습니다.")
    if m.group("px"):
        out += (f" 경로 앞부분 {m.group('px')}에 맞춰 boot 모듈의 application.properties에 "
                f"spring.mvc.servlet.path={m.group('sp')} 값을 설정하거나 URL에서 이 앞부분을 빼 주세요.")
    if m.group(0).endswith("; set spring.mvc.servlet.path or adjust the request mappings"):
        out += " spring.mvc.servlet.path를 설정하거나 요청 매핑을 고쳐 주세요."
    return out


def _web_xml_at_ko(m: re.Match[str]) -> str:
    """web.xml이 결과에서 더는 쓰이지 않는다는 인수인계 줄을 한국어로 바꾼다.
    그 안의 서블릿, 필터, 리스너를 이제 무엇이 등록하는지도 쓴다. 생성한 클래스, Spring Boot, 또는 담당자가 직접 하는 경우다."""
    line, loc = m.group(0), m.group("loc")
    out = (f"{loc} 파일은 참고용으로만 남겨 두었습니다(WAR의 WEB-INF/web.xml로 패키징하지 않습니다)."
           if m.group("w").startswith("is kept") else f"{loc} 파일은 내장 Tomcat이 읽지 않습니다.")
    if m.group("cls"):
        out += (f" 이 파일의 서블릿, 필터, 리스너, 오류 페이지는 sbmig가 만든 {m.group('cls')} 클래스가 등록하니 매핑이 "
                "맞는지 확인해 주세요.")
    elif "; its declarations are provided by Spring Boot" in line:
        out += (" 이 파일의 선언은 Spring Boot가 대신하거나(DispatcherServlet, CharacterEncodingFilter, "
                "ContextLoaderListener: XML 컨텍스트는 하나의 Boot 컨텍스트로 가져왔습니다) 이 목록의 다른 항목에 "
                "적었습니다.")
    else:
        out += (" 이 파일의 서블릿, 필터, 리스너를 빈으로 등록해 주세요"
                + ("(layout.web_xml_registrations: followup)." if "(layout.web_xml_registrations: followup)" in line
                   else "."))
    if line.endswith("registered by @ServletComponentScan on the generated Application"):
        out += " @WebServlet / @WebFilter / @WebListener 클래스는 sbmig가 만든 Application의 @ServletComponentScan이 등록합니다."
    return out


def _other_group_ko(m: re.Match[str]) -> str:
    """사내 아티팩트와 이름만 같고 같은 라이브러리로 확인하지 못한 선언을 알리는 줄을 한국어로 바꾼다."""
    if m.group("n"):
        why = f"클래스 {m.group('m')}개 가운데 {m.group('n')}개만 사내 jar에 있습니다"
    elif m.group("v"):
        why = f"선언한 버전({m.group('v')})이 사내 버전 {m.group('w')}보다 높습니다"
    else:
        why = "두 jar의 클래스를 비교하지 못했습니다"
    return (f"`{m.group('key')}` 의존성은 사내 아티팩트(`{m.group('ga')}`)와 artifactId가 같고 groupId가 다릅니다. {why}. "
            f"그래서 선언한 그대로 두었습니다. 같은 라이브러리라면 `{m.group('ga')}` 좌표로 바꿔 선언해 주세요.")


def _not_scanned_ko(m: re.Match[str]) -> str:
    """생성한 Application의 스캔이 닿지 않아 등록하지 못한 클래스를 알리는 줄을 한국어로 바꾼다."""
    why = ("패키지가 없는 클래스는 스캔할 수 없습니다" if m.group(3) else
           "같은 패키지에 URL 패턴 없이 어노테이션만 붙은 서블릿이나 필터가 있어, 스캔하면 그 클래스가 /*에 매핑됩니다")
    names = re.sub(r" and (\d+) more$", r" 외 \1개", m.group("names"))
    return (f"@WebServlet / @WebFilter / @WebListener 클래스 {m.group('n')}개를 등록하지 못했습니다: {names}. {why}. "
            f"{m.group('base')} 패키지 아래로 옮기거나 빈으로 등록해 주세요.")


_WEB_KIND_KO = {"servlet": "서블릿", "filter": "필터", "listener": "리스너"}
# knowledge/config/web_xml_rules.yml의 reason과 property. 등록하지 않은 선언의 줄과 web.xml 요약의 skipped 목록이 함께 쓴다.
# 표에 없는 값(회사가 추가한 행)은 영어 그대로 쓴다
_WEB_RULE_REASON_KO = {
    "Spring Boot registers its own DispatcherServlet on /": "Spring Boot가 자체 DispatcherServlet을 /에 등록합니다",
    "Spring Boot creates the application context": "Spring Boot가 애플리케이션 컨텍스트를 만듭니다",
    "Spring Boot registers it when needed": "필요하면 Spring Boot가 등록합니다",
    "not needed on Spring 6+": "Spring 6부터는 필요 없습니다",
    "Log4j 1 is gone (advisory log4j1); Boot configures logging":
        "Log4j 1은 더 이상 쓰지 않습니다(권고 log4j1). 로그 설정은 Spring Boot가 합니다",
    "Spring Boot's HttpEncodingAutoConfiguration registers its own CharacterEncodingFilter (spring.servlet.encoding.*)":
        "Spring Boot의 HttpEncodingAutoConfiguration이 자체 CharacterEncodingFilter를 등록합니다(spring.servlet.encoding.*)",
    "springSecurityFilterChain is registered by Spring Security (the security filter chain bean)":
        "springSecurityFilterChain은 Spring Security가 등록합니다(보안 필터 체인 빈)",
    "Spring Boot registers it with spring.mvc.hiddenmethod.filter.enabled=true":
        "spring.mvc.hiddenmethod.filter.enabled=true 설정이 있으면 Spring Boot가 등록합니다",
    "Spring Boot registers it (spring.mvc.formcontent.filter.enabled)":
        "Spring Boot가 등록합니다(spring.mvc.formcontent.filter.enabled)",
    "Spring Boot's OpenEntityManagerInViewInterceptor (spring-boot-jpa, spring.jpa.open-in-view) keeps the "
    "EntityManager open":
        "Spring Boot의 OpenEntityManagerInViewInterceptor(spring-boot-jpa, spring.jpa.open-in-view)가 EntityManager를 "
        "열어 둡니다",
    "HibernateTemplate era (advisory hibernate-template): use spring.jpa.open-in-view":
        "HibernateTemplate 시절의 필터입니다(권고 hibernate-template). spring.jpa.open-in-view를 써 주세요",
    "embedded Tomcat / the WAR container registers the JSP servlet": "JSP 서블릿은 내장 Tomcat이나 WAR 컨테이너가 등록합니다",
    "static resources are served by Spring Boot": "정적 자원은 Spring Boot가 서비스합니다",
    "JSF (advisory): the Faces implementation registers itself": "JSF(권고 대상)는 Faces 구현체가 스스로 등록합니다",
}
_WEB_RULE_PROPERTY_KO = {
    "spring.mvc.servlet.path (a path prefix such as /app; a *.do suffix mapping has no property)":
        "spring.mvc.servlet.path(/app 같은 경로 앞부분만 설정할 수 있고, *.do 같은 접미사 매핑에 맞는 프로퍼티는 없습니다)",
}


def _web_skipped_ko(skipped: str) -> str:
    """web.xml 요약 줄에서 등록하지 않은 선언의 목록(``이름 (reason), …``)을 한국어로 바꾼다. 모르는 이유는 그대로 둔다."""
    for en in sorted(_WEB_RULE_REASON_KO, key=len, reverse=True):
        skipped = skipped.replace(f"({en})", f"({_WEB_RULE_REASON_KO[en]})")
    return skipped


def _web_rule_skipped_ko(m: re.Match[str]) -> str:
    """web.xml 선언 하나를 생성한 등록 클래스(WebXmlRegistrations)에 넣지 않았다는 인수인계 줄을 한국어로 바꾼다.
    넣지 않은 이유와, 대신 설정할 프로퍼티를 함께 쓴다."""
    line = m.group(0)
    kind = _WEB_KIND_KO.get(line.split(" ", 2)[1], "선언")
    why = _WEB_RULE_REASON_KO.get(m.group("why"), m.group("why"))
    off = "; layout.legacy_context.filter_properties: false" in line
    return (f"WebXmlRegistrations에 등록하지 않은 web.xml {kind}입니다: {m.group('n')}({m.group('c')}). {why}. "
            f"설정할 프로퍼티: {_WEB_RULE_PROPERTY_KO.get(m.group('prop'), m.group('prop'))}" + ("(layout.legacy_context.filter_properties: false)." if off else "."))


def _web_bad_class_ko(m: re.Match[str]) -> str:
    """web.xml의 클래스 이름이 Java 클래스 이름이 아니라 등록하지 않았다는 줄을 한국어로 만든다."""
    kind = _WEB_KIND_KO.get(m.group(0).split(" ", 2)[1].rstrip(":"), "선언")
    n = m.groupdict().get("n")
    who = f"{n}(클래스 이름 '{m.group('c')}')" if n else f"클래스 이름 '{m.group('c')}'"
    return (f"등록하지 않은 web.xml {kind}: {who}. 올바른 Java 클래스 이름이 아니라서 등록하지 않았습니다. "
            "직접 등록해 주세요.")


def _jndi_ko(m: re.Match[str]) -> str:
    """JNDI로 받던 데이터소스가 내장 Tomcat에서는 동작하지 않는다는 인수인계 줄을 한국어로 바꾼다.
    담당자가 대신 할 설정(spring.datasource.*)과, 필요한 starter가 빠졌으면 어느 모듈에 추가할지도 쓴다."""
    out = (f"JNDI 데이터소스 {m.group('b')}({m.group('f')})는 내장 Tomcat에 JNDI가 없어 동작하지 않습니다. 빈을 지우고 "
           "spring.datasource.*를 설정해 주세요(application.properties 참고).")
    if m.group("m"):
        return out + (f" spring.datasource.* 설정은 spring-boot-jdbc가 있어야 적용되니 {m.group('m')} 모듈에 "
                      "spring-boot-starter-jdbc를 추가해 주세요.")
    return out + " spring-boot-starter-jdbc는 이미 있습니다."


def _multipart_removed_ko(m: re.Match[str]) -> str:
    """CommonsMultipartResolver 빈을 지우고 Boot 업로드 설정으로 옮겼다는 줄을 한국어로 만든다."""
    items = m.group("items")
    limits = "기본값(파일 하나에 1MB, 요청 하나에 10MB)" if items == "its defaults (1MB per file, 10MB per request)" \
        else items
    return (f"CommonsMultipartResolver 빈({m.group('b')})을 legacy-config 복사본에서 지웠습니다. Spring 6에서 이 클래스가 "
            f"없어졌기 때문입니다. 대신 Spring Boot의 업로드 설정이 적용됩니다: {limits}.")


def _web_left_counts_ko(m: re.Match[str]) -> str:
    """pom이 참조하지 않아 그대로 둔 웹 콘텐츠 줄을 한국어로 만든다."""
    nums = re.match(r"^(?P<j>\d+) JSPs?(?:, (?P<o>\d+) other files?)?$", m.group("items"))
    counts = (f"JSP {nums.group('j')}개" + (f", 다른 파일 {nums.group('o')}개" if nums.group("o") else "")
              if nums else m.group("items"))
    return (f"어느 pom도 참조하지 않는 웹 콘텐츠를 그대로 두었습니다: {m.group('d')}({counts}). 예전처럼 웹 서버로 "
            f"서비스하거나 {m.group('m')} 모듈로 옮겨 주세요.")


def _enable_web_mvc_ko(m: re.Match[str]) -> str:
    """@EnableWebMvc 때문에 Boot의 MVC 자동 설정이 꺼진다는 줄을 한국어로 만든다."""
    wrote = ("(sbmig는 spring.mvc.view.*를 적지 않았습니다)" if "(no spring.mvc.view.* was written)" in m.group(0)
             else "(sbmig가 적은 spring.mvc.view.* 포함, layout.legacy_context.detect_enable_web_mvc: false)")
    return (f"{m.group('c')} 클래스에 @EnableWebMvc가 있어(또는 WebMvcConfigurationSupport를 상속해) Spring Boot의 MVC "
            f"자동 설정이 꺼집니다. 그래서 spring.mvc.* 설정{wrote}, front 모듈의 classpath:/static 파일, index.html 시작 "
            f"페이지가 모두 무시됩니다. 이 클래스의 view resolver와 resource handler가 옮긴 위치(JSP는 {m.group('m')} 모듈의 "
            f"{m.group('j')} 아래, 정적 파일은 classpath:/static/)를 가리키도록 고치거나 @EnableWebMvc를 지워 주세요.")


def _profile_choose_ko(m: re.Match[str]) -> str:
    """${…}로 파일을 고르는 위치에 맞는 파일이 여럿이거나 없다는 줄을 한국어로 만든다."""
    found = (f"패키징되는 파일 {m.group('n')}개가 맞아서({m.group('m')}) 모두 읽으면 환경별 값이 섞입니다."
             if m.group("n") else "맞는 파일이 패키징되지 않습니다.")
    return (f"{m.group('f')}: {m.group('l')} 위치는 {m.group('k')} 값으로 파일을 고릅니다. 실행할 때 {m.group('o')} 값을 "
            f"설정해 주세요(-D…, 환경 변수, 또는 {m.group('a')}). {found} Spring Boot에서는 "
            "application-<profile>.properties와 spring.profiles.active를 쓰는 방식이 일반적입니다.")


def _count_ko(m: re.Match[str], name: str) -> str:
    """영어 문장의 수 그룹(``12``, ``10,000 or more``)을 ``12개``, ``10,000개 이상``으로 바꾼다."""
    more = m.string.startswith(" or more", m.end(name))
    return f"{m.group(name)}개 이상" if more else f"{m.group(name)}개"


def jar_cleanup_not_done_ko(state: str, why: str, known_only: bool = False) -> str:
    """jar 파일을 하나도 지우지 않은 정리 단계의 결과를 한국어로 만든다. 안내서와 인수인계 줄이 함께 쓴다.
    ``state``가 unconfirmed면 지웠다가 되돌린 실행이고, 아니면 단계를 진행하지 못한 실행이다.
    ``known_only``면 한국어로 옮기지 못한 이유는 빼고, 아니면 영어 이유를 그대로 덧붙인다."""
    text = ("저장소에서 받을 수 있는 라이브러리의 jar 파일을 프로젝트에서 지워 보았지만, 결과를 확인하지 못해 모두 "
            "되돌렸습니다. 지운 jar 파일은 없습니다." if state == "unconfirmed" else
            "저장소에서 받을 수 있는 라이브러리의 jar 파일을 프로젝트에서 지우는 작업은 하지 못했습니다. jar 파일은 모두 그대로 "
            "있습니다.")
    reason = " ".join((why or "").split()).rstrip(".")
    ko = tr_line("ko", reason)
    if not reason or (known_only and ko == reason):
        return text
    return f"{text} {ko}" if ko != reason else f"{text} ({reason})"


def jar_cleanup_left_ko() -> str:
    """지운 jar 파일이나 고친 pom을 되돌리지 못한 결과를 한국어로 만든다. 안내서의 첫 확인 항목과 인수인계 줄이 함께 쓴다."""
    return ("최종 빌드가 성공한 뒤 저장소에서 받을 수 있는 라이브러리의 jar 파일을 지웠는데, 결과를 확인하지 못했고 일부 파일은 "
            "원래대로 되돌리지도 못했습니다. 그래서 결과는 어느 빌드로도 확인되지 않았습니다. 결과를 쓰기 전에 jar 파일과 pom을 "
            "올려 주신 프로젝트와 비교하고, 빌드해 확인해 주세요.")


def _jar_cleanup_left_line_ko(m: re.Match[str]) -> str:
    """되돌리지 못한 파일이 있다는 인수인계 줄을 한국어로 만든다. 줄에 파일이 적혀 있으면 그 파일도 쓴다."""
    if not m.group("files"):
        return jar_cleanup_left_ko()
    more = f" 외 {m.group('more')}개" if m.group("more") else ""
    return f"{jar_cleanup_left_ko()} 되돌리지 못한 파일: {m.group('files')}{more}"


def _jar_cleanup_ko(m: re.Match[str]) -> str:
    """jar 파일을 지운 결과를 알리는 인수인계 줄을 한국어로 만든다. 해당하는 내용이 있을 때만 문장을 덧붙인다."""
    out = [f"프로젝트 안의 jar 파일 {m.group('n')}개를 지웠습니다. 같은 라이브러리를 이제 저장소에서 받아 오며, 다시 빌드해 "
           "성공을 확인했습니다."]
    if m.group("d"):
        out.append(f"그중 {m.group('d')}개는 지운 파일과 이제 쓰는 버전이 다릅니다. 그 라이브러리를 쓰는 기능을 확인해 주세요.")
    if m.group("libs"):
        more = f" 외 {m.group('more')}개" if m.group("more") else ""
        out.append(f"애플리케이션과 함께 패키징되도록 pom의 `provided` 설정도 해제했습니다({m.group('libs')}{more}).")
    if m.group("k"):
        out.append(f"jar 파일 {m.group('k')}개는 그대로 두었습니다(이유는 {m.group('log')} 파일에 있습니다).")
    return " ".join(out + ["「프로젝트에 포함된 jar」를 봐 주세요."])


def _jar_unused_ko(m: re.Match[str]) -> str:
    """전환이 복사했지만 결과가 쓰지 않아 지운 jar 파일을 알리는 인수인계 줄을 한국어로 만든다."""
    more = f" 외 {m.group('more')}개" if m.group("more") else ""
    return (f"전환하면서 {m.group('dir')} 폴더에 복사했던 jar 파일 {m.group('n')}개를 지웠습니다. 결과 프로젝트의 어느 pom도 이 파일을 "
            "쓰지 않습니다. 올려 주신 프로젝트에는 그대로 있으니, 실행할 때 필요한 jar가 있으면 거기서 가져와 pom에 추가해 주세요. "
            f"지운 파일: {m.group('files')}{more}")


def _name_search_several_ko(m: re.Match[str]) -> str:
    """파일 이름으로 찾은 아티팩트가 여럿이라 쓰지 않았다는 문장을 한국어로 만든다."""
    # 줄여 쓴 수 뒤에는 남은 수 대신 "and more"가 온다. "외 다수"로 쓴다
    more = f" 외 {m.group('m')}개" if m.group("m") else (" 외 다수" if " and more)" in m.string else "")
    listed = f"({m.group('l')}{more})" if m.group("l") else ""
    return (f"파일 이름으로 저장소를 검색했더니 같은 이름(`{m.group('a')}`)의 아티팩트가 {_count_ko(m, 'k')}"
            f"{listed} 있어, 이 jar가 어느 것인지 정할 수 없었습니다.")


def _name_search_content_ko(m: re.Match[str]) -> str:
    """파일 이름으로 찾은 jar의 내용이 달라 쓰지 않았다는 문장을 한국어로 만든다."""
    return (f"파일 이름으로 저장소를 검색해 같은 이름과 버전의 jar({m.group('c')})를 찾았지만, 내용이 이 jar와 달라 쓰지 "
            f"않았습니다(내용이 다른 항목: {_count_ko(m, 'd')}, 이 jar에만 있는 항목: {_count_ko(m, 'o')}, "
            f"저장소 jar에만 있는 항목: {_count_ko(m, 't')}).")


def _name_search_version_ko(m: re.Match[str]) -> str:
    """파일 이름으로 찾은 아티팩트에 이 jar의 버전이 없다는 문장을 한국어로 만든다."""
    has = f"저장소에 있는 버전: {m.group('h')}" if m.group("h") else "저장소에 버전 목록이 없습니다"
    return (f"파일 이름으로 저장소를 검색해 아티팩트({m.group('ga')})를 찾았지만, 이 jar의 버전({m.group('v')})은 "
            f"저장소에 없습니다({has}).")


def _web_resources_ko(m: re.Match[str]) -> str:
    """원래 war 플러그인(webResources)이 클래스 폴더에 넣던 폴더를 이제 모듈의 빌드가 복사한다는 줄을 한국어로 바꾼다."""
    found = re.findall(r"`[^`]*` \([^()]*\)", m.group("items"))
    parts = ", ".join(_web_resource_part_ko(x) for x in found) if found else m.group("items")
    return (f"{m.group('pom')}의 maven-war-plugin webResources가 WEB-INF/classes에 복사하던 폴더는 이제 "
            f"{m.group('m')} 모듈의 빌드가 클래스 폴더로 복사합니다: {parts}.")


_STRUTS1_COUNTS = (r"(?P<a>\d+) action classes, (?P<f>\d+) form classes, (?P<js>\d+) of (?P<jt>\d+) JSPs with Struts "
                   r"tags, (?P<m>\d+) action mappings and (?P<fb>\d+) form beans in (?P<c>\d+) struts-config files, "
                   r"(?P<xs>\d+) of (?P<xt>\d+) java files on Struts 1")
_STRUTS1_FAMILY_KO = {"code": "코드", "wiring": "설정 연결", "build": "빌드 의존성"}


def _struts1_fams_ko(text: str) -> str:
    """Struts 1 프로젝트로 본 근거의 종류 목록을 한국어로 바꾼다."""
    return ", ".join(_STRUTS1_FAMILY_KO.get(f.strip(), f.strip()) for f in text.split(","))


def _struts1_counts_ko(m: re.Match[str]) -> str:
    """프로젝트가 Struts 1을 얼마나 쓰는지(Action, 폼, JSP, 설정 파일의 개수)를 한국어로 쓴다."""
    return (f"Action 클래스 {m.group('a')}개, ActionForm 클래스 {m.group('f')}개, JSP {m.group('jt')}개 중 "
            f"{m.group('js')}개가 Struts 태그 사용, struts-config 파일 {m.group('c')}개에 action 매핑 {m.group('m')}개와 "
            f"form-bean {m.group('fb')}개, java 파일 {m.group('xt')}개 중 {m.group('xs')}개가 Struts 1 사용")


def _struts1_head_ko(m: re.Match[str]) -> str:
    """Struts 1 안내의 첫 문장이다. 변환을 거절했는지, 설정 때문에 멈추지 않고 진행했는지를 말한다."""
    return ("Struts 1 프로젝트라 변환하지 않았습니다." if m.group("shead") == "not converted" else
            "Struts 1 프로젝트입니다. intake.struts1_policy: continue 설정이라 이 검사는 실행을 멈추지 않았습니다"
            "(권장하지 않습니다).")


def _struts1_registered_ko(m: re.Match[str]) -> str:
    """서블릿 등록과 action 매핑으로 정한 Struts 1 프로젝트의 인수인계 첫 줄을 한국어로 만든다."""
    return (f"{_struts1_head_ko(m)} 프로젝트 코드는 Struts 1을 쓰지 않지만, web.xml이 Struts 1 서블릿을 등록하고 "
            f"그 서블릿이 읽는 struts-config 파일이 action {m.group('lk')}개를 매핑하고 있어서 전환한 뒤에는 그 요청이 "
            f"동작하지 않습니다. Struts 1은 javax.servlet으로만 만들어져 있고 Jakarta 버전이 없어서, Spring MVC로 "
            f"옮기려면 화면 처리 부분을 새로 만들어야 합니다(근거: {_struts1_fams_ko(m.group('sfams'))}; {_struts1_counts_ko(m)}).")


def _struts1_project_ko(m: re.Match[str]) -> str:
    """Struts 1 프로젝트의 인수인계 첫 줄을 한국어로 만든다."""
    head = ("Struts 1 프로젝트라 변환하지 않았습니다." if m.group("shead") == "not converted" else
            "Struts 1 프로젝트입니다. intake.struts1_policy: continue 설정이라 이 검사는 실행을 멈추지 않았습니다"
            "(권장하지 않습니다).")
    return (f"{head} Struts 1은 javax.servlet으로만 만들어져 있고 Jakarta 버전이 없어서, Spring MVC로 옮기려면 화면 처리 "
            f"부분을 새로 만들어야 합니다(근거: {_struts1_fams_ko(m.group('sfams'))}; {_struts1_counts_ko(m)}).")


_FLOOR_SOURCE_KO = {"direct": "직접 선언", "parent": "부모 pom", "bundled": "포함된 jar", "transitive": "간접 의존성"}
_FLOOR_SOURCE_RE = re.compile(r"\((direct|parent|bundled|transitive): ")


def _floor_name_ko(name: str) -> str:
    return "사내" if name == "in-house" else name


_FLOOR_PARENT_RE = re.compile(r"\(parent of ([^()]*)\)")


# 판단하지 못한 항목의 이유(sbmig.analyze.framework_floor). 값 뒤에 받침에 따라 바뀌는 조사를 두지 않는다
_FLOOR_WHY_KO = ((re.compile(r"; a <profile> sets (\$\{[^}]*\})\)"), r"; 프로필이 바꾸는 속성 `\1`)"),
                 (re.compile(r"; a <profile> declares or manages [^()]*\)"), "; 프로필이 선언하거나 관리하는 아티팩트)"),
                 (re.compile(r"; \.mvn/maven\.config sets (\$\{[^}]*\})\)"),
                  r"; `.mvn/maven.config` 파일이 정하는 속성 `\1`)"),
                 (re.compile(r"; not a plain version\)"), "; 버전 숫자로 읽을 수 없는 값)"),
                 (re.compile(r", resolved by Maven\)"), ", Maven이 정한 버전)"))


def _floor_items_ko(text: str) -> str:
    """지원하는 버전보다 낮은 프레임워크를 찾은 위치와 근거의 목록을 한국어로 바꾼다."""
    # 부모에서 온 항목의 위치는 그것을 물려받은 pom이다
    text = _FLOOR_PARENT_RE.sub(lambda m: f"(`{m.group(1)}`의 부모 pom)", text)
    for rx, ko in _FLOOR_WHY_KO:
        text = rx.sub(ko, text)
    return _FLOOR_SOURCE_RE.sub(lambda m: f"({_FLOOR_SOURCE_KO[m.group(1)]}: ", text)


def _floor_abort_ko(m: re.Match[str]) -> str:
    """지원하지 않는 프레임워크 버전으로 거절한 중단 사유를 한국어로 만든다. 설정 키는 쓰지 않는다."""
    f = m.group("floor")
    return (f"이 프로젝트가 쓰는 {_floor_name_ko(m.group('name'))} 프레임워크 버전({m.group('v')})은 지원하지 않습니다. "
            f"{f} 버전부터 지원합니다. 프레임워크를 {f} 버전 이상으로 올린 뒤 다시 신청해 주세요.")


def _floor_named_abort_ko(m: re.Match[str]) -> str:
    """설정한 이름 그대로가 아닌 선언을 보고 거절한 중단 사유를 한국어로 만든다. 무엇을 보았는지 아티팩트를 적는다."""
    f = m.group("floor")
    return (f"이 프로젝트가 쓰는 {_floor_name_ko(m.group('name'))} 프레임워크 버전은 지원하지 않습니다"
            f"(`{m.group('art')}` {m.group('v')}, {_floor_items_ko('(' + m.group('where') + ')')[1:-1]}). "
            f"{f} 버전부터 지원합니다. 프레임워크를 {f} 버전 이상으로 올린 뒤 다시 신청해 주세요.")


def _floor_refusal_ko(m: re.Match[str]) -> str:
    """지원하지 않는 프레임워크 버전으로 거절한 인수인계 첫 줄을 한국어로 만든다."""
    more = f" 외 {m.group('more')}건" if m.group("more") else ""
    return (f"지원하는 버전({m.group('floor')} 버전 이상)보다 낮은 {_floor_name_ko(m.group('name'))} 프레임워크를 찾은 곳: "
            f"{_floor_items_ko(m.group('items'))}{more}")


def _floor_unknown_ko(m: re.Match[str]) -> str:
    """프레임워크 버전을 읽지 못해 판단하지 않았다는 줄을 한국어로 만든다. 읽지 못한 곳이 있으면 함께 적는다."""
    name, floor = _floor_name_ko(m.group("name")), m.group("floor")
    if not m.group("items"):
        return f"{name} 프레임워크 버전을 확인하지 못해 지원하는 버전({floor} 버전 이상)인지 판단하지 않았습니다."
    more = f" 외 {m.group('more')}건" if m.group("more") else ""
    return (f"{name} 프레임워크 버전을 확인하지 못한 곳: {_floor_items_ko(m.group('items'))}{more}. 그래서 지원하는 "
            f"버전({floor} 버전 이상)인지 판단하지 않았습니다.")


def _floor_jar_abort_ko(m: re.Match[str]) -> str:
    """프로젝트 안의 jar 때문에 거절한 중단 사유를 한국어로 만든다. 설정 키는 쓰지 않는다."""
    f = m.group("floor")
    return (f"이 프로젝트에 pom이 선언하지 않은 {_floor_name_ko(m.group('name'))} 프레임워크 jar(버전 {m.group('v')})가 "
            f"있습니다: `{m.group('jar')}`. {f} 버전부터 지원합니다. 이 jar를 {f} 버전 이상으로 바꾸거나, 쓰지 않는 jar라면 "
            f"지운 뒤 다시 신청해 주세요.")


def code_span_parts(text: str) -> list[tuple[bool, str]]:
    """문자열을 코드 스팬과 그 밖의 글로 나눈다. (스팬인지, 원문) 목록이다.
    여는 백틱 줄과 길이가 같은 백틱 줄이 나올 때까지를 스팬으로 본다. 닫히지 않으면 나머지를 글로 둔다."""
    out: list[tuple[bool, str]] = []
    i, n = 0, len(text)
    while i < n:
        j = text.find("`", i)
        if j < 0:
            out.append((False, text[i:]))
            break
        if j > i:
            out.append((False, text[i:j]))
        r = j
        while r < n and text[r] == "`":
            r += 1
        fence = text[j:r]
        k = text.find(fence, r)
        while k >= 0 and ((k > 0 and text[k - 1] == "`") or (k + len(fence) < n and text[k + len(fence)] == "`")):
            k = text.find(fence, k + 1)
        if k < 0:
            out.append((False, text[j:]))
            break
        out.append((True, text[j:k + len(fence)]))
        i = k + len(fence)
    return out


_STRUTS1_EVIDENCE_KO = {"code: ": "코드: ", "wiring: ": "설정 연결: ", "build: ": "빌드 의존성: ",
                        "test sources: ": "테스트 소스: "}


def _struts1_traces_ko(m: re.Match[str]) -> str:
    """Struts 1 흔적 메모를 한국어로 만든다. 경로는 코드 스팬이라 그 안의 글자는 바꾸지 않는다."""
    parts = []
    for is_span, piece in code_span_parts(m.group("sev")):
        if not is_span:
            for en, ko in _STRUTS1_EVIDENCE_KO.items():
                piece = piece.replace(en, ko)
        parts.append(piece)
    if m.group("sreason").startswith("no code"):
        reason = ("프로젝트 코드는 쓰지 않습니다" + (f"(테스트 소스 파일 {m.group('tn')}개만 씁니다)" if m.group("tn") else ""))
    else:
        reason = "프로젝트 코드는 쓰지만 연결하거나 가져오는 것이 없습니다"
    return (f"Struts 1 흔적이 있습니다. {reason}. 근거: {''.join(parts)}. Struts 1 프로젝트로 보지 않아 이 검사에서는 "
            f"멈추지 않았습니다. Struts 1을 아직 쓰는지 확인해 주세요({_struts1_counts_ko(m)}).")


def _struts1_evidence_ko(text: str) -> str:
    """근거 목록의 계열 이름만 한국어로 바꾼다. 코드 스팬 안의 글자는 그대로 둔다."""
    if text == "none":
        return "없음"
    parts = []
    for is_span, piece in code_span_parts(text):
        if not is_span:
            for en, ko in _STRUTS1_EVIDENCE_KO.items():
                piece = piece.replace(en, ko)
        parts.append(piece)
    return "".join(parts)


_STRUTS1_PART_KO = {"java sources": "java 소스", "JSP and tag files": "JSP와 태그 파일",
                    "web.xml and Struts configurations": "web.xml과 Struts 설정", "pom files": "pom 파일",
                    "jar names": "jar 이름", "files after the first 200,000": "20만 번째 이후 파일",
                    " (files not read: ": "(읽지 못한 파일: "}


def _struts1_incomplete_ko(m: re.Match[str]) -> str:
    """Struts 1 검사를 끝까지 하지 못했다는 메모를 한국어로 만든다. 부분 이름만 바꾸고 파일 경로는 그대로 둔다."""
    unread = []
    for is_span, piece in code_span_parts(m.group("sunread")):
        if not is_span:
            for en, ko in _STRUTS1_PART_KO.items():
                piece = piece.replace(en, ko)
        unread.append(piece)
    return (f"Struts 1 검사를 끝까지 하지 못했습니다(읽지 못한 부분: {''.join(unread)}). 지금까지 찾은 근거로는 Struts 1 "
            f"프로젝트가 아니고, 읽지 못한 부분이 있어 Struts 1 여부를 판정하지 않았으며 이 검사에서는 멈추지 않았습니다. 프로젝트가 "
            f"Struts 1을 쓰는지 확인해 주세요. 근거: {_struts1_evidence_ko(m.group('sev'))} ({_struts1_counts_ko(m)}).")


# 모듈 밖 폴더를 모듈로 옮긴 인수인계 줄(sbmig/restructure/normalize.py)의 한국어. 그 문구를 바꾸면 함께 바꾼다
_NORM_KIND_KO = {"class": "클래스", "resource": "리소스", "page": "웹 파일", "descriptor": "web.xml",
                 "deliverable": "산출물"}
# 코드 표기 하나. 이름에 백틱이 있으면 normalize.cs가 더 긴 울타리로 감싼다
_NORM_CS = r"(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)"
# 컴파일하지 못한 까닭. 로그의 첫 오류이거나, 오류 없이 class 파일만 없었다는 문장(normalize.compiled_nothing_sentence)이다
_NORM_CAUSE = (rf"(?:first error: (?P<e>{_NORM_CS}|``)|(?:module (?P<em>{_NORM_CS})|the project root): Maven compiled "
               r"(?P<en>\d+) Java source\(s\) and left no class file(?: \(\+(?P<ek>\d+) more module\(s\)\))?)")
_NORM_FROM = re.compile(rf"(?P<n>\d+) from (?P<a>{_NORM_CS})")
_NORM_PLACE = re.compile(rf"(?P<a>{_NORM_CS}) \((?P<n>\d+)\)")
_NORM_MORE = re.compile(r" \(\+(?P<n>\d+) more\)$")
_NORM_LABEL = re.compile(rf"^(?P<p>{_NORM_CS}) execution (?P<id>{_NORM_CS})(?: \(phase (?P<ph>[^)]+)\))?$")
_NORM_TASKS = re.compile(r"^(?P<n>\d+) tasks, the first (?P<k>\d+): (?P<l>.+)$")


def _norm_list_ko(text: str) -> str:
    """코드 표기 목록 끝의 ``(+N more)``를 한국어로 바꾼다."""
    return _NORM_MORE.sub(lambda m: f" 외 {m.group('n')}개", text)


def _norm_kept_ko(count: str, folders: str) -> str:
    """다른 pom이나 프로필의 ``<systemPath>`` 때문에 옮기지 않고 복사한 파일을 알리는 문장을 만든다."""
    return (f" 다른 pom이나 프로필의 `<systemPath>`에서도 쓰는 파일 {count}개는 옮기지 않고 복사했습니다"
            f"(복사한 폴더: {_norm_list_ko(folders)}). 원래 위치의 파일도 그대로 있습니다.")


def _norm_cause_ko(m: re.Match[str]) -> str:
    """컴파일하지 못한 까닭을 문장의 괄호 안에 넣을 한국어로 만든다. ``m``은 ``_NORM_CAUSE``가 들어 있는 패턴의 결과다.
    첫 오류는 원문 그대로 넣는다. 오류 없이 class 파일만 없었으면 모듈과 소스 수를 넣어 그 사실을 쓴다."""
    if m.group("e"):
        return f"첫 오류: {m.group('e')}"
    where = f"모듈 {m.group('em')}" if m.group("em") else "프로젝트 최상위 폴더"
    more = f", 다른 모듈 {m.group('ek')}개도 같습니다" if m.group("ek") else ""
    return (f"{where}: Maven이 java 소스 {m.group('en')}개를 컴파일한다고 기록했지만 `.class` 파일이 하나도 만들어지지 "
            f"않았습니다{more}")


def _uncompiled_ko(m: re.Match[str]) -> str:
    """올린 프로젝트가 여기서 컴파일되지 않아 클래스 비교 없이 소스를 옮겼다는 문장을 만든다.
    ``m``에서 까닭과 옮긴 소스 수(``n``), 이제 산출물에 넣지 않는 소스 복사본 수(``k``)를 읽는다. ``k``가 없으면 그 말은 빠진다."""
    k = m.group("k")
    held = f" 원래 산출물에 이 소스의 사본으로 들어 있던 `.java` 파일 {k}개는 이제 산출물에 넣지 않습니다." if k else ""
    return (f"올린 프로젝트가 여기서 컴파일되지 않았습니다({_norm_cause_ko(m)}). 그래서 소스 파일 {m.group('n')}개는 컴파일러의 소스 "
            f"폴더 기준으로 옮겼고, 그 클래스는 비교하지 않았습니다.{held} "
            + ("산출물의 다른 파일은 비교했고, 원래와 다른 것은 따로 적었습니다." if "differs is told separately" in m.string else
               "산출물의 다른 파일은 모두 같습니다."))


def uncompiled_text_ko(rec: dict) -> str:
    """「모듈 밖 폴더 정리」 절에 넣을, 원래 빌드가 컴파일되지 않아 소스 폴더 기준으로 옮겼다는 한국어 문장을 만든다.
    ``rec``은 정리 단계의 기록이다. 영어 문장을 만든 뒤 번역하고, 모양이 맞지 않으면 영어 문장을 그대로 반환한다."""
    from sbmig.restructure.normalize import uncompiled_text
    m = re.match(rf"^The project as uploaded did not compile here \({_NORM_CAUSE}\), so its "
                 r"(?P<n>\d+) source file\(s\) were moved by the compiler's source folder and its classes were not "
                 r"compared(?:; the (?P<k>\d+) `\.java` file)?", uncompiled_text(rec))
    return _uncompiled_ko(m) if m else uncompiled_text(rec)


def norm_difference_ko(text: str) -> str:
    """「모듈 밖 폴더 정리」 절에 넣을, 원래 산출물과 다른 항목 하나(``normalize.diff_text``)를 한국어로 바꾼다.
    모양이 맞지 않으면 그대로 반환한다."""
    m = re.match(rf"^(?P<w>lost|changed|added): (?P<k>\S+) (?P<p>{_NORM_CS}) of (?P<m>{_NORM_CS})$", text)
    if not m:
        return text
    what = {"lost": "다시 만든 산출물에 없음", "changed": "내용이 다름", "added": "새로 들어감"}[m.group("w")]
    return f"{what}: {_NORM_KIND_KO.get(m.group('k'), m.group('k'))} {m.group('p')}(모듈 {m.group('m')})"


def _norm_uncompiled_ko(m: re.Match[str]) -> str:
    """원래 빌드가 컴파일되지 않았다는 인수인계 줄을 한국어로 바꾼다. 옮긴 소스 이름이 있으면 뒤에 붙인다."""
    text = _uncompiled_ko(m)
    return text + (f" 옮긴 소스: {_norm_list_ko(m.group('files'))}." if m.group("files") else "")


def _norm_label_ko(label: str) -> str:
    """pom에서 지운 플러그인 실행(execution)의 이름, 플러그인, 단계를 한국어로 쓴다. 모르는 모양은 그대로 반환한다."""
    m = _NORM_LABEL.match(label)
    if not m:
        return label
    phase = f", 단계 {m.group('ph')}" if m.group("ph") else ""
    return f"{m.group('id')}(플러그인 {m.group('p')}{phase})"


def norm_task_ko(task: str) -> str:
    """antrun 작업 설명 하나(``copy `A` to `B```)를 ``copy(`A`, 대상 `B`)`` 꼴로 바꾼다."""
    name, _, rest = task.partition(" ")
    if not rest:
        return name
    if rest.startswith("to "):
        return f"{name}(대상 {rest[3:]})"
    return f"{name}({rest.replace(' to ', ', 대상 ')})"


def _norm_tasks_ko(text: str) -> str:
    """antrun 작업 여러 개의 목록을 한국어로 바꾼다. 앞의 몇 개만 나열한 목록이나 개수만 있는 것도 받는다."""
    m = _NORM_TASKS.match(text)
    if m:
        return f"작업 {m.group('n')}개(앞의 {m.group('k')}개: {_norm_tasks_ko(m.group('l'))})"
    if re.fullmatch(r"\d+ tasks", text):
        return f"작업 {text.split()[0]}개"
    parts = re.split(r", (?=[a-zA-Z][\w-]*(?: |$))", text)
    return ", ".join(norm_task_ko(x) for x in parts)


def _norm_props_ko(text: str) -> str:
    """pom 속성 목록에서 개수를 말하는 영어를 한국어로 바꾼다. 이름만 나열한 목록은 그대로 반환한다."""
    m = re.match(r"^(?P<n>\d+) properties, the first (?P<k>\d+): (?P<l>.+)$", text)
    if m:
        return f"속성 {m.group('n')}개(앞의 {m.group('k')}개: {m.group('l')})"
    if re.fullmatch(r"\d+ properties", text):
        return f"속성 {text.split()[0]}개"
    return text


def norm_did_ko(did: str) -> str:
    """컴파일 실행이 하던 일(``compiled `A` into `B```)을 한국어로 바꾼다. 모르는 문장은 그대로 둔다."""
    m = re.match(r"^compiled (?P<s>.+?)(?: into (?P<o>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)))?$", did)
    if m:
        return f"컴파일한 소스 {m.group('s')}" + (f", 출력 폴더 {m.group('o')}" if m.group("o") else "")
    return did


def _norm_done_ko(m: re.Match[str]) -> str:
    """모듈 밖 폴더에서 가져오던 파일을 이관 전에 모듈 안으로 옮겼다는 인수인계 줄을 한국어로 바꾼다.
    옮긴 구조로 원래 산출물을 다시 만들어 똑같았다는 확인 결과와, 그 파일들이 최종 결과의 어디에 있는지를 쓴다.
    업그레이드가 지웠거나, 최종 빌드 뒤에 jar 정리가 지웠거나, 결과에서 찾지 못한 파일이 있으면 그 수도 쓴다."""
    many = re.match(r"^from (?P<k>\d+) upload folders, listed in the section \"Layout normalisation\"$", m.group("items"))
    froms = (f"폴더 {many.group('k')}곳에서. 목록은 「모듈 밖 폴더 정리」 절에 적었습니다" if many else
             ", ".join(f"{x.group('a')}에서 {x.group('n')}개" for x in _NORM_FROM.finditer(m.group("items"))))
    copied = (f" 산출물이 다른 이름으로 쓰던 파일 {m.group('c')}개는 그 이름으로 복사했습니다." if m.group("c") else "")
    out = (f"{m.group('m')} 모듈은 올린 프로젝트의 모듈 밖 폴더({_norm_list_ko(m.group('tops'))})에서 파일을 가져와 "
           f"산출물을 만들고 있었습니다. 이관 전에 그 파일 {m.group('n')}개를 모듈로 가져왔습니다(올린 프로젝트의 {froms})."
           f"{copied} 그 구조로 원래 산출물({m.group('a')})을 다시 만들어 보니 항목 "
           + (f"{m.group('of')}개 중 {m.group('e')}개가 같았습니다." if m.group("of") else
              f"{m.group('e')}개가 모두 같았습니다."))
    if m.group("placed"):
        out += (f" 결과에서는 그중 {m.group('placed')}개가 폴더 {m.group('nf')}곳에 있습니다(「모듈 밖 폴더 정리」 절에 "
                "적었습니다).")
    if m.group("unknown"):
        out += " 결과에서 어느 폴더에 있는지는 확인하지 못했습니다."
    if m.group("upg"):
        out += (f" 그중 {m.group('upg')}개는 프레임워크 업그레이드가 대신할 Spring Boot 설정을 쓰고 지웠습니다"
                "(업그레이드 절의 「없앤 파일」에 있습니다).")
    if m.group("jars"):
        out += (f" 그중 {m.group('jars')}개는 jar 파일이고, 같은 라이브러리를 이제 저장소에서 받아 오므로 최종 빌드가 성공한 뒤 "
                "지웠습니다.")
    if m.group("miss"):
        out += f" 그중 {m.group('miss')}개는 결과에서 같은 내용으로 찾지 못했습니다."
    return out


def _norm_compile_ko(m: re.Match[str]) -> str:
    """모듈 밖의 소스를 컴파일하던 플러그인 실행을 pom에서 지웠다는 인수인계 줄을 한국어로 바꾼다."""
    out = (f"올린 프로젝트의 {m.group('p')}에서 모듈 밖에서 소스를 읽던 실행을 지웠습니다. 지운 실행: "
           f"{_norm_label_ko(m.group('label'))}, 하던 일: {norm_did_ko(m.group('did'))}. 이제 Maven 표준 빌드가 모듈의 "
           "`src/main/java`를 컴파일합니다.")
    if m.group("carried"):
        out += f" 그 실행에 있던 설정({_norm_list_ko(m.group('carried'))})은 컴파일러 플러그인 설정으로 옮겼습니다."
    return out


def _norm_antrun_ko(m: re.Match[str]) -> str:
    """모듈 밖의 파일을 가져오던 antrun 실행을 pom에서 지웠다는 인수인계 줄을 한국어로 바꾼다."""
    out = (f"올린 프로젝트의 {m.group('p')}에서 모듈 밖에서 파일을 읽던 실행을 지웠습니다. 지운 실행: "
           f"{_norm_label_ko(m.group('label'))}. 다음 작업이 모듈 밖에서 가져오던 파일은 이제 Maven 표준 빌드가 모듈의 "
           f"표준 폴더에서 가져옵니다: {_norm_tasks_ko(m.group('tasks'))}.")
    if m.group("gone"):
        out += f" 더는 실행하지 않는 작업: {_norm_tasks_ko(m.group('gone'))}."
    return out


# 파일을 옮기지 않았거나 되돌린 이유 가운데 문장 전체가 이유 하나인 것. normalize.py와 normalize_step.py의 문구와 같이 바꾼다.
# 오류 메시지에는 서버 경로가 들어갈 수 있어서 오류의 종류만 쓴다
_NORM_REASONS: list[tuple[re.Pattern[str], str]] = [(re.compile(p, re.S), ko) for p, ko in (
    (rf"^(?P<p>{_NORM_CS}) names no folder outside the module that sbmig knows how to remove$",
     r"\g<p> 파일에서 모듈 밖 폴더를 쓰는 설정 가운데 sbmig가 지울 수 있는 것을 찾지 못했습니다"),
    (rf"^the listing names (?P<s>{_NORM_CS}) as the source of (?P<c>{_NORM_CS}), but the module's original build "
     rf"compiles (?P<b>{_NORM_CS})$",
     r"클래스 \g<c>의 원래 소스가 산출물 목록과 빌드 설정에서 다릅니다(목록: \g<s>, 빌드가 컴파일하는 파일: \g<b>)"),
    (rf"^(?P<s>{_NORM_CS}) is also packaged by ``$", r"\g<s> 파일은 프로젝트 최상위 모듈의 산출물에도 들어갑니다"),
    (rf"^the artifact entry (?P<e>{_NORM_CS}) has a path that cannot be placed$",
     r"산출물 안의 경로(\g<e>)에 맞는 위치를 모듈 안에 정할 수 없습니다"),
    (rf"^(?P<s>{_NORM_CS}) has a path that cannot be placed$",
     r"\g<s> 파일을 옮길 위치를 모듈 안에 정할 수 없습니다"),
    (rf"^(?P<s>{_NORM_CS}) could not be read$", r"\g<s> 파일을 읽지 못했습니다"),
    (rf"^(?P<s>{_NORM_CS}) could not be read \((?P<x>\w+)\)$",
     r"\g<s> 파일을 읽지 못했습니다(오류 종류: `\g<x>`)"),
    (rf"^(?P<a>{_NORM_CS}) and (?P<b>{_NORM_CS}) would both go to (?P<t>{_NORM_CS})$",
     r"서로 다른 두 파일(\g<a>, \g<b>)을 옮길 위치가 같습니다(\g<t>)"),
    (rf"^(?P<t>{_NORM_CS}) is not a plain file$", r"파일을 옮길 위치(\g<t>)에 폴더나 심볼릭 링크가 이미 있습니다"),
    (rf"^(?P<t>{_NORM_CS}) is itself the source of another artifact entry$",
     r"파일을 옮길 위치(\g<t>)에 이미 있는 파일도 산출물에 들어가므로 덮어쓸 수 없습니다"),
    (rf"^(?P<s>{_NORM_CS}) is not tracked by git in the run's copy$",
     r"\g<s> 파일은 이관용 사본의 git에 등록되어 있지 않습니다"),
    (rf"^(?P<t>{_NORM_CS}) is a path the project's ignore rules hide$",
     r"파일을 옮길 위치(\g<t>)는 프로젝트의 git 제외 규칙에 걸립니다"),
    (r"^a pom is too large to read$", r"pom 파일이 너무 커서 읽지 못했습니다"),
    (rf"^(?P<p>{_NORM_CS}) is too large to read$", r"\g<p> 파일이 너무 커서 읽지 못했습니다"),
    (rf"^(?P<p>{_NORM_CS}) has a DOCTYPE and is not edited$",
     r"\g<p> 파일에 DOCTYPE 선언이 있어 고치지 않았습니다"),
    (rf"^two removed compiler executions set (?P<n>{_NORM_CS}) differently "
     rf"\((?P<a>{_NORM_CS}) and (?P<b>{_NORM_CS})\)$",
     r"지울 컴파일 실행 두 개(\g<a>, \g<b>)의 컴파일러 설정 \g<n> 값이 서로 다릅니다"),
    (r"^the working tree has changes that are not committed$", r"이관용 사본에 커밋하지 않은 변경이 있습니다"),
    (r"^the plan could not be made \((?P<x>\w+)\)$",
     r"파일을 옮길 계획을 세우다가 오류가 났습니다(오류 종류: `\g<x>`)"),
    (r"^the step failed \((?P<x>\w+): .*\)$", r"파일을 옮기는 중에 오류가 났습니다(오류 종류: `\g<x>`)"),
)]


def _norm_why_ko(why: str) -> str:
    """모듈 밖 폴더의 파일을 모듈로 옮기지 않았거나 옮겼다가 되돌린 이유를 한국어로 바꾼다.
    담당자가 고칠 수 있는 이유면 무엇을 하고 다시 실행할지도 쓴다. 문장 끝의 마침표는 호출하는 쪽이 붙인다."""
    for pattern, ko in _NORM_REASONS:
        if m := pattern.match(why):
            return m.expand(ko)
    m = re.match(r"^two modules build from folders outside themselves \((?P<l>.+)\); one module at a time is "
                 r"normalised$", why)
    if m:
        return f"모듈 밖 폴더를 쓰는 모듈이 둘 이상입니다({m.group('l')}). 한 번에 한 모듈만 옮깁니다"
    m = re.match(r"^the original build did not compile (?P<n>\d+) source file\(s\) on (?P<j>this JDK|JDK \d+): "
                 r"(?P<l>.+?)"
                 rf"(?:; (?P<why>{_NORM_CAUSE}))?; "
                 r"sbmig cannot tell what the artifact holds, so (?P<a>raise the "
                 r"compiler's source / target to a level (?:this JDK|JDK \d+) compiles|make these sources compile on "
                 r"(?:this JDK|JDK \d+)), then run again$", why)
    if m:
        err = f"({_norm_cause_ko(m)})" if m.group("why") else ""
        # JDK 이름은 "이 JDK" 또는 "JDK(버전 8)"이다. 값 뒤에 받침에 따라 바뀌는 조사를 붙이지 않는다
        jdk = "이 JDK" if m.group("j") == "this JDK" else f"JDK(버전 {m.group('j')[4:]})"
        advice = (f"컴파일러의 source / target을 {jdk}에서 컴파일되는 수준으로 올린 뒤 다시 실행해 주세요"
                  if m.group("a").startswith("raise") else f"이 소스가 {jdk}에서 컴파일되게 고친 뒤 다시 실행해 주세요")
        return (f"원래 빌드가 {jdk}에서 소스 파일 {m.group('n')}개({_norm_list_ko(m.group('l'))})를 컴파일하지 "
                f"못했습니다{err}. 그래서 산출물에 무엇이 들어 있는지 알 수 없습니다. {advice}")
    m = re.match(r"^the original build produced no class from (?P<r>.+?) \((?P<n>\d+) source file\(s\)\), so sbmig "
                 r"cannot tell what the artifact needs from it; the module is left as it is$", why)
    if m:
        return (f"원래 빌드는 폴더({m.group('r')})의 소스 파일 {m.group('n')}개에서 클래스를 하나도 만들지 않았습니다. "
                "그래서 산출물에 그 폴더의 무엇이 필요한지 알 수 없습니다. 모듈은 올린 구조 그대로 두었습니다")
    m = re.match(r"^(?P<n>\d+) source file\(s\) produced no class of their own name in the original artifact "
                 r"\((?P<l>.+)\): a file whose types have other names, or a file the build leaves out in a way sbmig "
                 r"does not read; the module is left as it is$", why)
    if m:
        return (f"소스 파일 {m.group('n')}개({_norm_list_ko(m.group('l'))})는 원래 산출물에 같은 이름의 클래스를 만들지 "
                "않았습니다. 파일 안의 타입 이름이 파일 이름과 다르거나, sbmig가 읽지 못하는 방식으로 빌드가 빼는 파일일 수 "
                "있습니다. 모듈은 올린 구조 그대로 두었습니다")
    m = re.match(r"^the original build did not compile here, and its artifact holds (?P<n>\d+) `\.java` file\(s\) from "
                 rf"(?P<l>.+?) without their classes; sbmig does not read how (?P<p>{_NORM_CS}) compiles them, so it "
                 r"cannot tell sources from plain files; the module is left as it is$", why)
    if m:
        return (f"원래 빌드가 여기서 컴파일되지 않아 산출물에 폴더({_norm_list_ko(m.group('l'))})의 `.java` 파일 "
                f"{m.group('n')}개가 클래스 없이 들어 있습니다. sbmig는 {m.group('p')} 파일이 이 소스를 어떻게 컴파일하는지 "
                "읽지 못합니다. 그래서 컴파일할 소스인지 그대로 넣는 파일인지 알 수 없습니다. 모듈은 올린 구조 그대로 "
                "두었습니다")
    m = re.match(r"^the upload was rebuilt here after its own build did not run on (?P<j>this JDK|JDK \d+)"
                 r"(?: \((?P<how>.+?)\))?; that build removed (?P<n>\d+) file\(s\) other build steps had put into the "
                 r"web application(?: \((?P<l>.+?)(?:, \+(?P<more>\d+) more)?\))?, so the as-is artifact is not the one "
                 r"the project's own build makes$", why)
    if m:
        jdk = "이 JDK" if m.group("j") == "this JDK" else f"JDK(버전 {m.group('j')[4:]})"
        how = ""
        if m.group("how"):
            changed = [x.group(1) for x in re.finditer(rf"another version of ({_NORM_CS})", m.group("how"))]
            skipped = [x.group(1) for x in re.finditer(rf"({_NORM_CS}) skipped", m.group("how"))]
            bits = ([f"다른 버전으로 실행한 플러그인: {', '.join(changed)}"] if changed else []) + \
                   ([f"건너뛴 플러그인: {', '.join(skipped)}"] if skipped else [])
            how = f"({'; '.join(bits)})" if bits else ""
        more = f" 외 {m.group('more')}개" if m.group("more") else ""
        names = f"({m.group('l')}{more})" if m.group("l") else ""
        return (f"올린 프로젝트의 빌드가 {jdk}에서 실행되지 않아 여기서 다시 빌드했습니다{how}. 그 빌드가 다른 빌드 "
                f"단계에서 웹 애플리케이션에 넣은 파일 {m.group('n')}개를 지웠습니다{names}. 그래서 이 원래 산출물은 "
                "프로젝트의 빌드가 만드는 산출물이 아닙니다")
    parts: list[str] = []
    for piece in why.split("; "):
        m = re.match(r"^the rebuilt artifacts lack (?P<n>\d+) entry\(ies\) the original held \((?P<l>.+)\)$", piece)
        if m:
            parts.append(f"다시 만든 산출물에 원래 있던 항목 {m.group('n')}개가 없습니다({_norm_list_ko(m.group('l'))})")
            continue
        # 첫 목록이 크기 상한 때문에 읽지 못한 항목. normalize.py _proof_why의 문구와 같이 바꾼다
        m = re.match(r"^the original artifacts held (?P<n>\d+) entry\(ies\) sbmig could not read within its size limits "
                     r"\((?P<l>.+)\), so it could not tell which upload file each came from and did not move them$",
                     piece)
        if m:
            parts.append(f"원래 산출물의 항목 {m.group('n')}개는 크기 상한 때문에 읽지 못해서({_norm_list_ko(m.group('l'))}) "
                         "어느 올린 파일에서 왔는지 알 수 없었고, 그래서 옮기지 않았습니다")
            continue
        m = re.match(r"^(?P<n>\d+) class\(es\) came out different from the original build \((?P<l>.+)\)$", piece)
        if m:
            parts.append(f"클래스 {m.group('n')}개가 원래 빌드와 다르게 만들어졌습니다({_norm_list_ko(m.group('l'))})")
            continue
        m = re.match(r"^(?P<n>\d+) file\(s\) have other content than in the original artifacts \((?P<l>.+)\)$", piece)
        if m:
            parts.append(f"파일 {m.group('n')}개의 내용이 원래 산출물과 다릅니다({_norm_list_ko(m.group('l'))})")
            continue
        m = re.match(r"^(?P<n>\d+) file\(s\) sbmig did not move have other content in the two builds \((?P<l>.+)\): "
                     r"the usual causes are a build-time value \(a timestamp, a build number\) or a property only the "
                     r"removed settings defined, and the module is left as it is$", piece)
        if m:
            parts.append(f"sbmig가 옮기지 않은 파일 {m.group('n')}개의 내용이 두 빌드에서 다릅니다({_norm_list_ko(m.group('l'))}). "
                         "빌드할 때 값이 정해지는 항목(빌드 시각, 빌드 번호)이나 지운 설정에만 있던 속성이 흔한 원인입니다")
            continue
        m = re.match(r"^the module's own folders hold (?P<n>\d+) file\(s\) the original build did not package "
                     r"\((?P<l>.+)\): remove them or wire them into the build and run again$", piece)
        if m:
            parts.append(f"모듈 폴더에 원래 빌드가 묶지 않던 파일 {m.group('n')}개가 있습니다({_norm_list_ko(m.group('l'))}). "
                         "이 파일을 지우거나 빌드에 연결한 뒤 다시 실행해 주세요")
            continue
        m = re.match(r"^the as-is artifact could not be rebuilt from the new layout: (?P<d>.+)$", piece)
        if m:
            d = m.group("d")
            g = re.match(r"^the build stopped in (?P<p>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```))$", d)
            ko = {"its artifacts could not be read": "산출물을 읽지 못했습니다",
                  "no time was left for the build": "빌드할 시간이 남지 않았습니다",
                  "the build failed": "빌드가 실패했습니다",
                  "the build did not produce it": "빌드가 산출물을 만들지 않았습니다"}.get(d)
            if g:
                ko = f"빌드가 {g.group('p')} 실행에서 멈췄습니다"
            parts.append(f"옮긴 구조로 원래 산출물을 다시 만들지 못했습니다({ko or d})")
            continue
        if piece == "the build without the EAR was tried too":
            parts.append("EAR를 만드는 실행을 pom에서 빼고 한 번 더 빌드한 결과입니다")
            continue
        if piece == "no time was left to rebuild the as-is artifact":
            parts.append("원래 산출물을 다시 만들 시간이 남지 않았습니다")
            continue
        if piece == "the run was interrupted":
            parts.append("실행이 중단되었습니다")
            continue
        m = re.match(r"^two modules build from folders outside themselves \((?P<l>.+)\); one module at a time is "
                     r"normalised$", piece)
        if m:
            parts.append(f"모듈 밖 폴더를 쓰는 모듈이 둘 이상입니다({m.group('l')}). 한 번에 한 모듈만 옮깁니다")
            continue
        m = re.match(r"^(?P<s>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) declares package (?P<p>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)), but the artifact holds its class at "
                     r"(?P<c>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```))$", piece)
        if m:
            parts.append(f"{m.group('s')} 파일의 package 선언({m.group('p')})과 산출물 안 클래스 위치({m.group('c')})가 "
                         "맞지 않습니다")
            continue
        m = re.match(r"^the class (?P<c>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) matches several source files and not exactly one of them is under a "
                     r"source folder the module's original build compiles: (?P<l>.+)$", piece)
        if m:
            parts.append(f"클래스 {m.group('c')}의 원래 소스로 볼 파일이 여럿이고, 모듈의 원래 빌드가 컴파일하는 소스 폴더 "
                         f"아래에 있는 파일이 하나로 정해지지 않습니다({_norm_list_ko(m.group('l'))})")
            continue
        m = re.match(r"^the removed execution (?P<e>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) sets the compiler setting (?P<n>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) to (?P<a>(?:`[^`]*`|``(?:[^`]|`(?!`))+``|```.+?```)), "
                     r"the compiler plugin's own configuration sets (?P<b>(?:`[^`]*`|``(?:[^`]|`(?!`))+``|```.+?```))"
                     r"(?:, and the compiler execution\(s\) (?P<stay>.+) stay and compile with that value)?$", piece)
        if m:
            stay = (f" 남는 컴파일 실행({_norm_list_ko(m.group('stay'))})이 플러그인 설정의 값으로 컴파일하므로 그 값을 "
                    "바꿀 수 없습니다" if m.group("stay") else "")
            parts.append(f"지울 실행 {m.group('e')}의 컴파일러 설정 {m.group('n')} 값({m.group('a')})이 컴파일러 플러그인 "
                         f"설정의 값({m.group('b')})과 다릅니다.{stay}" if stay else
                         f"지울 실행 {m.group('e')}의 컴파일러 설정 {m.group('n')} 값({m.group('a')})이 컴파일러 플러그인 "
                         f"설정의 값({m.group('b')})과 다릅니다")
            continue
        m = re.match(r"^(?P<s>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) is a symbolic link$", piece)
        if m:
            parts.append(f"{m.group('s')} 파일은 심볼릭 링크입니다")
            continue
        m = re.match(r"^(?P<a>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) and (?P<b>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) differ only in letter case$", piece)
        if m:
            parts.append(f"옮길 경로 두 곳({m.group('a')}, {m.group('b')})은 대소문자만 다릅니다")
            continue
        m = re.match(r"^(?P<s>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) is a module descriptor \(`module-info\.java`\)$", piece)
        if m:
            parts.append(f"{m.group('s')} 파일은 모듈 선언(`module-info.java`)입니다")
            continue
        m = re.match(r"^the class (?P<c>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) comes from (?P<s>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)), which is not a \.java source$", piece)
        if m:
            parts.append(f"클래스 {m.group('c')}의 원래 파일({m.group('s')})은 java 소스가 아닙니다")
            continue
        m = re.match(r"^(?P<s>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) is also packaged by (?P<m>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```))$", piece)
        if m:
            parts.append(f"{m.group('s')} 파일은 {m.group('m')} 모듈의 산출물에도 들어갑니다")
            continue
        m = re.match(r"^(?P<p>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) would still reach outside the module \((?P<w>.+)\)$", piece)
        if m:
            parts.append(f"설정을 지워도 {m.group('p')} 파일이 모듈 밖을 가리킵니다({m.group('w')})")
            continue
        # 지울 실행이 다른 모듈이 묶는 폴더에 무엇을 넣는지 이름을 댈 수 없는 경우. normalize.py edit_pom의 문구와 같이 바꾼다
        m = re.match(r"^the removed (?P<label>.+?) writes into (?P<f>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)), which the build of "
                     r"(?P<m>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) packages, with a task whose files sbmig cannot name "
                     r"\((?P<t>.+)\), so it is not removed$", piece)
        if m:
            parts.append(f"지울 실행 {_norm_label_ko(m.group('label'))}에는 {m.group('m')} 모듈의 빌드가 산출물로 묶는 "
                         f"폴더({m.group('f')})에 쓰면서 어떤 파일을 넣는지 sbmig가 이름을 댈 수 없는 작업이 있습니다"
                         f"({norm_task_ko(m.group('t'))}). 그래서 이 실행을 지우지 않았습니다")
            continue
        m = re.match(r"^the removed (?P<label>.+?) has a task that writes to a path sbmig cannot resolve \((?P<t>.+)\) "
                     r"while another module packages a folder of this module, so it is not removed$", piece)
        if m:
            parts.append(f"다른 모듈이 이 모듈 안의 폴더를 산출물로 묶는데, 지울 실행 {_norm_label_ko(m.group('label'))}에는 "
                         f"sbmig가 풀지 못한 경로에 쓰는 작업이 있습니다({norm_task_ko(m.group('t'))}). 그래서 이 실행을 "
                         "지우지 않았습니다")
            continue
        parts.append(piece)
    return ". ".join(parts)


def _norm_undone_ko(m: re.Match[str]) -> str:
    """모듈 밖 폴더의 파일을 옮겨 봤지만 되돌리고 올린 구조로 이관했다는 인수인계 줄을 한국어로 바꾼다."""
    return (f"{m.group('m')} 모듈은 모듈 밖 폴더의 파일로 산출물을 만듭니다. 그 파일들을 모듈로 옮겨 보았지만 모두 "
            f"되돌렸습니다. {_norm_why_ko(m.group('why'))}. 이관은 올린 구조 그대로 진행했습니다.")


def _norm_stop_ko(m: re.Match[str]) -> str:
    """모듈 밖 폴더의 파일을 모듈 안으로 옮기지 못해 실행을 멈춘 사유를 한국어로 바꾼다."""
    return (f"{m.group('m')} 모듈은 모듈 밖 폴더의 파일로 산출물을 만드는데, 그 파일을 모듈 안으로 옮기지 못해 이관을 "
            f"진행하지 않았습니다: {_norm_why_ko(m.group('why'))}.")


def _norm_differs_ko(m: re.Match[str]) -> str:
    """파일을 모듈 안으로 옮긴 채로 두었지만 다시 만든 산출물이 원래와 다르다는 인수인계 줄을 한국어로 바꾼다."""
    return (f"{m.group('m')}의 파일을 모듈 안으로 옮겼습니다. 옮긴 뒤 원래 방식으로 다시 만든 산출물이 처음 것과 다릅니다: "
            f"{_norm_why_ko(m.group('why'))}. 결과에 이 파일들이 맞게 들어 있는지 확인해 주세요.")


def _norm_refused_ko(m: re.Match[str]) -> str:
    """모듈 밖 폴더의 파일을 옮기지 않기로 했다는 인수인계 줄을 이유와 함께 한국어로 바꾼다."""
    who = f"{m.group('m')} 모듈은" if m.group("m") else "한 모듈이"
    return (f"{who} 모듈 밖 폴더의 파일로 산출물을 만듭니다. 그 파일들은 옮기지 않았습니다. "
            f"{_norm_why_ko(m.group('why'))}.")


def _javax_jar_ko(m: re.Match[str]) -> str:
    """Jakarta를 지원하지 않는 jar가 남은 오류와 이어졌다는 줄을 한국어로 바꾼다. 오류 위치는 ``N번째 줄``로 적는다."""
    at = ""
    if m.group("at"):
        at = re.sub(r"(`[^`]*`) line (\d+)", r"\1 \2번째 줄", m.group("at"))
        at = "(" + re.sub(r", \+(\d+) more$", r" 외 \1곳", at) + ")"
    end = {"the final build failed because of it": f" 최종 빌드가 실패했습니다{at}.",
           "some errors of the final build come from it": f", 최종 빌드에 이 jar 때문에 생긴 오류가 있습니다{at}.",
           "errors left in this run come from it": f", 이 jar 때문에 생긴 오류가 남아 있습니다{at}.",
           "errors left in this run may come from it": f", 남은 오류의 원인일 수 있습니다{at}."}[m.group("what")]
    return (f"`{m.group('jar')}` 파일은 Jakarta를 지원하지 않습니다. 이 jar의 클래스가 예전 {m.group('api')} API로 컴파일되어 "
            f"있어{end} jar를 제공한 곳에 Jakarta 지원 버전을 요청해 교체해 주세요.")


def _javax_loaded_ko(m: re.Match[str]) -> str:
    """오류와 이어지지는 않았지만 예전 javax API를 쓰는 jar의 줄을 한국어로 바꾼다."""
    use = "이 API를 쓰는 기능은"
    if m.group("traced"):
        use = "이번 빌드 오류와 연결된 것은 찾지 못했지만, 이 API를 쓰는 기능은"
    return (f"`{m.group('jar')}` 파일은 예전 {m.group('api')} API를 사용합니다. {use} Jakarta 환경에서 동작하지 "
            "않을 수 있습니다. Jakarta 지원 버전이 있는지 확인해 주세요.")


PATTERNS: dict[str, list[tuple[re.Pattern[str], Union[str, Callable[[re.Match[str]], str]]]]] = {"ko": [
    (re.compile(p), t) for p, t in (
    # Jakarta를 지원하지 않는 프로젝트 안의 jar(sbmig.report.handover.javax_jar_lines)
    (r"^jar `(?P<jar>[^`]+)` does not support Jakarta: its classes are compiled against the old (?P<api>`[^`]+`(?:, `[^`]+`)*) "
     r"API and (?P<what>the final build failed because of it|some errors of the final build come from it|errors left in this "
     r"run (?:may )?come from it)(?: \((?P<at>.+)\))? — ask the provider of the jar for a version that supports Jakarta and "
     r"replace it$", _javax_jar_ko),
    (r"^jar `(?P<jar>[^`]+)` uses the old (?P<api>`[^`]+`(?:, `[^`]+`)*) API: (?P<traced>no error of this build was traced to "
     r"it, but )?the features that use this API may not work on Jakarta — check whether a version that supports Jakarta "
     r"exists$", _javax_loaded_ko),
    # 접수나 조치 시작 단계에서 실행이 중단된 사유. 웹 화면도 저널 abort의 reason을 이 표로 번역한다
    (r"^vulnerability remediation not started \(not ready\): (?P<m>.+)$",
     r"취약점 조치를 시작하지 못했습니다. 실행 환경이 갖춰지지 않았습니다: \g<m>"),
    (r"^Gradle build detected \(build\.gradle / settings\.gradle\) and no pom\.xml: only Maven projects are supported "
     r"\(convert the build to Maven first\)$",
     r"Gradle 빌드 파일(build.gradle / settings.gradle)만 있고 pom.xml은 없습니다. Maven 프로젝트만 받습니다. Maven으로 "
     r"변환한 뒤 다시 신청해 주세요."),
    (r"^no pom\.xml found \(no supported build tool\): only Maven projects are supported — .*$",
     r"pom.xml이 없어 지원하는 빌드 도구를 찾지 못했습니다. Maven 프로젝트만 받습니다."),
    (r"^'(?P<mvn>[^']*)' is not runnable \(install Maven or set build\.mvn\)$",
     r"Maven(\g<mvn>)을 실행할 수 없습니다. Maven을 설치하거나 build.mvn을 설정해 주세요."),
    (r"^'(?P<mvn>[^']*)' cannot start: (?P<p>.+) — set build\.java_home \(or JAVA_HOME\) to a JDK (?P<v>\d+) home$",
     r"Maven(\g<mvn>)이 시작되지 않습니다(\g<p>). build.java_home(또는 JAVA_HOME)을 JDK \g<v> 경로로 설정해 주세요."),
    (r"^Maven runs on Java (?P<ver>\S+) \((?P<where>.+)\), not Java (?P<want>\d+): set build\.java_home \(or JAVA_HOME\) "
     r"to a JDK \d+ home and rerun$",
     r"Maven이 Java \g<ver>에서 실행됩니다(\g<where>). Java \g<want> 버전이 필요합니다. build.java_home(또는 JAVA_HOME)을 "
     r"JDK \g<want> 경로로 설정한 뒤 다시 실행해 주세요."),
    (r"^Maven settings file not found: (?P<p>.+) \(build\.settings_file\) — put the settings\.xml there and rerun$",
     r"Maven settings.xml을 찾지 못했습니다(\g<p>). 이 경로에 settings.xml을 넣은 뒤 다시 실행해 주세요."),
    (r"^Maven settings file is empty: (?P<p>.+) \(build\.settings_file\) — copy the settings\.xml there and rerun$",
     r"Maven settings.xml이 비어 있습니다(\g<p>). 이 경로에 settings.xml 내용을 넣은 뒤 다시 실행해 주세요."),
    (r"^build\.setup_command failed \(rc=(?P<rc>-?\d+)\): ?(?P<t>.*)$",
     r"실행 준비 명령(build.setup_command)이 실패했습니다(rc=\g<rc>). \g<t>"),
    (r"^stopped by user \(stop\.request\) — the final `mvn clean package` did not run$",
     r"사용자 요청으로 멈췄습니다. 최종 빌드(mvn clean package)는 실행하지 않았습니다."),
    (r"^stopped by user \(stop\.request\) — the fix loop was left early; the last build shows the tree as it was left$",
     r"사용자 요청으로 멈췄습니다. 오류 수정을 중간에 그만두었고, 마지막 빌드 결과가 지금 프로젝트의 상태입니다."),
    (r"^stopped by user \(web UI\) — the final `mvn clean package` did not run$",
     r"화면에서 멈춤을 요청해 멈췄습니다. 최종 빌드(mvn clean package)는 실행하지 않았습니다."),
    # 올린 ZIP이 풀기 한도를 넘어 접수하지 않은 경우(intake.max_unpacked_mb / max_entry_mb / max_compression_ratio)
    (r"^ZIP refused: it unpacks to (?P<n>[\d.,]+) MiB, over the limit of (?P<m>[\d.,]+) MiB \(intake\.max_unpacked_mb\) — "
     r"nothing was unpacked$",
     r"올린 ZIP을 풀면 \g<n> MiB가 되어 한도(\g<m> MiB)를 넘습니다. 접수하지 않았습니다."),
    (r"^ZIP refused: the entry (?P<e>.+) unpacks to (?P<n>[\d.,]+) MiB, over the limit of (?P<m>[\d.,]+) MiB "
     r"\(intake\.max_entry_mb\) — nothing was unpacked$",
     r"올린 ZIP 안의 파일 하나가 풀면 \g<n> MiB가 되어 한도(\g<m> MiB)를 넘습니다(\g<e>). 접수하지 않았습니다."),
    (r"^ZIP refused: the entry (?P<e>.+) is compressed (?P<r>[\d.,]+):1, over the limit of (?P<m>[\d.,]+):1 "
     r"\(intake\.max_compression_ratio\) — nothing was unpacked$",
     r"올린 ZIP 안의 파일 하나가 \g<r>배로 압축되어 있어 한도(\g<m>배)를 넘습니다(\g<e>). 접수하지 않았습니다."),
    (r"^ZIP refused while unpacking: the entry (?P<e>.+) wrote more than (?P<m>[\d.,]+) MiB \(intake\.max_entry_mb\) — the "
     r"ZIP's directory understates its sizes$",
     r"올린 ZIP을 푸는 중에 파일 하나가 한도(\g<m> MiB)를 넘어 멈췄습니다(\g<e>). ZIP에 적힌 크기가 실제와 다릅니다."),
    (r"^ZIP refused while unpacking: more than (?P<m>[\d.,]+) MiB written \(intake\.max_unpacked_mb\) — the ZIP's "
     r"directory understates its sizes$",
     r"올린 ZIP을 푸는 중에 전체 크기가 한도(\g<m> MiB)를 넘어 멈췄습니다. ZIP에 적힌 크기가 실제와 다릅니다."),
    (r"^ZIP refused while unpacking: the entry (?P<e>.+) expanded more than (?P<m>[\d.,]+):1 "
     r"\(intake\.max_compression_ratio\) — the ZIP's directory understates its sizes$",
     r"올린 ZIP을 푸는 중에 파일 하나가 한도(\g<m>배)보다 크게 풀려 멈췄습니다(\g<e>). ZIP에 적힌 크기가 실제와 다릅니다."),
    (r"^build tool '(?P<t>[^']+)' is not supported \(Maven only\)$",
     r"지원하지 않는 빌드 도구입니다(\g<t>). Maven 프로젝트만 받습니다."),
    (r"^no pom\.xml found in the project$", r"프로젝트에서 pom.xml을 찾지 못했습니다. Maven 프로젝트만 받습니다."),
    (r"^no pom\.xml at the project root and none was generated: (?P<why>.+) — Maven cannot build a directory without a "
     r"pom and the restructure needs a root pom; add a root pom\.xml listing the modules to build together, or run sbmig "
     r"on each application's directory$",
     lambda m: ("프로젝트 루트에 pom.xml이 없고 sbmig가 만들지도 못했습니다. " + _no_root_why_ko(m.group("why")) + ". Maven은 "
                "pom이 없는 폴더를 빌드할 수 없고 구조 재구성에도 루트 pom이 필요합니다. 함께 빌드할 모듈을 나열한 루트 "
                "pom.xml을 추가하거나, 애플리케이션 폴더마다 sbmig를 따로 실행해 주세요.")),
    (r"^ADF project — conversion is not possible \(ADF 프로젝트라 변환이 불가능합니다; intake\.adf_policy: (?P<p>\w+)\)$",
     r"ADF 프로젝트라 변환이 불가능합니다(intake.adf_policy: \g<p>)."),
    # 사내 부모 pom을 받지 못해 수정 루프가 멈춘 사유(sbmig/loop/fixloop.py _parent_abort)
    (r"^Maven cannot resolve the parent (?P<c>\S+), which is the configured version \((?P<spec>[\w.]+) = (?P<t>\S+)\) — "
     r"the repository does not serve it \(settings: (?P<s>[^)]+)\); fix the repository / settings, or the version in "
     r"[\w.]+, and rerun$",
     r"설정한 부모 pom(\g<c>)을 저장소에서 받지 못했습니다(settings: \g<s>). \g<spec>에 설정된 버전(\g<t>)입니다. 저장소나 "
     r"settings, 또는 \g<spec>의 버전을 고친 뒤 다시 실행해 주세요."),
    (r"^Maven cannot resolve the as-is parent (?P<c>\S+); the configured version is (?P<t>\S+) \((?P<spec>[\w.]+)\) — the "
     r"run stops because openrewrite\.unresolvable_asis_parent is abort \(settings: (?P<s>[^)]+)\); set it to align to "
     r"use the configured version instead$",
     r"변경 전 부모 pom(\g<c>)을 저장소에서 받지 못했습니다(settings: \g<s>). 설정된 버전은 \g<t>(\g<spec>)입니다. "
     r"openrewrite.unresolvable_asis_parent: abort 설정에 따라 실행을 멈췄습니다. 설정된 버전으로 진행하려면 이 값을 "
     r"align으로 바꿔 주세요."),
    (r"^the company parent (?P<p>\S+) declares the build extension (?P<c>\S+), which Maven cannot download from the "
     r"repository \(settings: (?P<s>[^)]+)\) — every Maven call fails before any goal; make Nexus serve its pom, jar, "
     r"parent poms and dependencies \(or drop the extension from the parent: a deploy transport is not needed for "
     r"packaging\) and rerun$",
     r"사내 부모 pom(\g<p>)이 선언한 빌드 확장(\g<c>)을 Maven이 저장소에서 받지 못했습니다(settings: \g<s>). 이 상태에서는 "
     r"모든 Maven 실행이 시작부터 실패합니다. Nexus가 이 확장의 pom, jar, 부모 pom, 의존성을 제공하도록 하거나 부모 "
     r"pom에서 확장을 뺀 뒤(패키징에는 배포용 전송 확장이 필요 없습니다) 다시 실행해 주세요."),
    # 레시피 뒤에 sbmig가 직접 고친 pom 항목(오류 목록의 메시지, Orchestrator._pom_verify_entries)
    (r"^scope restored: provided \(as-is\): (?P<k>\S+) \(was (?P<o>\S+)\)$",
     r"scope를 변경 전과 같은 provided로 되돌렸습니다(\g<k>, 레시피 뒤에는 \g<o>)"),
    (r"^source encoding written: (?:(?P<p>\S+): )?project\.build\.sourceEncoding=(?P<v>[^\s(]+)(?: \(.*\))?$",
     r"소스 인코딩을 pom에 기록했습니다(project.build.sourceEncoding=\g<v>)"),
    # 변환 전에 sbmig가 맞춘 pom의 문자 인코딩(오류 목록 항목, sbmig.restructure.pom_charset.PomCharsetFix.note)
    (r"^pom encoding corrected: " + _POM_CHARSET,
     lambda m: f"pom의 글자 인코딩을 바로잡았습니다({_pom_charset_ko(m)})"),
    # 변환 전에 pom의 문자 인코딩을 맞췄다는 인수인계 줄(sbmig.restructure.pom_charset.handover_line)
    (r"^pom encodings corrected before the automatic conversion: (?P<r>.+?) — each pom's XML declaration named another "
     r"encoding than the one its Korean text was saved in, which OpenRewrite cannot read; the Korean text itself is "
     r"unchanged$",
     lambda m: ("자동 변환 전에 pom 파일의 글자 인코딩을 바로잡았습니다. "
                + "; ".join(_pom_charset_item_ko(x) for x in re.findall(r"`[^`]+` \([^()]+\)", m.group("r")))
                + ". 이 파일들은 XML 선언에 적힌 인코딩과 한글이 실제로 저장된 인코딩이 달라 OpenRewrite가 읽지 못합니다. "
                "한글 내용은 바뀌지 않았습니다.")),
    # 자동 변환이 실패했는데 실행을 이어 간 경우의 첫 인수인계 줄(sbmig.rewrite.failure.rewrite_failed_followup)
    # 실행 방식을 여럿 시도했으면 원인 뒤에 그 목록이 붙는다(Orchestrator.rewrite_tried_clause)
    (r"^the automatic conversion \(OpenRewrite\) failed — recipe sets not applied: (?P<sets>.+?); reason: (?P<why>.+?)"
     r"(?:; tried: (?P<tried>[^;—]+?))? "
     r"— the files were not converted and the build ran on the unconverted tree; fix the cause and run the migration "
     r"again$",
     lambda m: (f"자동 변환(OpenRewrite)이 실패해 다음 변환을 적용하지 못했습니다: {m.group('sets')}. 원인: {m.group('why')}. "
                + _rewrite_tried_ko(m.group("tried"))
                + "파일은 변환되지 않았고, 빌드는 변환하지 않은 상태로 실행했습니다. 원인을 해결한 뒤 마이그레이션을 다시 "
                "실행해 주세요.")),
    # 테스트를 컴파일하지 않은 실행의 후속 조치(Orchestrator, build.skip_test_compile)
    (r"^test sources were neither compiled nor run \(build\.skip_test_compile: true\): the owning team compiles and "
     r"fixes the tests \(`mvn test-compile`\) before relying on CI$",
     r"테스트 소스는 컴파일도 실행도 하지 않았습니다(build.skip_test_compile: true). CI에 맡기기 전에 담당 팀이 테스트를 "
     r"컴파일하고 고쳐 주세요(`mvn test-compile`)."),
    # 사내 프레임워크 프로젝트의 차단 표 조치 문구. 영어 문장을 바꾸면 함께 바꾼다
    # (sbmig/loop/fixloop.py의 _framework_parent_abort, framework_owner_suggestion)
    (r"^parent `(?P<c>[^`]+)` is not resolvable with settings `(?P<s>[^`]+)`: this is a framework project "
     r"\((?P<fw>.+?)\) and keeps its own parent — .*nothing in the project can replace it$",
     r"부모 pom을 저장소에서 받지 못했습니다(`\g<c>`, settings `\g<s>`). 사내 프레임워크 프로젝트(\g<fw>)는 부모 pom을 "
     r"바꾸지 않으므로 저장소가 이 pom을 제공해야 합니다. 저장소에 올리거나 settings 또는 미러 설정을 고친 뒤 다시 실행해 "
     r"주세요. 프로젝트 안에서 대신할 방법은 없습니다."),
    # 업그레이드를 적용한 뒤의 같은 조치 문구(sbmig/loop/fixloop.py의 _framework_parent_abort)
    (r"^parent `(?P<c>[^`]+)` is not resolvable with settings `(?P<s>[^`]+)`: this is an upgraded framework project "
     r"\((?P<fw>.+?)\) and keeps the parent the upgrade left — .*nothing in the project can replace it$",
     r"부모 pom을 저장소에서 받지 못했습니다(`\g<c>`, settings `\g<s>`). 프레임워크를 업그레이드한 프로젝트(\g<fw>)는 "
     r"업그레이드가 정한 부모 pom을 바꾸지 않으므로 저장소가 이 pom을 제공해야 합니다. 저장소에 올리거나 settings 또는 미러 "
     r"설정을 고친 뒤 다시 실행해 주세요. 프로젝트 안에서 대신할 방법은 없습니다."),
    (r"^`(?P<f>[^`]+)` is the in-house framework artifact of this project and is still compiled against javax\.\*"
     r"(?: \(it still takes `(?P<api>[^`]+)`\))?: it cannot be fixed in the project — the owner of the framework "
     r"artifact `[^`]+` must provide a jakarta build of it \(sbmig keeps the framework version as it is\)$",
     lambda m: ("이 프로젝트의 사내 프레임워크 아티팩트가 아직 javax 기준으로 빌드되어 있습니다(`" + m.group("f") + "`"
                + (", 필요한 javax API `" + m.group("api") + "`" if m.group("api") else "") + "). "
                + FRAMEWORK_OWNER_KO)),
    (r"^(?:`(?P<api>[^`]+)`|a javax-era library) comes through the framework artifact `(?P<f>[^`]+)` "
     r"\((?P<path>[^()]*)\): it cannot be fixed in the project — the owner of the framework artifact `[^`]+` must "
     r"provide a jakarta build of it \(sbmig keeps the framework version as it is\)$",
     lambda m: ("javax 기준 " + ("API" if m.group("api") else "라이브러리") + "가 사내 프레임워크 아티팩트의 의존성으로 "
                + "포함되어 있습니다(" + ("`" + m.group("api") + "`, " if m.group("api") else "") + "프레임워크 `"
                + m.group("f") + "`, 경로 "
                + " > ".join(x.strip() for x in m.group("path").split("→")) + "). " + FRAMEWORK_OWNER_KO)),
    # 사내 프레임워크 프로젝트의 부모 pom을 저장소에서 받지 못한 경우. 부모 pom을 바꾸지 않는 프로젝트라 실행을 멈춘다
    (r"^Maven cannot resolve the parent (?:pom )?(?P<p>.+?)[;.] .*\bframework project keeps its (?:own )?parent\b.*$",
     r"부모 pom을 저장소에서 받지 못했습니다(\g<p>). 프레임워크 프로젝트는 부모 pom을 바꾸지 않으므로 저장소에서 받을 수 "
     r"있어야 합니다."),
    # 업그레이드를 적용한 뒤의 같은 사유(sbmig.analyze.framework.reduced_parent_reason). 부모 pom은 업그레이드가 정한 것이다
    (r"^Maven cannot resolve the parent pom (?P<p>.+?); an upgraded framework project keeps the parent pom the upgrade "
     r"left \(the Spring Boot parent it set, or the project's own parent it kept\), so the repository must serve it "
     r"\(settings: [^)]*\)\. Make the repository serve it and rerun$",
     r"부모 pom을 저장소에서 받지 못했습니다(\g<p>). 프레임워크를 업그레이드한 프로젝트는 업그레이드가 정한 부모 pom(새로 "
     r"지정한 Spring Boot 부모 또는 그대로 둔 프로젝트의 부모)을 바꾸지 않으므로 저장소에서 받을 수 있어야 합니다."),
    # 사내 규정 전환을 쓸 수 없거나 전환이 실패해서 멈춘 경우(sbmig/loop/orchestrator.py _intake_convert)
    (r"^framework conversion is not available: convert\.enabled is false — .*$",
     r"사내 규정 전환이 꺼져 있습니다(convert.enabled). 다른 처리 방법으로 다시 신청하거나 설정을 켜 주세요."),
    (r"^framework conversion is not available: the framework has no name \(.*$",
     r"사내 규정 전환에 쓸 프레임워크 이름이 없습니다. framework.name이나 framework.artifacts를 설정해 주세요."),
    (r"^framework conversion is not available: the project has no root pom to take the package from and "
     r"convert\.package_root is not set — .*$",
     r"패키지 이름을 가져올 pom.xml을 프로젝트에서 찾지 못했고 convert.package_root도 설정되어 있지 않습니다. "
     r"convert.package_root를 설정해 주세요."),
    (r"^framework conversion is not available: no version for (?P<k>\S+) \(.*$",
     r"\g<k>의 버전을 저장소에서 찾지 못했습니다. convert.versions에 버전을 지정해 주세요."),
    (r"^framework conversion is not available: the conversion rules could not be loaded \((?P<e>.+)\) — .*$",
     r"사내 규정 전환 규칙을 읽지 못했습니다(\g<e>). knowledge/fwconvert/rules.yml과 convert.rules를 확인해 주세요."),
    # 사내 규정 전환의 인수인계 줄 두 개(sbmig/loop/convert.py SKIPPED_LINE, duplicate_followup)
    (r"^framework conversion found nothing to convert \(no service XML and no SQL file of the framework\): the project "
     r"was left as uploaded and migrated as with the way 'reduced'$",
     r"사내 규정 전환은 하지 않았습니다. 이 프로젝트에는 사내 프레임워크의 서비스 XML도 SQL 파일도 없어서, 올린 그대로 두고 "
     r"JDK 21, Jakarta만 적용하는 방법과 같이 처리했습니다."),
    # 서비스 XML과 SQL 파일이 없는 프로젝트를 전환한 실행의 인수인계 줄(sbmig/loop/convert.py FORCED_LINE)
    (r"^framework conversion: the project has no service XML and no SQL file of the framework, so nothing was "
     r"generated from service definitions: the result holds the project's own classes, libraries, bean settings and "
     r"pages as they were carried over$",
     r"이 프로젝트에는 사내 프레임워크의 서비스 XML도 SQL 파일도 없어서 서비스 정의로 만든 코드는 없습니다. 프로젝트의 "
     r"클래스, 라이브러리, Bean 설정, 화면 파일을 옮겨 Spring Boot 프로젝트로 만들었습니다."),
    # 전환을 직접 고른 실행이 전환하지 않고 넘어간 경우의 첫 인수인계 줄(sbmig/loop/convert.py chosen_skipped_line)
    (r"^framework conversion was chosen for this run but was not done \((?P<why>.+)\): the project was left as "
     r"uploaded and migrated as with the way 'reduced'$",
     lambda m: ("사내 규정으로 전환을 선택했지만 전환하지 않았습니다. " + _chosen_why_ko(m.group("why"))
                + " 올린 그대로 두고 JDK 21, Jakarta만 적용하는 방법과 같이 처리했습니다.")),
    # 전환한 프로젝트에 프레임워크를 가져오는 라이브러리가 남은 경우(sbmig/loop/convert.py still_reached_followup)
    (r"^framework conversion: the generated project still reaches the in-house framework: (?P<items>.+) — the run "
     r"stayed a full migration(; the owners must replace or upgrade the named library with a version that does "
     r"not depend on the framework)?(; the owners must take the framework out of the named place)?$",
     _still_reached_ko),
    # 전환한 프로젝트에 이름만 프레임워크 파일 같은 파일이 있던 경우(Orchestrator._intake_convert)
    (r"^framework conversion: (?P<n>\d+) files look like framework files by name, but none could be read as one; "
     r"nothing was generated from them$",
     r"이름으로는 프레임워크 파일로 보이는 파일이 \g<n>개 있었지만 하나도 프레임워크 파일로 읽지 못해, 그 파일에서는 "
     r"아무것도 만들지 않았습니다."),
    # 전환이 자리를 짐작해 다룬 파일(ConvertResult.skipped). 한국어 안내서의 「위치를 짐작해 옮긴 파일」에 쓴다
    (r"^(?P<f>.+?): (?P<n>\d+) Java source\(s\) outside the Maven source folders were treated as the project's "
     r"sources$",
     r"\g<f>: Maven 소스 폴더 밖에 있는 Java 소스 \g<n>개도 프로젝트의 소스로 다뤘습니다."),
    (r"^(?P<f>.+?): taken for (?P<l>.+) by its path; no classpath or web folder of the tree holds it$",
     r"\g<f>: 설정이 가리키는 \g<l> 파일이 클래스패스나 웹 폴더에 없어서, 경로 끝이 같은 이 파일을 그 파일로 보고 "
     r"옮겼습니다."),
    # 웹 루트 밖의 정적 파일을 정적 파일 폴더 맨 위에 둔 경우(sbmig/fwconvert/pipeline.py)
    (r"^(?P<f>.+?): lands at the top of the static folder; no resource handler serves it$",
     r"\g<f>: 웹 루트 밖에 있는 정적 파일이라 폴더 구조 없이 정적 파일 폴더 맨 위에 두었습니다. 이 파일을 내려주는 주소는 "
     r"아직 없습니다."),
    # 백업 폴더로 보이는 곳의 web.xml을 읽지 않은 경우(sbmig/fwconvert/ctxcarry.py)
    (r"^(?P<f>.+?): a web\.xml outside WEB-INF in a backup-like folder, not read$",
     r"\g<f>: 백업 폴더로 보이는 곳에 있는 web.xml 파일이라 읽지 않았습니다. WEB-INF 밖에 있는 다른 web.xml 파일을 "
     r"읽었습니다."),
    # 모듈을 통째로 복사해 둔 폴더를 읽지 않은 경우(sbmig/fwconvert/pipeline.py STRAY_LINE)
    (r"^(?P<f>.+?): a copy of a module of this project \(its pom has the same coordinates\), not read$",
     r"\g<f>: 이 프로젝트의 모듈을 복사해 둔 폴더라 읽지 않았습니다. 폴더 안의 pom.xml 좌표가 원래 모듈과 같습니다."),
    # 프레임워크 jar를 찾지 못해 그 안의 패키지를 읽지 못한 경우(sbmig/fwconvert/owncarry.py)
    (r"^framework library: (?P<k>\S+): no jar found under its artifact name or coordinates(?: \(no version to look "
     r"it up by\))?$",
     lambda m: ("프레임워크 라이브러리(" + m.group("k") + "): 아티팩트 이름이나 좌표로 jar 파일을 찾지 못했습니다."
                + (" 버전이 적혀 있지 않아 찾을 수 없었습니다." if m.group(0).endswith("(no version to look it up by)")
                   else ""))),
    # 이름은 프레임워크 같은데 jar로 확인하지 못해 그대로 옮긴 라이브러리(sbmig/fwconvert/owncarry.py)
    (r"^framework library: (?P<k>\S+): looks like the framework, not confirmed \((?P<why>.+)\); carried as it is$",
     lambda m: ("라이브러리(" + m.group("k") + "): 이름이 사내 프레임워크와 비슷하지만 " + _unconfirmed_family_ko(m.group("why"))
                + " 프레임워크의 옛 빌드인지 확인하지 못했습니다. 결과 프로젝트에 그대로 넣었습니다.")),
    (r"^framework conversion: duplicate request mappings in the generated controllers \((?P<n>\d+)\): two handlers "
     r"answer the same address and the application does not start until the owners keep one of them — (?P<tail>.+)$",
     lambda m: ("사내 규정 전환으로 만든 컨트롤러에 여러 메서드가 함께 받는 주소가 " + m.group("n") + "건 있습니다. "
                "메서드를 하나만 남기기 전에는 애플리케이션이 시작하지 않으니, 담당 팀에서 남길 메서드를 정해 주세요. "
                + _duplicates_ko(m.group("tail")))),
    (r"^framework conversion: the generated project has no web\.xml; (?P<n>\d+) declarations of the source web\.xml "
     r"\((?P<kinds>[^()]*)\) are not in the result and were not carried over: the build passes without them and the "
     r"difference shows only when the application runs \(see \"web\.xml declarations not carried\"\)$",
     lambda m: ("원본 프로젝트의 web.xml에 선언된 설정 " + m.group("n") + "건(" + _webxml_kinds_ko(m.group("kinds"))
                + ")이 결과 프로젝트에는 없습니다. 빌드는 이 설정 없이도 통과하므로 차이는 애플리케이션을 실행할 때에만 "
                "드러납니다. 위 사내 규정 전환 안내의 「옮기지 않은 web.xml 설정」에서 종류별 목록을 확인해 주세요.")),
    # 사내 규정 전환이 원본 코드를 옮긴 결과의 인계 줄 두 개(sbmig.fwconvert.carry.carried_line, left_line)
    (r"^own code carried over: (?P<c>\d+) classes, (?P<l>\d+) libraries, (?P<f>\d+) bean definition files with "
     r"(?P<b>\d+) beans, (?P<p>\d+) properties files \(module (?P<m>.+)\)$",
     r"원본 프로젝트가 직접 만든 코드와 설정을 결과 프로젝트의 모듈(`\g<m>`)에 옮겼습니다. 클래스 \g<c>개, 라이브러리 \g<l>개, "
     r"Bean 설정 파일 \g<f>개(Bean \g<b>개), properties 파일 \g<p>개입니다. 애플리케이션은 시작해 보지 않았습니다. 위 "
     r"사내 규정 전환 안내에서 옮긴 내용과 시작할 때 확인할 것을 봐 주세요."),
    (r"^own code not carried over: (?P<n>\d+) items \((?P<kinds>[^()]*)\); the conversion section lists them$",
     lambda m: ("원본 프로젝트가 직접 만든 코드와 설정 가운데 결과 프로젝트에 옮기지 않은 것이 " + m.group("n") + "건"
                + (f"({_carry_kinds_ko(m.group('kinds'))})" if m.group("kinds").strip() else "")
                + " 있습니다. 위 사내 규정 전환 안내에서 이유별 목록을 확인해 주세요.")),
    # 빌드가 성공한 뒤 프레임워크를 쓰던 클래스를 LLM이 옮겨 쓴 결과의 인계 줄 두 개(반영함, 되돌리지 못함)
    (r"^framework conversion: (?P<n>\d+) class\(es\) that used the framework were rewritten by the LLM and "
     r"(?:(?P<k>\d+) more were )?brought into (?P<mod>.+); the application was not started: check each class listed under "
     r"\"Classes rewritten from the framework\"$",
     lambda m: ("옛 프레임워크를 쓰던 클래스 " + m.group("n") + "개를 LLM이 프레임워크 없이 다시 작성해 결과 프로젝트의 "
                f"모듈(`{m.group('mod')}`)에 넣었습니다. "
                + (f"그 덕분에 옮길 수 있게 된 클래스 {m.group('k')}개도 함께 넣었습니다. "
                   if m.group("k") not in (None, "0") else "")
                + "애플리케이션은 시작해 보지 않았습니다. 위 사내 규정 전환 안내의 「프레임워크를 쓰던 클래스를 옮겨 쓴 "
                "결과」에서 클래스마다 동작을 확인해 주세요.")),
    (r"^framework conversion: the tree could not be put back to commit (?P<sha>[0-9a-f]+) after the LLM rewrite of the "
     r"framework classes was rolled back; no build confirmed the delivered tree: compare it with that commit$",
     r"옛 프레임워크를 쓰던 클래스를 LLM이 다시 작성한 내용을 되돌렸지만, 프로젝트를 다시 작성하기 전 상태(커밋 \g<sha>)로 "
     r"되돌리지 못했습니다. 그래서 결과는 어느 빌드로도 확인되지 않았습니다. 결과를 쓰기 전에 그 커밋과 비교해 주세요."),
    (r"^framework conversion: the record of the LLM rewrite of the framework classes is incomplete \(it could not be "
     r"written in full\); the rewritten classes are in commit (?P<sha>[0-9a-f]+): check them against that commit$",
     r"결과 프로젝트에는 옛 프레임워크를 쓰던 클래스를 LLM이 다시 작성한 클래스가 들어 있지만, 그 기록을 다 남기지 "
     r"못했습니다. 그래서 이 보고서의 다시 작성한 클래스 목록에는 빠진 것이 있을 수 있습니다. 다시 작성한 클래스는 모두 "
     r"커밋 \g<sha>에 있으니, 그 커밋의 파일을 확인해 주세요."),
    (r"^framework conversion failed: (?P<e>.+) — the project was left as uploaded$",
     r"사내 규정 전환 중 오류가 나서 멈췄습니다(\g<e>). 프로젝트는 올린 그대로입니다."),
    (r"^framework conversion failed: (?P<e>.+) — the project was put back as uploaded$",
     r"사내 규정 전환 중 오류가 나서 멈췄습니다(\g<e>). 바꾸던 프로젝트는 올린 상태로 모두 되돌렸습니다."),
    (r"^framework conversion failed: (?P<e>.+) — the as-is files could not all be put back; what is missing is in "
     r"(?P<d>.+?) \((?P<n>[^()]*)\)$",
     r"사내 규정 전환 중 오류가 나서 멈췄습니다(\g<e>). 올린 파일을 모두 되돌리지 못했습니다. 빠진 파일(\g<n>)은 "
     r"\g<d>에 있습니다."),
    (r"^framework conversion failed: (?P<e>.+) — the as-is files were put back, but not everything was cleaned up "
     r"\((?P<d>.*)\)$",
     r"사내 규정 전환 중 오류가 나서 멈췄습니다(\g<e>). 올린 파일은 모두 되돌렸지만 정리하지 못한 것이 있습니다: "
     r"\g<d>"),
    # XML 빈 정의를 LLM이 Java 설정 클래스로 옮긴 단계의 인계 줄(sbmig/loop/beanjava_step.py, 계약 9a)
    (r"^Spring XML bean definitions were rewritten as Java configuration by the LLM \((?P<n>\d+) definition\(s\) in "
     r"(?P<m>\d+) class\(es\)\); the build passed and the application was not started: start it and check these "
     r"classes: (?P<items>[^;]+); also moved by rule, without the LLM: (?P<elements>[a-z\- 0-9,]+) \(classes: "
     r"(?:none needed|(?P<made>[^()]*))\); check at start: (?P<checks>.+)$", _bean_rule_ko),
    (r"^Spring XML elements were moved to Java configuration by rule, without the LLM: (?P<elements>[a-z\- 0-9,]+) "
     r"\(classes: (?:none needed|(?P<made>[^()]*))\); the build passed and the application was not started: start it and check: "
     r"(?P<checks>.+)$", _bean_rule_ko),
    (r"^Spring XML bean definitions were rewritten as Java configuration by the LLM \((?P<n>\d+) definition\(s\) in "
     r"(?P<m>\d+) class\(es\)\); the build passed and the application was not started: start it and check these "
     r"classes: (?P<items>.+)$", _bean_java_ko),
    (r"^bean definitions as Java configuration: the tree could not be put back to commit (?P<sha>[0-9a-f]+|\?) "
     r"(?:after the step was taken back|when the step tried to take its changes back); no build confirmed the "
     r"delivered tree: compare it with that commit$",
     lambda m: ("XML 빈 설정을 Java 설정으로 옮겼다가 되돌리려 했지만, 옮기기 전 상태로 되돌리지 못했습니다. 넘겨드린 "
                "결과에 옮긴 내용 일부가 남아 있을 수 있고, 어느 빌드로도 확인되지 않았습니다. "
                + (f"옮기기 전의 프로젝트는 커밋 {m.group('sha')}에 있으니, 결과를 쓰기 전에 그 커밋과 비교해 주세요."
                   if m.group("sha") != "?" else "결과를 쓰기 전에 빌드해 확인해 주세요."))),
    # 프레임워크 업그레이드를 쓸 수 없거나 실패해서 멈춘 경우와 올릴 것이 없던 경우(sbmig/loop/upgrade.py, _intake_upgrade)
    (r"^framework upgrade is not available: upgrade\.enabled is false — .*$",
     r"프레임워크 업그레이드가 꺼져 있습니다(upgrade.enabled). 다른 처리 방법으로 다시 신청하거나 설정을 켜 주세요."),
    (r"^framework upgrade is not available: the framework has no name \(.*$",
     r"프레임워크 업그레이드에 쓸 프레임워크 이름이 없습니다. framework.name이나 framework.artifacts를 설정해 주세요."),
    (r"^framework upgrade is not available: the upgrade rules could not be loaded \((?P<e>.+)\) — .*$",
     r"프레임워크 업그레이드 규칙을 읽지 못했습니다(\g<e>). knowledge/fwupgrade/rules.yml과 upgrade.rules를 확인해 "
     r"주세요."),
    (r"^framework upgrade is not available: no release of (?P<k>\S+) was found in the repository set and "
     r"upgrade\.version is empty — .*$",
     r"저장소에서 \g<k>의 릴리스를 찾지 못했고 upgrade.version도 비어 있습니다. upgrade.version에 프레임워크의 첫 "
     r"Spring Boot 버전을 지정해 주세요."),
    (r"^framework upgrade is not available: (?P<k>\S+) (?P<v>\S+) \((?P<w>upgrade\.version|the newest release in the "
     r"repository set)\) is below upgrade\.min_version (?P<m>\S+) — the project declares the framework as (?P=k); .*$",
     lambda m: ("프로젝트가 프레임워크를 `" + m.group("k") + "` 이름으로 선언하고 있고, 올릴 버전으로 찾은 값은 " + m.group("v")
                + "("
                + ("upgrade.version에 지정한 값" if m.group("w") == "upgrade.version" else "저장소의 최신 릴리스")
                + ")입니다. Spring Boot를 지원하는 첫 버전(upgrade.min_version " + m.group("m") + ")보다 낮아 올릴 수 "
                "없습니다. 프레임워크가 다른 groupId로 배포된다면 upgrade.group_id에 그 groupId를 지정해 주세요. 아니면 `"
                + m.group("k") + "` " + m.group("m") + " 이상을 저장소에 배포하거나 upgrade.version, upgrade.min_version을 "
                "맞춰 주세요.")),
    (r"^framework upgrade is not available: (?P<k>\S+) (?P<v>\S+) \((?P<w>upgrade\.version|the newest release in the "
     r"repository set)\) is below upgrade\.min_version (?P<m>\S+) — .*$",
     lambda m: ("올릴 버전 " + m.group("v") + "("
                + ("upgrade.version에 지정한 값" if m.group("w") == "upgrade.version" else "저장소의 최신 릴리스")
                + ")이 upgrade.min_version " + m.group("m") + "보다 낮습니다(" + m.group("k") + "). " + m.group("k")
                + " " + m.group("m") + " 이상을 저장소에 배포하거나 upgrade.version, upgrade.min_version을 맞춰 주세요.")),
    (r"^framework upgrade is not available: (?P<k>\S+) has no release (?P<v>\S+) in the repository set or the local "
     r"repository — .*$",
     r"\g<k> \g<v> 릴리스가 저장소에도 로컬 저장소에도 없습니다. 이 버전을 저장소에 배포하거나 upgrade.version을 저장소에 "
     r"있는 버전으로 지정해 주세요."),
    (r"^framework upgrade is not available: upgrade\.min_version is empty — .*$",
     r"프레임워크 업그레이드에 쓸 첫 Spring Boot 버전이 설정되어 있지 않습니다(upgrade.min_version). upgrade.min_version에 "
     r"Spring Boot를 지원하는 첫 프레임워크 버전을 지정해 주세요."),
    (r"^framework upgrade is not available: (?P<w>.+)$",
     r"프레임워크 업그레이드를 진행할 수 없어 멈췄습니다(\g<w>)."),
    (r"^framework upgrade failed: the planned changes edit (?P<p>\S+) (?P<n>\d+) times(?: \(\+(?P<k>\d+) more\))? — "
     r"(?P<tail>.+)$",
     lambda m: ("업그레이드 계획이 한 파일을 " + m.group("n") + "번 고치게 되어 업그레이드하지 않고 멈췄습니다(" + m.group("p")
                + ")." + _more_ko(m.group("k")) + " " + _UPGRADE_TAIL_KO.get(m.group("tail"), m.group("tail")))),
    (r"^framework upgrade failed: the planned changes write (?P<p>\S+) and remove it at the same time"
     r"(?: \(\+(?P<k>\d+) more\))? — (?P<tail>.+)$",
     lambda m: ("업그레이드 계획이 한 파일을 쓰면서 지우게 되어 업그레이드하지 않고 멈췄습니다(" + m.group("p") + ")."
                + _more_ko(m.group("k")) + " " + _UPGRADE_TAIL_KO.get(m.group("tail"), m.group("tail")))),
    (r"^framework upgrade failed: the generated (?P<f>\S+) would import classpath:(?P<loc>\S+), which does not exist "
     r"after the upgrade(?: \(\+(?P<k>\d+) more\))? — (?P<tail>.+)$",
     lambda m: ("새로 만들 파일(" + m.group("f") + ")이 업그레이드 뒤에 없는 파일(classpath:" + m.group("loc")
                + ")을 불러오게 되어 업그레이드하지 않고 멈췄습니다." + _more_ko(m.group("k")) + " "
                + _UPGRADE_TAIL_KO.get(m.group("tail"), m.group("tail")))),
    (r"^framework upgrade failed: the dispatcher file (?P<p>\S+) could not be read \((?P<why>[^)]*)\); its addresses "
     r"cannot be kept, so the framework was not upgraded(?:[;:,] [^—]*)? — (?P<tail>.+)$",
     lambda m: ("dispatcher 설정 파일을 읽지 못해(" + m.group("p") + ", " + _upgrade_reason_ko(m.group("why"))
                + ") 그 주소를 그대로 지킬 수 없으므로 프레임워크를 업그레이드하지 않고 멈췄습니다. "
                + _UPGRADE_TAIL_KO.get(m.group("tail"), m.group("tail")) + " " + _FIX_XML_KO)),
    # 읽지 못한 web.xml 때문에 멈춘 경우(sbmig/fwupgrade/pipeline.py)
    (r"^framework upgrade failed: (?P<p>\S+): web\.xml could not be read \((?P<why>[^)]*)\); the web module was not "
     r"upgraded(?:[;:,] [^—]*)? — (?P<tail>.+)$",
     lambda m: ("web.xml을 읽지 못해(" + m.group("p") + ", " + _upgrade_reason_ko(m.group("why"))
                + ") 프레임워크를 업그레이드하지 않고 멈췄습니다. "
                + _UPGRADE_TAIL_KO.get(m.group("tail"), m.group("tail")) + " " + _FIX_XML_KO)),
    # 무시 규칙에 가려진 기존 파일 때문에 쓰기 전에 멈춘 경우(sbmig/loop/upgrade.py hidden_reason)
    (r"^framework upgrade failed: the upgrade would change existing files that the project's git ignore rules hide "
     r"and the as-is snapshot does not hold, so a later roll-back could not restore them: (?P<why>.+?); take these "
     r"paths out of the ignore rules[^—]* — the project was left as the recipes left it$",
     lambda m: "프레임워크 업그레이드는 파일을 쓰기 전에 멈췄습니다. 업그레이드가 고쳐야 할 기존 파일이 프로젝트의 git 무시 "
               "규칙(.gitignore, .git/info/exclude)에 가려져 있어, 나중에 되돌릴 때 그 파일을 원래대로 돌려놓을 수 "
               f"없습니다({_hidden_what_ko(m.group('why'))}). 이 경로를 .gitignore 등 무시 규칙에서 빼고 다시 올려 주세요. "
               "프로젝트는 자동 변환(OpenRewrite)을 마친 상태 그대로입니다."),
    (r"^framework upgrade failed: (?P<e>.+) — the project was left as uploaded$",
     r"프레임워크 업그레이드 중 오류가 나서 멈췄습니다(\g<e>). 프로젝트는 업로드한 그대로입니다."),
    (r"^framework upgrade failed: (?P<e>.+) — the project was put back as uploaded$",
     r"프레임워크 업그레이드 중 오류가 나서 멈췄습니다(\g<e>). 바꾸던 파일은 업로드한 상태로 모두 되돌렸습니다."),
    (r"^framework upgrade failed: (?P<e>.+) — the project was left as the recipes left it$",
     r"프레임워크 업그레이드 중 오류가 나서 멈췄습니다(\g<e>). 프로젝트는 자동 변환(OpenRewrite)을 마친 상태 그대로입니다."),
    (r"^framework upgrade failed: (?P<e>.+) — the project was put back as the recipes left it$",
     r"프레임워크 업그레이드 중 오류가 나서 멈췄습니다(\g<e>). 바꾸던 파일은 자동 변환(OpenRewrite)을 마친 상태로 모두 "
     r"되돌렸습니다."),
    (r"^framework upgrade failed: (?P<e>.+) — (?:the as-is files|the files) could not all be put back; the copies are "
     r"in (?P<d>.+?) \((?P<n>[^()]*)\)$",
     r"프레임워크 업그레이드 중 오류가 나서 멈췄습니다(\g<e>). 바꾸던 파일을 모두 되돌리지 못했습니다. 되돌리지 못한 "
     r"파일(\g<n>)의 복사본은 \g<d>에 있습니다."),
    # 단계에서 건너뛴 줄의 지금 모양. 끝에 이번 실행이 적용한 레시피를 쓴다(sbmig/loop/upgrade.py recipes_tail)
    (r"^framework upgrade has nothing to change for the framework's Spring Boot line, so the framework keeps its "
     r"version and nothing is restructured(?P<tail>; this run applied the recipes .+|; no recipes ran in this run, so "
     r"nothing was converted)?$",
     lambda m: ("프레임워크 업그레이드는 하지 않았습니다. Spring Boot를 지원하는 프레임워크 버전에 맞춰 바꿀 파일이 없어서 "
                "프레임워크 버전은 그대로 두었고 구조도 바꾸지 않았습니다." + _recipes_tail_ko(m.group("tail")))),
    (r"^framework upgrade is not applied: the JDK 21 / Jakarta recipes did not run on the project, and the "
     r"framework's Spring Boot line needs the project's sources on jakarta, so the framework keeps its version and "
     r"nothing is restructured(?P<tail>; this run applied the recipes .+|; no recipes ran in this run, so nothing "
     r"was converted)?$",
     lambda m: ("프레임워크 업그레이드는 하지 않았습니다. 자동 변환(OpenRewrite)의 JDK 21, Jakarta 레시피가 프로젝트에 "
                "적용되지 않았는데, Spring Boot를 지원하는 프레임워크 버전은 소스가 jakarta로 바뀌어 있어야 합니다. 그래서 "
                "프레임워크 버전은 그대로 두었고 구조도 바꾸지 않았습니다." + _recipes_tail_ko(m.group("tail")))),
    # 위 두 줄의 모듈 밖 폴더 정리를 한 실행의 모양(sbmig/loop/upgrade.py NOTHING_CHANGED). 구조를 바꾸지 않았다고 쓰지 않는다
    (r"^framework upgrade has nothing to change for the framework's Spring Boot line, so the framework keeps its "
     r"version and the upgrade changed no file(?P<tail>; this run applied the recipes .+|; no recipes ran in this run, "
     r"so nothing was converted)?$",
     lambda m: ("프레임워크 업그레이드는 하지 않았습니다. Spring Boot를 지원하는 프레임워크 버전에 맞춰 바꿀 파일이 없어서 "
                "프레임워크 버전은 그대로 두었고 업그레이드로 바꾼 파일은 없습니다." + _recipes_tail_ko(m.group("tail")))),
    (r"^framework upgrade is not applied: the JDK 21 / Jakarta recipes did not run on the project, and the "
     r"framework's Spring Boot line needs the project's sources on jakarta, so the framework keeps its version and "
     r"the upgrade changed no file(?P<tail>; this run applied the recipes .+|; no recipes ran in this run, so nothing "
     r"was converted)?$",
     lambda m: ("프레임워크 업그레이드는 하지 않았습니다. 자동 변환(OpenRewrite)의 JDK 21, Jakarta 레시피가 프로젝트에 "
                "적용되지 않았는데, Spring Boot를 지원하는 프레임워크 버전은 소스가 jakarta로 바뀌어 있어야 합니다. 그래서 "
                "프레임워크 버전은 그대로 두었고 업그레이드로 바꾼 파일은 없습니다." + _recipes_tail_ko(m.group("tail")))),
    # 루트 pom이 없어 업그레이드하지 않은 실행의 예전 줄(저장된 보고서)
    (r"^framework upgrade could not look at the project: it has no root pom\.xml, so sbmig cannot tell whether it "
     r"uses the framework; the project was migrated as an ordinary project$",
     r"프레임워크 업그레이드는 하지 않았습니다. 루트 pom.xml이 없어 프로젝트가 프레임워크를 쓰는지 알 수 없었습니다. 그래서 "
     r"이 실행은 일반 프로젝트로 처리했습니다."),
    # 업그레이드를 하지 않은 실행의 인수인계 줄(sbmig/loop/upgrade.py SKIP_REASONS). 이 실행이 어떤 방법으로 진행하는지를 쓴다.
    # 앞의 모양은 지금 엔진의 줄이고, 뒤의 모양은 저장된 보고서의 예전 줄이다
    (r"^(?:framework upgrade has nothing to upgrade: the project is already on the framework's Spring Boot line and "
     r"in Spring Boot style, so the framework keeps its version; this run is handled the way 'reduced' \(JDK 21 and Jakarta only\)|framework upgrade found nothing to upgrade "
     r"\(the project is already on the framework's Spring Boot line(?: and in Spring Boot style)?\): the project was "
     r"left as uploaded and migrated as with the way 'reduced')$",
     r"프레임워크 업그레이드는 하지 않았습니다. 이 프로젝트는 이미 Spring Boot를 지원하는 프레임워크 버전을 쓰고 있어서 "
     r"프레임워크 버전을 바꾸지 않습니다. 그래서 JDK 21, Jakarta만 적용하는 방법으로 진행하는 실행입니다."),
    (r"^(?:framework upgrade has nothing to change for the framework's Spring Boot line, so the project is not "
     r"upgraded; this run is handled the way 'reduced' \(JDK 21 and Jakarta only\)|framework upgrade found nothing to change for the framework's Spring Boot line: the project "
     r"was left as the recipes made it and migrated as with the way 'reduced')$",
     r"프레임워크 업그레이드는 하지 않았습니다. Spring Boot를 지원하는 프레임워크 버전에 맞춰 바꿀 파일이 없어서 "
     r"프로젝트는 업그레이드하지 않습니다. 그래서 JDK 21, Jakarta만 적용하는 방법으로 진행하는 실행입니다."),
    (r"^framework upgrade (?:is|was) not applied: the project has no root pom\.xml, so sbmig (?:cannot|could not) find "
     r"the framework's declaration to raise; (?:this run is handled the way 'reduced' \(JDK 21 and Jakarta only\)|the run was done the way 'reduced' \(JDK 21 and Jakarta "
     r"only\))$",
     r"프레임워크 업그레이드는 하지 않았습니다. 루트 pom.xml이 없어 올릴 프레임워크 선언을 찾지 못했습니다. 그래서 JDK 21, Jakarta만 적용하는 방법으로 진행하는 실행입니다."),
    (r"^framework upgrade (?:is|was) not applied: no pom of the project declares the framework \(the analysis found "
     r"it another way: a bundled jar, a parent pom outside the project or a transitive dependency\), so there is no "
     r"framework version to raise; (?:this run is handled the way 'reduced' \(JDK 21 and Jakarta only\)|the run was done the way 'reduced' \(JDK 21 and Jakarta only\))$",
     r"프레임워크 업그레이드는 하지 않았습니다. 프로젝트의 어느 pom도 프레임워크를 선언하지 않아(포함된 jar, 프로젝트 밖의 "
     r"부모 pom, 다른 라이브러리의 의존성으로 들어 있습니다) 올릴 프레임워크 버전이 없습니다. 그래서 JDK 21, Jakarta만 적용하는 방법으로 진행하는 실행입니다."),
    (r"^framework upgrade (?:is|was) not applied: the JDK 21 / Jakarta recipes did not run on the project, and the "
     r"framework's Spring Boot line needs the project's sources on jakarta(?:, so the framework keeps its version; "
     r"this run is handled the way 'reduced' \(JDK 21 and Jakarta only\)|; the framework keeps its version and the run was done the way 'reduced'(?: \(JDK 21 and Jakarta "
     r"only\))?)$",
     r"프레임워크 업그레이드는 하지 않았습니다. JDK 21과 Jakarta 레시피가 프로젝트에 적용되지 않았는데, Spring Boot를 "
     r"지원하는 프레임워크 버전은 소스가 jakarta로 바뀌어 있어야 합니다. 그래서 프레임워크 버전은 그대로 두고 JDK 21, "
     r"Jakarta만 적용하는 방법으로 진행하는 실행입니다."),
    # web.xml에서 자동으로 옮기지 못한 설정(sbmig/restructure/webxml_registrations.py plan_registrations의 후속 문장)
    (r"^session-timeout (?P<n>\d+) min \(web\.xml\) is written as server\.servlet\.session\.timeout, which applies "
     r"when the WAR runs with java -jar \(embedded Tomcat\); deployed to an external Tomcat instead, set it in that "
     r"Tomcat's conf/web\.xml <session-config> \(default 30\)$",
     r"web.xml의 세션 시간 \g<n>분은 server.servlet.session.timeout으로 옮겼습니다. 이 값은 WAR를 java -jar로 실행할 "
     r"때(내장 Tomcat)만 적용되니, 외부 Tomcat에 배포한다면 그 Tomcat의 conf/web.xml <session-config>에도 설정해 "
     r"주세요(기본 30분)."),
    (r"^web\.xml welcome-file-list \((?P<w>.+)\): Spring Boot serves a static index\.html only; for a JSP welcome page "
     r"add a view controller / redirect for /$",
     r"web.xml의 시작 페이지 목록(\g<w>)은 옮기지 않았습니다. Spring Boot는 정적 index.html만 시작 페이지로 보여 주니, "
     r"JSP 시작 페이지가 필요하면 / 주소에 view controller나 redirect를 추가해 주세요."),
    (r"^web\.xml mime-mapping \((?P<m>.+)\) is not applied by Spring Boot: add a "
     r"WebServerFactoryCustomizer<ConfigurableServletWebServerFactory> that adds them to MimeMappings \(java -jar, "
     r"embedded Tomcat\); an external Tomcat deployment reads them from its conf/web\.xml$",
     r"web.xml의 MIME 매핑(\g<m>)은 Spring Boot가 적용하지 않습니다. java -jar(내장 Tomcat)로 실행한다면 MimeMappings에 "
     r"추가하는 WebServerFactoryCustomizer<ConfigurableServletWebServerFactory>를 만들어 주세요. 외부 Tomcat은 "
     r"conf/web.xml에서 읽습니다."),
    (r"^web\.xml (?P<b>.+) are not applied by Spring Boot: re-create them with Spring Security \(SecurityFilterChain\) "
     r"or the container's configuration$",
     r"web.xml의 보안 설정(\g<b>)은 Spring Boot가 적용하지 않습니다. Spring Security(SecurityFilterChain)나 컨테이너 "
     r"설정으로 다시 만들어 주세요."),
    # 이름은 프레임워크 파일 같은데 하나도 읽지 못해 전환하지 않은 경우(sbmig/loop/convert.py unreadable_line)
    (r"^framework conversion found (?P<n>\d+) files that look like framework files by name, but none could be read as "
     r"one: the project was handled without the conversion, as with the way 'reduced'$",
     r"이름으로는 프레임워크 파일로 보이는 파일이 \g<n>개 있었지만 하나도 프레임워크 파일로 읽지 못했습니다. 그래서 "
     r"사내 규정 전환 없이 JDK 21, Jakarta만 적용했습니다."),
    (r"^framework conversion is not available: the root pom cannot be read \((?P<e>[^)]*)\) and convert\.package_root "
     r"is not set — .*$",
     r"루트 pom.xml을 읽지 못했고(\g<e>) convert.package_root도 설정되어 있지 않습니다. pom을 고치거나 "
     r"convert.package_root를 설정해 주세요."),
    (r"^framework conversion is not available: the root pom has no groupId and convert\.package_root is not set — .*$",
     r"루트 pom.xml에 groupId가 없고 convert.package_root도 설정되어 있지 않습니다. groupId를 넣거나 "
     r"convert.package_root를 설정해 주세요."),
    (r"^framework conversion is not available: the root pom's groupId '(?P<g>.*)' cannot be used as a package and "
     r"convert\.package_root is not set — .*$",
     r"루트 pom.xml의 groupId(\g<g>)는 자바 패키지 이름으로 쓸 수 없고 convert.package_root도 설정되어 있지 않습니다. "
     r"convert.package_root를 설정해 주세요."),
    (r"^framework conversion is not available: the root pom has no artifactId and convert\.package_root is not set — "
     r".*$",
     r"루트 pom.xml에 artifactId가 없고 convert.package_root도 설정되어 있지 않습니다. artifactId를 넣거나 "
     r"convert.package_root를 설정해 주세요."),
    (r"^framework conversion is not available: the root pom's artifactId '(?P<a>.*)' cannot be used as a project name "
     r"and convert\.package_root is not set — .*$",
     r"루트 pom.xml의 artifactId(\g<a>)는 프로젝트 이름으로 쓸 수 없고 convert.package_root도 설정되어 있지 않습니다. "
     r"convert.package_root를 설정해 주세요."),
    # 루트 pom이 없는 프로젝트에서 최상위 pom으로 이름을 가져오지 못한 경우(sbmig/loop/convert.py read_names)
    (r"^framework conversion is not available: the project has no root pom and (?P<n>\d+) separate top poms "
     r"\((?P<p>.*?)\); the package cannot be taken from one of them and convert\.package_root is not set — .*$",
     r"루트 pom.xml이 없고 서로 묶이지 않은 최상위 pom이 \g<n>개(\g<p>) 있어서 패키지 이름을 가져올 pom을 정할 수 없고 "
     r"convert.package_root도 설정되어 있지 않습니다. convert.package_root를 설정해 주세요."),
    (r"^framework conversion is not available: the top pom (?P<p>.+?) cannot be read \((?P<e>[^)]*)\) and "
     r"convert\.package_root is not set — .*$",
     r"최상위 pom(\g<p>)을 읽지 못했고(\g<e>) convert.package_root도 설정되어 있지 않습니다. pom을 고치거나 "
     r"convert.package_root를 설정해 주세요."),
    (r"^framework conversion is not available: the top pom (?P<p>.+?) has no groupId and convert\.package_root is not "
     r"set — .*$",
     r"최상위 pom(\g<p>)에 groupId가 없고 convert.package_root도 설정되어 있지 않습니다. groupId를 넣거나 "
     r"convert.package_root를 설정해 주세요."),
    (r"^framework conversion is not available: the top pom (?P<p>.+?) has no artifactId and convert\.package_root is "
     r"not set — .*$",
     r"최상위 pom(\g<p>)에 artifactId가 없고 convert.package_root도 설정되어 있지 않습니다. artifactId를 넣거나 "
     r"convert.package_root를 설정해 주세요."),
    (r"^framework conversion is not available: the top pom (?P<p>.+?)'s groupId '(?P<g>.*)' cannot be used as a "
     r"package and convert\.package_root is not set — .*$",
     r"최상위 pom(\g<p>)의 groupId(\g<g>)는 자바 패키지 이름으로 쓸 수 없고 convert.package_root도 설정되어 있지 "
     r"않습니다. convert.package_root를 설정해 주세요."),
    (r"^framework conversion is not available: the top pom (?P<p>.+?)'s artifactId '(?P<a>.*)' cannot be used as a "
     r"project name and convert\.package_root is not set — .*$",
     r"최상위 pom(\g<p>)의 artifactId(\g<a>)는 프로젝트 이름으로 쓸 수 없고 convert.package_root도 설정되어 있지 "
     r"않습니다. convert.package_root를 설정해 주세요."),
    (r"^internal error: (?P<e>.+)$", r"내부 오류로 멈췄습니다: \g<e>"),
    (r"^missing component: (?P<e>.+)$", r"필요한 구성 요소가 없어 멈췄습니다: \g<e>"),
    (r"^pom\.xml is an EAR \((?P<a>[^,]+), packaging ear\) that packages modules which are not in this directory: "
     r"(?P<n>.+?)\. An EAR holds no code of its own — .*$",
     r"루트 pom.xml이 EAR(\g<a>)이고, EAR이 묶는 모듈(\g<n>)이 이 폴더에 없습니다. EAR에는 코드가 없으니 모든 모듈이 들어 있는 "
     r"상위 폴더로 다시 신청해 주세요."),
    (r"^Ant build\.xml detected and no pom\.xml: the pom synthesis \(sbmig\.analyze\.ant\) is not available in this "
     r"installation \((?P<e>.+)\) — convert the build to Maven first$",
     r"Ant 프로젝트의 pom.xml을 만드는 기능을 이 설치본에서 쓸 수 없습니다(\g<e>). Maven으로 변환한 뒤 신청해 주세요."),
    (r"^pom\.xml could not be synthesized from (?P<f>\S+): (?P<e>.+) \(Ant project rejected: convert the build to Maven "
     r"first\)$",
     r"\g<f>에서 pom.xml을 만들지 못했습니다(\g<e>). Maven으로 변환한 뒤 신청해 주세요."),
    # Ant 프로젝트를 거부할 때(Orchestrator._refuse_ant) 남기는 상세 줄
    (r"^Ant build file (?P<f>\S+) found and no pom\.xml: the Ant → Maven conversion is switched off "
     r"\(intake\.ant_to_maven: false\)$",
     r"Ant 빌드 파일(\g<f>)만 있고 pom.xml은 없습니다. Ant → Maven 변환은 꺼져 있습니다(intake.ant_to_maven: false)."),
    (r"^Ant build file (?P<f>\S+) found and no pom\.xml: the remediation flow builds the project as uploaded and "
     r"needs a Maven project$",
     r"Ant 빌드 파일(\g<f>)만 있고 pom.xml은 없습니다. 취약점 조치는 올린 프로젝트를 그대로 빌드하므로 Maven 프로젝트여야 합니다."),
    # 차단 항목에 붙는 jakarta 빌드 검색 기록과 찾지 못한 소유 클래스. 안의 검색 기록 자체는 그대로 둔다
    # (sbmig.loop.fixloop의 JAKARTA_SEARCH_PREFIX / UNMAPPED_PREFIX)
    ((r"^repository search for a jakarta build of (?P<key>\S+): (?P<rest>.*?) — verified build\(s\): (?P<found>.+)$"),
     r"저장소에서 \g<key> 라이브러리의 jakarta 빌드를 찾았습니다: \g<found> (조회 내역: \g<rest>)"),
    ((r"^repository search for a jakarta build of (?P<key>\S+): (?P<rest>.*?) — none verified$"),
     r"저장소에서 \g<key> 라이브러리의 jakarta 빌드를 찾아봤지만 확인된 빌드가 없습니다(조회 내역: \g<rest>)."),
    ((r"^repository search for a jakarta build of (?P<key>\S+): no repository lookup \(libraries\.lookup off or unreachable\)$"),
     r"\g<key> 라이브러리의 jakarta 빌드는 저장소에서 찾아보지 못했습니다(libraries.lookup이 꺼져 있거나 저장소에 연결할 수 "
     r"없습니다)."),
    ((r"^the library behind (?P<who>.+?) could not be matched to a dependency \(classpath, package tokens, local jars\) — "
      r"run mvn dependency:tree in the module and look the library's jakarta build up in Nexus$"),
     r"\g<who> 클래스가 속한 라이브러리를 의존성에서 찾지 못했습니다(classpath, 패키지 이름, 로컬 jar로 확인). 모듈에서 "
     r"mvn dependency:tree를 실행해 라이브러리를 찾고, Nexus에서 그 라이브러리의 jakarta 빌드를 찾아 주세요."),
    # 차단 항목에 붙는 EOL 권고(fixloop._with_eol_advisory). 제목과 대체 라이브러리는 권고표의 값 그대로다
    (r"^EOL: (?P<t>.+?)(?: — replacement: (?P<r>.+))?$",
     lambda m: "지원 종료(EOL): " + m.group("t") + (f". 대체 라이브러리: {m.group('r')}" if m.group("r") else "")),
    # ADF 프로젝트의 인수인계 첫 줄(중단 또는 계속 정책)과 ADF 흔적 메모
    ((r"^ADF project \(Oracle JDeveloper / ADF\): conversion is not possible — ADF 프로젝트라 변환이 불가능합니다 "
      r"\(evidence: (?P<fams>[^;]+); (?P<e>\d+) entities / (?P<t>\d+) tables, (?P<v>\d+) view objects, "
      r"(?P<a>\d+) application modules, (?P<pd>\d+) page definitions, (?P<f>\d+) task flows, (?P<p>\d+) pages, "
      r"(?P<j>\d+) of (?P<x>\d+) java files on ADF\)$"),
     (r"ADF 프로젝트라 변환이 불가능합니다(근거: \g<fams>; 엔티티 \g<e>개 / 테이블 \g<t>개, 뷰 오브젝트 \g<v>개, 애플리케이션 "
      r"모듈 \g<a>개, pageDef \g<pd>개, 태스크 플로 \g<f>개, 페이지 \g<p>개, java 파일 \g<x>개 중 \g<j>개가 ADF 사용).")),
    ((r"^ADF project \(Oracle JDeveloper / ADF\): conversion is not possible — ADF 프로젝트라 변환이 불가능합니다 "
      r"\(evidence: (?P<fams>[^;]+); (?P<e>\d+) entities / (?P<t>\d+) tables, (?P<v>\d+) view objects, "
      r"(?P<a>\d+) application modules, (?P<pd>\d+) page definitions, (?P<f>\d+) task flows, (?P<p>\d+) pages, "
      r"(?P<j>\d+) of (?P<x>\d+) java files on ADF\) — intake\.adf_policy: continue \(report only, the run goes on; "
      r"not recommended\)$"),
     (r"ADF 프로젝트라 변환이 불가능합니다(근거: \g<fams>; 엔티티 \g<e>개 / 테이블 \g<t>개, 뷰 오브젝트 \g<v>개, 애플리케이션 "
      r"모듈 \g<a>개, pageDef \g<pd>개, 태스크 플로 \g<f>개, 페이지 \g<p>개, java 파일 \g<x>개 중 \g<j>개가 ADF 사용). "
      r"intake.adf_policy: continue 설정에 따라 보고만 하고 실행은 계속했습니다(권장하지 않습니다).")),
    ((r"^ADF traces \(one evidence family only — (?P<fam>\w+): (?P<paths>.*?)\) — the conversion goes on but needs a check: "
      r"ADF 흔적: 변환은 계속하되 확인 필요 \((?P<e>\d+) entities / (?P<t>\d+) tables, (?P<v>\d+) view objects, "
      r"(?P<a>\d+) application modules, (?P<pd>\d+) page definitions, (?P<f>\d+) task flows, (?P<p>\d+) pages, "
      r"(?P<j>\d+) of (?P<x>\d+) java files on ADF\)$"),
     (r"ADF 흔적이 있습니다(근거 한 종류, \g<fam>: \g<paths>). 이 검사에서는 멈추지 않았으니 ADF 프로젝트인지 확인해 주세요(엔티티 \g<e>개 / "
      r"테이블 \g<t>개, 뷰 오브젝트 \g<v>개, 애플리케이션 모듈 \g<a>개, pageDef \g<pd>개, 태스크 플로 \g<f>개, 페이지 \g<p>개, "
      r"java 파일 \g<x>개 중 \g<j>개가 ADF 사용).")),
    # Struts 1 프로젝트의 인수인계 첫 줄(중단 또는 계속 정책)과 Struts 1 흔적 메모
    (r"^Struts 1 project: (?P<shead>not converted|not stopped by this check \(intake\.struts1_policy: continue; not recommended\)) — "
     r"the project's code uses Struts 1, which is built on javax\.servlet only and has no Jakarta release; moving to "
     r"Spring MVC is a rewrite \(evidence: (?P<sfams>[^;]+); " + _STRUTS1_COUNTS + r"\)$", _struts1_project_ko),
    (r"^Struts 1 project: (?P<shead>not converted|not stopped by this check \(intake\.struts1_policy: continue; not recommended\)) — "
     r"web\.xml registers the Struts 1 servlet and the struts-config files it reads map (?P<lk>\d+) actions to it, "
     r"though no code of the project uses Struts 1; Struts 1 is built on javax\.servlet only and has no Jakarta release, so those requests "
     r"cannot work after the migration; moving to Spring MVC is a rewrite \(evidence: (?P<sfams>[^;]+); "
     + _STRUTS1_COUNTS + r"\)$", _struts1_registered_ko),
    # 지원하지 않는 프레임워크 버전의 중단 사유, 인수인계 첫 줄, 판단하지 않았다는 줄(sbmig.analyze.framework_floor)
    (r"^the project uses the (?P<name>.+?) framework (?P<v>\S+) \((?P<where>.*)\); (?P=name) framework projects are "
     r"supported from version (?P<floor>\S+) — raise the framework to (?P=floor) or later and submit again "
     r"\(framework\.min_supported_version\)$", _floor_abort_ko),
    (r"^the project uses (?P<art>[^\s:]+:\S+) (?P<v>\S+) \((?P<where>.*)\), an artifact of the (?P<name>.+?) framework; "
     r"(?P=name) framework projects are supported from version (?P<floor>\S+) — raise the framework to (?P=floor) or "
     r"later and submit again \(framework\.min_supported_version\)$", _floor_named_abort_ko),
    (r"^framework version not supported: (?P<name>.+?) framework below version (?P<floor>\S+) found at: "
     r"(?P<items>.+?)(?: and (?P<more>\d+) more)?$", _floor_refusal_ko),
    (r"^framework version not judged: the (?P<name>.+?) framework version could not be read(?: at: (?P<items>.+?)"
     r"(?: and (?P<more>\d+) more)?)?, so whether it is supported \(version (?P<floor>\S+) or later\) was not "
     r"judged$", _floor_unknown_ko),
    (r"^the project holds a jar of the (?P<name>.+?) framework (?P<v>\S+) that no pom declares \((?P<jar>[^()]*)\); "
     r"(?P=name) framework projects are supported from version (?P<floor>\S+) — replace the jar with version "
     r"(?P=floor) or later, or remove it when it is a leftover, and submit again "
     r"\(framework\.min_supported_version\)$", _floor_jar_abort_ko),
    (r"^Struts 1 traces \(Struts 1 evidence that does not make a Struts 1 project: (?P<sreason>no code of the project "
     r"uses it(?:; only test sources do \((?P<tn>\d+) files\))?|the project's code uses it, but nothing wires or brings "
     r"it); evidence: (?P<sev>.*)\) — the conversion goes on; check whether Struts 1 is still used \(" + _STRUTS1_COUNTS
     + r"\)$", _struts1_traces_ko),
    (r"^Struts 1 check did not finish \(not read: (?P<sunread>.*?)\): the evidence found so far does not make a "
     r"Struts 1 project, and without the unread part there is no Struts 1 verdict, so the run goes on — check whether "
     r"the project uses Struts 1 \(evidence: (?P<sev>.*); " + _STRUTS1_COUNTS + r"\)$", _struts1_incomplete_ko),
    # 빈 reactor와 reactor 밖 소스의 줄(sbmig.analyze.hollow.hollow_followup / outside_followup)
    ((r"^the Maven reactor compiles no sources: (?P<counts>.+?) lie outside its modules \((?P<dirs>.+?)\) and were NOT "
      r"migrated — the as-is build only packaged files produced elsewhere \(unresolved directories: (?P<unres>.+?)\); "
      r"move those sources into the modules' own folders \(or link them in the module poms\) and run again$"),
     (r"Maven reactor가 컴파일하는 소스가 없습니다. 모듈 밖에 있는 소스(\g<counts>; \g<dirs>)는 전환하지 않았습니다. 기존 "
      r"빌드는 다른 곳에서 만든 파일을 묶기만 했습니다(풀지 못한 폴더 변수: \g<unres>). 그 소스를 모듈 폴더로 옮기거나 모듈 "
      r"pom에 연결한 뒤 다시 실행해 주세요.")),
    ((r"^the Maven reactor compiles no sources: (?P<counts>.+?) lie outside its modules \((?P<dirs>.+?)\) and were NOT "
      r"migrated — the as-is build only packaged files produced elsewhere; "
      r"move those sources into the modules' own folders \(or link them in the module poms\) and run again$"),
     (r"Maven reactor가 컴파일하는 소스가 없습니다. 모듈 밖에 있는 소스(\g<counts>; \g<dirs>)는 전환하지 않았습니다. 기존 "
      r"빌드는 다른 곳에서 만든 파일을 묶기만 했습니다. 그 소스를 모듈 폴더로 옮기거나 모듈 pom에 연결한 뒤 다시 실행해 "
      r"주세요.")),
    # 모듈 복사본 pom을 무시했다는 줄. sbmig/loop/orchestrator.py의 stray_pom_followup을 바꾸면 함께 바꾼다
    ((r"^pom copy ignored: `(?P<p>[^`]+)` has the same coordinates as `(?P<q>[^`]+)` \(`(?P<c>[^`]+)`\), lies inside the "
      r"directory of `(?P<q2>[^`]+)` and no pom lists it as a module — treated as a stray copy \(an IDE output / backup "
      r"folder\): not built, not migrated, left where it is; delete it from the source, or give it its own coordinates and "
      r"list it in <modules> if it is a real module$"),
     (r"pom 복사본을 무시했습니다. `\g<p>` 파일은 `\g<q>` 파일과 좌표가 같고(`\g<c>`), `\g<q2>` 폴더 안에 있으며, 어느 pom도 "
      r"모듈로 나열하지 않습니다. IDE 출력이나 백업 폴더에 남은 복사본으로 보고 빌드와 전환에서 제외했으며 파일은 그대로 "
      r"두었습니다. 소스에서 지우거나, 실제 모듈이면 좌표를 따로 정하고 <modules>에 추가해 주세요.")),
    ((r"^pom copy ignored: `(?P<p>[^`]+)` has the same coordinates as `(?P<q>[^`]+)` \(`(?P<c>[^`]+)`\), lies beside the "
      r"module `(?P<q2>[^`]+)` and no pom lists it as a module — treated as a stray copy \(an IDE output / backup "
      r"folder\): not built, not migrated, left where it is; delete it from the source, or give it its own coordinates and "
      r"list it in <modules> if it is a real module$"),
     (r"pom 복사본을 무시했습니다. `\g<p>` 파일은 `\g<q>` 파일과 좌표가 같고(`\g<c>`), 모듈 `\g<q2>` 옆에 있으며, 어느 pom도 "
      r"모듈로 나열하지 않습니다. IDE 출력이나 백업 폴더에 남은 복사본으로 보고 빌드와 전환에서 제외했으며 파일은 그대로 "
      r"두었습니다. 소스에서 지우거나, 실제 모듈이면 좌표를 따로 정하고 <modules>에 추가해 주세요.")),
    # JDK의 tools.jar 선언을 지웠다는 줄. sbmig/analyze/jdk_tools_jar.py의 followup을 바꾸면 함께 바꾼다
    ((r"^the JDK's own `tools\.jar` was declared as a system-scope dependency: (?P<w>.+) — JDK 9 and later have no such "
      r"file, its classes are part of the JDK; the declaration was removed; code that uses classes the JDK no longer has "
      r"shows up as compile errors$"),
     (r"JDK에 들어 있던 `tools.jar` 파일을 system scope 의존성으로 선언한 pom이 있어 그 선언을 지웠습니다: \g<w>. JDK 9부터는 "
      r"이 파일이 없고, 그 안의 클래스는 JDK에 들어 있습니다. JDK에서 없어진 클래스를 쓰는 코드가 있으면 컴파일 오류로 "
      r"나타납니다.")),
    # Maven의 HTTP 차단 미러 안내 줄. sbmig/build/env_errors.py의 http_blocked_followup을 바꾸면 함께 바꾼다
    ((r"^Maven \(3\.8\.1\+\) refuses the HTTP repositor(?:y|ies) (?P<r>.+?) via the blocked mirror `(?P<m>[^`]+)` — not a "
      r"project or sbmig problem\. Fix the Maven settings: \(a\) an https URL, or \(b\) in (?P<s>.+?) \((?P<o>[\w.]+)\) "
      r"exempt (?P<i0>.+?) from mirror `(?P<m2>[^`]+)` \(append `,!<repository id>` to its `<mirrorOf>`\), or add a mirror "
      r"for (?P<i>.+?) \(same URL, "
      r"`<blocked>false</blocked>`\); blocker from (?P<g>.+)$"),
     (r"Maven(3.8.1 이상)이 HTTP 저장소 \g<r> 접근을 차단 미러 `\g<m>`에서 막았습니다. 프로젝트나 sbmig 문제가 아닙니다. "
      r"Maven settings를 다음 중 하나로 고쳐 주세요. (a) 저장소 URL을 https로 바꾸기. (b) \g<s> (\g<o>)에서 차단 미러 "
      r"`\g<m2>`의 `<mirrorOf>` 끝에 `,!<저장소 ID>`를 붙여 \g<i0> 저장소를 제외하거나, \g<i> 저장소용 미러를 추가하기(같은 "
      r"URL, `<blocked>false</blocked>`). 차단 미러를 정의한 파일: \g<g>")),
    # 같은 원인으로 실행을 멈춘 사유(fixloop.http_blocked_abort)와 조치 요약에 쓰는 문장
    ((r"^Maven \(3\.8\.1\+\) refuses the HTTP repositor(?:y|ies) (?P<r>.+?) via the blocked mirror `(?P<m>[^`]+)` — not a "
      r"project or sbmig problem(?P<abort> — run aborted: fix the Maven settings \(see the Handover\))?$"),
     lambda m: ("Maven(3.8.1 이상)이 HTTP 저장소 " + m.group("r") + " 접근을 차단 미러 `" + m.group("m") + "`에서 막았습니다. "
                "프로젝트나 sbmig 문제가 아닙니다."
                + (" Maven settings를 고쳐 주세요(「확인해 주세요」 참고)." if m.group("abort") else ""))),
    # 사내 부모의 기존 버전이 없을 때와 레시피 없이 계속할 때의 줄
    # sbmig/loop/orchestrator.py와 fixloop.py를 바꾸면 함께 바꾼다
    ((r"^as-is parent `(?P<o>[^`]+)` is not in the repository: sbmig set the configured `(?P<t>[^`]+)` \((?P<s>[\w.]+)\) in "
      r"(?P<p>.+?) before the recipes — the recipes ran on the target parent's classpath, not the as-is one \(code that only "
      r"compiled against the old parent was fixed by the build loop\)$"),
     (r"변경 전 부모 pom(`\g<o>`)을 저장소에서 찾지 못해, 레시피를 실행하기 전에 sbmig가 \g<p> 파일에 설정된 부모 "
      r"`\g<t>`(\g<s>)를 적었습니다. 그래서 레시피는 기존 부모가 아니라 새 부모 pom의 클래스패스로 실행했습니다(기존 부모로만 "
      r"컴파일되던 코드는 빌드 오류 수정 단계에서 고쳤습니다).")),
    ((r"^as-is parent `(?P<o>[^`]+)` is not in the repository: sbmig set the configured `(?P<t>[^`]+)` \((?P<s>[\w.]+)\) in "
      r"(?P<p>.+?) \(fix loop, sbmig-parent\)$"),
     (r"변경 전 부모 pom(`\g<o>`)을 저장소에서 찾지 못해 sbmig가 \g<p> 파일에 설정된 부모 `\g<t>`(\g<s>)를 적었습니다"
      r"(빌드 오류 수정 단계, sbmig-parent).")),
    ((r"^OpenRewrite did not run: the as-is parent `(?P<o>[^`]+)` is not in the repository — no recipe changed the code; the "
      r"restructure replaced the parent and the fix loop did the rest \(check the repository / settings if that parent "
      r"should be there\)$"),
     (r"변경 전 부모 pom(`\g<o>`)이 저장소에 없어 OpenRewrite를 실행하지 못했습니다. 레시피로 바뀐 코드는 없고, 구조 "
      r"재구성에서 부모 pom을 바꾼 뒤 나머지는 빌드 오류 수정 단계에서 처리했습니다(그 부모 pom이 저장소에 있어야 한다면 "
      r"저장소와 settings를 확인해 주세요).")),
    # 프로젝트에 포함된 jar를 pom에 추가했다는 줄. 수정 루프가 앞에 ⚠를 붙일 수 있다
    # sbmig/restructure/system_jars.py의 bundled_jar_followup을 바꾸면 함께 바꾼다
    ((r"^(?P<w>⚠ ?)?bundled jar `(?P<n>[^`]+)` \(Maven coordinates unknown — no pom\.properties, not in the jar name table\) "
      r"wired into `(?P<p>[^`]+)` as a system dependency `(?P<c>[^`]+)` — wired by sbmig so the build sees the classes the "
      r"as-is IDE build saw; publish the jar to Nexus \((?P<cmd>`[^`]+`)\) and replace the system dependency with the real "
      r"coordinates$"),
     (r"\g<w>프로젝트에 포함된 jar `\g<n>` 파일을 `\g<p>`에 system 의존성으로 추가했습니다(임시 좌표 `\g<c>`. jar 안에 "
      r"pom.properties가 없고 jar 이름표에도 없어 Maven 좌표를 모릅니다). 기존 IDE 빌드가 쓰던 클래스를 Maven 빌드에서도 "
      r"쓸 수 있도록 sbmig가 추가한 것입니다. jar를 Nexus에 올리고(\g<cmd>) system 의존성을 실제 좌표로 바꿔 주세요.")),
    ((r"^(?P<w>⚠ ?)?bundled jar `(?P<n>[^`]+)` \(Maven coordinates unknown — no pom\.properties; the jar name table has "
      r"the name, but the file name carries another word after the version\) "
      r"wired into `(?P<p>[^`]+)` as a system dependency `(?P<c>[^`]+)` — wired by sbmig so the build sees the classes the "
      r"as-is IDE build saw; publish the jar to Nexus \((?P<cmd>`[^`]+`)\) and replace the system dependency with the real "
      r"coordinates$"),
     (r"\g<w>프로젝트에 포함된 jar `\g<n>` 파일을 `\g<p>`에 system 의존성으로 추가했습니다(임시 좌표 `\g<c>`. jar 안에 "
      r"pom.properties가 없습니다. jar 이름표에 이름은 있지만 파일 이름의 버전 뒤에 다른 말이 붙어 있어 이름표로 좌표를 정하지 "
      r"않았습니다). 기존 IDE 빌드가 쓰던 클래스를 Maven 빌드에서도 쓸 수 있도록 sbmig가 추가한 것입니다. jar를 Nexus에 "
      r"올리고(\g<cmd>) system 의존성을 실제 좌표로 바꿔 주세요.")),
    ((r"^(?P<w>⚠ ?)?bundled jar `(?P<n>[^`]+)` \((?P<src>\w+) coordinates, not in the repository\) "
      r"wired into `(?P<p>[^`]+)` as a system dependency `(?P<c>[^`]+)` — wired by sbmig so the build sees the classes the "
      r"as-is IDE build saw; publish the jar to Nexus \((?P<cmd>`[^`]+`)\) and replace the system dependency with the real "
      r"coordinates$"),
     (r"\g<w>프로젝트에 포함된 jar `\g<n>` 파일을 `\g<p>`에 system 의존성으로 추가했습니다(좌표 `\g<c>`, \g<src>에서 읽은 "
      r"좌표이지만 저장소에 없습니다). 기존 IDE 빌드가 쓰던 클래스를 Maven 빌드에서도 쓸 수 있도록 sbmig가 추가한 것입니다. "
      r"jar를 Nexus에 올리고(\g<cmd>) system 의존성을 실제 좌표로 바꿔 주세요.")),
    ((r"^(?P<w>⚠ ?)?bundled jar `(?P<n>[^`]+)` wired into `(?P<p>[^`]+)` as a compile dependency `(?P<c>[^`]+)` "
      r"\(found in the repository by its file name; its content is the same as the bundled jar's\)$"),
     r"\g<w>프로젝트에 포함된 jar `\g<n>` 파일을 `\g<p>`에 일반(compile) 의존성으로 추가했습니다(좌표 `\g<c>`). jar 안에 "
     r"좌표 정보가 없어 파일 이름으로 저장소를 검색해서 찾았고, 저장소의 jar와 내용이 같습니다."),
    # jar 파일을 읽던 system 선언을 저장소의 jakarta 빌드로 바꾼 줄. fixloop.py의 _sync_system_followups를 바꾸면 함께 바꾼다
    ((r"^(?P<w>⚠ ?)?jar file (?P<n>`[^`]+`(?:, `[^`]+`)*) is no longer on the build path: `(?P<p>[^`]+)` takes "
      r"`(?P<c>[^`]+)` from the repository instead of the javax-era file\. The file is still in the tree, and when the "
      r"build packages its folder, two builds of one library ship together: remove the file$"),
     (r"\g<w>`\g<p>` 빌드에서 프로젝트 안의 jar 파일(\g<n>) 대신 저장소의 `\g<c>` 좌표를 쓰도록 바꿨습니다. 파일은 javax용 빌드라서 "
      r"빌드에 쓰지 않지만 프로젝트에는 그대로 있습니다. 빌드가 그 폴더를 패키징하면 같은 라이브러리의 빌드 두 개가 함께 "
      r"들어가니 파일을 지워 주세요.")),
    # 최종 빌드 뒤 jar 파일 정리의 줄. sbmig/report/removed_jars.py의 handover_line을 바꾸면 함께 바꾼다
    ((r"^bundled jar clean-up: (?P<n>\d+) jar file\(s\) removed, the build takes the same libraries from the repository "
      r"and a rebuild confirmed the result(?:; (?P<d>\d+) of them had another version than the build takes now: verify "
      r"what uses them)?(?:; no longer `provided`, so that the result packages the library: "
      r"(?P<libs>`[^`]+`(?:, `[^`]+`)*)(?: and (?P<more>\d+) more)?)?"
      r"(?:; (?P<k>\d+) jar file\(s\) kept \(reasons in (?P<log>`[^`]+`)\))? — see \"Bundled jars \(declared by no "
      r"pom\)\"$"), _jar_cleanup_ko),
    ((r"^bundled jar clean-up: (?P<n>\d+) jar file\(s\) the conversion had copied into (?P<dir>`[^`]+`) removed, no pom of "
      r"the result uses them; the upload still has them, declare one from there when the program needs it at run time: "
      r"(?P<files>`[^`]+`(?:, `[^`]+`)*)(?: and (?P<more>\d+) more)?$"), _jar_unused_ko),
    ((r"^bundled jar clean-up: no jar file was removed, (?P<k>\d+) kept — the reasons are in (?P<log>`[^`]+`)$"),
     r"프로젝트 안의 jar 파일은 지우지 않았습니다. 확인한 jar 파일 \g<k>개는 그대로 있습니다(이유는 \g<log> 파일에 있습니다)."),
    ((r"^bundled jar clean-up was put back, no jar file was removed(?:: (?P<why>.+))?$"),
     lambda m: jar_cleanup_not_done_ko("unconfirmed", m.group("why") or "")),
    ((r"^bundled jar clean-up did not run, no jar file was removed(?:: (?P<why>.+))?$"),
     lambda m: jar_cleanup_not_done_ko("skipped", m.group("why") or "")),
    ((r"^bundled jar clean-up: the result without the jar files was not confirmed and some files could not be put back, so "
      r"no build confirmed the delivered result — compare its jar files and poms with the uploaded project before it is "
      r"used(?:; not back: (?P<files>`[^`]+`(?:, `[^`]+`)*)(?: and (?P<more>\d+) more)?)?$"), _jar_cleanup_left_line_ko),
    # jar 파일 정리를 끝내지 못한 이유. sbmig/loop/jar_cleanup_step.py의 WHY_로 시작하는 문장을 바꾸면 함께 바꾼다
    (r"^the libraries the build resolves could not be read from Maven$",
     "빌드가 쓰는 라이브러리 목록을 Maven에서 읽지 못했기 때문입니다."),
    (r"^the artifacts of the final build could not be read$", "최종 빌드의 결과물을 읽지 못했기 때문입니다."),
    (r"^the run was asked to stop$", "실행을 멈추라는 요청이 있었기 때문입니다."),
    (r"^the time budget of the run was used up$", "실행에 정해진 시간을 다 썼기 때문입니다."),
    (r"^the build failed without the jar files$", "jar 파일을 지운 뒤에는 빌드가 실패했기 때문입니다."),
    (r"^the rebuilt result did not hold the libraries as expected$",
     "다시 빌드한 결과물에 라이브러리가 예상대로 들어 있지 않았기 때문입니다."),
    (r"^the step ended with an internal error$", "작업 중에 sbmig 내부 오류가 났기 때문입니다."),
    (r"^some files could not be put back, compare the result with the project before it is used$",
     "일부 파일을 되돌리지 못했으니, 결과를 쓰기 전에 올려 주신 프로젝트와 비교해 주세요."),
    # 파일 이름으로 저장소에서 찾았지만 받지 않은 이유. system 의존성 줄 뒤에 붙는다(_TAIL_SEPARATORS)
    # sbmig/analyze/jar_coords.py의 Sha1Lookup._find_by_name을 바꾸면 함께 바꾼다
    ((r"^the repository search by the file name found (?P<k>\d+|10,000)(?: or more)? artifacts named `(?P<a>[^`]+)`"
      r"(?: \((?P<l>`[^`]+`(?:, `[^`]+`)*)(?: and (?:(?P<m>\d+) )?more)?\))?, so it is not clear which one "
      r"this jar is$"),
     _name_search_several_ko),
    ((r"^the repository search by the file name found (?P<ga>`[^`]+`), but not this jar's version (?P<v>`[^`]+`) "
      r"\((?:it has (?P<h>`[^`]+`(?:, `[^`]+`)*)|it lists no version)\)$"),
     _name_search_version_ko),
    ((r"^the repository search by the file name found (?P<c>`[^`]+`), but its content is not the same as this jar's "
      r"\(entries that differ: (?P<d>\d+|10,000)(?: or more)?; only in this jar: (?P<o>\d+|10,000)(?: or more)?; "
      r"only in the repository's jar: (?P<t>\d+|10,000)(?: or more)?\)$"),
     _name_search_content_ko),
    ((r"^the repository search by the file name for (?P<a>`[^`]+`) got an answer too long to read to the end, so it is "
      r"not clear which artifact this jar is$"),
     r"파일 이름(\g<a>)으로 저장소를 검색했지만 결과가 너무 많아 끝까지 읽지 못했습니다. 그래서 이 jar가 어느 아티팩트인지 "
     r"정할 수 없었습니다."),
    ((r"^the repository search by the file name found (?P<c>`[^`]+`), but its content could not be compared with this "
      r"jar's \(too large or not readable\)$"),
     r"파일 이름으로 저장소를 검색해 같은 이름과 버전의 jar(\g<c>)를 찾았지만, 크기 제한을 넘거나 읽을 수 없어 내용을 "
     r"비교하지 못했습니다."),
    ((r"^(?P<w>⚠ ?)?bundled jar `(?P<n>[^`]+)` wired into `(?P<p>[^`]+)` as a compile dependency `(?P<c>[^`]+)` "
      r"\(the repository has it\)$"),
     r"\g<w>프로젝트에 포함된 jar `\g<n>` 파일을 `\g<p>`에 일반(compile) 의존성으로 추가했습니다(좌표 `\g<c>`, 저장소에 "
     r"있습니다)."),
    # war webResources와 web.xml 컨텍스트의 인수인계 줄. restructurer.py, legacy_apply.py의 문구를 바꾸면 함께 바꾼다
    (r"^maven-war-plugin webResources of (?P<pom>`[^`]+`) that went to WEB-INF/classes are copied into the classes of "
     r"(?P<m>`[^`]+`) by the build now: (?P<items>.+)$", _web_resources_ko),
    (r"^maven-war-plugin webResource (?P<d>`[^`]+`) of (?P<pom>`[^`]+`) \(targetPath (?P<tp>`[^`]+`)\) was not carried to "
     r"(?P<m>`[^`]+`): (?P<why>.+?) — copy it into the classes of (?P=m) by hand if the application reads those files "
     r"from the classpath$", _web_resource_left_ko),
    (r"^web\.xml declares the (?:root|servlet (?P<n>.+?)) context (?P<loc>`[^`]+`), a file the as-is build made: the as-is WAR packaged (?P<src>`[^`]+`) there, so its copy is imported "
     r"as (?P<cp>`[^`]+`)$", _ctx_built_ko),
    (r"^web\.xml declares the (?:root|servlet (?P<n>.+?)) context (?P<loc>`[^`]+`), a pattern: it is imported as written \((?P<imp>`[^`]+`)\); Spring Boot loads the files that match on "
     r"the classpath, possibly none$", _ctx_pattern_ko),
    (r"^web\.xml declares the (?:root|servlet (?P<n>.+?)) context (?P<loc>`[^`]+`), a file this run's copy step (?P<eid>`[^`]+`) puts into the classes: imported as written "
     r"\((?P<imp>`[^`]+`)\)$", _ctx_copied_ko),
    (r"^web\.xml declares the (?:root|servlet (?P<n>.+?)) context (?P<loc>`[^`]+`), which is not in the project and sbmig could not confirm that the result provides it \(a library jar "
     r"may\): it is not imported — add the import if something provides it$", _ctx_classpath_ko),
    (r"^web\.xml declares the (?:root|servlet (?P<n>.+?)) context (?P<loc>`[^`]+`), which names a location outside the application: it is not imported$", _ctx_outside_ko),
    (r"^web\.xml declares the (?:root|servlet (?P<n>.+?)) context (?P<loc>`[^`]+`), which depends on the value (?P<key>`[^`]+`), which web\.xml does not define: it is not imported$",
     _ctx_placeholder_ko),
    (r"^web\.xml declares the (?:root|servlet (?P<n>.+?)) context (?P<loc>`[^`]+`): the project file (?P<f>`[^`]+`) is copied into the classes there, but sbmig could not confirm that the "
     r"file its <import resource=(?P<r>`[^`]+`)> names is in the result: it is not imported$", _ctx_root_import_ko),
    (r"^web\.xml declares the (?:root|servlet (?P<n>.+?)) context (?P<loc>`[^`]+`): the project file (?P<f>`[^`]+`) is copied into the classes there, but its imports could not all be "
     r"followed \(more than (?P<lim>\d+) files\): it is not imported$", _ctx_root_limit_ko),
    (r"^web\.xml declares the (?:root|servlet (?P<n>.+?)) context (?P<loc>`[^`]+`): the as-is WAR packaged (?P<src>`[^`]+`) there, but its imports could not all be followed \(more than "
     r"(?P<lim>\d+) files\): it is not imported$", _ctx_limit_ko),
    (r"^web\.xml declares the (?:root|servlet (?P<n>.+?)) context (?P<loc>`[^`]+`), which matches the project file (?P<f>`[^`]+`), but sbmig could not confirm that the result puts it at that "
     r"place: it is not imported — add the import if the build packages it there$", _ctx_unplaced_ko),
    (r"^web\.xml declares the (?:root|servlet (?P<n>.+?)) context (?P<loc>`[^`]+`): the as-is WAR packaged (?P<src>`[^`]+`) there, but sbmig could not confirm that the file its <import "
     r"resource=(?P<r>`[^`]+`)> names is in the result: it is not imported$", _ctx_import_ko),
    (r"^web\.xml declares the (?:root|servlet (?P<n>.+?)) context (?P<loc>`[^`]+`), which cannot be imported \((?P<why>.+)\): it is not imported — check the location in web\.xml$",
     _ctx_unusable_ko),
    (r"^web\.xml declares the (?:root|servlet (?P<n>.+?)) context (?P<loc>`[^`]+`), which is no file of the migrated project \((?P<why>.+)\): it is not imported, and the application "
     r"starts without it until it is provided$", _ctx_missing_ko),
    # 서블릿, Spring, JSP 프로젝트를 재구성할 때 남기는 인수인계 줄
    # sbmig/restructure/restructurer.py, legacy_apply.py, webxml_registrations.py, source_encoding.py의 문구를 바꾸면 함께 바꾼다
    (r"^JSPs under (?P<d>.+?) require tomcat-embed-jasper and may need relocation to src/main/resources/META-INF/"
     r"resources to be served from an executable jar$",
     r"\g<d> 아래의 JSP를 보여 주려면 tomcat-embed-jasper가 필요합니다. 실행 jar로 서비스하려면 JSP를 "
     r"src/main/resources/META-INF/resources 아래로 옮겨야 할 수 있습니다."),
    (r"^JSPs are in the front jar \((?P<d>[^)]+)\) but (?P<b>\S+) is an executable jar: Spring Boot does not serve JSPs "
     r"from an executable jar — set layout\.jsp_boot_packaging: war or replace the JSPs$",
     r"JSP는 front jar(\g<d>)에 있는데 \g<b> 모듈은 실행 가능한 jar입니다. Spring Boot는 실행 jar에서 JSP를 서비스하지 "
     r"않으니 layout.jsp_boot_packaging: war로 설정하거나 JSP를 다른 화면 기술로 바꿔 주세요."),
    (r"^XML bean configs imported via @ImportResource \((?P<l>.+?)\)(?: — the contexts web\.xml declared)?"
     r"(?:; (?P<n>\d+) file\(s\) they <import> were copied next to them)? — verify bean overlaps with Spring Boot "
     r"auto-configuration$", _import_resource_ko),
    (r"^the root \(ContextLoaderListener\) and DispatcherServlet contexts are one Spring Boot context now: aspects and "
     r"<tx:annotation-driven/> of either XML apply to every bean, proxies are class-based, and @SpringBootApplication "
     r"also scans all of (?P<p>.+?) besides (?:the XML component-scans|the packages the component-scans of the XML named)$",
     r"루트 컨텍스트(ContextLoaderListener)와 DispatcherServlet 컨텍스트가 이제 하나의 Spring Boot 컨텍스트입니다. 어느 "
     r"XML의 aspect와 <tx:annotation-driven/>이든 모든 빈에 적용되고, 프록시는 클래스 기반으로 만들어지며, "
     r"@SpringBootApplication은 XML의 component-scan에 적혀 있던 패키지 외에 \g<p> 전체도 스캔합니다."),
    (r"^Spring Boot refuses duplicate bean names and circular references that the as-is Spring context accepted; sbmig "
     r"set (?P<items>.+?) in (?P<f>\S+) so the merged context starts as before(?:\. Duplicate bean ids across the "
     r"imported XML: (?P<d>.+?))?\. Remove the lines once they are resolved$", _bean_rules_set_ko),
    (r"^Spring Boot refuses duplicate bean names and circular references that the as-is Spring context accepted "
     r"\(layout\.legacy_context\.allow_bean_overriding / allow_circular_references: false\) — set "
     r"spring\.main\.allow-bean-definition-overriding / allow-circular-references if the start fails"
     r"(?:; duplicate bean ids across the imported XML: (?P<d>.+))?$", _bean_rules_off_ko),
    (r"^web\.xml DispatcherServlet (?P<n>\S+) was mapped to (?P<p>.+?); Spring Boot maps its DispatcherServlet to / "
     r"\(it receives those requests too\)"
     r"(?:; request mappings that end in (?P<e>.+?) keep working; mappings written without (?P=e) relied on suffix "
     r"pattern matching, which Spring 6\+ removed — add the suffix to them; spring\.mvc\.servlet\.path takes a path "
     r"prefix only, not a suffix)?"
     r"(?:; for the path prefix (?P<px>\S+) set spring\.mvc\.servlet\.path=(?P<sp>\S*) in the boot "
     r"application\.properties \(or drop the prefix from the URLs\))?"
     r"(?:; set spring\.mvc\.servlet\.path or adjust the request mappings)?$", _dispatcher_ko),
    (r"^web\.xml at (?P<loc>\S+) (?P<w>is kept for reference only \(not packaged as the WAR's WEB-INF/web\.xml\)|is not "
     r"read by the embedded Tomcat)(?:; its servlets / filters / listeners / error pages are registered by the "
     r"generated (?P<cls>\S+) — verify the mappings|; its declarations are provided by Spring Boot \(DispatcherServlet, "
     r"CharacterEncodingFilter, ContextLoaderListener: the XML contexts are imported into one Boot context\) or listed "
     r"in the other follow-ups| — register its servlets / filters / listeners as beans"
     r"(?: \(layout\.web_xml_registrations: followup\))?)"
     r"(?:; its @WebServlet / @WebFilter / @WebListener classes are registered by @ServletComponentScan on the "
     r"generated Application)?$", _web_xml_at_ko),
    # 괄호 안 버전은 전환 전 web.xml의 버전이다. 알 수 없으면 버전 없이 쓴다
    (r"^web\.xml(?: \((?P<spec>[^)]*)\))? → (?P<cls>\S+): (?P<s>\d+) servlet\(s\), (?P<f>\d+) filter\(s\), (?P<l>\d+) "
     r"listener\(s\), (?P<e>\d+) error page\(s\)(?:; skipped: (?P<skipped>.+))?$",
     lambda m: ((f"web.xml({m.group('spec')})" if m.group("spec") else "web.xml")
                + f"의 등록을 {m.group('cls')} 클래스로 옮겼습니다: 서블릿 {m.group('s')}개, "
                f"필터 {m.group('f')}개, 리스너 {m.group('l')}개, 오류 페이지 {m.group('e')}개."
                + (f" 옮기지 않은 항목: {_web_skipped_ko(m.group('skipped'))}." if m.group("skipped") else ""))),
    (r"^web\.xml (?:servlet|filter|listener) (?P<n>\S+) \((?P<c>[^)]+)\) not registered in WebXmlRegistrations: "
     r"(?P<why>.+?) \(property: (?P<prop>.+?)(?:; layout\.legacy_context\.filter_properties: false)?\)$",
     _web_rule_skipped_ko),
    (r"^web\.xml filter (?P<n>\S+) \((?P<c>[^)]+)\) not registered: the project uses no JPA, and Spring Boot's "
     r"open-in-view support exists only with spring-boot-starter-data-jpa \(module spring-boot-jpa\) — add it or drop "
     r"the filter$",
     r"web.xml 필터 하나를 등록하지 않았습니다: \g<n>(\g<c>). 프로젝트가 JPA를 쓰지 않는데, Spring Boot의 open-in-view 기능은 "
     r"spring-boot-starter-data-jpa(모듈 spring-boot-jpa)가 있어야 동작합니다. 의존성을 추가하거나 필터를 빼 주세요."),
    (r"^jsp-file servlet (?P<n>\S+) → (?P<t>\S+) \((?P<u>[^)]*)\): map it in a controller or link to the JSP directly$",
     r"web.xml의 jsp-file 서블릿 하나를 옮기지 않았습니다: \g<n> → \g<t>(매핑 \g<u>). 컨트롤러에 매핑하거나 JSP로 바로 "
     r"연결해 주세요."),
    (r"^web\.xml servlet (?P<n>\S+) <multipart-config> is dropped with the servlet Spring Boot replaces — set "
     r"spring\.servlet\.multipart\.\* \(Boot's default is 1MB per file\)$",
     r"web.xml 서블릿 \g<n>의 <multipart-config>는 Spring Boot가 대신하는 서블릿과 함께 빠졌습니다. "
     r"spring.servlet.multipart.*를 설정해 주세요(Boot 기본값은 파일 하나에 1MB)."),
    (r"^web\.xml (?:servlet|filter) (?P<n>\S+): class '(?P<c>[^']*)' is not a valid Java class name — register it by "
     r"hand$", _web_bad_class_ko),
    (r"^`(?P<key>[^`]+)` has the artifactId of the in-house artifact `(?P<ga>[^`]+)` under another group id and was left "
     r"as declared: (?:only (?P<n>\d+) of its (?P<m>\d+) classes are in the in-house jar|its version (?P<v>\S+) is newer "
     r"than the in-house (?P<w>\S+)|the classes of the two jars could not be compared) — if it is the same library, "
     r"declare `(?P=ga)` instead$", _other_group_ko),
    (r"^(?P<n>\d+) @WebServlet / @WebFilter / @WebListener class\(es\) not registered: (?P<names>.+?) — (?:(the "
     r"default package cannot be scanned)|the same package holds a servlet or filter annotated without a URL pattern, "
     r"which a scan would map to /\*); move them below (?P<base>\S+) or register them as beans$", _not_scanned_ko),
    (r"^web\.xml listener '(?P<c>[^']*)' is not a valid Java class name — register it by hand$", _web_bad_class_ko),
    (r"^web\.xml filter (?P<n>\S+) is mapped to servlet (?P<s>\S+), which Spring Boot replaces \(its DispatcherServlet "
     r"is named dispatcherServlet\) — check the filter mapping$",
     r"Spring Boot가 대신하는 서블릿 \g<s>에 매핑된 web.xml 필터가 있습니다: \g<n>(Spring Boot의 DispatcherServlet 이름은 "
     r"dispatcherServlet입니다). 필터 매핑을 확인해 주세요."),
    (r"^web\.xml error-page (?P<c>\d+) → (?P<l>\S+): status not generated \(unknown to HttpStatus\.valueOf\) — register "
     r"it in an ErrorPageRegistrar$",
     r"web.xml 오류 페이지 하나를 만들지 않았습니다: \g<c> → \g<l>. HttpStatus.valueOf가 모르는 상태 코드입니다. "
     r"ErrorPageRegistrar에 직접 등록해 주세요."),
    (r"^web\.xml error-page '(?P<c>[^']*)' → (?P<l>\S+): not a valid class name — register it by hand$",
     r"web.xml 오류 페이지 하나는 클래스 이름이 올바르지 않아 등록하지 않았습니다: '\g<c>' → \g<l>. 직접 등록해 주세요."),
    (r"^web\.xml <jsp-config> \((?P<j>.+)\) is not applied — the embedded Tomcat reads no web\.xml; put the page "
     r"encoding / include / taglib directives into the JSPs$",
     r"web.xml의 <jsp-config>(\g<j>)는 적용되지 않습니다. 내장 Tomcat은 web.xml을 읽지 않으니 page encoding / include / "
     r"taglib 지시자를 JSP 파일에 직접 넣어 주세요."),
    (r"^web\.xml context-param (?P<k>[^=\s]+)=(?P<v>\S+) is written to (?P<f>\S+) \((?P=k)=(?P=v)\); the as-is servers "
     r"may have set it per environment — override it with SPRING_PROFILES_ACTIVE / -D(?P=k)=… at start$",
     r"web.xml의 context-param(\g<k>=\g<v>)은 \g<f>에 옮겼습니다. 기존 서버는 환경마다 다른 값을 주었을 수 있으니, 실행할 "
     r"때 SPRING_PROFILES_ACTIVE나 -D\g<k>=…로 값을 바꿔 주세요."),
    (r"^META-INF/context\.xml \((?P<x>[^)]+)\) is Tomcat configuration and is not read by the embedded Tomcat "
     r"\(java -jar\) — its <Resource> / <Environment> entries are listed under 'Properties to set'(?:; the boot "
     r"module's web root now holds a generated (?P<g>\S+): an own context\.xml copied there must keep "
     r"suspendWrappedResponseAfterForward=\"false\" on its <Context>)?$", _asis_context_xml_ko),
    (r"^Spring Boot does not register Tomcat's default servlet; sbmig set (?P<s>\S+) for <mvc:default-servlet-handler/> "
     r"in (?P<x>.+)$",
     r"Spring Boot는 Tomcat의 기본 서블릿을 등록하지 않습니다. \g<x> 파일의 <mvc:default-servlet-handler/>가 이 서블릿을 "
     r"쓰므로 sbmig가 다음 설정을 넣었습니다: \g<s>."),
    (r"^<mvc:default-servlet-handler/> in (?P<x>.+?) needs Tomcat's default servlet, which Spring Boot does not "
     r"register: set (?P<s>\S+) \(layout\.legacy_context\.default_servlet: false\)$",
     r"\g<x> 파일의 <mvc:default-servlet-handler/>는 Tomcat의 기본 서블릿이 필요한데 Spring Boot는 이 서블릿을 등록하지 "
     r"않습니다. 다음 설정을 넣어 주세요(layout.legacy_context.default_servlet: false): \g<s>."),
    (r"^JNDI DataSource (?P<b>\S+) \((?P<f>[^)]+)\) has no JNDI in embedded Tomcat: remove the bean and set "
     r"spring\.datasource\.\* \(see application\.properties; spring-boot-starter-jdbc present: (?:yes|no — add it to "
     r"(?P<m>\S+), spring\.datasource\.\* binds only with spring-boot-jdbc)\)$", _jndi_ko),
    (r"^CommonsMultipartResolver bean\(s\) (?P<b>.+?) removed from the legacy-config copies — Spring 6 deleted the "
     r"class; Spring Boot's multipart support replaces it with (?P<items>.+)$", _multipart_removed_ko),
    (r"^CommonsMultipartResolver bean\(s\) removed from the legacy-config copies \(Spring 6 deleted the class\); Spring "
     r"Boot's multipart defaults apply \(1MB per file, 10MB per request\) — set spring\.servlet\.multipart\.\* to the "
     r"as-is limits$",
     r"CommonsMultipartResolver 빈을 legacy-config 복사본에서 지웠습니다(Spring 6에서 이 클래스가 없어졌습니다). 지금은 "
     r"Spring Boot의 기본 업로드 한도(파일 하나에 1MB, 요청 하나에 10MB)가 적용되니 spring.servlet.multipart.*를 기존 "
     r"한도에 맞춰 설정해 주세요."),
    (r"^(?P<f>\S+): bean (?P<b>\S+) is a (?P<c>\S+) — Spring 6 deleted the class, startup fails: remove the bean and "
     r"set spring\.servlet\.multipart\.max-file-size / max-request-size \(layout\.legacy_context\.multipart_resolver: "
     r"false\)$",
     r"\g<f> 파일의 빈(id \g<b>)은 \g<c> 클래스인데 Spring 6에서 이 클래스가 없어져 애플리케이션이 시작되지 않습니다. 빈을 "
     r"지우고 spring.servlet.multipart.max-file-size / max-request-size를 설정해 주세요"
     r"(layout.legacy_context.multipart_resolver: false)."),
    (r"^(?P<c>\S+) creates a CommonsMultipartResolver — Spring 6 deleted the class: delete the bean \(Spring Boot "
     r"registers StandardServletMultipartResolver\) and move its limits to spring\.servlet\.multipart\.max-file-size / "
     r"max-request-size / file-size-threshold in the boot application\.properties \(Boot's default is 1MB per file\)$",
     r"\g<c> 클래스가 CommonsMultipartResolver를 만드는데 Spring 6에서 이 클래스가 없어졌습니다. 이 빈을 지우고(Spring "
     r"Boot가 StandardServletMultipartResolver를 등록합니다) 업로드 한도는 boot 모듈 application.properties의 "
     r"spring.servlet.multipart.max-file-size / max-request-size / file-size-threshold로 옮겨 주세요(Boot 기본값은 파일 "
     r"하나에 1MB)."),
    (r'^<mvc:resources mapping="(?P<mp>[^"]*)" location="(?P<l>[^"]*)"> \((?P<f>[^)]+)\) named web-root files that are '
     r"now in (?P<d>\S+) \(the front jar's (?P<cp>\S+)\) — sbmig added (?P<a>.+) to the copy's location$",
     r'\g<f> 파일의 <mvc:resources mapping="\g<mp>" location="\g<l>">가 가리키던 웹 루트 파일은 이제 \g<d>에 '
     r"있습니다(front jar의 \g<cp>). sbmig가 복사본의 location에 다음 위치를 추가했습니다: \g<a>."),
    (r'^<mvc:resources mapping="(?P<mp>[^"]*)" location="(?P<l>[^"]*)"> \((?P<f>[^)]+)\) names web-root files that are '
     r"now in (?P<d>\S+) — add (?P<a>.+) to its location$",
     r'\g<f> 파일의 <mvc:resources mapping="\g<mp>" location="\g<l>">가 가리키는 웹 루트 파일은 이제 \g<d>에 '
     r"있습니다. location에 다음 위치를 추가해 주세요: \g<a>."),
    (r"^property locations under /WEB-INF are not on the Spring Boot classpath: (?P<l>.+?) — use classpath:(?P<s>\S+)/… "
     r"\(layout\.legacy_context\.rewrite_webinf_locations: false\)$",
     r"/WEB-INF 아래의 프로퍼티 파일 위치는 Spring Boot 클래스패스에 없습니다: \g<l>. classpath:\g<s>/… 위치로 바꿔 "
     r"주세요(layout.legacy_context.rewrite_webinf_locations: false)."),
    (r"^(?P<f>.+?) reads (?P<v>\S+); the file now lives at classpath:(?P<n>\S+) in (?P<b>\S+) — use that location \(an "
     r"embedded container has no ServletContext while property sources load\)$",
     r"\g<f>에서 \g<v> 파일을 읽습니다. 이 파일은 이제 \g<b> 모듈의 classpath:\g<n>에 있으니 이 위치로 바꿔 주세요(내장 "
     r"컨테이너는 프로퍼티를 읽는 시점에 ServletContext가 없습니다)."),
    (r'^(?P<l>.+?) configure Spring Security in XML; the recipes migrate only Java configuration — check it against '
     r'Spring Security 7 at the first start \(intercept-url patterns with \*\* in the middle, access="ROLE_X" '
     r"expressions, versioned spring-security-\*\.xsd, CSRF on by default\)$",
     r'\g<l> 파일이 XML로 Spring Security를 설정합니다. 자동 변환은 Java 설정만 바꾸니, 처음 실행할 때 Spring Security 7 '
     r'기준으로 확인해 주세요(가운데에 **가 있는 intercept-url 패턴, access="ROLE_X" 표현식, 버전이 붙은 '
     r"spring-security-*.xsd, 기본으로 켜지는 CSRF)."),
    (r"^(?P<c>\S+) is a WebApplicationInitializer: java -jar never calls it — move its filters / servlets / multipart "
     r"settings to WebXmlRegistrations \(or @Bean registrations\); on an external Tomcat it would run next to the "
     r"generated SpringBootServletInitializer and create a second context, so delete it after porting$",
     r"\g<c> 클래스는 WebApplicationInitializer라 java -jar로 실행하면 호출되지 않습니다. 이 클래스의 필터, 서블릿, 업로드 "
     r"설정을 WebXmlRegistrations(또는 @Bean 등록)로 옮겨 주세요. 외부 Tomcat에서는 sbmig가 만든 "
     r"SpringBootServletInitializer와 함께 실행되어 컨텍스트가 두 개 생기니, 옮긴 뒤에는 이 클래스를 지워 주세요."),
    (r"^log4j 1 configuration (?P<l>.+?) is not read: Spring Boot logs through Logback — port it to "
     r"logback-spring\.xml \(or logging\.level\.\* in application\.properties\)$",
     r"log4j 1 설정 파일(\g<l>)은 읽히지 않습니다. Spring Boot는 Logback으로 로그를 남기니 logback-spring.xml로 옮기거나 "
     r"application.properties의 logging.level.*로 설정해 주세요."),
    (r"^(?P<c>.+?) carries @EnableWebMvc \(or extends WebMvcConfigurationSupport\): Spring Boot's MVC "
     r"auto-configuration is off, so spring\.mvc\.\* (?:\(no spring\.mvc\.view\.\* was written\)|\(the "
     r"spring\.mvc\.view\.\* sbmig writes, layout\.legacy_context\.detect_enable_web_mvc: false\)), the front module's "
     r"classpath:/static files and the index\.html welcome page are ignored — point its own view resolver / resource "
     r"handlers at the moved locations \(JSPs under (?P<j>\S+) in (?P<m>\S+), static files at classpath:/static/\), or "
     r"remove @EnableWebMvc$", _enable_web_mvc_ko),
    (r"^no InternalResourceViewResolver prefix / suffix found in the as-is configuration: set spring\.mvc\.view\.prefix "
     r"\(JSPs are under (?P<j>\S+) in (?P<m>\S+)\) and spring\.mvc\.view\.suffix=\.jsp in (?P<f>\S+)$",
     r"기존 설정에서 InternalResourceViewResolver의 prefix / suffix를 찾지 못했습니다. \g<f>에 spring.mvc.view.prefix(JSP는 "
     r"\g<m> 모듈의 \g<j> 아래에 있습니다)와 spring.mvc.view.suffix=.jsp를 설정해 주세요."),
    (r"^view prefix (?P<p>\S+) \((?P<f>[^)]+)\) maps to (?P<n>\S+) after the JSP move: change it in that class — an "
     r"(?P<c>\S+) bean replaces Spring Boot's own view resolver, so spring\.mvc\.view\.prefix does not apply to it$",
     r"JSP를 옮겨서 view prefix가 바뀌었습니다: \g<p>(\g<f>) → \g<n>. 그 클래스에서 값을 고쳐 주세요. \g<c> 빈이 Spring Boot의 "
     r"기본 view resolver를 대신하므로 spring.mvc.view.prefix는 이 빈에 적용되지 않습니다."),
    (r"^view prefix (?P<p>\S+) \((?P<f>[^)]+)\) maps to (?P<n>\S+) after the JSP move: spring\.mvc\.view\.prefix is set "
     r"to it — update the as-is (?P<c>\S+) bean if it is loaded \(an XML / Java resolver bean replaces Spring Boot's own "
     r"view resolver\)$",
     r"JSP를 옮겨서 view prefix가 바뀌었습니다: \g<p>(\g<f>) → \g<n>. spring.mvc.view.prefix를 이 값으로 설정했습니다. 기존 "
     r"\g<c> 빈을 계속 쓴다면 그 빈의 값도 고쳐 주세요(XML이나 Java로 만든 resolver 빈은 Spring Boot의 기본 view "
     r"resolver를 대신합니다)."),
    (r"^(?P<n>\d+) JSP\(s\) outside /WEB-INF/jsp/ now live under /WEB-INF/jsp/ in (?P<m>\S+) \((?P<l>.+)\): update "
     r"jsp:include / forward paths and view-resolver prefixes that name the old location$",
     r"/WEB-INF/jsp/ 밖에 있던 JSP \g<n>개를 \g<m> 모듈의 /WEB-INF/jsp/ 아래로 옮겼습니다(\g<l>). 예전 위치를 적은 "
     r"jsp:include / forward 경로와 view resolver prefix를 고쳐 주세요."),
    (r"^(?P<n>\d+) static web file\(s\) under a <resource> directory inside the web root stay classpath resources in "
     r"(?P<c>\S+) \((?P<l>.+?)\); the as-is WAR also served them as web content — copy them into (?P<d>\S+) if pages "
     r"link them \(layout\.front_copy_resource_dirs: true does it\)$",
     r"웹 루트 안의 <resource> 폴더에 있는 정적 웹 파일 \g<n>개는 \g<c> 모듈의 클래스패스 자원으로 남아 있습니다(\g<l>). "
     r"기존 WAR는 이 파일을 웹 콘텐츠로도 서비스했으니, 화면에서 링크한다면 \g<d> 폴더로 복사해 주세요"
     r"(layout.front_copy_resource_dirs: true로 설정하면 sbmig가 복사합니다)."),
    (r"^(?P<n>\d+) web file\(s\) not moved to (?P<f>\S+): the target path was already taken \((?P<l>.+?)\) — merge "
     r"them by hand$",
     r"웹 파일 \g<n>개는 \g<f> 모듈로 옮기지 못했습니다. 같은 경로에 이미 파일이 있습니다(\g<l>). 직접 합쳐 주세요."),
    (r"^web content not referenced by any pom left in place: (?P<d>.+?) \((?P<items>[^)]+)\) — serve it as before "
     r"\(web server\) or move it into (?P<m>\S+)$", _web_left_counts_ko),
    (r"^boot module (?P<b>\S+) packaged as an executable WAR \(java -jar runs the embedded Tomcat; an external Tomcat "
     r"works too\): the WAR overlay\(s\) (?P<o>.+) carry web content$",
     r"boot 모듈(\g<b>)은 실행 가능한 WAR로 패키징했습니다(java -jar로 내장 Tomcat이 실행되고, 외부 Tomcat에 배포해도 "
     r"됩니다). WAR overlay \g<o>에 웹 콘텐츠가 들어 있기 때문입니다."),
    (r"^boot module packaged as an executable WAR \(java -jar runs the embedded Tomcat; an external Tomcat works too\); "
     r"JSPs are served from the front jar \(META-INF/resources\) — (?P<b>[^,]+), (?P<f>.+)$",
     r"boot 모듈(\g<b>)은 실행 가능한 WAR로 패키징했습니다(java -jar로 내장 Tomcat이 실행되고, 외부 Tomcat에 배포해도 "
     r"됩니다). JSP는 front 모듈 \g<f>의 jar(META-INF/resources)에서 서비스합니다."),
    (r"^WAR packaging converted to executable jar \((?P<b>[^)]+)\)$",
     r"WAR 패키징을 실행 가능한 jar로 바꿨습니다(\g<b>)."),
    (r"^the as-is WAR (?P<a>\S+)\.war was served under the context path /(?P<n>\S+) on Tomcat \(unless deployed as "
     r"ROOT\); java -jar serves it at / — set server\.servlet\.context-path=/(?P=n) in (?P<f>\S+) if the URLs must stay$",
     r"기존 WAR \g<a>.war는 Tomcat에서 /\g<n> 경로로 서비스되었습니다(ROOT로 배포하지 않았다면). java -jar로 실행하면 / "
     r"경로로 서비스되니, URL을 그대로 유지하려면 \g<f>에 server.servlet.context-path=/\g<n> 설정을 넣어 주세요."),
    (r"^(?P<b>\S+) is a WAR but (?P<c>.+?) does not extend SpringBootServletInitializer — needed only when the WAR is "
     r"deployed to an external Tomcat \(java -jar does not need it\): extend it and override "
     r"configure\(SpringApplicationBuilder\)$",
     r"\g<b> 모듈은 WAR인데 \g<c> 클래스가 SpringBootServletInitializer를 상속하지 않습니다. 외부 Tomcat에 배포할 때만 "
     r"필요하고 java -jar에는 필요 없습니다. 외부 Tomcat에 배포한다면 이 클래스를 상속하고 "
     r"configure(SpringApplicationBuilder)를 재정의해 주세요."),
    (r"^(?P<n>\d+) externalized key\(s\) have placeholder values \((?P<s>[^)]+)\) in (?P<f>.+?) — set them before "
     r"running \(see Handover 'Properties to set'\)$",
     r"외부 설정 키 \g<n>개에 임시 값(\g<s>)을 넣었습니다(\g<f>). 실행 전에 값을 채워 주세요(「실행 전에 설정할 "
     r"프로퍼티」 참고)."),
    (r"^no web evidence: (?P<b>\S+) gets (?P<p>\S+), not (?P<s>\S+) — the converted application starts no embedded "
     r"Tomcat \(a CLI / batch Spring application\); add the web starter only if it serves HTTP$",
     r"웹 애플리케이션이라는 근거(web.xml, spring-webmvc, servlet-api, @Controller, JSP)가 없어 \g<b> 모듈에는 \g<s> "
     r"대신 \g<p> 스타터를 넣었습니다. 전환한 애플리케이션은 내장 Tomcat을 띄우지 않습니다(CLI나 배치 Spring 애플리케이션). "
     r"HTTP 요청을 받는 애플리케이션이면 웹 스타터를 추가해 주세요."),
    (r"^no web evidence \(no web\.xml, spring-webmvc, servlet-api, @Controller or JSP\), yet (?P<b>\S+) gets (?P<s>\S+) "
     r"\(layout\.legacy_context\.web_starter_by_evidence: false\) — the converted application starts an embedded "
     r"Tomcat$",
     r"웹 애플리케이션이라는 근거(web.xml, spring-webmvc, servlet-api, @Controller, JSP)가 없지만 \g<b> 모듈에 \g<s> 스타터를 "
     r"넣었습니다(layout.legacy_context.web_starter_by_evidence: false). 전환한 애플리케이션은 내장 Tomcat을 띄웁니다."),
    (r"^XML under src/test \((?P<l>.+?)\) is imported into the Boot context too "
     r"\(layout\.legacy_context\.exclude_test_xml: false\) — test-only beans now start with the application$",
     r"src/test 아래의 XML(\g<l>)도 Boot 컨텍스트로 가져왔습니다(layout.legacy_context.exclude_test_xml: false). "
     r"테스트에만 쓰던 빈도 이제 애플리케이션과 함께 만들어집니다."),
    (r"^every XML bean config is imported into the one Boot context \(layout\.legacy_context\.entry_xml_only: false\) — "
     r"XML the as-is web\.xml never loaded \(other environments, tools, tests\) now creates beans too$",
     r"모든 XML 빈 설정을 하나의 Boot 컨텍스트로 가져왔습니다(layout.legacy_context.entry_xml_only: false). 기존 web.xml이 "
     r"읽지 않던 XML(다른 환경용, 도구용, 테스트용)의 빈도 이제 만들어집니다."),
    (r"^<import resource=(?P<i>`[^`]+`)> in (?P<f>`[^`]+`) resolves to no file at the place web\.xml declared its "
     r"context: left as it is — provide that file next to the copy$",
     r"\g<f> 파일의 <import resource=\g<i>>가 가리키는 파일이 web.xml이 선언한 컨텍스트 위치에 없습니다. 그대로 두었으니 "
     r"복사본 옆에 그 파일을 넣어 주세요."),
    (r"^(?P<f>\S+): (?P<l>\S+) chose its file by (?P<k>.+?), which Spring Boot does not set; only (?P<o>\S+) is packaged, "
     r"so the copy reads (?P<g>\S+) — for several environments use application-<profile>\.properties and "
     r"spring\.profiles\.active$",
     r"\g<f>: \g<l> 위치는 \g<k> 값으로 파일을 골랐는데 Spring Boot는 이 값을 설정하지 않습니다. 패키징되는 파일이 \g<o> "
     r"하나뿐이라 복사본은 \g<g> 위치를 읽도록 했습니다. 환경이 여러 개라면 application-<profile>.properties와 "
     r"spring.profiles.active를 써 주세요."),
    (r"^(?P<f>\S+): (?P<l>\S+) chooses its file by (?P<k>.+?); set (?P<o>.+?) \(-D…, environment, or (?P<a>\S+)\) — "
     r"(?:(?P<n>\d+) packaged files match \((?P<m>.+?)\), loading them all would mix the environments|no packaged file "
     r"matches); the Spring Boot convention is application-<profile>\.properties \+ spring\.profiles\.active$",
     _profile_choose_ko),
    (r"^existing main class\(es\) (?P<c>.+?) kept in comp-jar; they are not invoked by the generated Spring Boot "
     r"Application$",
     r"기존 main 클래스(\g<c>)는 comp-jar에 그대로 두었습니다. sbmig가 만든 Spring Boot Application은 이 클래스를 "
     r"실행하지 않습니다."),
    (r"^@SpringBootTest tests moved to (?P<b>\S+) \((?P<n>\d+)\); test helpers they reference from comp-jar's src/test "
     r"are wired through a comp test-jar dependency when detected, test resources outside the boot resource globs stay "
     r"in comp-jar$",
     r"@SpringBootTest 테스트 \g<n>개를 \g<b> 모듈로 옮겼습니다. 이 테스트가 쓰는 comp-jar의 src/test 도우미 클래스는 찾은 "
     r"경우 comp test-jar 의존성으로 연결했고, boot 모듈의 자원 범위 밖에 있는 테스트 자원은 comp-jar에 남아 있습니다."),
    (r"^JSP javax references not renamed \(layout\.jsp_jakarta_rename: false\): (?P<n>\d+) files$",
     r"JSP 파일 \g<n>개의 javax 이름을 jakarta로 바꾸지 않았습니다(layout.jsp_jakarta_rename: false)."),
    (r"^boot_pom: no boot module found \(no module pom with spring-boot-maven-plugin or a @SpringBootApplication "
     r"class\) — every module got the comp parent$",
     r"boot 모듈을 찾지 못했습니다(spring-boot-maven-plugin이 있는 모듈 pom이나 @SpringBootApplication 클래스가 "
     r"없습니다). 모든 모듈에 comp 부모 pom을 지정했습니다."),
    (r"^(?P<p>\S+): the sources mix (?P<c>\S+) and UTF-8 files \((?P<n>.+)\) — convert one side; sbmig wrote no "
     r"project\.build\.sourceEncoding$",
     r"\g<p>: 소스 파일에 \g<c> 인코딩과 UTF-8 인코딩이 섞여 있습니다(\g<n>). 한쪽 인코딩으로 맞춰 주세요. sbmig는 "
     r"project.build.sourceEncoding을 적지 않았습니다."),
    (r"^(?P<p>\S+): the sources are (?P<c>\S+) but the parent (?P<par>\S+) sets project\.build\.sourceEncoding="
     r"(?P<v>\S+) — set it to (?P=c) in (?P=p); sbmig keeps the parent's value$",
     r"\g<p>: 소스는 \g<c> 인코딩인데 부모 pom(\g<par>)이 project.build.sourceEncoding=\g<v> 값을 설정합니다. \g<p>에서 "
     r"이 값을 \g<c> 인코딩으로 설정해 주세요. sbmig는 부모의 값을 그대로 두었습니다."),
    (r"^(?P<p>\S+): the sources are (?P<c>\S+) but no project\.build\.sourceEncoding says so "
     r"\(layout\.legacy_context\.write_source_encoding: false\) — set it to (?P=c)$",
     r"\g<p>: 소스는 \g<c> 인코딩인데 project.build.sourceEncoding이 없습니다(layout.legacy_context.write_source_encoding: "
     r"false). 이 값을 \g<c> 인코딩으로 설정해 주세요."),
    (r"^(?P<p>\S+): the sources are (?P<c>\S+) but (?P<d>.+?) says (?P<v>\S+) — set it to (?P=c)$",
     r"\g<p>: 소스는 \g<c> 인코딩인데 \g<d>에는 \g<v> 값이 적혀 있습니다. 이 값을 \g<c> 인코딩으로 바꿔 주세요."),
    (r"^(?P<p>\S+): (?P<k>\S+) is (?P<s>\S+) although the as-is declaration was provided "
     r"\(layout\.legacy_context\.restore_asis_scopes: false\) — the container provides it$",
     r"\g<p>: \g<k>의 scope가 \g<s>입니다. 변경 전에는 provided였고 컨테이너가 제공하는 라이브러리입니다"
     r"(layout.legacy_context.restore_asis_scopes: false)."),
    (r"^system-scoped dependency (?P<k>\S+) \((?P<raw>[^)]+)\) points outside the project or cannot be resolved; "
     r"declaration kept — install the jar into Nexus \((?P<cmd>mvn install:install-file .+?)\) and use a normal "
     r"dependency$",
     r"system scope 의존성 \g<k>(\g<raw>)의 jar가 프로젝트 밖에 있거나 경로를 풀 수 없어 선언을 그대로 두었습니다. jar를 "
     r"Nexus에 올리고(\g<cmd>) 일반 의존성으로 바꿔 주세요."),
    (r"^system-scoped jar `(?P<n>[^`]+)` \((?P<k>\S+), systemPath (?P<raw>.+?)\) is missing from the project; "
     r"declaration kept — install it into Nexus \((?P<cmd>mvn install:install-file .+?)\) and use a normal dependency$",
     r"system scope로 선언한 jar 파일이 프로젝트에 없어 선언을 그대로 두었습니다: `\g<n>`(\g<k>, systemPath \g<raw>). "
     r"jar를 Nexus에 올리고(\g<cmd>) 일반 의존성으로 바꿔 주세요."),
    (r"^system-scoped jar `(?P<n>[^`]+)` \((?P<k>\S+)\) should be installed into Nexus "
     r"\((?P<cmd>mvn install:install-file .+?)\) and declared as a normal dependency$",
     r"system scope jar를 Nexus에 올리고(\g<cmd>) 일반 의존성으로 선언해 주세요: `\g<n>`(\g<k>)."),
    (r"^merge conflicts: (?P<n>\d+) file\(s\) existed in more than one module with different content; the copy from the "
     r"first module in <modules> order was kept, the others are saved under (?P<d>\S+) — review: (?P<l>.+)$",
     r"모듈을 합칠 때 경로가 같고 내용이 다른 파일이 \g<n>개 있었습니다. <modules> 순서에서 앞선 모듈의 파일을 남기고 "
     r"나머지는 \g<d>에 저장했습니다. 확인할 파일: \g<l>"),
    (r"^declare a version for (?P<k>\S+) in (?P<p>\S+) or manage it in the parent — the as-is build did not resolve "
     r"one$",
     r"\g<p>의 \g<k>에 버전이 없습니다. 기존 빌드도 버전을 정하지 못했으니 버전을 적거나 부모 pom에서 관리해 주세요."),
    (r"^confirm (?P<k>\S+) (?P<v>\S+) in (?P<p>\S+): the as-is build did not resolve a version, so sbmig took the "
     r"newest release the repository has$",
     r"\g<p>에 적은 \g<k> \g<v> 버전을 확인해 주세요. 기존 빌드가 버전을 정하지 못해 sbmig가 저장소의 최신 릴리스를 "
     r"적었습니다."),
    # javax 시절 JSTL을 같은 pom에서 Jakarta JSTL로 바꿨거나 그대로 둔 줄(restructurer.py _drop_javax_jstl). 영어 문장을 바꾸면 함께 바꾼다
    (r"^javax-era JSTL replaced in (?P<p>`[^`]+`): (?P<l>`[^`]+`(?:, `[^`]+`)*) by (?P<api>`[^`]+`) and "
     r"(?P<impl>`[^`]+`)$",
     r"\g<p> 파일에서 javax 시절 JSTL(\g<l>)을 Jakarta JSTL(\g<api>, \g<impl>)로 바꿨습니다."),
    (r"^javax-era JSTL left in (?P<p>`[^`]+`): (?P<l>`[^`]+`(?:, `[^`]+`)*) \(the parent chain does not manage the "
     r"version of the Jakarta JSTL: replace it by hand\)$",
     r"\g<p> 파일의 javax 시절 JSTL(\g<l>)은 그대로 두었습니다. 부모 pom 체인이 Jakarta JSTL의 버전을 관리하지 않으니 "
     r"직접 바꿔 주세요."),
    # EAR, 합친 모듈, WAR overlay, 프로젝트 밖 모듈의 줄(restructurer.py). 회사 구성(APP/EAR, APP/BATCH)에서 자주 나온다
    (r"^EAR (?P<e>\S+) deployed (?P<web>\S+) at context root (?P<cr>\S+)(?: \(the maven-ear-plugin default\))?: run "
     r"(?P<b>\S+) as an executable WAR \(java -jar, embedded Tomcat\) with server\.servlet\.context-path=(?P=cr), or "
     r"deploy it as (?P<war>\S+)\.war on an external Tomcat$",
     lambda m: (f"EAR 모듈({m.group('e')})은 웹 모듈({m.group('web')})을 context root {m.group('cr')} 경로에 배포했습니다"
                + ("(maven-ear-plugin 기본값)" if "(the maven-ear-plugin default)" in m.group(0) else "")
                + f". {m.group('b')} 모듈을 실행 가능한 WAR로 실행한다면(java -jar, 내장 Tomcat) "
                f"server.servlet.context-path={m.group('cr')} 설정을 넣고, 외부 Tomcat에 배포한다면 파일 이름을 "
                f"{m.group('war')}.war로 바꿔 배포해 주세요.")),
    (r"^EAR (?P<e>\S+) deployed (?P<web>\S+) at context root (?P<cr>\S+)(?: \(the maven-ear-plugin default\))?: set "
     r"server\.servlet\.context-path=(?P=cr) for (?P<b>\S+) \(embedded Tomcat\) so the URLs stay the same$",
     lambda m: (f"EAR 모듈({m.group('e')})은 웹 모듈({m.group('web')})을 context root {m.group('cr')} 경로에 배포했습니다"
                + ("(maven-ear-plugin 기본값)" if "(the maven-ear-plugin default)" in m.group(0) else "")
                + f". URL이 바뀌지 않도록 {m.group('b')} 모듈(내장 Tomcat)에 server.servlet.context-path={m.group('cr')} "
                "설정을 넣어 주세요.")),
    (r"^EAR module (?P<e>\S+) also packaged the web module (?P<g>\S+), which is not part of this project: not carried — "
     r"deploy it separately \(it is no dependency of any generated module\)$",
     r"EAR 모듈(\g<e>)은 이 프로젝트에 없는 웹 모듈(\g<g>)도 함께 묶고 있었습니다. 이 웹 모듈은 옮기지 않았으니 따로 배포해 "
     r"주세요(sbmig가 만든 어느 모듈의 의존성도 아닙니다)."),
    (r"^module (?P<l>\S+) had main class(?:es)? (?P<c>.+?) \(a standalone batch\?\): merged into (?P<m>\S+) — run it "
     r"from the boot (?P<kind>WAR|jar)'s classpath or keep it as its own module$",
     r"\g<l> 모듈에 main 클래스(\g<c>)가 있었습니다(따로 실행하는 배치일 수 있습니다). 이 모듈은 \g<m> 모듈에 합쳤으니, "
     r"boot \g<kind>의 클래스패스로 실행하거나 별도 모듈로 남겨 주세요."),
    (r"^WAR module (?P<m>\S+) kept as-is \(still packaged as a WAR, not a dependency of (?P<b>\S+)\); embedded "
     r"deployment needs conversion \(move its web layer to a jar module or convert it to the boot-jar\)$",
     r"WAR 모듈(\g<m>)은 그대로 두었습니다(여전히 WAR로 패키징되며 \g<b> 모듈의 의존성이 아닙니다). 내장 Tomcat으로 "
     r"실행하려면 이 모듈의 웹 계층을 jar 모듈로 옮기거나 boot-jar로 바꿔야 합니다."),
    (r"^WAR overlay (?P<g>\S+) \((?P<pom>[^)]+)\) not carried: (?P<b>\S+) is an executable jar "
     r"\(layout\.jsp_boot_packaging: jar\) — copy the overlay's web content into (?P<d>\S+) or set "
     r"layout\.jsp_boot_packaging: war$",
     r"WAR overlay(\g<g>, \g<pom>)는 옮기지 않았습니다. \g<b> 모듈이 실행 가능한 jar이기 때문입니다"
     r"(layout.jsp_boot_packaging: jar). overlay의 웹 콘텐츠를 \g<d> 모듈로 복사하거나 layout.jsp_boot_packaging: war로 "
     r"설정해 주세요."),
    (r"^WAR overlay (?P<g>\S+) must be resolvable from the configured repositories: install it into the company Nexus "
     r"\(build\.settings_file mirror\) — it is not on Maven Central$",
     r"WAR overlay(\g<g>)는 설정된 저장소에서 받을 수 있어야 합니다. Maven Central에는 없으니 사내 Nexus"
     r"(build.settings_file의 미러)에 올려 주세요."),
    (r"^module (?P<m>\S+) \((?P<d>[^)]+)\) lives outside the project root and was not merged into (?P<c>\S+): migrate "
     r"it separately and install it into Nexus, or move it into the project — dependencies on it now resolve from the "
     r"repository$",
     r"모듈(\g<m>, \g<d>에 선언)은 프로젝트 루트 밖에 있어 \g<c> 모듈에 합치지 않았습니다. 따로 이관해 Nexus에 올리거나 "
     r"프로젝트 안으로 옮겨 주세요. 이 모듈에 대한 의존성은 이제 저장소에서 받습니다."),
    (r"^(?P<l>.+?) exist in both (?P<b>\S+) \(kept\) and (?P<c>\S+) \(merged modules\): the boot-jar copy wins at "
     r"runtime and the comp-jar settings are not read — merge them into the boot-jar file$",
     r"같은 이름의 설정 파일이 \g<b> 모듈(남긴 쪽)과 \g<c> 모듈(합친 모듈)에 함께 있습니다: \g<l>. 실행할 때는 boot-jar "
     r"쪽 파일이 쓰이고 comp-jar 쪽 설정은 읽히지 않으니 boot-jar 파일로 합쳐 주세요."),
    (r"^Spring Cloud is used but neither the parent chain nor the project manages (?P<k>\S+), and "
     r"knowledge/config/spring_cloud_bom\.yml pairs no train with Spring Boot (?P<v>\S+): import the matching train in "
     r"(?P<f>\S+)$",
     r"Spring Cloud를 쓰지만 부모 pom 체인도 프로젝트도 \g<k> 버전을 관리하지 않고, knowledge/config/spring_cloud_bom.yml에도 "
     r"Spring Boot \g<v> 버전에 맞는 릴리스 트레인이 없습니다. \g<f>에서 맞는 트레인을 import해 주세요."),
    # 프로젝트 pom이 가진 Spring Cloud BOM import를 목표 Boot에 맞춘 줄. restructurer.py의 문구를 바꾸면 함께 바꾼다
    (r"^Spring Cloud BOM import (?P<k>\S+) removed from (?P<f>\S+): the parent (?P<p>\S+) manages Spring Cloud; "
     r"property (?P<n>\S+) removed \(only that import used it\)$",
     r"부모 pom(\g<p>)이 Spring Cloud 버전을 관리하므로 \g<f> 파일의 Spring Cloud BOM import(\g<k>)를 지웠습니다. "
     r"그 import만 쓰던 속성(\g<n>)도 지웠습니다."),
    (r"^Spring Cloud BOM import (?P<k>\S+) removed from (?P<f>\S+), but the train of the parent (?P<p>\S+) can "
     r"still be overridden by (?P<l>.+): remove that definition$",
     r"\g<f> 파일의 Spring Cloud BOM import(\g<k>)를 지웠습니다. 하지만 부모 pom(\g<p>)이 정하는 트레인을 다음 정의가 "
     r"아직 덮어쓸 수 있습니다: \g<l>. 이 정의를 지워 주세요."),
    (r"^the Spring Cloud train of the parent (?P<p>\S+) can be overridden by (?P<l>.+): the migration does not edit "
     r"profiles; remove that definition$",
     r"부모 pom(\g<p>)이 정하는 Spring Cloud 트레인을 다음 정의가 덮어쓸 수 있습니다: \g<l>. 이관은 profile을 고치지 "
     r"않으니 이 정의를 지워 주세요."),
    (r"^the Spring Cloud BOM import in profile (?P<i>\S+) of (?P<f>\S+) keeps the train (?P<t>\S+), while (?P<w>.+?) "
     r"is the train for this run's Spring Boot there: the migration does not edit profiles; align it before that "
     r"profile is used$",
     r"\g<f> 파일의 profile(\g<i>) 안에 있는 Spring Cloud BOM import는 트레인(\g<t>)을 그대로 씁니다. 이번 실행의 "
     r"Spring Boot에 맞는 트레인은 \g<w> 버전입니다. 이관은 profile을 고치지 않으니, 그 profile을 쓰기 전에 맞춰 주세요."),
    (r"^Spring Cloud BOM import (?P<k>\S+) removed from (?P<f>\S+): the parent (?P<p>\S+) manages Spring Cloud$",
     r"부모 pom(\g<p>)이 Spring Cloud 버전을 관리하므로 \g<f> 파일의 Spring Cloud BOM import(\g<k>)를 지웠습니다."),
    (r"^the Spring Cloud train (?P<t>\S+) in (?P<f>\S+) was not made for Spring Boot (?P<v>\S+), and "
     r"knowledge/config/spring_cloud_bom\.yml knows no released train for it: check the Spring Cloud compatibility "
     r"before the first start$",
     r"\g<f> 파일의 Spring Cloud 트레인(\g<t>)은 Spring Boot \g<v> 버전용으로 나온 것이 아니고, "
     r"knowledge/config/spring_cloud_bom.yml에도 이 버전에 맞는 정식 트레인이 없습니다. 처음 실행하기 전에 Spring Cloud "
     r"호환성을 확인해 주세요."),
    # 부모 체인이 레시피와 다른 메이저의 Boot를 관리할 때의 줄. sbmig/build/target_boot.py의 문구를 바꾸면 함께 바꾼다
    (r"^the parent chain manages Spring Boot (?P<v>\S+) \((?P<r>\S+)\) while the recipes of this sbmig migrate to "
     r"Spring Boot (?P<m>\S+): the result mixes the two; raise the parent to Spring Boot \S+ \(or update sbmig\) "
     r"before the result is used$",
     r"사내 부모 pom 체인(\g<r>)은 Spring Boot \g<v> 버전을 관리하는데, 이 sbmig의 레시피는 Spring Boot \g<m> 버전으로 "
     r"이관합니다. 결과물에 두 버전이 섞이니, 결과물을 쓰기 전에 부모 pom을 Spring Boot \g<m> 버전으로 올리거나 sbmig를 "
     r"갱신해 주세요."),
    # forward 뒤 응답을 열어 두는 빈의 줄. sbmig/restructure/restructurer.py의 문구를 바꾸면 함께 바꾼다
    (r"^(?:the embedded Tomcat is told by the generated (?P<cls>\S+) not to finish the response after a forward, "
     r"because web\.xml registers filter\(s\) (?P<f>.+?) that may write after the chain \(Tomcat 11 would send an "
     r"empty page\)|the class that keeps the embedded Tomcat from finishing the response after a forward was NOT "
     r"generated, because \S+ and \S+ are both taken in (?P<pkg>\S+): web\.xml registers filter\(s\) (?P<f2>.+?) that "
     r"may write after the chain \(Tomcat 11 would send an empty page\); add a @Bean TomcatContextCustomizer returning "
     r"context -> context\.setSuspendWrappedResponseAfterForward\(false\) under @ConditionalOnClass\(name = "
     r"\"org\.springframework\.boot\.tomcat\.TomcatContextCustomizer\"\))(?P<ext>; on an external Tomcat 11 (?:the WAR's META-INF/context\.xml sets "
     r"suspendWrappedResponseAfterForward=\"false\"|add suspendWrappedResponseAfterForward=\"false\" to the <Context> of "
     r"the application's own (?P<own>\S+)) \(a Host with deployXML=\"false\" ignores it: set it in the server's own "
     r"context configuration\))?$", _keep_open_ko),
    # 생성한 forward 뒤 응답 유지 클래스가 실행이 쓴 그대로가 아닌 줄. sbmig/loop/webxml_disabled.py의 문구를 바꾸면 함께 바꾼다
    (r"^the generated `(?P<p>[^`]+)` is no longer as the run wrote it \(changed or removed\): filters registered from "
     r"web\.xml that write after the chain may send empty pages under java -jar; put it back as generated$",
     r"forward 뒤에도 응답을 닫지 않게 하려고 만든 생성 클래스(`\g<p>`)가 만든 뒤에 바뀌었거나 지워졌습니다. "
     r"web.xml에서 등록한 필터 가운데 다음 단계 뒤에 화면을 쓰는 필터가 java -jar에서 빈 화면을 보낼 수 "
     r"있으니, 생성된 그대로 되돌려 주세요."),
    # 생성한 JSP 매핑 클래스와 생성한 context.xml이 실행이 쓴 그대로가 아닌 줄. webxml_disabled.py의 문구와 같이 바꾼다
    (r"^the generated `(?P<p>[^`]+)` is no longer as the run wrote it \(changed or removed\): the project's servlet "
     r"mapped to \*\.jsp / \*\.jspx may not be called under java -jar; put it back as generated$",
     r"프로젝트 서블릿이 JSP 주소를 받게 하려고 만든 생성 클래스(`\g<p>`)가 만든 뒤에 바뀌었거나 지워졌습니다. "
     r"java -jar에서 `*.jsp`, `*.jspx`에 매핑한 프로젝트 서블릿이 호출되지 않을 수 있으니, 생성된 그대로 "
     r"되돌려 주세요."),
    (r"^the generated `(?P<p>[^`]+)` is no longer as the run wrote it \(changed or removed\): an external Tomcat 11 may "
     r"finish the response after a forward, so filters registered from web\.xml that write after the chain may send "
     r"empty pages there; put it back as generated$",
     r"외부 Tomcat 11에서 쓰도록 만든 생성 파일(`\g<p>`)이 만든 뒤에 바뀌었거나 지워졌습니다. 외부 "
     r"Tomcat 11이 forward 뒤에 응답을 마쳐서, web.xml에서 등록한 필터 가운데 다음 단계 뒤에 화면을 쓰는 필터가 빈 화면을 "
     r"보낼 수 있으니, 생성된 그대로 되돌려 주세요."),
    # 생성 클래스에서 forward 뒤 응답을 열어 두는 빈이 사라진 줄. sbmig/loop/webxml_disabled.py의 문구를 바꾸면 함께 바꾼다
    (r"^the generated `(?P<p>[^`]+)` no longer keeps the embedded Tomcat from finishing the response after a forward "
     r"\(bean `(?P<b>[^`]+)` is gone\): filters registered from web\.xml that write after the chain may send empty "
     r"pages; restore the bean$",
     r"생성 클래스(`\g<p>`)에 forward 뒤에도 응답을 닫지 않게 하는 빈(`\g<b>`)이 없습니다. web.xml에서 등록한 필터 가운데 "
     r"다음 단계 뒤에 화면을 쓰는 필터가 빈 화면을 보낼 수 있으니 이 빈을 되살려 주세요."),
    # 라이브러리 설정 파일이 가리켜서 웹 경로를 그대로 둔 JSP의 줄. sbmig/restructure/restructurer.py의 문구를 바꾸면 함께 바꾼다
    (r"^(?P<n>\d+) JSP\(s\) under (?P<tops>`/WEB-INF/[^`]+`(?:, `/WEB-INF/[^`]+`)*) keep their web path in "
     r"(?P<front>\S+): the library configuration `(?P<lib>[^`]+)` names a path there, so the whole folder stays where "
     r"it was \(the file was copied to its web path unchanged\)$",
     r"라이브러리 설정 파일(`\g<lib>`)이 \g<tops> 안의 경로를 가리키므로 이 폴더는 통째로 웹 경로를 그대로 두었습니다. "
     r"그 아래 JSP \g<n>개는 \g<front> 모듈에서도 같은 웹 경로에 있습니다. 설정 파일은 바꾸지 않고 같은 웹 경로에 "
     r"복사했습니다."),
    # 프로젝트 서블릿이 *.jsp를 받게 한 줄과 그러지 못한 줄. restructurer.py jsp_mapping_followup의 문구를 바꾸면 함께 바꾼다
    (r"^web\.xml maps the servlets? (?P<names>`[^`]+`(?:, `[^`]+`)*) to (?P<pats>`[^`]+`(?:, `[^`]+`)*); Spring Boot's "
     r"embedded Tomcat holds (?:that pattern|those patterns) for its own JSP servlet and would silently ignore the "
     r"project's mapping: sbmig added `(?P<cls>[^`]+)` so that the project's (?:servlet answers|servlets answer) "
     r"(?:`[^`]+`(?:, `[^`]+`)*) as on Tomcat \(the embedded JSP engine then compiles no page reached through "
     r"(?:that pattern|those patterns), forwards included, as on the as-is server\)$",
     r"web.xml이 프로젝트 서블릿(\g<names>)을 \g<pats> 패턴에 매핑합니다. Spring Boot 내장 Tomcat은 이 패턴을 자체 JSP "
     r"서블릿에 쓰고 있어서 프로젝트의 매핑을 경고 없이 무시합니다. 그래서 sbmig가 클래스(`\g<cls>`)를 추가해, 기존 "
     r"Tomcat에서처럼 프로젝트 서블릿이 이 패턴을 받게 했습니다. 이제 이 패턴에 맞는 주소는 forward를 포함해 내장 JSP "
     r"엔진이 컴파일하지 않습니다. 기존 서버에서도 같았습니다."),
    (r"^web\.xml maps the servlets? (?P<names>`[^`]+`(?:, `[^`]+`)*) to (?P<pats>`[^`]+`(?:, `[^`]+`)*), but no class was "
     r"added to let the project's (?:servlet|servlets) take (?:that pattern|those patterns) from the embedded server's own "
     r"JSP servlet \((?P<why>.+)\): "
     r"under java -jar the project's mapping is ignored and the JSP servlet answers these addresses; mark the embedded "
     r"JSP servlet replaceable \(Tomcat: `setOverridable\(true\)` on the context's `jsp` wrapper\) or deploy the WAR "
     r"to an external Tomcat$", lambda m: _jsp_mapping_missing_ko(m)),
    # WEB-INF 아래 JSP의 자리를 지킨 줄. sbmig/restructure/webinf_refs.py keep_line의 문구를 바꾸면 함께 바꾼다
    (r"^(?P<n>\d+) JSP\(s\) under /WEB-INF/ keep the web paths they had in (?P<front>\S+) and were not moved to "
     r"/WEB-INF/jsp/: (?P<rest>the .+)$", lambda m: _webinf_keep_ko(m)),
    # 생성한 등록 클래스에서 결과에서 확인하지 못한 web.xml 등록의 줄. sbmig/loop/webxml_disabled.py의 문구를 바꾸면 함께 바꾼다
    (r"^web\.xml (?P<kind>filter|servlet|listener) `(?P<name>[^`]+)` \(`(?P<cls>[^`]+)`\) is NOT registered in the "
     r"result: (?:no @Bean method of `(?P<path>[^`]+)` creates it any more|its bean method `(?P<bm>[^`]+)` in "
     r"`(?P<path2>[^`]+)` (?P<what>disables it \(setEnabled\(false\)\)|returns null)); (?:(?P<again>register it again as web\.xml "
     r"declared it)|(?P<unknown>the library that provides it is not known; find that library, obtain its Jakarta "
     r"build, declare it and restore the bean)|library `(?P<lib>[^`]+)`(?P<none>: no Jakarta build was found in the "
     r"repositories sbmig asked)?; (?:obtain `(?P<since>[^`]+)` \(its first Jakarta release\), declare it and restore "
     r"the bean|obtain a Jakarta build of `(?P<key>[^`]+)` or a replacement, declare it and restore the bean))$",
     _webxml_disabled_ko),
    (r"^web\.xml (?P<kind>filter|servlet|listener) `(?P<name>[^`]+)` \(`(?P<cls>[^`]+)`\): sbmig could not confirm "
     r"that the result registers it \((?:the generated class `(?P<path>[^`]+)` (?P<why>is not in the result|could not be "
     r"read)|its bean method `(?P<bean>[^`]+)` is gone and the class is created outside a @Bean method|its bean method "
     r"`(?P<cbean>[^`]+)` carries @(?P<ann>\w+), so the configuration decides)\); check that "
     r"the application registers it$", _webxml_unconfirmed_ko),
    (r"^web\.xml (?P<kind>filter|servlet|listener) `(?P<name>[^`]+)` \(`(?P<cls>[^`]+)`\) is registered in the result "
     r"but cannot run: (?:library `(?P<lib>[^`]+)`|its library) is built on javax\.servlet; before the application is "
     r"started, obtain a Jakarta build of (?:`[^`]+`|it) or a replacement and declare it, or remove the registration$",
     _webxml_cannot_run_ko),
    (r"^web\.xml (?P<kind>filter|servlet|listener) `(?P<name>[^`]+)` \(`(?P<cls>[^`]+)`\) runs on a library whose "
     r"version this run changed: `(?P<old>[^`]+)` → `(?P<new>[^`]+)`(?P<major>; a major upgrade — operator check)?; "
     r"check its configuration and the pages it serves on the new version$", _webxml_changed_ko),
    # 재구성이 합친 모듈 폴더에 남겨 둔 파일의 인수인계 줄. sbmig/restructure/restructurer.py의 문구를 바꾸면 함께 바꾼다
    (r"^files kept in (?P<top>.+?), outside the migrated build: (?P<n>\d+) files?, e\.g\. (?P<l>.+?)"
     r"(?:; the automatic conversion had already changed (?P<m>\d+) of them)?$", _left_in_place_ko),
    # 모듈 밖 폴더를 모듈로 옮긴 인수인계 줄. sbmig/restructure/normalize.py의 문구를 바꾸면 함께 바꾼다
    (r"^layout normalized: (?P<m>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) built its artifact from folders of the upload outside the module "
     r"\((?P<tops>.+?)\); before the migration (?P<n>\d+) file\(s\) were taken from them into the module "
     r"\((?P<items>.+?)\)(?:; (?P<c>\d+) copied under another name the artifact used)?, and the as-is (?P<a>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) "
     r"rebuilt from that layout held the same (?P<e>\d+)(?: of (?P<of>\d+))? entries(?:; in the result (?P<placed>\d+) of them are in "
     r"(?P<nf>\d+) folder\(s\), listed in the section \"Layout normalisation\")?"
     r"(?:; where they are in the result (?P<unknown>could not be determined))?"
     r"(?:; (?P<upg>\d+) of them were replaced by the framework upgrade \(listed under \"Removed files\" in the "
     r"section \"Framework upgraded\"\))?"
     r"(?:; (?P<jars>\d+) of them were jar files removed after the final build because the build takes the same libraries "
     r"from the repository)?"
     r"(?:; (?P<miss>\d+) of them are not in the result under their own content)?$", _norm_done_ko),
    (r"^layout normalized: removed from the upload's (?P<p>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) because it read from outside the module: "
     r"(?P<label>.+?), which (?P<did>compiled .+?); the standard build now compiles the module's own `src/main/java` "
     r"instead(?:; its settings (?P<carried>.+) now stand in the compiler plugin's own configuration)?$", _norm_compile_ko),
    (r"^layout normalized: removed from the upload's (?P<p>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)): the file "
     r"filters (?P<f>.+?) of (?P<label>.+?) were not kept: they only applied to the folders it compiled, and the files "
     r"they left out stay where they are$",
     lambda m: (f"올린 프로젝트의 {m.group('p')}에서 지운 실행 {_norm_label_ko(m.group('label'))}의 파일 거르기 "
                f"설정({_norm_list_ko(m.group('f'))})은 컴파일러 플러그인 설정으로 옮기지 않았습니다. 그 실행이 컴파일하던 "
                "폴더에만 걸리던 설정이고, 그 설정이 빼던 파일은 옮기지 않고 그대로 두었습니다.")),
    (r"^layout normalized: in the upload's (?P<p>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) the compiler plugin's own "
     r"(?P<names>.+?) now hold the values of the removed (?P<label>.+?), which was the only execution that compiled; "
     r"the values they replaced applied to no compile step$",
     lambda m: (f"올린 프로젝트의 {m.group('p')}에서 컴파일러 플러그인 설정({_norm_list_ko(m.group('names'))})을 지운 "
                f"실행 {_norm_label_ko(m.group('label'))}의 값으로 바꿨습니다. 컴파일하던 실행은 그 실행 하나뿐이었고, "
                "바꾸기 전 값은 어떤 컴파일에도 쓰이지 않았습니다.")),
    (r"^layout normalized: removed from the upload's (?P<p>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)): (?P<label>.+?), which had switched Maven's "
     r"standard copy of `src/main/resources` off; the files placed there are packaged by it now$",
     lambda m: (f"올린 프로젝트의 {m.group('p')}에서 Maven 기본 리소스 복사(`src/main/resources`)를 끄던 실행을 "
                f"지웠습니다. 지운 실행: {_norm_label_ko(m.group('label'))}. 그 폴더로 옮긴 파일은 이제 이 복사로 "
                "산출물에 들어갑니다.")),
    (r"^layout normalized: the removed (?P<label>.+?) also copied (?P<n>\d+) upload file\(s\) into "
     r"(?P<f>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)), which the module (?P<m>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) packages; the normalised "
     r"build does not, so add them to that module where it is still built \(entry, upload file\): "
     r"(?P<files>.+?)(?P<full>; the full list is in the section \"Layout normalisation\")?$",
     lambda m: (f"지운 실행: {_norm_label_ko(m.group('label'))}. 이 실행은 올린 프로젝트의 파일 {m.group('n')}개를 "
                f"{m.group('m')} 모듈이 산출물로 묶는 폴더({m.group('f')})에도 복사했습니다. 정리한 빌드는 이 파일을 "
                "그 폴더에 복사하지 않으니, 그 모듈을 계속 빌드한다면 이 파일을 그 모듈에 넣어 주세요. 산출물 안 "
                f"경로와 올린 파일: {_norm_list_ko(m.group('files'))}."
                + (" 전체 목록은 「모듈 밖 폴더 정리」 절에 있습니다." if m.group("full") else ""))),
    (rf"^layout normalized: the project as uploaded did not compile here \({_NORM_CAUSE}\), so its "
     r"(?P<n>\d+) source file\(s\) were moved by the compiler's source folder and its classes were not compared"
     r"(?:; the (?P<k>\d+) `\.java` file\(s\) the as-is artifact held as copies of them are not packaged any more)?"
     r"; (?:every other file of the artifact is the same|the other files of the artifact were compared, and "
     r"what differs is told separately)(?:; moved: (?P<files>.+))?$", _norm_uncompiled_ko),
    (r"^layout normalized: (?P<n>\d+) `\.java` file\(s\) that the as-is (?P<a>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) held beside the classes "
     r"compiled from them are not packaged any more \(their classes are, and the files are the module's sources "
     r"now\): (?P<files>.+)$",
     lambda m: (f"원래 산출물({m.group('a')})이 컴파일한 클래스 옆에 함께 넣던 `.java` 파일 {m.group('n')}개는 이제 "
                "산출물에 넣지 않습니다. 클래스는 그대로 들어가고, 이 파일은 모듈의 소스가 되었습니다"
                f"({_norm_list_ko(m.group('files'))}).")),
    (r"^layout normalized: removed from the upload's (?P<p>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) because it read from outside the module: "
     r"(?P<label>.+?); what (?P<tasks>.+?) took from outside the module now comes from the module's standard folders "
     r"through the standard build(?:; no longer run: (?P<gone>.+))?$", _norm_antrun_ko),
    (r"^layout normalized: removed from the upload's (?P<p>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)): (?P<label>.+?) also ran these tasks, which no "
     r"longer run: (?P<gone>.+)$",
     lambda m: (f"올린 프로젝트의 {m.group('p')}에서 지운 실행 {_norm_label_ko(m.group('label'))}의 작업 가운데 "
                f"다음 작업은 더는 실행하지 않습니다: {_norm_tasks_ko(m.group('gone'))}.")),
    (r"^layout normalized: removed from the upload's (?P<p>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) because it read from outside the module: "
     r"(?P<label>.+?), which (?P<did>.+?); the standard build now uses the module's standard folders instead$",
     lambda m: (f"올린 프로젝트의 {m.group('p')}에서 모듈 밖 폴더를 쓰던 실행을 지웠습니다. 지운 실행: "
                f"{_norm_label_ko(m.group('label'))}, 하던 일: {m.group('did')}. 이제 Maven 표준 빌드가 모듈의 표준 "
                "폴더를 씁니다.")),
    (r"^layout normalized: removed from the upload's (?P<p>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) because it pointed outside the module: "
     r"(?P<w>.+); the standard build now takes those files from the module's standard folders$",
     lambda m: (f"올린 프로젝트의 {m.group('p')}에서 모듈 밖을 가리키던 설정({m.group('w')})을 지웠습니다. 그 파일은 이제 "
                "Maven 표준 빌드가 모듈의 표준 폴더에서 가져옵니다.")),
    (r"^layout normalized: removed from the upload's (?P<p>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)): (?P<label>.+?), which had switched Maven's "
     r"standard compile step off$",
     lambda m: (f"올린 프로젝트의 {m.group('p')}에서 Maven 기본 컴파일을 끄던 실행을 지웠습니다. 지운 실행: "
                f"{_norm_label_ko(m.group('label'))}.")),
    (r"^layout normalized: removed from the upload's (?P<p>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)): the (?P<a>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) entry, empty now$",
     r"올린 프로젝트의 \g<p>에서 비게 된 플러그인 항목(\g<a>)을 지웠습니다."),
    (r"^layout normalized: removed from the upload's (?P<p>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)): the properties only the removed parts used: "
     r"(?P<files>.+)$",
     lambda m: f"올린 프로젝트의 {m.group('p')}에서 지운 설정만 쓰던 속성을 지웠습니다: {_norm_props_ko(m.group('files'))}."),
    (r"^layout normalized: the upload's (?P<t>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) was replaced by the upload's (?P<s>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)), which is what the "
     r"as-is artifact held; the replaced file is saved in the run folder as (?P<v>(?:`[^`]*`|``(?:[^`]|`(?!`))+``|```.+?```))$",
     r"올린 프로젝트의 \g<t> 파일은 원래 산출물에 들어 있던 \g<s> 파일로 바꿨습니다. 바꾸기 전 파일은 실행 폴더의 \g<v>에 "
     r"저장했습니다."),
    (r"^layout normalized: (?P<n>\d+) file\(s\) of the upload folder (?P<top>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) that the as-is artifacts did not "
     r"hold stay where they were, in the upload and in the result: (?P<files>.+)$",
     lambda m: (f"올린 프로젝트의 {m.group('top')} 폴더에서 원래 산출물에 들어 있지 않던 파일 {m.group('n')}개는 그 폴더에 "
                f"그대로 있습니다. 결과에도 같은 경로에 있습니다({_norm_list_ko(m.group('files'))}). 이관한 빌드에는 "
                "들어가지 않습니다.")),
    (rf"^layout normalized: (?P<n>\d+) file\(s\) were copied into (?P<m>{_NORM_CS}), not moved, because the project's "
     r"git ignore rules hide them; the originals stay where they were: (?P<files>.+)$",
     lambda m: (f"{m.group('m')} 모듈로 옮기면서 파일 {m.group('n')}개는 복사했습니다. 프로젝트의 `.gitignore` 규칙에 걸려 "
                "git에 올라가지 않은 파일이라 원래 위치에도 그대로 있습니다: "
                f"{_norm_list_ko(m.group('files'))}.")),
    (rf"^layout normalized: the upload's (?P<p>{_NORM_CS}) no longer assembles the EAR: (?P<n>\d+) `maven-ear-plugin` "
     r"execution\(s\) were removed, because the rebuild from the new layout stopped there\."
     r"(?: The EAR's own files came from a copy step that read from outside the module; they stay in (?P<f>.+?)\.)? "
     rf"Everything that was compared with the as-is artifact is in (?P<a>{_NORM_CS}), which the module still builds$",
     lambda m: (f"올린 프로젝트의 {m.group('p')}에서 EAR를 만들던 `maven-ear-plugin` 실행 {m.group('n')}개를 지웠습니다. 파일을 옮긴 "
                "뒤에는 이 실행에서 빌드가 멈췄기 때문입니다. 이제 이 모듈은 EAR를 만들지 않습니다."
                + (" EAR에만 들어가던 파일은 모듈 밖 폴더를 읽던 복사 작업이 넣고 있었고, 원래 위치에 그대로 있습니다"
                   f"({_norm_list_ko(m.group('f'))})." if m.group("f") else "")
                + f" 원래 산출물과 비교한 파일은 모두 이 모듈이 계속 만드는 {m.group('a')} 안에 있습니다.")),
    (rf"^layout normalized: (?P<n>\d+) `<systemPath>` value\(s\) in the upload's (?P<p>{_NORM_CS}) were changed to name the "
     r"files in (?P<f>.+?), where those files were taken before the migration"
     r"(?:; (?P<k>\d+) file\(s\) were copied into (?P<kf>.+?), not moved, because a `<systemPath>` in another pom or in a "
     r"profile names the original)?$",
     lambda m: (f"올린 프로젝트의 {m.group('p')}에 있는 `<systemPath>` {m.group('n')}개는 이관 전에 옮긴 파일의 새 위치"
                f"({_norm_list_ko(m.group('f'))})로 바꿨습니다."
                + (_norm_kept_ko(m.group("k"), m.group("kf")) if m.group("k") else ""))),
    (r"^layout normalized: (?P<k>\d+) file\(s\) were copied into (?P<kf>.+?), not moved, because a `<systemPath>` in another "
     r"pom or in a profile names the original$",
     lambda m: _norm_kept_ko(m.group("k"), m.group("kf")).strip()),
    (r"^layout normalized: the Ant file (?P<f>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) names folders and files of the upload that were moved "
     r"\((?P<files>.+)\): that Ant build no longer works$",
     lambda m: (f"Ant 파일 {m.group('f')} 안의 경로({_norm_list_ko(m.group('files'))})는 올린 프로젝트에서 옮긴 폴더와 "
                "파일을 가리킵니다. 이 Ant 빌드는 이제 동작하지 않습니다.")),
    (r"^layout not normalized: (?P<m>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) builds its artifact from folders outside the module; moving those "
     r"files into the module was tried and undone \((?P<why>(?s:.+))\); the run goes on with the layout as uploaded$",
     _norm_undone_ko),
    # 그 파일들을 옮기지 못해 멈춘 실행의 중단 사유(normalize.stop_reason)
    (rf"^(?P<m>{_NORM_CS}) builds its artifact from folders outside the module, and those files could not be moved into "
     r"it: (?P<why>(?s:.+))$", _norm_stop_ko),
    (rf"^(?P<m>{_NORM_CS}) builds from its own folders now, but the artifact rebuilt from them is not the same as the "
     r"original: (?P<why>.+)\. Check these files in the result\.$", _norm_differs_ko),
    (r"^layout not normalized: (?:(?P<m>(?:`[^`]+`|``(?:[^`]|`(?!`))+``|```.+?```)) builds|a module builds) its artifact from folders outside the "
     r"module, and the files were not moved: (?P<why>(?s:.+))$", _norm_refused_ko),
    (r"^main class (?P<c>\S+) is kept at (?P<p>.+?), outside the migrated build: the migrated build does not "
     r"include it$",
     r"\g<p> 파일은 이관한 빌드 밖에 그대로 둔 main 클래스(`\g<c>`)입니다. 이관한 빌드에는 들어가지 않습니다."),
    (r"^main class (?P<c>\S+) is at (?P<p>.+?), outside the modules of the migrated build: the migrated build does "
     r"not include it$",
     r"\g<p> 파일은 모듈 밖에 있는 main 클래스(`\g<c>`)라 이관한 빌드에 들어가지 않습니다."),
    (r"^pom-packaging module (?P<m>.+?) has a src/ directory Maven never compiled; not merged — left in place at "
     r"(?P<p>.+)$",
     r"pom 패키징 모듈 \g<m>의 src/ 폴더는 Maven이 컴파일한 적이 없어 합치지 않고 \g<p>에 그대로 두었습니다."),
    # 모듈이 하나인 Boot 앱을 나눈 뒤의 인수인계 줄. sbmig/restructure/restructurer.py의 boot split 문구를 바꾸면 함께 바꾼다
    ((r"^boot split: (?P<n>\d+) class\(es\) that use the application class (?P<cls>.+?) moved with it to (?P<b>\S+) "
      r"\((?P<l>.+)\) because (?P<c>\S+) cannot depend on the boot module — check that they belong there$"),
     r"애플리케이션 클래스(\g<cls>)를 사용하는 클래스 \g<n>개를 함께 \g<b> 모듈로 옮겼습니다(\g<l>). \g<c> 모듈은 boot "
     r"모듈을 참조할 수 없기 때문입니다. 이 클래스들이 그 모듈에 있어도 되는지 확인해 주세요."),
    ((r"^boot split: the component scan of (?P<p>\S+) \(the package of (?P<a>\S+)\) does not reach (?P<n>\d+) "
      r"package\(s\) of (?P<c>\S+) \((?P<l>.+)\) — check how the application registered their beans before the split "
      r"\(it was the same scan\) and that it still does$"),
     r"\g<c> 모듈의 패키지 \g<n>개(\g<l>)는 애플리케이션 클래스(\g<a>)가 있는 \g<p> 패키지 밖에 있어 기본 컴포넌트 스캔에 "
     r"들어가지 않습니다. 나누기 전에도 스캔 범위는 같았으니, 이 클래스들을 어떻게 빈으로 등록했는지와 지금도 그대로 "
     r"등록되는지 확인해 주세요."),
    ((r"^boot split: (?P<n>\d+) source\(s\) read web files by a file path \(getRealPath / src/main/webapp: (?P<l>.+)\); "
      r"the web files now come from the (?P<w>\S+) jar, where no such path exists — read them as classpath resources$"),
     r"소스 \g<n>개가 웹 파일을 파일 경로로 읽습니다(getRealPath / src/main/webapp: \g<l>). 웹 파일은 이제 \g<w> jar 안에 "
     r"있어 그런 경로가 없으니 클래스패스 자원으로 읽도록 바꿔 주세요."),
    # 참조가 없어 선언하지 않은 jar의 줄. sbmig/restructure/bundled_jars.py의 unused_jar_followup을 바꾸면 함께 바꾼다
    ((r"^bundled jar `(?P<n>[^`]+)` is referenced by no source / JSP / XML / properties file — not declared \(add it by "
      r"hand if a runtime needs it\)$"),
     r"프로젝트에 포함된 jar `\g<n>` 파일은 어느 소스 / JSP / XML / properties 파일에서도 참조하지 않아 pom에 선언하지 "
     r"않았습니다(실행에 필요하면 직접 추가해 주세요)."),
    # 저장소에 없고 intake.unknown_jar가 skip이어서 추가하지 않은 jar(fixloop)
    ((r"^bundled jar `(?P<n>[^`]+)` provides package `(?P<k>[^`]+)` needed by `(?P<p>[^`]+)` but is not in the repository "
      r"and intake\.unknown_jar is skip — declare it as a Maven dependency \(publish it to Nexus first\)$"),
     r"프로젝트에 포함된 jar `\g<n>` 파일이 `\g<p>`에 필요한 패키지(`\g<k>`)를 제공하지만, 저장소에 없고 "
     r"intake.unknown_jar가 skip이어서 추가하지 않았습니다. Nexus에 올린 뒤 Maven 의존성으로 선언해 주세요."),
    # 웹 루트를 옮긴 뒤 남은 WEB-INF/lib, classes, META-INF 파일의 줄. system_jars.webinf_left_followup을 바꾸면 함께 바꾼다
    ((r"^(?P<k>\d+) file\(s\) under WEB-INF/lib, WEB-INF/classes or META-INF stay in (?P<d>.+?) \(not packaged\): "
      r"jar\(s\) (?P<j>.+?) — sbmig wires a bundled jar into its module pom when a build error needs it \(`sbmig-bundled`\), "
      r"declare the others as Maven dependencies; move the classes into src/main/java$"),
     (r"WEB-INF/lib, WEB-INF/classes, META-INF 아래 파일 \g<k>개가 \g<d> 폴더에 남아 있습니다(패키징에 포함되지 않습니다). "
      r"jar: \g<j>. 빌드 오류에 필요한 jar는 sbmig가 모듈 pom에 추가합니다(`sbmig-bundled`). 나머지 jar는 Maven 의존성으로 "
      r"선언하고, 클래스는 src/main/java로 옮겨 주세요.")),
    ((r"^(?P<k>\d+) file\(s\) under WEB-INF/lib, WEB-INF/classes or META-INF stay in (?P<d>.+?) \(not packaged\): "
      r"jar\(s\) (?P<j>.+?) — sbmig wires a bundled jar into its module pom when a build error needs it \(`sbmig-bundled`\), "
      r"declare the others as Maven dependencies$"),
     (r"WEB-INF/lib, WEB-INF/classes, META-INF 아래 파일 \g<k>개가 \g<d> 폴더에 남아 있습니다(패키징에 포함되지 않습니다). "
      r"jar: \g<j>. 빌드 오류에 필요한 jar는 sbmig가 모듈 pom에 추가합니다(`sbmig-bundled`). 나머지 jar는 Maven 의존성으로 "
      r"선언해 주세요.")),
    ((r"^(?P<k>\d+) file\(s\) under WEB-INF/lib, WEB-INF/classes or META-INF stay in (?P<d>.+?) \(not packaged\): "
      r"declare the jars as Maven dependencies / move the classes into src/main/java$"),
     (r"WEB-INF/lib, WEB-INF/classes, META-INF 아래 파일 \g<k>개가 \g<d> 폴더에 남아 있습니다(패키징에 포함되지 않습니다). "
      r"jar는 Maven 의존성으로 선언하고, 클래스는 src/main/java로 옮겨 주세요.")),
    ((r"^sources outside the Maven reactor: (?P<counts>.+?) lie outside the modules' source roots \((?P<dirs>.+?)\) and "
      r"are not built or migrated — check whether they belong to the application \(a stale copy, a tool, or sources the "
      r"as-is build reached in another way\)$"),
     (r"Maven reactor 밖에 소스가 있습니다. 모듈의 소스 루트 밖에 있는 소스(\g<counts>; \g<dirs>)는 빌드와 전환에서 빠졌습니다. "
      r"애플리케이션에 속한 파일인지 확인해 주세요(오래된 복사본, 도구, 기존 빌드가 다른 방법으로 쓰던 소스일 수 있습니다).")),
    (r'^operator checks: (?P<n>\d+) major upgrade\(s\) — see "Operator checks" above$',
     r"메이저 버전을 올린 변경이 \g<n>건 있습니다. 「운영자 확인 필요」를 봐 주세요."),
    (r"^(?P<n>\d+) cluster\(s\) blocked — see Blocked$", r"진행하지 않은 항목이 \g<n>건 있습니다. 「진행하지 않은 항목」을 봐 주세요."),
    (r"^(?P<n>\d+) unresolved error\(s\) — see Error list$",
     r"해결하지 못한 오류가 \g<n>건 있습니다. 「해결하지 못한 오류」를 봐 주세요."),
    ((r"^test sources do not compile yet \(main code builds with -Dmaven\.test\.skip=true\) — fix the tests "
      r"before relying on CI$"),
     (r"테스트 소스는 아직 컴파일되지 않습니다(메인 코드는 -Dmaven.test.skip=true로 빌드했습니다). CI에 맡기기 전에 테스트를 "
      r"고쳐 주세요.")),
    ((r"^(?P<k>\S+) pinned at (?P<v>\S+) — the new parent/Boot BOM no longer manages it: confirm the version or "
      r"replace$"),
     r"\g<k> 의존성은 새 부모 pom과 Spring Boot BOM에 버전이 없어 기존 버전(\g<v>)을 pom에 직접 적었습니다. 이 버전이 맞는지 "
     r"확인하거나 다른 라이브러리로 교체해 주세요."),
    ((r"^(?P<n>\d+) dependencies are pinned at their as-is versions because the new parent / Boot BOM no longer "
      r"manages them \(⚠ in Versions replaced\) — confirm or replace each; the first (?P<m>\d+):$"),
     (r"의존성 \g<n>개는 새 부모 pom과 Spring Boot BOM에 버전이 없어 기존 버전을 pom에 직접 적었습니다(「전환 내용」의 ⚠ "
      r"표시). 각각 버전을 확인하거나 교체해 주세요. 처음 \g<m>개:")),
    ((r"^code rewritten by the LLM for (?P<lib>[^:]+): (?P<rest>.+) — review these changes \(changes\.patch, "
      r"Fixes by case\)$"),
     r"\g<lib> 라이브러리 때문에 LLM이 고친 코드: \g<rest>. 변경 내용을 확인해 주세요(「코드 수정 내역」, changes.patch)."),
    (r"^verify (?P<lib>.+?) → (?P<repl>.+?) \(replaced during the run\)(?P<rest>: .+)?$",
     r"교체한 라이브러리를 확인해 주세요: \g<lib> → \g<repl> (실행 중 교체)\g<rest>"),
    ((r"^(?P<n>\d+) externalized setting\(s\) need values before the first start — placeholders "
      r"\((?P<s>[^)]*)\) in (?P<files>.+); see 'Properties to set'$"),
     (r"외부 설정 \g<n>개는 처음 기동하기 전에 값을 넣어야 합니다. 임시 값(\g<s>)을 넣어 둔 파일: \g<files>. 「실행 전에 "
      r"설정할 프로퍼티」를 봐 주세요.")),
    ((r"^(?P<n>\d+) externalized setting\(s\) need values before the first start — no placeholders were "
      r"written \(see the table\); see 'Properties to set'$"),
     (r"외부 설정 \g<n>개는 처음 기동하기 전에 값을 넣어야 합니다. 임시 값은 넣지 않았습니다(표 참고). 「실행 전에 설정할 "
      r"프로퍼티」를 봐 주세요.")),
    (r"^… and (?P<n>\d+) more — see Manual follow-ups / Blocked / Error list$",
     r"… 외 \g<n>건이 더 있습니다. 「확인해 주세요」, 「진행하지 않은 항목」, 「해결하지 못한 오류」를 봐 주세요."),
    (r"^(?P<p>.+): kept the copy from (?P<k>.+?), dropped (?P<d>.+?) \(saved: (?P<s>.*)\)$",
     r"\g<p>: \g<k> 모듈의 파일을 남기고 \g<d> 모듈의 파일은 뺐습니다(보관: \g<s>)"),
    (r"^(?P<n>\d+) identical duplicate\(s\) dropped \(same content in every module\): (?P<names>.+)$",
     r"모든 모듈에서 내용이 같은 중복 파일 \g<n>개를 하나로 합쳤습니다: \g<names>"),
    (r"^as-is effective dependencyManagement unavailable — versions the as-is parent managed are shown as '-'$",
     r"변경 전 effective dependencyManagement를 얻지 못했습니다. 기존 부모 pom이 지정하던 버전은 '-'로 표시했습니다."),
    (r"^handover unavailable: (?P<x>.+)$", r"전환 내용을 정리하지 못했습니다: \g<x>"),
    # 구조 검토의 후속 조치(handover.review_followups)
    ((r"^structure review fix \(edits / script\) changed (?P<n>\d+) file\(s\) for (?P<k>\d+) critical issue\(s\): "
      r"(?P<files>.+) \(commit (?P<c>[^)]+)\) — check these pom changes$"),
     r"구조 점검에서 심각한 문제 \g<k>건을 고치면서 파일 \g<n>개를 바꿨습니다: \g<files> (커밋 \g<c>). 이 pom 변경을 확인해 "
     r"주세요."),
    (r"^structure review: critical issue not fixed — (?P<rest>.+)$", r"구조 점검에서 찾았지만 고치지 못한 심각한 문제: \g<rest>"),
    (r"^structure review warning — (?P<rest>.+)$", r"구조 점검 경고: \g<rest>"),
    (r"^… and (?P<n>\d+) more structure review issue\(s\) — see Structure review$",
     r"구조 점검에서 나온 문제가 \g<n>건 더 있습니다. migration-report.json의 `structure_review`에서 볼 수 "
     r"있습니다."),
    # 구조 점검을 하지 않은 이유(sbmig/review/reviewer.py). review_summary의 {note}로 들어온다
    (r"^review\.enabled is off$", r"review.enabled 설정이 꺼져 있습니다"),
    (r"^no LLM client for this run \(dry run or LLM off\)$", r"이번 실행에는 LLM이 없습니다(dry run이거나 LLM이 꺼져 있습니다)"),
    (r"^no pom\.xml in the workspace$", r"작업 폴더에 pom.xml이 없습니다"),
    (r"^review error: (?P<e>.+)$", r"점검 중 오류: \g<e>"),
    # 비용 절의 단가 기준(config/default.yml llm.pricing_note 기본값)
    (r"^OpenAI list prices as of (?P<d>\S+?)(?P<tail> \(developers\.openai\.com model pages\); the company gateway may "
     r"bill differently)?$",
     lambda m: (f"OpenAI 공개 가격({m.group('d')} 기준"
                + (", developers.openai.com 모델 페이지). 사내 게이트웨이의 실제 청구 금액은 다를 수 있습니다"
                   if m.group("tail") else ")"))),
    # javax EE 이름을 바꾸지 못한 JSP의 줄(handover.jsp_javax_item)
    ((r"^JSP javax references remain \((?P<n>\d+) files?\) — rename the javax EE names in page imports / scriptlets "
      r"/ useBean to jakarta\.\* \(the build passes, Tomcat 10\+ fails at runtime\); `layout\.jsp_jakarta_rename` is "
      r"off$"),
     (r"JSP에 javax 참조가 남아 있습니다(파일 \g<n>개). page import / 스크립틀릿 / useBean의 javax EE 이름을 jakarta.*로 "
      r"바꿔 주세요(빌드는 통과하지만 Tomcat 10 이상에서 실행하면 실패합니다). `layout.jsp_jakarta_rename` 설정이 꺼져 "
      r"있습니다.")),
    ((r"^JSP javax references remain \((?P<n>\d+) files?\) — rename the javax EE names in page imports / scriptlets "
      r"/ useBean to jakarta\.\* \(the build passes, Tomcat 10\+ fails at runtime\)$"),
     (r"JSP에 javax 참조가 남아 있습니다(파일 \g<n>개). page import / 스크립틀릿 / useBean의 javax EE 이름을 jakarta.*로 "
      r"바꿔 주세요(빌드는 통과하지만 Tomcat 10 이상에서 실행하면 실패합니다).")),
    ((r"^JSP javax references remain \((?P<n>\d+) files?\) — rename the javax EE names in page imports / scriptlets "
      r"/ useBean to jakarta\.\* \(Tomcat 10\+ fails at runtime on them\); `layout\.jsp_jakarta_rename` is off$"),
     (r"JSP에 javax 참조가 남아 있습니다(파일 \g<n>개). page import / 스크립틀릿 / useBean의 javax EE 이름을 jakarta.*로 "
      r"바꿔 주세요(Tomcat 10 이상에서 실행하면 실패합니다). `layout.jsp_jakarta_rename` 설정이 꺼져 있습니다.")),
    ((r"^JSP javax references remain \((?P<n>\d+) files?\) — rename the javax EE names in page imports / scriptlets "
      r"/ useBean to jakarta\.\* \(Tomcat 10\+ fails at runtime on them\)$"),
     (r"JSP에 javax 참조가 남아 있습니다(파일 \g<n>개). page import / 스크립틀릿 / useBean의 javax EE 이름을 jakarta.*로 "
      r"바꿔 주세요(Tomcat 10 이상에서 실행하면 실패합니다).")),
    # 프레임워크 실행에서 OpenRewrite가 읽지 못해 변환되지 않은 파일의 줄(Orchestrator._report_parse_problems)
    (r"^OpenRewrite could not read (?P<n>\d+) source file\(s\) \((?P<f>.+)\): the JDK 21 / Jakarta recipes skipped "
     r"them, so they are not converted — check and convert them by hand$",
     lambda m: (f"OpenRewrite가 읽지 못한 소스 파일이 {m.group('n')}개 있습니다: {m.group('f')}. "
                f"{'이 파일에는' if m.group('n') == '1' else '이 파일들에는'} JDK 21, Jakarta 변환이 적용되지 않았습니다. "
                "직접 확인해 변환해 주세요.")),
    # 로그에 요약 줄만 있어 파일 이름을 모르는 경우. 개수 없이 rewrite 로그를 가리킨다
    (r"^OpenRewrite could not read some source files \(their names are in the rewrite log (?P<log>`[^`]+`)\): the "
     r"JDK 21 / Jakarta recipes skipped them, so they are not converted — check and convert them by hand$",
     r"OpenRewrite가 읽지 못한 소스 파일이 있습니다. 파일 이름은 rewrite 로그 \g<log>에 있습니다. 이 파일들에는 "
     r"JDK 21, Jakarta 변환이 적용되지 않았습니다. 직접 확인해 변환해 주세요."),
    # 레시피가 Maven 메타데이터를 받지 못해 버전 문자열이 남은 줄(Orchestrator._report_unresolved_versions)
    (r"^the recipe run could not download Maven metadata \(proxy / rate limit\): literal versions (?P<v>.+) remain in "
     r"(?P<p>.+) — re-run sbmig later or set the versions by hand$",
     r"레시피를 실행할 때 Maven 메타데이터를 받지 못해(프록시나 요청 제한) \g<p>에 해석되지 않은 버전 문자열(\g<v>)이 "
     r"남았습니다. 나중에 sbmig를 다시 실행하거나 버전을 직접 정해 주세요."),
    # reactor에 중복으로 나열된 모듈을 정리한 줄. sbmig/analyze/aggregator.py의 reactor_followups 문장을 바꾸면 함께 바꾼다
    ((r"^(?P<d>.+?) was listed (?:twice|\d+ times) in the reactor \((?P<poms>[^)]+)\); the (?P<a>.+?) listings? "
      r"(?:was|were) removed so Maven can build — if (?P<b>.+?) is meant to be built on its own, add (?P=d) back "
      r"there and remove it from the root$"),
     (r"\g<d> 모듈이 reactor에 중복으로 포함되어 있었습니다(\g<poms>). Maven이 빌드할 수 있도록 \g<a> 쪽 목록에서 "
      r"지웠습니다. \g<b> 쪽을 따로 빌드해야 한다면 그쪽에 \g<d> 모듈을 다시 넣고 루트 pom에서 빼 주세요.")),
    ((r"^(?P<d>.+?) was listed (?:twice|\d+ times) in the reactor \((?P<poms>[^)]+)\); the (?P<a>.+?) listings? "
      r"(?:was|were) removed so Maven can build — if (?P<b>.+?) is meant to be built on its own, add (?P=d) back "
      r"there and remove it from (?P<k>.+)$"),
     (r"\g<d> 모듈이 reactor에 중복으로 포함되어 있었습니다(\g<poms>). Maven이 빌드할 수 있도록 \g<a> 쪽 목록에서 "
      r"지웠습니다. \g<b> 쪽을 따로 빌드해야 한다면 그쪽에 \g<d> 모듈을 다시 넣고 \g<k> 쪽에서 빼 주세요.")),
    ((r"^(?P<d>.+?) was listed more than once in the same <modules> of (?P<p>.+?); the repeated listing was removed "
      r"so Maven can build$"),
     r"\g<d> 모듈이 \g<p> 파일의 같은 <modules>에 두 번 이상 있었습니다. Maven이 빌드할 수 있도록 반복된 줄을 지웠습니다."),
    ((r"^(?P<d>.+?) is listed more than once by the root pom \((?P<p>[^)]+)\): left as it is — remove the extra "
      r"<module> by hand so Maven can build$"),
     (r"\g<d> 모듈이 루트 pom(\g<p>)에 두 번 이상 있어 그대로 두었습니다. Maven이 빌드할 수 있도록 남는 <module> 줄을 직접 "
      r"지워 주세요.")),
    ((r"^(?P<d>.+?) is also listed by profile '(?P<id>[^']+)' of (?P<p>.+?) \(not active by default\): building with "
      r"-P(?P=id) lists (?P=d) twice in the reactor — remove it from one of them if that profile is still used$"),
     (r"\g<d> 모듈은 \g<p> 파일의 프로필 '\g<id>'(기본으로 꺼져 있음)에도 있습니다. -P\g<id> 옵션으로 빌드하면 reactor에 두 번 "
      r"포함됩니다. 그 프로필을 아직 쓴다면 둘 중 한 곳에서 빼 주세요.")),
    # 차단 표의 reactor_duplicate 조치 문구(sbmig/loop/blocked_registry.py reactor_duplicate_suggestion)
    ((r"^`(?P<c>[^`]+)` is reached more than once through the reactor's <module> lists \(e\.g\. the root pom lists DEV "
      r"and a nested aggregator lists \.\./DEV\): keep one listing per module — the intake removes the duplicate "
      r"listings of nested aggregators, this one it could not \(two listings in the root pom, two directories with "
      r"the same coordinates, or a profile\); fix the poms by hand, the LLM is not asked$"),
     (r"`\g<c>` 프로젝트가 reactor의 <module> 목록에 두 번 이상 포함되어 있습니다(예: 루트 pom의 DEV와 안쪽 집계 pom의 "
      r"../DEV). 모듈마다 한 줄만 남겨 주세요. 안쪽 집계 pom의 중복은 접수 단계에서 지우지만 이 경우는 지우지 못했습니다(루트 "
      r"pom 안의 두 줄, 좌표가 같은 두 폴더, 또는 프로필). pom을 직접 고쳐 주세요. LLM에는 맡기지 않았습니다.")),
    # 차단 표의 file_lock 조치 문구(sbmig/loop/blocked_registry.py FILE_LOCK_SUGGESTION)
    ((r"^the build output \(target/\) was locked by another process: exclude the project's target/ from the antivirus "
      r"real-time scan, close any IDE / Explorer window / leftover java process holding it, then run again; the LLM "
      r"is not asked$"),
     (r"빌드 결과 폴더(target/)를 다른 프로세스가 잠그고 있었습니다. 백신 실시간 검사에서 프로젝트의 target/ 폴더를 예외로 "
      r"등록하고, 열려 있는 IDE나 탐색기 창, 남아 있는 java 프로세스를 닫은 뒤 다시 실행해 주세요. LLM에는 맡기지 "
      r"않았습니다.")),
    # 차단 표의 needs_owner 조치 문구. 같은 원인의 오류와 LLM이 쓴 문장이 없을 때의 문구다
    # LLM이 쓴 문장 자체는 번역하지 않는다
    (r"^same cause as (?P<c>\w+): (?P<s>.+) — 소유팀 결정 필요$",
     r"앞의 오류(\g<c>)와 원인이 같습니다. \g<s> — 담당 팀의 결정이 필요합니다."),
    # LLM이 쓴 원인 문장 뒤에 붙는 뒷부분(fixloop NEEDS_OWNER_KO). 문장 자체는 그대로 둔다
    (r"^(?!same cause as |the LLM named a blocker )(?P<s>.+?) — 소유팀 결정 필요$", r"\g<s> — 담당 팀의 결정이 필요합니다."),
    ((r"^the LLM named a blocker outside the project \(a library without a jakarta build, a framework to replace, an "
      r"artifact the repository lacks\) — 소유팀 결정 필요$"),
     (r"LLM이 프로젝트 밖의 원인을 짚었습니다(jakarta 빌드가 없는 라이브러리, 교체해야 할 프레임워크, 저장소에 없는 "
      r"아티팩트). 담당 팀의 결정이 필요합니다.")),
    # 차단 표의 조치 문구(sbmig/loop/blocked_registry.py compose_suggestion, _via_suggestion)
    ((r"^`(?P<v>[^`]+)` is `(?P<k>[^`]+)` under its earlier coordinates → `(?P<n>[^`]+)` \(jakarta\.\* since "
      r"(?P<s>[^,)]+)(?:, requires Java (?P<j>[^)]+))?\): relocate the declaration \(it drags in `(?P<api>[^`]+)`, "
      r"direct dependency of (?P<w>.+)\)$"),
     lambda m: (f"`{m.group('v')}` 의존성은 `{m.group('k')}` 라이브러리의 예전 좌표입니다. 새 좌표 `{m.group('n')}` "
                f"버전으로 선언을 바꿔 주세요({m.group('s')}부터 jakarta.*"
                + (f", Java {m.group('j')} 이상 필요" if m.group("j") else "")
                + f"). 지금 선언은 `{m.group('api')}` jar를 함께 가져옵니다({_where_ko(m.group('w'))}의 직접 의존성).")),
    ((r"^`(?P<api>[^`]+)` comes through `(?P<v>[^`]+)` \(direct dependency of (?P<w>[^)]+)\): `(?P<k>[^`]+)` moved to "
      r"jakarta\.\* in (?P<s>\S+) — raise it to (?P<ver>\S+?)(?: \(requires Java (?P<j>[^)]+)\))?(?: \((?P<note>.*)\))?$"),
     lambda m: (f"`{m.group('api')}` jar는 `{m.group('v')}` 라이브러리를 거쳐 클래스패스에 포함됩니다"
                f"({_where_ko(m.group('w'))}의 직접 의존성). `{m.group('k')}` 라이브러리는 {m.group('s')} 버전부터 "
                f"jakarta.*를 씁니다. {m.group('ver')} 버전으로 올려 주세요"
                + (f"(Java {m.group('j')} 이상 필요)" if m.group("j") else "") + "."
                + (f" 참고: {m.group('note')}" if m.group("note") else ""))),
    ((r"^`(?P<v>[^`]+)` is an in-house artifact still compiled against javax \(it drags in `(?P<api>[^`]+)`\): it needs "
      r"a Jakarta build (?:on the (?P<line>\S+) line|on the configured in-house version line); add it to "
      r"`artifacts\.optional` with that version so the optional bump moves it$"),
     lambda m: (f"`{m.group('v')}` 사내 아티팩트가 아직 javax 기준으로 컴파일되어 있습니다(`{m.group('api')}` jar를 함께 "
                "가져옵니다). " + (f"{m.group('line')} 버전대의 " if m.group("line") else "사내 버전대의 ")
                + "Jakarta 빌드가 필요합니다. 그 버전을 `artifacts.optional`에 추가하면 사내 선택 아티팩트 버전 맞춤에서 함께 "
                "올라갑니다.")),
    ((r"^`(?P<api>[^`]+)` comes through `(?P<v>[^`]+)` \(direct dependency of (?P<w>[^)]+)\), which is still compiled "
      r"against javax: upgrade it to a Jakarta release \(check its changelog\) or replace it; left unchanged on purpose$"),
     lambda m: (f"`{m.group('api')}` jar는 `{m.group('v')}` 라이브러리를 거쳐 클래스패스에 포함됩니다"
                f"({_where_ko(m.group('w'))}의 직접 의존성). 이 라이브러리는 아직 javax 기준으로 컴파일되어 있습니다. "
                f"Jakarta를 지원하는 릴리스로 올리거나(변경 이력 확인) 다른 라이브러리로 교체해 주세요. {LEFT_ALONE_KO}")),
    ((r"^`(?P<api>[^`]+)` is declared in (?P<pom>.+?) — remove it \(its jakarta\.\* successor comes with the Spring Boot "
      r"starters\)$"),
     lambda m: (f"`{m.group('api')}` jar가 {_where_ko(m.group('pom'))}에 직접 선언되어 있습니다. 선언을 지워 주세요"
                "(jakarta.* 버전은 Spring Boot starter에 들어 있습니다).")),
    ((r"^`(?P<k>[^`]+)` is a configured optional artifact; its version bump to `(?P<v>[^`]+)` happens in the restructure "
      r"— if this is still blocked after the bump, `[^`]+` itself still exposes javax: ask the library owner for a "
      r"Jakarta build$"),
     (r"`\g<k>` 라이브러리는 설정된 사내 선택 아티팩트여서 구조 재구성에서 `\g<v>` 버전으로 올립니다. 올린 뒤에도 이 항목이 "
      r"남으면 `\g<v>` 버전도 아직 javax를 쓰는 것이므로, 라이브러리 담당자에게 Jakarta 빌드를 요청해 주세요.")),
    ((r"^`(?P<a>[^`]+)`" + _OWNER + " " + _W + r"; the javac error only names the javax type; run `(?P<cmd>mvn "
      r"dependency:tree -Dincludes=[^`]+)` in the module to find the library that still uses it, then upgrade that "
      r"library to a Jakarta release or replace it$"),
     lambda m: (_api_subject(m) + f". javac 오류에는 javax 타입만 나옵니다. 모듈에서 `{m.group('cmd')}` 명령을 실행해 이 타입을 "
                "아직 쓰는 라이브러리를 찾고, 그 라이브러리를 Jakarta 릴리스로 올리거나 교체해 주세요.")),
    ((r"^`(?P<a>[^`]+)`" + _OWNER + " " + _W + r"; upgrade `(?P<k>[^`]+)` to a Jakarta build \(add it to "
      r"artifacts\.optional with that version\) or wrap the call with a shim; left unchanged on purpose$"),
     lambda m: (_api_subject(m) + f". `{m.group('k')}` 라이브러리를 Jakarta 빌드로 올리거나(그 버전으로 artifacts.optional에 "
                f"추가) 호출 부분을 감싸는 shim을 만들어 주세요. {LEFT_ALONE_KO}")),
    ((r"^`(?P<a>[^`]+)`" + _OWNER + " " + _W + r"; upgrade `(?P<k>[^`]+)` to a compatible version or adapt the call by "
      r"hand; left unchanged on purpose$"),
     lambda m: (_api_subject(m) + f". `{m.group('k')}` 라이브러리를 호환되는 버전으로 올리거나 호출 부분을 직접 고쳐 "
                f"주세요. {LEFT_ALONE_KO}")),
    ((r"^`(?P<o>[^`]+)` " + _W + r"; owner class `[^`]+` could not be attributed to an artifact; check the module "
      r"classpath \(mvn dependency:tree\) and upgrade that library(?P<jk> to a Jakarta build)?$"),
     lambda m: (f"클래스 `{m.group('o')}`" + (f"가 아직 `{m.group('t')}` 타입을 받습니다" if m.group("t")
                                             else "의 API가 이 코드와 맞지 않습니다")
                + ". 이 클래스가 어느 아티팩트에 속하는지 찾지 못했습니다. 모듈의 클래스패스(mvn dependency:tree)를 확인해 "
                + "그 라이브러리를 " + ("Jakarta 빌드로 " if m.group("jk") else "") + "올려 주세요.")),
    ((r"^a library API " + _W + r"(?: \(project supplies `(?P<f>[^`]+)`\))?; the owning class could not be determined — "
      r"check the module classpath \(mvn dependency:tree\) for a javax-based library and upgrade it to a Jakarta build$"),
     lambda m: ("라이브러리 API가 " + (f"아직 `{m.group('t')}` 타입을 받습니다" if m.group("t") else "이 코드와 맞지 않습니다")
                + (f"(프로젝트 코드는 `{m.group('f')}` 타입을 넘깁니다)" if m.group("f") else "")
                + ". 어느 클래스인지 찾지 못했습니다. 모듈의 클래스패스(mvn dependency:tree)에서 javax 기준 라이브러리를 찾아 "
                "Jakarta 빌드로 올려 주세요.")),
    # 프로젝트의 .mvn 폴더를 빌드에 쓰지 않았다는 안내다. 폴더에 든 것과 명령줄로 넘긴 옵션을 함께 알린다
    ((r"^the project's \.mvn/ folders? (?:was|were) not used for the builds of this run \((?P<w>.*)\); carried over to the "
      r"command line: (?P<tail>.+?); the folders? (?:is|are) delivered unchanged — check (?:it|them) against JDK "
      r"(?P<n>\d+) and the Maven version in use before building with (?:it|them)$"),
     lambda m: ("프로젝트의 `.mvn` 폴더는 이번 실행의 빌드에 쓰지 않았습니다(" + _mvn_holds_ko(m.group("w")) + "). "
                + ("빌드에 필요한 옵션은 없어 넘긴 것이 없습니다." if m.group("tail") == "nothing"
                   else f"이 가운데 `{m.group('tail')}` 옵션은 명령줄로 넘겨 빌드에 반영했습니다.")
                + f" 폴더는 올리신 그대로 돌려드립니다. 이 폴더로 직접 빌드하기 전에 JDK {m.group('n')} 버전과 사용하는 Maven "
                "버전에 맞는지 확인해 주세요.")),
    # 저장소에 pom 없이 jar만 있는 라이브러리를 최소 pom으로 빌드했다는 안내다.
    # 최소 pom을 이번 실행이 만들었든 앞선 실행이 만들었든 맞는 문장이다
    ((r"^libraries with a jar but no pom in the repository: (?P<libs>.+?) — the build used a minimal pom that sbmig "
      r"wrote for each into the server's local Maven repository; Maven therefore does not know what these libraries "
      r"themselves depend on \(declare anything they need in the project\), and the lasting fix is that the library's "
      r"owner uploads its pom to the repository$"),
     lambda m: (f"저장소에 jar만 있고 pom이 없는 라이브러리가 있습니다: {m.group('libs')}. 빌드 서버의 Maven 로컬 저장소에 "
                "최소한의 pom을 만들어 두고 빌드했습니다. 이 pom에는 라이브러리가 쓰는 다른 라이브러리가 적혀 있지 않아 "
                "Maven은 그 목록을 알지 못합니다. 이 라이브러리가 동작하는 데 필요한 라이브러리가 있으면 프로젝트의 "
                "pom.xml에 직접 추가해 주세요. 근본적인 해결은 라이브러리 담당자가 저장소에 pom을 올리는 것입니다.")),
    # 프로젝트의 .mvn/maven.config가 자기 settings를 가리킬 때의 안내다. 서버 설정으로 빌드했는지, 섞였는지를 알린다
    ((r"^the project's \.mvn/maven\.config points Maven at its own settings \((?P<what>.+?)\): (?:ignored here — "
      r"every build of this run used the server's settings|Maven read them in this run as its global settings, merged "
      r"with the server's \((?P<why>build\.ignore_project_settings is false|Maven home not found, so no -gs was "
      r"passed)\))(?:\. The same file also turns on offline mode \((?P<off>[^)]+)\), which the command line cannot "
      r"switch off: Maven downloads nothing in this run and builds only from what the local repository already holds)?$"),
     lambda m: (f"프로젝트의 `.mvn/maven.config`가 자체 Maven 설정을 가리키고 있습니다({m.group('what')}). "
                + ("이번 실행에서는 이 설정을 쓰지 않고 서버의 설정으로만 빌드했습니다."
                   if not m.group("why") else
                   "이번 실행에서 Maven이 이 설정을 서버의 설정과 함께 읽었습니다("
                   + ("build.ignore_project_settings가 false입니다" if (m.group("why") or "").startswith("build.")
                      else "Maven 설치 위치를 찾지 못해 서버의 전역 설정을 지정하지 못했습니다") + ").")
                + (f" 같은 파일에 오프라인 모드({m.group('off')})가 켜져 있어 Maven이 아무것도 내려받지 않고 로컬 "
                   "저장소에 있는 것만으로 빌드했습니다." if m.group("off") else ""))),
    ((r"^bundled jar `(?P<j>[^`]+)` provides package `(?P<p>[^`]+)` needed by `(?P<pom>[^`]+)`, but the repository did "
      r"not answer whether it has `(?P<c>[^`]+)` \((?P<why>.+)\) — not wired and not called missing; not a project problem: "
      r"check the repository and the network, then rerun$"),
     lambda m: (f"프로젝트에 들어 있는 jar `{m.group('j')}` 파일이 `{m.group('pom')}`에 필요한 `{m.group('p')}` 패키지를 "
                f"제공하지만, 저장소가 응답하지 않아 `{m.group('c')}` 라이브러리가 저장소에 있는지 확인하지 못했습니다"
                f"({m.group('why')}). 이 jar는 연결하지 않았고, 없는 것으로 처리하지도 않았습니다. 프로젝트 문제가 "
                "아니니 저장소와 네트워크를 확인한 뒤 다시 실행해 주세요.")),
    ((r"^`(?P<c>[^`]+)` could not be downloaded: the repository did not answer(?: \((?P<r>[^)]+)\))? \(timeout, refused "
      r"connection or server error\) — not a project problem: check the repository and the network, then rerun$"),
     lambda m: (f"`{m.group('c')}` 아티팩트를 내려받지 못했습니다. 저장소가 응답하지 않았습니다"
                + (f"(확인한 저장소: {m.group('r')})" if m.group("r") else "")
                + ". 시간 초과, 연결 거부 또는 서버 오류로 보이며 프로젝트 문제가 아닙니다. 저장소와 네트워크를 확인한 뒤 "
                "다시 실행해 주세요.")),
    ((r"^`(?P<c>[^`]+)` is not in any repository: proxy it in Nexus or fix the coordinates \(checked repositories: "
      r"(?P<r>.+)\); the LLM is never asked to invent versions$"),
     lambda m: (f"`{m.group('c')}` 아티팩트를 어느 저장소에서도 찾지 못했습니다{_repos_ko(m.group('r'))}. "
                "Nexus에서 프록시하도록 설정하거나 좌표를 고쳐 주세요. 버전을 추측하지 않도록 LLM에는 맡기지 않았습니다.")),
    ((r"^parent `(?P<c>[^`]+)` is not resolvable(?: \(checked: (?P<r>[^)]+)\))? with settings `(?P<s>[^`]+)`: check "
      r"build\.settings_file / the repository mirror and artifacts\.parent; nothing else can build until it resolves$"),
     lambda m: (f"부모 pom(`{m.group('c')}`)을 저장소에서 받지 못했습니다(settings `{m.group('s')}`"
                + (f", 확인한 저장소: {m.group('r')}" if m.group("r") else "")
                + "). build.settings_file, 저장소 미러, artifacts.parent를 확인해 주세요. 부모 pom을 받을 수 있을 때까지 "
                "아무것도 빌드할 수 없습니다.")),
    ((r"^build extension `(?P<c>[^`]+)` declared by the company parent `(?P<p>[^`]+)` cannot be downloaded: make the "
      r"repository serve its pom, jar, parent poms and dependencies, or drop the extension from the parent \(a deploy "
      r"transport is not needed for packaging\); nothing in the project can change an inherited extension$"),
     (r"사내 부모 pom(`\g<p>`)이 선언한 빌드 확장(`\g<c>`)을 저장소에서 받지 못했습니다. 저장소가 이 확장의 pom, jar, 부모 "
      r"pom, 의존성을 제공하도록 하거나 부모 pom에서 확장을 빼 주세요(패키징에는 배포용 전송 확장이 필요 없습니다). 상속된 "
      r"확장은 프로젝트 안에서 바꿀 수 없습니다.")),
    ((r"^build plugin `(?P<p>[^`]+)` fails on JDK 21: upgrade it \(raise its version in the pom\) or remove/replace it; "
      r"left unchanged on purpose$"),
     r"`\g<p>` 플러그인이 JDK 21에서 실패합니다. pom에서 버전을 올리거나, 플러그인을 빼거나 다른 것으로 바꿔 주세요. "
     + LEFT_ALONE_KO),
    ((r"^non-Java / generated sources \(Kotlin, Groovy, Scala, protobuf/jaxb/openapi generators\) are not migrated by "
      r"sbmig: migrate this module or generator configuration by hand$"),
     (r"Java가 아닌 소스나 생성 코드(Kotlin, Groovy, Scala, protobuf/jaxb/openapi 생성기)는 sbmig가 전환하지 않습니다. 이 "
      r"모듈이나 생성기 설정은 직접 전환해 주세요.")),
    (r"^the source encoding could not be determined: set project\.build\.sourceEncoding or convert to UTF-8$",
     r"소스 인코딩을 알아내지 못했습니다. project.build.sourceEncoding을 지정하거나 소스를 UTF-8로 바꿔 주세요."),
    ((r"^the run's LLM/time budget was used up before this cluster could be fixed: rerun with a higher "
      r"loop\.max_llm_calls / loop\.max_total_minutes or fix it by hand$"),
     (r"이 항목을 고치기 전에 이번 실행의 LLM 호출 / 시간 한도를 모두 썼습니다. loop.max_llm_calls / loop.max_total_minutes를 "
      r"늘려 다시 실행하거나 직접 고쳐 주세요.")),
    ((r"^the LLM was unavailable for this run \(proven stored fix scripts were still reused\): fix the LLM endpoint / key "
      r"and rerun, or fix it by hand(?: — last error: (?P<e>.+))?$"),
     lambda m: ("이번 실행에서는 LLM을 쓸 수 없었습니다(검증된 저장 스크립트는 그대로 썼습니다). LLM 주소 / 키를 고친 뒤 다시 "
                "실행하거나 직접 고쳐 주세요." + (f" 마지막 오류: {m.group('e')}" if m.group("e") else ""))),
    ((r"^(?P<n>\d+) fix attempt\(s\) did not resolve it; needs a human \(see the fix attempts and the journal for what "
      r"was tried\)$"),
     r"\g<n>번 고쳐 봤지만 해결하지 못했습니다. 직접 확인해 주세요(고친 내용은 errors.md와 journal.jsonl에 있습니다)."),
    (r"^fixes kept toggling between the same error sets; needs a human \(see the fix attempts\)$",
     r"같은 오류 사이를 오가며 수정이 되풀이되었습니다. 직접 확인해 주세요(errors.md 참고)."),
    (r"^needs a human$", r"직접 확인해 주세요."),
    (r"^a person pinned case (?P<c>\S+) to `block`: handle it by hand \(see `(?P<cmd>sbmig kb cases show \S+)`\)$",
     r"담당자가 이 오류 유형(\g<c>)을 `block`으로 지정했습니다. 직접 처리해 주세요(`\g<cmd>` 참고)."),
    # 수정 루프와 오케스트레이터가 남기는 확인 사항(sbmig/loop/fixloop.py, orchestrator.py)
    (r"^(?P<why>.+) — no LLM fix script could be written in this run; the cases that needed one are blocked "
     r"\(llm_unavailable\)$",
     r"\g<why>. 이번 실행에서는 LLM 수정 스크립트를 만들 수 없었습니다. 스크립트가 필요한 오류는 「진행하지 않은 항목」"
     r"(llm_unavailable)에 넣었습니다."),
    (r"^the LLM was unavailable during this run \((?P<w>.+)\); cases that needed it are listed as blocked "
     r"\(llm_unavailable\) — proven stored fix scripts were still reused$",
     r"이번 실행 중 LLM을 쓸 수 없었습니다(\g<w>). LLM이 필요한 오류는 「진행하지 않은 항목」(llm_unavailable)에 "
     r"넣었습니다. 검증된 저장 스크립트는 그대로 썼습니다."),
    (r"^the LLM gateway rejected (?P<n>\d+) different prompts with the same HTTP 400 \((?P<b>.*)\) — a configuration "
     r"error \(model name / payload fields in \.env or llm\.\*\), not the prompts; LLM calls stopped for this run, fix "
     r"the setting and rerun$",
     r"LLM 게이트웨이가 서로 다른 요청 \g<n>건을 같은 HTTP 400 오류로 거부했습니다(\g<b>). 요청 내용이 아니라 설정 "
     r"문제입니다(.env나 llm.*의 모델 이름 / 요청 필드). 이번 실행의 LLM 호출은 멈췄습니다. 설정을 고친 뒤 다시 실행해 주세요."),
    (r"^test sources do not compile \(build passes only with -Dmaven\.test\.skip=true\): (?P<rest>.+)$",
     r"테스트 소스가 컴파일되지 않습니다(-Dmaven.test.skip=true로만 빌드됩니다): \g<rest>"),
    (r"^test fails at runtime \(packaged with -DskipTests\): (?P<who>.+?) — (?P<m>.+) — likely an externalized setting "
     r"\(see Handover 'Properties to set'\) or infrastructure not reachable at build time$",
     r"테스트가 실행 중 실패합니다(-DskipTests로 패키징했습니다): \g<who> — \g<m>. 외부 설정 값(「실행 전에 설정할 "
     r"프로퍼티」 참고)이 없거나 빌드 중에 접속할 수 없는 인프라 때문일 가능성이 큽니다."),
    (r"^sibling poms without a root pom: the aggregator pom could not be written \((?P<e>.+)\) — add a root pom\.xml "
     r"listing (?P<m>.+)$",
     r"루트 pom 없이 형제 pom만 있는데 집계 pom을 만들지 못했습니다(\g<e>). \g<m> 모듈을 나열한 루트 pom.xml을 추가해 주세요."),
    (r"^no aggregator pom: sbmig generated (?P<p>\S+) \((?P<a>[^,]+), modules (?P<m>.+?)\) — (?P<why>.+?)"
     r"(?P<tail>; the as-is build of each module stays as it was)?(?:; not linked to them and left out: (?P<ex>.+))?$",
     _aggregator_ko),
    # 실행 중에 모듈 목록이 바뀌어 결과에 남긴 생성 루트 pom
    (r"^the generated root pom\.xml was changed during the run and now lists (?P<mods>.+): it stays in the result$",
     lambda m: (f"sbmig가 만든 루트 pom.xml이 실행 중에 바뀌어 지금은 {_spans(m.group('mods'))} 모듈을 나열합니다. "
                "그래서 결과에 그대로 두었습니다.")),
    # 루트 pom이 묶지 않은 pom. 생성한 루트 pom을 결과에서 뺀 실행은 괄호 안 대안 없이 쓴다
    (r"^poms left out of the (?:generated root|run) \((?P<poms>.+?)\): no aggregator lists them and no module depends "
     r"on them — if they belong to the application, add them to the <modules> of (?P<d>.+?)/pom\.xml"
     r"(?P<gen> \(or the generated root pom\.xml\))? and run sbmig again; they were not migrated$",
     _left_out_poms_ko),
    # 어느 <modules>에도 없지만 부모 pom이 애플리케이션 안에 있어 함께 바꾼 pom
    (r"^poms no <modules> lists whose parent is in the application \((?P<poms>.+?)(?: and (?P<more>\d+) more)?\): they "
     r"were changed and built together with it — if one of them is no longer used, remove its folder and run sbmig "
     r"again$", _parent_linked_ko),
    # 루트 pom.xml이 있는 프로젝트에서 그 pom이 나열하지 않은 pom
    (r"^poms the root pom\.xml does not list \((?P<poms>.+?)(?: and (?P<more>\d+) more)?\): no <modules> entry leads to "
     r"them, so they and the modules they list were not changed and not built in this run — if they belong to the "
     r"application, add them to the <modules> of pom\.xml and run sbmig again"
     r"(?P<tail>; a pom that inherits from a pom this run changed will not build as it is)?$", _unlisted_poms_ko),
    # pom 파일만 있어 이번 실행에서 뺀 최상위 pom(sbmig.analyze.pom_only.POM_ONLY_LINE, POM_ONLY_CONVERT_LINE)
    (POM_ONLY_LINE_RE.pattern, pom_only_ko),
    # 구조를 유지하는 실행이 결과에서 뺀 임시 루트 pom. 영어 문장은 엔진의 aggregator-removed 처리가 쓴다
    # 프로필 모듈도 나열했던 임시 루트 pom을 지운 실행. 아래의 프로필 없는 줄보다 먼저 맞춘다
    (r"^no pom\.xml at the project root: sbmig used a temporary root pom listing (?P<m>.+?) and the modules listed "
     r"only inside profiles \((?P<mods>.+?)\) for this run, then removed it and put those profile lists back as they "
     r"were; the result keeps the project's own (?:structure|modules), build it from (?P<b>.+?) as before, with the "
     r"profile or "
     r"profiles that list those modules \((?P<ids>.*)\)$", _root_removed_profiles_ko),
    # 프로필의 모듈 목록을 치울 수 없어 예전처럼 읽은 실행
    (r"^the modules listed only inside profiles were not followed \((?P<why>.+)\): the tree is read as before this was "
     r"possible, and a pom only a profile lists is treated as a pom nothing lists$",
     lambda m: (f"프로필 안에서만 나열된 모듈은 따라가지 않았습니다({_not_set_aside_why_ko(m.group('why'))}). 트리는 "
                "예전처럼 읽었고, 프로필만 나열한 pom은 아무 pom도 나열하지 않은 pom으로 다뤘습니다.")),
    # 생성한 루트 pom이 남아 프로필의 모듈 목록을 되돌리지 않고 뺀 pom. 루트가 나열하는 모듈, 어느 pom도 나열하지 않는 모듈
    (r"^sbmig took the <modules> lists out of the profiles \((?P<ids>.*)\) of (?P<pom>.+?), because Maven stops when a "
     r"module is listed twice \(duplicated in the reactor\)(?:: the root pom\.xml lists (?P<mods>.+?) from now on; build "
     r"from the project root)?; a build from (?P<m>.+?) with one of those profiles no longer reaches them"
     r"(?:; no pom lists (?P<places>.+?) now: add what must be built to the root pom\.xml)?"
     r"(?P<tail>(?:; [^;]+? has the same coordinates as [^;]+?, and a build can hold only one of them: this run built "
     r"and checked [^;]+? only; [^;]+? was not built, so nothing says that it builds after the migration; no profile "
     r"chooses [^;]+? any more, and it can be listed only in place of [^;]+? in [^;]+?, never next to it)*)$",
     _profile_lists_moved_ko),
    # 프로젝트를 바꾸기 전에 끝나 임시 루트 pom을 지우고 치워 둔 프로필 목록을 되돌린 실행의 접수 줄
    (r"^no pom\.xml at the project root: sbmig generated a temporary root pom listing (?P<mods>.+?) and set the module "
     r"lists of profiles aside; (?P<why>the run ended before it changed the project|a dry run applies nothing), so "
     r"the root pom was removed(?P<tail> and those lists were put back as they were)?$",
     _root_removed_early_ko),
    # 치워 둔 프로필의 모듈 목록을 되돌리지 못한 실행
    (r"^sbmig set the <modules> of profiles aside for this run and could not put them back in (?P<poms>.+): put the "
     r"element recorded in logs/profile-modules\.json back into each profile before you build$",
     lambda m: (f"sbmig가 실행하는 동안 치워 둔 프로필의 모듈 목록을 {_spans(m.group('poms'))} 파일에 되돌리지 "
                "못했습니다. 빌드하기 전에 logs/profile-modules.json에 기록된 요소를 각 프로필에 다시 넣어 주세요.")),
    # 결과의 루트 pom이 나열한 모듈을 다른 pom의 꺼진 프로필도 나열한다
    (r"^the root pom\.xml lists (?P<mods>.+?), which (?P<pom>.+?) lists only inside profiles \((?P<ids>.*)\): build "
     r"from the project root without those profiles, or from (?P<m>.+?) with one of them as before; a build from the "
     r"root with one of those profiles lists the modules twice and Maven stops \(duplicated in the reactor\)"
     r"(?:; profile (?P<dids>.+?) is active by default, so a plain build from the root lists them twice too: build "
     r"from (?P<dm>.+?) as before, or remove them from the root pom\.xml)?$",
     _profile_twice_ko),
    # 생성한 루트 pom에 넣지 않아 빌드하지 않은 pom
    (r"^poms left out of the generated root \((?P<poms>.+?)\): (?P<why>same coordinates as .+); they "
     r"were not built in this run$", _profile_skipped_ko),
    (r"^no pom\.xml at the project root: sbmig used a temporary root pom listing (?P<mods>.+?) for this run and "
     r"removed it again; the result keeps the project's own (?:structure|modules), build it from (?P<places>.+?) as "
     r"before$",
     lambda m: ("프로젝트 루트에 pom.xml이 없어 실행하는 동안에만 임시 루트 pom을 만들어 썼고 결과에는 넣지 않았습니다. "
                f"빌드는 예전처럼 {_spans(m.group('places'))}에서 하시면 됩니다.")),
    (r"^'(?P<mvn>[^']*)' is not runnable(?: \((?P<d>.*)\))?: install Maven or set build\.mvn; every build below will fail$",
     lambda m: (f"Maven({m.group('mvn')})을 실행할 수 없습니다" + (f"({m.group('d')})" if m.group("d") else "")
                + ". Maven을 설치하거나 build.mvn을 설정해 주세요. 이대로는 이후 모든 빌드가 실패합니다.")),
    (r"^artifacts\.parent is not configured: pass the company artifacts yml with --config$",
     r"artifacts.parent가 설정되어 있지 않습니다. 회사 artifacts yml을 --config로 지정해 주세요."),
    (r"^optional artifact bump step (?P<s>\S+) failed: (?P<w>.+) — bump the in-house optional artifacts by hand$",
     r"사내 선택 아티팩트 버전 맞춤 단계(\g<s>)가 실패했습니다: \g<w>. 사내 선택 아티팩트의 버전을 직접 올려 주세요."),
    # 수정 루프 없이 빌드가 실패한 프레임워크 프로젝트의 인수인계 첫 줄(sbmig.analyze.framework.no_fix_loop_followup)
    (r"^framework project: build errors are not fixed automatically \(framework\.fix_loop: false\) — (?P<n>\d+) "
     r"error\(s\) remain after the JDK 21 \+ jakarta conversion; see the error list$",
     r"사내 프레임워크 프로젝트라 빌드 오류를 자동으로 고치지 않았습니다(framework.fix_loop: false). JDK 21과 Jakarta 변환 "
     r"뒤 빌드에 남은 오류 \g<n>건을 아래 「변환 뒤 남은 빌드 오류」에 정리했습니다. 프로젝트 담당자와 프레임워크 담당자가 "
     r"고쳐 주셔야 합니다."),
    (r"^framework project: build errors are not fixed automatically \(framework\.fix_loop: false\) — the build failed "
     r"after the JDK 21 \+ jakarta conversion; see the build log$",
     r"사내 프레임워크 프로젝트라 빌드 오류를 자동으로 고치지 않았습니다(framework.fix_loop: false). JDK 21과 Jakarta 변환 "
     r"뒤 빌드가 실패했습니다. 「참고」의 마지막 빌드 로그를 봐 주세요."),
    # 프레임워크 업그레이드를 적용한 실행의 같은 줄(no_fix_loop_followup(n, upgraded=True)). 수정 루프는 upgrade.fix_loop가 정한다
    (r"^upgraded framework project: build errors are not fixed automatically \(upgrade\.fix_loop: false\) — (?P<n>\d+) "
     r"error\(s\) remain after the JDK 21 \+ jakarta conversion and the framework upgrade; see the error list$",
     r"사내 프레임워크를 업그레이드한 프로젝트라 빌드 오류를 자동으로 고치지 않았습니다(upgrade.fix_loop: false). JDK 21, "
     r"Jakarta 변환과 프레임워크 업그레이드 뒤 빌드에 남은 오류 \g<n>건을 아래 「변환 뒤 남은 빌드 오류」에 정리했습니다. "
     r"프로젝트 담당자와 프레임워크 담당자가 고쳐 주셔야 합니다."),
    (r"^upgraded framework project: build errors are not fixed automatically \(upgrade\.fix_loop: false\) — the build "
     r"failed after the JDK 21 \+ jakarta conversion and the framework upgrade; see the build log$",
     r"사내 프레임워크를 업그레이드한 프로젝트라 빌드 오류를 자동으로 고치지 않았습니다(upgrade.fix_loop: false). JDK 21, "
     r"Jakarta 변환과 프레임워크 업그레이드 뒤 빌드가 통과하지 않았습니다. 「참고」의 마지막 빌드 로그를 봐 주세요."),
    # 레시피가 실행되지 않았거나 성공하지 못한 실행의 같은 줄(no_fix_loop_followup(..., converted=False))
    (r"^framework project: build errors are not fixed automatically \((?P<k>framework|upgrade)\.fix_loop: false\) — "
     r"(?P<n>\d+) error\(s\) remain in the build; no conversion was applied in this run; see the error list$",
     r"사내 프레임워크 프로젝트라 빌드 오류를 자동으로 고치지 않았습니다(\g<k>.fix_loop: false). 이번 실행에서는 자동 "
     r"변환이 실행되지 않았습니다. 빌드에 남은 오류 \g<n>건을 아래 「남은 빌드 오류」에 정리했습니다. 프로젝트 담당자와 "
     r"프레임워크 담당자가 고쳐 주셔야 합니다."),
    (r"^framework project: build errors are not fixed automatically \((?P<k>framework|upgrade)\.fix_loop: false\) — "
     r"the build failed; no conversion was applied in this run; see the build log$",
     r"사내 프레임워크 프로젝트라 빌드 오류를 자동으로 고치지 않았습니다(\g<k>.fix_loop: false). 이번 실행에서는 자동 "
     r"변환이 실행되지 않았고 빌드가 통과하지 않았습니다. 「참고」의 마지막 빌드 로그를 봐 주세요."),
    # 업그레이드 방식으로 정했지만 업그레이드 단계가 적용하지 않은 실행의 같은 줄(no_fix_loop_followup(n, key=...))
    (r"^framework project: build errors are not fixed automatically \(upgrade\.fix_loop: false\) — (?P<n>\d+) "
     r"error\(s\) remain after the JDK 21 \+ jakarta conversion; see the error list$",
     r"사내 프레임워크 프로젝트라 빌드 오류를 자동으로 고치지 않았습니다(upgrade.fix_loop: false). JDK 21과 Jakarta 변환 "
     r"뒤 빌드에 남은 오류 \g<n>건을 아래 「변환 뒤 남은 빌드 오류」에 정리했습니다. 프로젝트 담당자와 프레임워크 담당자가 "
     r"고쳐 주셔야 합니다."),
    (r"^framework project: build errors are not fixed automatically \(upgrade\.fix_loop: false\) — the build failed "
     r"after the JDK 21 \+ jakarta conversion; see the build log$",
     r"사내 프레임워크 프로젝트라 빌드 오류를 자동으로 고치지 않았습니다(upgrade.fix_loop: false). JDK 21과 Jakarta 변환 "
     r"뒤 빌드가 통과하지 않았습니다. 「참고」의 마지막 빌드 로그를 봐 주세요."),
    (r"^framework check could not run \(the parent pom and the dependency tree could not be read\): if this project uses "
     r"the in-house framework it must not be migrated in full — confirm before using the result$",
     r"사내 프레임워크를 쓰는 프로젝트인지 확인하지 못했습니다(부모 pom과 의존성 트리를 읽지 못했습니다). 사내 프레임워크를 "
     r"쓰는 프로젝트는 전체 마이그레이션 대상이 아니므로, 결과를 쓰기 전에 운영 담당자에게 확인해 주세요."),
    (r"^restructure step (?P<s>\S+) \((?P<m>[^)]+)\) failed: (?P<w>.+) — the tree keeps the as-is layout / parents; the "
     r"final build ran on it, so BUILD SUCCESS here does not mean the migration is complete$",
     r"구조 재구성 단계(\g<s>, \g<m>)가 실패했습니다: \g<w>. 프로젝트는 기존 구조와 부모 pom을 그대로 둔 채 최종 빌드를 "
     r"실행했습니다. 빌드가 성공했더라도 마이그레이션이 끝난 것은 아닙니다."),
    (r"^binary file without an extension under a filtered resource dir: (?P<f>.+) — exclude it from filtering \(a second "
     r"<resource> with <filtering>false</filtering>\) or rename it$",
     r"필터링하는 리소스 폴더에 확장자 없는 바이너리 파일이 있습니다: \g<f>. 필터링에서 제외하거나(<filtering>false"
     r"</filtering>인 <resource>를 하나 더 추가) 파일 이름을 바꿔 주세요."),
    (r"^… and (?P<n>\d+) more binary file\(s\) without an extension under filtered resource dirs \(see the structure "
     r"review facts\)$",
     r"… 확장자 없는 바이너리 파일이 \g<n>개 더 있습니다(구조 점검 자료 참고)."),
    (r"^(?P<n>\d+) javax API jar\(s\) still on the classpath — see that section$",
     r"클래스패스에 javax API jar \g<n>개가 남아 있습니다. 「클래스패스에 남은 javax API jar」를 봐 주세요."),
    ((r"^(?P<n>\d+) javax API jar\(s\) still on the classpath after the migration \(see the report section\) — "
      r"the libraries that drag them in need Jakarta builds: (?P<libs>.+)$"),
     (r"전환 뒤에도 javax API jar \g<n>개가 클래스패스에 남아 있습니다(「클래스패스에 남은 javax API jar」 참고). 이 jar를 "
      r"가져오는 라이브러리에 Jakarta 빌드가 필요합니다: \g<libs>")),
    # 빌드 뒤 버전 정리가 실패한 빌드 뒤 pom을 되돌리지 못한 경우(오케스트레이터의 UNCONFIRMED_LINE)
    ((r"^version tidy: (?P<poms>.+?) could not be put back after a failed rebuild, so no build confirmed the "
      r"delivered tree; take (?:it|them) from commit (?P<sha>[0-9a-f]+) \(the tree of the last passed build\) "
      r"before using the result$"),
     (r"버전 표기를 정리한 뒤 다시 한 빌드가 실패했는데 다음 pom을 원래대로 되돌리지 못했습니다: \g<poms>. 그래서 결과는 "
      r"어느 빌드로도 확인되지 않았습니다. 결과를 쓰기 전에 커밋 \g<sha>(마지막으로 성공한 빌드의 프로젝트)에서 이 pom을 "
      r"가져와 주세요.")),
    # 자동 변환이 직접 적은 버전의 확인 부탁(sbmig.report.eol.version_confirm_line)
    (r"^confirm the versions the conversion wrote \(not managed by the Spring Boot BOM\): (?P<items>.+)$",
     lambda m: ("자동 변환이 pom에 직접 적은 버전을 확인해 주세요. Spring Boot BOM이 정하지 않는 라이브러리입니다: "
                + ", ".join(re.sub(r"^(\S+) (\S+) in (.+)$", r"`\1` \2(`\3`)", x.strip())
                            for x in m.group("items").split(", ")) + ".")),
    # 수정 단계가 되돌리지 못한 무시 파일(sbmig.core.workspace.unrestorable_note). 파일마다 한 줄이다
    (r"^ignored file not restored: `(?P<path>[^`]+)` \((?P<state>deleted|changed)\) — .+$",
     lambda m: (f"되돌리지 못한 파일: `{m.group('path')}`. 프로젝트의 .gitignore가 숨기는 파일인데 이번 실행의 자동 수정이 "
                + ("이 파일을 지웠고, 결과에는 이 파일이 없습니다." if m.group("state") == "deleted"
                   else "이 파일을 바꿨고, 결과에는 바뀐 내용이 남아 있습니다.")
                + " sbmig가 크기나 개수 제한 때문에 복사본을 두지 않은 파일이라 되돌릴 수 없었습니다. 처음 올린 프로젝트의 파일과 비교해 주세요.")),
    # 지원 종료 라이브러리 마무리가 .gitignore가 숨기는 파일을 바꾸고 되돌리지 못한 경우(완료 단계의 ignored-file-changed 줄)
    ((r"^end-of-life library completion: (?P<files>.+?) could not be put back after a failed try: the project's "
      r"ignore rules hide (?:it|them) and sbmig keeps no copy of ignored files above the shield's limits, .+$"),
     lambda m: ("빌드가 성공한 뒤 지원 종료 라이브러리의 남은 부분을 바꾸다가 자동 수정이 "
                + ", ".join(f"`{x.strip()}`" for x in m.group("files").split(","))
                + " 파일을 바꿨는데 원래대로 되돌리지 못했습니다. 프로젝트의 .gitignore가 숨기는 파일이고 sbmig가 크기나 개수 "
                  "제한 때문에 복사본을 두지 않았습니다. 그래서 이 파일에는 자동 수정이 쓴 내용이 남아 있고, 결과는 어느 "
                  "빌드로도 확인되지 않았습니다. 결과를 쓰기 전에 처음 올린 프로젝트의 파일과 비교해 주세요.")),
    # 지원 종료 라이브러리 마무리가 실패한 시도 뒤 파일을 되돌리지 못한 경우(오케스트레이터의 완료 단계 줄)
    ((r"^end-of-life library completion: (?P<files>.+?) could not be put back after a failed try, so no build "
      r"confirmed the delivered tree; take (?:it|them) from commit (?P<sha>[0-9a-f]+) \(the tree of the last passed "
      r"build\) before using the result$"),
     lambda m: ("빌드가 성공한 뒤 지원 종료 라이브러리의 남은 부분을 바꾸다 빌드가 실패했는데, "
                + ("프로젝트를" if m.group("files") == "the project"
                   else ", ".join(f"`{x.strip()}`" for x in m.group("files").split(",")) + " 파일을")
                + " 원래대로 되돌리지 못했습니다. 그래서 결과는 어느 빌드로도 확인되지 않았습니다. 결과를 쓰기 전에 커밋 "
                + m.group("sha") + "(마지막으로 성공한 빌드의 프로젝트)에서 가져와 주세요.")),
)]}

# 업그레이드를 쓸 수 없어 멈춘 사유 앞에 붙이는 문장. 실행 카드를 읽는 요청자는 설정을 바꿀 수 없으니 누구에게 넘길지부터 쓴다
UPGRADE_UNAVAILABLE_LEAD_KO = ("이 서버의 설정으로는 이 프로젝트의 프레임워크 업그레이드를 진행할 수 없습니다. 업로드한 "
                               "프로젝트는 바꾸지 않았습니다. 다음 내용을 운영 담당자에게 전달해 주세요.")


def _with_unavailable_lead(tmpl: Union[str, Callable[[re.Match[str]], str]]) -> Callable[[re.Match[str]], str]:
    """업그레이드를 쓸 수 없다는 줄의 번역 앞에 운영 담당자에게 전달해 달라는 문장을 붙이는 번역 함수를 만든다.
    ``tmpl``은 패턴 표에 있던 원래 번역(문자열 또는 함수)이다."""
    def ko(m: re.Match[str]) -> str:
        detail = m.expand(tmpl) if isinstance(tmpl, str) else tmpl(m)
        return f"{UPGRADE_UNAVAILABLE_LEAD_KO} {detail}"
    return ko


PATTERNS["ko"] = [(rx, _with_unavailable_lead(t) if rx.pattern.startswith("^framework upgrade is not available: ")
                   else t) for rx, t in PATTERNS["ko"]]


# 프레임워크가 쓰는 라이브러리를 그대로 둔다는 인계 줄(sbmig.analyze.framework_libs.kept_line)
# 역할 이름은 조사까지 붙인 한국어로 둔다
_KEPT_ROLE_KO = {"cache manager": "캐시 관리자는"}
_KEPT_JAVA = "Java, does not compile on Spring 6+: "
_KEPT_XML = "Spring XML bean class, the application does not start: "
_KEPT_RE = re.compile(
    r"^(?P<label>[^`]+?)(?: \(`(?P<group>[^`]+)`\))? stays as it is: the (?P<fw>.+?) framework(?:'s (?P<role>[a-z ]+))? "
    r"runs on it(?:\. Spring 6 removed its adapter package `(?P<pkg>[^`]+)`(?:(?: \((?P<classes>[^()]*)\))?, which the "
    r"project names itself: (?P<parts>.+)\. Replace the project's own beans of that package; only those beans "
    r"change)?)?(?P<stopped>\. The upgrade stopped midway, so the files were checked as it left them)?"
    r"(?P<notall>\. Not every file of the project could be checked for that package)?$")


def _kept_files_ko(files: str) -> str:
    m = re.match(r"^(?P<shown>.*) \(\+(?P<n>\d+) more\)$", files)
    return f"{m.group('shown')} 외 {m.group('n')}개" if m else files


def _kept_parts_ko(parts: str) -> list[str] | None:
    """연결 클래스를 쓰는 파일 부분을 종류마다 한국어 문장으로 바꾼다. 모양이 다르면 None을 반환한다."""
    marks = [(m.start(), m.group(0)) for m in re.finditer(re.escape(_KEPT_JAVA) + "|" + re.escape(_KEPT_XML), parts)]
    if not marks or marks[0][0] != 0:
        return None
    out: list[str] = []
    for i, (at, mark) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(parts)
        files = parts[at + len(mark):end]
        if i + 1 < len(marks):
            if not files.endswith("; "):
                return None
            files = files[:-2]
        files = _kept_files_ko(files)
        if mark == _KEPT_JAVA:
            out.append(f"Java 파일(Spring 6부터 컴파일되지 않습니다): {files}.")
        else:
            out.append(f"Spring XML에서 Bean 클래스로 쓴 파일(애플리케이션이 기동하지 않습니다): {files}.")
    return out


def _kept_library_ko(m: re.Match[str]) -> str:
    """사내 프레임워크가 쓰는 라이브러리라서 바꾸지 않고 그대로 둔다는 줄을 한국어로 바꾼다.
    Spring 6에서 없어진 연결 클래스를 프로젝트가 직접 쓰면 그 파일을 나열하고 그 Bean만 바꿔 달라고 쓴다.
    파일 목록의 모양을 알 수 없으면 영어 줄을 그대로 반환한다."""
    fw = m.group("fw")
    who = "사내 프레임워크" if fw == "in-house" else f"{fw} 프레임워크"
    lib = f"{m.group('label')}(`{m.group('group')}`)" if m.group("group") else m.group("label")
    role = _KEPT_ROLE_KO.get(m.group("role") or "")
    head = (f"{who}의 {role} {lib} 라이브러리를 씁니다." if role else f"{who}는 {lib} 라이브러리를 씁니다.") + \
        " 그래서 이 라이브러리는 바꾸지 않고 그대로 둡니다."
    out = [head]
    if m.group("pkg"):
        classes = f"({m.group('classes')})" if m.group("classes") else ""
        out.append(f"다만 Spring 6부터는 Spring이 제공하던 연결 클래스의 패키지가 없어졌습니다: `{m.group('pkg')}`{classes}.")
        if m.group("parts"):
            parts = _kept_parts_ko(m.group("parts"))
            if parts is None:
                return m.group(0)
            out += ["프로젝트에서 이 패키지를 직접 쓰는 파일은 다음과 같습니다.", *parts,
                    "이 패키지의 클래스로 만든 프로젝트의 Bean만 바꿔 주세요."]
    if m.group("stopped"):
        out.append("업그레이드가 중간에 멈춰서, 파일은 업그레이드가 멈춘 상태 그대로 확인했습니다.")
    if m.group("notall"):
        out.append("프로젝트의 파일을 모두 확인하지는 못해서, 이 패키지를 쓰는 파일이 더 있을 수 있습니다."
                   if m.group("parts") else
                   "프로젝트의 파일을 모두 확인하지는 못해서, 이 패키지를 쓰는 파일이 있는지는 알 수 없습니다.")
    return " ".join(out)


PATTERNS["ko"].insert(0, (_KEPT_RE, _kept_library_ko))

# tr이 채우는 값 가운데 tr_line으로 한 번 더 번역하는 값의 이름. 저장된 영어 줄(설정 값, 검토 메모)이 들어온다
_LINE_FIELDS: dict[str, tuple[str, ...]] = {
    "Prices: {note}.": ("note",),
    "skipped ({note})": ("note",),
    "failed — no usable answer, the build went ahead ({note})": ("note",),
}


def normalize(lang: object) -> str:
    """언어 코드를 지원하는 값으로 정리한다. None이나 오타 같은 다른 값이면 "en"을 반환한다."""
    s = str(lang or "en").strip().lower()
    return s if s in LANGUAGES else "en"


def tr(lang: str, text: str, **fmt: object) -> str:
    """영어 원문 ``text``를 ``lang`` 언어로 번역한다. ``fmt``가 있으면 ``str.format``으로 값을 채운다.
    번역이 없으면 영어를 그대로 쓴다. ``en``이면 번역하지 않는다.
    ``_LINE_FIELDS``에 있는 값은 채우기 전에 ``tr_line``으로 번역한다."""
    s = text
    if lang != "en":
        s = STRINGS.get(lang, {}).get(text) or text
        for name in _LINE_FIELDS.get(text, ()):
            if name in fmt:
                fmt[name] = tr_line(lang, str(fmt[name]))
    return s.format(**fmt) if fmt else s


def tr_line(lang: str, line: str) -> str:
    """저장된 영어 줄 하나를 ``PATTERNS``의 첫 번째로 맞는 패턴으로 번역한다.
    ``en``이거나 맞는 패턴이 없으면 그대로 반환한다.
    - ``run aborted: <사유>`` 줄은 앞부분과 사유를 따로 번역한다. 저널 ``abort``의 사유만 오면 바로 번역한다
    - 맞는 패턴이 없으면 ``_TAIL_SEPARATORS``로 앞 문장과 뒷부분을 나눠 따로 번역한다"""
    if lang == "en":
        return line
    # 후속 조치로 저장된 중단 사유("run aborted: <사유>")는 앞부분과 사유를 따로 번역한다
    if line.startswith(ABORT_PREFIX) and lang in ABORT_LABEL:
        return ABORT_LABEL[lang] + tr_line(lang, line[len(ABORT_PREFIX):])
    for rx, tmpl in PATTERNS.get(lang, []):
        m = rx.match(line)
        if m:
            # 값에 따라 문장 모양이 달라지는 규칙(선택 그룹, 경로 구분자 변환)은 함수로 둔다
            return m.expand(tmpl) if isinstance(tmpl, str) else tmpl(m)
    # 차단 항목의 조치 문구 뒤에는 검색 기록, 찾지 못한 소유 클래스, EOL 권고가 붙을 수 있다. 나눠서 따로 번역한다
    for sep in _TAIL_SEPARATORS:
        if sep in line:
            head, tail = line.split(sep, 1)
            tail = sep[2:] + tail
            head_ko = tr_line(lang, head)
            # 번역된 앞 문장은 마침표로 끝난다. 그러면 공백으로 잇고, 영어 그대로면 원래 구분자를 쓴다
            joint = " " if head_ko != head and head_ko.rstrip().endswith(".") else "; "
            return f"{head_ko}{joint}{tr_line(lang, tail)}"
    return line


ABORT_PREFIX = "run aborted: "                 # Orchestrator._abort가 후속 조치 앞에 붙이는 문구
ABORT_LABEL = {"ko": "실행 중단: "}

_TAIL_SEPARATORS = ("; repository search for a jakarta build of ", "; the library behind ", "; EOL: ",
                    "; the repository search by the file name ")


def _unconfirmed_family_ko(why: str) -> str:
    """프레임워크의 옛 빌드인지 확인하지 못한 이유를 한국어 구절로 바꾼다. 모르는 이유는 jar를 읽지 못한 것으로 쓴다."""
    m = re.match(r"^the jar of (?P<x>\S+) could not be read$", why or "")
    if m:
        return "비교할 프레임워크 jar 파일을 읽지 못해(" + m.group("x") + ")"
    if (why or "").startswith("the project declares no framework library"):
        return "비교할 프레임워크 라이브러리가 프로젝트에 선언되어 있지 않아"
    return "그 jar 파일을 읽지 못해"
