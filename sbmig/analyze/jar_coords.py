"""jar 파일 하나에 맞는 Maven 좌표를 찾는 모듈. pom에 선언되지 않은 jar와 Ant 프로젝트의 lib jar에 쓴다.
jar 안의 ``pom.properties``, jar 이름 표, sha1 저장소 조회, 파일 이름으로 저장소 검색 순서로 찾는다.

Analyze's bundled-jar scan (``sbmig.analyze.bundled_jars``) calls :func:`resolve_jar_scan` for every jar no
pom declares, in any Maven project.
Intake's :func:`sbmig.analyze.ant.synthesize_pom` calls :func:`resolve_jar` per jar; :func:`mark_used` tells
whether the sources use the jar's packages. Name table: ``knowledge/libraries/jar_names.yml`` merged with the
company table ``<kb>/jar_names.yml``. The sha1 lookup runs only with ``intake.jar_lookup`` on; MANIFEST only
feeds a note. Nothing raises: a jar without coordinates gets source unknown and a note. Tests replace
``RepositoryLookup`` with a fake, so the class is looked up in the module on every call.

Contract: docs/INTERFACES.md "v2.1j". The stem table gives g:a; the version comes from the file name.
The sha1 lookup uses the repository `sbmig.build.repo_versions.RepositoryLookup` picks
(`build.repository_url` → settings mirror → Central). MANIFEST keys used for the note:
`Implementation-Title` / `Bundle-SymbolicName`. `mark_used` reads Java imports and qualified names, JSP page
imports, class names in XML / properties. Servlet / JSP / EL APIs get scope `provided`.

Sha1 lookup assumptions: a `build.repository_url` / mirror of the form `<base>/repository/<name>/` is a Nexus 3 —
`GET <base>/service/rest/v1/search/assets?sha1=<hex>` (any other URL is used as the Nexus base as it is; Nexus 2 /
Artifactory answer 404 → a failure note); Maven Central → `https://search.maven.org/solrsearch/select?q=1:"<sha1>"`.
One base URL per run, like `RepositoryLookup`; two failures in a row → no more lookups in this run.

Name search (docs/INTERFACES.md "v2.1z-de"), the last step, only with `intake.jar_lookup` on and nothing found
before: the repository is searched for artifacts whose artifactId equals the file name's stem, ignoring case
(Nexus 3: `service/rest/v1/search?repository=<r>&name=<stem>` through `jakarta_discovery.nexus_search_url` /
`parse_nexus_search`; Central: `solrsearch/select?q=a:"<stem>"`, whose `a:` field is case-sensitive, so a stem
with upper case letters is asked once more in lower case). Accepted only when exactly one g:a answers, that g:a
has the file name's version, and the repository's jar of that version has the same content as the bundled jar
(same entries, same bytes, both ways, the manifest included; signature files and `META-INF/maven` aside:
`packaged.jar_entry_digests`). One search
per distinct stem and run (cached); the name search has its own two-in-a-row failure rule (`name_dead`), the sha1
lookup goes on; one jar download per candidate, bounded by `intake.max_jar_bytes_scan`. A candidate found and not
taken leaves `found`, the sentence the hand-over line of the jar gains (`JarCoordinate.name_search`).
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import posixpath
import re
import urllib.parse
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from sbmig.core.models import JarCoordinate
from sbmig.core.urls import shown_url, without_userinfo
from sbmig.core.workspace import detect_encoding

from .webapp_inventory import JAR_NAMES_FILE, SKIP_DIRS, jar_names

log = logging.getLogger("sbmig.analyze.jar_coords")

DEFAULT_MAX_JAR_BYTES = 64 * 1024 * 1024
MAX_PACKAGES = 40                       # 화면용 JarCoordinate.packages 상한. 사용 중인지 검사할 때는 전부 본다
MAX_REF_FILE_BYTES = 1_000_000           # 이보다 큰 텍스트 파일은 참조 검사를 건너뛴다
LOOKUP_FAILURE_LIMIT = 2                 # sha1 조회가 연속으로 이만큼 실패하면 이 실행에서는 더 조회하지 않는다
CENTRAL_HOSTS = ("repo1.maven.org", "repo.maven.apache.org", "central.maven.org")
CENTRAL_SEARCH = "https://search.maven.org/solrsearch/select?q=1:%22{sha1}%22&rows=1&wt=json"
NEXUS_SEARCH = "{base}service/rest/v1/search/assets?sha1={sha1}"
CENTRAL_NAME_SEARCH = "https://search.maven.org/solrsearch/select?q=a:%22{name}%22&rows={rows}&wt=json"
NAME_SEARCH_ROWS = 20                    # Central 이름 검색 한 번에 받는 g:a 수
NAME_SEARCH_PAGES = 3                    # Nexus 이름 검색 한 번에 넘겨 보는 페이지 수
MAX_SEARCH_NAME = 128                    # 이보다 긴 이름은 저장소에서 검색하지 않는다
NAMES_SHOWN = 5                          # 메모에 보여 주는 후보, 버전, 클래스 수
FOUND_SHOWN = 3                          # 인수인계 문장에 보여 주는 후보 수
ENTRY_NAME_SHOWN = 80                    # 메모에 보여 주는 jar 항목 이름의 최대 길이
COMPARE_READ_FACTOR = 4                  # 내용 비교에서 한쪽 jar를 풀어 읽는 양의 상한. jar 크기 상한의 배수다
COUNT_SHOWN_MAX = 9_999                  # 문장에 그대로 쓰는 수의 상한. 넘으면 "10,000 or more"로 쓴다
MAX_COORD_CHARS = 200                    # 저장소 응답의 groupId, artifactId, 버전 길이 상한

# Tomcat이 제공하는 API는 WAR에 넣으면 안 된다. 그래서 provided로 둔다.
# JSTL은 Tomcat이 제공하지 않아 WAR에 넣어야 한다. 그래서 여기 없다
PROVIDED_KEYS = frozenset({
    "javax.servlet:servlet-api", "javax.servlet:javax.servlet-api", "jakarta.servlet:jakarta.servlet-api",
    "javax.servlet.jsp:jsp-api", "javax.servlet.jsp:javax.servlet.jsp-api", "jakarta.servlet.jsp:jakarta.servlet.jsp-api",
    "javax.el:el-api", "javax.el:javax.el-api", "jakarta.el:jakarta.el-api",
    "javax.websocket:javax.websocket-api", "jakarta.websocket:jakarta.websocket-api",
})
# tomcat-servlet-api, tomcat-jsp-api, catalina, jasper 등
PROVIDED_GROUP_PREFIXES = ("org.apache.tomcat",)
# 컨테이너 API 패키지. 이것만 든 모르는 jar는 서블릿, JSP, EL API의 복사본으로 본다
CONTAINER_PACKAGES = ("javax.servlet", "javax.el", "javax.websocket", "jakarta.servlet", "jakarta.el",
                      "jakarta.websocket")
JSTL_PACKAGES = ("javax.servlet.jsp.jstl", "jakarta.servlet.jsp.jstl")
# 파일 이름에서 버전 뒤에 붙어도 버전의 일부로 보는 단어.
# 다른 단어가 붙으면 그 위치는 버전의 시작이 아니다. 예: log4j-1.2-api-2.17.1의 stem은 log4j-1.2-api
VERSION_WORDS = frozenset({
    "snapshot", "release", "final", "ga", "sp", "rc", "cr", "alpha", "beta", "milestone", "bin", "jre", "jdk",
    "java", "android", "incubating", "dev", "nightly", "ea", "pre", "preview", "redhat", "jboss", "osgi", "bundle",
    "patch", "hotfix", "fix", "sec", "jakarta", "javax", "all", "full", "nodeps", "shaded", "lite",
})
# import 없이 쓰이는 jar를 알아보는 표식. 태그 라이브러리, ServiceLoader, Spring XML 네임스페이스, web-fragment
PLUGIN_MARKERS = (("META-INF/services/", "META-INF/services"), ("META-INF/spring.handlers", "spring.handlers"),
                  ("META-INF/web-fragment.xml", "web-fragment.xml"))
REF_TEXT_EXT = frozenset({".jsp", ".jspf", ".jspx", ".tag", ".tagx", ".xml", ".properties", ".tld"})

_BOUNDARY_RE = re.compile(r"[-_](?=\d)")
# 버전이 시작하는 점. `javax.servlet-api`의 점은 뒤가 글자라서 아니다
_DOT_END_RE = re.compile(r"\.(?=[vV]?[0-9])|[-_](?=[vV][0-9])")
# 경계 바로 앞 조각이 JDK 표기(`jdk1`, `jre8`, `java11`)면 그 경계에서 나누지 않는다. `crypto.jdk1.6`은 버전이 없다
_JDK_SEGMENT_RE = re.compile(r"^(?:jdk|jre|java)[0-9]*$", re.IGNORECASE)
# 이름 표에서 점으로 끝나는 stem을 찾을 때의 경계. `v` 없이 바로 숫자가 와야 한다
_TABLE_DOT_RE = re.compile(r"\.(?=[0-9])")
# 버전을 이루는 조각. 숫자 덩어리나 글자 덩어리이고 앞에 구분자가 하나 올 수 있다
_VERSION_PART_RE = re.compile(r"([-_.]?)([A-Za-z]+|[0-9]+)")
_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
# 저장소 검색에 넣는 이름. artifactId에 쓰는 문자만 받는다
_SEARCH_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
# 저장소 응답에서 받아들이는 좌표 값. 점이나 -로 시작하지 않고 `..`이 없어야 한다
_VALID_COORD_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
# 버전에는 빌드 메타데이터의 `+`도 쓸 수 있다(`1.0.0+build.5`)
_VALID_VERSION_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.+-]*$")
_WORD_RE = re.compile(r"[A-Za-z]{2,}")
_DATE_SUFFIX_RE = re.compile(r"^(\d[\w.]*?)-\d{8}$")          # poi-3.9-20121203의 버전은 3.9
# 정규화된 이름의 패키지 부분. 소문자 조각 뒤에 클래스 이름이나 `*`가 오는 형태다
# 예: `import org.apache.commons.lang.StringUtils;`의 `org.apache.commons.lang`
# `class="com.acme.util.X"`의 `com.acme.util`
_REF_RE = re.compile(r"(?<![\w$.])([a-z_][\w$]*(?:\.[a-z_][\w$]*)+)\.(?:[A-Z][\w$]*|\*)")

JarData = bytes | bytearray | str | Path


# ------------------------------------------------------------------------------------------------ 파일 이름
def _bare(filename: str) -> str:
    """경로와 ``.jar``를 뗀 파일 이름을 반환한다."""
    name = posixpath.basename(str(filename).replace("\\", "/"))
    return name[:-4] if name.lower().endswith(".jar") else name


def _clean_version(ver: str) -> str:
    """파일 이름의 버전에서 MySQL의 ``-bin``이나 POI의 ``-20121203`` 같은 뒷부분을 뗀다."""
    v = ver[:-4] if ver.lower().endswith("-bin") else ver
    m = _DATE_SUFFIX_RE.match(v)
    return m.group(1) if m else v


def _version_ok(between: str) -> bool:
    """두 경계 사이 문자열에 버전 단어가 아닌 단어가 없으면 True를 반환한다. ``1.2-api``는 False다."""
    return all(w.lower() in VERSION_WORDS for w in _WORD_RE.findall(between))


def _version_run(text: str) -> str:
    """파일 이름의 버전 부분을 반환한다. 점 뒤에 버전 단어가 아닌 단어가 오면 그 점 앞에서 자른다.
    ``1.8.object.info``는 ``1.8``이 된다. ``4.3.30.RELEASE``와 ``1.0-sources``는 그대로다.

    Only a `.` followed by a non-version word ends the version: a `-` / `_` tail (`-sources`, `-tests`, a
    build word) stays as the splitter always kept it, and so does anything the part pattern does not read."""
    end = 0
    for m in _VERSION_PART_RE.finditer(text):
        if m.start() != end:
            return text
        sep, part = m.groups()
        # 한 글자짜리(`M2`의 M)와 버전 단어는 버전의 일부다
        if part.isalpha() and len(part) > 1 and part.lower() not in VERSION_WORDS:
            return text[:m.start()] if sep == "." else text
        end = m.end()
    return text


def _split_at_dash(bare: str) -> tuple[str, str]:
    """확장자를 뗀 jar 이름을 뒤에 숫자가 오는 `-`나 `_`에서 (이름, 버전)으로 나눈다.
    나눌 곳이 여럿이면 앞에서부터 보고, 다음 경계까지의 조각이 버전으로 보이는 곳에서 나눈다. 없으면 마지막 경계다.
    나눌 곳이 없으면 버전은 빈 문자열이다. 이때 호출하는 쪽은 `.`에서 나눌 수 있는지 다시 본다."""
    bounds = [m.start() for m in _BOUNDARY_RE.finditer(bare)]
    for i, b in enumerate(bounds):
        if b == 0:
            continue
        nxt = bounds[i + 1] if i + 1 < len(bounds) else None
        if nxt is not None and not _version_ok(bare[b + 1:nxt]):
            continue
        return bare[:b], _clean_version(bare[b + 1:])
    return bare, ""


def _split_at_dot(bare: str) -> tuple[str, str] | None:
    """버전이 없던 이름을 뒤에 숫자가 오는 첫 `.`에서 나눈다. 그런 자리가 없으면 None을 반환한다.
    - 앞부분에 영문자가 있어야 한다. `1.2.3`은 나누지 않는다
    - 경계 바로 앞 조각이 `jdk1`, `jre8`, `java11` 같은 JDK 표기면 그 경계와 바로 이어지는 숫자 경계는 건너뛴다
    - 숫자 앞에 `v` 하나가 올 수 있다. `name-v1.2`, `sec.v1.2`는 버전 1.2다
    - 버전 뒤에 점과 버전 단어가 아닌 단어가 오면 그 앞까지만 버전으로 본다

    Called only when `_split_at_dash` found no version, so a `-` / `_` boundary here is always one followed by
    `v` and a digit. A name may end with a digit (`commons-lang3.3.12.0` gives `commons-lang3`, `3.12.0`). The
    preceding segment is the text since the previous `.`, `-` or `_` (or the start). After a skipped JDK
    boundary, the boundaries that directly follow with a digits-only segment are skipped too
    (`tool.java11.2.0` keeps no version)."""
    letter = _ASCII_LETTER_RE.search(bare)
    first_letter = letter.start() if letter else len(bare)
    in_jdk = False                                  # 바로 앞 경계를 JDK 표기 때문에 건너뛰었는지
    last = -1                                       # 바로 앞 경계의 위치
    for m in _DOT_END_RE.finditer(bare):
        b = m.start()
        cut = max(bare.rfind(".", 0, b), bare.rfind("-", 0, b), bare.rfind("_", 0, b))
        segment = bare[cut + 1:b]
        # JDK 표기(`java11`) 뒤에 숫자만 이어지면(`java11.2.0`) 그것도 JDK 버전이다. 건너뛴다
        continues = in_jdk and cut == last and segment.isdigit() and segment.isascii()
        in_jdk, last = False, b
        if b == 0 or first_letter > b:
            continue
        if _JDK_SEGMENT_RE.match(segment) or continues:
            in_jdk = True
            continue
        rest = bare[b + 1:]
        if rest[:1] in ("v", "V"):
            rest = rest[1:]
        return bare[:b], _clean_version(_version_run(rest))
    return None


def stem_and_version(filename: str) -> tuple[str, str]:
    """jar 파일 이름을 (stem, 버전)으로 나눈다. 이름에 버전이 없으면 버전은 빈 문자열이다.
    - 먼저 뒤에 숫자가 오는 `-`, `_`에서 나눈다. 여기서 버전이 나오면 그 답을 그대로 쓴다
    - 버전이 안 나오면 뒤에 숫자가 오는 첫 `.`에서 나눈다. 버전 뒤에 점과 다른 단어가 오면 그 앞까지만 쓴다
    ``commons-lang-2.6.jar``는 (commons-lang, 2.6)이 된다.
    ``log4j-1.2-api-2.17.1.jar``는 (log4j-1.2-api, 2.17.1)이 된다.
    ``AcmeFilter.1.8.object.info.jar``는 (AcmeFilter, 1.8)이 된다.

    A name the `-` / `_` rule gives a version keeps that answer byte for byte (`itext-2.1.7.js6` stays
    `2.1.7.js6`: a list of version words can never be complete). The `.` rule needs an ASCII letter somewhere
    before the dot (`1.2.3.jar` stays whole), skips a dot after a JDK segment (`crypto.jdk1.6` stays whole) and
    needs an ASCII digit after it, optionally after one `v` (`sec.v1.2` gives 1.2); a `-` / `_` followed by `v`
    and a digit counts the same way."""
    bare = _bare(filename)
    stem, version = _split_at_dash(bare)
    if version:
        return stem, version
    return _split_at_dot(bare) or (stem, version)


def _table_hit(filename: str, table: dict[str, tuple[str, str]]) -> tuple[str, str, str] | None:
    """이름 표에서 파일 이름에 맞는 (groupId:artifactId, 버전, stem)을 찾는다. 없으면 None을 반환한다.
    파일 이름 전체를 먼저 찾고, 없으면 나머지가 버전처럼 보이는 가장 긴 stem을 쓴다.
    그래서 ``log4j-1.2-api-2.17.1``은 ``log4j``로 보지 않는다."""
    bare = _bare(filename)
    hit = table.get(bare.lower())
    if hit:
        return hit[0], "", bare
    for m in reversed(list(_BOUNDARY_RE.finditer(bare))):
        stem, ver = bare[:m.start()], bare[m.end():]
        hit = table.get(stem.lower()) if stem else None
        if hit and _version_ok(ver):
            return hit[0], _clean_version(ver), stem
    # 점에서 끝나는 이름(`log4j.1.2.17`)도 찾는다. 버전 뒤에 버전 단어만 있을 때만이다.
    # `log4j.1.2.17.patched`처럼 다른 말이 붙은 jar는 표로 정하지 않는다. 내용을 비교하는 단계로 넘긴다
    for m in _TABLE_DOT_RE.finditer(bare):
        stem, ver = bare[:m.start()], bare[m.end():]
        hit = table.get(stem.lower()) if stem else None
        if hit and _version_ok(ver):
            return hit[0], _clean_version(ver), stem
    return None


# ------------------------------------------------------------------------------------------------ 이름 표
@lru_cache(maxsize=8)
def _company_rows(path: str, mtime_ns: int, size: int) -> dict[str, tuple[str, str]]:
    """회사 이름 표를 읽는다. 파일을 고치면 다시 읽는다. 캐시 키는 (mtime_ns, size)다."""
    return jar_names.__wrapped__(path)


def company_jar_names_file(cfg: Any) -> Path | None:
    """회사 jar 이름 표의 경로 ``<kb dir>/<intake.company_jar_names_file>``을 반환한다.
    설정 값이 절대 경로면 그대로 쓴다. 설정이 없으면 None을 반환한다."""
    intake = getattr(cfg, "intake", None)
    name = getattr(intake, "company_jar_names_file", None) if intake is not None else None
    if not name:
        return None
    p = Path(str(name)).expanduser()
    if p.is_absolute():
        return p
    kb = getattr(cfg, "kb_dir", None)
    try:
        kb = kb() if callable(kb) else kb
    except Exception:  # noqa: BLE001 - kb 설정이 없으면 회사 표도 없다
        kb = None
    return Path(kb) / p if kb else None


def jar_name_table(cfg: Any = None) -> dict[str, tuple[str, str]]:
    """배포된 이름 표에 회사 표(``<kb>/jar_names.yml``)를 합친 표를 반환한다. 같은 stem이면 회사 표의 행을 쓴다."""
    intake = getattr(cfg, "intake", None) if cfg is not None else None
    shipped_name = getattr(intake, "jar_names_file", None) if intake is not None else None
    shipped_path = JAR_NAMES_FILE
    if shipped_name:
        resolve = getattr(cfg, "resolve_path", None)
        shipped_path = Path(resolve(shipped_name)) if callable(resolve) else Path(shipped_name)
    table = dict(jar_names(str(shipped_path)))
    company = company_jar_names_file(cfg) if cfg is not None else None
    if company is not None:
        try:
            st = company.stat()
        except OSError:
            st = None
        if st is not None and company.is_file():
            table.update(_company_rows(str(company), st.st_mtime_ns, st.st_size))
    return table


# ------------------------------------------------------------------------------------------------ jar 내용
@dataclass
class JarScan:
    """jar 내부를 검사한 결과를 담는 클래스. pom.properties 좌표, 패키지, MANIFEST 항목, 플러그인 표식, 오류를 담는다."""
    pom_properties: list[tuple[str, str, str]] = field(default_factory=list)
    packages: set[str] = field(default_factory=set)        # 클래스가 있는 모든 패키지
    manifest: dict[str, str] = field(default_factory=dict)
    # tld, META-INF/services, spring.handlers, web-fragment 표식
    markers: list[str] = field(default_factory=list)
    scanned: bool = False
    error: str = ""


def _parse_properties(text: str) -> dict[str, str]:
    """pom.properties 같은 단순한 .properties 텍스트를 딕셔너리로 읽는다."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        s = line.strip()
        if not s or s[0] in "#!":
            continue
        m = re.match(r"([^=:\s]+)\s*[=:\s]\s*(.*)$", s)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def _parse_manifest(text: str) -> dict[str, str]:
    """MANIFEST.MF의 주 섹션을 딕셔너리로 읽는다. 공백 하나로 시작하는 줄은 앞 줄에 이어 붙인다."""
    out: dict[str, str] = {}
    last = None
    for line in text.splitlines():
        if not line.strip():
            break
        if line.startswith(" ") and last:
            out[last] += line[1:]
            continue
        k, sep, v = line.partition(":")
        if sep:
            last = k.strip()
            out[last] = v.strip()
    return out


