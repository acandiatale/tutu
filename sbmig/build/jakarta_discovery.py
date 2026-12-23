"""javax.*를 쓰는 라이브러리의 jakarta 빌드가 저장소(회사 Nexus, 미러, 로컬 저장소)에 있는지 직접 찾는 모듈.

docs/INTERFACES.md "v2.1z-e".
Why: the LLM declines when the jakarta build sits under a higher major (``2.0.5-jakarta``) or another
artifactId (``grid8-jakarta``). The fix loop calls ``discover_jakarta_builds`` for the
``external_javax_api`` pre-try ``sbmig-jakarta`` and for the prompt's "Dependency versions" lines. Results
are cached per (g, a) for the run.

`discover_jakarta_builds(lookup, group, artifact, current, table_entry=…, cfg=…)` returns `JakartaDiscovery`:
the verified jakarta builds of a javax-era library in the configured repository, in this order and all
bounded: (a) `table`: the library table's `jakarta_key` (a different coordinate) / `classifier`; (b) `same`:
the same g:a's newer releases (`RepositoryLookup.candidates`: same major first, then the higher majors, e.g. a
vendor line `1.0.6 … 1.1.15` (javax) + `2.0.5-jakarta`); (c) `nexus-search`: Nexus 3 `service/rest/v1/search`
with the exact artifactId, then `<STEM>*` (trailing digits stripped), then the name / group stem between wildcards (a
newer Nexus refuses a pattern that starts with a wildcard: HTTP 400), ≤ `NEXUS_PAGES` pages per query, the found
(group, name) pairs ordered (the declared artifactId first, then the other names, each by the highest version the
search showed) and EVERY pair looked up and checked, `NEXUS_MAX_PAIRS` and `NEXUS_LOOKUP_BUDGET_S` being safety caps; (d)
`name-probe`: `maven-metadata.xml` of sibling names (`{a}-jakarta`, `{a}_jakarta`, `jakarta-{a}`,
`{a}-ee9|ee10`, and the trailing digits of the artifactId / the group's last segment raised by one and two:
`grid8` to `grid9`, `com.example.grid8:grid8` to `com.example.grid9:grid9`), ≤ `libraries.max_jakarta_probes`.
A table entry whose `jakarta_key` is the declared g:a itself describes the library at its own coordinates: a
declaration at or above `jakarta_since` is a jakarta build already (nothing is offered), below it the releases from
`jakarta_since` on count as verified.
Requests per library: the search asks each Nexus host at most `NEXUS_HOST_PAGES` times; every pair, at most
`NEXUS_MAX_PAIRS`, costs one `maven-metadata.xml` and one pom per repository URL; the parent / BOM poms (`extra_pom_limit`) and the
jar scans (`libraries.max_jar_scans`, `DEFAULT_MAX_JAR_SCANS` when unset) have their own caps for the whole discovery.
One time budget per discovery, `NEXUS_LOOKUP_BUDGET_S` seconds from the first pair or jar scan on, the search pages not
counted: after it no new pair and no new jar scan is started, from whatever source, and the search record says so.
Verification per candidate: a `jakarta` version qualifier or classifier → verified ("version qualifier"); else
its pom (`pom_is_jakarta`); else a bounded **jar scan** (`libraries.max_jar_scan_mb`, ≤
`libraries.max_jar_scans` downloads): the class files' constant pools referencing `jakarta/<ee>/` vs
`javax/<ee>/`. Unverified candidates are reported, never applied. The repository's reachability rules of
`RepositoryLookup` apply (unreachable twice → not asked again this run). Never raises. """
from __future__ import annotations

import io
import json
import logging
import re
import time
import urllib.parse
import zipfile
from dataclasses import dataclass, field
from typing import Any, Optional

from .depchanges import major_of
from .repo_versions import BoundedPomFetch, _vkey, extra_pom_limit, is_prerelease, pom_is_jakarta

log = logging.getLogger("sbmig.build.jakarta_discovery")
_clock = time.monotonic                   # 테스트가 바꿔 끼우는 시계

SOURCE_ORDER = ("table", "same", "nexus-search", "name-probe")
DEFAULT_MAX_PROBES = 12
DEFAULT_MAX_JAR_SCANS = 20
DEFAULT_MAX_JAR_SCAN_MB = 20
NEXUS_PAGES = 20                          # Nexus 검색 한 번에 넘겨 보는 continuationToken 페이지 수
NEXUS_HOST_PAGES = 2 * NEXUS_PAGES        # 라이브러리 하나를 찾으며 Nexus 서버 하나에서 읽는 페이지 수. 모든 검색을 합친 상한이다
NEXUS_MAX_PAIRS = 200                     # 검색 결과에서 확인할 (group, name) 쌍 수의 안전 상한. 보통은 찾은 것을 모두 확인한다
NEXUS_LOOKUP_BUDGET_S = 60                # 라이브러리 하나에서 검색 결과 확인과 jar 검사에 쓰는 시간(초). 넘으면 남은 것은 보지 않는다
MAX_SHOWN = 8                             # 문장 하나에 적는 좌표 수. 프롬프트에 넣는 확인된 후보와 확인되지 않은 후보도 각각 이만큼이다
MAX_NAME_CHARS = 300                      # groupId나 artifactId가 이보다 길면 잘못된 응답으로 보고 건너뛴다
MAX_CLASS_ENTRIES = 4000                  # jar 검사 한 번에 보는 class 파일 수
STEM_MIN_CHARS = 3                        # 이보다 짧은 이름(`a`, `ui`)은 검색하지 않는다. Nexus의 거의 모든 것에 맞는다
# jar 검사가 세는 EE 루트 패키지. jakarta로 옮겨진 패키지들이다. javax.annotation.processing은 JDK 패키지라 뺀다
_EE_ROOTS = ("servlet", "persistence", "validation", "annotation", "inject", "transaction", "ws/rs", "jms", "mail",
             "websocket", "el", "faces", "xml/bind", "enterprise", "ejb", "activation", "json", "batch", "resource",
             "interceptor", "decorator", "security/enterprise", "xml/ws", "xml/soap", "jws")
