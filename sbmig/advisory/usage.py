"""프로젝트가 권고 라이브러리를 어떻게 쓰는지 실행이 끝난 트리에서 읽고, 보고서에 넣을 문장을 만드는 모듈.
권고 항목에 usage 절이 있을 때만 쓴다.

Contract: docs/INTERFACES.md "v2.1z-eg". The case is read with the one scanner
`sbmig.analyze.framework_libs.adapter_uses` (its caps, budgets and hostile-file rules), asked twice: the
adapter package and the library package. `usage_case` decides:

- `adapter`: a file names the adapter package (an incomplete scan adds the `partial` sentence);
- `unknown`: the coarse pass (`mention_scan`, K3) found the adapter package in an `*.xml` outside comments or in a
  `mention_globs` file where the precise scan cannot read it (`mention` sentence, `incomplete` holds
  `adapter-mentioned`); or the adapter scan was incomplete and found nothing (H2), or the library scan or the
  Spring Boot evidence could not be completed while nothing was found; the files that name the library are still
  listed;
- `direct`: no adapter (complete scan), a file names the library; the `auto` sentence follows when the
  project was a Spring Boot application as uploaded and has Spring Boot's own evidence (H1);
- `declared`: neither; the `auto` sentence replaces the `declared` one when Spring Boot's evidence is there.

A list whose scan hit a cap (`file-cap`, `byte-cap`) ends "and more" / 「 등」 without a number (`capped`, K5).
Spring Boot's evidence (only for a project uploaded below Spring Boot 3 or on an unknown version, K2): a file of
`config_files` in a classpath folder, or a settings file (the same name
globs as the leftover scan) with a key of `auto_settings`. Key NAMES only: a setting's value is read into
memory to find the key and never kept. A tree that cannot be read gives no record at all (None).
`apply_usage` fills `AdvisoryFinding.usage` and returns the journal records; it never raises.
"""
from __future__ import annotations

import fnmatch
import os
import logging
import posixpath
from typing import Any, Iterable, Optional

from sbmig.core.models import USAGE_FILES_KEPT, AdvisoryUsage, AdvisoryUsageSpec

log = logging.getLogger("sbmig.advisory")

CLASSPATH_DIRS = ("src/main/resources", "WEB-INF/classes")          # 클래스패스 루트로 보는 폴더
SETTINGS_SUBDIRS = ("", "config")                                     # 설정 파일을 읽는 클래스패스 안 폴더
AUTO_MAX_FILES = 2000                                                 # Spring Boot 근거로 읽는 설정 파일 수의 상한
CONVERSION_FLAGS = ("framework-converted", "convert-forced")
CONVERSION_ABORT = "aborted:convert"


def boot_below_3(version: Any) -> bool:
    """올린 그대로의 Spring Boot 버전이 3보다 낮거나 알 수 없으면 True를 반환한다. 버전은 글자로 읽고 짐작하지 않는다.
    숫자로 시작하지 않는 값(속성 식 ``${...}``, 빈 값)은 알 수 없는 버전이다."""
    text = str(version or "").strip()
    head = text.split(".", 1)[0]
    if not head.isdigit():
        return True
    return int(head) < 3


def boot_app(profile: Any, flags: Iterable[str] = ()) -> bool:
    """올린 그대로의 프로젝트가 Spring Boot 3보다 낮은(또는 버전을 모르는) Spring Boot 애플리케이션이면 True를 반환한다.
    전환한 실행은 아니다.

    `profile.case_type` is `spring_boot` and `profile.spring_boot_version` passes `boot_below_3`, or `msa` with a
    `spring_boot` service whose own `spring_boot_version` passes it. A plain Spring project (`spring_legacy`), a
    project uploaded on Spring Boot 3 or later, and a conversion's source (the run's flags name the conversion)
    are not. Contract docs/INTERFACES.md "v2.1z-eg" (K2)."""
    fl = [str(x) for x in flags or []]
    if any(x in CONVERSION_FLAGS or x.startswith(CONVERSION_ABORT) for x in fl):
        return False
    case = str(getattr(getattr(profile, "case_type", None), "value", getattr(profile, "case_type", "")) or "")
    if case == "spring_boot":
        return boot_below_3(getattr(profile, "spring_boot_version", None))
    if case == "msa":
        return any(str(getattr(getattr(s, "case_type", None), "value", "")) == "spring_boot"
                   and boot_below_3(getattr(s, "spring_boot_version", None))
                   for s in getattr(profile, "services", None) or [])
    return False


