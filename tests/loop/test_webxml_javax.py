"""A web.xml registration that compiles but cannot run (a listener / `OncePerRequestFilter` subclass of a library built
on `javax.servlet`): found after the final build passed, swapped to a verified Jakarta build without an LLM call, else
commented out; the last build is always one of the delivered tree (`sbmig.loop.webxml_javax`, docs/INTERFACES.md
"v2.1z-ff"). The REAL orchestrator and fix loop, a fake Maven and small hand-made class files."""
from __future__ import annotations

import struct
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.build.class_provider import MAX_SUPERTYPES, class_shape, javax_servlet_class
from sbmig.core.interfaces import RestructureResult
from sbmig.core.workspace import Workspace
from sbmig.loop.fixloop import SBMIG_JAKARTA_SOURCE
from sbmig.loop.webxml_disabled import (
    FLAG,
    cannot_run_line,
    check_registrations,
    commented_out,
    creation_line,
    markers,
)
from sbmig.report.i18n import tr_line

from .fakes import (
    FakeBuildRunner,
    FakeFixer,
    FakeRestructurer,
    bad_build,
    compile_error,
    journal_events,
    ok_build,
)
from .test_line_class_library import NS
from .test_orchestrator import make_orch
from .test_registration_javax_case import ExLookup, dep

REG = "src/main/java/com/example/app/WebXmlRegistrations.java"
CLS = "com.example.sys.web.ExListener"
OWN = "com.example.app.OwnListener"
JAVAX, JAKARTA = "javax/servlet/ServletContextListener", "jakarta/servlet/ServletContextListener"
ROW = {"kind": "listener", "name": CLS, "cls": CLS, "bean": "exListener", "new": CLS}
OWN_ROW = {"kind": "listener", "name": OWN, "cls": OWN, "bean": "ownListener", "new": OWN}
BEAN = """    /** web.xml listener {@code %s}. */
    @Bean
    public ServletListenerRegistrationBean<java.util.EventListener> %s() {
        return new ServletListenerRegistrationBean<>(new %s());
    }
"""
HEAD = """package com.example.app;

import org.springframework.boot.web.servlet.ServletListenerRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration(proxyBeanMethods = false)
public class WebXmlRegistrations {

"""
SOURCE = HEAD + BEAN % (OWN, "ownListener", OWN) + "\n" + BEAN % (CLS, "exListener", CLS) + "}\n"


def class_bytes(name: str, sup: str = "java/lang/Object", ifaces: tuple[str, ...] = (), methods: tuple[str, ...] = (),
                fields: tuple[str, ...] = (), strings: tuple[str, ...] = ()) -> bytes:
    """A class file with these supertypes, method / field descriptors and extra strings (constant pool only)."""
    pool: list[bytes] = []

    def utf(s: str) -> int:
        pool.append(b"\x01" + struct.pack(">H", len(s.encode())) + s.encode())
        return len(pool)

    def cls(s: str) -> int:
        i = utf(s)
        pool.append(b"\x07" + struct.pack(">H", i))
        return len(pool)
    this, parent, its = cls(name), cls(sup), [cls(i) for i in ifaces]
    n = utf("m")
    ms, fs = [utf(d) for d in methods], [utf(d) for d in fields]
    for s in strings:
        utf(s)

    def rows(ds: list[int]) -> bytes:
        return struct.pack(">H", len(ds)) + b"".join(struct.pack(">HHHH", 1, n, d, 0) for d in ds)
    return (b"\xca\xfe\xba\xbe" + struct.pack(">HHH", 0, 52, len(pool) + 1) + b"".join(pool)
            + struct.pack(">HHHH", 1, this, parent, len(its)) + b"".join(struct.pack(">H", i) for i in its)
            + rows(fs) + rows(ms) + struct.pack(">H", 0))


