"""ConvertOptions.force (docs/INTERFACES.md "v2.1z-dq", part 1): a tree without service XML and SQL file is converted
when forced, a tree with nothing to carry is not, a tree with framework files gives the same bytes either way, and a
forced tree without mapper and datasource gets no database starters."""
from __future__ import annotations

import hashlib
import shutil

from test_chain import OVERLAY, _project

from sbmig.fwconvert import pipeline
from sbmig.fwconvert.model import ConvertOptions
from sbmig.fwconvert.pipeline import convert_project, recarry
from sbmig.fwconvert.rules import load_rules
from sbmig.fwconvert.skeleton import JDBC_STARTER, MYBATIS_STARTER

RULES = load_rules("Example", OVERLAY)
BOOT = "shopProject-boot"
STORE = "shopProject-store"
MAPPER = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE mapper PUBLIC "-//mybatis.org//DTD Mapper 3.0//EN" "http://mybatis.org/dtd/mybatis-3-mapper.dtd">
<mapper namespace="com.example.shop.notice">
  <select id="selectNotices" resultType="map">SELECT NOTICE_ID FROM TB_NOTICE</select>
</mapper>
"""
DATASOURCE = """<?xml version="1.0" encoding="UTF-8"?>
<beans xmlns="http://www.springframework.org/schema/beans">
  <bean id="dataSource" class="org.apache.commons.dbcp2.BasicDataSource">
    <property name="driverClassName" value="org.h2.Driver"/>
    <property name="url" value="jdbc:h2:mem:shop"/>
  </bean>
