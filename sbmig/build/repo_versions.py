"""저장소(회사 Nexus, Central)에 어떤 릴리스가 있는지 조회해서 수정 프롬프트에 넣는 모듈.
LLM은 Nexus에 무엇이 있는지 모른다. 없는 버전을 지어내면 빌드 한 라운드를 버리게 된다.

docs/INTERFACES.md "v2.1d". The fix prompt's policy: "raise a javax-era library to the newest release of the
SAME major that is a jakarta build"; this module supplies the releases that policy picks from.

Before a new or augment LLM call the fix loop calls ``candidates`` then ``hint_lines`` for every library of
the case; the lines become the prompt's "Dependency versions" section, the last line being the conclusion on
which version to use. Order asked: ``build.repository_url``, the settings repositories, the project poms'
repositories, Central, then the local repository; a repository a mirror covers is asked through the mirror.
After two timeouts / connection failures in a row a repository is not asked again in that run.

`RepositoryLookup(cfg)` reads `maven-metadata.xml` (and candidate poms / jars) from the repository set of
`repository_urls()`, asked in order, with the matching `<server>` credentials (`${env.X}` resolved; an
encrypted password: no auth, logged once). Every HTTP call has `build.repository_timeout_seconds`; the local
repository (`<local repo>/<g>/<a>/`) is the fallback when no URL gives anything. Results are cached per
instance (one run). Never raises: a failed lookup is a `RepositoryVersions` with `error` set.

`candidates(key, current)` returns `RepositoryVersions`: the same-major releases newer than `current` (oldest
first, prereleases only with `libraries.include_prerelease`), the newest release of every higher major, and
for up to `libraries.max_pom_checks` candidate poms (newest same-major first, walking down while they are
jakarta builds; then one per higher major, newest first; budget left: down the jakarta higher majors to find
the first jakarta release) whether the release is a jakarta build (its pom declares a `jakarta.*` dependency
or a `jakarta` classifier / artifact) and the minimum Java it states. `hint_lines(rv, entry)` renders the
prompt lines.
"""
from __future__ import annotations

import base64
import logging
import os
import re
import socket
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from sbmig.core.config import Config
from sbmig.core.models import RepositoryVersions, VersionCandidate
from sbmig.core.urls import mask_url_secrets, shown_url, without_userinfo

from .depchanges import major_of
from .jakarta_api import api_verdict, in_table

log = logging.getLogger("sbmig.build.repo_versions")

# (url, (user, password) 또는 None, timeout)을 받아 본문 텍스트를 반환한다
Fetch = Callable[[str, Optional[tuple[str, str]], float], Optional[str]]
# (url, 자격증명, timeout, max_bytes)를 받아 원본 바이트를 반환한다. 오류면 None이다. jakarta jar 검사에 쓴다
FetchBytes = Callable[[str, Optional[tuple[str, str]], float, int], Optional[bytes]]
# (url, 자격증명, timeout, "HEAD" | "GET" | "RANGE")를 받아 (HTTP 상태 또는 None, 실패 이유)를 반환한다
Status = Callable[[str, Optional[tuple[str, str]], float, str], "tuple[Optional[int], str]"]

CENTRAL = "https://repo1.maven.org/maven2/"
MAX_FETCH_BYTES = 8 * 1024 * 1024
# 연속 실패 한도. 미러가 없는 폐쇄망에서 라이브러리마다 타임아웃을 기다리지 않게 한다
UNREACHABLE_LIMIT = 2
_TOKEN_RE = re.compile(r"\d+|[A-Za-z]+")
_ENV_RE = re.compile(r"\$\{env\.([A-Za-z0-9_.-]+)\}")
# 아직 정식 릴리스가 아니라는 뜻의 한정어. 기본적으로 후보에서 뺀다(``libraries.include_prerelease``)
# Maven의 순서와 같다: alpha < beta < milestone < rc < snapshot < 정식 릴리스
_PRERELEASE_ORDER = {"alpha": 2, "a": 2, "ea": 1, "beta": 3, "b": 3, "milestone": 4, "m": 4, "preview": 4, "pre": 4,
                     "rc": 5, "cr": 5, "snapshot": 6, "dev": 1, "nightly": 1, "incubating": 1}
# 붙어 있어도 릴리스로 보는 한정어. 2.7.18.RELEASE, 5.6.15.Final, 33.0.0-jre, 9.4.53.v20231009, 1.0-sp1 등
_RELEASE_EQUAL = {"release", "final", "ga"}
_RELEASE_OTHER = {"sp", "jre", "jdk", "java", "android", "v", "r", "jakarta", "javax", "ee", "redhat", "osgi",
                  "bundle", "jdk8", "jdk11", "jdk17"}
_END = (1, 0, "")
# javax로 시작하지만 Java EE가 아니어서 jakarta로 옮겨지지 않은 API. 이것만 쓰는 pom은 javax 빌드로 보지 않는다
_NON_EE_JAVAX = ("javax.cache", "javax.money", "javax.measure", "javax.jdo", "javax.media", "javax.vecmath",
                 "javax.help", "javax.usb", "javax.time")
_logged_encrypted: set[str] = set()


# ---------------------------------------------------------------------------------------------------------------------
# 버전 비교
# ---------------------------------------------------------------------------------------------------------------------
def _tokens(v: str) -> list[str]:
    return [t.lower() for t in _TOKEN_RE.findall(v or "")]


def parse_version(v: str) -> tuple:
    """Maven 버전 정렬에 쓰는 키를 만든다.
    끝의 0은 무시한다. 릴리스는 프리릴리스보다 높고, 모르는 단어는 가장 낮다. 예외를 던지지 않는다.

    1.0 == 1.0.0; 3.3.0-RC1 < 3.3.0 < 3.3.1; 2.6.0-M1 < 2.6.0; `sp` / `jre` / … above the plain release; junk
    sorts low."""
    try:
        items: list[tuple[int, int, str]] = []
        run: list[tuple[int, int, str]] = []

        def flush() -> None:
            while run and run[-1] == (2, 0, ""):
                run.pop()
            items.extend(run)
            run.clear()

        for t in _tokens(str(v or "").strip()):
            if t.isdigit():
                run.append((2, int(t), ""))
                continue
            flush()
            if t in _RELEASE_EQUAL:
                continue
            if t in _PRERELEASE_ORDER:
                items.append((0, _PRERELEASE_ORDER[t], ""))
            elif _release_word(t):
                items.append((1, 1 if t.startswith("sp") else 2, t))
            else:
                items.append((0, 0, t))
        flush()
        if not items:
            return ((0, -1, ""),)
        return tuple(items) + (_END,)
    except Exception:  # noqa: BLE001  # pragma: no cover - defensive
        return ((0, -1, ""),)


def _release_word(t: str) -> bool:
    return t in _RELEASE_EQUAL or t in _RELEASE_OTHER or re.fullmatch(r"(sp|jre|jdk)\d*", t) is not None


def is_prerelease(v: str) -> bool:
    """프리릴리스 버전이면 True를 반환한다.
    숫자 뒤에 릴리스 한정어가 아닌 단어가 있거나 숫자로 시작하지 않으면 프리릴리스로 본다.

    Prereleases: `2.6.0-M1`, `3.3.0.RC2`, `1.0-SNAPSHOT`, `3.0-alpa-1`, `RELEASE`, `LATEST`. Releases:
    `2.6.0`, `2.7.18.RELEASE`, `5.6.15.Final`, `33.0.0-jre`, `1.0-sp1`, `9.4.53.v20231009`."""
    try:
        toks = _tokens(str(v or ""))
        if toks and toks[0] == "v" and len(toks) > 1:
            toks = toks[1:]
        if not toks or not toks[0].isdigit():
            return True
        return any(not t.isdigit() and (t in _PRERELEASE_ORDER or not _release_word(t)) for t in toks)
    except Exception:  # noqa: BLE001  # pragma: no cover
        return False


def _vkey(v: Optional[str]) -> tuple:
    return parse_version(v or "")


