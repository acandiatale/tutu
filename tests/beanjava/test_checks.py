"""Checks before an answer is believed (contract v2.1z-dv part 3): one test per finding code, and correct answers
in several styles pass."""
from __future__ import annotations

import pytest

from sbmig.beanjava import FINDING_CODES, Answer, Finding, check_answer, problems_text, survey
from sbmig.beanjava.answer import ANSWER_PROBLEMS
from sbmig.fix.prompt_mask import MASK_TOKEN
from tests.beanjava._project import APP, PKG, beans, cfg, project

XML = beans("""    <bean id="orderService" name="orders,svc" class="com.example.shop.OrderService"
          p:region="${shop.region:KR}" p:limit="#{2 * 5}" p:dao-ref="orderDao"/>
    <bean id="sequence" class="com.example.shop.SequenceFactoryBean" p:start="100"/>
    <bean id="draft" class="com.example.shop.Draft" scope="prototype" p:sequence-ref="sequence"/>
    <alias name="orderService" alias="mainOrders"/>
    <util:list id="codes"><value>A</value></util:list>
    <tx:annotation-driven/>
""")
FACTORY = ("package com.example.shop;\nimport org.springframework.beans.factory.FactoryBean;\n"
           "public class SequenceFactoryBean implements FactoryBean<Sequence> {\n"
           "  public Sequence getObject() { return null; }\n  public Class<?> getObjectType() { return null; }\n}\n")
GOOD = f'''package {PKG};

import java.util.List;
import com.example.shop.*;
import org.springframework.beans.factory.BeanFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Scope;

/** Was ctx.xml. A comment naming "notABean" counts for nothing. */
@Configuration
public class CtxBeanConfig {{

    @Bean(name = {{"orderService", "orders", "svc", "mainOrders"}})
    public OrderService orderService(@Value("${{shop.region:KR}}") String region, @Value("#{{2 * 5}}") int limit,
                                     BeanFactory bf) {{
        OrderService s = new OrderService();
        s.setRegion(region);
        s.setLimit(limit);
        s.setDao(bf.getBean("orderDao"));
        return s;
    }}

    @Bean
    public SequenceFactoryBean sequence() {{
        SequenceFactoryBean f = new SequenceFactoryBean();
        f.setStart(100);
        return f;
    }}

    @Bean
    @Scope("prototype")
    public Draft draft(BeanFactory bf) throws Exception {{
        Draft d = new Draft();
        d.setSequence(sequence().getObject());
        return d;
    }}

    @Bean
    public List<String> codes() {{
        return List.of("A");
    }}
}}
'''


@pytest.fixture()
def setup(tmp_path):
    root = project(tmp_path / "p", {"ctx.xml": XML},
                   java={"src/main/java/com/example/shop/SequenceFactoryBean.java": FACTORY,
                         "src/main/java/com/example/shop/boot/WebXmlRegistrations.java": "class X {}\n"})
    s = survey(root, [APP], cfg=cfg())
    f = s.files[0]
    assert f.why == "" and f.target.class_name == "CtxBeanConfig"
    return s, f


def ans(f, main: str, kept=(), extra: dict | None = None) -> Answer:
    files = {f.target.java_path: main, **(extra or {})}
    return Answer(status="ok", files=files, kept=tuple(kept))


def codes(findings):
    return [x.code for x in findings]


def test_a_correct_answer_has_no_finding(setup):
    s, f = setup
    assert check_answer(s, f, ans(f, GOOD)) == []


def test_a_correct_answer_with_names_as_method_names_and_a_kept_element(setup):
    s, f = setup
    main = (GOOD.replace('@Bean(name = {"orderService", "orders", "svc", "mainOrders"})',
                         '@Bean(name = {"orderService", "orders", "svc"})')
            .replace('@Bean\n    public List<String> codes() {\n        return List.of("A");\n    }\n', ""))
    assert check_answer(s, f, ans(f, main, kept=("mainOrders", "codes", "tx:annotation-driven"))) == []


def test_keeping_everything_without_java_is_fine(setup):
    s, f = setup
    a = Answer(status="ok", kept=("orderService", "sequence", "draft", "mainOrders", "codes"))
    assert check_answer(s, f, a) == []


