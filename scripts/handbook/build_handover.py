#!/usr/bin/env python3
"""인수인계 문서 HANDOVER.md를 한 파일짜리 HTML 페이지로 만드는 스크립트.

Reads docs/handover/HANDOVER.md (a small markdown subset) and writes docs/handover/handover.html: one offline file, no
CDN, no web font, same palette as docs/workflow/codemap.html. Anything outside the subset stops the build with the line
number, so the page never shows half-read markdown. The output holds no time stamp: same input, same bytes.

    python scripts/handbook/build_handover.py                          write the page
    python scripts/handbook/build_handover.py --check                  exit 1 when the page is not current
    python scripts/handbook/build_handover.py --src a.md --out a.html  another document
"""
from __future__ import annotations

import argparse
import html
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = "docs/handover/HANDOVER.md"
OUT = "docs/handover/handover.html"
COMPANIONS = [("HANDOVER.md", "원문 (Markdown)"), ("handover.pptx", "발표 자료 (PPT)"), ("../workflow/codemap.html", "코드맵")]
CODE_LANGS = ("powershell", "bash", "text", "yaml", "python")
CALLOUTS = {"주의": "warn", "참고": "note", "먼저": "first"}

FENCE = re.compile(r"^```(.*)$")
ITEM = re.compile(r"^( *)(-|\d+\.)( +)(\S.*)$")
SECTION = re.compile(r"^## (\d+)\. (\S.*)$")
CALLOUT = re.compile(r"^\*\*(주의|참고|먼저)\*\*\s*[:.]?\s*")
LINK = re.compile(r"\[((?:`[^`]*`|[^\[\]`])+)\]\(([^()\s]+)\)")
DELIMITER = re.compile(r"^:?-+:?$")
# 항목이나 문단 첫머리에 오면 다른 블록이 되는 글자
BLOCK_START = re.compile(r"^(?:#{1,6}(?:\s|$)|>|```|~~~|\||[-*+]\s|\d+[.)]\s|\[[ xX]\]\s)")
# 지원하지 않는 인라인 문법. 코드 표기 밖의 글에서만 찾는다
UNSUPPORTED = [
    (re.compile(r"<(?=[A-Za-z/!?])"), "raw HTML (put it in backticks)"),
    (re.compile(r"!\["), "image"),
    (re.compile(r"\[\^"), "footnote"),
    (re.compile(r"\]\s?[\[(]"), "link that is not [text](relative/link)"),
    (re.compile(r"\w+://"), "bare URL (put it in backticks)"),
    (re.compile(r"~~"), "strikethrough"),
    (re.compile(r"\*"), "single * (only **bold** is supported)"),
    (re.compile(r"(?<!\w)_(?=\S)[^_\n]*(?<=\S)_(?!\w)"), "_emphasis_"),
    (re.compile(r"\\[!-/:-@\[-`{-~]"), "backslash escape"),
    (re.compile(r"&#?\w+;"), "HTML entity"),
]


class HandoverError(ValueError):
    """지원하지 않는 문법을 만나면 줄 번호와 함께 던지는 예외."""

    def __init__(self, line: int, message: str) -> None:
        super().__init__(f"line {line}: {message}")
        self.line = line


def esc(text: str) -> str:
    """HTML에 그대로 넣어도 되게 글자를 바꾼다."""
    return html.escape(text, quote=True)


def _is_punct(ch: str) -> bool:
    return bool(ch) and unicodedata.category(ch)[0] in "PS"


def slug(text: str) -> str:
    """제목의 앵커 이름을 만든다. git 화면과 같은 규칙이라 문서 안 링크가 두 곳에서 모두 동작한다."""
    text = LINK.sub(r"\1", text).replace("`", "").replace("**", "")
    return re.sub(r"[^\w\- ]", "", text.strip().lower()).replace(" ", "-")


