"""Asking for one XML file (contract v2.1z-dv part 3): the message, the mask, the call, the statuses."""
from __future__ import annotations

from sbmig.beanjava import Answer, survey
from sbmig.beanjava.ask import ROLE, ask
from sbmig.beanjava.prompt import build_messages
from sbmig.fix.client import FakeLLMClient, ReplayEntry, ReplayResponder
from sbmig.fix.prompt_mask import MASK_TOKEN
from tests.beanjava._project import APP, PKG, beans, cfg, project

META = {"run_id": "r1", "step": "beanjava"}
XML = beans('    <bean id="a" class="com.example.shop.A" p:name="${a.name}"/>\n'
            '    <bean id="ds" class="x.Ds"><property name="url" value="jdbc:oracle:thin:scott/tiger@h:1521:x"/></bean>\n'
            "    <tx:annotation-driven/>\n")


def setup(tmp_path):
    root = project(tmp_path / "p", {"ctx.xml": XML})
    s = survey(root, [APP], cfg=cfg())
    return s, s.files[0]


def answer_text(f) -> str:
    return (f"{f.target.java_path}\n```java\npackage {PKG};\n\nimport org.springframework.context.annotation.*;\n\n"
            f"@Configuration\npublic class {f.target.class_name} {{\n"
            '    @Bean public com.example.shop.A a(@org.springframework.beans.factory.annotation.Value("${a.name}") '
            "String n) { return new com.example.shop.A(); }\n}\n```\n")


def user(llm, i=-1) -> str:
    return next(m.content for m in llm.calls[i]["messages"] if m.role == "user")


def test_the_message_holds_what_the_contract_lists_and_masks_the_secret(tmp_path):
    s, f = setup(tmp_path)
    msgs = build_messages(f, "### src/main/java/com/example/shop/A.java\npackage com.example.shop;\npublic A()")
    sys_, usr = msgs[0]["content"], msgs[1]["content"]
    assert "keep-xml" in sys_ and "do not answer XML" in sys_
    lines = usr.splitlines()
    assert lines[0] == f"beanjava: {f.path}"
    assert f"class to write: {f.target.java_path}" in lines and f"package: {PKG}" in lines
    assert f"class name: {f.target.class_name}" in lines
    assert '1. `bean` "a": offered' in lines
    assert '2. `bean` "ds": stays (masked-value)' in lines
    assert "3. `tx:annotation-driven`: stays (namespace-element)" in lines
    assert "tiger" not in usr and MASK_TOKEN in usr
    assert "public A()" in usr


def test_ask_ok_with_role_metadata_and_replay_match(tmp_path):
    s, f = setup(tmp_path)
    llm = FakeLLMClient(ReplayResponder([ReplayEntry(answer_text(f), role="beanjava", match=f"beanjava: {f.path}")]))
    a = ask(llm, cfg(), f, "", metadata=META)
    assert a.status == "ok" and list(a.files) == [f.target.java_path]
    call = llm.calls[0]
    assert call["role"] == ROLE == "beanjava" and call["metadata"] == META and call["model"] == "m"


def test_second_ask_holds_the_previous_answer_and_the_problems(tmp_path):
    s, f = setup(tmp_path)
    llm = FakeLLMClient([answer_text(f)])
    prev = Answer(status="ok", files={f.target.java_path: "class X {}\n"}, kept=("a",))
    ask(llm, cfg(), f, "", metadata=META, previous=prev, problems=("Fix the thing.",))
    u = user(llm)
    assert "## Your previous answer (not taken)" in u and "class X {}" in u
    assert "- Fix the thing." in u and "Answer again with the COMPLETE answer" in u


def test_statuses(tmp_path):
    s, f = setup(tmp_path)
    assert ask(FakeLLMClient(None), cfg(), f, "", metadata=META).status == "no-answer"
    assert ask(FakeLLMClient([RuntimeError("boom")]), cfg(), f, "", metadata=META).status == "llm-error"
    assert ask(FakeLLMClient(["no fence at all"]), cfg(), f, "", metadata=META).status == "invalid"

    class NoText:
        def complete(self, *a, **k):
            return object()

    assert ask(NoText(), cfg(), f, "", metadata=META).status == "llm-error"


def test_not_sent_never_calls_the_client(tmp_path):
    s, f = setup(tmp_path)
    llm = FakeLLMClient([answer_text(f)])
    f.masked = ""
    assert ask(llm, cfg(), f, "", metadata=META).status == "not-sent"
    f.why = "shared"
    assert ask(llm, cfg(), f, "", metadata=META).status == "not-sent"
    assert llm.calls == []


# ---- review of 2026-12-10: no secret reaches the model ------------------------------------------------------------

SECRET_XML = beans(
    '    <!-- old password=Zq7SECRET1 -->\n'
    '    <util:properties id="props"><prop key="db.password">Zq7SECRET2</prop><prop key="db.url">u</prop>'
    "</util:properties>\n"
    '    <bean id="sf" class="x.Sf"><property name="hibernateProperties"><props>'
    '<prop key="hibernate.connection.password">Zq7SECRET3</prop></props></property></bean>\n'
    '    <bean id="cfg" class="x.Cfg"><property name="properties"><value>user=app\npassword=Zq7SECRET4\n</value>'
    "</property></bean>\n"
    '    <bean id="ok" class="x.Ok"><!-- token: Zq7SECRET5 --></bean>\n')


def test_secret_shapes_stay_and_nothing_of_them_reaches_the_messages(tmp_path):
    root = project(tmp_path / "p", {"ctx.xml": SECRET_XML})
    s = survey(root, [APP], cfg=cfg())
    f = s.files[0]
    assert {e.names[0]: e.stay_why for e in f.elements} == {"props": "masked-value", "sf": "masked-value",
                                                            "cfg": "masked-value", "ok": ""}
    llm = FakeLLMClient(["no fence"])
    ask(llm, cfg(), f, "", metadata=META,
        previous=Answer(status="ok", files={f.target.java_path: "class X {}\n"}), problems=("p",))
    sent = "\n".join(m.content for m in llm.calls[0]["messages"])
    assert "Zq7SECRET" not in sent