_JAKARTA_REFS = tuple(f"jakarta/{r}/".encode() for r in _EE_ROOTS)
_JAVAX_REFS = tuple(f"javax/{r}/".encode() for r in _EE_ROOTS)
_JAVAX_NOT_EE = (b"javax/annotation/processing/",)
_DIGITS_RE = re.compile(r"^(?P<stem>.*?)(?P<sep>[-_.]?)(?P<n>\d+)$")
_NEXUS_RE = re.compile(r"^(?P<base>https?://.+?)/repository/(?P<repo>[^/]+)/?$")
_TOKEN_RE = re.compile(r"[A-Za-z]+|\d+")
TABLE_HOW = "library table (a person's entry)"          # 사람이 만든 표가 근거인 후보의 ``how`` 값


def shown(names: list[str], limit: int = MAX_SHOWN) -> str:
    """이름 목록을 문장에 넣을 문자열로 만든다. ``limit``개까지 적고 나머지는 개수만 적는다. 문장이 길어지지 않게 한다."""
    return ", ".join(names[:limit]) + (f", … (+{len(names) - limit})" if len(names) > limit else "")


@dataclass
class JakartaBuild:
    """찾은 jakarta 빌드 후보 하나를 담는 클래스.
    jakarta로 확인됐는지(``verified``)와 그 근거(``how``), 상위 메이저인지(``major_change``)를 함께 담는다.
    상위 메이저 후보는 운영자가 확인해야 한다.

    `source`: table / same / nexus-search / name-probe."""
    group: str
    artifact: str
    version: str
    classifier: Optional[str] = None
    source: str = "same"
    verified: bool = False
    how: str = ""
    major_change: bool = False

    @property
    def key(self) -> str:
        """``groupId:artifactId``를 반환한다."""
        return f"{self.group}:{self.artifact}"

    @property
    def javax(self) -> bool:
        """확인해 보니 javax 빌드였던 후보인지 반환한다. 이런 후보는 jakarta 후보로 보여 주지 않는다."""
        return self.how in ("pom declares javax.*", "jar scan: javax")

    @property
    def from_table(self) -> bool:
        """사람이 만든 라이브러리 표가 근거인 후보인지 반환한다. 이런 후보는 jar를 확인하지 않고 적용한다."""
        return self.source == "table" or self.how == TABLE_HOW

    @property
    def coordinates(self) -> str:
        """``g:a:v``를 반환한다. classifier가 있으면 ``:classifier``를 붙인다."""
        return f"{self.key}:{self.version}" + (f":{self.classifier}" if self.classifier else "")

    def text(self) -> str:
        """프롬프트와 인수인계에 넣을 짧은 설명을 만든다. 좌표, 버전, jakarta 확인 근거, 찾은 경로를 담는다."""
        mark = "jakarta ✓" if self.verified else "jakarta unverified"
        where = {"same": "same coordinates", "table": "the library table", "nexus-search": "Nexus search",
                 "name-probe": "name probe"}.get(self.source, self.source)
        tail = f"; found by {where}" + (", a higher major" if self.major_change else "")
        cls = f" classifier {self.classifier}" if self.classifier else ""
        return f"{self.key} {self.version}{cls} ({mark} — {self.how or 'no evidence'}{tail})"


@dataclass
class JakartaDiscovery:
    """라이브러리 하나의 탐색 결과를 담는 클래스.
    찾은 후보(``builds``), 조회 기록(``searched``), 찾아본 이름(``probed``)을 담는다.
    ``found``는 Nexus 검색에 나온 좌표 전부다. 문장에는 일부만 적으므로 저널에는 이 목록을 남긴다.
    저장소를 전혀 쓸 수 없었으면 ``error``에 이유가 들어간다."""
    key: str
    current: Optional[str] = None
    builds: list[JakartaBuild] = field(default_factory=list)
    searched: list[str] = field(default_factory=list)
    probed: list[str] = field(default_factory=list)
    found: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def verified(self) -> list[JakartaBuild]:
        """jakarta 빌드로 확인된 후보 목록을 반환한다. 적용할 수 있는 후보들이다."""
        return [b for b in self.builds if b.verified]

    def best(self) -> Optional[JakartaBuild]:
        """확인된 후보 중에서 가장 먼저 써 볼 빌드 하나를 고른다. 확인된 후보가 없으면 None을 반환한다."""
        return next(iter(self.ranked()), None)

    def ranked(self) -> list[JakartaBuild]:
        """확인된 후보를 써 볼 순서로 반환한다. 사전 시도가 앞에서부터 확인하고, 쓸 수 없으면 다음 후보로 넘어간다.
        라이브러리 표, 같은 메이저의 최신, 낮은 상위 메이저의 최신, Nexus 검색, 이름 탐색 순이다.
        빈 목록이면 jakarta 빌드로 확인된 후보가 없는 것이다."""
        ok = self.verified
        same = sorted((b for b in ok if b.source == "same"), key=lambda b: _vkey(b.version), reverse=True)
        higher = sorted((b for b in same if b.major_change), key=lambda b: major_of(b.version) or 0)
        return [*(b for b in ok if b.source == "table"), *(b for b in same if not b.major_change), *higher,
                *(b for b in ok if b.source == "nexus-search"), *(b for b in ok if b.source == "name-probe")]

    def searched_text(self) -> str:
        """인수인계와 힌트에 쓸 조회 기록 한 문장을 만든다. 무엇을 어디서 찾았고 결과가 어땠는지 담는다."""
        parts = list(self.searched)
        if self.probed:
            found = [b for b in self.builds if b.source == "name-probe"]
            parts.append(f"probed {len(self.probed)} name(s) ({shown(self.probed)}): "
                         + (", ".join(b.coordinates for b in found) if found else "none found"))
        if self.error and not parts:
            parts.append(self.error)
        return "; ".join(parts) or "nothing searched"

    def hint_lines(self) -> list[str]:
        """프롬프트 "Dependency versions" 절에 넣을 줄을 만든다.
        후보의 줄은 ``candidate_lines``가 만든다. 후보가 없으면 조회 내용을 한 줄로 남긴다."""
        out = candidate_lines(self.key, self.builds, self.best())
        if not out and not self.off:
            out.append(f"no jakarta build of {self.key} was found in the repository ({self.searched_text()})")
        return out

    @property
    def off(self) -> bool:
        """설정(``libraries.discover_jakarta_builds: false``)으로 탐색을 껐으면 True를 반환한다.
        이때는 jakarta 빌드가 없다고 말하지 않는다."""
        return any(x.startswith("discovery off (") for x in self.searched)


