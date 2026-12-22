"""사내 규정 전환 결과에 없는 원본 web.xml 선언을 행 목록으로 모으는 모듈.
설정 값은 담지 않고 이름만 담는다.

Contract: docs/INTERFACES.md "v2.1z-dm". The generated project of mode `convert` has no `web.xml`; what the as-is
descriptors declared (filters, servlets, listeners, error pages, a session timeout ...) is not carried, registered or
generated. This module only TELLS it: `collect` reads the as-is tree before the swap and returns rows
`{kind, name, cls, mapping, params, file, source, note}` (all strings).

Rules:
- Files are found the way the analysis finds them (`source_scanner.web_xml_paths`: `WEB-INF/web.xml`, build output
  and `.git` / `node_modules` left out); folders of stray IDE copies (`skip_dirs`) are left out too.
- A file named `web.xml` outside `WEB-INF` (a WAR assembled by antrun keeps it in a settings folder) is read only
  when no regular one declares a servlet, filter, listener or context-param (a stub with a display name and welcome
  files only does not count) and the tree holds no root context the earlier rules find
  (`ctxcarry.loose_web_xmls_allowed`, the decision the context carry makes on the same tree) and when
  its head shows the root element `web-app` (`loose_web_xmls`: the workspace's own finder, test sources left out, at
  most `MAX_LOOSE` files kept and `MAX_LOOSE_SNIFFED` heads of `SNIFF_BYTES` read); one whose head cannot be read is
  an `unreadable` row. Its rows are like any other file's. The same declaration in two files gives two rows (one per `file`); nothing is
  merged (docs/INTERFACES.md "v2.1z-dq", part 3).
- Every file is parsed by `sbmig.analyze.webxml.parse_web_xml` (no DTD, no entities, no network); a file over
  `MAX_XML_BYTES` is not read. A file that cannot be read, or whose `<web-app>` cannot be found, gives ONE row of kind
  `unreadable` naming it, never "nothing declared"; a file read only leniently gives its rows plus such a row.
- No VALUE of an init-param or a context-param is stored: `params` holds the init-param NAMES, a context-param row
  holds its name. The parser's warnings are never stored (they may quote text of the file).
- Per kind: `filter` (name, class, url patterns and `servlet:` names, init-param names; chain order = first
  `<filter-mapping>`, unmapped filters last), `servlet` (name, class or JSP file, url patterns, init-param names),
  `listener` (class), `error-page` (name = error code or exception type, mapping = location), `session-timeout`
  (name = minutes), `welcome-file` (name = the files), `context-param` (name), `security` (name = number of
  `<security-constraint>`, note `login-config <method>` when declared), `resource-ref` (name), `mime-mapping`
  (name = extension, mapping = type), `unreadable` (note says why).
- `source` = the upload path of the class's `.java` file when the tree holds one (a nested class: its outer file).
- Note on the two Spring classes Spring Boot starts itself (`BOOT_OWN`, full names only): `NOTE_BOOT_OWN`. No other
  class gets a note; no table of framework classes exists.
- Lists inside a row are capped at `LIST_CAP` items with `(+N)`; rows at `ROWS_CAP` with the total kept. Rows of
  kinds `PROTECTED` are kept before any other kind is cut."""
from __future__ import annotations

import logging
import posixpath
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("sbmig.fwconvert")

KINDS = ("filter", "servlet", "listener", "error-page", "session-timeout", "welcome-file", "context-param", "security",
         "resource-ref", "mime-mapping", "unreadable")
PROTECTED = ("filter", "servlet", "listener", "unreadable")     # 줄일 때 마지막까지 남기는 종류
ROWS_CAP = 200                       # 보고서에 담는 행의 상한. 전체 개수는 따로 둔다
LIST_CAP = 20                        # 한 행의 주소, 이름 목록 상한
FIELDS = ("kind", "name", "cls", "mapping", "params", "file", "source", "note")
BOOT_OWN = ("org.springframework.web.servlet.DispatcherServlet",
            "org.springframework.web.context.ContextLoaderListener")
NOTE_BOOT_OWN = ("Spring Boot starts its own; the settings this declaration names were not read from web.xml")
NOTE_TOO_LARGE = "the file is larger than the reader takes"
NOTE_NOT_READ = "the file could not be read"
NOTE_NO_ROOT = "no <web-app> element could be read in the file"
NOTE_LENIENT = "the file is not well-formed: it was read leniently and its rows may be incomplete"
NOTE_SEARCH_FAILED = "the search for web.xml files did not finish: whether the source declared anything is unknown"
LOGIN_NOTE = "login-config "         # security 행의 note 머리. 뒤에 인증 방식이 온다
MAX_LOOSE = 50                       # WEB-INF 밖에서 읽는 web.xml의 상한
MAX_LOOSE_SNIFFED = 200              # WEB-INF 밖에서 앞부분을 읽어 보는 web.xml의 상한
SNIFF_BYTES = 64 * 1024              # 루트 요소를 볼 때 읽는 앞부분의 크기