@pytest.mark.parametrize("sub,mutate", [
    ("path-outside-folder", lambda f, m: {"src/main/java/com/example/Other.java": m}),
    ("not-one-type", lambda f, m: {f.target.java_path: m + "\nclass Second {}\n"}),
    ("wrong-package", lambda f, m: {f.target.java_path: m.replace(f"package {PKG};", "package com.example.x;")}),
    ("no-configuration", lambda f, m: {f.target.java_path: m.replace("@Configuration\n", "")}),
    ("path-taken", lambda f, m: {f.target.java_path: m, f.target.folder + "/WebXmlRegistrations.java":
                                 f"package {PKG};\nclass WebXmlRegistrations {{}}\n"}),
])
def test_format(setup, sub, mutate):
    s, f = setup
    a = Answer(status="ok", files=mutate(f, GOOD))
    assert Finding("format", (sub,)) in check_answer(s, f, a)


def test_format_main_file_missing_and_invalid_answers(setup):
    s, f = setup
    assert check_answer(s, f, Answer(status="ok", kept=("codes",)))[0] == Finding("format", ("main-file-missing",))
    assert check_answer(s, f, Answer(status="invalid", reason="no-path")) == [Finding("format", ("no-path",))]
    assert check_answer(s, f, Answer(status="llm-error")) == [Finding("format", ("no-answer",))]


def test_unknown_keep(setup):
    s, f = setup
    assert Finding("unknown-keep", ("ghost",)) in check_answer(s, f, ans(f, GOOD, kept=("ghost",)))


def test_bean_missing_names_every_missing_name(setup):
    s, f = setup
    main = GOOD.replace('"orderService", "orders", "svc", "mainOrders"', '"orderService", "orders"')
    assert Finding("bean-missing", ("svc", "mainOrders")) in check_answer(s, f, ans(f, main))


def test_a_name_only_in_a_comment_is_missing(setup):
    s, f = setup
    main = GOOD.replace('"orderService", "orders", "svc", "mainOrders"', '"orderService", "orders", "svc"') \
        .replace("/** Was ctx.xml.", '/** Was ctx.xml. "mainOrders"')
    assert Finding("bean-missing", ("mainOrders",)) in check_answer(s, f, ans(f, main))


def test_class_missing(setup):
    s, f = setup
    main = GOOD.replace("Draft d = new Draft();", "Object d = new Object();").replace(
        "public Draft draft", "public Object draft").replace("d.setSequence", "((Runnable) null).run(); //")
    assert Finding("class-missing", ("draft",)) in check_answer(s, f, ans(f, main))


def test_placeholder_lost_is_a_count(setup):
    s, f = setup
    main = GOOD.replace('@Value("${shop.region:KR}")', '@Value("${shop.region}")').replace(
        '@Value("#{2 * 5}")', '@Value("10")')
    assert Finding("placeholder-lost", ("orderService",), 2) in check_answer(s, f, ans(f, main))


@pytest.mark.parametrize("ann", ["@ComponentScan", "@Import(X.class)", "@ImportResource(\"a\")", "@PropertySource(\"a\")",
                                 "@Profile(\"dev\")", "@ConditionalOnMissingBean", "@SpringBootApplication",
                                 "@EnableAutoConfiguration", "@EnableTransactionManagement",
                                 "@org.springframework.context.annotation.ComponentScan"])
def test_adds_behaviour(setup, ann):
    s, f = setup
    main = GOOD.replace("@Configuration\n", f"@Configuration\n{ann}\n")
    found = [x for x in check_answer(s, f, ans(f, main)) if x.code == "adds-behaviour"]
    assert len(found) == 1


def test_adds_behaviour_ignores_comments_and_strings(setup):
    s, f = setup
    main = GOOD.replace("/** Was ctx.xml.", "/** Was ctx.xml. @ComponentScan @EnableX").replace(
        "return s;\n", 'String note = "@Import @Profile";\n        return s;\n', 1)
    assert note_in(main) and check_answer(s, f, ans(f, main)) == []


def note_in(text: str) -> bool:
    return '"@Import @Profile"' in text


