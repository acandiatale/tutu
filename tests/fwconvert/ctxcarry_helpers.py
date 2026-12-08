"""Shared helpers of the context carry tests: a tree builder, the carry call, and the three checks every test applies
(the copy differs only by the allowed spans, every output parses, every reference in the output resolves)."""
from __future__ import annotations

import difflib
import re
from pathlib import Path

from lxml import etree

from sbmig.fwconvert.carry import CarriedBytes, ContextCarry, FrameworkTypes, LeftRow, OwnCarry
from sbmig.fwconvert.ctxcarry import carry_context
from sbmig.fwconvert.datasource import DatasourceScan, scan_datasource
from sbmig.fwconvert.rules import load_rules

RULES = load_rules("Example", {"naming": {"package_root": "com.example"}})
BOOT = "app-boot"
RES = f"{BOOT}/src/main/resources"
BEANS_NS = "http://www.springframework.org/schema/beans"
P_NS = "http://www.springframework.org/schema/p"
C_NS = "http://www.springframework.org/schema/c"
# bean names the generated project provides
STAND_INS = {"dataSource", "transactionManager", "sqlSessionFactory", "sqlSessionTemplate"}

HEAD = ('<?xml version="1.0" encoding="UTF-8"?>\n'
        '<beans xmlns="http://www.springframework.org/schema/beans"\n'
        '       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\n'
        '       xmlns:p="http://www.springframework.org/schema/p"\n'
        '       xmlns:c="http://www.springframework.org/schema/c"\n'
        '       xmlns:util="http://www.springframework.org/schema/util"\n'
        '       xmlns:context="http://www.springframework.org/schema/context"\n'
        '       xmlns:tx="http://www.springframework.org/schema/tx"\n'
        '       xmlns:aop="http://www.springframework.org/schema/aop"\n'
        '       xmlns:jee="http://www.springframework.org/schema/jee"\n'
        '       xmlns:mvc="http://www.springframework.org/schema/mvc"\n'
        '       xmlns:task="http://www.springframework.org/schema/task"\n'
        '       xmlns:mybatis="http://mybatis.org/schema/mybatis-spring">\n')
TAIL = "</beans>\n"


def beans(body: str) -> str:
    return HEAD + body + TAIL


def web_xml(root: str | None = "classpath:applicationContext.xml", *, listener: bool = True,
            dispatcher: str | None = None, extra: str = "") -> str:
    parts = ['<?xml version="1.0" encoding="UTF-8"?>\n<web-app xmlns="http://xmlns.jcp.org/xml/ns/javaee" version="3.1">\n']
    if root is not None:
        parts.append(f"  <context-param><param-name>contextConfigLocation</param-name>"
                     f"<param-value>{root}</param-value></context-param>\n")
    if listener:
        parts.append("  <listener><listener-class>org.springframework.web.context.ContextLoaderListener"
                     "</listener-class></listener>\n")
    if dispatcher is not None:
        init = (f"<init-param><param-name>contextConfigLocation</param-name><param-value>{dispatcher}"
                "</param-value></init-param>") if dispatcher else ""
        parts.append("  <servlet><servlet-name>dispatcher</servlet-name><servlet-class>"
                     f"org.springframework.web.servlet.DispatcherServlet</servlet-class>{init}</servlet>\n")
    parts.append(extra)
    parts.append("</web-app>\n")
    return "".join(parts)