def scan_jar(data: bytes) -> JarScan:
    """jar 바이트를 열어 pom.properties 좌표, 클래스의 패키지, MANIFEST, 플러그인 표식을 모은다.
    예외를 던지지 않는다. zip이 깨졌으면 ``error``만 채운다."""
    js = JarScan()
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError, ValueError) as e:
        js.error = f"not a readable jar ({e})"
        return js
    with zf:
        js.scanned = True
        for info in zf.infolist():
            name = info.filename
            if name.endswith("/"):
                continue
            low = name.lower()
            if name.startswith("META-INF/maven/") and name.endswith("/pom.properties"):
                try:
                    props = _parse_properties(zf.read(info).decode("utf-8", errors="replace"))
                except (OSError, zipfile.BadZipFile, RuntimeError, ValueError):
                    continue
                g, a, v = props.get("groupId", ""), props.get("artifactId", ""), props.get("version", "")
                if g and a and v and "${" not in g + a + v:
                    js.pom_properties.append((g, a, v))
                continue
            if low == "meta-inf/manifest.mf":
                try:
                    js.manifest = _parse_manifest(zf.read(info).decode("utf-8", errors="replace"))
                except (OSError, zipfile.BadZipFile, RuntimeError, ValueError):
                    pass
                continue
            if low.startswith("meta-inf/") and low.endswith(".tld"):
                if "taglib (META-INF/*.tld)" not in js.markers:
                    js.markers.append("taglib (META-INF/*.tld)")
                continue
            hit = next((label for prefix, label in PLUGIN_MARKERS if name.startswith(prefix)), None)
            if hit:
                if hit not in js.markers:
                    js.markers.append(hit)
                continue
            if not name.endswith(".class"):
                continue
            rel = name
            if rel.startswith("META-INF/versions/"):
                rel = rel.split("/", 3)[3] if rel.count("/") >= 3 else ""
            elif rel.startswith("BOOT-INF/classes/"):
                rel = rel[len("BOOT-INF/classes/"):]
            elif rel.startswith("META-INF/"):
                continue
            d = posixpath.dirname(rel)
            if d:
                js.packages.add(d.replace("/", "."))
    return js