def candidate_lines(key: str, builds: list[JakartaBuild], best: JakartaBuild | None = None) -> list[str]:
    """라이브러리 ``key``의 후보를 프롬프트에 넣을 줄로 만든다. 후보마다 한 줄이다.
    사전 시도가 고르는 빌드(``best``)를 맨 앞에 두고 나머지는 찾은 순서로 둔다.
    확인된 후보와 확인되지 않은 후보를 각각 MAX_SHOWN개까지 넣고 나머지는 개수만 한 줄로 적는다.
    javax 빌드로 확인된 후보는 넣지 않는다. 빈 목록이면 보여 줄 후보가 없는 것이다."""
    out: list[str] = []
    verified = unverified = 0
    for b in sorted(builds, key=lambda x: x is not best):  # 정렬은 순서를 유지한다. best만 앞으로 온다
        if b.javax:
            continue                                       # javax 빌드는 후보가 아니다
        if b.verified:
            verified += 1
            if verified <= MAX_SHOWN:
                out.append(f"repository also has {b.text()} — a jakarta build of {key}: switch the declaration "
                           f"to it instead of working around the javax API")
            continue
        unverified += 1
        if unverified <= MAX_SHOWN:
            out.append(f"repository also lists {b.text()} — not verified as a jakarta build, not applied "
                       f"automatically")
    if verified > MAX_SHOWN:
        out.append(f"repository also has {verified - MAX_SHOWN} more verified jakarta build(s) of {key}")
    if unverified > MAX_SHOWN:
        out.append(f"repository also lists {unverified - MAX_SHOWN} more candidate(s) — not verified as a jakarta "
                   f"build, not applied automatically")
    return out


# ---------------------------------------------------------------------------------------------------------------------
# 이름 규칙
# ---------------------------------------------------------------------------------------------------------------------
def stem(name: str) -> str:
    """이름 끝의 숫자와 그 앞 구분자를 떼어 반환한다. 예를 들어 ``grid8``은 ``grid``가 된다."""
    m = _DIGITS_RE.match(name or "")
    return (m.group("stem") or name) if m else (name or "")


def digit_variants(name: str, steps: int = 2) -> list[str]:
    """이름 끝의 숫자를 1부터 ``steps``까지 올린 이름 목록을 만든다. ``grid8``이면 ``grid9``, ``grid10``이다.
    jakarta용 빌드를 다음 번호의 이름으로 내는 공급사가 있어서, 저장소에서 찾아볼 이름으로 쓴다.
    이름이 숫자로 끝나지 않으면 빈 목록이다. 그때는 번호를 올린 이름은 찾지 않는다."""
    m = _DIGITS_RE.match(name or "")
    if not m:
        return []
    n = int(m.group("n"))
    return [f"{m.group('stem')}{m.group('sep')}{n + k}" for k in range(1, steps + 1)]


def sibling_names(group: str, artifact: str, limit: int = DEFAULT_MAX_PROBES) -> list[tuple[str, str]]:
    """탐색할 형제 좌표를 가능성이 높은 순으로 ``limit``개까지 만든다.
    ``-jakarta``를 붙인 이름, 숫자를 올린 이름, ``ee9``와 ``ee10`` 이름 순이다.
    groupId만 올린 좌표(``com.vendor9:vendor8``)는 만들지 않는다.

    Digits are raised on the artifactId AND the group's last segment together first, then on the artifactId
    alone."""
    out: list[tuple[str, str]] = []

    def add(g: str, a: str) -> None:
        if (g, a) != (group, artifact) and (g, a) not in out and g and a:
            out.append((g, a))

    add(group, f"{artifact}-jakarta")
    a_up = digit_variants(artifact)
    head, _, last = group.rpartition(".")
    g_up = [f"{head}.{x}" if head else x for x in digit_variants(last)]
    for a2, g2 in zip(a_up, g_up):                    # 둘 다 올린다. com.example.grid9:grid9, 다음은 grid10
        add(g2, a2)
    for a2 in a_up:                                   # artifactId만 올린다. com.example.grid8:grid9
        add(group, a2)
    add(group, f"{artifact}_jakarta")
    add(group, f"{artifact}.jakarta")
    add(group, f"jakarta-{artifact}")
    add(group, f"{artifact}-jakarta-ee")
    add(group, f"{artifact}-ee10")
    add(group, f"{artifact}-ee9")
    for a2, g2 in zip(a_up, g_up):                    # 올린 좌표에 -jakarta를 붙인 이름은 마지막에 본다
        add(g2, f"{a2}-jakarta")
    return out[: max(0, int(limit))]


def artifact_names_jakarta(artifact_id: str) -> bool:
    """artifactId의 토큰에 ``jakarta``가 있는지 반환한다.
    이름에 jakarta가 있으면(``dext5-jakarta``) 공급사가 표시한 빌드로 보고, 그것만으로 확인된 것으로 친다."""
    return any(t.lower() == "jakarta" for t in re.split(r"[-_.]", artifact_id or "") if t)


def qualifier_is_jakarta(version: str) -> bool:
    """버전에 ``jakarta`` 토큰이 있는지(``2.0.5-jakarta``) 반환한다. 그것만으로 jakarta 빌드로 확인한다."""
    return any(t.lower() == "jakarta" for t in _TOKEN_RE.findall(version or ""))


