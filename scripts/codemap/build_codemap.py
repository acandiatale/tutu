#!/usr/bin/env python3
"""Build docs/workflow/codemap.html from the call tables of docs/workflow/*.md.

One offline HTML file (no CDN, no web font). Every node is `file:function`, taken from a call-table row that
tests/docs/test_workflow_docs.py checks against the code. The paths by condition (PATHS below) name rows of those
tables; a name the tables do not hold stops the build.

    python scripts/codemap/build_codemap.py            write the page
    python scripts/codemap/build_codemap.py --check    exit 1 when the page is not current
"""
from __future__ import annotations

import html
import re
import sys
from pathlib import Path

OUT = "docs/workflow/codemap.html"
DOCS = [("01", "01-entry.md"), ("02", "02-migration.md"), ("02b", "02b-migration-fix-loop.md"),
        ("03", "03-migration-framework.md"), ("04", "04-remediation.md")]
HEADER = re.compile(r"^\|\s*순서\s*\|\s*함수\s*\|\s*파일\s*\|\s*하는 일\s*\|\s*$")
TICK = re.compile(r"`([^`]+)`")
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")

# ---------------------------------------------------------------------------- paths by condition
# A step is ("<chapter>|<function as the call table writes it>", label, note[, "or"]).
# "or" = an alternative to the step before it (another way in), not the next step.
ENTRY = [
    ("01|RunManager.start_file", "업로드 접수", "웹에서 올린 ZIP을 `POST /api/runs`로 받습니다. 서버 설정에 요청 값을 겹쳐 이 실행의 설정을 정하고 실행 id를 만듭니다."),
    ("01|RunManager._start_job", "Job 모드: 실행을 대기열에 넣기",
     "웹 모드가 `k8s-job`이나 `local-job`이면 실행을 대기열에 넣고, 실제 작업은 따로 뜨는 Worker에 맡깁니다. "
     "`in-process`면 이 단계 없이 웹 프로세스의 작업 스레드가 Orchestrator를 바로 부릅니다."),
    ("01|main", "빌드 파드의 Worker", 
     "일을 시작하기 전에 요청 내용, 접수 때 고정한 값(zip sha256, 설정 해시, sbmig 버전), 환경 변수가 맞는지 확인합니다. "
     "하나라도 다르면 시작하지 않고 exit 3으로 끝냅니다."),
    ("01|Orchestrator.run", "엔진 고르기", 
     "단계를 어떤 엔진으로 돌릴지 고릅니다. `loop.engine`이 `graph`(기본)면 `run_graph`가, `inline`이면 "
     "`Orchestrator._run`이 단계를 부릅니다. 부르는 순서는 같습니다."),
    ("01|build_graph", "그래프 만들기",
     "실행 방식에 맞는 단계를 이어 그래프를 만듭니다. `full`이면 intake → analyze → plan → phase × N → finalize → remediation "
     "순서이고, `remediation`이면 intake → remediation → finalize 순서입니다."),
]
FRAMEWORK_MODE = ("03|parse_framework_mode", "처리 방법 정하기",
                  "프레임워크 프로젝트를 어떻게 바꿀지 `framework_mode` 값(`reduced`, `convert`, `upgrade`)으로 정합니다. "
                  "업로드할 때 고르지 않았으면 서버 기본값을 쓰고, 그 기본값을 쓸 수 없는 서버면 `reduced`로 정합니다.")
FINALIZE = ("02|Orchestrator._finalize", "마무리",
            "실행이 성공했는지 판단하고 차단 목록과 인수인계를 정리합니다. 오류 목록은 KB에도 남깁니다. "
            "그다음 `report.json`, `report.md`, `changes.patch`, `result.zip`을 만듭니다. 중간에 멈춘 실행도 이 단계를 거칩니다.")
CHAIN = ("04|_chain_remediation", "이관 뒤 취약점 조치",
         "`remediation.after_migration`이 켜져 있으면 이관이 끝난 뒤 같은 파드에서 취약점 조치를 이어서 합니다. "
         "IVAS 접속 값이 없으면 건너뜁니다.")
