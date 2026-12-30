// 인수인계 덱: 지금 담당자가 새로 온 개발자에게 sbmig를 30분쯤 설명할 때 쓴다. 내용은 docs/handover/HANDOVER.md에 있는 것만 쓴다.
// 만드는 명령과 확인 방법은 README.md에 있다. 모양은 build_migration_agent_deck.js와 같은 도우미를 쓴다.
const fs = require("fs");
const JSZip = require("jszip");
const pptxgen = require("pptxgenjs");
let applyTheme = null;
if (process.env.APPLY_THEME_JS) { try { ({ applyTheme } = require(process.env.APPLY_THEME_JS)); } catch (e) { console.warn("apply_theme.js not loadable:", e.message); } }
const OUT = process.argv[2] || "handover.pptx";
// 코드 이름에 쓰는 글꼴. 글꼴이 없는 장비에서 폭을 확인할 때는 MONO="Courier New"로 바꿔 본다(Consolas보다 넓다).
const MONO = process.env.MONO || "Consolas";
const pres = new pptxgen();
pres.layout = "LAYOUT_16x9";               // 10 x 5.625 in
const THEME = { name: "sbmig Forest", headFontFace: "Cambria", bodyFontFace: "Calibri",
  colors: { dk1: "1C2A1E", lt1: "FFFFFF", dk2: "2C5F2D", lt2: "EEF3EA", accent1: "2C5F2D", accent2: "97BC62", accent3: "E07A5F",
            accent4: "3D5A80", accent5: "F2CC8F", accent6: "81B29A", hlink: "2C5F2D", folHlink: "97BC62" } };
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
pres.author = "sbmig"; pres.title = "sbmig 인수인계"; pres.subject = "처음 맡는 개발자에게 설명하는 자료";
const C = pres.SchemeColor;
const MUTED = "5F665F", LINE = "4A4F4A", GRID = "D5DBD3";

pres.defineSlideMaster({ title: "TITLE", background: { color: THEME.colors.dk2 }, objects: [
  { placeholder: { options: { name: "title", type: "title", x: 0.6, y: 1.3, w: 8.8, h: 1.1, fontSize: 40, bold: true, color: C.background1, align: "left", valign: "bottom", margin: 0 }, text: "" } },
  { placeholder: { options: { name: "body", type: "body", x: 0.6, y: 2.55, w: 8.8, h: 0.8, fontSize: 17, color: C.background2, align: "left", valign: "top", margin: 0 }, text: "" } },
]});
pres.defineSlideMaster({ title: "CONTENT", background: { color: THEME.colors.lt1 }, objects: [
  { placeholder: { options: { name: "title", type: "title", x: 0.5, y: 0.3, w: 9, h: 0.7, fontSize: 24, bold: true, color: C.text2, align: "left", valign: "middle", margin: 0 }, text: "" } },
  { text: { text: "sbmig 인수인계", options: { x: 0.5, y: 5.25, w: 5, h: 0.25, fontSize: 9, color: MUTED, margin: 0 } } },
], slideNumber: { x: 9.0, y: 5.25, w: 0.5, h: 0.25, fontSize: 9, color: MUTED, align: "right" } });

// ---------------------------------------------------------------- 글 도우미
// `코드`는 고정폭 글꼴, **굵게**는 굵은 글씨, 줄바꿈은 새 문단으로 바꾼다.
function rich(text, o = {}) {
  const size = o.size || 11, runs = [];
  String(text).split("\n").forEach((line, li, all) => {
    const parts = line.split(/(`[^`]+`|\*\*[^*]+\*\*)/).filter(p => p !== "");
    parts.forEach((p, i) => {
      const opt = { fontSize: size, color: o.color || C.text1, bold: !!o.bold, lang: "ko-KR" };
      if (p[0] === "`") { p = p.slice(1, -1); opt.fontFace = MONO; opt.fontSize = Math.round(size * 9.2) / 10; }
      else if (p.startsWith("**")) { p = p.slice(2, -2); opt.bold = true; }
      if (i === parts.length - 1 && li < all.length - 1) opt.breakLine = true;
      runs.push({ text: p, options: opt });
    });
  });
  if (!runs.length) runs.push({ text: "", options: { fontSize: size } });   // 빈 칸에도 문단 하나는 있어야 파일이 열린다
  return runs;
}
let section = "", names = 0;
function begin(title) { section = title; pres.addSection({ title }); }
function content(title, notes) {
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: section });
  s.addText(title, { placeholder: "title" }); s.addNotes(notes); return s;
}
function para(s, text, x, y, w, h, o = {}) {
  s.addText(rich(text, o), { x, y, w, h, align: o.align || "left", valign: o.valign || "top", margin: 0, isTextBox: true, paraSpaceAfter: o.gap || 0, objectName: `글 ${++names}` });
}
function head(s, text, x, y, w, o = {}) { para(s, text, x, y, w, 0.26, { size: 12.5, bold: true, color: C.text2, valign: "middle", ...o }); }
function box(s, x, y, w, h, o = {}) {
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: 0.06, fill: { color: o.fill || C.background2 }, line: { color: o.line || o.fill || C.background2, width: 1, dashType: o.dash ? "dash" : "solid" }, objectName: `바탕 ${++names}` });
}
// 제목과 짧은 글이 든 카드. body가 배열이면 글머리표 목록이다.
function card(s, x, y, w, h, title, body, o = {}) {
  box(s, x, y, w, h, o);
  para(s, title, x + 0.13, y + 0.08, w - 0.26, 0.28, { size: 12.5, bold: true, color: o.headColor || C.text2, valign: "middle" });
  const size = o.size || 11;
  if (!Array.isArray(body)) return para(s, body, x + 0.13, y + 0.4, w - 0.26, h - 0.46, { size, gap: 2 });
  const runs = [];
  body.forEach((t, i) => { const r = rich(t, { size }); Object.assign(r[0].options, { bullet: { indent: 9 }, paraSpaceAfter: o.gap || 3 }); if (i < body.length - 1) r[r.length - 1].options.breakLine = true; runs.push(...r); });
  s.addText(runs, { x: x + 0.13, y: y + 0.42, w: w - 0.26, h: h - 0.48, margin: 0, isTextBox: true, valign: "top", objectName: `목록 ${++names}` });
}
// 칸 값은 글자나 { t, fill, color, bold }. 첫 줄은 머리글이다.
function table(s, rows, x, y, colW, o = {}) {
  const size = o.size || 10.5, w = colW.reduce((a, b) => a + b, 0);
  const cell = (c, base) => { const v = typeof c === "string" ? { t: c } : c;
    return { text: rich(v.t, { size, color: v.color || base.color, bold: v.bold || base.bold }), options: { fill: { color: v.fill || base.fill }, valign: "middle" } }; };
  const data = rows.map((r, i) => r.map((c, j) => cell(c, i === 0 ? { color: C.background1, fill: C.text2, bold: true }
    : { color: C.text1, fill: i % 2 ? C.background2 : C.background1, bold: j === 0 && o.boldFirst !== false })));
  s.addTable(data, { x, y, w, colW, rowH: o.rowH || 0.3, border: { type: "solid", color: GRID, pt: 0.5 }, margin: [0.02, 0.07, 0.02, 0.07], autoPage: false, objectName: `표 ${++names}` });
}

// ---------------------------------------------------------------- 흐름도 도우미
// 칸의 색: auto 자동 처리, build Maven 빌드, llm LLM, loop 반복·주의, done 끝, ask 사람·바깥, scan 취약점 검사와 조치
const KIND = { auto: { fill: C.background2, line: C.accent1, text: C.text1 }, build: { fill: C.accent5, line: "C9A24C", text: C.text1 },
               llm: { fill: C.accent4, line: C.accent4, text: C.background1 }, loop: { fill: C.accent3, line: C.accent3, text: C.text1 },
               done: { fill: C.accent1, line: C.accent1, text: C.background1 }, ask: { fill: C.background1, line: "8A8F8A", text: C.text1 },
               scan: { fill: "E6DFF2", line: "8E7CC3", text: C.text1 } };