def test_mask_token(setup):
    s, f = setup
    main = GOOD.replace('List.of("A")', f'List.of("{MASK_TOKEN}")')
    assert Finding("mask-token") in check_answer(s, f, ans(f, main))


def test_factory_call_the_measured_defect(setup):
    s, f = setup
    # the FactoryBean itself is handed over where the XML meant the Sequence it makes
    main = GOOD.replace("d.setSequence(sequence().getObject());", "d.setSequence(sequence());")
    assert Finding("factory-call", ("sequence",)) in check_answer(s, f, ans(f, main))
    main = GOOD.replace("d.setSequence(sequence().getObject());", "d.setSequence(this.sequence());")
    assert Finding("factory-call", ("sequence",)) in check_answer(s, f, ans(f, main))


def test_factory_call_ampersand_name(setup):
    s, f = setup
    main = GOOD.replace('bf.getBean("orderDao")', 'bf.getBean("&orderDao")')
    assert Finding("factory-call", ("orderDao",)) in check_answer(s, f, ans(f, main))


def test_factory_call_spring_interface_return_type(setup):
    s, f = setup
    main = GOOD.replace("public SequenceFactoryBean sequence()", "public FactoryBean<Sequence> sequence()")
    main = main.replace("d.setSequence(sequence().getObject());", "d.setSequence(sequence());")
    assert codes(check_answer(s, f, ans(f, main))) == ["factory-call"]


def test_every_finding_code_and_sub_code_has_a_sentence():
    texts = problems_text([Finding(c, ("a",), 1) for c in FINDING_CODES if c != "format"])
    assert len(texts) == len(FINDING_CODES) - 1
    subs = problems_text([Finding("format", (s,)) for s in ANSWER_PROBLEMS])
    assert len(subs) == len(ANSWER_PROBLEMS) and all(subs)
    assert all("${" not in t or "placeholder" in t for t in texts)


# ---- review of 2026-12-10 ------------------------------------------------------------------------------------------

B = "\\"


def test_a_placeholder_only_in_a_comment_is_lost(setup):
    s, f = setup
    main = GOOD.replace('@Value("${shop.region:KR}") String region', '/* ${shop.region:KR} */ String region')
    assert Finding("placeholder-lost", ("orderService",), 1) in check_answer(s, f, ans(f, main))


@pytest.mark.parametrize("call,ok", [('env.getProperty("shop.region", "KR")', True),
                                     ('env.getRequiredProperty("shop.region", "ZZ")', True),
                                     ('env.getProperty("shop.region")', False),
                                     ('env.getProperty("other.key", "KR")', False)])
def test_get_property_carries_a_placeholder(setup, call, ok):
    s, f = setup
    main = GOOD.replace('@Value("${shop.region:KR}") String region,', "org.springframework.core.env.Environment env,") \
        .replace("s.setRegion(region);", f"s.setRegion({call});")
    found = [x for x in check_answer(s, f, ans(f, main)) if x.code == "placeholder-lost"]
    assert (found == []) is ok


@pytest.mark.parametrize("escaped", ["\\u0040ComponentScan(\"com\")", "\\u0040EnableScheduling",
                                     'String x = "\\u0041";'])
def test_any_unicode_escape_is_refused(setup, escaped):
    s, f = setup
    main = GOOD.replace("@Configuration\n", "@Configuration\n" + escaped.replace("\\u", B + "u") + "\n")
    assert check_answer(s, f, ans(f, main)) == [Finding("format", ("unicode-escape",))]
    from sbmig.beanjava.answer import parse_answer
    a = parse_answer(f"{f.target.java_path}\n```java\n{main}```\n", f)
    assert (a.status, a.reason) == ("invalid", "unicode-escape")


def test_an_escaped_backslash_is_not_an_escape(setup):
    s, f = setup
    main = GOOD.replace('List.of("A")', 'List.of("A", "' + B + B + 'u0041")')
    assert check_answer(s, f, ans(f, main)) == []


def test_bean_extra_a_new_name_and_a_kept_bean_still_in_java(setup):
    s, f = setup
    extra = GOOD.replace("    @Bean\n    public List<String> codes()", '    @Bean\n    public Object brandNew() '
                         '{ return new Object(); }\n\n    @Bean\n    public List<String> codes()')
    assert Finding("bean-extra", ("brandNew",)) in check_answer(s, f, ans(f, extra))
    assert Finding("bean-extra", ("codes",)) in check_answer(s, f, ans(f, GOOD, kept=("codes",)))


