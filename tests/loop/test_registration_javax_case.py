"""A javax library behind a generated web.xml registration whose compiler text never says `javax.`: with
`javax.servlet-api` on the compile classpath javac reports only `cannot infer type arguments for …
FilterRegistrationBean<>`. The case is recognised by the class file of the class on the line, then the repository
search, the zero-LLM swap and the registration facts run as for a `javax.`-worded case; every other case is as before
(docs/INTERFACES.md "v2.1z-ff")."""
from __future__ import annotations

import io
import os
import subprocess
import zipfile
from pathlib import Path

import pytest

from sbmig.build import MavenRunner, class_provider, parse_maven_log
from sbmig.core.models import BlockReason, Phase, RepositoryVersions, ScriptProposal, VersionCandidate
from sbmig.core.workspace import Workspace
from sbmig.loop.fixloop import SBMIG_JAKARTA_SOURCE

from .fakes import FakeFixer, bad_build, journal_events, ok_build
from .test_line_class_library import HDR, NS, CountingLocator, Lookup, make_loop

REG = "src/main/java/com/example/app/WebXmlRegistrations.java"
LIB = "com.example.sys:ex-filter"
CLS = "com.example.sys.web.ExFilter"
FILTER_LINE = ("        FilterRegistrationBean<jakarta.servlet.Filter> bean = new FilterRegistrationBean<>("
               f"new {CLS}());")
LINE = 13
# the exact text of Maven 3.9 / maven-compiler-plugin 3.13.0 / JDK 21
INFER = "cannot infer type arguments for org.springframework.boot.web.servlet.FilterRegistrationBean<>"
BOUNDS = "type argument com.example.sys.web.ExServlet is not within bounds of type-variable T"

SOURCE = """package com.example.app;

import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration(proxyBeanMethods = false)
public class WebXmlRegistrations {

    /** web.xml filter {@code exFilter} (chain position 1). */
    @Bean
    public FilterRegistrationBean<jakarta.servlet.Filter> exFilter() {
@LINE@
        bean.setName("exFilter");
        return bean;
    }
}
"""


def dep(g: str, a: str, v: str, scope: str = "") -> str:
    return (f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId><version>{v}</version>"
            + (f"<scope>{scope}</scope>" if scope else "") + "</dependency>")


def workspace(tmp_path: Path, line: str = FILTER_LINE, *, rel: str = REG, deps: str = "",
              more: dict[str, str] | None = None) -> Workspace:
    src = tmp_path / "src" / "demo"
    files = {rel: SOURCE.replace("@LINE@", line), **(more or {}),
             "pom.xml": f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example.app</groupId>"
                        "<artifactId>demo</artifactId><version>1.0.0</version><properties><maven.compiler.release>21"
                        "</maven.compiler.release></properties><dependencies>"
                        f"{deps}{dep('com.example.sys', 'ex-filter', '1.0')}</dependencies></project>\n"}
    for name, text in files.items():
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_text(text, encoding="utf-8")
    w = Workspace.from_input(src, tmp_path / "out", run_id="t-run")
    w.git_init()
    return w