function node(s, x, y, w, h, title, desc, kind = "auto", o = {}) {
  const k = KIND[kind], runs = rich(title, { size: o.titleSize || 11.5, bold: true, color: k.text });
  if (desc) { runs[runs.length - 1].options.breakLine = true; runs.push(...rich(desc, { size: o.descSize || 10, color: k.text })); }
  s.addText(runs, { shape: pres.shapes.ROUNDED_RECTANGLE, rectRadius: 0.05, x, y, w, h, fill: { color: k.fill }, line: { color: k.line, width: 1 },
    align: o.align || "center", valign: "middle", margin: 4, objectName: `칸 ${title.replace(/`/g, "")}` });
  return { x, y, w, h, cx: x + w / 2, cy: y + h / 2, l: x, r: x + w, t: y, b: y + h };
}
function seg(s, x1, y1, x2, y2, o = {}) {
  const opts = { x: Math.min(x1, x2), y: Math.min(y1, y2), w: Math.abs(x2 - x1), h: Math.abs(y2 - y1), objectName: `선 ${++names}`,
    line: { color: o.color || LINE, width: o.width || 1.25, dashType: o.dash ? "dash" : "solid" } };
  if (o.head) opts.line.endArrowType = "triangle";
  if (o.tail) opts.line.beginArrowType = "triangle";
  if (x2 < x1) opts.flipH = true;
  if (y2 < y1) opts.flipV = true;
  s.addShape(pres.shapes.LINE, opts);
}
function route(s, pts, o = {}) { for (let i = 0; i < pts.length - 1; i++) seg(s, ...pts[i], ...pts[i + 1], { ...o, head: i === pts.length - 2 }); }
const right = (s, p, q, o = {}) => seg(s, p.r, p.cy, q.l, q.cy, { head: true, ...o });
const left = (s, p, q, o = {}) => seg(s, p.l, p.cy, q.r, q.cy, { head: true, ...o });
function label(s, x, y, text, w, o = {}) {
  s.addText(rich(text, { size: 10, color: LINE }), { x: x - w / 2, y: y - 0.11, w, h: 0.22, align: "center", valign: "middle", margin: 0, isTextBox: true, fill: { color: o.fill || C.background1 }, objectName: `꼬리표 ${++names}` });
}
// 번호가 든 동그라미
function badge(s, x, y, n, o = {}) {
  const d = o.d || 0.28;
  s.addText(String(n), { shape: pres.shapes.OVAL, x, y, w: d, h: d, fill: { color: o.fill || C.accent1 }, line: { color: o.fill || C.accent1, width: 0.5 },
    fontSize: o.size || 10.5, bold: true, color: o.color || C.background1, align: "center", valign: "middle", margin: 0, objectName: `번호 ${n}` });
}
const see = n => `\n\n자세한 내용은 HANDOVER.md ${n}에 있습니다.`;

// ================================================================ 1. 표지
begin("시작");
{ const s = pres.addSlide({ masterName: "TITLE", sectionTitle: section });
  s.addText("sbmig 인수인계", { placeholder: "title" });
  s.addText("사내 Maven 프로젝트를 JDK 21과 Spring Boot로 옮기고,\n취약한 라이브러리의 버전을 올리는 에이전트", { placeholder: "body" });
  const w = 2.05, g = 0.2, k = ["무엇을 하나", "어떤 순서로 도나", "어디를 고치나", "조심할 것, 남은 일"], d = ["2~3쪽", "4~10쪽", "11~14쪽", "15~20쪽"];
  k.forEach((t, i) => s.addText([{ text: t, options: { bold: true, fontSize: 14, color: C.text2, breakLine: true } }, { text: d[i], options: { fontSize: 11, color: C.text1 } }],
    { shape: pres.shapes.ROUNDED_RECTANGLE, rectRadius: 0.06, x: 0.6 + i * (w + g), y: 3.75, w, h: 0.8, fill: { color: C.background2 }, line: { color: C.background2, width: 0.5 }, align: "center", valign: "middle", margin: 4, objectName: `차례 ${i + 1}` }));
  s.addNotes("오늘은 sbmig가 무엇을 하고, 어떤 순서로 돌고, 어디를 먼저 보고, 무엇을 조심해야 하는지 차례로 말씀드리겠습니다. 30분쯤 걸리고, 자세한 규칙은 링크된 문서에서 보시면 됩니다. 끝나면 문서의 2절부터 5절까지와 14절을 먼저 읽고 코드를 여시기 바랍니다." + see("1절")); }

// ================================================================ 2. 한 장 요약
{ const s = content("sbmig는 두 가지 일을 합니다",
    "sbmig는 사내 Maven 프로젝트를 받아 이관과 취약점 조치, 두 가지 일을 합니다. 케이스는 같은 종류의 빌드 오류를 묶은 것이고, KB는 케이스와 수정 스크립트를 모아 둔 폴더입니다. 아래 다섯 가지 원칙이 코드 곳곳의 판단 기준이니 이것만은 기억해 주시기 바랍니다. 애플리케이션을 띄워 보지는 않으므로, 실행할 때 나는 오류는 프로젝트 담당 팀의 몫입니다." + see("2절"));
  const w = 2.87, g = 0.195, x = i => 0.5 + i * (w + g);
  node(s, x(0), 1.1, w, 0.78, "이관", "JDK 21과 Spring Boot로 옮기고 빌드를 통과시킴", "done", { titleSize: 14 });
  node(s, x(1), 1.1, w, 0.78, "취약점 조치", "IVAS(취약점 검사 서버)로 검사하고 버전을 올림", "scan", { titleSize: 14 });
  node(s, x(2), 1.1, w, 0.78, "나오는 것", "`result.zip`  `report.md`\n`remediation/report.md`", "ask", { titleSize: 14 });
  const w2 = 4.4;
  card(s, 0.5, 2.05, w2, 0.88, "받는 것: Maven 프로젝트", "순수 Java, Spring 4·5, Spring Boot 2·3, Tomcat 서블릿, MSA", { size: 10.5 });
  card(s, 5.1, 2.05, w2, 0.88, "받지 않는 것: 이유를 알리고 종료 코드 3", "Ant, Gradle, pom 없음, Struts 1, ADF, 큰 ZIP, 낮은 버전의 사내 프레임워크", { size: 10.5, fill: "FBEAE5" });
  head(s, "설계 원칙 다섯 가지", 0.5, 3.07, 5);
  const v = [["큰 변환은 한 번에", "OpenRewrite(규칙으로 소스를 바꾸는 도구)를 한 번 돌림"], ["고친 방법은 재사용", "LLM이 쓴 스크립트를 케이스(같은 종류의 오류 묶음)별로 저장"],
    ["KB는 파일", "케이스와 스크립트를 모은 폴더. DB에는 웹의 실행 등록 기록만"], ["회사 규칙은 YAML", "`config/`와 `knowledge/`에 두고 Python 코드에 쓰지 않음"], ["목표는 빌드 통과", "안 맞는 점은 플래그(보고서의 짧은 표시)로 남기고 계속"]];
  const w5 = 1.68, g5 = 0.15;
  v.forEach(([t, d], i) => { const bx = 0.5 + i * (w5 + g5); box(s, bx, 3.42, w5, 1.68); badge(s, bx + 0.1, 3.52, i + 1);
    para(s, t, bx + 0.1, 3.86, w5 - 0.2, 0.26, { size: 11.5, bold: true, valign: "middle" }); para(s, d, bx + 0.1, 4.16, w5 - 0.2, 0.9, { size: 10.5 }); }); }

// ================================================================ 3. 어디서 어떻게 도는가
begin("어떻게 도는가");
{ const s = content("웹 파드와 빌드 파드는 파일로 주고받습니다",
    "웹 파드는 화면과 대기열을 맡고, 실제 이관과 조치는 업로드마다 하나씩 생기는 빌드 파드에서 돕니다. 두 파드는 서로 직접 호출하지 않고 공유 볼륨의 파일로 요청과 상태를 주고받습니다. 웹 이미지에는 JDK, Maven, git이 없어서 웹 파드가 이관을 직접 돌리지 못합니다. PC에서는 프로세스 하나가 화면과 실행을 모두 맡습니다." + see("3절"));
  const user = node(s, 0.5, 1.4, 1.35, 0.62, "브라우저", "요청자, 관리자", "ask");
  const sso = node(s, 0.5, 2.3, 1.35, 0.62, "SSO", "들어온 사람 확인", "ask");
  box(s, 2.4, 1.1, 2.75, 1.95, { fill: C.background1, line: C.accent1, dash: true });
  para(s, "웹 파드", 2.52, 1.14, 2, 0.24, { size: 11.5, bold: true, color: C.text2, valign: "middle" });
  const agent = node(s, 2.52, 1.42, 1.35, 1.52, "`agent`", "화면, 업로드,\n대기열,\nJob 만들기,\n진행 상황 전달", "auto");
  node(s, 3.99, 1.42, 1.04, 1.52, "`db`", "PostgreSQL\n실행 등록\n기록만", "auto");
  const build = node(s, 6.05, 1.1, 1.65, 1.95, "빌드 파드", "업로드마다 하나인\n쿠버네티스 Job.\n이관과 조치가\n여기서 돕니다", "build", { titleSize: 13 });
  const ext = [["LLM 게이트웨이", "스크립트, 검토 답", "llm"], ["회사 Maven 저장소", "라이브러리, 레시피", "ask"], ["IVAS", "취약점 검사", "scan"]].map(([t, d, k], i) => node(s, 8.05, 1.1 + i * 0.68, 1.45, 0.59, t, d, k, { titleSize: 10.5 }));
  seg(s, user.r, user.cy, agent.l, user.cy, { head: true }); seg(s, agent.l, sso.cy, sso.r, sso.cy, { head: true });
  seg(s, 5.15, build.cy, build.l, build.cy, { head: true, dash: true }); para(s, "Job 생성", 5.2, build.cy - 0.27, 0.8, 0.2, { size: 10, align: "center" });
  ext.forEach(e => seg(s, build.r, e.cy, e.l, e.cy, { head: true }));
  const vol = node(s, 2.4, 3.55, 5.3, 0.58, "공유 볼륨 `/data`", "실행 폴더, KB, Maven 로컬 저장소, 데이터베이스 파일", "done");
  seg(s, 3.2, 3.05, 3.2, vol.t, { head: true, tail: true }); para(s, "요청을 쓰고 상태를 읽음", 3.3, 3.19, 1.9, 0.22, { size: 10, valign: "middle" });
  seg(s, build.cx, build.b, build.cx, vol.t, { head: true, tail: true }); para(s, "요청을 읽고 로그와 상태를 씀", 6.97, 3.19, 2.3, 0.22, { size: 10, valign: "middle" });
  para(s, "실행 방식은\n`SBMIG_WEB_MODE`가\n정합니다", 0.5, 4.4, 1.75, 0.68, { size: 10.5, bold: true, color: C.text2, valign: "middle" });
  const wm = 2.28, gm = 0.13;
  [["`in-process`", "코드 기본값. PC에서 한 번에 한 건"], ["`k8s-job`", "배포 설정. 업로드마다 Job 하나"], ["`local-job`", "PC에서 Job 방식을 시험할 때"]].forEach(([t, d], i) => node(s, 2.4 + i * (wm + gm), 4.4, wm, 0.68, t, d, "auto")); }

// ================================================================ 4. 실행 하나의 일생
{ const s = content("실행 하나는 업로드에서 내려받기까지 열 단계입니다",
    "요청자가 ZIP을 올리면 웹 파드가 등록하고 빌드 Job을 만듭니다. 빌드 파드는 먼저 ZIP, 설정, sbmig 버전, 환경이 웹 파드와 같은지 대조하고, 같을 때만 실행을 시작합니다. 중단 버튼은 바로 죽이지 않고 단계 사이에서 멈추며, 빌드가 도는 중이면 그 빌드가 끝나야 멈춥니다. 예외가 나도 보고서는 반드시 남습니다." + see("4절"));
  const st = [["업로드", "진행 방식,\n프로젝트명, ZIP", "sbmig/web/app.py", "", "ask"], ["확인", "로그인, 디스크\n여유, 프로젝트명", "sbmig/web/app.py", "", "auto"], ["등록", "실행 id를 만들고\n등록자를 기록", "sbmig/web/runs.py", "start_file", "auto"], ["대기", "요청과 상태를 쓰고\n차례를 기다림", "sbmig/web/runs.py", "_start_job", "auto"], ["Job 생성", "틀 파일을 채워\n빌드 Job을 만듦", "sbmig/web/runs.py", "_create_job", "auto"],
    ["대조", "두 파드의 버전과\n설정이 같은지 봄", "sbmig/web/worker.py", "", "auto"], ["실행", "`sbmig run`이\n이관과 조치를 돌림", "sbmig/graph/engine.py", "", "build"], ["정리", "비밀값을 가리고\n최종 상태를 씀", "sbmig/web/redact.py", "", "auto"], ["표시", "진행 상황과\n결과를 화면에", "sbmig/web/runs.py", "events", "auto"], ["내려받기", "결과 ZIP과\n보고서", "sbmig/web/app.py", "", "ask"]];
  const w = 1.58, g = 0.275, ys = [1.1, 2.55], h = 0.8;
  const n = st.map(([t, d, f, fn, k], i) => { const x = 0.5 + (i % 5) * (w + g), y = ys[i < 5 ? 0 : 1];
    const p = node(s, x, y, w, h, `${i + 1}. ${t}`, d, k); para(s, "`" + f + "`" + (fn ? "\n`" + fn + "`" : ""), x, y + h + 0.05, w, 0.32, { size: 9, align: "center", color: MUTED }); return p; });
  n.forEach((p, i) => { if (i % 5 !== 4) right(s, p, n[i + 1]); });
  const mid = 2.38; route(s, [[n[4].r, n[4].cy], [9.62, n[4].cy], [9.62, mid], [n[5].cx, mid], [n[5].cx, n[5].t]]);
  const cw = 2.12, cg = 0.173;
  [["중단", "단계 사이에서 멈춤.\n도는 빌드는 끝나야 멈춤"], ["웹 파드 재시작", "빌드 파드는 계속 돌고\n다시 떠서 이어서 지켜봄"], ["예외", "실행 중에 예외가 나도\n보고서는 반드시 씀"], ["취약점 해결만", "접수, 조치, 보고서\n세 단계만 돎"]].forEach(([t, d], i) => card(s, 0.5 + i * (cw + cg), 4.0, cw, 1.05, t, d, { size: 11 })); }

// ================================================================ 5. 이관 흐름
begin("이관");
{ const s = content("이관은 접수부터 보고서까지 한 방향으로 갑니다",
    "큰 변환은 자동 변환 단계에서 한 번에 하고, 처음 빌드는 빌드 확인 단계에서 합니다. 오른쪽 칸을 보시면 중단은 앞의 세 단계에만 있고, 그 뒤로는 실패해도 계속 갑니다. 다만 재구성이 실패하면 빌드가 통과해도 성공으로 치지 않습니다. 모든 단계가 작업 복사본의 git에 커밋을 남기므로 무엇이 언제 바뀌었는지는 `git log`가 가장 정확합니다.".replace(/`/g, "") + see("5절"));
  const F = { auto: C.background2, build: C.accent5, llm: C.accent4, loop: C.accent3, done: C.accent1 };
  const c = (t, k) => ({ t, fill: F[k], color: k === "llm" || k === "done" ? C.background1 : C.text1, bold: true });
  table(s, [["단계", "하는 일", "남기는 것", "실패하면"],
    [c("1. 접수", "auto"), "ZIP을 풀고 첫 커밋, 받을 수 있는지 확인", "`project/`의 첫 커밋", "이유를 적고 중단(3)"],
    [c("2. 분석", "auto"), "프로젝트 종류, Java 버전, 라이브러리, 동봉 jar", "`profile.json`", "ADF면 중단(3)"],
    [c("3. 계획", "auto"), "레시피(변환 규칙)와 단계 목록을 규칙으로 정함", "`plan.json`", "옮긴 소스를 확인 못 하면 중단"],
    [c("4. 자동 변환", "auto"), "OpenRewrite 한 번. 빌드는 하지 않음", "커밋, `logs/`", "`rewrite-failed`, 계속"],
    [c("5. 재구성", "auto"), "회사 모듈 구조와 부모 pom으로", "커밋, 파일 이동 기록", "되돌리고 `restructure-failed`"],
    [c("6. 구조 검토", "llm"), "LLM이 pom과 모듈을 한 번 봄", "보고서의 검토 판정", "계속"],
    [c("7. 빌드 확인", "build"), "`mvn clean package`, 테스트 없이", "`logs/`의 빌드 로그", "수정 루프로"],
    [c("8. 수정 루프", "loop"), "오류를 케이스로 묶어 고치고 다시 빌드", "시도마다 커밋, `errors.md`", "남은 오류를 적고 계속"],
    [c("9. 마무리", "auto"), "빌드가 통과한 결과를 다듬음 (다음 쪽)", "커밋, 플래그", "그 단계만 되돌림"],
    [c("10. 보고서", "done"), "KB, 보고서, 결과 ZIP. 조치가 켜져 있으면 그 뒤에", "`report.md`, `result.zip`", "항상 실행"]],
    0.5, 1.1, [1.2, 3.3, 2.0, 2.5], { rowH: 0.325 });
  para(s, "단계 순서 `sbmig/graph/engine.py`   |   단계의 본체 `sbmig/loop/orchestrator.py`", 0.5, 4.83, 9, 0.26, { size: 10.5, color: MUTED, valign: "middle" }); }