# ---------------------------------------------------------------------------------------------------------------------
# settings.xml 읽기
# ---------------------------------------------------------------------------------------------------------------------
def _local(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _kids(el: Any, name: str) -> list[Any]:
    return [c for c in list(el) if _local(c.tag) == name] if el is not None else []


def _kid(el: Any, name: str) -> Any:
    k = _kids(el, name)
    return k[0] if k else None


def _txt(el: Any, name: str) -> str:
    c = _kid(el, name)
    return (c.text or "").strip() if c is not None else ""


def _resolve_env(value: str) -> Optional[str]:
    """``${env.NAME}``을 환경 변수 값으로 치환한다. 변수가 없거나 다른 ``${…}``가 남으면 None을 반환한다."""
    missing = False

    def repl(m: re.Match[str]) -> str:
        nonlocal missing
        val = os.environ.get(m.group(1))
        if val is None:
            missing = True
            return m.group(0)
        return val

    out = _ENV_RE.sub(repl, value or "")
    if missing or "${" in out:
        return None
    return out


def _normalize_url(url: str) -> str:
    u = (url or "").strip()
    return u if u.endswith("/") else u + "/"


def _parse_xml(text: str) -> Any:
    data = text.encode("utf-8") if isinstance(text, str) else text
    return ET.fromstring(data)


def _server_credentials(root: Any, server_id: str, path: Any) -> Optional[tuple[str, str]]:
    """``<server id=…>``의 (user, password)를 반환한다.
    비밀번호가 암호화되어 있으면 None을 반환하고 로그를 한 번 남긴다."""
    if not server_id:
        return None
    server = next((x for x in _kids(_kid(root, "servers"), "server") if _txt(x, "id") == server_id), None)
    if server is None:
        return None
    user, pw = _txt(server, "username"), _txt(server, "password")
    if pw.startswith("{") and pw.endswith("}") and len(pw) > 2:
        if str(path) not in _logged_encrypted:
            _logged_encrypted.add(str(path))
            log.info("settings %s: the password of server %s is encrypted (settings-security.xml) — the "
                     "release lookup reads the repository without credentials", path, server_id)
        return None
    if not user:
        return None
    ru, rp = _resolve_env(user), _resolve_env(pw)
    return (ru, rp) if ru is not None and rp is not None else None


class SettingsData:
    """settings.xml 하나에서 읽은 미러, 활성 프로필의 저장소, 서버 자격증명을 담는 클래스."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.mirrors: list[tuple[str, str, str, Optional[tuple[str, str]]]] = []   # (id, url, mirrorOf, creds)
        self.repos: list[tuple[str, str, Optional[tuple[str, str]]]] = []           # 활성 프로필의 (id, url, creds)
        # 활성 프로필의 <pluginRepositories>. Maven은 플러그인과 build extension을 여기서 받는다
        self.plugin_repos: list[tuple[str, str, Optional[tuple[str, str]]]] = []    # (id, url, creds)
        self.servers: dict[str, Optional[tuple[str, str]]] = {}
        self.blocked: set[str] = set()                # <blocked>true</blocked>인 미러 id. Maven 3.8.1 이상


def read_settings(path: Optional[str]) -> Optional[SettingsData]:
    """settings.xml에서 미러, 서버 자격증명, 활성 프로필의 저장소를 Maven 규칙대로 읽는다.
    미러는 파일에 나온 순서를 지킨다. 파일이 없거나 읽지 못하면 None을 반환한다.
    파싱에 실패하면 WARNING을 남긴다. 이때 sbmig의 저장소 조회는 이 파일의 미러를 쓰지 않는다."""
    try:
        if not path:
            return None
        p = Path(str(path)).expanduser()
        if not p.is_file():
            return None
        root = _parse_xml(p.read_text(encoding="utf-8", errors="replace"))
        data = SettingsData(str(p))
        for sv in _kids(_kid(root, "servers"), "server"):
            sid = _txt(sv, "id")
            if sid:
                data.servers[sid] = _server_credentials(root, sid, p)
        for m in _kids(_kid(root, "mirrors"), "mirror"):
            raw = _txt(m, "url")
            if not raw:
                continue
            url = _resolve_env(raw)
            mid = _txt(m, "id")
            if not url:
                log.info("settings %s: mirror %s url %r has an unresolved variable — not used", p, mid, shown_url(raw))
                continue
            data.mirrors.append((mid, _normalize_url(url), _txt(m, "mirrorOf") or "*", data.servers.get(mid)))
            if _txt(m, "blocked").strip().lower() == "true":
                data.blocked.add(mid)
        active = {(x.text or "").strip() for x in _kids(_kid(root, "activeProfiles"), "activeProfile")}
        for prof in _kids(_kid(root, "profiles"), "profile"):
            pid = _txt(prof, "id")
            act = _kid(prof, "activation")
            by_default = act is not None and _txt(act, "activeByDefault").lower() == "true"
            if pid not in active and not by_default:
                continue
            for r in _kids(_kid(prof, "repositories"), "repository"):
                url = _resolve_env(_txt(r, "url"))
                rid = _txt(r, "id")
                if url:
                    data.repos.append((rid or "?", _normalize_url(url), data.servers.get(rid)))
            for r in _kids(_kid(prof, "pluginRepositories"), "pluginRepository"):
                url = _resolve_env(_txt(r, "url"))
                rid = _txt(r, "id")
                if url:
                    data.plugin_repos.append((rid or "?", _normalize_url(url), data.servers.get(rid)))
        return data
    except Exception as e:  # noqa: BLE001
        # 파싱에 실패하면 Nexus 미러가 조회에서 조용히 빠진다. 그래서 반드시 경고를 남긴다
        log.warning("settings %s could not be read (%s: %s) — its mirrors / repositories / servers are NOT used by sbmig's "
                    "repository lookups (Maven may read it differently); fix the file or set build.repository_url", path,
                    type(e).__name__, str(e)[:160])
        return None


def global_settings_file(cfg: Any = None) -> Optional[Path]:
    """Maven 전역 settings 파일(``conf/settings.xml``)을 찾는다. 없으면 None을 반환한다.
    ``MAVEN_HOME``, ``M2_HOME``, ``build.mvn``, PATH의 ``mvn`` 순서로 설치 폴더를 찾는다.
    ``build.mvn``도 보는 것은 PATH에 Maven이 없고 ``build.mvn``에만 전체 경로가 있는 PC가 있어서다.

    `build.mvn` is resolved like the build runner does (`mvn.mvn_executable`)."""
    try:
        import shutil
        homes: list[Path] = []
        for var in ("MAVEN_HOME", "M2_HOME"):
            v = os.environ.get(var)
            if v:
                homes.append(Path(v))
        exe: Optional[str] = None
        if cfg is not None and getattr(getattr(cfg, "build", None), "mvn", None):
            try:
                from .mvn import mvn_executable
                exe = mvn_executable(cfg)
            except Exception as e:  # noqa: BLE001 - PATH로 넘어간다
                log.debug("global_settings_file: build.mvn not resolved: %s", e)
                exe = None
            if exe and not Path(exe).expanduser().exists():
                exe = None
        exe = exe or shutil.which("mvn") or shutil.which("mvn.cmd")
        if exe:
            real = Path(exe).expanduser().resolve()
            homes += [real.parent.parent, real.parent.parent / "libexec"]
        for h in homes:
            f = h / "conf" / "settings.xml"
            if f.is_file():
                return f
    except Exception as e:  # noqa: BLE001
        log.debug("global_settings_file: %s", e)
    return None


def is_blocking_mirror(mirror_url: str, blocked: bool = False) -> bool:
    """Maven 3.8.1 이상의 차단 미러면 True를 반환한다.
    ``<blocked>true</blocked>``이거나 호스트가 ``0.0.0.0``이면 차단 미러다.

    `0.0.0.0` is what the default `maven-default-http-blocker` of the global settings uses. A repository it
    covers is unusable for Maven too."""
    if blocked:
        return True
    try:
        from urllib.parse import urlsplit
        return (urlsplit(mirror_url or "").hostname or "") == "0.0.0.0"
    except Exception:  # noqa: BLE001
        return False


def mirror_covers(mirror_of: str, repo_id: str, repo_url: str) -> bool:
    """Maven의 ``mirrorOf`` 규칙으로 보아 저장소가 이 미러에 포함되면 True를 반환한다.
    ``!id`` 제외 규칙을 먼저 본다.

    Supported: `*`, `external:*` (not localhost / file), `external:http:*`, explicit ids, `!id`,
    comma-separated."""
    pats = [x.strip() for x in (mirror_of or "").split(",") if x.strip()]
    if any(x == f"!{repo_id}" for x in pats):
        return False
    low = (repo_url or "").lower()
    external = not (low.startswith("file:") or "://localhost" in low or "://127.0.0.1" in low)
    for x in pats:
        if x == "*" or x == repo_id:
            return True
        if x == "external:*" and external:
            return True
        if x == "external:http:*" and external and low.startswith("http://"):
            return True
    return False


_POM_SKIP = frozenset({"target", ".git", ".svn", ".hg", ".idea", ".settings", "node_modules", "out", "build"})


def pom_repositories(root: Optional[Path], limit: int = 400) -> list[tuple[str, str, str]]:
    """프로젝트 pom이 선언한 저장소를 중복 없이 (id, url, 출처) 목록으로 반환한다.
    URL의 ``${…}``는 pom과 프로젝트 안 부모 pom의 속성으로 치환한다. 치환하지 못한 URL은 뺀다."""
    out: list[tuple[str, str, str]] = []
    if root is None:
        return out
    base = Path(root)
    if not base.is_dir():
        return out
    poms: list[Path] = []
    try:
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in _POM_SKIP and not d.startswith(".")]
            if "pom.xml" in filenames:
                poms.append(Path(dirpath) / "pom.xml")
                if len(poms) >= limit:
                    break
    except OSError:
        return out
    cache: dict[Path, Any] = {}

    def parsed(path: Path) -> Any:
        if path not in cache:
            try:
                cache[path] = _parse_xml(path.read_text(encoding="utf-8", errors="replace"))
            except Exception:  # noqa: BLE001
                cache[path] = None
        return cache[path]

    def props_of(path: Path) -> dict[str, str]:
        props: dict[str, str] = {}
        cur: Optional[Path] = path
        for _ in range(10):
            r = parsed(cur) if cur is not None else None
            if r is None:
                break
            pel = _kid(r, "properties")
            for el in (list(pel) if pel is not None else []):
                name = _local(el.tag)
                if name and name not in props:
                    props[name] = (el.text or "").strip()
            parent = _kid(r, "parent")
            if parent is None:
                break
            rel = _txt(parent, "relativePath") or "../pom.xml"
            nxt = (cur.parent / rel).resolve()
            if nxt.is_dir():
                nxt = nxt / "pom.xml"
            if not nxt.is_file() or nxt == cur:
                break
            try:
                nxt.relative_to(base.resolve())
            except ValueError:
                break
            cur = nxt
        return props

    seen: set[str] = set()
    for pom in poms:
        r = parsed(pom)
        if r is None:
            continue
        repos = _kids(_kid(r, "repositories"), "repository")
        if not repos:
            continue
        props = props_of(pom)
        for rep_el in repos:
            url = _txt(rep_el, "url")
            for _ in range(5):
                if "${" not in url:
                    break
                url = re.sub(r"\$\{([^}]+)\}", lambda m: props.get(m.group(1), m.group(0)), url)
            if not url or "${" in url:
                continue
            u = _normalize_url(url)
            if u not in seen:
                seen.add(u)
                try:
                    where = str(pom.relative_to(base))
                except ValueError:
                    where = str(pom)
                out.append((_txt(rep_el, "id") or "?", u, f"pom {where} repository {_txt(rep_el, 'id') or '?'}"))
    return out


def mirror_from_settings(path: str) -> Optional[tuple[str, Optional[tuple[str, str]]]]:
    """settings.xml에서 모든 저장소를 받는 미러의 (url, 자격증명)을 반환한다. 그런 미러가 없으면 첫 미러다.
    미러가 없거나 파일을 읽지 못하면 None을 반환한다. 비밀번호가 암호화되어 있으면 자격증명은 None이다.

    Catch-all = `<mirrorOf>` contains `*` or `external:*`. Credentials come from the `<server>` with the
    mirror's id (`${env.X}` resolved)."""
    try:
        if not path:
            return None
        p = Path(str(path)).expanduser()
        if not p.is_file():
            return None
        root = _parse_xml(p.read_text(encoding="utf-8", errors="replace"))
        mirrors = [m for m in _kids(_kid(root, "mirrors"), "mirror") if _txt(m, "url")]
        if not mirrors:
            return None

        def catch_all(m: Any) -> bool:
            vals = [x.strip() for x in _txt(m, "mirrorOf").split(",")]
            return "*" in vals or "external:*" in vals

        mirror = next((m for m in mirrors if catch_all(m)), mirrors[0])
        url = _resolve_env(_txt(mirror, "url"))
        if not url:
            log.info("settings %s: mirror %s url %r has an unresolved variable — not used", p, _txt(mirror, "id"),
                     shown_url(_txt(mirror, "url")))
            return None
        creds: Optional[tuple[str, str]] = None
        mid = _txt(mirror, "id")
        server = next((s for s in _kids(_kid(root, "servers"), "server") if mid and _txt(s, "id") == mid), None)
        if server is not None:
            user, pw = _txt(server, "username"), _txt(server, "password")
            if pw.startswith("{") and pw.endswith("}") and len(pw) > 2:
                if str(p) not in _logged_encrypted:
                    _logged_encrypted.add(str(p))
                    log.info("settings %s: the password of server %s is encrypted (settings-security.xml) — the "
                             "release lookup reads the mirror without credentials", p, mid)
            elif user:
                ru, rp = _resolve_env(user), _resolve_env(pw)
                if ru is not None and rp is not None:
                    creds = (ru, rp)
        return _normalize_url(url), creds
    except Exception as e:  # noqa: BLE001
        log.debug("mirror_from_settings(%s): %s", path, without_userinfo(str(e)))
        return None


# ---------------------------------------------------------------------------------------------------------------------
# pom 확인: jakarta 빌드인지, 최소 Java 버전
# ---------------------------------------------------------------------------------------------------------------------
def _pom_root(text: str) -> Any:
    try:
        return _parse_xml(text)
    except Exception:  # noqa: BLE001 - XML이 아니면 호출하는 쪽이 판단한다
        return None


MAX_RESOLVE_POMS = 8                      # 버전 하나를 확정하려고 더 읽는 부모 / BOM pom 수의 상한
MAX_IMPORT_DEPTH = 2                      # BOM 안의 BOM을 따라가는 깊이
_PROP_RE = re.compile(r"\$\{([^}]+)\}")


class _PomVersions:
    """pom과 부모 pom, 가져온 BOM에서 의존성 버전을 확정하는 클래스.
    pom을 더 읽는 횟수는 ``MAX_RESOLVE_POMS``까지다. 확정하지 못하면 None을 반환한다.

    Child-first like Maven's model: a property or a `<dependencyManagement>` entry of a child wins over its
    parent's; `<scope>import</scope>` BOMs are asked after the chain's own entries. Never raises."""

    def __init__(self, fetch: Optional[Callable[[str, str, str], Optional[str]]]) -> None:
        self.fetch = fetch
        self.budget = MAX_RESOLVE_POMS
        self._roots: dict[tuple[str, str, str], Any] = {}
        self._incomplete: set[int] = set()        # 부모를 다 읽지 못한 체인의 첫 pom(id)

    def _get(self, g: str, a: str, v: str) -> Any:
        """부모나 BOM의 pom을 받아 XML 루트를 반환한다. 한 번 받은 pom은 다시 받지 않는다.
        좌표가 비었거나 버전에 풀지 못한 속성이 있거나, 받는 횟수 상한을 넘었거나, 받아서 읽지 못했으면 None이다.
        호출하는 쪽은 None을 "그 pom이 없다"가 아니라 "읽지 못해서 버전을 정할 수 없다"로 다룬다."""
        key = (g, a, v)
        if key in self._roots:
            return self._roots[key]
        root = None
        if self.fetch is not None and self.budget > 0 and g and a and v and "${" not in v:
            self.budget -= 1
            try:
                text = self.fetch(g, a, v)
            except Exception:  # noqa: BLE001 - 조회 실패는 확정하지 못한 것으로 본다
                text = None
            root = _pom_root(text) if text else None
        self._roots[key] = root
        return root

    def chain(self, root: Any) -> list[Any]:
        """pom과 읽을 수 있는 부모 pom들을 자식부터 반환한다.
        읽지 못한 부모가 있으면 그 체인은 불완전한 것으로 기록한다. 불완전한 체인에서는 관리 버전을 정하지 않는다."""
        out = [root]
        cur = root
        while True:
            par = _kid(cur, "parent")
            if par is None:
                break
            nxt = self._get(_txt(par, "groupId"), _txt(par, "artifactId"), _txt(par, "version"))
            if nxt is None:
                self._incomplete.add(id(root))
                break
            if any(nxt is r for r in out):
                break
            out.append(nxt)
            cur = nxt
        return out

    @staticmethod
    def props(chain: list[Any]) -> dict[str, str]:
        """체인의 속성을 모은다. 자식 값이 이긴다. ``project.version`` 같은 내장 이름도 넣는다."""
        out: dict[str, str] = {}
        for el in reversed(chain):
            for c in list(_kid(el, "properties") if _kid(el, "properties") is not None else []):
                if isinstance(c.tag, str):
                    out[_local(c.tag)] = (c.text or "").strip()
        own = chain[0]
        par = _kid(own, "parent")
        pv = _txt(par, "version") if par is not None else ""
        pg = _txt(par, "groupId") if par is not None else ""
        v = _txt(own, "version") or pv
        g = _txt(own, "groupId") or pg
        for k, val in (("project.version", v), ("pom.version", v), ("project.groupId", g),
                       ("project.parent.version", pv), ("parent.version", pv)):
            if val:
                out[k] = val
        return out

    @staticmethod
    def resolve(raw: str, props: dict[str, str]) -> Optional[str]:
        """``${…}``을 속성 값으로 바꾼다. 다 바꾸지 못하면 None을 반환한다."""
        v = (raw or "").strip()
        for _ in range(6):
            if "${" not in v:
                return v or None
            v = _PROP_RE.sub(lambda m: props.get(m.group(1), m.group(0)), v)
        return None if "${" in v else (v or None)

    def managed(self, chain: list[Any], ga: str, depth: int = 0) -> Optional[str]:
        """버전 없이 선언된 의존성 ``g:a``에 Maven이 적용할 버전을 찾는다.
        체인의 ``<dependencyManagement>``를 먼저 보고, 없으면 import한 BOM을 선언 순서대로 본다.
        None은 관리하는 곳이 없거나 버전을 정할 수 없다는 뜻이다.
        부모나 BOM을 읽지 못했거나, 버전의 속성을 풀지 못했거나, BOM을 import한 단계가 너무 깊으면 정할 수 없다."""
        props = self.props(chain)
        imports: list[tuple[str, str, str]] = []
        for el in chain:
            dm = _kid(_kid(el, "dependencyManagement"), "dependencies")
            for dep in _kids(dm, "dependency"):
                key = f"{_txt(dep, 'groupId')}:{_txt(dep, 'artifactId')}"
                if _txt(dep, "scope") == "import" and _txt(dep, "type") == "pom":
                    imports.append((_txt(dep, "groupId"), _txt(dep, "artifactId"), _txt(dep, "version")))
                elif key == ga:
                    return self.resolve(_txt(dep, "version"), props)
        # 읽지 못한 부모가 이 좌표를 관리할 수 있다. Maven에서는 상속한 항목이 가져온 BOM보다 이기므로 정하지 않는다
        if id(chain[0]) in self._incomplete or depth >= MAX_IMPORT_DEPTH:
            return None
        for g, a, raw in imports:
            v = self.resolve(raw, props)
            bom = self._get(self.resolve(g, props) or "", self.resolve(a, props) or "", v or "")
            if bom is None:
                return None                       # 앞의 BOM을 읽지 못했다. 뒤의 BOM의 값은 Maven이 쓰는 값이 아닐 수 있다
            found = self.managed(self.chain(bom), ga, depth + 1)
            if found:
                return found
        return None


EXTRA_POMS_PER_CHECK = 4                  # 후보 pom 하나마다 더 읽을 수 있는 부모 / BOM pom 수(조회 한 번의 상한 = 이 값 × max_pom_checks)


class BoundedPomFetch:
    """버전 판정이 더 읽는 부모 / BOM pom의 수를 조회 한 번 안에서 제한하는 클래스.
    이미 받은 pom은 다시 받지 않고 세지도 않는다. 상한을 넘으면 None을 반환한다(근거 없음).

    One instance per lookup (`RepositoryLookup._check_poms`, a discovery's `_Verifier`): `limit` new downloads,
    default `EXTRA_POMS_PER_CHECK × libraries.max_pom_checks`. `lookup.pom_text` caches per (g, a, v) and run."""

    def __init__(self, lookup: Any, limit: int) -> None:
        self.lookup = lookup
        self.left = max(0, int(limit))
        self.used = 0

    def __call__(self, g: str, a: str, v: str) -> Optional[str]:
        """pom 내용을 반환한다. 이미 받은 pom은 상한에 세지 않는다. 상한을 다 썼거나 저장소에서 받지 못하면 None이다."""
        cache = getattr(self.lookup, "_poms", None)
        if isinstance(cache, dict) and (g, a, v) in cache:
            return cache[(g, a, v)]
        if self.left <= 0:
            return None
        self.left -= 1
        self.used += 1
        return self.lookup.pom_text(g, a, v)


def extra_pom_limit(cfg: Any) -> int:
    """후보 버전이 jakarta인지 확인하면서 추가로 받을 수 있는 부모 / BOM pom 수를 반환한다. 조회 한 번의 상한이다.
    ``libraries.max_pom_checks``에 비례한다. 저장소에 요청이 너무 많이 가지 않게 한다."""
    try:
        checks = max(0, int(getattr(getattr(cfg, "libraries", None), "max_pom_checks", 6)))
    except (TypeError, ValueError):
        checks = 6
    return EXTRA_POMS_PER_CHECK * max(1, checks)


def _dotted_api(artifact_id: str) -> bool:
    """artifactId가 `jakarta.`로 시작하는 API 모양 이름이면 True를 반환한다.
    이런 이름은 javax 버전과 jakarta 버전이 모두 있어 표에 있을 때만 근거가 된다."""
    return artifact_id.strip().lower().startswith("jakarta.")


def pom_is_jakarta(text: str, fetch: Optional[Callable[[str, str, str], Optional[str]]] = None
                   ) -> Optional[bool]:
    """pom이 jakarta 빌드인지 본다.
    jakarta 의존성이 있으면 True, javax EE 의존성만 있으면 False, 둘 다 없으면 None을 반환한다.
    Jakarta API 표에 있는 의존성은 버전으로 판단한다. 버전을 확정하지 못하면 근거로 쓰지 않는다.

    jakarta = a `jakarta.*` groupId, or `jakarta` in an artifactId / classifier (the pom's own artifactId
    included), EXCEPT a dotted `jakarta.<api>` artifactId under any groupId (the API-style name exists on both sides
    of the namespace change: hk2's `jakarta.inject` 2.6.1 holds `javax.inject`), which counts only through the table
    and is no evidence without a row, and EXCEPT the artifacts of `knowledge/libraries/jakarta_api_floors.yml`: those count
    by their version (below the row = javax evidence, at or above = jakarta, a version the pom, its parents and
    their imported BOMs do not resolve = no evidence). `fetch(g, a, v)` returns a parent / BOM pom's text
    (`RepositoryLookup.pom_text`); without it only the pom's own entries resolve. `_NON_EE_JAVAX` groups do not
    count as javax. Not XML: a regex on the raw text. docs/INTERFACES.md "v2.1z-db"."""
    root = _pom_root(text)
    if root is None:
        low = text or ""
        if re.search(r"<groupId>\s*jakarta\.", low):
            return True
        if re.search(r"<groupId>\s*javax\.", low):
            return False
        return None
    versions = _PomVersions(fetch)
    chain: Optional[list[Any]] = None

    def chain_once() -> list[Any]:
        nonlocal chain
        if chain is None:
            chain = versions.chain(root)
        return chain

    jakarta = javax = False
    par = _kid(root, "parent")
    own_g = _txt(root, "groupId") or (_txt(par, "groupId") if par is not None else "")
    own_ga = f"{own_g}:{_txt(root, 'artifactId')}"
    if in_table(own_ga):
        own_v = _txt(root, "version") or (_txt(par, "version") if par is not None else "")
        verdict = api_verdict(own_ga, versions.resolve(own_v, versions.props([root])))
        if verdict is True:
            return True
        javax = verdict is False
    elif _dotted_api(_txt(root, "artifactId")):
        pass                                      # 표에 없는 `jakarta.<api>` 이름은 근거가 아니다
    elif "jakarta" in _txt(root, "artifactId").lower():
        return True
    for dep in root.iter():
        if _local(dep.tag) != "dependency":
            continue
        g, a, c = _txt(dep, "groupId").lower(), _txt(dep, "artifactId").lower(), _txt(dep, "classifier").lower()
        ga = f"{_txt(dep, 'groupId')}:{_txt(dep, 'artifactId')}"
        if in_table(ga):
            ch = chain_once()
            raw = _txt(dep, "version")
            v = versions.resolve(raw, versions.props(ch)) if raw else versions.managed(ch, ga)
            verdict = api_verdict(ga, v)
            if verdict is True:
                jakarta = True
            elif verdict is False:
                javax = True
        elif _dotted_api(a):
            continue                              # 표에 없는 `jakarta.<api>` 이름은 javax 버전도 있어 근거가 아니다
        elif g.startswith("jakarta.") or "jakarta" in a or "jakarta" in c:
            jakarta = True
        elif (g.startswith("javax.") or g == "javax" or a.startswith("javax.")) and not g.startswith(_NON_EE_JAVAX):
            javax = True
    if jakarta:
        return True
    return False if javax else None


def _java_number(v: str) -> Optional[int]:
    v = (v or "").strip()
    m = re.fullmatch(r"1\.(\d+)(?:\.\d+)?", v)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r"(\d+)(?:\.\d+)*", v)
    return int(m.group(1)) if m else None