def install(tmp_path: Path, cfg, cls: str = CLS, data: bytes = b"\xca\xfe..javax/servlet/Filter..") -> Path:
    repo = tmp_path / "m2"
    jar = repo / "com/example/sys/ex-filter/1.0/ex-filter-1.0.jar"
    jar.parent.mkdir(parents=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(cls.replace(".", "/") + ".class", data)
    jar.write_bytes(buf.getvalue())
    cfg.build.local_repo = str(repo)
    return jar


def errors(ws: Workspace, msg: str = INFER, *, rel: str = REG, line: int = LINE):
    return parse_maven_log(f"{HDR}[ERROR] {ws.root}/{rel}:[{line},63] {msg}\n[INFO] BUILD FAILURE\n", ws.root)


def building(msg: str = INFER, *, rel: str = REG, fixed: str = "<version>1.1</version>"):
    def fn(ws, call):
        return ok_build() if fixed in ws.read("pom.xml") else bad_build(*errors(ws, msg, rel=rel))
    return fn


class ExLookup(Lookup):
    """The repository holds ex-filter 1.0 (javax) and, when `jakarta`, 1.1 whose pom declares jakarta.servlet-api."""

    def __init__(self, jakarta: bool = True):
        super().__init__(jakarta)
        self.url = "https://nexus.example.invalid/repository/maven-public/"
        self.vers = ["1.0", "1.1"] if jakarta else ["1.0"]

    def versions(self, g, a):
        return list(self.vers) if f"{g}:{a}" == LIB else []

    def pom_text(self, g, a, v):
        return super().pom_text(g, a, "2.0" if v == "1.1" else v)

    def candidates(self, key, current):
        same = [VersionCandidate(version=v, jakarta=None) for v in self.vers if v != current]
        return RepositoryVersions(key=key, current=current, major=1, same_major=same, higher=[], source=self.url,
                                  urls_tried=[f"{self.url} → ok"])


def cluster(loop, ws, errs):
    [c] = loop.triager.cluster(errs)
    return c


def names(ws) -> list[str]:
    return [e["event"] for e in journal_events(ws)]


@pytest.mark.parametrize(("line", "cls", "msg"), [
    (FILTER_LINE, CLS, INFER),
    ("        ServletRegistrationBean<com.example.sys.web.ExServlet> bean = new ServletRegistrationBean<>("
     'new com.example.sys.web.ExServlet(), "/x");', "com.example.sys.web.ExServlet", BOUNDS)])
def test_the_library_is_swapped_without_an_llm_call(cfg, tmp_path, line, cls, msg):
    ws = workspace(tmp_path, line)
    install(tmp_path, cfg, cls)
    fixer, locator = FakeFixer(), CountingLocator()
    loop = make_loop(cfg, ws, building(msg), fixer, locator=locator, lookup=ExLookup())
    assert not any("javax." in (t or "") for e in errors(ws, msg) for t in (e.message, e.raw, e.symbol, e.location))
    pr = loop.run(Phase.VERIFY, "compile", 4)
    assert pr.ok and fixer.script_calls == [] and [a.source for a in pr.attempts] == [SBMIG_JAKARTA_SOURCE]
    assert "<version>1.1</version>" in ws.read("pom.xml") and line in ws.read(REG)      # the bean is untouched
    ev = journal_events(ws)
    [m] = [e for e in ev if e["event"] == "library_mapped"]
    assert (m["owner_class"], m["key"], m["version"], m["how"]) == (cls, LIB, "1.0", "declared dependency jar")
    assert any(e["event"] == "library_lookup" and e["jakarta_builds"] == [f"{LIB}:1.1"] for e in ev)
    [t] = [e for e in ev if e["event"] == "jakarta_try"]
    assert [(i["from"], i["to"]) for i in t["plan"]] == [(LIB, f"{LIB}:1.1")]
    assert locator.resolved == 0 and "library_unmapped" not in names(ws)


def test_without_a_jakarta_build_the_prompt_names_the_library_and_the_search(cfg, tmp_path):
    ws = workspace(tmp_path)
    install(tmp_path, cfg)
    fixer = FakeFixer(scripts=[ScriptProposal(code="", analysis="x", blocked_reason="its owners must provide one",
                                              error="blocked: x", model="m")] * 4)
    loop = make_loop(cfg, ws, building(), fixer, locator=CountingLocator(), lookup=ExLookup(jakarta=False))
    assert not loop.run(Phase.VERIFY, "compile", 4).ok
    hints = fixer.script_calls[0][1].library_hints
    assert any(h.startswith(f"the generated WebXmlRegistrations registers `{CLS}` from {LIB}:1.0 (declared dependency "
                            f"jar); no jakarta build of {LIB} was found in the repositories sbmig asked (") for h in hints)
    assert any(f"(<class>, <url patterns>): no jakarta build of {LIB} found in the repositories sbmig asked`" in h
               for h in hints)
    [item] = loop.blocked.items()
    assert item.reason == BlockReason.NEEDS_OWNER and item.owner_class == CLS
    assert item.artifact is not None and item.artifact.coordinates == f"{LIB}:1.0"
    assert LIB in item.suggestion and loop.jakarta_lookups == {LIB: []}


def test_a_search_that_did_not_happen_is_never_claimed(cfg, tmp_path):
    ws = workspace(tmp_path)
    install(tmp_path, cfg)
    cfg.libraries.discover_jakarta_builds = False
    loop = make_loop(cfg, ws, building(), locator=CountingLocator(), lookup=ExLookup(jakarta=False))
    text = "\n".join(loop._library_hints(cluster(loop, ws, errors(ws))))
    assert f"registers `{CLS}` from {LIB}:1.0" in text and "sbmig asked no repository" in text
    assert "found in the repositories sbmig asked" not in text


def test_an_in_house_library_is_mapped_too(cfg, tmp_path, monkeypatch):
    """A library under the company parent's group is dropped by the message-worded lookup and found again by its
    fallback; the evidence names it directly."""
    monkeypatch.setattr("sbmig.loop.fixloop.is_in_house", lambda g, c: True)
    monkeypatch.setattr("sbmig.loop.blocked_registry.is_in_house", lambda g, c: True)
    ws = workspace(tmp_path)
    install(tmp_path, cfg)
    fixer = FakeFixer()
    assert make_loop(cfg, ws, building(), fixer, locator=CountingLocator(), lookup=ExLookup()).run(
        Phase.VERIFY, "compile", 4).ok and fixer.script_calls == []


@pytest.mark.parametrize("data", [b"\xca\xfe..jakarta/servlet/Filter..", None])
def test_a_class_without_evidence_leaves_one_unmapped_line(cfg, tmp_path, data):
    """The class refers to jakarta.servlet only, or its jar is broken (`None`): no search, no swap, one journal line,
    the classpath is resolved once for the run."""
    ws = workspace(tmp_path)
    jar = install(tmp_path, cfg, data=data or b"x")
    if data is None:
        jar.write_bytes(b"PK\x03\x04 not a zip")
    locator = CountingLocator()
    loop = make_loop(cfg, ws, building(), locator=locator, lookup=ExLookup())
    assert not loop.run(Phase.VERIFY, "compile", 4).ok
    [u] = [e for e in journal_events(ws) if e["event"] == "library_unmapped"]
    assert u["owner_class"] == CLS and u["declared"] == 1
    assert locator.resolved == 1 and not {"library_mapped", "library_lookup", "jakarta_try"} & set(names(ws))


def test_a_project_class_is_never_this_case(cfg, tmp_path):
    own = "src/main/java/com/example/sys/web/ExFilter.java"
    ws = workspace(tmp_path, more={own: "package com.example.sys.web;\npublic class ExFilter { }\n"})
    install(tmp_path, cfg)                                          # even when a jar holds a class of the same name
    locator = CountingLocator()
    loop = make_loop(cfg, ws, building(), locator=locator, lookup=ExLookup())
    assert not loop._javax_case(cluster(loop, ws, errors(ws)))
    assert locator.resolved == 0 and "library_unmapped" not in names(ws)


def test_the_same_error_outside_the_generated_file_is_as_before(cfg, tmp_path, monkeypatch):
    other = "src/main/java/com/example/app/MyWebXmlRegistrations.java"
    ws = workspace(tmp_path, rel=other)
    install(tmp_path, cfg)
    loop = make_loop(cfg, ws, building(rel=other), locator=CountingLocator(), lookup=ExLookup())
    monkeypatch.setattr(loop, "_class_library", lambda *a, **k: pytest.fail("no jar may be read"))
    assert not loop.run(Phase.VERIFY, "compile", 4).ok
    assert not {"library_mapped", "library_unmapped", "library_lookup", "jakarta_try"} & set(names(ws))


def test_a_case_that_says_javax_never_reaches_the_new_rule(cfg, tmp_path, monkeypatch):
    ws = workspace(tmp_path)
    install(tmp_path, cfg)
    msg = "cannot access javax.servlet.Filter\n  class file for javax.servlet.Filter not found"
    loop = make_loop(cfg, ws, building(msg), locator=CountingLocator(), lookup=ExLookup())
    monkeypatch.setattr(loop, "_registration_library_inner", lambda *a, **k: pytest.fail("the old way answers"))
    assert loop.run(Phase.VERIFY, "compile", 4).ok


def test_the_jar_is_read_once_per_run_and_a_failure_never_stops_the_loop(cfg, tmp_path, monkeypatch):
    ws = workspace(tmp_path)
    install(tmp_path, cfg)
    reads: list[str] = []
    real = class_provider.class_refers
    monkeypatch.setattr(class_provider, "class_refers", lambda jar, fq, n: reads.append(fq) or real(jar, fq, n))
    loop = make_loop(cfg, ws, building(), locator=CountingLocator(), lookup=ExLookup())
    c = cluster(loop, ws, errors(ws))
    assert loop._javax_case(c) and loop._javax_case(c)
    ws.write("README.md", "x\n")
    ws.commit("another HEAD")
    assert loop._javax_case(c) and reads == [CLS]

    def broken(*a, **k):
        raise RuntimeError("boom")
    fresh = make_loop(cfg, ws, building(), locator=CountingLocator(), lookup=ExLookup())
    monkeypatch.setattr(fresh, "_class_library", broken)
    assert fresh._registration_library(c) is None and not fresh._javax_case(c)


# ------------------------------------------------------------------ a stored script of another run is never reused
OTHER_RUN = f"def fix(p):\n    p.write('{REG}', '// another run\\n')\n"
JAVAX_MSG = "cannot access javax.servlet.Filter\n  class file for javax.servlet.Filter not found"


def stored(cfg, tmp_path, msg=INFER, *, jakarta=False, more=None, scripts=(), **kw):
    ws = workspace(tmp_path, more=more)
    install(tmp_path, cfg)
    fixer = FakeFixer(scripts=list(scripts) or [ScriptProposal(code="", analysis="x", error="no answer", model="m")] * 4)
    loop = make_loop(cfg, ws, building(msg, **kw), fixer, locator=CountingLocator(), lookup=ExLookup(jakarta=jakarta))
    c = cluster(loop, ws, errors(ws, msg))
    store = loop.kb.cases
    store.add_script(c.case_id, "l2", OTHER_RUN, project="another", run_id="K1", analysis="no jakarta build found")
    return ws, loop, fixer, store, c.case_id


@pytest.mark.parametrize("msg", [INFER, JAVAX_MSG])
def test_a_stored_script_is_not_run_for_a_registration_of_a_javax_library(cfg, tmp_path, msg):
    ws, loop, fixer, store, case = stored(cfg, tmp_path, msg)
    pr = loop.run(Phase.VERIFY, "compile", 2)
    assert fixer.script_calls and all(a.script_mode != "reuse" for a in pr.attempts)
    ctx = fixer.script_calls[0][1]
    assert any("no jakarta build of" in h for h in ctx.library_hints)          # this run's facts, not the stored ones
    assert getattr(ctx, "script_base", None) is None
    assert store.code(case, 1) == OTHER_RUN and store.best(case) is not None and store.credits == []
    [e] = [e for e in journal_events(ws) if e["event"] == "script_reuse_skipped"]
    assert (e["case"], e["version"]) == (case, 1) and "another run" in e["why"]
    assert loop.triager.engine.cases is not None                                      # other cases still see the store


def test_the_swap_still_comes_before_any_script(cfg, tmp_path):
    _ws, loop, fixer, _store, _case = stored(cfg, tmp_path, jakarta=True)
    pr = loop.run(Phase.VERIFY, "compile", 4)
    assert pr.ok and fixer.script_calls == [] and [a.source for a in pr.attempts] == [SBMIG_JAKARTA_SOURCE]


def test_a_project_class_on_the_line_still_reuses_the_stored_script(cfg, tmp_path):
    own = {"src/main/java/com/example/sys/web/ExFilter.java": "package com.example.sys.web;\npublic class ExFilter { }\n"}
    ws, loop, _fixer, _store, _case = stored(cfg, tmp_path, JAVAX_MSG, more=own)
    pr = loop.run(Phase.VERIFY, "compile", 2)
    assert pr.attempts[0].script_mode == "reuse" and "script_reuse_skipped" not in names(ws)


def test_without_an_llm_the_case_is_blocked_and_the_stored_script_stays_unused(cfg, tmp_path):
    ws, loop, fixer, _store, _case = stored(cfg, tmp_path)
    loop.llm_unavailable = "auth failed"
    pr = loop.run(Phase.VERIFY, "compile", 2)
    assert not pr.ok and pr.attempts == [] and fixer.script_calls == []
    assert [i.reason for i in loop.blocked.items()] == [BlockReason.LLM_UNAVAILABLE]
    assert "script_reuse_skipped" in names(ws)


JDK21 = next((h for h in (os.environ.get("JAVA21_HOME", ""), os.environ.get("SBMIG_TEST_JAVA21_HOME", ""))
              if h and (Path(h) / "bin" / "javac").is_file()), "")
HOME_REPO = Path.home() / ".m2" / "repository"
APIS = {"javax": "javax/servlet/javax.servlet-api/4.0.1/javax.servlet-api-4.0.1.jar",
        "jakarta": "jakarta/servlet/jakarta.servlet-api/6.1.0/jakarta.servlet-api-6.1.0.jar"}
NEEDED = [*APIS.values(), "org/springframework/boot/spring-boot/4.1.0/spring-boot-4.1.0.jar"]


@pytest.mark.integration
@pytest.mark.skipif(not JDK21 or not all((HOME_REPO / n).is_file() for n in NEEDED),
                    reason="needs a JDK 21 and spring-boot 4.1.0 / both servlet APIs in the local repository")
def test_real_maven_the_swap_makes_the_build_pass(cfg, tmp_path):
    """Real javac text and a real rebuild; the library's two builds are compiled here, ~/.m2 is only read (`tail`)."""
    from sbmig.build import maven_available
    cfg.build.java_home = JDK21
    if not maven_available(cfg)[0]:
        pytest.skip("Maven is not available")
    repo = tmp_path / "m2"
    for v, ns in (("1.0", "javax"), ("1.1", "jakarta")):
        src = tmp_path / v / "ExFilter.java"
        src.parent.mkdir()
        src.write_text(f"package com.example.sys.web;\nimport {ns}.servlet.*;\npublic class ExFilter implements Filter {{\n"
                       "  public void doFilter(ServletRequest q, ServletResponse s, FilterChain c) { }\n}\n",
                       encoding="utf-8")
        subprocess.run([f"{JDK21}/bin/javac", "-cp", str(HOME_REPO / APIS[ns]), "-d", str(src.parent / "out"), str(src)],
                       check=True, capture_output=True)
        d = repo / "com/example/sys/ex-filter" / v
        d.mkdir(parents=True)
        with zipfile.ZipFile(d / f"ex-filter-{v}.jar", "w") as zf:
            zf.write(src.parent / "out/com/example/sys/web/ExFilter.class", "com/example/sys/web/ExFilter.class")
        (d / f"ex-filter-{v}.pom").write_text(
            f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example.sys</groupId>"
            f"<artifactId>ex-filter</artifactId><version>{v}</version></project>", encoding="utf-8")
    cfg.build.local_repo = str(repo)
    cfg.build.extra_args = [*cfg.build.extra_args, "-o", f"-Dmaven.repo.local.tail={HOME_REPO}",
                            "-Dmaven.repo.local.tail.ignoreAvailability=true"]
    ws = workspace(tmp_path, deps=dep("org.springframework.boot", "spring-boot", "4.1.0")
                   + dep("jakarta.servlet", "jakarta.servlet-api", "6.1.0", "provided")
                   + dep("javax.servlet", "javax.servlet-api", "4.0.1", "provided"))
    first = MavenRunner(ws, cfg).run("compile")
    if not first.errors or any(e.file is None for e in first.errors):
        pytest.skip(f"the offline build could not run: {[e.message for e in first.errors][:2]}")
    assert [e.message for e in first.errors] == [INFER]
    fixer = FakeFixer()
    loop = make_loop(cfg, ws, None, fixer, locator=CountingLocator(), lookup=ExLookup())
    loop.build_runner = MavenRunner(ws, cfg)
    pr = loop.run(Phase.VERIFY, "compile", 4)
    assert pr.ok and fixer.script_calls == [] and FILTER_LINE in ws.read(REG)
    assert "<version>1.1</version>" in ws.read("pom.xml")
