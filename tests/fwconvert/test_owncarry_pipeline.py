"""The carry inside convert_project and the skeleton (docs/INTERFACES.md "v2.1z-do"): switched off the generated tree
is the one from before the carry existed, byte for byte; switched on the own classes are written as they are, the
carried libraries go into the boot pom and the context carry's imports onto the application class."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from sbmig.fwconvert import ctxcarry
from sbmig.fwconvert.carry import ContextCarry, LibraryDep
from sbmig.fwconvert.model import ConvertOptions, GeneratedFile
from sbmig.fwconvert.pipeline import convert_project
from sbmig.fwconvert.rules import load_rules
from sbmig.fwconvert.skeleton import generate_skeleton

REPO = Path(__file__).resolve().parents[2]
GOLDEN = Path(__file__).parent / "data" / "carry_off_trees.json"
RULES = load_rules("Example", {"naming": {"package_root": "com.example.shop", "domains": [], "default_domain": ""}})
BOOT = "shopApp-boot"


def _options(**kw) -> ConvertOptions:
    base = {"source_name": "shop-app", "override": "shopApp", "group_id": "com.example.shop", "boot_version": "4.1.0",
                "versions": {"org.mybatis.spring.boot:mybatis-spring-boot-starter": "3.0.4"},
                "jdbc_drivers": {"h2": "com.h2database:h2"}}
    base.update(kw)
    return ConvertOptions(**base)


def _digest(root: Path) -> dict[str, str]:
    out = {}
    for cur, _dirs, files in os.walk(root):
        for f in files:
            p = Path(cur) / f
            out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return dict(sorted(out.items()))


def _fw(g: str, a: str) -> bool:
    return a == "example-fw-core"


@pytest.mark.parametrize("name", ["fw-convert-basic", "fw-convert-beans"])
def test_switched_off_the_tree_is_the_one_from_before(tmp_path, name):
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))[name]
    convert_project(REPO / "fixtures/projects" / name, tmp_path / "out", RULES, _options())
    assert _digest(tmp_path / "out") == golden


def test_switched_on_the_beans_fixture_carries_classes_and_libraries(tmp_path, monkeypatch):
    monkeypatch.setattr(ctxcarry, "carry_context", lambda *a, **k: ContextCarry(
        imports=["classpath:applicationContext.xml"],
        files=[GeneratedFile(f"{BOOT}/src/main/resources/applicationContext.xml", "<beans/>\r\n")],
        counts={"context_files": 1, "beans": 0}))
    out = tmp_path / "out"
    res = convert_project(REPO / "fixtures/projects/fw-convert-beans", out, RULES,
                          _options(carry_own=True, framework_match=_fw, local_repo=str(tmp_path / "no-repo")))
    assert res.errors == [] and res.own is not None and res.context is not None
    assert "com.example.shop.support.MaskingService" not in res.own.carried
    assert res.own.left["com.example.shop.support.ReportPrinter"].why == "refers-to-left"
    assert res.own.stereotyped["com.example.shop.extra.AuditTrail"] == "@Component"
    src = REPO / "fixtures/projects/fw-convert-beans/src/main/java/com/example/shop/util/PriceUtil.java"
    assert (out / BOOT / "src/main/java/com/example/shop/util/PriceUtil.java").read_bytes() == src.read_bytes()
    assert (out / BOOT / "src/main/resources/applicationContext.xml").read_bytes() == b"<beans/>\r\n"
    app = (out / BOOT / "src/main/java/com/example/shop/shopApp/ShopAppApplication.java").read_text()
    assert '@ImportResource({"classpath:applicationContext.xml"})' in app
    assert "allow-bean-definition-overriding: true" in (out / BOOT / "src/main/resources/application.yml").read_text()
    pom = (out / BOOT / "pom.xml").read_text()
    assert "<artifactId>spring-context-support</artifactId>" in pom and "<artifactId>commons-dbcp2</artifactId>" in pom
    assert "spring-webmvc" not in pom and "example-fw-core" not in pom and "javax.servlet-api" not in pom
    # the framework's jar was not readable here: the name decided, and the report says so once
    assert res.framework_types.by_name
    assert sum("recognised by the name" in s for s in res.skipped) == 1
    # the generated counts are the ones of a run without the carry
    off = convert_project(REPO / "fixtures/projects/fw-convert-beans", tmp_path / "off", RULES, _options())
    assert res.counts == off.counts


def test_a_failing_carry_is_one_error_line_and_the_conversion_goes_on(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("bug")
    monkeypatch.setattr("sbmig.fwconvert.owncarry.carry_own", boom)
    res = convert_project(REPO / "fixtures/projects/fw-convert-basic", tmp_path / "out", RULES,
                          _options(carry_own=True))
    assert res.converted and res.own is None
    assert res.errors == ["carry: own classes were not carried (RuntimeError: bug)"]
    assert (tmp_path / "out/pom.xml").is_file()


def test_a_failing_context_carry_keeps_the_class_carry(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise ValueError("ctx")
    monkeypatch.setattr(ctxcarry, "carry_context", boom)
    res = convert_project(REPO / "fixtures/projects/fw-convert-beans", tmp_path / "out", RULES,
                          _options(carry_own=True, framework_match=_fw))
    assert res.own.carried and res.context.imports == []
    assert res.errors == ["carry: the bean definition files were not carried (ValueError: ctx)"]


def test_the_skeleton_writes_imports_and_libraries_only_when_given():
    from sbmig.fwconvert.identity import derive_identity
    from sbmig.fwconvert.model import DatasourceInfo, Layout
    layout = Layout(derive_identity("shop-app", RULES, override="shopApp"))
    plain = generate_skeleton(layout, _options(), DatasourceInfo(), RULES, [])
    same = generate_skeleton(layout, _options(), DatasourceInfo(), RULES, [], imports=[], libraries=[])
    assert [(f.path, f.text) for f in plain] == [(f.path, f.text) for f in same]
    lib = LibraryDep("org.example", "lib", "1.0", scope="runtime", classifier="jdk", type="jar", optional=True,
                     exclusions=("x:y",))
    files = {f.path: f.text for f in generate_skeleton(layout, _options(), DatasourceInfo(), RULES, [],
                                                       imports=["classpath:a.xml", "classpath:b.xml"],
                                                       libraries=[lib, LibraryDep("org.example", "bare")])}
    app = next(t for p, t in files.items() if p.endswith("Application.java"))
    assert "import org.springframework.context.annotation.ImportResource;" in app
    assert '@SpringBootApplication\n@ImportResource({"classpath:a.xml", "classpath:b.xml"})\npublic class' in app
    pom = files[f"{BOOT}/pom.xml"]
    assert ("<artifactId>lib</artifactId>\n            <version>1.0</version>\n            <type>jar</type>\n"
            "            <classifier>jdk</classifier>\n            <scope>runtime</scope>\n"
            "            <optional>true</optional>\n            <exclusions>") in pom
    assert "<artifactId>bare</artifactId>\n        </dependency>" in pom
    yml = files[f"{BOOT}/src/main/resources/application.yml"]
    assert "  main:\n    allow-bean-definition-overriding: true\n" in yml


def test_context_files_carrying_bytes_are_written_as_those_bytes(tmp_path, monkeypatch):
    from sbmig.fwconvert.carry import CarriedBytes
    raw = '<?xml version="1.0" encoding="EUC-KR"?>\r\n<beans><!-- 한글 --></beans>\r\n'.encode("euc-kr")
    props = "name=caf\xe9\n".encode("latin-1")
    monkeypatch.setattr(ctxcarry, "carry_context", lambda *a, **k: ContextCarry(files=[
        CarriedBytes(f"{BOOT}/src/main/resources/ctx.xml", "readable copy", data=raw),
        CarriedBytes(f"{BOOT}/src/main/resources/a.properties", "readable copy", data=props)]))
    out = tmp_path / "out"
    res = convert_project(REPO / "fixtures/projects/fw-convert-beans", out, RULES,
                          _options(carry_own=True, framework_match=_fw))
    assert res.errors == []
    assert (out / BOOT / "src/main/resources/ctx.xml").read_bytes() == raw
    assert (out / BOOT / "src/main/resources/a.properties").read_bytes() == props


def test_basic_fixture_with_the_carry_on_converts_to_the_tree_from_before(tmp_path):
    """Nothing of fw-convert-basic is carried (its classes are activity classes, its only bean is the datasource):
    no @ImportResource, no bean overriding, the tree of a run without the carry."""
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))["fw-convert-basic"]
    res = convert_project(REPO / "fixtures/projects/fw-convert-basic", tmp_path / "out", RULES,
                          _options(carry_own=True, framework_match=_fw))
    assert res.own is not None and res.own.carried == {} and res.context.imports == []
    assert _digest(tmp_path / "out") == golden


OLD_PW = "it was not carried over, application.yml reads ${SPRING_DATASOURCE_PASSWORD:}"
NEW_PW = ("[DATASOURCE_PASSWORD] application.yml does not hold the database password (it reads "
          "${SPRING_DATASOURCE_PASSWORD:}); the carried bean and properties files keep their values as written; "
          "the password is written in ")


def _password_item(res) -> str:
    [item] = [q.reason for q in res.queue if q.reason.startswith("[DATASOURCE_PASSWORD]")]
    return item


def test_the_password_item_says_the_carried_files_keep_their_values(tmp_path):
    res = convert_project(REPO / "fixtures/projects/fw-convert-beans", tmp_path / "out", RULES,
                          _options(carry_own=True, framework_match=_fw))
    assert res.context.counts.get("properties", 0) > 0
    item = _password_item(res)
    assert item.startswith(NEW_PW) and item.endswith("src/main/resources/jdbc.properties")
    assert "keep their values as written" in item[:300]                  # survives the report's cut
    assert "not carried over" not in item and "example-only" not in item


def test_the_password_item_keeps_its_old_text_when_no_settings_file_was_carried(tmp_path, monkeypatch):
    monkeypatch.setattr(ctxcarry, "carry_context", lambda *a, **k: ContextCarry())
    res = convert_project(REPO / "fixtures/projects/fw-convert-beans", tmp_path / "on", RULES,
                          _options(carry_own=True, framework_match=_fw))
    assert res.own.carried and _password_item(res).endswith(OLD_PW)
    off = convert_project(REPO / "fixtures/projects/fw-convert-beans", tmp_path / "off", RULES, _options())
    assert _password_item(off).endswith(OLD_PW)