def pom_java(text: str) -> Optional[int]:
    """pom에 명시된 최소 Java 버전을 반환한다.
    컴파일러 속성을 먼저 보고, 없으면 maven-compiler-plugin 설정을 본다. ``1.8``은 8로 읽는다.
    어디에도 없으면 None을 반환한다.

    Properties in order: `maven.compiler.release`, `.target`, `.source`, `java.version`; then the plugin's
    `<release>` / `<target>` / `<source>`."""
    root = _pom_root(text)
    if root is None:
        return None
    pel = _kid(root, "properties")
    props = {_local(c.tag): (c.text or "").strip() for c in (list(pel) if pel is not None else [])
             if isinstance(c.tag, str)}

    def resolve(v: str) -> str:
        for _ in range(3):
            m = re.fullmatch(r"\$\{([^}]+)\}", v.strip())
            if not m:
                break
            v = props.get(m.group(1), "")
        return v

    for k in ("maven.compiler.release", "maven.compiler.target", "maven.compiler.source", "java.version"):
        n = _java_number(resolve(props.get(k, "")))
        if n:
            return n
    for plugin in root.iter():
        if _local(plugin.tag) != "plugin" or _txt(plugin, "artifactId") != "maven-compiler-plugin":
            continue
        conf = _kid(plugin, "configuration")
        for k in ("release", "target", "source"):
            n = _java_number(resolve(_txt(conf, k)))
            if n:
                return n
    return None