@dataclass
class WebXmlLeft:
    """전환 결과에 없는 web.xml 선언을 모은 결과를 담는 클래스.

    `rows` is capped (`ROWS_CAP`), `total` counts every row before the cap, `counts` the rows per kind before the
    cap, `files` the descriptors found."""
    rows: list[dict[str, str]] = field(default_factory=list)
    total: int = 0
    counts: dict[str, int] = field(default_factory=dict)
    files: list[str] = field(default_factory=list)


def _row(kind: str, file: str, **kw: str) -> dict[str, str]:
    """``web.xml`` 선언 하나의 행을 만든다. 주지 않은 항목은 빈 문자열로 채워 모든 행의 키가 같게 한다."""
    out = {k: "" for k in FIELDS}
    out.update(kind=kind, file=file)
    out.update({k: str(v or "") for k, v in kw.items()})
    return out


def _joined(items: Iterable[str]) -> str:
    """목록을 쉼표로 잇는다. ``LIST_CAP``개를 넘으면 나머지 개수를 ``(+N)``으로 붙인다."""
    items = [str(x) for x in items if str(x or "").strip()]
    text = ", ".join(items[:LIST_CAP])
    return text + (f" (+{len(items) - LIST_CAP})" if len(items) > LIST_CAP else "")


def _outer_class(cls: str) -> str:
    """중첩 클래스 이름에서 바깥 클래스 이름만 남긴다. 소스 파일은 바깥 클래스의 이름으로 찾는다."""
    return cls.split("$", 1)[0].strip()


def source_index(java_paths: Iterable[str]) -> dict[str, list[str]]:
    """``.java`` 경로를 파일 이름별로 묶어 반환한다. 클래스의 원본 파일을 찾을 때 쓴다."""
    out: dict[str, list[str]] = {}
    for p in java_paths:
        out.setdefault(posixpath.basename(p), []).append(p)
    return out


def source_of(cls: str, index: dict[str, list[str]]) -> str:
    """클래스 이름에 맞는 ``.java`` 파일 경로를 반환한다. 없으면 빈 문자열이다.
    여러 개면 ``src/main/java`` 아래의 것을 먼저 고른다."""
    outer = _outer_class(cls)
    if not outer or "." not in outer:
        return ""
    tail = outer.replace(".", "/") + ".java"
    hits = [p for p in index.get(posixpath.basename(tail), []) if p == tail or p.endswith("/" + tail)]
    if not hits:
        return ""
    return min(hits, key=lambda p: ("src/main/java/" not in p, len(p), p))


def _note(cls: str) -> str:
    """Spring Boot가 이미 제공하는 클래스면 이를 알리는 메모를, 아니면 빈 문자열을 반환한다."""
    return NOTE_BOOT_OWN if (cls or "").strip() in BOOT_OWN else ""


def rows_of(model: Any, file: str, index: dict[str, list[str]] | None = None) -> list[dict[str, str]]:
    """web.xml 하나의 해석 결과에서 선언마다 행을 만든다. 값은 담지 않는다.
    ``<web-app>``을 읽지 못한 파일이면 ``unreadable`` 행 하나를 반환한다."""
    index = index or {}
    warnings = [str(w) for w in (getattr(model, "warnings", None) or [])]
    if any(w.startswith(("no <web-app> root element", "web.xml could not be parsed:", "web.xml could not be parsed ("))
           for w in warnings):
        return [_row("unreadable", file, note=NOTE_NO_ROOT)]
    rows: list[dict[str, str]] = []
    filters = sorted(model.filters, key=lambda f: (f.order == 0, f.order))
    for f in filters:
        mapping = list(f.url_patterns) + [f"servlet: {s}" for s in f.servlet_names]
        rows.append(_row("filter", file, name=f.name, cls=f.filter_class, mapping=_joined(mapping),
                         params=_joined(f.init_params), source=source_of(f.filter_class, index),
                         note=_note(f.filter_class)))
    for s in model.servlets:
        cls = s.servlet_class or s.jsp_file or ""
        rows.append(_row("servlet", file, name=s.name, cls=cls, mapping=_joined(s.url_patterns),
                         params=_joined(s.init_params), source=source_of(s.servlet_class or "", index),
                         note=_note(s.servlet_class or "")))
    for cls in model.listeners:
        rows.append(_row("listener", file, cls=cls, source=source_of(cls, index), note=_note(cls)))
    for ep in model.error_pages:
        name = str(ep.error_code) if ep.error_code is not None else (ep.exception_type or "")
        rows.append(_row("error-page", file, name=name, mapping=ep.location))
    if model.session_timeout_minutes is not None:
        rows.append(_row("session-timeout", file, name=str(model.session_timeout_minutes)))
    if model.welcome_files:
        rows.append(_row("welcome-file", file, name=_joined(model.welcome_files)))
    for key in model.context_params:
        rows.append(_row("context-param", file, name=key))
    if model.security_constraints or model.login_config:
        rows.append(_row("security", file, name=str(int(model.security_constraints or 0)),
                         note=f"{LOGIN_NOTE}{model.login_config}" if model.login_config else ""))
    for ref in model.resource_refs:
        rows.append(_row("resource-ref", file, name=ref))
    for ext, typ in model.mime_mappings.items():
        rows.append(_row("mime-mapping", file, name=ext, mapping=typ))
    if any(w.startswith(("web.xml is not well-formed", "web.xml could not be parsed strictly")) for w in warnings):
        rows.append(_row("unreadable", file, note=NOTE_LENIENT))
    return rows


