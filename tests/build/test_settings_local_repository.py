"""`<localRepository>` is read from a real element only: never from the commented example of Maven's stock
global settings.xml, never from a broken file, never with entities resolved."""
from __future__ import annotations

import glob
from pathlib import Path

import pytest

from sbmig.build import pomless
from sbmig.build.mvn import local_repo_path, settings_local_repository
from sbmig.core.config import load_config

STOCK = """<?xml version="1.0" encoding="UTF-8"?>
<!--
Licensed to the Apache Software Foundation (ASF)
-->
<settings xmlns="http://maven.apache.org/SETTINGS/1.2.0"
          xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
          xsi:schemaLocation="http://maven.apache.org/SETTINGS/1.2.0 https://maven.apache.org/xsd/settings-1.2.0.xsd">
  <!-- localRepository
   | The path to the local repository maven will use to store artifacts.
   |
   | Default: ${user.home}/.m2/repository
  <localRepository>/path/to/local/repo</localRepository>
  -->
  <pluginGroups>
  </pluginGroups>
</settings>
"""


def _write(tmp_path: Path, text: str | bytes, name: str = "settings.xml") -> Path:
    p = tmp_path / name
    if isinstance(text, bytes):
        p.write_bytes(text)
    else:
        p.write_text(text, encoding="utf-8")
    return p


def test_the_commented_example_of_the_stock_settings_is_no_value(tmp_path):
    assert settings_local_repository(_write(tmp_path, STOCK)) is None


def test_a_real_element_is_read_and_trimmed(tmp_path):
    p = _write(tmp_path, '<settings xmlns="http://maven.apache.org/SETTINGS/1.2.0">'
                         "<localRepository>\n  /data/m2  \n</localRepository></settings>")
    assert settings_local_repository(p) == "/data/m2"


def test_a_real_element_beside_the_commented_example_wins(tmp_path):
    text = STOCK.replace("<pluginGroups>", "<localRepository>${user.home}/repo2</localRepository>\n  <pluginGroups>")
    assert settings_local_repository(_write(tmp_path, text)) == "${user.home}/repo2"


@pytest.mark.parametrize("value", ["", "   ", "\n\t"])
def test_an_empty_or_blank_element_is_no_value(tmp_path, value):
    assert settings_local_repository(_write(tmp_path, f"<settings><localRepository>{value}</localRepository>"
                                                      "</settings>")) is None


def test_an_element_that_is_not_a_child_of_the_root_does_not_count(tmp_path):
    p = _write(tmp_path, "<settings><profiles><profile><localRepository>/x</localRepository></profile></profiles>"
                         "</settings>")
    assert settings_local_repository(p) is None


@pytest.mark.parametrize("text", [
    "<settings><localRepository>/x</localRepository>",           # not closed
    "<settings><localRepository>/x</settings>",                    # mismatched
    "",                                                            # empty file
    "\x00\x01 not xml",
])
def test_a_broken_file_gives_no_value_and_never_raises(tmp_path, text):
    assert settings_local_repository(_write(tmp_path, text)) is None


def test_entities_are_never_resolved(tmp_path):
    p = _write(tmp_path, '<?xml version="1.0"?>\n<!DOCTYPE settings [<!ENTITY r "/evil">]>\n'
                         "<settings><localRepository>&r;</localRepository></settings>")
    assert settings_local_repository(p) is None
    ext = _write(tmp_path, '<?xml version="1.0"?>\n<!DOCTYPE settings [<!ENTITY r SYSTEM "file:///etc/passwd">]>\n'
                           "<settings><localRepository>&r;</localRepository></settings>", "ext.xml")
    assert settings_local_repository(ext) is None


def test_ms949_bytes_are_read_by_their_declaration_and_without_one(tmp_path):
    body = "<settings><!-- 로컬 저장소 --><localRepository>/data/저장소</localRepository></settings>"
    declared = _write(tmp_path, ('<?xml version="1.0" encoding="MS949"?>\n' + body).encode("cp949"), "a.xml")
    assert settings_local_repository(declared) == "/data/저장소"
    wrong_header = _write(tmp_path, ('<?xml version="1.0" encoding="UTF-8"?>\n' + body).encode("cp949"), "b.xml")
    assert settings_local_repository(wrong_header) == "/data/저장소"
    bare = _write(tmp_path, body.encode("cp949"), "c.xml")
    assert settings_local_repository(bare) == "/data/저장소"


def test_a_missing_path_or_none_is_no_value(tmp_path):
    assert settings_local_repository(None) is None
    assert settings_local_repository(tmp_path / "nope.xml") is None
    assert settings_local_repository(tmp_path) is None


def test_maven_local_repo_ignores_the_stock_global_comment(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".m2").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    gs = _write(tmp_path, STOCK, "global.xml")
    monkeypatch.setattr(pomless, "maven_global_settings", lambda cfg: gs)
    cfg = load_config(overrides={"artifacts": {"parent": {"group_id": "g", "artifact_id": "a"}},
                                 "build": {"local_repo": None, "settings_file": None}})
    assert pomless.maven_local_repo(cfg) == home / ".m2" / "repository"
    # the user settings are often a copy of the stock file: same rule there
    (home / ".m2" / "settings.xml").write_text(STOCK, encoding="utf-8")
    assert pomless.maven_local_repo(cfg) == home / ".m2" / "repository"


def test_local_repo_path_ignores_the_commented_example(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".m2").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    c = load_config(overrides={"artifacts": {"parent": {"group_id": "g", "artifact_id": "a"}},
                               "build": {"local_repo": None, "settings_file": str(_write(tmp_path, STOCK))}})
    assert local_repo_path(c) == home / ".m2" / "repository"
    (home / ".m2" / "settings.xml").write_text("<settings><localRepository>/srv/m2</localRepository></settings>",
                                               encoding="utf-8")
    assert local_repo_path(c) == Path("/srv/m2")


_REAL = sorted(glob.glob("/opt/homebrew/Cellar/maven/*/libexec/conf/settings.xml"))


@pytest.mark.skipif(not _REAL, reason="no Homebrew Maven on this machine")
def test_the_real_maven_global_settings_has_no_local_repository():
    for f in _REAL:
        assert "<localRepository>/path/to/local/repo</localRepository>" in Path(f).read_text(encoding="utf-8")
        assert settings_local_repository(f) is None