# ---------------------------------------------------------------------------------------------------------------------
# jar 검사
# ---------------------------------------------------------------------------------------------------------------------
def scan_jar(data: bytes, max_classes: int = MAX_CLASS_ENTRIES) -> Optional[bool]:
    """jar가 jakarta 빌드인지 class 파일을 보고 판단한다.
    ``jakarta/<ee>/``를 참조하면 True, ``javax/<ee>/``만 참조하면 False다. 둘 다 없거나 zip이 깨졌으면 None이다.
    상수 풀을 파싱하지 않고 바이트를 검색한다. JDK의 ``javax.annotation.processing``은 세지 않는다."""
    jakarta = javax = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            n = 0
            for info in zf.infolist():
                if not info.filename.endswith(".class") or info.is_dir():
                    continue
                n += 1
                if n > max_classes:
                    break
                try:
                    blob = zf.read(info)
                except Exception:  # noqa: BLE001 - 읽지 못한 항목은 건너뛴다
                    continue
                if any(r in blob for r in _JAKARTA_REFS):
                    jakarta += 1
                cleaned = blob
                for skip in _JAVAX_NOT_EE:
                    cleaned = cleaned.replace(skip, b"")
                if any(r in cleaned for r in _JAVAX_REFS):
                    javax += 1
    except Exception as e:  # noqa: BLE001 - zip이 아니거나 덜 받은 파일
        log.debug("jar scan: %s: %s", type(e).__name__, e)
        return None
    if jakarta and not javax:
        return True
    if javax and not jakarta:
        return False
    return True if jakarta else None


# ---------------------------------------------------------------------------------------------------------------------
# 탐색
# ---------------------------------------------------------------------------------------------------------------------
def _cfg_int(cfg: Any, name: str, default: int) -> int:
    try:
        return max(0, int(getattr(getattr(cfg, "libraries", None), name, default)))
    except (TypeError, ValueError):
        return default


def _cfg_bool(cfg: Any, name: str, default: bool) -> bool:
    return bool(getattr(getattr(cfg, "libraries", None), name, default))


def _newest_release(versions: list[str], include_prerelease: bool = False) -> Optional[str]:
    vs = [v for v in versions or [] if v and (include_prerelease or not is_prerelease(v))]
    return max(vs, key=_vkey) if vs else None


class _Verifier:
    """후보 하나가 jakarta 빌드인지 확인하는 클래스.
    조회 횟수 상한 안에서 버전 한정어, pom, jar 검사 순으로 확인한다.
    탐색 한 번의 시간 예산도 여기서 센다. 검색 결과 확인과 jar 검사가 예산 하나를 나눠 쓴다."""

    def __init__(self, lookup: Any, cfg: Any) -> None:
        self.lookup = lookup
        self.scans_left = _cfg_int(cfg, "max_jar_scans", DEFAULT_MAX_JAR_SCANS)
        self.max_bytes = _cfg_int(cfg, "max_jar_scan_mb", DEFAULT_MAX_JAR_SCAN_MB) * 1024 * 1024
        self.scanned: dict[tuple[str, str, str, Optional[str]], Optional[bool]] = {}
        self.deadline: float | None = None                 # 첫 확인 때 정한다
        self.late_scans = 0                                # 시간이 없어서 하지 않은 jar 검사 수
        # 후보 pom의 부모 / BOM은 탐색 한 번 안에서 상한까지만 더 읽는다
        self.extra = BoundedPomFetch(lookup, extra_pom_limit(cfg)) if hasattr(lookup, "pom_text") else None

    def out_of_time(self) -> bool:
        """시간 예산을 다 썼으면 True를 반환한다. 쌍 하나를 조회하거나 jar 하나를 검사하기 전에 매번 확인한다.
        처음 부를 때부터 시간을 센다."""
        now = _clock()
        if self.deadline is None:
            self.deadline = now + NEXUS_LOOKUP_BUDGET_S
        return now >= self.deadline

    def verify(self, g: str, a: str, v: str, classifier: Optional[str], pom_hint: Optional[bool] = None
               ) -> tuple[bool, str]:
        """저장소에서 찾은 후보가 정말 jakarta 빌드인지 확인해서 (확인 여부, 근거 문구)를 반환한다.
        이름과 버전 표시를 먼저 보고, 그다음 pom, 마지막으로 jar 내용을 본다. 앞에서 정해지면 뒤는 보지 않는다.
        False는 javax 빌드이거나 확인하지 못했다는 뜻이다. 둘 중 어느 쪽인지는 근거 문구로 구분한다.
        ``pom_hint``는 호출하는 쪽이 pom을 이미 읽었을 때 그 결과다. 주면 pom을 다시 받지 않는다."""
        if (classifier or "").lower() == "jakarta":
            return True, "jakarta classifier"
        if qualifier_is_jakarta(v):
            return True, "version qualifier"
        if artifact_names_jakarta(a):
            # artifactId에 jakarta가 붙은 빌드(`dext5-jakarta:21.1`)는 공급사가 표시한 것이다. pom, jar는 더 보지 않는다
            return True, "artifactId names jakarta"
        pj = pom_hint
        if pj is None:
            try:
                text = self.lookup.pom_text(g, a, v)
            except Exception:  # noqa: BLE001
                text = None
            pj = pom_is_jakarta(text, self.extra) if text else None
        if pj is True:
            return True, "pom declares jakarta.*"
        if pj is False:
            return False, "pom declares javax.*"
        key = (g, a, v, classifier)
        if key not in self.scanned:
            verdict: Optional[bool] = None
            can_scan = self.scans_left > 0 and hasattr(self.lookup, "jar_bytes")
            late = can_scan and self.out_of_time()
            self.late_scans += late
            if can_scan and not late:
                self.scans_left -= 1
                try:
                    data = self.lookup.jar_bytes(g, a, v, classifier, max_bytes=self.max_bytes)
                except Exception as e:  # noqa: BLE001
                    log.debug("jar_bytes(%s:%s:%s): %s", g, a, v, e)
                    data = None
                verdict = scan_jar(data) if data else None
                self.scanned[key] = verdict
            else:
                self.scanned[key] = None
                return False, "pom silent, jar not scanned"
        verdict = self.scanned[key]
        if verdict is True:
            return True, "jar scan ✓"
        if verdict is False:
            return False, "jar scan: javax"
        return False, "pom silent, jar inconclusive"


def class_names(data: bytes) -> Optional[frozenset[str]]:
    """jar에 든 class 엔트리 이름(``com/x/Foo.class``)을 모두 반환한다. 어떤 클래스를 제공하는 jar인지 확인할 때 쓴다.
    None이면 zip이 깨졌거나 항목이 너무 많아 읽지 못한 것이다. 그때는 클래스가 없다고 판단하지 않는다."""
    from sbmig.analyze.packaged import Caps, _open_zip
    try:
        with _open_zip(io.BytesIO(data), len(data), Caps(), "jar") as zf:
            return frozenset(n for n in (i.filename for i in zf.infolist()) if n.endswith(".class"))
    except Exception as e:  # noqa: BLE001 - zip이 아니거나 덜 받은 파일
        log.debug("jar class list: %s: %s", type(e).__name__, e)
        return None