def top_packages(packages: Iterable[str]) -> list[str]:
    """패키지 집합에서 상위 패키지가 집합에 없는 것만 골라 정렬해서 반환한다."""
    out: list[str] = []
    for p in sorted(set(packages)):
        if not any(p == q or p.startswith(q + ".") for q in out):
            out.append(p)
    return out


def jar_packages(data: bytes) -> list[str]:
    """jar 클래스의 최상위 패키지 목록을 반환한다. 예: ``org.apache.commons.lang``"""
    return top_packages(scan_jar(bytes(data)).packages)


def is_container_api(packages: Iterable[str]) -> bool:
    """패키지가 모두 서블릿, JSP, EL, WebSocket API이면 True를 반환한다. JSTL 패키지가 있으면 False다."""
    pk = [p for p in packages if p]
    if not pk:
        return False
    if any(p == j or p.startswith(j + ".") for p in pk for j in JSTL_PACKAGES):
        return False
    return all(any(p == c or p.startswith(c + ".") for c in CONTAINER_PACKAGES) for p in pk)


def provided_scope(group_id: str, artifact_id: str) -> bool:
    """Tomcat이 제공하는 API의 좌표면 True를 반환한다. 이 jar는 scope를 provided로 둔다. JSTL은 제외한다."""
    key = f"{group_id}:{artifact_id}"
    return key in PROVIDED_KEYS or any(group_id == g or group_id.startswith(g + ".") for g in PROVIDED_GROUP_PREFIXES)