def _metadata_versions(text: str) -> list[str]:
    """maven-metadata.xml에서 ``<versions>`` 목록을 읽는다.
    목록이 없으면 ``<release>`` / ``<latest>``를 쓴다."""
    root = _pom_root(text or "")
    if root is None:
        return []
    out: list[str] = []
    versioning = _kid(root, "versioning")
    for v in _kids(_kid(versioning, "versions"), "version"):
        t = (v.text or "").strip()
        if t:
            out.append(t)
    if not out:
        for k in ("release", "latest"):
            t = _txt(versioning, k)
            if t:
                out.append(t)
    return out


def _sorted_unique(vs: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for v in vs:
        if v and v not in seen:
            seen[v] = None
    return sorted(seen, key=_vkey)


# ---------------------------------------------------------------------------------------------------------------------
# 저장소 조회
# ---------------------------------------------------------------------------------------------------------------------
def newest_stable_release(lookup: Any, group_id: str, artifact_id: str) -> tuple[Optional[str], str]:
    """저장소에 있는 g:a의 최신 정식 릴리스와 조회 오류 문구를 반환한다. 프리릴리스와 스냅숏은 뺀다.
    찾지 못하면 (None, 오류 문구)를 반환한다. 예외는 던지지 않는다.

    The one rule for "the newest stable release" of an artifact nothing manages: the restructure's version
    rules (`Restructurer._repository_release`) and the recipe-version placeholders
    (`sbmig/rewrite/recipe_versions.py`) both call it. The error text is empty when the repository answered and
    simply has no release; it is the lookup's own error when no repository answered."""
    try:
        versions = list(lookup.versions(group_id, artifact_id) or [])
        found = next((str(v) for v in reversed(versions) if v and not is_prerelease(str(v))), None)
        if found:
            return found, ""
        err = ""
        probe = getattr(lookup, "_lookup", None)
        if callable(probe):
            try:
                err = str(probe(group_id, artifact_id)[2] or "")
            except Exception:  # noqa: BLE001
                err = ""
        return None, err
    except Exception as e:  # noqa: BLE001 - no repository answer = unknown, never a raise
        return None, f"{type(e).__name__}: {e}"


@dataclass
class RepositoryListing:
    """저장소 전체에 물어본 버전 목록을 담는 클래스. 버전마다 그 버전을 목록에 준 저장소 URL을 담는다.

    `versions`: version -> shown URLs (set order) whose `maven-metadata.xml` lists it. `asked`: (shown URL,
    outcome) per repository of the set. `unreadable`: shown URLs that neither answered nor said "not found"
    (timeout, refused connection, 401 / 403, a URL skipped after earlier failures). Local repository versions
    are not part of it: a local copy is no evidence of what the repository serves."""
    versions: dict[str, list[str]] = field(default_factory=dict)
    asked: list[tuple[str, str]] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)


