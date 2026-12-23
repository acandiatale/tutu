"""jakarta.* 릴리스가 알려진 서드파티 라이브러리 표를 읽는 모듈.
기본 표와 사람이 직접 고치는 회사 표를 합쳐서 쓴다.

The shipped table knowledge/libraries/jakarta_libraries.yml and the company table `<kb>/libraries.yml`
share one format. A company entry replaces the shipped entry with the same key or old_keys;
`allow_major: true` allows a major version change. A broken company file is warned about once and ignored.
A key `*:<artifactId>` matches that artifactId under any groupId (one library uploaded under many group ids).
Precedence for one g:a (`match_library`, the only matching function): an entry that names the exact g:a (`key` or
`old_keys`, shipped or company), then a `*:<artifactId>` entry, then a wildcard entry whose `jakarta_key` is that
g:a. A company wildcard entry replaces a shipped one with the same key, never an exact entry. `*` anywhere else
(`*:*`, part of a name, `old_keys`, `jakarta_key`) is refused: a company row is warned about and skipped, a shipped
row fails the load like any malformed row.
Users: `compose_suggestion` (blocked items), the report's javax API inventory, the fix prompt's "Dependency
versions" (`library_hint_line`), `sbmig.build.depchanges.apply_table` (docs/INTERFACES.md "v2.1d").
Company file: `libraries.company_file`, example knowledge/libraries/libraries.company.example.yml; operators
edit it between runs without a redeploy (a fleet of 500 projects runs in one process, hence the mtime reload).
"""
from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Optional

import yaml
from pydantic import BaseModel, Field, ValidationError, model_validator

log = logging.getLogger("sbmig.core.jakarta_libraries")

JAKARTA_LIBRARIES_FILE = Path(__file__).resolve().parents[2] / "knowledge" / "libraries" / "jakarta_libraries.yml"
DEFAULT_COMPANY_FILE = "libraries.yml"


class JakartaLibrary(BaseModel):
    """라이브러리 표 항목 하나를 담는 데이터 클래스. 좌표, 첫 jakarta 릴리스, 올릴 버전, classifier, 최소
    Java 버전, 메모, 메이저 변경 허용 여부, 출처를 담는다."""
    key: str                                  # 현재 좌표 groupId:artifactId. `*:artifactId`면 모든 groupId에 맞는다
    old_keys: list[str] = Field(default_factory=list)   # key로 옮겨 간 이전 좌표. 예: ch.simas.qlrm:qlrm
    jakarta_since: str                        # 첫 jakarta.* 릴리스
    version: str                              # 올릴 버전. jakarta_since 이상
    # jakarta 빌드를 classifier jar로 배포하는 경우의 classifier(Ehcache 3은 `jakarta`).
    # 버전을 올리거나 좌표를 옮긴 선언에 함께 넣는다
    classifier: Optional[str] = None
    # jakarta 빌드가 다른 좌표로 나온 라이브러리의 새 좌표(`grid8`에서 `grid9`, `-jakarta` artifactId 등).
    # 사전 시도 `sbmig-jakarta`가 저장소에서 최신 릴리스를 확인한 뒤 의존성을 바꿔 넣는다
    jakarta_key: Optional[str] = None
    requires_java: Optional[int] = None
    note: str = ""
    docs: list[str] = Field(default_factory=list)
    allow_major: bool = False                 # True면 메이저를 넘어도 LLM이 `version`으로 올릴 수 있다
    # shipped는 knowledge/libraries/jakarta_libraries.yml, company는 사람이 고치는 <kb>/libraries.yml이다
    source: Literal["shipped", "company"] = "shipped"

    @property
    def group_id(self) -> str:
        """key에서 groupId를 반환한다."""
        return self.key.split(":", 1)[0]

    @property
    def artifact_id(self) -> str:
        """key에서 artifactId를 반환한다."""
        return self.key.split(":", 1)[1]

    @property
    def all_keys(self) -> list[str]:
        """현재 좌표와 이전 좌표(`groupId:artifactId`) 목록을 반환한다."""
        return [self.key, *self.old_keys]

    @property
    def any_group(self) -> bool:
        """key가 `*:artifactId`라서 groupId를 가리지 않는 항목이면 True를 반환한다."""
        return self.key.startswith("*:")

    @property
    def moved_from(self) -> str | None:
        """jakarta 빌드가 다른 좌표에 있는 항목이면 지금 선언된 좌표를 반환한다. 프롬프트가 좌표를 바꾸라고 쓸 때 본다.
        None이면 좌표를 바꿀 일이 없다. ``jakarta_key``가 없거나 이미 그 좌표로 선언된 경우다."""
        if not self.jakarta_key:
            return None
        if self.key != self.jakarta_key:
            return self.key
        return self.old_keys[0] if self.old_keys else None

    @model_validator(mode="after")
    def _refuse_other_wildcards(self) -> JakartaLibrary:
        """`*`를 key의 groupId 자리가 아닌 곳에 쓴 항목을 거부한다. 뜻하지 않은 라이브러리까지 바꾸지 않기 위해서다."""
        group, _, artifact = self.key.partition(":")
        if "*" in self.key and (group != "*" or not artifact or "*" in artifact or ":" in artifact):
            raise ValueError(f"key {self.key!r}: only the whole groupId may be `*` (`*:<artifactId>`)")
        for name, values in (("old_keys", self.old_keys), ("jakarta_key", [self.jakarta_key or ""])):
            bad = next((v for v in values if "*" in v), None)
            if bad is not None:
                raise ValueError(f"{name} {bad!r}: `*` is allowed only as the groupId of `key`")
        return self