// ================================================================ 6. 마무리 단계의 순서
{ const s = content("마무리 여덟 단계는 순서가 중요합니다",
    "빌드가 통과한 뒤에도 다듬을 것이 남아 있어서 여덟 단계를 차례로 돕니다. 앞 단계가 고친 소스를 뒤 단계가 보기 때문에 순서가 중요합니다. 실패하면 그 단계만 되돌립니다. 두 번째 단계는 사내 프레임워크를 전환한 실행에서만 돕니다." + see("5절"));
  const it = [["web.xml 등록", "실행하면 실패할 javax용 등록을 고침", "sbmig/loop/webxml_javax.py"], ["프레임워크 클래스", "전환이 남긴 클래스를 LLM이 다시 씀 (전환만)", "sbmig/loop/port_step.py", 1], ["XML 빈", "빈 정의를 규칙과 LLM으로 Java 설정에 옮김", "sbmig/loop/beanjava_step.py", 1], ["지원 종료 라이브러리", "남은 흔적을 마저 정리", "sbmig/loop/completion.py"],
    ["버전 정리", "부모가 관리하는 버전 표기를 지움", "sbmig/restructure/version_tidy.py"], ["jar 정리", "저장소에서 받는 라이브러리의 jar를 지움", "sbmig/loop/jar_cleanup_step.py"], ["산출물 비교", "원래 있던 파일이 결과에도 있는지 봄", "sbmig/loop/orchestrator.py"], ["임시 루트 pom", "구조를 유지하는 실행이면 만든 pom을 지움", "sbmig/loop/orchestrator.py"]];
  const w = 4.3, h = 0.66, p = 0.8, xs = [0.5, 5.2];
  it.forEach(([t, d, f, llm], i) => { const x = xs[i < 4 ? 0 : 1], y = 1.12 + (i % 4) * p; box(s, x, y, w, h, { fill: llm ? "DDE5EF" : C.background2 });
    badge(s, x + 0.12, y + 0.15, i + 1, { d: 0.36, size: 13, fill: llm ? C.accent4 : C.accent1 });
    const fw = f.length * 0.0695 + 0.08;   // 경로 길이에 맞춰 이름 칸과 나눈다
    para(s, t, x + 0.62, y + 0.06, w - 0.7 - fw, 0.24, { size: 12, bold: true, valign: "middle" });
    para(s, "`" + f + "`", x + w - 0.08 - fw, y + 0.06, fw, 0.24, { size: 9, color: MUTED, align: "right", valign: "middle" });
    para(s, d, x + 0.62, y + 0.33, w - 0.72, 0.26, { size: 11, valign: "middle" });
    if (i % 4 !== 3) seg(s, x + 0.3, y + h, x + 0.3, y + p, { head: true }); });
  const m = 5.0, yl = 1.12 + 3 * p + h / 2, yr = 1.12 + h / 2;
  route(s, [[xs[0] + w, yl], [m, yl], [m, yr], [xs[1], yr]]);
  node(s, 0.5, 4.4, 4.3, 0.62, "앞 단계가 고친 소스를 뒤 단계가 봅니다", "", "build", { titleSize: 12.5 });
  node(s, 5.2, 4.4, 4.3, 0.62, "실패하면 그 단계만 되돌립니다", "", "build", { titleSize: 12.5 }); }

