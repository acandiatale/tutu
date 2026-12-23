"""Entry names an old archiver wrote without the ZIP language-encoding flag: the packaging check lists them under the
name the file really has, reads their content, and lists flagged and ASCII names as they are."""
from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

import pytest

from sbmig.analyze import packaged as pk
from sbmig.restructure import normalize as nz

PAGE = "notice/안내_사본.jsp"
BODY = b"<html>copy</html>"


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


def _unflagged(name: str, encoding: str, entries: dict[str, bytes], body: bytes = BODY) -> bytes:
    """An archive of `entries` plus `name`, whose bytes are `encoding` and whose UTF-8 flag is off: written under an
    ASCII placeholder of the same length, then replaced in the local header and the central directory."""
    raw = name.encode(encoding)
    mark = b"Q" * len(raw)
    data = _zip({**entries, mark.decode(): body})
    assert data.count(mark) == 2
    data = data.replace(mark, raw)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        info = next(i for i in z.infolist() if i.orig_filename == raw.decode("cp437"))
        assert not info.flag_bits & 0x800 and info.filename != name
    return data


def _listing(root: Path, war: bytes) -> dict:
    """The as-is listing of a project whose only module `APP/WEB` built `war`."""
    web = root / "APP/WEB"
    (web / "target").mkdir(parents=True)
    (web / "pom.xml").write_text(
        '<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion><groupId>g</groupId>'
        "<artifactId>w</artifactId><version>1</version><packaging>war</packaging></project>", encoding="utf-8")
    (web / "target/w-1.war").write_bytes(war)
    return pk.list_asis(root, pk.module_infos(root, ["APP/WEB/pom.xml"]), pk.ProjectFiles.walk(root), pk.Caps())


def _listed(root: Path, war: bytes) -> dict[str, tuple[str, str]]:
    """{entry path: (kind, sha256)} of that listing."""
    return {e["path"]: (e["kind"], e["sha256"]) for e in _listing(root, war)["entries"]}


@pytest.mark.parametrize("encoding", ["utf-8", "cp949"])
def test_an_unflagged_name_is_restored_and_its_content_read(encoding):
    flagged = "notice/공지.jsp"
    data = _unflagged(PAGE, encoding, {flagged: b"flagged", "index.jsp": b"ascii"})
    want = {PAGE: BODY, flagged: b"flagged", "index.jsp": b"ascii"}
    assert pk.jar_entry_digests(data, pk.Caps()) == {n: hashlib.sha256(b).hexdigest() for n, b in want.items()}
    with pk._open_zip(io.BytesIO(data), len(data), pk.Caps(), "w.war") as zf:
        assert set(zf.namelist()) == set(zf.NameToInfo) == set(want)
        assert {n: zf.read(n) for n in want} == want              # by name
        assert {i.filename: zf.read(i) for i in zf.infolist()} == want


def test_a_war_lists_the_same_paths_with_and_without_the_flag(tmp_path):
    common = {"WEB-INF/web.xml": b"<web-app><servlet/></web-app>", "index.jsp": b"home"}
    old = _listed(tmp_path / "old", _unflagged(PAGE, "utf-8", common))
    new = _listed(tmp_path / "new", _zip({**common, PAGE: BODY}))
    assert old == new
    assert old[PAGE] == ("page", hashlib.sha256(BODY).hexdigest())


def test_names_inside_a_nested_project_jar_are_restored(tmp_path):
    props = {"META-INF/maven/g/w/pom.properties": b"groupId=g\nartifactId=w\n"}
    jar = _unflagged("conf/안내.properties", "utf-8", props, b"a=1")
    listed = _listed(tmp_path, _zip({"WEB-INF/web.xml": b"<web-app/>", "WEB-INF/lib/w.jar": jar}))
    assert listed["conf/안내.properties"][0] == "resource"


def test_the_normalisation_moves_such_a_page_under_its_real_name(tmp_path):
    source = tmp_path / "DEV/html" / PAGE
    source.parent.mkdir(parents=True)
    source.write_bytes(BODY)
    war = _unflagged(PAGE, "utf-8", {"WEB-INF/web.xml": b"<web-app/>"})
    plan = nz.plan_normalization(tmp_path, _listing(tmp_path, war), {"APP/WEB"})
    assert [(m.source, m.target) for m in plan.moves] == [(f"DEV/html/{PAGE}", f"APP/WEB/src/main/webapp/{PAGE}")]
