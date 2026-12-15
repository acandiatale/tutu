"""carry_context on hostile input: entities never resolved, a 20 MB file, 10,000 beans, nesting 5,000 deep, files that
are not XML, UTF-16, a BOM, a legacy encoding, a link out of the tree. A bad file is a row, never an exception. The large
cases run in a child process with a time limit, and the test reads the child's peak memory."""
from __future__ import annotations

import json
import os
import resource
import subprocess
import sys
import textwrap
import time
from pathlib import Path

from tests.fwconvert.ctxcarry_helpers import (
    RES,
    assert_only,
    assert_parses,
    beans,
    out,
    own_carry,
    paths,
    rows,
    run,
    web_xml,
    write,
)

CTX = "src/main/resources/applicationContext.xml"
WEB = "src/main/webapp/WEB-INF/web.xml"
REPO = Path(__file__).resolve().parents[2]
CHILD_SECONDS = 120
CHILD_PEAK_MB = 1500


def _child(tmp_path: Path, script: str) -> dict:
    """Runs ``script`` in a child process (time limit) and returns its JSON line plus seconds and peak MB."""
    env = dict(os.environ, PYTHONPATH=str(REPO))
    code = textwrap.dedent(script)
    before = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    t0 = time.monotonic()
    done = subprocess.run([sys.executable, "-c", code, str(tmp_path)], env=env, cwd=str(REPO), capture_output=True,
                          text=True, timeout=CHILD_SECONDS, check=False)
    seconds = time.monotonic() - t0
    assert done.returncode == 0, done.stderr[-2000:]
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    # macOS reports bytes, Linux kilobytes
    peak_mb = max(peak, before) / (1024 * 1024 if sys.platform == "darwin" else 1024)
    data = json.loads(done.stdout.strip().splitlines()[-1])
    data.update(seconds=seconds, peak_mb=peak_mb)
    return data


CHILD_RUN = """
import json, sys, time
from pathlib import Path
from tests.fwconvert.ctxcarry_helpers import own_carry, run
root = Path(sys.argv[1])
t0 = time.monotonic()
r = run(root, own=own_carry(left=["com.example.Left"]), db_files=[])
print(json.dumps({"carry_seconds": time.monotonic() - t0, "rows": [[x.kind, x.why, x.name] for x in r.rows][:50],
                  "row_count": len(r.rows), "counts": r.counts, "files": sorted(f.path for f in r.files),
                  "errors": r.errors}))
"""


