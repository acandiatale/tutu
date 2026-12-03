"""A jar renamed by hand: the file name splitter (`stem_and_version`) and the last step of the coordinate search,
the repository search by the file name's stem (`Sha1Lookup.find_by_name`). Fake repository and fetch only."""
from __future__ import annotations

import io
import json
import os
import re
import time
import urllib.parse
import zipfile
from pathlib import Path

import pytest

from sbmig.analyze.jar_coords import (
    Sha1Lookup,
    central_name_search_url,
    parse_central_name_search,
    resolve_jar,
    resolve_jar_scan,
    stem_and_version,
)
from sbmig.build.repo_versions import RepositoryLookup as RealRepositoryLookup
from sbmig.core.models import JarCoordinate
from sbmig.report.i18n import tr_line
from sbmig.restructure.system_jars import WiredJar, bundled_jar_followup

REPO_ROOT = Path(__file__).resolve().parents[2]
SPLITS = Path(__file__).with_name("jar_name_splits.json")
CLASS = b"\xca\xfe\xba\xbe\x00\x00\x00\x34"
NEXUS = "https://nexus.invalid/repository/maven-public/"
SEARCH = "https://nexus.invalid/service/rest/v1/search?"
CENTRAL = "https://repo1.maven.org/maven2/"


def jar_bytes(*classes: str, extra: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for c in classes:
            zf.writestr(c, CLASS)
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


# ------------------------------------------------------------------------------------------------ the splitter
def _splits() -> dict[str, list[str]]:
    return json.loads(SPLITS.read_text(encoding="utf-8"))["splits"]


def test_every_name_the_fixtures_and_tests_used_splits_as_before():
    rows = _splits()
    assert len(rows) > 200
    changed = {n: (tuple(want), stem_and_version(n)) for n, want in rows.items() if stem_and_version(n) != tuple(want)}
    assert changed == {}


def test_the_names_of_the_contract_are_in_the_table():
    rows = _splits()
    assert rows["commons-lang-2.6.jar"] == ["commons-lang", "2.6"]
    assert rows["spring-web-4.3.30.RELEASE.jar"] == ["spring-web", "4.3.30.RELEASE"]
    assert rows["poi-3.9-20121203.jar"] == ["poi", "3.9"]
    assert rows["ojdbc6.jar"] == ["ojdbc6", ""]
    assert rows["log4j-1.2.17.jar"] == ["log4j", "1.2.17"]
    assert rows["javax.servlet-api-3.1.0.jar"] == ["javax.servlet-api", "3.1.0"]
    assert rows["jakarta.servlet.jsp.jstl-1.2.6.jar"] == ["jakarta.servlet.jsp.jstl", "1.2.6"]
    # a dotted tail after a version stays: these are real versions, and the cut would give another real one
    assert rows["itext-2.1.7.js6.jar"] == ["itext", "2.1.7.js6"]
    assert rows["jetty-6.1.26.hwx.jar"] == ["jetty", "6.1.26.hwx"]
    assert rows["foo-1.0.SR1.jar"] == ["foo", "1.0.SR1"]
    assert rows["xyz-1.0.0.patched.jar"] == ["xyz", "1.0.0.patched"]
    assert rows["android-json-0.0.20131108.vaadin1.jar"] == ["android-json", "0.0.20131108.vaadin1"]


_NAME_RE = re.compile(r"(?<![\w.+-])([A-Za-z0-9][\w.+-]*\.jar)(?!\w)", re.IGNORECASE)
_TEXT = {".py", ".json", ".yml", ".yaml", ".xml", ".md", ".txt", ".properties", ".jsp", ".java", ".sh", ".mf", ".tld"}


def test_every_jar_name_under_fixtures_is_in_the_table():
    """A new fixture with a new jar name adds its row (with the answer it should keep) to jar_name_splits.json."""
    names: set[str] = set()
    for dp, dns, fns in os.walk(REPO_ROOT / "fixtures"):
        dns[:] = [d for d in dns if d not in (".git", "__pycache__", "target", "node_modules")]
        for fn in fns:
            p = Path(dp) / fn
            if fn.lower().endswith(".jar"):
                names.add(fn)
            elif p.suffix.lower() in _TEXT and p.stat().st_size < 5_000_000:
                names.update(m.group(1).replace("\\", "/").rsplit("/", 1)[-1]
                             for m in _NAME_RE.finditer(p.read_text(errors="replace")))
    assert sorted(names - set(_splits())) == []


@pytest.mark.parametrize("name, expected", [
    ("AcmeFilter.1.8.object.info.jar", ("AcmeFilter", "1.8")),
    ("WEB-INF/lib/AcmeFilter.1.8.object.info.jar", ("AcmeFilter", "1.8")),
    ("SampleSecurity_1.4.jar", ("SampleSecurity", "1.4")),
    ("SampleSecurity_1.4.object.jar", ("SampleSecurity", "1.4.object")),   # the dash rule's answer stays
    ("AcmeFilter.2.0.RELEASE.jar", ("AcmeFilter", "2.0.RELEASE")),
    ("AcmeFilter.2.0-sources.jar", ("AcmeFilter", "2.0-sources")),
    ("spring-2.5.6.SEC03.jar", ("spring", "2.5.6.SEC03")),
    ("foo-1.0.0.M2.jar", ("foo", "1.0.0.M2")),
    ("hibernate-jpa-2.1-api-1.0.0.Final.jar", ("hibernate-jpa-2.1-api", "1.0.0.Final")),
])
def test_the_new_shapes(name, expected):
    assert stem_and_version(name) == expected


@pytest.mark.parametrize("name, expected", [
    ("-_..jar", ("-_.", "")),                      # only separators
    ("._-1.jar", ("._", "1")),                     # as before: the name holds no letter, it is never searched
    (".1.jar", (".1", "")),                        # a boundary at the start is no name
    ("12345.jar", ("12345", "")),                  # only digits
    ("1.2.3.jar", ("1.2.3", "")),                  # a dot boundary needs a letter in front of it
    ("한글모듈.2.0.jar", ("한글모듈.2.0", "")),       # no ASCII letter in front of the dot
    ("한글-1.0.jar", ("한글", "1.0")),              # a dash boundary as before
    ("abc-١٢.jar", ("abc", "١٢")),                 # as before: the dash rule takes any digit
    ("abc.١٢.jar", ("abc.١٢", "")),                # the dot rule takes ASCII digits only
])
def test_hostile_names(name, expected):
    assert stem_and_version(name) == expected


def test_a_300_character_name_is_split_quickly():
    long_name = "a" * 300 + ".1.0.jar"
    assert stem_and_version(long_name) == ("a" * 300, "1.0")
    many = "x" + ".1" * 150 + ".jar"
    started = time.monotonic()
    stem, ver = stem_and_version(many)
    assert (stem, ver[:3]) == ("x", "1.1") and time.monotonic() - started < 1.0
    seps = "x" + "-1a" * 100 + ".jar"
    assert stem_and_version(seps)[0].startswith("x")


def test_the_name_table_finds_a_name_that_ends_at_a_dot(cfg, tmp_path):
    kb = tmp_path / "kb"
    kb.mkdir()
    (kb / "jar_names.yml").write_text('version: 1\njars:\n  - { stem: AcmeFilter, artifact: "com.example:acmefilter" }\n',
                                     encoding="utf-8")
    cfg.kb.dir = str(kb)
    data = jar_bytes("com/example/f/F.class")
    for name, version in (("AcmeFilter.1.8.jar", "1.8"), ("AcmeFilter.1.8.RELEASE.jar", "1.8.RELEASE")):
        jc = resolve_jar(f"WEB-INF/lib/{name}", data, cfg, lookup=False)
        assert (jc.key, jc.version, jc.source) == ("com.example:acmefilter", version, "name_table")
    # another word after the version: the table does not decide, the content comparison of the name search does
    other = resolve_jar("WEB-INF/lib/AcmeFilter.1.8.object.info.jar", data, cfg, lookup=False)
    assert (other.key, other.source) == ("", "unknown")


@pytest.mark.parametrize("name, expected", [
    ("log4j.1.2.17.patched.jar", ("", "", "unknown")),
    ("log4j.1.2.17.custom.build.jar", ("", "", "unknown")),
    ("commons-io.2.4.fixed.jar", ("", "", "unknown")),
    ("log4j-1.2.17-patched.jar", ("", "", "unknown")),
    ("log4j.1.2.17.jar", ("log4j:log4j", "1.2.17", "name_table")),
    ("ojdbc6.11.2.0.4.jar", ("com.oracle.database.jdbc:ojdbc6", "11.2.0.4", "name_table")),
])
def test_a_dotted_name_hits_the_name_table_only_with_version_words_after_the_version(cfg, name, expected):
    # a jar the owners marked as patched never gets trusted coordinates from the table
    data = jar_bytes("org/apache/log4j/Logger.class", extra={"x/PATCHED": b"by the owners"})
    jc = resolve_jar(f"WEB-INF/lib/{name}", data, cfg, lookup=False)
    assert (jc.key, jc.version, jc.source) == expected


# ------------------------------------------------------------------------------------------------ the name search
class FakeRepo:
    """`RepositoryLookup` stand-in: one URL, credentials, a version list and jar bytes per coordinate."""

    def __init__(self, url, versions=None, jars=None):
        self.url, self._creds = url, ("u", "p")
        self._versions = versions or {}
        self._jars = jars or {}
        self.downloads: list[tuple[str, str, str, int]] = []

    def repository_url(self):
        return self.url

    def versions(self, g, a):
        return list(self._versions.get((g, a), []))

    def jar_bytes(self, g, a, v, classifier=None, *, max_bytes=0):
        self.downloads.append((g, a, v, max_bytes))
        return self._jars.get((g, a, v))


class Fetch:
    """Answers by URL; records every URL asked. A missing URL is answered by `default`."""

    def __init__(self, answers, default='{"items": []}'):
        self.answers, self.default, self.urls = answers, default, []

    def __call__(self, url, creds, timeout):
        self.urls.append(url)
        ans = self.answers.get(url, self.default)
        if isinstance(ans, Exception):
            raise ans
        return ans


def nexus_url(name, token=None, version="1.8"):
    q = {"repository": "maven-public", "name": name, "version": version}
    if token:
        q["continuationToken"] = token
    return SEARCH + urllib.parse.urlencode(q)


def nexus_answer(*rows, token=None):
    return json.dumps({"items": [{"group": g, "name": a, "version": v} for g, a, v in rows],
                       "continuationToken": token})


BUNDLED = {"com/example/filter/Filter.class": CLASS, "com/example/filter/Chain.class": CLASS + b"\x01",
           "com/example/filter/messages.properties": b"a=b\n"}
NAME = "AcmeFilter.1.8.object.info.jar"
GA = ("com.example", "acmefilter")
GAV = ("com.example", "acmefilter", "1.8")


def the_jar(entries=None, manifest=b"Manifest-Version: 1.0\nCreated-By: someone\n", extra=None) -> bytes:
    """A jar with BUNDLED's entries (or `entries`), a manifest and `extra` entries."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("META-INF/", b"")
        zf.writestr("META-INF/MANIFEST.MF", manifest)
        for name, data in (BUNDLED if entries is None else entries).items():
            zf.writestr(name, data)
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


def _resolve(cfg, lk, name=NAME, data=None):
    return resolve_jar_scan(f"WEB-INF/lib/{name}", the_jar() if data is None else data, cfg, lk)[0]


def _one_hit(repo_jar, **repo_kw):
    fetch = Fetch({nexus_url("AcmeFilter"): nexus_answer((*GA, "1.7"), GAV, ("com.example", "acmefilter-extras", "1.8"))})
    repo = FakeRepo(NEXUS, jars={GAV: repo_jar} if repo_jar is not None else {}, **repo_kw)
    return fetch, repo


def test_one_hit_with_the_version_and_the_same_content_is_taken(cfg):
    # the repository's jar has a signature, an index and a Maven record: none of them is compared
    repo_jar = the_jar(extra={"META-INF/maven/com.example/acmefilter/pom.properties": b"version=1.8\n",
                              "META-INF/CODESIGN.SF": b"sig", "META-INF/CODESIGN.RSA": b"sig",
                              "META-INF/CODESIGN.EC": b"sig", "META-INF/INDEX.LIST": b"idx"})
    fetch, repo = _one_hit(repo_jar)
    lk = Sha1Lookup(cfg, fetch=fetch, repo=repo)
    jc = _resolve(cfg, lk)
    assert (jc.key, jc.version, jc.source) == ("com.example:acmefilter", "1.8", "name_lookup")
    assert "has the same content as the bundled jar" in jc.note and jc.name_search == ""
    assert [u for u in fetch.urls if u.startswith(SEARCH)] == [nexus_url("AcmeFilter"), nexus_url("acmefilter")]
    assert repo.downloads == [(*GAV, cfg.intake.max_jar_bytes_scan)]


def test_a_patched_class_is_not_taken(cfg):
    patched = dict(BUNDLED, **{"com/example/filter/Chain.class": CLASS + b"\x02"})
    fetch, repo = _one_hit(the_jar())
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo), data=the_jar(patched))
    assert jc.source == "unknown" and not jc.key
    assert ("its content is not the same (entries that differ: 1 (com/example/filter/Chain.class); only in the "
            "bundled jar: 0; only in the repository's jar: 0): not taken") in jc.note
    assert jc.name_search == ("the repository search by the file name found `com.example:acmefilter:1.8`, but its "
                              "content is not the same as this jar's (entries that differ: 1; only in this jar: 0; "
                              "only in the repository's jar: 0)")


def test_an_entry_on_one_side_only_is_not_taken_both_ways(cfg):
    fetch, repo = _one_hit(the_jar(extra={"com/example/filter/Extra.class": CLASS}))
    more_there = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo))
    assert more_there.source == "unknown"
    assert "entries that differ: 0; only in the bundled jar: 0; only in the repository's jar: 1 " \
           "(com/example/filter/Extra.class)" in more_there.note
    fetch, repo = _one_hit(the_jar())
    more_here = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo),
                         data=the_jar(extra={f"com/example/x/{'Y' * 120}{i}.class": CLASS for i in range(5)}))
    assert more_here.source == "unknown" and "only in the bundled jar: 5 (" in more_here.note
    assert "…, …)" in more_here.note                                 # three names, each cut, then "…"


def test_a_jar_that_cannot_be_compared_is_not_taken(cfg):
    cfg.intake.max_jar_bytes_scan = 4096
    big = {"com/example/filter/Big.class": os.urandom(8000)}
    fetch, repo = _one_hit(the_jar(dict(BUNDLED, **big)))
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo), data=the_jar(dict(BUNDLED, **big)))
    assert jc.source == "unknown" and "could not" in jc.note
    assert jc.name_search.endswith("but its content could not be compared with this jar's (too large or not readable)")


def test_a_jar_that_cannot_be_downloaded_is_not_taken(cfg):
    fetch, repo = _one_hit(None)
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo))
    assert jc.source == "unknown" and "its jar could not be read from the repository" in jc.note
    assert "could not be compared" in jc.name_search


def test_a_bundled_jar_with_nothing_to_compare_is_not_taken(cfg):
    # only entries that are never compared: directories, a Maven record, a signature
    empty = jar_bytes(extra={"META-INF/": b"", "META-INF/maven/x/y/pom.properties": b"a=b\n", "META-INF/K.SF": b"s"})
    fetch, repo = _one_hit(empty)
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo), data=empty)
    assert jc.source == "unknown" and "holds nothing to compare" in jc.note and repo.downloads == []


def test_the_same_name_is_searched_once_per_run(cfg):
    fetch, repo = _one_hit(the_jar())
    lk = Sha1Lookup(cfg, fetch=fetch, repo=repo)
    a = _resolve(cfg, lk)
    b = _resolve(cfg, lk, name="AcmeFilter.1.8.copy.jar", data=the_jar(extra={"x/Y.class": CLASS}))
    assert a.source == "name_lookup" and b.source == "unknown"
    assert sum(1 for u in fetch.urls if u.startswith(SEARCH)) == 2               # one search: both spellings


def test_several_groups_are_not_taken_and_named(cfg):
    rows = [("com.example", "SampleSecurity", "1.4"), ("com.example.other", "samplesecurity", "1.4"),
            ("org.example", "SampleSecurity", "1.4"), ("net.example", "samplesecurity", "1.4")]
    fetch = Fetch({nexus_url("SampleSecurity", version="1.4"): nexus_answer(*rows)})
    repo = FakeRepo(NEXUS)
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo), name="SampleSecurity_1.4.jar")
    assert jc.source == "unknown" and not jc.key and repo.downloads == []
    assert "4 artifacts in the repository are named `SampleSecurity`" in jc.note
    assert jc.name_search == ("the repository search by the file name found 4 artifacts named `SampleSecurity` "
                              "(`com.example:SampleSecurity`, `com.example.other:samplesecurity`, "
                              "`org.example:SampleSecurity` and 1 more), so it is not clear which one this jar is")


def test_the_version_missing_is_not_taken(cfg):
    fetch = Fetch({nexus_url("AcmeFilter"): nexus_answer((*GA, "1.7"))})
    repo = FakeRepo(NEXUS, versions={GA: ["1.7", "1.9"]})
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo))
    assert jc.source == "unknown" and repo.downloads == []
    assert "`com.example:acmefilter` found by its file name, but the repository has no version 1.8" in jc.note
    assert jc.name_search == ("the repository search by the file name found `com.example:acmefilter`, but not this "
                              "jar's version `1.8` (it has `1.7`, `1.9`)")


@pytest.mark.parametrize("group", ["../../evil", "com.ex/../x", "com.ex</groupId><x>", "com.ex\nnewline",
                                   "com.ex\x07bell", "com.ex`tick", "  ", ".hidden", "-dash", "a" * 201])
def test_a_candidate_whose_coordinates_are_not_maven_coordinates_is_no_candidate(cfg, group):
    # the bad group is not counted: with one good group beside it the jar is taken
    fetch = Fetch({nexus_url("AcmeFilter"): nexus_answer((group, "acmefilter", "1.8"), GAV)})
    repo = FakeRepo(NEXUS, jars={GAV: the_jar()})
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo))
    assert (jc.key, jc.source) == ("com.example:acmefilter", "name_lookup")
    # alone it is nothing found
    fetch = Fetch({nexus_url("AcmeFilter"): nexus_answer((group, "acmefilter", "1.8"))})
    alone = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=FakeRepo(NEXUS, jars={GAV: the_jar()})))
    assert alone.source == "unknown" and alone.name_search == "" and group not in alone.note


def test_a_version_from_the_repository_that_is_not_a_maven_version_is_ignored(cfg):
    fetch = Fetch({nexus_url("AcmeFilter"): nexus_answer((*GA, "1.7 ; rm"))})
    repo = FakeRepo(NEXUS, versions={GA: ["1.7", "1.9\n<x>"]})
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo))
    assert jc.name_search == ("the repository search by the file name found `com.example:acmefilter`, but not "
                              "this jar's version `1.8` (it has `1.7`)")


def test_the_version_from_the_metadata_counts(cfg):
    fetch = Fetch({nexus_url("AcmeFilter"): nexus_answer((*GA, "1.7"))})
    repo = FakeRepo(NEXUS, versions={GA: ["1.7", "1.8"]}, jars={GAV: the_jar()})
    assert _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo)).source == "name_lookup"


def test_nothing_found_leaves_no_sentence(cfg):
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=Fetch({}), repo=FakeRepo(NEXUS)))
    assert jc.source == "unknown" and "not found in the repository by its file name" in jc.note
    assert jc.name_search == ""


def test_the_name_search_has_its_own_failure_rule(cfg):
    # the sha1 search answers "not found", the name search times out: two name requests, not five
    fetch = Fetch({}, default='{"items": []}')
    for i in range(5):
        fetch.answers[nexus_url(f"Vendor{i}", version="1.0")] = TimeoutError("timed out")
    lk = Sha1Lookup(cfg, fetch=fetch, repo=FakeRepo(NEXUS))
    out = [_resolve(cfg, lk, name=f"Vendor{i}_1.0.jar", data=the_jar(extra={f"v{i}/V.class": CLASS}))
           for i in range(5)]
    assert sum(1 for u in fetch.urls if u.startswith(SEARCH)) == 2
    assert sum(1 for u in fetch.urls if "search/assets?sha1=" in u) == 5      # the sha1 search goes on
    assert lk.name_dead and not lk.dead and lk.failures == 0
    assert "name search skipped" in out[4].note and all(j.name_search == "" for j in out)


def test_a_raising_fetch_never_raises(cfg):
    fetch = Fetch({}, default=RuntimeError("gateway down"))
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=FakeRepo(NEXUS)))
    assert jc.source == "unknown" and "gateway down" in jc.note and jc.name_search == ""


def test_the_switch_off_asks_nothing(cfg):
    cfg.intake.jar_lookup = False
    fetch, repo = _one_hit(the_jar())
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo))
    assert jc.source == "unknown" and fetch.urls == []


def test_a_name_without_a_version_or_with_odd_characters_is_not_searched(cfg):
    fetch = Fetch({})
    lk = Sha1Lookup(cfg, fetch=fetch, repo=FakeRepo(NEXUS))
    plain = _resolve(cfg, lk, name="AcmeFilter.jar")
    assert "the file name has no version" in plain.note
    odd = _resolve(cfg, lk, name="필터_1.0.jar")
    assert "is not an artifactId a repository search takes" in odd.note
    assert not any(u.startswith(SEARCH) for u in fetch.urls)


def test_a_repository_that_is_neither_central_nor_nexus3_is_not_searched(cfg):
    fetch = Fetch({}, default=None)
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=FakeRepo("https://repo.invalid/maven2/")))
    assert "neither Maven Central nor a Nexus 3 repository URL" in jc.note


def test_central_is_asked_again_in_lower_case(cfg):
    cfg.intake.jar_name_lookup = "on"
    hit = json.dumps({"response": {"numFound": 1, "docs": [
        {"id": "com.example:acmefilter", "g": "com.example", "a": "acmefilter", "latestVersion": "1.9",
         "versionCount": 3}]}})
    empty = json.dumps({"response": {"numFound": 0, "docs": []}})
    fetch = Fetch({central_name_search_url("AcmeFilter"): empty, central_name_search_url("acmefilter"): hit},
                  default=json.dumps({"response": {"docs": []}}))
    repo = FakeRepo(CENTRAL, versions={GA: ["1.7", "1.8", "1.9"]}, jars={GAV: the_jar()})
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo))
    assert (jc.key, jc.version, jc.source) == ("com.example:acmefilter", "1.8", "name_lookup")
    assert [u for u in fetch.urls if "q=a:" in u] == [central_name_search_url("AcmeFilter"),
                                                       central_name_search_url("acmefilter")]


def test_the_central_answer_shape():
    assert central_name_search_url("a b") == \
        "https://search.maven.org/solrsearch/select?q=a:%22a%20b%22&rows=20&wt=json"
    text = json.dumps({"response": {"docs": [{"g": "com.example", "a": "x"}, {"g": "", "a": "y"}, "junk"]}})
    assert parse_central_name_search(text) == [("com.example", "x")]
    with pytest.raises(ValueError):
        parse_central_name_search("<html/>")


# ------------------------------------------------------------------------------------------------ what follows
def test_a_jar_found_by_its_name_is_wired_as_a_compile_dependency(tmp_path, cfg):
    from tests.restructure.test_bundled_jars_restructure import _jc, _plain_ws, _plan

    ws = _plain_ws(tmp_path)
    jar = _jc("acme-seed-1.0.jar", ["com.acme.seed"], group_id="com.example", artifact_id="acme-seed",
              version="1.0", source="name_lookup")
    plan = _plan(ws, cfg, [jar], repo=lambda g, a, v: ("present", ""))
    assert [i.verdict for i in plan.items] == ["compile"]


PATH = "src/main/webapp/WEB-INF/lib/AcmeFilter.1.8.object.info.jar"


def accepted_line() -> str:
    jar = JarCoordinate(path=PATH, group_id="com.example", artifact_id="acmefilter", version="1.8",
                        source="name_lookup")
    return bundled_jar_followup(WiredJar(jar=jar, module_pom="shop-back/pom.xml", group_id="com.example",
                                         artifact_id="acmefilter", version="1.8", scope="compile"))


def system_line(name_search: str = "") -> str:
    jar = JarCoordinate(path=PATH, name_search=name_search)
    return bundled_jar_followup(WiredJar(jar=jar, module_pom="shop-back/pom.xml", group_id="com.example",
                                         artifact_id="AcmeFilter", version="1.8", scope="system",
                                         copied_to="shop-back/lib/AcmeFilter.1.8.object.info.jar",
                                         placeholder=True))


SEVERAL = ("the repository search by the file name found 4 artifacts named `SampleSecurity` (`com.example:SampleSecurity`, "
           "`com.example.other:samplesecurity`, `org.example:SampleSecurity` and 1 more), so it is not clear which one "
           "this jar is")
NO_VERSION = ("the repository search by the file name found `com.example:acmefilter`, but not this jar's version `1.8` "
              "(it has `1.7`, `1.9`)")
NO_VERSIONS = "the repository search by the file name found `com.example:acmefilter`, but not this jar's version `1.8` (it lists no version)"
DIFFERS = ("the repository search by the file name found `com.example:acmefilter:1.8`, but its content is not the same "
           "as this jar's (entries that differ: 1; only in this jar: 0; only in the repository's jar: 2)")
NOT_COMPARED = ("the repository search by the file name found `com.example:acmefilter:1.8`, but its content could not "
                "be compared with this jar's (too large or not readable)")
# the sample lines tests/report/test_report_i18n.py feeds to the pattern checks: the whole lines, and the added
# sentences alone (the Korean report translates a line and its added sentence separately)
SENTENCES = (SEVERAL, NO_VERSION, NO_VERSIONS, DIFFERS, NOT_COMPARED)
LINES = [accepted_line(), *(system_line(x) for x in SENTENCES), *SENTENCES]


def test_the_accepted_line_says_what_was_proven():
    assert accepted_line() == ("bundled jar `AcmeFilter.1.8.object.info.jar` wired into `shop-back/pom.xml` as a "
                               "compile dependency `com.example:acmefilter:1.8` (found in the repository by its file "
                               "name; its content is the same as the bundled jar's)")
    assert tr_line("ko", accepted_line()) == (
        "프로젝트에 포함된 jar `AcmeFilter.1.8.object.info.jar` 파일을 `shop-back/pom.xml`에 일반(compile) 의존성으로 "
        "추가했습니다(좌표 `com.example:acmefilter:1.8`). jar 안에 좌표 정보가 없어 파일 이름으로 저장소를 검색해서 "
        "찾았고, 저장소의 jar와 내용이 같습니다.")


def test_the_system_line_is_unchanged_without_a_finding():
    # the exact line the code before this search wrote (compared once with the committed function)
    assert system_line() == (
        "bundled jar `AcmeFilter.1.8.object.info.jar` (Maven coordinates unknown — no pom.properties, not in the jar "
        "name table) wired into `shop-back/pom.xml` as a system dependency `com.example:AcmeFilter:1.8` — wired by sbmig "
        "so the build sees the classes the as-is IDE build saw; publish the jar to Nexus (`mvn deploy:deploy-file "
        "-Dfile=<jar> -DgroupId=<g> -DartifactId=<a> -Dversion=<v> -Dpackaging=jar -Durl=<repository> "
        "-DrepositoryId=<id>`) and replace the system dependency with the real coordinates")


@pytest.mark.parametrize("sentence, korean", [
    (SEVERAL, ("파일 이름으로 저장소를 검색했더니 같은 이름(`SampleSecurity`)의 아티팩트가 4개(`com.example:SampleSecurity`, "
              "`com.example.other:samplesecurity`, `org.example:SampleSecurity` 외 1개) 있어, 이 jar가 어느 것인지 정할 "
              "수 없었습니다.")),
    (NO_VERSION, ("파일 이름으로 저장소를 검색해 아티팩트(`com.example:acmefilter`)를 찾았지만, 이 jar의 버전(`1.8`)은 "
                 "저장소에 없습니다(저장소에 있는 버전: `1.7`, `1.9`).")),
    (NO_VERSIONS, ("파일 이름으로 저장소를 검색해 아티팩트(`com.example:acmefilter`)를 찾았지만, 이 jar의 버전(`1.8`)은 "
                  "저장소에 없습니다(저장소에 버전 목록이 없습니다).")),
    (DIFFERS, ("파일 이름으로 저장소를 검색해 같은 이름과 버전의 jar(`com.example:acmefilter:1.8`)를 찾았지만, 내용이 이 "
              "jar와 달라 쓰지 않았습니다(내용이 다른 항목: 1개, 이 jar에만 있는 항목: 0개, 저장소 jar에만 있는 항목: 2개).")),
    (NOT_COMPARED, ("파일 이름으로 저장소를 검색해 같은 이름과 버전의 jar(`com.example:acmefilter:1.8`)를 찾았지만, 크기 "
                   "제한을 넘거나 읽을 수 없어 내용을 비교하지 못했습니다.")),
])
def test_a_finding_adds_one_sentence_in_both_languages(sentence, korean):
    plain = system_line()
    line = system_line(sentence)
    assert line == f"{plain}; {sentence}"
    ko = tr_line("ko", line)
    assert ko == f"{tr_line('ko', plain)} {korean}"
    assert "the repository search" not in ko


def test_the_sentence_is_not_written_to_json():
    jar = JarCoordinate(path=PATH, name_search=NO_VERSION)
    assert "name_search" not in jar.model_dump() and "name_search" not in jar.model_dump_json()
    assert jar.model_copy(update={"path": "x.jar"}).name_search == NO_VERSION


# A real answer of Maven Central's search (`q=a:"jsoup"`, 2026-12-03), trimmed: the response block as it came, the
# first document only (the second was a fork published under a personal group, left out here).
CENTRAL_REAL = (
    '{"responseHeader":{"status":0,"QTime":1,"params":{"q":"a:\\"jsoup\\"","core":"","indent":"off",'
    '"spellcheck":"true","fl":"id,g,a,latestVersion,p,ec,repositoryId,text,timestamp,versionCount","start":"",'
    '"spellcheck.count":"5","sort":"score desc,timestamp desc,g asc,a asc","rows":"20","wt":"json","version":"2.2"}},'
    '"response":{"numFound":2,"start":0,"docs":[{"id":"org.jsoup:jsoup","g":"org.jsoup","a":"jsoup",'
    '"latestVersion":"1.21.1","repositoryId":"central","p":"jar","timestamp":1750653921506,"versionCount":51,'
    '"text":["org.jsoup","jsoup","-sources.jar","-examples.jar",".pom","-javadoc.jar",".jar"],'
    '"ec":["-sources.jar","-examples.jar",".pom","-javadoc.jar",".jar"]}]},"spellcheck":{"suggestions":[]}}')


def test_a_real_central_answer_with_a_hit():
    assert parse_central_name_search(CENTRAL_REAL) == [("org.jsoup", "jsoup")]



# ------------------------------------------------------------------------------------------------ who is asked
def _central_hit(*docs, found=None):
    return json.dumps({"response": {"numFound": len(docs) if found is None else found, "docs": [
        {"id": f"{g}:{a}", "g": g, "a": a, "p": pk, "latestVersion": "1.9", "versionCount": 3} for g, a, pk in docs]}})


@pytest.mark.parametrize("mode, repo_url, name_requests, taken", [
    ("off", NEXUS, 0, False),
    ("off", CENTRAL, 0, False),
    ("auto", NEXUS, 2, True),          # both spellings of a name with upper case letters
    ("auto", CENTRAL, 0, False),
    ("on", NEXUS, 2, True),
    ("on", CENTRAL, 2, True),
])
def test_the_name_lookup_setting_and_the_repository_kind(cfg, mode, repo_url, name_requests, taken):
    cfg.intake.jar_name_lookup = mode
    fetch = Fetch({nexus_url("AcmeFilter"): nexus_answer(GAV),
                   central_name_search_url("AcmeFilter"): json.dumps({"response": {"numFound": 0, "docs": []}}),
                   central_name_search_url("acmefilter"): _central_hit((*GA, "jar"))},
                  default=json.dumps({"items": [], "response": {"docs": []}}))
    repo = FakeRepo(repo_url, versions={GA: ["1.8"]}, jars={GAV: the_jar()})
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo))
    asked = [u for u in fetch.urls if u.startswith(SEARCH) or "q=a:" in u]
    sha1 = [u for u in fetch.urls if "sha1=" in u or "q=1:" in u]
    assert (len(asked), len(sha1)) == (name_requests, 1)
    assert (jc.source == "name_lookup") is taken
    if not taken:
        assert "file name" not in jc.note and jc.name_search == "" and repo.downloads == []


def test_auto_on_central_leaves_the_note_as_before(cfg):
    # the notes the code before the name search wrote for the same two jars (compared once with the committed code)
    fetch = Fetch({}, default=json.dumps({"response": {"docs": []}}))
    lk = Sha1Lookup(cfg, fetch=fetch, repo=FakeRepo(CENTRAL))
    plain = _resolve(cfg, lk, data=the_jar(manifest=b"Manifest-Version: 1.0\n"))
    assert plain.note == "sha1 not found in the repository (Central)"
    titled = _resolve(cfg, lk, name="SampleSecurity_1.4.jar",
                      data=the_jar(manifest=b"Manifest-Version: 1.0\nImplementation-Title: sample\n"))
    assert titled.note == "sha1 not found in the repository (Central); manifest: Implementation-Title=sample"
    assert not any("q=a:" in u for u in fetch.urls)


def test_jar_lookup_off_wins_over_name_lookup_on(cfg):
    cfg.intake.jar_lookup = False
    cfg.intake.jar_name_lookup = "on"
    fetch = Fetch({})
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=FakeRepo(NEXUS)))
    assert fetch.urls == [] and jc.source == "unknown"


def test_an_unknown_value_is_refused_at_load():
    from pydantic import ValidationError

    from sbmig.core.config import load_config
    with pytest.raises((ValidationError, ValueError)):
        load_config(REPO_ROOT / "config" / "artifacts.local-e2e.yml", repo_root=REPO_ROOT,
                    overrides={"intake": {"jar_name_lookup": "sometimes"}})
    ok = load_config(REPO_ROOT / "config" / "artifacts.local-e2e.yml", repo_root=REPO_ROOT)
    assert ok.intake.jar_name_lookup == "auto"


# ------------------------------------------------------------------------------------------------ Central's packaging
def test_a_pom_only_document_is_no_candidate(cfg):
    cfg.intake.jar_name_lookup = "on"
    answer = _central_hit((*GA, "jar"), ("com.example.deps", "acmefilter", "pom"))
    fetch = Fetch({central_name_search_url("AcmeFilter"): answer})
    repo = FakeRepo(CENTRAL, versions={GA: ["1.8"]}, jars={GAV: the_jar()})
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo))
    assert (jc.key, jc.source) == ("com.example:acmefilter", "name_lookup")
    assert parse_central_name_search(answer) == [GA]


def test_more_documents_than_read_count_as_several_with_the_whole_count(cfg):
    cfg.intake.jar_name_lookup = "on"
    answer = _central_hit((*GA, "jar"), ("com.example.deps", "acmefilter", "pom"), found=25)
    fetch = Fetch({central_name_search_url("AcmeFilter"): answer})
    repo = FakeRepo(CENTRAL, versions={GA: ["1.8"]}, jars={GAV: the_jar()})
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo))
    assert jc.source == "unknown" and repo.downloads == []
    assert jc.name_search == ("the repository search by the file name found 25 artifacts named `AcmeFilter` "
                              "(`com.example:acmefilter` and 24 more), so it is not clear which one this jar is")
    assert [u for u in fetch.urls if "q=a:" in u] == [central_name_search_url("AcmeFilter"),
                                                       central_name_search_url("acmefilter")]


def test_more_documents_than_read_with_no_jar_among_them(cfg):
    cfg.intake.jar_name_lookup = "on"
    answer = _central_hit(("com.example.deps", "acmefilter", "pom"), found=40)
    fetch = Fetch({central_name_search_url("AcmeFilter"): answer})
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=FakeRepo(CENTRAL)))
    assert jc.name_search == ("the repository search by the file name found 40 artifacts named `AcmeFilter`, so it "
                              "is not clear which one this jar is")
    assert tr_line("ko", jc.name_search) == ("파일 이름으로 저장소를 검색했더니 같은 이름(`AcmeFilter`)의 아티팩트가 "
                                             "40개 있어, 이 jar가 어느 것인지 정할 수 없었습니다.")
    assert jc.name_search in OVERFLOW_SAMPLES


OVERFLOW_SAMPLES = [("the repository search by the file name found 40 artifacts named `AcmeFilter`, so it is not clear "
                     "which one this jar is")]
LINES += OVERFLOW_SAMPLES


# ------------------------------------------------------------------------------------------------ what is logged
def test_no_credential_reaches_the_log_or_the_note(cfg, caplog):
    from sbmig.core.urls import shown_url

    assert shown_url("https://u:secret@nexus.invalid:8443/service/rest/v1/search?repository=r&name=A") == \
        "https://nexus.invalid:8443/service/rest/v1/search?repository=r&name=A"
    fetch = Fetch({}, default=None)
    lk = Sha1Lookup(cfg, fetch=fetch, repo=FakeRepo("https://u:secret@nexus.invalid/repository/maven-public/"))
    with caplog.at_level("DEBUG", logger="sbmig.analyze.jar_coords"):
        jc = _resolve(cfg, lk)
    assert fetch.urls and all("u:secret@" in u for u in fetch.urls)          # the request itself keeps them
    assert "jar lookup: GET" in caplog.text and "secret" not in caplog.text
    assert "failed" in jc.note and "secret" not in jc.note



@pytest.mark.parametrize("error", ["http404", "invalid-url"])
def test_a_password_in_the_repository_url_reaches_no_log_note_or_record(cfg, tmp_path, caplog, monkeypatch, error):
    # the real fetch of RepositoryLookup, with urlopen replaced: no request leaves the machine
    import http.client
    import urllib.error
    import urllib.request

    seen: list[str] = []

    def fake_urlopen(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else req
        seen.append(url)
        netloc = urllib.parse.urlsplit(url).netloc
        if error == "http404" or "@" not in netloc:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        # what Python's HTTP client says for a URL with user info: the part after the first colon, as the port
        raise http.client.InvalidURL(f"nonnumeric port: '{netloc.split(':', 1)[1]}'")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    settings = tmp_path / "settings.xml"
    settings.write_text("<settings/>\n", encoding="utf-8")
    cfg.build.settings_file = str(settings)
    cfg.build.repository_url = "https://deploy:S3cretPw@nexus.invalid/repository/maven-public/"
    cfg.intake.jar_name_lookup = "on"
    repo = RealRepositoryLookup(cfg)
    with caplog.at_level("DEBUG"):
        jc = _resolve(cfg, Sha1Lookup(cfg, repo=repo))
        repo.versions("com.example", "acmefilter")
        answers = repo.file_answers("com.example", "acmefilter", "1.8", "pom")
    # the requests to that repository keep the URL as configured (Central is in the repository set too)
    assert seen and all("S3cretPw" in u for u in seen if "nexus.invalid" in u)
    records = [jc.note, jc.name_search, *repo.url_notes, repo.remote_failures("com.example", "acmefilter"),
               *(f"{u} {o}" for u, o in repo.lookup_trace("com.example", "acmefilter")),
               *(" ".join(a) for a in answers), repo._lookup("com.example", "acmefilter")[2],
               repo.candidates("com.example:acmefilter", "1.0").error or ""]
    assert "jar lookup: GET" in caplog.text and "release lookup" in caplog.text
    assert "S3cretPw" not in caplog.text and "deploy:" not in caplog.text
    assert not any("S3cretPw" in r for r in records)


# ------------------------------------------------------------------------------------------------ manifests
MF = b"Manifest-Version: 1.0\r\nCreated-By: someone\r\n"


def _manifest_case(cfg, ours_mf, theirs_mf):
    fetch = Fetch({nexus_url("AcmeFilter"): nexus_answer(GAV)})
    repo = FakeRepo(NEXUS, jars={GAV: the_jar(manifest=theirs_mf)})
    return _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo), data=the_jar(manifest=ours_mf))


@pytest.mark.parametrize("ours, theirs", [
    (MF, MF + b"Multi-Release: true\r\n"),
    (MF, MF + b"Multi-Release: true"),                                  # a last line without a newline
    (MF, MF + b"Multi-Release: tr\r\n ue\r\n"),                       # a continuation inside the value
    (b"Name: p/\r\nMulti-Release: true\r\n", b"Manifest-Version: 1.0\r\n\r\nName: p/\r\nMulti-Release: true\r\n"),
    (MF + b"Implementation-Version: 9.9-patched\r\n", MF + b"Implementation-Version: 1.8\r\n"),
    (MF, MF.replace(b"someone", b"another")),                          # even a build stamp: the bytes decide
])
def test_a_manifest_with_other_bytes_is_not_taken(cfg, ours, theirs):
    jc = _manifest_case(cfg, ours, theirs)
    assert jc.source == "unknown"
    assert "entries that differ: 1 (META-INF/MANIFEST.MF)" in jc.note
    assert jc.name_search == ("the repository search by the file name found `com.example:acmefilter:1.8`, but its "
                              "content is not the same as this jar's (entries that differ: 1; only in this jar: 0; only "
                              "in the repository's jar: 0)")


def test_the_same_manifest_bytes_are_taken(cfg):
    assert _manifest_case(cfg, MF, MF).source == "name_lookup"


def test_a_manifest_on_one_side_only_is_not_taken(cfg):
    fetch = Fetch({nexus_url("AcmeFilter"): nexus_answer(GAV)})
    bare = io.BytesIO()
    with zipfile.ZipFile(bare, "w") as zf:
        for name, data in BUNDLED.items():
            zf.writestr(name, data)
    repo = FakeRepo(NEXUS, jars={GAV: the_jar()})
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo), data=bare.getvalue())
    assert jc.source == "unknown" and "only in the repository's jar: 1 (META-INF/MANIFEST.MF)" in jc.note


# ------------------------------------------------------------------------------------------------ signature files
def test_only_files_directly_in_meta_inf_are_signature_files(cfg):
    fetch = Fetch({nexus_url("AcmeFilter"): nexus_answer(GAV)})
    signed = {"META-INF/CODESIGN.SF": b"a", "META-INF/CODESIGN.RSA": b"b", "META-INF/CODESIGN.EC": b"c"}
    repo = FakeRepo(NEXUS, jars={GAV: the_jar(extra=signed)})
    assert _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo)).source == "name_lookup"
    for deeper in ({"META-INF/services/p.SF": b"x"}, {"META-INF/resources/key.RSA": b"y"}):
        repo = FakeRepo(NEXUS, jars={GAV: the_jar()})
        jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo), data=the_jar(extra=deeper))
        assert jc.source == "unknown" and "only in this jar: 1;" in jc.name_search


# ------------------------------------------------------------------------------------------------ the whole answer
def test_central_asks_both_spellings_and_merges(cfg):
    cfg.intake.jar_name_lookup = "on"
    fetch = Fetch({central_name_search_url("AcmeFilter"): _central_hit(("com.vendor", "AcmeFilter", "jar")),
                   central_name_search_url("acmefilter"): _central_hit(("org.other", "acmefilter", "jar"))})
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=FakeRepo(CENTRAL)))
    assert jc.source == "unknown" and "found 2 artifacts named `AcmeFilter`" in jc.name_search


def test_nexus_sends_the_version_and_filters_it_too(cfg):
    # a server that ignores `version` answers every version: only the g:a with this version counts
    fetch = Fetch({nexus_url("AcmeFilter"): nexus_answer(("org.other", "acmefilter", "2.0"), GAV)})
    repo = FakeRepo(NEXUS, jars={GAV: the_jar()})
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo))
    assert (jc.key, jc.source) == ("com.example:acmefilter", "name_lookup")
    assert all("version=1.8" in u for u in fetch.urls if u.startswith(SEARCH))


def test_an_answer_cut_by_the_page_limit_is_not_taken(cfg):
    answers = {}
    for spelling in ("AcmeFilter", "acmefilter"):
        for page in range(3):
            token = None if page == 0 else str(page)
            answers[nexus_url(spelling, token)] = nexus_answer(GAV, token=str(page + 1))
    fetch = Fetch(answers)
    repo = FakeRepo(NEXUS, jars={GAV: the_jar()})
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo))
    assert jc.source == "unknown" and repo.downloads == []
    assert jc.name_search == TOO_LONG
    assert "was too long to read to the end (3 pages)" in jc.note


def test_a_huge_count_is_bounded_in_the_sentence(cfg):
    cfg.intake.jar_name_lookup = "on"
    answer = _central_hit((*GA, "jar"), found=10 ** 18)
    fetch = Fetch({central_name_search_url("AcmeFilter"): answer})
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=FakeRepo(CENTRAL)))
    assert jc.name_search == HUGE
    assert tr_line("ko", HUGE) == ("파일 이름으로 저장소를 검색했더니 같은 이름(`AcmeFilter`)의 아티팩트가 10,000개 이상"
                                   "(`com.example:acmefilter` 외 다수) 있어, 이 jar가 어느 것인지 정할 수 "
                                   "없었습니다.")


def test_the_local_repository_copy_is_compared_first(cfg):
    class LocalRepo(FakeRepo):
        def local_jar_bytes(self, g, a, v, *, max_bytes=0):
            return the_jar(extra={"com/example/filter/Local.class": CLASS})

    fetch = Fetch({nexus_url("AcmeFilter"): nexus_answer(GAV)})
    repo = LocalRepo(NEXUS, jars={GAV: the_jar()})                     # the remote copy would be the same
    jc = _resolve(cfg, Sha1Lookup(cfg, fetch=fetch, repo=repo))
    assert jc.source == "unknown" and "only in the repository's jar: 1)" in jc.name_search and repo.downloads == []


TOO_LONG = ("the repository search by the file name for `AcmeFilter` got an answer too long to read to the end, so it is "
            "not clear which artifact this jar is")
HUGE = ("the repository search by the file name found 10,000 or more artifacts named `AcmeFilter` "
        "(`com.example:acmefilter` and more), so it is not clear which one this jar is")
LINES += [TOO_LONG, HUGE, system_line(TOO_LONG)]


@pytest.mark.parametrize("sentence, korean", [
    (TOO_LONG, ("파일 이름(`AcmeFilter`)으로 저장소를 검색했지만 결과가 너무 많아 끝까지 읽지 못했습니다. 그래서 이 jar가 "
                "어느 아티팩트인지 정할 수 없었습니다.")),
])
def test_the_new_sentences_in_both_languages(sentence, korean):
    assert tr_line("ko", sentence) == korean
    assert tr_line("ko", system_line(sentence)) == f"{tr_line('ko', system_line())} {korean}"


# ------------------------------------------------------------------------------------------------ every source
def _pom_props_jar(group: str, artifact: str = "acme-seed", version: str = "1.0") -> bytes:
    props = f"groupId={group}\nartifactId={artifact}\nversion={version}\n".encode()
    return jar_bytes("com/acme/seed/Seed.class",
                     extra={f"META-INF/maven/x/{artifact}/pom.properties": props})


@pytest.mark.parametrize("group", ["com.ex</groupId><x>", "com.ex\\nnewline", "com.ex\x07bell", "../../evil", "  "])
def test_pom_properties_that_are_not_maven_coordinates_give_no_coordinates(cfg, tmp_path, group):
    from sbmig.restructure.bundled_jars import apply_bundled_jars
    from tests.restructure.test_bundled_jars_restructure import LIB, _jc, _plain_ws, _plan

    ws = _plain_ws(tmp_path)
    jar = ws.root / f"shop-back/{LIB}/acme-seed-1.0.jar"
    jar.write_bytes(_pom_props_jar(group))
    jc = resolve_jar(f"shop-back/{LIB}/acme-seed-1.0.jar", jar, cfg, lookup=False)
    assert (jc.key, jc.source) == ("", "unknown")
    # a blank value is dropped when the file is read (as before); the others are refused with a note
    assert group.strip() == "" or "1 pom.properties inside hold values that are not Maven coordinates: not used" in jc.note
    assert group.strip() == "" or group not in jc.note
    # the restructure's planner and writer: a placeholder system dependency, nothing of the value in the pom
    planned = _jc("acme-seed-1.0.jar", ["com.acme.seed"], sha1=jc.sha1, source=jc.source, note=jc.note)
    plan = _plan(ws, cfg, [planned], repo=lambda g, a, v: ("absent", ""))
    wired = apply_bundled_jars(ws, cfg, plan, project_group="com.example")
    pom = (ws.root / "shop-back/pom.xml").read_text(encoding="utf-8")
    assert [w.scope for w in wired] == ["system"] and "<groupId>com.example</groupId>" in pom
    assert "evil" not in pom and "&lt;" not in pom and "newline" not in pom and "bell" not in pom


def test_a_version_in_pom_properties_that_is_not_a_maven_version_gives_no_coordinates(cfg):
    jc = resolve_jar("WEB-INF/lib/acme-seed-1.0.jar", _pom_props_jar("com.acme", version="1.0 <x>"), cfg,
                     lookup=False)
    assert jc.source == "unknown" and "not Maven coordinates" in jc.note


def test_a_good_pom_properties_beside_a_bad_one_is_still_taken(cfg):
    data = jar_bytes("com/acme/seed/Seed.class", extra={
        "META-INF/maven/x/acme-seed/pom.properties": b"groupId=com.acme\nartifactId=acme-seed\nversion=1.0\n",
        "META-INF/maven/y/other/pom.properties": b"groupId=com.ex</groupId>\nartifactId=other\nversion=1\n"})
    jc = resolve_jar("WEB-INF/lib/acme-seed-1.0.jar", data, cfg, lookup=False)
    assert (jc.key, jc.version, jc.source) == ("com.acme:acme-seed", "1.0", "pom_properties")


@pytest.mark.parametrize("group", ["com.ex</groupId><x>", "com.ex\nnewline", "com.ex\x07bell"])
def test_a_sha1_answer_that_is_not_a_maven_coordinate_is_not_used(cfg, group):
    class Lk:
        note = ""

        def find(self, sha1):
            return group, "acme-seed", "1.0"

    jc = resolve_jar("WEB-INF/lib/acme-seed-1.0.jar", jar_bytes("com/acme/seed/Seed.class"), cfg, lookup=Lk())
    assert (jc.key, jc.source) == ("", "unknown")
    assert "the sha1 search answered values that are not Maven coordinates: not used" in jc.note
    assert group not in jc.note


@pytest.mark.parametrize("name, expected", [
    ("commons-lang3.3.12.0.jar", ("commons-lang3", "3.12.0")),
    ("log4j2.2.17.1.jar", ("log4j2", "2.17.1")),
    ("h2.1.4.200.jar", ("h2", "1.4.200")),
    ("c3p0.0.9.5.jar", ("c3p0", "0.9.5")),
    ("Acme2.1.0.jar", ("Acme2", "1.0")),
    ("ojdbc6.11.2.0.4.jar", ("ojdbc6", "11.2.0.4")),
    ("sec.v1.2.jar", ("sec", "1.2")),
    ("name-v1.2.jar", ("name", "1.2")),
    ("AcmeFilter.1.8.object.info.jar", ("AcmeFilter", "1.8")),
    ("1.2.3.jar", ("1.2.3", "")),
    ("crypto.jdk1.6.jar", ("crypto.jdk1.6", "")),
    ("bcprov.jdk15on.1.70.jar", ("bcprov.jdk15on", "1.70")),
    ("x.jre8.jar", ("x.jre8", "")),
])
def test_a_name_that_ends_with_a_digit_is_still_read(name, expected):
    assert stem_and_version(name) == expected


@pytest.mark.parametrize("name, expected", [
    ("tool.java11.2.0.jar", ("tool.java11.2.0", "")),            # the digits after a JDK segment continue it
    ("bcprov.jdk15on.1.70.jar", ("bcprov.jdk15on", "1.70")),
    ("x.jdk8.1.2.y.3.0.jar", ("x.jdk8.1.2.y", "3.0")),            # a word ends the JDK version
])
def test_digits_that_continue_a_jdk_segment_are_no_version(name, expected):
    assert stem_and_version(name) == expected


def test_a_plus_is_allowed_in_a_version_only():
    from sbmig.analyze.jar_coords import valid_coordinate

    assert valid_coordinate("1.0.0+build.5", version=True)
    assert not valid_coordinate("1.0.0+build.5")
    assert not valid_coordinate("com.ex+a") and not valid_coordinate("acme+filter")
    assert not valid_coordinate("+1.0", version=True)


def test_a_pom_properties_version_with_build_metadata_is_taken(cfg):
    data = jar_bytes("com/acme/seed/Seed.class", extra={
        "META-INF/maven/x/acme-seed/pom.properties": b"groupId=com.acme\nartifactId=acme-seed\nversion=1.0.0+build.5\n"})
    jc = resolve_jar("WEB-INF/lib/acme-seed-1.0.jar", data, cfg, lookup=False)
    assert (jc.key, jc.version, jc.source) == ("com.acme:acme-seed", "1.0.0+build.5", "pom_properties")
    bad = jar_bytes("com/acme/seed/Seed.class", extra={
        "META-INF/maven/x/acme-seed/pom.properties": b"groupId=com.ac+me\nartifactId=acme-seed\nversion=1.0\n"})
    assert resolve_jar("WEB-INF/lib/acme-seed-1.0.jar", bad, cfg, lookup=False).source == "unknown"



# ------------------------------------------------------------------------------------------------ URLs untouched
@pytest.mark.parametrize("url", [
    "https://Nexus.Example.COM/repository/maven-public/", "https://host/repository/x/?token=abc",
    "https://host/repository/x/#frag", "https://host:99999/x/", "https://[::1]:8081/repository/x/",
    "http://host/a@b/c", "https://host/x?mail=a@b", "plain text without a url", "",
])
def test_a_url_without_user_info_comes_back_unchanged(url):
    from sbmig.core.urls import mask_url_secrets, shown_url, without_userinfo

    assert shown_url(url) is url and without_userinfo(url) is url
    assert mask_url_secrets(url, f"error at {url}") == f"error at {url}"


@pytest.mark.parametrize("url, shown", [
    ("https://user:p@ss@nexus.example.com/x/", "https://nexus.example.com/x/"),       # a raw @ in the password
    ("https://u:pw@Host.Example/x?y=a@b#f", "https://Host.Example/x?y=a@b#f"),
    ("https://user@host/x", "https://host/x"),
    ("see https://a:b@x/ and https://c:d@y/", "see https://x/ and https://y/"),
])
def test_only_the_user_info_is_cut(url, shown):
    from sbmig.core.urls import shown_url

    assert shown_url(url) == shown


def test_central_answers_are_cached_by_the_name_alone(cfg):
    cfg.intake.jar_name_lookup = "on"
    fetch = Fetch({}, default=json.dumps({"response": {"numFound": 0, "docs": []}}))
    lk = Sha1Lookup(cfg, fetch=fetch, repo=FakeRepo(CENTRAL))
    for i in range(20):
        _resolve(cfg, lk, name=f"AcmeLib.1.{i}.jar", data=the_jar(extra={f"x{i}/X.class": CLASS}))
    asked = [u for u in fetch.urls if "q=a:" in u]
    assert asked == [central_name_search_url("AcmeLib"), central_name_search_url("acmelib")]


def test_nexus_answers_are_cached_by_name_and_version(cfg):
    fetch = Fetch({})
    lk = Sha1Lookup(cfg, fetch=fetch, repo=FakeRepo(NEXUS))
    for i in range(3):
        _resolve(cfg, lk, name=f"acmelib.1.{i}.jar", data=the_jar(extra={f"x{i}/X.class": CLASS}))
    assert len([u for u in fetch.urls if u.startswith(SEARCH)]) == 3


def test_the_system_line_names_a_table_name_with_another_word_after_the_version(cfg, tmp_path):
    from sbmig.restructure.bundled_jars import apply_bundled_jars
    from tests.restructure.test_bundled_jars_restructure import LIB, _jc, _plain_ws, _plan

    data = jar_bytes("org/apache/commons/io/IOUtils.class")
    for name in ("commons-io.2.4.fixed.jar", "commons-io-2.4-fixed.jar"):
        jc = resolve_jar(f"WEB-INF/lib/{name}", data, cfg, lookup=False)
        assert jc.source == "unknown" and jc.in_name_table, name
    plain = resolve_jar("WEB-INF/lib/AcmeFilter.1.8.object.info.jar", data, cfg, lookup=False)
    assert not plain.in_name_table
    ws = _plain_ws(tmp_path)
    (ws.root / f"shop-back/{LIB}/commons-io.2.4.fixed.jar").write_bytes(data)
    (ws.root / "shop-back/src/main/java/com/example/Io.java").write_text(
        "package com.example;\nimport org.apache.commons.io.IOUtils;\npublic class Io {}\n")
    jc = resolve_jar(f"shop-back/{LIB}/commons-io.2.4.fixed.jar", data, cfg, lookup=False)
    planned = _jc("commons-io.2.4.fixed.jar", ["org.apache.commons.io"], in_name_table=jc.in_name_table)
    plan = _plan(ws, cfg, [planned], repo=lambda g, a, v: ("absent", ""))
    wired = apply_bundled_jars(ws, cfg, plan, project_group="com.example")
    line = bundled_jar_followup(wired[0])
    assert line.startswith("bundled jar `commons-io.2.4.fixed.jar` (Maven coordinates unknown — no pom.properties; the "
                           "jar name table has the name, but the file name carries another word after the version) "
                           "wired into `shop-back/pom.xml` as a system dependency `com.example:commons-io:2.4`")
    assert tr_line("ko", line).startswith(
        "프로젝트에 포함된 jar `commons-io.2.4.fixed.jar` 파일을 `shop-back/pom.xml`에 system 의존성으로 "
        "추가했습니다(임시 좌표 `com.example:commons-io:2.4`. jar 안에 pom.properties가 없습니다. jar 이름표에 이름은 "
        "있지만 파일 이름의 버전 뒤에 다른 말이 붙어 있어 이름표로 좌표를 정하지 않았습니다).")
    TABLE_TAIL_LINES.append(line)


TABLE_TAIL_LINES: list[str] = []
LINES.append(
    "bundled jar `commons-io.2.4.fixed.jar` (Maven coordinates unknown — no pom.properties; the jar name table has the "
    "name, but the file name carries another word after the version) wired into `shop-back/pom.xml` as a system "
    "dependency `com.example:commons-io:2.4` — wired by sbmig so the build sees the classes the as-is IDE build saw; "
    "publish the jar to Nexus (`mvn deploy:deploy-file -Dfile=<jar> -DgroupId=<g> -DartifactId=<a> -Dversion=<v> "
    "-Dpackaging=jar -Durl=<repository> -DrepositoryId=<id>`) and replace the system dependency with the real coordinates")
