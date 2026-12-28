"""``@WebServlet``, ``@WebFilter``, ``@WebListener`` 클래스를 모두 등록하려면 어느 패키지를 스캔해야 하는지 정하는 모듈.
생성한 Application의 ``@ServletComponentScan``은 자기 패키지만 보므로, 그 밖에 있는 클래스의 패키지를 찾아 준다.

Contract: docs/INTERFACES.md "v2.1z-fv". Pure functions; the restructurer writes the files.

Facts read from spring-boot 4.1.0 (`javap -c`): `WebServletHandler` registers a `ServletRegistrationBean` with the
annotation's patterns, and a registration bean without patterns maps to `/*`. A servlet annotated without a URL
pattern (its pattern is in `web.xml`) must therefore not be reached by a widened scan.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

_NOISE_RE = re.compile(r'//[^\n]*|/\*.*?\*/|"""(?:\\.|[^\\])*?"""|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])+\'', re.DOTALL)
_PACKAGE_RE = re.compile(r"^\s*package\s+([\w.]+)\s*;", re.MULTILINE)
_WEB_RE = re.compile(r"@(?:[\w.]+\.)?Web(Servlet|Filter|Listener)\b\s*(\()?")
_INIT_RE = re.compile(r"@(?:[\w.]+\.)?WebInitParam\s*\([^()]*\)")
_MAPPED_RE = re.compile(r"\b(?:value|urlPatterns|servletNames)\s*=")
_COMPLETE_RE = re.compile(r"<(?:[\w.-]+:)?web-app\b[^>]*\bmetadata-complete\s*=\s*[\"']true[\"']", re.IGNORECASE)


@dataclass
class WebClass:
    """어노테이션이 붙은 클래스 하나를 담는다. ``mapped``가 False면 어노테이션에 URL 패턴이 없는 서블릿이나 필터다."""
    fqcn: str
    package: str
    mapped: bool = True


@dataclass
class ScanPlan:
    """생성할 Application의 스캔 범위를 담는다. ``packages``가 비어 있으면 인자 없는 어노테이션으로 충분하다.

    `default_package` / `unmapped_beside`: classes no scan is written for, by reason (the package cannot be named; it
    also holds a class whose annotation has no URL pattern)."""
    base: str
    packages: list[str] = field(default_factory=list)
    default_package: list[str] = field(default_factory=list)
    unmapped_beside: list[str] = field(default_factory=list)

    def covers(self, fqcn: str) -> bool:
        """클래스가 스캔 범위 안에 있으면 True를 반환한다."""
        pkg = fqcn.rpartition(".")[0]
        return any(within(pkg, p) for p in (self.packages or [self.base]))


def within(pkg: str, base: str) -> bool:
    """``pkg``가 ``base``이거나 그 아래 패키지면 True를 반환한다."""
    return pkg == base or pkg.startswith(base + ".")


def metadata_complete(web_xml: str) -> bool:
    """web.xml이 ``metadata-complete="true"``면 True를 반환한다. 그런 WAR는 서버가 어노테이션을 읽지 않는다."""
    return bool(_COMPLETE_RE.search(re.sub(r"<!--.*?-->", "", web_xml or "", flags=re.DOTALL)))


def _mapped(code: str, m: re.Match[str]) -> bool:
    """어노테이션에 URL 패턴이나 서블릿 이름이 있으면 True를 반환한다. 리스너는 패턴이 필요 없다."""
    if m.group(1) == "Listener":
        return True
    if not m.group(2):
        return False
    depth, i = 1, m.end()
    while i < len(code) and depth:
        depth += {"(": 1, ")": -1}.get(code[i], 0)
        i += 1
    args = _INIT_RE.sub("", code[m.end():i - 1])
    return bool(_MAPPED_RE.search(args)) or ("=" not in args and bool(args.strip()))


def annotated_classes(files: Iterable[Path]) -> list[WebClass]:
    """Java 소스에서 세 어노테이션 가운데 하나가 붙은 클래스를 찾는다. 주석과 문자열 안의 이름은 보지 않는다."""
    out: list[WebClass] = []
    for f in files:
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "@" not in text or "Web" not in text:
            continue
        code = _NOISE_RE.sub(lambda m: " " if m.group(0).startswith("/") else '""', text)
        hits = list(_WEB_RE.finditer(code))
        if not hits:
            continue
        p = _PACKAGE_RE.search(code)
        pkg = p.group(1) if p else ""
        out.append(WebClass(f"{pkg}.{f.stem}" if pkg else f.stem, pkg, all(_mapped(code, h) for h in hits)))
    return out


def plan_scan(base: str, classes: list[WebClass]) -> ScanPlan:
    """``base`` 패키지의 Application이 ``classes``를 모두 등록하도록 스캔할 패키지를 정한다.
    - 모두 ``base`` 아래 있으면 패키지를 적지 않는다
    - 다른 패키지 아래에 있는 패키지는 적지 않는다. 겹치면 같은 클래스를 두 번 등록한다
    - URL 패턴이 없는 서블릿이나 필터까지 닿는 패키지는 스캔하지 않는다. Boot가 그 클래스를 ``/*``에 매핑한다"""
    plan = ScanPlan(base)
    outside = [k for k in classes if not within(k.package, base)]
    plan.default_package = sorted(k.fqcn for k in outside if not k.package and k.mapped)
    unmapped = {k.package for k in outside if not k.mapped}
    found = {k.package for k in outside if k.package and k.mapped}
    usable = {p for p in found if not any(within(u, p) for u in unmapped)}
    if usable:
        every = usable | {base}
        top = {p for p in every if not any(p != q and within(p, q) for q in every)}
        plan.packages = ([base] if base in top else []) + sorted(top - {base})
    plan.unmapped_beside = sorted(k.fqcn for k in outside if k.package and k.mapped and not plan.covers(k.fqcn))
    return plan


def not_scanned_followups(plan: ScanPlan, registered: set[str]) -> list[str]:
    """스캔이 닿지 않는 클래스를 이유마다 인수인계 한 줄로 만든다. ``registered``는 다른 방법으로 등록한 클래스다.
    한국어 문장은 ``sbmig/report/i18n.py``에 있다."""
    out = []
    for names, why in ((plan.default_package, "the default package cannot be scanned"),
                       (plan.unmapped_beside, "the same package holds a servlet or filter annotated without a URL "
                                              "pattern, which a scan would map to /*")):
        left = [x for x in names if x not in registered]
        if left:
            shown = ", ".join(left[:10]) + (f" and {len(left) - 10} more" if len(left) > 10 else "")
            out.append(f"{len(left)} @WebServlet / @WebFilter / @WebListener class(es) not registered: {shown} — {why}; "
                       f"move them below {plan.base} or register them as beans")
    return out