# ------------------------------------------------------------------------------------------------ sha1 조회
def nexus_base(url: str) -> str:
    """저장소 URL에서 Nexus 기본 URL을 구한다. ``<base>/repository/<name>/``이면 ``<base>/``를 반환한다.
    다른 형식의 URL은 그대로 반환한다."""
    u = (url or "").strip()
    u = u if u.endswith("/") else u + "/"
    m = re.match(r"^(.*?/)repository/[^/]+/(?:.*)?$", u)
    return m.group(1) if m else u


def is_central(url: str) -> bool:
    """URL이 Maven Central 주소인지 확인한다."""
    try:
        host = urllib.parse.urlparse(url or "").hostname or ""
    except ValueError:
        return False
    return host in CENTRAL_HOSTS


def sha1_search_url(repo_url: str, sha1: str) -> str:
    """저장소에 맞는 sha1 조회 URL을 만든다. Central이면 search.maven.org, 아니면 Nexus 3 search assets API를 쓴다."""
    if is_central(repo_url):
        return CENTRAL_SEARCH.format(sha1=sha1)
    return NEXUS_SEARCH.format(base=nexus_base(repo_url), sha1=sha1)


def _coords_from_path(path: str) -> tuple[str, str, str] | None:
    """저장소 경로 ``g/r/o/u/p/artifact/version/artifact-version.jar``에서 (g, a, v)를 꺼낸다."""
    parts = [p for p in (path or "").strip("/").split("/") if p]
    if len(parts) < 4:
        return None
    v, a, fname = parts[-2], parts[-3], parts[-1]
    if not fname.startswith(f"{a}-"):
        return None
    return ".".join(parts[:-3]), a, v


def parse_nexus_assets(text: str) -> tuple[str, str, str] | None:
    """Nexus 3 검색 응답에서 classifier가 없는 첫 jar의 (g, a, v)를 반환한다.
    그런 jar가 없으면 None을 반환한다. JSON이 아니면 ValueError를 던진다."""
    doc = json.loads(text)
    for it in (doc.get("items") or []) if isinstance(doc, dict) else []:
        if not isinstance(it, dict):
            continue
        m = it.get("maven2") if isinstance(it.get("maven2"), dict) else {}
        if m.get("classifier"):
            continue
        ext = m.get("extension") or posixpath.splitext(str(it.get("path") or ""))[1].lstrip(".")
        if ext and ext != "jar":
            continue
        g, a = m.get("groupId"), m.get("artifactId")
        v = m.get("baseVersion") or m.get("version")
        if g and a and v:
            return str(g), str(a), str(v)
        c = _coords_from_path(str(it.get("path") or ""))
        if c:
            return c
    return None


def parse_central_search(text: str) -> tuple[str, str, str] | None:
    """search.maven.org 검색 응답의 첫 문서에서 (g, a, v)를 반환한다.
    없으면 None을 반환한다. JSON이 아니면 ValueError를 던진다."""
    doc = json.loads(text)
    docs = ((doc.get("response") or {}).get("docs") or []) if isinstance(doc, dict) else []
    for d in docs:
        if isinstance(d, dict) and d.get("g") and d.get("a") and d.get("v"):
            return str(d["g"]), str(d["a"]), str(d["v"])
    return None


def _first(names: list[str]) -> str:
    """항목 이름 앞의 셋을 길이를 줄여 ``(a, b, c, …)`` 꼴로 반환한다.
    두 jar의 내용이 다르다고 알리는 문장에서 개수 뒤에 예로 붙인다. 항목이 없으면 빈 문자열이라 개수만 남는다."""
    if not names:
        return ""
    shown = [n if len(n) <= ENTRY_NAME_SHOWN else n[:ENTRY_NAME_SHOWN] + "…" for n in names[:3]]
    return " (" + ", ".join(shown) + (", …" if len(names) > 3 else "") + ")"


def valid_coordinate(value: str, *, version: bool = False) -> bool:
    """groupId, artifactId, 버전이 좌표로 쓸 수 있는 값이면 True를 반환한다.
    영문자, 숫자, `_`, `.`, `-`만 쓰고, 점이나 -로 시작하지 않고, `..`이 없어야 한다.
    ``version``이 True면 `+`도 받는다(빌드 메타데이터). groupId와 artifactId에는 받지 않는다."""
    v = str(value or "")
    rx = _VALID_VERSION_RE if version else _VALID_COORD_RE
    return bool(v) and len(v) <= MAX_COORD_CHARS and ".." not in v and bool(rx.match(v))


def _valid_gav(g: str, a: str, v: str) -> bool:
    """groupId, artifactId, 버전이 모두 Maven 좌표로 쓸 수 있는 문자열이면 True를 반환한다.
    jar 안의 정보나 저장소 응답에서 읽은 값은 pom에 쓰기 전에 이 검사를 거친다."""
    return valid_coordinate(g) and valid_coordinate(a) and valid_coordinate(v, version=True)


def _count(n: int) -> str:
    """문장에 쓸 수를 반환한다. 9,999를 넘으면 ``10,000 or more``다."""
    return str(n) if n <= COUNT_SHOWN_MAX else "10,000 or more"


def central_name_search_url(name: str) -> str:
    """Maven Central에서 artifactId가 ``name``인 라이브러리를 찾는 검색 URL을 만든다.
    좌표를 모르는 jar를 파일 이름으로 찾을 때 쓴다."""
    return CENTRAL_NAME_SEARCH.format(name=urllib.parse.quote(name, safe=""), rows=NAME_SEARCH_ROWS)


def parse_central_name_answer(text: str) -> tuple[list[tuple[str, str]], int, int]:
    """search.maven.org 이름 검색 응답에서 (jar가 있는 (groupId, artifactId) 목록, 전체 문서 수, 받은 문서 수)를 반환한다.
    packaging이 pom인 문서는 jar가 아니라서 목록에 넣지 않는다. JSON이 아니면 ValueError를 던진다.

    Shape seen on Central: `response.numFound` and `response.docs[]` with `id` (`g:a`), `g`, `a`, `p`
    (packaging), `latestVersion`, `versionCount`, one document per g:a; the `a:` field matches case-sensitively.
    A `numFound` that is not a number counts as the documents received."""
    doc = json.loads(text)
    if not isinstance(doc, dict):
        raise ValueError("not a Central search answer")  # noqa: TRY004 - 호출하는 쪽은 ValueError로 응답 오류를 받는다
    resp = doc.get("response") if isinstance(doc.get("response"), dict) else {}
    docs = resp.get("docs") or []
    docs = docs if isinstance(docs, list) else []
    out: list[tuple[str, str]] = []
    for d in docs:
        if isinstance(d, dict) and d.get("g") and d.get("a") and str(d.get("p") or "").lower() != "pom":
            out.append((str(d["g"]), str(d["a"])))
    total = resp.get("numFound")
    total = total if isinstance(total, int) and not isinstance(total, bool) and total >= len(docs) else len(docs)
    return out, total, len(docs)