def _in_classpath(rel: str, subdirs: Iterable[str] = ("",)) -> bool:
    """파일이 클래스패스 루트 폴더(``CLASSPATH_DIRS``)나 그 아래 ``subdirs`` 폴더에 바로 들어 있는지 확인한다.
    Spring Boot는 클래스패스에 있는 설정 파일만 읽는다. 다른 폴더의 같은 이름 파일을 근거로 세지 않으려고 쓴다."""
    d = posixpath.dirname(rel)
    for root in CLASSPATH_DIRS:
        for sub in subdirs:
            want = f"{root}/{sub}" if sub else root
            if d == want or d.endswith("/" + want):
                return True
    return False


def _regular(path: Any) -> bool:
    """링크가 아닌 일반 파일이면 True를 반환한다. 파일 정보를 읽지 못하면 False다."""
    import stat
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def _key_hit(key: str, names: Iterable[str]) -> bool:
    """설정 키가 권고 항목의 ``auto_settings``에 있는 이름인지 확인한다.
    ``.``으로 끝나는 이름은 접두어로 비교하고, 나머지는 키 전체가 같아야 한다."""
    for n in names:
        if (n.endswith(".") and key.startswith(n)) or key == n:
            return True
    return False


def auto_evidence(ws: Any, spec: AdvisoryUsageSpec) -> tuple[list[str], str]:
    """Spring Boot가 스스로 어댑터를 만드는 근거 파일을 찾아 (파일 목록, 확인하지 못한 이유)로 반환한다. 예외를 던지지 않는다.
    설정 파일은 키 이름만 본다. 값은 어디에도 남기지 않는다."""
    from pathlib import Path

    from sbmig.analyze.framework_libs import _candidates, _root
    from sbmig.analyze.leftovers import SETTINGS_GLOBS, property_keys
    from sbmig.fwupgrade.contextxml import read_xml_bytes
    found: list[str] = []
    why: list[str] = []
    root = _root(ws)
    if root is None:
        return [], "unreadable-tree"
    try:
        for name in spec.config_files:
            for rel in _candidates(ws, name):
                if posixpath.basename(rel) == name and _in_classpath(rel) and _regular(Path(root) / rel):
                    found.append(rel)
        if spec.auto_settings:
            seen = 0
            for glob in SETTINGS_GLOBS:
                for rel in _candidates(ws, glob):
                    if not fnmatch.fnmatchcase(posixpath.basename(rel), glob) or not _in_classpath(rel, SETTINGS_SUBDIRS):
                        continue
                    seen += 1
                    if seen > AUTO_MAX_FILES:
                        why.append("file-cap")
                        break
                    data, problem = read_xml_bytes(Path(root) / rel, None)
                    if data is None:
                        if problem in ("cannot-read", "too-large"):
                            why.append(problem)
                        continue
                    keys = property_keys(rel, data.decode("utf-8", "replace"))
                    del data
                    if any(_key_hit(k, spec.auto_settings) for k in keys):
                        found.append(rel)
    except Exception as e:  # noqa: BLE001 - 검사가 실행을 멈추면 안 된다
        log.warning("usage: Spring Boot evidence scan stopped: %s", type(e).__name__)
        why.append(f"error:{type(e).__name__}")
    return sorted(dict.fromkeys(found)), ",".join(dict.fromkeys(why))


MENTION_MAX_FILES = 4000                    # 거친 검사가 읽는 파일 수의 상한
MENTION_MAX_BYTES = 64 * 1024 * 1024        # 거친 검사가 읽는 바이트의 상한
MENTION_FILE_KB = 16 * 1024                 # 거친 검사가 읽는 파일 하나의 크기 상한(KB). 넘는 파일은 읽지 않는다
MENTIONED = "adapter-mentioned"             # 어댑터 이름만 찾은 경우에 incomplete에 넣는 표시


