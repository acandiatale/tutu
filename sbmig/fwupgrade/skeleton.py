"""웹 모듈에 넣을 애플리케이션 클래스, 등록 클래스, application.properties를 만드는 모듈.

Contract: docs/FW-UPGRADE.md section 9 (and 6.3, last sentence, for ``no_datasource_props``).

- Two packages. The generated classes (registrations, Tomcat safeguards, the bean step's configuration classes) live in
  ``<group id>.boot`` (rules ``boot.package_suffix``, ``application_names``), a package that neither is nor contains a
  package of the project. The application class lives in the root package of the project (``root_package``) and scans
  only the package of the generated classes (``scanBasePackages``); the project's beans arrive through
  ``@ImportResource``.
- The registrations class has its own template (``templates/WebXmlRegistrations.java.j2``, a copy of the
  restructure's one without date, notes or class names in the comment): a bean whose ``env`` is set takes an
  ``Environment`` and reads the withheld init-params from it (``webplan._withhold_secrets``).
- ``merge_properties`` never rewrites an existing line: it parses the file the way ``java.util.Properties`` does
  (logical lines, ``\\`` continuations, ``=`` / ``:`` / blank separators, escaped keys) only to learn which keys
  are defined, and appends the others. Written text is ASCII apart from the Korean comment lines (non-ASCII
  values become ``\\uXXXX``), so the file reads the same as UTF-8 and as ISO-8859-1.
- Boot 4.1.0 facts (checked with the jars in ``~/.m2`` and by ``tests/fwupgrade/test_skeleton_spring.py``): the
  datasource auto-configurations are ``org.springframework.boot.jdbc.autoconfigure.*`` in ``spring-boot-jdbc``,
  which only the JDBC starter brings; ``spring-jdbc`` alone configures no ``DataSource``. Excluding a class that is
  not on the classpath is accepted by Boot (``AutoConfigurationImportSelector`` checks only present classes)."""
from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import jinja2

from sbmig.fwupgrade.model import Prop
from sbmig.restructure.webxml_registrations import CLASS_NAME, doc_text, java_string

# 대상 Boot 4.1에서 datasource 자동 설정 클래스가 있는 패키지
BOOT_JDBC_PACKAGE = "org.springframework.boot.jdbc.autoconfigure"
EXCLUDE_KEY = "spring.autoconfigure.exclude"
FALLBACK_PACKAGE = "app"
_SAFE_DOC = re.compile(r"^[A-Za-z0-9_.\-$]{1,80}$")

_JAVA_KEYWORDS = {
    "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char", "class", "const", "continue",
    "default", "do", "double", "else", "enum", "extends", "final", "finally", "float", "for", "goto", "if",
    "implements", "import", "instanceof", "int", "interface", "long", "native", "new", "package", "private",
    "protected", "public", "return", "short", "static", "strictfp", "super", "switch", "synchronized", "this",
    "throw", "throws", "transient", "try", "void", "volatile", "while", "true", "false", "null", "var", "record",
    "yield", "sealed", "permits", "_",
}
_IDENT = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")

_TEMPLATES = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(Path(__file__).parent / "templates")),
    autoescape=False, keep_trailing_newline=True, undefined=jinja2.StrictUndefined)


# ---- 이름 ---------------------------------------------------------------------------------------------


def _segment(text: str) -> str:
    """글을 Java 이름 조각으로 쓸 수 있게 고친다. 영문자나 숫자가 하나도 없으면 빈 문자열이고, 이름에 쓰지 않는다."""
    out = re.sub(r"[^A-Za-z0-9_]", "_", text)
    if not out or not re.search(r"[A-Za-z0-9]", out):
        return ""
    if out[0].isdigit():
        out = "_" + out
    return out + "_" if out in _JAVA_KEYWORDS else out


def legal_package(group_id: str) -> str:
    """groupId를 Java 패키지 이름으로 바꿔서 반환한다.
    쓸 수 없는 문자는 ``_``로 바꾼다. 숫자로 시작하는 조각은 앞에, 예약어는 뒤에 ``_``를 붙인다.
    남는 조각이 없으면 ``app``을 반환한다."""
    parts = [_segment(p) for p in (group_id or "").strip().split(".")]
    parts = [p for p in parts if p]
    return ".".join(parts) or FALLBACK_PACKAGE