class JarClassCheck:
    """후보 jar에 프로젝트가 쓰는 클래스가 있는지 확인하는 클래스. 이름만 비슷한 다른 라이브러리로 바꾸지 않기 위해 쓴다.
    라이브러리 하나에 하나를 만든다. jar 크기, 개수, 시간 상한은 jar 검사와 같은 값이고 따로 센다.
    jar 검사가 상한을 다 썼어도 pom으로 확인된 후보를 확인할 수 있어야 하기 때문이다."""

    def __init__(self, lookup: Any, cfg: Any) -> None:
        self.lookup = lookup
        self.max_jars = _cfg_int(cfg, "max_jar_scans", DEFAULT_MAX_JAR_SCANS)
        self.max_mb = _cfg_int(cfg, "max_jar_scan_mb", DEFAULT_MAX_JAR_SCAN_MB)
        self.deadline: float | None = None                 # 첫 jar를 읽을 때 정한다
        self.names: dict[str, Optional[frozenset[str]]] = {}

    def holds(self, b: JakartaBuild, fqcn: str) -> tuple[Optional[bool], str]:
        """후보 ``b``의 jar에 ``fqcn`` 클래스가 있는지와, 있지 않을 때의 이유를 반환한다.
        False는 jar를 읽었는데 클래스가 없다는 뜻이다. None은 상한에 걸렸거나 jar를 읽지 못해 확인하지 못했다는 뜻이다.
        둘 다 적용하지 않지만, None인 후보는 다른 라이브러리라고 말하지 않는다."""
        from .class_provider import class_entries
        key = b.coordinates
        if key not in self.names:
            now = _clock()
            if self.deadline is None:
                self.deadline = now + NEXUS_LOOKUP_BUDGET_S
            if len(self.names) >= self.max_jars:
                return None, f"its classes were not checked: at most {self.max_jars} jars are read"
            if now >= self.deadline:
                return None, f"its classes were not checked: the time ran out after {NEXUS_LOOKUP_BUDGET_S} s"
            try:
                data = self.lookup.jar_bytes(b.group, b.artifact, b.version, b.classifier,
                                             max_bytes=self.max_mb * 1024 * 1024)
            except Exception as e:  # noqa: BLE001 - 읽지 못한 jar는 확인하지 못한 것으로 둔다
                log.debug("jar_bytes(%s): %s: %s", key, type(e).__name__, e)
                data = None
            self.names[key] = class_names(data) if data else None
        names = self.names[key]
        if names is None:
            return None, f"its classes were not checked: the jar could not be read (at most {self.max_mb} MB)"
        if any(e in names for e in class_entries(fqcn)):
            return True, ""
        return False, f"its jar does not hold {fqcn}"


def nexus_repository(url: str) -> tuple[str, str] | None:
    """Nexus 3 저장소 URL ``<base>/repository/<name>/``을 (base, 저장소 이름)으로 나눈다.
    그 형식이 아니면 None을 반환한다."""
    m = _NEXUS_RE.match(str(url or "").rstrip("/") + "/")
    return (m.group("base"), m.group("repo")) if m else None


def nexus_search_url(base: str, repo: str, field_name: str, pattern: str, token: str | None = None,
                     extra: dict[str, str] | None = None) -> str:
    """Nexus 3 검색 API(``service/rest/v1/search``)의 URL을 만든다. ``token``은 다음 페이지 표시다.
    ``extra``는 더 붙일 검색 조건이다(예: ``version``)."""
    q = {"repository": repo, field_name: pattern, **(extra or {})}
    if token:
        q["continuationToken"] = token
    return f"{base}/service/rest/v1/search?{urllib.parse.urlencode(q)}"


def parse_nexus_search(text: str) -> tuple[list[dict[str, Any]], str | None]:
    """Nexus 3 검색 응답에서 (컴포넌트 목록, 다음 페이지 표시)를 꺼낸다.
    컴포넌트는 ``group``, ``name``, ``version``을 가진 dict다. JSON이 아니면 ValueError를 던진다.

    Shared by the Jakarta stem search and the bundled-jar name search (`sbmig.analyze.jar_coords`)."""
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("not a Nexus search answer")  # noqa: TRY004 - 호출하는 쪽은 ValueError로 응답 오류를 받는다
    items = [it for it in (data.get("items") or []) if isinstance(it, dict)]
    token = data.get("continuationToken") or None
    return items, (str(token) if token else None)


