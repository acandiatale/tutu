"""The prompt section that shows the bytecode of the framework members a class uses (docs/INTERFACES.md "v2.1z-dw"
part 3): `PortRequest.members`, its section in `build_messages`, rule 6 of the system prompt."""
from __future__ import annotations

import hashlib
import re

from sbmig.fix.prompt_mask import MASK_TOKEN
from sbmig.port import ask as ask_mod
from sbmig.port.ask import MEMBERS_HEADING, MEMBERS_TITLE, PortFile, PortRequest, build_messages

SRC = "package com.example;\nimport com.example.fw.FwText;\npublic class Foo { String a = FwText.join(\"x\"); }\n"
BEAN = {"file": "ctx.xml", "name": "foo", "properties": ["timeout"], "constructor_args": 0,
        "init_method": "", "destroy_method": "", "factory_method": ""}
BODY = ("// com.example.fw.FwText\n  public static java.lang.String join(java.lang.String);\n    Code:\n"
        "       0: ldc           #14                 // String \"|\"\n")


def _cases(**extra):
    base = dict(name="com.example.Foo", path="com/example/Foo.java", source=SRC, framework="Example",
                framework_types=("com.example.fw.FwText",), target={"java": 21, "boot": "4.1.0"}, **extra)
    return {
        "plain": PortRequest(**base),
        "sig": PortRequest(**base, signatures="public final class com.example.fw.FwText {\n  public static final "
                                              "java.lang.String SEP = \"|\";\n}"),
        "full": PortRequest(**base, signatures="class X { }", beans=(BEAN,), mapping="@FwService -> @Service",
                            context=(PortFile("com/example/Bar.java", "class Bar {}"),), language="ko",
                            previous=(PortFile("com/example/Foo.java", "class Foo {}"),), problems=("p1",)),
        "adapt": PortRequest(**base, mode="adapt", signatures="class X { }", problems=("cannot find symbol",)),
    }


# Taken from `build_messages` BEFORE the members section existed (out/scratch/portbody/pb-step/baseline.py).
BEFORE = {
    "plain": "f0075a244325335349b0c35005e226f87fd129a5e06af49caec2f484be011800",
    "sig": "117ad473749f2a8a310382672d780a63cbfdde0a3fe336b9e0b97f2342d21d08",
    "full": "bc5dc2644fa0141f868f55da75965101cda135406d51ab8fe546364e407b8418",
    "adapt": "7ba6a1d2f4998e8feaae547944c9f2ab824bffcd97a2b1b350dbb779b5db7dd3",
}
BEFORE_PLAIN = (
    "port: com.example.Foo\npath: com/example/Foo.java\nmode: port\ntarget: Java 21, Spring Boot 4.1.0, Jakarta EE "
    "(`jakarta.*`, never `javax.*` EE packages)\nframework: Example\nassumptions language: write every <assumptions> "
    "line in English\n\nTask: this class uses the framework. Rewrite it for the target WITHOUT the framework, "
    "following the rules of the system prompt.\n\n## Framework types this class refers to\n- `com.example.fw.FwText`"
    "\n\n## Public signatures of the framework types\nPublic signatures of the framework types are not available. Do "
    "not invent their members silently: for every framework member whose behaviour you had to guess, add an "
    "<assumptions> line that says what you assumed.\n\n## Source of com/example/Foo.java\n```java\npackage "
    "com.example;\nimport com.example.fw.FwText;\npublic class Foo { String a = FwText.join(\"x\"); }\n```\n"
)


def _user(req: PortRequest) -> str:
    return build_messages(req)[1]["content"]


def test_the_request_has_members_after_signatures_defaulting_to_empty():
    fields = list(PortRequest.__dataclass_fields__)
    assert fields.index("members") == fields.index("signatures") + 1
    assert PortRequest(name="a.B", path="a/B.java", source="").members == ""


def test_without_members_the_user_message_is_byte_for_byte_the_one_before():
    for key, req in _cases().items():
        assert hashlib.sha256(_user(req).encode("utf-8")).hexdigest() == BEFORE[key], key
    assert _user(_cases()["plain"]) == BEFORE_PLAIN


def test_blank_members_count_as_none():
    for key, req in _cases(members=" \n\t\n").items():
        assert hashlib.sha256(_user(req).encode("utf-8")).hexdigest() == BEFORE[key], key


def test_the_section_comes_directly_after_the_signatures_section():
    for key in ("sig", "full", "plain"):
        before = _user(_cases()[key])
        user = _user(_cases(members=BODY)[key])
        section = f"\n\n{MEMBERS_HEADING}\n```text\n{BODY}```"
        assert section in user, key
        at = user.index(section)
        # removing the section gives back the message without it, and the section ends where the next one starts
        assert user[:at] + user[at + len(section):] == before, key
        head = user[:at]
        assert head.rstrip().split("\n## ")[-1].startswith("Public signatures of the framework types"), key


def test_the_heading_is_the_contract_s_and_names_the_rule_6_title():
    assert MEMBERS_HEADING == ("## What the framework members this class uses do (bytecode of the framework's class "
                               "files, `javap -c`)")
    assert MEMBERS_HEADING.startswith(f"## {MEMBERS_TITLE} (")
    system = build_messages(_cases()["plain"])[0]["content"]
    assert f'"{MEMBERS_TITLE}"' in system


def test_the_adapt_mode_never_has_the_section():
    user = _user(_cases(members=BODY)["adapt"])
    assert MEMBERS_TITLE not in user and "ldc" not in user
    assert hashlib.sha256(user.encode("utf-8")).hexdigest() == BEFORE["adapt"]


def test_the_members_text_is_masked():
    secret = BODY + "      9: ldc  #20  // String \"jdbc:mysql://app:s3cretpw@db.example.com/x\"\n"
    user = _user(_cases(members=secret)["sig"])
    assert "s3cretpw" not in user and MASK_TOKEN in user


def test_the_fence_is_longer_than_any_backtick_run_in_the_members_text():
    user = _user(_cases(members=BODY + "  // String \"````\"\n")["sig"])
    assert "\n`````text\n" in user


def test_rule_6_is_the_measured_wording_and_nothing_else_changed():
    system = build_messages(_cases()["plain"])[0]["content"]
    rules = re.search(r"\n6\. (.*?)\n7\. ", system, re.S).group(1)
    flat = " ".join(rules.split())
    assert flat == (
        "Use the framework's facts as they are shown and do not invent the rest. In the public signatures a constant "
        "is shown with its value (`NAME = value`) when the class file holds one: use exactly that value. The section "
        "\"What the framework members this class uses do\" (when present) shows bodies as `javap -c` bytecode: "
        "reproduce that behaviour exactly, with the same separators, limits, defaults, null handling and trimming, "
        "and read every string and number operand from the bytecode instead of assuming the usual one. A member "
        "listed after `Not shown:` is used but its body could not be shown. For every framework member this class "
        "uses whose value or body is NOT shown, do not guess silently: add one `<assumptions>` line that names the "
        "member and says what you assumed.")
    assert ask_mod.PROMPT_VERSION == "v1" and system.count("\n6. ") == 1
    assert "\n5. A behaviour the framework provided" in system and "\n7. Never guess a secret" in system
