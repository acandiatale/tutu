"""v2.1z-eg: how a project uses an advisory's library, read from its tree (`sbmig.advisory.usage`).

Every case of the contract (adapter, direct, declared, unknown), the Spring Boot evidence of H1, the complete
adapter scan H2 asks for, the existing scanner's caps on a hostile tree, and that no setting VALUE reaches the
record, the journal, a report or a log. Each test fails on the code before (the module did not exist) unless it
says it is a guard."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.advisory import usage as us
from sbmig.advisory.catalog import AdvisoryCatalog
from sbmig.core.models import AdvisoryUsage, CaseType
from sbmig.core.workspace import Workspace

REPO = Path(__file__).resolve().parents[2]
SPEC = AdvisoryCatalog.from_files([REPO / "knowledge/libraries/advisories.yml"]).get("ehcache2").usage
SECRET = "S3cr3t-Example-Value-0xA1"

ADAPTER_JAVA = ("package com.example.cache;\n"
                "import org.springframework.cache.ehcache.EhCacheCacheManager;\n"
                "public class CacheConfig { EhCacheCacheManager m; }\n")
DIRECT_JAVA = ("package com.example.cache;\n"
               "import net.sf.ehcache.CacheManager;\n"
               "public class LocalCache { CacheManager m = CacheManager.create(); }\n")
PLAIN_JAVA = ("package com.example;\n"
              "// net.sf.ehcache and org.springframework.cache.ehcache only in a comment\n"
              "public class App { String s = \"net.sf.ehcache.CacheManager\"; }\n")
ADAPTER_XML = ('<?xml version="1.0" encoding="UTF-8"?>\n<beans xmlns="http://www.springframework.org/schema/beans">\n'
               '  <bean id="cacheManager" class="org.springframework.cache.ehcache.EhCacheCacheManager"/>\n</beans>\n')
EHCACHE_XML = '<ehcache><cache name="orders" maxEntriesLocalHeap="10"/></ehcache>\n'


def tree(tmp_path: Path, files: dict[str, str]) -> Workspace:
    root = tmp_path / "project"
    root.mkdir(parents=True, exist_ok=True)
    (root / "pom.xml").write_text("<project><artifactId>demo</artifactId></project>\n")
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return Workspace(root, tmp_path / "run", "t-run")


def boot_profile(case=CaseType.SPRING_BOOT):
    return SimpleNamespace(case_type=case, services=[])


# ---------------------------------------------------------------------------------------------- the cases
def test_adapter_java_and_xml(tmp_path):
    ws = tree(tmp_path, {"src/main/java/com/example/cache/CacheConfig.java": ADAPTER_JAVA,
                         "src/main/resources/applicationContext.xml": ADAPTER_XML,
                         "src/main/java/com/example/cache/LocalCache.java": DIRECT_JAVA,
                         "src/main/resources/ehcache.xml": EHCACHE_XML})
    u = us.usage_case(ws, SPEC, boot=True)
    assert u.case == "adapter" and not u.incomplete and u.auto_files == []
    assert u.adapter_java == ["src/main/java/com/example/cache/CacheConfig.java"]
    assert u.adapter_xml == ["src/main/resources/applicationContext.xml"]
    assert u.text == ("The project uses Spring's adapter `org.springframework.cache.ehcache`, which Spring 6 removed. "
                      "Java files (do not compile on Spring 6+): `src/main/java/com/example/cache/CacheConfig.java`. "
                      "Spring XML files that use it as a bean class (the application does not start): "
                      "`src/main/resources/applicationContext.xml`. These beans must be replaced.")
    assert u.text_ko.startswith("이 프로젝트는 Spring 6에서 삭제된 어댑터(`org.springframework.cache.ehcache`)를 씁니다. Java 파일")
    assert "Spring XML 파일(이 어댑터를 빈 클래스로 쓰며, 애플리케이션이 시작되지 않습니다): " \
           "`src/main/resources/applicationContext.xml`." in u.text_ko
    assert u.follow_shown


def test_direct(tmp_path):
    ws = tree(tmp_path, {"src/main/java/com/example/cache/LocalCache.java": DIRECT_JAVA,
                         "src/main/java/com/example/App.java": PLAIN_JAVA})
    u = us.usage_case(ws, SPEC, boot=True)
    assert u.case == "direct" and u.library_java == ["src/main/java/com/example/cache/LocalCache.java"]
    assert u.text.startswith("No Java file and no Spring XML bean definition of the project uses Spring's adapter; "
                             "its own files use Ehcache 2 "
                             "(`net.sf.ehcache`) directly: `src/main/java/com/example/cache/LocalCache.java`. "
                             "This migration does not require changing that code")
    assert "Spring Boot" not in u.text and not u.follow_shown
    assert "교체를 권장합니다." in u.text_ko


def test_declared(tmp_path):
    ws = tree(tmp_path, {"src/main/java/com/example/App.java": PLAIN_JAVA})
    u = us.usage_case(ws, SPEC, boot=True)
    assert u.case == "declared" and u.text.startswith("No Java file and no Spring XML bean definition of the project "
                                                      "uses Spring's adapter or Ehcache 2")
    assert "sbmig found nothing in the project's own code to change" in u.text and "바꿀 것은 찾지 못했습니다" in u.text_ko


def test_many_files_and_more(tmp_path):
    ws = tree(tmp_path, {f"src/main/java/com/example/C{i}.java": DIRECT_JAVA for i in range(7)})
    u = us.usage_case(ws, SPEC)
    assert u.counts["library_java"] == 7
    assert "`src/main/java/com/example/C4.java` and 2 more." in u.text
    assert "`src/main/java/com/example/C4.java` 외 2개." in u.text_ko


# ---------------------------------------------------------------------------------------------- H1
def test_boot_with_ehcache_xml_is_never_nothing_to_change(tmp_path):
    ws = tree(tmp_path, {"module/comp-jar/src/main/resources/ehcache.xml": EHCACHE_XML})
    u = us.usage_case(ws, SPEC, boot=True)
    assert u.case == "declared" and u.auto_files == ["module/comp-jar/src/main/resources/ehcache.xml"]
    assert "nothing" not in u.text and "찾지 못했습니다" not in u.text_ko
    assert u.text.startswith("The project was a Spring Boot application as uploaded and has these files: "
                             "`module/comp-jar/src/main/resources/ehcache.xml`. When caching is enabled")
    assert "Spring Boot 3부터는 만들지 않으므로" in u.text_ko


def test_direct_and_boot_file_both_sentences(tmp_path):
    ws = tree(tmp_path, {"src/main/java/com/example/cache/LocalCache.java": DIRECT_JAVA,
                         "src/main/resources/ehcache.xml": EHCACHE_XML})
    u = us.usage_case(ws, SPEC, boot=True)
    assert u.case == "direct" and u.auto_files == ["src/main/resources/ehcache.xml"]
    assert u.text.index("This migration does not require") < u.text.index("Spring Boot 2 builds")


def test_not_a_boot_application_gets_no_auto_sentence(tmp_path):
    ws = tree(tmp_path, {"src/main/resources/ehcache.xml": EHCACHE_XML})
    u = us.usage_case(ws, SPEC, boot=us.boot_app(boot_profile(CaseType.SPRING_LEGACY)))
    assert u.case == "declared" and u.auto_files == [] and "Spring Boot" not in u.text


def test_ehcache_xml_outside_a_classpath_folder_is_no_evidence(tmp_path):
    ws = tree(tmp_path, {"docs/ehcache.xml": EHCACHE_XML, "src/main/resources/conf/ehcache.xml": EHCACHE_XML})
    assert us.usage_case(ws, SPEC, boot=True).auto_files == []


def test_boot_app_rule():
    assert us.boot_app(boot_profile())
    assert not us.boot_app(boot_profile(CaseType.SPRING_LEGACY))
    assert not us.boot_app(boot_profile(), flags=["framework-converted"])
    assert not us.boot_app(boot_profile(), flags=["aborted:convert-failed"])
    msa = SimpleNamespace(case_type=CaseType.MSA, services=[SimpleNamespace(case_type=CaseType.SPRING_BOOT)])
    assert us.boot_app(msa)
    assert not us.boot_app(SimpleNamespace(case_type=CaseType.MSA, services=[]))


@pytest.mark.parametrize("name,text", [
    ("src/main/resources/application.properties",
     f"spring.cache.ehcache.config=classpath:conf/{SECRET}.xml\nexample.password={SECRET}\n"),
    ("src/main/resources/config/application-prod.yml",
     f"spring:\n  cache:\n    ehcache:\n      config: classpath:{SECRET}.xml\nexample:\n  password: {SECRET}\n"),
])
def test_settings_key_names_only_no_value_anywhere(tmp_path, caplog, name, text):
    from sbmig.core.models import AdvisoryFinding
    from sbmig.report import render_markdown

    from .eg_samples import ehcache, report
    caplog.set_level(logging.DEBUG)
    ws = tree(tmp_path, {name: text})
    f = ehcache()
    cat = SimpleNamespace(get=lambda _id: SimpleNamespace(usage=SPEC))
    records = us.apply_usage([f], ws, None, boot_profile(), catalog=cat)
    assert f.usage.case == "declared" and f.usage.auto_files == [name]
    ws.journal({"event": "advisory_usage", "advisories": records})
    r = report([f])
    written = [f.usage.model_dump_json(), json.dumps(records), r.model_dump_json(), render_markdown(r, "en"),
               render_markdown(r, "ko"), caplog.text]
    written += [p.read_text(encoding="utf-8", errors="replace") for p in (tmp_path / "run").rglob("*") if p.is_file()]
    assert all(SECRET not in w for w in written)
    assert isinstance(f, AdvisoryFinding)


def test_a_key_outside_the_list_is_no_evidence(tmp_path):
    ws = tree(tmp_path, {"src/main/resources/application.properties": "spring.cache.type=simple\n"})
    assert us.usage_case(ws, SPEC, boot=True).auto_files == []


# ---------------------------------------------------------------------------------------------- G3 / H2
def _fake_scanner(monkeypatch, results: dict):
    from sbmig.analyze import framework_libs as fl
    monkeypatch.setattr(fl, "adapter_uses", lambda ws, pkg, **kw: results[pkg])


def test_adapter_scan_incomplete_with_library_hit_is_unknown_with_files(tmp_path, monkeypatch):
    from sbmig.analyze.framework_libs import AdapterUse
    ws = tree(tmp_path, {})
    _fake_scanner(monkeypatch, {SPEC.adapter_package: AdapterUse(incomplete="file-cap"),
                                SPEC.library_package: AdapterUse(java=["src/main/java/a/LocalCache.java"])})
    u = us.usage_case(ws, SPEC, boot=True)
    assert u.case == "unknown" and u.follow_shown and u.incomplete == "file-cap"
    assert u.text == ("Not every file of the project could be read, so how the project uses Ehcache 2 could not be "
                      "told. Files that use Ehcache 2 (`net.sf.ehcache`) directly: `src/main/java/a/LocalCache.java`.")
    assert "uses Spring's adapter" not in u.text
    assert u.text_ko.endswith("Ehcache 2(`net.sf.ehcache`)를 직접 쓰는 파일: `src/main/java/a/LocalCache.java`.")


def test_incomplete_and_nothing_found_is_unknown(tmp_path, monkeypatch):
    from sbmig.analyze.framework_libs import AdapterUse
    ws = tree(tmp_path, {})
    _fake_scanner(monkeypatch, {SPEC.adapter_package: AdapterUse(incomplete="too-large"),
                                SPEC.library_package: AdapterUse(incomplete="too-large")})
    u = us.usage_case(ws, SPEC)
    assert u.case == "unknown" and "no file" not in u.text.lower() and "Files that use" not in u.text
    assert u.text_ko == "프로젝트의 모든 파일을 읽지 못해, 이 프로젝트가 Ehcache 2를 어떻게 쓰는지는 확인하지 못했습니다."


def test_library_scan_incomplete_never_declared(tmp_path, monkeypatch):
    from sbmig.analyze.framework_libs import AdapterUse
    ws = tree(tmp_path, {})
    _fake_scanner(monkeypatch, {SPEC.adapter_package: AdapterUse(), SPEC.library_package: AdapterUse(incomplete="x")})
    assert us.usage_case(ws, SPEC).case == "unknown"


def test_incomplete_and_found_adds_partial(tmp_path, monkeypatch):
    from sbmig.analyze.framework_libs import AdapterUse
    ws = tree(tmp_path, {})
    _fake_scanner(monkeypatch, {SPEC.adapter_package: AdapterUse(xml=["ctx.xml"], incomplete="file-cap"),
                                SPEC.library_package: AdapterUse()})
    u = us.usage_case(ws, SPEC)
    assert u.case == "adapter" and u.text.endswith("These beans must be replaced. Not every file of the project "
                                                   "could be checked.")
    assert u.text_ko.endswith("프로젝트의 모든 파일을 확인하지는 못했습니다.")


def test_direct_with_incomplete_library_scan_adds_partial(tmp_path, monkeypatch):
    from sbmig.analyze.framework_libs import AdapterUse
    ws = tree(tmp_path, {})
    _fake_scanner(monkeypatch, {SPEC.adapter_package: AdapterUse(),
                                SPEC.library_package: AdapterUse(java=["A.java"], incomplete="byte-cap")})
    u = us.usage_case(ws, SPEC)
    assert u.case == "direct" and u.text.endswith("Not every file of the project could be checked.")


def test_as_left_sentence(tmp_path):
    ws = tree(tmp_path, {"src/main/java/com/example/cache/LocalCache.java": DIRECT_JAVA})
    u = us.usage_case(ws, SPEC, as_left=True)
    assert u.as_left and u.text.endswith("The run stopped, so the files were checked as it left them.")
    assert u.text_ko.endswith("실행이 중간에 멈춰, 파일은 멈춘 때의 상태로 확인했습니다.")


# ---------------------------------------------------------------------------------------------- hostile trees
def test_real_caps_make_the_scan_incomplete(tmp_path):
    ws = tree(tmp_path, {f"src/main/java/com/example/C{i}.java": PLAIN_JAVA for i in range(3)})
    u = us.usage_case(ws, SPEC, max_files=1)
    assert u.case == "unknown" and "file-cap" in u.incomplete


def test_links_are_not_evidence(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Evil.java").write_text(ADAPTER_JAVA)
    (outside / "ehcache.xml").write_text(EHCACHE_XML)
    ws = tree(tmp_path, {"src/main/java/com/example/App.java": PLAIN_JAVA})
    os.symlink(outside / "Evil.java", Path(ws.root) / "src/main/java/com/example/Evil.java")
    os.makedirs(Path(ws.root) / "src/main/resources")
    os.symlink(outside / "ehcache.xml", Path(ws.root) / "src/main/resources/ehcache.xml")
    u = us.usage_case(ws, SPEC, boot=True)
    assert u.case != "adapter" and u.adapter_java == [] and u.auto_files == []


def test_unreadable_tree_gives_no_record(tmp_path):
    ws = Workspace(tmp_path / "missing", tmp_path / "run", "t-run")
    assert us.usage_case(ws, SPEC) is None


def test_scanner_error_gives_no_record(tmp_path, monkeypatch):
    from sbmig.analyze import framework_libs as fl

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(fl, "adapter_uses", boom)
    assert us.usage_case(tree(tmp_path, {}), SPEC) is None


def test_record_keeps_at_most_the_cap(tmp_path, monkeypatch):
    from sbmig.analyze.framework_libs import AdapterUse
    from sbmig.core.models import USAGE_FILES_KEPT
    _fake_scanner(monkeypatch, {SPEC.adapter_package: AdapterUse(),
                                SPEC.library_package: AdapterUse(java=[f"C{i}.java" for i in range(80)])})
    u = us.usage_case(tree(tmp_path, {}), SPEC)
    assert len(u.library_java) == USAGE_FILES_KEPT and u.counts["library_java"] == 80
    assert u.text == AdvisoryUsage.model_validate_json(u.model_dump_json()).text
    assert "and 75 more" in u.text
    # rendered again from the stored record (50 paths kept) the number is still the scan's count
    assert us.usage_text(AdvisoryUsage.model_validate_json(u.model_dump_json()), SPEC) == u.text


# ---------------------------------------------------------------------------------------------- K1 (review 1)
def test_too_large_settings_file_under_spring_boot_is_unknown(tmp_path):
    """A settings file over the read cap may hold the key: never `declared`."""
    big = "# filler line for the size cap of the settings reader\n" * 90000 + "spring.cache.ehcache.config=x\n"
    assert len(big) > 4096 * 1024
    ws = tree(tmp_path, {"src/main/resources/application.properties": big})
    u = us.usage_case(ws, SPEC, boot=True)
    assert u.case == "unknown" and "too-large" in u.incomplete
    assert "found nothing" not in u.text and u.auto_files == []


def test_settings_file_cap_under_spring_boot_is_unknown(tmp_path, monkeypatch):
    monkeypatch.setattr(us, "AUTO_MAX_FILES", 1)
    ws = tree(tmp_path, {"src/main/resources/application.properties": "server.port=8080\n",
                         "src/main/resources/application-dev.properties": "server.port=8081\n"})
    u = us.usage_case(ws, SPEC, boot=True)
    assert u.case == "unknown" and "file-cap" in u.incomplete


def test_settings_file_outside_a_classpath_folder_is_no_evidence(tmp_path):
    ws = tree(tmp_path, {"config/application.properties": "spring.cache.ehcache.config=classpath:x.xml\n"})
    u = us.usage_case(ws, SPEC, boot=True)
    assert u.case == "declared" and u.auto_files == []


# ---------------------------------------------------------------------------------------------- K2
@pytest.mark.parametrize("version,boot", [("2.7.18", True), ("2.3.12.RELEASE", True), ("1.5.22.RELEASE", True),
                                          ("3.2.0", False), ("4.1.0", False), (None, True), ("", True),
                                          ("${spring-boot.version}", True)])
def test_boot_version_rule(version, boot):
    assert us.boot_app(SimpleNamespace(case_type=CaseType.SPRING_BOOT, services=[], spring_boot_version=version)) \
        is boot


def test_msa_service_under_the_same_rule():
    svc = lambda v: SimpleNamespace(case_type=CaseType.SPRING_BOOT, spring_boot_version=v)  # noqa: E731
    assert not us.boot_app(SimpleNamespace(case_type=CaseType.MSA, services=[svc("3.1.0"), svc("3.3.1")]))
    assert us.boot_app(SimpleNamespace(case_type=CaseType.MSA, services=[svc("3.1.0"), svc("2.7.18")]))
    assert us.boot_app(SimpleNamespace(case_type=CaseType.MSA, services=[svc(None)]))


def _boot_tree(tmp_path, version_xml: str):
    pom = ('<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
           '<parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>'
           f'<version>{version_xml}</version></parent><groupId>com.example</groupId><artifactId>demo</artifactId>'
           '<version>1.0</version><dependencies><dependency><groupId>org.springframework.boot</groupId>'
           '<artifactId>spring-boot-starter-web</artifactId></dependency></dependencies></project>\n')
    ws = tree(tmp_path, {"src/main/java/com/example/App.java":
                         "package com.example;\n@org.springframework.boot.autoconfigure.SpringBootApplication\n"
                         "public class App {}\n",
                         "src/main/resources/ehcache.xml": EHCACHE_XML})
    (Path(ws.root) / "pom.xml").write_text(pom)
    return ws


@pytest.mark.parametrize("version_xml,auto", [("3.2.0", False), ("2.7.18", True), ("${boot.version}", True)])
def test_boot_line_as_uploaded_from_the_real_analysis(tmp_path, cfg, version_xml, auto):
    """The version is `ProjectProfile.spring_boot_version` from `analyze_project`; an unresolved property
    expression is stored as None (unknown), which keeps the `auto` sentence (doubt)."""
    from sbmig.analyze import analyze_project
    from sbmig.core.models import AdvisoryFinding  # noqa: F401
    from .eg_samples import ehcache
    ws = _boot_tree(tmp_path, version_xml)
    prof = analyze_project(ws, cfg)
    assert prof.case_type == CaseType.SPRING_BOOT
    assert prof.spring_boot_version == (None if version_xml.startswith("$") else version_xml)
    f = ehcache()
    us.apply_usage([f], ws, cfg, prof)
    assert f.usage.case == "declared" and bool(f.usage.auto_files) is auto
    assert ("Spring Boot 2 builds" in f.usage.text) is auto
    assert ("found nothing in the project's own code" in f.usage.text) is not auto


# ---------------------------------------------------------------------------------------------- K3 (b)
A = "org.springframework.cache.ehcache"
NS = 'xmlns="http://www.springframework.org/schema/beans"'
MENTIONS = {
    "kotlin": ("src/main/kotlin/com/example/C.kt", f"package com.example\nimport {A}.EhCacheCacheManager\n"),
    "groovy": ("src/main/groovy/com/example/C.groovy", f"package com.example\nimport {A}.EhCacheCacheManager\n"),
    "xml-malformed": ("src/main/resources/ctx.xml", f'<beans {NS}><bean id="c" class="{A}.EhCacheCacheManager"></beans>'),
    "xml-root-not-beans": ("src/main/resources/sec.xml",
                           '<http xmlns="http://www.springframework.org/schema/security" '
                           'xmlns:beans="http://www.springframework.org/schema/beans">'
                           f'<beans:bean id="c" class="{A}.EhCacheCacheManager"/></http>'),
    "xml-value": ("src/main/resources/ctx.xml",
                  f'<beans {NS}><bean class="org.springframework.beans.factory.config.MethodInvokingFactoryBean">'
                  f'<property name="targetClass" value="{A}.EhCacheManagerUtils"/></bean></beans>'),
    "spring-factories": ("src/main/resources/META-INF/spring.factories",
                         f"org.springframework.boot.autoconfigure.EnableAutoConfiguration={A}.EhCacheCacheManager\n"),
}


@pytest.mark.parametrize("shape", sorted(MENTIONS))
def test_a_name_the_precise_scan_cannot_read_is_doubt(tmp_path, shape):
    rel, text = MENTIONS[shape]
    ws = tree(tmp_path, {rel: text, "src/main/java/com/example/cache/LocalCache.java": DIRECT_JAVA})
    u = us.usage_case(ws, SPEC, boot=True)
    assert u.case == "unknown" and u.mention_files == [rel] and u.follow_shown
    assert "adapter-mentioned" in u.incomplete.split(",") and u.counts["mention_files"] == 1
    assert u.text == (f"These files name Spring's adapter (`org.springframework.cache.ehcache`), but sbmig could not "
                      f"read it there as Java code or as a Spring XML bean class: `{rel}`. Check them: a use of the "
                      "adapter there must be replaced. Files that use Ehcache 2 (`net.sf.ehcache`) directly: "
                      "`src/main/java/com/example/cache/LocalCache.java`.")
    assert "Not every file" not in u.text and "could not be told" not in u.text
    assert u.text_ko.startswith("다음 파일에 Spring 어댑터(`org.springframework.cache.ehcache`) 이름이 있지만")


def test_an_xml_comment_only_stays_as_read(tmp_path):
    ws = tree(tmp_path, {"src/main/resources/ctx.xml":
                         f'<beans {NS}><!-- <bean class="{A}.EhCacheCacheManager"/> --></beans>'})
    u = us.usage_case(ws, SPEC)
    assert u.case == "declared" and u.mention_files == []


def test_a_java_file_is_never_read_by_the_coarse_pass(tmp_path):
    ws = tree(tmp_path, {"src/main/java/com/example/App.java": PLAIN_JAVA})
    assert us.usage_case(ws, SPEC).case == "declared"


def test_adapter_case_is_unchanged_by_the_pass(tmp_path):
    ws = tree(tmp_path, {"src/main/java/com/example/cache/CacheConfig.java": ADAPTER_JAVA,
                         MENTIONS["kotlin"][0]: MENTIONS["kotlin"][1]})
    u = us.usage_case(ws, SPEC)
    assert u.case == "adapter" and u.mention_files == [] and "sbmig could not read it" not in u.text


def test_mention_cap_that_found_nothing_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(us, "MENTION_MAX_FILES", 0)
    ws = tree(tmp_path, {MENTIONS["xml-value"][0]: MENTIONS["xml-value"][1]})
    u = us.usage_case(ws, SPEC)
    assert u.case == "declared" and u.mention_files == [] and u.mention_incomplete == "file-cap"
    assert "Not every file" not in u.text


def test_mention_through_a_link_is_not_read(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "C.kt").write_text(MENTIONS["kotlin"][1])
    ws = tree(tmp_path, {"src/main/java/com/example/App.java": PLAIN_JAVA})
    os.makedirs(Path(ws.root) / "src/main/kotlin")
    os.symlink(outside / "C.kt", Path(ws.root) / "src/main/kotlin/C.kt")
    assert us.usage_case(ws, SPEC).case == "declared"


def test_unterminated_comments_are_linear(tmp_path):
    import time
    body = ("<!-- " + A + " ") * (5 * 1024 * 1024 // (len(A) + 6))
    ws = tree(tmp_path, {"src/main/resources/huge.xml": "<beans>" + body})
    t0 = time.monotonic()
    u = us.usage_case(ws, SPEC)
    assert time.monotonic() - t0 < 10
    assert u.mention_files == []
    t0 = time.monotonic()
    assert not us.outside_xml_comments(("<!--" + "x" * 5_000_000).encode(), A.encode())
    assert us.outside_xml_comments(b"<!-- a --> " + A.encode(), A.encode())
    assert time.monotonic() - t0 < 2


def test_the_pass_never_raises(tmp_path, monkeypatch):
    import sbmig.fwupgrade.contextxml as cx

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(cx, "read_xml_bytes", boom)
    ws = tree(tmp_path, {MENTIONS["xml-value"][0]: MENTIONS["xml-value"][1]})
    files, why = us.mention_scan(ws, SPEC)
    assert files == [] and why == "error:RuntimeError"


def test_mention_is_journaled_with_its_reason(tmp_path):
    from .eg_samples import ehcache
    ws = tree(tmp_path, {MENTIONS["groovy"][0]: MENTIONS["groovy"][1]})
    f = ehcache()
    cat = SimpleNamespace(get=lambda _id: SimpleNamespace(usage=SPEC))
    rec = us.apply_usage([f], ws, None, boot_profile(), catalog=cat)[0]
    assert rec["case"] == "unknown" and rec["mention_files"] == 1 and "adapter-mentioned" in rec["incomplete"]
    assert "groovy" not in json.dumps(rec)                                      # counts only, no path


# ---------------------------------------------------------------------------------------------- K5
def test_capped_scan_says_and_more_without_a_number(tmp_path, monkeypatch):
    from sbmig.analyze.framework_libs import AdapterUse
    _fake_scanner(monkeypatch, {SPEC.adapter_package: AdapterUse(),
                                SPEC.library_package: AdapterUse(java=[f"C{i:02d}.java" for i in range(40)],
                                                                 incomplete="file-cap")})
    u = us.usage_case(tree(tmp_path, {}), SPEC)
    assert u.case == "direct" and u.capped == ["library"]
    assert "`C04.java` and more." in u.text and not any(f"and {n} more" in u.text for n in range(1, 100))
    assert "`C04.java` 등." in u.text_ko and "외" not in u.text_ko


def test_capped_unknown_list(tmp_path, monkeypatch):
    from sbmig.analyze.framework_libs import AdapterUse
    _fake_scanner(monkeypatch, {SPEC.adapter_package: AdapterUse(incomplete="byte-cap"),
                                SPEC.library_package: AdapterUse(java=["A.java"], incomplete="byte-cap")})
    u = us.usage_case(tree(tmp_path, {}), SPEC)
    assert u.case == "unknown" and u.text.endswith("`A.java` and more.") and u.text_ko.endswith("`A.java` 등.")


# ---------------------------------------------------------------------------------------------- M1 / M2 (review 2)
def test_a_comment_opener_inside_cdata_hides_nothing(tmp_path):
    xml = f'<x><v><![CDATA[ <!-- ]]></v><y class="{A}.X"/><!-- --></x>'
    ws = tree(tmp_path, {"src/main/resources/odd.xml": xml})
    u = us.usage_case(ws, SPEC)
    assert u.case == "unknown" and u.mention_files == ["src/main/resources/odd.xml"]


def test_cdata_inside_a_real_comment_stays_a_comment(tmp_path):
    ws = tree(tmp_path, {"src/main/resources/odd.xml": f"<x><!-- <![CDATA[ {A}.X ]]> --></x>"})
    assert us.usage_case(ws, SPEC).case == "declared"
    assert us.outside_xml_comments(f"<![CDATA[ {A}".encode(), A.encode())        # unterminated CDATA is text


def test_adapter_scan_incomplete_with_a_mention_says_the_mention_and_partial(tmp_path, monkeypatch):
    from sbmig.analyze.framework_libs import AdapterUse
    ws = tree(tmp_path, {MENTIONS["kotlin"][0]: MENTIONS["kotlin"][1]})
    _fake_scanner(monkeypatch, {SPEC.adapter_package: AdapterUse(incomplete="file-cap"),
                                SPEC.library_package: AdapterUse()})
    u = us.usage_case(ws, SPEC)
    assert u.case == "unknown" and u.mention_files == [MENTIONS["kotlin"][0]]
    assert u.text.startswith("These files name Spring's adapter")
    assert u.text.endswith("Not every file of the project could be checked.") and "could not be told" not in u.text
    assert u.incomplete.split(",") == ["adapter-mentioned", "file-cap"]        # the record says why, mention first


def test_mention_byte_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(us, "MENTION_MAX_BYTES", 10)
    ws = tree(tmp_path, {MENTIONS["xml-value"][0]: MENTIONS["xml-value"][1]})
    u = us.usage_case(ws, SPEC)
    assert u.case == "declared" and u.mention_files == [] and u.mention_incomplete == "byte-cap"


def test_mention_too_large_is_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(us, "MENTION_FILE_KB", 1)
    ws = tree(tmp_path, {"src/main/resources/big.xml": "<x>" + " " * 2048 + f'<y v="{A}.X"/></x>'})
    u = us.usage_case(ws, SPEC)
    assert u.case == "declared" and u.mention_files == [] and u.mention_incomplete == "too-large"


def test_comment_opener_with_arrow_does_not_close_itself(tmp_path):
    assert not us.outside_xml_comments(f"<!--> {A}.X -->".encode(), A.encode())
    ws = tree(tmp_path, {"src/main/resources/odd.xml": f"<x><!--> {A}.X --></x>"})
    assert us.usage_case(ws, SPEC).case == "declared"


def test_a_mention_globs_file_is_not_filtered_by_comments(tmp_path):
    ws = tree(tmp_path, {"src/main/resources/META-INF/spring.factories": f"# <!-- {A}.EhCacheCacheManager -->\n"})
    u = us.usage_case(ws, SPEC)
    assert u.case == "unknown" and u.mention_files == ["src/main/resources/META-INF/spring.factories"]


def test_the_pass_never_reads_java_even_if_a_glob_asked(tmp_path):
    """Belt and braces behind the validation: a spec that slipped `*.java` past it still reads no Java file."""
    spec = SPEC.model_copy(update={"mention_globs": ["*.java"]})
    ws = tree(tmp_path, {"src/main/java/com/example/App.java": PLAIN_JAVA})
    assert us.mention_scan(ws, spec) == ([], "")