REMEDIATION = [
    ("04|run_remediation", "조치 그래프 실행", 
     "저장된 상태의 `state.next_node`가 가리키는 단계부터 조치를 시작합니다. 이미 끝난 조치면 바로 END로 갑니다."),
    ("04|_baseline_build", "조치 전 빌드", 
     "프로젝트를 고치기 전에 그대로 빌드되는지 확인합니다. 필요한 설정이나 도구가 준비되지 않았으면 FAILED `not_ready`로, "
     "승인되지 않은 저장소가 pom에 있는 것처럼 받을 수 없는 설정이 있으면 FAILED `execution_boundary_refused`로, "
     "빌드가 실패하면 FAILED `baseline_build_failed`로 끝납니다."),
    ("04|_baseline_scan", "조치 전 IVAS 검사",
     "고치기 전의 취약점을 IVAS로 검사합니다. 조치할 취약점이 없으면 원본을 결과 ZIP으로 두고 evaluate로 갑니다. "
     "업로드가 됐는지 알 수 없으면 AWAITING_CONFIRMATION으로 멈추고, 검사가 끝나지 않으면 INCOMPLETE `scan_incomplete`로 끝납니다."),
    ("04|_inventory", "pom 조사", 
     "취약한 라이브러리의 버전이 어느 pom에서 정해지는지 조사해 목록(인벤토리)을 만듭니다. "
     "의존성을 다 읽지 못했거나 목록이 불완전하면 INCOMPLETE로 끝납니다."),
    ("04|_plan", "제안 만들기", "어떤 버전을 얼마로 올릴지 제안을 만듭니다. 적용할 제안이 없으면 evaluate로 갑니다."),
    ("04|_apply", "수정본 만들기", 
     "프로젝트를 복사한 수정본에 제안을 적용합니다. 적용된 제안이 없으면 evaluate로 갑니다. "
     "계획한 글자 말고 다른 곳까지 바뀌었으면 FAILED `text_only_violation`으로 끝납니다."),
    ("04|_build", "수정본 빌드",
     "수정본이 빌드되는지 확인합니다. 버전을 올린 탓에 다른 아티팩트를 찾지 못하면 그 올림을 되돌리고 다시 빌드합니다. "
     "검사 결과에 고친 버전이 없어 sbmig가 고른 버전이 빌드를 깨면 되돌리기 전에 수정 루프를 먼저 돌립니다. "
     "끝내 실패하면 FAILED `candidate_build_failed`로 끝납니다."),
    ("04|_verify", "해석 검증과 확정", 
     "빌드한 수정본의 버전이 계획대로 바뀌었는지 확인하고 확정합니다. 효과 없는 override만 문제면 그것을 빼고 다시 확인합니다. "
     "다른 문제가 있으면 FAILED `resolution_mismatch`로 끝납니다."),
    ("04|_freeze_delivery", "결과 ZIP 만들기", "확정한 수정본을 묶어 결과 ZIP을 만듭니다."),
    ("04|_rescan", "결과 ZIP 재검사", 
     "만든 결과 ZIP을 IVAS로 다시 검사합니다. 검사한 파일의 sha256이 결과 ZIP과 다르면 FAILED `zip_hash_mismatch`로, "
     "검사가 끝나지 않으면 INCOMPLETE로 끝납니다."),
    ("04|_evaluate", "다음 라운드인가, 끝인가",
     "한 번 더 고칠지 정합니다. 취약점이 남았고, 이번 라운드가 확정됐고, 라운드 수가 `max_rounds`보다 작으면 pom 조사로 돌아갑니다. "
     "아니면 SUCCEEDED나 INCOMPLETE로 끝냅니다."),
    ("04|_report", "보고서 쓰기", "조치 결과를 `report.json`, `report.md`, `fix.patch`로 남깁니다."),
]
PATHS = [
    ("entry", "입구", "웹에서 올린 프로젝트가 오케스트레이터에 닿을 때까지의 길입니다. 모든 실행이 이 길을 지나갑니다.", ENTRY),
    ("general", "일반 프로젝트 전체 이관", "이관 실행(실행 방식 full)이고 사내 프레임워크 프로젝트가 아닐 때 지나가는 길입니다.", [
        ("02|Orchestrator.step_intake", "접수",
         "변환할 수 있는 프로젝트인지 확인하고 준비합니다. setup 훅, git 스냅샷, 사전 점검, Struts 1 검사, JDK의 tools.jar 선언 지우기, "
         "빌드 도구 확인, pom 정리, 원래 프로젝트의 effective pom 캡처를 차례로 합니다. 루트 pom이 없으면 임시로 하나 만들어 "
         "서로 의존하거나 `<parent>`로 이어진 pom을 묶습니다. 받을 수 없는 프로젝트면 여기서 거절하고 끝납니다(exit 3)."),
        ("02|Orchestrator._step_analyze", "분석",
         "프로젝트의 유형과 쓰는 라이브러리를 `analyze_project`로 알아냅니다. 이어서 Oracle ADF 프로젝트인지, 소스 없이 빌드되는 "
         "모듈 묶음(reactor)인지, 루트 pom이 나열하지 않은 pom이 있는지, pom에 없는 동봉 jar가 있는지, 지원이 끝난 라이브러리가 있는지, 루트 pom이 있는지 확인합니다."),
        ("02|Orchestrator._step_plan", "계획",
         "어떤 단계를 돌릴지 `build_plan`으로 정하고, 오류 목록과 수정 루프(`BuildFixLoop`)를 준비합니다. "
         "모듈 밖 폴더의 파일로 빌드하는 모듈이 있으면 표준 폴더로 정리(정규화)한 뒤 분석과 계획을 다시 합니다."),
        ("02|Orchestrator._packaging_observe", "변환 전 산출물 기록",
         "프로젝트를 바꾸기 전에 원래 빌드의 산출물에 무엇이 들어 있는지 기록합니다. 변환이 끝난 뒤 결과와 비교할 때 씁니다."),
        ("02|Orchestrator.step_phase", "변환: transform.rewrite", 
         "OpenRewrite 레시피를 한 번에 돌려 소스와 pom을 바꿉니다. `plan.compile_after_rewrite`가 켜져 있을 때만 "
         "`transform.compile`이 뒤따릅니다."),
        ("02|Orchestrator._step_restructure", "재구성: restructure.*", 
         "프로젝트를 회사 구조에 맞춥니다. 프로젝트에 따라 `restructure.apply`, `boot_pom`, `pom_only`, `msa_pom` 가운데 하나를 씁니다."),
        ("02|Orchestrator._step_review", "구조 검토: restructure.review",
         "바뀐 구조가 회사 규칙에 맞는지 LLM이 검토합니다. `review.enabled`가 켜져 있을 때 돕니다."),
        ("02|Orchestrator._step_verify", "검증 빌드: verify.build", "`mvn clean package`로 빌드가 되는지 확인합니다. 실패하면 수정 루프로 갑니다."),
        ("02b|Orchestrator._verify_fix_loop", "수정 루프",
         "빌드가 실패했을 때만 돌며 오류를 스크립트로 고칩니다. 오류 케이스마다 저장된 스크립트를 다시 써 보고, 안 되면 보강하고, "
         "그래도 안 되면 새로 만듭니다. 루프가 끝나면 최종 빌드를 한 번 더 합니다."),
        ("02|Orchestrator.step_finish", "빌드가 통과한 뒤", 
         "빌드가 통과한 결과를 다듬습니다. 지원이 끝난 라이브러리의 마무리, 버전 표기 정리, 저장소에서 받는 jar 파일 지우기, "
         "산출물 비교, 임시 루트 pom 제거를 차례로 합니다."),
        FINALIZE, CHAIN]),
    ("fw-reduced", "프레임워크: JDK 21, Jakarta만", "사내 프레임워크 프로젝트를 처리 방법 reduced로 돌릴 때입니다. 프레임워크는 그대로 두고 JDK 21과 Jakarta만 적용합니다.", [
        FRAMEWORK_MODE,
        ("02|Orchestrator.step_intake", "접수", "일반 프로젝트의 접수와 같습니다."),
        ("03|analyze_project", "분석: 프레임워크 검출", 
         "사내 프레임워크를 쓰는지 pom과 파일에서 찾습니다. 찾으면 플래그 `framework-project`를 붙입니다. "
         "프레임워크 버전이 지원하는 가장 낮은 버전(하한)보다 낮으면 거절합니다(exit 3)."),
        ("03|build_plan", "계획: 줄인 범위", 
         "JDK 21과 Jakarta만 다루는 범위(`jdk-jakarta`)로 계획을 세웁니다. "
         "단계는 `transform.rewrite` → `transform.jsp_jakarta` → `verify.build` 순서입니다."),
        ("03|Orchestrator._step_rewrite", "변환: transform.rewrite", "OpenRewrite로 소스를 바꿉니다. 줄인 범위에 드는 레시피만 돕니다."),
        ("03|Orchestrator._step_jsp_jakarta", "변환: transform.jsp_jakarta",
         "OpenRewrite가 읽지 않는 JSP와 태그 파일에서 javax 이름을 jakarta로 바꿉니다."),
        ("03|Orchestrator._verify_fix_loop", "검증 빌드", 
         "바꾼 프로젝트가 빌드되는지 확인합니다. `framework.fix_loop`가 `false`(기본)면 수정 루프 없이 한 번만 빌드합니다."),
        ("03|Orchestrator._end_generated_root", "임시 루트 pom 지우기", 
         "루트 pom이 없던 프로젝트에 접수가 임시로 만든 루트 pom을 지웁니다. 프로젝트 구조를 그대로 두는 실행에서만 합니다."),
        FINALIZE,
        ("03|conversion_complete", "결과 읽기", 
         "변환을 끝낸 실행이면 빌드가 실패했어도 완료로 표시합니다. `success`, 종료 코드, `build=` 값은 바꾸지 않습니다."),
        CHAIN]),
    ("fw-upgrade", "프레임워크: 업그레이드", "사내 프레임워크 프로젝트를 처리 방법 upgrade로 돌릴 때입니다. 프로젝트 구조는 두고 프레임워크 버전을 올립니다.", [
        FRAMEWORK_MODE,
        ("03|Orchestrator._intake_upgrade", "접수: 업그레이드 결정", 
         "프레임워크를 올릴지 정합니다. 올리기로 하면 `_upgrade_pending`에 적어 두기만 하고, 프로젝트 파일은 아직 바꾸지 않습니다."),
        ("03|analyze_project", "분석: 프레임워크 검출", 
         "사내 프레임워크를 쓰는지 찾고, 업그레이드할 실행이면 `way=upgrade`, `scope=jdk-jakarta`로 표시합니다."),
        ("03|build_plan", "계획",
         "단계를 `transform.rewrite` → `transform.jsp_jakarta` → `transform.framework_upgrade` → `verify.build` 순서로 정합니다."),
        ("03|Orchestrator._step_rewrite", "변환: transform.rewrite", "프레임워크를 올리기 전에 OpenRewrite 레시피를 먼저 돌려 소스를 JDK 21과 Jakarta에 맞춥니다."),
        ("03|Orchestrator._step_jsp_jakarta", "변환: transform.jsp_jakarta",
         "OpenRewrite가 읽지 않는 JSP와 태그 파일에서 javax 이름을 jakarta로 바꿉니다."),
        ("03|Orchestrator._step_framework_upgrade", "변환: transform.framework_upgrade", 
         "프레임워크를 새 버전으로 올립니다. 접수에서 올리기로 정한 실행에서만 돕니다."),
        ("03|upgrade_project", "업그레이드 파이프라인", "pom, `web.xml`, 컨텍스트 XML에서 고칠 곳과 시작 클래스처럼 새로 만들 파일을 정합니다."),
        ("03|Orchestrator._verify_fix_loop", "검증 빌드와 수정 루프", 
         "올린 프로젝트가 빌드되는지 확인합니다. 실패했고 `upgrade.fix_loop`가 `true`(기본)면 수정 루프로 오류를 고칩니다."),
        ("03|Orchestrator._bean_java", "XML 빈 정의를 Java 설정으로",
         "이번 실행이 만든 애플리케이션 클래스가 불러오는 XML의 빈 정의를 LLM이 Java 설정으로 옮깁니다. "
         "다시 빌드해서 통과한 파일만 남깁니다."),
        ("03|Orchestrator._end_generated_root", "임시 루트 pom 지우기", 
         "루트 pom이 없던 프로젝트에 접수가 임시로 만든 루트 pom을 지웁니다. 프로젝트 구조를 그대로 두는 실행에서만 합니다."),
        FINALIZE, CHAIN]),
    ("fw-convert", "프레임워크: 사내 규정 전환", "사내 프레임워크 프로젝트를 처리 방법 convert로 돌릴 때입니다. 사내 규정에 맞는 Spring Boot 프로젝트를 새로 만들어 바꿔 넣습니다.", [
        FRAMEWORK_MODE,
        ("03|check_intake", "접수: 버전 하한 검사", 
         "프로젝트를 바꾸기 전에 프레임워크 버전을 확인합니다. 지원하는 가장 낮은 버전(하한)보다 낮으면 거절합니다(exit 3)."),
        ("03|Orchestrator._intake_convert", "접수: 사내 규정 전환", 
         "사내 규정의 Spring Boot 프로젝트로 바꾸는 일을 시작합니다. 전환할 것이 없으면 프로젝트를 그대로 두고 다음 단계로 갑니다."),
        ("03|convert_project", "생성 프로젝트 만들기", "원본을 읽어 새 Spring Boot 프로젝트를 출력 폴더에 만듭니다. 원본은 건드리지 않습니다."),
        ("03|_carry_plan", "원본 코드 옮기기",
         "원본의 클래스, 라이브러리, 빈 설정 가운데 새 프로젝트로 그대로 옮길 것을 정합니다."),
        ("03|result_problem", "작업 트리 바꿔 넣기", 
         "만든 프로젝트를 쓸 수 있는지 먼저 확인합니다. 문제가 없으면 작업 트리를 생성 프로젝트로 바꾸고 커밋합니다."),
        ("02|Orchestrator._step_plan", "계획부터 검증 빌드까지", 
         "여기부터는 범위가 `full`이고, 일반 프로젝트의 전체 이관과 같은 단계를 지나갑니다."),
        ("03|Orchestrator._convert_port", "프레임워크 클래스 옮겨 쓰기", 
         "옛 프레임워크를 쓰고 있어 옮기지 못한 클래스를 LLM이 다시 씁니다. 빌드가 통과한 전환 실행에서만 합니다."),
        ("03|Orchestrator._bean_java", "XML 빈 정의를 Java 설정으로", 
         "이번 실행이 만든 애플리케이션 클래스가 불러오는 XML의 빈 정의를 LLM이 Java 설정으로 옮깁니다. "
         "다시 빌드해서 통과한 파일만 남깁니다."),
        FINALIZE, CHAIN]),
    ("remediation", "취약점 조치", "취약점 조치를 시작하는 곳은 셋이고, 시작한 뒤에는 모두 같은 그래프를 지나갑니다.", [
        ("04|_chain_remediation", "시작점 A: 이관에 이어서", "이관이 끝나면 같은 파드에서 바로 이어집니다."),
        ("04|Orchestrator.step_remediation", "시작점 B: 실행 방식 remediation",
         "이관 없이 취약점 조치만 하는 실행입니다. 접수는 `edits=False`로 돌아 프로젝트를 바꾸지 않습니다. "
         "이 프로젝트를 빌드할 JDK도 여기서 고릅니다.", "or"),
        ("04|RemediationManager.submit", "시작점 C: POST /api/remediations", 
         "ZIP을 따로 올려 조치만 요청하는 API입니다. 웹 모드가 `in-process`일 때만 쓸 수 있습니다.", "or"),
    ] + REMEDIATION),
]


