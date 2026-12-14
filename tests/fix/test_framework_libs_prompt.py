"""v2.1z-eb: the fix prompt of a framework run never tells the LLM to drop Ehcache 2 or convert ehcache.xml; any
other run gets the note byte for byte as before."""
from types import SimpleNamespace

from sbmig.core.config import FrameworkConfig
from sbmig.core.interfaces import FixContext
from sbmig.core.models import BuildError, ErrorCluster, ErrorKind, FrameworkEvidence, FrameworkUse, Phase
from sbmig.fix import ContextPacker
from sbmig.loop.fixloop import BuildFixLoop

A = "src/main/java/a/CacheConfig.java"
SRC = ("package a;\n\nimport org.springframework.cache.ehcache.EhCacheCacheManager;\n\n"
       "public class CacheConfig {\n}\n")
MSG = "package org.springframework.cache.ehcache does not exist"


def _case() -> ErrorCluster:
    e = BuildError(kind=ErrorKind.COMPILE, message=MSG, file=A, line=3, column=40, symbol=None, location=None,
                   signature="s1")
    return ErrorCluster(id="case:k1", kind=ErrorKind.COMPILE, errors=[e], case_id="k1", signatures=["s1"])


def _notes(packed) -> str:
    return "\n".join(body for title, body in packed.sections if title.startswith("Migration note: "))


def test_framework_run_gets_the_framework_section(cfg, ws, put):
    put(A, SRC)
    packer = ContextPacker(cfg)
    plain = packer.pack_script(ws, _case(), FixContext(phase=Phase.VERIFY, iteration=1, script_mode="new",
                                                       case_id="k1", scope="jdk-jakarta"), "case=spring_legacy")
    fw = packer.pack_script(ws, _case(), FixContext(phase=Phase.VERIFY, iteration=1, script_mode="new", case_id="k1",
                                                    scope="jdk-jakarta", framework_libraries=["ehcache2"]),
                            "case=spring_legacy")
    before, after = _notes(plain), _notes(fw)
    assert "## fix-loop: ehcache2\n" in before and "Ehcache 3" in before           # the general note, unchanged
    assert "## fix-loop: ehcache2 (framework project)" in after
    assert "keep that dependency, its version and every ehcache.xml exactly as they are" in after
    for gone in ("Ehcache 3 schema", "MIGRATION-TODO ehcache2", "classifier jakarta + `javax.cache:cache-api`"):
        assert gone not in after
    # only the notes changed
    assert [t for t, _ in plain.sections] == [t for t, _ in fw.sections]
    assert [b for t, b in plain.sections if not t.startswith("Migration note: ")] == \
        [b for t, b in fw.sections if not t.startswith("Migration note: ")]


def test_the_loop_passes_the_names_only_in_a_framework_run():
    use = FrameworkUse(patterns=["example-fw-core"], scope="jdk-jakarta",
                       evidence=[FrameworkEvidence(source="direct", artifact="com.example.fw:example-fw-core")])
    loop = SimpleNamespace(profile=SimpleNamespace(framework=use, libraries=[]),
                           cfg=SimpleNamespace(framework=FrameworkConfig()))
    assert BuildFixLoop._framework_libraries(loop) == ["ehcache2"]
    loop.profile.framework = None
    assert BuildFixLoop._framework_libraries(loop) == []
    loop.profile.framework = use
    loop.cfg = SimpleNamespace(framework=FrameworkConfig(runs_on=[]))
    assert BuildFixLoop._framework_libraries(loop) == []
    assert FixContext(phase=Phase.VERIFY, iteration=1).framework_libraries == []
