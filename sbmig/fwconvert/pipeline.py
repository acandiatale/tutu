"""사내 프레임워크 프로젝트 하나를 Spring Boot 프로젝트로 전환하는 모듈.
변환 단계를 차례로 호출하고 생성한 프로젝트를 출력 폴더에 쓴 뒤 요약을 반환한다.

Contract: docs/FW-CONVERT.md sections 3 and 4, docs/INTERFACES.md "v2.1z-cm" (the step order) and "v2.1z-dq"
(``ConvertOptions.force``, the web roots of the tree).

``convert_project`` never writes under ``src_root``. It refuses an ``out_root`` that is a file, is not empty, or
lies inside ``src_root`` (an error, nothing written). Without ``options.force``, nothing to convert
(``has_convertible``: no SQL file whose root is the query-map element with a query, no service file with an
``activity`` inside a ``service``; a Spring context named ``*-service.xml`` or a bean-dialect file does not count;
or the converters read no activity service and no SQL statement): ``converted=False`` and ``out_root`` is not
touched (not even created). With ``options.force`` both checks are passed over and the tree is converted without
generated services (``ConvertResult.forced``); the one return left is "nothing to carry": no JSP or static file in
the inventory and no ``.java`` file the carry would look at (``owncarry.has_java_sources``: under a declared source
root, or anywhere outside the test folders and ``SKIP_DIRS``); then ``converted=False`` and ``out_root`` is not
touched. ``forced`` = converted, no activity service with activities and no converted SQL statement.

Web roots (``run_rules``), a fallback: only when no listed web root (``files.webapp_roots``, by name) holds a file
the front-end copy would copy, every folder below the tree root that holds a ``WEB-INF`` folder is a web root for
the run by its PATH (``files.webapp_root_paths``), in ``convert_project`` and in ``recarry``, before any stage reads
the rules. Otherwise the rules object is the one received and the conversion is the one from before.

``has_convertible`` (the bool of ``convertible_summary``) is a tolerant textual test, like the converters'
readers: comments are removed, a SQL file counts when its first start tag has the query-map local name (any prefix)
and a ``query`` start tag follows anywhere (nested too); a service file counts when an ``activity`` start tag follows
a ``service`` start tag. Bad XML, undefined entities, a DOCTYPE do not matter. It examines ``HEAD_BYTES`` of text
outside comments per file (reading at most ``RAW_CAP`` raw bytes), stops reading at the first hit (later candidates
are only counted), skips the inventory's ``SKIP_DIRS`` (``build`` included, as ``scan_tree`` does) and links, and
reads no more than ``MAX_CANDIDATES`` candidates.

Border checks after the generators: ``ajax_targets_without_controller`` gives hand-over items, ``duplicate_mappings``
gives error lines. The screen check compares every source ``.jsp`` / ``.js`` / ``.css`` of the inventory with the
copy: copied and present = fine; a static file inside ``WEB-INF`` (refused on purpose by the copy) = a ``skipped``
line; anything else (a target collision, a read failure, a file gone after the copy) = hand-over item
``FRONTEND_MISSING``.

``static_top`` for the resource handlers is computed from the inventory with the copy's own path rule
(``frontcopy.target_rel``) before the copy runs, because the skeleton is generated first (the step order of the
contract). A static file that lands at the top of the static folder gets no handler: a ``skipped`` line says so.

Datasource: ``datasource.scan_datasource`` (``read_datasource`` plus notes); not configured = hand-over item
``[DATASOURCE]`` with the reason; a password in the source = ``[DATASOURCE_PASSWORD]`` naming the files, never the
value; a found vendor without a driver coordinate = ``[DATASOURCE_DRIVER]``; other datasources found = error lines.

Counts: ``services`` (service definitions read), ``mappers`` (mapper files), ``statements`` (their statements),
``resources``, ``java_files`` (distinct ``.java`` paths generated and written), ``jsp`` / ``static`` (files copied),
``js_rewritten`` (JS and JSP files the ajax rewrite changed), ``pages`` (page controllers), ``queue``.

``unexposed`` = the ``unexposed_endpoints`` lines, then the ``unreachable_methods`` lines prefixed ``no address: ``.

``recarry`` (docs/INTERFACES.md "v2.1z-dp", part 3) runs the same stages as ``convert_project`` (``_stages``, the
carry's own ``_carry_plan``) on a tree and returns the carry and the skeleton without writing a result. The generated
files are written into a folder under ``scratch`` only so that the front-end copy plan (``_copy_plan``) meets the
same "path exists" answers as the real copy; the front-end files themselves are not copied: an empty placeholder
stands at each target. ``scratch`` must not exist; the function creates it and removes it on every exit."""
from __future__ import annotations

import copy
import os
import re
import shutil
import stat
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from sbmig.fwconvert.ajax import transform_ajax
from sbmig.fwconvert.apimap import extract_api_map, scan_skipped
from sbmig.fwconvert.datasource import DatasourceScan, scan_datasource
from sbmig.fwconvert.frontcopy import (
    _clean_rel,
    DETECTED_KEY,
    _inside,
    copy_frontend,
    copy_order,
    root_index,
    file_kind,
    fix_jsp_paths,
    is_regular,
    target_rel,
)
from sbmig.fwconvert.identity import derive_identity
from sbmig.fwconvert.naming import BACKUP_WORDS, backup_words
from sbmig.fwconvert.inventory import SKIP_DIRS, Inventory, ignoring, risk_queue, scan_tree, tree_walk
from sbmig.fwconvert.javagen import (
    duplicate_mappings,
    generate_page_controllers,
    generate_resource,
    write_generated,
)
from sbmig.fwconvert.model import (
    ConvertOptions,
    ConvertResult,
    DatasourceInfo,
    GeneratedFile,
    Layout,
    MapperIndex,
    QueueItem,
)
from sbmig.fwconvert.resources import (
    ajax_targets_without_controller,
    build_resources,
    unexposed_endpoints,
    unreachable_methods,
)
from sbmig.fwconvert.rules import ConvertRules
from sbmig.fwconvert.servicexml import decompose_services
from sbmig.fwconvert.skeleton import check_options, driver_coordinate, generate_skeleton
from sbmig.fwconvert.sqlmap import convert_mappers