@lru_cache(maxsize=4)
def _load(path: str) -> tuple[JakartaLibrary, ...]:
    """jakarta 라이브러리 표를 읽어 캐시해 둔다. 파일이 없으면 빈 표를 반환한다."""
    try:
        doc = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except OSError:
        return ()
    return tuple(JakartaLibrary.model_validate(e) for e in (doc.get("libraries") or []))


@lru_cache(maxsize=8)
def _load_company(path: str, mtime_ns: int, size: int) -> tuple[JakartaLibrary, ...]:
    """회사 표 파일을 읽어 항목 목록을 반환한다. 예외를 던지지 않는다.
    (mtime_ns, size)가 캐시 키라서 파일을 고치면 다시 읽는다.
    읽을 수 없는 파일이면 경고하고 빈 목록을 반환한다. 검증에 실패한 항목은 경고하고 그 항목만 건너뛴다.
    경고는 파일 버전마다 한 번만 나온다."""
    try:
        doc = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        log.warning("company library table %s is not readable YAML (%s) — using the shipped table only", path,
                    str(e).splitlines()[0] if str(e) else type(e).__name__)
        return ()
    if doc is None:
        return ()
    entries = doc.get("libraries") if isinstance(doc, dict) else doc
    if entries is None:
        return ()
    if not isinstance(entries, list):
        log.warning("company library table %s: `libraries` is not a list — using the shipped table only", path)
        return ()
    out: list[JakartaLibrary] = []
    for i, raw in enumerate(entries):
        if not isinstance(raw, dict):
            log.warning("company library table %s: entry %d is not a mapping — skipped", path, i + 1)
            continue
        data = {**raw, "source": "company"}
        if data.get("version") is not None and not data.get("jakarta_since"):
            # 승인용 항목은 jakarta_since를 생략할 수 있다. 그때는 `version`을 jakarta 버전으로 본다
            data["jakarta_since"] = data["version"]
        for k in ("version", "jakarta_since"):
            if data.get(k) is not None and not isinstance(data[k], str):
                data[k] = str(data[k])                         # YAML은 `version: 2.6`을 float으로 읽는다. 문자열로 바꾼다
        try:
            lib = JakartaLibrary.model_validate(data)
        except ValidationError as e:
            log.warning("company library table %s: entry %d (%s) is invalid — skipped: %s", path, i + 1,
                        raw.get("key", "?"), "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}"
                                                         for x in e.errors()[:3]))
            continue
        if lib.key.count(":") != 1 or not all(lib.key.split(":")):
            log.warning("company library table %s: entry %d key %r is not groupId:artifactId — skipped", path, i + 1,
                        lib.key)
            continue
        if lib.jakarta_key and (lib.jakarta_key.count(":") != 1 or not all(lib.jakarta_key.split(":"))):
            if lib.any_group:
                # 옮길 좌표를 버리고 항목만 남기면 모든 groupId의 버전을 올리라는 뜻이 된다. 항목째 뺀다
                log.warning("company library table %s: entry %d (%s) jakarta_key %r is not groupId:artifactId — skipped",
                            path, i + 1, lib.key, lib.jakarta_key)
                continue
            log.warning("company library table %s: entry %d jakarta_key %r is not groupId:artifactId — ignored", path,
                        i + 1, lib.jakarta_key)
            lib = lib.model_copy(update={"jakarta_key": None})
        out.append(lib)
    return tuple(out)