class RepositoryLookup:
    """저장소에서 릴리스 목록과 후보 pom을 조회하는 클래스.
    실행마다 하나를 만들고 조회 결과는 인스턴스에 캐시한다.
    테스트에서는 ``tests/conftest.py``가 오프라인 가짜 구현으로 바꾼다. 실제 저장소에 접속하지 않는다."""
    def __init__(self, cfg: Config, *, fetch: Optional[Fetch] = None, fetch_bytes: Optional[FetchBytes] = None,
                 project_root: Optional[Path] = None, status: Optional[Status] = None) -> None:
        self.cfg = cfg
        # 프로젝트 루트를 받는다. 프로젝트 pom의 <repositories>도 조회한다
        self.project_root = Path(project_root) if project_root else None
        build = getattr(cfg, "build", None)
        libs = getattr(cfg, "libraries", None)
        self.timeout = float(getattr(build, "repository_timeout_seconds", 10) or 10)
        self.include_prerelease = bool(getattr(libs, "include_prerelease", False))
        self.max_pom_checks = max(0, int(getattr(libs, "max_pom_checks", 6) or 0))
        self._fetch_fn: Fetch = fetch or self._urllib_fetch
        self._fetch_bytes_fn: FetchBytes = fetch_bytes or self._urllib_fetch_bytes   # jar 내려받기
        self._status_fn: Status = status or self._urllib_status                    # 특정 파일이 있는지만 확인
        self._jars: dict[tuple[str, str, str, Optional[str]], Optional[bytes]] = {}
        self._url_done = False
        self._url: Optional[str] = None
        self._creds: Optional[tuple[str, str]] = None
        self._last_error = ""
        self._versions: dict[tuple[str, str], tuple[list[str], str, str]] = {}   # (버전 목록, 출처, 오류)
        self._poms: dict[tuple[str, str, str], Optional[str]] = {}
        # pom을 받은 저장소 URL을 기록한다. 운영자가 Maven의 settings 미러와 비교할 수 있다
        self._pom_sources: dict[tuple[str, str, str], str] = {}
        self._failures = 0                                        # 주 URL의 연속 타임아웃, 연결 실패 횟수
        self._dead = ""                                           # 값이 있으면 주 저장소를 다시 조회하지 않는다
        # 조회할 저장소 전체. 조회 순서대로 (url, 자격증명, 출처)
        self._sources: Optional[list[tuple[str, Optional[tuple[str, str]], str]]] = None
        self._url_failures: dict[str, int] = {}                   # URL별 연속 타임아웃, 연결 실패 횟수
        self._url_dead: dict[str, str] = {}                       # URL별로 이번 실행에서 다시 조회하지 않는 이유
        self._trace: dict[tuple[str, str], list[tuple[str, str]]] = {}   # (g, a)별 [(url, 결과), …]
        self._answered: dict[tuple[str, str], str] = {}           # (g, a)의 버전 목록을 준 URL
        # 취약점 조치가 쓰는 조회 결과. 저장소 전체의 버전 목록과 버전별 pom 확인 결과다
        self._listings: dict[tuple[str, str], RepositoryListing] = {}
        self._probes: dict[tuple[str, str, str, bool], tuple[str, list[str]]] = {}
        self.settings_files: list[str] = []                       # 읽은 settings.xml 파일
        self.settings_missing: list[str] = []                     # 찾았지만 없거나 읽지 못한 settings 파일
        self.url_notes: list[str] = []                            # URL을 넣거나 뺀 이유

    # ------------------------------------------------------------------ HTTP 요청
    def _urllib_fetch(self, url: str, credentials: Optional[tuple[str, str]], timeout: float) -> Optional[str]:
        """URL에 GET 요청을 한 번 보낸다. 자격증명이 있으면 basic auth를 쓴다.
        오류가 나면 None을 반환한다. 후보는 대부분 원래 없는 파일이라 404는 경고하지 않는다.

        `User-Agent: sbmig`; proxies from the environment (urllib). The failure text goes to `_last_error`."""
        self._last_error = ""
        headers = {"User-Agent": "sbmig"}
        if credentials:
            token = base64.b64encode(f"{credentials[0]}:{credentials[1]}".encode()).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read(MAX_FETCH_BYTES)
                charset = r.headers.get_content_charset() or "utf-8"
            return data.decode(charset, errors="replace")
        except urllib.error.HTTPError as e:
            self._last_error = f"HTTP {e.code}"
            log.debug("release lookup %s → HTTP %s", shown_url(url), e.code)
        except TimeoutError as e:
            self._last_error = f"timeout after {timeout:.0f}s"
            log.debug("release lookup %s → timeout (%s)", shown_url(url), mask_url_secrets(url, str(e)))
        except urllib.error.URLError as e:
            reason = e.reason
            self._last_error = (f"timeout after {timeout:.0f}s" if isinstance(reason, (socket.timeout, TimeoutError))
                                else mask_url_secrets(url, f"unreachable ({reason})"))
            log.debug("release lookup %s → %s", shown_url(url), mask_url_secrets(url, str(reason)))
        except Exception as e:  # noqa: BLE001 - 잘못된 URL, OSError, http.client 오류
            self._last_error = mask_url_secrets(url, f"{type(e).__name__}: {e}")[:120]
            log.debug("release lookup %s → %s", shown_url(url), mask_url_secrets(url, str(e)))
        return None

    def _urllib_fetch_bytes(self, url: str, credentials: Optional[tuple[str, str]], timeout: float,
                            max_bytes: int) -> Optional[bytes]:
        """jar를 ``max_bytes``까지만 내려받는다. 더 크거나 오류가 나면 None을 반환한다."""
        self._last_error = ""
        headers = {"User-Agent": "sbmig"}
        if credentials:
            token = base64.b64encode(f"{credentials[0]}:{credentials[1]}".encode()).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                length = r.headers.get("Content-Length")
                if length and length.isdigit() and int(length) > max_bytes:
                    self._last_error = f"jar larger than {max_bytes // (1024 * 1024)} MB"
                    return None
                data = r.read(max_bytes + 1)
            if len(data) > max_bytes:
                self._last_error = f"jar larger than {max_bytes // (1024 * 1024)} MB"
                return None
            return data
        except urllib.error.HTTPError as e:
            self._last_error = f"HTTP {e.code}"
        except Exception as e:  # noqa: BLE001
            self._last_error = mask_url_secrets(url, f"{type(e).__name__}: {e}")[:120]
        log.debug("jar download %s → %s", shown_url(url), self._last_error)
        return None

    def local_jar_bytes(self, group_id: str, artifact_id: str, version: str, *,
                        max_bytes: int = 20 * 1024 * 1024) -> Optional[bytes]:
        """로컬 저장소에 있는 jar의 바이트를 반환한다. 빌드가 쓰는 그 파일이다.
        없거나 ``max_bytes``보다 크거나 읽지 못하면 None을 반환한다."""
        d = self._local_dir(group_id, artifact_id)
        f = d / version / f"{artifact_id}-{version}.jar" if d is not None else None
        try:
            if f is not None and f.is_file() and f.stat().st_size <= max_bytes:
                return f.read_bytes()
        except OSError as e:
            log.debug("local jar %s:%s:%s: %s", group_id, artifact_id, version, e)
        return None

    def jar_bytes(self, group_id: str, artifact_id: str, version: str, classifier: Optional[str] = None, *,
                  max_bytes: int = 20 * 1024 * 1024) -> Optional[bytes]:
        """후보 jar의 바이트를 저장소에서, 없으면 로컬 저장소에서 읽어 반환한다.
        크기를 넘거나 오류가 나면 None을 반환한다. 응답하지 않는 저장소는 건너뛴다.
        결과는 (g, a, v, classifier)마다 캐시한다."""
        key = (group_id, artifact_id, version, classifier or None)
        if key in self._jars:
            return self._jars[key]
        name = f"{artifact_id}-{version}" + (f"-{classifier}" if classifier else "") + ".jar"
        data: Optional[bytes] = None
        try:
            rel = f"{group_id.replace('.', '/')}/{artifact_id}/{version}/{name}"
            for url, creds, _o in self._ordered_sources(group_id, artifact_id):
                if self._url_dead.get(url):
                    continue
                data = self._fetch_bytes_fn(f"{url}{rel}", creds, self.timeout, max_bytes)
                if data:
                    break
            if not data:
                d = self._local_dir(group_id, artifact_id)
                f = d / version / name if d is not None else None
                if f is not None and f.is_file() and f.stat().st_size <= max_bytes:
                    data = f.read_bytes()
        except Exception as e:  # noqa: BLE001
            log.debug("jar_bytes(%s:%s:%s): %s", group_id, artifact_id, version, without_userinfo(str(e)))
            data = None
        self._jars[key] = data or None
        return self._jars[key]

    def _ordered_sources(self, group_id: str, artifact_id: str) -> list[tuple[str, Optional[tuple[str, str]], str]]:
        """(g, a)의 버전 목록을 준 URL을 맨 앞에 둔 저장소 순서를 반환한다.
        pom과 jar도 그 저장소에 있을 가능성이 가장 높다."""
        srcs = list(self.repository_urls())
        hit = self._answered.get((group_id, artifact_id))
        if hit:
            srcs.sort(key=lambda t: 0 if t[0] == hit else 1)
        return srcs

    def _fetch(self, url: str, credentials: Optional[tuple[str, str]] = None, base: Optional[str] = None
               ) -> Optional[str]:
        """URL에 GET 요청을 한 번 보낸다.
        시간 초과나 연결 실패가 ``UNREACHABLE_LIMIT``번 이어지면 이 실행에서 그 URL을 다시 조회하지 않는다.
        404, 401 같은 응답은 접속은 된다는 뜻이라 횟수를 0으로 되돌린다. 횟수는 URL마다 센다.

        Without the limit an air-gapped host without a mirror would wait `repository_timeout_seconds` for
        every library of every case."""
        base = base or next((u for u, _c, _o in self.repository_urls() if url.startswith(u)), None) or self._url or ""
        if credentials is None and base:
            credentials = next((c for u, c, _o in self.repository_urls() if u == base), None)
        dead = self._url_dead.get(base) or (self._dead if base == self._url else "")
        if dead:
            self._last_error = dead
            return None
        self._last_error = ""
        try:
            text = self._fetch_fn(url, credentials, self.timeout)
        except Exception as e:  # noqa: BLE001
            self._last_error = ("timeout" if isinstance(e, TimeoutError)
                                else mask_url_secrets(url, f"{type(e).__name__}: {e}"))[:120]
            log.debug("release lookup %s → %s", shown_url(url), mask_url_secrets(url, str(e)))
            text = None
        if text:
            self._url_failures[base] = 0
            if base == self._url:
                self._failures = 0
            return text
        if self._last_error.startswith(("timeout", "unreachable")):
            n = self._url_failures.get(base, 0) + 1
            self._url_failures[base] = n
            if base == self._url:
                self._failures = n
            if n >= UNREACHABLE_LIMIT:
                why = f"{shown_url(base)} did not answer ({self._last_error}); skipped for the rest of the run"
                self._url_dead[base] = why
                if base == self._url:
                    self._dead = why
                log.info("release lookup: %s did not answer %d times in a row (%s) — not asked again in this run",
                         shown_url(base), n, self._last_error)
        else:
            self._url_failures[base] = 0                          # 404, 401도 응답이다. 접속은 된다
            if base == self._url:
                self._failures = 0
        return None

    # ------------------------------------------------------------------ 조회할 저장소
    def repository_url(self) -> Optional[str]:
        """주 저장소 URL(끝에 ``/``)을 반환한다. ``repository_urls``의 첫 항목이다. 없으면 None을 반환한다."""
        if self._url_done:
            return self._url
        self._url_done = True
        srcs = self.repository_urls()
        self._url, self._creds = (srcs[0][0], srcs[0][1]) if srcs else (None, None)
        return self._url

    def repository_urls(self) -> list[tuple[str, Optional[tuple[str, str]], str]]:
        """조회할 저장소 전체를 Maven 규칙에 따라 (url, 자격증명, 이유) 목록으로 반환한다.
        - ``build.repository_url``을 지정했으면 맨 앞에 둔다. settings로 정한 주 URL과 다르면 WARNING을 한 번 남긴다
        - 그다음은 settings 활성 프로필 저장소, 프로젝트 pom 저장소, Central 순이다
        - 각 저장소는 그 저장소를 포함하는 첫 settings 미러의 URL로 바꾼다. 차단 미러에 걸린 저장소는 뺀다
        - offline이면 미러가 없는 Central은 뺀다
        실행마다 한 번 계산한다. 사용하는 URL과 이유를 INFO로 남긴다.

        Settings files: `build.settings_file`, else `~/.m2/settings.xml`, plus the global
        `$MAVEN_HOME/conf/settings.xml`. Active-profile repositories include pluginRepositories. Credentials
        of `build.repository_url`: `build.repository_server_id` first, else the `<server>` of a mirror /
        repository with the same URL."""
        if self._sources is not None:
            return self._sources
        out: list[tuple[str, Optional[tuple[str, str]], str]] = []
        notes: list[str] = []
        try:
            build = getattr(self.cfg, "build", None)
            offline = bool(getattr(build, "offline", False))
            # 사용자 settings를 전역 settings보다 앞에 둔다. Maven도 사용자 설정을 먼저 두고 합친다
            files: list[tuple[Path, str]] = []
            configured_settings = getattr(build, "settings_file", None)
            if configured_settings and str(configured_settings).strip():
                files.append((Path(str(configured_settings)).expanduser(), "build.settings_file"))
            else:
                # Maven은 `user.home`/.m2/settings.xml을 읽는다. Python의 홈은 %USERPROFILE%이라 PC에 따라 다를 수 있다
                # repo-probe가 찾은 경로를 출력한다. 두 경로가 다른 PC도 확인할 수 있다
                files.append((Path.home() / ".m2" / "settings.xml", "~/.m2/settings.xml"))
            g = global_settings_file(self.cfg)
            if g is not None and all(g.resolve() != f.resolve() for f, _o in files if f.exists()):
                files.append((g, "global settings"))
            datas: list[tuple[SettingsData, str]] = []
            for f, origin in files:
                d = read_settings(str(f))
                if d is not None:
                    datas.append((d, origin))
                    self.settings_files.append(f"{d.path} ({origin})")
                else:
                    state = "unreadable (see the WARNING above)" if f.is_file() else "missing"
                    self.settings_missing.append(f"{f} ({origin}): {state}")
            # (id, url, mirrorOf, creds, origin, blocked). Maven처럼 사용자 미러를 먼저 두고 같은 id의 전역 미러는 버린다
            # 회사 settings는 `maven-default-http-blocker` id를 Nexus 미러로 다시 쓴다. 전역 차단 미러가 그 자리를 가져가면 안 된다
            # `blocked`는 id가 아니라 그 파일의 값이다. `!id`로 뺀 저장소는 Maven처럼 원래 URL을 쓴다
            mirrors = []
            mirror_ids: set[str] = set()
            for d, origin in datas:
                for mid, url, mo, creds in d.mirrors:
                    if mid and mid in mirror_ids:
                        continue
                    mirror_ids.add(mid)
                    mirrors.append((mid, url, mo, creds, origin, mid in d.blocked))
            servers: dict[str, Optional[tuple[str, str]]] = {}
            for d, _o in reversed(datas):             # 사용자 settings가 전역 settings를 덮어쓴다
                servers.update(d.servers)
            # 조회 순서대로 미러를 적용할 저장소 목록
            repos: list[tuple[str, str, Optional[tuple[str, str]], str]] = []
            for d, origin in datas:
                for rid, url, creds in d.repos:
                    repos.append((rid, url, creds, f"{origin} active-profile repository '{rid}'"))
                # Maven은 플러그인과 build extension을 pluginRepository에서 받는다. <repository>와 같은 URL은 한 번만 넣는다
                for rid, url, creds in getattr(d, "plugin_repos", []):
                    if not any(u == url for _r, u, _c, _o in repos):
                        repos.append((rid, url, creds, f"{origin} active-profile pluginRepository '{rid}'"))
            for rid, url, origin in pom_repositories(self.project_root):
                repos.append((rid, url, servers.get(rid), origin))
            repos.append(("central", CENTRAL, None, "Maven Central"))
            settings_gave_url = False
            for rid, url, creds, origin in repos:
                hit = next(((mid, murl, mo, mcreds, morigin, mblocked) for mid, murl, mo, mcreds, morigin, mblocked in mirrors
                            if mirror_covers(mo, rid, url)), None)
                if hit is not None:
                    mid, murl, mo, mcreds, morigin, mblocked = hit
                    if is_blocking_mirror(murl, mblocked):
                        # Maven 3.8.1 이상의 기본 http 차단 미러에 걸린 저장소는 Maven도 쓸 수 없다
                        # 0.0.0.0에 접속하지 않고 뺀 이유만 남긴다
                        notes.append(f"{rid} ({url}) is blocked by Maven's HTTP blocker (mirror '{mid}', mirrorOf {mo}, {morigin}): "
                                     "Maven 3.8.1+ refuses plain-http external repositories — use an https URL, override the "
                                     "mirror in the user settings.xml, or set build.repository_url (asked first, never mirrored)")
                        continue
                    settings_gave_url = True
                    out.append((murl, mcreds, f"settings mirror '{mid or '?'}' (mirrorOf {mo}) covering {rid} — {morigin}"))
                elif rid == "central" and offline:
                    notes.append("Maven Central skipped (build.offline)")
                else:
                    if origin.startswith("build.settings_file") or origin.startswith("~/.m2") or origin.startswith("global"):
                        settings_gave_url = True
                    if rid == "central" and any(not is_blocking_mirror(murl, mblocked) for _i, murl, _m, _c, _o, mblocked in mirrors):
                        # Central을 포함하는 미러가 없으면 sbmig는 Central을 직접 읽는다
                        # Maven은 Central에서 실패하는 PC도 있어서 이 점을 남긴다
                        notes.append("Maven Central is not covered by any settings mirror: sbmig reads it directly, which is fine ONLY if "
                                     "Maven can download from Central too — check with one build or `mvn dependency:get`; if Maven fails "
                                     "there (PKIX / proxy) either let Maven reach a host it can (mirrorOf central → that URL) or cover "
                                     "central with the Nexus mirror (mirrorOf *) so sbmig and Maven read one place")
                    out.append((url, creds, origin))
            configured = getattr(build, "repository_url", None)
            if configured and str(configured).strip():
                u = _normalize_url(str(configured))
                # 목록에서 빠진 저장소라도 URL이 같으면 그 <server> 자격증명을 쓴다
                # build.repository_url로 차단된 Nexus를 다시 가리킬 때도 로그인이 필요하다
                sid = getattr(build, "repository_server_id", None)
                creds, creds_from = None, ""
                if sid:                                   # 운영자가 지정한 server id가 URL로 찾는 것보다 우선한다
                    creds = servers.get(str(sid))
                    if creds is None:
                        notes.append(f"build.repository_server_id {sid}: no usable <server> credentials in the settings")
                    else:
                        creds_from = f"; credentials from server {sid}"
                if creds is None:
                    creds = next((c for cu, c, _o in out if cu == u and c), None) or next(
                        (mc for _i, mu, _mo, mc, _mo2, _b in mirrors if mu == u and mc), None) or next(
                        (rc for _rid, ru, rc, _ro in repos if ru == u and rc), None)
                    if creds is not None:
                        creds_from = "; credentials from the settings entry with the same URL"
                derived = next((x[0] for x in out if x[0] != CENTRAL), None)
                if derived and derived != u:
                    notes.append(f"Maven itself resolves from {derived} (settings); sbmig's lookups use build.repository_url {u} "
                                 "— a stale yml value would show up here")
                out.insert(0, (u, creds, "build.repository_url (explicit: first)" + creds_from))
        except Exception as e:  # noqa: BLE001
            # 메모와 로그에 남긴다. 조용히 넘어가면 build.repository_url까지 빠지고 Central만 남는다
            notes.append(f"repository set incomplete: building it failed midway ({type(e).__name__}: {e}) — an sbmig error, "
                         "report this line; the URLs above are what was collected before it")
        seen: set[str] = set()
        uniq: list[tuple[str, Optional[tuple[str, str]], str]] = []
        for u, c, o in out:
            if u and u not in seen:
                seen.add(u)
                uniq.append((u, c, o))
        self._sources = uniq
        # 메모는 보고서와 로그로 나간다. URL의 사용자 정보는 뺀다
        notes = [without_userinfo(n) for n in notes]
        self.url_notes = notes
        for u, _c, o in uniq:
            log.info("repository lookup: %s (%s)", shown_url(u), o)
        for m in self.settings_missing:
            log.info("repository lookup: settings %s", m)
        if self.project_root is None:
            log.info("repository lookup: no project root — the poms' <repositories> are not part of this set")
        for n in notes:
            (log.warning if n.startswith(("Maven itself resolves", "build.repository_server_id", "repository set incomplete"))
             else log.info)(
                "repository lookup: %s", n)
        if not uniq:
            log.info("repository lookup: no repository URL (offline, no mirror / repository / build.repository_url)")
        return uniq

    def lookup_trace(self, group_id: str, artifact_id: str) -> list[tuple[str, str]]:
        """(g, a)의 maven-metadata.xml을 어느 URL에 조회해서 무엇을 받았는지 목록으로 반환한다.
        조회한 뒤에야 채워진다."""
        return list(self._trace.get((group_id, artifact_id), []))

    def remote_failures(self, group_id: str, artifact_id: str) -> str:
        """라이브러리를 찾지 못한 이유가 저장소 장애인지 알려 준다.
        정상으로 응답한 원격 저장소가 없고 읽기에 실패한 곳이 있으면 ``remote repositories unreadable: …``를 반환한다.
        빈 문자열은 응답한 곳이 있거나, 모두 "없음"으로 답했거나, 원격 저장소가 없다는 뜻이다.
        문장이 있으면 호출하는 쪽은 그 라이브러리가 저장소에 없다고 단정하지 않는다."""
        trace = self.lookup_trace(group_id, artifact_id)
        remote = [(u, o) for u, o in trace if u.startswith(("http://", "https://"))]
        if not remote or any(o.startswith("ok") for _u, o in remote):
            return ""
        bad = [(u, o) for u, o in remote if not o.startswith(("not found", "empty"))]
        return ("remote repositories unreadable: " + ", ".join(f"{shown_url(u)} {o}" for u, o in bad)) if bad else ""

    def _local_dir(self, group_id: str, artifact_id: str) -> Optional[Path]:
        try:
            from .mvn import local_repo_path
            return local_repo_path(self.cfg).joinpath(*group_id.split("."), artifact_id)
        except Exception as e:  # noqa: BLE001
            log.debug("local repository path: %s", e)
            return None

    def _local_versions(self, d: Optional[Path]) -> list[str]:
        """로컬 저장소 디렉토리에 있는 버전 목록을 반환한다.
        maven-metadata*.xml과 pom이 들어 있는 하위 디렉토리 이름을 읽는다."""
        if d is None or not d.is_dir():
            return []
        out: list[str] = []
        try:
            for f in sorted(d.glob("maven-metadata*.xml")):
                try:
                    out += _metadata_versions(f.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
            for sub in sorted(d.iterdir()):
                if sub.is_dir() and any(sub.glob("*.pom")):
                    out.append(sub.name)
        except OSError as e:
            log.debug("local repository %s: %s", d, e)
        return out

    # ------------------------------------------------------------------ 버전과 pom 조회
    def _lookup(self, group_id: str, artifact_id: str) -> tuple[list[str], str, str]:
        """(g, a)의 (버전 목록, 출처, 오류)를 조회하고 캐시한다.
        각 URL의 maven-metadata.xml을 먼저 보고, 없으면 로컬 저장소를 본다.
        오류 문구는 프롬프트에 그대로 들어간다. 그래서 경우마다 다르게 쓴다."""
        key = (group_id, artifact_id)
        if key in self._versions:
            return self._versions[key]
        versions: list[str] = []
        source = error = ""
        trace: list[tuple[str, str]] = []
        try:
            sources = self.repository_urls()
            rel = f"{group_id.replace('.', '/')}/{artifact_id}/maven-metadata.xml"
            for url, creds, _origin in sources:
                if self._url_dead.get(url):
                    trace.append((url, "skipped: did not answer earlier in this run"))
                    continue
                meta = f"{url}{rel}"
                text = self._fetch(meta, creds, url)
                got = _metadata_versions(text) if text else []
                if got:
                    versions, source = got, shown_url(meta)
                    trace.append((url, f"ok ({len(got)} release(s))"))
                    self._answered[key] = url
                    break
                # 404나 빈 응답이면 저장소에 없는 것이다. 그 밖의 실패는 읽지 못한 것으로 본다
                # 읽지 못한 저장소가 있으면 Nexus에 없다고 단정하지 않는다
                if text:
                    outcome = "empty maven-metadata.xml"
                elif not self._last_error or self._last_error.startswith("HTTP 404"):
                    outcome = "not found (HTTP 404)" if self._last_error else "not found"
                elif self._last_error.startswith(("HTTP 401", "HTTP 403")):
                    outcome = f"{self._last_error.split()[0]} {self._last_error.split()[1]} (credentials?)"
                else:
                    outcome = self._last_error
                trace.append((url, outcome))
            if not versions:
                remote = [(u, o) for u, o in trace if u.startswith(("http://", "https://"))]
                unreadable = [(u, o) for u, o in remote if not o.startswith(("ok", "not found", "empty"))]
                if not sources:
                    error = "no repository URL (offline)"
                elif unreadable:
                    error = "remote repositories unreadable: " + ", ".join(f"{shown_url(u)} {o}" for u, o in unreadable)
                else:
                    error = "maven-metadata.xml not found at " + ", ".join(shown_url(u + rel) for u, _o in trace[:3]) \
                        + (f" (+{len(trace) - 3} more)" if len(trace) > 3 else "")
                d = self._local_dir(group_id, artifact_id)
                local = self._local_versions(d)
                if local:
                    versions, source = local, str(d)
                    trace.append((str(d), f"ok ({len(local)} release(s), local repository)"))
                    error = ("remote repositories unreadable: " + ", ".join(f"{shown_url(u)} {o}" for u, o in unreadable)
                             + "; local repository only") if unreadable else ""
                else:
                    trace.append((str(d) if d is not None else "local repository", "nothing"))
        except Exception as e:  # noqa: BLE001
            log.debug("versions(%s:%s): %s", group_id, artifact_id, without_userinfo(str(e)))
            error = error or without_userinfo(f"{type(e).__name__}: {e}")[:120]
        # 사람이 읽는 기록이라 URL의 사용자 정보를 뺀다. 조회에는 쓰지 않는다
        self._trace[key] = [(shown_url(u) if u.startswith(("http://", "https://")) else u, o) for u, o in trace]
        result = (_sorted_unique(versions), source, error)
        self._versions[key] = result
        return result

    def versions(self, group_id: str, artifact_id: str) -> list[str]:
        """저장소나 로컬 저장소에 있는 그 아티팩트의 모든 버전을 오래된 것부터 반환한다."""
        return list(self._lookup(group_id, artifact_id)[0])

    def listing(self, group_id: str, artifact_id: str) -> RepositoryListing:
        """저장소 전체에 버전 목록을 물어보고 합친 결과를 반환한다. 버전마다 목록을 준 저장소를 기록한다.
        읽지 못한 저장소는 ``unreadable``에 남긴다. 로컬 저장소는 보지 않는다. 예외를 던지지 않는다.

        Asks the `maven-metadata.xml` of EVERY repository of `repository_urls()` (a URL skipped after earlier
        failures counts as unreadable). Beside `_lookup`, which stops at the first repository that answers and
        serves the migration's callers: this method never writes `_versions`, `_answered` or `_trace`, so their
        answers do not change; it shares the per-URL failure counters (`_fetch`), so a repository that times out
        twice here is skipped by later calls of either. Cached per (g, a). Contract: docs/INTERFACES.md
        "v2.1z-dk"."""
        key = (group_id, artifact_id)
        if key in self._listings:
            return self._listings[key]
        out = RepositoryListing()
        try:
            rel = f"{group_id.replace('.', '/')}/{artifact_id}/maven-metadata.xml"
            for url, creds, _origin in self.repository_urls():
                shown = shown_url(url)
                if self._url_dead.get(url):
                    out.asked.append((shown, "skipped: did not answer earlier in this run"))
                    out.unreadable.append(shown)
                    continue
                text = self._fetch(f"{url}{rel}", creds, url)
                got = _metadata_versions(text) if text else []
                if got:
                    out.asked.append((shown, f"ok ({len(got)} release(s))"))
                    for v in _sorted_unique(got):
                        out.versions.setdefault(v, []).append(shown)
                elif text or not self._last_error or self._last_error.startswith("HTTP 404"):
                    out.asked.append((shown, "empty maven-metadata.xml" if text else "not found"))
                else:
                    out.asked.append((shown, self._last_error))
                    out.unreadable.append(shown)
        except Exception as e:  # noqa: BLE001 - 조회 실패는 읽지 못한 것으로 남긴다
            log.debug("listing(%s:%s): %s", group_id, artifact_id, without_userinfo(str(e)))
            out.unreadable.append("repository set")
        self._listings[key] = out
        return out

    def probe(self, group_id: str, artifact_id: str, version: str, *,
              accept: Optional[Callable[[str], bool]] = None) -> tuple[str, list[str]]:
        """버전 하나의 pom을 저장소마다 직접 받아 보고 (그 pom을 준 저장소 URL, 읽지 못한 저장소 목록)을 반환한다.
        찾으면 거기서 멈춘다. 아무 곳에도 없으면 URL은 빈 문자열이다. 예외를 던지지 않는다.
        ``accept``를 주면 그 함수가 True를 돌려주는 저장소만 확인한다.

        A GET of `<a>-<v>.pom` per repository in set order (what Maven asks first; a stale `maven-metadata.xml`
        does not hide a version whose files are there), `build.repository_timeout_seconds` each. A time-out or a
        refused connection counts towards the repository's failure count exactly as in `_fetch` (after
        `UNREACHABLE_LIMIT` in a row it is skipped for the rest of the run, by the listing too); a skipped URL
        counts as unreadable. Cached per (g, a, v, with or without `accept`); the caller bounds how many versions
        it probes. URLs are shown without user info."""
        key = (group_id, artifact_id, version, accept is not None)
        if key in self._probes:
            return self._probes[key]
        found, unreadable = "", []
        try:
            rel = f"{group_id.replace('.', '/')}/{artifact_id}/{version}/{artifact_id}-{version}.pom"
            for url, creds, _o in self.repository_urls():
                shown = shown_url(url)
                if accept is not None and not accept(url):
                    continue
                if self._url_dead.get(url):
                    unreadable.append(shown)
                    continue
                code, why = self._status_fn(f"{url}{rel}", creds, self.timeout, "GET")
                if code is None and str(why or "").startswith(("timeout", "unreachable")):
                    # 목록 조회와 같이 연속 실패를 센다. 한도에 닿으면 이 실행에서 그 저장소를 다시 조회하지 않는다
                    n = self._url_failures.get(url, 0) + 1
                    self._url_failures[url] = n
                    if n >= UNREACHABLE_LIMIT:
                        self._url_dead[url] = (f"{shown} did not answer ({why}); skipped for the rest of the run")
                        log.info("release lookup: %s did not answer %d times in a row (%s) — not asked again in this "
                                 "run", shown, n, why)
                elif code is not None:
                    self._url_failures[url] = 0
                if code in (200, 206):
                    found = shown
                    break
                if code not in (404, 410):
                    unreadable.append(shown)
        except Exception as e:  # noqa: BLE001 - 확인하지 못한 것으로 남긴다
            log.debug("probe(%s:%s:%s): %s", group_id, artifact_id, version, without_userinfo(str(e)))
            unreadable.append("repository set")
        self._probes[key] = (found, unreadable)
        return self._probes[key]

    def jar_state(self, group_id: str, artifact_id: str, version: str, classifier: str | None = None) -> str:
        """jar 파일 하나가 있는지 내려받지 않고 확인해 ``found``, ``absent``, ``unreadable`` 가운데 하나를 반환한다.
        로컬 저장소에 비어 있지 않은 일반 파일이 있거나 한 저장소라도 그 파일을 주면 ``found``다.
        모든 저장소가 없다고 답했을 때만 ``absent``다. 예외를 던지지 않는다.

        Modelled on `probe`: per repository of `repository_urls()` in set order, a HEAD of
        `<a>-<v>[-<classifier>].jar` (a GET of the first byte when the server refuses HEAD: 405 / 501),
        `build.repository_timeout_seconds` each; it stops at the first 200 / 206. 404 / 410 = not there; anything
        else (401 / 403, other status, time-out, refused connection, a URL skipped after earlier failures) makes the
        answer `unreadable` unless another repository has the file. Time-outs and refused connections count
        towards the repository's failure count exactly as in `probe`. An empty repository set is `unreadable`, never
        `absent` (the local repository alone is no evidence of what the build can download). The local file is
        looked at first (`lstat`: a link is not a regular file). Cached per (g, a, v, classifier). The four values
        come from a project file: one that is empty, holds a character outside `A-Z a-z 0-9 . _ -`, starts with `.`
        or holds `..` is `unreadable` before any request or file access."""
        import stat
        key = (group_id, artifact_id, version, classifier or None)
        cache = self.__dict__.setdefault("_jar_states", {})
        if key in cache:
            return cache[key]
        name = f"{artifact_id}-{version}" + (f"-{classifier}" if classifier else "") + ".jar"
        state = "unreadable"
        # 프로젝트 파일에서 온 값이다. URL이나 경로를 벗어날 수 있는 값이면 묻지도 읽지도 않는다
        parts = (group_id, artifact_id, version) + ((classifier,) if classifier is not None else ())
        if not all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9._-]+", x) and not x.startswith(".")
                   and ".." not in x for x in parts):
            cache[key] = state
            return state
        try:
            d = self._local_dir(group_id, artifact_id)
            f = d / version / name if d is not None else None
            st = os.lstat(f) if f is not None and os.path.lexists(f) else None
            if st is not None and stat.S_ISREG(st.st_mode) and st.st_size > 0:
                state = "found"
            else:
                rel = f"{group_id.replace('.', '/')}/{artifact_id}/{version}/{name}"
                sources = list(self.repository_urls())
                unreadable = not sources
                found = False
                for url, creds, _o in sources:
                    if self._url_dead.get(url):
                        unreadable = True
                        continue
                    code, why = self._status_fn(f"{url}{rel}", creds, self.timeout, "HEAD")
                    if code in (405, 501):
                        code, why = self._status_fn(f"{url}{rel}", creds, self.timeout, "RANGE")
                    if code is None and str(why or "").startswith(("timeout", "unreachable")):
                        n = self._url_failures.get(url, 0) + 1
                        self._url_failures[url] = n
                        if n >= UNREACHABLE_LIMIT:
                            self._url_dead[url] = (f"{shown_url(url)} did not answer ({why}); skipped for the rest "
                                                   "of the run")
                            log.info("release lookup: %s did not answer %d times in a row (%s) — not asked again "
                                     "in this run", shown_url(url), n, why)
                    elif code is not None:
                        self._url_failures[url] = 0
                    if code in (200, 206):
                        found = True
                        break
                    if code not in (404, 410):
                        unreadable = True
                state = "found" if found else ("unreadable" if unreadable else "absent")
        except Exception as e:  # noqa: BLE001 - 확인하지 못한 것으로 남긴다
            log.debug("jar_state(%s:%s:%s:%s): %s", group_id, artifact_id, version, classifier or "",
                      without_userinfo(str(e)))
            state = "unreadable"
        cache[key] = state
        return state

    def pom_text(self, group_id: str, artifact_id: str, version: str) -> Optional[str]:
        """후보 버전의 pom 텍스트를 저장소 URL에서, 없으면 로컬 저장소에서 읽어 반환한다.
        어디에도 없으면 None을 반환한다. (g, a, v)별로 캐시한다."""
        key = (group_id, artifact_id, version)
        if key in self._poms:
            return self._poms[key]
        text: Optional[str] = None
        try:
            rel = f"{group_id.replace('.', '/')}/{artifact_id}/{version}/{artifact_id}-{version}.pom"
            for url, creds, _o in self._ordered_sources(group_id, artifact_id):
                text = self._fetch(f"{url}{rel}", creds, url)
                if text:
                    self._pom_sources[key] = shown_url(url)
                    break
            if not text:
                d = self._local_dir(group_id, artifact_id)
                f = d / version / f"{artifact_id}-{version}.pom" if d is not None else None
                if f is not None and f.is_file():
                    text = f.read_text(encoding="utf-8", errors="replace")
                    self._pom_sources[key] = "local repository"
        except Exception as e:  # noqa: BLE001
            log.debug("pom_text(%s:%s:%s): %s", group_id, artifact_id, version, without_userinfo(str(e)))
            text = None
        self._poms[key] = text or None
        return self._poms[key]

    def _urllib_status(self, url: str, credentials: Optional[tuple[str, str]], timeout: float,
                       method: str) -> tuple[Optional[int], str]:
        """URL에 요청을 한 번 보내고 (HTTP 상태 코드, 이유)를 반환한다. 응답이 없으면 상태 코드는 None이다.
        예외를 던지지 않는다.

        `GET` reads the body up to `MAX_FETCH_BYTES` and drops it; `RANGE` is a GET of the first byte only. An
        error status comes back as (code, "HTTP <code>")."""
        headers = {"User-Agent": "sbmig"}
        if credentials:
            token = base64.b64encode(f"{credentials[0]}:{credentials[1]}".encode()).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        if method == "RANGE":
            headers["Range"] = "bytes=0-0"
        try:
            req = urllib.request.Request(url, headers=headers, method="HEAD" if method == "HEAD" else "GET")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                if method != "HEAD":
                    r.read(1 if method == "RANGE" else MAX_FETCH_BYTES)
                return int(r.status), ""
        except urllib.error.HTTPError as e:
            return int(e.code), f"HTTP {e.code}"
        except TimeoutError:
            return None, f"timeout after {timeout:.0f}s"
        except urllib.error.URLError as e:
            reason = e.reason
            return None, (f"timeout after {timeout:.0f}s" if isinstance(reason, (socket.timeout, TimeoutError))
                          else f"unreachable ({reason})")
        except Exception as e:  # noqa: BLE001 - 잘못된 URL, OSError, http.client 오류
            return None, f"{type(e).__name__}: {e}"[:120]

    def file_answers(self, group_id: str, artifact_id: str, version: str, ext: str) -> list[tuple[str, str, str]]:
        """저장소마다 ``<a>-<v>.<ext>`` 파일을 받을 수 있는지 확인하고 (url, 결과, 설명) 목록을 반환한다.
        결과는 ok, missing, denied, failed 중 하나다. 받을 수 있는 저장소를 찾으면 거기서 멈춘다.
        jar는 내려받지 않고 HEAD로 확인한다.

        `ok` 200 / 206, `missing` 404 / 410, `denied` 401 / 403, `failed` any other status, timeout or refused
        connection. A pom is asked with GET (what Maven does; a pom is small); a jar with HEAD, and when a
        server refuses HEAD (405 / 501) with a GET of its first byte. Credentials come from the settings'
        `<server>` entries,
        never from the URL. Contract: v2.1z-ax."""
        out: list[tuple[str, str, str]] = []
        rel = f"{group_id.replace('.', '/')}/{artifact_id}/{version}/{artifact_id}-{version}.{ext}"
        try:
            for url, creds, _o in self.repository_urls():
                method = "GET" if ext == "pom" else "HEAD"
                code, why = self._status_fn(f"{url}{rel}", creds, self.timeout, method)
                if method == "HEAD" and code in (405, 501):
                    code, why = self._status_fn(f"{url}{rel}", creds, self.timeout, "RANGE")
                if code in (200, 206):
                    out.append((shown_url(url), "ok", ""))
                    break
                if code in (404, 410):
                    out.append((shown_url(url), "missing", why or f"HTTP {code}"))
                elif code in (401, 403):
                    out.append((shown_url(url), "denied", why or f"HTTP {code}"))
                else:
                    out.append((shown_url(url), "failed", mask_url_secrets(url, why) or (f"HTTP {code}" if code is not None else "no answer")))
        except Exception as e:  # noqa: BLE001
            log.debug("file_answers(%s:%s:%s %s): %s", group_id, artifact_id, version, ext, without_userinfo(str(e)))
        return out

    def pom_source(self, group_id: str, artifact_id: str, version: str) -> Optional[str]:
        """``pom_text``가 그 pom을 읽은 저장소 URL을 반환한다. 로컬이면 ``local repository``를 반환한다.
        읽지 않았거나 읽지 못했으면 None을 반환한다.
        sbmig와 Maven이 다른 URL을 조회했는지 로그에서 확인할 때 쓴다."""
        return self._pom_sources.get((group_id, artifact_id, version))

    def candidates(self, key: str, current: Optional[str]) -> RepositoryVersions:
        """``key``(groupId:artifactId)와 현재 버전으로 저장소의 후보 버전 정보를 만든다.
        같은 메이저의 새 릴리스, 상위 메이저별 최신 버전, jakarta 빌드인지, 최소 Java 버전을 담는다.
        프리릴리스는 ``libraries.include_prerelease``일 때만 넣는다. 예외를 던지지 않고, 실패는 ``error``에 남긴다.

        The pom-check order is in the module docstring."""
        cur = current if current and "${" not in current else None
        rv = RepositoryVersions(key=key, current=current, major=major_of(cur))
        try:
            parts = (key or "").split(":")
            if len(parts) < 2 or not parts[0] or not parts[1]:
                rv.error = f"not a groupId:artifactId: {key!r}"
                return rv
            g, a = parts[0], parts[1]
            versions, rv.source, rv.error = self._lookup(g, a)
            rv.urls_tried = [f"{u} → {o}" for u, o in self.lookup_trace(g, a)]
            if not versions:
                rv.error = rv.error or "no release found"
                return rv
            usable = [v for v in versions if self.include_prerelease or not is_prerelease(v)]
            by_major: dict[int, list[str]] = {}
            for v in usable:
                m = major_of(v)
                if m is not None:
                    by_major.setdefault(m, []).append(v)
            cur_major = rv.major
            if cur_major is not None:
                ck = _vkey(cur)
                same = [v for v in by_major.get(cur_major, []) if _vkey(v) > ck]
                higher_majors = sorted(m for m in by_major if m > cur_major)
            else:
                same = []
                higher_majors = sorted(by_major)
            rv.same_major = [VersionCandidate(version=v, prerelease=is_prerelease(v)) for v in same]
            rv.higher = [VersionCandidate(version=by_major[m][-1], prerelease=is_prerelease(by_major[m][-1]))
                         for m in higher_majors]
            self._check_poms(g, a, rv, by_major)
        except Exception as e:
            log.debug("candidates(%s, %s): %s", key, current, without_userinfo(str(e)), exc_info=True)
            rv.error = rv.error or without_userinfo(f"{type(e).__name__}: {e}")[:120]
        return rv

    def _check_poms(self, g: str, a: str, rv: RepositoryVersions, by_major: dict[int, list[str]]) -> None:
        """후보 버전의 pom을 읽어 jakarta 빌드인지와 최소 Java 버전을 확인한다.
        - 모두 합쳐 ``libraries.max_pom_checks``개까지만 본다
        - 같은 메이저는 최신부터 내려가다 javax 빌드를 만나면 멈춘다
        - 상위 메이저는 메이저마다 최신 하나를 본다
        - 횟수가 남으면 jakarta인 상위 메이저에서 첫 jakarta 릴리스(``first_jakarta``)까지 내려간다"""
        budget = self.max_pom_checks
        jakarta_seen: dict[str, bool] = {}
        # 후보 pom의 부모 / BOM은 이 조회 안에서 상한까지만 더 읽는다
        extra = BoundedPomFetch(self, EXTRA_POMS_PER_CHECK * max(1, self.max_pom_checks))

        def check(c: VersionCandidate) -> Optional[bool]:
            nonlocal budget
            if budget <= 0:
                return None
            budget -= 1
            text = self.pom_text(g, a, c.version)
            if text:
                c.jakarta = pom_is_jakarta(text, extra)
                c.java = pom_java(text)
            if c.jakarta is not None:
                jakarta_seen[c.version] = c.jakarta
            return c.jakarta

        # 같은 메이저는 최신부터 본다. javax 빌드가 나오면 그보다 오래된 것도 javax다
        for c in reversed(rv.same_major):
            if budget <= 0:
                break
            if check(c) is False:
                break
        # 상위 메이저는 높은 메이저부터 하나씩 본다
        for c in reversed(rv.higher):
            if budget <= 0:
                break
            check(c)
        # 남은 횟수로 jakarta인 상위 메이저의 첫 jakarta 릴리스를 찾는다
        for c in reversed(rv.higher):
            if c.jakarta is not True:
                continue
            cm = major_of(c.version)
            older = [v for v in by_major.get(cm, []) if _vkey(v) < _vkey(c.version)] if cm is not None else []
            for v in reversed(older):
                if budget <= 0:
                    break
                probe = VersionCandidate(version=v, prerelease=is_prerelease(v))
                if check(probe) is False:
                    break
        jak = [v for v, ok in jakarta_seen.items() if ok]
        rv.first_jakarta = min(jak, key=_vkey) if jak else None