def _nexus_search(lookup: Any, group: str, artifact: str, d: JakartaDiscovery) -> list[tuple[str, str]]:
    """Nexus 3 검색 API로 이름이 비슷한 라이브러리를 찾는다.
    artifactId 그대로, 끝 숫자를 뗀 이름으로 시작하는 것, 그 이름이나 groupId가 들어간 것 순서로 검색한다.
    와일드카드로 시작하는 검색은 새 버전의 Nexus가 HTTP 400으로 거절할 수 있어서 마지막에 한다.
    현재 좌표는 빼고 최대 NEXUS_MAX_PAIRS개를 반환한다. artifactId가 같은 것이 먼저이고, 그 안에서는 버전이 높은 순이다.
    호출하는 쪽이 이 순서대로 모두 확인한다. 순서는 확인된 빌드 중 무엇을 고를지와 어느 jar를 먼저 검사할지를 정한다.
    조회한 내용은 ``d.searched``에, 찾은 좌표 전부는 ``d.found``에 남긴다.
    빈 목록이면 이름이 맞는 것이 없거나 검색할 수 없었던 것이다. 어느 쪽인지는 ``d.searched``의 문장에 있다."""
    urls: list[str] = []
    try:
        if hasattr(lookup, "repository_urls"):
            urls = [u for u, _c, _o in lookup.repository_urls()]
        else:
            u = lookup.repository_url()
            urls = [u] if u else []
    except Exception:  # noqa: BLE001
        urls = []
    bases: list[tuple[str, str]] = []
    hosts: set[str] = set()
    for u in urls:
        br = nexus_repository(u)
        if br is None:
            continue
        host = urllib.parse.urlsplit(br[0]).netloc
        if host in hosts:
            continue
        hosts.add(host)
        bases.append(br)
    if not bases:
        d.searched.append("Nexus search: no Nexus 3 repository URL (skipped)")
        return []
    st, gst = stem(artifact), stem(group.rpartition(".")[2] or group)
    queries: list[tuple[str, str]] = []
    if len(st) >= STEM_MIN_CHARS:
        queries += [("name", artifact), ("name", f"{st}*"), ("name", f"*{st}*")]
    if len(gst) >= STEM_MIN_CHARS and gst != st:
        queries.append(("group", f"*{gst}*"))
    if not queries:
        d.searched.append(f"Nexus search: stem of {artifact} too short (skipped)")
        return []
    highest: dict[tuple[str, str], str] = {}             # (group, name)마다 검색에 나온 가장 높은 버전. 순서는 찾은 순서다
    answered: list[str] = []
    refused: list[str] = []                              # 서버가 HTTP 400으로 거절한 검색
    failed: list[str] = []                               # 응답이 없거나 검색 결과가 아닌 응답을 받은 검색
    unasked: list[str] = []                              # 페이지 상한 때문에 하지 않은 검색
    for base, repo in bases:
        base_url = next((u for u in urls if u.startswith(base)), base)
        pages_left = NEXUS_HOST_PAGES
        for field_name, pattern in queries:
            token: Optional[str] = None
            query = f"{field_name}={pattern}"
            if pages_left <= 0:
                unasked.append(query)
                continue
            for _page in range(min(NEXUS_PAGES, pages_left)):
                pages_left -= 1
                search = nexus_search_url(base, repo, field_name, pattern, token)
                try:
                    text = lookup._fetch(search, None, base_url) if hasattr(lookup, "repository_urls") \
                        else lookup._fetch(search)
                except Exception as e:  # noqa: BLE001
                    log.debug("nexus search %s: %s", search, e)
                    text = None
                if not text:
                    why = str(getattr(lookup, "_last_error", "") or "")
                    (refused if why.startswith("HTTP 400") else failed).append(query)
                    break
                try:
                    items, next_token = parse_nexus_search(text)
                except ValueError:
                    failed.append(query)
                    break
                if base not in answered:
                    answered.append(base)
                for item in items:
                    g2, a2 = str(item.get("group") or ""), str(item.get("name") or "")
                    if not g2 or not a2 or (g2, a2) == (group, artifact) or max(len(g2), len(a2)) > MAX_NAME_CHARS:
                        continue
                    if st.lower() not in a2.lower() and stem(a2).lower() != st.lower():
                        continue                  # 검색 결과가 넓다. 앞부분이 같은 이름만 남긴다
                    v2 = str(item.get("version") or "")
                    known = highest.setdefault((g2, a2), v2)
                    if v2 and (not known or _vkey(v2) > _vkey(known)):
                        highest[(g2, a2)] = v2
                token = next_token
                if not token:
                    break
    # artifactId가 같은 쌍이 먼저다. 이름만 비슷한 다른 라이브러리의 버전이 높다고 앞에 오면 안 된다
    # 정렬은 순서를 유지하므로 버전이 같은 쌍은 찾은 순서대로 남는다. 버전을 모르는 쌍은 각 묶음의 맨 뒤다
    ordered = sorted(highest, key=lambda p: (p[1].lower() == artifact.lower(), bool(highest[p]), _vkey(highest[p])),
                     reverse=True)
    d.found = [f"{g}:{a}" for g, a in ordered]
    what = " / ".join(f"{f}={p}" for f, p in queries)
    if not answered and not refused:
        d.searched.append(f"Nexus search {what}: no answer from " + ", ".join(b + "/service/rest/v1/search" for b, _r in bases))
        return []
    # 거절되거나 실패한 검색이 있으면 다른 아티팩트가 없다고 쓰지 않는다. 다 찾아본 것이 아니다
    gaps = [f"{why}: {', '.join(dict.fromkeys(q))}" for why, q in (
        ("search pattern refused with HTTP 400", refused), ("no answer", failed),
        (f"not asked after {NEXUS_HOST_PAGES} pages", unasked)) if q]
    d.searched.append(f"Nexus search {what} at {', '.join(answered or [b for b, _r in bases])}: "
                      + (shown(d.found) if d.found else "no other artifact in the answers" if gaps
                         else "no other artifact with that stem")
                      + (f" ({', '.join(gaps)})" if gaps else ""))
    return ordered[:NEXUS_MAX_PAIRS]


def discover_jakarta_builds(lookup: Any, group: str, artifact: str, current: Optional[str], *,
                            table_entry: Any = None, cfg: Any = None, rv: Any = None) -> JakartaDiscovery:
    """``group:artifact``의 jakarta 빌드를 찾는다.
    결과는 ``lookup``에 (g, a, current)별로 캐시한다. 예외를 던지지 않고 실패는 ``error``에 남긴다.
    ``rv``를 넘기면 저장소 후보를 다시 조회하지 않는다.

    Source order and verification: module docstring."""
    key = f"{group}:{artifact}"
    cur = current if current and "${" not in current else None
    cache = getattr(lookup, "_jakarta_cache", None)
    if cache is None:
        try:
            cache = lookup._jakarta_cache = {}
        except Exception:  # noqa: BLE001 - 속성을 받지 않는 lookup이면 캐시 없이 간다
            cache = {}
    ck = (group, artifact, cur)
    if ck in cache:
        return cache[ck]
    d = JakartaDiscovery(key=key, current=cur)
    try:
        _discover(lookup, group, artifact, cur, d, table_entry, cfg, rv)
    except Exception as e:  # noqa: BLE001 - 탐색은 보조 기능이라 케이스를 실패시키지 않는다
        log.debug("jakarta discovery %s: %s: %s", key, type(e).__name__, e)
        d.error = d.error or f"{type(e).__name__}: {e}"[:120]
    cache[ck] = d
    if d.verified:
        log.info("jakarta 빌드 탐색 %s: %s", key, "; ".join(b.text() for b in d.verified[:3]))
    else:
        log.info("jakarta 빌드 탐색 %s: 없음 (%s)", key, d.searched_text()[:300])
    return d