class Page:
    """마크다운을 읽어 HTML 조각과 목차를 만드는 클래스. 문서 하나에 하나씩 쓴다."""

    def __init__(self, text: str) -> None:
        self.lines = [ln.rstrip("\r") for ln in text.split("\n")]
        self.title = ""
        self.lead = ""
        self.sections: list[dict] = []
        self.ids: set[str] = set()
        self.anchors: list[tuple[int, str]] = []
        self._read()

    # ---- 인라인

    def inline(self, text: str, line: int, links: bool = True, bold: bool = True) -> str:
        """글 한 덩어리의 코드, 굵게, 링크를 HTML로 바꾼다. ``line``은 글이 시작하는 줄이다."""
        out: list[str] = []
        pos = start = 0

        def at(i: int) -> int:
            return line + text.count("\n", 0, i)

        def flush(end: int) -> None:
            plain = text[start:end]
            for rx, what in UNSUPPORTED:
                m = rx.search(plain)
                if m:
                    raise HandoverError(at(start + m.start()), f"unsupported markdown: {what}")
            out.append(esc(plain))

        while pos < len(text):
            if text[pos] == "`":
                flush(pos)
                end = text.find("`", pos + 1)
                if end <= pos + 1:
                    raise HandoverError(at(pos), "inline code is empty, doubled or not closed")
                out.append(f"<code>{esc(text[pos + 1:end])}</code>")
                pos = start = end + 1
            elif text.startswith("**", pos) and bold:
                flush(pos)
                end = self._bold_end(text, pos + 2)
                if end < 0:
                    raise HandoverError(at(pos), "bold is empty or not closed")
                self._bold_shows(text, pos, end, at(pos))
                out.append(f"<strong>{self.inline(text[pos + 2:end], at(pos), links, bold=False)}</strong>")
                pos = start = end + 2
            elif text[pos] == "[" and links and text[max(pos - 1, 0):pos] != "!" and (m := LINK.match(text, pos)):
                flush(pos)
                out.append(f'<a href="{esc(self._target(m.group(2), at(pos)))}">'
                           f'{self.inline(m.group(1), at(pos), links=False, bold=bold)}</a>')
                pos = start = m.end()
            else:
                pos += 1
        flush(pos)
        return "".join(out)

    @staticmethod
    def _bold_end(text: str, pos: int) -> int:
        first = pos
        while pos < len(text):
            if text[pos] == "`":
                pos = text.find("`", pos + 1)
                if pos < 0:
                    return -1
            elif text.startswith("**", pos):
                return pos if pos > first else -1
            pos += 1
        return -1

    @staticmethod
    def _bold_shows(text: str, start: int, end: int, line: int) -> None:
        # git 화면은 "**이름(값)**은"처럼 기호 뒤에서 닫고 글자를 붙이면 별표를 그대로 보여 준다
        before, first = text[start - 1:start], text[start + 2]
        last, after = text[end - 1], text[end + 2:end + 3]
        opens = not first.isspace() and (not _is_punct(first) or not before or before.isspace() or _is_punct(before))
        closes = not last.isspace() and (not _is_punct(last) or not after or after.isspace() or _is_punct(after))
        if not opens or not closes:
            raise HandoverError(line, "a git page shows this bold as plain ** (a space inside it, or a letter touching "
                                      "** next to a symbol): move the ** or reword")

    def _target(self, target: str, line: int) -> str:
        if target.startswith("#"):
            self.anchors.append((line, target[1:]))
        elif re.match(r"^[A-Za-z][\w+.-]*:|^/|.*\\", target):
            raise HandoverError(line, f"a link must be relative: {target}")
        return target

    # ---- 블록

    def _read(self) -> None:
        i, n = 0, len(self.lines)
        while i < n and not self.lines[i].strip():
            i += 1
        if i == n or not re.match(r"^# \S", self.lines[i]):
            raise HandoverError(min(i, n - 1) + 1, "the document must start with one '# ' title")
        self.title = self.lines[i][2:].strip()
        self.inline(self.title, i + 1)
        i += 1
        intro: list[str] = []
        out = intro
        while i < n:
            line, no = self.lines[i], i + 1
            if not line.strip():
                i += 1
            elif re.match(r"^#{1,6}(\s|$)", line):
                out = self._heading(line, no)
                i += 1
            else:
                block, i = self._block(i, lead=out is intro and not intro)
                out.append(block)
        self.lead = "\n".join(intro)
        for no, anchor in self.anchors:
            if anchor not in self.ids:
                raise HandoverError(no, f"no heading has the anchor #{anchor}")

    def _heading(self, line: str, no: int) -> list[str]:
        """제목 줄을 처리하고, 그 아래 내용을 담을 목록을 반환한다."""
        m = SECTION.match(line)
        if m:
            if int(m.group(1)) != len(self.sections) + 1:
                raise HandoverError(no, f"section number {m.group(1)}: expected {len(self.sections) + 1}")
            self.sections.append({"no": m.group(1), "title": m.group(2).strip(), "id": self._id(line[3:]), "line": no,
                                  "html": self.inline(m.group(2).strip(), no), "body": []})
            return self.sections[-1]["body"]
        if re.match(r"^### \S", line) and self.sections:
            body = self.sections[-1]["body"]
            body.append(f'<h3 id="{esc(self._id(line[4:]))}">{self.inline(line[4:].strip(), no)}</h3>')
            return body
        raise HandoverError(no, "unsupported heading (one '# ' title, then '## N. title' and '### title' under it)")

    def _id(self, title: str) -> str:
        base = name = slug(title)
        k = 0
        while name in self.ids:
            k += 1
            name = f"{base}-{k}"
        self.ids.add(name)
        return name

    def _block(self, i: int, lead: bool = False, quoted: bool = False) -> tuple[str, int]:
        """``i``번째 줄에서 시작하는 블록 하나를 읽어 HTML과 다음 줄 위치를 반환한다."""
        line, no = self.lines[i], i + 1
        if ITEM.match(line):
            return self._list(i)
        if line[0].isspace():
            raise HandoverError(no, "unsupported indented text (indented code, or a second paragraph in a list item)")
        if line.startswith((">", "```", "|", "#")) and quoted:
            raise HandoverError(no, "a callout holds paragraphs and lists only")
        if line.startswith("```"):
            return self._fence(i)
        if line.startswith("|"):
            return self._table(i)
        if line.startswith(">"):
            return self._quote(i, lead)
        return self._paragraph(i)

    def _paragraph(self, i: int) -> tuple[str, int]:
        no, got = i + 1, []
        while i < len(self.lines) and self.lines[i].strip():
            line = self.lines[i]
            if re.match(r"^\s*([-=*_])(\s*\1)+\s*$", line):
                raise HandoverError(i + 1, "unsupported horizontal rule or underlined heading")
            if got and re.match(r"^(#{1,6}\s|>|```|\||- |1\. )", line):
                break
            if BLOCK_START.match(line) or line.startswith("~~~"):
                raise HandoverError(i + 1, "unsupported block start (use '- ' or '1. ' lists, with a blank line before)")
            got.append(self._text(line, i + 1))
            i += 1
        return f"<p>{self.inline(chr(10).join(got), no)}</p>", i

    @staticmethod
    def _text(line: str, no: int) -> str:
        if line.endswith("  "):
            raise HandoverError(no, "unsupported hard line break (two spaces at the line end)")
        return line.strip()

    def _fence(self, i: int) -> tuple[str, int]:
        no, info, body = i + 1, FENCE.match(self.lines[i]).group(1).strip(), []
        if info != "flow" and info not in CODE_LANGS:
            raise HandoverError(no, f"unknown fence info string {info!r} (known: flow, {', '.join(CODE_LANGS)})")
        i += 1
        while i < len(self.lines) and self.lines[i].rstrip() != "```":
            body.append(self.lines[i])
            i += 1
        if i == len(self.lines):
            raise HandoverError(no, "code block is not closed")
        if info == "flow":
            return self._flow(body, no), i + 1
        code = "\n".join(body)
        return f'<div class="code"><span class="lang">{info}</span><pre>{esc(code)}</pre></div>', i + 1

    @staticmethod
    def _flow(body: list[str], fence_line: int) -> str:
        """flow 블록을 번호가 붙은 단계 그림으로 만든다. 코드 위치가 여러 개면 쉼표로 나눠 하나씩 보여 준다."""
        steps = []
        for k, line in enumerate(body, fence_line + 1):
            if not line.strip():
                continue
            fields = [f.strip().replace("`", "") for f in line.strip().split(" | ")]
            if len(fields) not in (2, 3) or not all(fields) or any("|" in f for f in fields):
                raise HandoverError(k, "a flow line needs 2 or 3 fields: 이름 | 하는 일 | 코드 위치")
            chips = "".join(f'<code class="chip">{esc(c)}</code>' for c in re.split(r",\s+", fields[2]) if c) \
                if len(fields) == 3 else ""
            where = f'<span class="where">{chips}</span>' if chips else ""
            steps.append(f'<li><div class="step"><div class="top"><span class="name">{esc(fields[0])}</span>{where}</div>'
                         f'<div class="what">{esc(fields[1])}</div></div></li>')
        if not steps:
            raise HandoverError(fence_line, "flow block has no step")
        return '<ol class="flow">' + "\n".join(steps) + "</ol>"

    def _table(self, i: int) -> tuple[str, int]:
        first = i
        rows: list[list[str]] = []
        while i < len(self.lines) and self.lines[i].strip():
            line = self.lines[i].strip()
            if not line.startswith("|") or not line.endswith("|") or len(line) < 2:
                raise HandoverError(i + 1, "a table row must start and end with | (leave a blank line after the table)")
            if "\\|" in line:
                raise HandoverError(i + 1, "a table cell cannot hold |")
            rows.append([c.strip() for c in line[1:-1].split("|")])
            if len(rows[-1]) != len(rows[0]):
                raise HandoverError(i + 1, f"table row has {len(rows[-1])} cells, the header has {len(rows[0])}")
            i += 1
        if len(rows) < 2 or not all(DELIMITER.match(c) for c in rows[1]):
            raise HandoverError(first + 1, "table needs a |---| line under its header")
        align = [' class="c"' if c[0] == c[-1] == ":" else ' class="r"' if c[-1] == ":" else "" for c in rows[1]]

        def row(cells: list[str], tag: str, no: int) -> str:
            return "<tr>" + "".join(f"<{tag}{a}>{self.inline(c, no)}</{tag}>" for c, a in zip(cells, align)) + "</tr>"

        body = "\n".join(row(r, "td", first + 3 + k) for k, r in enumerate(rows[2:]))
        return (f'<div class="tw" tabindex="0"><table><thead>{row(rows[0], "th", first + 1)}</thead>'
                f"<tbody>\n{body}\n</tbody></table></div>"), i

    def _quote(self, i: int, lead: bool) -> tuple[str, int]:
        """인용 블록을 읽는다. 제목 바로 아래면 소개 글이고, 그 밖에는 주의, 참고, 먼저 상자여야 한다."""
        first, inner = i, []
        while i < len(self.lines) and self.lines[i].strip():
            if not self.lines[i].startswith(">"):
                raise HandoverError(i + 1, "leave a blank line after a blockquote")
            inner.append(re.sub(r"^> ?", "", self.lines[i]))
            i += 1
        m = CALLOUT.match(inner[0])
        if not m and not lead:
            raise HandoverError(first + 1, "a blockquote must start with **주의**, **참고** or **먼저**")
        if m:
            inner[0] = inner[0][m.end():]
        # 인용 표시만 벗긴 줄을 같은 자리에 놓고 읽어야 오류의 줄 번호가 맞는다
        saved, self.lines = self.lines, [""] * first + inner
        try:
            parts, k = [], first
            while k < len(self.lines):
                if not self.lines[k].strip():
                    k += 1
                    continue
                block, k = self._block(k, quoted=True)
                parts.append(block)
        finally:
            self.lines = saved
        if not parts:
            raise HandoverError(first + 1, "empty blockquote")
        if not m:
            return "\n".join(parts), i
        return (f'<aside class="callout {CALLOUTS[m.group(1)]}"><b class="kind">{m.group(1)}</b>'
                f'<div>{"".join(parts)}</div></aside>'), i

    def _list(self, i: int) -> tuple[str, int]:
        """목록 하나를 두 단계까지 읽는다. 항목 사이의 빈 줄은 같은 목록으로 본다."""
        top = ITEM.match(self.lines[i])
        if top.group(1):
            raise HandoverError(i + 1, "a list starts at the left edge")
        items: list[dict] = []
        blank = False
        while i < len(self.lines):
            line, no = self.lines[i], i + 1
            if not line.strip():
                blank = True
                i += 1
                continue
            m = ITEM.match(line)
            if not m:
                if not line[0].isspace():
                    if blank or BLOCK_START.match(line):
                        break
                elif blank:
                    raise HandoverError(no, "unsupported second paragraph in a list item")
                text = self._text(line, no)
                if BLOCK_START.match(text):
                    raise HandoverError(no, "unsupported block inside a list item")
                last = items[-1]["sub"][-1] if items[-1]["sub"] else items[-1]
                last["text"] += "\n" + text
                i += 1
                continue
            indent, marker = len(m.group(1)), m.group(2)
            if BLOCK_START.match(m.group(4)):
                raise HandoverError(no, "unsupported block inside a list item")
            item = {"line": no, "marker": marker, "indent": indent, "text": self._text(m.group(4) + line[m.end():], no),
                    "inner": indent + len(marker) + len(m.group(3)), "sub": []}
            if indent == 0:
                if (marker == "-") != (top.group(2) == "-"):
                    break
                items.append(item)
            else:
                parent = items[-1]
                if indent < parent["inner"]:
                    raise HandoverError(no, f"nested list item needs {parent['inner']} spaces under '{parent['marker']}'")
                if parent["sub"] and indent != parent["sub"][0]["indent"]:
                    raise HandoverError(no, "a list has at most two levels, each with one indent")
                if parent["sub"] and (marker == "-") != (parent["sub"][0]["marker"] == "-"):
                    raise HandoverError(no, "bullets and numbers mixed in one nested list")
                parent["sub"].append(item)
            blank = False
            i += 1
        return self._items(items), i

    def _items(self, items: list[dict]) -> str:
        number = items[0]["marker"]
        tag = "ul" if number == "-" else "ol"
        start = "" if number in ("-", "1.") else f' start="{int(number[:-1])}"'
        body = "\n".join(f'<li>{self.inline(it["text"], it["line"])}{self._items(it["sub"]) if it["sub"] else ""}</li>'
                         for it in items)
        return f"<{tag}{start}>{body}</{tag}>"