# ---------------------------------------------------------------------------------------------------------------------
# 프롬프트 줄 만들기
# ---------------------------------------------------------------------------------------------------------------------
def _tag(c: VersionCandidate, first_jakarta: Optional[str] = None) -> str:
    """후보 하나를 '2.6.0 (jakarta ✓, Java 17)' 형태의 문구로 만든다.
    같은 메이저의 첫 jakarta 릴리스가 따로 있으면 덧붙인다."""
    bits: list[str] = []
    if c.jakarta is True:
        bits.append("jakarta ✓")
    elif c.jakarta is False:
        bits.append("javax")
    if c.java:
        bits.append(f"Java {c.java}")
    if c.prerelease:
        bits.append("prerelease")
    tag = ", ".join(bits)
    if (first_jakarta and c.jakarta is True and first_jakarta != c.version
            and major_of(first_jakarta) == major_of(c.version)):
        tag = f"{tag}; first jakarta release {first_jakarta}" if tag else f"first jakarta release {first_jakarta}"
    return f"{c.version} ({tag})" if tag else c.version


def _listing(cands: list[VersionCandidate], first_jakarta: Optional[str], cap: int = 6) -> str:
    """후보 목록을 표시 문구로 만든다. 최신 ``cap``개만 보이고 나머지는 '… (+n)'으로 줄인다."""
    shown = cands[-cap:]
    rest = len(cands) - len(shown)
    if first_jakarta in {c.version for c in shown}:
        first_jakarta = None                                  # 목록에 이미 jakarta ✓로 보인다. 따로 쓰지 않는다
    body = ", ".join(_tag(c, first_jakarta) for c in shown)
    return f"… (+{rest}), {body}" if rest > 0 else body