def write(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(body, bytes):
            p.write_bytes(body)
        else:
            p.write_text(body, encoding="utf-8")


def own_carry(carried=(), left=(), stereotyped=None) -> OwnCarry:
    own = OwnCarry(module=BOOT)
    for c in carried:
        own.carried[c] = f"{BOOT}/src/main/java/{c.replace('.', '/')}.java"
    for c in left:
        own.left[c] = LeftRow("class", c, "uses-framework", ref="com.example.fw.Core")
    own.stereotyped = dict(stereotyped or {})
    return own


FW = FrameworkTypes(prefixes=("com.example.fw",))


def run(root: Path, *, own: OwnCarry | None = None, fw: FrameworkTypes = FW, taken=frozenset(),
        datasource: DatasourceScan | None = None, db_files: list[str] | None = None) -> ContextCarry:
    if datasource is None:
        files = db_files if db_files is not None else sorted(
            p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()
            and p.suffix in (".xml", ".properties") and "WEB-INF/web.xml" not in p.as_posix())
        datasource = scan_datasource(root, files, RULES)
    return carry_context(root, own or own_carry(), fw, datasource, boot_module=BOOT, taken=frozenset(taken))


def out(result: ContextCarry, path: str) -> bytes:
    for f in result.files:
        if f.path == path:
            assert isinstance(f, CarriedBytes)
            return f.data
    raise AssertionError(f"{path} not in {[f.path for f in result.files]}")


def paths(result: ContextCarry) -> list[str]:
    return sorted(f.path for f in result.files)


def rows(result: ContextCarry, kind: str | None = None) -> list[tuple[str, str, str]]:
    return [(r.kind, r.why, r.name) for r in result.rows if kind is None or r.kind == kind]


def row_of(result: ContextCarry, name: str) -> LeftRow:
    hit = [r for r in result.rows if r.name == name]
    assert len(hit) == 1, (name, result.rows)
    return hit[0]


# ---- the three checks -----------------------------------------------------------------------


def assert_only(orig: bytes, new: bytes, *, removed=(), added=(), replaced: dict[str, str] | None = None) -> None:
    """The copy differs from the original only by blocks of removed lines whose first line holds one of ``removed``,
    added lines that hold one of ``added``, and lines changed by ``replaced`` (old text -> new text)."""
    a = orig.decode("latin-1").splitlines(keepends=True)
    b = new.decode("latin-1").splitlines(keepends=True)
    rep = replaced or {}

    def fixed(line: str) -> str:
        for old, newer in rep.items():
            line = line.replace(old, newer)
        return line

    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        gone, came = a[i1:i2], b[j1:j2]
        if tag == "replace" and len(gone) == len(came) and all(fixed(g) == c for g, c in zip(gone, came)):
            continue
        first = next((g for g in gone if g.strip()), None)
        if gone:
            assert first is not None and any(m in first for m in removed), ("removed", gone)
        for c in came:
            assert any(x in c for x in added), ("added", c)


def assert_parses(result: ContextCarry) -> None:
    parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
    for f in result.files:
        if f.path.endswith(".xml"):
            etree.fromstring(f.data, parser)


def _defs_and_refs(data: bytes) -> tuple[set[str], list[str]]:
    parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True, remove_comments=True)
    root = etree.fromstring(data, parser)
    defs: set[str] = set()
    refs: list[str] = []
    for el in root.iter(etree.Element):
        local = etree.QName(el).localname
        if local == "alias":
            defs.add(el.get("alias"))
            refs.append(el.get("name"))
        elif el.get("id"):
            defs.add(el.get("id"))
        if local == "bean" and el.get("name"):
            defs.update(x for x in re.split(r"[,;\s]+", el.get("name")) if x)
        for k, v in el.attrib.items():
            q = etree.QName(k)
            if q.namespace in (P_NS, C_NS) and q.localname.endswith("-ref"):
                refs.append(v)
            elif q.namespace is None and k in ("ref", "parent", "factory-bean", "key-ref", "value-ref"):
                if not (k == "parent" and local == "ref"):
                    refs.append(v)
            elif q.namespace is None and k == "depends-on":
                refs += [x for x in re.split(r"[,;\s]+", v) if x]
            elif q.namespace is None and k in ("bean", "local") and local in ("ref", "idref"):
                refs.append(v)
    return defs, [r for r in refs if r and "${" not in r and "#{" not in r]


def assert_refs_resolve(result: ContextCarry, originals: dict[str, bytes]) -> None:
    """Every reference in the output names a definition or alias that stays, a stand-in the generated project
    provides, or a name no carried original file defined."""
    out_defs: set[str] = set()
    out_refs: list[str] = []
    for f in result.files:
        if f.path.endswith(".xml"):
            d, r = _defs_and_refs(f.data)
            out_defs |= d
            out_refs += r
    orig_defs: set[str] = set()
    for data in originals.values():
        orig_defs |= _defs_and_refs(data)[0]
    for ref in out_refs:
        assert ref in out_defs or ref in STAND_INS or ref not in orig_defs, ref