def _camel(artifact_id: str) -> str:
    """artifactId를 단어마다 대문자로 시작하는 클래스 이름으로 바꾼다. ``order-web``은 ``OrderWeb``이 된다.
    숫자로 시작하면 앞에 ``App``을 붙인다. 쓸 문자가 없으면 빈 문자열이다."""
    words = [w for w in re.split(r"[^A-Za-z0-9]+", artifact_id or "") if w]
    name = "".join(w[:1].upper() + w[1:] for w in words)
    if not name:
        return ""
    return "App" + name if name[0].isdigit() else name


def _clashes(pkg: str, taken: set[str]) -> bool:
    """프로젝트가 이미 쓰는 패키지이거나 그 상위 패키지면 True를 반환한다.
    그런 패키지를 스캔하면 컴포넌트 스캔이 프로젝트의 클래스까지 읽는다."""
    return any(t == pkg or t.startswith(pkg + ".") for t in taken)


def application_names(group_id: str, artifact_id: str, taken: set[str], rules) -> tuple[str, str]:
    """생성한 클래스를 두는 패키지와 애플리케이션 클래스의 이름을 ``(패키지, 클래스)``로 반환한다.
    애플리케이션 클래스 자신의 패키지는 ``root_package``가 정한다. 여기서 정한 패키지는 그 클래스가 스캔하는 곳이다.
    패키지는 groupId 뒤에 ``boot``를 붙인 이름이다. 클래스는 artifactId를 낙타 표기로 바꾸고 ``Application``을 붙인다.
    프로젝트에 이미 있는 패키지이거나 그 상위 패키지면 ``boot2``, ``boot3``처럼 번호를 붙인다.
    groupId를 패키지로 쓸 수 없으면 쓸 수 있게 고친다."""
    suffix = _segment(rules.text("boot.package_suffix", "boot")) or "boot"
    base = f"{legal_package(group_id)}.{suffix}"
    pkg, i = base, 2
    while _clashes(pkg, set(taken or ())):
        pkg, i = f"{base}{i}", i + 1
    cls = f"{_camel(artifact_id) or 'App'}{_segment(rules.text('boot.application_suffix', 'Application'))}"
    return pkg, cls


def _legal(package: str) -> bool:
    """Java 패키지 이름으로 쓸 수 있으면 True를 반환한다. 빈 이름은 False다."""
    return bool(package) and all(_IDENT.match(p) and p not in _JAVA_KEYWORDS for p in package.split("."))


def root_package(group_id: str, packages: Iterable[str]) -> str:
    """애플리케이션 클래스를 둘 프로젝트의 루트 패키지를 반환한다. ``packages``는 프로젝트 자신의 패키지다.
    - 패키지가 없거나 모두 groupId의 패키지이거나 그 아래면 groupId의 패키지다
    - 아니면 패키지들이 함께 쓰는 가장 긴 앞부분이다. 두 조각보다 짧거나 Java 이름이 아니면 groupId의 패키지다

    ``packages`` holds no package this run generates. Contract: docs/FW-UPGRADE.md section 9."""
    base = legal_package(group_id)
    own = sorted({p for p in packages if p})
    if all(p == base or p.startswith(base + ".") for p in own):
        return base
    common: list[str] = []
    for part in zip(*(p.split(".") for p in own)):
        if len(set(part)) > 1:
            break
        common.append(part[0])
    found = ".".join(common)
    return found if len(common) >= 2 and _legal(found) else base


def _check_names(package: str, class_name: str) -> None:
    """소스를 만들기 전에 패키지와 클래스 이름이 올바른 Java 이름인지 확인한다. 아니면 ``ValueError``를 던진다."""
    if not _IDENT.match(class_name or "") or class_name in _JAVA_KEYWORDS:
        raise ValueError(f"not a Java class name: {class_name!r}")
    if not _legal(package):
        raise ValueError(f"not a Java package name: {package!r}")


# ---- 생성 Java -----------------------------------------------------------------------------------------


def application_source(package: str, class_name: str, imports: list[str], war: bool, *, scan_package: str) -> str:
    """``@SpringBootApplication`` 애플리케이션 클래스의 소스를 반환한다.
    컴포넌트 스캔은 ``scan_package``만 읽는다. 생성한 클래스가 있는 패키지다.
    ``imports``의 위치를 쓰인 순서대로 ``@ImportResource``로 가져온다. 비어 있으면 어노테이션을 넣지 않는다.
    ``war``면 ``SpringBootServletInitializer``를 상속한다. 이름이 Java 이름이 아니면 ``ValueError``를 던진다."""
    _check_names(package, class_name)
    _check_names(scan_package, class_name)
    seen: list[str] = []
    for r in imports or []:
        if r and r not in seen:
            seen.append(r)
    return _TEMPLATES.get_template("Application.java.j2").render(
        package=package, class_name=class_name, scan_package=scan_package,
        imports=[java_string(r) for r in seen], war=bool(war))


