"""v2.1z-eb: libraries the framework runs on (`framework.runs_on`) — which advisories a framework run drops, the
hand-over line, the adapter evidence read from hostile project files, and the fix-prompt note body."""
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.analyze import framework_libs as fl
from sbmig.core.config import FrameworkConfig, load_config
from sbmig.core.models import AdvisoryFinding, FrameworkEvidence, FrameworkUse, LibraryUsage
from sbmig.core.workspace import Workspace

REPO = Path(__file__).resolve().parents[2]
PKG = "org.springframework.cache.ehcache"
NOTES = REPO / "knowledge" / "notes"

BEANS_HEAD = ('<?xml version="1.0" encoding="UTF-8"?>\n'
              '<beans xmlns="http://www.springframework.org/schema/beans">\n')


def beans(body: str, head: str = BEANS_HEAD) -> str:
    return head + body + "\n</beans>\n"


ADAPTER_BEAN = f'  <bean id="springCache" class="{PKG}.EhCacheCacheManager"/>'


def finding(aid: str, library: str) -> AdvisoryFinding:
    return AdvisoryFinding(advisory_id=aid, library=library, status="eol", title=aid, policy="guide")


def profile(framework: bool = True, libraries=("ehcache2",), name: str = "Example"):
    fw = None
    if framework:
        fw = FrameworkUse(patterns=["example-fw-core"], name=name, scope="jdk-jakarta",
                          evidence=[FrameworkEvidence(source="direct", artifact="com.example.fw:example-fw-core",
                                                      version="1.0.0", where="pom.xml")])
    return SimpleNamespace(framework=fw, libraries=[LibraryUsage(name=n) for n in libraries])


def cfg(runs_on=("ehcache2",)):
    return SimpleNamespace(framework=FrameworkConfig(runs_on=list(runs_on)))


