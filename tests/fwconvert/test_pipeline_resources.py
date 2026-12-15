"""The other classpath files inside convert_project (docs/INTERFACES.md "v2.1z-ec"): the company shape (no root pom,
a web module whose pom sets `<sourceDirectory>src</sourceDirectory>`, files beside the packages, a build-output copy in
`WEB-INF/classes`), the files on disk byte for byte, what the converters read left out, and the record."""
from __future__ import annotations

import json

from sbmig.core.models import ConversionInfo
from sbmig.fwconvert import rescarry
from sbmig.fwconvert.model import ConvertOptions
from sbmig.fwconvert.pipeline import convert_project
from sbmig.fwconvert.rules import load_rules
from sbmig.loop.convert import apply_carry, carry_record

RULES = load_rules("Example", {"naming": {"package_root": "com.example.parcel", "domains": [], "default_domain": ""}})
MARKER = "example-secret-marker-41c2"
CTX = """<?xml version="1.0" encoding="UTF-8"?>
<beans xmlns="http://www.springframework.org/schema/beans">
  <bean id="codes" class="com.example.parcel.CodeTable"/>
  <bean id="cacheManager" class="com.example.fw.cache.ExampleCacheManager"/>
</beans>
"""
WEB = """<?xml version="1.0" encoding="UTF-8"?>
<web-app>
  <context-param><param-name>contextConfigLocation</param-name>
    <param-value>classpath:context-main.xml classpath:context-more.xml</param-value></context-param>
  <listener><listener-class>org.springframework.web.context.ContextLoaderListener</listener-class></listener>
</web-app>
"""
FILES: dict[str, str | bytes] = {
    "APP/pom.xml": "<project><modelVersion>4.0.0</modelVersion><groupId>com.example.parcel</groupId>"
                   "<artifactId>parcelApp</artifactId><version>1</version><packaging>pom</packaging>"
                   "<modules><module>../DEV</module></modules></project>",
    "DEV/pom.xml": "<project><modelVersion>4.0.0</modelVersion><groupId>com.example.parcel</groupId>"
                   "<artifactId>parcel-web</artifactId><version>1</version><packaging>war</packaging>"
                   "<build><sourceDirectory>src</sourceDirectory></build></project>",
    "DEV/src/com/example/parcel/CodeTable.java": "package com.example.parcel;\npublic class CodeTable { }\n",
    "DEV/src/context-main.xml": CTX,
    "DEV/src/context-more.xml": CTX.replace('id="codes"', 'id="codes2"').replace(
        '  <bean id="cacheManager" class="com.example.fw.cache.ExampleCacheManager"/>\n', ""),
    "DEV/src/ehcache.xml": "<ehcache><cache name=\"exampleParcelCache\"/></ehcache>\r\n",
    "DEV/src/logback.xml": "<configuration/>\n",
    "DEV/src/codes.properties": "code.N=일반\n".encode("cp949"),
    "DEV/src/rules/parcel-rules.xml": "<rules/>\n",
    "DEV/src/application.properties": f"example.secret={MARKER}\n",
    "DEV/src/mybatis/notice-mapper.xml": '<mapper namespace="notice"><select id="a">SELECT 1</select></mapper>',
    "DEV/src/service/parcel-service.xml": "<service/>",
    "DEV/WebContent/WEB-INF/web.xml": WEB,
    "DEV/WebContent/WEB-INF/classes/com/example/parcel/CodeTable.class": b"\xca\xfe\xba\xbe",
    "DEV/WebContent/WEB-INF/classes/ehcache.xml": "<ehcache><cache name=\"exampleParcelCache\"/></ehcache>\r\n",
    "DEV/WebContent/WEB-INF/classes/logback.xml": "<configuration><!-- stale copy --></configuration>\n",
    "DEV/WebContent/WEB-INF/jsp/parcel/list.jsp": "<html>list</html>\n",
    "DEV/WebContent/css/parcel.css": "body{}\n",
}