def _company_entries(company_path: Optional[str | Path]) -> tuple[JakartaLibrary, ...]:
    """회사 표 파일이 있으면 그 항목 목록을 반환한다. 파일 수정 시각과 크기를 캐시 키로 넘긴다."""
    if not company_path:
        return ()
    p = Path(company_path)
    try:
        st = p.stat()
    except OSError:
        return ()
    if not p.is_file():
        return ()
    return _load_company(str(p), st.st_mtime_ns, st.st_size)


def merge_tables(shipped: tuple[JakartaLibrary, ...] | list[JakartaLibrary],
                 company: tuple[JakartaLibrary, ...] | list[JakartaLibrary]) -> tuple[JakartaLibrary, ...]:
    """기본 표와 회사 표를 하나로 합친다. 기본 표의 순서를 유지한다.
    회사 항목은 key나 old_keys가 겹치는 기본 항목의 위치에 들어간다. 겹치는 것이 없으면 뒤에 붙인다.
    `*:artifactId` 항목은 key가 똑같은 항목하고만 겹친다. 좌표를 정확히 적은 기본 항목은 그대로 남는다.

    A company entry overlapping several shipped entries takes the first one's place and drops the others."""
    out: list[Optional[JakartaLibrary]] = list(shipped)
    for c in company:
        names = set(c.all_keys)
        hits = [i for i, s in enumerate(out) if s is not None and names & set(s.all_keys)]
        if hits:
            out[hits[0]] = c
            for i in hits[1:]:
                out[i] = None
        else:
            out.append(c)
    return tuple(x for x in out if x is not None)


def jakarta_libraries(path: Optional[str | Path] = None,
                      company_path: Optional[str | Path] = None) -> tuple[JakartaLibrary, ...]:
    """기본 표(``path``)에 회사 표를 합친 라이브러리 목록을 반환한다.
    ``path``를 생략하면 knowledge/libraries/jakarta_libraries.yml이다. ``company_path``가 없거나 파일이 없으면 기본 표만 반환한다."""
    shipped = _load(str(path or JAKARTA_LIBRARIES_FILE))
    company = _company_entries(company_path)
    return merge_tables(shipped, company) if company else shipped


def match_library(libraries: Iterable[Any], key: str | None) -> Any | None:
    """표에서 좌표 ``key``(g:a)에 맞는 항목을 찾는다. 표를 읽는 모든 곳이 이 함수를 써서 같은 답을 얻는다.
    좌표를 정확히 적은 항목이 `*:artifactId` 항목보다 먼저다. 표에 없는 라이브러리면 None을 반환한다.
    반환하는 항목의 ``key``는 jakarta 빌드의 실제 좌표다. 좌표를 옮겨야 하면 ``old_keys``의 맨 앞이 찾은 좌표다."""
    if not key:
        return None
    libs = list(libraries)
    hit = next((e for e in libs if key in (getattr(e, "all_keys", None) or [getattr(e, "key", None)])), None)
    if hit is None:
        wild = [e for e in libs if getattr(e, "any_group", False)]
        name = f"*:{key.partition(':')[2]}"
        # jakarta 빌드의 artifactId가 다른 항목도 있다. 이미 그 좌표로 선언했으면 같은 라이브러리로 본다
        hit = next((e for e in wild if e.key == name), None) or next((e for e in wild if e.jakarta_key == key), None)
    if hit is None or not isinstance(hit, JakartaLibrary):
        return hit
    home = hit.jakarta_key or (key if hit.any_group else hit.key)
    if home == hit.key:
        return hit
    # 이미 jakarta 좌표로 선언돼 있으면 옮길 것이 없어 비워 둔다
    old = [] if key == home else [key, *(k for k in hit.all_keys if k not in (key, home) and not k.startswith("*:"))]
    return hit.model_copy(update={"key": home, "old_keys": old})