# ---------------------------------------------------------------------------- flow charts by project case
# A node is (id, column, row, kind, title, ref, sub). kind: start | step | dec | bad | ok. ref is "<chapter>|<function>"
# or "". sub is up to two short lines ("\n"). An edge is (from, to, label, route): route "" picks a straight line or
# "across, then down"; "VH" is "down, then across"; "L<n>" goes around the left side in lane n (jumps and loops).
def _case_chart(analyze: str, recipes: str, plan_ref: str, question, main, alt, verify: str = "mvn clean package"):
    n = [("up", 1, 0, "start", "업로드 (실행 방식 full)", "01|RunManager.start_file", ""),
         ("intake", 1, 1, "step", "접수", "02|Orchestrator.step_intake", ""),
         ("q1", 1, 2, "dec", "받을 수 있는 프로젝트인가", "", "Struts 1, Ant, Gradle이거나\n빌드 파일이 없으면 아니요"),
         ("x1", 2, 2, "bad", "거절 (exit 3)", "", "변환 없이 종료"),
         ("an", 1, 3, "step", "분석", "02|Orchestrator._step_analyze", analyze),
         ("q2", 1, 4, "dec", "Oracle ADF 프로젝트인가", "", "근거가 둘 이상이면 예"),
         ("x2", 2, 4, "bad", "거절 (exit 3)", "", "ADF는 변환 대상 아님"),
         ("plan", 1, 5, "step", "계획", plan_ref, ""),
         ("rw", 1, 6, "step", "변환: transform.rewrite", "02|Orchestrator._step_rewrite", recipes)]
    e = [("up", "intake", "", ""), ("intake", "q1", "", ""), ("q1", "x1", "아니요", ""), ("q1", "an", "예", ""),
         ("an", "q2", "", ""), ("q2", "x2", "예", ""), ("q2", "plan", "아니요", ""), ("plan", "rw", "", "")]
    r = 7
    if question:
        n += [("q3", 1, r, "dec", question[0], "", question[1]),
              ("rs", 1, r + 1, "step", main[0], "02|Orchestrator._step_restructure", main[1]),
              ("alt", 2, r + 1, "step", alt[0], "02|Orchestrator._step_restructure", alt[1])]
        e += [("rw", "q3", "", ""), ("q3", "rs", "예", ""), ("q3", "alt", "아니요", ""), ("alt", "rv", "", "VH")]
        r += 2
    else:
        n.append(("rs", 1, r, "step", main[0], "02|Orchestrator._step_restructure", main[1]))
        e.append(("rw", "rs", "", ""))
        r += 1
    n += [("rv", 1, r, "step", "구조 검토: restructure.review", "02|Orchestrator._step_review", "review.enabled일 때"),
          ("vf", 1, r + 1, "step", "검증 빌드: verify.build", "02|Orchestrator._step_verify", verify),
          ("q4", 1, r + 2, "dec", "BUILD SUCCESS인가", "", ""),
          ("fix", 2, r + 2, "step", "수정 루프", "02b|Orchestrator._verify_fix_loop", "재사용, 보강, 새 스크립트"),
          ("fin", 1, r + 3, "step", "빌드가 통과한 뒤", "02|Orchestrator.step_finish", "라이브러리 마무리, 버전 정리"),
          ("end", 1, r + 4, "step", "마무리와 보고서", "02|Orchestrator._finalize", "report.md, result.zip"),
          ("q5", 1, r + 5, "dec", "이관 뒤 조치가 켜져 있는가", "", "remediation.after_migration"),
          ("rem", 2, r + 5, "step", "취약점 조치", "04|_chain_remediation", "같은 파드에서 실행"),
          ("done", 1, r + 6, "ok", "끝", "", "")]
    e += [("rs", "rv", "", ""), ("rv", "vf", "", ""), ("vf", "q4", "", ""), ("q4", "fix", "아니요", ""),
          ("fix", "fin", "최종 빌드 한 번 더", "VH"), ("q4", "fin", "예", ""), ("fin", "end", "", ""),
          ("end", "q5", "", ""), ("q5", "rem", "예", ""), ("q5", "done", "아니요", "")]
    return n, e


_SPLIT = ("재구성: restructure.apply", "{name}-boot, -back으로 분리\n웹 자원이 있으면 -front도")
_POM_ONLY = ("재구성: restructure.pom_only", "모듈 분리 없이 pom만 수정")
_SOURCES = ("Java 소스가 있는가", "")
_FRAMEWORK = (
    [("s", 1, 0, "start", "사내 프레임워크 프로젝트", "", "업로드할 때 처리 방법 선택"),
     ("m", 1, 1, "step", "처리 방법 정하기", "03|parse_framework_mode", "값이 없으면 framework.mode\n(기본 upgrade)"),
     ("q", 1, 2, "dec", "어떤 처리 방법인가", "", "framework_mode 값"),
     ("r1", 0, 3, "step", "접수", "02|Orchestrator.step_intake", "일반 프로젝트와 동일"),
     ("r2", 0, 4, "step", "분석: 프레임워크 검출", "03|Orchestrator._check_framework", "하한보다 낮으면 거절 (exit 3)"),
     ("r3", 0, 5, "step", "변환: rewrite, jsp_jakarta", "03|Orchestrator._step_jsp_jakarta", "JDK 21, Jakarta만 적용"),
     ("r4", 0, 6, "step", "검증 빌드", "03|Orchestrator._verify_fix_loop", "framework.fix_loop가 false면\n수정 루프 없이 빌드 한 번"),
     ("u1", 1, 3, "step", "접수: 업그레이드 결정", "03|Orchestrator._intake_upgrade", "쓸 수 없는 설정이면 실행 종료"),
     ("u2", 1, 4, "step", "분석: 업그레이드 표시", "03|Orchestrator._mark_upgraded", "way=upgrade, scope=jdk-jakarta"),
     ("u3", 1, 5, "step", "변환: framework_upgrade", "03|Orchestrator._step_framework_upgrade", "rewrite, jsp_jakarta 다음에 실행"),
     ("u4", 1, 6, "step", "업그레이드 파이프라인", "03|upgrade_project", "pom, web.xml, 컨텍스트 XML"),
     ("u5", 1, 7, "step", "검증 빌드와 수정 루프", "03|Orchestrator._verify_fix_loop", "upgrade.fix_loop가 true면 수정"),
     ("u6", 1, 8, "step", "XML 빈 정의를 Java 설정으로", "03|Orchestrator._bean_java", "빌드가 모두 통과할 때만 유지"),
     ("c1", 2, 3, "step", "접수: 버전 하한 검사", "03|check_intake", "하한보다 낮으면 거절 (exit 3)"),
     ("c2", 2, 4, "step", "접수: 사내 규정 전환", "03|Orchestrator._intake_convert", "전환할 것이 없으면 reduced처럼 계속"),
     ("c3", 2, 5, "step", "생성 프로젝트 만들기", "03|convert_project", "작업 트리를 바꿔 넣고 커밋"),
     ("c4", 2, 6, "step", "계획부터 검증 빌드까지", "02|Orchestrator._step_plan", "scope full. 일반 이관과 같은 단계"),
     ("c5", 2, 7, "step", "프레임워크 클래스 옮겨 쓰기", "03|Orchestrator._convert_port", "빌드가 통과한 전환 실행만"),
     ("c6", 2, 8, "step", "XML 빈 정의를 Java 설정으로", "03|Orchestrator._bean_java", ""),
     ("f", 1, 9, "step", "마무리와 보고서", "02|Orchestrator._finalize", "변환이 끝난 실행은 완료로 표시"),
     ("d", 1, 10, "ok", "끝", "", "")],
    [("s", "m", "", ""), ("m", "q", "", ""), ("q", "r1", "reduced", ""), ("q", "u1", "upgrade", ""), ("q", "c1", "convert", ""),
     ("r1", "r2", "", ""), ("r2", "r3", "", ""), ("r3", "r4", "", ""), ("r4", "f", "", "VH"),
     ("u1", "u2", "", ""), ("u2", "u3", "", ""), ("u3", "u4", "", ""), ("u4", "u5", "", ""), ("u5", "u6", "", ""), ("u6", "f", "", ""),
     ("c1", "c2", "", ""), ("c2", "c3", "", ""), ("c3", "c4", "", ""), ("c4", "c5", "", ""), ("c5", "c6", "", ""), ("c6", "f", "", "VH"),
     ("f", "d", "", "")])