def parse_central_name_search(text: str) -> list[tuple[str, str]]:
    """search.maven.org 이름 검색 응답에서 jar가 있는 (groupId, artifactId) 목록을 반환한다.
    JSON이 아니면 ValueError를 던진다."""
    return parse_central_name_answer(text)[0]


@dataclass
class NameAnswer:
    """저장소 이름 검색 한 번의 결과를 담는 클래스. 이름이 같은 g:a 목록과 검색 응답에 있던 버전을 담는다."""
    pairs: list[tuple[str, str]] = field(default_factory=list)
    versions: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    where: str = ""
    failed: str = ""
    # 응답이 받은 것보다 많은 문서가 있다고 하면 그 전체 수. 그 이름은 여럿으로 본다
    more_than_read: int = 0
    # 페이지 상한까지 읽었는데 다음 페이지가 남았으면 True다. 끝까지 읽지 못한 답이다
    cut: bool = False
    kind: str = ""                         # central 또는 nexus


class Sha1Lookup:
    """sha1로 저장소에서 Maven 좌표를 조회하는 클래스.
    저장소 URL, 자격 증명, HTTP 요청은 ``RepositoryLookup``의 것을 쓴다.
    ``LOOKUP_FAILURE_LIMIT``번 연속 실패하면 더 조회하지 않는다. 예외를 던지지 않는다.

    Tests inject `fetch(url, credentials, timeout) -> text | None` and `repo`."""

    def __init__(self, cfg: Any, *, fetch: Any = None, repo: Any = None) -> None:
        self.cfg = cfg
        self._fetch_fn = fetch
        self._repo = repo
        self._repo_done = repo is not None
        self.failures = 0
        self.dead = ""
        self.note = ""
        self.asked = 0
        self._cache: dict[str, tuple[str, str, str] | None] = {}
        self._names: dict[tuple[str, str], NameAnswer] = {}
        self.name_failures = 0
        self.name_dead = ""
        self.found = ""                                       # 찾았지만 받지 않은 이유. 인수인계 문장
        build = getattr(cfg, "build", None)
        self.timeout = float(getattr(build, "repository_timeout_seconds", 10) or 10)
        intake = getattr(cfg, "intake", None)
        self.max_jar_bytes = int(getattr(intake, "max_jar_bytes_scan", DEFAULT_MAX_JAR_BYTES) or DEFAULT_MAX_JAR_BYTES)

    def _repository(self) -> Any:
        """``RepositoryLookup`` 인스턴스를 반환한다. 만들지 못하면 None을 반환한다.
        테스트의 가짜 구현이 적용되도록 클래스를 모듈에서 찾는다."""
        if not self._repo_done:
            self._repo_done = True
            try:
                from sbmig.build import repo_versions
                self._repo = repo_versions.RepositoryLookup(self.cfg)
            except Exception as e:  # noqa: BLE001 - 조회를 못 할 뿐 오류로 보지 않는다
                log.debug("sha1 lookup: RepositoryLookup unavailable: %s", without_userinfo(str(e)))
                self._repo = None
        return self._repo

    def base_url(self) -> str | None:
        """조회할 저장소 URL을 반환한다. 조회할 곳이 없으면 None을 반환한다."""
        repo = self._repository()
        try:
            return repo.repository_url() if repo is not None else None
        except Exception as e:  # noqa: BLE001
            log.debug("sha1 lookup: repository_url: %s", without_userinfo(str(e)))
            return None

    def _get(self, url: str) -> tuple[str | None, str]:
        """GET 요청을 한 번 보내고 (텍스트, 오류)를 반환한다. 실패하면 텍스트는 None이다."""
        repo = self._repository()
        fetch = self._fetch_fn or getattr(repo, "_urllib_fetch", None)
        if fetch is None:
            return None, "no HTTP client (offline)"
        creds = getattr(repo, "_creds", None)
        log.debug("jar lookup: GET %s", shown_url(url))
        try:
            text = fetch(url, creds, self.timeout)
        except Exception as e:  # noqa: BLE001 - 주입한 fetch가 실패해도 pom 생성은 계속한다
            return None, (f"timeout after {self.timeout:.0f}s" if isinstance(e, TimeoutError)
                          else without_userinfo(f"{type(e).__name__}: {e}"))[:160]
        if text:
            return text, ""
        return None, without_userinfo(str(getattr(repo, "_last_error", "") or "no answer"))

    def find(self, sha1: str) -> tuple[str, str, str] | None:
        """sha1이 같은 jar의 (groupId, artifactId, version)을 반환한다.
        못 찾으면 None을 반환하고 ``note``에 이유를 남긴다. 같은 sha1은 한 번만 조회한다."""
        self.note = ""
        if not sha1:
            self.note = "no sha1"
            return None
        if sha1 in self._cache:
            hit = self._cache[sha1]
            self.note = "" if hit else "not found in the repository (cached answer)"
            return hit
        if self.dead:
            self.note = self.dead
            return None
        base = self.base_url()
        if not base:
            self.note = "sha1 lookup: no repository URL (offline)"
            return None
        url = sha1_search_url(base, sha1)
        self.asked += 1
        text, err = self._get(url)
        hit: tuple[str, str, str] | None = None
        failed = ""
        if text is None:
            # 404는 검색 API가 없는 저장소(Nexus 2, Artifactory)라는 뜻이다. 실패로 센다.
            # Central과 Nexus 3는 결과가 없으면 빈 목록을 준다
            failed = f"sha1 lookup {shown_url(url)} failed ({without_userinfo(err)})"
        else:
            try:
                hit = parse_central_search(text) if is_central(base) else parse_nexus_assets(text)
            except (ValueError, TypeError, AttributeError) as e:
                failed = f"sha1 lookup {shown_url(url)}: answer is not the expected JSON ({type(e).__name__})"
        if failed:
            self.failures += 1
            self.note = failed
            if self.failures >= LOOKUP_FAILURE_LIMIT:
                self.dead = (f"sha1 lookup skipped: {self.failures} failures in a row at {shown_url(nexus_base(base))} "
                             f"(last: {without_userinfo(err) or 'bad answer'})")
                log.info("jar sha1 lookup: %d failures in a row (%s) — not asked again in this run",
                         self.failures, without_userinfo(err) or "bad answer")
            return None
        self.failures = 0
        self._cache[sha1] = hit
        if hit is None:
            self.note = f"sha1 not found in the repository ({shown_url(nexus_base(base)) if not is_central(base) else 'Central'})"
        return hit

    def _name_failed(self, err: str) -> None:
        """이름 검색 실패 하나를 센다. 연속으로 ``LOOKUP_FAILURE_LIMIT``번 실패하면 이 실행에서는 이름 검색을 하지 않는다.
        sha1 조회와 따로 센다. sha1 조회는 계속한다."""
        self.name_failures += 1
        if self.name_failures >= LOOKUP_FAILURE_LIMIT:
            self.name_dead = (f"name search skipped: {self.name_failures} failures in a row (last: {err})")[:300]
            log.info("jar name search: %d failures in a row (%s) — not asked again in this run",
                     self.name_failures, err)

    def _search_name(self, name: str, version: str, base: str) -> NameAnswer:
        """저장소에서 artifactId가 ``name``인 라이브러리를 검색한다. 대소문자는 구분하지 않는다.
        Central과 Nexus 3만 검색한다. 실패하면 ``failed``에 이유를 남긴다.
        좌표로 쓸 수 없는 groupId, artifactId, 버전이 든 답은 후보로 세지 않는다.

        Both spellings (as written and lower case) are asked whenever they differ, and the answers merged.
        Central's `a:` is case-sensitive; Nexus 3 is asked with `name` and the file's `version` through
        `jakarta_discovery.nexus_search_url` / `parse_nexus_search`, at most `NAME_SEARCH_PAGES` pages per
        spelling; a continuation token left after the last page sets `cut`."""
        from sbmig.build.jakarta_discovery import nexus_repository, nexus_search_url, parse_nexus_search

        spellings = list(dict.fromkeys([name, name.lower()]))
        ans = NameAnswer()
        if is_central(base):
            ans.where, ans.kind = "Central", "central"
            for sp in spellings:
                url = central_name_search_url(sp)
                self.asked += 1
                text, err = self._get(url)
                if text is None:
                    ans.failed = f"name search {shown_url(url)} failed ({without_userinfo(err)})"
                    self._name_failed(err)
                    return ans
                try:
                    found, total, read = parse_central_name_answer(text)
                except (ValueError, TypeError, AttributeError) as e:
                    ans.failed = f"name search {shown_url(url)}: answer is not the expected JSON ({type(e).__name__})"
                    self._name_failed("bad answer")
                    return ans
                ans.pairs += [x for x in found if x not in ans.pairs and valid_coordinate(x[0])
                              and valid_coordinate(x[1])]
                if total > read:
                    ans.more_than_read = max(ans.more_than_read, total)
            self.name_failures = 0
            return ans
        br = nexus_repository(base)
        if br is None:
            ans.where = shown_url(nexus_base(base))
            ans.failed = "name search: the repository is neither Maven Central nor a Nexus 3 repository URL"
            return ans
        nbase, repo = br
        ans.where, ans.kind = shown_url(nbase + "/"), "nexus"
        for sp in spellings:
            token: str | None = None
            for _page in range(NAME_SEARCH_PAGES):
                url = nexus_search_url(nbase, repo, "name", sp, token, {"version": version})
                self.asked += 1
                text, err = self._get(url)
                if text is None:
                    ans.failed = f"name search {shown_url(url)} failed ({without_userinfo(err)})"
                    self._name_failed(err)
                    return ans
                try:
                    items, token = parse_nexus_search(text)
                except (ValueError, TypeError, AttributeError) as e:
                    ans.failed = f"name search {shown_url(url)}: answer is not the expected JSON ({type(e).__name__})"
                    self._name_failed("bad answer")
                    return ans
                for it in items:
                    g, a, v = str(it.get("group") or ""), str(it.get("name") or ""), str(it.get("version") or "")
                    if not (valid_coordinate(g) and valid_coordinate(a)):
                        continue
                    if (g, a) not in ans.pairs:
                        ans.pairs.append((g, a))
                    if valid_coordinate(v, version=True) and v not in ans.versions.setdefault((g, a), []):
                        ans.versions[(g, a)].append(v)
                if not token:
                    break
            if token:
                ans.cut = True
        self.name_failures = 0
        return ans

    def name_search_allowed(self) -> bool:
        """이 실행에서 파일 이름으로 저장소를 검색해도 되면 True를 반환한다.
        ``intake.jar_name_lookup``이 off면 하지 않는다. auto는 공개 Maven Central이 아닌 저장소일 때만 한다.
        조회할 저장소가 없으면 하지 않는다.

        The file names of a project can be in-house or vendor product names: with `auto` they never leave for the
        public Central. A search that is not allowed adds nothing to the jar's note."""
        intake = getattr(self.cfg, "intake", None)
        mode = str(getattr(intake, "jar_name_lookup", "auto") or "auto")
        if mode == "off":
            return False
        base = self.base_url()
        if not base:
            return False
        return mode == "on" or not is_central(base)

    def find_by_name(self, name: str, version: str, data: bytes | None) -> tuple[str, str, str] | None:
        """jar 파일 이름(``name``, ``version``)으로 저장소에서 라이브러리를 찾아 (g, a, v)를 반환한다.
        아래를 모두 만족할 때만 받아들인다. 아니면 None을 반환하고 ``note``에 무엇을 찾았는지 남긴다.
        - artifactId가 이름과 같은(대소문자 무시) g:a가 정확히 하나다
        - 그 g:a에 파일 이름의 버전이 있다
        - 저장소 jar와 동봉 jar(``data``)의 내용이 양쪽으로 같다. MANIFEST.MF도 바이트로 비교한다. 서명 파일은 뺀다
        찾았지만 받지 않았으면 ``found``에 인수인계 문장을 남긴다. 같은 이름은 한 번만 검색한다. 예외를 던지지 않는다.

        The search answer is cached per lower-cased name, failures included; the version list is the search
        answer's plus `RepositoryLookup.versions`; one jar download per candidate that got this far. Content =
        `packaged.jar_entry_digests` on both jars (same entries, same bytes); a jar that cannot be read within
        the caps is "not taken, could not be compared". `found` holds only coordinate characters from the
        repository's answer (`_coord`)."""
        self.note = ""
        self.found = ""
        try:
            return self._find_by_name(name, version, data)
        except Exception as e:  # noqa: BLE001 - 이름 검색은 보조 단계라 좌표 찾기를 멈추지 않는다
            self.note = without_userinfo(f"name search failed ({type(e).__name__}: {e})")[:200]
            return None

    def _caps(self) -> Any:
        """두 jar의 내용을 비교하려고 압축을 풀 때 쓰는 크기 상한을 만든다. 넘는 jar는 비교하지 않는다."""
        from .packaged import Caps
        return Caps(archive_bytes=self.max_jar_bytes, entry_bytes=self.max_jar_bytes,
                    total_read_bytes=self.max_jar_bytes * COMPARE_READ_FACTOR)

    def _find_by_name(self, name: str, version: str, data: bytes | None) -> tuple[str, str, str] | None:
        """:meth:`find_by_name`의 본체. 이름 검색 -> 버전 확인 -> 저장소 jar와 내용 비교 순서로 좁힌다.
        어느 단계든 확실하지 않으면 멈추고 None을 반환한다. 멈춘 이유는 ``note``에 남긴다.
        이름이 비슷한 다른 라이브러리를 pom에 넣지 않으려고 내용까지 같을 때만 (g, a, v)를 반환한다."""
        from .packaged import ArchiveError, jar_entry_digests

        shown = name if len(name) <= 60 else name[:60] + "…"
        if not name or len(name) > MAX_SEARCH_NAME or not _SEARCH_NAME_RE.match(name):
            self.note = f"not looked up by its file name (`{shown}` is not an artifactId a repository search takes)"
            return None
        if not version:
            self.note = "not looked up by its file name (the file name has no version)"
            return None
        if not valid_coordinate(version, version=True):
            self.note = "not looked up by its file name (the version in the file name is not a Maven version)"
            return None
        if self.name_dead:
            self.note = self.name_dead
            return None
        base = self.base_url()
        if not base:
            self.note = "name search: no repository URL (offline)"
            return None
        key = name.lower()
        # Central의 검색에는 버전이 없다. 같은 이름은 한 번만 조회한다. Nexus 검색은 버전까지 담는다
        cache_key = (key, "" if is_central(base) else version)
        ans = self._names.get(cache_key)
        if ans is None:
            ans = self._names[cache_key] = self._search_name(name, version, base)
        if ans.failed:
            self.note = ans.failed
            return None
        head = "the repository search by the file name"
        if ans.cut:
            # 페이지 상한을 넘는 답은 끝까지 읽지 못했다. 하나뿐이라고 말할 수 없다
            self.note = (f"the repository's answer for the name `{name}` was too long to read to the end "
                         f"({NAME_SEARCH_PAGES} pages): not taken")
            self.found = (f"{head} for `{name}` got an answer too long to read to the end, so it is not clear which "
                          "artifact this jar is")
            return None
        named = [(g, a) for g, a in ans.pairs if a.lower() == key]
        same = version.lower()
        with_version = [p for p in named if any(v.lower() == same for v in ans.versions.get(p, []))]
        # Nexus 답에는 버전이 있다. 이름과 버전이 모두 맞는 g:a만 센다. 버전 정보가 없으면 이름으로만 센다
        cands = with_version if with_version else named
        if not cands and not ans.more_than_read:
            self.note = f"not found in the repository by its file name `{name}` ({ans.where})"
            return None
        # 응답이 일부만 보여 줬으면 받은 목록이 아니라 전체 수로 센다. 적게 세지 않는다
        count = max(len(cands), ans.more_than_read)
        if count > 1:
            listed = ", ".join(f"{g}:{a}" for g, a in cands[:NAMES_SHOWN])
            listed += " …" if count > min(len(cands), NAMES_SHOWN) else ""
            self.note = (f"{_count(count)} artifacts in the repository are named `{name}` ({listed or 'none listed'}): "
                         "not taken, the file name does not tell which")
            shown_c = ", ".join(f"`{g}:{a}`" for g, a in cands[:FOUND_SHOWN])
            rest = count - min(len(cands), FOUND_SHOWN)
            # 수를 줄여 쓴 답이면 남은 수도 모른다. "and more"로 끝낸다
            tail = "more" if count > COUNT_SHOWN_MAX else f"{rest} more"
            inner = f"{shown_c} and {tail}" if shown_c and rest else shown_c
            self.found = (f"{head} found {_count(count)} artifacts named `{name}`" + (f" ({inner})" if inner else "")
                          + ", so it is not clear which one this jar is")
            return None
        g, a = cands[0]
        ga = f"`{g}:{a}`"
        repo = self._repository()
        versions = list(ans.versions.get((g, a), []))
        try:
            more_v = list(repo.versions(g, a) or []) if repo is not None and hasattr(repo, "versions") else []
        except Exception as e:  # noqa: BLE001 - 버전 목록을 못 읽으면 검색 응답의 버전만 본다
            log.debug("name search: versions(%s:%s): %s", g, a, without_userinfo(str(e)))
            more_v = []
        versions += [v for v in more_v if v not in versions and valid_coordinate(str(v), version=True)]
        match = next((v for v in versions if v == version), None) or \
            next((v for v in versions if v.lower() == same), None)
        if match is None:
            has = ", ".join(versions[-NAMES_SHOWN:]) if versions else "none listed"
            self.note = (f"`{g}:{a}` found by its file name, but the repository has no version {version} "
                         f"(it has {has}): not taken")
            listed = ", ".join(f"`{v}`" for v in versions[-NAMES_SHOWN:])
            self.found = (f"{head} found {ga}, but not this jar's version `{version}` "
                          + (f"(it has {listed})" if listed else "(it lists no version)"))
            return None
        gav = f"{g}:{a}:{match}"
        not_compared = (f"{head} found `{gav}`, but its content could not be compared with this jar's "
                        "(too large or not readable)")
        if not data:
            self.note = f"`{gav}` found by its file name, but the bundled jar could not be read: not taken"
            self.found = not_compared
            return None
        try:
            ours = jar_entry_digests(bytes(data), self._caps(), "the bundled jar")
        except ArchiveError as e:
            self.note = f"`{gav}` found by its file name, but the bundled jar could not be compared ({e}): not taken"[:400]
            self.found = not_compared
            return None
        if not ours:
            self.note = f"`{gav}` found by its file name, but the bundled jar holds nothing to compare: not taken"
            self.found = not_compared
            return None
        theirs_bytes = self._repository_jar(repo, g, a, match)
        if not theirs_bytes:
            self.note = (f"`{gav}` found by its file name, but its jar could not be read from the repository "
                         f"(at most {self.max_jar_bytes // (1024 * 1024)} MB) to compare the content: not taken")
            self.found = not_compared
            return None
        try:
            theirs = jar_entry_digests(bytes(theirs_bytes), self._caps(), "the repository's jar")
        except ArchiveError as e:
            self.note = f"`{gav}` found by its file name, but its jar could not be compared ({e}): not taken"[:400]
            self.found = not_compared
            return None
        differ = sorted(k for k in ours if k in theirs and ours[k] != theirs[k])
        only_ours = sorted(k for k in ours if k not in theirs)
        only_theirs = sorted(k for k in theirs if k not in ours)
        if differ or only_ours or only_theirs:
            self.note = (f"`{gav}` found by its file name, but its content is not the same (entries that differ: "
                         f"{_count(len(differ))}{_first(differ)}; only in the bundled jar: {_count(len(only_ours))}"
                         f"{_first(only_ours)}; only in the repository's jar: {_count(len(only_theirs))}"
                         f"{_first(only_theirs)}): not taken")
            self.found = (f"{head} found `{gav}`, but its content is not the same as this jar's (entries that "
                          f"differ: {_count(len(differ))}; only in this jar: {_count(len(only_ours))}; only in the "
                          f"repository's jar: {_count(len(only_theirs))})")
            return None
        self.note = f"found in the repository by its file name: `{gav}` has the same content as the bundled jar"
        return g, a, match

    def _repository_jar(self, repo: Any, g: str, a: str, v: str) -> bytes | None:
        """비교할 저장소 jar의 바이트를 반환한다. 빌드가 쓰는 로컬 저장소 파일을 먼저 보고, 없으면 내려받는다.
        읽지 못하면 None을 반환한다."""
        local = getattr(repo, "local_jar_bytes", None) if repo is not None else None
        if callable(local):
            try:
                body = local(g, a, v, max_bytes=self.max_jar_bytes)
            except Exception as e:  # noqa: BLE001
                log.debug("name search: local jar %s:%s:%s: %s", g, a, v, without_userinfo(str(e)))
                body = None
            if body:
                log.debug("jar lookup: the local repository's %s:%s:%s is compared", g, a, v)
                return body
        log.debug("jar lookup: download %s:%s:%s to compare the content", g, a, v)
        try:
            return repo.jar_bytes(g, a, v, max_bytes=self.max_jar_bytes) \
                if repo is not None and hasattr(repo, "jar_bytes") else None
        except Exception as e:  # noqa: BLE001
            log.debug("name search: jar_bytes(%s:%s:%s): %s", g, a, v, without_userinfo(str(e)))
            return None


