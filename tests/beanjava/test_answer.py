"""Answer parser (contract v2.1z-dv part 3, "Answer format"), on shapes real model answers had."""
from __future__ import annotations

import time

import pytest

from sbmig.beanjava.answer import parse_answer
from sbmig.beanjava.model import Target, XmlFile

FOLDER = "stock-web/src/main/java/com/example/stock/boot/config"
PATH = f"{FOLDER}/ApplicationContextBeanConfig.java"
FILE = XmlFile(path="stock-web/src/main/resources/applicationContext.xml", app="A.java", module="stock-web",
               target=Target("com.example.stock.boot.config", "ApplicationContextBeanConfig", PATH))
JAVA = """package com.example.stock.boot.config;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class ApplicationContextBeanConfig {

    @Bean(name = "queryLoader")
    public ExampleQueryLoader queryLoader() {
        return new ExampleQueryLoader();
    }
}
"""


def test_path_on_the_line_before_the_fence_with_keeps_and_an_ignored_xml_block():
    text = (f"{PATH}\n```java\n{JAVA}```\n\n"
            '<keep-xml bean="alias shopDataSource">Java @Bean configuration cannot declare an alias.</keep-xml>\n\n'
            "src/main/resources/applicationContext.xml\n```xml\n<beans/>\n```\n")
    a = parse_answer(text, FILE)
    assert a.status == "ok"
    assert list(a.files) == [PATH] and a.files[PATH] == JAVA
    assert a.kept == ("alias shopDataSource",)


def test_path_as_the_first_line_inside_the_fence():
    # three of the nine mid-model answers of the measurement did this
    a = parse_answer(f"```java\n{PATH}\n{JAVA}```", FILE)
    assert a.status == "ok" and a.files[PATH] == JAVA


@pytest.mark.parametrize("before", [f"`{PATH}`", f"**{PATH}**", f"### {PATH}", f"File: {PATH}", f"{PATH}:",
                                    f"- `{PATH}`"])
def test_markdown_decoration_around_the_path(before):
    assert parse_answer(f"{before}\n```java\n{JAVA}```\n", FILE).files[PATH] == JAVA


def test_path_as_a_comment_inside_the_fence_and_a_helper_file():
    helper = f"{FOLDER}/Refs.java"
    text = (f"```java\n// {PATH}\n{JAVA}```\n{helper}\n````java\npackage com.example.stock.boot.config;\n"
            "final class Refs {}\n````\n")
    a = parse_answer(text, FILE)
    assert list(a.files) == [PATH, helper]


def test_main_file_comes_first_whatever_the_order():
    helper = f"{FOLDER}/Refs.java"
    a = parse_answer(f"{helper}\n```java\nclass Refs {{}}\n```\n{PATH}\n```java\n{JAVA}```\n", FILE)
    assert list(a.files) == [PATH, helper]


def test_only_keeps_is_a_valid_answer():
    a = parse_answer('<keep-xml bean="a">x</keep-xml>\n<keep-xml bean="b"/>\n', FILE)
    assert (a.status, a.files, a.kept) == ("ok", {}, ("a", "b"))


def test_keep_tags_inside_a_fence_are_not_read():
    a = parse_answer(f'{PATH}\n```java\n// <keep-xml bean="x">no</keep-xml>\n{JAVA}```\n', FILE)
    assert a.kept == ()


def test_crlf_is_read_as_lf():
    a = parse_answer(f"{PATH}\r\n```java\r\n{JAVA}```\r\n".replace("\n", "\r\n").replace("\r\r", "\r"), FILE)
    assert a.files[PATH] == JAVA


@pytest.mark.parametrize("text,reason", [
    ("", "empty"),
    ("x" * 700_000, "too-large"),
    ("a\x00b", "nul"),
    (f"{PATH}\n```java\n{JAVA}", "unclosed-fence"),
    ("Here it is:\n```java\nclass A {}\n```\n", "no-path"),
    (f"{PATH}\n```java\nA\n```\n{PATH}\n```java\nB\n```\n", "file-twice"),
    ("".join(f"{FOLDER}/F{i}.java\n```java\nclass F{i} {{}}\n```\n" for i in range(3)), "too-many-files"),
    ("just words", "no-java-block"),
    ('<keep-xml bean="a">never closed', "keep-tag"),
    ("<keep-xml name='a'></keep-xml>", "keep-tag"),
])
def test_invalid_shapes(text, reason):
    a = parse_answer(text, FILE)
    assert (a.status, a.reason) == ("no-answer" if reason == "empty" else "invalid", reason)


def test_the_parser_is_linear_on_hostile_answers():
    hostile = ["```java\n" * 100_000, "<keep-xml " * 50_000, ('<keep-xml bean="a">' * 25_000), "`" * 500_000]
    for text in hostile:
        t0 = time.monotonic()
        parse_answer(text, FILE)
        assert time.monotonic() - t0 < 2.0
