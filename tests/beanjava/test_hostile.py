"""Hostile input for the survey (contract v2.1z-dv part 10): every case ends quickly and never raises."""
from __future__ import annotations

import os
import time

import pytest

from sbmig.beanjava import survey
from tests.beanjava._project import APP, NS, RES, beans, cfg, project

LIMIT_S = 5.0
PLAIN = '    <bean id="a" class="com.example.shop.A"/>\n'


def timed(root, **kw):
    t0 = time.monotonic()
    s = survey(root, [APP], cfg=kw.pop("c", cfg()), **kw)
    assert time.monotonic() - t0 < LIMIT_S
    return s


def test_a_two_megabyte_file_is_too_large_before_decoding(tmp_path):
    body = PLAIN * (2 * 1024 * 1024 // len(PLAIN))
    root = project(tmp_path / "p", {"big.xml": beans(body)})
    assert [f.why for f in timed(root).files] == ["too-large"]


def test_a_two_megabyte_file_under_a_large_cap_is_read_in_linear_time(tmp_path):
    n = 2 * 1024 * 1024 // 60
    body = "".join(f'    <bean id="b{i}" class="com.example.shop.A"/>\n' for i in range(n))
    root = project(tmp_path / "p", {"big.xml": beans(body)})
    s = timed(root, c=cfg(max_xml_kb=4096))
    assert s.files[0].why == "" and len(s.files[0].elements) == n


def test_deep_nesting_is_unreadable(tmp_path):
    depth = 5000
    inner = '<bean id="d" class="x.D"><property name="p">' + "<list>" * depth + "</list>" * depth + "</property></bean>"
    root = project(tmp_path / "p", {"deep.xml": beans("    " + inner + "\n")})
    assert [f.why for f in timed(root, c=cfg(max_xml_kb=1024)).files] == ["unreadable"]


def test_billion_laughs_is_not_expanded(tmp_path):
    lol = ['<!ENTITY lol "lol">'] + [f'<!ENTITY lol{i} "{("&lol%s;" % ("" if i == 1 else i - 1)) * 10}">'
                                     for i in range(1, 10)]
    xml = ('<?xml version="1.0"?>\n<!DOCTYPE beans [\n' + "\n".join(lol) + "\n]>\n"
           f'<beans {NS}>\n    <bean id="a" class="x.A"><property name="v" value="&lol9;"/></bean>\n</beans>\n')
    root = project(tmp_path / "p", {"lol.xml": xml})
    s = timed(root)
    f = s.files[0]
    # either unreadable or read with the entity left alone: never expanded
    assert f.why in ("unreadable", "nothing-offered") or not f.elements[0].offered


def test_an_external_entity_is_never_fetched(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOPSECRET", encoding="utf-8")
    xml = (f'<?xml version="1.0"?>\n<!DOCTYPE beans [<!ENTITY x SYSTEM "file://{secret}">]>\n'
           f'<beans {NS}>\n    <bean id="a" class="x.A" p:v="&x;"/>\n</beans>\n')
    root = project(tmp_path / "p", {"ext.xml": xml})
    f = timed(root).files[0]
    assert "TOPSECRET" not in f.masked


def test_a_link_is_not_followed(tmp_path):
    root = project(tmp_path / "p", {}, ["classpath:link.xml", "classpath:dirlink/a.xml"])
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.xml").write_text(beans(PLAIN), encoding="utf-8")
    (root / RES).mkdir(parents=True, exist_ok=True)
    os.symlink(outside / "a.xml", root / RES / "link.xml")
    os.symlink(outside, root / RES / "dirlink")
    s = timed(root)
    assert s.files == [] and s.unresolved == 2


def test_a_directory_named_like_an_xml_file_is_not_a_file(tmp_path):
    root = project(tmp_path / "p", {}, ["classpath:x.xml"])
    (root / RES / "x.xml").mkdir(parents=True)
    s = timed(root)
    assert s.files == [] and s.unresolved == 1


def test_crlf_and_a_bom_are_read(tmp_path):
    data = b"\xef\xbb\xbf" + beans(PLAIN).replace("\n", "\r\n").encode("utf-8")
    root = project(tmp_path / "p", {"crlf.xml": data})
    f = timed(root).files[0]
    assert f.why == "" and f.elements[0].offered
    assert data[f.elements[0].start:f.elements[0].end].startswith(b"<bean")


def test_utf16_is_unreadable(tmp_path):
    data = beans(PLAIN).replace('encoding="UTF-8"', 'encoding="UTF-16"').encode("utf-16")
    root = project(tmp_path / "p", {"u16.xml": data})
    assert [f.why for f in timed(root).files] == ["unreadable"]


def test_euc_kr_is_read_with_its_offsets(tmp_path):
    text = beans('    <!-- 주문 저장소 -->\n    <bean id="a" class="x.A" p:title="주문"/>\n')
    data = text.replace('encoding="UTF-8"', 'encoding="EUC-KR"').encode("euc-kr")
    root = project(tmp_path / "p", {"kr.xml": data})
    f = timed(root).files[0]
    assert f.why == "" and f.encoding in ("euc_kr", "euc-kr")
    # no comment text is sent to the model; the element's own text is
    assert 'p:title="주문"' in f.masked and "주문 저장소" not in f.masked and "<!---->" in f.masked


@pytest.mark.parametrize("n", [3000])
def test_many_imports_in_a_cycle_end_at_the_file_cap(tmp_path, n):
    xmls = {f"f{i}.xml": beans(f'    <import resource="f{(i + 1) % n}.xml"/>\n    <bean id="b{i}" class="x.B"/>\n')
            for i in range(n)}
    root = project(tmp_path / "p", xmls, ["classpath:f0.xml"])
    s = timed(root)
    assert len(s.files) == 2000 and s.unresolved == 1
    assert sum(1 for f in s.files if f.why == "") == 40


def test_a_fan_out_of_a_thousand_files_with_a_thousand_imports_each_ends(tmp_path):
    n = 1000
    body = "".join(f'    <import resource="f{j}.xml"/>\n' for j in range(n))
    root = project(tmp_path / "p", {f"f{i}.xml": beans(body) for i in range(n)}, ["classpath:f0.xml"])
    s = timed(root)
    whys = {f.why for f in s.files}
    # the survey's own budget runs out: the files not read yet are unreadable, the import count unresolved
    assert whys <= {"nothing-offered", "unreadable"} and "unreadable" in whys and s.unresolved > 0
    assert not any(f.deletable for f in s.files)
