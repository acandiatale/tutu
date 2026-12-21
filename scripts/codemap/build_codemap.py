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
    ("01|RunManager.start_file", "업로드 접수", "POST /api/runs. 설정을 겹치고 실행 id를 만든다."),
    ("01|RunManager._start_job", "Job 모드: 실행을 대기열에 넣기",
     "웹 모드가 k8s-job, local-job일 때. in-process면 같은 프로세스의 작업 스레드가 Orchestrator를 바로 부른다."),
    ("01|main", "빌드 파드의 Worker", "요청, 고정 값(zip sha256, 설정 해시, sbmig 버전), 환경 변수가 다르면 exit 3."),
    ("01|Orchestrator.run", "엔진 고르기", "loop.engine이 graph(기본)면 run_graph, inline이면 Orchestrator._run이 같은 순서로 부른다."),
    ("01|build_graph", "그래프 만들기",
     "full: intake → analyze → plan → phase × N → finalize → remediation. remediation: intake → remediation → finalize."),
]
FRAMEWORK_MODE = ("03|parse_framework_mode", "처리 방법 정하기",
                  "framework_mode = reduced | convert | upgrade. 고르지 않았고 기본값을 못 쓰면 reduced.")
FINALIZE = ("02|Orchestrator._finalize", "마무리",
            "성공 판단, 차단 목록, 인수인계, 오류 목록과 KB, report.json / report.md, changes.patch, result.zip.")
CHAIN = ("04|_chain_remediation", "이관 뒤 취약점 조치",
         "remediation.after_migration이 켜졌을 때 같은 파드에서 이어진다. IVAS 접속 값이 없으면 건너뛴다.")
