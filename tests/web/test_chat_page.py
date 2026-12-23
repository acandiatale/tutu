"""The chat-style page (`sbmig/web/static/chat.html`, `GET /temp`, contract v2.1z-fe).

The static rules of `index.html` (one offline file, Korean texts, server text only as text) apply to it as well. The part
of its script that builds no element (names, errors, the ZIP reader, steps, result) is cut out and run by node. The code it
shares with `index.html` is compared line for line, so that both pages keep saying the same thing about a run."""
from __future__ import annotations

import base64
import io
import json
import re
import shutil
import struct
import subprocess
import zipfile
from pathlib import Path

import pytest

import sbmig.web

STATIC = Path(sbmig.web.__file__).parent / "static"
PAGE = (STATIC / "chat.html").read_text(encoding="utf-8")
MAIN = (STATIC / "index.html").read_text(encoding="utf-8")
SCRIPT = PAGE.split("<script>", 1)[1].split("</script>", 1)[0]
STYLE = PAGE.split("<style>", 1)[1].split("</style>", 1)[0]
PURE = SCRIPT[SCRIPT.index("  const fmtWhen = "):SCRIPT.index("  // ---------------------------------------------------------------- 화면 조각")]
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _run(tmp_path: Path, js: str, data: object = None) -> object:
    src, script = tmp_path / "data.json", tmp_path / "run.js"
    src.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    script.write_text(PURE + "\nconst data = JSON.parse(require('fs').readFileSync(process.argv[2], 'utf8'));\n"
                      "(async () => { const out = await (async () => {" + js + "})(); process.stdout.write(JSON.stringify(out)); })();\n",
                      encoding="utf-8")
    p = subprocess.run([NODE, str(script), str(src)], capture_output=True, text=True, timeout=90, encoding="utf-8",
                       check=False)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


# ------------------------------------------------------------------------------------------------ static rules
def test_one_self_contained_file():
    assert not re.search(r"""(?:src|href)\s*=\s*["'](?:https?:)?//""", PAGE)
    assert "@import" not in PAGE and "url(http" not in PAGE and "@font-face" not in PAGE and "fonts.g" not in PAGE
    assert "<script src" not in PAGE and 'rel="stylesheet"' not in PAGE
    assert PAGE.count("<script>") == 1 and PAGE.count("<style>") == 1 and '<html lang="ko">' in PAGE
    # the only absolute address is the SVG namespace
    assert set(re.findall(r"https?://[^'\"\s)]+", PAGE)) == {"http://www.w3.org/2000/svg"}


def _tokens(css: str) -> dict[str, str]:
    return dict(re.findall(r"(--[\w-]+):\s*([^;]+);", css))


def _contrast(a: str, b: str) -> float:
    def lum(color: str) -> float:
        parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        return sum(w * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
                   for w, v in zip((0.2126, 0.7152, 0.0722), parts, strict=True))
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_own_look_in_both_themes():
    light, dark = (_tokens(m) for m in re.findall(r":root \{(.*?)\n\s*}", STYLE, re.DOTALL))
    assert "@media (prefers-color-scheme: dark)" in STYLE
    assert set(light) - set(dark) == {"--sans", "--mono"} and set(dark) <= set(light)
    # nothing of the main page's blue, and no colour outside the tokens
    blues = {v.upper() for k, v in _tokens(MAIN).items() if k.startswith("--blue")}
    assert blues and not blues & {c.upper() for c in re.findall(r"#[0-9A-Fa-f]{6}\b", PAGE)}
    rules = re.sub(r":root \{.*?\n\s*}", "", STYLE, flags=re.DOTALL)
    assert not re.search(r"#[0-9A-Fa-f]{3,8}\b|rgba?\(", rules)
    assert set(re.findall(r"var\((--[\w-]+)\)", PAGE)) <= set(light)
    for t in (light, dark):
        pairs = [(fg, bg) for fg in ("--ink", "--muted") for bg in ("--bg", "--side", "--raise", "--soft", "--hover")]
        pairs += [("--accent", bg) for bg in ("--bg", "--side", "--raise")] + [("--on-ink", "--ink"), ("--on-ink", "--ink-hover")]
        pairs += [(s, bg) for s in ("--ok", "--warn", "--bad") for bg in ("--bg", s + "-tint")]
        for fg, bg in pairs:
            assert _contrast(t[fg], t[bg]) >= 4.5, (fg, bg)


def test_focus_motion_and_narrow_screens():
    assert ":focus-visible {" in STYLE and "@media (max-width: 860px)" in STYLE
    assert "@media (prefers-reduced-motion: reduce)" in STYLE