def test_an_alias_on_its_own_bean_method_is_missing_from_its_target(setup):
    s, f = setup
    main = GOOD.replace('"orderService", "orders", "svc", "mainOrders"', '"orderService", "orders", "svc"') \
        .replace("    @Bean\n    public SequenceFactoryBean", '    @Bean("mainOrders")\n    public OrderService '
                 'mainOrders(OrderService o) { return o; }\n\n    @Bean\n    public SequenceFactoryBean')
    found = check_answer(s, f, ans(f, main))
    assert Finding("bean-missing", ("mainOrders",)) in found and not [x for x in found if x.code == "bean-extra"]


def test_a_name_used_only_in_a_qualifier_or_a_call_is_missing(setup):
    s, f = setup
    main = GOOD.replace("    @Bean\n    public List<String> codes() {",
                        '    @Bean("other")\n    public List<String> notCodes(@Qualifier("codes") Object o) {\n'
                        '        o.codes();').replace("import org.springframework.context.annotation.Scope;",
                                                      "import org.springframework.context.annotation.Scope;\n"
                                                      "import org.springframework.beans.factory.annotation.Qualifier;")
    found = check_answer(s, f, ans(f, main))
    assert Finding("bean-missing", ("codes",)) in found and Finding("bean-extra", ("other",)) in found


def test_a_kept_target_keeps_its_aliases_without_a_tag(setup):
    s, f = setup
    main = GOOD.replace('    @Bean(name = {"orderService", "orders", "svc", "mainOrders"})\n', "    @Bean\n") \
        .replace("public OrderService orderService(", "public OrderService unused(")
    main = main[:main.index("    @Bean\n    public OrderService unused(")] + \
        main[main.index("    @Bean\n    public SequenceFactoryBean"):]
    assert check_answer(s, f, ans(f, main, kept=("orderService",))) == []


LIFE_XML = beans("""    <bean id="w" class="com.example.shop.Worker" scope="prototype" lazy-init="true" primary="true"
          depends-on="a1,a2" init-method="start" destroy-method="stop"/>
    <bean id="z" class="com.example.shop.Zed" destroy-method="close"/>
""")
LIFE_HEAD = f"""package {PKG};

import com.example.shop.Worker;
import com.example.shop.Zed;
import org.springframework.beans.factory.config.ConfigurableBeanFactory;
import org.springframework.context.annotation.*;

@Configuration
public class CtxBeanConfig {{
"""
LIFE_STYLES = {
    "annotations": '''    @Bean(name = "w", initMethod = "start", destroyMethod = "stop")
    @Scope("prototype") @Lazy @Primary @DependsOn({"a1", "a2"})
    public Worker w() { return new Worker(); }
''',
    "constant and calls": '''    @Bean(destroyMethod = "stop")
    @Scope(ConfigurableBeanFactory.SCOPE_PROTOTYPE)
    @Lazy
    @Primary
    @DependsOn(value = {"a1", "a2"})
    public Worker w() {
        Worker x = new Worker();
        x.start();
        return x;
    }
''',
}
ZED = '''
    @Bean
    public Zed z() { return new Zed(); }
}
'''


@pytest.fixture()
def life(tmp_path):
    root = project(tmp_path / "p", {"ctx.xml": LIFE_XML})
    s = survey(root, [APP], cfg=cfg())
    return s, s.files[0]


@pytest.mark.parametrize("style", sorted(LIFE_STYLES))
def test_lifecycle_attributes_carried_in_several_styles(life, style):
    s, f = life
    assert check_answer(s, f, ans(f, LIFE_HEAD + LIFE_STYLES[style] + ZED)) == []


@pytest.mark.parametrize("drop,attr", [('@Scope("prototype") ', "scope"), ("@Lazy ", "lazy-init"),
                                       ("@Primary ", "primary"), ('"a2"', "depends-on"),
                                       ('initMethod = "start", ', "init-method"),
                                       ('destroyMethod = "stop"', "destroy-method")])