# ------------------------------------------------------------------------------------------------ 좌표 찾기
def _read(data: JarData, limit: int) -> tuple[bytes | None, str, int, str]:
    """jar 내용을 읽어 (바이트, sha1, 크기, 오류)를 반환한다. 파일이 너무 크면 바이트는 None이다."""
    if isinstance(data, (bytes, bytearray)):
        b = bytes(data)
        return (b if len(b) <= limit else None), hashlib.sha1(b).hexdigest(), len(b), ""
    p = Path(data)
    try:
        size = p.stat().st_size
        h = hashlib.sha1()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 16), b""):
                h.update(chunk)
        body = p.read_bytes() if size <= limit else None
    except OSError as e:
        return None, "", 0, f"unreadable ({e})"
    return body, h.hexdigest(), size, ""


def _pick_pom_properties(found: list[tuple[str, str, str]], stem: str) -> tuple[str, str, str] | None:
    """pom.properties가 여러 개인 셰이드 jar에서 파일 이름에 맞는 좌표 하나를 고른다. 고르지 못하면 None을 반환한다."""
    if not found:
        return None
    s = stem.lower()
    same = [c for c in found if c[1].lower() == s]
    if same:
        return same[0]
    prefix = sorted((c for c in found if s.startswith(c[1].lower())), key=lambda c: -len(c[1]))
    if prefix:
        return prefix[0]
    return found[0] if len(found) == 1 else None