// ================================================================ 7. 수정 루프와 KB
{ const s = content("한 케이스는 LLM 없이 먼저, 안 되면 LLM으로 고칩니다",
    "오류를 모양이 같은 것끼리 묶은 것이 케이스이고, 케이스마다 위의 순서대로 시도합니다. 고친 것은 커밋하고 다시 빌드해서, 오류가 줄었을 때만 남깁니다. 통한 스크립트는 KB에 남아 다음 프로젝트에서 LLM을 부르지 않고 다시 씁니다. LLM 답을 막는 장치는 실수를 막는 것이지 악의적인 코드를 가두는 보안 격리는 아닙니다." + see("6절"));
  const w = 1.58, g = 0.275, y = 1.4, h = 0.78, x = i => 0.5 + i * (w + g);
  const n = [["사전 시도", "정해진 규칙으로", "auto"], ["재사용", "KB에 저장된\n스크립트로", "auto"], ["보강", "듣지 않은 스크립트를\n고쳐 씀", "llm"], ["새로 쓰기", "스크립트를\n처음부터 씀", "llm"], ["차단", "사유를 남기고\n넘김", "loop"]].map(([t, d, k], i) => node(s, x(i), y, w, h, t, d, k));
  n.forEach((p, i) => { if (i < 4) right(s, p, n[i + 1]); });
  para(s, "LLM을 부르지 않음", x(0), 1.09, 2 * w + g, 0.26, { size: 11, bold: true, color: C.text2, align: "center", valign: "middle" });
  para(s, "LLM이 씀", x(2), 1.09, 2 * w + g, 0.26, { size: 11, bold: true, color: C.accent4, align: "center", valign: "middle" });
  para(s, "횟수를 다 쓰거나\n프로젝트 밖의 일", x(4) - 0.1, 1.0, w + 0.2, 0.36, { size: 10, align: "center", valign: "bottom" });
  head(s, "한 라운드: 고치고 다시 빌드하는 한 바퀴", 0.5, 2.36, 6);
  const y2 = 2.7, fix = node(s, 0.5, y2 + 0.12, 1.58, 0.66, "고치고 커밋", "원인이 되는 케이스부터", "auto", { descSize: 9.5 });
  const b = node(s, x(1), y2 + 0.12, w, 0.66, "다시 빌드", "오류 목록을 비교", "build");
  right(s, fix, b);
  const rs = [["오류가 줄었으면", "남깁니다", "done"], ["나빠졌으면", "되돌립니다", "loop"], ["달라진 것이 없으면", "다음 시도 전에 되돌립니다", "ask"]];
  const bus = b.r + 0.14, rx = x(2); seg(s, b.r, b.cy, bus, b.cy); seg(s, bus, y2 + 0.13, bus, y2 + 0.77);
  rs.forEach(([a, t, k], i) => { const yy = y2 + i * 0.32; node(s, rx, yy, 5.29, 0.27, `${a} ${t}`, "", k, { titleSize: 11 }); seg(s, bus, yy + 0.135, rx, yy + 0.135, { head: true }); });
  table(s, [["KB `kb-v2/`", "내용"], ["`errors.jsonl`", "오류와 시도 기록"], ["`cases.md`", "사람이 읽는 케이스 목록"], ["`case.json`", "버전마다의 성공, 실패, 쓰인 프로젝트"], ["`fix_v<N>.py`", "수정 스크립트"]], 0.5, 3.8, [1.35, 2.95], { rowH: 0.255, size: 10, boldFirst: false });
  card(s, 5.0, 3.8, 4.5, 1.3, "LLM 답은 네 번 거릅니다", ["답의 형식을 읽음", "정적 검사: 허용한 import만", "별도 프로세스, 제한된 API: `.git/`, `.mvn/`에 못 씀", "다시 빌드해서 채점"], { size: 10.5, gap: 1 }); }

// ================================================================ 8. 사내 프레임워크 세 가지 방법
begin("사내 프레임워크와 조치");
{ const s = content("사내 프레임워크 프로젝트는 세 가지 방법으로 다룹니다",
    "사내 프레임워크 위에서 만든 프로젝트는 일반 이관과 다르게 다룹니다. 기본은 업그레이드이고, 요청자가 화면에서 다른 방법을 고를 수 있습니다. 줄인 범위와 업그레이드는 변환이 끝났으면 빌드가 실패해도 화면에 완료로 나오니, 빌드 통과 여부는 결과 줄에서 확인하셔야 합니다. 저장소의 테스트는 진짜 프레임워크가 아니라 그것을 흉내 낸 대역 라이브러리로 돕니다." + see("7절"));
  const h = (t, fill, color) => ({ t, fill, color });
  table(s, [[h("", C.text2), h("업그레이드 `upgrade`", C.accent1, C.background1), h("전환 `convert`", C.accent4, C.background1), h("줄인 범위 `reduced`", C.accent5, C.text1)],
    ["결과", "같은 프로젝트에서 사내 프레임워크를 Spring Boot용 버전으로 올림", "사내 프레임워크가 빠진 새 Spring Boot 프로젝트", "구조와 프레임워크 버전은 그대로, JDK 21과 jakarta만 적용"],
    ["달라지는 흐름", "자동 변환 뒤에 업그레이드 단계", "접수에서 새로 만들고 그 뒤는 일반 이관과 같음", "빌드는 한 번"],
    ["재구성, 검토", "없음", "있음", "없음"], ["수정 루프", "있음", "있음", "없음"],
    ["코드와 문서", "`sbmig/loop/upgrade.py`\n`docs/FW-UPGRADE.md`", "`sbmig/loop/convert.py`\n`docs/FW-CONVERT.md`", "`agent-doc/13-framework-projects.md`"]],
    0.5, 1.1, [1.2, 2.6, 2.6, 2.6], { rowH: [0.34, 0.5, 0.5, 0.3, 0.3, 0.46], size: 11 });
  head(s, "방법은 이 순서로 정해집니다", 0.5, 3.66, 5);
  const w = 2.0, g = 0.333, n = [["요청자의 선택", "화면 또는\n`--framework-mode`", "ask"], ["서버 설정", "`framework.mode`", "auto"], ["기본값", "`upgrade`", "done"], ["설정이 모자라면", "`upgrade.min_version` 등이\n없으면 줄인 범위", "build"]].map(([t, d, k], i) => node(s, 0.5 + i * (w + g), 3.96, w, 0.62, t, d, k, { descSize: 9.5 }));
  n.forEach((p, i) => { if (i < 3) right(s, p, n[i + 1]); });
  node(s, 0.5, 4.72, 9, 0.38, "주의: 화면의 「완료」는 빌드 통과가 아닙니다. 결과 줄의 `build=` 값을 확인하세요", "", "loop", { titleSize: 11.5 }); }

