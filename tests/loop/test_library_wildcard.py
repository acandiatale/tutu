"""A library table entry `*:<artifactId>`: the zero-LLM pre-try `sbmig-jakarta` moves the declaration to the entry's
`jakarta_key`, and every other reader of the table (prompt lines, read-back approval, blocked suggestion) names the
same coordinates."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from sbmig.build import parse_maven_log
from sbmig.build.depchanges import DependencyChange, apply_table
from sbmig.build.repo_versions import hint_lines
from sbmig.core.jakarta_libraries import company_libraries_file
from sbmig.core.models import GAV, BlockedItem, BlockReason, JavaxApiJar, Phase, RepositoryVersions, VersionCandidate
from sbmig.loop.blocked_registry import fill_via
from sbmig.loop.fixloop import SBMIG_JAKARTA_SOURCE
from sbmig.loop.notes import library_table, table_entry
from sbmig.report.i18n import tr_line

from .fakes import FakeFixer, bad_build, journal_events, ok_build
from .test_v21z_jakarta import (FOO, HDR, OWNER, X1_BLOCK, FakeLocator, VendorLookup, _ws, jar_with, javax_build, make_loop,
                                pom)

OLD = "com.example.sys:ex-sso-client"
NEW = "com.example.sso:ex-sso-client"
ROW = ("libraries:\n  - key: '*:ex-sso-client'\n    jakarta_key: " + NEW + "\n    jakarta_since: '2.0.0'\n"
       "    version: '2.0.0'\n")


class SsoLookup(VendorLookup):
    """The declared copy at 1.0.0 only; the Jakarta build under the table's groupId."""

    def versions(self, g, a):
        self.asked.append(("versions", f"{g}:{a}"))
        return {NEW: ["1.9.0", "2.0.0", "2.1.0"], OLD: ["1.0.0"]}.get(f"{g}:{a}", [])

    def jar_bytes(self, g, a, v, classifier=None, *, max_bytes=0):
        return None                                        # a table row is a person's entry: applied without reading a jar

    def candidates(self, key, current):
        same = [VersionCandidate(version="2.1.0")] if key == NEW and current == "2.0.0" else []
        return RepositoryVersions(key=key, current=current, major=int(current[0]), same_major=same, source=self.url)


@pytest.fixture()
def company(cfg, tmp_path):
    cfg.libraries.company_file = str(tmp_path / "libraries.yml")
    company_libraries_file(cfg).write_text(ROW, encoding="utf-8")
    return cfg


def test_the_pre_try_moves_group_artifact_and_version(company, tmp_path):
    ws = _ws(tmp_path, pom("1.0.0", "com.example.sys", "ex-sso-client"))
    fixer = FakeFixer()
    loop = make_loop(company, ws, javax_build(lambda t: "com.example.sso" in t and "<version>2.1.0</version>" in t), fixer,
                     locator=FakeLocator(f"{OLD}:1.0.0"), lookup=SsoLookup())
    pr = loop.run(Phase.VERIFY, "package", 4)
    assert pr.ok and fixer.script_calls == []
    [a] = pr.attempts
    assert a.source == SBMIG_JAKARTA_SOURCE and a.applied
    text = ws.read("pom.xml")
    assert "<groupId>com.example.sso</groupId>" in text and "com.example.sys" not in text and "1.0.0</version>\n    </dep" not in text
    [jt] = [e for e in journal_events(ws) if e["event"] == "jakarta_try"]
    assert [(p["from"], p["to"], p["source"]) for p in jt["plan"]] == [(OLD, f"{NEW}:2.1.0", "table")]
    assert all("search_found" in e for e in journal_events(ws) if e["event"] == "library_lookup")


def test_a_declaration_at_the_jakarta_key_is_left_alone(company, tmp_path):
    ws = _ws(tmp_path, pom("2.0.0", "com.example.sso", "ex-sso-client"))
    loop = make_loop(company, ws, javax_build(lambda t: False), FakeFixer(), locator=FakeLocator(f"{NEW}:2.0.0"),
                     lookup=SsoLookup())
    pr = loop.run(Phase.VERIFY, "package", 2)
    assert not [a for a in pr.attempts if a.source == SBMIG_JAKARTA_SOURCE]
    assert "<version>2.0.0</version>" in ws.read("pom.xml")