def resolve_jar_scan(path: str, data: JarData, cfg: Any = None, lookup: Any = None, *,
                     table: dict[str, tuple[str, str]] | None = None) -> tuple[JarCoordinate, JarScan]:
    """:func:`resolve_jar`와 같지만, jar를 검사한 :class:`JarScan`도 함께 반환한다.
    ``table``은 미리 합친 이름 표다. jar마다 표를 다시 읽지 않도록 넘긴다.

    The synthesis needs the JarScan for the full package set and the plug-in markers."""
    intake = getattr(cfg, "intake", None) if cfg is not None else None
    limit = int(getattr(intake, "max_jar_bytes_scan", DEFAULT_MAX_JAR_BYTES) or DEFAULT_MAX_JAR_BYTES)
    body, sha1, size, err = _read(data, limit)
    jc = JarCoordinate(path=path, sha1=sha1)
    notes: list[str] = []
    js = JarScan()
    if err:
        notes.append(err)
    elif body is None:
        notes.append(f"not scanned ({size // (1024 * 1024)} MB > intake.max_jar_bytes_scan)")
    else:
        js = scan_jar(body)
        if js.error:
            notes.append(js.error)
    jc.packages = top_packages(js.packages)[:MAX_PACKAGES]
    stem, _file_version = stem_and_version(path)
    # pom.properties 좌표를 먼저 본다. jar를 만든 Maven 빌드가 남긴 값이라 가장 믿을 만하다.
    # 올린 파일 안의 값이라 Maven 좌표로 쓸 수 없는 값은 버린다
    usable = [c for c in js.pom_properties if _valid_gav(*c)]
    if len(usable) < len(js.pom_properties):
        notes.append(f"{len(js.pom_properties) - len(usable)} pom.properties inside hold values that are not Maven "
                     "coordinates: not used")
    js.pom_properties = usable
    picked = _pick_pom_properties(js.pom_properties, stem)
    if picked:
        jc.group_id, jc.artifact_id, jc.version = picked
        jc.source = "pom_properties"
        if len(js.pom_properties) > 1:
            notes.append(f"{len(js.pom_properties)} pom.properties inside (shaded jar): "
                         f"{picked[0]}:{picked[1]} taken")
    else:
        if len(js.pom_properties) > 1:
            notes.append(f"{len(js.pom_properties)} pom.properties inside (shaded jar), none matches the file name")
        # 다음으로 이름 표를 본다. 버전은 파일 이름에서만 가져온다
        hit = _table_hit(path, table if table is not None else jar_name_table(cfg))
        if hit:
            g, _, a = hit[0].partition(":")
            jc.group_id, jc.artifact_id, jc.version, jc.source = g, a, hit[1], "name_table"
        # 이름 표에 없거나 파일 이름에 버전이 없을 때만 sha1로 조회한다
        if (jc.source == "unknown" or not jc.version) and getattr(intake, "jar_lookup", True) and sha1 \
                and lookup is not False:
            lk = lookup if lookup is not None else Sha1Lookup(cfg)
            try:
                found = lk.find(sha1)
            except Exception as e:  # noqa: BLE001 - an injected lookup never breaks the synthesis
                found = None
                notes.append(without_userinfo(f"sha1 lookup failed ({type(e).__name__}: {e})")[:200])
            if found and not _valid_gav(*(str(x) for x in found)):
                # 저장소의 답이라도 Maven 좌표로 쓸 수 없는 값은 받지 않는다. 다음 단계로 넘어간다
                notes.append("the sha1 search answered values that are not Maven coordinates: not used")
                found = None
            if found:
                jc.group_id, jc.artifact_id, jc.version = found
                jc.source = "sha1_lookup"
            else:
                why = str(getattr(lk, "note", "") or "")
                if why:
                    notes.append(why)
                # 마지막으로 파일 이름으로 저장소를 검색한다. 좌표를 전혀 모를 때만 한다
                allowed = getattr(lk, "name_search_allowed", None)
                if jc.source == "unknown" and callable(getattr(lk, "find_by_name", None)) \
                        and (not callable(allowed) or allowed()):
                    named = lk.find_by_name(stem, _file_version, body)
                    why = str(getattr(lk, "note", "") or "")
                    if named:
                        jc.group_id, jc.artifact_id, jc.version = named
                        jc.source = "name_lookup"
                    else:
                        jc.name_search = str(getattr(lk, "found", "") or "")
                    if why and why not in notes:
                        notes.append(why)
        if jc.source == "name_table" and not jc.version:
            notes.append("no version in the file name")
        # 이름 표에 이름은 있는데 버전 뒤에 다른 말이 붙어서 표가 답하지 않은 jar. 인수인계 줄에 그렇게 쓴다
        if jc.source == "unknown" and stem != _bare(path) and _file_version \
                and stem.lower() in (table if table is not None else jar_name_table(cfg)):
            jc.in_name_table = True
    # MANIFEST는 좌표가 아니다. 사람이 찾아볼 단서로만 메모에 남긴다
    if jc.source == "unknown" or not jc.version:
        mf = js.manifest
        bits = [f"{k}={mf[k]}" for k in ("Implementation-Title", "Implementation-Version", "Implementation-Vendor",
                                          "Bundle-SymbolicName", "Bundle-Version") if mf.get(k)]
        if bits:
            notes.append("manifest: " + ", ".join(bits))
    if jc.group_id and jc.artifact_id and provided_scope(jc.group_id, jc.artifact_id):
        jc.scope = "provided"
    if js.markers:
        notes.append("plug-in jar (" + ", ".join(js.markers) + ")")
    jc.note = "; ".join(n for n in notes if n)
    return jc, js