def test_text_never_becomes_html_or_script():
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "DOMParser",
                   "createContextualFragment", "srcdoc", "javascript:", "setAttribute('on", "setAttribute('style"):
        assert banned not in SCRIPT, banned
    assert not re.search(r"<[^>]+\son\w+=", PAGE.split("<script>")[0])


def test_the_page_keeps_nothing_and_names_no_setting():
    assert "localStorage" not in SCRIPT and "document.cookie" not in SCRIPT and "indexedDB" not in SCRIPT
    assert set(re.findall(r"sessionStorage\.\w+\('([^']*)'", SCRIPT)) == {"sbmig-sso-redirect"}
    text = re.sub(r"(?m)^\s*//.*$|\s{2,}//.*$", "", SCRIPT)
    assert "SBMIG_" not in text and "config/" not in text and "out_dir" not in text and "repo_root" not in text


def test_an_expired_session_comes_back_to_this_page():
    assert SCRIPT.count("window.fetch = async") == 1 and "body.sso === true" in SCRIPT
    assert "location.assign('/temp')" in SCRIPT and "location.assign('/')" not in SCRIPT and "< 10000" in SCRIPT


def test_no_text_box_but_the_name():
    markup = PAGE.split("<script>")[0]
    assert re.findall(r"<input[^>]*type=\"(\w+)\"", markup) == ["file"] and "<textarea" not in PAGE
    assert SCRIPT.count("el('input')") == 1 and "'textarea'" not in SCRIPT
    assert 'href="/">기존 화면</a>' in markup and ">새 프로젝트</button>" in markup and ">중단</button>" in markup


def test_calls_are_the_contract_ones():
    calls = set(re.findall(r"(?:fetch|EventSource)\(['`]([^'`$?]+)", SCRIPT))
    assert calls == {"/api/me", "/api/inspect", "/api/runs", "/api/runs/", "/api/remediations/", "/api/configs"}
    assert "llm_provider" not in SCRIPT and "set('stop_after'" not in SCRIPT and "configs=" not in SCRIPT
    assert "headers: { 'Content-Type': 'application/zip' }, body: conv.file" in SCRIPT


def test_shared_code_is_the_code_of_the_main_page():
    names = ["par", "qpos", "buildText", "fwUpgradeOn", "fwConvertOn", "fwChoiceOn", "fwShown", "fwCfgName", "fwServerMode", "noPerson", "registryDown", "refusalKo", "notYours", "convDoneOf", "vetoOf", "describe", "userStop", "isInternalReason", "engineRefusal", "isStopReason", "remTitle", "remShortCls", "remShort", "abortText", "jobActive", "remActive", "remCountChips", "loadRuns", "startRunsPoll",
             "remBuildOnly", "fwName", "fwHead", "fwBody", "skipHead", "skipBody", "upSame", "upVersions", "upAppTarget", "upFix",
             "upEndedBefore", "upEnded", "upText"]
    main = MAIN.split("<script>", 1)[1]

    def source(script: str, name: str) -> str:
        m = re.search(r"\n  function " + name + r"\([^\n]*\n(?:(?!  function |  const |  let ).*\n)*?(?=  \S)", script)
        assert m, name
        return m.group(0).split("\n  // ")[0].strip()

    for name in names:
        assert source(SCRIPT, name) == source(main, name), name
    for const in ("CONV_DONE_TITLE", "UP_DONE_TITLE", "VETO_TITLE", "REM_TITLE", "REM_SHORT", "FW_LABEL_TO", "PROJECT_RE",
                  "PROJECT_EMPTY", "PROJECT_BAD", "NO_PERSON_KO", "REGISTRY_DOWN_KO", "LEGACY_WAITING_NOTE", "fmtMB", "fmtWhen",
                  "REM_KO", "REM_UNCONFIRMED_KO", "FW_REM_ALWAYS", "UP_STATES", "CONVERT_SKIP_REASONS"):
        line = re.search(r"\n(  const " + const + r"\b.*?;)[ \n]", SCRIPT, re.DOTALL).group(1)
        assert line in main, const


def test_labels_are_the_words_of_the_upload_card():
    card = MAIN.split("<main>", 1)[1].split('<label class="drop"', 1)[0]
    for text in ("전체 진행", "취약점 해결", "이관 후 취약점 조치까지 진행합니다", "이미 이관된 프로젝트의 취약점만 조치합니다",
                 "프레임워크 업그레이드", "JDK 21, Jakarta만 적용", "사내 규정으로 전환", "6자리 체인코드가 포함된 레포지토리 이름으로 작성해 주세요.",
                 "Spring Boot 프로젝트로 다시 만들고 사내 부모 pom을 적용한 뒤 빌드 오류를 고칩니다."):
        assert text in card and text in SCRIPT, text