def _tree(root):
    for rel, body in FILES.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body if isinstance(body, bytes) else body.encode("utf-8"))
    return root


def _options() -> ConvertOptions:
    return ConvertOptions(source_name="parcel", override="parcelApp", group_id="com.example.parcel",
                          boot_version="4.1.0", versions={"org.mybatis.spring.boot:mybatis-spring-boot-starter": "3.0.4"},
                          jdbc_drivers={"h2": "com.h2database:h2"}, force=True, carry_own=True)


def test_the_company_shape_is_carried_through_the_pipeline(tmp_path):
    src = _tree(tmp_path / "src")
    out = tmp_path / "out"
    res = convert_project(src, out, RULES, _options())
    assert res.converted
    ctx = res.context
    assert "DEV/src" in res.own.source_roots
    res_dir = ctx.resources[0].split("src/main/resources/")[0] + "src/main/resources"
    carried = sorted(p.split("src/main/resources/", 1)[1] for p in ctx.resources)
    assert carried == ["codes.properties", "ehcache.xml", "logback.xml", "rules/parcel-rules.xml"]
    for cp in carried:
        assert (out / res_dir / cp).read_bytes() == (src / "DEV/src" / cp).read_bytes()
    rows = sorted((r.why, r.name) for r in ctx.rows if r.kind == "resource")
    assert rows == [("collision", "logback.xml"), ("excluded", "application.properties")]
    # the converters' input and the class carry's sources are neither carried nor named
    assert not (out / res_dir / "service").exists() and not (out / res_dir / "mybatis/notice-mapper.xml").exists()
    assert ctx.logging == ["logback.xml"]
    # the cache configuration is carried although its framework bean is a left row (carried means unchanged)
    assert ("bean", "framework-class", "cacheManager") in {(r.kind, r.why, r.name) for r in ctx.rows}


def test_the_record_holds_paths_and_counts_and_no_value(tmp_path):
    src = _tree(tmp_path / "src")
    res = convert_project(src, tmp_path / "out", RULES, _options())
    rec = carry_record(res)
    assert rec["carried"]["resources"] == 4
    assert sorted(rec["resources"]["files"].values()) == ["DEV/src/codes.properties", "DEV/src/ehcache.xml",
                                                         "DEV/src/logback.xml", "DEV/src/rules/parcel-rules.xml"]
    assert rec["resources"]["logging"] == ["logback.xml"]
    info = ConversionInfo()
    apply_carry(info, res)
    assert info.carried["resources"] == 4 and len(info.carried_resources) == 4
    assert info.carried_logging == ["logback.xml"] and info.own_left_listed == {}
    assert info.own_left_counts["resource:excluded"] == 1
    assert MARKER not in json.dumps(rec, ensure_ascii=False) + info.model_dump_json()
    # a second carry of the same tree gives the same record (the port step compares them)
    again = convert_project(src, tmp_path / "out2", RULES, _options())
    assert json.dumps(carry_record(again), sort_keys=True) == json.dumps(rec, sort_keys=True)


def test_capped_rows_keep_exact_counts_in_the_record():
    from sbmig.fwconvert.carry import ContextCarry, LeftRow, OwnCarry

    class Result:
        own = OwnCarry(module="b")
        context = ContextCarry(rows=[LeftRow("resource", f"f{i}", "limit") for i in range(3)],
                               counts={"resources": 2}, resources=["b/src/main/resources/a", "b/src/main/resources/b"],
                               left_counts={"resource:limit": 7})
    info = ConversionInfo()
    apply_carry(info, Result())
    assert info.own_left_counts == {"resource:limit": 7}
    assert info.own_left_listed == {"resource:limit": 3}
    assert info.own_left_total == 7


def test_a_name_that_is_not_utf8_is_written_with_escapes():
    assert rescarry.printable("bad\udcff.txt") == "bad\\xff.txt"
    assert rescarry.printable("자료.txt") == "자료.txt"
