"""올리려는 프로젝트가 사내 프레임워크 프로젝트인지 pom 내용과 jar 이름만 보고 확인하는 모듈.

`POST /api/inspect`. The verdict is the run's own: `parse_pom_text`, `stray_pom_copies`, `build_pom_infos`, then
`detect_framework` (declared dependencies, `FrameworkConfig.matches_jar` for jar names). `pom_parser.parse_poms` itself
is not called because it logs pom paths.

The input is hostile: everything stays in memory (a path is only a dictionary key), counts and sizes are capped, a
pom with a DOCTYPE is not parsed, and the property expansion is bounded BEFORE `build_pom_infos` runs
(`_expansion_bounded`: `interpolate` substitutes up to 11 rounds, so a few references per value multiply into
gigabytes). The time of a check grows with the size of the input and not with its square: `_readable` reads the XML once
with expat and refuses a pom whose values the patterns of this module and of `pom_parser` would scan again and again
(an unclosed `${`) or whose namespace address every element would copy, BEFORE `parse_pom_text` sees it. `re` and
expat hold the interpreter lock for a whole call, so one slow call stops every request of the server. Log lines hold counts and exception class names only. One check at a time (`_ONE_CHECK`).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import xml.parsers.expat
from dataclasses import dataclass, replace
from typing import Any

from sbmig.core.models import JarCoordinate

log = logging.getLogger("sbmig.web.inspect")

MAX_BODY = 20 * 1024 * 1024
MAX_POMS = 200
MAX_POM_CHARS = 1024 * 1024
MAX_JARS = 5000
MAX_PATH = 1024
MAX_FILE_NAME = 255
WAIT_S = 20.0                      # 다른 확인이 끝나기를 기다리는 시간. 넘으면 알 수 없음으로 답한다
MAX_VALUE = 10_000                 # 속성을 모두 치환한 값의 최대 글자 수
MAX_TOTAL = 50_000_000             # 치환한 값을 모두 더한 최대 글자 수
MAX_PROPERTIES = 5_000             # 의존성 이름에 쓰인 속성의 정의를 모든 pom에서 센 최대 개수
_ROUNDS = 24                       # interpolate는 11번까지 치환하고, 속성과 의존성에서 한 번씩 불린다
MAX_REFS = 50_000                  # 쓰인 속성의 정의에 있는 ``${이름}``을 모두 센 최대 개수
MAX_NAME = 200                     # ``${이름}`` 안의 이름과 네임스페이스 주소의 최대 글자 수
_REF = re.compile(r"\$\{([^{}$]{1," + str(MAX_NAME) + r"})\}")
_COORDINATES = frozenset({"groupId", "artifactId", "version"})
_COORDINATE_OWNERS = frozenset({("project",), ("project", "parent"), ("project", "dependencies", "dependency")})
_ONE_CHECK = threading.Lock()


class InspectError(ValueError):
    """받을 수 없는 확인 요청에 던지는 예외. ``message_ko``는 화면에 그대로 보여 줄 문장이다."""

    def __init__(self, message: str, message_ko: str):
        super().__init__(message)
        self.message_ko = message_ko


def too_large_body() -> InspectError:
    """요청 본문이 상한을 넘었을 때 던질 예외를 만든다."""
    return InspectError(f"the request is too large (max {MAX_BODY // (1024 * 1024)} MB)",
                        "확인할 내용이 너무 커서 프로젝트 종류를 확인하지 못했습니다.")


def _bad_shape() -> InspectError:
    return InspectError("expected JSON {\"poms\": [{\"path\", \"text\"}], \"jars\": [name]}",
                        "요청 형식이 맞지 않아 프로젝트 종류를 확인하지 못했습니다.")


def _over(what: str) -> InspectError:
    return InspectError(f"over the limit: {what}", "확인할 파일이 너무 많거나 커서 프로젝트 종류를 확인하지 못했습니다.")


@dataclass(frozen=True)
class Upload:
    """브라우저가 ZIP에서 읽어 보낸 pom 내용과 jar 이름을 담는 클래스."""

    poms: tuple[tuple[str, str], ...]      # (경로, 내용)
    jars: tuple[str, ...]


def _path(value: Any) -> str:
    """경로 글자 수를 확인하고 구분자를 ``/``로 맞춰 반환한다. 파일을 여는 데는 쓰지 않는다."""
    if not isinstance(value, str) or not value:
        raise _bad_shape()
    path = value.replace("\\", "/")
    if len(path) > MAX_PATH or len(path.rsplit("/", 1)[-1]) > MAX_FILE_NAME:
        raise _over("path length")
    return path


def read_request(body: bytes) -> Upload:
    """요청 본문을 읽어 형식과 개수, 크기를 확인한다. 맞지 않으면 InspectError를 던진다."""
    if len(body) > MAX_BODY:
        raise too_large_body()
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise _bad_shape() from None
    if not isinstance(data, dict):
        raise _bad_shape()
    poms, jars = data.get("poms", []), data.get("jars", [])
    if not isinstance(poms, list) or not isinstance(jars, list):
        raise _bad_shape()
    if len(poms) > MAX_POMS or len(jars) > MAX_JARS:
        raise _over("number of files")
    out: dict[str, str] = {}
    for p in poms:
        if not isinstance(p, dict) or not isinstance(p.get("text"), str):
            raise _bad_shape()
        if len(p["text"]) > MAX_POM_CHARS:
            raise _over("pom size")
        out.setdefault(_path(p.get("path")), p["text"])
    return Upload(poms=tuple(out.items()), jars=tuple(_path(j) for j in jars))


class _Refused(Exception):
    """안전하게 읽을 수 없는 pom을 만나 읽기를 멈출 때 던지는 예외."""


def _closed(value: str) -> bool:
    """값이 ``MAX_VALUE``자를 넘지 않고, 모든 ``${``가 ``MAX_NAME``자 안에서 닫히면 True를 반환한다."""
    if len(value) > MAX_VALUE:
        return False
    at = value.find("${")
    while at >= 0:
        end = value.find("}", at + 2, at + 3 + MAX_NAME)
        if end < 0:
            return False
        at = value.find("${", end + 1)
    return True


def _without_declaration(text: str) -> str:
    """맨 앞의 BOM과 공백, XML 선언을 뗀다. ``pom_parser.xml_without_declaration``과 결과가 같다."""
    text = text.lstrip("\ufeff").lstrip()
    if text.startswith("<?xml"):
        end = text.find(">")
        if end > 0 and text[end - 1] == "?":
            return text[end + 1:]
    return text


def _readable(text: str) -> bool:
    """pom을 분석 코드에 넘겨도 되면 True를 반환한다. XML이 깨졌으면 ValueError를 던진다.
    DOCTYPE이 있거나, 네임스페이스 주소가 길거나, 좌표나 속성 값이 ``_closed``가 아니면 False다.

    One pass of expat, without namespace processing: that mode copies the address into the name of every element."""
    stack: list[str] = []
    parts: list[str] | None = None          # 지금 읽는 좌표나 속성의 값. 볼 필요가 없는 요소면 None이다

    def start(name: str, attrs: dict[str, str]) -> None:
        nonlocal parts
        for key, value in attrs.items():
            if key.startswith("xmlns") and len(value) > MAX_NAME:
                raise _Refused
        local = name.rpartition(":")[2]
        owner = tuple(stack) if len(stack) <= 3 else ()
        if owner == ("project", "properties") or (local in _COORDINATES and owner in _COORDINATE_OWNERS):
            parts = []
        stack.append(local)

    def data(chunk: str) -> None:
        if parts is not None:
            parts.append(chunk)

    def end(_name: str) -> None:
        nonlocal parts
        stack.pop()
        if parts is not None:
            if not _closed("".join(parts).strip()):
                raise _Refused
            parts = None

    def doctype(*_args: Any) -> None:
        raise _Refused

    parser = xml.parsers.expat.ParserCreate("utf-8")
    parser.buffer_text = True
    parser.StartElementHandler, parser.EndElementHandler = start, end
    parser.CharacterDataHandler, parser.StartDoctypeDeclHandler = data, doctype
    try:
        parser.Parse(_without_declaration(text).encode("utf-8"), True)
    except _Refused:
        return False
    except xml.parsers.expat.ExpatError:
        raise ValueError("not well-formed XML") from None
    return True


def _slim(raw: Any) -> Any:
    """의존성의 groupId와 artifactId만 남긴 pom을 반환한다. 프레임워크를 찾는 데 쓰지 않는 값은 치환하지 않게 뺀다."""
    deps = [replace(d, version=None, scope=None, type=None, classifier=None) for d in raw.deps]
    return replace(raw, deps=deps, managed=[], plugins=[], repositories=[], packaging="jar")


def _coordinates(raw: Any) -> dict[str, str]:
    """``project.version``처럼 pom의 좌표로 정해지는 속성을 모은다. 좌표도 다른 속성을 쓸 수 있어 함께 센다."""
    parent = raw.parent
    values = {"project.version": raw.eff_version, "pom.version": raw.eff_version, "project.groupId": raw.eff_group,
              "project.artifactId": raw.artifact_id, "project.parent.version": parent.version if parent else None,
              "parent.version": parent.version if parent else None,
              "project.parent.groupId": parent.group_id if parent else None}
    return {k: v for k, v in values.items() if v}


def _loose(value: str) -> bool:
    """온전한 ``${이름}``을 뺀 나머지에 ``$``나 ``{``가 있으면 True를 반환한다."""
    if "$" not in value and "{" not in value:
        return False
    rest = _REF.sub("", value)
    return "$" in rest or "{" in rest


def _expansion_bounded(raws: list[Any]) -> bool:
    """속성을 치환해도 값이 ``MAX_VALUE``자를 넘지 않으면 True를 반환한다. 의존성 이름에 쓰이지 않는 속성은 지운다.

    An upper bound without expanding: per property name the longest of all its definitions in all poms, grown round by
    round. Only names reachable from a dependency's groupId / artifactId or from the coordinates (always expanded by
    `_effective_props`) are kept, so an ordinary pom costs nothing. A kept text may hold `$` or `{` only inside a whole
    `${name}`: pieces of properties could otherwise join into new unclosed `${` while they are expanded. The totals matter too: every pom of a parent chain
    holds its own copy of the expanded properties."""
    defs: dict[str, list[tuple[int, list[str]]]] = {}
    odd: set[str] = set()                    # 온전한 ``${이름}`` 밖에 ``$``나 ``{``가 있는 속성 이름
    for r in raws:
        for k, v in (*r.properties.items(), *_coordinates(r).items()):
            defs.setdefault(k, []).append((len(v), _REF.findall(v)))
            if _loose(v):
                odd.add(k)
    if any(_loose(t) for r in raws for d in r.deps for t in (d.group_id, d.artifact_id)):
        return False
    fields = [(len(t), _REF.findall(t)) for r in raws for d in r.deps for t in (d.group_id, d.artifact_id)]
    fields += [(len(t), _REF.findall(t)) for r in raws for t in _coordinates(r).values()]
    used: set[str] = set()
    todo = [n for _, refs in fields for n in refs]
    while todo:
        name = todo.pop()
        if name not in used:
            used.add(name)
            todo.extend(n for _, refs in defs.get(name, ()) for n in refs)
    # 좌표는 늘 치환하므로 의존성에서 쓰지 않아도 함께 본다
    if used & odd or any(_loose(t) for r in raws for t in _coordinates(r).values()):
        return False
    if sum(len(refs) for n in used for _, refs in defs.get(n, ())) > MAX_REFS:
        return False
    for r in raws:
        r.properties = {k: v for k, v in r.properties.items() if k in used}
    if sum(len(r.properties) for r in raws) > MAX_PROPERTIES:
        return False
    size = dict.fromkeys(used, 0)
    for _ in range(_ROUNDS):
        size = {n: max((length + sum(size[x] for x in refs) for length, refs in defs.get(n, ())), default=0)
                for n in used}
        if any(v > MAX_VALUE for v in size.values()):
            return False
    widths = [length + sum(size[n] for n in refs) for length, refs in fields]
    return (all(w <= MAX_VALUE for w in widths)
            and sum(widths) + sum(size.values()) * len(raws) <= MAX_TOTAL)


def detect(upload: Upload, cfg: Any) -> bool | None:
    """사내 프레임워크를 쓰는 프로젝트면 True, 아니면 False를 반환한다. 알 수 없으면 None이다.
    - 의존성 선언과 jar 이름은 실행할 때와 같은 규칙으로 본다
    - XML이 깨진 pom은 실행할 때처럼 건너뛴다
    - 읽은 pom이 없거나, 안전하게 읽을 수 없는 pom이 있거나, 부모 pom만 프레임워크와 맞으면 None이다"""
    from sbmig.analyze.framework import detect_framework
    from sbmig.analyze.pom_parser import build_pom_infos, is_skipped_path, parse_pom_text, stray_pom_copies
    raws: list[Any] = []
    unsure = False
    paths = [p for p, _ in upload.poms if not is_skipped_path(p)]
    for path, text in upload.poms:
        if is_skipped_path(path):
            continue
        # 분석 코드의 패턴이 오래 붙잡힐 수 있는 pom은 넘기지 않는다. DOCTYPE이 있는 pom도 여기서 걸린다
        try:
            if not _readable(text):
                unsure = True
                continue
            raws.append(_slim(parse_pom_text(text, path)))
        except ValueError:
            continue
    strays = {s.path for s in stray_pom_copies(raws, paths)}
    raws = [r for r in raws if r.path not in strays]
    read = bool(raws)
    parents = [r.parent for r in raws if r.parent is not None]
    if not _expansion_bounded(raws):
        unsure, raws = True, []
    jars = []
    if getattr(getattr(cfg, "intake", None), "bundled_jars", True):
        jars = [JarCoordinate(path=j) for j in upload.jars if not is_skipped_path(j)]
    use = detect_framework(None, cfg, build_pom_infos(raws), jars, effective={})
    if use is None or not upload.poms:
        return None
    if use.evidence:
        return True
    if any(u.startswith(("direct:", "bundled: ")) and "is off" not in u for u in use.unchecked):
        unsure = True
    if unsure or not read or any(cfg.framework.matches(p.group_id, p.artifact_id) for p in parents):
        return None
    return False


def check_upload(body: bytes, mgr: Any) -> dict[str, Any]:
    """요청 본문을 확인해서 ``{"detected", "name"}``을 반환한다. 막히는 호출이라 작업 스레드에서 부른다.
    요청이 상한을 넘거나 형식이 틀리면 InspectError를 던진다. 확인하다 실패하면 ``detected``가 None이다."""
    upload = read_request(body)
    name = ""
    detected: bool | None = None
    try:
        info = mgr.framework_info()
        if info.get("configured"):
            name = str(info.get("name") or "")
            if _ONE_CHECK.acquire(timeout=WAIT_S):
                try:
                    detected = detect(upload, _config(mgr))
                finally:
                    _ONE_CHECK.release()
            else:
                log.info("inspect: another check was still running after %d s", int(WAIT_S))
    except Exception as e:  # noqa: BLE001 - 확인하지 못하면 화면이 사람에게 묻는다. 예외 종류만 남긴다
        log.warning("inspect: the check failed (%s)", type(e).__name__)
    log.info("inspect: poms=%d jars=%d detected=%s", len(upload.poms), len(upload.jars), detected)
    return {"detected": detected, "name": name}


def _config(mgr: Any) -> Any:
    """업로드한 실행이 쓸 서버 기본 설정을 읽는다."""
    from sbmig.core.config import load_config
    return load_config(*[mgr.repo_root / "config" / c for c in mgr.default_configs()], repo_root=mgr.repo_root)