// ================================================================ 9. 취약점 조치
{ const s = content("취약점 조치는 검사, 계획, 적용, 재검사를 되풀이합니다",
    "이관 뒤의 조치는 이관이 성공했을 때 이어지고, 줄인 범위와 업그레이드 실행은 빌드가 실패해도 이어집니다. API는 웹이 직접 실행하는 방식이고 remediation.trusted_projects를 켰을 때만 됩니다. 평가에서 더 고칠 것이 있으면 계획이 아니라 라이브러리 목록부터 다시 합니다. scan_incomplete는 검사 결과를 다 받지 못했다는 뜻이지 취약점 0건이 아니므로 꼭 구분해 주시기 바랍니다." + see("8절"));
  para(s, "**시작하는 길 셋**   이관이 성공한 뒤   |   「취약점 해결」만 골라서   |   API `POST /api/remediations`", 0.5, 1.03, 9, 0.26, { size: 11, valign: "middle" });
  const w = 1.58, g = 0.275, x = i => 0.5 + i * (w + g), h = 0.68, y1 = 1.4, y2 = 2.5;
  const D = [["1. 기준 빌드", "고치기 전 프로젝트", "build"], ["2. 기준 검사", "IVAS에서 목록 받기", "scan"], ["3. 라이브러리 목록", "어디서 들어왔는지", "auto"], ["4. 계획", "올릴 버전, 고칠 pom", "auto"], ["5. 적용", "pom을 고침", "auto"],
    ["6. 빌드", "실패하면 수정 루프", "build"], ["7. 산출물 고정", "검사할 결과물 확정", "auto"], ["8. 재검사", "고친 프로젝트를 검사", "scan"], ["9. 평가", "더 고칠 것이 있나", "ask"], ["10. 보고서", "고친 것과 남은 것", "done"]];
  const n = D.map(([t, d, k], i) => node(s, x(i < 5 ? i : 9 - i), i < 5 ? y1 : y2, w, h, t, d, k, { titleSize: 11 }));
  for (let i = 0; i < 4; i++) right(s, n[i], n[i + 1]);
  seg(s, n[4].cx, n[4].b, n[5].cx, n[5].t, { head: true });
  for (let i = 5; i < 9; i++) left(s, n[i], n[i + 1]);
  const mid = (y1 + h + y2) / 2; route(s, [[n[8].cx, n[8].t], [n[8].cx, mid], [n[2].cx, mid], [n[2].cx, n[2].b]], { color: "B5452A", width: 1.75 });
  label(s, (n[8].cx + n[2].cx) / 2, mid, "남으면 다시", 0.85);
  para(s, "횟수 한도 `remediation.max_rounds`", n[2].cx + 0.15, mid - 0.12, 3.2, 0.24, { size: 10, valign: "middle", color: LINE });
  table(s, [["상태", "뜻"], ["`SUCCEEDED`", "완료"], ["`INCOMPLETE`", "일부만"], ["`FAILED`", "실패"], ["`STOPPED`  `INTERRUPTED`", "중간에 멈춤. 직접 다시 시작"], ["`AWAITING_CONFIRMATION`", "IVAS를 먼저 확인하고 다시 시작"]], 0.5, 3.4, [2.05, 2.25], { rowH: 0.28, size: 10.5, boldFirst: false });
  card(s, 5.0, 3.4, 4.5, 1.1, "버전을 고르는 법", "안전한 버전 가운데 승인된 저장소에 있는 가장 낮은 것.\n메이저가 같은 버전이 먼저. 사내 라이브러리는 올리지 않음.\n모두 만족하는 것이 없으면 가장 많이 해결하는 버전", { size: 10.5 });
  node(s, 5.0, 4.6, 4.5, 0.48, "`scan_incomplete`는 0건이 아닙니다", "검사 결과를 다 받지 못했다는 뜻입니다", "loop"); }

// ================================================================ 10. 실행 결과를 읽는 법
{ const s = content("문제를 전달받으면 결과 줄부터 봅니다",
    "실행마다 로그 끝에 결과 줄이 하나 남으니, 문제를 전달받을 때 이 줄부터 달라고 하시면 됩니다. 차단된 오류는 unresolved에 들어 있지 않으니 blocked와 함께 보시고, 종료 코드가 2인데 결과 줄이 없으면 명령 인자나 회사 설정 파일을 확인합니다. 저널은 실행이 내린 결정을 한 줄씩 적은 파일이고, 보고서는 기본값이 영어라 한국어로 보려면 report.language를 ko로 둡니다. 회사 PC에서는 script.md의 명령을 쳐서 짧은 출력을 받아 보시면 됩니다." + see("9절"));
  s.addText("SBMIG-RESULT run=... exit=2 build=FAIL unresolved=0 blocked=10 open=0 resolved=8 llm=4 attn=... review=...", { shape: pres.shapes.ROUNDED_RECTANGLE, rectRadius: 0.05, x: 0.5, y: 1.05, w: 9, h: 0.34, fontFace: MONO, fontSize: 9.5, color: C.background1, fill: { color: C.text1 }, line: { color: C.text1 }, align: "left", valign: "middle", margin: 8, objectName: "결과 줄" });
  const w = 2.12, g = 0.173;
  [["0", "마지막 빌드 통과,\n차단 없음", "done"], ["2", "오류나 차단이 남음,\n재구성 실패, 인자 오류", "build"], ["3", "받지 않음, 환경 문제,\n중단 요청, 실행 중 예외", "loop"], ["1", "보호 장치 밖의 예외.\n드뭅니다", "ask"]].forEach(([c, t, k], i) => node(s, 0.5 + i * (w + g), 1.49, w, 0.66, `exit ${c}`, t, k, { titleSize: 12 }));
  head(s, "실행 폴더에서 볼 파일", 0.5, 2.27, 4.3);
  table(s, [["파일", "언제 보나"], ["`report.md`", "항상 먼저. 「확인해 주세요」부터"], ["`errors.md`", "오류마다 무엇을 시도했는지"], ["`sbmig.log`", "시간 순서로 따라갈 때"], ["`journal.jsonl`", "저널. 왜 그렇게 결정했는지"], ["`logs/`", "Maven과 OpenRewrite의 출력"], ["`project/`", "작업 복사본. git 저장소"], ["`remediation/`", "조치의 상태, 로그, 보고서"]], 0.5, 2.58, [1.4, 2.9], { rowH: 0.31, size: 10.5, boldFirst: false });
  head(s, "진단하는 순서", 5.1, 2.27, 1.4);
  para(s, "한국어 제목은 `report.language`가 `ko`일 때", 6.5, 2.27, 3.0, 0.26, { size: 9.5, color: MUTED, align: "right", valign: "middle" });
  ["결과 줄의 `exit`, `build`, `attn`", "`report.md`의 「확인해 주세요」, 남은 오류, 차단", "`errors.md`에서 그 오류의 시도 목록", "`journal.jsonl`의 결정과 되돌림", "`logs/`의 마지막 빌드 로그, `[ERROR]` 줄", "`project/`에서 `git log --oneline`", "LLM 기록(설정했을 때만): 사실이 충분했는지", "원인 정하기: 사실 부족, 같은 답 되풀이,\n프로젝트 밖의 일, sbmig의 버그"]
    .forEach((t, i) => { const y = 2.6 + i * 0.305; badge(s, 5.1, y, i + 1, { d: 0.24, size: 10 }); para(s, t, 5.44, i === 7 ? y - 0.01 : y, 4.06, i === 7 ? 0.36 : 0.24, { size: 10.5, valign: i === 7 ? "top" : "middle" }); }); }

// ================================================================ 11. 코드 지도
begin("코드와 개발");
{ const s = content("코드는 이 열 개 파일부터 읽습니다",
    "처음에는 왼쪽의 열 개 파일을 번호 순서로 읽으시면 전체가 이어집니다. 오른쪽 아래의 매우 큰 파일은 처음부터 끝까지 읽지 마시고, 코드맵이나 호출 표에서 함수를 찾아 그 자리만 읽으시기 바랍니다. 하려는 일에 맞는 파일을 고르는 표도 문서에 있습니다." + see("10절"));
  const f = [["sbmig/graph/engine.py", "단계가 이어지는 순서"], ["sbmig/core/models.py", "보고서, 오류, 시도, 계획의 모양"], ["sbmig/loop/orchestrator.py", "`step_`, `_step_` 함수와\n`_finalize`만"], ["sbmig/plan/planner.py", "종류에 따라 달라지는 단계"], ["sbmig/triage/scripts.py", "재사용, 보강, 새로 쓰기 고르기"],
    ["sbmig/loop/fixloop.py", "`_fix_round`, `_handle_case`, `_score`"], ["sbmig/script/api.py", "LLM 스크립트가 할 수 있는 일"], ["sbmig/web/runs.py", "업로드와 Job이 만나는 곳"], ["sbmig/remediations/chain.py", "이관과 조치를 잇는 곳"], ["config/default.yml", "모든 설정 키와 한국어 설명"]];
  f.forEach(([p, d], i) => { const y = 1.1 + i * 0.402; box(s, 0.5, y, 4.45, 0.36); badge(s, 0.56, y + 0.05, i + 1, { d: 0.26, size: 10 });
    para(s, "`" + p + "`", 0.9, y + 0.02, 2.05, 0.32, { size: 9, bold: true, valign: "middle" }); para(s, d, 3.0, y + 0.02, 1.92, 0.32, { size: 9.8, valign: "middle" }); });
  table(s, [["맡은 일", "`sbmig/` 아래 폴더"], ["실행을 이끎", "`graph/` `loop/`"], ["분석에서 검토까지", "`analyze/` `plan/` `rewrite/`\n`restructure/` `review/`"], ["빌드와 수정", "`build/` `triage/` `fix/` `llm/`\n`script/`"], ["케이스와 KB", "`errors/` `kb/`"], ["사내 프레임워크, XML 빈", "`fwconvert/` `port/` `fwupgrade/`\n`beanjava/`"], ["취약점 조치", "`remediations/` `advisory/`"], ["보고서, 화면", "`report/` `web/`"], ["여러 프로젝트, 공통", "`fleet/` `core/`"]],
    5.15, 1.1, [1.6, 2.75], { rowH: [0.24, 0.22, 0.33, 0.33, 0.22, 0.33, 0.22, 0.22, 0.22], size: 9.8, boldFirst: false });
  const big = [["orchestrator.py", 9700], ["fixloop.py", 9500], ["restructurer.py", 7500], ["markdown.py", 5300], ["i18n.py", 5200]];
  head(s, "5,000줄이 넘는 파일 (약, 줄 수)", 5.15, 3.54, 4.35);
  s.addChart(pres.charts.BAR, [{ name: "줄 수", labels: big.map(b => b[0]), values: big.map(b => b[1]) }], { x: 5.1, y: 3.78, w: 4.4, h: 1.36, barDir: "bar", barGapWidthPct: 35, chartColors: [C.accent3], catAxisOrientation: "maxMin",
    showTitle: false, showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: "#,##0", dataLabelFontSize: 10, dataLabelColor: C.text1, dataLabelFontFace: "+mn-lt",
    catAxisLabelFontSize: 10, catAxisLabelColor: C.text1, catAxisLabelFontFace: MONO, valAxisHidden: true, valAxisMinVal: 0, valAxisMaxVal: 11000, valGridLine: { style: "none" }, catGridLine: { style: "none" }, showLegend: false, altText: "5,000줄이 넘는 파일 다섯 개의 줄 수", objectName: "큰 파일 차트" }); }