# ------------------------------------------------------------------------------------------------ names and refusals
@needs_node
def test_project_name_from_the_zip_name(tmp_path):
    cases = {"pure-java.zip": "pure-java", "My App (1).ZIP": "My-App-1", "주문관리.zip": "", "주문 A12 시스템.zip": "A12",
             "_x.zip": "", "a" * 29 + "--b.zip": "a" * 29, "app.v1.2.zip": "app-v1-2", "": "", "--.zip": ""}
    assert _run(tmp_path, "return data.map(nameFromZip);", list(cases)) == list(cases.values())


@needs_node
def test_upload_refusals_are_korean_and_never_the_english_text(tmp_path):
    cases = [[413, {"error": "zip too large"}], [507, {"error": "no space on /data/out"}], [400, {"error": "body is not a zip file"}],
             [400, {"error": "x", "message_ko": "이름을 고쳐 주세요."}],
             [400, {"error": "x", "message_ko": "쓸 수 없는 방법입니다.", "field": "framework_mode"}],
             [503, {"code": "registry_unavailable"}], [403, {"code": "no_person"}], [401, {}], [500, None]]
    out = _run(tmp_path, "return data.map(([s, d]) => uploadError(s, d, 512));", cases)
    assert [o["next"] for o in out] == ["file", "retry", "file", "name", "mode", "retry", "retry", "retry", "retry"]
    assert out[0]["text"] == "파일이 업로드 한도(512 MB)를 넘습니다." and out[3]["text"] == "이름을 고쳐 주세요."
    for o in out:
        assert re.search("[가-힣]", o["text"]) and "/data" not in o["text"] and "zip file" not in o["text"]