_REMEDIATION = (
    [("a", 0, 0, "start", "시작점 A: 이관에 이어서", "04|_chain_remediation", ""),
     ("b", 1, 0, "start", "시작점 B: 실행 방식 remediation", "04|Orchestrator.step_remediation", ""),
     ("c", 2, 0, "start", "시작점 C: /api/remediations", "04|RemediationManager.submit", ""),
     ("run", 1, 1, "step", "조치 그래프 실행", "04|run_remediation", "state.next_node부터 시작"),
     ("bb", 1, 2, "step", "baseline_build: 조치 전 빌드", "04|_baseline_build", ""),
     ("bbx", 2, 2, "bad", "FAILED", "", "not_ready, baseline_build_failed\nexecution_boundary_refused"),
     ("bs", 1, 3, "step", "baseline_scan: 조치 전 IVAS 검사", "04|_baseline_scan", ""),
     ("bsx", 2, 3, "bad", "멈춤", "", "AWAITING_CONFIRMATION\nINCOMPLETE scan_incomplete"),
     ("inv", 1, 4, "step", "inventory: pom 조사", "04|_inventory", ""),
     ("invx", 2, 4, "bad", "INCOMPLETE", "", "해석이나 인벤토리가 불완전"),
     ("pl", 1, 5, "step", "plan: 제안 만들기", "04|_plan", ""),
     ("ap", 1, 6, "step", "apply: 수정본 만들기", "04|_apply", ""),
     ("apx", 2, 6, "bad", "FAILED", "", "text_only_violation"),
     ("bu", 1, 7, "step", "build: 수정본 빌드", "04|_build", "올림 되돌리기, 수정 루프, 확인 빌드"),
     ("bux", 2, 7, "bad", "FAILED", "", "candidate_build_failed\nresolution_mismatch"),
     ("fr", 1, 8, "step", "freeze_delivery: 결과 ZIP", "04|_freeze_delivery", ""),
     ("rs", 1, 9, "step", "rescan: 결과 ZIP 재검사", "04|_rescan", ""),
     ("rsx", 2, 9, "bad", "멈춤", "", "FAILED zip_hash_mismatch\nINCOMPLETE scan_incomplete"),
     ("ev", 1, 10, "dec", "evaluate: 다음 라운드인가", "04|_evaluate", ""),
     ("rp", 1, 11, "step", "report: 보고서 쓰기", "04|_report", "report.json, report.md, fix.patch"),
     ("d", 1, 12, "ok", "끝", "", "SUCCEEDED 또는 INCOMPLETE")],
    [("a", "run", "", "VH"), ("b", "run", "", ""), ("c", "run", "", "VH"), ("run", "bb", "", ""), ("bb", "bbx", "실패", ""),
     ("bb", "bs", "", ""), ("bs", "bsx", "미완료", ""), ("bs", "inv", "", ""), ("bs", "ev", "조치 대상 0건", "L1"),
     ("inv", "invx", "불완전", ""), ("inv", "pl", "", ""), ("pl", "ap", "", ""), ("pl", "ev", "제안 없음", "L2"),
     ("ap", "apx", "계획 밖 변경", ""), ("ap", "bu", "", ""), ("bu", "bux", "끝내 실패", ""), ("bu", "fr", "", ""),
     ("fr", "rs", "", ""), ("rs", "rsx", "실패, 미완료", ""), ("rs", "ev", "", ""),
     ("ev", "inv", "남은 취약점이 있고 라운드가 남음", "L3"), ("ev", "rp", "아니면", ""), ("rp", "d", "", "")])
FLOWS = [
    ("pure", "순수 Java", "Spring도 서블릿도 쓰지 않는 Java 프로젝트입니다(유형 pure_java).",
     _case_chart("유형 pure_java", "jdk21\n+ jakarta: EE javax import가 있을 때", "02|_single_steps", _SOURCES, _SPLIT, _POM_ONLY)),
    ("legacy", "Spring Framework", "Spring Boot 없이 Spring 4, 5와 XML 설정을 쓰는 프로젝트입니다(유형 spring_legacy).",
     _case_chart("유형 spring_legacy", "jdk21 + jakarta + Spring Framework 7\n+ Security, Batch, Hibernate: 쓸 때만",
                 "02|_single_steps", _SOURCES, _SPLIT, _POM_ONLY)),
    ("boot", "Spring Boot", "Spring Boot 2, 3을 쓰는 프로젝트입니다(유형 spring_boot).",
     _case_chart("유형 spring_boot", "jdk21 + Spring Boot 4", "02|_single_steps",
                 ("단일 모듈 Boot 앱인가", "layout.boot_single_module: split"), ("재구성: restructure.apply", "{name}-boot, -back으로 분리"),
                 ("재구성: restructure.boot_pom", "디렉토리 유지, 부모 pom만 교체\nlayout.boot_as_is: in-place일 때"))),
    ("servlet", "Tomcat 서블릿", "Spring 없이 서블릿과 JSP로 만든 프로젝트입니다(유형 servlet_tomcat).",
     _case_chart("유형 servlet_tomcat", "jdk21 + jakarta\n+ Servlet 6에서 없어진 API 정리", "02|_single_steps", _SOURCES, _SPLIT, _POM_ONLY)),
    ("msa", "MSA", "따로 배포하는 서비스가 여럿인 프로젝트입니다. 디렉토리는 그대로 둡니다.",
     _case_chart("서비스 찾기", "서비스마다 transform.rewrite@<서비스>", "02|_msa_steps", None,
                 ("재구성: restructure.msa_pom", "디렉토리 유지\n서비스마다 부모, 필수, 선택 아티팩트"), None,
                 "루트 또는 서비스별 verify.build")),
    ("framework", "사내 프레임워크", "처리 방법에 따라 접수부터 세 갈래로 나뉘었다가 마무리에서 다시 만납니다.", _FRAMEWORK),
    ("remediation", "취약점 조치", "시작하는 곳 셋, 단계마다 멈추는 경우, 라운드를 반복하는 조건을 보여 줍니다.", _REMEDIATION),
]
CW, RH, NW, NH, PX, PY = 360, 124, 292, 90, 84, 16