def registrations_source(package: str, plan: Any) -> str:
    """web.xml 선언을 옮긴 등록 클래스의 소스를 반환한다.
    ``plan``은 ``WebPlan``이나 그 ``registrations``다. 없거나 등록할 빈이 없으면 빈 문자열을 반환한다."""
    reg = plan if plan is None or hasattr(plan, "has_beans") else getattr(plan, "registrations", None)
    if reg is None or not getattr(reg, "has_beans", False):
        return ""
    _check_names(package, CLASS_NAME)
    for bean in [*reg.servlets, *reg.filters]:
        bean.setdefault("env", False)
    skipped = [{"kind": s["kind"], "name": doc_text(s["name"])} for s in reg.skipped if _SAFE_DOC.match(s["name"])]
    return _TEMPLATES.get_template("WebXmlRegistrations.java.j2").render(
        package=package, class_name=CLASS_NAME, servlets=reg.servlets, filters=reg.filters,
        listeners=reg.listeners, error_pages=reg.error_pages, skipped=skipped,
        uses_env=any(b["env"] for b in [*reg.servlets, *reg.filters]))


# ---- application.properties ------------------------------------------------------------------------------


def _logical_lines(text: str) -> list[str]:
    """``java.util.Properties``가 읽는 논리 줄 목록을 반환한다. 주석과 빈 줄은 뺀다."""
    out: list[str] = []
    cur: list[str] | None = None
    for raw in re.split(r"\r\n|\r|\n", text):
        line = raw.lstrip(" \t\f")
        if cur is None and (not line or line[0] in "#!"):
            continue
        trail = len(line) - len(line.rstrip("\\"))
        body = line[:-1] if trail % 2 == 1 else line
        if cur is None:
            cur = [body]
        else:
            cur.append(body)
        if trail % 2 == 0:
            out.append("".join(cur))
            cur = None
    if cur is not None:
        out.append("".join(cur))
    return out


def _unescape(raw: str) -> str:
    """properties 파일의 이스케이프를 풀어 실제 글로 바꾼다. 줄바꿈, 탭, 유니코드 이스케이프를 푼다.
    키와 값을 비교하려고 읽을 때만 쓴다. 파일의 내용은 바꾸지 않는다."""
    out, i = [], 0
    while i < len(raw):
        ch = raw[i]
        if ch == "\\" and i + 1 < len(raw):
            nxt = raw[i + 1]
            if nxt == "u" and re.fullmatch(r"[0-9A-Fa-f]{4}", raw[i + 2:i + 6] or ""):
                out.append(chr(int(raw[i + 2:i + 6], 16)))
                i += 6
                continue
            out.append({"t": "\t", "n": "\n", "r": "\r", "f": "\f"}.get(nxt, nxt))
            i += 2
            continue
        if ch != "\\":
            out.append(ch)
        i += 1
    return "".join(out)


def _entries(data: bytes) -> dict[str, str]:
    """properties 파일의 키와 값을 ``java.util.Properties``처럼 읽어 반환한다. 같은 키는 마지막 값을 쓴다."""
    found: dict[str, str] = {}
    for line in _logical_lines(data.decode("iso-8859-1")):
        i, n = 0, len(line)
        while i < n:
            ch = line[i]
            if ch == "\\":
                i += 2
                continue
            if ch in "=: \t\f":
                break
            i += 1
        key = _unescape(line[:i])
        j = i
        while j < n and line[j] in " \t\f":
            j += 1
        if j < n and line[j] in "=:":
            j += 1
            while j < n and line[j] in " \t\f":
                j += 1
        found[key] = _unescape(line[j:])
    return found


def defined_keys(data: bytes) -> set[str]:
    """properties 파일에 이미 정의된 키를 모아 반환한다. 이스케이프한 키와 ``:`` 구분자도 키로 센다."""
    return set(_entries(data))


def property_value(existing: bytes | None, key: str) -> str | None:
    """properties 파일에서 ``key``의 값을 이스케이프를 푼 뒤 반환한다. 파일이 없거나 키가 없으면 None이다."""
    if not existing:
        return None
    return _entries(existing).get(key)