def test_every_reader_names_the_coordinates_the_pre_try_uses(company):
    entry = table_entry(OLD, company)
    # the prompt: the table line and the verdict
    rv = RepositoryVersions(key=OLD, current="1.0.0", major=1, same_major=[VersionCandidate(version="1.1.0")])
    lines = hint_lines(rv, entry)
    assert f"switch the declaration to {NEW}, version 2.0.0" in lines[0]
    assert lines[-1].startswith(f"{OLD} → verdict: switch the declaration to {NEW},")
    # the read-back: the swap is what the table says, a raise at the old coordinates is not
    swap = DependencyChange(path="pom.xml", key=OLD, before="2.0.0-a", after="2.0.0", kind="replaced", replaced_by=NEW)
    raised = DependencyChange(path="pom.xml", key=OLD, before="1.0.0", after="2.0.0", kind="major")
    apply_table([swap, raised], library_table(company))
    assert swap.approved and swap.note == "approved by the company table"
    assert not raised.approved and raised.note == ""
    # the blocked item: the relocation sentence, which has its Korean pattern
    api = GAV.parse("javax.servlet:javax.servlet-api:4.0.1")
    item = BlockedItem(id="b1", cluster_id="c1", phase=Phase.VERIFY, reason=BlockReason.EXTERNAL_JAVAX_API, artifact=api, files=["A.java"])
    jar = JavaxApiJar(artifact=api, via=GAV.parse(f"{OLD}:1.0.0"), path=[f"{OLD}:1.0.0", str(api.coordinates)])
    fill_via([item], [jar], company)
    assert "relocate the declaration" in item.suggestion and f"→ `{NEW}:2.0.0`" in item.suggestion
    assert "relocate the declaration" not in tr_line("ko", item.suggestion)
    assert not any("*:" in x for x in [*lines, item.suggestion])


class FortyCopies(SsoLookup):
    """No table row: the search answers forty copies, javax at 3.0.0; the Jakarta build is last and lower (2.0.0)."""

    def versions(self, g, a):
        if a != "ex-sso-client":
            return []
        return {"com.example.sys": ["1.0.0"], "com.example.sso": ["2.0.0"]}.get(g, ["3.0.0"] if g.startswith("com.example.s") else [])

    def pom_text(self, g, a, v):
        text = super().pom_text(g, a, v)
        return text.replace("javax.servlet-api</artifactId>", "jakarta.servlet-api</artifactId><version>6.0.0</version>").replace(
            "javax.servlet</groupId>", "jakarta.servlet</groupId>") if g == "com.example.sso" else text

    def jar_bytes(self, g, a, v, classifier=None, *, max_bytes=0):
        return jar_with(OWNER) if g == "com.example.sso" else None

    def _fetch(self, url, credentials=None, base=None):
        if "/service/rest/v1/search" not in url or "name=" not in url:
            return None
        items = [{"group": f"com.example.s{i}", "name": "ex-sso-client", "version": "3.0.0"} for i in range(39)]
        return json.dumps({"items": [*items, {"group": "com.example.sso", "name": "ex-sso-client", "version": "2.0.0"}]})


def test_without_a_table_row_the_last_of_forty_copies_is_applied(cfg, tmp_path):
    ws = _ws(tmp_path, pom("1.0.0", "com.example.sys", "ex-sso-client"))
    fixer = FakeFixer()
    loop = make_loop(cfg, ws, javax_build(lambda t: "com.example.sso" in t and "<version>2.0.0</version>" in t), fixer,
                     locator=FakeLocator(f"{OLD}:1.0.0"), lookup=FortyCopies())
    pr = loop.run(Phase.VERIFY, "package", 4)
    assert pr.ok and fixer.script_calls == [] and pr.attempts[0].source == SBMIG_JAKARTA_SOURCE
    [ev] = [e for e in journal_events(ws) if e["event"] == "library_lookup"]
    assert ev["jakarta_builds"] == [f"{NEW}:2.0.0"] and len(ev["search_found"]) == 40 and ev["search_found"][-1] == NEW


# ---------------------------------------------------------------------------------------------------------------------
# a swap takes only a build that provides the class the project uses
# ---------------------------------------------------------------------------------------------------------------------
WRONG = "com.example.zzz:ex-sso-client"
ADMIN = "com.example.sso:ex-sso-client-admin"


class Copies(FortyCopies):
    """The declared copy at 1.0.0 and `builds` {g:a: (version, classes in its jar)}, all with a Jakarta pom."""

    def __init__(self, builds):
        super().__init__()
        self.builds = builds

    def versions(self, g, a):
        return ["1.0.0"] if f"{g}:{a}" == OLD else [self.builds[f"{g}:{a}"][0]] if f"{g}:{a}" in self.builds else []

    def pom_text(self, g, a, v):
        return super().pom_text("com.example.sso" if f"{g}:{a}" in self.builds else g, a, v)

    def jar_bytes(self, g, a, v, classifier=None, *, max_bytes=0):
        self.asked.append(("jar", f"{g}:{a}"))
        classes = self.builds.get(f"{g}:{a}", ("", None))[1]
        return jar_with(*classes) if classes is not None else None

    def _fetch(self, url, credentials=None, base=None):
        if "/service/rest/v1/search" not in url or "name=" not in url:
            return None
        return json.dumps({"items": [{"group": k.split(":")[0], "name": k.split(":")[1], "version": v}
                                     for k, (v, _c) in self.builds.items()]})