def test_entities_are_never_resolved(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOPSECRET", encoding="utf-8")
    doctype = (f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE beans [\n  <!ENTITY ext SYSTEM "file://{secret}">\n'
               '  <!ENTITY inner "inner-text">\n]>\n')
    body = beans('  <bean id="a" class="x.A"><property name="v"><value>&ext;&inner;</value></property></bean>\n'
                 '  <bean id="b" class="com.example.Left"/>\n').split("\n", 1)[1]
    write(tmp_path, {WEB: web_xml(), CTX: doctype + body})
    r = run(tmp_path, own=own_carry(left=["com.example.Left"]))
    everything = b"".join(f.data for f in r.files) + repr(r.rows).encode() + repr(r.errors).encode()
    assert b"TOPSECRET" not in everything
    assert b"inner-text" not in repr(r.rows).encode()
    if r.files:
        copy = out(r, f"{RES}/applicationContext.xml")
        # the declaration is copied as written and the references stay unresolved
        assert copy.count(b"inner-text") == 1
        assert b"&ext;&inner;" in copy and b'id="b"' not in copy
    else:
        assert rows(r)[0][:2] == ("context", "unreadable")


def test_a_20_mb_file_is_a_row_and_bounded(tmp_path):
    big = beans("  <bean id=\"pad\" class=\"x.Pad\"/>\n" + "  <!-- " + "x" * (20 * 1024 * 1024) + " -->\n")
    write(tmp_path, {WEB: web_xml(), CTX: big,
                     "src/main/resources/huge-undeclared.xml": big})
    got = _child(tmp_path, CHILD_RUN)
    assert ["context", "unreadable", CTX] in got["rows"]
    # an undeclared large file is recognised as a Spring file from its head
    assert ["context", "not-declared", "src/main/resources/huge-undeclared.xml"] in got["rows"]
    assert got["files"] == []
    assert got["seconds"] < 60 and got["peak_mb"] < CHILD_PEAK_MB, got


def test_ten_thousand_beans_cascade_in_linear_work(tmp_path):
    chain = ['  <bean id="b0" class="com.example.Left"/>\n']
    chain += [f'  <bean id="b{i}" class="x.B" p:prev-ref="b{i - 1}"/>\n' for i in range(1, 5000)]
    chain += [f'  <bean id="k{i}" class="x.K"><property name="n" value="{i}"/></bean>\n' for i in range(5000)]
    write(tmp_path, {WEB: web_xml(), CTX: beans("".join(chain))})
    got = _child(tmp_path, CHILD_RUN)
    assert got["row_count"] == 5000
    assert got["counts"]["beans"] == 5000
    assert got["carry_seconds"] < 30 and got["peak_mb"] < CHILD_PEAK_MB, got


def test_nesting_5000_deep_is_a_row_not_a_crash(tmp_path):
    depth = 5000
    inner = "".join('<bean class="x.N"><property name="n">' for _ in range(depth)) + "<null/>" + \
        "".join("</property></bean>" for _ in range(depth))
    write(tmp_path, {WEB: web_xml(), CTX: beans(f'  <bean id="deep" class="x.D"><property name="n">{inner}'
                                                "</property></bean>\n")})
    got = _child(tmp_path, CHILD_RUN)
    assert got["rows"] == [["context", "unreadable", CTX]]
    assert got["seconds"] < 60 and got["peak_mb"] < CHILD_PEAK_MB, got


def test_files_that_are_not_xml_utf16_or_a_link_out_of_the_tree(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "linked.xml").write_text(beans('  <bean id="x" class="x.X"/>\n'), encoding="utf-8")
    project = tmp_path / "project"
    write(project, {
        WEB: web_xml("classpath:notxml.xml classpath:utf16.xml classpath:linked.xml classpath:other-root.xml"),
        "src/main/resources/notxml.xml": "this is not XML at all <<<",
        "src/main/resources/utf16.xml": beans('  <bean id="u" class="x.U"/>\n').replace(
            'encoding="UTF-8"', 'encoding="UTF-16"').encode("utf-16"),
        "src/main/resources/other-root.xml": '<?xml version="1.0"?><project><x/></project>',
    })
    os.symlink(outside / "linked.xml", project / "src/main/resources/linked.xml")
    r = run(project)
    assert rows(r) == [("context", "unresolved", "classpath:linked.xml"),
                       ("context", "unreadable", "src/main/resources/notxml.xml"),
                       ("context", "unreadable", "src/main/resources/utf16.xml"),
                       ("context", "unreadable", "src/main/resources/other-root.xml"),
                       ("resource", "unreadable", "linked.xml")]
    assert r.files == [] and r.errors == []


def test_a_bom_and_a_legacy_encoding_keep_their_bytes(tmp_path):
    bom = b"\xef\xbb\xbf" + beans('  <bean id="keep" class="x.K"/>\n  <bean id="gone" class="com.example.Left"/>\n'
                                  ).encode()
    euc = beans('  <!-- 한글 설명 -->\n  <bean id="txMgr" class="org.springframework.jdbc.datasource.'
                'DataSourceTransactionManager"/>\n  <bean id="svc" class="x.S" p:tx-ref="txMgr"/>\n').replace(
        'encoding="UTF-8"', 'encoding="EUC-KR"').encode("euc-kr")
    write(tmp_path, {WEB: web_xml("classpath:bom.xml classpath:euc.xml"),
                     "src/main/resources/bom.xml": bom, "src/main/resources/euc.xml": euc})
    r = run(tmp_path, own=own_carry(left=["com.example.Left"]))
    copy = out(r, f"{RES}/bom.xml")
    assert copy.startswith(b"\xef\xbb\xbf")
    assert_only(bom, copy, removed=['id="gone"'])
    euc_copy = out(r, f"{RES}/euc.xml")
    assert "한글 설명".encode("euc-kr") in euc_copy
    assert b'<alias name="transactionManager" alias="txMgr"/>' in euc_copy
    assert_only(euc, euc_copy, removed=['id="txMgr"'], added=['alias name="transactionManager"'])
    assert r.imports == ["classpath:bom.xml", "classpath:euc.xml"]
    assert_parses(r)


def test_a_broken_web_xml_never_raises(tmp_path):
    write(tmp_path, {WEB: "<web-app><context-param><param-name>contextConfigLocation",
                     CTX: beans('  <bean id="a" class="x.A"/>\n')})
    r = run(tmp_path)
    assert r.errors == [] or all("stopped" not in e for e in r.errors)
    # with no declaration read, the root is found by name
    assert paths(r) == [f"{RES}/applicationContext.xml"]