def resolve_jar(path: str, data: JarData, cfg: Any = None, lookup: Any = None) -> JarCoordinate:
    """jar 하나의 Maven 좌표를 찾아 반환한다. 예외를 던지지 않는다.
    ``data``는 jar 바이트나 파일 경로다.
    ``lookup``이 None이면 새 :class:`Sha1Lookup`을 만들고, False면 조회하지 않는다.
    jar가 많으면 조회기 하나를 만들어 넘긴다. 그래야 연속 실패 제한이 실행 전체에 적용된다."""
    try:
        return resolve_jar_scan(path, data, cfg, lookup)[0]
    except Exception as e:  # jar 하나 때문에 pom 생성이 멈추면 안 된다
        log.debug("resolve_jar(%s): %s", path, without_userinfo(str(e)), exc_info=True)
        return JarCoordinate(path=path, note=without_userinfo(f"could not be resolved ({type(e).__name__}: {e})")[:200])


# ------------------------------------------------------------------------------------------------ 사용 여부
def _iter_files(root: Path, d: str, exts: frozenset[str]) -> Iterable[Path]:
    """``root/d`` 아래에서 확장자가 ``exts``인 파일을 순회한다. 건너뛸 디렉토리는 제외한다."""
    base = root / d if d else root
    if not base.is_dir():
        return
    for p in sorted(base.rglob("*")):
        if p.suffix.lower() not in exts or not p.is_file():
            continue
        rel_parts = p.relative_to(root).parts
        if any(x in SKIP_DIRS for x in rel_parts):
            continue
        yield p


def references(ws: Any, dirs: Iterable[str], exts: Iterable[str] = (".java",)) -> set[str]:
    """``dirs`` 아래 파일들이 이름으로 가리키는 패키지 집합을 반환한다.
    Java import와 정규화된 이름, JSP page import, XML과 properties에 쓰인 클래스 이름을 본다."""
    root = Path(ws.root)
    cands = tuple(getattr(ws, "encoding_candidates", None) or ())
    out: set[str] = set()
    seen: set[Path] = set()
    ext_set = frozenset(e.lower() for e in exts)
    for d in dict.fromkeys(dirs):
        for p in _iter_files(root, d, ext_set):
            if p in seen:
                continue
            seen.add(p)
            try:
                if p.stat().st_size > MAX_REF_FILE_BYTES:
                    continue
                data = p.read_bytes()
            except OSError:
                continue
            enc = detect_encoding(p, cands or None) if not data.isascii() else "ascii"
            text = data.decode(enc if enc != "ascii" else "utf-8", errors="replace")
            out.update(m.group(1) for m in _REF_RE.finditer(text))
    return out


def _closure(refs: Iterable[str]) -> set[str]:
    """각 패키지와 그 상위 패키지를 모두 담은 집합을 반환한다. ``a.b.c``는 a, a.b, a.b.c가 된다."""
    out: set[str] = set()
    for r in refs:
        parts = r.split(".")
        for i in range(1, len(parts) + 1):
            out.add(".".join(parts[:i]))
    return out


def apply_used(jars: Iterable[JarCoordinate], refs: Iterable[str]) -> None:
    """참조된 패키지 ``refs``로 jar마다 ``used``를 정한다. 패키지를 모르는 jar는 None으로 둔다.
    jar의 최상위 패키지가 직접 참조되거나 참조의 상위 패키지이면 사용 중이다."""
    closure = _closure(refs)
    for j in jars:
        if j.packages:
            j.used = any(p in closure for p in j.packages)


def mark_used(jars: list[JarCoordinate], source_roots: Iterable[str], ws: Any, *,
              extra_dirs: Iterable[str] = ()) -> list[JarCoordinate]:
    """소스 루트의 Java 파일과 ``extra_dirs``의 JSP, XML, properties 파일을 보고 jar마다 ``used``를 채운다.
    ``extra_dirs``는 웹 루트와 리소스 디렉토리다. 받은 목록을 그대로 반환한다."""
    refs = references(ws, list(source_roots), (".java",))
    extra = [d for d in extra_dirs if d is not None]
    if extra:
        refs |= references(ws, extra, REF_TEXT_EXT)
    apply_used(jars, refs)
    return jars