def _rank(row: dict[str, str]) -> int:
    """행의 종류가 ``KINDS``에서 몇 번째인지 반환한다. 모르는 종류는 맨 뒤로 보낸다."""
    kind = row.get("kind", "")
    return KINDS.index(kind) if kind in KINDS else len(KINDS)


def ordered(rows: list[dict[str, str]], files: list[str]) -> list[dict[str, str]]:
    """담당자가 볼 순서로 행을 정렬한다. 종류가 먼저고, 같은 종류 안에서는 파일 순서다.
    한 파일 안에서는 원래 순서를 지킨다. 필터는 선언한 순서대로 실행되므로 순서가 바뀌면 안 된다."""
    pos = {f: i for i, f in enumerate(files)}
    keyed = [(_rank(r), pos.get(r.get("file", ""), len(pos)), i, r) for i, r in enumerate(rows)]
    return [r for *_, r in sorted(keyed, key=lambda x: x[:3])]


def capped(rows: list[dict[str, str]], cap: int = ROWS_CAP) -> list[dict[str, str]]:
    """행이 ``cap``개를 넘으면 줄여서 반환한다. 필터, 서블릿, 리스너, 읽지 못한 파일 행을 먼저 남긴다.
    남긴 행의 순서는 원래 순서다."""
    if len(rows) <= cap:
        return list(rows)
    first = [i for i, r in enumerate(rows) if r.get("kind") in PROTECTED]
    rest = [i for i, r in enumerate(rows) if r.get("kind") not in PROTECTED]
    keep = set((first + rest)[:cap])
    return [r for i, r in enumerate(rows) if i in keep]


def unknown() -> WebXmlLeft:
    """web.xml을 끝까지 찾지 못했을 때의 결과를 반환한다. 파일 이름 없는 ``unreadable`` 행 하나다."""
    row = _row("unreadable", "", note=NOTE_SEARCH_FAILED)
    return WebXmlLeft(rows=[row], total=1, counts={"unreadable": 1})


def _test_source(rel: str) -> bool:
    """``src/test`` 아래의 파일이면 True를 반환한다. 테스트용 ``web.xml``은 실제 선언으로 보지 않는다."""
    return rel.startswith("src/test/") or "/src/test/" in rel


