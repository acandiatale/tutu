"""v2.1z-eg: the `usage:` block of an advisory entry (knowledge/libraries/advisories.yml) is validated; a bad block is
dropped alone and the entry stays."""
from __future__ import annotations

from pathlib import Path

import yaml

from sbmig.advisory.catalog import AdvisoryCatalog
from sbmig.core.models import USAGE_TEXT_KEYS

REPO = Path(__file__).resolve().parents[2]
SHIPPED = REPO / "knowledge/libraries/advisories.yml"


def _shipped_usage() -> dict:
    data = yaml.safe_load(SHIPPED.read_text(encoding="utf-8"))
    return next(a for a in data["advisories"] if a["id"] == "ehcache2")["usage"]


def _catalog(usage) -> AdvisoryCatalog:
    return AdvisoryCatalog.from_dict({"advisories": [{"id": "ex", "library": "ehcache2", "title": "Example",
                                                       "usage": usage}]}, "test.yml")


def test_shipped_block_is_valid_and_complete(cfg):
    cat = AdvisoryCatalog.from_files([SHIPPED])
    spec = cat.get("ehcache2").usage
    assert spec is not None and spec.problems() == []
    assert spec.adapter_package == "org.springframework.cache.ehcache" and spec.library_package == "net.sf.ehcache"
    assert spec.config_files == ["ehcache.xml"] and spec.auto_settings == ["spring.cache.ehcache."]
    assert not [p for p in cat.check(cfg) if "usage" in p]
    assert all(getattr(spec, f"{k}_ko").strip() for k in USAGE_TEXT_KEYS)


def test_no_other_advisory_has_a_usage_block():
    """Guard: only ehcache2 carries the block in this increment; every other entry renders as before."""
    cat = AdvisoryCatalog.from_files([SHIPPED])
    assert [e.id for e in cat.entries if e.usage is not None] == ["ehcache2"]


def test_bad_block_is_dropped_alone():
    bad = {**_shipped_usage(), "direct": "no placeholder here", "adapter_package": "Not A Package"}
    cat = _catalog(bad)
    assert cat.get("ex") is not None and cat.get("ex").usage is None
    msg = " ".join(cat.load_problems)
    assert "usage dropped" in msg and "text direct needs {files}" in msg and "adapter_package" in msg


def test_unknown_placeholder_unknown_key_and_missing_text():
    u = _shipped_usage()
    for broken, want in (({**u, "auto_ko": "{file}"}, "unknown placeholder"),
                         ({**u, "extra": "x"}, "unknown key(s) extra"),
                         ({k: v for k, v in u.items() if k != "declared"}, "declared"),
                         ({**u, "adapter_todo": "{files}"}, "must not have {files}"),
                         ({**u, "config_files": ["conf/ehcache.xml"]}, "plain file name"),
                         ({**u, "auto_settings": ["spring cache"]}, "setting key name"),
                         ("text", "must be a mapping")):
        cat = _catalog(broken)
        assert cat.get("ex").usage is None and want in " ".join(cat.load_problems), want


def test_check_names_missing_korean(cfg):
    u = {k: v for k, v in _shipped_usage().items() if k != "partial_ko"}
    cat = _catalog(u)
    assert cat.get("ex").usage is not None
    assert any("partial_ko" in p for p in cat.check(cfg))
    assert cat.get("ex").usage.text("partial", "ko") == cat.get("ex").usage.text("partial")


def test_entry_without_block_has_none():
    cat = AdvisoryCatalog.from_dict({"advisories": [{"id": "ex", "library": "ehcache2", "title": "Example"}]})
    assert cat.get("ex").usage is None and cat.load_problems == []


def test_mention_keys_validated():
    """v2.1z-eg K3: `mention_globs` never reads `*.java`; `mention` needs {files}."""
    u = _shipped_usage()
    assert u["mention_globs"] == ["*.kt", "*.groovy", "spring.factories"]
    for broken, want in (({**u, "mention_globs": ["*.java"]}, "not *.java"),
                         ({**u, "mention_globs": ["*"]}, "not *.java"),
                         ({**u, "mention_globs": ["src/*.kt"]}, "not *.java"),
                         ({**u, "mention": "no files"}, "text mention needs {files}"),
                         ({**u, "mention_ko": "없음"}, "text mention_ko needs {files}"),
                         ({k: v for k, v in u.items() if k != "mention"}, "mention")):
        cat = _catalog(broken)
        assert cat.get("ex").usage is None and want in " ".join(cat.load_problems), want


def test_a_literal_java_name_is_refused_in_mention_globs():
    cat = _catalog({**_shipped_usage(), "mention_globs": ["Foo.java"]})
    assert cat.get("ex").usage is None and "not *.java" in " ".join(cat.load_problems)
