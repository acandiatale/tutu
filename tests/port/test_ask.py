"""Asking the LLM to rewrite one class: prompt, masking, call, statuses (docs/INTERFACES.md "v2.1z-dp", part 4)."""
from __future__ import annotations

import pytest

from sbmig.fix.client import FakeLLMClient, ReplayEntry, ReplayResponder
from sbmig.fix.prompt_mask import MASK_TOKEN
from sbmig.port.ask import ROLE, PortAnswer, PortFile, PortRequest, ask, build_messages, parse_answer

FQN = "com.example.Foo"
PATH = "com/example/Foo.java"
META = {"run_id": "r1", "project": "example", "phase": "verify", "step": "convert.port"}

SOURCE = """package com.example;

import com.example.fw.BaseActivity;

public class Foo extends BaseActivity {
    private String url = "https://db.example.com/app";
    public void setTimeout(int t) { }
    public String run() { return execute("select"); }
}
"""

PORTED = """<file path="com/example/Foo.java">
package com.example;

public class Foo extends FooSupport {
    public void setTimeout(int t) { }
    public String run() { return execute("select"); }
}
</file>
<file path="com/example/FooSupport.java">
package com.example;

public abstract class FooSupport {
    protected String execute(String key) { return key; }
}
</file>
<assumptions>
- The framework opened a transaction around run(); the rewrite does not.
- execute() returned the statement key unchanged.
</assumptions>
<registration>
The framework called run() for every request; nobody calls it now.
</registration>
"""


def _req(**kw) -> PortRequest:
    base = dict(name=FQN, path=PATH, source=SOURCE, framework="Example",
                framework_types=("com.example.fw.BaseActivity",), target={"java": 21, "boot": "4.1.0"},
                beans=({"file": "src/main/resources/ctx.xml", "name": "foo", "properties": ["timeout"],
                        "constructor_args": 0, "init_method": "", "destroy_method": "", "factory_method": ""},))
    base.update(kw)
    return PortRequest(**base)


def _user(msgs) -> str:
    return next(m["content"] for m in msgs if m["role"] == "user")


def _sent_user(client: FakeLLMClient, i: int = -1) -> str:
    return next(m.content for m in client.calls[i]["messages"] if m.role == "user")


def test_role_constant_is_port():
    assert ROLE == "port"


def test_user_message_starts_with_port_line_and_names_target(cfg):
    msgs = build_messages(_req(), cfg)
    assert [m["role"] for m in msgs] == ["system", "user"]
    user = _user(msgs)
    assert user.splitlines()[0] == f"port: {FQN}"
    assert "Java 21, Spring Boot 4.1.0" in user
    assert "`com.example.fw.BaseActivity`" in user
    assert "bean `foo` in `src/main/resources/ctx.xml`; properties: timeout" in user
    assert "write every <assumptions> line in English" in user
    assert "Answer again" not in user


def test_adapt_mode_first_line_and_task(cfg):
    user = _user(build_messages(_req(mode="adapt", problems=("Foo.java:[3,8] cannot find symbol Bar",)), cfg))
    assert user.splitlines()[0] == f"adapt: {FQN}"
    assert "Change only what the compiler errors below need" in user
    assert "## Compiler errors" in user and "cannot find symbol Bar" in user


def test_missing_signatures_are_said_and_given_ones_are_shown(cfg):
    user = _user(build_messages(_req(), cfg))
    assert "public signatures of the framework types are not available" in user.lower()
    user2 = _user(build_messages(_req(signatures="public abstract class com.example.fw.BaseActivity {\n}"), cfg))
    assert "not available" not in user2
    assert "public abstract class com.example.fw.BaseActivity" in user2


def test_korean_language_asks_assumptions_in_korean(cfg):
    assert "write every <assumptions> line in Korean" in _user(build_messages(_req(language="ko"), cfg))


def test_source_context_and_previous_are_masked(cfg):
    ctx = PortFile("com/example/Bar.java", 'class Bar { String u = "https://u:ctxsecret@h.example.com/x"; }')
    prev = PortFile(PATH, 'class Foo { String u = "jdbc:mysql://a:prevsecret@h.example.com/x"; }')
    user = _user(build_messages(_req(source=SOURCE.replace("https://db.example.com/app", "jdbc:postgresql://app:s3cretpw@db.example.com/app"), context=(ctx,), previous=(prev,),
                                     problems=("still uses X",)), cfg))
    assert MASK_TOKEN in user
    for secret in ("s3cretpw", "ctxsecret", "prevsecret"):
        assert secret not in user