CSS = """
:root{color-scheme:light dark;--bad:#b42318;--badbg:#fdecea;--ok:#15803d;--okbg:#e8f6ee;--bg:#f6f6f3;--card:#fff;--ink:#1c1f23;--dim:#5f6770;
--line:#dcdcd6;--acc:#0f766e;--accbg:#e3f2ef;--mk:#ffd75e;--mono:"D2Coding",Consolas,"SFMono-Regular",Menlo,"Malgun Gothic","Apple SD Gothic Neo",monospace}
@media screen and (prefers-color-scheme:dark){:root{--bad:#f97066;--badbg:#3b1a17;--ok:#4ade80;--okbg:#14301f;--bg:#14161a;--card:#1c1f24;
--ink:#e6e8ea;--dim:#9aa3ad;--line:#30353c;--acc:#5eead4;--accbg:#12332f;--mk:#8a6d00}}
*{box-sizing:border-box}[hidden]{display:none!important}
html{scroll-behavior:smooth;scroll-padding-top:calc(var(--hh,57px) + 14px)}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.7 "Pretendard","Malgun Gothic","Apple SD Gothic Neo",system-ui,sans-serif;
word-break:keep-all;overflow-wrap:break-word}
a{color:var(--acc);text-underline-offset:3px}code,pre{font-family:var(--mono)}
code{font-size:.9em;background:var(--accbg);border-radius:3px;padding:0 3px;overflow-wrap:anywhere}a code{text-decoration:inherit}
:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
header{position:sticky;top:0;z-index:5;background:var(--card);border-bottom:1px solid var(--line);padding:10px 20px;
display:flex;gap:8px 12px;align-items:center;flex-wrap:wrap}
header h1{font-size:17px;line-height:1.4;margin:0 12px 0 0}header input{flex:1;min-width:200px;max-width:420px;padding:6px 10px;
border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--ink);font:inherit}
#ho-qs{color:var(--dim);font-size:13px;min-width:110px}mark{background:var(--mk);color:inherit;border-radius:2px}mark.cur{outline:2px solid var(--acc)}
.towarn{margin-left:auto;padding:5px 12px;border:1px solid var(--bad);border-radius:6px;background:var(--badbg);color:var(--bad);font-weight:600;text-decoration:none}
.towarn:hover{text-decoration:underline}
.wrap{display:grid;grid-template-columns:250px minmax(0,1000px);gap:32px;max-width:1322px;margin:0 auto;padding:20px}
nav{position:sticky;top:calc(var(--hh,57px) + 16px);align-self:start;max-height:calc(100vh - var(--hh,57px) - 32px);overflow:auto;font-size:13.5px}
nav b{display:block;margin:0 0 6px}nav a{display:grid;grid-template-columns:22px minmax(0,1fr);padding:3px 6px 3px 8px;color:var(--dim);text-decoration:none;border-left:2px solid var(--line)}
nav a:hover{color:var(--acc);border-color:var(--acc)}nav a.warn{color:var(--bad)}
nav a.on{color:var(--acc);border-color:var(--acc);background:var(--accbg);font-weight:600}
.intro{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px 20px;margin:0 0 8px}
.intro p{margin:0 0 10px}.also{display:flex;flex-wrap:wrap;gap:4px 18px;font-size:14px}.also span{color:var(--dim)}
.nores{margin:30px 0;color:var(--dim)}
.sec{padding:0}h2{font-size:21px;line-height:1.4;margin:32px 0 12px;padding-top:12px;border-top:2px solid var(--ink)}
h3{font-size:16.5px;line-height:1.45;margin:26px 0 8px}p{margin:0 0 12px}
main ul,main ol{margin:0 0 14px;padding-left:26px}main li{margin:0 0 5px}main li>ul,main li>ol{margin:5px 0 6px}main li::marker{color:var(--dim)}
.tw{overflow-x:auto;margin:0 0 16px;border:1px solid var(--line);border-radius:8px;background:var(--card)}
table{border-collapse:collapse;width:100%;font-size:14px;line-height:1.6}th,td{padding:7px 11px;text-align:left;vertical-align:top;min-width:92px;border-bottom:1px solid var(--line)}
th+th,td+td{border-left:1px solid var(--line)}tbody tr:last-child td{border-bottom:0}td code{overflow-wrap:break-word}th{background:var(--accbg);white-space:nowrap}.r{text-align:right}.c{text-align:center}
.code{position:relative;margin:0 0 16px}.lang{position:absolute;top:1px;right:1px;padding:1px 9px;background:var(--accbg);color:var(--dim);
border-radius:0 7px 0 7px;font:11.5px/1.7 var(--mono)}
pre{margin:0;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:24px 14px 13px;overflow:auto;font-size:13px;line-height:1.55;word-break:normal;overflow-wrap:normal}
.callout{display:grid;grid-template-columns:auto minmax(0,1fr);gap:0 14px;margin:0 0 16px;padding:11px 16px;border:1px solid var(--k);border-left-width:4px;border-radius:6px;background:var(--kb)}
.callout .kind{color:var(--k)}.callout.warn{--k:var(--bad);--kb:var(--badbg)}.callout.note{--k:var(--acc);--kb:var(--accbg)}.callout.first{--k:var(--ok);--kb:var(--okbg)}
.callout.note{border-color:var(--line);border-left-color:var(--acc);background:var(--card)}
.callout div>:last-child{margin-bottom:0}.callout code{background:none;padding:0;font-weight:600}
main ol.flow{list-style:none;counter-reset:s;margin:4px 0 20px;padding:0}
main ol.flow>li{counter-increment:s;position:relative;margin:0;padding:0 0 12px 46px}main ol.flow>li:last-child{padding-bottom:0}
.flow>li:before{content:counter(s);position:absolute;z-index:1;left:0;top:7px;width:30px;height:30px;border-radius:50%;background:var(--acc);color:var(--card);
font:700 13px/30px var(--mono);text-align:center}
.flow>li:not(:last-child):after{content:"";position:absolute;left:14px;top:37px;bottom:-7px;width:2px;background:var(--acc);opacity:.45}
.step{background:var(--card);border:1px solid var(--line);border-radius:6px;padding:8px 14px}
.top{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:baseline;gap:2px 16px}.name{font-weight:600}.what{color:var(--dim);font-size:14px;line-height:1.6}
.where{display:flex;flex-wrap:wrap;gap:4px;min-width:0}.chip{font-size:12px;padding:1px 7px;color:var(--acc)}
@media (max-width:900px){.wrap{grid-template-columns:minmax(0,1fr);gap:16px;padding:14px}nav{position:static;max-height:none}
nav div{columns:2;column-gap:16px}#ho-qs:empty{display:none}nav a{break-inside:avoid}.towarn{margin-left:0}}
@media (max-width:560px){header{position:static}html{scroll-padding-top:10px}nav div{columns:1}}
@media print{body{background:#fff;font-size:10.5pt}nav,header input,#ho-qs,.towarn,.nores{display:none!important}header{position:static;padding:0 0 8px}
header h1{font-size:18pt}.wrap{display:block;max-width:none;padding:0}.tw{overflow:visible}table{font-size:9pt}th,td{min-width:0}pre{white-space:pre-wrap;overflow-wrap:anywhere;overflow:visible}
h2,h3{break-after:avoid}.flow>li,tr,.callout,.intro{break-inside:avoid}thead{display:table-header-group}p,li{orphans:3;widows:3}
*{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""

JS = """
(function(){
  var doc=document,hdr=doc.querySelector('header'),nav=doc.querySelector('nav'),q=doc.getElementById('ho-q'),qs=doc.getElementById('ho-qs'),
      nores=doc.getElementById('ho-nores'),intro=doc.querySelector('.intro'),secs=doc.querySelectorAll('section.sec'),links=nav.querySelectorAll('a'),
      texts=[],marks=[],cur=-1,timer=null,queued=false,LIMIT=500,i;
  for(i=0;i<secs.length;i++)texts.push(secs[i].textContent.toLowerCase());
  function hh(){doc.documentElement.style.setProperty('--hh',hdr.offsetHeight+'px');}
  function spy(){queued=false;var top=Math.max(0,hdr.getBoundingClientRect().bottom)+40,on=-1,last=-1;
    for(var i=0;i<secs.length;i++){if(secs[i].hidden)continue;last=i;if(secs[i].getBoundingClientRect().top<=top)on=i;}
    if(window.scrollY>0&&window.innerHeight+window.scrollY>=doc.documentElement.scrollHeight-2)on=last;
    for(var k=0;k<links.length;k++){var a=links[k],is=k===on;if(a.classList.contains('on')===is)continue;
      a.classList.toggle('on',is);if(is)a.setAttribute('aria-current','true');else a.removeAttribute('aria-current');
      if(is&&nav.scrollHeight>nav.clientHeight){var n=nav.getBoundingClientRect(),r=a.getBoundingClientRect();
        if(r.top<n.top||r.bottom>n.bottom)nav.scrollTop+=r.top-n.top-nav.clientHeight/2;}}}
  function later(){if(!queued){queued=true;window.requestAnimationFrame(spy);}}
  function unmark(){for(var i=0;i<marks.length;i++){var m=marks[i],p=m.parentNode;
      p.replaceChild(doc.createTextNode(m.textContent),m);p.normalize();}marks=[];cur=-1;}
  function mark(el,terms){var w=doc.createTreeWalker(el,NodeFilter.SHOW_TEXT,null),nodes=[],n;
    while((n=w.nextNode()))nodes.push(n);
    for(var i=0;i<nodes.length;i++){var node=nodes[i];
      while(marks.length<LIMIT){var low=node.nodeValue.toLowerCase(),at=-1,len=0;if(low.length!==node.nodeValue.length)break;
        for(var t=0;t<terms.length;t++){var p=low.indexOf(terms[t]);if(p>=0&&(at<0||p<at)){at=p;len=terms[t].length;}}
        if(at<0)break;
        var mid=node.splitText(at),after=mid.splitText(len),m=doc.createElement('mark');
        mid.parentNode.replaceChild(m,mid);m.appendChild(mid);marks.push(m);node=after;}}}
  function run(){timer=null;var terms=q.value.toLowerCase().split(/\\s+/).filter(Boolean),on=terms.length>0,found=0;
    unmark();
    for(var i=0;i<secs.length;i++){var hit=terms.every(function(t){return texts[i].indexOf(t)>=0;});
      secs[i].hidden=!hit;links[i].hidden=!hit;if(on&&hit){found++;mark(secs[i],terms);}}
    intro.hidden=on;nores.hidden=!on||found>0;
    qs.textContent=!on?'':found?found+'개 절에서 찾음':'찾은 것이 없습니다';
    window.scrollTo(0,0);later();}
  function now(){if(timer)clearTimeout(timer);run();}
  function clear(){q.value='';now();}
  function go(d){if(!marks.length)return;if(cur>=0)marks[cur].classList.remove('cur');else if(d<0)cur=0;
    cur=(cur+d+marks.length)%marks.length;marks[cur].classList.add('cur');marks[cur].scrollIntoView({block:'center'});
    qs.textContent=(cur+1)+' / '+marks.length+(marks.length>=LIMIT?' 이상':'');}
  q.addEventListener('input',function(){if(timer)clearTimeout(timer);timer=setTimeout(run,90);});
  q.addEventListener('keydown',function(e){if(e.isComposing)return;
    if(e.key==='Enter'){e.preventDefault();if(timer)now();go(e.shiftKey?-1:1);}else if(e.key==='Escape')clear();});
  doc.addEventListener('keydown',function(e){if(e.key==='/'&&doc.activeElement!==q&&!e.ctrlKey&&!e.metaKey){e.preventDefault();q.focus();q.select();}});
  function reveal(hash){var el=null;try{el=doc.getElementById(decodeURIComponent(hash.slice(1)));}catch(x){}
    if(el&&el.offsetParent===null){clear();el.scrollIntoView();}}
  doc.addEventListener('click',function(e){var a=e.target.closest?e.target.closest('a'):null,h=a&&a.getAttribute('href');
    if(h&&h.charAt(0)==='#')reveal(h);});
  window.addEventListener('hashchange',function(){reveal(location.hash);});
  window.addEventListener('scroll',later,{passive:true});window.addEventListener('resize',function(){hh();later();});
  hh();if(q.value)run();spy();
})();
"""


def render(text: str) -> str:
    """마크다운 글을 완성된 HTML 한 장으로 바꾼다. 지원하지 않는 문법이 있으면 HandoverError를 던진다."""
    page = Page(text)
    # 주의할 곳은 맨 위에서 바로 갈 수 있어야 한다
    warn = next((s for s in page.sections if "주의" in s["title"]), None)
    title = page.inline(page.title, 1, links=False)
    o = ['<!DOCTYPE html>', '<html lang="ko"><head><meta charset="utf-8">',
         '<meta name="viewport" content="width=device-width,initial-scale=1">',
         f'<title>{esc(page.title.replace("`", "").replace("**", ""))}</title>', f'<style>{CSS}</style></head><body>',
         f'<header><h1>{title}</h1><input id="ho-q" type="search" placeholder="낱말로 찾기 (/ 키)" '
         'aria-label="낱말이 들어 있는 절만 보기" autocomplete="off"><span id="ho-qs" role="status"></span>']
    if warn:
        o.append(f'<a class="towarn" href="#{esc(warn["id"])}">{warn["no"]}. {_plain(page, warn)}</a>')
    o.append('</header><div class="wrap"><nav aria-label="목차"><b>목차</b><div>')
    for s in page.sections:
        cls = ' class="warn"' if s is warn else ""
        o.append(f'<a{cls} href="#{esc(s["id"])}"><span>{s["no"]}</span><span>{_plain(page, s)}</span></a>')
    o.append(f'</div></nav><main><div class="intro">{page.lead}<div class="also"><span>함께 보는 자료</span>')
    o.extend(f'<a href="{esc(href)}">{esc(label)}</a>' for href, label in COMPANIONS)
    o.append('</div></div><p class="nores" id="ho-nores" hidden>찾은 것이 없습니다. 낱말을 여러 개 띄어 쓰면 그 낱말이 모두 들어 있는 절만 보여 줍니다.</p>')
    for s in page.sections:
        o.append(f'<section class="sec" id="{esc(s["id"])}"><h2>{s["no"]}. {s["html"]}</h2>')
        o.extend(s["body"])
        o.append('</section>')
    o.append(f'</main></div><script>{JS}</script></body></html>')
    return "\n".join(o) + "\n"


def _plain(page: Page, section: dict) -> str:
    # 목차 항목은 그 자체가 링크라서 제목 안의 링크는 글자만 남긴다
    return page.inline(LINK.sub(r"\1", section["title"]), section["line"], links=False)


def main(argv: list[str] | None = None) -> int:
    """명령줄 인자를 읽어 페이지를 쓰거나, ``--check``면 지금 페이지가 최신인지 확인한다."""
    ap = argparse.ArgumentParser(description="Build the hand-over page from its markdown source.")
    ap.add_argument("--src", type=Path, default=ROOT / SRC)
    ap.add_argument("--out", type=Path, default=ROOT / OUT)
    ap.add_argument("--check", action="store_true", help="exit 1 when the page is not current")
    args = ap.parse_args(argv)
    try:
        page = render(args.src.read_text(encoding="utf-8"))
    except (HandoverError, OSError) as e:
        print(f"{args.src}: {e}", file=sys.stderr)
        return 1
    if args.check:
        if not args.out.is_file() or args.out.read_text(encoding="utf-8") != page:
            print(f"{args.out} is not current: run python scripts/handbook/build_handover.py")
            return 1
        return 0
    args.out.write_text(page, encoding="utf-8", newline="\n")
    print(f"wrote {args.out} ({len(page.encode('utf-8'))} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