class NoOwner(FakeLocator):
    """The library is located, the class behind the error is not."""

    def owner_fqcn(self, e):
        return None


def sso_build(ws, call):
    """Real shapes: the javax library is the mismatch, a jar without the package is `package ... does not exist`."""
    text = ws.read("pom.xml")
    if "<groupId>com.example.sso</groupId>" in text and "-admin" not in text:
        return ok_build()
    err = X1_BLOCK.format(root=ws.root) if "com.example.sys" in text else (
        f"[ERROR] {ws.root}/{FOO}:[10,24] package com.example.grid does not exist\n")
    return bad_build(*parse_maven_log(HDR + err + "[INFO] BUILD FAILURE\n", ws.root))


def run(cfg, tmp_path, builds, locator=None, installed=False, rounds=8):
    cfg.build.local_repo = str(tmp_path / "m2")
    if installed:                                          # the jar the project was built with is in the local repository
        d = tmp_path / "m2/com/example/sys/ex-sso-client/1.0.0"
        d.mkdir(parents=True)
        (d / "ex-sso-client-1.0.0.jar").write_bytes(jar_with(OWNER))
    ws = _ws(tmp_path, pom("1.0.0", "com.example.sys", "ex-sso-client"))
    fixer, lookup = FakeFixer(), Copies(builds)
    loop = make_loop(cfg, ws, sso_build, fixer, locator=locator or FakeLocator(f"{OLD}:1.0.0"), lookup=lookup)
    pr = loop.run(Phase.VERIFY, "package", rounds)
    return SimpleNamespace(ws=ws, loop=loop, pr=pr, fixer=fixer, lookup=lookup,
                           swaps=[a for a in pr.attempts if a.source == SBMIG_JAKARTA_SOURCE],
                           tries=[e for e in journal_events(ws) if e["event"] == "jakarta_try"])


@pytest.mark.parametrize("installed", [True, False])
def test_a_build_without_the_class_is_skipped_and_the_next_one_is_applied(cfg, tmp_path, installed):
    r = run(cfg, tmp_path, {WRONG: ("3.0.0", ["com.example.other.Admin"]), NEW: ("2.0.0", [OWNER])}, installed=installed)
    assert r.pr.ok and r.fixer.script_calls == [] and [a.outcome for a in r.swaps] == ["build_ok"]
    [t] = r.tries
    assert [p["to"] for p in t["plan"]] == [f"{NEW}:2.0.0"]
    assert t["skipped"] == [{"build": f"{WRONG}:3.0.0", "why": f"its jar does not hold {OWNER}"}]
    assert any(n == f"{OLD}: not swapped to {WRONG}:3.0.0 — its jar does not hold {OWNER}" for n in t["notes"])


def test_another_library_is_never_swapped_in_and_the_blocked_item_names_the_declared_one(cfg, tmp_path):
    r = run(cfg, tmp_path, {ADMIN: ("9.0.0", ["com.example.other.Admin"])})
    assert not r.pr.ok and r.swaps == [] and "com.example.sys" in r.ws.read("pom.xml")
    [item] = r.loop.blocked.items()
    assert item.reason == BlockReason.EXTERNAL_JAVAX_API and item.artifact.key == OLD
    assert "none verified" in item.suggestion and r.loop.jakarta_lookups[OLD] == []
    [t] = r.tries                                          # said once, with no plan
    assert t["plan"] == [] and [s["build"] for s in t["skipped"]] == [f"{ADMIN}:9.0.0"]
    # the prompt does not recommend it either
    hints = r.fixer.script_calls[0][1].library_hints
    assert not any("repository also has" in h for h in hints)


def test_another_artifact_id_that_holds_the_class_is_applied(cfg, tmp_path):
    r = run(cfg, tmp_path, {"com.example.sso:ex-sso-client-ee": ("2.0.0", [OWNER])})
    assert r.pr.ok and len(r.swaps) == 1 and "ex-sso-client-ee" in r.ws.read("pom.xml")