def hint_lines(rv: RepositoryVersions, entry: Any = None) -> list[str]:
    """라이브러리 하나에 대한 프롬프트 줄을 만든다. 표 항목 줄, 저장소 정보, 결론 한 줄 순서다.
    조회에 실패하면 같은 메이저에 머물라는 한 줄만 덧붙인다.
    예외를 던지지 않는다. 프롬프트 줄 때문에 수정이 깨지면 안 된다.

    Examples: `<key> — current 2.4.2; same major (2.x) in the repository, newer than current: 2.5.0 (javax),
    2.6.0 (jakarta ✓, Java 17)`; `<key> — higher majors: 3.x: 3.3.0 (jakarta ✓; first jakarta release
    3.2.0)`."""
    lines: list[str] = []
    try:
        if entry is not None:
            from sbmig.core.jakarta_libraries import library_hint_line
            lines.append(library_hint_line(entry, rv.current))
        key = rv.key
        if rv.error and not rv.same_major and not rv.higher:
            lines.append(f"{key} — the repository could not be read ({rv.error}); stay on the same major and ask "
                         "if unsure")
            return lines
        where = "" if not rv.source or rv.source.startswith(("http://", "https://")) else " (local repository only)"
        if where:
            # 원격을 읽지 못한 사실을 남긴다. "새 릴리스 없음"이 Nexus에 없다는 뜻으로 읽히면 안 된다
            failed = [t.split(" → ", 1) for t in (rv.urls_tried or []) if t.startswith(("http://", "https://"))]
            bad = [f"{u} {o}" for u, o in failed if not o.startswith(("ok", "not found", "empty"))]
            if bad:
                where = f" (remote repositories unreadable: {', '.join(bad)}; local repository only)"
        fj = rv.first_jakarta
        if rv.current and rv.major is not None:
            if rv.same_major:
                lines.append(f"{key} — current {rv.current}; same major ({rv.major}.x) in the repository{where}, "
                             f"newer than current: {_listing(rv.same_major, fj)}")
            else:
                lines.append(f"{key} — current {rv.current}; no newer release on the {rv.major}.x line in the "
                             f"repository{where}")
            if rv.higher:
                majors = "; ".join(f"{major_of(c.version)}.x: {_tag(c, fj)}" for c in rv.higher)
                lines.append(f"{key} — higher majors: {majors}")
        else:
            cur = f"current {rv.current} (unresolved)" if rv.current else "current version unknown"
            if rv.higher:
                majors = "; ".join(f"{major_of(c.version)}.x: {_tag(c, fj)}" for c in rv.higher)
                lines.append(f"{key} — {cur}; newest release per major in the repository{where}: {majors}")
            else:
                lines.append(f"{key} — {cur}; the repository lists no release{where}")
        verdict = _verdict_line(rv, entry)
        if verdict:
            lines.append(verdict)
    except Exception as e:  # noqa: BLE001
        log.debug("hint_lines(%s): %s", getattr(rv, "key", "?"), without_userinfo(str(e)))
    return lines