def _discover(lookup: Any, group: str, artifact: str, cur: Optional[str], d: JakartaDiscovery,
              entry: Any, cfg: Any, rv: Any = None) -> None:
    """jakarta 빌드 후보를 찾아 확인하고 결과를 ``d``에 채운다. ``discover_jakarta_builds``의 본문이다.
    라이브러리 표 -> 같은 좌표의 새 버전 -> Nexus 검색 -> 이름 규칙으로 만든 형제 좌표 순서로 찾는다.
    찾은 후보는 ``d.builds``에, 어디를 찾아봤는지는 ``d.searched``에 남긴다.
    조회할 수단이 없거나 설정에서 껐으면 이유만 남기고 끝낸다. 저장소를 읽지 못하면 Nexus 검색부터는 건너뛴다."""
    if lookup is None:
        d.error = "no repository lookup"
        return
    if not _cfg_bool(cfg, "discover_jakarta_builds", True):
        # 문제가 생길 때 끄는 스위치. 꺼지면 확인, 형제 탐색, 사전 시도, 거절 반박을 하지 않는다
        d.searched.append("discovery off (libraries.discover_jakarta_builds: false)")
        return
    ver = _Verifier(lookup, cfg)
    include_pre = bool(getattr(lookup, "include_prerelease", False))
    cur_major = major_of(cur) if cur else None
    seen: set[tuple[str, str, str, Optional[str]]] = set()
    jk = str(getattr(entry, "jakarta_key", "") or "") if entry is not None else ""
    # 선언이 이미 표의 jakarta 좌표에 있을 때만 채운다. 그때는 이 버전부터 jakarta 빌드로 본다
    since = str(getattr(entry, "jakarta_since", "") or "") if jk == f"{group}:{artifact}" else ""

    def add(g: str, a: str, v: str, classifier: Optional[str], source: str, pom_hint: Optional[bool] = None) -> None:
        k = (g, a, v, classifier)
        if k in seen:
            return
        seen.add(k)
        if source == "table" or (since and source == "same" and _vkey(v) >= _vkey(since)):
            ok, how = True, TABLE_HOW     # 사람이 만든 표라서 따로 확인하지 않는다
        else:
            ok, how = ver.verify(g, a, v, classifier, pom_hint)
        major_change = (g, a) == (group, artifact) and cur_major is not None and (major_of(v) or 0) > cur_major
        d.builds.append(JakartaBuild(group=g, artifact=a, version=v, classifier=classifier, source=source,
                                     verified=ok, how=how, major_change=major_change))

    # (a) 라이브러리 표: 다른 좌표(`jakarta_key`)나 같은 좌표의 classifier jar
    if since and cur and _vkey(cur) >= _vkey(since):
        # 이미 jakarta 빌드 좌표에 jakarta 버전으로 선언돼 있다. 같은 것으로 바꾸거나 다른 이름을 찾지 않는다
        d.searched.append(f"library table: {jk} {cur} (jakarta since {since})")
        return
    if jk and jk.count(":") == 1 and jk != f"{group}:{artifact}":
        tg, ta = jk.split(":")
        try:
            vs = list(lookup.versions(tg, ta) or [])
        except Exception:  # noqa: BLE001
            vs = []
        v = _newest_release(vs, include_pre) or str(getattr(entry, "version", "") or "")
        if v:
            add(tg, ta, v, getattr(entry, "classifier", None), "table",
                pom_hint=True if not vs else None)      # 저장소를 읽지 못하면 표의 정보를 믿는다
            d.searched.append(f"library table: {jk} {v}" + ("" if vs else " (repository unreadable; the table's version)"))
        else:
            d.searched.append(f"library table: {jk} lists no release")
    elif entry is not None and getattr(entry, "classifier", None) and getattr(entry, "version", None):
        add(group, artifact, str(entry.version), str(entry.classifier), "table", pom_hint=True)
        d.searched.append(f"library table: classifier {entry.classifier} at {entry.version}")

    # (b) 같은 좌표: 같은 메이저의 새 릴리스, 다음은 상위 메이저. 호출자가 rv를 주면 다시 조회하지 않는다
    if rv is None:
        try:
            rv = lookup.candidates(f"{group}:{artifact}", cur)
        except Exception as e:  # noqa: BLE001
            rv = None
            d.error = f"{type(e).__name__}: {e}"[:120]
    try:
        remote = lookup.remote_failures(group, artifact) if hasattr(lookup, "remote_failures") else ""
    except Exception:  # noqa: BLE001
        remote = ""
    if remote:
        d.searched.append(remote + "; local repository only")
    if rv is not None and (rv.same_major or rv.higher):
        checked = 0
        for c in reversed(list(rv.same_major)):
            add(group, artifact, c.version, None, "same", pom_hint=c.jakarta)
            checked += 1
        for c in reversed(list(rv.higher)):
            add(group, artifact, c.version, None, "same", pom_hint=c.jakarta)
            checked += 1
        same_ok = [b for b in d.builds if b.source == "same" and b.verified]
        d.searched.append(f"same coordinates: {checked} release(s) newer than {cur or '?'} checked, "
                          + (", ".join(b.version for b in same_ok) + " jakarta" if same_ok else "none jakarta"))
    elif rv is not None:
        d.searched.append(f"same coordinates: no newer release" + (f" ({rv.error})" if rv.error else ""))

    if not hasattr(lookup, "versions") or (rv is not None and rv.error and not rv.same_major and not rv.higher
                                           and "not found" not in rv.error):
        # 저장소를 아예 읽지 못했으면 형제 이름도 찾을 수 없다. 조회 기록만 남기고 끝낸다
        d.searched.append("sibling search skipped: the repository could not be read")
        return
    # (c) 이름 앞부분으로 Nexus 검색
    pairs: list[tuple[str, str]] = []
    if _cfg_bool(cfg, "nexus_search", True):
        began = _clock()
        ordered = _nexus_search(lookup, group, artifact, d)
        if ver.deadline is not None:
            ver.deadline += _clock() - began               # 검색 페이지를 읽은 시간은 예산에서 빼지 않는다
        for g2, a2 in ordered:
            if ver.out_of_time():
                break
            pairs.append((g2, a2))
            try:
                vs = list(lookup.versions(g2, a2) or [])
            except Exception:  # noqa: BLE001
                vs = []
            v = _newest_release(vs, include_pre)
            if v:
                add(g2, a2, v, None, "nexus-search")
        if len(pairs) < len(d.found):
            # 다 보지 못했으면 그 사실을 검색 기록에 적는다. 없다는 말이 모두 확인했다는 뜻으로 읽히면 안 된다
            why = (f"the time for these lookups ran out after {NEXUS_LOOKUP_BUDGET_S} s" if len(pairs) < len(ordered)
                   else f"at most {NEXUS_MAX_PAIRS} are checked")
            d.searched[-1] += f" (checked {len(pairs)} of {len(d.found)} copies: {why})"
    # (d) 이름 규칙으로 형제 좌표 탐색
    limit = _cfg_int(cfg, "max_jakarta_probes", DEFAULT_MAX_PROBES)
    for g2, a2 in sibling_names(group, artifact, limit):
        if (g2, a2) in pairs:
            continue
        d.probed.append(a2 if g2 == group else f"{g2}:{a2}")
        try:
            vs = list(lookup.versions(g2, a2) or [])
        except Exception:  # noqa: BLE001
            vs = []
        v = _newest_release(vs, include_pre)
        if v:
            add(g2, a2, v, None, "name-probe")
    if ver.late_scans:
        d.searched.append(f"{ver.late_scans} jar(s) not scanned: the time for these lookups ran out after "
                          f"{NEXUS_LOOKUP_BUDGET_S} s")