def outside_xml_comments(data: bytes, needle: bytes) -> bool:
    """XML 주석 밖에 ``needle``이 있으면 True를 반환한다. 파일 크기에 비례하는 시간만 쓴다.
    끝나지 않은 주석은 파일 끝까지 주석으로 본다. CDATA 구역은 글이다. 그 안의 ``<!--``는 주석을 열지 않고,
    끝나지 않은 CDATA는 파일 끝까지 글이다.

    One left-to-right loop: whichever of `<!--` / `<![CDATA[` comes first is taken; the next position of each
    opener is searched again only when the loop has passed it, so every byte is looked at a bounded number of
    times."""
    i, n = 0, len(data)
    nxt_comment = nxt_cdata = -2                    # -2: 아직 찾지 않았다. -1: 더 없다
    while i < n:
        if nxt_comment != -1 and nxt_comment < i:
            nxt_comment = data.find(b"<!--", i)
        if nxt_cdata != -1 and nxt_cdata < i:
            nxt_cdata = data.find(b"<![CDATA[", i)
        opens = [x for x in (nxt_comment, nxt_cdata) if x >= 0]
        start = min(opens) if opens else -1
        end = n if start < 0 else start
        if data.find(needle, i, end) >= 0:
            return True
        if start < 0:
            return False
        if start == nxt_cdata:
            close = data.find(b"]]>", start + 9)
            stop = n if close < 0 else close
            if data.find(needle, start + 9, stop) >= 0:
                return True                         # CDATA 안은 글이다
            if close < 0:
                return False
            i = close + 3
            continue
        close = data.find(b"-->", start + 4)
        if close < 0:
            return False
        i = close + 3
    return False


def mention_scan(ws: Any, spec: AdvisoryUsageSpec) -> tuple[list[str], str]:
    """정밀 검사가 읽지 못하는 곳에서 어댑터 패키지 이름을 찾아 (파일 목록, 끝까지 보지 못한 이유)로 반환한다.
    ``*.xml``은 주석 밖의 이름만, ``mention_globs`` 파일은 어디에 있든 본다. ``*.java``는 보지 않는다. 예외를 던지지 않는다.

    Own caps (`MENTION_MAX_FILES`, `MENTION_MAX_BYTES`, `MENTION_FILE_KB` per file); links and non-regular files
    are not read (`read_xml_bytes`); paths only are kept."""
    from pathlib import Path

    from sbmig.analyze.framework_libs import _candidates, _root
    from sbmig.fwupgrade.contextxml import read_xml_bytes
    root = _root(ws)
    if root is None:
        return [], "unreadable-tree"
    needle = spec.adapter_package.encode("ascii")
    found: list[str] = []
    why: list[str] = []
    files, nbytes = MENTION_MAX_FILES, MENTION_MAX_BYTES
    rules = {"files.max_xml_kb": MENTION_FILE_KB}
    try:
        rels: dict[str, bool] = {}
        for rel in _candidates(ws, "*.xml"):
            if rel.endswith(".xml"):
                rels.setdefault(rel, True)
        for glob in spec.mention_globs:
            for rel in _candidates(ws, glob):
                if fnmatch.fnmatchcase(posixpath.basename(rel), glob) and not rel.lower().endswith(".java"):
                    rels.setdefault(rel, False)
        for rel, is_xml in sorted(rels.items()):
            if files <= 0:
                why.append("file-cap")
                break
            path = Path(root) / rel
            try:
                size = os.lstat(path).st_size
            except OSError:
                why.append("cannot-read")
                continue
            if size > nbytes:
                why.append("byte-cap")
                break
            files -= 1
            data, problem = read_xml_bytes(path, rules)
            if data is None:
                if problem in ("cannot-read", "too-large"):
                    why.append(problem)
                continue
            nbytes -= len(data)
            if needle not in data:
                continue
            if outside_xml_comments(data, needle) if is_xml else True:
                found.append(rel)
    except Exception as e:  # noqa: BLE001 - 검사가 실행을 멈추면 안 된다
        log.warning("usage: mention scan stopped: %s", type(e).__name__)
        why.append(f"error:{type(e).__name__}")
    return found, ",".join(dict.fromkeys(why))


CAPS = ("file-cap", "byte-cap")


def _capped(why: str) -> bool:
    """검사가 파일 수나 바이트 상한에 걸려 멈췄는지 확인한다.
    True면 파일 목록이 전부가 아니므로, 보고서 문장에서 나머지 개수 대신 「등」으로 끝낸다."""
    return any(x in CAPS for x in str(why or "").split(","))


def _join(*parts: str) -> str:
    """여러 검사가 남긴 「끝까지 확인하지 못한 이유」를 쉼표로 이어 하나로 합친다. 같은 이유는 한 번만 넣는다."""
    return ",".join(dict.fromkeys(x for p in parts for x in str(p or "").split(",") if x))