def test_masked_context_is_still_sent(cfg):
    ctx = PortFile("com/example/Bar.java", 'class Bar { String u = "https://u:ctxsecret@h.example.com/x"; }')
    llm = FakeLLMClient([PORTED])
    assert ask(llm, cfg, _req(context=(ctx,)), metadata=META).status == "ported"
    sent = _sent_user(llm)
    assert MASK_TOKEN in sent and "ctxsecret" not in sent


def test_context_is_capped_at_eight_files_and_48000_chars(cfg):
    ctx = tuple(PortFile(f"com/example/C{i}.java", f"class C{i} {{}}\n") for i in range(12))
    user = _user(build_messages(_req(context=ctx), cfg))
    assert "### com/example/C7.java" in user and "### com/example/C8.java" not in user
    assert "(4 more source file(s) left out for size.)" in user
    big = (PortFile("com/example/A.java", "a" * 40_000), PortFile("com/example/B.java", "b" * 10_000))
    user = _user(build_messages(_req(context=big), cfg))
    assert "### com/example/A.java" in user and "### com/example/B.java" not in user


def test_fence_is_longer_than_any_backtick_run_in_the_source(cfg):
    user = _user(build_messages(_req(source='class Foo { String s = "````"; }'), cfg))
    assert "`````java" in user


def test_ported_answer_with_helper_and_assumptions(cfg):
    llm = FakeLLMClient(ReplayResponder([ReplayEntry(PORTED, role="port", match="port: com.example.Foo")]))
    ans = ask(llm, cfg, _req(), metadata=META)
    assert ans.status == "ported", ans.reason
    assert list(ans.files) == [PATH, "com/example/FooSupport.java"]
    assert "extends FooSupport" in ans.files[PATH]
    assert ans.assumptions == ("The framework opened a transaction around run(); the rewrite does not.",
                               "execute() returned the statement key unchanged.")
    assert ans.registration == "The framework called run() for every request; nobody calls it now."
    call = llm.calls[0]
    assert call["role"] == "port"
    assert call["metadata"] == META
    assert call["max_tokens"] == cfg.llm.max_output_tokens


def test_blocked_answer(cfg):
    llm = FakeLLMClient([" <blocked>The class only forwards to the framework's\n dispatcher.</blocked>\n"])
    ans = ask(llm, cfg, _req(), metadata=META)
    assert ans == PortAnswer(status="blocked", reason="The class only forwards to the framework's dispatcher.")


def test_invalid_answer_then_second_ask_carries_problems_and_previous(cfg):
    bad = '<file path="com/example/Other.java">\nclass Other {}\n</file>\n'
    entries = [ReplayEntry(bad, role="port", match=r"^port: com\.example\.Foo$"),
               ReplayEntry(PORTED, role="port", match=r"^## Why your previous answer was not taken")]
    llm = FakeLLMClient(ReplayResponder(entries))
    first = ask(llm, cfg, _req(), metadata=META)
    assert first.status == "invalid"
    assert "no <file> for the class itself" in first.reason
    second = ask(llm, cfg, _req(previous=(PortFile("com/example/Other.java", "class Other {}\n"),),
                                problems=(first.reason,)), metadata=META)
    assert second.status == "ported"
    sent = _sent_user(llm, 1)
    assert "## Your previous answer (not taken)" in sent and "### com/example/Other.java" in sent
    assert first.reason in sent
    assert "Your previous files were checked. Each point says what to change; fix every one:" in sent
    assert sent.rstrip().endswith("Answer again with the COMPLETE answer in the format of the system prompt.")


def test_adapt_mode_is_matched_by_its_own_line(cfg):
    ans_text = PORTED.split("<file path=\"com/example/FooSupport.java\">")[0]
    llm = FakeLLMClient(ReplayResponder([ReplayEntry(ans_text, role="port", match="^adapt: com.example.Foo$")]))
    ans = ask(llm, cfg, _req(mode="adapt", problems=("x",)), metadata=META)
    assert ans.status == "ported" and list(ans.files) == [PATH]
    # the same entry does not match a port request
    miss = ask(llm, cfg, _req(), metadata=META)
    assert miss.status == "no-answer"


