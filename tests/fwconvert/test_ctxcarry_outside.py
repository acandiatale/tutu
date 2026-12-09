"""carry_context on settings that lie in a folder no pom names (docs/INTERFACES.md "v2.1z-dq", part 3): a `web.xml`
outside `WEB-INF` is read, and a location the existing rules do not resolve is looked up once more by its path; exactly
one file outside every classpath and web folder is taken and carried to the place its location names, with one
`skipped` line. Several candidates, patterns and placeholders stay unresolved; a location the existing rules resolve
keeps its result."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from sbmig.fwconvert.ctxcarry import TAKEN_LINE, root_name
from tests.fwconvert.ctxcarry_helpers import RES, assert_parses, beans, out, paths, rows, run, web_xml, write
from tests.fwconvert.test_ctxcarry_hostile import _child

REPO = Path(__file__).resolve().parents[2]
CONFIG = "DEV/config"
LOOSE_WEB = f"{CONFIG}/web/web.xml"


def _taken(file: str, location: str) -> str:
    return TAKEN_LINE.format(file=file, location=location)


def _company(tmp_path: Path, root: str = "classpath:applicationContext.xml", **extra: str) -> None:
    files = {
        LOOSE_WEB: web_xml(root),
        f"{CONFIG}/applicationContext.xml": beans(
            '  <import resource="classpath:service/svc.xml"/>\n'
            '  <import resource="query/q.xml"/>\n'
            '  <context:property-placeholder location="classpath:connection/db.properties"/>\n'
            '  <bean id="codes" class="org.springframework.beans.factory.config.PropertiesFactoryBean">\n'
            '    <property name="location" value="classpath:codes/codes.properties"/>\n'
            '  </bean>\n'),
        f"{CONFIG}/service/svc.xml": beans('  <bean id="svc" class="java.lang.Object"/>\n'),
        f"{CONFIG}/query/q.xml": beans('  <bean id="q" class="java.lang.Object"/>\n'),
        f"{CONFIG}/connection/db.properties": "db.url=jdbc:h2:mem:x\n",
        f"{CONFIG}/codes/codes.properties": "a=1\n",
        "DEV/public_html/index.jsp": "<html/>\n",
        "APP/pom.xml": "<project/>\n",
    }
    files.update(extra)
    write(tmp_path, files)


def test_the_outside_shape_carries_every_context_and_properties_file_with_its_line(tmp_path):
    _company(tmp_path)
    r = run(tmp_path)
    assert paths(r) == sorted([f"{RES}/applicationContext.xml", f"{RES}/service/svc.xml", f"{RES}/query/q.xml",
                               f"{RES}/connection/db.properties", f"{RES}/codes/codes.properties"])
    assert r.imports == ["classpath:applicationContext.xml"]
    assert not [x for x in rows(r) if x[1] == "unresolved"]
    assert r.errors == []
    assert r.skipped == [
        _taken(f"{CONFIG}/applicationContext.xml", "classpath:applicationContext.xml"),
        _taken(f"{CONFIG}/service/svc.xml", "classpath:service/svc.xml"),
        _taken(f"{CONFIG}/query/q.xml", "query/q.xml"),
        _taken(f"{CONFIG}/connection/db.properties", "classpath:connection/db.properties"),
        _taken(f"{CONFIG}/codes/codes.properties", "classpath:codes/codes.properties"),
    ]
    # the locations already name the new places: the files are carried byte for byte
    for rel in ("applicationContext.xml", "service/svc.xml", "query/q.xml", "connection/db.properties"):
        assert out(r, f"{RES}/{rel}") == (tmp_path / CONFIG / rel).read_bytes()
    assert r.counts["context_files"] == 3 and r.counts["properties"] == 2
    assert_parses(r)


def test_web_locations_drop_web_inf_and_read_web_inf_classes_as_the_classpath(tmp_path):
    write(tmp_path, {
        LOOSE_WEB: web_xml("/WEB-INF/config/root.xml,WEB-INF/classes/extra.xml"),
        f"{CONFIG}/root.xml": beans('  <context:property-placeholder location="/WEB-INF/props/app.properties"/>\n'
                                    '  <bean id="r" class="java.lang.Object"/>\n'),
        "DEV/other/extra.xml": beans('  <bean id="e" class="java.lang.Object"/>\n'),
        "DEV/settings/props/app.properties": "k=v\n",
    })
    r = run(tmp_path)
    assert paths(r) == sorted([f"{RES}/config/root.xml", f"{RES}/extra.xml", f"{RES}/props/app.properties"])
    assert sorted(r.imports) == ["classpath:config/root.xml", "classpath:extra.xml"]
    # a web location of a properties file becomes the classpath location of the moved file
    assert b'location="classpath:props/app.properties"' in out(r, f"{RES}/config/root.xml")
    assert len(r.skipped) == 3


def test_two_files_with_the_same_trailing_path_stay_unresolved_and_are_not_carried(tmp_path):
    _company(tmp_path, **{"DEV/backup/applicationContext.xml": beans('  <bean id="old" class="java.lang.Object"/>\n')})
    r = run(tmp_path)
    assert ("context", "unresolved", "classpath:applicationContext.xml") in rows(r)
    assert paths(r) == [] and r.imports == [] and r.skipped == []


@pytest.mark.parametrize("output", ["APP/WEB/target/classes", "DEV/build/config"])
def test_a_build_output_copy_is_no_candidate(tmp_path, output):
    _company(tmp_path, **{f"{output}/applicationContext.xml": beans('  <bean id="old" class="java.lang.Object"/>\n'),
                          f"{output}/connection/db.properties": "db.url=old\n"})
    r = run(tmp_path)
    assert r.imports == ["classpath:applicationContext.xml"]
    assert r.sources[f"{RES}/applicationContext.xml"] == f"{CONFIG}/applicationContext.xml"
    assert r.sources[f"{RES}/connection/db.properties"] == f"{CONFIG}/connection/db.properties"
    assert not [x for x in rows(r) if x[1] == "unresolved"]


def test_a_dispatcher_file_found_by_its_path_keeps_its_row_and_gets_no_line(tmp_path):
    _company(tmp_path, **{LOOSE_WEB: web_xml(dispatcher="/WEB-INF/app-servlet.xml"),
                          f"{CONFIG}/web/app-servlet.xml": beans('  <mvc:annotation-driven/>\n')})
    r = run(tmp_path)
    assert ("context", "web-layer", f"{CONFIG}/web/app-servlet.xml") in rows(r)
    assert [x for x in r.rows if x.why == "web-layer"][0].file == f"{CONFIG}/web/app-servlet.xml"
    assert not [line for line in r.skipped if "app-servlet.xml" in line]


def test_a_location_the_existing_rules_resolve_keeps_its_result(tmp_path):
    base = {"src/main/webapp/WEB-INF/web.xml": web_xml(),
            "src/main/resources/applicationContext.xml": beans(
                '  <import resource="classpath:svc.xml"/>\n'
                '  <context:property-placeholder location="classpath:db.properties"/>\n'),
            "src/main/resources/svc.xml": beans('  <bean id="s" class="java.lang.Object"/>\n'),
            "src/main/resources/db.properties": "a=1\n"}
    write(tmp_path / "plain", base)
    write(tmp_path / "doubled", base)
    write(tmp_path / "doubled", {f"{CONFIG}/applicationContext.xml": beans('  <bean id="x" class="java.lang.Object"/>\n'),
                                 f"{CONFIG}/svc.xml": beans('  <bean id="y" class="java.lang.Object"/>\n'),
                                 f"{CONFIG}/db.properties": "b=2\n"})
    a, b = run(tmp_path / "plain"), run(tmp_path / "doubled")
    assert [(f.path, f.data) for f in a.files] == [(f.path, f.data) for f in b.files]
    assert a.imports == b.imports == ["classpath:applicationContext.xml"]
    assert b.skipped == [] and not [x for x in rows(b) if x[1] == "unresolved"]


def test_a_file_inside_a_classpath_folder_at_another_path_is_not_taken(tmp_path):
    write(tmp_path, {LOOSE_WEB: web_xml("classpath:ctx.xml"),
                     "src/main/resources/spring/ctx.xml": beans('  <bean id="s" class="java.lang.Object"/>\n')})
    r = run(tmp_path)
    assert ("context", "unresolved", "classpath:ctx.xml") in rows(r)
    assert r.skipped == [] and paths(r) == []


@pytest.mark.parametrize("location", ["classpath*:spring/*.xml", "classpath:spring/ctx-?.xml",
                                      "classpath:${env}/ctx.xml", "file:/opt/app/spring/ctx.xml"])
def test_patterns_placeholders_and_other_schemes_are_not_looked_up(tmp_path, location):
    write(tmp_path, {LOOSE_WEB: web_xml(location),
                     f"{CONFIG}/spring/ctx.xml": beans('  <bean id="s" class="java.lang.Object"/>\n'),
                     f"{CONFIG}/spring/ctx-a.xml": beans('  <bean id="a" class="java.lang.Object"/>\n')})
    r = run(tmp_path)
    assert r.skipped == [] and paths(r) == [] and r.imports == []


def test_an_import_inside_a_carried_file_is_looked_up_by_the_same_rule(tmp_path):
    _company(tmp_path, **{f"{CONFIG}/applicationContext.xml": beans(
        '  <import resource="classpath:spring/batch.xml"/>\n  <import resource="missing/none.xml"/>\n'),
        f"{CONFIG}/jobs/spring/batch.xml": beans('  <bean id="b" class="java.lang.Object"/>\n')})
    r = run(tmp_path)
    assert f"{RES}/spring/batch.xml" in paths(r)
    assert _taken(f"{CONFIG}/jobs/spring/batch.xml", "classpath:spring/batch.xml") in r.skipped
    assert ("context", "unresolved", "missing/none.xml") in rows(r)


def test_a_location_that_could_carry_a_credential_is_withheld_in_the_line(tmp_path):
    secret = "classpath:conf/admin:s3cr3t@db.xml"
    write(tmp_path, {LOOSE_WEB: web_xml(secret),
                     f"{CONFIG}/conf/admin:s3cr3t@db.xml": beans('  <bean id="s" class="java.lang.Object"/>\n')})
    r = run(tmp_path)
    assert len(r.skipped) == 1
    assert "s3cr3t" not in r.skipped[0]
    assert r.skipped[0] == _taken("(name withheld)", "(name withheld)")
    assert f"{RES}/conf/admin:s3cr3t@db.xml" in paths(r)


def test_a_web_xml_outside_web_inf_is_read_only_when_its_root_is_web_app(tmp_path):
    write(tmp_path, {"DEV/config/web.xml": "<?xml version='1.0'?>\n<!-- x -->\n<project><a/></project>\n",
                     f"{CONFIG}/applicationContext.xml": beans('  <bean id="s" class="java.lang.Object"/>\n')})
    r = run(tmp_path)
    # not a web-app: nothing declared, the fallback finds no classpath applicationContext.xml either
    assert paths(r) == [] and r.skipped == []
    assert root_name(b"\xef\xbb\xbf<?xml version='1.0'?><!DOCTYPE web-app []><j:web-app xmlns:j='x'>") == "web-app"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_an_unreadable_web_xml_outside_web_inf_is_an_error_entry(tmp_path):
    _company(tmp_path)
    (tmp_path / LOOSE_WEB).chmod(0)
    try:
        r = run(tmp_path)
    finally:
        (tmp_path / LOOSE_WEB).chmod(0o644)
    assert any(e.startswith(f"{LOOSE_WEB}: could not be read") for e in r.errors)


def test_the_fixture_company_outside_sources_reads_the_loose_file_beside_a_stub(tmp_path):
    # the module's own WEB-INF/web.xml declares nothing (display name, welcome file): the real DEV/config one is read
    r = run(REPO / "fixtures/projects/company-outside-sources")
    assert paths(r) == [f"{RES}/applicationContext.xml", f"{RES}/connection/db.properties"]
    assert r.imports == ["classpath:applicationContext.xml"]
    assert r.skipped == [
        _taken(f"{CONFIG}/applicationContext.xml", "classpath:applicationContext.xml"),
        _taken(f"{CONFIG}/connection/db.properties", "classpath:connection/db.properties")]
    assert ("context", "web-layer", f"{CONFIG}/web/billing-servlet.xml") in rows(r)
    assert r.errors == []


def test_the_fixture_fw_convert_outside_has_only_a_loose_web_xml(tmp_path):
    r = run(REPO / "fixtures/projects/fw-convert-outside")
    assert paths(r) == [f"{RES}/applicationContext.xml", f"{RES}/connection/db.properties",
                        f"{RES}/roster.properties"]
    assert r.imports == ["classpath:applicationContext.xml"]
    assert ("context", "web-layer", "DEV/config/web/roster-servlet.xml") in rows(r)
    assert len(r.skipped) == 3 and r.errors == []


BACKUP = {
    "backup/conf/web.xml": web_xml("/WEB-INF/old/old-context.xml"),
    "backup/conf/old/old-context.xml": beans('  <bean id="oldBackupBean" class="java.lang.Object"/>\n'),
}


def test_a_loose_backup_web_xml_beside_a_regular_one_is_not_read(tmp_path):
    import shutil
    for name in ("plain", "backup"):
        shutil.copytree(REPO / "fixtures/projects/fw-convert-beans", tmp_path / name)
    write(tmp_path / "backup", BACKUP)
    a, b = run(tmp_path / "plain"), run(tmp_path / "backup")
    assert [(f.path, f.data) for f in a.files] == [(f.path, f.data) for f in b.files]
    assert b.imports == a.imports == ["classpath:applicationContext.xml", "classpath:context-batch.xml"]
    assert b.skipped == [] and b.errors == a.errors
    assert [x for x in rows(b) if x not in rows(a)] == [("context", "not-declared", "backup/conf/old/old-context.xml")]


def test_a_regular_web_xml_in_a_test_source_or_build_folder_does_not_count(tmp_path):
    _company(tmp_path, **{"APP/WEB/src/test/webapp/WEB-INF/web.xml": web_xml("classpath:none.xml"),
                          "APP/WEB/target/app/WEB-INF/web.xml": web_xml("classpath:none.xml")})
    r = run(tmp_path)
    assert r.imports == ["classpath:applicationContext.xml"] and len(r.skipped) == 5


def test_the_decision_is_one_function(tmp_path):
    from sbmig.fwconvert.ctxcarry import reads_loose_web_xmls
    write(tmp_path, {"WEB-INF/web.xml": web_xml(), "stub/WEB-INF/web.xml": STUB,
                     "a/src/test/x/WEB-INF/web.xml": web_xml(), "target/x/WEB-INF/web.xml": web_xml()})
    def at(rel):
        return tmp_path / rel
    assert reads_loose_web_xmls([], at) is True
    assert reads_loose_web_xmls(["DEV/config/web.xml"], at) is True
    assert reads_loose_web_xmls(["a/src/test/x/WEB-INF/web.xml", "target/x/WEB-INF/web.xml"], at) is True
    assert reads_loose_web_xmls(["stub/WEB-INF/web.xml"], at) is True
    assert reads_loose_web_xmls(["WEB-INF/web.xml"], at) is False
    # a regular path that is not there is unknown and counts
    assert reads_loose_web_xmls(["APP/WEB/src/main/webapp/WEB-INF/web.xml"], at) is False


STUB = ('<?xml version="1.0" encoding="UTF-8"?>\n<web-app xmlns="http://java.sun.com/xml/ns/javaee" version="3.0">\n'
        "  <display-name>billing</display-name>\n"
        "  <welcome-file-list><welcome-file>index.html</welcome-file></welcome-file-list>\n"
        "  <session-config><session-timeout>30</session-timeout></session-config>\n"
        "  <error-page><error-code>404</error-code><location>/404.jsp</location></error-page>\n"
        "</web-app>\n")
REGULAR = "APP/WEB/src/main/webapp/WEB-INF/web.xml"


def _regular_with(child: str) -> str:
    return ('<?xml version="1.0"?>\n<web-app>\n  <display-name>x</display-name>\n' + child + "\n</web-app>\n")


@pytest.mark.parametrize("child", [
    "<filter><filter-name>f</filter-name><filter-class>com.example.F</filter-class></filter>",
    "<listener><listener-class>com.example.L</listener-class></listener>",
    "<context-param><param-name>p</param-name><param-value>v</param-value></context-param>",
    "<servlet><servlet-name>s</servlet-name><servlet-class>com.example.S</servlet-class></servlet>",
])
def test_a_regular_file_with_one_declaration_counts(tmp_path, child):
    _company(tmp_path, **{REGULAR: _regular_with(child)})
    r = run(tmp_path)
    assert r.skipped == [] and paths(r) == []
    assert ("context", "not-declared", f"{CONFIG}/applicationContext.xml") in rows(r)


def test_a_stub_regular_file_does_not_count(tmp_path):
    _company(tmp_path, **{REGULAR: STUB})
    r = run(tmp_path)
    assert r.imports == ["classpath:applicationContext.xml"] and len(r.skipped) == 5


@pytest.mark.parametrize("body", [
    "<?xml version='1.0'?>\n<web-app><servlet>\n",                           # broken XML
    "<?xml version='1.0'?>\n<web-app>" + "<!-- pad -->" * 100_000 + "</web-app>",   # over the size cap
    "<?xml version='1.0'?>\n<project><display-name>x</display-name></project>\n",   # another root
])
def test_an_unknown_regular_file_counts(tmp_path, body):
    _company(tmp_path, **{REGULAR: body})
    r = run(tmp_path)
    assert r.skipped == [] and paths(r) == []


def test_a_link_as_regular_file_counts(tmp_path):
    _company(tmp_path)
    (tmp_path / REGULAR).parent.mkdir(parents=True)
    os.symlink(tmp_path / LOOSE_WEB, tmp_path / REGULAR)
    r = run(tmp_path)
    assert r.skipped == [] and paths(r) == []


def test_a_stub_and_a_regular_file_with_a_servlet_count(tmp_path):
    _company(tmp_path, **{REGULAR: STUB, "APP/ADMIN/src/main/webapp/WEB-INF/web.xml": _regular_with(
        "<servlet><servlet-name>s</servlet-name><servlet-class>com.example.S</servlet-class></servlet>")})
    r = run(tmp_path)
    assert r.skipped == [] and paths(r) == []


def test_a_hostile_regular_file_costs_bounded_time_in_the_decision(tmp_path):
    from sbmig.fwconvert.ctxcarry import reads_loose_web_xmls
    laughs = ('<?xml version="1.0"?>\n<!DOCTYPE web-app [\n <!ENTITY a "aaaaaaaaaa">\n'
              + "".join(f' <!ENTITY {chr(98 + i)} "' + f"&{chr(97 + i)};" * 10 + '">\n' for i in range(9))
              + "]>\n<web-app><display-name>&j;</display-name></web-app>\n")
    nested = "<web-app>" + "<x>" * 300_000 + "</x>" * 300_000 + "</web-app>"
    under = "<web-app>" + "<x>" * 60_000 + "</x>" * 60_000 + "</web-app>"
    write(tmp_path, {"l/WEB-INF/web.xml": laughs, "n/WEB-INF/web.xml": nested, "u/WEB-INF/web.xml": under})
    t0 = time.monotonic()
    for rel in ("l/WEB-INF/web.xml", "n/WEB-INF/web.xml", "u/WEB-INF/web.xml"):
        reads_loose_web_xmls([rel], lambda r: tmp_path / r)
    assert time.monotonic() - t0 < 10
    # the entity block is never expanded; the parser refuses the undefined reference, so the file is unknown and counts
    assert reads_loose_web_xmls(["l/WEB-INF/web.xml"], lambda r: tmp_path / r) is False


def test_many_files_and_many_unresolved_locations_stay_linear(tmp_path):
    files: dict[str, str] = {}
    for i in range(400):
        for j in range(25):
            files[f"DEV/d{i}/s{j}/same.xml"] = "<x/>"
    imports = "".join(f'  <import resource="classpath:n{k}/s{k % 25}/same.xml"/>\n' for k in range(4000))
    files[LOOSE_WEB] = web_xml("classpath:root/applicationContext.xml")
    files[f"{CONFIG}/root/applicationContext.xml"] = beans(imports + '  <bean id="s" class="java.lang.Object"/>\n')
    write(tmp_path, files)
    got = _child(tmp_path, """