# 화면 검사에서 복사됐는지 확인하는 확장자
SCREEN_EXTENSIONS = (".jsp", ".js", ".css")
# 전환할 파일인지 볼 때 읽는 앞부분의 크기와, 살펴보는 파일 수의 상한
HEAD_BYTES = 1024 * 1024
# 주석을 건너뛰며 읽는 원본 바이트의 상한
RAW_CAP = 16 * 1024 * 1024
MAX_CANDIDATES = 5000
_CHUNK = 64 * 1024
_START_TAG = re.compile(rb"<(?![!?/])(?:[A-Za-z_][\w.\-]*:)?([A-Za-z_][\w.\-]*)")
_CDATA = re.compile(rb"<!\[CDATA\[.*?(?:\]\]>|\Z)", re.DOTALL)
# activity 형식의 모양. 접두사 없는 service 태그와, class 속성이 있는 접두사 없는 activity 태그다
_SERVICE_TAG = re.compile(rb"<service[\s/>]")
_ACTIVITY_TAG = re.compile(rb"<activity\s[^<>]{0,4000}?(?<![\w:.\-])class\s*=")


def _text_head(path: Path) -> bytes | None:
    """파일 앞부분에서 XML 주석을 뺀 바이트를 ``HEAD_BYTES``까지 반환한다. 일반 파일이 아니거나 읽지 못하면 None이다.
    주석은 세지 않지만 원본은 ``RAW_CAP``까지만 읽는다."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        fd = os.open(path, flags)
    except OSError:
        return None
    out = bytearray()
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb", closefd=True) as fh:
            fd = -1
            pending, in_comment, raw = b"", False, 0
            while len(out) < HEAD_BYTES and raw < RAW_CAP:
                chunk = fh.read(_CHUNK)
                raw += len(chunk)
                data = pending + chunk
                pending = b""
                while data:
                    if in_comment:
                        j = data.find(b"-->")
                        if j < 0:
                            # 주석 끝 표시가 두 조각에 걸칠 수 있어서 끝 두 바이트를 남긴다
                            pending = data[-2:] if chunk else b""
                            data = b""
                        else:
                            data, in_comment = data[j + 3:], False
                    else:
                        i = data.find(b"<!--")
                        if i < 0:
                            keep = len(data) - 3 if chunk else len(data)
                            out += data[:max(keep, 0)]
                            pending = data[max(keep, 0):]
                            data = b""
                        else:
                            out += data[:i]
                            data, in_comment = data[i + 4:], True
                if not chunk:
                    break
    except OSError:
        return None
    finally:
        if fd >= 0:
            os.close(fd)
    return bytes(out[:HEAD_BYTES])


def _looks_convertible(text: bytes, kind: str, rules: ConvertRules) -> bool:
    """주석과 CDATA를 뺀 앞부분의 태그만 보고 프레임워크의 SQL 파일이나 activity 형식 서비스인지 판단한다.
    변환기처럼 너그럽게 본다. 잘못된 XML이나 정의하지 않은 엔터티가 있어도 태그가 맞으면 센다.
    서비스는 접두사 없는 ``service`` 태그 뒤에 ``class`` 속성이 있는 접두사 없는 ``activity`` 태그가 있어야 한다."""
    text = _CDATA.sub(b" ", text)
    if kind == "sql":
        names = [m.group(1) for m in _START_TAG.finditer(text)]
        root = rules.text("files.sql_root", "queryMap").encode()
        query = rules.text("files.sql_query", "query").encode()
        return bool(names) and names[0] == root and query in names[1:]
    service = _SERVICE_TAG.search(text)
    return bool(service) and bool(_ACTIVITY_TAG.search(text, service.end()))


def convertible_summary(src_root: Path, rules: ConvertRules, ignored_dirs: Iterable[str] = ()) -> tuple[bool, int]:
    """원본에 전환할 프레임워크 파일이 있는지와, 이름으로 후보가 된 파일 수를 반환한다.
    후보는 SQL 확장자나 서비스 XML 이름을 가진 파일이다. 전환할 파일을 찾은 뒤에는 이름만 센다.
    읽지 못한 파일과 폴더, ``ignored_dirs``의 폴더는 건너뛰고 예외를 던지지 않는다."""
    if ignored_dirs:
        with ignoring(src_root, ignored_dirs):
            return convertible_summary(src_root, rules)
    root = Path(src_root)
    if not root.is_dir():
        return False, 0
    sql_ext = rules.text("files.sql_extension").lower()
    svc = rules.text("files.service_xml_suffix").lower()
    found, seen = False, 0
    try:
        for cur, dirs, names in tree_walk(root):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (Path(cur) / d).is_symlink())
            for name in sorted(names):
                low = name.lower()
                kind = "sql" if sql_ext and low.endswith(sql_ext) else "service" if svc and low.endswith(svc) else ""
                if not kind:
                    continue
                seen += 1
                if found or seen > MAX_CANDIDATES:
                    continue
                text = _text_head(Path(cur) / name)
                found = bool(text) and _looks_convertible(text, kind, rules)
    except OSError:
        return found, seen
    return found, seen


def has_convertible(src_root: Path, rules: ConvertRules) -> bool:
    """원본에 전환할 프레임워크 파일이 하나라도 있으면 True를 반환한다.
    SQL 파일은 첫 태그가 query-map 요소이고 그 뒤에 query 태그가 있어야 한다.
    서비스 XML은 ``service`` 태그 뒤에 ``activity`` 태그가 있어야 한다. Spring 설정 파일, bean 형식, 빈 파일은 세지 않는다."""
    return convertible_summary(src_root, rules)[0]


DIR_CAP = 200_000                       # 웹 루트를 찾을 때 살펴보는 폴더 수의 상한


FILE_CAP = 500_000                      # 적힌 웹 루트의 화면 파일을 찾을 때 살펴보는 파일 수의 상한


def web_roots(src_root: Path) -> list[str]:
    """``WEB-INF`` 폴더를 바로 아래에 둔 폴더의 경로를 원본 루트 기준으로 반환한다. 트리 루트는 넣지 않는다.
    건너뛰는 폴더와 링크에는 들어가지 않고 예외를 던지지 않는다."""
    root = Path(src_root)
    found: list[str] = []
    seen = 0
    try:
        for cur, dirs, _files in tree_walk(root):
            here = Path(cur)
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (here / d).is_symlink())
            seen += 1
            if seen > DIR_CAP:
                break
            if here != root and any(d.upper() == "WEB-INF" for d in dirs):
                found.append(here.relative_to(root).as_posix())
    except OSError:
        pass
    return sorted(found)


def listed_front(src_root: Path, rules: ConvertRules) -> bool:
    """규칙에 적힌 웹 루트 아래에 복사할 JSP나 정적 파일이 하나라도 있으면 True를 반환한다.
    무시할 이름의 파일과 ``WEB-INF`` 안의 정적 파일은 세지 않는다. 처음 찾으면 멈추고 링크는 따라가지 않는다."""
    root = Path(src_root)
    ignored = {n.lower() for n in rules.strs("files.ignored_names")}
    seen = 0
    try:
        for cur, dirs, files in tree_walk(root):
            here = Path(cur)
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (here / d).is_symlink())
            for f in sorted(files):
                seen += 1
                if seen > FILE_CAP:
                    return False
                rel = (here / f).relative_to(root).as_posix()
                parts = rel.split("/")
                kind = file_kind(rel, rules)
                if kind is None or f.lower() in ignored or root_index(parts, rules, detected=False) < 0:
                    continue
                if kind == "static" and _in_web_inf(rel):
                    continue
                # 링크는 따라가지 않는다. 링크 자체가 일반 파일일 때만 센다
                if stat.S_ISREG(os.lstat(here / f).st_mode):
                    return True
    except OSError:
        return False
    return False


def _inside_folder(path: str, folder: str) -> bool:
    """``path``가 ``folder`` 안의 경로면 True를 반환한다. 경로 조각으로 비교한다."""
    a, b = path.split("/"), folder.split("/")
    return len(a) > len(b) and a[:len(b)] == b


def run_rules(src_root: Path, rules: ConvertRules, options: ConvertOptions) -> ConvertRules:
    """이번 전환에 쓸 규칙을 반환한다. 적힌 웹 루트에 복사할 화면 파일이 없을 때만 트리의 웹 루트를 찾아 더한다.
    찾아낸 웹 루트는 이름이 아니라 폴더 경로로 더한다. 더할 것이 없으면 받은 규칙을 그대로 반환한다.

    Detection is a fallback (docs/INTERFACES.md "v2.1z-dq", part 3): a tree whose listed roots (``files.webapp_roots``,
    by name) hold a file the copy would copy gets the same rules object, so its conversion is the one from before.
    A detected root is exact by its path (``files.webapp_root_paths``, read through ``frontcopy.root_index``); a
    folder named like a listed root is not added (it is a listed root already); a folder inside another detected
    root is not added either (the outermost one decides; compared by path segments). The generated static folder's own
    web path is computed from the listed names only, so no detected path can move it. ``options`` is not read."""
    if listed_front(src_root, rules):
        return rules
    names = {r.lower() for r in rules.strs("files.webapp_roots")}
    paths = [p for p in web_roots(src_root) if p.rsplit("/", 1)[-1].lower() not in names]
    # 다른 웹 루트 안의 WEB-INF는 그 웹 애플리케이션의 내용이다. 가장 바깥 루트만 남긴다
    paths = [p for p in paths if not any(_inside_folder(p, q) for q in paths if q != p)]
    if not paths:
        return rules
    data = copy.deepcopy(rules.data)
    files = data.setdefault("files", {})
    if not isinstance(files, dict):
        return rules
    # 찾아낸 웹 루트는 폴더 경로로 적는다. 같은 이름의 다른 폴더는 웹 루트가 아니다
    files[DETECTED_KEY.split(".", 1)[1]] = paths
    return ConvertRules(name=rules.name, data=data)


def _out_root_problem(src_root: Path, out_root: Path) -> str:
    """출력 폴더에 써도 되는지 변환을 시작하기 전에 확인한다. 원본이나 이미 있는 파일을 덮어쓰지 않으려는 것이다.
    파일이거나, 비어 있지 않거나, 원본 폴더 안이거나, 확인할 수 없으면 이유를 반환하고 아무것도 쓰지 않는다.
    써도 되면 빈 문자열이다."""
    try:
        if out_root.exists() and not out_root.is_dir():
            return f"{out_root}: the output folder is a file"
        if out_root.is_dir() and any(out_root.iterdir()):
            return f"{out_root}: the output folder is not empty, nothing written"
        out_real, src_real = out_root.resolve(), src_root.resolve()
    except (OSError, RuntimeError) as e:
        return f"{out_root}: cannot check the output folder ({e.__class__.__name__}: {e})"
    if out_real == src_real or out_real.is_relative_to(src_real):
        return f"{out_root}: the output folder lies inside the source folder, nothing written"
    return ""


def _in_web_inf(rel: str) -> bool:
    """``WEB-INF`` 폴더 아래의 파일이면 True를 반환한다. 이런 정적 파일은 복사하지 않는다."""
    return any(p.upper() == "WEB-INF" for p in rel.split("/")[:-1])


def static_tops(inv: Inventory, rules: ConvertRules) -> tuple[list[str], list[str]]:
    """복사할 정적 파일의 최상위 폴더 이름과, 정적 파일 폴더 맨 위에 놓일 파일의 원본 경로를 반환한다.
    JSP와 ``WEB-INF`` 안의 정적 파일은 복사하지 않거나 리소스로 내보내지 않으므로 세지 않는다."""
    tops: set[str] = set()
    loose: list[str] = []
    for rel in inv.static:
        if file_kind(rel, rules) != "static" or _in_web_inf(rel):
            continue
        inner = target_rel(rel, rules)
        if "/" in inner:
            tops.add(inner.split("/", 1)[0])
        elif inner:
            loose.append(rel)
    return sorted(tops), sorted(loose)


def settings_carried(context: Any) -> bool:
    """이번 전환이 빈 설정 파일이나 properties 파일을 결과에 옮겼으면 True를 반환한다.
    옮기기를 끈 실행이거나 옮긴 설정 파일이 없으면 False다.

    The same condition as `sbmig.report.markdown.settings_carried` (context_files or properties above 0)."""
    counts = dict(getattr(context, "counts", None) or {}) if context is not None else {}
    return int(counts.get("context_files", 0) or 0) > 0 or int(counts.get("properties", 0) or 0) > 0


def _datasource_queue(scan: DatasourceScan, options: ConvertOptions, carried: bool = False,
                      kept: dict[str, str] | None = None) -> list[QueueItem]:
    """DB 연결에서 담당자가 직접 해야 할 일을 인수인계 항목으로 만든다. 할 일이 없으면 빈 목록이다.
    - 연결 정보를 찾지 못했거나 쓸 수 없는 경우. ``application.yml``에 데이터소스 설정이 없다
    - DB 벤더는 알지만 설정에 JDBC 드라이버 좌표가 없는 경우
    - 원본에 비밀번호가 있는 경우. 어느 파일에 있는지만 알리고 값은 쓰지 않는다
    ``carried``는 원본의 설정 파일을 옮겼는지, ``kept``는 그대로 남긴 데이터소스 정의다. 안내 문구가 달라진다."""
    info = scan.info
    items: list[QueueItem] = []
    kept = kept or {}
    if not info.configured:
        why = {"not_found": "no datasource bean (a class ending in DataSource with a URL) in the project's "
                            "configuration files",
               "jndi": "the datasource is a JNDI lookup; the server's JNDI name cannot be carried into "
                       "application.yml",
               "unknown_vendor": "the JDBC URL and the driver class name no known database vendor",
               "unresolved": ("the JDBC URL was left out because it may carry credentials (user info or a "
                              "password parameter that could not be taken out safely)" if scan.url_withheld else
                              "the JDBC URL keeps a placeholder that no properties file of the project defines"),
               }.get(info.reason, info.reason or "unknown")
        tail = ""
        if kept.get("name"):
            # 원본의 datasource 정의를 그대로 옮겼으면 애플리케이션은 그 정의로 연결한다
            tail = (f"; the project's own datasource definition {kept.get('name')} ({kept.get('file', '')}) is "
                    "carried as written and is what the application connects with")
        items.append(QueueItem(component="datasource", reason=f"[DATASOURCE] {info.reason}: {why}; "
                               f"application.yml has no spring.datasource keys{tail}", source_path=info.source))
    elif not driver_coordinate(options, info)[0]:
        items.append(QueueItem(component="datasource",
                               reason=f"[DATASOURCE_DRIVER] vendor {info.vendor} has no JDBC driver coordinate in "
                                      "the conversion settings; no driver dependency was added",
                               source_path=info.source))
    if info.has_password:
        where = ", ".join(scan.password_files) or info.source
        if carried:
            # 옮긴 설정 파일은 값까지 원본 그대로다. 보고서가 길이를 잘라도 남도록 파일 목록을 맨 뒤에 둔다
            reason = ("[DATASOURCE_PASSWORD] application.yml does not hold the database password (it reads "
                      "${SPRING_DATASOURCE_PASSWORD:}); the carried bean and properties files keep their values as "
                      f"written; the password is written in {where}")
        else:
            reason = (f"[DATASOURCE_PASSWORD] a database password is written in {where}; it was not "
                      "carried over, application.yml reads ${SPRING_DATASOURCE_PASSWORD:}")
        items.append(QueueItem(component="datasource", reason=reason, source_path=info.source))
    return items


def _screen_check(inv: Inventory, out_root: Path, copied: list[tuple[str, str]], rejected: list[str],
                  copy_errors: list[str]) -> tuple[list[QueueItem], list[str]]:
    """원본의 화면 파일이 결과에 모두 있는지 복사한 뒤에 확인한다. (인수인계 항목, 보고서의 skipped 줄)을 반환한다.
    복사됐어야 하는데 결과에 없는 파일은 이유와 함께 인수인계 항목이 된다.
    ``WEB-INF`` 안에 있어서 일부러 복사하지 않은 정적 파일은 skipped 줄에만 남긴다."""
    target_of = dict(copied)
    refused = set(rejected)
    items: list[QueueItem] = []
    skipped: list[str] = []
    for rel in sorted(set(inv.jsp + inv.static)):
        if PurePosixPath(rel).suffix.lower() not in SCREEN_EXTENSIONS:
            continue
        if rel in refused:
            continue
        target = target_of.get(rel)
        if target is not None and (out_root / target).is_file():
            continue
        if target is not None:
            why = f"copied to {target} but not there any more"
        else:
            why = next((e[len(rel) + 2:] for e in copy_errors if e.startswith(rel + ": ")), "not copied")
        items.append(QueueItem(component=f"frontend::{rel}", reason=f"FRONTEND_MISSING {rel}: {why}",
                               source_path=rel))
    for rel in sorted(refused):
        skipped.append(f"{rel}: a static file inside WEB-INF, not copied (refused on purpose)")
    return items, skipped


def activity_sources(services: list[Any], java_files: list[str]) -> set[str]:
    """activity 형식 서비스가 이름으로 가리키는 프로젝트 클래스의 원본 경로를 반환한다.
    전환이 이 클래스들을 직접 바꾸므로 원본 클래스로 옮기지 않는다."""
    from sbmig.fwconvert.servicexml import _class_source, _JavaIndex
    index = _JavaIndex(java_files)
    out: set[str] = set()
    for svc in services:
        if getattr(svc, "dialect", "") != "activity":
            continue
        for act in svc.activities:
            if act.class_name.strip():
                src, _simple = _class_source(index, act.class_name)
                if src:
                    out.add(src)
    return out


def _declared(files: list[GeneratedFile]) -> set[str]:
    """생성한 pom이 이미 선언한 의존성을 모은다. 원본의 라이브러리를 옮길 때 같은 것을 두 번 선언하지 않게 한다."""
    # 생성한 pom들이 선언한 의존성의 g:a. 원본 라이브러리와 겹치면 생성한 선언이 이긴다
    from sbmig.fwconvert.owncarry import parse_pom
    out: set[str] = set()
    for f in files:
        if f.path == "pom.xml" or f.path.endswith("/pom.xml"):
            pom = parse_pom(f.text.encode("utf-8"), f.path)
            out |= {f"{d.group_id or pom.eff_group}:{d.artifact_id}" for d in pom.deps}
    return out


def _write_exact(out_root: Path, files: list[GeneratedFile]) -> list[str]:
    """옮긴 파일을 글자 그대로 UTF-8로 쓴다. 줄 끝도 바꾸지 않는다. 이미 있는 파일은 덮어쓰지 않는다.
    파일에 ``data`` 바이트가 있으면 글 대신 그 바이트를 쓴다."""
    errors: list[str] = []
    root = Path(out_root).resolve()
    for f in files:
        rel = str(f.path).replace("\\", "/")
        parts = rel.split("/")
        if not rel or rel.startswith("/") or ".." in parts or any(p in ("", ".") for p in parts):
            errors.append(f"{rel}: refused, the path leaves the output folder")
            continue
        target = root / rel
        try:
            if target.exists() or target.is_symlink():
                errors.append(f"{rel}: not written, the path exists already")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if root not in target.parent.resolve().parents and target.parent.resolve() != root:
                errors.append(f"{rel}: refused, the path leaves the output folder")
                continue
            data = getattr(f, "data", None)
            with open(target, "xb") as fh:
                fh.write(data if isinstance(data, (bytes, bytearray)) else str(f.text).encode("utf-8"))
        except OSError as e:
            errors.append(f"{rel}: cannot write ({e.strerror or e})")
    return errors


def accounted_files(inv: Inventory) -> frozenset[str]:
    """전환의 다른 부분이 입력으로 읽는 원본 파일의 경로를 반환한다. 서비스 XML, SQL 파일, mapper, JSP다.

    docs/INTERFACES.md "v2.1z-ec": the context carry's step for the other classpath files leaves these out without
    a row (the converters and the front-end copy account for them). Java sources are not listed: the step asks the
    class carry which ones it judged (``OwnCarry.java_sources``); a ``.java`` file outside its source folders is a
    classpath file like any other."""
    return frozenset([*inv.service_xml, *inv.sql, *inv.mapper, *inv.jsp])


def _carry_plan(src: Path, layout: Layout, options: ConvertOptions, rules: ConvertRules, scan: DatasourceScan,
                services: Any, inv: Inventory, skeleton: list[GeneratedFile], taken: list[str],
                withheld: Mapping[str, str] | None = None) -> tuple[Any, Any, Any, list[str], bool]:
    """원본의 클래스, 라이브러리, 빈 설정 가운데 옮길 것을 정한다. 파일은 쓰지 않는다.
    (OwnCarry, FrameworkTypes, ContextCarry, 오류 줄, 실패 여부)를 반환한다. 클래스 옮기기가 예외를 던지면 셋 다 None이다.

    ``withheld`` goes to ``owncarry.carry_own`` (not passed at all when empty, so a stand-in ``carry_own`` of a test
    keeps working); ``options.jar_file`` likewise, only when set (docs/INTERFACES.md "v2.1z-dy"). The failure flag
    is True when either carry raised; its one error line is in the error list."""
    from sbmig.fwconvert import ctxcarry
    from sbmig.fwconvert.owncarry import carry_own
    boot = layout.identity.modules.boot
    kw: dict[str, Any] = {"withheld": dict(withheld)} if withheld else {}
    words = backup_words(rules)
    if [w.lower() for w in words] != [w.lower() for w in BACKUP_WORDS]:
        # 회사가 낱말을 더했을 때만 넘긴다. 시험의 대역 carry_own도 그대로 쓸 수 있다
        kw["backup_words"] = words
    if options.jar_file is not None:
        # 함수가 있을 때만 넘긴다. 시험의 대역 carry_own도 그대로 쓸 수 있다
        kw["jar_file"] = options.jar_file
    if options.framework_match is not None:
        kw.update(framework_group=options.framework_group, family_prefixes=options.family_prefixes,
                  jar_reads=options.jar_reads)
    try:
        own, fw = carry_own(src, boot_module=boot, match=options.framework_match, prefixes=options.framework_packages,
                            name=rules.name, local_repo=Path(options.local_repo) if options.local_repo else None,
                            jar_bytes=options.jar_bytes, converted=activity_sources(services.services, inv.java),
                            taken=taken, generated_deps=_declared(skeleton), carry_rules=options.carry_rules,
                            bundled=options.bundled_jars, **kw)
    except Exception as e:  # noqa: BLE001 - 옮기기의 버그가 전환을 멈추게 하지 않는다
        return None, None, None, [f"carry: own classes were not carried ({type(e).__name__}: {e})"], True
    failed = False
    try:
        # 생성한 애플리케이션 클래스가 있는 패키지를 알려 준다. 그 클래스의 스캔이 이 패키지 아래를 등록한다
        # 회사가 백업 낱말을 더했을 때만 넘긴다. 시험의 대역 carry_context도 그대로 쓸 수 있다
        ctx_kw: dict[str, Any] = {"backup_words": kw["backup_words"]} if "backup_words" in kw else {}
        # 변환기와 화면 복사가 읽는 파일은 classpath 폴더의 그 밖의 파일로 옮기지 않는다. 있을 때만 넘긴다
        accounted = accounted_files(inv)
        if accounted:
            ctx_kw["accounted"] = accounted
        ctx = ctxcarry.carry_context(src, own, fw, scan, boot_module=boot,
                                     taken=frozenset(taken) | frozenset(own.carried.values()), rules=None,
                                     app_package=layout.pkg, **ctx_kw)
    except Exception as e:  # noqa: BLE001
        from sbmig.fwconvert.carry import ContextCarry
        ctx = ContextCarry(errors=[f"carry: the bean definition files were not carried ({type(e).__name__}: {e})"])
        failed = True
    return own, fw, ctx, list(own.errors) + list(ctx.errors), failed


def _carry(src: Path, out: Path, layout: Layout, options: ConvertOptions, rules: ConvertRules, scan: DatasourceScan,
           services: Any, inv: Inventory, skeleton: list[GeneratedFile], taken: list[str], tops: list[str],
           result: ConvertResult, database: bool = True) -> tuple[list[GeneratedFile], list[str], list[str]]:
    """원본의 클래스, 라이브러리, 빈 설정을 옮길 내용을 정하고 쓴다. 옮긴 것을 반영한 뼈대를 반환한다.
    (뼈대, 오류 줄, skipped 줄)을 반환한다. 옮기다 예외가 나면 오류 한 줄을 남기고 옮기지 않은 뼈대를 반환한다."""
    own, fw, ctx, errors, _failed = _carry_plan(src, layout, options, rules, scan, services, inv, skeleton, taken)
    if own is None:
        return skeleton, errors, []
    result.own, result.framework_types, result.context = own, fw, ctx
    errors += _write_exact(out, own.files)
    errors += _write_exact(out, ctx.files)
    new = generate_skeleton(layout, options, scan.info, rules, tops, imports=list(ctx.imports),
                            libraries=list(own.deps), database=database)
    return new, errors, list(own.skipped) + list(ctx.skipped)


@dataclass
class _Stages:
    """전환의 앞 단계들이 만든 것. 출력 폴더에 쓰기 전의 상태다."""
    inv: Inventory
    layout: Layout
    mapped: Any
    services: Any
    api_map: Any
    resources: list[Any]
    files: list[GeneratedFile]
    queue: list[QueueItem]
    scan: DatasourceScan
    tops: list[str]
    loose: list[str]
    option_errors: list[str]
    skeleton: list[GeneratedFile]
    front: list[str]
    forced: bool = False
    # False면 뼈대에 JDBC와 MyBatis 스타터를 넣지 않는다. 강제 전환에 mapper도 datasource도 없는 경우다
    database: bool = True


def _nothing_to_carry(src: Path, inv: Inventory) -> bool:
    """JSP와 정적 파일이 없고 옮기기가 살펴볼 자바 소스도 없으면 True를 반환한다.
    True면 ``options.force``로 전환을 강제해도 옮길 것이 없으므로 전환하지 않는다."""
    from sbmig.fwconvert.owncarry import has_java_sources
    return not inv.jsp and not inv.static and not has_java_sources(src)


def nothing_to_carry(src_root: Path, rules: ConvertRules, ignored_dirs: Iterable[str] = ()) -> bool:
    """강제 전환이 이 트리를 "옮길 것이 없음"으로 건너뛸지 반환한다. 아무것도 쓰지 않고 예외를 던지지 않는다.
    전환할 서비스와 SQL 문이 없고, 옮길 자바 소스와 화면 파일도 없을 때만 True다.
    판단하지 못하면 False를 반환한다. 옮길 것이 없다고 잘못 말하지 않는다.

    The same decision as ``convert_project`` with ``ConvertOptions.force`` (``_stages``): it runs the inventory and,
    only when that finds nothing to carry, the read-only converter stages up to the gate. Bounded like the
    converters' readers (``scan_tree``, ``has_java_sources``); for the dry run of a forced conversion.
    ``ignored_dirs`` = what the real run passes as ``ConvertOptions.ignored_dirs``."""
    if ignored_dirs:
        with ignoring(src_root, ignored_dirs):
            return nothing_to_carry(src_root, rules)
    try:
        src = Path(src_root)
        if not src.is_dir():
            return False
        inv = scan_tree(src, rules)
        if not _nothing_to_carry(src, inv):
            return False
        st, _early = _stages(src, rules, ConvertOptions(source_name="project", force=True))
        return st is None
    except Exception:  # noqa: BLE001 - 모르면 옮길 것이 없다고 말하지 않는다
        return False


def _stages(src: Path, rules: ConvertRules, options: ConvertOptions) -> tuple[_Stages | None, ConvertResult | None]:
    """출력 폴더에 쓰기 전까지의 전환 단계를 실행한다. 전환할 것이 없으면 (None, 반환할 결과)다.
    ``options.force``면 서비스와 SQL 문이 없어도 이어 간다. 옮길 자바 소스와 화면 파일도 없을 때만 멈춘다."""
    inv = scan_tree(src, rules)
    identity = derive_identity(options.source_name, rules, domain=options.domain, override=options.override)
    layout = Layout(identity)
    mapped = convert_mappers(src, inv.sql, inv.mapper, layout, rules)
    index = MapperIndex(mapped.mappers)
    services = decompose_services(src, inv.service_xml, inv.java, index, rules)
    # 변환기가 실제로 읽은 것이 없으면 전환하지 않는다. 복사할 MyBatis mapper만 있는 것은 프레임워크 프로젝트가 아니다
    activity_services = [d for d in services.services if d.dialect == "activity" and d.activities]
    converted_statements = sum(len(m.statements) for m in mapped.mappers if m.origin == "converted")
    forced = not activity_services and not converted_statements
    if forced and (not options.force or _nothing_to_carry(src, inv)):
        return None, ConvertResult(errors=inv.errors + mapped.errors + services.errors)
    front = inv.jsp + inv.static
    api_map = extract_api_map(src, rules, front)
    resources = build_resources(services.services, index, api_map, rules)
    files: list[GeneratedFile] = list(mapped.files)
    queue: list[QueueItem] = risk_queue(inv.components, src, rules) + list(services.queue)
    for res in resources:
        made, items = generate_resource(res, layout, rules)
        files += made
        queue += items
    scan = scan_datasource(src, inv.db_config, rules)
    tops, loose = static_tops(inv, rules)
    option_errors = check_options(options, scan.info)
    database = not (forced and not mapped.mappers and not scan.info.configured)
    skeleton = generate_skeleton(layout, options, scan.info, rules, tops, database=database)
    return _Stages(inv, layout, mapped, services, api_map, resources, files, queue, scan, tops, loose, option_errors,
                   skeleton, front, forced, database), None


def _page_reserved(files: list[GeneratedFile]) -> list[str]:
    """먼저 생성한 자바 클래스의 이름을 모은다. 화면 컨트롤러가 같은 이름을 쓰지 않게 한다."""
    return [PurePosixPath(f.path).stem for f in files if f.path.endswith(".java")]


def _copy_plan(src_root: Path, out_root: Path, layout: Layout, rules: ConvertRules,
               files: list[str]) -> list[tuple[str, str]]:
    """프론트엔드 복사가 만들 (원본 경로, 대상 경로) 목록을 복사하지 않고 구한다.
    대상 자리에는 빈 파일을 만들어 실제 복사와 같은 겹침 판단을 받는다. 원본은 열어 보기만 한다.

    Mirrors ``frontcopy.copy_frontend`` decision by decision (same candidates, kinds, WEB-INF refusal, target rule,
    case-insensitive collisions, the source-inside-root and regular-file checks, a readable source, an exclusive
    create of the target). The recarry equality test pins that both give the same list."""
    candidates = copy_order(sorted({c for c in (_clean_rel(rel) for rel in files) if c is not None}), rules)
    static_dir = layout.static_dir.strip("/")
    taken: dict[str, str] = {}
    out: list[tuple[str, str]] = []
    for rel in candidates:
        kind = file_kind(rel, rules)
        if kind is None:
            continue
        parts = rel.split("/")
        if kind == "static" and any(p.upper() == "WEB-INF" for p in parts[:-1]):
            continue
        inner = target_rel(rel, rules)
        target = f"{static_dir}/{inner}" if static_dir else inner
        dest = out_root / target
        if not inner or not _inside(dest, out_root):
            continue
        key = target.lower()
        if key in taken:
            continue
        src = src_root / rel
        if not _inside(src, src_root):
            continue
        try:
            if not is_regular(src):
                continue
            with open(src, "rb") as fh:
                fh.read(1)
        except OSError:
            continue
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            with open(dest, "xb"):
                pass
        except OSError:
            continue
        taken[key] = rel
        out.append((rel, target))
    return out


@dataclass
class Recarry:
    """전환 코드로 다시 계산한 옮기기 결과. 결과 폴더에는 아무것도 쓰지 않는다."""
    result: ConvertResult                       # own, context, framework_types, identity, datasource만 채운다
    skeleton: list[GeneratedFile] = field(default_factory=list)  # 옮긴 것을 반영해 다시 만든 뼈대
    boot_module: str = ""
    errors: list[str] = field(default_factory=list)              # 다시 계산하지 못한 이유. 비어 있으면 성공이다
    # 생성한 파일과 복사할 프론트엔드 파일이 차지하는 결과 경로. 옮기기가 받은 taken과 같다
    taken: frozenset[str] = frozenset()


def recarry(src_root: Path, rules: ConvertRules, options: ConvertOptions, *, scratch: Path,
            withheld: Mapping[str, str] | None = None) -> Recarry:
    """``convert_project``가 그 트리에서 계산할 옮기기 결과와 뼈대를 다시 계산해 반환한다. 결과 폴더는 만들지 않는다.
    ``scratch``는 없는 폴더여야 한다. 이 함수가 만들고 끝날 때 지운다. 그 밖에는 아무것도 쓰지 않는다.
    ``withheld``의 클래스는 주어진 이유로 옮기지 않는다. 예외를 던지지 않고 실패는 ``errors``에 남긴다.

    Errors (the caller treats any as "recarry failed"): ``scratch`` exists or cannot be made, nothing to convert
    (with ``options.force``: nothing to carry, same sentence), the carry switched off, a raise in either carry, any other exception. The carry's own error lines (a file too large,
    the walk cap) stay in ``result.errors`` as ``convert_project`` reports them."""
    src = Path(src_root)
    scratch = Path(scratch)
    rec = Recarry(result=ConvertResult())
    try:
        if os.path.lexists(scratch):
            rec.errors.append("recarry: the scratch folder exists already")
            return rec
        scratch.mkdir(parents=True)
    except OSError as e:
        rec.errors.append(f"recarry: cannot create the scratch folder ({e.__class__.__name__})")
        return rec
    try:
        with ignoring(src, options.ignored_dirs):
            _recarry_into(src, run_rules(src, rules, options), options, scratch / "out", withheld, rec)
    except Exception as e:  # noqa: BLE001 - 다시 계산하다 난 오류는 실패로 돌려준다
        rec.result.own = None
        rec.errors.append(f"recarry: stopped ({e.__class__.__name__}: {e})")
    finally:
        # 이 함수가 만든 scratch 폴더만 지운다
        try:
            shutil.rmtree(scratch)
        except OSError as e:
            rec.errors.append(f"recarry: the scratch folder could not be removed ({e.__class__.__name__})")
    return rec


def _recarry_into(src: Path, rules: ConvertRules, options: ConvertOptions, out: Path,
                  withheld: Mapping[str, str] | None, rec: Recarry) -> None:
    """``recarry``의 실제 계산을 하고 결과를 ``rec``에 채운다. 임시 폴더 ``out``은 이 함수가 만든다.
    ``convert_project``와 같은 순서로 실행해야 첫 전환과 비교할 수 있는 결과가 나온다.
    옮기기를 꺼 두었거나 전환할 것이 없으면 ``rec.errors``에 이유를 남기고 끝낸다."""
    if not options.carry_own:
        rec.errors.append("recarry: the carry is switched off (ConvertOptions.carry_own)")
        return
    if not options.force and not has_convertible(src, rules):
        rec.errors.append("recarry: nothing to convert in the tree")
        return
    st, early = _stages(src, rules, options)
    if st is None:
        rec.errors.append("recarry: nothing to convert in the tree")
        rec.result.errors = list(early.errors if early is not None else [])
        return
    result = rec.result
    result.converted = True
    result.forced = st.forced
    result.identity = st.layout.identity
    result.datasource = st.scan.info
    rec.boot_module = st.layout.identity.modules.boot
    out.mkdir()
    write_generated(out, st.files)
    copied = _copy_plan(src, out, st.layout, rules, st.front)
    static = st.layout.static_dir + "/"
    jsps = sorted(t[len(static):] for _, t in copied if t.startswith(static) and t.endswith(".jsp"))
    pages = generate_page_controllers(st.api_map, jsps, st.layout, rules,
                                      reserved=_page_reserved(st.files + st.skeleton))
    taken = [f.path for f in st.files + pages.files + st.skeleton] + [t for _, t in copied]
    rec.taken = frozenset(taken)
    own, fw, ctx, errors, failed = _carry_plan(src, st.layout, options, rules, st.scan, st.services, st.inv,
                                               st.skeleton, taken, withheld)
    result.errors = list(errors)
    if failed:
        rec.errors.extend(e for e in errors if e.startswith("carry: "))
    if own is None:
        return
    result.own, result.framework_types, result.context = own, fw, ctx
    result.skipped = list(own.skipped) + list(ctx.skipped)
    rec.skeleton = generate_skeleton(st.layout, options, st.scan.info, rules, st.tops, imports=list(ctx.imports),
                                     libraries=list(own.deps), database=st.database)


# 읽지 않은 모듈 복사본 폴더마다 보고서의 skipped에 남기는 줄
STRAY_LINE = "{folder}: a copy of a module of this project (its pom has the same coordinates), not read"


def convert_project(src_root: Path, out_root: Path, rules: ConvertRules, options: ConvertOptions) -> ConvertResult:
    """원본 프로젝트를 읽어 생성한 Spring Boot 프로젝트를 ``out_root``에 쓰고 요약을 반환한다.
    원본 폴더에는 쓰지 않는다. 출력 폴더가 비어 있지 않거나 원본 안에 있으면 아무것도 쓰지 않고 오류를 남긴다.
    전환할 서비스와 SQL 문이 없으면 ``converted``가 False이고 출력 폴더는 건드리지 않는다.
    ``options.force``면 그래도 전환한다. 옮길 자바 소스와 화면 파일도 없을 때만 전환하지 않는다.
    옵션에 Boot 버전이나 MyBatis 스타터 버전이 없으면 pom 없이 나머지만 쓰고 오류에 남긴다.
    ``options.ignored_dirs``의 폴더는 어느 단계도 읽지 않고, 폴더마다 ``skipped`` 줄 하나를 남긴다."""
    with ignoring(src_root, options.ignored_dirs):
        result = _convert_project(Path(src_root), Path(out_root), rules, options)
    if result.converted:
        result.skipped = [STRAY_LINE.format(folder=d) for d in options.ignored_dirs] + result.skipped
    return result


def _convert_project(src: Path, out: Path, rules: ConvertRules, options: ConvertOptions) -> ConvertResult:
    """``convert_project``의 본체. 원본을 읽고, 생성한 파일과 복사한 파일을 쓰고, 결과 요약을 만든다."""
    result = ConvertResult()
    problem = _out_root_problem(src, out)
    if problem:
        result.errors.append(problem)
        return result
    # 프레임워크의 SQL 파일이나 activity 형식 서비스가 없으면 전환하지 않는다. 출력 폴더도 만들지 않는다
    if not options.force and not has_convertible(src, rules):
        return result
    # 트리의 웹 루트 이름을 이번 전환의 규칙에 더한다. 모든 단계가 같은 규칙을 읽는다
    rules = run_rules(src, rules, options)
    st, early = _stages(src, rules, options)
    if st is None:
        return early if early is not None else ConvertResult()
    inv, layout, mapped, services, api_map = st.inv, st.layout, st.mapped, st.services, st.api_map
    resources, files, queue, scan, tops, loose = st.resources, st.files, st.queue, st.scan, st.tops, st.loose
    option_errors, skeleton, front = st.option_errors, st.skeleton, st.front
    result.converted = True
    result.forced = st.forced
    result.identity = layout.identity
    datasource: DatasourceInfo = scan.info
    result.datasource = datasource
    if options.carry_own:
        # 옮기기가 켜져 있으면 뼈대는 옮길 것을 정한 뒤에 다시 만들어 쓴다
        write_errors = write_generated(out, files)
    else:
        files += skeleton
        write_errors = write_generated(out, files)

    copied = copy_frontend(src, out, layout, rules, front)
    moved = fix_jsp_paths(out, layout, rules, copied.copied)
    ajax = transform_ajax(out, layout, rules)
    static = layout.static_dir + "/"
    jsps = sorted(t[len(static):] for _, t in copied.copied if t.startswith(static) and t.endswith(".jsp"))
    pages = generate_page_controllers(api_map, jsps, layout, rules,
                                      reserved=_page_reserved(files + (skeleton if options.carry_own else [])))
    page_errors = write_generated(out, pages.files)
    all_files = files + pages.files

    carry_errors: list[str] = []
    carry_skipped: list[str] = []
    if options.carry_own:
        taken = [f.path for f in all_files + skeleton] + [t for _, t in copied.copied]
        skeleton, carry_errors, carry_skipped = _carry(src, out, layout, options, rules, scan, services, inv,
                                                       skeleton, taken, tops, result, st.database)
        write_errors += write_generated(out, skeleton)
        files += skeleton
        all_files = files + pages.files
    queue += moved.queue + ajax.queue + ajax_targets_without_controller(ajax.services, resources, rules)
    missing, refused = _screen_check(inv, out, copied.copied, copied.rejected_web_inf, copied.errors)
    queue += missing + _datasource_queue(scan, options, settings_carried(result.context),
                                         getattr(result.context, "datasource_kept", None) or {})
    clashes = duplicate_mappings(all_files)

    result.errors = (option_errors + clashes + inv.errors + mapped.errors + services.errors + write_errors
                     + copied.errors + moved.errors + ajax.errors + page_errors + scan.notes + carry_errors)
    result.queue = queue
    result.unexposed = unexposed_endpoints(resources, rules)
    # 주소가 아예 없는 메서드도 함께 남긴다. 앞에 붙인 말로 두 경우를 구별한다
    result.unexposed += [f"no address: {line}" for line in unreachable_methods(resources, rules)]
    result.skipped = (scan_skipped(src, rules, front) + refused
                      + [f"{rel}: lands at the top of the static folder; no resource handler serves it" for rel in loose]
                      + [f"page: {s}" for s in pages.skipped] + carry_skipped)
    failed = {e.split(":", 1)[0] for e in write_errors + page_errors}
    java = {f.path for f in all_files if f.path.endswith(".java") and f.path not in failed}
    result.counts = {
        "services": len(services.services),
        "mappers": len(mapped.mappers),
        "statements": sum(len(m.statements) for m in mapped.mappers),
        "resources": len(resources),
        "java_files": len(java),
        "jsp": copied.by_kind.get("jsp", 0),
        "static": copied.by_kind.get("static", 0),
        "js_rewritten": len(ajax.files_transformed),
        "pages": len(pages.files),
        "queue": len(queue),
    }
    return result