# ------------------------------------------------------------------------------------------------ the ZIP reader
def _zip(entries, method=zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", method) as z:
        for name, body in entries:
            z.writestr(name, body)
    return buf.getvalue()


def _peek(tmp_path: Path, zips: dict[str, bytes], pre: str = "") -> dict:
    js = (pre + "const out = {}; for (const [k, v] of Object.entries(data)) { const z = await ZipPeek.peek(new Blob([Buffer.from(v, 'base64')]));"
          " out[k] = z && { ...z, poms: z.poms.map((p) => [p.path, p.text.slice(0, 200)]) }; } return out;")
    return _run(tmp_path, js, {k: base64.b64encode(v).decode() for k, v in zips.items()})


def _field(data: bytes, sig: bytes, offset: int, fmt: str, value: int) -> bytes:
    at = data.rindex(sig) + offset
    return data[:at] + struct.pack(fmt, value) + data[at + struct.calcsize(fmt):]


@needs_node
def test_zip_reader_reads_poms_and_jar_names(tmp_path):
    ko = "<name>주문</name>"
    out = _peek(tmp_path, {
        "deflate": _zip([("p/sub/pom.xml", "<sub/>"), ("p/pom.xml", ko), ("p/WEB-INF/lib/x-1.0.jar", "j"), ("p/not-pom.xml", "n")]),
        "stored": _zip([("pom.xml", ko)], zipfile.ZIP_STORED),
        "euckr": _zip([("pom.xml", ko.encode("euc-kr"))]), "utf16": _zip([("pom.xml", ko.encode("utf-16"))]),
        "prefixed": b"#!stub\n" + _zip([("pom.xml", ko)]),
        "undecodable": _zip([("pom.xml", ko), ("b/pom.xml", b"\xff\xfe\xff\xff\x00\xd8"), ("c/pom.xml", b"\x80\x80\xff")])})
    assert out["deflate"] == {"poms": [["p/pom.xml", ko], ["p/sub/pom.xml", "<sub/>"]], "jars": ["p/WEB-INF/lib/x-1.0.jar"], "partial": False}
    for k in ("stored", "euckr", "utf16", "prefixed"):
        assert out[k] and out[k]["poms"] == [["pom.xml", ko]], k
    assert out["undecodable"]["poms"][0] == ["pom.xml", ko] and out["undecodable"]["partial"] is True


@needs_node
def test_a_name_that_cannot_be_read_or_comes_twice_is_a_partial_reading(tmp_path):
    fw = "<fw/>"
    # same length, so the placeholder in both headers can be replaced by bytes that are no text; FF FE is not a BOM here
    bad4, bad5 = (_zip([("pom.xml", "<a/>"), (name + "/pom.xml", fw)]).replace(name.encode(), raw)
                  for name, raw in (("QQQQ", b"\xff\xfe\xff\x81"), ("QQQQQ", b"\xff\xfeA\x00\xff")))
    with pytest.warns(UserWarning):
        twice = _zip([("pom.xml", "<a/>"), ("m/pom.xml", "<b/>"), ("m/pom.xml", fw)])
    slashes = _zip([("m/pom.xml", "<b/>"), ("mXpom.xml", fw)]).replace(b"mXpom.xml", b"m\\pom.xml")
    out = _peek(tmp_path, {"bad4": bad4, "bad5": bad5, "twice": twice, "slashes": slashes,
                           "korean": _zip([("주문/pom.xml", "<a/>")]),
                           "euckr": _zip([("QQQQ/pom.xml", "<a/>")]).replace(b"QQQQ", "주문".encode("euc-kr"))})
    assert {k: v["partial"] for k, v in out.items()} == {"bad4": True, "bad5": True, "twice": True, "slashes": True,
                                                         "korean": False, "euckr": False}
    assert out["euckr"]["poms"] == [["주문/pom.xml", "<a/>"]]


@needs_node
def test_zip_reader_answers_cannot_tell_for_anything_odd(tmp_path):
    good = _zip([("pom.xml", "<a/>" * 50)])
    cen, end, loc = b"PK\x01\x02", b"PK\x05\x06", b"PK\x03\x04"
    out = _peek(tmp_path, {
        "empty": b"", "text": b"not a zip at all, really not", "no pom": _zip([("a.txt", "x")]),
        "cut": good[:-30], "head cut": good[40:], "encrypted": _field(good, cen, 8, "<H", 1), "method": _field(good, cen, 10, "<H", 12),
        "zip64": _field(good, end, 16, "<I", 0xFFFFFFFF), "count": _field(good, end, 10, "<H", 9), "dir size": _field(good, end, 12, "<I", 0x7FFFFFFF),
        "start": _field(good, cen, 42, "<I", 0x7FFFFFF0), "csize": _field(good, cen, 20, "<I", 900_000),
        "name length": _field(good, cen, 28, "<H", 60_000), "local": good.replace(loc, b"PKxx"),
        "garbage body": good.replace(good[37:47], b"\xff" * 10)})
    assert {k: v for k, v in out.items() if v is not None} == {}


@needs_node
def test_zip_reader_does_not_trust_the_written_size(tmp_path):
    # 40 MB of zeros under a header that says 100 bytes: inflating stops at the cap and the entry is left out
    bomb = _field(_zip([("pom.xml", b"\0" * 40_000_000)]), b"PK\x01\x02", 24, "<I", 100)
    both = _zip([("pom.xml", "<ok/>"), ("z/pom.xml", b"\0" * 2_000_000)])
    many = _zip([(f"m{i}/pom.xml", "<a/>") for i in range(230)] + [(f"l/{i}.jar", "") for i in range(5100)])
    out = _peek(tmp_path, {"bomb": bomb, "both": both, "many": many})
    assert out["bomb"] is None
    assert out["both"]["poms"] == [["pom.xml", "<ok/>"]] and out["both"]["partial"] is True
    assert len(out["many"]["poms"]) == 200 and len(out["many"]["jars"]) == 5000 and out["many"]["partial"] is True


@needs_node
def test_without_a_decompressor_the_page_cannot_tell(tmp_path):
    assert _peek(tmp_path, {"a": _zip([("pom.xml", "<a/>")])}, "globalThis.DecompressionStream = undefined; ") == {"a": None}


@needs_node
def test_inspect_reads_only_a_clear_answer(tmp_path):
    js = """
      const zip = { poms: [{ path: 'pom.xml', text: '<a/>' }], jars: ['x.jar'], partial: false }; const out = []; let sent = 0;
      for (const [status, body, partial] of data) {
        globalThis.fetch = async (u, o) => { sent++; if (status === 0) throw new Error('down');
          const b = JSON.parse(await o.body.text()); if (Object.keys(b).join() !== 'poms,jars') throw new Error('body');
          return { status, json: async () => body }; };
        out.push((await inspect(Promise.resolve({ ...zip, partial }))).detected);
      }
      const before = sent; out.push((await inspect(Promise.resolve(null))).detected, sent - before); return out;"""
    ans = lambda d: {"framework": {"detected": d, "name": "Example"}}
    cases = [[200, ans(True), False], [200, ans(False), False], [200, ans(None), False], [200, ans(False), True], [200, ans(True), True],
             [200, {}, False], [200, ans("yes"), False], [400, ans(True), False], [0, None, False]]
    assert _run(tmp_path, js, cases) == [True, False, None, None, True, None, None, None, None, None, 0]


# ------------------------------------------------------------------------------------------------ steps
RAIL = """const play = (flow, evs, st, fw, rem, end) => { const r = newRail(flow);
  for (const [k, d] of evs) { if (k === 'node') railNode(r, d); else railJournal(r, d); }
  if (st) railStatus(r, st); r.ended = !!end; return stepLines(r, fw || '', rem).map((l) => l.state + ':' + l.text); };
"""


def _n(node, **u):
    return ["node", {"node": node, "update": u}]


def _j(event, **k):
    return ["journal", {"event": event, **k}]


START = [_n("intake"), _n("analyze"), _n("plan", phases=["transform", "restructure", "verify"])]


@needs_node
def test_steps_appear_one_by_one(tmp_path):
    out = _run(tmp_path, RAIL + "return [0, 1, 3].map((n) => play('full', data.slice(0, n), { state: 'running' }));", START)
    assert out == [["current:접수 진행 중입니다."], ["done:접수 완료", "current:분석 진행 중입니다."],
                   ["done:접수 완료", "done:분석 완료", "done:계획 완료", "current:레시피 적용 진행 중입니다."]]


@needs_node
def test_a_failed_build_stays_failed_in_both_orders(tmp_path):
    rest = [_n("phase", phase="transform"), _n("phase", phase="restructure")]
    a, b = _j("phase_end", phase="verify", ok=False), _n("phase", phase="verify")
    st = {"state": "finished", "success": False, "exit_code": 2}
    for pair in ([a, b], [b, a]):
        out = _run(tmp_path, RAIL + "return play('full', data[0], data[1]);", [START + rest + pair + [_n("finalize")], st])
        assert out[-2:] == ["failed:빌드 검증 단계가 실패로 끝났습니다.", "done:마무리 완료"]
        ok = _run(tmp_path, RAIL + "return play('full', data[0], data[1]);",
                  [START + rest + pair, {**st, "framework": {"scope": "jdk-jakarta"}, "conversion_complete": True}])
        assert "warn:변환 뒤 빌드는 통과하지 않았습니다." in ok


@needs_node
def test_a_stop_is_said_once_and_a_step_not_run_is_not_done(tmp_path):
    refused = [_n("intake", aborted="no root pom"), _n("remediation", not_started=True), _n("finalize", aborted="no root pom")]
    stopped = START + [_n("finalize", aborted="stopped by user (stop.request)")]
    rem = [_n("intake"), _j("graph_node", node="remediation"), _n("remediation"), _n("finalize")]
    js = RAIL + ("const st = { state: 'finished' }; return [play('full', data[0], st), play('full', data[1], st), "
                 "play('remediation', data[2], st, '', 'AWAITING_CONFIRMATION'), play('remediation', data[2], st, '', 'SUCCEEDED')];")
    out = _run(tmp_path, js, [refused, stopped, rem])
    assert out[0] == ["refused:접수 단계에서 멈췄습니다.", "done:마무리 완료", "skipped:취약점 조치 하지 않음"]
    assert out[1][-1] == "stopped:중단 요청으로 멈췄습니다."
    assert out[2][1] == "warn:취약점 조치: 업로드 확인 대기" and out[3][1] == "done:취약점 조치 완료"


FULL = START + [_n("phase", phase=p) for p in ("transform", "restructure", "verify")] + [_n("finalize")]
SKIP = _j("remediation_skipped", reason="not_ready")
DONE = {"state": "finished", "exit_code": 0, "success": True}


@needs_node
def test_only_a_succeeded_remediation_reads_as_done(tmp_path):
    ran = FULL + [_j("graph_node", node="remediation"), _n("remediation")]
    js = RAIL + """return data[1].map(([own, rem, job]) => { const st = { ...data[2], remediation: own || undefined, remediation_job: job };
      return play('full', data[0], st, '', remNow(st, rem || null), true).pop(); });"""
    s = lambda status, **k: {"status": status, **k}
    tol = {"reasons": ["baseline_build_failed"], "baseline_tolerated": True}
    cases = {"done:취약점 조치 완료": [[s("SUCCEEDED"), None], [s("STOPPED"), s("SUCCEEDED"), {"active": True}]],
             "current:취약점 조치 진행 중입니다.": [[s("STOPPED"), s("RUNNING")], [None, s("STOPPED", resume_job={"active": True})],
                                          [s("STOPPED"), None, {"active": True}]],
             "current:취약점 조치 대기 중입니다.": [[s("STOPPED"), s("QUEUED")]],
             "warn:취약점 조치: 일부만 조치됨": [[s("INCOMPLETE"), None]], "warn:취약점 조치: 중지됨": [[None, s("STOPPED")]],
             "warn:취약점 조치: 미완료": [[None, s("AWAITING_APPROVAL")]], "failed:취약점 조치: 실패": [[s("FAILED"), None]],
             "failed:취약점 조치: 중단됨": [[s("INTERRUPTED"), None]],
             "warn:취약점 조치: 조치함 · 빌드 미확인": [[s("INCOMPLETE", **tol), None], [s("INCOMPLETE", **tol), s("INCOMPLETE", reasons=tol["reasons"])]],
             "warn:취약점 조치: 확인 불가": [[None, None], [s("SOMETHING_NEW"), None], [s("constructor"), None]]}
    flat = [c for v in cases.values() for c in v]
    out = _run(tmp_path, js, [ran, flat, DONE])
    assert out == [k for k, v in cases.items() for _ in v]
    # the step is over but the run's last status has not come yet: still going, never done. While the answer is read: no line
    out = _run(tmp_path, RAIL + "return [play('full', data[0], { state: 'running' }, '', ''), play('full', data[0], data[1], '', null)];", [ran, DONE])
    assert out[0][-1] == "current:취약점 조치 진행 중입니다." and out[1][-1] == "done:마무리 완료"


@needs_node
def test_a_remediation_that_never_started_is_not_done_in_any_order(tmp_path):
    begin, st = _j("graph_node", node="remediation"), {**DONE, "remediation": {"status": "skipped", "reason": "not_ready"}}
    live = _n("remediation", remediation={"status": "skipped", "reason": "not_ready"})
    orders = [[begin, SKIP, _n("remediation")], [live, begin, SKIP], [begin, live], [begin, _n("remediation")]]
    out = _run(tmp_path, RAIL + "return data[0].map((e) => play('full', e, data[1], '', remNow(data[1], null), true));", [[FULL + o for o in orders], st])
    for lines in out:
        assert lines[-1] == "skipped:취약점 조치 하지 않음" and sum("취약점" in x for x in lines) == 1
    cards = _run(tmp_path, "return data.map(([s, m]) => resultOf({ run_id: 'r', flow: 'full', files: ['result.zip'], ...s }, null, m).notes);",
                 [[st, None], [DONE, {"notRun": True}], [DONE, {"notRun": False}], [{**st, "exit_code": 3, "success": False}, {"notRun": True}]])
    assert cards == [["이번 실행에서는 취약점 조치를 시작하지 않았습니다."]] * 2 + [[], []]
    # a remediation-only run that could not start ends as a refusal, not as a skipped step
    out = _run(tmp_path, RAIL + "return play('remediation', data, { state: 'finished', exit_code: 3 }, '', '', true);",
               [_n("intake"), begin, SKIP, _n("remediation", aborted="remediation not ready"), _n("finalize")])
    assert out[1] == "refused:취약점 조치 단계에서 멈췄습니다."


@needs_node
def test_a_step_that_was_going_when_the_run_ended_is_cut(tmp_path):
    js = RAIL + "return data[1].map(([st, end]) => play('full', data[0], st, '', '', end));"
    fin, gone = {"state": "finished", "exit_code": 137}, {"state": "unknown"}
    out = _run(tmp_path, js, [START[:1], [[{"state": "running"}, False], [fin, False], [fin, True], [gone, True],
                                          [{"state": "missing"}, True], [{**gone, "stop_requested": True}, True]]])
    cut = ["done:접수 완료", "stopped:분석 단계에서 끊겼습니다."]
    # until the server has sent everything the step is only left out: a good run being replayed must not flash as cut
    assert out == [["done:접수 완료", "current:분석 진행 중입니다."], ["done:접수 완료"], cut, cut, cut,
                   ["done:접수 완료", "stopped:중단 요청으로 멈췄습니다."]]
    # the page was opened after the kill, so it never saw a step going: with nothing recorded it is the first step
    js = RAIL + """return data.map((e) => { const r = newRail('full'); railStatus(r, { state: 'unknown' });
      for (const [k, d] of e) { if (k === 'node') railNode(r, d); else railJournal(r, d); } r.ended = true; return stepLines(r, '', ''); });"""
    assert [[f"{s['state']}:{s['text']}" for s in x] for x in _run(tmp_path, js, [[], START[:1]])] == [["stopped:접수 단계에서 끊겼습니다."], cut]
    out = _run(tmp_path, "return data.map((m) => resultOf({ run_id: 'r', state: 'unknown' }, null, m).why);", [{"restarted": True}, {"restarted": False}])
    assert out[0] == "서버가 다시 시작되어 실행이 끊겼습니다. 프로젝트를 다시 올려 주세요." and "다시 올려" not in out[1]


@needs_node
def test_job_mode_and_the_pod_note(tmp_path):
    js = """const r = newRail('full'); railStatus(r, { state: 'running', mode: 'k8s-job', job: { pending: { hint_ko: '자리를 기다립니다.' } } });
      const a = [r.note, stepLines(r, '')[0].text]; railNode(r, { node: 'job', update: { state: 'running' } });
      const b = [r.note, stepLines(r, '').map((l) => l.state)]; railNode(r, { node: 'job', update: { state: 'failed', message: '/srv/x' } });
      return [a, b, stepLines(r, '').map((l) => l.text)];"""
    out = _run(tmp_path, js)
    assert out[0] == ["자리를 기다립니다.", "실행 환경 준비 진행 중입니다."] and out[1] == ["", ["done", "current"]]
    assert out[2] == ["실행 환경 준비 단계가 실패로 끝났습니다."]


# ------------------------------------------------------------------------------------------------ framework line, result
@needs_node
def test_framework_line_once_at_its_step(tmp_path):
    fw = {"name": "Example Framework", "scope": "jdk-jakarta"}
    st = {"state": "running", "flow": "full", "framework": fw, "upgrade": {"state": "planned"}}
    js = RAIL + "const t = fwLine(data[1], '', ''); return [t, play('full', data[0], data[1], t)];"
    text, lines = _run(tmp_path, js, [[_j("framework_upgrade_planned"), _n("intake"), _j("framework_project", scope="jdk-jakarta"), _n("analyze")], st])
    assert text == "Example Framework 프로젝트로 확인되어 '프레임워크 업그레이드' 방법으로 진행합니다."
    assert lines[:3] == ["done:접수 완료", "fw:" + text, "done:분석 완료"] and sum(x.startswith("fw:") for x in lines) == 1
    out = _run(tmp_path, "return data.map(([s, c]) => fwLine(s, c, 'Example'));", [
        [st, "upgrade"], [{"state": "running", "framework_mode": "upgrade"}, ""], [{**st, "upgrade": {"state": "skipped"}}, "upgrade"],
        [{"state": "finished", "conversion": {}}, ""], [{**st, "flow": "remediation"}, ""]])
    assert out == ["", "", "선택한 방법을 적용할 수 없는 프로젝트라 'JDK 21, Jakarta만 적용' 방법으로 진행합니다.",
                   "Example 프로젝트로 확인되어 '사내 규정으로 전환' 방법으로 진행했습니다.", ""]
    names = _run(tmp_path, "return data.map(fwFull);", ["Example", "Example Framework", "가나 프레임워크", "", None])
    assert names == ["Example 프레임워크", "Example Framework", "가나 프레임워크", "사내 프레임워크", "사내 프레임워크"]


@needs_node
def test_the_framework_line_says_what_really_happened(tmp_path):
    fw = {"name": "Example Framework", "scope": "jdk-jakarta"}
    end = {"state": "finished", "flow": "full", "exit_code": 3, "success": False, "framework": fw}
    up = lambda state, **k: {**end, "upgrade": {"state": state, "ended": "aborted", **k}}
    keep = "Example 프레임워크는 올리지 않았습니다."
    cases = [
        (up("unavailable"), "Example 프레임워크 업그레이드를 진행할 수 없어 실행을 멈췄습니다. 이유는 보고서에 있습니다."),
        # the full reason is on the card, so the line has only the head
        ({**up("failed"), "abort_reason_ko": "버전을 찾지 못했습니다."}, "Example 프레임워크를 올리지 못해 실행을 멈췄습니다."),
        (up("not_applied"), keep + " 업그레이드 단계 전에 실행이 멈췄습니다. 멈춘 이유는 보고서에 있습니다. 프레임워크 버전은 그대로입니다."),
        (up("not_applied", ended="user_stop"), keep + " 업그레이드 단계 전에 실행을 중단했습니다. 프레임워크 버전은 그대로입니다."),
        ({**up("planned", ended="interrupted"), "state": "unknown"}, keep + " 업그레이드 단계 전에 실행이 끊겼습니다. 결과 보고서가 없습니다. 프레임워크 버전은 그대로입니다."),
        (up("skipped", reason="nothing to upgrade", converted=True), keep + " 이미 Spring Boot를 지원하는 버전이고 Spring Boot 방식이라 올릴 것이 없었습니다. JDK 21, Jakarta만 적용했습니다."),
        (end, "Example 프레임워크는 JDK 21, Jakarta만 적용합니다."),
        ({**end, "conversion_skipped": {"reason": "nothing to carry", "chosen": True}}, "사내 규정으로 전환을 선택했지만 전환하지 않았습니다."),
        ({**end, "exit_code": 0, "success": True, "conversion_skipped": {"reason": "nothing to carry", "chosen": True}},
         "사내 규정으로 전환을 선택했지만 전환하지 않았습니다. 이 프로젝트에는 옮길 자바 소스와 화면 파일이 없어 전환하지 않았습니다. 올린 그대로 두고 JDK 21, Jakarta만 적용하는 방법으로 진행했습니다.")]
    js = "return data.map(([s]) => ['', 'upgrade', 'reduced', 'convert'].map((c) => fwLine(s, c, 'Example')));"
    for (_, want), got in zip(cases, _run(tmp_path, js, [[s] for s, _ in cases]), strict=True):
        assert got == [want] * 4, want
    good = {**end, "exit_code": 0, "success": True}
    did = lambda way: f"Example Framework 프로젝트로 확인되어 '{way}' 방법으로 진행했습니다."
    done = [({**good, "upgrade": {"state": "upgraded"}}, "upgrade", did("프레임워크 업그레이드")), (good, "reduced", did("JDK 21, Jakarta만 적용")),
            ({**end, "exit_code": 2, "conversion_complete": True}, "reduced", did("JDK 21, Jakarta만 적용"))]
    assert _run(tmp_path, "return data.map(([s, c]) => [fwLine(s, '', ''), fwLine(s, c, '')]);", [list(d[:2]) for d in done]) == [[d[2], ""] for d in done]
    # nothing in the past tense while the run goes on, and nothing about a run the server no longer has
    live = _run(tmp_path, "return data.map((s) => ['', 'upgrade', 'convert'].map((c) => fwLine({ ...s, state: 'running' }, c, '')));", [s for s, _ in cases])
    assert not re.search("(했|았|었|췄)습니다", json.dumps(live, ensure_ascii=False))
    assert _run(tmp_path, "return fwLine(data, '', '');", {**up("planned"), "state": "missing"}) == ""


@needs_node
def test_result_says_the_reason_once_and_hides_raw_errors(tmp_path):
    base = {"run_id": "a b", "state": "finished", "flow": "full"}
    cases = [[{**base, "exit_code": 3, "abort_reason": "no root pom", "abort_reason_ko": "최상위 pom이 없습니다.", "files": ["report.md"]}, None],
             [{**base, "exit_code": 3, "error": "KeyError: /srv/out"}, None], [{**base, "exit_code": 137, "error": "OOM at /srv/out"}, None],
             [{**base, "exit_code": 3, "user_stop": True}, None],
             [{**base, "exit_code": 2, "success": False, "open": 3, "resolved": 1, "files": ["result.zip"]}, None],
             [{**base, "flow": "remediation", "exit_code": 3, "remediation": {"status": "skipped", "missing": ["SBMIG_X"]}}, None],
             [{**base, "state": "unknown"}, None]]
    out = _run(tmp_path, "return data.map(([s, r]) => resultOf(s, r));", cases)
    assert (out[0]["title"], out[0]["why"], out[0]["notes"]) == ("처리할 수 없습니다", "최상위 pom이 없습니다.", [])
    assert [x["text"] for x in out[0]["links"]] == ["보고서 보기", "자세히 보기"] and out[0]["links"][0]["href"] == "/#a%20b"
    assert out[1]["title"] == "실행 중 오류가 났습니다" and out[2]["title"] == "끝났습니다. 종료 코드 137"
    assert out[3]["title"] == "중단되었습니다" and out[4]["title"] == "빌드가 끝까지 가지 못했습니다. 남은 오류 3건"
    assert out[4]["chips"] == [["ok", "해결 1건"]]                     # the count in the title is not repeated
    assert out[4]["links"][0]["href"] == "/api/runs/a%20b/files/result.zip?download=1"
    raw = json.dumps(out, ensure_ascii=False)
    assert "/srv" not in raw and "SBMIG_" not in raw and "KeyError" not in raw and "unknown" not in raw


@needs_node
def test_result_of_a_remediation(tmp_path):
    st = {"run_id": "r1", "state": "finished", "flow": "remediation", "exit_code": 2, "success": False, "files": ["report.md"]}
    rem = {"status": "AWAITING_CONFIRMATION", "counts": {"baseline_libraries": 5}, "files": ["result.zip"],
           "delivery": {"build_ok": False}}
    solo, chained = _run(tmp_path, "return data.map(([s, r]) => resultOf(s, r));", [[st, rem], [
        {**st, "flow": "full", "success": True, "exit_code": 0, "files": ["result.zip"]}, {**rem, "status": "SUCCEEDED", "delivery": {}}]])
    assert solo["title"] == "확인이 필요합니다" and solo["notes"] == ["취약점 조치를 이어서 진행하려면 자세히 보기를 눌러 주세요."]
    assert solo["links"][0] == {"text": "결과 내려받기 (빌드 실패본)", "href": "/api/remediations/r1/files/result.zip", "download": True}
    assert chained["title"] == "빌드에 성공했습니다" and ["ok", "취약점 조치 완료"] in chained["chips"]
    assert [x["text"] for x in chained["links"]] == ["결과 내려받기", "취약점 조치 결과 내려받기", "자세히 보기"]