// ================================================================ 12. 설정과 지식 데이터
{ const s = content("설정은 네 층이 겹치고, 규칙은 지식 폴더에 있습니다",
    "설정은 아래 층부터 읽고 뒤에 오는 것이 앞의 값을 덮습니다. 목록 값은 합쳐지지 않고 통째로 바뀌므로, 회사 파일에서 목록을 덮을 때는 기본 목록을 다시 적어야 합니다. 회사 라이브러리는 KB 폴더의 표에 한 줄씩 더하면 되고, 이미지를 다시 만들지 않아도 다음 실행부터 적용됩니다." + see("11절"));
  head(s, "위층이 아래층을 덮습니다", 0.5, 1.05, 4.3);
  [["명령 인자", "`--java-home` 등", "done"], ["환경 변수", "`SBMIG_<섹션>__<키>`", "auto"], ["회사 설정", "`--config`로 준 `artifacts.yml`", "auto"], ["기본값", "`config/default.yml`", "ask"]].forEach(([t, d, k], i) => {
    const y = 1.38 + i * 0.47; node(s, 0.95, y, 3.85, 0.4, "", "", k); const col = k === "done" ? C.background1 : C.text1;
    para(s, t, 1.08, y, 1.05, 0.4, { size: 12, bold: true, color: col, valign: "middle" }); para(s, d, 2.13, y, 2.6, 0.4, { size: 10.5, color: col, valign: "middle" }); });
  seg(s, 0.7, 3.19, 0.7, 1.38, { head: true, width: 2 });
  head(s, "지식 데이터", 5.0, 1.05, 4.5);
  table(s, [["`knowledge/`", "내용"], ["`recipes/`", "쓰는 레시피의 목록"], ["`libraries/`", "라이브러리 안내, Jakarta 빌드 표"], ["`notes/`", "LLM 프롬프트에 붙이는 설명"], ["`config/`", "web.xml, 외부 설정, 환경 오류 규칙"], ["`fwconvert/` `fwupgrade/`", "사내 프레임워크 규칙"], ["`kb/` `rewrite/`", "가릴 값, 건너뛸 플러그인 속성"]], 5.0, 1.38, [1.95, 2.55], { rowH: 0.262, size: 10.5, boldFirst: false });
  head(s, "자주 바꾸는 설정 키", 0.5, 3.38, 5);
  const ks = [["`artifacts.parent`  `artifacts.mandatory`", "회사 부모 pom, 사내 라이브러리"], ["`framework.mode`  `upgrade.min_version`", "사내 프레임워크 처리"], ["`build.java_home`  `build.settings_file`", "JDK와 Maven 설정"], ["`loop.max_total_minutes`", "수정 루프의 시간 한도"], ["`remediation` 섹션", "조치를 켤지, 몇 번 반복할지"], ["`kb.dir`", "KB 폴더"]];
  ks.forEach(([k, d], i) => { const x = 0.5 + (i % 3) * 3.05, y = 3.68 + Math.floor(i / 3) * 0.55; box(s, x, y, 2.9, 0.49); para(s, k, x + 0.08, y + 0.03, 2.78, 0.21, { size: 9, bold: true, valign: "middle" }); para(s, d, x + 0.08, y + 0.24, 2.78, 0.22, { size: 10.5, valign: "middle" }); });
  para(s, "**목록 값**은 합쳐지지 않고 통째로 바뀝니다", 0.5, 4.83, 4.3, 0.28, { size: 11, valign: "middle" });
  para(s, "`--config`의 **없는 파일**은 건너뜁니다(`run`은 알리지 않음)", 5.0, 4.83, 4.5, 0.28, { size: 11, valign: "middle" }); }

// ================================================================ 13. 개발과 테스트
{ const s = content("변경 하나는 자리 찾기에서 전체 확인까지 갑니다",
    "코드를 고치기 전에 자리를 찾고, 왜 그렇게 되어 있는지 계약을 먼저 읽습니다. 픽스처는 테스트에 쓰는 작은 예제 프로젝트이고, 새 시나리오에는 픽스처를 하나 만듭니다. 평소에는 만진 폴더만 테스트하고, 올리기 전에 한 번 전체를 돌립니다. e2e는 실제 Maven으로 도는 시험이고, JAVA21_HOME과 JAVA8_HOME을 명령에 함께 주지 않으면 Maven 문제처럼 보이는 오류로 멈춥니다." + see("12절"));
  const st = [["자리 찾기", "코드맵이나 호출 표", "`docs/workflow`"], ["계약 읽기", "왜 그렇게 되어 있는지", "`docs/INTERFACES.md`"], ["픽스처", "작은 예제 프로젝트", "`fixtures/projects`"], ["코드", "새 설정 키는 두 곳에 함께", "`sbmig/core/config.py`\n`config/default.yml`"], ["테스트", "만진 폴더를 돌림", "`tests`"], ["문서", "바뀐 동작을 적음", "`agent-doc`\n`docs/workflow`"], ["코드맵", "호출 표를 고쳤으면", "`scripts/codemap/`\n`build_codemap.py`"], ["전체 확인", "한 번 돌리고 올림", "`tests`"]];
  const w = 2.0, g = 0.333, h = 0.88, ys = [1.06, 2.12];
  const n = st.map(([t, d, f], i) => { const x = 0.5 + (i % 4) * (w + g), y = ys[i < 4 ? 0 : 1], k = i === 7 ? "done" : "auto", q = node(s, x, y, w, h, "", "", k), col = k === "done" ? C.background1 : C.text1;
    para(s, `${i + 1}. ${t}`, x + 0.08, y + 0.05, w - 0.16, 0.22, { size: 11.5, bold: true, color: col, valign: "middle" });
    para(s, d, x + 0.08, y + 0.28, w - 0.16, 0.21, { size: 10.5, color: col, valign: "middle" });
    para(s, f, x + 0.08, y + 0.51, w - 0.16, 0.34, { size: 9.3, color: col }); return q; });
  n.forEach((p, i) => { if (i % 4 !== 3) right(s, p, n[i + 1]); });
  const mid = (ys[0] + h + ys[1]) / 2; route(s, [[n[3].cx, n[3].b], [n[3].cx, mid], [n[4].cx, mid], [n[4].cx, n[4].t]]);
  table(s, [["언제", "명령", "참고"], ["만진 폴더만", "`python -m pytest tests/web -q`", "폴더 이름만 바꿔서"], ["문서를 고쳤을 때", "`python -m pytest tests/docs -q`", "문서와 코드가 묶여 있음"], ["픽스처를 고쳤을 때", "`python -m pytest tests/fixtures -q`", "`expected.json`도 함께"], ["올리기 전 한 번", "`python -m pytest -q -n 4`", "2만 2천여 개, 13분쯤"], ["실제 Maven으로", "`JAVA21_HOME=... JAVA8_HOME=... scripts/e2e.sh --only pure-java,boot3`", "픽스처 두 개만 실행"]], 0.5, 3.12, [1.5, 5.65, 1.85], { rowH: 0.255, size: 10 });
  const cw = 2.87, cg = 0.195;
  ["주석은 한국어가 먼저입니다", "`ruff check`는 고친 파일에만", "테스트 결과는 `out/` 아래에만"].forEach((t, i) => node(s, 0.5 + i * (cw + cg), 4.76, cw, 0.34, t, "", "build", { titleSize: 11 })); }