def test_attribute_lost_names_the_attribute(life, drop, attr):
    s, f = life
    main = LIFE_HEAD + LIFE_STYLES["annotations"].replace(drop, "") + ZED
    main = main.replace(', destroyMethod = ""', "").replace("(name = \"w\", )", "(name = \"w\")")
    found = [x for x in check_answer(s, f, ans(f, main)) if x.code == "attribute-lost"]
    assert found == [Finding("attribute-lost", (f"w:{attr}",))]


@pytest.mark.parametrize("snippet,name", [
    ("    static { System.setProperty(\"a\", \"b\"); }\n", "static-initializer"),
    ("    { System.setProperty(\"a\", \"b\"); }\n", "instance-initializer"),
    ("    void x() throws Exception { Runtime.getRuntime().exec(\"ls\"); }\n", "Runtime.getRuntime"),
    ("    void x() throws Exception { new ProcessBuilder(\"ls\").start(); }\n", "ProcessBuilder"),
    ("    void x() { System.exit(1); }\n", "System.exit"),
])
def test_adds_behaviour_code(setup, snippet, name):
    s, f = setup
    main = GOOD.replace("public class CtxBeanConfig {\n", "public class CtxBeanConfig {\n" + snippet)
    found = [x for x in check_answer(s, f, ans(f, main)) if x.code == "adds-behaviour"]
    assert found and name in found[0].names


def test_arrays_lambdas_and_anonymous_classes_are_not_initializers(setup):
    s, f = setup
    snippet = ("    private static final String[] A = {\"x\"};\n"
               "    Runnable r() { return () -> { }; }\n    Object o() { return new Object() { }; }\n")
    main = GOOD.replace("public class CtxBeanConfig {\n", "public class CtxBeanConfig {\n" + snippet)
    assert check_answer(s, f, ans(f, main)) == []


@pytest.mark.parametrize("helper,bad", [
    ("import org.springframework.context.annotation.Configuration;\n@Configuration\nfinal class Refs {}\n",
     "Configuration"),
    ("@org.springframework.stereotype.Component\nfinal class Refs {}\n", "Component"),
    ("import org.springframework.context.annotation.*;\n@Bean\nfinal class Refs {}\n", "Bean"),
])
def test_a_helper_carries_no_spring_annotation(setup, helper, bad):
    s, f = setup
    extra = {f.target.folder + "/Refs.java": f"package {PKG};\n{helper}"}
    found = [x for x in check_answer(s, f, ans(f, GOOD, extra=extra)) if x.code == "adds-behaviour"]
    assert found and bad in found[0].names


def test_a_plain_helper_is_fine(setup):
    s, f = setup
    extra = {f.target.folder + "/Refs.java": f"package {PKG};\n\nfinal class Refs {{\n    @Override\n"
                                             "    public String toString() { return \"r\"; }\n}\n"}
    assert check_answer(s, f, ans(f, GOOD, extra=extra)) == []


def test_factory_call_with_arguments_and_the_prefix_constant(setup):
    s, f = setup
    main = GOOD.replace("public SequenceFactoryBean sequence() {", "public SequenceFactoryBean sequence(int n) {") \
        .replace("d.setSequence(sequence().getObject());", "d.setSequence(sequence(1));")
    assert Finding("factory-call", ("sequence",)) in check_answer(s, f, ans(f, main))
    main = GOOD.replace('bf.getBean("orderDao")', 'bf.getBean(BeanFactory.FACTORY_BEAN_PREFIX + "orderDao")')
    assert Finding("factory-call", ("FACTORY_BEAN_PREFIX",)) in check_answer(s, f, ans(f, main))


# ---- second review of 2026-12-10 -----------------------------------------------------------------------------------