@pytest.mark.parametrize("mode", ["port", "adapt"])
def test_source_holding_a_masked_value_is_not_sent(cfg, mode):
    import sbmig.port.ask as port_ask

    llm = FakeLLMClient([PORTED])
    ans = ask(llm, cfg, _req(mode=mode, source=SOURCE.replace("https://db.example.com/app", "jdbc:postgresql://app:s3cretpw@db.example.com/app"), problems=("x",)), metadata=META)
    assert ans == PortAnswer(status="not-sent", reason=port_ask.REASON_MASKED)
    assert port_ask.REASON_MASKED == "masked-source"
    assert llm.calls == []


def test_answer_holding_mask_token_is_invalid(cfg):
    text = PORTED.replace('execute("select")', f'execute("{MASK_TOKEN}")')
    ans = ask(FakeLLMClient([text]), cfg, _req(), metadata=META)
    assert ans.status == "invalid" and ans.reason == "mask-token"


def test_client_exception_is_llm_error(cfg):
    ans = ask(FakeLLMClient([RuntimeError("gateway down")]), cfg, _req(), metadata=META)
    assert ans.status == "llm-error" and "RuntimeError" in ans.reason and ans.files == {}


def test_no_fix_and_empty_responses_are_no_answer(cfg):
    assert ask(FakeLLMClient(None), cfg, _req(), metadata=META).status == "no-answer"
    assert ask(FakeLLMClient(["   \n"]), cfg, _req(), metadata=META).status == "no-answer"


def test_cut_answer_says_so(cfg):
    class Cut(FakeLLMClient):
        def complete(self, messages, **kw):
            r = super().complete(messages, **kw)
            return r.model_copy(update={"finish_reason": "length"})

    ans = ask(Cut([PORTED[:60]]), cfg, _req(), metadata=META)
    assert ans.status == "invalid" and ans.reason.startswith("the answer was cut at the output token limit")
    assert len(ans.reason) <= 300


def test_client_is_used_as_given(cfg):
    class Wrapper:
        """Stands in for the step's budget wrapper: ask must call it, not unwrap it."""

        def __init__(self, inner):
            self.inner = inner
            self.seen = 0

        def complete(self, messages, **kw):
            self.seen += 1
            return self.inner.complete(messages, **kw)

    inner = FakeLLMClient([PORTED])
    w = Wrapper(inner)
    assert ask(w, cfg, _req(), metadata=META).status == "ported"
    assert w.seen == 1 and len(inner.calls) == 1


def test_no_llm_text_logged_at_info(cfg, caplog):
    caplog.set_level("DEBUG", logger="sbmig.port")
    ask(FakeLLMClient([PORTED]), cfg, _req(), metadata=META)
    assert not [r for r in caplog.records if r.levelno >= 20]
    assert "FooSupport" not in caplog.text and "transaction" not in caplog.text


@pytest.mark.parametrize("mode", ["port", "adapt"])
def test_parse_answer_does_not_depend_on_mode(mode):
    assert parse_answer(PORTED, _req(mode=mode)).status == "ported"


class _NeverCalled:
    """A client whose complete() must not be reached."""

    def __init__(self):
        self.calls = 0

    def complete(self, messages, **kw):
        self.calls += 1
        raise AssertionError("complete() was called")


def test_source_not_checkable_for_secrets_is_not_sent(cfg, monkeypatch):
    import sbmig.port.ask as port_ask
    from sbmig.fix.prompt_mask import WITHHELD

    monkeypatch.setattr(port_ask, "mask_file_text", lambda path, text: WITHHELD)
    llm = _NeverCalled()
    ans = ask(llm, cfg, _req(), metadata=META)
    assert ans == PortAnswer(status="not-sent",
                             reason="the class source could not be checked for secrets, so it was not sent")
    assert llm.calls == 0


def test_prompt_not_built_is_not_sent(cfg, monkeypatch):
    import sbmig.port.ask as port_ask

    def broken(request, cfg=None):
        raise ValueError("boom")

    monkeypatch.setattr(port_ask, "build_messages", broken)
    llm = _NeverCalled()
    ans = ask(llm, cfg, _req(), metadata=META)
    assert ans.status == "not-sent" and ans.reason == "prompt not built: ValueError"
    assert llm.calls == 0
    assert "not-sent" in port_ask.STATUSES