// ================================================================ 14. 배포
{ const s = content("이미지는 둘, 언제나 함께 올립니다",
    "웹과 빌드, 두 이미지를 같은 체크아웃에서 같은 인자로 만들어 함께 올립니다. 한쪽만 올리면 빌드 파드가 버전이 다른 것을 알아채고 모든 업로드를 거절합니다. 틀 파일은 웹 이미지 안의 것을 읽기 때문에 이미지를 만들기 전에 값을 먼저 채워야 합니다. 처음 배포할 때는 deploy/CHECKLIST.md를 위에서부터 따라가시면 됩니다." + see("13절"));
  node(s, 0.5, 1.1, 4.4, 0.62, "웹 이미지", "`deploy/docker/Dockerfile.web`: Python, 앱 코드, PostgreSQL", "auto", { titleSize: 13, descSize: 9.8 });
  node(s, 5.1, 1.1, 4.4, 0.62, "빌드 이미지", "`deploy/docker/Dockerfile.build`: 앱 코드, JDK 21·8, Maven, git", "build", { titleSize: 13, descSize: 9.8 });
  const w = 1.35, g = 0.18, y = 1.98, h = 1.12;
  const n = [["틀 채우기", "Job 틀의\n`CHANGE_ME` 값", "auto"], ["이미지 만들기", "같은 체크아웃,\n같은 인자", "auto"], ["버전 비교", "두 이미지의\n`sbmig version`", "ask"], ["올리기", "두 이미지를\n모두", "auto"], ["웹 파드 재시작", "새 이미지를\n받게 함", "auto"], ["확인", "화면 맨 아래의\n버전 줄", "done"]].map(([t, d, k], i) => node(s, 0.5 + i * (w + g), y, w, h, `${i + 1}\n${t}`, d, k, { titleSize: 11.5 }));
  n.forEach((p, i) => { if (i < 5) right(s, p, n[i + 1]); });
  node(s, 0.5, 3.24, 9, 0.32, "두 버전이 다르면 올리지 마세요. 빌드 파드가 모든 업로드를 거절합니다", "", "loop", { titleSize: 11.5 });
  table(s, [["바꾼 것", "할 일"], ["`sbmig/`  `knowledge/`  `config/`  회사 설정 파일", "두 이미지를 다시 만들어 올리고 웹 파드 재시작"], ["`deploy/k8s/81-web-job.template.yaml`", "이미지를 다시 만들어 올리고 웹 파드 재시작"], ["`deploy/k8s/20-configmap.yaml`  Secret 값", "적용하고 웹 파드 재시작"], ["KB의 회사 표", "파일만 고침. 다음 실행부터 적용"]], 0.5, 3.7, [4.6, 4.4], { rowH: 0.28, size: 10.5, boldFirst: false }); }

// ================================================================ 15, 16. 주의할 곳
begin("주의할 곳");
function rules(s, x, y, w, title, items, o) {
  s.addText(title, { shape: pres.shapes.ROUNDED_RECTANGLE, rectRadius: 0.05, x, y, w, h: 0.38, fill: { color: o.fill }, line: { color: o.fill }, color: o.color || C.background1, bold: true, fontSize: 13, align: "left", valign: "middle", margin: 8, objectName: `묶음 ${title}` });
  items.forEach(([n, t, why], i) => { const yy = y + 0.47 + i * o.pitch; box(s, x, yy, w, o.pitch - 0.08);
    badge(s, x + 0.1, yy + 0.11, n, { d: 0.32, size: 12, fill: o.fill, color: o.color });
    para(s, t, x + 0.53, yy + 0.06, w - 0.6, 0.26, { size: 11.5, bold: true, valign: "middle" }); para(s, why, x + 0.53, yy + 0.32, w - 0.6, o.pitch - 0.42, { size: 10.5 }); });
}
{ const s = content("주의할 곳 1: 남기면 안 되는 것과 운영 구조",
    "번호는 문서 14절의 번호와 같습니다. 왼쪽은 회사 값, 개인 정보, 내부 이름이 밖으로 나가지 않게 하는 규칙입니다. 오른쪽은 배포와 운영에서 어기기 쉬운 규칙이고, 특히 파드나 CPU를 늘리는 일은 라이선스 비용과 이어지므로 먼저 이야기해야 합니다." + see("14절"));
  rules(s, 0.5, 1.08, 4.4, "밖으로 나가면 안 되는 것", [[1, "회사 값은 코드에 쓰지 않기", "회사 설정 파일, ConfigMap, 회사 표에만.\n비밀값은 Secret에만"], [15, "개인 정보를 남기지 않기", "사번, 이름, SSO 토큰.\n실행 폴더와 로그는 여러 사람이 내려받음"], [16, "요청자 문장에 설정 이름 쓰지 않기", "서버 경로도 안 됨. 영어 문장을 만들면\n`sbmig/report/i18n.py`에 한국어 규칙도"], [17, "`innerHTML`에 넣지 않기", "올린 프로젝트의 글자가\n스크립트로 실행될 수 있음"]], { fill: C.accent4, pitch: 0.9 });
  rules(s, 5.1, 1.08, 4.4, "운영 구조를 지키는 것", [[2, "이미지 두 개를 함께 올리기", "웹 파드도 재시작. 한쪽만 올리면\n업로드가 거절됨"], [3, "파드, CPU를 늘리기 전에 상의", "vCPU 수에 라이선스 비용이 붙음.\n인프라 담당과 먼저"], [4, "KB는 파일로 두기", "데이터베이스는 웹의 실행 등록 기록만,\n웹 파드 안에서만 접속"], [14, "Windows와 리눅스 모두에서", "경로 구분자와 인코딩.\n올라온 파일은 UTF-8이 아닐 수 있음"]], { fill: C.accent1, pitch: 0.9 }); }
{ const s = content("주의할 곳 2: 판단 원칙과 고치는 순서",
    "왼쪽은 실행이 무엇을 어떻게 판단해야 하는지에 관한 원칙입니다. 파일 하나 때문에 단계 전체를 포기하게 만들면 요청자가 쓸 수 있는 결과를 버리게 됩니다. 오른쪽은 코드를 고치고 확인할 때의 규칙이고, 문서와 코드가 테스트로 묶여 있다는 점을 특히 기억해 주시기 바랍니다." + see("14절"));
  rules(s, 0.5, 1.08, 4.4, "실행의 판단 원칙", [[5, "목표는 빌드 통과", "파일 하나로 단계를 포기하지 않고 플래그로 남김"], [6, "groupId를 열쇠로 쓰지 않기", "같은 artifactId가 수십 개 groupId 아래에 있음"], [7, "버전을 추측하지 않기", "저장소, effective pom(합친 최종 pom), `knowledge/` 표"], [12, "LLM 차단 규칙을 쉽게 풀지 않기", "생긴 이유를 `docs/PLAN.md`에서 먼저 읽기"], [13, "현업이 정한 기본값은 확인하고", "예: `remediation.after_failed_build`"]], { fill: C.accent3, color: C.text1, pitch: 0.715 });
  rules(s, 5.1, 1.08, 4.4, "고치고 확인할 때", [[8, "`orchestrator.py`는 자리부터 찾기", "단계 순서를 바꾸면 저널, 보고서,\n재개가 함께 달라짐"], [9, "문서를 고치면 `tests/docs`", "`docs/workflow/`를 고치면\n코드맵도 다시 만들기"], [10, "전체 테스트는 올리기 전 한 번", "가끔 떨어지면 그 파일만 다시.\ne2e에는 JDK 8과 21이 모두 필요"], [11, "픽스처는 기대값과 함께", "`expected.json`과 `tests/fixtures`.\n새 시나리오에는 새 픽스처"]], { fill: C.accent5, color: C.text1, pitch: 0.9 }); }

// ================================================================ 17. 알려진 한계
begin("남은 일과 첫 주");
{ const s = content("알려진 한계와 미뤄 둔 결정입니다",
    "빌드 통과까지만 보장한다는 점이 가장 큰 한계입니다. 실행 중 오류와 동작이 같은지는 담당 팀이 확인해야 합니다. 운영에서는 웹 파드 복제본을 1로 지키고, 오래된 실행 폴더는 sbmig clean으로 지우되 --dry-run으로 먼저 봐야 한다는 점을 기억해 주시기 바랍니다. llm.case_thread는 꺼 두었고, 비용을 재고 나서 켤지 정하면 됩니다." + see("15절"));
  const w = 4.4, h = 1.93, X = [0.5, 5.1], Y = [1.1, 3.17];
  card(s, X[0], Y[0], w, h, "빌드까지만 확인합니다", ["애플리케이션을 띄우지 않아 실행 중 오류는 모름", "사내 프레임워크 테스트는 흉내 낸 대역 라이브러리로", "전환 뒤 다시 쓴 클래스: 컴파일만 확인"], { fill: "FBEAE5", size: 12, gap: 6 });
  card(s, X[1], Y[0], w, h, "다루지 않는 프로젝트 모양", ["MSA의 Boot가 아닌 WAR: 부모 pom만 바꿈", "맨 위 pom이 있는데 묶이지 않은 pom: 보고서에 이름만", "모듈 하나인 Boot 앱 나누기: 일부 조합은 제외", "케이스 묶음이 거친 곳: 다른 원인이 섞일 수 있음"], { size: 12, gap: 6 });
  card(s, X[0], Y[1], w, h, "운영에서 지킬 것", ["웹 파드 복제본은 1. 두 번째 웹 파드를 감지하지 않음", "오래된 실행 폴더는 자동으로 지우지 않음", "쿠버네티스 API가 오래 끊기면 대기열이 멈춤", "SSO 실패 횟수는 재시작하면 지워짐"], { fill: "FBF1DC", size: 12, gap: 6 });
  card(s, X[1], Y[1], w, h, "만들지 않거나 미룬 것", ["EAR 산출물: 내장 톰캣으로 배포하므로 만들지 않음", "모듈 밖 소스 옮기기(레이아웃 정규화)에 LLM 붙이기", "데이터베이스를 다른 파드에 열기", "`aop:config` 등 나머지 XML 요소", "`llm.case_thread`: 꺼 둠. 비용을 재고 정함"], { fill: "E9E4F3", size: 12, gap: 5 }); }