def test_bean_names_as_constants_of_the_main_class_or_the_helper(setup):
    s, f = setup
    main = GOOD.replace('@Bean(name = {"orderService", "orders", "svc", "mainOrders"})',
                        '@Bean(name = {ORDER, "orders", Names.SVC, "mainOrders"})') \
        .replace("public class CtxBeanConfig {\n", 'public class CtxBeanConfig {\n\n    static final String ORDER = '
                 '"orderService";\n')
    helper = {f.target.folder + "/Names.java": f'package {PKG};\n\nfinal class Names {{\n'
                                               '    public static final String SVC = "svc";\n}\n'}
    assert check_answer(s, f, ans(f, main, extra=helper)) == []
    unresolved = main.replace("Names.SVC", "Other.SVC")
    found = check_answer(s, f, ans(f, unresolved, extra=helper))
    assert found == [Finding("bean-missing", ("svc",))]
    assert "string literals" in problems_text(found)[0]


def test_lazy_false_is_no_mention_of_lazy_init(tmp_path):
    root = project(tmp_path / "p", {"ctx.xml": LIFE_XML})
    s = survey(root, [APP], cfg=cfg())
    f = s.files[0]
    main = LIFE_HEAD + LIFE_STYLES["annotations"].replace("@Lazy ", "@Lazy(false) ") + ZED
    assert Finding("attribute-lost", ("w:lazy-init",)) in check_answer(s, f, ans(f, main))
    main = LIFE_HEAD + LIFE_STYLES["annotations"].replace("@Lazy ", "@Lazy(true) ") + ZED
    assert check_answer(s, f, ans(f, main)) == []


def test_a_bean_method_inside_a_nested_type_is_refused(setup):
    s, f = setup
    main = GOOD.replace("    @Bean\n    public List<String> codes() {\n        return List.of(\"A\");\n    }\n",
                        "    static class Inner {\n        @Bean\n        public List<String> codes() {\n"
                        "            return List.of(\"A\");\n        }\n    }\n")
    found = check_answer(s, f, ans(f, main))
    assert found[0] == Finding("format", ("nested-bean",))


def test_path_taken_by_an_accepted_answer_is_a_finding(setup):
    s, f = setup
    helper = f.target.folder + "/Names.java"
    a = ans(f, GOOD, extra={helper: f"package {PKG};\n\nfinal class Names {{}}\n"})
    assert check_answer(s, f, a, written={helper}) == [Finding("path-taken", (helper,))]
    assert check_answer(s, f, a, written={f.target.folder + "/Other.java"}) == []


def test_the_system_prompt_states_literal_names_and_no_escapes():
    from sbmig.beanjava.prompt import system_prompt
    text = system_prompt()
    assert "string literal" in text and "\\uXXXX" in text and "directly in the given class" in text


# ---- destroy-lost (real-model run of 2026-12-10) -------------------------------------------------------------------

CLOSE_XML = beans('    <bean id="cache" class="com.example.shop.Cache"/>\n'
                  '    <bean id="plain" class="com.example.shop.Plain"/>\n'
                  '    <bean id="named" class="com.example.shop.Cache" destroy-method="flush"/>\n')
CLOSE_JAVA = {"src/main/java/com/example/shop/Cache.java":
              "package com.example.shop;\npublic class Cache implements AutoCloseable {\n  public void close() {}\n"
              "  public void flush() {}\n}\n",
              "src/main/java/com/example/shop/Plain.java":
              "package com.example.shop;\npublic class Plain {\n  public void close() {}\n}\n"}


def close_answer(cache_destroy: str) -> str:
    return (f"package {PKG};\n\nimport com.example.shop.*;\nimport org.springframework.context.annotation.*;\n\n"
            f"@Configuration\npublic class CtxBeanConfig {{\n    @Bean{cache_destroy}\n"
            "    public Cache cache() { return new Cache(); }\n\n"
            '    @Bean(destroyMethod = "")\n    public Plain plain() { return new Plain(); }\n\n'
            '    @Bean(destroyMethod = "flush")\n    public Cache named() { return new Cache(); }\n}\n')


@pytest.mark.parametrize("destroy,found", [("", []), ('(destroyMethod = "close")', []),
                                           ('(destroyMethod = "")', [Finding("destroy-lost", ("cache",))])])
def test_destroy_lost_only_for_a_directly_closeable_class(tmp_path, destroy, found):
    root = project(tmp_path / "p", {"ctx.xml": CLOSE_XML}, java=CLOSE_JAVA)
    s = survey(root, [APP], cfg=cfg())
    f = s.files[0]
    assert check_answer(s, f, ans(f, close_answer(destroy))) == found