@pytest.mark.parametrize("installed", [True, False])
def test_with_an_unknown_class_the_rebuild_refuses_the_wrong_build(cfg, tmp_path, installed, monkeypatch):
    from sbmig.loop.fixloop import BuildFixLoop
    monkeypatch.setattr(BuildFixLoop, "_owner_from_source", lambda self, c: None)
    r = run(cfg, tmp_path, {ADMIN: ("9.0.0", []), WRONG: ("3.0.0", ["com.example.other.Admin"]), NEW: ("2.0.0", [OWNER])},
            NoOwner(f"{OLD}:1.0.0"), installed)
    assert r.pr.ok and r.fixer.script_calls == []
    assert [a.outcome for a in r.swaps] == ["reverted", "build_ok"] and not r.swaps[0].cluster_resolved
    assert "regressed: 1 new error(s) on classes of the replaced jar → reverted" in r.swaps[0].notes
    assert [p["to"] for t in r.tries for p in t["plan"]] == [f"{WRONG}:3.0.0", f"{NEW}:2.0.0"]
    assert not any(k == ("jar", WRONG) for k in r.lookup.asked)      # nothing to look for in its jar


@pytest.mark.parametrize("named", ["com.x.ExportServlet", "org.springframework.boot.web.servlet.FilterRegistrationBean"])
def test_a_class_that_is_not_the_librarys_is_not_looked_for_in_the_candidates(cfg, tmp_path, named, monkeypatch):
    """The replaced jar cannot be read and javac names the project's own class or a Spring class."""
    monkeypatch.setattr(FakeLocator, "owner_fqcn", lambda self, e: named)
    r = run(cfg, tmp_path, {NEW: ("2.0.0", [OWNER])})
    assert r.pr.ok and [a.outcome for a in r.swaps] == ["build_ok"] and "skipped" not in r.tries[0]


def test_with_an_unknown_class_the_tries_are_bounded(cfg, tmp_path, monkeypatch):
    from sbmig.loop.fixloop import JAKARTA_BLIND_TRIES, BuildFixLoop
    monkeypatch.setattr(BuildFixLoop, "_owner_from_source", lambda self, c: None)
    r = run(cfg, tmp_path, {f"com.example.z{i}:ex-sso-client": ("3.0.0", []) for i in range(9)}, NoOwner(f"{OLD}:1.0.0"),
            rounds=40)
    assert not r.pr.ok and [a.outcome for a in r.swaps] == ["reverted"] * JAKARTA_BLIND_TRIES
    assert "com.example.sys" in r.ws.read("pom.xml")


@pytest.mark.parametrize(("libraries", "why"), [
    ({"max_jar_scans": 1}, "its classes were not checked: at most 1 jars are read"), ({}, "the jar could not be read")])
def test_a_check_that_could_not_be_made_applies_nothing_and_says_why(cfg, tmp_path, libraries, why):
    for k, v in libraries.items():
        setattr(cfg.libraries, k, v)
    r = run(cfg, tmp_path, {WRONG: ("3.0.0", []), NEW: ("2.0.0", [OWNER] if libraries else None)})
    assert not r.pr.ok and r.swaps == []
    assert why in {s["build"]: s["why"] for s in r.tries[0]["skipped"]}[f"{NEW}:2.0.0"]
    assert r.loop.jakarta_lookups[OLD] == [f"{NEW}:2.0.0"]           # not checked is not "another library"


def test_the_errors_that_mean_a_class_of_the_replaced_jar_is_gone(cfg, tmp_path):
    ws = _ws(tmp_path)
    loop = make_loop(cfg, ws, sso_build, lookup=Copies({}))
    old = frozenset({"com/example/grid/GridExporter.class"})

    def lost(text, jar=old):
        [e] = parse_maven_log(f"{HDR}[ERROR] {ws.root}/{FOO}:[14,19] {text}\n[INFO] BUILD FAILURE\n", ws.root)
        return loop._lost_class(e, jar)

    symbol = "cannot find symbol\n[ERROR]   symbol:   {}\n[ERROR]   location: {}"
    assert lost("package com.example.grid does not exist") and lost("package com.example.grid does not exist", None)
    assert lost(symbol.format("class GridExporter", "class com.x.ExportServlet"))
    assert lost(symbol.format("method export()", "variable exporter of type com.example.grid.GridExporter"))
    assert lost("cannot access com.example.grid.GridExporter")
    assert not lost("package com.example.elsewhere does not exist") and not lost("package jakarta.ejb does not exist", None)
    assert not lost(symbol.format("class Other", "class com.x.ExportServlet"))
    assert not lost(symbol.format("method foo()", "class com.x.ExportServlet"))
