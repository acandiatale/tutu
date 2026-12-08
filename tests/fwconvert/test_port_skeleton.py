"""skeleton.import_resource_edit / overriding_edit and port.rename_javax (docs/INTERFACES.md "v2.1z-dp", part 3):
editing the skeleton generated with imports A gives byte for byte what generate_skeleton writes with imports B, for
both fixtures; a text that is not in the generated shape is None. rename_javax renames the analyzer's javax EE names
in the whole source text and never inside a longer identifier."""
from __future__ import annotations

import pytest
from test_recarry import REPO, RULES, options

from sbmig.fwconvert import port
from sbmig.fwconvert.model import Layout
from sbmig.fwconvert.pipeline import recarry
from sbmig.fwconvert.skeleton import generate_skeleton, import_resource_edit, overriding_edit

LISTS = {
    "empty": [],
    "one": ["classpath:applicationContext.xml"],
    "two": ["classpath:applicationContext.xml", "classpath:context-batch.xml"],
    "odd": ["classpath:applicationContext.xml", "classpath:context-batch.xml", 'classpath:we"ird\\nameé.xml',
            "classpath*:x/**/*.xml"],
}
PAIRS = [("empty", "one"), ("empty", "two"), ("one", "two"), ("two", "odd"), ("one", "one"), ("empty", "empty"),
         ("empty", "odd")]


def generated(tmp_path, name, imports):
    rec = recarry(REPO / "fixtures/projects" / name, RULES, options(tmp_path / "none"),
                  scratch=tmp_path / f"s-{len(list(tmp_path.iterdir()))}")
    assert rec.errors == []
    layout = Layout(rec.result.identity)
    files = {f.path: f.text for f in generate_skeleton(layout, options(tmp_path / "none"), rec.result.datasource,
                                                         RULES, [], imports=imports)}
    app = next(p for p in files if p.endswith("Application.java"))
    yml = next(p for p in files if p.endswith("application.yml"))
    return files[app], files[yml]


@pytest.mark.parametrize("a, b", PAIRS)
@pytest.mark.parametrize("name", ["fw-convert-basic", "fw-convert-beans"])
def test_editing_the_generated_texts_gives_the_generated_texts_of_the_new_list(tmp_path, name, a, b):
    app_a, yml_a = generated(tmp_path, name, LISTS[a])
    app_b, yml_b = generated(tmp_path, name, LISTS[b])
    assert import_resource_edit(app_a, LISTS[b]) == app_b
    if LISTS[b]:
        assert overriding_edit(yml_a) == yml_b
    else:
        assert overriding_edit(yml_a) is not None


@pytest.mark.parametrize("name", ["fw-convert-basic", "fw-convert-beans"])
def test_a_text_that_is_not_in_the_generated_shape_is_none(tmp_path, name):
    app, yml = generated(tmp_path, name, LISTS["two"])
    plain_app, plain_yml = generated(tmp_path, name, [])
    bad_apps = [
        app.replace("@SpringBootApplication\n@ImportResource", "@ImportResource").replace(
            "public class", "@SpringBootApplication\npublic class"),                    # reordered annotations
        app.replace('"classpath:context-batch.xml"', '"classpath:context-batch.xml" /* mine */'),
        app.replace("@SpringBootApplication\n", "@SpringBootApplication\n@EnableCaching\n"),
        app.replace("\n", "\r\n"),
        app.replace("import org.springframework.context.annotation.ImportResource;\n", ""),
        app.replace("    public static void main", "    // note\n    public static void main"),
        plain_app.replace("public class", "@ImportResource({\"classpath:a.xml\"})\npublic class"),  # no import
        "",
        "package a;\n",
    ]
    for text in bad_apps:
        assert import_resource_edit(text, ["classpath:z.xml"]) is None, text
    bad_ymls = [plain_yml.replace("force: true", "force: false"), plain_yml + "server:\n  port: 8081\n",
                plain_yml.replace("\n", "\r\n"), "", plain_yml.replace("mybatis:", "mybatis:\n  x: 1")]
    for text in bad_ymls:
        assert overriding_edit(text) is None, text
    assert overriding_edit(yml) == yml


def test_the_datasource_keys_survive_the_overriding_edit(tmp_path):
    from sbmig.fwconvert.identity import derive_identity
    from sbmig.fwconvert.model import DatasourceInfo
    layout = Layout(derive_identity("shop-app", RULES, override="shopApp"))
    ds = DatasourceInfo(configured=True, vendor="h2", url='jdbc:h2:mem:shop;MODE="Oracle"', driver_class="org.h2.Driver",
                        username="sa")
    def yml(imports):
        return next(f.text for f in generate_skeleton(layout, options(tmp_path), ds, RULES, [], imports=imports)
                    if f.path.endswith(".yml"))
    assert overriding_edit(yml([])) == yml(["classpath:a.xml"])
    assert overriding_edit(yml([]).replace('"sa"', '"sa2"')) == yml(["classpath:a.xml"]).replace('"sa"', '"sa2"')
    assert overriding_edit(yml([]).replace("${SPRING_DATASOURCE_PASSWORD:}", "secret")) is None


def test_rename_javax_renames_ee_names_in_the_whole_text():
    text = ("package a;\n\nimport javax.servlet.http.HttpServletRequest;\nimport javax.annotation.PostConstruct;\n"
            "import javax.sql.DataSource;\nimport javax.annotation.processing.Generated;\n"
            "// see javax.servlet.Filter\nclass A { String s = \"javax.servlet.ServletContext\"; "
            "myjavax.servlet.X y; javax.servletx.Y z; javax.persistence.Entity e; }\n")
    out, n = port.rename_javax(text)
    assert "import jakarta.servlet.http.HttpServletRequest;" in out
    assert "import jakarta.annotation.PostConstruct;" in out
    assert "import javax.sql.DataSource;" in out                 # a JDK package, not in the EE table
    assert "import javax.annotation.processing.Generated;" in out
    assert "// see jakarta.servlet.Filter" in out and '"jakarta.servlet.ServletContext"' in out
    assert "myjavax.servlet.X" in out                            # inside a longer identifier: untouched
    assert "javax.servletx.Y" in out
    assert "jakarta.persistence.Entity e;" in out and n == 5
    assert port.rename_javax(out) == (out, 0)
    assert port.rename_javax("class B {}") == ("class B {}", 0)