def test_package_attribute_ask_is_the_module():
    import types

    import sbmig.port.ask as m

    assert isinstance(m, types.ModuleType)
    for name in ("ask", "parse_answer", "build_messages", "PortRequest"):
        assert hasattr(m, name), name


def test_bean_paragraph_asks_for_exact_constructor_and_kept_members(cfg):
    bean = {"file": "ctx.xml", "name": "foo", "properties": ["timeout"], "constructor_args": 2,
            "constructor_names": ["id", "name"], "init_method": "init", "destroy_method": "close",
            "factory_method": "create", "lookup_methods": ["newCommand"]}
    user = _user(build_messages(_req(beans=(bean,)), cfg))
    assert ("- bean `foo` in `ctx.xml`; properties: timeout; constructor args: 2 (named: id, name); init-method: init; "
            "destroy-method: close; factory-method: create; lookup-method: newCommand") in user
    assert "a constructor with EXACTLY as many parameters as constructor args" in user
    assert "at least" not in user
    assert "Also keep every public setter and every constructor parameter count the class has now" in user


def test_bean_line_without_new_keys_is_unchanged(cfg):
    user = _user(build_messages(_req(), cfg))
    assert "- bean `foo` in `src/main/resources/ctx.xml`; properties: timeout; constructor args: 0\n" in user


def test_problems_without_previous_do_not_say_again(cfg):
    user = _user(build_messages(_req(problems=("Foo.java:[3,8] cannot find symbol Bar",)), cfg))
    assert "## Problems to fix" in user and "Answer again" not in user
    user = _user(build_messages(_req(mode="adapt", problems=("x",)), cfg))
    assert "## Compiler errors" in user and "Answer again" not in user


def _nested_bean(cls):
    b = {"file": "ctx.xml", "name": "inner", "properties": ["size"], "constructor_args": 0}
    if cls is not None:
        b["class"] = cls
    return b


def test_bean_of_a_nested_type_names_it(cfg):
    user = _user(build_messages(_req(beans=(_nested_bean("com.example.Foo$Inner"),)), cfg))
    assert "- bean `inner` of `com.example.Foo$Inner` in `ctx.xml`; properties: size; constructor args: 0\n" in user
    assert "is a definition of that nested type: keep its members on that type" in user


@pytest.mark.parametrize("cls", [None, FQN, "com.example.Foo; rm -rf /", "com.example.Foo`x`", "", "a..b",
                                 "x" * 600, 42])
def test_bean_class_absent_equal_or_hostile_gives_todays_line(cfg, cls):
    user = _user(build_messages(_req(beans=(_nested_bean(cls),)), cfg))
    assert "- bean `inner` in `ctx.xml`; properties: size; constructor args: 0\n" in user
    assert " of `" not in user and "nested type" not in user


def _factory_made(fb):
    b = {"file": "ctx.xml", "name": "client", "properties": ["timeout"], "constructor_args": 2,
         "init_method": "start", "factory_method": "newClient", "lookup_methods": ["next"]}
    if fb is not None:
        b["factory_bean"] = fb
    return b


def test_bean_made_by_a_factory_bean_asks_nothing_of_constructors(cfg):
    user = _user(build_messages(_req(beans=(_factory_made("clientFactory"),)), cfg))
    assert ("- bean `client` in `ctx.xml`; made by bean `clientFactory`, method `newClient`; properties: timeout; "
            "init-method: start; lookup-method: next\n") in user
    assert "constructor args: 2" not in user and "factory-method: newClient" not in user
    assert "A line with `made by` is a definition another bean creates" in user


@pytest.mark.parametrize("fb", [None, "", "bad name", "x`y", "a" * 300, 7])
def test_bean_without_or_with_hostile_factory_bean_gives_todays_line(cfg, fb):
    user = _user(build_messages(_req(beans=(_factory_made(fb),)), cfg))
    assert ("- bean `client` in `ctx.xml`; properties: timeout; constructor args: 2; init-method: start; "
            "factory-method: newClient; lookup-method: next\n") in user
    assert "made by" not in user
