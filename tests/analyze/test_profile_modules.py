"""v2.1z-em: the text functions that set profile `<modules>` aside and put them back
(`sbmig.analyze.profile_modules`). Property: `put_back(set_aside(t)[0])[0] == t` for every text `set_aside` accepts,
over combinations of odd parts; a text that already holds a marker comment is refused."""
from __future__ import annotations

import itertools

import pytest

from sbmig.analyze.profile_modules import (
    MARK,
    MARK_B64,
    SetAsideError,
    holds_marker,
    insert_into_profile,
    profile_has_modules,
    put_back,
    round_trips,
    set_aside,
)

PROLOGUES = ['', '<?xml version="1.0" encoding="UTF-8"?>\n', '﻿<?xml version="1.0"?>\r\n',
             '<!-- <modules><module>X</module></modules> -->\n', '<!DOCTYPE project [<!ENTITY e "x">]>\n']
MODULES = ['<modules><module>A</module></modules>',
           '<modules>\r\n  <module>A</module>\r\n  <module>../B</module>\r\n</modules>',
           '<modules><!-- a note --><module>A</module></modules>',                       # holds "--": base64 form
           '<modules><![CDATA[ <modules> ]]><module>A</module></modules>',
           '<m:modules xmlns:m="http://maven.apache.org/POM/4.0.0"><m:module>A</m:module></m:modules>',
           '<modules attr="a>b"><module>A</module></modules>']
PROFILES = ['<profile><id>dev</id>{m}</profile>', '<profile>{m}<id>late</id></profile>',
            '<profile><activation><activeByDefault>true</activeByDefault></activation>{m}</profile>',
            '<profile><id>p</id><build><modules><module>NOT</module></modules></build>{m}</profile>']
EXTRAS = ['', '<build><modules><module>NESTED</module></modules></build>', '<profiles/>',
          '<!-- <profiles><profile><modules/></profile></profiles> -->']


def _texts():
    for pro, mod, prof, extra in itertools.product(PROLOGUES, MODULES, PROFILES, EXTRAS):
        if extra == "<profiles/>":
            continue                                         # a second <profiles> element is not a pom
        body = prof.format(m=mod)
        yield (f'{pro}<project xmlns="http://maven.apache.org/POM/4.0.0">{extra}<profiles>{body}'
               f'<profile><id>two</id>{MODULES[0]}</profile><profile><id>e</id><modules/></profile></profiles>'
               '</project>\n')


@pytest.mark.parametrize("text", list(_texts()))
def test_put_back_of_set_aside_is_the_identity(text):
    new, rows = set_aside(text)
    assert put_back(new)[0] == text and round_trips(text)
    assert len(rows) == 2 and holds_marker(new)
    for nested in ("<build><modules><module>NOT</module></modules></build>",
                   "<build><modules><module>NESTED</module></modules></build>"):
        assert text.count(nested) == new.count(nested)                  # a <modules> not a profile child stays
    assert "<modules/>" in new                                          # an empty element is left alone
    for _pid, elem in rows:
        assert elem in text and elem not in new.replace(f"<!--{MARK} {elem}-->", "")


def test_the_base64_form_is_used_when_the_element_holds_dashes():
    text = ('<project><profiles><profile><id>dev</id><modules><!-- a --><module>A</module></modules></profile>'
            '</profiles></project>')
    new, rows = set_aside(text, "cp949")
    assert f"<!--{MARK_B64} " in new and "<!-- a -->" not in new and put_back(new, "cp949")[0] == text
    assert rows == [("dev", "<modules><!-- a --><module>A</module></modules>")]


def test_a_text_already_set_aside_is_refused():
    new, _rows = set_aside('<project><profiles><profile><id>d</id><modules><module>A</module></modules></profile>'
                           '</profiles></project>')
    with pytest.raises(SetAsideError):
        set_aside(new)
    assert not round_trips(new)


@pytest.mark.parametrize("bad", [('<project><profiles><profile><modules><module>A</module></profile></profiles>'
                                  '</project>'), '<project><!-- open', '<project><profiles></project>'])
def test_a_malformed_text_is_refused(bad):
    with pytest.raises(SetAsideError):
        set_aside(bad)
    assert not round_trips(bad)


def test_insert_into_a_profile_that_lost_its_comment():
    text = ('<project><profiles><profile><id>dev</id></profile><profile><id>prod</id><modules/></profile>'
            '</profiles></project>')
    elem = "<modules><module>A</module></modules>"
    assert profile_has_modules(text, "dev") is False and profile_has_modules(text, "x") is None
    assert insert_into_profile(text, "dev", elem) == text.replace("<id>dev</id>", "<id>dev</id>" + elem)
    assert insert_into_profile(text, "x", elem) is None
    assert insert_into_profile(text, "prod", elem) is None              # an empty <modules/> is a <modules>


def test_e6_a_5_mb_pom_with_20000_profiles_goes_through_in_seconds():
    """One tokenising pass per call; padding with properties makes the pom 5 MB."""
    import time
    prof = ("<profile><id>p{i}</id><properties><pad>" + "x" * 180 + "</pad></properties>"
            "<modules><module>M{i}</module></modules></profile>")
    text = ('<project xmlns="http://maven.apache.org/POM/4.0.0"><profiles>'
            + "".join(prof.format(i=i) for i in range(20000)) + "</profiles></project>")
    assert len(text.encode()) > 5_000_000
    t0 = time.monotonic()
    new, rows = set_aside(text)
    back, n = put_back(new)
    took = time.monotonic() - t0
    print(f"\nE6: {len(text) / 1e6:.1f} MB, 20000 profiles: set_aside + put_back {took:.2f} s")
    assert back == text and n == len(rows) == 20000 and took < 10


@pytest.mark.parametrize("body", ["sbmig:profile-modules:b64 @@@@", "sbmig:profile-modules:b64 /w==",
                                  "sbmig:profile-modules:b64 PG5vdD4=", "sbmig:profile-modules <x/>",
                                  "sbmig:profile-modules <modules><module>A</module></modules><y/>"])
def test_e8_a_marker_sbmig_did_not_write_is_left_as_it_is(body):
    """Broken base64, bytes the file's encoding cannot read, not exactly one <modules> element: no exception."""
    text = f"<project><!--{body}--></project>"
    assert put_back(text) == (text, 0) and holds_marker(text)


def test_e4_a_modules_element_without_a_module_is_not_set_aside():
    text = ('<project><profiles><profile><id>a</id><modules></modules></profile>'
            '<profile><id>b</id><modules><!-- <module>X</module> --></modules></profile>'
            '<profile><id>c</id><modules><module>Y</module></modules></profile></profiles></project>')
    new, rows = set_aside(text)
    assert [pid for pid, _e in rows] == ["c"] and put_back(new)[0] == text
    assert "<modules></modules>" in new and "<!-- <module>X</module> -->" in new