def jar(path: Path, **classes: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in classes.items():
            zf.writestr(name.replace("__", "/") + ".class", data)
    return path


F = "com/example/sys/web/F"
OLD_D, NEW_D = "(Ljavax/servlet/ServletRequest;)V", "(Ljakarta/servlet/ServletRequest;)V"


@pytest.mark.parametrize(("data", "want"), [
    (class_bytes(F, ifaces=("javax/servlet/Filter",)), True),
    (class_bytes(F, sup="javax/servlet/http/HttpServlet"), True),
    (class_bytes(F, sup="org/springframework/web/filter/OncePerRequestFilter", methods=("()V", OLD_D)), True),
    (class_bytes(F, sup="org/x/Base", fields=("Ljavax/servlet/FilterConfig;",)), True),
    (class_bytes(F, sup="org/springframework/web/filter/CharacterEncodingFilter", methods=("()V",)), False),
    # a mention that is no type of the class: a string constant, an annotation
    (class_bytes(F, ifaces=("jakarta/servlet/Filter",), strings=("javax/servlet/Filter", "Ljavax/servlet/F;")), False),
    (class_bytes(F, strings=("javax/servlet/Filter", OLD_D)), False),
    # a library that serves both sides runs
    (class_bytes(F, ifaces=("jakarta/servlet/Filter",), methods=(OLD_D,)), False),
    (class_bytes(F, sup="org/x/Base", methods=(OLD_D, NEW_D)), False),
    (class_bytes(F)[:-20], None), (b"no class", None)])
def test_only_supertypes_and_descriptors_are_evidence(tmp_path, data, want):
    assert javax_servlet_class(jar(tmp_path / "a.jar", **{F: data}), F.replace("/", ".")) is want


def test_a_supertype_of_the_same_jar_counts_and_the_reader_is_bounded(tmp_path):
    base = class_bytes("com/x/Base", ifaces=("javax/servlet/Filter",))
    thin = class_bytes(F, sup="com/x/Base")
    assert javax_servlet_class(jar(tmp_path / "a.jar", **{F: thin, "com/x/Base": base}), F.replace("/", ".")) is True
    assert javax_servlet_class(jar(tmp_path / "b.jar", **{F: thin}), F.replace("/", ".")) is False
    assert javax_servlet_class(jar(tmp_path / "c.jar", **{"com/x/Base": base}), F.replace("/", ".")) is None
    (tmp_path / "d.jar").write_bytes(b"PK broken")
    assert javax_servlet_class(tmp_path / "d.jar", F.replace("/", ".")) is None
    loop = {F: class_bytes(F, sup="com/x/C0")} | {f"com/x/C{i}": class_bytes(f"com/x/C{i}", sup=f"com/x/C{i + 1}")
                                                  for i in range(3 * MAX_SUPERTYPES)}
    assert javax_servlet_class(jar(tmp_path / "e.jar", **loop), F.replace("/", ".")) is False
    assert class_shape(b"\xca\xfe\xba\xbe" + b"\xff" * 40) is None


# ------------------------------------------------------------------ the text of the generated class
@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_one_bean_is_commented_out_and_every_other_byte_stays(eol):
    text = SOURCE.replace("\n", eol)
    out = commented_out(text, ROW, "no jakarta build of com.example.sys:ex-filter found")
    before, after = text.split(eol), out.split(eol)
    assert len(after) == len(before) + 1 and [x for x in after if x not in before] == [
        f"    // MIGRATION-TODO web.xml listener {CLS} ({CLS}): no jakarta build of com.example.sys:ex-filter found",
        "    // @Bean", "    // public ServletListenerRegistrationBean<java.util.EventListener> exListener() {",
        f"    //     return new ServletListenerRegistrationBean<>(new {CLS}());", "    // }"]
    [f] = check_registrations(out, [OWN_ROW, ROW])
    assert (f.cls, f.state, f.marker.library) == (CLS, "missing", "com.example.sys:ex-filter")
    assert creation_line(text, ROW) == before.index(f"        return new ServletListenerRegistrationBean<>(new {CLS}());") + 1


def test_a_bean_that_cannot_be_taken_out_alone_is_left():
    assert commented_out(SOURCE, {**ROW, "bean": "other"}, "x") is None and creation_line(SOURCE, {**ROW, "bean": "o"}) == 0
    shared = "class A {\n  int f; @Bean\n  X exListener() { return new com.example.sys.web.ExListener(); }\n}\n"
    assert commented_out(shared, ROW, "x") is None
    [m] = markers(commented_out(SOURCE, {**ROW, "name": "my (odd): na\\u000ame"}, "why"))
    assert m.cls == CLS


@pytest.mark.parametrize("lib", ["com.example.sys:ex-filter:1.0", ""])
def test_the_line_of_a_registration_that_stays_reads_in_korean(lib):
    line = cannot_run_line("listener", CLS, CLS, lib)
    ko = tr_line("ko", line)
    assert ko != line and CLS in ko and (lib in ko) and "실행되지 않습니다" in ko


# ------------------------------------------------------------------ whole runs
class Restructurer(FakeRestructurer):
    def __init__(self, rows):
        super().__init__()
        self.rows = rows

    def apply(self, ws, profile, cfg, *, mode, params=None):
        ws.write(REG, SOURCE)
        return RestructureResult(ok=True, changed_files=[REG], generated_files=[REG], web_xml_file=REG,
                                 web_xml_registrations=list(self.rows))


class RepoLookup(ExLookup):
    """The same repository, also serving the jars (the swap looks for the class in the candidate's jar)."""

    def __init__(self, jakarta: bool, repo: Path):
        super().__init__(jakarta)
        self.repo = repo

    def jar_bytes(self, g, a, v, classifier=None, *, max_bytes=0):
        p = self.repo / g.replace(".", "/") / a / v / f"{a}-{v}.jar"
        return p.read_bytes() if v in self.vers and p.is_file() else None


class Locator:
    """The module classpath of the pom as it is now; every request is counted."""

    def __init__(self, repo: Path):
        self.repo, self.asked = repo, 0

    def module_classpath(self, ws, cfg, module=None):
        self.asked += 1
        v = "1.1" if "<version>1.1</version>" in ws.read("pom.xml") else "1.0"
        return [self.repo / f"com/example/sys/ex-filter/{v}/ex-filter-{v}.jar"]


def whole(cfg, tmp_path, *, rows=(OWN_ROW, ROW), jakarta=True, build=None, new=JAKARTA, old=JAVAX, loop_on=True,
          stop=False):
    repo = tmp_path / "m2"
    for v, iface in (("1.0", old), ("1.1", new)):
        jar(repo / f"com/example/sys/ex-filter/{v}/ex-filter-{v}.jar",
            **{CLS.replace(".", "/"): class_bytes(CLS.replace(".", "/"), ifaces=(iface,))})
    src = tmp_path / "src/demo"
    for name, text in {
            "pom.xml": f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example.app</groupId><artifactId>demo"
                       f"</artifactId><version>1</version><dependencies>{dep('com.example.sys', 'ex-filter', '1.0')}"
                       "</dependencies></project>\n",
            "src/main/java/com/example/app/OwnListener.java": "package com.example.app;\nclass OwnListener { }\n"}.items():
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_text(text, encoding="utf-8")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-run")
    c = cfg.model_copy(deep=True)
    c.build.local_repo = str(repo)
    c.layout.final_version_tidy = "off"
    if not loop_on:
        c.loop.phases["verify"].enabled = False
    trees: list[tuple[str, str, str]] = []             # (label, pom, generated class) of every build

    def fn(w, call):
        text = w.read(REG) if w.abs(REG).is_file() else ""
        trees.append((call["label"], w.read("pom.xml"), text))
        return (build(w, call) if build else None) or ok_build()
    fixer, locator = FakeFixer(), Locator(repo)
    orch = make_orch(c, ws, build=FakeBuildRunner(ws, fn=fn), fixer=fixer, restructurer=Restructurer(rows), locator=locator)
    if stop:
        orch._tidy_stop_reason = lambda: "stopped"
    import sbmig.loop.orchestrator as om
    real = om.BuildFixLoop

    class Loop(real):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self._repo_lookup = RepoLookup(jakarta, repo)
    om.BuildFixLoop = Loop
    try:
        report = orch.run()
    finally:
        om.BuildFixLoop = real
    return SimpleNamespace(ws=ws, report=report, fixer=fixer, locator=locator, trees=trees, orch=orch,
                           events=journal_events(ws), out=ws.read(REG))


def delivered(r) -> bool:
    """The last build saw the delivered pom and generated class, and its result is the run's final build."""
    _label, pom, text = r.trees[-1]
    return pom == r.ws.read("pom.xml") and text == r.out and r.report.final_build is r.orch._verify_results[-1]


def lines(r) -> list[str]:
    return [x for x in r.report.manual_followups if CLS in x]


def test_a_listener_that_compiles_is_swapped_without_a_model_call(cfg, tmp_path):
    r = whole(cfg, tmp_path)
    assert r.report.success and r.fixer.script_calls == [] and "<version>1.1</version>" in r.ws.read("pom.xml")
    assert r.out == SOURCE and [t[0] for t in r.trees] == ["verify", "webxml1"] and delivered(r)
    [a] = [a for p in r.report.phases for a in p.attempts]
    assert (a.source, a.outcome, a.cluster_resolved) == (SBMIG_JAKARTA_SOURCE, "build_ok", True)
    assert [e["key"] for e in r.events if e["event"] == "library_mapped"] == ["com.example.sys:ex-filter"]
    assert FLAG not in r.report.flags
    [line] = lines(r)
    assert "`com.example.sys:ex-filter:1.0` → `com.example.sys:ex-filter:1.1`" in line


def test_without_a_jakarta_build_the_registration_is_taken_out(cfg, tmp_path):
    r = whole(cfg, tmp_path, jakarta=False)
    assert r.report.success and r.fixer.script_calls == [] and "<version>1.0</version>" in r.ws.read("pom.xml")
    [m] = markers(r.out)
    assert m.cls == CLS and "no jakarta build of com.example.sys:ex-filter found" in r.out
    assert check_registrations(r.out, [OWN_ROW]) == [] and delivered(r) and len(r.trees) == 2
    assert FLAG in r.report.flags
    [line] = lines(r)
    assert r.report.manual_followups[0] == line and "NOT registered" in line and "`com.example.sys:ex-filter:1.0`: no" in line


@pytest.mark.parametrize("why", ["build", "class"])
def test_a_swap_that_does_not_help_is_reverted_and_the_registration_taken_out(cfg, tmp_path, why):
    def build(ws, call):
        return bad_build(compile_error("pom.xml")) if why == "build" and "<version>1.1<" in ws.read("pom.xml") else None
    r = whole(cfg, tmp_path, build=build, new=JAVAX if why == "class" else JAKARTA)
    assert r.report.success and "<version>1.0</version>" in r.ws.read("pom.xml") and delivered(r)
    [a] = [a for p in r.report.phases for a in p.attempts]
    assert a.outcome == "reverted" and [t[0] for t in r.trees] == ["verify", "webxml1", "webxml2"]
    assert "the swap to com.example.sys:ex-filter:1.1 was reverted" in r.out and FLAG in r.report.flags
    assert [x for x in lines(r) if "NOT registered" in x] == [r.report.manual_followups[0]]
    assert not any("runs on a library whose version" in x for x in lines(r))


def test_a_switched_off_fix_loop_only_takes_the_registration_out(cfg, tmp_path):
    r = whole(cfg, tmp_path, loop_on=False)
    assert "<version>1.0</version>" in r.ws.read("pom.xml") and delivered(r) and len(r.trees) == 2
    assert "sbmig asked no repository for a jakarta build" in r.out and FLAG in r.report.flags
    assert not any(e["event"] in ("jakarta_try", "library_lookup") for e in r.events)
    assert [e["key"] for e in r.events if e["event"] == "library_mapped"] == ["com.example.sys:ex-filter"]
    assert "no Jakarta build was found" not in lines(r)[0] and "obtain a Jakarta build" in lines(r)[0]


def test_when_the_build_needs_the_registration_the_class_is_put_back(cfg, tmp_path):
    def build(ws, call):
        return bad_build(compile_error(REG)) if "MIGRATION-TODO" in ws.read(REG) else None
    r = whole(cfg, tmp_path, jakarta=False, build=build)
    assert r.out == SOURCE and r.report.success and delivered(r) and [t[0] for t in r.trees][-1] == "webxml2"
    assert FLAG in r.report.flags and r.report.manual_followups[0] == cannot_run_line(
        "listener", CLS, CLS, "com.example.sys:ex-filter:1.0")


def test_a_stopped_run_edits_nothing_and_says_so(cfg, tmp_path):
    r = whole(cfg, tmp_path, stop=True)
    assert r.out == SOURCE and [t[0] for t in r.trees] == ["verify"] and r.locator.asked == 0
    assert FLAG in r.report.flags and "cannot run" in r.report.manual_followups[0]


def test_an_error_in_the_middle_goes_back_to_the_tree_that_built(cfg, tmp_path, monkeypatch):
    from sbmig.loop import webxml_javax
    monkeypatch.setattr(webxml_javax._Step, "_take_out", lambda self, rest: (self.ws.write(REG, "broken"), 1 / 0))
    r = whole(cfg, tmp_path, jakarta=False)
    assert r.out == SOURCE and r.report.success and delivered(r)


@pytest.mark.parametrize("case", ["project class only", "jakarta library", "bean already gone"])
def test_what_needs_no_change_gets_none(cfg, tmp_path, case, monkeypatch):
    if case == "bean already gone":
        monkeypatch.setitem(globals(), "SOURCE", HEAD + BEAN % (OWN, "ownListener", OWN) + "}\n")
    r = whole(cfg, tmp_path, rows=(OWN_ROW,) if case == "project class only" else (OWN_ROW, ROW), old=JAKARTA)
    assert [t[0] for t in r.trees] == ["verify"] and r.out == SOURCE
    # the classpath is resolved only for a live registration of a library class
    assert r.locator.asked == (1 if case == "jakarta library" else 0)
    assert any(e["event"] == "webxml_javax" for e in r.events) is (case == "jakarta library")


def test_a_failed_final_build_is_not_this_check(cfg, tmp_path):
    r = whole(cfg, tmp_path, build=lambda ws, call: bad_build(compile_error(REG, msg="other")), loop_on=False)
    assert not r.report.success and not any(e["event"].startswith("webxml_javax") for e in r.events)
