"""Format rules of the port answer, hostile input included (docs/INTERFACES.md "v2.1z-dp", part 4)."""
from __future__ import annotations

import time

import pytest

from sbmig.fix.prompt_mask import MASK_TOKEN
from sbmig.port.ask import PortRequest, parse_answer

PATH = "com/example/Foo.java"
REQ = PortRequest(name="com.example.Foo", path=PATH, source="class Foo {}")
CLASS = "package com.example;\n\npublic class Foo {\n}\n"


def _file(path: str = PATH, body: str = CLASS) -> str:
    return f'<file path="{path}">\n{body}</file>\n'


def _timed(text: str, limit: float = 3.0):
    t0 = time.monotonic()
    ans = parse_answer(text, REQ)
    took = time.monotonic() - t0
    assert took < limit, f"parse took {took:.2f} s"
    assert len(ans.reason) <= 300
    return ans


def test_one_class_file_is_ported():
    ans = parse_answer(_file(), REQ)
    assert ans.status == "ported" and ans.files == {PATH: CLASS} and ans.assumptions == ()


def test_surrounding_code_fence_is_removed_once():
    ans = parse_answer(_file(body="```java\n" + CLASS + "```\n"), REQ)
    assert ans.files[PATH] == CLASS
    inner = "```java\n```text\nx\n```\n```\n"
    assert parse_answer(_file(body=inner), REQ).files[PATH] == "```text\nx\n```\n"


def test_crlf_line_ends_are_read():
    ans = parse_answer(_file().replace("\n", "\r\n") + "<assumptions>\r\na\r\n</assumptions>\r\n", REQ)
    assert ans.status == "ported" and "\r" not in ans.files[PATH] and ans.assumptions == ("a",)


def test_close_tag_inside_a_java_string_stays_in_the_body():
    body = 'package com.example;\nclass Foo { String s = "</file>"; String t = "<file path=\\"x\\">"; }\n'
    ans = parse_answer(_file(body=body), REQ)
    assert ans.status == "ported" and ans.files[PATH] == body


def test_nested_file_tag_inside_a_body_is_invalid():
    text = f'<file path="{PATH}">\npackage com.example;\n<file path="com/example/B.java">\nclass B {{}}\n</file>\n'
    ans = parse_answer(text, REQ)
    assert ans.status == "invalid" and "before </file>" in ans.reason


def test_missing_close_tag_is_invalid():
    ans = parse_answer(f'<file path="{PATH}">\n{CLASS}', REQ)
    assert ans.status == "invalid" and "missing </file>" in ans.reason


def test_close_tag_not_alone_on_its_line_is_missing():
    ans = parse_answer(f'<file path="{PATH}">\nclass Foo {{}}</file>\n', REQ)
    assert ans.status == "invalid" and "missing </file>" in ans.reason


@pytest.mark.parametrize("path, words", [
    ("com/example/../Foo.java", "'..'"),
    ("/com/example/Foo.java", "relative"),
    ("C:/com/example/Foo.java", "relative"),
    ("com\\example\\Foo.java", "backslash"),
    ("com/example/Foo.kt", ".java"),
    ("com//example/Foo.java", "empty"),
    ("com/ex-ample/Foo.java", "package path"),
])
def test_bad_helper_paths_are_invalid(path, words):
    ans = parse_answer(_file() + _file(path, "class X {}\n"), REQ)
    assert ans.status == "invalid" and words in ans.reason


def test_nul_byte_is_invalid():
    ans = parse_answer(_file(body="package com.example;\x00\n"), REQ)
    assert ans.status == "invalid" and "NUL" in ans.reason


def test_two_files_with_the_same_path_are_invalid():
    ans = parse_answer(_file() + _file(), REQ)
    assert ans.status == "invalid" and "answered twice" in ans.reason


def test_only_helper_files_is_invalid():
    ans = parse_answer(_file("com/example/Helper.java", "class Helper {}\n"), REQ)
    assert ans.status == "invalid" and "for the class itself" in ans.reason


def test_helper_cap_is_eight():
    helpers = "".join(_file(f"com/example/H{i}.java", f"class H{i} {{}}\n") for i in range(8))
    assert parse_answer(_file() + helpers, REQ).status == "ported"
    ans = parse_answer(_file() + helpers + _file("com/example/H8.java", "class H8 {}\n"), REQ)
    assert ans.status == "invalid" and "9 helper files" in ans.reason