def _at(n, side: str, dy: int = 0) -> tuple[int, int]:
    x, y = PX + n[1] * CW, PY + n[2] * RH
    return {"t": (x + NW // 2, y), "b": (x + NW // 2, y + NH), "l": (x, y + NH // 2 + dy), "r": (x + NW, y + NH // 2)}[side]


def _edge(a, b, label: str, route: str) -> str:
    if route.startswith("L"):
        (x1, y1), (x2, y2) = _at(a, "l", 12), _at(b, "l", -12)
        d, lab = f"M{x1} {y1}H{min(x1, x2) - 24 * int(route[1:])}V{y2}H{x2}", (x1 - 8, y1 + 16, "end")
    elif a[1] == b[1]:
        (x1, y1), (x2, y2) = _at(a, "b"), _at(b, "t")
        d, lab = f"M{x1} {y1}V{y2}", (x1 + 8, y1 + 17, "start")
    elif a[2] == b[2]:
        (x1, y1), (x2, y2) = (_at(a, "r"), _at(b, "l")) if b[1] > a[1] else (_at(a, "l"), _at(b, "r"))
        d, lab = f"M{x1} {y1}H{x2}", ((x1 + x2) // 2, y1 - 7, "middle")
    elif route == "VH":
        (x1, y1), (x2, y2) = _at(a, "b"), _at(b, "r" if a[1] > b[1] else "l")
        d, lab = f"M{x1} {y1}V{y2}H{x2}", (x1 + 8, y1 + 17, "start")
    else:
        right = b[1] > a[1]
        (x1, y1), (x2, y2) = _at(a, "r" if right else "l"), _at(b, "t")
        d, lab = f"M{x1} {y1}H{x2}V{y2}", (x1 + (8 if right else -8), y1 - 7, "start" if right else "end")
    text = f'<text class="el" x="{lab[0]}" y="{lab[1]}" text-anchor="{lab[2]}">{esc(label)}</text>' if label else ""
    return f'<path class="e" d="{d}" marker-end="url(#ah)"/>{text}'


def flow_svg(spec, rows: list[dict], missing: list[str]) -> str:
    nodes, edges = spec
    by = {n[0]: n for n in nodes}
    w = PX + max(n[1] for n in nodes) * CW + NW + 24
    h = PY * 2 + max(n[2] for n in nodes) * RH + NH
    o = [f'<svg class="flow" viewBox="0 0 {w} {h}" width="{w}" height="{h}">']
    o.extend(_edge(by[a], by[b], label, route) for a, b, label, route in edges)
    for nid, col, rowno, kind, title, ref, sub in nodes:
        x, y = PX + col * CW, PY + rowno * RH
        row = None
        if ref:
            key, func = ref.split("|", 1)
            row = (next((r for r in rows if r["chapter"] == key and r["func"] == func), None)
                   or next((r for r in rows if r["func"] == func), None))
            if row is None:
                missing.append(ref)
        if kind == "dec":
            shape = (f'<polygon points="{x + 18},{y} {x + NW - 18},{y} {x + NW},{y + NH // 2} {x + NW - 18},{y + NH} '
                     f'{x + 18},{y + NH} {x},{y + NH // 2}"/>')
        else:
            shape = f'<rect x="{x}" y="{y}" width="{NW}" height="{NH}" rx="{NH // 2 if kind in ("start", "bad", "ok") else 8}"/>'
        lines = [("tt", title, 17, "")]
        if row is not None:
            lines.append(("tf", row["file"], 15, f' style="--h:{hue(row["file"])}"'))
            lines.append(("tn", row["func"], 15, ""))
        lines.extend(("ts", s, 15, "") for s in sub.split("\n") if s)
        ty = y + (NH - sum(step for _, _, step, _ in lines)) // 2 - 3
        text = []
        for cls, s, step, extra in lines:
            ty += step
            text.append(f'<text class="{cls}" x="{x + NW // 2}" y="{ty}"{extra}>{esc(s)}</text>')
        body = f'<g class="n {kind}">{shape}{"".join(text)}</g>'
        o.append(f'<a href="#{row["id"]}"><title>{esc(row["file"])}:{esc(row["func"])}</title>{body}</a>' if row is not None else body)
    o.append("</svg>")
    return "".join(o)


# ---------------------------------------------------------------------------- reading the documents
def _cells(line: str) -> list[str]:
    return [c.replace("\x00", "|") for c in line.strip().strip("|").replace("\\|", "\x00").split("|")]


def _tick(cell: str) -> str:
    m = TICK.search(cell)
    return m.group(1) if m else cell.strip()


def parse(root: Path) -> list[dict]:
    """Chapters: {key, file, title, glance, sections: [{id, level, title, lead, rows, tables}]}."""
    chapters = []
    for ci, (key, name) in enumerate(DOCS):
        lines = (root / "docs/workflow" / name).read_text(encoding="utf-8").splitlines()
        ch = {"key": key, "file": name, "title": "", "glance": "", "sections": []}
        sec, fence, para, table, n = None, None, [], None, 0

        def end_para():
            if sec is not None and para and not sec["rows"] and not sec["tables"]:
                sec["paras"].append(" ".join(para))
            para.clear()

        for line in lines:
            if fence is not None:
                if line.startswith("```"):
                    if sec is not None and "한눈에" in sec["title"] and not ch["glance"]:
                        ch["glance"] = "\n".join(fence)
                    fence = None
                else:
                    fence.append(line)
                continue
            if line.startswith("```"):
                end_para(); table = None; fence = []
                continue
            m = re.match(r"^(#{1,3}) (.+)$", line)
            if m:
                end_para(); table = None
                if len(m.group(1)) == 1:
                    ch["title"] = m.group(2)
                else:
                    sec = {"id": f"s{ci}-{len(ch['sections'])}", "level": len(m.group(1)), "title": m.group(2),
                           "paras": [], "rows": [], "tables": []}
                    ch["sections"].append(sec)
                continue
            if sec is None:
                continue
            if line.startswith("|"):
                end_para()
                if HEADER.match(line):
                    table = "call"
                elif table is None:
                    table = {"head": [c.strip() for c in _cells(line)], "rows": []}
                    sec["tables"].append(table)
                elif set(line.strip()) <= set("|-: "):
                    pass
                elif table == "call":
                    c = _cells(line)
                    n += 1
                    sec["rows"].append({"id": f"r{ci}-{n}", "no": c[0].strip(), "func": _tick(c[1]),
                                        "file": _tick(c[2]), "desc": "|".join(c[3:]).strip(), "chapter": key})
                else:
                    table["rows"].append([c.strip() for c in _cells(line)])
                continue
            table = None
            if line.strip() and not line.lstrip().startswith(("- ", "* ", ">")):
                para.append(line.strip())
            else:
                end_para()
        end_para()
        for s in ch["sections"]:
            when = [p for p in s["paras"] if p.startswith("언제 도는지")]
            s["lead"] = (when or s["paras"] or [""])[0]
        chapters.append(ch)
    return chapters


def big_picture(root: Path) -> str:
    text = (root / "docs/workflow/README.md").read_text(encoding="utf-8")
    m = re.search(r"## 두 흐름의 큰 그림\n+```[a-z]*\n(.*?)\n```", text, re.S)
    return m.group(1) if m else ""


def resolve_paths(chapters: list[dict]) -> list[dict]:
    rows = [r for ch in chapters for s in ch["sections"] for r in s["rows"]]
    missing, out = [], []
    for pid, title, when, steps in PATHS:
        got = []
        for step in steps:
            ref, label, note = step[0], step[1], step[2]
            key, func = ref.split("|", 1)
            row = next((r for r in rows if r["chapter"] == key and r["func"] == func), None)
            if row is None:
                missing.append(ref)
                continue
            got.append({"row": row, "label": label, "note": note, "alt": len(step) > 3})
        out.append({"id": pid, "title": title, "when": when, "steps": got})
    if missing:
        raise SystemExit("codemap: no call-table row for: " + ", ".join(sorted(set(missing))))
    return out


# ---------------------------------------------------------------------------- writing the page
def esc(s: str) -> str:
    return html.escape(s, quote=True)


def inline(s: str) -> str:
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    parts = TICK.split(s)
    out = []
    for i, p in enumerate(parts):
        p = esc(p)
        out.append(f"<code>{p}</code>" if i % 2 else re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", p))
    return "".join(out)


LONG_DESC = 180


def sentences(s: str) -> list[str]:
    """The sentences of a description. A full stop inside backticks or brackets ends nothing."""
    out, start, tick, depth = [], 0, False, 0
    for i, c in enumerate(s):
        if c == "`":
            tick = not tick
        elif tick:
            continue
        elif c in "([":
            depth += 1
        elif c in ")]":
            depth = max(0, depth - 1)
        elif c == "." and not depth and i and s[i + 1:i + 2] == " " and ("가" <= s[i - 1] <= "힣" or s[i - 1] in ")`"):
            out.append(s[start:i + 1])
            start = i + 2
    if s[start:].strip():
        out.append(s[start:])
    return out


def desc_html(s: str) -> str:
    """A row's description: what the function does first, the conditions after it."""
    first, *rest = sentences(s) or [s]
    if len(s) > LONG_DESC and len(rest) > 1:
        tail = "".join(f'<span class="ds">{inline(x)}</span>' for x in rest)
    else:
        tail = " " + inline(" ".join(rest)) if rest else ""
    return f'<span class="d1">{inline(first)}</span>{tail}'


def hue(path: str) -> int:
    parts = path.split("/")
    area = parts[1] if len(parts) > 2 and parts[0] == "sbmig" else parts[0]
    return (sum(area.encode()) * 47) % 360


def node(row: dict, link: bool = False) -> str:
    body = (f'<span class="file" style="--h:{hue(row["file"])}">{esc(row["file"])}</span>'
            f'<span class="sep">:</span><span class="fn">{esc(row["func"])}</span>')
    return f'<a class="node" href="#{row["id"]}">{body}</a>' if link else f'<span class="node">{body}</span>'


def linked_pre(text: str, chapters: list[dict], key: str | None) -> str:
    """The flow drawing of a chapter, with every function it names linked to its row."""
    here, anywhere = {}, {}
    for ch in chapters:
        for s in ch["sections"]:
            for r in s["rows"]:
                for name in {r["func"], r["func"].rsplit(".", 1)[-1]}:
                    anywhere.setdefault(name, r)
                    if ch["key"] == key:
                        here.setdefault(name, r)

    def sub(m: re.Match) -> str:
        tok = m.group(0)
        last = tok.rsplit(".", 1)[-1]
        if "_" not in last and "." not in tok:
            return esc(tok)
        row = here.get(tok) or here.get(last) or anywhere.get(tok) or anywhere.get(last)
        if row is None:
            return esc(tok)
        return f'<a href="#{row["id"]}" title="{esc(row["file"])}:{esc(row["func"])}">{esc(tok)}</a>'

    out, pos = [], 0
    for m in WORD.finditer(text):
        out.append(esc(text[pos:m.start()])); out.append(sub(m)); pos = m.end()
    out.append(esc(text[pos:]))
    return "".join(out)


CSS = """
:root{--bad:#b42318;--badbg:#fdecea;--ok:#15803d;--okbg:#e8f6ee;--bg:#f6f6f3;--card:#fff;--ink:#1c1f23;--dim:#5f6770;--line:#dcdcd6;--acc:#0f766e;--accbg:#e3f2ef;--hit:#fff4c2;--mk:#ffd75e;--mkink:#1c1f23;
--fl:38%;--mono:"D2Coding",Consolas,"SFMono-Regular",Menlo,monospace}
@media (prefers-color-scheme:dark){:root{--bad:#f97066;--badbg:#3b1a17;--ok:#4ade80;--okbg:#14301f;--bg:#14161a;--card:#1c1f24;--ink:#e6e8ea;--dim:#9aa3ad;--line:#30353c;
--acc:#5eead4;--accbg:#12332f;--hit:#4a4215;--mk:#8a6d00;--mkink:#fff;--fl:72%}.row.hit,.row:target{--dim:#c9d0d7}}
*{box-sizing:border-box}[hidden]{display:none!important}
html{scroll-padding-top:calc(var(--hh,57px) + 52px)}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 "Pretendard","Malgun Gothic","Apple SD Gothic Neo",system-ui,sans-serif}
a{color:inherit}code,pre,.node,.no{font-family:var(--mono)}
code{font-size:.9em;background:var(--accbg);border-radius:3px;padding:0 3px}
header{position:sticky;top:0;z-index:5;background:var(--card);border-bottom:1px solid var(--line);padding:10px 20px;
display:flex;gap:12px;align-items:center;flex-wrap:wrap}
header h1{font-size:17px;margin:0 12px 0 0}header input{flex:1;min-width:200px;max-width:420px;padding:6px 10px;
border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--ink);font:inherit}
#qs{color:var(--dim);font-size:13px;min-width:150px}mark{background:var(--mk);color:var(--mkink);border-radius:2px}
.nores{margin:30px 0;color:var(--dim)}body.searching .ov{display:none}
button{font:inherit;padding:5px 10px;border:1px solid var(--line);border-radius:6px;background:var(--card);color:var(--ink);cursor:pointer}
button.on{background:var(--acc);border-color:var(--acc);color:var(--card);font-weight:600}
.wrap{display:grid;grid-template-columns:250px minmax(0,1fr);gap:24px;max-width:1500px;margin:0 auto;padding:20px}
nav{position:sticky;top:calc(var(--hh,57px) + 8px);align-self:start;max-height:calc(100vh - var(--hh,57px) - 24px);overflow:auto;font-size:13px}
nav b{display:block;margin:14px 0 4px}nav a{display:block;padding:2px 0 2px 8px;color:var(--dim);text-decoration:none;
border-left:2px solid var(--line)}nav a:hover{color:var(--acc);border-color:var(--acc)}
@media (max-width:900px){.wrap{grid-template-columns:1fr}nav{display:none}}
h2{font-size:20px;margin:36px 0 6px;padding-top:8px;border-top:2px solid var(--ink)}h2 small{font-weight:400;color:var(--dim);font-size:13px}
p.how{color:var(--dim);margin:4px 0 12px}h3.grp{font-size:15px;margin:18px 0 4px}
pre{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px;overflow:auto;font-size:12.5px;line-height:1.5}
pre a{color:var(--acc);text-decoration:none;border-bottom:1px dotted var(--acc)}
.tabs{display:flex;gap:6px;flex-wrap:wrap;margin:10px 0}
.path{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px 18px}
.path>p{margin:0 0 12px;font-weight:600}ol.steps{list-style:none;margin:0;padding:0}
.step{position:relative;border:1px solid var(--line);border-left:4px solid var(--acc);border-radius:6px;padding:8px 12px;margin:0 0 26px;max-width:860px}
.step:after{content:"▼";position:absolute;left:18px;bottom:-23px;color:var(--acc);font-size:13px}
.step:last-child{margin-bottom:0}.step:last-child:after{content:none}
.step.alt{margin-top:-2px}.step.alt:before{content:"또는";position:absolute;left:10px;top:-24px;background:var(--card);
padding:0 6px;color:var(--dim);font-size:12px;z-index:1}
.step .label{font-weight:600}.step .note{color:var(--dim);font-size:13.5px}
.node{font-size:13px;text-decoration:none;word-break:break-all}.node .file{color:hsl(var(--h) 55% var(--fl))}
.node .sep{color:var(--dim)}.node .fn{font-weight:700}a.node:hover .fn{text-decoration:underline}
details.sec{background:var(--card);border:1px solid var(--line);border-radius:8px;margin:10px 0}
details.sec>summary{cursor:pointer;padding:9px 14px;font-weight:600}details.sec>summary span{font-weight:400;color:var(--dim);font-size:13px}
details.sub>summary{padding-left:26px}
details.sec[open]>summary{position:sticky;top:var(--hh,57px);z-index:2;background:var(--card);border-bottom:1px solid var(--line);border-radius:8px 8px 0 0}
.lead{margin:0 14px 10px;padding:8px 12px;background:var(--accbg);border-radius:6px;font-size:13.5px}
ul.rows{list-style:none;margin:0;padding:0 14px 12px}
.row{display:grid;grid-template-columns:70px minmax(0,1fr);gap:0 8px;padding:6px 0 6px calc(var(--d)*22px);border-top:1px solid var(--line);
background:repeating-linear-gradient(90deg,var(--line) 0 1px,transparent 1px 22px) no-repeat 10px 0/calc(var(--d)*22px - 12px) 100%}
.row .no{color:var(--dim);font-size:12px;padding-top:2px}.row .desc{grid-column:2;color:var(--dim);font-size:13.5px}
.desc .d1{color:var(--ink)}.desc .ds{display:block;position:relative;padding-left:12px}
.desc .ds:before{content:"·";position:absolute;left:3px}
.row.hit,.row:target{background-color:var(--hit)}
table.t{border-collapse:collapse;margin:0 14px 12px;font-size:13px}table.t th,table.t td{border:1px solid var(--line);padding:4px 8px;text-align:left;vertical-align:top}
table.t th{background:var(--accbg)}.tw{overflow:auto}.legend{display:flex;flex-wrap:wrap;gap:4px 14px;font:12px var(--mono);margin:8px 0}
.legend span{color:hsl(var(--h) 55% var(--fl))}
.fw{overflow:auto}svg.flow{max-width:100%;height:auto;display:block;margin:0 auto}
.flow text{font-size:14px;fill:var(--ink)}.flow .n text{text-anchor:middle}.flow .tt{font-weight:700}
.flow .tf{font:12px var(--mono);fill:hsl(var(--h) 55% var(--fl))}.flow .tn{font:700 12.5px var(--mono)}
.flow .ts{font-size:12.5px;fill:var(--dim)}.flow .n rect,.flow .n polygon{fill:var(--card);stroke:var(--acc);stroke-width:1.4}
.flow .dec polygon{fill:var(--accbg)}.flow .start rect{fill:var(--accbg);stroke-width:2.2}
.flow .bad rect{fill:var(--badbg);stroke:var(--bad)}.flow .ok rect{fill:var(--okbg);stroke:var(--ok)}
.flow a:hover rect{stroke-width:2.6}.flow path.e{fill:none;stroke:var(--dim);stroke-width:1.4}.ahp{fill:var(--dim)}
.flow .el{font-size:12.5px;font-weight:700;fill:var(--acc);paint-order:stroke;stroke:var(--card);stroke-width:5px}
.guide{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--acc);border-radius:8px;margin:0 0 18px;padding:8px 16px;font-size:13.5px}
.guide summary{cursor:pointer}.guide>summary{font-weight:700;font-size:15px}
.guide .cols{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px 28px}@media (max-width:900px){.guide .cols{grid-template-columns:1fr}}
.guide b{font-weight:600}.guide ol,.guide ul{margin:2px 0 6px;padding-left:20px}.guide p{margin:6px 0 0}.guide a,p.how a{color:var(--acc)}
.keys{display:flex;flex-wrap:wrap;gap:6px 18px;align-items:center;font-size:12.5px;color:var(--dim);margin:0 0 10px}
.keys i{display:inline-block;width:30px;height:16px;margin-right:6px;vertical-align:-3px;border:1.4px solid var(--acc);background:var(--card);border-radius:3px}
.keys .start{border-width:2.2px;border-radius:9px;background:var(--accbg)}.keys .bad{border-color:var(--bad);border-radius:9px;background:var(--badbg)}
.keys .ok{border-color:var(--ok);border-radius:9px;background:var(--okbg)}.keys svg{width:32px;height:18px;margin-right:5px;vertical-align:-4px}
.keys polygon{fill:var(--accbg);stroke:var(--acc);stroke-width:1.4}
"""

# 페이지 맨 위의 안내와 그림의 범례. 바뀌는 값이 없는 HTML이다
GUIDE = """<details class="guide" id="start" open><summary>처음 보는 분께</summary><div class="cols">
<div><p><b>이 순서로 읽으면 됩니다</b></p><ol>
<li><a href="#paths">조건별 경로</a>에서 알고 싶은 실행의 조건을 고릅니다.</li>
<li>상자를 위에서 아래로 따라가며 어떤 일을 어떤 순서로 하는지 봅니다.</li>
<li>궁금한 상자를 누릅니다. 호출 표에서 그 함수를 설명하는 행이 열립니다.</li></ol></div>
<div><p><b>화면마다 보여 주는 것</b></p><ul>
<li><a href="#paths">조건별 경로</a>: 실행 하나가 지나가는 함수를 순서대로 보여 줍니다.</li>
<li><a href="#flows">프로젝트 케이스별 흐름도</a>: 갈림길과 멈추는 곳을 그림으로 보여 줍니다.</li>
<li><a href="#big">두 흐름의 큰 그림</a>: 이관과 취약점 조치를 한 장으로 보여 줍니다.</li>
<li><a href="#tree">단계별 호출 표</a>: 단계마다 부르는 함수와 하는 일을 적었습니다.</li></ul></div></div>
<details><summary>자주 나오는 말</summary><ul>
<li><b>이관</b>: 프로젝트를 JDK 21과 Spring Boot로 옮기는 일입니다. <b>취약점 조치</b>는 취약한 라이브러리의 버전을 올리는 일입니다.</li>
<li><b>effective pom</b>: 부모 pom과 프로필까지 합쳐서 Maven이 실제로 쓰는 pom입니다.</li>
<li><b>reactor</b>: Maven이 한 번에 함께 빌드하는 모듈 묶음입니다.</li>
<li><b>수정 루프</b>: 빌드 오류를 고치고 다시 빌드하기를 되풀이하는 일입니다. 같은 오류를 묶은 것을 <b>케이스</b>라고 합니다.</li>
<li><b>KB</b>: 케이스마다 고친 방법을 파일로 모아 둔 곳입니다. 다음 프로젝트에서 다시 씁니다.</li>
<li><b>IVAS</b>: 프로젝트 ZIP을 검사해 취약점을 알려 주는 서버입니다.</li>
<li><b>exit 3</b>: 거절되거나 중단된 실행의 종료 코드입니다.</li></ul></details>
<p>프로젝트 전체를 처음 보신다면 <a href="../handover/handover.html">인수인계 안내</a>부터 읽어 보세요.</p></details>"""
FLOW_KEYS = """<div class="keys"><span><i class="start"></i>시작</span><span><i></i>하는 일</span>
<span><svg viewBox="0 0 32 18"><polygon points="5,1 27,1 31,9 27,17 5,17 1,9"/></svg>갈림길(조건은 화살표 옆)</span>
<span><i class="bad"></i>거절되거나 멈춤</span><span><i class="ok"></i>끝</span><span>누를 수 있는 상자에는 파일과 함수 이름이 있습니다</span></div>"""

JS = """
(function(){
  var doc=document,hdr=doc.querySelector('header'),q=doc.getElementById('q'),qs=doc.getElementById('qs'),
      nores=doc.getElementById('nores'),secs=doc.querySelectorAll('details.sec'),heads=doc.querySelectorAll('main h2.ch,main h3.grp');
  function bind(attr,cls,prefix){var tabs=doc.querySelectorAll('button['+attr+']'),panes=doc.querySelectorAll(cls);
    function show(id){for(var i=0;i<tabs.length;i++)tabs[i].classList.toggle('on',tabs[i].getAttribute(attr)===id);
      for(var j=0;j<panes.length;j++)panes[j].hidden=panes[j].id!==prefix+id;}
    for(var i=0;i<tabs.length;i++)tabs[i].addEventListener('click',function(){show(this.getAttribute(attr));});}
  bind('data-path','.pathpane','p-');bind('data-flow','.flowpane','f-');
  function hh(){doc.documentElement.style.setProperty('--hh',hdr.offsetHeight+'px');}
  hh();window.addEventListener('resize',hh);
  function all(open){for(var i=0;i<secs.length;i++)secs[i].open=open;}
  doc.getElementById('openall').addEventListener('click',function(){all(true);});
  doc.getElementById('closeall').addEventListener('click',function(){all(false);});
  var items=null,marks=[],saved=null,hits=[],cur=-1,timer=null;
  function index(){items=[];
    for(var i=0;i<secs.length;i++){var s=secs[i],els=s.querySelectorAll('.row,table.t tr'),list=[];
      for(var k=0;k<els.length;k++){var el=els[k];if(el.querySelector('th'))continue;
        list.push({el:el,t:el.textContent.toLowerCase(),row:el.classList.contains('row')});}
      items.push({sec:s,sum:s.querySelector('summary'),title:s.querySelector('summary').textContent.toLowerCase(),list:list,
        tws:s.querySelectorAll('.tw')});}}
  function has(t,terms){for(var i=0;i<terms.length;i++)if(t.indexOf(terms[i])<0)return false;return true;}
  function unmark(){for(var i=0;i<marks.length;i++){var m=marks[i],p=m.parentNode;if(!p)continue;
      p.replaceChild(doc.createTextNode(m.textContent),m);p.normalize();}marks=[];}
  function mark(el,terms){var w=doc.createTreeWalker(el,NodeFilter.SHOW_TEXT,null),nodes=[],n;
    while((n=w.nextNode()))nodes.push(n);
    for(var i=0;i<nodes.length;i++){var node=nodes[i];
      for(;;){var low=node.nodeValue.toLowerCase(),at=-1,len=0;
        for(var t=0;t<terms.length;t++){var p=low.indexOf(terms[t]);if(p>=0&&(at<0||p<at)){at=p;len=terms[t].length;}}
        if(at<0||low.length!==node.nodeValue.length)break;
        var mid=node.splitText(at),after=mid.splitText(len),m=doc.createElement('mark');
        mid.parentNode.replaceChild(m,mid);m.appendChild(mid);marks.push(m);node=after;}}}
  function run(){timer=null;
    var words=q.value.toLowerCase().split(' '),terms=[],i,k;
    for(i=0;i<words.length;i++)if(words[i].trim())terms.push(words[i].trim());
    var on=terms.length>0,nrow=0,ntr=0,nsec=0,titled=[];
    unmark();if(cur>=0&&hits[cur])hits[cur].classList.remove('hit');hits=[];cur=-1;
    if(!items)index();
    if(on&&!saved){saved=[];for(i=0;i<secs.length;i++)saved.push(secs[i].open);}
    doc.body.classList.toggle('searching',on);
    for(i=0;i<items.length;i++){var it=items[i],whole=on&&has(it.title,terms),any=false;
      for(k=0;k<it.list.length;k++){var x=it.list[k],own=on&&has(x.t,terms);x.el.hidden=on&&!own&&!whole;
        if(own){any=true;hits.push(x.el);if(x.row)nrow++;else ntr++;}}
      for(k=0;k<it.tws.length;k++)it.tws[k].hidden=on&&!it.tws[k].querySelector('tr:not([hidden]) td');
      it.sec.hidden=on&&!any&&!whole;
      if(on)it.sec.open=any||whole;
      if(whole){nsec++;titled.push(it.sum);}}
    if(!on&&saved){for(i=0;i<secs.length;i++)secs[i].open=saved[i];saved=null;}
    for(i=0;i<heads.length;i++){var h=heads[i],e=h.nextElementSibling,show=!on;
      while(on&&e&&e.tagName!=='H2'&&!(h.tagName==='H3'&&(e.tagName==='H3'||(e.tagName==='DETAILS'&&!e.classList.contains('sub'))))){
        if(e.tagName==='DETAILS'&&!e.hidden){show=true;break;}e=e.nextElementSibling;}
      h.hidden=!show;}
    nores.hidden=!on||hits.length>0||nsec>0;
    if(!on){qs.textContent='';return;}
    var parts=[];if(nrow)parts.push('함수 '+nrow+'개');if(ntr)parts.push('표 '+ntr+'줄');if(nsec)parts.push('제목이 맞는 절 '+nsec+'개');
    qs.textContent=parts.length?parts.join(', ')+(hits.length>1?' · Enter를 누르면 다음':''):'찾은 것이 없습니다';
    if(hits.length<=400){for(i=0;i<hits.length;i++)mark(hits[i],terms);for(i=0;i<titled.length;i++)mark(titled[i],terms);}
    window.scrollTo(0,0);}
  function go(d){if(!hits.length)return;if(cur>=0)hits[cur].classList.remove('hit');else if(d<0)cur=0;
    cur=(cur+d+hits.length)%hits.length;hits[cur].classList.add('hit');hits[cur].scrollIntoView({block:'center'});
    qs.textContent=(cur+1)+' / '+hits.length;}
  q.addEventListener('input',function(){if(timer)clearTimeout(timer);timer=setTimeout(run,90);});
  q.addEventListener('keydown',function(e){if(e.isComposing)return;
    if(e.key==='Enter'){e.preventDefault();if(timer){clearTimeout(timer);run();}go(e.shiftKey?-1:1);}
    else if(e.key==='Escape'){q.value='';if(timer)clearTimeout(timer);run();}});
  doc.addEventListener('keydown',function(e){var a=doc.activeElement;
    if(e.key==='/'&&a!==q&&!(a&&/^(INPUT|TEXTAREA)$/.test(a.tagName))){e.preventDefault();q.focus();q.select();}});
  function reveal(){var el=location.hash?doc.getElementById(location.hash.slice(1)):null;if(!el)return;
    var moved=false;if(q.value.trim()&&el.offsetParent===null){q.value='';if(timer)clearTimeout(timer);run();moved=true;}
    var d=el.closest?el.closest('details'):null;if(d&&!d.open){d.open=true;moved=true;}
    if(moved)el.scrollIntoView();}
  window.addEventListener('hashchange',reveal);reveal();
  doc.addEventListener('click',function(e){var a=e.target.closest?e.target.closest('a[href^="#"]'):null;
    if(a&&a.getAttribute('href')===location.hash)reveal();});
})();
"""


def render(root: Path) -> str:
    chapters = parse(root)
    paths = resolve_paths(chapters)
    rows = [r for ch in chapters for s in ch["sections"] for r in s["rows"]]
    areas = sorted({r["file"].rsplit("/", 1)[0] for r in rows})
    o = ['<!DOCTYPE html>', '<html lang="ko"><head><meta charset="utf-8">',
         '<meta name="viewport" content="width=device-width,initial-scale=1">', '<title>sbmig 코드맵</title>',
         f'<style>{CSS}</style></head><body>',
         '<header><h1>sbmig 코드맵</h1><input id="q" type="search" placeholder="함수, 파일, 설정 이름으로 찾기" '
         'aria-label="호출 표에서 찾기"><span id="qs" role="status"></span>'
         '<button id="openall" type="button">호출 표 모두 펼치기</button><button id="closeall" type="button">모두 접기</button></header>',
         '<svg width="0" height="0" style="position:absolute"><defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" '
         'markerWidth="7" markerHeight="7" orient="auto"><path class="ahp" d="M0 0L10 5L0 10z"/></marker></defs></svg>',
         '<div class="wrap"><nav><b>한눈에</b><a href="#start">처음 보는 분께</a><a href="#paths">조건별 경로</a><a href="#flows">프로젝트 케이스별 흐름도</a>'
         '<a href="#big">두 흐름의 큰 그림</a><a href="#tree">단계별 호출 표</a>']
    for ch in chapters:
        o.append(f'<b>{esc(ch["title"])}</b>')
        o.extend(f'<a href="#{s["id"]}">{inline(s["title"])}</a>' for s in ch["sections"]
                 if s["level"] == 2 and "한눈에" not in s["title"])
    o.append('</nav><main><p class="nores" id="nores" hidden>찾은 것이 없습니다. 함수 이름, 파일 경로, 설정 이름의 일부만 넣어도 찾습니다. '
             '낱말을 여러 개 띄어 쓰면 그 낱말이 모두 들어 있는 행만 보여 줍니다.</p><div class="ov">')
    o.append(GUIDE)
    o.append('<h2 id="paths" style="margin-top:0">조건별 경로 <small>조건을 고르면 그 실행이 지나가는 함수를 순서대로 보여 줍니다</small></h2>')
    o.append('<p class="how">상자를 누르면 호출 표에서 그 함수를 설명하는 행으로 갑니다. ▼는 다음 단계이고, 「또는」은 그 가운데 하나로 시작한다는 뜻입니다. '
             '파일 이름의 색은 <a href="#colors">폴더</a>를 나타냅니다.</p><div class="tabs">')
    on = ' class="on"'
    o.extend(f'<button type="button" data-path="{p["id"]}"{on if i == 1 else ""}>{esc(p["title"])}</button>'
             for i, p in enumerate(paths))
    o.append('</div>')
    for i, p in enumerate(paths):
        o.append(f'<section class="path pathpane" id="p-{p["id"]}"{"" if i == 1 else " hidden"}><p>{esc(p["when"])}</p><ol class="steps">')
        for st in p["steps"]:
            note = f'<div class="note">{inline(st["note"])}</div>' if st["note"] else ""
            o.append(f'<li class="step{" alt" if st["alt"] else ""}"><div class="label">{esc(st["label"])}</div>'
                     f'{node(st["row"], True)}{note}</li>')
        o.append('</ol></section>')
    o.append('<h2 id="flows">프로젝트 케이스별 흐름도 <small>함수가 적힌 상자를 누르면 호출 표에서 그 함수를 설명하는 행으로 갑니다</small></h2>' + FLOW_KEYS + '<div class="tabs">')
    o.extend(f'<button type="button" data-flow="{f[0]}"{on if i == 0 else ""}>{esc(f[1])}</button>' for i, f in enumerate(FLOWS))
    o.append('</div>')
    missing: list[str] = []
    for i, (fid, _title, when, spec) in enumerate(FLOWS):
        o.append(f'<section class="path flowpane" id="f-{fid}"{"" if i == 0 else " hidden"}><p>{esc(when)}</p>'
                 f'<div class="fw">{flow_svg(spec, rows, missing)}</div></section>')
    if missing:
        raise SystemExit("codemap: no call-table row for: " + ", ".join(sorted(set(missing))))
    o.append('<h2 id="big">두 흐름의 큰 그림</h2>' f'<pre>{esc(big_picture(root))}</pre>')
    o.append(f'<h2 id="tree">단계별 호출 표 <small>절을 누르면 그 단계가 부르는 함수가 순서대로 나옵니다</small></h2>'
             f'<p class="how">행은 모두 {len(rows)}개입니다. 번호는 부르는 순서이고, 들여 쓴 행은 대개 바로 위 함수가 안에서 부르는 함수이고, 이어서 부르는 함수일 때도 있습니다. '
             '설명의 첫 문장은 그 함수가 하는 일이고, 뒤 문장은 조건과 예외입니다. 장마다 맨 앞에 있는 흐름 그림에서는 밑줄 있는 이름을 눌러 그 행으로 갈 수 있습니다.</p>'
             '<p class="how">찾기 칸에 낱말을 넣으면 맞는 행만 남습니다. <code>/</code>를 누르면 찾기 칸으로 가고, Enter는 다음 행, '
             'Shift+Enter는 앞 행, Esc는 지우기입니다.</p>')
    o.append('<p class="how" id="colors">파일 이름의 색은 아래처럼 폴더를 나타냅니다.</p><div class="legend">'
             + "".join(f'<span style="--h:{hue(a + "/x")}">{esc(a)}</span>' for a in areas) + '</div></div>')
    for ch in chapters:
        o.append(f'<h2 class="ch" id="c-{ch["key"]}">{esc(ch["title"])} <small>docs/workflow/{esc(ch["file"])}</small></h2>')
        if ch["glance"]:
            o.append(f'<pre class="ov">{linked_pre(ch["glance"], chapters, ch["key"])}</pre>')
        for s in ch["sections"]:
            if not s["rows"] and not s["tables"]:
                if s["level"] == 2 and "한눈에" not in s["title"]:      # a heading whose subsections hold the tables
                    o.append(f'<h3 class="grp" id="{s["id"]}">{inline(s["title"])}</h3>')
                continue
            count = f' <span>함수 {len(s["rows"])}개</span>' if s["rows"] else ""
            o.append(f'<details class="sec{" sub" if s["level"] == 3 else ""}" id="{s["id"]}"><summary>{inline(s["title"])}{count}</summary>')
            if s["lead"]:
                o.append(f'<p class="lead">{inline(s["lead"])}</p>')
            if s["rows"]:
                o.append('<ul class="rows">')
                o.extend(f'<li class="row" id="{r["id"]}" style="--d:{r["no"].count(".")}"><span class="no">{esc(r["no"])}</span>'
                         f'{node(r)}<span class="desc">{desc_html(r["desc"])}</span></li>' for r in s["rows"])
                o.append('</ul>')
            for t in s["tables"]:
                o.append('<div class="tw"><table class="t"><tr>' + "".join(f'<th>{inline(c)}</th>' for c in t["head"]) + '</tr>')
                o.extend('<tr>' + "".join(f'<td>{inline(c)}</td>' for c in row) + '</tr>' for row in t["rows"])
                o.append('</table></div>')
            o.append('</details>')
    o.append(f'</main></div><script>{JS}</script></body></html>')
    return "\n".join(o) + "\n"


def main(argv: list[str]) -> int:
    root = Path(__file__).resolve().parents[2]
    page, out = render(root), root / OUT
    if "--check" in argv:
        if not out.is_file() or out.read_text(encoding="utf-8") != page:
            print(f"{OUT} is not current: run python scripts/codemap/build_codemap.py")
            return 1
        return 0
    out.write_text(page, encoding="utf-8", newline="\n")
    print(f"wrote {OUT} ({len(page.encode('utf-8'))} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