@pytest.fixture()
def ws(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    return Workspace(root, tmp_path / "run", "t-run")


def put(ws, rel: str, data) -> str:
    p = ws.abs(rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    return rel


# ---------------------------------------------------------------- the setting
def test_default_and_overlay_values(tmp_path):
    assert FrameworkConfig().runs_on == ["ehcache2"]
    assert FrameworkConfig(runs_on=None).runs_on == []
    assert FrameworkConfig(runs_on=[" ehcache2 ", "ehcache2", ""]).runs_on == ["ehcache2"]
    with pytest.raises(ValueError):
        FrameworkConfig(runs_on={"a": 1})
    # a company file that does not name the key gets the default; one that writes [] switches it off
    company = tmp_path / "company.yml"
    company.write_text("framework:\n  artifacts: [example-fw-core]\n", encoding="utf-8")
    assert load_config(REPO / "config" / "artifacts.local-e2e.yml", company, repo_root=REPO).framework.runs_on == \
        ["ehcache2"]
    company.write_text("framework:\n  artifacts: [example-fw-core]\n  runs_on: []\n", encoding="utf-8")
    assert load_config(REPO / "config" / "artifacts.local-e2e.yml", company, repo_root=REPO).framework.runs_on == []


# ---------------------------------------------------------------- which findings a run drops
def test_split_only_in_a_framework_run_and_only_the_listed_libraries():
    items = [finding("commons-dbcp1", "dbcp1"), finding("ehcache2", "ehcache2")]
    shown, kept = fl.split_findings(items, profile(), cfg())
    assert [f.advisory_id for f in shown] == ["commons-dbcp1"] and [f.advisory_id for f in kept] == ["ehcache2"]
    # not a framework run (no framework, a conversion's result, a framework that was not found): unchanged
    for p in (profile(framework=False), SimpleNamespace(framework=FrameworkUse(), libraries=[])):
        assert fl.split_findings(items, p, cfg()) == (items, [])
    # empty setting: unchanged
    assert fl.split_findings(items, profile(), cfg(())) == (items, [])
    # only library names count: an advisory id is not one, and a name sbmig does not know changes nothing
    assert fl.split_findings([finding("ehcache2", "other")], profile(), cfg())[1] == []
    assert fl.split_findings(items, profile(), cfg(("commons-dbcp1",))) == (items, [])
    assert fl.split_findings(items, profile(), cfg(("dbcp1",)))[1] == [items[0]]


def test_unknown_names_are_warned_once_and_change_nothing(caplog):
    fl._WARNED.discard("nosuch-lib")
    with caplog.at_level("WARNING", logger="sbmig.analyze.framework_libs"):
        assert fl.runs_on(cfg(("nosuch-lib", "ehcache2", "nosuch-lib"))) == ["ehcache2"]
        assert fl.runs_on(cfg(("nosuch-lib",))) == []
    warned = [r.getMessage() for r in caplog.records if "nosuch-lib" in r.getMessage()]
    assert warned == ["framework.runs_on: 'nosuch-lib' is not a library name sbmig knows; it changes nothing"]


# ---------------------------------------------------------------- the sentence
def test_kept_line_three_cases():
    lib = fl.LIBRARIES["ehcache2"]
    only = fl.kept_line(lib, "Example")
    assert only == "Ehcache 2 (`net.sf.ehcache`) stays as it is: the Example framework's cache manager runs on it"
    assert fl.kept_line(lib, "").startswith("Ehcache 2 (`net.sf.ehcache`) stays as it is: the in-house framework's")
    java = fl.kept_line(lib, "Example", fl.AdapterUse(java=["src/a/CacheConfig.java"]))
    assert java.startswith(only + ". Spring 6 removed its adapter package `org.springframework.cache.ehcache`")
    assert "Java, does not compile on Spring 6+: `src/a/CacheConfig.java`" in java and "XML" not in java
    xml = fl.kept_line(lib, "Example", fl.AdapterUse(xml=[f"x{i}.xml" for i in range(7)]))
    assert "Spring XML bean class, the application does not start: `x0.xml`" in xml and "(+2 more)" in xml
    assert "`x5.xml`" not in xml
    for text in (only, java, xml):
        low = text.lower()
        # nothing tells the requester to replace the library, rewrite ehcache.xml or drop net.sf.ehcache
        assert "jcache" not in low and "ehcache 3" not in low and "caffeine" not in low and "ehcache.xml" not in low
        assert "drop" not in low and "remove net.sf" not in low
        assert "example-fw" not in low and "framework.runs_on" not in low
    # a path cannot break out of its code span
    odd = fl.kept_line(lib, "Example", fl.AdapterUse(xml=["a`b.xml"]))
    assert "``a`b.xml``" in odd


def test_framework_lines_from_the_final_tree(ws):
    put(ws, "src/main/resources/ctx.xml", beans(ADAPTER_BEAN))
    put(ws, "src/main/java/a/CacheConfig.java", f"package a;\nimport {PKG}.EhCacheCacheManager;\nclass CacheConfig {{}}\n")
    lines, records = fl.framework_lines(ws, profile(), cfg())
    assert len(lines) == 1 and "`src/main/java/a/CacheConfig.java`" in lines[0] and "`src/main/resources/ctx.xml`" in lines[0]
    assert records == [{"library": "ehcache2", "java": 1, "xml": 1, "incomplete": ""}]
    # the library used, the adapter not: the short line; neither: nothing
    (ws.abs("src/main/resources/ctx.xml")).unlink()
    (ws.abs("src/main/java/a/CacheConfig.java")).unlink()
    assert fl.framework_lines(ws, profile(), cfg())[0] == [fl.kept_line(fl.LIBRARIES["ehcache2"], "Example")]
    assert fl.framework_lines(ws, profile(libraries=()), cfg()) == ([], [])
    # not a framework run, or the setting empty: nothing, whatever the tree holds
    put(ws, "src/main/resources/ctx.xml", beans(ADAPTER_BEAN))
    assert fl.framework_lines(ws, profile(framework=False), cfg()) == ([], [])
    assert fl.framework_lines(ws, profile(), cfg(())) == ([], [])
    # the adapter alone (the framework brings Ehcache 2, the project does not declare it) still gets the line
    assert "`src/main/resources/ctx.xml`" in fl.framework_lines(ws, profile(libraries=()), cfg())[0][0]


def test_unknown_library_name_gets_a_plain_line(ws):
    lines, _ = fl.framework_lines(ws, profile(libraries=("dbcp1",)), cfg(("dbcp1",)))
    assert lines == ["dbcp1 stays as it is: the Example framework runs on it"]


# ---------------------------------------------------------------- the evidence: Java
def test_java_reference_outside_comments_and_strings(ws):
    put(ws, "a/Imp.java", f"package a;\nimport {PKG}.EhCacheCacheManager;\nclass Imp {{}}\n")
    put(ws, "a/Star.java", f"package a;\nimport {PKG}.*;\nclass Star {{}}\n")
    put(ws, "a/Fqn.java", f"package a;\nclass Fqn {{ Object m() {{ return new {PKG}.EhCacheCacheManager(); }} }}\n")
    put(ws, "a/Comment.java", f"package a;\n// import {PKG}.EhCacheCacheManager;\n/* {PKG}.X */ class Comment {{}}\n")
    put(ws, "a/Str.java", f'package a;\nclass Str {{ String s = "{PKG}.EhCacheCacheManager"; }}\n')
    put(ws, "a/Other.java", "package a;\nimport org.springframework.cache.ehcache2.X;\nimport net.sf.ehcache.CacheManager;\n"
                            "class Other {}\n")
    # a non-UTF-8 source (MS949 comment) is still read: the import is ASCII
    put(ws, "a/Ko.java", "package a;\n// 캐시 설정\n".encode("cp949") + f"import {PKG}.EhCacheCacheManager;\n".encode())
    # build output and files left outside the build are not the project's
    put(ws, "target/generated-sources/G.java", f"import {PKG}.EhCacheCacheManager;\n")
    put(ws, "pom.xml", "<project/>")
    put(ws, "old/Left.java", f"import {PKG}.EhCacheCacheManager;\n")
    ws.set_outside_build(["old/Left.java"])
    uses = fl.adapter_uses(ws, PKG)
    assert uses.java == ["a/Fqn.java", "a/Imp.java", "a/Ko.java", "a/Star.java"] and uses.xml == []
    assert uses.incomplete == ""


# ---------------------------------------------------------------- the evidence: Spring XML
def test_xml_bean_class_only(ws):
    put(ws, "ok.xml", beans(ADAPTER_BEAN))
    put(ws, "inner.xml", beans(f'  <bean id="x" class="a.Holder"><property name="c"><bean class="{PKG}.EhCacheManagerFactoryBean"/>'
                               '</property></bean>'))
    put(ws, "comment.xml", beans(f"  <!-- {ADAPTER_BEAN.strip()} -->"))
    put(ws, "text.xml", beans(f'  <bean id="x" class="a.Holder"><property name="c"><value>{PKG}.EhCacheCacheManager'
                              '</value></property></bean>'))
    put(ws, "attr.xml", beans(f'  <bean id="x" class="a.Holder"><property name="c" value="{PKG}.EhCacheCacheManager"/></bean>'))
    put(ws, "notspring.xml", f'<ehcache><cache name="{PKG}.EhCacheCacheManager"/></ehcache>\n')
    put(ws, "pom.xml", f'<project><description>{PKG}</description></project>\n')
    uses = fl.adapter_uses(ws, PKG)
    assert uses.xml == ["inner.xml", "ok.xml"] and uses.java == []


def test_xml_entity_is_not_expanded(ws):
    doc = (f'<?xml version="1.0"?>\n<!DOCTYPE beans [<!ENTITY c "{PKG}.EhCacheCacheManager">'
           '<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>\n'
           '<beans xmlns="http://www.springframework.org/schema/beans">\n  <bean id="x" class="&c;"/>\n'
           '  <bean id="y" class="a.B"><property name="p" value="&lol2;"/></bean>\n</beans>\n')
    put(ws, "ent.xml", doc)
    assert fl.adapter_uses(ws, PKG).xml == []


def test_xml_non_utf8_and_unreadable(ws):
    # a declared legacy encoding with Korean text is read like the upgrade reads it
    head = '<?xml version="1.0" encoding="EUC-KR"?>\n<beans xmlns="http://www.springframework.org/schema/beans">\n'
    put(ws, "euckr.xml", (head + "  <!-- 캐시 -->\n" + ADAPTER_BEAN + "\n</beans>\n").encode("euc-kr"))
    # bytes that are not text in the declared encoding: not evidence, no exception
    put(ws, "broken.xml", BEANS_HEAD.encode() + b"\xff\xfe\x00<bean class=\"" + PKG.encode() + b'.EhCacheCacheManager"/>'
        + b"\n</beans>\n")
    # UTF-16 without the ASCII bytes of the package: not evidence
    put(ws, "utf16.xml", beans(ADAPTER_BEAN, head='<?xml version="1.0" encoding="UTF-16"?>\n'
                               '<beans xmlns="http://www.springframework.org/schema/beans">\n').encode("utf-16"))
    uses = fl.adapter_uses(ws, PKG)
    assert "broken.xml" not in uses.xml and "utf16.xml" not in uses.xml
    assert uses.xml == ["euckr.xml"]


def test_links_and_caps(ws, tmp_path):
    outside = tmp_path / "elsewhere.xml"
    outside.write_text(beans(ADAPTER_BEAN), encoding="utf-8")
    inside = put(ws, "real.xml", beans(ADAPTER_BEAN))
    os.symlink(outside, ws.abs("link-out.xml"))
    os.symlink(ws.abs(inside), ws.abs("link-in.xml"))
    (tmp_path / "dir").mkdir()
    (tmp_path / "dir" / "deep.xml").write_text(beans(ADAPTER_BEAN), encoding="utf-8")
    os.symlink(tmp_path / "dir", ws.abs("linkdir"))
    assert fl.adapter_uses(ws, PKG).xml == ["real.xml"]
    # the budget: files and bytes; what was not read is not evidence and the scan says it stopped
    capped = fl.adapter_uses(ws, PKG, max_files=0)
    assert capped.xml == [] and capped.incomplete == "file-cap"
    capped = fl.adapter_uses(ws, PKG, max_bytes=10)
    assert capped.xml == [] and capped.incomplete == "byte-cap"


def test_a_file_over_the_size_cap_makes_the_scan_incomplete(ws):
    put(ws, "real.xml", beans(ADAPTER_BEAN))
    put(ws, "big.xml", beans(ADAPTER_BEAN + "\n  <!--" + "x" * (4 * 1024 * 1024) + "-->"))
    uses = fl.adapter_uses(ws, PKG)
    assert uses.xml == ["real.xml"] and uses.incomplete == "too-large"
    line = fl.kept_line(fl.LIBRARIES["ehcache2"], "Example", uses)
    assert line.endswith("only those beans change" + fl.NOT_ALL)


def test_xml_has_its_own_budget_and_is_read_first(ws):
    for i in range(6):
        put(ws, f"src/a/P{i}.java", f"package a;\nclass P{i} {{}}\n")
    put(ws, "src/zz/ctx.xml", beans(ADAPTER_BEAN))
    uses = fl.adapter_uses(ws, PKG, max_files=3)
    assert uses.xml == ["src/zz/ctx.xml"] and uses.incomplete == "file-cap"           # Java ran out, XML did not
    many = fl.adapter_uses(ws, PKG, max_files=1)
    assert many.xml == ["src/zz/ctx.xml"]
    put(ws, "src/aa/first.xml", beans("  <bean id=\"x\" class=\"a.B\"/>"))
    put(ws, "src/a/Imp.java", f"import {PKG}.X;\n")
    lim = fl.adapter_uses(ws, PKG, max_files=1)
    # the XML budget went on the first file: the bean is missed, and the line says not every file was checked
    assert lim.xml == [] and lim.java == ["src/a/Imp.java"] and lim.incomplete == "file-cap"
    assert fl.kept_line(fl.LIBRARIES["ehcache2"], "Example", lim).endswith("only those beans change" + fl.NOT_ALL)
    none = fl.adapter_uses(SimpleNamespace(root=ws.root, glob=lambda p: ["src/aa/first.xml", "src/zz/ctx.xml"]
                                           if p == "*.xml" else []), PKG, max_files=1)
    assert not none.found and none.incomplete == "file-cap"
    assert fl.kept_line(fl.LIBRARIES["ehcache2"], "Example", none).endswith(
        ". Spring 6 removed its adapter package `org.springframework.cache.ehcache`" + fl.NOT_ALL)


def test_an_unreadable_tree_or_an_error_is_incomplete(ws, tmp_path, monkeypatch):
    gone = SimpleNamespace(root=tmp_path / "nothing-here")
    assert fl.adapter_uses(gone, PKG).incomplete == "unreadable-tree"
    put(ws, "ctx.xml", beans(ADAPTER_BEAN))
    monkeypatch.setattr(fl, "_xml_names", lambda d, r, p: (_ for _ in ()).throw(RuntimeError("boom")))
    uses = fl.adapter_uses(ws, PKG)
    assert uses.incomplete == "error:RuntimeError" and uses.xml == []
    # the end-of-run caller passes an upgrade that stopped; the line says not every file was checked
    lines, rec = fl.framework_lines(gone, profile(), cfg(), incomplete=fl.UPGRADE_STOPPED)
    assert lines[0].endswith(fl.STOPPED + fl.NOT_ALL) and rec[0]["incomplete"] == "upgrade-stopped,unreadable-tree"


def test_an_upgrade_that_stopped_has_its_own_clause(ws):
    """Every file WAS read after an upgrade that stopped midway: the line says they were checked as it left them."""
    lines, rec = fl.framework_lines(ws, profile(), cfg(), incomplete=fl.UPGRADE_STOPPED)
    assert lines == [fl.kept_line(fl.LIBRARIES["ehcache2"], "Example") + ". Spring 6 removed its adapter package "
                     "`org.springframework.cache.ehcache`" + fl.STOPPED]
    assert fl.NOT_ALL not in lines[0] and rec[0]["incomplete"] == "upgrade-stopped"
    put(ws, "ctx.xml", beans(ADAPTER_BEAN))
    found = fl.framework_lines(ws, profile(), cfg(), incomplete=fl.UPGRADE_STOPPED)[0][0]
    assert found.endswith("only those beans change" + fl.STOPPED) and "`ctx.xml`" in found


# ---------------------------------------------------------------- a file over the size cap
def _over_cap(text: str) -> bytes:
    return (text + "\n<!--" + "x" * (4 * 1024 * 1024) + "-->\n").encode()


def test_a_large_file_without_the_name_is_simply_checked(ws):
    put(ws, "src/data/big-data.xml", _over_cap('<?xml version="1.0"?>\n<rows>' + "<row a=\"1\"/>" * 10 + "</rows>"))
    put(ws, "src/gen/Big.java", ("package g;\nclass Big {\n" + "  int f;\n" * 700_000 + "}\n").encode())
    uses = fl.adapter_uses(ws, PKG)
    assert not uses.found and uses.incomplete == ""
    assert fl.framework_lines(ws, profile(), cfg())[0] == [fl.kept_line(fl.LIBRARIES["ehcache2"], "Example")]


def test_a_large_file_that_holds_the_name_is_unchecked_not_evidence(ws):
    put(ws, "src/big-ctx.xml", _over_cap(beans(ADAPTER_BEAN)))
    put(ws, "src/gen/Big.java", (f"import {PKG}.X;\n" + "//" * (3 * 1024 * 1024)).encode())
    uses = fl.adapter_uses(ws, PKG)
    assert not uses.found and uses.incomplete == "too-large"
    assert fl.framework_lines(ws, profile(), cfg())[0][0].endswith(fl.NOT_ALL)


def test_the_name_across_a_chunk_border_is_found(ws, monkeypatch):
    monkeypatch.setattr(fl, "CHUNK", 64)
    data = b"y" * 50 + PKG.encode() + b"z" * 200                      # the name spans the first two chunks
    path = ws.abs(put(ws, "split.bin", data))
    assert fl._holds(path, PKG.encode()) is True
    assert fl._holds(path, b"org.springframework.cache.ehcache.Nope") is False
    for at in range(0, 140, 7):                                        # every offset against every border
        path.write_bytes(b"y" * at + PKG.encode() + b"z" * 10)
        assert fl._holds(path, PKG.encode()) is True, at
    os.symlink(path, ws.abs("link.bin"))
    assert fl._holds(ws.abs("link.bin"), PKG.encode()) is None         # a link is never opened


def test_a_huge_sparse_file_against_the_byte_budget(ws):
    put(ws, "src/ctx.xml", beans(ADAPTER_BEAN))
    sparse = ws.abs("src/zz-sparse.xml")
    with open(sparse, "wb") as fh:                                     # 80 MiB of zeros, almost nothing on disk
        fh.truncate(80 * 1024 * 1024)
    uses = fl.adapter_uses(ws, PKG)
    assert uses.xml == ["src/ctx.xml"] and uses.incomplete == "byte-cap"   # over the 64 MiB budget: unchecked
    with open(sparse, "wb") as fh:
        fh.truncate(10 * 1024 * 1024)                                 # within the budget, no name: checked
    uses = fl.adapter_uses(ws, PKG)
    assert uses.xml == ["src/ctx.xml"] and uses.incomplete == ""
    assert fl.adapter_uses(ws, PKG, max_bytes=5 * 1024 * 1024).incomplete == "byte-cap"


def test_outside_build_and_pom_filters_on_a_view_that_lists_everything(ws):
    """A view whose glob does not filter (not every WorkspaceView is a Workspace): the scan filters itself."""
    put(ws, "in/ctx.xml", beans(ADAPTER_BEAN))
    put(ws, "old/ctx.xml", beans(ADAPTER_BEAN))
    put(ws, "mod/pom.xml", beans(ADAPTER_BEAN))
    put(ws, "old/Left.java", f"import {PKG}.X;\n")
    names = ["in/ctx.xml", "old/ctx.xml", "mod/pom.xml", "old/Left.java"]
    view = SimpleNamespace(root=ws.root, glob=lambda pattern: [n for n in names if n.endswith(pattern[1:])],
                           is_outside_build=lambda rel: rel.startswith("old/"))
    uses = fl.adapter_uses(view, PKG)
    assert uses.xml == ["in/ctx.xml"] and uses.java == [] and uses.incomplete == ""


def test_huge_java_file_is_bounded(ws):
    import time
    put(ws, "a/Big.java", "/*" + "*" * (3 * 1024 * 1024) + f"\nimport {PKG}.X;\n")      # unclosed comment
    put(ws, "a/Huge.java", f"import {PKG}.X;\n" + "//" * (3 * 1024 * 1024))           # over the cap
    t0 = time.monotonic()
    uses = fl.adapter_uses(ws, PKG)
    assert uses.java == [] and uses.incomplete == "too-large" and time.monotonic() - t0 < 10


# ---------------------------------------------------------------- the fix prompt's note
def test_note_body_for_a_framework_run():
    from sbmig.fix.context import strip_front_matter
    era = strip_front_matter((NOTES / "era-libraries.md").read_text(encoding="utf-8"))
    jak = strip_front_matter((NOTES / "jakarta.md").read_text(encoding="utf-8"))
    assert fl.framework_note_body(era, []) == era and fl.framework_note_body(jak, ["dbcp1"]) == jak
    out = fl.framework_note_body(era, ["ehcache2"])
    assert "## fix-loop: ehcache2 (framework project)" in out and "## fix-loop: ehcache2\n" not in out
    sec = out.split("## fix-loop: ehcache2 (framework project)", 1)[1].split("\n## ", 1)[0]
    assert "keep that dependency" in sec and "ehcache.xml exactly as they are" in sec
    assert "Ehcache 3 schema" not in out and "MIGRATION-TODO ehcache2" not in out and "javax.cache` API" not in out
    # the other sections are untouched and the next heading still follows a blank line
    assert "## fix-loop: commons-collections3" in out and "\n\n## fix-loop: commons-collections3" in out
    assert out.replace(sec, "") .count("## fix-loop:") == era.count("## fix-loop:")
    out = fl.framework_note_body(jak, ["ehcache2"])
    # only the clause that names the group goes; the Ehcache 3 guidance of the same line stays
    assert "net.sf.ehcache" not in out and len(out.splitlines()) == len(jak.splitlines())
    assert "- `org.ehcache:ehcache` 3 → add `<classifier>jakarta</classifier>`." in out.splitlines()
    assert [a for a, b in zip(jak.splitlines(), out.splitlines()) if a != b] == [
        "- `org.ehcache:ehcache` 3 → add `<classifier>jakarta</classifier>`; Ehcache 2 (`net.sf.ehcache`) unsupported."]


def test_a_known_library_without_wording_gets_the_generic_section():
    body = "# t\n\n## fix-loop: dbcp1\n- move to dbcp2 and rename BasicDataSource\n\n## fix-loop: other\n- keep\n"
    out = fl.framework_note_body(body, ["dbcp1"])
    assert "move to dbcp2" not in out and "## fix-loop: dbcp1 (framework project)" in out
    assert "The framework itself runs on this library (dbcp1): keep its dependency and its configuration" in out
    assert "do not replace or remove it" in out and "## fix-loop: other\n- keep" in out
    assert fl.framework_note_body(body, []) == body
    # a line with only the group's clause goes whole; other lines are untouched
    assert fl.framework_note_body("a\n- Ehcache 2 (`net.sf.ehcache`) unsupported.\nb", ["ehcache2"]) == "a\nb"


# ---------------------------------------------------------------- the framework's own cache manager is not the adapter
FW_BEAN = '  <bean id="cacheManager" class="com.example.fw.cache.ehcache.ExampleEhCacheManager"/>'


def test_framework_cache_manager_is_the_library_only_case(ws):
    """The framework's own manager sits in a package that also ends in `.cache.ehcache`; with its comment, the
    Ehcache 2 `ehcache.xml` and a logger on `net.sf.ehcache` it is no evidence: one sentence, no file list."""
    for i, rel in enumerate(("WEB-INF/applicationContext.xml", "src/context-cache.xml", "src/context-service.xml",
                             "src/main/resources/spring/context-query.xml")):
        put(ws, rel, beans(f"  <!-- cache manager of the framework: com.example.fw.cache.ehcache.ExampleEhCacheManager -->\n"
                           + FW_BEAN.replace('id="cacheManager"', f'id="cacheManager{i}"')))
    put(ws, "src/ehcache.xml", '<?xml version="1.0"?>\n<ehcache><diskStore path="java.io.tmpdir"/>'
                               '<cache name="svc" maxElementsInMemory="100" eternal="false"/></ehcache>\n')
    put(ws, "src/logback.xml", '<configuration><logger name="net.sf.ehcache" level="WARN"/>'
                               '<logger name="org.springframework.cache" level="INFO"/></configuration>\n')
    put(ws, "src/com/example/app/Use.java", "package com.example.app;\n"
                                            "import com.example.fw.cache.ehcache.ExampleEhCacheManager;\n"
                                            "import net.sf.ehcache.CacheManager;\nclass Use {}\n")
    put(ws, "src/com/example/app/Near.java", "package com.example.app;\n"
                                             "import com.example.org.springframework.cache.ehcache.Thing;\n"
                                             "import org.springframework.cache.ehcache2.Other;\nclass Near {}\n")
    uses = fl.adapter_uses(ws, PKG)
    assert uses.java == [] and uses.xml == [] and not uses.found
    lines, records = fl.framework_lines(ws, profile(), cfg())
    assert lines == ["Ehcache 2 (`net.sf.ehcache`) stays as it is: the Example framework's cache manager runs on it"]
    assert records == [{"library": "ehcache2", "java": 0, "xml": 0, "incomplete": ""}]
    from sbmig.report.i18n import tr_line
    assert tr_line("ko", lines[0]) == ("Example 프레임워크의 캐시 관리자는 Ehcache 2(`net.sf.ehcache`) 라이브러리를 씁니다. "
                                       "그래서 이 라이브러리는 바꾸지 않고 그대로 둡니다.")
    # the same project with one bean of Spring's adapter among them: only that file is named
    put(ws, "src/context-spring-cache.xml", beans(FW_BEAN + "\n" + ADAPTER_BEAN))
    assert fl.adapter_uses(ws, PKG).xml == ["src/context-spring-cache.xml"]