# ---------------------------------------------------------------------------------------------------------------------
# 진단 명령 `sbmig repo-probe`
# ---------------------------------------------------------------------------------------------------------------------
def probe_report(lookup: Any, group: str, artifact: str, current: Optional[str], *, table_entry: Any = None,
                 cfg: Any = None) -> list[str]:
    """``sbmig repo-probe g:a[:v]``가 출력할 줄을 만든다.
    폐쇄망 PC에서는 settings.xml을 보여 줄 수 없다. 대신 저장소 조회 결과를 한 화면에 보여 준다.
    조회한 URL과 응답, 찾은 버전, 후보가 jakarta인지, 탐색 결과가 들어간다.
    마지막 줄은 ``REPO-PROBE ok|none …`` 요약이다. 예외를 던지지 않는다."""
    out: list[str] = []
    key = f"{group}:{artifact}"
    try:
        out.append(f"REPO-PROBE {key}" + (f" (current {current})" if current else ""))
        srcs = list(lookup.repository_urls()) if hasattr(lookup, "repository_urls") else []
        files = list(getattr(lookup, "settings_files", []) or [])
        out.append("settings read: " + (", ".join(files) if files else "none (no ~/.m2/settings.xml, no build.settings_file, "
                                                                  "no global settings)"))
        for m in list(getattr(lookup, "settings_missing", []) or []):
            out.append(f"settings looked for but not read: {m}")
        # build.repository_url 값을 그대로 출력한다. not set이면 yml을 -c로 주지 않았거나 키가 build: 아래에 없다
        c = cfg if cfg is not None else getattr(lookup, "cfg", None)
        explicit = getattr(getattr(c, "build", None), "repository_url", None)
        if explicit and str(explicit).strip():
            out.append(f"build.repository_url: {str(explicit).strip()} (asked first, never mirrored, not subject to the HTTP blocker)")
        else:
            out.append("build.repository_url: not set — the set below is the settings mirrors / repositories, the poms' "
                       "<repositories> and Central only (set it under build: in the company yml and run with -c <yml>)")
        if getattr(lookup, "project_root", None) is None:
            out.append("pom <repositories>: not included (no --project given; a run reads the project's poms)")
        out.append("repositories (in order — settings mirrors by their mirrorOf rules, then unmirrored repositories):")
        for i, (u, c, o) in enumerate(srcs, 1):
            out.append(f"  {i}. {u}  [{o}; credentials: {'yes' if c else 'no'}]")
        if not srcs:
            out.append("  (none — offline and no mirror / repository URL)")
        for n in getattr(lookup, "url_notes", []) or []:
            out.append(f"  note: {n}")
        versions = list(lookup.versions(group, artifact) or [])
        out.append(f"maven-metadata.xml of {key}:")
        trace = lookup.lookup_trace(group, artifact) if hasattr(lookup, "lookup_trace") else []
        for u, o in trace:
            out.append(f"  {u} → {o}")
        if not trace:
            out.append("  (no repository asked)")
        pre = [v for v in versions if is_prerelease(v)]
        out.append("versions: " + (", ".join(versions) if versions else "none")
                   + (f" (prerelease, filtered unless libraries.include_prerelease: {', '.join(pre)})" if pre else ""))
        rv = lookup.candidates(key, current)
        if rv.error:
            out.append(f"lookup note: {rv.error}")
        if rv.same_major or rv.higher:
            ver = _Verifier(lookup, cfg)
            def line(c: Any) -> str:
                ok, how = ver.verify(group, artifact, c.version, None, c.jakarta)
                return f"{c.version} ({'jakarta ✓' if ok else 'not verified'} — {how})"
            out.append("same major: " + (", ".join(line(c) for c in rv.same_major) or "no newer release"))
            out.append("higher majors: " + (", ".join(line(c) for c in rv.higher) or "none"))
        d = discover_jakarta_builds(lookup, group, artifact, current, table_entry=table_entry, cfg=cfg)
        out.append("discovery:")
        for b in d.builds:
            out.append(f"  {b.text()}")
        if not d.builds:
            out.append("  no candidate")
        out.append(f"searched: {d.searched_text()}")
        best = d.best()
        out.append(f"REPO-PROBE {'ok' if best else 'none'} {key} versions={len(versions)} "
                   f"jakarta={best.coordinates if best else '-'} repositories={len(srcs)}")
    except Exception as e:  # noqa: BLE001
        out.append(f"REPO-PROBE FAIL {key}: {type(e).__name__}: {e}")
    return out