REMEDIATION = [
    ("04|run_remediation", "조치 그래프 실행", "state.next_node로 바로 간다. 끝 상태면 END."),
    ("04|_baseline_build", "조치 전 빌드", "준비 안 됨: FAILED not_ready. 빌드 실패: FAILED baseline_build_failed."),
    ("04|_baseline_scan", "조치 전 IVAS 검사",
     "업로드 결과 모름: AWAITING_CONFIRMATION. 미완료: INCOMPLETE scan_incomplete. 조치 대상 0건: 원본을 결과 ZIP으로 두고 evaluate로."),
    ("04|_inventory", "pom 조사", "해석이나 인벤토리가 불완전하면 INCOMPLETE."),
    ("04|_plan", "제안 만들기", "적용할 제안이 없으면 evaluate로."),
    ("04|_apply", "수정본 만들기", "적용된 것이 없으면 evaluate로. 글자 밖 변경이면 FAILED text_only_violation."),
    ("04|_build", "수정본 빌드",
     "다른 아티팩트를 남긴 올림은 되돌리고 다시 빌드한다. 힌트 없는 버전은 수정 루프가 먼저다. 끝내 실패하면 FAILED candidate_build_failed."),
    ("04|_verify", "해석 검증과 확정", "효과 없는 override만이면 빼고, 아니면 FAILED resolution_mismatch."),
    ("04|_freeze_delivery", "결과 ZIP 만들기", ""),
    ("04|_rescan", "결과 ZIP 재검사", "sha가 다르면 FAILED zip_hash_mismatch. 미완료면 INCOMPLETE."),
    ("04|_evaluate", "다음 라운드인가, 끝인가",
     "남은 취약점이 있고 이번 라운드가 확정됐고 round < max_rounds면 pom 조사로 돌아간다. 아니면 SUCCEEDED / INCOMPLETE."),
    ("04|_report", "보고서 쓰기", "report.json, report.md, fix.patch."),
]
PATHS = [
    ("entry", "입구", "웹 업로드에서 오케스트레이터까지. 모든 실행이 지나간다.", ENTRY),
    ("general", "일반 프로젝트 전체 이관", "실행 방식 full, 사내 프레임워크 프로젝트가 아닐 때.", [
        ("02|Orchestrator.step_intake", "접수",
         "setup 훅, git 스냅샷, 사전 점검, Struts 1 검사, 빌드 도구, pom 정리, as-is effective pom 캡처. 거절이면 여기서 끝난다(exit 3)."),
        ("02|Orchestrator._step_analyze", "분석", "analyze_project, ADF, 속 빈 reactor, 동봉 jar, 권고, 루트 pom 확인."),
        ("02|Orchestrator._step_plan", "계획",
         "build_plan, 오류 목록, BuildFixLoop 생성. 모듈 밖 폴더에서 빌드하는 모듈이면 정규화한 뒤 분석과 계획을 다시 한다."),
        ("02|Orchestrator._packaging_observe", "변환 전 산출물 기록", ""),
        ("02|Orchestrator.step_phase", "변환: transform.rewrite", "OpenRewrite 한 번. plan.compile_after_rewrite가 켜졌을 때만 transform.compile."),
        ("02|Orchestrator._step_restructure", "재구성: restructure.*", "restructure.apply | boot_pom | pom_only | msa_pom."),
        ("02|Orchestrator._step_review", "구조 검토: restructure.review", "review.enabled일 때."),
        ("02|Orchestrator._step_verify", "검증 빌드: verify.build", "mvn clean package. 실패하면 수정 루프로 간다."),
        ("02b|Orchestrator._verify_fix_loop", "수정 루프",
         "빌드가 실패했을 때만. 케이스마다 재사용, 보강, 새 스크립트 순이다. 끝나면 최종 빌드를 한 번 더 한다."),
        ("02|Orchestrator.step_finish", "빌드가 통과한 뒤", "라이브러리 마무리, 버전 정리, 산출물 비교, 임시 루트 pom 제거."),
        FINALIZE, CHAIN]),
    ("fw-reduced", "프레임워크: JDK 21, Jakarta만", "사내 프레임워크 프로젝트, 처리 방법 reduced.", [
        FRAMEWORK_MODE,
        ("02|Orchestrator.step_intake", "접수", "일반 프로젝트와 같다."),
        ("03|analyze_project", "분석: 프레임워크 검출", "플래그 framework-project. 버전이 하한보다 낮으면 거절한다(exit 3)."),
        ("03|build_plan", "계획: 줄인 범위", "scope jdk-jakarta. transform.rewrite → transform.jsp_jakarta → verify.build."),
        ("03|Orchestrator._step_rewrite", "변환: transform.rewrite", "줄인 범위의 레시피만 돈다."),
        ("03|Orchestrator._step_jsp_jakarta", "변환: transform.jsp_jakarta", ""),
        ("03|Orchestrator._verify_fix_loop", "검증 빌드", "framework.fix_loop가 false(기본)면 수정 루프 없이 빌드 한 번이다."),
        ("03|Orchestrator._end_generated_root", "임시 루트 pom 지우기", "구조를 유지하는 실행."),
        FINALIZE,
        ("03|conversion_complete", "결과 읽기", "변환이 끝난 실행은 완료로 표시한다. success, 종료 코드, build=는 그대로다."),
        CHAIN]),
    ("fw-upgrade", "프레임워크: 업그레이드", "사내 프레임워크 프로젝트, 처리 방법 upgrade.", [
        FRAMEWORK_MODE,
        ("03|Orchestrator._intake_upgrade", "접수: 업그레이드 결정", "예정이면 _upgrade_pending을 세우고 트리는 그대로 둔다."),
        ("03|analyze_project", "분석: 프레임워크 검출", "way=upgrade, scope=jdk-jakarta로 표시한다."),
        ("03|build_plan", "계획",
         "transform.rewrite → transform.jsp_jakarta → transform.framework_upgrade → verify.build."),
        ("03|Orchestrator._step_rewrite", "변환: transform.rewrite", "레시피를 먼저 돌린다."),
        ("03|Orchestrator._step_jsp_jakarta", "변환: transform.jsp_jakarta", ""),
        ("03|Orchestrator._step_framework_upgrade", "변환: transform.framework_upgrade", "업그레이드 예정일 때만."),
        ("03|upgrade_project", "업그레이드 파이프라인", "pom, web.xml, 컨텍스트 XML, 생성 파일."),
        ("03|Orchestrator._verify_fix_loop", "검증 빌드와 수정 루프", "upgrade.fix_loop가 true(기본)면 빌드 오류를 고친다."),
        ("03|Orchestrator._bean_java", "XML 빈 정의를 Java 설정으로",
         "이번 실행이 만든 애플리케이션 클래스가 있을 때. 다시 빌드해서 통과한 파일만 남긴다."),
        ("03|Orchestrator._end_generated_root", "임시 루트 pom 지우기", "구조를 유지하는 실행."),
        FINALIZE, CHAIN]),
    ("fw-convert", "프레임워크: 사내 규정 전환", "사내 프레임워크 프로젝트, 처리 방법 convert.", [
        FRAMEWORK_MODE,
        ("03|check_intake", "접수: 버전 하한 검사", "하한보다 낮으면 거절한다(exit 3)."),
        ("03|Orchestrator._intake_convert", "접수: 사내 규정 전환", "전환할 것이 없으면 트리 그대로 계속한다."),
        ("03|convert_project", "생성 프로젝트 만들기", ""),
        ("03|_carry_plan", "원본 코드 옮기기", ""),
        ("03|result_problem", "작업 트리 바꿔 넣기", "작업 트리를 생성 프로젝트로 바꾸고 커밋한다."),
        ("02|Orchestrator._step_plan", "계획부터 검증 빌드까지", "scope full. 일반 프로젝트의 전체 이관과 같은 단계를 탄다."),
        ("03|Orchestrator._convert_port", "프레임워크 클래스 옮겨 쓰기", "빌드가 통과한 전환 실행만."),
        ("03|Orchestrator._bean_java", "XML 빈 정의를 Java 설정으로", "이번 실행이 만든 애플리케이션 클래스가 있을 때."),
        FINALIZE, CHAIN]),
    ("remediation", "취약점 조치", "시작점은 셋이고, 그 뒤의 그래프는 같다.", [
        ("04|_chain_remediation", "시작점 A: 이관에 이어서", "이관이 끝난 같은 파드에서."),
        ("04|Orchestrator.step_remediation", "시작점 B: 실행 방식 remediation",
         "접수는 edits=False로 돌아 프로젝트를 바꾸지 않는다. 조치만 하는 실행은 JDK를 고른다.", "or"),
        ("04|RemediationManager.submit", "시작점 C: POST /api/remediations", "in-process 모드만.", "or"),
    ] + REMEDIATION),
]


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
:root{--bg:#f6f6f3;--card:#fff;--ink:#1c1f23;--dim:#5f6770;--line:#dcdcd6;--acc:#0f766e;--accbg:#e3f2ef;--hit:#fff4c2;
--fl:38%;--mono:"D2Coding",Consolas,"SFMono-Regular",Menlo,monospace}
@media (prefers-color-scheme:dark){:root{--bg:#14161a;--card:#1c1f24;--ink:#e6e8ea;--dim:#9aa3ad;--line:#30353c;
--acc:#5eead4;--accbg:#12332f;--hit:#4a4215;--fl:72%}}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:70px}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 "Pretendard","Malgun Gothic","Apple SD Gothic Neo",system-ui,sans-serif}
a{color:inherit}code,pre,.node,.no{font-family:var(--mono)}
code{font-size:.9em;background:var(--accbg);border-radius:3px;padding:0 3px}
header{position:sticky;top:0;z-index:5;background:var(--card);border-bottom:1px solid var(--line);padding:10px 20px;
display:flex;gap:12px;align-items:center;flex-wrap:wrap}
header h1{font-size:17px;margin:0 12px 0 0}header input{flex:1;min-width:200px;max-width:420px;padding:6px 10px;
border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--ink);font:inherit}
button{font:inherit;padding:5px 10px;border:1px solid var(--line);border-radius:6px;background:var(--card);color:var(--ink);cursor:pointer}
button.on{background:var(--acc);border-color:var(--acc);color:var(--card);font-weight:600}
.wrap{display:grid;grid-template-columns:250px minmax(0,1fr);gap:24px;max-width:1500px;margin:0 auto;padding:20px}
nav{position:sticky;top:64px;align-self:start;max-height:calc(100vh - 80px);overflow:auto;font-size:13px}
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
.lead{margin:0 14px 10px;padding:8px 12px;background:var(--accbg);border-radius:6px;font-size:13.5px}
ul.rows{list-style:none;margin:0;padding:0 14px 12px}
.row{display:grid;grid-template-columns:54px minmax(0,1fr);gap:0 8px;padding:5px 0 5px calc(var(--d)*22px);border-top:1px solid var(--line)}
.row .no{color:var(--dim);font-size:12px;padding-top:2px}.row .desc{grid-column:2;color:var(--dim);font-size:13.5px}
.row.hit,.row:target{background:var(--hit)}
table.t{border-collapse:collapse;margin:0 14px 12px;font-size:13px}table.t th,table.t td{border:1px solid var(--line);padding:4px 8px;text-align:left;vertical-align:top}
table.t th{background:var(--accbg)}.tw{overflow:auto}.legend{display:flex;flex-wrap:wrap;gap:4px 14px;font:12px var(--mono);margin:8px 0}
.legend span{color:hsl(var(--h) 55% var(--fl))}
"""

JS = """
(function(){
  var tabs=document.querySelectorAll('button[data-path]'),panes=document.querySelectorAll('.path');
  function show(id){for(var i=0;i<tabs.length;i++)tabs[i].classList.toggle('on',tabs[i].getAttribute('data-path')===id);
    for(var j=0;j<panes.length;j++)panes[j].hidden=panes[j].id!=='p-'+id;}
  for(var i=0;i<tabs.length;i++)tabs[i].addEventListener('click',function(){show(this.getAttribute('data-path'));});
  var secs=document.querySelectorAll('details.sec'),q=document.getElementById('q');
  function all(open){for(var i=0;i<secs.length;i++)secs[i].open=open;}
  document.getElementById('openall').addEventListener('click',function(){all(true);});
  document.getElementById('closeall').addEventListener('click',function(){all(false);});
  q.addEventListener('input',function(){var v=q.value.trim().toLowerCase();
    for(var i=0;i<secs.length;i++){var rows=secs[i].querySelectorAll('.row'),any=false;
      for(var k=0;k<rows.length;k++){var hit=!v||rows[k].textContent.toLowerCase().indexOf(v)>=0;rows[k].hidden=!hit;if(hit)any=true;}
      secs[i].hidden=!!v&&!any;if(v&&any)secs[i].open=true;}});
  function reveal(){var el=location.hash?document.getElementById(location.hash.slice(1)):null;if(!el)return;
    var d=el.closest?el.closest('details'):null;if(d&&!d.open){d.open=true;el.scrollIntoView();}}
  window.addEventListener('hashchange',reveal);reveal();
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
         '<header><h1>sbmig 코드맵</h1><input id="q" type="search" placeholder="함수, 파일, 설정 이름으로 찾기">'
         '<button id="openall" type="button">모두 펼치기</button><button id="closeall" type="button">모두 접기</button></header>',
         '<div class="wrap"><nav><b>조건별 경로</b><a href="#paths">경로 고르기</a><a href="#big">두 흐름의 큰 그림</a>']
    for ch in chapters:
        o.append(f'<b>{esc(ch["title"])}</b>')
        o.extend(f'<a href="#{s["id"]}">{inline(s["title"])}</a>' for s in ch["sections"]
                 if s["level"] == 2 and "한눈에" not in s["title"])
    o.append('</nav><main>')
    o.append('<h2 id="paths" style="margin-top:0">조건별 경로 <small>조건을 고르면 그 실행이 지나가는 함수가 순서대로 나온다</small></h2>')
    o.append(f'<p class="how">상자는 <code>파일:함수</code>다. 누르면 그 함수가 부르는 함수의 표로 간다. 함수 {len(rows)}개는 '
             '<code>docs/workflow</code>의 호출 표에서 가져왔다.</p><div class="tabs">')
    on = ' class="on"'
    o.extend(f'<button type="button" data-path="{p["id"]}"{on if i == 1 else ""}>{esc(p["title"])}</button>'
             for i, p in enumerate(paths))
    o.append('</div>')
    for i, p in enumerate(paths):
        o.append(f'<section class="path" id="p-{p["id"]}"{"" if i == 1 else " hidden"}><p>{esc(p["when"])}</p><ol class="steps">')
        for st in p["steps"]:
            note = f'<div class="note">{inline(st["note"])}</div>' if st["note"] else ""
            o.append(f'<li class="step{" alt" if st["alt"] else ""}"><div class="label">{esc(st["label"])}</div>'
                     f'{node(st["row"], True)}{note}</li>')
        o.append('</ol></section>')
    o.append('<h2 id="big">두 흐름의 큰 그림</h2>' f'<pre>{esc(big_picture(root))}</pre>')
    o.append('<div class="legend">' + "".join(f'<span style="--h:{hue(a + "/x")}">{esc(a)}</span>' for a in areas) + '</div>')
    for ch in chapters:
        o.append(f'<h2 id="c-{ch["key"]}">{esc(ch["title"])} <small>docs/workflow/{esc(ch["file"])}</small></h2>')
        if ch["glance"]:
            o.append(f'<pre>{linked_pre(ch["glance"], chapters, ch["key"])}</pre>')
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
                         f'{node(r)}<span class="desc">{inline(r["desc"])}</span></li>' for r in s["rows"])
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