import json, sys, time
from pathlib import Path
from tests.fwconvert.ctxcarry_helpers import run
root = Path(sys.argv[1])
t0 = time.monotonic()
r = run(root, db_files=[])
print(json.dumps({"carry_seconds": time.monotonic() - t0, "skipped": len(r.skipped),
                  "unresolved": sum(1 for x in r.rows if x.why == "unresolved"), "files": len(r.files)}))
""")
    assert got["skipped"] == 1 and got["unresolved"] == 4000 and got["files"] == 1
    assert got["carry_seconds"] < 20, got


def test_the_heads_read_for_web_xml_outside_web_inf_are_bounded(tmp_path, monkeypatch):
    from sbmig.fwconvert import ctxcarry
    write(tmp_path, {f"DEV/c{i:04d}/web.xml": "<?xml version='1.0'?>\n<project/>\n"
                     for i in range(ctxcarry.MAX_LOOSE_SNIFFED + 50)})
    reads: list[str] = []
    real = ctxcarry._read_capped

    def counted(path, limit, head=False):
        reads.append(Path(path).name)
        return real(path, limit, head)

    monkeypatch.setattr(ctxcarry, "_read_capped", counted)
    errors: list[str] = []
    tree = ctxcarry._Tree(tmp_path, ctxcarry._Rules(ctxcarry.load_context_rules()), errors)
    assert tree.loose_web_xmls == []
    assert reads.count("web.xml") == ctxcarry.MAX_LOOSE_SNIFFED
    assert errors == [f"more than {ctxcarry.MAX_LOOSE_SNIFFED} files named web.xml lie outside WEB-INF; only the first "
                      f"{ctxcarry.MAX_LOOSE_SNIFFED} were looked at"]


def test_beside_a_regular_web_xml_no_loose_file_is_sniffed(tmp_path, monkeypatch):
    from sbmig.fwconvert import ctxcarry
    write(tmp_path, {"src/main/webapp/WEB-INF/web.xml": web_xml(), **BACKUP})
    reads: list[str] = []
    real = ctxcarry._read_capped
    monkeypatch.setattr(ctxcarry, "_read_capped", lambda p, n, head=False: reads.append(str(p)) or real(p, n, head))
    errors: list[str] = []
    tree = ctxcarry._Tree(tmp_path, ctxcarry._Rules(ctxcarry.load_context_rules()), errors)
    assert tree.web_xmls == ["src/main/webapp/WEB-INF/web.xml"] and tree.loose_web_xmls == []
    assert reads == [] and errors == []


# ---- the second condition: the earlier rules find no root context -------------------------------------------


def _left_files(tree: Path, scratch: Path) -> list[str]:
    from sbmig.core.workspace import Workspace
    from sbmig.fwconvert import webxml_left
    ws = Workspace.from_input(tree, scratch, run_id="t-agree")
    return webxml_left.collect(ws).files


def _agree(tree: Path, scratch: Path, loose: str, carried: bool) -> None:
    """The carry and webxml_left take the same decision about the loose file."""
    from sbmig.fwconvert import ctxcarry
    t = ctxcarry._Tree(tree, ctxcarry._Rules(ctxcarry.load_context_rules()), [])
    assert (loose in t.loose_web_xmls) is carried
    assert ctxcarry.loose_web_xmls_allowed(tree) is carried
    assert (loose in _left_files(tree, scratch)) is carried


def test_a_stub_beside_a_conventional_root_keeps_the_earlier_result(tmp_path, monkeypatch):
    import shutil
    from sbmig.fwconvert import ctxcarry
    stub = '<?xml version="1.0"?>\n<web-app><display-name>shop</display-name></web-app>\n'
    for name in ("plain", "backup"):
        shutil.copytree(REPO / "fixtures/projects/fw-convert-beans", tmp_path / name)
        write(tmp_path / name, {"WebContent/WEB-INF/web.xml": stub})
    write(tmp_path / "backup", BACKUP)
    # the loose search is never started (the earlier code also sniffed backup/conf/web.xml as a possible bean file
    # among the undeclared files; that read is unchanged)
    calls: list[str] = []
    real = ctxcarry._Tree._loose_web_xmls
    monkeypatch.setattr(ctxcarry._Tree, "_loose_web_xmls", lambda self, e: calls.append("x") or real(self, e))
    a, b = run(tmp_path / "plain"), run(tmp_path / "backup")
    assert calls == []
    assert [(f.path, f.data) for f in a.files] == [(f.path, f.data) for f in b.files]
    assert b.imports == a.imports == ["classpath:applicationContext.xml"]
    assert b.skipped == a.skipped == [] and b.errors == a.errors
    assert sorted(x for x in rows(b) if x not in rows(a)) == [("context", "not-declared", "backup/conf/old/old-context.xml")]
    assert len(rows(b)) == len(rows(a)) + 1
    monkeypatch.undo()
    _agree(tmp_path / "backup", tmp_path / "ws", "backup/conf/web.xml", False)


def test_a_stub_and_no_conventional_root_reads_the_loose_file_in_both_modules(tmp_path):
    _company(tmp_path / "tree", **{REGULAR: STUB})
    r = run(tmp_path / "tree")
    assert r.imports == ["classpath:applicationContext.xml"] and len(r.skipped) == 5
    _agree(tmp_path / "tree", tmp_path / "ws", LOOSE_WEB, True)


def test_the_fixture_company_outside_sources_agrees_in_both_modules(tmp_path):
    _agree(REPO / "fixtures/projects/company-outside-sources", tmp_path / "ws", LOOSE_WEB, True)


def test_a_conventional_root_in_a_jar_module_keeps_the_loose_file_unread(tmp_path):
    # the earlier fallback takes an applicationContext.xml at any classpath root, also a jar module's
    _company(tmp_path / "tree", **{REGULAR: STUB, "APP/CORE/src/main/resources/applicationContext.xml": beans(
        '  <bean id="core" class="java.lang.Object"/>\n')})
    r = run(tmp_path / "tree")
    assert r.imports == ["classpath:applicationContext.xml"]
    assert r.sources[f"{RES}/applicationContext.xml"] == "APP/CORE/src/main/resources/applicationContext.xml"
    assert r.skipped == []
    assert ("context", "not-declared", f"{CONFIG}/applicationContext.xml") in rows(r)
    _agree(tmp_path / "tree", tmp_path / "ws", LOOSE_WEB, False)


def test_no_regular_web_xml_and_a_conventional_root_keeps_the_loose_file_unread(tmp_path):
    _company(tmp_path / "tree", **{"src/main/resources/applicationContext.xml": beans(
        '  <bean id="main" class="java.lang.Object"/>\n')})
    r = run(tmp_path / "tree")
    assert r.sources[f"{RES}/applicationContext.xml"] == "src/main/resources/applicationContext.xml"
    assert r.skipped == []
    _agree(tmp_path / "tree", tmp_path / "ws", LOOSE_WEB, False)


# ---- among the loose files a backup loses ---------------------------------------------------------------------


def _both(tree: Path, scratch: Path, words=None, in_place: bool = False):
    """The carry's result and webxml_left's files on the same tree with the same words."""
    from sbmig.core.workspace import Workspace
    from sbmig.fwconvert import webxml_left
    from sbmig.fwconvert.ctxcarry import carry_context
    from tests.fwconvert.ctxcarry_helpers import FW, own_carry
    from sbmig.fwconvert.datasource import scan_datasource
    from tests.fwconvert.ctxcarry_helpers import RULES, BOOT
    files = sorted(p.relative_to(tree).as_posix() for p in tree.rglob("*") if p.is_file()
                   and p.suffix in (".xml", ".properties") and "WEB-INF/web.xml" not in p.as_posix())
    r = carry_context(tree, own_carry(), FW, scan_datasource(tree, files, RULES), boot_module=BOOT,
                      backup_words=words)
    # a tree holding a named pipe cannot be copied: the workspace then reads it where it lies
    ws = Workspace(tree, scratch, "t-backup") if in_place else Workspace.from_input(tree, scratch, run_id="t-backup")
    return r, webxml_left.collect(ws, backup_words=words).files


def _backup_line(file: str) -> str:
    from sbmig.fwconvert.ctxcarry import BACKUP_WEB_XML_LINE
    return BACKUP_WEB_XML_LINE.format(file=file)


def test_a_backup_copy_of_the_loose_web_xml_is_not_read(tmp_path):
    import shutil
    real = (REPO / "fixtures/projects/fw-convert-outside/DEV/config/web/web.xml").read_text(encoding="utf-8")
    copy = real.replace("classpath:applicationContext.xml", "classpath:old-ctx.xml")
    assert copy != real
    old = {"DEV/old/old-ctx.xml": beans('  <bean id="oldBean" class="java.lang.Object"/>\n')}
    for name in ("plain", "copied"):
        shutil.copytree(REPO / "fixtures/projects/fw-convert-outside", tmp_path / name)
        write(tmp_path / name, old)
    write(tmp_path / "copied", {"DEV/config_old/web/web.xml": copy})
    a, left_a = _both(tmp_path / "plain", tmp_path / "ws-a")
    b, left_b = _both(tmp_path / "copied", tmp_path / "ws-b")
    assert [(f.path, f.data) for f in a.files] == [(f.path, f.data) for f in b.files]
    assert b.imports == a.imports == ["classpath:applicationContext.xml"]
    assert rows(b) == rows(a) and b.errors == a.errors
    assert b.skipped == [_backup_line("DEV/config_old/web/web.xml")] + a.skipped
    assert left_b == left_a == ["DEV/config/web/web.xml"]


def test_every_loose_file_backup_like_is_read_as_before(tmp_path):
    _company(tmp_path / "tree")
    (tmp_path / "tree/DEV/config/web").rename(tmp_path / "tree/DEV/config/web_old")
    r, left = _both(tmp_path / "tree", tmp_path / "ws")
    assert r.imports == ["classpath:applicationContext.xml"]
    assert not [x for x in r.skipped if "backup-like" in x]
    assert left == ["DEV/config/web_old/web.xml"]


def test_the_words_come_from_backup_words_in_both_modules(tmp_path):
    _company(tmp_path / "tree", **{"DEV/config_legacy/web/web.xml": web_xml("classpath:legacy.xml"),
                                   "DEV/legacy/legacy.xml": beans('  <bean id="l" class="java.lang.Object"/>\n')})
    r, left = _both(tmp_path / "tree", tmp_path / "ws1", words=["legacy"])
    assert r.imports == ["classpath:applicationContext.xml"]
    assert r.skipped[0] == _backup_line("DEV/config_legacy/web/web.xml")
    assert left == [LOOSE_WEB]
    # with the built-in words "legacy" is no backup word: both are read, as before the rule
    r2, left2 = _both(tmp_path / "tree", tmp_path / "ws2")
    assert sorted(r2.imports) == ["classpath:applicationContext.xml", "classpath:legacy.xml"]
    assert sorted(left2) == sorted(["DEV/config_legacy/web/web.xml", LOOSE_WEB])


@pytest.mark.parametrize("folder", ["DEV/config2/web", "DEV/golden/web"])
def test_a_folder_that_is_no_backup_is_read_as_before(tmp_path, folder):
    _company(tmp_path / "tree", **{f"{folder}/web.xml": web_xml("classpath:second.xml"),
                                   "DEV/second/second.xml": beans('  <bean id="s2" class="java.lang.Object"/>\n')})
    r, left = _both(tmp_path / "tree", tmp_path / "ws")
    assert sorted(r.imports) == ["classpath:applicationContext.xml", "classpath:second.xml"]
    assert not [x for x in r.skipped if "backup-like" in x]
    assert sorted(left) == sorted([f"{folder}/web.xml", LOOSE_WEB])


def test_sixty_backup_copies_before_the_real_file_do_not_push_it_out(tmp_path):
    copies = {f"DEV/a{i:02d}_old/web.xml": web_xml("classpath:none.xml") for i in range(60)}
    _company(tmp_path / "tree", **copies)
    r, left = _both(tmp_path / "tree", tmp_path / "ws")
    assert r.imports == ["classpath:applicationContext.xml"]
    assert r.errors == []
    assert len([x for x in r.skipped if "backup-like" in x]) == 60
    assert left == [LOOSE_WEB]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_links_fifos_and_unreadable_heads_among_backup_copies_raise_nothing(tmp_path):
    _company(tmp_path / "tree")
    t = tmp_path / "tree"
    (t / "DEV/bak_1").mkdir(parents=True)
    os.symlink(t / LOOSE_WEB, t / "DEV/bak_1/web.xml")
    (t / "DEV/bak_2").mkdir()
    os.mkfifo(t / "DEV/bak_2/web.xml")
    write(t, {"DEV/bak_3/web.xml": web_xml("classpath:none.xml")})
    (t / "DEV/bak_3/web.xml").chmod(0)
    try:
        r, left = _both(t, tmp_path / "ws", in_place=True)
    finally:
        (t / "DEV/bak_3/web.xml").chmod(0o644)
    assert r.imports == ["classpath:applicationContext.xml"]
    assert any(e.startswith("DEV/bak_3/web.xml: could not be read") for e in r.errors)
    # heads that cannot be read have no known root: they are no candidates and stay unreadable rows, as before
    assert left == [LOOSE_WEB, "DEV/bak_1/web.xml", "DEV/bak_2/web.xml", "DEV/bak_3/web.xml"]


# ---- a backup loses only to a file that declares something ------------------------------------------------------

OUTSIDE = REPO / "fixtures/projects/fw-convert-outside"
STUB_LOOSE = ('<web-app><display-name>roster</display-name>'
              "<welcome-file-list><welcome-file>index.jsp</welcome-file></welcome-file-list></web-app>\n")


def _outside_copy(tmp_path: Path, name: str) -> Path:
    import shutil
    d = tmp_path / name
    shutil.copytree(OUTSIDE, d, ignore=shutil.ignore_patterns("replay", "expected.json", "sbmig.e2e.yml", "README.md"))
    return d


def test_the_real_file_in_a_backup_like_folder_beside_a_loose_stub_is_read(tmp_path):
    d = _outside_copy(tmp_path, "n1f")
    (d / "DEV/config/web").rename(d / "DEV/config/web_orig")
    write(d, {"APP/WEB/src/main/web.xml": STUB_LOOSE})
    r, left = _both(d, tmp_path / "ws")
    assert r.imports == ["classpath:applicationContext.xml"]
    assert not [x for x in r.skipped if "backup-like" in x]
    assert left == ["APP/WEB/src/main/web.xml", "DEV/config/web_orig/web.xml"]
    # the rows are those of both files, as without the rule
    from sbmig.core.workspace import Workspace
    from sbmig.fwconvert import webxml_left
    rows_left = webxml_left.collect(Workspace.from_input(d, tmp_path / "ws2", run_id="t-n1f")).rows
    assert {x["file"] for x in rows_left} == set(left)


def test_a_real_file_beside_a_backup_copy_drops_the_copy(tmp_path):
    d = _outside_copy(tmp_path, "n1a")
    real = (d / "DEV/config/web/web.xml").read_text(encoding="utf-8")
    write(d, {"DEV/config_old/web/web.xml": real.replace("classpath:applicationContext.xml", "classpath:old.xml")})
    r, left = _both(d, tmp_path / "ws")
    assert r.imports == ["classpath:applicationContext.xml"]
    assert r.skipped[0] == _backup_line("DEV/config_old/web/web.xml")
    assert left == ["DEV/config/web/web.xml"]


def test_a_non_backup_file_with_only_a_filter_beats_a_backup_that_names_the_context(tmp_path):
    # the recorded limit: declaring anything is enough, the backup's context is not read
    write(tmp_path / "tree", {
        "DEV/config/web.xml": web_xml(None, listener=False, extra=(
            "  <filter><filter-name>f</filter-name><filter-class>com.example.F</filter-class></filter>\n")),
        "DEV/config_old/web.xml": web_xml("classpath:applicationContext.xml"),
        "DEV/old/applicationContext.xml": beans('  <bean id="o" class="java.lang.Object"/>\n')})
    r, left = _both(tmp_path / "tree", tmp_path / "ws")
    assert r.imports == [] and paths(r) == []
    assert r.skipped == [_backup_line("DEV/config_old/web.xml")]
    assert left == ["DEV/config/web.xml"]


@pytest.mark.parametrize("kind", ["unparseable", "link", "too-large"])
def test_an_unknown_non_backup_file_beside_a_backup_keeps_every_file(tmp_path, kind):
    t = tmp_path / "tree"
    write(t, {"DEV/config_old/web.xml": web_xml("classpath:applicationContext.xml"),
              "DEV/old/applicationContext.xml": beans('  <bean id="o" class="java.lang.Object"/>\n'),
              "elsewhere.txt": web_xml("classpath:applicationContext.xml")})
    other = t / "DEV/config/web.xml"
    other.parent.mkdir(parents=True)
    if kind == "unparseable":
        other.write_text("<?xml version='1.0'?>\n<web-app><filter>\n", encoding="utf-8")
    elif kind == "too-large":
        other.write_text("<?xml version='1.0'?>\n<web-app>" + "<!-- pad -->" * 120_000 + "</web-app>\n",
                         encoding="utf-8")
    else:
        os.symlink(t / "elsewhere.txt", other)
    r, left = _both(t, tmp_path / "ws", in_place=(kind == "link"))
    # nothing can be said about the other file: the backup-like one is read as without the rule
    assert not [x for x in r.skipped if "backup-like" in x]
    assert "DEV/config_old/web.xml" in left
    assert r.imports == ["classpath:applicationContext.xml"]
    if kind == "link":
        # the carry's walk never lists a link; webxml_left names it as unreadable, as before
        assert "DEV/config/web.xml" in left


def test_two_hundred_ten_backup_folders_before_the_real_file_do_not_hide_it(tmp_path):
    copies = {f"DEV/aa{i:03d}_backup/web.xml": web_xml("classpath:none.xml") for i in range(210)}
    _company(tmp_path / "tree", **copies)
    r, left = _both(tmp_path / "tree", tmp_path / "ws")
    assert r.imports == ["classpath:applicationContext.xml"]
    assert left == [LOOSE_WEB]
    # the real file is looked at first; 199 copies fill the rest of the 200 and are dropped, 11 are never looked at
    assert len([x for x in r.skipped if "backup-like" in x]) == 199
    assert r.errors == ["more than 200 files named web.xml lie outside WEB-INF; only the first 200 were looked at"]