def loose_web_xmls(ws: Any, kept: Any = None, backup_words: Any = None) -> tuple[list[str], list[str]]:
    """``WEB-INF`` 밖에 있는 ``web.xml`` 가운데 루트 요소가 ``web-app``인 파일을 찾는다.
    (읽을 파일, 앞부분을 읽지 못한 파일)을 반환한다. 워크스페이스의 찾기 함수로만 찾는다.
    백업 폴더의 파일은 다른 파일이 있으면 읽지 않는다(``ctxcarry.backup_web_xmls``).

    At most ``MAX_LOOSE_SNIFFED`` heads are read (files outside backup-like folders first, ``backup_first_last``)
    and ``MAX_LOOSE`` files returned in path order, the backup rule applied before the cut; build output and test sources are left out; the head is read with a cap and sniffed without a parse
    (``ctxcarry.root_name``)."""
    from sbmig.analyze.source_scanner import project_files
    from sbmig.fwconvert.ctxcarry import _read_capped, backup_first_last, backup_web_xmls, root_name
    found: list[str] = []
    bad: list[str] = []
    sniffed = 0
    named = [rel for rel in sorted(project_files(ws, "web.xml"))
             if not (posixpath.basename(rel) != "web.xml" or rel == "WEB-INF/web.xml" or rel.endswith("/WEB-INF/web.xml")
                     or _test_source(rel) or (kept is not None and not kept(rel)))]
    # 백업 폴더가 아닌 곳의 파일을 먼저 본다. 살펴볼 수의 한도가 백업 복사본에 걸린다
    for rel in backup_first_last(named, backup_words):
        if sniffed >= MAX_LOOSE_SNIFFED:
            log.warning("more than %d files named web.xml outside WEB-INF; only the first %d were looked at",
                        MAX_LOOSE_SNIFFED, MAX_LOOSE_SNIFFED)
            break
        sniffed += 1
        # 링크와 일반 파일이 아닌 것은 열지 않는다
        head = _read_capped(ws.abs(rel), SNIFF_BYTES, head=True)
        if head is None:
            bad.append(rel)
            continue
        if root_name(head) == "web-app":
            found.append(rel)
    # 백업 폴더의 파일은 다른 파일이 있으면 읽지 않는다. 자르기 전에 고른다
    found, _dropped = backup_web_xmls(found, backup_words, ws.abs)
    bad.sort()
    if len(found) > MAX_LOOSE:
        log.warning("more than %d web.xml files outside WEB-INF; the rest was not read", MAX_LOOSE)
        found = found[:MAX_LOOSE]
    return found, bad


def collect(ws: Any, skip_dirs: Iterable[str] = (), max_bytes: int | None = None,
            backup_words: Iterable[str] | None = None) -> WebXmlLeft:
    """원본 트리에서 web.xml을 찾아 선언마다 행을 만든다. 예외를 던지지 않는다.
    ``skip_dirs`` 아래의 파일(IDE 복사본 폴더)은 보지 않는다.
    ``backup_words``는 백업 폴더로 볼 낱말 목록이다. None이면 기본 목록이다.
    읽지 못한 파일은 ``unreadable`` 행으로 남긴다."""
    from sbmig.analyze.source_scanner import MAX_XML_BYTES, project_files, web_xml_paths
    from sbmig.analyze.webxml import parse_web_xml
    from sbmig.fwconvert.ctxcarry import loose_web_xmls_allowed
    limit = MAX_XML_BYTES if max_bytes is None else max_bytes
    skips = tuple(d.strip("/") + "/" for d in skip_dirs if str(d or "").strip("/"))

    def kept(rel: str) -> bool:
        return not (skips and rel.startswith(skips))

    out = WebXmlLeft()
    unread: list[str] = []
    try:
        out.files = [p for p in web_xml_paths(ws) if kept(p)]
        # 보통의 web.xml이 하나도 없을 때만 WEB-INF 밖의 web.xml을 읽는다. 빈 설정 옮기기와 같은 판단이다
        if loose_web_xmls_allowed(ws.abs(".")):
            loose, unread = loose_web_xmls(ws, kept, backup_words)
            out.files += loose
    except Exception as e:  # noqa: BLE001 - 찾다가 실패하면 없다고 하지 않고 모른다고 남긴다
        log.warning("web.xml search failed: %s", type(e).__name__)
        return unknown()
    if not out.files and not unread:
        return out
    index: dict[str, list[str]] = {}
    try:
        index = source_index(p for p in project_files(ws, "*.java") if kept(p))
    except Exception as e:  # noqa: BLE001 - 원본 파일을 못 찾아도 행은 만든다
        log.warning("java source index failed: %s", type(e).__name__)
    rows: list[dict[str, str]] = [_row("unreadable", rel, note=NOTE_NOT_READ) for rel in unread]
    for rel in out.files:
        try:
            size = ws.abs(rel).stat().st_size
        except OSError:
            rows.append(_row("unreadable", rel, note=NOTE_NOT_READ))
            continue
        if size > limit:
            rows.append(_row("unreadable", rel, note=NOTE_TOO_LARGE))
            continue
        try:
            text = ws.read(rel)
        except (OSError, UnicodeError, LookupError):
            rows.append(_row("unreadable", rel, note=NOTE_NOT_READ))
            continue
        try:
            rows += rows_of(parse_web_xml(text, rel), rel, index)
        except Exception as e:  # noqa: BLE001 - 행을 만들지 못한 파일은 읽지 못한 파일로 말한다
            log.warning("web.xml %s: rows not built: %s", rel, type(e).__name__)
            rows.append(_row("unreadable", rel, note=NOTE_NOT_READ))
    out.files += unread
    rows = ordered(rows, out.files)
    out.total = len(rows)
    for r in rows:
        out.counts[r["kind"]] = out.counts.get(r["kind"], 0) + 1
    out.rows = capped(rows)
    return out