def _verdict_line(rv: RepositoryVersions, entry: Any = None) -> str:
    """프롬프트 규칙 14에 따라 어떤 버전을 쓸지 결론을 한 줄로 만든다.
    모델이 표 줄과 저장소 줄을 스스로 조합하지 않게 한다.
    검사 순서는 ``allow_major`` -> 같은 메이저의 jakarta -> 상위 메이저의 jakarta -> jakarta 없음이다.
    현재 버전을 모르거나 저장소에 릴리스가 없으면 빈 문자열을 반환한다.

    * the table names the jakarta build under other coordinates (`jakarta_key`): switch to them, `<verify>`;
    * a person's `allow_major`: approved as given, `<verify>`;
    * a same-major jakarta build exists (repository ✓, or the table pins one on the current line): raise to
      it, no `<verify>`;
    * none on the current line but the table / the repository knows a jakarta release of a higher major: the
      major upgrade is allowed here, newest release of that major, port what changes, `<verify>` required;
    * releases but no jakarta build known on any line (usually a jakarta-native library whose pom declares no
      `jakarta.*` dependency, e.g. Spring itself): the API changed inside the same major, fix the code against
      the managed version and leave the version (never a `<no_script>` refusal)."""
    try:
        current = rv.current
        cm = rv.major if rv.major is not None else major_of(current)
        if not current or cm is None:
            return ""
        if getattr(entry, "moved_from", None):
            # 표가 다른 좌표의 빌드를 알려 준다. 표의 버전을 지금 좌표의 버전처럼 말하지 않는다
            return (f"{rv.key} → verdict: switch the declaration to {entry.jakarta_key}, the coordinates of its jakarta "
                    f"build in the library table (version {entry.version} or a newer release of it) — write <verify>")
        allow = bool(getattr(entry, "allow_major", False)) if entry is not None else False
        ev = str(getattr(entry, "version", "") or "") if entry is not None else ""
        em = major_of(ev) if ev else None
        if allow and ev:
            return (f"{rv.key} → verdict: a person approved the move to {ev} (allow_major) — use it as given and "
                    f"write <verify>")
        same_jakarta = [c.version for c in rv.same_major if c.jakarta]
        pinned_same = ev if ev and em == cm and (not current or parse_version(ev) > parse_version(current)) else ""
        if same_jakarta or pinned_same:
            target = same_jakarta[-1] if same_jakarta else pinned_same
            return (f"{rv.key} → verdict: raise to {target} (same major {cm}.x, jakarta build) — no major change, "
                    f"no <verify> needed")
        higher_jakarta = [c for c in rv.higher if c.jakarta]
        table_higher = ev if ev and em is not None and em > cm else ""
        if table_higher or higher_jakarta:
            best = table_higher or higher_jakarta[-1].version
            since = f"; first jakarta release {rv.first_jakarta}" if rv.first_jakarta and rv.first_jakarta != best \
                else (f"; jakarta since {getattr(entry, 'jakarta_since', '')}"
                      if entry is not None and getattr(entry, "jakarta_since", "") else "")
            return (f"{rv.key} → verdict: the {cm}.x line has NO jakarta build, so a major upgrade to {best} is "
                    f"allowed here (rule 14: the newest release of that major{since}) — port what that major "
                    f"changes (coordinates, removed packages, API) and write <verify>; the change will be listed "
                    f"for the operator")
        if rv.same_major or rv.higher:
            # 거절하지 않고 API 변경으로 본다. pom에 jakarta를 선언하지 않는 jakarta 전용 라이브러리도 있다
            return (f"{rv.key} → verdict: no jakarta build is known on any line — the API changed inside the same "
                    f"major: fix the code against the version the parent chain / Boot BOM manages and leave the "
                    f"version")
        return ""
    except Exception as e:  # noqa: BLE001
        log.debug("_verdict_line(%s): %s", getattr(rv, "key", "?"), without_userinfo(str(e)))
        return ""