def conflicting_keys(existing: bytes | None, props: list[Prop]) -> list[str]:
    """기존 파일이 다른 값으로 이미 정의한 키를 ``props`` 순서대로 반환한다. 같은 값으로 정의된 키는 넣지 않는다.
    파일이 없으면 빈 목록을 반환한다. 값은 이스케이프를 푼 뒤에 비교한다."""
    if not existing:
        return []
    have = _entries(existing)
    out: list[str] = []
    for p in props or []:
        if p.key in have and have[p.key] != p.value and p.key not in out:
            out.append(p.key)
    return out


def _escape(text: str, key: bool) -> str:
    """키나 값을 properties 파일에 쓸 수 있게 이스케이프한다. 한글처럼 ASCII가 아닌 문자는 유니코드 이스케이프로 쓴다.
    그래서 파일을 UTF-8로 읽어도 ISO-8859-1로 읽어도 같은 값이 된다.
    공백은 키에서는 모두, 값에서는 맨 앞에 있을 때만 이스케이프한다."""
    out: list[str] = []
    for i, ch in enumerate(text):
        o = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\f":
            out.append("\\f")
        elif ch == " " and (key or i == 0):
            out.append("\\ ")
        elif ch in "=:#!":
            out.append("\\" + ch)
        elif o < 0x20 or o > 0x7E:
            out.extend(f"\\u{u:04x}" for u in _utf16(ch))
        else:
            out.append(ch)
    return "".join(out)


def _utf16(ch: str) -> list[int]:
    """문자 하나를 UTF-16 코드 값으로 바꾼다. 이모지처럼 큰 코드의 문자는 값이 두 개다."""
    o = ord(ch)
    if o <= 0xFFFF:
        return [o]
    o -= 0x10000
    return [0xD800 + (o >> 10), 0xDC00 + (o & 0x3FF)]


def _comment(text: str) -> str:
    """설명을 properties 주석 한 줄로 만든다. 설명이 없으면 빈 문자열이고 주석을 쓰지 않는다."""
    one = " ".join((text or "").split())
    return f"# {one}" if one else ""


def merge_properties(existing: bytes | None, props: list[Prop]) -> bytes:
    """기존 application.properties에 없는 키만 덧붙인 내용을 반환한다. 파일이 없으면 새로 만든다.
    기존 줄은 바이트 하나 바꾸지 않는다. 이미 정의된 키와 같은 목록 안의 두 번째 키는 쓰지 않는다.
    설명이 바뀌는 곳마다 그 설명을 주석 한 줄로 붙인다. 덧붙일 키가 없으면 기존 내용을 그대로 반환한다."""
    old = existing or b""
    have = defined_keys(old)
    nl = "\r\n" if b"\r\n" in old else "\n"
    lines: list[str] = []
    last_comment: str | None = None
    for p in props or []:
        if not p.key or p.key in have:
            continue
        have.add(p.key)
        c = _comment(p.comment)
        if c and c != last_comment:
            if lines:
                lines.append("")
            lines.append(c)
        last_comment = c
        lines.append(f"{_escape(p.key, True)}={_escape(p.value, False)}")
    if not lines:
        return old
    head = b""
    if old:
        text = old.decode("iso-8859-1")
        if not text.endswith(("\n", "\r")):
            head += nl.encode()
        # 마지막 줄이 \로 끝나면 다음 줄이 이어 붙는다. 빈 줄을 하나 더 둬서 끊는다
        last = re.split(r"\r\n|\r|\n", text.rstrip("\r\n"))[-1] if text.strip() else ""
        if (len(last) - len(last.rstrip("\\"))) % 2 == 1:
            head += nl.encode()
        head += nl.encode()
    return old + head + (nl.join(lines) + nl).encode("utf-8")


def no_datasource_props(rules) -> list[Prop]:
    """업그레이드 뒤 DataSource 빈이 없을 때 쓸 속성을 반환한다. datasource 자동 설정을 끄는 한 줄이다.
    규칙에 끌 클래스가 없으면 빈 목록을 반환한다.

    Simple names of ``boot.no_datasource_excludes`` are completed with the Boot 4.1 package. The exclusion is
    harmless without ``spring-boot-jdbc`` and needed when a JDBC starter is on the classpath without a URL
    (evidence: ``tests/fwupgrade/test_skeleton_spring.py``)."""
    names = []
    for n in rules.strs("boot.no_datasource_excludes"):
        n = n.strip()
        if not n:
            continue
        full = n if "." in n else f"{BOOT_JDBC_PACKAGE}.{n}"
        if full not in names:
            names.append(full)
    if not names:
        return []
    return [Prop(key=EXCLUDE_KEY, value=",".join(names), comment="DataSource 빈이 없어서 datasource 자동 설정을 끈다")]
