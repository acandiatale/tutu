"""A library table entry `*:<artifactId>`: the zero-LLM pre-try `sbmig-jakarta` moves the declaration to the entry's
`jakarta_key`, and every other reader of the table (prompt lines, read-back approval, blocked suggestion) names the
same coordinates."""
from __future__ import annotations

import json

import pytest

from sbmig.build.depchanges import DependencyChange, apply_table
from sbmig.build.repo_versions import hint_lines
from sbmig.core.jakarta_libraries import company_libraries_file
from sbmig.core.models import GAV, BlockedItem, BlockReason, JavaxApiJar, Phase, RepositoryVersions, VersionCandidate
from sbmig.loop.blocked_registry import fill_via
from sbmig.loop.fixloop import SBMIG_JAKARTA_SOURCE
from sbmig.loop.notes import library_table, table_entry
from sbmig.report.i18n import tr_line

from .fakes import FakeFixer, journal_events
from .test_v21z_jakarta import FakeLocator, VendorLookup, _ws, javax_build, make_loop, pom

OLD = "com.example.sys:ex-sso-client"
NEW = "com.example.sso:ex-sso-client"
ROW = ("libraries:\n  - key: '*:ex-sso-client'\n    jakarta_key: " + NEW + "\n    jakarta_since: '2.0.0'\n"
       "    version: '2.0.0'\n")


class SsoLookup(VendorLookup):
    """The declared copy at 1.0.0 only; the Jakarta build under the table's groupId."""

    def versions(self, g, a):
        self.asked.append(("versions", f"{g}:{a}"))
        return {NEW: ["1.9.0", "2.0.0", "2.1.0"], OLD: ["1.0.0"]}.get(f"{g}:{a}", [])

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