def test_file_and_total_size_caps():
    big = "x" * (256 * 1024) + "\n"
    ans = parse_answer(_file(body=big), REQ)
    assert ans.status == "invalid" and "256 KiB" in ans.reason
    near = "y" * (250 * 1024) + "\n"
    five = _file(body=near) + "".join(_file(f"com/example/H{i}.java", near) for i in range(4))
    ans = parse_answer(five, REQ)
    assert ans.status == "invalid" and "1 MiB" in ans.reason


def test_assumption_caps():
    eight = "<assumptions>\n" + "".join(f"- a{i}\n" for i in range(8)) + "</assumptions>\n"
    assert len(parse_answer(_file() + eight, REQ).assumptions) == 8
    nine = "<assumptions>\n" + "".join(f"a{i}\n" for i in range(9)) + "</assumptions>\n"
    assert parse_answer(_file() + nine, REQ).status == "invalid"
    long = "<assumptions>\n" + "z" * 301 + "\n</assumptions>\n"
    ans = parse_answer(_file() + long, REQ)
    assert ans.status == "invalid" and "300" in ans.reason and "zzz" not in ans.reason


def test_unclosed_assumptions_is_invalid():
    assert parse_answer(_file() + "<assumptions>\na\n", REQ).status == "invalid"


def test_tags_inside_a_file_body_are_not_read():
    body = "package com.example;\n// <assumptions>\n// <blocked>x</blocked>\nclass Foo {}\n"
    ans = parse_answer(_file(body=body), REQ)
    assert ans.status == "ported" and ans.assumptions == ()


def test_blocked_must_stand_alone():
    assert parse_answer("<blocked>needs the framework</blocked>", REQ).reason == "needs the framework"
    ans = parse_answer(_file() + "<blocked>x</blocked>", REQ)
    assert ans.status == "invalid" and "alone" in ans.reason


def test_mask_token_anywhere_is_invalid():
    assert parse_answer(_file() + f"<assumptions>\n{MASK_TOKEN}\n</assumptions>", REQ).reason == "mask-token"


def test_no_blocks_at_all_is_invalid():
    ans = parse_answer("I cannot help with that.", REQ)
    assert ans.status == "invalid" and "no <file>" in ans.reason


def test_reason_never_echoes_file_content():
    secret_body = "TOPSECRETBODY\n" * 3
    for text in (_file("com/example/../X.java", secret_body), f'<file path="{PATH}">\n{secret_body}',
                 _file() + _file()):
        ans = parse_answer(text, REQ)
        assert ans.status == "invalid" and "TOPSECRETBODY" not in ans.reason


def test_non_string_input_does_not_raise():
    assert parse_answer(None, REQ).status == "no-answer"  # type: ignore[arg-type]


# --- hostile input with a time bound ---------------------------------------------------------------------------

def test_twenty_megabyte_answer_is_refused_quickly():
    ans = _timed(_file(body="a" * (20 * 1024 * 1024)))
    assert ans.status == "invalid" and "too large" in ans.reason


def test_hundred_thousand_unclosed_file_tags_on_lines():
    ans = _timed(f'<file path="{PATH}">\n' * 100_000)
    assert ans.status == "invalid"


def test_hundred_thousand_unclosed_file_tags_on_one_line():
    ans = _timed("<file " * 100_000)
    assert ans.status == "invalid"


def test_many_open_tags_with_long_paths_and_junk():
    junk = ('<file path="' + "a/" * 300 + '"' + " " * 500 + "\n") * 2000
    ans = _timed(junk)
    assert ans.status == "invalid"


def test_long_body_just_under_the_cap_is_linear():
    body = ("int x = 1; // </file> <file path=\"q\">\n" * 25_000)
    ans = _timed(_file(body="package com.example;\n" + body))
    assert ans.status in ("ported", "invalid")


def test_many_tags_outside_files():
    text = _file() + ("<assumptions>" * 50_000) + "</assumptions>" + "<registration>" * 50_000
    ans = _timed(text)
    assert ans.status == "invalid"