</beans>
"""


def _options(**kw) -> ConvertOptions:
    base = {"source_name": "sample-shop-clean.zip", "domain": "d1", "boot_version": "4.1.0",
            "versions": {MYBATIS_STARTER: "4.1.0"}, "jdbc_drivers": {"h2": "com.h2database:h2"}}
    base.update(kw)
    return ConvertOptions(**base)


def _write(root, files: dict[str, str]):
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def _plain(root):
    """A framework-style tree with pages and own classes but no service XML and no SQL file."""
    return _write(root, {
        "pom.xml": "<project><groupId>com.example.shop</groupId><artifactId>shop</artifactId>"
                   "<version>1</version></project>",
        "src/main/java/com/example/shop/util/PriceUtil.java":
            "package com.example.shop.util;\npublic class PriceUtil { }\n",
        "WebContent/WEB-INF/jsp/shop/list.jsp": "<html>list</html>\n",
        "WebContent/WEB-INF/web.xml": "<web-app/>\n",
        "WebContent/css/shop.css": "body{}\n",
    })


def _digest(root) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(p.relative_to(root).as_posix().encode() + b"\0" + p.read_bytes())
    return h.hexdigest()


def test_a_forced_tree_without_framework_files_is_converted(tmp_path):
    src = _plain(tmp_path / "src")
    out = tmp_path / "out"
    assert not convert_project(src, out, RULES, _options()).converted and not out.exists()
    res = convert_project(src, out, RULES, _options(force=True, carry_own=True))
    assert res.converted and res.forced and res.errors == []
    assert res.counts["services"] == 0 and res.counts["mappers"] == 0 and res.counts["statements"] == 0
    assert res.counts["jsp"] == 1 and res.counts["static"] == 1
    assert not any("service" in s.lower() or "mapper" in s.lower() for s in res.skipped)
    assert not any(q.component.startswith(("service", "mapper")) for q in res.queue)
    assert (out / BOOT / "src/main/java/com/example/shop/util/PriceUtil.java").is_file()
    assert (out / "pom.xml").is_file() and (out / BOOT / "pom.xml").is_file()


def test_force_on_a_tree_with_framework_files_changes_nothing(tmp_path):
    src = tmp_path / "src"
    _project(src)
    off = convert_project(src, tmp_path / "off", RULES, _options())
    on = convert_project(src, tmp_path / "on", RULES, _options(force=True))
    assert off.converted and on.converted and not on.forced and not off.forced
    assert _digest(tmp_path / "off") == _digest(tmp_path / "on")
    assert (off.counts, off.errors, off.skipped, off.unexposed) == (on.counts, on.errors, on.skipped, on.unexposed)


def test_nothing_to_carry_leaves_the_output_untouched(tmp_path):
    src = _write(tmp_path / "src", {
        "DB/schema.sql": "create table t(id int);\n",
        "STATIC/readme.txt": "x\n",
        "pom.xml": "<project><artifactId>a</artifactId></project>",
        "src/test/java/com/example/ATest.java": "package com.example;\nclass ATest {}\n",
        "target/classes/com/example/B.java": "package com.example;\nclass B {}\n",
    })
    out = tmp_path / "out"
    res = convert_project(src, out, RULES, _options(force=True, carry_own=True))
    assert not res.converted and not res.forced and not out.exists()
    out.mkdir()
    assert not convert_project(src, out, RULES, _options(force=True)).converted
    assert list(out.iterdir()) == []


def test_a_java_file_alone_or_a_page_alone_is_something_to_carry(tmp_path):
    java = _write(tmp_path / "java", {"lib/com/example/A.java": "package com.example;\nclass A {}\n"})
    page = _write(tmp_path / "page", {"web/index.jsp": "<html/>\n"})
    assert convert_project(java, tmp_path / "o1", RULES, _options(force=True)).converted
    assert convert_project(page, tmp_path / "o2", RULES, _options(force=True)).converted


def test_forced_without_mapper_and_datasource_has_no_database_starters(tmp_path):
    src = _plain(tmp_path / "src")
    res = convert_project(src, tmp_path / "out", RULES, _options(force=True))
    assert res.forced
    boot = (tmp_path / "out" / BOOT / "pom.xml").read_text(encoding="utf-8")
    store = (tmp_path / "out" / STORE / "pom.xml").read_text(encoding="utf-8")
    for ga in (JDBC_STARTER, MYBATIS_STARTER):
        assert f"<artifactId>{ga.split(':')[1]}</artifactId>" not in boot + store
    assert "spring-boot-starter-webmvc" in boot


def test_forced_with_a_mapper_or_a_datasource_keeps_the_database_starters(tmp_path):
    for name, extra in (("m", {"src/main/resources/mybatis/notice-mapper.xml": MAPPER}),
                        ("d", {"src/main/resources/applicationContext.xml": DATASOURCE})):
        src = _write(_plain(tmp_path / f"src-{name}"), extra)
        res = convert_project(src, tmp_path / f"out-{name}", RULES, _options(force=True))
        assert res.forced, name
        boot = (tmp_path / f"out-{name}" / BOOT / "pom.xml").read_text(encoding="utf-8")
        assert "<artifactId>spring-boot-starter-jdbc</artifactId>" in boot, name
        assert "<artifactId>mybatis-spring-boot-starter</artifactId>" in boot, name


def test_recarry_follows_force(tmp_path):
    src = _plain(tmp_path / "src")
    rec = recarry(src, RULES, _options(carry_own=True), scratch=tmp_path / "s1")
    assert rec.errors == ["recarry: nothing to convert in the tree"]
    rec = recarry(src, RULES, _options(carry_own=True, force=True), scratch=tmp_path / "s2")
    assert rec.errors == [] and rec.result.converted and rec.result.forced
    assert "com.example.shop.util.PriceUtil" in rec.result.own.carried
    assert not (tmp_path / "s2").exists()
    # the skeleton of recarry is the one convert_project writes
    res = convert_project(src, tmp_path / "out", RULES, _options(carry_own=True, force=True))
    for f in rec.skeleton:
        assert (tmp_path / "out" / f.path).read_text(encoding="utf-8") == f.text, f.path
    assert res.forced


def test_recarry_with_nothing_to_carry_fails(tmp_path):
    src = _write(tmp_path / "src", {"DB/a.sql": "x\n"})
    rec = recarry(src, RULES, _options(carry_own=True, force=True), scratch=tmp_path / "s")
    assert rec.errors == ["recarry: nothing to convert in the tree"] and not rec.result.converted


def test_force_skips_the_content_check(tmp_path, monkeypatch):
    src = _plain(tmp_path / "src")
    calls = []
    monkeypatch.setattr(pipeline, "has_convertible", lambda root, rules: calls.append(root) or False)
    assert convert_project(src, tmp_path / "out", RULES, _options(force=True)).converted
    assert calls == []
    shutil.rmtree(tmp_path / "out")
    assert not convert_project(src, tmp_path / "out", RULES, _options()).converted and calls


# ---- 미리 보기용 판단 -----------------------------------------------------------------------


def _trees(tmp_path) -> dict[str, object]:
    conv = tmp_path / "convertible"
    _project(conv)
    return {
        "convertible": conv,
        "no-framework-files": _plain(tmp_path / "plain"),
        "named-like-framework-files": _write(tmp_path / "named", {
            "src/main/resources/sql/a.example_sql": "<not-a-query-map/>",
            "src/main/resources/service/a-service.xml": "<beans/>",
            "WebContent/index.jsp": "<p/>"}),
        "nothing-to-carry": _write(tmp_path / "nothing", {
            "DB/schema.sql": "x\n", "src/test/java/com/x/T.java": "package com.x;\nclass T {}\n"}),
        "only-unreadable-framework-files": _write(tmp_path / "only", {
            "src/main/resources/sql/a.example_sql": "<not-a-query-map/>"}),
    }


def test_nothing_to_carry_follows_the_forced_conversion(tmp_path):
    expected = {"convertible": False, "no-framework-files": False, "named-like-framework-files": False,
                "nothing-to-carry": True, "only-unreadable-framework-files": True}
    for name, root in _trees(tmp_path).items():
        before = _digest(root)
        answer = pipeline.nothing_to_carry(root, RULES)
        assert answer is expected[name], name
        assert _digest(root) == before, name                     # writes nothing
        res = convert_project(root, tmp_path / f"out-{name}", RULES, _options(force=True))
        assert res.converted is (not answer), name


def test_nothing_to_carry_never_raises(tmp_path, monkeypatch):
    assert pipeline.nothing_to_carry(tmp_path / "missing", RULES) is False
    src = _write(tmp_path / "s", {"DB/a.sql": "x\n"})

    def boom(*a, **k):
        raise RuntimeError("inventory failed")
    monkeypatch.setattr(pipeline, "scan_tree", boom)
    assert pipeline.nothing_to_carry(src, RULES) is False