def usage_case(ws: Any, spec: AdvisoryUsageSpec, *, boot: bool = False, as_left: bool = False,
               **caps: int) -> Optional[AdvisoryUsage]:
    """프로젝트 트리에서 권고 라이브러리를 쓰는 방식을 읽어 기록을 만든다. 트리를 읽을 수 없으면 None이다. 예외를 던지지 않는다.
    ``boot``는 올린 그대로의 프로젝트가 Spring Boot 애플리케이션인지다. ``caps``는 검사기의 상한(시험용)이다."""
    from sbmig.analyze.framework_libs import adapter_uses
    try:
        a = adapter_uses(ws, spec.adapter_package, **caps)
        if "unreadable-tree" in a.incomplete.split(",") and not a.found:
            return None
        lib = adapter_uses(ws, spec.library_package, **caps)
        auto, auto_why = auto_evidence(ws, spec) if boot and (spec.config_files or spec.auto_settings) else ([], "")
        mention, mention_why = ([], "") if a.found else mention_scan(ws, spec)
    except Exception as e:  # noqa: BLE001 - 보고서는 이 기록 없이도 쓴다
        log.warning("usage: scan stopped: %s", type(e).__name__)
        return None
    lib_files = sorted(lib.java + lib.xml)
    if a.found:
        case, incomplete = "adapter", a.incomplete
    elif mention:
        case, incomplete = "unknown", _join(MENTIONED, a.incomplete, lib.incomplete)
    elif a.incomplete:
        case, incomplete = "unknown", _join(a.incomplete, lib.incomplete)
    elif lib.found:
        case, incomplete = "direct", _join(lib.incomplete, auto_why)
    elif lib.incomplete or (auto_why and not auto):
        case, incomplete = "unknown", _join(lib.incomplete, auto_why)
    else:
        case, incomplete = "declared", auto_why
    if case == "adapter":
        auto = []                                   # 어댑터를 쓰는 경우에는 Spring Boot 문장을 붙이지 않는다
    counts = {"adapter_java": len(a.java), "adapter_xml": len(a.xml), "library_java": len(lib.java),
              "library_xml": len(lib.xml), "auto_files": len(auto), "mention_files": len(mention)}
    capped = [name for name, why in (("adapter", a.incomplete), ("library", lib.incomplete), ("auto", auto_why),
                                     ("mention", mention_why)) if _capped(why)]
    u = AdvisoryUsage(case=case, adapter_java=a.java[:USAGE_FILES_KEPT], adapter_xml=a.xml[:USAGE_FILES_KEPT],
                      library_java=lib.java[:USAGE_FILES_KEPT], library_xml=lib.xml[:USAGE_FILES_KEPT],
                      auto_files=auto[:USAGE_FILES_KEPT], mention_files=mention[:USAGE_FILES_KEPT], counts=counts,
                      incomplete=incomplete, mention_incomplete=mention_why, capped=capped, as_left=as_left)
    u.text = usage_text(u, spec, "en", lib_files)
    u.text_ko = usage_text(u, spec, "ko", lib_files)
    return u


def files_text(paths: list[str], total: int, lang: str = "en", capped: bool = False) -> str:
    """파일 목록을 코드 스팬으로 이어 쓴다. ``MAX_SHOWN``개를 넘으면 나머지 수를 붙인다.
    검사가 상한에 걸렸으면 수는 믿을 수 없으므로 수 없이 "and more" / 「 등」을 붙인다."""
    from sbmig.analyze.framework_libs import MAX_SHOWN, _span
    shown = ", ".join(_span(p) for p in paths[:MAX_SHOWN])
    if capped:
        return shown + (" 등" if lang == "ko" else " and more")
    more = max(total, len(paths)) - len(paths[:MAX_SHOWN])
    if more <= 0:
        return shown
    return shown + (f" 외 {more}개" if lang == "ko" else f" and {more} more")