def jakarta_library_for(key: Optional[str], path: Optional[str | Path] = None,
                        company_path: Optional[str | Path] = None) -> Optional[JakartaLibrary]:
    """기본 표와 회사 표에서 좌표 ``key``에 맞는 항목을 찾는다. 표에 없는 라이브러리면 None을 반환한다.

    Matching and the shape of the answer: `match_library`."""
    if not key:
        return None
    return match_library(jakarta_libraries(path, company_path), key)


def company_libraries_file(cfg: Any) -> Path:
    """회사 표 파일의 경로를 반환한다.
    기본 경로는 `<kb dir>/<libraries.company_file>`(`kb-v2/libraries.yml`)이다. 절대 경로를 설정하면 그 경로를 쓴다."""
    libs = getattr(cfg, "libraries", None)
    name = getattr(libs, "company_file", None) or DEFAULT_COMPANY_FILE
    p = Path(str(name)).expanduser()
    if p.is_absolute():
        return p
    kb = getattr(cfg, "kb_dir", None)
    kb = kb() if callable(kb) else kb
    return Path(kb or "kb-v2") / p


_SENTENCE_RE = re.compile(r"^(.+?[.!?])(?=\s|$)", re.DOTALL)


def first_sentence(text: str, limit: int = 300) -> str:
    """메모의 첫 문장을 한 줄로 반환한다.
    `2.6.0` 같은 버전 번호의 점에서는 끊지 않는다. limit자를 넘으면 자른다."""
    t = " ".join((text or "").split())
    if not t:
        return ""
    m = _SENTENCE_RE.match(t)
    s = m.group(1) if m else t
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def library_hint_line(entry: JakartaLibrary, current: Optional[str] = None) -> str:
    """표가 그 라이브러리에 대해 아는 내용을 영어 한 줄로 만든다. 수정 프롬프트의 "Dependency versions" 섹션에 들어간다.
    예외를 던지지 않는다. 프롬프트 한 줄 때문에 수정이 실패하면 안 된다.

    e.g. `opensymphony:sitemesh: approved — raise to 2.6.0 (jakarta since 2.6.0, requires Java 17; SiteMesh
    2 got ...; source: shipped table)`."""
    try:
        from sbmig.build.depchanges import major_of
        from sbmig.build.repo_versions import parse_version

        reached = bool(current and "${" not in current and parse_version(current) >= parse_version(entry.version))
        cm, vm = major_of(current), major_of(entry.version)
        crosses = cm is not None and vm is not None and cm < vm and not reached
        if entry.moved_from:
            # 표의 버전은 새 좌표의 버전이다. 지금 좌표의 버전과 비교하지 않는다
            head = (f"{entry.moved_from}: approved — its jakarta build has other coordinates: switch the declaration "
                    f"to {entry.jakarta_key}, version {entry.version} or a newer release of it")
        elif reached:
            head = (f"{entry.key}: current {current} is already at or above the table's {entry.version} — keep it, "
                    f"no version change needed")
        elif entry.allow_major:
            head = f"{entry.key}: approved — a person allowed the major upgrade to {entry.version}"
        elif crosses:
            # "approved"는 사람이 허용한 allow_major나 같은 메이저 안의 버전에만 쓴다.
            # 메이저를 넘는 버전은 정보로만 알리고, 바꿀지는 프롬프트 규칙 14가 정한다
            head = (f"{entry.key}: the table knows the jakarta release {entry.version} (crosses {cm}.x → {vm}.x — "
                    f"use it only if the repository has no same-major jakarta build, then port what that major "
                    f"changes and write <verify>)")
        else:
            head = f"{entry.key}: approved — raise to {entry.version}"
        tail: list[str] = []
        facts = [f"jakarta since {entry.jakarta_since}"]
        if entry.classifier:
            facts.append(f"classifier {entry.classifier}")
        if entry.requires_java:
            facts.append(f"requires Java {entry.requires_java}")
        tail.append(", ".join(facts))
        note = first_sentence(entry.note)
        if note:
            tail.append(note.rstrip("."))
        tail.append(f"source: {entry.source} table")
        return f"{head} ({'; '.join(tail)})"
    except Exception as e:  # noqa: BLE001 - 프롬프트 한 줄 때문에 수정이 실패하면 안 된다
        log.debug("library_hint_line(%s): %s", getattr(entry, "key", "?"), e)
        return f"{getattr(entry, 'key', '?')}: table version {getattr(entry, 'version', '?')}"