// ================================================================ 18. 열려 있던 일
{ const s = content("인수 시점에 열려 있던 일은 세 묶음입니다",
    "이 쪽만 특정 시점의 상태입니다. 왼쪽은 회사 프로젝트로 다시 돌려 확인하면 되는 것이고, 가운데는 누군가 정해야 하는 것이고, 오른쪽은 다른 팀의 답을 기다리는 것입니다. 하나씩 확인하고 끝난 것은 문서에서 지워 주시기 바랍니다." + see("16절"));
  const w = 2.9, g = 0.15, y = 1.1, col = [["다시 돌려 확인할 것", C.accent1, C.background1, ["부모로 이어진 배치 모듈은 이관되고\npom만 있는 폴더는 빠지는지\n`intake.parent_linked_poms`", "UTF-8이 아닌 `.gitignore`가 있어도 끝까지 도는지", "XML 요소를 규칙으로 옮긴 결과\n`script.md` 15번", "자동 변환이 10분쯤 걸린 원인\n`script.md` 17번"]],
    ["결정이 필요한 것", C.accent5, C.text1, ["시작 클래스의 `scanBasePackages` 값", "대기 중인 취약점 조치를 화면에서 이어 가게 할지", "프로젝트 밖 파일을 못 옮기면 멈추는 규칙", "스크립트만 있는 배치 폴더, WAR에 의존하는 EAR", "`remediation.foreign_repository`의 회사 값", "허용 출처의 `https://*`, 호출되지 않는 함수"]],
    ["답을 기다리는 것", C.accent4, C.background1, ["**인프라**: 스토리지 클래스, 데이터베이스 볼륨 경로, PVC를 누가 쓰는지", "**IVAS 담당**: 같은 프로젝트 이름을 다시 등록할 수 있는지", "**SSO 담당**: 이름이 든 응답 항목\n`SBMIG_SSO_NAME_ITEM`", "**저장소 담당**: Maven 저장소의 제품과 버전"]]];
  col.forEach(([t, fill, color, it], i) => { const x = 0.5 + i * (w + g); s.addText(`${t}  ${it.length}`, { shape: pres.shapes.ROUNDED_RECTANGLE, rectRadius: 0.05, x, y, w, h: 0.42, fill: { color: fill }, line: { color: fill }, color, bold: true, fontSize: 13.5, align: "center", valign: "middle", margin: 4, objectName: `묶음 ${t}` });
    const p = (5.1 - 1.62) / it.length; it.forEach((q, j) => { const yy = 1.62 + j * p; box(s, x, yy, w, p - 0.08); para(s, q, x + 0.12, yy, w - 0.24, p - 0.08, { size: 10.8, valign: "middle" }); }); }); }

// ================================================================ 19. 첫 주
{ const s = content("첫 주에는 읽고, 한 번 돌려 보고, 작게 고쳐 봅니다",
    "시작하기 전에 아래 줄의 값과 권한부터 받아 두셔야 합니다. 첫날은 설치까지, 둘째 날은 PC에서 작은 픽스처 하나를 화면에 올려 끝까지 돌려 봅니다. 둘째 날 설정의 LLM은 항상 고칠 수 없다고 답하는 가짜라서 종료 코드 2로 끝나는 것이 자연스럽고, 남은 오류는 모두 차단으로 세어집니다. 셋째 날에는 같은 프로젝트를 녹화된 답으로 돌려 빌드가 통과하는 것과 비교합니다." + see("17절"));
  const w = 1.68, g = 0.15, d = [["그림과 설치", ["문서 2~5절, 14절", "`sbmig version`", "`tests/docs` 돌리기", "코드맵에서 `step_intake` 찾기"], "설치가 끝남"], ["PC에서 한 번", ["`pure-java` 압축하기", "`sbmig serve`로 화면 띄우기", "보고서 언어는 `ko`로", "「전체 진행」으로 올리기", "실행 폴더를 순서대로 읽기"], "종료 코드 2가 자연스러움"], ["수정 루프와 KB", ["`agent-doc/` 04번 읽기", "`JAVA21_HOME`과 함께 `scripts/e2e.sh`", "저장된 케이스와 스크립트 열기"], "빌드가 통과함"], ["프레임워크, 조치", ["`agent-doc/` 16번과 11번 읽기", "`fw-upgrade-basic` 픽스처", "`chain.py`에서 조치 따라가기", "끝난 실행 하나 읽기"], "업그레이드를 이해함"], ["변경과 배포", ["`guide_ko.py`의 문장 하나 고치기", "`tests/report` 돌리기", "`deploy/CHECKLIST.md` 읽기", "떠 있는 버전 확인"], "먼저 할 일을 정함"]];
  seg(s, 0.5 + w / 2, 1.32, 9.5 - w / 2, 1.32, { width: 2.5, color: C.accent2 });
  d.forEach(([t, it, out], i) => { const x = 0.5 + i * (w + g); badge(s, x + w / 2 - 0.22, 1.1, i + 1, { d: 0.44, size: 16 });
    para(s, `${i + 1}일차`, x, 1.57, w, 0.22, { size: 10.5, align: "center", color: MUTED, valign: "middle" });
    card(s, x, 1.82, w, 2.1, t, it, { size: 10.5, gap: 3 }); node(s, x, 4.0, w, 0.5, "끝나면", out, i === 4 ? "done" : "build", { titleSize: 10.5 }); });
  box(s, 0.5, 4.6, 9, 0.5, { fill: "FBEAE5" });
  para(s, "**먼저 받아 둘 일곱 가지**   `artifacts.yml`의 실제 값  |  `.env`에 넣을 값  |  클러스터와 이미지 저장소 권한  |\nMaven 저장소 권한과 `settings.xml`  |  관리자 비밀번호  |  KB 위치와 회사 표 내용  |  올리고 배포하는 절차", 0.62, 4.6, 8.78, 0.5, { size: 10.5, valign: "middle" }); }

// ================================================================ 20. 문서 지도
{ const s = content("모르는 것은 코드맵, 주제 문서, 결정 기록 순서로 찾습니다",
    "모르는 것이 있으면 먼저 코드맵에서 함수를 찾고, agent-doc에서 주제를 읽고, 이유가 궁금하면 PLAN.md를 검색하시면 됩니다. INTERFACES.md는 매우 길어서 처음부터 읽기보다 절 이름으로 검색하시고, 뒤에 나오는 절이 앞의 절보다 우선합니다. 오늘 설명은 여기까지이고, 1일차 할 일부터 시작하시면 됩니다." + see("18절"));
  const w = 2.78, g = 0.33, n = [["1. 함수를 찾는다", "`docs/workflow/codemap.html`", "auto"], ["2. 주제를 읽는다", "`agent-doc/`", "auto"], ["3. 이유를 찾는다", "`docs/PLAN.md`", "done"]].map(([t, d, k], i) => node(s, 0.5 + i * (w + g), 1.1, w, 0.62, t, d, k, { titleSize: 13 }));
  right(s, n[0], n[1]); right(s, n[1], n[2]);
  const hd = ["문서", "언제 보나"], o = { rowH: 0.36, size: 10.5, boldFirst: false };
  table(s, [hd, ["`docs/handover/`", "처음 이어받을 때"], ["`agent-doc/`", "진단하거나 기능을 고칠 때"], ["`docs/workflow/`", "코드에서 자리를 찾을 때"], ["`docs/INTERFACES.md`", "계약의 원본을 검색할 때"], ["`docs/PLAN.md`", "왜 이렇게 했는지 찾을 때"], ["`docs/PROGRESS.md`", "현업에 기능을 설명할 때"], ["`docs/notes/`", "그 영역을 고치기 전에"]], 0.5, 1.95, [1.9, 2.5], o);
  table(s, [hd, ["`docs/RUNBOOK.md`", "명령, 설정, 증상별 대응"], ["`docs/FW-UPGRADE.md`\n`docs/FW-CONVERT.md`", "사내 프레임워크 규칙 전체"], ["`docs/migration-agent/`", "이관 설계, 담당자용 발표 자료"], ["`deploy/README.md`\n`deploy/CHECKLIST.md`", "배포할 때"], ["`fixtures/projects/README.md`", "픽스처를 고를 때"], ["`script.md`", "회사 PC에서 실행 폴더 확인"], ["`CLAUDE.md`", "깨면 안 되는 규칙의 목록"]], 5.1, 1.95, [2.1, 2.3], o); }

// pptxgenjs는 글꼴이 섞인 문단에서 문단 속성(a:pPr)을 글 조각마다 다시 쓴다. 문단 맨 앞이 아닌 것은 잘못된 자리라 글머리표가 사라지므로 지운다.
async function dropExtraParagraphProps(file) {
  const zip = await JSZip.loadAsync(fs.readFileSync(file));
  for (const name of Object.keys(zip.files).filter(n => /^ppt\/slides\/slide\d+\.xml$/.test(n))) {
    const xml = await zip.file(name).async("string");
    zip.file(name, xml.replace(/<\/a:r><a:pPr(?:[^>]*\/>|[^>]*>.*?<\/a:pPr>)/gs, "</a:r>"));
  }
  fs.writeFileSync(file, await zip.generateAsync({ type: "nodebuffer", compression: "DEFLATE" }));
}
(async () => { await pres.writeFile({ fileName: OUT }); await dropExtraParagraphProps(OUT); if (applyTheme) await applyTheme(OUT, THEME); console.log("written", OUT); })().catch(e => { console.error(e); process.exit(1); });