def usage_text(u: AdvisoryUsage, spec: AdvisoryUsageSpec, lang: str = "en",
               lib_files: Optional[list[str]] = None) -> str:
    """프로젝트가 권고 라이브러리를 어떻게 쓰는지 설명하는 문장을 ``lang``으로 만든다. 보고서의 권고 항목에 들어간다.
    문구는 권고 항목의 usage 절에서 가져오고, ``u.case``에 따라 고른다.
    사용 방식이나 언급된 파일을 찾았지만 검사를 끝까지 못 했으면 일부만 확인했다는 문장을 덧붙인다.
    ``lib_files``는 라이브러리를 쓰는 파일의 전체 목록이다. 없으면 기록에 남은 목록을 쓴다."""
    c = u.counts or {}
    lib = lib_files if lib_files is not None else sorted(u.library_java + u.library_xml)
    lib_total = int(c.get("library_java", len(u.library_java))) + int(c.get("library_xml", len(u.library_xml)))

    capped = set(u.capped or [])

    def put(key: str, paths: Optional[list[str]] = None, total: int = 0, kind: str = "") -> str:
        text = spec.text(key, lang)
        if paths is None:
            return text
        return text.replace("{files}", files_text(paths, total, lang, kind in capped))

    mentioned = u.case == "unknown" and bool(u.mention_files)
    out: list[str] = []
    if u.case == "adapter":
        out.append(put("adapter"))
        if u.adapter_java:
            out.append(put("adapter_java", u.adapter_java, int(c.get("adapter_java", len(u.adapter_java))), "adapter"))
        if u.adapter_xml:
            out.append(put("adapter_xml", u.adapter_xml, int(c.get("adapter_xml", len(u.adapter_xml))), "adapter"))
        out.append(put("adapter_todo"))
    elif mentioned:
        out.append(put("mention", u.mention_files, int(c.get("mention_files", len(u.mention_files))), "mention"))
        if lib:
            out.append(put("unknown_files", lib, lib_total, "library"))
    elif u.case == "unknown":
        out.append(put("unknown"))
        if lib:
            out.append(put("unknown_files", lib, lib_total, "library"))
    else:
        if u.case == "direct":
            out.append(put("direct", lib, lib_total, "library"))
        if u.auto_files:
            out.append(put("auto", u.auto_files, int(c.get("auto_files", len(u.auto_files))), "auto"))
        elif u.case == "declared":
            out.append(put("declared"))
    others = [x for x in str(u.incomplete or "").split(",") if x and x != MENTIONED]
    if others and (u.case != "unknown" or mentioned):
        out.append(put("partial"))
    if u.as_left:
        out.append(put("as_left"))
    return " ".join(x for x in out if x)


def apply_usage(findings: Iterable[Any], ws: Any, cfg: Any, profile: Any = None, *, flags: Iterable[str] = (),
                as_left: bool = False, catalog: Any = None) -> list[dict]:
    """usage 절이 있는 권고마다 사용 방식을 읽어 ``finding.usage``에 넣고 저널 기록을 반환한다. 예외를 던지지 않는다.
    트리를 읽을 수 없으면 기록을 넣지 않는다. 저널에는 경우와 파일 수만 남긴다."""
    records: list[dict] = []
    try:
        items = list(findings or [])
        if not items:
            return []
        if catalog is None:
            from .catalog import load_advisories
            catalog = load_advisories(cfg)
        boot = boot_app(profile, flags)
        for f in items:
            entry = catalog.get(getattr(f, "advisory_id", "")) if catalog is not None else None
            spec = getattr(entry, "usage", None)
            if spec is None:
                continue
            u = usage_case(ws, spec, boot=boot, as_left=as_left)
            rec = {"library": f.library, "advisory": f.advisory_id}
            if u is None:
                records.append({**rec, "case": None, "why": "unreadable-tree"})
                continue
            f.usage = u
            records.append({**rec, "case": u.case, **u.counts, "incomplete": u.incomplete,
                            "mention_incomplete": u.mention_incomplete, "capped": list(u.capped),
                            "as_left": u.as_left, "boot": boot})
    except Exception as e:  # noqa: BLE001 - 보고서는 이 기록 없이도 쓴다
        log.warning("usage: not recorded: %s: %s", type(e).__name__, e)
    return records


# ---------------------------------------------------------------------------
# 보고서 문장(영어). 한국어 항목은 sbmig.report.guide_ko가 text_ko로 만든다
# ---------------------------------------------------------------------------
def replacement_tail(f: Any) -> str:
    """권고의 대체 라이브러리를 줄 끝에 붙일 수 있는 `` (replacement: <대체품> <버전>)`` 모양으로 만든다.
    권고에 대체 라이브러리가 없으면 빈 문자열이다."""
    if not getattr(f, "replacement", None):
        return ""
    v = f" {f.replacement_version}" if getattr(f, "replacement_version", None) else ""
    return f" (replacement: {f.replacement}{v})"


def case_line(f: Any) -> Optional[str]:
    """사용 방식이 할 일 문장을 바꾸는 권고의 영어 후속 작업 줄을 반환한다. 지금처럼 쓸 권고면 None이다.

    `adapter` and `unknown`: "<title>: <case sentence> <follow-up>"; `direct`: "<title>: <case sentence>" with the
    replacement as the recommendation's target; `declared`: "<title>: <case sentence>". No usage: None."""
    u = getattr(f, "usage", None)
    if u is None or not u.text:
        return None
    if u.follow_shown:
        body = f"{u.text} {f.followup}".strip() if f.followup else u.text
        return f"{f.title}: {body}"
    return f"{f.title}: {u.text}"
